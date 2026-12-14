import io
import os
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch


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

    def run_update(self, answer="n", *, language="en", assume_yes=False):
        self.calls.clear()
        failure = answer if isinstance(answer, type) and issubclass(answer, BaseException) else None
        with using_language(language), patch("sys.stdout", new=io.StringIO()) as output, \
                patch("builtins.input", side_effect=failure, return_value=None if failure else answer) as prompt:
            status = shell_update.update(self.clone, assume_yes=assume_yes)
        return status, output.getvalue(), prompt

    def test_preview_decline_then_fast_forward_and_restart(self):
        latest = self.newer_version()
        for answer, language, confirmation in (("n", "en", "[Y/n]"), ("", "es", "[S/n]")):
            with self.subTest(answer=answer):
                status, output, prompt = self.run_update(answer, language=language)
                self.assertEqual(status, 1 if answer else 0, output)
                self.assertIn("describe the change", output)
                self.assertIn(shell_update.ORIGIN, output)
                self.assertIn(confirmation, prompt.call_args.args[0])
                self.assertEqual("merge --ff-only --no-overwrite-ignore --" in output, not answer)
                self.assertNotIn(self.original, output)
                self.assertEqual(self.git(self.clone, "rev-parse", "HEAD"), latest if not answer else self.original)
                self.assertEqual(self.actions.exists(), not answer)
        self.assertEqual(self.actions.read_text(), "apply\nrestart\n")
        self.assertEqual([args[1:] for args in self.calls if args[0] == str(self.cli)], [["apply"], ["restart"]])

    def test_preview_shows_sanitized_subjects_instead_of_raw_git_output(self):
        self.add_commit(self.upstream, "raw-file-name.txt", "test\x1b[31m\x07 red")
        status, output, _ = self.run_update()
        self.assertEqual(status, 1, output)
        self.assertIn("test red", output)
        self.assertNotIn("[31m", output)
        self.assertNotIn("1 file changed", output)
        self.assertNotIn("raw-file-name.txt", output)
        self.assertTrue(all(char.isprintable() or char == "\n" for char in output))

    def test_change_list_drops_technical_prefixes_and_merge_subjects(self):
        self.add_commit(self.upstream, "one", "fix: arreglar el menú")
        self.add_commit(self.upstream, "two", "feat(submenu): añadir atajo")
        self.add_commit(self.upstream, "three", "Merge pull request #7 from someone/branch")
        self.add_commit(self.upstream, "four", "documentar el uso")
        status, output, _ = self.run_update()
        self.assertEqual(status, 1, output)
        for bullet in ("• arreglar el menú", "• añadir atajo", "• documentar el uso"):
            self.assertIn(bullet, output)
        self.assertNotIn("Merge pull request", output)
        self.assertNotIn("fix:", output)
        self.assertNotIn("feat(", output)

    def test_preview_sanitizes_osc_bidi_and_carriage_returns(self):
        cases = (
            ("osc-bel", "fix: bell\x1b]0;hidden title\x07 after", "bell after"),
            ("osc-st", "fix: terminator\x1b]0;hidden title\x1b\\ after", "terminator after"),
            ("osc-link", "fix: \x1b]8;;https://example.invalid\x1b\\link\x1b]8;;\x1b\\", "link"),
            ("bidi", "fix: direction\u202e\u202c\u2066\u2069 after", "direction after"),
            ("carriage", "fix: carriage\rafter", "carriageafter"),
            ("line-separators", "fix: separators\u2028\u2029\x1c\x1d\x1eafter", "separatorsafter"),
        )
        expected_bullets = []
        for name, subject, expected in cases:
            with self.subTest(name=name):
                expected_bullets.insert(0, f"  • {expected}")
                self.add_commit(self.upstream, name, subject)
                status, output, _ = self.run_update()
                self.assertNotEqual(status, 0, output)
                self.assertIn(f"• {expected}", output)
                self.assertEqual([line for line in output.split("\n") if line.startswith("  • ")],
                                 expected_bullets)
                self.assertNotIn("hidden title", output)
                self.assertNotIn("https://example.invalid", output)
                self.assertTrue(all(char.isprintable() or char == "\n" for char in output))

    def test_subjects_strip_terminal_sequences_without_residual_payloads(self):
        sequences = ["\x1b7", "\x1b8", "\x1bc", "\x1b(B", "\x1b[31m", "\x9b31m"]
        for introducer in ("\x1b]", "\x9d", "\x1bP", "\x1b_", "\x1b^", "\x1bX",
                           "\x90", "\x98", "\x9e", "\x9f"):
            for terminator in ("\x1b\\", "\x9c"):
                sequences.append(introducer + "hidden" + terminator)
        sequences.extend(chr(code) for code in range(0x80, 0xa0)
                         if code not in (0x90, 0x98, 0x9b, 0x9d, 0x9e, 0x9f))
        for sequence in sequences:
            with self.subTest(sequence=repr(sequence)):
                self.assertEqual(shell_update.subjects(f"fix: before{sequence}after\n"), ["beforeafter"])
        for introducer in ("\x1b]", "\x9d", "\x1bP", "\x1b_", "\x1b^", "\x1bX",
                           "\x90", "\x98", "\x9e", "\x9f"):
            with self.subTest(unterminated=repr(introducer)):
                self.assertEqual(shell_update.subjects(f"fix: before{introducer}hidden"), ["before"])

    def test_unterminated_terminal_strings_preserve_following_subjects(self):
        for introducer in ("\x1b]", "\x9d", "\x1bP", "\x90", "\x1b_", "\x9f", "\x1b^", "\x9e"):
            with self.subTest(introducer=repr(introducer)):
                self.assertEqual(
                    shell_update.subjects(f"fix: a{introducer}0;x\nfix: b\nfeat: c\n"),
                    ["a", "b", "c"],
                )

    def test_empty_change_list_does_not_print_a_heading(self):
        self.add_commit(self.upstream, "merge", "Merge pull request #8 from someone/branch")
        status, output, prompt = self.run_update()
        self.assertNotEqual(status, 0, output)
        prompt.assert_called_once()
        self.assertNotIn("New changes:", output)
        self.assertNotIn("•", output)

    def test_change_list_caps_bullets_and_counts_the_rest(self):
        for index in range(18):
            self.add_commit(self.upstream, f"file{index:02d}", f"cambio {index:02d}")
        status, output, _ = self.run_update()
        self.assertEqual(status, 1, output)
        self.assertEqual(output.count("• "), shell_update.SUBJECT_LIMIT)
        self.assertIn("• cambio 17", output)
        self.assertNotIn("• cambio 02", output)
        self.assertIn("and 3 more", output)

    def test_yes_answers_and_enter_confirm_the_update(self):
        self.newer_version()
        for index, answer in enumerate(("s", "S", "si", "sí", "SI", "y", "YES", " yes ", "")):
            with self.subTest(answer=answer):
                latest = self.add_commit(self.upstream, f"yes{index}", f"change {index}")
                status, output, prompt = self.run_update(answer)
                self.assertEqual(status, 0, output)
                prompt.assert_called_once()
                self.assertEqual(self.git(self.clone, "rev-parse", "HEAD"), latest)

    def test_other_answers_and_eof_cancel_without_touching_anything(self):
        self.newer_version()
        for answer in ("n", "NO", "maybe", "1", EOFError, KeyboardInterrupt):
            with self.subTest(answer=answer):
                status, output, prompt = self.run_update(answer)
                self.assertEqual(status, 1, output)
                prompt.assert_called_once()
                self.assertIn("cancelled", output)
                self.assertEqual(self.git(self.clone, "rev-parse", "HEAD"), self.original)
                self.assertFalse((self.clone / ".git/FETCH_HEAD").exists())
                self.assertFalse(self.actions.exists())
                self.assertFalse(any("--no-write-fetch-head" in args or "merge" in args for args in self.calls))
                self.assertFalse(any(args[0] == str(self.cli) for args in self.calls))

    def test_assume_yes_skips_the_prompt_for_scripts(self):
        latest = self.newer_version()
        status, output, prompt = self.run_update(assume_yes=True)
        self.assertEqual(status, 0, output)
        prompt.assert_not_called()
        self.assertEqual(self.git(self.clone, "rev-parse", "HEAD"), latest)

    def test_cli_yes_skips_prompt_and_updates_selected_checkout(self):
        latest = self.newer_version()
        with using_language("en"), patch("sys.stdout", new=io.StringIO()) as output, \
                patch("builtins.input") as prompt:
            status = shell_update.main([str(self.clone), "--yes"])
        self.assertEqual(status, 0, output.getvalue())
        prompt.assert_not_called()
        self.assertIn("describe the change", output.getvalue())
        self.assertEqual(self.git(self.clone, "rev-parse", "HEAD"), latest)

    def test_cli_without_yes_still_asks_and_propagates_cancellation(self):
        self.newer_version()
        with using_language("en"), patch("sys.stdout", new=io.StringIO()), \
                patch("builtins.input", return_value="n") as prompt:
            self.assertEqual(shell_update.main([str(self.clone)]), 1)
        prompt.assert_called_once()
        self.assertEqual(self.git(self.clone, "rev-parse", "HEAD"), self.original)

    def test_success_callback_errors_are_reported_without_traceback(self):
        for failure, message in ((OSError, "Could not run"), (EOFError, "interrupted"),
                                 (KeyboardInterrupt, "interrupted")):
            with self.subTest(failure=failure), using_language("en"), \
                    patch("sys.stdout", new=io.StringIO()) as output:
                callback = Mock(side_effect=failure)
                self.assertEqual(shell_update.update(self.clone, on_success=callback), 1)
                callback.assert_called_once_with()
                self.assertIn(message, output.getvalue())
                self.assertNotIn("Traceback", output.getvalue())

    def test_listing_failure_warns_but_still_asks_and_updates(self):
        latest = self.newer_version()
        real = shell_update.run_git

        def broken_log(args, **kwargs):
            if "--no-merges" in args:
                return Mock(returncode=128, stdout="", stderr="fatal: bad revision")
            return real(args, **kwargs)

        with patch.object(shell_update, "run_git", side_effect=broken_log):
            status, output, prompt = self.run_update("y")
        self.assertEqual(status, 0, output)
        prompt.assert_called_once()
        self.assertIn("Could not list", output)
        self.assertIn("fatal: bad revision", output)
        self.assertNotIn("•", output)
        self.assertEqual(self.git(self.clone, "rev-parse", "HEAD"), latest)

    def test_listing_exception_warns_but_still_asks_and_updates(self):
        latest = self.newer_version()
        real = shell_update.run_git

        def broken_log(args, **kwargs):
            if "--no-merges" in args:
                raise shell_update.UpdateError("startmenu.shell_update_git_failed")
            return real(args, **kwargs)

        with patch.object(shell_update, "run_git", side_effect=broken_log):
            status, output, prompt = self.run_update("y")
        self.assertEqual(status, 0, output)
        prompt.assert_called_once()
        self.assertIn("Could not list the changes.", output)
        self.assertNotIn("New changes:", output)
        self.assertNotIn("•", output)
        self.assertEqual(self.git(self.clone, "rev-parse", "HEAD"), latest)
        self.assertEqual(self.actions.read_text(), "apply\nrestart\n")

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

    def run_menu_update(self, answer, missing_binary, ensure_component):
        maintenance = Path(__file__).resolve().parents[2] / "shell/modules/startmenu/maintenance.py"
        execute = runpy.run_path(str(maintenance))["execute"]
        with patch.dict(execute.__globals__, {
            "installed_checkout": lambda: self.clone,
            "available": lambda path: Path(path).name != missing_binary,
            "ensure_component": ensure_component,
        }), using_language("en"), patch("sys.stdout", new=io.StringIO()), \
                patch("builtins.input", return_value=answer):
            return execute("shell-update", "")

    def test_successful_update_installs_missing_icon_tools_after_restart(self):
        self.newer_version()

        def install_icon_tools(_component):
            self.assertEqual(self.actions.read_text(), "apply\nrestart\n")
            return 0

        ensure_component = Mock(side_effect=install_icon_tools)
        self.assertEqual(self.run_menu_update("y", "icotool", ensure_component), 0)
        ensure_component.assert_called_once_with("icoutils")

    def test_declined_or_failed_update_does_not_offer_icon_tools(self):
        self.newer_version()
        ensure_component = Mock()
        self.assertEqual(self.run_menu_update("n", "wrestool", ensure_component), 1)
        (self.clone / "dirty").touch()
        self.assertEqual(self.run_menu_update("y", "wrestool", ensure_component), 1)
        ensure_component.assert_not_called()

    def test_up_to_date_menu_action_only_offers_missing_icon_tools(self):
        ensure_component = Mock(return_value=1)
        self.assertEqual(self.run_menu_update("n", None, ensure_component), 0)
        ensure_component.assert_not_called()
        self.assertEqual(self.run_menu_update("n", "bwrap", ensure_component), 1)
        ensure_component.assert_called_once_with("icoutils")

    def test_failed_icon_tools_installation_reports_failure_after_update(self):
        self.newer_version()
        ensure_component = Mock(return_value=1)
        with patch("swayshell.shell_update.print") as output:
            self.assertEqual(self.run_menu_update("y", "icotool", ensure_component), 1)
        self.assertTrue(any("Could not install icoutils" in str(call) for call in output.call_args_list))
        ensure_component.assert_called_once_with("icoutils")
        self.assertEqual(self.actions.read_text(), "apply\nrestart\n")

    def test_clean_identical_checkout_reports_no_updates_without_a_prompt(self):
        for language, message in (("en", "up to date"), ("es", "Ya estás al día.")):
            with self.subTest(language=language):
                status, output, prompt = self.run_update(language=language)
                self.assertEqual(status, 0, output)
                self.assertIn(message, output)
                prompt.assert_not_called()
                self.assertFalse(any("--no-merges" in args for args in self.calls))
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
