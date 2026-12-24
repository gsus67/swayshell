"""A throwaway user profile for the tests: the whole run in one (`isolate_run`) or one case (`isolate_profile`).

Overriding only some variables is not enough: an inherited XDG_DATA_HOME sends what a test writes, such
as the launcher and the thumbnailer of the installer, into the real profile, pointing at the copy of the
code under test.
"""
import atexit
import functools
import os
import shutil
import signal
import stat
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

# Other ways into the running session or the user's files: its buses, sockets and agents, and the folders
# of its tools. Whole families are dropped by prefix, whatever the variable is called.
SESSION_VARIABLES = ("DBUS_SESSION_BUS_ADDRESS", "DISPLAY", "GIT_CONFIG_GLOBAL", "GIT_CONFIG_SYSTEM", "GNUPGHOME",
                     "I3SOCK", "NOTIFY_SOCKET", "PYTHONUSERBASE", "SSH_AGENT_PID", "SSH_AUTH_SOCK", "SWAYSOCK",
                     "WAYLAND_DISPLAY", "WINEPREFIX", "XAUTHORITY", "ZDOTDIR")
SESSION_PREFIXES = ("GDK_", "GTK_", "PIPEWIRE_", "PULSE_", "XDG_")
# Signals that end a run without Python's own exit, and so without atexit: the profile must go first.
# A timeout sends SIGTERM, a closed terminal SIGHUP and Ctrl+\ SIGQUIT.
TERMINATION_SIGNALS = (signal.SIGTERM, signal.SIGHUP, signal.SIGQUIT)
# Theme of the session: Qt and Gtk load what these name, and some of it needs a display.
THEME_VARIABLES = ("QT_QUICK_CONTROLS_STYLE", "QT_STYLE_OVERRIDE")
# Without a display, as in CI: Qt draws off screen and loads no theme of the desktop.
QT_WITHOUT_DISPLAY = {"QT_QPA_PLATFORM": "offscreen", "QT_QPA_PLATFORMTHEME": "generic"}
# Where mise keeps its tools and settings, with the XDG variable and HOME folder each one defaults to.
MISE_DIRECTORIES = (("MISE_DATA_DIR", "XDG_DATA_HOME", ".local/share"),
                    ("MISE_CONFIG_DIR", "XDG_CONFIG_HOME", ".config"))
# The language of a run (#397): with no `lang` in config.json the programs use the one of the system (LC_ALL, then
# LC_MESSAGES, then LANG), so an inherited en_US would turn the Spanish messages the tests expect into English.
# These are dropped and LANG is fixed to a locale that is not English; a test that checks another language sets it.
LANGUAGE_VARIABLES = ("LANGUAGE", "LC_ALL", "LC_MESSAGES")
TEST_LOCALE = "C.UTF-8"
# The throwaway HOME of a run: how its folder is named, and the variable that tells its children about it.
PROFILE_PREFIX = "sws-"
PROFILE_MARKER = "SWAYSHELL_TEST_PROFILE"


def mise_directories():
    """Those folders as they are now, so that they can be kept when HOME moves.

    A node or python found on PATH may be a mise shim, which would otherwise find none of its tools in the
    throwaway profile and download them there.
    """
    home = Path(os.environ.get("HOME") or Path.home())
    return {name: os.environ[name] if name in os.environ
            else str(Path(os.environ.get(base) or home / default) / "mise")
            for name, base, default in MISE_DIRECTORIES}


def isolated_environment(home, runtime=None):
    """A copy of the environment with `home` as HOME and nothing that leads to the session of the user.

    No XDG_* variable is inherited, whatever its name. Without them the XDG base directories default to
    folders inside `home`; a test sets the ones it needs. Only XDG_RUNTIME_DIR, which has no default,
    gets a private folder: `runtime`, if the caller already has one, or else a new one in `home`, which
    is created only then. With no display left, Qt is told not to need one. Only the folders of mise
    still point outside `home`.
    """
    environment = {name: value for name, value in os.environ.items()
                   if not name.startswith(SESSION_PREFIXES)
                   and name not in SESSION_VARIABLES + THEME_VARIABLES}
    if runtime is None:
        runtime = Path(home) / "xdg-runtime"
        runtime.mkdir(mode=0o700, parents=True, exist_ok=True)
    environment.update(QT_WITHOUT_DISPLAY)
    environment.update(mise_directories())
    environment["HOME"] = str(home)
    environment["XDG_RUNTIME_DIR"] = str(runtime)
    return environment


def inherited_profile():
    """The throwaway HOME of the run that started this process, if the process still lives in it."""
    home = os.environ.get(PROFILE_MARKER)
    if home and os.environ.get("HOME") == home and Path(home).name.startswith(PROFILE_PREFIX) and Path(home).is_dir():
        return home
    return None


def open_up_inside(home, path):
    """Let the owner enter and write the folder `path` and the one that holds it, never outside `home`.

    Only real folders are touched: chmod follows symbolic links, so a link left by a test to a file or
    folder elsewhere would otherwise have its target changed, and the parent of `home` is not part of it.
    """
    root = os.path.realpath(home)
    for folder in (os.path.dirname(path), path):
        try:
            if not stat.S_ISDIR(os.lstat(folder).st_mode):
                continue
            real = os.path.realpath(folder)
            if os.path.commonpath((root, real)) != root:
                continue
            os.chmod(real, 0o700)
        except (OSError, ValueError):
            pass


def remove_tree(home, failures):
    """Delete `home`, adding to `failures` a `(path, error)` for each thing that could not be deleted.

    `shutil.rmtree(onexc=)` exists from Python 3.12; the minimum documented is 3.11, whose `onerror=` hands
    over the exception inside an `exc_info` tuple (and is deprecated from 3.12, hence the two branches).
    """
    if sys.version_info >= (3, 12):
        shutil.rmtree(home, onexc=lambda _function, path, error: failures.append((path, error)))
    else:
        shutil.rmtree(home, onerror=lambda _function, path, info: failures.append((path, info[1])))


def remove_profile(home):
    """Delete a throwaway profile; what cannot be deleted is reported on stderr, never hidden.

    A folder a test made unwritable is opened up, if it is inside the profile, and the removal is tried
    again for as long as that makes progress: each pass reaches one level deeper, so folders locked one
    inside another are all opened. It stops at the first pass that leaves the same failures, and at 256
    passes whatever happens, so that failures that keep changing cannot make it loop for ever.
    """
    failures = []
    previous = None
    for _pass in range(256):
        failures = []
        remove_tree(home, failures)
        failures = [(path, error) for path, error in failures if not isinstance(error, FileNotFoundError)]
        # rmtree reports the path as str for the folder it was given and as Path-like elsewhere: compare as text.
        paths = sorted(os.fspath(path) for path, _error in failures)
        if not failures or paths == previous:
            break
        previous = paths
        for path, error in failures:
            if isinstance(error, PermissionError):
                open_up_inside(home, path)
    for path, error in failures:
        print(f"profile_env: cannot remove {path}: {error}", file=sys.stderr)


def remove_own_profile(home, owner):
    """Remove the throwaway profile, but only from the process that made it: a forked child must not.

    A child made with `fork` inherits the exit hook and the signal handlers of its parent, and a profile that the
    parent still uses must not go when the child exits or is stopped (the same rule as `tests.remove_profile`).
    """
    if os.getpid() == owner:
        remove_profile(home)


def package_cleanup(handler):
    """Whether `handler` is what the tests package installs to remove its XDG directories on a stop (#318)."""
    cleanup = getattr(sys.modules.get("tests"), "stop_cleanly", None)
    return cleanup is not None and getattr(handler, "func", None) is cleanup


def remove_profile_on_termination(home):
    """Remove `home` when this process is terminated, then end as the signal would have ended it.

    Python skips atexit when a signal kills it, and a run that is killed (a timeout, a closed terminal)
    would leave its profile behind. The tests package installs its own handler first, which removes its
    XDG directories and raises the signal again: this one removes `home` and then hands the signal to it, so
    both go. A signal that is ignored, or that the runner handles itself, is left alone.
    """
    owner = os.getpid()

    def terminate(number, frame, previous=None):
        remove_own_profile(home, owner)
        if previous is not None:
            previous(number, frame)  # removes what the package made, restores the default and raises it again
            return
        signal.signal(number, signal.SIG_DFL)
        os.kill(os.getpid(), number)

    for number in TERMINATION_SIGNALS:
        try:
            current = signal.getsignal(number)
            if current == signal.SIG_DFL:
                signal.signal(number, terminate)
            elif package_cleanup(current):
                signal.signal(number, functools.partial(terminate, previous=current))
        except ValueError:  # Not the main thread: atexit still removes the profile.
            return


def isolate_run():
    """Move this process, and every child that inherits its environment, to a throwaway profile.

    A child of such a run keeps its profile, which the run removes: a child that is killed could not remove
    one of its own. The run removes it on exit and when SIGTERM, SIGHUP or SIGQUIT end it, and only the process
    that made it does (a forked child inherits those hooks: on exit or on a signal it still ends, but it
    leaves the profile in place for the process that made it). SIGKILL cannot be
    answered, nor can a crash of the process itself (SIGSEGV, or SIGABRT raised by C code): those leave it.

    The run that makes the profile also fixes the language (`LANGUAGE_VARIABLES`, `TEST_LOCALE`, #397).
    """
    home = inherited_profile()
    fresh = home is None
    if fresh:
        home = tempfile.mkdtemp(prefix=PROFILE_PREFIX)
        atexit.register(remove_own_profile, home, os.getpid())
        remove_profile_on_termination(home)
    environment = isolated_environment(home)
    if fresh:  # A child of the run keeps the language its test chose for it.
        environment = {name: value for name, value in environment.items() if name not in LANGUAGE_VARIABLES}
        environment["LANG"] = TEST_LOCALE
    environment[PROFILE_MARKER] = home
    os.environ.clear()
    os.environ.update(environment)


def isolate_profile(case):
    """Run the rest of `case` in this process with an empty throwaway profile; returns its HOME."""
    home = Path(case.enterContext(tempfile.TemporaryDirectory()))
    case.enterContext(patch.dict(os.environ, isolated_environment(home), clear=True))
    return home
