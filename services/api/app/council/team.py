"""Several models doing one assignment in a linked folder, from the first look to a run.

The discussion between models (``engine``) settles a text: each drafts alone,
they find each other's mistakes, a model that took neither side rules, and
they vote. This puts that discussion to work on a real folder:

1. **Explore.**  One model goes through the folder and writes a dossier
   (``folder_agent``). The files it names are read in full for everyone.
2. **Requests.**  The others say what else they need to read, and all of them
   say what only the student can answer. If there are questions, the run
   stops and waits for the answers: nothing is assumed that could be asked.
3. **Plan.**  A full discussion, ending in one agreed plan.
4. **Work.**  A full discussion, ending in the agreed files. They are written
   into the folder's output folder.
5. **Check.**  The model that wrote the agreed version says how to run it. The
   run stops again and waits for the student's permission.
6. **Run.**  The code is run in a sandbox (``runner``). If it fails, what it
   printed goes back to its author to be corrected and it is run again, a
   bounded number of times. If it works, the results it printed are put into
   the report in place of the gaps left for them, and the others confirm the
   report says only what the run showed.

A run is a row. Each stage is saved as it finishes, so stopping to wait for
the student is just returning, and carrying on is starting again from the
stage the row says.
"""

from __future__ import annotations

import logging
import re
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from app.assistant.folder import OUTPUT_DIR, Folder, FolderError
from app.council import folder_agent, prompts, runner
from app.council.engine import (
    Discussion,
    DiscussionStoppedError,
    Member,
    NoAnswerError,
    Outcome,
    Task,
    parse_blocks,
)
from app.council.service import describe_seats, members_from, writing_style
from app.runtime import RuntimeContext
from app.storage.models import TeamRun
from app.storage.repositories import (
    CourseRepository,
    TeamRunRepository,
    UserRepository,
    WorkspaceRepository,
)

log = logging.getLogger(__name__)

#: Times the code is run before the last error is left for the student.
MAX_RUN_ATTEMPTS = 3
#: Characters of the saved files shown to the model correcting them.
MAX_FILES_CHARS = 70_000
ACTIVE = frozenset({"queued", "running"})
WAITING = frozenset({"waiting_answers", "waiting_approval"})

_FILE = re.compile(r"^===\s*FILE:\s*(.+?)\s*===\s*$", re.MULTILINE)
_FENCE = re.compile(r"\A```[\w+-]*\n(.*)\n```\s*\Z", re.DOTALL)
_GAP = re.compile(r"\[RESULT:[^\]]*\]")


# --- the files a reply holds --------------------------------------------------------------
def split_files(text: str) -> tuple[str, list[tuple[str, str]]]:
    """A reply as its account in prose and its files, in order."""
    marks = list(_FILE.finditer(text))
    if not marks:
        return text.strip(), []
    files: list[tuple[str, str]] = []
    for index, mark in enumerate(marks):
        end = marks[index + 1].start() if index + 1 < len(marks) else len(text)
        body = text[mark.end() : end].strip("\n")
        fenced = _FENCE.match(body.strip())
        if fenced:
            body = fenced.group(1)
        name = mark.group(1).strip().strip("`\"'")
        if name:
            files.append((name, body.rstrip() + "\n"))
    return text[: marks[0].start()].strip(), files


def _output_path(name: str) -> str:
    """Where a file a model named is written: always inside the output folder."""
    cleaned = name.strip().replace("\\", "/")
    while cleaned.startswith("./"):
        cleaned = cleaned[2:]
    if ".." in cleaned.split("/"):
        # A name that climbs out of the output folder is one of the student's own files.
        raise FolderError("it is outside the output folder, and your own files are not replaced.")
    while cleaned.startswith(f"{OUTPUT_DIR}/"):
        cleaned = cleaned[len(OUTPUT_DIR) + 1 :]
    return f"{OUTPUT_DIR}/{cleaned.lstrip('/')}"


def write_files(
    folder: Folder, files: list[tuple[str, str]]
) -> tuple[list[dict[str, Any]], list[str]]:
    """Save agreed files into the output folder. Returns what was written and what was not."""
    written: list[dict[str, Any]] = []
    problems: list[str] = []
    for name, content in files:
        try:
            path = _output_path(name)
            folder.write(path, content)
            written.append({"path": path, "bytes": len(content.encode("utf-8"))})
            if Path(path).name.lower() == "report.md":
                word = str(Path(path).with_suffix(".docx"))
                folder.write(word, content)
                written.append({"path": word, "bytes": (folder.root / word).stat().st_size})
        except (FolderError, OSError) as exc:
            problems.append(f"{name} was not saved: {exc}")
    return written, problems


def saved_files(folder: Folder, files: list[dict[str, Any]], budget: int) -> str:
    """The text files that were written, as they are on disk now, for a model to read."""
    parts: list[str] = []
    used = 0
    for item in files:
        path = str(item.get("path", ""))
        if Path(path).suffix.lower() == ".docx":
            continue
        try:
            text = (folder.root / path).read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        room = budget - used
        if room < 500:
            parts.append(f"=== FILE: {Path(path).name} ===\n[left out for length]")
            continue
        shown = text[:room]
        used += len(shown)
        parts.append(f"=== FILE: {path[len(OUTPUT_DIR) + 1 :]} ===\n{shown}")
    return "\n\n".join(parts)


# --- one run ----------------------------------------------------------------------------
@dataclass
class _Run:
    """What a stage needs: the row, the folder, the models, and a way to ask them."""

    context: RuntimeContext
    session: Session
    run: TeamRun
    folder: Folder
    members: list[Member]
    course_title: str
    stop: threading.Event
    style: str = ""

    def __post_init__(self) -> None:
        self.helper = Discussion(
            Task("guide", self.course_title, self.folder.root.name, "", []),
            self.members,
            should_stop=self.stop.is_set,
        )

    # -- saving -----------------------------------------------------------------------
    def say(self, detail: str) -> None:
        if self.stop.is_set():
            raise DiscussionStoppedError
        self.run.phase_detail = detail
        self.session.commit()

    def warn(self, text: str) -> None:
        if text in self.run.warnings:
            return
        self.run.warnings = [*self.run.warnings, text]
        self.session.commit()

    # -- who ---------------------------------------------------------------------------
    @property
    def scout(self) -> Member:
        """The first hosted model at the table: a small local one cannot hold a folder."""
        return next((member for member in self.members if not member.local), self.members[0])

    def member(self, name: str) -> Member:
        return next((m for m in self.members if m.name == name), self.scout)

    @property
    def lead(self) -> Member:
        """Whoever wrote the agreed version of the work."""
        return self.member(str((self.run.work.get("consensus") or {}).get("lead", "")))

    # -- what every model is given ---------------------------------------------------------
    def shared_files(self) -> list[dict[str, str]]:
        dossier = {
            "title": "DOSSIER (what one of you found in the folder)",
            "text": self.run.dossier,
        }
        return [dossier, *[dict(item) for item in self.run.pack]]

    def request(self) -> str:
        parts = [self.run.instructions.strip()] if self.run.instructions.strip() else []
        for question in self.run.questions:
            answer = str(self.run.answers.get(question["id"], "")).strip()
            parts.append(
                f"You asked: {question['text']}\nThe student answered: {answer}"
                if answer
                else f"You asked: {question['text']}\nThe student did not answer. Choose the "
                "reading the brief best supports and state the assumption where it matters."
            )
        return "\n\n".join(parts)


def _explore(ctx: _Run) -> None:
    run = ctx.run
    scout = ctx.scout
    ctx.say(f"{scout.name} is going through the folder.")

    def on_step(step: dict[str, str]) -> None:
        summary = step["result"].split("\n", 1)[0][:200]
        run.scouting = [*run.scouting, {"asked": step["asked"], "summary": summary}]
        run.phase_detail = f"{scout.name} is going through the folder: {step['asked'][:120]}"
        ctx.session.commit()

    dossier = folder_agent.scout(
        ctx.folder,
        lambda system, user: ctx.helper.ask(scout, system, user, max_tokens=7000),
        course_title=ctx.course_title,
        request=run.instructions,
        budget=scout.budget,
        on_step=on_step,
        should_stop=ctx.stop.is_set,
    )
    if ctx.stop.is_set():
        raise DiscussionStoppedError
    run.dossier = dossier.markdown
    pack, missing = folder_agent.read_pack(ctx.folder, dossier.key_files)
    run.pack = pack
    run.questions = folder_agent.merge_questions(
        [(scout.name, question) for question in dossier.questions]
    )
    if not dossier.key_files:
        ctx.warn(
            f"{scout.name} did not name the files to read, so the models work from its "
            "account of the folder alone."
        )
    for line in missing[:4]:
        ctx.warn(f"A file the scout named could not be read. {line}")
    ctx.session.commit()


def _requests(ctx: _Run) -> None:
    run = ctx.run
    scout = ctx.scout
    others = [member for member in ctx.members if member.name != scout.name]
    if not others:
        return
    ctx.say("The other models are saying what else they need to read, and what to ask you.")
    listing = ctx.folder.tree("", 3)
    have = "\n".join(f"- {item['title']}" for item in run.pack) or "- (none)"
    calls = {}
    for member in others:
        room = max(2500, member.budget - 6000)
        calls[member.name] = (
            folder_agent.REQUEST_SYSTEM,
            f"Course: {ctx.course_title or 'n/a'}\n"
            + (
                f"What the student asked for:\n<<<\n{run.instructions[:2000]}\n>>>\n"
                if run.instructions
                else ""
            )
            + f"\nThe dossier:\n<<<\n{run.dossier[:room]}\n>>>\n\n"
            f"The folder:\n<<<\n{listing[: max(1500, room // 3)]}\n>>>\n\n"
            f"Key files every model will be given in full:\n{have}\n\nWhat else do you need?",
        )
    replies = ctx.helper.ask_each("requests", calls, max_tokens=1500)
    asked = [(scout.name, question["text"]) for question in run.questions]
    wanted: list[str] = []
    for member in others:
        paths, questions = folder_agent.read_requests(replies.get(member.name, ""))
        wanted.extend(paths)
        asked.extend((member.name, question) for question in questions)
    already = {item["title"] for item in run.pack}
    fresh = [path for path in dict.fromkeys(wanted) if path not in already]
    more, _missing = folder_agent.read_pack(ctx.folder, fresh[: folder_agent.MAX_REQUESTED_FILES])
    if more:
        run.pack = [*run.pack, *more]
    run.questions = folder_agent.merge_questions(asked)
    ctx.session.commit()


def _discuss(ctx: _Run, key: str, label: str, task: Task) -> Outcome:
    """One full discussion, saved as it goes under ``run.plan`` or ``run.work``."""
    run = ctx.run
    record: dict[str, Any] = {
        "status": "running",
        "phase": "",
        "events": [],
        "result_markdown": "",
        "consensus": {},
        "members": [
            {"key": m.key, "name": m.name, "model": m.model, "local": m.local} for m in ctx.members
        ],
        "warnings": [],
    }

    def save() -> None:
        # Assigned afresh: a JSON column only notices a new object.
        setattr(run, key, dict(record))
        ctx.session.commit()

    def emit(event: dict[str, Any]) -> None:
        if event.get("type") == "phase":
            record["phase"] = str(event.get("phase", ""))
            run.phase_detail = f"{label}: {event.get('detail', '')}"
        else:
            record["events"] = [*record["events"], event]
        save()

    save()
    outcome = Discussion(task, ctx.members, emit=emit, should_stop=ctx.stop.is_set).run()
    record.update(
        status="done",
        phase="done",
        result_markdown=outcome.text,
        consensus=outcome.consensus(),
        events=[
            *record["events"],
            {"type": "issues", "phase": "done", "issues": [i.to_dict() for i in outcome.issues]},
        ],
    )
    if len(ctx.members) == 1:
        record["warnings"] = [
            f"Only {ctx.members[0].name} could be used, so nothing checked its answer."
        ]
    save()
    # A model that was seated and then took no part is said so where it will be seen: the
    # student chose it, and its absence means one fewer check on the others.
    took_part = set(outcome.consensus().get("took_part") or [])
    failed: dict[str, str] = {}
    for event in record["events"]:
        if event.get("type") == "error":
            failed.setdefault(str(event.get("member")), str(event.get("text", ""))[:300])
    for name, why in failed.items():
        if name in took_part:
            # It drafted, then stopped answering: its later reviews and votes are missing.
            ctx.warn(f"{name} stopped answering part of the way through: {why}")
        else:
            ctx.warn(f"{name} took no part: {why}")
    return outcome


def _plan(ctx: _Run) -> None:
    task = Task(
        "guide",
        ctx.course_title,
        ctx.folder.root.name,
        "The brief is among the files below, as the dossier says.",
        [],
        files=ctx.shared_files(),
        request=ctx.request(),
        in_folder=True,
    )
    _discuss(ctx, "plan", "The plan", task)


def _work(ctx: _Run) -> None:
    run = ctx.run
    task = Task(
        "solution",
        ctx.course_title,
        ctx.folder.root.name,
        "The brief is among the files below, as the dossier says.",
        [],
        guide=str(run.plan.get("result_markdown", "")),
        files=ctx.shared_files(),
        style=ctx.style,
        request=ctx.request(),
        in_folder=True,
    )
    outcome = _discuss(ctx, "work", "The work", task)
    account, files = split_files(outcome.text)
    run.summary = account
    if not files:
        ctx.warn(
            "The agreed version named no files, so nothing was written into the folder. It "
            "is shown below as it was agreed."
        )
        ctx.session.commit()
        return
    ctx.say("Writing the agreed files into the folder.")
    written, problems = write_files(ctx.folder, files)
    run.files = written
    for problem in problems:
        ctx.warn(problem)
    ctx.session.commit()


def _has_code(run: TeamRun) -> bool:
    return any(str(item.get("path", "")).lower().endswith(".py") for item in run.files)


def _check(ctx: _Run) -> bool:
    """Work out how to run the code. True when a command is waiting for permission."""
    run = ctx.run
    if not _has_code(run):
        return False
    if not runner.available():
        ctx.warn("The code was not run: that is possible only in the Mac app.")
        return False
    lead = ctx.lead
    ctx.say(f"{lead.name} is working out how to check the code by running it.")
    names = "\n".join(f"- {item['path'][len(OUTPUT_DIR) + 1 :]}" for item in run.files)
    reply = ctx.helper.ask(
        lead,
        prompts.RUN_SYSTEM,
        f"The agreed plan:\n<<<\n{str(run.plan.get('result_markdown', ''))[:12000]}\n>>>\n\n"
        f"The files saved in the output folder:\n{names}\n\n"
        f"{saved_files(ctx.folder, run.files, 30_000)}\n\nHow is it run?",
        max_tokens=700,
    )
    proposal = next(
        (
            fields
            for name, fields in parse_blocks(reply, ("command", "why", "needs", "minutes"))
            if name == "RUN"
        ),
        None,
    )
    if not proposal or not proposal.get("command", "").strip():
        reason = " ".join(reply.split("===")[-1].split())[:300]
        ctx.warn(f"The code was not run: {lead.name} gave no single command to check it. {reason}")
        return False
    try:
        command = runner.plan(proposal["command"], ctx.folder)
    except runner.RunRefusedError as exc:
        ctx.warn(f"The code was not run. {lead.name} proposed `{proposal['command'][:160]}`: {exc}")
        return False
    minutes = re.search(r"\d+(?:\.\d+)?", proposal.get("minutes", ""))
    run.pending_run = {
        **command.to_dict(),
        "why": proposal.get("why", "")[:400],
        "needs": proposal.get("needs", "")[:300],
        "minutes": float(minutes.group(0)) if minutes else 0.0,
        "proposed_by": lead.name,
        "attempt": len(run.attempts) + 1,
    }
    ctx.session.commit()
    return True


def _apply_changes(ctx: _Run, reply: str) -> tuple[str, int]:
    """Save the files a model sent back. Returns what it said and how many changed."""
    account, files = split_files(reply)
    account = account.replace("=== NO CHANGES ===", "").strip()
    if not files:
        return account, 0
    written, problems = write_files(ctx.folder, files)
    known = {item["path"]: item for item in ctx.run.files}
    for item in written:
        known[item["path"]] = item
    ctx.run.files = list(known.values())
    for problem in problems:
        ctx.warn(problem)
    ctx.session.commit()
    return account, len(written)


def _execute(ctx: _Run) -> str:
    """Run the approved command once. Returns the stage to go to next."""
    run = ctx.run
    pending = dict(run.pending_run)
    policy = dict(run.run_policy)
    command = runner.Command(
        text=str(pending["text"]),
        arguments=[str(word) for word in pending["arguments"]],
        interpreter=str(policy.get("interpreter") or pending["interpreter"]),
        cwd=str(pending["cwd"]),
    )
    ctx.say(f"Running: {command.text}")
    result = runner.run(
        command,
        ctx.folder,
        timeout=int(policy.get("timeout") or runner.DEFAULT_TIMEOUT),
        network=bool(policy.get("network")),
        data_dir=Path(ctx.context.settings.data_dir),
        should_stop=ctx.stop.is_set,
    )
    attempt: dict[str, Any] = {
        "command": command.text,
        "interpreter": command.interpreter,
        "network": bool(policy.get("network")),
        **result.to_dict(),
        "note": "",
    }
    run.attempts = [*run.attempts, attempt]
    run.pending_run = {}
    ctx.session.commit()
    if result.stopped:
        raise DiscussionStoppedError
    lead = ctx.lead
    shown = (
        f"The command, run in the output folder:\n{command.text}\n\n"
        f"What it printed (exit code {result.exit_code}, {result.seconds:.0f} s):\n<<<\n"
        f"{result.output}\n>>>"
    )

    def note(text: str, **extra: Any) -> None:
        attempts = list(run.attempts)
        attempts[-1] = {**attempts[-1], "note": text[:6000], **extra}
        run.attempts = attempts
        ctx.session.commit()

    if result.ok:
        ctx.say(f"The code ran. {lead.name} is putting what it printed into the report.")
        saved = saved_files(ctx.folder, run.files, MAX_FILES_CHARS)
        reply = ctx.helper.ask(
            lead,
            prompts.RESULTS_SYSTEM,
            f"The files as saved:\n\n{saved}\n\n{shown}",
            max_tokens=12000,
        )
        account, _changed = _apply_changes(ctx, reply)
        note(account)
        report = saved_files(
            ctx.folder,
            [f for f in run.files if str(f["path"]).lower().endswith("report.md")],
            40_000,
        )
        if report and len(ctx.members) > 1:
            ctx.say("The other models are checking the report says only what the run showed.")
            agreed, objections = ctx.helper.vote(
                lead.name, f"{shown}\n\nThe report, with its results:\n\n{report}"
            )
            note(account, confirmed_by=agreed, objections=objections)
            for objection in objections[:4]:
                ctx.warn(
                    f"{objection['member']} objected to the report after the run: "
                    f"{objection['problem'][:300]} No other model ruled on this, so judge it "
                    "yourself."
                )
        left = len(_GAP.findall(report))
        if left:
            ctx.warn(
                f"{left} result{'s are' if left != 1 else ' is'} still to be filled in: the "
                "run did not print what the report needs there."
            )
        return "done"

    if len(run.attempts) >= MAX_RUN_ATTEMPTS:
        note("It was not corrected again: the code has been run as many times as is allowed.")
        ctx.warn(
            f"The code still fails after {MAX_RUN_ATTEMPTS} runs. What it printed last is "
            "below; the files are as they were last corrected."
        )
        return "done"
    ctx.say(f"The run failed. {lead.name} is reading the error and correcting the code.")
    reply = ctx.helper.ask(
        lead,
        prompts.FIX_SYSTEM,
        f"The files as saved:\n\n{saved_files(ctx.folder, run.files, MAX_FILES_CHARS)}\n\n{shown}",
        max_tokens=16000,
    )
    account, changed = _apply_changes(ctx, reply)
    note(account, corrected=changed)
    if changed == 0:
        # Nothing in the code to correct: a package or a file is missing, and only the
        # student can supply it.
        ctx.warn(f"The run failed and the code was left as it is. {account[:500]}")
        return "done"
    run.pending_run = {**pending, "attempt": len(run.attempts) + 1}
    ctx.session.commit()
    return "run" if policy.get("remember") else "approval"


def _advance(ctx: _Run) -> None:
    run = ctx.run
    run.status = "running"
    ctx.session.commit()
    while True:
        if ctx.stop.is_set():
            raise DiscussionStoppedError
        stage = run.stage
        if stage == "explore":
            _explore(ctx)
            run.stage = "requests"
        elif stage == "requests":
            _requests(ctx)
            run.stage = "plan"
            # Asked once: answering, even with every box empty, carries it on.
            if run.questions and not run.answers:
                run.status = "waiting_answers"
                run.phase_detail = "Waiting for your answers before any work starts."
                ctx.session.commit()
                return
        elif stage == "plan":
            _plan(ctx)
            run.stage = "work"
        elif stage == "work":
            _work(ctx)
            run.stage = "check"
        elif stage == "check":
            if _check(ctx):
                run.stage = "approval"
            else:
                run.stage = "done"
        elif stage == "approval":
            run.status = "waiting_approval"
            run.phase_detail = "Waiting for your permission to run the code."
            ctx.session.commit()
            return
        elif stage == "run":
            run.stage = _execute(ctx)
        else:
            run.status = "done"
            run.phase_detail = ""
            ctx.session.commit()
            return
        ctx.session.commit()


# --- the job -------------------------------------------------------------------------------
_stops: dict[str, threading.Event] = {}
_lock = threading.Lock()


def is_running(run_id: str) -> bool:
    with _lock:
        return run_id in _stops


def stop(run_id: str) -> bool:
    with _lock:
        event = _stops.get(run_id)
    if event is None:
        return False
    event.set()
    return True


def start(context: RuntimeContext, *, run_id: str, user_id: str, wait: bool = False) -> None:
    """Carry a run on from the stage it is at, in a thread of its own."""
    event = threading.Event()
    with _lock:
        _stops[run_id] = event
    if wait:
        _job(context, run_id, user_id, event)
    else:
        threading.Thread(
            target=_job,
            args=(context, run_id, user_id, event),
            name=f"team-{run_id[:8]}",
            daemon=True,
        ).start()


def _job(context: RuntimeContext, run_id: str, user_id: str, event: threading.Event) -> None:
    try:
        with context.database.session() as session:
            runs = TeamRunRepository(session)
            run = runs.get(user_id, run_id)
            try:
                workspace = WorkspaceRepository(session).get(user_id, run.workspace_id)
                user_settings = UserRepository(session).settings(user_id)
                seats = describe_seats(
                    context.settings, user_settings, allow_cloud=bool(run.allow_cloud)
                )
                members = members_from(seats, [str(key) for key in run.member_keys] or None)
                if not members:
                    raise NoAnswerError("None of the models can be used right now.")
                run.members = [
                    {"key": m.key, "name": m.name, "model": m.model, "local": m.local}
                    for m in members
                ]
                course = CourseRepository(session).get(user_id, run.course_id)
                ctx = _Run(
                    context=context,
                    session=session,
                    run=run,
                    folder=Folder(workspace.path),
                    members=members,
                    course_title=course.title,
                    stop=event,
                    style=writing_style(session, user_id),
                )
                _advance(ctx)
            except DiscussionStoppedError:
                run.status = "cancelled"
                run.phase_detail = "Stopped. What had been done is kept below."
            except (NoAnswerError, FolderError, runner.RunRefusedError) as exc:
                run.status = "failed"
                run.error = str(exc)
            except Exception as exc:
                log.exception("team_run_failed", extra={"run_id": run_id})
                session.rollback()
                run = runs.get(user_id, run_id)
                run.status = "failed"
                run.error = str(exc)[:600]
            session.commit()
    finally:
        with _lock:
            _stops.pop(run_id, None)


__all__ = [
    "ACTIVE",
    "MAX_RUN_ATTEMPTS",
    "WAITING",
    "is_running",
    "split_files",
    "start",
    "stop",
    "write_files",
]
