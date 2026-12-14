"""Register the user-owned launcher and edit only its file associations."""

import fcntl
import os
from pathlib import Path
import re
import subprocess
import tempfile

from default_apps import XDG_MIME, config_file, existing_config, xdg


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


def paths():
    share = Path.home() / ".local/share"
    return share / "swayshell/swayshell-run-exe.sh", share / "applications" / DESKTOP_ID


def desktop_entry(script):
    path = str(script)
    if not path.isprintable():
        raise ValueError("Invalid launcher path")
    # Apply Exec quoting, then escape backslashes for desktop file values.
    quoted = re.sub(r'([\\"`$])', lambda match: "\\" + match[0], path.replace("%", "%%"))
    escaped = quoted.replace("\\", "\\\\")
    return DESKTOP_MARKER + (
        'Type=Application\nName=Ejecutar con Proton\nName[en]=Run with Proton\n'
        f'Exec="{escaped}" %f\nMimeType={";".join(MIME_TYPES)};\nNoDisplay=true\n'
    ).encode("utf-8")


def managed_file(path, marker):
    if not os.path.lexists(path):
        return False
    if existing_config(path, limit=len(marker)) != marker:
        raise FileExistsError(path)
    return True


def registered():
    for path, marker in zip(paths(), (SCRIPT_MARKER, DESKTOP_MARKER), strict=True):
        try:
            if managed_file(path, marker):
                return True
        except OSError:
            continue
    return False


def commands(desktop):
    return ([XDG_MIME, "default", DESKTOP_ID, *MIME_TYPES], [UPDATE_DATABASE, str(desktop.parent)])


def current_defaults(env):
    return {mime: xdg([XDG_MIME, "query", "default", mime], env, required=True) for mime in MIME_TYPES}


def update_defaults(previous, staged=None):
    """Keep other desktop IDs in their existing order, including explicit fallbacks."""
    own_id = DESKTOP_ID.encode()
    pending = dict.fromkeys(MIME_KEYS, own_id) if staged is not None else {}
    if staged is not None:
        entries = dict(line.strip().split(b"=", 1) for line in staged.splitlines() if b"=" in line)
        if any(entries.get(key, b"").rstrip(b";") != own_id for key in MIME_KEYS):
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
        if active and separator and (key := key.strip()) in MIME_KEYS:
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


def configure(enable, env, *, expected=None):
    directory = Path(env["XDG_CONFIG_HOME"])
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        script, desktop = paths()
        has_script = managed_file(script, SCRIPT_MARKER)
        has_desktop = managed_file(desktop, DESKTOP_MARKER)
        associations = config_file(directory, env, "mimeapps.list", follow_symlinks=False)
        has_associations = os.path.lexists(associations)
        previous = existing_config(associations)
        set_default, refresh = commands(desktop)
        if enable:
            if current_defaults(env) != expected:
                raise OSError("Default applications changed during confirmation")
            with tempfile.TemporaryDirectory(dir=directory, prefix=".swayshell-run-exe-") as staging:
                xdg(set_default, {**env, "XDG_CONFIG_HOME": staging, "XDG_CURRENT_DESKTOP": "X-Generic",
                                  "KDE_SESSION_VERSION": "", "DE": "generic"}, required=True)
                updated = update_defaults(previous, (Path(staging) / "mimeapps.list").read_bytes())
            entry = desktop_entry(script)
            created = []
            try:
                write_file(script, RUN_EXE.read_bytes(), 0o755, replace=has_script)
                if not has_script:
                    created.append(script)
                write_file(desktop, entry, 0o644, replace=has_desktop)
                if not has_desktop:
                    created.append(desktop)
                xdg(refresh, env, required=True)
                if existing_config(associations) != previous:
                    raise OSError("Application settings changed during registration")
                if updated != previous:
                    write_file(associations, updated, 0o600, replace=has_associations)
            except (OSError, subprocess.SubprocessError):
                for path in reversed(created):
                    path.unlink(missing_ok=True)
                if desktop in created:
                    xdg(refresh, env)
                raise
        else:
            updated = update_defaults(previous)
            if updated != previous:
                write_file(associations, updated, 0o600, replace=True)
            if has_desktop:
                desktop.unlink()
            if has_script:
                script.unlink()
            if has_desktop:
                xdg(refresh, env, required=True)
    finally:
        os.close(fd)
