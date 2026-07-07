"""Modello Finding (pydantic) + collettore con id progressivi."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel

CheckId = Literal[
    "C0",
    "C1_TITOLO",
    "C1_AUTORE",
    "C1_RUOLO",
    "C1_REVISIONE",
    "C1_COMMISSIONE",
    "C1_FOTO",
    "C2_TESTO",
    "C3_IMMAGINE",
    "C3_DIDASCALIA",
    "SEGMENTAZIONE",
    "INGESTIONE",
]

Severity = Literal["ERROR", "WARNING", "INFO"]

_SEV_ORDER = {"ERROR": 0, "WARNING": 1, "INFO": 2}


class Finding(BaseModel):
    id: str
    check: CheckId
    severity: Severity
    article_no: int | None = None   # None per C0 / globali
    page: int | None = None         # 1-based; None se non localizzabile
    bbox: tuple[float, float, float, float] | None = None
    expected: str = ""              # cosa dice il materiale (o path immagine)
    found: str | None = None        # cosa c'e' nel PDF (None = mancante)
    score: float | None = None      # similarita' del best match
    message: str = ""               # descrizione leggibile in italiano


class FindingCollector:
    """Colleziona Finding assegnando id progressivi."""

    def __init__(self) -> None:
        self.items: list[Finding] = []
        self._n = 0

    def add(self, **kwargs) -> Finding:
        self._n += 1
        finding = Finding(id=f"F{self._n:04d}", **kwargs)
        self.items.append(finding)
        return finding

    def sorted(self) -> list[Finding]:
        return sorted(
            self.items,
            key=lambda f: (
                _SEV_ORDER[f.severity],
                f.article_no if f.article_no is not None else -1,
                f.page if f.page is not None else 10**6,
            ),
        )

    def counts(self) -> dict[str, int]:
        out = {"ERROR": 0, "WARNING": 0, "INFO": 0}
        for f in self.items:
            out[f.severity] += 1
        return out
