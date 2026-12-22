#!/usr/bin/env python3
"""Save the shortcut overrides, validate them and reload Sway, for the shortcut editor.

Arguments: the overrides file, the MD5 of the text the editor read and the MD5 of the
new text, which comes on stdin so that it is neither listed nor limited as an argument.
The work runs in a detached child: closing the panel kills only this process, so the
file is never left written and unchecked. Anything to report goes to stdout as an
i18n key, or to a desktop notification when the editor is gone, and the exit status
is 1 when the new shortcuts were not applied.
"""

import codecs
from hashlib import md5
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "lib"))
from swayshell.config import configured_language  # noqa: E402
from swayshell.i18n import t, using_language  # noqa: E402
from swayshell.sway_config import ConfigBusy, config_lock, write_file  # noqa: E402
from swayshell.sway_reload import (  # noqa: E402
    LOCK_TIMEOUT, START_FAILED, STOP_SIGNALS, VALIDATE_TIMEOUT, blocks, candidate_file, check_reload, reload_session,
    reload_sources,
)

CHANGED = "sway.keys_changed"
WRITE_FAILED = "about.keys.write_failed"
BUSY = "sway.busy"
NOTIFY = "/usr/bin/notify-send"

# The editor's decoder (Qt) replaces one byte per error; "replace" would group truncated sequences.
codecs.register_error("swayshell.qt", lambda error: ("\ufffd", error.start + 1))


class FileChanged(Exception):
    """The file no longer holds what was last seen in it."""


def fingerprint(content):
    """MD5 of these bytes: it detects changes and protects nothing."""
    return md5(content, usedforsecurity=False).hexdigest()


def digest(content):
    """What Qt.md5 gives for this file's text in the editor."""
    return fingerprint(content.decode("utf-8-sig", "swayshell.qt").encode())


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


def ignore_stops():
    for signum in STOP_SIGNALS:
        signal.signal(signum, signal.SIG_IGN)


def restore(path, expected, content, mode):
    """`replace` that a request to stop does not cut short."""
    ignore_stops()
    return replace(path, expected, content, mode)


def prevalidate(keys, content):
    """Check the new shortcuts from copies, so that a rejected file is never put in place.

    A copy of the file a reload reads includes a copy of the new shortcuts. Where the
    inclusion is not written there as such, the check after writing has to do.
    """
    # The whole path only: `keybindings.conf.local` or `keybindings.conf.d/*` are other files.
    included = re.compile(rb"""(?<![^\s"'])""" + re.escape(os.fsencode(keys)) + rb"""(?![^\s"'])""")
    sources = reload_sources()
    deadline = time.monotonic() + VALIDATE_TIMEOUT  # one for every copy: the editor waits for the total
    for source in sources:
        try:
            text = source.read_bytes()
        except OSError:
            continue
        if not included.search(text):
            continue
        with candidate_file(keys, content) as new_keys:
            if new_keys is None:
                continue
            with candidate_file(source, included.sub(lambda _: os.fsencode(new_keys), text)) as candidate:
                if candidate is None:
                    continue
                result = check_reload(candidate, replaced=source, deadline=deadline)
        if blocks(result):
            return result
    return ""


def save(keys, before, content):
    try:
        with config_lock(LOCK_TIMEOUT):
            return apply(keys, before, content)
    except ConfigBusy:
        return BUSY


def apply(keys, before, content):
    """The work of `save`, with the configuration lock held."""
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
        rejected = prevalidate(keys, content)
    except OSError:
        return WRITE_FAILED  # not even the copies could be written
    if rejected:
        return rejected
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
    ignore_stops()  # checked: a request to stop waits for the reload, after which this process ends
    if not holds(target, content):
        return CHANGED  # edited while it was being checked: not ours to reload
    if reload_session():
        return result
    result = "sway.reload_failed"
    return result if restore(target, content, original, mode) else f"{result}_unrestored"


def notify(result):
    """Say on the desktop what the closed editor can no longer show."""
    with using_language(configured_language()):
        message = t("about.keys.reload_failed" if result == "sway.reload_failed" else result)
    try:
        subprocess.run(  # noqa: S603 - translated constant text
            [NOTIFY, "--", "swayshell", message],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5, check=False,
        )
    except (OSError, subprocess.SubprocessError):
        pass


def stop(_signal, _frame):
    ignore_stops()  # a second one must not cut the restore short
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
            for signum in STOP_SIGNALS:
                signal.signal(signum, stop)
            result = work()
            status = 0 if result in ("", START_FAILED) else 1
            try:
                os.write(send, result.encode())
            except BrokenPipeError:
                notify(result)  # nobody is left to read the answer
        finally:
            os._exit(status)
    os.close(send)
    with os.fdopen(receive, encoding="utf-8") as answer:
        output = answer.read()
    return output, os.waitstatus_to_exitcode(os.waitpid(child, 0)[1])


def main(arguments):
    keys, before, after = arguments
    content = sys.stdin.buffer.read()
    # A panel closed while it was still sending leaves a cut text: never write that.
    if fingerprint(content) != after:
        print(WRITE_FAILED)
        return 1
    result, status = detached(lambda: save(Path(keys), before, content))
    if result:
        print(result)
    return status


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
