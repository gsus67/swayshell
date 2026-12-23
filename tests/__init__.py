"""Importing the test package takes the terminal away from the run: no test can wait for a key (#234).

`python -m unittest` imports it before any test module. Programs started by the tests inherit it: their
standard input is /dev/null and they have no /dev/tty to ask at.

It also gives the run its own XDG_DATA_HOME, XDG_STATE_HOME, XDG_CACHE_HOME and XDG_CONFIG_HOME (#318): a
program a test starts, such as flatpak (`flatpak/repo`) or the QML test runner (`qmlcache`, input method
settings), writes in a throwaway directory and not in the XDG directories of whoever runs the tests.

The directory is removed when the run ends, also when a signal stops it: SIGTERM, SIGHUP and SIGQUIT remove it,
restore their default action and are raised again, so the run stops at once, ends by the signal and runs no more
tests. A run that ends without running any cleanup leaves the directory: SIGKILL, a crash (SIGSEGV, SIGABRT),
os._exit and the other signals whose default action ends the process and that Python leaves alone, for example
SIGUSR1, SIGUSR2, SIGALRM, SIGXCPU, SIGVTALRM and SIGPROF. SIGINT does not leave it (Python turns it into
KeyboardInterrupt and the final cleanup runs), nor do SIGPIPE and SIGXFSZ (Python ignores them, so they do not
stop the run).

That is the first of two layers, and all this package guarantees by itself: only those four variables change, in
the environment of the run and of what it starts. The second layer is the `tests.unit` package (`profile_env`,
#258), which imports this one and then moves the whole run to a throwaway HOME with no XDG_* variable at all, so
the four directories made here stop being used (the XDG directories default to folders inside that HOME) and are
still created and removed. A program that imports only `tests` gets just this layer, which does not guarantee
that no test writes in the profile of the caller:
- HOME and XDG_RUNTIME_DIR do not change, so a path fixed under $HOME is still in the profile (`tests.unit` does
  change them).
- A test that empties the environment (`patch.dict(os.environ, {}, clear=True)`) does not see the redirection
  while it lasts (nor does it see the throwaway HOME of `tests.unit`).
- MISE_DATA_DIR and MISE_CONFIG_DIR keep pointing at the profile of the caller (set to where mise looks by default
  when they are unset), so a run started through a mise shim still finds its interpreter; mise may write there
  (installing a tool, changing its settings). Its state and cache do move, and the trust it gives to a mise.toml
  lives in its state, so it is kept in the throwaway directory and not in your profile.

Every test module imports `tests.unit.profile_env` before any project code, and so both layers, however the run
is launched (`tests/unit/test_profile_isolation.py` fails for a module that does not): `discover -s tests/unit
-t .` (the documented command: it imports the modules as `tests.unit.<module>`, with both packages loaded before
any of them), a bare `-s tests/unit`, `python3 -m unittest tests.unit.<module>`, `python3 -m unittest
tests/unit/<module>.py` (unittest turns the relative path into the dotted name) and `python3
tests/unit/<module>.py`, which runs the file as a script. The tests themselves must not rely on this to run a
real flatpak: they fake the program.
"""

import atexit
import builtins
import fcntl
import functools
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


# The signals that end a run without any `finally`: the probes of the tests end their groups on the same ones.
STOP_SIGNALS = (signal.SIGTERM, signal.SIGHUP, signal.SIGQUIT)

XDG_DIRECTORIES = (
    ("XDG_DATA_HOME", "data"), ("XDG_STATE_HOME", "state"), ("XDG_CACHE_HOME", "cache"),
    ("XDG_CONFIG_HOME", "config"),
)


def remove_profile(root, owner):
    """Remove the throwaway profile, but only from the process that made it: a forked child must not."""
    if os.getpid() == owner:
        shutil.rmtree(root, True)


def stop_cleanly(root, owner, number, _frame):
    """Remove the profile and let the signal stop the run as it would have: no exception unittest could catch.

    A SystemExit raised here would be taken by the test in progress as an error, and the run would go on.
    """
    remove_profile(root, owner)
    signal.signal(number, signal.SIG_DFL)
    signal.raise_signal(number)


def keep_mise_directories():
    """Pin where mise keeps its installed tools and configuration before the XDG directories move.

    A run started through a mise shim finds its Python in `<XDG_DATA_HOME>/mise` and its settings in
    `<XDG_CONFIG_HOME>/mise`: with those moved, the shim would lose them. A directory that the caller already set
    is kept as it is; the cache and the state of mise (where it records which mise.toml it trusts) do move, but its
    data and configuration directories stay in the profile of the caller, where mise may write.
    """
    for variable, base, default in (("MISE_DATA_DIR", "XDG_DATA_HOME", ".local/share"),
                                    ("MISE_CONFIG_DIR", "XDG_CONFIG_HOME", ".config")):
        if variable not in os.environ:
            configured = Path(os.environ.get(base, ""))  # a relative one is not valid for XDG
            directory = configured if configured.is_absolute() else Path.home() / default
            os.environ[variable] = str(directory / "mise")


def isolate_profile():
    """Point the four XDG base directories at a directory that is removed when the run ends."""
    keep_mise_directories()
    root = Path(tempfile.mkdtemp(prefix="swayshell-tests-"))
    atexit.register(remove_profile, root, os.getpid())
    for number in STOP_SIGNALS:
        if signal.getsignal(number) == signal.SIG_DFL:  # one the caller ignores (nohup) stays ignored
            signal.signal(number, functools.partial(stop_cleanly, root, os.getpid()))
    for variable, name in XDG_DIRECTORIES:
        (root / name).mkdir()
        os.environ[variable] = str(root / name)
    return root


builtins.input = refuse_input
detach_terminal()
isolate_profile()
