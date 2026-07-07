"""C2 — Completezza del testo (il controllo critico).

Strategia a due passate:
1. paragrafo: best ``partial_ratio`` nel range pagine dell'articolo; se sotto
   soglia il paragrafo e' "mancante" — i paragrafi mancanti contigui vengono
   raggruppati in un unico Finding ERROR;
2. per i paragrafi trovati: confronto frase per frase (pysbd, regola
   italiana); 85–96 -> WARNING "testo alterato", <85 -> ERROR "frase mancante"
   (frasi mancanti contigue raggruppate).

Frasi sotto ``frase_min_len`` caratteri normalizzati sono coperte dal solo
match di paragrafo (troppi falsi match). Il confronto e' sempre docx -> PDF:
testo aggiuntivo nel PDF (note, box) non genera finding.
"""

from __future__ import annotations

import re

from rapidfuzz import fuzz

from core.config import Config
from core.findings import FindingCollector
from core.normalize import normalize
from core.parse_articolo import (COMMISSIONE_RE, REVISIONATO_RE,
                                 ArticleSource)
from core.parse_indice import IndexEntry
from core.pdf_extract import PdfDoc, PdfPage
from core.segment import ArticleRange
from core.textmatch import Match, best_match

try:
    import pysbd
    _SEGMENTER = pysbd.Segmenter(language="it", clean=False)
except Exception:  # pragma: no cover - fallback se pysbd non disponibile
    _SEGMENTER = None

_SENT_FALLBACK_RE = re.compile(r"(?<=[.!?;])\s+(?=[A-ZÀ-Ù«\"(])")


def split_sentences(text: str) -> list[str]:
    if _SEGMENTER is not None:
        sentences = _SEGMENTER.segment(text)
    else:
        sentences = _SENT_FALLBACK_RE.split(text)
    return [s.strip() for s in sentences if s.strip()]


def _snippet(text: str, max_len: int = 90) -> str:
    text = " ".join(text.split())
    return text if len(text) <= max_len else text[: max_len - 1] + "…"


def _body_paragraphs(entry: IndexEntry, source: ArticleSource,
                     config: Config) -> list[str]:
    """Corpo da confrontare: esclude testata, righe autori, campi e didascalie
    (gestiti da C1/C3, eviterebbero finding doppi) e i paragrafi cortissimi
    (celle di tabella numeriche: troppi falsi match)."""
    caption_re = re.compile(config.didascalie.pattern, re.IGNORECASE)
    min_len = config.soglie.frase_min_len
    excluded = {normalize(l) for l in source.author_lines}
    excluded.add(normalize(entry.title))
    for value in (source.title_guess, source.revisionato_da,
                  source.commissione):
        if value:
            excluded.add(normalize(value))

    norm_title = normalize(entry.title)
    body = []
    for i, para in enumerate(source.paragraphs):
        norm_para = normalize(para)
        if len(norm_para) < min_len or norm_para in excluded:
            continue
        if REVISIONATO_RE.search(para) or COMMISSIONE_RE.search(para):
            continue
        if caption_re.match(para):
            continue
        # titolo/sottotitolo in testata (anche spezzato su piu' paragrafi):
        # gia' verificato da C1, e in bozza e' in font display (OCR inaffidabile)
        if i < 10 and fuzz.partial_ratio(norm_para, norm_title) >= 85:
            continue
        body.append(para)
    return body


def check_c2(entry: IndexEntry, source: ArticleSource, rng: ArticleRange,
             pdf: PdfDoc, config: Config, findings: FindingCollector) -> None:
    soglie = config.soglie_for(rng.ocr_mode)
    pages = pdf.pages[rng.start - 1: rng.end]
    body = _body_paragraphs(entry, source, config)

    # ---- passata 1: paragrafi -------------------------------------------
    para_matches: list[Match] = [
        best_match(normalize(p), pages) for p in body
    ]

    missing_group: list[int] = []
    last_page = rng.start

    def flush_missing() -> None:
        nonlocal missing_group
        if not missing_group:
            return
        first, last = missing_group[0], missing_group[-1]
        head = _snippet(body[first])
        n = len(missing_group)
        label = "paragrafo" if n == 1 else f"blocco di {n} paragrafi"
        findings.add(
            check="C2_TESTO", severity="ERROR",
            article_no=entry.article_no, page=last_page,
            expected=head,
            found=None,
            score=max(para_matches[i].score for i in missing_group),
            message=(f"Art. {entry.article_no}: {label} mancante — "
                     f"«{head}» (atteso intorno a pag. {last_page})."),
        )
        missing_group = []

    for i, (para, match) in enumerate(zip(body, para_matches)):
        if match.score < soglie.frase_warning:
            missing_group.append(i)
            continue
        flush_missing()
        if match.page:
            last_page = match.page
        # ---- passata 2: frasi del paragrafo trovato ----------------------
        _check_sentences(entry.article_no, para, match, pages, soglie, findings)
    flush_missing()


def _check_sentences(article_no: int, para: str, para_match: Match,
                     pages: list[PdfPage], soglie,
                     findings: FindingCollector) -> None:
    sentences = split_sentences(para)
    if len(sentences) <= 1 and para_match.score >= soglie.frase_ok:
        return

    missing: list[str] = []

    def flush_missing() -> None:
        nonlocal missing
        if not missing:
            return
        joined = " ".join(missing)
        findings.add(
            check="C2_TESTO", severity="ERROR",
            article_no=article_no, page=para_match.page,
            bbox=para_match.bbox,
            expected=_snippet(joined), found=None,
            message=(f"Art. {article_no}: testo mancante nel paragrafo a "
                     f"pag. {para_match.page} — «{_snippet(joined)}»."),
        )
        missing = []

    for sentence in sentences:
        norm_sent = normalize(sentence)
        if len(norm_sent) < soglie.frase_min_len:
            continue  # coperta dal match di paragrafo
        m = best_match(norm_sent, pages)
        if m.score >= soglie.frase_ok:
            flush_missing()
        elif m.score >= soglie.frase_warning:
            flush_missing()
            findings.add(
                check="C2_TESTO", severity="WARNING",
                article_no=article_no, page=m.page, bbox=m.bbox,
                expected=_snippet(sentence), found=_snippet(m.excerpt or ""),
                score=m.score,
                message=(f"Art. {article_no}: testo alterato a pag. {m.page} "
                         f"(similarita' {m.score:.0f}) — atteso "
                         f"«{_snippet(sentence)}»."),
            )
        else:
            missing.append(sentence)
    flush_missing()
