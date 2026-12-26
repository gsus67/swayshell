"""SDDM opt-in tests: temporary files and injected runners only."""

import ast
import io
import json
import os
import pwd
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tests.unit import profile_env  # noqa: F401 - throwaway profile

sys.path.insert(0, str(ROOT / "shell/modules/startmenu"))
from tests.unit.probe_process import run_in_group

import security


class SecurityTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.directory = self.root / "sddm.conf.d"
        self.directory.mkdir(mode=0o755)
        self.sessions = self.root / "sessions"
        self.sessions.mkdir(mode=0o755)
        (self.sessions / "sway.desktop").write_text("[Desktop Entry]\n")
        (self.sessions / "sway.desktop").chmod(0o644)
        self.shells = self.root / "shells"
        self.shells.write_text("# Login shells\n/bin/bash\n/bin/zsh\n/usr/sbin/nologin\n/bin/false\n")
        self.enterContext(patch.dict(os.environ, {"PKEXEC_UID": "1000"}))
        self.target = self.directory / security.DROPIN.name
        self.user = pwd.getpwuid(os.getuid()).pw_name
        self.namespace = {"__name__": "test_helper"}
        exec(compile(security.ROOT_HELPER, "<privileged-helper>", "exec"), self.namespace)  # noqa: S102 - repository code

    def configure(self, action="enable", user="alice", session="sway.desktop"):
        with patch.object(pwd, "getpwnam", return_value=SimpleNamespace(pw_uid=1000, pw_shell="/bin/bash")):
            return self.namespace["configure"](action, user, session, directory=self.directory,
                                               roots=(self.sessions,), owner=os.getuid(), shells=self.shells)

    def test_default_is_off_and_sessions_are_listed(self):
        state = security.probe(dropin=self.target, roots=(self.sessions,))
        self.assertFalse(state["enabled"])
        self.assertEqual(state["sessions"], ["sway.desktop"])
        self.assertEqual(state["user"], self.user)

    def probe_account(self, uid=1000, shell="/bin/bash"):
        account = SimpleNamespace(pw_name="alice", pw_uid=uid, pw_shell=shell)
        with patch.object(pwd, "getpwuid", return_value=account):
            return security.probe(dropin=self.target, roots=(self.sessions,), shells=self.shells)

    def test_probe_accepts_regular_accounts_with_listed_login_shells(self):
        self.shells.write_text("# Login shells\n\n  /bin/bash  \n/bin/zsh\n")
        for uid in (1000, 1001):
            for shell in ("/bin/bash", "/bin/zsh"):
                with self.subTest(uid=uid, shell=shell):
                    state = self.probe_account(uid, shell)
                    self.assertTrue(state["canEnable"])
                    self.assertEqual(state["reason"], "")
                    self.assertEqual(state["user"], "alice")

    def test_ineligible_accounts_cannot_enable_but_can_disable(self):
        self.configure()
        self.shells.write_text(self.shells.read_text() + "bash\n# /bin/commented\n")
        cases = [(0, "/bin/bash", "security.invalid_account"),
                 (999, "/bin/bash", "security.invalid_account")]
        cases += [(1000, shell, "security.invalid_shell") for shell in
                  ("/usr/sbin/nologin", "/bin/false", "/bin/unknown", "bash", "", "/bin/commented")]
        for uid, shell, reason in cases:
            with self.subTest(uid=uid, shell=shell):
                state = self.probe_account(uid, shell)
                self.assertFalse(state["canEnable"])
                self.assertEqual(state["reason"], reason)
                self.assertTrue(state["enabled"])
                runner = Mock(return_value=SimpleNamespace(returncode=0))
                self.assertEqual(security.change("enable", "alice", "sway.desktop",
                                                 state=state, runner=runner), reason)
                runner.assert_not_called()
                self.assertEqual(security.change("disable", "", "", state=state, runner=runner), "")
                launched = runner.call_args.args[0]
                self.assertEqual(launched[launched.index("--") + 1:],
                                 ["/usr/bin/pkexec", "/usr/bin/python3", "-I", "-c", security.ROOT_HELPER,
                                  "disable", "", ""])
                self.configure("disable", "", "")
                self.assertFalse(self.target.exists())
                self.configure()
                for language in ("en", "es"):
                    self.assertTrue(json.loads((ROOT / f"i18n/{language}.json").read_text())[reason])

    def test_probe_fails_closed_when_shells_cannot_be_read(self):
        account = SimpleNamespace(pw_name="alice", pw_uid=1000, pw_shell="/bin/bash")
        for error in (OSError("unreadable"), UnicodeError("invalid encoding")):
            shells = Mock(read_text=Mock(side_effect=error))
            with self.subTest(error=error), patch.object(pwd, "getpwuid", return_value=account):
                state = security.probe(dropin=self.target, roots=(self.sessions,), shells=shells)
                self.assertFalse(state["canEnable"])
                self.assertEqual(state["reason"], "security.invalid_shell")

    def assert_state_unknown(self, error, dropin=None):
        with self.assertRaises(error):
            security.probe(dropin=dropin or self.target, roots=(self.sessions,), shells=self.shells)

    def test_probe_does_not_report_an_unreadable_dropin_as_disabled(self):
        for error in (PermissionError("denied"), IsADirectoryError("directory"), OSError("io"),
                      UnicodeError("invalid encoding")):
            dropin = Mock(is_symlink=Mock(return_value=False), read_text=Mock(side_effect=error))
            with self.subTest(error=error):
                self.assert_state_unknown(type(error), dropin)

    def test_probe_does_not_report_a_foreign_dropin_as_disabled(self):
        for content in ("", "[Autologin]\nUser=someone\n", security.MARKER + "unrelated\n"):
            self.target.write_text(content)
            with self.subTest(content=content):
                self.assert_state_unknown(ValueError)
        self.target.unlink()
        foreign = self.root / "foreign"
        foreign.write_text(security.MARKER + "[Autologin]\nUser=alice\n")
        for destination in (foreign, self.root / "absent"):
            self.target.symlink_to(destination)
            with self.subTest(destination=destination.name):
                self.assert_state_unknown(ValueError)
            self.target.unlink()

    def test_disabling_does_not_depend_on_reading_the_state(self):
        runner = Mock(return_value=SimpleNamespace(returncode=0))
        for error in (PermissionError("denied"), ValueError("foreign"), UnicodeError("encoding")):
            with self.subTest(error=error), patch.object(security, "probe", side_effect=error) as probe:
                self.assertEqual(security.change("disable", "", "", runner=runner), "")
                probe.assert_not_called()
                args = runner.call_args.args[0]
                self.assertEqual(args[args.index("--") + 6:], ["disable", "", ""])

    def test_probe_fails_closed_when_account_is_missing(self):
        with patch.object(pwd, "getpwuid", side_effect=KeyError("missing")):
            state = security.probe(dropin=self.target, roots=(self.sessions,), shells=self.shells)
        self.assertFalse(state["canEnable"])
        self.assertEqual(state["reason"], "security.invalid_account")
        self.assertEqual(state["user"], "")

    def test_enable_and_disable_only_owned_dropin(self):
        foreign = self.directory / "system.conf"
        foreign.write_text("# untouched\n")
        self.configure()
        self.assertEqual(self.target.read_text(), security.MARKER +
                         "[Autologin]\nUser=alice\nSession=sway.desktop\nRelogin=false\n")
        self.assertEqual(self.target.stat().st_mode & 0o777, 0o644)
        self.assertTrue(security.probe(dropin=self.target, roots=(self.sessions,))["enabled"])
        self.configure("disable", "", "")
        self.assertFalse(self.target.exists())
        self.assertEqual(foreign.read_text(), "# untouched\n")
        self.configure("disable", "", "")

    def test_refuses_foreign_modified_and_symlink_files(self):
        for content in ("[Autologin]\nUser=someone\n", security.MARKER + "unrelated\n"):
            self.target.write_text(content)
            for action in ("enable", "disable"):
                with self.assertRaises(ValueError):
                    self.configure(action)
                self.assertEqual(self.target.read_text(), content)
        self.target.unlink()
        foreign = self.root / "foreign"
        foreign.write_text("keep")
        self.target.symlink_to(foreign)
        with self.assertRaises(ValueError):
            self.configure("disable")
        self.assertEqual(foreign.read_text(), "keep")

    def test_revalidates_users_and_sessions_in_privileged_program(self):
        for user, session in (("alice\nUser=root", "sway.desktop"), ("alice", "../sway.desktop"),
                              ("alice", "absent.desktop"), ("alice", "sway.desktop\nRelogin=true")):
            with self.subTest(user=user, session=session), self.assertRaises(ValueError):
                self.configure(user=user, session=session)
        with (patch.object(pwd, "getpwnam", return_value=SimpleNamespace(pw_uid=0)),
              self.assertRaises(ValueError)):
            self.namespace["configure"]("enable", "root", "sway.desktop")
        self.assertFalse(self.target.exists())

    def test_privileged_helper_requires_callers_regular_login_account(self):
        for caller, uid, shell in (("1001", 1000, "/bin/bash"), ("999", 999, "/bin/bash"),
                                    ("0", 0, "/bin/bash"), ("", 1000, "/bin/bash"),
                                    ("invalid", 1000, "/bin/bash"), ("-1000", 1000, "/bin/bash"),
                                    ("1000", 1000, "/usr/sbin/nologin"),
                                    ("1000", 1000, "/bin/false"), ("1000", 1000, "/bin/unknown")):
            with self.subTest(caller=caller, uid=uid, shell=shell), \
                    patch.dict(os.environ, {"PKEXEC_UID": caller}), \
                    patch.object(pwd, "getpwnam", return_value=SimpleNamespace(pw_uid=uid, pw_shell=shell)):
                with self.assertRaises(ValueError):
                    self.namespace["configure"]("enable", "alice", "sway.desktop",
                                                directory=self.directory, roots=(self.sessions,),
                                                owner=os.getuid(), shells=self.shells)
                self.assertFalse(self.target.exists())

    def test_unsafe_session_and_directory_are_rejected(self):
        (self.sessions / "sway.desktop").chmod(0o666)
        with self.assertRaises(ValueError):
            self.configure()
        (self.sessions / "sway.desktop").chmod(0o644)
        self.directory.chmod(0o777)
        with self.assertRaises(ValueError):
            self.configure()

    def test_session_symlinks_are_not_listed_or_accepted(self):
        (self.sessions / "link.desktop").symlink_to(self.sessions / "sway.desktop")
        self.assertNotIn("link.desktop", security.probe(dropin=self.target, roots=(self.sessions,))["sessions"])
        with self.assertRaises(ValueError):
            self.configure(session="link.desktop")

    def test_atomic_write_failure_preserves_original(self):
        self.configure()
        original = self.target.read_text()
        with patch("os.replace", side_effect=OSError("failed")), self.assertRaises(OSError):
            self.configure(user="bob")
        self.assertEqual(self.target.read_text(), original)
        self.assertEqual(sorted(path.name for path in self.directory.iterdir()), [self.target.name])

    def test_change_uses_fixed_isolated_program_and_pkexec(self):
        runner = Mock(return_value=SimpleNamespace(returncode=0))
        state = {"user": "alice", "sessions": ["sway.desktop"], "canEnable": True}
        self.assertEqual(security.change("enable", "alice", "sway.desktop", runner=runner, state=state), "")
        args = runner.call_args.args[0]
        self.assertEqual(args[:8], ["/usr/bin/systemd-run", "--user", "--wait", "--pipe", "--quiet",
                                    "--collect", "--expand-environment=no", "--service-type=exec"])
        # A named, bounded unit: the deadline can stop it (#288).
        separator = args.index("--")
        self.assertRegex(args[8], r"\A--unit=swayshell-priv-[0-9a-f]{16}\.service\Z")
        self.assertEqual(args[9:separator], ["-p", "RuntimeMaxSec=125", "-p", "TimeoutStopSec=5"])
        self.assertEqual(args[separator + 1:separator + 6],
                         ["/usr/bin/pkexec", "/usr/bin/python3", "-I", "-c", security.ROOT_HELPER])
        self.assertEqual(args[separator + 6:], ["enable", "alice", "sway.desktop"])
        self.assertNotIn("shell", runner.call_args.kwargs)
        runner.return_value.returncode = 126
        self.assertEqual(security.change("disable", "", "", runner=runner, state=state), "security.failed")

    def test_invalid_requests_never_launch_a_process(self):
        runner = Mock()
        state = {"user": "alice", "sessions": ["sway.desktop"], "canEnable": True}
        for user, session in (("bob", "sway.desktop"), ("alice", "absent.desktop"),
                              ("alice", "../sway.desktop")):
            self.assertEqual(security.change("enable", user, session, runner=runner, state=state), "security.invalid")
        runner.assert_not_called()

    def test_failures_before_anything_runs_are_failed_not_uncertain(self):
        # Nothing was started, so the page must not warn that the change may have been applied.
        runner = Mock()
        for failure in (OSError("unreadable"), UnicodeError("bad"), ValueError("bad"), KeyError("user")):
            with self.subTest(failure=failure), patch.object(security, "probe", side_effect=failure):
                # Only enabling reads the state: disabling never depends on it.
                self.assertEqual(security.change("enable", "alice", "sway.desktop", runner=runner),
                                 "security.failed")
        with patch.object(security, "privileged_unit", None):
            self.assertEqual(security.change("disable", "", "", runner=runner, state={}), "security.failed")
        # A state without the keys the request needs.
        self.assertEqual(security.change("enable", "alice", "sway.desktop", runner=runner,
                                         state={"canEnable": True}), "security.failed")
        runner.assert_not_called()

    def test_errors_before_the_launch_are_failed_not_uncertain(self):
        state = {"user": "alice", "sessions": ["sway.desktop"], "canEnable": True}
        for error in (RuntimeError("unexpected"), ValueError("embedded null byte")):
            with self.subTest(error=error):
                runner = Mock(side_effect=error)
                with redirect_stderr(io.StringIO()) as diagnostics:
                    self.assertEqual(security.change("enable", "alice", "sway.desktop",
                                                     runner=runner, state=state), "security.failed")
                runner.assert_called_once()
                self.assertIn(type(error).__name__, diagnostics.getvalue())

    def test_run_client_reports_every_error_after_the_start_as_interrupted(self):
        for error in (RuntimeError("unexpected"), UnicodeDecodeError("utf-8", b"\xff", 0, 1, "bad"),
                      OSError("closed")):
            with self.subTest(error=error), patch.object(security.subprocess, "Popen") as popen:
                process = popen.return_value.__enter__.return_value
                process.communicate.side_effect = error
                with self.assertRaises(security.Interrupted):
                    security.run_client(["x"], stdin=None, stdout=None, stderr=None, timeout=1)
                process.kill.assert_called_once()
        with patch.object(security.subprocess, "Popen") as popen:
            process = popen.return_value.__enter__.return_value
            process.communicate.side_effect = subprocess.TimeoutExpired("x", 1)
            with self.assertRaises(subprocess.TimeoutExpired):
                security.run_client(["x"], stdin=None, stdout=None, stderr=None, timeout=1)
            process.kill.assert_called_once()
        # Nothing was started: the error is the caller's to see as a plain failure.
        with (patch.object(security.subprocess, "Popen", side_effect=ValueError("embedded null byte")),
              self.assertRaises(ValueError)):
            security.run_client(["x"], stdin=None, stdout=None, stderr=None, timeout=1)

    def test_errors_after_the_launch_are_uncertain_not_failed(self):
        state = {"user": "alice", "sessions": ["sway.desktop"], "canEnable": True}
        stopped = SimpleNamespace(returncode=1)
        # The launched client is interrupted, then the stop is refused too.
        runner = Mock(side_effect=[security.Interrupted("RuntimeError: unexpected"), stopped])
        with patch.object(security.privileged_unit, "report_stop_failure") as report, \
                redirect_stderr(io.StringIO()):
            self.assertEqual(security.change("enable", "alice", "sway.desktop", runner=runner, state=state),
                             "security.uncertain")
        report.assert_called_once()
        # Reporting the failed stop breaks after the unit was launched: still not a plain failure.
        runner = Mock(side_effect=[subprocess.TimeoutExpired("x", 1), stopped])
        with patch.object(security.privileged_unit, "report_stop_failure", side_effect=OSError("closed")), \
                redirect_stderr(io.StringIO()):
            self.assertEqual(security.change("enable", "alice", "sway.desktop", runner=runner, state=state),
                             "security.uncertain")

    def test_main_answers_with_json_when_the_change_cannot_start(self):
        output = io.StringIO()
        with patch.object(security, "probe", side_effect=OSError("unreadable")), \
                patch.object(sys, "stdout", output):
            status = security.main(["enable", "alice", "sway.desktop"])
        self.assertEqual(json.loads(output.getvalue()), {"error": "security.failed"})
        self.assertTrue(status)

    def test_process_failures_are_visible_and_translated(self):
        runner = Mock(side_effect=OSError("failed"))
        error = security.change("disable", "", "", runner=runner, state={})
        self.assertEqual(error, "security.failed")
        for language in ("en", "es"):
            self.assertIn(error, json.loads((ROOT / f"i18n/{language}.json").read_text()))


def is_logger_candidate(expr):
    """Whether `expr` is what ruff takes for a logger: `logging`, `log`, or a name ending in `logger`.

    Ruff also resolves the `logging` module through imports and reads its `logger-objects` setting; neither is
    modelled here, only the name heuristic.
    """
    name = expr.id if isinstance(expr, ast.Name) else expr.attr if isinstance(expr, ast.Attribute) else ""
    return name.lower() in {"logging", "log"} or name.lower().endswith("logger")


def logs_traceback(call, caught):
    """Whether `call` is `<logger>.exception(...)` or `<logger>.error(..., exc_info=<truthy>)`, which ruff accepts.

    `exception` counts unless it passes a falsy constant `exc_info`; `error` counts only with a truthy `exc_info`:
    a truthy constant such as `True`, the caught name or `sys.exc_info()`. Other levels do not count.
    """
    if not (isinstance(call.func, ast.Attribute) and is_logger_candidate(call.func.value)):
        return False
    exc_info = next((keyword.value for keyword in call.keywords if keyword.arg == "exc_info"), None)
    if call.func.attr == "exception":
        return not (isinstance(exc_info, ast.Constant) and not exc_info.value)
    return call.func.attr == "error" and exc_info is not None and (
        (isinstance(exc_info, ast.Constant) and bool(exc_info.value))
        or (isinstance(exc_info, ast.Name) and exc_info.id == caught)
        or (isinstance(exc_info, ast.Call) and ast.unparse(exc_info.func) == "sys.exc_info"))


def ruff_exemptions(handler):
    """Why ruff (BLE001) leaves the handler alone: {"reraises"} and/or {"logs"}; empty when it flags it.

    Counts a bare `raise`, `raise <the caught name>` and `raise ... from <the caught name>` (ruff still flags
    `raise Other()` without that cause), and a statement `logging.exception(...)` or
    `logging.error(..., exc_info=True)` (see `logs_traceback`). Like ruff, it does not look into nested `try`
    statements (`Try` and `TryStar`) or nested scopes: a `raise` or a log call there leaves the handler flagged,
    so such a handler needs its `noqa`.
    """

    def is_caught(expr):
        return handler.name is not None and isinstance(expr, ast.Name) and expr.id == handler.name

    kinds = set()
    pending = list(handler.body)
    while pending:
        node = pending.pop()
        if isinstance(node, ast.Raise) and (node.exc is None or is_caught(node.exc) or is_caught(node.cause)):
            kinds.add("reraises")
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Call) and logs_traceback(
                node.value, handler.name):
            kinds.add("logs")
        if not isinstance(node, (ast.Try, ast.TryStar, ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda,
                                 ast.ClassDef)):
            pending.extend(ast.iter_child_nodes(node))
    return kinds


def justification_problem(line, exemptions):
    """What is wrong with the comment on an `except` line, or "" when it states the right reason.

    A handler ruff exempts takes `# reraises - <reason>` or `# logs - <reason>`, the one that is true of it, and
    no `noqa` (it would be unused, RUF100); a handler ruff flags takes `# noqa: BLE001 - <reason>`.
    """
    if not exemptions:
        return "" if re.search(r"# noqa: BLE001 - \S", line) else "needs `# noqa: BLE001 - <reason>`"
    if "noqa" in line:
        return "has a noqa that ruff would report as unused"
    label = re.search(r"# (reraises|logs) - \S", line)
    if label is None:
        return "needs `# reraises - <reason>` or `# logs - <reason>`"
    if label.group(1) not in exemptions:
        return f"says `{label.group(1)}` but the handler only {' and '.join(sorted(exemptions))}"
    return ""


class RuffExemptionModelTests(unittest.TestCase):
    """The model of ruff's BLE001 exemption used by the handler test below, one handler per case."""

    @staticmethod
    def handler(body, name="error"):
        source = f"try:\n    pass\nexcept Exception as {name}:\n" + "".join(
            f"    {line}\n" for line in body.splitlines())
        return next(node for node in ast.walk(ast.parse(source)) if isinstance(node, ast.ExceptHandler))

    def test_exempt_handlers(self):
        for body in ("raise", "raise error", "raise Other() from error", "logging.exception('x')",
                     "log.exception('x')", "self.logger.exception('x')", "logging.exception('x', exc_info=True)",
                     "logging.error('x', exc_info=True)", "logger.error('x', exc_info=error)",
                     "logger.error('x', exc_info=sys.exc_info())", "if error:\n    logging.exception('x')"):
            with self.subTest(body=body):
                self.assertTrue(ruff_exemptions(self.handler(body)))

    def test_flagged_handlers(self):
        for body in ("pass", "raise Other()", "logging.error('x')", "logging.error('x', exc_info=False)",
                     "logging.warning('x', exc_info=True)", "logging.exception('x', exc_info=False)",
                     "print('x', exc_info=True)", "audit.exception('x')", "unrelated.error('x', exc_info=True)",
                     "logger.error('x', exc_info=other)",
                     "try:\n    logging.exception('x')\nexcept OSError:\n    pass",
                     "def inner():\n    logging.exception('x')", "callback = lambda: logging.exception('x')"):
            with self.subTest(body=body):
                self.assertFalse(ruff_exemptions(self.handler(body)))

    def test_exemption_kind(self):
        for body, kinds in (("raise", {"reraises"}), ("raise Other() from error", {"reraises"}),
                            ("logging.exception('x')", {"logs"}),
                            ("logging.exception('x')\nraise", {"logs", "reraises"})):
            with self.subTest(body=body):
                self.assertEqual(kinds, ruff_exemptions(self.handler(body)))

    def test_justification_must_name_the_exemption_that_applies(self):
        reraising, logging_ = self.handler("raise"), self.handler("logging.exception('x')")
        flagged, both = self.handler("pass"), self.handler("logging.exception('x')\nraise")
        for handler, line in ((reraising, "except Exception as error:  # reraises - stop"),
                              (logging_, "except Exception as error:  # logs - record it"),
                              (both, "except Exception as error:  # logs - record it"),
                              (both, "except Exception as error:  # reraises - stop"),
                              (flagged, "except Exception as error:  # noqa: BLE001 - last resort")):
            with self.subTest(line=line):
                self.assertEqual("", justification_problem(line, ruff_exemptions(handler)))
        # Negative cases: the label of the other exemption, a missing reason, an unused noqa.
        for handler, line in ((reraising, "except Exception as error:  # logs - record it"),
                              (logging_, "except Exception as error:  # reraises - stop"),
                              (flagged, "except Exception as error:  # reraises - stop"),
                              (flagged, "except Exception as error:  # logs - record it"),
                              (reraising, "except Exception as error:  # noqa: BLE001 - stop"),
                              (reraising, "except Exception as error:  # reraises"),
                              (reraising, "except Exception as error:"),
                              (flagged, "except Exception as error:  # noqa: BLE001"),
                              (flagged, "except Exception as error:")):
            with self.subTest(line=line):
                self.assertNotEqual("", justification_problem(line, ruff_exemptions(handler)))


class SecurityMainTests(unittest.TestCase):
    def run_main(self, argv, uid=1000):
        output, diagnostics = io.StringIO(), io.StringIO()
        with patch.object(os, "geteuid", return_value=uid), redirect_stdout(output), \
                redirect_stderr(diagnostics):
            code = security.main(argv)
        return code, json.loads(output.getvalue()), diagnostics.getvalue()

    def test_uid_0_is_rejected_before_probing_or_changing(self):
        for argv in (["probe"], ["enable", "alice", "sway.desktop"], ["disable", "", ""], []):
            with self.subTest(argv=argv), patch.object(security, "probe", return_value={}) as probe, \
                    patch.object(security, "change", return_value="") as change:
                code, payload, _ = self.run_main(argv, uid=0)
                self.assertEqual((code, payload), (1, {"error": "security.invalid_account"}))
                probe.assert_not_called()
                change.assert_not_called()

    def test_probe_exceptions_are_reported_as_json(self):
        with patch.object(Path, "glob", side_effect=PermissionError("denied")):
            for argv in (["probe"], ["enable", "alice", "sway.desktop"]):
                with self.subTest(argv=argv), patch.object(security, "run_client") as run:
                    code, payload, diagnostics = self.run_main(argv)
                    self.assertEqual((code, payload), (1, {"error": "security.failed"}))
                    self.assertIn("PermissionError", diagnostics)
                    run.assert_not_called()

    def test_disabling_works_when_the_state_cannot_be_read(self):
        completed = SimpleNamespace(returncode=0)
        with patch.object(Path, "glob", side_effect=PermissionError("denied")), \
                patch.object(security, "run_client", return_value=completed) as run:
            code, payload, _ = self.run_main(["disable", "", ""])
        self.assertEqual((code, payload), (0, {"error": ""}))
        args = run.call_args.args[0]
        self.assertEqual(args[args.index("--") + 6:], ["disable", "", ""])

    def test_broad_exception_handlers_state_their_reason(self):
        source = (ROOT / "shell/modules/startmenu/security.py").read_text()
        lines = source.splitlines()

        def is_broad(handler):
            """Whether ruff reports it as BLE001: `Exception` or `BaseException`; a bare `except:` is E722."""
            if handler.type is None:
                return False
            kinds = handler.type.elts if isinstance(handler.type, ast.Tuple) else [handler.type]
            return any(isinstance(kind, ast.Name) and kind.id in {"Exception", "BaseException"} for kind in kinds)

        handlers = [node for node in ast.walk(ast.parse(source))
                    if isinstance(node, ast.ExceptHandler) and is_broad(node)]
        self.assertTrue(handlers)
        for handler in handlers:
            line = lines[handler.lineno - 1].strip()
            with self.subTest(line=handler.lineno):
                # Ruff does not flag a handler that re-raises or logs the traceback: a noqa there would be
                # unused (RUF100), and its label has to name what the handler really does.
                self.assertEqual("", justification_problem(line, ruff_exemptions(handler)))

    def test_change_exceptions_are_reported_as_json(self):
        undecodable = UnicodeDecodeError("utf-8", b"\xff", 0, 1, "invalid start byte")
        for error in (undecodable, RuntimeError("unexpected")):
            with self.subTest(error=error), patch.object(security, "probe", return_value={}), \
                    patch.object(security, "run_client", side_effect=error):
                code, payload, diagnostics = self.run_main(["disable", "", ""])
                self.assertEqual((code, payload), (1, {"error": "security.failed"}))
                self.assertIn(type(error).__name__, diagnostics)


class SecurityUiTests(unittest.TestCase):
    def run_page(self, scenario, *, first_reply=None, first_code=0):
        """Ejecuta la página con procesos simulados y el guion QML indicado."""
        if first_reply is None:
            first_reply = json.dumps({"user": "alice", "sessions": ["sway.desktop"], "enabled": False,
                                      "canEnable": True, "reason": ""})
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            core = root / "core"
            core.mkdir()
            (core / "qmldir").write_text("module qs.core\nsingleton Theme 1.0 Theme.qml\nsingleton I18n 1.0 I18n.qml\nScriptProcess 1.0 ScriptProcess.qml\n")
            (core / "Theme.qml").write_text('pragma Singleton\nimport QtQuick\nQtObject { property color text: "white"; property int menuRowSpacing: 4; property string fontFamily: "sans"; property int bodyFontSize: 14 }')
            (core / "I18n.qml").write_text('pragma Singleton\nimport QtQuick\nQtObject { function t(key, args) { return key; } }')
            (core / "ScriptProcess.qml").write_text('''import QtQuick
Item {
    id: stub
    property string script: ""
    property var arguments: []
    property bool running: false
    property string text: ""
    property string reply: __REPLY__
    property int replyCode: __CODE__
    // Deja la lectura en curso, sin respuesta, hasta que el guion la suelte.
    property bool held: false
    signal exited(int code)
    onRunningChanged: {
        if (running && !held && stub.arguments[0] === "probe") {
            text = reply;
            running = false;
            exited(replyCode);
        }
    }
}'''.replace("__REPLY__", json.dumps(first_reply)).replace("__CODE__", str(first_code)))
            (root / "IconButton.qml").write_text('''import QtQuick
Item {
    property string label: ""
    property bool highlighted: false
    property bool checkable: false
    property bool checked: false
    property bool groupChoice: false
    property bool interactive: true
    implicitWidth: 100; implicitHeight: 30
    signal clicked()
}''')
            shutil.copyfile(ROOT / "shell/ui/SecurityPage.qml", root / "SecurityPage.qml")
            (root / "shell.qml").write_text('''import QtQuick
import Quickshell
ShellRoot {
    SecurityPage { id: page; width: 500; height: 400 }
    function child(item, name) {
        if (item.objectName === name) return item;
        for (const entry of item.children) {
            const found = child(entry, name);
            if (found) return found;
        }
        return null;
    }
    function sessionButtons(item) {
        let count = item.label === "sway.desktop" && item.visible ? 1 : 0;
        for (const entry of item.children) count += sessionButtons(entry);
        return count;
    }
    Timer {
        interval: 10; running: true
        onTriggered: {
            try {
            const writer = child(page, "securityWriter");
            const toggle = child(page, "securityToggle");
            const confirm = child(page, "securityConfirm");
            const cancel = child(page, "securityCancel");
            const probe = child(page, "securityProbe");
            const status = child(page, "securityStatus");
            const reasonText = child(page, "securityReason");
            const retry = child(page, "securityRetry");
            const readError = child(page, "securityProbeError");
__SCENARIO__
            console.log("SECURITY_PAGE_OK");
            } catch (error) { console.log("SECURITY_TEST_FAILED", error); }
            Qt.quit();
        }
    }
}'''.replace("__SCENARIO__", scenario))
            env = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QPA_PLATFORMTHEME": "generic",
                   "QT_QUICK_BACKEND": "software", "XDG_RUNTIME_DIR": directory,
                   "XDG_CACHE_HOME": directory, "XDG_CONFIG_HOME": directory, "XDG_STATE_HOME": directory,
                   "XDG_DATA_HOME": directory}
            result = run_in_group([shutil.which("quickshell"), "-p", str(root / "shell.qml"), "--no-color"],
                                  env=env, timeout=10)
            output = result.stdout + result.stderr
            self.assertEqual(result.returncode, 0, output)
            self.assertIn("SECURITY_PAGE_OK", output)
            self.assertNotIn("ReferenceError", output)

    @unittest.skipUnless(shutil.which("quickshell"), "Quickshell required")
    def test_enabling_requires_a_separate_explicit_confirmation(self):
        self.run_page('''
            if (page.securityState.enabled || writer.running || page.confirming) throw new Error("default");
            if (retry.visible || readError.visible) throw new Error("no read error expected");
            toggle.clicked();
            if (!page.confirming || writer.running) throw new Error("must confirm");
            cancel.clicked();
            if (page.confirming || writer.running) throw new Error("cancel");
            toggle.clicked();
            confirm.clicked();
            if (!writer.running || JSON.stringify(writer.arguments) !== '["enable","alice","sway.desktop"]')
                throw new Error("arguments");
            writer.running = false;
            writer.text = '{"error":"security.failed"}';
            writer.exited(1);
            if (page.message !== "security.failed") throw new Error("visible error");
            // A writer that died or answered nonsense may have changed things: uncertain, not failed.
            for (const [text, code] of [["", -1], ["not json", 0], ["{}", 1]]) {
                writer.text = text;
                writer.exited(code);
                if (page.message !== "security.uncertain") throw new Error("broken writer " + code);
            }
            // A failed read of the state does not overwrite what the writer said.
            if (readError.visible) throw new Error("no notice yet");
            probe.text = "not json";
            probe.exited(-1);
            if (page.message !== "security.uncertain" || !readError.visible) throw new Error("probe failure");
            probe.text = JSON.stringify({user: "alice", sessions: ["sway.desktop"], enabled: false,
                                         canEnable: true, reason: ""});
            probe.exited(0);
            if (readError.visible) throw new Error("notice cleared by a good read");
            for (const reason of ["security.invalid_account", "security.invalid_shell"]) {
                page.securityState = {user: "alice", sessions: ["sway.desktop"], enabled: false,
                                      canEnable: false, reason: reason};
                if (toggle.interactive || !reasonText.visible || reasonText.text !== reason)
                    throw new Error("ineligible account must see reason");
                toggle.clicked();
                if (page.confirming || writer.running) throw new Error("ineligible toggle");
                page.confirming = true;
                if (confirm.interactive) throw new Error("ineligible confirmation");
                confirm.clicked();
                if (writer.running) throw new Error("ineligible writer");
                page.confirming = false;
                page.securityState = {user: "alice", sessions: ["sway.desktop"], enabled: true,
                                      canEnable: false, reason: reason};
                if (!toggle.interactive) throw new Error("disable must remain available");
                toggle.clicked();
                if (!writer.running || JSON.stringify(writer.arguments) !== '["disable","",""]')
                    throw new Error("disable arguments");
                writer.running = false;
            }''')

    @unittest.skipUnless(shutil.which("quickshell"), "Quickshell required")
    def test_nothing_can_be_started_while_a_read_is_in_progress(self):
        self.run_page('''
            toggle.clicked();
            if (!page.confirming || !toggle.interactive || !confirm.interactive) throw new Error("must confirm");
            probe.held = true;
            probe.running = true;
            if (confirm.interactive) throw new Error("no confirmation while reading");
            confirm.clicked();
            if (writer.running) throw new Error("writer started by confirmation");
            page.confirming = false;
            if (toggle.interactive) throw new Error("no change while reading");
            toggle.clicked();
            if (page.confirming || writer.running) throw new Error("toggle while reading");
            probe.running = false;
            probe.held = false;
            probe.reply = "";
            probe.replyCode = 1;
            probe.running = true;
            if (!retry.visible || !retry.interactive) throw new Error("retry offered");
            probe.held = true;
            retry.clicked();
            if (!probe.running) throw new Error("retry must read again");
            if (!retry.visible || retry.interactive) throw new Error("no second retry while reading");
            if (toggle.interactive) throw new Error("no disabling while reading");
            toggle.clicked();
            if (writer.running) throw new Error("writer started while reading");''')

    @unittest.skipUnless(shutil.which("quickshell"), "Quickshell required")
    def test_reason_is_shown_only_for_a_known_state_that_has_one(self):
        self.run_page('''
            if (reasonText.visible) throw new Error("no reason, no line");
            probe.reply = JSON.stringify({user: "alice", sessions: ["sway.desktop"], enabled: false,
                                          canEnable: false, reason: "security.invalid_shell"});
            probe.running = true;
            if (!reasonText.visible || reasonText.text !== "security.invalid_shell")
                throw new Error("reason must be shown");
            probe.reply = "";
            probe.replyCode = 1;
            probe.running = true;
            if (reasonText.visible) throw new Error("stale reason after a failed read");''')

    @unittest.skipUnless(shutil.which("quickshell"), "Quickshell required")
    def test_failed_first_read_hides_unknown_state_and_can_be_retried(self):
        self.run_page('''
            if (status.visible || reasonText.visible || sessionButtons(page) !== 0)
                throw new Error("unknown state must not be shown");
            if (!readError.visible || readError.text !== "security.probe_failed")
                throw new Error("read error: " + readError.text);
            if (page.message !== "") throw new Error("a read failure is not a change failure");
            if (!toggle.visible || toggle.label !== "security.disable" || !toggle.interactive)
                throw new Error("only disabling may be offered: " + toggle.label);
            toggle.clicked();
            if (page.confirming || !writer.running || JSON.stringify(writer.arguments) !== '["disable","",""]')
                throw new Error("disable arguments");
            if (retry.interactive) throw new Error("no retry while writing");
            writer.running = false;
            if (!retry.visible || !retry.interactive) throw new Error("retry offered");
            probe.reply = JSON.stringify({user: "alice", sessions: ["sway.desktop"], enabled: true,
                                          canEnable: true, reason: ""});
            probe.replyCode = 0;
            retry.clicked();
            if (!status.visible || status.text !== "security.enabled" || readError.visible || retry.visible)
                throw new Error("retry must show the state");
            if (toggle.label !== "security.disable" || sessionButtons(page) !== 1)
                throw new Error("known controls");''',
                      first_reply='{"error":"security.failed"}', first_code=1)

    @unittest.skipUnless(shutil.which("quickshell"), "Quickshell required")
    def test_failed_read_after_a_change_keeps_its_result_and_never_offers_enabling(self):
        self.run_page('''
            for (const [result, code, message] of [['{"error":""}', 0, "security.saved"],
                                                   ['{"error":"security.invalid"}', 1, "security.invalid"]]) {
                probe.reply = JSON.stringify({user: "alice", sessions: ["sway.desktop"], enabled: false,
                                              canEnable: true, reason: ""});
                probe.replyCode = 0;
                probe.running = true;
                toggle.clicked();
                confirm.clicked();
                if (!writer.running) throw new Error("writer");
                writer.running = false;
                probe.reply = "";
                probe.replyCode = 1;
                writer.text = result;
                writer.exited(code);
                if (page.message !== message) throw new Error("change result replaced: " + page.message);
                if (!readError.visible || readError.text !== "security.probe_failed")
                    throw new Error("read error");
                if (status.visible || reasonText.visible || sessionButtons(page) !== 0)
                    throw new Error("stale state must not be shown");
                if (toggle.label !== "security.disable" || !toggle.interactive)
                    throw new Error("must not offer enabling: " + toggle.label);
                toggle.clicked();
                if (page.confirming || JSON.stringify(writer.arguments) !== '["disable","",""]')
                    throw new Error("disable after failed read");
                writer.running = false;
            }''')

    @unittest.skipUnless(shutil.which("quickshell"), "Quickshell required")
    def test_probe_failures_withdraw_the_confirmation_and_explain_the_cause(self):
        self.run_page('''
            for (const [text, expected] of [['{"error":"security.invalid_account"}', "security.invalid_account"],
                                            ['{"error":"security.failed"}', "security.probe_failed"],
                                            ["null", "security.probe_failed"],
                                            ["", "security.probe_failed"]]) {
                probe.reply = JSON.stringify({user: "alice", sessions: ["sway.desktop"], enabled: false,
                                              canEnable: true, reason: ""});
                probe.replyCode = 0;
                probe.running = true;
                if (!status.visible || readError.visible) throw new Error("known state must be shown");
                toggle.clicked();
                if (!page.confirming) throw new Error("must confirm");
                probe.reply = text;
                probe.replyCode = 1;
                probe.running = true;
                if (page.confirming || confirm.interactive) throw new Error("confirmation must be withdrawn");
                if (readError.text !== expected) throw new Error("probe error: " + readError.text);
                if (status.visible) throw new Error("unknown state must not be shown");
                // Si el programa rechaza la cuenta tampoco puede desactivar: no se ofrece.
                if (toggle.visible !== (expected === "security.probe_failed")) throw new Error("toggle");
            }''')

    @unittest.skipUnless(shutil.which("quickshell"), "Quickshell required")
    def test_incomplete_successful_replies_are_not_a_known_state(self):
        self.run_page('''
            const complete = {user: "alice", sessions: ["sway.desktop"], enabled: false,
                              canEnable: true, reason: ""};
            const replies = [{}, [], {error: "security.failed"}, {sessions: ["sway.desktop"]}];
            for (const [key, value] of [["user", 1], ["sessions", "sway.desktop"], ["sessions", [1]],
                                        ["enabled", "false"], ["canEnable", 1], ["reason", null]]) {
                const broken = Object.assign({}, complete);
                broken[key] = value;
                replies.push(broken);
            }
            for (const key in complete) {
                const partial = Object.assign({}, complete);
                delete partial[key];
                replies.push(partial);
            }
            for (const reply of replies) {
                probe.reply = JSON.stringify(complete);
                probe.running = true;
                const known = JSON.stringify(page.securityState);
                probe.reply = JSON.stringify(reply);
                probe.running = true;
                const name = JSON.stringify(reply);
                if (status.visible || sessionButtons(page) !== 0) throw new Error("known: " + name);
                if (!readError.visible || readError.text !== "security.probe_failed")
                    throw new Error("read error: " + name);
                if (toggle.label !== "security.disable") throw new Error("offers enabling: " + name);
                if (JSON.stringify(page.securityState) !== known) throw new Error("stored: " + name);
            }''')

    @unittest.skipUnless(shutil.which("quickshell"), "Quickshell required")
    def test_a_new_read_withdraws_the_pending_confirmation(self):
        self.run_page('''
            toggle.clicked();
            if (!page.confirming) throw new Error("must confirm");
            probe.reply = JSON.stringify({user: "alice", sessions: ["other.desktop"], enabled: false,
                                          canEnable: true, reason: ""});
            probe.running = true;
            if (page.confirming) throw new Error("confirmation outlived the session it named");
            if (page.selectedSession !== "other.desktop") throw new Error("selection");
            if (writer.running) throw new Error("enabled without confirming the new session");''')

    def test_read_failure_has_its_own_translated_texts(self):
        catalogs = {lang: json.loads((ROOT / "i18n" / f"{lang}.json").read_text()) for lang in ("es", "en")}
        for lang, catalog in catalogs.items():
            for key in ("security.probe_failed", "security.retry"):
                with self.subTest(lang=lang, key=key):
                    self.assertTrue(catalog.get(key))
            self.assertNotEqual(catalog.get("security.probe_failed"), catalog["security.failed"])
            # Releer o desactivar no resuelve un archivo ajeno o enlazado: hay que decir cómo.
            self.assertIn(f"sudo rm -i {security.DROPIN}", catalog["security.probe_failed"])


if __name__ == "__main__":
    unittest.main()
