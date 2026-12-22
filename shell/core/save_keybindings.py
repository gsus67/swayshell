#!/usr/bin/env python3
"""Save the shortcut overrides, validate them and reload Sway, for the shortcut editor.

Arguments: the overrides file, the MD5 of the text the editor read and the new text.
The work runs in a detached child: closing the panel kills only this process, so the
file is never left written and unchecked. Anything to report goes to stdout as an
i18n key, and the exit status is 1 when the new shortcuts were not applied.
"""

from hashlib import md5
import os
from pathlib import Path
import signal
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "lib"))
from swayshell.sway_config import config_lock, write_file  # noqa: E402
from swayshell.sway_reload import START_FAILED, blocks, check_reload, reload_session  # noqa: E402

CHANGED = "sway.keys_changed"
WRITE_FAILED = "about.keys.write_failed"


class FileChanged(Exception):
    """The file no longer holds what was last seen in it."""


def digest(content):
    """What Qt.md5 gives for this text in the editor: it detects changes and protects nothing."""
    return md5(content.decode("utf-8-sig", "replace").encode(), usedforsecurity=False).hexdigest()


def holds(path, content):
    try:
        return path.read_bytes() == content
    except OSError:
        return False


def replace(path, expected, content, mode):
    """Write `content` only while the file still holds `expected`; False when it was not written."""
    def unchanged():
        if not holds(path, expected):
            raise FileChanged

    try:
        write_file(path, content, mode, before_replace=unchanged)
    except (OSError, FileChanged):
        return False
    return True


def restore(path, expected, content, mode):
    """`replace` that a SIGTERM does not cut short."""
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    return replace(path, expected, content, mode)


def save(keys, before, content):
    with config_lock():
        try:
            target = keys.resolve(strict=True)
            original = target.read_bytes()
            mode = target.stat().st_mode & 0o777
        except FileNotFoundError:
            return CHANGED
        except (OSError, RuntimeError):
            return WRITE_FAILED
        if digest(original) != before:
            return CHANGED
        try:
            if not replace(target, original, content, mode):
                return WRITE_FAILED if holds(target, original) else CHANGED
            result = check_reload()
            if blocks(result):
                return result if restore(target, content, original, mode) else f"{result}_unrestored"
        except BaseException:
            # Stopped before the answer, as at logout: nothing unchecked stays behind.
            restore(target, content, original, mode)
            raise
        if not holds(target, content):
            return CHANGED  # edited while it was being checked: not ours to reload
        if reload_session():
            return result
        result = "sway.reload_failed"
        return result if restore(target, content, original, mode) else f"{result}_unrestored"


def stop(_signal, _frame):
    signal.signal(signal.SIGTERM, signal.SIG_IGN)  # a second one must not cut the restore short
    sys.exit(1)


def detached(work):
    """Run `work` in a child that survives this process; return its answer and exit status."""
    receive, send = os.pipe()
    child = os.fork()
    if child == 0:
        status = 1
        try:
            os.close(receive)
            os.setsid()
            # None of the caller's pipes stays open here: they close with the panel.
            null = os.open(os.devnull, os.O_RDWR)
            for stream in range(3):
                os.dup2(null, stream)
            signal.signal(signal.SIGTERM, stop)
            result = work()
            status = 0 if result in ("", START_FAILED) else 1
            os.write(send, result.encode())
        finally:
            os._exit(status)
    os.close(send)
    with os.fdopen(receive, encoding="utf-8") as answer:
        output = answer.read()
    return output, os.waitstatus_to_exitcode(os.waitpid(child, 0)[1])


def main(arguments):
    keys, before, text = arguments
    result, status = detached(lambda: save(Path(keys), before, text.encode()))
    if result:
        print(result)
    return status


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
