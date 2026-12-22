"""Importing the test package takes the terminal away from the run: no test can wait for a key (#234).

`python -m unittest` imports it before any test module. Programs started by the tests inherit it: their
standard input is /dev/null and they have no /dev/tty to ask at.
"""

import builtins
import fcntl
import os
import signal
import termios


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


builtins.input = refuse_input
detach_terminal()
