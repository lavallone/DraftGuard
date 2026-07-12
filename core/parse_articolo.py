"""Parser dell'articolo.docx -> ArticleSource.

Estrae: testata (titolo, autori), campi ``Revisionato da:``/``Commissione:``,
corpo del testo (paragrafi + celle delle tabelle, in ordine di documento),
didascalie, immagini incorporate (word/media/).
"""

from __future__ import annotations

import re
import tempfile
import zipfile
from pathlib import Path

import docx
from docx.oxml.ns import qn
from docx.table import Table
from docx.text.paragraph import Paragraph
from pydantic import BaseModel

from core.config import Config
from core.normalize import build_role_regex
from core.parse_indice import Author, parse_authors_line

# valore opzionale: nei docx reali l'etichetta puo' stare su un paragrafo
# e il valore su quello successivo
REVISIONATO_RE = re.compile(r"revisionat[oa]\s+da\s*:\s*(.*)", re.IGNORECASE)
COMMISSIONE_RE = re.compile(r"commissione\s*:\s*(.*)", re.IGNORECASE)
A_CURA_DI_RE = re.compile(r"^\s*a\s+cura\s+di\b", re.IGNORECASE)

_MEDIA_EXTS = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".gif",
               ".wmf", ".emf"}
_HEAD_PARAGRAPHS = 15   # zona in cui cercare autori in testata
_MAX_AUTHOR_LINE = 120  # una riga autori e' corta


class ArticleSource(BaseModel):
    path: Path
    title_guess: str | None = None
    authors: list[Author] = []
    author_lines: list[str] = []
    revisionato_da: str | None = None
    commissione: str | None = None
    paragraphs: list[str] = []      # corpo in ordine, incluse celle tabella
    didascalie: list[str] = []
    embedded_images: list[Path] = []


def _iter_body_texts(document) -> list[str]:
    """Paragrafi e celle tabella nell'ordine del documento (spec §1.3)."""
    texts: list[str] = []
    body = document.element.body
    for child in body.iterchildren():
        if child.tag == qn("w:p"):
            text = Paragraph(child, document).text.strip()
            if text:
                texts.append(text)
        elif child.tag == qn("w:tbl"):
            table = Table(child, document)
            seen_cells = set()
            for row in table.rows:
                for cell in row.cells:
                    # celle unite compaiono piu' volte
                    if cell._tc in seen_cells:
                        continue
                    seen_cells.add(cell._tc)
                    for p in cell.paragraphs:
                        text = p.text.strip()
                        if text:
                            texts.append(text)
    return texts


def extract_embedded_images(docx_path: Path, out_dir: Path | None = None) -> list[Path]:
    """Estrae word/media/* dal docx in una cartella temporanea."""
    if out_dir is None:
        out_dir = Path(tempfile.mkdtemp(prefix="bozza_media_"))
    out_dir.mkdir(parents=True, exist_ok=True)
    extracted: list[Path] = []
    with zipfile.ZipFile(docx_path) as zf:
        for name in zf.namelist():
            if not name.startswith("word/media/"):
                continue
            suffix = Path(name).suffix.lower()
            if suffix not in _MEDIA_EXTS:
                continue
            target = out_dir / f"{docx_path.stem}_{Path(name).name}"
            target.write_bytes(zf.read(name))
            extracted.append(target)
    return extracted


def parse_articolo(path: str | Path, config: Config,
                   media_dir: Path | None = None) -> ArticleSource:
    path = Path(path)
    document = docx.Document(str(path))
    role_re = build_role_regex(config.ruoli)
    caption_re = re.compile(config.didascalie.pattern, re.IGNORECASE)

    texts = _iter_body_texts(document)
    source = ArticleSource(path=path)

    # indici dei paragrafi "consumati" come valore di un'etichetta
    # (Revisionato da:/Commissione: su un paragrafo, valore sul successivo):
    # vanno esclusi dal titolo tanto quanto l'etichetta stessa, altrimenti
    # il valore (es. il nome della commissione) viene scambiato per titolo
    value_indices: set[int] = set()

    def next_nonempty_idx(i: int) -> int | None:
        for j in range(i + 1, min(i + 3, len(texts))):
            if texts[j].strip():
                return j
        return None

    def resolve_label_value(i: int, inline: str) -> str | None:
        """Valore di un'etichetta a due punti: sulla stessa riga se presente,
        altrimenti sul primo paragrafo non vuoto successivo (e ne segna
        l'indice come consumato, cosi' non diventa un falso titolo)."""
        if inline.strip():
            return inline.strip()
        idx = next_nonempty_idx(i)
        if idx is None:
            return None
        value_indices.add(idx)
        return texts[idx].strip()

    for i, text in enumerate(texts):
        m = REVISIONATO_RE.search(text)
        if m and source.revisionato_da is None:
            source.revisionato_da = resolve_label_value(i, m.group(1))
        m = COMMISSIONE_RE.search(text)
        if m and source.commissione is None:
            source.commissione = resolve_label_value(i, m.group(1))

        if caption_re.match(text):
            source.didascalie.append(text)

        is_head_meta = (A_CURA_DI_RE.match(text)
                        or REVISIONATO_RE.search(text)
                        or COMMISSIONE_RE.search(text)
                        or i in value_indices)
        if (i < _HEAD_PARAGRAPHS and len(text) <= _MAX_AUTHOR_LINE
                and role_re.match(text)):
            source.author_lines.append(text)
            source.authors.extend(parse_authors_line(text, role_re))
        elif (source.title_guess is None and not is_head_meta
              and len(text) >= 15):
            # il titolo e' il primo paragrafo "vero" della testata: nei docx
            # reali puo' essere preceduto da "A cura di:" e righe autori
            source.title_guess = text

    source.paragraphs = texts
    source.embedded_images = extract_embedded_images(path, media_dir)
    return source
