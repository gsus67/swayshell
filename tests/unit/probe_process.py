"""Run a probe in its own process group and end the group before its temporary directory is removed."""

import contextlib
import fcntl
import os
import signal
import subprocess
import tempfile
import time
from pathlib import Path


def group_running(pgid):
    """Whether a process of the group can still run; a zombie cannot write and may never be reaped."""
    for stat in Path("/proc").glob("[0-9]*/task/[0-9]*/stat"):
        try:
            # After the command name: state, parent, process group.
            fields = stat.read_bytes().rpartition(b")")[2].split()
        except OSError:
            continue
        if int(fields[2]) == pgid and fields[0] not in (b"Z", b"X"):
            return True
    return False


def end_group(pgid, timeout=5):
    """Kill the process group and wait until nothing in it is running.

    The group leader must be unreaped, or a member still running: either keeps the id from being reused.
    """
    # With a reaped leader the last member can exit just before the signal.
    with contextlib.suppress(ProcessLookupError):
        os.killpg(pgid, signal.SIGKILL)
    deadline = time.monotonic() + timeout
    while group_running(pgid):
        if time.monotonic() > deadline:
            raise AssertionError(f"Process group {pgid} survived SIGKILL")
        time.sleep(0.01)


def reap(pid, timeout):
    """Status of the child, as os.waitpid gives it; TimeoutError if it is still running after the time limit."""
    deadline = time.monotonic() + timeout
    while True:
        finished, status = os.waitpid(pid, os.WNOHANG)
        if finished:
            return status
        if time.monotonic() > deadline:
            raise TimeoutError(f"Process {pid} did not exit within {timeout} s")
        time.sleep(0.01)


def lock_within(file, timeout):
    """Take the exclusive flock of the open file; TimeoutError if another holder keeps it past the time limit."""
    deadline = time.monotonic() + timeout
    while True:
        try:
            fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return
        except BlockingIOError:
            if time.monotonic() > deadline:
                raise TimeoutError(f"The lock was not released within {timeout} s") from None
            time.sleep(0.01)


def read_until_closed(connection, timeout):
    """Everything the peer sends until it closes; TimeoutError if it has not closed within the time limit.

    A per-read timeout is not enough: a peer that keeps writing, like a heartbeat, never reaches it.
    """
    deadline = time.monotonic() + timeout
    received = b""
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError(f"The peer did not close the socket within {timeout} s: {received[-500:]!r}")
        connection.settimeout(remaining)
        try:
            chunk = connection.recv(4096)
        except TimeoutError:
            continue
        if not chunk:
            return received
        received += chunk


@contextlib.contextmanager
def popen_in_group(args, **options):
    """Popen in its own session; nothing left in its process group outlives the block.

    Use it inside the temporary directory's block: cleanups registered on the test run after its removal.
    """
    with subprocess.Popen(args, start_new_session=True, **options) as process:  # noqa: S603 - argv fijo de la prueba, sin shell
        try:
            yield process
        finally:
            # An unreaped leader, or a member still running, keeps the group id from being reused.
            if process.returncode is None or group_running(process.pid):
                end_group(process.pid)


def run_in_group(args, timeout, **options):
    """Capture a command's text in its own session; nothing left in its process group outlives the call."""
    # Files, not pipes: communicate() would reap the leader before the group is ended.
    # A killed process may stop halfway through a character: decoding must not hide the timeout.
    text = {"encoding": "utf-8", "errors": "backslashreplace"}
    with tempfile.TemporaryFile("w+", **text) as stdout, tempfile.TemporaryFile("w+", **text) as stderr:
        with popen_in_group(args, stdout=stdout, stderr=stderr, **options) as process:
            deadline = time.monotonic() + timeout
            # WNOWAIT leaves the leader unreaped until the group has been ended.
            while not (exited := os.waitid(os.P_PID, process.pid, os.WEXITED | os.WNOWAIT | os.WNOHANG)):
                if time.monotonic() > deadline:
                    break
                time.sleep(0.01)
        stdout.seek(0)
        stderr.seek(0)
        output, errors = stdout.read(), stderr.read()
    if not exited:
        raise subprocess.TimeoutExpired(args, timeout, output, errors)
    return subprocess.CompletedProcess(args, process.returncode, output, errors)
