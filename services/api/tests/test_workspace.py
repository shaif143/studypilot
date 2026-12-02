"""A folder on this Mac, worked in where it is.

Linking a folder used to mean reading every file in it first. These tests
hold the other way of doing it: a link is a path and is made at once, and a
model is given the tools to look, read, search, unpack and write in it. They
hold the three promises too: it stays inside the folder, it does not destroy
what is there, and nothing is ever run.
"""

from __future__ import annotations

import io
import json
import os
import wave
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from test_assignment_files import NOTEBOOK, docx
from test_assistant import (  # noqa: F401
    Scripted,
    ready,
    reply,
    scripted,
    send,
    text,
    tool_use,
)

from app.assistant.folder import OUTPUT_DIR, Folder, FolderError, file_text, markdown_to_docx
from app.ingestion.textfiles import docx_text


@pytest.fixture
def coursework(tmp_path: Path, sample_pdf_bytes: bytes) -> Path:
    """A coursework folder as a student has one: a brief, code, a data set, a zip."""
    root = tmp_path / "Coursework 2"
    (root / "src").mkdir(parents=True)
    (root / "data").mkdir()
    (root / "node_modules" / "x").mkdir(parents=True)
    (root / "brief.pdf").write_bytes(sample_pdf_bytes)
    (root / "README.md").write_text("# Coursework 2\n\nRun src/solver.py first.\n")
    (root / "src" / "solver.py").write_text("KERNEL = 3  # the size to justify\n")
    (root / "starter.ipynb").write_bytes(NOTEBOOK)
    (root / "template.docx").write_bytes(docx(("Heading1", "Method"), ("", "Describe it.")))
    (root / "node_modules" / "x" / "index.js").write_text("junk")
    (root / ".DS_Store").write_text("junk")
    for index in range(40):
        with wave.open(str(root / "data" / f"clip{index:03d}.wav"), "wb") as audio:
            audio.setnchannels(1)
            audio.setsampwidth(2)
            audio.setframerate(16000)
            audio.writeframes(b"\x00\x00" * 1600)
    with zipfile.ZipFile(root / "DevelopmentSet.zip", "w") as archive:
        archive.writestr("dev/labels.csv", "file,label\nclip000.wav,yes\n")
        archive.writestr("dev/notes.txt", "The development set has forty clips.")
        archive.writestr("../escape.txt", "outside")
        archive.writestr("__MACOSX/._junk", "junk")
    return root


# --- looking ---------------------------------------------------------------------
def test_a_listing_names_what_is_there_and_summarises_a_data_set(coursework: Path):
    listing = Folder(coursework).tree()
    for name in ("brief.pdf", "README.md", "starter.ipynb", "DevelopmentSet.zip", "src/"):
        assert name in listing
    # Forty recordings are one line, and nothing was opened to say so.
    assert "40 .wav files, 127 KB in all" in listing
    assert "clip017.wav" not in listing
    # One level down, a folder is its name and a count.
    assert "data/  (40 files)" in Folder(coursework).tree("", 1)
    # Tools and hidden files are not coursework.
    assert "node_modules" not in listing and ".DS_Store" not in listing

    stats = Folder(coursework).stats()
    assert stats.files == 46 and stats.kinds[".wav"] == 40 and not stats.truncated


def test_a_zip_is_listed_and_read_without_unpacking_it(coursework: Path):
    folder = Folder(coursework)
    listing = folder.tree("DevelopmentSet.zip")
    assert "dev/labels.csv" in listing and "dev/notes.txt" in listing
    assert "__MACOSX" not in listing
    assert "forty clips" in folder.read("DevelopmentSet.zip!/dev/notes.txt")
    with pytest.raises(FolderError, match=r"There is no dev/missing\.txt"):
        folder.read("DevelopmentSet.zip!/dev/missing.txt")
    assert not (coursework / "DevelopmentSet").exists()


# --- reading ----------------------------------------------------------------------
def test_each_kind_of_file_is_read_as_text(coursework: Path):
    folder = Folder(coursework)
    assert "KERNEL = 3" in folder.read("src/solver.py")
    brief = folder.read("brief.pdf")
    assert "--- page 1 of 9 ---" in brief and "Padding" in brief
    assert folder.read("template.docx").endswith("Method\nDescribe it.")
    notebook = folder.read("starter.ipynb")
    assert "--- cell 2 (code) ---" in notebook and "kernel_size = 3" in notebook
    clip = folder.read("data/clip000.wav")
    assert "0.10 s, 16000 Hz" in clip and "cannot be listened to" in clip


def test_a_long_file_comes_in_parts(tmp_path: Path):
    (tmp_path / "long.txt").write_text("line of text\n" * 8000)
    folder = Folder(tmp_path)
    first = folder.read("long.txt")
    assert "part 1 of 3. Read part 2 for more" in first
    assert "part 3 of 3" in folder.read("long.txt", 3)
    with pytest.raises(FolderError, match="there is no part 4"):
        folder.read("long.txt", 4)


def test_what_is_not_text_is_named_and_not_loaded(coursework: Path):
    (coursework / "model.bin").write_bytes(b"\x00" * 5000)
    with pytest.raises(FolderError, match=r"model\.bin is a \.bin of 5 KB"):
        Folder(coursework).read("model.bin")
    with pytest.raises(FolderError, match="is not text"):
        file_text("renamed.py", b"\x00\x01\x02\x03")


# --- it stays inside the folder -------------------------------------------------------
@pytest.mark.parametrize("path", ["../secret.txt", "src/../../secret.txt", "a/../../b"])
def test_a_path_cannot_climb_out(coursework: Path, path: str):
    (coursework.parent / "secret.txt").write_text("not yours")
    with pytest.raises(FolderError, match=r"\.\."):
        Folder(coursework).read(path)


def test_a_link_that_leads_out_is_not_followed(coursework: Path):
    outside = coursework.parent / "secret.txt"
    outside.write_text("not yours")
    os.symlink(outside, coursework / "shortcut.txt")
    with pytest.raises(FolderError, match="outside the linked folder"):
        Folder(coursework).read("shortcut.txt")
    with pytest.raises(FolderError, match="outside the linked folder"):
        Folder(coursework).write("shortcut.txt/new.txt", "x")
    # An absolute path is read as one inside the folder, where there is no such file.
    with pytest.raises(FolderError, match="There is no file"):
        Folder(coursework).read(str(outside))


def test_a_folder_that_has_gone_says_so(tmp_path: Path):
    with pytest.raises(FolderError, match="not there any more"):
        Folder(tmp_path / "moved").tree()


# --- searching and unpacking --------------------------------------------------------------
def test_search_finds_the_line_and_the_file(coursework: Path):
    found = Folder(coursework).search("kernel")
    assert "src/solver.py:1: KERNEL = 3" in found
    assert "starter.ipynb" in found
    assert "node_modules" not in found
    only = Folder(coursework).search("kernel", "*.py")
    assert "solver.py" in only and "starter.ipynb" not in only
    assert "Nothing in the folder" in Folder(coursework).search("no such words here")


def test_unzip_puts_the_files_beside_the_archive_and_nowhere_else(coursework: Path):
    folder = Folder(coursework)
    result = folder.unzip("DevelopmentSet.zip")
    assert "Unpacked 2 files" in result and "DevelopmentSet/" in result
    assert (coursework / "DevelopmentSet" / "dev" / "labels.csv").read_text().startswith("file,")
    # The member that pointed outside the folder was not written anywhere.
    assert not (coursework.parent / "escape.txt").exists()
    assert not list(coursework.rglob("escape.txt"))
    assert "already unpacked" not in result
    again = folder.unzip("DevelopmentSet.zip")
    assert "Unpacked 2 files" in again and "DevelopmentSet (unzipped)/" in again
    assert "was already unpacked" in folder.unzip("DevelopmentSet.zip")
    with pytest.raises(FolderError, match=r"not a \.zip"):
        folder.unzip("README.md")


# --- writing ----------------------------------------------------------------------------
def test_new_files_go_to_the_output_folder_and_the_students_own_are_never_replaced(
    coursework: Path,
):
    folder = Folder(coursework)
    assert folder.write("report.md", "# Report\n") == f"Wrote {OUTPUT_DIR}/report.md (9 B)."
    assert (coursework / OUTPUT_DIR / "report.md").read_text() == "# Report\n"
    # A second version replaces the first: it is the app's own file.
    assert folder.write("report.md", "# Report v2\n").startswith("Replaced")
    # A new file can go where the student's code is.
    assert folder.write("src/train.py", "print('hi')\n").startswith("Wrote src/train.py")
    # But what the student wrote is not written over.
    with pytest.raises(FolderError, match="the student's own file, so it is not replaced"):
        folder.write("src/solver.py", "KERNEL = 99\n")
    assert (coursework / "src" / "solver.py").read_text().startswith("KERNEL = 3")
    for bad, why in (
        ("run.exe", "cannot be written here"),
        (".env", "hidden file"),
        ("node_modules/x.js", "hidden file or a tools folder"),
        ("", "Give the new file a name"),
    ):
        with pytest.raises(FolderError, match=why):
            folder.write(bad, "x")


def test_a_report_can_be_written_as_a_word_document(coursework: Path):
    markdown = (
        "# Coursework 2 report\n\n## 1. Method\n\nI chose a **3 by 3** kernel, set in "
        "`solver.py`.\n\n- padding of one\n- stride of one\n\n| k | width |\n|---|---|\n"
        "| 3 | 7 |\n\n```python\nKERNEL = 3\n```\n"
    )
    Folder(coursework).write("report.docx", markdown)
    data = (coursework / OUTPUT_DIR / "report.docx").read_bytes()
    assert zipfile.ZipFile(io.BytesIO(data)).testzip() is None
    words = docx_text(data)
    assert "Coursework 2 report" in words and "1. Method" in words
    assert "I chose a 3 by 3 kernel, set in solver.py." in words
    assert "• padding of one" in words and "k | width" in words and "KERNEL = 3" in words
    assert "**" not in words and "`" not in words
    # And it reads back through the same door as any other Word file in the folder.
    assert "1. Method" in Folder(coursework).read(f"{OUTPUT_DIR}/report.docx")
    assert markdown_to_docx("").startswith(b"PK")


def test_the_digest_gives_the_listing_and_the_documents_but_not_the_data(coursework: Path):
    Folder(coursework).write("report.md", "# An earlier answer\n")
    items = Folder(coursework).digest()
    titles = [item["title"] for item in items]
    assert titles[0] == "Folder listing"
    assert {"README.md", "src/solver.py", "brief.pdf", "template.docx", "starter.ipynb"} <= set(
        titles
    )
    assert not any(title.endswith(".wav") for title in titles)
    # What the app wrote earlier is not handed back as if it came with the assignment.
    assert not any(OUTPUT_DIR in title for title in titles[1:])


# --- linking -----------------------------------------------------------------------------
def test_linking_is_at_once_and_reads_nothing(client: TestClient, course: dict, coursework: Path):
    response = client.post(
        "/api/workspaces", json={"course_id": course["id"], "path": str(coursework)}
    )
    assert response.status_code == 201, response.text
    linked = response.json()
    assert linked["name"] == "Coursework 2" and linked["exists"] is True
    assert linked["file_count"] == 46 and linked["kinds"][".wav"] == 40
    assert linked["output_folder"] == OUTPUT_DIR and linked["threads"] == []
    # Not one of its files became a document: nothing was read, indexed or copied.
    assert client.get("/api/documents").json() == []
    assert client.get("/api/dashboard").json()["indexed_chunk_count"] == 0

    listed = client.get("/api/workspaces", params={"course_id": course["id"]}).json()
    assert listed["available"] is True and [w["id"] for w in listed["workspaces"]] == [linked["id"]]
    # Linking it again is the same link.
    again = client.post(
        "/api/workspaces", json={"course_id": course["id"], "path": str(coursework)}
    ).json()
    assert again["id"] == linked["id"]

    for bad in ("relative/path", str(coursework / "missing"), str(coursework / "README.md")):
        refused = client.post("/api/workspaces", json={"course_id": course["id"], "path": bad})
        assert refused.status_code == 400

    gone = client.delete(f"/api/workspaces/{linked['id']}").json()
    assert gone["workspaces"] == []
    assert (coursework / "README.md").exists()  # only the link went


def test_a_website_cannot_link_a_folder(hosted: TestClient, tmp_path: Path):
    registered = hosted.post(
        "/api/auth/register",
        json={"email": "student@example.com", "password": "a-good-long-passphrase"},
    )
    assert registered.status_code in {200, 201}, registered.text
    assert hosted.get("/api/workspaces").json() == {"available": False, "workspaces": []}
    course = hosted.post("/api/courses", json={"title": "Hosted"}).json()
    refused = hosted.post(
        "/api/workspaces", json={"course_id": course["id"], "path": str(tmp_path)}
    )
    assert refused.status_code == 400 and "Mac app" in refused.json()["detail"]


def test_deleting_the_assignments_folder_forgets_the_link_and_leaves_the_files(
    client: TestClient, course: dict, coursework: Path
):
    folder = client.post(
        f"/api/courses/{course['id']}/folders", json={"name": "CW2", "section": "assignments"}
    ).json()[0]
    client.post(
        "/api/workspaces",
        json={"course_id": course["id"], "path": str(coursework), "folder_id": folder["id"]},
    )
    client.delete(f"/api/folders/{folder['id']}")
    assert client.get("/api/workspaces").json()["workspaces"] == []
    assert (coursework / "brief.pdf").exists()


# --- a conversation in the folder -------------------------------------------------------------
def test_claude_works_in_the_folder_with_its_tools(
    ready: TestClient,  # noqa: F811
    scripted: Scripted,  # noqa: F811
    course: dict,
    coursework: Path,
):
    workspace = ready.post(
        "/api/workspaces", json={"course_id": course["id"], "path": str(coursework)}
    ).json()
    made = ready.post("/api/assistant/threads", json={"workspace_id": workspace["id"]})
    assert made.status_code == 201, made.text
    thread = made.json()
    assert thread["workspace_id"] == workspace["id"]

    scripted.steps = [
        reply(tool_use("folder_list", {}, id="t1"), stop_reason="tool_use"),
        reply(
            tool_use("folder_read", {"path": "src/solver.py"}, id="t2"),
            tool_use("folder_read", {"path": "../../etc/passwd"}, id="t3"),
            stop_reason="tool_use",
        ),
        reply(
            tool_use(
                "folder_write", {"path": "report.md", "content": "# Report\n\nK is 3.\n"}, id="t4"
            ),
            stop_reason="tool_use",
        ),
        reply(text("I read the starter code and wrote report.md.")),
    ]
    events = send(ready, thread["id"], text="Read the brief and write the report.")
    assert events[-1]["type"] == "done"
    ends = {event["id"]: event for event in events if event["type"] == "tool_end"}
    assert "brief.pdf" in ends["t1"]["result"] and not ends["t1"]["is_error"]
    assert "KERNEL = 3" in ends["t2"]["result"]
    # A path out of the folder is refused, and the turn carries on.
    assert ends["t3"]["is_error"] and "stay inside the linked folder" in ends["t3"]["result"]
    assert ends["t4"]["result"].startswith(f"Wrote {OUTPUT_DIR}/report.md")
    assert (coursework / OUTPUT_DIR / "report.md").read_text() == "# Report\n\nK is 3.\n"

    first = scripted.requests[0]
    offered = {tool["name"] for tool in first["tools"] if "name" in tool}
    assert {
        "folder_list",
        "folder_read",
        "folder_search",
        "folder_unzip",
        "folder_write",
    } <= offered
    assert 'a folder on the student\'s Mac: "Coursework 2"' in first["system"]
    assert "What you cannot do here: run code" in first["system"]

    # It is this folder's conversation: listed with it, not among the general chats.
    assert ready.get("/api/assistant/threads").json() == []
    (listed,) = ready.get(f"/api/workspaces/{workspace['id']}").json()["threads"]
    assert listed["id"] == thread["id"]


def test_an_ordinary_chat_has_no_folder_tools(
    ready: TestClient,  # noqa: F811
    scripted: Scripted,  # noqa: F811
):
    thread = ready.post("/api/assistant/threads", json={}).json()
    scripted.steps = [
        reply(tool_use("folder_list", {}, id="t1"), stop_reason="tool_use"),
        reply(text("There is no folder here.")),
    ]
    events = send(ready, thread["id"], text="List my folder.")
    (end,) = [event for event in events if event["type"] == "tool_end"]
    assert end["is_error"] and "No folder is linked to this conversation" in end["result"]
    assert "folder_list" not in {t.get("name") for t in scripted.requests[0]["tools"]}


def test_the_students_writing_shapes_what_is_written_in_the_folder(
    ready: TestClient,  # noqa: F811
    scripted: Scripted,  # noqa: F811
    course: dict,
    coursework: Path,
):
    sample = "I measured it twice because the first reading looked wrong. " * 30
    ready.post("/api/writing-samples", files={"file": ("old.txt", sample.encode(), "text/plain")})
    workspace = ready.post(
        "/api/workspaces", json={"course_id": course["id"], "path": str(coursework)}
    ).json()
    thread = ready.post("/api/assistant/threads", json={"workspace_id": workspace["id"]}).json()
    scripted.steps = [reply(text("Ready."))]
    send(ready, thread["id"], text="Hello")
    system = scripted.requests[0]["system"]
    assert "# How the student writes" in system and "I measured it twice" in system
    assert "Take the manner only" in system


# --- the discussion between models reads the linked folder too ---------------------------------
def test_the_models_discussion_is_given_the_linked_folder_and_the_students_request(
    client: TestClient, course: dict, coursework: Path, sample_pdf_bytes: bytes, monkeypatch
):
    from test_council import _brief, _wait, seated

    models = seated.__wrapped__(monkeypatch)
    folder = client.post(
        f"/api/courses/{course['id']}/folders", json={"name": "CW2", "section": "assignments"}
    ).json()[0]
    brief = _brief(client, course, sample_pdf_bytes)
    client.patch(f"/api/documents/{brief['id']}", json={"folder_id": folder["id"]})
    client.post(
        "/api/workspaces",
        json={"course_id": course["id"], "path": str(coursework), "folder_id": folder["id"]},
    )
    started = client.post(
        f"/api/assignments/{brief['id']}/council/guide",
        json={"allow_cloud": True, "instructions": "Keep it under 300 words and use my template."},
    )
    assert started.status_code == 202, started.text
    guide = _wait(client, brief["id"], "guide")["guide"]
    assert guide["status"] == "done"
    assert guide["instructions"] == "Keep it under 300 words and use my template."

    asked = models["anthropic"].asked[0][1]
    assert "What the student asked for, in their own words." in asked
    assert "Keep it under 300 words and use my template." in asked
    # Read from disk when the discussion started: nothing was indexed for it.
    assert "=== FILE: Coursework 2/Folder listing ===" in asked
    assert "=== FILE: Coursework 2/src/solver.py ===" in asked and "KERNEL = 3" in asked
    assert "40 .wav files" in asked or "data/  (40 files)" in asked
    assert [d["id"] for d in client.get("/api/documents").json()] == [brief["id"]]
    assert json.dumps(guide["reference_document_ids"]) == "[]"
