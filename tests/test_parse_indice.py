from core.parse_indice import parse_indice
from tests.conftest import make_indice_docx


def test_header_fragmented_runs(tmp_path, config):
    path = make_indice_docx(tmp_path / "Indice.docx", numero="2/2026",
                            entries=[("Titolo di prova", "Ing. Mario Rossi")])
    indice = parse_indice(path, config)
    assert indice.numero == "2"
    assert indice.anno == "2026"
    assert indice.numero_completo == "2/2026"


def test_entries_titles_and_authors(tmp_path, config):
    path = make_indice_docx(
        tmp_path / "Indice.docx",
        entries=[
            ("Analisi sismica delle strutture", "Ing. Giovanni Zapparrata"),
            ("Fondazioni profonde", "Arch. Maria Bellini e Ing. Luca Neri"),
        ])
    indice = parse_indice(path, config)
    assert len(indice.entries) == 2

    first = indice.entries[0]
    assert first.article_no == 1
    assert first.title == "Analisi sismica delle strutture"
    assert len(first.authors) == 1
    assert first.authors[0].role == "Ing."
    assert first.authors[0].name == "Giovanni Zapparrata"

    second = indice.entries[1]
    assert [a.name for a in second.authors] == ["Maria Bellini", "Luca Neri"]
    assert [a.role for a in second.authors] == ["Arch.", "Ing."]


def test_authors_comma_separated(tmp_path, config):
    path = make_indice_docx(
        tmp_path / "Indice.docx",
        entries=[("Un titolo", "Ing. A Uno, Dott. B Due")])
    indice = parse_indice(path, config)
    authors = indice.entries[0].authors
    assert [a.role for a in authors] == ["Ing.", "Dott."]
