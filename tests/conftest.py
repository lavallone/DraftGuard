"""Builder di fixture sintetiche: mini-docx e mini-PDF."""

from __future__ import annotations

from pathlib import Path

import docx
import fitz
import pytest


def make_indice_docx(path: Path, numero: str = "2/2026",
                     entries: list[tuple[str, str]] | None = None) -> Path:
    """Indice con run frammentati (R2): header e titoli spezzati in piu' run."""
    document = docx.Document()

    header = document.add_paragraph()
    # frammentazione osservata su file reale: **Indice ****Rivista**** 2****/202****6**
    num, anno = numero.split("/")
    for chunk in ["Indice ", "Rivista ", num, "/", anno[:3], anno[3:]]:
        run = header.add_run(chunk)
        run.bold = True

    for title, authors_line in entries or []:
        p_title = document.add_paragraph()
        mid = len(title) // 2
        for chunk in (title[:mid], title[mid:]):  # titolo spezzato in 2 run
            run = p_title.add_run(chunk)
            run.bold = True
        p_auth = document.add_paragraph()
        run = p_auth.add_run(authors_line)
        run.italic = True

    document.save(str(path))
    return path


def make_articolo_docx(path: Path, title: str, authors_line: str,
                       paragraphs: list[str],
                       revisionato: str | None = None,
                       commissione: str | None = None,
                       captions: list[str] | None = None,
                       table_rows: list[list[str]] | None = None) -> Path:
    document = docx.Document()
    document.add_paragraph(title)
    document.add_paragraph(authors_line)
    if revisionato:
        document.add_paragraph(f"Revisionato da: {revisionato}")
    if commissione:
        document.add_paragraph(f"Commissione: {commissione}")
    for para in paragraphs:
        document.add_paragraph(para)
    for caption in captions or []:
        document.add_paragraph(caption)
    if table_rows:
        table = document.add_table(rows=len(table_rows),
                                   cols=len(table_rows[0]))
        for i, row in enumerate(table_rows):
            for j, cell_text in enumerate(row):
                table.cell(i, j).text = cell_text
    document.save(str(path))
    return path


def make_pdf(path: Path, pages: list[dict]) -> Path:
    """PDF sintetico. Ogni pagina: {title, author, body: [str], footer,
    images: [(png_path, rect)]}. Il titolo usa corpo 20 (span massimo)."""
    doc = fitz.open()
    for spec in pages:
        page = doc.new_page(width=595, height=842)
        y = 60.0
        if spec.get("title"):
            page.insert_textbox(fitz.Rect(50, y, 545, y + 60),
                                spec["title"], fontsize=20, fontname="helv")
            y += 70
        if spec.get("author"):
            page.insert_textbox(fitz.Rect(50, y, 545, y + 20),
                                spec["author"], fontsize=11, fontname="helv")
            y += 30
        for para in spec.get("body", []):
            rect = fitz.Rect(50, y, 545, y + 200)
            page.insert_textbox(rect, para, fontsize=10, fontname="helv")
            # avanza in proporzione al testo (approssimazione grossolana)
            y += 16 * (len(para) // 90 + 2)
        for img_path, rect in spec.get("images", []):
            page.insert_image(fitz.Rect(rect), filename=str(img_path))
        if spec.get("footer"):
            page.insert_textbox(fitz.Rect(50, 800, 545, 830),
                                spec["footer"], fontsize=8, fontname="helv")
    doc.save(str(path))
    doc.close()
    return path


@pytest.fixture
def config():
    from core.config import Config
    return Config()
