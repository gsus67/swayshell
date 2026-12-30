"""List and change user XDG application defaults without touching desktop entries."""

import fcntl
import json
import os
import re
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

# In isolated mode (-I) the script folder is not on the path: add what is imported below.
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "lib"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from apps import discover
from swayshell.config import ConfigError, atomic_bytes, xdg_dir
from swayshell.i18n import t, using_language

XDG_MIME = "/usr/bin/xdg-mime"
XDG_SETTINGS = "/usr/bin/xdg-settings"
XDG_TERMINAL = "/usr/bin/xdg-terminal-exec"
THUNAR = "/usr/bin/thunar"
NAUTILUS = "/usr/bin/nautilus"
THUNAR_IDS = ("thunar.desktop", "org.xfce.thunar.desktop")
NAUTILUS_ID = "org.gnome.Nautilus.desktop"
DESKTOP_ID = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.+-]*\.desktop")
MIME_TYPE = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9.+_-]*/[a-zA-Z0-9][a-zA-Z0-9.+_-]*")
ROLES = {
    "browser": ("x-scheme-handler/http", "x-scheme-handler/https"),
    "files": ("inode/directory",),
    "terminal": (),
    "editor": ("text/plain",),
    "images": ("image/png", "image/jpeg"),
    "video": ("video/mp4", "video/webm"),
}
ROLE_CATEGORIES = {
    "files": {"FileManager"},
    "editor": {"TextEditor"},
    "images": {"Graphics", "Viewer"},
    "video": {"Player"},
}
RECOMMENDED = {
    "editor": ("mousepad", "Mousepad", ("org.xfce.mousepad.desktop", "mousepad.desktop")),
    "images": ("imv", "imv", ("imv.desktop",)),
    "video": ("mpv", "mpv", ("mpv.desktop",)),
    "files": ("nautilus", "Nautilus", (NAUTILUS_ID,)),  # Fedora only: maintenance.py refuses it on Arch
}
EDITOR_TYPES = {
    "application/json", "application/toml", "application/x-shellscript", "application/xml",
    "application/yaml", "application/x-yaml",
}


def supported_types(role, app):
    declared = set(app["mime"])
    if role in {"images", "video"}:
        prefix = "image/" if role == "images" else "video/"
        return sorted(mime for mime in declared if mime.startswith(prefix) and MIME_TYPE.fullmatch(mime))
    required = ROLES[role]
    if role == "editor" and set(required) <= declared:
        return (*required, *sorted(mime for mime in declared - set(required)
                                   if MIME_TYPE.fullmatch(mime) and (mime in EDITOR_TYPES or (
                                       mime.startswith("text/") and mime not in {"text/html", "text/uri-list"}))))
    if role == "browser" and set(required) <= declared and "text/html" in declared:
        return (*required, "text/html")
    return required if set(required) <= declared else ()


def candidates(entries, role):
    def matches(app):
        if role == "terminal":
            return app["terminal"]
        if role in ROLE_CATEGORIES:
            categories = set(app.get("categories", ()))
            declared = set(app["mime"])
            if (not ROLE_CATEGORIES[role] <= categories or "WebBrowser" in categories
                    or not declared.isdisjoint(ROLES["browser"])):
                return False
            # Document viewers can also advertise Graphics;Viewer and support TIFF or DjVu.
            if role == "images" and declared.isdisjoint(ROLES[role]):
                return False
            if role == "editor" and "WordProcessor" in categories:
                return False
        return bool(supported_types(role, app))

    return [app for app in entries if DESKTOP_ID.fullmatch(app["id"])
            and matches(app)]


def xdg_environment():
    env = {**os.environ, "XDG_CONFIG_HOME": str(xdg_dir("XDG_CONFIG_HOME", ".config").parent)}
    roots = env.get("XDG_DATA_DIRS") or "/usr/local/share:/usr/share"
    env["XDG_DATA_DIRS"] = ":".join(dict.fromkeys((*roots.split(":"),
        str(Path.home() / ".local/share/flatpak/exports/share"), "/var/lib/flatpak/exports/share")))
    return env


def xdg(args, env, *, required=False):
    try:
        return subprocess.run(  # noqa: S603 - fixed absolute commands and validated XDG arguments
            # Tools echo file names, which need not be UTF-8: decoding them must never raise.
            args, env=env, capture_output=True, text=True, errors="replace", timeout=10, check=True,
        ).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        if required:
            raise
        return ""


def current_default(role, env, apps):
    if role == "terminal":
        with tempfile.TemporaryDirectory(prefix="swayshell-terminal-") as cache:
            return xdg([XDG_TERMINAL, "--print-id"], {**env, "XDG_CACHE_HOME": cache}).split(":")[0]
    ids = {app["id"] for app in apps}
    # Thunar stays the default file manager until the person chooses another one.
    if (role == "files" and not chosen_folder_id(env)
            and (thunar := next((desktop_id for desktop_id in THUNAR_IDS if desktop_id in ids), ""))):
        return thunar
    for mime in ROLES[role]:
        desktop_id = xdg([XDG_MIME, "query", "default", mime], env)
        if desktop_id in ids:
            return desktop_id
    if role == "browser":
        return xdg([XDG_SETTINGS, "get", "default-web-browser"], env)
    return ""


def current_desktops(env):
    return [desktop.lower() for desktop in env.get("XDG_CURRENT_DESKTOP", "sway").split(":")
            if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]*", desktop)]


def config_candidates(directory, env, name):
    """Every file that may hold name's settings, most specific first; they may not exist."""
    return [*(directory / f"{desktop}-{name}" for desktop in current_desktops(env)), directory / name]


def chosen_folder_id(env):
    """The desktop entry the user's own lists set for folders; empty when they never chose."""
    for path in config_candidates(Path(env["XDG_CONFIG_HOME"]), env, "mimeapps.list"):
        try:
            if not path.is_file():
                continue
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        section = ""
        for line in map(str.strip, lines):
            if line.startswith("["):
                section = line
                continue
            key, _, value = line.partition("=")
            if (section == "[Default Applications]" and key.strip() == "inode/directory"
                    and (desktop_id := value.split(";")[0].strip())):
                return desktop_id
    return ""


def file_manager(env):
    """The program that opens folders: Nautilus if chosen, else Thunar; empty without either."""
    programs = (NAUTILUS, THUNAR) if chosen_folder_id(env) == NAUTILUS_ID else (THUNAR, NAUTILUS)
    return next((program for program in programs if os.access(program, os.X_OK)), "")


def config_file(directory, env, name, *, terminal=False, follow_symlinks=True):
    desktops = current_desktops(env)
    for desktop in desktops:
        path = directory / f"{desktop}-{name}"
        if os.path.lexists(path):
            break
    else:
        path = directory / (f"{desktops[0]}-{name}" if terminal and desktops else name)
    if follow_symlinks and path.is_symlink():
        try:
            return path.resolve(strict=True)
        except (OSError, RuntimeError) as error:
            raise ConfigError(t("config.broken_symlink")) from error
    return path


def existing_config(path, *, limit=-1):
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return b""
    with os.fdopen(fd, "rb") as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise OSError("Expected a regular XDG settings file")
        return stream.read(limit)


def set_default(role, app, env):
    directory = Path(env["XDG_CONFIG_HOME"])
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        desktop_id = app["id"]
        if role == "terminal":
            path = config_file(directory, env, "xdg-terminals.list", terminal=True)
            previous = existing_config(path).splitlines()
            first = desktop_id.encode()
            atomic_bytes(path, b"\n".join([first, *(line for line in previous if line.strip() != first)]) + b"\n")
        else:
            path = config_file(directory, env, "mimeapps.list")
            with tempfile.TemporaryDirectory(prefix=".swayshell-default-", dir=directory) as staging:
                temporary = Path(staging) / "mimeapps.list"
                temporary.write_bytes(existing_config(path))
                xdg([XDG_MIME, "default", desktop_id, *supported_types(role, app)],
                    {**env, "XDG_CONFIG_HOME": staging, "XDG_CURRENT_DESKTOP": "X-Generic",
                     "KDE_SESSION_VERSION": ""}, required=True)
                atomic_bytes(path, temporary.read_bytes())
    finally:
        os.close(fd)


def set_recommended(role, language, *, only_missing=False):
    env = xdg_environment()
    apps = candidates(discover(env, language, associations=True), role)
    app = next((app for app in apps if app["id"] in RECOMMENDED[role][2]), None)
    if app is None:
        return 0 if only_missing else 2
    if not only_missing or not current_default(role, env, apps):
        set_default(role, app, env)
    return 0


def current_summary(language, env):
    entries = discover(env, language, associations=True)
    summary = {}
    for role in ROLES:
        apps = candidates(entries, role)
        desktop_id = current_default(role, env, apps)
        app = next((item for item in apps if item["id"] == desktop_id), None)
        if app:
            summary[role] = {"id": app["id"], "name": app["name"], "icon": app.get("icon", "")}
    return summary


def main(arguments):
    if len(arguments) == 2 and arguments[0] == "summary":
        try:
            print(json.dumps(current_summary(arguments[1], xdg_environment())))
        except (OSError, subprocess.SubprocessError):
            return 1
        return 0
    if (len(arguments) == 3 and arguments[0] in {"recommended", "seed"}
            and arguments[2] in RECOMMENDED and os.geteuid() != 0):
        operation, language, role = arguments
        with using_language(language):
            try:
                return set_recommended(role, language, only_missing=operation == "seed")
            except (ConfigError, OSError, subprocess.SubprocessError) as error:
                if isinstance(error, ConfigError):
                    print(error, file=sys.stderr)
                return 1
    if not 3 <= len(arguments) <= 4 or arguments[2] not in ROLES:
        return 2
    operation, language, role, *selection = arguments
    env = xdg_environment()
    try:
        apps = candidates(discover(env, language, associations=True), role)
        if operation == "set" and len(selection) == 1 and os.geteuid() != 0:
            app = next((app for app in apps if app["id"] == selection[0]), None)
            if not app:
                return 2
            with using_language(language):
                set_default(role, app, env)
        elif operation != "list" or selection:
            return 2
        current = current_default(role, env, apps)
        print(json.dumps([{"id": app["id"], "name": app["name"], "icon": app.get("icon", ""),
                           "current": app["id"] == current} for app in apps]))
    except ConfigError as error:
        print(error, file=sys.stderr)
        return 3
    except (OSError, subprocess.SubprocessError):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
