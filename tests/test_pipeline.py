"""Test di integrazione (criterio di accettazione del MVP, ridotto):
numero rivista sbagliato in una testatina, un paragrafo rimosso, un nome
alterato -> tutti trovati, senza falsi ERROR sugli articoli corretti.
"""

from __future__ import annotations

import pytest

from core.pipeline import run_checks
from tests.conftest import make_articolo_docx, make_indice_docx, make_pdf

TITLE_1 = "Analisi sismica delle strutture in acciaio"
TITLE_2 = "Progettazione geotecnica delle fondazioni profonde"

P1 = ("La normativa tecnica vigente richiede la verifica degli elementi "
      "strutturali in acciaio nei confronti delle azioni sismiche di progetto. "
      "Il presente lavoro illustra un approccio operativo alla modellazione.")
P2 = ("I risultati delle analisi dinamiche mostrano che la duttilita' delle "
      "connessioni gioca un ruolo determinante nella risposta globale. "
      "Le membrature principali devono essere verificate in campo plastico.")
P3 = ("Le conclusioni evidenziano la necessita' di dettagli costruttivi "
      "adeguati per garantire il comportamento dissipativo previsto dal "
      "progetto e dalla gerarchia delle resistenze.")

Q1 = ("Le fondazioni profonde trasferiscono i carichi agli strati piu' "
      "resistenti del sottosuolo mediante pali trivellati o infissi. "
      "La scelta della tipologia dipende dalle condizioni stratigrafiche.")
Q2 = ("La prova di carico statica rimane il riferimento sperimentale per la "
      "validazione della capacita' portante di progetto del singolo palo. "
      "Le prove dinamiche costituiscono un utile complemento conoscitivo.")
Q3 = ("Il dimensionamento geotecnico deve considerare sia lo stato limite "
      "ultimo sia le condizioni di esercizio con i cedimenti ammissibili "
      "della sovrastruttura in elevazione.")


@pytest.fixture
def scenario(tmp_path):
    """Materiale completo + bozza con 3 errori inseriti ad arte."""
    materiale = tmp_path / "materiale"
    art1 = materiale / "01_Acciaio"
    art2 = materiale / "02_Fondazioni"
    art1.mkdir(parents=True)
    art2.mkdir(parents=True)

    make_indice_docx(materiale / "Indice.docx", numero="2/2026", entries=[
        (TITLE_1, "Ing. Giovanni Zapparrata"),
        (TITLE_2, "Arch. Maria Bellini"),
    ])
    make_articolo_docx(art1 / "articolo.docx", TITLE_1,
                       "Ing. Giovanni Zapparrata",
                       paragraphs=[P1, P2, P3],
                       revisionato="Ing. Carlo Verdi",
                       commissione="Strutture")
    make_articolo_docx(art2 / "articolo.docx", TITLE_2,
                       "Arch. Maria Bellini",
                       paragraphs=[Q1, Q2, Q3])

    pdf_path = tmp_path / "bozza.pdf"
    make_pdf(pdf_path, [
        {"title": TITLE_1, "author": "Ing. Giovanni Zapparrata",
         "body": [P1, P2], "footer": "Rivista 2/2026"},
        {"body": [P3, "Revisionato da: Ing. Carlo Verdi",
                  "Commissione: Strutture"],
         "footer": "Rivista 2/2026"},
        # errori ad arte: nome alterato, Q2 rimosso, numero testatina errato
        {"title": TITLE_2, "author": "Arch. Maria Blellini",
         "body": [Q1, Q3], "footer": "Rivista 3/2026"},
    ])
    return materiale, pdf_path


def test_acceptance(scenario, tmp_path, config):
    materiale, pdf_path = scenario
    result = run_checks(materiale, pdf_path, config=config,
                        out_dir=tmp_path / "out")
    findings = result.findings

    # segmentazione: entrambi gli articoli localizzati
    assert result.ranges[1].start == 1
    assert result.ranges[2].start == 3

    # C0: numero errato a pag. 3
    c0_errors = [f for f in findings if f.check == "C0"
                 and f.severity == "ERROR"]
    assert len(c0_errors) == 1
    assert c0_errors[0].page == 3
    assert c0_errors[0].found == "3/2026"

    # C2: paragrafo Q2 mancante nell'articolo 2
    c2_errors = [f for f in findings if f.check == "C2_TESTO"
                 and f.severity == "ERROR"]
    assert any(f.article_no == 2 and "prova di carico" in f.expected.lower()
               for f in c2_errors)
    # nessun falso mancante nell'articolo 1
    assert not any(f.article_no == 1 for f in c2_errors)

    # C1: nome autore alterato nell'articolo 2
    author_findings = [f for f in findings if f.check == "C1_AUTORE"
                       and f.article_no == 2
                       and f.severity in ("ERROR", "WARNING")]
    assert author_findings
    # l'autore dell'articolo 1 e' corretto
    assert not any(f.check == "C1_AUTORE" and f.article_no == 1
                   and f.severity in ("ERROR", "WARNING") for f in findings)

    # campi Revisionato/Commissione trovati (nessun errore art. 1)
    assert not any(f.check in ("C1_REVISIONE", "C1_COMMISSIONE")
                   for f in findings if f.severity == "ERROR")

    # falsi positivi totali sotto controllo (criterio MVP: <= 5)
    false_candidates = [f for f in findings
                        if f.severity == "ERROR"
                        and f not in c0_errors + c2_errors + author_findings]
    assert len(false_candidates) <= 5

    # output generati
    assert result.annotated_pdf.exists()
    assert result.report_html.exists()
    assert result.report_json.exists()


def test_clean_draft_has_no_errors(tmp_path, config):
    """Bozza fedele al materiale -> zero ERROR."""
    materiale = tmp_path / "materiale"
    art1 = materiale / "01_Acciaio"
    art1.mkdir(parents=True)
    make_indice_docx(materiale / "Indice.docx", numero="2/2026",
                     entries=[(TITLE_1, "Ing. Giovanni Zapparrata")])
    make_articolo_docx(art1 / "articolo.docx", TITLE_1,
                       "Ing. Giovanni Zapparrata", paragraphs=[P1, P2, P3])
    pdf_path = tmp_path / "bozza.pdf"
    make_pdf(pdf_path, [
        {"title": TITLE_1, "author": "Ing. Giovanni Zapparrata",
         "body": [P1, P2], "footer": "Rivista 2/2026"},
        {"body": [P3], "footer": "Rivista 2/2026"},
    ])
    result = run_checks(materiale, pdf_path, config=config)
    errors = [f for f in result.findings if f.severity == "ERROR"]
    assert errors == []


def test_photo_override_exclude(tmp_path, config):
    """Un'immagine esclusa nella validazione sparisce da entrambi gli elenchi."""
    from core.ingest import scan_material
    from core.pipeline import _apply_photo_overrides

    materiale = tmp_path / "materiale"
    art1 = materiale / "01_Acciaio"
    (art1 / "immagini").mkdir(parents=True)
    make_indice_docx(materiale / "Indice.docx",
                     entries=[(TITLE_1, "Ing. Giovanni Zapparrata")])
    make_articolo_docx(art1 / "articolo.docx", TITLE_1,
                       "Ing. Giovanni Zapparrata", paragraphs=[P1])
    img = art1 / "immagini" / "fig1.png"
    img.write_bytes(b"\x89PNG\r\n\x1a\n")

    material = scan_material(materiale)
    assert material.articles[0].content_images == [img]
    _apply_photo_overrides(material, {str(img): "exclude"})
    assert material.articles[0].content_images == []
    assert material.articles[0].author_photos == []


def test_indice_override_replaces_parsed_indice(tmp_path, config):
    """L'indice corretto dall'utente nella validazione vince su Indice.docx:
    con un titolo sbagliato nel docx dell'indice ma corretto nell'override,
    l'articolo aggancia e non ci sono ERROR."""
    from core.parse_indice import Author, IndexEntry, Indice

    materiale = tmp_path / "materiale"
    art1 = materiale / "01_Acciaio"
    art1.mkdir(parents=True)
    make_indice_docx(materiale / "Indice.docx", numero="2/2026",
                     entries=[("Titolo completamente sbagliato nel file",
                               "Ing. Giovanni Zapparrata")])
    make_articolo_docx(art1 / "articolo.docx", TITLE_1,
                       "Ing. Giovanni Zapparrata", paragraphs=[P1, P2])
    pdf_path = tmp_path / "bozza.pdf"
    make_pdf(pdf_path, [
        {"title": TITLE_1, "author": "Ing. Giovanni Zapparrata",
         "body": [P1, P2], "footer": "Rivista 2/2026"},
    ])

    corrected = Indice(numero="2", anno="2026", entries=[IndexEntry(
        article_no=1, title=TITLE_1,
        authors=[Author(role="Ing.", name="Giovanni Zapparrata",
                        raw="Ing. Giovanni Zapparrata")],
    )])
    result = run_checks(materiale, pdf_path, config=config,
                        indice_override=corrected)
    assert result.ranges[1].start == 1
    assert [f for f in result.findings if f.severity == "ERROR"] == []
    assert result.indice.entries[0].title == TITLE_1
