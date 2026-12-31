"""Facts about the installed system: the package check and the Fastfetch report."""

import json
import re
import shutil
import subprocess
import tempfile
from datetime import UTC, datetime
from pathlib import Path

from swayshell.config import ConfigError, load_json, xdg_dir
from swayshell.distro import is_arch
from swayshell.i18n import t

PALETTE = re.compile(r"#[0-9a-fA-F]{6}")
# Module manifests name Fedora packages; these are the ones Arch names or splits differently.
# On Arch bluetoothctl is in bluez-utils, which does not depend on the daemon in bluez: both are needed.
ARCH_PACKAGE_NAMES = {
    "python3": ("python",), "python3-gobject-base": ("python-gobject",), "NetworkManager": ("networkmanager",),
    "bluez": ("bluez", "bluez-utils"),
}


def local_package_names(name):
    """This distribution's packages for the one a manifest names; also what messages must show."""
    return ARCH_PACKAGE_NAMES.get(name, (name,)) if is_arch() else (name,)


def package_installed(name):
    """Whether this distribution's package database has all that a manifest name stands for."""
    tool, query = ("pacman", "-Qq") if is_arch() else ("rpm", "-q")
    executable = shutil.which(tool)
    if executable is None:
        return False
    try:
        return subprocess.run(  # noqa: S603 - tool resolved on PATH, validated package name after --
            [executable, query, "--", *local_package_names(name)], stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, timeout=5, check=False,
        ).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def command_output(args):
    try:
        return subprocess.run(  # noqa: S603 - fixed system tools and arguments
            args, capture_output=True, text=True, timeout=5, check=True,
        ).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def format_date_time(moment):
    """The report's date and time; the 12-hour clock, only when chosen, is written as the bar writes it."""
    try:
        config = load_json(xdg_dir("XDG_CONFIG_HOME", ".config") / "config.json")
        if config["modules"]["clock"]["settings"]["use-12-hour"] is True:
            # strftime's %I pads with a zero and %p ignores the chosen language.
            suffix = t("clock.am") if moment.hour < 12 else t("clock.pm")
            return f"{moment:%Y-%m-%d} {moment.hour % 12 or 12}:{moment:%M} {suffix}"
    except (OSError, ConfigError, KeyError, TypeError):
        pass
    return f"{moment:%Y-%m-%d %H:%M}"


def latest_update(distribution):
    if distribution == "fedora":
        times = command_output(["/usr/bin/rpm", "-qa", "--qf", "%{INSTALLTIME}\n"])
        try:
            timestamp = max((int(value) for value in times.splitlines() if value.isascii() and value.isdecimal()),
                            default=0)
            if timestamp:
                return format_date_time(datetime.fromtimestamp(timestamp))
        except (OverflowError, ValueError, OSError):
            pass  # a damaged install time: unknown
    elif distribution == "arch":
        try:
            with Path("/var/log/pacman.log").open("rb") as log:
                log.seek(max(0, log.seek(0, 2) - 256 * 1024))
                for line in reversed(log.read().splitlines()):
                    match = re.match(rb"^\[([0-9T:+-]+)\] \[ALPM\] upgraded ", line)
                    if match:
                        return format_date_time(datetime.fromisoformat(match[1].decode()))
        except (OSError, ValueError):
            pass
    return t("startmenu.info_unknown")


def system_age():
    stamp = command_output(["/usr/bin/stat", "--format=%W", "/"])
    try:
        if stamp.isdecimal() and int(stamp):
            days = (datetime.now(UTC) - datetime.fromtimestamp(int(stamp), UTC)).days
            if days >= 0:
                return t("startmenu.info_days", days=days)
    except (OverflowError, ValueError, OSError):
        pass  # a damaged creation time: unknown
    return t("startmenu.info_unknown")


# Leave room for the longest translated label in UTF-8 and its padding.
KEY_WIDTH = 24
RULE_WIDTH = 52


def fastfetch_config(palette, age, updated):
    def color(name):
        rgb = palette[name]
        return "38;2;" + ";".join(str(int(rgb[i:i + 2], 16)) for i in (1, 3, 5))

    def heading(name):
        title = t("startmenu.info_" + name)
        rule = "─" * max(2, RULE_WIDTH - len(title) - 4)
        return {"type": "custom", "format": "{#" + color("accent") + ";1}■ " + title + "{#} {#" + color("muted") + "}"
                + rule + "{#}"}

    def row(module, name, **options):
        return {"type": module, "key": t("startmenu.info_" + name), **options}

    logo_colors = {str(index): color("muted" if index % 2 == 0 else "accent") for index in range(1, 10)}
    logo_colors["7"] = color("text")
    return {
        "logo": {"type": "builtin", "padding": {"top": 1, "left": 2, "right": 3}, "color": logo_colors},
        "display": {
            "separator": "  ", "key": {"width": KEY_WIDTH},
            "color": {"keys": color("accent"), "separator": color("muted"), "output": color("text")},
        },
        "modules": [
            "break", heading("hardware"), row("host", "pc"), "cpu", "gpu",
            row("display", "display", format="{width}x{height} @ {refresh-rate} Hz"),
            row("disk", "disk", folders="/"), row("memory", "memory"), "break",
            heading("software"), row("os", "os"), "kernel", row("wm", "compositor"),
            row("terminal", "terminal"), row("packages", "packages"), row("font", "font"), "break",
            heading("time"), row("custom", "age", format=age), row("uptime", "uptime"),
            row("custom", "updated", format=updated), "break",
            {"type": "colors", "symbol": "block", "paddingLeft": KEY_WIDTH + 2},
        ],
    }


def show_system_information(binary, value, distribution):
    if len(value) > 512:
        return 2
    try:
        palette = json.loads(value)
    except (ValueError, TypeError, RecursionError):
        return 2
    if (not isinstance(palette, dict) or palette.keys() != {"accent", "text", "muted"}
            or not all(isinstance(color, str) and PALETTE.fullmatch(color) for color in palette.values())):
        return 2
    with tempfile.TemporaryDirectory(prefix="swayshell-fastfetch-") as directory:
        config = Path(directory) / "fastfetch.json"
        config.write_text(json.dumps(fastfetch_config(palette, system_age(), latest_update(distribution))), encoding="utf-8")
        return subprocess.run([binary, "--config", str(config)], check=False).returncode  # noqa: S603 - fixed Fastfetch path
