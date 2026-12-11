"""Start a desktop entry in a separate systemd user service."""

import os
import shutil
import subprocess
import sys


STARTUP_TIMEOUT = 8
SESSION_VARIABLES = ("WAYLAND_DISPLAY", "SWAYSOCK", "DISPLAY", "XAUTHORITY", "XDG_CURRENT_DESKTOP")


def launch_command(path, systemd_run, environment):
    gio = ["/usr/bin/gio", "launch", "--", path]
    if systemd_run is None:
        return gio
    session = [f"--setenv={name}={environment[name]}" for name in SESSION_VARIABLES if name in environment]
    # The starting process is GIO. Its exit status reports whether launching
    # succeeded, and the service stays active while any application child runs.
    return [
        systemd_run, "--user", "--collect", "--expand-environment=no",
        "-p", "Type=forking", "-p", "GuessMainPID=no", "-p", "ExitType=cgroup",
        "-p", f"TimeoutStartSec={STARTUP_TIMEOUT}s", *session, "--", *gio,
    ]


def main(path):
    if not os.path.isabs(path) or not path.endswith(".desktop"):
        return 1
    systemd_run = shutil.which("systemd-run")
    options = dict(stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                   timeout=STARTUP_TIMEOUT + 1, check=False)
    try:
        if systemd_run is not None:
            result = subprocess.run(  # noqa: S603 - resolved executable and delimited desktop path, no shell
                launch_command(path, systemd_run, os.environ), stderr=subprocess.PIPE,
                env={**os.environ, "LC_ALL": "C"}, **options,
            )
            # Retry only on this option parser error, before any service could have started.
            if result.returncode == 0:
                return 0
            program, _, message = result.stderr.strip().rpartition(b": ")
            if program not in (b"systemd-run", os.fsencode(systemd_run)) or message not in (
                b"unrecognized option '--expand-environment'",
                b"unrecognized option '--expand-environment=no'",
            ):
                return result.returncode
        print("fallback", flush=True)
        return subprocess.run(  # noqa: S603 - fixed executable and delimited desktop path, no shell
            launch_command(path, None, os.environ), stderr=subprocess.DEVNULL, **options,
        ).returncode
    except (OSError, subprocess.TimeoutExpired):
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
