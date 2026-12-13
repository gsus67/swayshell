"""Actualizar el bloque de swayshell en la configuración de Sway."""

import argparse
from contextlib import nullcontext
import os
from pathlib import Path
import re
import shlex
import stat
import sys

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib"))
from swayshell.config import (
    ConfigError, DEFAULT_THEME, RGB_PATTERN, configured_language, load_json,
    load_theme, palette_overrides, valid_theme_name, validate_config, xdg_dir,
)
from swayshell.i18n import LANGUAGES, argparse_messages, t, using_language
from swayshell.sway_config import (
    BEGIN, DEFAULT_WALLPAPER, END, append_block, block_bounds, config_lock, expand_config, logical_lines,
    preserved_wallpaper_lines, split_block, write_file,
)
from swayshell.wallpapers import default_desktop_line, listener_lines


DISABLED = b"#swayshell-disabled# "
MANAGED_INCLUDE = b"# swayshell replacement include"
MANAGED_BASE = b"# swayshell generated base"
BASE_INCLUDE = b"include " + os.fsencode(shlex.quote(str(ROOT / "config/sway-base.conf")))
SYSTEM_CONFIG = b"/etc/sway/config"
PROFILE_BEGIN = b"# BEGIN swayshell (Sway on tty1)"
PROFILE_END = b"# END swayshell (Sway on tty1)"
CREATED_PROFILE = b"# swayshell created this profile"
TTY_LOGIN = (
    b'if [ -z "${WAYLAND_DISPLAY:-}" ] && [ -z "${DISPLAY:-}" ] &&',
    b'   [ "$(tty 2>/dev/null)" = /dev/tty1 ]; then',
    b'    export XDG_CURRENT_DESKTOP=sway',
    b'    exec sway',
    b'fi',
)
BAR_PROGRAMS = ("waybar", "swaybar", "eww", "ags")
AUTOSTART = (
    b"exec --no-startup-id systemctl --user import-environment WAYLAND_DISPLAY SWAYSOCK"
    # An installed unit may not be loaded yet on the first login.
    b" && (systemctl --user reset-failed swayshell.service || true)"
    b" && systemctl --user restart swayshell.service"
)
PORTAL_ENVIRONMENT = (
    b"exec dbus-update-activation-environment --systemd "
    b"WAYLAND_DISPLAY SWAYSOCK XDG_CURRENT_DESKTOP=sway DISPLAY"
)
FLOAT_MAINTENANCE = b'for_window [app_id="^swayshell-maintenance$"] floating enable'
FLOAT_ABOUT = b'for_window [app_id="^swayshell-about$"] floating enable'
OPEN_FILES = b"bindsym Mod4+e exec --no-startup-id ~/.local/bin/swayshellctl files"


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
    defaults = validate_config(load_json(ROOT / "config/config.default.json"))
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
        lang = raw.get("lang", lang)
        raw_theme = raw.get("theme")
        if isinstance(raw_theme, dict) and valid_theme_name(raw_theme.get("name")):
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
    light = config["bar"]["panelMode"] == "light"
    palette = {**bundled, **loaded}
    if light:
        palette.update(bundled.get("light", {}))
        palette.update(loaded.get("light", {}))
    # The bundled dark base has Qt alpha first, whereas Sway decorations are opaque.
    palette["base"] = "#" + palette["base"][-6:]
    if isinstance(theme, dict):
        palette.update(palette_overrides(theme["source"], config_dir))
    accent = config["bar"]["accent"]
    accents = loaded.get("namedAccents") or bundled["namedAccents"]
    if accent != "auto":
        palette["accent"] = accents[accent][light] if accent in accents else accent
    return palette


def with_block(content, keybindings, colors, wallpaper_lines, *, add_files_binding):
    include = shlex.quote(str(keybindings))
    block = [PORTAL_ENVIRONMENT, AUTOSTART, FLOAT_ABOUT, FLOAT_MAINTENANCE]
    if add_files_binding:
        block.append(OPEN_FILES)
    block.extend((b"include " + os.fsencode(include), *colors, *wallpaper_lines))
    return append_block(content, BEGIN, block, END)


def default_config():
    return f'# {t("autostart.base_config")}\n'.encode("utf-8")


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


def has_files_binding(content, source, keybindings):
    include = f"\ninclude {shlex.quote(str(keybindings))}"
    try:
        content = expand_config(content.decode() + include, source, None)["config"].encode()
    except (OSError, ValueError, RuntimeError):
        # A dynamic or unreadable include must not stop the installer from checking the main file.
        pass
    variables = {}
    for _, _, line in logical_lines(content.splitlines(keepends=True)):
        words = list(config_words(line))
        if not words:
            continue
        directive = words[0].lower()
        if directive == b"set" and len(words) >= 3 and words[1].startswith(b"$"):
            variables[words[1]] = re.sub(rb"\$[\w-]+", lambda match: variables.get(match[0], match[0]),
                                        b" ".join(words[2:]).strip(b"\"'"))
        if directive == b"bindsym":
            combo = next((word for word in words[1:] if not word.startswith(b"--")), b"").strip(b"\"'")
            combo = re.sub(rb"\$[\w-]+", lambda match: variables.get(match[0], match[0]), combo)
            if combo.lower() == b"mod4+e":
                return True
    return False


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


def default_wallpaper(content, source):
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
    return [DEFAULT_WALLPAPER, default_desktop_line()]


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
            raise ValueError(t("autostart.regular_file"))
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
    updated = content if uninstall else append_block(content, PROFILE_BEGIN, (*header, *TTY_LOGIN), PROFILE_END)
    if updated == original:
        return
    remove_file = uninstall and created and not updated and not path.is_symlink()
    if exists and not remove_file and not os.access(target, os.W_OK):
        raise PermissionError(t("autostart.file_writable", target=target))
    check_writable_directory(target.parent)
    if not preview:
        if remove_file:
            target.unlink()
        else:
            write_file(target, updated, mode)


def check_writable_directory(path):
    while not os.path.lexists(path):
        path = path.parent
    if not path.is_dir() or not os.access(path, os.W_OK | os.X_OK):
        raise PermissionError(t("autostart.directory_writable", path=path))


def ensure_keybindings(path):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        os.close(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
    except FileExistsError:
        if not stat.S_ISREG(path.lstat().st_mode):
            raise ValueError(t("autostart.regular_file")) from None


def update_client_colors(path, colors, *, preview=False):
    """Refresh only the client commands in a block the installer already owns."""
    if not path.exists():
        return
    target = path.resolve(strict=True)
    if target.is_relative_to("/etc") or path.parent.resolve().is_relative_to("/etc"):
        return
    metadata = target.stat()
    if not stat.S_ISREG(metadata.st_mode):
        raise ValueError(t("autostart.regular_file"))
    original = target.read_bytes()
    if split_block(original) is None:
        return
    lines = original.splitlines(keepends=True)
    markers = [line.rstrip(b"\r\n") for line in lines]
    start, end = markers.index(BEGIN) + 1, markers.index(END)
    commands = tuple(line.split(b" ", 1)[0] + b" " for line in colors)
    lines[start:end] = [line for line in lines[start:end] if not line.startswith(commands)] + [
        line + b"\n" for line in colors
    ]
    updated = b"".join(lines)
    if updated != original:
        if not os.access(target, os.W_OK):
            raise PermissionError(t("autostart.file_writable", target=target))
        if not preview:
            write_file(target, updated, metadata.st_mode & 0o777)


def update(path, *, uninstall, dry_run, check=False, keep_original_bar=False, keybindings=None):
    original = None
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
            raise ValueError(t("autostart.regular_file"))
        preserved = preserved_wallpaper_lines(original) if parts is not None else []
        wallpaper = default_wallpaper(converted, target) + preserved
        wallpaper += listener_lines(b"\n".join([converted, *preserved]))
        updated = with_block(converted, keybindings, client_colors(sway_palette(keybindings.parent)),
                             wallpaper,
                             add_files_binding=not has_files_binding(converted, target, keybindings))
        if not check:
            if bar_count and dry_run:
                print(t("autostart.dry_disable_bars", count=bar_count, path=path))
            for line, program in direct_execs:
                print(t("autostart.bar_exec", path=path, line=line, program=program), file=sys.stderr)
    if not uninstall:
        missing_keys = not os.path.lexists(keybindings)
        if not missing_keys and not stat.S_ISREG(keybindings.lstat().st_mode):
            raise ValueError(t("autostart.regular_file"))
        if missing_keys:
            check_writable_directory(keybindings.parent)
    if updated == original:
        if not uninstall and missing_keys and not (dry_run or check):
            ensure_keybindings(keybindings)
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
        return

    if not uninstall and missing_keys:
        ensure_keybindings(keybindings)
    if remove_file:
        target.unlink()
    else:
        if not target.parent.is_dir():
            target.parent.mkdir(mode=0o700, parents=True)
        if needs_backup:
            # Keep a single private backup of the original user config.
            write_file(backup, original, 0o600, backup=True)
        write_file(target, updated, mode)
        if not uninstall and bar_count:
            print(t("autostart.disabled_bars", count=bar_count, path=path))


def parse_args():
    parser = argparse.ArgumentParser(description=t("autostart.description"))
    parser.add_argument("path", nargs="?", type=Path)
    operation = parser.add_mutually_exclusive_group()
    operation.add_argument("--uninstall", action="store_true")
    operation.add_argument("--colors-only", action="store_true")
    preview = parser.add_mutually_exclusive_group()
    preview.add_argument("--dry-run", action="store_true")
    preview.add_argument("--check", action="store_true")
    parser.add_argument("--keep-original-bar", action="store_true")
    parser.add_argument("--keybindings", type=Path)
    parser.add_argument("--login-profile", action="store_true")
    args = parser.parse_args()
    if args.path is None and not args.colors_only:
        parser.error(t("autostart.path_required"))
    return args


def main():
    with using_language(configured_language()):
        with argparse_messages():
            args = parse_args()
        preview = args.dry_run or args.check
        try:
            with nullcontext() if preview else config_lock():
                if args.colors_only:
                    config_dir = xdg_dir("XDG_CONFIG_HOME", ".config")
                    colors = client_colors(sway_palette(config_dir))
                    paths = (args.path,) if args.path else (config_dir.with_name("sway") / "config",
                                                            Path.home() / ".sway/config")
                    for path in paths:
                        update_client_colors(path, colors, preview=preview)
                elif args.login_profile:
                    update_login_profile(args.path, uninstall=args.uninstall, preview=preview)
                else:
                    update(args.path, uninstall=args.uninstall, dry_run=args.dry_run,
                           check=args.check, keep_original_bar=args.keep_original_bar, keybindings=args.keybindings)
        except (OSError, RuntimeError, ValueError) as error:
            print(f"{str(args.path)!r}: {str(error)!r}", file=sys.stderr)
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
