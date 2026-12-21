"""Native polkit agent: registration, catalogs and secret-handling invariants."""
import json
import os
from pathlib import Path
import re
import shutil
import signal
import socket
import subprocess
import tempfile
import time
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
        self.assertIn("agent.blocked = message.blocked", entry)
        self.assertIn("agent.blocked = true", entry)
        self.assertIn("ExecStartPre=/usr/bin/rm -f -- %t/swayshell-polkit.sock", agent_unit)
        self.assertIn("onVisibleChanged: if (visible) Qt.callLater", source(WINDOW))
        self.assertIn("onVisibleChanged: if (visible) Qt.callLater", source(PROMPT))


class PolkitChannelTests(unittest.TestCase):
    def test_shell_talks_to_the_agent_over_a_socket_and_launches_no_process(self):
        controller = source(CORE / "PolkitAgentController.qml")
        for forbidden in ("Process", "quickshell", "ipc", "execDetached", "Quickshell.exec", "sender", "sync()"):
            with self.subTest(forbidden=forbidden):
                self.assertNotIn(forbidden, controller)
        self.assertEqual(controller.count("Socket {"), 1)
        self.assertIn("/swayshell-polkit.sock", controller)
        self.assertIn('startsWith("/")', controller)
        # No timer may do work per tick other than writing to the open socket or retrying a closed one.
        timers = re.findall(r"Timer \{(.*?)\n    \}", controller, re.S)
        self.assertEqual(len(timers), 2)
        heartbeat, retry = timers
        self.assertIn("interval: 1000", heartbeat)
        self.assertIn("running: socket.connected", heartbeat)
        # The heartbeat carries the full state line, never a bare keep-alive the agent could not recover from.
        self.assertIn("controller.dismiss()", heartbeat)
        self.assertNotIn("ping", controller)
        self.assertIn("if (socket.connected)", retry)
        self.assertEqual(controller.count("console.warn"), 2)
        self.assertIn("outageReported", retry)

    def test_agent_listens_on_a_private_socket_instead_of_ipc(self):
        entry = source(ROOT / "shell" / "polkit.qml")
        self.assertNotIn("IpcHandler", entry)
        self.assertEqual(entry.count("SocketServer {"), 1)
        self.assertIn('runtimeDirectory + "/swayshell-polkit.sock"', entry)
        self.assertIn('startsWith("/")', entry)
        self.assertIn("typeof message.blocked !== \"boolean\"", entry)
        self.assertIn("typeof message.output !== \"string\"", entry)
        self.assertIn("maximumLine", entry)
        self.assertEqual(entry.count("interval: 3000"), 1)
        self.assertNotIn("ping", entry)
        self.assertIn("onConnectedChanged", entry)
        # The only place that lowers the block is a validated state line; the watchdog and a closed socket raise it.
        self.assertEqual(len(re.findall(r"agent\.blocked = false", entry)), 0)
        self.assertEqual(entry.count("agent.blocked = message.blocked"), 1)

    def test_documentation_describes_the_heartbeat_as_the_full_state_not_a_ping(self):
        self.assertNotIn("ping", source(ROOT / "docs" / "polkit.md"))

    def test_nothing_in_the_repository_calls_the_agent_through_quickshell_ipc(self):
        for path in (ROOT / "shell").rglob("*.qml"):
            with self.subTest(path=path.name):
                text = source(path)
                self.assertNotIn('"ipc"', text)
                self.assertNotIn('target: "polkit"', text)


class PolkitPromptQmlTests(unittest.TestCase):
    @staticmethod
    def environment(directory):
        return {**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QPA_PLATFORMTHEME": "generic",
                "QT_QUICK_BACKEND": "software", "XDG_RUNTIME_DIR": directory,
                "XDG_CACHE_HOME": directory, "XDG_CONFIG_HOME": directory, "XDG_STATE_HOME": directory}

    @staticmethod
    def controller_shell(base, script):
        (base / "Controller.qml").write_text(source(CORE / "PolkitAgentController.qml"), encoding="utf-8")
        (base / "shell.qml").write_text(f'''import QtQuick
import Quickshell
ShellRoot {{
    Controller {{ id: controller }}
    Timer {{
        interval: 2500; running: true
        onTriggered: {{
            {script}
        }}
    }}
    Timer {{ interval: 4600; running: true; onTriggered: Qt.quit() }}
}}
''', encoding="utf-8")

    @unittest.skipUnless(QS, "quickshell requerido para probar el canal con el agente")
    def test_controller_writes_state_on_change_and_repeats_it_as_the_heartbeat_over_the_socket(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            self.controller_shell(base, 'controller.blocked = true; controller.blocked = true; '
                                        'controller.focusedOutput = "$literal; output"; controller.dismiss();')
            server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            self.addCleanup(server.close)
            server.bind(str(base / "swayshell-polkit.sock"))
            server.listen(1)
            server.settimeout(10)
            process = subprocess.Popen([QS, "-p", str(base / "shell.qml"), "--no-color"],  # noqa: S603 - resolved quickshell and local fixture
                                       env=self.environment(directory), text=True,
                                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
            self.addCleanup(process.kill)
            connection, _ = server.accept()
            self.addCleanup(connection.close)
            connection.settimeout(10)
            received = b""
            while True:
                chunk = connection.recv(4096)
                if not chunk:
                    break
                received += chunk
            output, _ = process.communicate(timeout=15)
            self.assertEqual(process.returncode, 0, output)
            lines = received.decode().splitlines()
            initial = '{"blocked":false,"output":""}'
            locked = '{"blocked":true,"output":""}'
            final = '{"blocked":true,"output":"$literal; output"}'
            # Every line is a full state line: there is no bare keep-alive any more.
            self.assertNotIn("ping", lines)
            self.assertTrue(set(lines) <= {initial, locked, final}, lines)
            # Heartbeats repeat the current state, so collapse consecutive repeats to see the transitions.
            transitions = [line for index, line in enumerate(lines) if index == 0 or line != lines[index - 1]]
            self.assertEqual(transitions, [initial, locked, final], lines)
            self.assertEqual(lines[0], initial)
            # Both changes happen in one handler; the repeated blocked=true does not write an extra line.
            self.assertEqual(lines.count(locked), 1, lines)
            # The change, the explicit dismiss() and at least one heartbeat while the state is unchanged.
            self.assertGreaterEqual(lines.count(final), 3, lines)
            self.assertGreaterEqual(lines.count(initial), 2, lines)
            self.assertNotIn("no se pudo contactar", output)

    @unittest.skipUnless(QS, "quickshell requerido para probar el canal con el agente")
    def test_controller_retries_without_processes_and_reports_the_outage_once(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            self.controller_shell(base, "")
            result = subprocess.run([QS, "-p", str(base / "shell.qml"), "--no-color"],  # noqa: S603 - resolved quickshell and local fixture
                                    env=self.environment(directory), text=True, capture_output=True, timeout=20)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertEqual((result.stdout + result.stderr).count("no se pudo contactar"), 1,
                             result.stdout + result.stderr)

    @unittest.skipUnless(QS, "quickshell requerido para probar el canal con el shell")
    def test_agent_accepts_only_valid_lines_on_an_owner_only_socket_and_blocks_when_they_stop(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            entry = source(ROOT / "shell" / "polkit.qml").replace("import qs.core\n", "")
            entry = entry.replace("PolkitAgentService {", "FakeService {")
            (base / "shell.qml").write_text(entry, encoding="utf-8")
            (base / "FakeService.qml").write_text('''import QtQuick
QtObject {
    property string focusedOutput: ""
    property bool blocked: false
    onBlockedChanged: console.log("AGENT blocked=" + blocked + " output=" + focusedOutput)
}
''', encoding="utf-8")
            process = subprocess.Popen([QS, "-p", str(base / "shell.qml"), "--no-color"],  # noqa: S603 - resolved quickshell and local fixture
                                       env=self.environment(directory), text=True, umask=0o077,
                                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
            self.addCleanup(process.kill)
            path = base / "swayshell-polkit.sock"
            client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            self.addCleanup(client.close)
            for _ in range(100):
                try:
                    client.connect(str(path))
                    break
                except OSError:
                    time.sleep(0.1)
            else:
                self.fail("el agente no abrió el socket")
            self.assertEqual(path.stat().st_mode & 0o777, 0o700)  # srwx------: solo el propietario
            # The agent starts blocked: a valid line over the length limit would lift the block and be logged.
            oversized = json.dumps({"blocked": False, "output": "A" * 300}, separators=(",", ":"))
            self.assertGreater(len(oversized), 256)
            # "ping" is no longer a command, so it is rejected like any other invalid line.
            for line in (oversized, '{"blocked":false,"output":"DP-1"}', "ping", "garbage", '{"blocked":"no","output":1}',
                         '{"blocked":false}', "null", '{"blocked":false,"output":"DP-2"}'):
                client.sendall(line.encode() + b"\n")
            time.sleep(4.5)
            process.terminate()
            output, _ = process.communicate(timeout=15)
            states = [line for line in output.splitlines() if line.startswith("AGENT ") or " AGENT " in line]
            self.assertTrue(any("blocked=false output=DP-1" in line for line in states), output)
            self.assertFalse(any("output=1" in line for line in states), output)
            self.assertFalse(any("output=AAAA" in line for line in states), output)
            self.assertTrue(states[-1].endswith("blocked=true output=DP-2"), output)

    @unittest.skipUnless(QS, "quickshell requerido para probar el cierre del canal con el shell")
    def test_agent_blocks_at_once_when_the_shell_closes_the_socket(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            entry = source(ROOT / "shell" / "polkit.qml").replace("import qs.core\n", "")
            entry = entry.replace("PolkitAgentService {", "FakeService {")
            (base / "shell.qml").write_text(entry, encoding="utf-8")
            (base / "FakeService.qml").write_text('''import QtQuick
QtObject {
    property string focusedOutput: ""
    property bool blocked: false
    onBlockedChanged: console.log("AGENT blocked=" + blocked + " output=" + focusedOutput)
}
''', encoding="utf-8")
            process = subprocess.Popen([QS, "-p", str(base / "shell.qml"), "--no-color"],  # noqa: S603 - resolved quickshell and local fixture
                                       env=self.environment(directory), text=True, umask=0o077,
                                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
            self.addCleanup(process.kill)
            path = base / "swayshell-polkit.sock"
            client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            self.addCleanup(client.close)
            for _ in range(100):
                try:
                    client.connect(str(path))
                    break
                except OSError:
                    time.sleep(0.1)
            else:
                self.fail("el agente no abrió el socket")
            client.sendall(b'{"blocked":false,"output":"DP-1"}\n')
            time.sleep(0.8)  # unlocked by the state line, well inside the 3 s watchdog
            client.close()
            time.sleep(1.2)  # 2 s since the last line: only the closed socket can have blocked the agent
            process.terminate()
            output, _ = process.communicate(timeout=15)
            states = [line.split("AGENT ", 1)[1] for line in output.splitlines() if "AGENT blocked=" in line]
            # Fail closed at start, unlocked by the line, blocked again by the close and not by the watchdog.
            self.assertEqual(states, ["blocked=true output=", "blocked=false output=DP-1",
                                      "blocked=true output=DP-1"], output)

    @unittest.skipUnless(QS, "quickshell requerido para probar la recuperación del agente")
    def test_agent_blocked_by_the_watchdog_recovers_on_the_next_heartbeat_of_the_real_shell(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            agent_dir = base / "agent"
            shell_dir = base / "shell"
            agent_dir.mkdir()
            shell_dir.mkdir()
            entry = source(ROOT / "shell" / "polkit.qml").replace("import qs.core\n", "")
            entry = entry.replace("PolkitAgentService {", "FakeService {")
            (agent_dir / "shell.qml").write_text(entry, encoding="utf-8")
            (agent_dir / "FakeService.qml").write_text('''import QtQuick
QtObject {
    property string focusedOutput: ""
    property bool blocked: false
    onBlockedChanged: console.log("AGENT blocked=" + blocked + " output=" + focusedOutput)
}
''', encoding="utf-8")
            # The real controller, unlocked, with no timer that could quit while it is suspended.
            (shell_dir / "Controller.qml").write_text(source(CORE / "PolkitAgentController.qml"), encoding="utf-8")
            (shell_dir / "shell.qml").write_text('''import QtQuick
import Quickshell
ShellRoot {
    Controller { }
}
''', encoding="utf-8")
            environment = self.environment(directory)
            agent = subprocess.Popen([QS, "-p", str(agent_dir / "shell.qml"), "--no-color"],  # noqa: S603 - resolved quickshell and local fixture
                                     env=environment, text=True, umask=0o077,
                                     stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
            self.addCleanup(agent.kill)
            for _ in range(100):
                if (base / "swayshell-polkit.sock").exists():
                    break
                time.sleep(0.1)
            else:
                self.fail("el agente no abrió el socket")
            controller = subprocess.Popen([QS, "-p", str(shell_dir / "shell.qml"), "--no-color"],  # noqa: S603 - resolved quickshell and local fixture
                                          env=environment, text=True,
                                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            self.addCleanup(controller.kill)
            time.sleep(2.5)  # connected, unlocked state delivered, heartbeat running
            # A shell thread stuck for more than 3 s: the connection stays open but nothing is written.
            controller.send_signal(signal.SIGSTOP)
            time.sleep(4.5)
            controller.send_signal(signal.SIGCONT)
            time.sleep(3)  # the resumed shell sends only its heartbeat (the state did not change)
            agent.terminate()
            output, _ = agent.communicate(timeout=15)
            controller.terminate()
            controller.wait(timeout=15)
            states = [line.split("AGENT ", 1)[1] for line in output.splitlines() if "AGENT blocked=" in line]
            # Fail closed at start, unlocked by the shell, blocked by the watchdog, lifted by the next heartbeat.
            self.assertEqual(states, ["blocked=true output=", "blocked=false output=",
                                      "blocked=true output=", "blocked=false output="], output)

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
