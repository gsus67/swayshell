"""Checks of the system before a file-context, port or relabel change (read-only, unprivileged).

This is the second layer of the grammar of docs/DISENO-SELINUX-FIREWALL.md 2.4.1. The pure
validators of `selinux` decide what may be asked; these functions observe what the system looks
like now (symbolic links, local rules, nested mounts, mode) and only ever refuse more: they never
widen what the validators admit, and they never change anything.

They run after the validators accept, before the interface shows the command and again right
before it is launched, because the system may have changed in between. Every reader is injectable
(`run`, `lstat`, `read_mounts`, `read_text`), so the tests need no real system. Nothing runs at
import time.

What an ordinary user can and cannot read decides the shape of this module. `semanage ... -l -C`
needs the policy store (`/var/lib/selinux`), which only root can open, so it is never used here:

- The local file-context rules and equivalences are plain text files that anyone can read:
  `file_contexts.local`, `file_contexts.subs` and `file_contexts.subs_dist` of the active policy
  (its name comes from SELINUXTYPE of the SELinux configuration, checked against a closed list).
- The port rules cannot be read without privileges. The local ones and the ones of the whole
  policy are loaded by explicit, privileged actions of the bridge (`selinux.list_local_ports`,
  `selinux.list_policy_ports`) and handed to the port checks as `local_ports` and `policy_ports`;
  without the lists a check needs, it refuses the change.

The checks of a path (symbolic links, mounts below it) and `restorecon` are never atomic: the
system can change between the last look and the moment the privileged command walks the tree.
The window is narrowed, not closed: the mode is read first and the walk of the path and the read of
the mounts come last, right before the command is launched (and again before the relabel step of a
rule that was just applied or removed); a test fixes that order. What remains is the time the Polkit
prompt and the start of the privileged command take to launch `restorecon`, in which someone who
can write in a parent folder could replace a component of the path with a link or mount something
below the folder.
`restorecon` has no option that refuses links in the path it is given, and it applies the label
the policy gives to the real file it reaches, never one chosen by the user, so the worst case is
that files outside the folder asked for get their default labels back. `restorecon -x` (do not
cross file systems) is deliberately not used: on btrfs, the default file system of Fedora, every
nested subvolume has its own `st_dev` and is not in `/proc/self/mounts`, so `-x` would skip those
subvolumes without a word and report success while the confirmation promises the whole tree.

Each failure is a `SelinuxError` with one of PREFLIGHT_KEYS. A file that cannot be read or does not
parse, a command that fails, times out or whose output is cut is `selinux.preflight.read_failed`:
when the system cannot be observed, the change does not go ahead.
"""
import collections
import os
import stat

from . import selinux as se

PREFLIGHT_KEYS = frozenset({
    "selinux.preflight.symlink", "selinux.preflight.path_missing", "selinux.preflight.conflict",
    "selinux.preflight.nested_mount", "selinux.preflight.rule_missing", "selinux.preflight.disabled",
    "selinux.preflight.read_failed", "selinux.preflight.ports_not_loaded",
})
MOUNTS_PATH = "/proc/self/mounts"
MOUNTS_LIMIT = 4 * 1024 * 1024
# The configuration and the store of the active policy; both are only ever opened to read.
CONFIG_PATH = "/etc/selinux/config"
STORE_ROOT = "/etc/selinux"
FILES_DIRECTORY = "contexts/files"
LOCAL_RULES_FILE = "file_contexts.local"
EQUIVALENCE_FILES = ("file_contexts.subs", "file_contexts.subs_dist")
POLICY_TYPES = ("targeted", "minimum", "mls")
DEFAULT_POLICY_TYPE = "targeted"
POLICY_KEY = "SELINUXTYPE"
FILE_LIMIT = 4 * 1024 * 1024
ALL_FILES = "all files"
# The file-type column of file_contexts.local (the text a rule for every file type does not have).
FILE_TYPES = {"--": "regular file", "-d": "directory", "-c": "character device", "-b": "block device",
              "-s": "socket", "-l": "symbolic link", "-p": "named pipe"}
# Rules of these protocols are listed by `semanage port -l -C` but are not tcp or udp: they are
# ignored (no port action here can conflict with them) instead of blocking the tcp and udp ones.
OTHER_PORT_PROTOCOLS = ("sctp", "dccp")
# The types the policy gives to whole blocks of ports that no service has: sharing a port with one
# of their ranges is the normal case of a new rule, not a conflict (the very same range is one).
GENERIC_PORT_TYPES = frozenset({"reserved_port_t", "hi_reserved_port_t", "unreserved_port_t", "ephemeral_port_t"})
LIST_HEADER = "SELinux"


def _fail(key):
    return se.SelinuxError(key)


def _stdout(result):
    """The output of a finished read; a failure, a timeout or a cut output is `read_failed`."""
    if result.timed_out or result.truncated or result.os_error or result.returncode != 0:
        raise _fail("selinux.preflight.read_failed")
    return result.stdout


def check_mode(binaries, run):
    """The mode (`enforcing` or `permissive`) read through getenforce; `disabled` stops the change."""
    path = (binaries or {}).get("getenforce")
    if not (isinstance(path, str) and path in se.GETENFORCE_PATHS):
        raise _fail("selinux.preflight.read_failed")
    mode = se.parse_getenforce(_stdout(run([path])))
    if not mode:
        raise _fail("selinux.preflight.read_failed")
    if mode == "disabled":
        raise _fail("selinux.preflight.disabled")
    return mode


def read_text(path):
    """The text of a file, bounded; an unreadable or oversized file raises OSError."""
    with open(path, "rb") as handle:  # Read only, bounded below.
        data = handle.read(FILE_LIMIT + 1)
    if len(data) > FILE_LIMIT:
        raise OSError("file too large")
    return data.decode("utf-8", "surrogateescape")


def _read_optional(reader, path):
    """The text of `path`, "" when it does not exist; any other failure is `read_failed`."""
    try:
        text = reader(path)
    except FileNotFoundError:
        return ""
    except (OSError, ValueError):
        raise _fail("selinux.preflight.read_failed") from None
    if not isinstance(text, str):
        raise _fail("selinux.preflight.read_failed")
    return text


def policy_type(reader):
    """The active policy (`targeted` when the configuration does not name one), from a closed list.

    The last SELINUXTYPE line wins, as it does when the configuration is read as shell variables:
    a trailing comment and one pair of quotes around the name are dropped. A name that is not in
    POLICY_TYPES is `read_failed`: it never builds a path.
    """
    name = DEFAULT_POLICY_TYPE
    for line in _read_optional(reader, CONFIG_PATH).splitlines():
        key, separator, value = line.strip().partition("=")
        if separator and key.strip() == POLICY_KEY:
            value = value.partition("#")[0].strip()
            if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
                value = value[1:-1]
            name = value
    if name not in POLICY_TYPES:
        raise _fail("selinux.preflight.read_failed")
    return name


def _data_lines(text):
    """The lines of a rules file that are not blank and not comments."""
    return [tokens for tokens in (line.split() for line in text.splitlines())
            if tokens and not tokens[0].startswith("#")]


def _selinux_type(context):
    """The type of `user:role:type[:level]`; "" for anything else (such as `<<none>>`)."""
    parts = context.split(":")
    return parts[2] if len(parts) >= 3 else ""


def _local_rule_lines(text):
    """The rules of `file_contexts.local`: a list of (pattern, file type flag or "", whole context).

    A line is `pattern [file type flag] context`; with no flag it is for every file type. A line
    with any other shape is `read_failed`: it is not skipped.
    """
    rules = []
    for tokens in _data_lines(text):
        if not tokens[0].startswith("/") or len(tokens) not in (2, 3):
            raise _fail("selinux.preflight.read_failed")
        if (len(tokens) == 3) != (tokens[1] in FILE_TYPES):  # a flag is only ever the middle column
            raise _fail("selinux.preflight.read_failed")
        rules.append((tokens[0], tokens[1] if len(tokens) == 3 else "", tokens[-1]))
    return rules


def parse_local_file_contexts(text):
    """The rules of `file_contexts.local`: a list of (pattern, file type, SELinux type or "")."""
    return [(pattern, FILE_TYPES[flag] if flag else ALL_FILES, _selinux_type(context))
            for pattern, flag, context in _local_rule_lines(text)]


def read_local_rule_list(reader=None):
    """The local file rules for the read-only list: `{pattern, fileType, context}` each, in file order.

    Read as the user from the file of the active policy, with the same reader and parser as the
    preflight (`_local_rule_lines`); a missing file is an empty list. `fileType` is `all` or the
    flag. Bounded: more rules than MAX_FILE_RULES, or a pattern or context over its limit, is
    `selinux.output_too_large`; a pattern or context with a control character or a context
    outside the SELinux grammar is `read_failed` (nothing is shown cut or guessed).
    """
    reader = reader or read_text
    directory = "/".join((STORE_ROOT, policy_type(reader), FILES_DIRECTORY))
    lines = _local_rule_lines(_read_optional(reader, directory + "/" + LOCAL_RULES_FILE))
    if len(lines) > se.MAX_FILE_RULES:
        raise se.SelinuxError("selinux.output_too_large")
    rules = []
    for pattern, flag, context in lines:
        if len(pattern) > se.FILE_RULE_PATTERN_MAX or len(context) > se.CONTEXT_MAX_LENGTH:
            raise se.SelinuxError("selinux.output_too_large")
        if not (pattern.isprintable() and (context == se.NO_CONTEXT
                                           or (se.CONTEXT_RE.fullmatch(context) and context.count(":") >= 2))):
            raise _fail("selinux.preflight.read_failed")
        rules.append({"pattern": pattern, "fileType": flag or "all", "context": context})
    return rules


def parse_equivalences(text):
    """The `source target` pairs of `file_contexts.subs` or `.subs_dist`; other lines are `read_failed`."""
    pairs = []
    for tokens in _data_lines(text):
        if len(tokens) != 2 or not (tokens[0].startswith("/") and tokens[1].startswith("/")):
            raise _fail("selinux.preflight.read_failed")
        pairs.append((tokens[0], tokens[1]))
    return pairs


def _equivalences_in(reader, directory):
    equivalences = []
    for name in EQUIVALENCE_FILES:
        equivalences.extend(parse_equivalences(_read_optional(reader, directory + "/" + name)))
    return equivalences


def read_equivalences(reader=None):
    """The `(source, target)` equivalences of the active policy, without reading its local rules."""
    reader = reader or read_text
    return _equivalences_in(reader, "/".join((STORE_ROOT, policy_type(reader), FILES_DIRECTORY)))


def read_file_context_rules(reader=None):
    """(rules, equivalences) of this machine, read as the user from the files of the active policy."""
    reader = reader or read_text
    directory = "/".join((STORE_ROOT, policy_type(reader), FILES_DIRECTORY))
    rules = parse_local_file_contexts(_read_optional(reader, directory + "/" + LOCAL_RULES_FILE))
    return rules, _equivalences_in(reader, directory)


def parse_local_ports(text_lines):
    """The rules (type, protocol, port spec) of `semanage port -l -C`, one per port or range.

    Only tcp and udp rules are returned: sctp and dccp ones belong to protocols no action here
    can touch and are ignored. Any other protocol, or a line of another shape, is `read_failed`.
    """
    rules = []
    for line in text_lines:
        tokens = line.split(None, 2)
        if not tokens or tokens[0] == LIST_HEADER:
            continue
        if len(tokens) == 3 and tokens[1] in OTHER_PORT_PROTOCOLS:
            continue
        if len(tokens) != 3 or tokens[1] not in se.PORT_PROTOCOLS:
            raise _fail("selinux.preflight.read_failed")
        specs = [spec.strip() for spec in tokens[2].split(",")]
        if not all(specs):
            raise _fail("selinux.preflight.read_failed")
        try:
            rules.extend(se.port_rule(tokens[0], tokens[1], spec) for spec in specs)
        except se.SelinuxError:
            raise _fail("selinux.preflight.read_failed") from None
    return rules


def _walk(path, lstat, must_exist):
    """True when every component exists and none is a symbolic link; False when it stops existing.

    A missing component is `path_missing` if `must_exist`, else it ends the walk (a rule can name
    a folder that is not there yet). A link anywhere, even in a parent such as `/home`, is
    `symlink`: what would be labelled is not what the path says. Other errors are `read_failed`.
    """
    current = ""
    for part in se.path_components(path):
        current = current + "/" + part
        try:
            info = lstat(current)
        except (FileNotFoundError, NotADirectoryError):
            if must_exist:
                raise _fail("selinux.preflight.path_missing") from None
            return False
        except (OSError, ValueError):
            raise _fail("selinux.preflight.read_failed") from None
        if stat.S_ISLNK(info.st_mode):
            raise _fail("selinux.preflight.symlink")
    return True


def check_no_link(path, lstat=None):
    """Nothing in `path` is a symbolic link (read without following any, nothing runs).

    A link in any part of the path is `selinux.path_symlink`; a part that does not exist ends the
    walk without an error. A part that cannot be read leaves the answer unknown, so it is
    `selinux.read_failed`.
    """
    try:
        _walk(path, lstat or os.lstat, False)
    except se.SelinuxError as error:
        if str(error) == "selinux.preflight.symlink":
            raise se.SelinuxError("selinux.path_symlink") from None
        raise se.SelinuxError("selinux.read_failed") from None


def _unescape(field):
    """A mount point of /proc/self/mounts with its `\\ooo` octal escapes decoded."""
    raw, index, out = field.encode("utf-8", "surrogateescape"), 0, bytearray()
    while index < len(raw):
        octal = raw[index + 1:index + 4]
        escaped = raw[index:index + 1] == b"\\" and len(octal) == 3
        if escaped and all(48 <= code <= 55 for code in octal):
            out.append(int(octal, 8) & 0xFF)
            index += 4
        else:
            out.append(raw[index])
            index += 1
    return out.decode("utf-8", "surrogateescape")


def read_mounts():
    """The text of /proc/self/mounts, bounded; an unreadable or oversized file raises OSError."""
    with open(MOUNTS_PATH, "rb") as handle:  # Read only, bounded below.
        data = handle.read(MOUNTS_LIMIT + 1)
    if len(data) > MOUNTS_LIMIT:
        raise OSError("mounts too large")
    return data.decode("utf-8", "surrogateescape")


def _check_nested_mounts(path, reader):
    """`nested_mount` if something is mounted strictly below `path` (`restorecon -R` would enter it)."""
    try:
        text = reader()
    except (OSError, ValueError):
        raise _fail("selinux.preflight.read_failed") from None
    if not isinstance(text, str):
        raise _fail("selinux.preflight.read_failed")
    target = tuple(part for part in path.split("/") if part)
    for line in text.splitlines():
        fields = line.split(" ")
        if len(fields) < 2:
            raise _fail("selinux.preflight.read_failed")
        mount = tuple(part for part in _unescape(fields[1]).split("/") if part)
        if len(mount) > len(target) and mount[:len(target)] == target:
            raise _fail("selinux.preflight.nested_mount")


def _check_target(path, recursive, lstat, reader):
    """The folder or file to relabel: it exists, has no link in its path and, if recursive, no mount below."""
    _walk(path, lstat or os.lstat, True)
    if recursive:
        _check_nested_mounts(path, reader or read_mounts)


def _parts(path):
    return tuple(part for part in path.split("/") if part)


# In a rule of file_contexts the whole path is one regular expression, and `.` and `+` (which a
# name may have) are operators in it: `.` matches any character, `/` included, so `/srv/a.b` also
# labels `/srv/a/b` and `/srv/.+` everything below `/srv` at any depth. Two paths can label the
# same file when the languages they describe intersect, so they are compared as whole strings (the
# `/` is an ordinary literal) with a product of two linear automata: no regex engine, nothing that
# can backtrack. The alphabet is the one a path has: literals, `.` (any character), `\.` (a
# literal dot: the rules this program writes escape their dots, see `se.fcontext_regex`) and `+`
# as the suffix of the previous atom (one or more); no groups and no classes. "Below" is the
# suffix `(/.*)?` of file_contexts: a final `/` followed by anything. A path with more than
# REGEX_QUANTIFIERS_LIMIT `+` in one component, with a `+` that follows nothing, a `/` or another
# `+`, with a `\` that does not escape a `.`, or too long, is not evaluated and counts as the
# same: what cannot be compared cannot be ruled out. The new pattern is compared as the regular
# expression `semanage` receives (`\.` for each dot), so `/srv/a.b` does not meet `/srv/axb`.
REGEX_OPERATORS = frozenset(".+\\")
REGEX_QUANTIFIERS_LIMIT = 2
AUTOMATON_STATES_LIMIT = 256  # states of each automaton, so at most 256 x 256 pairs are visited
ANY_CHARACTER = None
LITERAL_DOT = "\\."
QUANTIFIER_STARTS = "*?{"  # a component that starts with one of these acts on the `/` before it


def _is_name(part):
    """True for a component made only of the characters a name of 2.4.1 may have (and not too long).

    A `\\.` (an escaped dot, as `se.fcontext_regex` writes it) counts as the dot it stands for.
    """
    return 0 < len(part) <= se.COMPONENT_MAX_LENGTH and se.COMPONENT_CHARACTERS.issuperset(
        part.replace(LITERAL_DOT, "."))


def _atoms(path):
    """[(character or ANY_CHARACTER, repeats)] of a whole path, or None if it cannot be evaluated.

    A bare `.` is ANY_CHARACTER; a `\\.` is the character `.` itself.
    """
    if (len(path) + 2 > AUTOMATON_STATES_LIMIT
            or any(part.count("+") > REGEX_QUANTIFIERS_LIMIT for part in path.split("/"))):
        return None
    atoms, index = [], 0
    while index < len(path):
        character, index = path[index], index + 1
        if character == "\\":
            if path[index:index + 1] != ".":
                return None  # an escape of anything but a dot is not in the alphabet
            atoms.append((".", False))
            index += 1
        elif character == "+":
            if not atoms or atoms[-1][1] or atoms[-1][0] == "/":
                return None  # nothing to repeat, a `/` (a name never starts with `+`) or a `+` after a `+`
            atoms[-1] = (atoms[-1][0], True)
        else:
            atoms.append((ANY_CHARACTER if character == "." else character, False))
    return atoms


def _moves(atoms, below, state):
    """The (atom, next state) a linear automaton can take from `state` (that many atoms read).

    It reads the next atom, or reads again the previous one when that atom ends in `+`. With
    `below` the states `len(atoms)` (the path itself) and `len(atoms) + 1` (after the `/` of the
    suffix `(/.*)?`) follow: the first reads a `/` and the second reads any character, forever.
    """
    total, moves = len(atoms), []
    if below and state == total + 1:
        return [(ANY_CHARACTER, state)]
    if state < total:
        moves.append((atoms[state][0], state + 1))
    if state and atoms[state - 1][1]:
        moves.append((atoms[state - 1][0], state))
    if below and state == total:
        moves.append(("/", total + 1))
    return moves


def _intersect(first, first_below, second, second_below):
    """True when some file name matches both paths read as expressions (or they cannot be told).

    Breadth-first search (a deque, first in first out) over the pairs of states of the two
    automata. A step needs the two atoms to agree on a character: equal literals, or one of them
    `.`. An automaton accepts at the end of its path, and also after the `/` of its suffix. The
    work is bounded by the number of pairs, at most AUTOMATON_STATES_LIMIT squared.
    """
    one, other = _atoms(first), _atoms(second)
    if one is None or other is None:
        return True
    queue, seen = collections.deque([(0, 0)]), {(0, 0)}
    while queue:
        current = queue.popleft()
        if current[0] >= len(one) and current[1] >= len(other):
            return True
        for left, state in _moves(one, first_below, current[0]):
            for right, other_state in _moves(other, second_below, current[1]):
                step = (state, other_state)
                if step not in seen and (left == right or ANY_CHARACTER in (left, right)):
                    seen.add(step)
                    queue.append(step)
    return False


def _paths_meet(first, first_below, second, second_below):
    """True when some file can be labelled by both paths; `*_below` adds the suffix `(/.*)?`.

    Equal paths, or one with the suffix and the other the same path or something below it. Without
    a `.`, a `+` or a `\\` in either they are plain texts and no automaton is needed.
    """
    if not (REGEX_OPERATORS.intersection(first) or REGEX_OPERATORS.intersection(second)):
        return (first == second or (first_below and second.startswith(first + "/"))
                or (second_below and first.startswith(second + "/")))
    return _intersect(first, first_below, second, second_below)


def _path_text(parts):
    """The absolute path of some components; the empty tuple is "" (its suffix is every path)."""
    return "".join("/" + part for part in parts)


def _rule_conflicts(pattern, base, rule):
    """True when the local rule `rule` can label `base`, something inside it, or is the same rule.

    `base` is the validated path of the new pattern, as text. The same pattern, the same path with
    or without the suffix `(/.*)?`, a rule of an ancestor that has the suffix (it already covers
    the path) and a rule below the path (the new one would hide it). A rule is a regular expression
    on the whole path, so `w.b` also labels `web` and `a.b` also `a/b`: the comparison is the one of
    `_paths_meet` on the whole path, with the new pattern as the expression `semanage` receives
    (`se.fcontext_regex`: its dots are literal). A rule that is not a plain path (a class, `.*`,
    `|`...) cannot be ruled out: its literal start decides, and a top-level alternation always
    conflicts, as in `docs/STARTMENU.md`. The start stops before the component where the rule
    stops being plain, and also before the one that comes just before it when that component
    begins with a quantifier (`*`, `?`, `{`): the quantifier applies to the `/` and may remove it,
    so `/srv/web/*x` also labels `/srv/webx`. A rule too long to be a path is `read_failed`: it is
    not skipped.
    """
    if rule == se.fcontext_regex(pattern) or "|" in rule:
        return True
    try:
        rule_base, suffix = se.split_file_pattern(rule)
    except se.SelinuxError:
        raise _fail("selinux.preflight.read_failed") from None
    literal, plain = [], True
    for part in _parts(rule_base):
        if not _is_name(part):
            if part[0] in QUANTIFIER_STARTS and literal:
                literal.pop()  # the quantifier reaches the `/` before it: that name may vanish too
            plain = False
            break
        literal.append(part)
    text = _path_text(literal)
    base = base.replace(".", LITERAL_DOT)
    if not plain:
        return _paths_meet(text, True, base, True)
    return _paths_meet(text, False, base, True) or (suffix and _paths_meet(base, False, text, True))


def _equivalence_conflicts(base, equivalence, covers=False):
    """True when `base` is the source of an equivalence or is inside it, or, with the suffix
    (`covers`), when the source is inside `base`; the destination is ignored.

    `semanage` refuses a path that starts with `source/`; the destination (even a `/`) and the
    ancestors of the source are ordinary paths. With the suffix, what is under a source inside
    `base` is labelled through the equivalence and not by the new rule. The source is cut at its
    first component that is not a plain name (`*`), so `/etc/extensions/*` stands for
    `/etc/extensions`.
    """
    literal = []
    for part in _parts(equivalence[0]):
        if not _is_name(part):
            break
        literal.append(part)
    if not literal:
        return equivalence[0] != "/"  # a source that starts with a pattern cannot be ruled out
    return base[:len(literal)] == tuple(literal) or (covers and tuple(literal[:len(base)]) == base)


def check_file_context_add(pattern, relabel_path, binaries, run, lstat=None, read_mounts=None, read_text=None):
    """Before `fcontext -a` (and the optional `restorecon -R` of `relabel_path`).

    Mode, no link in the path of the pattern (the folder may not exist yet), no local rule or
    equivalence that already labels that path or something inside it (see `_rule_conflicts`), and
    for the relabel part the checks of `check_relabel` with recursion. The rules are the files
    of the active policy, read as the user. Answers `{"mode", "exists"}`: whether the folder of
    the pattern is there now, which decides whether reverting the rule also relabels it.
    """
    base = se.pattern_base(pattern)
    if relabel_path is not None:
        se.validate_path(relabel_path)
    mode = check_mode(binaries, run)
    exists = _walk(base, lstat or os.lstat, False)
    rules, equivalences = read_file_context_rules(read_text)
    target, covers = _parts(base), se.split_file_pattern(pattern)[1]
    if any(_rule_conflicts(pattern, base, rule[0]) for rule in rules) or any(
            _equivalence_conflicts(target, pair, covers) for pair in equivalences):
        raise _fail("selinux.preflight.conflict")
    if relabel_path is not None:
        _check_target(relabel_path, True, lstat, read_mounts)
    return {"mode": mode, "exists": exists}


def check_file_context_remove(pattern, binaries, run, read_text=None):
    """Before `fcontext -d`: the rule must be one of the local ones (for all files).

    Answers `{"type": <SELinux type it has now>}` for the offered reversion. The rule is looked up
    as `semanage` stored it: the expression of `se.fcontext_regex` (its dots escaped).
    """
    se.validate_remove_file_context(pattern)
    check_mode(binaries, run)
    rules, _ = read_file_context_rules(read_text)
    expression = se.fcontext_regex(pattern)
    for found, file_type, selinux_type in rules:
        if found == expression and file_type == ALL_FILES:
            return {"type": selinux_type}
    raise _fail("selinux.preflight.rule_missing")


def _ports_overlap(first, second):
    """True when two port specs (`N` or `N-M`) share at least one port."""
    low, _, high = first.partition("-")
    other_low, _, other_high = second.partition("-")
    return int(low) <= int(other_high or other_low) and int(other_low) <= int(high or low)


def check_port_add(protocol, port, binaries, run, local_ports=None, policy_ports=None):
    """Before `port -a`: mode, and no existing rule of that protocol that the new one would change.

    Both lists of (type, protocol, port) from the privileged loads are required, `local_ports`
    (`semanage port -l -C`) and `policy_ports` (`semanage port -l`, whole or only the rules that
    share a port with `port`, which the interface cuts to 256): without one of them it is
    `ports_not_loaded`. `semanage port -a` cannot be relied on to refuse an existing rule (it may
    modify it instead).

    A conflict is a local rule that shares any port with the new one, a rule of the policy for the
    very same port or range, or one that shares a port with it unless its type is one of the
    generic ones (GENERIC_PORT_TYPES), whose ranges cover every port nobody else has.
    """
    se.validate_remove_port(protocol, port)
    if local_ports is None or policy_ports is None:
        raise _fail("selinux.preflight.ports_not_loaded")
    mode = check_mode(binaries, run)
    if any(found == protocol and _ports_overlap(spec, port) for _, found, spec in local_ports) or any(
            found == protocol and (spec == port or (kind not in GENERIC_PORT_TYPES and _ports_overlap(spec, port)))
            for kind, found, spec in policy_ports):
        raise _fail("selinux.preflight.conflict")
    return {"mode": mode}


def check_port_remove(protocol, port, binaries, run, local_ports=None):
    """Before `port -d`. Answers `{"type": <its SELinux type>}` of the rule in `local_ports`.

    The local list is required (`ports_not_loaded` without it) and the rule must be in it, with
    the very same port or range (`rule_missing` otherwise).
    """
    se.validate_remove_port(protocol, port)
    if local_ports is None:
        raise _fail("selinux.preflight.ports_not_loaded")
    check_mode(binaries, run)
    for selinux_type, found_protocol, spec in local_ports:
        if (found_protocol, spec) == (protocol, port):
            return {"type": selinux_type}
    raise _fail("selinux.preflight.rule_missing")


def check_relabel(path, recursive, binaries, run, lstat=None, read_mounts=None):
    """Before `restorecon [-R]`: mode, existing path with no link and, if recursive, no mount below."""
    se.validate_relabel(path, recursive)
    mode = check_mode(binaries, run)
    _check_target(path, recursive, lstat, read_mounts)
    return {"mode": mode}
