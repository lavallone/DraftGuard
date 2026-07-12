"""Selezione engine OCR (auto/GPU) e parsing della risposta di unlimited-ocr."""

from __future__ import annotations

from unittest.mock import patch

from core.config import load_config
from ocr.fallback import UnlimitedOcrEngine, get_engine

# ---------------------------------------------------------- parsing risposta

def test_parse_lines_plain_json():
    content = '{"lines": [{"text": "Riga uno", "bbox": [1, 2, 30, 12]}]}'
    lines = UnlimitedOcrEngine._parse_lines(content)
    assert len(lines) == 1
    assert lines[0].text == "Riga uno"
    assert lines[0].bbox == (1.0, 2.0, 30.0, 12.0)


def test_parse_lines_fenced_json():
    content = 'Ecco il risultato:\n```json\n{"lines": [{"text": "A", "bbox": [0, 0, 5, 5]}]}\n```'
    lines = UnlimitedOcrEngine._parse_lines(content)
    assert len(lines) == 1
    assert lines[0].text == "A"


def test_parse_lines_multiple_and_ordered():
    content = ('{"lines": ['
              '{"text": "prima", "bbox": [0, 0, 10, 10]}, '
              '{"text": "seconda", "bbox": [0, 12, 10, 22]}]}')
    lines = UnlimitedOcrEngine._parse_lines(content)
    assert [line.text for line in lines] == ["prima", "seconda"]


def test_parse_lines_skips_malformed_entries():
    content = ('{"lines": ['
              '{"text": "", "bbox": [0, 0, 1, 1]}, '                 # vuoto
              '{"text": "ok", "bbox": [0, 0, 1]}, '                  # bbox incompleto
              '{"text": "manca bbox"}, '                             # bbox assente
              '{"text": "buono", "bbox": [1, 2, 3, 4]}]}')
    lines = UnlimitedOcrEngine._parse_lines(content)
    assert [line.text for line in lines] == ["buono"]


def test_parse_lines_invalid_json_returns_empty():
    assert UnlimitedOcrEngine._parse_lines("non e' json") == []


def test_parse_lines_no_lines_key():
    assert UnlimitedOcrEngine._parse_lines('{"altro": []}') == []


# ---------------------------------------------------------------- get_engine

def test_auto_falls_back_to_winocr_without_gpu_on_windows():
    config = load_config()
    config.ocr.engine = "auto"
    with patch("ocr.fallback._has_nvidia_gpu", return_value=False), \
         patch("ocr.fallback.sys") as mock_sys:
        mock_sys.platform = "win32"
        engine = get_engine(config)
    assert engine is not None
    assert engine.name.startswith("winocr")


def test_auto_uses_unlimited_ocr_when_gpu_and_server_available():
    config = load_config()
    config.ocr.engine = "auto"
    with patch("ocr.fallback._has_nvidia_gpu", return_value=True), \
         patch("ocr.fallback._unlimited_ocr_reachable", return_value=True):
        engine = get_engine(config)
    assert isinstance(engine, UnlimitedOcrEngine)


def test_auto_falls_back_to_winocr_when_gpu_but_server_unreachable():
    config = load_config()
    config.ocr.engine = "auto"
    with patch("ocr.fallback._has_nvidia_gpu", return_value=True), \
         patch("ocr.fallback._unlimited_ocr_reachable", return_value=False), \
         patch("ocr.fallback.sys") as mock_sys:
        mock_sys.platform = "win32"
        engine = get_engine(config)
    assert engine is not None
    assert engine.name.startswith("winocr")


def test_auto_returns_none_without_gpu_off_windows():
    config = load_config()
    config.ocr.engine = "auto"
    with patch("ocr.fallback._has_nvidia_gpu", return_value=False), \
         patch("ocr.fallback.sys") as mock_sys:
        mock_sys.platform = "linux"
        engine = get_engine(config)
    assert engine is None


def test_forced_unlimited_ocr_ignores_gpu_check():
    """Engine forzato esplicitamente: nessun controllo GPU/reachability,
    per chi sa gia' che il server e' su (uso avanzato)."""
    config = load_config()
    config.ocr.engine = "unlimited-ocr"
    engine = get_engine(config)
    assert isinstance(engine, UnlimitedOcrEngine)
    assert engine.base_url == config.ocr.unlimited_ocr_url


def test_unknown_engine_raises():
    config = load_config()
    config.ocr.engine = "boh"
    try:
        get_engine(config)
        assert False, "doveva sollevare ValueError"
    except ValueError:
        pass


def test_has_nvidia_gpu_does_not_crash_without_driver():
    """Su una macchina senza nvidia-smi (come questa) deve tornare False,
    non sollevare."""
    from ocr.fallback import _has_nvidia_gpu
    assert _has_nvidia_gpu() is False


def test_unlimited_ocr_unreachable_url_returns_false():
    from ocr.fallback import _unlimited_ocr_reachable
    assert _unlimited_ocr_reachable("http://localhost:1") is False
