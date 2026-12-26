"""JSON CLI bridge for the swayshell firewall window."""

import json
import os
import re
import sys
from pathlib import Path

LIB_DIR = Path(__file__).resolve().parents[2] / "lib"
if LIB_DIR.is_dir():
    sys.path.insert(0, str(LIB_DIR))

from swayshell.firewall import (  # noqa: E402 - lib goes on sys.path first
    BACKENDS,
    FIREWALLD_RULE_ACTIONS,
    FirewallError,
    detect_backend,
    detect_binaries,
    perform_action,
    preview_action,
    read_activity,
    read_status,
)
from swayshell.firewalld_dbus import ERROR_MESSAGES  # noqa: E402 - lib goes on sys.path first
from swayshell.i18n import LANGUAGES, t, using_language  # noqa: E402 - lib goes on sys.path first

# What the terminal helper may run, never a preview or a passive read:
# action -> (fewest, most) arguments after the action, not counting the scope flag.
# Keep in step with the argument builders of shell/core/FirewallService.qml (scopeArgs to
# actionArgs): tests/unit/test_firewall.py compares both.
TERMINAL_ACTIONS = {
    "status-auth": (0, 0), "set-enabled": (1, 1), "set-zone": (1, 1), "set-interface": (2, 2),
    "set-policy": (2, 2), "add-port": (2, 3), "remove-port": (2, 2), "add-service": (1, 2),
    "remove-service": (2, 2), "remove-rule": (3, 3), "save-permanent": (0, 0),
}
# The actions that may end with one scope flag.
SCOPED_ACTIONS = (*FIREWALLD_RULE_ACTIONS, "set-interface")
SCOPE_FLAGS = ("--runtime", "--permanent")
# The two backends, by the order of BACKENDS: the one with zones and the one without them.
ZONES_BACKEND, PLAIN_BACKEND = BACKENDS
# What only one backend offers; the window sends the rest to both (without zone or scope to the plain one).
ZONES_ONLY_ACTIONS = ("set-zone", "set-interface", "remove-port", "remove-service", "save-permanent")
PLAIN_ONLY_ACTIONS = ("set-policy", "remove-rule")


# Control, bidirectional and invisible characters: the same ones Theme.plainText removes.
HIDDEN_CHARS_RE = re.compile(r"[\x00-\x1f\x7f-\x9f\u00ad\u061c\u200b-\u200f\u2028-\u202e\u2060-\u206f\ufeff]")


def _main(arguments, **options):
    # Only a change takes the backend the caller already detected; reading ignores it.
    backend = options.pop("backend", None)
    try:
        if os.geteuid() == 0:
            return {"ok": False, "messageKey": "firewall.root_unsupported"}
        if arguments and arguments[0] in ("connections", "logs"):
            if len(arguments) != 1:
                return {"ok": False, "messageKey": "firewall.action_failed"}
            return read_activity(arguments[0], **options)
        if arguments and arguments[0] == "preview":
            # Read-only: shows the exact command or D-Bus call of an action. Nothing runs.
            if len(arguments) < 4 or arguments[1] not in BACKENDS:
                return {"ok": False, "messageKey": "firewall.action_invalid"}
            return preview_action(
                arguments[3], arguments[4:], backend=arguments[1], default_zone=arguments[2],
                binaries=options.get("binaries"), env=options.get("env"),
                dbus_client=options.get("dbus_client"), runner=options.get("runner"),
            )
        if not arguments or arguments[0] == "status":
            return read_status(privileged=False, **options)
        if arguments[0] == "status-auth":
            return read_status(privileged=True, **options)
        return perform_action(arguments[0], arguments[1:], backend=backend, **options)
    except FirewallError as error:
        return {"ok": False, "messageKey": str(error)}
    except Exception:  # noqa: BLE001 - whatever breaks becomes a message key, never a traceback in the terminal
        # A change that broke here may already have been made: it is not a plain failure.
        reading = not arguments or arguments[0] in ("status", "status-auth", "connections", "logs", "preview")
        return {"ok": False, "messageKey": "firewall.action_failed" if reading else "firewall.change_uncertain"}


def main(arguments, **options):
    result = _main(arguments, **options)
    if arguments and arguments[0] in ("connections", "logs") and result.get("ok") is False:
        kind = arguments[0]
        result.update({kind: [], kind + "MessageKey": result["messageKey"]})
        if kind == "connections":
            result["connectionsTruncated"] = False
    return result


def _arguments_fit(action, backend=""):
    """True when `action` is one the terminal may run, with a valid number of arguments.

    Once the backend is known, also only what the window sends to it: the actions of the other
    backend are refused, firewalld needs the final scope flag of the actions that have one and the
    backend without zones takes neither a zone nor a scope flag.
    """
    if not action or action[0] not in TERMINAL_ACTIONS:
        return False
    name, *values = action
    scoped = name in SCOPED_ACTIONS and bool(values) and values[-1] in SCOPE_FLAGS
    if scoped:
        values.pop()
    fewest, most = TERMINAL_ACTIONS[name]
    if not fewest <= len(values) <= most or any(value.startswith("-") for value in values):
        return False
    # The firewall is only ever switched on.
    if name == "set-enabled" and values != ["on"]:
        return False
    if backend == ZONES_BACKEND:
        return name not in PLAIN_ONLY_ACTIONS and (scoped or name not in SCOPED_ACTIONS)
    if backend == PLAIN_BACKEND:
        return name not in ZONES_ONLY_ACTIONS and not scoped and len(values) == fewest
    return True


def _split_detail(result):
    """The failure detail as (second cause key, what the command said); either may be empty."""
    detail = result.get("detail") or ""
    cause, _, said = detail.partition(": ")
    # Only a key of the catalog is a cause; anything else that starts like one is what the command said.
    if not (cause.startswith("firewall.") and t(cause, default="")):
        cause, said = "", detail
    elif cause == result.get("messageKey"):
        cause = ""
    # The D-Bus texts are fixed English ones that the translated message already covers.
    said = "; ".join(part for part in said.split("; ") if part not in ERROR_MESSAGES.values())
    return cause, said


def _error_lines(result):
    """Why it failed, beyond its message: a second cause (translated) and what the command said."""
    cause, said = _split_detail(result)
    return [*([t(cause)] if cause else []), *([said] if said else [])]


def window_result(result):
    """The result for the window: `detail` is only what the command said, the cause is apart.

    The window translates `causeKey` itself; the terminal prints the same two parts.
    """
    if result.get("ok") is False and "detail" in result:
        cause, said = _split_detail(result)
        result = {**result, "detail": said, "causeKey": cause}
    return result


def terminal_main(arguments):
    """Run one action in a terminal so the Polkit text agent can ask for the password there.

    `<language> <action> <arguments...>`; the language, the action and its argument count are
    checked before anything else. Nothing is elevated here: the commands go through pkexec.
    """
    if len(arguments) < 2 or not sys.stdin.isatty() or os.geteuid() == 0:
        return 2
    language, *action = arguments
    if language not in LANGUAGES or not _arguments_fit(action):
        with using_language(language):
            print(t("firewall.action_invalid"))
        return 2
    binaries = detect_binaries()
    # This helper already runs in a terminal outside the hardened service.
    # Keep the controlling terminal available to pkexec's text agent.
    binaries["systemd_run"] = ""
    # A change must also be one that the window sends to this backend. Without a backend the
    # change itself says so; the reading of the rules needs no check.
    options = {"binaries": binaries}
    if action != ["status-auth"]:
        # Detected once: the one that checks the change is the one that runs it.
        backend = detect_backend(binaries)
        if backend in BACKENDS and not _arguments_fit(action, backend):
            with using_language(language):
                print(t("firewall.action_invalid"))
            return 2
        options["backend"] = backend
    result = main(action, **options)
    # Rules that were asked for and could not be read are a failure, not an empty success.
    if action == ["status-auth"] and result.get("ok") and not result.get("rulesLoaded"):
        key = "backend_unsupported" if result.get("backend") == "none" else "rules_unavailable"
        result = {**result, "ok": False, "messageKey": "firewall." + key}
    with using_language(language):
        if result.get("messageKey"):
            # A refusal that names a zone (already validated as a zone name) fills the {zone} of its message.
            print(t(result["messageKey"], zone=str(result.get("messageZone") or "")))
        if not result.get("ok"):
            for line in _error_lines(result):
                print(line)
        state = result.get("bootState")
        if action[:1] == ["set-enabled"] and state:
            # Literal keys: the catalog coverage test reads them.
            if state not in ("enabled", "conf_disabled"):
                unit = result["backend"]
                masked = (t("firewall.boot_masked_firewalld", unit=unit)
                          if unit == "firewalld" and not result.get("active")
                          else t("firewall.boot_masked", unit=unit))
                runtime = (t("firewall.boot_masked_runtime_firewalld", unit=unit)
                           if not result.get("active") else t("firewall.boot_unknown"))
                print({"disabled": t("firewall.boot_disabled", unit=unit), "masked": masked,
                       "masked_runtime": runtime}.get(state, t("firewall.boot_unknown")))
            if state == "conf_disabled" or result.get("bootConfOff"):
                print(t("firewall.boot_conf_disabled"))
        if action == ["status-auth"] and result.get("rulesLoaded"):
            # The same entries as the panel: the running ones plus the ones that are only saved.
            saved = [rule for rule in result.get("permanentRules", []) if not rule.get("runtime")]
            rules = [*result.get("rules", []), *saved]
            for rule in rules:
                fields = (HIDDEN_CHARS_RE.sub("", rule.get(key, ""))
                          for key in ("zone", "target", "action", "direction", "from", "comment"))
                zone, *rest = fields
                print(" · ".join(value for value in (
                    zone, t("firewall.kind_" + rule["kind"]), *rest,
                    t("firewall.permanent_only") if rule.get("runtime") is False else "",
                    t("firewall.unrecognized") if rule.get("unrecognized") else "",
                    t("firewall.truncated") if rule.get("truncated") else "",
                ) if value))
            if any(rule.get("unrecognized") or rule.get("truncated") for rule in rules):
                print(t("firewall.rules_incomplete_terminal"))
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    if sys.argv[1:2] == ["--terminal"]:
        sys.exit(terminal_main(sys.argv[2:]))
    print(json.dumps(window_result(main(sys.argv[1:]))))
