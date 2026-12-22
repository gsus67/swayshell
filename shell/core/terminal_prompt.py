"""Offer a fixed command at an editable terminal prompt."""

import os
from pathlib import Path
import readline
import signal
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "lib"))
from swayshell.i18n import t, using_language


DNF_INSTALL = ("/usr/bin/dnf", "install")

# SelinuxPackageTerminal.qml reads both. CANCELLED: the user said no at the prompt, nothing ran.
# INTERRUPTED: stopped after a command had started, so part of the work may be done.
CANCELLED = 125
INTERRUPTED = 128 + signal.SIGINT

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


def run_command(command):
    """(status, interrupted) of `command` under sudo, which is always waited for and never killed:
    it gets the Ctrl+C itself, and killing it could cut a package transaction (or is refused)."""
    process = subprocess.Popen(["/usr/bin/sudo", "--", *command])  # noqa: S603 - fixed argv confirmed on the terminal
    interrupted = False
    while True:
        try:
            return process.wait(), interrupted
        except KeyboardInterrupt:
            interrupted = True


def run_confirmed(commands):
    """The exit code of the confirmed commands, run in order until one fails or is interrupted."""
    for position, command in enumerate(commands):
        status, interrupted = run_command(command)
        # With a pty of its own, sudo passes Ctrl+C only to the command: then just the status tells.
        interrupted = interrupted or status in (-signal.SIGINT, INTERRUPTED)
        if interrupted and (status or position < len(commands) - 1):
            raise KeyboardInterrupt
        if status == CANCELLED:
            return 1  # a command that ran must not read as "nothing ran"
        if status:
            return status if status > 0 else 128 - status
    return 0


def main(arguments):
    if len(arguments) != 2 or os.geteuid() == 0 or not sys.stdin.isatty() or not has_foot_parent():
        return 2
    language, suggestion = arguments
    with using_language(language):
        commands = INSTALL_COMMANDS.get(suggestion)
        if commands is None:
            print(t("startmenu.maintenance_unavailable"))
            return 1
        print(t("startmenu.terminal_press_enter"))
        readline.set_startup_hook(lambda: readline.insert_text(suggestion))
        try:
            entered = input("$ ")
        except (EOFError, KeyboardInterrupt):
            entered = ""
        finally:
            readline.set_startup_hook()
        if entered != suggestion:
            print(t("startmenu.terminal_cancelled"))
            return CANCELLED
        try:
            return run_confirmed(commands)
        except KeyboardInterrupt:
            print(t("startmenu.terminal_interrupted"))
            return INTERRUPTED
        except OSError:
            print(t("startmenu.maintenance_exec_failed"))
            return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
