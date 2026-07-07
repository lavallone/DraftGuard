"""OCR fallback (spec §5): la via primaria resta il testo nativo PyMuPDF.

L'OCR si attiva (``ocr.engine`` in config) solo per le pagine rasterizzate o
con testo in curve: pagine visivamente piene ma senza layer testuale.
Engine implementati:
- ``winocr``: Windows.Media.Ocr (nativo Windows 10/11, CPU, nessun binario
  esterno; richiede il language pack della lingua configurata);
- ``tesseract`` / ``unlimited-ocr`` / ``claude``: predisposti, non agganciati.

Ogni engine restituisce righe di testo con bbox in pixel dell'immagine;
``core.pdf_extract`` le riporta in punti PDF.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from PIL import Image

from core.config import Config
from core.findings import FindingCollector
from core.pdf_extract import PdfDoc


@dataclass
class OcrLine:
    text: str
    bbox: tuple[float, float, float, float]  # x0, y0, x1, y1 in px immagine


class OcrEngine(Protocol):
    """Interfaccia comune degli engine OCR."""

    name: str

    def ocr_lines(self, image: Image.Image) -> list[OcrLine]: ...


class WinOcrEngine:
    """Windows.Media.Ocr via winocr (pip install winocr)."""

    def __init__(self, lang: str = "it"):
        import winocr  # import qui: dipendenza opzionale
        self._winocr = winocr
        self.lang = lang
        self.name = f"winocr ({lang})"

    def ocr_lines(self, image: Image.Image) -> list[OcrLine]:
        result = self._winocr.recognize_pil_sync(image, lang=self.lang)
        lines: list[OcrLine] = []
        for line in result.get("lines", []):
            words = line.get("words", [])
            if not words:
                continue
            rects = [w["bounding_rect"] for w in words]
            x0 = min(r["x"] for r in rects)
            y0 = min(r["y"] for r in rects)
            x1 = max(r["x"] + r["width"] for r in rects)
            y1 = max(r["y"] + r["height"] for r in rects)
            text = line.get("text", "").strip()
            if text:
                lines.append(OcrLine(text=text, bbox=(x0, y0, x1, y1)))
        return lines


def get_engine(config: Config) -> OcrEngine | None:
    """Factory degli engine dal flag ``ocr.engine`` in config."""
    engine = config.ocr.engine
    if engine == "none":
        return None
    if engine == "winocr":
        return WinOcrEngine(lang=config.ocr.lingua)
    if engine == "tesseract":
        raise NotImplementedError(
            "Engine tesseract: pip install pytesseract + binario Tesseract (ita).")
    if engine == "unlimited-ocr":
        raise NotImplementedError(
            "Engine unlimited-ocr: richiede server vLLM/SGLang locale con GPU "
            "NVIDIA, interrogato via API OpenAI-compatibile.")
    if engine == "claude":
        raise NotImplementedError(
            "Engine claude: visione via API Anthropic (chiave in .env).")
    raise ValueError(f"Engine OCR sconosciuto: {engine}")


def detect_ocr_cases(pdf: PdfDoc, config: Config,
                     findings: FindingCollector) -> None:
    """Con engine ``none``: rileva le pagine piene ma senza layer testuale
    (bozza rasterizzata o testo in curve) e avvisa l'utente."""
    raster_pages = [p.number for p in pdf.pages
                    if not p.norm_text.strip() and pdf.page_has_images(p.number)]
    if not raster_pages:
        return
    severity = "ERROR" if len(raster_pages) > pdf.page_count * 0.3 else "WARNING"
    findings.add(
        check="INGESTIONE", severity=severity,
        page=raster_pages[0],
        found=", ".join(map(str, raster_pages[:20]))
              + ("…" if len(raster_pages) > 20 else ""),
        message=(f"{len(raster_pages)} pagine su {pdf.page_count} senza layer "
                 "testuale ma con contenuto grafico: bozza rasterizzata o "
                 "testo in curve. I controlli testuali non sono affidabili — "
                 "impostare «ocr.engine: winocr» in config.yaml."),
    )
