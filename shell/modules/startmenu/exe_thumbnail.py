"""Register a user thumbnailer and extract Windows icons in a sandbox."""

import contextlib
import hashlib
import os
import resource
import shlex
import stat
import struct
import subprocess
import sys
import tempfile
import zlib
from pathlib import Path
from urllib.parse import quote

BWRAP = "/usr/bin/bwrap"
WRESTOOL = "/usr/bin/wrestool"
ICOTOOL = "/usr/bin/icotool"
# Where the kernel says which SELinux context this process runs in.
SELINUX_CONTEXT = "/proc/self/attr/current"
REGISTRATION = "swayshell-exe.thumbnailer"
MAX_INPUT = 256 << 20
MAX_IMAGE = 4 << 20
PNG = b"\x89PNG\r\n\x1a\n"
# Signature plus the IHDR chunk: our text chunks go right after it.
PNG_HEADER = 33
# Freedesktop thumbnail folders and the largest side each one accepts.
CACHE_SIZES = (("normal", 128), ("large", 256))
# The folder itself plus two levels of subfolders.
MAX_DEPTH = 3
# Writable scratch folder of the sandbox.
WORK = Path("/work")
MAX_PROGRAMS = 500
# Only the chunks that draw the image survive: anything else a program embeds is dropped.
KEPT_CHUNKS = (b"IHDR", b"PLTE", b"tRNS", b"IDAT", b"IEND")
# Exit status of the sandboxed extractor when the program has no usable icon.
NO_ICON = 3
# Where a freedesktop file manager looks for "this program has no thumbnail" notes.
FAILED_FOLDER = ("fail", "swayshell-exe-2")
# Text chunks sit before the pixels; read enough for the longest escaped path.
TAG_WINDOW = 32768


class NoIcon(subprocess.SubprocessError):
    """The program has no icon that can be extracted, now or on a retry."""


class Conflict(ValueError):
    """The registration is there but is not ours: another copy or path, edited, or not a regular file."""


def user_path(variable, default):
    path = Path(os.environ.get(variable, ""))
    return path if path.is_absolute() else Path.home() / default


def run_extractor(script, arguments, timeout):
    """Run the extractor script; its temporary files are removed even if a timeout kills it."""
    # The child makes its work folder under TMPDIR; a killed child cannot clean up, we can.
    with tempfile.TemporaryDirectory(prefix="swayshell-exe-run-") as scratch:
        return subprocess.run(  # noqa: S603 - fixed interpreter and bundled script, no shell
            ["/usr/bin/python3", "-IB", str(script), *arguments], stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env={**os.environ, "TMPDIR": scratch},
            timeout=timeout, check=False,
        )


def registration_directory():
    return user_path("XDG_DATA_HOME", ".local/share") / "thumbnailers"


def registration():
    script = str(Path(__file__).resolve())
    if not script.isprintable():
        raise ValueError("Invalid thumbnailer path")
    argument = shlex.quote(script.replace("%", "%%")).replace("\\", "\\\\")
    return ("[Thumbnailer Entry]\n"
            f"TryExec={WRESTOOL}\n"
            f"Exec=/usr/bin/python3 -IB {argument} %i %o\n"
            "MimeType=application/x-msdownload;application/x-ms-dos-executable;"
            "application/vnd.microsoft.portable-executable;application/x-msdos-program;\n").encode()


def registered():
    from local_files import absolute_directory, regular_file

    try:
        with absolute_directory(registration_directory()) as parent, regular_file(parent, REGISTRATION) as source:
            return source.read(4096) == registration()
    except (OSError, ValueError):
        return False


def ours(parent):
    """Whether the registration in the open directory is ours; False if there is none.

    A link, a directory or any other file that is not a regular one, and a regular file with
    other content (another copy or path, or edited), raise Conflict. It only reads.
    """
    from local_files import regular_file

    try:
        if not stat.S_ISREG(os.stat(REGISTRATION, dir_fd=parent, follow_symlinks=False).st_mode):
            raise Conflict("Conflicting thumbnailer")
        with regular_file(parent, REGISTRATION) as source:
            if source.read(4096) != registration():
                raise Conflict("Conflicting thumbnailer")
    except FileNotFoundError:
        return False
    return True


def removable():
    """Whether setup(False) would remove our registration; it only reads and fails like setup(False).

    A registration that is not ours is kept, so it is not removable. A path that cannot be used
    raises ValueError, as setup(False) does.
    """
    from local_files import absolute_directory

    try:
        with absolute_directory(registration_directory()) as parent:
            return ours(parent)
    except (FileNotFoundError, Conflict):
        return False


def setup(enable):
    """Create or remove our registration; one that is not ours is never touched.

    That case raises Conflict: other content (another copy or path, or edited) and anything
    that is not a regular file, such as a link or a directory. A path that cannot be used
    (not absolute, with "..", not printable) raises the plain ValueError.
    """
    from local_files import absolute_directory, atomic_write

    with absolute_directory(registration_directory(), create=enable) as parent:
        if ours(parent):
            if not enable:
                os.unlink(REGISTRATION, dir_fd=parent)
        elif enable:
            atomic_write(parent, REGISTRATION, registration())


def refusal_marker():
    """The record that the user refused or removed the thumbnails: the installer does not ask again."""
    return user_path("XDG_CONFIG_HOME", ".config") / "swayshell" / "exe-thumbnails-opt-out"


def record_refusal():
    """Create the marker; one that is already there, even a link, is left as it is."""
    marker = refusal_marker()
    marker.parent.mkdir(parents=True, exist_ok=True)
    with contextlib.suppress(FileExistsError):
        os.close(os.open(marker, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))


def png_size(data):
    if len(data) < 33 or data[:16] != PNG + b"\x00\x00\x00\x0dIHDR":
        return 0
    width, height = struct.unpack(">II", data[16:24])
    return width * height if 0 < width <= 1024 and 0 < height <= 1024 else 0


def png_chunks(data):
    """Whole chunks as (type, bytes) up to IEND with checksums verified, or None if damaged.

    Bytes after IEND are ignored.
    """
    if not png_size(data):
        return None
    chunks, offset = [], len(PNG)
    while offset + 12 <= len(data):
        length = struct.unpack_from(">I", data, offset)[0]
        end = offset + 12 + length
        if end > len(data) or zlib.crc32(data[offset + 4:end - 4]) != struct.unpack_from(">I", data, end - 4)[0]:
            return None
        kind = data[offset + 4:offset + 8]
        chunks.append((kind, data[offset:end]))
        if kind == b"IEND":
            return chunks
        offset = end
    return None


def clean_png(data):
    """The same image with only the chunks that draw it, or None if it is damaged."""
    chunks = png_chunks(data)
    kinds = [kind for kind, _ in chunks or ()]
    if not kinds or kinds.count(b"IHDR") != 1 or b"IDAT" not in kinds:
        return None
    return PNG + b"".join(raw for kind, raw in chunks if kind in KEPT_CHUNKS)


def png_complete(data):
    """Nothing but whole, checked drawing chunks closed by IEND: what the sandbox is meant to return."""
    return clean_png(data) == data


def choose(images, limit):
    """Largest frame that fits the limit.

    With only bigger ones: nothing for normal/, otherwise the smallest.
    """
    fitting = [image for image in images if max(struct.unpack(">II", image[16:24])) <= limit]
    if fitting:
        return max(fitting, key=png_size)
    return b"" if limit == CACHE_SIZES[0][1] else min(images, key=png_size)


def read_frames(folder):
    """Valid frames only: a damaged one is skipped so the others still count."""
    images = []
    for candidate in sorted(folder.glob("*.png")):
        with candidate.open("rb") as source:
            image = source.read(MAX_IMAGE + 1)
        image = clean_png(image) if len(image) <= MAX_IMAGE else None
        if image:
            images.append(image)
    return images


def rebuild_icon(work, icon):
    """Write the .ico from the raw resources of the first icon group; leave it empty if there is none.

    wrestool cannot assemble a group whose images are stored under another language.
    """
    raw = work / "resource.bin"

    def read_resource(*selection, check):
        with raw.open("wb") as output:
            subprocess.run(  # noqa: S603 - fixed command in the sandbox
                [WRESTOOL, "--extract", "--raw", *selection, "--", "/input.exe"], stdout=output,
                stderr=subprocess.DEVNULL, check=check, timeout=3,
            )
        with raw.open("rb") as source:
            return source.read(MAX_IMAGE)

    # Every group and language come one after another: the header bounds the first one.
    group = read_resource("--type=14", check=True)
    if len(group) < 6:
        return
    reserved, kind, count = struct.unpack_from("<HHH", group)
    if reserved or kind != 1 or not 1 <= count <= 64 or len(group) < 6 + 14 * count:
        return
    frames, total = [], 0
    for index in range(count):
        description, size, name = struct.unpack_from("<8sIH", group, 6 + 14 * index)
        image = read_resource("--type=3", f"--name={name}", check=False)[:size]
        if image and total + len(image) <= MAX_IMAGE - 6 - 16 * count:
            frames.append((description, image))
            total += len(image)
    if not frames:
        return
    offset = 6 + 16 * len(frames)
    entries = []
    for description, image in frames:
        entries.append(struct.pack("<8sII", description, len(image), offset))
        offset += len(image)
    icon.write_bytes(struct.pack("<HHH", 0, 1, len(frames)) + b"".join(entries)
                     + b"".join(image for _, image in frames))


def extract_icon(*, cache=False):
    """Run inside a namespace with no writable host paths."""
    work = WORK
    icon = work / "resources.ico"
    try:
        with icon.open("wb") as output:
            subprocess.run(  # noqa: S603 - fixed command in the sandbox
                [WRESTOOL, "--extract", "--type=-14", "--", "/input.exe"], stdout=output,
                stderr=subprocess.DEVNULL, check=True, timeout=3,
            )
        if not icon.stat().st_size:
            rebuild_icon(work, icon)
        with icon.open("rb") as source:
            header = source.read(6)
        if len(header) != 6:
            return NO_ICON
        reserved, kind, count = struct.unpack("<HHH", header)
        if reserved or kind != 1 or not 1 <= count <= 64:
            return NO_ICON
        # No check: icotool exits non-zero on an unreadable frame yet leaves the good ones it
        # already wrote, so only the valid frames found afterwards decide the outcome.
        subprocess.run(  # noqa: S603 - fixed command in the sandbox
            [ICOTOOL, "--extract", "--icon", f"--output={work}", "--", str(icon)],
            stderr=subprocess.DEVNULL, check=False, timeout=3,
        )
    except subprocess.CalledProcessError:
        # wrestool rejected this program: the same file fails the same way next time.
        return NO_ICON
    images = read_frames(work)
    if not images:
        return NO_ICON
    if cache:
        # One sandbox run returns both cache sizes: length of the first (0 if none), then both images.
        normal, large = (choose(images, limit) for _, limit in CACHE_SIZES)
        sys.stdout.buffer.write(struct.pack(">I", len(normal)) + normal + large)
    else:
        sys.stdout.buffer.write(choose(images, 1024))
    return 0


def write_output(destination, image, cache):
    from local_files import absolute_directory

    if not destination.is_absolute() or ".." in destination.parts:
        raise ValueError("Invalid thumbnail output")
    # Thumbnail services may supply a private staging path before caching the image.
    if not destination.is_relative_to(cache) and not destination.is_relative_to("/tmp"):  # noqa: S108 - allowlisted broker directory
        raise ValueError("Invalid thumbnail output")
    with absolute_directory(destination.parent) as parent:
        info = os.fstat(parent)
        private_parent = info.st_uid == os.geteuid() and not info.st_mode & 0o022
        flags = os.O_WRONLY | os.O_NOFOLLOW | os.O_NONBLOCK
        if private_parent:
            flags |= os.O_CREAT
        descriptor = os.open(destination.name, flags, 0o600, dir_fd=parent)
        with os.fdopen(descriptor, "wb") as output:
            info = os.fstat(descriptor)
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or
                    info.st_nlink != 1 or info.st_size != 0 or info.st_mode & 0o077):
                raise ValueError("Invalid thumbnail output")
            output.write(image)


def selinux_context():
    """The SELinux context of this process, or None if it cannot be read."""
    try:
        return Path(SELINUX_CONTEXT).read_bytes()
    except OSError:
        return None


def render(source, mode):
    """Run the parsers on a private copy inside the sandbox; return their bounded output."""
    from local_files import absolute_directory, regular_file, require_private

    # Private mkdtemp (0700) in the system temporary directory: under SELinux the
    # thumbnailer domain may create but not remove directories inside ~/.cache.
    with tempfile.TemporaryDirectory(prefix="swayshell-exe-") as work:
        work = Path(work)
        require_private(os.lstat(work), 0o700)
        snapshot = work / "input.exe"
        with absolute_directory(source.parent) as directory, regular_file(directory, source.name) as input_file:
            size = os.fstat(input_file.fileno()).st_size
            if not 0 < size <= MAX_INPUT:
                return None
            with snapshot.open("xb") as output:
                remaining = size
                while remaining:
                    data = input_file.read(min(remaining, 1 << 20))
                    if not data:
                        return None
                    output.write(data)
                    remaining -= len(data)
        # These limits apply to the parsers and their output, after staging the input.
        resource.setrlimit(resource.RLIMIT_FSIZE, (MAX_IMAGE, MAX_IMAGE))
        resource.setrlimit(resource.RLIMIT_AS, (768 << 20, 768 << 20))
        resource.setrlimit(resource.RLIMIT_CPU, (6, 7))
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
        command = [BWRAP, "--unshare-all", "--unshare-user", "--disable-userns", "--die-with-parent", "--new-session",
                   "--clearenv", "--setenv", "LC_ALL", "C", "--cap-drop", "ALL",
                   "--ro-bind", "/usr", "/usr", "--symlink", "usr/lib", "/lib",
                   "--symlink", "usr/lib64", "/lib64", "--dev", "/dev",
                   "--size", str(32 << 20), "--tmpfs", "/work",
                   "--ro-bind", str(snapshot.resolve(strict=True)), "/input.exe",
                   "--ro-bind", str(Path(__file__).resolve()), "/worker.py",
                   "--remount-ro", "/", "--", "/usr/bin/python3", "-IB", "/worker.py", *mode]
        # tumbler runs us as thumb_t, which SELinux does not let write max_user_namespaces.
        context = selinux_context()
        if context is not None and b"thumb_t" in context:
            command.remove("--disable-userns")
        with tempfile.TemporaryFile(dir=work) as rendered, tempfile.TemporaryFile(dir=work) as errors:
            while True:
                try:
                    subprocess.run(  # noqa: S603 - fixed sandbox argv and private input
                        command, stdin=subprocess.DEVNULL, stdout=rendered,
                        stderr=errors if context is None else subprocess.DEVNULL, timeout=8, check=True,
                    )
                    break
                except subprocess.CalledProcessError as error:
                    if error.returncode == NO_ICON:
                        raise NoIcon from error
                    # Unknown context: retry once, only if bwrap says it could not disable user namespaces.
                    errors.seek(0)
                    if "--disable-userns" not in command or b"max_user_namespaces" not in errors.read(4096):
                        raise
                    command.remove("--disable-userns")
            rendered.seek(0)
            output = rendered.read(MAX_IMAGE + 1)
    return output if len(output) <= MAX_IMAGE else None


def thumbnail(source, destination):
    if source.suffix.lower() != ".exe" or not source.is_absolute():
        return 1
    image = render(source, ["extract"])
    if image is None or not png_complete(image):
        return 1
    write_output(destination, image, user_path("XDG_CACHE_HOME", ".cache"))
    return 0


def file_uri(path):
    # Same escaping as GLib: file managers hash this exact text to name thumbnails.
    return "file://" + quote(os.fsencode(path), safe="/!$&'()*+,:=@~")


def thumbnail_name(uri):
    return hashlib.md5(uri.encode("ascii"), usedforsecurity=False).hexdigest() + ".png"


def text_chunk(key, value):
    body = b"tEXt" + key.encode("latin-1") + b"\0" + value.encode("latin-1")
    return struct.pack(">I", len(body) - 4) + body + struct.pack(">I", zlib.crc32(body))


def png_text(data):
    """tEXt entries found before the pixels of a PNG (the first one wins)."""
    found = {}
    if not png_size(data):
        return found
    offset = PNG_HEADER
    while offset + 8 <= len(data):
        length = struct.unpack_from(">I", data, offset)[0]
        kind = data[offset + 4:offset + 8]
        body = data[offset + 8:offset + 8 + length]
        if kind in (b"IDAT", b"IEND") or len(body) < length:
            break
        if kind == b"tEXt":
            key, _, value = body.partition(b"\0")
            found.setdefault(key.decode("latin-1"), value.decode("latin-1"))
        offset += 12 + length
    return found


def modification_times(info):
    """The Thumb::MTime text to write and every text that means this same modification time.

    Whole seconds are what GIO (Nautilus and others) write and compare; tumbler
    (Thunar) >= 4.17 compares seconds.microseconds. With no microseconds both are
    the same text, so the thumbnail is valid for every file manager. With them,
    only the microsecond form is written and only tumbler/Thunar honor it.
    """
    seconds, nanoseconds = divmod(info.st_mtime_ns, 1_000_000_000)
    microseconds = nanoseconds // 1000
    precise = f"{seconds}.{microseconds:06d}"
    return (precise if microseconds else str(seconds)), {str(seconds), precise}


def cached(folder, name, uri, mtimes, size, *, large_only=False):
    """Whether a thumbnail for this version of the program is already there, whoever wrote it."""
    from local_files import absolute_directory, regular_file

    try:
        with absolute_directory(folder) as parent, regular_file(parent, name) as existing:
            text = png_text(existing.read(TAG_WINDOW))
    except (OSError, ValueError):
        return False
    return (text.get("Thumb::URI") == uri and text.get("Thumb::MTime") in mtimes
            and text.get("Thumb::Size", str(size)) == str(size)
            and (not large_only or text.get("X-Swayshell::LargeOnly") == "1"))


def blank_png():
    """The smallest valid image, used as the body of a "no icon" note."""
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    return PNG + chunk(b"IHDR", struct.pack(">II", 1, 1) + b"\x08\x00\x00\x00\x00") + \
        chunk(b"IDAT", zlib.compress(b"\x00\x00")) + chunk(b"IEND", b"")


def cache_thumbnail(source):
    """Seed the freedesktop cache for a program from the user's own (unconfined) process."""
    from local_files import absolute_directory, atomic_write, regular_file

    if source.suffix.lower() != ".exe" or not source.is_absolute():
        return 1
    with absolute_directory(source.parent) as parent, regular_file(parent, source.name) as program:
        info = os.fstat(program.fileno())
    uri = file_uri(source)
    written, mtimes = modification_times(info)
    tags = b"".join((text_chunk("Thumb::URI", uri), text_chunk("Thumb::MTime", written),
                     text_chunk("Thumb::Size", str(info.st_size))))
    # Marks a large/ thumbnail that has no normal/ one, so it is not rendered again.
    large_only = text_chunk("X-Swayshell::LargeOnly", "1")
    root = user_path("XDG_CACHE_HOME", ".cache") / "thumbnails"
    failed = root.joinpath(*FAILED_FOLDER)
    name = thumbnail_name(uri)
    # A current thumbnail is kept whoever wrote it, size by size: only a missing or stale one is made.
    current = {folder: cached(root / folder, name, uri, mtimes, info.st_size) for folder, _ in CACHE_SIZES}
    if cached(root / CACHE_SIZES[1][0], name, uri, mtimes, info.st_size, large_only=True) or all(current.values()):
        return 0
    # A program without an icon is not tried again until it changes.
    if cached(failed, name, uri, mtimes, info.st_size):
        return 1
    try:
        output = render(source, ["extract", "cache"])
    except NoIcon:
        note = blank_png()
        with absolute_directory(failed, create=True) as parent:
            atomic_write(parent, name, note[:PNG_HEADER] + tags + note[PNG_HEADER:])
        return 1
    if output is None or len(output) < 4:
        return 1
    end = 4 + struct.unpack(">I", output[:4])[0]
    normal, large = output[4:end], output[end:]
    if not png_complete(large) or (normal and not png_complete(normal)):
        return 1
    if not normal:
        tags += large_only
    for (folder, _), image in zip(CACHE_SIZES, (normal, large), strict=True):
        if image and not current[folder]:
            with absolute_directory(root / folder, create=True) as parent:
                atomic_write(parent, name, image[:PNG_HEADER] + tags + image[PNG_HEADER:])
    return 0


def find_programs(root, *, limit=MAX_PROGRAMS):
    """Regular .exe files in root and in up to two levels of subfolders, never following links."""
    from local_files import absolute_directory

    found, level = [], [root]
    for depth in range(MAX_DEPTH):
        children = []
        for folder in level:
            try:
                with absolute_directory(folder) as parent, os.scandir(parent) as entries:
                    for entry in sorted(entries, key=lambda item: item.name):
                        if entry.is_dir(follow_symlinks=False):
                            children.append(folder / entry.name)
                        elif entry.name.lower().endswith(".exe") and entry.is_file(follow_symlinks=False):
                            if len(found) >= limit:
                                return found, True
                            found.append(folder / entry.name)
            except OSError:
                if not depth:
                    raise
        level = children
    return found, False


def main(args):
    try:
        if os.geteuid() == 0:
            return 1
        if args in (["extract"], ["extract", "cache"]):
            return extract_icon(cache=len(args) == 2)
        if args == ["install"]:
            setup(True)
            refusal_marker().unlink(missing_ok=True)
            return 0
        if args == ["remove"]:
            record_refusal()
            setup(False)
            return 0
        if args == ["decline"]:
            record_refusal()
            return 0
        if len(args) == 2 and args[0] == "cache":
            return cache_thumbnail(Path(args[1]))
        if len(args) == 2:
            return thumbnail(*map(Path, args))
    except (OSError, ValueError, subprocess.SubprocessError):
        return 1
    return 2


if __name__ == "__main__":
    if sys.argv[1:2] != ["extract"]:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
    os.umask(0o077)
    sys.exit(main(sys.argv[1:]))
