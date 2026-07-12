"""Estrazione dal PDF bozza con PyMuPDF: testo+bbox per pagina, riordino
colonne, candidato-titolo (span a corpo massimo), immagini raster con bbox.

Il testo nativo di InDesign e' esatto: niente OCR (spec §1.4/§5) — ma se una
pagina e' rasterizzata (piena di immagini, quasi nessun testo) e un engine
OCR e' configurato, il testo della pagina viene ricostruito via OCR in modo
trasparente per i controlli (bbox riportati in punti PDF, righe raggruppate
in blocchi per preservare la de-sillabazione).
"""

from __future__ import annotations

import io
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import fitz  # PyMuPDF
from PIL import Image

from core.normalize import normalize

_MIN_IMG_DIM = 32          # px: sotto, e' decorazione (filetti, bullet)
_OCR_ZOOM = 3.0            # rendering per OCR (~216 dpi)
_OCR_MIN_IMG_COVERAGE = 0.5   # frazione di pagina coperta da immagini
_OCR_COL_TOLERANCE = 30    # pt: cambio colonna tra righe OCR
_OCR_GAP_FACTOR = 1.8      # salto verticale che chiude un blocco OCR
_OCR_SIZE_FACTOR = 1.4     # cambio di corpo che chiude un blocco OCR


def page_image_coverage(fpage: "fitz.Page") -> float:
    """Frazione dell'area di pagina coperta da immagini raster."""
    page_area = fpage.rect.width * fpage.rect.height
    if page_area <= 0:
        return 0.0
    covered = 0.0
    for info in fpage.get_image_info():
        rect = fitz.Rect(info["bbox"]) & fpage.rect
        covered += max(0.0, rect.width * rect.height)
    return min(covered / page_area, 1.0)


def is_raster_page(fpage: "fitz.Page") -> bool:
    """Pagina rasterizzata (bozza scansionata/appiattita): coperta per
    almeno meta' da immagini. E' il criterio unico usato dal fallback OCR,
    dal rilevamento diagnostico e dall'harness di valutazione."""
    return page_image_coverage(fpage) >= _OCR_MIN_IMG_COVERAGE


@dataclass
class TextBlock:
    text: str
    norm: str
    bbox: tuple[float, float, float, float]


@dataclass
class PdfPage:
    number: int                     # 1-based
    width: float
    height: float
    blocks: list[TextBlock] = field(default_factory=list)
    norm_text: str = ""
    block_starts: list[int] = field(default_factory=list)  # offset di ogni blocco in norm_text
    title_candidate: str = ""       # concatenazione degli span a corpo massimo
    max_span_size: float = 0.0
    ocr_used: bool = False

    def blocks_in_span(self, start: int, end: int) -> list[TextBlock]:
        """Blocchi che intersecano [start, end) di norm_text."""
        out = []
        for i, block in enumerate(self.blocks):
            b_start = self.block_starts[i]
            b_end = b_start + len(block.norm)
            if b_start < end and b_end > start:
                out.append(block)
        return out


def _order_blocks(raw_blocks: list[dict], page_width: float) -> list[dict]:
    """Riordino per colonna: cluster su x0, poi sort (colonna, y, x)."""
    if not raw_blocks:
        return []
    threshold = page_width * 0.15
    xs = sorted({b["bbox"][0] for b in raw_blocks})
    reps: list[float] = [xs[0]]
    for x in xs[1:]:
        if x - reps[-1] > threshold:
            reps.append(x)

    def col_of(x: float) -> int:
        return min(range(len(reps)), key=lambda i: abs(reps[i] - x))

    return sorted(raw_blocks,
                  key=lambda b: (col_of(b["bbox"][0]), b["bbox"][1], b["bbox"][0]))


def _group_ocr_lines(ocr_lines, zoom: float, page_width: float) -> list[dict]:
    """Righe OCR (px) -> blocchi paragrafo (pt): righe consecutive della stessa
    colonna unite con newline, cosi' la normalizzazione fonde la sillabazione
    a fine riga. Ogni blocco porta anche le "size" (altezza riga) per il
    candidato-titolo."""
    lines = []
    for line in ocr_lines:
        x0, y0, x1, y1 = (v / zoom for v in line.bbox)
        lines.append({"text": line.text, "bbox": (x0, y0, x1, y1),
                      "h": y1 - y0})
    lines = _order_blocks(lines, page_width)

    groups: list[dict] = []
    current: dict | None = None
    for line in lines:
        x0, y0, x1, y1 = line["bbox"]
        starts_new = current is None
        if current is not None:
            gap = y0 - current["bbox"][3]
            col_jump = abs(x0 - current["bbox"][0]) > _OCR_COL_TOLERANCE
            size_jump = (max(line["h"], current["last_h"])
                         > _OCR_SIZE_FACTOR * min(line["h"], current["last_h"]))
            gap_jump = (gap > _OCR_GAP_FACTOR * current["last_h"]
                        or gap < -line["h"])
            if col_jump or size_jump or gap_jump:
                starts_new = True
        if starts_new:
            current = {"text": line["text"], "bbox": line["bbox"],
                       "last_h": line["h"],
                       "sizes": [(line["h"], line["text"])]}
            groups.append(current)
        else:
            current["text"] += "\n" + line["text"]
            b = current["bbox"]
            current["bbox"] = (min(b[0], x0), min(b[1], y0),
                               max(b[2], x1), max(b[3], y1))
            current["last_h"] = line["h"]
            current["sizes"].append((line["h"], line["text"]))
    return groups


@dataclass
class PdfImage:
    page: int                       # 1-based
    xref: int
    bbox: tuple[float, float, float, float] | None
    image: Image.Image


class PdfDoc:
    def __init__(self, path: str | Path, ocr_engine=None,
                 on_progress: Callable[[int, int], None] | None = None):
        self.path = Path(path)
        self.doc = fitz.open(str(self.path))
        self.ocr_engine = ocr_engine
        self._images: list[PdfImage] | None = None
        self._raster_cache: dict[tuple[int, float], Image.Image] = {}
        self.pages: list[PdfPage] = []
        total = len(self.doc)
        for i in range(total):
            self.pages.append(self._build_page(i))
            if on_progress:
                on_progress(i + 1, total)

    def close(self) -> None:
        self.doc.close()

    @property
    def page_count(self) -> int:
        return len(self.pages)

    def _build_page(self, index: int) -> PdfPage:
        fpage = self.doc[index]
        data = fpage.get_text("dict")
        page = PdfPage(number=index + 1,
                       width=fpage.rect.width, height=fpage.rect.height)

        raw_blocks: list[dict] = []
        sized_texts: list[tuple[float, str]] = []   # (corpo, testo) per il titolo
        for block in (b for b in data["blocks"] if b.get("type") == 0):
            lines = []
            for line in block.get("lines", []):
                spans = line.get("spans", [])
                lines.append(" ".join(s["text"] for s in spans).strip())
                for s in spans:
                    if s["text"].strip():
                        sized_texts.append((s["size"], s["text"]))
            text = "\n".join(line for line in lines if line)
            if not text.strip():
                continue
            raw_blocks.append({"bbox": tuple(block["bbox"]), "text": text})

        # Fallback OCR per pagine rasterizzate / testo in curve: si attiva in
        # base alla SOLA copertura immagini, non al conteggio di caratteri
        # nativi. Una bozza in revisione ha spesso commenti manuali del
        # revisore (testo nativo vero, es. "QUESTA IMMAGINE VA CAMBIATA")
        # sovrapposti a una pagina comunque rasterizzata sotto: contare quei
        # caratteri come "testo nativo sufficiente" farebbe saltare l'OCR e
        # lascerebbe il contenuto editoriale reale (l'immagine) non
        # verificato. I blocchi OCR si aggiungono a quelli nativi, non li
        # sostituiscono.
        if self.ocr_engine is not None and is_raster_page(fpage):
            # cache=False: il raster ad alta risoluzione serve solo all'OCR,
            # tenerlo in cache costerebbe ~1 GB di RAM su una bozza intera
            ocr_lines = self.ocr_engine.ocr_lines(
                self.raster_page(index + 1, zoom=_OCR_ZOOM, cache=False))
            for group in _group_ocr_lines(ocr_lines, _OCR_ZOOM, page.width):
                raw_blocks.append({"bbox": group["bbox"], "text": group["text"]})
                sized_texts.extend(group["sizes"])
            page.ocr_used = True

        raw_blocks = _order_blocks(raw_blocks, page.width)
        for block in raw_blocks:
            page.blocks.append(TextBlock(
                text=block["text"], norm=normalize(block["text"]),
                bbox=tuple(block["bbox"])))

        # candidato titolo: testo con corpo >= 90% del massimo di pagina
        # (per le pagine OCR il corpo e' approssimato dall'altezza riga)
        if sized_texts:
            max_size = max(s for s, _ in sized_texts)
            page.max_span_size = max_size
            page.title_candidate = normalize(" ".join(
                t for s, t in sized_texts if s >= max_size * 0.9))

        # testo normalizzato di pagina + offset dei blocchi (per mappare
        # gli alignment fuzzy sui bbox)
        pos = 0
        parts = []
        for block in page.blocks:
            page.block_starts.append(pos)
            parts.append(block.norm)
            pos += len(block.norm) + 1
        page.norm_text = " ".join(parts)
        return page

    def page_has_images(self, page_no: int) -> bool:
        return bool(self.doc[page_no - 1].get_image_info())

    # ------------------------------------------------------------------ img

    def extract_images(self) -> list[PdfImage]:
        """Immagini raster con bbox; CMYK convertite a RGB; cache per xref."""
        if self._images is not None:
            return self._images
        images: list[PdfImage] = []
        pil_cache: dict[int, Image.Image | None] = {}
        for index in range(len(self.doc)):
            fpage = self.doc[index]
            for info in fpage.get_images(full=True):
                xref = info[0]
                if xref not in pil_cache:
                    pil_cache[xref] = self._xref_to_pil(xref)
                pil = pil_cache[xref]
                if pil is None:
                    continue
                rects = fpage.get_image_rects(xref)
                if rects:
                    for rect in rects:
                        images.append(PdfImage(page=index + 1, xref=xref,
                                               bbox=tuple(rect), image=pil))
                else:
                    images.append(PdfImage(page=index + 1, xref=xref,
                                           bbox=None, image=pil))
        self._images = images
        return images

    def _xref_to_pil(self, xref: int) -> Image.Image | None:
        try:
            pix = fitz.Pixmap(self.doc, xref)
            if pix.colorspace is None:  # stencil/mask
                return None
            if pix.n - pix.alpha >= 4:  # CMYK o simili -> RGB
                pix = fitz.Pixmap(fitz.csRGB, pix)
            if min(pix.width, pix.height) < _MIN_IMG_DIM:
                return None
            return Image.open(io.BytesIO(pix.tobytes("png"))).convert("RGB")
        except Exception:
            return None

    def raster_page(self, page_no: int, zoom: float = 1.5,
                    cache: bool = True) -> Image.Image:
        """Rasterizza una pagina (1-based); cache per (pagina, zoom)."""
        key = (page_no, zoom)
        if key in self._raster_cache:
            return self._raster_cache[key]
        fpage = self.doc[page_no - 1]
        pix = fpage.get_pixmap(matrix=fitz.Matrix(zoom, zoom))
        image = Image.open(io.BytesIO(pix.tobytes("png"))).convert("RGB")
        if cache:
            self._raster_cache[key] = image
        return image
