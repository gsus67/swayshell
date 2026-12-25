import fcntl
import itertools
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tests.unit import profile_env  # noqa: F401 - throwaway profile
from tests.unit.probe_process import (
    STOP_SIGNALS,
    end_group,
    group_running,
    lock_within,
    popen_in_group,
    probe_clock,
    quiet_since_last_mark,
    read_line,
    read_until_closed,
    reap,
    run_in_group,
    with_probe_clock,
)

QS = shutil.which("quickshell") or shutil.which("qs")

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

# A test run waiting on a probe: what `timeout` stops. It passes on the pid the probe reports.
RUNNER = """
import ctypes, signal, subprocess, sys
# PR_SET_DUMPABLE off: dying from SIGQUIT must not leave a core dump behind.
if ctypes.CDLL(None).prctl(4, ctypes.c_ulong(0)):
    sys.exit("prctl failed")
# Before the import: the tests package gives the run a throwaway profile and removes it on a stop, but only
# on the signals that have their default action then (a caller that ignores one keeps it ignored).
for signum in (signal.SIGTERM, signal.SIGHUP, signal.SIGQUIT):
    signal.signal(signum, signal.SIG_DFL)
from tests.unit.probe_process import popen_in_group, read_line
with popen_in_group([sys.executable, "-c", *sys.argv[1:]], stdout=subprocess.PIPE) as probe:
    print(read_line(probe.stdout, timeout=15).decode(), end="", flush=True)
    probe.wait(timeout=30)
"""

# The same with the probe in another thread, as cases run at once do.
THREADED_RUNNER = """
import ctypes, signal, subprocess, sys, threading
if ctypes.CDLL(None).prctl(4, ctypes.c_ulong(0)):
    sys.exit("prctl failed")
for signum in (signal.SIGTERM, signal.SIGHUP, signal.SIGQUIT):
    signal.signal(signum, signal.SIG_DFL)
from tests.unit.probe_process import ending_groups_on_stop, popen_in_group, read_line

def wait():
    with popen_in_group([sys.executable, "-c", *sys.argv[1:]], stdout=subprocess.PIPE) as probe:
        print(read_line(probe.stdout, timeout=15).decode(), end="", flush=True)
        probe.wait(timeout=30)

with ending_groups_on_stop():
    thread = threading.Thread(target=wait)
    thread.start()
    thread.join()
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

    def test_a_run_that_keeps_moving_outlives_the_timeout_and_one_that_stops_does_not(self):
        steps = ("import sys, time\n"
                 "for _ in range(int(sys.argv[2])):\n"
                 "    print('x', file=open(sys.argv[1], 'a'), flush=True)\n"
                 "    time.sleep(0.2)\n"
                 "time.sleep(float(sys.argv[3]))\n")
        with tempfile.TemporaryDirectory() as directory:
            log = Path(directory) / "log"

            def size():
                return log.stat().st_size if log.exists() else 0

            def command(count, rest):
                return [sys.executable, "-c", steps, str(log), str(count), str(rest)]

            # Five seconds in all, a step every 0.2 s: each step is well inside the 4 s timeout (a loaded
            # machine may delay the first one) and the run lasts longer than it.
            result = run_in_group(command(25, 0), timeout=4, progress=size)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(size(), 50)
            # The same run without the progress is judged by the whole time.
            log.unlink(missing_ok=True)
            with self.assertRaises(subprocess.TimeoutExpired):
                run_in_group(command(25, 0), timeout=4)
            # One step and then nothing: it ends once the timeout passes without a new one. The error
            # reports the time really spent (more than the timeout, far below the ceiling of 24 s).
            log.unlink(missing_ok=True)
            with self.assertRaises(subprocess.TimeoutExpired) as raised:
                run_in_group(command(1, 30), timeout=4, progress=size)
            self.assertGreater(raised.exception.timeout, 4)
            self.assertLess(raised.exception.timeout, 20)
            # A run that never stops moving is ended by the ceiling, and it too reports the time spent.
            log.unlink(missing_ok=True)
            with self.assertRaises(subprocess.TimeoutExpired) as raised:
                run_in_group(command(100, 0), timeout=4, progress=size, ceiling=4)
            self.assertGreater(raised.exception.timeout, 4)
            self.assertLess(raised.exception.timeout, 20)

    def test_popen_stops_the_grandchild_after_the_leader_was_reaped(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as directory:
            with popen_in_group(self.command(directory, 0), stdout=subprocess.PIPE, text=True) as process:
                output, _ = process.communicate(timeout=15)
            self.assert_stopped(int(output), directory)

    def test_popen_stops_the_group_when_the_block_fails(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as directory:
            with (
                self.assertRaisesRegex(RuntimeError, "boom"),
                popen_in_group(self.command(directory, 30), stdout=subprocess.PIPE, text=True) as process,
            ):
                writer = int(read_line(process.stdout, timeout=15))
                raise RuntimeError("boom")
            self.assert_stopped(writer, directory)
            self.assertIsNotNone(process.returncode)

    def test_a_stopped_run_takes_the_group_with_it(self):
        for source, signum in itertools.product((RUNNER, THREADED_RUNNER),
                                                (signal.SIGTERM, signal.SIGHUP, signal.SIGQUIT)):
            with self.subTest(signal=signum.name, threaded=source is THREADED_RUNNER), \
                    tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as directory:
                command = [sys.executable, "-c", source, LEAVES_WRITER, LATE_WRITER, directory, "30"]
                # The run imports the tests package, which makes its XDG directories (swayshell-tests-*) in the
                # temporary directory: here one this test owns, so what is left behind shows. It also imports
                # tests.unit, which inherits the throwaway HOME of this run (environment copied below, with its
                # marker) and so makes no HOME of its own (sws-*): only the package's directories are made.
                temporary = Path(directory) / "tmp"
                temporary.mkdir()
                environment = {**os.environ, "TMPDIR": str(temporary)}
                with popen_in_group(command, stdout=subprocess.PIPE, cwd=ROOT, env=environment) as runner:
                    writer = int(read_line(runner.stdout, timeout=20))
                    self.assertTrue(list(temporary.glob("swayshell-tests-*")))  # the run made its XDG directories
                    self.assertEqual(list(temporary.glob("sws-*")), [])  # and no HOME of its own
                    runner.send_signal(signum)
                    self.assertEqual(runner.wait(timeout=15), -signum)
                    self.assert_stopped(writer, directory)
                    self.assertEqual(sorted(path.name for path in temporary.iterdir()), [])  # and the stop removed them

    def test_the_previous_signal_handlers_come_back(self):
        before = [signal.getsignal(signum) for signum in STOP_SIGNALS]
        with popen_in_group([sys.executable, "-c", ""]) as process:
            process.wait(timeout=15)
        self.assertEqual([signal.getsignal(signum) for signum in STOP_SIGNALS], before)

    def test_a_probe_never_reads_the_input_of_the_run(self):
        # An input with nothing to read and no end of file, like a terminal nobody types in.
        source, sink = os.pipe()
        saved = os.dup(0)
        try:
            os.dup2(source, 0)
            result = run_in_group([sys.executable, "-c", "import sys; print(repr(sys.stdin.read()))"], timeout=15)
        finally:
            os.dup2(saved, 0)
            for descriptor in (saved, source, sink):
                os.close(descriptor)
        self.assertEqual(result.stdout, "''\n", result.stderr)

    def test_reading_a_line_leaves_what_follows_it(self):
        source, sink = os.pipe()
        with open(source, "rb") as reader, open(sink, "wb", buffering=0) as writer:
            writer.write(b"one\ntwo\npart")
            self.assertEqual(read_line(reader, timeout=5), b"one\n")
            self.assertEqual(read_line(reader, timeout=5), b"two\n")
            with self.assertRaisesRegex(TimeoutError, "part"):
                read_line(reader, timeout=0.2)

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
        return os.posix_spawn(sys.executable, [sys.executable, "-c", source], os.environ)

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

    def test_the_probe_clock_hands_over_the_launch_and_the_limit_in_milliseconds(self):
        before = int(time.time() * 1000)
        clock = probe_clock(7, 15)
        after = int(time.time() * 1000)
        self.assertEqual(set(clock), {"PROBE_LAUNCHED_AT", "PROBE_LIMIT_MS"})
        self.assertTrue(before <= int(clock["PROBE_LAUNCHED_AT"]) <= after)
        self.assertEqual(clock["PROBE_LIMIT_MS"], "7000")
        self.assertTrue(all(isinstance(value, str) for value in clock.values()))

    def test_the_quiet_without_marks_is_the_time_spent_by_the_run(self):
        with tempfile.TemporaryDirectory() as directory:
            Path(directory, "other.txt").touch()
            self.assertAlmostEqual(quiet_since_last_mark(directory, ("*.mark",), 700), 700, delta=60)

    def test_the_quiet_is_measured_from_the_newest_mark(self):
        with tempfile.TemporaryDirectory() as directory:
            now = time.time()
            for name, age in (("old.mark", 900), ("new.mark", 300)):
                path = Path(directory, name)
                path.touch()
                os.utime(path, (now - age, now - age))
            self.assertAlmostEqual(quiet_since_last_mark(directory, ("*.mark",), 5000), 300, delta=60)

    def test_the_quiet_counts_the_newest_mark_of_any_pattern_and_ignores_other_files(self):
        with tempfile.TemporaryDirectory() as directory:
            now = time.time()
            for name, age in (("a.one", 900), ("b.two", 400), ("c.other", 10)):
                path = Path(directory, name)
                path.touch()
                os.utime(path, (now - age, now - age))
            self.assertAlmostEqual(quiet_since_last_mark(directory, ("*.one", "*.two"), 5000), 400, delta=60)
            self.assertAlmostEqual(quiet_since_last_mark(directory, ("*.one",), 5000), 900, delta=60)

    def test_the_probe_clock_refuses_a_limit_that_is_not_below_the_timeout(self):
        for limit, timeout in ((15, 15), (16, 15)):
            with self.subTest(limit=limit, timeout=timeout), self.assertRaises(ValueError):
                probe_clock(limit, timeout)
        probe_clock(14.5, 15)

    def test_the_probe_clock_goes_in_once_with_the_name_of_each_probe(self):
        tail = "    onTriggered: { if (clockMissing()) return; }\n}\n"
        source = "Timer {\n    running: true\n    // PROBE_CLOCK\n" + tail
        for name in ("CATALOGUE", "STARTMENU", "WINDOWS2"):
            with self.subTest(name=name):
                result = with_probe_clock(source, name)
                self.assertNotIn("// PROBE_CLOCK", result)
                self.assertNotIn("@NAME@", result)
                self.assertEqual(result.count(f'console.error("{name}_NOCLOCK", '), 1)
                self.assertEqual(result.count("function clockMissing()"), 1)
                self.assertTrue(result.startswith("Timer {\n    running: true\n"))
                self.assertTrue(result.endswith(tail))

    def test_the_probe_clock_takes_the_indentation_of_its_mark(self):
        for indent in ("", "    ", "\t\t", "            "):
            with self.subTest(indent=indent):
                result = with_probe_clock(f"{indent}// PROBE_CLOCK\n{indent}if (clockMissing()) return;\n", "DEEP")
                lines = result.split("\n")[:-2]
                self.assertTrue(lines and all(line.startswith(indent) for line in lines))
                self.assertIn(f"\n{indent}function clockMissing() {{\n{indent}    if (isFinite", result)
                self.assertTrue(result.endswith(f"{indent}}}\n{indent}if (clockMissing()) return;\n"))

    def test_the_probe_clock_refuses_a_probe_without_exactly_one_place_for_it(self):
        mark = "// PROBE_CLOCK"
        for source in ("Timer {}\n", f"{mark}\n{mark}\n", f"x {mark}\n", f"{mark} later\n"):
            with self.subTest(source=source), self.assertRaises(ValueError):
                with_probe_clock(source, "GUIDE")
        for name in ("", "guide", "GUIDE_X", "GUIDE\n", "1GUIDE", "GUIDE}"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                with_probe_clock(f"{mark}\nif (clockMissing()) return;\n", name)

    def test_the_probe_clock_refuses_a_probe_that_never_asks_for_it(self):
        # The clock without the call leaves launchedAt NaN: no time is ever past the limit, the probe has none.
        mark = "// PROBE_CLOCK"
        for source in (f"Timer {{\n    {mark}\n    onTriggered: {{ Qt.exit(0); }}\n}}\n",
                       f"{mark}\nonTriggered: {{ if (clockMissing) return; }}\n",
                       # Named only in comments: not a call.
                       f"{mark}\nonTriggered: {{ // if (clockMissing()) return;\n Qt.exit(0); }}\n",
                       f"{mark}\nonTriggered: {{ /* if (clockMissing()) return; */ Qt.exit(0); }}\n"):
            with self.subTest(source=source), self.assertRaises(ValueError):
                with_probe_clock(source, "GUIDE")
        self.assertIn("clockMissing()", with_probe_clock(f"{mark}\nif (clockMissing()) return;\n", "GUIDE"))

    def test_the_clock_of_the_probes_is_written_only_in_probe_process(self):
        # Neither the check nor its message may be copied back into a probe (#441).
        for path in sorted([*(ROOT / "tests").rglob("*.py"), *(ROOT / "tests").rglob("*.qml")]):
            if path.name in ("probe_process.py", "test_probe_process.py"):
                continue
            text = path.read_text(encoding="utf-8")
            with self.subTest(path=str(path.relative_to(ROOT))):
                # The old name of the launch time (#441): launchedAt is the only one left.
                self.assertNotIn("startedAt", text)
                # Only the variables of the clock: other PROBE_ ones (PROBE_REOPEN...) are not the clock's.
                for variable in ("PROBE_LAUNCHED_AT", "PROBE_LIMIT_MS"):
                    self.assertNotIn(f'Quickshell.env("{variable}")', text)
                # What emits the marker (a QML console call), not a test that looks for it in the output.
                self.assertIsNone(re.search(r"console\.\w+\(\s*[\"']\w*_NOCLOCK", text))
                self.assertNotIn("isFinite(launchedAt)", text)

    @unittest.skipUnless(QS, "Quickshell requerido")
    def test_a_probe_without_its_clock_reports_its_name_and_ends_the_same_way(self):
        shell = (
            "import QtQuick\nimport Quickshell\nShellRoot {\n    Timer {\n"
            "        running: true; interval: 20; repeat: true\n        // PROBE_CLOCK\n"
            "        onTriggered: {\n            if (clockMissing())\n                return;\n"
            '            console.log("CLOCKED", launchedAt > 0, limit);\n            Qt.exit(0);\n        }\n    }\n}\n')
        cases = (("ONE", {}), ("TWO", {"PROBE_LAUNCHED_AT": "abc", "PROBE_LIMIT_MS": "5000"}),
                 ("THREE", {"PROBE_LAUNCHED_AT": "1", "PROBE_LIMIT_MS": "0"}), ("FOUR", probe_clock(5, 10)))
        for name, clock in cases:
            with self.subTest(name=name), tempfile.TemporaryDirectory() as directory:
                (Path(directory) / "shell.qml").write_text(with_probe_clock(shell, name), encoding="utf-8")
                env = {key: value for key, value in os.environ.items()
                       if key not in ("PROBE_LAUNCHED_AT", "PROBE_LIMIT_MS", "WAYLAND_DISPLAY")}
                env.update({"QT_QPA_PLATFORM": "offscreen", "QT_QPA_PLATFORMTHEME": "generic",
                            "XDG_RUNTIME_DIR": directory, "XDG_CONFIG_HOME": directory,
                            "XDG_STATE_HOME": directory, "XDG_DATA_HOME": directory, **clock})
                result = run_in_group([QS, "-p", str(Path(directory) / "shell.qml"), "--no-color"], timeout=20, env=env)
                output = result.stdout + result.stderr
                if name == "FOUR":
                    self.assertEqual(result.returncode, 0, output)
                    self.assertIn("CLOCKED true 5000", output)
                    self.assertNotIn("NOCLOCK", output)
                else:
                    self.assertEqual(result.returncode, 1, output)
                    self.assertIn(f"{name}_NOCLOCK", output)
                    self.assertIn("PROBE_LAUNCHED_AT and PROBE_LIMIT_MS are required", output)
                    self.assertNotIn("CLOCKED", output)
