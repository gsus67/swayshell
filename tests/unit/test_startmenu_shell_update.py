import io
import os
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch


sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "lib"))
from swayshell import shell_update
from swayshell.i18n import using_language


@unittest.skipUnless(Path("/usr/bin/git").is_file(), "Git is required")
class ShellUpdateTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch("sys.stdin.isatty", return_value=True))
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.upstream = self.root / "upstream"
        self.clone = self.root / "installed checkout"
        self.git(self.root, "init", "-q", "-b", "main", "--", str(self.upstream))
        self.add_commit(self.upstream, "first", "initial checkout")
        self.git(self.root, "clone", "-q", "--", str(self.upstream), str(self.clone))
        self.git(self.clone, "remote", "set-url", "origin", shell_update.ORIGIN)
        self.original = self.git(self.clone, "rev-parse", "HEAD")
        self.cli = self.clone / "bin/swayshellctl"
        self.actions = self.root / "actions"
        self.calls = []
        real_run = subprocess.run

        def local_transport(args, **options):
            self.calls.append(args)
            if args[0] == "/usr/bin/git" and "fetch" in args:
                self.assertIn(shell_update.ORIGIN, args)
                self.assertEqual(options["env"]["GIT_ALLOW_PROTOCOL"], "https")
                self.assertEqual(options["env"]["GIT_CONFIG_NOSYSTEM"], "1")
                self.assertEqual(options["env"]["GIT_CONFIG_GLOBAL"], "/dev/null")
                self.assertIn("core.hooksPath=/dev/null", args)
                args = [str(self.upstream) if arg == shell_update.ORIGIN else arg for arg in args]
                options["env"] = {**options["env"], "GIT_ALLOW_PROTOCOL": "file"}
            return real_run(args, **options)

        self.enterContext(patch("swayshell.shell_update.subprocess.run", side_effect=local_transport))

    def git(self, checkout, *args):
        return subprocess.check_output(  # noqa: S603 - absolute Git with arguments from the test fixture
            ["/usr/bin/git", "-C", str(checkout), *args], text=True,
            env={**os.environ, "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null"},
        ).strip()

    def add_commit(self, checkout, name, message):
        (checkout / name).write_text(message)
        self.git(checkout, "add", "--", name)
        self.git(checkout, "-c", "user.name=Test", "-c", "user.email=test@example.invalid", "commit", "-qm", message)
        return self.git(checkout, "rev-parse", "HEAD")

    def newer_version(self):
        cli = self.upstream / "bin/swayshellctl"
        cli.parent.mkdir()
        cli.write_text(f"#!/usr/bin/python3\nimport sys\nwith open({str(self.actions)!r}, 'a') as out:\n"
                       "    out.write(sys.argv[1] + '\\n')\n")
        cli.chmod(0o700)
        self.git(self.upstream, "add", "--", "bin/swayshellctl")
        return self.add_commit(self.upstream, "new", "describe the change")

    def run_update(self, answer="n", *, language="en"):
        self.calls.clear()
        with using_language(language), patch("sys.stdout", new=io.StringIO()) as output, \
                patch("builtins.input", return_value=answer) as prompt:
            status = shell_update.update(self.clone)
        return status, output.getvalue(), prompt

    def test_preview_decline_then_fast_forward_and_restart(self):
        latest = self.newer_version()
        for answer, language, confirmation in (("n", "en", "[Y/n]"), ("", "es", "[S/n]")):
            with self.subTest(answer=answer):
                status, output, prompt = self.run_update(answer, language=language)
                self.assertEqual(status, 0, output)
                for part in (self.original, latest, "describe the change", shell_update.ORIGIN,
                             "merge --ff-only --no-overwrite-ignore --"):
                    self.assertIn(part, output)
                self.assertIn(confirmation, prompt.call_args.args[0])
                self.assertEqual(self.git(self.clone, "rev-parse", "HEAD"), latest if not answer else self.original)
                self.assertEqual(self.actions.exists(), not answer)
        self.assertEqual(self.actions.read_text(), "apply\nrestart\n")
        self.assertEqual([args[1:] for args in self.calls if args[0] == str(self.cli)], [["apply"], ["restart"]])

    def test_preview_shows_printable_subjects_and_diff_stat(self):
        self.add_commit(self.upstream, "changed", "test\x1b[31m\x07 red")
        status, output, _ = self.run_update()
        self.assertEqual(status, 0, output)
        self.assertIn("test[31m red", output)
        self.assertIn("changed", output)
        self.assertIn("1 file changed", output)
        self.assertTrue(all(char.isprintable() or char == "\n" for char in output))

    def test_git_missing_or_timed_out(self):
        with patch.object(shell_update, "GIT", str(self.root / "no-git")):
            self.assertFalse(shell_update.available(self.clone))
            status, output, prompt = self.run_update("y")
            self.assertEqual(status, 1, output)
            self.assertIn("Git checkout", output)
            prompt.assert_not_called()
        with patch.object(subprocess, "run", side_effect=subprocess.TimeoutExpired("git", 120)):
            with self.assertRaisesRegex(shell_update.UpdateError, "startmenu.shell_update_git_failed"):
                shell_update.run_git(shell_update.git_args("status"))

    def test_branch_must_be_attached_and_track_official_origin(self):
        for mode in ("detached", "no upstream", "different remote"):
            with self.subTest(mode=mode):
                if mode == "detached":
                    self.git(self.clone, "switch", "--detach", self.original)
                else:
                    self.git(self.clone, "switch", "main")
                    if mode == "no upstream":
                        self.git(self.clone, "branch", "--unset-upstream")
                    else:
                        self.git(self.clone, "config", "branch.main.remote", "other")
                        self.git(self.clone, "config", "branch.main.merge", "refs/heads/main")
                status, output, prompt = self.run_update("y")
                self.assertEqual(status, 1, output)
                self.assertIn("current branch must track", output)
                prompt.assert_not_called()
                self.assertFalse(any("fetch" in args for args in self.calls))

    def test_ahead_of_upstream_cannot_update(self):
        local = self.add_commit(self.clone, "local", "ahead")
        status, output, prompt = self.run_update("y")
        self.assertEqual(status, 1, output)
        self.assertIn("ahead", output)
        prompt.assert_not_called()
        self.assertEqual(self.git(self.clone, "rev-parse", "HEAD"), local)

    def test_index_flags_that_hide_changes_are_rejected(self):
        for flag in ("skip-worktree", "assume-unchanged"):
            with self.subTest(flag=flag):
                self.git(self.clone, "update-index", f"--{flag}", "first")
                status, output, prompt = self.run_update("y")
                self.assertEqual(status, 1, output)
                self.assertIn("Git configuration", output)
                prompt.assert_not_called()
                self.assertFalse(any("fetch" in args for args in self.calls))
                self.git(self.clone, "update-index", f"--no-{flag}", "first")

    def test_ignored_files_make_checkout_dirty(self):
        (self.clone / ".git/info/exclude").write_text("local-cache\n")
        (self.clone / "local-cache").touch()
        status, output, prompt = self.run_update("y")
        self.assertEqual(status, 1, output)
        self.assertIn("working tree", output)
        prompt.assert_not_called()
        self.assertFalse(any("fetch" in args for args in self.calls))

    def test_checkout_with_only_ignored_python_caches_can_update(self):
        (self.clone / ".git/info/exclude").write_text("__pycache__/\n")
        cache = self.clone / "nested dir" / "__pycache__"
        cache.mkdir(parents=True)
        (cache / "module.cpython-311.pyc").touch()
        latest = self.newer_version()

        status, output, prompt = self.run_update("y")

        self.assertEqual(status, 0, output)
        prompt.assert_called_once()
        self.assertEqual(self.git(self.clone, "rev-parse", "HEAD"), latest)
        self.assertTrue((cache / "module.cpython-311.pyc").exists())

    def test_linked_worktree_with_git_file_can_update(self):
        primary = self.clone
        self.clone = self.root / "linked"
        self.git(primary, "worktree", "add", "--track", "-b", "linked", str(self.clone), "origin/main")
        self.assertTrue((self.clone / ".git").is_file())
        self.assertTrue(shell_update.available(self.clone))
        latest = self.newer_version()
        status, output, _ = self.run_update("y")
        self.assertEqual(status, 0, output)
        self.assertEqual(self.git(self.clone, "rev-parse", "HEAD"), latest)
        self.assertEqual(self.git(primary, "rev-parse", "HEAD"), self.original)

    def test_head_is_rechecked_after_fetch_before_merge(self):
        self.newer_version()
        run = shell_update.run_git

        def change_head(args, **kwargs):
            result = run(args, **kwargs)
            if "--no-write-fetch-head" in args:
                self.add_commit(self.clone, "concurrent", "HEAD moved")
            return result

        with patch.object(shell_update, "run_git", side_effect=change_head):
            status, output, prompt = self.run_update("y")
        self.assertEqual(status, 1, output)
        self.assertIn("checkout changed", output)
        prompt.assert_called_once()
        self.assertFalse(any("merge" in args for args in self.calls))
        self.assertEqual(self.git(self.clone, "log", "-1", "--format=%s"), "HEAD moved")

    def test_shell_update_rejects_a_value(self):
        maintenance = Path(__file__).resolve().parents[2] / "shell/modules/startmenu/maintenance.py"
        with patch.object(shell_update, "update") as update:
            self.assertEqual(runpy.run_path(str(maintenance))["execute"]("shell-update", "x"), 2)
            update.assert_not_called()

    def test_clean_identical_checkout_reports_no_updates_without_a_prompt(self):
        status, output, prompt = self.run_update()
        self.assertEqual(status, 0, output)
        self.assertIn("up to date", output)
        prompt.assert_not_called()
        self.assertEqual(self.git(self.clone, "rev-parse", "HEAD"), self.original)
        self.assertFalse((self.clone / ".git/FETCH_HEAD").exists())

    def test_dirty_or_unofficial_origin_prevents_fetch(self):
        for reason in ("working tree", "official origin"):
            with self.subTest(reason=reason):
                dirty = self.clone / "extra"
                if reason == "working tree":
                    dirty.touch()
                else:
                    self.git(self.clone, "remote", "set-url", "origin", shell_update.ORIGIN + "/")
                status, output, prompt = self.run_update("y")
                self.assertEqual(status, 1, output)
                self.assertIn(reason, output)
                prompt.assert_not_called()
                self.assertFalse(any("fetch" in args for args in self.calls))
                if dirty.exists():
                    dirty.unlink()

    def test_divergence_leaves_installed_git_metadata_untouched(self):
        local = self.add_commit(self.clone, "local", "local history")
        self.newer_version()
        before = {path.relative_to(self.clone): path.read_bytes()
                  for path in (self.clone / ".git").rglob("*") if path.is_file()}
        status, output, prompt = self.run_update("y")
        self.assertEqual(status, 1, output)
        self.assertIn("diverged", output)
        prompt.assert_not_called()
        self.assertEqual(self.git(self.clone, "rev-parse", "HEAD"), local)
        self.assertEqual(before, {path.relative_to(self.clone): path.read_bytes()
                                  for path in (self.clone / ".git").rglob("*") if path.is_file()})

    def test_checkout_is_rechecked_after_confirmation(self):
        self.newer_version()

        def make_dirty(_message):
            (self.clone / "written-while-waiting").touch()
            return "y"

        with using_language("en"), patch("sys.stdout", new=io.StringIO()) as output, \
                patch("builtins.input", side_effect=make_dirty):
            self.assertEqual(shell_update.update(self.clone), 1)
        self.assertIn("working tree", output.getvalue())
        self.assertEqual(self.git(self.clone, "rev-parse", "HEAD"), self.original)
        self.assertEqual(sum("fetch" in args for args in self.calls), 1)
        self.assertFalse(self.actions.exists())

    def test_apply_failure_leaves_the_updated_checkout_without_restarting(self):
        self.newer_version()
        cli = self.upstream / "bin/swayshellctl"
        cli.write_text("#!/usr/bin/python3\nraise SystemExit(4)\n")
        self.git(self.upstream, "add", "--", "bin/swayshellctl")
        latest = self.add_commit(self.upstream, "broken", "make apply fail")
        status, output, _ = self.run_update("y")
        self.assertEqual(status, 1, output)
        self.assertIn("swayshellctl apply failed", output)
        self.assertEqual(self.git(self.clone, "rev-parse", "HEAD"), latest)
        self.assertEqual([args[1:] for args in self.calls if args[0] == str(self.cli)], [["apply"]])

    def test_hooks_and_global_rewrites_are_ignored_and_local_rewrites_are_rejected(self):
        self.newer_version()
        hooks = self.root / "hooks"
        hooks.mkdir()
        marker = self.root / "hook-ran"
        hook = hooks / "post-merge"
        hook.write_text(f"#!/usr/bin/python3\nfrom pathlib import Path\nPath({str(marker)!r}).touch()\n")
        hook.chmod(0o700)
        self.git(self.clone, "config", "core.hooksPath", str(hooks))
        config = self.root / "hostile-config"
        config.write_text(f'[url "file://{self.root}/wrong"]\n\tinsteadOf = {shell_update.ORIGIN}\n')
        with patch.dict(os.environ, {"GIT_CONFIG_GLOBAL": str(config), "GIT_ALLOW_PROTOCOL": "file"}):
            status, output, _ = self.run_update("y")
            self.assertEqual(status, 0, output)
        self.assertFalse(marker.exists())
        self.git(self.clone, "config", "include.path", str(config))
        status, output, prompt = self.run_update("y")
        self.assertEqual(status, 1, output)
        self.assertIn("Git configuration", output)
        prompt.assert_not_called()
        self.assertFalse(any("fetch" in args for args in self.calls))

    def test_non_git_directory_is_unavailable(self):
        self.clone = self.root / "not a checkout"
        self.clone.mkdir()
        self.assertFalse(shell_update.available(self.clone))
        status, output, prompt = self.run_update("y")
        self.assertEqual(status, 1, output)
        self.assertIn("Git checkout", output)
        prompt.assert_not_called()
