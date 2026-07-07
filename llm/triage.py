"""Triage LLM dei WARNING testuali di C2 (opzionale, fase 2 — spec §6).

Invia a Claude la coppia (frammento docx, frammento PDF) chiedendo una
classificazione {benigno | refuso | contenuto_perso}. Attivo solo con
``llm.triage: true`` in config e chiave ANTHROPIC_API_KEY in ``.env``.
Il sistema resta pienamente funzionante senza.

Usa structured outputs (``output_config.format``) cosi' la risposta e'
sempre JSON valido conforme allo schema.
"""

from __future__ import annotations

import json
import os

from core.config import Config
from core.findings import Finding

_MODEL = "claude-opus-4-8"

_SCHEMA = {
    "type": "object",
    "properties": {
        "classe": {
            "type": "string",
            "enum": ["benigno", "refuso", "contenuto_perso"],
        },
        "motivo": {"type": "string"},
    },
    "required": ["classe", "motivo"],
    "additionalProperties": False,
}

_PROMPT = """Confronta i due frammenti di testo di una rivista tecnica italiana.
Il primo viene dal Word originale, il secondo dal PDF impaginato
(eventualmente ricostruito via OCR, quindi con possibili errori di lettura).
Classifica la differenza:

- benigno: sola riformattazione, sillabazione, punteggiatura tipografica,
  o artefatti OCR che non alterano il contenuto
- refuso: parola alterata/errore di battitura introdotto dall'impaginazione
- contenuto_perso: parole o frasi presenti nel Word mancano nel PDF

ORIGINALE (Word):
{expected}

IMPAGINATO (PDF):
{found}
"""


def triage_warnings(findings: list[Finding], config: Config) -> list[Finding]:
    """Arricchisce i WARNING C2 con la classificazione LLM (in ``message``).
    I finding classificati «benigno» vengono declassati a INFO."""
    if not config.llm.triage:
        return findings
    try:
        import anthropic
    except ImportError:
        return findings
    if not os.environ.get("ANTHROPIC_API_KEY"):
        return findings

    client = anthropic.Anthropic()
    for finding in findings:
        if finding.check != "C2_TESTO" or finding.severity != "WARNING":
            continue
        if not finding.expected or not finding.found:
            continue
        try:
            response = client.messages.create(
                model=_MODEL,
                max_tokens=300,
                output_config={"format": {
                    "type": "json_schema", "schema": _SCHEMA,
                }},
                messages=[{"role": "user", "content": _PROMPT.format(
                    expected=finding.expected, found=finding.found)}],
            )
            if response.stop_reason == "refusal":
                continue
            text = next(
                (b.text for b in response.content if b.type == "text"), "")
            data = json.loads(text)
            classe = data["classe"]
            motivo = data["motivo"]
            finding.message += f" [triage LLM: {classe} — {motivo}]"
            if classe == "benigno":
                finding.severity = "INFO"
        except Exception:
            continue  # il triage non deve mai bloccare il run
    return findings
