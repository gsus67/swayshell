import hashlib
import io
import json
import os
import re
import runpy
import shlex
import shutil
import signal
import stat
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import unittest
from contextlib import contextmanager, nullcontext, redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "lib"))
sys.path.insert(0, str(ROOT))
from tests.unit import profile_env  # noqa: F401 - throwaway profile
from tests.unit.probe_process import run_in_group

from swayshell import shell_update, task_progress, units
from swayshell.config import ConfigError
from swayshell.i18n import using_language


@unittest.skipUnless(Path("/usr/bin/git").is_file(), "Git is required")
class ShellUpdateTests(unittest.TestCase):
    # Overrides that scripts/install.sh and scripts/bootstrap.sh pass to every Git command so the
    # local and user configuration cannot change what is checked out (all are also in OPTIONS).
    ISOLATING_OPTIONS = (
        "core.filemode=true", "core.autocrlf=false", "core.eol=lf", "core.ignorecase=false",
        "core.symlinks=true", "core.hooksPath=/dev/null", "core.fsmonitor=false",
        "core.attributesFile=/dev/null", "core.excludesFile=/dev/null",
    )

    # One case per key of CONFIG_KEYS plus the branch ones (BRANCH_KEY), as Git writes them in
    # .git/config; None stands for a script that records that it ran. Only the values that
    # OPTIONS overrides are changed from what Git writes.
    ACCEPTED_SETTINGS = (
        ("core.repositoryformatversion", "0"), ("core.bare", "false"), ("core.logallrefupdates", "true"),
        ("core.precomposeunicode", "true"), ("core.filemode", "false"), ("core.autocrlf", "true"),
        ("core.eol", "crlf"), ("core.ignorecase", "true"), ("core.symlinks", "false"),
        ("core.safecrlf", "warn"), ("core.hooksPath", None), ("core.fsmonitor", None),
        ("extensions.objectformat", "sha1"), ("extensions.refstorage", "files"),
        ("remote.origin.url", shell_update.ORIGIN),
        ("remote.origin.fetch", "+refs/heads/main:refs/remotes/origin/main"),
        ("user.name", "Someone"), ("user.email", "someone@example.invalid"),
        ("pull.ff", "only"), ("pull.rebase", "true"),
        ("branch.other.merge", "refs/heads/other"), ("branch.other.remote", "origin"),
        ("branch.main.rebase", "true"),
    )

    def setUp(self):
        self.enterContext(patch("sys.stdin.isatty", return_value=True))
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, {"XDG_STATE_HOME": str(self.root / "state"),
                                                 "XDG_CONFIG_HOME": str(self.root / "config")}))
        self.release_number = 0
        self.upstream = self.root / "upstream"
        self.clone = self.root / "installed checkout"
        self.git(self.root, "init", "-q", "-b", "main", "--", str(self.upstream))
        initial_cli = self.upstream / "bin/swayshellctl"
        initial_cli.parent.mkdir()
        initial_cli.write_text("#!/usr/bin/python3\n")
        initial_cli.chmod(0o700)
        source = ROOT
        shutil.copytree(source / "lib", self.upstream / "lib", ignore=shutil.ignore_patterns("__pycache__"))
        shutil.copytree(source / "config", self.upstream / "config")
        shutil.copytree(source / "themes", self.upstream / "themes")
        shutil.copytree(source / "i18n", self.upstream / "i18n")
        shutil.copytree(source / "shell/modules/clock", self.upstream / "shell/modules/clock")
        self.git(self.upstream, "add", "bin/swayshellctl", "lib", "config", "shell", "themes", "i18n")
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
            if args[:3] == ["/usr/bin/python3", "-IB", str(self.clone / "shell/modules/startmenu/exe_handler.py")]:
                self.assertEqual(args[3:], ["install"])
                return subprocess.CompletedProcess(args, 0)
            if args[0] == "/usr/bin/git" and ("fetch" in args or "ls-remote" in args):
                self.assertIn(shell_update.ORIGIN, args)
                self.assertEqual(options["env"]["GIT_ALLOW_PROTOCOL"], "https")
                self.assertEqual(options["env"]["GIT_CONFIG_NOSYSTEM"], "1")
                self.assertEqual(options["env"]["GIT_CONFIG_GLOBAL"], "/dev/null")
                self.assertIn("core.hooksPath=/dev/null", args)
                args = [str(self.upstream) if arg == shell_update.ORIGIN else arg for arg in args]
                options["env"] = {**options["env"], "GIT_ALLOW_PROTOCOL": "file"}
            return real_run(args, timeout=options.pop("timeout", 60), **options)

        self.enterContext(patch("swayshell.shell_update.subprocess.run", side_effect=local_transport))

    def git(self, checkout, *args):
        return subprocess.check_output(  # noqa: S603 - absolute Git with arguments from the test fixture
            ["/usr/bin/git", "-C", str(checkout), "-c", "core.attributesFile=/dev/null",
             "-c", "core.excludesFile=/dev/null", *args], text=True,
            env={**os.environ, "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null"}, timeout=60,
        ).strip()

    def add_commit(self, checkout, name, message):
        (checkout / name).write_text(message)
        self.git(checkout, "add", "--", name)
        self.git(checkout, "-c", "user.name=Test", "-c", "user.email=test@example.invalid", "commit", "-qm", message)
        if checkout == self.upstream:
            self.release_number += 1
            self.git(checkout, "tag", f"v0.0.{self.release_number}")
        return self.git(checkout, "rev-parse", "HEAD")

    def newer_version(self):
        cli = self.upstream / "bin/swayshellctl"
        cli.parent.mkdir(exist_ok=True)
        cli.write_text(f"#!/usr/bin/python3\nimport sys\nwith open({str(self.actions)!r}, 'a') as out:\n"
                       "    if sys.argv[1] != '--version': out.write(sys.argv[1] + '\\n')\n")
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

    def assert_readable(self, output):
        """No commands, hosts, origin nor temporary folders: that detail is only for failures."""
        for technical in ("/usr/bin/", "Command ·", "Comando ·", "Computer ·", "Equipo ·", "swayshell-update-",
                          ".swayshell-adopt-", shell_update.ORIGIN):
            self.assertNotIn(technical, output)

    def test_successful_update_prints_only_readable_progress(self):
        self.newer_version()
        for language, answer, expected in (
                ("en", "y", ("Update channel: stable", "Checking for updates…", "Installed version: ",
                             "New changes:", "Downloading the update…", "Installing the update…",
                             "Applying the settings…", "Restarting swayshell…", "swayshell was updated")),
                ("es", "s", ("Canal de actualización: stable", "Buscando actualizaciones…", "Versión instalada: ",
                             "Cambios nuevos:", "Descargando la actualización…", "Instalando la actualización…",
                             "Aplicando la configuración…", "Reiniciando swayshell…", "swayshell se actualizó"))):
            with self.subTest(language=language):
                self.git(self.clone, "reset", "-q", "--hard", self.original)
                status, output, _ = self.run_update(answer, language=language)
                self.assertEqual(status, 0, output)
                self.assert_readable(output)
                self.assertNotIn(str(self.clone), output)
                positions = [output.index(line) for line in expected]
                self.assertEqual(positions, sorted(positions), output)

    def test_declined_update_stops_after_the_question(self):
        self.newer_version()
        status, output, _ = self.run_update("n")
        self.assertEqual(status, 1, output)
        self.assert_readable(output)
        self.assertIn("Checking for updates…", output)
        self.assertNotIn("Downloading the update…", output)

    def test_published_copy_checks_once_and_hides_the_staging_folder(self):
        self.published_copy()
        self.newer_version()
        status, output, _ = self.run_update("y")
        self.assertEqual(status, 0, output)
        self.assert_readable(output)
        self.assertEqual(output.count("Checking for updates…"), 1, output)

    def test_rollback_prints_readable_progress(self):
        self.newer_version()
        self.assertEqual(self.run_update("y")[0], 0)
        with using_language("en"), patch("sys.stdout", new=io.StringIO()) as output:
            self.assertEqual(shell_update.update(self.clone, rollback=True, assume_yes=True), 0)
        self.assert_readable(output.getvalue())
        self.assertIn("Restoring the previous version…", output.getvalue())

    def test_fetch_failure_shows_the_command_and_the_git_output(self):
        self.upstream = self.root / "gone"
        status, output, _ = self.run_update("y")
        self.assertEqual(status, 1, output)
        message = output.index("Could not fetch from the official swayshell repository.")
        command = output.index("Command · /usr/bin/git ")
        self.assertLess(message, command)
        self.assertIn(" fetch --no-tags ", output)
        self.assertIn("fatal:", output[command:])

    def test_git_timeout_shows_the_command_and_the_reason(self):
        failure = subprocess.TimeoutExpired("git", 120, stderr=b"partial progress\n")
        with patch("swayshell.shell_update.subprocess.run", side_effect=failure):
            status, output, _ = self.run_update("y")
        self.assertEqual(status, 1, output)
        self.assertIn("Command · /usr/bin/git ", output)
        self.assertIn("timed out after 120 seconds", output)
        self.assertIn("partial progress", output)

    def test_malformed_config_does_not_dump_its_entries(self):
        with (self.clone / ".git/config").open("a") as config:
            config.write('[http]\n\textraheader = AUTHORIZATION: basic hidden-header\n'
                         '[url "https://someone:hidden-token@example.invalid/"]\n\tinsteadOf = x:\n[broken\n')
        status, output, _ = self.run_update("y")
        self.assertEqual(status, 1, output)
        self.assertIn("unsupported or unsafe Git configuration", output)
        self.assertIn("bad config line", output)
        self.assertIn("Exit code: 128", output)
        self.assertNotIn("hidden-header", output)
        self.assertNotIn("hidden-token", output)

    def test_url_credentials_are_hidden_in_any_detail(self):
        self.newer_version()
        failure = OSError("cannot reach https://someone:hidden-token@example.invalid/repo")
        with patch.object(shell_update, "save_checkpoint", side_effect=failure):
            status, output, _ = self.run_update("y")
        self.assertEqual(status, 1, output)
        self.assertIn("cannot reach https://***@example.invalid/repo", output)
        self.assertNotIn("hidden-token", output)

    def test_read_errors_show_their_cause(self):
        with patch.object(shell_update, "run_git", return_value=Mock(stdout="/nonexistent/gitdir\n")), \
                self.assertRaises(shell_update.UpdateError) as raised:
            shell_update.locate(self.clone)
        self.assertIn("No such file or directory", "\n".join(raised.exception.detail))

        with using_language("en"), patch("sys.stdout", new=io.StringIO()) as output:
            self.assertEqual(shell_update.update(self.clone, rollback=True, assume_yes=True), 1)
        self.assertIn("No such file or directory", output.getvalue())
        self.assertIn("last-working.json", output.getvalue())

        config = self.root / "config/swayshell/config.json"
        config.parent.mkdir(parents=True)
        config.write_text("{broken")
        status, text, _ = self.run_update("y")
        self.assertEqual(status, 1, text)
        self.assertIn("Invalid channel", text)
        self.assertIn("Expecting property name", text)
        config.unlink()

        shutil.rmtree(self.clone / ".git/info")
        (self.clone / ".git/info").write_text("")
        status, text, _ = self.run_update("y")
        self.assertEqual(status, 1, text)
        self.assertIn("unsupported or unsafe Git configuration", text)
        self.assertIn("Not a directory", text)

    def test_rejected_cli_says_why(self):
        script = self.root / "script"
        script.write_text("#!/usr/bin/python3\n")
        script.chmod(0o600)
        link = self.root / "link"
        link.symlink_to(script)
        cases = ((script, "no execute permission"), (link, "is a link"), (self.root, "not a regular file"))
        for cli, reason in cases:
            with self.subTest(reason=reason), using_language("en"), \
                    self.assertRaises(shell_update.UpdateError) as raised:
                shell_update.run_cli(cli, [str(cli), "apply"], "startmenu.shell_update_apply_failed")
            self.assertIn(reason, "\n".join(raised.exception.detail))

    def test_help_check_stays_off_the_screen_and_keeps_its_errors(self):
        cli = self.root / "cli"
        cli.write_text("#!/usr/bin/python3\nprint('usage text')\n")
        cli.chmod(0o700)
        with tempfile.TemporaryFile() as screen:
            saved = os.dup(1)
            os.dup2(screen.fileno(), 1)
            try:
                shell_update.run_cli(cli, [str(cli), "--help"], "startmenu.shell_update_health_failed")
            finally:
                os.dup2(saved, 1)
                os.close(saved)
            screen.seek(0)
            self.assertNotIn(b"usage text", screen.read())

        cli.write_text("#!/usr/bin/python3\nimport sys\nprint('broken help', file=sys.stderr)\n"
                       "raise SystemExit(3)\n")
        with using_language("en"), self.assertRaises(shell_update.UpdateError) as raised:
            shell_update.run_cli(cli, [str(cli), "--help"], "startmenu.shell_update_health_failed")
        self.assertEqual(raised.exception.detail[1:], ("broken help", "Exit code: 3"))

    @contextmanager
    def closing_terminal(self):
        """Leave the standard output and error on a terminal; yield the call that closes it."""
        master, terminal = os.openpty()
        saved = os.dup(1), os.dup(2)
        try:
            os.dup2(terminal, 1)
            os.dup2(terminal, 2)
            yield lambda: os.close(master)
        finally:
            os.dup2(saved[0], 1)
            os.dup2(saved[1], 2)
            for descriptor in (*saved, terminal):
                os.close(descriptor)

    @contextmanager
    def closed_terminal(self):
        """Leave the standard output and error on a terminal that has already been closed."""
        with self.closing_terminal() as hang_up:
            hang_up()
            yield

    def test_a_terminal_closed_during_the_restore_does_not_stop_it(self):
        repo = SimpleNamespace(worktree=self.root)
        for printed in ("backup notice", "unit error"):
            def checkpoint(*_, printed=printed):
                hang_up()
                if printed == "backup notice":
                    shell_update.keep_in_sight(printed)

            failure = ConfigError(printed) if printed == "unit error" else None
            expected = (self.assertRaisesRegex(shell_update.UpdateError, "restart_failed") if failure
                        else nullcontext())
            with self.subTest(printed=printed), self.closing_terminal() as hang_up, \
                    open(1, "w", buffering=1, closefd=False) as screen, redirect_stdout(screen), \
                    patch.object(shell_update, "restore_checkpoint", side_effect=checkpoint), \
                    patch.object(shell_update, "health_check"), \
                    patch.object(shell_update, "run_cli") as run_cli, \
                    patch.object(units, "source_hashes", return_value={}), \
                    patch.object(units, "restore", side_effect=failure):
                with expected:
                    shell_update.restore_version(repo, {}, self.root, ["restart"])
                self.assertEqual(run_cli.call_args.args[1], ["restart"])

    def test_the_restored_runtime_keeps_its_publication_time(self):
        directory = self.root / "state/swayshell"
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        runtime = directory / "resolved.json"
        runtime.write_bytes(b"published")
        # Old: an edit of config.json made since then has to stay newer than the restored file.
        published = 1_000_000_000_000_000_000
        os.utime(runtime, ns=(published, published))
        repo = shell_update.locate(self.clone)
        checkpoint = shell_update.save_checkpoint(repo, self.original, directory, self.original)
        runtime.write_bytes(b"new version")
        shell_update.restore_checkpoint(repo, checkpoint, directory)
        self.assertEqual(runtime.read_bytes(), b"published")
        self.assertEqual(runtime.stat().st_mtime_ns, published)
        # A checkpoint of an earlier version has no date and is still restored.
        del checkpoint["runtimeModified"]
        shell_update.restore_checkpoint(repo, checkpoint, directory)
        self.assertEqual(runtime.read_bytes(), b"published")

    def test_apply_and_restart_do_not_fail_writing_to_a_closed_terminal(self):
        cli = self.root / "cli"
        cli.write_text("#!/usr/bin/python3\nimport sys\nprint('out', flush=True)\n"
                       "print('error', file=sys.stderr, flush=True)\n")
        cli.chmod(0o700)
        for action in ("apply", "restart"):
            with self.subTest(action=action), self.closed_terminal():
                shell_update.run_cli(cli, [str(cli), action], "startmenu.shell_update_restart_failed")

    def test_what_the_restore_prints_to_a_closed_terminal_does_not_stop_it(self):
        with patch.object(shell_update, "restore_checkpoint",
                          side_effect=lambda *_: os.write(1, b"restoring\n")), \
                patch.object(shell_update, "health_check"), patch.object(shell_update, "run_cli") as run_cli, \
                patch.object(units, "source_hashes", return_value={}), patch.object(units, "restore"), \
                self.closed_terminal():
            shell_update.restore_version(SimpleNamespace(worktree=self.root), {}, self.root, ["restart"])
        self.assertEqual(run_cli.call_args.args[1], ["restart"])

    def test_apply_failure_shows_the_command_and_exit_code(self):
        self.newer_version()
        cli = self.upstream / "bin/swayshellctl"
        cli.write_text("#!/usr/bin/python3\nraise SystemExit(4)\n")
        self.git(self.upstream, "add", "--", "bin/swayshellctl")
        self.add_commit(self.upstream, "broken", "make apply fail")
        status, output, _ = self.run_update("y")
        self.assertEqual(status, 1, output)
        self.assertIn(f"Command · {shlex.join([str(self.cli), 'apply'])}\nExit code: 4\n", output)

    def test_failed_recovery_keeps_the_detail_of_both_failures(self):
        self.newer_version()
        first = shell_update.UpdateError("startmenu.shell_update_apply_failed", ("first failure detail",))
        with patch.object(shell_update, "run_cli", side_effect=first), \
                patch.object(shell_update, "restore_checkpoint", side_effect=OSError("second failure detail")):
            status, output, _ = self.run_update("y")
        self.assertEqual(status, 1, output)
        self.assertIn("Automatic rollback failed", output)
        self.assertIn("first failure detail", output)
        self.assertIn("second failure detail", output)

    def test_failed_recovery_keeps_the_message_of_the_second_failure(self):
        self.newer_version()
        first = shell_update.UpdateError("startmenu.shell_update_apply_failed")
        second = shell_update.UpdateError("startmenu.shell_update_no_checkpoint", ("second failure detail",))
        with patch.object(shell_update, "run_cli", side_effect=first), \
                patch.object(shell_update, "restore_checkpoint", side_effect=second):
            status, output, _ = self.run_update("y")
        self.assertEqual(status, 1, output)
        self.assertIn("Automatic rollback failed", output)
        self.assertIn("No valid last working version", output)
        self.assertIn("second failure detail", output)

    def test_unexpected_system_error_shows_its_reason(self):
        self.newer_version()
        with patch.object(shell_update, "save_checkpoint", side_effect=OSError("no space left")):
            status, output, _ = self.run_update("y")
        self.assertEqual(status, 1, output)
        self.assertIn("Could not run the command.", output)
        self.assertIn("no space left", output)

    def test_multiline_command_stays_readable_in_the_detail(self):
        lines = shell_update.command_lines([sys.executable, "-c", "import a\nimport b"])
        self.assertIn("\nimport b", lines[0])

    def test_preview_decline_then_fast_forward_and_restart(self):
        latest = self.newer_version()
        for answer, language, confirmation in (("n", "en", "[Y/n]"), ("", "es", "[S/n]")):
            with self.subTest(answer=answer):
                status, output, prompt = self.run_update(answer, language=language)
                self.assertEqual(status, 1 if answer else 0, output)
                self.assertIn("describe the change", output)
                self.assert_readable(output)
                self.assertIn(confirmation, prompt.call_args.args[0])
                self.assertEqual(any("merge" in args and "--ff-only" in args for args in self.calls), not answer)
                self.assertNotIn(self.original, output)
                self.assertEqual(self.git(self.clone, "rev-parse", "HEAD"), latest if not answer else self.original)
                self.assertEqual(self.actions.exists(), not answer)
        self.assertEqual(self.actions.read_text(), "apply\nrestart\n")
        self.assertEqual([args[1:] for args in self.calls if args[0] == str(self.cli)], [["apply"], ["restart"]])
        registration = ["/usr/bin/python3", "-IB", str(self.clone / "shell/modules/startmenu/exe_handler.py"), "install"]
        self.assertLess(self.calls.index([str(self.cli), "apply"]), self.calls.index(registration))
        self.assertLess(self.calls.index(registration), self.calls.index([str(self.cli), "restart"]))

    def test_user_attributes_and_excludes_do_not_rewrite_the_updated_scripts(self):
        # Profile isolated from the real one: XDG_CONFIG_HOME and HOME are directories of the test, not the real ones.
        home = self.root / "home"
        for base in (self.root / "config", home / ".config"):
            (base / "git").mkdir(parents=True)
            (base / "git/attributes").write_text("* text eol=crlf\n")
            (base / "git/ignore").write_text("new\n")
        self.enterContext(patch.dict(os.environ, {"HOME": str(home)}))
        latest = self.newer_version()
        status, output, _ = self.run_update("y")
        self.assertEqual(status, 0, output)
        self.assertEqual(self.git(self.clone, "rev-parse", "HEAD"), latest)
        self.assertNotIn(b"\r", self.cli.read_bytes())
        for option in ("core.attributesFile=/dev/null", "core.excludesFile=/dev/null"):
            self.assertIn(option, shell_update.OPTIONS)

    def test_file_ignored_only_by_the_user_ignore_file_still_counts_as_a_change(self):
        # The user's ignore file is not applied (core.excludesFile=/dev/null), so it cannot hide a local file.
        home = self.root / "home"
        for base in (self.root / "config", home / ".config"):
            (base / "git").mkdir(parents=True)
            (base / "git/ignore").write_text("local-only\n")
        self.enterContext(patch.dict(os.environ, {"HOME": str(home)}))
        (self.clone / "local-only").write_text("x\n")
        self.assertEqual(self.git(self.clone, "status", "--porcelain", "--untracked-files=all"), "?? local-only")
        self.newer_version()
        status, output, prompt = self.run_update("y")
        self.assertEqual(status, 1, output)
        self.assertIn("local changes", output)
        prompt.assert_not_called()
        self.assertEqual(self.git(self.clone, "rev-parse", "HEAD"), self.original)

    def test_clone_attributes_file_is_rejected_before_it_can_rewrite_the_scripts(self):
        (self.clone / ".git/info").mkdir(exist_ok=True)
        attributes = self.clone / ".git/info/attributes"
        latest = self.newer_version()
        # Like scripts/bootstrap.sh, the file is refused whatever it holds, even when empty.
        for content in ("* text eol=crlf\n", "# comment\n", ""):
            with self.subTest(content=content):
                attributes.write_text(content)
                status, output, prompt = self.run_update("y")
                self.assertEqual(status, 1, output)
                self.assertIn("Git configuration", output)
                prompt.assert_not_called()
                self.assertFalse(any("fetch" in args for args in self.calls))
                self.assertEqual(self.git(self.clone, "rev-parse", "HEAD"), self.original)
        attributes.unlink()
        status, output, _ = self.run_update("y")
        self.assertEqual(status, 0, output)
        self.assertEqual(self.git(self.clone, "rev-parse", "HEAD"), latest)

    def test_preview_shows_sanitized_subjects_instead_of_raw_git_output(self):
        self.add_commit(self.upstream, "raw-file-name.txt", "test\x1b[31m\x07 red")
        status, output, _ = self.run_update()
        self.assertEqual(status, 1, output)
        self.assertIn("test red", output)
        self.assertNotIn("[31m", output)
        self.assertNotIn("1 file changed", output)
        self.assertNotIn("raw-file-name.txt", output)
        self.assertTrue(all(char.isprintable() or char == "\n" for char in output))

    def test_registration_failure_warns_without_reverting_update(self):
        latest = self.newer_version()
        run_cli = shell_update.run_cli

        def fail_registration(cli, command, error):
            if command[-1] == "install":
                raise shell_update.UpdateError(error)
            return run_cli(cli, command, error)

        with patch.object(shell_update, "run_cli", side_effect=fail_registration), \
                patch("sys.stderr", new=io.StringIO()) as warning:
            status, output, _ = self.run_update("y")
        self.assertEqual(status, 0, output)
        self.assertIn("Could not register Proton", warning.getvalue())
        self.assertEqual(self.git(self.clone, "rev-parse", "HEAD"), latest)
        self.assertEqual(self.actions.read_text(), "apply\nrestart\n")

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
        self.assertEqual(shell_update.SUBJECT_LIMIT, 60)
        total = shell_update.SUBJECT_LIMIT + 3
        for index in range(total):
            self.add_commit(self.upstream, f"file{index:02d}", f"cambio {index:02d}")
        status, output, _ = self.run_update()
        self.assertEqual(status, 1, output)
        self.assertEqual(output.count("• "), shell_update.SUBJECT_LIMIT)
        self.assertIn(f"• cambio {total - 1}", output)
        self.assertIn("• cambio 03", output)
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
        self.assertIn("Command · /usr/bin/git ", output)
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
        with (patch.object(subprocess, "run", side_effect=subprocess.TimeoutExpired("git", 120)),
              self.assertRaisesRegex(shell_update.UpdateError, "startmenu.shell_update_git_failed")):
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

    def test_stable_ahead_is_successful_and_leaves_checkout_untouched(self):
        self.add_commit(self.clone, "local", "ahead")
        self.assert_stable_ahead_without_changes()

    def quick_install_clone(self):
        """The documented quick install: `git clone --depth 1` of main, which hides every parent of HEAD."""
        self.clone = self.root / "shallow checkout"
        self.git(self.root, "clone", "-q", "--depth", "1", "--", f"file://{self.upstream}", str(self.clone))
        self.git(self.clone, "remote", "set-url", "origin", shell_update.ORIGIN)
        self.assertEqual(self.git(self.clone, "rev-parse", "--is-shallow-repository"), "true")

    def add_unreleased_commits(self):
        """Move upstream main two commits past the latest tag.

        With only one, the parent of HEAD is the release itself and main's history is never needed.
        """
        for name in ("unreleased-1", "unreleased-2"):
            self.add_commit(self.upstream, name, f"{name}: not released yet")
            self.git(self.upstream, "tag", "-d", f"v0.0.{self.release_number}")

    def assert_stable_ahead_without_changes(self):
        head = self.git(self.clone, "rev-parse", "HEAD")
        before = {path.relative_to(self.clone): path.read_bytes()
                  for path in self.clone.rglob("*") if path.is_file()}
        for language, message in (("en", "already ahead of the latest stable release"),
                                  ("es", "por delante del último release estable")):
            status, output, prompt = self.run_update("y", language=language)
            self.assertEqual(status, 0, output)
            self.assertIn(message, output)
            self.assertIn("--channel main", output)
            prompt.assert_not_called()
        self.assertEqual(self.git(self.clone, "rev-parse", "HEAD"), head)
        self.assertEqual(before, {path.relative_to(self.clone): path.read_bytes()
                                  for path in self.clone.rglob("*") if path.is_file()})
        self.assertFalse(self.actions.exists())
        self.assertFalse((self.root / "state/swayshell/last-working.json").exists())

    def test_stable_quick_install_ahead_of_the_release_is_reported_as_ahead(self):
        self.add_unreleased_commits()
        self.quick_install_clone()
        self.assert_stable_ahead_without_changes()

    def test_stable_quick_install_with_local_commits_is_reported_as_ahead(self):
        self.add_unreleased_commits()
        self.quick_install_clone()
        self.add_commit(self.clone, "local", "local history")
        self.assert_stable_ahead_without_changes()

    def test_stable_quick_install_of_a_rewritten_main_is_reported_as_diverged(self):
        self.add_unreleased_commits()
        self.quick_install_clone()
        head = self.git(self.clone, "rev-parse", "HEAD")
        # A new root: the parents of the installed commit are no longer published.
        self.git(self.upstream, "checkout", "-q", "--orphan", "rewritten")
        self.add_commit(self.upstream, "other", "rewritten history")
        self.git(self.upstream, "branch", "-q", "-D", "main")
        self.git(self.upstream, "branch", "-q", "-m", "main")
        for tag in self.git(self.upstream, "tag").splitlines()[:-1]:
            self.git(self.upstream, "tag", "-d", tag)

        status, output, prompt = self.run_update("y")

        self.assertEqual(status, 1, output)
        self.assertIn("diverged", output)
        prompt.assert_not_called()
        self.assertEqual(self.git(self.clone, "rev-parse", "HEAD"), head)

    def test_stable_git_failure_in_a_complete_checkout_is_not_reported_as_diverged(self):
        self.add_commit(self.clone, "local", "local history")
        self.newer_version()
        head = self.git(self.clone, "rev-parse", "HEAD")
        real = shell_update.run_git

        def damaged(args, **kwargs):
            if "--is-ancestor" in args and "--work-tree" not in args:
                return Mock(returncode=128, stdout="", stderr="fatal: object file is corrupt")
            return real(args, **kwargs)

        self.assertEqual(self.git(self.clone, "rev-parse", "--is-shallow-repository"), "false")
        with patch.object(shell_update, "run_git", side_effect=damaged):
            status, output, prompt = self.run_update("y")

        self.assertEqual(status, 1, output)
        self.assertIn("Could not inspect the Git checkout.", output)
        self.assertIn("fatal: object file is corrupt", output)
        self.assertIn("Exit code: 128", output)
        self.assertLess(output.index("Could not inspect the Git checkout."),
                        output.index("fatal: object file is corrupt"))
        self.assertNotIn("diverged", output)
        prompt.assert_not_called()
        self.assertEqual(self.git(self.clone, "rev-parse", "HEAD"), head)

    def test_quick_install_change_list_omits_history_hidden_by_the_shallow_clone(self):
        self.add_commit(self.upstream, "base", "already installed")
        self.quick_install_clone()
        # A branch forked before the installed commit and merged afterwards.
        self.git(self.upstream, "checkout", "-q", "-b", "side", self.original)
        self.add_commit(self.upstream, "side", "side change")
        self.git(self.upstream, "checkout", "-q", "main")
        self.git(self.upstream, "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
                 "merge", "-q", "--no-ff", "-m", "Merge pull request #1", "side")
        latest = self.newer_version()

        status, output, _ = self.run_update("y")

        self.assertEqual(status, 0, output)
        self.assertIn("side change", output)
        self.assertNotIn("initial checkout", output)
        self.assertNotIn("already installed", output)
        self.assertNotIn("and 1 more", output)
        self.assertEqual(self.git(self.clone, "rev-parse", "HEAD"), latest)

    def test_rollback_preserves_later_local_commits_in_backup_branch(self):
        self.newer_version()
        self.assertEqual(self.run_update("y")[0], 0)
        local = self.add_commit(self.clone, "personal", "local work after update")
        directory = task_progress.create("Update", str(self.root))
        with using_language("en"), patch("sys.stdout", new=io.StringIO()) as output, \
                patch.dict(os.environ, {task_progress.TASK_ENV: str(directory)}):
            self.assertEqual(shell_update.update(self.clone, rollback=True, assume_yes=True), 0)
        backups = self.git(self.clone, "for-each-ref", "--format=%(refname:short)",
                           "refs/heads/swayshell-backup-*").splitlines()
        self.assertEqual(len(backups), 1)
        self.assertIn(backups[0], output.getvalue())
        notice, = task_progress.read(directory)["notices"]
        self.assertIn(backups[0], notice)
        self.assertEqual(self.git(self.clone, "rev-parse", backups[0]), local)
        self.assertEqual(self.git(self.clone, "rev-parse", "HEAD"), self.original)
        self.assertEqual(self.git(self.clone, "show", backups[0] + ":personal"), "local work after update")

    def rollback_notices(self, *, forget_installed=False):
        """Roll back an update with no commits of the person's: its output and window notices."""
        self.newer_version()
        self.assertEqual(self.run_update("y")[0], 0)
        if forget_installed:
            # A checkpoint saved by an earlier version does not say what that update installed.
            checkpoint = self.root / "state/swayshell/last-working.json"
            data = json.loads(checkpoint.read_text())
            del data["installed"]
            checkpoint.write_text(json.dumps(data))
        directory = task_progress.create("Update", str(self.root))
        with using_language("en"), patch("sys.stdout", new=io.StringIO()) as output, \
                patch.dict(os.environ, {task_progress.TASK_ENV: str(directory)}):
            self.assertEqual(shell_update.update(self.clone, rollback=True, assume_yes=True), 0)
        return output.getvalue(), task_progress.read(directory)["notices"]

    def test_rollback_without_own_commits_does_not_mention_them(self):
        output, notices = self.rollback_notices()
        self.assertEqual(notices, [])
        self.assertNotIn("local branch", output)

    def test_rollback_that_cannot_tell_whose_commits_uses_a_neutral_notice(self):
        output, notices = self.rollback_notices(forget_installed=True)
        notice, = notices
        self.assertIn("before restoring is saved in the local branch swayshell-backup-", notice)
        self.assertNotIn("commits", notice)
        self.assertIn(notice, output)

    def test_checkpoint_rejects_commit_absent_from_installed_repository(self):
        foreign = self.newer_version()
        directory = self.root / "state/swayshell"
        directory.mkdir(parents=True)
        runtime = directory / "resolved.json"
        runtime.write_bytes(b"keep runtime")
        checkpoint = {"worktree": str(self.clone), "commit": foreign, "runtime": None}
        with self.assertRaisesRegex(shell_update.UpdateError, "no_checkpoint"):
            shell_update.restore_checkpoint(shell_update.locate(self.clone), checkpoint, directory)
        self.assertEqual(self.git(self.clone, "rev-parse", "HEAD"), self.original)
        self.assertEqual(runtime.read_bytes(), b"keep runtime")
        self.assertFalse(any("fetch" in args for args in self.calls))

    def test_failed_backup_creation_prevents_reset_and_runtime_change(self):
        self.newer_version()
        self.assertEqual(self.run_update("y")[0], 0)
        current = self.git(self.clone, "rev-parse", "HEAD")
        directory = self.root / "state/swayshell"
        runtime = directory / "resolved.json"
        runtime.write_bytes(b"current runtime")
        real_git = shell_update.run_git

        def fail_branch(args, **kwargs):
            if "branch" in args:
                raise shell_update.UpdateError("startmenu.shell_update_recovery_failed")
            return real_git(args, **kwargs)

        with patch.object(shell_update, "run_git", side_effect=fail_branch):
            self.assertEqual(shell_update.update(self.clone, rollback=True, assume_yes=True), 1)
        self.assertEqual(self.git(self.clone, "rev-parse", "HEAD"), current)
        self.assertEqual(runtime.read_bytes(), b"current runtime")

    def test_a_linked_runtime_is_refused_before_the_merge(self):
        self.newer_version()
        directory = self.root / "state/swayshell"
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        outside = self.root / "outside.json"
        outside.write_bytes(b"untouched")
        (directory / "resolved.json").symlink_to(outside)
        status, output, _ = self.run_update("y")
        self.assertEqual(status, 1, output)
        self.assertIn(str(directory / "resolved.json"), output)
        self.assertEqual(self.git(self.clone, "rev-parse", "HEAD"), self.original)
        self.assertEqual(outside.read_bytes(), b"untouched")

    def test_recovery_ignores_signals_through_reset_runtime_and_restart(self):
        self.newer_version()
        self.assertEqual(self.run_update("y")[0], 0)
        runtime = self.root / "state/swayshell/resolved.json"
        runtime.write_bytes(b"new runtime")
        signals = (signal.SIGTERM, signal.SIGHUP, signal.SIGINT)
        previous = {}
        phases = []
        real_git = shell_update.run_git
        real_cli = shell_update.run_cli
        real_unlink = Path.unlink

        def interrupt(phase):
            phases.append(phase)
            for signum in signals:
                os.kill(os.getpid(), signum)

        def reset(args, **kwargs):
            result = real_git(args, **kwargs)
            if "reset" in args:
                interrupt("reset")
            return result

        def unlink(path, **kwargs):
            if path == runtime:
                interrupt("runtime")
            return real_unlink(path, **kwargs)

        def restart(cli, command, error):
            if command[-1] == "restart":
                interrupt("restart")
            return real_cli(cli, command, error)

        def unexpected(signum, frame):
            raise AssertionError(f"Unprotected signal {signum}")

        try:
            for signum in signals:
                previous[signum] = signal.signal(signum, unexpected)
            with patch.object(shell_update, "run_git", side_effect=reset), \
                    patch.object(Path, "unlink", unlink), \
                    patch.object(shell_update, "run_cli", side_effect=restart):
                self.assertEqual(shell_update.update(self.clone, rollback=True, assume_yes=True), 0)
            self.assertEqual(phases, ["reset", "runtime", "restart"])
            self.assertEqual(self.git(self.clone, "rev-parse", "HEAD"), self.original)
            self.assertFalse(runtime.exists())
            for signum in signals:
                self.assertIs(signal.getsignal(signum), unexpected)
            with self.assertRaisesRegex(shell_update.UpdateError, "no_checkpoint"):
                shell_update.restore_checkpoint(shell_update.locate(self.clone), {}, runtime.parent)
            for signum in signals:
                self.assertIs(signal.getsignal(signum), unexpected)
        finally:
            for signum, handler in previous.items():
                signal.signal(signum, handler)

    def test_forward_signals_restore_checkout_runtime_and_handlers(self):
        self.newer_version()
        directory = self.root / "state/swayshell"
        directory.mkdir(parents=True)
        runtime = directory / "resolved.json"
        runtime.write_bytes(b"previous runtime")
        real_git, real_cli, real_health = shell_update.run_git, shell_update.run_cli, shell_update.health_check

        def unexpected(signum, frame):
            raise AssertionError(f"Unprotected forward signal {signum}")

        for signum in (signal.SIGTERM, signal.SIGHUP):
            for phase in ("merge", "apply", "health", "restart"):
                with self.subTest(signal=signum, phase=phase):
                    interrupted = []

                    def interrupt(current_phase, *, phase=phase, signum=signum, interrupted=interrupted):
                        if current_phase == phase and not interrupted:
                            interrupted.append(current_phase)
                            runtime.write_bytes(b"new runtime")
                            os.kill(os.getpid(), signum)

                    def git(args, **kwargs):
                        result = real_git(args, **kwargs)
                        if "merge" in args:
                            interrupt("merge")
                        return result

                    def cli(path, command, error):
                        result = real_cli(path, command, error)
                        interrupt(command[-1])
                        return result

                    def health(repo):
                        real_health(repo)
                        interrupt("health")

                    previous = signal.signal(signum, unexpected)
                    try:
                        with patch.object(shell_update, "run_git", side_effect=git), \
                                patch.object(shell_update, "run_cli", side_effect=cli), \
                                patch.object(shell_update, "health_check", side_effect=health):
                            status, output, _ = self.run_update("y")
                        self.assertEqual(status, 1, output)
                        self.assertEqual(interrupted, [phase])
                        self.assertIn("restored", output)
                        self.assertIn("interrupted", output)
                        self.assertEqual(self.git(self.clone, "rev-parse", "HEAD"), self.original)
                        self.assertEqual(runtime.read_bytes(), b"previous runtime")
                        self.assertIs(signal.getsignal(signum), unexpected)
                    finally:
                        signal.signal(signum, previous)

    def test_termination_waits_for_the_critical_command_to_end(self):
        # An exception inside subprocess.run kills its child with SIGKILL: a killed merge leaves index.lock.
        self.newer_version()
        real_git, real_cli = shell_update.run_git, shell_update.run_cli

        for signum in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT):
            # "install" is the registration of Windows programs.
            for phase in ("merge", "apply", "install", "restart"):
                with self.subTest(signal=signum, phase=phase):
                    entered, finished = [], []

                    def interrupt(current_phase, *, phase=phase, signum=signum, entered=entered,
                                  finished=finished):
                        if current_phase == phase and not entered:
                            entered.append(current_phase)
                            os.kill(os.getpid(), signum)
                            # Only reached when the signal did not cut the command short.
                            finished.append(current_phase)

                    def git(args, **kwargs):
                        result = real_git(args, **kwargs)
                        if "merge" in args:
                            interrupt("merge")
                        return result

                    def cli(path, command, error):
                        result = real_cli(path, command, error)
                        interrupt(command[-1])
                        return result

                    # SIGTERM and SIGHUP get the guard's own handler; SIGINT keeps the one of Python.
                    unguarded = signal.default_int_handler if signum == signal.SIGINT else Mock()
                    previous = signal.signal(signum, unguarded)
                    try:
                        with patch.object(shell_update, "run_git", side_effect=git), \
                                patch.object(shell_update, "run_cli", side_effect=cli):
                            status, output, _ = self.run_update("y")
                        self.assertEqual(finished, [phase])
                        self.assertEqual(status, 1, output)
                        self.assertIn("restored", output)
                        # Only Ctrl+C has someone waiting at the terminal.
                        self.assertEqual("Finishing the current step" in output, signum == signal.SIGINT, output)
                        self.assertEqual(self.git(self.clone, "rev-parse", "HEAD"), self.original)
                        self.assertIs(signal.getsignal(signum), unguarded)
                    finally:
                        signal.signal(signum, previous)

    def update_signalled_as_a_group(self, marks, signum, hits):
        """Run the update in its own session and signal its whole process group, as Ctrl+C and a
        closed terminal do, each time a slow command adds a line to `marks`."""
        captured = self.root / "output"
        pid = os.fork()
        if not pid:
            status = 70
            try:
                os.setsid()
                signal.signal(signal.SIGINT, signal.default_int_handler)
                signal.signal(signal.SIGHUP, signal.SIG_DFL)
                signal.signal(signal.SIGTERM, signal.SIG_DFL)
                status, output, _ = self.run_update("y")
                captured.write_text(output)
            finally:
                os._exit(status)
        ended, sent = 0, 0
        try:
            deadline = time.monotonic() + 60
            while not ended and time.monotonic() < deadline:
                if sent < hits and marks.exists() and len(marks.read_text().splitlines()) > sent:
                    os.killpg(pid, signum)
                    sent += 1
                ended, code = os.waitpid(pid, os.WNOHANG)
                time.sleep(0.01)
        finally:
            if not ended:
                os.killpg(pid, signal.SIGKILL)
                deadline = time.monotonic() + 60
                while not os.waitpid(pid, os.WNOHANG)[0] and time.monotonic() < deadline:
                    time.sleep(0.01)
        self.assertTrue(ended, "the update did not end")
        self.assertEqual(sent, hits)
        return os.waitstatus_to_exitcode(code), captured.read_text()

    def assert_restored_clean(self, status, output):
        self.assertEqual(status, 1, output)
        self.assertIn("restored", output)
        self.assertEqual(self.git(self.clone, "rev-parse", "HEAD"), self.original)
        self.assertEqual(self.git(self.clone, "status", "--porcelain"), "")
        self.assertFalse((self.clone / ".git/index.lock").exists())

    def test_a_group_signal_does_not_cut_a_real_merge_nor_the_reset_that_undoes_it(self):
        # A smudge filter holds the real Git halfway through writing the files.
        (self.upstream / ".gitattributes").write_text("slow filter=slow\n")
        self.git(self.upstream, "add", "--", ".gitattributes")
        self.add_commit(self.upstream, "slow", "old content")
        self.git(self.clone, "pull", "-q", "--ff-only", "--tags", "--", str(self.upstream), "main")
        self.original = self.git(self.clone, "rev-parse", "HEAD")
        self.newer_version()
        self.add_commit(self.upstream, "slow", "new content")
        marks, done = self.root / "marks", self.root / "done"
        smudge = f"echo >> '{marks}'; sleep 1; echo >> '{done}'; cat"
        options = (*shell_update.OPTIONS, "-c", f"filter.slow.smudge={smudge}")

        for signum in (signal.SIGINT, signal.SIGHUP, signal.SIGTERM):
            with self.subTest(signal=signum):
                marks.unlink(missing_ok=True)
                done.unlink(missing_ok=True)
                with patch.object(shell_update, "OPTIONS", options):
                    # One signal during the merge and another during the reset of the recovery.
                    status, output = self.update_signalled_as_a_group(marks, signum, 2)
                self.assert_restored_clean(status, output)
                self.assertEqual(len(done.read_text().splitlines()), 2)

    def test_a_group_signal_does_not_cut_apply_nor_restart_short(self):
        marks, done, phase = self.root / "marks", self.root / "done", self.root / "phase"
        self.newer_version()
        cli = self.upstream / "bin/swayshellctl"
        cli.write_text("#!/usr/bin/python3\nimport sys, time\nfrom pathlib import Path\n"
                       f"if sys.argv[1] == Path({str(phase)!r}).read_text():\n"
                       f"    Path({str(marks)!r}).write_text('started\\n')\n"
                       "    time.sleep(1)\n"
                       f"    Path({str(done)!r}).write_text('done')\n")
        self.git(self.upstream, "add", "--", "bin/swayshellctl")
        self.add_commit(self.upstream, "slow-cli", "slow command")

        for signum in (signal.SIGINT, signal.SIGHUP, signal.SIGTERM):
            for name in ("apply", "restart"):
                with self.subTest(signal=signum, phase=name):
                    marks.unlink(missing_ok=True)
                    done.unlink(missing_ok=True)
                    phase.write_text(name)
                    status, output = self.update_signalled_as_a_group(marks, signum, 1)
                    self.assert_restored_clean(status, output)
                    self.assertTrue(done.exists())

    def test_forward_signal_guard_restores_handlers_on_success(self):
        previous = {s: signal.getsignal(s) for s in (signal.SIGTERM, signal.SIGHUP)}
        with shell_update.update_signal_guard():
            for signum in previous:
                self.assertTrue(callable(signal.getsignal(signum)))
        self.assertEqual(previous, {s: signal.getsignal(s) for s in previous})

    def test_forward_signal_guard_does_not_install_handlers_in_worker_thread(self):
        entered = []

        def worker():
            with shell_update.update_signal_guard():
                entered.append(True)

        with patch.object(signal, "signal") as install:
            thread = threading.Thread(target=worker)
            thread.start()
            thread.join(timeout=5)
            self.assertFalse(thread.is_alive())
        self.assertEqual(entered, [True])
        install.assert_not_called()

    def test_interrupting_during_the_preview_leaves_no_temporary_folder(self):
        self.newer_version()
        temporary = self.root / "tmp"
        temporary.mkdir()
        transport = shell_update.subprocess.run.side_effect
        created = []

        def interrupt_during_fetch(args, **options):
            result = transport(args, **options)
            if "fetch" in args:
                created.extend(temporary.glob("swayshell-update-*"))
                os.kill(os.getpid(), signum)
            return result

        shell_update.subprocess.run.side_effect = interrupt_during_fetch
        # SIGTERM: the command is stopped. SIGHUP: its terminal is closed.
        for signum in (signal.SIGTERM, signal.SIGHUP):
            with self.subTest(signal=signum.name):
                created.clear()
                # Stands for the default action, which would end this test process without any cleanup.
                unguarded = Mock()
                self.addCleanup(signal.signal, signum, signal.signal(signum, unguarded))
                with patch.object(tempfile, "tempdir", str(temporary)):
                    status, output, prompt = self.run_update("y")
                unguarded.assert_not_called()
                self.assertEqual(status, 1, output)
                prompt.assert_not_called()
                self.assertEqual(len(created), 1)
                self.assertEqual(list(temporary.iterdir()), [])

    def test_failed_automatic_recovery_explains_manual_recovery_in_both_languages(self):
        self.newer_version()
        for language, warning in (("en", "Automatic rollback failed"), ("es", "Falló la reversión automática")):
            with self.subTest(language=language), \
                    patch.object(shell_update, "run_cli", side_effect=OSError("apply failed")), \
                    patch.object(shell_update, "restore_checkpoint", side_effect=OSError("restore failed")):
                status, output, _ = self.run_update("y", language=language)
            self.assertEqual(status, 1, output)
            self.assertIn(warning, output)
            self.assertIn("swayshellctl update --rollback", output)
            self.assertIn("last-working.json", output)
            # The failed recovery leaves the new checkout installed.
            self.git(self.clone, "reset", "--keep", self.original)

    def test_health_check_rejects_broken_python_even_when_cli_succeeds(self):
        self.newer_version()
        broken = self.upstream / "lib/swayshell/resolve.py"
        broken.write_text("this is not valid Python !!!")
        self.git(self.upstream, "add", "lib/swayshell/resolve.py")
        self.add_commit(self.upstream, "broken-python", "broken release")
        status, output, _ = self.run_update("y")
        self.assertEqual(status, 1, output)
        self.assertIn("health check failed", output)
        self.assertIn("restored", output)
        self.assertEqual(self.git(self.clone, "rev-parse", "HEAD"), self.original)

    def test_automatic_recovery_protects_child_processes_from_signals(self):
        self.newer_version()
        cli = self.upstream / "bin/swayshellctl"
        cli.write_text("#!/usr/bin/python3\nraise SystemExit(4)\n")
        self.git(self.upstream, "add", "bin/swayshellctl")
        self.add_commit(self.upstream, "bad-apply", "fail apply")
        real_cli = shell_update.run_cli
        phases = []

        def recover(cli, command, error):
            if command[-1] in ("--help", "restart"):
                phases.append(command[-1])
                # A child receives the ignored dispositions across exec too.
                script = ("import os, signal\n"
                          "for s in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT):\n"
                          "    os.kill(os.getpid(), s)\n")
                result = subprocess.run(  # noqa: S603 - current interpreter and a fixed script
                    [sys.executable, "-I", "-c", script], check=False, timeout=60)
                self.assertEqual(result.returncode, 0)
                for signum in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT):
                    os.kill(os.getpid(), signum)
            return real_cli(cli, command, error)

        signals = (signal.SIGTERM, signal.SIGHUP, signal.SIGINT)
        previous = {signum: signal.getsignal(signum) for signum in signals}
        with patch.object(shell_update, "run_cli", side_effect=recover):
            status, output, _ = self.run_update("y")
        self.assertEqual(status, 1, output)
        self.assertIn("restored", output)
        self.assertEqual(phases, ["--help", "restart"])
        self.assertEqual(self.git(self.clone, "rev-parse", "HEAD"), self.original)
        self.assertEqual(previous, {signum: signal.getsignal(signum) for signum in signals})

    def test_existing_state_directory_is_private_even_with_open_umask(self):
        directory = self.root / "state/swayshell"
        directory.mkdir(parents=True)
        directory.chmod(0o777)
        previous_umask = os.umask(0)
        try:
            with shell_update.update_lock():
                self.assertEqual(stat.S_IMODE(directory.stat().st_mode), 0o700)
                self.assertEqual(stat.S_IMODE((directory / "update.lock").stat().st_mode), 0o600)
        finally:
            os.umask(previous_umask)

    def test_state_directory_with_foreign_owner_or_symlink_is_rejected(self):
        directory = self.root / "state/swayshell"
        directory.mkdir(parents=True)
        owner = directory.stat().st_uid
        with (patch.object(shell_update.os, "getuid", return_value=owner + 1),
              self.assertRaisesRegex(shell_update.UpdateError, "state_unsafe"),
              shell_update.update_lock()):
            self.fail("foreign directory accepted")
        self.assertFalse((directory / "update.lock").exists())
        directory.rmdir()
        directory.symlink_to(self.clone, target_is_directory=True)
        with self.assertRaises(OSError), shell_update.update_lock():
            self.fail("symlink accepted")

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

    def detached_release_clone(self):
        """A `git clone --depth 1 --branch <tag>` of the upstream in the official source path, not yet adopted."""
        home = (self.root / "home").resolve()
        destination = home / ".local/share/swayshell-src"
        destination.parent.mkdir(parents=True)
        self.git(self.root, "clone", "-q", "--depth", "1", "--branch", "v0.0.1", "--",
                 f"file://{self.upstream}", str(destination))
        self.git(destination, "remote", "set-url", "origin", shell_update.ORIGIN)
        self.assertEqual(self.git(destination, "rev-parse", "--is-shallow-repository"), "true")
        self.assertEqual(subprocess.run(  # noqa: S603 - absolute Git on the fixture clone
            ["/usr/bin/git", "-C", str(destination), "symbolic-ref", "-q", "HEAD"],
            capture_output=True, check=False, timeout=60).returncode, 1, "a clone at a tag starts detached")
        return home, destination

    def adopt_release(self, home, destination, *, path=None):
        """Runs install.sh's `adopt_release_clone`, extracted, with an isolated environment."""
        text = (ROOT / "scripts/install.sh").read_text(encoding="utf-8")
        names = ("release_git", "release_config_supported", "release_on_branch", "adopt_release_clone")
        functions = [re.search(rf"^{name}\(\) \{{.*?^\}}", text, re.MULTILINE | re.DOTALL) for name in names]
        self.assertTrue(all(functions), f"{', '.join(names)} not found in scripts/install.sh")
        harness = "\n".join(("set -euo pipefail", "message() { printf '%s\\n' \"$1\" >&2; }",
                             *(match.group(0) for match in functions),
                             f"root={shlex.quote(str(destination))}", "adopt_release_clone"))
        return subprocess.run(  # noqa: S603 - fixed bash running the extracted installer functions
            ["bash", "-c", harness], capture_output=True, text=True, check=False,  # noqa: S607 - fixed bash
            env={"PATH": path or os.environ["PATH"], "HOME": str(home)}, timeout=60)

    def release_clone(self):
        """A `git clone --depth 1 --branch <tag>` of the upstream in the official source path, adopted by install.sh."""
        home, destination = self.detached_release_clone()
        result = self.adopt_release(home, destination)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")
        return destination

    def test_installer_adoption_isolates_git_from_the_user_profile(self):
        home, destination = self.detached_release_clone()
        recorder = self.root / "recorder"
        recorder.mkdir()
        log = self.root / "git-calls"
        fake = recorder / "git"
        fake.write_text(f"#!/bin/bash\n{{ printf '%s\\n' \"$GIT_ATTR_NOSYSTEM|$GIT_NO_REPLACE_OBJECTS|$*\"; }} "
                        f">> {shlex.quote(str(log))}\nexec /usr/bin/git \"$@\"\n")
        fake.chmod(0o700)
        (home / ".config/git").mkdir(parents=True)
        (home / ".config/git/attributes").write_text("* text eol=crlf\n")
        result = self.adopt_release(home, destination, path=f"{recorder}:{os.environ['PATH']}")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.git(destination, "symbolic-ref", "-q", "HEAD"), "refs/heads/main")
        calls = log.read_text().splitlines()
        self.assertTrue(calls)
        for call in calls:
            self.assertTrue(call.startswith("1|1|"), call)
            for option in self.ISOLATING_OPTIONS + ("protocol.allow=never",):
                self.assertIn(f"-c {option} ", f"{call} ")

    def test_isolating_options_are_overridden_by_the_menu_update_too(self):
        overridden = {value for flag, value in zip(shell_update.OPTIONS, shell_update.OPTIONS[1:]) if flag == "-c"}
        self.assertLessEqual(set(self.ISOLATING_OPTIONS), overridden)

    def test_accepted_settings_cover_every_key_of_the_menu_update(self):
        # A key added to CONFIG_KEYS without a case here (and so without a test) fails.
        self.assertEqual({key.lower() for key, _ in self.ACCEPTED_SETTINGS if not key.startswith("branch.")},
                         shell_update.CONFIG_KEYS)
        for key, _ in self.ACCEPTED_SETTINGS:
            if key.startswith("branch."):
                self.assertRegex(key, shell_update.BRANCH_KEY.pattern)

    def configure_setting(self, home, destination, key, value):
        """Sets a local Git setting; hook-like ones run a script that creates (and returns) a marker."""
        marker = home / "ran"
        if key == "core.hooksPath":
            # A directory holding a hook that Git runs after every switch: a file would prove nothing.
            hooks = home / "hooks"
            hooks.mkdir()
            hook = hooks / "post-checkout"
            value = str(hooks)
        else:
            hook = home / "hook"
        hook.write_text(f"#!/bin/sh\ntouch {shlex.quote(str(marker))}\n")
        hook.chmod(0o700)
        if key.startswith("extensions."):
            # Git only reads extensions from a repository of format version 1.
            self.git(destination, "config", "core.repositoryformatversion", "1")
        self.git(destination, "config", key, value or str(hook))
        return marker

    def prove_hook_runs(self, key, destination, marker, controls):
        """True when plain Git is shown to run the hook of `key` through its control command in `controls`.

        A marker that stays absent only means something if the same hook leaves it when Git is not
        isolated, so a key without such a control makes no claim about the marker (the `-c`
        override itself is checked on every call by the tests of ISOLATING_OPTIONS).
        """
        control = controls.get(key)
        if control is None:
            return False
        control(destination)
        self.assertTrue(marker.exists(), f"the fixture {key} must run when Git is not isolated")
        marker.unlink()
        return True

    def installer_controls(self):
        def switch_and_back(destination):
            self.git(destination, "switch", "-q", "-c", "control")
            self.git(destination, "switch", "-q", "--detach", "v0.0.1")
            self.git(destination, "branch", "-q", "-D", "control")
        # `git switch -c` is the only command of release_git that can run a hook: post-checkout.
        # It does not consult fsmonitor, so that key has no control and no claim.
        return {"core.hooksPath": switch_and_back}

    def bootstrap_controls(self):
        # `--dry-run` (scripts/bootstrap.sh) only runs config, symbolic-ref, ls-files and status.
        # None of them runs a hook (core.hooksPath has no control here). core.fsmonitor is the
        # only one of the accepted settings that runs a command, consulted by `status` and `ls-files -v`.
        return {"core.fsmonitor": lambda destination: self.git(destination, "status", "--porcelain")}

    def recording_git(self):
        """A `git` ahead of the real one on PATH: logs the isolation variables and arguments of every call."""
        recorder = self.root / "recorder"
        recorder.mkdir(exist_ok=True)
        log = self.root / "git-calls"
        log.unlink(missing_ok=True)
        fake = recorder / "git"
        fake.write_text(f"#!/bin/bash\n{{ printf '%s\\n' \"$GIT_ATTR_NOSYSTEM|$GIT_NO_REPLACE_OBJECTS|$*\"; }} "
                        f">> {shlex.quote(str(log))}\nexec /usr/bin/git \"$@\"\n")
        fake.chmod(0o700)
        return f"{recorder}:{os.environ['PATH']}", log

    def test_installer_adoption_leaves_the_placeholder_head_of_reftable_to_git(self):
        # The reftable backend writes this symbolic HEAD whatever the state: it must not count as a branch.
        home, destination = self.fresh_release_clone()
        (destination / ".git/HEAD").write_text("ref: refs/heads/.invalid\n")
        path, log = self.recording_git()
        result = self.adopt_release(home, destination, path=path)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("install.release_head_unreadable", result.stderr)
        self.assertTrue(log.exists() and " symbolic-ref " in f" {log.read_text()}",
                        "the placeholder HEAD was taken for a branch: Git was never asked")

    def test_installer_adoption_adopts_a_reftable_clone(self):
        probe = subprocess.run(  # noqa: S603 - absolute Git on a fixture path
            ["/usr/bin/git", "init", "-q", "--ref-format=reftable", str(self.root / "reftable-probe")],
            capture_output=True, check=False, timeout=60,
            env={**os.environ, "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null"})
        if probe.returncode != 0:
            self.skipTest("this Git has no reftable backend")
        home = (self.root / "home").resolve()
        destination = home / ".local/share/swayshell-src"
        destination.parent.mkdir(parents=True)
        self.git(self.root, "clone", "-q", "--depth", "1", "--branch", "v0.0.1", "--ref-format=reftable", "--",
                 f"file://{self.upstream}", str(destination))
        self.git(destination, "remote", "set-url", "origin", shell_update.ORIGIN)
        self.assertEqual((destination / ".git/HEAD").read_text().strip(), "ref: refs/heads/.invalid")
        self.assertEqual(self.git(destination, "config", "extensions.refstorage"), "reftable")
        result = self.adopt_release(home, destination)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")
        self.assertEqual(self.git(destination, "symbolic-ref", "-q", "HEAD"), "refs/heads/main")
        self.assertEqual(self.git(destination, "config", "branch.main.remote"), "origin")

    def test_installer_adoption_warns_when_head_cannot_be_read(self):
        # An unreadable or empty .git/HEAD must give the translated warning, not a bare shell error.
        for name, make in (("unreadable", lambda head: head.chmod(0)), ("empty", lambda head: head.write_text(""))):
            with self.subTest(head=name):
                home, destination = self.fresh_release_clone()
                head = destination / ".git/HEAD"
                self.assertTrue(head.is_file(), f"{head} is not the HEAD of the clone")
                make(head)
                try:  # restore the mode now: a cleanup would run after the clone is gone
                    if name == "unreadable" and os.access(head, os.R_OK):
                        self.skipTest("this user can read any file")
                    path, log = self.recording_git()
                    result = self.adopt_release(home, destination, path=path)
                finally:
                    head.chmod(0o644)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stderr, "install.release_head_unreadable\n")
                self.assertNotIn("denied", result.stderr.lower())
                self.assertFalse(log.exists(), "no Git command may run when HEAD cannot be read")

    def fresh_release_clone(self):
        """A detached release clone whose directory is removed when the test ends, even if it fails."""
        shutil.rmtree(self.root / "home", ignore_errors=True)  # left by a failed earlier subtest
        home, destination = self.detached_release_clone()
        self.addCleanup(shutil.rmtree, home, ignore_errors=True)
        return home, destination

    def refused_adoption(self, home, destination):
        """Runs the adoption with a recording Git: it must warn, run no Git command and not create main."""
        recorder = self.root / "recorder"
        recorder.mkdir(exist_ok=True)
        log = self.root / "git-calls"
        log.unlink(missing_ok=True)
        fake = recorder / "git"
        fake.write_text(f"#!/bin/bash\nprintf '%s\\n' \"$*\" >> {shlex.quote(str(log))}\nexec /usr/bin/git \"$@\"\n")
        fake.chmod(0o700)
        result = self.adopt_release(home, destination, path=f"{recorder}:{os.environ['PATH']}")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("install.release_config_unsupported", result.stderr)
        self.assertNotIn("install.release_branch_failed", result.stderr)
        # Only the raw read of .git/config (which honors none of it) may run before the copy is refused.
        calls = log.read_text().splitlines() if log.exists() else []
        for call in calls:
            self.assertIn(" config --file ", call)
            self.assertIn(" --no-includes ", call)
        self.assertEqual(subprocess.run(  # noqa: S603 - absolute Git on the fixture clone
            ["/usr/bin/git", "-C", str(destination), "show-ref", "--verify", "--quiet", "refs/heads/main"],
            capture_output=True, check=False, timeout=60).returncode, 1)

    def test_installer_adoption_rejects_unsupported_local_git_settings(self):
        for key, value in (("core.sshCommand", None), ("core.attributesFile", "/nonexistent/attributes"),
                           ("include.path", "extra"), ("alias.switch", "!true"), ("branch.main.description", "x")):
            with self.subTest(key=key):
                home, destination = self.fresh_release_clone()
                marker = home / "ran"
                hook = home / "ssh"
                hook.write_text(f"#!/bin/sh\ntouch {shlex.quote(str(marker))}\n")
                hook.chmod(0o700)
                self.git(destination, "config", key, value or str(hook))
                self.refused_adoption(home, destination)
                self.assertFalse(marker.exists())

    def test_installer_adoption_accepts_every_setting_the_menu_update_accepts(self):
        # Same list as CONFIG_KEYS and BRANCH_KEY: none of these may stop the adoption or warn.
        for key, value in self.ACCEPTED_SETTINGS:
            with self.subTest(key=key):
                home, destination = self.fresh_release_clone()
                marker = self.configure_setting(home, destination, key, value)
                proven = self.prove_hook_runs(key, destination, marker, self.installer_controls())
                result = self.adopt_release(home, destination)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stderr, "")
                self.assertEqual(self.git(destination, "symbolic-ref", "-q", "HEAD"), "refs/heads/main")
                if proven:
                    self.assertFalse(marker.exists())

    def test_installer_adoption_does_nothing_for_a_copy_already_on_a_branch(self):
        # Nothing to adopt: no warning and not a single Git command, whatever .git/config holds.
        for key, value in (("user.email", "someone@example.invalid"), ("branch.other.merge", "refs/heads/other"),
                           ("core.sshCommand", "/nonexistent/ssh"), ("include.path", "extra")):
            with self.subTest(key=key):
                home, destination = self.fresh_release_clone()
                self.git(destination, "switch", "-q", "-c", "main")
                self.git(destination, "config", key, value)
                recorder = self.root / "recorder"
                recorder.mkdir(exist_ok=True)
                log = self.root / "git-calls"
                log.unlink(missing_ok=True)
                fake = recorder / "git"
                fake.write_text(f"#!/bin/bash\nprintf '%s\\n' \"$*\" >> {shlex.quote(str(log))}\nexec /usr/bin/git \"$@\"\n")
                fake.chmod(0o700)
                result = self.adopt_release(home, destination, path=f"{recorder}:{os.environ['PATH']}")
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stderr, "")
                self.assertFalse(log.exists(), "no Git command may run for a copy that is already on a branch")

    def test_installer_and_bootstrap_accept_the_same_settings_as_the_menu_update(self):
        expected = set(shell_update.CONFIG_KEYS)
        for script in ("install.sh", "bootstrap.sh"):
            with self.subTest(script=script):
                text = (ROOT / "scripts" / script).read_text(encoding="utf-8")
                block = re.search(r"case \$key in\n\s*''\|(.*?)\) ;;\n", text, re.DOTALL)
                self.assertTrue(block, f"key list not found in scripts/{script}")
                patterns = set(block.group(1).replace("\\\n", "").replace(" ", "").split("|"))
                self.assertEqual({pattern for pattern in patterns if not pattern.startswith("branch.")}, expected)
                self.assertEqual({pattern for pattern in patterns if pattern.startswith("branch.")},
                                 {"branch.?*.remote", "branch.?*.merge", "branch.?*.rebase"})
                self.assertEqual(shell_update.BRANCH_KEY.pattern, r"branch\..+\.(remote|merge|rebase)")

    def test_installer_adoption_rejects_attributes_grafts_and_commondir(self):
        for name, content in (("info/attributes", "* text eol=crlf\n"), ("info/attributes", ""),
                              ("info/grafts", ""), ("commondir", ".\n")):
            with self.subTest(name=name, content=content):
                home, destination = self.fresh_release_clone()
                path = destination / ".git" / name
                path.parent.mkdir(exist_ok=True)
                path.write_text(content)
                self.refused_adoption(home, destination)
        with self.subTest(name="dangling symlink"):
            home, destination = self.fresh_release_clone()
            link = destination / ".git/info/attributes"
            link.parent.mkdir(exist_ok=True)
            link.symlink_to(home / "missing")
            self.refused_adoption(home, destination)

    def test_bootstrap_refuses_a_checkout_with_attributes_grafts_or_commondir_and_leaves_it_untouched(self):
        # scripts/bootstrap.sh: --dry-run on an existing copy runs check_source and then stops.
        clone = self.release_clone()
        home = clone.parents[2]
        env = {"PATH": os.environ["PATH"], "HOME": str(home), "LANG": "en"}

        def bootstrap():
            return subprocess.run(  # noqa: S603 - fixed bash running the repository script on the fixture
                ["bash", str(ROOT / "scripts/bootstrap.sh"), "--dry-run"], capture_output=True, text=True,  # noqa: S607 - fixed bash
                check=False, env=env, timeout=60)

        accepted = bootstrap()
        self.assertEqual(accepted.returncode, 0, accepted.stderr)
        head = self.git(clone, "rev-parse", "HEAD")
        for name, content in (("info/attributes", "* text eol=crlf\n"), ("info/attributes", ""),
                              ("info/grafts", ""), ("commondir", ".\n")):
            with self.subTest(name=name, content=content):
                path = clone / ".git" / name
                path.parent.mkdir(exist_ok=True)
                path.write_text(content)
                self.addCleanup(path.unlink, missing_ok=True)
                result = bootstrap()
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn("not a supported Git checkout", result.stderr)
                self.assertEqual(path.read_text(), content)
                path.unlink()
                self.assertEqual(self.git(clone, "symbolic-ref", "-q", "HEAD"), "refs/heads/main")
                self.assertEqual(self.git(clone, "rev-parse", "HEAD"), head)
                self.assertEqual(self.git(clone, "status", "--porcelain", "--untracked-files=all"), "")

    def run_bootstrap(self, clone, *, path=None):
        """scripts/bootstrap.sh --dry-run on an existing copy: runs check_source and stops."""
        env = {"PATH": path or os.environ["PATH"], "HOME": str(clone.parents[2]), "LANG": "en"}
        return subprocess.run(  # noqa: S603 - fixed bash running the repository script on the fixture
            ["bash", str(ROOT / "scripts/bootstrap.sh"), "--dry-run"], capture_output=True, text=True,  # noqa: S607 - fixed bash
            check=False, env=env, timeout=60)

    def test_bootstrap_runs_every_git_command_isolated_from_the_user_and_local_configuration(self):
        clone = self.release_clone()
        path, log = self.recording_git()
        result = self.run_bootstrap(clone, path=path)
        self.assertEqual(result.returncode, 0, result.stderr)
        calls = log.read_text().splitlines()
        self.assertTrue(calls)
        for call in calls:
            self.assertTrue(call.startswith("1|1|"), call)
            for option in self.ISOLATING_OPTIONS + ("protocol.allow=never", "protocol.https.allow=always",
                                                    "http.sslVerify=true", "http.followRedirects=false"):
                self.assertIn(f"-c {option} ", f"{call} ")

    def test_bootstrap_accepts_every_setting_the_menu_update_accepts(self):
        for key, value in self.ACCEPTED_SETTINGS:
            with self.subTest(key=key):
                home, destination = self.fresh_release_clone()
                self.assertEqual(self.adopt_release(home, destination).returncode, 0)
                marker = self.configure_setting(home, destination, key, value)
                proven = self.prove_hook_runs(key, destination, marker, self.bootstrap_controls())
                result = self.run_bootstrap(destination)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stderr, "")
                if proven:
                    self.assertFalse(marker.exists())
                self.assertEqual(self.git(destination, "symbolic-ref", "-q", "HEAD"), "refs/heads/main")

    def test_bootstrap_rejects_unsupported_local_git_settings_and_leaves_the_copy_untouched(self):
        for key in ("core.sshCommand", "core.attributesFile", "include.path", "alias.status", "branch.main.description"):
            with self.subTest(key=key):
                home, destination = self.fresh_release_clone()
                self.assertEqual(self.adopt_release(home, destination).returncode, 0)
                marker = home / "ran"
                hook = home / "hook"
                hook.write_text(f"#!/bin/sh\ntouch {shlex.quote(str(marker))}\n")
                hook.chmod(0o700)
                # A script would break every later Git call of the test as an include: point it nowhere.
                self.git(destination, "config", key, "extra" if key == "include.path" else str(hook))
                head = self.git(destination, "rev-parse", "HEAD")
                result = self.run_bootstrap(destination)
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertIn("local Git settings that the bootstrap does not support", result.stderr)
                self.assertFalse(marker.exists())
                self.assertEqual(self.git(destination, "rev-parse", "HEAD"), head)

    def test_shallow_release_clone_adopted_by_the_installer_updates_to_the_new_release(self):
        # Installer: clone --depth 1 --branch vX.Y.Z -> local main tracking origin; then both the
        # start menu update and bootstrap.sh must move main to the next published commit.
        clone = self.release_clone()
        self.assertEqual(self.git(clone, "symbolic-ref", "-q", "HEAD"), "refs/heads/main")
        self.assertEqual(self.git(clone, "config", "branch.main.remote"), "origin")
        self.assertEqual(self.git(clone, "config", "branch.main.merge"), "refs/heads/main")
        self.assertEqual(self.git(clone, "rev-parse", "HEAD"), self.original)
        self.clone = clone
        latest = self.newer_version()
        status, output, _ = self.run_update("y")
        self.assertEqual(status, 0, output)
        self.assertEqual(self.git(clone, "rev-parse", "refs/heads/main"), latest)
        self.assertEqual(self.git(clone, "rev-parse", "HEAD"), latest)
        self.assertTrue((clone / "new").is_file())
        self.assertEqual(self.actions.read_text(), "apply\nrestart\n")

    def test_shallow_release_clone_adopted_by_the_installer_updates_with_the_bootstrap_commands(self):
        # scripts/bootstrap.sh: fetch --no-tags origin refs/heads/main, is-ancestor, merge --ff-only.
        clone = self.release_clone()
        latest = self.newer_version()
        # The test origin is the local upstream; the commands are the ones of bootstrap.sh.
        self.git(clone, "remote", "set-url", "origin", f"file://{self.upstream}")
        # run_in_group uses Popen, so it bypasses the patched subprocess.run of the update under test.
        fetch = run_in_group(
            ["/usr/bin/git", "-C", str(clone), "fetch", "--no-tags", "--no-recurse-submodules",
             "origin", "refs/heads/main"], timeout=60,
            env={**os.environ, "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null",
                 "GIT_ALLOW_PROTOCOL": "file"})
        self.assertEqual(fetch.returncode, 0, fetch.stderr)
        self.assertEqual(self.git(clone, "rev-parse", "FETCH_HEAD"), latest)
        ancestor = subprocess.run(  # noqa: S603 - absolute Git on the fixture clone
            ["/usr/bin/git", "-C", str(clone), "merge-base", "--is-ancestor", "HEAD", "FETCH_HEAD"],
            capture_output=True, check=False, timeout=60)
        self.assertEqual(ancestor.returncode, 0, ancestor.stderr)
        self.git(clone, "merge", "--ff-only", "--no-overwrite-ignore", "FETCH_HEAD")
        self.assertEqual(self.git(clone, "rev-parse", "refs/heads/main"), latest)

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
        maintenance = ROOT / "shell/modules/startmenu/maintenance.py"
        with patch.object(shell_update, "update") as update:
            self.assertEqual(runpy.run_path(str(maintenance))["execute"]("shell-update", "x"), 2)
            update.assert_not_called()

    def run_menu_update(self, answer, missing_binary, ensure_component, *, thumbnails=True):
        maintenance = ROOT / "shell/modules/startmenu/maintenance.py"
        execute = runpy.run_path(str(maintenance))["execute"]
        with patch.dict(execute.__globals__, {
            "installed_checkout": lambda: self.clone,
            "available": lambda path: Path(path).name != missing_binary,
            "ensure_component": ensure_component,
        }), patch.object(execute.__globals__["exe_thumbnail"], "registered", return_value=thumbnails), \
                using_language("en"), patch("sys.stdout", new=io.StringIO()), \
                patch("builtins.input", return_value=answer):
            return execute("shell-update", "")

    def test_update_does_not_offer_icon_tools_without_exe_thumbnails(self):
        ensure_component = Mock()
        self.assertEqual(self.run_menu_update("n", "icotool", ensure_component, thumbnails=False), 0)
        ensure_component.assert_not_called()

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
        for language, message in (("en", "You are up to date · v0.0.1"), ("es", "Ya estás al día · v0.0.1")):
            with self.subTest(language=language):
                status, output, prompt = self.run_update(language=language)
                self.assertEqual(status, 0, output)
                self.assertIn(message, output)
                prompt.assert_not_called()
                self.assertFalse(any("--no-merges" in args for args in self.calls))
        self.assertEqual(self.git(self.clone, "rev-parse", "HEAD"), self.original)
        self.assertFalse((self.clone / ".git/FETCH_HEAD").exists())

    def run_main_update(self, language="en"):
        config = self.root / "config/swayshell/config.json"
        config.parent.mkdir(parents=True, exist_ok=True)
        config.write_text('{"updateChannel": "main"}')
        return self.run_update(language=language)

    def test_main_groups_changes_by_version_from_installed_to_new(self):
        self.add_commit(self.upstream, "a", "fix: primer cambio")
        self.add_commit(self.upstream, "b", "segundo cambio")
        self.git(self.upstream, "tag", "-d", "v0.0.3")
        self.add_commit(self.upstream, "c", "tercer cambio")
        self.git(self.upstream, "tag", "-d", "v0.0.4")
        self.git(self.upstream, "tag", "v0.0.10")
        self.git(self.upstream, "tag", "v0.0.9-bad")
        self.add_commit(self.upstream, "d", "sin publicar")
        self.git(self.upstream, "tag", "-d", "v0.0.5")
        for language, versions, unreleased in (
                ("en", "Installed version: v0.0.1 → new: v0.0.10 + 1 changes", "Not released yet:"),
                ("es", "Versión instalada: v0.0.1 → nueva: v0.0.10 + 1 cambios", "Sin versión publicada todavía:")):
            with self.subTest(language=language):
                status, output, _ = self.run_main_update(language)
                self.assertEqual(status, 1, output)
                self.assertIn(versions, output)
                lines = output.split("\n")
                start = lines.index(unreleased)
                self.assertEqual(lines[start:start + 7], [
                    unreleased, "  • sin publicar", "v0.0.10:", "  • tercer cambio", "  • segundo cambio",
                    "v0.0.2:", "  • primer cambio"])
                self.assertNotIn("v0.0.9-bad", output)
                self.assertNotIn("v0.0.1:", output)
        self.assertEqual(self.git(self.clone, "rev-parse", "HEAD"), self.original)

    def test_main_without_tags_keeps_flat_change_list(self):
        for tag in self.git(self.upstream, "tag").splitlines():
            self.git(self.upstream, "tag", "-d", tag)
        self.add_commit(self.upstream, "a", "cambio suelto")
        self.git(self.upstream, "tag", "-d", f"v0.0.{self.release_number}")
        status, output, _ = self.run_main_update()
        self.assertEqual(status, 1, output)
        self.assertIn("New changes:\n  • cambio suelto\n", output)
        self.assertNotIn("Installed version", output)
        self.assertNotIn("Not released yet", output)

    def test_up_to_date_without_tags_keeps_plain_message(self):
        for tag in self.git(self.upstream, "tag").splitlines():
            self.git(self.upstream, "tag", "-d", tag)
        status, output, prompt = self.run_main_update()
        self.assertEqual(status, 0, output)
        self.assertIn("You are up to date.\n", output)
        prompt.assert_not_called()

    def window_summary(self):
        """What the progress window would end with after an update in Spanish that applies nothing."""
        directory = task_progress.create("Update", str(self.root))
        with patch.dict(os.environ, {task_progress.TASK_ENV: str(directory)}):
            status, output, _ = self.run_update(language="es")
        self.assertEqual(status, 0, output)
        return task_progress.read(directory)["summary"]

    def test_progress_window_says_it_was_already_up_to_date(self):
        self.assertEqual(self.window_summary(), "Ya estás al día · v0.0.1")

    def test_progress_window_shows_each_step_and_ends_saying_it_restored(self):
        self.newer_version()
        directory = task_progress.create("Update", str(self.root))
        real_cli, steps = shell_update.run_cli, []

        def fail_apply(cli, command, error):
            steps.append(task_progress.read(directory)["status"])
            if len(steps) == 1:
                raise shell_update.UpdateError(error)
            return real_cli(cli, command, error)

        with patch.dict(os.environ, {task_progress.TASK_ENV: str(directory)}), \
                patch.object(shell_update, "run_cli", side_effect=fail_apply), \
                patch("swayshell.task_progress.ask", return_value=True):
            status, output, _ = self.run_update(language="es")
        self.assertEqual(status, 1, output)
        self.assertEqual(steps[0], "Aplicando la configuración…")
        state = task_progress.read(directory)
        self.assertEqual(state["status"], "Restaurando la versión anterior…")
        self.assertEqual(state["summary"], "La actualización ha fallado y se ha restaurado la versión anterior.")
        # The person made no commits: nothing to say about them.
        self.assertEqual(state["notices"], [])
        self.assertNotIn("rama local", output)

    def test_progress_window_warns_about_the_keys_after_restoring(self):
        helper = self.upstream / "scripts/sway-keys.sh"
        helper.parent.mkdir()
        helper.write_text("#!/bin/sh\nexit 2\n")
        self.git(self.upstream, "add", "--", "scripts")
        self.newer_version()
        self.assertEqual(self.run_update("y")[0], 0)
        helper.write_text((ROOT / "scripts/sway-keys.sh").read_text())
        self.git(self.upstream, "add", "--", "scripts")
        self.add_commit(self.upstream, "changed", "panel shortcuts")
        directory = task_progress.create("Update", str(self.root))
        real_cli, calls = shell_update.run_cli, []

        def fail_apply(cli, command, error):
            calls.append(command)
            if len(calls) == 1:
                raise shell_update.UpdateError(error)
            return real_cli(cli, command, error)

        with patch.dict(os.environ, {task_progress.TASK_ENV: str(directory)}), \
                patch.object(shell_update, "run_cli", side_effect=fail_apply), \
                patch("swayshell.task_progress.ask", return_value=True):
            status, output, _ = self.run_update(language="es")
        self.assertEqual(status, 1, output)
        state = task_progress.read(directory)
        self.assertEqual(state["summary"], "La actualización ha fallado y se ha restaurado la versión anterior.")
        notice, = state["notices"]
        self.assertIn("Super+Tab pueden no responder", notice)
        self.assertIn("recarga Sway", notice)

    def test_progress_window_says_it_is_ahead_of_the_stable_release(self):
        self.add_commit(self.clone, "local", "ahead")
        self.assertIn("por delante del último release estable", self.window_summary())

    def test_grouped_change_list_keeps_the_total_cap(self):
        total = shell_update.SUBJECT_LIMIT + 3
        for index in range(total):
            self.add_commit(self.upstream, f"file{index:02d}", f"cambio {index:02d}")
        status, output, _ = self.run_main_update()
        self.assertEqual(status, 1, output)
        self.assertEqual(output.count("• "), shell_update.SUBJECT_LIMIT)
        self.assertIn(f"v0.0.{total + 1}:\n  • cambio {total - 1}", output)
        self.assertIn("v0.0.5:\n  • cambio 03", output)
        self.assertNotIn("v0.0.4:", output)
        self.assertIn("and 3 more", output)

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

    def test_apply_failure_restores_previous_checkout(self):
        self.newer_version()
        cli = self.upstream / "bin/swayshellctl"
        cli.write_text("#!/usr/bin/python3\nraise SystemExit(4)\n")
        self.git(self.upstream, "add", "--", "bin/swayshellctl")
        self.add_commit(self.upstream, "broken", "make apply fail")
        status, output, _ = self.run_update("y")
        self.assertEqual(status, 1, output)
        self.assertIn("swayshellctl apply failed", output)
        self.assertEqual(self.git(self.clone, "rev-parse", "HEAD"), self.original)
        self.assertIn("restored", output)
        self.assertEqual([args[1:] for args in self.calls if args[0] == str(self.cli)],
                         [["apply"], ["--help"], ["restart"]])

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

    def test_stable_uses_semver_and_ignores_development_and_malformed_tags(self):
        release = self.newer_version()
        self.git(self.upstream, "tag", "v2.10.0", release)
        development = self.add_commit(self.upstream, "development", "unreleased work")
        for tag in ("v2.9.99", "v99.0", "v999.0.0-rc1", "v03.0.0", "2.99.0"):
            self.git(self.upstream, "tag", tag, development)
        status, output, _ = self.run_update("y")
        self.assertEqual(status, 0, output)
        self.assertIn("v2.10.0", output)
        self.assertEqual(self.git(self.clone, "rev-parse", "HEAD"), release)

    def test_stable_accepts_annotated_tag_pointing_to_a_commit(self):
        latest = self.newer_version()
        self.git(self.upstream, "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
                 "tag", "-a", "v2.0.0", "-m", "release", latest)
        status, output, _ = self.run_update("y")
        self.assertEqual(status, 0, output)
        self.assertEqual(self.git(self.clone, "rev-parse", "HEAD"), latest)

    def test_stable_without_valid_tags_never_falls_back_to_main(self):
        self.newer_version()
        for tag in self.git(self.upstream, "tag").splitlines():
            self.git(self.upstream, "tag", "-d", tag)
        self.git(self.upstream, "tag", "v9.0.0-preview")
        status, output, prompt = self.run_update("y")
        self.assertEqual(status, 1, output)
        self.assertIn("No stable", output)
        prompt.assert_not_called()
        self.assertEqual(self.git(self.clone, "rev-parse", "HEAD"), self.original)
        self.assertFalse(self.actions.exists())

    def test_stable_rejects_tag_whose_object_is_not_a_commit(self):
        self.newer_version()
        tree = self.git(self.upstream, "rev-parse", "HEAD^{tree}")
        self.git(self.upstream, "tag", "v9.0.0", tree)
        status, output, prompt = self.run_update("y")
        self.assertEqual(status, 1, output)
        prompt.assert_not_called()
        self.assertEqual(self.git(self.clone, "rev-parse", "HEAD"), self.original)

    def test_main_requires_explicit_cli_or_config_selection(self):
        self.newer_version()
        latest = self.add_commit(self.upstream, "development", "development revision")
        self.git(self.upstream, "tag", "-d", f"v0.0.{self.release_number}")
        with using_language("en"), patch("sys.stdout", new=io.StringIO()) as output:
            status = shell_update.main([str(self.clone), "--yes", "--channel", "main"])
        self.assertEqual(status, 0, output.getvalue())
        self.assertIn("channel: main", output.getvalue())
        self.assertEqual(self.git(self.clone, "rev-parse", "HEAD"), latest)
        newer = self.add_commit(self.upstream, "next", "next development")
        self.git(self.upstream, "tag", "-d", f"v0.0.{self.release_number}")
        config = self.root / "config/swayshell/config.json"
        config.parent.mkdir(parents=True)
        config.write_text('{"updateChannel": "main"}')
        status, output, _ = self.run_update("y")
        self.assertEqual(status, 0, output)
        self.assertEqual(self.git(self.clone, "rev-parse", "HEAD"), newer)
        from swayshell.config import validate_config
        self.assertEqual(validate_config({"updateChannel": "main"})["updateChannel"], "main")

    def test_unknown_config_channel_is_rejected_before_fetch(self):
        config = self.root / "config/swayshell/config.json"
        config.parent.mkdir(parents=True)
        config.write_text('{"updateChannel": "other"}')
        status, output, prompt = self.run_update("y")
        self.assertEqual(status, 1, output)
        prompt.assert_not_called()
        self.assertFalse(any("fetch" in args for args in self.calls))

    def test_manual_rollback_does_not_follow_links_in_place_of_state_files(self):
        directory = self.root / "state/swayshell"
        directory.mkdir(parents=True)
        (directory / "resolved.json").write_bytes(b'{"old": true}\n')
        self.newer_version()
        self.assertEqual(self.run_update("y")[0], 0)
        updated = self.git(self.clone, "rev-parse", "HEAD")
        outside = self.root / "outside"
        for name in ("resolved.json", "last-working.json"):
            with self.subTest(name=name):
                path = directory / name
                content = path.read_bytes()
                outside.write_bytes(content)
                path.unlink()
                path.symlink_to(outside)
                status, output = self.rollback()
                self.assertEqual(status, 1, output)
                self.assertEqual(self.git(self.clone, "rev-parse", "HEAD"), updated)
                self.assertEqual(outside.read_bytes(), content)
                path.unlink()
                path.write_bytes(content)

    def test_a_rollback_that_cannot_publish_drops_a_saved_runtime_with_external_code(self):
        directory = self.root / "state/swayshell"
        directory.mkdir(parents=True)
        runtime = directory / "resolved.json"
        runtime.write_bytes(b'{"modules": {"demo": {"external": true}}}\n')
        self.newer_version()
        self.assertEqual(self.run_update("y")[0], 0)
        run_cli = shell_update.run_cli

        def refuse_apply(cli, command, error):
            if command[-1] == "apply":
                raise shell_update.UpdateError(error)
            return run_cli(cli, command, error)

        with patch.object(shell_update, "run_cli", refuse_apply):
            status, output = self.rollback()
        self.assertEqual(status, 0, output)
        self.assertFalse(runtime.exists())

    def test_checkpoint_is_atomic_private_and_manual_rollback_preserves_config(self):
        import stat
        directory = self.root / "state/swayshell"
        directory.mkdir(parents=True)
        runtime = directory / "resolved.json"
        runtime.write_bytes(b'{"old": true}\n')
        config = self.root / "config/swayshell/config.json"
        config.parent.mkdir(parents=True)
        config.write_text('{"lang": "en"}')
        personal = config.read_bytes()
        self.newer_version()
        previous_umask = os.umask(0)
        try:
            status, output, _ = self.run_update("y")
        finally:
            os.umask(previous_umask)
        self.assertEqual(status, 0, output)
        checkpoint = directory / "last-working.json"
        self.assertEqual(json.loads(checkpoint.read_text())["commit"], self.original)
        self.assertEqual(stat.S_IMODE(checkpoint.stat().st_mode), 0o600)
        self.assertFalse(list(directory.glob(".last-working.json.*")))
        runtime.write_bytes(b'{"new": true}\n')
        self.calls.clear()
        with using_language("en"), patch("sys.stdout", new=io.StringIO()) as output:
            status = shell_update.main([str(self.clone), "--rollback", "--yes"])
        self.assertEqual(status, 0, output.getvalue())
        self.assertEqual(self.git(self.clone, "rev-parse", "HEAD"), self.original)
        self.assertEqual(runtime.read_bytes(), b'{"old": true}\n')
        self.assertEqual(config.read_bytes(), personal)
        self.assertFalse(any("fetch" in args for args in self.calls))

    def test_lock_prevents_second_update_and_rollback(self):
        with shell_update.update_lock():
            status, output, prompt = self.run_update("y")
            self.assertEqual(status, 1, output)
            self.assertIn("already running", output)
            prompt.assert_not_called()
            with using_language("en"), patch("sys.stdout", new=io.StringIO()) as rollback_output:
                self.assertEqual(shell_update.update(self.clone, rollback=True, assume_yes=True), 1)
            self.assertIn("already running", rollback_output.getvalue())
        self.assertFalse(any("fetch" in args for args in self.calls))
        self.assertEqual(self.run_update()[0], 0)

    def test_health_and_restart_failures_restore_checkout_and_generated_state(self):
        for action in ("health", "restart"):
            with self.subTest(action=action):
                # A fresh installation starts at the old revision after each recovery.
                if not (self.upstream / "new").exists():
                    self.newer_version()
                cli = self.upstream / "bin/swayshellctl"
                cli.write_text("#!/usr/bin/python3\nimport sys\nfrom pathlib import Path\n"
                               f"Path({str(self.root / 'state/swayshell/resolved.json')!r}).write_text('new')\n"
                               f"raise SystemExit(4 if sys.argv[1] == {action!r} else 0)\n")
                self.git(self.upstream, "add", "bin/swayshellctl")
                module = self.upstream / "shell/modules/clock/module.json"
                if action == "health":
                    original_manifest = module.read_bytes()
                    module.write_text("{}")
                else:
                    module.write_bytes(original_manifest)
                self.git(self.upstream, "add", "shell/modules/clock/module.json")
                self.add_commit(self.upstream, "failure-" + action, "bad release")
                directory = self.root / "state/swayshell"
                directory.mkdir(parents=True, exist_ok=True)
                runtime = directory / "resolved.json"
                runtime.write_bytes(b"old state")
                status, output, _ = self.run_update("y")
                self.assertEqual(status, 1, output)
                self.assertIn("restored", output)
                self.assertEqual(self.git(self.clone, "rev-parse", "HEAD"), self.original)
                self.assertEqual(runtime.read_bytes(), b"old state")

    UNIT = "swayshell-polkit.service"
    OLD_UNIT, NEW_UNIT = b"[Service]\n# old\n", b"[Service]\n# new\n"

    def unit_checkout(self):
        """Install a version with the agent unit; the running process only knows that one."""
        source = self.upstream / "systemd" / self.UNIT
        source.parent.mkdir()
        self.newer_version()
        source.write_bytes(self.OLD_UNIT)
        self.git(self.upstream, "add", "--", "systemd")
        self.add_commit(self.upstream, "units", "add the agent unit")
        self.assertEqual(self.run_update("y")[0], 0)

        config = self.root / "config"
        (config / "swayshell").mkdir(parents=True, exist_ok=True)
        (config / "swayshell/app").symlink_to(self.clone)
        installed = config / "systemd/user" / self.UNIT
        installed.parent.mkdir(parents=True)
        installed.write_bytes(self.OLD_UNIT)
        shipped = {self.UNIT: frozenset({hashlib.sha256(self.OLD_UNIT).hexdigest()})}
        self.enterContext(patch.object(units, "SHIPPED", shipped))
        systemctl = Mock()
        self.enterContext(patch.object(units, "systemctl", systemctl))
        return source, installed, systemctl

    def publish_unit(self, source, installed, code):
        """Publish a new unit; its CLI installs it on restart, as the real one does, and exits `code`."""
        cli = self.upstream / "bin/swayshellctl"
        cli.write_text("#!/usr/bin/python3\nimport sys\nfrom pathlib import Path\n"
                       f"with open({str(self.actions)!r}, 'a') as out:\n"
                       "    out.write(sys.argv[1] + '\\n')\n"
                       "if sys.argv[1] == 'restart':\n"
                       f"    Path({str(installed)!r}).write_bytes({self.NEW_UNIT!r})\n"
                       f"    raise SystemExit({code})\n")
        source.write_bytes(self.NEW_UNIT)
        self.git(self.upstream, "add", "--", "bin/swayshellctl", "systemd")
        self.add_commit(self.upstream, "changed", "change the agent unit")

    def rollback(self):
        with using_language("en"), patch("sys.stdout", new=io.StringIO()) as output:
            status = shell_update.main([str(self.clone), "--rollback", "--yes"])
        return status, output.getvalue()

    def test_a_failed_update_restores_a_unit_the_old_updater_does_not_know(self):
        source, installed, systemctl = self.unit_checkout()
        previous = self.git(self.clone, "rev-parse", "HEAD")
        self.publish_unit(source, installed, code=4)
        status, output, _ = self.run_update("y")
        self.assertEqual(status, 1, output)
        self.assertEqual(self.git(self.clone, "rev-parse", "HEAD"), previous)
        self.assertEqual(installed.read_bytes(), self.OLD_UNIT)
        self.assertEqual([call.args for call in systemctl.call_args_list],
                         [("daemon-reload",), ("is-active", "--quiet", self.UNIT), ("reset-failed", self.UNIT),
                          ("restart", self.UNIT), ("reset-failed", units.MAIN_UNIT)])

    def test_a_signal_while_the_recovery_guard_goes_up_does_not_skip_the_restore(self):
        source, installed, _systemctl = self.unit_checkout()
        previous = self.git(self.clone, "rev-parse", "HEAD")
        self.publish_unit(source, installed, code=4)
        guard, entries = shell_update.recovery_guard, []

        def interrupted():
            entries.append(True)
            if len(entries) == 1:
                raise KeyboardInterrupt
            return guard()

        with patch.object(shell_update, "recovery_guard", side_effect=interrupted):
            status, output, _ = self.run_update("y")
        self.assertEqual(status, 1, output)
        self.assertIn("restored", output)
        self.assertEqual(self.git(self.clone, "rev-parse", "HEAD"), previous)
        self.assertEqual(installed.read_bytes(), self.OLD_UNIT)

    def test_a_real_signal_right_as_the_recovery_starts_does_not_skip_the_restore(self):
        source, installed, _systemctl = self.unit_checkout()
        previous = self.git(self.clone, "rev-parse", "HEAD")
        self.publish_unit(source, installed, code=4)
        guard = shell_update.recovery_guard
        for signum in (signal.SIGTERM, signal.SIGHUP):
            with self.subTest(signum=signum):
                entries, unguarded = [], []

                def signalled(signum=signum, entries=entries):
                    entries.append(True)
                    if len(entries) == 1:
                        # Delivered before any signal is ignored.
                        os.kill(os.getpid(), signum)
                    return guard()

                # Stands for the default action, which would end the process without restoring.
                handler = signal.signal(signum, lambda *_args, seen=unguarded: seen.append(True))
                try:
                    with patch.object(shell_update, "recovery_guard", side_effect=signalled):
                        status, output, _ = self.run_update("y")
                finally:
                    signal.signal(signum, handler)
                self.assertEqual(unguarded, [], output)
                self.assertEqual(status, 1, output)
                self.assertIn("restored", output)
                self.assertEqual(self.git(self.clone, "rev-parse", "HEAD"), previous)
                self.assertEqual(installed.read_bytes(), self.OLD_UNIT)

    def test_a_second_signal_as_the_restore_is_announced_does_not_skip_it(self):
        source, installed, _systemctl = self.unit_checkout()
        previous = self.git(self.clone, "rev-parse", "HEAD")
        self.publish_unit(source, installed, code=4)
        progress, guard = shell_update.progress, shell_update.recovery_guard
        for interrupt_guard in (False, True):
            with self.subTest(retry=interrupt_guard):
                entries = []

                def entering(interrupt=interrupt_guard, entries=entries):
                    entries.append(True)
                    if interrupt and len(entries) == 1:
                        raise KeyboardInterrupt
                    return guard()

                def announce(key):
                    if key == "startmenu.shell_update_restoring":
                        os.kill(os.getpid(), signal.SIGTERM)
                    progress(key)

                with patch.object(shell_update, "recovery_guard", side_effect=entering), \
                        patch.object(shell_update, "progress", side_effect=announce):
                    status, output, _ = self.run_update("y")
                self.assertEqual(status, 1, output)
                self.assertEqual(output.count("Restoring the previous version…"), 1, output)
                self.assertIn("restored", output)
                self.assertEqual(self.git(self.clone, "rev-parse", "HEAD"), previous)
                self.assertEqual(installed.read_bytes(), self.OLD_UNIT)

    def test_update_and_rollback_as_root_are_refused_by_every_entry_point(self):
        self.newer_version()
        self.calls.clear()
        for flags in (["--yes"], ["--rollback", "--yes"]):
            with self.subTest(flags=flags), using_language("en"), patch("os.geteuid", return_value=0), \
                    patch("sys.stdout", new=io.StringIO()) as output:
                self.assertEqual(shell_update.main([str(self.clone), *flags]), 1)
                self.assertIn("as root", output.getvalue())
        self.assertEqual(self.calls, [])
        self.assertFalse((self.root / "state").exists())
        self.assertEqual(self.git(self.clone, "rev-parse", "HEAD"), self.original)

    def test_a_systemctl_failure_while_restoring_keeps_the_restored_unit(self):
        source, installed, systemctl = self.unit_checkout()
        previous = self.git(self.clone, "rev-parse", "HEAD")
        self.publish_unit(source, installed, code=4)
        for failing in ("daemon-reload", "restart"):
            with self.subTest(failing=failing):
                def fail(*args, failing=failing):
                    if args[0] == failing:
                        raise ConfigError(f"{failing} broke")

                systemctl.side_effect = fail
                status, output, _ = self.run_update("y")
                self.assertEqual(status, 1, output)
                self.assertEqual(self.git(self.clone, "rev-parse", "HEAD"), previous)
                # Never back to the unit of the abandoned version.
                self.assertEqual(installed.read_bytes(), self.OLD_UNIT)
                self.assertIn(f"{failing} broke", output)
                self.assertIn("Automatic rollback failed", output)
                self.assertEqual(self.actions.read_text().splitlines()[-1], "restart")

    def test_a_manual_rollback_brings_the_installed_unit_back(self):
        source, installed, systemctl = self.unit_checkout()
        previous = self.git(self.clone, "rev-parse", "HEAD")
        self.publish_unit(source, installed, code=0)
        status, output, _ = self.run_update("y")
        self.assertEqual(status, 0, output)
        self.assertEqual(installed.read_bytes(), self.NEW_UNIT)
        status, output = self.rollback()
        self.assertEqual(status, 0, output)
        # The saved runtime is published again before the restart: it predates later changes.
        self.assertEqual(self.actions.read_text().splitlines()[-2:], ["apply", "restart"])
        self.assertEqual(self.git(self.clone, "rev-parse", "HEAD"), previous)
        self.assertEqual(installed.read_bytes(), self.OLD_UNIT)
        self.assertIn(f"User unit updated: {self.UNIT}", output)

        # Units that cannot be reloaded are reported, and the restored version is still restarted.
        systemctl.side_effect = ConfigError("no user bus")
        self.actions.write_text("")
        status, output = self.rollback()
        self.assertEqual(status, 1, output)
        self.assertIn("no user bus", output)
        self.assertEqual(self.actions.read_text().splitlines()[-1], "restart")

    def test_rollback_warns_when_the_restored_key_helper_cannot_open_the_panels(self):
        helper = self.upstream / "scripts/sway-keys.sh"
        current = (ROOT / "scripts/sway-keys.sh").read_text()
        self.newer_version()

        def publish(code, subject):
            helper.parent.mkdir(exist_ok=True)
            helper.write_text(code)
            self.git(self.upstream, "add", "--", "scripts")
            self.add_commit(self.upstream, "changed", subject)
            status, output, _ = self.run_update("y")
            self.assertEqual(status, 0, output)

        publish("#!/bin/sh\nexit 2\n", "old key helper")
        publish(current, "panel shortcuts")
        status, output = self.rollback()
        self.assertEqual(status, 0, output)
        self.assertIn(f"Run {self.clone / 'scripts/install.sh'} again and reload Sway", output)

        # No warning when the restored version opens the panels too.
        publish(current, "panel shortcuts again")
        publish(current + "# newer\n", "newer helper")
        status, output = self.rollback()
        self.assertEqual(status, 0, output)
        self.assertNotIn("reload Sway", output)

    def test_rollback_without_checkpoint_is_reported(self):
        with using_language("en"), patch("sys.stdout", new=io.StringIO()) as output:
            self.assertEqual(shell_update.update(self.clone, rollback=True, assume_yes=True), 1)
        self.assertIn("No valid last working version", output.getvalue())

    def test_menu_explicit_development_and_rollback_actions(self):
        maintenance = ROOT / "shell/modules/startmenu/maintenance.py"
        execute = runpy.run_path(str(maintenance))["execute"]
        with patch.object(shell_update, "update", return_value=0) as update:
            self.assertEqual(execute("shell-update-main", ""), 0)
            self.assertEqual(update.call_args.kwargs["channel"], "main")
            self.assertEqual(execute("shell-rollback", ""), 0)
            self.assertTrue(update.call_args.kwargs["rollback"])

    def test_state_replace_failure_preserves_checkpoint_and_checkout(self):
        self.newer_version()
        directory = self.root / "state/swayshell"
        directory.mkdir(parents=True)
        checkpoint = directory / "last-working.json"
        checkpoint.write_bytes(b"previous checkpoint")
        with patch.object(shell_update.os, "replace", side_effect=OSError("cannot replace")):
            status, output, _ = self.run_update("y")
        self.assertEqual(status, 1, output)
        self.assertEqual(checkpoint.read_bytes(), b"previous checkpoint")
        self.assertFalse(list(directory.glob(".last-working.json.*")))
        self.assertEqual(self.git(self.clone, "rev-parse", "HEAD"), self.original)
        self.assertFalse(self.actions.exists())

    def test_published_tag_change_after_preview_cannot_change_authorized_commit(self):
        authorized = self.newer_version()
        tag = f"v0.0.{self.release_number}"

        def move_tag(_message):
            newer = self.add_commit(self.upstream, "later", "later work")
            self.git(self.upstream, "tag", "-f", tag, newer)
            return "y"

        with using_language("en"), patch("sys.stdout", new=io.StringIO()) as output, \
                patch("builtins.input", side_effect=move_tag):
            self.assertEqual(shell_update.update(self.clone), 0, output.getvalue())
        self.assertEqual(self.git(self.clone, "rev-parse", "HEAD"), authorized)

    def test_rollback_decline_leaves_checkout_and_checkpoint_unchanged(self):
        self.newer_version()
        self.assertEqual(self.run_update("y")[0], 0)
        current = self.git(self.clone, "rev-parse", "HEAD")
        checkpoint = self.root / "state/swayshell/last-working.json"
        saved = checkpoint.read_bytes()
        with using_language("en"), patch("sys.stdout", new=io.StringIO()), \
                patch("builtins.input", return_value="n") as prompt:
            self.assertEqual(shell_update.update(self.clone, rollback=True), 1)
        prompt.assert_called_once()
        self.assertEqual(self.git(self.clone, "rev-parse", "HEAD"), current)
        self.assertEqual(checkpoint.read_bytes(), saved)

    def test_manual_rollback_refuses_dirty_checkout_without_erasing_changes(self):
        self.newer_version()
        self.assertEqual(self.run_update("y")[0], 0)
        current = self.git(self.clone, "rev-parse", "HEAD")
        (self.clone / "first").write_text("personal edit")
        with using_language("en"), patch("sys.stdout", new=io.StringIO()) as output:
            self.assertEqual(shell_update.update(self.clone, rollback=True, assume_yes=True), 1)
        self.assertIn("working tree", output.getvalue())
        self.assertEqual((self.clone / "first").read_text(), "personal edit")
        self.assertEqual(self.git(self.clone, "rev-parse", "HEAD"), current)

    def published_copy(self):
        """Replace the clone by what `bootstrap.sh --from-file` publishes: the release tree without .git."""
        (self.upstream / "VERSION").write_text(f"0.0.{self.release_number + 1}\n")
        (self.upstream / ".gitignore").write_text("__pycache__/\n")
        self.git(self.upstream, "add", "--", "VERSION", ".gitignore")
        self.original = self.add_commit(self.upstream, "published", "published release")
        home = self.root / "home"
        share = home / ".local/share"
        share.mkdir(parents=True)
        self.enterContext(patch.dict(os.environ, {"HOME": str(home)}))
        archive = self.root / "release.tar"
        self.git(self.upstream, "archive", "--format=tar", "--prefix=swayshell-src/", "-o", str(archive), "HEAD")
        with tarfile.open(archive) as source:
            source.extractall(share, filter="data")
        self.clone = share / "swayshell-src"
        self.cli = self.clone / "bin/swayshellctl"

    def snapshot(self):
        result = {}
        for item in sorted(self.clone.parent.rglob("*")):
            info = item.lstat()
            content = os.readlink(item) if item.is_symlink() else item.read_bytes() if item.is_file() else None
            result[str(item.relative_to(self.clone.parent))] = (info.st_mode, info.st_ino, content)
        return result

    def siblings(self):
        return sorted(item.name for item in self.clone.parent.iterdir())

    def test_published_copy_without_git_updates_and_can_roll_back(self):
        self.published_copy()
        (self.clone / "lib/__pycache__").mkdir(exist_ok=True)
        (self.clone / "lib/__pycache__/x.pyc").write_bytes(b"cache")
        self.assertTrue(shell_update.available(self.clone))
        latest = self.newer_version()
        status, output, prompt = self.run_update("y")
        self.assertEqual(status, 0, output)
        prompt.assert_called_once()
        self.assertEqual(self.git(self.clone, "rev-parse", "HEAD"), latest)
        self.assertEqual(self.siblings(), ["swayshell-src"])
        self.assertTrue((self.clone / "lib/__pycache__/x.pyc").is_file())
        shell_update.checkout_state(shell_update.locate(self.clone))
        with using_language("en"), patch("sys.stdout", new=io.StringIO()) as rolled:
            self.assertEqual(shell_update.update(self.clone, rollback=True, assume_yes=True), 0, rolled.getvalue())
        self.assertEqual(self.git(self.clone, "rev-parse", "HEAD"), self.original)

    def test_published_copy_is_untouched_on_decline_or_without_network(self):
        self.published_copy()
        self.newer_version()
        before = self.snapshot()
        status, output, prompt = self.run_update("n")
        self.assertEqual(status, 1, output)
        prompt.assert_called_once()
        self.assertEqual(self.snapshot(), before)
        self.upstream.rename(self.root / "offline")
        status, output, prompt = self.run_update("y")
        self.assertEqual(status, 1, output)
        prompt.assert_not_called()
        self.assertIn("official swayshell repository", output)
        self.assertNotIn("not published", output)
        self.assertEqual(self.snapshot(), before)

    def test_published_copy_is_untouched_when_a_state_file_is_a_link(self):
        self.published_copy()
        self.newer_version()
        (self.clone / "first").write_text("personal edit")
        directory = self.root / "state/swayshell"
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        outside = self.root / "outside.json"
        outside.write_bytes(b"untouched")
        before = self.snapshot()
        for name in ("resolved.json", "last-working.json"):
            with self.subTest(name=name):
                link = directory / name
                link.unlink(missing_ok=True)
                link.symlink_to(outside)
                status, output, _ = self.run_update("y")
                self.assertEqual(status, 1, output)
                self.assertEqual(self.snapshot(), before)
                self.assertEqual(outside.read_bytes(), b"untouched")
                link.unlink()

    def test_published_copy_of_an_unpublished_version_is_told_how_to_get_out(self):
        self.published_copy()
        self.newer_version()
        self.git(self.upstream, "tag", "v0.0.10", "HEAD")
        self.git(self.upstream, "tag", "v9.0.0-rc1", "HEAD")
        (self.clone / "VERSION").write_text("0.0.99\n")
        before = self.snapshot()
        script = self.clone / "scripts/bootstrap.sh"
        for language, expected in (("en", "not published"), ("es", "no está publicada")):
            with self.subTest(language=language):
                status, output, prompt = self.run_update("y", language=language)
                self.assertEqual(status, 1, output)
                self.assertIn(expected, output)
                self.assertIn(f"bash {script} --release v0.0.10\n", output)
                prompt.assert_not_called()
                self.assertEqual(self.snapshot(), before)

    def test_up_to_date_published_copy_with_changes_is_not_told_it_will_be_moved(self):
        self.published_copy()
        (self.clone / "first").write_text("personal edit")
        before = self.snapshot()
        status, output, prompt = self.run_update("y")
        self.assertEqual(status, 0, output)
        self.assertIn("  • first\n", output)
        self.assertNotIn("is kept next to", output)
        prompt.assert_not_called()
        self.assertEqual(self.snapshot(), before)

    def test_apply_failure_after_adopting_restores_the_release_and_keeps_the_previous_folder(self):
        self.published_copy()
        (self.clone / "first").write_text("personal edit")
        cli = self.upstream / "bin/swayshellctl"
        cli.write_text("#!/usr/bin/python3\nraise SystemExit(4)\n")
        self.git(self.upstream, "add", "--", "bin/swayshellctl")
        self.add_commit(self.upstream, "broken", "make apply fail")
        status, output, _ = self.run_update("y")
        self.assertEqual(status, 1, output)
        self.assertIn("swayshellctl apply failed", output)
        self.assertIn("restored", output)
        self.assertEqual(self.git(self.clone, "rev-parse", "HEAD"), self.original)
        shell_update.checkout_state(shell_update.locate(self.clone))
        backup, = (item for item in self.clone.parent.iterdir() if item != self.clone)
        self.assertIn(str(backup), output)
        self.assertEqual((backup / "first").read_text(), "personal edit")
        self.assertEqual([args[1:] for args in self.calls if args[0] == str(self.cli)],
                         [["apply"], ["--help"], ["restart"]])

    def test_published_copy_with_changes_is_preserved_whole_and_announced(self):
        self.published_copy()
        self.newer_version()
        outside = self.root / "outside"
        outside.write_text("not ours")
        (self.clone / "first").write_text("personal edit")
        (self.clone / "published").unlink()
        (self.clone / "published").symlink_to(outside)
        (self.clone / "notes\x1b[31m.txt").write_text("mine")
        self.clone.chmod(0o750)
        before = self.snapshot()
        status, output, _ = self.run_update("n")
        self.assertEqual(status, 1, output)
        for name in ("first", "published", "notes.txt"):
            self.assertIn(f"  • {name}\n", output)
        self.assertIn("is kept next to", output)
        self.assertNotIn("\x1b", output)
        self.assertEqual(self.snapshot(), before)
        directory = task_progress.create("Update", str(self.root))
        with patch.dict(os.environ, {task_progress.TASK_ENV: str(directory)}), \
                patch("swayshell.task_progress.ask", return_value=True):
            status, output, _ = self.run_update("y")
        self.assertEqual(status, 0, output)
        backup, = (item for item in self.clone.parent.iterdir() if item != self.clone)
        self.assertTrue(backup.name.startswith("swayshell-src.previous."), backup.name)
        self.assertIn(str(backup), output)
        notice, = task_progress.read(directory)["notices"]
        self.assertIn(str(backup), notice)
        self.assertEqual((backup / "first").read_text(), "personal edit")
        self.assertEqual(os.readlink(backup / "published"), str(outside))
        self.assertEqual((backup / "notes\x1b[31m.txt").read_text(), "mine")
        self.assertFalse((backup / ".git").exists())
        self.assertEqual(outside.read_text(), "not ours")
        self.assertFalse((self.clone / "published").is_symlink())
        self.assertEqual(stat.S_IMODE(self.clone.stat().st_mode), 0o750)
        shell_update.checkout_state(shell_update.locate(self.clone))

    def test_interrupted_or_failed_swap_keeps_the_published_copy(self):
        self.published_copy()
        self.newer_version()
        (self.clone / "first").write_text("personal edit")
        before = self.snapshot()
        real = os.rename
        for failure in (OSError("busy"), KeyboardInterrupt()):
            with self.subTest(failure=type(failure).__name__):
                calls = []

                def rename(source, target, *, failure=failure, calls=calls):
                    calls.append(target)
                    if len(calls) == 3:  # .git into the new tree, old tree away, new tree in.
                        raise failure
                    return real(source, target)

                with patch.object(shell_update.os, "rename", side_effect=rename):
                    status, output, _ = self.run_update("y")
                self.assertEqual(status, 1, output)
                self.assertEqual(len(calls), 4, calls)
                self.assertEqual(self.snapshot(), before)

    def test_termination_right_after_the_swap_still_says_where_the_copy_went(self):
        self.published_copy()
        self.newer_version()
        (self.clone / "first").write_text("personal edit")
        guard, swaps = shell_update.recovery_guard, []

        @contextmanager
        def swap_then_interrupt():
            with guard():
                yield
            if not swaps:
                swaps.append(True)
                os.kill(os.getpid(), signal.SIGINT)

        previous = signal.signal(signal.SIGINT, signal.default_int_handler)
        try:
            with patch.object(shell_update, "recovery_guard", swap_then_interrupt):
                status, output, _ = self.run_update("y")
        finally:
            signal.signal(signal.SIGINT, previous)
        self.assertEqual(status, 1, output)
        backup, = (item for item in self.clone.parent.iterdir() if item != self.clone)
        self.assertEqual((backup / "first").read_text(), "personal edit")
        self.assertIn(str(backup), output)

    def test_published_copy_edited_during_the_prompt_is_not_replaced(self):
        self.published_copy()
        self.newer_version()

        def edit(_message):
            (self.clone / "first").write_text("late edit")
            return "y"

        with using_language("en"), patch("sys.stdout", new=io.StringIO()) as output, \
                patch("builtins.input", side_effect=edit):
            self.assertEqual(shell_update.update(self.clone), 1, output.getvalue())
        self.assertIn("changed during the update", output.getvalue())
        self.assertEqual((self.clone / "first").read_text(), "late edit")
        self.assertEqual(self.siblings(), ["swayshell-src"])
        self.assertFalse((self.clone / ".git").exists())

    def test_published_copy_is_only_adopted_from_the_official_place_with_a_version(self):
        self.published_copy()
        self.newer_version()
        version = self.clone / "VERSION"
        published = version.read_text()
        for content in ("main\n", "0.0.1\nextra\n", "1.0\n", "0.0.1" + "0" * 100):
            with self.subTest(content=content[:12]):
                version.write_text(content)
                self.assertFalse(shell_update.available(self.clone))
        version.unlink()
        target = self.root / "version"
        target.write_text(published)
        version.symlink_to(target)
        self.assertFalse(shell_update.available(self.clone))
        version.unlink()
        version.write_text(published)
        (self.clone / ".git").symlink_to(self.root / "missing")
        self.assertFalse(shell_update.available(self.clone))
        (self.clone / ".git").unlink()
        elsewhere = self.clone.rename(self.root / "elsewhere")
        self.assertFalse(shell_update.available(elsewhere))
        self.clone.symlink_to(elsewhere)
        self.assertFalse(shell_update.available(self.clone))

    def test_published_copy_without_checkpoint_reports_no_checkpoint(self):
        self.published_copy()
        with using_language("en"), patch("sys.stdout", new=io.StringIO()) as output:
            self.assertEqual(shell_update.update(self.clone, rollback=True, assume_yes=True), 1)
        self.assertIn("No valid last working version", output.getvalue())
        self.assertFalse((self.clone / ".git").exists())

    def test_public_cli_parses_and_dispatches_update_and_rollback(self):
        cli = runpy.run_path(str(ROOT / "bin/swayshellctl"))
        for flags, channel, rollback in ((["--channel", "main"], "main", False),
                                          (["--rollback"], None, True), ([], None, False)):
            with self.subTest(flags=flags), patch("sys.argv", ["swayshellctl", "update", "--yes", *flags]):
                args = cli["parse_args"]()
                with patch.object(shell_update, "update", return_value=0) as update:
                    self.assertEqual(cli["execute"](args, self.root / "config"), 0)
                self.assertEqual(update.call_args.kwargs,
                                 {"assume_yes": True, "channel": channel, "rollback": rollback})
