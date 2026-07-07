"""Harness di valutazione su numeri reali (cartella data/).

Struttura attesa per ogni numero:

    data/<NUMERO>/
    ├── Materiale/...           # cartella materiale (Indice.docx da qualche parte)
    ├── <prima bozza>.pdf       # bozza con correzioni del revisore
    └── Rivista-*.pdf | Quaderno-*.pdf   # versione finale pubblicata

Per ogni numero:
1. estrae i commenti di revisione manuale dalla prima bozza (testo nativo
   sulle pagine rasterizzate + annotazioni PDF vere) → ground truth;
2. esegue la pipeline completa (out/val/<NUMERO>/);
3. incrocia per pagina i finding del tool con i commenti del revisore e
   stampa una tabella recall/precision approssimata (co-occorrenza di pagina,
   tolleranza ±1: il matching semantico fine resta manuale).

Uso:
    python evaluate.py                # tutti i numeri in data/
    python evaluate.py --issue R1_25  # un numero solo
"""

from __future__ import annotations

import argparse
import json
import re
import time
from pathlib import Path

import fitz

from core.ingest import scan_material
from core.pipeline import run_checks

_FINALE_RE = re.compile(r"^(rivista|quaderno)", re.IGNORECASE)
_MIN_COMMENT_LEN = 4
_PAGE_TOLERANCE = 1


def find_issue_paths(issue_dir: Path) -> tuple[Path | None, Path | None, Path | None]:
    """(cartella materiale, prima bozza, bozza finale) di un numero."""
    materiale = next(
        (p.parent for p in sorted(issue_dir.rglob("Indice*.docx"))
         if not p.name.startswith("~$")), None)
    pdfs = sorted(issue_dir.glob("*.pdf"))
    finale = next((p for p in pdfs if _FINALE_RE.match(p.stem)), None)
    prima = next((p for p in pdfs if p != finale), None)
    return materiale, prima, finale


def extract_reviewer_comments(pdf_path: Path) -> list[dict]:
    """Commenti di revisione manuale: testo nativo sovrapposto alle pagine
    rasterizzate (coperte >=50% da immagini) + annotazioni PDF vere."""
    comments: list[dict] = []
    with fitz.open(str(pdf_path)) as doc:
        for i, page in enumerate(doc):
            area = page.rect.width * page.rect.height
            covered = 0.0
            for info in page.get_image_info():
                rect = fitz.Rect(info["bbox"]) & page.rect
                covered += max(0.0, rect.width * rect.height)
            is_raster = area > 0 and covered / area >= 0.5

            if is_raster:
                for block in page.get_text("blocks"):
                    text = " ".join(block[4].split())
                    if len(text) >= _MIN_COMMENT_LEN:
                        comments.append({"page": i + 1, "text": text,
                                         "source": "overlay"})
            for annot in page.annots() or []:
                content = (annot.info.get("content") or "").strip()
                if len(content) >= _MIN_COMMENT_LEN:
                    comments.append({"page": i + 1,
                                     "text": " ".join(content.split()),
                                     "source": "annot"})

    # dedup: le annotazioni sono spesso anche appiattite come overlay
    seen: set[tuple[int, str]] = set()
    unique = []
    for c in comments:
        key = (c["page"], c["text"].lower())
        if key not in seen:
            seen.add(key)
            unique.append(c)
    return unique


def make_clean_copy(prima: Path, out_dir: Path) -> Path:
    """Copia della bozza SENZA i commenti del revisore: il testo nativo
    sovrapposto alle pagine rasterizzate viene rimosso (redaction), le
    annotazioni cancellate. Cosi' la pipeline valuta la bozza come era
    prima della revisione manuale — altrimenti il testo incollato nei
    commenti maschererebbe proprio gli errori che il tool deve trovare."""
    clean_path = out_dir / "_bozza_senza_commenti.pdf"
    with fitz.open(str(prima)) as doc:
        for page in doc:
            for annot in list(page.annots() or []):
                page.delete_annot(annot)
            area = page.rect.width * page.rect.height
            covered = 0.0
            for info in page.get_image_info():
                rect = fitz.Rect(info["bbox"]) & page.rect
                covered += max(0.0, rect.width * rect.height)
            if area <= 0 or covered / area < 0.5:
                continue
            blocks = [b for b in page.get_text("blocks") if b[4].strip()]
            for block in blocks:
                page.add_redact_annot(fitz.Rect(block[:4]))
            if blocks:
                page.apply_redactions(images=fitz.PDF_REDACT_IMAGE_NONE)
        doc.save(str(clean_path), garbage=3, deflate=True)
    return clean_path


def auto_docx_overrides(materiale_dir: Path) -> dict[int, Path]:
    """Cartelle ancora ambigue dopo l'ingestione (piu' versioni dello stesso
    articolo): in valutazione si sceglie la piu' recente (in UI sceglierebbe
    l'utente)."""
    from core.ingest import _AUX_DOCX_RE
    material = scan_material(materiale_dir)
    overrides: dict[int, Path] = {}
    for folder in material.articles:
        if folder.docx is None and folder.docx_candidates:
            primary = [p for p in folder.docx_candidates
                       if not _AUX_DOCX_RE.search(p.stem)]
            overrides[folder.article_no] = max(
                primary or folder.docx_candidates,
                key=lambda p: p.stat().st_mtime)
    return overrides


def evaluate_issue(issue_dir: Path, out_root: Path) -> dict | None:
    name = issue_dir.name
    materiale, prima, finale = find_issue_paths(issue_dir)
    if materiale is None or prima is None:
        print(f"[{name}] SALTATO: materiale o prima bozza non trovati "
              f"(materiale={materiale}, prima={prima})")
        return None

    out_dir = out_root / name
    out_dir.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    print(f"[{name}] materiale: {materiale}")
    print(f"[{name}] prima bozza: {prima.name}")

    comments = extract_reviewer_comments(prima)
    (out_dir / "reviewer_comments.json").write_text(
        json.dumps(comments, ensure_ascii=False, indent=2), encoding="utf-8")

    # la pipeline gira sulla bozza ripulita dai commenti del revisore:
    # e' lo stato in cui il tool la riceverebbe in produzione
    clean = make_clean_copy(prima, out_dir)

    overrides = auto_docx_overrides(materiale)
    if overrides:
        print(f"[{name}] docx ambigui risolti (piu' recente): "
              + ", ".join(f"art{k}={v.name}" for k, v in overrides.items()))

    result = run_checks(materiale, clean,
                        docx_overrides=overrides or None,
                        out_dir=out_dir)

    findings = [f for f in result.findings if f.severity in ("ERROR", "WARNING")]
    finding_pages = {f.page for f in findings if f.page}
    comment_pages = {c["page"] for c in comments}

    def near(page: int, pages: set[int]) -> bool:
        return any(abs(page - p) <= _PAGE_TOLERANCE for p in pages)

    covered = sum(1 for p in comment_pages if near(p, finding_pages))
    extra = sum(1 for p in finding_pages if not near(p, comment_pages))

    row = {
        "numero": name,
        "pagine_bozza": fitz.open(str(prima)).page_count,
        "articoli_agganciati": sum(
            1 for r in result.ranges.values() if r.start is not None),
        "articoli_totali": len(result.ranges),
        "errors": sum(1 for f in findings if f.severity == "ERROR"),
        "warnings": sum(1 for f in findings if f.severity == "WARNING"),
        "commenti_revisore": len(comments),
        "pagine_con_commenti": len(comment_pages),
        "pagine_commenti_coperte": covered,          # proxy di recall
        "pagine_finding_senza_commenti": extra,      # proxy (debole) di rumore
        "durata_s": round(time.time() - t0),
    }
    (out_dir / "eval_summary.json").write_text(
        json.dumps(row, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[{name}] completato in {row['durata_s']}s — "
          f"{row['errors']}E/{row['warnings']}W, "
          f"commenti su {row['pagine_con_commenti']} pagine, "
          f"coperte {covered}")
    return row


def main() -> None:
    parser = argparse.ArgumentParser(description="Valutazione su numeri reali")
    parser.add_argument("--data", default="data", help="cartella dei numeri")
    parser.add_argument("--issue", default=None, help="valuta un solo numero")
    parser.add_argument("--out", default="out/val", help="output")
    args = parser.parse_args()

    data = Path(args.data)
    issues = ([data / args.issue] if args.issue
              else sorted(p for p in data.iterdir() if p.is_dir()))
    rows = []
    for issue_dir in issues:
        row = evaluate_issue(issue_dir, Path(args.out))
        if row:
            rows.append(row)

    if rows:
        print("\n=== RIEPILOGO ===")
        cols = ["numero", "pagine_bozza", "articoli_agganciati",
                "articoli_totali", "errors", "warnings",
                "pagine_con_commenti", "pagine_commenti_coperte",
                "pagine_finding_senza_commenti", "durata_s"]
        print(" | ".join(f"{c:>10.10}" for c in cols))
        for row in rows:
            print(" | ".join(f"{str(row[c]):>10.10}" for c in cols))
        Path(args.out, "summary.json").write_text(
            json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
