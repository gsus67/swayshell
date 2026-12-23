"""Reading QML and JavaScript source without running it: comments and strings out, blocks and Timers found.

Shared by the tests that look at what a file's Timers run (issue #267); it has no tests of its own."""
import re
from pathlib import Path

LITERALS = r"""("(?:\\.|[^"\\\n])*"|'(?:\\.|[^'\\\n])*'|`(?:\\.|[^`\\])*`)|//[^\n]*|/\*[\s\S]*?\*/"""


def code(path: Path) -> str:
    """The file without its comments."""
    return re.sub(LITERALS, lambda match: match.group(1) or "", path.read_text(encoding="utf-8"))


def bare(source: str) -> str:
    """The source without comments and with empty strings: its braces and words are those of the code."""
    return re.sub(LITERALS, lambda match: '""' if match.group(1) else "", source)


def block_end(text: str, start: int) -> int:
    """Index of the brace that closes the one at start."""
    depth = 0
    for index in range(start, len(text)):
        depth += {"{": 1, "}": -1}.get(text[index], 0)
        if depth == 0:
            return index
    raise ValueError("unbalanced braces")


def trigger_handlers(source: str) -> list[str]:
    """What each onTriggered runs: its whole block, or the rest of its line."""
    handlers = []
    for match in re.finditer(r"\bonTriggered:\s*(?:\([^()]*\)\s*=>\s*|function\s*\([^()]*\)\s*)?", source):
        start = match.end()
        if source.startswith("{", start):
            handlers.append(source[start:block_end(source, start) + 1])
        else:
            handlers.append(source[start:].split("\n", 1)[0])
    return handlers


def deferred_handler(source: str, name: str) -> str | None:
    """The one call made by the Timer called name if it only defers it (zero interval, one shot), or None."""
    match = re.search(rf"(?:\bTimer\s*\{{\s*id: {name}\b|\bproperty Timer {name}: Timer\s*\{{)"
                      r"[\s;]*interval: 0[\s;]+onTriggered:[ \t]*([\w.?]+\([^()\n]*\))\s*\}", bare(source))
    return match.group(1) if match else None
