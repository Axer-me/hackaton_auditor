"""Build printable DOCX guides from the internal Markdown sources."""

from __future__ import annotations

import re
from pathlib import Path

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.shared import Inches, Pt

ROOT = Path(__file__).resolve().parents[1]
SOURCES = ("Как_работает_аудитор", "Речь_для_защиты")


def add_marked(paragraph, value: str) -> None:
    parts = re.split(r"(\*\*[^*]+\*\*)", value)
    for part in parts:
        if not part:
            continue
        run = paragraph.add_run(part[2:-2] if part.startswith("**") else part)
        run.bold = part.startswith("**")


def build(name: str) -> None:
    source = ROOT / "delivery" / f"{name}.md"
    document = Document()
    for section in document.sections:
        section.top_margin = Inches(.8)
        section.bottom_margin = Inches(.8)
        section.left_margin = Inches(.9)
        section.right_margin = Inches(.9)
    styles = document.styles
    for style_name in ("Normal", "Title", "Heading 1", "Heading 2"):
        style = styles[style_name]
        style.font.name = "Times New Roman"
        style.font.size = Pt({"Normal": 12, "Title": 18, "Heading 1": 15, "Heading 2": 13}[style_name])
        style.font.color.rgb = None
    normal = styles["Normal"].paragraph_format
    normal.space_after = Pt(6)
    normal.line_spacing = 1.1
    for line in source.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        if line.startswith("# "):
            p = document.add_paragraph(style="Title")
            add_marked(p, line[2:])
        elif line.startswith("## "):
            p = document.add_paragraph(style="Heading 1")
            p.paragraph_format.keep_with_next = True
            add_marked(p, line[3:])
        elif line.startswith("### "):
            p = document.add_paragraph(style="Heading 2")
            p.paragraph_format.keep_with_next = True
            add_marked(p, line[4:])
        elif line.startswith("- "):
            p = document.add_paragraph(style="List Bullet")
            add_marked(p, line[2:])
        elif re.match(r"^\d+\. ", line):
            p = document.add_paragraph()
            p.paragraph_format.keep_together = True
            add_marked(p, line)
        else:
            p = document.add_paragraph()
            add_marked(p, line)
    footer = document.sections[0].footer.paragraphs[0]
    footer.alignment = WD_ALIGN_PARAGRAPH.CENTER
    footer.add_run("Материал для подготовки к защите")
    target = ROOT / "delivery" / f"{name}.docx"
    document.save(target)
    print(target)


if __name__ == "__main__":
    for name in SOURCES:
        build(name)
