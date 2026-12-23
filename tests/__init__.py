"""Importing the test package takes the terminal away from the run: no test can wait for a key (#234).

`python -m unittest` imports it before any test module. Programs started by the tests inherit it: their
standard input is /dev/null and they have no /dev/tty to ask at.

It also gives the run its own XDG_DATA_HOME, XDG_STATE_HOME, XDG_CACHE_HOME and XDG_CONFIG_HOME (#318): a
program a test starts, such as flatpak (`flatpak/repo`) or the QML test runner (`qmlcache`, input method
settings), writes in a throwaway directory and not in the profile of whoever runs the tests.

The package must be imported: run the suite from the repository root with `discover -s tests/unit -t .`
(a bare `-s tests/unit` never imports it). The tests themselves must not rely on this to run a real
flatpak: they fake the program.
"""

import atexit
import builtins
import fcntl
import os
import shutil
import signal
import tempfile
import termios
from pathlib import Path


def refuse_input(*_prompt):
    """In place of input(): a test that reaches it unpatched fails instead of passing on end of file."""
    raise AssertionError("A test reached input(): patch builtins.input with the answer")


def detach_terminal():
    """Read standard input from /dev/null and give up the controlling terminal."""
    devnull = os.open(os.devnull, os.O_RDONLY)
    if devnull:
        os.dup2(devnull, 0)
        os.close(devnull)
    else:  # input was closed, so /dev/null took its place, not inheritable
        os.set_inheritable(0, True)
    try:
        terminal = os.open("/dev/tty", os.O_RDONLY | os.O_NOCTTY)
    except OSError:
        return  # there is no controlling terminal
    # When the session leader gives it up the kernel sends SIGHUP, which this process must survive.
    previous = signal.signal(signal.SIGHUP, signal.SIG_IGN) if os.getsid(0) == os.getpid() else None
    try:
        fcntl.ioctl(terminal, getattr(termios, "TIOCNOTTY", 0x5422))  # the Linux value, if the build omits it
    finally:
        os.close(terminal)
        if previous is not None:
            signal.signal(signal.SIGHUP, previous)


XDG_DIRECTORIES = (
    ("XDG_DATA_HOME", "data"), ("XDG_STATE_HOME", "state"), ("XDG_CACHE_HOME", "cache"),
    ("XDG_CONFIG_HOME", "config"),
)


def isolate_profile():
    """Point the four XDG base directories at a directory that is removed when the run ends."""
    root = Path(tempfile.mkdtemp(prefix="swayshell-tests-"))
    atexit.register(shutil.rmtree, root, True)
    for variable, name in XDG_DIRECTORIES:
        (root / name).mkdir()
        os.environ[variable] = str(root / name)
    return root


builtins.input = refuse_input
detach_terminal()
ISOLATED_PROFILE = isolate_profile()
