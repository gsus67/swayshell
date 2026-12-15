"""Interactive disk actions, authorized by the session's policy agent."""

import json
from pathlib import Path
import re
import subprocess
import sys

import disks

UDISKSCTL = "/usr/bin/udisksctl"
XDG_OPEN = "/usr/bin/xdg-open"
DEVICE = re.compile(r"[A-Za-z0-9_-]{1,128}")


def act(action, name, *, runner=None, listing=None):
    runner = runner or subprocess.run
    listing = listing or (lambda: disks.partitions(runner))
    if action not in {"open", "unmount"} or not isinstance(name, str) or not DEVICE.fullmatch(name):
        return "startmenu.disks_rejected"
    rows = listing()
    matches = [row for row in rows if row.get("name") == name]
    if len(matches) != 1 or disks.is_system(matches[0]):
        return "startmenu.disks_rejected"
    row = matches[0]

    def invoke(args):
        return runner(args, check=False, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                      stderr=subprocess.PIPE, text=True, timeout=90)  # noqa: S603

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
        if disks.is_system(row) or not Path(point).is_absolute() or any(ord(char) < 32 for char in point):
            return "startmenu.disks_mount_failed"
        result = invoke([XDG_OPEN, point])
        return "" if result.returncode == 0 else "startmenu.disks_open_failed"
    except (OSError, subprocess.SubprocessError):
        return "startmenu.disks_unmount_failed" if action == "unmount" else "startmenu.disks_open_failed"


def main(argv):
    error = act(*argv) if len(argv) == 2 else "startmenu.disks_rejected"
    print(json.dumps({"error": error}))
    return bool(error)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
