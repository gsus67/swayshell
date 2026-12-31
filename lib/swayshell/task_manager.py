"""Launch a resource monitor with an isolated configuration for this window."""

import json
import os
import re
import signal
import stat
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from .config import BUNDLED_THEMES_DIR, DEFAULT_THEME, load_json, xdg_dir
from .sway_config import write_file

PALETTE_KEYS = ("base", "surface", "text", "muted", "accent", "accentText", "warning", "critical")
RGB = re.compile(r"#[0-9a-fA-F]{6}")
# Closing the window sends these; the temporary profile must be removed before ending.
STOP_SIGNALS = (signal.SIGHUP, signal.SIGTERM)
CONFIG = b'''color_theme = "swayshell.theme"
theme_background = false
force_tty = false
truecolor = true
rounded_corners = true
graph_symbol = "braille"
terminal_sync = true
proc_gradient = true
proc_colors = true
vim_keys = true
shown_boxes = "cpu mem net proc"
presets = "cpu:0:braille,mem:0:braille,net:0:braille,proc:0:braille cpu:1:braille,mem:0:braille,net:0:braille,proc:1:braille"
cpu_invert_lower = true
show_uptime = true
show_cpu_freq = true
check_temp = true
show_coretemp = true
update_ms = 2000
save_config_on_exit = false
'''


def palette_from_argument(value):
    if value:
        if len(value) > 512:
            raise ValueError("palette")
        palette = json.loads(value)
    else:
        bundled = load_json(BUNDLED_THEMES_DIR / f"{DEFAULT_THEME}.json")
        palette = {key: "#" + bundled[key][-6:] for key in PALETTE_KEYS if key != "accentText"}
        palette["accentText"] = palette["base"]
    if (not isinstance(palette, dict) or set(palette) != set(PALETTE_KEYS)
            or any(not isinstance(color, str) or not RGB.fullmatch(color) for color in palette.values())):
        raise ValueError("palette")
    return palette


def mix(start, end, end_weight):
    channels = zip(bytes.fromhex(start[1:]), bytes.fromhex(end[1:]))
    return "#" + bytes(round(a + (b - a) * end_weight) for a, b in channels).hex()


def theme_bytes(palette):
    accent, text, muted = (palette[key] for key in ("accent", "text", "muted"))
    colors = {
        "main_bg": "", "main_fg": text, "title": text, "hi_fg": accent,
        "selected_bg": accent, "selected_fg": palette["accentText"],
        "inactive_fg": muted, "div_line": muted, "graph_text": muted,
        "meter_bg": mix(palette["surface"], muted, 0.4), "proc_misc": accent,
        "cpu_box": muted, "mem_box": muted, "net_box": muted, "proc_box": muted,
        "proc_pause_bg": palette["surface"], "proc_follow_bg": palette["surface"],
        "proc_banner_bg": palette["surface"], "proc_banner_fg": text,
        "followed_bg": palette["surface"], "followed_fg": text,
    }
    # btop names the memory graphs individually and uses download/upload for network.
    for graph, end in {
        "cpu": palette["critical"], "temp": palette["critical"], "used": palette["warning"],
        "free": text, "cached": muted, "available": text,
        "download": text, "upload": palette["warning"], "process": palette["critical"],
    }.items():
        colors.update({f"{graph}_start": accent, f"{graph}_mid": mix(accent, end, 0.5), f"{graph}_end": end})
    return "".join(f'theme[{key}]="{value}"\n' for key, value in colors.items()).encode("ascii")


def profile_parent():
    runtime = Path(os.environ.get("XDG_RUNTIME_DIR", ""))
    if runtime.is_absolute():
        try:
            metadata = runtime.lstat()
            if (stat.S_ISDIR(metadata.st_mode) and metadata.st_uid == os.getuid()
                    and stat.S_IMODE(metadata.st_mode) == 0o700):
                return runtime
        except OSError:
            pass
    data = xdg_dir("XDG_DATA_HOME", ".local/share")
    data.mkdir(mode=0o700, parents=True, exist_ok=True)
    metadata = data.lstat()
    if not stat.S_ISDIR(metadata.st_mode) or metadata.st_uid != os.getuid() or metadata.st_mode & 0o022:
        raise PermissionError(data)
    return data


def run_btop(binary, palette):
    previous = {}

    def stop(number, _frame):
        for signum in previous:
            signal.signal(signum, signal.SIG_IGN)  # a second one must not interrupt the cleanup
        raise SystemExit(128 + number)

    try:
        for number in STOP_SIGNALS:
            if signal.getsignal(number) != signal.SIG_IGN:
                previous[number] = signal.signal(number, stop)
        with TemporaryDirectory(prefix="swayshell-btop-", dir=profile_parent()) as temporary:
            config = Path(temporary) / "btop" / "btop.conf"
            themes = config.parent / "themes"
            config.parent.mkdir(mode=0o700)
            themes.mkdir(mode=0o700)
            write_file(config, CONFIG, 0o600)
            write_file(themes / "swayshell.theme", theme_bytes(palette), 0o600)
            env = {**os.environ, "XDG_CONFIG_HOME": temporary, "XDG_STATE_HOME": temporary}
            help_output = subprocess.run(  # noqa: S603 - caller validates the executable
                [binary, "--help"], env=env, capture_output=True, text=True, errors="replace", timeout=2, check=False,
            ).stdout
            command = [binary]
            if re.search(r"(?<!\S)--config(?=\s|$)", help_output):
                command.extend(("--config", str(config)))
            if re.search(r"(?<!\S)--themes-dir(?=\s|$)", help_output):
                command.extend(("--themes-dir", str(themes)))
            return subprocess.run(command, env=env, check=False).returncode  # noqa: S603 - validated executable and argv
    finally:
        for number, handler in previous.items():
            signal.signal(number, handler)
