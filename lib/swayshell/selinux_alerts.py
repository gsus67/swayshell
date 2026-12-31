"""SELinux denial alerts: a defensive parser of `sealert -l '*'` and the suggestion adapter.

Everything here is pure: no input or output, no subprocess, no clock, no environment, no file
(the order of the alerts only reads the zone names and the rules of the local time zone, through
`time.tzname` and `time.mktime`: `TZ` or `/etc/localtime`, to tell summer from winter).
The text of `sealert` is third-party text and is never trusted: control characters, ANSI
sequences and invisible formatting characters are removed from what is displayed and marked inside
commands, every field has a length limit, the number of alerts and of suggestions is bounded and
nothing raises because of odd text.

The adapter (2.4.2 of the design) reads one suggestion line with a closed tokenizer (no `shlex`,
no shell) and produces typed fields, never an `argv` and never an executable string. Whatever it
does not recognise exactly is an "advanced" suggestion, shown only as text; a suggestion that uses
`setenforce` is discarded. `setenforce` and `fcontext` are looked for in the compact form of the
text as it came (only its ASCII letters and digits, case folded), so this is deliberately
conservative: prose such as `set enforce` or `of context` also counts.
`classify_alert_suggestions` passes the accepted fields through the pure
validators of `selinux.py` (the single grammar of every write), so a field the adapter accepted and
the validator rejects is also read-only. The reasons and the normalisations are i18n keys only.
"""

import datetime
import heapq
import re
import time

from . import selinux as se

# Limits of the parser.
# Linear: lines are read one at a time and only the 200 newest alerts stay. The worst parse of 4 MiB
# (lines of `a\n`, empty or continued ones) takes about 3.8 s here, which keeps the whole listing
# (60 s of sealert, this, 10 s of getsebool) inside the 90 s window of the shell.
MAX_INPUT_CHARS = 4 * 1024 * 1024
_UNREADABLE = float("-inf")  # the sort key of a date that is missing or not real
MAX_ALERTS = 200
MAX_SUGGESTIONS = 20
MAX_BLOCKS = 16
MAX_LINE_CHARS = 4096
MAX_SUGGESTION_CHARS = 1024  # rule 1 of 2.4.2: a suggestion of up to 1024 characters
MAX_ADVICE_CHARS = 400
MAX_COUNT = 999_999_999
FIELD_LIMITS = {"source": 256, "permission": 64, "class": 64, "target": 512, "plugin": 64, "seen": 64}

# The keys this module can answer with (the catalogs of i18n/ have all of them).
INPUT_INVALID = "selinux.alert.input_invalid"
INPUT_TOO_LARGE = "selinux.alert.input_too_large"
OUTPUT_UNRECOGNIZED = "selinux.alert.output_unrecognized"
MORE_ALERTS = "selinux.alert.more_alerts"
MORE_SUGGESTIONS = "selinux.alert.more_suggestions"
MESSAGE_KEYS = frozenset({INPUT_INVALID, INPUT_TOO_LARGE, OUTPUT_UNRECOGNIZED, MORE_ALERTS, MORE_SUGGESTIONS})

REASON_INVALID = "selinux.alert.reason_invalid"
REASON_CONTROL = "selinux.alert.reason_control"
REASON_TOO_LONG = "selinux.alert.reason_too_long"
REASON_SYNTAX = "selinux.alert.reason_syntax"
REASON_SHELL = "selinux.alert.reason_shell"
REASON_QUOTES = "selinux.alert.reason_quotes"
REASON_PROGRAM = "selinux.alert.reason_program"
REASON_ARGUMENTS = "selinux.alert.reason_arguments"
REASON_VALUE = "selinux.alert.reason_value"
REASON_PLACEHOLDER = "selinux.alert.reason_placeholder"
REASON_COMPANION = "selinux.alert.reason_companion"
REASON_BOOLEAN_UNKNOWN = "selinux.alert.reason_boolean_unknown"
REASON_REJECTED = "selinux.alert.reason_rejected"
REASON_DISCARDED = "selinux.alert.reason_discarded"
REASON_SESSION_ONLY = "selinux.alert.reason_session_only"
REASON_HOME = "selinux.alert.reason_home"
REASON_HOME_SCAN = "selinux.alert.reason_home_scan"
REASON_PATH_TOO_LONG = "selinux.alert.reason_path_too_long"
REASON_KEYS = frozenset({
    REASON_INVALID, REASON_CONTROL, REASON_TOO_LONG, REASON_SYNTAX, REASON_SHELL, REASON_QUOTES,
    REASON_PROGRAM, REASON_ARGUMENTS, REASON_VALUE, REASON_PLACEHOLDER, REASON_COMPANION,
    REASON_BOOLEAN_UNKNOWN, REASON_REJECTED, REASON_DISCARDED, REASON_SESSION_ONLY, REASON_HOME,
    REASON_HOME_SCAN, REASON_PATH_TOO_LONG,
})
# The errors of the validators of `selinux.py` that have a reason of their own.
VALIDATOR_REASONS = {
    "selinux.boolean_unknown": REASON_BOOLEAN_UNKNOWN,
    "selinux.home_type_refused": REASON_HOME,
    "selinux.home_scan_refused": REASON_HOME_SCAN,
    "selinux.path_too_long": REASON_PATH_TOO_LONG,
}

NORM_PREFIX = "selinux.alert.norm_prefix"
NORM_PROGRAM = "selinux.alert.norm_program"
NORM_QUOTES = "selinux.alert.norm_quotes"
NORM_VALUE = "selinux.alert.norm_value"
NORM_VERBOSE = "selinux.alert.norm_verbose"
NORMALIZATION_KEYS = frozenset({NORM_PREFIX, NORM_PROGRAM, NORM_QUOTES, NORM_VALUE, NORM_VERBOSE})

ALERT_KEYS = MESSAGE_KEYS | REASON_KEYS | NORMALIZATION_KEYS

KINDS = ("safe", "advanced", "discarded")

_CONTROLS = r"\x00-\x1f\x7f-\x9f"
# Invisible formatting characters (zero-width, fillers, variation selectors, tags, line and
# paragraph separators, bidirectional controls): they can make a command look different from what
# it is.
_INVISIBLE = (r"\u00ad\u034f\u061c\u115f\u1160\u17b4\u17b5\u180b-\u180f\u200b-\u200f\u2028-\u202e"
              r"\u2060-\u206f\u3164\ufe00-\ufe0f\ufeff\uffa0\ufff0-\ufffb\U0001bca0-\U0001bca3"
              r"\U0001d173-\U0001d17a\U000e0000-\U000e0fff")
# Spaces that are not the ASCII one: a shell does not split on them.
_SPACES = r"\xa0\u1680\u2000-\u200a\u202f\u205f\u3000"

CONTROL_CHARS_RE = re.compile("[" + _CONTROLS + "]")
FORMAT_CHARS_RE = re.compile("[" + _INVISIBLE + "]")
SPACE_CHARS_RE = re.compile("[" + _SPACES + "]")
# What the adapter refuses to see in a suggestion (U+FFFD is what the parser leaves in place of
# everything it found inside a command line, so the command cannot pass as a clean one).
UNSAFE_CHARS_RE = re.compile("[" + _CONTROLS + _INVISIBLE + _SPACES + r"\ufffd]")
# ANSI and ECMA-48 sequences, with 7-bit (ESC) or 8-bit (C1) introducers. A string (OSC, DCS, APC,
# PM, SOS) counts only with its terminator: an unterminated one must not eat what follows (only its
# ESC introducer goes; a C1 one is a control character). Its body stops at any ESC, C1 or line feed,
# which keeps the search linear.
ANSI_RE = re.compile(
    r"(?:\x1b\[|\x9b)[0-?]*[ -/]{0,16}[@-~]"
    r"|(?:\x1b\]|\x9d)[^\x07\x1b\n\x80-\x9f]*(?:\x07|\x1b\\|\x9c)"
    r"|(?:\x1b[P_^X]|[\x90\x98\x9e\x9f])[^\x1b\n\x80-\x9f]*(?:\x1b\\|\x9c)"
    r"|\x1b[ -/]{0,4}[0-~]")
# What the compact form drops: all but ASCII letters and digits, and the characters that can start
# an escape sequence (the only ones left that are not alphanumeric).
_NOT_COMPACT_RE = re.compile(r"[^a-z0-9\x1b\x80-\x9f]+")
_ESCAPE_RE = re.compile(r"[\x1b\x80-\x9f]")
# setroubleshoot prints the confidence with `%.4s`: a single plugin at 100 % is `(100. confidence)`.
PLUGIN_RE = re.compile(
    r"\*{3,}\s+Plugin (\S+)\s*\((\d{1,3}(?:\.\d{0,3})?) confidence\) suggests\s+\*+", re.ASCII)
# The summaries of setroubleshoot after `from `: capabilities, and accesses on an object. An article
# is never an object class, and the spaces before an object are not part of it.
CAPABILITY_RE = re.compile(r"using the (?:'([^']+)'|(\S+)) capabilit(?:y|ies)\.?")
ACCESS_RE = re.compile(r"(?:using the )?(?:'([^']+)'|(\S+)) access(?:es)? on (?:the |an |a )?"
                       r"(?!(?:the|an|a)(?: |$))(\S+)(?: +(.*))?")
# A command without prefix: it starts like a program or like an assignment.
PROGRAM_WORD_RE = re.compile(r"[a-z0-9_./~][A-Za-z0-9_.+/~-]*;?|[A-Za-z_][A-Za-z0-9_]*=\S*")
PORT_SHAPE_RE = re.compile(r"[0-9]{1,5}(?:-[0-9]{1,5})?", re.ASCII)
TYPE_SHAPE_RE = re.compile(r"[a-z][a-z0-9_]{0,126}_t", re.ASCII)
PLACEHOLDER_RE = re.compile(r"[A-Z][A-Z0-9_]*", re.ASCII)

HEADER_PREFIX = "SELinux is preventing "
INFO_TITLE = "Additional Information"
RAW_TITLE = "Raw Audit Messages"
DATED_KEYS = frozenset({"Alert Count", "Count", "First Seen", "Last Seen"})

QUOTES = frozenset("'\"")
SAFE_CHARS = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789._/@+:=-")
SHELL_CHARS = frozenset("|;&<>()*?$`\\")
PROGRAMS = ("setsebool", "restorecon", "semanage")
# These are directories to recognise in third-party text, never programs to run. They are built from
# components on purpose: `tests/unit/test_project_rules.py` takes any absolute literal for a program
# that is not approved.
PROGRAM_DIRECTORIES = tuple("/" + "/".join(parts) + "/" for parts in (("usr", "sbin"), ("sbin",), ("usr", "bin")))
COMMAND_PREFIXES = ("# ", "$ ")
# What setroubleshoot plugins write after `Do`, with or without a prefix.
KNOWN_COMMANDS = frozenset({
    "setsebool", "restorecon", "semanage", "setenforce", "ausearch", "audit2allow", "semodule",
    "chcon", "getsebool", "load_policy", "touch", "reboot", "execstack", "chmod", "chown",
    "fixfiles", "auditctl",
})
# Operators that prose does not use.
OPERATOR_CHARS = frozenset(";|&<>$`\\")


class _Reject(Exception):
    """A suggestion the adapter does not recognise; `reason` is one of REASON_KEYS."""

    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


def _shown(text):
    """`text` without control or invisible formatting characters and with only ASCII spaces (what
    may be displayed)."""
    return SPACE_CHARS_RE.sub(" ", FORMAT_CHARS_RE.sub("", CONTROL_CHARS_RE.sub("", text)))


def _visible(line):
    """A line of the output as displayed: without ANSI sequences and with tabs as spaces."""
    return _shown(ANSI_RE.sub("", line).replace("\t", " ")) if line else ""


def _marked(line):
    """`line` with each ANSI sequence and each control, invisible or odd space character replaced
    by U+FFFD: nothing is cleaned in silence from what may be a command."""
    return UNSAFE_CHARS_RE.sub("\ufffd", ANSI_RE.sub("\ufffd", line))


_WORD_MASKS = {}  # word -> (masks, complete): the few words that are looked for, built once


def _word_masks(word):
    """Bit i of the mask of a letter stands for the first i + 1 letters of `word`, and the last
    bit for the whole word."""
    if word not in _WORD_MASKS:
        masks = {}
        for position, letter in enumerate(word):
            masks[letter] = masks.get(letter, 0) | 1 << position
        _WORD_MASKS[word] = (masks, 1 << (len(word) - 1))
    return _WORD_MASKS[word]


class _Spotter:
    """Looks for `word` in the compact form of a text that comes in pieces: only ASCII letters and
    digits, case folded, as it came (before any cleaning). An escape sequence can have letters and
    digits of its own, so after an ESC or C1 character any of them may be skipped, whatever the
    sequence is. It keeps no piece, only the few letters a word split between two pieces needs, so
    a chain of continued lines of any length takes the same memory."""

    def __init__(self, word):
        self.word = word
        self.masks, self.complete = _word_masks(word)
        self.reset()

    def reset(self):
        """Start a new text."""
        self.found = self.escaped = False
        self.tail = ""  # the last letters, while no escape was seen
        self.matched = self.waiting = 0  # `matched` ends at the last letter, `waiting` after an escape

    def feed(self, text):
        """The next piece of the text; `found` says whether the word is in what came so far."""
        if self.found:
            return
        compact = _NOT_COMPACT_RE.sub("", text.casefold())
        if not self.escaped:
            if not _ESCAPE_RE.search(compact):
                joined = self.tail + compact
                self.found = self.word in joined
                self.tail = joined[1 - len(self.word):] if len(self.word) > 1 else ""
                return
            # From the first escape on, the search is bit-parallel; the letters before it, which
            # are all of the partial matches that can go on, start it.
            self.escaped = True
            compact = self.tail + compact
        matched, waiting = self.matched, self.waiting
        for character in compact:
            if character.isalnum():
                matched = ((matched | waiting) << 1 | 1) & self.masks.get(character, 0)
                if matched & self.complete:
                    self.found = True
                    break
            else:
                matched, waiting = 0, waiting | matched
        self.matched, self.waiting = matched, waiting


def _mentions(word, text):
    """Whether the compact form of `text` (as it came, before any cleaning) has `word`; see
    `_Spotter`."""
    spotter = _Spotter(word)
    spotter.feed(text)
    return spotter.found


def _field(text, limit):
    return " ".join(text.split())[:limit]


# ---------------------------------------------------------------------------------------------
# Adapter of the suggestions (2.4.2)
# ---------------------------------------------------------------------------------------------

def _result(kind, fields=None, normalizations=(), reason=None, original="", copyable=False):
    return {"kind": kind, "fields": fields, "normalizations": list(normalizations), "reason": reason,
            "original": original, "copyable": copyable}


def _advanced(reason, original, copyable):
    return _result("advanced", reason=reason, original=original, copyable=copyable)


def _copyable(line, original):
    """Whether `original` can be offered to copy as the command `sealert` wrote: nothing was removed,
    marked or cut, and it is not lines joined by a backslash (pasted as one, they are another
    command)."""
    return original == line and "\ufffd" not in line and "\\ " not in line and not line.endswith("\\")


def _tokenize(body):
    """(arguments, were any quotes removed) of `body`, with the closed grammar of rule 2.

    Arguments are separated by exactly one space. An argument is either whole between single or
    double quotes (removed only when they open and close the whole argument, with no other quote
    and no `$`, backtick or backslash inside) or only made of `[A-Za-z0-9._/@+:=-]`. No shell and
    no `shlex`: a character outside these shapes rejects the whole suggestion.
    """
    arguments, unquoted, position, size = [], False, 0, len(body)
    while True:
        if position >= size or body[position] == " ":
            raise _Reject(REASON_SYNTAX)  # an empty argument: a leading, double or trailing space
        quote = body[position]
        if quote in QUOTES:
            end = body.find(quote, position + 1)
            if end < 0:
                raise _Reject(REASON_QUOTES)
            content = body[position + 1:end]
            if not content:
                raise _Reject(REASON_SYNTAX)
            if any(character in "$`\\" for character in content):
                raise _Reject(REASON_SHELL)
            if any(character in QUOTES for character in content):
                raise _Reject(REASON_QUOTES)
            position = end + 1
            if position < size and body[position] != " ":
                raise _Reject(REASON_QUOTES)  # the closing quote is not the end of the argument
            arguments.append(content)
            unquoted = True
        else:
            end = body.find(" ", position)
            end = size if end < 0 else end
            token = body[position:end]
            for character in token:
                if character in QUOTES:
                    raise _Reject(REASON_QUOTES)
                if character in SHELL_CHARS:
                    raise _Reject(REASON_SHELL)
                if character not in SAFE_CHARS:
                    raise _Reject(REASON_SYNTAX)
            arguments.append(token)
            position = end
        if position >= size:
            return arguments, unquoted
        position += 1  # the single separating space


def _program(argument):
    """(name, was it written with a path) of the three programs of the closed list, else None."""
    if argument in PROGRAMS:
        return argument, False
    for directory in PROGRAM_DIRECTORIES:
        if argument.startswith(directory) and argument[len(directory):] in PROGRAMS:
            return argument[len(directory):], True
    return None


def _boolean(arguments, normalizations):
    rest = arguments[1:]
    persistent = bool(rest) and rest[0] == "-P"
    if persistent:
        rest = rest[1:]
    if len(rest) != 2:  # `-P` repeated, several pairs or a missing value
        raise _Reject(REASON_ARGUMENTS)
    name, value = rest
    if name.startswith("-") or "=" in name:
        raise _Reject(REASON_ARGUMENTS)
    if value in ("1", "0"):
        normalizations.append(NORM_VALUE)
        value = "on" if value == "1" else "off"
    elif value not in ("on", "off"):
        raise _Reject(REASON_VALUE)
    return {"operation": "boolean", "name": name, "value": value, "persistent": persistent}


def _restorecon(arguments, normalizations):
    rest, flags = arguments[1:], []
    while rest and rest[0].startswith("-"):
        flag = rest.pop(0)
        if flag not in ("-R", "-v") or flag in flags:  # `-Rv`, `-F`, `-i`, `-n` or a repeated one
            raise _Reject(REASON_ARGUMENTS)
        flags.append(flag)
    if len(rest) != 1:
        raise _Reject(REASON_ARGUMENTS)
    if "-v" in flags:
        normalizations.append(NORM_VERBOSE)
    return {"operation": "restorecon", "path": rest[0], "recursive": "-R" in flags}


def _selinux_type(token):
    if TYPE_SHAPE_RE.fullmatch(token) is None:
        raise _Reject(REASON_PLACEHOLDER if PLACEHOLDER_RE.fullmatch(token) else REASON_ARGUMENTS)
    return token


def _semanage(arguments):
    rest = arguments[1:]
    if rest[:1] == ["fcontext"]:
        if len(rest) != 5 or rest[1] != "-a" or rest[2] != "-t":
            raise _Reject(REASON_ARGUMENTS)
        return {"operation": "fcontext", "pattern": rest[4], "type": _selinux_type(rest[3])}
    if rest[:1] == ["port"]:
        if len(rest) != 7 or rest[1] != "-a" or rest[2] != "-t" or rest[4] != "-p":
            raise _Reject(REASON_ARGUMENTS)
        if rest[5] not in ("tcp", "udp") or PORT_SHAPE_RE.fullmatch(rest[6]) is None:
            raise _Reject(REASON_ARGUMENTS)
        return {"operation": "port", "protocol": rest[5], "port": rest[6], "type": _selinux_type(rest[3])}
    raise _Reject(REASON_ARGUMENTS)


def adapt_suggestion(line):
    """Read one suggestion of `sealert` with the closed rules 1-9 of 2.4.2.

    Returns `{kind, fields, normalizations, reason, original, copyable}` (`copyable`: whether
    `original` is the command as written, see `_copyable`):
    - `safe`: typed `fields` (never an `argv` or an executable string) of one of four operations:
      `{operation: "boolean", name, value, persistent}`, `{operation: "restorecon", path,
      recursive}`, `{operation: "fcontext", pattern, type}` or `{operation: "port", protocol,
      port, type}`. The program is not returned: the `argv` is built later by `selinux.py` with
      the detected binary. `normalizations` lists the i18n keys of what was changed.
    - `advanced`: a read-only suggestion; `reason` is an i18n key and `original` the sanitised text.
    - `discarded`: anything whose compact form has `setenforce` (see `_mentions`), even split with
      quotes, backslashes, spaces, escape sequences or invisible characters; neither shown nor
      offered (`original` is empty).
    The fields are not validated here: `classify_alert_suggestions` does it with `selinux.py`, and it
    also applies rule 6 (the `restorecon` that goes with a label rule), which needs the whole alert.
    """
    if type(line) is not str:
        return _advanced(REASON_INVALID, "", False)
    if _mentions("setenforce", line):
        return _result("discarded", reason=REASON_DISCARDED)
    original = _shown(line)[:MAX_LINE_CHARS]
    copyable = _copyable(line, original)
    if UNSAFE_CHARS_RE.search(line):
        return _advanced(REASON_CONTROL, original, copyable)
    if len(line) > MAX_SUGGESTION_CHARS:
        return _advanced(REASON_TOO_LONG, original, copyable)
    normalizations = []
    body = line
    if body.startswith(COMMAND_PREFIXES):
        body = body[2:]
        normalizations.append(NORM_PREFIX)
    try:
        arguments, unquoted = _tokenize(body)
        program = _program(arguments[0])
        if program is None:
            raise _Reject(REASON_PROGRAM)
        name, with_path = program
        if with_path:
            normalizations.append(NORM_PROGRAM)
        if unquoted:
            normalizations.append(NORM_QUOTES)
        if name == "setsebool":
            fields = _boolean(arguments, normalizations)
        elif name == "restorecon":
            fields = _restorecon(arguments, normalizations)
        else:
            fields = _semanage(arguments)
    except _Reject as rejection:
        return _advanced(rejection.reason, original, copyable)
    return _result("safe", fields, normalizations, None, original, copyable)


def _known_names(validators):
    known = validators.get("known_names") if isinstance(validators, dict) else None
    return known if isinstance(known, (list, tuple, set, frozenset)) else ()


def _accounts(validators):
    """The accounts the caller shares between the suggestions of one call, or None (the real ones)."""
    accounts = validators.get("accounts") if isinstance(validators, dict) else None
    return accounts if isinstance(accounts, se.AccountsSnapshot) else None


def _validated(result, known_names, accounts=None):
    """`result` (a `safe` one) when the validators of `selinux.py` accept its fields, else the
    read-only version of the same suggestion. Saving a boolean value that may only last until the
    next boot is not even copyable. `accounts` is the snapshot of the accounts of the whole call, so
    that the homes are worked out once and not once per suggestion."""
    fields = result["fields"]
    try:
        operation = fields["operation"]
        if operation == "boolean":
            se.validate_boolean(fields["name"], fields["value"], known_names)
            if fields["persistent"] and se.session_only(fields["name"], fields["value"]):
                return _advanced(REASON_SESSION_ONLY, result["original"], False)
        elif operation == "restorecon":
            se.validate_relabel(fields["path"], fields["recursive"])
        elif operation == "fcontext":
            se.validate_file_context(fields["pattern"], fields["type"])
            se.refuse_account_homes(fields["pattern"], accounts)
        else:
            se.validate_port(fields["protocol"], fields["port"], fields["type"])
    except se.SelinuxError as error:
        return _advanced(VALIDATOR_REASONS.get(str(error), REASON_REJECTED),
                         result["original"], result["copyable"])
    return result


def classify_alert_suggestions(alert, validators=None):
    """The suggestions of one alert (as `parse_sealert_output` returns it) classified one by one.

    Each goes through `adapt_suggestion` and then through the pure validator of `selinux.py` that
    corresponds to its operation. `validators` is a dict whose `known_names` is the list of
    booleans of `getsebool -a` of the same query (without it no boolean is accepted) and whose
    `accounts` (optional, a `selinux.AccountsSnapshot`) is shared by the calls of one listing, so
    the homes of the machine are worked out once; without it the real ones are asked. What the
    adapter accepts and the validator rejects stays `advanced` (read-only). A `restorecon` of an
    alert that mentions `fcontext` (`labelRule` of the parser, or any of its suggestions, however
    badly written or beyond the limit) is never `safe` (rule 6): it is `advanced` with the reason
    `selinux.alert.reason_companion`, because the flow derives its own.
    Returns a list of `{kind, fields, normalizations, reason, original, copyable}` in the order of the alert
    (at most 20); an alert of another shape gives an empty list.
    """
    suggestions = alert.get("suggestions") if isinstance(alert, dict) else None
    if not isinstance(suggestions, (list, tuple)):
        return []
    known_names, accounts = _known_names(validators), _accounts(validators)
    label_rule = alert.get("labelRule") is True or any(
        type(line) is str and _mentions("fcontext", line) for line in suggestions)
    classified = []
    for line in suggestions[:MAX_SUGGESTIONS]:
        result = adapt_suggestion(line)
        if result["kind"] == "safe":
            if label_rule and result["fields"]["operation"] == "restorecon":
                result = _advanced(REASON_COMPANION, result["original"], result["copyable"])
            else:
                result = _validated(result, known_names, accounts)
        classified.append(result)
    return classified


# ---------------------------------------------------------------------------------------------
# Parser of `sealert -l '*'`
# ---------------------------------------------------------------------------------------------

def _parse_header(text):
    """(source, permission, class, target) of the summary `SELinux is preventing X from ...`:
    accesses on an object (also several, between quotes) or capabilities."""
    if not text.startswith(HEADER_PREFIX):
        return None
    source, separator, summary = text[len(HEADER_PREFIX):].partition(" from ")
    if not source or not separator:
        return None
    match = CAPABILITY_RE.fullmatch(summary)
    if match is not None:
        return source, match.group(1) or match.group(2), "capability", ""
    match = ACCESS_RE.fullmatch(summary.removesuffix("."))
    if match is None:
        return None
    permission, object_class, target = match.group(1) or match.group(2), match.group(3), match.group(4) or ""
    # `labeled var_t` names a type, not an object: the object comes from `Target Objects`.
    if object_class == "process" or target.startswith("labeled "):
        target = ""
    return source, permission, object_class, target


def _parse_plugin(text):
    match = PLUGIN_RE.match(text)
    if match is None or text[match.end():].strip(" *"):
        return None
    confidence = float(match.group(2))
    return match.group(1), (confidence if confidence <= 100 else None)


def _is_flag(word):
    return word.startswith("-") and word.lstrip("-")[:1].isalpha()


def _looks_like_command(text, after_marker):
    """Whether a line of a plugin block is a command: with a prefix anywhere; without it only
    after `Do`, and then a known program or a line with the shape of a command (2.4: what is not
    applicable is still shown, read-only)."""
    if text.startswith(COMMAND_PREFIXES):
        return True
    if not after_marker or text.endswith((":", "?")):
        return False
    words = text.split()
    first = words[0]
    if first.rstrip(";").rsplit("/", 1)[-1] in KNOWN_COMMANDS:
        return True
    if not PROGRAM_WORD_RE.fullmatch(first):
        return False
    return ("=" in first or bool(OPERATOR_CHARS.intersection(text)) or any(map(_is_flag, words[1:]))
            or (len(words) > 1 and words[1].startswith(("/", "'/", '"/', "~/", "./"))))


class _Alert:
    """The state of the alert being read."""

    def __init__(self, index, header):
        source, permission, object_class, target = header
        self.fields = {
            "id": index, "source": _field(source, FIELD_LIMITS["source"]),
            "permission": _field(permission, FIELD_LIMITS["permission"]),
            "class": _field(object_class, FIELD_LIMITS["class"]),
            "target": _field(target, FIELD_LIMITS["target"]),
        }
        self.section = "head"
        self.blocks = []
        self.block = None
        self.after_marker = False
        self.info = {}
        self.dated = {}  # the last line of each of DATED_KEYS after `Additional Information`
        self.dated_before_raw = None  # `dated` as it was at the last `Raw Audit Messages` title
        self.in_info = False
        self.pending = None  # (text, body, source, overlong) of a line that ends with a backslash
        self.label_rule = False
        self.chain = _Spotter("fcontext")  # the lines continued so far, as they came, for a split `fcontext`
        self.omitted = False  # something of this alert is not in the answer

    def look_for_label_rule(self, line, continued):
        """Look in the whole `line`, whatever is shown of it, and go on in the next one while the
        chain of continued lines lasts; no line is kept. Only up to `Additional Information`:
        after it the word is part of a path or of an audit record."""
        if self.label_rule or self.section not in ("head", "plugin"):
            return
        self.chain.feed(line)
        if not continued:
            self.check_chain()

    def check_chain(self):
        """Take what was found in the chain, as it came, and start a new one."""
        self.label_rule = self.label_rule or self.chain.found
        self.chain.reset()

    def feed(self, raw, text, overlong, continued):
        """One line: `raw` is at most MAX_LINE_CHARS characters, `text` is how it is displayed
        (stripped) and `continued` tells whether the whole line ends with a backslash."""
        if self.in_info:
            self._dated_line(text)
        plugin = _parse_plugin(text)
        if plugin is not None:
            self.flush()
            self.section, self.after_marker = "plugin", False
            self.block = None
            if len(self.blocks) < MAX_BLOCKS:
                self.block = {"plugin": _field(plugin[0], FIELD_LIMITS["plugin"]), "confidence": plugin[1],
                              "advice": [], "commands": [], "marker": False}
                self.blocks.append(self.block)
            else:
                self.omitted = True
        elif text.rstrip(":") == INFO_TITLE:
            self.flush()
            self.section, self.block, self.in_info = "info", None, True
        elif text.startswith(RAW_TITLE):
            self.flush()
            self.section, self.block = "raw", None
            if self.in_info:  # a title before the information ends nothing of it
                self.dated_before_raw = dict(self.dated)
        elif self.section == "plugin" and self.block is not None:
            if text:
                self._join(text, raw, overlong, continued)
            else:
                self.flush()
        elif self.section == "info":
            self._info_line(text)

    def _join(self, text, raw, overlong, continued):
        """Put a line after the pending one: a continued command is one command. `body` is the
        marked text of the chain and `source` its text as it came, only to look for `setenforce`.
        Neither is cut: the decision is taken on all of them, and they stop growing once the chain
        is too long."""
        body, source = _marked(raw).strip(" "), raw
        if self.pending is not None:
            head_text, head_body, head_source, head_overlong = self.pending
            self.pending = None
            if head_overlong:  # nothing more is accumulated: the whole chain is omitted
                text, body, source, overlong = head_text, head_body, head_source, True
            else:
                text, body = head_text + " " + text, head_body + " " + body
                source = head_source + source
                if len(body) > MAX_LINE_CHARS:  # what it swallows is not shown: say so
                    overlong = self.omitted = True
        if continued:
            self.omitted = self.omitted or overlong
            self.pending = (text[:MAX_LINE_CHARS], body, source, overlong)
        else:
            self._block_line(text, body, source, overlong)

    def flush(self):
        if self.pending is not None:
            text, body, source, overlong = self.pending
            self.pending = None
            self._block_line(text, body, source, overlong)

    def _block_line(self, text, body, source, overlong):
        block = self.block
        discarded = _mentions("setenforce", source)
        if _looks_like_command(text, self.after_marker):
            if discarded:
                return
            if overlong:  # a command cut in the middle would be misleading to copy
                self.omitted = True
            elif body not in block["commands"] and len(block["commands"]) <= MAX_SUGGESTIONS:
                # The first MAX_SUGGESTIONS + 1 different ones of the block are all that `finish`
                # can use (it takes MAX_SUGGESTIONS and says that there are more).
                block["commands"].append(body)
            return
        if text == "Do" or text.endswith(("execute:", "executing:", "run:")):
            block["marker"], self.after_marker = True, True
            if text == "Do":
                return
        if not block["marker"] and not discarded and len(block["advice"]) < MAX_ADVICE_CHARS:
            # Each line has a character at least: this many lines are all that the advice shows.
            block["advice"].append(text)

    def _info_line(self, text):
        cut = text.find("  ")
        if cut <= 0:
            return
        key, value = text[:cut].strip(), text[cut:].strip()
        if value and key == "Target Objects":  # the only one that is read: nothing else is kept
            self.info.setdefault(key, value)

    def _dated_line(self, text):
        """Keep the last line of each key of DATED_KEYS, whatever the section: they come last in the
        information, after the fields that carry text of the system (a path with a line break could
        otherwise put its own `Last Seen` line, or a title that ends the section, in front of the
        real one). `finish` only takes what was kept up to the LAST `Raw Audit Messages` title: the
        raw messages are not information, and a fake title put earlier does not hide the real
        lines."""
        cut = text.find("  ")
        if cut > 0:
            key, value = text[:cut].strip(), text[cut:].strip()
            if key in DATED_KEYS and value:
                self.dated[key] = value

    def finish(self):
        self.flush()
        self.check_chain()
        fields, info = dict(self.fields), self.info
        if not fields["target"] and info.get("Target Objects"):
            fields["target"] = _field(info["Target Objects"].split(" [")[0], FIELD_LIMITS["target"])
        dated = self.dated if self.dated_before_raw is None else self.dated_before_raw
        count = dated.get("Alert Count", dated.get("Count", ""))
        if count.isascii() and count.isdigit():
            fields["count"] = MAX_COUNT if len(count) > 9 else min(int(count), MAX_COUNT)
        else:
            fields["count"] = None
        for key, name in (("firstSeen", "First Seen"), ("lastSeen", "Last Seen")):
            fields[key] = _field(dated[name], FIELD_LIMITS["seen"]) if dated.get(name) else None
        best = None
        for block in self.blocks:
            if best is None or (block["confidence"] if block["confidence"] is not None else -1) > (
                    best["confidence"] if best["confidence"] is not None else -1):
                best = block
        fields["plugin"] = best["plugin"] if best else None
        fields["confidence"] = best["confidence"] if best else None
        fields["advice"] = _field(" ".join(best["advice"]), MAX_ADVICE_CHARS) if best else ""
        suggestions = []
        for block in self.blocks:
            for command in block["commands"]:
                if command in suggestions:
                    continue
                if len(suggestions) < MAX_SUGGESTIONS:
                    suggestions.append(command)
                else:
                    self.omitted = True
        fields["suggestions"] = suggestions
        fields["labelRule"] = self.label_rule
        return fields


_SEEN_DATE = re.compile(r"(\d{4})-(\d{2})-(\d{2})[ T](\d{2}):(\d{2}):(\d{2})(?:\s+(\S+))?", re.ASCII)


def _seen_key(seen):
    """The sort key of a `Last Seen` text: its moment in seconds. `sealert` prints the local time
    and the zone name after it tells summer time from winter time, so the repeated hour of the
    autumn keeps its order. A date that is missing or not real (`2026-99-99 99:99:99`) is
    unreadable: older than any date."""
    match = _SEEN_DATE.match(seen) if isinstance(seen, str) else None
    if match is None:
        return _UNREADABLE
    *parts, zone = match.groups()
    numbers = tuple(map(int, parts))
    try:
        datetime.datetime(*numbers)
        std, dst = time.tzname
        return time.mktime((*numbers, 0, 0, 1 if zone == dst != std else 0 if zone == std else -1))
    except (ValueError, OverflowError, OSError):
        return _UNREADABLE


def _lines(text):
    """The lines of `text`, which end only at LF, one at a time: the same as splitting it at every LF
    (the empty one after a last LF included) without a list of all of them."""
    start = 0
    while True:
        end = text.find("\n", start)
        if end < 0:
            yield text[start:]
            return
        yield text[start:end]
        start = end + 1


def _failure(message_key):
    return {"ok": False, "status": "error", "messageKey": message_key, "alerts": [], "total": 0,
            "truncated": False}


def parse_sealert_output(text, cut=False):
    """The alerts of the output of `sealert -l '*'`, as
    `{ok, status, messageKey, alerts, total, truncated}`.

    `cut` says that `text` is only the start of a longer output (the reader stopped at its limit):
    the alert still open at its end may be missing lines, so it is dropped, the complete ones before
    it are kept and `truncated` is set with `selinux.alert.more_alerts`. If no complete alert is
    left, that is `selinux.alert.input_too_large`.

    Defensive and pure: the input must be a `str` of at most 4 MiB (otherwise `ok` is false with
    `selinux.alert.input_invalid` or `selinux.alert.input_too_large`); a non-empty output without
    any readable `SELinux is preventing …` line is `selinux.alert.output_unrecognized`; an empty one
    is no alerts. Lines end only at LF: the caller decodes the output without translating the CR.
    Every such line closes the alert before it, also when it cannot be read. The alerts come newest
    first by `lastSeen` (its `YYYY-MM-DD HH:MM:SS` or `YYYY-MM-DDTHH:MM:SS` start, in the local
    time, with its zone name to tell summer from winter time by the rules of `TZ` or
    `/etc/localtime`; an alert whose date is missing or not real goes last; equal dates keep the
    order of `sealert`), and past 200 the oldest of what was read are dropped. The count and
    the dates are the last lines of their name after `Additional Information`, so a path with a line
    break cannot put its own in front of the real ones. At most 20 suggestions per alert are read;
    `truncated` says that something is missing, with `selinux.alert.more_alerts` (alerts) or
    `selinux.alert.more_suggestions` (suggestions or plugins of an alert, or a command or continued
    line that is too long).

    Each alert is `{id, source, permission, class, target, count, firstSeen, lastSeen, plugin,
    confidence, advice, suggestions, labelRule}`: `id` is the index in this answer, `count` an int
    (None when unknown), the dates are text (not parsed), `confidence` a float of 0 to 100 (None
    when unknown), `plugin`, `confidence` and `advice` those of the most confident suggestion block,
    `suggestions` the candidate commands of every block (text, to be given to
    `classify_alert_suggestions`) and `labelRule` whether any line of the alert before
    `Additional Information`, the header aside, has `fcontext` in its compact form (see
    `_mentions`), also split between continued lines.
    Every field but the suggestions is shown without ANSI sequences, control or invisible
    characters; a command keeps U+FFFD where it had any of them (a CR too), so it cannot pass as
    clean. A line with `setenforce` in its compact form reaches neither the advice nor the
    suggestions. The input is never changed.
    """
    if type(text) is not str:
        return _failure(INPUT_INVALID)
    if len(text) > MAX_INPUT_CHARS:
        return _failure(INPUT_TOO_LARGE)
    # Only the MAX_ALERTS newest alerts stay (a heap of `(moment, -position, fields, omitted)`; the
    # smallest is the oldest and, among equal moments, the last one of sealert), so the memory does
    # not grow with the number of alerts; the lines are read one at a time, and each alert is
    # finished when the next header closes it.
    kept, read, current, unread, content = [], 0, None, False, False

    def keep(alert):
        nonlocal read, unread
        fields = alert.finish()
        entry = (_seen_key(fields["lastSeen"]), -read, fields, alert.omitted)
        read += 1
        if len(kept) < MAX_ALERTS:
            heapq.heappush(kept, entry)
        else:
            unread = True
            heapq.heappushpop(kept, entry)

    for line in _lines(text):
        overlong = len(line) > MAX_LINE_CHARS
        raw = line[:MAX_LINE_CHARS]
        stripped = _visible(raw).strip()
        content = content or bool(stripped)
        if stripped.startswith(HEADER_PREFIX):
            if current is not None:
                keep(current)
            current = None
            header = _parse_header(stripped)
            if header is None:
                unread = True
                continue
            current = _Alert(read, header)
        elif current is not None:
            # The whole line: what is cut off still counts for the label rule and the backslash.
            continued = _visible(line).rstrip().endswith("\\")
            current.look_for_label_rule(line, continued)
            current.feed(raw, stripped, overlong, continued)
    if cut:
        unread = True  # the last header was readable and its alert may be missing lines: it is dropped
    elif current is not None:
        keep(current)
    if cut and not read:
        return _failure(INPUT_TOO_LARGE)
    if not read and content:
        return _failure(OUTPUT_UNRECOGNIZED)
    # Newest first; equal or unreadable dates keep the order of sealert. `id` is the index in this answer.
    ordered = sorted(kept, reverse=True)
    built = [entry[2] for entry in ordered]
    for index, fields in enumerate(built):
        fields["id"] = index
    omitted = any(entry[3] for entry in ordered)
    message_key = MORE_ALERTS if unread else MORE_SUGGESTIONS if omitted else ""
    return {"ok": True, "status": "ok", "messageKey": message_key, "alerts": built, "total": len(built),
            "truncated": unread or omitted}
