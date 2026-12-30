"""Actualizar el bloque de swayshell en la configuración de Sway."""

import argparse
import errno
import json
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
# login when sway is missing does not inherit it.
TTY_LOGIN = (
    b'if [ -z "${WAYLAND_DISPLAY:-}" ] && [ -z "${DISPLAY:-}" ]; then',
    b'    if [ "$(tty 2>/dev/null)" = /dev/tty1 ]; then',
    b'        export XDG_CURRENT_DESKTOP=sway',
    b'        exec sway',
    b'    elif [ "${KMS_START_SCRIPT:-}" = kmscon-launch-gui ] && [ "${XDG_VTNR:-}" = 1 ] &&',
    b'         [ -z "${TMUX:-}" ] && [ -z "${STY:-}" ] && [ -z "${ZELLIJ:-}" ] &&',
    b'         [ -z "${SSH_CONNECTION:-}" ] && [ "${SWAYSHELL_AUTOSTART:-}" != off ]; then',
    b"        exec /bin/sh -c '",
    rb'''            { swayshell_sway=$(kmscon-launch-gui sh -c '\''XDG_CURRENT_DESKTOP=sway sway 4>&-; echo "$?" >&4'\'' 4>&1 >&3 3>&-) ||''',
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
# the bar does not start. swayshell never starts the target: session.sh of sway-systemd ends if it is
# already active.
RESTART_BAR = b"systemctl --user restart swayshell.service"
TRY_RESTART_BAR = b"systemctl --user try-restart swayshell.service"
SESSION_TARGET_FILE = "/etc/sway/config.d/10-systemd-session.conf"
AUTOSTART = autostart_line(RESTART_BAR)
AUTOSTART_EXEC = autostart_line(TRY_RESTART_BAR)
PORTAL_ENVIRONMENT = (
    b"exec dbus-update-activation-environment --systemd "
    b"WAYLAND_DISPLAY SWAYSOCK XDG_CURRENT_DESKTOP=sway DISPLAY"
)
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
WINDOW_RULES = (FLOAT_ABOUT, FLOAT_MAINTENANCE, FLOAT_UTILITIES, TERMINAL_BORDER)
OPEN_FILES = b"bindsym Mod4+e exec --no-startup-id ~/.local/bin/swayshell-keys files"
OPEN_TASK_MANAGER = b"bindsym Control+Shift+Escape exec --no-startup-id ~/.local/bin/swayshellctl task-manager"
OPEN_TASK_VIEW = b"bindsym Mod4+Tab exec --no-startup-id ~/.local/bin/swayshell-keys task-view"
# The search palette of crystalshell; the command does nothing with other themes.
OPEN_SEARCH = b"bindsym Mod4+p exec --no-startup-id ~/.local/bin/swayshell-keys search"
NEXT_WINDOW = b"bindsym Mod1+Tab focus next"
PREVIOUS_WINDOW = b"bindsym Mod1+Shift+Tab focus prev"
DEFAULT_BINDINGS = {b"mod4+e": OPEN_FILES, b"control+shift+escape": OPEN_TASK_MANAGER,
                    b"mod4+tab": OPEN_TASK_VIEW, b"mod4+p": OPEN_SEARCH,
                    b"mod1+tab": NEXT_WINDOW, b"mod1+shift+tab": PREVIOUS_WINDOW}
# Sway accepts several names for one modifier; compare combinations by a single one.
MODIFIER_ALIASES = {b"ctrl": b"control", b"alt": b"mod1", b"super": b"mod4", b"logo": b"mod4"}
START_COMBO = frozenset((b"mod4", b"space"))
TOGGLE_COMBO = frozenset((b"mod4", b"control", b"space"))
CLOSE_COMBO = frozenset((b"mod1", b"f4"))
OPEN_START = b"Mod4+space exec --no-startup-id ~/.local/bin/swayshell-keys startmenu"
FOCUS_TOGGLE = b"focus mode_toggle"
TOGGLE_FOCUS = b"bindsym Mod4+Control+space " + FOCUS_TOGGLE
UNBIND_TOGGLE = b"unbindsym Mod4+Control+space"
# A rolled back base does not bind Mod4+Control+space, and Sway rejects removing a missing binding.
TOGGLE_GUARD = b"bindsym --no-warn Mod4+Control+space nop"
CLOSE_WINDOW = b"bindsym Mod1+F4 kill"
# Stands for the origin of a choice that no base binding holds; a rolled back shell ignores it.
KEPT_ORIGIN = "Mod4+Control+Mod3+F34"
# The first line of a keybindings.conf written from Settings (shell/core/SwayKeys.js).
OVERRIDES_TAG = b"# swayshell-overrides: "
# The options by which Sway tells two bindings of one combination apart (SWAY_BINDING_FLAGS there).
IDENTITY_OPTIONS = frozenset((b"--release", b"--locked", b"--inhibited", b"--whole-window", b"--border",
                              b"--exclude-titlebar"))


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


def scan_bindings(content, source):
    """Every combination bound in `content` and, for the default mode, the commands given to each."""
    try:
        content = expand_config(content.decode(), source, None)["config"].encode()
    except (OSError, ValueError, RuntimeError):
        # A dynamic or unreadable include must not stop the installer from checking the main file.
        pass
    variables = {}
    existing = set()
    commands = {}
    # Open blocks: the words of a `bindsym … {` header, which Sway puts in front of each of its
    # lines, or None for any other block (mode, bar).
    blocks = []
    previous = []

    def expand(word):
        return re.sub(rb"\$[\w-]+", lambda match: variables.get(match[0], match[0]), word)

    for _, _, line in logical_lines(content.splitlines(keepends=True)):
        words = list(config_words(line))
        if not words:
            continue
        if words[0] == b"}":
            del blocks[-1:]
            continue
        if words == [b"{"]:
            # The brace can be on the line after its header.
            words = previous + words
        elif blocks and blocks[-1]:
            words = blocks[-1] + words
        previous = words
        if words[-1].endswith(b"{"):
            blocks.append(words[:-1] if words[0].lower() == b"bindsym" and words[-1] == b"{" else None)
            continue
        directive = words[0].lower()
        if directive == b"set" and len(words) >= 3 and words[1].startswith(b"$"):
            variables[words[1]] = expand(b" ".join(words[2:]).strip(b"\"'"))
        if directive == b"bindsym":
            index = next((i for i in range(1, len(words)) if not words[i].startswith(b"--")), len(words))
            key = combo_key(expand(words[index] if index < len(words) else b""))
            existing.add(key)
            if None not in blocks:
                # The options stay with the command: a binding with --locked or --to-code is not the stock one.
                commands.setdefault(key, []).append(expand(b" ".join(words[1:index] + words[index + 1:])))
        elif directive == b"unbindsym" and len(words) == 2 and None not in blocks:
            # Only the focus toggle's new default: the empty command says nothing runs there now.
            key = combo_key(expand(words[1]))
            if key == TOGGLE_COMBO and key in commands:
                commands[key].append(b"")
    return existing, commands


def missing_default_bindings(content, source, keybindings):
    """The managed bindings that `content` (without the managed block) still lacks."""
    include = f"\ninclude {shlex.quote(str(keybindings))}".encode()
    existing, _ = scan_bindings(content + include, source)
    missing = [line for combo, line in DEFAULT_BINDINGS.items() if combo_key(combo) not in existing]
    # Settings bindings load after the block and win over it. These defaults ignore them, so
    # that the combinations Settings unbinds are still there on the next update.
    _, commands = scan_bindings(content, source)
    start, toggle = commands.get(START_COMBO), commands.get(TOGGLE_COMBO)
    if start is None:
        missing.append(b"bindsym " + OPEN_START)
    elif set(start) == {FOCUS_TOGGLE} and set(toggle or ()) <= {FOCUS_TOGGLE}:
        # The stock binding of Super+Space moves to Super+Ctrl+Space.
        missing.append(b"bindsym --no-warn " + OPEN_START)
        if toggle is None:
            missing.append(TOGGLE_FOCUS)
    elif (start == [OPEN_START.partition(b" ")[2]] and toggle and toggle[0] == FOCUS_TOGGLE
          and toggle[-1] not in (FOCUS_TOGGLE, b"")):
        # An own shortcut after the base took the toggle's new default: the toggle stays on Super+Space.
        missing.append(b"bindsym --no-warn Mod4+space " + FOCUS_TOGGLE)
    if CLOSE_COMBO not in commands:
        missing.append(CLOSE_WINDOW)
    return missing


def binds(line, combo):
    """Whether this line of keybindings.conf binds `combo` in the default mode."""
    words = line.split()
    return (line.startswith(b"bindsym ")
            and next((combo_key(word) for word in words[1:] if not word.startswith(b"--")), None) == combo)


def binding_options(words):
    """The leading options of a binding that keep it apart from another one of its combination."""
    options = []
    for word in words:
        if not word.startswith(b"--"):
            break
        if word in IDENTITY_OPTIONS or word.startswith(b"--input-device="):
            options.append(word)
    return tuple(sorted(options))


def override_lines(lines, combo):
    """The words of each line of keybindings.conf that binds or unbinds `combo` in the default mode."""
    for line in lines:
        words = line.split()
        if (line.startswith((b"bindsym ", b"unbindsym "))
                and next((combo_key(word) for word in words[1:] if not word.startswith(b"--")), None) == combo):
            yield words


def migrated_overrides(content, commands):
    """keybindings.conf adapted to the new defaults, keeping every choice made in Settings.

    `commands` are the bindings in effect before keybindings.conf loads.
    """
    lines = content.split(b"\n")
    tag = next((i for i, line in enumerate(lines) if line.startswith(OVERRIDES_TAG)), None)
    if tag is None:
        return content
    try:
        items = json.loads(lines[tag][len(OVERRIDES_TAG):])
    except ValueError:
        return content
    if not isinstance(items, list) or not all(isinstance(item, dict) for item in items):
        return content

    start, toggle = commands.get(START_COMBO), commands.get(TOGGLE_COMBO)
    # An earlier migration may have added --no-warn to a binding that Settings wrote.
    plain = [line.replace(b"bindsym --no-warn ", b"bindsym ", 1) for line in lines]
    moved = bool(start) and start[-1].endswith(b" startmenu")
    old = {"mode": "default", "from": "Mod4+space", "command": FOCUS_TOGGLE.decode(), "flags": []}
    item = next((item for item in items if old.items() <= item.items()), None)
    # Saved while Super+Ctrl+Space was free: afterwards Settings unbinds its default before using it.
    first_use = next(override_lines(lines, TOGGLE_COMBO), None)
    if (moved and toggle and toggle[-1] == FOCUS_TOGGLE and first_use and first_use[0] == b"bindsym"
            and first_use[-1] != b"nop" and b" ".join(first_use[-2:]) != FOCUS_TOGGLE
            and not any(override_lines(lines, START_COMBO))):
        # The user's shortcut took the toggle's new default, so the toggle stays on Super+Space.
        items.insert(0, {**old, "from": "Mod4+Control+space", "to": "Mod4+space"})
        lines[tag + 1:tag + 1] = [TOGGLE_GUARD, UNBIND_TOGGLE, b"unbindsym Mod4+space",
                                  b"bindsym Mod4+space " + FOCUS_TOGGLE]
        lines[tag] = OVERRIDES_TAG + json.dumps(items, ensure_ascii=False, separators=(",", ":")).encode()
    elif moved and item is not None and b"unbindsym Mod4+space" in lines:
        index = lines.index(b"unbindsym Mod4+space")
        position = items.index(item)
        new = "Mod4+Control+space"
        # Settings may have bound something else to the new combination before moving the toggle.
        taken = next((i for i, line in enumerate(lines) if binds(line, TOGGLE_COMBO)), None)
        first = next((i for i, other in enumerate(items[:position]) if other.get("to") == new), None)
        if b"bindsym " + str(item.get("to")).encode() + b" " + FOCUS_TOGGLE not in plain:
            # Another shortcut took Super+Space before this entry applied, so it never got a
            # bindsym: drop it, and the toggle stays on its new default.
            del items[position]
        elif not toggle or toggle[-1] != FOCUS_TOGGLE:
            # The new default holds something of the user's: the toggle's choice stays on its own.
            del lines[index]
            item.update({"from": KEPT_ORIGIN, "added": True})
        elif first is None and item.get("to") == new:
            # The user's choice is the default now: nothing is left to override.
            del items[position]
            if taken is not None and plain[taken] == TOGGLE_FOCUS:
                del lines[taken]
            lines.remove(b"unbindsym Mod4+space")
        else:
            item["from"] = new
            # Freed ahead of every bindsym of the combination, so that none of them is lost.
            at = index if taken is None else min(index, taken)
            # Settings applies the entries in order, and each one erases whatever is at its destination.
            # The toggle now starts on the new combination: it has to leave it before `first` lands there.
            if first is None or not any(item.get("to") in (other.get("from"), other.get("to"))
                                        for other in items[first:position]):
                del lines[index]
                lines.insert(at, UNBIND_TOGGLE)
                if first is not None:
                    items.insert(first, items.pop(position))
            else:
                # Going first would not do (a swap, or the toggle replaced that binding): it waits on
                # a free combination until its turn.
                used = {combo_key(word) for line in lines for word in line.split()} | set(commands)
                parked = next(combo for combo in (f"Mod4+Control+Mod3+F{number}" for number in range(35, 12, -1))
                              if combo_key(combo.encode()) not in used)
                items.insert(first, {**old, "from": new, "to": parked})
                lines[index] = b"unbindsym " + parked.encode()
                lines[at:at] = [UNBIND_TOGGLE, b"bindsym " + parked.encode() + b" " + FOCUS_TOGGLE]
        lines[tag] = OVERRIDES_TAG + json.dumps(items, ensure_ascii=False, separators=(",", ":")).encode()
        lines = [kept for line in lines
                 for kept in ((TOGGLE_GUARD, line) if line == UNBIND_TOGGLE else (line,))]

    # A combination chosen in Settings while it was free is a default now: the choice still
    # wins, without Sway warning that it overwrites a binding. A binding with other options
    # does not overwrite the default, which would stay active too: it is removed first.
    held = {key: {binding_options(command.split()) for command in commands.get(key, ()) if command}
            for key in (START_COMBO, TOGGLE_COMBO, CLOSE_COMBO)}
    result = []
    for line in lines:
        words = line.split()
        index = next((i for i in range(1, len(words)) if not words[i].startswith(b"--")), None)
        key = None if index is None or line != line.lstrip() else combo_key(words[index])
        if key in held:
            options = binding_options(words[1:])
            if words[0] == b"unbindsym":
                held[key].discard(options)
            # A guard (`--no-warn … nop`) is not a choice: the unbindsym after it does the work.
            elif words[0] == b"bindsym" and not (b"--no-warn" in words[1:index] and words[index + 1:] == [b"nop"]):
                for other in sorted(held[key] - {options}):
                    target = b" ".join((*other, words[index]))
                    result += [b"bindsym --no-warn " + target + b" nop", b"unbindsym " + target]
                if options in held[key] and b"--no-warn" not in words[1:index]:
                    line = line.replace(b"bindsym ", b"bindsym --no-warn ", 1)
                held[key] = set()
        result.append(line)
    return b"\n".join(result)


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


def update_client_colors(path, colors=None, *, preview=False, wallpaper=None):
    """Refresh appearance rules in an existing managed block.

    Return the color rules still in effect after the user's own lines, or None without a block.
    A theme wallpaper line that changes what is shown is returned with them.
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
    rules = WINDOW_RULES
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
        if rule in rules:
            seen.add(rule)
        block.append(line)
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
    with config_lock():
        for config in default_sway_configs() if path is None else (path,):
            update_client_colors(config)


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


def write_overrides(path, original, updated):
    """Replace keybindings.conf; returns the call that puts the previous text back."""
    target = path.resolve()
    mode = target.stat().st_mode & 0o777
    written = file_version(write_file(target, updated, mode))
    return lambda: restore_written(path, target, original, mode, written)


def migrate_keybindings(keybindings):
    """Adapt keybindings.conf to the new defaults after an update, which does not run the installer."""
    include = b"include " + os.fsencode(shlex.quote(str(keybindings)))
    # The one Sway reads: ~/.sway/config goes first.
    config = next((path for path in reversed(default_sway_configs()) if path.is_file()), None)
    if config is None or not keybindings.is_file():
        return
    lines = config.read_bytes().splitlines()
    if include not in lines:
        return
    commands = scan_bindings(b"\n".join(line for line in lines if line != include), config.resolve())[1]
    previous = keybindings.read_bytes()
    migrated = migrated_overrides(previous, commands)
    if migrated == previous:
        return
    write_overrides(keybindings, previous, migrated)
    # Sway already loaded the previous text, and without the installer nothing else reloads it.
    if not in_session() or blocks(reload_config()):
        print(t("cli.keybindings_reload_needed", path=keybindings), file=sys.stderr)


def update(path, *, uninstall, dry_run, check=False, keep_original_bar=False, keybindings=None, validate=False):
    original = None
    upgrade = None
    overrides = None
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
        if keybindings not in missing:
            previous = keybindings.read_bytes()
            commands = scan_bindings(b"\n".join((converted, *bindings)), target)[1]
            migrated = migrated_overrides(previous, commands)
            if migrated != previous:
                check_writable_directory(keybindings.resolve().parent)
                overrides = (keybindings, previous, migrated)
    if updated == original:
        if dry_run or check:
            if validate and not uninstall:
                require_valid_reload(path, notify=True)
        elif not uninstall:
            for user_file in missing:
                ensure_user_file(user_file)
            if overrides is not None:
                # The base file can bring new defaults while the Sway config stays the same.
                with deferred_stop() if validate else nullcontext(()) as stopped:
                    restore = write_overrides(*overrides)
                    if validate:
                        require_valid_reload(path, restore, stopped=stopped)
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
            undo = write_overrides(*overrides) if overrides is not None else lambda: True
            if validate and not uninstall:
                written = file_version(metadata)
                # `path`, not the resolved link: Sway resolves relative includes from where it reads.
                require_valid_reload(path, lambda: all([restore_written(path, target, original, mode, written),
                                                        undo()]),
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
    operation.add_argument("--migrate-keybindings", action="store_true")
    preview = parser.add_mutually_exclusive_group()
    preview.add_argument("--dry-run", action="store_true")
    preview.add_argument("--check", action="store_true")
    parser.add_argument("--keep-original-bar", action="store_true")
    parser.add_argument("--keybindings", type=Path)
    parser.add_argument("--login-profile", action="store_true")
    parser.add_argument("--validate", action="store_true")
    args = parser.parse_args()
    if args.path is None and not (args.colors_only or args.window_rules or args.migrate_keybindings):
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
                elif args.migrate_keybindings:
                    if not preview:
                        migrate_keybindings(args.keybindings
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
