"""JSON CLI bridge for the swayshell firewall window."""

import json
import os
from pathlib import Path
import re
import sys


LIB_DIR = Path(__file__).resolve().parents[2] / "lib"
if LIB_DIR.is_dir():
    sys.path.insert(0, str(LIB_DIR))

from swayshell.firewall import (
    BACKENDS, FirewallError, detect_binaries, perform_action, preview_action, read_activity, read_status,
)
from swayshell.i18n import t, using_language


# Control, bidirectional and invisible characters: the same ones Theme.plainText removes.
HIDDEN_CHARS_RE = re.compile(r"[\x00-\x1f\x7f-\x9f\u00ad\u061c\u200b-\u200f\u2028-\u202e\u2060-\u206f\ufeff]")


def _main(arguments, **options):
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
            )
        if not arguments or arguments[0] == "status":
            return read_status(privileged=False, **options)
        if arguments[0] == "status-auth":
            return read_status(privileged=True, **options)
        return perform_action(arguments[0], arguments[1:], **options)
    except FirewallError as error:
        return {"ok": False, "messageKey": str(error)}
    except Exception:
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


def terminal_main(arguments):
    if len(arguments) < 2 or not sys.stdin.isatty() or os.geteuid() == 0:
        return 2
    language, *action = arguments
    binaries = detect_binaries()
    # This helper already runs in a terminal outside the hardened service.
    # Keep the controlling terminal available to pkexec's text agent.
    binaries["systemd_run"] = ""
    result = main(action, binaries=binaries)
    with using_language(language):
        if result.get("messageKey"):
            print(t(result["messageKey"]))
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
    print(json.dumps(main(sys.argv[1:])))
