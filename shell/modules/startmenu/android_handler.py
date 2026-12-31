"""Open .apk files with the Android applications of this computer: our launcher and its checks."""

import os
import re
import stat
import struct
import subprocess
import sys
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from default_apps import XDG_MIME, existing_config, xdg, xdg_environment
from exe_handler import (
    NOTHING_TO_REMOVE,
    UPDATE_DATABASE,
    association_lists,
    exec_argument,
    managed_file,
    update_defaults,
    write_file,
)
from exe_thumbnail import user_path
from swayshell.config import configured_language  # default_apps adds lib/ to the path.
from swayshell.i18n import t, using_language

DESKTOP_ID = "swayshell-apk.desktop"
MIME_TYPE = "application/vnd.android.package-archive"
DESKTOP_MARKER = b"[Desktop Entry]\nX-Swayshell-Apk=true\n"
ICON = Path(__file__).resolve().parents[2] / "icons/system/swayshell-android.svg"
MAINTENANCE = Path(__file__).resolve().with_name("maintenance.py")
TASK_RUNNER = Path(__file__).resolve().parents[2] / "core/task_runner.py"
# Waydroid runs x86_64 Android: native code built only for ARM does not run there.
SUPPORTED_ABIS = {"x86_64", "x86"}
MANIFEST_LIMIT = 8 * 1024 * 1024
# The longest application id Android admits: no longer string of the manifest is read.
STRING_LIMIT = 255
PACKAGE_NAME = re.compile(r"[A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z0-9_]+)+")


class ApkError(Exception):
    """An .apk file that will not be installed; `key` says why."""

    def __init__(self, key):
        super().__init__(key)
        self.key = key


def manifest_package(data):
    """The application id in the binary AndroidManifest.xml of an .apk."""
    pool = None
    offset = struct.unpack_from("<H", data, 2)[0]
    while offset + 8 <= len(data):
        kind, header, size = struct.unpack_from("<HHI", data, offset)
        if size < 8:
            break
        if kind == 0x0001 and pool is None:  # String pool: its strings are read only when asked for.
            count, _styles, flags, start = struct.unpack_from("<IIII", data, offset + 8)
            pool = count, offset + header, offset + start, bool(flags & 0x100)
        elif kind == 0x0102:  # The first start of an element is <manifest>.
            extension = offset + header
            first, width, attributes = struct.unpack_from("<HHH", data, extension + 8)
            for index in range(attributes):
                _namespace, name, raw = struct.unpack_from("<III", data, extension + first + width * index)
                if raw != 0xFFFFFFFF and string_at(data, pool, name) == "package":
                    return string_at(data, pool, raw)
            break
        offset += size
    raise ValueError("No package name in the manifest")


def string_at(data, pool, index):
    if pool is None or index >= pool[0]:
        raise ValueError("No such string in the manifest")
    _count, offsets, start, utf8 = pool
    return pool_string(data, start + struct.unpack_from("<I", data, offsets + 4 * index)[0], utf8)


def pool_string(data, position, utf8):
    """One string of the pool; "" if it is too long to be one that is looked for."""
    if utf8:
        # Two lengths, characters and then bytes, each of one byte or of two.
        position += 2 if data[position] & 0x80 else 1
        length = data[position]
        if length & 0x80:
            length = (length & 0x7F) << 8 | data[position + 1]
            position += 1
        if length > STRING_LIMIT:
            return ""
        return data[position + 1:position + 1 + length].decode("utf-8", errors="replace")
    length = struct.unpack_from("<H", data, position)[0]
    if length & 0x8000:
        length = (length & 0x7FFF) << 16 | struct.unpack_from("<H", data, position + 2)[0]
        position += 2
    if length > STRING_LIMIT:
        return ""
    return data[position + 2:position + 2 + 2 * length].decode("utf-16-le", errors="replace")


def apk_path(value):
    path = Path(value)
    if not path.is_absolute() or not value.isprintable() or path.suffix.lower() != ".apk":
        raise ApkError("startmenu.android_apk_invalid")
    try:
        regular = stat.S_ISREG(os.stat(path).st_mode)
    except OSError as error:
        raise ApkError("startmenu.android_apk_invalid") from error
    if not regular:
        raise ApkError("startmenu.android_apk_invalid")
    return path


def inspect(value):
    """The application id of an .apk that can run here; ApkError explains the others."""
    path = apk_path(value)
    try:
        with zipfile.ZipFile(path) as archive:
            names = archive.namelist()
            information = archive.getinfo("AndroidManifest.xml")
            # Android reads only these two; the others cannot be inflated within a limit.
            if (information.file_size > MANIFEST_LIMIT
                    or information.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)):
                raise ValueError("Manifest too large or compressed in another way")
            # A read with a size inflates no more than it asks for, whatever the file declares.
            with archive.open(information) as member:
                package = manifest_package(member.read(MANIFEST_LIMIT))
    except (OSError, KeyError, IndexError, ValueError, RuntimeError, struct.error,
            zipfile.BadZipFile, NotImplementedError) as error:
        raise ApkError("startmenu.android_apk_invalid") from error
    abis = {parts[1] for name in names
            if len(parts := name.split("/")) == 3 and parts[0] == "lib" and parts[2].endswith(".so")}
    if abis and not abis & SUPPORTED_ABIS:
        raise ApkError("startmenu.android_apk_arm_only")
    if not PACKAGE_NAME.fullmatch(package):
        raise ApkError("startmenu.android_apk_invalid")
    return package


def desktop_path():
    return user_path("XDG_DATA_HOME", ".local/share") / "applications" / DESKTOP_ID


def desktop_entry():
    command = f"/usr/bin/python3 -IB {exec_argument(Path(__file__).resolve())} open"
    return DESKTOP_MARKER + (
        'Type=Application\nName=Instalar aplicación Android\nName[en]=Install Android app\n'
        f'Exec={command} %f\nMimeType={MIME_TYPE};\n'
        f'Terminal=false\nNoDisplay=true\nIcon={ICON}\nCategories=System;\n'
    ).encode()


def registered():
    try:
        return managed_file(desktop_path(), DESKTOP_MARKER)
    except OSError:
        return False


def foreign_launcher():
    """Whether something else has the name of our launcher: configure() would not replace it."""
    try:
        managed_file(desktop_path(), DESKTOP_MARKER)
    except FileExistsError:
        return True
    return False


def configure():
    """Open .apk files with us; only after Android was installed at the person's request."""
    env = xdg_environment()
    desktop = desktop_path()
    write_file(desktop, desktop_entry(), 0o644, replace=managed_file(desktop, DESKTOP_MARKER))
    xdg([UPDATE_DATABASE, str(desktop.parent)], env, required=True)
    xdg([XDG_MIME, "default", DESKTOP_ID, MIME_TYPE], env, required=True)


def cleaned(previous):
    return update_defaults(previous, mime_keys=(MIME_TYPE.encode(),), desktop_id=DESKTOP_ID)


def removable(env):
    """Whether uninstall() would remove something; it only reads."""
    directory = Path(env["XDG_CONFIG_HOME"])
    try:
        if managed_file(desktop_path(), DESKTOP_MARKER):
            return True
    except FileExistsError:
        return False  # A launcher that is not ours: it stays.
    if not directory.is_dir():
        return False
    return any(cleaned(previous := existing_config(associations)) != previous
               for associations in association_lists(directory, env))


def refresh():
    """Point our launcher at this copy again; a missing or foreign one is left alone."""
    desktop = desktop_path()
    try:
        ours = managed_file(desktop, DESKTOP_MARKER)
    except FileExistsError:
        return
    if ours:
        write_file(desktop, desktop_entry(), 0o644, replace=True)


def uninstall(env=None):
    """Remove our launcher and only our id from the default applications.

    A list that cannot be edited does not stop the others or the launcher: its error is raised at the end.
    """
    env = env or xdg_environment()
    desktop = desktop_path()
    try:
        ours = managed_file(desktop, DESKTOP_MARKER)
    except FileExistsError:
        return  # The person replaced it: it is theirs.
    failure = None
    if Path(env["XDG_CONFIG_HOME"]).is_dir():
        for associations in association_lists(Path(env["XDG_CONFIG_HOME"]), env):
            try:
                previous = existing_config(associations)
                if (updated := cleaned(previous)) != previous:
                    write_file(associations, updated, 0o600, replace=True)
            except OSError as error:
                failure = failure or error
    if ours:
        desktop.unlink()
        xdg([UPDATE_DATABASE, str(desktop.parent)], env, required=True)
    if failure:
        raise failure


def session_settings(*extra):
    """--setenv options for systemd-run: what Sway has and the systemd user manager may not."""
    from launch import SESSION_VARIABLES

    names = [*SESSION_VARIABLES, *extra]
    # Where Android keeps its data; a relative path is ignored, as data_directory() does.
    if os.path.isabs(os.environ.get("XDG_DATA_HOME", "")):
        names.append("XDG_DATA_HOME")
    return [f"--setenv={name}={os.environ[name]}" for name in names if name in os.environ]


def open_command(path, language):
    """The double click: the progress window, or a terminal if it cannot open."""
    session = session_settings("LANG", "LC_ALL", "LC_MESSAGES")
    terminal = ["/usr/bin/foot", "-a", "swayshell-maintenance-install-apk", "--",
                "/usr/bin/python3", "-B", str(MAINTENANCE), "run", language, "install-apk", str(path)]
    return ["/usr/bin/systemd-run", "--user", "--collect", "--quiet", "--expand-environment=no",
            "--service-type=exec", *session, "--", "/usr/bin/python3", "-B", str(TASK_RUNNER),
            "maintenance", language, "install-apk", str(path), "--", *terminal]


def notify_failure(key):
    with using_language(configured_language()):
        body = t(key)
    xdg(["/usr/bin/notify-send", "--", "swayshell · Android", body], os.environ)


def main(args):
    if args == ["open"]:
        return 0
    try:
        if args == ["refresh"]:
            refresh()
            return 0
        if args == ["uninstall"]:
            uninstall()
            return 0
        if args == ["uninstall", "--check"]:
            return 0 if removable(xdg_environment()) else NOTHING_TO_REMOVE
        if len(args) != 2 or args[0] != "open":
            raise ValueError("Invalid arguments")
        command = open_command(apk_path(args[1]), configured_language())
        result = subprocess.run(  # noqa: S603 - fixed programs, no shell; the path is one argument
            command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            timeout=10, check=False).returncode
        if result:
            notify_failure("startmenu.android_apk_open_failed")
        return result
    except ApkError as error:  # Only apk_path() raises it here: the file itself is at fault.
        notify_failure(error.key)
        return 1
    except (OSError, ValueError, subprocess.SubprocessError):
        if args[:1] == ["open"]:
            notify_failure("startmenu.android_apk_open_failed")
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
