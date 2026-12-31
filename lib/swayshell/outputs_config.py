"""Screen settings kept in outputs.conf: the text of its managed block and how it is read.

The display module saves them (shell/modules/display) and the installer includes the
file in the Sway configuration (scripts/sway-autostart.py). Nothing here runs Sway.
"""

import os
import re
import stat
from collections import Counter

from swayshell.sway_config import SEPARATOR, append_block, block_bounds, logical_lines

FILE_NAME = "outputs.conf"
BEGIN = b"# BEGIN swayshell outputs"
END = b"# END swayshell outputs"
# Only written while a screen is saved as off: without another one, none would have an image.
RESCUE = b"exec_always --no-startup-id ~/.local/bin/swayshellctl display-rescue"
# Screens that are not connected are remembered up to this number.
MAX_KEPT = 32
MAX_FILE_BYTES = 64 * 1024
# Sway cuts a screen identifier at this many bytes, so a longer one would never match.
MAX_IDENTIFIER = 127
# How much of a line or of a variable is followed when looking for `output` lines.
MAX_EXPANDED = 8192
VARIABLE = re.compile(rb"\$\$|\$[^$\s\"']*")
WORD = re.compile(rb"\"[^\"]*\"|'[^']*'|[^\s\"']+")
# Characters that Sway would read as quoting, escapes, variables or separators.
UNSAFE = frozenset("\"'\\$;,{}")
ENTRY = re.compile(
    rb'output "([^"]*)" (?:disable|enable(?: (?:mode(?: --custom)? [0-9x@.Hz]+|scale [0-9.]+'
    rb"|transform [0-9a-z-]+|position -?[0-9]+ -?[0-9]+|adaptive_sync (?:on|off)))*)"
)
GEOMETRY = frozenset((b"mode", b"modeline", b"resolution", b"res", b"position", b"pos", b"scale",
                      b"transform", b"enable", b"disable", b"toggle"))
# The word after these is their value, as in `power toggle`, not another setting.
TAKES_VALUE = frozenset((b"adaptive_sync", b"allow_tearing", b"bg", b"background", b"dpms", b"hdr", b"power"))


def output_keys(items):
    """{name: (key to save it under, identifier)} for the connected screens of get_outputs.

    The key is the "make model serial" identifier, which follows the screen to any
    connector. Without a serial of its own, or with text that cannot be written as it is,
    the connector name is used.
    """
    serials = Counter(item["serial"] for item in items if isinstance(item.get("serial"), str))
    keys = {}
    for item in items:
        fields = (item.get(field) for field in ("make", "model", "serial"))
        identifier = " ".join(field if isinstance(field, str) and field else "Unknown" for field in fields)
        serial = item.get("serial")
        usable = (isinstance(serial, str) and serial not in ("", "Unknown") and serials[serial] == 1
                  and identifier.isprintable() and len(identifier.encode()) <= MAX_IDENTIFIER
                  and not UNSAFE.intersection(identifier))
        keys[item["name"]] = (identifier if usable else item["name"], identifier)
    return keys


def read(path):
    """(content, status) of the file, or (None, None) when it does not exist.

    Raises OSError or ValueError for what must not be rewritten: a link, something that
    is not a regular file, or one too large.
    """
    try:
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return None, None
    with os.fdopen(descriptor, "rb") as handle:
        metadata = os.fstat(handle.fileno())
        if not stat.S_ISREG(metadata.st_mode):
            raise ValueError("not a regular file")
        content = handle.read(MAX_FILE_BYTES + 1)
    if len(content) > MAX_FILE_BYTES:
        raise ValueError("file too large")
    return content, metadata


def split(content):
    """(before, lines inside, after) of the managed block; ValueError when it is malformed."""
    lines = content.splitlines(keepends=True)
    bounds = block_bounds(lines, BEGIN, END)
    if bounds is None:
        return content, [], b""
    start, end = bounds
    return b"".join(lines[:start]), lines[start + 1:end], b"".join(lines[end + 1:])


def by_identifier(line):
    """Whether this saved line names a screen by identifier: connector names have no spaces."""
    return b" " in line.split(b'"')[1]


def merge(content, entries, connected):
    """`content` with the lines `entries` in its managed block.

    Lines saved earlier for screens that are not `connected` (their names and
    identifiers) stay; everything outside the block is left as it was. ValueError when
    the result would be too large to be read again.
    """
    before, inside, after = split(content)
    # The newline added ahead of the block is taken off, so that it is added and marked again.
    if inside and inside[0].rstrip(b"\r\n") == SEPARATOR:
        trimmed = before.removesuffix(b"\n")
        if trimmed and not trimmed.endswith(b"\n"):
            before = trimmed
    replaced = {name.encode("utf-8", "replace") for name in connected}
    kept = [line.rstrip(b"\r\n") for line in inside]
    kept = [line for line in kept if (entry := ENTRY.fullmatch(line)) and entry[1] not in replaced]
    # On reload a later line by connector replaces an earlier one by identifier, so those by
    # connector go first; they are also the first ones dropped when too many are remembered.
    kept = sorted(kept, key=by_identifier)[-MAX_KEPT:]
    block = sorted(kept + [line.encode() for line in entries], key=by_identifier)
    if any(line.endswith(b" disable") for line in block):
        block.append(RESCUE)
    merged = append_block(before, BEGIN, block, END) + after
    if len(merged) > MAX_FILE_BYTES:
        raise ValueError("file too large")
    return merged


def substitute(line, variables):
    """`line` with its variables replaced as Sway does: the longest name that fits wins."""
    def replace(match):
        found = match[0]
        if found == b"$$":
            return b"$"
        # Matches do not overlap, so this takes at most one step per byte of the line.
        for end in range(len(found), 1, -1):
            if found[:end] in variables:
                return variables[found[:end]] + found[end:]
        return found

    return VARIABLE.sub(replace, line[:MAX_EXPANDED])[:MAX_EXPANDED]


def unquote(word):
    """`word` without its surrounding quotes, which Sway removes from the arguments of `output`."""
    quoted = len(word) > 1 and word[:1] == word[-1:] and word[:1] in (b'"', b"'")
    return word[1:-1] if quoted else word


def sets_geometry(content, variables=None):
    """Whether these lines of configuration place, size or switch a screen with `output`.

    `variables` holds those set by earlier lines and receives the ones set by these.
    """
    variables = {} if variables is None else variables
    found = inside = opening = False
    for _, _, line in logical_lines(content.splitlines(keepends=True)):
        words = WORD.findall(line)
        if not words:
            continue
        # Sway also opens the block of a line when `{` comes alone after it, past blank lines.
        if opening and words == [b"{"]:
            inside, opening = True, False
            continue
        opening = False
        if words[0].startswith(b"#"):
            continue
        if len(words) > 2 and words[0].lower() == b"set":
            name = words[1] if words[1].startswith(b"$") else b"$" + words[1]
            variables[name] = unquote(substitute(b" ".join(words[2:]), variables))
            continue
        words = WORD.findall(substitute(line, variables))
        if not words:
            continue
        if inside:
            arguments = words
            inside = words != [b"}"]
        elif words[0].lower() == b"output":
            arguments = words[2:]
            inside = words[-1] == b"{"
            opening = not inside
        else:
            continue
        arguments = [unquote(word).lower() for word in arguments]
        found = found or any(word in GEOMETRY and previous not in TAKES_VALUE
                             for previous, word in zip([b"", *arguments], arguments))
    return found
