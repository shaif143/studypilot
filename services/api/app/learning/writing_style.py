"""The student's own way of writing, shown to the models that write for them.

A report the models write reads like the models. A student who hands that in
hands in somebody else's voice, and a marker who has read their other work
can hear it. So the student may give examples of their own writing: an old
report, an essay, a few pages of anything they wrote themselves. When an
assignment is completed, the prose is written the way those read.

Only the manner is taken. The sample is about something else, so nothing in
it is a source: no fact, no result and no sentence of it may appear in the
new work, and the models are told so.
"""

from __future__ import annotations

import re

from app.ingestion.textfiles import decode_text, docx_text

SAMPLE_SUFFIXES = frozenset({".docx", ".pdf", ".txt", ".md", ".markdown", ".tex", ".rtf"})
MAX_SAMPLES = 5
MAX_SAMPLE_BYTES = 20 * 1024 * 1024
#: Fewer words than this do not show a way of writing.
MIN_WORDS = 120
#: Words kept from one sample.
MAX_WORDS = 12_000
#: A paragraph with at least this many words is prose, not a heading or a caption.
PROSE_WORDS = 25

_END_MATTER = re.compile(
    r"^\s*(references|bibliography|works cited|appendix|appendices)\b", re.IGNORECASE
)


class WritingSampleError(ValueError):
    """A file that cannot be used as a writing sample; the message is for the student."""


def read_sample(filename: str, data: bytes) -> str:
    """The words of a writing sample, or a refusal that says why."""
    suffix = "." + filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    if suffix not in SAMPLE_SUFFIXES:
        raise WritingSampleError(
            "A writing sample is a Word document, a PDF, or a text, Markdown or LaTeX file."
        )
    if not data:
        raise WritingSampleError("That file is empty.")
    if len(data) > MAX_SAMPLE_BYTES:
        raise WritingSampleError("That file is larger than 20 MB.")
    if suffix == ".docx":
        try:
            text = docx_text(data)
        except ValueError as exc:
            raise WritingSampleError("That Word document could not be read.") from exc
    elif suffix == ".pdf":
        try:
            import pymupdf

            with pymupdf.open(stream=data, filetype="pdf") as doc:
                flags = pymupdf.TEXTFLAGS_TEXT & ~pymupdf.TEXT_PRESERVE_LIGATURES
                text = "\n\n".join(_unwrap(page.get_text("text", flags=flags)) for page in doc)
        except Exception as exc:
            raise WritingSampleError("That PDF could not be read.") from exc
    else:
        decoded = decode_text(data)
        if decoded is None:
            raise WritingSampleError("That file is not text.")
        text = decoded
        if suffix == ".rtf":
            text = re.sub(r"\\[a-zA-Z]+-?\d* ?|[{}]", "", text)
    text = "\n".join(line.rstrip() for line in text.replace("\r\n", "\n").split("\n")).strip()
    words = text.split()
    if len(words) < MIN_WORDS:
        raise WritingSampleError(
            f"That file has {len(words)} words of text, which is too little to show how you "
            f"write. Use something of at least {MIN_WORDS} words that you wrote yourself. A "
            "scanned PDF has no text to read; use the original document."
        )
    if len(words) > MAX_WORDS:
        text = " ".join(text.split(" ")[: MAX_WORDS * 2])[: MAX_WORDS * 8]
    return text


def _unwrap(page_text: str) -> str:
    """A PDF page's lines joined back into its paragraphs."""
    paragraphs: list[str] = []
    current: list[str] = []
    for raw in page_text.split("\n"):
        line = raw.strip()
        if not line:
            if current:
                paragraphs.append(" ".join(current))
                current = []
            continue
        current.append(line)
        if line.endswith((".", "?", "!", ":")) and len(line) < 60:
            paragraphs.append(" ".join(current))
            current = []
    if current:
        paragraphs.append(" ".join(current))
    return "\n".join(paragraphs)


def prose_paragraphs(text: str) -> list[str]:
    """The paragraphs that show how someone writes: prose, before the reference list."""
    paragraphs: list[str] = []
    for raw in re.split(r"\n+", text):
        paragraph = " ".join(raw.split())
        if _END_MATTER.match(paragraph) and len(paragraph.split()) <= 4:
            break
        if len(paragraph.split()) >= PROSE_WORDS:
            paragraphs.append(paragraph)
    return paragraphs


def style_excerpt(samples: list[str], budget: int) -> str:
    """Passages of the samples to show a model, within ``budget`` characters.

    From each sample its opening, its middle and its close, because a person
    writes an introduction, an argument and a conclusion differently and the
    report needs all three.
    """
    usable = [prose_paragraphs(sample) or [" ".join(sample.split())] for sample in samples]
    usable = [paragraphs for paragraphs in usable if paragraphs]
    if not usable or budget < 400:
        return ""
    share = budget // len(usable)
    parts: list[str] = []
    for paragraphs in usable:
        whole = "\n\n".join(paragraphs)
        if len(whole) <= share:
            parts.append(whole)
            continue
        third = len(paragraphs) // 3 or 1
        picked: list[list[str]] = []
        for section, room in (
            (paragraphs[:third], share * 4 // 10),
            (paragraphs[third : 2 * third], share * 3 // 10),
            (paragraphs[2 * third :][::-1], share * 3 // 10),
        ):
            chosen: list[str] = []
            used = 0
            for paragraph in section:
                if used + len(paragraph) > room and chosen:
                    break
                chosen.append(paragraph[:room])
                used += len(paragraph)
            picked.append(chosen)
        # The close was read from its end backwards, to keep the last paragraphs.
        picked[2] = picked[2][::-1]
        parts.append("\n\n".join(paragraph for group in picked for paragraph in group))
    return "\n\n[...]\n\n".join(parts)[:budget]
