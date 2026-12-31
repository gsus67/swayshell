"""Actualizar el bloque de swayshell en la configuración de Sway."""

import argparse
import errno
import os
import re
import shlex
import shutil
import stat
import subprocess
import sys
from contextlib import nullcontext
from pathlib import Path
from tempfile import NamedTemporaryFile

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib"))
from swayshell.config import (  # noqa: E402 - lib goes on sys.path first
    DEFAULT_THEME,
    RGB_PATTERN,
    ConfigError,
    configured_language,
    default_settings,
    load_json,
    load_theme,
    palette_overrides,
    valid_theme_name,
    validate_config,
    xdg_dir,
)
from swayshell.foot_theme import apply_foot_theme  # noqa: E402 - lib goes on sys.path first
from swayshell.i18n import (  # noqa: E402 - lib goes on sys.path first
    LANGUAGES,
    argparse_messages,
    language_or_system,
    t,
    using_language,
)
from swayshell.outputs_config import FILE_NAME as OUTPUTS_FILE  # noqa: E402 - lib goes on sys.path first
from swayshell.sway_config import (  # noqa: E402 - lib goes on sys.path first
    BEGIN,
    DEFAULT_WALLPAPER,
    END,
    WALLPAPER,
    append_block,
    block_bounds,
    config_lock,
    expand_config,
    file_version,
    logical_lines,
    preserved_wallpaper_lines,
    split_block,
    write_file,
)
from swayshell.sway_reload import (  # noqa: E402 - lib goes on sys.path first
    INTERRUPTED,
    blocks,
    check_reload,
    deferred_stop,
    in_session,
    reload_config,
)
from swayshell.wallpapers import (  # noqa: E402 - lib goes on sys.path first
    DEFAULT_IMAGE,
    WallpaperError,
    default_desktop_line,
    listener_lines,
    listener_upgrade,
    relaunch_listener,
    upgraded_listener_lines,
    without_listener,
)

DISABLED = b"#swayshell-disabled# "
MANAGED_INCLUDE = b"# swayshell replacement include"
MANAGED_BASE = b"# swayshell generated base"
BASE_INCLUDE = b"include " + os.fsencode(shlex.quote(str(ROOT / "config/sway-base.conf")))
SYSTEM_CONFIG = b"/etc/sway/config"
PROFILE_BEGIN = b"# BEGIN swayshell (Sway on tty1)"
PROFILE_END = b"# END swayshell (Sway on tty1)"
CREATED_PROFILE = b"# swayshell created this profile"
# Sway starts on the classic console (tty1) or, where kmscon owns the screen (the Fedora console),
# through its launcher (kmscon-launch-gui, from Fedora's kmscon package): only in the first virtual
# terminal and never in tmux, screen, zellij or ssh. The launcher is named here, never taken from
# KMS_START_SCRIPT, and the block probes for no program: the configuration says what is there.
# The launcher ends with status 0 even when sway is missing, so the console would close and open
# again in a loop; sway's own status travels on fd 4 (closed for sway and its children, so a child
# that outlives it cannot hold the substitution). The session ends in every case but 127: sway or
# the launcher does not exist (or sway itself ends with 127) and the login stays open. The launcher's own status only stands in
# when sway reported none, so a 127 of the launcher after sway fell does not hide how sway ended.
# Every one of those steps is done by a non-interactive /bin/sh that replaces the login shell (exec),
# so nothing depends on how each shell (bash, zsh, dash, ksh) treats exit, background jobs, traps or
# a ^C while it reads the profile: the session ends with that sh, and a ^C ends it too. The login
# stays open (127) by replacing that sh with the shell of the user as a login shell (-l, which bash,
# zsh, dash and ksh accept); SWAYSHELL_AUTOSTART=off, exported, is what the condition looks at so
# that the profile, read again from its start, does not run the launcher again. The output of the
# launcher and of sway goes to the terminal. The script is in single quotes and its own quotes are
# written '\'' : plain text that every shell reading the profile (also zsh as sh, and ksh) accepts.
# XDG_CURRENT_DESKTOP=sway is set for sway alone, in front of its command: the shell that replaces the
# login when sway is missing does not inherit it. The same for XDG_SESSION_TYPE=wayland: without it
# (or with the `tty` of the console) Electron programs choose X11, and sway does not set it.
TTY_LOGIN = (
    b'if [ -z "${WAYLAND_DISPLAY:-}" ] && [ -z "${DISPLAY:-}" ]; then',
    b'    if [ "$(tty 2>/dev/null)" = /dev/tty1 ]; then',
    b'        export XDG_CURRENT_DESKTOP=sway',
    b'        export XDG_SESSION_TYPE=wayland',
    b'        exec sway',
    b'    elif [ "${KMS_START_SCRIPT:-}" = kmscon-launch-gui ] && [ "${XDG_VTNR:-}" = 1 ] &&',
    b'         [ -z "${TMUX:-}" ] && [ -z "${STY:-}" ] && [ -z "${ZELLIJ:-}" ] &&',
    b'         [ -z "${SSH_CONNECTION:-}" ] && [ "${SWAYSHELL_AUTOSTART:-}" != off ]; then',
    b"        exec /bin/sh -c '",
    rb'''            { swayshell_sway=$(kmscon-launch-gui sh -c '\''XDG_CURRENT_DESKTOP=sway XDG_SESSION_TYPE=wayland sway 4>&-; echo "$?" >&4'\'' 4>&1 >&3 3>&-) ||''',
    b'              swayshell_sway=${swayshell_sway:-$?}; } 3>&1',
    b'            [ "$swayshell_sway" = 127 ] || exit 0',
    b'            SWAYSHELL_AUTOSTART=off',
    b'            export SWAYSHELL_AUTOSTART',
    b'            exec "${SHELL:-/bin/sh}" -l',
    b"        '",
    b'    fi',
    b'fi',
)
BAR_PROGRAMS = ("waybar", "swaybar", "eww", "ags")


def autostart_line(start):
    return (
        b"exec --no-startup-id systemctl --user import-environment WAYLAND_DISPLAY SWAYSOCK"
        # An installed unit may not be loaded yet on the first login.
        b" && (systemctl --user reset-failed swayshell.service || true)"
        b" && " + start
    )


# Before sway-session.target is queued, a `restart` pulls the polkit agent and the portal in through
# Wants= without graphical-session.target, and the portal fails with "Dependency failed" (#522). With the
# target queued, `try-restart` leaves the start of the units to it, in their order. Without that target
# nothing else starts the bar, so `restart` stays. Two fixed lines, no probe when they run (the
# configuration declares what there is): the choice is made here, when the block is written, and the block
# is replaced whole on every refresh and removed on uninstall (a block of the earlier variants too).
# `try-restart` is written when the target is started by:
# - an exec reached from the configuration: an exec of the user (in the file or in a file it includes),
#   or the session script of sway-systemd (/usr/libexec/sway-systemd/session.sh) reached through an
#   include of /etc/sway/config.d/*, which the expansion of the includes follows;
# - SESSION_TARGET_FILE, loaded by an include of the user or by the one of the block, only if that file
#   exists now, when the block is written (it is the file of the package sway-systemd). An include loads
#   it as expand_config computes (sway_config.py): its pattern, resolved, matches the path (`*` does not
#   cross `/`; `..` and links count by real path); an include of /etc/sway/config does when that file
#   has such an include (Fedora's `layered-include` is followed by reading, never run), unless a file
#   of the same name, matching a later pattern of that layered-include, replaces it.
# In any other case (the file is missing, or only 50-systemd-user.conf, which imports the environment, loads)
# nothing starts the target and `restart` is written, or the bar would not start.
# Installing or removing sway-systemd afterwards changes none of that: run the installer again. If the
# package is removed without doing it, `try-restart` does nothing (the target is no longer started) and
# the bar does not start. The block never starts the target and swayshell never does it with systemctl:
# session.sh of sway-systemd ends if it is already active. Only install.sh, inside Sway and without
# --no-reload, runs that script, so that a session where it never ran gets the target.
RESTART_BAR = b"systemctl --user restart swayshell.service"
TRY_RESTART_BAR = b"systemctl --user try-restart swayshell.service"
SESSION_TARGET_FILE = "/etc/sway/config.d/10-systemd-session.conf"
AUTOSTART = autostart_line(RESTART_BAR)
AUTOSTART_EXEC = autostart_line(TRY_RESTART_BAR)
LEGACY_PORTAL_ENVIRONMENT = (
    b"exec dbus-update-activation-environment --systemd "
    b"WAYLAND_DISPLAY SWAYSOCK XDG_CURRENT_DESKTOP=sway DISPLAY"
)
PORTAL_ENVIRONMENT = LEGACY_PORTAL_ENVIRONMENT + b" XDG_SESSION_TYPE=wayland"
# The distribution's session wiring: sway-systemd's 10-systemd-session.conf (Fedora) starts
# sway-session.target, which the portals need; the sway package of Arch ships 50-systemd-user.conf.
# The configuration generated here replaces /etc/sway/config, so it loads them itself. Without
# a matching file the include loads nothing. Only with --validate (install.sh, inside Sway and without
# --dry-run or --no-reload) is the result checked with sway before it is written.
SYSTEMD_SESSION_INCLUDE = b"include /etc/sway/config.d/*-systemd-*.conf"
# SESSION_TARGET_FILE starts the target; 50-systemd-user.conf only imports the environment.
SYSTEMD_SESSION_FILES = (SESSION_TARGET_FILE, "/etc/sway/config.d/50-systemd-user.conf")
# Only `start`, `restart` and `reload-or-restart` of that very unit count: a `stop` (cleanup) does not
# bring the session up, `try-restart` and `try-reload-or-restart` do nothing while it is stopped and
# `sway-session.target-foo` is another unit. The session script of sway-systemd, which starts it, counts too.
_UNIT_EDGE = r"[\w.@:-]"
SESSION_TARGET_EXEC = re.compile(
    r"(?m)^[ \t]*exec(?:_always)?[ \t](?:"
    r".*\bsystemctl\b[^;&|\n]*(?<![\w-])(?:start|restart|reload-or-restart)(?![\w-])"
    rf"[^;&|\n]*(?<!{_UNIT_EDGE})sway-session\.target(?!{_UNIT_EDGE})"
    r"|(?:--no-startup-id[ \t]+)?(?:/[\w.-]+)*/sway-systemd/session\.sh(?![\w.-])"
    r")",
)
EXE_SAVES_STARTUP = b"exec --no-startup-id ~/.local/bin/swayshellctl exe-saves-startup"
# Opens Start on the introduction until it is dismissed; only at login, not on reload.
FIRST_STEPS_STARTUP = b"exec --no-startup-id ~/.local/bin/swayshellctl first-steps"
# Earlier releases wrote these lines into the managed block; refreshing the block removes them.
LEGACY_PANEL_EFFECTS = (
    b"exec_always --no-startup-id swaymsg -q 'layer_effects swayshell-panel-glass blur enable'",
    (b"exec_always --no-startup-id swaymsg -q 'layer_effects swayshell-panel-glass blur enable'"
     b" && swaymsg -q 'blur_radius 8'"),
)
LEGACY_FLOAT_MAINTENANCE = b'for_window [app_id="^swayshell-maintenance$"] floating enable'
FLOAT_MAINTENANCE = b'for_window [app_id="^swayshell-maintenance(-[a-z-]+)?$"] floating enable'
FLOAT_ABOUT = b'for_window [app_id="^swayshell-about$"] floating enable'
FLOAT_UTILITIES = b'for_window [app_id="^swayshell-(task-manager|system-information)$"] floating enable'
LEGACY_UTILITY_BORDER = b'for_window [app_id="^swayshell-(task-manager|system-information)$"] border pixel'
TERMINAL_BORDER = b'for_window [app_id="^swayshell-(maintenance-[a-z-]+|task-manager|system-information)$"] border csd'
# The Windows VM desktop (windows_vm.rdp_input) tiles like any window, also if its client maps it with a
# fixed size and Sway floats it: app_id with sdl-freerdp (Wayland), class with xfreerdp (XWayland).
TILE_WINDOWS_VM = b'for_window [app_id="^swayshell-windows-vm$"] floating disable'
TILE_WINDOWS_VM_X11 = b'for_window [class="^swayshell-windows-vm$"] floating disable'
WINDOW_RULES = (FLOAT_ABOUT, FLOAT_MAINTENANCE, FLOAT_UTILITIES, TERMINAL_BORDER,
                TILE_WINDOWS_VM, TILE_WINDOWS_VM_X11)
OPEN_FILES = b"bindsym Mod4+e exec --no-startup-id ~/.local/bin/swayshell-keys files"
OPEN_TASK_MANAGER = b"bindsym Control+Shift+Escape exec --no-startup-id ~/.local/bin/swayshellctl task-manager"
OPEN_TASK_VIEW = b"bindsym Mod4+Tab exec --no-startup-id ~/.local/bin/swayshell-keys task-view"
# The search palette of crystalshell; the command does nothing with other themes.
OPEN_SEARCH = b"bindsym Mod4+p exec --no-startup-id ~/.local/bin/swayshell-keys search"
NEXT_WINDOW = b"bindsym Mod1+Tab focus next"
PREVIOUS_WINDOW = b"bindsym Mod1+Shift+Tab focus prev"
# A Sway title bar cannot hold buttons: a middle click on it closes its window. Without
# --whole-window or --border the click does not act on the content or the edges of a window.
TITLE_CLOSE = b"bindsym button2 kill"
DEFAULT_BINDINGS = {b"mod4+e": OPEN_FILES, b"control+shift+escape": OPEN_TASK_MANAGER,
                    b"mod4+tab": OPEN_TASK_VIEW, b"mod4+p": OPEN_SEARCH,
                    b"mod1+tab": NEXT_WINDOW, b"mod1+shift+tab": PREVIOUS_WINDOW}
# Sway accepts several names for one modifier or button; compare combinations by a single one.
MODIFIER_ALIASES = {b"ctrl": b"control", b"alt": b"mod1", b"super": b"mod4", b"logo": b"mod4",
                    b"btn_middle": b"button2"}
# Super+Space and Alt+F4 only reach who never changed or added a shortcut. They go in the managed block,
# after the base, so that the base leaves everybody else's keys exactly as they were.
NEW_SHORTCUTS_MARK = b"# swayshell new shortcuts"
NEW_SHORTCUTS = (
    b"bindsym --no-warn Mod4+space exec --no-startup-id ~/.local/bin/swayshell-keys startmenu",
    b"bindsym Mod4+Control+space focus mode_toggle",
    b"bindsym Mod1+F4 kill",
)
SHORTCUT_DIRECTIVE = re.compile(rb"\b(?:un)?bind(?:sym|code)\b", re.IGNORECASE)
# The line of keybindings.conf with the reassignments made in Settings (shell/core/SwayKeys.js).
OVERRIDES_TAG = b"# swayshell-overrides: "


def client_colors(palette):
    """Emit fixed Sway commands using only validated six-digit RGB arguments."""
    base, surface, text, muted, accent, critical = (
        palette[key] for key in ("base", "surface", "text", "muted", "accent", "critical")
    )
    if any(not isinstance(value, str) or not RGB_PATTERN.fullmatch(value)
           for value in (base, surface, text, muted, accent, critical)):
        raise ValueError(t("autostart.invalid_client_colors"))
    colors = {
        "focused": (accent, base, text, accent, accent),
        "focused_inactive": (surface, base, text, surface, surface),
        "focused_tab_title": (surface, base, text),
        "unfocused": (surface, base, muted, surface, surface),
        "urgent": (critical, base, text, critical, critical),
    }
    return [f"client.{name} {' '.join(values)}".encode("ascii") for name, values in colors.items()]


def sway_palette(config_dir):
    defaults = default_settings(load_json(ROOT / "config/config.default.json"))
    settings = config_dir / "config.json"
    raw = None
    if settings.is_file():
        try:
            raw = load_json(settings)
        except (FileNotFoundError, ConfigError):
            raw = None
    default_name = defaults["theme"]["name"] if isinstance(defaults["theme"], dict) else defaults["theme"]
    selected_name = default_name
    lang = defaults["lang"]
    if isinstance(raw, dict):
        lang = language_or_system(raw.get("lang"))
        raw_theme = raw.get("theme")
        if isinstance(raw_theme, dict) and isinstance(raw_theme.get("name"), str):
            selected_name = raw_theme["name"]
        elif valid_theme_name(raw_theme):
            selected_name = raw_theme
    loaded, _ = load_theme(selected_name, config_dir, lang=lang)
    try:
        config = (
            validate_config(raw, defaults, named_accents=loaded.get("namedAccents"))
            if raw is not None else defaults
        )
    except ConfigError:
        config = defaults
        if selected_name != default_name:
            loaded, _ = load_theme(default_name, config_dir, lang=defaults["lang"])
    theme = config["theme"]
    bundled = load_json(ROOT / "themes" / f"{DEFAULT_THEME}.json")
    # A theme without a picture of its own shows DEFAULT_IMAGE, not the one of the theme filling its gaps.
    bundled.pop("wallpaper", None)
    mode = config["bar"]["panelMode"]
    light = (loaded.get("panelMode", "dark") if mode == "auto" else mode) == "light"
    palette = {**bundled, **loaded}
    if light:
        palette.update(bundled.get("light", {}))
        palette.update(loaded.get("light", {}))
    # The bundled dark base has Qt alpha first, whereas Sway decorations are opaque.
    palette["base"] = "#" + palette["base"][-6:]
    if isinstance(theme, dict):
        palette.update(palette_overrides(theme["source"], config_dir))
    if config["font"]:
        # The configured font wins over the theme's, like Theme.qml (configuredFont first).
        palette["font"] = config["font"]
    if "textScale" in config:
        # Only when config.json declares it: the foot theme keeps its 14 pixels otherwise.
        palette["textScale"] = config["textScale"]
    accent = config["bar"]["accent"]
    accents = loaded.get("namedAccents") or bundled["namedAccents"]
    if accent != "auto":
        palette["accent"] = accents[accent][light] if accent in accents else accent
    return palette


def session_wiring(content, source, files=SYSTEMD_SESSION_FILES, *, system_config=True):
    """Whether the configuration includes one of `files` and whether it starts the target by an exec.

    With `system_config`, an include of /etc/sway/config counts as naming them (it normally includes the
    drop-ins). Without it only the includes that name them count, those inside /etc/sway/config too.
    Whether an include loads a file is decided by expand_config (`loads`): its pattern, resolved
    (variables, `~`, relative to the file that has the include, `..` and links), matches the path as a
    glob does, and in a layered-include no file of the same name that exists now replaces it.
    """
    wanted = (*files, *((os.fsdecode(SYSTEM_CONFIG),) if system_config else ()))
    found = []
    try:
        # Includes of the file and of the files it includes, which may themselves include the system ones
        # or reach the session wiring by other means. The expansion drops include lines, so they are seen
        # as visited.
        expanded = expand_config(
            content.decode(errors="replace"), source, None, partial=True,
            visit=lambda loads: found.append(any(map(loads, wanted))),
        )["config"]
    except (OSError, ValueError, RuntimeError):
        return any(found), False
    return any(found), SESSION_TARGET_EXEC.search(expanded) is not None


def loads_systemd_session(content, source):
    """Whether the configuration already loads the distribution's session wiring (no second copy)."""
    return any(session_wiring(content, source))


def session_target_start(content, source, session_file=SESSION_TARGET_FILE):
    """The bar start (AUTOSTART or AUTOSTART_EXEC) for whether the target is started.

    It is started by an exec reached from the configuration (an exec of the user, or the session script
    of sway-systemd through an include of /etc/sway/config.d/*), or by `session_file` when an include
    (of the user, or the one the block adds) loads it and it exists now. The choice is made here, when
    the block is written; the line written probes nothing when it runs.
    """
    # An include of /etc/sway/config loads the file only if that one has an include that loads it: the
    # expansion follows the include and sees that one, so including /etc/sway/config alone is no wiring
    # here. The one of Fedora is a `$(layered-include PATTERN...)`: it is not run, its patterns (like
    # /etc/sway/config.d/*.conf) are the ones declared and the files they match are read, so an exec in
    # them, or in the config.d of the user, is seen. A file of the user with the same name (an empty
    # 10-systemd-session.conf) replaces the system one, which then loads nothing.
    named, executed = session_wiring(content, source, (str(session_file),), system_config=False)
    if executed:
        return AUTOSTART_EXEC
    # Without a wiring of the user the block adds its own include (*-systemd-*.conf), which loads the file too.
    if (named or not loads_systemd_session(content, source)) and Path(session_file).is_file():
        return AUTOSTART_EXEC
    return AUTOSTART


def with_block(content, keybindings, colors, wallpaper_lines, *, bindings, systemd_session=True,
               autostart=AUTOSTART):
    include = shlex.quote(str(keybindings))
    block = [PORTAL_ENVIRONMENT, *([SYSTEMD_SESSION_INCLUDE] if systemd_session else []),
             autostart, EXE_SAVES_STARTUP, FIRST_STEPS_STARTUP, *WINDOW_RULES]
    block.extend(bindings)
    outputs = shlex.quote(str(keybindings.with_name(OUTPUTS_FILE)))
    block.extend((b"include " + os.fsencode(include), b"include " + os.fsencode(outputs), *colors, *wallpaper_lines))
    return append_block(content, BEGIN, block, END)


def default_config():
    return f'# {t("autostart.base_config")}\n'.encode()


def generated_config(content):
    # The configured language can change after installation.
    for lang in LANGUAGES:
        with using_language(lang):
            if content in (default_config(), default_config() + b"include " + SYSTEM_CONFIG + b"\n"):
                return True
    return False


def config_words(line):
    # Keep quoting and escapes in each word so literal braces stay distinct.
    start = quote = None
    escaped = False
    for index, char in enumerate(line):
        if escaped:
            escaped = False
        elif char == ord("\\") and quote != ord("'"):
            escaped = True
        elif quote is not None:
            if char == quote:
                quote = None
        elif char in b"\"'":
            quote = char
        elif char in b" \t":
            if start is not None:
                yield line[start:index]
                start = None
            continue
        elif char == ord("#") and start is None:
            break
        if start is None:
            start = index
    if start is not None:
        yield line[start:]


def combo_key(combo):
    return frozenset(MODIFIER_ALIASES.get(part, part) for part in combo.strip(b"\"'").lower().split(b"+"))


def bound_combos(content, source, *, unbinds=False):
    """Every combination that `content` binds, includes followed, and those of the default mode.

    With `unbinds`, a combination that is only released counts too.
    """
    try:
        content = expand_config(content.decode(), source, None)["config"].encode()
    except (OSError, ValueError, RuntimeError):
        # A dynamic or unreadable include must not stop the installer from checking the main file.
        pass
    variables = {}
    existing = set()
    default_mode = set()
    # Open blocks: the words of a `bindsym … {` header, which Sway puts in front of each of its
    # lines, or None for any other block (mode, bar).
    open_blocks = []
    previous = []

    def expand(word):
        return re.sub(rb"\$[\w-]+", lambda match: variables.get(match[0], match[0]), word)

    for _, _, line in logical_lines(content.splitlines(keepends=True)):
        words = list(config_words(line))
        if not words:
            continue
        if words[0] == b"}":
            del open_blocks[-1:]
            continue
        if words == [b"{"]:
            # The brace can be on the line after its header.
            words = previous + words
        elif open_blocks and open_blocks[-1]:
            words = open_blocks[-1] + words
        previous = words
        if words[-1].endswith(b"{"):
            binding = words[0].lower() in (b"bindsym", b"bindcode", b"unbindsym", b"unbindcode")
            header = binding and words[-1] == b"{"
            # `mode default { … }` adds to the default mode: nothing to put in front of its lines.
            name = b" ".join(word for word in words[1:] if not word.startswith(b"--")).rstrip(b"{ \t")
            default = words[0].lower() == b"mode" and expand(name).strip(b"\"'") == b"default"
            open_blocks.append(words[:-1] if header else [] if default else None)
            continue
        directive = words[0].lower()
        if directive == b"set" and len(words) >= 3 and words[1].startswith(b"$"):
            variables[words[1]] = expand(b" ".join(words[2:]).strip(b"\"'"))
        if unbinds:
            directive = directive.removeprefix(b"un")
        if directive in (b"bindsym", b"bindcode"):
            combo = next((word for word in words[1:] if not word.startswith(b"--")), b"")
            key = combo_key(expand(combo))
            if directive == b"bindcode":
                # Of the codes only the middle button matters here: 274 is BTN_MIDDLE.
                if key not in (frozenset({b"274"}), frozenset({b"button2"})):
                    continue
                key = frozenset({b"button2"})
            existing.add(key)
            if None not in open_blocks:
                default_mode.add(key)
    return existing, default_mode


def missing_default_bindings(content, source, keybindings):
    """The managed bindings that `content` (without the managed block) still lacks."""
    include = f"\ninclude {shlex.quote(str(keybindings))}".encode()
    existing, _ = bound_combos(content + include, source)
    return [line for combo, line in DEFAULT_BINDINGS.items() if combo_key(combo) not in existing]


def title_close_binding(content, source):
    """The block line for the middle click, or none unless that button is known to be free.

    `content` leaves out the keybindings file of Settings, which unbinds a line of the block
    before it binds that button again. An include that cannot be followed may bind the button:
    as the line closes windows, it is not added then.
    """
    try:
        expand_config(content.decode(), source, None)
    except (OSError, ValueError, RuntimeError):
        return []
    # Only the default mode: a button of the bar or of another mode is not this one.
    _, taken = bound_combos(content, source)
    return [] if combo_key(b"button2") in taken else [TITLE_CLOSE]


def shortcuts_untouched(content, source, keybindings):
    """Whether no shortcut was changed or added, in Sway or in Settings; False whenever in doubt.

    `content` is the Sway configuration without the managed block.
    """
    lines = content.splitlines()
    # Without the swayshell base the whole configuration is the user's own.
    if MANAGED_BASE not in lines:
        return False
    try:
        own = b"\n".join(line for line in lines if line != BASE_INCLUDE)
        expanded = expand_config(own.decode(), source, None)["config"].encode()
        saved = keybindings.read_bytes().splitlines() if os.path.lexists(keybindings) else []
    except (OSError, ValueError, RuntimeError):
        return False
    if any(SHORTCUT_DIRECTIVE.search(b" ".join(config_words(line)))
           for _, _, line in logical_lines(expanded.splitlines(keepends=True))):
        return False
    # Comments only, or the empty list that Settings leaves once everything is restored.
    return all(line.strip() in (b"", OVERRIDES_TAG + b"[]")
               or (line.startswith(b"#") and not line.startswith(OVERRIDES_TAG)) for line in saved)


def new_shortcuts(content, source):
    """The block lines for the new shortcuts whose combination `content` leaves free."""
    # The base's bindings do not take a combination, as the new shortcuts replace them, but its
    # variables (`$mod`) name the keys of the user's own.
    base = (ROOT / "config/sway-base.conf").read_bytes().splitlines()
    variables = b"\n".join(line for line in base if line.split()[:1] == [b"set"])
    content = b"\n".join(variables if line == BASE_INCLUDE else line for line in content.splitlines())
    _, taken = bound_combos(content, source)
    free = [line for line in NEW_SHORTCUTS
            if combo_key(next(word for word in line.split()[1:] if not word.startswith(b"--"))) not in taken]
    return [NEW_SHORTCUTS_MARK, *free]


def direct_program(arguments):
    words = shlex.shlex(os.fsdecode(arguments), posix=True, punctuation_chars=True)
    words.whitespace_split = True
    try:
        word = next(words, "")
        if word == "--no-startup-id":
            word = next(words, "")
        while "=" in word and word.partition("=")[0].isidentifier():
            word = next(words, "")
    except ValueError:
        return ""
    return word.rsplit("/", 1)[-1]


def replacement_includes(words):
    replacements = []
    removed = False
    for word in words:
        path = word.strip(b"\"'")
        if path == SYSTEM_CONFIG:
            replacements.append(BASE_INCLUDE)
            removed = True
        elif path.startswith(SYSTEM_CONFIG + b".d/"):
            removed = True
        else:
            replacements.append(b"include " + word)
    return replacements if removed else None


def theme_wallpaper(palette):
    """The managed default wallpaper line: the bundled picture the theme names."""
    image = DEFAULT_IMAGE.with_name(palette.get("wallpaper") or DEFAULT_IMAGE.name)
    return default_desktop_line(image if image.is_file() else DEFAULT_IMAGE)


def set_theme_wallpaper(lines, begin, end, source, line):
    """Point the managed default wallpaper at `line`. True when that changes what is shown."""
    for index in range(begin + 1, end - 1):
        if lines[index].rstrip(b"\r\n") == DEFAULT_WALLPAPER and lines[index + 1].startswith(WALLPAPER):
            break
    else:
        return False
    if lines[index + 1].rstrip(b"\r\n") == line:
        return False
    lines[index + 1] = line + b"\n"
    # The user's own picture, after ours in the block or outside it, stays on screen.
    chosen = any(later.startswith(WALLPAPER) for later in lines[index + 2:end])
    return not chosen and bool(default_wallpaper(b"".join(lines[:begin] + lines[end + 1:]), source))


def default_wallpaper(content, source, picture=None):
    try:
        content = expand_config(content.decode(), source, None)["config"].encode()
    except (OSError, ValueError, RuntimeError):
        pass
    output_block = False
    for _, _, line in logical_lines(content.splitlines(keepends=True)):
        words = list(config_words(line))
        if not words:
            continue
        directive = words[0].lower()
        if directive == b"output":
            if any(word in (b"bg", b"background") for word in words[2:]):
                return []
            output_block = b"{" in words[2:]
        elif output_block and directive in (b"bg", b"background"):
            return []
        elif directive == b"}":
            output_block = False
        elif directive in (b"exec", b"exec_always") and direct_program(line.lstrip()[len(directive):]) == "swaybg":
            return []
    return [DEFAULT_WALLPAPER, picture or default_desktop_line()]


def inspect_config(content, *, keep_original_bar):
    lines = content.splitlines(keepends=True)
    # Scan the original physical lines. Only mark a range once its closing brace is known.
    ranges = []
    direct_execs = []
    bar_count = 0
    depth = 0
    bar_start = pending_bar = None
    for start, end, line in logical_lines(lines):
        words = list(config_words(line))
        if not words:
            continue
        directive = words[0].lower()
        if directive in (b"exec", b"exec_always"):
            program = direct_program(line.lstrip()[len(directive):])
            if program in BAR_PROGRAMS:
                direct_execs.append((start + 1, program))
            pending_bar = None
            continue  # The command's arguments are shell syntax.
        if keep_original_bar:
            continue
        if depth == 0:
            if directive == b"include":
                replacements = replacement_includes(words[1:])
                if replacements is not None:
                    prefix = [line + b"\n" for include in replacements
                              for line in (MANAGED_INCLUDE, include)]
                    ranges.append((start, end, prefix))
            if pending_bar is not None and words == [b"{"]:
                bar_start = pending_bar
            elif directive == b"bar" and any(
                word.startswith(b"{") and not word.strip(b"{}") for word in words[1:3]
            ):
                bar_start = start
            pending_bar = start if directive == b"bar" and len(words) <= 2 else None

        depth = max(0, depth + sum(
            word.count(b"{") - word.count(b"}") for word in words if not word.strip(b"{}")
        ))
        if bar_start is not None and depth == 0:
            ranges.append((bar_start, end, []))
            bar_count += 1
            bar_start = None
            pending_bar = None

    if bar_start is not None:
        raise ValueError(t("autostart.incomplete_bar", line=bar_start + 1))
    for start, end, prefix in reversed(ranges):
        lines[start:end] = prefix + [DISABLED + line for line in lines[start:end]]
    return b"".join(lines), bar_count, direct_execs


def restore_directives(content):
    lines = iter(content.splitlines(keepends=True))
    restored = []
    for line in lines:
        if line.rstrip(b"\r\n") in (MANAGED_INCLUDE, MANAGED_BASE):
            following = next(lines, b"")
            if following.startswith(b"include "):
                continue
            restored.append(line)
            line = following
        restored.append(line.removeprefix(DISABLED))
    return b"".join(restored)


def update_login_profile(path, *, uninstall, preview):
    exists = os.path.lexists(path)
    if uninstall and not path.exists():
        return
    target = path.resolve(strict=exists)
    if target.is_relative_to("/etc"):
        if uninstall:
            return
        raise ValueError(t("autostart.system_config"))
    original = b""
    mode = 0o600
    if exists:
        metadata = target.stat()
        if not stat.S_ISREG(metadata.st_mode):
            if uninstall:
                return
            raise ValueError(t("autostart.regular_profile"))
        original = target.read_bytes()
        mode = metadata.st_mode & 0o777
    parts = split_block(original, PROFILE_BEGIN, PROFILE_END)
    if uninstall and parts is None:
        return
    content = original if parts is None else b"".join(parts)
    created = not exists
    if parts is not None:
        lines = original.splitlines(keepends=True)
        start, end = block_bounds(lines, PROFILE_BEGIN, PROFILE_END)
        created = CREATED_PROFILE in (line.rstrip(b"\r\n") for line in lines[start + 1:end])
    header = (CREATED_PROFILE,) if created else ()
    block = (*header, *TTY_LOGIN)
    if uninstall:
        updated = content
    elif parts is None or not parts[1]:
        updated = append_block(content, PROFILE_BEGIN, block, PROFILE_END)
    else:
        # An earlier block is replaced where it is: the lines after it must not start running first.
        updated = parts[0] + append_block(b"", PROFILE_BEGIN, block, PROFILE_END) + parts[1]
    if updated == original:
        return False
    remove_file = uninstall and created and not updated and not path.is_symlink()
    if exists and not remove_file and not os.access(target, os.W_OK):
        raise PermissionError(t("autostart.file_writable", target=target))
    check_writable_directory(target.parent)
    if not preview:
        if remove_file:
            target.unlink()
        else:
            write_file(target, updated, mode)
    return True


def refresh_login_blocks():
    """Bring the login block of an earlier install up to date: an update does not run the installer.

    Only a profile that already holds the block is written; one that cannot be is reported, the
    others go on and the result is False. The candidates are those of scripts/install.sh.
    """
    home = Path.home()
    paths = [home / name for name in (".bash_profile", ".bash_login", ".profile", ".zprofile")]
    if os.environ.get("ZDOTDIR"):
        paths.append(home / os.environ["ZDOTDIR"] / ".zprofile")
    elif "ZDOTDIR" not in os.environ and zsh_sets_zdotdir(home):
        print(t("autostart.zdotdir_unknown"), file=sys.stderr)
    succeeded = True
    for path in {path.resolve(): path for path in paths}.values():
        try:
            if path.is_file() and split_block(path.read_bytes(), PROFILE_BEGIN, PROFILE_END) is not None:
                update_login_profile(path, uninstall=False, preview=False)
        except (OSError, RuntimeError, ValueError) as error:
            print(f"{path}: {failure_reason(error)}", file=sys.stderr)
            succeeded = False
    return succeeded


def zsh_sets_zdotdir(home):
    """Whether the login shell is zsh and a zshenv assigns ZDOTDIR: read as text, never run."""
    if Path(os.environ.get("SHELL", "")).name != "zsh":
        return False
    for path in (home / ".zshenv", Path("/etc/zshenv")):
        try:
            if path.is_file() and re.search(rb"(?m)^[^#\n]*\bZDOTDIR:?=", path.read_bytes()):
                return True
        except OSError as error:
            print(f"{path}: {failure_reason(error)}", file=sys.stderr)
    return False


def check_writable_directory(path):
    while not os.path.lexists(path):
        path = path.parent
    if not path.is_dir() or not os.access(path, os.W_OK | os.X_OK):
        raise PermissionError(t("autostart.directory_writable", path=path))


def ensure_user_file(path):
    """An empty private file for the managed block to include; an existing one is kept."""
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        os.close(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
    except FileExistsError:
        if not stat.S_ISREG(path.lstat().st_mode):
            raise ValueError(t("autostart.regular_user_file", path=path)) from None


def effective_colors(colors, before, after, source):
    """Drop the color classes redefined after the managed block: Sway keeps the last one."""
    marker = b"# swayshell-colors-after-here"
    try:
        # Earlier content stays so later includes can use its variables.
        text = b"".join((*before, marker + b"\n", *after)).decode()
        expanded = expand_config(text, source, None)["config"].encode()
        after = expanded.split(marker, 1)[1].splitlines(keepends=True)
    except (OSError, ValueError, RuntimeError):
        # A dynamic or unreadable include still leaves the main file's own overrides.
        pass
    redefined = {next(config_words(line), b"").lower() for _, _, line in logical_lines(after)}
    return [rule for rule in colors if rule.split(b" ", 1)[0] not in redefined]


def update_client_colors(path, colors=None, *, preview=False, wallpaper=None, title_close=False):
    """Refresh appearance rules in an existing managed block.

    Return the color rules still in effect after the user's own lines, or None without a block.
    A theme wallpaper line that changes what is shown is returned with them.
    The middle click is added or removed only with `title_close`: whoever asks for it must also
    bring the running session up to date.
    """
    if not path.exists():
        return None
    target = path.resolve(strict=True)
    if target.is_relative_to("/etc") or path.parent.resolve().is_relative_to("/etc"):
        return None
    metadata = target.stat()
    if not stat.S_ISREG(metadata.st_mode):
        raise ValueError(t("autostart.regular_file"))
    original = target.read_bytes()
    lines = original.splitlines(keepends=True)
    bounds = block_bounds(lines)
    if bounds is None:
        return None
    begin, end = bounds
    effective = effective_colors(colors, lines[:begin], lines[end + 1:], target) if colors else []
    if wallpaper is not None and set_theme_wallpaper(lines, begin, end, target, wallpaper):
        effective = [*effective, wallpaper]
    seen = {LEGACY_FLOAT_MAINTENANCE, LEGACY_UTILITY_BORDER, *LEGACY_PANEL_EFFECTS}
    close = []
    if title_close:
        own = [line for line in lines[begin + 1:end]
               if line.rstrip(b"\r\n") != TITLE_CLOSE and not line.startswith(b"include ")]
        close = title_close_binding(b"".join([*lines[:begin], *own, *lines[end + 1:]]), target)
        if not close:
            seen.add(TITLE_CLOSE)  # A binding of the user replaces ours.
    rules = (*WINDOW_RULES, *close)
    commands = tuple(line.split(b" ", 1)[0] + b" " for line in colors or ())
    fresh = [line + b"\n" for line in colors or ()]
    block = []
    placed = False
    for line in lines[begin + 1:end]:
        rule = line.rstrip(b"\r\n")
        if line.startswith(commands):
            # Keep the colors where the installer wrote them: only the values change.
            if not placed:
                block.extend(fresh)
                placed = True
            continue
        if rule in seen:
            continue
        if rule == LEGACY_PORTAL_ENVIRONMENT:
            line = PORTAL_ENVIRONMENT + b"\n"
        if rule in rules:
            seen.add(rule)
        block.append(line)
    if close and TITLE_CLOSE not in seen:
        # Ahead of keybindings.conf, so that what Settings changes comes after it.
        include = next((index for index, line in enumerate(block) if line.startswith(b"include ")
                        and line.rstrip(b"\r\n") != SYSTEMD_SESSION_INCLUDE), None)
        if include is not None:
            block.insert(include, TITLE_CLOSE + b"\n")
            seen.add(TITLE_CLOSE)
    block.extend(rule + b"\n" for rule in rules if rule not in seen)
    if not placed:
        block.extend(fresh)
    lines[begin + 1:end] = block
    updated = b"".join(lines)
    if updated != original:
        if not os.access(target, os.W_OK):
            raise PermissionError(t("autostart.file_writable", target=target))
        if not preview:
            write_file(target, updated, metadata.st_mode & 0o777)
    return effective


def apply_client_colors(colors):
    """Recolor the running session without a reload; having no usable session is not an error."""
    swaymsg = shutil.which("swaymsg")
    if not swaymsg or not os.environ.get("SWAYSOCK"):
        return
    try:
        # Colors are six-digit RGB; a wallpaper line comes from default_desktop_line, which rejects
        # paths with quotes or separators.
        subprocess.run(  # noqa: S603 - fixed Sway IPC commands, arguments validated by their builders
            [swaymsg, "-q", "; ".join(rule.decode() for rule in colors)], check=False, timeout=3,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
    except (OSError, subprocess.SubprocessError):
        pass


def default_sway_configs():
    """The files where the installer writes the managed block."""
    return (xdg_dir("XDG_CONFIG_HOME", ".config").with_name("sway") / "config", Path.home() / ".sway/config")


def active_sway_config():
    """The one of those files that Sway reads, or None: ~/.sway/config goes first."""
    return next((path for path in reversed(default_sway_configs()) if path.is_file()), None)


def has_line(path, line):
    return path.is_file() and line in path.read_bytes().splitlines()


def title_close_rebound(config):
    """Whether what follows our middle click, keybindings.conf of Settings among it, takes that button."""
    lines = config.read_bytes().splitlines(keepends=True)
    begin, end = block_bounds(lines)
    later = [line for line in lines[begin + 1:end] if line.rstrip(b"\r\n") != TITLE_CLOSE]
    _, taken = bound_combos(b"".join([*later, *lines[end + 1:]]), config.resolve(), unbinds=True)
    return combo_key(b"button2") in taken


def apply_window_rules(path):
    swaymsg = shutil.which("swaymsg")
    if not swaymsg:
        raise RuntimeError(t("cli.sway_window_rules_failed"))
    # Sway discards a rule whose criteria and command match one it already has, including those
    # of its configuration (criteria_already_exists in sway/commands/for_window.c).
    subprocess.run(  # noqa: S603 - fixed Sway IPC commands
        [swaymsg, "-q", "; ".join(rule.decode() for rule in WINDOW_RULES)], check=True, timeout=3,
    )
    # The running session is ready. Persist the rules in our block for subsequent reloads. Nothing
    # is asked of Sway to find the file: the block lives where the installer wrote it, and a file
    # that already has the rules is not written again.
    added = removed = False
    with config_lock():
        active = active_sway_config() if path is None else path
        for config in default_sway_configs() if path is None else (path,):
            had = has_line(config, TITLE_CLOSE)
            update_client_colors(config, title_close=True)
            has = has_line(config, TITLE_CLOSE)
            # Only the file Sway reads changes the session, and a later binding there is the one
            # in force: the session's button is left alone.
            if config == active and had != has and not title_close_rebound(config):
                added, removed = has, had
    if removed:
        # Gone from the block: a binding of the user ahead of it was overridden by ours when Sway
        # read the file, and only reading it again brings it back.
        if blocks(reload_config()):
            print(t("cli.sway_middle_click_reload_needed", path=active), file=sys.stderr)
    elif added:
        # New in the block: the running session gets it too, without a reload.
        subprocess.run(  # noqa: S603 - fixed Sway IPC command
            [swaymsg, "-q", TITLE_CLOSE.decode()], check=True, timeout=3,
        )


def require_valid_reload(target, restore=None, *, replaced=None, notify=False, stopped=()):
    """Stop when Sway rejects the configuration, after `restore` puts the previous one back.

    A signal in `stopped` asks the process to end: what was not confirmed is undone too.
    """
    result = check_reload(target, replaced=replaced)
    if stopped:
        result = INTERRUPTED
        stopped.clear()  # answered: the files go back and the message says why
    if not blocks(result):
        if result and notify:
            print(t(result), file=sys.stderr)
        return
    if restore is not None and not restore():
        result += "_unrestored"
    raise ValueError(t(result))


def validate_candidate(path, content):
    """Validate `content` as the future `path`, from a temporary file that leaves no trace."""
    # Beside `path` when possible: Sway resolves relative includes from there.
    directory = path.parent if path.parent.is_dir() and os.access(path.parent, os.W_OK) else None
    with (
        deferred_stop() as stopped,  # the temporary file is removed even then
        NamedTemporaryFile(dir=directory, prefix=".swayshell-check-", suffix=".conf") as candidate,
    ):
        candidate.write(content)
        candidate.flush()
        require_valid_reload(Path(candidate.name), replaced=path, notify=True, stopped=stopped)


def restore_written(path, target, original, mode, written):
    """Undo our own write; False when the file is no longer the one written here or cannot be restored."""
    def unchanged():
        if path.resolve() != target or file_version(target.lstat()) != written:
            raise ValueError(t("autostart.regular_file"))

    try:
        if original is None:
            unchanged()
            target.unlink()
        else:
            write_file(target, original, mode, before_replace=unchanged)
    except (OSError, RuntimeError, ValueError):
        return False
    return True


def add_new_shortcuts(keybindings):
    """Give the new shortcuts after an update, which does not run the installer, if none was touched."""
    config = active_sway_config()
    if config is None:
        return
    original = config.read_bytes()
    lines = original.splitlines(keepends=True)
    parts = split_block(original)
    include = b"include " + os.fsencode(shlex.quote(str(keybindings))) + b"\n"
    if parts is None or NEW_SHORTCUTS_MARK + b"\n" in lines or include not in lines:
        return
    content = b"".join(parts)
    target = config.resolve()
    if not shortcuts_untouched(content, target, keybindings):
        return
    # write_file replaces the file, so a read-only one has to be refused here, as the installer does.
    if not os.access(target, os.W_OK):
        raise PermissionError(t("autostart.file_writable", target=target))
    index = lines.index(include)
    lines[index:index] = [line + b"\n" for line in new_shortcuts(content, target)]
    write_file(target, b"".join(lines), target.stat().st_mode & 0o777)
    # Sway already loaded the previous text, and without the installer nothing else reloads it.
    if in_session() and blocks(reload_config()):
        print(t("cli.keybindings_reload_needed", path=config), file=sys.stderr)


def update(path, *, uninstall, dry_run, check=False, keep_original_bar=False, keybindings=None, validate=False):
    original = None
    upgrade = None
    mode = 0o600
    exists = os.path.lexists(path)
    if not exists and uninstall:
        return
    target = path.resolve(strict=exists)
    if target.is_relative_to("/etc") or path.parent.resolve().is_relative_to("/etc"):
        if uninstall:
            return
        raise ValueError(t("autostart.system_config"))
    if exists:
        metadata = target.stat()
        if not stat.S_ISREG(metadata.st_mode):
            raise ValueError(t("autostart.regular_file"))
        mode = metadata.st_mode & 0o777
        original = target.read_bytes()

    parts = split_block(original) if original is not None else None
    has_managed_base = original is not None and MANAGED_BASE in original.splitlines()
    if uninstall:
        updated = restore_directives(original if parts is None else b"".join(parts))
    else:
        content = default_config() if original is None else restore_directives(
            original if parts is None else b"".join(parts),
        )
        generated = parts is not None and generated_config(content)
        if generated:
            content = content.removesuffix(b"include " + SYSTEM_CONFIG + b"\n")
        converted, bar_count, direct_execs = inspect_config(
            content, keep_original_bar=keep_original_bar,
        )
        if original is None or generated or has_managed_base:
            # Keep the base ahead of bindings and variables a user adds after installation.
            if converted.startswith(b"# ") and b"\n" in converted:
                header, converted = converted.split(b"\n", 1)
                header += b"\n"
            else:
                header = b""
            converted = header + MANAGED_BASE + b"\n" + BASE_INCLUDE + b"\n" + converted
        keybindings = keybindings or xdg_dir("XDG_CONFIG_HOME", ".config") / "keybindings.conf"
        if not keybindings.is_absolute() or any(char in str(keybindings) for char in "\r\n;,"):
            raise ValueError(t("autostart.keybindings_path", path=keybindings))
        preserved = preserved_wallpaper_lines(original) if parts is not None else []
        palette = sway_palette(keybindings.parent)
        # Managed listener lines of an older version (no `before-sleep`) are replaced by the
        # current one; a listener of the user, inside or outside the block, is left alone.
        upgrade = listener_upgrade(b"\n".join(preserved), converted)
        if upgrade is not None:
            preserved = [line.removesuffix(b"\n") for line in without_listener([line + b"\n" for line in preserved])]
        wallpaper = default_wallpaper(converted, target, theme_wallpaper(palette)) + preserved
        wallpaper += (listener_lines(b"\n".join([converted, *preserved])) if upgrade is None
                      else upgraded_listener_lines(upgrade))
        bindings = missing_default_bindings(converted, target, keybindings)
        bindings += title_close_binding(converted, target)
        # Once given they stay, even if other shortcuts are changed later.
        if (NEW_SHORTCUTS_MARK in (original or b"").splitlines()
                or shortcuts_untouched(converted, target, keybindings)):
            bindings += new_shortcuts(converted, target)
        updated = with_block(converted, keybindings, client_colors(palette),
                             wallpaper,
                             bindings=bindings,
                             systemd_session=not loads_systemd_session(converted, target),
                             autostart=session_target_start(converted, target))
        if not check:
            if bar_count and dry_run:
                print(t("autostart.dry_disable_bars", count=bar_count, path=path))
            for line, program in direct_execs:
                print(t("autostart.bar_exec", path=path, line=line, program=program), file=sys.stderr)
    if not uninstall:
        missing = []
        for user_file in (keybindings, keybindings.with_name(OUTPUTS_FILE)):
            if not os.path.lexists(user_file):
                check_writable_directory(user_file.parent)
                missing.append(user_file)
            elif not stat.S_ISREG(user_file.lstat().st_mode):
                raise ValueError(t("autostart.regular_user_file", path=user_file))
    if updated == original:
        if dry_run or check:
            if validate and not uninstall:
                require_valid_reload(path, notify=True)
        elif not uninstall:
            for user_file in missing:
                ensure_user_file(user_file)
        return

    remove_file = (uninstall and (parts is not None or has_managed_base)
                   and not path.is_symlink() and generated_config(updated))
    if original is not None and not remove_file and not os.access(target, os.W_OK):
        raise PermissionError(t("autostart.file_writable", target=target))
    check_writable_directory(target.parent)
    backup = path.with_name(path.name + ".swayshell.bak")
    needs_backup = not uninstall and original is not None and not os.path.lexists(backup)
    if needs_backup and target.parent != path.parent:
        check_writable_directory(path.parent)  # The backup lives beside the link.
    if dry_run or check:
        if validate and not uninstall:
            # The file that would be written, so a rejected one stops before any change.
            validate_candidate(path, updated)
        return

    if not uninstall:
        for user_file in missing:
            ensure_user_file(user_file)
    if remove_file:
        target.unlink()
    else:
        if not target.parent.is_dir():
            target.parent.mkdir(mode=0o700, parents=True)
        if needs_backup:
            # Keep a single private backup of the original user config.
            write_file(backup, original, 0o600, backup=True)
        with deferred_stop() if validate and not uninstall else nullcontext(()) as stopped:
            metadata = write_file(target, updated, mode)
            if validate and not uninstall:
                written = file_version(metadata)
                # `path`, not the resolved link: Sway resolves relative includes from where it reads.
                require_valid_reload(path, lambda: restore_written(path, target, original, mode, written),
                                     stopped=stopped)
        if not uninstall and bar_count:
            print(t("autostart.disabled_bars", count=bar_count, path=path))
    if upgrade is not None and in_session():
        # Sway only runs `exec` at startup: without this the listener of the previous version
        # (no `before-sleep`) would keep running, and sleeping unlocked, until the next login.
        try:
            relaunch_listener(upgrade)
        except WallpaperError as error:
            print(t(str(error)), file=sys.stderr)


def parse_args():
    parser = argparse.ArgumentParser(description=t("autostart.description"))
    parser.add_argument("path", nargs="?", type=Path)
    operation = parser.add_mutually_exclusive_group()
    operation.add_argument("--uninstall", action="store_true")
    operation.add_argument("--colors-only", action="store_true")
    operation.add_argument("--window-rules", action="store_true")
    operation.add_argument("--new-shortcuts", action="store_true")
    operation.add_argument("--refresh-login", action="store_true")
    preview = parser.add_mutually_exclusive_group()
    preview.add_argument("--dry-run", action="store_true")
    preview.add_argument("--check", action="store_true")
    parser.add_argument("--keep-original-bar", action="store_true")
    parser.add_argument("--keybindings", type=Path)
    parser.add_argument("--login-profile", action="store_true")
    parser.add_argument("--validate", action="store_true")
    args = parser.parse_args()
    pathless = args.colors_only or args.window_rules or args.new_shortcuts or args.refresh_login
    if args.path is None and not pathless:
        parser.error(t("autostart.path_required"))
    return args


# The system errors a profile can meet, by number: the text of the system (strerror) is English, so the
# reason is taken from the catalog.
SYSTEM_ERRORS = {
    errno.EACCES: "autostart.error_access",
    errno.EBUSY: "autostart.error_busy",
    errno.EDQUOT: "autostart.error_quota",
    errno.EIO: "autostart.error_io",
    errno.EISDIR: "autostart.error_is_directory",
    errno.ELOOP: "autostart.error_loop",
    errno.ENAMETOOLONG: "autostart.error_name_too_long",
    errno.ENOENT: "autostart.error_missing",
    errno.ENOSPC: "autostart.error_no_space",
    errno.ENOTDIR: "autostart.error_not_directory",
    errno.EPERM: "autostart.error_permission",
    errno.EROFS: "autostart.error_read_only",
}


def failure_reason(error):
    """Why it failed, in the language of the texts: a system error by its number, any other by its message."""
    if not isinstance(error, OSError) or error.errno is None:
        return str(error)
    key = SYSTEM_ERRORS.get(error.errno)
    if key is not None:
        return t(key)
    return t("autostart.error_system", name=errno.errorcode.get(error.errno, error.errno))


def main():
    with using_language(configured_language()):
        with argparse_messages():
            args = parse_args()
        preview = args.dry_run or args.check
        try:
            if args.window_rules:
                if not preview:
                    apply_window_rules(args.path)
                return 0
            with nullcontext() if preview else config_lock():
                if args.colors_only:
                    config_dir = xdg_dir("XDG_CONFIG_HOME", ".config")
                    palette = sway_palette(config_dir)
                    colors = client_colors(palette)
                    paths = (args.path,) if args.path else default_sway_configs()
                    wallpaper = theme_wallpaper(palette)
                    results = [update_client_colors(path, colors, preview=preview, wallpaper=wallpaper)
                               for path in paths]
                    # An explicit --path targets another setup: leave the real session and foot alone.
                    if not preview and args.path is None:
                        # Without a managed block the session keeps the user's own colors.
                        managed = [result for result in results if result is not None]
                        # A class the user redefines in any managed config is left alone.
                        live = [rule for rule in (*colors, wallpaper)
                                if managed and all(rule in result for result in managed)]
                        if live:
                            apply_client_colors(live)
                        try:
                            foot_status, foot_changed = apply_foot_theme(config_dir, palette)
                        except OSError:
                            print(t("cli.foot_theme_failed"), file=sys.stderr)
                        except (KeyError, ValueError):
                            # An incomplete palette must never abort --colors-only.
                            print(t("cli.foot_palette_incomplete"), file=sys.stderr)
                        else:
                            if foot_status == "kept" and foot_changed:
                                print(t("cli.foot_user_config"), file=sys.stderr)
                elif args.refresh_login:
                    if not preview and not refresh_login_blocks():
                        return 1
                elif args.new_shortcuts:
                    if not preview:
                        add_new_shortcuts(args.keybindings
                                          or xdg_dir("XDG_CONFIG_HOME", ".config") / "keybindings.conf")
                elif args.login_profile:
                    changed = update_login_profile(args.path, uninstall=args.uninstall, preview=preview)
                    # The installer's --dry-run asks whether a refresh would change the block: the path
                    # (data, not text) is printed only then.
                    if args.dry_run and not args.uninstall and changed:
                        print(args.path)
                else:
                    update(args.path, uninstall=args.uninstall, dry_run=args.dry_run,
                           check=args.check, keep_original_bar=args.keep_original_bar, keybindings=args.keybindings,
                           validate=args.validate)
        except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as error:
            # --colors-only and --window-rules may come without a path: then there is no file to name.
            # With --login-profile the installer reads "path: reason" (plain text: it takes the path off
            # to warn with the reason alone); the reason comes from the catalog, in the language of the
            # texts, also when the error is the system's.
            if args.login_profile:
                print(f"{args.path}: {failure_reason(error)}", file=sys.stderr)
            else:
                print(f"{str(args.path)!r}: {str(error)!r}" if args.path else str(error), file=sys.stderr)
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
