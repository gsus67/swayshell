"""Actualizar el bloque de swayshell en la configuración de Sway."""

import argparse
import os
from pathlib import Path
import stat
import sys
from tempfile import NamedTemporaryFile

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))
from swayshell.config import configured_language
from swayshell.i18n import LANGUAGES, argparse_messages, t, using_language


BEGIN = b"# BEGIN swayshell (scripts/install.sh)"
END = b"# END swayshell (scripts/install.sh)"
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


def update(path, *, uninstall, dry_run):
    original = None
    mode = 0o600
    if os.path.lexists(path):
        target = path.resolve(strict=True)
        metadata = target.stat()
        if not stat.S_ISREG(metadata.st_mode):
            raise ValueError(t("autostart.regular_file"))
        mode = metadata.st_mode & 0o777
        original = target.read_bytes()
    elif uninstall:
        return
    else:
        target = path

    parts = split_block(original) if original is not None else None
    if parts is None and uninstall:
        return
    before, after = parts if parts is not None else (
        b"", default_config() if original is None else original,
    )
    updated = before + (b"" if uninstall else BLOCK) + after
    if updated == original:
        return

    remove_file = uninstall and not path.is_symlink() and generated_config(updated)
    if original is not None and not remove_file and not os.access(target, os.W_OK):
        raise PermissionError(t("autostart.file_writable", target=target))
    check_writable_directory(target.parent)
    backup = path.with_name(path.name + ".swayshell.bak")
    needs_backup = original is not None and not remove_file and not os.path.lexists(backup)
    if needs_backup and target.parent != path.parent:
        check_writable_directory(path.parent)  # The backup lives beside the link.
    if dry_run:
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


def parse_args():
    parser = argparse.ArgumentParser(description=t("autostart.description"))
    parser.add_argument("path", type=Path)
    parser.add_argument("--uninstall", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    return parser.parse_args()


def main():
    with using_language(configured_language()):
        with argparse_messages():
            args = parse_args()
        try:
            update(args.path, uninstall=args.uninstall, dry_run=args.dry_run)
        except (OSError, RuntimeError, ValueError) as error:
            print(f"{str(args.path)!r}: {str(error)!r}", file=sys.stderr)
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
