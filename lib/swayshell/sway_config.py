"""Storage shared by the installer and the Sway integration."""

import fcntl
import fnmatch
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
# Matches of a pattern read to sort them: a bound on the walk of the disk, never a list that is followed.
MAX_GLOB_MATCHES = 1024
# Characters kept of the value of a `set`.
MAX_VALUE = 4096
# The one dynamic include followed, reading only (it is never run): the system config of Fedora loads its
# drop-ins with `$(/usr/libexec/sway/layered-include PATTERN...)`, and its arguments are the patterns it
# declares. Any other command, or an argument with shell syntax (`;|&<>`, a backquote, parentheses),
# declares nothing.
LAYERED_INCLUDE = re.compile(r"\$\(\s*/usr/libexec/sway/layered-include\s+([^;|&<>`()]*?)\s*\)")


def pattern_matches(pattern, path):
    """Whether the glob `pattern` matches the real path `path`, component by component, as the include does.

    `*` does not cross `/` and does not match a leading dot. The head of the pattern without wildcards is
    resolved first (`..`, symbolic links), as Sway resolves what it loads, so a file that is not there
    yet is named by the same pattern that would load it.
    """
    parts = pattern.split("/")
    size = next((index for index, part in enumerate(parts) if glob.has_magic(part)), len(parts))
    head = os.path.realpath("/".join(parts[:size]) or ("/" if size else "."))
    if size == len(parts):
        return path == head
    prefix = head.rstrip("/") + "/"
    names = path[len(prefix):].split("/")
    return path.startswith(prefix) and len(names) == len(parts) - size and all(
        fnmatch.fnmatchcase(name, part) and (part.startswith(".") or not name.startswith("."))
        for part, name in zip(parts[size:], names, strict=True)
    )


def file_loader(patterns, layered, paths):
    """`loads(path)`: whether an include with these `patterns` loads `path`.

    `paths` are the files it loads now, in order. A file loads when it is one of them or, if it does not
    exist, when a pattern names it; in a layered include a file of the same name that wins replaces it.
    """
    real = {os.path.realpath(path) for path in paths}
    winners = {os.path.basename(path): os.path.realpath(path) for path in paths} if layered else {}

    def loads(path):
        target = os.path.realpath(path)
        if winners.get(os.path.basename(path), target) != target:
            return False
        return target in real or any(pattern_matches(pattern, target) for pattern in patterns)

    return loads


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
    and the rest is still expanded; without it, any of those raises. The expansion replaces each
    include line with the files it loads now, computed here as Sway does (glob, sorted, the real path
    of a file read once), or with nothing when none exists. At most MAX_CONFIG_FILES - 1 included files
    are read in the whole configuration, in load order: past that `partial` leaves them out and without
    it they raise. The cap counts every included
    path that resolves, except the keys file: a directory or a file without read permission takes a
    place too. An include with more than MAX_CONFIG_FILES patterns, or a pattern with more than
    MAX_GLOB_MATCHES matches, is not followed at all (never a subset), though `visit` still sees it, and
    `visit` and the masking of a layered include see every match, not only the files read.
    A dynamic include loads nothing, except Fedora's
    `$(/usr/libexec/sway/layered-include PATTERN...)`: it is not run, its arguments are the patterns, a
    file of a later pattern replaces the file of the same name of an earlier one and the files load
    sorted by name. Includes of the system (`/etc/sway/config.d/*`) are followed like any other: an
    `exec` in the drop-ins that exist on this host (the session script of sway-systemd) is seen through
    them as if it were in the file.

    `visit`, when given, is called with a function `loads(path)` for every include found (also inside the
    included files, and also when its files cannot be listed: then with its patterns and no files):
    whether that include loads `path`. A file that exists counts when it is one of the
    files loaded (links and `..` resolved; in a layered include, when no other file of its name wins),
    and one that does not exist when a pattern names it (the configuration declares what it loads).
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
            if match[3]:
                # The longest name that is set wins: without a `dir-extra`, `$dir-extra` is `$dir` plus `-extra`.
                name = match[3]
                end = len(name)
                while end > 0 and name[:end] not in variables:
                    end = name.rfind("-", 0, end)
                return variables[name[:end]] + name[end:] if end > 0 else match[0]
            current = variables.get(match[1])
            if match[2] is not None and not current:
                return resolved(match[2])
            return match[0] if current is None else current

        return re.sub(r"\${([A-Za-z_][\w-]*)(?::-((?:[^{}]|\${[^{}]*})*))?}|\$([A-Za-z_][\w-]*)", value, token)

    def declared(expression, directory):
        """(patterns, layered, dynamic): what an include declares, resolved (variables, `~`, its directory)."""
        tokens = shlex.split(expression, comments=True)
        layered = len(tokens) == 1 and LAYERED_INCLUDE.fullmatch(tokens[0])
        if layered:
            tokens = shlex.split(layered[1])
        # Shell commands in include expressions are never evaluated.
        elif "$(" in expression or "`" in expression:
            return [], False, True
        return [str(directory / os.path.expanduser(resolved(token))) for token in tokens], bool(layered), False

    def listed(patterns, layered):
        """The files that exist for the patterns of an include, in the order Sway loads them."""
        if len(patterns) > MAX_CONFIG_FILES:
            raise ValueError("too many includes")
        found = {}
        for pattern in patterns:
            matches = sorted(map(Path, islice(glob.iglob(pattern), MAX_GLOB_MATCHES + 1)))
            if len(matches) > MAX_GLOB_MATCHES:
                raise ValueError("too many includes")
            for match in matches:
                # Layered: one file for each name, the one of the last pattern.
                found[match.name if layered else match] = match
        return [found[name] for name in sorted(found)] if layered else list(found.values())

    def load(candidate):
        """(text, directory) of an included file, or None when there is nothing new to read."""
        nonlocal budget, managed
        if Path(os.path.abspath(candidate)) == keys_path:
            managed = not candidate.is_symlink() and candidate.is_file()
            return None
        is_link = candidate.is_symlink()
        try:
            candidate = candidate.resolve(strict=True)
        except FileNotFoundError:
            return None
        if candidate == keys_target:
            # The same file through a linked directory (`/home` -> `/var/home`); a linked file is not it.
            managed = managed or (not is_link and not keys_path.is_symlink() and candidate.is_file())
            return None
        if candidate in seen:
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
                # Cut before and after: variables built from others must not grow without bound.
                variables[setting[1]] = resolved(setting[2].strip("\"'")[:MAX_VALUE])[:MAX_VALUE]
            if not re.match(r"^include\s+", directive, re.IGNORECASE):
                yield line
                continue
            expression = directive.split(None, 1)[1]
            try:
                patterns, layered, dynamic = declared(expression, directory)
                try:
                    paths = listed(patterns, layered)
                except failures:
                    if not partial:
                        raise
                    paths = []
                if visit is not None:
                    visit(file_loader(patterns, layered, paths))
                if dynamic:
                    raise ValueError("dynamic include")
                for candidate in paths:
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
