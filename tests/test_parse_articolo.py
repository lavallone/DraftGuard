import docx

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


def test_title_not_confused_with_label_value_on_next_paragraph(tmp_path, config):
    """Caso reale (Q2_25 art. 3): 'Commissione:' su un paragrafo e il nome
    della commissione sul successivo. Il valore non deve rubare il posto al
    titolo vero, che segue subito dopo."""
    path = tmp_path / "articolo.docx"
    document = docx.Document()
    document.add_paragraph("A cura di:")
    document.add_paragraph("Ing. Lavinia degli Abbati,")
    document.add_paragraph("Ing. Andrea Cardinali")
    document.add_paragraph("Revisionato da:")
    document.add_paragraph("Ing. Andrea Spinosa")
    document.add_paragraph("Commissione:")
    document.add_paragraph("Mobilità elettrica e sostenibile")
    document.add_paragraph("La mobilità elettrica in Italia: stato e prospettive")
    document.add_paragraph("Panorama della mobilità elettrica in Italia.")
    document.save(str(path))

    source = parse_articolo(path, config)
    assert source.commissione == "Mobilità elettrica e sostenibile"
    assert source.revisionato_da == "Ing. Andrea Spinosa"
    assert source.title_guess == "La mobilità elettrica in Italia: stato e prospettive"


def test_embedded_images_none(tmp_path, config):
    path = make_articolo_docx(
        tmp_path / "articolo.docx",
        title="Titolo", authors_line="Ing. A B",
        paragraphs=["Testo."])
    source = parse_articolo(path, config, media_dir=tmp_path / "media")
    assert source.embedded_images == []
