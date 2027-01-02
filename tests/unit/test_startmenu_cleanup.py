import contextlib
import importlib.util
import io
import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tests.unit import profile_env  # noqa: F401 - throwaway profile

SPEC = importlib.util.spec_from_file_location("startmenu_cleanup", ROOT / "shell/modules/startmenu/cleanup.py")
cleanup = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = cleanup
SPEC.loader.exec_module(cleanup)


class LocalCleanupTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.cache = self.root / "cache"
        self.cache.mkdir()
        self.temp = self.root / "temp"
        self.temp.mkdir()
        self.settings = self.root / "state" / "cleanup.json"
        self.enterContext(patch.object(cleanup, "cache_root", return_value=self.cache))
        self.enterContext(patch.object(cleanup, "TEMP", self.temp))
        self.enterContext(patch.object(cleanup, "settings_path", return_value=self.settings))

    def cache_dir(self, name):
        path = self.cache / name
        path.mkdir()
        (path / "data").write_bytes(b"test" * 2048)
        return path

    def test_cleans_marked_cache_and_preserves_files_links_and_busy_folders(self):
        clean = self.cache_dir("selected")
        busy = self.cache_dir("busy")
        pipe = self.cache_dir("pipe")
        socket_dir = self.cache_dir("socket")
        new = self.cache_dir("new")
        loose = self.cache / "loose"
        loose.write_text("keep")
        external = self.root / "external"
        external.mkdir()
        (external / "data").write_text("keep")
        (self.cache / "alias").symlink_to(external, target_is_directory=True)
        (clean / "alias").symlink_to(external, target_is_directory=True)
        os.mkfifo(pipe / "fifo")
        (socket_dir / "socket").touch()
        socket_inode = (socket_dir / "socket").stat().st_ino
        real_stat = os.stat

        def stat_socket(path, *args, **kwargs):
            info = real_stat(path, *args, **kwargs)
            if path == "socket" and info.st_ino == socket_inode:
                return SimpleNamespace(st_dev=info.st_dev, st_mode=stat.S_IFSOCK | 0o600)
            return info

        with patch.object(cleanup.os, "stat", side_effect=stat_socket):
            for name in ("selected", "busy", "pipe", "socket"):
                cleanup.set_mark(name, True)
            targets = {str(busy / "data")}
            plan = cleanup.local_plan("cache", targets)
            self.assertEqual(set(plan.planned), {"selected"})
            self.assertEqual(plan.skipped, ["busy", "pipe", "socket"])
            with patch.object(cleanup, "open_targets", return_value=targets):
                result = cleanup.execute_local("cache", plan)
        self.assertFalse(clean.exists())
        self.assertGreater(result.freed, 0)
        self.assertEqual(result.skipped, ["busy", "pipe", "socket"])
        for path in (busy, pipe, socket_dir, loose, external / "data", self.cache / "alias", new):
            self.assertTrue(path.exists())
        self.assertNotIn("new", cleanup.read_marks())
        self.assertEqual(stat.S_IMODE(self.settings.stat().st_mode), 0o600)

    def test_never_descends_into_same_device_mount_or_follows_root_link(self):
        selected = self.cache_dir("selected")
        nested = selected / "mounted"
        nested.mkdir()
        (nested / "protected").write_text("keep")
        cleanup.set_mark("selected", True)
        real_mount_id = cleanup.mount_id

        def mount_id(descriptor):
            with os.scandir(descriptor) as entries:
                return -1 if any(entry.name == "protected" for entry in entries) else real_mount_id(descriptor)

        with patch.object(cleanup, "mount_id", side_effect=mount_id):
            plan = cleanup.local_plan("cache", set())
            self.assertFalse(plan.planned)
            self.assertEqual(plan.skipped, ["selected"])
        alias = self.root / "alias"
        alias.symlink_to(self.cache, target_is_directory=True)
        with patch.object(cleanup, "cache_root", return_value=alias), self.assertRaises(OSError):
            cleanup.local_plan("cache", set())
        self.assertEqual((nested / "protected").read_text(), "keep")

    def test_new_process_new_file_and_replaced_inode_stop_deletion(self):
        busy = self.cache_dir("busy")
        changed = self.cache_dir("changed")
        replaced = self.cache_dir("replaced")
        for folder in (busy, changed, replaced):
            cleanup.set_mark(folder.name, True)
        plan = cleanup.local_plan("cache", set())
        busy_file = busy / "data"
        (changed / "new").write_text("keep")
        replaced.rename(self.cache / "previous")
        self.cache_dir("replaced")
        with patch.object(cleanup, "open_targets", return_value={str(busy_file)}):
            result = cleanup.execute_local("cache", plan)
        self.assertEqual(result.skipped, ["busy", "changed", "replaced"])
        self.assertEqual(result.freed, 0)
        self.assertTrue(busy_file.is_file())
        self.assertTrue((changed / "new").is_file())
        self.assertTrue((replaced / "data").is_file())

    def test_temp_cutoff_includes_metadata_and_protects_nested_locks_and_links(self):
        (self.temp / "fresh").write_text("keep")
        old = self.temp / "old"
        old.write_text("clean")
        lock = self.temp / ".X0-lock"
        lock.write_text("keep")
        nested = self.temp / "working"
        nested.mkdir()
        (nested / "inner.lock").write_text("keep")
        alias = self.temp / "alias"
        alias.symlink_to(self.root)
        os.link(old, self.temp / "hardlink")
        now = max(path.stat().st_ctime for path in self.temp.iterdir()) + cleanup.DAY + 2
        recent = cleanup.local_plan("tmp", set(), now=now - cleanup.DAY - 3)
        old_plan = cleanup.local_plan("tmp", set(), now=now)
        self.assertFalse(recent.planned)
        self.assertEqual(set(old_plan.planned), {"fresh"})
        self.assertEqual(set(old_plan.skipped), {"hardlink", "old", "working"})
        self.assertTrue(lock.is_file())
        self.assertTrue(alias.is_symlink())

    def test_privileged_session_processes_do_not_block_cache_cleanup(self):
        cache = self.cache_dir("selected")
        cleanup.set_mark("selected", True)
        proc = self.root / "proc"
        (proc / "self").mkdir(parents=True)
        (proc / "self/mountinfo").write_text("1 0 0:1 / / rw - tmpfs tmpfs rw\n")
        uid = os.getuid()
        for pid, comm, uids in ((100, "sway", (uid,) * 4), (101, "fusermount3", (uid, 0, 0, 0))):
            base = proc / str(pid)
            base.mkdir()
            (base / "comm").write_text(comm + "\n")
            (base / "status").write_text("Uid:\t" + "\t".join(map(str, uids)) + "\n")
        real_open_targets = cleanup.open_targets
        with (patch.object(cleanup, "open_targets", side_effect=lambda _proc: real_open_targets(proc)),
              patch.object(cleanup, "process_paths", side_effect=PermissionError),
              patch.object(cleanup, "available", return_value=False),
              patch.object(cleanup.task_progress, "active", return_value=self.root),
              patch.object(cleanup.task_progress, "ask", return_value=True),
              patch.object(cleanup.task_progress, "note"), contextlib.redirect_stdout(io.StringIO())):
            self.assertEqual(cleanup.terminal("cache"), 0)
        self.assertFalse(cache.exists())

    def test_cache_with_hard_links_is_cleaned_without_touching_other_names(self):
        first = self.cache_dir("first")
        second = self.cache_dir("second")
        outside = self.root / "environment"
        os.link(first / "data", outside)
        os.link(first / "data", first / "twin")
        os.link(first / "data", second / "shared")
        for folder in (first, second):
            cleanup.set_mark(folder.name, True)
        plan = cleanup.local_plan("cache", set())
        self.assertEqual(set(plan.planned), {"first", "second"})
        with patch.object(cleanup, "open_targets", return_value=set()):
            result = cleanup.execute_local("cache", plan)
        self.assertEqual(result.skipped, [])
        self.assertEqual(result.freed, plan.size)
        self.assertFalse(first.exists())
        self.assertFalse(second.exists())
        self.assertEqual(outside.read_bytes(), b"test" * 2048)

    def test_changed_hard_linked_file_still_stops_deletion(self):
        selected = self.cache_dir("selected")
        outside = self.root / "environment"
        os.link(selected / "data", outside)
        cleanup.set_mark("selected", True)
        plan = cleanup.local_plan("cache", set())
        os.utime(outside, (1, 1))
        with patch.object(cleanup, "open_targets", return_value=set()):
            result = cleanup.execute_local("cache", plan)
        self.assertEqual(result.skipped, ["selected"])
        self.assertTrue((selected / "data").is_file())

    def test_marks_reject_paths_links_and_control_characters(self):
        for name in ("../outside", "..", "/absolute", "line\nbreak", "\x1b[31m", "look\u202elater"):
            with self.subTest(name=name), self.assertRaises(cleanup.CleanupError):
                cleanup.set_mark(name, True)
        (self.cache / "symlink").symlink_to(self.root, target_is_directory=True)
        with self.assertRaises(cleanup.CleanupError):
            cleanup.set_mark("symlink", True)

    def test_settings_link_cannot_redirect_a_write_or_supply_marks(self):
        cache = self.cache_dir("selected")
        external = self.root / "external.json"
        external.write_text('["unselected"]')
        self.settings.parent.mkdir()
        self.settings.symlink_to(external)
        self.assertEqual(cleanup.read_marks(), set())
        self.assertEqual(cleanup.set_mark(cache.name, True), {cache.name})
        self.assertEqual(external.read_text(), '["unselected"]')
        self.assertFalse(self.settings.is_symlink())


class ProcessTests(unittest.TestCase):
    def setUp(self):
        self.proc = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.target = self.proc / "target"
        (self.proc / "self").mkdir()
        (self.proc / "self/mountinfo").write_text(
            f"1 0 0:1 / {self.target}/data/mount\\040point rw - tmpfs tmpfs rw\n")

    def process(self, pid, uid):
        base = self.proc / str(pid)
        (base / "fd").mkdir(parents=True)
        (base / "status").write_text(f"Uid:\t{uid}\t{uid}\t{uid}\t{uid}\n")
        (base / "maps").write_text(f"0-1 r-xp 0 00:00 32 {self.target}/mapped/target (deleted)\n")
        (base / "exe").symlink_to(self.target / "executable/file")
        (base / "cwd").symlink_to(self.target / "working")
        (base / "fd/3").symlink_to(self.target / "open/file")
        return base

    def test_tracks_user_descriptors_executable_cwd_mappings_and_mounts(self):
        self.process(100, os.getuid())
        other = self.process(101, os.getuid() + 1)
        (other / "fd/4").symlink_to(self.target / "other/file")
        targets = cleanup.open_targets(self.proc)
        for name in ("open", "executable", "working", "mapped", "data", "data/mount point"):
            with self.subTest(name=name):
                self.assertTrue(cleanup.in_use(self.target / name, targets))
        self.assertFalse(cleanup.in_use(self.target / "other", targets))
        self.assertFalse(cleanup.in_use(self.target / "work", targets))

    def test_unreadable_user_process_blocks_everything_except_verified_session_manager(self):
        base = self.process(100, os.getuid())
        with patch.object(cleanup, "process_paths", side_effect=PermissionError):
            self.assertIsNone(cleanup.open_targets(self.proc))
            (base / "comm").write_text("systemd\n")
            self.assertIsNone(cleanup.open_targets(self.proc))
            (base / "exe").unlink()
            (base / "exe").symlink_to("/usr/lib/systemd/systemd")
            self.assertIsNotNone(cleanup.open_targets(self.proc))

    def test_unreadable_helpers_are_only_accepted_by_name_and_uid(self):
        uid = os.getuid()
        user, setuid = (uid,) * 4, (uid, 0, 0, 0)
        base = self.process(100, uid)
        other = (uid, uid + 1, uid, uid)
        cases = (("sway", user, True), ("fusermount3", setuid, True), ("sway", setuid, False),
                 ("ssh-agent", user, True), ("gnome-keyring-d", user, True),
                 ("ssh-agent", other, False), ("gnome-keyring-d", other, False),
                 ("fusermount3", user, False), ("editor", user, False))
        with patch.object(cleanup, "process_paths", side_effect=PermissionError):
            for comm, uids, accepted in cases:
                with self.subTest(comm=comm, uids=uids):
                    (base / "comm").write_text(comm + "\n")
                    (base / "status").write_text("Uid:\t" + "\t".join(map(str, uids)) + "\n")
                    self.assertEqual(cleanup.open_targets(self.proc) is not None, accepted)


class SystemCleanupTests(unittest.TestCase):
    def test_privileged_command_uses_transient_service_and_preserves_exit_status(self):
        plan = cleanup.SystemPlan((cleanup.PACMAN, "-Rns", "--", "unused"), {}, ("unused",))
        for code in (0, 126, 127):
            with self.subTest(code=code), patch.object(cleanup, "system_plan", return_value=plan), \
                    patch.object(cleanup.subprocess, "run") as run, \
                    patch.object(cleanup, "query", return_value=[]):
                run.return_value.returncode = code
                _, status = cleanup.execute_system("orphans", plan, "")
                self.assertEqual(status, code)
                self.assertEqual(run.call_args.args[0], (
                    cleanup.SYSTEMD_RUN, "--user", "--wait", "--pipe", "--quiet", "--collect",
                    "--expand-environment=no", "--service-type=exec", "--", cleanup.PKEXEC, *plan.command))
                self.assertNotIn("shell", run.call_args.kwargs)

    def test_arch_removal_only_uses_manager_names_and_checks_changes(self):
        with patch.object(cleanup, "available", return_value=True), patch.object(
                cleanup, "query", side_effect=[["orphan"], ["dependency", "orphan"], []]) as query:
            plan = cleanup.orphan_plan("arch")
        self.assertEqual(plan.names, ("dependency", "orphan"))
        self.assertEqual(plan.command, (cleanup.PACMAN, "-Rns", "--", "orphan"))
        self.assertEqual(query.call_args_list[1].args, (cleanup.PACMAN, "-Rs", "--print", "--print-format", "%n",
                                                        "--", "orphan"))
        changed = cleanup.SystemPlan((cleanup.PACMAN, "-Rns", "--", "different"), {}, ("different",))
        with patch.object(cleanup, "system_plan", return_value=changed), patch.object(cleanup.subprocess, "run") as run:
            with self.assertRaisesRegex(cleanup.CleanupError, "cleanup.changed"):
                cleanup.execute_system("orphans", plan, "arch")
            run.assert_not_called()
        with patch.object(cleanup, "available", return_value=True), patch.object(
                cleanup, "query", return_value=["--noconfirm"]), self.assertRaises(cleanup.CleanupError):
            cleanup.orphan_plan("arch")

    def test_fixed_commands_and_fedora_transaction_confirmation(self):
        with (patch.object(cleanup, "available", return_value=True),
              patch.object(cleanup, "query", side_effect=[["unused.x86_64"], [], []]),
              patch.object(cleanup, "category_files", return_value={})):
            plan = cleanup.orphan_plan("fedora")
            self.assertEqual(plan.command, (cleanup.DNF5, "--no-plugins", "--disable-repo=*",
                                            "--setopt=assumeyes=False", "--setopt=assumeno=False",
                                            "--setopt=defaultyes=False", "autoremove"))
            self.assertEqual(plan.names, ("unused.x86_64",))
            self.assertEqual(cleanup.package_cache_plan("fedora").command,
                             (cleanup.DNF5, "--no-plugins", "clean", "packages"))
            self.assertEqual(cleanup.package_cache_plan("arch").command, (cleanup.PACCACHE, "-rk3"))
            self.assertEqual(cleanup.core_plan().command, (cleanup.FIND, "-P", cleanup.COREDUMPS, "-xdev",
                             "-mindepth", "1", "-maxdepth", "1", "-type", "f", "-name", "core.*", "-links", "1", "-delete"))
            self.assertEqual(cleanup.journal_plan().command, (cleanup.JOURNALCTL, "--rotate", "--vacuum-size=50M"))

    def test_only_the_orphaned_version_of_a_multiversion_package_is_removed(self):
        # Two installed versions and only the old one orphaned; epoch and ~ ^ + occur in real versions.
        old, new = "1:6.1~rc1^git+2-1.fc45", "1:6.2-1.fc45"
        calls = []

        def query(*command, codes=(0,)):
            calls.append(command)
            if "repoquery" not in command:
                return []
            form = next(str(arg) for arg in command if str(arg).startswith("--queryformat=")).partition("=")[2]
            for tag, value in (("%{name}", "kernel-devel"), ("%{evr}", old), ("%{arch}", "x86_64")):
                form = form.replace(tag, value)
            return [form.removesuffix("\\n")]

        with patch.object(cleanup, "available", return_value=True), \
                patch.object(cleanup, "query", side_effect=query), \
                patch.object(cleanup.task_progress, "active", return_value=Path("/nonexistent")):
            plan = cleanup.orphan_plan("fedora")
        orphan = f"kernel-devel-{old}.x86_64"
        self.assertEqual(plan.names, (orphan,))
        self.assertEqual(plan.command[-3:], ("remove", "--", orphan))
        self.assertEqual(calls[-1], (cleanup.RPM, "-ql", "--", orphan))
        self.assertFalse(any(new in str(arg) for arg in plan.command))
        for unsafe in ("-y", "kernel devel", f"kernel-devel-{old}.x86_64 --assumeyes"):
            with self.subTest(unsafe=unsafe), self.assertRaises(cleanup.CleanupError):
                cleanup.package_names([unsafe])

    def test_window_orphan_removal_answers_the_manager_for_the_accepted_names(self):
        def query(*command, codes=(0,)):
            if "repoquery" in command:
                return ["unused.x86_64"]
            if "-Qdtq" in command:
                return ["orphan"]
            return ["dependency", "orphan"] if "--print" in command else []

        cases = (
            ("fedora", (cleanup.DNF5, "--no-plugins", "--disable-repo=*",
                        "--setopt=clean_requirements_on_remove=False", "--assumeyes", "remove", "--",
                        "unused.x86_64")),
            ("arch", (cleanup.PACMAN, "-Rns", "--noconfirm", "--", "orphan")),
        )
        for platform, command in cases:
            with self.subTest(platform=platform), \
                    patch.object(cleanup, "available", return_value=True), \
                    patch.object(cleanup, "query", side_effect=query), \
                    patch.object(cleanup, "distro", return_value=platform), \
                    patch.object(cleanup.task_progress, "active", return_value=Path("/nonexistent")), \
                    patch.object(cleanup.task_progress, "ask", return_value=True), \
                    patch.object(cleanup.task_progress, "note"), \
                    patch.object(cleanup.subprocess, "run") as run, \
                    contextlib.redirect_stdout(io.StringIO()):
                run.return_value.returncode = 0
                self.assertEqual(cleanup.terminal("orphans"), 0)
                self.assertEqual(run.call_args_list[0].args[0][-len(command) - 1:], (cleanup.PKEXEC, *command))

    def test_confirmation_and_result_are_localized_and_notification_is_plain(self):
        for language, expected in (("en", "Disk space freed"), ("es", "Espacio liberado")):
            with self.subTest(language=language), cleanup.using_language(language), contextlib.redirect_stdout(
                    io.StringIO()) as output, patch.object(cleanup, "available", return_value=True), patch.object(
                    cleanup.subprocess, "run") as run:
                cleanup.report(cleanup.Result(1024, ["<b>name</b>\x1b[31m", "a\\nb"], 0))
                self.assertIn(expected, output.getvalue())
                # stdout keeps the single backslash; notify-send gets it doubled.
                self.assertIn("a\\nb", output.getvalue())
                self.assertNotIn("a\\\\nb", output.getvalue())
                self.assertIn("a\\\\nb", run.call_args.args[0][-1])
                self.assertIn("1.0 KiB", output.getvalue())
                self.assertIn("2.", output.getvalue())
                argv = run.call_args.args[0]
                self.assertEqual(argv[:2], (cleanup.NOTIFY, "--"))
                self.assertIn("<b>name</b>", argv[-1])
                self.assertNotIn("&lt;", argv[-1])
                self.assertNotIn("\x1b", argv[-1])
        with patch.object(sys.stdin, "isatty", return_value=True), patch.object(sys.stdout, "isatty", return_value=True):
            with patch("builtins.input", return_value=""):
                self.assertFalse(cleanup.confirmed())
            with patch("builtins.input", return_value="sí"):
                self.assertTrue(cleanup.confirmed())
            # What was typed before the question is dropped before reading the answer.
            steps = []
            with patch.object(cleanup, "discard_typed_input", side_effect=lambda: steps.append("discard")), \
                    patch("builtins.input", side_effect=lambda _prompt: steps.append("ask") or "n"):
                self.assertFalse(cleanup.confirmed())
            self.assertEqual(steps, ["discard", "ask"])


if __name__ == "__main__":
    unittest.main()
