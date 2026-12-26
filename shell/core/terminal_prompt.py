"""Offer a fixed command at an editable terminal prompt."""

import signal

# What stops the program: a closed window (the terminal hangs up and ends its program) and Ctrl+C.
WINDOW_CLOSED = (signal.SIGHUP, signal.SIGTERM)
SIGNALS = (signal.SIGINT, *WINDOW_CLOSED)

# Until a handler is put, Ctrl+C is Python's own KeyboardInterrupt (and a closed window ends the
# program with its signal) wherever it lands. So the signals are noted from here on, straight at
# the top of the program, before its other imports and before any function of it runs (and only
# when it is the program, not when it is imported). They are blocked while the handlers go in, so
# one that arrives in between is delivered, and noted, as soon as the last handler is there. Only
# Python's own startup and the few lines above (they only define constants and wait for nothing)
# stay outside. main goes on noting in the same set.
NOTED = set() if __name__ == "__main__" else None


def note_in_noted(number, _frame):
    NOTED.add(number)


if NOTED is not None:
    _before = signal.pthread_sigmask(signal.SIG_BLOCK, SIGNALS)
    for _number in SIGNALS:
        signal.signal(_number, note_in_noted)
    signal.pthread_sigmask(signal.SIG_SETMASK, _before)

import os  # noqa: E402 - after the signal handlers, so a signal while loading is noted
import readline  # noqa: E402 - after the signal handlers, so a signal while loading is noted
import select  # noqa: E402 - after the signal handlers, so a signal while loading is noted
import stat  # noqa: E402 - after the signal handlers, so a signal while loading is noted
import subprocess  # noqa: E402 - after the signal handlers, so a signal while loading is noted
import sys  # noqa: E402 - after the signal handlers, so a signal while loading is noted
from pathlib import Path  # noqa: E402 - after the signal handlers, so a signal while loading is noted

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "lib"))
from swayshell.i18n import t, using_language  # noqa: E402 - after the signal handlers, and lib goes on sys.path first

DNF_INSTALL = ("/usr/bin/dnf", "install")

# SelinuxPackageTerminal.qml reads all three. CANCELLED: the user said no at the prompt or at the
# password, or closed the window there (even before the program could check its terminal), or a
# stop arrived as a sudo was being started before any command had run (even if that launch failed,
# or the terminal was already hung up before the first command): nothing ran. INTERRUPTED:
# stopped after a command had started, so part of the work may be done. KILLED: not an exit of
# this program but what foot answers when it had to kill it, still waiting 60 s after its window
# was closed.
CANCELLED = 125
INTERRUPTED = 128 + signal.SIGINT
KILLED = signal.SIGKILL
# How sudo ends when it is stopped rather than failing.
STOPPED = (INTERRUPTED, -signal.SIGINT, *(-number for number in WINDOW_CLOSED))
# How often, in seconds, the wait for the answer wakes up to see to the signals.
TICK = 0.1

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


def interrupt_on_signals():
    """Makes each signal that stops the program (Ctrl+C and a closed window: SIGINT, SIGHUP and
    SIGTERM) raise KeyboardInterrupt, so that the exit code still says whether anything ran. Only
    the first signal raises: the next one must not cut that answer."""
    raised = False

    def stop(_number, _frame):
        nonlocal raised
        if not raised:
            raised = True
            raise KeyboardInterrupt

    for number in SIGNALS:
        signal.signal(number, stop)


def note_signals(received=None):
    """From the answer on, a signal raises nothing: it is only noted, in the set returned
    (`received` if given, to go on noting in it). One that raised inside Popen, once a wait had
    collected its status, or while the program was giving its answer would abandon sudo or lose
    how the installation ended."""
    received = set() if received is None else received

    def note(number, _frame):
        received.add(number)

    for number in SIGNALS:
        signal.signal(number, note)
    return received


def ignore_signals():
    """For the end of the program: Python gives back the default action to the signals it handles
    while it shuts down, and one arriving then would replace the exit code the interface reads.
    SIGALRM too, and its tick stopped, in case a signal cut read_answer before it did."""
    signal.setitimer(signal.ITIMER_REAL, 0)
    for number in (*SIGNALS, signal.SIGALRM):
        signal.signal(number, signal.SIG_IGN)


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


def stopped(status, received):
    """Whether the program has been stopped, given how a sudo ended: by a signal noted in
    `received`, by a status that says so or, when sudo failed, by the hung up terminal. The signal
    of a closed window and the end of sudo (which also loses its terminal) race, and under load
    the program may see sudo end first: the terminal then says the window was closed, which is
    noted as the signal would have been."""
    if received or status in STOPPED:
        return True
    if status and window_gone():
        received.add(signal.SIGHUP)
        return True
    return False


def say(key):
    try:
        print(t(key), flush=True)
    except OSError:
        # The window is gone. What could not be written goes nowhere, or Python would end with
        # its own code (120) instead of the one the interface reads.
        with open(os.devnull, "w", encoding="utf-8") as sink:
            os.dup2(sink.fileno(), sys.stdout.fileno())


def read_answer():
    """input(), awake every tick: a signal that lands just before readline blocks does not
    interrupt its read, and would be seen to only once a key arrived, which after a `kill` may be
    never."""
    signal.signal(signal.SIGALRM, lambda _number, _frame: None)
    # After signal.signal, which turns it back on: the tick must still wake the wait for a key
    # (select is never restarted), but must not cut with EINTR what readline writes to a tty
    # that is blocked.
    signal.siginterrupt(signal.SIGALRM, False)
    try:
        signal.setitimer(signal.ITIMER_REAL, TICK, TICK)
        return input("$ ")
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)


def run_sudo(*arguments):
    """The status of sudo, which is always waited for and never killed: it gets the Ctrl+C itself,
    and killing it could cut a package transaction (or is refused)."""
    return subprocess.Popen(["/usr/bin/sudo", *arguments]).wait()  # noqa: S603 - argv confirmed


def cancel():
    say("startmenu.terminal_cancelled")
    return CANCELLED


def interrupted():
    say("startmenu.terminal_interrupted")
    return INTERRUPTED


def run_confirmed(commands, received):
    """The exit code of the confirmed commands, run in order until one fails or a signal is noted in
    `received`. A signal noted before the check ahead of a command keeps it from starting, and so
    does a hung up terminal, also before the first command (after a `sudo -v` that ended well
    with the window closed; as in `stopped`, noted as SIGHUP: the signal of the closed window may
    not have arrived yet). One that lands between that check and the start of sudo may not: sudo
    can start and, if the last command ends well, this returns 0. A last command that ends well is
    done, whatever arrived meanwhile."""
    for position, command in enumerate(commands):
        if not received and window_gone():
            received.add(signal.SIGHUP)
        if received:
            return interrupted() if position else cancel()
        try:
            status = run_sudo("--", *command)
        except OSError:
            if not received:
                raise
            # stopped as it started: that is the answer
            return interrupted() if position else cancel()
        # With a pty of its own, sudo passes Ctrl+C only to the command: then just the status tells.
        if status and stopped(status, received):
            return interrupted()
        if status in (CANCELLED, KILLED):
            return 1  # the status of a command must not read as one of the codes above
        if status:
            return status if status > 0 else 128 - status
    return 0


def confirm(suggestion, received):
    """(code, received): code is None once the user has confirmed the command and given the
    password, else the exit code; received holds the signals noted before the prompt and, from the
    answer on, since. Nothing runs here: `sudo -v` asks for the password on its own, so stopping
    there is never a half-done installation. (With a sudoers that keeps no credentials the first
    command asks again, and a stop there cannot be told apart from one during the command.) Up to
    the answer a signal raises KeyboardInterrupt, which only the caller's guard may see."""
    entered = ""
    if not received:  # a stop noted before the prompt keeps it from being offered
        try:
            say("startmenu.terminal_press_enter")
            readline.set_startup_hook(lambda: readline.insert_text(suggestion))
            entered = read_answer()
        except (EOFError, OSError):
            entered = ""
        finally:
            readline.set_startup_hook()
    received = note_signals(received)
    if received or entered != suggestion:
        return cancel(), received
    try:
        status = run_sudo("-v")
    except OSError:
        if not received:
            raise
        return cancel(), received  # stopped as it started: that is the answer
    if stopped(status, received):
        return cancel(), received
    return (1 if status else None), received  # sudo has said why


def main(arguments, received=None):
    # Until the prompt is offered a signal is only noted: a refusal (2, or 1 for a command it does
    # not know) is an answer of its own, and one raising as it is given would read as a
    # cancellation (125). `received` is what was noted before main was called.
    if received is None:
        received = note_signals()
    if len(arguments) != 2 or os.geteuid() == 0:
        return 2
    # A window closed before this check leaves a terminal that is hung up and no longer says it is
    # a tty: that is a cancellation (nothing ran), not a refused call, as a noted signal is.
    on_tty = sys.stdin.isatty()
    hung_up = not on_tty and (bool(received) or window_gone())
    if not (on_tty or hung_up) or not has_foot_parent():
        return 2
    language, suggestion = arguments
    with using_language(language):
        commands = INSTALL_COMMANDS.get(suggestion)
        if commands is None:
            say("startmenu.maintenance_unavailable")
            return 1
        if hung_up:
            return cancel()
        try:
            try:
                # Signals raise only from here to the answer, all of it inside this guard: wherever
                # one lands, nothing has run. Outside it nothing raises, so that no code can be
                # replaced by a stop that arrives while it is being returned.
                interrupt_on_signals()
                code, received = confirm(suggestion, received)
            except KeyboardInterrupt:
                return cancel()
            return run_confirmed(commands, received) if code is None else code
        except OSError:
            say("startmenu.maintenance_exec_failed")
            return 1


if __name__ == "__main__":
    exit_code = None
    try:
        exit_code = main(sys.argv[1:], NOTED)
    except KeyboardInterrupt:
        # A safety net: main raises nothing outside its guard (see there). Without a code of its
        # own, nothing has run.
        if exit_code is None:
            exit_code = CANCELLED
    finally:
        # No signal may end the program with itself while Python shuts down.
        ignore_signals()
    sys.exit(exit_code)
