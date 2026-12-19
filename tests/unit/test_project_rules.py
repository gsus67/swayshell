"""Project rules (AGENTS.md, rule 1): no SwayFX, COPR/third-party repos or downloads executed by a shell.
Rule 9 (no comparison with or naming of other systems such as Windows 11 or macOS) is checked on the same files.
Rule 8 (code of another distribution only behind the distribution guard) is checked on the code files
(.py, .sh, .qml, .js and bin/) against an exact list of approved files, words and guard markers.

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

# Flatpak remotes already used by the project, approved exactly (AGENTS.md rule 1): one `remote-add`
# in the start menu that adds the user's Flathub remote. The URL itself lives in the FLATHUB constant
# on the next line (asserted in test_flathub_constants_still_carry_approved_literals).
APPROVED_FLATPAK_REMOTE = {
    MAINTENANCE: ("--user", "--if-not-exists", "flathub", "https://dl.flathub.org/repo/flathub.flatpakrepo"),
}
FLATPAK_REMOTE_VERBS = ("remote-add", "remote-modify")

SWAYFX_TOKENS = ("swayfx", "layer_effects", "blur_radius", "scenefx", "corner_radius")
SWAYFX_VARIANT = re.compile(r"sway[-_ ]fx|scene[-_ ]?fx", re.IGNORECASE)  # `sway-fx`, `Sway FX`, `libscenefx`
PACKAGE_MANAGERS = ("dnf", "dnf5", "microdnf", "yum", "rpm", "zypper", "rpm-ostree")
PACKAGE_INSTALL_VERBS = ("install", "localinstall", "reinstall", "upgrade", "update", "swap",
                         "--install", "--upgrade", "--freshen")
RPM_INSTALL_FLAGS = re.compile(r"-[A-Za-z]*[iUF][A-Za-z]*")  # rpm -i, -ivh, -Uvh, -F
REMOTE_URL = re.compile(r"(?:https?|ftp)://", re.IGNORECASE)

# AGENTS.md rule 8: tools of other distributions (and ufw, which the firewall panel detects as one
# of its two backends) may appear only in the files listed here, only these words, and only in a file
# that still carries one of its guard markers (the distribution/backend detection that hides them).
# The check is by file: that the guard wraps each use stays a review matter (rule 7).
ARCH_TOOL = re.compile(r"(?<![A-Za-z0-9_])(pacman-conf|paccache|pacman|makepkg|yay|paru|apt-get|apt|dpkg|ufw)"
                       r"(?![A-Za-z0-9_])", re.IGNORECASE)
CODE_SUFFIXES = (".py", ".sh", ".qml", ".js")
APPROVED_ARCH_CODE = {
    "scripts/install.sh": (("pacman", "ufw"), ("is_arch", "installer-arch")),
    "shell/modules/about/system_details.py": (("pacman",), ("is_arch(",)),
    "lib/swayshell/system_information.py": (("pacman",), ('distribution == "arch"',)),
    "shell/modules/startmenu/cleanup.py": (("pacman", "paccache"), ('platform == "arch"',)),
    MAINTENANCE: (("pacman", "pacman-conf", "paru", "yay", "makepkg"),
                  ('system == "arch"', 'distribution() == "arch"')),
    "lib/swayshell/firewall.py": (("ufw",), ('BACKENDS = ("firewalld", "ufw")',)),
    "shell/core/FirewallService.qml": (("ufw",), ('backend === "ufw"',)),
    "shell/core/FirewallView.qml": (("ufw",), ('backend === "ufw"',)),
    "shell/modules/startmenu/Panel.qml": (("ufw",), ("firewalld",)),
}
COPR_VERBS = ("create", "delete", "disable", "download", "enable", "install", "list",
              "remove", "rename", "search", "status")

TOKEN = re.compile(r"[A-Za-z0-9_./:~+-]+")
WORD = re.compile(r"[A-Za-z0-9_]+")  # SwayFX terms: `SwayFX.`, `swayfx-git` and `blur_radius,` still match
PROJECT_ID = re.compile(r"[A-Za-z0-9_-]+(?:/[A-Za-z0-9_-]+)+")
CONST_COPR_LITERAL = re.compile(r"^\s*[A-Za-z_][A-Za-z0-9_]*copr[A-Za-z0-9_]*\s*=\s*[\"']([^\"']+)[\"']",
                                re.IGNORECASE)

SHELL_NAME = r"(?:sh|bash|zsh|dash|ksh|fish|python(?:\d+(?:\.\d+)*)?|perl|ruby|node)"
SHELL_CMD = rf"(?:[\w./-]*/)?{SHELL_NAME}(?![\w.-])"
# sudo/doas/env/busybox with their options (`-E`, `-u root`, `--user=root`) and `VAR=value` assignments.
WRAPPER = (r"(?:(?:sudo|doas|env|busybox)"
           r"(?:\s+(?:-[ugCDhprtUT]\s+[\w.-]+|--(?:user|group|chdir|host|role|type)(?:=|\s+)[\w.-]+"
           r"|-[\w-]+|[A-Za-z_]\w*=\S*))*\s+)*")
FETCH = r"(?:curl|wget|fetch|aria2c)"
FETCH_WORD = re.compile(rf"(?<![\w-]){FETCH}(?![\w-])", re.IGNORECASE)

# `curl x | sh`, `x|sh`, `| sudo -E bash`, `| env sh`, `| ksh`, `| fish`, `| python3`,
# `| /usr/local/bin/bash`, `|& sh`, `| "sh"`, `| doas sh`, `| busybox sh`.
PIPE_TO_SHELL = re.compile(rf"(?<!\|)\|&?\s*{WRAPPER}[\"']?{SHELL_CMD}[\"']?(?!\s*\))", re.IGNORECASE)
SUBSTITUTION = r"(?:\$\(|`)"
# `bash <(curl …)`, `sh < <(curl …)`, `sh -c "$(curl …)"`, `eval "$(curl …)"`, `source <(curl …)`,
# `. <(curl …)`, `bash <<< "$(curl …)"`, `source /dev/stdin <<< "$(curl …)"`.
SHELL_SUBSTITUTION = re.compile(
    rf"(?:^|[\s;&|(])(?:{SHELL_CMD}\s+(?:-\w+\s+)*-c|eval|source|\.)\s+[\"']?{SUBSTITUTION}\s*{FETCH}\b"
    rf"|(?:^|[\s;&|(])(?:{SHELL_CMD}|source|\.)\s*<\s*(?:<\s*)?\(\s*{FETCH}\b"
    rf"|(?:^|[\s;&|(])(?:{SHELL_CMD}|eval|source|\.)\s*(?:/dev/stdin\s*)?<<<\s*[\"']?{SUBSTITUTION}\s*{FETCH}\b",
    re.IGNORECASE)
# Arguments of a command: quoted strings may contain `&`, `;` and `|`.
ARGS = r"(?:\"[^\"]*\"|'[^']*'|[^;&|\"'])"
# `curl -o f x && sh f`, `wget -O f x; bash f`, `curl x > f && . f`, `curl -o f "u?a=1&b=2" && sh f`,
# `curl -o f x && chmod +x f && ./f`: download to a file and run it on the same logical line.
# Multi-step flows (download, check SHA256/firm, run) are the documented install procedure.
DOWNLOAD_AND_RUN = re.compile(
    rf"(?<![\w-]){FETCH}(?![\w-]){ARGS}*?"
    rf"(?:\s--output(?:-document)?(?=[\s=])|\s-[A-Za-z]*[oO](?=[\s/])|\s>>?(?!\s*/dev/null))"
    rf"{ARGS}*(?:&&|;|\|\|)\s*(?:chmod\s+{ARGS}*?(?:&&|;)\s*)?"
    rf"(?:{WRAPPER}{SHELL_CMD}|(?:source|\.)\s+\S|\./\S)",
    re.IGNORECASE)

# AGENTS.md rule 9: no comparison with, or naming of, other systems as a design reference. Talking
# about Windows programs (.exe, the Windows virtual machine, Wine/Proton) is legitimate and not matched:
# only the OS and desktop names (`macOS`, `Windows 11`, `the Mac dock`, `macOS-style`, KDE, GNOME…) and a
# comparative phrase followed by the system name are. `Windows`, `Mac`, `Win` and `Plasma` are case
# sensitive so that "like windows" about application windows and a MAC address are not findings.
OTHER_SYSTEM = (r"(?:(?-i:Windows)|(?-i:Win)\s?1[01]|(?-i:Mac)(?!\s+addr)|mac\s?os(?:\s?x)?|os\s?x|"
                r"(?-i:Plasma)|kde|gnome|cinnamon|xfce|hyprland)(?![\w-])")
COMPARISON = (r"(?:como(?:\s+en)?|igual\s+que(?:\s+en)?|al\s+estilo\s+de|estilo|tipo|similar\s+a|a\s+lo|"
              r"like|as\s+in|as\s+on|similar\s+to|style\s+of|inspired\s+by|inspirad[oa]\s+en|"
              r"modeled\s+(?:on|after)|modelad[oa]\s+(?:en|sobre)|copied\s+from|copiad[oa]\s+de|"
              r"clone\s+of|clon\s+de|mimic(?:s|king)?|imita(?:ndo)?)")
OTHER_SYSTEM_COMPARISON = re.compile(
    rf"(?<![\w-]){COMPARISON}\s+(?:(?:el|la|the)\s+(?:de\s+)?)?{OTHER_SYSTEM}", re.IGNORECASE)
OTHER_SYSTEM_NAME = re.compile(
    r"(?<![\w-])(?:mac\s?os(?:\s?x)?(?!\w)|[Ww]indows\s?(?:11|10)(?![\w-])|(?-i:Win)\s?1[01](?![\w-])"
    r"|(?-i:Mac)\s+(?:dock|menu\s?bar|spotlight|finder)(?![\w-]))", re.IGNORECASE)
# `macOS-style`, `Windows-style`, `KDE-like`, `GNOME-inspired`, `Mac-style`.
OTHER_SYSTEM_STYLED = re.compile(
    r"(?<![\w-])(?:mac\s?os(?:\s?x)?|(?-i:Mac)|(?-i:Windows)(?:\s?(?:11|10))?|(?-i:Win)\s?1[01]|(?-i:Plasma)"
    r"|kde|gnome|cinnamon|xfce|hyprland)-(?:style|styled|like|inspired|clone)(?![\w-])", re.IGNORECASE)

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
        if word in ("config-manager", "yum-config-manager"):
            for k in range(index + 1, min(index + 3, len(lowered))):
                # dnf5 `addrepo`, `--addrepo=`, dnf4 `--add-repo`, `--from-repofile`: dashes are not significant.
                if lowered[k].lstrip("-").replace("-", "") in ("addrepo", "fromrepofile"):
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


def package_url_install_finding(toks):
    """`dnf install https://x/p.rpm`, `rpm -ivh https://…`: a package fetched from a URL is a third-party source."""
    lowered = [t.lower() for t in toks]
    managers = [i for i, t in enumerate(lowered) if t in PACKAGE_MANAGERS]
    if not managers:
        return None
    rpm_style = lowered[managers[0]] == "rpm"
    for index in range(managers[0] + 1, len(lowered)):
        word = lowered[index]
        installs = word in PACKAGE_INSTALL_VERBS or (rpm_style and RPM_INSTALL_FLAGS.fullmatch(toks[index]) is not None)
        if installs and any(REMOTE_URL.match(t) for t in toks[index + 1:]):
            return "package installed from a URL"
    return None


def flatpak_remote_finding(name, toks):
    """`flatpak remote-add`: only the exact Flathub remote already used by the project is approved."""
    lowered = [t.lower() for t in toks]
    for index, word in enumerate(lowered):
        if word not in FLATPAK_REMOTE_VERBS:
            continue
        arguments = toks[index + 1:]
        allowed = APPROVED_FLATPAK_REMOTE.get(name, ())
        if word == "remote-add" and "flathub" in arguments and all(a in allowed for a in arguments):
            continue
        return "Flatpak remote outside the approved Flathub remote"
    return None


def is_code(name):
    return name.endswith(CODE_SUFFIXES) or name.startswith("bin/")


def arch_findings(name, line):
    """AGENTS.md rule 8: tools of other distributions only in the approved files and words."""
    approved_words = APPROVED_ARCH_CODE.get(name, ((), ()))[0]
    for match in ARCH_TOOL.finditer(line):
        if match.group(1).lower() not in approved_words:
            yield f"{match.group(1)!r} (code of another distribution outside the approved exceptions, rule 8)"


def arch_guard_finding(name, text):
    """An approved file must keep the distribution (or backend) detection that hides its code."""
    if name not in APPROVED_ARCH_CODE or not ARCH_TOOL.search(text):
        return None
    if any(marker in text for marker in APPROVED_ARCH_CODE[name][1]):
        return None
    return "code of another distribution without its distribution guard (rule 8)"


def line_findings(name, line):
    for snippet in APPROVED_SNIPPETS.get(name, ()):
        line = line.replace(snippet, " ")
    toks = tokens(line)
    for word in WORD.findall(line):
        if word.lower() in SWAYFX_TOKENS:
            yield f"{word!r} (SwayFX)"
    for match in SWAYFX_VARIANT.finditer(line):
        yield f"{match.group(0)!r} (SwayFX)"
    for check in (package_url_install_finding(toks), flatpak_remote_finding(name, toks)):
        if check:
            yield check
    if is_code(name):
        yield from arch_findings(name, line)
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
    if (OTHER_SYSTEM_COMPARISON.search(line) or OTHER_SYSTEM_NAME.search(line)
            or OTHER_SYSTEM_STYLED.search(line)):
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
    guard = arch_guard_finding(name, (ROOT / name).read_text(encoding="utf-8", errors="replace"))
    if guard:
        yield f"{name}: {guard}"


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

    def test_download_substituted_into_a_shell_positive(self):
        for sample in ('eval "$(curl -fsSL https://x)"', "eval `curl -fsSL https://x`",
                       "source <(curl -fsSL https://x)", ". <(curl -fsSL https://x)",
                       'source /dev/stdin <<< "$(curl -fsSL https://x)"',
                       'bash <<< "$(curl -fsSL https://x)"', 'sudo bash -c "`curl -fsSL https://x`"'):
            self.assertTrue(list(line_findings("shell/x.py", sample)), sample)

    def test_download_substituted_into_a_shell_negative(self):
        # A substitution is only a finding when its result is evaluated, sourced or run by a shell.
        for sample in ('echo "$(curl -fsSL https://x)"', 'version=$(curl -fsSL https://x)',
                       'retrieval "$(curl -fsSL https://x)"', "# source: curl -fsSL https://x",
                       'eval "$(ssh-agent -s)"', "source <(ssh-agent -s)", 'bash -c "$(printf x)"'):
            self.assertEqual([], list(line_findings("shell/x.py", sample)), sample)

    def test_pipe_to_other_interpreters_and_wrapped_shells(self):
        for sample in ("curl x | python", "curl x | python3.11", "curl x | perl", "curl x | ruby", "curl x | node",
                       "curl x | sudo -u root bash", "curl x | sudo -n -u root -E bash",
                       "curl x | sudo --user=root bash", "curl x | env FOO=1 sh", "curl x | sudo -- bash",
                       "curl x | doas -u root sh"):
            self.assertTrue(list(line_findings("shell/x.py", sample)), sample)
        for sample in ("curl x | pythonic", "curl x | nodes", "curl x | perlbrew", "curl x | sudo tee /etc/f",
                       "curl x | sudo -u root tee f", "curl x | sudo -u root", "curl x | env FOO=1 cat"):
            self.assertEqual([], list(line_findings("shell/x.py", sample)), sample)

    def test_download_then_execute_variants(self):
        for sample in ('curl -fsSL -o /tmp/i.sh "https://x/?a=1&b=2" && sh /tmp/i.sh',
                       "curl -fsSL https://x > /tmp/i.sh && sh /tmp/i.sh",
                       "curl -fsSL https://x >> /tmp/i.sh; bash /tmp/i.sh",
                       "curl -O https://x/i.sh && bash i.sh",
                       "curl -fsSL -o i.sh https://x && chmod +x i.sh && ./i.sh",
                       "curl -fsSL -o i.sh https://x && source i.sh", "curl -fsSL -o i.sh https://x && . i.sh",
                       "curl -fsSLo/tmp/i.sh https://x && sudo -u root python3 /tmp/i.sh"):
            self.assertTrue(list(line_findings("shell/x.py", sample)), sample)
        for sample in ("curl -fsSL -o i.sh https://x && chmod +x i.sh",
                       "curl -fsSL https://x > /dev/null && sh -n /tmp/i.sh",
                       "curl -fsSL -o i.sh 'https://x/?a=1&b=2' && sha256sum i.sh",
                       "curl -fsSL -o i.sh https://x || exit 1", "curl -fsSL https://x | tee i.sh"):
            self.assertEqual([], list(line_findings("shell/x.py", sample)), sample)

    def test_repository_and_package_urls_positive(self):
        for sample in ("dnf config-manager --add-repo https://x/y.repo",
                       "sudo dnf config-manager --add-repo=https://x/y.repo",
                       "yum-config-manager --add-repo https://x/y.repo",
                       "dnf5 config-manager addrepo --from-repofile=https://x/y.repo",
                       "sudo dnf install https://x/p.rpm", "dnf -y install ftp://x/p.rpm",
                       'enable = [SUDO, "--", DNF5, "-y", "install", "https://x/p.rpm"]',
                       "rpm -ivh https://x/p.rpm", "rpm -Uvh http://x/p.rpm", "rpm --install https://x/p.rpm",
                       "dnf localinstall https://x/p.rpm"):
            self.assertTrue(list(line_findings("shell/x.py", sample)), sample)

    def test_repository_and_package_urls_negative(self):
        for sample in ("dnf install ./local.rpm", "sudo dnf install curl jq", "dnf list --installed https://x",
                       "dnf config-manager --set-enabled fedora-cisco-openh264", "rpm -qa https://x",
                       "rpm -q curl", "dnf makecache --refresh", "curl https://x/p.rpm"):
            self.assertEqual([], list(line_findings("shell/x.py", sample)), sample)

    def test_flatpak_remotes_only_the_approved_flathub(self):
        approved_line = 'return [FLATPAK, "remote-add", "--user", "--if-not-exists", "flathub",'
        one_line = "flatpak remote-add --user --if-not-exists flathub https://dl.flathub.org/repo/flathub.flatpakrepo"
        for sample in (approved_line, one_line):
            self.assertEqual([], list(line_findings(self.MAINTENANCE, sample)), sample)
        denied = ("flatpak remote-add --if-not-exists evil https://evil/repo.flatpakrepo",
                  "flatpak remote-add --user --if-not-exists flathub https://evil/flathub.flatpakrepo",
                  "flatpak remote-add --system flathub https://dl.flathub.org/repo/flathub.flatpakrepo",
                  "flatpak remote-add --user --if-not-exists flathub-beta https://dl.flathub.org/beta",
                  "flatpak remote-add --user --if-not-exists flathub --gpg-import=https://x/key.gpg",
                  "flatpak remote-modify --url=https://x flathub")
        for sample in denied:
            self.assertTrue(list(line_findings(self.MAINTENANCE, sample)), sample)
        # The exception is limited to maintenance.py.
        for sample in (approved_line, one_line):
            self.assertTrue(list(line_findings("lib/swayshell/other.py", sample)), sample)
        for sample in ("flatpak remote-list", "flatpak install flathub org.x.App", 'flatpak remotes --columns=name'):
            self.assertEqual([], list(line_findings(self.MAINTENANCE, sample)), sample)

    def test_flathub_constants_still_carry_approved_literals(self):
        text = (ROOT / self.MAINTENANCE).read_text(encoding="utf-8", errors="replace")
        self.assertIn('FLATHUB = "https://dl.flathub.org/repo"', text)
        self.assertIn('return [FLATPAK, "remote-add", "--user", "--if-not-exists", "flathub",', text)
        self.assertIn('f"{FLATHUB}/flathub.flatpakrepo"]', text)

    def test_swayfx_variants(self):
        for sample in ("sway-fx", "Sway FX", "sway_fx_git", "SceneFX", "libscenefx", "scenefx",
                       "corner_radius 8", "set corner_radius=6", "`corner_radius`"):
            self.assertTrue(list(line_findings("config/x.conf", sample)), sample)
        for sample in ("cornerRadius: 8", "corner_radius_px", "corner radius", "sway fix", "swayshell fx",
                       "swaymsg", "scene effects", "radius: 8"):
            self.assertEqual([], list(line_findings("config/x.conf", sample)), sample)

    def test_other_system_names_styles_and_phrases(self):
        for sample in ("macOS-style", "macOS-like dock", "windows 11", "Win11", "Win 10", "como Windows",
                       "inspired by Windows", "the Mac dock", "like KDE", "como en GNOME", "Windows-style",
                       "KDE-like panel", "GNOME-inspired menu", "inspirado en macOS", "tipo Windows",
                       "copied from KDE Plasma", "modeled after Hyprland", "like the Mac dock", "Mac-style",
                       "igual que Windows", "como el de macOS", "same menu bar: Mac menu bar"):
            self.assertTrue(list(line_findings("docs/x.md", sample)), sample)

    def test_other_system_look_alikes_are_not_findings(self):
        for sample in ("MAC address", "like a MAC address", "Mac addresses are listed", "KDE_SESSION_VERSION",
                       "like kdenlive", "Kdenlive and GIMP", "gnome-keyring is activated on demand",
                       "like gnome-keyring", "Windows-only program", "Windows virtual machine", "like Macros",
                       "WindowsApps are not scanned", "como una ventana", "inspired by the compositor",
                       "Plasma is a state of matter", "copied from the cache"):
            self.assertEqual([], list(line_findings("docs/x.md", sample)), sample)

    def test_distribution_code_outside_the_exceptions_is_found(self):
        samples = ("sudo pacman -Syu", "sudo apt install x", "apt-get update", "dpkg -i x.deb", "ufw allow 22",
                   "yay -S x", "paru -Syu", "makepkg -si", "paccache -r", "/usr/bin/pacman-conf", "PACMAN = x",
                   'subprocess.run(["apt", "update"])')
        for name in ("shell/x.py", "lib/swayshell/y.py", "scripts/z.sh", "shell/core/X.qml", "shell/core/x.js",
                     "bin/swayshellctl"):
            for sample in samples:
                self.assertTrue(list(line_findings(name, sample)), (name, sample))

    def test_distribution_words_need_whole_word_and_code_files(self):
        for sample in ("adapt the layout", "chapter", "pacmanager", "aptitude", "UFW_CONF_PATH", "ufw_rules",
                       "const payload = 1", "yayoi", "captured"):
            self.assertEqual([], list(line_findings("shell/x.js", sample)), sample)
        # Documentation and translations explain the supported distributions: not code, not scanned.
        for name in ("docs/STARTMENU.md", "i18n/en.json", "README.md", "config/x.conf"):
            self.assertEqual([], list(line_findings(name, "pacman -Syu; apt update; ufw allow")), name)

    def test_distribution_exceptions_are_exact_per_file_and_word(self):
        allowed = (("scripts/install.sh", "is_arch && has_command pacman"),
                   ("scripts/install.sh", "has_command ufw"),
                   ("shell/modules/startmenu/cleanup.py", 'PACMAN = Path("/usr/bin/pacman")'),
                   ("shell/modules/startmenu/cleanup.py", 'PACCACHE = Path("/usr/bin/paccache")'),
                   (self.MAINTENANCE, 'AUR_HELPERS = ("/usr/bin/paru", "/usr/bin/yay")'),
                   (self.MAINTENANCE, 'PACMAN_CONF = "/usr/bin/pacman-conf"'),
                   (self.MAINTENANCE, 'MAKEPKG = "/usr/bin/makepkg"'),
                   ("lib/swayshell/firewall.py", '"ufw": first_executable(UFW_PATHS, exists),'),
                   ("shell/core/FirewallView.qml", 'backend === "ufw"'))
        for name, sample in allowed:
            self.assertEqual([], list(line_findings(name, sample)), (name, sample))
        denied = (("scripts/install.sh", "apt-get install x"),
                  ("shell/modules/startmenu/cleanup.py", "yay -S x"),
                  ("shell/modules/startmenu/cleanup.py", "ufw allow 22"),
                  (self.MAINTENANCE, "ufw allow 22"), (self.MAINTENANCE, "apt install x"),
                  (self.MAINTENANCE, "paccache -r"), ("lib/swayshell/firewall.py", "pacman -Syu"),
                  ("shell/core/FirewallView.qml", "pacman -Syu"),
                  ("shell/modules/about/system_details.py", "paccache -r"),
                  ("lib/swayshell/system_information.py", "apt update"))
        for name, sample in denied:
            self.assertTrue(list(line_findings(name, sample)), (name, sample))

    def test_distribution_guard_must_stay_in_approved_files(self):
        self.assertIsNotNone(arch_guard_finding("scripts/install.sh", "has_command pacman && pacman -S x"))
        self.assertIsNotNone(arch_guard_finding(self.MAINTENANCE, 'return [SUDO, "--", PACMAN, "-Syu"]'))
        self.assertIsNone(arch_guard_finding("scripts/install.sh", "is_arch && has_command pacman"))
        self.assertIsNone(arch_guard_finding(self.MAINTENANCE, 'if system == "arch": PACMAN'))
        self.assertIsNone(arch_guard_finding(self.MAINTENANCE, "no other distribution tool here"))
        self.assertIsNone(arch_guard_finding("docs/x.md", "pacman"))  # not an approved file: line rules decide

    def test_distribution_exceptions_match_the_real_files(self):
        # The approved list stays exact: every word is really used by its file (no stale or wider
        # exception) and the file still carries a guard marker.
        for name, (words, markers) in APPROVED_ARCH_CODE.items():
            text = (ROOT / name).read_text(encoding="utf-8", errors="replace")
            used = {match.group(1).lower() for match in ARCH_TOOL.finditer(text)}
            self.assertEqual(set(words), used, name)
            self.assertTrue(any(marker in text for marker in markers), (name, markers))
            self.assertIsNone(arch_guard_finding(name, text), name)

    def test_non_utf8_files_are_not_skipped(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "binary.conf"
            path.write_bytes(b"layer_effects \xff blur enable\n")
            lines = read_logical_lines(path)
            self.assertEqual(1, len(lines))
            self.assertTrue(list(line_findings("config/x.conf", lines[0][1])), lines)


if __name__ == "__main__":
    unittest.main()
