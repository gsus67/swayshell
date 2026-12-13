"""Register a user thumbnailer and extract Windows icons in a sandbox."""

import os
from pathlib import Path
import resource
import shlex
import stat
import struct
import subprocess
import sys
import tempfile


BWRAP = "/usr/bin/bwrap"
WRESTOOL = "/usr/bin/wrestool"
ICOTOOL = "/usr/bin/icotool"
REGISTRATION = "swayshell-exe.thumbnailer"
MAX_INPUT = 256 << 20
MAX_IMAGE = 4 << 20
PNG = b"\x89PNG\r\n\x1a\n"


def user_path(variable, default):
    path = Path(os.environ.get(variable, ""))
    return path if path.is_absolute() else Path.home() / default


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


def setup(enable):
    from local_files import absolute_directory, atomic_write, regular_file

    with absolute_directory(registration_directory(), create=enable) as parent:
        try:
            with regular_file(parent, REGISTRATION) as source:
                if source.read(4096) != registration():
                    raise ValueError("Conflicting thumbnailer")
            if not enable:
                os.unlink(REGISTRATION, dir_fd=parent)
        except FileNotFoundError:
            if enable:
                atomic_write(parent, REGISTRATION, registration())


def png_size(data):
    if len(data) < 33 or data[:16] != PNG + b"\x00\x00\x00\x0dIHDR":
        return 0
    width, height = struct.unpack(">II", data[16:24])
    return width * height if 0 < width <= 1024 and 0 < height <= 1024 else 0


def extract_icon():
    """Run inside a namespace with no writable host paths."""
    icon = Path("/work/resources.ico")
    with icon.open("wb") as output:
        subprocess.run(  # noqa: S603 - fixed command in the sandbox
            [WRESTOOL, "--extract", "--type=-14", "--", "/input.exe"], stdout=output,
            stderr=subprocess.DEVNULL, check=True, timeout=3,
        )
    with icon.open("rb") as source:
        header = source.read(6)
    if len(header) != 6:
        return 1
    reserved, kind, count = struct.unpack("<HHH", header)
    if reserved or kind != 1 or not 1 <= count <= 64:
        return 1
    subprocess.run(  # noqa: S603 - fixed command in the sandbox
        [ICOTOOL, "--extract", "--icon", "--output=/work", "--", str(icon)],
        stderr=subprocess.DEVNULL, check=True, timeout=3,
    )
    best = b""
    for candidate in sorted(Path("/work").glob("*.png")):
        with candidate.open("rb") as source:
            image = source.read(MAX_IMAGE + 1)
        if len(image) <= MAX_IMAGE and png_size(image) > png_size(best):
            best = image
    if not best:
        return 1
    sys.stdout.buffer.write(best)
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


def thumbnail(source, destination):
    from local_files import absolute_directory, fd_path, regular_file, require_private

    if source.suffix.lower() != ".exe" or not source.is_absolute():
        return 1
    cache = user_path("XDG_CACHE_HOME", ".cache")
    with absolute_directory(cache / "swayshell-exe", create=True) as parent:
        require_private(os.fstat(parent), 0o700)
        with tempfile.TemporaryDirectory(dir=fd_path(parent)) as work:
            work = Path(work)
            snapshot = work / "input.exe"
            with absolute_directory(source.parent) as directory, regular_file(directory, source.name) as input_file:
                size = os.fstat(input_file.fileno()).st_size
                if not 0 < size <= MAX_INPUT:
                    return 1
                with snapshot.open("xb") as output:
                    remaining = size
                    while remaining:
                        data = input_file.read(min(remaining, 1 << 20))
                        if not data:
                            return 1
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
                       "--remount-ro", "/", "--", "/usr/bin/python3", "-IB", "/worker.py", "extract"]
            with tempfile.TemporaryFile(dir=work) as rendered:
                subprocess.run(  # noqa: S603 - fixed sandbox argv and private input
                    command, stdin=subprocess.DEVNULL, stdout=rendered, stderr=subprocess.DEVNULL, timeout=8, check=True,
                )
                rendered.seek(0)
                image = rendered.read(MAX_IMAGE + 1)
            if len(image) > MAX_IMAGE or not png_size(image):
                return 1
            write_output(destination, image, cache)
    return 0


def main(args):
    try:
        if os.geteuid() == 0:
            return 1
        if args == ["extract"]:
            return extract_icon()
        if args in (["install"], ["remove"]):
            setup(args == ["install"])
            return 0
        if len(args) == 2:
            return thumbnail(*map(Path, args))
    except (OSError, ValueError, subprocess.SubprocessError):
        return 1
    return 2


if __name__ == "__main__":
    if sys.argv[1:] != ["extract"]:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
    os.umask(0o077)
    sys.exit(main(sys.argv[1:]))
