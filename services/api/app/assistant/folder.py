"""A folder on this Mac, worked in where it is.

Indexing a folder before anything can be asked about it means reading every
file in it first: four hundred recordings, a data set, a zip of last year's
answers. Almost none of that is ever needed. So a linked folder is not
indexed at all. It is a path, and the model working in it is given the tools
a person would use: look at what is there, open a file, search, unpack an
archive, write a new file. It opens what the task turns out to need, when it
needs it.

Three things are held to, whatever the model asks for:

**It stays inside the folder.**  Every path is resolved and must still be
under the root: no ``..``, no absolute path, no symlink that leads out.

**It does not destroy.**  New files can be written anywhere in the folder; an
existing file can be replaced only inside the output folder this app made.
Nothing is deleted and nothing is run.

**It reads, it does not execute.**  A notebook's code is text, a zip is
listed or unpacked, a script is shown. No file's content is ever handed to an
interpreter.
"""

from __future__ import annotations

import fnmatch
import html
import io
import json
import os
import re
import time
import wave
import zipfile
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from app.ingestion.archives import TOOL_DIRS
from app.ingestion.textfiles import TEXT_SUFFIXES, decode_text, docx_text

#: Where the app's own files go inside a linked folder.
OUTPUT_DIR = "StudyPilot output"
#: Characters of a file returned by one read; the rest is the next part.
PART_CHARS = 40_000
#: Bytes of a text file that are decoded at all.
MAX_TEXT_BYTES = 4 * 1024 * 1024
#: A document larger than this is not opened to be read.
MAX_DOCUMENT_BYTES = 80 * 1024 * 1024
MAX_WRITE_CHARS = 1_500_000
MAX_LIST_ENTRIES = 400
MAX_SEARCH_HITS = 60
MAX_SEARCH_FILES = 4_000
MAX_UNZIP_MEMBERS = 20_000
MAX_UNZIP_BYTES = 4 * 1024 * 1024 * 1024
#: Seconds a whole-folder count may take before it says "at least".
STATS_SECONDS = 1.5

DOCUMENT_SUFFIXES = frozenset({".pdf", ".docx", ".pptx", ".ipynb", ".html", ".htm"})
READABLE_SUFFIXES = TEXT_SUFFIXES | DOCUMENT_SUFFIXES
ARCHIVE_SUFFIXES = frozenset({".zip"})
WRITABLE_SUFFIXES = TEXT_SUFFIXES | frozenset({".ipynb", ".html", ".docx"})
_SKIP_DIRS = TOOL_DIRS | {".git", ".Trash"}
_ZIP_SEPARATOR = "!/"


class FolderError(ValueError):
    """Something asked of the folder that cannot be done; the message is for the model."""


@dataclass
class FolderStats:
    files: int = 0
    bytes: int = 0
    #: Suffix -> how many, the commonest first.
    kinds: dict[str, int] = field(default_factory=dict)
    #: True when counting stopped early: the real numbers are at least these.
    truncated: bool = False


def _size(count: int) -> str:
    if count < 1024:
        return f"{count} B"
    if count < 1024 * 1024:
        return f"{count / 1024:.0f} KB"
    if count < 1024 * 1024 * 1024:
        return f"{count / (1024 * 1024):.1f} MB"
    return f"{count / (1024 * 1024 * 1024):.2f} GB"


def _hidden(name: str) -> bool:
    return name.startswith(".") or name.startswith("~$") or name in _SKIP_DIRS


class Folder:
    """One linked folder, and everything that may be done in it."""

    def __init__(self, root: str | Path) -> None:
        self.root = Path(root)

    # --- where things are ---------------------------------------------------------
    @property
    def exists(self) -> bool:
        return self.root.is_dir()

    def _require(self) -> None:
        if not self.exists:
            raise FolderError(
                f"The linked folder is not there any more ({self.root}). It may have been "
                "moved, renamed or be on a drive that is not connected."
            )

    def resolve(self, relative: str) -> Path:
        """A path inside the folder, or a refusal. Never a path outside it."""
        self._require()
        cleaned = (relative or "").strip().replace("\\", "/").lstrip("/")
        if cleaned in {"", "."}:
            return self.root
        if any(part == ".." for part in PurePosixPath(cleaned).parts):
            raise FolderError("A path may not contain '..': stay inside the linked folder.")
        target = (self.root / cleaned).resolve()
        root = self.root.resolve()
        if target != root and root not in target.parents:
            raise FolderError("That path leads outside the linked folder.")
        return target

    def relative(self, path: Path) -> str:
        return path.resolve().relative_to(self.root.resolve()).as_posix()

    # --- counting ------------------------------------------------------------------
    def stats(self) -> FolderStats:
        """How much is in the folder, counted quickly: names and sizes, nothing opened."""
        stats = FolderStats()
        if not self.exists:
            return stats
        deadline = time.monotonic() + STATS_SECONDS
        kinds: dict[str, int] = {}
        for dirpath, dirnames, filenames in os.walk(self.root, followlinks=False):
            dirnames[:] = [name for name in dirnames if not _hidden(name)]
            for name in filenames:
                if _hidden(name):
                    continue
                stats.files += 1
                suffix = Path(name).suffix.lower() or "(none)"
                kinds[suffix] = kinds.get(suffix, 0) + 1
                try:
                    stats.bytes += (Path(dirpath) / name).stat().st_size
                except OSError:
                    continue
            if time.monotonic() > deadline:
                stats.truncated = True
                break
        stats.kinds = dict(sorted(kinds.items(), key=lambda item: -item[1])[:8])
        return stats

    # --- looking -------------------------------------------------------------------
    def tree(self, path: str = "", depth: int = 2) -> str:
        """What is in a directory, a few levels down, large groups summarised."""
        if _ZIP_SEPARATOR in path or path.lower().endswith(".zip"):
            return self._zip_listing(path)
        start = self.resolve(path)
        if not start.is_dir():
            raise FolderError(f"{path} is a file, not a folder. Read it with folder_read.")
        depth = max(1, min(int(depth), 6))
        lines: list[str] = []
        budget = [MAX_LIST_ENTRIES]

        def walk(directory: Path, level: int) -> None:
            try:
                entries = sorted(
                    (entry for entry in directory.iterdir() if not _hidden(entry.name)),
                    key=lambda entry: (entry.is_file(), entry.name.lower()),
                )
            except OSError:
                return
            indent = "  " * level
            files = [entry for entry in entries if entry.is_file()]
            for entry in entries:
                if entry.is_file():
                    continue
                if budget[0] <= 0:
                    return
                budget[0] -= 1
                if level + 1 >= depth:
                    lines.append(f"{indent}{entry.name}/  ({self._count(entry)})")
                else:
                    lines.append(f"{indent}{entry.name}/")
                    walk(entry, level + 1)
            # Four hundred recordings are one line, not four hundred.
            by_suffix: dict[str, list[Path]] = {}
            for entry in files:
                by_suffix.setdefault(entry.suffix.lower(), []).append(entry)
            for suffix, group in by_suffix.items():
                if len(group) > 12:
                    total = sum(self._stat_size(entry) for entry in group)
                    names = ", ".join(entry.name for entry in group[:3])
                    lines.append(
                        f"{indent}{len(group)} {suffix or 'unnamed-type'} files, "
                        f"{_size(total)} in all (for example {names})"
                    )
                    continue
                for entry in group:
                    if budget[0] <= 0:
                        return
                    budget[0] -= 1
                    lines.append(f"{indent}{entry.name}  ({_size(self._stat_size(entry))})")

        walk(start, 0)
        where = self.relative(start) if start != self.root.resolve() else "."
        header = f"Contents of {where}/ ({depth} level{'s' if depth != 1 else ''} deep):"
        if budget[0] <= 0:
            lines.append("… more than this was left out. List a subfolder to see inside it.")
        return header + "\n" + ("\n".join(lines) if lines else "(empty)")

    def _stat_size(self, path: Path) -> int:
        try:
            return path.stat().st_size
        except OSError:
            return 0

    def _count(self, directory: Path) -> str:
        files = 0
        for _dirpath, dirnames, filenames in os.walk(directory, followlinks=False):
            dirnames[:] = [name for name in dirnames if not _hidden(name)]
            files += sum(1 for name in filenames if not _hidden(name))
            if files > 5000:
                return "more than 5,000 files"
        return f"{files} file{'s' if files != 1 else ''}"

    # --- reading -------------------------------------------------------------------
    def read(self, path: str, part: int = 1) -> str:
        """A file's content as text, a part at a time."""
        name, data = self._bytes(path)
        text = file_text(name, data)
        parts = max(1, -(-len(text) // PART_CHARS))
        part = max(1, int(part))
        if part > parts:
            raise FolderError(
                f"{path} has {parts} part{'s' if parts != 1 else ''}; there is no part {part}."
            )
        chunk = text[(part - 1) * PART_CHARS : part * PART_CHARS]
        header = f"{path} ({_size(len(data))})"
        if parts > 1:
            header += f", part {part} of {parts}"
            if part < parts:
                header += f". Read part {part + 1} for more"
        return f"{header}\n\n{chunk}"

    def _bytes(self, path: str) -> tuple[str, bytes]:
        """A file's name and bytes: from disk, or from inside a zip without unpacking it."""
        if _ZIP_SEPARATOR in path:
            archive_path, member = path.split(_ZIP_SEPARATOR, 1)
            archive = self.resolve(archive_path)
            try:
                with zipfile.ZipFile(archive) as bundle:
                    info = bundle.getinfo(member)
                    if info.file_size > MAX_DOCUMENT_BYTES:
                        raise FolderError(
                            f"{member} is {_size(info.file_size)}: too large to read."
                        )
                    return PurePosixPath(member).name, bundle.read(info)
            except KeyError as exc:
                raise FolderError(
                    f"There is no {member} inside {archive_path}. List the archive to see "
                    "what it holds."
                ) from exc
            except (zipfile.BadZipFile, OSError) as exc:
                raise FolderError(f"{archive_path} could not be opened as a zip.") from exc
        target = self.resolve(path)
        if target.is_dir():
            raise FolderError(f"{path} is a folder. List it with folder_list.")
        if not target.is_file():
            raise FolderError(f"There is no file at {path}. List the folder to see what is there.")
        size = target.stat().st_size
        suffix = target.suffix.lower()
        if suffix == ".wav":
            return target.name, _wav_header(target)
        limit = MAX_DOCUMENT_BYTES if suffix in DOCUMENT_SUFFIXES else MAX_TEXT_BYTES
        if suffix not in READABLE_SUFFIXES and suffix not in ARCHIVE_SUFFIXES:
            # Not a kind that is read as text: say what it is without loading it.
            raise FolderError(
                f"{path} is a {suffix or 'file with no extension'} of {_size(size)}. It is "
                "not text and cannot be read here."
            )
        if suffix in ARCHIVE_SUFFIXES:
            return target.name, b""
        with target.open("rb") as handle:
            data = handle.read(limit + 1)
        if len(data) > limit and suffix in DOCUMENT_SUFFIXES:
            raise FolderError(f"{path} is {_size(size)}: too large to open.")
        return target.name, data[:limit]

    def _zip_listing(self, path: str) -> str:
        archive_path, _, inner = path.partition(_ZIP_SEPARATOR)
        archive = self.resolve(archive_path)
        try:
            with zipfile.ZipFile(archive) as bundle:
                infos = [
                    info
                    for info in bundle.infolist()
                    if not info.is_dir()
                    and info.filename.startswith(inner)
                    and not any(_hidden(part) for part in PurePosixPath(info.filename).parts)
                ]
        except (zipfile.BadZipFile, OSError) as exc:
            raise FolderError(f"{archive_path} could not be opened as a zip.") from exc
        total = sum(info.file_size for info in infos)
        by_suffix: dict[str, int] = {}
        for info in infos:
            suffix = PurePosixPath(info.filename).suffix.lower() or "(none)"
            by_suffix[suffix] = by_suffix.get(suffix, 0) + 1
        kinds = ", ".join(f"{count} {suffix}" for suffix, count in sorted(by_suffix.items()))
        lines = [
            f"{archive_path} holds {len(infos)} file{'s' if len(infos) != 1 else ''}, "
            f"{_size(total)} unpacked ({kinds or 'nothing readable'}).",
            f"Read one without unpacking as {archive_path}{_ZIP_SEPARATOR}<path inside>, or "
            "unpack the whole archive with folder_unzip.",
        ]
        for info in infos[:120]:
            lines.append(f"  {info.filename}  ({_size(info.file_size)})")
        if len(infos) > 120:
            lines.append(f"  … and {len(infos) - 120} more.")
        return "\n".join(lines)

    # --- searching -----------------------------------------------------------------
    def search(self, query: str, glob: str = "") -> str:
        """Lines of the folder's text files that contain ``query``."""
        self._require()
        needle = query.strip().lower()
        if len(needle) < 2:
            raise FolderError("Search for at least two characters.")
        hits: list[str] = []
        looked = 0
        for dirpath, dirnames, filenames in os.walk(self.root, followlinks=False):
            dirnames[:] = sorted(name for name in dirnames if not _hidden(name))
            for name in sorted(filenames):
                if _hidden(name):
                    continue
                path = Path(dirpath) / name
                relative = path.relative_to(self.root).as_posix()
                if glob and not (fnmatch.fnmatch(relative, glob) or fnmatch.fnmatch(name, glob)):
                    continue
                suffix = path.suffix.lower()
                if suffix not in READABLE_SUFFIXES:
                    continue
                looked += 1
                if looked > MAX_SEARCH_FILES:
                    break
                try:
                    if path.stat().st_size > (
                        12 * 1024 * 1024 if suffix in DOCUMENT_SUFFIXES else MAX_TEXT_BYTES
                    ):
                        continue
                    text = file_text(name, path.read_bytes())
                except (OSError, FolderError):
                    continue
                for number, line in enumerate(text.splitlines(), start=1):
                    if needle in line.lower():
                        hits.append(f"{relative}:{number}: {line.strip()[:240]}")
                        if len(hits) >= MAX_SEARCH_HITS:
                            break
                if len(hits) >= MAX_SEARCH_HITS:
                    break
            if len(hits) >= MAX_SEARCH_HITS or looked > MAX_SEARCH_FILES:
                break
        if not hits:
            return (
                f"Nothing in the folder's readable files contains “{query}” "
                f"({looked} files looked at)."
            )
        more = " (the first matches only)" if len(hits) >= MAX_SEARCH_HITS else ""
        return (
            f"{len(hits)} line{'s' if len(hits) != 1 else ''} contain “{query}”{more}:\n"
            + "\n".join(hits)
        )

    # --- unpacking -----------------------------------------------------------------
    def unzip(self, path: str) -> str:
        """Unpack a zip beside itself, into a folder of its own name."""
        archive = self.resolve(path)
        if not archive.is_file() or archive.suffix.lower() != ".zip":
            raise FolderError(f"{path} is not a .zip file.")
        target = archive.with_suffix("")
        if target.exists():
            target = archive.with_name(f"{archive.stem} (unzipped)")
        if target.exists():
            return (
                f"{path} was already unpacked, into {self.relative(target)}/. "
                "List that folder to see its files."
            )
        try:
            with zipfile.ZipFile(archive) as bundle:
                infos = [info for info in bundle.infolist() if not info.is_dir()]
                if len(infos) > MAX_UNZIP_MEMBERS:
                    raise FolderError(
                        f"{path} holds {len(infos):,} files, more than can be unpacked here."
                    )
                if sum(info.file_size for info in infos) > MAX_UNZIP_BYTES:
                    raise FolderError(f"{path} is larger than 4 GB unpacked.")
                written = 0
                root = target.resolve()
                for info in infos:
                    parts = PurePosixPath(info.filename.replace("\\", "/")).parts
                    if not parts or any(part in ("..", "") for part in parts) or parts[0] == "/":
                        continue
                    if "__MACOSX" in parts or parts[-1].startswith("."):
                        continue
                    # A link inside an archive is how one writes outside its folder.
                    if (info.external_attr >> 16) & 0o170000 == 0o120000:
                        continue
                    destination = (target / Path(*parts)).resolve()
                    if root not in destination.parents:
                        continue
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    with bundle.open(info) as source, destination.open("wb") as out:
                        while True:
                            block = source.read(1024 * 1024)
                            if not block:
                                break
                            out.write(block)
                    written += 1
        except (zipfile.BadZipFile, OSError) as exc:
            raise FolderError(f"{path} could not be unpacked: {exc}") from exc
        return (
            f"Unpacked {written} file{'s' if written != 1 else ''} from {path} into "
            f"{self.relative(target)}/.\n\n" + self.tree(self.relative(target), 2)
        )

    # --- writing -------------------------------------------------------------------
    def write(self, path: str, content: str) -> str:
        """Write a new file. A bare name goes to the output folder."""
        cleaned = (path or "").strip().replace("\\", "/").lstrip("/")
        if not cleaned or cleaned.endswith("/"):
            raise FolderError("Give the new file a name.")
        if len(content) > MAX_WRITE_CHARS:
            raise FolderError("That is too long to write as one file. Split it.")
        pure = PurePosixPath(cleaned)
        if any(_hidden(part) for part in pure.parts):
            raise FolderError("A hidden file or a tools folder cannot be written to.")
        suffix = pure.suffix.lower()
        if suffix not in WRITABLE_SUFFIXES:
            raise FolderError(
                f"A {suffix or 'file with no extension'} cannot be written here. Write text, "
                "Markdown, code, .csv, .ipynb, .html or .docx."
            )
        if len(pure.parts) == 1:
            cleaned = f"{OUTPUT_DIR}/{cleaned}"
        target = self.resolve(cleaned)
        output = (self.root / OUTPUT_DIR).resolve()
        inside_output = output == target.parent or output in target.parents
        if target.exists() and not inside_output:
            raise FolderError(
                f"{cleaned} already exists and is the student's own file, so it is not "
                f"replaced. Write the new version under {OUTPUT_DIR}/ instead."
            )
        replaced = target.exists()
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            if suffix == ".docx":
                target.write_bytes(markdown_to_docx(content))
            else:
                target.write_text(content, encoding="utf-8")
        except OSError as exc:
            raise FolderError(f"{cleaned} could not be written: {exc}") from exc
        verb = "Replaced" if replaced else "Wrote"
        return f"{verb} {self.relative(target)} ({_size(target.stat().st_size)})."

    # --- a short account of the folder, for a model that cannot ask ---------------------
    def digest(self, max_files: int = 24, max_chars: int = 30_000) -> list[dict[str, str]]:
        """The listing and the text of the documents a person would open first.

        For the discussion between models, which has no tools: they are given
        the folder's shape and its readable documents, smallest first, so that
        the brief, the marking scheme and the starter code are all there
        before a long notebook takes the room.
        """
        if not self.exists:
            return []
        out = [{"title": "Folder listing", "text": self.tree("", 3)}]
        candidates: list[tuple[int, Path]] = []
        for dirpath, dirnames, filenames in os.walk(self.root, followlinks=False):
            dirnames[:] = sorted(name for name in dirnames if not _hidden(name))
            if OUTPUT_DIR in dirnames:
                dirnames.remove(OUTPUT_DIR)
            for name in filenames:
                path = Path(dirpath) / name
                suffix = path.suffix.lower()
                if _hidden(name) or suffix not in READABLE_SUFFIXES or suffix in {".csv", ".tsv"}:
                    continue
                size = self._stat_size(path)
                if 0 < size <= 12 * 1024 * 1024:
                    candidates.append((size, path))
            if len(candidates) > 2000:
                break
        for _, path in sorted(candidates)[:max_files]:
            try:
                text = file_text(path.name, path.read_bytes()).strip()
            except (OSError, FolderError):
                continue
            if text:
                out.append({"title": self.relative(path), "text": text[:max_chars]})
        return out


# --- turning a file into text --------------------------------------------------------------
def _wav_header(path: Path) -> bytes:
    try:
        with wave.open(str(path), "rb") as audio:
            seconds = audio.getnframes() / float(audio.getframerate() or 1)
            note = (
                f"A WAV recording: {seconds:.2f} s, {audio.getframerate()} Hz, "
                f"{audio.getnchannels()} channel{'s' if audio.getnchannels() != 1 else ''}, "
                f"{audio.getsampwidth() * 8}-bit. Sound cannot be listened to here."
            )
    except (wave.Error, OSError, EOFError):
        note = "A WAV recording that could not be opened. Sound cannot be listened to here."
    return note.encode("utf-8")


def _html_text(source: str) -> str:
    source = re.sub(r"(?is)<(script|style|noscript|svg)\b.*?</\1>", " ", source)
    source = re.sub(r"(?i)<br\s*/?>|</(p|div|li|tr|h[1-6]|pre|section|article)>", "\n", source)
    text = html.unescape(re.sub(r"<[^>]+>", " ", source))
    lines = [" ".join(line.split()) for line in text.splitlines()]
    return "\n".join(line for line in lines if line)


def _notebook_text(data: bytes) -> str:
    try:
        notebook = json.loads(data.decode("utf-8-sig"))
    except (ValueError, UnicodeDecodeError) as exc:
        raise FolderError("That notebook could not be read.") from exc
    out: list[str] = []
    for index, cell in enumerate(notebook.get("cells") or [], start=1):
        if not isinstance(cell, dict):
            continue
        source = cell.get("source")
        body = "".join(source) if isinstance(source, list) else str(source or "")
        kind = cell.get("cell_type", "code")
        out.append(f"--- cell {index} ({kind}) ---\n{body.rstrip()}")
        if kind != "code":
            continue
        shown: list[str] = []
        for output in cell.get("outputs") or []:
            if not isinstance(output, dict):
                continue
            text = output.get("text")
            if text is None:
                text = (output.get("data") or {}).get("text/plain")
            if text is None and output.get("ename"):
                text = f"{output.get('ename')}: {output.get('evalue', '')}"
            if text is None:
                if any(key.startswith("image/") for key in (output.get("data") or {})):
                    text = "[a figure]"
                else:
                    continue
            shown.append("".join(text) if isinstance(text, list) else str(text))
        if shown:
            out.append("output:\n" + "\n".join(shown)[:3000].rstrip())
    return "\n\n".join(out)


def _pdf_text(data: bytes) -> str:
    try:
        import pymupdf

        with pymupdf.open(stream=data, filetype="pdf") as doc:
            flags = pymupdf.TEXTFLAGS_TEXT & ~pymupdf.TEXT_PRESERVE_LIGATURES
            pages = [
                f"--- page {index} of {doc.page_count} ---\n"
                f"{page.get_text('text', flags=flags).strip()}"
                for index, page in enumerate(doc, start=1)
            ]
    except Exception as exc:
        raise FolderError("That PDF could not be opened.") from exc
    text = "\n\n".join(pages)
    if len("".join(text.split())) < 40 * max(1, len(pages)) // 4:
        text += (
            "\n\n[This PDF has little or no text in it: it is probably a scan, and its "
            "pages cannot be read here.]"
        )
    return text


def _pptx_text(data: bytes) -> str:
    try:
        from pptx import Presentation

        deck = Presentation(io.BytesIO(data))
        slides = []
        for index, slide in enumerate(deck.slides, start=1):
            lines = [
                paragraph.text.strip()
                for shape in slide.shapes
                if shape.has_text_frame
                for paragraph in shape.text_frame.paragraphs
                if paragraph.text.strip()
            ]
            slides.append(f"--- slide {index} ---\n" + "\n".join(lines))
    except Exception as exc:
        raise FolderError("That PowerPoint file could not be opened.") from exc
    return "\n\n".join(slides)


def file_text(name: str, data: bytes) -> str:
    """What a file says, as text, decided by its name. Nothing in it is run."""
    suffix = Path(name).suffix.lower()
    if suffix == ".wav":
        return data.decode("utf-8", errors="replace")
    if suffix == ".zip":
        return (
            "A zip archive. List it with folder_list to see inside, or unpack it with folder_unzip."
        )
    if suffix == ".pdf":
        return _pdf_text(data)
    if suffix == ".docx":
        try:
            return docx_text(data)
        except ValueError as exc:
            raise FolderError("That Word document could not be opened.") from exc
    if suffix == ".pptx":
        return _pptx_text(data)
    if suffix == ".ipynb":
        return _notebook_text(data)
    text = decode_text(data)
    if text is None:
        raise FolderError(f"{name} is not text and cannot be read here.")
    return _html_text(text) if suffix in {".html", ".htm"} else text


# --- writing a Word document ---------------------------------------------------------------
_W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"


def _runs(text: str) -> str:
    """Inline **bold**, *italic* and `code` as Word runs."""
    mono = '<w:rPr><w:rFonts w:ascii="Courier New" w:hAnsi="Courier New"/></w:rPr>'
    out: list[str] = []
    for piece in re.split(r"(\*\*[^*]+\*\*|`[^`]+`|\*[^*\s][^*]*\*)", text):
        if not piece:
            continue
        words, properties = piece, ""
        if piece.startswith("**") and piece.endswith("**") and len(piece) > 4:
            words, properties = piece[2:-2], "<w:rPr><w:b/></w:rPr>"
        elif piece.startswith("`") and piece.endswith("`") and len(piece) > 2:
            words, properties = piece[1:-1], mono
        elif piece.startswith("*") and piece.endswith("*") and len(piece) > 2:
            words, properties = piece[1:-1], "<w:rPr><w:i/></w:rPr>"
        escaped = html.escape(words, quote=False)
        out.append(f'<w:r>{properties}<w:t xml:space="preserve">{escaped}</w:t></w:r>')
    return "".join(out)


def _paragraph(text: str, style: str = "", *, mono: bool = False) -> str:
    properties = f'<w:pPr><w:pStyle w:val="{style}"/></w:pPr>' if style else ""
    if mono:
        body = (
            '<w:r><w:rPr><w:rFonts w:ascii="Courier New" w:hAnsi="Courier New"/>'
            '<w:sz w:val="18"/></w:rPr>'
            f'<w:t xml:space="preserve">{html.escape(text, quote=False)}</w:t></w:r>'
        )
    else:
        body = _runs(text)
    return f"<w:p>{properties}{body}</w:p>"


def markdown_to_docx(markdown: str) -> bytes:
    """A report written in Markdown, as a Word document a student can open and edit.

    Headings, paragraphs, lists, tables and code blocks; bold, italic and
    inline code. Mathematics stays as the LaTeX it was written in.
    """
    body: list[str] = []
    lines = markdown.replace("\r\n", "\n").split("\n")
    index = 0
    paragraph: list[str] = []

    def flush() -> None:
        if paragraph:
            body.append(_paragraph(" ".join(paragraph)))
            paragraph.clear()

    while index < len(lines):
        line = lines[index]
        stripped = line.strip()
        if stripped.startswith("```"):
            flush()
            index += 1
            while index < len(lines) and not lines[index].strip().startswith("```"):
                body.append(_paragraph(lines[index], mono=True))
                index += 1
            index += 1
            continue
        heading = re.match(r"^(#{1,4})\s+(.*)$", stripped)
        if heading:
            flush()
            level = len(heading.group(1))
            body.append(
                _paragraph(heading.group(2), "Title" if level == 1 else f"Heading{level - 1}")
            )
        elif re.match(r"^\|.*\|$", stripped):
            flush()
            rows: list[list[str]] = []
            while index < len(lines) and re.match(r"^\|.*\|$", lines[index].strip()):
                cells = [cell.strip() for cell in lines[index].strip().strip("|").split("|")]
                if not all(re.fullmatch(r":?-{2,}:?", cell) for cell in cells):
                    rows.append(cells)
                index += 1
            table = "".join(
                "<w:tr>"
                + "".join(f"<w:tc><w:tcPr/>{_paragraph(cell)}</w:tc>" for cell in row)
                + "</w:tr>"
                for row in rows
            )
            borders = "".join(
                f'<w:{side} w:val="single" w:sz="4" w:space="0" w:color="999999"/>'
                for side in ("top", "left", "bottom", "right", "insideH", "insideV")
            )
            body.append(
                f"<w:tbl><w:tblPr><w:tblBorders>{borders}</w:tblBorders></w:tblPr>{table}</w:tbl>"
            )
            body.append("<w:p/>")
            continue
        elif re.match(r"^([-*•]|\d+[.)])\s+", stripped):
            flush()
            marker = re.match(r"^([-*•]|\d+[.)])\s+", stripped)
            assert marker is not None
            numbered = marker.group(1)[0].isdigit()
            lead = f"{marker.group(1)} " if numbered else "• "
            body.append(_paragraph(lead + stripped[marker.end() :], "ListParagraph"))
        elif not stripped:
            flush()
        else:
            paragraph.append(stripped)
        index += 1
    flush()

    document = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<w:document xmlns:w="{_W_NS}"><w:body>{"".join(body)}'
        '<w:sectPr><w:pgSz w:w="11906" w:h="16838"/>'
        '<w:pgMar w:top="1440" w:right="1440" w:bottom="1440" w:left="1440"/></w:sectPr>'
        "</w:body></w:document>"
    )

    def style(
        style_id: str, name: str, size: int, *, bold: bool = True, based: str = "Normal"
    ) -> str:
        return (
            f'<w:style w:type="paragraph" w:styleId="{style_id}"><w:name w:val="{name}"/>'
            f'<w:basedOn w:val="{based}"/><w:pPr><w:spacing w:before="240" w:after="120"/></w:pPr>'
            f'<w:rPr>{"<w:b/>" if bold else ""}<w:sz w:val="{size}"/></w:rPr></w:style>'
        )

    styles = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<w:styles xmlns:w="{_W_NS}">'
        '<w:style w:type="paragraph" w:default="1" w:styleId="Normal"><w:name w:val="Normal"/>'
        '<w:pPr><w:spacing w:after="160" w:line="276" w:lineRule="auto"/></w:pPr>'
        '<w:rPr><w:rFonts w:ascii="Calibri" w:hAnsi="Calibri"/><w:sz w:val="22"/></w:rPr></w:style>'
        + style("Title", "Title", 40)
        + style("Heading1", "heading 1", 32)
        + style("Heading2", "heading 2", 26)
        + style("Heading3", "heading 3", 24)
        + '<w:style w:type="paragraph" w:styleId="ListParagraph"><w:name w:val="List Paragraph"/>'
        '<w:basedOn w:val="Normal"/><w:pPr><w:ind w:left="720" w:hanging="360"/></w:pPr></w:style>'
        "</w:styles>"
    )
    word = "application/vnd.openxmlformats-officedocument.wordprocessingml"
    content_types = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" '
        'ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        f'<Override PartName="/word/document.xml" ContentType="{word}.document.main+xml"/>'
        f'<Override PartName="/word/styles.xml" ContentType="{word}.styles+xml"/>'
        "</Types>"
    )
    package = "http://schemas.openxmlformats.org/package/2006/relationships"
    office = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<Relationships xmlns="{package}">'
        f'<Relationship Id="rId1" Type="{office}/officeDocument" Target="word/document.xml"/>'
        "</Relationships>"
    )
    document_rels = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        f'<Relationships xmlns="{package}">'
        f'<Relationship Id="rId1" Type="{office}/styles" Target="styles.xml"/>'
        "</Relationships>"
    )
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("[Content_Types].xml", content_types)
        archive.writestr("_rels/.rels", rels)
        archive.writestr("word/document.xml", document)
        archive.writestr("word/styles.xml", styles)
        archive.writestr("word/_rels/document.xml.rels", document_rels)
    return buffer.getvalue()
