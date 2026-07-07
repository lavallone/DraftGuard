from tests.conftest import make_articolo_docx, make_indice_docx

from core.ingest import scan_material


def _touch(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"\x89PNG\r\n\x1a\n")  # basta l'estensione per l'ingestione


def test_scan_material(tmp_path, config):
    root = tmp_path / "materiale"
    art = root / "01_NomeArticolo"
    art.mkdir(parents=True)
    make_indice_docx(root / "Indice.docx",
                     entries=[("Titolo", "Ing. A B")])
    make_articolo_docx(art / "articolo.docx", "Titolo", "Ing. A B",
                       paragraphs=["Testo."])
    _touch(art / "immagini" / "fig1.png")
    _touch(art / "immagini" / "fig2.jpg")
    _touch(art / "foto_autori" / "rossi.jpg")

    material = scan_material(root)
    assert material.indice_path is not None
    assert len(material.articles) == 1

    folder = material.articles[0]
    assert folder.article_no == 1
    assert folder.docx is not None and folder.docx.name == "articolo.docx"
    assert {p.name for p in folder.content_images} == {"fig1.png", "fig2.jpg"}
    assert {p.name for p in folder.author_photos} == {"rossi.jpg"}


def test_multiple_docx_ambiguous(tmp_path, config):
    root = tmp_path / "materiale"
    art = root / "02_Altro"
    art.mkdir(parents=True)
    make_indice_docx(root / "Indice.docx", entries=[("T", "Ing. A B")])
    make_articolo_docx(art / "articolo.docx", "T", "Ing. A B", ["Testo."])
    make_articolo_docx(art / "vecchia_versione.docx", "T", "Ing. A B", ["X."])

    material = scan_material(root)
    folder = material.articles[0]
    assert folder.docx is None
    assert len(folder.docx_candidates) == 2


def test_author_photo_by_filename(tmp_path, config):
    root = tmp_path / "materiale"
    art = root / "03_Foto"
    art.mkdir(parents=True)
    make_indice_docx(root / "Indice.docx", entries=[("T", "Ing. A B")])
    _touch(art / "foto_bianchi.jpg")   # foto* nel nome file -> autore
    _touch(art / "schema.png")

    material = scan_material(root)
    folder = material.articles[0]
    assert {p.name for p in folder.author_photos} == {"foto_bianchi.jpg"}
    assert {p.name for p in folder.content_images} == {"schema.png"}
