#!/usr/bin/env python3
"""Convert a markdown report to a .docx alongside it.

Usage:
    python scripts/md_to_docx.py <input.md> [output.docx]

If output is omitted, writes input with .docx extension. Pandoc-free.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

from docx import Document
from docx.shared import Pt


BOLD_RE = re.compile(r"\*\*(.+?)\*\*")
ITALIC_RE = re.compile(r"(?<!\*)\*(?!\*)(.+?)(?<!\*)\*(?!\*)")
INLINE_CODE_RE = re.compile(r"`([^`]+)`")


def add_runs(paragraph, text: str) -> None:
    """Add text to paragraph, parsing **bold**, *italic*, and `code`."""
    parts: list[tuple[str, dict[str, bool]]] = [(text, {})]

    def split_by(regex, flag):
        out: list[tuple[str, dict[str, bool]]] = []
        for seg, fmt in parts:
            if flag in fmt:
                out.append((seg, fmt))
                continue
            pos = 0
            for m in regex.finditer(seg):
                if m.start() > pos:
                    out.append((seg[pos : m.start()], fmt))
                new_fmt = dict(fmt)
                new_fmt[flag] = True
                out.append((m.group(1), new_fmt))
                pos = m.end()
            if pos < len(seg):
                out.append((seg[pos:], fmt))
        return out

    parts = split_by(BOLD_RE, "bold")
    parts = split_by(ITALIC_RE, "italic")
    parts = split_by(INLINE_CODE_RE, "code")

    for seg, fmt in parts:
        if not seg:
            continue
        run = paragraph.add_run(seg)
        if fmt.get("bold"):
            run.bold = True
        if fmt.get("italic"):
            run.italic = True
        if fmt.get("code"):
            run.font.name = "Consolas"
            run.font.size = Pt(10)


def parse_table_row(line: str) -> list[str]:
    cells = [c.strip() for c in line.strip().strip("|").split("|")]
    return cells


def is_table_separator(line: str) -> bool:
    s = line.strip().strip("|")
    return bool(s) and all(set(c.strip()) <= set("-:") for c in s.split("|"))


def convert(md_path: Path, docx_path: Path) -> None:
    doc = Document()
    style = doc.styles["Normal"]
    style.font.name = "Calibri"
    style.font.size = Pt(11)

    lines = md_path.read_text().splitlines()
    i = 0
    n = len(lines)

    while i < n:
        line = lines[i]
        stripped = line.strip()

        if not stripped:
            i += 1
            continue

        if stripped.startswith("# "):
            doc.add_heading(stripped[2:].strip(), level=1)
            i += 1
            continue
        if stripped.startswith("## "):
            doc.add_heading(stripped[3:].strip(), level=2)
            i += 1
            continue
        if stripped.startswith("### "):
            doc.add_heading(stripped[4:].strip(), level=3)
            i += 1
            continue

        # Italic subtitle line like *Prepared by ...*
        if (
            stripped.startswith("*")
            and stripped.endswith("*")
            and not stripped.startswith("**")
        ):
            p = doc.add_paragraph()
            run = p.add_run(stripped.strip("*").strip())
            run.italic = True
            i += 1
            continue

        # Table: header row then separator then body rows
        if "|" in stripped and i + 1 < n and is_table_separator(lines[i + 1]):
            header = parse_table_row(stripped)
            body: list[list[str]] = []
            i += 2
            while i < n and "|" in lines[i].strip():
                body.append(parse_table_row(lines[i]))
                i += 1
            tbl = doc.add_table(rows=1 + len(body), cols=len(header))
            tbl.style = "Light Grid Accent 1"
            hdr_cells = tbl.rows[0].cells
            for c, txt in zip(hdr_cells, header):
                p = c.paragraphs[0]
                run = p.add_run(txt)
                run.bold = True
            for r_idx, row in enumerate(body, start=1):
                row_cells = tbl.rows[r_idx].cells
                for c, txt in zip(row_cells, row):
                    c.text = ""
                    add_runs(c.paragraphs[0], txt)
            continue

        # Bulleted list
        if stripped.startswith("- ") or stripped.startswith("* "):
            while i < n and lines[i].strip().startswith(("- ", "* ")):
                content = lines[i].strip()[2:]
                p = doc.add_paragraph(style="List Bullet")
                add_runs(p, content)
                i += 1
            continue

        # Numbered list
        if re.match(r"^\d+\.\s", stripped):
            while i < n and re.match(r"^\d+\.\s", lines[i].strip()):
                content = re.sub(r"^\d+\.\s", "", lines[i].strip())
                p = doc.add_paragraph(style="List Number")
                add_runs(p, content)
                i += 1
            continue

        # Paragraph (possibly multi-line)
        para_lines = [stripped]
        i += 1
        while i < n and lines[i].strip() and not _is_block_start(lines[i]):
            para_lines.append(lines[i].strip())
            i += 1
        p = doc.add_paragraph()
        add_runs(p, " ".join(para_lines))

    doc.save(docx_path)


def _is_block_start(line: str) -> bool:
    s = line.strip()
    if not s:
        return True
    if s.startswith(("#", "- ", "* ")):
        return True
    if re.match(r"^\d+\.\s", s):
        return True
    if s.startswith("|"):
        return True
    return False


def main() -> int:
    if len(sys.argv) < 2:
        print(__doc__, file=sys.stderr)
        return 2
    md_path = Path(sys.argv[1]).resolve()
    if len(sys.argv) >= 3:
        docx_path = Path(sys.argv[2]).resolve()
    else:
        docx_path = md_path.with_suffix(".docx")
    if not md_path.exists():
        print(f"Input not found: {md_path}", file=sys.stderr)
        return 1
    convert(md_path, docx_path)
    print(f"Wrote {docx_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
