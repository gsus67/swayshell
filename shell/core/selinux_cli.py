"""JSON CLI bridge for the swayshell SELinux views: summary, booleans and the change of one boolean."""

import json
import os
from pathlib import Path
import sys


LIB_DIR = Path(__file__).resolve().parents[2] / "lib"
if LIB_DIR.is_dir():
    sys.path.insert(0, str(LIB_DIR))

from swayshell.i18n import LANGUAGES, t, using_language
from swayshell.selinux import (
    SelinuxError, detect_binaries, error_key, preview_boolean, read_booleans, read_summary, set_boolean,
)

READERS = {"summary": read_summary, "booleans": read_booleans}
# `<action> <name> <on|off> <session|permanent>`: the only write this bridge has. The mode is never touched.
BOOLEAN_ACTIONS = {"preview-boolean": preview_boolean, "set-boolean": set_boolean}


def main(arguments, **options):
    try:
        if (options.get("euid") or os.geteuid)() == 0:
            return {"ok": False, "messageKey": "selinux.root_unsupported"}
        if len(arguments) == 1 and arguments[0] in READERS:
            result = READERS[arguments[0]](**options)
        elif len(arguments) == 4 and arguments[0] in BOOLEAN_ACTIONS:
            result = BOOLEAN_ACTIONS[arguments[0]](*arguments[1:], **options)
        else:
            return {"ok": False, "messageKey": "selinux.action_invalid"}
        if isinstance(result, dict) and result.get("ok") is False:
            result["messageKey"] = error_key(result.get("messageKey"))
        return result
    except SelinuxError as error:
        return {"ok": False, "messageKey": error_key(str(error))}
    except Exception:
        return {"ok": False, "messageKey": "selinux.read_failed"}


def terminal_main(arguments):
    """Run `set-boolean` in a terminal so the Polkit text agent can ask for the password there."""
    if len(arguments) != 5 or arguments[1] != "set-boolean" or not sys.stdin.isatty() or os.geteuid() == 0:
        return 2
    language, *action = arguments
    if language not in LANGUAGES:
        return 2
    # This helper already runs in a terminal outside the hardened service: no systemd-run, so the
    # controlling terminal stays available to the text agent of pkexec.
    binaries = {**detect_binaries(), "systemd_run": ""}
    result = main(action, binaries=binaries)
    with using_language(language):
        if result.get("command"):
            print(result["command"])
        if result.get("messageKey"):
            print(t(result["messageKey"]))
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    if sys.argv[1:2] == ["--terminal"]:
        sys.exit(terminal_main(sys.argv[2:]))
    print(json.dumps(main(sys.argv[1:])))
