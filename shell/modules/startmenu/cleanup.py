"""On-demand disk cleanup for the start menu and its confirmation terminal."""

import fcntl
import json
import os
import re
import shlex
import stat
import subprocess
import sys
import tempfile
import time
import unicodedata
from collections import Counter
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "lib"))
from swayshell import task_progress
from swayshell.config import xdg_dir
from swayshell.i18n import discard_typed_input, t, using_language, window_prompt

DAY = 24 * 60 * 60
LARGE = 100 * 1024 * 1024
JOURNAL_LIMIT = 50 * 1024 * 1024
DIRECTORY = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
MISSING = (FileNotFoundError, ProcessLookupError)
LOCK_NAME = re.compile(r"\.X\d+-lock|.*\.lock|lock|\.lock", re.IGNORECASE)
PACKAGE = re.compile(r"[A-Za-z0-9@_+][A-Za-z0-9@._+:~^-]*", re.ASCII)
PACKAGED_ARCHIVE = re.compile(r".+\.pkg\.tar(?:\.[a-z0-9]+)?(?:\.sig)?")
TEMP = Path("/tmp")  # noqa: S108 - fixed cleanup category, never used for new files
PROC = Path("/proc")
COREDUMPS = Path("/var/lib/systemd/coredump")
JOURNALS = (Path("/var/log/journal"), Path("/run/log/journal"))
DNF_CACHES = (Path("/var/cache/dnf"), Path("/var/cache/libdnf5"))
FOOT = Path("/usr/bin/foot")
SYSTEMD_RUN = Path("/usr/bin/systemd-run")
PKEXEC = Path("/usr/bin/pkexec")
PACMAN = Path("/usr/bin/pacman")
PACCACHE = Path("/usr/bin/paccache")
DNF = Path("/usr/bin/dnf")
DNF5 = Path("/usr/bin/dnf5")
RPM = Path("/usr/bin/rpm")
FIND = Path("/usr/bin/find")
JOURNALCTL = Path("/usr/bin/journalctl")
NOTIFY = Path("/usr/bin/notify-send")
LOCAL = ("tmp", "cache")
SYSTEM = ("packages", "orphans", "coredumps", "journal")
# Actions that can run behind the progress window: nothing to install first, title of the window.
WINDOW_ACTIONS = {action: (None, "startmenu.cleanup") for action in LOCAL + SYSTEM}
CONSEQUENCES = {
    "chromium": "browser", "google-chrome": "browser", "mozilla": "browser",
    "thumbnails": "thumbnails", "mesa_shader_cache": "shaders", "mesa_shader_cache_db": "shaders",
}


class CleanupError(Exception):
    pass


def available(*tools):
    return all(tool.is_file() and os.access(tool, os.X_OK) for tool in tools)


def cache_root():
    return Path.home() / ".cache"


def settings_path():
    return xdg_dir("XDG_STATE_HOME", ".local/state") / "cleanup.json"


def display_name(value):
    return "".join(char if char.isprintable() and unicodedata.category(char) != "Cf" else "�"
                   for char in value)


def direct_name(value):
    return (isinstance(value, str) and value not in {"", ".", ".."} and "/" not in value
            and display_name(value) == value)


@contextmanager
def directory(path, *, create=False):
    """Open every component without following symlinks, and keep the final descriptor."""
    if not path.is_absolute() or ".." in path.parts:
        raise CleanupError("cleanup.failed")
    descriptor = os.open("/", DIRECTORY)
    try:
        for part in path.parts[1:]:
            if create:
                try:
                    os.mkdir(part, mode=0o700, dir_fd=descriptor)
                except FileExistsError:
                    pass
            child = os.open(part, DIRECTORY, dir_fd=descriptor)
            os.close(descriptor)
            descriptor = child
        yield descriptor
    finally:
        os.close(descriptor)


def mount_points(proc):
    lines = (proc / "self/mountinfo").read_bytes().splitlines()
    paths = set()
    for line in lines:
        fields = line.split()
        if len(fields) < 10 or b"-" not in fields:
            raise CleanupError("cleanup.failed")
        decoded = re.sub(rb"\\([0-7]{3})", lambda match: bytes([int(match[1], 8)]), fields[4])
        paths.add(os.fsdecode(decoded))
    if not paths:
        raise CleanupError("cleanup.failed")
    return paths


def process_paths(base, paths):
    links = [base / "cwd", base / "exe", *(base / "fd").iterdir()]
    for link in links:
        try:
            paths.add(os.readlink(link))
        except MISSING:
            continue
    with (base / "maps").open(encoding="utf-8", errors="surrogateescape") as maps:
        for line in maps:
            fields = line.rstrip("\n").split(None, 5)
            if len(fields) == 6 and fields[5].startswith("/"):
                paths.add(fields[5])


def session_manager(base):
    try:
        comm = (base / "comm").read_text(encoding="ascii").strip()
        if comm not in {"systemd", "(sd-pam)"}:
            return False
        try:
            exe = os.readlink(base / "exe").removesuffix(" (deleted)")
            return exe in {"/usr/lib/systemd/systemd", "/lib/systemd/systemd"}
        except PermissionError:
            uid = os.getuid()
            return (base / "cgroup").read_bytes().splitlines() == [
                f"0::/user.slice/user-{uid}.slice/user@{uid}.service/init.scope".encode()]
    except (OSError, ValueError):
        return False


def known_helper(base):
    """Ayudantes que el núcleo no deja inspeccionar.

    sway lleva capacidades, fusermount3 es setuid, ssh-agent se declara no volcable y
    gnome-keyring-daemon (comm cortado a 15 caracteres) puede llevar capacidades de archivo.
    """
    try:
        comm = (base / "comm").read_text(encoding="ascii").strip()
        fields = (base / "status").read_bytes().splitlines()
        user_ids = next(line.split()[1:] for line in fields if line.startswith(b"Uid:"))
    except (OSError, ValueError, StopIteration):
        return False
    user = str(os.getuid()).encode()
    return ((comm in ("sway", "ssh-agent", "gnome-keyring-d") and user_ids == [user] * 4)
            or (comm == "fusermount3" and user_ids[:2] == [user, b"0"]))


def open_targets(proc):
    """Include user processes, their mappings and mount points. Unknown means in use."""
    try:
        paths = mount_points(proc)
        for base in proc.iterdir():
            if not base.name.isascii() or not base.name.isdecimal():
                continue
            ours = False
            try:
                # /proc/PID may be owned by root for a non-dumpable user process.
                # The status Uid field still identifies the process's real/effective user.
                fields = (base / "status").read_bytes().splitlines()
                user_ids = next(line.split()[1:] for line in fields if line.startswith(b"Uid:"))
                ours = str(os.getuid()).encode() in user_ids
                if ours:
                    process_paths(base, paths)
            except MISSING:
                try:
                    if (ours or base.stat().st_uid == os.getuid()) and base.exists():
                        return None
                except MISSING:
                    continue
            except PermissionError:
                if not (session_manager(base) or known_helper(base)):
                    return None
    except (OSError, StopIteration, CleanupError):
        return None
    return paths | {path.removesuffix(" (deleted)") for path in paths}


def in_use(path, targets):
    if targets is None:
        return True
    name = str(path)
    return any(target == name or target.startswith(name + "/") for target in targets)


def mount_id(descriptor):
    with (PROC / "self/fdinfo" / str(descriptor)).open(encoding="ascii") as info:
        for line in info:
            if line.startswith("mnt_id:"):
                return int(line.split()[1])
    raise CleanupError("cleanup.failed")


def identity(info):
    return info.st_dev, info.st_ino


def fingerprint(info, linked=frozenset()):
    # Al quitar un nombre de un enlace duro cambian st_nlink y st_ctime en los demás.
    if identity(info) in linked:
        return (*identity(info), info.st_mode, info.st_uid, info.st_mtime_ns, info.st_blocks)
    return (*identity(info), info.st_mode, info.st_uid, info.st_nlink,
            info.st_ctime_ns, info.st_mtime_ns, info.st_blocks)


@dataclass
class Node:
    name: str
    info: os.stat_result
    children: tuple = ()

    def files(self):
        yield self.info
        for child in self.children:
            yield from child.files()

    def signature(self, linked=frozenset()):
        return (self.name, fingerprint(self.info, linked),
                tuple(child.signature(linked) for child in self.children))


def allocated(files):
    """Count allocated blocks once, and only when all names of a hard link go."""
    directories = 0
    links = Counter()
    entries = {}
    for info in files:
        if stat.S_ISDIR(info.st_mode):
            directories += info.st_blocks * 512
        else:
            key = identity(info)
            links[key] += 1
            entries[key] = info
    return directories + sum(info.st_blocks * 512 for key, info in entries.items()
                             if links[key] >= info.st_nlink)


@contextmanager
def child_directory(parent, name, expected, filesystem):
    child = os.open(name, DIRECTORY, dir_fd=parent)
    try:
        info = os.fstat(child)
        if fingerprint(info) != fingerprint(expected) or mount_id(child) != filesystem:
            raise CleanupError("cleanup.changed")
        yield child
    finally:
        os.close(child)


def read_tree(parent, name, device, filesystem, cutoff=None, *, info=None, sizing=False):
    """Inspect an entry by descriptor, including nested locks and special files."""
    info = info if info is not None else os.stat(name, dir_fd=parent, follow_symlinks=False)
    mode = info.st_mode
    if info.st_dev != device or not (stat.S_ISDIR(mode) or stat.S_ISREG(mode) or stat.S_ISLNK(mode)):
        raise CleanupError("cleanup.changed")
    # Sin cutoff (caché) se admiten enlaces duros: borrar un nombre no toca los demás.
    if not sizing and (info.st_uid != os.getuid()
                       or (cutoff is not None and ((not stat.S_ISDIR(mode) and info.st_nlink != 1)
                                                   or LOCK_NAME.fullmatch(name) or name.startswith(".#")
                                                   or max(info.st_mtime, info.st_ctime) > cutoff))):
        raise CleanupError("cleanup.changed")
    if not stat.S_ISDIR(mode):
        return Node(name, info)
    with child_directory(parent, name, info, filesystem) as child:
        names = sorted(os.listdir(child))
        nodes = []
        for entry in names:
            try:
                nodes.append(read_tree(child, entry, device, filesystem, cutoff, sizing=sizing))
            except (OSError, CleanupError):
                if not sizing:
                    raise
        if fingerprint(os.fstat(child)) != fingerprint(info):
            raise CleanupError("cleanup.changed")
        return Node(name, info, tuple(nodes))


@dataclass
class LocalPlan:
    root: Path
    root_identity: tuple
    planned: dict = field(default_factory=dict)
    skipped: list = field(default_factory=list)

    @property
    def size(self):
        return allocated(info for node in self.planned.values() for info in node.files())


def marks_at(directory_fd, filename):
    try:
        flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK
        with os.fdopen(os.open(filename, flags, dir_fd=directory_fd), encoding="utf-8") as source:
            info = os.fstat(source.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid():
                return set()
            names = json.load(source)
    except (OSError, ValueError):
        return set()
    return {name for name in names if direct_name(name)} if isinstance(names, list) else set()


def read_marks():
    path = settings_path()
    try:
        with directory(path.parent) as descriptor:
            return marks_at(descriptor, path.name)
    except OSError:
        return set()


def write_marks(descriptor, filename, names):
    anchor = PROC / "self/fd" / str(descriptor)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", dir=anchor, encoding="utf-8", delete=False) as output:
            temporary = Path(output.name).name
            json.dump(sorted(names), output)
            output.write("\n")
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, filename, src_dir_fd=descriptor, dst_dir_fd=descriptor)
        temporary = None
        os.fsync(descriptor)
    finally:
        if temporary is not None:
            os.unlink(temporary, dir_fd=descriptor)


def set_mark(name, enabled):
    if not direct_name(name):
        raise CleanupError("cleanup.failed")
    if enabled:
        with directory(cache_root()) as descriptor:
            info = os.stat(name, dir_fd=descriptor, follow_symlinks=False)
            if info.st_uid != os.getuid() or not stat.S_ISDIR(info.st_mode):
                raise CleanupError("cleanup.changed")
    path = settings_path()
    with directory(path.parent, create=True) as descriptor:
        fcntl.flock(descriptor, fcntl.LOCK_EX)
        names = marks_at(descriptor, path.name)
        if enabled:
            names.add(name)
        else:
            names.discard(name)
        write_marks(descriptor, path.name, names)
        return names


def local_plan(action, targets, marks=None, now=None):
    cache = action == "cache"
    root = cache_root() if cache else TEMP
    cutoff = None if cache else (time.time() if now is None else now) - DAY
    with directory(root) as descriptor:
        root_info = os.fstat(descriptor)
        filesystem = mount_id(descriptor)
        plan = LocalPlan(root, (*identity(root_info), filesystem))
        names = sorted((marks if marks is not None else read_marks()) if cache else os.listdir(descriptor))
        for name in names:
            try:
                info = os.stat(name, dir_fd=descriptor, follow_symlinks=False)
                if cache:
                    if not stat.S_ISDIR(info.st_mode):
                        raise CleanupError("cleanup.changed")
                elif (info.st_uid != os.getuid() or stat.S_ISLNK(info.st_mode) or name.startswith(".#")
                      or max(info.st_mtime, info.st_ctime) > cutoff or LOCK_NAME.fullmatch(name)):
                    continue
                if in_use(root / name, targets):
                    raise CleanupError("cleanup.changed")
                plan.planned[name] = read_tree(descriptor, name, root_info.st_dev, filesystem, cutoff, info=info)
            except (OSError, CleanupError, RecursionError):
                plan.skipped.append(name)
    return plan


@dataclass
class Result:
    freed: int = 0
    skipped: list = field(default_factory=list)
    skipped_count: int = 0


def remove_node(parent, node, filesystem, result, linked=frozenset()):
    info = os.stat(node.name, dir_fd=parent, follow_symlinks=False)
    if fingerprint(info, linked) != fingerprint(node.info, linked):
        raise CleanupError("cleanup.changed")
    if stat.S_ISDIR(info.st_mode):
        with child_directory(parent, node.name, info, filesystem) as child:
            for entry in node.children:
                remove_node(child, entry, filesystem, result, linked)
            current = os.stat(node.name, dir_fd=parent, follow_symlinks=False)
            if identity(current) != identity(info):
                raise CleanupError("cleanup.changed")
            os.rmdir(node.name, dir_fd=parent)
    else:
        os.unlink(node.name, dir_fd=parent)
    if stat.S_ISDIR(info.st_mode) or info.st_nlink == 1:
        result.freed += info.st_blocks * 512


def execute_local(action, plan):
    result = Result(skipped=list(plan.skipped))
    marks = read_marks() if action == "cache" else None
    cutoff = time.time() - DAY if action == "tmp" else None
    linked = frozenset(identity(info) for node in plan.planned.values() for info in node.files()
                       if not stat.S_ISDIR(info.st_mode) and info.st_nlink > 1)
    with directory(plan.root) as descriptor:
        device, inode = identity(os.fstat(descriptor))
        filesystem = mount_id(descriptor)
        if (device, inode, filesystem) != plan.root_identity:
            raise CleanupError("cleanup.changed")
        for name, approved in plan.planned.items():
            try:
                if (marks is not None and name not in marks) or in_use(plan.root / name, open_targets(PROC)):
                    raise CleanupError("cleanup.changed")
                current = read_tree(descriptor, name, device, filesystem, cutoff)
                if current.signature(linked) != approved.signature(linked):
                    raise CleanupError("cleanup.changed")
                remove_node(descriptor, current, filesystem, result, linked)
            except (OSError, CleanupError, RecursionError):
                result.skipped.append(name)
    return result


def cache_choices(marks):
    with directory(cache_root()) as descriptor:
        device = os.fstat(descriptor).st_dev
        filesystem = mount_id(descriptor)
        folders = []
        for name in os.listdir(descriptor):
            if not direct_name(name):
                continue
            try:
                info = os.stat(name, dir_fd=descriptor, follow_symlinks=False)
                if info.st_uid != os.getuid() or not stat.S_ISDIR(info.st_mode):
                    continue
                tree = read_tree(descriptor, name, device, filesystem, info=info, sizing=True)
            except (OSError, CleanupError, RecursionError):
                continue
            size = allocated(tree.files())
            if size:
                folders.append({"name": name, "size": size, "marked": name in marks,
                                "cost": CONSEQUENCES.get(name, "rebuild")})
        return sorted(folders, key=lambda folder: (-folder["size"], folder["name"]))


def distro():
    fields = {}
    try:
        lines = Path("/etc/os-release").read_text(encoding="utf-8").splitlines()
    except OSError:
        return ""
    for line in lines:
        key, separator, value = line.partition("=")
        if separator and key in {"ID", "ID_LIKE"}:
            fields[key] = value.strip("\"'").split()
    for name in fields.get("ID", []) + fields.get("ID_LIKE", []):
        if name in {"arch", "fedora"}:
            return name
    return ""


def query(*command, codes=(0,)):
    output = subprocess.run(command, capture_output=True, timeout=25, check=False,  # noqa: S603 - fixed tools and validated operands
                            text=True, errors="surrogateescape", env={"PATH": "/usr/bin:/bin", "LC_ALL": "C"})
    if output.returncode not in codes or (output.returncode and output.stderr.strip()):
        raise CleanupError("cleanup.failed")
    return output.stdout.splitlines()


def package_names(lines):
    if not all(PACKAGE.fullmatch(line) for line in lines):
        raise CleanupError("cleanup.failed")
    return tuple(sorted(set(lines)))


def file_snapshot(paths):
    """Measure files reported by the package manager without crossing mounts or links."""
    mounts = mount_points(PROC) - {"/"}
    device = os.stat("/").st_dev
    files = {}
    for value in set(paths):
        path = Path(value)
        if not path.is_absolute() or ".." in path.parts or str(path) in mounts:
            continue
        if any(str(parent) in mounts for parent in path.parents):
            continue
        try:
            with directory(path.parent) as parent:
                info = os.stat(path.name, dir_fd=parent, follow_symlinks=False)
                if info.st_dev == device and stat.S_ISREG(info.st_mode):
                    files[str(path)] = info
        except OSError:
            continue
    return files


def removed_files(before):
    """Distinguish a removed inode from a path that has become unreadable."""
    gone = []
    for value, original in before.items():
        path = Path(value)
        try:
            with directory(path.parent) as parent:
                current = os.stat(path.name, dir_fd=parent, follow_symlinks=False)
                if current.st_dev == original.st_dev and identity(current) != identity(original):
                    gone.append(original)
        except FileNotFoundError:
            gone.append(original)
        except (OSError, CleanupError):
            continue
    return gone


def category_files(root, matches, levels):
    def collect(descriptor, prefix, depth):
        for name in os.listdir(descriptor):
            try:
                info = os.stat(name, dir_fd=descriptor, follow_symlinks=False)
                if info.st_dev != device:
                    continue
                path = prefix / name
                if stat.S_ISREG(info.st_mode) and matches(path):
                    files[str(path)] = info
                elif depth and stat.S_ISDIR(info.st_mode):
                    with child_directory(descriptor, name, info, filesystem) as child:
                        collect(child, path, depth - 1)
            except (OSError, CleanupError):
                continue

    files = {}
    try:
        with directory(root) as root_descriptor:
            device = os.fstat(root_descriptor).st_dev
            filesystem = mount_id(root_descriptor)
            collect(root_descriptor, root, levels)
    except FileNotFoundError:
        pass
    return files


@dataclass
class SystemPlan:
    command: tuple
    files: dict
    names: tuple = ()
    journal_files: dict = field(default_factory=dict)

    @property
    def size(self):
        return allocated(self.files.values())

    @property
    def count(self):
        return len(self.names or self.files)


def dnf_settings():
    if available(DNF5):
        return DNF5, "--no-plugins", "--disable-repo=*", DNF_CACHES[1]
    if available(DNF):
        return DNF, "--noplugins", "--disablerepo=*", DNF_CACHES[0]
    return None


def orphan_plan(platform):
    # Tras la ventana el gestor no tiene entrada: el sí ya se pidió allí con esta lista.
    window = task_progress.active() is not None
    if platform == "arch" and available(PACMAN):
        targets = package_names(query(PACMAN, "-Qdtq", codes=(0, 1)))
        if not targets:
            return None
        names = package_names(query(PACMAN, "-Rs", "--print", "--print-format", "%n", "--", *targets))
        files = file_snapshot(query(PACMAN, "-Qlq", "--", *names))
        consent = ("--noconfirm",) if window else ()
        return SystemPlan((PACMAN, "-Rns", *consent, "--", *targets), files, names)
    dnf = dnf_settings() if platform == "fedora" else None
    if dnf and available(RPM):
        binary, no_plugins, no_repos, _ = dnf
        options = (binary, no_plugins, no_repos)
        # Con versión: «nombre.arch» quitaría también las versiones instaladas que no son huérfanas.
        names = package_names(query(*options, "--quiet", "--cacheonly", "repoquery", "--unneeded",
                                    "--queryformat=%{name}-%{evr}.%{arch}\\n"))
        if not names:
            return None
        files = file_snapshot(query(RPM, "-ql", "--", *names))
        if window:
            # Nombres explícitos: solo sale lo aceptado, aunque cambie la lista de huérfanos.
            command = (*options, "--setopt=clean_requirements_on_remove=False", "--assumeyes",
                       "remove", "--", *names)
        else:
            command = (*options, "--setopt=assumeyes=False", "--setopt=assumeno=False",
                       "--setopt=defaultyes=False", "autoremove")
        return SystemPlan(command, files, names)
    return None


def package_cache_plan(platform):
    if platform == "arch" and available(PACMAN, PACCACHE):
        candidates = []
        for line in query(PACCACHE, "-d", "-k3", "-vv", "--nocolor"):
            if not line or line.startswith("==> "):
                continue
            candidate = Path(line)
            if not candidate.is_absolute() or not PACKAGED_ARCHIVE.fullmatch(candidate.name):
                raise CleanupError("cleanup.failed")
            candidates.append(line)
        files = file_snapshot(candidates)
        return SystemPlan((PACCACHE, "-rk3"), files)
    dnf = dnf_settings() if platform == "fedora" else None
    if dnf:
        binary, no_plugins, _, root = dnf
        files = category_files(root, lambda path: path.parent.name == "packages" and path.suffix == ".rpm", 3)
        return SystemPlan((binary, no_plugins, "clean", "packages"), files)
    return None


def core_plan():
    def matches(path):
        return path.name.startswith("core.")

    files = {path: info for path, info in category_files(COREDUMPS, matches, 0).items() if info.st_nlink == 1}
    command = (FIND, "-P", COREDUMPS, "-xdev", "-mindepth", "1", "-maxdepth", "1", "-type", "f",
               "-name", "core.*", "-links", "1", "-delete")
    return SystemPlan(command, files)


def journal_plan():
    all_files, selected = {}, {}
    for root in JOURNALS:
        current = category_files(root, lambda path, root=root: path.parent.parent == root
                                 and path.name.endswith((".journal", ".journal~")), 1)
        all_files.update(current)
        journals = {}
        for path, info in current.items():
            journals.setdefault(Path(path).parent, []).append((path, info))
        for group in journals.values():
            excess = allocated(info for _, info in group) - JOURNAL_LIMIT
            for path, info in sorted(group, key=lambda entry: entry[1].st_mtime_ns):
                if excess <= 0:
                    break
                selected[path] = info
                excess -= info.st_blocks * 512
    return SystemPlan((JOURNALCTL, "--rotate", "--vacuum-size=50M"), selected, journal_files=all_files)


def system_plan(action, platform):
    if not available(PKEXEC):
        return None
    if action == "packages":
        return package_cache_plan(platform)
    if action == "orphans":
        return orphan_plan(platform)
    if action == "coredumps" and available(FIND):
        return core_plan()
    if action == "journal" and available(JOURNALCTL):
        return journal_plan()
    return None


def execute_system(action, plan, platform):
    current = system_plan(action, platform)
    if not current or not current.count or current.command != plan.command or current.names != plan.names:
        raise CleanupError("cleanup.changed")
    if action in {"packages", "coredumps"} and ({path: fingerprint(info) for path, info in current.files.items()}
                                                  != {path: fingerprint(info) for path, info in plan.files.items()}):
        raise CleanupError("cleanup.changed")
    args = (SYSTEMD_RUN, "--user", "--wait", "--pipe", "--quiet", "--collect",
            "--expand-environment=no", "--service-type=exec", "--", PKEXEC, *current.command)
    status = subprocess.run(args, check=False).returncode  # noqa: S603 - fixed tools and validated operands
    result = Result()
    if action == "journal":
        remaining = journal_plan().journal_files
        result.freed = max(0, allocated(current.journal_files.values()) - allocated(remaining.values()))
        remaining_keys = {identity(info) for info in remaining.values()}
        result.skipped_count = sum(identity(info) in remaining_keys for info in current.files.values())
    else:
        # Compare original paths even when the next package-manager plan no longer includes them.
        gone = removed_files(current.files)
        if action != "orphans":
            result.skipped_count = current.count - len(gone)
        else:
            after = orphan_plan(platform)
            result.skipped = sorted(set(current.names) & set(after.names if after else ()))
        result.freed = allocated(gone)
    return result, status


def optional(scan):
    try:
        return scan()
    except (OSError, CleanupError, subprocess.SubprocessError, RecursionError):
        return None


def listing():
    if not available(FOOT, SYSTEMD_RUN):
        return {"rows": [], "folders": [], "large": LARGE}
    marks = read_marks()
    folders = optional(lambda: cache_choices(marks)) or []
    targets = open_targets(PROC)
    platform = distro()
    rows = []
    for action in LOCAL:
        plan = optional(lambda action=action: local_plan(action, targets, marks))
        if action == "cache" and folders:
            rows.append({"id": action, "size": plan.size if plan else 0, "marked": any(f["marked"] for f in folders)})
        elif action == "tmp" and plan and plan.planned:
            rows.append({"id": action, "size": plan.size})
    for action in SYSTEM:
        plan = optional(lambda action=action: system_plan(action, platform))
        if plan and plan.count:
            title = f"packages_{platform}" if action == "packages" else action
            rows.append({"id": action, "title": title, "size": plan.size})
    return {"rows": rows, "folders": folders, "large": LARGE}


def format_size(value):
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if value < 1024 or unit == "TiB":
            return f"{value:g} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024


def report(result, failed=False):
    names = ", ".join(display_name(name) for name in result.skipped)
    body = t("cleanup.result", size=format_size(result.freed), count=len(result.skipped) + result.skipped_count)
    if names:
        body += "\n" + t("cleanup.skipped", names=names)
    if failed:
        body += "\n" + t("cleanup.command_failed")
    print(body, flush=True)
    task_progress.note(body)
    if available(NOTIFY):
        try:
            # Fixed notifier, plain text (no HTML). notify-send interprets backslash
            # escapes, so each backslash is doubled and the user sees it once.
            subprocess.run((NOTIFY, "--", t("startmenu.cleanup"), body.replace("\\", "\\\\")),  # noqa: S603 - fixed notifier, argument list, no shell
                           check=False, timeout=5)
        except (OSError, subprocess.SubprocessError):
            pass


def confirmed(review=""):
    if task_progress.active() is not None:
        return task_progress.ask(window_prompt("cleanup.confirm"), text=review) is True
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        return False
    discard_typed_input()
    try:
        return input(t("cleanup.confirm") + " ").strip().casefold() in {"s", "sí", "si", "y", "yes"}
    except (EOFError, KeyboardInterrupt):
        return False


def terminal(action):
    in_window = task_progress.active() is not None
    if action not in LOCAL + SYSTEM or not (in_window or sys.stdin.isatty() and sys.stdout.isatty()):
        raise CleanupError("cleanup.failed")
    platform = distro()
    is_local = action in LOCAL
    plan = local_plan(action, open_targets(PROC)) if is_local else system_plan(action, platform)
    if plan is None or (not is_local and not plan.count):
        print(t("cleanup.empty"))
        task_progress.note(t("cleanup.empty"))
        return 0
    title = f"packages_{platform}" if action == "packages" else action
    print(t(f"cleanup.{title}"))
    count = len(plan.planned) if is_local else plan.count
    names = plan.planned if is_local else plan.names
    # What the person accepts: printed here and shown with the question in the window.
    head = [t(f"cleanup.about_{title}"), t("cleanup.preview", count=count, size=format_size(plan.size))]
    listed = ["  " + display_name(name) for name in names]
    skipped = []
    if is_local and plan.skipped:
        skipped = [t("cleanup.skipped", names=", ".join(map(display_name, plan.skipped)))]
    print("\n".join([*head, *listed, *skipped]))
    if not count:
        report(Result(skipped=plan.skipped))
        return 0
    if not is_local:
        print(t("startmenu.terminal_command", command=shlex.join(map(str, (PKEXEC, *plan.command)))))
    # The window starts at the top and may cut a long list: what is skipped goes before it.
    if not confirmed("\n".join([*head, *skipped, *listed])):
        print(t("startmenu.terminal_cancelled"))
        return 0
    if is_local:
        report(execute_local(action, plan))
        return 0
    result, status = execute_system(action, plan, platform)
    report(result, failed=status != 0)
    return status


def main(args):
    try:
        if args == ["list"]:
            print(json.dumps(listing()))
        elif len(args) == 3 and args[0] == "mark" and args[2] in {"on", "off"}:
            print(json.dumps(sorted(set_mark(args[1], args[2] == "on"))))
        elif len(args) == 3 and args[0] == "terminal":
            with using_language(args[1]):
                try:
                    return terminal(args[2])
                except CleanupError as error:
                    message = t(str(error))
                except (OSError, RecursionError, subprocess.SubprocessError, KeyboardInterrupt):
                    message = t("cleanup.failed")
                print(message)
                task_progress.note(message)
                return 1
        else:
            return 1
    except (OSError, CleanupError, RecursionError):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
