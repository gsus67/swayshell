"""Discover launchable desktop entries for the start menu."""

import json
import os
import re
import stat
import sys
import unicodedata
from pathlib import Path

from gi.repository import GioUnix, GLib

GROUP = "Desktop Entry"
MAX_FILE_BYTES = 256 * 1024
THEME_ICON = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}")
# Never shown, only compared with window identifiers; a web app's one holds a URL of up to 2048 characters.
MAX_STARTUP_CLASS = 4096
HIDDEN = object()
FILTERED = object()
ICON_SIZES = ("scalable", "256x256", "128x128", "96x96", "72x72", "64x64", "48x48", "512x512", "32x32", "24x24",
              "22x22", "16x16")


def data_directories(environment):
    home = Path(environment.get("HOME") or Path.home())
    data_home = Path(environment.get("XDG_DATA_HOME", ""))
    if not data_home.is_absolute():
        data_home = home / ".local/share"
    data_dirs = environment.get("XDG_DATA_DIRS")
    if not data_dirs:
        data_dirs = "/usr/local/share:/usr/share:/var/lib/flatpak/exports/share"
    roots = (data_home, *(Path(directory) for directory in data_dirs.split(":")),
             data_home / "flatpak/exports/share")
    return tuple(dict.fromkeys(root for root in roots if root.is_absolute() and ".." not in root.parts))


def application_directories(environment):
    return tuple(root / "applications" for root in data_directories(environment))


def theme_icon_file(name, roots):
    """The file a package installed for a theme icon name, as a URI, or None.

    The shell keeps the theme cache it read when it started, so it misses icons installed later.
    """
    if not THEME_ICON.fullmatch(name):
        return None
    candidates = [root / "icons/hicolor" / size / "apps" / f"{name}.{suffix}"
                  for size in ICON_SIZES for root in roots
                  for suffix in (("svg",) if size == "scalable" else ("png", "svg"))]
    candidates += [root / "pixmaps" / f"{name}.{suffix}" for root in roots for suffix in ("png", "svg", "xpm")]
    for path in candidates:
        if os.path.isfile(path):
            uri = desktop_icon(str(path))
            if uri:
                return uri
    return None


def read_key_file(name, directory_fd):
    # Pin the target before opening it for reading, even if the link is changed.
    fd = os.open(name, os.O_PATH, dir_fd=directory_fd)
    try:
        metadata = os.fstat(fd)
        if not stat.S_ISREG(metadata.st_mode) or metadata.st_size > MAX_FILE_BYTES:
            return None
        with open(f"/proc/self/fd/{fd}", "rb") as stream:
            data = stream.read(MAX_FILE_BYTES + 1)
    finally:
        os.close(fd)
    if len(data) > MAX_FILE_BYTES or b"\0" in data:
        return None
    key_file = GLib.KeyFile()
    key_file.load_from_data(data.decode("utf-8"), len(data), GLib.KeyFileFlags.KEEP_TRANSLATIONS)
    return key_file if key_file.get_start_group() == GROUP else None


def optional(read, key, *args, default=None):
    try:
        return read(GROUP, key, *args)
    except GLib.Error as error:
        if error.matches(GLib.key_file_error_quark(), GLib.KeyFileError.KEY_NOT_FOUND):
            return default
        raise


def visible_on(key_file, desktops):
    only = optional(key_file.get_string_list, "OnlyShowIn")
    excluded = optional(key_file.get_string_list, "NotShowIn", default=[])
    for desktop in desktops:
        if only is not None and desktop in only:
            return True
        if desktop in excluded:
            return False
    return only is None


def plain_text(value, limit=160):
    return "".join(char for char in value
                   if unicodedata.category(char) not in {"Cc", "Cf", "Cs", "Zl", "Zp"}).strip()[:limit]


def desktop_icon(value):
    if THEME_ICON.fullmatch(value):
        return value
    path = Path(value)
    if not path.is_absolute() or ".." in path.parts or not value.isprintable():
        return None
    try:
        path = path.resolve(strict=True)
        info = path.stat()
        if (stat.S_ISREG(info.st_mode) and 0 < info.st_size <= 4 * 1024 * 1024
                and path.suffix.lower() in {".png", ".ico", ".svg", ".xpm", ".webp", ".jpg", ".jpeg"}):
            return path.as_uri()
    except (OSError, RuntimeError, ValueError):
        pass
    return None


def application(name, directory_fd, path, desktops, language, associations=False):
    try:
        path.encode("utf-8")
        key_file = read_key_file(name, directory_fd)
        if key_file is None:
            return None
        # Hidden entries can consist of just this key and mask lower-priority copies.
        if optional(key_file.get_boolean, "Hidden"):
            return HIDDEN
        # The shown name is the original Name=; its translation is only a search keyword.
        display_name = plain_text(key_file.get_string(GROUP, "Name"))
        if not display_name:
            return None
        localized_name = plain_text(key_file.get_locale_string(GROUP, "Name", language))

        if (not optional(key_file.get_string, "Exec", default="").strip()
                and not optional(key_file.get_boolean, "DBusActivatable")):
            return None
        # GIO validates Type, Exec and TryExec with the same parser used to launch.
        GioUnix.DesktopAppInfo.new_from_keyfile(key_file)
        generic = optional(key_file.get_locale_string, "GenericName", language, default="")
        keyword_locale = key_file.get_locale_for_key(GROUP, "Keywords", language)
        keywords = optional(key_file.get_string_list, f"Keywords[{keyword_locale}]") if keyword_locale else None
        if keywords is None:
            keywords = optional(key_file.get_string_list, "Keywords", default=[])
        if not visible_on(key_file, desktops) or (not associations and optional(key_file.get_boolean, "NoDisplay")):
            return FILTERED
        icon = desktop_icon(optional(key_file.get_string, "Icon", default=""))
        words = [plain_text(word) for word in keywords[:64]]
        if localized_name and localized_name != display_name:
            words.append(localized_name)
        entry = {"name": display_name, "generic": plain_text(generic), "keywords": words, "path": path}
        if icon:
            entry["icon"] = icon
        startup_class = plain_text(optional(key_file.get_string, "StartupWMClass", default=""), MAX_STARTUP_CLASS)
        if startup_class:
            entry["startupClass"] = startup_class
        if associations:
            categories = optional(key_file.get_string_list, "Categories", default=[])
            entry["categories"] = categories
            entry["mime"] = optional(key_file.get_string_list, "MimeType", default=[])
            entry["terminal"] = "TerminalEmulator" in categories
        return entry
    except (GLib.Error, OSError, TypeError, UnicodeError):
        return None


def discover(environment, language=None, *, associations=False):
    desktops = (environment.get("XDG_CURRENT_DESKTOP") or "sway").split(":")
    seen = set()
    entries = []
    icon_roots = data_directories(environment)
    for root in application_directories(environment):
        try:
            # XDG roots may be symlinked, but fwalk must skip links to nested directories.
            root = root.resolve(strict=True)
        except (OSError, RuntimeError):
            continue
        try:
            for directory, subdirs, names, directory_fd in os.fwalk(root, follow_symlinks=False):
                subdirs.sort()
                for name in sorted(names):
                    if not name.endswith(".desktop"):
                        continue
                    path = Path(directory, name)
                    desktop_id = "-".join(path.relative_to(root).parts)
                    if desktop_id in seen:
                        continue
                    entry = application(name, directory_fd, str(path), desktops, language, associations)
                    if entry is None:
                        continue
                    seen.add(desktop_id)
                    if entry is not HIDDEN and entry is not FILTERED:
                        icon_file = theme_icon_file(entry.get("icon", ""), icon_roots)
                        if icon_file:
                            entry["iconFile"] = icon_file
                        entries.append({**entry, "id": plain_text(desktop_id)})
        except OSError:
            continue
    return sorted(entries, key=lambda item: (item["name"].casefold(), item["path"]))


if __name__ == "__main__":
    print(json.dumps(discover(os.environ, sys.argv[1] if len(sys.argv) > 1 else None)))
