"""Storage shared by the installer and the Sway integration."""

import fcntl
import glob
import os
import re
import shlex
import stat
import time
from contextlib import contextmanager
from itertools import islice
from pathlib import Path
from tempfile import NamedTemporaryFile

from swayshell.config import xdg_dir
from swayshell.i18n import t

BEGIN = b"# BEGIN swayshell (scripts/install.sh)"
END = b"# END swayshell (scripts/install.sh)"
SEPARATOR = b"# swayshell added the preceding newline"
WALLPAPER = b"output * bg "
DEFAULT_WALLPAPER = b"# swayshell default wallpaper"
IDLE_MARKER = b"# swayshell lock listener"
IDLE = re.compile(
    rb"^[ \t]*exec(?:_always)?[ \t]+[^\r\n]*?(?<![\w.-])swayidle(?=[\s\"'])"
    rb"[^\r\n]*[ \t\"']lock(?=[ \t\"'\r\n]|$)",
    re.MULTILINE,
)


MAX_CONFIG_BYTES = 128 * 1024
MAX_CONFIG_FILES = 64
# The one dynamic include read (never run) when reporting patterns: the system config of Fedora loads
# its drop-ins with it, and its quoted arguments are the patterns it declares.
LAYERED_INCLUDE = re.compile(r"\$\(\s*(?:\S*/)?layered-include\s+(.*?)\s*\)")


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


def expand_config(text, source, keys_path, *, partial=False, limit=MAX_CONFIG_BYTES, visit=None):
    """`text` with its includes in place, and whether `keys_path` is one of them.

    `limit` bounds the bytes of all the files together. With `partial`, what cannot be
    followed (a dynamic include, a file that cannot be read or does not fit) is left out
    and the rest is still expanded; without it, any of those raises. `visit`, when given, is
    called with the resolved patterns of every include found (also inside the included files) and
    whether they are layered: the expansion replaces those lines with what they load, or with nothing
    when the file is missing. A dynamic include reports no patterns, except
    `$(layered-include PATTERN...)`, which reports the ones it declares, in order, as layered (a file
    of the same name in a later pattern replaces the earlier one); no command runs and neither is
    followed. Includes of the
    system (`/etc/sway/config.d/*`) are followed like any other: an `exec` in the drop-ins that exist
    on this host (the session script of sway-systemd) is seen through them as if it were in the file.
    """
    seen = {source.resolve()}
    keys_path = Path(os.path.abspath(keys_path)) if keys_path is not None else None
    keys_target = keys_path.resolve() if keys_path is not None else None
    budget = limit - len(text.encode())
    managed = False
    variables = dict(os.environ)
    failures = (OSError, ValueError, RuntimeError)

    def resolved(token):
        """`token` with `$NAME`, `${NAME}` and `${NAME:-default}` (unset or empty: the default) replaced.

        The default may have variables, one level of braces deep (`${XDG_CONFIG_HOME:-${HOME}/.config}`).
        """
        def value(match):
            current = variables.get(match[1] or match[3])
            if match[2] is not None and not current:
                return resolved(match[2])
            return match[0] if current is None else current

        return re.sub(r"\${([A-Za-z_]\w*)(?::-((?:[^{}]|\${[^{}]*})*))?}|\$([A-Za-z_]\w*)", value, token)

    def declared(expression, directory):
        """(patterns, layered): what an include declares, resolved (variables, `~`, directory of its file).

        `layered` is for `$(layered-include PATTERN...)`, where a file of a later pattern replaces the
        file of the same name of an earlier one.
        """
        tokens = shlex.split(expression, comments=True)
        layered = len(tokens) == 1 and LAYERED_INCLUDE.fullmatch(tokens[0])
        if layered:
            tokens = shlex.split(layered[1])
        elif "$(" in expression or "`" in expression:
            return [], False
        return [str(directory / os.path.expanduser(resolved(token))) for token in tokens], bool(layered)

    def named(expression, directory):
        """The paths an include names, in order."""
        # Shell commands in include expressions are never evaluated.
        if "$(" in expression or "`" in expression:
            raise ValueError("dynamic include")
        for pattern in declared(expression, directory)[0]:
            matches = list(islice(glob.iglob(pattern), MAX_CONFIG_FILES + 1))
            if len(matches) > MAX_CONFIG_FILES and not partial:
                raise ValueError("too many includes")
            yield from sorted(map(Path, matches))

    def load(candidate):
        """(text, directory) of an included file, or None when there is nothing new to read."""
        nonlocal budget, managed
        if Path(os.path.abspath(candidate)) == keys_path:
            managed = not candidate.is_symlink() and candidate.is_file()
            return None
        try:
            candidate = candidate.resolve(strict=True)
        except FileNotFoundError:
            return None
        if candidate == keys_target or candidate in seen:
            return None
        if len(seen) >= MAX_CONFIG_FILES:
            raise ValueError("too many includes")
        seen.add(candidate)
        if not stat.S_ISREG(candidate.lstat().st_mode):
            raise ValueError("include is not a regular file")
        fd = os.open(candidate, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as handle:
            if not stat.S_ISREG(os.fstat(handle.fileno()).st_mode):
                raise ValueError("include is not a regular file")
            data = handle.read(max(budget, 0) + 1)
        if len(data) > budget:
            raise ValueError("configuration too large")
        budget -= len(data)
        return data.decode(errors="replace" if partial else "strict"), candidate.parent

    def expand(content, directory):
        for line in config_lines(content):
            directive = line.strip()
            setting = re.fullmatch(r"set\s+\$([\w-]+)\s+(.+)", directive)
            if setting:
                variables[setting[1]] = setting[2].strip("\"'")
            if not re.match(r"^include\s+", directive, re.IGNORECASE):
                yield line
                continue
            expression = directive.split(None, 1)[1]
            try:
                if visit is not None:
                    visit(*declared(expression, directory))
                for candidate in named(expression, directory):
                    try:
                        found = load(candidate)
                    except failures:
                        if not partial:
                            raise
                        continue
                    if found:
                        yield from expand(*found)
            except failures:
                if not partial:
                    raise

    if budget < 0 and not partial:
        raise ValueError("configuration too large")
    config = "\n".join(expand(text, source.parent))
    return {"config": config, "managed": managed}


def block_bounds(lines, begin=BEGIN, end=END):
    starts = [index for index, line in enumerate(lines) if line.rstrip(b"\r\n") == begin]
    ends = [index for index, line in enumerate(lines) if line.rstrip(b"\r\n") == end]
    if not starts and not ends:
        return None
    if len(starts) != 1 or len(ends) != 1 or starts[0] >= ends[0]:
        raise ValueError(t("autostart.block"))
    return starts[0], ends[0]


def split_block(content, begin=BEGIN, end=END):
    lines = content.splitlines(keepends=True)
    bounds = block_bounds(lines, begin, end)
    if bounds is None:
        return None
    start, end = bounds
    before = b"".join(lines[:start])
    after = b"".join(lines[end + 1:])
    if not after and start + 1 < end and lines[start + 1].rstrip(b"\r\n") == SEPARATOR:
        before = before.removesuffix(b"\n")
    return before, after


def append_block(content, begin, lines, end):
    separator = []
    if content and not content.endswith(b"\n"):
        content += b"\n"
        separator.append(SEPARATOR)
    return content + b"\n".join([begin, *separator, *lines, end, b""])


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
            if first == 0 or interior[first - 1].rstrip(b"\r\n") != DEFAULT_WALLPAPER
            for line in interior[first:last]]


class ConfigBusy(OSError):
    """Another change to the Sway configuration held the lock for too long."""


@contextmanager
def config_lock(timeout=None):
    """Serialise writers and reloads; with `timeout`, give up with `ConfigBusy` after those seconds."""
    directory = xdg_dir("XDG_STATE_HOME", ".local/state")
    directory.mkdir(parents=True, mode=0o700, exist_ok=True)
    descriptor = os.open(directory / "sway-config.lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    with os.fdopen(descriptor, "rb") as lock:
        if timeout is None:
            fcntl.flock(lock, fcntl.LOCK_EX)
        else:
            deadline = time.monotonic() + timeout
            while True:
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    if time.monotonic() >= deadline:
                        raise ConfigBusy from None
                    time.sleep(0.05)
        yield


def file_version(metadata):
    """What identifies the exact file that was read or written, to notice later changes."""
    return metadata.st_mtime_ns, metadata.st_size, metadata.st_dev, metadata.st_ino, metadata.st_mode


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
