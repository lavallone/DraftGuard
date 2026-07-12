"""C1 — Coerenza indice ↔ articolo ↔ PDF: titoli, autori, ruoli, campi.

L'indice e' la fonte di verita', ma le divergenze indice↔docx vengono
segnalate comunque (l'errore puo' stare nel materiale).

Note da materiale reale:
- in bozza gli autori compaiono spesso abbreviati («A cura di: Ing. F.
  Macera», o con iniziale del cognome: «Ing. C. Matteo») → il confronto prova
  anche le varianti iniziale+nome/cognome;
- sulle pagine ricostruite via OCR valgono le soglie ``soglie_ocr`` e i
  "non trovato" degradano a WARNING (l'OCR altera i nomi propri).
"""

from __future__ import annotations

import re

from rapidfuzz import fuzz

from core.config import Config, SoglieCfg
from core.findings import FindingCollector
from core.normalize import canon_role, normalize
from core.parse_articolo import ArticleSource
from core.parse_indice import Author, IndexEntry
from core.pdf_extract import PdfDoc, PdfPage
from core.segment import ArticleRange
from core.textmatch import Match, best_match

_ROLE_CONTEXT_CHARS = 40  # quanti caratteri prima del nome per cercare il ruolo


def _name_variants(name: str) -> list[str]:
    """Varianti normalizzate del nome con cui puo' comparire in bozza."""
    norm = normalize(name)
    tokens = norm.split()
    variants = [norm]
    if len(tokens) >= 2:
        variants.append(" ".join(reversed(tokens)))            # Cognome Nome
        variants.append(f"{tokens[0][0]}. {' '.join(tokens[1:])}")   # N. Cognome
        variants.append(f"{tokens[-1][0]}. {' '.join(tokens[:-1])}")  # C. Nome
    return variants


def check_c1(entry: IndexEntry, source: ArticleSource | None,
             rng: ArticleRange, pdf: PdfDoc, front_pages: list[int],
             config: Config, findings: FindingCollector) -> None:
    soglie = config.soglie_for(rng.ocr_mode)
    pages = pdf.pages[rng.start - 1: rng.end]
    norm_title = normalize(entry.title)

    # --- 1. Titolo -------------------------------------------------------
    # il titolo puo' stare ovunque nella testata del docx (dopo "A cura di:",
    # autori, campi): si confronta col paragrafo piu' simile tra i primi 10.
    # La finestra si allarga fino a includere il title_guess di
    # parse_articolo.py se questo cade oltre il decimo paragrafo (testate
    # con molti autori/campi spingono il titolo vero piu' in la').
    if source is not None and source.paragraphs:
        head = source.paragraphs[:10]
        if source.title_guess and source.title_guess not in head:
            try:
                idx = source.paragraphs.index(source.title_guess)
                head = source.paragraphs[:idx + 1]
            except ValueError:
                pass
        best_score, best_para = max(
            ((fuzz.token_sort_ratio(norm_title, normalize(p)), p)
             for p in head), key=lambda t: t[0])
        joined_score = fuzz.partial_ratio(norm_title, normalize(" ".join(head)))
        if max(best_score, joined_score) < config.soglie.titolo:
            if best_score >= 40:
                findings.add(
                    check="C1_TITOLO", severity="ERROR",
                    article_no=entry.article_no,
                    expected=entry.title, found=best_para, score=best_score,
                    message=(f"Art. {entry.article_no}: titolo dell'indice e "
                             f"del docx divergono "
                             f"(similarita' {best_score:.0f})."),
                )
            else:
                findings.add(
                    check="C1_TITOLO", severity="INFO",
                    article_no=entry.article_no,
                    expected=entry.title, score=best_score,
                    message=(f"Art. {entry.article_no}: il docx non riporta "
                             "il titolo in testata — fonte di verita': "
                             "indice."),
                )

    # titolo nel sommario impaginato del PDF (pagine prima del primo articolo)
    if front_pages:
        front = [pdf.pages[p - 1] for p in front_pages]
        front_soglie = config.soglie_for(any(p.ocr_used for p in front))
        m = best_match(norm_title, front)
        if m.score < front_soglie.titolo:
            findings.add(
                check="C1_TITOLO", severity="WARNING",
                article_no=entry.article_no,
                page=m.page, bbox=m.bbox,
                expected=entry.title, found=m.excerpt, score=m.score,
                message=(f"Art. {entry.article_no}: titolo non trovato "
                         f"nell'indice impaginato del PDF "
                         f"(best match {m.score:.0f})."),
            )

    # --- 2/3. Autori e ruoli ----------------------------------------------
    for author in entry.authors:
        _check_author(entry.article_no, author, source, pages,
                      rng.ocr_mode, soglie, config, findings)

    # --- 4. Revisionato da / Commissione -----------------------------------
    if source is not None:
        _check_field(entry.article_no, "C1_REVISIONE", "Revisionato da",
                     source.revisionato_da, pages, rng.ocr_mode, soglie,
                     findings)
        _check_field(entry.article_no, "C1_COMMISSIONE", "Commissione",
                     source.commissione, pages, rng.ocr_mode, soglie,
                     findings)


def _check_author(article_no: int, author: Author,
                  source: ArticleSource | None, pages: list[PdfPage],
                  ocr_mode: bool, soglie: SoglieCfg, config: Config,
                  findings: FindingCollector) -> None:
    norm_name = normalize(author.name)

    # indice ↔ docx (il docx non passa dall'OCR: soglie standard)
    if source is not None and source.authors:
        soglia_docx = config.soglie.autore
        best_doc = max(
            (fuzz.ratio(norm_name, normalize(a.name)) for a in source.authors),
            default=0.0)
        best_doc_sorted = max(
            (fuzz.token_sort_ratio(norm_name, normalize(a.name))
             for a in source.authors), default=0.0)
        if best_doc < soglia_docx:
            if best_doc_sorted >= soglia_docx:
                findings.add(
                    check="C1_AUTORE", severity="WARNING",
                    article_no=article_no, expected=author.name,
                    score=best_doc_sorted,
                    message=(f"Art. {article_no}: possibile inversione "
                             f"Nome/Cognome di «{author.name}» nel docx."),
                )
            else:
                findings.add(
                    check="C1_AUTORE", severity="ERROR",
                    article_no=article_no, expected=author.name,
                    score=best_doc,
                    message=(f"Art. {article_no}: autore «{author.name}» "
                             f"dell'indice non trovato nel docx "
                             f"(best match {best_doc:.0f})."),
                )

    # indice ↔ PDF (nel range pagine dell'articolo, tutte le varianti)
    variants = _name_variants(author.name)
    matches = [(variant, best_match(variant, pages)) for variant in variants]
    variant, m = max(matches, key=lambda vm: vm[1].score)

    if m.score >= 100:
        if variant == variants[0]:
            pass  # nome completo, esatto
        elif len(variants) > 1 and variant == variants[1]:
            findings.add(
                check="C1_AUTORE", severity="WARNING",
                article_no=article_no, page=m.page, bbox=m.bbox,
                expected=author.name, found=m.excerpt, score=m.score,
                message=(f"Art. {article_no}: «{author.name}» compare nel "
                         "PDF con Nome/Cognome invertiti."),
            )
        # variante abbreviata esatta: presenza confermata, nessun finding
    elif m.score >= soglie.autore:
        findings.add(
            check="C1_AUTORE", severity="WARNING",
            article_no=article_no, page=m.page, bbox=m.bbox,
            expected=author.name, found=m.excerpt, score=m.score,
            message=(f"Art. {article_no}: possibile refuso nel nome autore — "
                     f"atteso «{author.name}», trovato «{m.excerpt}» "
                     f"a pag. {m.page} (similarita' {m.score:.0f}"
                     + (", pagina OCR" if ocr_mode else "") + ")."),
        )
    else:
        findings.add(
            check="C1_AUTORE",
            severity="WARNING" if ocr_mode else "ERROR",
            article_no=article_no, page=m.page, bbox=m.bbox,
            expected=author.name, found=m.excerpt, score=m.score,
            message=(f"Art. {article_no}: autore «{author.name}» non trovato "
                     f"nelle pagine dell'articolo (best match {m.score:.0f})"
                     + (" — pagina OCR, verificare a occhio" if ocr_mode
                        else "") + "."),
        )
        return

    # ruolo accanto al nome nel PDF
    if author.role and m.page is not None and m.excerpt:
        _check_role_near_match(article_no, author, m, pages, config, findings)

    # ruolo indice ↔ docx (confronto esatto sul prefisso)
    if source is not None and author.role:
        _check_role_docx(article_no, author, source, config, findings)


def _check_role_near_match(article_no: int, author: Author, m: Match,
                           pages: list[PdfPage], config: Config,
                           findings: FindingCollector) -> None:
    page = next((p for p in pages if p.number == m.page), None)
    if page is None or not m.excerpt:
        return
    idx = page.norm_text.find(m.excerpt)
    if idx < 0:
        return
    context = page.norm_text[max(0, idx - _ROLE_CONTEXT_CHARS):idx]
    expected_canon = canon_role(author.role)
    role_words = re.findall(r"[a-z]+\.?(?:\s*[a-z]\.)*", context)
    known = {canon_role(r) for r in config.ruoli}
    found_roles = [w for w in role_words if canon_role(w) in known]
    if not found_roles:
        return  # il nome puo' comparire senza ruolo (es. nel corpo del testo)
    found_canon = canon_role(found_roles[-1])
    if found_canon != expected_canon:
        findings.add(
            check="C1_RUOLO", severity="ERROR",
            article_no=article_no, page=m.page, bbox=m.bbox,
            expected=author.role or "", found=found_roles[-1],
            message=(f"Art. {article_no}: ruolo di «{author.name}» errato nel "
                     f"PDF — atteso {author.role}, trovato "
                     f"«{found_roles[-1]}» a pag. {m.page}."),
        )


def _check_role_docx(article_no: int, author: Author, source: ArticleSource,
                     config: Config, findings: FindingCollector) -> None:
    norm_name = normalize(author.name)
    doc_author = max(
        source.authors,
        key=lambda a: fuzz.token_sort_ratio(norm_name, normalize(a.name)),
        default=None)
    if doc_author is None or fuzz.token_sort_ratio(
            norm_name, normalize(doc_author.name)) < config.soglie.autore:
        return
    if not doc_author.role:
        return
    if canon_role(doc_author.role) != canon_role(author.role):
        findings.add(
            check="C1_RUOLO", severity="ERROR",
            article_no=article_no,
            expected=author.role or "", found=doc_author.role,
            message=(f"Art. {article_no}: ruolo di «{author.name}» diverso "
                     f"tra indice ({author.role}) e docx ({doc_author.role})."),
        )
    elif doc_author.role.strip() != (author.role or "").strip():
        findings.add(
            check="C1_RUOLO", severity="WARNING",
            article_no=article_no,
            expected=author.role or "", found=doc_author.role,
            message=(f"Art. {article_no}: ruolo di «{author.name}» scritto "
                     f"diversamente tra indice («{author.role}») e docx "
                     f"(«{doc_author.role}») — punteggiatura/maiuscole."),
        )


def _check_field(article_no: int, check_id: str, label: str,
                 value: str | None, pages: list[PdfPage], ocr_mode: bool,
                 soglie: SoglieCfg, findings: FindingCollector) -> None:
    if not value:
        return
    soglia = soglie.campi_articolo
    m = best_match(normalize(f"{label}: {value}"), pages)
    if m.score >= soglia:
        return
    # riprova sul solo valore (l'etichetta puo' essere impaginata diversamente)
    m_val = best_match(normalize(value), pages)
    if m_val.score >= soglia:
        return
    best = m if m.score >= m_val.score else m_val
    findings.add(
        check=check_id,
        severity="WARNING" if ocr_mode else "ERROR",
        article_no=article_no, page=best.page, bbox=best.bbox,
        expected=f"{label}: {value}", found=best.excerpt, score=best.score,
        message=(f"Art. {article_no}: campo «{label}: {value}» presente nel "
                 f"docx ma non trovato nel PDF (best match {best.score:.0f})"
                 + (" — pagina OCR" if ocr_mode else "") + "."),
    )
