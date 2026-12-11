"""Probe maintenance actions and run the selected action from an unprivileged terminal."""

import json
import os
from pathlib import Path
import platform
import re
import shlex
import shutil
import socket
import stat
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "lib"))
from swayshell.i18n import t, using_language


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
SH = "/bin/sh"
FLATPAK = "/usr/bin/flatpak"
UMU = "/usr/bin/umu-run"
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
GAMING_ACTIONS = ("steam", "lutris", "umu-launcher", "run-exe", "proton-ge")
ACTIONS = {
    "system-upgrade": "startmenu.update_system",
    "timezone": "startmenu.timezone",
    "mesa": "startmenu.mesa",
    "firmware": "startmenu.firmware",
    "install": "startmenu.install",
    "remove": "startmenu.remove",
    "task-manager": "startmenu.task_manager",
    **{name: f"startmenu.game_{name.replace('-', '_')}" for name in GAMING_ACTIONS},
}


def available(path):
    return os.path.isfile(path) and os.access(path, os.X_OK)


def probe(*args, timeout=2, accepted_exit_codes=(0,)):
    try:
        result = subprocess.run(  # noqa: S603 - absolute executables and fixed probe arguments
            args, check=False, timeout=timeout, capture_output=True, text=True, errors="replace",
            env={**os.environ, "LC_ALL": "C"}, stdin=subprocess.DEVNULL,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    return result.stdout if result.returncode in accepted_exit_codes else ""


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


def capabilities():
    package_manager = manager()
    gpus = parse_gpus(probe(LSPCI, "-mm", "-nn"))
    mesa = package_manager in {"fedora", "arch"} and any(vendor in {"1002", "8086"} for vendor, _ in gpus)
    foot = all(map(available, (FOOT, SYSTEMD_RUN)))
    return {
        "manager": package_manager,
        "gpus": [name for _, name in gpus],
        "mesa": mesa,
        "mesa_installed": mesa and package_manager == "fedora" and bool(probe(RPM, "-q", "mesa-dri-drivers")),
        "firmware": available(FWUPDMGR),
        "zones": parse_zones(probe(TIMEDATECTL, "--no-pager", "list-timezones", timeout=8)),
        "foot": foot,
        "terminal": foot and available(SUDO),
        "fzf": available(FZF),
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


def valid_package(name, backend, installing):
    if not isinstance(name, str) or not PACKAGE_NAME.fullmatch(name):
        return False
    if backend == DNF5:
        # DNF also accepts local RPM filenames as install targets.
        return not name.lower().endswith(".rpm") and not FEDORA_KERNEL.fullmatch(name)
    protected = ARCH_KERNEL if installing else ARCH_REMOVAL_PROTECTED
    return not protected.fullmatch(name)


def query_commands(context, installing):
    backend, repos = context
    if backend == DNF5:
        scope = f"--repo={','.join(repos)}" if installing else "--disable-repo=*"
        base = (DNF5, *DNF_OPTIONS, scope)
        status = "--available" if installing else "--installed"
        return (*base, "--color=never", "list", status), (*base, "info", status, "--")
    if installing:
        return (PACMAN, "-Slq", *repos), (PACMAN, "-Si", "--")
    return (PACMAN, "-Qq"), (PACMAN, "-Qi", "--")


def package_names(context, installing, targets=()):
    listing, _ = query_commands(context, installing)
    backend = context[0]
    if backend == DNF5:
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


def package_command(context, installing, targets, names):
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
        return [SUDO, "--", *base, "--exclude=kernel,kernel-*", operation, "--", *targets]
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


def select_packages(context, installing, names):
    _, preview = query_commands(context, installing)
    args = [FZF, "--multi", f"--with-shell={SH} -c", "--preview", shlex.join(preview) + " {}",
            "--preview-window=right,60%,wrap", "--header", t("startmenu.package_picker")]
    if not installing:
        # Keep removal results in the input's alphabetical order even when filtering.
        args.append("--no-sort")
    env = {key: value for key, value in os.environ.items() if not key.startswith("FZF_DEFAULT_")}
    ordered = sorted(names, key=lambda name: (name.casefold(), name))
    selection = subprocess.run(  # noqa: S603 - fixed fzf flags, fzf quotes its preview placeholder
        args, input="\n".join(ordered) + "\n", stdout=subprocess.PIPE, text=True, env=env, check=False,
    )
    return list(dict.fromkeys(selection.stdout.splitlines())) if selection.returncode == 0 else []


def execute_packages(action, targets=(), *, label=None):
    if not targets and not available(FZF):
        print(t("startmenu.fzf_missing"))
        return 1
    installing = action == "install"
    context = package_context(installing)
    if not context:
        print(t("startmenu.official_packages_unavailable" if installing else "startmenu.packages_unavailable"))
        return 1
    if not available(SUDO):
        print(t("startmenu.terminal_missing"))
        return 1
    names = package_names(context, installing, targets)
    if not names:
        print(t("startmenu.packages_unavailable"))
        return 1
    if not targets:
        targets = select_packages(context, installing, names)
        if not targets:
            return 0
    args = package_command(context, installing, targets, names)

    def recheck():
        if package_context(installing) != context:
            return None
        return package_command(context, installing, targets, package_names(context, installing, targets))

    source = ("startmenu.source_installed" if not installing else
              "startmenu.source_fedora" if context[0] == DNF5 else "startmenu.source_arch")
    return confirm_command(args, t(label or ACTIONS[action]), source, recheck)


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


def execute_task_manager():
    btop = trusted_btop(BTOP) or trusted_btop(shutil.which("btop"))
    if btop:
        return subprocess.run([btop], check=False).returncode  # noqa: S603 - btop runs as the session user
    # Preselect btop and reuse the official package install and confirmation path.
    return execute_packages("install", ("btop",), label="startmenu.task_manager_install")


def native_games(actions):
    requested = {"umu-launcher" if name == "run-exe" else name for name in actions}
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
    if ("run-exe" in actions and "umu-launcher" in entries and available(UMU)
            and probe(RPM, "-qf", "--qf", "%{NAME}", UMU) == "umu-launcher"):
        entries["run-exe"] = ([ENV, "PROTONPATH=UMU-Proton", UMU], "startmenu.source_umu")
    return {name: entry for name, entry in entries.items() if name in actions}


def gaming_catalog(action=None):
    catalog = dict.fromkeys((action,) if action else GAMING_ACTIONS)
    native = catalog.keys() & {"lutris", "umu-launcher", "run-exe"}
    if native:
        catalog.update(native_games(native))
    if not available(FLATPAK):
        return catalog
    if "steam" in catalog:
        catalog["steam"] = (
            [FLATPAK, "install", "--user", "--from", f"{FLATHUB}/appstream/{STEAM}.flatpakref"],
            "startmenu.source_flathub",
        )
    if "proton-ge" in catalog:
        remotes = probe(FLATPAK, "remotes", "--user", "--columns=name,url").splitlines()
        if (any(fields.split() in (["flathub", FLATHUB], ["flathub", FLATHUB + "/"]) for fields in remotes)
                and probe(FLATPAK, "info", "--user", "--show-ref", STEAM)):
            catalog["proton-ge"] = ([FLATPAK, "install", "--user", "flathub",
                                     f"runtime/{STEAM}.CompatibilityTool.Proton-GE//stable"],
                                    "startmenu.source_flathub")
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
        value = input(t("startmenu.exe_path") + " ").strip()
        if not value:
            return 0
        path = Path(value).expanduser().resolve(strict=True)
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


def confirmed(prompt):
    return input(t(prompt) + " ").strip().lower() in {"s", "y"}


def confirm_command(args, label, source, recheck, *, warning="", extra_confirm=False, on_success=None):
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
        if extra_confirm and not confirmed("startmenu.proton_confirm"):
            return 0
        if not confirmed("startmenu.terminal_confirm"):
            return 0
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


def execute(action, value):
    if action in {"install", "remove", "task-manager"} or action in GAMING_ACTIONS:
        if value:
            return 2
        try:
            if action == "task-manager":
                return execute_task_manager()
            return execute_packages(action) if action in {"install", "remove"} else execute_game(action)
        except (EOFError, KeyboardInterrupt):
            print(t("startmenu.maintenance_interrupted"))
        except OSError:
            print(t("startmenu.maintenance_exec_failed"))
        except ArchRemovalPreviewError:
            print(t("startmenu.arch_removal_preview_failed"))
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


def main(arguments):
    if arguments == ["probe"]:
        print(json.dumps(capabilities()))
        return 0
    if arguments == ["gaming"]:
        print(json.dumps({name: bool(entry) for name, entry in gaming_catalog().items()}))
        return 0
    if len(arguments) == 4 and arguments[0] == "run" and arguments[2] in ACTIONS:
        _, language, action, value = arguments
        with using_language(language):
            return execute(action, value)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
