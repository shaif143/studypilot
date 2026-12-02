"""The files that come with an assignment, and the student's own way of writing.

An assignment is a brief and whatever came with it: starter code, a
notebook, data, a Word template, a zip of all of those. These tests hold
that every one of them can be added beside the brief, that the models
working on the assignment are given each of them by name, and that a sample
of the student's writing shapes the finished report and nothing else.
"""

from __future__ import annotations

import io
import json
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from test_council import ISSUE_ABOUT_GEMINI, Scripted, _brief, _wait, seated  # noqa: F401

from app.config import Settings
from app.council import prompts
from app.ingestion.pipeline import UnsupportedFileError, validate_upload
from app.ingestion.textfiles import (
    DOCX_MEDIA_TYPE,
    TEXT_MEDIA_TYPE,
    docx_text,
    looks_like_docx,
    looks_like_text,
)
from app.learning import writing_style

_W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"


def docx(*blocks: tuple[str, str] | list[list[str]]) -> bytes:
    """A small Word document: ("Heading1" | "" | "list", text) paragraphs and tables of rows."""
    body = []
    for block in blocks:
        if isinstance(block, list):
            rows = "".join(
                "<w:tr>"
                + "".join(f"<w:tc><w:p><w:r><w:t>{cell}</w:t></w:r></w:p></w:tc>" for cell in row)
                + "</w:tr>"
                for row in block
            )
            body.append(f"<w:tbl>{rows}</w:tbl>")
            continue
        style, text = block
        properties = ""
        if style == "list":
            properties = "<w:pPr><w:numPr><w:numId w:val='1'/></w:numPr></w:pPr>"
        elif style:
            properties = f"<w:pPr><w:pStyle w:val='{style}'/></w:pPr>"
        body.append(f"<w:p>{properties}<w:r><w:t>{text}</w:t></w:r></w:p>")
    xml = f"<w:document xmlns:w='{_W}'><w:body>{''.join(body)}</w:body></w:document>"
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("[Content_Types].xml", "<Types/>")
        archive.writestr("word/document.xml", xml)
    return buffer.getvalue()


NOTEBOOK = json.dumps(
    {
        "nbformat": 4,
        "nbformat_minor": 5,
        "metadata": {},
        "cells": [
            {"cell_type": "markdown", "metadata": {}, "source": ["# Starter notebook\n"]},
            {
                "cell_type": "code",
                "metadata": {},
                "execution_count": 1,
                "outputs": [],
                "source": ["kernel_size = 3  # change this in task two\n"],
            },
        ],
    }
).encode()

HTML = (
    b"<!doctype html><html><body><h1>Marking scheme</h1>"
    b"<p>Clarity is worth 20 marks.</p></body></html>"
)


def _upload(client: TestClient, course: dict, name: str, data: bytes, **form) -> dict:
    response = client.post(
        f"/api/courses/{course['id']}/documents",
        files={"file": (name, data, "application/octet-stream")},
        data=form,
    )
    assert response.status_code == 201, response.text
    return response.json()


def _text_of(client: TestClient, document: dict) -> str:
    pages = client.get(f"/api/documents/{document['id']}/pages").json()
    return "\n".join(
        client.get(f"/api/documents/{document['id']}/pages/{page['page_number']}").json()["text"]
        for page in pages
    )


# --- more kinds of file are read ---------------------------------------------------------
def test_text_code_and_word_files_are_recognised_by_what_they_are(tmp_path: Path):
    settings = Settings(data_dir=tmp_path)
    assert validate_upload("solver.py", b"print('padding')\n", settings) == TEXT_MEDIA_TYPE
    assert validate_upload("README.md", b"# Read me\n", settings) == TEXT_MEDIA_TYPE
    assert validate_upload("data.csv", b"a,b\n1,2\n", settings) == TEXT_MEDIA_TYPE
    assert validate_upload("report.docx", docx(("", "Hello.")), settings) == DOCX_MEDIA_TYPE
    # Word by its contents, whatever it is called; never a zip that is not one.
    assert looks_like_docx(docx(("", "Hello.")), "renamed.bin")
    plain_zip = io.BytesIO()
    with zipfile.ZipFile(plain_zip, "w") as archive:
        archive.writestr("a.txt", "x")
    assert not looks_like_docx(plain_zip.getvalue(), "fake.docx")
    # Text by its name and by being text: a binary called .py is refused.
    assert not looks_like_text(b"\x00\x01\x02\x03binary\x00", "tool.py")
    assert not looks_like_text(b"plain words", "notes.pages")
    with pytest.raises(UnsupportedFileError, match="Word"):
        validate_upload("tool.py", b"\x00\x01\x02\x03binary\x00", settings)


def test_a_script_a_data_file_and_a_word_document_become_readable_pages(
    client: TestClient, course: dict
):
    script = _upload(
        client, course, "solver.py", b"def output_width(n, k, p):\n    return n + 2 * p - k + 1\n"
    )
    assert script["status"] == "indexed" and script["document"]["media_type"] == TEXT_MEDIA_TYPE
    text = _text_of(client, script["document"])
    assert "solver.py" in text and "def output_width(n, k, p):" in text

    rows = "n,width\n" + "".join(f"{i},{i + 2}\n" for i in range(500))
    data = _upload(client, course, "widths.csv", rows.encode())
    shown = _text_of(client, data["document"])
    assert "n,width" in shown and "198,200" in shown
    # A model needs the columns and some values, not every row.
    assert "199,201" not in shown and "The first 200 of 501 rows" in shown

    word = _upload(
        client,
        course,
        "template.docx",
        docx(
            ("Title", "Report template"),
            ("Heading1", "Method"),
            ("", "Describe the kernel you chose and why."),
            ("list", "State the padding."),
            [["Section", "Marks"], ["Method", "20"]],
        ),
    )
    assert word["status"] == "indexed" and word["document"]["media_type"] == DOCX_MEDIA_TYPE
    written = _text_of(client, word["document"])
    for expected in ("Report template", "Method", "Describe the kernel", "State the padding", "20"):
        assert expected in written
    assert word["document"]["title"] == "template"


def test_a_word_document_is_read_in_order_with_its_tables():
    data = docx(("Heading1", "Results"), ("", "The width was 7."), [["k", "width"], ["3", "7"]])
    assert docx_text(data) == "Results\nThe width was 7.\nk | width\n3 | 7"


# --- files beside a brief ------------------------------------------------------------------
def _folder(client: TestClient, course: dict, name: str = "Coursework 2") -> dict:
    response = client.post(
        f"/api/courses/{course['id']}/folders", json={"name": name, "section": "assignments"}
    )
    assert response.status_code == 201, response.text
    return next(folder for folder in response.json() if folder["name"] == name)


def _zip(members: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for path, data in members.items():
            archive.writestr(path, data)
    return buffer.getvalue()


def test_an_archive_is_unpacked_into_the_assignments_folder_and_is_not_a_brief(
    client: TestClient, course: dict, sample_pdf_bytes: bytes
):
    folder = _folder(client, course)
    brief = _brief(client, course, sample_pdf_bytes)
    client.patch(f"/api/documents/{brief['id']}", json={"folder_id": folder["id"]})

    archive = _zip(
        {
            "coursework/starter.ipynb": NOTEBOOK,
            "coursework/marking.html": HTML,
            "coursework/src/solver.py": b"KERNEL = 3\n",
            "coursework/.DS_Store": b"junk",
            "coursework/model.bin": b"\x00\x01\x02",
        }
    )
    response = client.post(
        f"/api/courses/{course['id']}/documents/archive",
        files={"file": ("coursework.zip", archive, "application/zip")},
        data={"kind": "assignment_file", "folder_id": folder["id"]},
    )
    assert response.status_code == 201, response.text
    members = {m["path"]: m for m in response.json()["members"]}
    for path in ("coursework/starter.ipynb", "coursework/marking.html", "coursework/src/solver.py"):
        assert members[path]["status"] == "indexed", members[path]
        assert members[path]["result"]["document"]["folder_id"] == folder["id"]
        assert members[path]["result"]["document"]["kind"] == "assignment_file"
    assert members["coursework/model.bin"]["status"] == "skipped"

    # They are the assignment's files, not three more briefs.
    listed = client.get(f"/api/courses/{course['id']}/assignments").json()
    assert [item["document"]["id"] for item in listed] == [brief["id"]]
    # One of them can be made the brief, if that is what it is.
    marking = members["coursework/marking.html"]["result"]["document"]["id"]
    assert (
        client.patch(f"/api/documents/{marking}", json={"kind": "assignment"}).json()["kind"]
        == "assignment"
    )


def test_the_models_are_given_every_file_of_the_assignment_and_write_in_the_students_style(
    client: TestClient,
    course: dict,
    indexed_document: dict,
    sample_pdf_bytes: bytes,
    seated,  # noqa: F811
):
    folder = _folder(client, course)
    brief = _brief(client, course, sample_pdf_bytes)
    client.patch(f"/api/documents/{brief['id']}", json={"folder_id": folder["id"]})
    form = {"kind": "assignment_file", "folder_id": folder["id"]}
    notebook = _upload(client, course, "starter.ipynb", NOTEBOOK, **form)["document"]
    _upload(client, course, "marking.html", HTML, **form)
    _upload(client, course, "solver.py", b"KERNEL = 3  # the size to justify\n", **form)
    # A file in another folder, and a loose one, belong to something else.
    other = _folder(client, course, "Coursework 3")
    _upload(
        client,
        course,
        "other.py",
        b"UNRELATED = True\n",
        kind="assignment_file",
        folder_id=other["id"],
    )

    sample = " ".join(
        ["We set out to measure the thing carefully, and we found that it mattered."] * 30
    )
    added = client.post(
        "/api/writing-samples", files={"file": ("old-report.txt", sample.encode(), "text/plain")}
    )
    assert added.status_code == 201, added.text

    url = f"/api/assignments/{brief['id']}/council"
    lecture = indexed_document["document"]["id"]
    started = client.post(
        f"{url}/guide", json={"allow_cloud": True, "reference_document_ids": [lecture]}
    )
    assert started.status_code == 202, started.text
    guide = _wait(client, brief["id"], "guide")["guide"]
    assert guide["status"] == "done"
    # The assignment's own files are references too, whatever was ticked.
    assert lecture in guide["reference_document_ids"]
    assert notebook["id"] in guide["reference_document_ids"]
    assert len(guide["reference_document_ids"]) == 4

    asked = seated["anthropic"].asked[0][1]
    assert "The files that came with the assignment (3):" in asked
    for name, content in (
        ("starter.ipynb", "kernel_size = 3"),
        ("marking.html", "Clarity is worth 20 marks."),
        ("solver.py", "KERNEL = 3"),
    ):
        assert f"=== FILE: {name} ===" in asked and content in asked
    assert "UNRELATED" not in asked
    # A guide says how to do it; the manner of the writing is for the finished work.
    assert "student's own writing" not in asked

    done = client.post(f"{url}/solution", json={"allow_cloud": True})
    assert done.status_code == 202, done.text
    assert _wait(client, brief["id"], "solution")["solution"]["status"] == "done"
    solving = next(user for stage, user in seated["openai"].asked[::-1] if stage == "propose")
    assert "A sample of the student's own writing, for its manner only:" in solving
    assert "We set out to measure the thing carefully" in solving
    assert "=== FILE: solver.py ===" in solving


def test_the_task_says_how_to_use_the_files_and_the_style():
    from app.council.engine import Task

    plain = Task("solution", "c", "b", "brief", [])
    assert prompts.FILES_RULE not in plain.instructions
    assert prompts.STYLE_RULE not in plain.instructions
    files = [{"title": "a.py", "text": "x = 1"}]
    solution = Task("solution", "c", "b", "brief", [], files=files, style="I write plainly.")
    assert prompts.FILES_RULE in solution.instructions
    assert prompts.STYLE_RULE in solution.instructions
    assert "Take the manner only" in prompts.STYLE_RULE and "the brief wins" in prompts.STYLE_RULE
    guide = Task("guide", "c", "b", "brief", [], files=files, style="I write plainly.")
    assert prompts.FILES_RULE in guide.instructions
    assert prompts.STYLE_RULE not in guide.instructions


def test_a_long_file_does_not_crowd_a_short_one_out():
    files = [
        {"title": "notebook.ipynb", "text": "N" * 50_000},
        {"title": "marking.txt", "text": "Clarity is worth 20 marks."},
    ]
    block = prompts.files_block(files, 4_000)
    # In the order given; the short one whole, the long one cut and said to be.
    assert block.index("notebook.ipynb") < block.index("marking.txt")
    assert "Clarity is worth 20 marks." in block
    assert "only the beginning of this file is shown" in block
    assert len(block) < 4_400


# --- the student's own writing ---------------------------------------------------------------
def _sample(words: int = 200) -> bytes:
    return ("I measured it twice because the first reading looked wrong. " * (words // 10)).encode()


def test_a_writing_sample_is_kept_as_text_and_is_not_course_material(
    client: TestClient, course: dict
):
    assert client.get("/api/writing-samples").json() == {"samples": [], "max_samples": 5}
    word = docx(*[("", "I measured it twice because the first reading looked wrong.")] * 40)
    added = client.post(
        "/api/writing-samples", files={"file": ("my report.docx", word, "application/zip")}
    )
    assert added.status_code == 201, added.text
    (kept,) = added.json()["samples"]
    assert kept["filename"] == "my report.docx" and kept["word_count"] == 400
    assert kept["preview"].startswith("I measured it twice")

    # It is nobody's lecture: not a document of any course, so never searched or cited.
    assert client.get("/api/documents").json() == []
    exported = client.get("/api/privacy/export").json()
    assert exported["writing_samples"][0]["filename"] == "my report.docx"

    removed = client.delete(f"/api/writing-samples/{kept['id']}")
    assert removed.status_code == 200 and removed.json()["samples"] == []
    assert client.delete(f"/api/writing-samples/{kept['id']}").status_code == 404


@pytest.mark.parametrize(
    ("name", "data", "complaint"),
    [
        ("notes.txt", b"Too short to show anything.", "too little to show how you write"),
        ("photo.png", b"\x89PNG\r\n\x1a\n", "Word document, a PDF"),
        ("empty.txt", b"", "empty"),
        ("broken.docx", b"PK\x03\x04 not a document", "could not be read"),
        ("binary.txt", b"\x00\x01\x02" * 400, "not text"),
    ],
)
def test_what_cannot_show_a_way_of_writing_is_refused(client: TestClient, name, data, complaint):
    response = client.post("/api/writing-samples", files={"file": (name, data, "text/plain")})
    assert response.status_code == 400
    assert complaint in response.json()["detail"]


def test_five_samples_are_kept_and_no_more(client: TestClient):
    for index in range(5):
        response = client.post(
            "/api/writing-samples", files={"file": (f"s{index}.txt", _sample(), "text/plain")}
        )
        assert response.status_code == 201
    sixth = client.post("/api/writing-samples", files={"file": ("s6.txt", _sample(), "text/plain")})
    assert sixth.status_code == 409 and "Remove one first" in sixth.json()["detail"]


def test_the_excerpt_shows_how_they_open_argue_and_close_and_stops_at_the_references():
    paragraphs = [
        f"Paragraph {i} begins here " + "and goes on " * 20 + f"to end{i}." for i in range(12)
    ]
    text = "Introduction\n" + "\n".join(paragraphs) + "\nReferences\n" + "Smith, J. (2020). " * 30
    prose = writing_style.prose_paragraphs(text)
    assert len(prose) == 12 and not any("Smith" in paragraph for paragraph in prose)

    excerpt = writing_style.style_excerpt([text], 2_000)
    assert len(excerpt) <= 2_000
    ends = [word for word in excerpt.split() if word.startswith("end")]
    assert ends[0] == "end0." and ends[-1] == "end11."  # the opening and the close
    assert any(end in {"end4.", "end5.", "end6.", "end7."} for end in ends)  # and the middle
    assert "Smith" not in excerpt
    # Short enough to give whole; two samples share the room.
    assert writing_style.style_excerpt([paragraphs[0]], 2_000) == paragraphs[0]
    both = writing_style.style_excerpt([text, text], 2_000)
    assert both.count("Paragraph 0 begins here") == 2 and "[...]" in both


# --- a folder on this Mac, linked to an assignment ---------------------------------------------
def test_a_linked_folders_files_are_filed_as_the_assignments_own(
    client: TestClient, course: dict, tmp_path: Path, sample_pdf_bytes: bytes
):
    folder = _folder(client, course)
    root = tmp_path / "CW2"
    (root / "src").mkdir(parents=True)
    (root / "spec.pdf").write_bytes(sample_pdf_bytes)
    (root / "src" / "solver.py").write_text("KERNEL = 3\n")
    (root / "README.md").write_text("# Coursework 2\nRun solver.py first.\n")

    response = client.post(
        "/api/local-folders",
        json={
            "course_id": course["id"],
            "path": str(root),
            "wait": True,
            "kind": "assignment_file",
            "folder_id": folder["id"],
        },
    )
    assert response.status_code == 201, response.text
    link = response.json()
    assert link["kind"] == "assignment_file" and link["folder_id"] == folder["id"]
    assert link["scan"]["counts"] == {"indexed": 3}

    documents = client.get("/api/documents", params={"course_id": course["id"]}).json()
    assert {d["original_filename"] for d in documents} == {"spec.pdf", "solver.py", "README.md"}
    assert {d["kind"] for d in documents} == {"assignment_file"}
    assert {d["folder_id"] for d in documents} == {folder["id"]}
    assert client.get(f"/api/courses/{course['id']}/assignments").json() == []


# --- deleting an assignment leaves nothing behind -----------------------------------------
def _documents(client: TestClient, course: dict) -> list[dict]:
    return client.get("/api/documents", params={"course_id": course["id"]}).json()


def test_deleting_an_assignments_folder_deletes_its_files_and_its_brief(
    client: TestClient, course: dict, indexed_document: dict, sample_pdf_bytes: bytes
):
    folder = _folder(client, course)
    brief = _brief(client, course, sample_pdf_bytes)
    client.patch(f"/api/documents/{brief['id']}", json={"folder_id": folder["id"]})
    form = {"kind": "assignment_file", "folder_id": folder["id"]}
    _upload(client, course, "starter.ipynb", NOTEBOOK, **form)
    _upload(client, course, "solver.py", b"KERNEL = 3\n", **form)

    def indexed() -> int:
        return client.get("/api/dashboard").json()["indexed_chunk_count"]

    before = indexed()
    assert len(_documents(client, course)) == 4  # the lecture, the brief and two files

    response = client.delete(f"/api/folders/{folder['id']}")
    assert response.status_code == 200, response.text
    assert response.json() == []
    # Only the lecture is left: nothing of the assignment is still counted or searched.
    assert [d["id"] for d in _documents(client, course)] == [indexed_document["document"]["id"]]
    assert client.get(f"/api/courses/{course['id']}/assignments").json() == []
    # The count under the sidebar: what a question would be answered from.
    assert indexed() < before
    courses = {c["id"]: c for c in client.get("/api/courses").json()}
    assert courses[course["id"]]["document_count"] == 1


def test_the_brief_can_be_kept_when_its_folder_is_deleted(
    client: TestClient, course: dict, sample_pdf_bytes: bytes
):
    folder = _folder(client, course)
    brief = _brief(client, course, sample_pdf_bytes)
    client.patch(f"/api/documents/{brief['id']}", json={"folder_id": folder["id"]})
    _upload(
        client, course, "solver.py", b"KERNEL = 3\n", kind="assignment_file", folder_id=folder["id"]
    )

    client.delete(f"/api/folders/{folder['id']}", params={"keep_briefs": True})
    (kept,) = _documents(client, course)
    assert kept["id"] == brief["id"] and kept["folder_id"] is None
    assert [
        a["document"]["id"] for a in client.get(f"/api/courses/{course['id']}/assignments").json()
    ] == [brief["id"]]


def test_a_folder_of_lectures_still_only_groups_them(
    client: TestClient, course: dict, indexed_document: dict
):
    created = client.post(
        f"/api/courses/{course['id']}/folders", json={"name": "Week 1", "section": "course"}
    ).json()
    lecture = indexed_document["document"]["id"]
    client.patch(f"/api/documents/{lecture}", json={"folder_id": created[0]["id"]})
    client.delete(f"/api/folders/{created[0]['id']}")
    # A lecture is listed in the course with or without a folder, so it stays.
    (kept,) = _documents(client, course)
    assert kept["id"] == lecture and kept["folder_id"] is None


def test_files_left_behind_by_an_older_delete_can_be_cleared(
    client: TestClient, course: dict, indexed_document: dict, sample_pdf_bytes: bytes
):
    brief = _brief(client, course, sample_pdf_bytes)
    # As an earlier version left them: an assignment's files in no folder at all.
    _upload(client, course, "starter.ipynb", NOTEBOOK, kind="assignment_file")
    _upload(client, course, "solver.py", b"KERNEL = 3\n", kind="assignment_file")
    # One that is properly filed is not one of them.
    folder = _folder(client, course)
    _upload(
        client, course, "kept.py", b"KEEP = 1\n", kind="assignment_file", folder_id=folder["id"]
    )

    cleared = client.delete(f"/api/courses/{course['id']}/assignment-files/unfiled")
    assert cleared.status_code == 200 and cleared.json() == {"removed": 2}
    left = {d["original_filename"]: d["kind"] for d in _documents(client, course)}
    assert set(left) == {"sample-lecture-cnn.pdf", "coursework-1.pdf", "kept.py"}
    assert brief["id"] in {d["id"] for d in _documents(client, course)}
    assert client.delete(f"/api/courses/{course['id']}/assignment-files/unfiled").json() == {
        "removed": 0
    }


def test_a_folder_linked_into_a_deleted_assignment_is_no_longer_followed(
    client: TestClient, course: dict, tmp_path: Path, sample_pdf_bytes: bytes
):
    folder = _folder(client, course)
    root = tmp_path / "CW2"
    root.mkdir()
    (root / "spec.pdf").write_bytes(sample_pdf_bytes)
    link = client.post(
        "/api/local-folders",
        json={
            "course_id": course["id"],
            "path": str(root),
            "wait": True,
            "kind": "assignment_file",
            "folder_id": folder["id"],
        },
    ).json()
    assert link["scan"]["counts"] == {"indexed": 1}

    client.delete(f"/api/folders/{folder['id']}")
    assert _documents(client, course) == []
    assert client.get("/api/local-folders").json()["links"] == []
    # The student's own file is where it was.
    assert (root / "spec.pdf").exists()
