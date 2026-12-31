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
import re
import shutil
import signal
import subprocess
import time
from contextlib import ExitStack, contextmanager
from pathlib import Path
from tempfile import NamedTemporaryFile

# The callers wait longer than the sum of these; VALIDATE_TIMEOUT covers every file together.
LOCK_TIMEOUT = 10  # for the callers that give up on the configuration lock
QUERY_TIMEOUT = 3
VALIDATE_TIMEOUT = 10
RELOAD_TIMEOUT = 12
# Sway ignores the result of `include`, so the exit status alone misses errors in
# included files; the lines it logs for them do not.
CONFIG_ERRORS = (b"Error on line", b"Error(s) loading config!")
# Bounds of what `error_lines` hands to the interface. Even with every character outside the
# BMP, that stays within the output that LocalRunner accepts.
ERROR_LINES = 20
ERROR_WIDTH = 400
# Sway starts a backend and a renderer even to validate: these need no seat and no GPU.
VALIDATE_ENVIRONMENT = {"WLR_BACKENDS": "headless", "WLR_RENDERER": "pixman"}
START_FAILED = "sway.validate_start_failed"
INTERRUPTED = "sway.interrupted"
STOP_SIGNALS = (signal.SIGTERM, signal.SIGHUP, signal.SIGINT)
PROC = Path("/proc")


@contextmanager
def deferred_stop(on_signal=None):
    """Hold back the signals that would end the process between a write and its check.

    Yields the list of those received, so that the caller puts the previous files back
    and empties it. One left unanswered is delivered when the block ends.
    Ignored signals stay ignored. `on_signal` is told of each one as it arrives, and must not raise.
    """
    received = []
    previous = {}

    def hold(number, _frame):
        received.append(number)
        if on_signal is not None:
            on_signal(number)

    try:
        for signum in STOP_SIGNALS:
            if signal.getsignal(signum) != signal.SIG_IGN:
                previous[signum] = signal.signal(signum, hold)
        yield received
    finally:
        # Blocked meanwhile: a handler already back must not raise and leave the others unrestored.
        mask = signal.pthread_sigmask(signal.SIG_BLOCK, STOP_SIGNALS)
        try:
            for signum, handler in previous.items():
                signal.signal(signum, handler)
        finally:
            signal.pthread_sigmask(signal.SIG_SETMASK, mask)
        if received:
            signal.raise_signal(received[0])


@contextmanager
def candidate_file(path, content):
    """`content` in a temporary file beside `path`, where Sway resolves relative includes from.

    Checked before `path` is written, a rejected text is never put in place, not even if the
    process is killed. Yields None when no file can be written there: the check after
    writing still applies.
    """
    with ExitStack() as stack:
        try:
            candidate = stack.enter_context(
                NamedTemporaryFile(dir=path.parent, prefix=".swayshell-check-", suffix=".conf"))
        except OSError:
            candidate = None
        # Outside the handler: an error of the `with` body must not carry this OSError as its __context__.
        if candidate is None:
            yield None
            return
        candidate.write(content)
        candidate.flush()
        yield Path(candidate.name)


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


def error_lines(output):
    """What Sway logged about each wrong line: without the log prefix, bounded and printable."""
    lines = []
    for line in output.split(b"\n"):
        start = line.find(CONFIG_ERRORS[0])
        if start >= 0 and len(lines) < ERROR_LINES:
            text = line[start:].decode(errors="replace")[:ERROR_WIDTH]
            lines.append("".join(char if char.isprintable() else " " for char in text))
    return lines


def validate_config(config, deadline=None, errors=None):
    """Run `sway --validate` on a configuration file without loading it.

    The list `errors`, when given, receives the lines Sway reports as wrong.
    """
    sway = shutil.which("sway")
    if not sway:
        return "sway.validate_unavailable"
    if deadline is None:
        deadline = time.monotonic() + VALIDATE_TIMEOUT
    try:
        result = run_validator(sway, config, deadline)
        if any(line in result.stderr for line in CONFIG_ERRORS):
            if errors is not None:
                errors.extend(error_lines(result.stderr))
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


def names_config(argument):
    """Whether this command line argument of Sway is its `-c`/`--config` option."""
    if argument.startswith(b"--"):
        name = argument.split(b"=", 1)[0]
        return len(name) > 2 and b"--config".startswith(name)
    if argument.startswith(b"-"):
        for flag in argument[1:]:
            if flag == ord("D"):
                break  # the rest is the name of a debug flag
            if flag == ord("c"):
                return True
    return False


def started_with_config():
    """Whether the running Sway was started with `-c`; None when its command line cannot be read."""
    socket = re.fullmatch(r"sway-ipc\.\d+\.(\d+)\.sock", Path(os.environ.get("SWAYSOCK", "")).name)
    if not socket:
        return None
    try:
        command = (PROC / socket[1] / "cmdline").read_bytes()
    except OSError:
        return None
    return any(map(names_config, command.split(b"\0")[1:])) if command else None


def reload_sources(replaced=None):
    """The files a reload of the running session may read; none when it reports no file.

    The loaded file only matters while a reload still reads it: without `-c` it may
    have moved or lost its turn.
    """
    current = loaded_config()
    if current is None:
        return ()
    given = started_with_config()
    if given:
        return (current,)
    preferred = preferred_config(current, replaced)
    if given is None:
        # Not known whether `-c` was used: both have to pass.
        return tuple(filter(None, (current, preferred)))
    return (preferred or current,)


def check_copies(path, content):
    """Check `content` as the future included file `path`, so that a rejected text is never put in place.

    It is checked inside the configuration, whose variables it may use: a copy of each file
    a reload reads includes a copy of `content`. Where the inclusion is not written there as
    such, the check after writing has to do.
    """
    # The whole path only: `keybindings.conf.local` or `keybindings.conf.d/*` are other files.
    included = re.compile(rb"""(?<![^\s"'])""" + re.escape(os.fsencode(path)) + rb"""(?![^\s"'])""")
    sources = reload_sources()
    deadline = time.monotonic() + VALIDATE_TIMEOUT  # one for every copy: the caller waits for the total
    for source in sources:
        try:
            text = source.read_bytes()
        except OSError:
            continue
        if not included.search(text):
            continue
        with candidate_file(path, content) as new_file:
            if new_file is None:
                continue
            with candidate_file(source, included.sub(lambda _: os.fsencode(new_file), text)) as candidate:
                if candidate is None:
                    continue
                result = check_reload(candidate, replaced=source, deadline=deadline)
        if blocks(result):
            return result
    return ""


def check_reload(written=None, *, replaced=None, deadline=None, errors=None):
    """Validate the files a reload would read and the one just `written`.

    `replaced` is a file that `written` is about to take the place of. A `deadline` is
    shared between several calls; without one, this call gets VALIDATE_TIMEOUT.
    """
    sources = (*reload_sources(replaced), written)
    configs = dict.fromkeys(path for path in sources if path and path != replaced and path.exists())
    if not configs:
        return "sway.validate_unavailable"
    if deadline is None:
        deadline = time.monotonic() + VALIDATE_TIMEOUT
    return next(filter(None, (validate_config(config, deadline, errors) for config in configs)), "")


def reload_config(written=None, *, errors=None):
    """Validate and then reload the running Sway session."""
    result = check_reload(written, errors=errors)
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
