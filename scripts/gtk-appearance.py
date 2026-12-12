"""Apply the shell palette to GTK and configure Thunar before opening a path."""

import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))
from swayshell.config import atomic_bytes, xdg_dir


BEGIN = b"/* BEGIN swayshell */"
END = b"/* END swayshell */"
COLORS = ("base", "surface", "text", "accent", "accent_text")
THUNAR = "/usr/bin/thunar"
XFCONF = "/usr/bin/xfconf-query"
GSETTINGS = "/usr/bin/gsettings"
PAPIRUS_THEME = "Papirus-Dark"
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
  background-color: @swayshell_base;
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
  -GtkWidget-focus-line-width: 3;
  -GtkWidget-focus-padding: 4;
  font-family: inherit;
}
"""
# Only palette variables and alpha() of them: no literal colors outside the defines.
RULES = """
* {
  outline-color: alpha(@swayshell_accent, 0.5);
}
window, .background, treeview.view, .view, iconview, textview text {
  background-color: @swayshell_base;
  color: @swayshell_text;
}
headerbar, toolbar, .titlebar, statusbar, actionbar {
  background-color: @swayshell_surface;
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
.sidebar, placessidebar, placessidebar list, placessidebar row, .thunar-side-pane, .shortcuts-pane {
  background-color: @swayshell_surface;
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
  background-color: @swayshell_surface;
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
  background-color: @swayshell_surface;
  color: @swayshell_text;
  border: 1px solid alpha(@swayshell_text, 0.15);
  border-radius: 8px;
  box-shadow: none;
}
tooltip label {
  color: @swayshell_text;
}
notebook, notebook > stack {
  background-color: @swayshell_base;
  color: @swayshell_text;
}
notebook > header, notebook > header > tabs {
  background-color: @swayshell_surface;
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
  background-color: @swayshell_base;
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
scrolledwindow, viewport, frame, border {
  border-color: alpha(@swayshell_text, 0.15);
}
dialog, messagedialog, .dialog-vbox, .dialog-action-area {
  background-color: @swayshell_base;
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


def render_css(palette, *, gtk3=False):
    if (not isinstance(palette, dict) or set(palette) != set(COLORS)
            or any(not isinstance(color, str) or not re.fullmatch(r"#[0-9a-fA-F]{6}", color)
                   for color in palette.values())):
        raise ValueError("Invalid GTK palette")
    declarations = "".join(f"@define-color swayshell_{name} {palette[name]};\n" for name in COLORS)
    rules = RULES + THUNAR_RULES if gtk3 else RULES
    return BEGIN + b"\n" + (declarations + rules).encode("ascii") + END + b"\n"


def replace_css(current, block):
    if BEGIN not in current and END not in current:
        separator = b"\n" if current and not current.endswith(b"\n") else b""
        return current + separator + block
    before, _, rest = current.partition(BEGIN + b"\n")
    _, end, after = rest.partition(END + b"\n")
    if not end or current.count(BEGIN) != 1 or current.count(END) != 1:
        raise ValueError("Invalid swayshell GTK block")
    return before + block + after


def is_dark(palette):
    red, green, blue = (int(palette["base"][index:index + 2], 16) / 255 for index in (1, 3, 5))
    return 0.2126 * red + 0.7152 * green + 0.0722 * blue < 0.5


def ini_settings(current, items):
    """Set keys inside [Settings], keeping every other line untouched."""
    setting = b"".join(key + b"=" + value + b"\n" for key, value in items)
    sections = re.split(rb"(?=^\[[^]\r\n]+\][ \t]*\r?$)", current, flags=re.MULTILINE)
    for index, section in enumerate(sections):
        header, _, body = section.partition(b"\n")
        if header.rstrip() == b"[Settings]":
            for key, _ in items:
                body = re.sub(rb"^[ \t]*" + re.escape(key) + rb"[ \t]*=[^\r\n]*(?:\r?\n|$)",
                              b"", body, flags=re.MULTILINE)
            sections[index] = header + b"\n" + setting + body
            return b"".join(sections)
    separator = b"\n" if current and not current.endswith(b"\n") else b""
    return current + separator + b"[Settings]\n" + setting


def update_file(path, transform):
    # Dotfile managers own linked files. Skip them without stopping other GTK updates.
    if path.parent.is_symlink() or path.is_symlink():
        return
    backup = path.with_name(path.name + ".swayshell.bak")
    if backup.is_symlink():
        raise ValueError("GTK configuration links are unsupported")
    exists = path.exists()
    if exists and not path.is_file():
        raise ValueError("Invalid GTK configuration file")
    current = path.read_bytes() if exists else b""
    updated = transform(current)
    if updated == current:
        return
    if exists and not backup.exists():
        # Exclusive creation preserves the first copy, including concurrent launches.
        try:
            with open(backup, "xb", opener=opener_private) as output:
                output.write(current)
        except FileExistsError:
            pass
    atomic_bytes(path, updated)


def opener_private(path, flags):
    return os.open(path, flags, 0o600)


def rgb(color):
    return tuple(int(color[index:index + 2], 16) for index in (1, 3, 5))


def closest_folder_color(theme, accent):
    target = rgb(accent)
    distances = {}
    for icon in (theme / "48x48/places").glob("folder-*.svg"):
        color = icon.stem.removeprefix("folder-")
        if not re.fullmatch(r"[a-z0-9-]+", color) or not icon.with_name(f"{icon.stem}-documents.svg").is_file():
            continue
        fills = re.findall(r'''fill\s*(?:=\s*["']|:\s*)(#[0-9a-fA-F]{6})\b''', icon.read_text())
        shades = [fill for fill in fills if fill.lower() not in {"#000000", "#ffffff"}]
        if shades:
            distances[color] = sum((a - b) ** 2 for a, b in zip(target, rgb(shades[-1])))
    return min(distances, key=lambda color: (distances[color], color), default=None)


def papirus_icon_theme(data, accent):
    roots = (data, *(Path(root) for root in (os.environ.get("XDG_DATA_DIRS") or
                                            "/usr/local/share:/usr/share").split(":") if root.startswith("/")))
    source = next((root / "icons" / PAPIRUS_THEME for root in roots
                   if (root / "icons" / PAPIRUS_THEME / "index.theme").is_file()), None)
    if source is None:
        return None
    try:
        return papirus_folder_theme(data, source, accent) or PAPIRUS_THEME
    except (OSError, UnicodeError):
        return PAPIRUS_THEME


def papirus_folder_theme(data, source, accent):
    color = closest_folder_color(source, accent)
    if color is None:
        return None
    # A user theme inherits the full icon set and overrides only the colored folders.
    name = f"SwayShell-{PAPIRUS_THEME}-{color}"
    icons = data / "icons"
    destination = icons / name
    if (destination / "index.theme").is_file():
        return name

    icons.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".swayshell-icons-", dir=icons) as staging:
        theme = Path(staging) / name
        directories = []
        for places in sorted(source.glob("*x*/places")):
            size = places.parent.name
            if not re.fullmatch(r"[0-9]+x[0-9]+", size):
                continue
            relative = f"{size}/places"
            for icon in sorted(places.glob(f"*-{color}*.svg")):
                match = re.fullmatch(rf"(folder|user)-{color}((?:-[a-z0-9-]+)?\.svg)", icon.name)
                if match and icon.is_file():
                    (theme / relative).mkdir(mode=0o700, parents=True, exist_ok=True)
                    (theme / relative / "".join(match.groups())).symlink_to(icon)
            if (theme / relative).is_dir():
                directories.append(relative)
        if not directories:
            return None
        index = (f"[Icon Theme]\nName={name}\nInherits={PAPIRUS_THEME}\n"
                 f"Directories={','.join(directories)}\n")
        for directory in directories:
            size = directory.split("x", 1)[0]
            index += f"\n[{directory}]\nSize={size}\nContext=Places\nType=Fixed\n"
        atomic_bytes(theme / "index.theme", index.encode("ascii"))
        try:
            theme.rename(destination)
        except OSError:
            if not (destination / "index.theme").is_file():
                raise
    return name


def configure_gtk(palette):
    blocks = {version: render_css(palette, gtk3=version == 3) for version in (3, 4)}
    config = xdg_dir("XDG_CONFIG_HOME", ".config").parent
    data = xdg_dir("XDG_DATA_HOME", ".local/share").parent
    dark = is_dark(palette)
    items = [(b"gtk-application-prefer-dark-theme", b"1" if dark else b"0")]
    try:
        icon_theme = papirus_icon_theme(data, palette["accent"])
    except (OSError, UnicodeError):
        icon_theme = None
    if icon_theme:
        items.append((b"gtk-icon-theme-name", icon_theme.encode("ascii")))
    for version, block in blocks.items():
        directory = config / f"gtk-{version}.0"
        if directory.is_symlink():
            continue
        update_file(directory / "gtk.css", lambda current: replace_css(current, block))
        update_file(directory / "settings.ini", lambda current: ini_settings(current, items))
    set_gsettings("color-scheme", "prefer-dark" if dark else "prefer-light")
    if icon_theme:
        set_gsettings("icon-theme", icon_theme)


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


def open_files(directory=None):
    if not os.access(THUNAR, os.X_OK):
        return 1
    if os.access(XFCONF, os.X_OK):
        try:
            for key, (kind, value) in THUNAR_SETTINGS.items():
                subprocess.run(  # noqa: S603 - fixed executable and settings
                    [XFCONF, "--channel", "thunar", "--property", key, "--create", "--type", kind, "--set", value],
                    check=False, timeout=3,
                )
        except (OSError, subprocess.SubprocessError):
            pass
    target = str(Path.home()) if directory is None else directory
    os.execv(THUNAR, [THUNAR, "--", target])  # noqa: S606 - fixed launcher with a delimited path


def main(arguments):
    if os.geteuid() == 0:
        return 1
    if len(arguments) in (1, 2) and arguments[0] == "files":
        directory = arguments[1] if len(arguments) == 2 else None
        if directory is not None and not os.path.isabs(directory):
            return 2
        return open_files(directory)
    if len(arguments) == 2 and arguments[0] == "theme":
        configure_gtk(json.loads(arguments[1]))
        return 0
    return 2


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except (OSError, ValueError, subprocess.TimeoutExpired) as error:
        print(error, file=sys.stderr)
        sys.exit(1)
