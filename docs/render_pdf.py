"""One-off tooling script: renders a markdown file to a submission-ready PDF via
markdown -> styled HTML -> headless Chrome print-to-pdf.

Not part of the prototype's run path (sim/twin/eval/app never import this), so its
one extra dependency (the `markdown` package) is deliberately not in requirements.txt.
Install it locally with `pip install markdown` before running this.

Usage: python docs/render_pdf.py <input.md> <output.pdf> "<Title>" "<Subtitle>"
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import markdown

CSS = """
@page { size: A4; margin: 20mm 18mm; }
* { box-sizing: border-box; }
body { font-family: "Liberation Sans", Arial, sans-serif; color: #1a1d24; font-size: 10.6pt; line-height: 1.55; }
.cover { text-align: center; padding-top: 30mm; page-break-after: always; }
.cover h1 { font-size: 30pt; margin-bottom: 4mm; color: #0b2545; }
.cover .subtitle { font-size: 13pt; color: #445; margin-bottom: 30mm; }
.cover .meta { font-size: 11pt; color: #667; }
h1 { font-size: 18pt; color: #0b2545; border-bottom: 2px solid #0b2545; padding-bottom: 2mm; margin-top: 10mm; page-break-after: avoid; }
h2 { font-size: 14pt; color: #0b2545; margin-top: 8mm; page-break-after: avoid; }
h3 { font-size: 11.5pt; color: #23324a; margin-top: 6mm; page-break-after: avoid; }
p, li { orphans: 3; widows: 3; }
table { border-collapse: collapse; width: 100%; margin: 4mm 0; font-size: 9.6pt; page-break-inside: avoid; }
th, td { border: 1px solid #ccd2dc; padding: 2mm 3mm; text-align: left; vertical-align: top; }
th { background: #eef1f6; }
code { background: #f0f2f6; padding: 0 1mm; border-radius: 2px; font-size: 9.2pt; }
pre { background: #10151f; color: #e6e9f0; padding: 4mm; border-radius: 3px; overflow-x: auto; font-size: 8.6pt; page-break-inside: avoid; }
pre code { background: none; color: inherit; }
blockquote { border-left: 3px solid #4fd1c5; margin: 4mm 0; padding: 1mm 5mm; color: #334; background: #f7fbfa; }
a { color: #0b6b9c; }
hr { border: none; border-top: 1px solid #ccd2dc; margin: 6mm 0; }
"""


def render(md_path: str, pdf_path: str, title: str, subtitle: str) -> None:
    text = Path(md_path).read_text()
    body_html = markdown.markdown(text, extensions=["tables", "fenced_code"])
    html = f"""<!doctype html><html><head><meta charset="utf-8"><style>{CSS}</style></head><body>
<div class="cover">
  <h1>{title}</h1>
  <div class="subtitle">{subtitle}</div>
  <div class="meta">Team Meta &middot; IIT Bombay<br>Accenture Innovation Challenge 2026, Round 2</div>
</div>
{body_html}
</body></html>"""

    html_path = Path(pdf_path).with_suffix(".render.html")
    html_path.write_text(html)

    subprocess.run(
        [
            "google-chrome", "--headless", "--disable-gpu", "--no-sandbox",
            f"--print-to-pdf={pdf_path}", "--no-pdf-header-footer",
            str(html_path.resolve()),
        ],
        check=True,
    )
    html_path.unlink()
    print(f"wrote {pdf_path}")


if __name__ == "__main__":
    render(sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4])
