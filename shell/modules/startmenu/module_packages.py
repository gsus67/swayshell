"""Install the packages a module requires, behind the progress window.

module_packages.py LANGUAGE "NAME NAME …"

The module window's confirmation already listed every name, so nothing is asked here: the system's own
password dialog (Polkit) is the only prompt.
"""

import os
import shlex
import subprocess
import sys

import maintenance  # it puts lib on sys.path
from swayshell import task_progress
from swayshell.config import ConfigError
from swayshell.i18n import t, using_language

# (component the progress window needs, its title), as task_runner reads it.
WINDOW_ACTIONS = {"install": (None, "modules_manager.packages_title")}


def install_command(names):
    """The pkexec command that installs `names` from the official repositories, or None."""
    context = maintenance.package_context(True)
    if not context or not maintenance.available(maintenance.PKEXEC):
        return None
    available = maintenance.package_names(context, True, names)
    args = maintenance.package_command(context, True, names, available, assume_yes=True)
    # sudo cannot ask for a password without a terminal; Polkit asks in its own window.
    if not args or args[:2] != [maintenance.SUDO, "--"]:
        return None
    return [maintenance.PKEXEC, *args[2:]]


def install(value):
    names = value.split()
    if not 0 < len(names) <= 100 or not all(maintenance.PACKAGE_NAME.fullmatch(name) for name in names):
        return 2
    task_progress.status(t("modules_manager.packages_installing", packages=", ".join(names)))
    args = install_command(names)
    if args is None:
        print(t("startmenu.official_packages_unavailable"))
        task_progress.note(t("startmenu.official_packages_unavailable"))
        return 1
    print(t("startmenu.terminal_command", command=shlex.join(args)), flush=True)
    # A cancel would leave the root transaction writing to a closed pipe; the password dialog has its own.
    task_progress.update(task_progress.active(), cancellable=False)
    with maintenance.interrupt_held():
        code = subprocess.run(args, check=False).returncode  # noqa: S603 - fixed program, validated names
    if code == 0:
        # So that the module appears at once.
        code = subprocess.run(maintenance.module_command("apply"), check=False).returncode  # noqa: S603
    return code if code >= 0 else 128 - code


def main(arguments):
    # Only behind the progress window, and never as root: the elevation is the one command above.
    if len(arguments) != 2 or os.geteuid() == 0 or task_progress.active() is None:
        return 2
    language, value = arguments
    with using_language(language):
        try:
            return install(value)
        except (OSError, subprocess.SubprocessError, ConfigError, RuntimeError, ValueError):
            print(t("startmenu.maintenance_exec_failed"))
            return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
