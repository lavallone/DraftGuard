<div align="center">

<img src="assets/logo.svg" alt="DraftGuard" width="140"/>

# DraftGuard

**La prima bozza non va mai in stampa senza scorta.**

Controllo automatico di coerenza tra il materiale editoriale (indice, articoli Word, immagini)
e la prima bozza PDF impaginata — con report delle incongruenze pagina per pagina
e copia del PDF annotata come farebbe un revisore umano.

![Python](https://img.shields.io/badge/Python-3.11%2B-2D5F8A?logo=python&logoColor=white)
![Tests](https://img.shields.io/badge/tests-28%20passed-2EA043)
![Lint](https://img.shields.io/badge/ruff-all%20checks%20passed-F5A623)
![UI](https://img.shields.io/badge/UI-Streamlit-FF4B4B?logo=streamlit&logoColor=white)
![Validazione](https://img.shields.io/badge/validato%20su-4%20numeri%20reali%20(~97%25)-16324F)

</div>

---

## Perché

Prima di ogni uscita, qualcuno confronta a mano la bozza impaginata con il materiale
originale: titoli, autori, ruoli, testo integrale, immagini, didascalie, numero di
rivista. Ore di lavoro ripetitivo in cui basta un attimo per farsi sfuggire un
paragrafo saltato dal grafico o un cognome storpiato.

DraftGuard fa quel confronto in pochi minuti e restituisce due cose:

1. **La bozza annotata** — evidenziazioni sui punti incriminati (rosso = errore,
   giallo = da verificare), note a fumetto dove manca contenuto, pagina di riepilogo
   in testa.
2. **Il report** — HTML navigabile + JSON per confronti tra numeri.

## Cosa trova

Errori **realmente pescati** sui numeri di validazione:

- 📄 un intero **articolo assente** dalla prima bozza (e presente nell'indice)
- ✂️ un **paragrafo perso** dall'impaginatore — lo stesso che il revisore umano aveva
  segnalato con *"VI SIETE PERSI DEL TESTO"*
- 📰 un **titolo divergente** tra indice e impaginato (la bozza usava il titolo del
  Word, l'indice ne annunciava un altro)
- 🎓 un **ruolo sbagliato** (Prof. nell'indice, Ing. nel documento)

## I controlli

| | Controllo | Cosa verifica | Come |
|---|---|---|---|
| 🔢 | **C0 — Numero rivista** | testatine, piè di pagina, copertina | regex su fasce alto/basso pagina |
| 👤 | **C1 — Metadati** | titoli, autori, ruoli, *Revisionato da*, *Commissione*, foto autori | confronto a tre vie indice ↔ Word ↔ PDF, con varianti abbreviate ("Ing. F. Macera") |
| 📝 | **C2 — Completezza testo** | ogni frase del Word deve stare nel PDF | fuzzy matching frase→paragrafo nel range pagine dell'articolo, blocchi mancanti raggruppati |
| 🖼️ | **C3 — Immagini e didascalie** | figure presenti, didascalie adiacenti, sequenza Fig. 1‑2‑3 senza buchi | pHash → ORB → template matching |

Severità: `ERROR` (incongruenza certa) · `WARNING` (da verificare a occhio) · `INFO` (nota).
Tutte le soglie sono in [config.yaml](config.yaml).

## Risultati sulla carta vera

Validato su **4 numeri realmente pubblicati** confrontando i finding del tool con le
correzioni manuali del revisore (estratte automaticamente dalle bozze commentate):

| Numero | Pagine | Pagine con correzioni del revisore | Coperte dal tool |
|---|---|---|---|
| Rivista 1/2025 | 72 | 37 | **37** ✅ |
| Rivista 3/2025 | 76 | 25 | **25** ✅ |
| Rivista 1/2026 | 52 | 11 | 9 * |
| Quaderno 1/2026 | 72 | 28 | 27 |

**Copertura complessiva: 98/101 pagine (~97%).** \* Le pagine scoperte contengono solo
correzioni estetiche ("allinea") o nomi nell'editoriale, fuori scope per progetto.

## Quick start

```bash
pip install -r requirements.txt
streamlit run app.py
```

Poi, in quattro tappe:

1. **Ingressi** — indica la cartella `materiale/` e carica la bozza PDF.
2. **Valida il materiale** — per ogni articolo: titolo (confrontato con il
   docx), autori e ruoli (correggibili in tabella), foto autori e immagini
   (anteprime, riclassificazione, esclusione, ricaricamento file) — con un
   esploratore per sfogliare le cartelle e vedere i `.docx` renderizzati
   come in Word. Se la base è sbagliata, ogni segnalazione a valle è rumore.
3. **Controllo intestazione** — numero rivista, titolo/autori/ruoli/
   Revisionato da/Commissione/foto autori per ogni articolo. È qui che il
   PDF viene estratto (con OCR se serve, il passaggio più lento): fatto una
   volta sola, i controlli sugli articoli lo riusano senza ripeterlo.
   **Checkpoint**: rivedi gli errori, correggi il materiale se serve e
   rilancia, prima di procedere.
4. **Controllo articoli** — testo mancante e immagini di contenuto (con
   didascalie) per ogni articolo, poi il PDF annotato e il report finali.

Da riga di comando:

```bash
python -m core.pipeline materiale/ bozza.pdf -o out/ [--numero 2/2026]
```

Per la validazione su numeri già pubblicati (cartelle in `data/`):

```bash
python evaluate.py            # tutti i numeri
python evaluate.py --issue R1_25
```

## Come funziona

Il controllo è diviso in due step separati da un checkpoint di revisione,
non un'unica passata: prima l'**intestazione** (numero rivista + titolo/
autori/ruoli/foto per ogni articolo — anche il momento in cui il PDF viene
estratto, con OCR se serve), poi, solo dopo la revisione, il **corpo degli
articoli** (testo mancante e immagini di contenuto), che riusa il PDF già
estratto senza ripetere l'OCR.

```mermaid
flowchart LR
    A[📁 materiale/] --> B[Ingestione<br/>+ parsing Word]
    P[📄 bozza PDF] --> C[Estrazione testo<br/>+ OCR se rasterizzata]
    B --> D[Segmentazione<br/>articoli ↔ pagine]
    C --> D
    D --> S1["Step 1 · Intestazione<br/>C0 · titolo/autori/ruoli · foto autori"]
    S1 --> CK{{"Checkpoint<br/>revisione utente"}}
    CK --> S2["Step 2 · Corpo articolo<br/>testo mancante · immagini contenuto"]
    S2 --> F[🖍️ PDF annotato]
    S2 --> G[📊 Report HTML + JSON]
```

- **Normalizzazione unica** (NFKC, legature, sillabazione, apostrofi tipografici)
  condivisa da tutti i confronti — [core/normalize.py](core/normalize.py)
- **Segmentazione robusta**: assegnazione titolo→pagina con programmazione dinamica
  in ordine di indice, esclusione del sommario impaginato, fallback sul titolo del
  Word quando l'indice diverge — [core/segment.py](core/segment.py)
- **OCR trasparente**: se la bozza è rasterizzata (il caso reale di questo editore),
  il testo viene ricostruito con l'OCR nativo di Windows e il resto della pipeline
  non se ne accorge — [ocr/fallback.py](ocr/fallback.py)

## Struttura del materiale attesa

```
materiale/
├── Indice.docx                  ← fonte di verità: titoli, autori, numero rivista
├── 01_NomeArticolo/
│   ├── articolo.docx
│   ├── immagini/                ← figure, tabelle, formule
│   └── foto_autori/             ← foto personali degli autori
└── 02_.../
```

L'ingestione è tollerante: cartelle associate per prefisso numerico, immagini
classificate per euristica (`autor*`, `foto*` → foto autore) con override in UI,
docx ausiliari (`Didascalie.docx`, `Foto_Autori.docx`) riconosciuti ed esclusi
dalla scelta automatica.

## Sviluppo

```bash
python -m pytest tests/ -q      # 28 test su fixture sintetiche
python -m ruff check .          # lint
```

La documentazione tecnica dettagliata (architettura, decisioni, limiti noti,
risultati di validazione) è in [IMPLEMENTAZIONE.md](IMPLEMENTAZIONE.md).

## Roadmap

- [ ] **Triage LLM dei WARNING** — classificazione benigno/refuso/contenuto-perso
  via Claude API per tagliare il rumore OCR (già implementato in
  [llm/triage.py](llm/triage.py), si attiva con `llm.triage: true` + `ANTHROPIC_API_KEY`)
- [ ] **Cache OCR su disco** — evitare di ripetere l'OCR sullo stesso PDF tra run
- [ ] **Tesseract** come engine OCR multipiattaforma (winocr è Windows-only)
- [ ] **`unlimited-ocr` su un server reale** — il client (selezione automatica
  in base alla GPU, chiamata HTTP OpenAI-compatibile) è implementato ma mai
  collaudato contro un vero server vLLM/SGLang, solo con test che mockano
  la risposta
- [ ] **Didascalie da docx separato** — leggere anche `Didascalie.docx` per C3
- [ ] Taratura continua sui prossimi numeri con correzioni
