"""Parser dell'Indice.docx -> numero rivista + IndexEntry[].

Requisito R2: i run di Word sono frammentati arbitrariamente. Il parser lavora
sul testo concatenato del paragrafo e considera il paragrafo grassetto/corsivo
se la maggioranza dei caratteri lo e'.
"""

from __future__ import annotations

import re
from pathlib import Path

import docx
from pydantic import BaseModel

from core.config import Config
from core.normalize import build_role_regex, normalize

_AUTHOR_SPLIT_RE = re.compile(r"\s*,\s*|\s+ed?\s+")


class Author(BaseModel):
    role: str | None = None
    name: str
    raw: str


class IndexEntry(BaseModel):
    article_no: int
    title: str
    authors: list[Author] = []
    author_lines: list[str] = []


class Indice(BaseModel):
    numero: str | None = None
    anno: str | None = None
    header_raw: str | None = None
    entries: list[IndexEntry] = []

    @property
    def numero_completo(self) -> str | None:
        if self.numero and self.anno:
            return f"{self.numero}/{self.anno}"
        return None


def _fmt_ratio(paragraph, attr: str) -> float:
    """Frazione dei caratteri del paragrafo con l'attributo (bold/italic) attivo.

    I run con attributo None ereditano dallo stile del paragrafo.
    """
    style_val = None
    try:
        style_val = getattr(paragraph.style.font, attr)
    except AttributeError:
        pass
    total = 0
    hit = 0
    for run in paragraph.runs:
        text = run.text
        if not text.strip():
            continue
        val = getattr(run.font, attr)
        if val is None:
            val = style_val
        total += len(text)
        if val:
            hit += len(text)
    return hit / total if total else 0.0


def parse_authors_line(line: str, role_re: re.Pattern) -> list[Author]:
    authors: list[Author] = []
    for part in _AUTHOR_SPLIT_RE.split(line.strip()):
        part = part.strip()
        if not part:
            continue
        m = role_re.match(part)
        if m:
            role = m.group(0).strip()
            name = part[m.end():].strip()
        else:
            role = None
            name = part
        if name:
            authors.append(Author(role=role, name=name, raw=part))
    return authors


def parse_indice(path: str | Path, config: Config) -> Indice:
    doc = docx.Document(str(path))
    role_re = build_role_regex(config.ruoli)
    numero_re = re.compile(config.rivista.pattern_numero)

    result = Indice()
    current: IndexEntry | None = None

    for paragraph in doc.paragraphs:
        # R2: testo concatenato del paragrafo, mai i singoli run
        text = paragraph.text.replace("\t", " ").strip()
        text = re.sub(r"\s{2,}", " ", text)
        if not text:
            continue

        bold = _fmt_ratio(paragraph, "bold") > 0.5
        italic = _fmt_ratio(paragraph, "italic") > 0.5

        # intestazione: "Indice Rivista 2/2026" (prima del primo titolo)
        if result.numero is None and not result.entries:
            m = numero_re.search(text)
            if m and ("indice" in normalize(text) or bold):
                result.numero, result.anno = m.group(1), m.group(2)
                result.header_raw = text
                continue

        if bold and not italic:
            if current is not None and not current.authors:
                # titolo spezzato su piu' paragrafi grassetto
                current.title = f"{current.title} {text}".strip()
            else:
                current = IndexEntry(
                    article_no=len(result.entries) + 1, title=text
                )
                result.entries.append(current)
        elif italic and current is not None:
            current.author_lines.append(text)
            current.authors.extend(parse_authors_line(text, role_re))
        # altri paragrafi (note, righe vuote formattate) ignorati

    return result
