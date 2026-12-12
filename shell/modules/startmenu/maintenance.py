"""Probe maintenance actions and run the selected action from an unprivileged terminal."""

from contextlib import contextmanager
import configparser
import grp
import hashlib
import json
import os
from pathlib import Path
import platform
import pwd
import re
import shlex
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "lib"))
from swayshell import shell_update
from swayshell.i18n import confirm, t, using_language
from swayshell.system_information import show_system_information


SUDO = "/usr/bin/sudo"
TIMEDATECTL = "/usr/bin/timedatectl"
FWUPDMGR = "/usr/bin/fwupdmgr"
SYSTEMCTL = "/usr/bin/systemctl"
NOTIFY = "/usr/bin/notify-send"
DNF = "/usr/bin/dnf"
DNF5 = "/usr/bin/dnf5"
RPM = "/usr/bin/rpm"
PACMAN = "/usr/bin/pacman"
PACMAN_CONF = "/usr/bin/pacman-conf"
FZF = "/usr/bin/fzf"
LSPCI = "/usr/bin/lspci"
FOOT = "/usr/bin/foot"
BTOP = "/usr/bin/btop"
SYSTEMD_RUN = "/usr/bin/systemd-run"
ENV = "/usr/bin/env"
FLATPAK = "/usr/bin/flatpak"
THUNAR = "/usr/bin/thunar"
CURL = "/usr/bin/curl"
BASH = "/usr/bin/bash"
AUR_HELPERS = ("/usr/bin/paru", "/usr/bin/yay")
WEB_BROWSERS = ("/usr/bin/chromium", "/usr/bin/chromium-browser", "/usr/bin/google-chrome-stable",
                "/usr/bin/google-chrome", "/usr/bin/google-chrome-beta", "/usr/bin/google-chrome-unstable",
                "/usr/bin/brave-browser", "/usr/bin/brave", "/usr/bin/brave-browser-stable",
                "/usr/bin/brave-browser-beta", "/usr/bin/brave-browser-nightly")
UMU = "/usr/bin/umu-run"
FASTFETCH = "/usr/bin/fastfetch"
DNF_OPTIONS = ("--no-plugins",)
FEDORA_REPO_HEADER = re.compile(r'^======== "([^"\n]+)" repository configuration: ========$', re.MULTILINE)
REPO_ID = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.:-]*")
FEDORA_METALINK = re.compile(
    r"https://mirrors\.fedoraproject\.org/metalink\?"
    r"repo=(?:rawhide|fedora(?:-cisco-openh264)?-\d+|updates-(?:released|testing)-f\d+)&arch=[a-z0-9_]+"
)
ARCH_STABLE_REPOS = {"core", "extra", "multilib"}
ARCH_REPOS = ARCH_STABLE_REPOS | {f"{repo}-testing" for repo in ARCH_STABLE_REPOS}
ARCH_REQUIRED_SIGLEVEL = {"SigLevel = PackageRequired", "SigLevel = DatabaseRequired"}
ARCH_SIGLEVEL = ARCH_REQUIRED_SIGLEVEL | {
    f"SigLevel = {scope}{trust}"
    for scope in ("Package", "Database")
    for trust in ("TrustedOnly", "TrustAll")
}
ZONE_NAME = re.compile(r"[A-Za-z0-9_+][A-Za-z0-9_+-]*(?:/[A-Za-z0-9_+][A-Za-z0-9_+-]*)*")
PCI_ID = re.compile(r" \[([0-9a-f]{4})\]$", re.IGNORECASE)
PACKAGE_NAME = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.+-]{0,254}")
FEDORA_KERNEL = re.compile(r"kernel(?:-.*)?")
ARCH_KERNEL = re.compile(r"linux(?:-(?:lts|zen|hardened|rt|rt-lts))?(?:-headers|-docs)?")
ARCH_REMOVAL_PROTECTED = re.compile(
    r"linux(?!-(?:firmware(?:-.*)?|api-headers|tools|wifi-hotspot|enable-ir-emitter)$)(?:-.*)?"
    r"|dkms|.*-dkms(?:-.*)?"
)
STEAM = "com.valvesoftware.Steam"
FLATHUB = "https://dl.flathub.org/repo"
FLATPAK_SCOPES = ("--user", "--system")
FLATPAK_INSTALLATION = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,79}")
FLATPAK_REF = re.compile(
    r"app/(?:[a-zA-Z_][a-zA-Z0-9_]*\.){2,}[a-zA-Z_][a-zA-Z0-9_-]*/[a-zA-Z0-9_]+/[a-zA-Z0-9_][a-zA-Z0-9_.-]*"
)
WEB_URL = re.compile(r"https://(?:[a-zA-Z0-9._~:/?#\[\]!&'()*+,;=@-]|%[a-fA-F0-9]{2})+")
HOST_LABEL = re.compile(r"[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?")
WEB_MARKER = "X-Swayshell-WebApp"
WEB_ID = re.compile(r"io\.github\.swayshell\.WebApp\.app[a-f0-9]{32}\.desktop")
MESSAGING = (
    ("Telegram", "org.telegram.desktop"),
    ("Signal", "org.signal.Signal"),
    ("Element", "im.riot.Riot"),
    ("WhatsApp", "https://web.whatsapp.com"),
)
CATALOG_ACTIONS = {
    "install-aur", "install-flatpak", "remove-flatpak", "install-web-apps", "remove-web-apps",
    "install-messaging", "remove-messaging",
}
PACKAGE_ACTIONS = {"install", "remove", "install-packages", "remove-user-packages", "remove-all-packages"}
GAMING_ACTIONS = ("steam", "lutris", "run-exe", "proton-ge")
# umu-launcher is not a menu entry any more; the catalog only reports whether it can be installed
# so that "Programa de Windows" can offer to install it.
GAMING_CATALOG = ("steam", "lutris", "umu-launcher", "run-exe", "proton-ge")
COMPONENTS = {
    "flatpak": (FLATPAK, "Flatpak", ("flatpak",)),
    "thunar": (THUNAR, "Thunar", ("Thunar", "gvfs", "papirus-icon-theme")),
    "btop": (BTOP, "btop", ("btop",)),
    "fastfetch": (FASTFETCH, "fastfetch", ("fastfetch",)),
    "umu-launcher": (UMU, "umu-launcher", ("umu-launcher",)),
    "fzf": (FZF, "fzf", ("fzf",)),
    "chromium": (WEB_BROWSERS[0], "Chromium", ("chromium",)),
    "fwupd": (FWUPDMGR, "fwupd", ("fwupd",)),
}
AI_TOOLS = {
    "antigravity": ("agy", "script", "https://antigravity.google/cli/install.sh"),
    "claude": ("claude", "script", "https://claude.ai/install.sh"),
    "grok": ("grok", "script", "https://x.ai/cli/install.sh"),
    "codex": ("codex", "npm", "@openai/codex"),
    "hermes": ("hermes", "script", "https://raw.githubusercontent.com/NousResearch/hermes-agent/main/scripts/install.sh"),
    "chatgpt": ("chatgpt", "rpm", "https://persistent.oaistatic.com/codex-app-prod/linux/rpm/latest"),
}
CHATGPT_ARCHITECTURES = {"x86_64", "aarch64"}
CHATGPT_RPM_MAX_BYTES = 512 * 1024 * 1024
ACTIONS = {
    "install-component": "startmenu.install",
    "install-ai": "startmenu.ai",
    "add-flathub": "startmenu.add_flathub",
    "shell-update": "startmenu.update_shell",
    "system-upgrade": "startmenu.update_system",
    "timezone": "startmenu.timezone",
    "mesa": "startmenu.mesa",
    "firmware": "startmenu.firmware",
    "task-manager": "startmenu.task_manager",
    "system-information": "startmenu.information",
    **{name: f"startmenu.game_{name.replace('-', '_')}" for name in GAMING_ACTIONS},
    **{action: f"startmenu.{action.split('-')[0]}" for action in PACKAGE_ACTIONS | CATALOG_ACTIONS},
}


def available(path):
    return os.path.isfile(path) and os.access(path, os.X_OK)


def probe(*args, timeout=2, accepted_exit_codes=(0,), no_matches=None, error_key=None):
    try:
        result = subprocess.run(  # noqa: S603 - absolute executables and fixed probe arguments
            args, check=False, timeout=timeout, capture_output=True, text=True, errors="replace",
            env={**os.environ, "LC_ALL": "C"}, stdin=subprocess.DEVNULL,
        )
    except (OSError, subprocess.SubprocessError) as error:
        if error_key:
            raise CatalogError(error_key) from error
    else:
        if result.returncode in accepted_exit_codes:
            return result.stdout
        if result.returncode == no_matches and not result.stderr:
            return ""
        if error_key:
            raise CatalogError(error_key)
    return ""


def parse_zones(output):
    return list(dict.fromkeys(zone for zone in output.split("\n") if ZONE_NAME.fullmatch(zone)))


def parse_gpus(output):
    gpus = []
    for line in output.splitlines():
        try:
            fields = shlex.split(line)
        except ValueError:
            continue
        if len(fields) < 4:
            continue
        category, vendor, device = fields[1:4]
        pci_class = PCI_ID.search(category)
        vendor_id = PCI_ID.search(vendor)
        if pci_class and pci_class[1].startswith("03") and vendor_id:
            name = f"{PCI_ID.sub('', vendor)} {PCI_ID.sub('', device)}"
            gpus.append((vendor_id[1].lower(), name))
    return gpus


def fedora_repositories(executable):
    # Read DNF5's effective configuration without fetching metadata or relying on repo IDs.
    output = probe(executable, *DNF_OPTIONS, "--dump-repo-config=*", "repo", "list", "--json", timeout=5)
    sections = FEDORA_REPO_HEADER.split(output)
    return {
        name: dict(line.split(" = ", 1) for line in section.splitlines() if " = " in line)
        for name, section in zip(sections[1::2], sections[2::2], strict=True)
    }


def official_fedora_repo(config):
    return (config.get("enabled") == "1" and config.get("pkg_gpgcheck", config.get("gpgcheck")) == "1"
            and config.get("sslverify") == "1"
            and not config.get("baseurl") and not config.get("mirrorlist")
            and FEDORA_METALINK.fullmatch(config.get("metalink", "")) is not None)


def fedora_manager():
    enabled = [config for config in fedora_repositories(DNF).values() if config.get("enabled") != "0"]
    if not enabled:
        return ""
    if all(map(official_fedora_repo, enabled)):
        return "fedora"
    return "fedora-external"


def arch_manager(*, stable=False):
    repos = set(probe(PACMAN_CONF, "--repo-list").split())
    if not repos:
        return ""
    if not ({"core", "extra"} <= repos <= (ARCH_STABLE_REPOS if stable else ARCH_REPOS)):
        return "arch-external"
    # pacman-conf resolves Includes and reports package and database signature levels separately.
    policy = probe(PACMAN_CONF, "--verbose", "SigLevel", "XferCommand")
    global_settings = {line.rstrip() for line in policy.splitlines()}
    if not ARCH_REQUIRED_SIGLEVEL <= global_settings <= ARCH_SIGLEVEL | {"XferCommand ="}:
        return "arch-external"
    for repo in sorted(repos):
        settings = set(probe(PACMAN_CONF, "--repo", repo, "--verbose", "Server", "CacheServer", "SigLevel").splitlines())
        # A repository without SigLevel output inherits the global policy.
        signatures = {line for line in settings if line.startswith("SigLevel = ")}
        if signatures and not ARCH_REQUIRED_SIGLEVEL <= signatures <= ARCH_SIGLEVEL:
            return "arch-external"
        sources = settings - signatures
        official = f"https://geo.mirror.pkgbuild.com/{repo}/os/x86_64"
        if not sources or any(line.rstrip("/") != f"Server = {official}" for line in sources):
            return "arch-external"
    return "arch"


def distribution():
    try:
        os_info = platform.freedesktop_os_release()
    except OSError:
        return ""
    os_id = os_info.get("ID", "")
    if os_id == "fedora":
        return "fedora"
    if os_id == "arch" or "arch" in os_info.get("ID_LIKE", "").split():
        return "arch"
    return ""


def manager():
    system = distribution()
    if system == "fedora" and available(DNF):
        return fedora_manager()
    if system == "arch" and available(PACMAN):
        return arch_manager()
    return ""


def installed_checkout():
    config = Path(os.environ.get("XDG_CONFIG_HOME", ""))
    app = (config if config.is_absolute() else Path.home() / ".config") / "swayshell/app"
    return app if app.exists() or app.is_symlink() else Path(__file__).resolve().parents[3]


def capabilities():
    package_manager = manager()
    gpus = parse_gpus(probe(LSPCI, "-mm", "-nn"))
    mesa = package_manager in {"fedora", "arch"} and any(vendor in {"1002", "8086"} for vendor, _ in gpus)
    foot = all(map(available, (FOOT, SYSTEMD_RUN)))
    return {
        "distribution": distribution(),
        "manager": package_manager,
        "upgrade_reason": {"arch-external": "startmenu.arch_external",
                           "fedora-external": "startmenu.fedora_external"}.get(package_manager, ""),
        "gpus": [name for _, name in gpus],
        "mesa": mesa,
        "mesa_installed": mesa and package_manager == "fedora" and bool(probe(RPM, "-q", "mesa-dri-drivers")),
        "firmware": available(FWUPDMGR),
        "zones": parse_zones(probe(TIMEDATECTL, "--no-pager", "list-timezones", timeout=8)),
        "foot": foot,
        "terminal": foot and available(SUDO),
        "btop": bool(task_manager_binary()),
        "fastfetch": available(FASTFETCH),
        "shell_update": shell_update.available(installed_checkout()),
        "fzf": available(FZF),
        "native_packages": package_context(False) is not None,
        "aur": bool(aur_helper()),
        "flathub": bool(flathub_scope()),
        "flatpak": available(FLATPAK),
        "thunar": available(THUNAR),
        "files_launch": available(SYSTEMD_RUN),
        "component_install": foot and available(SUDO) and dnf_install_context() is not None,
        "ai": {name: ai_status(name) for name in AI_TOOLS},
        "web_browser": bool(web_browser()),
    }


def command(action, value, caps):
    if action == "timezone":
        if ZONE_NAME.fullmatch(value) and value in caps["zones"]:
            return [SUDO, "--", TIMEDATECTL, "set-timezone", value]
        return None
    if value:
        return None
    if action == "firmware" and caps.get("firmware"):
        return [SUDO, "--", FWUPDMGR, "update"]

    manager = caps.get("manager")
    if action == "system-upgrade":
        if manager == "fedora":
            return [SUDO, "--", DNF, *DNF_OPTIONS, "upgrade"]
        if manager == "arch":
            return [SUDO, "--", PACMAN, "-Syu"]
    if action == "mesa" and caps.get("mesa"):
        if manager == "fedora":
            operation = "upgrade" if caps.get("mesa_installed") else "install"
            return [SUDO, "--", DNF, *DNF_OPTIONS, operation, "mesa-dri-drivers"]
        if manager == "arch":
            return [SUDO, "--", PACMAN, "-Syu", "extra/mesa"]
    return None


def package_context(installing):
    system = distribution()
    if system == "fedora" and available(DNF5):
        if not installing:
            return DNF5, ()
        repos = tuple(sorted(name for name, config in fedora_repositories(DNF5).items()
                             if REPO_ID.fullmatch(name) and official_fedora_repo(config)
                             and not re.search(r"repo=(?:rawhide|updates-testing-)", config["metalink"])))
        if repos:
            return DNF5, repos
    if system == "arch" and available(PACMAN):
        if not installing:
            return PACMAN, ()
        if arch_manager(stable=True) == "arch":
            repos = tuple(sorted(set(probe(PACMAN_CONF, "--repo-list").split())))
            if {"core", "extra"} <= set(repos) <= ARCH_STABLE_REPOS:
                return PACMAN, repos
    return None


def dnf_install_context():
    context = package_context(True)
    return context if context and context[0] == DNF5 else None


def component_command(component):
    binary, _, packages = COMPONENTS[component]
    if component == "btop":
        installed = bool(task_manager_binary())
    elif component == "chromium":
        installed = bool(web_browser())
    else:
        installed = available(binary)
    if not installed and available(SUDO) and (context := dnf_install_context()):
        return package_command(context, True, packages, packages, assume_yes=True)
    return None


def valid_package(name, backend, installing):
    if not isinstance(name, str) or not PACKAGE_NAME.fullmatch(name):
        return False
    if backend == DNF5:
        # DNF also accepts local RPM filenames as install targets.
        return not name.lower().endswith(".rpm") and not FEDORA_KERNEL.fullmatch(name)
    protected = ARCH_KERNEL if installing else ARCH_REMOVAL_PROTECTED
    return not protected.fullmatch(name)


def query_commands(context, installing, *, user_only=False):
    backend, repos = context
    if backend == DNF5:
        scope = f"--repo={','.join(repos)}" if installing else "--disable-repo=*"
        base = (DNF5, *DNF_OPTIONS, scope)
        status = "--available" if installing else "--installed"
        listing = (*base, "--color=never", "list", status)
        if user_only:
            listing = (*base, "--color=never", "repoquery", "--userinstalled", "--queryformat=%{name}\\n")
        return listing, (*base, "info", status, "--")
    if installing:
        return (PACMAN, "-Slq", *repos), (PACMAN, "-Si", "--")
    return (PACMAN, "-Qeq" if user_only else "-Qq"), (PACMAN, "-Qi", "--")


def package_names(context, installing, targets=(), *, user_only=False):
    listing, _ = query_commands(context, installing, user_only=user_only)
    backend = context[0]
    if backend == DNF5 and not user_only:
        if targets:
            listing += ("--", *targets)
        rows = (line.split() for line in probe(*listing, timeout=90).splitlines())
        # DNF5 list outputs NAME.ARCH, version and repository in the C locale.
        names = (fields[0].rpartition(".")[0] for fields in rows
                 if len(fields) == 3 and (not installing or fields[2] in context[1]))
    else:
        names = probe(*listing, timeout=15).splitlines()
    names = set(names) - {""}
    if not installing and not targets:
        omitted = sum(not PACKAGE_NAME.fullmatch(name) for name in names)
        if omitted:
            print(t("startmenu.packages_omitted", count=omitted), flush=True)
    return {name for name in names if valid_package(name, backend, installing)}


class ArchRemovalPreviewError(Exception):
    """Pacman could not produce a removal transaction to validate."""


def package_command(context, installing, targets, names, *, assume_yes=False):
    backend, repos = context
    if not targets or any(not valid_package(name, backend, installing) or name not in names for name in targets):
        return None
    if backend == DNF5:
        scope = f"--repo={','.join(repos)}" if installing else "--disable-repo=*"
        operation = "install" if installing else "remove"
        base = (DNF5, *DNF_OPTIONS, scope)
        if not installing:
            # Leave kernel packages visible in the transaction printed by --assumeno.
            output = probe(*base, "--color=never", "remove", "--assumeno", "--", *targets,
                           timeout=15, accepted_exit_codes=(0, 1))
            table, summary, _ = output.partition("\nTransaction Summary:\n")
            rows = (line.split(None, 1) for line in table.splitlines())
            transaction = {fields[0] for fields in rows if len(fields) == 2}
            if (not summary or not transaction.issuperset(targets)
                    or any(FEDORA_KERNEL.fullmatch(name) for name in transaction)):
                return None
        consent = ("--assumeyes",) if assume_yes else ()
        return [SUDO, "--", *base, "--exclude=kernel,kernel-*", *consent, operation, "--", *targets]
    operation = "-S" if installing else "-Rns"
    # Include dependent packages in the kernel check, in particular for recursive removals.
    # Pacman forbids --nosave with --print. --nosave only controls .pacsave files.
    dry_run = "-S" if installing else "-Rs"
    transaction = set(probe(PACMAN, dry_run, "--print", "--print-format", "%n", "--", *targets,
                            timeout=15).splitlines())
    if not transaction and not installing:
        raise ArchRemovalPreviewError
    if (not transaction or (not installing and not transaction.issuperset(targets))
            or any(not valid_package(name, PACMAN, installing) for name in transaction)):
        return None
    return [SUDO, "--", PACMAN, operation, "--", *targets]


def pick_rows(args, rows):
    selection = subprocess.run(  # noqa: S603 - absolute fzf executable and fixed options
        [FZF, *args], input="\n".join(rows) + "\n", stdout=subprocess.PIPE,
        text=True, env=picker_environment(), check=False,
    )
    if selection.returncode not in {0, 1, 130}:
        raise CatalogError("startmenu.maintenance_exec_failed")
    return list(dict.fromkeys(selection.stdout.splitlines())) if selection.returncode == 0 else []


def picker_environment():
    return {key: value for key, value in os.environ.items() if not key.startswith("FZF_DEFAULT_")}


def select_executable():
    if not available(FZF):
        raise CatalogError("startmenu.fzf_missing")
    result = subprocess.run(  # noqa: S603 - absolute fzf executable and fixed picker options
        [FZF, "--walker=file,hidden", "--query=.exe$", "-i", "--print0", "--header", t("startmenu.exe_path")],
        cwd=Path.home(), stdout=subprocess.PIPE, text=True, env=picker_environment(), check=False,
    )
    if result.returncode not in {0, 1, 130}:
        raise CatalogError("startmenu.maintenance_exec_failed")
    return Path.home() / result.stdout[:-1] if result.returncode == 0 and result.stdout.endswith("\0") else None


def select_packages(context, installing, names):
    _, preview = query_commands(context, installing)
    # fzf passes one quoted preview string. GNU env splits it into argv without a shell.
    args = ["--multi", f"--with-shell={ENV} -S", "--preview", shlex.join(preview) + " {}",
            "--preview-window=right,60%,wrap", "--header", t("startmenu.package_picker")]
    if not installing:
        # Keep removal results in the input's alphabetical order even when filtering.
        args.append("--no-sort")
    ordered = sorted(names, key=lambda name: (name.casefold(), name))
    return pick_rows(args, ordered)


def execute_packages(action):
    if not available(FZF):
        print(t("startmenu.fzf_missing"))
        return 1
    installing = action in {"install", "install-packages"}
    query_options = {"user_only": True} if action in {"remove", "remove-user-packages"} else {}
    context = package_context(installing)
    if not context:
        print(t("startmenu.official_packages_unavailable" if installing else "startmenu.packages_unavailable"))
        return 1
    if not available(SUDO):
        print(t("startmenu.terminal_missing"))
        return 1
    names = package_names(context, installing, **query_options)
    if not names:
        print(t("startmenu.packages_unavailable"))
        return 1
    targets = select_packages(context, installing, names)
    if not targets:
        return None
    args = package_command(context, installing, targets, names)

    def recheck():
        if package_context(installing) != context:
            return None
        return package_command(context, installing, targets, package_names(context, installing, targets, **query_options))

    source = ("startmenu.source_installed" if not installing else
              "startmenu.source_fedora" if context[0] == DNF5 else "startmenu.source_arch")
    return confirm_command(args, t(ACTIONS[action]), source, recheck)


class CatalogError(Exception):
    """A catalog operation failed with a message key for the terminal."""


def aur_helper():
    if distribution() == "arch":
        return next((helper for helper in AUR_HELPERS if available(helper)), None)
    return None


def aur_catalog(query):
    helper = aur_helper()
    if not helper or not PACKAGE_NAME.fullmatch(query):
        return {}
    output = probe(helper, "-Ssq", "--aur", "--", query, timeout=30, no_matches=1,
                   error_key="startmenu.aur_query_failed")
    names = sorted(set(output.splitlines()))
    return {name: ([helper, "-S", "--aur", "--", name], "startmenu.source_aur")
            for name in names if valid_package(name, PACMAN, True)}


def flathub_scope(scopes=FLATPAK_SCOPES):
    if available(FLATPAK):
        for scope in scopes:
            remotes = probe(FLATPAK, "remotes", scope, "--columns=name,url").splitlines()
            if any(fields.split() in (["flathub", FLATHUB], ["flathub", FLATHUB + "/"]) for fields in remotes):
                return scope
    return None


def flatpak_catalog(installing):
    if not available(FLATPAK):
        return {}
    if installing:
        scope = flathub_scope()
        if not scope:
            return {}
        output = probe(FLATPAK, "remote-ls", scope, "--app", "--columns=ref", "--", "flathub", timeout=60,
                       error_key="startmenu.flathub_query_failed")
        rows = ((ref, scope.removeprefix("--")) for ref in output.splitlines())
    else:
        output = probe(FLATPAK, "list", "--app", "--columns=ref,installation", timeout=15)
        rows = (fields for row in output.splitlines() if len(fields := row.split()) == 2)
    catalog = {}
    for ref, installation in sorted({tuple(row) for row in rows}):
        if ref.count("/") == 2:
            ref = f"app/{ref}"  # The ref column may omit the app/ prefix.
        if (len(ref) > 512 or ".." in ref or not FLATPAK_REF.fullmatch(ref)
                or not FLATPAK_INSTALLATION.fullmatch(installation)):
            continue
        scope = f"--{installation}" if installation in {"user", "system"} else f"--installation={installation}"
        if installing:
            args = [FLATPAK, "install", scope, "--", "flathub", ref]
            source = "startmenu.source_flathub" if scope == "--user" else "startmenu.source_flathub_system"
        else:
            args = [FLATPAK, "uninstall", scope, "--", ref]
            source = "startmenu.source_flatpak_user" if scope == "--user" else "startmenu.source_flatpak_system"
        catalog[scope, ref] = (args, source)
    return catalog


def valid_web_url(url):
    if len(url) > 2048 or not WEB_URL.fullmatch(url):
        return False
    try:
        parsed = urlsplit(url)
        if not parsed.hostname or parsed.username is not None or parsed.port == 0 or parsed.netloc.endswith(":"):
            return False
    except ValueError:
        return False
    if parsed.netloc.startswith("["):
        # urlsplit validates the IPv6 address, but allows extra text after the closing bracket.
        suffix = parsed.netloc.partition("]")[2]
        return ":" in parsed.hostname and (not suffix or re.fullmatch(r":[0-9]+", suffix) is not None)
    host = parsed.hostname.removesuffix(".")
    return len(host) <= 253 and all(HOST_LABEL.fullmatch(label) for label in host.split("."))


def valid_web_name(name):
    return (0 < len(name) <= 80 and name == name.strip() and any(char.isalnum() for char in name)
            and all(char.isalnum() or char in " .,!&'()+_-" for char in name))


def web_browser():
    return next((browser for browser in WEB_BROWSERS if available(browser)), None)


def web_app_id(url):
    return f"io.github.swayshell.WebApp.app{hashlib.sha256(url.encode()).hexdigest()[:32]}.desktop"


def web_app_directory():
    xdg = Path(os.environ.get("XDG_DATA_HOME", ""))
    return (xdg if xdg.is_absolute() else Path.home() / ".local/share") / "applications"


def private_primary_group(gid, uid):
    if gid != os.getgid():
        return False
    try:
        members = set(grp.getgrgid(gid).gr_mem)
        owners = set()
        for account in pwd.getpwall():
            if account.pw_gid == gid:
                members.add(account.pw_name)
                if account.pw_uid == uid:
                    owners.add(account.pw_name)
    except (KeyError, OSError):
        return False
    return len(members) == 1 and members == owners


@contextmanager
def open_app_directory(directory, *, create=False):
    try:
        if create:
            directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        resolved = os.path.realpath(directory, strict=True)
        fd = os.open(resolved, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except FileNotFoundError as error:
        if create or directory.is_symlink():
            raise CatalogError("startmenu.web_app_directory_invalid") from error
        yield None
        return
    except OSError as error:
        raise CatalogError("startmenu.web_app_directory_invalid") from error
    try:
        info = os.fstat(fd)
        if (info.st_uid != os.getuid() or info.st_mode & stat.S_IWOTH
                or (info.st_mode & stat.S_IWGRP and not private_primary_group(info.st_gid, info.st_uid))):
            raise CatalogError("startmenu.web_app_directory_invalid")
        yield fd
    finally:
        os.close(fd)


def read_web_app(directory_fd, app_id):
    if not WEB_ID.fullmatch(app_id):
        return None
    parser = configparser.ConfigParser(interpolation=None)
    parser.optionxform = str
    try:
        fd = os.open(app_id, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory_fd)
        with os.fdopen(fd, encoding="utf-8") as entry:
            info = os.fstat(entry.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_size > 8192:
                return None
            parser.read_string(entry.read(8193))
        fields = parser["Desktop Entry"]
        if parser.defaults() or fields.get(WEB_MARKER) != "true" or fields.get("Type") != "Application":
            return None
        name, url = fields["Name"], fields[f"{WEB_MARKER}URL"]
        if valid_web_name(name) and valid_web_url(url) and web_app_id(url) == app_id:
            return name
    except (OSError, KeyError, UnicodeError, configparser.Error):
        return None
    return None


def web_app_entries():
    with open_app_directory(web_app_directory()) as fd:
        if fd is not None:
            return {app_id: name for app_id in sorted(os.listdir(fd)) if (name := read_web_app(fd, app_id))}
    return {}


def web_app_exists(url):
    with open_app_directory(web_app_directory()) as fd:
        if fd is not None:
            try:
                os.stat(web_app_id(url), dir_fd=fd, follow_symlinks=False)
            except FileNotFoundError:
                return False
            return True
    return False


def web_app_args(operation, *values):
    return ["/usr/bin/python3", "-B", str(Path(__file__).resolve()), "web-app", operation, "--", *values]


def web_app_command(installing, name_or_id, url="", *, required=False):
    if installing:
        browser = web_browser()
        if not browser:
            issue = "startmenu.web_browser_missing"
        elif not valid_web_name(name_or_id):
            issue = "startmenu.web_app_name_invalid"
        elif not valid_web_url(url):
            issue = "startmenu.web_app_url_invalid"
        elif web_app_exists(url):
            issue = "startmenu.web_app_exists"
        else:
            return web_app_args("create", name_or_id, url, browser)
        if required:
            raise CatalogError(issue)
        return None
    with open_app_directory(web_app_directory()) as fd:
        if fd is not None and read_web_app(fd, name_or_id):
            return web_app_args("remove", name_or_id)
    return None


def web_app_mutation(arguments):
    directory = web_app_directory()
    try:
        if len(arguments) == 5 and arguments[:2] == ["create", "--"]:
            name, url, browser = arguments[2:]
            if not (valid_web_name(name) and valid_web_url(url) and browser in WEB_BROWSERS and available(browser)):
                return 2
            # Keep temporary-file creation and cleanup in the directory we checked.
            with open_app_directory(directory, create=True) as fd, tempfile.NamedTemporaryFile(
                mode="w", encoding="utf-8", dir=f"/proc/self/fd/{fd}",
            ) as entry:
                # Desktop Exec field codes use %% for a literal percent. The URL allowlist excludes quote escapes.
                exec_url = url.replace("%", "%%")
                entry.write(f'[Desktop Entry]\nType=Application\nName={name}\nExec={browser} "--app={exec_url}"\n'
                            f'Icon=web-browser\nTerminal=false\n{WEB_MARKER}=true\n{WEB_MARKER}URL={url}\n')
                entry.flush()
                os.link(Path(entry.name).name, web_app_id(url), src_dir_fd=fd, dst_dir_fd=fd, follow_symlinks=False)
            return 0
        if len(arguments) == 3 and arguments[:2] == ["remove", "--"]:
            app_id = arguments[2]
            with open_app_directory(directory) as fd:
                if fd is not None and read_web_app(fd, app_id):
                    os.unlink(app_id, dir_fd=fd)
                    return 0
    except CatalogError as error:
        print(t(str(error)))
    except FileExistsError:
        print(t("startmenu.web_app_exists"))
    except OSError:
        print(t("startmenu.maintenance_exec_failed"))
    return 1


def flatpak_scope_label(scope):
    if scope.startswith("--installation="):
        return scope.partition("=")[2]
    return t("startmenu.user_scope" if scope == "--user" else "startmenu.system_scope")


def messaging_catalog(installing, app=""):
    apps = [(name, target) for name, target in MESSAGING if not app or name.lower() == app]
    flatpaks = flatpak_catalog(installing) if any(not valid_web_url(target) for _, target in apps) else {}
    catalog = {}
    for name, target in apps:
        if valid_web_url(target):
            args = web_app_command(True, name, target) if installing else web_app_command(False, web_app_id(target))
            if args:
                catalog[t("startmenu.unofficial_web_app", name=name)] = (args, "startmenu.source_web_apps")
            continue
        matches = [(scope, ref, entry) for (scope, ref), entry in flatpaks.items() if ref.split("/")[1] == target]
        for scope, ref, entry in matches:
            label = f"{name} · {ref} · {flatpak_scope_label(scope)}" if len(matches) > 1 else name
            catalog[label] = entry
    return catalog


def web_app_removals():
    return {f"{name} · {app_id}": (web_app_args("remove", app_id), "startmenu.source_web_apps")
            for app_id, name in web_app_entries().items()}


def execute_catalog(action, app=""):
    installing = action.startswith("install-")
    category = action.split("-", 1)[1]
    if action == "install-web-apps":
        if not web_browser():
            print(t("startmenu.web_browser_missing"))
            return 1
        name = input(t("startmenu.web_name_prompt") + " ").strip()
        if not name:
            return None
        if not valid_web_name(name):
            raise CatalogError("startmenu.web_app_name_invalid")
        url = input(t("startmenu.web_url_prompt") + " ").strip()
        if not url:
            return None
        args = web_app_command(True, name, url, required=True)
        return confirm_command(args, f"{t(ACTIONS[action])} — {name}", "startmenu.source_web_apps",
                               lambda: web_app_command(True, name, url, required=True))
    if (category == "flatpak" or (category == "messaging" and app and app != "whatsapp")) and not available(FLATPAK):
        print(t("startmenu.flatpak_missing"))
        return 1
    if action == "install-flatpak" and not flathub_scope():
        raise CatalogError("startmenu.flathub_missing")
    if category == "messaging" and installing:
        if app == "whatsapp" and not web_browser():
            raise CatalogError("startmenu.web_browser_missing")
        if app and app != "whatsapp" and not flathub_scope():
            raise CatalogError("startmenu.flathub_missing")
        if not app and not (available(FLATPAK) or web_browser()):
            raise CatalogError("startmenu.messaging_missing")
    if not app and not available(FZF):
        print(t("startmenu.fzf_missing"))
        return 1
    if category == "aur":
        if not aur_helper():
            print(t("startmenu.maintenance_unavailable"))
            return 1
        query = input(t("startmenu.aur_query") + " ").strip()
        if not query:
            return None
        if not PACKAGE_NAME.fullmatch(query):
            raise CatalogError("startmenu.aur_query_invalid")
        def catalog():
            return aur_catalog(query)
    elif category == "flatpak":
        def catalog():
            return {f"{ref} · {flatpak_scope_label(scope)}": entry
                    for (scope, ref), entry in flatpak_catalog(installing).items()}
    elif category == "messaging":
        def catalog():
            return messaging_catalog(installing, app)
    else:
        catalog = web_app_removals
    entries = catalog()
    if not entries:
        print(t("startmenu.no_results"))
        return 1
    if app and len(entries) == 1:
        selected = list(entries)
    else:
        if not available(FZF):
            raise CatalogError("startmenu.fzf_missing")
        selected = pick_rows(["--no-sort", "--header", t("startmenu.action_picker")], entries)
    if not selected:
        return None
    if len(selected) != 1 or selected[0] not in entries:
        return 1
    label = selected[0]
    args, source = entries[label]

    def recheck():
        return args if catalog().get(label) == (args, source) else None

    return confirm_command(args, f"{t(ACTIONS[action])} — {label}", source, recheck,
                           warning="startmenu.aur_warning" if category == "aur" else "")


def trusted_btop(path):
    if not path or not os.path.isabs(path):
        return None
    try:
        resolved = os.path.realpath(path, strict=True)
        info = os.stat(resolved)
        trusted_uids = (0, os.getuid())
        if (not stat.S_ISREG(info.st_mode) or info.st_uid not in trusted_uids
                or info.st_mode & 0o022 or not os.access(resolved, os.X_OK)):
            return None
        for parent in Path(resolved).parents:
            directory = parent.stat()
            if directory.st_uid not in trusted_uids or directory.st_mode & 0o022:
                return None
    except OSError:
        return None
    return resolved


def task_manager_binary():
    return trusted_btop(BTOP) or trusted_btop(shutil.which("btop"))


def execute_task_manager():
    btop = task_manager_binary()
    if not btop:
        result = execute("install-component", "btop")
        if result != 0:
            return result
        btop = task_manager_binary()
        if not btop:
            print(t("startmenu.maintenance_unavailable"))
            return 1
    return subprocess.run([btop], check=False).returncode  # noqa: S603 - btop runs as the session user


def native_games(actions):
    requested = set(actions)
    context = package_context(True)
    if not context or not available(SUDO):
        return {}
    fedora = context[0] == DNF5
    candidates = sorted(requested if fedora else requested & {"lutris"})
    if not candidates:
        return {}
    names = package_names(context, True, candidates)
    source = "startmenu.source_fedora" if fedora else "startmenu.source_arch"
    entries = {name: (args, source) for name in candidates
               if (args := package_command(context, True, [name], names))}
    return entries


def steam_scopes():
    if not available(FLATPAK):
        return ()
    return tuple(scope for scope in FLATPAK_SCOPES if probe(FLATPAK, "info", scope, "--show-ref", "--", STEAM))


def gaming_catalog(action=None):
    catalog = dict.fromkeys((action,) if action else GAMING_CATALOG)
    native = catalog.keys() & {"lutris", "umu-launcher"}
    if native:
        catalog.update(native_games(native))
    if "run-exe" in catalog and available(UMU) and probe(RPM, "-qf", "--qf", "%{NAME}", UMU) == "umu-launcher":
        catalog["run-exe"] = ([ENV, "PROTONPATH=UMU-Proton", UMU], "startmenu.source_umu")
    if not available(FLATPAK):
        return catalog
    if "steam" in catalog:
        catalog["steam"] = (
            [FLATPAK, "install", "--user", "--from", f"{FLATHUB}/appstream/{STEAM}.flatpakref"],
            "startmenu.source_flathub",
        )
    if "proton-ge" in catalog:
        for scope in steam_scopes():
            if flathub_scope((scope,)):
                source = "startmenu.source_flathub" if scope == "--user" else "startmenu.source_flathub_system"
                catalog["proton-ge"] = ([FLATPAK, "install", scope, "--", "flathub",
                                         f"runtime/{STEAM}.CompatibilityTool.Proton-GE//stable"], source)
                break
    return catalog


def game_command(action, path):
    entry = gaming_catalog(action)[action]
    if entry and action == "run-exe":
        if not path.is_file() or path.suffix.lower() != ".exe" or not str(path).isprintable():
            return None
        return [*entry[0], str(path)], entry[1]
    return entry


def execute_game(action):
    path = None
    if action == "run-exe":
        if not gaming_catalog(action)[action]:
            result = execute("install-component", "umu-launcher")
            if result != 0:
                return result
        value = select_executable()
        if not value:
            return None
        path = Path(value).expanduser().resolve(strict=True)
    if action == "proton-ge" and not gaming_catalog(action)[action]:
        if not steam_scopes():
            result = execute_game("steam")
            if result != 0:
                return result
        scopes = steam_scopes()
        if "--user" in scopes and not flathub_scope(("--user",)):
            result = execute("add-flathub", "--user")
            if result != 0:
                return result
    entry = game_command(action, path)
    if not entry:
        print(t("startmenu.maintenance_unavailable"))
        return 1
    args, source = entry

    def recheck():
        return args if game_command(action, path) == entry else None

    warning = {"proton-ge": "startmenu.proton_warning", "run-exe": "startmenu.exe_warning"}.get(action, "")
    return confirm_command(args, t(ACTIONS[action]), source, recheck,
                           warning=warning, extra_confirm=action == "proton-ge")


def refresh_timezone(zone):
    # A new Qt process picks up the timezone even when Qt cached the old one.
    refresh = [SYSTEMCTL, "--user", "try-restart", "swayshell.service"]
    notification = [NOTIFY, "--", t("startmenu.timezone"), t("startmenu.timezone_changed", zone=zone)]
    for args, error in (
        (refresh, "startmenu.clock_refresh_failed"),
        (notification, "startmenu.notification_failed"),
    ):
        try:
            subprocess.run(args, check=True, timeout=10)  # noqa: S603 - fixed commands, verified zone
        except (OSError, subprocess.SubprocessError):
            print(t(error))


def confirm_command(args, label, source, recheck, *, warning="", extra_confirm=False, on_success=None,
                    install=False):
    if args is None:
        print(t("startmenu.maintenance_unavailable"))
        return 1
    host = "".join(char for char in socket.gethostname() if char.isprintable())
    print(t("startmenu.terminal_action", action=label))
    print(t("startmenu.terminal_source", host=host, source=t(source)))
    print(t("startmenu.terminal_command", command=shlex.join(args)))
    try:
        if warning:
            print(t(warning))
        if extra_confirm and not confirm("startmenu.proton_confirm"):
            return None
        prompt = "startmenu.component_install_prompt" if install else "startmenu.terminal_confirm"
        if not confirm(prompt, name=label):
            return None
        # The list and the package manager configuration may have changed since
        # the menu was opened or while the prompt was waiting for an answer.
        if recheck() != args:
            print(t("startmenu.maintenance_unavailable"))
            return 1
        result = subprocess.run(args, check=False)  # noqa: S603 - allowlisted commands and validated argument
    except (EOFError, KeyboardInterrupt):
        print(t("startmenu.maintenance_interrupted"))
        return 1
    except OSError:
        print(t("startmenu.maintenance_exec_failed"))
        return 1
    if result.returncode == 0 and on_success:
        on_success()
    return result.returncode


def ai_status(name):
    binary, installer, _ = AI_TOOLS[name]
    if shutil.which(binary) or available(Path.home() / ".local/bin" / binary):
        return "installed"
    if installer == "rpm":
        context = package_context(False)
        if not context or context[0] != DNF5:
            return "startmenu.ai_dnf_required"
        if os.uname().machine not in CHATGPT_ARCHITECTURES:
            return "startmenu.ai_arch_unsupported"
        if not all(map(available, (CURL, SUDO))):
            return "startmenu.ai_rpm_tools_missing"
    if installer == "npm" and not shutil.which("npm"):
        return "startmenu.ai_npm_missing"
    if installer == "script" and not all(map(available, (CURL, BASH))):
        return "startmenu.ai_script_tools_missing"
    return ""


def confirm_ai_install(name):
    try:
        return confirm("startmenu.component_install_prompt", name=t(f"startmenu.ai_{name}"))
    except KeyboardInterrupt:
        return False


def install_chatgpt_rpm(args, target):
    with tempfile.TemporaryDirectory(prefix="swayshell-ai-") as directory:
        path = Path(directory) / target.rsplit("/", 1)[-1]
        with path.open("x+b") as package:
            result = subprocess.run(args, stdout=package, check=False)  # noqa: S603 - fixed HTTPS URL
            if result.returncode:
                return result.returncode

            fd = package.fileno()
            os.fchmod(fd, 0o400)
            verified = os.fstat(fd)
            if not stat.S_ISREG(verified.st_mode) or not 0 < verified.st_size <= CHATGPT_RPM_MAX_BYTES:
                print(t("startmenu.maintenance_exec_failed"))
                return 1
            package.seek(0)
            print(f"SHA-256: {hashlib.file_digest(package, 'sha256').hexdigest()}")
            if available(RPM):
                info = subprocess.run(  # noqa: S603 - fixed RPM command and opened package
                    [RPM, "-qip", f"/proc/self/fd/{fd}"], pass_fds=(fd,),
                    capture_output=True, text=True, errors="replace", timeout=15, check=False,
                )
                if info.returncode:
                    print(t("startmenu.maintenance_exec_failed"))
                    return info.returncode
                print("".join(char if char.isprintable() or char in "\n\t" else "?" for char in info.stdout))

            print(t("startmenu.ai_dnf_install"))
            if not confirm_ai_install("chatgpt"):
                return None
            current = path.lstat()
            if (not stat.S_ISREG(current.st_mode) or not os.path.samestat(verified, current)
                    or verified.st_ctime_ns != current.st_ctime_ns):
                print(t("startmenu.maintenance_exec_failed"))
                return 1
            return subprocess.run(  # noqa: S603 - confirmed RPM in private directory
                [SUDO, "--", DNF5, "install", str(path)], check=False,
            ).returncode


def execute_ai(name):
    if name not in AI_TOOLS:
        return 2
    if sys.stdin is None or not sys.stdin.isatty():
        return None
    if not all(map(available, (FOOT, SYSTEMD_RUN))):
        print(t("startmenu.foot_missing"))
        return 1
    status = ai_status(name)
    if status:
        print(t("startmenu.ai_installed" if status == "installed" else status))
        return None

    _, installer, target = AI_TOOLS[name]
    if installer == "npm":
        npm = shutil.which("npm")
        if not npm:
            print(t("startmenu.ai_npm_missing"))
            return 1
        args = [npm, "install", "-g", "--prefix", str(Path.home() / ".local"), target]
        print(t("startmenu.terminal_command", command=shlex.join(args)))
    else:
        if installer == "rpm":
            target = f"{target}/{name}.{os.uname().machine}.rpm"
        args = [CURL, "-q", "-fsSL", "--proto", "=https", "--proto-redir", "=https", target]
        print(t("startmenu.ai_script_source", url=target))
        if installer == "rpm":
            args[2:2] = ["--max-time", "300", "--max-filesize", str(CHATGPT_RPM_MAX_BYTES)]
            return install_chatgpt_rpm(args, target)
    if not confirm_ai_install(name):
        return None

    if installer == "npm":
        return subprocess.run(args, check=False).returncode  # noqa: S603 - fixed npm package, session user

    command = [BASH, "-o", "pipefail", "-c", 'bash_path=$1; shift; "$@" | "$bash_path"',
               "swayshell-ai", BASH, *args]
    result = subprocess.run(command, check=False)  # noqa: S603 - fixed shell program and allowlisted arguments
    if result.returncode == 0 and name == "hermes":
        print(t("startmenu.ai_hermes_desktop"))
    return result.returncode


def execute(action, value):
    if action == "system-information":
        return show_system_information(FASTFETCH, value, distribution())
    if action == "shell-update":
        return 2 if value else shell_update.update(installed_checkout())
    if action in {"install-component", "add-flathub", "task-manager",
                  *PACKAGE_ACTIONS, *CATALOG_ACTIONS, *GAMING_ACTIONS}:
        try:
            if action == "install-component":
                if value not in COMPONENTS:
                    return 2
                return confirm_command(component_command(value), COMPONENTS[value][1], "startmenu.source_fedora",
                                       lambda: component_command(value), install=True)
            if action == "add-flathub":
                if value not in {"", "--user"}:
                    return 2

                def add_remote_args():
                    if not available(FLATPAK) or flathub_scope(("--user",) if value else FLATPAK_SCOPES):
                        return None
                    return [FLATPAK, "remote-add", "--user", "--if-not-exists", "flathub",
                            f"{FLATHUB}/flathub.flatpakrepo"]

                return confirm_command(add_remote_args(), t(ACTIONS[action]), "startmenu.source_flathub", add_remote_args)
            if value and (action not in {"install-messaging", "remove-messaging"}
                          or value not in {name.lower() for name, _ in MESSAGING}):
                return 2
            if action == "task-manager":
                return execute_task_manager()
            if action in PACKAGE_ACTIONS:
                return execute_packages(action)
            return execute_catalog(action, value) if action in CATALOG_ACTIONS else execute_game(action)
        except (EOFError, KeyboardInterrupt):
            print(t("startmenu.maintenance_interrupted"))
        except (OSError, subprocess.SubprocessError):
            print(t("startmenu.maintenance_exec_failed"))
        except ArchRemovalPreviewError:
            print(t("startmenu.arch_removal_preview_failed"))
        except CatalogError as error:
            print(t(str(error)))
        except (RuntimeError, ValueError):
            print(t("startmenu.maintenance_unavailable"))
        return 1
    args = command(action, value, capabilities())
    label = t(ACTIONS[action])
    if action == "timezone":
        label = f"{label} — {value}"
    source = {
        DNF: "startmenu.source_fedora", PACMAN: "startmenu.source_arch",
        FWUPDMGR: "startmenu.source_firmware", TIMEDATECTL: "startmenu.source_local",
    }[args[2]] if args else ""
    return confirm_command(args, label, source, lambda: command(action, value, capabilities()),
                           on_success=(lambda: refresh_timezone(value)) if action == "timezone" else None)


def finish_terminal(result):
    if result is None:
        print(t("startmenu.terminal_cancelled"))
        return 0
    print(t("startmenu.terminal_completed" if result == 0 else "startmenu.terminal_error", code=result))
    try:
        input()
    except (EOFError, KeyboardInterrupt):
        pass
    return result if result >= 0 else 128 - result


def has_foot_parent():
    try:
        return os.path.samefile(f"/proc/{os.getppid()}/exe", FOOT)
    except OSError:
        return False


def main(arguments):
    if arguments == ["probe"]:
        print(json.dumps(capabilities()))
        return 0
    if arguments == ["gaming"]:
        games = {name: bool(entry) for name, entry in gaming_catalog().items()}
        scopes = steam_scopes()
        games["steam_installed"] = bool(scopes)
        games["steam_user"] = "--user" in scopes
        print(json.dumps(games))
        return 0
    if arguments[:1] == ["web-app"]:
        return web_app_mutation(arguments[1:])
    if len(arguments) == 4 and arguments[0] in {"run", "run-floating"} and arguments[2] in ACTIONS:
        if os.geteuid() == 0:
            return 1
        entrypoint, language, action, value = arguments
        with using_language(language):
            try:
                if action == "install-ai":
                    result = execute_ai(value) if entrypoint == "run-floating" and has_foot_parent() else None
                elif entrypoint == "run":
                    result = execute(action, value)
                else:
                    return 2
            except (EOFError, KeyboardInterrupt):
                print(t("startmenu.maintenance_interrupted"))
                result = 1
            except (OSError, subprocess.SubprocessError):
                print(t("startmenu.maintenance_exec_failed"))
                result = 1
            return finish_terminal(result)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
