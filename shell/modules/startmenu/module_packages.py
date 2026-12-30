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
from swayshell import system_information, task_progress
from swayshell.config import ConfigError
from swayshell.i18n import t, using_language
from swayshell.manifest import MODULE_MAX_PACKAGES

# (component the progress window needs, its title), as task_runner reads it.
WINDOW_ACTIONS = {"install": (None, "modules_manager.packages_title")}


class Refused(Exception):
    """Nothing is installed; the message is the sentence that says why."""


def install_command(names):
    """The pkexec command that installs all of `names` from the official repositories, or Refused."""
    context = maintenance.package_context(True)
    if not context:
        raise Refused(t("startmenu.official_packages_unavailable"))
    blocked = [name for name in names if not maintenance.valid_package(name, context[0], True)]
    if blocked:
        raise Refused(t("modules_manager.packages_blocked", packages=", ".join(blocked)))
    available = maintenance.package_names(context, True, names)
    missing = [name for name in names if name not in available]
    if missing:
        # An empty answer is also what a failed query gives: the sentence says both.
        raise Refused(t("modules_manager.packages_not_found", packages=", ".join(missing)))
    args = maintenance.package_command(context, True, names, available, assume_yes=True)
    # sudo cannot ask for a password without a terminal; Polkit asks in its own window.
    if not args or args[:2] != [maintenance.SUDO, "--"] or not maintenance.available(maintenance.PKEXEC):
        raise Refused(t("modules_manager.packages_refused", packages=", ".join(names)))
    return [maintenance.PKEXEC, *args[2:]]


def refuse(sentence):
    print(sentence)
    task_progress.note(sentence)
    return 1


def install(value):
    names = value.split()
    if not names or not all(maintenance.PACKAGE_NAME.fullmatch(name) for name in names):
        return 2
    # A manifest has this limit too, but one name may stand for two packages of this distribution.
    if len(names) > MODULE_MAX_PACKAGES:
        return refuse(t("modules_manager.packages_too_many", count=len(names), limit=MODULE_MAX_PACKAGES))
    # One installed meanwhile is not listed as available: asking for it would refuse the whole retry.
    wanted = [name for name in names if not system_information.package_installed(name)]
    args = None
    if wanted:
        task_progress.status(t("modules_manager.packages_installing", packages=", ".join(wanted)))
        try:
            args = install_command(wanted)
        except Refused as refusal:
            return refuse(str(refusal))
        print(t("startmenu.terminal_command", command=shlex.join(args)), flush=True)
    # A cancel would leave the root transaction writing to a closed pipe; the password dialog has its own.
    task_progress.update(task_progress.active(), cancellable=False)
    code = 0
    if args:
        with maintenance.interrupt_held():
            code = subprocess.run(args, check=False).returncode  # noqa: S603 - fixed program, validated names
    if code == 0:
        # So that the module appears at once, also when there was nothing left to install.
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
