"""Named transient user units for privileged commands, so a deadline or a cut reaches the unit too.

Killing the `systemd-run` client does not end the unit it started: `pkexec` stays in it and can still
apply the change later. The unit therefore gets a name, a limit kept by the user manager (in case the
caller itself is killed) and an explicit stop when the caller's deadline passes or the command is cut
off (a signal, a failed read or too much output).

The stop is only known to reach what still runs as the user (`pkexec` waiting for the password).
Nothing here assumes it ends a process that already runs as root: after a deadline or a cut the result
of a change is uncertain and the state has to be read again.
"""

import secrets
import sys
import syslog

SYSTEMCTL = "/usr/bin/systemctl"
SYSTEMD_RUN = "/usr/bin/systemd-run"
UNIT_PREFIX = "swayshell-priv-"
# The manager's limit comes after the caller's, which is the one that reports the result.
BACKSTOP_SECONDS = 5
STOP_SECONDS = 5
STOP_CLIENT_SECONDS = 10
# `systemctl stop` statuses that leave nothing running: done, or 5 (unit not loaded: it had already
# ended and `--collect` removed it).
STOP_DONE = (0, 5)


def unit_flags(timeout):
    """`systemd-run` options that name a new unit and bound it, for a caller deadline of `timeout`."""
    return ["".join(("--unit=", UNIT_PREFIX, secrets.token_hex(8), ".service")),
            "-p", "".join(("RuntimeMaxSec=", str(timeout + BACKSTOP_SECONDS))),
            "-p", "".join(("TimeoutStopSec=", str(STOP_SECONDS)))]


def stop_argv(wrapped):
    """The argv that stops the unit named in `wrapped`, or [] when it is not a `systemd-run` call of ours."""
    if not wrapped or wrapped[0] != SYSTEMD_RUN:
        return []
    for item in wrapped:
        if item == "--":
            break
        if item.startswith("--unit=" + UNIT_PREFIX):
            return [SYSTEMCTL, "--user", "stop", item[len("--unit="):]]
    return []


def report_stop_failure(unit, reason):
    """Leave a trace of a unit that could not be stopped: its command may still be running.

    Nothing reads the stderr of the helpers the interface launches, so it goes to the journal too.
    """
    message = "Could not stop " + unit + ": " + reason
    print(message, file=sys.stderr)
    syslog.syslog(syslog.LOG_WARNING, message)
