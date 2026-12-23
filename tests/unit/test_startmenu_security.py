"""SDDM opt-in tests: temporary files and injected runners only."""

import io
import json
import os
from pathlib import Path
import pwd
import shutil
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "shell/modules/startmenu"))
import security  # noqa: E402
sys.path.insert(0, str(ROOT))
from tests.unit.probe_process import run_in_group  # noqa: E402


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
        for error in (OSError("unreadable"), UnicodeError("invalid encoding")):
            with self.subTest(error=error), patch.object(Path, "read_text", side_effect=error):
                state = self.probe_account()
                self.assertFalse(state["canEnable"])
                self.assertEqual(state["reason"], "security.invalid_shell")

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
        with patch.object(pwd, "getpwnam", return_value=SimpleNamespace(pw_uid=0)):
            with self.assertRaises(ValueError):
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
        with patch("os.replace", side_effect=OSError("failed")):
            with self.assertRaises(OSError):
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
                self.assertEqual(security.change("disable", "", "", runner=runner), "security.failed")
        with patch.object(security, "privileged_unit", None):
            self.assertEqual(security.change("disable", "", "", runner=runner, state={}), "security.failed")
        # A state without the keys the request needs.
        self.assertEqual(security.change("enable", "alice", "sway.desktop", runner=runner,
                                         state={"canEnable": True}), "security.failed")
        runner.assert_not_called()

    def test_main_answers_with_json_when_the_change_cannot_start(self):
        output = io.StringIO()
        with patch.object(security, "probe", side_effect=OSError("unreadable")), \
                patch.object(sys, "stdout", output):
            status = security.main(["disable", "", ""])
        self.assertEqual(json.loads(output.getvalue()), {"error": "security.failed"})
        self.assertTrue(status)

    def test_process_failures_are_visible_and_translated(self):
        runner = Mock(side_effect=OSError("failed"))
        error = security.change("disable", "", "", runner=runner, state={})
        self.assertEqual(error, "security.failed")
        for language in ("en", "es"):
            self.assertIn(error, json.loads((ROOT / f"i18n/{language}.json").read_text()))


class SecurityUiTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which("quickshell"), "Quickshell required")
    def test_enabling_requires_a_separate_explicit_confirmation(self):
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
    signal exited(int code)
    onRunningChanged: {
        if (running && stub.arguments[0] === "probe") {
            text = JSON.stringify({user: "alice", sessions: ["sway.desktop"], enabled: false, canEnable: true, reason: ""});
            running = false;
            exited(0);
        }
    }
}''')
            (root / "IconButton.qml").write_text('''import QtQuick
Item {
    property string label: ""
    property bool highlighted: false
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
    Timer {
        interval: 10; running: true
        onTriggered: {
            try {
            const writer = child(page, "securityWriter");
            const toggle = child(page, "securityToggle");
            const confirm = child(page, "securityConfirm");
            const cancel = child(page, "securityCancel");
            if (page.securityState.enabled || writer.running || page.confirming) throw new Error("default");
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
            const probe = child(page, "securityProbe");
            const notice = child(page, "securityProbeFailed");
            if (notice.visible) throw new Error("no notice yet");
            probe.text = "not json";
            probe.exited(-1);
            if (page.message !== "security.uncertain" || !notice.visible) throw new Error("probe failure");
            probe.text = JSON.stringify(page.securityState);
            probe.exited(0);
            if (notice.visible) throw new Error("notice cleared by a good read");
            for (const reason of ["security.invalid_account", "security.invalid_shell"]) {
                page.securityState = {user: "alice", sessions: ["sway.desktop"], enabled: false,
                                      canEnable: false, reason: reason};
                const explanation = child(page, "securityReason");
                if (toggle.interactive || !explanation.visible || explanation.text !== reason)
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
            }
            console.log("SECURITY_CONFIRMATION_OK");
            } catch (error) { console.log("SECURITY_TEST_FAILED", error); }
            Qt.quit();
        }
    }
}''')
            env = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QPA_PLATFORMTHEME": "generic",
                   "QT_QUICK_BACKEND": "software", "XDG_RUNTIME_DIR": directory,
                   "XDG_CACHE_HOME": directory, "XDG_CONFIG_HOME": directory, "XDG_STATE_HOME": directory}
            result = run_in_group([shutil.which("quickshell"), "-p", str(root / "shell.qml"), "--no-color"],
                                  env=env, timeout=10)
            output = result.stdout + result.stderr
            self.assertEqual(result.returncode, 0, output)
            self.assertIn("SECURITY_CONFIRMATION_OK", output)
            self.assertNotIn("ReferenceError", output)


if __name__ == "__main__":
    unittest.main()
