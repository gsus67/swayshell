import errno
import io
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from typing import ClassVar
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "lib"))
sys.path.insert(0, str(ROOT / "shell/core"))
sys.path.insert(0, str(ROOT / "shell/modules/startmenu"))
from tests.unit import profile_env  # noqa: F401 - throwaway profile
from tests.unit.probe_process import run_in_group

import task_runner
from swayshell import task_progress
from swayshell.config import ConfigError
from swayshell.i18n import confirm, t, using_language

QS = shutil.which("quickshell") or shutil.which("qs")

# Stands for the window: it says it is ready, answers as told and records what it saw.
FAKE_WINDOW = '''
import json, os, sys, time
from pathlib import Path
directory = Path(os.environ["SWAYSHELL_TASK_DIR"])
answer, action, record = json.loads(sys.argv[1]), sys.argv[2], Path(sys.argv[3])
(directory / "ready").write_text("1")
seen, answered = [], None
deadline = time.monotonic() + 20
while time.monotonic() < deadline:
    state = json.loads((directory / "state.json").read_text())
    if not seen or seen[-1] != state:
        seen.append(state)
        record.write_text(json.dumps(seen))
    question = state["question"]
    if action == "close" and "working" in state["log"]:
        break
    if action == "cancel" and "working" in state["log"]:
        (directory / "cancel").write_text("1")
    if question and question["id"] != answered:
        answered = question["id"]
        (directory / "answers.json").write_text(json.dumps({"id": answered, "value": answer}))
        if action == "close-after-answer":
            break
    if state["phase"] != "running":
        break
    time.sleep(0.02)
'''

# Stands for the window closed after its first Yes: the one opened again for the next question answers as told.
REOPENED_WINDOW = '''
import json, os, sys, time
from pathlib import Path
directory = Path(os.environ["SWAYSHELL_TASK_DIR"])
second, record = sys.argv[1], Path(sys.argv[2])
opened = json.loads(record.read_text()) if record.exists() else []
record.write_text(json.dumps([*opened, None]))
(directory / "ready").write_text("1")
deadline = time.monotonic() + 20
while time.monotonic() < deadline:
    state = json.loads((directory / "state.json").read_text())
    question = state["question"]
    if question and question["id"] == len(opened) + 1:
        record.write_text(json.dumps([*opened, question["id"]]))
        if opened and second == "close":
            time.sleep(0.6)  # long enough for the runner to see the question on screen
        else:
            value = not opened or second == "yes"
            (directory / "answers.json").write_text(json.dumps({"id": question["id"], "value": value}))
        break
    time.sleep(0.02)
'''

# Stands for an engine that asks again some time after the first Yes.
TWO_QUESTIONS_ENGINE = '''
import sys, time
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from swayshell import task_progress
marker = Path(sys.argv[2])
if not task_progress.ask("First?"):
    sys.exit(1)
time.sleep(0.6)
if not task_progress.ask("Second?"):
    sys.exit(1)
marker.write_text("done")
'''

# Stands for an engine: progress, one question, then the exit status it is told to give.
FAKE_ENGINE = '''
import sys, time
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from swayshell import task_progress
mode, marker = sys.argv[2], Path(sys.argv[3])
print("\\x1b[31mworking\\x1b[0m", flush=True)
if mode == "sleep":
    time.sleep(20)
if not task_progress.ask("Continue?", text="one file"):
    sys.exit(1)
time.sleep(0.3)
if mode == "noisy":  # more than a pipe holds: it breaks or blocks here if nobody keeps reading
    print("x" * 200000, flush=True)
marker.write_text("done")
if mode == "summary":
    task_progress.note("Freed 1 MiB")
if mode in ("kept", "kept-fail"):
    task_progress.note("Old folder kept.", keep=True)
    task_progress.note("Freed 1 MiB.")
    task_progress.note("Keys may not respond.", keep=True)
sys.exit({"ok": 0, "noisy": 0, "summary": 0, "kept": 0, "kept-fail": 1, "fail": 1, "auth": 126}[mode])
'''


class TaskStateTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.runtime = temporary.name
        self.directory = task_progress.create("Title", self.runtime)

    def answer_later(self, value, identifier=None):
        def run():
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                question = task_progress.read(self.directory)["question"]
                if question:
                    task_progress.atomic_json(self.directory / "answers.json",
                                              {"id": identifier or question["id"], "value": value})
                    return
                time.sleep(0.01)

        thread = threading.Thread(target=run)
        thread.start()
        self.addCleanup(thread.join, 6)

    def ask(self, *args, **options):
        return task_progress.ask(*args, directory=self.directory, timeout=2, **options)

    def test_a_runtime_directory_that_is_not_private_is_refused(self):
        link = Path(self.runtime) / "link"
        link.symlink_to(self.runtime, target_is_directory=True)
        with self.assertRaises(OSError):
            task_progress.create("Title", str(link))
        shared = Path(self.runtime) / "shared"
        shared.mkdir()
        for mode in (0o720, 0o702):
            shared.chmod(mode)
            with self.subTest(mode=mode), self.assertRaises(OSError):
                task_progress.create("Title", str(shared))
        self.assertEqual(list(shared.iterdir()), [])

    def test_a_running_task_says_so_until_it_has_something_else_to_say(self):
        self.assertEqual(task_progress.read(self.directory)["status"], t("task.running"))
        self.assertNotEqual(t("task.running"), "task.running")

    def test_folder_is_private_and_starts_running_without_percentage(self):
        self.assertEqual(stat.S_IMODE(self.directory.stat().st_mode), 0o700)
        self.assertEqual(self.directory.parent, Path(self.runtime))
        state = task_progress.read(self.directory)
        self.assertEqual((state["title"], state["phase"], state["percent"], state["question"], state["cancellable"]),
                         ("Title", "running", -1, None, True))

    def test_accepting_ends_the_chance_to_cancel(self):
        self.answer_later(True)
        self.assertIs(self.ask("Continue?"), True)
        state = task_progress.read(self.directory)
        self.assertEqual((state["question"], state["cancellable"], state["declined"]), (None, False, False))

    def test_declining_is_remembered_and_stays_cancellable(self):
        self.answer_later(False)
        self.assertIs(self.ask("Continue?"), False)
        state = task_progress.read(self.directory)
        self.assertEqual((state["cancellable"], state["declined"]), (True, True))

    def test_wrong_answers_are_ignored(self):
        for value, identifier in (("yes", None), (1, None), (True, 99)):
            with self.subTest(value=value, identifier=identifier):
                self.answer_later(value, identifier)
                self.assertIsNone(task_progress.ask("?", directory=self.directory, timeout=0.3))

    def test_a_closed_or_cancelled_window_answers_nothing(self):
        for name in ("closed", "cancel"):
            with self.subTest(name):
                (self.directory / name).write_text("1")
                self.answer_later(True)
                self.assertIsNone(self.ask("Continue?"))
                # The question consumes the closed mark; a cancelled task stays cancelled.
                self.assertFalse((self.directory / "closed").exists())
                self.assertEqual((self.directory / "cancel").exists(), name == "cancel")
                (self.directory / name).unlink(missing_ok=True)

    def test_a_cut_list_says_so_before_it_can_be_accepted(self):
        text = "".join(f"  file-{number:05}\n" for number in range(5000))
        written = []
        real = task_progress.atomic_json
        (self.directory / "closed").write_text("1")
        with using_language("en"), patch.object(
                task_progress, "atomic_json", lambda path, data: written.append(data) or real(path, data)):
            self.ask("Continue?", text=text)
            shown = written[0]["question"]["text"]
            warning, kept = shown.split("\n", 1)
            self.assertTrue(text.startswith(kept))
            self.assertEqual(warning, t("task.truncated", count=text[len(kept):].rstrip("\n").count("\n") + 1))
        self.assertLessEqual(len(shown), task_progress.TEXT_LENGTH)

    def test_a_line_that_ends_at_the_cut_is_not_counted_as_missing(self):
        written = []
        real = task_progress.atomic_json
        (self.directory / "closed").write_text("1")
        with using_language("en"), patch.object(
                task_progress, "atomic_json", lambda path, data: written.append(data) or real(path, data)):
            room = task_progress.TEXT_LENGTH - len(t("task.truncated", count=10000) + "\n")
            self.ask("Continue?", text="x" * room + "\n" + "a\n" * 100)
            warning, kept = written[0]["question"]["text"].split("\n", 1)
            self.assertEqual(kept, "x" * room)
            self.assertEqual(warning, t("task.truncated", count=100))

    def test_a_final_sentence_that_cannot_be_written_is_not_an_error(self):
        with patch.dict(os.environ, {task_progress.TASK_ENV: str(self.directory)}), \
                patch.object(task_progress, "update", side_effect=OSError(errno.ENOSPC, "full")):
            task_progress.note("Freed 1 MiB")

    def test_a_folder_whose_state_cannot_be_written_is_not_left_behind(self):
        before = os.listdir(self.runtime)
        with patch.object(task_progress, "atomic_json", side_effect=OSError(errno.ENOSPC, "full")), \
                self.assertRaises(OSError):
            task_progress.create("Title", self.runtime)
        self.assertEqual(os.listdir(self.runtime), before)

    def test_a_long_line_reads_the_same_however_it_arrives(self):
        length = task_progress.LINE_LENGTH
        for line in (b"A" * length + b"B" * 250, b"\x1b[31m" * 100 + b"A" * length + b"B" * 250,
                     "ñ".encode() * length + b"end"):
            for size in (7, 201, 65536, len(line) + 1):
                with self.subTest(line=line[:12], size=size):
                    output = task_progress.Output()
                    data = line + b"\n"
                    for start in range(0, len(data), size):
                        output.feed(data[start:start + size])
                    self.assertEqual(output.text(), task_progress.Output.clean(line))
                    self.assertEqual(len(output.text()), length)
                    self.assertTrue(output.text().endswith("…"))

    def test_a_long_path_or_command_is_shown_whole(self):
        for line in ("  • " + "d/" * 110 + "file-name.py", "git " + "-c option=value " * 35 + "origin"):
            with self.subTest(length=len(line)):
                self.assertEqual(task_progress.Output.clean(line.encode()), line)

    def test_only_an_own_absolute_folder_counts_as_a_task(self):
        for value in (None, "", "relative", self.runtime + "/missing"):
            environment = {} if value is None else {task_progress.TASK_ENV: value}
            with self.subTest(value=value), patch.dict(os.environ, environment):
                if value is None:
                    os.environ.pop(task_progress.TASK_ENV, None)
                self.assertIsNone(task_progress.active())
        with patch.dict(os.environ, {task_progress.TASK_ENV: str(self.directory)}):
            self.assertEqual(task_progress.active(), self.directory)

    def test_confirm_asks_in_the_window_without_the_key_hint(self):
        asked = []

        def ask(prompt, **_options):
            asked.append(prompt)
            return True

        with patch.dict(os.environ, {task_progress.TASK_ENV: str(self.directory)}), \
                patch.object(task_progress, "ask", ask), using_language("es"):
            self.assertTrue(confirm("startmenu.terminal_confirm"))
        self.assertEqual(asked, ["¿Continuar?"])

    def test_confirm_sends_the_text_to_review_with_the_question(self):
        asked = []
        with patch.dict(os.environ, {task_progress.TASK_ENV: str(self.directory)}), \
                patch.object(task_progress, "ask", lambda *_args, **options: asked.append(options["text"])), \
                using_language("en"):
            confirm("startmenu.shell_update_confirm", review="two new commits")
        self.assertEqual(asked, ["two new commits"])

    def test_printed_output_is_kept_for_the_question_only_in_a_window(self):
        for folder, kept in ((str(self.directory), "rm old.log\n"), ("", "")):
            with self.subTest(folder=folder):
                stream = io.StringIO()
                with patch.dict(os.environ, {task_progress.TASK_ENV: folder}), patch("sys.stdout", stream), \
                        task_progress.copied_output() as shown:
                    print("rm old.log", flush=True)
                self.assertEqual((stream.getvalue(), shown.getvalue()), ("rm old.log\n", kept))


class TaskRunnerTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.record = self.root / "record.json"
        self.marker = self.root / "marker"
        self.enterContext(patch.dict(os.environ, {"XDG_RUNTIME_DIR": temporary.name}))
        self.enterContext(using_language("en"))

    def run_task(self, mode, answer=True, action="answer", window=None):
        engine = [sys.executable, "-I", "-c", FAKE_ENGINE, str(ROOT / "lib"), mode, str(self.marker)]
        window = window or [sys.executable, "-I", "-c", FAKE_WINDOW, json.dumps(answer), action, str(self.record)]
        return task_runner.run_task("Title", engine, window, ready_timeout=10)

    def states(self):
        return json.loads(self.record.read_text())

    def leftovers(self):
        return list(self.root.glob("swayshell-task.*"))

    def test_progress_question_and_success(self):
        self.assertTrue(self.run_task("ok"))
        states = self.states()
        question = next(state["question"] for state in states if state["question"])
        self.assertEqual((question["prompt"], question["text"]), ("Continue?", "one file"))
        last = states[-1]
        self.assertEqual((last["phase"], last["percent"], last["status"]), ("done", 100, t("task.done")))
        self.assertIn("working", last["log"])
        self.assertNotIn("\x1b", last["log"])
        self.assertEqual(self.leftovers(), [])

    def test_failure_says_one_sentence_and_keeps_the_log(self):
        self.assertTrue(self.run_task("fail"))
        last = self.states()[-1]
        self.assertEqual((last["phase"], last["status"], last["percent"]), ("error", t("task.failed"), -1))

    def test_an_engine_that_cannot_start_leaves_the_reason_in_details(self):
        engine = [str(self.root / "missing")]
        window = [sys.executable, "-I", "-c", FAKE_WINDOW, "true", "answer", str(self.record)]
        self.assertTrue(task_runner.run_task("Title", engine, window, ready_timeout=10))
        last = self.states()[-1]
        self.assertEqual((last["phase"], last["status"]), ("error", t("task.failed")))
        self.assertIn("missing", last["log"])

    def test_the_engine_can_give_its_own_final_sentence(self):
        self.assertTrue(self.run_task("summary"))
        self.assertEqual(self.states()[-1]["status"], "Freed 1 MiB")

    def test_kept_notices_follow_the_final_sentence(self):
        for mode, phase in (("kept", "done"), ("kept-fail", "error")):
            with self.subTest(mode=mode):
                self.assertTrue(self.run_task(mode))
                last = self.states()[-1]
                self.assertEqual((last["phase"], last["status"]),
                                 (phase, "Freed 1 MiB. Old folder kept. Keys may not respond."))

    def test_declining_or_dismissing_the_password_is_not_an_error(self):
        for mode, answer in (("ok", False), ("auth", True)):
            with self.subTest(mode=mode, answer=answer):
                self.assertTrue(self.run_task(mode, answer))
                last = self.states()[-1]
                self.assertEqual((last["phase"], last["status"]), ("cancelled", t("startmenu.terminal_cancelled")))

    def test_cancel_stops_the_engine_before_it_starts_changing_things(self):
        started = time.monotonic()
        self.assertTrue(self.run_task("sleep", action="cancel"))
        self.assertLess(time.monotonic() - started, 15)
        self.assertEqual(self.states()[-1]["phase"], "cancelled")
        self.assertFalse(self.marker.exists())

    def test_closing_the_window_before_accepting_stops_the_engine(self):
        started = time.monotonic()
        self.assertTrue(self.run_task("sleep", action="close"))
        self.assertLess(time.monotonic() - started, 15)
        self.assertFalse(self.marker.exists())
        self.assertEqual(self.leftovers(), [])

    def test_closing_the_window_after_accepting_lets_the_engine_finish(self):
        self.assertTrue(self.run_task("ok", action="close-after-answer"))
        self.assertTrue(self.marker.exists())
        self.assertEqual(self.leftovers(), [])

    def test_a_question_asked_with_the_window_closed_opens_it_again(self):
        engine = [sys.executable, "-I", "-c", TWO_QUESTIONS_ENGINE, str(ROOT / "lib"), str(self.marker)]
        for second in ("yes", "no", "close"):
            with self.subTest(second=second):
                self.marker.unlink(missing_ok=True)
                self.record.unlink(missing_ok=True)
                window = [sys.executable, "-I", "-c", REOPENED_WINDOW, second, str(self.record)]
                started = time.monotonic()
                self.assertTrue(task_runner.run_task("Title", engine, window, ready_timeout=10))
                self.assertLess(time.monotonic() - started, 15)
                # One window per question: closing the second one does not open a third.
                self.assertEqual(self.states(), [1, 2])
                # Only an explicit Yes goes on: opening the window again never answers by itself.
                self.assertEqual(self.marker.exists(), second == "yes")
                self.assertEqual(self.leftovers(), [])

    def test_a_state_that_cannot_be_written_never_cuts_the_engine_short(self):
        for name, error in (("update", OSError(errno.ENOSPC, "full")), ("read", ConfigError("state.json"))):
            with self.subTest(name):
                self.marker.unlink(missing_ok=True)
                with patch.object(task_progress, name, side_effect=error), patch("sys.stderr", new=io.StringIO()):
                    # True: the caller must not send the same action to a terminal.
                    self.assertTrue(self.run_task("noisy", action="close-after-answer"))
                self.assertTrue(self.marker.exists())
                self.assertEqual(self.leftovers(), [])

    def test_the_window_never_stays_working_when_the_end_cannot_be_written(self):
        real = task_progress.update
        for failures in (1, 1000):
            with self.subTest(failures=failures):
                left = [failures]

                def update(directory, left=left, **fields):
                    if "phase" in fields and left[0]:
                        left[0] -= 1
                        raise OSError(errno.ENOSPC, "full")
                    real(directory, **fields)

                self.marker.unlink(missing_ok=True)
                started = time.monotonic()
                with patch.object(task_progress, "update", update), patch("sys.stderr", new=io.StringIO()):
                    self.assertTrue(self.run_task("ok"))
                # The fake window stays 20 s while the state says it is running.
                self.assertLess(time.monotonic() - started, 15)
                self.assertTrue(self.marker.exists())
                self.assertEqual(self.leftovers(), [])
                if failures == 1:
                    self.assertEqual(self.states()[-1]["phase"], "done")

    def test_a_window_that_does_not_start_runs_nothing(self):
        for window in ([str(self.root / "missing")], [sys.executable, "-I", "-c", "raise SystemExit(1)"]):
            with self.subTest(window=window):
                self.assertFalse(self.run_task("ok", window=window))
                self.assertFalse(self.marker.exists())
                self.assertEqual(self.leftovers(), [])


class TaskRoutingTest(unittest.TestCase):
    FOOT: ClassVar[list[str]] = ["/usr/bin/foot", "--", "/usr/bin/python3", "engine"]

    def route(self, engine, action, *, installed=True, shown=True):
        calls = []
        with patch.object(task_runner, "run_task", lambda *args, **_kw: calls.append(("window", args)) or shown), \
                patch.object(task_runner.os, "execv", lambda path, args: calls.append(("foot", args))), \
                patch.object(task_runner, "component_ready", lambda *_args: installed):
            task_runner.main([engine, "en", action, "", "--", *self.FOOT])
        return calls

    def test_declared_actions_run_in_the_window(self):
        for engine, action in (("maintenance", "add-flathub"), ("maintenance", "shell-update"),
                               ("maintenance", "shell-update-main"), ("maintenance", "shell-rollback"),
                               ("maintenance", "install-package"), ("maintenance", "remove-game"),
                               *(("cleanup", action) for action in
                                 ("tmp", "cache", "packages", "orphans", "coredumps", "journal"))):
            with self.subTest(action=action):
                calls = self.route(engine, action)
                self.assertEqual([kind for kind, _ in calls], ["window"])
                command = calls[0][1][1]
                self.assertEqual(command[:2], ["/usr/bin/python3", "-B"])
                self.assertIn(action, command)

    def test_anything_else_keeps_its_terminal(self):
        for label, options, engine, action in (
                ("undeclared", {}, "maintenance", "upgrade"),
                ("picks from a list in a terminal", {}, "maintenance", "install-messaging"),
                ("needs a password in a terminal", {"installed": False}, "maintenance", "shell-update")):
            with self.subTest(label):
                self.assertEqual(self.route(engine, action, **options), [("foot", self.FOOT)])

    def test_terminal_again_when_the_window_does_not_start(self):
        calls = self.route("cleanup", "tmp", shown=False)
        self.assertEqual([kind for kind, _ in calls], ["window", "foot"])

    def test_other_engines_are_refused(self):
        self.assertEqual(task_runner.main(["other", "en", "tmp", "", "--", *self.FOOT]), 2)
        self.assertEqual(task_runner.main(["cleanup", "en", "tmp", "", "--", "foot"]), 2)


class EngineTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = task_progress.create("Title", temporary.name)
        self.enterContext(patch.dict(os.environ, {task_progress.TASK_ENV: str(self.directory)}))
        self.enterContext(using_language("en"))

    def test_maintenance_does_not_wait_for_enter_and_tells_a_cancellation(self):
        import maintenance

        with patch("builtins.input", side_effect=AssertionError("no terminal")), patch("builtins.print"):
            self.assertEqual(maintenance.finish_terminal(1), 1)
            self.assertFalse(task_progress.read(self.directory)["declined"])
            self.assertEqual(maintenance.finish_terminal(None), 0)
        self.assertTrue(task_progress.read(self.directory)["declined"])

    def test_maintenance_puts_the_commands_inside_the_question(self):
        import maintenance

        asked = []
        with patch.object(task_progress, "ask", lambda *_args, **options: asked.append(options["text"])), \
                patch("sys.stdout", io.StringIO()):
            self.assertIsNone(maintenance.confirm_commands(
                [["dnf5", "upgrade"]], "Packages", "startmenu.source_fedora", list))
        text, = asked
        self.assertIn("dnf5 upgrade", text)

    def test_maintenance_elevates_with_polkit_and_answers_the_manager_only_in_the_window(self):
        import maintenance

        args = [maintenance.SUDO, "--", maintenance.DNF5, "install", "--", "btop"]
        command = maintenance.window_command(args)
        self.assertEqual(command[0], maintenance.SYSTEMD_RUN)
        self.assertEqual(command[command.index(maintenance.PKEXEC) + 1:],
                         [maintenance.DNF5, "--assumeyes", "install", "--", "btop"])
        self.assertNotIn(maintenance.SUDO, command)
        with patch.dict(os.environ):
            del os.environ[task_progress.TASK_ENV]
            self.assertEqual(maintenance.window_command(args), args)

    def test_flatpak_permissions_are_listed_and_without_them_nothing_is_installed(self):
        import maintenance

        install = [maintenance.FLATPAK, "install", "--user", "--", "flathub", "org.example.App"]
        metadata = "[Application]\nname=org.example.App\n\n[Context]\nshared=network;\nfilesystems=home;\n"
        with patch.object(maintenance, "flathub_scope", return_value="--user"), \
                patch.object(maintenance, "probe", return_value=metadata):
            shown = maintenance.flatpak_permissions([install])
        self.assertIn("org.example.App", shown)
        self.assertIn("filesystems=home;", shown)
        self.assertNotIn("name=org.example.App", shown)

        with patch.object(maintenance, "flathub_scope", return_value="--user"), \
                patch.object(maintenance, "probe", return_value=""), \
                self.assertRaises(maintenance.CatalogError):
            maintenance.flatpak_permissions([install])

    def test_a_removal_picked_in_the_window_needs_no_terminal(self):
        import maintenance

        for action in maintenance.REMOVAL_LISTS:
            with self.subTest(action=action):
                self.assertIn(action, maintenance.WINDOW_ACTIONS)
                self.assertFalse(maintenance.needs_terminal(action, "picked"))
                self.assertTrue(maintenance.needs_terminal(action, ""))

        with patch.object(maintenance, "web_app_entries", return_value={"app-id": "Example"}), \
                patch.object(maintenance, "confirm_command", return_value=0) as confirm:
            self.assertEqual(maintenance.removal_rows("remove-web-apps"), [{"ref": "app-id", "name": "Example"}])
            self.assertEqual(maintenance.execute("remove-web-apps", "app-id"), 0)
            self.assertEqual(maintenance.execute("remove-web-apps", "not-installed"), 1)
        confirm.assert_called_once()
        self.assertEqual(maintenance.execute("remove-user-packages", "bad;name"), 2)

    def test_web_shortcuts_with_the_same_name_can_be_told_apart(self):
        import maintenance

        # Long enough for the row to cut the address before the part that differs.
        urls = [f"https://example.org/{'a' * 200}/{end}" for end in ("one", "two")]
        with tempfile.TemporaryDirectory() as directory, \
                patch.dict(os.environ, {"XDG_DATA_HOME": directory}):
            applications = Path(directory) / "applications"
            applications.mkdir(mode=0o700)
            for url in urls:
                (applications / maintenance.web_app_id(url)).write_text(
                    "[Desktop Entry]\nType=Application\nName=Example\n"
                    f"{maintenance.WEB_MARKER}=true\n{maintenance.WEB_MARKER}URL={url}\n",
                    encoding="utf-8")
            rows = {row["ref"]: row for row in maintenance.removal_rows("remove-web-apps")}

        self.assertEqual(set(rows), {maintenance.web_app_id(url) for url in urls})
        for url in urls:
            row = rows[maintenance.web_app_id(url)]
            self.assertEqual(row["name"], "Example")
            self.assertTrue(row["summary"].endswith(f" · {url}"), row["summary"])
        self.assertEqual(len({row["summary"][:20] for row in rows.values()}), 2)

    def test_a_web_app_and_a_program_given_in_the_window_need_no_terminal(self):
        import maintenance

        for action in ("install-web-apps", "run-exe"):
            with self.subTest(action=action):
                self.assertIn(action, maintenance.WINDOW_ACTIONS)
                self.assertFalse(maintenance.needs_terminal(action, "given"))
                self.assertTrue(maintenance.needs_terminal(action, ""))

        with patch.object(maintenance, "ensure_component", return_value=0), \
                patch.object(maintenance, "valid_web_url", return_value=True), \
                patch.object(maintenance, "install_web_app", return_value=0) as create, \
                patch("builtins.input") as asked:
            self.assertEqual(maintenance.execute("install-web-apps", "https://example.org/ My app"), 0)
        create.assert_called_once_with("install-web-apps", "My app", "https://example.org/")
        asked.assert_not_called()

        # A refused name or address stays said in the window, and Chromium is not offered first.
        for value, issue in (("http://example.org/ My app", "startmenu.web_app_url_invalid"),
                             ("example.org My app", "startmenu.web_app_url_invalid"),
                             ("https://example.org/ My /app", "startmenu.web_app_name_invalid")):
            with self.subTest(value=value), patch.object(maintenance, "ensure_component") as offered, \
                    patch.object(maintenance, "install_web_app") as create, \
                    patch.object(maintenance, "say") as said:
                self.assertEqual(maintenance.execute("install-web-apps", value), 1)
                said.assert_called_once_with(issue)
                offered.assert_not_called()
                create.assert_not_called()
        self.assertEqual(maintenance.execute("run-exe", "relative.exe"), 2)

        with patch.object(maintenance.task_progress, "active", return_value="/state"), \
                patch.object(maintenance, "execute", return_value=0) as run:
            maintenance.main(["run", "en", "run-exe", "/home/u/app.exe"])
        run.assert_called_once_with("run-exe", "/home/u/app.exe")

        with tempfile.NamedTemporaryFile(suffix=".exe") as program, \
                patch.object(maintenance, "ensure_component", return_value=0), \
                patch.object(maintenance.exe_thumbnail, "registered", return_value=True), \
                patch.object(maintenance, "gaming_catalog",
                             return_value={"run-exe": (["/usr/bin/python3"], "startmenu.source_umu")}), \
                patch.object(maintenance, "select_executable") as picker, \
                patch.object(maintenance, "confirm_command", return_value=0) as opened:
            chosen = str(Path(program.name).resolve())
            self.assertEqual(maintenance.execute("run-exe", chosen), 0)
        picker.assert_not_called()
        self.assertEqual(opened.call_args.args[0], ["/usr/bin/python3", chosen])

    def test_removal_preview_lists_what_each_package_removal_takes(self):
        import maintenance

        table = "Package\nRemoving:\n foo x86_64\n\nTransaction Summary:\n Removing: 1 package\n"
        dnf = [maintenance.SUDO, "--", maintenance.DNF5, "remove", "--", "foo"]
        pacman = [maintenance.SUDO, "--", maintenance.PACMAN, "-Rns", "--", "foo"]
        calls = []

        def probe(*args, **_options):
            calls.append(args)
            return table if args[0] == maintenance.DNF5 else "foo\nbar\n"

        with patch.object(maintenance, "probe", probe):
            self.assertEqual(maintenance.removal_preview([dnf, pacman]), "Package\nRemoving:\n foo x86_64\nfoo\nbar")
            self.assertEqual(maintenance.removal_preview([["flatpak", "uninstall"]]), "")
        self.assertEqual(calls, [
            (maintenance.DNF5, "--color=never", "remove", "--assumeno", "--", "foo"),
            (maintenance.PACMAN, "-Rs", "--print", "--print-format", "%n", "--", "foo"),
        ])

    def test_a_removal_with_an_empty_or_failed_preview_never_runs(self):
        import maintenance

        for manager, operation, message in (
                (maintenance.DNF5, "remove", "startmenu.removal_preview_failed"),
                (maintenance.PACMAN, "-Rns", "startmenu.arch_removal_preview_failed")):
            args = [maintenance.SUDO, "--", manager, operation, "--", "foo"]
            for failure in (subprocess.TimeoutExpired(manager, 15), subprocess.CompletedProcess([], 0, ""),
                            subprocess.CompletedProcess([], 2, "error")):
                # One result only: the preview. A second call would be the removal itself.
                with self.subTest(manager=manager, failure=failure), \
                        patch("subprocess.run", side_effect=[failure]) as run, \
                        patch.object(task_progress, "ask", side_effect=AssertionError("asked")), \
                        patch("sys.stdout", io.StringIO()) as out:
                    self.assertEqual(maintenance.confirm_commands(
                        [args], "Packages", "startmenu.source_installed", lambda args=args: [args]), 1)
                    run.assert_called_once()
                    self.assertIn(t(message), out.getvalue())

    def test_a_preview_that_fails_after_the_yes_stops_the_removal(self):
        import maintenance

        args = [maintenance.SUDO, "--", maintenance.DNF5, "remove", "--", "foo"]
        table = "Removing:\n foo\n\nTransaction Summary:\n"
        with patch.object(maintenance, "probe", side_effect=[table, ""]), \
                patch.object(task_progress, "ask", return_value=True), \
                patch("subprocess.run", side_effect=AssertionError("removed")), \
                patch("sys.stdout", io.StringIO()) as out:
            self.assertEqual(maintenance.confirm_commands(
                [args], "Packages", "startmenu.source_installed", lambda: [args]), 1)
        self.assertIn(t("startmenu.removal_preview_failed"), out.getvalue())

    def test_only_the_yes_button_deletes_the_vm_disk_in_the_window(self):
        import windows_vm

        for answer in (True, False, None):
            def ask(*_args, answer=answer):
                task_progress.update(self.directory, declined=answer is False)
                return answer

            with self.subTest(answer=answer), patch.object(task_progress, "ask", ask), \
                    patch("builtins.input", side_effect=AssertionError("no terminal")):
                self.assertIs(windows_vm._delete_data_accepted(), answer is True)
                # Keeping the disk is not a cancellation: the removal goes on.
                self.assertFalse(task_progress.read(self.directory)["declined"])

    def test_cleanup_shows_what_it_will_delete_before_asking(self):
        import cleanup

        asked = []
        planned = {"old.log": cleanup.Node("old.log", None)}
        plan = cleanup.LocalPlan(Path("/tmp"), (), planned=planned)  # noqa: S108 - nothing is read or deleted
        with patch.object(task_progress, "ask", lambda *args, **options: asked.append((args, options))), \
                patch.object(cleanup, "local_plan", lambda *_args: plan), \
                patch.object(cleanup, "open_targets", lambda _proc: set()), \
                patch.object(cleanup, "allocated", lambda _infos: 2048), \
                patch.object(cleanup, "execute_local", side_effect=AssertionError("not accepted")), \
                patch("builtins.print"):
            self.assertEqual(cleanup.terminal("tmp"), 0)
        (args, options), = asked
        self.assertEqual(args, ("Proceed with cleanup?",))
        self.assertIn("2.0 KiB", options["text"])
        self.assertIn("old.log", options["text"])

    def test_cleanup_warns_of_what_it_skips_before_the_list(self):
        import cleanup

        asked = []
        planned = {f"old-{number}.log": cleanup.Node(f"old-{number}.log", None) for number in range(3)}
        plan = cleanup.LocalPlan(Path("/tmp"), (), planned=planned,  # noqa: S108 - nothing is read or deleted
                                 skipped=["in-use.sock"])
        with patch.object(task_progress, "ask", lambda *_args, **options: asked.append(options["text"])), \
                patch.object(cleanup, "local_plan", lambda *_args: plan), \
                patch.object(cleanup, "open_targets", lambda _proc: set()), \
                patch.object(cleanup, "allocated", lambda _infos: 2048), \
                patch("builtins.print"):
            self.assertEqual(cleanup.terminal("tmp"), 0)
        text, = asked
        self.assertLess(text.index("in-use.sock"), text.index("old-0.log"))

    def test_cleanup_ends_with_the_space_it_freed(self):
        import cleanup

        with patch("builtins.print"), patch.object(cleanup, "available", lambda *_args: False):
            cleanup.report(cleanup.Result(freed=1048576))
        self.assertIn("1.0 MiB", task_progress.read(self.directory)["summary"])


FIXTURE = '''
import QtQuick
import Quickshell
import qs.core

ShellRoot {
    id: root
    property var sent: []

    function find(item, name) {
        if (item.objectName === name)
            return item;
        for (const child of item.children) {
            const found = find(child, name);
            if (found)
                return found;
        }
        return null;
    }

    function snapshot() {
        const fill = find(view, "progressFill");
        const status = find(view, "statusText");
        return {
            alert: status.Accessible.role === Accessible.AlertMessage
                && status.Accessible.name === status.text,
            details: view.details,
            log: find(view, "detailsLog").visible,
            review: find(view, "reviewText").visible,
            said: fill.parent.Accessible.description,
            status: find(view, "statusText").text,
            fill: Math.round(fill.width / fill.parent.width * 100),
            failed: Qt.colorEqual(fill.color, Theme.critical),
            yes: find(view, "yesButton").visible,
            cancel: find(view, "cancelButton").visible && find(view, "cancelButton").enabled,
            close: find(view, "closeButton").visible,
        };
    }

    Window {
        visible: true
        width: 600
        height: 500

        TaskView {
            id: view
            width: 600
            height: 500
            onAnswered: (id, value) => root.sent.push([id, value])
            onCancelRequested: root.sent.push("cancel")
            onCloseRequested: root.sent.push("close")
        }
    }

    function state(changes) {
        return Object.assign({title: "Title", phase: "running", status: "Working", percent: -1,
            question: null, log: "", cancellable: true}, changes);
    }

    Timer {
        interval: 50
        running: true
        onTriggered: {
            const states = [];
            view.task = root.state({});
            states.push(root.snapshot());
            view.task = root.state({question: {id: 1, prompt: "Continue?", text: "old.log"}, log: "rm old.log"});
            states.push(root.snapshot());
            // A preview that was only printed is shown with its question, not hidden in Details.
            view.task = root.state({question: {id: 1, prompt: "Update?", text: ""}, log: "new commits"});
            states.push(root.snapshot());
            root.find(view, "yesButton").clicked();
            root.find(view, "noButton").clicked();
            root.find(view, "cancelButton").clicked();
            view.task = root.state({cancellable: false, percent: 25, log: "rm old.log"});
            root.find(view, "detailsButton").clicked();
            states.push(root.snapshot());
            view.task = root.state({phase: "error", status: "It failed.", cancellable: false});
            states.push(root.snapshot());
            view.task = root.state({phase: "done", status: "Done.", percent: 100, cancellable: false});
            root.find(view, "closeButton").clicked();
            states.push(root.snapshot());
            console.info("RESULT " + JSON.stringify({states: states, sent: root.sent}));
            Qt.quit();
        }
    }
}
'''


KEYS_FIXTURE = '''
import QtQuick
import QtTest
import Quickshell
import qs.core

ShellRoot {
    id: root
    property var sent: []
    property var seen: ({})
    property int step: 0
    readonly property string lines: "line\\n".repeat(80)

    TestCase { id: keys; when: false }

    function find(item, name) {
        if (item.objectName === name)
            return item;
        for (const child of item.children) {
            const found = find(child, name);
            if (found)
                return found;
        }
        return null;
    }

    function focused() {
        return window.activeFocusItem?.objectName ?? "";
    }

    function atEnd(area) {
        return area.contentY > 0 && Math.abs(area.contentY - (area.contentHeight - area.height)) < 1;
    }

    function state(changes) {
        return Object.assign({title: "Title", phase: "running", status: "Working", percent: -1,
            question: null, log: "", cancellable: true}, changes);
    }

    function ask(id, text) {
        view.task = state({question: {id: id, prompt: "?", text: text}});
    }

    // One per tick: the view moves the focus after the new state is in place.
    property var steps: [
        () => { window.requestActivate(); ask(1, lines); },
        () => {
            const area = find(view, "reviewTextArea");
            seen.yesno = focused();
            keys.keyClick(Qt.Key_Backtab);
            keys.keyClick(Qt.Key_Backtab);
            seen.tabbed = focused();
            keys.keyClick(Qt.Key_End);
            seen.end = atEnd(area);
            keys.keyClick(Qt.Key_PageUp);
            seen.pageUp = area.contentY > 0 && !atEnd(area);
            keys.keyClick(Qt.Key_Home);
            seen.home = area.contentY === 0;
            keys.keyClick(Qt.Key_Down);
            seen.down = area.contentY > 0;
            keys.keyClick(Qt.Key_Escape);
        },
        () => ask(2, lines),
        () => { seen.rewound = find(view, "reviewTextArea").contentY === 0; view.task = state({}); },
        () => { seen.working = focused(); keys.keyClick(Qt.Key_Escape); view.task = state({cancellable: false}); },
        () => { keys.keyClick(Qt.Key_Escape); view.task = state({log: lines}); find(view, "detailsButton").clicked(); },
        () => {
            const area = find(view, "detailsLogArea");
            seen.follows = atEnd(area);
            area.moveTo(0);
            view.task = state({log: lines + "more"});
        },
        () => {
            const area = find(view, "detailsLogArea");
            seen.stays = area.contentY === 0;
            area.moveTo(area.contentHeight);
            view.task = state({log: lines + "more\\nand more"});
        },
        () => {
            seen.followsAgain = atEnd(find(view, "detailsLogArea"));
            view.task = state({phase: "done", cancellable: false});
        },
        () => { seen.ended = focused(); keys.keyClick(Qt.Key_Escape); Theme.textScale = 150; },
        () => {
            seen.heights = [find(view, "reviewText").height, find(view, "detailsLog").height];
            console.info("RESULT " + JSON.stringify({seen: seen, sent: sent}));
            Qt.quit();
        }
    ]

    Window {
        id: window
        visible: true
        width: 600
        height: 500

        TaskView {
            id: view
            objectName: "view"
            width: 600
            height: 500
            onAnswered: (id, value) => root.sent.push([id, value])
            onCancelRequested: root.sent.push("cancel")
            onCloseRequested: root.sent.push("close")
        }
    }

    Timer {
        interval: 100
        running: true
        repeat: true
        onTriggered: root.steps[root.step++]()
    }
}
'''


MOTION_FIXTURE = '''
import QtQuick
import Quickshell
import qs.core

ShellRoot {
    id: root
    property var seen: []
    property int step: 0

    function find(item, name) {
        if (item.objectName === name)
            return item;
        for (const child of item.children) {
            const found = find(child, name);
            if (found)
                return found;
        }
        return null;
    }

    function look() {
        const fill = find(view, "progressFill");
        seen.push({x: fill.x, shown: fill.visible});
    }

    function ask(question) {
        view.task = {title: "Title", phase: "running", status: "Working", percent: -1,
            question: question, log: "", cancellable: true};
    }

    // The bar gets its width after it exists, as in the real window.
    property var steps: [
        () => { ask(null); view.width = 600; },
        () => look(),
        () => { look(); ask({id: 1, prompt: "Continue?", text: ""}); },
        () => { look(); ask(null); },
        () => { look(); console.info("RESULT " + JSON.stringify(seen)); Qt.quit(); }
    ]

    Window {
        visible: true
        width: 600
        height: 500

        TaskView {
            id: view
            height: 500
        }
    }

    Timer {
        interval: 100
        running: true
        repeat: true
        onTriggered: root.steps[root.step++]()
    }
}
'''


def environment(directory):
    env = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QPA_PLATFORMTHEME": "generic",
           "QT_QUICK_BACKEND": "software", "QT_LOGGING_RULES": "qml.debug=true",
           "XDG_RUNTIME_DIR": directory, "XDG_CACHE_HOME": directory,
           "XDG_CONFIG_HOME": directory, "XDG_STATE_HOME": directory}
    env.pop("WAYLAND_DISPLAY", None)
    return env


PACKAGE_WINDOW_FIXTURE = '''
import QtQuick
import Quickshell
import qs.core

ShellRoot {
    id: root
    property int step: 0
    property int finished: 0
    property var seen: ({})

    PackageWindow { id: catalog }
    Connections {
        target: catalog.testMaintenance
        function onLaunchFinished() { root.finished++; }
    }

    Timer {
        interval: 30
        running: true
        repeat: true
        onTriggered: {
            const service = catalog.testMaintenance;
            const idle = !service.launching && !catalog.loading;
            if (root.step === 0) {
                catalog.openRemoval("remove-user-packages", Quickshell.screens[0], {foot: true});
                root.step = 1;
            } else if (root.step === 1 && idle && catalog.entries.length === 2) {
                catalog.toggle("a");
                catalog.install();
                root.step = 2;
            } else if (root.step === 2 && root.finished >= 1 && idle && catalog.entries.length === 1) {
                // The list was read again on its own once the removal ended.
                catalog.toggle("a");
                catalog.toggle("b");
                service.refresh();
                root.step = 3;
            } else if (root.step === 3 && idle && catalog.entries.length === 1) {
                root.seen.kept = catalog.selectedRefs;
                catalog.install();
                root.step = 4;
            } else if (root.step === 4 && root.finished >= 2 && idle) {
                catalog.openList("install-web-apps", Quickshell.screens[0], {foot: true});
                // A late answer of the file selector is not for this list.
                catalog.pickExecutable();
                catalog.testDialog.selectedFile = "@PROGRAM@";
                catalog.testDialog.accepted();
                catalog.pickExecutable();
                catalog.testDialog.rejected();
                root.seen.stale = [catalog.visible, service.launching, catalog.message];
                // An answered selector is destroyed.
                root.seen.destroyed = catalog.testDialog === null;
                catalog.testSearch.text = "My app";
                catalog.testAddress.text = "https://example.com/a b";
                catalog.install();
                root.seen.refused = catalog.message;
                root.seen.launched = service.launching;
                catalog.testAddress.text = "https://example.com/a";
                root.seen.cleared = catalog.message;
                catalog.install();
                root.step = 5;
            } else if (root.step === 5 && root.finished >= 3 && idle) {
                root.seen.fields = [catalog.testSearch.text, catalog.testAddress.text];
                catalog.openList("run-exe", Quickshell.screens[0], {foot: true});
                catalog.testUrl = "https://example.com/a.exe";
                catalog.testDialog.accepted();
                root.seen.remote = [catalog.message, catalog.visible];
                // The dialog drops a file that is not there: the handler is given this address instead.
                catalog.message = "";
                catalog.testUrl = "file:///x/%FF.exe";
                catalog.pickExecutable();
                catalog.testDialog.accepted();
                root.seen.undecodable = [catalog.message, catalog.visible];
                catalog.testUrl = "";
                catalog.pickExecutable();
                catalog.testDialog.selectedFile = "@PROGRAM@";
                catalog.testDialog.accepted();
                root.step = 6;
            } else if (root.step === 6 && root.finished >= 4 && idle) {
                // Accepted without a choice: the previous one is not kept, nothing is launched again.
                catalog.openList("run-exe", Quickshell.screens[0], {foot: true});
                catalog.testDialog.accepted();
                root.seen.unchanged = [catalog.message, catalog.visible, service.launching];
                // The same program, picked again, does run.
                catalog.pickExecutable();
                catalog.testDialog.selectedFile = "@PROGRAM@";
                catalog.testDialog.accepted();
                root.step = 7;
            } else if (root.step === 7 && root.finished >= 5) {
                root.step = 8;
                root.seen.closed = !catalog.visible;
                console.info("RESULT " + JSON.stringify(root.seen));
                Qt.quit();
            }
        }
    }
}
'''


@unittest.skipUnless(QS, "quickshell is not installed")
class TaskWindowTest(unittest.TestCase):
    def run_quickshell(self, path, env):
        try:
            result = run_in_group([QS, "-p", str(path), "--no-color"], env=env, timeout=30)
        except subprocess.TimeoutExpired as error:
            self.fail(str(error.stderr)[-2500:])
        output = result.stdout + result.stderr
        self.assertEqual(result.returncode, 0, output[-2500:])
        for error in ("ReferenceError", "TypeError", "Binding loop", "Unable to assign"):
            self.assertNotIn(error, output)
        return output

    def run_fixture(self, fixture):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "shell"
            root.mkdir()
            (root.parent / "themes").symlink_to(ROOT / "themes", target_is_directory=True)
            for name in ("core", "ui", "modules"):
                (root / name).symlink_to(ROOT / "shell" / name, target_is_directory=True)
            (root / "shell.qml").write_text(fixture, encoding="utf-8")
            output = self.run_quickshell(root / "shell.qml", environment(directory))
        line = next((line for line in output.splitlines() if "RESULT " in line), None)
        self.assertIsNotNone(line, output[-2500:])
        return json.loads(line.split("RESULT ", 1)[1])

    def test_the_package_window_sends_only_what_is_still_picked(self):
        def patch_source(path, old, new):
            source = path.read_text(encoding="utf-8")
            self.assertIn(old, source)
            path.write_text(source.replace(old, new, 1), encoding="utf-8")

        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            root = base / "shell"
            root.mkdir()
            for name in ("i18n", "themes"):
                (base / name).symlink_to(ROOT / name, target_is_directory=True)
            (root / "ui").symlink_to(ROOT / "shell/ui", target_is_directory=True)
            for name in ("core", "modules"):
                shutil.copytree(ROOT / "shell" / name, root / name,
                                ignore=shutil.ignore_patterns("__pycache__"))

            # Stands for the engine: "a" is gone from the second reading on.
            reads = base / "reads"
            (root / "modules/startmenu/maintenance.py").write_text(
                "import json, sys\nfrom pathlib import Path\n"
                f"reads = Path({str(reads)!r})\n"
                "if sys.argv[1] == 'probe':\n"
                "    print(json.dumps({'foot': True}))\n"
                "else:\n"
                "    rows = [{'ref': 'b', 'name': 'B'}]\n"
                "    if not reads.exists():\n"
                "        rows.insert(0, {'ref': 'a', 'name': 'A'})\n"
                "    reads.touch()\n"
                "    print(json.dumps(rows))\n",
                encoding="utf-8")

            # Stands for systemd: records the action, the value and whether it is waited for, and runs
            # nothing. A waited unit is announced and lasts a moment.
            sent = base / "sent"
            launcher = base / "systemd-run"
            launcher.write_text(
                "#!/usr/bin/python3\nimport json, sys, time\n"
                f"with open({str(sent)!r}, 'a') as log:\n"
                "    log.write(json.dumps([*sys.argv[-2:], '--wait' in sys.argv]) + '\\n')\n"
                "if '--wait' in sys.argv:\n"
                "    print('Running as unit: run-u1.service', file=sys.stderr, flush=True)\n"
                "    time.sleep(0.5)\n",
                encoding="utf-8")
            launcher.chmod(0o700)

            patch_source(root / "core/MaintenanceService.qml", '"/usr/bin/systemd-run"', json.dumps(str(launcher)))
            window = root / "core/PackageWindow.qml"
            patch_source(window, "    id: window\n",
                         "    id: window\n"
                         "    property alias testSearch: search\n"
                         "    property alias testAddress: address\n"
                         "    property alias testMaintenance: maintenance\n"
                         "    property alias testDialog: executableDialog.item\n"
                         "    property string testUrl\n")
            patch_source(window, "const url = String(selectedFile);",
                         "const url = window.testUrl || String(selectedFile);")
            # The file is given to the dialog, which is never shown.
            patch_source(window, "        executableDialog.item.open();\n", "")
            # No applications are listed for their icons.
            patch_source(window, "active: window.visible", "active: false")

            program = base / "a.exe"
            program.touch()
            (root / "shell.qml").write_text(
                PACKAGE_WINDOW_FIXTURE.replace("@PROGRAM@", program.as_uri()), encoding="utf-8")
            output = self.run_quickshell(root / "shell.qml", environment(directory))
            line = next((line for line in output.splitlines() if "RESULT " in line), None)
            self.assertIsNotNone(line, output[-2500:])
            values = [json.loads(entry) for entry in sent.read_text(encoding="utf-8").splitlines()]

        self.assertEqual(json.loads(line.split("RESULT ", 1)[1]), {
            "kept": ["b"], "stale": [True, False, ""], "destroyed": True, "refused":"startmenu.web_app_url_invalid", "launched": False, "cleared": "",
            "fields": ["My app", "https://example.com/a"], "remote": ["startmenu.exe_path_invalid", True],
            "undecodable": ["startmenu.exe_path_invalid", True],
            "unchanged": ["startmenu.exe_path_invalid", True, False], "closed": True,
        })
        self.assertEqual(values, [
            ["remove-user-packages", "a", True],
            ["remove-user-packages", "b", True],
            ["install-web-apps", "https://example.com/a My app", False],
            ["run-exe", str(program), False],
            ["run-exe", str(program), False],
        ])

    def test_the_keyboard_answers_reads_and_leaves_the_window(self):
        result = self.run_fixture(KEYS_FIXTURE)
        self.assertEqual(result["seen"], {
            "yesno": "noButton", "tabbed": "reviewTextArea", "end": True, "pageUp": True, "home": True,
            "down": True, "rewound": True, "working": "view", "follows": True, "stays": True,
            "followsAgain": True, "ended": "closeButton", "heights": [210, 252],
        })
        self.assertEqual(result["sent"], [[1, False], "cancel", "close"])

    def test_bar_question_details_and_buttons(self):
        result = self.run_fixture(FIXTURE)
        common = {"alert": True, "details": False, "log": False, "review": False, "status": "Working", "fill": 25,
                  "said": "", "failed": False, "yes": False, "cancel": True, "close": False}
        self.assertEqual(result["states"], [
            common,
            {**common, "review": True, "status": "Continue?", "yes": True, "cancel": False},
            {**common, "review": True, "status": "Update?", "yes": True, "cancel": False},
            {**common, "details": True, "log": True, "said": "25 %", "cancel": False},
            {**common, "details": True, "log": False, "status": "It failed.", "fill": 100, "failed": True,
             "cancel": False, "close": True},
            {**common, "details": True, "log": False, "status": "Done.", "fill": 100, "said": "100 %",
             "cancel": False, "close": True},
        ])
        self.assertEqual(result["sent"], [[1, True], [1, False], "cancel", "close"])

    def test_the_bar_moves_from_the_start_and_stops_while_a_question_waits(self):
        seen = self.run_fixture(MOTION_FIXTURE)
        self.assertGreater(seen[1]["x"], seen[0]["x"] + 10)
        self.assertEqual([look["shown"] for look in seen], [True, True, False, True])

    def test_the_window_process_reports_ready_and_quits_when_cancelled_work_is_closed(self):
        with tempfile.TemporaryDirectory() as directory:
            task = task_progress.create("Title", directory)
            task_progress.update(task, phase="done", status="Done.")
            env = {**environment(directory), task_progress.TASK_ENV: str(task),
                   "SWAYSHELL_TASK_PREVIEW": "close"}
            self.run_quickshell(ROOT / "shell/task.qml", env)
            self.assertTrue((task / "ready").is_file())


# Added to a copy of the window: what it looks like once the runtime file of the shell is applied.
LOOK_PROBE = """
    Timer {
        interval: 500
        running: true
        onTriggered: {
            console.info("RESULT " + JSON.stringify({
                framed: root.framed, frame: frame.visible, radius: frame.radius, inset: scroll.x,
                clear: Qt.colorEqual(window.color, Theme.clear), base: Qt.colorEqual(window.color, Theme.base),
                fill: Qt.colorEqual(frame.color, Theme.panelBackground), glass: frame.color.a < 1,
                light: Theme.light, language: I18n.language
            }));
            Qt.quit();
        }
    }
"""

# A question and its details, both long and open: what the window has to scroll.
FIT_PROBE = """
    Timer {
        interval: 500
        running: true
        onTriggered: {
            root.task = {title: "Title", phase: "running", status: "Working", percent: -1,
                question: {id: 1, prompt: "Continue?", text: "line\\n".repeat(80)},
                log: "line\\n".repeat(80), cancellable: true};
            view.details = true;
            report.start();
        }
    }
    Timer {
        id: report
        interval: 300
        onTriggered: {
            console.info("RESULT " + JSON.stringify({content: scroll.contentHeight, room: scroll.height}));
            Qt.quit();
        }
    }
"""

# The shell resolves another theme while the window is open: its runtime file is replaced.
CHANGE_PROBE = """
    FileView {
        id: nextLook
        path: Quickshell.env("XDG_STATE_HOME") + "/swayshell/resolved.json"
        preload: false
        atomicWrites: true
        blockWrites: true
    }
    Timer {
        interval: 500
        running: true
        onTriggered: {
            nextLook.setText(Quickshell.env("SWAYSHELL_TEST_NEXT"));
            report.start();
        }
    }
    Timer {
        id: report
        interval: 1000
        onTriggered: {
            console.info("RESULT " + JSON.stringify({
                framed: root.framed, radius: frame.radius, glass: frame.color.a < 1}));
            Qt.quit();
        }
    }
"""

# Another window takes the focus, then the theme changes to a rounded one and back to a square one. The
# commands for Sway are kept instead of sent.
BORDER_PROBE = """
    property var sent: []
    Window {
        id: other
        width: 10
        height: 10
        visible: true
    }
    FileView {
        id: nextLook
        path: Quickshell.env("XDG_STATE_HOME") + "/swayshell/resolved.json"
        preload: false
        atomicWrites: true
        blockWrites: true
    }
    Timer {
        interval: 300
        running: true
        onTriggered: other.requestActivate()
    }
    Timer {
        interval: 800
        running: true
        onTriggered: nextLook.setText(Quickshell.env("SWAYSHELL_TEST_NEXT"))
    }
    Timer {
        interval: 1800
        running: true
        onTriggered: nextLook.setText(Quickshell.env("SWAYSHELL_TEST_BACK"))
    }
    Timer {
        interval: 2800
        running: true
        onTriggered: {
            const own = "[pid=" + Quickshell.processId + "] ";
            console.info("RESULT " + JSON.stringify({active: scroll.Window.active,
                sent: root.sent.map(command => command.replace(own, ""))}));
            Qt.quit();
        }
    }
"""


@unittest.skipUnless(QS, "quickshell is not installed")
class TaskWindowLookTest(unittest.TestCase):
    def runtime(self, theme, mode="dark"):
        palette = json.loads((ROOT / "themes" / f"{theme}.json").read_text(encoding="utf-8"))
        return json.dumps({
            "version": 1, "revision": "test", "theme": palette, "themeSource": "builtin",
            "themeName": theme, "lang": "en", "layout": {}, "modules": {},
            "bar": {"position": "top", "height": 26, "margin": 0, "panelMode": mode,
                    "background": {"mode": "auto", "color": "auto", "transparency": "auto"}},
        })

    def look(self, theme, *, mode="dark", probe=LOOK_PROBE, then=None, border=None):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            shell = base / "shell"
            shell.mkdir()
            for name in ("i18n", "themes"):
                (base / name).symlink_to(ROOT / name, target_is_directory=True)
            for name in ("core", "ui"):
                (shell / name).symlink_to(ROOT / "shell" / name, target_is_directory=True)
            qml = (ROOT / "shell/task.qml").read_text(encoding="utf-8")
            if border:
                # Stands for swaymsg: a tree with the window of the caller, its parent process.
                swaymsg = base / "swaymsg"
                swaymsg.write_text(
                    "#!/bin/sh\nprintf '{\"floating_nodes\":[{\"pid\":%s,\"border\":\"" + border[0]
                    + f"\",\"current_border_width\":{border[1]}}}]}}' \"$PPID\"\n", encoding="utf-8")
                swaymsg.chmod(0o700)
                qml = qml.replace("/usr/bin/swaymsg", str(swaymsg)).replace("SwayIpc.dispatch(", "root.sent.push(")
            (shell / "task.qml").write_text(qml.rstrip().removesuffix("}") + probe + "}\n",
                                            encoding="utf-8")
            (base / "swayshell").mkdir()
            (base / "swayshell/resolved.json").write_text(self.runtime(theme, mode), encoding="utf-8")
            env = {**environment(directory),
                   task_progress.TASK_ENV: str(task_progress.create("Title", directory))}
            env.pop("SWAYSOCK", None)
            env.pop("I3SOCK", None)
            if then:
                env["SWAYSHELL_TEST_NEXT"] = self.runtime(then)
            if border:
                env["SWAYSHELL_TEST_BACK"] = self.runtime("retro-terminal")
            result = run_in_group([QS, "-p", str(shell / "task.qml"), "--no-color"], env=env, timeout=30)
        output = result.stdout + result.stderr
        for error in ("ReferenceError", "TypeError", "Binding loop", "Unable to assign"):
            self.assertNotIn(error, output)
        line = next((line for line in output.splitlines() if "RESULT " in line), None)
        self.assertIsNotNone(line, output[-2500:])
        return json.loads(line.split("RESULT ", 1)[1])

    def test_the_retro_theme_keeps_the_square_window(self):
        seen = self.look("retro-terminal")
        self.assertEqual(
            {key: seen[key] for key in ("framed", "frame", "radius", "inset", "base", "language")},
            {"framed": False, "frame": False, "radius": 0, "inset": 0, "base": True, "language": "en"})

    def test_the_other_themes_draw_their_own_rounded_frame(self):
        for theme, radius in (("cielo", 8), ("eleven", 8), ("crystalshell", 16)):
            with self.subTest(theme=theme):
                seen = self.look(theme)
                self.assertEqual(
                    {key: seen[key] for key in ("framed", "frame", "radius", "inset", "clear", "fill")},
                    {"framed": True, "frame": True, "radius": radius, "inset": radius / 2, "clear": True,
                     "fill": True})

    def test_the_window_takes_the_panel_mode_and_the_glass_of_the_theme(self):
        self.assertTrue(self.look("cielo", mode="light")["light"])
        self.assertTrue(self.look("crystalshell")["glass"])
        self.assertFalse(self.look("cielo")["glass"])

    def test_only_the_boxes_scroll_with_a_question_and_its_details_open(self):
        for theme in ("retro-terminal", "cielo", "eleven", "crystalshell"):
            with self.subTest(theme=theme):
                seen = self.look(theme, probe=FIT_PROBE)
                self.assertLessEqual(seen["content"], seen["room"])
                # Both boxes are open: without them the content is far shorter.
                self.assertGreater(seen["content"], 300)

    def test_an_open_window_follows_a_change_of_theme(self):
        self.assertEqual(self.look("retro-terminal", probe=CHANGE_PROBE, then="crystalshell"),
                         {"framed": True, "radius": 16, "glass": True})
        self.assertEqual(self.look("crystalshell", probe=CHANGE_PROBE, then="retro-terminal"),
                         {"framed": False, "radius": 0, "glass": False})

    def test_the_border_follows_the_theme_without_focus_and_comes_back_as_it_was(self):
        for opened in ("retro-terminal", "cielo"):
            for border, restored in ((("pixel", 3), "border pixel 3"), (("none", 0), "border none")):
                with self.subTest(opened=opened, border=border):
                    seen = self.look(opened, probe=BORDER_PROBE, then="cielo", border=border)
                    self.assertEqual(seen, {"active": False, "sent": ["border none", restored]})


class TaskWiringTest(unittest.TestCase):
    def test_the_polkit_prompt_follows_the_look_of_the_shell(self):
        qml = (ROOT / "shell/core/PolkitPromptWindow.qml").read_text(encoding="utf-8")
        self.assertIn("ResolvedLook { live: true }", qml)

    def test_the_window_tests_only_enable_qml_debug_logging(self):
        # "*.debug=true" floods the output and the RESULT line is sometimes lost.
        self.assertEqual(environment("/nonexistent")["QT_LOGGING_RULES"], "qml.debug=true")

    def test_the_window_is_a_separate_process_without_hot_reload(self):
        qml = (ROOT / "shell/task.qml").read_text(encoding="utf-8")
        self.assertIn("settings.watchFiles: false", qml)

    def test_the_window_announces_each_new_sentence_to_screen_readers(self):
        qml = (ROOT / "shell/core/TaskView.qml").read_text(encoding="utf-8")
        self.assertIn("status.Accessible.announce(status.text)", qml)

    def test_the_window_is_named_after_its_task(self):
        qml = (ROOT / "shell/task.qml").read_text(encoding="utf-8")
        self.assertIn('title: root.task.title || ""', qml)

    def test_the_window_has_a_scroll_bar_and_follows_the_focus(self):
        qml = (ROOT / "shell/task.qml").read_text(encoding="utf-8")
        self.assertIn("ScrollBar.vertical: ThemedScrollBar", qml)
        self.assertIn("onFocusedItemChanged: reveal(focusedItem)", qml)

    def test_the_menu_sends_only_declared_actions_to_the_runner(self):
        qml = (ROOT / "shell/core/MaintenanceService.qml").read_text(encoding="utf-8")
        self.assertIn('(data.window_actions || []).includes(action)', qml)
        self.assertIn('(data.window_cleanup || []).includes(action)', qml)

    def test_the_menu_data_lists_the_actions_the_window_can_take(self):
        import maintenance

        everything = ["add-flathub", "shell-rollback", "shell-update", "shell-update-main"]
        installs = [action for action, (component, _) in maintenance.WINDOW_ACTIONS.items() if component is None]
        for action in ("install-package", "install-ai", "remove-game", "remove-windows-vm"):
            self.assertIn(action, installs)
        with patch.object(maintenance.exe_thumbnail, "registered", lambda: True):
            with patch.object(maintenance, "component_available", lambda name: name == "flatpak"):
                self.assertEqual(maintenance.window_actions(), sorted(["add-flathub", *installs]))
            with patch.object(maintenance, "component_available", lambda _name: True):
                self.assertEqual(maintenance.window_actions(), sorted([*everything, *installs]))

    def test_icon_tools_are_only_needed_with_exe_thumbnails_on(self):
        import maintenance

        for registered in (False, True):
            with self.subTest(registered=registered), \
                    patch.object(maintenance.exe_thumbnail, "registered", lambda value=registered: value), \
                    patch.object(maintenance, "component_available", lambda name: name == "flatpak"):
                self.assertEqual("shell-update" in maintenance.window_actions(), not registered)
                self.assertEqual(task_runner.component_ready(maintenance, "icoutils"), not registered)

    def test_the_menu_documentation_describes_the_progress_window(self):
        import maintenance

        document = (ROOT / "docs/STARTMENU.md").read_text(encoding="utf-8")
        section = " ".join(document.split("\n## Actualizar\n", 1)[1].split("\n## ", 1)[0].split())
        self.assertIn("**Actualizar swayshell** abre la ventana de progreso", section)
        with using_language("es"):
            labels = [t(title) for _component, title in maintenance.WINDOW_ACTIONS.values()]
            labels.append(t("startmenu.cleanup"))
        closing = section[section.index("Elige la acción en el menú."):]
        for label in [*labels, "ventana de progreso", "Detalles", "terminal flotante foot"]:
            self.assertIn(label, closing)


if __name__ == "__main__":
    unittest.main()
