"""DraftGuard — frontend Streamlit locale (spec §3.3).

Avvio:  streamlit run app.py

Flusso: sidebar per gli ingressi (materiale, bozza, numero rivista) →
validazione del materiale (titoli, autori, ruoli, foto e immagini per
articolo, con correzioni e ricaricamento file) → verifica con progress →
dashboard dei risultati (findings, articoli, immagini, download).

La verifica parte solo quando ogni articolo e' stato validato: la base
deve essere giusta prima di confrontarla con la bozza.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

import pandas as pd
import streamlit as st
from rapidfuzz import fuzz

from core.config import load_config
from core.ingest import scan_material
from core.normalize import normalize
from core.parse_articolo import parse_articolo
from core.parse_indice import Author, IndexEntry, Indice, parse_indice
from core.pipeline import HeaderCheckState, check_articles, check_headers

try:
    import mammoth  # docx -> HTML, per l'anteprima fedele a Word
    _MAMMOTH_AVAILABLE = True
except ImportError:
    _MAMMOTH_AVAILABLE = False

ASSETS = Path(__file__).parent / "assets"

SEV_ICON = {"ERROR": "🔴", "WARNING": "🟡", "INFO": "🔵"}
SEV_BG = {
    "ERROR": "background-color: #FDECEA",
    "WARNING": "background-color: #FEF7E0",
    "INFO": "background-color: #EEF2F6",
}
IMG_UPLOAD_TYPES = ["png", "jpg", "jpeg", "tif", "tiff", "bmp", "gif",
                    "wmf", "emf", "eps", "pdf"]
IMG_PREVIEW_TYPES = {".png", ".jpg", ".jpeg", ".gif", ".bmp"}
IMG_CONVERT_TYPES = {".tif", ".tiff", ".wmf", ".emf", ".eps"}
FILE_ICONS = {
    ".docx": "📄", ".doc": "📄", ".pdf": "📕",
    ".png": "🖼️", ".jpg": "🖼️", ".jpeg": "🖼️", ".tif": "🖼️", ".tiff": "🖼️",
    ".bmp": "🖼️", ".gif": "🖼️", ".wmf": "🖼️", ".emf": "🖼️", ".eps": "🖼️",
}
_SKIP_NAMES = (".", "~$")
# chiavi-widget legate al materiale: da azzerare quando cambia la cartella
_STATE_PREFIXES = ("ok_", "title_", "authors_", "cls_", "docxsel_", "upl_",
                   "dg_explorer_")


def _file_icon(path: Path) -> str:
    return FILE_ICONS.get(path.suffix.lower(), "📎")

# ---------------------------------------------------------------- pagina

st.set_page_config(
    page_title="DraftGuard",
    page_icon=str(ASSETS / "logo.svg") if (ASSETS / "logo.svg").exists() else "🛡️",
    layout="wide",
)

st.markdown("""
<style>
  /* card per le metriche */
  [data-testid="stMetric"] {
      background: #FFFFFF;
      border: 1px solid #E3E8EE;
      border-radius: 12px;
      padding: 14px 18px;
      box-shadow: 0 1px 3px rgba(22, 50, 79, .07);
  }
  /* intestazioni nel blu DraftGuard */
  h1, h2, h3 { color: #16324F; }
  /* tagline sotto il titolo */
  .dg-tagline { color: #5A7184; margin-top: -0.6rem; font-size: 1.02rem; }
  /* chip di stato nella sidebar */
  .dg-chip {
      display: inline-block; padding: 2px 10px; border-radius: 999px;
      background: #EEF2F6; color: #16324F; font-size: .8rem; margin: 2px 4px 2px 0;
  }
  /* badge esito confronto titolo */
  .dg-ok  { color: #1E7E34; font-weight: 600; }
  .dg-warn { color: #B26A00; font-weight: 600; }
</style>
""", unsafe_allow_html=True)


def _header() -> None:
    logo = ASSETS / "logo.svg"
    col_logo, col_title = st.columns([1, 11])
    with col_logo:
        if logo.exists():
            st.image(str(logo), width=72)
        else:
            st.markdown("## 🛡️")
    with col_title:
        st.title("DraftGuard")
        st.markdown(
            '<p class="dg-tagline">La prima bozza non va mai in stampa senza '
            "scorta — confronto automatico tra materiale editoriale e bozza "
            "impaginata.</p>",
            unsafe_allow_html=True,
        )


_header()
config = load_config()

# ---------------------------------------------------------------- helper

@st.cache_data(show_spinner=False)
def _thumbnail(path_str: str, _mtime: float):
    """Anteprima PIL di un'immagine del materiale (qualunque formato)."""
    from core.checks.c3_immagini import load_image
    img = load_image(Path(path_str))
    if img is not None:
        img.thumbnail((280, 200))
    return img


@st.cache_data(show_spinner=False)
def _docx_head(path_str: str, _mtime: float) -> dict:
    """Testata del docx (titolo, autori, campi) per il confronto visivo."""
    src = parse_articolo(Path(path_str), load_config())
    return {
        "title_guess": src.title_guess,
        "authors": [(a.role or "", a.name) for a in src.authors],
        "revisionato": src.revisionato_da,
        "commissione": src.commissione,
    }


@st.cache_data(show_spinner=False)
def _docx_preview_html(path_str: str, _mtime: float) -> str:
    """Rende il docx in HTML (mammoth): anteprima fedele a Word, con le
    immagini incorporate come data URI."""
    if not _MAMMOTH_AVAILABLE:
        raise RuntimeError("libreria 'mammoth' non installata")
    with open(path_str, "rb") as f:
        result = mammoth.convert_to_html(f)
    return result.value


def _list_files(root: Path) -> list[Path]:
    """Tutti i file (ricorsivo) sotto root, esclusi nascosti/temporanei."""
    return sorted(
        p for p in root.rglob("*")
        if p.is_file() and "__pycache__" not in p.parts
        and not p.name.startswith(_SKIP_NAMES)
    )


def _tree_lines(root: Path, prefix: str = "") -> list[str]:
    """Rappresentazione ad albero (stile comando ``tree``) della cartella.

    Streamlit non permette expander annidati: un albero testuale, sempre
    interamente visibile, evita il vincolo e resta leggibile anche su
    strutture a 2-3 livelli come quelle del materiale reale."""
    lines: list[str] = []
    try:
        entries = sorted(
            (p for p in root.iterdir()
             if not p.name.startswith(_SKIP_NAMES)
             and p.name != "__pycache__"),
            key=lambda p: (p.is_file(), p.name.lower()),
        )
    except OSError:
        return [f"{prefix}⚠ cartella non leggibile"]
    for i, entry in enumerate(entries):
        last = i == len(entries) - 1
        connector = "└── " if last else "├── "
        if entry.is_dir():
            lines.append(f"{prefix}{connector}📁 {entry.name}/")
            branch = "    " if last else "│   "
            lines.extend(_tree_lines(entry, prefix + branch))
        else:
            size_kb = entry.stat().st_size / 1024
            lines.append(f"{prefix}{connector}{_file_icon(entry)} "
                        f"{entry.name}  ({size_kb:.0f} KB)")
    return lines


def _render_preview(path: Path, state_key: str) -> None:
    """Pannello di anteprima per un singolo file: docx renderizzato in HTML
    (fedele a Word), immagini a piena dimensione, il resto solo scaricabile.

    ``state_key`` identifica l'esploratore chiamante (es. "root" o
    "art3"): due esploratori diversi possono avere lo stesso file
    selezionato di default (es. il primo file dell'albero completo e il
    primo file della cartella di un articolo possono coincidere), e senza
    questa chiave il bottone di download avrebbe la stessa key su entrambi
    — Streamlit lo rifiuta come elemento duplicato."""
    st.markdown(f"**{_file_icon(path)} {path.name}**")
    if not path.exists():
        st.error("File non trovato (spostato o rinominato nel frattempo).")
        return
    suffix = path.suffix.lower()
    if suffix == ".docx":
        try:
            html = _docx_preview_html(str(path), path.stat().st_mtime)
        except Exception as exc:
            st.warning(f"Anteprima non disponibile: {exc}")
        else:
            st.markdown(
                '<div style="max-height:460px; overflow-y:auto; '
                'border:1px solid #E3E8EE; border-radius:8px; '
                'padding:16px 22px; background:#FFFFFF; font-size:.92rem; '
                'line-height:1.5;">' + html + "</div>",
                unsafe_allow_html=True,
            )
    elif suffix in IMG_PREVIEW_TYPES:
        st.image(str(path), use_container_width=True)
    elif suffix in IMG_CONVERT_TYPES:
        from core.checks.c3_immagini import load_image
        img = load_image(path)
        if img is not None:
            st.image(img, use_container_width=True)
        else:
            st.caption("Anteprima non renderizzabile per questo formato.")
    elif suffix == ".pdf":
        st.caption("PDF nella cartella articolo — probabile bozza di "
                   "appoggio, non un'immagine da controllare.")
    else:
        st.caption("Anteprima non disponibile per questo formato.")
    st.download_button(
        "⬇️ Scarica", path.read_bytes(), file_name=path.name,
        key=f"dg_dl_{state_key}_{path}", use_container_width=True,
    )


def _render_explorer(root: Path, state_key: str, title: str,
                     expanded: bool = False) -> None:
    """Esploratore file: albero della cartella a sinistra, selettore +
    anteprima a destra — come Esplora Risorse ma nel browser."""
    with st.expander(f"🗂️ {title}", expanded=expanded):
        if not root.is_dir():
            st.caption("Cartella non trovata.")
            return
        files = _list_files(root)
        if not files:
            st.caption("— cartella vuota —")
            return
        col_tree, col_prev = st.columns([2, 3], gap="medium")
        with col_tree:
            tree_text = "\n".join([f"📁 {root.name}/", *_tree_lines(root)])
            st.code(tree_text, language=None)
        with col_prev:
            labels = [str(p.relative_to(root)) for p in files]
            idx = st.selectbox(
                "File", range(len(files)),
                format_func=lambda i: f"{_file_icon(files[i])} {labels[i]}",
                key=f"dg_explorer_sel_{state_key}",
            )
            _render_preview(files[idx], state_key)


def _close_header_state() -> None:
    """Chiude il PDF estratto nello step 1, se presente (cartella
    materiale cambiata o nuovo controllo intestazioni in arrivo: il PDF
    precedente non verra' piu' riusato)."""
    old = st.session_state.pop("header_state", None)
    if old is not None:
        old.pdf.close()


def _reset_material_state() -> None:
    """La cartella materiale e' cambiata: via scan, stato dei widget e
    l'eventuale PDF gia' estratto nello step 1."""
    st.session_state.pop("scan", None)
    st.session_state.pop("result", None)
    _close_header_state()
    for key in list(st.session_state):
        if key.startswith(_STATE_PREFIXES):
            del st.session_state[key]


def _save_uploads(files: list, dest_dir: Path, state_key: str) -> None:
    """Salva gli upload nella cartella materiale (una sola volta per lotto:
    la firma evita il loop scrittura → rescan → riscrittura)."""
    signature = tuple((f.name, f.size) for f in files)
    if st.session_state.get(state_key) == signature:
        return
    dest_dir.mkdir(parents=True, exist_ok=True)
    for f in files:
        (dest_dir / f.name).write_bytes(f.getvalue())
    st.session_state[state_key] = signature
    st.session_state.pop("scan", None)
    st.toast(f"{len(files)} file salvati in {dest_dir.name}/", icon="💾")
    st.rerun()


def _gallery(paths: list[Path], default_kind: str, key_prefix: str,
             photo_overrides: dict[str, str], per_row: int) -> None:
    """Griglia di anteprime con riclassificazione/esclusione per immagine."""
    if not paths:
        st.caption("— nessun file —")
        return
    options = (["Foto autore", "Contenuto", "Escludi"]
               if default_kind == "author"
               else ["Contenuto", "Foto autore", "Escludi"])
    action_of = {"Foto autore": "author", "Contenuto": "content",
                 "Escludi": "exclude"}
    cols = st.columns(per_row)
    for i, path in enumerate(paths):
        with cols[i % per_row]:
            thumb = _thumbnail(str(path), path.stat().st_mtime)
            if thumb is not None:
                st.image(thumb, use_container_width=True)
            else:
                st.markdown("🚫 *anteprima non disponibile*")
            st.caption(path.name)
            choice = st.radio(
                path.name, options, index=0, horizontal=True,
                key=f"cls_{key_prefix}_{path}",
                label_visibility="collapsed",
            )
            action = action_of[choice]
            if action != default_kind:
                photo_overrides[str(path)] = action


def _photo_hints(author_rows: pd.DataFrame, photos: list[Path]) -> None:
    """Per ogni autore: la sua foto c'e'? (match cognome ↔ nome file)."""
    if author_rows.empty:
        return
    stems = [(p.name, normalize(p.stem)) for p in photos]
    lines = []
    for _, row in author_rows.iterrows():
        name = str(row.get("Nome") or "").strip()
        if not name:
            continue
        tokens = normalize(name).split()
        surname = tokens[-1] if tokens else ""
        best_score, best_file = 0.0, None
        for fname, stem in stems:
            score = fuzz.partial_ratio(surname, stem) if surname else 0
            if score > best_score:
                best_score, best_file = score, fname
        if best_score >= 75:
            lines.append(f'<span class="dg-ok">✓</span> {name} → 📷 {best_file}')
        else:
            lines.append(f'<span class="dg-warn">⚠</span> {name} → '
                         "nessuna foto riconosciuta")
    if lines:
        st.markdown("<br>".join(lines), unsafe_allow_html=True)


def _render_article_tab(folder, entry, docx_overrides: dict[int, Path],
                        photo_overrides: dict[str, str],
                        ) -> tuple[IndexEntry | None, bool]:
    """Scheda di validazione di un articolo. Ritorna (voce d'indice
    eventualmente corretta dall'utente, articolo confermato)."""
    no = folder.article_no
    left, right = st.columns([3, 2], gap="large")

    # ---- titolo + docx ----------------------------------------------
    with left:
        st.markdown("##### 📰 Titolo (dall'indice — correggilo se sbagliato)")
        title_val = st.text_area(
            "Titolo", value=entry.title if entry else "",
            key=f"title_{no}", height=68, label_visibility="collapsed",
        )
        if entry is None:
            st.warning("Cartella non presente nell'indice: compila il titolo "
                       "per includerla nei controlli.", icon="⚠️")

        # scelta docx (se ambiguo) e confronto col titolo del docx
        if folder.docx is None and folder.docx_candidates:
            choice = st.selectbox(
                "⚠️ Piu' docx in cartella — scegli l'articolo",
                [str(p) for p in folder.docx_candidates],
                key=f"docxsel_{no}",
            )
            docx_overrides[no] = Path(choice)
            docx_path: Path | None = Path(choice)
        else:
            docx_path = folder.docx
            if docx_path is not None:
                st.caption(f"📄 {docx_path.name}")

        head = None
        if docx_path is not None and docx_path.exists():
            try:
                head = _docx_head(str(docx_path), docx_path.stat().st_mtime)
            except Exception as exc:
                st.warning(f"Docx non leggibile: {exc}")
        if head and head["title_guess"]:
            sim = fuzz.token_sort_ratio(normalize(title_val),
                                        normalize(head["title_guess"]))
            badge = ("dg-ok", "✓ combacia") if sim >= 93 else ("dg-warn", "⚠ diverge")
            st.markdown(
                f'Titolo nel docx: *{head["title_guess"]}* — '
                f'<span class="{badge[0]}">{badge[1]} ({sim:.0f})</span>',
                unsafe_allow_html=True,
            )

        # ---- autori -------------------------------------------------
        st.markdown("##### 👤 Autori e ruoli (aggiungi/correggi le righe)")
        base = pd.DataFrame(
            [(a.role or "", a.name) for a in (entry.authors if entry else [])],
            columns=["Ruolo", "Nome"],
        )
        edited = st.data_editor(
            base, key=f"authors_{no}", num_rows="dynamic",
            use_container_width=True, hide_index=True,
            column_config={
                "Ruolo": st.column_config.SelectboxColumn(
                    options=[*config.ruoli, ""], width="small"),
                "Nome": st.column_config.TextColumn(width="large"),
            },
        )
        if head and head["authors"]:
            st.caption("Nel docx: " + "; ".join(
                f"{r} {n}".strip() for r, n in head["authors"]))
        if head and (head["revisionato"] or head["commissione"]):
            st.caption(
                (f"Revisionato da: {head['revisionato']} · "
                 if head["revisionato"] else "")
                + (f"Commissione: {head['commissione']}"
                   if head["commissione"] else ""))

    # ---- foto autori ------------------------------------------------
    with right:
        st.markdown(f"##### 📷 Foto autori · {len(folder.author_photos)}")
        _gallery(folder.author_photos, "author", f"a{no}",
                 photo_overrides, per_row=3)
        _photo_hints(edited, folder.author_photos)
        new_photos = st.file_uploader(
            "Aggiungi o sostituisci foto (stesso nome = sostituzione)",
            type=IMG_UPLOAD_TYPES, accept_multiple_files=True,
            key=f"upl_photo_{no}",
        )
        if new_photos:
            _save_uploads(new_photos, folder.path / "foto_autori",
                          f"upl_photo_done_{no}")

    # ---- immagini articolo ------------------------------------------
    st.markdown(f"##### 🖼️ Immagini articolo · {len(folder.content_images)}")
    _gallery(folder.content_images, "content", f"c{no}",
             photo_overrides, per_row=5)
    new_images = st.file_uploader(
        "Aggiungi o sostituisci immagini (stesso nome = sostituzione)",
        type=IMG_UPLOAD_TYPES, accept_multiple_files=True,
        key=f"upl_img_{no}",
    )
    if new_images:
        _save_uploads(new_images, folder.path / "immagini",
                      f"upl_img_done_{no}")

    # ---- esplora la cartella grezza -----------------------------------
    _render_explorer(folder.path, f"art{no}",
                     f"Esplora cartella {folder.name}/ (anteprima docx e file)",
                     expanded=True)

    # ---- conferma ----------------------------------------------------
    st.divider()
    confirmed = st.checkbox(
        f"✅ Articolo {no} validato: titolo, autori, foto e immagini sono giusti",
        key=f"ok_{no}",
    )

    # voce d'indice risultante dalle correzioni
    rows = edited.fillna("") if edited is not None else pd.DataFrame()
    authors = [
        Author(role=(str(r["Ruolo"]).strip() or None),
               name=str(r["Nome"]).strip(),
               raw=f"{str(r['Ruolo']).strip()} {str(r['Nome']).strip()}".strip())
        for _, r in rows.iterrows() if str(r.get("Nome") or "").strip()
    ]
    title_clean = title_val.strip()
    if not title_clean:
        return (entry, confirmed)
    return (IndexEntry(
        article_no=no, title=title_clean, authors=authors,
        author_lines=(entry.author_lines if entry else []),
    ), confirmed)


# ---------------------------------------------------------------- sidebar

with st.sidebar:
    st.header("1 · Ingressi")
    materiale_dir = st.text_input(
        "Cartella materiale/",
        value=st.session_state.get("materiale_dir", ""),
        placeholder=r"C:\...\Materiale",
        help="La cartella con Indice.docx e le sottocartelle numerate degli articoli.",
    )
    uploaded = st.file_uploader("Prima bozza (PDF)", type=["pdf"])

    # scansione del materiale al cambio di cartella
    if materiale_dir and Path(materiale_dir).is_dir():
        if st.session_state.get("materiale_dir") != materiale_dir:
            st.session_state["materiale_dir"] = materiale_dir
            _reset_material_state()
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
    all_validated = False
    if "scan" in st.session_state:
        _material, _indice = st.session_state["scan"]
        detected = _indice.numero_completo if _indice else None
        numero = st.text_input(
            "Numero rivista",
            value=detected or "",
            placeholder="es. 2/2026",
            help="Rilevato dall'indice; correggilo se serve.",
        )
        n_ok = sum(bool(st.session_state.get(f"ok_{f.article_no}"))
                   for f in _material.articles)
        all_validated = (bool(_material.articles)
                         and n_ok == len(_material.articles))
        st.markdown(
            f'<span class="dg-chip">📚 {len(_material.articles)} articoli</span>'
            f'<span class="dg-chip">✅ validati: {n_ok}/{len(_material.articles)}</span>'
            f'<span class="dg-chip">🔍 OCR: {config.ocr.engine}</span>',
            unsafe_allow_html=True,
        )

    st.divider()
    if "scan" in st.session_state and not all_validated:
        st.caption("⬜ Valida tutti gli articoli nello step 2 per procedere "
                   "al controllo intestazioni.")
    elif "scan" in st.session_state and uploaded is None:
        st.caption("⬜ Carica la bozza PDF per procedere al controllo "
                   "intestazioni.")
    elif "scan" in st.session_state and all_validated and uploaded is not None:
        st.caption("✅ Pronto per il controllo intestazioni (step 3).")

# ---------------------------------------------------------------- welcome

if "scan" not in st.session_state:
    st.info(
        "**Per iniziare** — nella barra laterale: ① indica la cartella "
        "`materiale/`, ② carica la prima bozza PDF, ③ conferma il numero "
        "rivista. Poi valida il materiale nello step 2 e premi "
        "**Verifica bozza**.",
        icon="👋",
    )
    st.markdown("""
| | Controllo | Cosa verifica |
|---|---|---|
| 🔢 | **C0** | numero rivista in testatine, piè di pagina e copertina |
| 👤 | **C1** | titoli, autori, ruoli, *Revisionato da*, *Commissione*, foto autori |
| 📝 | **C2** | ogni frase del Word deve comparire nel PDF |
| 🖼️ | **C3** | immagini presenti, didascalie adiacenti e in sequenza |
""")
    st.stop()

material, indice = st.session_state["scan"]
entries = {e.article_no: e for e in (indice.entries if indice else [])}

# ---------------------------------------------------------------- validazione

st.header("2 · Validazione materiale")
st.caption(
    "La verifica confronta la bozza con **questi** dati: se qui c'e' un "
    "errore, ogni segnalazione a valle e' rumore. Controlla ogni articolo, "
    "correggi dove serve e spunta «validato»."
)

_render_explorer(material.root, "root",
                 "Esplora l'intera cartella materiale/", expanded=False)

# vista d'insieme compatta
overview = pd.DataFrame([{
    "": "✅" if st.session_state.get(f"ok_{f.article_no}") else "⬜",
    "N°": f.article_no,
    "Titolo (indice)": (entries[f.article_no].title
                        if f.article_no in entries else "— non in indice —"),
    "Cartella": f.name,
    "Docx": (f.docx.name if f.docx
             else f"⚠️ ambiguo ({len(f.docx_candidates)})"),
    "Immagini": len(f.content_images),
    "Foto": len(f.author_photos),
} for f in material.articles])
st.dataframe(
    overview, use_container_width=True, hide_index=True,
    column_config={
        "": st.column_config.TextColumn(width="small"),
        "N°": st.column_config.NumberColumn(width="small"),
        "Titolo (indice)": st.column_config.TextColumn(width="large"),
    },
)

docx_overrides: dict[int, Path] = {}
photo_overrides: dict[str, str] = {}
edited_entries: dict[int, IndexEntry] = {}

if material.articles:
    tabs = st.tabs([
        ("✅ " if st.session_state.get(f"ok_{f.article_no}") else "")
        + f"Art. {f.article_no}"
        for f in material.articles
    ])
    for folder, tab in zip(material.articles, tabs):
        with tab:
            edited_entry, _ok = _render_article_tab(
                folder, entries.get(folder.article_no),
                docx_overrides, photo_overrides)
            if edited_entry is not None:
                edited_entries[folder.article_no] = edited_entry
else:
    st.warning("Nessuna cartella articolo trovata nel materiale.")

# indice risultante dalle correzioni della validazione
indice_validato: Indice | None = None
if indice is not None:
    indice_validato = indice.model_copy(deep=True)
    indice_validato.entries = [
        edited_entries.get(e.article_no, e) for e in indice.entries
    ]
    known = {e.article_no for e in indice.entries}
    extra = [e for no, e in sorted(edited_entries.items()) if no not in known]
    indice_validato.entries.extend(extra)

# ---------------------------------------------------------------- step 3

st.header("3 · Controllo intestazione")
st.caption(
    "Sezione pre-articoli (numero rivista) e, per l'inizio di ogni "
    "articolo: titolo, autori, ruoli, «Revisionato da», «Commissione» e "
    "foto autori. E' anche qui che il PDF viene estratto (con OCR se la "
    "bozza e' rasterizzata) — il passaggio piu' lento: fatto una volta "
    "sola, viene riusato dal controllo articoli senza rifare l'OCR."
)

header_ready = (uploaded is not None and bool(numero) and all_validated)
header_clicked = st.button(
    "🛡️ Verifica intestazioni", type="primary", disabled=not header_ready,
)
if not header_ready and not all_validated:
    st.caption("⬜ Valida tutti gli articoli nello step 2 per procedere.")
elif not header_ready and uploaded is None:
    st.caption("⬜ Carica la bozza PDF nella barra laterale per procedere.")
elif not header_ready:
    st.caption("⬜ Conferma il numero rivista nella barra laterale.")

if header_clicked:
    _close_header_state()
    st.session_state.pop("result", None)
    with tempfile.NamedTemporaryFile(delete=False, suffix=".pdf") as tmp:
        tmp.write(uploaded.getvalue())
        tmp_pdf_path = tmp.name

    with st.status("Controllo intestazioni in corso…", expanded=True) as status:
        bar = st.progress(0.0)
        log = st.empty()

        def header_progress(phase: str, frac: float) -> None:
            bar.progress(min(frac, 1.0))
            log.text(phase)

        try:
            header_state = check_headers(
                materiale_dir, tmp_pdf_path,
                config=config, numero_override=numero,
                docx_overrides=docx_overrides or None,
                photo_overrides=photo_overrides or None,
                indice_override=indice_validato,
                progress=header_progress)
            st.session_state["header_state"] = header_state
            status.update(label="Intestazioni verificate ✅", state="complete",
                          expanded=False)
        except Exception as exc:
            status.update(label="Controllo fallito", state="error")
            st.exception(exc)

if "header_state" in st.session_state:
    header_state: HeaderCheckState = st.session_state["header_state"]
    header_findings = header_state.header_findings
    h_counts = {"ERROR": 0, "WARNING": 0, "INFO": 0}
    for f in header_findings:
        h_counts[f.severity] += 1

    hc1, hc2, hc3 = st.columns(3)
    hc1.metric("🔴 Errori", h_counts["ERROR"])
    hc2.metric("🟡 Warning", h_counts["WARNING"])
    hc3.metric("🔵 Info", h_counts["INFO"])

    non_info = [f for f in header_findings if f.severity != "INFO"]
    if not non_info:
        st.success("Nessuna anomalia nelle intestazioni.")
    else:
        hdf = pd.DataFrame([{
            "Sev.": f"{SEV_ICON[f.severity]} {f.severity}",
            "_sev": f.severity,
            "Controllo": f.check,
            "Art.": f.article_no if f.article_no is not None else "",
            "Pag.": f.page if f.page is not None else "",
            "Messaggio": f.message,
        } for f in non_info])

        def _header_row_style(row: pd.Series) -> list[str]:
            return [SEV_BG.get(row["_sev"], "")] * len(row)

        styled = (hdf.style.apply(_header_row_style, axis=1)
                  .hide(subset=["_sev"], axis="columns"))
        st.dataframe(
            styled, use_container_width=True, hide_index=True,
            column_config={
                "Messaggio": st.column_config.TextColumn(width="large"),
            },
        )

    st.caption(
        "Rivedi gli errori — se dipendono dal materiale, correggilo nello "
        "step 2 e rilancia il controllo intestazioni. Altrimenti prosegui "
        "con il controllo degli articoli."
    )

# ---------------------------------------------------------------- step 4

if "header_state" in st.session_state:
    st.header("4 · Controllo articoli")
    st.caption(
        "Per ogni articolo: testo mancante e immagini di contenuto (con "
        "didascalie). Riusa il PDF gia' estratto nello step 3."
    )
    articles_clicked = st.button("📄 Verifica testo e immagini",
                                 type="primary")
    if articles_clicked:
        out_dir = Path(tempfile.mkdtemp(prefix="draftguard_out_"))
        with st.status("Controllo articoli in corso…", expanded=True) as status:
            bar = st.progress(0.0)
            log = st.empty()

            def article_progress(phase: str, frac: float) -> None:
                bar.progress(min(frac, 1.0))
                log.text(phase)

            try:
                result = check_articles(
                    st.session_state["header_state"],
                    out_dir=out_dir, progress=article_progress)
                st.session_state["result"] = result
                status.update(label="Articoli verificati ✅", state="complete",
                              expanded=False)
            except Exception as exc:
                status.update(label="Controllo fallito", state="error")
                st.exception(exc)

# ---------------------------------------------------------------- risultati

if "result" not in st.session_state:
    st.stop()

result = st.session_state["result"]
findings = result.findings
result_entries = {e.article_no: e for e in result.indice.entries}

st.header("5 · Risultati")

counts = {"ERROR": 0, "WARNING": 0, "INFO": 0}
for f in findings:
    counts[f.severity] += 1
anchored = sum(1 for r in result.ranges.values() if r.start is not None)

m1, m2, m3, m4 = st.columns(4)
m1.metric("🔴 Errori", counts["ERROR"])
m2.metric("🟡 Warning", counts["WARNING"])
m3.metric("🔵 Info", counts["INFO"])
m4.metric("📚 Articoli agganciati", f"{anchored}/{len(result.ranges)}")

tab_findings, tab_articles, tab_images, tab_download = st.tabs(
    ["🔍 Findings", "📚 Articoli", "🖼️ Immagini mancanti", "⬇️ Download"])

with tab_findings:
    c1, c2, c3 = st.columns(3)
    sev_filter = c1.multiselect(
        "Severità", ["ERROR", "WARNING", "INFO"],
        default=["ERROR", "WARNING"])
    check_filter = c2.multiselect(
        "Controllo", sorted({f.check for f in findings}))
    art_filter = c3.multiselect(
        "Articolo", sorted({f.article_no for f in findings
                            if f.article_no is not None}))

    filtered = [
        f for f in findings
        if (not sev_filter or f.severity in sev_filter)
        and (not check_filter or f.check in check_filter)
        and (not art_filter or f.article_no in art_filter)
    ]

    if not filtered:
        st.success("Nessun finding con i filtri selezionati.")
    else:
        df = pd.DataFrame([{
            "Sev.": f"{SEV_ICON[f.severity]} {f.severity}",
            "_sev": f.severity,
            "Controllo": f.check,
            "Art.": f.article_no if f.article_no is not None else "",
            "Pag.": f.page if f.page is not None else "",
            "Messaggio": f.message,
            "Score": round(f.score) if f.score is not None else None,
        } for f in filtered])

        def _row_style(row: pd.Series) -> list[str]:
            return [SEV_BG.get(row["_sev"], "")] * len(row)

        styled = (df.style.apply(_row_style, axis=1)
                  .hide(subset=["_sev"], axis="columns"))
        st.dataframe(
            styled, use_container_width=True, hide_index=True,
            height=520,
            column_config={
                "Messaggio": st.column_config.TextColumn(width="large"),
            },
        )
        st.caption(f"{len(filtered)} finding mostrati su {len(findings)} totali.")

with tab_articles:
    art_rows = []
    for no, rng in sorted(result.ranges.items()):
        entry = result_entries.get(no)
        art_rows.append({
            "N°": no,
            "Titolo": entry.title if entry else "?",
            "Pagine": (f"{rng.start}–{rng.end}" if rng.start else "non trovato"),
            "Match titolo": round(rng.score),
            "OCR": "🔍" if rng.ocr_mode else "",
        })
    st.dataframe(pd.DataFrame(art_rows), use_container_width=True,
                 hide_index=True)
    st.caption("🔍 = range con pagine ricostruite via OCR "
               "(soglie piu' permissive, match meno precisi).")

with tab_images:
    missing_imgs = [
        f for f in findings
        if f.check in ("C3_IMMAGINE", "C1_FOTO")
        and f.found is None and f.expected
        and f.severity in ("ERROR", "WARNING")
        and Path(f.expected).exists()
    ]
    if not missing_imgs:
        st.success("Nessuna immagine mancante.")
    else:
        cols = st.columns(4)
        for i, f in enumerate(missing_imgs):
            with cols[i % 4]:
                try:
                    st.image(str(f.expected), width=170)
                except Exception:
                    st.text(Path(f.expected).name)
                st.caption(f"{SEV_ICON[f.severity]} {Path(f.expected).name} "
                           f"(art. {f.article_no})")

with tab_download:
    st.markdown("I due output principali, pronti da girare alla redazione:")
    d1, d2, d3 = st.columns(3)
    if result.annotated_pdf and result.annotated_pdf.exists():
        d1.download_button(
            "🖍️ Bozza annotata (PDF)", result.annotated_pdf.read_bytes(),
            file_name="bozza_annotata.pdf", mime="application/pdf",
            use_container_width=True)
    if result.report_html and result.report_html.exists():
        d2.download_button(
            "📊 Report (HTML)", result.report_html.read_bytes(),
            file_name="report.html", mime="text/html",
            use_container_width=True)
    if result.report_json and result.report_json.exists():
        d3.download_button(
            "🧾 Findings (JSON)", result.report_json.read_bytes(),
            file_name="findings.json", mime="application/json",
            use_container_width=True)
