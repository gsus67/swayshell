"""Storage shared by the installer and the Sway integration."""

from contextlib import contextmanager
import fcntl
import glob
from itertools import islice
import os
from pathlib import Path
import re
import shlex
import stat
from tempfile import NamedTemporaryFile

from swayshell.config import xdg_dir
from swayshell.i18n import t


BEGIN = b"# BEGIN swayshell (scripts/install.sh)"
END = b"# END swayshell (scripts/install.sh)"
SEPARATOR = b"# swayshell added the preceding newline"
WALLPAPER = b"output * bg "
IDLE_MARKER = b"# swayshell lock listener"
IDLE = re.compile(
    rb"^[ \t]*exec(?:_always)?[ \t]+[^\r\n]*?(?<![\w.-])swayidle(?=[\s\"'])"
    rb"[^\r\n]*[ \t\"']lock(?=[ \t\"'\r\n]|$)",
    re.MULTILINE,
)


MAX_CONFIG_BYTES = 128 * 1024
MAX_CONFIG_FILES = 64


def config_lines(text):
    pending = ""
    for line in text.splitlines():
        if not line.startswith("#") and line.endswith("\\"):
            pending += line[:-1]
        else:
            yield pending + line
            pending = ""
    if pending:
        yield pending


def expand_config(text, source, keys_path):
    seen = {source.resolve()}
    keys_path = Path(os.path.abspath(keys_path)) if keys_path is not None else None
    keys_target = keys_path.resolve() if keys_path is not None else None
    budget = MAX_CONFIG_BYTES - len(text.encode())
    managed = False
    variables = dict(os.environ)

    def expand(content, directory):
        nonlocal budget, managed
        for line in config_lines(content):
            directive = line.strip()
            setting = re.fullmatch(r"set\s+\$([\w-]+)\s+(.+)", directive)
            if setting:
                variables[setting[1]] = setting[2].strip("\"'")
            if not re.match(r"^include\s+", directive):
                yield line
                continue

            # Shell commands in include expressions are never evaluated.
            expression = directive.split(None, 1)[1]
            if "$(" in expression or "`" in expression:
                raise ValueError("dynamic include")
            for token in shlex.split(expression, comments=True):
                token = re.sub(r"\${([A-Za-z_]\w*)}|\$([A-Za-z_]\w*)",
                               lambda match: variables.get(match[1] or match[2], match[0]), token)
                pattern = directory / os.path.expanduser(token)
                matches = list(islice(glob.iglob(str(pattern)), MAX_CONFIG_FILES + 1))
                if len(matches) > MAX_CONFIG_FILES:
                    raise ValueError("too many includes")
                for candidate in sorted(map(Path, matches)):
                    if Path(os.path.abspath(candidate)) == keys_path:
                        managed = not candidate.is_symlink() and candidate.is_file()
                        continue
                    try:
                        candidate = candidate.resolve(strict=True)
                    except FileNotFoundError:
                        continue
                    if candidate == keys_target:
                        continue
                    if candidate in seen:
                        continue
                    if len(seen) >= MAX_CONFIG_FILES:
                        raise ValueError("too many includes")
                    seen.add(candidate)
                    if not stat.S_ISREG(candidate.lstat().st_mode):
                        raise ValueError("include is not a regular file")
                    fd = os.open(candidate, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
                    with os.fdopen(fd, "rb") as handle:
                        if not stat.S_ISREG(os.fstat(handle.fileno()).st_mode):
                            raise ValueError("include is not a regular file")
                        data = handle.read(budget + 1)
                    budget -= len(data)
                    if budget < 0:
                        raise ValueError("configuration too large")
                    yield from expand(data.decode(), candidate.parent)

    if budget < 0:
        raise ValueError("configuration too large")
    config = "\n".join(expand(text, source.parent))
    return {"config": config, "managed": managed}


def block_bounds(lines):
    start = [index for index, line in enumerate(lines) if line.rstrip(b"\r\n") == BEGIN]
    end = [index for index, line in enumerate(lines) if line.rstrip(b"\r\n") == END]
    if not start and not end:
        return None
    if len(start) != 1 or len(end) != 1 or start[0] >= end[0]:
        raise ValueError(t("autostart.block"))
    return start[0], end[0]


def split_block(content):
    lines = content.splitlines(keepends=True)
    bounds = block_bounds(lines)
    if bounds is None:
        return None
    start, end = bounds
    before = b"".join(lines[:start])
    after = b"".join(lines[end + 1:])
    if not after and start + 1 < end and lines[start + 1].rstrip(b"\r\n") == SEPARATOR:
        before = before.removesuffix(b"\n")
    return before, after


def logical_lines(lines):
    start = 0
    parts = []
    for index, line in enumerate(lines):
        text = line.rstrip(b"\r\n")
        # Sway ignores a trailing backslash on comments in column zero.
        if not text.startswith(b"#") and text != line and text.endswith(b"\\"):
            parts.append(text[:-1])
            continue
        parts.append(text)
        yield start, index + 1, b"".join(parts)
        parts.clear()
        start = index + 1
    if parts:
        yield start, len(lines), b"".join(parts)


def preserved_wallpaper_lines(content):
    lines = content.splitlines(keepends=True)
    bounds = block_bounds(lines)
    if bounds is None:
        return []
    start, end = bounds
    interior = lines[start + 1:end]
    return [line.rstrip(b"\r\n")
            for first, last, directive in logical_lines(interior)
            if directive.startswith(WALLPAPER) or directive == IDLE_MARKER or IDLE.search(directive)
            for line in interior[first:last]]


@contextmanager
def config_lock():
    directory = xdg_dir("XDG_STATE_HOME", ".local/state")
    directory.mkdir(parents=True, mode=0o700, exist_ok=True)
    descriptor = os.open(directory / "sway-config.lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    with os.fdopen(descriptor, "rb") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def write_file(path, content, mode, *, backup=False, before_replace=None):
    with NamedTemporaryFile(dir=path.parent, prefix=".swayshell-", delete=False) as output:
        temporary = Path(output.name)
        try:
            output.write(content)
            output.flush()
            os.fchmod(output.fileno(), mode)
            os.fsync(output.fileno())
            if backup:
                try:
                    os.link(temporary, path)
                except FileExistsError:
                    pass
            else:
                metadata = os.fstat(output.fileno())
                if before_replace is not None:
                    before_replace()
                temporary.replace(path)
                return metadata
        finally:
            temporary.unlink(missing_ok=True)
