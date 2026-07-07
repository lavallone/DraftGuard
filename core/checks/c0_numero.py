"""C0 — Numero rivista/quaderno.

Cerca ogni occorrenza del pattern numero/anno in testatine, pie' di pagina
(bande alte/basse della pagina) e copertina (pagina 1 per intero), e la
confronta col numero atteso dall'indice.
"""

from __future__ import annotations

import re

from core.config import Config
from core.findings import FindingCollector
from core.pdf_extract import PdfDoc

_BAND_FRACTION = 0.12  # testatina/pie' di pagina = 12% alto/basso


def _patterns(config: Config) -> list[re.Pattern]:
    return [
        re.compile(config.rivista.pattern_numero),
        # varianti: "n. 2 – 2026", "N° 2/2026"
        re.compile(r"n\.?\s*[°º]?\s*(\d+)\s*[/\-–—]\s*(\d{4})", re.IGNORECASE),
    ]


def check_c0(pdf: PdfDoc, expected_numero: str, expected_anno: str,
             config: Config, findings: FindingCollector) -> None:
    patterns = _patterns(config)
    occurrences: list[tuple[int, tuple, str, str]] = []  # (page, bbox, num, anno)

    for page in pdf.pages:
        top = page.height * _BAND_FRACTION
        bottom = page.height * (1 - _BAND_FRACTION)
        for block in page.blocks:
            in_band = block.bbox[3] <= top or block.bbox[1] >= bottom
            if page.number != 1 and not in_band:
                continue
            # dedup sulla posizione delle cifre: i due pattern possono
            # matchare la stessa occorrenza con span complessivi diversi
            seen_digits: set[tuple[int, int]] = set()
            for pattern in patterns:
                for m in pattern.finditer(block.text):
                    key = (m.start(1), m.end(2))
                    if key in seen_digits:
                        continue
                    seen_digits.add(key)
                    occurrences.append(
                        (page.number, block.bbox, m.group(1), m.group(2)))

    correct = 0
    values_found: set[str] = set()
    for page_no, bbox, num, anno in occurrences:
        values_found.add(f"{num}/{anno}")
        if num == expected_numero and anno == expected_anno:
            correct += 1
        else:
            findings.add(
                check="C0", severity="ERROR", page=page_no, bbox=bbox,
                expected=f"{expected_numero}/{expected_anno}",
                found=f"{num}/{anno}",
                message=(f"Numero rivista errato a pag. {page_no}: trovato "
                         f"{num}/{anno}, atteso {expected_numero}/{expected_anno}."),
            )

    if len(values_found) > 1:
        findings.add(
            check="C0", severity="WARNING",
            expected=f"{expected_numero}/{expected_anno}",
            found=", ".join(sorted(values_found)),
            message=("Occorrenze del numero rivista incoerenti tra loro: "
                     + ", ".join(sorted(values_found)) + "."),
        )

    findings.add(
        check="C0", severity="INFO",
        expected=f"{expected_numero}/{expected_anno}",
        found=f"{correct} occorrenze corrette",
        message=(f"Numero rivista {expected_numero}/{expected_anno}: "
                 f"{correct} occorrenze corrette in testatine/pie' di pagina."),
    )
