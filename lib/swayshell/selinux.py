"""SELinux backend: status summary, boolean list and the validated change of one boolean.

Only the closed list of official binaries (`sestatus`, `getenforce`, `getsebool`, `setsebool`,
`pkexec` and `systemd-run`) is used, found by absolute path (never through PATH). Every command runs without
a shell, with a fixed argv, a timeout, a minimal `LC_ALL=C` environment and bounded output.
Nothing runs on import. The only change this module can build is `setsebool [-P] <name>
<on|off>` for a boolean that `getsebool -a` lists, through pure functions with no input or
output; there is no way to change the SELinux mode, so it never disables SELinux. Parsing and
validation are strict: whatever does not match the expected grammar is rejected instead of
guessed. The validated argv is what the preview shows; when `systemd-run` exists the same argv is
only carried inside a transient user unit (the service has NoNewPrivileges, which blocks the
setuid `pkexec`), so the executed command is exactly the previewed one after `--`.
"""

import contextlib
from dataclasses import dataclass
import os
import re
import selectors
import shlex
import subprocess
import time

SESTATUS_PATHS = ("/usr/sbin/sestatus", "/usr/bin/sestatus")
GETENFORCE_PATHS = ("/usr/sbin/getenforce", "/usr/bin/getenforce")
GETSEBOOL_PATHS = ("/usr/sbin/getsebool", "/usr/bin/getsebool")
SETSEBOOL_PATHS = ("/usr/sbin/setsebool", "/usr/bin/setsebool")
PKEXEC_PATHS = ("/usr/bin/pkexec",)
SYSTEMD_RUN_PATHS = ("/usr/bin/systemd-run",)
BINARY_PATHS = {
    "sestatus": SESTATUS_PATHS,
    "getenforce": GETENFORCE_PATHS,
    "getsebool": GETSEBOOL_PATHS,
    "setsebool": SETSEBOOL_PATHS,
    "pkexec": PKEXEC_PATHS,
    "systemd_run": SYSTEMD_RUN_PATHS,
}
# The binaries the read-only summary reports (its JSON shape does not change with the write tools).
READ_BINARIES = ("sestatus", "getenforce", "getsebool")

TIMEOUT_SECONDS = 10
SESSION_TIMEOUT_SECONDS = 75
PERMANENT_TIMEOUT_SECONDS = 160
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
POLICY_NAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}", re.ASCII)


class SelinuxError(ValueError):
    """Failure identified by an i18n message key."""


# The only keys an error may carry towards the interface (the QML service has the same list).
ERROR_KEYS = frozenset({
    "selinux.read_failed", "selinux.timeout", "selinux.output_too_large",
    "selinux.root_unsupported", "selinux.action_invalid", "selinux.unavailable",
    "selinux.boolean_invalid", "selinux.boolean_unknown", "selinux.privilege_unavailable",
    "selinux.apply_failed", "selinux.boolean_unchanged",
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


def run_argv(argv, *, timeout=TIMEOUT_SECONDS, limit=OUTPUT_LIMIT, env=None):
    """Run a fixed argv without a shell, with a minimal environment, a deadline and bounded output.

    `env` replaces the minimal `COMMAND_ENV`; only the wrapped privileged command passes one.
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
                size += len(chunk)
                if size > limit:
                    truncated = True
                    break
                chunks.append(chunk)
        if not (timed_out or truncated):
            try:
                process.wait(timeout=max(deadline - time.monotonic(), 0.01))
            except subprocess.TimeoutExpired:
                timed_out = True
    except OSError:
        return CommandResult(-2, os_error=True)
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
        return CommandResult(-1, truncated=truncated, timed_out=timed_out)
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
    if result.os_error or result.returncode != 0:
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


def build_set_boolean(name, value, persistent, known_names, binaries):
    """The exact argv `[pkexec, setsebool, (-P,) name, value]` with detected absolute paths.

    Pure. `persistent` must be a real bool: `-P` is the only flag and is added only when True.
    """
    if not isinstance(persistent, bool):
        raise SelinuxError("selinux.boolean_invalid")
    valid_name, valid_value = validate_boolean(name, value, known_names)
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


def wrap_privileged(argv, binaries, env=None):
    """`argv` carried inside a transient user unit when `systemd-run` is known; otherwise unchanged.

    Transport only: everything after `--` is the validated argv, untouched. `--expand-environment=no`
    keeps systemd from interpreting any `%` or `$` in it.
    """
    systemd_run = binaries.get("systemd_run") if isinstance(binaries, dict) else ""
    if not (isinstance(systemd_run, str) and systemd_run in SYSTEMD_RUN_PATHS):
        return list(argv)
    source = _session_source(env)
    session = ["".join(("--setenv=", key, "=", source[key])) for key in SESSION_ENV_KEYS if source.get(key)]
    return [systemd_run, "--user", "--pipe", "--quiet", "--collect", "--wait", "--expand-environment=no",
            "-p", "Type=exec", *session, "--setenv=LC_ALL=C", "--setenv=LANG=C", "--", *argv]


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
    permanent change always shows its command.
    """
    argv, previous, _ = _boolean_plan(name, value, scope, binaries, run, euid)
    if scope == "session" and previous == value:
        return {"ok": False, "messageKey": "selinux.boolean_unchanged", "previousValue": previous}
    return {"ok": True, "messageKey": "", "command": preview_command(argv), "previousValue": previous}


def set_boolean(name, value, scope, *, binaries=None, run=None, euid=None, env=None):
    """Change one boolean with `pkexec setsebool [-P]`; validated again right before it runs.

    `previousValue` is the value read before the change, for the offered reversion. A session change
    to the value it already has runs nothing (`selinux.boolean_unchanged`); a permanent one always
    runs, because the running value does not tell the persistent one. `command` is the validated
    argv; what executes is that same argv wrapped by `wrap_privileged` (transport only), launched
    with `wrapped_environment` so `systemd-run --user` reaches the user bus. The deadline applies
    to an injected `run` too. After a timeout the change may still have been applied (`selinux.timeout` carries
    `command` and `previousValue` so the interface can say so).
    """
    argv, previous, binaries = _boolean_plan(name, value, scope, binaries, run, euid)
    if scope == "session" and previous == value:
        return {"ok": False, "messageKey": "selinux.boolean_unchanged", "previousValue": previous}
    timeout = PERMANENT_TIMEOUT_SECONDS if scope == "permanent" else SESSION_TIMEOUT_SECONDS
    bus_env = wrapped_environment(binaries, env)
    options = {} if bus_env is None else {"env": bus_env}
    result = (run or run_argv)(wrap_privileged(argv, binaries, env), timeout=timeout, **options)
    outcome = {"command": preview_command(argv), "previousValue": previous}
    if result.timed_out:
        return {"ok": False, "messageKey": "selinux.timeout", **outcome}
    if result.os_error or result.returncode != 0:
        return {"ok": False, "messageKey": "selinux.apply_failed", **outcome}
    return {"ok": True, "messageKey": "selinux.boolean_applied", **outcome}
