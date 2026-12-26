"""JSON CLI bridge for the swayshell SELinux views: summary, booleans, file contexts, ports and alerts."""

import json
import os
import sys
from pathlib import Path

LIB_DIR = Path(__file__).resolve().parents[2] / "lib"
if LIB_DIR.is_dir():
    sys.path.insert(0, str(LIB_DIR))

from swayshell.i18n import LANGUAGES, t, using_language  # noqa: E402 - lib goes on sys.path first
from swayshell.selinux import (  # noqa: E402 - lib goes on sys.path first
    SelinuxError,
    apply_alert_fix,
    check_label,
    decode_local_ports,
    detect_binaries,
    error_key,
    list_alerts,
    list_file_rules,
    list_local_booleans,
    list_local_ports,
    list_permissive,
    list_policy_ports,
    preview_alert_fix,
    preview_boolean,
    preview_context,
    preview_list_local_booleans,
    preview_list_local_ports,
    preview_list_permissive,
    preview_list_policy_ports,
    preview_port,
    preview_relabel,
    preview_remove_context,
    preview_remove_port,
    preview_set_enforcing,
    read_booleans,
    read_summary,
    relabel,
    remove_context,
    remove_port,
    set_boolean,
    set_context,
    set_enforcing,
    set_port,
)

# `alerts` runs `sealert` as the user, only when asked.
READERS = {"summary": read_summary, "booleans": read_booleans, "alerts": list_alerts}
# `<action> <name> <on|off> <session|permanent>`: the change of a boolean.
BOOLEAN_ACTIONS = {"preview-boolean": preview_boolean, "set-boolean": set_boolean}
# action -> (function, the numbers of arguments accepted after the action).
#   preview-apply-alert-fix / apply-alert-fix  <true|false: the alert carries a label rule> <suggestion>
#                                              [<local rules JSON> <policy rules JSON>] (a port suggestion)
#   preview-set-enforcing / set-enforcing      (no arguments: the only change of mode, to enforcing)
ALERT_ACTIONS = {
    "preview-apply-alert-fix": (preview_alert_fix, (2, 4)),
    "apply-alert-fix": (apply_alert_fix, (2, 4)),
    "preview-set-enforcing": (preview_set_enforcing, (0,)),
    "set-enforcing": (set_enforcing, (0,)),
}
# action -> (function, fewest arguments after the action, most arguments after the action).
#   preview-context / set-context            <pattern> <type> [<path to relabel>]
#   preview-port / set-port                  <tcp|udp> <port or range> <type>
#                                            [<local rules JSON> <policy rules JSON>]
#   preview-relabel / relabel                <path> <recursive|single>
#   preview-remove-context / remove-context  <pattern>
#   preview-remove-port / remove-port        <tcp|udp> <port or range> [<local rules JSON>]
#   preview-list-local-ports / list-local-ports   (no arguments)
#   preview-list-policy-ports / list-policy-ports (no arguments)
#   preview-list-permissive / list-permissive     (no arguments)
#   preview-list-local-booleans / list-local-booleans (no arguments)
#   list-file-rules                          (no arguments)
#   check-label                              <path>
# The preview ones show the exact commands and run nothing with privileges; the others ask Polkit.
# `list-local-ports`, `list-policy-ports`, `list-permissive` and `list-local-booleans` are the only
# reads that ask Polkit (the policy store is root-only): the rules of the first two come back as the
# JSON arguments of the port actions, checked by `decode_local_ports` (removing takes the local ones;
# adding takes both, the policy ones at least those that share a port with the new one, which the
# interface cuts to 256).
# The preflight refuses a change without them. The domains of `list-permissive` and the names of
# `list-local-booleans` are only shown.
# `list-file-rules` (the file `file_contexts.local`) and `check-label` (`matchpathcon`) read as the
# user, with no privilege and no preview, and never change anything.
CONTEXT_ACTIONS = {
    "preview-context": (preview_context, 2, 3),
    "set-context": (set_context, 2, 3),
    "preview-port": (preview_port, 3, 5),
    "set-port": (set_port, 3, 5),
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
    "preview-list-permissive": (preview_list_permissive, 0, 0),
    "list-permissive": (list_permissive, 0, 0),
    "preview-list-local-booleans": (preview_list_local_booleans, 0, 0),
    "list-local-booleans": (list_local_booleans, 0, 0),
    "list-file-rules": (list_file_rules, 0, 0),
    "check-label": (check_label, 1, 1),
}
# The actions whose optional arguments are JSON of port rules: the position (arguments after the
# action) where they start and the keyword of each one, in order.
PORT_LISTS_ACTIONS = {
    "preview-port": (3, ("local_ports", "policy_ports")),
    "set-port": (3, ("local_ports", "policy_ports")),
    "preview-remove-port": (2, ("local_ports",)),
    "remove-port": (2, ("local_ports",)),
    "preview-apply-alert-fix": (2, ("local_ports", "policy_ports")),
    "apply-alert-fix": (2, ("local_ports", "policy_ports")),
}
# What the terminal helper may run: only the changes, never a preview or a read.
TERMINAL_ACTIONS = ("set-boolean", "set-context", "set-port", "relabel", "remove-context", "remove-port")


def _call_with_port_lists(function, arguments, options):
    """Run a context, port, relabel or alert action; the JSON port rules are decoded first."""
    positional, keywords = list(arguments[1:]), dict(options)
    start, names = PORT_LISTS_ACTIONS.get(arguments[0], (len(positional), ()))
    for name, text in zip(names, positional[start:]):
        keywords[name] = decode_local_ports(text)
    return function(*positional[:start], **keywords)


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
        elif arguments and arguments[0] in ALERT_ACTIONS and len(arguments) - 1 in ALERT_ACTIONS[arguments[0]][1]:
            result = _call_with_port_lists(ALERT_ACTIONS[arguments[0]][0], arguments, options)
        elif _context_arguments_fit(arguments):
            result = _call_with_port_lists(CONTEXT_ACTIONS[arguments[0]][0], arguments, options)
        else:
            return {"ok": False, "messageKey": "selinux.action_invalid"}
        if isinstance(result, dict) and result.get("ok") is False:
            result["messageKey"] = error_key(result.get("messageKey"))
        return result
    except SelinuxError as error:
        return {"ok": False, "messageKey": error_key(str(error))}
    except Exception:  # noqa: BLE001 - whatever breaks, the shell gets a closed key and no detail.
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
