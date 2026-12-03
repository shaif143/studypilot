"""Running the finished code, on the student's own Mac, when they say so.

Models that check each other's reading of some code are still only reading
it. Whether it runs is a fact, and the only way to have that fact is to run
it. It is run here rather than in a provider's cloud because the assignment's
data is here: four hundred recordings cannot be sent somewhere else for every
attempt, and the student's own Python has the packages their course uses.

Code written by a model is not trusted, so it is run on four conditions.

**The student approves it.**  Nothing runs until the exact command has been
shown and allowed. That is the caller's job; this module only runs what it is
handed.

**It is one program with its arguments, never a shell line.**  The command is
split into words and the first must be Python. There is no shell to give
``;``, ``|`` or ``$(...)`` a meaning.

**It runs inside the macOS sandbox.**  ``sandbox-exec`` with a profile that
allows reading but denies all network use and denies writing anywhere except
the output folder and a scratch directory. With no network nothing can be
sent anywhere, and with no write access nothing of the student's can be
changed. Where the sandbox is not available the code is not run at all.

**It runs with a clean environment and a time limit.**  The backend's own
environment holds the student's API keys; none of it is passed on.
"""

from __future__ import annotations

import os
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from app.assistant.folder import OUTPUT_DIR, Folder, FolderError

SANDBOX = "/usr/bin/sandbox-exec"
DEFAULT_TIMEOUT = 600
MAX_TIMEOUT = 3 * 60 * 60
#: Output kept from a run: its beginning and its end.
HEAD_CHARS = 3_000
TAIL_CHARS = 14_000
PYTHON_NAMES = frozenset({"python", "python3"})


class RunRefusedError(ValueError):
    """A command that will not be run; the message is for the student and the model."""


@dataclass
class Command:
    #: As the model wrote it, for the student to read.
    text: str
    #: The words after the interpreter.
    arguments: list[str]
    #: The interpreter it will be run with, as a full path.
    interpreter: str
    #: Where it runs: the output folder.
    cwd: str

    def to_dict(self) -> dict[str, object]:
        return {
            "text": self.text,
            "arguments": self.arguments,
            "interpreter": self.interpreter,
            "cwd": self.cwd,
        }


@dataclass
class RunResult:
    exit_code: int | None
    seconds: float
    output: str
    timed_out: bool = False
    stopped: bool = False

    @property
    def ok(self) -> bool:
        return self.exit_code == 0 and not self.timed_out and not self.stopped

    def to_dict(self) -> dict[str, object]:
        return {
            "exit_code": self.exit_code,
            "seconds": round(self.seconds, 1),
            "output": self.output,
            "timed_out": self.timed_out,
            "stopped": self.stopped,
            "ok": self.ok,
        }


def available() -> bool:
    """Whether code can be run here at all: macOS, with its sandbox."""
    return sys.platform == "darwin" and os.access(SANDBOX, os.X_OK)


def find_python(root: Path) -> str | None:
    """The Python the student would use: the folder's own environment, then theirs."""
    candidates = [root / name / "bin" / "python" for name in (".venv", "venv", "env")]
    home = Path.home()
    candidates += [
        home / name / "bin" / "python"
        for name in ("miniconda3", "miniforge3", "anaconda3", "mambaforge", "opt/anaconda3")
    ]
    candidates += [
        Path("/opt/homebrew/bin/python3"),
        Path("/usr/local/bin/python3"),
        Path("/usr/bin/python3"),
    ]
    for candidate in candidates:
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return str(candidate)
    found = shutil.which("python3")
    return found or None


def check_interpreter(path: str) -> str:
    """A path given as the Python to use, checked to be a Python and nothing else."""
    candidate = Path(path.strip()).expanduser()
    if not candidate.is_absolute():
        raise RunRefusedError("Give the full path of the Python to use.")
    if not candidate.is_file() or not os.access(candidate, os.X_OK):
        raise RunRefusedError(f"There is no program at {candidate}.")
    if not candidate.name.startswith("python"):
        raise RunRefusedError("Only Python can be run here.")
    return str(candidate)


def plan(text: str, folder: Folder, interpreter: str | None = None) -> Command:
    """Read a command a model proposed, and refuse what is not a plain Python run.

    The script it names must be inside the linked folder. It will run in the
    output folder, where the agreed files were written.
    """
    cleaned = " ".join(text.strip().strip("`").split())
    if not cleaned:
        raise RunRefusedError("No command was given.")
    try:
        words = shlex.split(cleaned)
    except ValueError as exc:
        raise RunRefusedError(f"That command could not be read: {exc}") from exc
    if not words or Path(words[0]).name not in PYTHON_NAMES:
        raise RunRefusedError(
            "Only a Python program can be run here: the command must start with python."
        )
    arguments = words[1:]
    if not arguments:
        raise RunRefusedError("The command names no script to run.")
    for word in arguments:
        if any(mark in word for mark in (";", "|", "&", "`", "$(", ">", "<")):
            raise RunRefusedError(
                "A command here is one program and its arguments: no pipes, redirects or "
                "second commands."
            )
    if arguments[0] == "-c":
        raise RunRefusedError("Code given on the command line is not run. Name a script file.")
    output = folder.resolve(OUTPUT_DIR)
    script = next((word for word in arguments if not word.startswith("-")), None)
    if arguments[0] != "-m":
        if script is None:
            raise RunRefusedError("The command names no script to run.")
        target = (output / script).resolve()
        root = folder.root.resolve()
        if root not in target.parents:
            raise RunRefusedError("The script to run must be inside the linked folder.")
        if not target.is_file():
            raise RunRefusedError(
                f"There is no script {script} in {OUTPUT_DIR}. The command runs from that folder."
            )
    python = interpreter or find_python(folder.root)
    if not python:
        raise RunRefusedError("No Python was found on this Mac. Install one, or give its path.")
    return Command(text=cleaned, arguments=arguments, interpreter=python, cwd=str(output))


def _quoted(path: str) -> str:
    return '"' + path.replace("\\", "\\\\").replace('"', '\\"') + '"'


def sandbox_profile(output: Path, scratch: Path, *, network: bool, data_dir: Path | None) -> str:
    """What the run may do. Reading is allowed; writing and the network are not."""
    home = Path.home()
    private = [home / name for name in (".ssh", ".aws", ".gnupg", ".netrc", ".config/gh")]
    private.append(home / "Library" / "Keychains")
    if data_dir is not None:
        private.append(data_dir)
    lines = [
        "(version 1)",
        "(allow default)",
        # With the network off nothing can be sent anywhere.
        *([] if network else ["(deny network*)"]),
        # Nothing of the student's is changed: writing is for the output folder only.
        "(deny file-write*)",
        "(allow file-write*",
        f"  (subpath {_quoted(str(output))})",
        f"  (subpath {_quoted(str(scratch))})",
        '  (literal "/dev/null") (literal "/dev/stdout") (literal "/dev/stderr")',
        '  (literal "/dev/dtracehelper") (regex #"^/dev/tty"))',
        # Worker processes talk to each other through sockets that are files. Those are
        # allowed in the scratch directory, so a data loader with workers still runs with
        # the network off; a socket to another machine, or to this one's ports, is not.
        f"(allow network* (local unix-socket (subpath {_quoted(str(scratch))})))",
        f"(allow network* (remote unix-socket (subpath {_quoted(str(scratch))})))",
        # Keys and credentials are not readable, whatever else is.
        "(deny file-read*",
        *[f"  (subpath {_quoted(str(path))})" for path in private],
        ")",
    ]
    return "\n".join(lines)


def _clip(text: str) -> str:
    if len(text) <= HEAD_CHARS + TAIL_CHARS:
        return text
    cut = len(text) - HEAD_CHARS - TAIL_CHARS
    return f"{text[:HEAD_CHARS]}\n[... {cut:,} characters left out ...]\n{text[-TAIL_CHARS:]}"


def run(
    command: Command,
    folder: Folder,
    *,
    timeout: int = DEFAULT_TIMEOUT,
    network: bool = False,
    data_dir: Path | None = None,
    should_stop: Callable[[], bool] | None = None,
    on_output: Callable[[str], None] | None = None,
) -> RunResult:
    """Run an approved command in the sandbox and return what it printed."""
    if not available():
        raise RunRefusedError(
            "Code can be run only in the Mac app, where it can be kept inside a sandbox."
        )
    try:
        output = folder.resolve(OUTPUT_DIR)
    except FolderError as exc:
        raise RunRefusedError(str(exc)) from exc
    output.mkdir(parents=True, exist_ok=True)
    output = output.resolve()
    timeout = max(5, min(int(timeout), MAX_TIMEOUT))
    # A short path: a socket's file name has a length limit of about a hundred characters,
    # and the per-user temporary folder on a Mac uses half of it.
    scratch = Path(tempfile.mkdtemp(prefix="sp-", dir="/tmp")).resolve()
    interpreter = command.interpreter
    env = {
        "PATH": f"{Path(interpreter).parent}:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin",
        "HOME": str(Path.home()),
        "LANG": os.environ.get("LANG", "en_GB.UTF-8"),
        "TMPDIR": str(scratch),
        "MPLCONFIGDIR": str(scratch),
        "MPLBACKEND": "Agg",
        "PYTHONUNBUFFERED": "1",
        "PYTHONDONTWRITEBYTECODE": "1",
        # Where the student's own files are, for code that wants to be told.
        "STUDYPILOT_FOLDER": str(folder.root.resolve()),
    }
    profile = sandbox_profile(output, scratch, network=network, data_dir=data_dir)
    started = time.monotonic()
    chunks: list[str] = []
    try:
        process = subprocess.Popen(
            [SANDBOX, "-p", profile, interpreter, *command.arguments],
            cwd=str(output),
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            errors="replace",
            start_new_session=True,
        )
    except OSError as exc:
        shutil.rmtree(scratch, ignore_errors=True)
        raise RunRefusedError(f"The program could not be started: {exc}") from exc

    def read() -> None:
        assert process.stdout is not None
        for line in process.stdout:
            chunks.append(line)
            if on_output is not None:
                on_output(line)

    reader = threading.Thread(target=read, name="studypilot-run-output", daemon=True)
    reader.start()
    timed_out = stopped = False
    while process.poll() is None:
        if time.monotonic() - started > timeout:
            timed_out = True
        elif should_stop is not None and should_stop():
            stopped = True
        if timed_out or stopped:
            # The whole group: a script that started helpers must not leave them running.
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                process.kill()
            break
        time.sleep(0.2)
    process.wait()
    reader.join(timeout=5)
    shutil.rmtree(scratch, ignore_errors=True)
    text = "".join(chunks)
    if timed_out:
        text += f"\n[Stopped: it was still running after {timeout} seconds.]"
    if stopped:
        text += "\n[Stopped by the student.]"
    return RunResult(
        exit_code=None if (timed_out or stopped) else process.returncode,
        seconds=time.monotonic() - started,
        output=_clip(text),
        timed_out=timed_out,
        stopped=stopped,
    )
