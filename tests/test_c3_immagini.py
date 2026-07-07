"""C3: match pHash di un'immagine presente + ERROR per quella mancante."""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw

from core.checks.c3_immagini import check_c3
from core.findings import FindingCollector
from core.ingest import ArticleFolder
from core.parse_indice import IndexEntry
from core.pdf_extract import PdfDoc
from core.segment import ArticleRange
from tests.conftest import make_pdf


def _make_image(path: Path, seed: int) -> Path:
    """Immagine strutturata (feature per ORB, hash distintivo)."""
    img = Image.new("RGB", (160, 120), (240, 240, 240))
    draw = ImageDraw.Draw(img)
    for i in range(6):
        x = (seed * 13 + i * 25) % 130
        y = (seed * 29 + i * 17) % 90
        color = ((seed * 40 + i * 30) % 255, (i * 60) % 255, (seed * 90) % 255)
        draw.rectangle([x, y, x + 22, y + 18], fill=color)
        draw.ellipse([x + 4, y + 4, x + 14, y + 14],
                     fill=(255 - color[0], 255 - color[1], 255 - color[2]))
    img.save(path)
    return path


def test_image_present_and_missing(tmp_path, config):
    present = _make_image(tmp_path / "fig1.png", seed=1)
    missing = _make_image(tmp_path / "fig2.png", seed=7)

    pdf_path = make_pdf(tmp_path / "bozza.pdf", [
        {"title": "Titolo articolo di prova",
         "body": ["Testo con figura."],
         "images": [(present, (100, 300, 260, 420))]},
    ])

    folder = ArticleFolder(article_no=1, name="01_Prova", path=tmp_path,
                           content_images=[present, missing])
    entry = IndexEntry(article_no=1, title="Titolo articolo di prova")
    rng = ArticleRange(article_no=1, start=1, end=1, score=100)

    pdf = PdfDoc(pdf_path)
    findings = FindingCollector()
    check_c3(entry, None, folder, rng, pdf, config, findings)
    pdf.close()

    missing_findings = [f for f in findings.items
                        if f.check == "C3_IMMAGINE" and f.found is None
                        and f.severity == "ERROR"]
    assert len(missing_findings) == 1
    assert "fig2.png" in missing_findings[0].expected
    # fig1 non deve risultare mancante
    assert not any("fig1.png" in f.expected for f in missing_findings)
