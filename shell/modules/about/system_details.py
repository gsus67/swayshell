"""Collect the local system details that complement /proc and os-release."""

import json
import os
from pathlib import Path
import re
import shutil
import subprocess


def command(*args):
    try:
        return subprocess.run(  # noqa: S603 - callers pass fixed local executable paths and arguments
            args, capture_output=True, check=True, text=True, errors="replace",
            env={**os.environ, "LC_ALL": "C"}, timeout=2,
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return ""


def graphics():
    output = command("/usr/bin/lspci", "-vmm")
    cards = []
    for block in output.split("\n\n"):
        fields = dict(line.split(":\t", 1) for line in block.splitlines() if ":\t" in line)
        if fields.get("Class", "").startswith(("VGA", "3D", "Display")) and fields.get("Device"):
            cards.append(" ".join(filter(None, (fields.get("Vendor"), fields["Device"]))))
    if cards:
        return ", ".join(cards[:8])
    for card in sorted(Path("/sys/class/drm").glob("card[0-9]*")):
        if not re.fullmatch(r"card\d+", card.name):
            continue
        try:
            fields = dict(line.split("=", 1) for line in (card / "device/uevent").read_text().splitlines() if "=" in line)
            name = " ".join(filter(None, (fields.get("DRIVER"), fields.get("PCI_ID"))))
            if name:
                cards.append(name)
        except OSError:
            continue
    return ", ".join(cards[:8])


def displays():
    try:
        outputs = json.loads(command("/usr/bin/swaymsg", "-r", "-t", "get_outputs"))
    except ValueError:
        return ""
    if not isinstance(outputs, list):
        return ""
    modes = []
    for output in outputs:
        mode = output.get("current_mode")
        if output.get("active") and mode and mode.get("width") and mode.get("height"):
            modes.append(f"{mode['width']} × {mode['height']}")
    return ", ".join(modes[:8])


def package_count():
    pacman = Path("/var/lib/pacman/local")
    if pacman.is_dir():
        try:
            return sum(entry.is_dir() for entry in pacman.iterdir())
        except OSError:
            return 0
    dpkg = Path("/var/lib/dpkg/status")
    if dpkg.is_file():
        try:
            with dpkg.open(encoding="utf-8", errors="replace") as status:
                return sum(line.rstrip() == "Status: install ok installed" for line in status)
        except OSError:
            return 0
    return command("/usr/bin/rpm", "-qa", "--qf", ".\n").count("\n")


def details():
    try:
        usage = shutil.disk_usage("/")
        disk = {"used": usage.used, "total": usage.total}
    except OSError:
        disk = {}
    return {
        "host": os.uname().nodename,
        "gpu": graphics(),
        "resolution": displays(),
        "shell": Path(os.environ.get("SHELL", "")).name,
        "wm": "Sway",
        "disk": disk,
        "packages": package_count(),
    }


if __name__ == "__main__":
    print(json.dumps(details(), ensure_ascii=True))
