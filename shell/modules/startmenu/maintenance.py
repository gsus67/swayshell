"""Probe maintenance actions and run the selected action from an unprivileged terminal."""

import configparser
import fcntl
import glob
import grp
import hashlib
import ipaddress
import json
import os
import platform
import pwd
import re
import shlex
import shutil
import signal
import socket
import stat
import subprocess
import sys
import tarfile
import tempfile
import time
import unicodedata
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "lib"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import android
import cleanup
import disks
import exe_handler
import exe_thumbnail
import windows_vm
from apps import discover as desktop_applications
from default_apps import (
    NAUTILUS,
    RECOMMENDED,
    file_manager,
    set_recommended,
    xdg_environment,
)
from local_files import unusable_text
from swayshell import distro, shell_update, task_progress, vpn
from swayshell.config import (
    atomic_json,
    configured_language,
    identifier,
    load_json,
    xdg_dir,
)
from swayshell.i18n import confirm, current_language, t, using_language
from swayshell.manifest import CORE_MODULES, MODULE_SOURCE_FILE, discover, plain_text
from swayshell.system_information import show_system_information
from swayshell.task_manager import palette_from_argument, run_btop
from webicons import (
    IMAGE_EXTENSIONS,
    LocalSite,
    bundled_icon_file,
    bundled_icons,
    favicon,
)

SUDO = "/usr/bin/sudo"
TIMEDATECTL = "/usr/bin/timedatectl"
FWUPDMGR = "/usr/bin/fwupdmgr"
SYSTEMCTL = "/usr/bin/systemctl"
SSH_SERVER = "/usr/sbin/sshd"
SSH_CONFIG = "/etc/ssh/sshd_config"
SSH_SOCKET = "sshd.socket"
SSH_UNITS = {"fedora": "sshd.service", "arch": "sshd.service"}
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
TOP = "/usr/bin/top"
SYSTEMD_RUN = "/usr/bin/systemd-run"
ENV = "/usr/bin/env"
FLATPAK = "/usr/bin/flatpak"
THUNAR = "/usr/bin/thunar"
CURL = "/usr/bin/curl"
BASH = "/usr/bin/bash"
MISE_COPR = "jdxcode/mise"
MISE_COPR_REPO = "copr:copr.fedorainfracloud.org:jdxcode:mise"
AUR_HELPERS = ("/usr/bin/paru", "/usr/bin/yay")
GIT = "/usr/bin/git"
MAKEPKG = "/usr/bin/makepkg"
# A recipe must stay whole in the terminal's scrollback: ThemedTerminal.js opens its terminal with room for
# many times these rows, so they also survive a narrower window. Its names and files are not read past the
# size limit.
RECIPE_MAX_ROWS = 500
RECIPE_MAX_BYTES = 65536
# All that a recipe and its file names may hold besides tabs and newlines: printable ASCII and accented
# Latin letters, those that decompose into an ASCII letter and its accents. Anything else could look blank,
# cover its neighbours or pass for shell punctuation or for another letter.
RECIPE_CHARACTERS = frozenset(map(chr, range(0x20, 0x7F))) | frozenset(
    letter for letter in map(chr, range(0xC0, 0x180))
    if len(parts := unicodedata.normalize("NFD", letter)) > 1 and parts[0].isascii())
# Marks of the printed recipe. It cannot hold them, so they are never its own text.
RECIPE_TAB = "→   "
RECIPE_WRAPPED = "↩"
CHROMIUM_BROWSERS = ("/usr/bin/chromium", "/usr/bin/chromium-browser")
WEB_BROWSERS = (*CHROMIUM_BROWSERS, "/usr/bin/google-chrome-stable",
                "/usr/bin/google-chrome", "/usr/bin/google-chrome-beta", "/usr/bin/google-chrome-unstable",
                "/usr/bin/brave-browser", "/usr/bin/brave", "/usr/bin/brave-browser-stable",
                "/usr/bin/brave-browser-beta", "/usr/bin/brave-browser-nightly")
UMU = "/usr/bin/umu-run"
UMU_ZIPAPP = "/usr/local/bin/umu-run"
UMU_VERSION = "1.4.4"
UMU_RELEASE_URL = f"https://github.com/Open-Wine-Components/umu-launcher/releases/download/{UMU_VERSION}"
UMU_ZIPAPP_SHA256 = "eb590691841f7fad3fc3ad8fd5db4ccb87849fe7948e62b28ece7a4ee48cc851"
# SHA-256 of the umu/umu-run member in the official zipapp archive.
UMU_ZIPAPP_EXECUTABLE_SHA256 = "d0005a58602041229cc467dab03dc0c0b9e8cce09a8145b16b7683244cf17804"
# SHA-256 values published with the release assets, indexed by Fedora version and architecture.
UMU_RPM_SHA256 = {
    ("43", "aarch64"): "49302b37957cc9f7711ff030801047ded48ff8dc29d30d69d5fed3fa716de533",
    ("43", "x86_64"): "d023fca16dba1b810d574ae7c1c82d0fbd89ae74b93d57c09bcffe41408374bb",
    ("44", "aarch64"): "8b07726268099df73ca34435a1dc1f196c68a2dc67fe5cf3f9cc542c473799e5",
    ("44", "x86_64"): "f38dfe05c109a0ebeaecacad2ebe2e60fddc1fb2e50f7755023553ad256f8b32",
}
LUTRIS = "/usr/bin/lutris"
NPM = "/usr/bin/npm"
ROOT = Path(__file__).resolve().parents[3]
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
CORE_PACKAGES = {
    "base", "basesystem", "bash", "coreutils", "coreutils-single", "filesystem", "foot", "quickshell",
    "quickshell-git", "python", "python3", "sudo", "sway", "sway-git", "swaybg",
}
CORE_PACKAGE_FAMILIES = re.compile(
    r"(?:dbus|dnf[45]?|libdnf5?|fedora-release|glibc|kernel|libselinux|"
    r"networkmanager|pacman|rpm|selinux|systemd)(?:-.+)?|python3-.*"
)
ARCH_REMOVAL_PROTECTED = re.compile(
    r"linux(?!-(?:firmware(?:-.*)?|api-headers|tools|wifi-hotspot|enable-ir-emitter)$)(?:-.*)?"
    r"|dkms|.*-dkms(?:-.*)?"
)
STEAM = "com.valvesoftware.Steam"
PROTON_GE = f"{STEAM}.CompatibilityTool.Proton-GE"
HEROIC = "com.heroicgameslauncher.hgl"
HEROIC_REF = f"app/{HEROIC}//stable"
LOCALSEND = "org.localsend.localsend_app"
LOCALSEND_REF = f"app/{LOCALSEND}//stable"
BITWARDEN = "com.bitwarden.desktop"
BITWARDEN_REF = f"app/{BITWARDEN}//stable"
RUSTDESK = "com.rustdesk.RustDesk"
RUSTDESK_REF = f"app/{RUSTDESK}//stable"
TOOL_FLATPAKS = {"localsend": LOCALSEND_REF, "bitwarden": BITWARDEN_REF, "rustdesk": RUSTDESK_REF}
TOOL_WARNINGS = {"localsend": "startmenu.localsend_firewall_note", "rustdesk": "startmenu.rustdesk_relay_note"}
# Catalog tools: {id: (executables, Fedora packages, Arch packages)}, official repositories only.
DEVELOPMENT_TOOLS = {
    "git": (("/usr/bin/git",), ("git",), ("git",)),
    "toolchain": (("/usr/bin/gcc", "/usr/bin/make"), ("gcc", "make"), ("gcc", "make")),
    "python": (("/usr/bin/python3", "/usr/bin/pip3"), ("python3", "python3-pip"), ("python", "python-pip")),
    "nodejs": (("/usr/bin/node",), ("nodejs",), ("nodejs",)),
    "neovim": (("/usr/bin/nvim",), ("neovim",), ("neovim",)),
    "ripgrep": (("/usr/bin/rg",), ("ripgrep",), ("ripgrep",)),
    "jq": (("/usr/bin/jq",), ("jq",), ("jq",)),
    "gh": (("/usr/bin/gh",), ("gh",), ("github-cli",)),
}
CREATION_TOOLS = {
    "obs-studio": (("/usr/bin/obs",), ("obs-studio",), ("obs-studio",)),
    "kdenlive": (("/usr/bin/kdenlive",), ("kdenlive",), ("kdenlive",)),
    "audacity": (("/usr/bin/audacity",), ("audacity",), ("audacity",)),
    "gimp": (("/usr/bin/gimp",), ("gimp",), ("gimp",)),
    "inkscape": (("/usr/bin/inkscape",), ("inkscape",), ("inkscape",)),
    "krita": (("/usr/bin/krita",), ("krita",), ("krita",)),
    "blender": (("/usr/bin/blender",), ("blender",), ("blender",)),
    # Fedora has no official HandBrake package: see TOOL_FALLBACK_FLATPAKS.
    "handbrake": (("/usr/bin/ghb",), (), ("handbrake",)),
    "ffmpeg": (("/usr/bin/ffmpeg",), ("ffmpeg-free",), ("ffmpeg",)),
}
# Browsers list alternative launchers: any one of them means it is already there. Those without a package
# for the distribution come from Flathub.
BROWSER_TOOLS = {
    "firefox": (("/usr/bin/firefox",), ("firefox",), ("firefox",)),
    "chromium": (CHROMIUM_BROWSERS, ("chromium",), ("chromium",)),
    "brave": (("/usr/bin/brave-browser", "/usr/bin/brave"), (), ()),
    "librewolf": (("/usr/bin/librewolf",), (), ("librewolf",)),
    "zen": (("/usr/bin/zen-browser",), (), ()),
    "chrome": (("/usr/bin/google-chrome-stable", "/usr/bin/google-chrome"), (), ()),
    "vivaldi": (("/usr/bin/vivaldi-stable",), (), ("vivaldi",)),
    "edge": (("/usr/bin/microsoft-edge-stable",), (), ()),
}
# Network and password auditing tools, meant only for one's own or authorized networks and computers.
CYBERSECURITY_TOOLS = {
    "nmap": (("/usr/bin/nmap",), ("nmap",), ("nmap",)),
    "wireshark": (("/usr/bin/wireshark",), ("wireshark",), ("wireshark-qt",)),
    "hydra": (("/usr/bin/hydra",), ("hydra",), ("hydra",)),
    "medusa": (("/usr/bin/medusa",), ("medusa",), ("medusa",)),
    "john": (("/usr/bin/john",), ("john",), ("john",)),
    "arp-scan": (("/usr/bin/arp-scan",), ("arp-scan",), ("arp-scan",)),
}
CATALOG_TOOLS = DEVELOPMENT_TOOLS | CREATION_TOOLS | BROWSER_TOOLS | CYBERSECURITY_TOOLS
TOOL_FALLBACK_FLATPAKS = {
    "handbrake": "app/fr.handbrake.ghb//stable",
    "brave": "app/com.brave.Browser//stable",
    "librewolf": "app/io.gitlab.librewolf-community//stable",
    "zen": "app/app.zen_browser.zen//stable",
    "chrome": "app/com.google.Chrome//stable",
    "vivaldi": "app/com.vivaldi.Vivaldi//stable",
    "edge": "app/com.microsoft.Edge//stable",
}
# Flathub packages that Flathub has not verified as published by the browser's maker.
TOOL_UNVERIFIED_FLATPAKS = {"chrome", "vivaldi", "edge"}
TOOL_ARCHITECTURES = {"edge": {"x86_64"}}
TOOL_ACTIONS = ("install-tool", "remove-tool")
TOOL_RECORD_LIMIT = 1024 * 1024
SOBER = "org.vinegarhq.Sober"
SOBER_REF = f"app/{SOBER}//stable"
BATTLENET = "lutris:battlenet"
FLATHUB = "https://dl.flathub.org/repo"
FLATPAK_SCOPES = ("--user", "--system")
FLATPAK_INSTALLATION = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,79}")
FLATPAK_REF = re.compile(
    r"app/(?:[a-zA-Z_][a-zA-Z0-9_]*\.){2,}[a-zA-Z_][a-zA-Z0-9_-]*/[a-zA-Z0-9_]+/[a-zA-Z0-9_][a-zA-Z0-9_.-]*"
)
WEB_URL = re.compile(r"https://(?:[a-zA-Z0-9._~:/?#\[\]!&'()*+,;=@-]|%[a-fA-F0-9]{2})+")
HOST_LABEL = re.compile(r"[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?")
WEB_MARKER = "X-Swayshell-WebApp"
# The private networks of a home or office: not loopback, link-local (cloud metadata) or shared space.
LOCAL_NETWORKS = tuple(map(ipaddress.ip_network, ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "fc00::/7")))
LOCAL_SUFFIXES = (".local", ".lan")
WEB_ID = re.compile(r"io\.github\.swayshell\.WebApp\.app[a-f0-9]{32}\.desktop")
MESSAGING = (
    ("Telegram", "org.telegram.desktop"),
    ("Signal", "org.signal.Signal"),
    ("Element", "im.riot.Riot"),
    ("WhatsApp", "https://web.whatsapp.com"),
)
CORSAIR_URL = "https://www.corsair.com/web-hub/index.html"
HEROIC_URL = "https://heroicgameslauncher.com/"
BATTLENET_URL = "https://lutris.net/games/icon/battlenet.png"
STEAM_URL = "https://store.steampowered.com/"
LUTRIS_URL = "https://lutris.net/"
ROBLOX_URL = "https://www.roblox.com/"
WINE_URL = "https://www.winehq.org/"
FLATHUB_URL = "https://flathub.org/"
AUR_URL = "https://aur.archlinux.org/"
MISE_URL = "https://mise.jdx.dev/"
MESA_URL = "https://www.mesa3d.org/"
LOCALSEND_URL = "https://localsend.org/"
BITWARDEN_URL = "https://bitwarden.com/"
RUSTDESK_URL = "https://rustdesk.com/"
CLOUD_GAMES = {
    "xbox-cloud-gaming": "https://www.xbox.com/play",
    "geforce-now": "https://play.geforcenow.com",
}
MESSAGING_URLS = {
    "telegram": "https://telegram.org/",
    "signal": "https://signal.org/",
    "element": "https://element.io/",
    "whatsapp": MESSAGING[-1][1],
}
CORSAIR_RULE_PATH = Path("/etc/udev/rules.d/70-swayshell-corsair.rules")
CORSAIR_RULE = 'SUBSYSTEM=="hidraw", ATTRS{idVendor}=="1b1c", TAG+="uaccess"\n'
PKEXEC = "/usr/bin/pkexec"
UDEVADM = "/usr/bin/udevadm"
INSTALL = "/usr/bin/install"
RM = "/usr/bin/rm"
CATALOG_ACTIONS = {
    "install-aur", "install-flatpak", "remove-flatpak", "install-web-apps", "remove-web-apps",
    "install-messaging", "remove-messaging", "install-flatpak-app",
}
PACKAGE_ACTIONS = {"install", "remove", "install-packages", "remove-user-packages", "remove-all-packages", "remove-aur"}
GAMING_PACKAGES = {"lutris": "lutris"}
GAMING_FLATHUB_APPS = {"heroic": HEROIC_REF, "roblox": SOBER_REF}
GAMING_FLATPAKS = {"steam": f"app/{STEAM}", "proton-ge": f"runtime/{PROTON_GE}//stable", "roblox": SOBER_REF}
GAMING_ACTIONS = ("steam", "lutris", "battlenet", "run-exe", "proton-ge", "corsair-hub", *CLOUD_GAMES, *GAMING_FLATHUB_APPS)
FLOATING_GAMES = {"run-exe", "corsair-hub", *CLOUD_GAMES, *GAMING_FLATHUB_APPS}
EXE_HANDLER_ACTIONS = {"register-run-exe", "unregister-run-exe"}
EXE_COMPONENTS = {"umu", "exe-desktop"}
FLOATING_TOOLS = {*TOOL_FLATPAKS, *("remove-" + name for name in TOOL_FLATPAKS), *windows_vm.ACTIONS}
GAMING_WEB_APPS = {"corsair-hub": CORSAIR_URL, **CLOUD_GAMES}
# Catalog web launchers (WhatsApp, Corsair Hub, the cloud games): their icon is the packaged one of the
# entry, copied next to the launcher; creating them never makes a network request.
PACKAGED_LAUNCHER_ICONS = {url: entry_id for entry_id, url in {**GAMING_WEB_APPS, "whatsapp": MESSAGING[-1][1]}.items()}
GAMING_REMOVABLE = (GAMING_PACKAGES.keys() | GAMING_FLATPAKS.keys() | GAMING_FLATHUB_APPS.keys()
                    | GAMING_WEB_APPS.keys()) - {"proton-ge"}
NATIVE_REMOVALS = {"remove-mise": "mise", "remove-umu-launcher": "umu-launcher", "remove-wine": "wine"}
FLOATING_REMOVALS = {*NATIVE_REMOVALS, "remove-game", "remove-proton-ge", "remove-run-exe"}
COMPONENTS = {
    "flatpak": (FLATPAK, "Flatpak", ("flatpak",)),
    "thunar": (THUNAR, "Thunar", ("Thunar", "gvfs", "papirus-icon-theme",
                                "tumbler", "thunar-archive-plugin", "gvfs-smb", "file-roller")),
    "btop": (BTOP, "btop", ("btop",)),
    "fastfetch": (FASTFETCH, "fastfetch", ("fastfetch",)),
    "fzf": (FZF, "fzf", ("fzf",)),
    "chromium": (WEB_BROWSERS[0], "Chromium", ("chromium",)),
    "chromium-native": (CHROMIUM_BROWSERS[0], "Chromium", ("chromium",)),
    "fwupd": (FWUPDMGR, "fwupd", ("fwupd",)),
    "wireguard": (vpn.WG, "WireGuard", ("wireguard-tools",)),
    "umu": (UMU, "umu-launcher", ("umu-launcher",)),
    "exe-desktop": (exe_handler.UPDATE_DATABASE, "desktop-file-utils + shared-mime-info + xdg-utils",
                    ("desktop-file-utils", "shared-mime-info", "xdg-utils")),
    "icoutils": (exe_thumbnail.WRESTOOL, "icoutils + bubblewrap", ("icoutils", "bubblewrap")),
    "npm": (NPM, "npm", ("npm",)),
    "curl": (CURL, "curl", ("curl",)),
    "yay": (AUR_HELPERS[1], "yay", ("yay",)),
    "windows-vm": (windows_vm.PODMAN, "Podman + FreeRDP", ("podman", "freerdp", "xdg-utils", "webkitgtk6.0")),
    **{binary: (f"/usr/bin/{binary}", name, (binary, "xdg-utils"))
       for binary, name, _ in RECOMMENDED.values()},
    # Fedora only. gvfs and gvfs-smb: disks and network folders; nautilus-python: «Open terminal here».
    "nautilus": (NAUTILUS, "Nautilus", ("nautilus", "gvfs", "gvfs-smb", "nautilus-python",
                                        "papirus-icon-theme", "xdg-utils")),
    # Fedora only; Android is downloaded later, by «waydroid init».
    "waydroid": (android.WAYDROID, "Waydroid", ("waydroid",)),
}
# Nautilus may come from elsewhere without these: one file of nautilus-python and one of gvfs-smb.
NAUTILUS_ADDONS = ("/usr/lib64/nautilus/extensions-4/libnautilus-python.so", "/usr/share/gvfs/mounts/smb.mount")
AI_TOOLS = {
    "antigravity": ("agy", "script", "https://antigravity.google/cli/install.sh"),
    "claude": ("claude", "script", "https://claude.ai/install.sh"),
    "grok": ("grok", "script", "https://x.ai/cli/install.sh"),
    "codex": ("codex", "npm", "@openai/codex"),
    "hermes": ("hermes", "script", "https://raw.githubusercontent.com/NousResearch/hermes-agent/main/scripts/install.sh"),
    "chatgpt": ("chatgpt", "rpm", "https://persistent.oaistatic.com/codex-app-prod/linux/rpm/latest"),
    "opencode": ("opencode", "npm", "opencode-ai"),
    "pi": ("pi", "npm", "@earendil-works/pi-coding-agent"),
}
AI_URLS = {
    "antigravity": "https://antigravity.google/",
    "claude": "https://claude.ai/",
    "grok": "https://x.ai/",
    "codex": "https://developers.openai.com/codex/",
    "hermes": "https://nousresearch.com/",
    "chatgpt": "https://chatgpt.com/",
    "opencode": "https://opencode.ai/",
    "pi": "https://pi.dev/",
}
# Entry ids and their official page, for the icons in shell/icons/web; only scripts/bundle-icons.py reads the URLs.
# Not every entry has a packaged icon: those listed in shell/icons/web/PENDIENTES.tsv do not have one yet.
ALL_WEB_ICON_URLS = {
    "steam": STEAM_URL,
    "lutris": LUTRIS_URL,
    "battlenet": BATTLENET_URL,
    "corsair-hub": CORSAIR_URL,
    **CLOUD_GAMES,
    "heroic": HEROIC_URL,
    "roblox": ROBLOX_URL,
    **AI_URLS,
    **MESSAGING_URLS,
    "install-flatpak": FLATHUB_URL,
    "add-flathub": FLATHUB_URL,
    "remove-flatpak": FLATHUB_URL,
    "install-aur": AUR_URL,
    "install-mise": MISE_URL,
    "update-mise": MISE_URL,
    "localsend": LOCALSEND_URL,
    "bitwarden": BITWARDEN_URL,
    "rustdesk": RUSTDESK_URL,
    "run-exe": WINE_URL,
    "mesa": MESA_URL,
    # Catalog applications. Those listed in shell/icons/web/PENDIENTES.tsv have no packaged file yet.
    "git": "https://git-scm.com/",
    "python": "https://www.python.org/",
    "nodejs": "https://nodejs.org/",
    "neovim": "https://neovim.io/",
    "ripgrep": "https://github.com/BurntSushi/ripgrep",
    "jq": "https://jqlang.org/",
    "gh": "https://cli.github.com/",
    "obs-studio": "https://obsproject.com/",
    "kdenlive": "https://kdenlive.org/",
    "audacity": "https://www.audacityteam.org/",
    "gimp": "https://www.gimp.org/",
    "inkscape": "https://inkscape.org/",
    "krita": "https://krita.org/",
    "blender": "https://www.blender.org/",
    "handbrake": "https://handbrake.fr/",
    "ffmpeg": "https://ffmpeg.org/",
    "firefox": "https://www.firefox.com/",
    "chromium": "https://www.chromium.org/",
    "brave": "https://brave.com/",
    "librewolf": "https://librewolf.net/",
    "zen": "https://zen-browser.app/",
    "chrome": "https://www.chrome.com/",
    "vivaldi": "https://vivaldi.com/",
    "edge": "https://www.microsoft.com/edge",
    "nmap": "https://nmap.org/",
    "wireshark": "https://www.wireshark.org/",
    "hydra": "https://github.com/vanhauser-thc/thc-hydra",
    "medusa": "https://github.com/jmk-foofus/medusa",
    "john": "https://www.openwall.com/john/",
    "arp-scan": "https://github.com/royhills/arp-scan",
    "proton-ge": "https://github.com/GloriousEggroll/proton-ge-custom",
    "umu-launcher": "https://github.com/Open-Wine-Components/umu-launcher",
}
# Packaged icons drawn for this project, for menu rows that stand for no single application.
OWN_ICONS = (
    "menu-packages", "menu-web-apps", "menu-messaging", "menu-gaming", "menu-compatibility", "menu-ai",
    "menu-tools", "menu-development", "menu-creation", "menu-browsers", "menu-cybersecurity", "menu-modules",
    "menu-user-packages", "menu-all-packages", "toolchain",
)
CHATGPT_ARCHITECTURES = {"x86_64", "aarch64"}
CHATGPT_RPM_MAX_BYTES = 512 * 1024 * 1024
UMU_RPM_MAX_BYTES = 10 * 1024 * 1024
AI_SCRIPT_MAX_BYTES = 1024 * 1024
# Acciones que pueden ir en la ventana de progreso: (componente que deben tener ya, título). Sin él se
# instalaría con una clave escrita en una terminal. Lo no declarado sigue en la terminal.
WINDOW_ACTIONS = {
    "add-flathub": ("flatpak", "startmenu.add_flathub"),
    "shell-update": ("icoutils", "startmenu.update_shell"),
    "shell-update-main": ("icoutils", "startmenu.shell_update_main"),
    "shell-rollback": ("icoutils", "startmenu.shell_update_rollback"),
}
ACTIONS = {
    "install-component": "startmenu.install",
    "install-package": "startmenu.install",
    "install-ai": "startmenu.ai",
    "remove-ai": "startmenu.ai",
    "open-ai": "startmenu.ai",
    "install-default": "startmenu.defaults",
    "install-mise": "startmenu.mise",
    "update-mise": "startmenu.update_mise",
    "remove-gaming": "startmenu.gaming",
    "remove-localsend": "startmenu.localsend",
    "install-tool": "startmenu.install",
    "remove-tool": "startmenu.remove",
    "localsend": "startmenu.localsend",
    "bitwarden": "startmenu.bitwarden",
    "remove-bitwarden": "startmenu.bitwarden",
    "rustdesk": "startmenu.rustdesk",
    "remove-rustdesk": "startmenu.rustdesk",
    "add-flathub": "startmenu.add_flathub",
    "shell-update": "startmenu.update_shell",
    "shell-update-main": "startmenu.shell_update_main",
    "shell-rollback": "startmenu.shell_update_rollback",
    "system-upgrade": "startmenu.update_system",
    "timezone": "startmenu.timezone",
    "mesa": "startmenu.mesa",
    "firmware": "startmenu.firmware",
    "task-manager": "startmenu.task_manager",
    "system-information": "startmenu.information",
    "ssh-server": "startmenu.ssh_server",
    **{name: f"startmenu.game_{name.replace('-', '_')}" for name in GAMING_ACTIONS},
    **{action: f"startmenu.{action.split('-')[0]}" for action in PACKAGE_ACTIONS | CATALOG_ACTIONS},
    "remove-aur": "startmenu.aur",
    "remove-game": "startmenu.gaming",
    "remove-mise": "startmenu.mise",
    "remove-proton-ge": "startmenu.game_proton_ge",
    "remove-run-exe": "startmenu.remove_run_exe",
    "register-run-exe": "startmenu.register_run_exe",
    "unregister-run-exe": "startmenu.unregister_run_exe",
    "remove-umu-launcher": "startmenu.game_umu_launcher",
    "remove-wine": "startmenu.remove_wine",
    "remove-windows-vm": "startmenu.remove_windows_vm",
    windows_vm.INSTALL_ACTION: "startmenu.windows_vm",
    windows_vm.STOP_ACTION: "startmenu.stop_windows_vm",
    windows_vm.OPEN_ACTION: "startmenu.open_windows_vm",
    windows_vm.REPAIR_ACTION: "startmenu.repair_windows_vm",
    "mount-at-boot": "startmenu.disks_enable",
    "unmount-at-boot": "startmenu.disks_disable",
    "repair-icons": "startmenu.disks_icons",
    "install-android": "startmenu.android",
    "update-android": "startmenu.android_update",
    "remove-android": "startmenu.android_remove",
    "install-apk": "startmenu.android_apk",
}
# Instalar y desinstalar también van en la ventana. No piden componente: el que falte se instala en ella.
# Quedan en la terminal los que eligen en una lista o piden texto, y la máquina virtual de Windows,
# que se instala con su propio asistente. Estas listas de desinstalación se eligen en la ventana de
# paquetes y llegan con lo elegido.
REMOVAL_LISTS = ("remove-user-packages", "remove-all-packages", "remove-aur", "remove-flatpak", "remove-web-apps")
# Without a value these still pick from a list or ask for text in a terminal.
PICKED_ACTIONS = ("install-messaging", "remove-messaging", "install-web-apps", "run-exe", *REMOVAL_LISTS)
WINDOW_ACTIONS.update({action: (None, ACTIONS[action]) for action in (
    *REMOVAL_LISTS, "install-web-apps", "run-exe",
    "install-component", "install-default", "install-package", "install-flatpak-app", "install-tool",
    "remove-tool", "install-messaging", "remove-messaging", "ssh-server", "mesa", "install-mise", "remove-mise",
    "install-ai", "remove-ai", "steam", "lutris", "battlenet", "proton-ge", "corsair-hub", *CLOUD_GAMES,
    *GAMING_FLATHUB_APPS, "remove-game", "remove-proton-ge", "remove-run-exe", "register-run-exe",
    "unregister-run-exe", "remove-umu-launcher", "remove-wine", "remove-windows-vm", *TOOL_FLATPAKS,
    *("remove-" + name for name in TOOL_FLATPAKS), *android.ACTIONS,
)})


def needs_terminal(action, value):
    """The routes of a window action that still ask to pick or to type something."""
    if action in PICKED_ACTIONS:
        return not value
    if action == "install-component":
        return value == "yay"  # built from the AUR, which asks to review what it builds
    return action == "mesa" and is_arch()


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
    enabled = {name: config for name, config in fedora_repositories(DNF).items() if config.get("enabled") != "0"}
    if not enabled:
        return ""
    mise_copr = enabled.pop(MISE_COPR_REPO, None)
    if enabled and all(map(official_fedora_repo, enabled.values())):
        return "fedora-mise" if mise_copr is not None else "fedora"
    return "fedora-external"


def arch_manager(*, stable=False):
    repos = set(probe(PACMAN_CONF, "--repo-list").split())
    if not repos:
        return ""
    allowed = ARCH_STABLE_REPOS if stable else ARCH_REPOS
    if not ({"core", "extra"} <= repos <= allowed):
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
        mirror = f"Server = https://geo.mirror.pkgbuild.com/{repo}/os/x86_64"
        if not sources or any(line.rstrip("/") != mirror for line in sources):
            return "arch-external"
    return "arch"


def os_release():
    return distro.os_release()


def distribution():
    # Looked up here so that callers (and tests) replacing os_release() keep deciding the result.
    return distro.distribution_of(os_release())


def is_arch():
    return distribution() == "arch"


def ssh_system():
    os_info = os_release()
    names = (os_info.get("ID", ""), *os_info.get("ID_LIKE", "").split())
    return next((name for name in names if name in SSH_UNITS), "")


def ssh_unit(system):
    return SSH_UNITS.get(system, "sshd.service")


def ssh_package(system):
    return "openssh" if system == "arch" else "openssh-server"


def ssh_state(output):
    """True/False for a known systemd state, None when the probe failed or timed out."""
    state = output.strip()
    return None if not state else state == "active"


def ssh_socket_present(output):
    """True/False whether sshd.socket exists ("not-found" does not), None when the probe failed."""
    state = output.strip()
    return None if not state else state != "not-found"


def ssh_socket():
    """Whether systemd has a sshd.socket unit file; None when that cannot be read."""
    # is-enabled exits 1 for a disabled unit and 4 for one that does not exist.
    return ssh_socket_present(probe(SYSTEMCTL, "is-enabled", SSH_SOCKET, accepted_exit_codes=(0, 1, 4)))


def ssh_server_status(system):
    """Return (listening, active): whether sshd.socket is active and whether the server is.

    An active socket or service counts as an active server. When neither is known to be
    active and one of them cannot be read, active is None.
    """
    # is-active exits 3 for an inactive unit and 4 when it is not loaded. Its stdout is the
    # state, so accept those codes too.
    present = ssh_socket()
    service = ssh_state(probe(SYSTEMCTL, "is-active", ssh_unit(system), accepted_exit_codes=(0, 3, 4)))
    # Only a socket that systemd says does not exist is skipped.
    socket = False if present is False else ssh_state(
        probe(SYSTEMCTL, "is-active", SSH_SOCKET, accepted_exit_codes=(0, 3, 4)))
    if socket:
        return True, True
    if service:
        return False, True
    return False, None if socket is None else service


def ssh_ports(config=SSH_CONFIG):
    """Ports from sshd_config and its Includes; None when the configuration cannot be read.

    Relative Include patterns resolve against the configuration directory, like the
    daemon does for /etc/ssh/sshd_config. A readable configuration without any Port
    line listens on the default port.
    """
    root = Path(config)
    try:
        text = root.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    ports, seen = [], {root.absolute()}

    def walk(body, depth):
        for line in body.splitlines():
            fields = line.split("#", 1)[0].split()
            if not fields:
                continue
            keyword, arguments = fields[0].lower(), fields[1:]
            if keyword == "port" and arguments:
                if arguments[0].isdigit() and 0 < int(arguments[0]) < 65536 and arguments[0] not in ports:
                    ports.append(arguments[0])
            elif keyword == "include" and depth < 3:
                for pattern in arguments:
                    for match in sorted(glob.glob(str(root.parent / pattern))):
                        path = Path(match)
                        if path in seen or not path.is_file():
                            continue
                        seen.add(path)
                        try:
                            included = path.read_text(encoding="utf-8", errors="replace")
                        except OSError:
                            continue
                        walk(included, depth + 1)

    walk(text, 0)
    return tuple(ports) if ports else ("22",)


def ssh_toggle_command(system, enable, socket=True):
    """One argv: enable the service, or disable it together with sshd.socket.

    An active socket keeps the port open after the service stops. socket=False leaves it
    out when the unit does not exist, so systemctl is not asked to disable a missing one.
    """
    units = [ssh_unit(system)]
    if socket and not enable:
        units.append(SSH_SOCKET)
    return [SUDO, "--", SYSTEMCTL, "enable" if enable else "disable", "--now", *units]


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


def window_actions():
    # Actualizar y restaurar solo piden las herramientas de iconos con las miniaturas de .exe activas.
    thumbnails = exe_thumbnail.registered()
    return sorted(action for action, (component, _) in WINDOW_ACTIONS.items()
                  if component is None or (component == "icoutils" and not thumbnails)
                  or component_available(component))


def capabilities(*, include_removals=False):
    system = distribution()
    package_manager = manager()
    exclude_mise_copr = package_manager == "fedora-mise"
    if exclude_mise_copr:
        package_manager = "fedora"
    gpus = parse_gpus(probe(LSPCI, "-mm", "-nn"))
    mesa = package_manager in {"fedora", "arch"} and any(vendor in {"1002", "8086"} for vendor, _ in gpus)
    foot = all(map(available, (FOOT, SYSTEMD_RUN)))
    flathub = flathub_scope()
    ssh_system_name = ssh_system()
    sshd = available(SSH_SERVER)
    # None is an unreadable state: the menu reports it as unknown, never as stopped.
    ssh_up = ssh_server_status(ssh_system_name)[1] if sshd else False
    ssh = {"unit": ssh_unit(ssh_system_name), "installed": sshd, "active": ssh_up}
    data = {
        "distribution": system,
        "native_installer": system in {"arch", "fedora"},
        "aur_supported": system == "arch",
        "manager": package_manager,
        "exclude_mise_copr": exclude_mise_copr,
        "upgrade_reason": {"arch-external": "startmenu.arch_external",
                           "fedora-external": "startmenu.fedora_external"}.get(package_manager, ""),
        "gpus": [name for _, name in gpus],
        "mesa": mesa,
        "mesa_installed": mesa and package_manager == "fedora" and bool(probe(RPM, "-q", "mesa-dri-drivers")),
        "firmware": available(FWUPDMGR),
        "zones": parse_zones(probe(TIMEDATECTL, "--no-pager", "list-timezones", timeout=8)),
        "foot": foot,
        "terminal": foot and available(SUDO),
        "ssh": ssh,
        "btop": bool(task_manager_binary()),
        "fastfetch": available(FASTFETCH),
        "shell_update": shell_update.available(installed_checkout()),
        "fzf": available(FZF),
        "native_packages": package_context(False) is not None,
        "aur": bool(aur_helper()),
        "flathub": bool(flathub),
        "flatpak": available(FLATPAK),
        "umu": component_available("umu"),
        "windows_vm": component_available("windows-vm"),
        "windows_vm_reason": windows_vm.reason(),
        "windows_vm_launcher": windows_vm.launcher_entry(),
        "windows_vm_launcher_gone": windows_vm.launcher_gone(),
        "tools_installed": installed_tools(),
        "edge_supported": tool_supported("edge"),
        "exe_handler": exe_handler.registered(),
        "lutris": available(LUTRIS),
        "thunar": available(THUNAR),
        "nautilus": available(NAUTILUS),
        "files_nautilus": file_manager(xdg_environment()) == NAUTILUS,  # the icon of «This PC»
        "android": android.state(),
        "files_launch": available(SYSTEMD_RUN),
        "component_install": foot and available(SUDO) and package_context(True) is not None,
        # «incomplete» keeps the install entry of a listed app whose add-ons are missing.
        "recommended_apps": {role: {"name": name, "ids": ids,
                                    "incomplete": role == "files" and available(NAUTILUS)
                                    and not component_available(component)}
                             for role, (component, name, ids) in RECOMMENDED.items()
                             if role != "files" or system == "fedora"},
        "ai": {name: ai_status(name) for name in AI_TOOLS},
        "web_browser": bool(web_browser()),
        "disks": disks.entries(),
        "whatsapp_id": web_app_id(MESSAGING[-1][1]),
        "corsair_hub_id": web_app_id(CORSAIR_URL),
        "gaming_web_ids": {action: web_app_id(url) for action, url in CLOUD_GAMES.items()},
        "steam_icon": flatpak_app_icon(flathub, STEAM) if flathub else "",
        "heroic": {"id": HEROIC, "icon": flatpak_app_icon(flathub, HEROIC) if flathub else ""},
        **{name: {"id": ref.split("/")[1],
                  "icon": flatpak_app_icon(flathub, ref.split("/")[1]) if flathub else ""}
           for name, ref in TOOL_FLATPAKS.items()},
        "roblox": {"id": SOBER, "icon": flatpak_app_icon(flathub, SOBER) if flathub else ""},
        "messaging_icons": {name.lower(): flatpak_app_icon(flathub, app_id)
                            for name, app_id in MESSAGING if not valid_web_url(app_id)} if flathub else {},
        "web_icons": packaged_web_icons((*ALL_WEB_ICON_URLS, *OWN_ICONS)),
        "window_actions": window_actions(),
        "window_cleanup": sorted(cleanup.WINDOW_ACTIONS),
    }
    if include_removals:
        data["removals"] = removal_inventory()
    return data


def packaged_web_icons(entry_ids, bundle=None):
    # A custom bundle directory adds to the repository bundle instead of hiding it. Never touches the network.
    packaged = bundled_icons(entry_ids, bundle) if bundle is not None else {}
    return {**bundled_icons([key for key in entry_ids if key not in packaged]), **packaged}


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
    dnf_options = (*DNF_OPTIONS, f"--disable-repo={MISE_COPR_REPO}") if caps.get("exclude_mise_copr") else DNF_OPTIONS
    if action == "system-upgrade":
        if manager == "fedora":
            return [SUDO, "--", DNF, *dnf_options, "upgrade"]
        if manager == "arch":
            return [SUDO, "--", PACMAN, "-Syu"]
    if action == "mesa" and caps.get("mesa"):
        if manager == "fedora":
            operation = "upgrade" if caps.get("mesa_installed") else "install"
            return [SUDO, "--", DNF, *dnf_options, "-y", operation, "mesa-dri-drivers"]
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
    _binary, _, packages = COMPONENTS[component]
    if not component_available(component) and available(SUDO) and (context := package_context(True)):
        if context[0] == PACMAN and component == "thunar":
            packages = ("thunar", *packages[1:])
        if context[0] == PACMAN and component == "windows-vm":
            packages = (*packages[:-1], "webkitgtk-6.0")
        if component == "wireguard" and not vpn.wireguard_supported():
            packages += ("networkmanager" if context[0] == PACMAN else "NetworkManager",)
        return package_command(context, True, packages, packages, assume_yes=True)
    return None


def component_available(component):
    if component == "umu":
        return available(UMU) or available(UMU_ZIPAPP)
    if component == "btop":
        return bool(task_manager_binary())
    if component == "chromium":
        return bool(web_browser())
    if component == "chromium-native":
        return bool(web_browser(chromium_only=True))
    if component == "icoutils":
        return all(map(available, (exe_thumbnail.WRESTOOL, exe_thumbnail.ICOTOOL, exe_thumbnail.BWRAP)))
    if component == "wireguard":
        return available(vpn.WG) and vpn.wireguard_supported()
    if component == "windows-vm":
        return (available(windows_vm.PODMAN) and available("/usr/bin/xdg-open")
                and any(map(available, windows_vm.RDP_CLIENTS)) and windows_vm.viewer_ready())
    if component == "exe-desktop" and not available(exe_handler.UPDATE_MIME):
        return False
    if component == "nautilus" and not all(map(os.path.isfile, NAUTILUS_ADDONS)):
        return False
    binary, _, packages = COMPONENTS[component]
    return available(binary) and ("xdg-utils" not in packages or available("/usr/bin/xdg-mime"))


@contextmanager
def verified_umu_asset(filename, digest):
    download = [CURL, "-q", "-fsSL", "--proto", "=https", "--proto-redir", "=https",
                "--max-time", "120", "--max-filesize", "10485760", "--", f"{UMU_RELEASE_URL}/{filename}"]
    with tempfile.TemporaryDirectory(prefix="swayshell-umu-") as directory:
        path = Path(directory) / filename
        previous_umask = os.umask(0o077)
        try:
            package = path.open("x+b")
        finally:
            os.umask(previous_umask)
        with package:
            try:
                status = subprocess.run(  # noqa: S603 - fixed release asset URL
                    download, stdout=package, check=False,
                ).returncode
            except subprocess.CalledProcessError as error:
                status = error.returncode
            except OSError:
                status = 1
            if status:
                print(t("startmenu.umu_download_failed"))
                yield None, None, status
                return
            package.seek(0)
            fd = package.fileno()
            os.fchmod(fd, 0o400)
            verified = os.fstat(fd)
            if hashlib.file_digest(package, "sha256").hexdigest() != digest:
                print(t("startmenu.umu_digest_mismatch"))
                yield None, None, 1
                return
            package.seek(0)
            yield package, verified, 0


# Runs as root (umu-launcher and ChatGPT): argv is the RPM path, the expected SHA-256, the size limit, the
# message for a file that is not what was verified, the message for an I/O failure and the install command
# (the verified private copy is appended to it). The path is in a directory the user controls, so nothing
# from there is trusted: it is opened without following a link, must be a regular file within the limit (a
# FIFO or a device would block it or fill the disk) and is streamed in chunks, never whole in memory, into a
# directory that root creates in a fixed place (TMPDIR is ignored) while its SHA-256 is computed; dnf5 gets
# a clean environment (fixed PATH, locale variables and TERM kept) and only that copy. A hangup, a
# termination or Ctrl-C while copying removes the directory and leaves quietly; the first one to arrive
# swallows all of them before it raises, and once the copy phase ends, however it ends (also with an exit
# for a file that is not what was verified), they are swallowed too (a handler, not SIG_IGN, which dnf5
# would inherit), so that none can interrupt the cleanup and leave the directory behind. They are blocked
# while the directory is created, so that none lands between its creation and the cleanup being armed.
# Before dnf5 runs they are ignored, which dnf5 does inherit: sudo relays them to it and a handler would
# be reset on exec, so a closed terminal would end the transaction half way. The script waits for it.
# No backslash: the script is a normal string.
RPM_INSTALL_SCRIPT = """import hashlib, os, signal, stat, subprocess, sys, tempfile
source, digest, limit, changed, failed, *command = sys.argv[1:]
limit = int(limit)
signals = (signal.SIGHUP, signal.SIGINT, signal.SIGTERM)
def swallow():
    for number in signals:
        signal.signal(number, lambda number, frame: None)
def leave(number, frame):
    swallow()
    sys.exit(128 + number)
for number in signals:
    signal.signal(number, leave)
try:
    descriptor = os.open(source, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
except OSError:
    sys.exit(changed)
environment = {"PATH": "/usr/bin:/usr/sbin",
               **{key: value for key, value in os.environ.items()
                  if key in ("LANG", "LANGUAGE", "TERM") or key.startswith("LC_")}}
try:
    with os.fdopen(descriptor, "rb") as original:
        if not stat.S_ISREG(os.fstat(original.fileno()).st_mode):
            sys.exit(changed)
        before = signal.pthread_sigmask(signal.SIG_BLOCK, signals)
        with tempfile.TemporaryDirectory(dir="/var/tmp", prefix="swayshell-rpm-") as directory:
            signal.pthread_sigmask(signal.SIG_SETMASK, before)
            copy = os.path.join(directory, "package.rpm")
            total = 0
            hasher = hashlib.sha256()
            try:
                with open(os.open(copy, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o400), "wb") as private:
                    while chunk := original.read(min(1048576, limit + 1 - total)):
                        total += len(chunk)
                        if total > limit:
                            sys.exit(changed)
                        hasher.update(chunk)
                        private.write(chunk)
                if hasher.hexdigest() != digest:
                    sys.exit(changed)
            finally:
                swallow()
            for number in signals:
                signal.signal(number, signal.SIG_IGN)
            status = subprocess.Popen([*command, copy], env=environment).wait()
            sys.exit(128 - status if status < 0 else status)
except OSError:
    sys.exit(failed)
"""


def install_umu_rpm():
    fedora = os_release().get("VERSION_ID", "")
    arch = os.uname().machine
    digest = UMU_RPM_SHA256.get((fedora, arch))
    if not digest:
        return install_umu_zipapp()
    context = dnf_install_context()
    if context is None or not all(map(available, (CURL, RPM, SUDO))):
        print(t("startmenu.maintenance_unavailable"))
        return 1
    _, repos = context
    filename = f"umu-launcher-{UMU_VERSION}.fc{fedora}.{arch}.rpm"
    with verified_umu_asset(filename, digest) as (package, verified, error):
        if error:
            return error
        path = Path(package.name)
        fd = package.fileno()
        info = subprocess.run(  # noqa: S603 - fixed RPM query on the verified open package
            [RPM, "-qp", "--queryformat", "%{NAME}\n%{VERSION}\n%{RELEASE}\n%{ARCH}\n", f"/proc/self/fd/{fd}"],
            pass_fds=(fd,), capture_output=True, text=True, errors="replace", timeout=15, check=False,
        )
        fields = info.stdout.splitlines()
        if (info.returncode or len(fields) != 4 or fields[:2] != ["umu-launcher", UMU_VERSION]
                or not fields[2].endswith(f".fc{fedora}") or fields[3] != arch):
            print(t("startmenu.umu_rpm_metadata_mismatch"))
            return 1

        # dnf5 reopens the package by path after sudo: as root, copy it into a private directory and
        # check the SHA-256 there, so that only the verified bytes are installed.
        args = [SUDO, "--", "/usr/bin/python3", "-I", "-c", RPM_INSTALL_SCRIPT, str(path), digest,
                str(UMU_RPM_MAX_BYTES), t("startmenu.umu_rpm_changed"), t("startmenu.rpm_copy_failed"), DNF5,
                *DNF_OPTIONS, f"--repo={','.join(repos)}",
                "--exclude=kernel,kernel-*", "--assumeyes", "install", "--"]

        def recheck():
            if component_available("umu") or dnf_install_context() != context:
                return None
            current = path.lstat()
            if os.path.samestat(verified, current) and verified.st_ctime_ns == current.st_ctime_ns:
                return args
            return None

        return confirm_command(args, COMPONENTS["umu"][1], "startmenu.source_umu_release", recheck,
                               install=True, source_args={"digest": digest})


def install_umu_zipapp():
    if os.path.lexists(UMU_ZIPAPP) or not all(map(available, (CURL, INSTALL, SUDO))):
        print(t("startmenu.maintenance_unavailable"))
        return 1
    filename = f"umu-launcher-{UMU_VERSION}-zipapp.tar"
    with verified_umu_asset(filename, UMU_ZIPAPP_SHA256) as (package, verified, error):
        if error:
            return error
        # Keep the verified executable immutable while sudo copies it into place.
        fd = os.memfd_create("umu-run", os.MFD_CLOEXEC | os.MFD_ALLOW_SEALING)
        with os.fdopen(fd, "wb") as payload:
            try:
                with tarfile.open(fileobj=package, mode="r:") as archive:
                    member = archive.getmember("umu/umu-run")
                    if member.type not in (tarfile.REGTYPE, tarfile.AREGTYPE):
                        raise tarfile.ReadError(member.name)
                    with archive.extractfile(member) as source:
                        shutil.copyfileobj(source, payload)
            except (tarfile.TarError, KeyError):
                print(t("startmenu.umu_zipapp_invalid"))
                return 1
            if os.fstat(package.fileno()).st_ctime_ns != verified.st_ctime_ns:
                print(t("startmenu.umu_digest_mismatch"))
                return 1
            payload.flush()
            fcntl.fcntl(fd, fcntl.F_ADD_SEALS,
                        fcntl.F_SEAL_WRITE | fcntl.F_SEAL_GROW | fcntl.F_SEAL_SHRINK | fcntl.F_SEAL_SEAL)
            args = [SUDO, "--", INSTALL, "-DT", "-m", "0755", "--", f"/proc/{os.getpid()}/fd/{fd}", UMU_ZIPAPP]
            return confirm_command(args, COMPONENTS["umu"][1], "startmenu.source_umu_zipapp",
                                   lambda: None if os.path.lexists(UMU_ZIPAPP) or available(UMU) else args,
                                   install=True, source_args={"digest": UMU_ZIPAPP_SHA256})


def ensure_component(component):
    if component_available(component):
        return 0
    if component == "umu" and distribution() == "fedora":
        result = install_umu_rpm()
    else:
        context = package_context(True)
        source = "startmenu.source_local" if context is None else package_source(context)
        result = confirm_command(component_command(component), COMPONENTS[component][1], source,
                                 lambda: component_command(component), install=True)
    return 1 if result == 0 and not component_available(component) else result


def package_source(context):
    return "startmenu.source_fedora" if context[0] == DNF5 else "startmenu.source_arch"


def valid_package(name, backend, installing):
    if not isinstance(name, str) or not PACKAGE_NAME.fullmatch(name):
        return False
    if not installing and (name.casefold() in CORE_PACKAGES or CORE_PACKAGE_FAMILIES.fullmatch(name.casefold())):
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


def package_names(context, installing, targets=(), *, user_only=False, cache_only=False, report_omitted=True):
    listing, _ = query_commands(context, installing, user_only=user_only)
    backend = context[0]
    if backend == DNF5 and not user_only:
        if cache_only:
            listing = (DNF5, "--cacheonly", *listing[1:])
        if targets:
            listing += ("--", *targets)
        rows = (line.split() for line in probe(*listing, timeout=90).splitlines())
        # DNF5 list outputs NAME.ARCH, version and repository in the C locale.
        names = (fields[0].rpartition(".")[0] for fields in rows
                 if len(fields) == 3 and (not installing or fields[2] in context[1]))
    else:
        names = probe(*listing, timeout=15).splitlines()
    names = set(names) - {""}
    if report_omitted and not installing and not targets:
        omitted = sum(not PACKAGE_NAME.fullmatch(name) for name in names)
        if omitted:
            print(t("startmenu.packages_omitted", count=omitted), flush=True)
    return {name for name in names if valid_package(name, backend, installing)}


def foreign_package_names():
    return {name for name in probe(PACMAN, "-Qmq", timeout=15).splitlines()
            if valid_package(name, PACMAN, False)}


class RemovalPreviewError(Exception):
    """The package manager could not simulate a removal, so there is nothing to approve."""

    message = "startmenu.removal_preview_failed"


class ArchRemovalPreviewError(RemovalPreviewError):
    """Pacman could not produce a removal transaction to validate."""

    message = "startmenu.arch_removal_preview_failed"


def package_command(context, installing, targets, names, *, assume_yes=False, keep_dependencies=False, only=None):
    """only: what swayshell installed for a catalog tool; a removal may never reach beyond it."""
    backend, repos = context

    def valid(name):
        # A recorded target (python3-pip) is not held back by the filter of the free package picker.
        return (only is not None and name in targets) or valid_package(name, backend, installing)

    if not targets or any(not valid(name) or name not in names for name in targets):
        return None
    if backend == DNF5:
        scope = f"--repo={','.join(repos)}" if installing else "--disable-repo=*"
        operation = "install" if installing else "remove"
        base = (DNF5, *DNF_OPTIONS, scope)
        if not installing and keep_dependencies:
            base += ("--setopt=clean_requirements_on_remove=False",)
        if not installing:
            # Keep protected packages visible in the transaction printed by --assumeno.
            output = probe(*base, "--color=never", "remove", "--assumeno", "--", *targets,
                           timeout=15, accepted_exit_codes=(0, 1))
            table, summary, _ = output.partition("\nTransaction Summary:\n")
            if not summary:
                raise RemovalPreviewError
            rows = (line.split(None, 1) for line in table.splitlines())
            transaction = {fields[0] for fields in rows if fields and PACKAGE_NAME.fullmatch(fields[0])}
            if only is not None:
                # Package rows are indented; the table and section headers are not.
                transaction = {fields[0] for line in table.splitlines()
                               if line.startswith(" ") and (fields := line.split())}
            if (not transaction.issuperset(targets)
                    or (only is not None and not transaction <= only)
                    or any(not valid(name) for name in transaction)):
                return None
        consent = ("--assumeyes",) if assume_yes else ()
        return [SUDO, "--", *base, "--exclude=kernel,kernel-*", *consent, operation, "--", *targets]
    operation = "-S" if installing else "-R" if keep_dependencies else "-Rns"
    # Include dependent packages in the kernel check, in particular for recursive removals.
    # Pacman forbids --nosave with --print. --nosave only controls .pacsave files.
    dry_run = "-S" if installing else "-R" if keep_dependencies else "-Rs"
    transaction = set(probe(PACMAN, dry_run, "--print", "--print-format", "%n", "--", *targets,
                            timeout=15).splitlines())
    if not transaction and not installing:
        raise ArchRemovalPreviewError
    if (not transaction or (not installing and not transaction.issuperset(targets))
            or (only is not None and not transaction <= only)
            or any(not valid(name) for name in transaction)):
        return None
    consent = ("--noconfirm",) if assume_yes else ()
    return [SUDO, "--", PACMAN, operation, *consent, "--", *targets]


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


EXECUTABLE_SUFFIXES = (".exe", ".msi")
SKIPPED_DIRECTORIES = frozenset(
    {".git", "node_modules", ".var", ".cache", ".local", ".config", ".steam", ".wine", "snap", "proc"}
)
STEAM_LIBRARY = Path(".local/share/Steam/steamapps/common")
FLATPAK_STEAM_LIBRARY = Path(".var/app") / STEAM / STEAM_LIBRARY
STEAM_NOISE = ("proton", "ge-proton")


def current_user():
    try:
        return pwd.getpwuid(os.getuid()).pw_name
    except KeyError:
        return os.environ.get("USER", "")


def search_roots(home=None, base=Path("/"), user=None):
    """Roots to scan: external disks and the game libraries before the home."""
    home = Path.home() if home is None else Path(home)
    user = user or current_user()
    parents = [base / "run/media" / user, base / "media" / user] if user else []
    parents.append(base / "mnt")
    roots = []
    for parent in parents:
        try:
            roots += sorted(child for child in parent.iterdir() if child.is_dir())
        except OSError:
            continue
    for library in (home / STEAM_LIBRARY, home / FLATPAK_STEAM_LIBRARY):
        if library.is_dir():
            roots.append(library)
    return [*roots, home]


def steam_noise(name):
    """Compatibility tool builds and bundled redists hold no user program."""
    lowered = name.casefold()
    return lowered == "_commonredist" or lowered.startswith(STEAM_NOISE)


def in_steam_library(path):
    """True for a folder at or below any ``.../steamapps/common`` game library."""
    parts = Path(path).parts
    return any(parts[index:index + 2] == ("steamapps", "common") for index in range(len(parts) - 1))


def executable_candidates(roots, max_depth=8, limit=5000, timeout=10.0, clock=time.monotonic, home=None):
    """Absolute .exe/.msi paths under the roots, without following symlinks.

    Hidden directories and the internal ones are pruned only under the home;
    external disks are scanned as they are. Inside any game library folder
    (``.../steamapps/common``) the compatibility tool builds and the bundled
    redists are skipped wherever the disk is mounted. Only the first
    ``max_depth`` directory levels, the root included, are scanned, and the
    walk is sorted so the scan is deterministic. Each root has its own
    ``limit`` of results and its own ``timeout`` seconds, so one slow disk
    cannot starve the other roots; a root cut short is reported on the standard
    error. Broken symlinks are ignored and the results are deduplicated by the
    file real path.
    """
    home = Path.home() if home is None else Path(home)
    found = []
    seen = set()
    walked = set()
    for root in roots:
        base = os.path.abspath(os.fspath(root))
        identity = os.path.realpath(base)
        if identity in walked or not os.path.isdir(base):
            continue
        walked.add(identity)
        internal = Path(base).is_relative_to(home)
        deadline = clock() + timeout
        taken = 0
        for current, dirnames, filenames in os.walk(base, followlinks=False):
            if clock() >= deadline:
                print(t("startmenu.exe_search_timeout", path=base, seconds=f"{timeout:g}"), file=sys.stderr)
                break
            relative = os.path.relpath(current, base)
            depth = 0 if relative == os.curdir else relative.count(os.sep) + 1
            library = in_steam_library(current)
            dirnames[:] = [] if depth + 1 >= max_depth else sorted(
                name for name in dirnames
                if (not internal or (not name.startswith(".") and name not in SKIPPED_DIRECTORIES))
                and not (library and steam_noise(name))
            )
            for name in sorted(filenames):
                if taken >= limit:
                    break
                candidate = os.path.join(current, name)
                if not name.lower().endswith(EXECUTABLE_SUFFIXES) or not os.path.isfile(candidate):
                    continue
                real = os.path.realpath(candidate)
                if real in seen:
                    continue
                seen.add(real)
                found.append(candidate)
                taken += 1
            if taken >= limit:
                print(t("startmenu.exe_search_limit", path=base, limit=limit), file=sys.stderr)
                break
    return found


def select_executable(home=None):
    if not available(FZF):
        raise CatalogError("startmenu.fzf_missing")
    candidates = executable_candidates(search_roots(home=home), home=home)
    if not candidates:
        print(t("startmenu.exe_not_found"))
        if sys.stdin.isatty() and sys.stdout.isatty():
            try:
                input(t("startmenu.exe_search_pause"))
            except (EOFError, KeyboardInterrupt):
                pass
        return None
    # fzf reads NUL separated absolute paths from stdin. No shell, fixed argv.
    result = subprocess.run(  # noqa: S603 - absolute fzf executable and fixed picker options
        [FZF, "--read0", "--print0", "-i", "--header", t("startmenu.exe_path")],
        input=b"".join(os.fsencode(path) + b"\0" for path in candidates),
        cwd=Path.home(), stdout=subprocess.PIPE, env=picker_environment(), check=False,
    )
    if result.returncode not in {0, 1, 130}:
        raise CatalogError("startmenu.maintenance_exec_failed")
    if result.returncode != 0 or not result.stdout.endswith(b"\0"):
        return None
    selected = Path(os.fsdecode(result.stdout[:-1]))
    return selected if selected.is_absolute() else Path.home() / selected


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


def execute_packages(action, targets=()):
    if action == "remove-aur" and not is_arch():
        return 2
    installing = action in {"install", "install-packages"}
    if installing and not targets and (result := ensure_component("fzf")) != 0:
        return result
    if not installing and not targets and not available(FZF):
        print(t("startmenu.fzf_missing"))
        return 1
    query_options = {"user_only": True} if action in {"remove", "remove-user-packages"} else {}
    context = package_context(installing)
    if action == "remove-aur" and (not context or context[0] != PACMAN):
        return 2
    if not context:
        print(t("startmenu.official_packages_unavailable" if installing else "startmenu.packages_unavailable"))
        return 1
    if not available(SUDO):
        print(t("startmenu.terminal_missing"))
        return 1

    def installed_candidates():
        if action == "remove-aur":
            return foreign_package_names()
        return package_names(context, installing, targets, **query_options)

    names = installed_candidates()
    if not names:
        print(t("startmenu.packages_unavailable"))
        return 1
    targets = targets or select_packages(context, installing, names)
    if not targets:
        return None
    args = package_command(context, installing, targets, names, assume_yes=installing)

    def recheck():
        if package_context(installing) != context:
            return None
        return package_command(context, installing, targets, installed_candidates(), assume_yes=installing)

    source = ("startmenu.source_installed" if not installing else
              "startmenu.source_fedora" if context[0] == DNF5 else "startmenu.source_arch")
    return confirm_command(args, t(ACTIONS[action]), source, recheck)


class CatalogError(Exception):
    """A catalog operation failed with a message key for the terminal."""


def aur_helper():
    if distribution() == "arch":
        return next((helper for helper in AUR_HELPERS if available(helper)), None)
    return None


def recipe_files(directory):
    """Every file of a cloned recipe as (name, text), PKGBUILD last, to show before it is built.

    Makepkg and Pacman can run any of them, so nothing is cut or stripped: a recipe that cannot be shown
    exactly and whole raises CatalogError. That includes what cannot be seen but a recipe can act on:
    blanks at the end of a name or a line, a missing newline at the end of a file, execute permission,
    and empty directories (a Git submodule leaves one), whose names a recipe can read.
    """
    refused = CatalogError("startmenu.aur_recipe_unsafe")
    files, size = [], 0
    try:
        for path in directory.rglob("*"):
            relative = path.relative_to(directory)
            mode = path.lstat().st_mode
            if stat.S_ISDIR(mode):
                # The name of any other directory is shown as part of the names of its files.
                if not any(path.iterdir()):
                    raise refused
                continue
            name = relative.as_posix()
            if (not stat.S_ISREG(mode) or mode & 0o111 or not RECIPE_CHARACTERS.issuperset(name)
                    or name.endswith(" ")):
                raise refused
            with path.open("rb") as stream:
                data = stream.read(RECIPE_MAX_BYTES + 1)
            size += len(name) + len(data)
            if size > RECIPE_MAX_BYTES:
                raise refused
            text = data.decode("utf-8")
            if (not RECIPE_CHARACTERS.issuperset(text.replace("\t", "").replace("\n", ""))
                    or (text and not text.endswith("\n"))
                    or any(line.endswith((" ", "\t")) for line in text.split("\n"))):
                raise refused
            files.append((name, text))
    except (OSError, UnicodeDecodeError) as error:
        raise refused from error
    if not any(name == "PKGBUILD" for name, _ in files):
        raise refused
    return sorted(files, key=lambda item: (item[0] == "PKGBUILD", item[0]))


def recipe_rows(files, columns):
    """The terminal rows that show those files, none wider than the columns.

    Long lines are wrapped here so that every row starts with a mark the recipe cannot choose: "= " before
    a file name, "| " before each of its lines and "+ " before the rest of either. A wrapped row ends with
    RECIPE_WRAPPED, so that a blank before the break is seen, and tabs are told apart from spaces. More
    rows than the terminal keeps raise CatalogError.
    """
    width = max(columns - 3, 1)
    rows = []
    for name, text in files:
        for mark, line in (("= ", name), *(("| ", line) for line in text.splitlines())):
            line = line.replace("\t", RECIPE_TAB)
            rows.extend((mark if start == 0 else "+ ") + line[start:start + width]
                        + (RECIPE_WRAPPED if start + width < len(line) else "")
                        for start in range(0, len(line) or 1, width))
    if len(rows) > RECIPE_MAX_ROWS:
        raise CatalogError("startmenu.aur_recipe_unsafe")
    return rows


def ensure_aur_helper():
    if aur_helper():
        return 0
    context = package_context(True)
    if not context or context[0] != PACMAN or not available(SUDO):
        raise CatalogError("startmenu.aur_helper_missing")
    if "yay" in package_names(context, True, ("yay",)):
        return ensure_component("yay")
    packages = ["git", "base-devel"]

    def prerequisites():
        return (package_command(context, True, packages, package_names(context, True, packages), assume_yes=True)
                if package_context(True) == context else None)

    if not available(GIT) or not probe(PACMAN, "-Qq", "--", "base-devel"):
        result = confirm_command(prerequisites(), "Git + base-devel", package_source(context), prerequisites, install=True)
        if result != 0:
            return result
    with tempfile.TemporaryDirectory(prefix="swayshell-aur-") as temporary:
        directory = Path(temporary) / "yay"
        args = [GIT, "clone", "--depth=1", "--", "https://aur.archlinux.org/yay.git", str(directory)]
        result = confirm_command(args, "yay", "startmenu.source_aur", lambda: args, warning="startmenu.aur_warning")
        if result != 0:
            return result
        # The history holds text chosen with the recipe that is never shown (`git log` reads it).
        try:
            shutil.rmtree(directory / ".git")
        except OSError as error:
            raise CatalogError("startmenu.aur_recipe_unsafe") from error
        # Give the user the recipe and a separate decision before Makepkg interprets it.
        # At most 80 columns, so that a window made narrower afterwards has less to wrap again.
        rows = recipe_rows(recipe_files(directory), min(shutil.get_terminal_size().columns, 80))
        print(t("startmenu.aur_recipe_legend"))
        print("\n".join(rows))
        if not confirm("startmenu.aur_build_helper"):
            return None
        with interrupt_held():  # --install ends in a pacman transaction
            result = subprocess.run(  # noqa: S603 - fixed makepkg argv, run only after the user confirms
                [MAKEPKG, "--syncdeps", "--install"], cwd=directory, check=False)
        return result.returncode if result.returncode or aur_helper() else 1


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


def flatpak_icon_dirs(scope):
    base = (xdg_dir("XDG_DATA_HOME", ".local/share").with_name("flatpak")
            if scope == "--user" else Path("/var/lib/flatpak"))
    icons = base / "appstream" / "flathub" / platform.machine() / "active" / "icons"
    return (icons / "64x64", icons / "128x128")


def flatpak_app_icon(scope, app_id):
    for directory in flatpak_icon_dirs(scope):
        for filename in (f"{app_id}.png", f"{app_id}.desktop.png"):
            path = directory / filename
            if not path.is_symlink() and path.is_file():
                return path.as_uri()
    return ""


def flatpak_install_entries():
    scope = flathub_scope()
    if not scope:
        return {}
    output = probe(FLATPAK, "remote-ls", scope, "--app", "--arch=" + platform.machine(),
                   "--columns=ref,name,description", "--", "flathub", timeout=60,
                   error_key="startmenu.flathub_query_failed")
    cached = {}
    for directory in flatpak_icon_dirs(scope):
        for path in directory.glob("*.png"):
            if not path.is_symlink() and path.is_file():
                cached.setdefault(path.stem.removesuffix(".desktop"), path.as_uri())
    entries = {}
    for row in output.splitlines():
        fields = row.split("\t", 2)
        ref = fields[0]
        if ref.count("/") == 2:
            ref = f"app/{ref}"
        if len(ref) > 512 or ".." in ref or not FLATPAK_REF.fullmatch(ref):
            continue
        app_id = ref.split("/")[1]
        name = plain_text(fields[1], 80).strip() if len(fields) > 1 else ""
        if not name or name == app_id:
            name = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", app_id.rsplit(".", 1)[-1]).replace("_", " ")
        summary = plain_text(fields[2], 140).strip() if len(fields) > 2 else ""
        entries[ref] = {"ref": ref, "name": name[:80], "summary": summary}
        icon = cached.get(app_id) or cached.get(app_id.removesuffix(".desktop"))
        if icon:
            entries[ref]["icon"] = icon
    return dict(sorted(entries.items(), key=lambda item: (item[1]["name"].casefold(), item[0])))


def ensure_flathub():
    result = ensure_component("flatpak")
    if result != 0 or flathub_scope():
        return result
    return execute("add-flathub", "")


def flatpak_app_command(ref, scope):
    return [FLATPAK, "install", scope, "--", "flathub", ref]


def install_flatpak_app(ref, entry, *, warning=""):
    scope = flathub_scope()
    if not scope:
        raise CatalogError("startmenu.flathub_missing")
    args = flatpak_app_command(ref, scope)
    source = "startmenu.source_flathub" if scope == "--user" else "startmenu.source_flathub_system"
    return confirm_command(args, f"{t(ACTIONS['install-flatpak-app'])} — {entry['name']}", source,
                           lambda: args if flathub_scope() == scope else None, warning=warning)


def tool_removal(name, scope):
    ref = TOOL_FLATPAKS[name]
    if scope not in FLATPAK_SCOPES or not available(FLATPAK):
        return None
    if not probe(FLATPAK, "info", scope, "--show-ref", "--", ref):
        return None
    return [FLATPAK, "uninstall", scope, "--", ref]


def localsend_removal(scope):
    return tool_removal("localsend", scope)


def tool_record_path():
    return xdg_dir("XDG_STATE_HOME", ".local/state") / "installed-tools.json"


def owned_tools():
    """What swayshell installed, by tool. An unreadable or unexpected record owns nothing."""
    try:
        descriptor = os.open(tool_record_path(), os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(descriptor, "rb") as source:
            if not stat.S_ISREG(os.fstat(source.fileno()).st_mode):
                return {}
            raw = source.read(TOOL_RECORD_LIMIT + 1)
        data = json.loads(raw) if len(raw) <= TOOL_RECORD_LIMIT else {}
        entries = data["tools"].items()
    except (OSError, ValueError, RecursionError, KeyError, TypeError, AttributeError):
        return {}
    owned = {}
    for name, entry in entries:
        if name not in CATALOG_TOOLS or not isinstance(entry, dict):
            continue
        if name in TOOL_FALLBACK_FLATPAKS and entry.get("flatpak") in FLATPAK_SCOPES:
            owned[name] = {"flatpak": entry["flatpak"]}
            continue
        packages, added = entry.get("packages"), entry.get("added")
        if not isinstance(packages, list) or not isinstance(added, list):
            continue
        # Only the packages of this tool can ever be named as removal targets.
        allowed = {*CATALOG_TOOLS[name][1], *CATALOG_TOOLS[name][2]}
        packages = [value for value in packages if isinstance(value, str) and value in allowed]
        if packages:
            owned[name] = {"packages": packages,
                           "added": [value for value in added
                                     if isinstance(value, str) and PACKAGE_NAME.fullmatch(value)]}
    return owned


def record_tool(name, entry):
    """Store (or with None forget) what swayshell installed for a tool."""
    owned = owned_tools()
    if entry is None:
        owned.pop(name, None)
    else:
        owned[name] = entry
    try:
        atomic_json(tool_record_path(), {"version": 1, "tools": owned})
    except (OSError, ValueError):
        print(t("startmenu.tool_record_failed"))


def installed_package_set():
    """Every installed package name; empty when the database cannot be read."""
    context = package_context(False)
    if not context:
        return set()
    query = (RPM, "-qa", "--qf", "%{NAME}\\n") if context[0] == DNF5 else (PACMAN, "-Qq")
    return set(probe(*query, timeout=15).split())


def tool_supported(name):
    return name not in TOOL_ARCHITECTURES or platform.machine() in TOOL_ARCHITECTURES[name]


def tool_present(name):
    binaries = CATALOG_TOOLS[name][0]
    return (any if name in BROWSER_TOOLS else all)(map(available, binaries))


def installed_tools():
    owned = owned_tools()
    return [name for name in CATALOG_TOOLS if tool_present(name) or "flatpak" in owned.get(name, {})]


def removable_tools():
    owned = owned_tools()
    installed = installed_package_set() if any("packages" in entry for entry in owned.values()) else set()
    return {name for name, entry in owned.items()
            if (tool_flatpak_removal(name, entry["flatpak"]) if "flatpak" in entry
                else installed.intersection(entry["packages"]) - CORE_PACKAGES)}


def tool_flatpak_removal(name, scope):
    ref = TOOL_FALLBACK_FLATPAKS[name]
    if not available(FLATPAK) or not probe(FLATPAK, "info", scope, "--show-ref", "--", ref):
        return None
    return [FLATPAK, "uninstall", scope, "--", ref]


def tool_package_removal(name):
    """The command that removes only what swayshell installed for this tool, or None."""
    entry = owned_tools().get(name)
    if not entry:
        return None
    if "flatpak" in entry:
        return tool_flatpak_removal(name, entry["flatpak"])
    context = package_context(False)
    if not context or not available(SUDO):
        return None
    installed = installed_package_set()
    targets = [value for value in entry["packages"] if value in installed and value not in CORE_PACKAGES]
    if not targets:
        return None
    only = {*targets, *entry["added"]}
    # Unused dependencies go too only if all of them came with our install; otherwise they stay.
    return (package_command(context, False, targets, set(targets), only=only)
            or package_command(context, False, targets, set(targets), keep_dependencies=True, only=only))


def catalog_tool_label(name):
    return t(f"startmenu.tool_{name.replace('-', '_')}")


def execute_catalog_tool_flatpak(name):
    label = catalog_tool_label(name)
    if any(tool_flatpak_removal(name, scope) for scope in FLATPAK_SCOPES):
        say("startmenu.tool_already_installed", name=label)
        return 0
    if (result := ensure_flathub()) != 0:
        return result
    scope = flathub_scope()
    warning = "startmenu.browser_unverified_warning" if name in TOOL_UNVERIFIED_FLATPAKS else ""
    result = install_flatpak_app(TOOL_FALLBACK_FLATPAKS[name], {"name": label}, warning=warning)
    if result == 0:
        record_tool(name, {"flatpak": scope})
    return result


def execute_catalog_tool_install(name):
    _, fedora, arch = CATALOG_TOOLS[name]
    label = catalog_tool_label(name)
    if tool_present(name):
        say("startmenu.tool_already_installed", name=label)
        return 0
    if not tool_supported(name):
        print(t("startmenu.tool_arch_unsupported", name=label))
        return 1
    # No declared package for this distribution: an empty package list must not read as installed.
    if name in TOOL_FALLBACK_FLATPAKS and {"fedora": fedora, "arch": arch}.get(distribution()) == ():
        return execute_catalog_tool_flatpak(name)
    context = package_context(True)
    if context is None:
        print(t("startmenu.official_packages_unavailable"))
        return 1
    if not available(SUDO):
        print(t("startmenu.terminal_missing"))
        return 1
    before = installed_package_set()
    if not before:
        # Without the list there is no telling afterwards what was ours.
        print(t("startmenu.packages_unavailable"))
        return 1
    missing = [value for value in (fedora if context[0] == DNF5 else arch) if value not in before]
    if not missing:
        say("startmenu.tool_already_installed", name=label)
        return 0

    def install_args():
        nonlocal before
        before = installed_package_set()
        if package_context(True) != context or not before or before.intersection(missing):
            return None
        return package_command(context, True, missing, set(missing), assume_yes=True)

    args = package_command(context, True, missing, set(missing), assume_yes=True)
    warning = "startmenu.cybersecurity_warning" if name in CYBERSECURITY_TOOLS else ""
    result = confirm_command(args, label, package_source(context), install_args, warning=warning, install=True)
    if result != 0:
        return result
    after = installed_package_set()
    previous = owned_tools().get(name, {})
    ours = {value for value in previous.get("packages", []) if value in after} | after.intersection(missing)
    added = {value for value in previous.get("added", []) if value in after} | (after - before)
    if ours:
        record_tool(name, {"packages": sorted(ours), "added": sorted(added)})
    return 0


def execute_catalog_tool_removal(name):
    args = tool_package_removal(name)
    if not args:
        raise CatalogError("startmenu.tool_not_removable")
    scope = owned_tools()[name].get("flatpak")
    source = ("startmenu.source_installed" if not scope else
              "startmenu.source_flatpak_user" if scope == "--user" else "startmenu.source_flatpak_system")
    result = confirm_command(args, f"{t('startmenu.remove')} — {catalog_tool_label(name)}", source,
                             lambda: tool_package_removal(name))
    if result == 0:
        record_tool(name, None)
    return result


def execute_tool_install(name):
    return install_flatpak_app(TOOL_FLATPAKS[name], {"name": t(f"startmenu.{name}")},
                              warning=TOOL_WARNINGS.get(name, ""))


def execute_tool_removal(name):
    if not available(FLATPAK):
        raise CatalogError("startmenu.flatpak_missing")
    entries = {
        f"{t(f'startmenu.{name}')} · {flatpak_scope_label(scope)}": (scope, args)
        for scope in FLATPAK_SCOPES
        if (args := tool_removal(name, scope))
    }
    if not entries:
        raise CatalogError(f"startmenu.{name}_not_installed")
    if len(entries) > 1 and task_progress.active() is not None:
        def every():
            return [args for scope in FLATPAK_SCOPES if (args := tool_removal(name, scope))]

        return confirm_commands([args for _, args in entries.values()],
                                f"{t('startmenu.remove')} — {t(f'startmenu.{name}')}", "startmenu.source_installed",
                                every)
    label = next(iter(entries)) if len(entries) == 1 else pick_removal(entries)
    if label is None:
        return None
    scope, args = entries[label]
    source = "startmenu.source_flatpak_user" if scope == "--user" else "startmenu.source_flatpak_system"
    return confirm_command(args, f"{t('startmenu.remove')} — {label}", source,
                           lambda: tool_removal(name, scope))


def pick_flatpak():
    entries = flatpak_install_entries()
    if not entries:
        raise CatalogError("startmenu.no_results")
    rows = {f"{ref}\t{entry['name']}" + (f" — {entry['summary']}" if entry["summary"] else ""): entry
            for ref, entry in entries.items()}
    selected = pick_rows(["--delimiter=\t", "--with-nth=2..", "--no-sort", "--header",
                          t("startmenu.flatpak_install_picker")], rows)
    if len(selected) == 1 and selected[0] in rows:
        entry = rows[selected[0]]
        return install_flatpak_app(entry["ref"], entry)
    return None


def wellformed_web_url(url):
    # Saved shortcuts and downloaded links use these rules, so entries written earlier stay removable.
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


def valid_web_url(url):
    # A new shortcut: Chromium rewrites the rejected forms before naming the window, so its class would not match.
    if not wellformed_web_url(url):
        return False
    parsed = urlsplit(url)
    if "%2e" in parsed.path.lower() or {".", ".."} & set(parsed.path.split("/")):
        return False
    host = parsed.hostname
    try:
        if parsed.netloc.startswith("["):
            # Also excludes IPvFuture, zone identifiers and embedded IPv4.
            return "%" not in host and "." not in host and ipaddress.IPv6Address(host).ipv4_mapped is None
        # A numeric last label makes the whole host an IPv4 address for the browser.
        if re.fullmatch(r"[0-9]+|0x[0-9a-f]*", host.removesuffix(".").rsplit(".", 1)[-1]):
            return str(ipaddress.IPv4Address(host)) == host
    except ValueError:
        return False
    return True


def _is_public_ip(ip):
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return (ip.is_global and not ip.is_private and not ip.is_loopback and not ip.is_link_local
            and not ip.is_multicast and not ip.is_reserved and not ip.is_unspecified)


def public_addresses(host, port):
    """The addresses a host name resolves to when every one is public, else ().

    The favicon download connects to exactly these (curl --resolve), so the name is not resolved again.
    """
    host = host.rstrip(".").lower()
    if not host or host == "localhost" or host.endswith(".localhost"):
        return ()
    try:
        return (host,) if _is_public_ip(ipaddress.ip_address(host)) else ()
    except ValueError:
        pass
    # A number as last label is an address in another notation, not a name: curl and the resolver may differ.
    if re.fullmatch(r"[0-9]+|0x[0-9a-f]*", host.rsplit(".", 1)[-1]):
        return ()
    try:
        results = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except OSError:
        return ()
    addresses = []
    for _, _, _, _, sockaddr in results:
        try:
            ip = ipaddress.ip_address(sockaddr[0].split("%", 1)[0])
        except ValueError:
            return ()
        if not _is_public_ip(ip):
            return ()
        if str(ip) not in addresses:
            addresses.append(str(ip))
    return tuple(addresses)


def valid_favicon_url(url):
    if not wellformed_web_url(url):
        return False
    parsed = urlsplit(url)
    return bool(public_addresses(parsed.hostname or "", parsed.port or 443))


def local_addresses(host, port):
    """The addresses of a local network server: a private address, or a .local or .lan name that resolves
    only to private ones. Else (). Only for these does the favicon download accept any certificate."""
    host = host.rstrip(".").lower()
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        return (host,) if any(ip in network for network in LOCAL_NETWORKS) else ()
    if not host.endswith(LOCAL_SUFFIXES):
        return ()
    try:
        results = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except OSError:
        return ()
    addresses = []
    for _, _, _, _, sockaddr in results:
        try:
            ip = ipaddress.ip_address(sockaddr[0].split("%", 1)[0])
        except ValueError:
            return ()
        if ip.version == 6 and ip.is_link_local:
            continue  # mDNS answers with them too; they are never connected to.
        if not any(ip in network for network in LOCAL_NETWORKS):
            return ()
        if str(ip) not in addresses:
            addresses.append(str(ip))
    return tuple(addresses)


def valid_web_name(name):
    return (0 < len(name) <= 80 and name == name.strip() and any(char.isalnum() for char in name)
            and all(char.isalnum() or char in " .,!&'()+_-" for char in name))


def web_browser(*, chromium_only=False):
    browsers = CHROMIUM_BROWSERS if chromium_only else WEB_BROWSERS
    return next((browser for browser in browsers if available(browser)), None)


def web_app_id(url):
    return f"io.github.swayshell.WebApp.app{hashlib.sha256(url.encode()).hexdigest()[:32]}.desktop"


def web_app_window_class(url, browser):
    # Chromium names --app windows itself (--class does not apply), so the entry declares that same name.
    parsed = urlsplit(url)
    host = parsed.hostname
    if ":" in host:
        host = f"[{ipaddress.IPv6Address(host).compressed}]"
    prefix = "brave" if Path(browser).name.startswith("brave") else "chrome"
    path = parsed.path or "/"
    name = re.sub(r"[*/:]", "_", f"{host}_{path}")
    return f"{prefix}-{name}-Default"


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


def web_app_fields(directory_fd, app_id):
    if not WEB_ID.fullmatch(app_id):
        return None
    parser = configparser.ConfigParser(interpolation=None)
    parser.optionxform = str
    try:
        fd = os.open(app_id, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory_fd)
        with os.fdopen(fd, encoding="utf-8") as entry:
            info = os.fstat(entry.fileno())
            # A 2048 character URL is written three times; the icon path can be as long as PATH_MAX.
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_size > 16384:
                return None
            parser.read_string(entry.read(16385))
        fields = parser["Desktop Entry"]
        if parser.defaults() or fields.get(WEB_MARKER) != "true" or fields.get("Type") != "Application":
            return None
        name, url = fields["Name"], fields[f"{WEB_MARKER}URL"]
        if valid_web_name(name) and wellformed_web_url(url) and web_app_id(url) == app_id:
            return fields
    except (OSError, KeyError, UnicodeError, configparser.Error):
        return None
    return None


def read_web_app(directory_fd, app_id):
    fields = web_app_fields(directory_fd, app_id)
    return None if fields is None else fields["Name"]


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


def web_app_lacks_icon(url, directory_fd=None):
    """Whether the shortcut of a person's own URL kept the generic icon, so creating it again may replace it."""
    if url in PACKAGED_LAUNCHER_ICONS:
        return False
    if directory_fd is None:
        with open_app_directory(web_app_directory()) as fd:
            return fd is not None and web_app_lacks_icon(url, fd)
    fields = web_app_fields(directory_fd, web_app_id(url))
    return fields is not None and fields.get("Icon") == "web-browser"


def web_app_class_taken(directory_fd, app_id, window_class):
    # The taskbar ignores case and gives no icon when two entries claim the same window.
    wanted = window_class.lower()
    # Our own shortcuts count even when discovery drops them, as when their browser is missing.
    if directory_fd is not None and any((fields := web_app_fields(directory_fd, other)) is not None
                                        and fields.get("StartupWMClass", "").lower() == wanted
                                        for other in os.listdir(directory_fd) if other != app_id):
        return True
    # The catalog the taskbar reads also holds applications swayshell did not write.
    # It tries the file name without its extension before the declared class.
    return any(app["id"] != app_id
               and wanted in (app["id"].removesuffix(".desktop").lower(), app.get("startupClass", "").lower())
               for app in desktop_applications(os.environ))


def web_app_window_taken(url, browser):
    with open_app_directory(web_app_directory()) as fd:
        return web_app_class_taken(fd, web_app_id(url), web_app_window_class(url, browser))


def web_app_args(operation, *values):
    return ["/usr/bin/python3", "-B", str(Path(__file__).resolve()), "web-app", operation, "--", *values]


def web_app_command(installing, name_or_id, url="", *, required=False, chromium_only=False):
    if installing:
        browser = web_browser(chromium_only=True) if chromium_only else web_browser()
        if not browser:
            issue = "startmenu.cloud_gaming_chromium" if chromium_only else "startmenu.web_browser_missing"
        elif not valid_web_name(name_or_id):
            issue = "startmenu.web_app_name_invalid"
        elif not valid_web_url(url):
            issue = "startmenu.web_app_url_invalid"
        elif web_app_exists(url) and not web_app_lacks_icon(url):
            issue = "startmenu.web_app_exists"
        elif web_app_window_taken(url, browser):
            issue = "startmenu.web_app_window_taken"
        else:
            return web_app_args("create", name_or_id, url, browser)
        if required:
            raise CatalogError(issue)
        return None
    with open_app_directory(web_app_directory()) as fd:
        if fd is not None and read_web_app(fd, name_or_id):
            return web_app_args("remove", name_or_id)
    return None


def launcher_icon(url):
    """(extension, data) of the icon stored next to a new web launcher, or ("", b"") for the generic one.

    A catalog entry uses its packaged icon and never touches the network, even when that icon is missing.
    Only the launcher a person creates with their own URL downloads its favicon.
    """
    if entry_id := PACKAGED_LAUNCHER_ICONS.get(url):
        return bundled_icon_file(entry_id)
    if not available(CURL):
        return "", b""
    parsed = urlsplit(url)
    port = parsed.port or 443
    if addresses := local_addresses(parsed.hostname, port):
        return favicon(CURL, url, valid_web_url, LocalSite(parsed.hostname, port, addresses))
    return favicon(CURL, url, valid_favicon_url, public_addresses)


def web_app_mutation(arguments):
    directory = web_app_directory()
    try:
        if len(arguments) == 5 and arguments[:2] == ["create", "--"]:
            name, url, browser = arguments[2:]
            if not (valid_web_name(name) and valid_web_url(url) and browser in WEB_BROWSERS and available(browser)):
                return 2
            # Computed before anything is written, so a failure cannot leave an icon or entry behind.
            window_class = web_app_window_class(url, browser)
            # Keep temporary-file creation and cleanup in the directory we checked.
            extension, image = launcher_icon(url)
            app_id = web_app_id(url)
            icon_name = f".{app_id}{extension}"
            icon_path = str(directory / icon_name)
            # A desktop entry cannot name an icon whose path has a backslash or unprintable characters.
            usable_icon = bool(image) and icon_path.isprintable() and "\\" not in icon_path
            with open_app_directory(directory, create=True) as fd, tempfile.NamedTemporaryFile(
                mode="w", encoding="utf-8", dir=f"/proc/self/fd/{fd}",
            ) as entry:
                fcntl.flock(fd, fcntl.LOCK_EX)
                exists = os.path.lexists(f"/proc/self/fd/{fd}/{app_id}")
                # A shortcut left without icon is written again, and only once it can name an icon.
                if exists:
                    if not web_app_lacks_icon(url, fd):
                        raise FileExistsError(app_id)
                    if not usable_icon:
                        raise CatalogError("startmenu.web_app_icon_missing")
                if web_app_class_taken(fd, app_id, window_class):
                    raise CatalogError("startmenu.web_app_window_taken")
                icon = "web-browser"
                if usable_icon:
                    with tempfile.NamedTemporaryFile(dir=f"/proc/self/fd/{fd}") as icon_file:
                        icon_file.write(image)
                        icon_file.flush()
                        (Path(f"/proc/self/fd/{fd}") / icon_name).unlink(missing_ok=True)
                        os.link(Path(icon_file.name).name, icon_name, src_dir_fd=fd, dst_dir_fd=fd,
                                follow_symlinks=False)
                    icon = icon_path
                # Desktop Exec field codes use %% for a literal percent. The URL allowlist excludes quote escapes.
                exec_url = url.replace("%", "%%")
                entry.write(f'[Desktop Entry]\nType=Application\nName={name}\n'
                            f'Exec={browser} "--app={exec_url}" --profile-directory=Default\n'
                            f'Icon={icon}\nTerminal=false\nStartupWMClass={window_class}\n'
                            f'{WEB_MARKER}=true\n{WEB_MARKER}URL={url}\n')
                entry.flush()
                if exists:
                    os.replace(Path(entry.name).name, app_id, src_dir_fd=fd, dst_dir_fd=fd)
                    # Python 3.11 fails to close a temporary file whose name is gone: give it back.
                    os.link(app_id, Path(entry.name).name, src_dir_fd=fd, dst_dir_fd=fd, follow_symlinks=False)
                else:
                    os.link(Path(entry.name).name, app_id, src_dir_fd=fd, dst_dir_fd=fd, follow_symlinks=False)
            return 0
        if len(arguments) == 3 and arguments[:2] == ["remove", "--"]:
            app_id = arguments[2]
            with open_app_directory(directory) as fd:
                if fd is not None:
                    fcntl.flock(fd, fcntl.LOCK_EX)
                    if read_web_app(fd, app_id):
                        os.unlink(app_id, dir_fd=fd)
                        for extension in IMAGE_EXTENSIONS:
                            (Path(f"/proc/self/fd/{fd}") / f".{app_id}{extension}").unlink(missing_ok=True)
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


def removable_entries(action):
    """Flatpak or web app removals by a stable reference: (label, (command, source))."""
    if action == "remove-flatpak":
        return {f"{scope}:{ref}": (f"{ref} · {flatpak_scope_label(scope)}", entry)
                for (scope, ref), entry in flatpak_catalog(False).items()}
    return {app_id: (name, (web_app_args("remove", app_id), "startmenu.source_web_apps"))
            for app_id, name in web_app_entries().items()}


def web_app_url(app_id):
    with open_app_directory(web_app_directory()) as fd:
        fields = None if fd is None else web_app_fields(fd, app_id)
    return "" if fields is None else fields[f"{WEB_MARKER}URL"]


def removal_rows(action):
    """The rows of a removal list in the package window; None if it cannot be read."""
    if action not in PACKAGE_ACTIONS:
        rows = [{"ref": ref, "name": label} for ref, (label, _) in removable_entries(action).items()]
        if action == "remove-web-apps":
            # Two shortcuts may share a name. The short id goes first: a long address is cut.
            for row in rows:
                if url := web_app_url(row["ref"]):
                    row["summary"] = f"{row['ref'].rsplit('.app', 1)[-1][:8]} · {url}"
        return rows
    context = package_context(False)
    if not context or (action == "remove-aur" and context[0] != PACMAN):
        return None
    names = (foreign_package_names() if action == "remove-aur" else
             package_names(context, False, user_only=action == "remove-user-packages", report_omitted=False))
    return [{"ref": name, "name": name} for name in sorted(names, key=lambda name: (name.casefold(), name))]


def execute_selected_removal(action, value):
    """Remove what was picked in the package window."""
    if action in PACKAGE_ACTIONS:
        targets = value.split()
        if not 0 < len(targets) <= 100 or not all(PACKAGE_NAME.fullmatch(name) for name in targets):
            return 2
        return execute_packages(action, targets)
    selected = removable_entries(action).get(value)
    if selected is None:
        print(t("startmenu.no_results"))
        return 1
    label, (args, source) = selected

    def recheck():
        return args if removable_entries(action).get(value) == selected else None

    return confirm_command(args, f"{t(ACTIONS[action])} — {label}", source, recheck)


def install_web_app(action, name, url, *, warning="", chromium_only=False):
    browser_options = {"chromium_only": True} if chromium_only else {}
    if not web_browser(**browser_options):
        print(t("startmenu.cloud_gaming_chromium" if chromium_only else "startmenu.web_browser_missing"), flush=True)
        if (result := ensure_component("chromium-native" if chromium_only else "chromium")) != 0:
            return result
    args = web_app_command(True, name, url, required=True, **browser_options)
    title = name if action in CLOUD_GAMES else f"{t(ACTIONS[action])} — {name}"
    return confirm_command(args, title, "startmenu.source_web_apps",
                           lambda: web_app_command(True, name, url, required=True, **browser_options), warning=warning)


def execute_catalog(action, app=""):
    installing = action.startswith("install-")
    category = action.split("-", 1)[1]
    if category == "aur" and not is_arch():
        return 2
    if action == "install-flatpak-app":
        entry = flatpak_install_entries().get(app)
        return install_flatpak_app(app, entry) if entry else 2
    if action == "install-flatpak":
        if (result := ensure_flathub()) != 0 or (result := ensure_component("fzf")) != 0:
            return result
        return pick_flatpak()
    if action == "install-web-apps":
        # The window sends "address name"; only a terminal asks for them here.
        url, _, name = app.partition(" ")
        name = name if app else input(t("startmenu.web_name_prompt") + " ").strip()
        if not name and not app:
            return None
        if not valid_web_name(name):
            raise CatalogError("startmenu.web_app_name_invalid")
        url = url or input(t("startmenu.web_url_prompt") + " ").strip()
        if not url:
            return None
        # A refused address is said before Chromium is offered.
        if not valid_web_url(url):
            raise CatalogError("startmenu.web_app_url_invalid")
        if (result := ensure_component("chromium")) != 0:
            return result
        return install_web_app(action, name, url)
    if action == "install-messaging" and app == "whatsapp":
        return install_web_app(action, *MESSAGING[-1])
    if action == "install-messaging" and app:
        result = ensure_flathub()
        if result != 0:
            return result
    if (category == "flatpak" or (category == "messaging" and app and app != "whatsapp")) and not available(FLATPAK):
        print(t("startmenu.flatpak_missing"))
        return 1
    if category == "messaging" and installing:
        if app and app != "whatsapp" and not flathub_scope():
            raise CatalogError("startmenu.flathub_missing")
        if not app and not (available(FLATPAK) or web_browser()):
            raise CatalogError("startmenu.messaging_missing")
    if action == "install-aur" and (result := ensure_component("fzf")) != 0:
        return result
    if installing and not app and not available(FZF):
        print(t("startmenu.fzf_missing"))
        return 1
    if category == "aur":
        if (result := ensure_aur_helper()) != 0:
            return result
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
    if app and len(entries) > 1 and task_progress.active() is not None:
        if installing:
            # The window cannot show a picker: the first is the reference of the app itself.
            entries = dict(list(entries.items())[:1])
        else:
            def every():
                return [args for args, _ in catalog().values()]

            title = next((name for name, _ in MESSAGING if name.lower() == app), app)
            return confirm_commands([args for args, _ in entries.values()],
                                    f"{t(ACTIONS[action])} — {title}", "startmenu.source_installed", every)
    if app and len(entries) == 1:
        selected = list(entries)
    elif not installing:
        label = pick_removal(entries)
        selected = [label] if label is not None else []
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


def execute_task_manager(value=""):
    try:
        palette = palette_from_argument(value)
    except ValueError:
        return 2
    btop = task_manager_binary()
    if btop:
        return run_btop(btop, palette)
    if available(TOP):
        return subprocess.run([TOP], check=False).returncode  # noqa: S603 - fixed executable, no shell
    print(t("startmenu.maintenance_unavailable"))
    return 1


def native_games(actions, *, cache_only):
    context = package_context(True)
    if not context or not available(SUDO):
        return {}
    fedora = context[0] == DNF5
    packages = {name: GAMING_PACKAGES[name] for name in actions}
    candidates = sorted(packages.values())
    if not candidates:
        return {}
    names = package_names(context, True, candidates, cache_only=cache_only)
    source = "startmenu.source_fedora" if fedora else "startmenu.source_arch"
    entries = {action: (args, source) for action, name in packages.items()
               if (args := package_command(context, True, [name], names))}
    return entries


def steam_scopes():
    if not available(FLATPAK):
        return ()
    return tuple(scope for scope in FLATPAK_SCOPES
                 if probe(FLATPAK, "info", scope, "--show-ref", "--", GAMING_FLATPAKS["steam"]))


def gaming_catalog(action=None):
    catalog = dict.fromkeys((action,) if action else GAMING_ACTIONS)
    native = catalog.keys() & GAMING_PACKAGES.keys()
    if native:
        catalog.update(native_games(native, cache_only=action is None))
    if "battlenet" in catalog and available(LUTRIS):
        catalog["battlenet"] = ([LUTRIS, BATTLENET], "startmenu.source_lutris_battlenet")
    if "run-exe" in catalog and component_available("umu"):
        catalog["run-exe"] = (["/usr/bin/python3", "-IB", str(Path(exe_handler.__file__).resolve()), "open"],
                              "startmenu.source_umu")
    cloud = catalog.keys() & CLOUD_GAMES.keys()
    if cloud and (browser := web_browser(chromium_only=True)):
        for game in cloud:
            catalog[game] = (web_app_args("create", t(ACTIONS[game]), CLOUD_GAMES[game], browser),
                             "startmenu.source_web_apps")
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
                                         GAMING_FLATPAKS["proton-ge"]], source)
                break
    flathub_apps = catalog.keys() & GAMING_FLATHUB_APPS.keys()
    if flathub_apps and (scope := flathub_scope()):
        source = "startmenu.source_flathub" if scope == "--user" else "startmenu.source_flathub_system"
        for game in flathub_apps:
            catalog[game] = (flatpak_app_command(GAMING_FLATHUB_APPS[game], scope), source)
    return catalog


def game_command(action, path):
    entry = gaming_catalog(action)[action]
    if entry and action == "run-exe":
        if not path.is_file() or path.suffix.lower() not in {".exe", ".msi"} or unusable_text(str(path)):
            return None
        return [*entry[0], str(path)], entry[1]
    return entry


def corsair_rule_present():
    try:
        info = CORSAIR_RULE_PATH.lstat()
    except FileNotFoundError:
        return False
    if (not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or stat.S_IMODE(info.st_mode) != 0o644
            or info.st_size != len(CORSAIR_RULE) or CORSAIR_RULE_PATH.read_bytes() != CORSAIR_RULE.encode()):
        raise CatalogError("startmenu.corsair_rule_conflict")
    return True


def corsair_usb_devices():
    for device in Path("/sys/bus/usb/devices").glob("*"):
        try:
            if (device / "idVendor").read_text(encoding="ascii").strip() == "1b1c":
                yield str(device.resolve(strict=True))
        except (OSError, UnicodeError):
            continue


def install_corsair_hub():
    if not web_browser():
        print(t("startmenu.web_browser_missing"), flush=True)
        if (result := ensure_component("chromium")) != 0:
            return result
    name = t("startmenu.game_corsair_hub")
    app = web_app_command(True, name, CORSAIR_URL, required=True)
    present = corsair_rule_present()
    if not all(map(available, (PKEXEC, INSTALL, UDEVADM))):
        raise CatalogError("startmenu.corsair_udev_missing")
    write = [PKEXEC, INSTALL, "-m", "0644", "--", "/dev/stdin", str(CORSAIR_RULE_PATH)]
    reload_rules = [PKEXEC, UDEVADM, "control", "--reload-rules"]
    triggers = [[PKEXEC, UDEVADM, "trigger", "--action=add", "--subsystem-match=hidraw", "--parent-match=" + device]
                for device in sorted(set(corsair_usb_devices()))]
    commands = ([write] if not present else []) + [reload_rules, *triggers, app]
    with task_progress.copied_output() as shown:
        print(t("startmenu.corsair_warning"))
        print(CORSAIR_RULE.rstrip())
        for args in commands:
            print(t("startmenu.terminal_command", command=shlex.join(args)))
    if not confirm("startmenu.terminal_confirm", review=shown.getvalue()):
        return None
    if corsair_rule_present() != present or web_app_command(True, name, CORSAIR_URL, required=True) != app:
        return 1
    for args in commands:
        command = ([SYSTEMD_RUN, "--user", "--wait", "--pipe", "--quiet", "--collect",
                    "--expand-environment=no", "--service-type=exec", "--", *args]
                   if args[0] == PKEXEC else args)
        result = subprocess.run(  # noqa: S603 - fixed system executables, scoped sysfs paths and validated web app
            command, check=False,
            **({"input": CORSAIR_RULE.encode(), "stdout": subprocess.DEVNULL} if args == write else {}),
        )
        if result.returncode:
            return result.returncode
    return 0


def execute_game(action, chosen=""):
    if action == "corsair-hub":
        return install_corsair_hub()
    if action in CLOUD_GAMES:
        return install_web_app(action, t(ACTIONS[action]), CLOUD_GAMES[action],
                               warning="startmenu.cloud_gaming_compatibility", chromium_only=True)
    if action in GAMING_FLATHUB_APPS:
        warning = "startmenu.roblox_warning" if action == "roblox" else ""
        return install_flatpak_app(GAMING_FLATHUB_APPS[action], {"name": t(ACTIONS[action])}, warning=warning)
    path = None
    if action == "run-exe":
        for component in ("umu", "icoutils"):
            if (result := ensure_component(component)) != 0:
                return result
        if not exe_thumbnail.registered() and (result := configure_exe_thumbnail(True)) != 0:
            return result
        if not chosen and (result := ensure_component("fzf")) != 0:
            return result
        value = chosen or select_executable()
        if not value:
            return None
        path = Path(value).expanduser().resolve(strict=True)
    if action == "steam" and not gaming_catalog(action)[action] and (result := ensure_component("flatpak")) != 0:
        return result
    # The window shows what Steam asks for before the Yes, and only a configured remote can say.
    if action == "steam" and task_progress.active() and not flathub_scope():
        result = execute("add-flathub", "--user")
        if result != 0:
            return result
    if action == "proton-ge" and not gaming_catalog(action)[action]:
        scopes = steam_scopes()
        if not scopes or scopes == ("--system",):
            result = execute_game("steam")
            if result != 0:
                return result
        if "--user" in steam_scopes() and not flathub_scope(("--user",)):
            result = execute("add-flathub", "--user")
            if result != 0:
                return result
    entry = game_command(action, path)
    if not entry:
        print(t("startmenu.lutris_missing" if action == "battlenet" else "startmenu.maintenance_unavailable"))
        return 1
    args, source = entry

    def recheck():
        return args if game_command(action, path) == entry else None

    warning = {"proton-ge": "startmenu.proton_warning", "run-exe": "startmenu.exe_warning"}.get(action, "")
    return confirm_command(args, t(ACTIONS[action]), source, recheck,
                           warning=warning, extra_confirm=action == "proton-ge")


def configure_exe_thumbnail(enable):
    action = "install" if enable else "remove"
    args = [sys.executable, "-IB", str(Path(exe_thumbnail.__file__).resolve()), action]
    return confirm_command(args, t(f"exe_thumbnail.{action}"), "startmenu.source_local",
                           lambda: args if exe_thumbnail.registered() != enable else None)


def configure_exe_handler(enable):
    env = xdg_environment()
    current = None
    desktop = exe_handler.desktop_path()
    if enable:
        for component in ("umu", "exe-desktop"):
            if (result := ensure_component(component)) != 0:
                return result
    with task_progress.copied_output() as shown:
        if enable:
            current = exe_handler.current_defaults(env)
            print(t("startmenu.exe_handler_register_detail"))
            for args in exe_handler.commands(desktop):
                print(t("startmenu.terminal_command", command=shlex.join(args)))
            other = {mime: name for mime, name in current.items() if name and name != exe_handler.DESKTOP_ID}
            for mime, name in other.items():
                print(f"{mime}: {plain_text(name, 255)}")
            prompt = "startmenu.exe_handler_replace" if other else "startmenu.terminal_confirm"
        else:
            print(t("startmenu.exe_handler_remove_detail"))
            prompt = "startmenu.terminal_confirm"
    if not confirm(prompt, review=shown.getvalue()):
        return None
    try:
        exe_handler.configure(enable, env, expected=current)
    except FileExistsError:
        print(t("startmenu.exe_handler_conflict"))
        return 1
    return 0


def gaming_removal(action, scope=""):
    if action in GAMING_WEB_APPS:
        return web_app_command(False, web_app_id(GAMING_WEB_APPS[action]))
    if ref := GAMING_FLATPAKS.get(action) or GAMING_FLATHUB_APPS.get(action):
        if scope not in FLATPAK_SCOPES or not available(FLATPAK):
            return None
        if not probe(FLATPAK, "info", scope, "--show-ref", "--", ref):
            return None
        return [FLATPAK, "uninstall", scope, "--", ref]
    if action in GAMING_PACKAGES:
        return native_removal(GAMING_PACKAGES[action])
    return None


def native_removal(package):
    context = package_context(False)
    if not context or not available(SUDO):
        return None
    targets = [package]
    return package_command(context, False, targets, package_names(context, False, targets), keep_dependencies=True)


def owns_umu_zipapp():
    try:
        if not stat.S_ISREG(os.lstat(UMU_ZIPAPP).st_mode):
            return False
        fd = os.open(UMU_ZIPAPP, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as zipapp:
            verified = os.fstat(fd)
            if (not stat.S_ISREG(verified.st_mode)
                    or hashlib.file_digest(zipapp, "sha256").hexdigest() != UMU_ZIPAPP_EXECUTABLE_SHA256):
                return False
            current = os.lstat(UMU_ZIPAPP)
            return os.path.samestat(verified, current) and verified.st_ctime_ns == current.st_ctime_ns
    except OSError:
        return False


def umu_removal_commands():
    commands = []
    if package := native_removal(NATIVE_REMOVALS["remove-umu-launcher"]):
        commands.append(package)
    if all(map(available, (SUDO, RM))) and owns_umu_zipapp():
        commands.append([SUDO, "--", RM, "-f", "--", UMU_ZIPAPP])
    return commands


def execute_gaming_removal(game=""):
    actions = (game,) if game else (*GAMING_PACKAGES, *GAMING_FLATPAKS)
    choices = [(action, scope, f"{t(ACTIONS[action])} · {flatpak_scope_label(scope)}" if scope else t(ACTIONS[action]))
               for action in actions
               for scope in (FLATPAK_SCOPES if action in GAMING_FLATPAKS or action in GAMING_FLATHUB_APPS else ("",))]
    entries = {label: (action, scope, args) for action, scope, label in choices
               if (args := gaming_removal(action, scope))}
    if not game and exe_thumbnail.registered():
        entries[t("startmenu.game_run_exe")] = ("run-exe", "", ())
    if game and len(entries) > 1 and task_progress.active() is not None:
        def every():
            return [args for _, scope, label in choices if label in entries and (args := gaming_removal(game, scope))]

        return confirm_commands([args for _, _, args in entries.values()],
                                f"{t('startmenu.remove')} — {t(ACTIONS[game])}", "startmenu.source_installed", every)
    label = next(iter(entries)) if game and len(entries) == 1 else pick_removal(entries)
    if label is None:
        return None
    action, scope, args = entries[label]
    if action == "run-exe":
        return configure_exe_thumbnail(False)
    source = "startmenu.source_web_apps" if action in GAMING_WEB_APPS else "startmenu.source_installed"
    if scope:
        source = "startmenu.source_flatpak_user" if scope == "--user" else "startmenu.source_flatpak_system"
    return confirm_command(args, f"{t('startmenu.remove')} — {label}", source,
                           lambda: gaming_removal(action, scope))


def pick_removal(entries):
    if not entries:
        raise CatalogError("startmenu.no_results")
    if available(FZF):
        selected = pick_rows(["--no-sort", "--header", t("startmenu.action_picker")], entries)
        return selected[0] if len(selected) == 1 and selected[0] in entries else None
    if not sys.stdin.isatty():
        return None
    labels = {str(index): label for index, label in enumerate(entries, 1)}
    for index, label in labels.items():
        print(f"{index}. {label}")
    return labels.get(input(t("startmenu.removal_number") + " ").strip())


def removable_modules(directory):
    """The rows of Remove → Modules: the enabled bundled modules and every installed one, broken ones too."""
    official = (ROOT / "shell/modules",)
    bundled, _ = discover(*official, official_roots=official)
    modules, errors = discover(*official, directory, official_roots=official)
    try:
        overrides = load_json(directory.parent / "config.json").get("modules", {})
    except (AttributeError, OSError, ValueError):
        overrides = {}
    with using_language(configured_language()):
        rows = [{"id": name, "name": t(module.get("nameKey", ""), default=module["name"])}
                for name, module in modules.items() if name not in CORE_MODULES
                and (name not in bundled or bundled_module_enabled(name, module, overrides))]
    # A broken manifest hides the module from the bar, not from here. Symlinked modules are never removed.
    rows += [{"id": name, "name": name} for name in errors
             if name not in bundled and name not in CORE_MODULES and valid_identifier(name)
             and not (directory / name).is_symlink() and (directory / name).is_dir()]
    return rows


def valid_identifier(value):
    try:
        identifier(value)
    except ValueError:
        return False
    return True


def bundled_module_enabled(name, module, overrides):
    override = overrides.get(name) if isinstance(overrides, dict) else None
    return override.get("enabled", module["defaultEnabled"]) if isinstance(override, dict) else module["defaultEnabled"]


def module_command(*args):
    return [sys.executable, "-B", str(ROOT / "bin/swayshellctl"), *args]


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


@contextmanager
def interrupt_held():
    """Holds Ctrl-C, hangup and termination while a command runs and raises KeyboardInterrupt once it has ended.

    Ctrl-C reaches the whole foreground group, the command included, which ends or finishes as it sees fit.
    subprocess.run, on an exception, kills its child with SIGKILL: with `sudo` that leaves the script that
    root runs (and dnf5 under it) alone, orphaned, half way through a transaction. So the signal is only
    noted here (a handler, not SIG_IGN, which the child would inherit) and the wait is not interrupted.
    A closed terminal sends SIGHUP to the whole group too: it is also blocked, a mask the command inherits,
    so that it stays pending there instead of ending the command half way. `sudo` empties that mask: elevated
    commands also go through root_guarded.
    """
    received = []
    previous = {}
    try:
        for number in (signal.SIGINT, signal.SIGHUP, signal.SIGTERM):
            previous[number] = signal.signal(number, lambda *_: received.append(True))
    except ValueError:  # outside the main thread no handler can be set
        yield
        return
    mask = signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGHUP})
    try:
        yield
    finally:
        # Unblocked while the handler is still set: a pending hangup is noted, not obeyed.
        signal.pthread_sigmask(signal.SIG_SETMASK, mask)
        for number, handler in previous.items():
            signal.signal(number, signal.SIG_DFL if handler is None else handler)
    if received:
        raise KeyboardInterrupt


def root_guarded(command):
    """The elevated command with hangup, termination and Ctrl-C ignored in the root process that runs it.

    sudo relays them and empties the signal mask, so only being ignored there survives it. Writing to a
    closed terminal then just fails (EIO, or EPIPE with PIPE ignored too) instead of ending the transaction.
    """
    if command[:2] != [SUDO, "--"]:
        return command
    return [SUDO, "--", ENV, "--ignore-signal=HUP,INT,TERM,PIPE", *command[2:]]


def confirm_command(args, label, source, recheck, *, warning="", warning_args=None, extra_confirm=False,
                    on_success=None, install=False, source_args=None):
    return confirm_commands([args] if args else [], label, source,
                            lambda: [current] if (current := recheck()) else [],
                            warning=warning, warning_args=warning_args, extra_confirm=extra_confirm,
                            on_success=on_success, install=install, source_args=source_args)


def say(key, **values):
    """A reason why nothing was done: printed, and kept in sight when the progress window ends."""
    message = t(key, **values)
    print(message)
    task_progress.note(message, keep=True)


def window_command(args):
    """A command as the progress window runs it; a terminal gets it unchanged.

    The window has no terminal: Polkit asks for the password instead of sudo, and the Yes given in the
    window stands for the package manager's own question.
    """
    if task_progress.active() is None:
        return args
    elevated = args[:2] == [SUDO, "--"]
    command = list(args[2:] if elevated else args)
    for manager, consent in ((DNF5, "--assumeyes"), (DNF, "--assumeyes"), (PACMAN, "--noconfirm")):
        if manager in command and not {"-y", consent} & set(command):
            command.insert(command.index(manager) + 1, consent)
    if command[0] == FLATPAK and command[1] in {"install", "uninstall"}:
        command.insert(2, "--assumeyes")
    if not elevated:
        return command
    return [SYSTEMD_RUN, "--user", "--wait", "--pipe", "--quiet", "--collect", "--expand-environment=no",
            "--service-type=exec", "--", PKEXEC, *command]


def removal_preview(commands):
    """What the package removals would take with them, read before the manager's own question is skipped."""
    shown = []
    for args in commands:
        command = args[2:]
        if command[:1] == [DNF5] and "remove" in command:
            verb = command.index("remove")
            # The preview answers no itself: a consent left in the command would contradict it.
            options = [option for option in command[:verb] if option not in {"-y", "--assumeyes"}]
            output = probe(*options, "--color=never", "remove", "--assumeno", *command[verb + 1:],
                           timeout=15, accepted_exit_codes=(0, 1))
            table, summary, _ = output.partition("\nTransaction Summary:\n")
            if not summary or not table.strip():
                raise RemovalPreviewError
            shown.append(table.strip())
        elif command[:1] == [PACMAN] and command[1].startswith("-R"):
            targets = command[command.index("--"):]
            output = probe(PACMAN, command[1].replace("n", ""), "--print", "--print-format", "%n", *targets,
                           timeout=15)
            if not output.strip():
                raise ArchRemovalPreviewError
            shown.append(output.strip())
    return "\n".join(shown)


def flatpak_permissions(commands):
    """What each Flatpak about to be installed may reach, as Flathub declares it. Unreadable: no install."""
    shown = []
    for args in commands:
        if args[:2] != [FLATPAK, "install"]:
            continue
        ref = STEAM if "--from" in args else args[-1]
        if ref == GAMING_FLATPAKS["proton-ge"]:  # An add-on: it runs inside the sandbox of Steam.
            continue
        scope = flathub_scope()
        metadata = probe(FLATPAK, "remote-info", scope, "--show-metadata", "--", "flathub", ref,
                         timeout=30) if scope else ""
        if not metadata.strip():
            raise CatalogError("startmenu.flatpak_permissions_failed")
        permissions, wanted = [], False
        for line in metadata.splitlines():
            if line.startswith("["):
                wanted = line.strip() in {"[Context]", "[Session Bus Policy]", "[System Bus Policy]"}
            if wanted and line.strip():
                permissions.append(line)
        shown.append(t("startmenu.flatpak_permissions", name=ref))
        shown.extend(permissions or [t("startmenu.flatpak_no_permissions")])
    return "\n".join(shown)


def confirm_commands(commands, label, source, recheck, *, warning="", warning_args=None, extra_confirm=False,
                     on_success=None, install=False, source_args=None, can_execute=None):
    if not commands:
        print(t("startmenu.maintenance_unavailable"))
        return 1
    host = "".join(char for char in socket.gethostname() if char.isprintable())
    window = task_progress.active() is not None
    runnable = [window_command(args) for args in commands]
    try:
        # The window answers the manager's own question: without the preview there is no removal.
        preview = removal_preview(commands) if window else ""
        permissions = flatpak_permissions(commands) if window else ""
    except RemovalPreviewError as error:
        say(error.message)
        return 1
    except CatalogError as error:
        say(str(error))
        return 1
    with task_progress.copied_output() as shown:
        print(t("startmenu.terminal_action", action=label))
        print(t("startmenu.terminal_source", host=host, source=t(source, **(source_args or {}))))
        for args in runnable:
            # The root script is many lines of code: the window names it instead of burying the question.
            visible = ["…" if window and arg == RPM_INSTALL_SCRIPT else arg for arg in args]
            print(t("startmenu.terminal_command", command=shlex.join(visible)))
        if warning:
            print(t(warning, **(warning_args or {})))
        if preview:
            print(preview)
        if permissions:
            print(permissions)
    try:
        # One question in the window: the warning is already part of it.
        if extra_confirm and not window and not confirm("startmenu.proton_confirm"):
            return None
        prompt = "startmenu.component_install_prompt" if install else "startmenu.terminal_confirm"
        if not confirm(prompt, name=label, review=shown.getvalue()):
            return None
        # The list and the package manager configuration may have changed since
        # the menu was opened or while the prompt was waiting for an answer.
        if recheck() != commands or (preview and removal_preview(commands) != preview):
            print(t("startmenu.maintenance_unavailable"))
            return 1
        for args, command in zip(commands, runnable, strict=True):
            if can_execute is not None and not can_execute(args):
                print(t("startmenu.maintenance_unavailable"))
                return 1
            with interrupt_held():
                result = subprocess.run(root_guarded(command), check=False)  # noqa: S603 - allowlisted commands and validated arguments
            if result.returncode:
                return result.returncode
    except RemovalPreviewError as error:
        say(error.message)
        return 1
    except (EOFError, KeyboardInterrupt):
        print(t("startmenu.maintenance_interrupted"))
        return 1
    except OSError:
        print(t("startmenu.maintenance_exec_failed"))
        return 1
    if on_success:
        on_success()
    return 0


def ai_status(name):
    binary, installer, _ = AI_TOOLS[name]
    if shutil.which(binary) or available(Path.home() / ".local/bin" / binary):
        return "installed"
    if installer == "rpm":
        context = package_context(False)
        if not context or context[0] != DNF5:
            return "startmenu.ai_installer_required"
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
    # In the window, what was printed about the download goes inside the question.
    shown = sys.stdout.getvalue() if isinstance(sys.stdout, task_progress.CopiedOutput) else ""
    try:
        return confirm("startmenu.component_install_prompt", name=t(f"startmenu.ai_{name}"),
                       **({"review": shown} if shown else {}))
    except KeyboardInterrupt:
        return False


# Salida de `rpm -K` con firma verificada con una clave ya importada: "digests signatures OK".
# Sin firma solo hay "digests OK"; con clave desconocida o firma mala, "SIGNATURES NOT OK".
RPM_SIGNATURE_OK = re.compile(r"^\S.*: (?:\S+ )*signatures OK$", re.MULTILINE)


def install_chatgpt_rpm(args, target):
    # Antes de descargar hasta 512 MiB: sin repositorios oficiales no hay instalación posible.
    context = dnf_install_context()
    if context is None:
        print(t("startmenu.ai_no_official_repos"))
        return 1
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
            digest = hashlib.file_digest(package, "sha256").hexdigest()
            print(f"SHA-256: {digest}")
            if not available(RPM):
                print(t("startmenu.ai_rpm_verifier_missing"))
                return 1
            info = subprocess.run(  # noqa: S603 - fixed RPM command and opened package
                [RPM, "-qip", f"/proc/self/fd/{fd}"], pass_fds=(fd,), env={**os.environ, "LC_ALL": "C"},
                capture_output=True, text=True, errors="replace", timeout=15, check=False,
            )
            if info.returncode:
                print(t("startmenu.maintenance_exec_failed"))
                return info.returncode
            print("".join(char if char.isprintable() or char in "\n\t" else "?" for char in info.stdout))
            signature = subprocess.run(  # noqa: S603 - fixed RPM signature check on opened package
                [RPM, "-K", f"/proc/self/fd/{fd}"], pass_fds=(fd,), env={**os.environ, "LC_ALL": "C"},
                capture_output=True, text=True, errors="replace", timeout=15, check=False,
            )
            sig_output = (signature.stdout or signature.stderr).strip()
            if sig_output:
                print("".join(char if char.isprintable() or char in "\n\t" else "?" for char in sig_output))
            if signature.returncode:
                print(t("startmenu.ai_rpm_signature_failed"))
                return signature.returncode
            # Sin firma, rpm -K solo imprime "digests OK" y sale con 0: no basta.
            if not RPM_SIGNATURE_OK.search(sig_output):
                print(t("startmenu.ai_rpm_unsigned"))
                return 1

            # dnf5 reopens the package by path after sudo: as root, copy it into a private directory and
            # check the SHA-256 there, so that only the verified bytes are installed.
            command = [SUDO, "--", "/usr/bin/python3", "-I", "-c", RPM_INSTALL_SCRIPT, str(path), digest,
                       str(CHATGPT_RPM_MAX_BYTES), t("startmenu.ai_rpm_changed"), t("startmenu.rpm_copy_failed"),
                       DNF5, *DNF_OPTIONS, f"--repo={','.join(context[1])}", "--exclude=kernel,kernel-*",
                       "--setopt=localpkg_gpgcheck=True", "install", "--"]
            runnable = window_command(command)
            visible = ["…" if task_progress.active() is not None and arg == RPM_INSTALL_SCRIPT else arg
                       for arg in runnable]
            print(t("startmenu.ai_package_install" if task_progress.active() is None
                    else "startmenu.ai_package_install_window"))
            print(t("startmenu.terminal_command", command=shlex.join(visible)))
            if not confirm_ai_install("chatgpt"):
                return None
            current = path.lstat()
            if (not stat.S_ISREG(current.st_mode) or not os.path.samestat(verified, current)
                    or verified.st_ctime_ns != current.st_ctime_ns):
                print(t("startmenu.maintenance_exec_failed"))
                return 1
            if dnf_install_context() != context:
                print(t("startmenu.ai_repos_changed"))
                return 1
            with interrupt_held():
                return subprocess.run(root_guarded(runnable), check=False).returncode  # noqa: S603 - confirmed, checked by root


def install_ai_script(name, args):
    with tempfile.TemporaryDirectory(prefix="swayshell-ai-") as directory:
        os.chmod(directory, 0o700)
        fd, raw_path = tempfile.mkstemp(prefix=f"{name}-", suffix=".sh", dir=directory)
        path = Path(raw_path)
        try:
            with os.fdopen(fd, "w+b") as script:
                os.fchmod(script.fileno(), 0o600)
                result = subprocess.run(args, stdout=script, check=False)  # noqa: S603 - fixed HTTPS URL
                if result.returncode:
                    return result.returncode
                script.flush()
                verified = os.fstat(script.fileno())
                if not stat.S_ISREG(verified.st_mode) or not 0 < verified.st_size <= AI_SCRIPT_MAX_BYTES:
                    print(t("startmenu.maintenance_exec_failed"))
                    return 1
                script.seek(0)
                digest = hashlib.file_digest(script, "sha256").hexdigest()
            print(t("startmenu.ai_script_path", path=str(path)))
            print(f"SHA-256: {digest}")
            print(t("startmenu.terminal_command", command=shlex.join([BASH, str(path)])))
            if not confirm_ai_install(name):
                return None
            current = path.lstat()
            if (not stat.S_ISREG(current.st_mode) or not os.path.samestat(verified, current)
                    or verified.st_ctime_ns != current.st_ctime_ns):
                print(t("startmenu.maintenance_exec_failed"))
                return 1
            result = subprocess.run([BASH, str(path)], check=False)  # noqa: S603 - confirmed script in private directory
            if result.returncode == 0 and name == "hermes":
                print(t("startmenu.ai_hermes_desktop"))
            return result.returncode
        finally:
            path.unlink(missing_ok=True)


def execute_ai(name):
    if name not in AI_TOOLS:
        return 2
    if task_progress.active() is None and (sys.stdin is None or not sys.stdin.isatty()):
        return None
    if not all(map(available, (FOOT, SYSTEMD_RUN))):
        print(t("startmenu.foot_missing"))
        return 1
    status = ai_status(name)
    dependency = {"startmenu.ai_npm_missing": "npm", "startmenu.ai_script_tools_missing": "curl",
                  "startmenu.ai_rpm_tools_missing": "curl"}.get(status)
    if dependency and not component_available(dependency):
        if (result := ensure_component(dependency)) != 0:
            return result
        status = ai_status(name)
    if status:
        say("startmenu.ai_installed" if status == "installed" else status)
        # Nothing was asked, so the window must not end as cancelled.
        return None if task_progress.active() is None else int(status != "installed")

    _, installer, target = AI_TOOLS[name]
    with task_progress.copied_output():
        if installer == "npm":
            npm = shutil.which("npm")
            if not npm:
                print(t("startmenu.ai_npm_missing"))
                return 1
            args = [npm, "install", "-g", "--ignore-scripts", "--include=optional", "--prefix",
                    str(Path.home() / ".local"), target]
            print(t("startmenu.terminal_command", command=shlex.join(args)))
        else:
            if installer == "rpm":
                target = f"{target}/{name}.{os.uname().machine}.rpm"
            args = [CURL, "-q", "-fsSL", "--proto", "=https", "--proto-redir", "=https", "--", target]
            print(t("startmenu.ai_script_source", url=target))
            if installer == "rpm":
                args[2:2] = ["--max-time", "300", "--max-filesize", str(CHATGPT_RPM_MAX_BYTES)]
                # Ctrl-C at any step (download, queries, the confirmation, the install) ends quietly, not with a trace.
                try:
                    return install_chatgpt_rpm(args, target)
                except KeyboardInterrupt:
                    print(t("startmenu.maintenance_interrupted"))
                    return 1
            args[2:2] = ["--max-time", "60", "--max-filesize", str(AI_SCRIPT_MAX_BYTES)]
            return install_ai_script(name, args)
        if not confirm_ai_install(name):
            return None

        return subprocess.run(args, check=False).returncode  # noqa: S603 - fixed npm package, session user


def ai_removal_command(name):
    entry = AI_TOOLS.get(name)
    if not entry or entry[1] != "npm":
        return None
    tool_bin, _, target = entry
    if not available(Path.home() / ".local/bin" / tool_bin):
        return None
    npm = npm_binary()
    if not npm:
        return None
    return [npm, "uninstall", "-g", "--ignore-scripts", "--prefix", str(Path.home() / ".local"), target]


def execute_ai_removal(name):
    entry = AI_TOOLS.get(name)
    if not entry or entry[1] != "npm":
        return 2
    if task_progress.active() is None and (sys.stdin is None or not sys.stdin.isatty()):
        return None
    if not all(map(available, (FOOT, SYSTEMD_RUN))):
        print(t("startmenu.foot_missing"))
        return 1
    tool_bin, _, _ = entry
    if not available(Path.home() / ".local/bin" / tool_bin):
        print(t("startmenu.ai_not_installed", name=t(f"startmenu.ai_{name}")))
        return 1
    if not npm_binary():
        print(t("startmenu.ai_npm_missing"))
        return 1
    args = ai_removal_command(name)
    label = f"{t('startmenu.remove')} — {t(f'startmenu.ai_{name}')}"
    return confirm_command(args, label, "startmenu.source_local", lambda: ai_removal_command(name))


def ai_open_check(name):
    """(path, unsafe folder): the safe command to start, else None plus a folder that was refused for being writable."""
    entry = AI_TOOLS.get(name)
    if not entry:
        return None, None
    binary = entry[0]
    refused = None
    for candidate in (shutil.which(binary), str(Path.home() / ".local/bin" / binary)):
        if not candidate or not candidate.isprintable() or not os.path.isabs(candidate):
            continue
        try:
            target = os.stat(candidate)
            folder = os.stat(os.path.dirname(candidate))
        except OSError:
            continue
        owners = {0, os.geteuid()}
        writable = stat.S_IWGRP | stat.S_IWOTH
        if (stat.S_ISREG(target.st_mode) and os.access(candidate, os.X_OK)
                and target.st_uid in owners and not target.st_mode & writable):
            if folder.st_uid in owners and not folder.st_mode & writable:
                return candidate, None
            if folder.st_uid in owners and refused is None and os.path.dirname(candidate).isprintable():
                refused = os.path.dirname(candidate)
    return None, refused


def ai_open_binary(name):
    """Absolute path of an installed AI command that is safe to start, else None."""
    return ai_open_check(name)[0]


def execute_ai_open(name):
    if name not in AI_TOOLS:
        return 2
    path = ai_open_binary(name)
    if not path:
        installed = ai_status(name) == "installed"
        unsafe = ai_open_check(name)[1] if installed else None
        if unsafe:
            print(t("startmenu.ai_open_unsafe_folder", name=t(f"startmenu.ai_{name}"), folder=unsafe))
        else:
            print(t("startmenu.maintenance_exec_failed" if installed else "startmenu.ai_not_installed",
                    name=t(f"startmenu.ai_{name}")))
        return 1
    os.execv(path, [path])  # noqa: S606 - verified absolute path, fixed argument list, no shell


def mise_binary():
    found = shutil.which("mise") or ""
    if found and found.isprintable() and available(found):
        return str(Path(found).absolute())
    local = Path.home() / ".local/bin/mise"
    return str(local) if available(local) else None


def install_mise():
    context = package_context(True)
    if not context or not available(SUDO):
        print(t("startmenu.mise_package_unavailable"))
        return 1
    targets = ("mise",)
    if context[0] == PACMAN:
        def args():
            if package_context(True) == context:
                return package_command(context, True, targets, targets, assume_yes=True)

        return confirm_command(args(), "mise", "startmenu.source_arch", args, install=True)

    def copr_enabled():
        return fedora_repositories(DNF5).get(MISE_COPR_REPO, {}).get("enabled") == "1"

    enable = [SUDO, "--", DNF5, "-y", "copr", "enable", MISE_COPR]
    install = [SUDO, "--", DNF5, *DNF_OPTIONS, "--repo=" + ",".join((*context[1], MISE_COPR_REPO)),
               f"--setopt={MISE_COPR_REPO}.pkg_gpgcheck=True", f"--setopt={MISE_COPR_REPO}.sslverify=True",
               "--exclude=kernel,kernel-*",
               "-y", "install", "--", "mise"]
    if not copr_enabled():
        if task_progress.active() is not None:
            # One question in the window for both steps: the repository and the package.
            def both():
                return [enable, install] if package_context(True) == context and not copr_enabled() else []

            return confirm_commands(both(), "mise", "startmenu.source_mise_copr", both,
                                    warning="startmenu.mise_copr_warning", install=True)
        result = confirm_command(enable, t("startmenu.mise_enable_copr"), "startmenu.source_mise_copr",
                                 lambda: enable if package_context(True) == context else None,
                                 warning="startmenu.mise_copr_warning")
        if result != 0:
            return result

    def args():
        if package_context(True) != context or not copr_enabled():
            return None
        return install

    return confirm_command(args(), "mise", "startmenu.source_mise_copr", args, install=True)


def npm_binary():
    found = shutil.which("npm") or ""
    if found and found.isprintable() and available(found):
        return str(Path(found).absolute())
    return None


def has_git_modules():
    modules_dir = xdg_dir("XDG_CONFIG_HOME", ".config") / "modules"
    try:
        if modules_dir.is_symlink() or not modules_dir.is_dir():
            return False
        return any(
            not entry.name.startswith(".") and not entry.is_symlink() and entry.is_dir()
            and os.path.lexists(entry / MODULE_SOURCE_FILE)
            for entry in modules_dir.iterdir()
        )
    except OSError:
        return False


def tool_update_steps():
    steps = []
    binary = mise_binary()
    if binary:
        if binary != "/usr/bin/mise":
            steps.append(("mise", [binary, "self-update", "--yes"]))
        steps.append(("mise", [binary, "upgrade"]))
    if available(FLATPAK):
        for scope in FLATPAK_SCOPES:
            if probe(FLATPAK, "list", scope, "--app", "--columns=ref").strip():
                steps.append((
                    f"Flatpak ({flatpak_scope_label(scope)})",
                    [FLATPAK, "update", scope, "-y"],
                ))
        for scope in FLATPAK_SCOPES:
            if probe(FLATPAK, "info", scope, "--show-ref", "--", GAMING_FLATPAKS["proton-ge"]).strip():
                steps.append((
                    f"Proton-GE ({flatpak_scope_label(scope)})",
                    [FLATPAK, "update", scope, "-y", "--", GAMING_FLATPAKS["proton-ge"]],
                ))
    npm = npm_binary()
    if npm:
        prefix = str(Path.home() / ".local")
        for name, (tool_bin, installer, target) in AI_TOOLS.items():
            if installer == "npm" and available(Path.home() / ".local/bin" / tool_bin):
                steps.append((
                    t(f"startmenu.ai_{name}"),
                    [npm, "install", "-g", "--ignore-scripts", "--include=optional", "--prefix",
                     prefix, f"{target}@latest"],
                ))
    helper = aur_helper()
    if helper and available(PACMAN) and probe(PACMAN, "-Qmq").strip():
        steps.append(("AUR", [helper, "-Sua"]))
    if has_git_modules():
        steps.append((t("startmenu.tools_git_modules"), module_command("module", "update")))
    return steps


def execute_tools_update():
    steps = tool_update_steps()
    if not steps:
        print(t("startmenu.tools_none_installed"))
        return 0

    home = Path.home()
    binary = mise_binary()
    if binary:
        preview_status = 0
        for subcommand in ("ls", "outdated"):
            args = [binary, subcommand]
            print(t("startmenu.terminal_command", command=shlex.join(args)), flush=True)
            result = subprocess.run(args, cwd=home, check=False)  # noqa: S603 - detected mise and fixed subcommand
            preview_status = preview_status or result.returncode
        if preview_status:
            return preview_status

    print(t("startmenu.terminal_action", action=t("startmenu.update_mise")))
    for label, args in steps:
        print(t("startmenu.tools_step", tool=plain_text(label, 120), command=shlex.join(args)))
    if any(label == "AUR" for label, _ in steps):
        print(t("startmenu.aur_warning"))
    if not confirm("startmenu.terminal_confirm"):
        return None
    if tool_update_steps() != steps:
        print(t("startmenu.maintenance_unavailable"))
        return 1
    status = 0
    for _, args in steps:
        with interrupt_held():  # an interrupted step is the last one that is started
            result = subprocess.run(args, cwd=home, check=False)  # noqa: S603 - confirmed fixed update arguments
        status = status or result.returncode
    return status


def execute_mise(action):
    if action == "update-mise":
        return execute_tools_update()
    binary = mise_binary()
    if not binary:
        return install_mise()
    say("startmenu.mise_installed")
    return 0


def execute_ssh_server(value):
    if value:
        return 2
    system = ssh_system()
    if not system:
        # Without a known unit the toggle would guess one: say so instead of running it.
        print(t("startmenu.ssh_system_unknown"))
        return 1
    installed = available(SSH_SERVER)
    if not installed:
        if not package_context(False):
            # No supported package manager here: the user installs it themselves.
            print(t("startmenu.ssh_install_unsupported", package=ssh_package(system)))
            return 1
        status = execute_packages("install-packages", [ssh_package(system)])
        if status != 0:
            # None is a declined installation: stop instead of toggling an absent server.
            return status
    listening, active = ssh_server_status(system)
    if active is None:
        # A failed or timed out probe never becomes "Activar": read the state again before deciding.
        listening, active = ssh_server_status(system)
        if active is None:
            print(t("startmenu.maintenance_unavailable"))
            return 1
    enable = not active
    # An active socket sets its own ListenStream: the port in sshd_config would not apply.
    ports = None if listening else ssh_ports()
    warning = "startmenu.ssh_warning" if ports else "startmenu.ssh_warning_unknown"
    warning_args = {"port": ", ".join(ports)} if ports else {}
    if not installed and not enable:
        # The package already started the server: only report the port it listens on.
        say(warning, **warning_args)
        return 0
    # When the socket's existence cannot be read it is still named: a visible systemctl
    # error is better than a port left open.
    args = ssh_toggle_command(system, enable, socket=enable or ssh_socket() is not False)

    def recheck():
        # Refuse when the state cannot be read or the server already reached the requested
        # one while the prompt waited.
        current = ssh_server_status(system)[1]
        return args if current is not None and current != enable else None

    return confirm_command(args, t("startmenu.ssh_enable" if enable else "startmenu.ssh_disable"),
                           "startmenu.source_local", recheck,
                           warning=warning if enable else "", warning_args=warning_args)


def removal_inventory():
    context = package_context(False)
    installed = package_names(context, False, report_omitted=False) if context else set()
    explicit = package_names(context, False, user_only=True, report_omitted=False) if installed else set()
    flatpaks = flatpak_catalog(False)
    refs = set()
    for scope, ref in flatpaks:
        if scope in FLATPAK_SCOPES:
            kind, app_id, _, branch = ref.split("/")
            refs.update((f"{kind}/{app_id}", f"{kind}/{app_id}//{branch}"))
    try:
        web_apps = web_app_entries()
    except (CatalogError, OSError):
        web_apps = {}
    messaging_ids = {ref.split("/")[1] for _, ref in flatpaks} | web_apps.keys()
    games = {action for action, package in GAMING_PACKAGES.items() if package in installed}
    games.update(action for action, ref in (GAMING_FLATPAKS | GAMING_FLATHUB_APPS).items()
                 if action in GAMING_REMOVABLE and ref in refs)
    games.update(action for action, url in GAMING_WEB_APPS.items() if web_app_id(url) in web_apps)
    tools = removable_tools()
    return {
        "development": [name for name in DEVELOPMENT_TOOLS if name in tools],
        "creation": [name for name in CREATION_TOOLS if name in tools],
        "browsers": [name for name in BROWSER_TOOLS if name in tools],
        "cybersecurity": [name for name in CYBERSECURITY_TOOLS if name in tools],
        "packages": bool(installed),
        "user_packages": bool(explicit),
        "aur": bool(context and context[0] == PACMAN and foreign_package_names()),
        "web_apps": bool(web_apps),
        "flatpak": bool(flatpaks),
        "messaging": [name.lower() for name, target in MESSAGING
                      if (web_app_id(target) if valid_web_url(target) else target) in messaging_ids],
        "gaming": sorted(games),
        "proton_ge": any(gaming_removal("proton-ge", scope) for scope in FLATPAK_SCOPES),
        "run_exe": exe_thumbnail.registered(),
        "wine": NATIVE_REMOVALS["remove-wine"] in installed,
        # El archivo de estado significa que queda algo que quitar.
        "windows_vm": windows_vm.read_state() is not None,
        "umu_launcher": NATIVE_REMOVALS["remove-umu-launcher"] in installed or owns_umu_zipapp(),
        "ai": [name for name in AI_TOOLS if ai_removal_command(name)],
        "mise": NATIVE_REMOVALS["remove-mise"] in installed,
        "localsend": any(localsend_removal(scope) for scope in FLATPAK_SCOPES),
        "bitwarden": any(tool_removal("bitwarden", scope) for scope in FLATPAK_SCOPES),
        "rustdesk": any(tool_removal("rustdesk", scope) for scope in FLATPAK_SCOPES),
        "android": distribution() == "fedora" and android.state()["present"],
        "modules": removable_modules(xdg_dir("XDG_CONFIG_HOME", ".config") / "modules"),
    }


def execute_android(action, value):
    if distribution() != "fedora":
        say("startmenu.maintenance_unavailable")
        return 1
    host = android.Host(
        elevate=lambda command: root_guarded(window_command(command)), held=interrupt_held,
        install_command=lambda: component_command("waydroid"),
        removal_command=lambda: native_removal("waydroid"),
        preview=lambda commands: removal_preview(commands), say=say)
    try:
        return android.run(action, value, host)
    except RemovalPreviewError as error:
        say(error.message)
        return 1
    except (OSError, subprocess.SubprocessError, RuntimeError, ValueError):
        say("startmenu.maintenance_unavailable")
        return 1


def execute(action, value):
    if action == "system-information":
        return show_system_information(FASTFETCH, value, distribution())
    if action in {"shell-update", "shell-update-main", "shell-rollback"}:
        if value:
            return 2

        def ensure_exe_icon_tools():
            if (exe_thumbnail.registered() and not component_available("icoutils")
                    and ensure_component("icoutils") != 0):
                raise shell_update.UpdateError("startmenu.shell_update_icon_tools_failed")

        return shell_update.update(installed_checkout(), on_success=ensure_exe_icon_tools,
                                  channel="main" if action == "shell-update-main" else None,
                                  rollback=action == "shell-rollback")
    if action == "ssh-server":
        return execute_ssh_server(value)
    if action in disks.ACTIONS or action == disks.REPAIR_ICONS:
        return disks.run(action, value, os.getuid(), os.getgid())
    if action in windows_vm.ACTIONS:
        if value:
            return 2
        return windows_vm.run(action, ensure=lambda: ensure_component("windows-vm"), language=current_language())
    if action in android.ACTIONS:
        return execute_android(action, value)
    if action in {"install-component", "install-default", "install-package", "remove-gaming",
                  "add-flathub", "task-manager", *FLOATING_TOOLS, *FLOATING_REMOVALS, *EXE_HANDLER_ACTIONS,
                  *PACKAGE_ACTIONS, *CATALOG_ACTIONS, *GAMING_ACTIONS, *TOOL_ACTIONS}:
        try:
            if action in TOOL_ACTIONS:
                if value not in CATALOG_TOOLS:
                    return 2
                return (execute_catalog_tool_install(value) if action == "install-tool"
                        else execute_catalog_tool_removal(value))
            if action == "remove-game":
                return execute_gaming_removal(value) if value in GAMING_REMOVABLE else 2
            if action == "install-component":
                if (value not in COMPONENTS or (value == "yay" and not is_arch())
                        or (value in {"nautilus", "waydroid"} and distribution() != "fedora")):
                    return 2
                if value == "windows-vm" and component_available(value):
                    say("startmenu.windows_vm_installed")
                    return 0
                if value in {"windows-vm", *EXE_COMPONENTS}:
                    return ensure_component(value)
                context = package_context(True)
                source = package_source(context) if context else "startmenu.source_local"
                return confirm_command(component_command(value), COMPONENTS[value][1], source,
                                       lambda: component_command(value), install=True)
            if action == "install-default":
                if value not in RECOMMENDED or (value == "files" and distribution() != "fedora"):
                    return 2
                component, name, _ = RECOMMENDED[value]
                installed = component_available(component)
                if (result := ensure_component(component)) != 0:
                    return result
                if installed and not confirm("startmenu.default_use_confirm", name=name):
                    return None
                return set_recommended(value, configured_language())
            if action == "add-flathub":
                if value not in {"", "--user"}:
                    return 2
                if (result := ensure_component("flatpak")) != 0:
                    return result

                def add_remote_args():
                    if not available(FLATPAK) or flathub_scope(("--user",) if value else FLATPAK_SCOPES):
                        return None
                    return [FLATPAK, "remote-add", "--user", "--if-not-exists", "flathub",
                            f"{FLATHUB}/flathub.flatpakrepo"]

                return confirm_command(add_remote_args(), t(ACTIONS[action]), "startmenu.source_flathub", add_remote_args)
            if action == "install-flatpak-app":
                if len(value) > 512 or ".." in value or not FLATPAK_REF.fullmatch(value):
                    return 2
                return execute_catalog(action, value)
            if action == "install-package":
                targets = value.split()
                if not 0 < len(targets) <= 100 or not all(PACKAGE_NAME.fullmatch(name) for name in targets):
                    return 2
                return execute_packages("install-packages", targets)
            if action == "task-manager":
                return execute_task_manager(value)
            if value and action in REMOVAL_LISTS:
                return execute_selected_removal(action, value)
            if value and action == "install-web-apps":
                return execute_catalog(action, value)
            if value and action == "run-exe":
                return execute_game(action, value) if os.path.isabs(value) else 2
            if value and (action not in {"install-messaging", "remove-messaging"}
                          or value not in {name.lower() for name, _ in MESSAGING}):
                return 2
            if action in TOOL_FLATPAKS:
                return execute_tool_install(action)
            if action in FLOATING_TOOLS:
                return execute_tool_removal(action.removeprefix("remove-"))
            if action == "remove-gaming":
                return execute_gaming_removal()
            if action == "remove-proton-ge":
                return execute_gaming_removal("proton-ge")
            if action == "remove-run-exe":
                return configure_exe_thumbnail(False) if exe_thumbnail.registered() else 1
            if action in EXE_HANDLER_ACTIONS:
                return configure_exe_handler(action == "register-run-exe")
            if action == "remove-umu-launcher":
                return confirm_commands(umu_removal_commands(), t(ACTIONS[action]), "startmenu.source_installed",
                                        umu_removal_commands, can_execute=lambda args: args[2] != RM or owns_umu_zipapp())
            if action in NATIVE_REMOVALS:
                package = NATIVE_REMOVALS[action]
                return confirm_command(native_removal(package), t(ACTIONS[action]), "startmenu.source_installed",
                                       lambda: native_removal(package))
            if action in PACKAGE_ACTIONS:
                return execute_packages(action)
            return execute_catalog(action, value) if action in CATALOG_ACTIONS else execute_game(action)
        except (EOFError, KeyboardInterrupt):
            print(t("startmenu.maintenance_interrupted"))
        except (OSError, subprocess.SubprocessError):
            print(t("startmenu.maintenance_exec_failed"))
        except RemovalPreviewError as error:
            say(error.message)
        except CatalogError as error:
            say(str(error))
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
    warning = "startmenu.mesa_arch_warning" if action == "mesa" and args and args[2] == PACMAN else ""
    return confirm_command(args, label, source, lambda: command(action, value, capabilities()),
                           warning=warning,
                           on_success=(lambda: refresh_timezone(value)) if action == "timezone" else None)


def finish_terminal(result):
    task = task_progress.active()
    if task is not None:
        # La ventana de progreso muestra el final: aquí no hay Enter que esperar.
        if result is None:
            task_progress.update(task, declined=True)
            return 0
        return result if result >= 0 else 128 - result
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


def terminate(_signal, _frame):
    # SIGTERM (p. ej. el panel de paquetes al cerrarse) debe propagarse como excepción: así
    # subprocess.run mata a su hijo (dnf5, flatpak) en vez de dejarlo huérfano y sin límite.
    sys.exit(128 + signal.SIGTERM)


def main(arguments):
    try:
        previous = signal.signal(signal.SIGTERM, terminate)
    except ValueError:  # fuera del hilo principal no se pueden instalar manejadores
        return dispatch(arguments)
    try:
        return dispatch(arguments)
    finally:
        signal.signal(signal.SIGTERM, previous)


def dispatch(arguments):
    if arguments == ["is-arch"]:
        return 0 if is_arch() else 1
    if arguments == ["installer-arch"]:
        context = package_context(True)
        return 0 if context and context[0] == PACMAN else 1
    if arguments == ["probe"]:
        print(json.dumps(capabilities(include_removals=True)))
        return 0
    if arguments == ["gaming"]:
        games = {name: bool(entry) for name, entry in gaming_catalog().items()}
        scopes = steam_scopes()
        games["steam_installed"] = bool(scopes)
        games["steam_user"] = "--user" in scopes
        print(json.dumps(games))
        return 0
    if arguments == ["flatpak-apps"]:
        try:
            print(json.dumps(list(flatpak_install_entries().values())))
        except CatalogError:
            return 1
        return 0
    if arguments == ["native-packages"]:
        context = package_context(True)
        if context is None:
            return 1
        names = sorted(package_names(context, True), key=lambda name: (name.casefold(), name))
        print(json.dumps([{"ref": name, "name": name} for name in names]))
        return 0
    if len(arguments) == 2 and arguments[0] == "removable" and arguments[1] in REMOVAL_LISTS:
        try:
            rows = removal_rows(arguments[1])
        except CatalogError:
            return 1
        if rows is None:
            return 1
        print(json.dumps(rows))
        return 0
    if arguments[:1] == ["web-app"]:
        return web_app_mutation(arguments[1:])
    if len(arguments) == 4 and arguments[0] in {"run", "run-floating"} and arguments[2] in ACTIONS:
        if os.geteuid() == 0:
            return 1
        entrypoint, language, action, value = arguments
        # The progress window asks its own question, so it needs no terminal to type into.
        window = task_progress.active() is not None

        def floating():
            return window or (entrypoint == "run-floating" and sys.stdin.isatty() and has_foot_parent())

        with using_language(language):
            try:
                if action == "install-ai":
                    result = (execute_ai(value) if window or (entrypoint == "run-floating" and has_foot_parent())
                              else None)
                elif action == "open-ai":
                    if (entrypoint != "run-floating" or value not in AI_TOOLS or sys.stdin is None
                            or not sys.stdin.isatty() or not has_foot_parent()):
                        return 2
                    result = execute_ai_open(value)
                elif action == "remove-ai":
                    if not floating() or value not in AI_TOOLS or AI_TOOLS[value][1] != "npm":
                        return 2
                    result = execute_ai_removal(value)
                elif action == "install-component" and value in {"wireguard", "windows-vm", *EXE_COMPONENTS}:
                    if not floating():
                        return 2
                    result = execute(action, value)
                elif action in TOOL_ACTIONS:
                    if value not in CATALOG_TOOLS or not floating():
                        return 2
                    result = execute(action, value)
                elif action in FLOATING_REMOVALS:
                    if not floating():
                        return 2
                    if (action == "remove-game" and value not in GAMING_REMOVABLE) or (action != "remove-game" and value):
                        return 2
                    result = execute(action, value)
                elif action in {"install-mise", "update-mise", *FLOATING_GAMES,
                                *FLOATING_TOOLS, *EXE_HANDLER_ACTIONS}:
                    # Only run-exe takes a value: the file picked in the package window.
                    if (value and action != "run-exe") or not floating():
                        return 2
                    if action == "update-mise":
                        result = execute_tools_update()
                    elif action == "install-mise":
                        result = execute_mise(action)
                    else:
                        result = execute(action, value)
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
            if action in {"task-manager", "system-information"}:
                return result if result >= 0 else 128 - result
            # Sin pausa al abrir: el terminal flotante taparía el escritorio o el visor.
            if action == windows_vm.OPEN_ACTION and result == 0:
                return 0
            return finish_terminal(result)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
