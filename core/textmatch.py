"""Ricerca fuzzy di un frammento normalizzato nelle pagine del PDF, con
localizzazione (pagina, bbox del blocco, estratto trovato).

Usato da C1 (autori, campi) e C2 (frasi/paragrafi).
"""

from __future__ import annotations

from dataclasses import dataclass

from rapidfuzz import fuzz

from core.pdf_extract import PdfPage


@dataclass
class Match:
    score: float
    page: int | None = None
    bbox: tuple[float, float, float, float] | None = None
    excerpt: str | None = None      # sottostringa (normalizzata) trovata nel PDF


def _union_bbox(bboxes: list[tuple]) -> tuple | None:
    if not bboxes:
        return None
    return (min(b[0] for b in bboxes), min(b[1] for b in bboxes),
            max(b[2] for b in bboxes), max(b[3] for b in bboxes))


def best_match(needle_norm: str, pages: list[PdfPage]) -> Match:
    """Best ``partial_ratio`` di ``needle_norm`` sul testo delle pagine date."""
    best = Match(score=0.0)
    if not needle_norm:
        return best
    for page in pages:
        if not page.norm_text:
            continue
        alignment = fuzz.partial_ratio_alignment(needle_norm, page.norm_text)
        if alignment is None or alignment.score <= best.score:
            continue
        blocks = page.blocks_in_span(alignment.dest_start, alignment.dest_end)
        best = Match(
            score=alignment.score,
            page=page.number,
            bbox=_union_bbox([b.bbox for b in blocks]),
            excerpt=page.norm_text[alignment.dest_start:alignment.dest_end],
        )
        if best.score >= 100:
            break
    return best
