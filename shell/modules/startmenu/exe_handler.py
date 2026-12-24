"""Register the user-owned launcher and edit only its file associations."""

import fcntl
import hashlib
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parent))

from default_apps import XDG_MIME, config_file, existing_config, xdg, xdg_environment
from exe_thumbnail import run_extractor, user_path
from swayshell.config import configured_language  # default_apps adds lib/ to the path.
from swayshell.i18n import t, using_language


RUN_EXE = Path(__file__).resolve().with_name("run-exe.sh")
DESKTOP_ID = "swayshell-run-exe.desktop"
MIME_TYPES = (
    "application/x-ms-dos-executable",
    "application/vnd.microsoft.portable-executable",
    "application/x-msdownload",
    "application/x-msi",
    "application/x-ms-installer",
)
UPDATE_DATABASE = "/usr/bin/update-desktop-database"
SCRIPT_MARKER = b"#!/usr/bin/bash\n# swayshell run-exe launcher\n"
DESKTOP_MARKER = b"[Desktop Entry]\nX-Swayshell-RunExe=true\n"
DEFAULT_SECTION = b"[Default Applications]"
MIME_KEYS = tuple(mime.encode() for mime in MIME_TYPES)


def desktop_path():
    return user_path("XDG_DATA_HOME", ".local/share") / "applications" / DESKTOP_ID


def remove_legacy_files(env):
    """Remove the run-exe.sh copies left by earlier versions, without ever failing.

    Call it only when the change has finished and can no longer be reverted.
    Up to v0.1.26 the copy and the desktop file that ran it were always under
    ~/.local/share; later versions copied it under XDG_DATA_HOME without using it.
    """
    data = user_path("XDG_DATA_HOME", ".local/share")
    for share in dict.fromkeys((data, Path.home() / ".local/share")):
        script = share / "swayshell/swayshell-run-exe.sh"
        desktop = share / "applications" / DESKTOP_ID
        try:
            if not managed_file(script, SCRIPT_MARKER):
                continue
            # With another data home the old desktop file is left over too; never leave it without its script.
            if share != data and os.fsencode(script.name) in existing_config(desktop) \
                    and managed_file(desktop, DESKTOP_MARKER):
                desktop.unlink()
                xdg(commands(desktop)[1], env)  # Not required: a failed refresh does not undo the change.
            script.unlink(missing_ok=True)
        except OSError:
            pass  # Keep foreign files, links and files that cannot be deleted; none of them blocks the change.


def exec_argument(script):
    path = str(script)
    if not path.isprintable():
        raise ValueError("Invalid launcher path")
    # Apply Exec quoting, then escape backslashes for desktop file values.
    quoted = re.sub(r'([\\"`$])', lambda match: "\\" + match[0], path.replace("%", "%%"))
    escaped = quoted.replace("\\", "\\\\")
    return f'"{escaped}"'


def open_command():
    return f'/usr/bin/python3 -IB {exec_argument(Path(__file__).resolve())} open'


def desktop_value(value):
    if not value.isprintable():
        raise ValueError("Invalid desktop value")
    return value.replace("\\", "\\\\")


def desktop_entry():
    return DESKTOP_MARKER + (
        'Type=Application\nName=Ejecutar con Proton\nName[en]=Run with Proton\n'
        f'Exec={open_command()} %f\nMimeType={";".join(MIME_TYPES)};\n'
        'Terminal=false\nNoDisplay=true\nIcon=application-x-executable\nCategories=Game;\n'
    ).encode("utf-8")


def managed_file(path, marker):
    if not os.path.lexists(path):
        return False
    if existing_config(path, limit=len(marker)) != marker:
        raise FileExistsError(path)
    return True


def registered():
    try:
        return managed_file(desktop_path(), DESKTOP_MARKER)
    except OSError:
        return False


def commands(desktop):
    return ([XDG_MIME, "default", DESKTOP_ID, *MIME_TYPES], [UPDATE_DATABASE, str(desktop.parent)])


def current_defaults(env):
    return {mime: xdg([XDG_MIME, "query", "default", mime], env, required=True) for mime in MIME_TYPES}


def update_defaults(previous, staged=None, *, mime_keys=MIME_KEYS):
    """Keep other desktop IDs in their existing order, including explicit fallbacks."""
    own_id = DESKTOP_ID.encode()
    pending = dict.fromkeys(mime_keys, own_id) if staged is not None else {}
    if staged is not None:
        entries = dict(line.strip().split(b"=", 1) for line in staged.splitlines() if b"=" in line)
        if any(entries.get(key, b"").rstrip(b";") != own_id for key in mime_keys):
            raise OSError("Could not stage default application")

    lines = []
    found = active = False

    def append_pending():
        if pending and lines and not lines[-1].endswith(b"\n"):
            lines.append(b"\n")
        lines.extend(key + b"=" + value + b";\n" for key, value in pending.items())
        pending.clear()

    for line in previous.splitlines(keepends=True):
        content = line.strip()
        if content.startswith(b"[") and content.endswith(b"]"):
            if active:
                append_pending()
            active = content == DEFAULT_SECTION
            found |= active
        key, separator, value = content.partition(b"=")
        if active and separator and (key := key.strip()) in mime_keys:
            ids = [item.strip() for item in value.split(b";") if item.strip()]
            if staged is not None or own_id in ids:
                ids = [item for item in ids if item != own_id]
                if staged is not None:
                    ids.insert(0, own_id)
                    pending.pop(key, None)
                if ids:
                    lines.append(key + b"=" + b";".join(ids) + b";\n")
                continue
        lines.append(line)

    if pending and not found:
        lines.append(b"\n" + DEFAULT_SECTION + b"\n")
    append_pending()
    return b"".join(lines)


def write_file(path, content, mode, *, replace):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".swayshell-run-exe-", delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(content)
            stream.flush()
            os.fchmod(stream.fileno(), mode)
            os.fsync(stream.fileno())
        if replace:
            temporary.replace(path)
        else:
            os.link(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def opt_out_path(env):
    return Path(env["XDG_CONFIG_HOME"]) / "swayshell/exe-handler-opt-out"


def configure(enable, env, *, expected=None, preserve_other=False):
    directory = Path(env["XDG_CONFIG_HOME"])
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        opt_out = opt_out_path(env)
        if enable and preserve_other and os.path.lexists(opt_out):
            return
        desktop = desktop_path()
        has_desktop = managed_file(desktop, DESKTOP_MARKER)
        associations = config_file(directory, env, "mimeapps.list", follow_symlinks=False)
        has_associations = os.path.lexists(associations)
        previous = existing_config(associations)
        set_default, refresh = commands(desktop)
        if enable:
            if current_defaults(env) != expected:
                raise OSError("Default applications changed during confirmation")
            types = tuple(mime for mime in MIME_TYPES if not preserve_other or not expected[mime]
                          or expected[mime] == DESKTOP_ID)
            with tempfile.TemporaryDirectory(dir=directory, prefix=".swayshell-run-exe-") as staging:
                if types:
                    xdg([*set_default[:3], *types], {**env, "XDG_CONFIG_HOME": staging,
                        "XDG_CURRENT_DESKTOP": "X-Generic", "KDE_SESSION_VERSION": "", "DE": "generic"}, required=True)
                    updated = update_defaults(previous, (Path(staging) / "mimeapps.list").read_bytes(),
                                              mime_keys=tuple(mime.encode() for mime in types))
                else:
                    updated = previous
            entry = desktop_entry()
            created = False
            try:
                write_file(desktop, entry, 0o644, replace=has_desktop)
                created = not has_desktop
                xdg(refresh, env, required=True)
                if existing_config(associations) != previous:
                    raise OSError("Application settings changed during registration")
                if updated != previous:
                    write_file(associations, updated, 0o600, replace=has_associations)
            except (OSError, subprocess.SubprocessError):
                if created:
                    desktop.unlink(missing_ok=True)
                    xdg(refresh, env)
                raise
            opt_out.unlink(missing_ok=True)
        else:
            write_file(opt_out, b"", 0o600, replace=True)
            updated = update_defaults(previous)
            if updated != previous:
                write_file(associations, updated, 0o600, replace=True)
            if has_desktop:
                desktop.unlink()
                try:
                    xdg(refresh, env, required=True)
                except (OSError, subprocess.SubprocessError):
                    remove_legacy_files(env)  # Already unregistered: the menu cannot offer a retry.
                    raise
        # Last: an earlier failure may revert the new desktop file and needs the old one in place.
        remove_legacy_files(env)
    finally:
        os.close(fd)


def unregister(env):
    """Remove our launcher and only our id from the default-application lists.

    Nothing else is touched: other applications keep their entries and order, and a
    launcher file of the same name that is not ours stays together with its entries.
    The opt-out marker is the user's own choice and stays too.
    """
    directory = Path(env["XDG_CONFIG_HOME"])
    try:
        fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except FileNotFoundError:
        fd = None  # No configuration at all: there are no lists to edit.
    try:
        if fd is not None:
            fcntl.flock(fd, fcntl.LOCK_EX)
        desktop = desktop_path()
        try:
            has_desktop = managed_file(desktop, DESKTOP_MARKER)
        except FileExistsError:
            return  # Not ours: the user replaced it.
        if fd is not None:
            associations = config_file(directory, env, "mimeapps.list", follow_symlinks=False)
            previous = existing_config(associations)
            updated = update_defaults(previous)
            if updated != previous:
                write_file(associations, updated, 0o600, replace=True)
        if has_desktop:
            desktop.unlink()
            xdg(commands(desktop)[1], env, required=True)
    finally:
        if fd is not None:
            os.close(fd)
    remove_legacy_files(env)  # Only after a clean unregistering: an error above keeps the old copy.


def uninstall():
    """Undo install(); a thumbnailer that is not ours stays. Both steps run even if one fails."""
    from exe_thumbnail import setup

    failed = False
    try:
        unregister(xdg_environment())
    except (OSError, subprocess.SubprocessError):
        failed = True
    try:
        setup(False)
    except (FileNotFoundError, ValueError):
        pass  # Missing, or a file of the user's or of another copy: keep it.
    except (OSError, subprocess.SubprocessError):
        failed = True
    return int(failed)


def install():
    """Seed unclaimed types only; explicit registration may replace defaults."""
    from exe_thumbnail import setup

    env = xdg_environment()
    if not os.path.lexists(opt_out_path(env)):
        configure(True, env, expected=current_defaults(env), preserve_other=True)
    setup(True)


def executable(value):
    from local_files import absolute_directory, regular_file

    path = Path(value)
    if not path.is_absolute() or not value.isprintable() or path.suffix.lower() not in {".exe", ".msi"}:
        raise ValueError("Expected an absolute .exe or .msi file")
    with absolute_directory(path.parent) as parent, regular_file(parent, path.name):
        pass
    return path


def game_entry(path):
    """Reuse the sandboxed extractor; a missing embedded icon keeps the generic icon."""
    from local_files import absolute_directory, atomic_write, fd_path, regular_file

    identifier = "swayshell-exe-" + hashlib.sha256(os.fsencode(path)).hexdigest()
    share = user_path("XDG_DATA_HOME", ".local/share")
    icons = user_path("XDG_CACHE_HOME", ".cache") / "swayshell-exe-icons"
    icon = "application-x-executable"
    with absolute_directory(icons, create=True) as parent:
        image = fd_path(parent) / (identifier + ".png")
        if not os.path.lexists(image):
            # Resource limits belong to the extractor process, never the game.
            run_extractor(RUN_EXE.with_name("exe_thumbnail.py"), [str(path), str(icons / image.name)], 10)
        try:
            with regular_file(parent, image.name):
                icon = str(icons / image.name)
        except FileNotFoundError:
            pass
    name = desktop_value(path.stem)
    entry = DESKTOP_MARKER + (
        f'Type=Application\nName={name}\nExec={open_command()} {exec_argument(path)}\n'
        f'Icon={desktop_value(icon)}\nStartupWMClass={desktop_value(path.name)}\n'
        'Terminal=false\nCategories=Game;\n'
    ).encode()
    with absolute_directory(share / "applications", create=True) as parent:
        name = identifier + ".desktop"
        target = fd_path(parent) / name
        if os.path.lexists(target) and not managed_file(target, DESKTOP_MARKER):
            raise FileExistsError(target)
        atomic_write(parent, name, entry)
    # Thumbnail services can be confined (SELinux), so seed their cache from the user's own process.
    run_extractor(RUN_EXE.with_name("exe_thumbnail.py"), ["cache", str(path)], 10)


def notify_failure():
    locale = os.environ.get("LC_ALL") or os.environ.get("LC_MESSAGES") or os.environ.get("LANG") or ""
    with using_language(configured_language(fallback="es" if locale.startswith("es") else "en")):
        body = t("startmenu.exe_open_failed")
    xdg(["/usr/bin/notify-send", "--", "swayshell · Proton", body], os.environ)


def main(args):
    if args == ["open"]:
        return 0
    try:
        if args == ["install"]:
            install()
            return 0
        if args == ["uninstall"]:
            return uninstall()
        if len(args) != 2 or args[0] not in {"open", "launch"}:
            raise ValueError("Invalid arguments")
        path = executable(args[1])
        if args[0] == "open":
            from launch import SESSION_VARIABLES

            session = [f"--setenv={name}={os.environ[name]}" for name in
                       (*SESSION_VARIABLES, "LANG", "LC_ALL", "LC_MESSAGES", "WINEPREFIX", "GAMEID", "PROTONPATH")
                       if name in os.environ]
            # The double click authorizes this launch. Start outside the shell
            # service so its NoNewPrivileges setting is not inherited by Proton.
            result = subprocess.run(  # noqa: S603 - fixed executable, no shell; path follows --
                ["/usr/bin/systemd-run", "--user", "--collect", "--quiet", "--expand-environment=no",
                 "--service-type=exec", *session, "--", "/usr/bin/python3", "-IB", str(Path(__file__).resolve()),
                 "launch", str(path)], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL, timeout=10, check=False,
            ).returncode
            if result:
                notify_failure()
            return result
        if path.suffix.lower() == ".exe":
            try:
                game_entry(path)
            except (OSError, ValueError, subprocess.SubprocessError):
                pass  # Icon extraction must not prevent launching the game.
        return subprocess.run(  # noqa: S603 - repository launcher, validated file, no shell interpolation
            ["/usr/bin/bash", str(RUN_EXE), str(path)], check=False,
        ).returncode
    except (OSError, ValueError, subprocess.SubprocessError):
        if args not in (["install"], ["uninstall"]):
            notify_failure()
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
