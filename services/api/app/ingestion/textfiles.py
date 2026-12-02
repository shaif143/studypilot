"""Text, code, data and Word files, laid out as pages.

An assignment rarely arrives as one PDF. It is a brief, a starter script, a
data file, a README, a report template in Word. Everything else here is
built on pages (the reader, citations with a place on the page, what a model
is shown), so these become a PDF the same way a notebook does: to plain HTML
first, then through the same cleaning and layout (see ``notebook``).

- **Text and code** are shown as written, in a fixed-width block under the
  file's name. Markdown is laid out as the document it describes.
- **Tables of data** (``.csv``, ``.tsv``) are shown as text, their first rows
  only: a model needs to see the columns and some values, not ten thousand
  rows.
- **Word documents** keep their headings, paragraphs, lists and tables.
  Nothing else in the file is read: no macros, no embedded objects, no
  linked content.

Nothing is executed, and a file is taken for text by its bytes as well as
its name: a renamed binary is refused.
"""

from __future__ import annotations

import html
import io
import re
import zipfile
from pathlib import Path
from xml.etree import ElementTree

from app.ingestion.notebook import (
    Images,
    UnreadableNotebookError,
    _render,
    _wrap_code,
    clean_html,
    markdown_to_html,
)
from app.ingestion.pptx import RenderedDeck

TEXT_MEDIA_TYPE = "text/plain"
DOCX_MEDIA_TYPE = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"

MARKDOWN_SUFFIXES = frozenset({".md", ".markdown"})
DATA_SUFFIXES = frozenset({".csv", ".tsv"})
TEXT_SUFFIXES = (
    frozenset(
        {
            *(".txt", ".text", ".rst", ".log", ".json", ".yaml", ".yml", ".xml", ".toml"),
            *(".ini", ".cfg", ".tex", ".bib", ".py", ".m", ".r", ".jl", ".c", ".h", ".cpp"),
            *(".hpp", ".cc", ".cs", ".java", ".kt", ".swift", ".go", ".rs", ".rb", ".php"),
            *(".js", ".jsx", ".ts", ".tsx", ".css", ".sql", ".sh", ".bat", ".ps1", ".ino"),
            *(".v", ".vhd", ".asm", ".s", ".launch", ".urdf", ".xacro", ".srt", ".vtt"),
        }
    )
    | MARKDOWN_SUFFIXES
    | DATA_SUFFIXES
)
DOCX_SUFFIXES = frozenset({".docx"})

#: Text shown from one file. A source file is a few thousand lines at most;
#: past this it is a data dump, and its beginning is what there is to learn.
MAX_TEXT_CHARS = 400_000
#: Rows of a data file that are shown.
MAX_DATA_ROWS = 200
_WORD = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_ZIP_MAGIC = b"PK\x03\x04"


def decode_text(data: bytes) -> str | None:
    """The file as text, or None if it is not text."""
    if b"\x00" in data[:8192] and not data.startswith((b"\xff\xfe", b"\xfe\xff")):
        return None
    for encoding in ("utf-8-sig", "utf-16"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    text = data.decode("latin-1")
    sample = text[:4000]
    odd = sum(1 for char in sample if ord(char) < 32 and char not in "\t\n\r\f")
    return text if sample and odd / len(sample) < 0.02 else None


def looks_like_text(data: bytes, filename: str = "") -> bool:
    """A text or code file: by its name, and by being text."""
    if Path(filename).suffix.lower() not in TEXT_SUFFIXES:
        return False
    text = decode_text(data[:200_000])
    return text is not None and bool(text.strip())


def looks_like_docx(data: bytes, filename: str = "") -> bool:
    """A Word document is a zip with a document part, whatever it is called."""
    if not data.startswith(_ZIP_MAGIC):
        return False
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            return "word/document.xml" in archive.namelist()
    except zipfile.BadZipFile:
        return False


def _heading_level(paragraph: ElementTree.Element) -> int:
    style = paragraph.find(f"{_WORD}pPr/{_WORD}pStyle")
    name = (style.get(f"{_WORD}val", "") if style is not None else "").lower()
    if name == "title":
        return 1
    match = re.fullmatch(r"heading\s?([1-6])", name)
    return min(3, int(match.group(1))) if match else 0


def _paragraph_text(paragraph: ElementTree.Element) -> str:
    parts: list[str] = []
    for node in paragraph.iter():
        if node.tag == f"{_WORD}t":
            parts.append(node.text or "")
        elif node.tag in (f"{_WORD}tab",):
            parts.append("\t")
        elif node.tag in (f"{_WORD}br", f"{_WORD}cr"):
            parts.append("\n")
    return "".join(parts)


def docx_blocks(data: bytes) -> list[tuple[str, object]]:
    """A Word document as blocks in order: ("h1".."h3" | "p" | "li", text) and ("table", rows)."""
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            xml = archive.read("word/document.xml")
        root = ElementTree.fromstring(xml)
    except (zipfile.BadZipFile, KeyError, ElementTree.ParseError) as exc:
        raise UnreadableNotebookError("That Word document could not be read.") from exc
    body = root.find(f"{_WORD}body")
    blocks: list[tuple[str, object]] = []
    for child in body if body is not None else []:
        if child.tag == f"{_WORD}p":
            text = _paragraph_text(child).strip()
            if not text:
                continue
            level = _heading_level(child)
            listed = child.find(f"{_WORD}pPr/{_WORD}numPr") is not None
            blocks.append((f"h{level}" if level else ("li" if listed else "p"), text))
        elif child.tag == f"{_WORD}tbl":
            rows = [
                [
                    " ".join(
                        _paragraph_text(paragraph).strip() for paragraph in cell.iter(f"{_WORD}p")
                    ).strip()
                    for cell in row.iter(f"{_WORD}tc")
                ]
                for row in child.iter(f"{_WORD}tr")
            ]
            rows = [row for row in rows if any(row)]
            if rows:
                blocks.append(("table", rows))
    return blocks


def docx_text(data: bytes) -> str:
    """The words of a Word document, a paragraph a line, headings and tables included."""
    lines: list[str] = []
    for kind, value in docx_blocks(data):
        if kind == "table":
            lines.extend(" | ".join(row) for row in value)  # type: ignore[union-attr]
        else:
            lines.append(str(value))
    return "\n".join(lines)


def docx_to_html(data: bytes) -> tuple[str, str]:
    """A Word document as plain HTML, and its title."""
    parts: list[str] = []
    title = ""
    in_list = False
    for kind, value in docx_blocks(data):
        if kind != "li" and in_list:
            parts.append("</ul>")
            in_list = False
        if kind == "table":
            rows = "".join(
                "<tr>" + "".join(f"<td>{html.escape(cell)}</td>" for cell in row) + "</tr>"
                for row in value  # type: ignore[union-attr]
            )
            parts.append(f"<table>{rows}</table>")
            continue
        text = html.escape(str(value)).replace("\n", "<br>")
        if kind == "li":
            if not in_list:
                parts.append("<ul>")
                in_list = True
            parts.append(f"<li>{text}</li>")
        elif kind == "p":
            parts.append(f"<p>{text}</p>")
        else:
            title = title or str(value)
            parts.append(f"<{kind}>{text}</{kind}>")
    if in_list:
        parts.append("</ul>")
    return "\n".join(parts), title


def text_to_html(text: str, name: str) -> tuple[str, str]:
    """A text, code or data file as plain HTML, and its title."""
    suffix = Path(name).suffix.lower()
    label = Path(name).name or "file"
    notes: list[str] = []
    if suffix in DATA_SUFFIXES:
        lines = text.splitlines()
        if len(lines) > MAX_DATA_ROWS:
            notes.append(
                f"The first {MAX_DATA_ROWS} of {len(lines):,} rows. The rest are the same "
                "columns with more values."
            )
            text = "\n".join(lines[:MAX_DATA_ROWS])
    if len(text) > MAX_TEXT_CHARS:
        notes.append("Only the beginning of this file is shown; it is very long.")
        text = text[:MAX_TEXT_CHARS]
    if suffix in MARKDOWN_SUFFIXES:
        body = markdown_to_html(text)
        if not re.search(r"<h[1-3]", body):
            body = f"<h1>{html.escape(label)}</h1>\n{body}"
    else:
        body = f"<h1>{html.escape(label)}</h1>\n<pre>{html.escape(_wrap_code(text))}</pre>"
    for note in notes:
        body += f"\n<p><em>{html.escape(note)}</em></p>"
    return body, label


def render_text_to_pdf(path: Path, *, max_slides: int, name: str = "") -> RenderedDeck:
    """A text, code or data file as a PDF: its words as written, nothing run."""
    text = decode_text(Path(path).read_bytes())
    if text is None or not text.strip():
        raise UnreadableNotebookError("That file has no text in it.")
    raw, title = text_to_html(text.replace("\r\n", "\n").replace("\r", "\n"), name or path.name)
    images = Images()
    body, _ = clean_html(raw, images)
    return _render(body, images, title=title[:200], max_slides=max_slides, what="file")


def render_docx_to_pdf(path: Path, *, max_slides: int, name: str = "") -> RenderedDeck:
    """A Word document as a PDF: its headings, paragraphs, lists and tables."""
    raw, title = docx_to_html(Path(path).read_bytes())
    images = Images()
    body, _ = clean_html(raw, images)
    return _render(
        body,
        images,
        title=(title or Path(name).stem)[:200],
        max_slides=max_slides,
        what="Word document",
    )
