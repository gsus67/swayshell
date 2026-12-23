"""Offer a fixed command at an editable terminal prompt."""

import os
from pathlib import Path
import readline
import select
import signal
import stat
import subprocess
import sys
import threading
import time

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


# Set once the closed window has been answered with a Ctrl+C, or once the exit code is settled:
# from then on a signal of the window must not cut that answer, nor be poked for any longer. A plain
# flag and not a threading.Event: a handler runs between two instructions of the main thread, and
# one that waited for a lock the main thread already held (inside Event.set, or in a first handler
# that a second signal interrupted) would never return.
answered = False
# Set once the confirmed commands may have started: a stop from then on says "interrupted", while
# one before it says "cancelled, nothing ran".
started = False
# The exit code once it is known, which may be before the program returns it: a first signal that
# lands after that (leaving the language context) must not turn it into another one.
decided = None
# Only to interrupt a wait that has missed a signal of the window (see wake_up_on_window_close).
WAKE = signal.SIGUSR1
POKE_EVERY = 0.05


def close_answered():
    global answered
    answered = True


def wake_up_on_window_close(wake, main_thread):
    """Wakes the main thread up for as long as a signal of the closed window has not reached it.
    A signal that arrives just before the main thread blocks (in the wait of readline, in that of
    sudo) sets the flag Python reads, but interrupts nothing: it would sleep through it. `wake`
    is the pipe Python writes the number of each signal to, which is what tells this thread."""
    try:
        while True:
            written = os.read(wake, 64)
            if not written:
                return  # end of the pipe: nothing will ever be written again
            if any(number in WINDOW_CLOSED for number in written):
                break
        while not answered:
            signal.pthread_kill(main_thread, WAKE)
            time.sleep(POKE_EVERY)
    except OSError:
        pass  # the pipe or the main thread is gone: the program is ending


def interrupt_on_window_close():
    """Makes a closed window reach the program as a Ctrl+C does, so that the exit code still says
    whether anything ran. Only the first signal raises: the next one must not cut that answer."""

    def close(_number, _frame):
        if not answered:
            close_answered()
            raise KeyboardInterrupt

    wake, notify = os.pipe()
    os.set_blocking(notify, False)
    signal.set_wakeup_fd(notify, warn_on_full_buffer=False)
    signal.signal(WAKE, lambda _number, _frame: None)
    for number in WINDOW_CLOSED:
        signal.signal(number, close)
    threading.Thread(target=wake_up_on_window_close, args=(wake, threading.main_thread().ident),
                     daemon=True).start()


def ignore_window_close():
    """Once the exit code is known: while it ends, Python puts the default action back on the
    signals it handled, and a hang up that arrives then would end the program with the signal
    (-1) instead of with its code."""
    for number in (*WINDOW_CLOSED, WAKE):
        signal.signal(number, signal.SIG_IGN)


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


def defer_stops(deferred):
    """Makes the stops (Ctrl+C, the signals of a closed window) only be noted in `deferred`, and
    returns the handlers to put back. Python raises a stop wherever it lands, also inside Popen,
    which would leave the sudo it has just started without anyone waiting for it."""
    previous = {}
    for number in (signal.SIGINT, *WINDOW_CLOSED):
        previous[number] = signal.signal(number, lambda received, _frame: deferred.append(received))
    return previous


def restore_stops(previous):
    """Puts the handlers back. Safe to repeat: what a stop that cut it short left is done the
    next time."""
    for number in list(previous):
        signal.signal(number, signal.SIG_DFL if previous[number] is None else previous[number])
        del previous[number]


class NotRun(Exception):
    """sudo could not be started and a stop had been noted meanwhile: nothing ran, and that stop
    is the answer (not an "exec failed")."""


def run_sudo(*arguments, final=False):
    """(status, interrupted) of sudo, which is always waited for and never killed: it gets the
    Ctrl+C itself, and killing it could cut a package transaction (or is refused). A stop that
    lands while it is being started is noted and counted once it exists. `final` is the last of
    the confirmed commands: as soon as it has ended well the code is settled as 0, so that no
    stop from then on, wherever it lands, can turn a finished installation into an interruption."""
    global decided
    deferred = []
    process = None
    previous = defer_stops(deferred)
    interrupted = False
    try:
        while True:
            try:
                if process is None:
                    try:
                        process = subprocess.Popen(["/usr/bin/sudo", *arguments])  # noqa: S603 - fixed argv confirmed on the terminal
                    except OSError:
                        restore_stops(previous)  # nothing can be noted from here on
                        if not deferred:
                            raise
                        if any(number in WINDOW_CLOSED for number in deferred):
                            close_answered()  # the first signal of the window, as its handler would
                        raise NotRun from None
                restore_stops(previous)
                if deferred:
                    interrupted = True
                    if any(number in WINDOW_CLOSED for number in deferred):
                        close_answered()  # the first signal of the window, as its handler would
                    deferred.clear()
                status = process.wait()
                if final and status == 0:
                    decided = 0  # a stop landing before this line only waits again: same status
                break
            except KeyboardInterrupt:
                interrupted = True
    finally:
        restore_stops(previous)
    # The signal of the closed window and the end of sudo (which also loses its terminal) race:
    # when sudo ends first, the hung up terminal is what says the window was closed. That is an
    # answer like the first signal's: a hang up arriving later must not raise a second time.
    if not interrupted and status != 0 and window_gone():
        interrupted = True
        close_answered()
    return status, interrupted


def run_confirmed(commands):
    """The exit code of the confirmed commands, run in order until one fails or is interrupted."""
    for position, command in enumerate(commands):
        try:
            status, interrupted = run_sudo("--", *command, final=position == len(commands) - 1)
        except NotRun:
            if position:
                raise KeyboardInterrupt from None  # the commands before it did run
            raise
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


def choose(suggestion):
    """The exit code for the suggestion, inside the language context `decide` has opened."""
    global started
    commands = INSTALL_COMMANDS.get(suggestion)
    if commands is None:
        print(t("startmenu.maintenance_unavailable"))
        return 1
    try:
        try:
            code = confirm(suggestion)
            if code is not None:
                return code
        except (KeyboardInterrupt, NotRun):
            return cancel()  # wherever it lands up to here, nothing has run
        started = True
        try:
            return run_confirmed(commands)
        except NotRun:
            return cancel()  # a stop while the first command was being started: nothing ran
        except KeyboardInterrupt:
            if decided is not None:
                return decided  # the last command had already ended well: the stop came too late
            say("startmenu.terminal_interrupted")
            return INTERRUPTED
    except OSError:
        say("startmenu.maintenance_exec_failed")
        return 1


def decide(arguments):
    global decided
    if len(arguments) != 2 or os.geteuid() == 0 or not sys.stdin.isatty() or not has_foot_parent():
        return 2
    language, suggestion = arguments
    with using_language(language):
        decided = choose(suggestion)
        return decided  # leaving the context may still be cut by a signal: `decided` is what counts


def main(arguments):
    global started, decided, answered
    started = False
    decided = None
    answered = False  # a new run answers the window again
    try:
        try:
            return decide(arguments)
        except KeyboardInterrupt:
            # The first signal of the window landed where no step above guards it (leaving the
            # language context, a message being printed, the gap before the final return). Once
            # the code was decided it stays: a finished installation is still a success. Before
            # that it says whether anything may have run. No message: the language context is
            # already gone, and the interface reads the code.
            close_answered()
            if decided is not None:
                return decided
            return INTERRUPTED if started else CANCELLED
    finally:
        close_answered()  # the code is decided: no signal of the window may change it now


if __name__ == "__main__":
    interrupt_on_window_close()
    code = main(sys.argv[1:])
    ignore_window_close()
    sys.exit(code)
