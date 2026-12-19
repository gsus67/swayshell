"""Project rules (AGENTS.md, rule 1): no SwayFX, COPR/third-party repos or downloads executed by a shell.
Rule 9 (no comparison with or naming of other systems such as Windows 11 or macOS) is checked on the same files.

Scope: every tracked file under .github/, bin/, config/, docs/, examples/, i18n/, lib/, scripts/,
shell/, systemd/ and themes/, plus the root files. AGENTS.md and CHANGELOG.md are excluded because
they must quote the forbidden terms to state the rules and their history; directories that are not
listed (like tests/) are not scanned because this file has to quote the very patterns it detects.
Files are never skipped silently: text is decoded with errors="replace", so binary or non-UTF-8
content is still scanned.

Detection is token based (words split on punctuation), so ["dnf", "copr", "enable", x],
`copr<TAB>enable` and `dnf copr enable` are the same activation. The approved exception is a set of
exact tokens with token boundaries, valid in one file only: substrings never excuse anything
(`jdxcode/mise-evil` is not `jdxcode/mise`).

Download-to-shell criterion: rule 1 forbids external downloads executed by a shell ("`curl | sh`
(o equivalentes)"). A pipeline without a download executes local content, not a download, so
`x | sh;`, bare `x|sh` or 'echo "$cmd" | sh' are not findings while `curl x|sh` is; `case`
alternatives like `bash | sh)` are not findings either. The no-space form is covered as `curl x|sh`.
"""

import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCANNED_DIRS = (".github/", "bin/", "config/", "docs/", "examples/", "i18n/", "lib/",
                "scripts/", "shell/", "systemd/", "themes/")
EXCLUDED_FILES = ("AGENTS.md", "CHANGELOG.md")  # state the rules and their history, quoting the terms
MAINTENANCE = "shell/modules/startmenu/maintenance.py"
SWAY_AUTOSTART = "scripts/sway-autostart.py"

# Approved exceptions (AGENTS.md rule 1a and CHANGELOG). Matching is exact token with token
# boundaries: `jdxcode/mise-evil`, `evil/jdxcode/mise` and `...:jdxcode:mise-evil` are never approved.
# MISE_COPR/MISE_COPR_REPO are the constants that carry those literals in the approved flow; their
# definitions are asserted against the literals in test_mise_constants_still_carry_approved_literals.
APPROVED_TOKENS = {
    MAINTENANCE: ("jdxcode/mise", "copr:copr.fedorainfracloud.org:jdxcode:mise",
                  "MISE_COPR", "MISE_COPR_REPO"),
}
# scripts/sway-autostart.py quotes the old panel effects once (LEGACY_PANEL_EFFECTS) only to delete
# them from configs installed by previous versions. Those exact strings may appear there and
# nowhere else.
APPROVED_SNIPPETS = {
    SWAY_AUTOSTART: ("layer_effects swayshell-panel-glass blur enable", "swaymsg -q 'blur_radius 8'"),
}

SWAYFX_TOKENS = ("swayfx", "layer_effects", "blur_radius")
COPR_VERBS = ("create", "delete", "disable", "download", "enable", "install", "list",
              "remove", "rename", "search", "status")

TOKEN = re.compile(r"[A-Za-z0-9_./:~+-]+")
WORD = re.compile(r"[A-Za-z0-9_]+")  # SwayFX terms: `SwayFX.`, `swayfx-git` and `blur_radius,` still match
PROJECT_ID = re.compile(r"[A-Za-z0-9_-]+(?:/[A-Za-z0-9_-]+)+")
CONST_COPR_LITERAL = re.compile(r"^\s*[A-Za-z_][A-Za-z0-9_]*copr[A-Za-z0-9_]*\s*=\s*[\"']([^\"']+)[\"']",
                                re.IGNORECASE)

SHELL_NAME = r"(?:sh|bash|zsh|dash|ksh|fish|python3)"
SHELL_CMD = rf"(?:[\w./-]*/)?{SHELL_NAME}(?![\w.-])"
WRAPPER = r"(?:(?:sudo|doas|env|busybox)(?:\s+-[\w-]+)*\s+)*"
FETCH = r"(?:curl|wget|fetch|aria2c)"
FETCH_WORD = re.compile(rf"(?<![\w-]){FETCH}(?![\w-])", re.IGNORECASE)

# `curl x | sh`, `x|sh`, `| sudo -E bash`, `| env sh`, `| ksh`, `| fish`, `| python3`,
# `| /usr/local/bin/bash`, `|& sh`, `| "sh"`, `| doas sh`, `| busybox sh`.
PIPE_TO_SHELL = re.compile(rf"(?<!\|)\|&?\s*{WRAPPER}[\"']?{SHELL_CMD}[\"']?(?!\s*\))", re.IGNORECASE)
# `bash <(curl …)`, `sh < <(curl …)`, `sh -c "$(curl …)"`.
SHELL_SUBSTITUTION = re.compile(
    rf"(?:^|[\s;&|(]){SHELL_CMD}\s+(?:-\w+\s+)*-c\s+[\"']?\$\(\s*{FETCH}\b"
    rf"|(?:^|[\s;&|(]){SHELL_CMD}\s*<\s*(?:<\s*)?\(\s*{FETCH}\b",
    re.IGNORECASE)
# `curl -o f x && sh f`, `wget -O f x; bash f`: download to a file and run it on the same logical
# line. Multi-step flows (download, check SHA256/firm, run) are the documented install procedure.
DOWNLOAD_AND_RUN = re.compile(
    rf"(?<![\w-]){FETCH}(?![\w-])[^;&|]*?(?:\s--output(?:-document)?(?=[\s=])|\s-[A-Za-z]*[oO](?=\s))"
    rf"[^;&|]*(?:&&|;|\|\|)\s*{WRAPPER}{SHELL_CMD}",
    re.IGNORECASE)

# AGENTS.md rule 9: no comparison with, or naming of, other systems as a design reference. Talking
# about Windows programs (.exe, the Windows virtual machine, Wine/Proton) is legitimate and not matched:
# only the OS names `macOS` / `Windows 11` and a comparative phrase followed by the system name are.
# `Windows` is case sensitive so that "like windows" about application windows is not a finding.
OTHER_SYSTEM = r"(?:(?-i:Windows)|mac\s?os(?:\s?x)?|os\s?x)(?![\w-])"
COMPARISON = (r"(?:como\s+en|igual\s+que\s+en|al\s+estilo\s+de|estilo|similar\s+a|a\s+lo|"
              r"like|as\s+in|as\s+on|similar\s+to|style\s+of)")
OTHER_SYSTEM_COMPARISON = re.compile(rf"(?<![\w-]){COMPARISON}\s+(?:(?:el|the)\s+)?{OTHER_SYSTEM}", re.IGNORECASE)
OTHER_SYSTEM_NAME = re.compile(r"(?<![\w-])(?:mac\s?os(?:\s?x)?|(?-i:Windows)\s+(?:11|10))(?![\w-])", re.IGNORECASE)

GIT = shutil.which("git")  # absolute path: ruff S607 (partial path) stays clean


def tracked_files():
    if GIT is None:
        raise FileNotFoundError("git is not installed; cannot list tracked files")
    listing = subprocess.run(  # noqa: S603 - absolute binary from shutil.which, constant argv
        [GIT, "-C", str(ROOT), "ls-files", "-z"], capture_output=True, check=True).stdout
    for name in filter(None, listing.decode("utf-8", "replace").split("\0")):
        if (ROOT / name).is_file():
            yield name


def scanned_names():
    for name in tracked_files():
        if name in EXCLUDED_FILES:
            continue
        if "/" not in name or name.startswith(SCANNED_DIRS):
            yield name


def tokens(line):
    """Whitespace/punctuation separated tokens; trailing sentence punctuation is not part of a token."""
    return [token for token in (t.rstrip(".:") for t in TOKEN.findall(line)) if token]


def approved(name, token):
    return token in APPROVED_TOKENS.get(name, ())


def is_copr_repo_id(token):
    lowered = token.lower()
    return lowered.startswith("copr:") or "copr.fedorainfracloud" in lowered


def is_project_id(token):
    return PROJECT_ID.fullmatch(token) is not None


def const_copr_literals(line):
    match = CONST_COPR_LITERAL.search(line)
    return [match.group(1)] if match else []


def copr_activation_finding(name, toks):
    lowered = [t.lower() for t in toks]
    targets = []
    for index, word in enumerate(lowered):
        prev = lowered[index - 1] if index else ""
        nxt = lowered[index + 1] if index + 1 < len(lowered) else ""
        if word == "copr" and (prev in ("dnf", "dnf5") or nxt in COPR_VERBS):
            at = index + 2 if nxt in COPR_VERBS else index + 1
            targets.append(toks[at] if at < len(toks) else None)
        if word == "config-manager":
            for k in range(index + 1, min(index + 3, len(lowered))):
                if lowered[k] == "addrepo" or lowered[k].startswith("--addrepo"):
                    targets.append(toks[k + 1] if k + 1 < len(toks) else None)
                    break
    if not targets:
        return None
    if name != MAINTENANCE:
        return "COPR/third-party repository activation"
    if any(target is None or not approved(name, target) for target in targets):
        return "COPR activation outside the approved exception"
    if any((is_copr_repo_id(t) or is_project_id(t)) and not approved(name, t) for t in toks):
        return "COPR activation outside the approved exception"
    return None


def line_findings(name, line):
    for snippet in APPROVED_SNIPPETS.get(name, ()):
        line = line.replace(snippet, " ")
    toks = tokens(line)
    for word in WORD.findall(line):
        if word.lower() in SWAYFX_TOKENS:
            yield f"{word!r} (SwayFX)"
    for token in toks:
        if is_copr_repo_id(token) and not approved(name, token):
            yield f"{token!r} (COPR/third-party repository id)"
    for literal in const_copr_literals(line):
        if not approved(name, literal):
            yield f"{literal!r} (COPR literal outside the approved exception)"
    finding = copr_activation_finding(name, toks)
    if finding:
        yield finding
    match = PIPE_TO_SHELL.search(line)
    if match and FETCH_WORD.search(line[:match.start()]):
        yield "download piped to a shell"
    if SHELL_SUBSTITUTION.search(line):
        yield "download substituted into a shell"
    if DOWNLOAD_AND_RUN.search(line):
        yield "download executed by a shell"
    if OTHER_SYSTEM_COMPARISON.search(line) or OTHER_SYSTEM_NAME.search(line):
        yield "comparison with another system (AGENTS.md rule 9)"


def logical_lines(text):
    """Join backslash continuations; findings point at the first line of each logical line."""
    joined = []
    buffer = ""
    start = 0
    for number, raw in enumerate(text.splitlines(), 1):
        if not buffer:
            start = number
        if raw.rstrip().endswith("\\"):
            buffer += raw.rstrip()[:-1] + " "
            continue
        buffer += raw
        joined.append((start, buffer))
        buffer = ""
    if buffer:
        joined.append((start, buffer))
    return joined


def read_logical_lines(path):
    """Read the whole file: undecodable bytes are replaced, never skipped."""
    return logical_lines(path.read_text(encoding="utf-8", errors="replace"))


def findings(name):
    for number, line in read_logical_lines(ROOT / name):
        for item in line_findings(name, line):
            yield f"{name}:{number}: {item}"


class ProjectRulesTests(unittest.TestCase):
    MAINTENANCE = MAINTENANCE

    def test_git_is_called_with_an_absolute_path(self):
        self.assertIsNotNone(GIT, "shutil.which('git') must resolve git")
        self.assertTrue(Path(GIT).is_absolute())

    def test_scanned_files_exist(self):
        names = list(scanned_names())
        for prefix in SCANNED_DIRS:
            self.assertTrue(any(name.startswith(prefix) for name in names), prefix)
        self.assertIn("README.md", names)
        self.assertNotIn("AGENTS.md", names)  # excluded: quotes the forbidden terms
        self.assertNotIn("CHANGELOG.md", names)
        self.assertFalse(any(name.startswith("tests/") for name in names))

    def test_no_forbidden_sources(self):
        found = [item for name in scanned_names() for item in findings(name)]
        self.assertEqual([], found, "AGENTS.md rule 1: only Sway and official Fedora repositories")

    def test_detector_catches_each_pattern(self):
        for sample in ("sudo dnf copr enable x/y", "dnf copr list", "SwayFX", "copr.fedorainfracloud.org",
                       "layer_effects panel blur enable", "blur_radius 8"):
            self.assertTrue(list(line_findings("shell/x.py", sample)), sample)

    def test_swayfx_terms_are_found_next_to_punctuation(self):
        for sample in ("SwayFX.", "swayfx-git", "(SwayFX)", "set blur_radius, 8", "`layer_effects`",
                       "dnf copr enable x/y.", "dnf copr enable x/y:"):
            self.assertTrue(list(line_findings("docs/x.md", sample)), sample)

    def test_swayfx_keys_are_word_tokens(self):
        for sample in ("blur", "radius", "effects", "layer", "blur radius", "layer-effects",
                       "panel effects", "blur_radiusless", "PANEL_EFFECTS", "LEGACY_PANEL_EFFECTS"):
            self.assertFalse(list(line_findings("shell/x.py", sample)), sample)

    def test_legacy_panel_effects_strings_only_in_sway_autostart(self):
        # NEGATIVE test: LEGACY_PANEL_EFFECTS exists to delete the old SwayFX lines from already
        # installed configs (scripts/sway-autostart.py:443); it never emits them. Everywhere else
        # the same strings are findings.
        for sample in ('    b"exec_always --no-startup-id swaymsg -q \'layer_effects swayshell-panel-glass blur enable\'",',
                       '    b" && swaymsg -q \'blur_radius 8\'",'):
            self.assertEqual([], list(line_findings(SWAY_AUTOSTART, sample)), sample)
            self.assertTrue(list(line_findings("config/sway-base.conf", sample)), sample)

    def test_copr_list_and_tab_forms_are_tokenized(self):
        for sample in ('["dnf","copr","enable","evil/repo"]',
                       'enable = [SUDO, "--", DNF5, "-y", "copr", "enable", "evil/repo"]',
                       'sudo dnf5 -y "copr"\t"enable" evil/repo',
                       "dnf config-manager addrepo https://evil/repo",
                       "dnf5 config-manager --addrepo=https://evil/repo"):
            self.assertTrue(list(line_findings(self.MAINTENANCE, sample)), sample)

    def test_mise_exception_requires_exact_tokens(self):
        allowed = ('MISE_COPR = "jdxcode/mise"',
                   'MISE_COPR_REPO = "copr:copr.fedorainfracloud.org:jdxcode:mise"',
                   'enable = [SUDO, "--", DNF5, "-y", "copr", "enable", MISE_COPR]',
                   'enable = [SUDO, "--", DNF5, "-y", "copr", "enable", "jdxcode/mise"]',
                   'return fedora_repositories(DNF5).get(MISE_COPR_REPO, {}).get("enabled") == "1"')
        for sample in allowed:
            self.assertEqual([], list(line_findings(self.MAINTENANCE, sample)), sample)
        denied = ('MISE_COPR = "jdxcode/mise-evil"',
                  'MISE_COPR = "evil/jdxcode/mise"',
                  'MISE_COPR_REPO = "copr:copr.fedorainfracloud.org:jdxcode:mise-evil"',
                  '["dnf","copr","enable","jdxcode/mise-evil"]',
                  '["dnf","copr","enable","evil/jdxcode/mise"]',
                  "sudo dnf copr enable jdxcode/mise-evil")
        for sample in denied:
            self.assertTrue(list(line_findings(self.MAINTENANCE, sample)), sample)

    def test_mise_exception_is_limited_to_maintenance(self):
        for sample in ('MISE_COPR = "jdxcode/mise"', '["dnf","copr","enable","jdxcode/mise"]'):
            self.assertTrue(list(line_findings("lib/swayshell/other.py", sample)), sample)

    def test_mise_constants_still_carry_approved_literals(self):
        text = (ROOT / self.MAINTENANCE).read_text(encoding="utf-8", errors="replace")
        self.assertIn('MISE_COPR = "jdxcode/mise"', text)
        self.assertIn('MISE_COPR_REPO = "copr:copr.fedorainfracloud.org:jdxcode:mise"', text)

    def test_other_copr_in_maintenance_still_fails(self):
        # The list-form line replaces the old trivial `sudo dnf copr enable jdxcode/mise-extra`:
        # only the token-bounded exception decides it (substring blanking used to clear it).
        for sample in ("dnf copr enable other/pkg", 'R = "copr:copr.fedorainfracloud.org:other:pkg"',
                       'R = "copr.fedorainfracloud.org:jdxcode:mise" + "copr.fedorainfracloud.org:x:y"',
                       'enable = [SUDO, "--", DNF5, "-y", "copr", "enable", "jdxcode/mise-evil"]',
                       "swayfx", "curl x | sh"):
            self.assertTrue(list(line_findings(self.MAINTENANCE, sample)), sample)

    def test_pipe_to_shell_positive(self):
        for sample in ("curl x | sh", "curl -sL https://x | sh", "wget -qO- x | sudo bash",
                       "curl x |sh", "curl x|sh", "curl x | zsh -s", "curl x | dash", "curl x | /bin/sh",
                       "curl x | sh;", "curl -fsSL x | sh", "curl x | sudo -E bash", "curl x | env sh",
                       "curl x | ksh", "curl x | fish", "curl x | python3", "curl x | /usr/local/bin/bash",
                       "curl x |& sh", 'curl x | "sh"', "curl x | doas sh", "curl x | busybox sh",
                       'bash <(curl -fsSL https://x)', 'sh < <(curl -fsSL https://x)',
                       'sh -c "$(curl -fsSL https://x)"'):
            self.assertTrue(list(line_findings("shell/x.py", sample)), sample)

    def test_download_then_execute_positive(self):
        for sample in ("curl -fsSL -o /tmp/i.sh https://x && sh /tmp/i.sh",
                       "wget -O /tmp/i.sh https://x; bash /tmp/i.sh",
                       "curl -fsSL --output /tmp/i.sh https://x && sudo bash /tmp/i.sh",
                       "curl -fsSL https://x -o /tmp/i.sh && sh /tmp/i.sh",
                       "curl -fsSLo /tmp/i.sh https://x || env bash /tmp/i.sh"):
            self.assertTrue(list(line_findings("shell/x.py", sample)), sample)

    def test_download_then_execute_negative(self):
        # A download that is only checked (or run by a name that merely starts with sh) is not a finding.
        for sample in ("curl -fsSL -o /tmp/i.sh https://x && sha256sum /tmp/i.sh",
                       "curl -fsSL -o /tmp/i.sh https://x && shellcheck /tmp/i.sh",
                       "curl -fsSL https://x | sha256sum", "curl -fsSL https://x -o /tmp/i.sh",
                       "wget -qO- https://x && shift"):
            self.assertFalse(list(line_findings("shell/x.py", sample)), sample)

    def test_pipe_to_shell_negative(self):
        # Criterion: rule 1 forbids downloads executed by a shell. Without a download there is no
        # external content being executed: `x | sh;`, bare `x|sh`, `x | sh | y` and
        # 'echo "$cmd" | sh' run local/variable content and are not findings (documented decision).
        for sample in ("sha256sum f | sha256sum", "x | sha256sum -c", "a || shortName", "a || sh",
                       "a | shortName", "a | bashrc", "a | shuf", "a | sh.exe", "sh|dash|ksh) echo x ;;",
                       '        sh|dash|ksh) printf \'%s\\n\' "$HOME/.profile" ;;', "bash|zsh) echo x ;;",
                       "a | bash", "x|sh", "x | sh;", "x | sh | y", 'echo "$cmd" | sh',
                       "bash | sh)", "a | sh)", "case $x in curl | sh) echo x ;;"):
            self.assertFalse(list(line_findings("shell/x.py", sample)), sample)

    def test_pipe_after_line_continuation(self):
        joined = logical_lines("curl -fsSL https://x | \\\n  sh\n")
        self.assertEqual(1, len(joined))
        self.assertTrue(list(line_findings("shell/x.py", joined[0][1])), joined)

    def test_other_system_comparisons_positive(self):
        # AGENTS.md rule 9: naming another system as a design reference is a finding.
        for sample in ("# As in Windows 11: monitors on the left",
                       "// at the bottom-left (like Windows), at the top-left",
                       "ordered as in macOS: Start on the left",
                       "ordenada como en Windows 11: monitores",
                       "ordenados como en macOS, cada uno por separado",
                       "igual que en Windows", "al estilo de macOS", "as in Mac OS X", "similar to Windows",
                       "like macOS", "Windows 11 taskbar", "Windows 10"):
            self.assertTrue(list(line_findings("docs/x.md", sample)), sample)

    def test_windows_program_functions_are_not_comparisons(self):
        # NEGATIVE: legitimate Windows-program support and plain words are not findings.
        for sample in ("Select a Windows program (.exe or .msi)",
                       "Creates a Windows virtual machine with Podman and FreeRDP.",
                       "Needed for the Windows virtual machine.",
                       "For programs that only run on Windows",
                       "Could not install icoutils + bubblewrap for Windows program icons.",
                       "Run the .exe with Wine or Proton",
                       "like windows in the taskbar", "as in windows of the same app",
                       "Windows virtual machine stopped.", "Open the Windows machine",
                       "macosx_helper is not an OS name", "Start, current layout windows and Print"):
            self.assertEqual([], list(line_findings("shell/x.py", sample)), sample)

    def test_non_utf8_files_are_not_skipped(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "binary.conf"
            path.write_bytes(b"layer_effects \xff blur enable\n")
            lines = read_logical_lines(path)
            self.assertEqual(1, len(lines))
            self.assertTrue(list(line_findings("config/x.conf", lines[0][1])), lines)


if __name__ == "__main__":
    unittest.main()
