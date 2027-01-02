"""Register the user-owned launcher and edit only its file associations."""

import fcntl
import hashlib
import os
import re
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from default_apps import (
    XDG_MIME,
    config_candidates,
    config_file,
    existing_config,
    xdg,
    xdg_environment,
)
from exe_thumbnail import run_extractor, user_path
from local_files import unusable_text
from swayshell.config import configured_language  # default_apps adds lib/ to the path.
from swayshell.i18n import t, using_language

RUN_EXE = Path(__file__).resolve().with_name("run-exe.sh")
DESKTOP_ID = "swayshell-run-exe.desktop"
# The system type of an ordinary .exe: only its application is the one in use for .exe files.
PROGRAM_TYPE = "application/vnd.microsoft.portable-executable"
PE_TYPES = (
    "application/x-ms-dos-executable",
    PROGRAM_TYPE,
    "application/x-msdownload",
)
# Our own type for *.exe, outside application/x-executable: a file manager runs a file of the
# types above itself when it has the execute bit, as every file on an NTFS disk does.
EXE_TYPE = "application/x-swayshell-exe"
MIME_TYPES = (*PE_TYPES, "application/x-msi", "application/x-ms-installer", "application/vnd.ms-msi", EXE_TYPE)
UPDATE_MIME = "/usr/bin/update-mime-database"
MIME_MARKER = b'<?xml version="1.0" encoding="UTF-8"?>\n<!-- swayshell run-exe -->\n'


# Where a PE or NE header is looked for: it is aligned to 4 bytes, not always to 8.
HEADER_OFFSETS = range(64, 1025, 4)


def windows_program_matches():
    """Header rules for PE and NE programs. Libraries and drivers do not match.

    Magic cannot follow the header offset stored at byte 60, so there is one rule per offset.
    """
    rules = []
    for offset in HEADER_OFFSETS:
        rules.append(
            f'<match type="little32" offset="60" value="{offset}">'
            f'<match type="string" offset="{offset}" value="PE\\0\\0">'
            f'<match type="string" offset="{offset + 23}" value="\\0" mask="0x20">'  # No DLL flag.
            f'<match type="little16" offset="{offset + 92}" value="2"/>'  # Windows GUI subsystem.
            f'<match type="little16" offset="{offset + 92}" value="3"/>'  # Console subsystem.
            '</match></match>'
            f'<match type="string" offset="{offset}" value="NE">'
            f'<match type="string" offset="{offset + 13}" value="\\0" mask="0x80"/>'  # No library flag.
            '</match></match>')
    return "".join(rules)


def windows_library_matches():
    """Header rules for PE libraries and drivers and for NE libraries."""
    rules = []
    for offset in HEADER_OFFSETS:
        rules.append(
            f'<match type="little32" offset="60" value="{offset}">'
            f'<match type="string" offset="{offset}" value="PE\\0\\0">'
            f'<match type="string" offset="{offset + 23}" value="\\x20" mask="0x20"/>'  # DLL flag.
            f'<match type="little16" offset="{offset + 92}" value="1"/>'  # Native subsystem: drivers.
            '</match>'
            f'<match type="string" offset="{offset}" value="NE">'
            f'<match type="string" offset="{offset + 13}" value="\\x80" mask="0x80"/>'  # Library flag.
            '</match></match>')
    return "".join(rules)


# *.exe also matches system globs, so GLib reads the content, and there a system PE or NE rule
# (priority 80 or more) beats the name. The 95 rule outranks them for programs only: magic
# ignores the name, so it must tell them from a .dll or a .sys by their header. The 77 rule
# covers any file that starts with MZ and has a null byte in bytes 2 to 64, even one that is not
# a Windows program; it stays below 80 to never override a name. Magic cannot exclude, so
# libraries and drivers are claimed just above it for the type the system gives them when it
# does not find their header (it only looks up to byte 256): application/x-dosexec if byte 24
# is below 0x40, application/x-msdownload otherwise (the usual case).
MIME_PACKAGE = MIME_MARKER + f"""<mime-info xmlns="http://www.freedesktop.org/standards/shared-mime-info">
  <mime-type type="{EXE_TYPE}">
    <comment>Programa de Windows</comment>
    <comment xml:lang="en">Windows program</comment>
    <generic-icon name="application-x-executable"/>
    <glob pattern="*.exe" weight="90"/>
    <magic priority="95">
      <match type="string" offset="0" value="MZ">{windows_program_matches()}</match>
    </magic>
    <magic priority="77">
      <match type="string" offset="0" value="MZ"><match type="string" offset="2:64" value="\\0"/></match>
    </magic>
  </mime-type>
  <mime-type type="application/x-msdownload">
    <magic priority="78">
      <match type="string" offset="0" value="MZ">{windows_library_matches()}</match>
    </magic>
  </mime-type>
  <mime-type type="application/x-dosexec">
    <magic priority="79">
      <match type="string" offset="0" value="MZ">
        <match type="string" offset="24" value="\\0" mask="0xc0">{windows_library_matches()}</match>
      </match>
    </magic>
  </mime-type>
</mime-info>
""".encode()
UPDATE_DATABASE = "/usr/bin/update-desktop-database"
SCRIPT_MARKER = b"#!/usr/bin/bash\n# swayshell run-exe launcher\n"
DESKTOP_MARKER = b"[Desktop Entry]\nX-Swayshell-RunExe=true\n"
DEFAULT_SECTION = b"[Default Applications]"
MIME_KEYS = tuple(mime.encode() for mime in MIME_TYPES)
# Exit status of "uninstall --check" when there is nothing of ours to remove.
NOTHING_TO_REMOVE = 3


def desktop_path():
    return user_path("XDG_DATA_HOME", ".local/share") / "applications" / DESKTOP_ID


def legacy_copies(env):
    """Yield (desktop, script) for the old run-exe.sh copies that are unequivocally ours; either may be None.

    Up to v0.1.26 the copy and the desktop file that ran it were always under
    ~/.local/share; later versions copied it under XDG_DATA_HOME without using it.
    A foreign script keeps its launcher. A foreign launcher under ~/.local/share, when that is
    not the data home, keeps the script only if it names swayshell-run-exe.sh; otherwise the
    script is yielded (and deleted) alone. If that launcher is a link, not a regular file or
    cannot be read, the script is kept too, even when the launcher does not name it.
    """
    data = user_path("XDG_DATA_HOME", ".local/share")
    for share in dict.fromkeys((data, Path.home() / ".local/share")):
        script = share / "swayshell/swayshell-run-exe.sh"
        desktop = share / "applications" / DESKTOP_ID
        try:
            ours = managed_file(script, SCRIPT_MARKER)
            # With another data home the old desktop file is left over too, even if its script is gone.
            old = share != data and os.fsencode(script.name) in existing_config(desktop) \
                and managed_file(desktop, DESKTOP_MARKER)
        except OSError:
            continue  # Keep foreign files, links and files that cannot be read.
        if ours or old:
            yield (desktop if old else None), (script if ours else None)


def remove_legacy_files(env):
    """Remove the run-exe.sh copies left by earlier versions, without ever failing.

    A file that cannot be deleted stays, with no notice. If the old launcher stays, so does its script.

    Call it only when the change has finished and can no longer be reverted.
    """
    for desktop, script in legacy_copies(env):
        try:
            if desktop is not None:
                desktop.unlink()
                xdg(commands(desktop)[1], env)  # Not required: a failed refresh does not undo the change.
            if script is not None:
                script.unlink(missing_ok=True)  # Never leave the launcher without its script.
        except OSError:
            pass  # Files that cannot be deleted do not block the change.


def exec_argument(script):
    path = str(script)
    if unusable_text(path):
        raise ValueError("Invalid launcher path")
    # Apply Exec quoting, then escape backslashes for desktop file values.
    quoted = re.sub(r'([\\"`$])', lambda match: "\\" + match[0], path.replace("%", "%%"))
    escaped = quoted.replace("\\", "\\\\")
    return f'"{escaped}"'


def open_command():
    return f'/usr/bin/python3 -IB {exec_argument(Path(__file__).resolve())} open'


def desktop_value(value):
    if unusable_text(value):
        raise ValueError("Invalid desktop value")
    return value.replace("\\", "\\\\")


def desktop_entry():
    return DESKTOP_MARKER + (
        'Type=Application\nName=Ejecutar con Proton\nName[en]=Run with Proton\n'
        f'Exec={open_command()} %f\nMimeType={";".join(MIME_TYPES)};\n'
        'Terminal=false\nNoDisplay=true\nIcon=application-x-executable\nCategories=Game;\n'
    ).encode()


def managed_file(path, marker):
    """True if the file is ours, False if there is none; FileExistsError for anything else.

    A link, a directory or any other file that is not a regular one is not ours either.
    """
    try:
        mode = os.lstat(path).st_mode
    except FileNotFoundError:
        return False
    if not stat.S_ISREG(mode) or existing_config(path, limit=len(marker)) != marker:
        raise FileExistsError(path)
    return True


def registered():
    try:
        return managed_file(desktop_path(), DESKTOP_MARKER)
    except OSError:
        return False


def mime_package_path():
    return user_path("XDG_DATA_HOME", ".local/share") / "mime/packages/swayshell-run-exe.xml"


def commands(desktop):
    return ([XDG_MIME, "default", DESKTOP_ID, *MIME_TYPES], [UPDATE_DATABASE, str(desktop.parent)],
            [UPDATE_MIME, str(mime_package_path().parent.parent)])


def set_mime_override(enable, env):
    """Add or remove our *.exe type; FileExistsError for a package that is not ours."""
    package = mime_package_path()
    present = managed_file(package, MIME_MARKER)
    if enable:
        write_file(package, MIME_PACKAGE, 0o644, replace=present)
    elif present:
        package.unlink()
    else:
        return
    try:
        xdg(commands(desktop_path())[2], env, required=True)
    except (OSError, subprocess.SubprocessError):
        if not enable:
            write_file(package, MIME_PACKAGE, 0o644, replace=False)  # A retry must refresh again.
        raise


def current_defaults(env):
    return {mime: xdg([XDG_MIME, "query", "default", mime], env, required=True) for mime in MIME_TYPES}


def update_defaults(previous, staged=None, *, mime_keys=MIME_KEYS, desktop_id=DESKTOP_ID,
                    inherited=None):
    """Keep other desktop IDs in their existing order, including explicit fallbacks.

    inherited maps a type to another application's ID that becomes its default. When removing
    (nothing staged), the line of our own type goes whole, whatever it names: the type ceases to
    exist, and a later install would take a leftover for the person's choice.
    """
    own_id = desktop_id.encode()
    assigned = dict(inherited or {})
    if staged is not None:
        assigned.update(dict.fromkeys(mime_keys, own_id))
    pending = dict(assigned)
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
        key = key.strip()
        if active and separator and (key in mime_keys or key in assigned):
            if staged is None and key in mime_keys and key == EXE_TYPE.encode():
                continue
            ids = [item.strip() for item in value.split(b";") if item.strip()]
            chosen = assigned.get(key)
            if chosen or own_id in ids:
                ids = [item for item in ids if item not in (own_id, chosen)]
                if chosen:
                    ids.insert(0, chosen)
                    pending.pop(key, None)
                if ids:
                    lines.append(key + b"=" + b";".join(ids) + b";\n")
                continue
        lines.append(line)

    if pending and not found:
        lines.append(b"\n" + DEFAULT_SECTION + b"\n")
    append_pending()
    return b"".join(lines)


def association_lists(directory, env):
    """The lists that exist and may hold our id: those of the desktop and mimeapps.list.

    A link counts as existing: reading it fails like it always did, and it is never followed.
    """
    return [path for path in config_candidates(directory, env, "mimeapps.list") if os.path.lexists(path)]


def clean_associations(directory, env):
    """Remove our id from every list that exists; one that cannot be edited does not stop the others."""
    failure = None
    for associations in association_lists(directory, env):
        try:
            previous = existing_config(associations)
            updated = update_defaults(previous)
            if updated != previous:
                write_file(associations, updated, 0o600, replace=True)
        except OSError as error:
            failure = failure or error
    if failure:
        raise failure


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
        if enable and not os.access(UPDATE_MIME, os.X_OK):
            raise FileNotFoundError(UPDATE_MIME)  # Before any change: the .exe type needs it.
        desktop = desktop_path()
        has_desktop = managed_file(desktop, DESKTOP_MARKER)
        managed_file(mime_package_path(), MIME_MARKER)  # A foreign one stops here, before any change.
        associations = config_file(directory, env, "mimeapps.list", follow_symlinks=False)
        has_associations = os.path.lexists(associations)
        previous = existing_config(associations)
        set_default, refresh, _ = commands(desktop)
        list_failure = None
        if enable:
            if current_defaults(env) != expected:
                raise OSError("Default applications changed during confirmation")
            types = tuple(mime for mime in MIME_TYPES if not preserve_other or not expected[mime]
                          or expected[mime] == DESKTOP_ID)
            inherited = {}
            if preserve_other and not expected[EXE_TYPE]:
                # Whatever already opens an ordinary .exe keeps doing so. Unclaimed, its type is
                # seeded with ours above, whatever the other system types say.
                other = expected[PROGRAM_TYPE]
                if other not in ("", DESKTOP_ID):
                    inherited = {EXE_TYPE.encode(): os.fsencode(other)}
                    types = tuple(mime for mime in types if mime != EXE_TYPE)
            with tempfile.TemporaryDirectory(dir=directory, prefix=".swayshell-run-exe-") as staging:
                if types:
                    xdg([*set_default[:3], *types], {**env, "XDG_CONFIG_HOME": staging,
                        "XDG_CURRENT_DESKTOP": "X-Generic", "KDE_SESSION_VERSION": "", "DE": "generic"}, required=True)
                    updated = update_defaults(previous, (Path(staging) / "mimeapps.list").read_bytes(),
                                              mime_keys=tuple(mime.encode() for mime in types), inherited=inherited)
                else:
                    updated = update_defaults(previous, mime_keys=(), inherited=inherited)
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
            # Even with another application chosen for the system types: a file manager would still
            # run an executable .exe itself. The default is then the one already chosen for our
            # type, the other application of an ordinary .exe, or ours.
            set_mime_override(True, env)
            update_thumbnailer()
        else:
            write_file(opt_out, b"", 0o600, replace=True)
            try:
                clean_associations(directory, env)  # Not only the list that registration writes to.
            except OSError as error:
                list_failure = error  # Raised at the end: our type and the launcher go anyway.
            set_mime_override(False, env)  # Before the launcher: after a failure the menu can retry.
            if has_desktop:
                desktop.unlink()
                try:
                    xdg(refresh, env, required=True)
                except (OSError, subprocess.SubprocessError):
                    remove_legacy_files(env)  # Already unregistered: the menu cannot offer a retry.
                    raise
        # Last: an earlier failure may revert the new desktop file and needs the old one in place.
        remove_legacy_files(env)
        if list_failure:
            raise list_failure
    finally:
        os.close(fd)


def update_thumbnailer():
    """Bring thumbnails the person already switched on up to the .exe type; never switches them on."""
    from exe_thumbnail import removable as thumbnailer_ours
    from exe_thumbnail import setup

    try:
        if thumbnailer_ours():
            setup(True)
    except (OSError, ValueError):
        pass  # Optional: an unusable thumbnail folder never blocks the launcher.


def unregister(env):
    """Remove our launcher and only our id from the default-application lists.

    Other applications keep their entries and order; the opt-out marker is the user's own
    choice and stays. Our id goes from every list that exists (those of the desktop and
    mimeapps.list), not only from the one install() wrote to. The old run-exe.sh copies
    (see remove_legacy_files) go too when there was no launcher, after a clean
    unregistering, and when update-desktop-database fails after the launcher was
    deleted. They stay when the launcher is not ours, when the
    configuration folder is a link, is not a folder or cannot be opened, when editing the
    lists fails and when deleting the launcher fails. The entries go first: if the launcher
    cannot be deleted, only the entries are gone. If our *.exe type cannot be removed
    (update-mime-database is missing or fails), its package stays for a later retry, the
    launcher and the old copies go anyway and the error is raised at the end.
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
            warn("startmenu.exe_launcher_kept", path=desktop)
            return  # Not ours: the user replaced it.
        if fd is not None:
            clean_associations(directory, env)
        type_failure = None
        try:
            set_mime_override(False, env)
        except FileExistsError:
            pass  # Not ours: it stays.
        except (OSError, subprocess.SubprocessError) as error:
            type_failure = error  # The launcher goes anyway.
        if has_desktop:
            desktop.unlink()
            try:
                xdg(commands(desktop)[1], env, required=True)
            except (OSError, subprocess.SubprocessError):
                remove_legacy_files(env)  # Already unregistered: the menu cannot offer a retry.
                raise
    finally:
        if fd is not None:
            os.close(fd)
    # Not reached when the launcher is not ours or an error above was raised.
    remove_legacy_files(env)
    if type_failure:
        raise type_failure


def uninstall():
    """Undo install(); a launcher or thumbnailer that is not ours stays, with a notice.

    Both steps run even if one fails.
    """
    from exe_thumbnail import REGISTRATION, Conflict, registration_directory, setup

    failed = False
    try:
        unregister(xdg_environment())
    except (OSError, subprocess.SubprocessError):
        failed = True
    try:
        setup(False)
    except FileNotFoundError:
        pass  # Nothing registered.
    except Conflict:
        # Changed, of another copy or path, or not a regular file: only its owner can tell.
        warn("startmenu.exe_thumbnailer_kept", path=registration_directory() / REGISTRATION)
    except ValueError:
        # The data folder or the path of this copy cannot be used: nothing was checked or removed.
        warn("startmenu.exe_thumbnailer_unusable")
        failed = True
    except (OSError, subprocess.SubprocessError):
        failed = True
    return int(failed)


def removable(env):
    """Whether uninstall() would remove something; it only reads."""
    from exe_thumbnail import removable as thumbnailer_removable

    # Like uninstall(): what is not ours is kept (nothing to remove), and an error that would
    # make uninstall() fail is raised too, so that the caller never reports "nothing to do".
    directory = Path(env["XDG_CONFIG_HOME"])
    try:
        # Opened like unregister() does: a link, a path that is not a folder or a folder
        # that cannot be opened fails there too.
        fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except FileNotFoundError:
        fd = None  # No configuration at all: there are no lists to edit.
    try:
        if thumbnailer_removable():
            return True
        try:
            if managed_file(desktop_path(), DESKTOP_MARKER):
                return True
            for associations in (association_lists(directory, env) if fd is not None else ()):
                previous = existing_config(associations)
                if update_defaults(previous) != previous:
                    return True
            return any(legacy_copies(env)) or managed_file(mime_package_path(), MIME_MARKER)
        except FileExistsError:
            return False  # A launcher that is not ours: unregister() stops there.
    finally:
        if fd is not None:
            os.close(fd)


def install():
    """Seed unclaimed types only; explicit registration may replace defaults.

    Thumbnails are not touched: they are only activated when the user asks for them.
    """
    env = xdg_environment()
    if not os.path.lexists(opt_out_path(env)):
        configure(True, env, expected=current_defaults(env), preserve_other=True)


def executable(value):
    from local_files import absolute_directory, regular_file

    path = Path(value)
    if not path.is_absolute() or unusable_text(value) or path.suffix.lower() not in {".exe", ".msi"}:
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


def translated(key, **fields):
    with using_language(configured_language()):
        return t(key, **fields)


def warn(key, **fields):
    print(translated(key, **fields), file=sys.stderr)


def notify_failure():
    body = translated("startmenu.exe_open_failed")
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
        if args == ["uninstall", "--check"]:
            return 0 if removable(xdg_environment()) else NOTHING_TO_REMOVE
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
        if args not in (["install"], ["uninstall"], ["uninstall", "--check"]):
            notify_failure()
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
