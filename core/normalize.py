"""Unica funzione di normalizzazione testo, usata ovunque (docx, PDF, indice).

Regole (vedi specifica §C2):
- NFKC, minuscole
- de-sillabazione (``-\\n`` -> fusione), rimozione soft-hyphen (U+00AD)
- legature tipografiche (fi, fl, ff, ...) -> lettere semplici
- apostrofi/virgolette tipografiche -> dritte
- trattini en/em -> ``-``
- collasso whitespace (incl. NBSP)
"""

from __future__ import annotations

import re
import unicodedata

SOFT_HYPHEN = "­"

_LIGATURES = {
    "ﬀ": "ff",
    "ﬁ": "fi",
    "ﬂ": "fl",
    "ﬃ": "ffi",
    "ﬄ": "ffl",
    "ﬅ": "ft",
    "ﬆ": "st",
}

_QUOTES = {
    "’": "'",
    "‘": "'",
    "‛": "'",
    "“": '"',
    "”": '"',
    "„": '"',
    "«": '"',
    "»": '"',
}

_DASHES_RE = re.compile(r"[‐‑‒–—―−]")
# parentesi unificate: l'OCR confonde spesso ( ) con [ ] { }
_BRACKETS = {"[": "(", "{": "(", "]": ")", "}": ")"}
_WS_RE = re.compile(r"\s+")
# sillabazione a fine riga: parola-\n continua -> fusione
_HYPHEN_EOL_RE = re.compile(r"(\w)-\s*\n\s*(\w)")


def dehyphenate(text: str) -> str:
    """Fonde le parole spezzate da sillabazione a fine riga."""
    return _HYPHEN_EOL_RE.sub(r"\1\2", text)


def normalize(text: str | None) -> str:
    """Normalizzazione condivisa. Idempotente."""
    if not text:
        return ""
    text = text.replace(SOFT_HYPHEN, "")
    text = dehyphenate(text)
    for src, dst in _LIGATURES.items():
        text = text.replace(src, dst)
    for src, dst in _QUOTES.items():
        text = text.replace(src, dst)
    for src, dst in _BRACKETS.items():
        text = text.replace(src, dst)
    text = unicodedata.normalize("NFKC", text)
    text = _DASHES_RE.sub("-", text)
    text = text.lower()
    text = _WS_RE.sub(" ", text)
    return text.strip()


def canon_role(role: str | None) -> str:
    """Forma canonica di un ruolo: senza punti/spazi, minuscolo (``Ing.`` -> ``ing``)."""
    if not role:
        return ""
    return re.sub(r"[.\s]", "", role).lower()


def build_role_regex(roles: list[str]) -> re.Pattern:
    """Regex che matcha un ruolo (con o senza punti) all'inizio di una stringa.

    ``["Ing.", "P.I."]`` -> matcha ``Ing.``, ``ing``, ``P.I.``, ``pi`` ...
    """
    pieces = []
    for role in sorted(roles, key=len, reverse=True):
        base = role.rstrip(".")
        piece = re.escape(base).replace(r"\.", r"\.?")
        pieces.append(piece)
    return re.compile(rf"^\s*({'|'.join(pieces)})\.?\s+", re.IGNORECASE)
