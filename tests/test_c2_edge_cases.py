"""Casi limite C2: capolettera (drop cap), sillabazione, multi-colonna."""

from __future__ import annotations

import fitz

from core.normalize import normalize
from core.pdf_extract import PdfDoc
from core.textmatch import best_match

PARA = ("La normativa prevede una verifica puntuale degli elementi "
        "strutturali soggetti alle azioni orizzontali di progetto.")


def test_dropcap_absorbed(tmp_path):
    """Capolettera: prima lettera in uno span separato ed enorme."""
    pdf_path = tmp_path / "dropcap.pdf"
    doc = fitz.open()
    page = doc.new_page(width=595, height=842)
    page.insert_textbox(fitz.Rect(50, 60, 110, 130), "L",
                        fontsize=48, fontname="helv")
    page.insert_textbox(fitz.Rect(112, 60, 545, 200), PARA[1:],
                        fontsize=10, fontname="helv")
    doc.save(str(pdf_path))
    doc.close()

    pdf = PdfDoc(pdf_path)
    match = best_match(normalize(PARA), pdf.pages)
    pdf.close()
    assert match.score >= 96, f"drop cap non assorbito: {match.score}"


def test_hyphenation_in_pdf(tmp_path):
    """Sillabazione a fine riga nel PDF: 'strut-\\nturali' deve matchare."""
    pdf_path = tmp_path / "hyphen.pdf"
    doc = fitz.open()
    page = doc.new_page(width=595, height=842)
    hyphenated = PARA.replace("strutturali", "strut-\nturali")
    page.insert_textbox(fitz.Rect(50, 60, 300, 400), hyphenated,
                        fontsize=10, fontname="helv")
    doc.save(str(pdf_path))
    doc.close()

    pdf = PdfDoc(pdf_path)
    match = best_match(normalize(PARA), pdf.pages)
    pdf.close()
    assert match.score >= 96


def test_two_column_reading_order(tmp_path):
    """Multi-colonna: il paragrafo spezzato tra le colonne resta trovabile."""
    part_a = PARA[:60]
    part_b = PARA[60:]
    pdf_path = tmp_path / "columns.pdf"
    doc = fitz.open()
    page = doc.new_page(width=595, height=842)
    # colonna sinistra e destra
    page.insert_textbox(fitz.Rect(50, 60, 290, 800), part_a,
                        fontsize=10, fontname="helv")
    page.insert_textbox(fitz.Rect(305, 60, 545, 800), part_b,
                        fontsize=10, fontname="helv")
    doc.save(str(pdf_path))
    doc.close()

    pdf = PdfDoc(pdf_path)
    match = best_match(normalize(PARA), pdf.pages)
    pdf.close()
    assert match.score >= 90
