"""Private, user-scoped copies of the shared Proton prefix."""

import errno
import fcntl
import hashlib
import json
import os
import re
import stat
import struct
import subprocess
import sys
import tempfile
import time
import unicodedata
import zipfile
import zlib
from contextlib import ExitStack, contextmanager, nullcontext, suppress
from datetime import UTC, datetime
from pathlib import Path

from local_files import (
    absolute_directory,
    atomic_write,
    directory,
    fd_path,
    regular_file,
    require_private,
    unusable_text,
)

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "lib"))
from swayshell.config import configured_language
from swayshell.i18n import t, using_language

ROOTS = (("Documents",), ("Saved Games",), ("AppData", "Local"),
         ("AppData", "LocalLow"), ("AppData", "Roaming"))
EXCLUDED = {("appdata", "local", name) for name in ("dxvk", "temp", "microsoft", "programs", "openvr")}
EXCLUDED.add(("appdata", "roaming", "microsoft"))
USER_DIRECTORY = ("drive_c", "users", "steamuser")
COPY_DIRECTORY = "Partidas Proton"
COPY_NAME = re.compile(r"(partidas|automatica|antes-de-cargar)-(\d{8}-\d{12})\.zip")
FSTAB = Path("/etc/fstab")
MOUNTINFO = Path("/proc/self/mountinfo")
PROC = Path("/proc")
BLOCK = 1 << 20
MAX_ITEMS = 20_000
MAX_SIZE = 16 << 30
MAX_PATH_BYTES = 4 << 20
MAX_ZIP_METADATA = 16 << 20
NOTIFY_ATTEMPTS = 30
FORMAT = b"swayshell-saves-v1:"


class SavesError(Exception):
    pass


def xdg_dir(variable, default):
    value = Path(os.environ.get(variable, ""))
    return value if value.is_absolute() else Path.home() / default


def prefix_path():
    value = os.environ.get("WINEPREFIX")
    prefix = Path(value).expanduser() if value else xdg_dir("XDG_DATA_HOME", ".local/share") / "umu/default"
    if not prefix.is_absolute() or ".." in prefix.parts:
        raise SavesError("prefix_missing")
    return prefix


@contextmanager
def prefix_user():
    try:
        with absolute_directory(prefix_path().joinpath(*USER_DIRECTORY)) as user:
            yield user
    except FileNotFoundError as error:
        raise SavesError("prefix_missing") from error


def process_active():
    for pid in PROC.iterdir():
        if not pid.name.isascii() or not pid.name.isdecimal():
            continue
        try:
            if (pid / "comm").read_bytes().strip() in {b"wineserver", b"wineserver64", b"wineserver32"}:
                return True
        except (FileNotFoundError, ProcessLookupError):
            continue
        except PermissionError:
            try:
                own_process = pid.stat().st_uid == os.geteuid()
            except FileNotFoundError:
                continue
            if own_process:
                raise
    return False


def require_wine_closed():
    if process_active():
        raise SavesError("wine_open")


def mount_path(field):
    return Path(re.sub(r"\\(040|011|012|134)", lambda match: chr(int(match[1], 8)), field))


def check_mounts(path):
    try:
        fstab = FSTAB.read_text().splitlines()
    except FileNotFoundError:
        return
    mounted = {mount_path(line.split()[4]) for line in MOUNTINFO.read_text().splitlines()}
    for line in fstab:
        fields = line.split()
        if not fields or fields[0].startswith("#") or len(fields) < 2 or not fields[1].startswith("/"):
            continue
        target = mount_path(fields[1])
        if path.is_relative_to(target) and target not in mounted:
            raise SavesError("disk_missing")


def copies_path(folder):
    base = Path(folder) if folder else Path.home() / "Documents"
    if not base.is_absolute() or ".." in base.parts:
        raise SavesError("folder_invalid")
    path = base / COPY_DIRECTORY
    prefix = prefix_path()
    if path.is_relative_to(prefix) or prefix.is_relative_to(path):
        raise SavesError("folder_prefix")
    return path


@contextmanager
def copies_directory(folder, *, create=False):
    path = copies_path(folder)
    check_mounts(path)
    try:
        with absolute_directory(path.parent) as base:
            check_mounts(path)
            if create:
                try:
                    os.mkdir(path.name, 0o700, dir_fd=base)
                except FileExistsError:
                    pass
            with directory(base, (path.name,)) as copies:
                check_mounts(path)
                require_private(os.fstat(copies), 0o700)
                yield copies
    except FileNotFoundError as error:
        raise SavesError("folder_missing") from error


def valid_path(parts, is_dir):
    if len(parts) > 64 or any(not part or part in (".", "..") or "\\" in part
                              or unusable_text(part) for part in parts):
        return False
    if len("/".join(parts).encode("utf-8")) > 4096:
        return False
    lowered = tuple(part.casefold() for part in parts)
    if lowered[:3] in EXCLUDED:
        return False
    return any(parts[:len(root)] == root and (is_dir or len(parts) > len(root)) for root in ROOTS)


def display_name(parts, is_dir):
    """A left-out path that can be shown; unlike plain isprintable(), Unicode spaces stay."""
    name = "/".join(parts) + ("/" if is_dir else "")
    return "".join(char if char.isprintable() or unicodedata.category(char) == "Zs" else "\ufffd" for char in name)


def inventory(user, skipped=None):
    """The files to copy. Names that cannot go into a copy are left out and added to `skipped`."""
    def walk(parent, parts):
        yield parts, True, os.fstat(parent)
        for name in sorted(os.listdir(parent)):
            path = (*parts, name)
            info = os.stat(name, dir_fd=parent, follow_symlinks=False)
            if stat.S_ISDIR(info.st_mode) and valid_path(path, True):
                with directory(parent, (name,)) as child:
                    yield from walk(child, path)
            elif stat.S_ISREG(info.st_mode) and info.st_nlink != 1:
                continue
            elif stat.S_ISREG(info.st_mode) and valid_path(path, False):
                yield path, False, info
            elif (skipped is not None and (stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode))
                    and tuple(part.casefold() for part in path[:3]) not in EXCLUDED):
                skipped.append(display_name(path, stat.S_ISDIR(info.st_mode)))

    entries = []
    total = 0
    paths_size = 0
    for root in ROOTS:
        with ExitStack() as stack:
            try:
                parent = stack.enter_context(directory(user, root))
            except FileNotFoundError:
                continue
            except OSError as error:
                if error.errno in {errno.ELOOP, errno.ENOTDIR}:
                    continue
                raise
            for parts, is_dir, info in walk(parent, root):
                total += 0 if is_dir else info.st_size
                paths_size += len("/".join(parts).encode("utf-8")) + int(is_dir)
                if len(entries) >= MAX_ITEMS or total > MAX_SIZE or paths_size > MAX_PATH_BYTES:
                    raise SavesError("too_large")
                entries.append((parts, is_dir, info))
    return entries


def signature(info):
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def inventory_token(entries):
    payload = [("/".join(parts), is_dir, signature(info)) for parts, is_dir, info in entries]
    return hashlib.sha256(json.dumps(payload).encode()).hexdigest()


def rows(entries):
    return [{"name": "/".join(parts), "bytes": size, "directory": is_dir}
            for parts, is_dir, size in entries]


def copy_data(source, destination, size):
    digest = hashlib.sha256()
    remaining = size
    while remaining:
        chunk = source.read(min(BLOCK, remaining))
        if not chunk:
            raise SavesError("damaged")
        if destination is not None:
            destination.write(chunk)
        digest.update(chunk)
        remaining -= len(chunk)
    if source.read(1):
        raise SavesError("changed")
    return digest.hexdigest()


def manifest(entries):
    payload = sorted(("/".join(parts), is_dir, digest) for parts, is_dir, digest in entries)
    return FORMAT + hashlib.sha256(json.dumps(payload).encode()).hexdigest().encode("ascii")


def write_archive(stream, user, entries):
    digests = []
    writer = zipfile.ZipFile(stream, "w", compression=zipfile.ZIP_DEFLATED) if stream else nullcontext()
    with writer as archive:
        for parts, is_dir, info in entries:
            name = "/".join(parts)
            if is_dir:
                if archive is not None:
                    archive.writestr(name + "/", b"")
                digest = ""
            else:
                with directory(user, parts[:-1]) as parent, regular_file(parent, parts[-1]) as source:
                    if signature(os.fstat(source.fileno())) != signature(info):
                        raise SavesError("changed")
                    output = archive.open(name, "w", force_zip64=True) if archive else nullcontext()
                    with output as destination:
                        digest = copy_data(source, destination, info.st_size)
                    if signature(os.fstat(source.fileno())) != signature(info):
                        raise SavesError("changed")
            digests.append((parts, is_dir, digest))
        fingerprint = manifest(digests)
        if archive is not None:
            archive.comment = fingerprint
    if inventory_token(inventory(user)) != inventory_token(entries):
        raise SavesError("changed")
    return fingerprint


def list_copies(copies):
    result = []
    for name in sorted(os.listdir(copies), reverse=True):
        match = COPY_NAME.fullmatch(name)
        if match:
            info = os.stat(name, dir_fd=copies, follow_symlinks=False)
            if stat.S_ISREG(info.st_mode) and info.st_uid == os.geteuid() and stat.S_IMODE(info.st_mode) == 0o600:
                result.append({"name": name, "kind": match[1], "bytes": info.st_size})
    return sorted(result, key=lambda item: COPY_NAME.fullmatch(item["name"])[2], reverse=True)


@contextmanager
def open_copy(copies, name):
    if not COPY_NAME.fullmatch(name):
        raise SavesError("unsafe")
    with regular_file(copies, name) as source:
        info = os.fstat(source.fileno())
        require_private(info, 0o600)
        if info.st_size > MAX_SIZE + (64 << 20):
            raise SavesError("too_large")
        yield source


class ArchiveReader:
    def __init__(self, source):
        self.source = source
        self.seek = source.seek
        self.tell = source.tell
        self.seekable = source.seekable

    def read(self, size):
        if not 0 <= size <= MAX_ZIP_METADATA:
            raise SavesError("too_large")
        return self.source.read(size)


def open_archive(source):
    comment_size = len(FORMAT) + 64
    end_size = 22 + comment_size
    if os.fstat(source.fileno()).st_size < end_size:
        raise SavesError("damaged")
    source.seek(-end_size, os.SEEK_END)
    end = source.read(end_size)
    if (not end.startswith(b"PK\x05\x06") or int.from_bytes(end[20:22], "little") != comment_size
            or not end[22:].startswith(FORMAT)):
        raise SavesError("damaged")
    return zipfile.ZipFile(ArchiveReader(source))


def automatic_names(copies):
    return [entry["name"] for entry in list_copies(copies) if entry["kind"] == "automatica"]


def prune_copies(copies, stale):
    for name in stale:
        os.unlink(name, dir_fd=copies)
    if stale:
        os.fsync(copies)


def backup(user, copies, kind, *, expected=None, skipped=None):
    require_wine_closed()
    entries = inventory(user, skipped)
    automatic = automatic_names(copies) if kind == "automatica" else []
    if expected is not None and inventory_token(entries) != expected:
        raise SavesError("changed")
    if not entries and kind == "automatica":
        # An empty prefix still represents a change after an earlier automatic copy.
        if not automatic:
            return ""
    elif not entries and kind == "partidas":
        raise SavesError("empty")
    if automatic:
        fingerprint = write_archive(None, user, entries)
        previous_fingerprint = None
        try:
            with open_copy(copies, automatic[0]) as source, open_archive(source) as previous:
                previous_fingerprint = previous.comment
        except (SavesError, OSError, zipfile.BadZipFile, ValueError):
            pass
        if previous_fingerprint == fingerprint:
            prune_copies(copies, automatic[5:])
            return ""
    name = f"{kind}-{datetime.now(UTC):%Y%m%d-%H%M%S%f}.zip"
    with tempfile.NamedTemporaryFile(dir=fd_path(copies)) as temporary:
        require_private(os.fstat(temporary.fileno()), 0o600)
        write_archive(temporary, user, entries)
        require_wine_closed()
        temporary.flush()
        os.fsync(temporary.fileno())
        os.link(Path(temporary.name).name, name, src_dir_fd=copies, dst_dir_fd=copies, follow_symlinks=False)
        os.fsync(copies)
    if kind == "automatica":
        prune_copies(copies, automatic[4:])
    return name


def validated_entries(archive):
    entries = {}
    total = 0
    paths_size = 0
    if len(archive.infolist()) > MAX_ITEMS:
        raise SavesError("too_large")
    for member in archive.infolist():
        is_dir = member.is_dir()
        raw = member.orig_filename
        parts = tuple((raw[:-1] if is_dir else raw).split("/"))
        kind = stat.S_IFMT(member.external_attr >> 16)
        if (not valid_path(parts, is_dir) or parts in entries or
                kind not in (0, stat.S_IFDIR if is_dir else stat.S_IFREG) or
                (is_dir and member.file_size) or member.flag_bits & 1 or
                member.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)):
            raise SavesError("unsafe")
        entries[parts] = member
        total += member.file_size
        paths_size += len(raw.encode("utf-8"))
        if total > MAX_SIZE or paths_size > MAX_PATH_BYTES:
            raise SavesError("too_large")
    for parts in entries:
        for index in range(1, len(parts)):
            parent = entries.get(parts[:index])
            if parent is not None and not parent.is_dir():
                raise SavesError("unsafe")
    return entries


def inspect_copy(copies, name, expected=None, staging=None):
    try:
        with open_copy(copies, name) as source:
            before = signature(os.fstat(source.fileno()))
            with open_archive(source) as archive:
                entries = validated_entries(archive)
                digests = []
                for index, (parts, member) in enumerate(entries.items()):
                    destination = (staging / str(index)).open("xb") if staging is not None and not member.is_dir() else nullcontext()
                    with archive.open(member) as payload, destination as output:
                        digest = copy_data(payload, output, member.file_size)
                    digests.append((parts, member.is_dir(), "" if member.is_dir() else digest))
                fingerprint = manifest(digests)
                if fingerprint != archive.comment:
                    raise SavesError("damaged")
            if signature(os.fstat(source.fileno())) != before or (
                    expected is not None and fingerprint.hex() != expected):
                raise SavesError("changed")
    except (zipfile.BadZipFile, zlib.error, struct.error, OverflowError, RuntimeError, EOFError, ValueError) as error:
        raise SavesError("damaged") from error
    return entries, fingerprint.hex()


def check_destinations(user, entries):
    for parts, member in entries.items():
        try:
            with directory(user, parts[:-1]) as parent:
                info = os.stat(parts[-1], dir_fd=parent, follow_symlinks=False)
        except FileNotFoundError:
            continue
        except OSError as error:
            if error.errno in {errno.ENOTDIR, errno.ELOOP}:
                raise SavesError("destination_unsafe") from error
            raise
        wanted = stat.S_ISDIR if member.is_dir() else stat.S_ISREG
        if not wanted(info.st_mode):
            raise SavesError("destination_unsafe")


def make_directories(user, parts, created):
    for index, name in enumerate(parts):
        with directory(user, parts[:index]) as parent:
            try:
                os.mkdir(name, 0o700, dir_fd=parent)
            except FileExistsError:
                with directory(parent, (name,)):
                    continue
            created.append(parts[:index + 1])


def apply_copy(user, staging, entries):
    """Merge staged files and unwind every completed change if an apply fails."""
    replaced = []
    created = []
    try:
        for index, (parts, member) in enumerate(entries.items()):
            make_directories(user, parts if member.is_dir() else parts[:-1], created)
            if member.is_dir():
                continue
            previous = staging / f"old-{index}"
            with directory(user, parts[:-1]) as parent:
                try:
                    info = os.stat(parts[-1], dir_fd=parent, follow_symlinks=False)
                except FileNotFoundError:
                    previous = None
                else:
                    if not stat.S_ISREG(info.st_mode):
                        raise SavesError("destination_unsafe")
                    os.link(parts[-1], previous, src_dir_fd=parent, follow_symlinks=False)
                os.replace(staging / str(index), parts[-1], dst_dir_fd=parent)
                replaced.append((parts, previous))
    except (OSError, SavesError, KeyboardInterrupt) as error:
        try:
            for parts, previous in reversed(replaced):
                with directory(user, parts[:-1]) as parent:
                    if previous is None:
                        os.unlink(parts[-1], dir_fd=parent)
                    else:
                        os.replace(previous, parts[-1], dst_dir_fd=parent)
            for parts in reversed(created):
                with directory(user, parts[:-1]) as parent:
                    os.rmdir(parts[-1], dir_fd=parent)
        except OSError as rollback_error:
            raise SavesError("rollback_failed") from rollback_error
        raise SavesError("load_failed") from error


def restore(user, copies, name, expected):
    require_wine_closed()
    with tempfile.TemporaryDirectory(dir=fd_path(user), prefix=".swayshell-restore-") as staging:
        staging = Path(staging)
        entries, _ = inspect_copy(copies, name, expected, staging)
        check_destinations(user, entries)
        rollback = backup(user, copies, "antes-de-cargar")
        require_wine_closed()
        apply_copy(user, staging, entries)
        return rollback


def settings(state):
    try:
        with regular_file(state, "settings.json") as source:
            require_private(os.fstat(source.fileno()), 0o600)
            config = json.loads(source.read(16 * 1024))
    except FileNotFoundError:
        return "", False
    if not isinstance(config, dict) or not isinstance(config.get("folder"), str):
        raise SavesError("folder_invalid")
    folder = config["folder"]
    return folder, bool(folder) and config.get("auto") is True


def left_out(skipped):
    return {"skipped": len(skipped), "skipped_names": skipped[:5]} if skipped else {}


def status(folder, automatic):
    result = {"folder": str(copies_path(folder).parent), "chosen": bool(folder), "auto": automatic, "copies": []}
    try:
        with prefix_user() as user:
            skipped = []
            entries = inventory(user, skipped)
            result.update(left_out(skipped))
            result["entries"] = rows((parts, is_dir, 0 if is_dir else info.st_size) for parts, is_dir, info in entries)
            result["token"] = inventory_token(entries)
    except SavesError as error:
        result["notice"] = str(error)
    try:
        with copies_directory(folder) as copies:
            result["copies"] = list_copies(copies)
    except SavesError as error:
        if folder or str(error) != "folder_missing" or not Path(result["folder"]).is_dir():
            result["notice"] = str(error)
    return result


def dispatch(state, action, args):
    folder, automatic = settings(state)
    if action == "status":
        return status(folder, automatic)
    if action == "folder":
        chosen = str(Path(args[0]).expanduser()) if args[0] else ""
        if chosen:
            with copies_directory(chosen, create=True):
                pass
        atomic_write(state, "settings.json", json.dumps({"folder": chosen, "auto": bool(chosen) and automatic}).encode())
        return status(chosen, bool(chosen) and automatic)
    if action == "auto":
        enabled = args[0] == "on"
        if enabled and not folder:
            raise SavesError("choose_first")
        atomic_write(state, "settings.json", json.dumps({"folder": folder, "auto": enabled}).encode())
        return status(folder, enabled)
    if action == "startup" and (not automatic or process_active()):
        return {}
    if action == "view":
        with copies_directory(folder) as copies:
            entries, token = inspect_copy(copies, args[0])
            return {"entries": rows((parts, member.is_dir(), member.file_size) for parts, member in entries.items()),
                    "token": token, "name": args[0]}
    try:
        with prefix_user() as user, copies_directory(folder, create=not folder and action == "save") as copies:
            if action == "load":
                return {"name": args[0], "rollback": restore(user, copies, *args)}
            kind = "automatica" if action == "startup" else "partidas"
            skipped = []
            name = backup(user, copies, kind, expected=args[0] if args else None, skipped=skipped)
            return {"name": name, **left_out(skipped)}
    except SavesError as error:
        if action == "startup" and str(error) in {"prefix_missing", "wine_open"}:
            return {}
        raise


def notify_startup(key, error=None, **fields):
    """The automatic copy runs without a window, so its problems are told in a notification."""
    with using_language(configured_language()):
        body = t(key, **fields)
        if error:
            body = f"{body} {t('exe_saves.' + error)}"
    # notify-send interprets backslash escapes in the body.
    command = ["/usr/bin/notify-send", "--", "swayshell · Proton", body.replace("\\", "\\\\")]
    # At login this may run before the shell offers the notification service: retry until it answers.
    for attempt in range(NOTIFY_ATTEMPTS):
        if attempt:
            time.sleep(1)
        with suppress(OSError, subprocess.SubprocessError):
            result = subprocess.run(command, check=False, timeout=10)  # noqa: S603 - fixed notifier, text follows --
            if result.returncode == 0:
                return


def main(arguments):
    if os.geteuid() == 0:
        return 1
    counts = {"status": 0, "view": 1, "load": 2, "save": 1, "folder": 1, "auto": 1, "startup": 0}
    if not arguments or counts.get(arguments[0]) != len(arguments) - 1:
        return 2
    action, *args = arguments
    state_path = xdg_dir("XDG_STATE_HOME", ".local/state") / "swayshell/exe-saves"
    try:
        if action == "startup" and not state_path.exists():
            return 0
        with absolute_directory(state_path, create=True) as state:
            require_private(os.fstat(state), 0o700)
            descriptor = os.open("lock", os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_RDWR, 0o600, dir_fd=state)
            with os.fdopen(descriptor, "rb") as lock:
                info = os.fstat(lock.fileno())
                if not stat.S_ISREG(info.st_mode):
                    raise ValueError("Expected a regular lock")
                require_private(info, 0o600)
                fcntl.flock(lock, fcntl.LOCK_EX)
                result = dispatch(state, action, args)
                print(json.dumps(result))
    except (SavesError, OSError, ValueError) as error:
        code = str(error) if isinstance(error, SavesError) else "io_error"
        print(json.dumps({"error": code}))
        if action == "startup":
            notify_startup("exe_saves.startup_failed", code)
        return 1
    # Only with a new copy, so that the same names are not reported at every login.
    if action == "startup" and result.get("name") and result.get("skipped"):
        notify_startup("exe_saves.startup_skipped", count=result["skipped"],
                       names=", ".join(result["skipped_names"]))
    return 0


if __name__ == "__main__":
    os.umask(0o077)
    sys.exit(main(sys.argv[1:]))
