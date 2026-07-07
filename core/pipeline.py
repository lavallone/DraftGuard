"""Orchestrazione end-to-end: ingestione -> parsing -> estrazione PDF ->
segmentazione -> C0..C3 -> (opzionale) output annotato + report.

Usata dal frontend Streamlit e come CLI:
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
from core.checks.c3_immagini import check_c3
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


def run_checks(materiale_dir: str | Path, pdf_path: str | Path,
               config: Config | None = None,
               numero_override: str | None = None,
               docx_overrides: dict[int, Path] | None = None,
               photo_overrides: dict[str, str] | None = None,
               out_dir: str | Path | None = None,
               progress: ProgressFn = _noop) -> RunResult:
    """Esegue tutti i controlli. ``numero_override`` nel formato ``2/2026``.

    ``docx_overrides``: articolo -> docx scelto dall'utente (cartelle con
    piu' docx). ``photo_overrides``: path immagine -> "content"|"author"
    (override della classificazione euristica).
    """
    config = config or load_config()
    findings = FindingCollector()

    progress("Scansione materiale", 0.05)
    material = scan_material(materiale_dir)
    _apply_photo_overrides(material, photo_overrides)

    if material.indice_path is None:
        raise FileNotFoundError(
            "Indice.docx non trovato nella cartella materiale.")

    progress("Parsing indice", 0.10)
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

    progress("Estrazione PDF", 0.25)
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
                     f"Estrazione PDF — pag. {i}/{n}", 0.25 + 0.10 * i / n))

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

    progress("Segmentazione articoli", 0.35)
    ranges = segment(pdf, indice.entries, config, findings,
                     alt_titles={no: s.title_guess
                                 for no, s in sources.items()
                                 if s.title_guess})
    front = front_matter_pages(pdf, ranges)

    progress("C0 numero rivista", 0.40)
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

        progress(f"C1 metadati — art. {entry.article_no}", 0.45 + 0.15 * i / n)
        check_c1(entry, source, rng, pdf, front, config, findings)

        if source is not None:
            progress(f"C2 testo — art. {entry.article_no}", 0.60 + 0.20 * i / n)
            check_c2(entry, source, rng, pdf, config, findings)

        progress(f"C3 immagini — art. {entry.article_no}", 0.80 + 0.15 * i / n)
        check_c3(entry, source, folder, rng, pdf, config, findings)

    result = RunResult(findings=findings.sorted(), indice=indice,
                       material=material, ranges=ranges, sources=sources)

    if out_dir is not None:
        progress("Generazione output", 0.97)
        out_dir = Path(out_dir)
        numero = indice.numero_completo or "?"
        result.annotated_pdf = annotate_pdf(
            pdf_path, result.findings, out_dir / "bozza_annotata.pdf")
        result.report_html, result.report_json = save_report(
            result.findings, numero, out_dir)

    pdf.close()
    progress("Completato", 1.0)
    return result


def _apply_photo_overrides(material: Material,
                           overrides: dict[str, str] | None) -> None:
    if not overrides:
        return
    for folder in material.articles:
        for path in list(folder.content_images):
            if overrides.get(str(path)) == "author":
                folder.content_images.remove(path)
                folder.author_photos.append(path)
        for path in list(folder.author_photos):
            if overrides.get(str(path)) == "content":
                folder.author_photos.remove(path)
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
