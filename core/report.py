"""Report HTML (Jinja2) + export JSON dei finding."""

from __future__ import annotations

import base64
import io
import json
from pathlib import Path

from jinja2 import Template

from core.findings import Finding

_TEMPLATE = Template("""<!DOCTYPE html>
<html lang="it">
<head>
<meta charset="utf-8">
<title>Bozza-Checker — Report {{ numero }}</title>
<style>
 body { font-family: system-ui, sans-serif; margin: 2rem; color: #222; }
 h1 { font-size: 1.4rem; } h2 { font-size: 1.1rem; margin-top: 2rem; }
 .counts span { display: inline-block; padding: .2rem .7rem; border-radius: 1rem;
                margin-right: .5rem; font-weight: 600; color: #fff; }
 .c-error { background: #c62828; } .c-warning { background: #ef9a00; }
 .c-info { background: #607d8b; }
 table { border-collapse: collapse; width: 100%; margin-top: .5rem; }
 th, td { border: 1px solid #ddd; padding: .35rem .5rem; font-size: .85rem;
          vertical-align: top; text-align: left; }
 th { background: #f5f5f5; }
 tr.ERROR td:first-child { border-left: 4px solid #c62828; }
 tr.WARNING td:first-child { border-left: 4px solid #ef9a00; }
 tr.INFO td:first-child { border-left: 4px solid #607d8b; color: #777; }
 .diff { font-size: .8rem; } .diff b { color: #2e7d32; } .diff i { color: #c62828; }
 img.thumb { max-width: 160px; max-height: 120px; border: 1px solid #ccc; }
</style>
</head>
<body>
<h1>Bozza-Checker — Rivista {{ numero }}</h1>
<p class="counts">
 <span class="c-error">{{ counts.ERROR }} errori</span>
 <span class="c-warning">{{ counts.WARNING }} warning</span>
 <span class="c-info">{{ counts.INFO }} info</span>
</p>

{% for group, items in grouped %}
<h2>{{ group }}</h2>
<table>
<tr><th>Sev.</th><th>Controllo</th><th>Pag.</th><th>Dettaglio</th>
    <th>Atteso vs trovato</th><th>Score</th></tr>
{% for f in items %}
<tr class="{{ f.severity }}">
 <td>{{ f.severity }}</td>
 <td>{{ f.check }}</td>
 <td>{{ f.page if f.page else "–" }}</td>
 <td>{{ f.message }}
   {% if f.id in thumbs %}<br><img class="thumb" src="{{ thumbs[f.id] }}">{% endif %}
 </td>
 <td class="diff">
   {% if f.expected %}<b>atteso:</b> {{ f.expected[:200] }}<br>{% endif %}
   {% if f.found %}<i>trovato:</i> {{ f.found[:200] }}
   {% elif f.severity != "INFO" %}<i>mancante</i>{% endif %}
 </td>
 <td>{{ "%.0f"|format(f.score) if f.score is not none else "–" }}</td>
</tr>
{% endfor %}
</table>
{% endfor %}
</body>
</html>
""")


def _thumbnail_b64(path: Path) -> str | None:
    try:
        from PIL import Image
        img = Image.open(path).convert("RGB")
        img.thumbnail((160, 120))
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode()
    except Exception:
        return None


def render_html(findings: list[Finding], numero: str) -> str:
    counts = {"ERROR": 0, "WARNING": 0, "INFO": 0}
    for f in findings:
        counts[f.severity] += 1

    groups: dict[str, list[Finding]] = {}
    for f in findings:
        key = f"Articolo {f.article_no}" if f.article_no else "Generale (C0 / globali)"
        groups.setdefault(key, []).append(f)
    grouped = sorted(groups.items(),
                     key=lambda kv: (not kv[0].startswith("Generale"), kv[0]))

    # thumbnail per le immagini mancanti (expected = path del file)
    thumbs: dict[str, str] = {}
    for f in findings:
        if f.check in ("C3_IMMAGINE", "C1_FOTO") and f.expected:
            path = Path(f.expected)
            if path.exists():
                data = _thumbnail_b64(path)
                if data:
                    thumbs[f.id] = data

    return _TEMPLATE.render(numero=numero, counts=counts,
                            grouped=grouped, thumbs=thumbs)


def save_report(findings: list[Finding], numero: str, out_dir: str | Path) -> tuple[Path, Path]:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    html_path = out_dir / "report.html"
    json_path = out_dir / "findings.json"
    html_path.write_text(render_html(findings, numero), encoding="utf-8")
    json_path.write_text(
        json.dumps([f.model_dump() for f in findings],
                   ensure_ascii=False, indent=2),
        encoding="utf-8")
    return html_path, json_path
