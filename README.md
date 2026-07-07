# DraftGuard (Bozza-Checker)

Tool locale, single-user, per il controllo automatico di coerenza tra il
materiale editoriale (indice + cartelle articolo con Word e immagini) e la
prima bozza PDF impaginata dai grafici. Output: report delle incongruenze con
numero di pagina + copia del PDF con annotazioni/evidenziazioni.

## Installazione

Python ≥ 3.11:

```
pip install -r requirements.txt
```

## Uso

Frontend Streamlit (consigliato):

```
streamlit run app.py
```

1. **Input** — path della cartella `materiale/` e upload della bozza PDF;
   conferma del numero rivista rilevato dall'indice.
2. **Mapping** — tabella degli articoli rilevati, selezione manuale del docx
   nelle cartelle ambigue, override contenuto/foto autore.
3. **Esecuzione** — bottone *Verifica* con progress bar per fase.
4. **Risultati** — tabella findings filtrabile, thumbnail delle immagini
   mancanti, download di PDF annotato, report HTML e findings JSON.

In alternativa, da riga di comando:

```
python -m core.pipeline materiale/ bozza.pdf -o out/ [--numero 2/2026]
```

## Controlli

| Controllo | Cosa verifica |
|---|---|
| **C0** | numero rivista/quaderno in testatine, piè di pagina e copertina |
| **C1** | coerenza a tre vie indice ↔ docx ↔ PDF: titoli, autori, ruoli, `Revisionato da:`/`Commissione:`, foto autore |
| **C2** | completezza del testo: match fuzzy frase/paragrafo nel range pagine dell'articolo, blocchi mancanti raggruppati |
| **C3** | presenza immagini (pHash → ORB → template matching) + didascalie (presenza, adiacenza, sequenza numerica) |

Severità: `ERROR` (incongruenza certa), `WARNING` (da verificare a occhio),
`INFO` (nota non bloccante). Soglie e pattern in [config.yaml](config.yaml).

## Struttura del materiale attesa

```
materiale/
├── Indice.docx                    # fonte di verità: titoli, autori, numero rivista
├── 01_NomeArticolo/
│   ├── articolo.docx
│   ├── immagini/                  # figure, tabelle, formule
│   └── foto_autori/               # foto personali degli autori
└── 02_.../
```

L'ingestione è tollerante: le sottocartelle sono classificate per euristica
(`autor*`, `foto*` → foto autore) con override in UI; l'associazione
cartella → articolo avviene tramite il prefisso numerico.

## Test

```
python -m pytest tests/ -q
```

Le fixture sono docx/PDF sintetici generati a runtime; il test di accettazione
(`tests/test_pipeline.py`) inserisce ad arte numero rivista errato, paragrafo
rimosso e nome autore alterato, e verifica che vengano tutti trovati senza
falsi errori.

## OCR fallback

La via primaria resta il testo nativo del PDF. Se una pagina è rasterizzata o
con testo in curve (piena di immagini, quasi nessun testo) e `ocr.engine` è
configurato, il testo viene ricostruito via OCR in modo trasparente
([ocr/fallback.py](ocr/fallback.py) + [pdf_extract.py](core/pdf_extract.py)).

- **`winocr`** (implementato, default): Windows.Media.Ocr nativo di
  Windows 10/11 — CPU, nessun binario esterno, `pip install winocr`; richiede
  il language pack della lingua in `ocr.lingua`.
- `tesseract`, `unlimited-ocr` (server vLLM/SGLang con GPU NVIDIA), `claude`
  (visione): predisposti, non agganciati.

Con `ocr.engine: none` il tool rileva comunque le pagine non verificabili e lo
segnala nel report.

## Fase 2 (predisposta, off di default)

- **Triage LLM** ([llm/triage.py](llm/triage.py)): classificazione dei WARNING
  testuali C2 via Claude API (`llm.triage: true` + `ANTHROPIC_API_KEY`).
