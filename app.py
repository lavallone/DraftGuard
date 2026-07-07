"""Bozza-Checker — frontend Streamlit locale (spec §3.3).

Avvio:  streamlit run app.py
"""

from __future__ import annotations

import tempfile
from pathlib import Path

import pandas as pd
import streamlit as st

from core.config import load_config
from core.ingest import scan_material
from core.parse_indice import parse_indice
from core.pipeline import run_checks

st.set_page_config(page_title="Bozza-Checker", layout="wide")
st.title("Bozza-Checker")
st.caption("Controllo di coerenza tra materiale editoriale e prima bozza PDF")

config = load_config()

# ------------------------------------------------------------------ 1. Input
st.header("1 · Input")
col_a, col_b = st.columns(2)
with col_a:
    materiale_dir = st.text_input(
        "Cartella materiale/", value=st.session_state.get("materiale_dir", ""))
with col_b:
    uploaded = st.file_uploader("Bozza PDF", type=["pdf"])

if materiale_dir and Path(materiale_dir).is_dir():
    if st.session_state.get("materiale_dir") != materiale_dir:
        st.session_state["materiale_dir"] = materiale_dir
        st.session_state.pop("scan", None)
    if "scan" not in st.session_state:
        try:
            material = scan_material(materiale_dir)
            indice = (parse_indice(material.indice_path, config)
                      if material.indice_path else None)
            st.session_state["scan"] = (material, indice)
        except Exception as exc:
            st.error(f"Errore in scansione: {exc}")
elif materiale_dir:
    st.warning("Cartella non trovata.")

numero = None
if "scan" in st.session_state:
    material, indice = st.session_state["scan"]
    detected = indice.numero_completo if indice else None
    numero = st.text_input(
        "Numero rivista rilevato dall'indice (modificabile)",
        value=detected or "", placeholder="es. 2/2026")

    # ------------------------------------------------------------ 2. Mapping
    st.header("2 · Mapping articoli")
    rows = []
    entries = {e.article_no: e for e in (indice.entries if indice else [])}
    for folder in material.articles:
        entry = entries.get(folder.article_no)
        rows.append({
            "N°": folder.article_no,
            "Titolo (indice)": entry.title if entry else "— non in indice —",
            "Cartella": folder.name,
            "Docx": folder.docx.name if folder.docx
                    else f"AMBIGUO ({len(folder.docx_candidates)})",
            "Immagini": len(folder.content_images),
            "Foto autori": len(folder.author_photos),
        })
    st.dataframe(pd.DataFrame(rows), use_container_width=True, hide_index=True)

    # selezione manuale per le cartelle con piu' docx
    docx_overrides: dict[int, Path] = {}
    ambiguous = [f for f in material.articles if f.docx is None
                 and f.docx_candidates]
    if ambiguous:
        st.subheader("Docx ambigui — selezionare quello dell'articolo")
        for folder in ambiguous:
            choice = st.selectbox(
                f"Art. {folder.article_no} ({folder.name})",
                options=[str(p) for p in folder.docx_candidates],
                key=f"docx_{folder.article_no}")
            docx_overrides[folder.article_no] = Path(choice)

    # override classificazione foto autore
    with st.expander("Classificazione immagini (override contenuto/foto autore)"):
        photo_overrides: dict[str, str] = {}
        for folder in material.articles:
            for path in folder.content_images + folder.author_photos:
                current = ("author" if path in folder.author_photos
                           else "content")
                choice = st.radio(
                    str(path.relative_to(material.root)),
                    ["content", "author"],
                    index=0 if current == "content" else 1,
                    horizontal=True, key=f"img_{path}")
                if choice != current:
                    photo_overrides[str(path)] = choice

    # -------------------------------------------------------- 3. Esecuzione
    st.header("3 · Esecuzione")
    if st.button("Verifica", type="primary",
                 disabled=uploaded is None or not numero):
        with tempfile.NamedTemporaryFile(delete=False, suffix=".pdf") as tmp:
            tmp.write(uploaded.getvalue())
            pdf_path = tmp.name
        out_dir = Path(tempfile.mkdtemp(prefix="bozza_out_"))

        bar = st.progress(0.0, text="Avvio…")
        log = st.empty()

        def progress(phase: str, frac: float) -> None:
            bar.progress(min(frac, 1.0), text=phase)
            log.text(phase)

        try:
            result = run_checks(
                materiale_dir, pdf_path,
                config=config, numero_override=numero,
                docx_overrides=docx_overrides or None,
                photo_overrides=photo_overrides or None,
                out_dir=out_dir, progress=progress)
            st.session_state["result"] = result
        except Exception as exc:
            st.exception(exc)

# ---------------------------------------------------------------- 4. Risultati
if "result" in st.session_state:
    result = st.session_state["result"]
    st.header("4 · Risultati")

    counts = {"ERROR": 0, "WARNING": 0, "INFO": 0}
    for f in result.findings:
        counts[f.severity] += 1
    c1, c2, c3 = st.columns(3)
    c1.metric("Errori", counts["ERROR"])
    c2.metric("Warning", counts["WARNING"])
    c3.metric("Info", counts["INFO"])

    col1, col2, col3 = st.columns(3)
    sev_filter = col1.multiselect(
        "Severità", ["ERROR", "WARNING", "INFO"],
        default=["ERROR", "WARNING"])
    check_filter = col2.multiselect(
        "Controllo", sorted({f.check for f in result.findings}))
    art_filter = col3.multiselect(
        "Articolo", sorted({f.article_no for f in result.findings
                            if f.article_no is not None}))

    filtered = [
        f for f in result.findings
        if (not sev_filter or f.severity in sev_filter)
        and (not check_filter or f.check in check_filter)
        and (not art_filter or f.article_no in art_filter)
    ]

    df = pd.DataFrame([{
        "Sev.": f.severity, "Controllo": f.check,
        "Art.": f.article_no or "", "Pag.": f.page or "",
        "Messaggio": f.message,
        "Score": f"{f.score:.0f}" if f.score is not None else "",
    } for f in filtered])
    st.dataframe(df, use_container_width=True, hide_index=True)

    # thumbnail immagini mancanti
    missing_imgs = [f for f in filtered
                    if f.check in ("C3_IMMAGINE", "C1_FOTO")
                    and f.found is None and f.expected
                    and Path(f.expected).exists()
                    and f.severity != "INFO"]
    if missing_imgs:
        st.subheader("Immagini mancanti")
        cols = st.columns(min(4, len(missing_imgs)))
        for i, f in enumerate(missing_imgs):
            with cols[i % len(cols)]:
                try:
                    st.image(str(f.expected), caption=Path(f.expected).name,
                             width=160)
                except Exception:
                    st.text(Path(f.expected).name)

    st.subheader("Download")
    d1, d2, d3 = st.columns(3)
    if result.annotated_pdf and result.annotated_pdf.exists():
        d1.download_button("PDF annotato",
                           result.annotated_pdf.read_bytes(),
                           file_name="bozza_annotata.pdf",
                           mime="application/pdf")
    if result.report_html and result.report_html.exists():
        d2.download_button("Report HTML",
                           result.report_html.read_bytes(),
                           file_name="report.html", mime="text/html")
    if result.report_json and result.report_json.exists():
        d3.download_button("Findings JSON",
                           result.report_json.read_bytes(),
                           file_name="findings.json",
                           mime="application/json")
