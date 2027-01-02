"""Descriptor-relative access for private maintenance files."""

import os
import stat
import tempfile
import unicodedata
from contextlib import contextmanager
from pathlib import Path

DIR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
READ_FLAGS = os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW


def unusable_text(value):
    """Whether a name or path has control characters or cannot be encoded (undecodable bytes)."""
    return any(unicodedata.category(char) in {"Cc", "Cs"} for char in value)


@contextmanager
def directory(root, parts=(), *, create=False):
    descriptor = os.dup(root)
    try:
        for part in parts:
            if create:
                try:
                    os.mkdir(part, 0o700, dir_fd=descriptor)
                except FileExistsError:
                    pass
            child = os.open(part, DIR_FLAGS, dir_fd=descriptor)
            os.close(descriptor)
            descriptor = child
        yield descriptor
    finally:
        os.close(descriptor)


@contextmanager
def absolute_directory(path, *, create=False):
    if not path.is_absolute() or ".." in path.parts:
        raise ValueError("Expected an absolute directory")
    root = os.open("/", DIR_FLAGS)
    try:
        with directory(root, path.parts[1:], create=create) as descriptor:
            yield descriptor
    finally:
        os.close(root)


@contextmanager
def regular_file(parent, name):
    descriptor = os.open(name, READ_FLAGS, dir_fd=parent)
    with os.fdopen(descriptor, "rb") as source:
        if not stat.S_ISREG(os.fstat(descriptor).st_mode):
            raise ValueError("Expected a regular file")
        yield source


def fd_path(descriptor):
    return Path("/proc/self/fd") / str(descriptor)


def require_private(info, mode):
    if info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) != mode:
        raise PermissionError("Expected private permissions")


def atomic_write(parent, name, data):
    with tempfile.NamedTemporaryFile(dir=fd_path(parent), delete=False) as output:
        temp = Path(output.name).name
        try:
            require_private(os.fstat(output.fileno()), 0o600)
            output.write(data)
            output.flush()
            os.fsync(output.fileno())
            os.replace(temp, name, src_dir_fd=parent, dst_dir_fd=parent)
            os.fsync(parent)
        finally:
            if os.path.lexists(fd_path(parent) / temp):
                os.unlink(temp, dir_fd=parent)
