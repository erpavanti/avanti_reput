#!/usr/bin/env python
"""Render docs/RePut_API_Document.md to PDF for sending to RePut.

    /Users/auriga/frappe/env/bin/python docs/build_pdf.py

Markdown stays the source of truth; this is only a way to hand it over to
somebody who is not going to read a repository.
"""

import pathlib
import re
import sys

import markdown2
from weasyprint import HTML

HERE = pathlib.Path(__file__).parent
SOURCE = HERE / "RePut_API_Document.md"
TARGET = HERE / "RePut_API_Document.pdf"

CSS = """
@page {
    size: A4;
    margin: 20mm 16mm 18mm 16mm;
    @bottom-left {
        content: "Avanti \\2192 RePut Data API  \\00b7  v1.0";
        font: 8pt "Helvetica Neue", Helvetica, Arial, sans-serif;
        color: #8a8f98;
    }
    @bottom-right {
        content: counter(page) " / " counter(pages);
        font: 8pt "Helvetica Neue", Helvetica, Arial, sans-serif;
        color: #8a8f98;
    }
}

body {
    font: 9.5pt/1.5 "Helvetica Neue", Helvetica, Arial, sans-serif;
    color: #1f2328;
}

h1 {
    font-size: 21pt;
    margin: 0 0 2mm;
    letter-spacing: -0.4pt;
}
h1 + p { color: #57606a; margin-top: 0; }

h2 {
    font-size: 13pt;
    margin: 9mm 0 3mm;
    padding-bottom: 1.5mm;
    border-bottom: 0.6pt solid #d8dee4;
    break-after: avoid;
}
h3 {
    font-size: 10.5pt;
    margin: 6mm 0 2mm;
    color: #30363d;
    break-after: avoid;
}

p, ul, ol { margin: 0 0 3mm; }
li { margin-bottom: 1mm; }

hr { display: none; }

table {
    width: 100%;
    border-collapse: collapse;
    font-size: 8.5pt;
    margin: 0 0 4mm;
    break-inside: avoid;
}
th, td {
    border: 0.5pt solid #d8dee4;
    padding: 1.6mm 2.2mm;
    text-align: left;
    vertical-align: top;
}
th { background: #f2f4f7; font-weight: 600; }
tr:nth-child(even) td { background: #fbfcfd; }

code {
    font: 8.5pt "SF Mono", Menlo, Consolas, monospace;
    background: #f2f4f7;
    padding: 0.3mm 1mm;
    border-radius: 2pt;
}
pre {
    background: #f7f8fa;
    border: 0.5pt solid #e3e7ec;
    border-radius: 3pt;
    padding: 2.5mm 3mm;
    margin: 0 0 4mm;
    break-inside: avoid;
    white-space: pre-wrap;
    word-break: break-word;
}
pre code {
    background: none;
    padding: 0;
    font-size: 7.6pt;
    line-height: 1.42;
}

blockquote {
    margin: 0 0 4mm;
    padding: 2mm 3mm;
    border-left: 2pt solid #d0a215;
    background: #fdf8e7;
    color: #4a3c00;
    break-inside: avoid;
}
blockquote p { margin: 0; }

em { color: #57606a; }
"""


def build() -> pathlib.Path:
    text = SOURCE.read_text(encoding="utf-8")

    # The closing italic line reads as a footer, not body copy.
    text = re.sub(r"\n\*Questions:", "\n\n*Questions:", text)

    body = markdown2.markdown(
        text,
        extras=["tables", "fenced-code-blocks", "header-ids", "cuddled-lists"],
    )
    html = (
        "<!doctype html><html><head><meta charset='utf-8'>"
        f"<style>{CSS}</style></head><body>{body}</body></html>"
    )
    HTML(string=html, base_url=str(HERE)).write_pdf(TARGET)
    return TARGET


if __name__ == "__main__":
    out = build()
    print(f"wrote {out} ({out.stat().st_size / 1024:.0f} KB)")
