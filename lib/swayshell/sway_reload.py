"""Check a Sway configuration before asking Sway to load it.

`swaymsg reload` answers success even when the file has syntax errors, so whoever
writes Sway configuration checks it here before reloading and puts the previous
file back when the check fails. Results are i18n keys; an empty string means
success. `sway.validate_start_failed` is a notice, not a failure: Sway could not
start to check anything, so the configuration is not to blame and nothing is
held back.
"""

import json
import os
from pathlib import Path
import shutil
import subprocess
import time

# The callers wait longer than the sum of these; VALIDATE_TIMEOUT covers every file together.
QUERY_TIMEOUT = 3
VALIDATE_TIMEOUT = 10
RELOAD_TIMEOUT = 12
# Sway ignores the result of `include`, so the exit status alone misses errors in
# included files; the lines it logs for them do not.
CONFIG_ERRORS = (b"Error on line", b"Error(s) loading config!")
# Sway starts a backend and a renderer even to validate: these need no seat and no GPU.
VALIDATE_ENVIRONMENT = {"WLR_BACKENDS": "headless", "WLR_RENDERER": "pixman"}
START_FAILED = "sway.validate_start_failed"


def blocks(result):
    """Whether this result means the reload must not happen or did not happen."""
    return result not in ("", START_FAILED)


def in_session():
    """Whether `swaymsg` has a session to talk to; without one nothing gets reloaded."""
    return bool(os.environ.get("SWAYSOCK"))


def loaded_config():
    """The file the running Sway session loaded."""
    swaymsg = shutil.which("swaymsg")
    if not swaymsg:
        return None
    try:
        result = subprocess.run(  # noqa: S603 - resolved executable and constant arguments
            [swaymsg, "-r", "-t", "get_version"], capture_output=True, timeout=QUERY_TIMEOUT, check=True,
        )
        path = json.loads(result.stdout)["loaded_config_file_name"]
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError):
        return None
    return Path(path) if isinstance(path, str) and os.path.isabs(path) else None


def run_validator(sway, config, deadline):
    return subprocess.run(  # noqa: S603 - resolved executable and separately passed path
        [sway, "--validate", "-c", str(config)], env={**os.environ, **VALIDATE_ENVIRONMENT},
        stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=max(deadline - time.monotonic(), 0),
        check=False,
    )


def validate_config(config, deadline=None):
    """Run `sway --validate` on a configuration file without loading it."""
    sway = shutil.which("sway")
    if not sway:
        return "sway.validate_unavailable"
    if deadline is None:
        deadline = time.monotonic() + VALIDATE_TIMEOUT
    try:
        result = run_validator(sway, config, deadline)
        if any(line in result.stderr for line in CONFIG_ERRORS):
            return "sway.config_invalid"
        if result.returncode == 0:
            return ""
        # No configuration error was logged: an empty file tells whether Sway starts at all.
        empty = run_validator(sway, os.devnull, deadline)
    except subprocess.TimeoutExpired:
        return "sway.validate_timeout"
    except OSError:
        return "sway.validate_unavailable"
    return "sway.config_invalid" if empty.returncode == 0 else START_FAILED


def search_paths():
    """Where Sway looks for its configuration when it is not started with `-c`, in order."""
    home = Path.home()
    xdg = os.environ.get("XDG_CONFIG_HOME", "")
    base = Path(xdg) if os.path.isabs(xdg) else home / ".config"
    return (home / ".sway/config", base / "sway/config", home / ".i3/config", base / "i3/config",
            Path("/etc/sway/config"), Path("/etc/i3/config"))


def preferred_config(current, replaced=None):
    """The file a reload searches out, which may be newer than the `current` one.

    A loaded file outside the search paths was given with `-c` and is read again.
    `replaced` counts as present: it is about to be written.
    """
    paths = search_paths()
    if current not in paths:
        return None
    return next((path for path in paths if path == replaced or path.is_file()), None)


def check_reload(written=None, *, replaced=None):
    """Validate the file a reload would read and the one just `written`.

    `replaced` is a file that `written` is about to take the place of.
    """
    current = loaded_config()
    # The loaded file only matters while a reload still reads it: it may have moved or lost its turn.
    source = (preferred_config(current, replaced) or current) if current else None
    configs = dict.fromkeys(path for path in (source, written) if path and path != replaced and path.exists())
    if not configs:
        return "sway.validate_unavailable"
    deadline = time.monotonic() + VALIDATE_TIMEOUT
    return next(filter(None, (validate_config(config, deadline) for config in configs)), "")


def reload_config(written=None):
    """Validate and then reload the running Sway session."""
    result = check_reload(written)
    if blocks(result):
        return result
    return result if reload_session() else "sway.reload_failed"


def reload_session():
    """Ask the running Sway to reload; False when it did not."""
    swaymsg = shutil.which("swaymsg")
    if not swaymsg:
        return False
    try:
        reloaded = subprocess.run(  # noqa: S603 - resolved executable and constant arguments
            [swaymsg, "reload"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            timeout=RELOAD_TIMEOUT, check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return reloaded.returncode == 0
