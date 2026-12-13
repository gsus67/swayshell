"""Offer a fixed command at an editable terminal prompt."""

import os
from pathlib import Path
import readline
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "lib"))
from swayshell.i18n import t, using_language


INSTALL_COMMANDS = {
    "sudo dnf install firewalld && sudo systemctl enable --now firewalld": (
        ("/usr/bin/dnf", "install", "firewalld"),
        ("/usr/bin/systemctl", "enable", "--now", "firewalld"),
    ),
    "sudo pacman -S ufw && sudo systemctl enable --now ufw": (
        ("/usr/bin/pacman", "-S", "ufw"),
        ("/usr/bin/systemctl", "enable", "--now", "ufw"),
    ),
    "sudo apt install ufw && sudo ufw enable": (
        ("/usr/bin/apt", "install", "ufw"),
        ("/usr/bin/ufw", "enable"),
    ),
}


def has_foot_parent():
    try:
        return os.path.samefile(f"/proc/{os.getppid()}/exe", "/usr/bin/foot")
    except OSError:
        return False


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
            return 0
        for command in commands:
            try:
                status = subprocess.run(  # noqa: S603 - fixed argv confirmed on the terminal
                    ["/usr/bin/sudo", "--", *command], check=False,
                ).returncode
            except OSError:
                print(t("startmenu.maintenance_exec_failed"))
                return 1
            if status:
                return status if status > 0 else 128 - status
        return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
