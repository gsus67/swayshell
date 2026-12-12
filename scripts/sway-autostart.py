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
    omarchy_colors, omarchy_palette_paths, palette_overrides, validate_config, xdg_dir,
)
from swayshell.i18n import LANGUAGES, argparse_messages, t, using_language
from swayshell.sway_config import (
    BEGIN, END, SEPARATOR, config_lock, expand_config, logical_lines, preserved_wallpaper_lines,
    split_block, write_file,
)
from swayshell.wallpapers import listener_lines


DISABLED = b"#swayshell-disabled# "
BAR_PROGRAMS = ("waybar", "swaybar", "eww", "ags")
AUTOSTART = (
    b"exec --no-startup-id systemctl --user import-environment WAYLAND_DISPLAY SWAYSOCK"
    # An installed unit may not be loaded yet on the first login.
    b" && (systemctl --user reset-failed swayshell.service || true)"
    b" && systemctl --user restart swayshell.service"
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
    try:
        config = validate_config(load_json(settings), defaults) if settings.is_file() else defaults
    except (FileNotFoundError, ConfigError):
        config = defaults
    theme = config["theme"]
    bundled = load_json(ROOT / "themes" / f"{DEFAULT_THEME}.json")
    light = config["bar"]["panelMode"] == "light"
    palette = {**bundled, **(bundled["light"] if light else {})}
    # The bundled dark base has Qt alpha first, whereas Sway decorations are opaque.
    palette["base"] = "#" + palette["base"][-6:]
    if isinstance(theme, dict):
        palette.update(palette_overrides(theme["source"], config_dir))
    elif not light:
        try:
            legacy = load_json(ROOT / "themes" / f"{theme}.json")
        except (FileNotFoundError, ConfigError):
            legacy = {}
        palette.update({key: value for key, value in legacy.items()
                        if isinstance(value, str) and RGB_PATTERN.fullmatch(value)})
        if config["bar"]["look"] == "omarchy":
            state_palette, config_palette = omarchy_palette_paths()
            colors = omarchy_colors(state_palette) or omarchy_colors(config_palette)
            palette.update(text=colors.get("foreground", palette["text"]),
                           accent=colors.get("accent", palette["accent"]))
    accent = config["bar"]["accent"]
    if accent != "auto":
        palette["accent"] = bundled["namedAccents"][accent][light] if accent in bundled["namedAccents"] else accent
    return palette


def with_block(content, keybindings, colors, wallpaper_lines=(), *, add_files_binding=True):
    include = shlex.quote(str(keybindings))
    block = [BEGIN]
    if content and not content.endswith(b"\n"):
        content += b"\n"
        block.append(SEPARATOR)
    block.extend((AUTOSTART, FLOAT_ABOUT, FLOAT_MAINTENANCE))
    if add_files_binding:
        block.append(OPEN_FILES)
    block.extend((b"include " + os.fsencode(include), *colors, *wallpaper_lines, END, b""))
    return content + b"\n".join(block)


def default_config():
    return f'# {t("autostart.base_config")}\ninclude /etc/sway/config\n'.encode("utf-8")


def generated_config(content):
    # The configured language can change after installation.
    for lang in LANGUAGES:
        with using_language(lang):
            if content == default_config():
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


def inspect_config(content, *, keep_original_bar):
    lines = content.splitlines(keepends=True)
    # Scan the original physical lines. Only mark a range once its closing brace is known.
    ranges = []
    direct_execs = []
    system_include = False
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
        if directive == b"include" and any(
            word.strip(b"\"'") == b"/etc/sway/config" for word in words[1:]
        ):
            system_include = True
        if keep_original_bar:
            continue
        if depth == 0:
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
            ranges.append((bar_start, end))
            bar_start = None
            pending_bar = None

    if bar_start is not None:
        raise ValueError(t("autostart.incomplete_bar", line=bar_start + 1))
    for start, end in ranges:
        lines[start:end] = [DISABLED + line for line in lines[start:end]]
    return b"".join(lines), len(ranges), direct_execs, system_include


def restore_bars(content):
    return b"".join(line.removeprefix(DISABLED) for line in content.splitlines(keepends=True))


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
    if uninstall:
        updated = restore_bars(original if parts is None else b"".join(parts))
    else:
        content = default_config() if original is None else original
        if keep_original_bar:
            content = restore_bars(content)
        converted, bar_count, direct_execs, system_include = inspect_config(
            content, keep_original_bar=keep_original_bar,
        )
        converted_parts = split_block(converted)
        if parts is not None and converted_parts is None:
            raise ValueError(t("autostart.block"))
        keybindings = keybindings or xdg_dir("XDG_CONFIG_HOME", ".config") / "keybindings.conf"
        if not keybindings.is_absolute() or any(char in str(keybindings) for char in "\r\n;,"):
            raise ValueError(t("autostart.regular_file"))
        user_content = b"".join(converted_parts) if converted_parts is not None else converted
        updated = with_block(user_content, keybindings, client_colors(sway_palette(keybindings.parent)),
                             preserved_wallpaper_lines(converted) + listener_lines(converted),
                             add_files_binding=not has_files_binding(user_content, target, keybindings))
        if not check:
            if bar_count and dry_run:
                print(t("autostart.dry_disable_bars", count=bar_count, path=path))
            if system_include:
                print(t("install.fedora_bar"), file=sys.stderr)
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

    remove_file = uninstall and parts is not None and not path.is_symlink() and generated_config(updated)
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
                else:
                    update(args.path, uninstall=args.uninstall, dry_run=args.dry_run,
                           check=args.check, keep_original_bar=args.keep_original_bar, keybindings=args.keybindings)
        except (OSError, RuntimeError, ValueError) as error:
            print(f"{str(args.path)!r}: {str(error)!r}", file=sys.stderr)
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
