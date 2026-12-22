import fcntl
import os
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path

from tests.unit.probe_process import (end_group, group_running, lock_within, popen_in_group, read_until_closed,
                                      reap, run_in_group)

# Keeps creating files in the given directory, for longer than any leader below stays;
# bounded so a failing test cannot leave it forever.
LATE_WRITER = """
import pathlib, sys, time
directory, deadline, count = pathlib.Path(sys.argv[1]), time.monotonic() + 30, 0
while time.monotonic() < deadline:
    (directory / f"late-{count % 100}").write_text("x")
    if not count:
        print("ready", flush=True)
    count += 1
    time.sleep(0.001)
"""

# Starts the writer, reports its pid once it is writing and leaves it running.
LEAVES_WRITER = """
import subprocess, sys, time
writer = subprocess.Popen([sys.executable, "-c", sys.argv[1], sys.argv[2]],
                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
writer.stdout.readline()
print(writer.pid, flush=True)
time.sleep(float(sys.argv[3]))
"""


class ProbeProcessTests(unittest.TestCase):
    def assert_stopped(self, pid, directory):
        try:
            arguments = Path(f"/proc/{pid}/cmdline").read_bytes().split(b"\0")
        except (FileNotFoundError, ProcessLookupError):
            return
        # Only the writer still running has the directory there: a zombie or a reused pid does not.
        # No signal is sent by number; a writer left over stops by itself.
        self.assertNotIn(os.fsencode(directory), arguments, f"Grandchild {pid} is still writing")

    def command(self, directory, linger):
        return [sys.executable, "-c", LEAVES_WRITER, LATE_WRITER, directory, str(linger)]

    def test_no_grandchild_keeps_writing_after_the_child_exits(self):
        # A writer left over must not turn the failure into a cleanup error.
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as directory:
            result = run_in_group(self.command(directory, 0), timeout=15)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assert_stopped(int(result.stdout), directory)

    def test_timeout_keeps_the_output_and_stops_the_grandchild(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as directory:
            with self.assertRaises(subprocess.TimeoutExpired) as raised:
                run_in_group(self.command(directory, 10), timeout=5)
            self.assert_stopped(int(raised.exception.stdout), directory)

    def test_popen_stops_the_grandchild_after_the_leader_was_reaped(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as directory:
            with popen_in_group(self.command(directory, 0), stdout=subprocess.PIPE, text=True) as process:
                output, _ = process.communicate(timeout=15)
            self.assert_stopped(int(output), directory)

    def test_popen_stops_the_group_when_the_block_fails(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as directory:
            with self.assertRaisesRegex(RuntimeError, "boom"):
                with popen_in_group(self.command(directory, 30), stdout=subprocess.PIPE, text=True) as process:
                    writer = int(process.stdout.readline())
                    raise RuntimeError("boom")
            self.assert_stopped(writer, directory)
            self.assertIsNotNone(process.returncode)

    def test_timeout_keeps_output_cut_in_the_middle_of_a_character(self):
        # \xc3 is the first of the two bytes of a UTF-8 character.
        source = ("import sys, time\n"
                  "for stream in (sys.stdout.buffer, sys.stderr.buffer):\n"
                  "    stream.write(b'ok \\xc3')\n"
                  "    stream.flush()\n"
                  "time.sleep(30)\n")
        with self.assertRaises(subprocess.TimeoutExpired) as raised:
            run_in_group([sys.executable, "-c", source], timeout=5)
        self.assertEqual((raised.exception.stdout, raised.exception.stderr), ("ok \\xc3", "ok \\xc3"))

    def test_reading_returns_everything_sent_before_the_peer_closes(self):
        reader, writer = socket.socketpair()
        with reader:
            with writer:
                writer.sendall(b"one\ntwo\n")
            self.assertEqual(read_until_closed(reader, timeout=5), b"one\ntwo\n")

    def test_reading_gives_up_on_a_peer_that_keeps_writing(self):
        # Every read succeeds well inside any per-read timeout: only the total limit can end the loop.
        reader, writer = socket.socketpair()
        stop = threading.Event()

        def heartbeat():
            # Bounded so a failing test ends: the peer closes by itself after 10 s.
            with writer:
                for _ in range(1000):
                    if stop.wait(0.01):
                        return
                    writer.sendall(b"beat\n")

        thread = threading.Thread(target=heartbeat, daemon=True)
        with reader:
            thread.start()
            try:
                with self.assertRaisesRegex(TimeoutError, "beat"):
                    read_until_closed(reader, timeout=0.5)
            finally:
                stop.set()
                thread.join(5)

    def test_an_unreaped_member_does_not_block_the_group_wait(self):
        # CI containers may run an init that never reaps orphans.
        with popen_in_group([sys.executable, "-c", "import time; time.sleep(60)"]) as process:
            end_group(process.pid)
            self.assertFalse(group_running(process.pid))

    def spawn(self, source):
        return os.posix_spawn(sys.executable, [sys.executable, "-c", source], os.environ)  # noqa: S606 - fixed argv

    def test_reaping_returns_the_status_of_a_child_that_exits(self):
        pid = self.spawn("raise SystemExit(7)")
        self.assertEqual(os.waitstatus_to_exitcode(reap(pid, timeout=15)), 7)

    def test_reaping_gives_up_on_a_child_that_keeps_running(self):
        pid = self.spawn("import time; time.sleep(60)")
        try:
            with self.assertRaisesRegex(TimeoutError, str(pid)):
                reap(pid, timeout=0.2)
        finally:
            os.kill(pid, signal.SIGKILL)
            self.assertEqual(os.waitstatus_to_exitcode(reap(pid, timeout=15)), -signal.SIGKILL)

    def test_locking_gives_up_while_another_holder_keeps_the_lock(self):
        # Two open files of the same path hold separate locks, as two processes would.
        with tempfile.NamedTemporaryFile() as holder, open(holder.name, "a") as other:
            lock_within(holder, timeout=5)
            with self.assertRaises(TimeoutError):
                lock_within(other, timeout=0.2)
            fcntl.flock(holder, fcntl.LOCK_UN)
            lock_within(other, timeout=5)
