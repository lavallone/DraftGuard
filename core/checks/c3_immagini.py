"""C3 — Presenza immagini (+ didascalie).

Pipeline a 3 livelli, dal piu' economico al piu' costoso:
1. pHash 16x16 (distanza Hamming <= soglia match / >= soglia no-match);
2. ORB + BFMatcher con omografia (robusto a crop/resize — obbligatorio per le
   foto autore, spesso ritagliate anche circolari);
3. template matching sulla pagina rasterizzata (mitigazione per figure
   convertite in vettoriale). Il livello LLM multimodale e' opzionale e off.

Didascalie: controllo soft (max WARNING) — presenza fuzzy, adiacenza al bbox
dell'immagine, sequenza numerica per tipo (Fig. 1, 2, 3... senza buchi).

La pipeline a step separa due usi dello stesso motore di matching:
``check_author_photos`` (step 1, intestazione articolo: solo foto autore ->
C1_FOTO) e ``check_content_images`` (step 2.2, corpo articolo: immagini di
contenuto + didascalie -> C3_IMMAGINE/C3_DIDASCALIA). ``check_c3`` resta
disponibile come scorciatoia combinata per uso non interattivo e test.
"""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

import cv2
import imagehash
import numpy as np
from PIL import Image

from core.config import Config
from core.findings import FindingCollector
from core.ingest import ArticleFolder
from core.normalize import normalize
from core.parse_articolo import ArticleSource
from core.parse_indice import IndexEntry
from core.pdf_extract import PdfDoc, PdfImage
from core.segment import ArticleRange
from core.textmatch import best_match

_HASH_SIZE = 16
_MAX_DIM = 800            # ridimensionamento prima di hash/ORB
_ORB_FEATURES = 1500
_LOWE_RATIO = 0.75
_TEMPLATE_THRESHOLD = 0.78
_TEMPLATE_SCALES = (0.4, 0.6, 0.8, 1.0)
_DEDUP_DISTANCE = 2


@dataclass
class MaterialImage:
    path: Path
    kind: str                     # "content" | "author" | "embedded"
    image: Image.Image
    phash: imagehash.ImageHash


def load_image(path: Path) -> Image.Image | None:
    """Carica qualunque formato comune; eps/pdf rasterizzati con PyMuPDF."""
    try:
        if path.suffix.lower() in {".eps", ".pdf"}:
            import fitz
            with fitz.open(str(path)) as doc:
                pix = doc[0].get_pixmap(matrix=fitz.Matrix(2, 2))
                import io
                img = Image.open(io.BytesIO(pix.tobytes("png")))
        else:
            img = Image.open(path)
            img.load()
        if img.mode in ("RGBA", "LA", "P"):
            # trasparenza (foto autore circolari) su fondo bianco
            img = img.convert("RGBA")
            bg = Image.new("RGB", img.size, (255, 255, 255))
            bg.paste(img, mask=img.split()[-1])
            img = bg
        img = img.convert("RGB")
        if max(img.size) > _MAX_DIM:
            ratio = _MAX_DIM / max(img.size)
            img = img.resize((max(1, int(img.width * ratio)),
                              max(1, int(img.height * ratio))))
        return img
    except Exception:
        return None


def _gray(img: Image.Image, max_dim: int = _MAX_DIM) -> np.ndarray:
    if max(img.size) > max_dim:
        ratio = max_dim / max(img.size)
        img = img.resize((max(1, int(img.width * ratio)),
                          max(1, int(img.height * ratio))))
    return cv2.cvtColor(np.array(img), cv2.COLOR_RGB2GRAY)


def orb_match(img_a: Image.Image, img_b: Image.Image, min_inliers: int) -> bool:
    """Livello 2: ORB + ratio test di Lowe + omografia RANSAC."""
    orb = cv2.ORB_create(nfeatures=_ORB_FEATURES)
    kp_a, des_a = orb.detectAndCompute(_gray(img_a), None)
    kp_b, des_b = orb.detectAndCompute(_gray(img_b), None)
    if des_a is None or des_b is None or len(kp_a) < 8 or len(kp_b) < 8:
        return False
    bf = cv2.BFMatcher(cv2.NORM_HAMMING)
    try:
        matches = bf.knnMatch(des_a, des_b, k=2)
    except cv2.error:
        return False
    good = [m for pair in matches if len(pair) == 2
            for m, n in [pair] if m.distance < _LOWE_RATIO * n.distance]
    if len(good) < max(min_inliers, 4):
        return False
    src = np.float32([kp_a[m.queryIdx].pt for m in good]).reshape(-1, 1, 2)
    dst = np.float32([kp_b[m.trainIdx].pt for m in good]).reshape(-1, 1, 2)
    homography, mask = cv2.findHomography(src, dst, cv2.RANSAC, 5.0)
    if homography is None or mask is None:
        return False
    return int(mask.sum()) >= min_inliers


def template_match(needle: Image.Image, page_raster: Image.Image) -> bool:
    """Livello 3: template matching multi-scala sulla pagina rasterizzata."""
    page_gray = _gray(page_raster, max_dim=1600)
    for scale in _TEMPLATE_SCALES:
        w = int(needle.width * scale)
        h = int(needle.height * scale)
        if w < 24 or h < 24 or w >= page_gray.shape[1] or h >= page_gray.shape[0]:
            continue
        tpl = cv2.resize(_gray(needle), (w, h))
        result = cv2.matchTemplate(page_gray, tpl, cv2.TM_CCOEFF_NORMED)
        if result.max() >= _TEMPLATE_THRESHOLD:
            return True
    return False


def _load_material_images(folder: ArticleFolder, source: ArticleSource | None,
                          findings: FindingCollector,
                          article_no: int,
                          kinds: frozenset[str]) -> list[MaterialImage]:
    sources: list[tuple[Path, str]] = []
    if "content" in kinds:
        sources += [(p, "content") for p in folder.content_images]
    if "author" in kinds:
        sources += [(p, "author") for p in folder.author_photos]
    if "embedded" in kinds and source is not None:
        sources += [(p, "embedded") for p in source.embedded_images]

    items: list[MaterialImage] = []
    for path, kind in sources:
        img = load_image(path)
        if img is None:
            findings.add(
                check="C3_IMMAGINE", severity="INFO", article_no=article_no,
                expected=str(path),
                message=(f"Art. {article_no}: immagine «{path.name}» non "
                         "leggibile (formato non supportato?) — esclusa."),
            )
            continue
        items.append(MaterialImage(
            path=path, kind=kind, image=img,
            phash=imagehash.phash(img, hash_size=_HASH_SIZE)))

    # dedup per hash percettivo: le immagini della cartella spesso coincidono
    # con quelle incorporate nel docx (i file su disco hanno precedenza)
    deduped: list[MaterialImage] = []
    for item in sorted(items, key=lambda x: x.kind == "embedded"):
        if any(item.phash - kept.phash <= _DEDUP_DISTANCE for kept in deduped):
            continue
        deduped.append(item)
    return deduped


_AUTHOR_ONLY = frozenset({"author"})
_CONTENT_KINDS = frozenset({"content", "embedded"})
_ALL_KINDS = _AUTHOR_ONLY | _CONTENT_KINDS


def check_author_photos(entry: IndexEntry, source: ArticleSource | None,
                        folder: ArticleFolder | None, rng: ArticleRange,
                        pdf: PdfDoc, config: Config,
                        findings: FindingCollector) -> None:
    """Step 1 (intestazione articolo): solo le foto autore -> C1_FOTO.
    Separata dalle immagini di contenuto perche' appartiene al controllo
    "intestazione" (titolo/autori/foto), da validare prima di passare al
    corpo dell'articolo (testo/immagini, step 2)."""
    _check_images(entry, source, folder, rng, pdf, config, findings,
                 kinds=_AUTHOR_ONLY, check_captions=False)


def check_content_images(entry: IndexEntry, source: ArticleSource | None,
                         folder: ArticleFolder | None, rng: ArticleRange,
                         pdf: PdfDoc, config: Config,
                         findings: FindingCollector) -> None:
    """Step 2.2 (corpo articolo): immagini di contenuto + didascalie ->
    C3_IMMAGINE, C3_DIDASCALIA."""
    _check_images(entry, source, folder, rng, pdf, config, findings,
                 kinds=_CONTENT_KINDS, check_captions=True)


def check_c3(entry: IndexEntry, source: ArticleSource | None,
             folder: ArticleFolder | None, rng: ArticleRange, pdf: PdfDoc,
             config: Config, findings: FindingCollector) -> None:
    """Foto autore + immagini di contenuto + didascalie in un solo passo
    (comodo per uso non interattivo / test); la pipeline a step separa
    ``check_author_photos`` (step 1) da ``check_content_images`` (step 2.2)."""
    _check_images(entry, source, folder, rng, pdf, config, findings,
                 kinds=_ALL_KINDS, check_captions=True)


def _check_images(entry: IndexEntry, source: ArticleSource | None,
                  folder: ArticleFolder | None, rng: ArticleRange,
                  pdf: PdfDoc, config: Config, findings: FindingCollector,
                  kinds: frozenset[str], check_captions: bool) -> None:
    soglie = config.soglie
    article_no = entry.article_no
    if folder is None:
        return

    material = _load_material_images(folder, source, findings, article_no,
                                     kinds)
    all_pdf_images = pdf.extract_images()
    range_imgs = [p for p in all_pdf_images
                  if rng.start <= p.page <= rng.end]
    hash_cache: dict[int, imagehash.ImageHash] = {}

    def phash_of(pdf_img: PdfImage) -> imagehash.ImageHash:
        if pdf_img.xref not in hash_cache:
            hash_cache[pdf_img.xref] = imagehash.phash(
                pdf_img.image, hash_size=_HASH_SIZE)
        return hash_cache[pdf_img.xref]

    matched_pdf: list[tuple[MaterialImage, PdfImage]] = []

    for item in material:
        match = _find_match(item, range_imgs, phash_of, soglie)
        if match is None:
            # livello 3: template matching sulle pagine del range
            page_found = None
            for page_no in range(rng.start, rng.end + 1):
                if template_match(item.image, pdf.raster_page(page_no)):
                    page_found = page_no
                    break
            if page_found is not None:
                findings.add(
                    check="C3_IMMAGINE", severity="INFO",
                    article_no=article_no, page=page_found,
                    expected=str(item.path),
                    message=(f"Art. {article_no}: «{item.path.name}» trovata "
                             f"a pag. {page_found} via template matching "
                             "(probabile ridisegno/conversione)."),
                )
                continue
            # fuori range? (loghi, foto autore anche nel sommario)
            outside = _find_match(
                item, [p for p in all_pdf_images
                       if not (rng.start <= p.page <= rng.end)],
                phash_of, soglie)
            if outside is not None:
                findings.add(
                    check="C1_FOTO" if item.kind == "author" else "C3_IMMAGINE",
                    severity="WARNING", article_no=article_no,
                    page=outside.page, bbox=outside.bbox,
                    expected=str(item.path),
                    message=(f"Art. {article_no}: «{item.path.name}» trovata "
                             f"solo fuori dalle pagine dell'articolo "
                             f"(pag. {outside.page})."),
                )
                continue
            _report_missing(item, article_no, rng, range_imgs, findings)
        else:
            matched_pdf.append((item, match))

    if check_captions and source is not None:
        _check_captions(entry, source, rng, pdf, matched_pdf, config, findings)


def _find_match(item: MaterialImage, candidates: list[PdfImage],
                phash_of, soglie) -> PdfImage | None:
    """Livelli 1 (pHash) e 2 (ORB) della pipeline."""
    if not candidates:
        return None
    scored = sorted(((item.phash - phash_of(c), c) for c in candidates),
                    key=lambda t: t[0])
    best_dist, best = scored[0]
    if best_dist <= soglie.phash_match:
        return best
    # zona grigia o no-match: ORB sui candidati piu' vicini (per le foto
    # autore ritagliate il pHash fallisce sempre -> ORB obbligatorio)
    for dist, candidate in scored[:5]:
        if orb_match(item.image, candidate.image, soglie.orb_min_inliers):
            return candidate
    return None


def _report_missing(item: MaterialImage, article_no: int, rng: ArticleRange,
                    range_imgs: list[PdfImage],
                    findings: FindingCollector) -> None:
    # su bozza rasterizzata (pagine OCR) il matching pixel confronta le
    # figure con strisce di pagina intera: un mancato match non e' certezza
    if item.kind == "author":
        findings.add(
            check="C1_FOTO",
            severity="WARNING" if rng.ocr_mode else "ERROR",
            article_no=article_no,
            page=rng.start, expected=str(item.path),
            message=(f"Art. {article_no}: foto autore «{item.path.name}» non "
                     f"trovata nelle pagine {rng.start}–{rng.end} "
                     "(verificati pHash, ORB e template matching)"
                     + (" — bozza rasterizzata, verificare a occhio"
                        if rng.ocr_mode else "") + "."),
        )
    elif range_imgs and not rng.ocr_mode:
        findings.add(
            check="C3_IMMAGINE", severity="ERROR", article_no=article_no,
            page=rng.start, expected=str(item.path),
            message=(f"Art. {article_no}: immagine «{item.path.name}» "
                     f"mancante nelle pagine {rng.start}–{rng.end}."),
        )
    else:
        # bozza rasterizzata, oppure nessuna immagine raster nel range
        # (probabile conversione vettoriale): non e' un ERROR certo
        reason = ("bozza rasterizzata" if rng.ocr_mode
                  else "possibile conversione vettoriale")
        findings.add(
            check="C3_IMMAGINE", severity="WARNING", article_no=article_no,
            page=rng.start, expected=str(item.path),
            message=(f"Art. {article_no}: «{item.path.name}» non trovata "
                     f"({reason}) — verificare a occhio."),
        )


# ---------------------------------------------------------------- didascalie

def _check_captions(entry: IndexEntry, source: ArticleSource,
                    rng: ArticleRange, pdf: PdfDoc,
                    matched: list[tuple[MaterialImage, PdfImage]],
                    config: Config, findings: FindingCollector) -> None:
    article_no = entry.article_no
    pages = pdf.pages[rng.start - 1: rng.end]

    if not source.didascalie:
        findings.add(
            check="C3_DIDASCALIA", severity="INFO", article_no=article_no,
            message=(f"Art. {article_no}: il docx non contiene didascalie — "
                     "nessun controllo didascalie."),
        )
        return

    # 1. presenza fuzzy delle didascalie del docx (max WARNING)
    for caption in source.didascalie:
        m = best_match(normalize(caption), pages)
        if m.score < config.soglie.frase_warning:
            findings.add(
                check="C3_DIDASCALIA", severity="WARNING",
                article_no=article_no, page=m.page, bbox=m.bbox,
                expected=caption, found=m.excerpt, score=m.score,
                message=(f"Art. {article_no}: didascalia «{caption[:80]}» non "
                         f"trovata nel PDF (best match {m.score:.0f})."),
            )

    # 2. blocco-didascalia adiacente a ogni immagine matchata
    caption_re = re.compile(config.didascalie.pattern, re.IGNORECASE)
    max_dist = config.didascalie.distanza_max_pt
    for item, pdf_img in matched:
        if item.kind == "author" or pdf_img.bbox is None:
            continue
        page = pdf.pages[pdf_img.page - 1]
        if not _has_adjacent_caption(page, pdf_img.bbox, caption_re, max_dist):
            findings.add(
                check="C3_DIDASCALIA", severity="WARNING",
                article_no=article_no, page=pdf_img.page, bbox=pdf_img.bbox,
                expected=str(item.path),
                message=(f"Art. {article_no}: nessuna didascalia adiacente "
                         f"all'immagine «{item.path.name}» a "
                         f"pag. {pdf_img.page}."),
            )

    # 3. sequenza numerica per tipo (Fig. 1, 2, 3... senza buchi ne' duplicati)
    _check_caption_sequence(article_no, pages, config, findings)


def _has_adjacent_caption(page, bbox, caption_re, max_dist: float) -> bool:
    x0, y0, x1, y1 = bbox
    for block in page.blocks:
        if not caption_re.match(block.text.strip()):
            continue
        bx0, by0, bx1, by1 = block.bbox
        overlap_x = min(x1, bx1) - max(x0, bx0)
        if overlap_x <= 0:
            continue
        below = 0 <= by0 - y1 <= max_dist
        above = 0 <= y0 - by1 <= max_dist
        if below or above:
            return True
    return False


def _check_caption_sequence(article_no: int, pages, config: Config,
                            findings: FindingCollector) -> None:
    number_re = re.compile(
        r"\b(fig(?:ura)?|tab(?:ella)?|foto|formula)\.?\s*(\d+)", re.IGNORECASE)
    numbers: dict[str, list[int]] = defaultdict(list)
    for page in pages:
        for block in page.blocks:
            for line in block.text.splitlines():
                m = number_re.match(line.strip())
                if m:
                    kind = m.group(1).lower()[:3]
                    numbers[kind].append(int(m.group(2)))

    for kind, nums in numbers.items():
        seen = sorted(nums)
        expected_seq = list(range(1, max(seen) + 1))
        gaps = [n for n in expected_seq if n not in seen]
        dups = sorted({n for n in seen if seen.count(n) > 1})
        if gaps:
            findings.add(
                check="C3_DIDASCALIA", severity="WARNING",
                article_no=article_no,
                expected=f"{kind}. 1–{max(seen)}",
                found=", ".join(map(str, sorted(set(seen)))),
                message=(f"Art. {article_no}: sequenza didascalie «{kind}» "
                         f"con buchi — mancano i numeri "
                         f"{', '.join(map(str, gaps))}."),
            )
        if dups:
            findings.add(
                check="C3_DIDASCALIA", severity="WARNING",
                article_no=article_no,
                found=", ".join(map(str, dups)),
                message=(f"Art. {article_no}: numeri didascalia «{kind}» "
                         f"duplicati: {', '.join(map(str, dups))}."),
            )
