"""State of a long task, shared by the process that does it and the window that shows it.

A private folder holds state.json (title, phase, sentence, percentage, question and log),
answers.json (written by the window) and the marks "ready", "cancel" and "closed".
"""

import contextlib
import fcntl
import io
import os
import re
import shutil
import stat
import sys
import tempfile
import time
from collections import deque
from pathlib import Path

from swayshell.config import ConfigError, atomic_json, load_json
from swayshell.i18n import t

TASK_ENV = "SWAYSHELL_TASK_DIR"
ANSI = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]|[\x00-\x08\x0b-\x1f\x7f]")
# A line holds a whole path or command: what is accepted must be readable to its end.
LINES, LINE_LENGTH, TEXT_LENGTH = 200, 4096, 20000
# Bytes kept of a line still arriving: enough for its first LINE_LENGTH characters despite colour codes.
PARTIAL_BYTES = 65536


def create(title, runtime=None):
    """The private folder of a new task, inside the runtime directory of the user."""
    runtime = runtime or os.environ.get("XDG_RUNTIME_DIR", "")
    if not os.path.isabs(runtime):
        raise OSError("XDG_RUNTIME_DIR is not an absolute path")
    # Whoever can write there could replace the folder of the task and answer its questions.
    info = os.lstat(runtime)
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o022:
        raise OSError("XDG_RUNTIME_DIR is not a private directory of the user")
    directory = Path(tempfile.mkdtemp(prefix="swayshell-task.", dir=runtime))
    try:
        atomic_json(directory / "state.json", {
            "title": title, "phase": "running", "status": t("task.running"), "percent": -1, "question": None,
            "asked": 0, "log": "", "cancellable": True, "declined": False, "summary": "",
            "notices": [],
        })
    except OSError:
        shutil.rmtree(directory, ignore_errors=True)  # the caller never learns of it, so cannot remove it
        raise
    return directory


def active():
    """The folder of the task this process works for, or None when it runs in a terminal."""
    value = os.environ.get(TASK_ENV, "")
    if not os.path.isabs(value):
        return None
    try:
        info = os.lstat(value)
    except OSError:
        return None
    private = stat.S_ISDIR(info.st_mode) and info.st_uid == os.getuid() and not info.st_mode & 0o077
    return Path(value) if private else None


def read(directory):
    return load_json(directory / "state.json")


@contextlib.contextmanager
def locked(directory):
    with open(directory / ".lock", "a", encoding="utf-8") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def update(directory, **fields):
    with locked(directory):
        atomic_json(directory / "state.json", {**read(directory), **fields})


def note(sentence, *, keep=False):
    """The sentence the window ends with, instead of the generic one, if it can be written.

    A kept one is added after the final sentence instead, whatever that one turns out to be.
    """
    directory = active()
    if directory is not None:
        # What the task did stands: its last sentence is no reason to report a failure.
        with contextlib.suppress(OSError, ConfigError):
            text = sentence[:TEXT_LENGTH]
            # Only the task writes these two, so reading before the update loses nothing.
            update(directory, **({"notices": [*read(directory)["notices"], text]} if keep else {"summary": text}))


def status(sentence):
    """The sentence the window shows while the task works, if it can be written."""
    directory = active()
    if directory is not None:
        with contextlib.suppress(OSError, ConfigError):
            update(directory, status=sentence[:TEXT_LENGTH])


def _stopped(directory):
    return (directory / "cancel").exists() or (directory / "closed").exists()


def _answer(path, identifier):
    try:
        answer = load_json(path)
    except (OSError, ConfigError):
        return None  # not written yet
    if not isinstance(answer, dict) or answer.get("id") != identifier:
        return None
    value = answer.get("value")
    return value if isinstance(value, bool) else None


def _review(text):
    """The text shown with a question; one that does not fit says so first, where it is seen."""
    if len(text) <= TEXT_LENGTH:
        return text

    def warning(count):
        return t("task.truncated", count=count) + "\n"

    room = TEXT_LENGTH - len(warning(len(text)))
    # A newline right at the cut ends the last line shown, not one that is missing.
    return warning(text[room:].removeprefix("\n").rstrip("\n").count("\n") + 1) + text[:room]


class CopiedOutput(io.StringIO):
    """What is printed still goes to `stream`; the copy kept here is the text a question shows."""

    def __init__(self, stream):
        super().__init__()
        self.stream = stream

    def write(self, text):
        self.stream.write(text)
        return super().write(text)

    def flush(self):
        self.stream.flush()


@contextlib.contextmanager
def copied_output():
    """Keep what is printed for the question of a window; a terminal is left as it is."""
    if active() is None:
        yield io.StringIO()
        return
    with contextlib.redirect_stdout(CopiedOutput(sys.stdout)) as shown:
        yield shown


def ask(prompt, *, text="", directory=None, timeout=None):
    """Ask yes or no in the window; None when nobody can or will answer.

    Accepting starts the work: from then on it cannot be cancelled.
    """
    directory = directory or active()
    if directory is None:
        return None
    answers = directory / "answers.json"
    with locked(directory):
        state = read(directory)
        identifier = state["asked"] + 1
        answers.unlink(missing_ok=True)
        question = {"id": identifier, "prompt": prompt, "text": _review(text)}
        atomic_json(directory / "state.json", {**state, "asked": identifier, "question": question})
    deadline = None if timeout is None else time.monotonic() + timeout
    while True:
        # Read first what ended the wait: an answer written before the window closed is still found.
        over = _stopped(directory) or (deadline is not None and time.monotonic() >= deadline)
        value = _answer(answers, identifier)
        if value is not None or over:
            break
        time.sleep(0.1)
    with locked(directory):
        state = read(directory)
        if (directory / "cancel").exists():
            value = None
        answers.unlink(missing_ok=True)
        # A closed window refuses the question it left open, not one asked later in a new window.
        (directory / "closed").unlink(missing_ok=True)
        state["question"] = None
        state["declined"] = value is None or value is False
        if value is True:
            state["cancellable"] = False
        atomic_json(directory / "state.json", state)
    return value


class Output:
    """The newest lines of what the task prints, without terminal colours."""

    def __init__(self):
        self.lines = deque(maxlen=LINES)
        self.partial = b""

    def feed(self, chunk):
        lines = (self.partial + chunk).replace(b"\r", b"\n").split(b"\n")
        self.partial = lines.pop()[:PARTIAL_BYTES]
        self.lines.extend(filter(None, map(self.clean, lines)))

    @staticmethod
    def clean(line):
        text = ANSI.sub("", line.decode("utf-8", "replace")).rstrip()
        return text if len(text) <= LINE_LENGTH else text[:LINE_LENGTH - 1] + "…"

    def text(self):
        return "\n".join(filter(None, [*self.lines, self.clean(self.partial)]))
