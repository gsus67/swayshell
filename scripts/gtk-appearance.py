"""Apply the shell palette to GTK and open a path in the chosen file manager (Thunar or Nautilus)."""

import colorsys
import json
import math
import os
import re
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "shell/modules/startmenu"))
from default_apps import NAUTILUS, file_manager, xdg_environment
from swayshell.config import atomic_bytes, configured_language, xdg_dir
from swayshell.i18n import t, using_language
from swayshell.wallpapers import UNSAFE_TEXT

BEGIN = b"/* BEGIN swayshell */"
END = b"/* END swayshell */"
COLORS = ("base", "surface", "text", "accent", "accent_text")
XFCONF = "/usr/bin/xfconf-query"
GSETTINGS = "/usr/bin/gsettings"
SWAYMSG = "/usr/bin/swaymsg"
NOTIFY = "/usr/bin/notify-send"
THUNAR_SWAY_CRITERIA = '[app_id="^[Tt]hunar$"]'
# Same set as UNSAFE_INCLUDE_PATH in sway-autostart.py: `:`, `#` and `~` are literal between quotes.
UNSAFE_RULE_PATH = re.compile(r"[\\$\x60;,*?\[\]{}]")
THUNAR_OPACITY_STATE = "thunar-opacity"
THUNAR_SETTINGS_STATE = "thunar-settings"  # present once THUNAR_SETTINGS have been applied
MIN_OPACITY = 0.1
PAPIRUS_THEMES = {True: "Papirus-Dark", False: "Papirus"}  # keyed by dark mode
PAPIRUS_GENERATED = "SwayShell-Papirus-"
PAPIRUS_TEMPLATE = "blue"  # the folder variant that is repainted with the chosen color
# Names we have ever generated, with the Papirus theme they inherit and their color.
GENERATED_NAME = re.compile(r"SwayShell-(Papirus(?:-Dark)?)-[a-z0-9]+(?:-[a-z0-9]+)*")
GENERATED_ICON = re.compile(r"[A-Za-z0-9]+(?:[_.+-][A-Za-z0-9]+)*\.svg")  # any icon name: aliases vary
PROVISIONAL_ICONS = b"# swayshell-provisional-icons"  # settings.ini comment
SVG_PAINT = re.compile(r"""((?:fill|stroke|stop-color|color)\s*[=:]\s*["']?)(#[0-9a-fA-F]{6})\b""")
ADWAITA_COLORS = (  # libadwaita color name, shell color
    ("window_bg_color", "window_bg"), ("window_fg_color", "text"),
    ("view_bg_color", "view_bg"), ("view_fg_color", "text"),
    ("headerbar_bg_color", "chrome_bg"), ("headerbar_fg_color", "text"), ("headerbar_backdrop_color", "window_bg"),
    # These float over other content (a collapsed sidebar, menus, dialogs): opaque at every opacity.
    ("sidebar_bg_color", "surface"), ("sidebar_fg_color", "text"), ("sidebar_backdrop_color", "surface"),
    ("popover_bg_color", "surface"), ("popover_fg_color", "text"),
    ("dialog_bg_color", "surface"), ("dialog_fg_color", "text"),
    ("accent_bg_color", "accent"), ("accent_fg_color", "accent_text"), ("accent_color", "accent"),
)
THUNAR_SETTINGS = {
    "/default-view": ("string", "ThunarIconView"),
    "/last-side-pane": ("string", "ThunarShortcutsPane"),
    "/last-toolbar-items": ("string", "back:1,forward:1,open-parent:1,location-bar:1,search:1"),
    "/last-menubar-visible": ("bool", "false"),
    "/misc-menubar-visible": ("bool", "false"),
}
THUNAR_RULES = """
window.thunar menubar {
  min-height: 0;
  margin: 0;
  padding: 0;
  opacity: 0;
}
window .sidebar treeview.view {
  -GtkTreeView-vertical-separator: 6;
}
window .sidebar treeview.view.cell:selected {
  background-color: alpha(@swayshell_accent, 0.18);
  background-image: none;
  background-clip: padding-box;
  color: @swayshell_text;
  border: solid alpha(@swayshell_base, 0);
  border-width: 2px 6px;
  border-radius: 10px;
  box-shadow: none;
}
toolbar entry, toolbar .path-bar {
  min-height: 22px;
  padding: 1px 6px;
  background-color: @swayshell_view_bg;
  border: 1px solid alpha(@swayshell_text, 0.18);
  border-radius: 8px;
  box-shadow: none;
  font-family: inherit;
}
toolbar entry:focus {
  border-color: @swayshell_accent;
}
toolbar .path-bar button {
  min-height: 20px;
  padding: 0 5px;
  border-radius: 6px;
  font-family: inherit;
}
statusbar {
  min-height: 0;
  margin: 0;
  padding: 2px 8px;
  font-family: inherit;
  font-size: 0.9em;
  color: alpha(@swayshell_text, 0.66);
}
statusbar label {
  color: inherit;
}
iconview, XfceIconView {
  background-color: @swayshell_view_bg;
  font-family: inherit;
}
"""
# A collapsed libadwaita sidebar may carry `.background`, which RULES makes translucent.
LIBADWAITA_RULES = """
overlay-split-view > widget.background, dialog sheet {
  background-color: @swayshell_surface;
}
"""
# GTK 3 paints the drag selection rectangle with the view's own node plus `.rubberband`, so the
# opaque view backgrounds also match it. Its rules go after them and are at least as specific.
RUBBERBAND_STYLE = """ {
  background-color: alpha(@swayshell_accent, 0.2);
  border: 1px solid @swayshell_accent;
}
"""
RUBBERBAND_RULES = "rubberband, .rubberband, .view.rubberband, treeview.view.rubberband" + RUBBERBAND_STYLE
# When Sway controls Thunar window opacity, keep Thunar's CSS backgrounds opaque
# so translucency matches the shell opacity instead of compounding twice.
THUNAR_SWAY_OPAQUE_RULES = """
window.thunar, window.thunar.background,
window.thunar treeview.view:not(:selected), window.thunar .view:not(:selected),
window.thunar iconview:not(:selected), window.thunar XfceIconView:not(:selected),
window.thunar notebook, window.thunar notebook > stack,
window.thunar toolbar entry, window.thunar toolbar .path-bar {
  background-color: @swayshell_base;
}
window.thunar headerbar, window.thunar toolbar, window.thunar .titlebar,
window.thunar statusbar, window.thunar actionbar,
window.thunar .sidebar, window.thunar placessidebar,
window.thunar .thunar-side-pane, window.thunar .shortcuts-pane,
window.thunar notebook > header {
  background-color: @swayshell_surface;
}
""" + "window.thunar .view.rubberband, window.thunar treeview.view.rubberband" + RUBBERBAND_STYLE
# Only palette variables and alpha() of them: no literal colors outside the defines.
RULES = """
* {
  outline-color: alpha(@swayshell_accent, 0.5);
}
window, .background {
  background-color: @swayshell_window_bg;
  color: @swayshell_text;
}
treeview.view, .view, iconview, textview, textview text {
  background-color: @swayshell_view_bg;
  color: @swayshell_text;
}
headerbar, toolbar, .titlebar, statusbar, actionbar {
  background-color: @swayshell_chrome_bg;
  color: @swayshell_text;
  border: none;
  box-shadow: none;
}
toolbar button, headerbar button, .toolbar button {
  background-color: transparent;
  background-image: none;
  color: @swayshell_text;
  border: none;
  border-radius: 8px;
  box-shadow: none;
  padding: 4px 8px;
}
toolbar button:hover, headerbar button:hover, .toolbar button:hover {
  background-color: alpha(@swayshell_text, 0.1);
}
toolbar button:checked, toolbar button:active, headerbar button:checked, headerbar button:active {
  background-color: alpha(@swayshell_accent, 0.35);
}
toolbar button:disabled, headerbar button:disabled {
  color: alpha(@swayshell_text, 0.4);
}
.path-bar button, .path-bar button.text-button, .path-bar button.image-button {
  background-color: @swayshell_surface;
  background-image: none;
  color: @swayshell_text;
  border: none;
  border-radius: 8px;
  box-shadow: none;
  margin: 2px 1px;
}
.path-bar button:hover {
  background-color: alpha(@swayshell_text, 0.12);
}
.path-bar button:checked, .path-bar button:active {
  background-color: @swayshell_accent;
  color: @swayshell_accent_text;
}
button {
  background-color: @swayshell_surface;
  background-image: none;
  color: @swayshell_text;
  border: 1px solid alpha(@swayshell_text, 0.15);
  border-radius: 8px;
  box-shadow: none;
}
button:hover {
  background-color: alpha(@swayshell_text, 0.12);
}
button:checked, button:active, button.suggested-action {
  background-color: @swayshell_accent;
  color: @swayshell_accent_text;
}
button:disabled {
  color: alpha(@swayshell_text, 0.4);
}
entry, spinbutton, searchbar entry, combobox entry {
  background-color: @swayshell_surface;
  background-image: none;
  color: @swayshell_text;
  caret-color: @swayshell_text;
  border: 1px solid alpha(@swayshell_text, 0.15);
  border-radius: 8px;
  box-shadow: none;
}
entry:focus, spinbutton:focus {
  border-color: @swayshell_accent;
}
entry selection, textview text selection {
  background-color: @swayshell_accent;
  color: @swayshell_accent_text;
}
placeholder, entry placeholder {
  color: alpha(@swayshell_text, 0.5);
}
.sidebar, placessidebar, .thunar-side-pane, .shortcuts-pane {
  background-color: @swayshell_chrome_bg;
  color: @swayshell_text;
  border: none;
}
placessidebar list, placessidebar row {
  background-color: transparent;
  color: @swayshell_text;
  border: none;
}
placessidebar row, .sidebar row {
  border: none;
  border-radius: 8px;
  margin: 1px 6px;
  box-shadow: none;
}
placessidebar row:hover, .sidebar row:hover {
  background-color: alpha(@swayshell_text, 0.1);
}
placessidebar row:selected, .sidebar row:selected, placessidebar row:selected:hover {
  background-color: @swayshell_accent;
  color: @swayshell_accent_text;
  border: none;
}
paned > separator {
  background-color: @swayshell_surface;
  background-image: none;
}
menu, .menu, .popup, popover, popover.background, .context-menu, menubar {
  background-color: @swayshell_popup_bg;
  background-image: none;
  color: @swayshell_text;
  border: 1px solid alpha(@swayshell_text, 0.15);
  border-radius: 8px;
  box-shadow: none;
}
menuitem, modelbutton {
  background-color: transparent;
  color: @swayshell_text;
  border-radius: 6px;
}
menuitem:hover, modelbutton:hover, menuitem:selected, modelbutton:selected {
  background-color: @swayshell_accent;
  color: @swayshell_accent_text;
}
menuitem:disabled, modelbutton:disabled {
  color: alpha(@swayshell_text, 0.4);
}
separator, menu separator {
  background-color: alpha(@swayshell_text, 0.15);
  color: alpha(@swayshell_text, 0.15);
}
scrollbar, scrollbar trough {
  background-color: transparent;
  background-image: none;
  border: none;
}
scrollbar slider {
  min-width: 6px;
  min-height: 6px;
  background-color: alpha(@swayshell_text, 0.35);
  border: none;
  border-radius: 8px;
}
scrollbar slider:hover {
  background-color: alpha(@swayshell_text, 0.55);
}
scrollbar slider:active {
  background-color: @swayshell_accent;
}
tooltip, tooltip.background {
  background-color: @swayshell_popup_bg;
  color: @swayshell_text;
  border: 1px solid alpha(@swayshell_text, 0.15);
  border-radius: 8px;
  box-shadow: none;
}
tooltip label {
  color: @swayshell_text;
}
notebook, notebook > stack {
  background-color: @swayshell_view_bg;
  color: @swayshell_text;
}
notebook > header {
  background-color: @swayshell_chrome_bg;
  border: none;
  box-shadow: none;
}
notebook > header > tabs {
  background-color: transparent;
  border: none;
  box-shadow: none;
}
notebook > header > tabs > tab {
  background-color: transparent;
  color: alpha(@swayshell_text, 0.7);
  border: none;
  border-radius: 8px;
}
notebook > header > tabs > tab:checked {
  background-color: @swayshell_window_bg;
  color: @swayshell_text;
}
treeview header button, treeview.view header button, iconview header button {
  background-color: @swayshell_surface;
  background-image: none;
  color: @swayshell_text;
  border: none;
  border-radius: 0;
  box-shadow: none;
}
treeview.view:selected, iconview:selected, .view:selected, *:selected {
  background-color: @swayshell_accent;
  color: @swayshell_accent_text;
}
scrolledwindow, viewport {
  background-color: @swayshell_view_bg;
}
scrolledwindow, viewport, frame, border {
  border-color: alpha(@swayshell_text, 0.15);
}
dialog, messagedialog {
  background-color: @swayshell_window_bg;
  color: @swayshell_text;
}
.dialog-vbox, .dialog-action-area {
  background-color: @swayshell_view_bg;
  color: @swayshell_text;
}
progressbar trough, scale trough {
  background-color: alpha(@swayshell_text, 0.15);
  border: none;
}
progressbar progress, scale highlight {
  background-color: @swayshell_accent;
  border: none;
}
"""


def validate_palette(palette):
    if (not isinstance(palette, dict) or set(palette) - {"folder"} != set(COLORS)
            or any(not isinstance(color, str) or not re.fullmatch(r"#[0-9a-fA-F]{6}", color)
                   for color in palette.values())):
        raise ValueError("Invalid GTK palette")


class InvalidOpacityType(TypeError, ValueError):
    """An opacity of none of the accepted types (a bool, or not str/int/float): still a ValueError for the callers that catch it."""


def normalize_opacity(value):
    if value is None:
        return 1.0
    if isinstance(value, bool):
        raise InvalidOpacityType("Invalid GTK opacity")
    if isinstance(value, str):
        if not re.fullmatch(r"(?:0(?:\.[0-9]{1,4})?|1(?:\.0{1,4})?)", value):
            raise ValueError("Invalid GTK opacity")
        numeric = float(value)
    elif isinstance(value, (int, float)):
        numeric = float(value)
    else:
        raise InvalidOpacityType("Invalid GTK opacity")
    if not math.isfinite(numeric) or not MIN_OPACITY <= numeric <= 1.0:
        raise ValueError("Invalid GTK opacity")
    return round(numeric, 2)


def thunar_opacity_path():
    return xdg_dir("XDG_STATE_HOME", ".local/state") / THUNAR_OPACITY_STATE


def thunar_for_window_command():
    script = str(Path(__file__).resolve())
    if UNSAFE_TEXT.search(script) or UNSAFE_RULE_PATH.search(script):
        raise ValueError("Invalid GTK appearance helper path")
    # Sway takes the outer quotes off before /bin/sh reads the command: the inner ones stay.
    return (
        f"for_window {THUNAR_SWAY_CRITERIA} exec --no-startup-id "
        f"/usr/bin/python3 -B \"'{script}'\" apply-opacity"
    )


def save_thunar_opacity(level):
    path = thunar_opacity_path()
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if path.is_symlink():
        raise ValueError("Refusing symlinked opacity state")
    atomic_bytes(path, f"{level:.2f}\n".encode("ascii"))


def read_thunar_opacity():
    path = thunar_opacity_path()
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        return None
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_size > 16:
            return None
        raw = os.read(fd, 17).decode("ascii").strip()
    except (OSError, UnicodeError):
        return None
    finally:
        os.close(fd)
    try:
        return normalize_opacity(raw)
    except ValueError:
        return None


def sway_thunar_commands(opacity):
    level = normalize_opacity(opacity)
    formatted = f"{level:.2f}"
    # Keep the for_window criteria and command identical across opacity changes so Sway deduplicates it.
    return (
        thunar_for_window_command(),
        f"{THUNAR_SWAY_CRITERIA} opacity set {formatted}",
    )


def _sway_socket_ready():
    socket_path = os.environ.get("SWAYSOCK", "")
    if not socket_path.startswith("/") or not os.access(SWAYMSG, os.X_OK):
        return False
    try:
        return Path(socket_path).is_socket()
    except OSError:
        return False


def apply_sway_thunar_opacity(opacity):
    level = normalize_opacity(opacity)
    try:
        commands = sway_thunar_commands(level)
    except ValueError:
        return False  # the CSS alone gives the translucency
    if not _sway_socket_ready():
        return False
    try:
        save_thunar_opacity(level)
    except (OSError, ValueError):
        return False
    applied = True
    for command in commands:
        try:
            result = subprocess.run(  # noqa: S603 - fixed executable and validated opacity rule
                [SWAYMSG, "-q", "--", command],
                check=False, timeout=3, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
            if result.returncode != 0:
                applied = False
        except (OSError, subprocess.SubprocessError):
            return False
    return applied


def apply_saved_thunar_opacity():
    level = read_thunar_opacity()
    if level is None or not _sway_socket_ready():
        return 0
    try:
        result = subprocess.run(  # noqa: S603 - fixed executable and validated opacity command
            [SWAYMSG, "-q", "--", f"{THUNAR_SWAY_CRITERIA} opacity set {level:.2f}"],
            check=False, timeout=3, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        return result.returncode
    except (OSError, subprocess.SubprocessError):
        return 1


def render_css(palette, *, gtk3=False, opacity=1.0, sway_opacity=False):
    validate_palette(palette)
    level = normalize_opacity(opacity)
    lines = [f"@define-color swayshell_{name} {palette[name]};\n" for name in COLORS]
    if level < 1.0:
        inset = round(level ** 4, 2)
        lines.extend((
            f"@define-color swayshell_window_bg alpha(@swayshell_base, {level:.2f});\n",
            "@define-color swayshell_view_bg alpha(@swayshell_base, 0);\n",
            f"@define-color swayshell_chrome_bg alpha(@swayshell_surface, {inset:.2f});\n",
            f"@define-color swayshell_popup_bg alpha(@swayshell_surface, {level:.2f});\n",
        ))
    else:
        lines.extend((
            "@define-color swayshell_window_bg @swayshell_base;\n",
            "@define-color swayshell_view_bg @swayshell_base;\n",
            "@define-color swayshell_chrome_bg @swayshell_surface;\n",
            "@define-color swayshell_popup_bg @swayshell_surface;\n",
        ))
    declarations = "".join(lines)
    if not gtk3:  # libadwaita applications (Nautilus) take their colors from these names
        declarations += "".join(f"@define-color {name} @swayshell_{value};\n" for name, value in ADWAITA_COLORS)
    rules = RULES + (THUNAR_RULES if gtk3 else LIBADWAITA_RULES)
    if gtk3 and sway_opacity and level < 1.0:
        rules += THUNAR_SWAY_OPAQUE_RULES
    rules += RUBBERBAND_RULES
    return BEGIN + b"\n" + (declarations + rules).encode("ascii") + END + b"\n"


def replace_css(current, block):
    if BEGIN not in current and END not in current:
        separator = b"\n" if current and not current.endswith(b"\n") else b""
        return current + separator + block
    # By lines, so that CRLF endings and a last line without one are recognized too.
    lines = current.splitlines(keepends=True)
    starts = [index for index, line in enumerate(lines) if line.rstrip(b"\r\n") == BEGIN]
    ends = [index for index, line in enumerate(lines) if line.rstrip(b"\r\n") == END]
    if (len(starts) != 1 or len(ends) != 1 or starts[0] >= ends[0]
            or current.count(BEGIN) != 1 or current.count(END) != 1):
        raise ValueError("Invalid swayshell GTK block")
    return b"".join(lines[:starts[0]]) + block + b"".join(lines[ends[0] + 1:])


def is_dark(palette):
    red, green, blue = (int(palette["base"][index:index + 2], 16) / 255 for index in (1, 3, 5))
    return 0.2126 * red + 0.7152 * green + 0.0722 * blue < 0.5


def ini_settings(current, dark, icon_theme):
    """Set keys inside [Settings], keeping every other line untouched."""
    newline = b"\r\n" if b"\r\n" in current else b"\n"
    sections = re.split(rb"(?=^[ \t]*\[[^]\r\n]+\][ \t]*\r?$)", current, flags=re.MULTILINE)
    settings = [index for index, section in enumerate(sections)
                if section.partition(b"\n")[0].strip() == b"[Settings]"]
    icons = re.compile(rb"^[ \t]*gtk-icon-theme-name[ \t]*=([^\r\n]*)", re.MULTILINE)
    generated = PAPIRUS_GENERATED.encode("ascii")
    # A plain name is ours only when no colored variant exists to tell it apart from a user's pick,
    # or when we wrote it as a stopgap and left the note that says so.
    plain = {name.encode("ascii") for name in PAPIRUS_THEMES.values()}
    owned = plain if icon_theme in plain else {icon_theme}
    notes = re.compile(rb"^[ \t]*" + re.escape(PROVISIONAL_ICONS) + rb"=([^\r\n]*)(?:\r?\n|$)", re.MULTILINE)
    noted = {name.strip() for index in settings for name in notes.findall(sections[index])}
    names = [name.strip() for index in settings for name in icons.findall(sections[index])]
    written = [name for name in names if name in noted or name.startswith(generated)]
    sync_icons = icon_theme is not None and all(name in owned or name in written for name in names)
    items = [(b"gtk-application-prefer-dark-theme", b"1" if dark else b"0")]
    if sync_icons:
        # A plain name is the fallback of a theme that could not be generated. Without a note
        # it would later pass for the user's pick; a plain name the user wrote gets none.
        if icon_theme in plain and len(written) == len(names):
            items.append((PROVISIONAL_ICONS, icon_theme))
        items.append((b"gtk-icon-theme-name", icon_theme))
    setting = b"".join(key + b"=" + value + newline for key, value in items)
    removed = [key for key, _ in items] + ([PROVISIONAL_ICONS] if icon_theme else [])
    keys = b"|".join(re.escape(key) for key in removed)
    managed = re.compile(rb"^[ \t]*(?:" + keys + rb")[ \t]*=[^\r\n]*(?:\r?\n|$)", re.MULTILINE)

    def live_note(match):
        # A note about a name that is gone is stale: it would claim a later pick of that name.
        return match[0] if match[1].strip() in names else b""

    if settings:
        for index in settings:
            header, separator, body = sections[index].partition(b"\n")
            inserted = setting if index == settings[-1] else b""
            body = notes.sub(live_note, managed.sub(b"", body))
            sections[index] = header + (separator or newline) + inserted + body
        return b"".join(sections), sync_icons
    separator = newline if current and not current.endswith(b"\n") else b""
    return current + separator + b"[Settings]" + newline + setting, sync_icons


def managed_content(path):
    """The bytes of a GTK file swayshell may write (empty when missing), or None for a linked one."""
    # Dotfile managers own linked files. Skip them without stopping other GTK updates.
    if path.parent.is_symlink() or path.is_symlink():
        return None
    if path.with_name(path.name + ".swayshell.bak").is_symlink():
        raise ValueError("GTK configuration links are unsupported")
    exists = path.exists()
    if exists and not path.is_file():
        raise ValueError("Invalid GTK configuration file")
    return path.read_bytes() if exists else b""


def update_file(path, transform):
    current = managed_content(path)
    if current is None:
        return False
    updated = transform(current)
    if updated == current:
        return True
    backup = path.with_name(path.name + ".swayshell.bak")
    exists = path.exists()
    if exists and not backup.exists():
        # Exclusive creation preserves the first copy, including concurrent launches.
        try:
            with open(backup, "xb", opener=opener_private) as output:
                output.write(current)
        except FileExistsError:
            pass
    atomic_bytes(path, updated)
    return True


def opener_private(path, flags):
    return os.open(path, flags, 0o600)


def rgb(color):
    return tuple(int(color[index:index + 2], 16) for index in (1, 3, 5))


def hls(color):
    return colorsys.rgb_to_hls(*(channel / 255 for channel in rgb(color)))


def folder_shade(svg):
    """The main color of a folder icon: its last paint that is not a neutral."""
    shades = [color for _, color in SVG_PAINT.findall(svg) if hls(color)[2] >= 0.2]
    return shades[-1] if shades else None


def recolor_folder(svg, main, color):
    """Repaint every shade of the hue of `main` with the matching shade of `color`."""
    main_hue, main_light, _ = hls(main)

    def repaint(match):
        hue, light, saturation = hls(match[2])
        distance = abs(hue - main_hue)
        # Paper, shadows and highlights keep their own color.
        if saturation < 0.2 or min(distance, 1 - distance) > 0.08:
            return match[0]
        if light <= main_light:
            channels = [channel * light / main_light for channel in rgb(color)]
        else:
            mix = (light - main_light) / (1 - main_light)
            channels = [channel + (255 - channel) * mix for channel in rgb(color)]
        return match[1] + "#" + "".join(f"{round(channel):02x}" for channel in channels)

    return SVG_PAINT.sub(repaint, svg)


def papirus_icon_theme(data, color, dark):
    base = PAPIRUS_THEMES[dark]
    roots = (data, *(Path(root) for root in (os.environ.get("XDG_DATA_DIRS") or
                                            "/usr/local/share:/usr/share").split(":") if root.startswith("/")))
    source = next((root / "icons" / base for root in roots
                   if (root / "icons" / base / "index.theme").is_file()), None)
    if source is None:
        return None
    try:
        return papirus_folder_theme(data, source, color) or base
    except (OSError, UnicodeError):
        return base


def folder_icons(source):
    """The icons to repaint, as (directory, generated file name, Papirus file)."""
    blue = re.compile(rf"(folder|user)-{PAPIRUS_TEMPLATE}((?:-[a-z0-9-]+)?\.svg)")
    found = {}
    for places in sorted(source.glob("*x*/places")):
        size = places.parent.name
        if not re.fullmatch(r"[0-9]+x[0-9]+", size):
            continue
        for icon in sorted(places.glob("*.svg")):
            if not icon.is_file():
                continue
            match = blue.fullmatch(icon.name)
            if match:
                found.setdefault((f"{size}/places", "".join(match.groups())), icon)
            # An alias (a link ending in a blue icon) keeps its name and wins over the renamed file.
            elif icon.is_symlink() and GENERATED_ICON.fullmatch(icon.name) and blue.fullmatch(icon.resolve().name):
                found[f"{size}/places", icon.name] = icon
    return [(*key, icon) for key, icon in found.items()]


def theme_matches(theme, files):
    """Whether `theme` holds exactly `files` ({path: content}) and their folders, without links."""
    folders = {str(parent) for name in files for parent in Path(name).parents} - {"."}
    pending = [theme]
    found = 0
    try:
        while pending:
            with os.scandir(pending.pop()) as entries:
                for entry in entries:
                    name = os.path.relpath(entry.path, theme)
                    if name in folders and entry.is_dir(follow_symlinks=False):
                        pending.append(entry.path)
                    elif (name in files and entry.is_file(follow_symlinks=False)
                          and Path(entry.path).read_bytes() == files[name]):
                        found += 1
                    else:
                        return False
    except OSError:
        return False  # what cannot be read is not known to be identical
    return found == len(files)


def back_up_theme(data, theme):
    """Move `theme` to a new name among the backups. False, with `theme` left as it was, if it cannot."""
    backups = data / "swayshell/icon-themes-backup"
    try:
        if backups.parent.is_symlink() or backups.is_symlink():
            return False
        backups.mkdir(mode=0o700, parents=True, exist_ok=True)
        target = tempfile.mkdtemp(prefix=f"{theme.name}.", dir=backups)
        try:
            os.rename(theme, target)  # replaces only the empty directory just made
        except OSError:
            os.rmdir(target)
            raise
    except OSError:
        return False
    return True


def generated_theme(theme):
    """Whether `theme` is a directory with the name and the index.theme header swayshell writes."""
    name = GENERATED_NAME.fullmatch(theme.name)
    index = theme / "index.theme"
    if not name or theme.is_symlink() or index.is_symlink() or not index.is_file():
        return False
    header = f"[Icon Theme]\nName={theme.name}\nInherits={name[1]}\nDirectories="
    return index.read_bytes().startswith(header.encode("ascii"))


def retire_old_themes(data, current):
    """Move the themes generated for earlier colors to the backups; anything else in `icons` stays."""
    icons = data / "icons"
    if icons.is_symlink() or not icons.is_dir():
        return
    for theme in icons.glob(f"{PAPIRUS_GENERATED}*"):
        try:
            if theme.name != current and generated_theme(theme):
                back_up_theme(data, theme)
        except OSError:
            pass  # a leftover theme must not stop the appearance from being applied


def papirus_folder_theme(data, source, color):
    template = source / f"48x48/places/folder-{PAPIRUS_TEMPLATE}.svg"
    if not template.is_file():
        return None
    main = folder_shade(template.read_text(encoding="utf-8"))
    if main is None:
        return None
    color = color.lower()
    # A user theme inherits the full icon set and overrides only the repainted folders.
    name = f"SwayShell-{source.name}-{color[1:]}"
    icons = data / "icons"
    destination = icons / name
    # Never write or select through a link: it belongs to whoever made it.
    if icons.is_symlink() or destination.is_symlink():
        return None
    sources = folder_icons(source)
    if not sources:
        return None
    files = {f"{relative}/{target}": recolor_folder(icon.read_text(encoding="utf-8"), main, color).encode("utf-8")
             for relative, target, icon in sources}
    directories = list(dict.fromkeys(relative for relative, _, _ in sources))
    index = f"[Icon Theme]\nName={name}\nInherits={source.name}\nDirectories={','.join(directories)}\n"
    for directory in directories:
        size = directory.split("x", 1)[0]
        index += f"\n[{directory}]\nSize={size}\nContext=Places\nType=Fixed\n"
    files["index.theme"] = index.encode("ascii")
    if theme_matches(destination, files):
        return name

    icons.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".swayshell-icons-", dir=icons) as staging:
        theme = Path(staging) / name
        for relative, target, _ in sources:
            (theme / relative).mkdir(mode=0o700, parents=True, exist_ok=True)
            # Exclusive creation inside the private staging directory: no link is followed.
            with open(theme / relative / target, "xb") as output:
                output.write(files[f"{relative}/{target}"])
        atomic_bytes(theme / "index.theme", files["index.theme"])
        # Whatever is there and differs is kept: it is moved aside, never deleted or written over.
        if os.path.lexists(destination) and not back_up_theme(data, destination):
            return name if (destination / "index.theme").is_file() else None
        try:
            theme.rename(destination)
        except OSError:
            if not (destination / "index.theme").is_file():
                raise
    return name


def normalize_text_scale(value):
    """GTK text scaling factor from a string such as "1.15" (1.00 to 1.50)."""
    if not re.fullmatch(r"1\.[0-9]{2}", value) or float(value) > 1.5:
        raise ValueError("Invalid GTK text scale")
    return value


def configure_gtk(palette, mode=None, opacity=None, text_scale=None):
    validate_palette(palette)
    if text_scale is not None:
        text_scale = normalize_text_scale(text_scale)
    level = normalize_opacity(opacity)
    sway_opacity = apply_sway_thunar_opacity(level) if opacity is not None else False
    blocks = {
        version: render_css(palette, gtk3=version == 3, opacity=level, sway_opacity=sway_opacity)
        for version in (3, 4)
    }
    config = xdg_dir("XDG_CONFIG_HOME", ".config").parent
    data = xdg_dir("XDG_DATA_HOME", ".local/share").parent
    dark = is_dark(palette) if mode is None else mode == "dark"
    link_nautilus_extension(data)
    set_gsettings("color-scheme", "prefer-dark" if dark else "prefer-light")
    if text_scale is not None:
        set_gsettings("text-scaling-factor", text_scale)
    try:
        icon_theme = papirus_icon_theme(data, palette.get("folder", palette["accent"]), dark)
    except (OSError, UnicodeError):
        icon_theme = None
    icon_setting = icon_theme.encode("ascii") if icon_theme else None
    sync_icons = bool(icon_theme)

    # Both settings files are read before anything is written: GTK 3, GTK 4 and gsettings change
    # their icon theme together or not at all.
    for version in blocks:
        try:
            current = managed_content(config / f"gtk-{version}.0" / "settings.ini")
        except (OSError, ValueError):
            current = None  # reported below, when the file is updated
        sync_icons = sync_icons and current is not None and ini_settings(current, dark, icon_setting)[1]
    if not sync_icons:
        icon_setting = None

    def update_settings(current):
        return ini_settings(current, dark, icon_setting)[0]

    errors = []
    for version, block in blocks.items():
        directory = config / f"gtk-{version}.0"
        try:
            settings_managed = update_file(directory / "settings.ini", update_settings)
            sync_icons = sync_icons and settings_managed
        except (OSError, ValueError) as error:
            sync_icons = False
            errors.append(error)
        try:
            update_file(directory / "gtk.css", lambda current, block=block: replace_css(current, block))
        except (OSError, ValueError) as error:
            errors.append(error)
    if sync_icons:
        set_gsettings("icon-theme", icon_theme)
        # Only now that both settings files and gsettings name the new theme.
        if icon_theme.startswith(PAPIRUS_GENERATED):
            retire_old_themes(data, icon_theme)
    if errors:
        raise errors[0]


def set_gsettings(key, value):
    if not os.access(GSETTINGS, os.X_OK):
        return
    try:
        subprocess.run(  # noqa: S603 - fixed executable and schema
            [GSETTINGS, "set", "org.gnome.desktop.interface", key, value],
            check=False, timeout=3, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
    except (OSError, subprocess.SubprocessError):
        pass


def link_nautilus_extension(data):
    """Offer «Open terminal here» in Nautilus; a file the user put there is never replaced."""
    if not os.access(NAUTILUS, os.X_OK):
        return
    source = Path(__file__).resolve().with_name("nautilus-terminal.py")
    link = data / "nautilus-python/extensions/swayshell_terminal.py"
    try:
        if link.is_symlink():  # ours, but left by a copy of the shell that moved
            target = Path(os.readlink(link))
            if target != source and target.name == source.name:
                link.unlink()
        if not os.path.lexists(link):
            link.parent.mkdir(parents=True, exist_ok=True)
            link.symlink_to(source)
    except OSError:
        pass


def apply_thunar_settings_once():
    """Our Thunar defaults, a single time: what the person changes afterwards is theirs."""
    applied = xdg_dir("XDG_STATE_HOME", ".local/state") / THUNAR_SETTINGS_STATE
    if os.path.lexists(applied) or not os.access(XFCONF, os.X_OK):
        return
    try:
        for key, (kind, value) in THUNAR_SETTINGS.items():
            subprocess.run(  # noqa: S603 - fixed executable and settings
                [XFCONF, "--channel", "thunar", "--property", key, "--create", "--type", kind, "--set", value],
                check=True, timeout=3,
            )
        atomic_bytes(applied, b"1\n")
    except (OSError, subprocess.SubprocessError):
        pass  # not marked: tried again the next time


def report_no_file_manager():
    """Super+E skips the menu's check and nobody reads our status: say here that nothing opened."""
    with using_language(configured_language()):
        title, body = t("startmenu.this_pc"), t("startmenu.thunar_missing")
    try:
        subprocess.run([NOTIFY, "--", title, body], check=False, timeout=3)  # noqa: S603 - fixed notifier
    except (OSError, subprocess.SubprocessError):
        pass


def open_files(directory=None):
    program = file_manager(xdg_environment())
    if not program:
        report_no_file_manager()
        return 1
    if program == NAUTILUS:
        link_nautilus_extension(xdg_dir("XDG_DATA_HOME", ".local/share").parent)
    else:
        apply_thunar_settings_once()
    target = str(Path.home()) if directory is None else directory
    os.execv(program, [program, "--", target])  # noqa: S606 - fixed launcher with a delimited path


def main(arguments):
    if os.geteuid() == 0:
        return 1
    if arguments == ["apply-opacity"]:
        return apply_saved_thunar_opacity()
    if len(arguments) in (1, 2) and arguments[0] == "files":
        directory = arguments[1] if len(arguments) == 2 else None
        # computer:/// is «This PC»; anything else must be an absolute path.
        if directory is not None and directory != "computer:///" and not os.path.isabs(directory):
            return 2
        return open_files(directory)
    if len(arguments) in (2, 3, 4, 5) and arguments[0] == "theme":
        mode = arguments[2] if len(arguments) >= 3 else None
        if mode not in (None, "dark", "light"):
            return 2
        opacity = arguments[3] if len(arguments) >= 4 else None
        text_scale = arguments[4] if len(arguments) == 5 else None
        configure_gtk(json.loads(arguments[1]), mode, opacity, text_scale)
        return 0
    return 2


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except (OSError, ValueError, subprocess.TimeoutExpired) as error:
        print(error, file=sys.stderr)
        sys.exit(1)
