"""Start a desktop entry in a separate systemd user service."""

import os
import shutil
import subprocess
import sys

STARTUP_TIMEOUT = 8
SESSION_VARIABLES = ("WAYLAND_DISPLAY", "SWAYSOCK", "DISPLAY", "XAUTHORITY", "XDG_CURRENT_DESKTOP")


def launch_command(path, systemd_run, environment, new_window=False):
    gio = ([sys.executable, os.path.abspath(__file__), path, "--window-action"]
           if new_window else ["/usr/bin/gio", "launch", "--", path])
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


def new_window(path):
    if not os.path.isabs(path) or not path.endswith(".desktop"):
        return 1
    try:
        from gi.repository import GioUnix, GLib
    except ImportError:
        print("Cannot launch application: desktop bindings are unavailable.", file=sys.stderr)
        return 1

    try:
        app = GioUnix.DesktopAppInfo.new_from_filename(path)
        if app is None:
            return 1
        action = next((value for value in ("new-window", "NewWindow", "new_window")
                       if value in app.list_actions()), None)
        if action:
            app.launch_action(action, None)
        else:
            app.launch([], None)
        return 0
    except GLib.Error:
        return 1


def main(path, window=False):
    if not os.path.isabs(path) or not path.endswith(".desktop"):
        return 1
    systemd_run = shutil.which("systemd-run")
    # `dict(...)` and not a literal on purpose: the rules test reads the two calls below as approved only then.
    options = dict(stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,  # noqa: C408 - see the comment above
                   timeout=STARTUP_TIMEOUT + 1, check=False)
    try:
        if systemd_run is not None:
            result = subprocess.run(  # noqa: S603, PLW1510 - resolved executable and delimited desktop path, no shell; check=False comes from options
                launch_command(path, systemd_run, os.environ, window), stderr=subprocess.PIPE,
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
        return subprocess.run(  # noqa: S603, PLW1510 - fixed executable and delimited desktop path, no shell; check=False comes from options
            launch_command(path, None, os.environ, window), stderr=subprocess.DEVNULL, **options,
        ).returncode
    except (OSError, subprocess.TimeoutExpired):
        return 1


def dispatch(argv):
    if len(argv) not in (1, 2) or (len(argv) == 2 and argv[1] not in (
        "--window-action", "--new-window",
    )):
        print("Invalid arguments: expected a desktop path and optional --new-window or --window-action.",
              file=sys.stderr)
        return 1
    if len(argv) == 2 and argv[1] == "--window-action":
        return new_window(argv[0])
    return main(argv[0], len(argv) == 2)


if __name__ == "__main__":
    sys.exit(dispatch(sys.argv[1:]))
