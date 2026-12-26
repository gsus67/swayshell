"""Interactive disk actions, authorized by the session's policy agent."""

import json
import os
import re
import subprocess
import sys
from pathlib import Path

import disks

UDISKSCTL = "/usr/bin/udisksctl"
XDG_OPEN = "/usr/bin/xdg-open"
SYSTEMD_RUN = "/usr/bin/systemd-run"
# Keep in sync with MaintenanceService.launch: forward only session settings.
SESSION_VARIABLES = (
    "WAYLAND_DISPLAY", "SWAYSOCK", "DISPLAY", "XAUTHORITY",
    "XDG_CURRENT_DESKTOP", "XDG_RUNTIME_DIR", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_STATE_HOME", "XDG_CACHE_HOME",
)
DEVICE = re.compile(r"[A-Za-z0-9_-]{1,128}")


def act(action, name, *, runner=None, listing=None):
    runner = runner or subprocess.run
    listing = listing or (lambda: disks.partitions(runner))
    if action not in {"open", "unmount"} or not isinstance(name, str) or not DEVICE.fullmatch(name):
        return "startmenu.disks_rejected"
    rows = listing()
    matches = [row for row in rows if row.get("name") == name]
    if len(matches) != 1 or disks.is_system(matches[0], display=True):
        return "startmenu.disks_rejected"
    row = matches[0]

    def invoke(args, *, timeout=90):
        return runner(args, check=False, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                      stderr=subprocess.PIPE, text=True, timeout=timeout)

    try:
        if action == "unmount":
            if not row.get("mountpoint"):
                return "startmenu.disks_not_mounted"
            result = invoke([UDISKSCTL, "unmount", "-b", "/dev/" + name])
            return "" if result.returncode == 0 else "startmenu.disks_unmount_failed"
        if not row.get("mountpoint"):
            result = invoke([UDISKSCTL, "mount", "-b", "/dev/" + name])
            if result.returncode:
                return "startmenu.disks_mount_failed"
            # Do not parse localized command output; obtain the mountpoint afresh.
            matches = [entry for entry in listing() if entry.get("name") == name
                       and entry.get("uuid") == row.get("uuid")]
            if len(matches) != 1:
                return "startmenu.disks_mount_failed"
            row = matches[0]
        point = row.get("mountpoint") or ""
        if disks.is_system(row, display=True) or not Path(point).is_absolute() or any(ord(char) < 32 for char in point):
            return "startmenu.disks_mount_failed"
        session = [f"--setenv={key}={os.environ[key]}" for key in SESSION_VARIABLES if os.environ.get(key)]
        # A separate user service escapes swayshell's sandbox and cgroup. Wait
        # only for its executable to start, never for the file manager to exit.
        result = invoke([SYSTEMD_RUN, "--user", "--collect", "--expand-environment=no",
                         "-p", "Type=exec", *session, "--", XDG_OPEN, point], timeout=10)
        return "" if result.returncode == 0 else "startmenu.disks_open_failed"
    except (OSError, subprocess.SubprocessError):
        return "startmenu.disks_unmount_failed" if action == "unmount" else "startmenu.disks_open_failed"


def main(argv):
    error = act(*argv) if len(argv) == 2 else "startmenu.disks_rejected"
    print(json.dumps({"error": error}))
    return bool(error)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
