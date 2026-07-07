"""Copia annotata del PDF: highlight sui bbox (rosso=ERROR, giallo=WARNING),
note a fumetto per i contenuti mancanti, pagine di riepilogo in testa.
"""

from __future__ import annotations

from pathlib import Path

import fitz

from core.findings import Finding

_COLORS = {"ERROR": (1, 0.2, 0.2), "WARNING": (1, 0.8, 0)}
_LINES_PER_PAGE = 46


def annotate_pdf(src_path: str | Path, findings: list[Finding],
                 out_path: str | Path) -> Path:
    doc = fitz.open(str(src_path))
    notes_per_page: dict[int, int] = {}

    active = [f for f in findings if f.severity in _COLORS]
    for f in active:
        if f.page is None or f.page < 1 or f.page > len(doc):
            continue
        page = doc[f.page - 1]
        if f.bbox is not None:
            rect = fitz.Rect(f.bbox)
            annot = page.add_highlight_annot(rect)
            if annot is not None:
                annot.set_colors(stroke=_COLORS[f.severity])
                annot.set_info(title="Bozza-Checker", content=f.message)
                annot.update()
        else:
            # contenuto mancante: nota a fumetto sulla pagina attesa,
            # impilata sul margine sinistro
            n = notes_per_page.get(f.page, 0)
            notes_per_page[f.page] = n + 1
            point = fitz.Point(12, 40 + n * 26)
            annot = page.add_text_annot(point, f.message, icon="Comment")
            annot.set_colors(stroke=_COLORS[f.severity])
            annot.set_info(title="Bozza-Checker")
            annot.update()

    _insert_summary(doc, findings)
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(out_path), garbage=3, deflate=True)
    doc.close()
    return out_path


def _insert_summary(doc: fitz.Document, findings: list[Finding]) -> None:
    lines = ["BOZZA-CHECKER — RIEPILOGO VERIFICA", ""]
    counts = {"ERROR": 0, "WARNING": 0, "INFO": 0}
    for f in findings:
        counts[f.severity] += 1
    lines.append(f"Errori: {counts['ERROR']}   Warning: {counts['WARNING']}   "
                 f"Info: {counts['INFO']}")
    lines.append("I numeri di pagina si riferiscono al PDF originale "
                 "(dopo queste pagine di riepilogo).")
    lines.append("")

    by_article: dict[str, list[Finding]] = {}
    for f in findings:
        if f.severity == "INFO":
            continue
        key = f"Articolo {f.article_no}" if f.article_no else "Generale"
        by_article.setdefault(key, []).append(f)

    for key in sorted(by_article, key=lambda k: (k == "Generale", k)):
        lines.append(f"--- {key} ---")
        for f in by_article[key]:
            page = f"pag. {f.page}" if f.page else "pag. ?"
            msg = f.message if len(f.message) <= 120 else f.message[:119] + "…"
            lines.append(f"  [{f.severity}] {page} {f.check}: {msg}")
        lines.append("")

    if len(lines) <= 5:
        lines.append("Nessuna incongruenza rilevata.")

    # paginazione manuale del riepilogo
    chunks = [lines[i:i + _LINES_PER_PAGE]
              for i in range(0, len(lines), _LINES_PER_PAGE)]
    for i, chunk in enumerate(chunks):
        page = doc.new_page(pno=i, width=595, height=842)  # A4
        rect = fitz.Rect(36, 36, 559, 806)
        page.insert_textbox(rect, "\n".join(chunk),
                            fontsize=9, fontname="helv")
