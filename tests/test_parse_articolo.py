from core.parse_articolo import parse_articolo
from tests.conftest import make_articolo_docx


def test_fields_and_captions(tmp_path, config):
    path = make_articolo_docx(
        tmp_path / "articolo.docx",
        title="Analisi sismica delle strutture",
        authors_line="Ing. Giovanni Zapparrata",
        paragraphs=["Primo paragrafo del corpo dell'articolo."],
        revisionato="Ing. Carlo Verdi",
        commissione="Strutture",
        captions=["Fig. 1 - Schema strutturale", "Tabella 2 - Carichi"],
    )
    source = parse_articolo(path, config)
    assert source.title_guess == "Analisi sismica delle strutture"
    assert source.revisionato_da == "Ing. Carlo Verdi"
    assert source.commissione == "Strutture"
    assert source.didascalie == ["Fig. 1 - Schema strutturale",
                                 "Tabella 2 - Carichi"]
    assert len(source.authors) == 1
    assert source.authors[0].name == "Giovanni Zapparrata"


def test_table_text_preserved_in_order(tmp_path, config):
    path = make_articolo_docx(
        tmp_path / "articolo.docx",
        title="Titolo", authors_line="Ing. A B",
        paragraphs=["Paragrafo prima della tabella."],
        table_rows=[["Cella A1", "Cella B1"], ["Cella A2", "Cella B2"]],
    )
    source = parse_articolo(path, config)
    idx_para = source.paragraphs.index("Paragrafo prima della tabella.")
    idx_cell = source.paragraphs.index("Cella A1")
    assert idx_cell > idx_para
    assert "Cella B2" in source.paragraphs


def test_embedded_images_none(tmp_path, config):
    path = make_articolo_docx(
        tmp_path / "articolo.docx",
        title="Titolo", authors_line="Ing. A B",
        paragraphs=["Testo."])
    source = parse_articolo(path, config, media_dir=tmp_path / "media")
    assert source.embedded_images == []
