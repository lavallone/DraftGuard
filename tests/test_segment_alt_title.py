"""Aggancio via titolo del docx quando indice e impaginato divergono
(caso reale R1_26 art. 5: bozza impaginata col titolo del docx)."""

from __future__ import annotations

from core.config import Config
from core.findings import FindingCollector
from core.parse_indice import IndexEntry
from core.pdf_extract import PdfDoc
from core.segment import segment
from tests.conftest import make_pdf

# titoli corti: il box titolo del PDF sintetico non renderizza cio' che
# non entra (insert_textbox scarta il testo eccedente)
TITLE_INDICE = "Il ruolo della norma tecnica europea"
TITLE_DOCX = "La modellazione informativa impiantistica"
BODY = ("La crescente diffusione della modellazione informativa richiede "
        "strumenti di verifica automatica della qualita' dei modelli "
        "consegnati dalle imprese appaltatrici.")


def test_anchor_via_docx_title_and_flag_mismatch(tmp_path, config: Config):
    pdf_path = make_pdf(tmp_path / "bozza.pdf", [
        {"title": TITLE_DOCX, "body": [BODY]},   # impaginato col titolo docx
    ])
    entries = [IndexEntry(article_no=1, title=TITLE_INDICE)]

    pdf = PdfDoc(pdf_path)
    findings = FindingCollector()
    ranges = segment(pdf, entries, config, findings,
                     alt_titles={1: TITLE_DOCX})
    pdf.close()

    # agganciato (non "articolo non trovato")
    assert ranges[1].start == 1
    assert not any(f.check == "SEGMENTAZIONE" and f.severity == "ERROR"
                   for f in findings.items)
    # ma la divergenza indice/impaginato e' segnalata come ERROR
    mismatch = [f for f in findings.items
                if f.check == "C1_TITOLO" and f.severity == "ERROR"]
    assert len(mismatch) == 1
    assert mismatch[0].page == 1


def test_no_mismatch_when_indice_title_matches(tmp_path, config: Config):
    pdf_path = make_pdf(tmp_path / "bozza.pdf", [
        {"title": TITLE_INDICE, "body": [BODY]},
    ])
    entries = [IndexEntry(article_no=1, title=TITLE_INDICE)]

    pdf = PdfDoc(pdf_path)
    findings = FindingCollector()
    ranges = segment(pdf, entries, config, findings,
                     alt_titles={1: TITLE_INDICE})
    pdf.close()

    assert ranges[1].start == 1
    assert not any(f.check == "C1_TITOLO" for f in findings.items)
