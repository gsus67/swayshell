"""Read-only SELinux backend: status summary and boolean list.

Only the closed list of official binaries (`sestatus`, `getenforce`, `getsebool`) is
used, found by absolute path (never through PATH). Every command runs without a shell,
with a fixed argv, a timeout, a minimal `LC_ALL=C` environment and bounded output.
Nothing runs on import, nothing is written and no change of mode or boolean exists in
this module: it never disables SELinux. Parsing is strict: whatever does not match the
expected grammar is discarded instead of guessed.
"""

from dataclasses import dataclass
import os
import re
import selectors
import subprocess
import time

SESTATUS_PATHS = ("/usr/sbin/sestatus", "/usr/bin/sestatus")
GETENFORCE_PATHS = ("/usr/sbin/getenforce", "/usr/bin/getenforce")
GETSEBOOL_PATHS = ("/usr/sbin/getsebool", "/usr/bin/getsebool")
BINARY_PATHS = {
    "sestatus": SESTATUS_PATHS,
    "getenforce": GETENFORCE_PATHS,
    "getsebool": GETSEBOOL_PATHS,
}

TIMEOUT_SECONDS = 10
OUTPUT_LIMIT = 256 * 1024
MAX_BOOLEANS = 2048
COMMAND_ENV = {"LC_ALL": "C", "LANG": "C"}

MODES = ("enforcing", "permissive", "disabled")
GETENFORCE_MODES = {"Enforcing": "enforcing", "Permissive": "permissive", "Disabled": "disabled"}
SESTATUS_KEYS = ("SELinux status", "Loaded policy name", "Current mode", "Mode from config file")

BOOLEAN_LINE_RE = re.compile(r"([A-Za-z][A-Za-z0-9_]{0,127}) --> (on|off)", re.ASCII)
SESTATUS_LINE_RE = re.compile(r"([A-Za-z][A-Za-z ]{0,62}[A-Za-z]):[ \t]+([ -~]{1,128})", re.ASCII)
POLICY_NAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}", re.ASCII)


class SelinuxError(ValueError):
    """Failure identified by an i18n message key."""


# The only keys an error may carry towards the interface (the QML service has the same list).
ERROR_KEYS = frozenset({
    "selinux.read_failed", "selinux.timeout", "selinux.output_too_large",
    "selinux.root_unsupported", "selinux.action_invalid", "selinux.unavailable",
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


def run_argv(argv, *, timeout=TIMEOUT_SECONDS, limit=OUTPUT_LIMIT):
    """Run a fixed argv without a shell, with a minimal environment, a deadline and bounded output."""
    try:
        process = subprocess.Popen(  # noqa: S603 - fixed absolute executables and list argv, no shell
            list(argv),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env=dict(COMMAND_ENV),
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
            process.kill()
        process.stdout.close()
        process.wait()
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
    present = {name: bool(binaries.get(name)) for name in BINARY_PATHS}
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
