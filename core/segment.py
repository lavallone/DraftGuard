"""Segmentazione del PDF in articoli (prerequisito di C1/C2/C3, spec §3.2).

Per ogni titolo dell'indice si calcola uno score per pagina (span a corpo
massimo + fallback sul testo di pagina, penalizzato). Due difese contro i
falsi aggancio osservati su materiale reale:

- **pagine-indice**: le pagine dove matchano ≥2 titoli (sommario impaginato,
  strilli di copertina) sono escluse dalle pagine di inizio;
- **ordine ascendente**: gli articoli compaiono in bozza nell'ordine
  dell'indice; l'assegnazione titolo→pagina e' il matching a punteggio totale
  massimo con pagine strettamente crescenti (DP), non il best match greedy.

Per le pagine ricostruite via OCR vale la soglia rilassata ``soglie_ocr``.
"""

from __future__ import annotations

from dataclasses import dataclass

from rapidfuzz import fuzz

from core.config import Config
from core.findings import FindingCollector
from core.normalize import normalize
from core.parse_indice import IndexEntry
from core.pdf_extract import PdfDoc

_PAGE_TEXT_PENALTY = 5   # il match su span-titolo vince a parita'
_INDEX_PAGE_SCORE = 90   # score oltre il quale un titolo "compare" in pagina
_ALT_MAX_HITS = 3        # titolo docx che matcha su piu' pagine = rubrica


@dataclass
class ArticleRange:
    article_no: int
    start: int | None = None   # 1-based, None = non trovato
    end: int | None = None
    score: float = 0.0
    ocr_mode: bool = False     # True se il range contiene pagine OCR


def _score_row(pdf: PdfDoc, norm_title: str) -> list[float]:
    row = []
    for page in pdf.pages:
        span_score = 0.0
        if page.title_candidate:
            span_score = fuzz.token_set_ratio(norm_title, page.title_candidate)
        page_score = 0.0
        if len(norm_title) >= 15:
            page_score = fuzz.partial_ratio(norm_title, page.norm_text)
        row.append(max(span_score, page_score - _PAGE_TEXT_PENALTY))
    return row


def _anchor_row(pdf: PdfDoc, texts: list[str]) -> list[float] | None:
    """Riga di aggancio da piu' stringhe d'intestazione (commissione,
    revisionato, autori): per ogni pagina il massimo su tutte le stringhe.
    Scarta i segnali troppo comuni (matchano forte su piu' pagine)."""
    best: list[float] | None = None
    for text in texts:
        norm = normalize(text)
        if len(norm) < 15:
            continue
        row = _score_row(pdf, norm)
        if sum(1 for s in row if s >= _INDEX_PAGE_SCORE) > _ALT_MAX_HITS:
            continue
        best = row if best is None else [max(a, b) for a, b in zip(best, row)]
    return best


def _score_matrix(pdf: PdfDoc, entries: list[IndexEntry],
                  alt_titles: dict[int, str] | None,
                  anchor_texts: dict[int, list[str]] | None,
                  ) -> tuple[list[list[float]], list[list[float]],
                             dict[int, list[float]]]:
    """Score per (articolo, pagina). Tre segnali di aggancio:
    - il titolo dell'indice (``primary``, fonte di verita');
    - il titolo del docx (``alt_rows``): se la bozza aggancia SOLO con questo
      la bozza usa un titolo diverso dall'indice → C1_TITOLO;
    - i campi d'intestazione (commissione, revisionato, autori): agganciano
      soltanto, non emettono mai C1_TITOLO. Sulle pagine rasterizzate l'OCR
      legge questi campi (corpo testo) meglio dei titoli in font display.

    Ritorna (matrice combinata, matrice solo-indice, righe titolo-docx)."""
    primary = [_score_row(pdf, normalize(e.title)) for e in entries]

    # un "titolo" docx condiviso da piu' articoli e' il nome di una rubrica
    # (osservato: "Innovazione Tecnologica"), non un titolo: va ignorato
    norm_alts = [normalize((alt_titles or {}).get(e.article_no) or "")
                 for e in entries]
    shared = {t for t in norm_alts if t and norm_alts.count(t) > 1}

    alt_rows: dict[int, list[float]] = {}
    anchor_rows: dict[int, list[float]] = {}
    for i, entry in enumerate(entries):
        norm_alt = norm_alts[i]
        if (norm_alt and len(norm_alt) >= 15
                and norm_alt != normalize(entry.title)
                and norm_alt not in shared):
            row = _score_row(pdf, norm_alt)
            # non discriminante se matcha forte su troppe pagine
            # (testatine di sezione, nome rivista): inutile come aggancio
            if sum(1 for s in row if s >= _INDEX_PAGE_SCORE) <= _ALT_MAX_HITS:
                alt_rows[i] = row

        anchor = _anchor_row(pdf, (anchor_texts or {}).get(entry.article_no) or [])
        if anchor is not None:
            anchor_rows[i] = anchor

    combined = []
    for i, row in enumerate(primary):
        merged = list(row)
        for extra in (alt_rows.get(i), anchor_rows.get(i)):
            if extra is not None:
                merged = [max(a, b) for a, b in zip(merged, extra)]
        combined.append(merged)
    return combined, primary, alt_rows


def _index_pages(matrix: list[list[float]], page_count: int) -> set[int]:
    """Pagine (0-based) dove matchano ≥2 titoli: sommario/strilli, non inizi."""
    if len(matrix) < 2:
        return set()
    excluded = set()
    for p in range(page_count):
        hits = sum(1 for row in matrix if row[p] >= _INDEX_PAGE_SCORE)
        if hits >= 2:
            excluded.add(p)
    return excluded


def _best_ascending_assignment(matrix: list[list[float]],
                               thresholds: list[float],
                               excluded: set[int]) -> list[int | None]:
    """DP: massimizza la somma degli score accettati con pagine strettamente
    crescenti. Un articolo puo' restare non assegnato (nessun candidato sopra
    soglia compatibile con l'ordine)."""
    n_entries = len(matrix)
    n_pages = len(matrix[0]) if matrix else 0

    # dp[i][p] = miglior valore per i primi i articoli usando pagine < p
    dp = [[0.0] * (n_pages + 1) for _ in range(n_entries + 1)]
    choice: list[list[int | None]] = [[None] * (n_pages + 1)
                                      for _ in range(n_entries + 1)]

    for i in range(1, n_entries + 1):
        for p in range(n_pages + 1):
            # non assegnare l'articolo i
            best = dp[i - 1][p]
            best_choice: int | None = None
            # assegnarlo a una pagina q < p sopra soglia
            for q in range(p):
                if q in excluded:
                    continue
                score = matrix[i - 1][q]
                if score < thresholds[q]:
                    continue
                gain = score - thresholds[q] + 1  # sempre > 0 se accettato
                value = dp[i - 1][q] + gain
                if value > best:
                    best = value
                    best_choice = q
            dp[i][p] = best
            choice[i][p] = best_choice

    # ricostruzione
    result: list[int | None] = [None] * n_entries
    p = n_pages
    for i in range(n_entries, 0, -1):
        q = choice[i][p]
        if q is not None:
            result[i - 1] = q
            p = q
        # se non assegnato, p resta invariato
    return result


def segment(pdf: PdfDoc, entries: list[IndexEntry], config: Config,
            findings: FindingCollector,
            alt_titles: dict[int, str] | None = None,
            anchor_texts: dict[int, list[str]] | None = None,
            ) -> dict[int, ArticleRange]:
    """``alt_titles``: titolo del docx per articolo (fallback di aggancio; se
    un articolo aggancia SOLO col titolo del docx → ERROR C1_TITOLO: l'indice
    non corrisponde all'impaginato). ``anchor_texts``: campi d'intestazione
    per articolo (commissione, revisionato, autori) — agganciano soltanto,
    utili quando il titolo in font display e' illeggibile all'OCR."""
    matrix, primary, alt_rows = _score_matrix(
        pdf, entries, alt_titles, anchor_texts)
    # le pagine-indice (sommario, strilli) si riconoscono dai titoli
    # DELL'INDICE: i titoli docx non devono creare esclusioni
    excluded = _index_pages(primary, pdf.page_count)
    thresholds = [
        float(config.soglie_for(page.ocr_used).titolo) for page in pdf.pages
    ]
    assignment = _best_ascending_assignment(matrix, thresholds, excluded)

    ranges: dict[int, ArticleRange] = {}
    for i, (entry, page_idx) in enumerate(zip(entries, assignment)):
        rng = ArticleRange(article_no=entry.article_no)
        if page_idx is not None:
            rng.start = page_idx + 1
            rng.score = matrix[i][page_idx]
            if (primary[i][page_idx] < thresholds[page_idx]
                    and i in alt_rows
                    and alt_rows[i][page_idx] >= thresholds[page_idx]):
                # agganciato solo grazie al titolo del docx: la bozza e'
                # impaginata con un titolo diverso da quello dell'indice
                findings.add(
                    check="C1_TITOLO", severity="ERROR",
                    article_no=entry.article_no, page=rng.start,
                    expected=entry.title,
                    found=(alt_titles or {}).get(entry.article_no),
                    score=primary[i][page_idx],
                    message=(f"Art. {entry.article_no}: la bozza a pag. "
                             f"{rng.start} usa il titolo del docx, non "
                             f"quello dell'indice «{entry.title[:70]}» "
                             f"(similarita' {primary[i][page_idx]:.0f}) — "
                             "indice e articolo divergono."),
                )
        else:
            best = max(matrix[i], default=0.0)
            rng.score = best
            findings.add(
                check="SEGMENTAZIONE", severity="ERROR",
                article_no=entry.article_no,
                expected=entry.title, found=None, score=best,
                message=(f"Articolo {entry.article_no} «{entry.title[:80]}» "
                         f"non trovato in bozza (best match {best:.0f}): "
                         "controlli saltati."),
            )
        ranges[entry.article_no] = rng

    # range: dalla pagina di inizio alla precedente l'inizio del successivo
    located = sorted((r for r in ranges.values() if r.start is not None),
                     key=lambda r: r.start)
    for i, rng in enumerate(located):
        if i + 1 < len(located):
            rng.end = max(rng.start, located[i + 1].start - 1)
        else:
            rng.end = pdf.page_count
        rng.ocr_mode = any(pdf.pages[p - 1].ocr_used
                           for p in range(rng.start, rng.end + 1))

    for rng in located:
        findings.add(
            check="SEGMENTAZIONE", severity="INFO",
            article_no=rng.article_no, page=rng.start,
            score=rng.score,
            message=(f"Articolo {rng.article_no}: pagine "
                     f"{rng.start}–{rng.end} (match titolo {rng.score:.0f}"
                     + (", pagine OCR" if rng.ocr_mode else "") + ")."),
        )
    return ranges


def front_matter_pages(pdf: PdfDoc, ranges: dict[int, ArticleRange]) -> list[int]:
    """Pagine prima del primo articolo (copertina, sommario impaginato)."""
    starts = [r.start for r in ranges.values() if r.start is not None]
    if not starts:
        return []
    return list(range(1, min(starts)))
