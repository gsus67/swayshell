"""Actualizar el bloque de swayshell en la configuración de Sway."""

import argparse
import os
from pathlib import Path
import shlex
import stat
import sys
from tempfile import NamedTemporaryFile

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))
from swayshell.config import configured_language
from swayshell.i18n import LANGUAGES, argparse_messages, t, using_language


BEGIN = b"# BEGIN swayshell (scripts/install.sh)"
END = b"# END swayshell (scripts/install.sh)"
DISABLED = b"#swayshell-disabled# "
BAR_PROGRAMS = ("waybar", "swaybar", "eww", "ags")
BLOCK = b"\n".join((
    BEGIN,
    b"exec --no-startup-id systemctl --user import-environment WAYLAND_DISPLAY SWAYSOCK"
    # An installed unit may not be loaded yet on the first login.
    b" && (systemctl --user reset-failed swayshell.service || true)"
    b" && systemctl --user restart swayshell.service",
    END,
    b"",
))


def default_config():
    return f'# {t("autostart.base_config")}\ninclude /etc/sway/config\n'.encode("utf-8")


def generated_config(content):
    # The configured language can change after installation.
    for lang in LANGUAGES:
        with using_language(lang):
            if content == default_config():
                return True
    return False


def split_block(content):
    lines = content.splitlines(keepends=True)
    start = [index for index, line in enumerate(lines) if line.rstrip(b"\r\n") == BEGIN]
    end = [index for index, line in enumerate(lines) if line.rstrip(b"\r\n") == END]
    if not start and not end:
        return None
    if len(start) != 1 or len(end) != 1 or start[0] >= end[0]:
        raise ValueError(t("autostart.block"))
    return b"".join(lines[:start[0]]), b"".join(lines[end[0] + 1:])


def logical_lines(lines):
    start = 0
    parts = []
    for index, line in enumerate(lines):
        text = line.rstrip(b"\r\n")
        # Sway ignores a trailing backslash on comments in column zero.
        if not text.startswith(b"#") and text != line and text.endswith(b"\\"):
            parts.append(text[:-1])
            continue
        parts.append(text)
        yield start, index + 1, b"".join(parts)
        parts.clear()
        start = index + 1
    if parts:
        yield start, len(lines), b"".join(parts)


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


def write_file(path, content, mode, *, backup=False):
    with NamedTemporaryFile(dir=path.parent, prefix=".swayshell-", delete=False) as output:
        temporary = Path(output.name)
        try:
            output.write(content)
            output.flush()
            os.fchmod(output.fileno(), mode)
            os.fsync(output.fileno())
            if backup:
                try:
                    os.link(temporary, path)
                except FileExistsError:
                    pass
            else:
                temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)


def check_writable_directory(path):
    while not os.path.lexists(path):
        path = path.parent
    if not path.is_dir() or not os.access(path, os.W_OK | os.X_OK):
        raise PermissionError(t("autostart.directory_writable", path=path))


def update(path, *, uninstall, dry_run, check=False, keep_original_bar=False):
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
        before, after = converted_parts or (b"", converted)
        updated = before + BLOCK + after
        if not check:
            if bar_count and dry_run:
                print(t("autostart.dry_disable_bars", count=bar_count, path=path))
            if system_include:
                print(t("install.fedora_bar"), file=sys.stderr)
            for line, program in direct_execs:
                print(t("autostart.bar_exec", path=path, line=line, program=program), file=sys.stderr)
    if updated == original:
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
    parser.add_argument("path", type=Path)
    parser.add_argument("--uninstall", action="store_true")
    preview = parser.add_mutually_exclusive_group()
    preview.add_argument("--dry-run", action="store_true")
    preview.add_argument("--check", action="store_true")
    parser.add_argument("--keep-original-bar", action="store_true")
    return parser.parse_args()


def main():
    with using_language(configured_language()):
        with argparse_messages():
            args = parse_args()
        try:
            update(args.path, uninstall=args.uninstall, dry_run=args.dry_run,
                   check=args.check, keep_original_bar=args.keep_original_bar)
        except (OSError, RuntimeError, ValueError) as error:
            print(f"{str(args.path)!r}: {str(error)!r}", file=sys.stderr)
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
