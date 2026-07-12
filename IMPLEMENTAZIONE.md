# Bozza-Checker — Stato dell'implementazione

Documento tecnico di riferimento: cosa è stato costruito, come funziona,
cosa è stato verificato su materiale reale, cosa manca e cosa conviene
aggiungere. Non sostituisce il [README.md](README.md) (quick start) né la
specifica originale — è il ponte tra le due, aggiornato al 2026-07-06.

---

## 1. Stato generale

MVP completo (milestone M1–M6 della specifica) **più** una parte di M7
(OCR fallback) anticipata perché necessaria fin dal primo numero reale
testato. Tarato una volta su un numero reale pubblicato dall'Ordine degli
Ingegneri di Roma (quaderno 1/2025, bozza da 72 pagine). 24 test automatici
su fixture sintetiche, tutti verdi.

Cosa NON è stato fatto: taratura su un secondo numero reale (servirebbe per
capire quanto le soglie attuali generalizzano), collegamento di un engine
OCR multipiattaforma (winocr è Windows-only), triage LLM attivato (il codice
c'è, è spento), packaging/distribuzione.

---

## 2. Architettura effettiva

```
app.py                     Frontend Streamlit (ingressi → validazione materiale → verifica → risultati)
config.yaml                Soglie, ruoli, pattern, feature flag — vedi §4
core/
  normalize.py             Unica funzione di normalizzazione testo (NFKC, legature, apostrofi,
                            de-sillabazione, unificazione parentesi OCR)
  config.py                Config pydantic caricata da config.yaml; Config.soglie_for(ocr_mode)
                            restituisce le soglie effettive (standard o rilassate per pagine OCR)
  findings.py               Modello Finding (pydantic) + FindingCollector (id progressivi, sort)
  ingest.py                 Scansione materiale/, classificazione cartelle→articolo, immagini
                            contenuto vs foto autore (euristica + override)
  parse_indice.py           Parser Indice.docx: numero rivista, titoli, autori, ruoli
  parse_articolo.py         Parser articolo.docx: titolo, autori, Revisionato da/Commissione,
                            corpo (paragrafi+tabelle in ordine), didascalie, immagini incorporate
  pdf_extract.py            PyMuPDF: blocchi+bbox per pagina, riordino colonne, candidato-titolo,
                            immagini raster (CMYK→RGB), + fallback OCR trasparente (vedi §3.6)
  segment.py                Mapping articoli↔range di pagine (DP anti-falsi-aggancio, vedi §3.2)
  textmatch.py              best_match(): ricerca fuzzy con localizzazione (pagina, bbox, estratto)
  checks/
    c0_numero.py            Numero rivista in testatine/piè di pagina/copertina
    c1_metadata.py           Titoli, autori (con varianti abbreviate), ruoli, campi articolo
    c2_testo.py              Completezza testo: paragrafi→frasi, blocchi mancanti raggruppati
    c3_immagini.py           pHash → ORB → template matching; didascalie (presenza/adiacenza/sequenza)
  annotate.py               PDF annotato: highlight, note a fumetto, pagine di riepilogo
  report.py                  Report HTML (Jinja2) + export JSON
  pipeline.py               Orchestrazione end-to-end + CLI (python -m core.pipeline)
ocr/fallback.py             Engine OCR (winocr implementato; tesseract/unlimited-ocr/claude stub)
llm/triage.py               Triage LLM dei WARNING C2 (opzionale, off di default)
tests/                      24 test su fixture sintetiche (docx e PDF generati a runtime)
```

Flusso dati (`core/pipeline.run_checks`):

1. `scan_material` → `Material` (cartelle, docx, immagini classificate)
2. `parse_indice` → `Indice` (numero rivista, `IndexEntry[]` con autori/ruoli)
3. `parse_articolo` per ogni cartella → `ArticleSource` (testo, autori, campi, didascalie)
4. `PdfDoc(pdf_path, ocr_engine=...)` → estrazione pagina per pagina, con OCR trasparente dove serve
5. `segment()` → `dict[article_no, ArticleRange]` (pagina inizio/fine per articolo)
6. `check_c0` (globale) poi `check_c1`/`check_c2`/`check_c3` per ogni articolo con range trovato
7. `annotate_pdf` + `save_report` → output in `out/`

---

## 3. Come funzionano i controlli (dettagli che contano)

### 3.1 Normalizzazione (`core/normalize.py`)
Unico punto di normalizzazione testo, usato ovunque (docx, PDF, OCR). Pipeline:
rimozione soft-hyphen → fusione sillabazione a fine riga (`parola-\nzione` →
`parolazione`) → legature (ﬁ→fi ecc.) → apostrofi/virgolette tipografiche →
**unificazione parentesi `[`/`{`→`(`, `]`/`}`→`)`** (aggiunta durante la
taratura: l'OCR confonde spesso i tipi di parentesi) → NFKC → trattini
en/em→`-` → minuscolo → collasso whitespace. Idempotente (testato).

`build_role_regex(ruoli)` costruisce una regex che matcha un ruolo con o
senza punteggiatura (`Ing.`/`ing`/`ING`), usata sia per il parsing sia per il
confronto ruoli.

### 3.2 Segmentazione (`core/segment.py`) — riscritta dopo il primo test reale
La prima versione (greedy: per ogni titolo, la pagina col punteggio più
alto) falliva sistematicamente: il sommario impaginato a pagina 7 conteneva
tutti i titoli in corpo leggibile e "vinceva" per ogni articolo. Versione
attuale:

- **Rilevamento pagine-indice**: una pagina dove matchano ≥2 titoli con
  score ≥ 90 è considerata sommario/strillo di copertina, non inizio
  articolo, ed è esclusa dai candidati.
- **Assegnazione con programmazione dinamica**: gli articoli compaiono in
  bozza nello stesso ordine dell'indice. La DP massimizza la somma dei
  punteggi accettati con vincolo di pagine strettamente crescenti — non è un
  best-match indipendente per titolo, ma un'assegnazione globale coerente
  con l'ordine.
- Le soglie di aggancio sono per-pagina (`config.soglie_for(page.ocr_used)`):
  una pagina ricostruita via OCR usa la soglia titolo più permissiva (70 vs 93)
  perché il font display dei titoli (spesso corsivo/grafico) genera più
  errori OCR del corpo testo.
- Titolo non agganciato → `ERROR` "articolo non trovato" e i controlli C1/C2/C3
  di quell'articolo vengono saltati (evita cascate di falsi positivi).
- **Limite noto**: se un layout usa testatine correnti col titolo dell'articolo,
  una pagina di transizione (fine articolo A + inizio articolo B) può matchare
  due titoli e venire esclusa come "pagina-indice", impedendo l'aggancio di B.
  Non osservato sul numero reale testato (le testatine sono generiche); se
  capitasse, alzare la soglia `_INDEX_PAGE_SCORE` o richiedere ≥3 match.
- `ArticleRange.ocr_mode` è True se **una qualunque** pagina del range è
  stata ricostruita via OCR — usato a valle da C1/C2/C3 per scegliere soglie
  e severità.

### 3.3 C0 — Numero rivista (`core/checks/c0_numero.py`)
Cerca il pattern numero/anno solo in testatine/piè di pagina (bande al 12%
superiore/inferiore della pagina) più l'intera pagina 1 (copertina) — non
sull'intero corpo testo, altrimenti citazioni normative tipo "D.P.R.
380/2001" avrebbero generato falsi positivi. Non ancora testato contro un
caso reale con numero effettivamente sbagliato (nel numero 1/2025 reale il
numero era sempre corretto); la logica è verificata dal test sintetico
`test_pipeline.py::test_acceptance`.

### 3.4 C1 — Metadati (`core/checks/c1_metadata.py`) — riscritto due volte
**Titolo**: nei docx reali il titolo non è mai il primo paragrafo (spesso
c'è prima "A cura di:", righe autori, campi). Il confronto ora cerca il
titolo tra i primi 10 paragrafi del docx (miglior `token_sort_ratio` +
fallback su `partial_ratio` sul blocco concatenato), non solo sul primo
paragrafo. Se nessun paragrafo supera nemmeno una soglia minima (40), si
assume che il docx semplicemente non riporti il titolo in testata → `INFO`,
non `ERROR` (falso positivo osservato ed eliminato).

**Autori**: oltre al nome completo, si prova un set di varianti
(`_name_variants`): Cognome-Nome invertito, iniziale-puntata+cognome
(`F. Macera`), iniziale-puntata+nome — perché in bozza gli autori compaiono
spesso abbreviati ("A cura di: Ing. F. Macera"). Il match nel PDF richiede
punteggio 100 per la presenza "pulita"; tra soglia e 100 → `WARNING`
"possibile refuso"; sotto soglia → `ERROR` (o `WARNING` se la pagina è OCR,
perché l'OCR altera sistematicamente i nomi propri — non è affidabile
dichiararli mancanti con certezza).

**Ruoli**: confronto esatto sul prefisso canonico (`canon_role`: toglie punti
e spazi, minuscolo). Sia indice↔docx sia (quando il nome è stato trovato nel
PDF) ruolo-nel-contesto-immediatamente-precedente-al-nome nel PDF. Trovato un
caso reale genuino: ruolo `Prof.` nell'indice vs `Ing.` nel docx per lo
stesso autore — segnalato correttamente come `ERROR`.

**Campi articolo** (`Revisionato da:`/`Commissione:`): nei docx reali
l'etichetta e il valore possono stare su paragrafi Word separati (Word li
tratta come due paragrafi anche se visivamente sembrano la stessa riga) →
`parse_articolo` ora guarda fino a 2 paragrafi successivi se il valore dopo
i due punti è vuoto.

### 3.5 C2 — Completezza testo (`core/checks/c2_testo.py`)
Due passate: paragrafo (best `partial_ratio` nel range pagine) poi, per i
paragrafi trovati, frase per frase con `pysbd` (regola italiana). Paragrafi
sotto soglia in passata 1 vengono raggruppati se contigui (un blocco saltato
= un solo Finding, non N). Frasi sotto 25 caratteri normalizzati sono escluse
dal confronto per-frase (coperte solo dal match di paragrafo — altrimenti
troppi falsi match su frammenti generici).

Esclusioni dal corpo confrontato (`_body_paragraphs`, ampliate durante la
taratura): righe autori, titolo dell'indice, title_guess del docx,
Revisionato da/Commissione, didascalie, **paragrafi sotto la soglia minima
di lunghezza** (celle di tabella numeriche tipo "13,38" generavano `ERROR`
spuri), e — aggiunta più importante — **qualunque paragrafo tra i primi 10
che matcha per ≥85 il titolo dell'indice**, perché il titolo/sottotitolo in
testata compare spesso più volte o spezzato su più paragrafi nel docx, e in
bozza è in font display che l'OCR legge male: senza questa esclusione
generava sistematicamente falsi `ERROR` "testo mancante" sul titolo stesso.

Sulle pagine OCR si usano le soglie rilassate (`frase_ok: 90` invece di 96,
`frase_warning: 75` invece di 85).

### 3.6 OCR fallback (`ocr/fallback.py` + `core/pdf_extract.py`) — non previsto nel piano originale come M1-M6, anticipato da M7
Scoperta della taratura: le bozze reali di questo editore sono
**completamente rasterizzate** — ogni pagina è un'immagine a piena pagina
(~300 dpi), zero layer testuale nativo, salvo le note del revisore
("QUESTA IMMAGINE VA CAMBIATA") che restano testo vero. È esattamente il
caso patologico previsto dalla specifica §5 ("bozza esportata con testo in
curve/outline"), ma sistematico su tutte le 72 pagine anziché eccezionale.

Soluzione implementata: `PdfDoc` accetta un `ocr_engine` opzionale. Per ogni
pagina la cui copertura immagini è sopra `_OCR_MIN_IMG_COVERAGE` (50%
dell'area), la pagina viene rasterizzata a zoom 3.0 (~216 dpi) e passata
all'engine OCR. Le righe OCR (con bbox in pixel) sono raggruppate in
blocchi-paragrafo (`_group_ocr_lines`: stessa colonna, gap verticale
coerente, corpo simile) e riproiettate in punti PDF, **aggiunte** ai blocchi
di testo nativo già presenti (mai in sostituzione) — così il resto della
pipeline (segmentazione, C1/C2/C3, evidenziazione) tratta le pagine OCR
esattamente come le pagine native, senza codice speciale a valle salvo il
flag `PdfPage.ocr_used` / `ArticleRange.ocr_mode` che abbassa soglie e
severità.

**Correzione post-taratura (2026-07-06)**: la prima versione subordinava
l'OCR a `native_chars < 300` oltre alla copertura immagini — l'idea era "se
c'è già abbastanza testo nativo, la pagina non è rasterizzata". Sbagliato
nel caso reale: la bozza arriva già con **commenti di revisione manuale**
del grafico/redattore sovrapposti alla pagina (es. "QUESTA IMMAGINE VA
CAMBIATA, prendetene una da shutterstock…") — testo nativo vero, ma è
esattamente il tipo di annotazione che l'applicazione deve *generare* lei
stessa al posto dell'intervento manuale, non un segnale che la pagina
sottostante abbia un layer testuale utilizzabile. Sulla pagina 34 del
numero reale, 339 caratteri di commento manuale erano sopra la soglia dei
300 e disattivavano l'OCR, lasciando non verificato tutto il contenuto
editoriale reale (rasterizzato) sotto quel commento. Il criterio ora si
basa **solo sulla copertura immagini**: se la pagina è per metà o più
coperta da raster, l'OCR scatta comunque, a prescindere da quanto testo
nativo (commenti compresi) sia già presente.

Engine implementati: **`winocr`** (Windows.Media.Ocr via `pip install
winocr`) — nessun binario esterno, CPU, ~0.7s/pagina a zoom 3, qualità buona
sul corpo testo (quasi perfetta), sistematicamente imprecisa sui titoli in
font display — e **`unlimited-ocr`** (2026-07-14): client HTTP verso un
server OpenAI-compatibile (vLLM/SGLang locale con GPU NVIDIA, come previsto
dalla specifica §5), interrogato con una chat completion contenente
l'immagine e un prompt che chiede esplicitamente testo+bbox in **JSON**
(`{"lines": [{"text": ..., "bbox": [x0,y0,x1,y1]}, ...]}`) — bypassa
l'incertezza sul formato nativo di "grounding" del modello, che la
specifica lasciava aperto ("token di grounding", senza contratto preciso).
`UnlimitedOcrEngine._parse_lines` gestisce sia risposta JSON pura sia
avvolta in un blocco ` ```json `, e scarta silenziosamente righe malformate
(bbox incompleto, testo vuoto) invece di far fallire l'intera pagina.

**Selezione automatica (`ocr.engine: auto`, ora il default)**: `get_engine`
rileva la GPU NVIDIA via `nvidia-smi -L` (nessuna dipendenza extra,
`shutil.which` + `subprocess`, timeout 3s) e la raggiungibilità del server
via `GET {base_url}/models` (timeout 2s). Se entrambi sono veri usa
`unlimited-ocr`; altrimenti ripiega su `winocr` (Windows) o su nessun
engine (altre piattaforme, con l'avviso di `detect_ocr_cases`). Un engine
esplicito (`winocr` o `unlimited-ocr` diretti in config) salta questi
controlli — utile per chi sa già che il server è attivo. Con `ocr.engine:
none`, `detect_ocr_cases` segnala comunque le pagine non verificabili
invece di processarle silenziosamente in errore.

**Limite residuo**: `winocr` resta Windows-only; su Linux/Mac senza GPU
l'unica via è `tesseract`, non ancora agganciato (vedi §5). Il default
`auto` su questa macchina di sviluppo (niente GPU NVIDIA) ripiega
correttamente su `winocr` — verificato con test che mockano
`_has_nvidia_gpu`/`_unlimited_ocr_reachable` (nessun modo di testare il
percorso reale senza un server vLLM/SGLang attivo).

### 3.7 C3 — Immagini (`core/checks/c3_immagini.py`)
Pipeline pHash → ORB con omografia RANSAC → template matching multi-scala
sulla pagina rasterizzata, esattamente come da specifica. Aggiunta dopo il
test reale: su bozza rasterizzata (`rng.ocr_mode`), un mancato match di
immagine o foto-autore degrada da `ERROR` a `WARNING` — il confronto pixel
tra una figura del materiale e una striscia di pagina intera (l'unità
minima disponibile quando non c'è testo nativo a delimitare i bbox) non dà
la stessa certezza del confronto contro un'immagine con bbox preciso
estratta da un PDF con testo nativo.

### 3.8 Step di validazione del materiale (UI, 2026-07-12)
Prima della verifica, la UI impone una **validazione visiva della base**:
per ogni articolo una scheda con titolo dell'indice (modificabile,
confrontato in tempo reale col titolo del docx), autori e ruoli in tabella
editabile (righe aggiungibili/eliminabili), gallerie di anteprime per foto
autori e immagini con riclassificazione (`contenuto ↔ foto autore`) ed
**esclusione** per singola immagine, ricaricamento file direttamente nella
cartella materiale (stesso nome = sostituzione), e un suggerimento
automatico cognome↔nome-file che segnala gli autori senza foto. La verifica
si abilita solo quando tutti gli articoli sono spuntati come validati.

Lato pipeline questo si appoggia a due estensioni di `run_checks`:
`indice_override` (un `Indice` già corretto dall'utente, che sostituisce il
parsing di `Indice.docx`) e il valore `"exclude"` in `photo_overrides`
(l'immagine sparisce da entrambi gli elenchi e non viene controllata).
Razionale: le correzioni dell'utente non toccano mai i file del materiale
(tranne gli upload espliciti) — vivono nella sessione e vincono sul parsing.

**Esploratore file (2026-07-13).** Sia sull'intera cartella materiale sia su
ogni singola cartella articolo, un pannello mostra l'albero testuale
completo (icone per tipo, dimensione file) e un selettore con anteprima:
i `.docx` sono renderizzati in HTML fedele a Word via **mammoth**
(immagini incorporate come data URI, grassetto/corsivo/tabelle preservati),
le immagini a piena dimensione, gli altri file solo scaricabili. Nota
implementativa: Streamlit non permette `st.expander` annidati, quindi
l'albero è testo puro (`st.code`, stile comando `tree`) invece di
sottocartelle collassabili — a queste profondità (2-3 livelli) resta
comunque leggibile in un colpo d'occhio.

**Bug da ricordare — chiavi widget senza lo scope del chiamante.** L'esploratore
e' invocato piu' volte sulla stessa pagina (una volta sull'intera cartella
materiale, una volta per ciascun articolo) e puo' capitare che due chiamate
propongano in anteprima di default lo stesso file (es. il primo file
alfabetico dell'intero albero e' anche il primo file della cartella del
primo articolo). Il bottone di download dentro `_render_preview` usava
`key=f"dg_dl_{path}"` — senza lo `state_key` del chiamante, due esploratori
che risolvono sullo stesso path producevano la stessa key e Streamlit
rifiutava il secondo con `StreamlitDuplicateElementKey` (mai visto nei test
manuali precedenti perche' non era mai capitato che i default coincidessero;
riprodotto e corretto durante il collaudo del checkpoint a step, vedi §3.9).
Lezione generale: se una funzione di rendering puo' essere chiamata piu'
volte nella stessa pagina, **ogni** key al suo interno deve includere
l'identificatore del chiamante, non solo dati che sembrano "abbastanza
specifici" (un path di file non e' unico se due chiamate lo raggiungono
entrambe).

### 3.9 Pipeline a step con checkpoint (2026-07-13)
Il PDF si divide concettualmente in sezioni — pre-articoli (copertina,
sommario), un blocco per ciascun articolo, post-articoli (non ancora
controllato) — e i controlli si eseguono in due fasi separate da un
checkpoint di validazione, non piu' tutti insieme:

- **Step 1 — intestazione** (`core.pipeline.check_headers`): C0 (numero
  rivista, pre-articoli) + C1 (titolo/autori/ruoli/Revisionato
  da/Commissione) + foto autori (`check_author_photos`, spostato fuori da
  `check_c3` — vedi sotto) per l'inizio di ciascun articolo. E' anche qui
  che avviene il lavoro costoso — ingestione, parsing, estrazione PDF con
  OCR, segmentazione — perche' e' un prerequisito di entrambi gli step e
  va fatto una volta sola. Ritorna un `HeaderCheckState` che tiene aperto
  il `PdfDoc` gia' estratto.
- **Step 2 — corpo articolo** (`core.pipeline.check_articles`): C2 (testo
  mancante) + C3 sulle sole immagini di contenuto con didascalie
  (`check_content_images`), riusando il `PdfDoc` dello step 1 — nessuna
  nuova estrazione/OCR. Chi possiede lo stato resta responsabile di
  chiudere `state.pdf` quando non serve piu' (in `run_checks`, che
  incatena i due step senza checkpoint per CLI/`evaluate.py`, lo si chiude
  subito dopo; nella UI si chiude solo quando parte un nuovo step 1 o
  cambia la cartella materiale, cosi' si puo' rilanciare lo step 2 piu'
  volte sullo stesso step 1 senza rifare l'OCR).

`core/checks/c3_immagini.py` e' stato diviso in due entry point pubblici
oltre al vecchio `check_c3` (rimasto come scorciatoia combinata per uso non
interattivo e test): `check_author_photos` (solo foto autore → `C1_FOTO`,
usato nello step 1 perche' concettualmente e' un controllo di intestazione)
e `check_content_images` (immagini di contenuto + didascalie → `C3_IMMAGINE`/
`C3_DIDASCALIA`, step 2). La UI (`app.py`) chiama `check_headers` dietro il
bottone "Verifica intestazioni", mostra i finding con un dataframe filtrato
sui non-INFO, e solo dopo sblocca "4 · Controllo articoli" con il bottone
"Verifica testo e immagini" che chiama `check_articles` sullo stato salvato
in `st.session_state["header_state"]`.

Nota sul sottotitolo: e' stato valutato e scartato durante questa sessione —
nel materiale reale ispezionato non e' emerso un pattern strutturale
affidabile (etichetta+valore su paragrafi separati, posizione fissa
rispetto a "A cura di:") su cui costruire un'estrazione automatica senza
rischiare falsi positivi.

---

## 4. Config attuale (`config.yaml`)

```yaml
soglie:            # pagine con testo nativo
  titolo: 93        autore: 95        campi_articolo: 95
  frase_ok: 96       frase_warning: 85  frase_min_len: 25
  phash_match: 10    phash_nomatch: 25  orb_min_inliers: 12
soglie_ocr:         # pagine ricostruite via OCR (piu' permissive)
  titolo: 70         autore: 80         campi_articolo: 80
  frase_ok: 90        frase_warning: 75
ocr:
  engine: auto        lingua: it          # auto sceglie unlimited-ocr se c'e' GPU
  unlimited_ocr_url: http://localhost:8000/v1
llm:
  triage: false
```

Le soglie `soglie` sono ancora quelle di specifica originaria, **mai
tarate al ribasso** su un caso reale con testo nativo (il PDF reale
disponibile era interamente rasterizzato). Le soglie `soglie_ocr` sono state
tarate empiricamente su un solo numero — buon punto di partenza, non
validate su un secondo campione.

---

## 5. Cosa manca rispetto al piano originale

| Voce | Stato | Note |
|---|---|---|
| M1–M6 (fondamenta, C0–C3, output, UI) | ✅ Completo | Testato su fixture + 1 numero reale |
| M7 — OCR fallback | 🟡 Parziale | `winocr` e `unlimited-ocr` funzionanti con selezione automatica in base alla GPU (`ocr.engine: auto`); `unlimited-ocr` mai testato contro un server vLLM/SGLang reale (solo mock); `tesseract`/`claude` restano stub che sollevano `NotImplementedError` |
| M7 — triage LLM | 🟡 Scritto, spento | `llm/triage.py` completo, mai eseguito con una vera API key; nessun test |
| Taratura soglie standard (`soglie`, non-OCR) | ❌ Non fatta | Serve un numero reale con **testo nativo** (InDesign, non rasterizzato) per validarle secondo lo scenario originale della specifica |
| Secondo numero reale di verifica | ❌ Non fatto | Le regole aggiunte (esclusione titolo da C2, varianti autore, soglie OCR) sono state derivate da **un solo** campione — rischio di overfitting a quel numero specifico |
| Criterio di accettazione MVP (errori inseriti ad arte su bozza reale) | 🟡 Solo su fixture sintetiche | `test_pipeline.py` lo verifica su docx/PDF generati, non su un vero numero pubblicato con errori noti |
| OCR multipiattaforma | ❌ | Se il tool deve girare anche su Mac/Linux, serve `tesseract` (CPU, ita) come minimo comune denominatore |
| Persistenza/cache dei risultati OCR | ❌ | Ogni run rifà l'intero OCR delle pagine rasterizzate (~2 min per 72 pagine); nessuna cache su disco tra run consecutivi sullo stesso PDF |
| Gestione bozze parzialmente rasterizzate | 🟡 Parziale | La soglia `_OCR_MIN_IMG_COVERAGE`/`_OCR_MIN_NATIVE_CHARS` è euristica; non testata su un PDF misto (alcune pagine native, altre no) |
| Packaging / distribuzione | ❌ | Nessun installer, nessuna verifica su ambiente pulito oltre a `pip install -r requirements.txt` |
| CI | ❌ | I test girano solo manualmente (`pytest`), nessuna pipeline automatica |

---

## 6. Cosa vorrei aggiungere (proposte, in ordine di ritorno atteso)

1. **Triage LLM dei WARNING C2** (ritorno alto, costo basso) — è già scritto
   e spento in [llm/triage.py](llm/triage.py). Sul numero reale ha prodotto
   50 `WARNING` C2: molti sono probabilmente rumore da OCR (font display,
   confusione caratteri), altri contenuto realmente alterato. Attivarlo
   (basta `llm.triage: true` + `ANTHROPIC_API_KEY`) classificherebbe ognuno
   come benigno/refuso/contenuto-perso e declasserebbe automaticamente i
   benigni a `INFO`, tagliando il rumore che oggi l'utente deve filtrare a
   mano.

2. **Cache OCR su disco** — il fallback OCR ricalcola da zero a ogni run
   (~2 minuti su 72 pagine rasterizzate). Una cache chiave
   `(hash del PDF, pagina, zoom)` → testo+bbox eviterebbe di ripetere l'OCR
   quando l'utente rilancia la verifica dopo aver corretto un override in UI
   (es. un docx ambiguo), che oggi costringe a rifare tutto da capo.

3. **Tesseract come secondo engine OCR** — per portabilità (Mac/Linux) e
   come fallback se `winocr` non è disponibile. È già nell'interfaccia
   (`get_engine`), manca solo l'implementazione (rendering pagina →
   `pytesseract.image_to_data` con bbox per parola, stesso raggruppamento
   in blocchi già scritto per winocr).

4. **Secondo numero reale di taratura** — prima di considerare le soglie
   "stabili" servirebbe verificare su un numero diverso (magari con testo
   nativo, per validare finalmente le soglie standard non-OCR mai testate
   nella pratica) se le regole aggiunte ad hoc (esclusione titolo in C2,
   soglia minima lunghezza paragrafo, varianti nome autore) generalizzano o
   erano specifiche del primo campione.

5. **Rilevamento automatico bozza rasterizzata con avviso preventivo in UI**
   — oggi l'utente scopre che sta girando in modalità OCR solo guardando i
   finding `INFO` "N pagine ricostruite via OCR" nel report finale. Sarebbe
   più utile avvisarlo *prima* di lanciare la verifica (subito dopo
   l'upload del PDF, con stima del tempo extra), così sa cosa aspettarsi.

6. **Persistenza tra run per il criterio di accettazione reale** — per
   validare il criterio MVP ("4 errori inseriti ad arte trovati con ≤5 falsi
   positivi") su materiale vero servirebbe un numero già pubblicato di cui
   l'utente conosce gli errori reali della bozza (non inseriti ad arte da
   me), per confrontare i finding del tool con un elenco di errori noti
   indipendente.

7. **Didascalie in docx separato** — nel set di validazione (Q1_26 art. 4,
   R3_25 art. 2) alcune cartelle articolo contengono un `Didascalie.docx` o
   `Foto_Autori.docx` accanto al docx dell'articolo. L'ingestione ora li
   esclude dalla scelta automatica del docx principale, ma il loro *contenuto*
   non viene usato: le didascalie andrebbero lette anche da lì e aggiunte a
   `source.didascalie` per il controllo C3.

8. **Gestione bbox per didascalie su pagine OCR** — `_has_adjacent_caption`
   in C3 usa una distanza in punti PDF (`distanza_max_pt: 40`) tarata per
   testo nativo; sulle pagine OCR i bbox derivano dal raggruppamento righe
   ed è meno certo che la stessa soglia sia corretta — da verificare quando
   arriverà un secondo campione con figure e didascalie su pagine OCR (nel
   numero 1/2025 le didascalie numerate matchavano comunque, ma andrebbe
   testato più a fondo).

---

## 7. Validazione su 4 numeri reali (2026-07-07)

Set di validazione in `data/` (git-ignorata): R1_25, R3_25, R1_26, Q1_26 —
per ognuno materiale, prima bozza con correzioni del revisore e versione
finale pubblicata. Harness: [evaluate.py](evaluate.py) — estrae i commenti
del revisore (ground truth), **ripulisce la bozza dai commenti** (il revisore
spesso incolla il testo corretto/mancante: valutare la bozza commentata
maschererebbe proprio gli errori da trovare) e incrocia i finding per pagina.

| Numero | Pagine | Finding E/W | Pagine con commenti coperte |
|---|---|---|---|
| Q1_26 | 72 | 21/67 | 27/28 |
| R1_25 | 72 | 27/113 | 37/37 |
| R1_26 | 52 | 11/46 | 9/11 |
| R3_25 | 76 | 30/126 | 25/25 |

**Copertura complessiva: 98/101 pagine (~97%).** Le 3 pagine scoperte sono
fuori scope per progetto: correzioni puramente estetiche ("allinea",
"ELIMINA") e un nome nell'editoriale (pagina fuori dai range articolo).
Caso-bandiera verificato: il paragrafo segnalato dal revisore con "VI SIETE
PERSI DEL TESTO" (R1_26, pag. 47) viene trovato come ERROR C2.

Miglioramenti prodotti dalla validazione: esclusione dei docx ausiliari
dall'auto-selezione (`Didascalie.docx`, `Foto_Autori.docx`); aggancio degli
articoli anche via titolo del docx con ERROR C1_TITOLO quando l'indice
diverge dall'impaginato (caso reale R1_26 art. 5, che ha anche rivelato un
articolo assente dalla prima bozza), con guardie contro i nomi di rubrica
("Innovazione Tecnologica") condivisi tra piu' docx o presenti su troppe
pagine.

Margine principale rimasto: il volume di WARNING (46–126 per numero, in
gran parte rumore OCR su bozze rasterizzate) — la leva è il triage LLM già
predisposto (§6.1).

## 8. File di riferimento rapido

- Entry point CLI: [core/pipeline.py](core/pipeline.py) — `python -m core.pipeline materiale/ bozza.pdf -o out/`
- Entry point UI: [app.py](app.py) — `streamlit run app.py`
- Config: [config.yaml](config.yaml), modello in [core/config.py](core/config.py)
- Test: `python -m pytest tests/ -q` (24 test, ~10s)
- Memoria di sessione su questo progetto: vedi memoria persistente
  `draftguard-project-state` (lezioni dalla taratura sul numero 1/2025)
