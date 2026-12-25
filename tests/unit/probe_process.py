"""Run a probe in its own process group and end the group before its temporary directory is removed."""

import contextlib
import fcntl
import os
import re
import select
import signal
import subprocess
import tempfile
import threading
import time
from pathlib import Path

# They end the run without running any `finally`, and a group in its own session does not get them.
STOP_SIGNALS = (signal.SIGTERM, signal.SIGHUP, signal.SIGQUIT)

# The leaders of the `popen_in_group` blocks still open, in any thread.
_open = set()
# Held while one is started, so a stop cannot miss a child that exists and is not listed yet.
_starting = threading.RLock()


@contextlib.contextmanager
def ending_groups_on_stop():
    """For `popen_in_group` blocks in other threads, which cannot set handlers: end their groups on a stop.

    Use it in the main thread, around the whole life of those threads.
    """
    previous = {}

    def stop(signum, _frame):
        # Kept while the signal ends the run: no other child can be started in between.
        with _starting:
            try:
                for process in list(_open):
                    # One group that survives must not leave the others running.
                    with contextlib.suppress(AssertionError):
                        if process.returncode is None or group_running(process.pid):
                            end_group(process.pid)
            finally:
                signal.signal(signum, previous[signum])
                signal.raise_signal(signum)

    for signum in STOP_SIGNALS:
        if signal.getsignal(signum) not in (signal.SIG_IGN, None):
            previous[signum] = signal.signal(signum, stop)
    try:
        yield
    finally:
        for signum, handler in previous.items():
            signal.signal(signum, handler)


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


def read_line(stream, timeout):
    """The next line of a pipe, as bytes; TimeoutError if it is not complete within the time limit.

    It reads the descriptor byte by byte, so nothing after the line is left in a buffer. At end of file it
    returns what there was.
    """
    deadline = time.monotonic() + timeout
    line = b""
    while not line.endswith(b"\n"):
        remaining = deadline - time.monotonic()
        if remaining <= 0 or not select.select([stream], [], [], remaining)[0]:
            raise TimeoutError(f"No whole line within {timeout} s: {line[-500:]!r}")
        byte = os.read(stream.fileno(), 1)
        if not byte:
            break
        line += byte
    return line


@contextlib.contextmanager
def popen_in_group(args, **options):
    """Popen in its own session; nothing left in its process group outlives the block or a stopped run.

    Use it inside the temporary directory's block: cleanups registered on the test run after its removal.
    Its input is /dev/null unless the options give another: never the one of the run.
    """
    options.setdefault("stdin", subprocess.DEVNULL)
    process = None
    pending, previous = [], {}

    def end():
        # An unreaped leader, or a member still running, keeps the group id from being reused.
        if process.returncode is None or group_running(process.pid):
            end_group(process.pid)

    def stop(signum, _frame):
        if process is None:  # the child is being started: end it as soon as it is known
            pending.append(signum)
            return
        try:
            end()
        finally:
            signal.signal(signum, previous[signum])
            signal.raise_signal(signum)

    if threading.current_thread() is threading.main_thread():  # only that one may set handlers
        for signum in STOP_SIGNALS:
            # An ignored signal, as under nohup, does not end the run.
            if signal.getsignal(signum) not in (signal.SIG_IGN, None):
                previous[signum] = signal.signal(signum, stop)
    try:
        with _starting:
            process = subprocess.Popen(args, start_new_session=True, **options)  # noqa: S603 - the test's fixed argv, no shell
            _open.add(process)
        with process:
            try:
                if pending:
                    stop(pending[0], None)
                yield process
            finally:
                try:
                    end()
                finally:
                    _open.discard(process)
    finally:
        for signum, handler in previous.items():
            signal.signal(signum, handler)
        if process is None and pending:  # it could not be started
            signal.raise_signal(pending[0])


def probe_clock(limit, timeout):
    """The environment with which a probe counts its own time limit from the launch of qs (#436).

    The probes read PROBE_LAUNCHED_AT and PROBE_LIMIT_MS, so that the time qs takes to start counts against
    the limit as it does against the outer timeout of the test. The limit must stay below that timeout, or the
    run is killed bare instead of failing with the state the probe reports."""
    if limit >= timeout:
        raise ValueError("the limit of a probe must be reached before the timeout of its test")
    return {"PROBE_LAUNCHED_AT": str(int(time.time() * 1000)), "PROBE_LIMIT_MS": str(int(limit * 1000))}


# The clock of every QML probe, written once (#441). It goes inside the Timer that drives the probe, where the
# line `// PROBE_CLOCK` stands; `with_probe_clock` fills in the name of the probe. The probe asks `clockMissing()`
# at the start of each tick and returns when it is true (`with_probe_clock` only checks that the call exists, not
# where it stands); the past-the-limit check stays with the probe, since each one reports its own state in it.
PROBE_CLOCK_QML = """\
// In time from the launch of qs, not in ticks (#436); the test hands over both (probe_clock).
readonly property double launchedAt: Number(Quickshell.env("PROBE_LAUNCHED_AT"))
readonly property double limit: Number(Quickshell.env("PROBE_LIMIT_MS"))
// Without its clock the probe would have no limit of its own: fail at once, the same way in every probe.
function clockMissing() {
    if (isFinite(launchedAt) && limit > 0)
        return false;
    running = false;
    console.error("@NAME@_NOCLOCK", "PROBE_LAUNCHED_AT and PROBE_LIMIT_MS are required");
    Qt.exit(1);
    return true;
}"""
# The indentation of the line `// PROBE_CLOCK` (group 1) is given to every line of the fragment.
_CLOCK_MARK = re.compile(r"^([ \t]*)// PROBE_CLOCK[ \t]*$", re.MULTILINE)
# The real call, `if (clockMissing()) return`, not the name in a comment: comments go first.
_COMMENT = re.compile(r"//[^\n]*|/\*.*?\*/", re.DOTALL)
_CLOCK_CALL = re.compile(r"\bif\s*\(\s*clockMissing\(\)\s*\)\s*return\b")
_CLOCK_NAME = re.compile(r"[A-Z][A-Z0-9]*")


def with_probe_clock(source, name):
    """The QML `source` of a probe with its clock (PROBE_CLOCK_QML) in place of the line `// PROBE_CLOCK`.

    `name` (capitals) opens the failure the probe reports when the test did not hand over its clock:
    <NAME>_NOCLOCK. The line must appear exactly once, and the probe must call `clockMissing()`: a probe with
    the clock but without the call (a mention in a comment does not count) would go on with `launchedAt` NaN,
    where no time is ever past the limit. The fragment takes the indentation of the line it replaces."""
    if not _CLOCK_NAME.fullmatch(name):
        raise ValueError("the name of a probe is in capitals")
    if len(_CLOCK_MARK.findall(source)) != 1:
        raise ValueError("a probe must have exactly one line `// PROBE_CLOCK`")
    if not _CLOCK_CALL.search(_COMMENT.sub("", source)):
        raise ValueError("a probe must call clockMissing()")
    fragment = PROBE_CLOCK_QML.replace("@NAME@", name).split("\n")
    return _CLOCK_MARK.sub(lambda mark: "\n".join(mark[1] + line for line in fragment), source)


def quiet_since_last_mark(directory, patterns, spent):
    """Seconds between the newest file matching `patterns` in `directory` and now.

    Without any, the run's own start (`spent` seconds ago): the cut is then measured from there.
    """
    now = time.time()
    marks = [mark.stat().st_mtime for pattern in patterns for mark in Path(directory).glob(pattern)]
    return now - max(marks, default=now - spent)


def run_in_group(args, timeout, progress=None, ceiling=None, **options):
    """Capture a command's text in its own session; nothing left in its process group outlives the call.

    `timeout` is the whole run. With `progress` (a callable returning any comparable value) it is how
    long the run may go without that value changing: a loaded machine slows every step of a run that
    is still moving, so only one that stops ends it. `ceiling` then bounds the whole run, by default
    to six times `timeout`.
    """
    # Files, not pipes: communicate() would reap the leader before the group is ended.
    # A killed process may stop halfway through a character: decoding must not hide the timeout.
    text = {"encoding": "utf-8", "errors": "backslashreplace"}
    with tempfile.TemporaryFile("w+", **text) as stdout, tempfile.TemporaryFile("w+", **text) as stderr:
        with popen_in_group(args, stdout=stdout, stderr=stderr, **options) as process:
            started = time.monotonic()
            deadline = limit = started + timeout
            if progress:
                last = progress()
                limit = started + (ceiling if ceiling is not None else 6 * timeout)
            # WNOWAIT leaves the leader unreaped until the group has been ended.
            while not (exited := os.waitid(os.P_PID, process.pid, os.WEXITED | os.WNOWAIT | os.WNOHANG)):
                now = time.monotonic()
                if progress and (seen := progress()) != last:
                    last, deadline = seen, now + timeout
                if now > min(deadline, limit):
                    break
                time.sleep(0.01)
        stdout.seek(0)
        stderr.seek(0)
        output, errors = stdout.read(), stderr.read()
    if not exited:
        # The time really spent, not the allowance: with `progress` the run may have lasted up to the ceiling.
        raise subprocess.TimeoutExpired(args, time.monotonic() - started, output, errors)
    return subprocess.CompletedProcess(args, process.returncode, output, errors)
