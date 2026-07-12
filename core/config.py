"""Config tipata (pydantic) caricata da config.yaml."""

from __future__ import annotations

from pathlib import Path

import yaml
from pydantic import BaseModel


class RivistaCfg(BaseModel):
    pattern_numero: str = r"(\d+)\s*[/\-–]\s*(\d{4})"


class SoglieCfg(BaseModel):
    titolo: int = 93
    autore: int = 95
    campi_articolo: int = 95
    frase_ok: int = 96
    frase_warning: int = 85
    frase_min_len: int = 25
    phash_match: int = 10
    phash_nomatch: int = 25
    orb_min_inliers: int = 12


class SoglieOcrCfg(BaseModel):
    """Override delle soglie per le pagine ricostruite via OCR (piu' lasche:
    l'OCR introduce errori sistematici, es. font display)."""
    titolo: int = 70
    autore: int = 80
    campi_articolo: int = 80
    frase_ok: int = 90
    frase_warning: int = 75


class DidascalieCfg(BaseModel):
    pattern: str = r"^(fig(ura)?|tab(ella)?|foto|formula)\.?\s*\d+"
    distanza_max_pt: float = 40


class OcrCfg(BaseModel):
    # auto: usa unlimited-ocr se c'e' una GPU NVIDIA e il server risponde,
    # altrimenti winocr (Windows) — vedi ocr/fallback.py:get_engine
    engine: str = "none"  # auto | none | winocr | tesseract | unlimited-ocr | claude
    lingua: str = "it"
    unlimited_ocr_url: str = "http://localhost:8000/v1"
    unlimited_ocr_model: str = "unlimited-ocr"
    unlimited_ocr_timeout: float = 60.0  # secondi, per pagina (chiamata vision)


class LlmCfg(BaseModel):
    triage: bool = False


class Config(BaseModel):
    rivista: RivistaCfg = RivistaCfg()
    ruoli: list[str] = ["Ing.", "Arch.", "Dott.", "Prof.", "Geom.", "P.I."]
    soglie: SoglieCfg = SoglieCfg()
    soglie_ocr: SoglieOcrCfg = SoglieOcrCfg()
    didascalie: DidascalieCfg = DidascalieCfg()
    ocr: OcrCfg = OcrCfg()
    llm: LlmCfg = LlmCfg()

    def soglie_for(self, ocr_mode: bool) -> SoglieCfg:
        """Soglie effettive: quelle standard, rilassate se il testo delle
        pagine coinvolte viene dall'OCR."""
        if not ocr_mode:
            return self.soglie
        merged = self.soglie.model_copy()
        for name, value in self.soglie_ocr.model_dump().items():
            setattr(merged, name, min(getattr(merged, name), value))
        return merged


def load_config(path: str | Path | None = None) -> Config:
    if path is None:
        path = Path(__file__).resolve().parent.parent / "config.yaml"
    path = Path(path)
    if path.exists():
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        return Config(**data)
    return Config()
