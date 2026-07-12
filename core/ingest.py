"""Scansione della cartella materiale e classificazione dei file (R1).

- cartelle numerate ``NN_Nome`` -> articolo (associazione per prefisso numerico);
- il docx dell'articolo e' l'unico docx nella cartella (se piu' d'uno: candidati,
  la UI chiede all'utente);
- immagini classificate contenuto vs foto autore per euristica su nome
  cartella/file (``autor*``, ``foto*``), con override manuale in UI.
"""

from __future__ import annotations

import re
from pathlib import Path

from pydantic import BaseModel

IMG_EXTS = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".gif",
            ".wmf", ".emf", ".eps", ".pdf"}

_AUTHOR_HINTS = ("autor", "foto")
_FOLDER_NO_RE = re.compile(r"^(\d+)")
# docx ausiliari osservati nel materiale reale: non sono l'articolo
_AUX_DOCX_RE = re.compile(r"didascalie|foto[_ ]?autori|strilli", re.IGNORECASE)


def is_aux_docx(path: Path) -> bool:
    """Docx di corredo (didascalie, foto autori, strilli), non l'articolo."""
    return bool(_AUX_DOCX_RE.search(path.stem))


class ArticleFolder(BaseModel):
    article_no: int
    name: str
    path: Path
    docx_candidates: list[Path] = []
    docx: Path | None = None          # valorizzato se il candidato e' unico
    content_images: list[Path] = []
    author_photos: list[Path] = []


class Material(BaseModel):
    root: Path
    indice_path: Path | None = None
    articles: list[ArticleFolder] = []


def _is_author_photo(img: Path, article_root: Path) -> bool:
    """Euristica: cartella o nome file che inizia con autor*/foto*."""
    rel = img.relative_to(article_root)
    for part in rel.parts[:-1]:
        if part.lower().startswith(_AUTHOR_HINTS):
            return True
    return img.stem.lower().startswith(_AUTHOR_HINTS)


def scan_material(root: str | Path) -> Material:
    root = Path(root)
    if not root.is_dir():
        raise FileNotFoundError(f"Cartella materiale non trovata: {root}")

    # Indice: docx alla radice con "indice" nel nome, altrimenti un docx qualsiasi
    root_docx = [p for p in root.glob("*.docx") if not p.name.startswith("~$")]
    indice = next((p for p in root_docx if "indice" in p.stem.lower()), None)
    if indice is None and len(root_docx) == 1:
        indice = root_docx[0]

    articles: list[ArticleFolder] = []
    for folder in sorted(root.iterdir()):
        if not folder.is_dir():
            continue
        m = _FOLDER_NO_RE.match(folder.name)
        if not m:
            continue
        article_no = int(m.group(1))

        docx_candidates = sorted(
            p for p in folder.rglob("*.docx") if not p.name.startswith("~$")
        )
        # se escludendo i docx ausiliari (didascalie, foto autori...) resta
        # un solo candidato, e' l'articolo: niente richiesta all'utente
        primary = [p for p in docx_candidates if not is_aux_docx(p)]
        auto_docx = (primary[0] if len(primary) == 1
                     else docx_candidates[0] if len(docx_candidates) == 1
                     else None)
        content: list[Path] = []
        photos: list[Path] = []
        for img in sorted(folder.rglob("*")):
            if not img.is_file() or img.suffix.lower() not in IMG_EXTS:
                continue
            # un .pdf alla radice della cartella e' quasi certamente una
            # bozza/prova dell'articolo, non una figura da cercare in C3
            if img.suffix.lower() == ".pdf" and img.parent == folder:
                continue
            if _is_author_photo(img, folder):
                photos.append(img)
            else:
                content.append(img)

        articles.append(ArticleFolder(
            article_no=article_no,
            name=folder.name,
            path=folder,
            docx_candidates=docx_candidates,
            docx=auto_docx,
            content_images=content,
            author_photos=photos,
        ))

    articles.sort(key=lambda a: a.article_no)
    return Material(root=root, indice_path=indice, articles=articles)
