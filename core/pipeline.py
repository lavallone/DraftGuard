"""Orchestrazione a step: ingestione -> parsing -> estrazione PDF (OCR
incluso) -> segmentazione -> STEP 1 (intestazioni) -> STEP 2 (corpo
articoli) -> (opzionale) output annotato + report.

Il PDF si divide concettualmente in sezioni: pre-articoli (copertina,
sommario — C0 "numero rivista"), un blocco per ciascun articolo, e
post-articoli (non ancora controllato). Per ogni articolo si distinguono
due fasi, pensate per un checkpoint di validazione tra l'una e l'altra:

- **Step 1 — intestazione**: titolo, autori, ruoli, "Revisionato da:",
  "Commissione:" e foto autori, sia nel pre-articoli sia all'inizio di
  ciascun articolo (``check_headers``). E' anche qui che avviene il lavoro
  costoso — ingestione, parsing, estrazione PDF con eventuale OCR,
  segmentazione — perche' e' un prerequisito di entrambi gli step e va
  fatto una volta sola.
- **Step 2 — corpo articolo**: testo mancante e immagini di contenuto (con
  didascalie) per ciascun articolo (``check_articles``), eseguito dopo che
  l'utente ha validato i risultati dello step 1.

``run_checks`` incatena i due step senza checkpoint (CLI, uso non
interattivo, ``evaluate.py``). Il frontend Streamlit chiama invece
``check_headers`` e ``check_articles`` separatamente, con una schermata di
revisione in mezzo.

Uso da riga di comando:
    python -m core.pipeline <cartella_materiale> <bozza.pdf> [-o out/]
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from core.annotate import annotate_pdf
from core.checks.c0_numero import check_c0
from core.checks.c1_metadata import check_c1
from core.checks.c2_testo import check_c2
from core.checks.c3_immagini import check_author_photos, check_content_images
from core.config import Config, load_config
from core.findings import Finding, FindingCollector
from core.ingest import ArticleFolder, Material, scan_material
from core.parse_articolo import ArticleSource, parse_articolo
from core.parse_indice import Indice, parse_indice
from core.pdf_extract import PdfDoc
from core.report import save_report
from core.segment import ArticleRange, front_matter_pages, segment

ProgressFn = Callable[[str, float], None]


@dataclass
class HeaderCheckState:
    """Tutto cio' che step 1 produce e che step 2 riusa: soprattutto il PDF
    gia' estratto (ed eventualmente OCRizzato) — la parte piu' costosa,
    da non rifare al checkpoint. Chi tiene in vita questo stato e'
    responsabile di chiamare ``pdf.close()`` se non si prosegue mai con
    ``check_articles`` (es. l'utente annulla dopo la revisione)."""
    config: Config
    findings: FindingCollector
    material: Material
    indice: Indice
    sources: dict[int, ArticleSource]
    folders: dict[int, ArticleFolder]
    pdf: PdfDoc
    pdf_path: Path
    ranges: dict[int, ArticleRange]
    front_pages: list[int]

    @property
    def header_findings(self) -> list[Finding]:
        """I finding prodotti finora (step 1), ordinati per severita'."""
        return self.findings.sorted()


@dataclass
class RunResult:
    findings: list[Finding]
    indice: Indice
    material: Material
    ranges: dict[int, ArticleRange]
    sources: dict[int, ArticleSource] = field(default_factory=dict)
    annotated_pdf: Path | None = None
    report_html: Path | None = None
    report_json: Path | None = None


def _noop(_phase: str, _frac: float) -> None:
    pass


def _alt_titles(sources: dict[int, ArticleSource]) -> dict[int, str]:
    """Titolo del docx per articolo, ma solo se e' plausibile un titolo: se
    coincide col nome della commissione o del revisore, il parser ha preso un
    campo d'intestazione per titolo — non va usato per l'aggancio-titolo (e
    genererebbe un falso C1_TITOLO)."""
    from core.normalize import normalize
    out: dict[int, str] = {}
    for no, source in sources.items():
        title = source.title_guess
        if not title:
            continue
        norm = normalize(title)
        if norm == normalize(source.commissione or ""):
            continue
        if norm == normalize(source.revisionato_da or ""):
            continue
        out[no] = title
    return out


def _anchor_texts(sources: dict[int, ArticleSource]) -> dict[int, list[str]]:
    """Stringhe d'intestazione affidabili per articolo (commissione,
    revisionato, autori): sulle pagine rasterizzate l'OCR le legge meglio dei
    titoli in font display, quindi sono un buon fallback di aggancio."""
    out: dict[int, list[str]] = {}
    for no, source in sources.items():
        texts: list[str] = []
        if source.commissione:
            texts.append(source.commissione)
        if source.revisionato_da:
            texts.append(source.revisionato_da)
        if source.authors:
            texts.append(" ".join(a.name for a in source.authors))
        if texts:
            out[no] = texts
    return out


def check_headers(materiale_dir: str | Path, pdf_path: str | Path,
                  config: Config | None = None,
                  numero_override: str | None = None,
                  docx_overrides: dict[int, Path] | None = None,
                  photo_overrides: dict[str, str] | None = None,
                  indice_override: Indice | None = None,
                  progress: ProgressFn = _noop) -> HeaderCheckState:
    """STEP 1 — pre-articoli (numero rivista) + intestazione di ogni
    articolo (titolo, autori, ruoli, Revisionato da, Commissione, foto
    autori). Include ingestione, parsing, estrazione PDF (OCR incluso) e
    segmentazione: prerequisiti anche di ``check_articles``, quindi lo stato
    tornato va passato li' per evitare di rifare l'estrazione.

    ``docx_overrides``: articolo -> docx scelto dall'utente (cartelle con
    piu' docx). ``photo_overrides``: path immagine -> "content" | "author"
    (riclassificazione) | "exclude" (esclusa dai controlli).
    ``indice_override``: indice gia' parsato ed eventualmente corretto
    dall'utente nello step di validazione della UI — se presente,
    ``Indice.docx`` non viene riletto.
    """
    config = config or load_config()
    findings = FindingCollector()

    progress("Scansione materiale", 0.05)
    material = scan_material(materiale_dir)
    _apply_photo_overrides(material, photo_overrides)

    progress("Parsing indice", 0.10)
    if indice_override is not None:
        indice = indice_override.model_copy(deep=True)
    else:
        if material.indice_path is None:
            raise FileNotFoundError(
                "Indice.docx non trovato nella cartella materiale.")
        indice = parse_indice(material.indice_path, config)
    if numero_override:
        parts = numero_override.replace("-", "/").split("/")
        if len(parts) == 2:
            indice.numero, indice.anno = parts[0].strip(), parts[1].strip()

    progress("Parsing articoli", 0.15)
    folders = {a.article_no: a for a in material.articles}
    sources: dict[int, ArticleSource] = {}
    for entry in indice.entries:
        folder = folders.get(entry.article_no)
        if folder is None:
            findings.add(
                check="INGESTIONE", severity="ERROR",
                article_no=entry.article_no, expected=entry.title,
                message=(f"Art. {entry.article_no} «{entry.title[:60]}»: "
                         "cartella materiale non trovata."),
            )
            continue
        docx = folder.docx
        if docx_overrides and entry.article_no in docx_overrides:
            docx = Path(docx_overrides[entry.article_no])
        if docx is None:
            if folder.docx_candidates:
                findings.add(
                    check="INGESTIONE", severity="ERROR",
                    article_no=entry.article_no,
                    expected=", ".join(p.name for p in folder.docx_candidates),
                    message=(f"Art. {entry.article_no}: piu' docx nella "
                             f"cartella «{folder.name}» — selezionare quello "
                             "corretto nella UI."),
                )
            else:
                findings.add(
                    check="INGESTIONE", severity="ERROR",
                    article_no=entry.article_no,
                    message=(f"Art. {entry.article_no}: nessun docx nella "
                             f"cartella «{folder.name}»."),
                )
            continue
        sources[entry.article_no] = parse_articolo(docx, config)

    progress("Estrazione PDF", 0.20)
    # import locale: ocr.fallback importa core.pdf_extract, l'import a
    # livello di modulo creerebbe una dipendenza circolare
    from ocr.fallback import detect_ocr_cases, get_engine
    try:
        ocr_engine = get_engine(config)
    except (ImportError, NotImplementedError, ValueError) as exc:
        ocr_engine = None
        findings.add(
            check="INGESTIONE", severity="WARNING",
            message=(f"Engine OCR «{config.ocr.engine}» non disponibile su "
                     f"questa macchina ({exc}) — fallback OCR disattivato; "
                     "le pagine rasterizzate non saranno verificabili."),
        )
    pdf = PdfDoc(pdf_path, ocr_engine=ocr_engine,
                 on_progress=lambda i, n: progress(
                     f"Estrazione PDF — pag. {i}/{n}", 0.20 + 0.45 * i / n))

    ocr_pages = [p.number for p in pdf.pages if p.ocr_used]
    if ocr_pages:
        findings.add(
            check="INGESTIONE", severity="INFO",
            page=ocr_pages[0],
            found=f"{len(ocr_pages)} pagine",
            message=(f"{len(ocr_pages)} pagine su {pdf.page_count} senza layer "
                     f"testuale: testo ricostruito via OCR "
                     f"({ocr_engine.name}). I match su queste pagine possono "
                     "essere meno precisi."),
        )
    if ocr_engine is None:
        detect_ocr_cases(pdf, config, findings)

    progress("Segmentazione articoli", 0.68)
    ranges = segment(pdf, indice.entries, config, findings,
                     alt_titles=_alt_titles(sources),
                     anchor_texts=_anchor_texts(sources))
    front = front_matter_pages(pdf, ranges)

    progress("C0 — numero rivista (pre-articoli)", 0.72)
    if indice.numero and indice.anno:
        check_c0(pdf, indice.numero, indice.anno, config, findings)
    else:
        findings.add(
            check="C0", severity="WARNING",
            message=("Numero rivista non rilevato dall'indice: C0 saltato "
                     "(impostarlo manualmente nella UI)."),
        )

    n = max(len(indice.entries), 1)
    for i, entry in enumerate(indice.entries):
        rng = ranges[entry.article_no]
        source = sources.get(entry.article_no)
        folder = folders.get(entry.article_no)
        if rng.start is None:
            continue  # articolo non trovato: skip dei controlli figli (§3.2)

        progress(f"Intestazione — art. {entry.article_no}",
                 0.75 + 0.24 * i / n)
        check_c1(entry, source, rng, pdf, front, config, findings)
        check_author_photos(entry, source, folder, rng, pdf, config, findings)

    progress("Intestazioni verificate", 1.0)
    return HeaderCheckState(
        config=config, findings=findings, material=material, indice=indice,
        sources=sources, folders=folders, pdf=pdf, pdf_path=Path(pdf_path),
        ranges=ranges, front_pages=front,
    )


def check_articles(state: HeaderCheckState,
                   out_dir: str | Path | None = None,
                   progress: ProgressFn = _noop) -> RunResult:
    """STEP 2 — per ogni articolo: testo mancante (C2) e immagini di
    contenuto con didascalie (C3). Riusa il PDF gia' estratto da
    ``check_headers`` — nessuna nuova estrazione/OCR. Non chiude il PDF: si
    puo' rilanciare piu' volte sullo stesso ``state`` (es. dopo aver
    corretto il materiale) senza ripetere l'estrazione/OCR. Il chiamante
    resta responsabile di chiudere ``state.pdf`` quando non serve piu'."""
    config, findings, pdf, indice = (
        state.config, state.findings, state.pdf, state.indice)

    n = max(len(indice.entries), 1)
    for i, entry in enumerate(indice.entries):
        rng = state.ranges[entry.article_no]
        source = state.sources.get(entry.article_no)
        folder = state.folders.get(entry.article_no)
        if rng.start is None:
            continue

        if source is not None:
            progress(f"Testo mancante — art. {entry.article_no}",
                     0.05 + 0.45 * i / n)
            check_c2(entry, source, rng, pdf, config, findings)

        progress(f"Immagini mancanti — art. {entry.article_no}",
                 0.55 + 0.35 * i / n)
        check_content_images(entry, source, folder, rng, pdf, config,
                             findings)

    result = RunResult(findings=findings.sorted(), indice=indice,
                       material=state.material, ranges=state.ranges,
                       sources=state.sources)

    if out_dir is not None:
        progress("Generazione output", 0.95)
        out_dir = Path(out_dir)
        numero = indice.numero_completo or "?"
        result.annotated_pdf = annotate_pdf(
            state.pdf_path, result.findings, out_dir / "bozza_annotata.pdf")
        result.report_html, result.report_json = save_report(
            result.findings, numero, out_dir)

    progress("Completato", 1.0)
    return result


def run_checks(materiale_dir: str | Path, pdf_path: str | Path,
               config: Config | None = None,
               numero_override: str | None = None,
               docx_overrides: dict[int, Path] | None = None,
               photo_overrides: dict[str, str] | None = None,
               out_dir: str | Path | None = None,
               progress: ProgressFn = _noop,
               indice_override: Indice | None = None) -> RunResult:
    """Scorciatoia non interattiva: step 1 (``check_headers``) e step 2
    (``check_articles``) di seguito, senza checkpoint di validazione in
    mezzo — usata da CLI ed ``evaluate.py``. Per il flusso a step con
    revisione intermedia, chiamare le due funzioni separatamente (in quel
    caso e' chi chiama a dover chiudere ``state.pdf``, qui lo facciamo noi
    visto che nessuno riusera' piu' lo stato)."""
    def header_progress(phase: str, frac: float) -> None:
        progress(phase, 0.55 * frac)

    def article_progress(phase: str, frac: float) -> None:
        progress(phase, 0.55 + 0.45 * frac)

    state = check_headers(materiale_dir, pdf_path, config=config,
                          numero_override=numero_override,
                          docx_overrides=docx_overrides,
                          photo_overrides=photo_overrides,
                          indice_override=indice_override,
                          progress=header_progress)
    try:
        return check_articles(state, out_dir=out_dir,
                              progress=article_progress)
    finally:
        state.pdf.close()


def _apply_photo_overrides(material: Material,
                           overrides: dict[str, str] | None) -> None:
    """Applica gli override della UI: "content"/"author" riclassificano,
    "exclude" toglie l'immagine da entrambi gli elenchi (non controllata)."""
    if not overrides:
        return
    for folder in material.articles:
        for path in list(folder.content_images):
            action = overrides.get(str(path))
            if action in ("author", "exclude"):
                folder.content_images.remove(path)
                if action == "author":
                    folder.author_photos.append(path)
        for path in list(folder.author_photos):
            action = overrides.get(str(path))
            if action in ("content", "exclude"):
                folder.author_photos.remove(path)
                if action == "content":
                    folder.content_images.append(path)


def main() -> None:  # pragma: no cover - CLI di servizio
    import argparse

    parser = argparse.ArgumentParser(
        description="Bozza-Checker: controllo materiale vs bozza PDF")
    parser.add_argument("materiale", help="cartella materiale/")
    parser.add_argument("pdf", help="bozza PDF impaginata")
    parser.add_argument("-o", "--out", default="out",
                        help="cartella output (default: out/)")
    parser.add_argument("--numero", default=None,
                        help="override numero rivista, es. 2/2026")
    args = parser.parse_args()

    def show(phase: str, frac: float) -> None:
        print(f"[{frac:4.0%}] {phase}")

    result = run_checks(args.materiale, args.pdf,
                        numero_override=args.numero,
                        out_dir=args.out, progress=show)
    counts = {"ERROR": 0, "WARNING": 0, "INFO": 0}
    for f in result.findings:
        counts[f.severity] += 1
    print(f"\n{counts['ERROR']} errori, {counts['WARNING']} warning, "
          f"{counts['INFO']} info")
    print(f"PDF annotato: {result.annotated_pdf}")
    print(f"Report:       {result.report_html}")


if __name__ == "__main__":
    main()
