"""Project rules (AGENTS.md, rule 1): no SwayFX, COPR/third-party repos or downloads executed by a shell.
Rule 9 (no comparison with or naming of other systems such as Windows 11 or macOS) is checked on the same files.
Rule 8 (code of another distribution only behind the distribution guard) is checked on the code files
(.py, .sh, .qml, .js and bin/) against an exact list of approved files, words and guard markers.

Scope: every tracked file under .github/, bin/, config/, docs/, examples/, i18n/, lib/, scripts/,
shell/, systemd/ and themes/, plus the root files. AGENTS.md and CHANGELOG.md are excluded because
they must quote the forbidden terms to state the rules and their history; directories that are not
listed (like tests/) are not scanned because this file has to quote the very patterns it detects.
Only text files are scanned: images, fonts and other binaries are skipped by extension (BINARY_SUFFIXES)
and by a null byte in the first bytes. Text is decoded with errors="replace", so non-UTF-8 text
is still scanned and never skipped silently.

Detection is token based (words split on punctuation), so ["dnf", "copr", "enable", x],
`copr<TAB>enable` and `dnf copr enable` are the same activation. The approved exception is a set of
exact tokens with token boundaries, valid in one file only: substrings never excuse anything
(`jdxcode/mise-evil` is not `jdxcode/mise`).

Download-to-shell criterion: rule 1 forbids external downloads executed by a shell ("`curl | sh`
(o equivalentes)"). A pipeline without a download executes local content, not a download, so
`x | sh;`, bare `x|sh` or 'echo "$cmd" | sh' are not findings while `curl x|sh` is; `case`
alternatives like `bash | sh)` are not findings either. The no-space form is covered as `curl x|sh`.

Also covered: more interpreters and wrappers (csh, pwsh, lua, php, python3.12; sudo, doas, pkexec,
nice, exec, nohup...), `xargs` towards a shell, downloads with an implicit file name, downloads
written into the repository configuration, other ways to enable repositories and keys
(--repofrompath, setopt enabled=1, rpm --import with a download, third-party release packages),
`flatpak install` from a URL or a file, language package managers (URL installs, cargo, global
npm) and downloads executed from Python in the same line or the next ones. The installs chosen by
the user in shell/modules/startmenu/maintenance.py (npm with --ignore-scripts and --prefix, the
Steam flatpakref built from the FLATHUB constant) are the only approved ones.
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
# Binary files (icons, fonts, archives): there is no source text to check in them.
BINARY_SUFFIXES = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".ico", ".icns", ".avif",
                   ".ttf", ".otf", ".woff", ".woff2", ".pdf", ".zip", ".gz", ".xz", ".bz2", ".zst",
                   ".tar", ".so", ".mo", ".pyc")
SNIFF_BYTES = 8192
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
                         "--install", "--upgrade", "--freshen", "--import")  # `rpm --import https://…` trusts a key
RPM_INSTALL_FLAGS = re.compile(r"-[A-Za-z]*[iUF][A-Za-z]*")  # rpm -i, -ivh, -Uvh, -F
REMOTE_URL = re.compile(r"(?:https?|ftp)://", re.IGNORECASE)
# `git+https://…`, `git://…`, `ssh://…` are package sources too (pip, npm, cargo).
SOURCE_URL = re.compile(r"(?:^|\+)(?:https?|ftp|git|ssh)://", re.IGNORECASE)
FETCHERS = ("curl", "wget", "fetch", "aria2c")
# Release packages that switch on a third-party repository (RPM Fusion, EPEL, Terra).
THIRD_PARTY_REPO_PACKAGES = ("rpmfusion", "rpm-fusion", "epel-release", "terra-release")
# Official Fedora repository ids: `dnf config-manager setopt fedora-cisco-openh264.enabled=1` stays allowed.
OFFICIAL_REPO_IDS = ("fedora", "updates", "updates-testing", "rawhide", "fedora-cisco-openh264",
                     "fedora-modular", "updates-modular", "updates-testing-modular")
ENABLED_VALUES = ("1", "true", "yes", "on")
# Language package managers: installing from them is a third-party source (PyPI, npm, crates.io), only the
# installs that the user chooses in the start menu are approved (Codex/OpenCode/Pi with npm, in maintenance.py).
LANGUAGE_MANAGERS = ("pip", "pip3", "pipx", "uv", "npm", "pnpm", "yarn", "gem", "cargo")
NPM_INSTALL_WORDS = ("install", "i", "add")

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

SHELL_NAME = (r"(?:sh|bash|zsh|dash|ksh|csh|tcsh|fish|pwsh|tclsh|perl|ruby|node"
              r"|(?:python|lua|luajit|php)(?:\d+(?:\.\d+)*)?)")
SHELL_CMD = rf"(?:[\w./-]*/)?{SHELL_NAME}(?![\w.-])"
# sudo/doas/env/busybox/pkexec/runuser/su with their options (`-E`, `-u root`, `--user=root`, `-c`) and
# `VAR=value` assignments, plus the wrappers without options of their own: `nice [-n 5]`, `exec`,
# `command`, `time`, `nohup`, `setsid` (`command -v sh` is not a wrapper: `-v` stops the match).
WRAPPER = (r"(?:(?:(?:sudo|doas|env|busybox|pkexec|runuser|su)"
           r"(?:\s+(?:-[ugCDhprtUTn]\s+[\w.-]+|--(?:user|group|chdir|host|role|type)(?:=|\s+)[\w.-]+"
           r"|-[\w-]+|[A-Za-z_]\w*=\S*))*"
           r"|nice(?:\s+-n\s+-?\d+)?|exec|command|time|nohup|setsid)\s+)*")
FETCH = r"(?:curl|wget|fetch|aria2c)"
FETCH_WORD = re.compile(rf"(?<![\w-]){FETCH}(?![\w-])", re.IGNORECASE)

# `curl x | sh`, `x|sh`, `| sudo -E bash`, `| env sh`, `| ksh`, `| fish`, `| python3`,
# `| /usr/local/bin/bash`, `|& sh`, `| "sh"`, `| doas sh`, `| busybox sh`, `| lua`, `| php`,
# `| nice sh`, `| exec sh`, `| command sh`, `| time sh`, `| pkexec sh`, `| su -c sh`, `| runuser -u u -- sh`,
# `| xargs sh -c …`, `| xargs -I{} sudo bash -c …`.
XARGS = r"(?:xargs(?:\s+-\S+(?:\s+[^\s-]\S*)?)*\s+)?"
PIPE_TO_SHELL = re.compile(rf"(?<!\|)\|&?\s*{XARGS}{WRAPPER}[\"']?{SHELL_CMD}[\"']?(?!\s*\))", re.IGNORECASE)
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
# `curl --remote-name x && bash i.sh` saves under the remote name; `wget x && sh i.sh` and
# `aria2c x; sh i.sh` save without any option (`wget --spider` downloads nothing; `git fetch` is not a download).
RUN_AFTER = (rf"{ARGS}*(?:&&|;|\|\|)\s*(?:chmod\s+{ARGS}*?(?:&&|;)\s*)?"
             rf"(?:{WRAPPER}{SHELL_CMD}|(?:source|\.)\s+\S|\./\S)")
DOWNLOAD_AND_RUN = re.compile(
    rf"(?<![\w-]){FETCH}(?![\w-]){ARGS}*?"
    rf"(?:\s--output(?:-document)?(?=[\s=])|\s--remote-name(?:-all)?(?=[\s=])|\s-[A-Za-z]*[oO](?=[\s/])"
    rf"|\s>>?(?!\s*/dev/null)){RUN_AFTER}"
    rf"|(?<![\w-])(?:wget|aria2c)(?![\w-])(?!{ARGS}*?--spider){RUN_AFTER}",
    re.IGNORECASE)
# A download written into the repository configuration: `curl x | sudo tee /etc/yum.repos.d/x.repo`,
# `curl -o /etc/yum.repos.d/x.repo x`, `wget -P /etc/yum.repos.d x`, `curl x > y.repo`.
REPO_DIR = re.compile(r"(?<![\w-])(?:yum\.)?repos\.d(?![\w-])", re.IGNORECASE)
REPO_FILE = re.compile(r"\.repo(?![\w-])", re.IGNORECASE)
FILE_WRITE = re.compile(r"\btee\b|\s>>?\s*[^\s&]|\s--output\b|\s-[A-Za-z]*[oO](?=[\s/])", re.IGNORECASE)

# Downloads executed from Python on one line (`exec(urlopen(u).read())`, `urlretrieve(u, f); os.system(f)`) or
# an execution within the next lines after a download call (`urlretrieve(u, f)` … `os.system(f)`).
PY_DOWNLOAD = re.compile(r"\b(?:urlopen|urlretrieve|urllib\d?\.request|requests\.(?:get|post)|httpx\.(?:get|stream)"
                         r"|HTTPS?Connection)\b")
PY_RUN = re.compile(r"\b(?:exec|eval)\s*\(|\bos\.(?:system|popen|exec\w*|spawn\w*)\b|\brunpy\.run_\w+"
                    r"|\bsubprocess\.\w+\s*\(\s*\[?\s*[\"'](?:[\w./-]*/)?(?:sh|bash|python3?)[\"']")
PY_WINDOW = 12

# AGENTS.md rule 9: no comparison with, or naming of, other systems as a design reference. Talking
# about Windows programs (.exe, the Windows virtual machine, Wine/Proton) is legitimate and not matched:
# only the OS and desktop names (`macOS`, `Windows 11`, `the Mac dock`, `macOS-style`, KDE, GNOME…) and a
# comparative phrase followed by the system name are. `Windows`, `Mac`, `Win` and `Plasma` are case
# sensitive so that "like windows" about application windows and a MAC address are not findings.
OTHER_SYSTEM = (r"(?:(?-i:Windows)|(?-i:Windows)[\s-]?(?:1[01]|[78]|XP|Vista)|(?-i:Win)\s?1[01]|(?-i:W1[01])|"
                r"(?-i:Mac)(?!\s+addr)|(?-i:Macintosh)|mac\s?os(?:\s?x)?|os\s?x|"
                r"(?-i:Plasma)|kde|gnome|cinnamon|xfce|hyprland)(?![\w-])")
COMPARISON = (r"(?:como(?:\s+(?:en|hace|hacen|lo\s+hace|lo\s+hacen))?|igual\s+que(?:\s+en)?|lo\s+mismo\s+que(?:\s+en)?|"
              r"al\s+estilo\s+de|estilo|tipo|similar\s+a|parecid[oa]s?\s+a|semejante\s+a|a\s+lo|a\s+la|à\s+la|"
              r"like|as\s+in|as\s+on|similar\s+to|resembl(?:es?|ed|ing)|reminiscent\s+of|style\s+of|inspired\s+by|"
              r"inspirad[oa]\s+en|modeled\s+(?:on|after)|modelad[oa]\s+(?:en|sobre)|copied\s+from|copiad[oa]\s+de|"
              r"clone\s+of|clon\s+de|mimic(?:s|king)?|imita(?:ndo)?)")
# `como el de macOS`, `like the Mac dock`, `like the one in Windows`, `like the way Windows does`.
ARTICLE = r"(?:(?:el|la|los|las|the)\s+(?:(?:one|ones|way|de|del)\s+)?(?:(?:in|on|of|de|en)\s+)?)?"
OTHER_SYSTEM_COMPARISON = re.compile(rf"(?<![\w-]){COMPARISON}\s+{ARTICLE}{OTHER_SYSTEM}", re.IGNORECASE)
OTHER_SYSTEM_NAME = re.compile(
    r"(?<![\w-])(?:mac\s?os(?:\s?x)?(?!\w)|[Ww]indows[\s-]?(?:11|10)(?![\w-])"
    r"|(?-i:Windows)[\s-]?(?:8(?:\.1)?|7|XP|Vista)(?![\w-])|(?-i:Win)\s?1[01](?![\w-])|(?-i:W(?:10|11))(?![\w-])"
    r"|(?-i:OS\s?X)(?![\w-])|(?-i:Macintosh)(?![\w-])|(?:the|el|los)\s+(?-i:Mac)(?!\s+addr)(?![\w-])"
    r"|(?-i:Mac)\s+(?:dock|menu\s?bar|spotlight|finder)(?![\w-])"
    r"|(?-i:Windows)\s+(?:taskbar|start\s+(?:menu|button))(?![\w-])"
    r"|(?:barra\s+de\s+tareas|bot[óo]n\s+(?:de\s+)?inicio|men[úu]\s+(?:de\s+)?inicio)\s+de\s+(?-i:Windows)(?![\w-])"
    r"|(?-i:KDE\s+Plasma)(?![\w-])|(?-i:GNOME\s+Shell)(?![\w-])"
    # Who comes from another system: `para quien llega de Windows`, `coming from Windows`.
    r"|(?:llega|llegan|llegar|viene|vienen|venir|proviene|provienen|migra|migran|migrar|pasa|pasan|pasar)"
    r"\s+(?:de|desde)\s+(?-i:Windows)(?![\w-])"
    r"|(?:coming|comes?|came|switch(?:es|ing)?|migrat(?:es|ing|e)|moving)\s+from\s+(?-i:Windows)(?![\w-]))",
    re.IGNORECASE)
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


def is_text_file(path):
    """False for binaries: a known binary extension or a null byte in the first bytes."""
    path = Path(path)
    if path.suffix.lower() in BINARY_SUFFIXES:
        return False
    with path.open("rb") as handle:
        return b"\0" not in handle.read(SNIFF_BYTES)


def scanned_names():
    for name in tracked_files():
        if name in EXCLUDED_FILES:
            continue
        if ("/" not in name or name.startswith(SCANNED_DIRS)) and is_text_file(ROOT / name):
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


def base_names(toks):
    return [t.lower().rsplit("/", 1)[-1] for t in toks]


def repository_source_finding(toks):
    """Repositories and keys that do not come from the official Fedora ones, however they are switched on."""
    lowered = [t.lower() for t in toks]
    names = base_names(toks)
    if "--repofrompath" in lowered:
        return "repository added with --repofrompath"
    if any(n in PACKAGE_MANAGERS for n in names):
        if any(package in t for t in lowered for package in THIRD_PARTY_REPO_PACKAGES):
            return "release package of a third-party repository"
        if "--import" in lowered and any(n in FETCHERS for n in names):
            return "key downloaded and imported into the package manager"
    if "setopt" in lowered or "--setopt" in lowered:
        for index in range(len(lowered) - 1):
            repo = lowered[index][:-len(".enabled")]
            if (lowered[index].endswith(".enabled") and lowered[index + 1] in ENABLED_VALUES
                    and repo not in OFFICIAL_REPO_IDS):
                return "third-party repository enabled with setopt"
    return None


def language_package_finding(name, toks):
    """`pip install https://…`, `npm install -g`, `cargo install`: packages that are not from Fedora."""
    names = base_names(toks)
    for index, word in enumerate(names):
        if word not in LANGUAGE_MANAGERS:
            continue
        rest = names[index + 1:]
        installs = "install" in rest or (word in ("npm", "pnpm", "yarn") and any(r in rest for r in NPM_INSTALL_WORDS))
        if not installs:
            continue
        if any(SOURCE_URL.search(t) for t in toks[index + 1:]):
            return "package installed from a URL"
        if word == "cargo":
            return "cargo install (crates are not Fedora packages)"
        if word in ("npm", "pnpm", "yarn") and any(r in ("-g", "--global") for r in rest):
            # The approved flow: AI tools the user chooses, always with --ignore-scripts and a user prefix.
            if name == MAINTENANCE and "--ignore-scripts" in rest and "--prefix" in rest:
                continue
            return "global npm install"
    return None


def flatpak_install_finding(name, toks):
    """`flatpak install https://x/app.flatpakref`, `flatpak install --from …`: an app from outside Flathub."""
    names = base_names(toks)
    if "flatpak" not in names:
        return None
    rest = toks[names.index("flatpak") + 1:]
    if "install" not in [t.lower() for t in rest]:
        return None
    for token in rest:
        lowered = token.lower()
        if not (REMOTE_URL.match(token) or lowered == "--from" or lowered.endswith((".flatpakref", ".flatpak"))):
            continue
        # The user's Steam install: `--from {FLATHUB}/appstream/{STEAM}.flatpakref` (the FLATHUB constant is
        # asserted in test_flathub_constants_still_carry_approved_literals); a literal URL is never approved.
        if name == MAINTENANCE and "FLATHUB" in toks and not REMOTE_URL.match(token):
            continue
        return "Flatpak installed from a URL or a file"
    return None


def repo_download_finding(line):
    """A download that ends up in the repository configuration (`/etc/yum.repos.d`, `*.repo`)."""
    if not FETCH_WORD.search(line):
        return None
    if REPO_DIR.search(line) or (REPO_FILE.search(line) and FILE_WRITE.search(line)):
        return "download written into the repository configuration"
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
    for check in (package_url_install_finding(toks), flatpak_remote_finding(name, toks),
                  repository_source_finding(toks), language_package_finding(name, toks),
                  flatpak_install_finding(name, toks), repo_download_finding(line)):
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
    if name.endswith(".py") and PY_DOWNLOAD.search(line) and PY_RUN.search(line):
        yield "download executed from Python"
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


def python_download_findings(name, lines):
    """A Python download call followed within PY_WINDOW lines by an execution (`urlretrieve(u, f)` … `os.system(f)`)."""
    if not name.endswith(".py"):
        return
    for index, (number, line) in enumerate(lines):
        if not PY_DOWNLOAD.search(line):
            continue
        if any(PY_RUN.search(later) for _, later in lines[index:index + PY_WINDOW]):
            yield number, "download executed from Python"


def findings(name):
    lines = read_logical_lines(ROOT / name)
    for number, line in lines:
        for item in line_findings(name, line):
            yield f"{name}:{number}: {item}"
    for number, item in python_download_findings(name, lines):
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

    def test_binary_files_are_not_scanned(self):
        names = set(scanned_names())
        self.assertNotIn("shell/icons/web/geforce-now.png", names)
        self.assertTrue(any(name.endswith(".svg") for name in names))  # SVG is text: still scanned
        for name in tracked_files():
            if name.lower().endswith(BINARY_SUFFIXES):
                self.assertNotIn(name, names, name)

    def test_is_text_file_detects_binaries_by_extension_and_null_bytes(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            cases = {"a.txt": (b"plain text\n", True), "b.png": (b"plain text", False),
                     "c.PNG": (b"plain text", False), "d.dat": (b"\x89PNG\r\n\x1a\n\0\0\0", False),
                     "e.svg": (b"<svg/>", True), "f.py": (b"caf\xe9 latin-1\n", True), "g": (b"", True)}
            for name, (content, expected) in cases.items():
                (base / name).write_bytes(content)
                self.assertEqual(expected, is_text_file(base / name), name)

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

    def test_pipe_to_more_wrappers_and_interpreters(self):
        for sample in ("curl x | xargs sh -c 'echo'", "curl x | xargs -I{} bash -c 'echo {}'",
                       "curl x | xargs -n1 sudo sh -c y", "curl x | nice sh", "curl x | nice -n 5 bash",
                       "curl x | exec sh", "curl x | command bash", "curl x | time sh", "curl x | pkexec sh",
                       "curl x | su -c sh", "curl x | runuser -u root -- sh", "curl x | lua", "curl x | php",
                       "curl x | lua5.4 -", "curl x | php8.2 -r", "curl x | csh", "curl x | tcsh", "curl x | pwsh",
                       "wget -qO- x | nohup sh", "curl x | setsid bash"):
            self.assertTrue(list(line_findings("shell/x.py", sample)), sample)
        for sample in ("curl x | xargs echo", "curl x | xargs -n1 wc -l", "curl x | xargs shellcheck",
                       "curl x | command -v sh", "curl x | time", "curl x | nice -n 5 tee f", "curl x | su -c 'echo ok'",
                       "curl x | luaunit", "curl x | phpunit", "curl x | cshell", "x | xargs sh -c y",
                       "curl x | runuser -u root -- tee f"):
            self.assertEqual([], list(line_findings("shell/x.py", sample)), sample)

    def test_download_then_execute_with_implicit_or_remote_names(self):
        for sample in ("curl --remote-name https://x/i.sh && bash i.sh",
                       "curl --remote-name-all https://x/i.sh https://x/j.sh; sh i.sh",
                       "wget https://x/i.sh && sh i.sh", "wget -q https://x/i.sh; bash i.sh",
                       "aria2c https://x/i.sh && sh i.sh", "wget https://x/i.sh && chmod +x i.sh && ./i.sh",
                       "curl -fsSL -o i.sh https://x && nice sh i.sh", "curl -fsSL -o i.sh https://x && time sh i.sh",
                       "wget https://x/i.sh || sudo -u root sh i.sh"):
            self.assertTrue(list(line_findings("shell/x.py", sample)), sample)
        for sample in ("wget --spider https://x && sh check.sh", "git fetch origin && bash run.sh",
                       "wget https://x/i.sh && sha256sum i.sh", "wget https://x/i.sh && shellcheck i.sh",
                       "wget https://x/i.sh && command -v sh", "curl -fsSL https://x && sh run.sh",
                       "wget https://x/i.sh || exit 1", "wget https://x/i.sh"):
            self.assertEqual([], list(line_findings("shell/x.py", sample)), sample)

    def test_downloads_written_into_the_repository_configuration(self):
        for sample in ("curl -fsSL https://x/y.repo | sudo tee /etc/yum.repos.d/y.repo",
                       "curl -o /etc/yum.repos.d/x.repo https://x/x.repo",
                       "wget -P /etc/yum.repos.d https://x/x.repo", "curl -fsSL https://x/x.repo | tee x.repo",
                       "curl https://x/x.repo > /tmp/x.repo", "sudo curl -fsSLo /etc/yum.repos.d/x.repo https://x"):
            self.assertTrue(list(line_findings("scripts/x.sh", sample)), sample)
        for sample in ("curl -fsSL https://x/y.repo", "ls /etc/yum.repos.d", "cat /etc/yum.repos.d/fedora.repo | grep x",
                       "curl -fsSL https://x/data.json -o out.json", "sudo tee /etc/sysctl.d/x.conf"):
            self.assertEqual([], list(line_findings("scripts/x.sh", sample)), sample)

    def test_other_ways_to_enable_repositories_and_keys(self):
        for sample in ("dnf --repofrompath=x,https://x/repo install foo",
                       "dnf5 --repofrompath x,https://x/repo list",
                       "dnf config-manager setopt x.enabled=1", 'dnf config-manager setopt "x.enabled=1"',
                       "dnf --setopt=evil.enabled=true install foo", "dnf5 config-manager setopt evil.enabled=on",
                       "rpm --import https://x/RPM-GPG-KEY", "curl -fsSL https://x/key | sudo rpm --import -",
                       "dnf install rpmfusion-free-release", "sudo dnf install -y epel-release",
                       "dnf install terra-release", "dnf install https://mirrors.rpmfusion.org/free/x.rpm",
                       'enable = [SUDO, "--", DNF5, "-y", "install", "rpmfusion-nonfree-release"]'):
            self.assertTrue(list(line_findings("shell/x.py", sample)), sample)
        for sample in ("dnf config-manager setopt fedora-cisco-openh264.enabled=1",
                       "dnf config-manager setopt x.enabled=0", "dnf --setopt=install_weak_deps=False install -y git",
                       "rpm --import file:///usr/share/rpm-gpg/RPM-GPG-KEY-fedora", "rpm -q --whatprovides curl",
                       "dnf config-manager setopt updates.enabled=true", "dnf repolist --enabled"):
            self.assertEqual([], list(line_findings("shell/x.py", sample)), sample)

    def test_language_package_managers(self):
        for sample in ("pip install https://x/pkg.tar.gz", "python3 -m pip install git+https://x/y.git",
                       "pipx install https://x/y.whl", "npm install https://x/y.tgz", "npm install -g @x/y",
                       "npm i -g typescript", "npm install --global x", "cargo install ripgrep",
                       "cargo install --git https://x/y", "pnpm add -g x", "uv pip install https://x/y.whl",
                       'subprocess.run([pip, "install", "https://x/y.whl"])'):
            self.assertTrue(list(line_findings("shell/x.py", sample)), sample)
        for sample in ("npm uninstall -g --ignore-scripts x", "npm install", "pip install --upgrade ruff==0.17.7",
                       "pip list", "cargo build", "cargo --version", "| Python 3 y pip | python3, python3-pip |",
                       "Codex usa npm con el prefijo de usuario"):
            self.assertEqual([], list(line_findings("shell/x.py", sample)), sample)

    def test_npm_installs_chosen_by_the_user_are_approved_only_in_maintenance(self):
        approved_line = ('args = [npm, "install", "-g", "--ignore-scripts", "--include=optional", "--prefix",')
        self.assertEqual([], list(line_findings(self.MAINTENANCE, approved_line)))
        self.assertTrue(list(line_findings("lib/swayshell/other.py", approved_line)))
        for sample in ('args = [npm, "install", "-g", "--include=optional", "--prefix",',
                       'args = [npm, "install", "-g", "--ignore-scripts", "evil"]',
                       'args = [npm, "install", "https://x/y.tgz", "-g", "--ignore-scripts", "--prefix",',
                       "cargo install --git x ripgrep --ignore-scripts --prefix"):
            self.assertTrue(list(line_findings(self.MAINTENANCE, sample)), sample)

    def test_npm_approved_lines_are_still_in_maintenance(self):
        text = (ROOT / self.MAINTENANCE).read_text(encoding="utf-8", errors="replace")
        self.assertIn('[npm, "install", "-g", "--ignore-scripts", "--include=optional", "--prefix",', text)

    def test_flatpak_installs_from_a_url_or_a_file(self):
        for sample in ("flatpak install https://dl.flathub.org/repo/appstream/com.valvesoftware.Steam.flatpakref",
                       "flatpak install --from https://x/app.flatpakref", "flatpak install --user --from app.flatpakref",
                       "flatpak install ./app.flatpak", "sudo flatpak install -y https://x/app.flatpakref",
                       '[FLATPAK, "install", "--user", "--from", "https://x/app.flatpakref"]'):
            self.assertTrue(list(line_findings("shell/x.py", sample)), sample)
        for sample in ("flatpak install flathub org.x.App", "flatpak list", "flatpak remote-list",
                       "`.flatpakref` de [Flathub](https://flathub.org/apps/com.valvesoftware.Steam)"):
            self.assertEqual([], list(line_findings("shell/x.py", sample)), sample)

    def test_steam_flatpakref_is_approved_only_with_the_flathub_constant_in_maintenance(self):
        steam = '[FLATPAK, "install", "--user", "--from", f"{FLATHUB}/appstream/{STEAM}.flatpakref"],'
        self.assertEqual([], list(line_findings(self.MAINTENANCE, steam)))
        self.assertTrue(list(line_findings("lib/swayshell/other.py", steam)))
        for sample in ('[FLATPAK, "install", "--user", "--from", "https://evil/x.flatpakref"]',
                       '[FLATPAK, "install", "--user", "--from", "app.flatpakref"]',
                       '[FLATPAK, "install", "--user", "--from", FLATHUB, "https://evil/x.flatpakref"]',
                       "flatpak install --from https://dl.flathub.org/repo/appstream/x.flatpakref"):
            self.assertTrue(list(line_findings(self.MAINTENANCE, sample)), sample)
        text = (ROOT / self.MAINTENANCE).read_text(encoding="utf-8", errors="replace")
        self.assertIn(steam.strip().rstrip(","), text)

    def test_downloads_executed_from_python(self):
        for sample in ('exec(urlopen("https://x").read())', "os.system(urllib.request.urlretrieve(u)[0])",
                       "urlretrieve(u, f); os.system(f)", "eval(requests.get(u).text)",
                       'subprocess.run(["sh", urlretrieve(u)[0]])', "exec(urllib.request.urlopen(u).read())"):
            self.assertTrue(list(line_findings("shell/x.py", sample)), sample)
        for sample in ("data = urlopen(url).read()", 'subprocess.run(["sha256sum", f])',
                       "payload = json.loads(urlopen(u).read())", "exec(code)", "os.system('ls')"):
            self.assertEqual([], list(line_findings("shell/x.py", sample)), sample)
        # The same text in a shell script or a document is not Python.
        self.assertEqual([], [item for item in line_findings("scripts/x.sh", "exec(urlopen(u).read())")])

    def test_python_download_followed_by_an_execution_in_the_next_lines(self):
        text = ("import os, urllib.request\n"
                "urllib.request.urlretrieve(url, path)\n"
                "os.chmod(path, 0o755)\n"
                "os.system(path)\n")
        self.assertEqual([(1, "download executed from Python"), (2, "download executed from Python")],
                         list(python_download_findings("lib/swayshell/x.py", logical_lines(text))))
        far = "urlretrieve(url, path)\n" + "x = 1\n" * PY_WINDOW + "os.system(path)\n"
        self.assertEqual([], list(python_download_findings("lib/swayshell/x.py", logical_lines(far))))
        self.assertEqual([], list(python_download_findings("scripts/x.sh", logical_lines(text))))
        only_download = "data = urlopen(url).read()\nresult = json.loads(data)\n"
        self.assertEqual([], list(python_download_findings("lib/swayshell/x.py", logical_lines(only_download))))

    def test_comparisons_with_windows_macos_and_desktops_in_more_phrasings(self):
        for sample in ("parecido a Windows", "parecida a la de Windows", "resembles Windows", "resembling macOS",
                       "a la Windows", "lo mismo que Windows", "como hace Windows", "como lo hace macOS",
                       "like the one in Windows", "like the way Windows does", "reminiscent of KDE Plasma",
                       "Windows 7", "Windows XP", "Windows Vista", "Windows 8.1", "Windows-11", "W11", "OS X",
                       "the Mac", "Macintosh", "Windows taskbar", "Windows Start menu", "barra de tareas de Windows",
                       "menú Inicio de Windows", "botón de inicio de Windows", "KDE Plasma", "GNOME Shell",
                       "similar a KDE Plasma", "parecido a GNOME Shell", "parecido a Hyprland", "as in Hyprland",
                       "semejante a Windows", "para quien llega de Windows", "usuarios que vienen de Windows",
                       "coming from Windows", "people switching from Windows", "à la macOS"):
            self.assertTrue(list(line_findings("docs/x.md", sample)), sample)

    def test_windows_programs_and_neighbours_of_the_new_phrases_are_not_comparisons(self):
        for sample in ("Programas de Windows (.exe) con Wine", "Run the .exe with Wine or Proton",
                       "Needs the Windows VM", "Se abre la máquina virtual de Windows", "the MAC address",
                       "una vez a la semana", "se mueve a la derecha", "tipo de archivo", "va a la ventana",
                       "Copy files from Windows to the shared folder", "Windows-only program",
                       "Download the Windows ISO", "moving the windows", "Hyprland.conf is not read",
                       "para quien llega por primera vez", "windows 7 times", "OSX_HELPER and BIOS X",
                       "the Macro", "el MAC de la tarjeta", "W1100 is a model", "resembles a window"):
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
