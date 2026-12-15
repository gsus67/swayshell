"""Native polkit agent: registration, catalogs and secret-handling invariants."""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[2]
QS = shutil.which("quickshell") or shutil.which("qs")
CORE = ROOT / "shell" / "core"
PROMPT = CORE / "PolkitPrompt.qml"
WINDOW = CORE / "PolkitPromptWindow.qml"
SERVICE = CORE / "PolkitAgentService.qml"
POLKIT_FILES = (PROMPT, WINDOW, SERVICE)
I18N_KEYS = re.compile(r'I18n\.t\("([^"]+)"')


def source(path):
    return path.read_text(encoding="utf-8")


class PolkitRegistrationTests(unittest.TestCase):
    def test_components_are_registered_in_qmldir(self):
        lines = source(CORE / "qmldir").splitlines()
        for entry in ("PolkitPrompt 1.0 PolkitPrompt.qml",
                      "PolkitPromptWindow 1.0 PolkitPromptWindow.qml",
                      "PolkitAgentService 1.0 PolkitAgentService.qml"):
            with self.subTest(entry=entry):
                self.assertIn(entry, lines)
                self.assertTrue((CORE / entry.split()[-1]).is_file())

    def test_shell_instantiates_the_agent_and_dismisses_it_on_lock(self):
        shell = source(ROOT / "shell" / "shell.qml")
        self.assertEqual(shell.count("PolkitAgentController {"), 1)
        agent = shell[shell.index("PolkitAgentController {"):shell.index("LockScreen {")]
        self.assertIn("id: polkitAgent", agent)
        self.assertIn("focusedOutput: workspaceService.focusedOutput", agent)
        self.assertIn("blocked: sessionLockScreen.locked || sessionLockScreen.lockPending", agent)
        lock = shell[shell.index("onLockRequested: {"):]
        self.assertIn("polkitAgent.dismiss();", lock[:lock.index("}") + 1])

    def test_polkit_module_is_imported_only_by_the_agent_service(self):
        users = [path.name for path in POLKIT_FILES if "Quickshell.Services.Polkit" in source(path)]
        self.assertEqual(users, ["PolkitAgentService.qml"])
        self.assertEqual(source(SERVICE).count("PolkitAgent {"), 1)
        self.assertEqual(source(ROOT / "shell" / "shell.qml").count("Quickshell.Services.Polkit"), 0)


class PolkitCatalogTests(unittest.TestCase):
    def test_polkit_texts_exist_in_both_catalogs(self):
        used = {key for path in POLKIT_FILES for key in I18N_KEYS.findall(source(path))}
        self.assertIn("polkit.title", used)
        for language in ("es", "en"):
            catalog = json.loads((ROOT / "i18n" / f"{language}.json").read_text(encoding="utf-8"))
            with self.subTest(language=language):
                self.assertFalse(used - catalog.keys(), sorted(used - catalog.keys()))
                keys = {key for key in catalog if key.startswith("polkit.")}
                self.assertEqual(keys, {key for key in used if key.startswith("polkit.")})
                for key in sorted(keys):
                    self.assertTrue(catalog[key].strip(), key)

    def test_polkit_placeholders_match_between_languages(self):
        spanish = json.loads((ROOT / "i18n" / "es.json").read_text(encoding="utf-8"))
        english = json.loads((ROOT / "i18n" / "en.json").read_text(encoding="utf-8"))
        for key in sorted(key for key in spanish if key.startswith("polkit.")):
            with self.subTest(key=key):
                self.assertIn(key, english)
                self.assertCountEqual(re.findall(r"\{\w+\}", english[key]), re.findall(r"\{\w+\}", spanish[key]))


class PolkitSecurityTests(unittest.TestCase):
    def test_secret_reaches_only_authflow_submit(self):
        calls = [(path.name, number) for path in POLKIT_FILES
                 for number, line in enumerate(source(path).splitlines(), 1) if "flow.submit(" in line]
        self.assertEqual(len(calls), 1, calls)
        self.assertEqual(calls[0][0], "PolkitPrompt.qml")
        prompt = source(PROMPT)
        submit = prompt.index("function submitSecret")
        body = prompt[submit:prompt.index("function cancel")]
        self.assertLess(body.index('input.text = "";'), body.index("flow.submit(secret);"))

    def test_secret_is_never_logged(self):
        for path in POLKIT_FILES:
            with self.subTest(path=path.name):
                for line in source(path).splitlines():
                    if "console." in line:
                        self.assertEqual(path, SERVICE, line)
                        self.assertNotRegex(line, r"(?i)secret|password|\.text|submit")
                        self.assertIn("polkit.agent_already_registered", line)

    def test_secret_is_cleared_on_every_exit_path(self):
        prompt = source(PROMPT)
        self.assertIn("Component.onDestruction: clear()", prompt)
        cancel = prompt[prompt.index("function cancel"):prompt.index("onFlowChanged")]
        self.assertIn("clear();", cancel)
        submit = prompt[prompt.index("function submitSecret"):prompt.index("function cancel")]
        self.assertIn('input.text = "";', submit)
        self.assertIn("prompt.clear();", prompt[prompt.index("function onIsCompletedChanged"):])

    def test_prompt_masks_and_protects_the_field(self):
        prompt = source(PROMPT)
        self.assertIn("echoMode: TextInput.Password", prompt)
        self.assertIn("selectByMouse: false", prompt)
        self.assertIn("StandardKey.Copy", prompt)
        self.assertIn("StandardKey.Cut", prompt)
        self.assertIn("Qt.ImhSensitiveData", prompt)

    def test_only_one_request_is_ever_active(self):
        service = source(SERVICE)
        self.assertIn("agent.flow !== dismissedFlow", service)
        self.assertEqual(service.count("cancelAuthenticationRequest()"), 1)
        self.assertIn("function dismiss()", service)
        self.assertIn("function syncFlow()", service)

    def test_window_owns_the_keyboard_and_survives_outside_clicks(self):
        window = source(WINDOW)
        self.assertIn("WlrKeyboardFocus.Exclusive", window)
        self.assertIn("WlrLayer.Overlay", window)
        self.assertIn("exclusionMode: ExclusionMode.Ignore", window)
        self.assertEqual(window.count("MouseArea"), 1)
        backdrop = window[window.index("MouseArea {"):window.index("PolkitPrompt {")]
        self.assertIn("mouse.accepted = true", backdrop)
        self.assertNotRegex(backdrop, r"(?i)close|cancel")
        self.assertNotIn("onClicked", window)

    def test_agent_runs_separately_without_inheriting_shell_restrictions(self):
        banned = ("Quickshell.exec", "execDetached", "Process {", "Command {", "LocalRunner",
                  "ScriptProcess", "sh -c", "bash", "pkexec", "systemd-run")
        for path in POLKIT_FILES:
            text = source(path)
            with self.subTest(path=path.name):
                for token in banned:
                    self.assertNotIn(token, text)
        unit = source(ROOT / "systemd" / "swayshell.service")
        for restriction in ("NoNewPrivileges=yes", "ProtectSystem=strict", "PrivateTmp=yes", "UMask=0077"):
            self.assertIn(restriction, unit)
        agent_unit = source(ROOT / "systemd/swayshell-polkit.service")
        self.assertIn("NoNewPrivileges=no", agent_unit)
        self.assertIn("UMask=0077", agent_unit)
        self.assertNotIn("PrivateUsers=", agent_unit)
        self.assertNotIn("ProtectSystem=", agent_unit)
        self.assertIn("shell/polkit.qml", agent_unit)
        self.assertIn("Wants=swayshell-polkit.service", unit)
        self.assertNotIn("Requires=swayshell-polkit.service", unit)
        self.assertIn("After=graphical-session-pre.target swayshell-polkit.service", unit)
        entry = source(ROOT / "shell/polkit.qml")
        self.assertEqual(entry.count("PolkitAgentService {"), 1)
        self.assertIn("blocked: true", entry)
        self.assertIn("agent.blocked = blocked", entry)
        self.assertIn("agent.blocked = true", entry)
        self.assertIn("onVisibleChanged: if (visible) Qt.callLater", source(WINDOW))
        self.assertIn("onVisibleChanged: if (visible) Qt.callLater", source(PROMPT))


class PolkitPromptQmlTests(unittest.TestCase):
    @unittest.skipUnless(QS, "quickshell requerido para probar IPC")
    def test_controller_queues_lock_updates_as_literal_arguments(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            controller = source(CORE / "PolkitAgentController.qml")
            controller = controller.replace("Process {", "FakeProcess {")
            controller = controller.replace("id: controller", "id: controller\n    property alias process: sender")
            (base / "Controller.qml").write_text(controller)
            (base / "FakeProcess.qml").write_text('''import QtQuick
QtObject {
    property var command: []
    property bool running: false
    signal exited(int code, int status)
}
''')
            (base / "shell.qml").write_text('''import QtQuick
import Quickshell
ShellRoot {
    Controller { id: controller }
    Timer {
        interval: 10; running: true
        onTriggered: {
            try {
                const process = controller.process;
                if (!process.running) throw new Error("initial update missing");
                controller.blocked = true;
                controller.focusedOutput = "$literal; output";
                if (!controller.pending) throw new Error("lock update lost while busy");
                process.running = false;
                process.exited(0, 0);
                const cmd = process.command;
                if (cmd[0] !== "/usr/bin/quickshell" || cmd[1] !== "ipc"
                    || cmd[2] !== "-p" || !cmd[3].endsWith("/polkit.qml")
                    || JSON.stringify(cmd.slice(4)) !== JSON.stringify(
                        ["call", "polkit", "update", "true", "$literal; output"]))
                    throw new Error("unsafe or incorrect IPC arguments");
                controller.blocked = false;
                process.running = false;
                process.exited(0, 0);
                if (process.command[7] !== "false") throw new Error("unlock update lost");
                console.log("POLKIT_CONTROLLER_OK");
                Qt.quit();
            } catch (error) { console.error(error.message); Qt.exit(1); }
        }
    }
}
''')
            env = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QPA_PLATFORMTHEME": "generic",
                   "QT_QUICK_BACKEND": "software", "XDG_RUNTIME_DIR": directory,
                   "XDG_CACHE_HOME": directory, "XDG_CONFIG_HOME": directory, "XDG_STATE_HOME": directory}
            result = subprocess.run([QS, "-p", str(base / "shell.qml"), "--no-color"],
                                    env=env, text=True, capture_output=True, timeout=15)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("POLKIT_CONTROLLER_OK", result.stdout + result.stderr)

    @unittest.skipUnless(QS, "quickshell requerido para probar el agente de polkit")
    def test_service_handles_reentrant_cancel_completion_and_lock(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            service = source(SERVICE).replace("import Quickshell.Services.Polkit\n", "")
            service = service.replace("import qs.core\n", "")
            service = service.replace("id: service", "id: service\n    property alias testAgent: agent")
            service = service.replace("PolkitAgent {", "FakeAgent {")
            (base / "AgentService.qml").write_text(service, encoding="utf-8")
            (base / "FakeAgent.qml").write_text('''
import QtQuick
QtObject {
    property string path
    property bool isRegistered: true
    property var flow: null
    signal authenticationRequestStarted()
}
''', encoding="utf-8")
            (base / "PolkitPromptWindow.qml").write_text('''
import QtQuick
QtObject {
    property var flow
    property string focusedOutput
    signal cancelled()
}
''', encoding="utf-8")
            (base / "shell.qml").write_text('''
import QtQuick
import Quickshell
ShellRoot {
    AgentService { id: service }
    Component {
        id: flowFactory
        QtObject {
            property bool isCompleted: false
            property bool isSuccessful: true
            property bool isCancelled: false
            property int cancellations: 0
            property var next: null
            function cancelAuthenticationRequest() {
                cancellations++;
                isCompleted = true;
                service.testAgent.flow = next;
            }
        }
    }
    function require(condition, message) {
        if (!condition) throw new Error(message);
    }
    Timer {
        interval: 1
        running: true
        onTriggered: {
            try {
                const first = flowFactory.createObject(service);
                const second = flowFactory.createObject(service);
                first.next = second;
                service.testAgent.flow = first;
                service.testAgent.authenticationRequestStarted();
                require(service.activeFlow === first, "first request missing");
                service.dismiss();
                require(first.cancellations === 1, "first request cancelled twice");
                require(service.activeFlow === second, "queued request hidden by cancel");
                second.isCompleted = true;
                require(service.activeFlow === null, "completed request still visible");
                service.testAgent.flow = null;
                const current = flowFactory.createObject(service);
                service.testAgent.flow = current;
                service.blocked = true;
                require(current.cancellations === 1, "lock did not cancel current request");
                require(service.activeFlow === null, "prompt visible during lock");
                const queued = flowFactory.createObject(service);
                const following = flowFactory.createObject(service);
                queued.next = following;
                service.testAgent.flow = queued;
                require(queued.cancellations === 1 && following.cancellations === 1,
                    "lock did not cancel queued requests");
                require(service.activeFlow === null, "new prompt visible during lock");
                service.blocked = false;
                const resumed = flowFactory.createObject(service);
                service.testAgent.flow = resumed;
                require(service.activeFlow === resumed, "agent did not resume after unlock");
                const failure = flowFactory.createObject(service);
                failure.isSuccessful = false;
                service.testAgent.flow = failure;
                failure.isCompleted = true;
                require(service.activeFlow === failure, "authentication error was hidden");
                service.dismiss();
                require(service.activeFlow === null, "completed error not dismissible");
                console.log("POLKIT_SERVICE_QML_OK");
                Qt.quit();
            } catch (error) {
                console.error(error.message);
                Qt.exit(1);
            }
        }
    }
}
''', encoding="utf-8")
            env = {
                **os.environ,
                "QT_QPA_PLATFORM": "offscreen",
                "QT_QPA_PLATFORMTHEME": "generic",
                "QT_QUICK_BACKEND": "software",
                "XDG_RUNTIME_DIR": directory,
                "XDG_CACHE_HOME": directory,
                "XDG_CONFIG_HOME": directory,
                "XDG_STATE_HOME": directory,
            }
            env.pop("WAYLAND_DISPLAY", None)
            result = subprocess.run(  # noqa: S603 - resolved executable and local fixture
                [QS, "-p", str(base / "shell.qml"), "--no-color"],
                env=env, text=True, capture_output=True, timeout=15,
            )
            output = result.stdout + result.stderr
            self.assertEqual(result.returncode, 0, output)
            self.assertIn("POLKIT_SERVICE_QML_OK", output)
            for error in ("ReferenceError", "TypeError", "Binding loop", "Unable to assign", "Cannot assign"):
                self.assertNotIn(error, output)

    @unittest.skipUnless(QS, "quickshell requerido para probar el diálogo de polkit")
    def test_prompt_theme_focus_submit_retry_and_wipe(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            shell = base / "shell"
            shell.mkdir()
            (shell / "core").symlink_to(ROOT / "shell/core", target_is_directory=True)
            (shell / "ui").symlink_to(ROOT / "shell/ui", target_is_directory=True)
            (base / "i18n").symlink_to(ROOT / "i18n", target_is_directory=True)
            (base / "themes").symlink_to(ROOT / "themes", target_is_directory=True)
            (shell / "FakeFlow.qml").write_text('''
import QtQuick

QtObject {
    id: flow

    property string message: "Se necesita autenticación para montar «Disco»"
    property string iconName: "drive-harddisk"
    property string actionId: "org.freedesktop.udisks2.filesystem-mount"
    property var selectedIdentity: ({ displayName: "ana", isGroup: false })
    property bool isResponseRequired: true
    property string inputPrompt: "Password:"
    property bool responseVisible: false
    property string supplementaryMessage: ""
    property bool supplementaryIsError: false
    property bool isCompleted: false
    property bool isSuccessful: false
    property bool isCancelled: false
    property bool failed: false
    property var submitted: []
    property int cancelCount: 0

    signal authenticationSucceeded()
    signal authenticationFailed()
    signal authenticationRequestCancelled()

    function submit(value) { submitted.push(value); }
    function cancelAuthenticationRequest() { cancelCount++; }
}
''', encoding="utf-8")
            (shell / "shell.qml").write_text('''
import QtQuick
import QtTest
import Quickshell
import qs.core

ShellRoot {
    id: root

    property var flow: fakeFlow
    property int cancelled: 0

    function findByName(item, name) {
        if (!item) return null;
        if (item.objectName === name) return item;
        const list = item.children || [];
        for (let i = 0; i < list.length; i++) {
            const found = findByName(list[i], name);
            if (found) return found;
        }
        return null;
    }

    function require(condition, message) {
        if (!condition) {
            console.error("POLKIT_PROMPT_FAILED:", message);
            Qt.exit(1);
            return false;
        }
        return true;
    }

    FakeFlow { id: fakeFlow }

    FloatingWindow {
        id: win
        implicitWidth: 640
        implicitHeight: 420

        PolkitPrompt {
            id: prompt
            anchors.centerIn: parent
            width: Theme.lockBoxWidth
            focus: true
            flow: root.flow
            onCancelled: root.cancelled++
        }

        TestEvent { id: events }
    }

    Timer {
        interval: 40
        repeat: true
        running: true
        property int step: 0
        property int ticks: 0
        property bool verifying: false

        onTriggered: {
            if (verifying)
                return;
            verifying = true;
            try {
                if (!root.require(++ticks < 80, "timed out")) return;
                const input = prompt.textInput;
                const placeholder = root.findByName(prompt, "polkitPlaceholder");
                const errorLabel = root.findByName(prompt, "polkitError");
                const message = root.findByName(prompt, "polkitMessage");
                const identity = root.findByName(prompt, "polkitIdentity");
                const frame = root.findByName(prompt, "polkitFrame");
                const authenticate = root.findByName(prompt, "polkitAuthenticate");
                if (step === 0) {
                    if (!prompt.inputActiveFocus)
                        return;
                    if (!root.require(message.text === "Se necesita autenticación para montar «Disco»",
                        "action message missing")) return;
                    if (!root.require(identity.text === "ana",
                        "identity missing")) return;
                    if (!root.require(input.echoMode === TextInput.Password && input.passwordCharacter === "•",
                        "field must mask the response")) return;
                    if (!root.require(placeholder.visible && placeholder.text === "Contraseña",
                        "Spanish placeholder missing")) return;
                    if (!root.require(!errorLabel.visible && !authenticate.interactive,
                        "error or button state wrong at start")) return;
                    if (!root.require(Qt.colorEqual(frame.color, Theme.panelBackground)
                        && Qt.colorEqual(frame.border.color, Theme.accent)
                        && frame.border.width === Theme.borderWidth
                        && frame.radius === Theme.panelRadius, "frame must follow Theme tokens")) return;

                    I18n.language = "en";
                    step = 1;
                } else if (step === 1) {
                    if (placeholder.text !== "Password") {
                        if (ticks >= 79)
                            root.require(false, "English placeholder missing");
                        return;
                    }
                    if (!prompt.inputActiveFocus)
                        return;

                    // Empty Enter must not submit.
                    events.keyClick(Qt.Key_Return, 0, 0);
                    if (!root.require(fakeFlow.submitted.length === 0, "empty Enter submitted")) return;

                    events.keyClick(Qt.Key_A, 0, 0);
                    events.keyClick(Qt.Key_B, 0, 0);
                    events.keyClick(Qt.Key_C, 0, 0);
                    if (!root.require(prompt.inputLength === 3 && !placeholder.visible && authenticate.interactive,
                        "typing did not update the buffer")) return;
                    events.keyClick(Qt.Key_Return, 0, 0);
                    if (!root.require(fakeFlow.submitted.length === 1 && fakeFlow.submitted[0] === "abc",
                        "Enter did not submit the secret")) return;
                    if (!root.require(prompt.inputLength === 0 && input.text === "",
                        "secret survived the submit")) return;

                    // A rejected password re-enables the field with an error.
                    fakeFlow.authenticationFailed();
                    if (!root.require(errorLabel.visible && errorLabel.text === "Incorrect password. Try again.",
                        "retry error missing")) return;
                    if (!root.require(Qt.colorEqual(frame.border.color, Theme.critical),
                        "error border missing")) return;
                    events.keyClick(Qt.Key_X, 0, 0);
                    if (!root.require(!errorLabel.visible && prompt.inputLength === 1,
                        "typing did not clear the error")) return;

                    // The supplementary message from the protocol wins.
                    fakeFlow.supplementaryMessage = "PAM denied";
                    fakeFlow.supplementaryIsError = true;
                    if (!root.require(errorLabel.visible && errorLabel.text === "PAM denied",
                        "supplementary error missing")) return;
                    fakeFlow.supplementaryIsError = false;
                    fakeFlow.supplementaryMessage = "Coloca el dedo";
                    const infoLabel = root.findByName(prompt, "polkitInfo");
                    if (!root.require(infoLabel.visible && infoLabel.text === "Coloca el dedo" && !errorLabel.visible,
                        "supplementary info missing")) return;
                    fakeFlow.supplementaryMessage = "";

                    // While the request waits the field is disabled but Esc must
                    // still cancel: the prompt keeps the keyboard, not the mouse.
                    fakeFlow.isResponseRequired = false;
                    const waitingLabel = root.findByName(prompt, "polkitWaiting");
                    if (!root.require(waitingLabel.visible && !input.enabled && input.readOnly,
                        "waiting state did not freeze the field")) return;
                    events.keyClick(Qt.Key_Escape, 0, 0);
                    if (!root.require(root.cancelled === 1, "Esc did not cancel while waiting")) return;
                    if (!root.require(prompt.inputLength === 0 && input.text === "",
                        "secret survived the cancel")) return;

                    fakeFlow.isResponseRequired = true;
                    events.keyClick(Qt.Key_Z, 0, 0);
                    fakeFlow.isCompleted = true;
                    step = 2;
                } else if (step === 2) {
                    if (!root.require(prompt.inputLength === 0 && input.text === "",
                        "secret survived the completion")) return;
                    if (!root.require(!input.enabled && !authenticate.interactive,
                        "completed request still accepts responses")) return;
                    if (!root.require(errorLabel.visible && errorLabel.text === I18n.t("polkit.error"),
                        "completed authentication error was hidden")) return;
                    console.log("POLKIT_PROMPT_QML_OK");
                    Qt.quit();
                }
            } finally {
                verifying = false;
            }
        }
    }
}
''', encoding="utf-8")
            env = {
                **os.environ,
                "QT_QPA_PLATFORM": "offscreen",
                "QT_QPA_PLATFORMTHEME": "generic",
                "QT_QUICK_BACKEND": "software",
                "XDG_RUNTIME_DIR": directory,
                "XDG_CACHE_HOME": directory,
                "XDG_CONFIG_HOME": directory,
                "XDG_STATE_HOME": directory,
            }
            env.pop("WAYLAND_DISPLAY", None)
            result = subprocess.run(  # noqa: S603 - resolved quickshell and local QML test fixture
                [QS, "-p", str(shell / "shell.qml"), "--no-color"],
                env=env, text=True, capture_output=True, timeout=15,
            )
            output = result.stdout + result.stderr
            self.assertEqual(result.returncode, 0, output)
            self.assertIn("POLKIT_PROMPT_QML_OK", output)
            for err in ("ReferenceError", "TypeError", "Binding loop", "Unable to assign", "Cannot assign"):
                self.assertNotIn(err, output)


if __name__ == "__main__":
    unittest.main()
