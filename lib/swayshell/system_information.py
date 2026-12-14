"""Build the floating terminal's Fastfetch report from the live shell palette."""

from datetime import datetime, timezone
import json
from pathlib import Path
import re
import subprocess
import tempfile

from swayshell.i18n import t


PALETTE = re.compile(r"#[0-9a-fA-F]{6}")


def command_output(args):
    try:
        return subprocess.run(  # noqa: S603 - fixed system tools and arguments
            args, capture_output=True, text=True, timeout=5, check=True,
        ).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def latest_update(distribution):
    if distribution == "fedora":
        times = command_output(["/usr/bin/rpm", "-qa", "--qf", "%{INSTALLTIME}\n"])
        timestamp = max((int(value) for value in times.splitlines() if value.isascii() and value.isdecimal()),
                        default=0)
        if timestamp:
            return datetime.fromtimestamp(timestamp).strftime("%Y-%m-%d %H:%M")
    elif distribution == "arch":
        try:
            with Path("/var/log/pacman.log").open("rb") as log:
                log.seek(max(0, log.seek(0, 2) - 256 * 1024))
                for line in reversed(log.read().splitlines()):
                    match = re.match(rb"^\[([0-9T:+-]+)\] \[ALPM\] upgraded ", line)
                    if match:
                        return datetime.fromisoformat(match[1].decode()).strftime("%Y-%m-%d %H:%M")
        except (OSError, ValueError):
            pass
    return t("startmenu.info_unknown")


def system_age():
    stamp = command_output(["/usr/bin/stat", "--format=%W", "/"])
    if stamp.isdecimal() and int(stamp):
        days = (datetime.now(timezone.utc) - datetime.fromtimestamp(int(stamp), timezone.utc)).days
        if days >= 0:
            return t("startmenu.info_days", days=days)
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
    try:
        palette = json.loads(value)
    except ValueError:
        return 2
    if (not isinstance(palette, dict) or palette.keys() != {"accent", "text", "muted"}
            or not all(isinstance(color, str) and PALETTE.fullmatch(color) for color in palette.values())):
        return 2
    with tempfile.TemporaryDirectory(prefix="swayshell-fastfetch-") as directory:
        config = Path(directory) / "fastfetch.json"
        config.write_text(json.dumps(fastfetch_config(palette, system_age(), latest_update(distribution))), encoding="utf-8")
        return subprocess.run([binary, "--config", str(config)], check=False).returncode  # noqa: S603 - fixed Fastfetch path
