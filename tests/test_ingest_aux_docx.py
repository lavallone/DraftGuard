from tests.conftest import make_articolo_docx, make_indice_docx

from core.ingest import scan_material


def test_aux_docx_excluded_from_auto_selection(tmp_path, config):
    """Didascalie.docx / Foto_Autori.docx non sono l'articolo: se escludendoli
    resta un solo docx, va scelto quello senza chiedere all'utente."""
    root = tmp_path / "materiale"
    art = root / "04_ConDidascalie"
    art.mkdir(parents=True)
    make_indice_docx(root / "Indice.docx", entries=[("T", "Ing. A B")])
    make_articolo_docx(art / "articolo_vero.docx", "T", "Ing. A B", ["Testo."])
    make_articolo_docx(art / "Didascalie.docx", "Fig. 1", "Ing. A B", ["X."])
    make_articolo_docx(art / "Foto_Autori.docx", "Foto", "Ing. A B", ["Y."])

    material = scan_material(root)
    folder = material.articles[0]
    assert folder.docx is not None
    assert folder.docx.name == "articolo_vero.docx"
    # i candidati restano tutti visibili per la UI
    assert len(folder.docx_candidates) == 3


def test_two_real_versions_still_ambiguous(tmp_path, config):
    root = tmp_path / "materiale"
    art = root / "03_DueVersioni"
    art.mkdir(parents=True)
    make_indice_docx(root / "Indice.docx", entries=[("T", "Ing. A B")])
    make_articolo_docx(art / "articolo.docx", "T", "Ing. A B", ["Testo."])
    make_articolo_docx(art / "articolo_revised.docx", "T", "Ing. A B", ["Z."])

    material = scan_material(root)
    assert material.articles[0].docx is None
    assert len(material.articles[0].docx_candidates) == 2
