"""SELinux backend: status summary, boolean list, the validated changes (booleans, file contexts,
port labels, relabeling and the return to enforcing) and the denial alerts.

Only the closed list of official binaries (`sestatus`, `getenforce`, `getsebool`, `setsebool`,
`semanage`, `restorecon`, `matchpathcon`, `sealert`, `setenforce`, `pkexec` and `systemd-run`) is
used, found by absolute path (never through PATH). The one addition is `systemctl --user stop`,
whose absolute path `privileged_unit` holds: it only stops the transient unit of a command of this
module that was cut off: it passed its deadline or its output limit, or a signal or a read error
ended its client. `matchpathcon` (the label of a path against the policy) and `sealert` (the alerts,
only when asked) only read. Every command runs without a shell, with a fixed argv, a timeout, a
minimal `LC_ALL=C` environment (the unit transport and its stop also get the user bus variables) and
bounded output. Nothing runs on import. The only changes
this module can build are `setsebool [-P] <name> <on|off>` for a boolean that `getsebool -a` lists,
`semanage fcontext -a|-d`, `semanage port -a|-d`, `restorecon [-R]` and the change from permissive
to enforcing mode, through pure validators and builders with no input or output; there is no way to
switch to permissive or disabled mode, so it never disables SELinux.
The text of `sealert` is only parsed (`selinux_alerts`): a suggestion is rebuilt from its typed
fields, never run as written. Parsing and validation are strict: whatever does not match the
expected grammar is rejected instead of guessed (nothing is normalised, and no regular
expression decides a permission: closed lists and path components do). The checks that need to
observe the system (symbolic links, local rules, mounts, mode) live in the separate
`selinux_preflight` module. The validated argv is what the preview shows; when `systemd-run`
exists the same argv is only carried inside a transient user unit (the service has
NoNewPrivileges, which blocks the setuid `pkexec`), so the executed command is exactly the
previewed one after `--`.
"""

import contextlib
import json
import os
import pwd
import re
import selectors
import shlex
import subprocess
import time
from dataclasses import dataclass

from swayshell import privileged_unit
from swayshell.child_process import die_with_parent

SESTATUS_PATHS = ("/usr/sbin/sestatus", "/usr/bin/sestatus")
GETENFORCE_PATHS = ("/usr/sbin/getenforce", "/usr/bin/getenforce")
GETSEBOOL_PATHS = ("/usr/sbin/getsebool", "/usr/bin/getsebool")
SETSEBOOL_PATHS = ("/usr/sbin/setsebool", "/usr/bin/setsebool")
SEMANAGE_PATHS = ("/usr/sbin/semanage", "/usr/bin/semanage")
RESTORECON_PATHS = ("/usr/sbin/restorecon", "/usr/bin/restorecon")
MATCHPATHCON_PATHS = ("/usr/sbin/matchpathcon", "/usr/bin/matchpathcon")
SETENFORCE_PATHS = ("/usr/sbin/setenforce", "/usr/bin/setenforce")
SEALERT_PATHS = ("/usr/bin/sealert",)
PKEXEC_PATHS = ("/usr/bin/pkexec",)
SYSTEMD_RUN_PATHS = ("/usr/bin/systemd-run",)
BINARY_PATHS = {
    "sealert": SEALERT_PATHS,
    "setenforce": SETENFORCE_PATHS,
    "sestatus": SESTATUS_PATHS,
    "getenforce": GETENFORCE_PATHS,
    "getsebool": GETSEBOOL_PATHS,
    "setsebool": SETSEBOOL_PATHS,
    "semanage": SEMANAGE_PATHS,
    "restorecon": RESTORECON_PATHS,
    "matchpathcon": MATCHPATHCON_PATHS,
    "pkexec": PKEXEC_PATHS,
    "systemd_run": SYSTEMD_RUN_PATHS,
}
# The binaries the read-only summary reports (its JSON shape does not change with the write tools).
READ_BINARIES = ("sestatus", "getenforce", "getsebool")

TIMEOUT_SECONDS = 10
SESSION_TIMEOUT_SECONDS = 75
PERMANENT_TIMEOUT_SECONDS = 160
# `semanage` rebuilds part of the policy store (like a permanent boolean); `restorecon -R` walks a tree.
CONTEXT_TIMEOUT_SECONDS = PERMANENT_TIMEOUT_SECONDS
RELABEL_TIMEOUT_SECONDS = 300
# `sealert` asks the troubleshooting service to analyse its whole log.
ALERTS_TIMEOUT_SECONDS = 60
ALERTS_OUTPUT_LIMIT = 4 * 1024 * 1024  # the most its parser accepts (selinux_alerts.MAX_INPUT_CHARS)
# The Fedora package of `sealert`.
ALERTS_PACKAGE = "setroubleshoot-server"
OUTPUT_LIMIT = 256 * 1024
KILL_WAIT_SECONDS = 5
MAX_BOOLEANS = 2048
COMMAND_ENV = {"LC_ALL": "C", "LANG": "C"}
# What the `systemd-run --user` client itself needs to reach the user's bus.
BUS_ENV_KEYS = ("XDG_RUNTIME_DIR", "DBUS_SESSION_BUS_ADDRESS")
# Session variables the transient unit needs so the Polkit agent finds the user's session.
SESSION_ENV_KEYS = (
    "DISPLAY", "WAYLAND_DISPLAY", "XAUTHORITY", "XDG_RUNTIME_DIR", "DBUS_SESSION_BUS_ADDRESS",
    "XDG_SESSION_ID", "XDG_SESSION_TYPE", "XDG_CURRENT_DESKTOP", "SWAYSOCK",
)

MODES = ("enforcing", "permissive", "disabled")
GETENFORCE_MODES = {"Enforcing": "enforcing", "Permissive": "permissive", "Disabled": "disabled"}
SESTATUS_KEYS = ("SELinux status", "Loaded policy name", "Current mode", "Mode from config file")

BOOLEAN_LINE_RE = re.compile(r"([A-Za-z][A-Za-z0-9_]{0,127}) --> (on|off)", re.ASCII)
SESTATUS_LINE_RE = re.compile(r"([A-Za-z][A-Za-z ]{0,62}[A-Za-z]):[ \t]+([ -~]{1,128})", re.ASCII)
BOOLEAN_NAME_RE = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,127}", re.ASCII)
BOOLEAN_VALUES = ("on", "off")
# The booleans whose `on` needs its own warning: name -> (warning key, may be saved with -P).
# Criterion of this closed list (it only grows through a reviewed change): a boolean is delicate when
# turning it on affects the whole system, not one service, in one of four ways: it takes away the
# way back (`secure_mode_*`), it breaks programs the owner relies on (`deny_execmem`, `deny_ptrace`,
# `secure_mode`), it relaxes a protection every program shares (kernel modules, executable memory,
# the low memory range below vm.mmap_min_addr) or it relaxes the confinement of login sessions
# (`ssh_sysadm_login`, `xdm_sysadm_login`). The booleans of one service (`httpd_*`, `samba_*`...) are
# not listed: the page already shows what each one does.
# Saving is refused where the boot itself would be left without a way back (no policy load, so no
# booleans and no mode change) or without drivers (no kernel modules).
DELICATE_BOOLEANS = {
    "secure_mode_policyload": ("selinux.warn.policyload", False),
    "secure_mode_insmod": ("selinux.warn.insmod", False),
    "secure_mode": ("selinux.warn.secure_mode", True),
    "deny_execmem": ("selinux.warn.deny_execmem", True),
    "domain_kernel_load_modules": ("selinux.warn.kernel_modules", True),
    "selinuxuser_execheap": ("selinux.warn.exec_heap", True),
    "selinuxuser_execmod": ("selinux.warn.exec_memory", True),
    "selinuxuser_execstack": ("selinux.warn.exec_memory", True),
    "deny_ptrace": ("selinux.warn.ptrace", True),
    "mmap_low_allowed": ("selinux.warn.mmap_low", True),
    "ssh_sysadm_login": ("selinux.warn.ssh_sysadm_login", True),
    "xdm_sysadm_login": ("selinux.warn.xdm_sysadm_login", True),
}
# The only warnings a preview may carry (the QML service accepts the same shape).
WARNING_KEYS = frozenset(key for key, _ in DELICATE_BOOLEANS.values())
POLICY_NAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}", re.ASCII)
LOCAL_TYPE_RE = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,127}", re.ASCII)

# The closed lists the grammar of docs/DISENO-SELINUX-FIREWALL.md (2.4.1) authorises from. A type
# that merely ends in `_t`, or that exists in the policy, is not enough: it must be listed here, and
# the list only grows through a reviewed change.
FILE_CONTEXT_TYPES = (
    "httpd_sys_content_t", "httpd_sys_rw_content_t", "httpd_cache_t", "samba_share_t",
    "public_content_t", "public_content_rw_t", "user_home_t", "container_file_t", "virt_image_t",
)
PORT_TYPES = ("ssh_port_t", "http_port_t", "dns_port_t", "smtp_port_t", "vnc_port_t", "syncthing_port_t")
# No type of FILE_CONTEXT_TYPES may cover a whole home of /home or anything hidden in one: the
# `restorecon -R` that follows would replace ssh_home_t and gpg_secret_t (or let a service in).
PORT_PROTOCOLS = ("tcp", "udp")
# Roots a path must be strictly below, compared by components (never by text prefix).
ALLOWED_ROOTS = (("srv",), ("mnt",), ("media",), ("var", "www"), ("home",))
# Redundant guard only (never a substitute for ALLOWED_ROOTS): the first component of these is refused.
CRITICAL_FIRST_COMPONENTS = ("etc", "usr", "bin", "sbin", "lib", "lib64", "boot", "dev", "proc", "sys", "run")
FCONTEXT_SUFFIX = "(/.*)?"
PATH_MAX_LENGTH = 4096
COMPONENT_MAX_LENGTH = 255
COMPONENT_CHARACTERS = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789._@+-")
DIGITS = frozenset("0123456789")
PORT_MAX = 65535
# The port rules the interface hands back, the local ones and, to add a port, those of the policy
# (see `decode_local_ports`): bounded text and count. Each list travels as one command-line argument,
# which Linux limits to 128 KiB.
LOCAL_PORTS_ARGUMENT_LIMIT = 96 * 1024
MAX_LOCAL_PORTS = 1024
# The read-only lists: the rules of `file_contexts.local` (never handed back to an action), the ports
# of the whole policy (the ones that share a port with a new one are handed back to add it) and the
# label of one path. Every count and length is bounded; what does not fit in an answer is
# `selinux.output_too_large`, never a cut list.
MAX_FILE_RULES = 512
FILE_RULE_PATTERN_MAX = 512
CONTEXT_MAX_LENGTH = 256
MAX_POLICY_PORTS = 4096
# The permissive domains (`semanage permissive -l`): the two sections it prints and the grammar of a
# type name. A line of any other shape makes the whole list unreadable, never a shorter list.
MAX_PERMISSIVE_DOMAINS = 1024
PERMISSIVE_HEADINGS = {"Builtin Permissive Types": "builtin", "Customized Permissive Types": "custom"}
PERMISSIVE_NAME_RE = re.compile(r"[A-Za-z][A-Za-z0-9_.-]{0,127}", re.ASCII)
# The booleans with a saved change (`semanage boolean -l -C`): the header of its table and a row
# `name (current, default) description`. A line of any other shape makes the whole list unreadable.
LOCAL_BOOLEAN_HEADER_RE = re.compile(r"SELinux boolean\s+State\s+Default\s+Description", re.ASCII)
LOCAL_BOOLEAN_ROW_RE = re.compile(r"([A-Za-z][A-Za-z0-9_]{0,127})\s+\((?:on|off)\s*,\s*(?:on|off)\)"
                                  r"(?:\s+[^\x00-\x08\x0a-\x1f\x7f]*)?", re.ASCII)
LABEL_OUTPUT_LIMIT = 4096
LABEL_REASON_MAX = 128  # the longest reason (a system error) of `matchpathcon -V` that is accepted
CONTEXT_RE = re.compile(r"[A-Za-z0-9_:.,-]{1,256}", re.ASCII)
NO_CONTEXT = "<<none>>"  # what a rule that removes the label has as its context
RELABEL_SCOPES = ("recursive", "single")


class SelinuxError(ValueError):
    """Failure identified by an i18n message key."""


# The only keys an error may carry towards the interface (the QML service has the same list).
ERROR_KEYS = frozenset({
    "selinux.read_failed", "selinux.timeout", "selinux.output_too_large",
    "selinux.root_unsupported", "selinux.action_invalid", "selinux.unavailable",
    "selinux.boolean_invalid", "selinux.boolean_unknown", "selinux.privilege_unavailable",
    "selinux.apply_failed", "selinux.boolean_unchanged", "selinux.boolean_session_only",
    "selinux.path_invalid", "selinux.path_too_long", "selinux.type_invalid", "selinux.port_invalid",
    "selinux.home_type_refused",
    "selinux.home_scan_refused", "selinux.context_failed",
    "selinux.relabel_failed", "selinux.port_failed", "selinux.path_symlink",
    # The checks that observe the system (selinux_preflight.PREFLIGHT_KEYS is exactly these eight).
    "selinux.preflight.symlink", "selinux.preflight.path_missing", "selinux.preflight.conflict",
    "selinux.preflight.nested_mount", "selinux.preflight.rule_missing", "selinux.preflight.disabled",
    "selinux.preflight.read_failed", "selinux.preflight.ports_not_loaded",
    # The alerts, the fix of a suggestion and the return to enforcing.
    "selinux.alerts_missing", "selinux.alerts_unreadable", "selinux.alert_not_applicable",
    "selinux.enforcing_unchanged", "selinux.mode_failed",
    # A command cut off before it finished: like a time-out, what it did is unknown.
    "selinux.interrupted",
    # The list of permissive domains: a read that could not be made or understood is never "none".
    "selinux.permissive_read_failed",
    # The list of the booleans with a saved change: same rule as the permissive domains.
    "selinux.boolean_local_read_failed",
})
# A change that ends with one of these may have been made, or still be made.
UNCERTAIN_KEYS = ("selinux.timeout", "selinux.interrupted")
# What a finished change answers with (they are not errors, so error_key() never lets them through).
APPLIED_KEYS = frozenset({
    "selinux.boolean_applied", "selinux.context_applied", "selinux.context_relabeled",
    "selinux.context_removed", "selinux.context_removed_relabeled", "selinux.relabel_applied",
    "selinux.port_applied", "selinux.port_removed", "selinux.enforcing_applied",
})


def error_key(value):
    """`value` if it is one of ERROR_KEYS; anything else (unknown, not a string) is a read failure."""
    return value if isinstance(value, str) and value in ERROR_KEYS else "selinux.read_failed"


@dataclass(frozen=True)
class CommandResult:
    returncode: int
    stdout: str = ""
    truncated: bool = False
    timed_out: bool = False
    os_error: bool = False
    interrupted: bool = False  # it started, but a signal or a read error cut it off


def available(path):
    return os.path.isfile(path) and os.access(path, os.X_OK)


def first_executable(paths, exists=available):
    for candidate in paths:
        if exists(candidate):
            return candidate
    return ""


def detect_binaries(exists=available):
    """Absolute path of each official binary, or "" when absent. Runs only when called."""
    return {name: first_executable(paths, exists) for name, paths in BINARY_PATHS.items()}


def run_argv(argv, *, timeout=TIMEOUT_SECONDS, limit=OUTPUT_LIMIT, env=None, discard=False,
             partial=False):
    """Run a fixed argv without a shell, with a minimal environment, a deadline and bounded output.

    `partial` is for a list that can be read up to a point: past `limit` the command is still
    stopped and the result is still `truncated`, but it carries the first `limit` bytes in `stdout`
    for the caller to use only as the start of a longer output (never as the whole of it).

    `env` replaces the minimal `COMMAND_ENV`; only the wrapped privileged command passes one.
    `discard` is for a command whose output nobody reads (a relabel): it is still drained, so the
    pipe never fills, but it is neither kept nor limited, and a long output never kills the process
    half way. The deadline still applies.

    A command with the minimal environment is killed if this process is (`die_with_parent`).
    """
    try:
        process = subprocess.Popen(  # noqa: S603 - fixed absolute executables and list argv, no shell
            list(argv),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env=dict(COMMAND_ENV if env is None else env),
            shell=False,
            close_fds=True,
            preexec_fn=die_with_parent() if env is None else None,  # noqa: PLW1509 - see die_with_parent
        )
    except OSError:
        return CommandResult(-2, os_error=True)
    chunks, size = [], 0
    truncated = timed_out = False
    deadline = time.monotonic() + timeout
    try:
        with selectors.DefaultSelector() as selector:
            selector.register(process.stdout, selectors.EVENT_READ)
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    timed_out = True
                    break
                if not selector.select(remaining):
                    continue
                chunk = os.read(process.stdout.fileno(), 65536)
                if not chunk:
                    break
                if discard:
                    continue
                size += len(chunk)
                if size > limit:
                    truncated = True
                    chunks.append(chunk[:len(chunk) - (size - limit)])
                    break
                chunks.append(chunk)
        if not (timed_out or truncated):
            try:
                process.wait(timeout=max(deadline - time.monotonic(), 0.01))
            except subprocess.TimeoutExpired:
                timed_out = True
    except OSError:
        return CommandResult(-1, interrupted=True)
    finally:
        if process.poll() is None:
            # A privileged child may refuse the signal (PermissionError) or be gone already.
            with contextlib.suppress(OSError):
                process.kill()
        with contextlib.suppress(OSError):
            process.stdout.close()
        with contextlib.suppress(OSError, subprocess.TimeoutExpired):
            process.wait(timeout=KILL_WAIT_SECONDS)
    if timed_out or truncated:
        kept = b"".join(chunks).decode("utf-8", errors="replace") if truncated and partial else ""
        return CommandResult(-1, kept, truncated=truncated, timed_out=timed_out)
    if process.returncode < 0:  # ended by a signal: not a refusal, what it did is unknown
        return CommandResult(-1, interrupted=True)
    return CommandResult(process.returncode, b"".join(chunks).decode("utf-8", errors="replace"))


def _require_user(euid):
    """Refuse UID 0. `euid` is None (use the real one), an integer or a callable that returns one."""
    value = os.geteuid if euid is None else euid
    if (value() if callable(value) else value) == 0:
        raise SelinuxError("selinux.root_unsupported")


def _output(result):
    """The stdout of a finished command, or a SelinuxError that names why it cannot be trusted."""
    if result.timed_out:
        raise SelinuxError("selinux.timeout")
    if result.truncated:
        raise SelinuxError("selinux.output_too_large")
    if result.os_error or result.interrupted or result.returncode != 0:
        raise SelinuxError("selinux.read_failed")
    return result.stdout


def parse_getenforce(text):
    """The mode id for the exact output of getenforce, or "" for anything else."""
    return GETENFORCE_MODES.get(text.removesuffix("\n"), "")


def parse_sestatus(text):
    """Mode, policy and configured mode from the `key: value` lines of sestatus; unknown lines are ignored."""
    values = {}
    for line in text.split("\n"):
        match = SESTATUS_LINE_RE.fullmatch(line)
        if match and match[1] in SESTATUS_KEYS and match[1] not in values:
            values[match[1]] = match[2].strip()
    result = {"mode": "", "policy": "", "configMode": ""}
    if values.get("SELinux status") == "disabled":
        result["mode"] = "disabled"
    elif values.get("Current mode") in ("enforcing", "permissive"):
        result["mode"] = values["Current mode"]
    if result["mode"] != "disabled" and POLICY_NAME_RE.fullmatch(values.get("Loaded policy name", "")):
        result["policy"] = values["Loaded policy name"]
    if values.get("Mode from config file") in MODES:
        result["configMode"] = values["Mode from config file"]
    return result


def parse_booleans(text):
    """(sorted list of {name, value}, number of discarded lines) from getsebool -a.

    Only the exact `name --> on|off` form is accepted; a line with control characters, an invalid
    name, a different shape or a repeated name is discarded whole, never repaired.
    """
    found, skipped = {}, 0
    for line in text.split("\n"):
        if not line:
            continue
        match = BOOLEAN_LINE_RE.fullmatch(line)
        if not match or match[1] in found:
            skipped += 1
            continue
        found[match[1]] = match[2]
    return [{"name": name, "value": found[name]} for name in sorted(found)], skipped


def _empty_summary(present):
    return {"ok": True, "status": "unavailable", "mode": "unknown", "policy": "", "configMode": "",
            "binaries": present, "messageKey": ""}


def read_summary(*, binaries=None, run=None, euid=None):
    """SELinux mode, loaded policy and which official binaries exist. Read-only."""
    _require_user(euid)
    binaries = detect_binaries() if binaries is None else binaries
    run = run or run_argv
    present = {name: bool(binaries.get(name)) for name in READ_BINARIES}
    summary = _empty_summary(present)
    if not (present["getenforce"] or present["sestatus"]):
        summary["messageKey"] = "selinux.unavailable"
        return summary
    mode, detail, failure = "", {}, ""
    if present["getenforce"]:
        try:
            mode = parse_getenforce(_output(run([binaries["getenforce"]])))
        except SelinuxError as error:
            failure = str(error)
    if present["sestatus"] and mode != "disabled":
        try:
            detail = parse_sestatus(_output(run([binaries["sestatus"]])))
        except SelinuxError as error:
            failure = failure or str(error)
    mode = mode or detail.get("mode", "")
    if not mode:
        summary.update(ok=False, status="error", messageKey=failure or "selinux.read_failed")
        return summary
    summary.update(status="ok", mode=mode, policy=detail.get("policy", ""), configMode=detail.get("configMode", ""))
    return summary


def read_booleans(*, binaries=None, run=None, euid=None):
    """The booleans and their current on/off value from getsebool -a, sorted by name. Read-only.

    Persistence (permanent or modified) is not inferred: this command does not provide it.
    """
    _require_user(euid)
    binaries = detect_binaries() if binaries is None else binaries
    run = run or run_argv
    result = {"ok": True, "status": "unavailable", "booleans": [], "total": 0, "enabled": 0, "skipped": 0,
              "messageKey": ""}
    if not binaries.get("getsebool"):
        result["messageKey"] = "selinux.unavailable"
        return result
    try:
        text = _output(run([binaries["getsebool"], "-a"]))
    except SelinuxError as error:
        if str(error) == "selinux.read_failed" and binaries.get("getenforce"):
            # getsebool fails when the kernel has no SELinux; getenforce tells that apart from a real error.
            try:
                if parse_getenforce(_output(run([binaries["getenforce"]]))) == "disabled":
                    result["status"] = "disabled"
                    return result
            except SelinuxError:
                pass
        result.update(ok=False, status="error", messageKey=str(error))
        return result
    booleans, skipped = parse_booleans(text)
    if len(booleans) > MAX_BOOLEANS:
        result.update(ok=False, status="error", messageKey="selinux.output_too_large")
        return result
    result.update(status="ok", booleans=booleans, total=len(booleans), skipped=skipped,
                  enabled=sum(1 for entry in booleans if entry["value"] == "on"))
    return result


def validate_boolean(name, value, known_names):
    """(name, value) when `name` is literally one of `known_names` and `value` is exactly on or off.

    Pure: no input or output. `known_names` is the list from `getsebool -a` of the same query; the
    name must be equal to one of its entries (no patterns, no normalisation) and the token shape
    is only a sanity check. Anything else raises SelinuxError (reject by default).
    """
    if not isinstance(name, str) or not isinstance(value, str):
        raise SelinuxError("selinux.boolean_invalid")
    if BOOLEAN_NAME_RE.fullmatch(name) is None or value not in BOOLEAN_VALUES:
        raise SelinuxError("selinux.boolean_invalid")
    if not isinstance(known_names, (list, tuple, set, frozenset)) or not any(
            isinstance(known, str) and known == name for known in known_names):
        raise SelinuxError("selinux.boolean_unknown")
    return name, value


def boolean_warning(name, value):
    """The warning key of turning `name` to `value`, or "" when the change needs none."""
    return DELICATE_BOOLEANS[name][0] if value == "on" and name in DELICATE_BOOLEANS else ""


def session_only(name, value):
    """Whether `name` = `value` may only last until the next boot (never `setsebool -P`)."""
    return value == "on" and name in DELICATE_BOOLEANS and not DELICATE_BOOLEANS[name][1]


def can_revert_boolean(name, value, previous, persistent):
    """Whether going back from `value` to `previous` can be offered after a change of `name`.

    Turning `secure_mode_policyload` on locks every boolean and cannot be turned off without a
    restart (a permanent change stays on after it), so nothing can be undone in the session; and a
    way back that may not be saved (`session_only`) is not offered after a permanent change.
    """
    if name == "secure_mode_policyload" and value == "on":
        return False
    return not (persistent and session_only(name, previous))


def build_set_boolean(name, value, persistent, known_names, binaries):
    """The exact argv `[pkexec, setsebool, (-P,) name, value]` with detected absolute paths.

    Pure. `persistent` must be a real bool: `-P` is the only flag and is added only when True.
    Saving a `session_only` value is refused (`selinux.boolean_session_only`).
    """
    if not isinstance(persistent, bool):
        raise SelinuxError("selinux.boolean_invalid")
    valid_name, valid_value = validate_boolean(name, value, known_names)
    if persistent and session_only(valid_name, valid_value):
        raise SelinuxError("selinux.boolean_session_only")
    tools = binaries if isinstance(binaries, dict) else {}
    pkexec, setsebool = tools.get("pkexec"), tools.get("setsebool")
    # Only the official absolute paths: a detected path that is not on these lists is refused.
    if not (isinstance(pkexec, str) and pkexec in PKEXEC_PATHS
            and isinstance(setsebool, str) and setsebool in SETSEBOOL_PATHS):
        raise SelinuxError("selinux.privilege_unavailable")
    return [pkexec, setsebool] + (["-P"] if persistent else []) + [valid_name, valid_value]


def preview_command(argv):
    """The text shown for `argv`: shlex.join of the same list that runs (quoting is display only)."""
    return shlex.join(argv)


def _text(value):
    """True only for a real `str` (a subclass could lie about its content)."""
    return type(value) is str


def _checked_components(path):
    """The components of an absolute path with the exact grammar of 2.4.1, strictly below a root.

    Pure. `path` has no suffix. Relative paths, `//`, a trailing `/`, `.` or `..` components,
    components outside `[A-Za-z0-9._@+-]{1,255}`, a component with a `+` right after a `.` (`.+`
    is a wildcard in file_contexts, where `.` also matches `/`: `/srv/.+` would label everything
    below `/srv` at any depth), more than 4096 characters, a path equal to a root or outside the
    allowed roots raise `selinux.path_invalid`; nothing is normalised.
    """
    if not _text(path) or len(path) > PATH_MAX_LENGTH or not path.startswith("/"):
        raise SelinuxError("selinux.path_invalid")
    components = tuple(path[1:].split("/"))
    for component in components:
        if (not 1 <= len(component) <= COMPONENT_MAX_LENGTH or component in (".", "..")
                or not COMPONENT_CHARACTERS.issuperset(component) or ".+" in component):
            raise SelinuxError("selinux.path_invalid")
    if components[0] in CRITICAL_FIRST_COMPONENTS:
        raise SelinuxError("selinux.path_invalid")
    for root in ALLOWED_ROOTS:
        if len(components) > len(root) and components[:len(root)] == root:
            return components
    raise SelinuxError("selinux.path_invalid")


def path_components(path):
    """The validated components of `path` (see `_checked_components`), for the preflight walk."""
    return _checked_components(path)


def _split_pattern(pattern):
    """(base path, has the `(/.*)?` suffix) of a pattern; the base is not checked here."""
    if not _text(pattern) or len(pattern) > PATH_MAX_LENGTH:
        raise SelinuxError("selinux.path_invalid")
    if pattern.endswith(FCONTEXT_SUFFIX):
        return pattern[:-len(FCONTEXT_SUFFIX)], True
    return pattern, False


def split_file_pattern(pattern):
    """(base text, has the `(/.*)?` suffix) of any rule text, validated or not (the preflight reads
    the rules of the machine, which may use shapes the validator would refuse)."""
    return _split_pattern(pattern)


def validate_path(path):
    """`path` when it is an absolute path of 2.4.1 without suffix (the `restorecon` grammar)."""
    _checked_components(path)
    return path


def _pattern_base(pattern):
    """The base of a pattern for `semanage fcontext`, checked as a path and without any `+`.

    `semanage` reads the pattern as a regular expression, where `+` repeats the previous
    character: `/srv/c++` would not label `/srv/c++` but `/srv/cc`, and `/srv/my+dir` would label
    `/srv/mydir`. A `+` is valid in a path to relabel (`restorecon` takes it literally) and in the
    existing rules the preflight reads, but never in a pattern that is written or removed.
    """
    base = _split_pattern(pattern)[0]
    _checked_components(base)
    if "+" in base:
        raise SelinuxError("selinux.path_invalid")
    return base


def validate_file_pattern(pattern):
    """`pattern` when it is such a path (no `+`) with, at most, the one suffix `(/.*)?` at its end."""
    _pattern_base(pattern)
    return pattern


def pattern_base(pattern):
    """The validated path of a pattern without its suffix (the base `restorecon -R` receives)."""
    return _pattern_base(pattern)


def fcontext_regex(pattern):
    """The regular expression `semanage` receives for a validated pattern: each `.` becomes `\\.`.

    The pattern the interface handles is the literal path (with its optional suffix `(/.*)?`).
    In the expression of `file_contexts` a bare `.` matches any character, `/` included, so
    `/srv/a.b` would also label `/srv/axb` and `/srv/a/b`: the dots are escaped here, in the
    `argv` of `semanage` only. `restorecon`, the preflight walk, the preview of the relabel and the
    reversion keep the literal path. The backslash cannot be in a name, so it is never ambiguous.
    """
    base = _pattern_base(pattern)
    return base.replace(".", "\\.") + pattern[len(base):]


def validate_file_type(file_type):
    """`file_type` when it is literally in FILE_CONTEXT_TYPES (ending in `_t` is not enough)."""
    if not _text(file_type) or file_type not in FILE_CONTEXT_TYPES:
        raise SelinuxError("selinux.type_invalid")
    return file_type


# The home of an account is protected whatever the id of the account: a person's and also a
# service's (`git` with `/srv/git`, `ftp`, `postgres`, `root`), because the home of a service holds
# its own `.ssh` and keys too. Only the reserved ids at the top of the range (nobody, the unset ones)
# have no home to protect. There is no threshold such as `UID_MIN`, so no file but the account
# database itself is read to decide it (and nothing can change halfway through an action).
RESERVED_UIDS = frozenset({65534, 4294967294, 4294967295})
# The tree below a rule with `(/.*)?` is walked, as the user acts, to find the home of an account
# the database does not list. Only FOLDERS are counted (a tree of web files, `node_modules` included,
# is not refused for its number of files): a folder that cannot be read, more folders than this or a
# tree deeper than this refuses the rule with `selinux.home_scan_refused`, which says why (it is not
# a home folder).
MAX_SCAN_ENTRIES = 20000
MAX_SCAN_DEPTH = 16


class HomeScanRefused(Exception):
    """The folders below a rule could not all be checked (unreadable, too many, too deep)."""


def _home_components(text):
    """The components of a home directory as the account database gives it, or None.

    Only an absolute, plain path counts (`//` and `.` parts are dropped, `..` is not a home): what
    the database holds is third-party text and is never used as a path, only compared by component.
    """
    if not _text(text) or not text.startswith("/"):
        return None
    parts = tuple(part for part in text.split("/") if part not in ("", "."))
    return None if not parts or ".." in parts else parts


class SystemAccounts:
    """The accounts of the machine, asked only when a rule is judged (never at startup).

    Reading them is part of an action of the user: the validator that needs them is the one of a
    rule being created, previewed or reviewed. Every account counts, a service's too (`RESERVED_UIDS`
    aside), so no other file than the database is read. `homes` lists the accounts the database
    enumerates; `named` and `owner` ask for one account (by the name its folder suggests, or by who
    owns the folder), which works for accounts a directory service does not list; `homes_below`
    walks the folders that exist below a base and finds, by who owns them, a home that a rule over
    that base reaches; `resolve` gives a path with its links resolved. An answer is the home of an
    account as components, or None.
    """

    @staticmethod
    def _home(entry):
        if entry.pw_uid in RESERVED_UIDS:
            return None
        return _home_components(entry.pw_dir)

    def homes(self):
        """The homes of every account the database lists."""
        try:
            entries = pwd.getpwall()
        except (KeyError, OSError, ValueError):
            return []
        return [home for home in (self._home(entry) for entry in entries) if home]

    def named(self, name):
        """The home of the account called `name`, if there is one."""
        try:
            return self._home(pwd.getpwnam(name))
        except (KeyError, OverflowError, ValueError, OSError):
            return None

    def owner(self, path):
        """The home of the account that owns the folder `path`, if there is one."""
        try:
            return self._home(pwd.getpwuid(os.lstat(path).st_uid))
        except (KeyError, OverflowError, ValueError, OSError):
            return None

    def resolve(self, path):
        """The components of `path` with every link on the way resolved (it need not exist), or None."""
        try:
            return _home_components(os.path.realpath(path))
        except (OSError, ValueError):
            return None

    def _owner_home(self, uid, by_uid):
        """The home of the account with this `uid` (asked once per uid of a walk), or None."""
        if uid not in by_uid:
            try:
                by_uid[uid] = self._home(pwd.getpwuid(uid))
            except (KeyError, OverflowError, ValueError, OSError):
                by_uid[uid] = None
        return by_uid[uid]

    @staticmethod
    def _open_folder(folder, depth):
        """The open listing of `folder`, or None for the base of the walk when it is not there.

        Only the base (`depth` 0) may be missing or not be a folder: it has nothing below it. A
        folder met during the walk that cannot be opened (gone, not a folder any more, unreadable)
        refuses the walk.
        """
        try:
            return os.scandir(folder)
        except (FileNotFoundError, NotADirectoryError):
            if depth == 0:
                return None
            raise HomeScanRefused from None
        except OSError:
            raise HomeScanRefused from None

    def homes_below(self, path):
        """The home of the first owner of a folder below `path` that a rule over `path` with the suffix
        reaches (`_meets_home`), as a list of one, or an empty list when there is none (the walk stops
        at the first one it finds).

        So a base inside a home the database does not list is found by what it holds: a hidden folder,
        or the home itself further down. `path` is resolved first; below it nothing is followed
        (no link is entered, as `restorecon -R` does not enter one either). A base that does not
        exist, or is not a folder, has nothing below it (only the base: whatever disappears or
        cannot be read once the walk has begun refuses it). Fails closed: `HomeScanRefused` if any
        folder cannot be read or vanishes between being listed and being looked at, if more than
        `MAX_SCAN_ENTRIES` folders are seen (files are not counted) or if the tree is deeper than
        `MAX_SCAN_DEPTH`.
        """
        try:
            root = os.path.realpath(path)
        except (OSError, ValueError):
            raise HomeScanRefused from None
        base = _home_components(root)
        if base is None:
            raise HomeScanRefused
        by_uid, real_homes = {}, {}
        seen, pending = 0, [(root, 0)]
        while pending:
            folder, depth = pending.pop()
            listing = self._open_folder(folder, depth)
            if listing is None:
                return []
            try:
                with listing as entries:
                    for entry in entries:
                        if not entry.is_dir(follow_symlinks=False):
                            continue
                        seen += 1
                        if seen > MAX_SCAN_ENTRIES or depth + 1 > MAX_SCAN_DEPTH:
                            raise HomeScanRefused
                        home = self._owner_home(entry.stat(follow_symlinks=False).st_uid, by_uid)
                        if _home_components(entry.path) is None:
                            raise HomeScanRefused
                        if home is not None:
                            if home not in real_homes:
                                real_homes[home] = self.resolve(_path_text(home))
                            for candidate in (home, real_homes[home]):
                                if candidate is not None and _meets_home(base, candidate, True):
                                    return [candidate]
                        pending.append((entry.path, depth + 1))
            except OSError:
                raise HomeScanRefused from None
        return []


_ACCOUNTS = SystemAccounts()


class AccountsSnapshot:
    """What the accounts answered during one action, so that each question is asked only once.

    The list of alerts judges many suggestions in one call: every answer (a refusal of the walk
    too) is kept for that call and dropped with the object. Nothing is asked until a rule needs it.
    """

    def __init__(self, accounts=None):
        self._accounts = accounts or _ACCOUNTS
        self._answers = {}

    def _ask(self, key, call):
        if key not in self._answers:
            try:
                self._answers[key] = (True, call())
            except HomeScanRefused:
                self._answers[key] = (False, None)
        done, answer = self._answers[key]
        if not done:
            raise HomeScanRefused
        return answer

    def homes(self):
        return self._ask(("homes",), self._accounts.homes)

    def named(self, name):
        return self._ask(("named", name), lambda: self._accounts.named(name))

    def owner(self, path):
        return self._ask(("owner", path), lambda: self._accounts.owner(path))

    def resolve(self, path):
        return self._ask(("resolve", path), lambda: self._accounts.resolve(path))

    def homes_below(self, path):
        return self._ask(("below", path), lambda: self._accounts.homes_below(path))


def _path_text(components):
    """The absolute path of some plain components."""
    return "/" + "/".join(components)


def _account_homes(forms, accounts):
    """The homes (as components) of the accounts that matter for the `forms` of a path.

    The listed accounts plus, for each folder on the way down each form of the path (as written and
    with its links resolved), the account that folder could be the home of: the one called like it
    (`ana`, `ana@domain`, `domain\\ana`) and the one that owns it. Together they find the home of an
    account the database does not enumerate.
    """
    homes = {tuple(home) for home in accounts.homes()}
    for components in forms:
        for depth in range(2, len(components) + 1):
            prefix = components[:depth]
            name, parent = prefix[-1], prefix[-2]
            for candidate in (name, f"{name}@{parent}", f"{parent}\\{name}"):
                home = accounts.named(candidate)
                if home:
                    homes.add(tuple(home))
            home = accounts.owner(_path_text(prefix))
            if home:
                homes.add(tuple(home))
    return homes


def _exposes_home_path(pattern):
    """Whether the path alone says the rule is over a whole home or something hidden in one.

    Pure; `pattern` is already validated. A whole home (`/home/ana`, with or without the suffix)
    holds `.ssh` and `.gnupg`, which carry their own labels (`ssh_home_t`, `gpg_secret_t`): a rule
    over it, `user_home_t` too, makes the next `restorecon -R` replace them. The same goes for
    anything hidden below: nothing of the sort is accepted, whatever the type. What remains is a
    visible folder of a home (`/home/ana/web`); the ordinary label of a home needs no rule. Inside
    `/home` the path says it: `/home/<name>` is a home and a hidden part is hidden.
    """
    return _home_shaped(_checked_components(_pattern_base(pattern)))


def _home_shaped(components):
    """Whether these components are `/home/<name>` or something hidden below it."""
    root, *below = components
    return root == "home" and (len(below) == 1 or any(name.startswith(".") for name in below))


def _meets_home(place, home, covers):
    """Whether a rule over `place` (with the suffix when `covers`) reaches the `home` of an account:
    it is that home, a hidden part of it or, with the suffix, a folder that holds it."""
    if place[:len(home)] == home:
        inside = place[len(home):]
        return not inside or any(name.startswith(".") for name in inside)
    return covers and home[:len(place)] == place


def _exposes_account_home(pattern, accounts):
    """Whether the rule is over the home of an account (a service's too), anything hidden in one, or
    a folder (with the suffix) that holds one, wherever that home is: nested (`/home/domain/ana`),
    in a service (`/srv/git`) or not.

    `accounts` is asked now, at the action of the user. The path is compared as written and with its
    links resolved (`/home` may be a link to `/var/home`), and so is each home. With the suffix the
    folders that exist below the base are walked (`homes_below`), which finds the home of an account
    the database does not list by who owns the folder; the walk fails closed: a tree that cannot be
    read whole, or is over the limits, raises `selinux.home_scan_refused` (a refusal that says
    so, not that the folder is a home). What cannot be recognised is the home of an account that
    the database neither lists nor knows by the name or by the owner of its folder, and a folder
    that becomes a home after the rule is written.
    """
    components = _checked_components(_pattern_base(pattern))
    covers = _split_pattern(pattern)[1]
    resolved = accounts.resolve(_path_text(components))
    forms = [components] + ([resolved] if resolved and resolved != components else [])
    if len(forms) > 1 and _home_shaped(resolved):
        return True
    for home in _account_homes(forms, accounts):
        real_home = accounts.resolve(_path_text(home))
        for candidate in {home, real_home} - {None}:
            if any(_meets_home(form, candidate, covers) for form in forms):
                return True
    if covers:
        try:
            return bool(accounts.homes_below(_path_text(components)))
        except HomeScanRefused:
            # Not "this is a home": the folders below could not be checked, which is another reason
            # (and another text) for the same refusal.
            raise SelinuxError("selinux.home_scan_refused") from None
    return False


def _exposes_home(pattern, accounts=None):
    """The path and the accounts together: the rule is refused if either one exposes a home."""
    return _exposes_home_path(pattern) or _exposes_account_home(pattern, accounts or _ACCOUNTS)


def validate_file_context(pattern, file_type):
    """(pattern, type) for `semanage fcontext -a -t`.

    Pure; the path is judged first, then the type; after that the pattern is refused if its path
    alone covers a whole home or anything hidden in one (`_exposes_home_path`), whatever the type.
    The homes that only the accounts of the machine reveal are `refuse_account_homes`, which asks
    for them when the action of the user is judged.

    A rule whose expression (`fcontext_regex`) would be longer than `FILE_RULE_PATTERN_MAX` is not
    created (`selinux.path_too_long`): the list of local rules could not be read afterwards.
    """
    pattern, file_type = validate_file_pattern(pattern), validate_file_type(file_type)
    if len(fcontext_regex(pattern)) > FILE_RULE_PATTERN_MAX:
        raise SelinuxError("selinux.path_too_long")
    if _exposes_home_path(pattern):
        raise SelinuxError("selinux.home_type_refused")
    return pattern, file_type


def refuse_account_homes(pattern, accounts=None):
    """Raise `selinux.home_type_refused` if `pattern` is over the home of an account of this machine
    (a service's too, nested or not) or anything hidden in it, whatever the type; or
    `selinux.home_scan_refused` if the folders below it (with the suffix) could not all be checked.

    Not pure: it reads the accounts, and only here, when a rule is previewed, applied or reviewed
    (never at startup). `pattern` is already validated.
    """
    if _exposes_home(pattern, accounts):
        raise SelinuxError("selinux.home_type_refused")


def validate_remove_file_context(pattern):
    """`pattern` for `semanage fcontext -d`: exactly the grammar of the pattern of `-a`."""
    return validate_file_pattern(pattern)


def validate_relabel(path, recursive):
    """(path, recursive) for `restorecon [-R] path`; `recursive` must be a real bool.

    There is no `-v`: its output grows with the number of files and nobody reads it.
    """
    validate_path(path)
    if type(recursive) is not bool:
        raise SelinuxError("selinux.action_invalid")
    return path, recursive


def _port_number(token):
    """The integer of a decimal token of 1 to 65535 with no sign and no leading zero."""
    if not (_text(token) and 0 < len(token) <= 5 and DIGITS.issuperset(token) and token[0] != "0"):
        raise SelinuxError("selinux.port_invalid")
    number = int(token)
    if number > PORT_MAX:
        raise SelinuxError("selinux.port_invalid")
    return number


def validate_protocol(protocol):
    """`protocol` when it is exactly `tcp` or `udp` (lower case)."""
    if not _text(protocol) or protocol not in PORT_PROTOCOLS:
        raise SelinuxError("selinux.port_invalid")
    return protocol


def validate_port_spec(port):
    """`port` when it is `N` (1-65535) or `N-M` with N < M, with no sign and no leading zeros."""
    if not _text(port):
        raise SelinuxError("selinux.port_invalid")
    first, separator, last = port.partition("-")
    if not separator:
        _port_number(first)
    elif _port_number(first) >= _port_number(last):
        raise SelinuxError("selinux.port_invalid")
    return port


def validate_port_type(port_type):
    """`port_type` when it is literally in PORT_TYPES."""
    if not _text(port_type) or port_type not in PORT_TYPES:
        raise SelinuxError("selinux.type_invalid")
    return port_type


def validate_port(protocol, port, port_type):
    """(protocol, port, type) for `semanage port -a -t -p`. Pure."""
    return validate_protocol(protocol), validate_port_spec(port), validate_port_type(port_type)


def validate_remove_port(protocol, port):
    """(protocol, port) for `semanage port -d -p`: the grammar of `-a` without a type."""
    return validate_protocol(protocol), validate_port_spec(port)


def _privileged_tools(binaries, program, allowed):
    """(pkexec, program) as detected official absolute paths, or `selinux.privilege_unavailable`."""
    tools = binaries if isinstance(binaries, dict) else {}
    pkexec, path = tools.get("pkexec"), tools.get(program)
    if not (isinstance(pkexec, str) and pkexec in PKEXEC_PATHS and isinstance(path, str) and path in allowed):
        raise SelinuxError("selinux.privilege_unavailable")
    return pkexec, path


def build_set_file_context(pattern, file_type, binaries):
    """`[pkexec, semanage, "fcontext", "-a", "-t", type, regex]`, the regex of `fcontext_regex`. Pure.

    The homes that only the accounts reveal are refused by the plan (`refuse_account_homes`).
    """
    valid_pattern, valid_type = validate_file_context(pattern, file_type)
    pkexec, semanage = _privileged_tools(binaries, "semanage", SEMANAGE_PATHS)
    return [pkexec, semanage, "fcontext", "-a", "-t", valid_type, fcontext_regex(valid_pattern)]


def build_remove_file_context(pattern, binaries):
    """`[pkexec, semanage, "fcontext", "-d", regex]` (`fcontext_regex`): no `-t`, `-a`, `-D` or `-m`. Pure."""
    valid_pattern = validate_remove_file_context(pattern)
    pkexec, semanage = _privileged_tools(binaries, "semanage", SEMANAGE_PATHS)
    return [pkexec, semanage, "fcontext", "-d", fcontext_regex(valid_pattern)]


def build_restorecon(path, recursive, binaries):
    """`[pkexec, restorecon, (-R,) path]`: no other flag, and no suffix in the path. Pure."""
    valid_path, valid_recursive = validate_relabel(path, recursive)
    pkexec, restorecon = _privileged_tools(binaries, "restorecon", RESTORECON_PATHS)
    return [pkexec, restorecon] + (["-R"] if valid_recursive else []) + [valid_path]


def build_set_port(protocol, port, port_type, binaries):
    """`[pkexec, semanage, "port", "-a", "-t", type, "-p", protocol, port]`. Pure."""
    valid_protocol, valid_port, valid_type = validate_port(protocol, port, port_type)
    pkexec, semanage = _privileged_tools(binaries, "semanage", SEMANAGE_PATHS)
    return [pkexec, semanage, "port", "-a", "-t", valid_type, "-p", valid_protocol, valid_port]


def build_remove_port(protocol, port, binaries):
    """`[pkexec, semanage, "port", "-d", "-p", protocol, port]`: no `-t`, `-a`, `-D` or `-m`. Pure."""
    valid_protocol, valid_port = validate_remove_port(protocol, port)
    pkexec, semanage = _privileged_tools(binaries, "semanage", SEMANAGE_PATHS)
    return [pkexec, semanage, "port", "-d", "-p", valid_protocol, valid_port]


def build_list_local_ports(binaries):
    """`[pkexec, semanage, "port", "-l", "-C"]`: the local port rules, a privileged read. Pure.

    The store of the policy (`/var/lib/selinux`) is only readable by root, so the local port rules
    cannot be listed as the user: this is an explicit action with its own Polkit confirmation.
    """
    pkexec, semanage = _privileged_tools(binaries, "semanage", SEMANAGE_PATHS)
    return [pkexec, semanage, "port", "-l", "-C"]


def build_list_policy_ports(binaries):
    """`[pkexec, semanage, "port", "-l"]`: every port label of the policy, read-only. Pure.

    It reads the same root-only policy store as the local rules (`build_list_local_ports`), so it is
    an explicit action with its own Polkit confirmation too.
    """
    pkexec, semanage = _privileged_tools(binaries, "semanage", SEMANAGE_PATHS)
    return [pkexec, semanage, "port", "-l"]


def build_list_local_booleans(binaries):
    """`[pkexec, semanage, "boolean", "-l", "-C"]`: the booleans with a saved change, read-only. Pure.

    It reads the same root-only policy store as the other lists, so it is an explicit action with its
    own Polkit confirmation; no flag that changes a boolean is ever built.
    """
    pkexec, semanage = _privileged_tools(binaries, "semanage", SEMANAGE_PATHS)
    return [pkexec, semanage, "boolean", "-l", "-C"]


def build_list_permissive(binaries):
    """`[pkexec, semanage, "permissive", "-l"]`: the domains that are permissive, read-only. Pure.

    It reads the same root-only policy store as the port lists, so it is an explicit action with its
    own Polkit confirmation too; no flag that adds or removes a permissive domain is ever built.
    """
    pkexec, semanage = _privileged_tools(binaries, "semanage", SEMANAGE_PATHS)
    return [pkexec, semanage, "permissive", "-l"]


def parse_permissive_domains(text):
    """The `{name, kind}` list of the output of `semanage permissive -l` (`kind`: builtin or custom). Pure.

    The output has the headings `Builtin Permissive Types` and `Customized Permissive Types`, each
    followed by type names, and it is empty when no domain is permissive. A name before the first
    heading, a line that is not a type name or more domains than `MAX_PERMISSIVE_DOMAINS` is never
    guessed at: it is `selinux.permissive_read_failed` (or `selinux.output_too_large`), because an
    unreadable list must never be shown as "none".
    """
    kind, domains = "", []
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        if line in PERMISSIVE_HEADINGS:
            kind = PERMISSIVE_HEADINGS[line]
        elif kind and PERMISSIVE_NAME_RE.fullmatch(line):
            domains.append({"name": line, "kind": kind})
        else:
            raise SelinuxError("selinux.permissive_read_failed")
    if len(domains) > MAX_PERMISSIVE_DOMAINS:
        raise SelinuxError("selinux.output_too_large")
    return domains


def parse_local_booleans(text):
    """The sorted names of the output of `semanage boolean -l -C`, the booleans with a saved change.

    A saved change is a customization kept in the policy store (`setsebool -P` / `semanage boolean
    -m`); a change that only lasts until the next boot is not in this list. Pure.

    The table starts with its header and has one row per boolean; the output is empty (or only the
    header) when no boolean has a saved change. A row before the header, a line that is not a row, a
    repeated name or more booleans than `MAX_BOOLEANS` is never guessed at: it is
    `selinux.boolean_local_read_failed` (or `selinux.output_too_large`), because an unreadable list
    must never be shown as "no saved changes".
    """
    names, header = [], False
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        if not header:
            if LOCAL_BOOLEAN_HEADER_RE.fullmatch(line) is None:
                raise SelinuxError("selinux.boolean_local_read_failed")
            header = True
            continue
        match = LOCAL_BOOLEAN_ROW_RE.fullmatch(line)
        if match is None or match[1] in names:
            raise SelinuxError("selinux.boolean_local_read_failed")
        names.append(match[1])
        if len(names) > MAX_BOOLEANS:
            raise SelinuxError("selinux.output_too_large")
    return sorted(names)


def port_rule(selinux_type, protocol, port):
    """(type, protocol, port) of a local port rule, or `selinux.read_failed` if it has another shape."""
    if not _text(selinux_type) or LOCAL_TYPE_RE.fullmatch(selinux_type) is None:
        raise SelinuxError("selinux.read_failed")
    try:
        return selinux_type, validate_protocol(protocol), validate_port_spec(port)
    except SelinuxError:
        raise SelinuxError("selinux.read_failed") from None


def decode_local_ports(text):
    """The list of (type, protocol, port) in a JSON list of port rules the interface hands back.

    The rules are those it got from `list_local_ports` or `list_policy_ports`. Pure. It is data the
    interface hands back to the bridge so the preflight can compare against it without another
    Polkit prompt; it only ever makes a change harder (a conflict, a missing rule), never wider.
    Anything that is not exactly a list of `{type, protocol, port}` is `selinux.action_invalid`.
    """
    if not _text(text) or len(text) > LOCAL_PORTS_ARGUMENT_LIMIT:
        raise SelinuxError("selinux.action_invalid")
    try:
        data = json.loads(text)
    except (ValueError, RecursionError):
        raise SelinuxError("selinux.action_invalid") from None
    if type(data) is not list or len(data) > MAX_LOCAL_PORTS:
        raise SelinuxError("selinux.action_invalid")
    rules = []
    for entry in data:
        if type(entry) is not dict or set(entry) != {"type", "protocol", "port"}:
            raise SelinuxError("selinux.action_invalid")
        try:
            rules.append(port_rule(entry["type"], entry["protocol"], entry["port"]))
        except SelinuxError:
            raise SelinuxError("selinux.action_invalid") from None
    return rules


def _session_source(env=None):
    """The only place the session variables are read: `env` when given, else the process environment."""
    return os.environ if env is None else env


def wrapped_environment(binaries, env=None):
    """Environment for the `systemd-run --user` client, or None when the argv is not wrapped.

    The client reaches the user's bus through XDG_RUNTIME_DIR and DBUS_SESSION_BUS_ADDRESS, so those
    two are added to the minimal `COMMAND_ENV`, only when they exist (nothing is invented).
    """
    systemd_run = binaries.get("systemd_run") if isinstance(binaries, dict) else ""
    if not (isinstance(systemd_run, str) and systemd_run in SYSTEMD_RUN_PATHS):
        return None
    source = _session_source(env)
    return {**COMMAND_ENV, **{key: source[key] for key in BUS_ENV_KEYS if source.get(key)}}


def wrap_privileged(argv, binaries, env=None, *, timeout):
    """`argv` carried inside a transient user unit when `systemd-run` is known; otherwise unchanged.

    Transport only: everything after `--` is the validated argv, untouched. `--expand-environment=no`
    keeps systemd from interpreting any `%` or `$` in it. The language is fixed with `LC_ALL=C`,
    `LANG=C` and an empty `LANGUAGE`: gettext (semanage is Python) reads `LANGUAGE` before `LC_ALL`
    and pkexec keeps it, so the English headers the parsers expect need it emptied too.
    """
    systemd_run = binaries.get("systemd_run") if isinstance(binaries, dict) else ""
    if not (isinstance(systemd_run, str) and systemd_run in SYSTEMD_RUN_PATHS):
        return list(argv)
    source = _session_source(env)
    session = ["".join(("--setenv=", key, "=", source[key])) for key in SESSION_ENV_KEYS if source.get(key)]
    return [systemd_run, "--user", "--pipe", "--quiet", "--collect", "--wait", "--expand-environment=no",
            "-p", "Type=exec", *privileged_unit.unit_flags(timeout), *session, "--setenv=LC_ALL=C",
            "--setenv=LANG=C", "--setenv=LANGUAGE=", "--", *argv]


def _launch(argv, timeout, binaries, env, run, discard=False):
    """Run the validated privileged `argv` (transport only: see `wrap_privileged`) with a deadline.

    The deadline applies to an injected `run` too; `wrapped_environment` lets `systemd-run --user`
    reach the user bus. `discard` (a relabel) drains the output without keeping or limiting it.
    When the client was cut off (deadline, too much output, a signal or a failed read) its transient
    unit is stopped too.
    """
    bus_env = wrapped_environment(binaries, env)
    options = {} if bus_env is None else {"env": bus_env}
    if discard:
        options["discard"] = True
    wrapped = wrap_privileged(argv, binaries, env, timeout=timeout)
    result = (run or run_argv)(wrapped, timeout=timeout, **options)
    stop = privileged_unit.stop_argv(wrapped)
    if stop and (result.timed_out or result.truncated or result.interrupted):
        stop_options = {} if bus_env is None else {"env": bus_env}
        stopped = (run or run_argv)(stop, timeout=privileged_unit.STOP_CLIENT_SECONDS, **stop_options)
        if stopped.timed_out:
            privileged_unit.report_stop_failure(stop[-1], "timed out")
        elif stopped.interrupted:
            privileged_unit.report_stop_failure(stop[-1], "interrupted")
        elif stopped.truncated:
            # It ran and wrote too much: that is not a stop that could not start.
            privileged_unit.report_stop_failure(stop[-1], "output truncated")
        elif stopped.os_error:
            privileged_unit.report_stop_failure(stop[-1], "could not run")
        elif stopped.returncode not in privileged_unit.STOP_DONE:
            privileged_unit.report_stop_failure(stop[-1], "exit status " + str(stopped.returncode))
    return result


def _step_failure(result, failed_key):
    """"" when the command worked; one of UNCERTAIN_KEYS when it was cut off; else `failed_key`."""
    if result.timed_out:
        return "selinux.timeout"
    if result.truncated or result.interrupted:
        return "selinux.interrupted"
    if result.os_error or result.returncode != 0:
        return failed_key
    return ""


def _boolean_plan(name, value, scope, binaries, run, euid):
    """Validated (argv, previous value, binaries) from a fresh `getsebool -a`. Runs only that read."""
    _require_user(euid)
    if scope not in ("session", "permanent"):
        raise SelinuxError("selinux.action_invalid")
    binaries = detect_binaries() if binaries is None else binaries
    current = read_booleans(binaries=binaries, run=run, euid=euid)
    if current["status"] != "ok":
        raise SelinuxError(error_key(current["messageKey"]) if not current["ok"] else "selinux.unavailable")
    known = [entry["name"] for entry in current["booleans"]]
    argv = build_set_boolean(name, value, scope == "permanent", known, binaries)
    previous = next(entry["value"] for entry in current["booleans"] if entry["name"] == name)
    return argv, previous, binaries


def preview_boolean(name, value, scope, *, binaries=None, run=None, euid=None):
    """The command `set_boolean` would run, without running it or using privileges.

    For a session change that already has the requested value nothing would run:
    `selinux.boolean_unchanged`. The running value says nothing about the persistent one, so a
    permanent change always shows its command. A delicate change (`boolean_warning`) also carries
    `warningKey`.
    """
    argv, previous, _ = _boolean_plan(name, value, scope, binaries, run, euid)
    if scope == "session" and previous == value:
        return {"ok": False, "messageKey": "selinux.boolean_unchanged", "previousValue": previous}
    result = {"ok": True, "messageKey": "", "command": preview_command(argv), "previousValue": previous}
    warning = boolean_warning(name, value)
    if warning:
        result["warningKey"] = warning
    return result


def set_boolean(name, value, scope, *, binaries=None, run=None, euid=None, env=None):
    """Change one boolean with `pkexec setsebool [-P]`; validated again right before it runs.

    `previousValue` is the value read before the change, for the offered reversion. A session change
    to the value it already has runs nothing (`selinux.boolean_unchanged`); a permanent one always
    runs, because the running value does not tell the persistent one. `command` is the validated
    argv; what executes is that same argv wrapped by `wrap_privileged` (transport only), launched
    with `wrapped_environment` so `systemd-run --user` reaches the user bus. The deadline applies
    to an injected `run` too. A command that was cut off may still have been applied: its answer
    (one of UNCERTAIN_KEYS) carries `command` and `previousValue` so the interface can say so.
    """
    argv, previous, binaries = _boolean_plan(name, value, scope, binaries, run, euid)
    if scope == "session" and previous == value:
        return {"ok": False, "messageKey": "selinux.boolean_unchanged", "previousValue": previous}
    timeout = PERMANENT_TIMEOUT_SECONDS if scope == "permanent" else SESSION_TIMEOUT_SECONDS
    result = _launch(argv, timeout, binaries, env, run)
    outcome = {"command": preview_command(argv), "previousValue": previous}
    failure = _step_failure(result, "selinux.apply_failed")
    if failure:
        return {"ok": False, "messageKey": failure, **outcome}
    result = {"ok": True, "messageKey": "selinux.boolean_applied", **outcome}
    if not can_revert_boolean(name, value, previous, scope == "permanent"):
        result["canRevert"] = False
    return result


def _preflight():
    """The preflight module, imported when first needed (it imports this one for its errors)."""
    from . import selinux_preflight  # circular at import time otherwise
    return selinux_preflight


def _start(binaries, euid, run):
    """(binaries, run) once UID 0 is refused; nothing has run yet."""
    _require_user(euid)
    return (detect_binaries() if binaries is None else binaries), (run or run_argv)


def _outcome(argvs, revert=None, revert_argvs=(), **extra):
    """What a plan tells the interface: the exact commands and the data to revert (2.5).

    `command` is the preview of every step, one per line (the same text that runs); `revert` holds
    typed fields that go back through the validators, never a command; `revertCommands` is only
    their preview.
    """
    commands = [preview_command(argv) for argv in argvs]
    return {"command": "\n".join(commands), "commands": commands, "revert": revert,
            "revertCommands": [preview_command(argv) for argv in revert_argvs], **extra}


def _run_one(argv, timeout, failed_key, applied_key, outcome, binaries, run, env, discard=False):
    """Launch one validated step and answer with its outcome (if it was cut off it may have applied)."""
    failure = _step_failure(_launch(argv, timeout, binaries, env, run, discard), failed_key)
    if failure:
        return {"ok": False, "messageKey": failure, **outcome}
    return {"ok": True, "messageKey": applied_key, **outcome}


def _readers(readers, *names):
    """The injected readers called `names` out of `readers` (a dict or None), and nothing else."""
    return {name: readers[name] for name in names if readers and name in readers}


def _context_plan(pattern, file_type, relabel_path, binaries, run, euid, readers):
    """(steps, outcome, binaries, run) for `fcontext -a` and, optionally, `restorecon -R`.

    Validation first, then the accounts and the preflight (what observes the system). The path to
    relabel must be the base of the pattern or lie below it, never wider.
    """
    binaries, run = _start(binaries, euid, run)
    steps = [build_set_file_context(pattern, file_type, binaries)]
    # The accounts are read here, with the rest of what observes the system, when the user acts.
    refuse_account_homes(pattern)
    base = pattern_base(pattern)
    if relabel_path is not None:
        inside, wanted = _checked_components(relabel_path), _checked_components(base)
        if inside[:len(wanted)] != wanted:
            raise SelinuxError("selinux.path_invalid")
        steps.append(build_restorecon(relabel_path, True, binaries))
    seen = _preflight().check_file_context_add(pattern, relabel_path, binaries, run,
                                               **_readers(readers, "lstat", "read_mounts", "read_text"))
    # As `_remove_context_plan` does, the reversion relabels the folder only if it exists; the action
    # `remove-context` takes the pattern alone, so the interface asks for its preview again first.
    revert = [build_remove_file_context(pattern, binaries)]
    if seen["exists"]:
        revert.append(build_restorecon(base, True, binaries))
    outcome = _outcome(steps, {"action": "remove-context", "pattern": pattern}, revert)
    return steps, outcome, binaries, run


def preview_context(pattern, file_type, relabel_path=None, *, binaries=None, run=None, euid=None, readers=None):
    """The commands `set_context` would run, after the preflight and without privileges."""
    _, outcome, _, _ = _context_plan(pattern, file_type, relabel_path, binaries, run, euid, readers)
    return {"ok": True, "messageKey": "", **outcome}


def set_context(pattern, file_type, relabel_path=None, *, binaries=None, run=None, euid=None, env=None,
                readers=None):
    """`pkexec semanage fcontext -a -t` and, if `relabel_path` is given, then `pkexec restorecon -R`.

    Each step is its own validated argv, run through `_launch` with its own deadline. If the first
    fails the second never runs. The preflight runs right before the first step and the relabel
    part of it again right before the second (the system may have changed in between). If the
    second fails after the first applied, `partial` is true and the result carries `retry` (the
    relabel) and `revert` (`fcontext -d` and `restorecon -R`) as typed fields. If the first one
    times out it may still have been applied: the result is `partial` too, with the same action
    as `retry` (the preflight then refuses it as a conflict if the rule is there) and the
    `command` and the `revert` it would have had. The relabel runs without an output limit
    (`discard`) and without `-v`, so a big tree never kills it half way.
    """
    steps, outcome, binaries, run = _context_plan(pattern, file_type, relabel_path, binaries, run, euid, readers)
    again = {"action": "set-context", "pattern": pattern, "type": file_type, "relabelPath": relabel_path}
    return _run_rule_steps(steps, outcome, binaries, run, env, readers, relabel_path, again,
                           ("selinux.context_applied", "selinux.context_relabeled"))


def _run_rule_steps(steps, outcome, binaries, run, env, readers, relabel_path, again, done_keys):
    """Run the rule step and, if there is one, the relabel step; each with its own deadline.

    `done_keys` is (key if only the rule ran, key if the relabel ran too). If the rule fails the
    relabel never runs. A rule that timed out may still have been applied, so it is `partial` with
    `retry` = `again` (the same action: the preflight refuses it as a conflict or as a missing
    rule if it did apply, so repeating it is safe) and the interface checks the state first. If
    the plan also had a relabel, the result carries it as `relabelRetry` too: when the rule did
    apply, repeating the action is refused and the relabel that never ran is this one. A relabel
    that fails or is refused after the rule applied is `partial` with `retry` = relabel.
    """
    relabel = {"action": "relabel", "path": relabel_path, "scope": "recursive"}
    failure = _step_failure(_launch(steps[0], CONTEXT_TIMEOUT_SECONDS, binaries, env, run), "selinux.context_failed")
    if failure in UNCERTAIN_KEYS:
        later = {"relabelRetry": relabel} if len(steps) > 1 else {}
        return {"ok": False, "messageKey": failure, "partial": True, "retry": again, **later, **outcome}
    if failure:
        return {"ok": False, "messageKey": failure, "partial": False, **outcome}
    if len(steps) == 1:
        return {"ok": True, "messageKey": done_keys[0], "partial": False, **outcome}
    partial = {"partial": True, "retry": relabel}
    try:
        _preflight().check_relabel(relabel_path, True, binaries, run, **_readers(readers, "lstat", "read_mounts"))
    except SelinuxError as error:
        return {"ok": False, "messageKey": error_key(str(error)), **partial, **outcome}
    failure = _step_failure(_launch(steps[1], RELABEL_TIMEOUT_SECONDS, binaries, env, run, discard=True),
                            "selinux.relabel_failed")
    if failure:
        return {"ok": False, "messageKey": failure, **partial, **outcome}
    return {"ok": True, "messageKey": done_keys[1], "partial": False, **outcome}


def _remove_context_plan(pattern, binaries, run, euid, readers):
    """(steps, outcome, binaries, run) for `fcontext -d` of a local rule and the relabel after it.

    `-d` does not relabel: `restorecon -R <base>` brings the files back to the current policy, in
    the same card (2.3). If the folder of the rule no longer exists there is nothing to relabel and
    the plan is the removal alone; a link or a mount inside it still blocks the plan.
    """
    binaries, run = _start(binaries, euid, run)
    steps = [build_remove_file_context(pattern, binaries)]
    seen = _preflight().check_file_context_remove(pattern, binaries, run, **_readers(readers, "read_text"))
    base = pattern_base(pattern)
    try:
        _preflight().check_relabel(base, True, binaries, run, **_readers(readers, "lstat", "read_mounts"))
    except SelinuxError as error:
        if str(error) != "selinux.preflight.path_missing":
            raise
    else:
        steps.append(build_restorecon(base, True, binaries))
    revert, revert_argvs = None, []
    # A type that left the closed list, or that would open a home again, is not offered back.
    # (A walk of the folders that cannot finish is not an error of the removal, which is never
    # limited by the accounts: the rule is simply not offered back.)
    try:
        exposes = _exposes_home(pattern)
    except SelinuxError:
        exposes = True
    # Nor one too long to be created now.
    creatable = len(fcontext_regex(pattern)) <= FILE_RULE_PATTERN_MAX
    if seen["type"] in FILE_CONTEXT_TYPES and creatable and not exposes:
        # Putting the rule back relabels the folder as the removal did (2.3), when it exists.
        relabel = base if len(steps) > 1 else None
        revert = {"action": "set-context", "pattern": pattern, "type": seen["type"], "relabelPath": relabel}
        revert_argvs = [build_set_file_context(pattern, seen["type"], binaries)]
        if relabel:
            revert_argvs.append(build_restorecon(base, True, binaries))
    return steps, _outcome(steps, revert, revert_argvs), binaries, run


def preview_remove_context(pattern, *, binaries=None, run=None, euid=None, readers=None):
    """The commands `remove_context` would run, once the preflight found the rule as local."""
    _, outcome, _, _ = _remove_context_plan(pattern, binaries, run, euid, readers)
    return {"ok": True, "messageKey": "", **outcome}


def remove_context(pattern, *, binaries=None, run=None, euid=None, env=None, readers=None):
    """`pkexec semanage fcontext -d pattern` and then `pkexec restorecon -R <base>`, same card.

    If the first fails the second never runs; if the second fails (or the system changed in
    between) the removal stays applied and the result is `partial` with a relabel `retry`.
    """
    steps, outcome, binaries, run = _remove_context_plan(pattern, binaries, run, euid, readers)
    again = {"action": "remove-context", "pattern": pattern}
    return _run_rule_steps(steps, outcome, binaries, run, env, readers, pattern_base(pattern), again,
                           ("selinux.context_removed", "selinux.context_removed_relabeled"))


def _plan_local_ports(local_ports):
    """The rules the interface handed back (already `decode_local_ports`), or None when it has none."""
    if local_ports is None:
        return None
    if not isinstance(local_ports, (list, tuple)) or len(local_ports) > MAX_LOCAL_PORTS:
        raise SelinuxError("selinux.action_invalid")
    if not all(isinstance(rule, (list, tuple)) and len(rule) == 3 for rule in local_ports):
        raise SelinuxError("selinux.action_invalid")
    try:
        return [port_rule(*rule) for rule in local_ports]
    except SelinuxError:
        raise SelinuxError("selinux.action_invalid") from None


def list_local_ports(*, binaries=None, run=None, euid=None, env=None):
    """The local port rules (`semanage port -l -C`) through one explicit Polkit confirmation.

    The policy store is only readable by root, so this is not part of the unprivileged preflight:
    the interface asks for it ("load the full customisations") and hands the answer back as
    `local_ports` to the port previews and changes. `rules` is a list of `{type, protocol, port}`
    (one per port or range; other protocols such as sctp are not listed). `command` is the exact
    command, as for every privileged action.
    """
    binaries, run = _start(binaries, euid, run)
    return _read_port_rules(build_list_local_ports(binaries), MAX_LOCAL_PORTS, binaries, run, env)


def _read_port_rules(argv, limit, binaries, run, env):
    """The rules `semanage port -l [-C]` prints, through one privileged read; at most `limit` of them."""
    outcome = {"command": preview_command(argv)}
    result = _launch(argv, SESSION_TIMEOUT_SECONDS, binaries, env, run)
    if result.timed_out:
        return {"ok": False, "messageKey": "selinux.timeout", **outcome}
    if result.truncated:
        return {"ok": False, "messageKey": "selinux.output_too_large", **outcome}
    if result.os_error or result.returncode != 0:
        return {"ok": False, "messageKey": "selinux.preflight.read_failed", **outcome}
    try:
        rules = _preflight().parse_local_ports(result.stdout.splitlines())
    except SelinuxError as error:
        return {"ok": False, "messageKey": error_key(str(error)), **outcome}
    if len(rules) > limit:  # more than can be handed back (or shown) as one answer
        return {"ok": False, "messageKey": "selinux.output_too_large", **outcome}
    return {"ok": True, "messageKey": "", **outcome,
            "rules": [{"type": kind, "protocol": protocol, "port": port} for kind, protocol, port in rules]}


def preview_list_local_ports(*, binaries=None, run=None, euid=None):
    """The command `list_local_ports` would run, without running it."""
    binaries, _ = _start(binaries, euid, run)
    return {"ok": True, "messageKey": "", "command": preview_command(build_list_local_ports(binaries))}


def list_policy_ports(*, binaries=None, run=None, euid=None, env=None):
    """The ports the whole policy labels (`semanage port -l`): a read, through one explicit Polkit read.

    The policy store is root-only for this listing too (as for the local rules), so it is the same
    kind of explicit action with its own confirmation, never a raise of the interface's own
    privileges. The answer is shown and, for a new port, handed back as `policy_ports` so the
    preflight can see the rules that already use it. Same shape as `list_local_ports`.
    """
    binaries, run = _start(binaries, euid, run)
    return _read_port_rules(build_list_policy_ports(binaries), MAX_POLICY_PORTS, binaries, run, env)


def preview_list_policy_ports(*, binaries=None, run=None, euid=None):
    """The command `list_policy_ports` would run, without running it."""
    binaries, _ = _start(binaries, euid, run)
    return {"ok": True, "messageKey": "", "command": preview_command(build_list_policy_ports(binaries))}


def list_permissive(*, binaries=None, run=None, euid=None, env=None):
    """The permissive domains (`semanage permissive -l`): a read, through one explicit Polkit read.

    Same kind of action as `list_policy_ports`: the policy store is root-only, so the interface asks
    for it with the exact command shown, never at start-up and never as a poll. `domains` is a list
    of `{name, kind}` (an empty list is a read that found none). A command that failed, timed out or
    was cut, or an output that does not parse, is an error with its command and no `domains`.
    """
    binaries, run = _start(binaries, euid, run)
    argv = build_list_permissive(binaries)
    outcome = {"command": preview_command(argv)}
    result = _launch(argv, SESSION_TIMEOUT_SECONDS, binaries, env, run)
    if result.timed_out:
        return {"ok": False, "messageKey": "selinux.timeout", **outcome}
    if result.truncated:
        return {"ok": False, "messageKey": "selinux.output_too_large", **outcome}
    if result.os_error or result.interrupted or result.returncode != 0:
        return {"ok": False, "messageKey": "selinux.permissive_read_failed", **outcome}
    try:
        domains = parse_permissive_domains(result.stdout)
    except SelinuxError as error:
        return {"ok": False, "messageKey": error_key(str(error)), **outcome}
    return {"ok": True, "messageKey": "", **outcome, "domains": domains}


def preview_list_permissive(*, binaries=None, run=None, euid=None):
    """The command `list_permissive` would run, without running it."""
    binaries, _ = _start(binaries, euid, run)
    return {"ok": True, "messageKey": "", "command": preview_command(build_list_permissive(binaries))}


def list_local_booleans(*, binaries=None, run=None, euid=None, env=None):
    """The booleans with a saved change (`semanage boolean -l -C`): a read, through one Polkit read.

    Same kind of action as `list_permissive`: the policy store is root-only, so the interface asks
    for it with the exact command shown, never at start-up and never as a poll. The sorted list of
    names (`names`) holds the booleans with a customization saved in the policy store (`setsebool -P`
    / `semanage boolean -m`; one saved with the default value is listed too). An empty list is a
    read that found none. A command that failed, timed out or was cut, or an output that does not
    parse, is an error with its command and no `names`.
    """
    binaries, run = _start(binaries, euid, run)
    argv = build_list_local_booleans(binaries)
    outcome = {"command": preview_command(argv)}
    result = _launch(argv, SESSION_TIMEOUT_SECONDS, binaries, env, run)
    if result.timed_out:
        return {"ok": False, "messageKey": "selinux.timeout", **outcome}
    if result.truncated:
        return {"ok": False, "messageKey": "selinux.output_too_large", **outcome}
    if result.os_error or result.interrupted or result.returncode != 0:
        return {"ok": False, "messageKey": "selinux.boolean_local_read_failed", **outcome}
    try:
        names = parse_local_booleans(result.stdout)
    except SelinuxError as error:
        return {"ok": False, "messageKey": error_key(str(error)), **outcome}
    return {"ok": True, "messageKey": "", **outcome, "names": names}


def preview_list_local_booleans(*, binaries=None, run=None, euid=None):
    """The command `list_local_booleans` would run, without running it."""
    binaries, _ = _start(binaries, euid, run)
    command = preview_command(build_list_local_booleans(binaries))
    return {"ok": True, "messageKey": "", "command": command}


def list_file_rules(*, binaries=None, run=None, euid=None, readers=None):
    """The local file rules (`file_contexts.local`), read as the user without running any program.

    `rules` is a list of `{pattern, fileType, context}`: `fileType` is `all` or the flag of the
    rule (`--`, `-d`, ...), and the context is the whole text. The file of the active policy is read
    exactly as the preflight reads it; no privilege is used and nothing is changed.
    """
    _require_user(euid)
    reader = _readers(readers, "read_text").get("read_text")
    return {"ok": True, "messageKey": "", "rules": _preflight().read_local_rule_list(reader)}


def _single_line(text):
    """The only line of `text` (without its end of line), or `selinux.read_failed`."""
    lines = text.splitlines()
    if len(lines) != 1:
        raise SelinuxError("selinux.read_failed")
    return lines[0]


def _context(text):
    """`text` when it is a SELinux context of the bounded grammar (or `<<none>>`), else `selinux.read_failed`."""
    if not _text(text) or not (text == NO_CONTEXT or (CONTEXT_RE.fullmatch(text) and text.count(":") >= 2)):
        raise SelinuxError("selinux.read_failed")
    return text


def _label_verification_output(result):
    """(stdout, exit code) of a finished `matchpathcon -V`, or a SelinuxError for what cannot be trusted.

    The program exits with 0 when the label is right and with 1 when it is not (or cannot be read)
    and prints the answer on stdout in both cases. Any other code, a timeout, a cut output or a
    failure to start it is a failed read.
    """
    if result.timed_out:
        raise SelinuxError("selinux.timeout")
    if result.truncated:
        raise SelinuxError("selinux.output_too_large")
    if result.os_error or result.returncode not in (0, 1):
        raise SelinuxError("selinux.read_failed")
    return result.stdout, result.returncode


def _label_reason(reason):
    """`reason` when it is the bounded printable text of a system error, else `selinux.read_failed`."""
    if not (_text(reason) and 0 < len(reason) <= LABEL_REASON_MAX and reason.isprintable()):
        raise SelinuxError("selinux.read_failed")
    return reason


def parse_label_verification(text, path, expected, returncode):
    """(status, actual) of the output of `matchpathcon -V PATH` that exited with `returncode`.

    Only four exact lines are accepted, each with the exit code the program gives it:
    `PATH verified.` (exit 0, `match`, `actual` is "": the comparison ignores the SELinux user, so
    the label on disk is not claimed to be the expected one) and, all of them with exit 1,
    `PATH has context ACTUAL, should be EXPECTED` (`mismatch`),
    `actual context unknown: REASON, should be EXPECTED` and `PATH error: REASON` (the path does not
    exist or cannot be read; both are `unknown`, `actual` is ""). The EXPECTED of a line must be the
    context that `matchpathcon -n` gave (`expected`). Any other text or code is
    `selinux.read_failed`; the contexts are checked, never trusted.
    """
    line = _single_line(text)
    if line == f"{path} verified.":
        if returncode != 0:
            raise SelinuxError("selinux.read_failed")
        return "match", ""
    if returncode != 1:
        raise SelinuxError("selinux.read_failed")
    prefix = f"{path} has context "
    if line.startswith(prefix):
        actual, separator, should = line[len(prefix):].partition(", should be ")
        if separator and _context(should) == expected and _context(actual) != expected:
            return "mismatch", actual
    prefix = "actual context unknown: "
    if line.startswith(prefix):
        reason, separator, should = line[len(prefix):].rpartition(", should be ")
        if separator and _context(should) == expected:
            _label_reason(reason)
            return "unknown", ""
    prefix = f"{path} error: "
    if line.startswith(prefix):
        _label_reason(line[len(prefix):])
        return "unknown", ""
    raise SelinuxError("selinux.read_failed")


def check_label(path, *, binaries=None, run=None, euid=None, readers=None):
    """Whether the label of `path` is the one the policy expects (`matchpathcon`), read-only, as the user.

    Two reads with a fixed argv, both without translation (`-N`, the raw contexts):
    `matchpathcon -N -n PATH` (the expected context) and `matchpathcon -N -V PATH` (it compares with
    the label on disk; exit 0 when it is right, 1 when it is not). The path has the grammar of every
    other action (below an allowed root, no `..`, no pattern), so it never starts with `-`;
    `matchpathcon` never changes a label. `status` is `match` (`current` is "": the comparison
    ignores the SELinux user, so the label on disk is not claimed to be the expected one),
    `mismatch` (`current` is the label on disk) or `unknown` (the label on disk could not be read,
    for instance because the path does not exist or cannot be read; `current` is "").

    `matchpathcon -V` resolves the real path before it reads the label and the rule, while `-n` and
    the `should be` of `-V` look the path up as it is written: with a symbolic link in any part of
    the path the two would describe different files. So, before anything runs, every component is
    read without following links (`lstat`, the reader of the preflight) and a link is refused as
    `selinux.path_symlink`; a component that does not exist ends the walk (the answer is `unknown`).
    """
    binaries, run = _start(binaries, euid, run)
    validate_path(path)
    program = binaries.get("matchpathcon")
    if not (_text(program) and program in MATCHPATHCON_PATHS):
        raise SelinuxError("selinux.unavailable")
    _preflight().check_no_link(path, **_readers(readers, "lstat"))
    expected = _context(_single_line(_output(
        run([program, "-N", "-n", path], timeout=TIMEOUT_SECONDS, limit=LABEL_OUTPUT_LIMIT))))
    text, code = _label_verification_output(
        run([program, "-N", "-V", path], timeout=TIMEOUT_SECONDS, limit=LABEL_OUTPUT_LIMIT))
    status, actual = parse_label_verification(text, path, expected, code)
    return {"ok": True, "messageKey": "", "path": path, "status": status, "current": actual,
            "expected": expected}


def _port_plan(protocol, port, port_type, binaries, run, euid, local_ports, policy_ports):
    """(argv, outcome, binaries, run) for `semanage port -a` after the preflight.

    The rules `local_ports` and `policy_ports` (from `list_local_ports` and `list_policy_ports`)
    are required: applying never asks Polkit a second time for them, so without them the preflight
    refuses the change (`selinux.preflight.ports_not_loaded`).
    """
    binaries, run = _start(binaries, euid, run)
    argv = build_set_port(protocol, port, port_type, binaries)
    revert = [build_remove_port(protocol, port, binaries)]
    _preflight().check_port_add(protocol, port, binaries, run, _plan_local_ports(local_ports),
                                _plan_local_ports(policy_ports))
    outcome = _outcome([argv], {"action": "remove-port", "protocol": protocol, "port": port}, revert)
    return argv, outcome, binaries, run


def preview_port(protocol, port, port_type, *, binaries=None, run=None, euid=None, local_ports=None,
                 policy_ports=None):
    """The command `set_port` would run, after the preflight and without privileges."""
    _, outcome, _, _ = _port_plan(protocol, port, port_type, binaries, run, euid, local_ports, policy_ports)
    return {"ok": True, "messageKey": "", **outcome}


def set_port(protocol, port, port_type, *, binaries=None, run=None, euid=None, env=None, local_ports=None,
             policy_ports=None):
    """`pkexec semanage port -a -t type -p protocol port`; revert is `port -d` (no extra step).

    The preflight compares the port with the rules of both lists, which `semanage` cannot be relied
    on to do (it may modify an existing rule instead of refusing it).
    """
    argv, outcome, binaries, run = _port_plan(protocol, port, port_type, binaries, run, euid, local_ports,
                                              policy_ports)
    return _run_one(argv, CONTEXT_TIMEOUT_SECONDS, "selinux.port_failed", "selinux.port_applied",
                    outcome, binaries, run, env)


def _remove_port_plan(protocol, port, binaries, run, euid, local_ports):
    """(argv, outcome, binaries, run) for `semanage port -d`; a rule of `local_ports` gives the revert."""
    binaries, run = _start(binaries, euid, run)
    argv = build_remove_port(protocol, port, binaries)
    seen = _preflight().check_port_remove(protocol, port, binaries, run, _plan_local_ports(local_ports))
    revert, revert_argvs = None, []
    if seen["type"] in PORT_TYPES:
        revert = {"action": "set-port", "protocol": protocol, "port": port, "type": seen["type"]}
        revert_argvs = [build_set_port(protocol, port, seen["type"], binaries)]
    return argv, _outcome([argv], revert, revert_argvs), binaries, run


def preview_remove_port(protocol, port, *, binaries=None, run=None, euid=None, local_ports=None):
    """The command `remove_port` would run, once the preflight found the rule in `local_ports`."""
    _, outcome, _, _ = _remove_port_plan(protocol, port, binaries, run, euid, local_ports)
    return {"ok": True, "messageKey": "", **outcome}


def remove_port(protocol, port, *, binaries=None, run=None, euid=None, env=None, local_ports=None):
    """`pkexec semanage port -d -p protocol port`; `semanage` itself refuses a rule of the policy."""
    argv, outcome, binaries, run = _remove_port_plan(protocol, port, binaries, run, euid, local_ports)
    return _run_one(argv, CONTEXT_TIMEOUT_SECONDS, "selinux.port_failed", "selinux.port_removed",
                    outcome, binaries, run, env)


def _relabel_plan(path, scope, binaries, run, euid, readers):
    """(argv, outcome, binaries, run) for `restorecon`; `scope` is `recursive` (-R) or `single`."""
    binaries, run = _start(binaries, euid, run)
    if not _text(scope) or scope not in RELABEL_SCOPES:
        raise SelinuxError("selinux.action_invalid")
    recursive = scope == "recursive"
    argv = build_restorecon(path, recursive, binaries)
    _preflight().check_relabel(path, recursive, binaries, run, **_readers(readers, "lstat", "read_mounts"))
    # restorecon keeps no copy of the old labels: there is nothing to revert automatically.
    return argv, _outcome([argv]), binaries, run


def preview_relabel(path, scope, *, binaries=None, run=None, euid=None, readers=None):
    """The command `relabel` would run, after the preflight and without privileges."""
    _, outcome, _, _ = _relabel_plan(path, scope, binaries, run, euid, readers)
    return {"ok": True, "messageKey": "", **outcome}


def relabel(path, scope, *, binaries=None, run=None, euid=None, env=None, readers=None):
    """`pkexec restorecon [-R] path`: applies the current policy; the preflight runs just before.

    Its output is drained and dropped, never limited: a tree with many files cannot get the process
    killed half way through the relabel.
    """
    argv, outcome, binaries, run = _relabel_plan(path, scope, binaries, run, euid, readers)
    return _run_one(argv, RELABEL_TIMEOUT_SECONDS, "selinux.relabel_failed", "selinux.relabel_applied",
                    outcome, binaries, run, env, discard=True)


# ---- Denial alerts (sealert), the fix of a safe suggestion and the return to enforcing ----------

def _alerts_module():
    """The parser and adapter of `sealert`, imported when first needed (it imports this one)."""
    from . import selinux_alerts  # circular at import time otherwise
    return selinux_alerts


def list_alerts(*, binaries=None, run=None, euid=None):
    """The alerts of `sealert -l '*'`, each suggestion already classified. Read-only, as the user.

    Without `sealert` nothing runs and the answer names its package. The output is read as bytes,
    without a pty and without translating line ends: a CR stays in its command, which therefore is
    never `safe`. The booleans are read only when there are alerts, to know which names exist;
    without that list no boolean suggestion is `safe`.
    """
    binaries, run = _start(binaries, euid, run)
    path = (binaries or {}).get("sealert")
    if not (_text(path) and path in SEALERT_PATHS):
        return {"ok": False, "messageKey": "selinux.alerts_missing", "package": ALERTS_PACKAGE,
                "installHint": "sudo dnf install " + ALERTS_PACKAGE}
    alerts_module = _alerts_module()
    result = run([path, "-l", "*"], timeout=ALERTS_TIMEOUT_SECONDS, limit=ALERTS_OUTPUT_LIMIT, partial=True)
    # Past the limit the output is only a start: the alerts read whole are kept (newest first, as the
    # parser orders them) and `truncated` is set.
    cut = bool(result.truncated and not result.timed_out and not result.os_error)
    output = result.stdout if cut else _output(result)
    parsed = alerts_module.parse_sealert_output(output, cut=cut)
    if cut and not parsed["ok"] and parsed["messageKey"] == alerts_module.INPUT_TOO_LARGE:
        raise SelinuxError("selinux.output_too_large")
    if not parsed["ok"]:
        # The keys of the parser are not error keys of this module: the interface gets one of ours.
        raise SelinuxError("selinux.alerts_unreadable")
    known = []
    if parsed["alerts"]:
        current = read_booleans(binaries=binaries, run=run, euid=euid)
        known = [entry["name"] for entry in current["booleans"]]
    # The accounts are asked when a suggestion needs them (never otherwise) and once for the whole list.
    validators = {"known_names": known, "accounts": AccountsSnapshot()}
    for alert in parsed["alerts"]:
        alert["suggestions"] = alerts_module.classify_alert_suggestions(alert, validators)
    return {"ok": True, "status": "ok", "messageKey": parsed["messageKey"], "alerts": parsed["alerts"],
            "total": parsed["total"], "truncated": parsed["truncated"]}


def _alert_fix(label_rule, suggestion):
    """The typed fields of the one suggestion the interface hands back, only when it is `safe`.

    `label_rule` is "true" or "false": what `list_alerts` said of the alert. The text is adapted and
    validated again here; that a boolean exists is checked against the system by the change itself.
    """
    if not _text(label_rule) or label_rule not in ("true", "false") or not _text(suggestion):
        raise SelinuxError("selinux.action_invalid")
    alerts_module = _alerts_module()
    adapted = alerts_module.adapt_suggestion(suggestion)
    known = []
    if adapted["kind"] == "safe" and adapted["fields"]["operation"] == "boolean":
        known = [adapted["fields"]["name"]]
    (result,) = alerts_module.classify_alert_suggestions(
        {"suggestions": [suggestion], "labelRule": label_rule == "true"}, {"known_names": known})
    if result["kind"] != "safe":
        raise SelinuxError("selinux.alert_not_applicable")
    return result["fields"]


def _refuse_port_lists_of_other_fix(fields, local_ports, policy_ports):
    """Only a port suggestion takes the rules of the ports: any other one refuses them."""
    if fields["operation"] != "port" and (local_ports is not None or policy_ports is not None):
        raise SelinuxError("selinux.action_invalid")


def _boolean_fix_scope(fields):
    return "permanent" if fields["persistent"] else "session"


def preview_alert_fix(label_rule, suggestion, *, binaries=None, run=None, euid=None, readers=None,
                      local_ports=None, policy_ports=None):
    """What `apply_alert_fix` would run for one safe suggestion. Runs only the reads of its checks.

    `local_ports` and `policy_ports` are only used (and then required) by a port suggestion; any
    other one refuses them (`selinux.action_invalid`).
    """
    _require_user(euid)
    fields = _alert_fix(label_rule, suggestion)
    _refuse_port_lists_of_other_fix(fields, local_ports, policy_ports)
    binaries, run = _start(binaries, euid, run)
    operation = fields["operation"]
    if operation == "boolean":
        name, value, scope = fields["name"], fields["value"], _boolean_fix_scope(fields)
        result = preview_boolean(name, value, scope, binaries=binaries, run=run, euid=euid)
        if result["ok"]:
            previous, revert, revert_argvs = result["previousValue"], None, []
            # A way back that cannot work is not offered (see `can_revert_boolean`).
            if previous != value and can_revert_boolean(name, value, previous, fields["persistent"]):
                revert = {"action": "set-boolean", "name": name, "value": previous, "scope": scope}
                revert_argvs = [build_set_boolean(name, previous, fields["persistent"], [name], binaries)]
            result.update(commands=[result["command"]], revert=revert,
                          revertCommands=[preview_command(argv) for argv in revert_argvs])
    elif operation == "restorecon":
        result = preview_relabel(fields["path"], "recursive" if fields["recursive"] else "single",
                                 binaries=binaries, run=run, euid=euid, readers=readers)
    elif operation == "fcontext":
        # The relabel that goes with a rule is our own, derived from its pattern.
        result = preview_context(fields["pattern"], fields["type"], pattern_base(fields["pattern"]),
                                 binaries=binaries, run=run, euid=euid, readers=readers)
    else:
        result = preview_port(fields["protocol"], fields["port"], fields["type"], binaries=binaries, run=run,
                              euid=euid, local_ports=local_ports, policy_ports=policy_ports)
    return {**result, "operation": operation}


def apply_alert_fix(label_rule, suggestion, *, binaries=None, run=None, euid=None, env=None, readers=None,
                    local_ports=None, policy_ports=None):
    """Apply one safe suggestion through the same validated change the other pages use.

    The argv is built from the typed fields with the detected binaries; no text of `sealert` is
    ever run. `local_ports` and `policy_ports` are only used (and then required) by a port suggestion;
    any other one refuses them (`selinux.action_invalid`).
    """
    _require_user(euid)
    fields = _alert_fix(label_rule, suggestion)
    _refuse_port_lists_of_other_fix(fields, local_ports, policy_ports)
    operation = fields["operation"]
    options = {"binaries": binaries, "run": run, "euid": euid, "env": env}
    if operation == "boolean":
        result = set_boolean(fields["name"], fields["value"], _boolean_fix_scope(fields), **options)
    elif operation == "restorecon":
        result = relabel(fields["path"], "recursive" if fields["recursive"] else "single",
                         readers=readers, **options)
    elif operation == "fcontext":
        result = set_context(fields["pattern"], fields["type"], pattern_base(fields["pattern"]),
                             readers=readers, **options)
    else:
        result = set_port(fields["protocol"], fields["port"], fields["type"], local_ports=local_ports,
                          policy_ports=policy_ports, **options)
    return {**result, "operation": operation}


def build_set_enforcing(binaries):
    """The only change of mode this module can build: to enforcing, never the other way. Pure."""
    pkexec, setenforce = _privileged_tools(binaries, "setenforce", SETENFORCE_PATHS)
    return [pkexec, setenforce, "1"]


def _enforcing_plan(binaries, run, euid):
    """(argv, binaries, run); the mode is read right before and must be permissive."""
    binaries, run = _start(binaries, euid, run)
    if _preflight().check_mode(binaries, run) != "permissive":
        raise SelinuxError("selinux.enforcing_unchanged")
    return build_set_enforcing(binaries), binaries, run


def preview_set_enforcing(*, binaries=None, run=None, euid=None):
    """The command `set_enforcing` would run; only the mode is read."""
    argv, _, _ = _enforcing_plan(binaries, run, euid)
    return {"ok": True, "messageKey": "", "command": preview_command(argv)}


def set_enforcing(*, binaries=None, run=None, euid=None, env=None):
    """Return from permissive to enforcing mode (until restart) through pkexec."""
    argv, binaries, run = _enforcing_plan(binaries, run, euid)
    failure = _step_failure(_launch(argv, SESSION_TIMEOUT_SECONDS, binaries, env, run, False),
                            "selinux.mode_failed")
    return {"ok": not failure, "messageKey": failure or "selinux.enforcing_applied",
            "command": preview_command(argv)}
