"""OCR fallback (spec §5): la via primaria resta il testo nativo PyMuPDF.

L'OCR si attiva (``ocr.engine`` in config) solo per le pagine rasterizzate o
con testo in curve: pagine visivamente piene ma senza layer testuale.
Engine implementati:
- ``unlimited-ocr``: server vLLM/SGLang locale (richiede GPU NVIDIA),
  interrogato via API OpenAI-compatibile (chat completions con immagine);
- ``winocr``: Windows.Media.Ocr (nativo Windows 10/11, CPU, nessun binario
  esterno; richiede il language pack della lingua configurata);
- ``auto``: usa ``unlimited-ocr`` se c'e' una GPU NVIDIA disponibile e il
  server risponde, altrimenti ripiega su ``winocr`` (Windows) — vedi
  ``get_engine``;
- ``tesseract`` / ``claude``: predisposti, non agganciati.

Ogni engine restituisce righe di testo con bbox in pixel dell'immagine;
``core.pdf_extract`` le riporta in punti PDF.
"""

from __future__ import annotations

import base64
import io
import json
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass
from typing import Protocol

from PIL import Image

from core.config import Config
from core.findings import FindingCollector
from core.pdf_extract import PdfDoc

_GPU_CHECK_TIMEOUT = 3.0     # secondi: nvidia-smi deve rispondere in fretta
_SERVER_CHECK_TIMEOUT = 2.0  # secondi: reachability del server unlimited-ocr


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


_UNLIMITED_OCR_PROMPT = """Estrai tutto il testo visibile in questa immagine \
di pagina, riga per riga, nell'ordine di lettura naturale (colonna per \
colonna se il layout e' a piu' colonne).

Rispondi SOLO con un oggetto JSON, senza commenti, spiegazioni o blocchi \
di codice, con questa forma esatta:
{"lines": [{"text": "...", "bbox": [x0, y0, x1, y1]}, ...]}

Dove per ogni riga: "text" e' il testo della riga, "bbox" sono le \
coordinate in pixel del rettangolo che la contiene nell'immagine \
originale (x0,y0 = angolo in alto a sinistra, x1,y1 = angolo in basso a \
destra). Ometti le righe vuote."""

_JSON_FENCE_RE = re.compile(r"```(?:json)?\s*(.*?)\s*```", re.DOTALL)


class UnlimitedOcrEngine:
    """Server vLLM/SGLang locale (GPU NVIDIA) via API OpenAI-compatibile:
    chat completion con l'immagine, risposta in JSON strutturato (testo +
    bbox per riga) — il formato nativo di "grounding" del modello puo'
    variare, chiedergli esplicitamente JSON evita di doverlo indovinare."""

    def __init__(self, base_url: str, model: str, timeout: float):
        import requests
        self._requests = requests
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.timeout = timeout
        self.name = f"unlimited-ocr ({model})"

    def ocr_lines(self, image: Image.Image) -> list[OcrLine]:
        buf = io.BytesIO()
        image.save(buf, format="PNG")
        data_uri = "data:image/png;base64," + base64.b64encode(
            buf.getvalue()).decode()

        response = self._requests.post(
            f"{self.base_url}/chat/completions",
            json={
                "model": self.model,
                "temperature": 0,
                "max_tokens": 4096,
                "messages": [{
                    "role": "user",
                    "content": [
                        {"type": "text", "text": _UNLIMITED_OCR_PROMPT},
                        {"type": "image_url",
                         "image_url": {"url": data_uri}},
                    ],
                }],
            },
            timeout=self.timeout,
        )
        response.raise_for_status()
        content = response.json()["choices"][0]["message"]["content"]
        return self._parse_lines(content)

    @staticmethod
    def _parse_lines(content: str) -> list[OcrLine]:
        fence = _JSON_FENCE_RE.search(content)
        raw = fence.group(1) if fence else content
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            return []
        lines: list[OcrLine] = []
        for item in data.get("lines", []):
            text = str(item.get("text", "")).strip()
            bbox = item.get("bbox")
            if not text or not (isinstance(bbox, list) and len(bbox) == 4):
                continue
            try:
                x0, y0, x1, y1 = (float(v) for v in bbox)
            except (TypeError, ValueError):
                continue
            lines.append(OcrLine(text=text, bbox=(x0, y0, x1, y1)))
        return lines


def _has_nvidia_gpu() -> bool:
    """True se ``nvidia-smi`` risponde: presenza driver+GPU NVIDIA. Non
    richiede torch/pynvml — solo il comando che il driver installa sempre."""
    nvidia_smi = shutil.which("nvidia-smi")
    if nvidia_smi is None:
        return False
    try:
        result = subprocess.run(
            [nvidia_smi, "-L"], capture_output=True, timeout=_GPU_CHECK_TIMEOUT)
        return result.returncode == 0 and bool(result.stdout.strip())
    except (OSError, subprocess.TimeoutExpired):
        return False


def _unlimited_ocr_reachable(base_url: str) -> bool:
    """True se il server OpenAI-compatibile risponde su ``/models``."""
    try:
        import requests
        resp = requests.get(f"{base_url.rstrip('/')}/models",
                            timeout=_SERVER_CHECK_TIMEOUT)
        return resp.status_code == 200
    except Exception:
        return False


def get_engine(config: Config) -> OcrEngine | None:
    """Factory degli engine dal flag ``ocr.engine`` in config."""
    engine = config.ocr.engine

    if engine == "auto":
        if _has_nvidia_gpu() and _unlimited_ocr_reachable(
                config.ocr.unlimited_ocr_url):
            return UnlimitedOcrEngine(
                base_url=config.ocr.unlimited_ocr_url,
                model=config.ocr.unlimited_ocr_model,
                timeout=config.ocr.unlimited_ocr_timeout)
        if sys.platform == "win32":
            return WinOcrEngine(lang=config.ocr.lingua)
        return None  # nessuna GPU e non Windows: nessun engine disponibile

    if engine == "none":
        return None
    if engine == "winocr":
        return WinOcrEngine(lang=config.ocr.lingua)
    if engine == "unlimited-ocr":
        return UnlimitedOcrEngine(
            base_url=config.ocr.unlimited_ocr_url,
            model=config.ocr.unlimited_ocr_model,
            timeout=config.ocr.unlimited_ocr_timeout)
    if engine == "tesseract":
        raise NotImplementedError(
            "Engine tesseract: pip install pytesseract + binario Tesseract (ita).")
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
                 "impostare «ocr.engine: auto» (o «winocr») in config.yaml."),
    )
