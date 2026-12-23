"""Offer a fixed command at an editable terminal prompt."""

import os
from pathlib import Path
import readline
import select
import signal
import stat
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "lib"))
from swayshell.i18n import t, using_language


DNF_INSTALL = ("/usr/bin/dnf", "install")

# SelinuxPackageTerminal.qml reads all three. CANCELLED: the user said no at the prompt or at the
# password, or closed the window there: nothing ran. INTERRUPTED: stopped after a command had
# started, so part of the work may be done. KILLED: not an exit of this program but what foot
# answers when it had to kill it, still waiting 60 s after its window was closed.
CANCELLED = 125
INTERRUPTED = 128 + signal.SIGINT
KILLED = signal.SIGKILL
# Closing the window hangs up the terminal and ends its program.
WINDOW_CLOSED = (signal.SIGHUP, signal.SIGTERM)
# How sudo ends when it is stopped rather than failing.
STOPPED = (INTERRUPTED, -signal.SIGINT, *(-number for number in WINDOW_CLOSED))

INSTALL_COMMANDS = {
    "sudo dnf install firewalld && sudo systemctl enable --now firewalld": (
        (*DNF_INSTALL, "firewalld"),
        ("/usr/bin/systemctl", "enable", "--now", "firewalld"),
    ),
    "sudo dnf install setroubleshoot-server": ((*DNF_INSTALL, "setroubleshoot-server"),),
}


def has_foot_parent():
    try:
        return os.path.samefile(f"/proc/{os.getppid()}/exe", "/usr/bin/foot")
    except OSError:
        return False


def interrupt_on_window_close():
    """Makes a closed window reach the program as a Ctrl+C does, so that the exit code still says
    whether anything ran. Only the first signal raises: the next one must not cut that answer."""
    closed = False

    def close(_number, _frame):
        nonlocal closed
        if not closed:
            closed = True
            raise KeyboardInterrupt

    for number in WINDOW_CLOSED:
        signal.signal(number, close)


def say(key):
    try:
        print(t(key), flush=True)
    except OSError:
        # The window is gone. What could not be written goes nowhere, or Python would end with
        # its own code (120) instead of the one the interface reads.
        with open(os.devnull, "w", encoding="utf-8") as sink:
            os.dup2(sink.fileno(), sys.stdout.fileno())


def window_gone():
    """Whether the terminal has been hung up, which no signal is needed to know: a closed window
    leaves it reporting a hang up. Only a terminal can be, not a pipe whose writer has ended."""
    try:
        if not stat.S_ISCHR(os.fstat(sys.stdin.fileno()).st_mode):
            return False
        watcher = select.poll()
        watcher.register(sys.stdin.fileno(), 0)  # a hang up or an error is reported unasked
        return any(events & (select.POLLHUP | select.POLLERR) for _, events in watcher.poll(0))
    except (OSError, ValueError, AttributeError):
        return False


def run_sudo(*arguments):
    """(status, interrupted) of sudo, which is always waited for and never killed: it gets the
    Ctrl+C itself, and killing it could cut a package transaction (or is refused)."""
    process = subprocess.Popen(["/usr/bin/sudo", *arguments])  # noqa: S603 - fixed argv confirmed on the terminal
    interrupted = False
    while True:
        try:
            status = process.wait()
            break
        except KeyboardInterrupt:
            interrupted = True
    # The signal of the closed window and the end of sudo (which also loses its terminal) race:
    # when sudo ends first, the hung up terminal is what says the window was closed.
    return status, interrupted or (status != 0 and window_gone())


def run_confirmed(commands):
    """The exit code of the confirmed commands, run in order until one fails or is interrupted."""
    for position, command in enumerate(commands):
        status, interrupted = run_sudo("--", *command)
        # With a pty of its own, sudo passes Ctrl+C only to the command: then just the status tells.
        interrupted = interrupted or status in STOPPED
        if interrupted and (status or position < len(commands) - 1):
            raise KeyboardInterrupt
        if status in (CANCELLED, KILLED):
            return 1  # the status of a command must not read as one of the codes above
        if status:
            return status if status > 0 else 128 - status
    return 0


def cancel():
    say("startmenu.terminal_cancelled")
    return CANCELLED


def confirm(suggestion):
    """None once the user has confirmed the command and given the password, else the exit code.
    Nothing runs here: `sudo -v` asks for the password on its own, so stopping there is never a
    half-done installation. (With a sudoers that keeps no credentials the first command asks
    again, and a stop there cannot be told apart from one during the command.)"""
    try:
        say("startmenu.terminal_press_enter")
        readline.set_startup_hook(lambda: readline.insert_text(suggestion))
        entered = input("$ ")
    except (EOFError, OSError):
        entered = ""
    finally:
        readline.set_startup_hook()
    if entered != suggestion:
        return cancel()
    status, interrupted = run_sudo("-v")
    if interrupted or status in STOPPED:
        return cancel()
    return 1 if status else None  # sudo has said why


def main(arguments):
    if len(arguments) != 2 or os.geteuid() == 0 or not sys.stdin.isatty() or not has_foot_parent():
        return 2
    language, suggestion = arguments
    with using_language(language):
        commands = INSTALL_COMMANDS.get(suggestion)
        if commands is None:
            print(t("startmenu.maintenance_unavailable"))
            return 1
        try:
            try:
                code = confirm(suggestion)
                if code is not None:
                    return code
            except KeyboardInterrupt:
                return cancel()  # wherever it lands up to here, nothing has run
            try:
                return run_confirmed(commands)
            except KeyboardInterrupt:
                say("startmenu.terminal_interrupted")
                return INTERRUPTED
        except OSError:
            say("startmenu.maintenance_exec_failed")
            return 1


if __name__ == "__main__":
    interrupt_on_window_close()
    sys.exit(main(sys.argv[1:]))
