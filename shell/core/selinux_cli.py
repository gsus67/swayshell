"""JSON CLI bridge for the swayshell SELinux views: summary, booleans, file contexts, ports and alerts."""

import json
import os
from pathlib import Path
import sys


LIB_DIR = Path(__file__).resolve().parents[2] / "lib"
if LIB_DIR.is_dir():
    sys.path.insert(0, str(LIB_DIR))

from swayshell.i18n import LANGUAGES, t, using_language
from swayshell.selinux import (
    SelinuxError, apply_alert_fix, check_label, decode_local_ports, detect_binaries, error_key, list_alerts,
    list_file_rules, list_local_ports, list_policy_ports, preview_alert_fix, preview_boolean, preview_context,
    preview_list_local_ports, preview_list_policy_ports, preview_port, preview_relabel, preview_remove_context,
    preview_remove_port, preview_set_enforcing, read_booleans, read_summary, relabel, remove_context,
    remove_port, set_boolean, set_context, set_enforcing, set_port,
)

# `alerts` runs `sealert` as the user, only when asked.
READERS = {"summary": read_summary, "booleans": read_booleans, "alerts": list_alerts}
# `<action> <name> <on|off> <session|permanent>`: the change of a boolean.
BOOLEAN_ACTIONS = {"preview-boolean": preview_boolean, "set-boolean": set_boolean}
# action -> (function, exact number of arguments after the action).
#   preview-apply-alert-fix / apply-alert-fix  <true|false: the alert carries a label rule> <suggestion>
#   preview-set-enforcing / set-enforcing      (no arguments: the only change of mode, to enforcing)
ALERT_ACTIONS = {
    "preview-apply-alert-fix": (preview_alert_fix, 2),
    "apply-alert-fix": (apply_alert_fix, 2),
    "preview-set-enforcing": (preview_set_enforcing, 0),
    "set-enforcing": (set_enforcing, 0),
}
# action -> (function, fewest arguments after the action, most arguments after the action).
#   preview-context / set-context            <pattern> <type> [<path to relabel>]
#   preview-port / set-port                  <tcp|udp> <port or range> <type> [<local rules JSON>]
#   preview-relabel / relabel                <path> <recursive|single>
#   preview-remove-context / remove-context  <pattern>
#   preview-remove-port / remove-port        <tcp|udp> <port or range> [<local rules JSON>]
#   preview-list-local-ports / list-local-ports   (no arguments)
#   preview-list-policy-ports / list-policy-ports (no arguments)
#   list-file-rules                          (no arguments)
#   check-label                              <path>
# The preview ones show the exact commands and run nothing with privileges; the others ask Polkit.
# `list-local-ports` and `list-policy-ports` are the only reads that ask Polkit (the policy store is
# root-only): `list-local-ports` rules come back as the optional JSON argument of the port actions,
# checked by `decode_local_ports`; the ones of `list-policy-ports` are only shown. `list-file-rules`
# (the file `file_contexts.local`) and `check-label` (`matchpathcon`) read as the user, with no
# privilege and no preview, and never change anything.
CONTEXT_ACTIONS = {
    "preview-context": (preview_context, 2, 3),
    "set-context": (set_context, 2, 3),
    "preview-port": (preview_port, 3, 4),
    "set-port": (set_port, 3, 4),
    "preview-relabel": (preview_relabel, 2, 2),
    "relabel": (relabel, 2, 2),
    "preview-remove-context": (preview_remove_context, 1, 1),
    "remove-context": (remove_context, 1, 1),
    "preview-remove-port": (preview_remove_port, 2, 3),
    "remove-port": (remove_port, 2, 3),
    "preview-list-local-ports": (preview_list_local_ports, 0, 0),
    "list-local-ports": (list_local_ports, 0, 0),
    "preview-list-policy-ports": (preview_list_policy_ports, 0, 0),
    "list-policy-ports": (list_policy_ports, 0, 0),
    "list-file-rules": (list_file_rules, 0, 0),
    "check-label": (check_label, 1, 1),
}
# The actions whose last optional argument is the JSON of the local port rules, and the position
# (arguments after the action) from which it is that argument.
LOCAL_PORTS_ACTIONS = {"preview-port": 3, "set-port": 3, "preview-remove-port": 2, "remove-port": 2}
# What the terminal helper may run: only the changes, never a preview or a read.
TERMINAL_ACTIONS = ("set-boolean", "set-context", "set-port", "relabel", "remove-context", "remove-port")


def _call_context_action(arguments, options):
    """Run a context, port or relabel action; the optional JSON of the port actions is decoded first."""
    function, positional = CONTEXT_ACTIONS[arguments[0]][0], list(arguments[1:])
    keywords = dict(options)
    if len(positional) > LOCAL_PORTS_ACTIONS.get(arguments[0], len(positional) + 1):
        keywords["local_ports"] = decode_local_ports(positional.pop())
    return function(*positional, **keywords)


def _context_arguments_fit(arguments):
    """True when `arguments` is a known context, port or relabel action with a valid argument count."""
    entry = CONTEXT_ACTIONS.get(arguments[0]) if arguments else None
    return entry is not None and entry[1] <= len(arguments) - 1 <= entry[2]


def _arguments_fit(arguments):
    if arguments and arguments[0] in BOOLEAN_ACTIONS:
        return len(arguments) == 4
    return _context_arguments_fit(arguments)


def main(arguments, **options):
    try:
        if (options.get("euid") or os.geteuid)() == 0:
            return {"ok": False, "messageKey": "selinux.root_unsupported"}
        if len(arguments) == 1 and arguments[0] in READERS:
            result = READERS[arguments[0]](**options)
        elif len(arguments) == 4 and arguments[0] in BOOLEAN_ACTIONS:
            result = BOOLEAN_ACTIONS[arguments[0]](*arguments[1:], **options)
        elif arguments and arguments[0] in ALERT_ACTIONS and len(arguments) - 1 == ALERT_ACTIONS[arguments[0]][1]:
            result = ALERT_ACTIONS[arguments[0]][0](*arguments[1:], **options)
        elif _context_arguments_fit(arguments):
            result = _call_context_action(arguments, options)
        else:
            return {"ok": False, "messageKey": "selinux.action_invalid"}
        if isinstance(result, dict) and result.get("ok") is False:
            result["messageKey"] = error_key(result.get("messageKey"))
        return result
    except SelinuxError as error:
        return {"ok": False, "messageKey": error_key(str(error))}
    except Exception:
        # A change that broke here may already have been made: it is not a failed read.
        changing = bool(arguments) and arguments[0] in (*TERMINAL_ACTIONS, "apply-alert-fix", "set-enforcing")
        return {"ok": False, "messageKey": "selinux.interrupted" if changing else "selinux.read_failed"}


def terminal_main(arguments):
    """Run one change in a terminal so the Polkit text agent can ask for the password there.

    `<language> <action> <arguments...>`; the language, the action and its argument count are
    checked before anything else. Nothing is elevated here: the commands go through pkexec.
    """
    if len(arguments) < 2 or not sys.stdin.isatty() or os.geteuid() == 0:
        return 2
    language, *action = arguments
    if language not in LANGUAGES or action[0] not in TERMINAL_ACTIONS or not _arguments_fit(action):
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
