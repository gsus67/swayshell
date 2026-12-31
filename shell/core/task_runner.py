"""Run a declared menu action behind the progress window; anything else keeps its terminal.

task_runner.py ENGINE LANGUAGE ACTION VALUE -- TERMINAL_COMMAND...
"""

import contextlib
import importlib
import os
import select
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "lib"))
sys.path.insert(0, str(ROOT / "shell/modules/startmenu"))

from swayshell import task_progress  # noqa: E402 - lib goes on sys.path first
from swayshell.config import ConfigError  # noqa: E402 - lib goes on sys.path first
from swayshell.i18n import t, using_language  # noqa: E402 - lib goes on sys.path first

PYTHON = "/usr/bin/python3"
QUICKSHELL = "/usr/bin/quickshell"
STARTMENU = ROOT / "shell/modules/startmenu"
# Writes of how a task ended, a moment apart, before its window is given up.
END_ATTEMPTS = 10
ENGINES = {
    "maintenance": lambda language, action, value: [str(STARTMENU / "maintenance.py"), "run", language, action, value],
    "cleanup": lambda language, action, _value: [str(STARTMENU / "cleanup.py"), "terminal", language, action],
    "module_packages": lambda language, _action, value: [str(STARTMENU / "module_packages.py"), language, value],
}


def component_ready(module, component):
    """A missing component would be installed with a password typed in a terminal."""
    if component == "icoutils" and not module.exe_thumbnail.registered():
        return True  # the icon tools are only asked for with .exe thumbnails on
    return component is None or module.component_available(component)


def wait_ready(directory, window, timeout):
    deadline = time.monotonic() + timeout
    while window.poll() is None and time.monotonic() < deadline:
        if (directory / "ready").exists():
            return True
        time.sleep(0.05)
    return (directory / "ready").exists()


def stop(directory, engine):
    """End the engine, unless what it does can no longer be cancelled."""
    with task_progress.locked(directory):
        # An answer given just before closing the window is still to be read.
        pending = (directory / "answers.json").exists() and not (directory / "cancel").exists()
        if pending or not task_progress.read(directory)["cancellable"]:
            return False
        with contextlib.suppress(ProcessLookupError):
            os.killpg(engine.pid, signal.SIGTERM)
    return True


def question_asked(directory):
    """The number of the question the task is waiting on, or None."""
    with contextlib.suppress(OSError, ConfigError):
        question = task_progress.read(directory)["question"]
        return question["id"] if question else None
    return None


def closed_window(directory, shown):
    """What a closed window means: the number of a question to ask in a new one, or None.

    Before the first Yes, or when it was closed while showing the question, nobody answers: it is marked
    "closed". After a Yes the task goes on, and only a question that no window has shown needs one.
    """
    try:
        with task_progress.locked(directory):  # ask() removes the mark under the same lock
            state = task_progress.read(directory)
            question = state["question"]
            asked = question["id"] if question else None
            answered = (directory / "answers.json").exists()
            if not state["cancellable"] and (asked is None or (asked != shown and not answered)):
                return asked
            (directory / "closed").touch()
    except (OSError, ConfigError):
        with contextlib.suppress(OSError):  # unreadable state: the task must not wait for ever
            (directory / "closed").touch()
    return None


def follow(directory, command, environment, window, reopen, codes=None):
    """Run the engine, keep its output in the state and record how it ended; False if that cannot be written.

    Once the engine runs, a state that cannot be written is no reason to leave it: closing its pipe would
    cut the action half way, and raising would send the same action to a terminal again.
    """
    output = task_progress.Output()
    shown = None  # the last question a window had the chance to show
    try:
        engine = subprocess.Popen(command, env=environment, stdin=subprocess.DEVNULL,  # noqa: S603 - fixed engine
                                  stdout=subprocess.PIPE, stderr=subprocess.STDOUT, start_new_session=True)
    except OSError as error:
        # The sentence sends the person to Details: the reason has to be there.
        task_progress.update(directory, phase="error", status=t("task.failed"), cancellable=False, log=str(error))
        return True
    stopped = dirty = False
    published = 0.0
    with engine:
        source = engine.stdout.fileno()
        reading = True
        while True:
            running = engine.poll() is None
            chunk = b""
            if reading and select.select([source], [], [], 0.2 if running else 0)[0]:
                chunk = os.read(source, 65536)
                reading = bool(chunk)
                output.feed(chunk)
                dirty = True
            elif running and not reading:
                time.sleep(0.2)
            if dirty and time.monotonic() - published > 0.2:
                published = time.monotonic()
                with contextlib.suppress(OSError, ConfigError):
                    task_progress.update(directory, log=output.text())
                    dirty = False
            if running and not stopped:
                closed = window.poll() is not None
                if not closed:
                    shown = question_asked(directory) or shown
                elif (asked := closed_window(directory, shown)) is not None:
                    shown = asked  # a new window that is closed or does not start is no answer
                    with contextlib.suppress(OSError):
                        window = reopen()
                if closed or (directory / "cancel").exists():
                    # Unreadable state: it may no longer be cancellable, so the engine goes on.
                    with contextlib.suppress(OSError, ConfigError):
                        stopped = stop(directory, engine)
            if not running and not chunk:
                break
    code = engine.returncode
    if codes is not None:
        codes.append(code)
    percent = -1
    for attempt in range(END_ATTEMPTS):
        if attempt:
            time.sleep(0.3)
        try:
            state = task_progress.read(directory)
            if stopped or state["declined"] or code == 126:  # 126: the password dialog was dismissed
                phase, status = "cancelled", t("startmenu.terminal_cancelled")
            elif code == 0:
                phase, status, percent = "done", state["summary"] or t("task.done"), 100
            else:
                phase, status = "error", state["summary"] or t("task.failed")
            status = " ".join([status, *state["notices"]])
            task_progress.update(directory, phase=phase, status=status, percent=percent, question=None,
                                 cancellable=False, log=output.text())
            return True
        except (OSError, ConfigError) as error:
            failure = error
    print(failure, file=sys.stderr)
    return False


def run_task(title, engine, window, *, ready_timeout=15, codes=None):
    """Show the window and run `engine` behind it; False, with nothing run, if the window does not start."""
    try:
        directory = task_progress.create(title)
    except OSError:
        return False
    environment = {**os.environ, task_progress.TASK_ENV: str(directory), "PYTHONUNBUFFERED": "1"}
    shown = None

    def show():
        """Open the window; one that does not get ready in time is closed."""
        nonlocal shown
        (directory / "ready").unlink(missing_ok=True)
        shown = subprocess.Popen(window, env=environment, stdin=subprocess.DEVNULL)  # noqa: S603 - fixed window
        if not wait_ready(directory, shown, ready_timeout):
            shown.kill()
            shown.wait(timeout=5)
        return shown

    try:
        try:
            show()
        except OSError:
            return False
        if not (directory / "ready").exists():
            return False
        if follow(directory, engine, environment, shown, show, codes):
            shown.wait()  # the result stays until the person closes it
        # Else the window would look busy for ever, without a Close button: it is closed below.
        return True
    finally:
        if shown is not None and shown.poll() is None:
            shown.kill()
            shown.wait(timeout=5)
        shutil.rmtree(directory, ignore_errors=True)


def main(arguments):
    if len(arguments) < 6 or arguments[4] != "--" or arguments[0] not in ENGINES or not os.path.isabs(arguments[5]):
        return 2
    name, language, action, value = arguments[:4]
    terminal = arguments[5:]
    try:
        with using_language(language):
            module = importlib.import_module(name)
            declared = module.WINDOW_ACTIONS.get(action)
            if (declared and not getattr(module, "needs_terminal", lambda *_args: False)(action, value)
                    and component_ready(module, declared[0])):
                engine = [PYTHON, "-B", *ENGINES[name](language, action, value)]
                window = [QUICKSHELL, "--no-color", "-p", str(ROOT / "shell/task.qml")]
                codes = []
                if run_task(t(declared[1]), engine, window, codes=codes):
                    # The module window announces success only with this code; a menu action has shown its own.
                    return int(name == "module_packages" and codes != [0])
    except (OSError, ConfigError, ImportError) as error:
        print(error, file=sys.stderr)
    os.execv(terminal[0], terminal)  # noqa: S606 - the menu's own terminal command, no shell
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
