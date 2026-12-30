import json
import os
import re
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
NODE = shutil.which("node")
QS = shutil.which("quickshell") or shutil.which("qs")
sys.path.insert(0, str(ROOT))
from tests.unit import profile_env  # noqa: F401 - throwaway profile
from tests.unit.probe_process import run_in_group


class WorkspaceAppearanceTests(unittest.TestCase):
    def test_widget_uses_occupancy_and_theme_tokens(self):
        service = (ROOT / "shell/core/WorkspaceService.qml").read_text(encoding="utf-8")
        widget = (ROOT / "shell/modules/workspaces/Widget.qml").read_text(encoding="utf-8")
        self.assertIn('subscriptions: ["window", "workspace"]', service)
        self.assertIn('["--raw", "--type", "get_tree"]', service)
        self.assertRegex(service, r"occupied: .*\.has\(workspace\.name\)")
        self.assertIn("workspace?.occupied", widget)
        self.assertIn("Theme.barForeground", widget)
        self.assertIn("Theme.muted", widget)
        # No theme opacity fades the label of an empty workspace or of a module chip (4.5:1 contrast).
        theme = (ROOT / "shell/core/Theme.qml").read_text(encoding="utf-8")
        self.assertNotRegex(theme, r"workspace(?:Inactive|Absent)Opacity")
        self.assertNotRegex(widget, r"(?m)^\s*opacity:")
        icon_button = (ROOT / "shell/ui/IconButton.qml").read_text(encoding="utf-8")
        self.assertIn("opacity: button.showWorkspaceMarker ? 0 : 1", icon_button)
        editor = (ROOT / "shell/modules/startmenu/BarLayoutEditor.qml").read_text(encoding="utf-8")
        self.assertNotRegex(editor, r"workspace(?:Inactive|Absent)Opacity")
        self.assertRegex(editor, r'status === "active"\s+\? Theme\.text : Theme\.muted')
        self.assertIn("Theme.plainText(modelData.label, 16)", widget)

    @unittest.skipUnless(QS, "quickshell requerido para probar los espacios de trabajo")
    def test_workspace_colors_and_active_accent_in_transparent_and_glass_bars(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            shell = root / "shell"
            shell.mkdir()
            for name in ("core", "ui", "modules"):
                (shell / name).symlink_to(ROOT / "shell" / name, target_is_directory=True)
            (root / "themes").symlink_to(ROOT / "themes", target_is_directory=True)
            (shell / "shell.qml").write_text("""
import QtQuick
import Quickshell
import qs.core
import "modules/workspaces" as Workspaces

ShellRoot {
    WorkspaceService { id: service }

    Item {
        Workspaces.Widget {
            id: bar
            settings: ({count: 5})
            screen: ({name: "TEST"})
            services: ({workspaces: {values: []}})
            width: implicitWidth
            height: Theme.controlHeight
        }
    }

    function snapshot() {
        const delegates = bar.children[1].children.filter(item => item.workspaceIndicator);
        return {
            foreground: Theme.barForeground.toString(), muted: Theme.muted.toString(),
            accent: Theme.barAccent.toString(), warning: Theme.warning.toString(), flat: Theme.swayLook,
            buttons: delegates.map(button => {
                let caption = null;
                for (const child of button.children[1].children) {
                    for (const line of child.children) {
                        if (line.objectName === "caption")
                            caption = line;
                    }
                }
                return {label: caption.text, ink: caption.color.toString(),
                    opacity: button.opacity * caption.opacity,
                    accent: button.showWorkspaceMarker ? button.children[0].color.toString()
                        : button.border.width > 0 ? button.border.color.toString() : button.color.toString(),
                    accented: button.showWorkspaceMarker || button.color.a > 0 || button.border.width > 0};
            })
        };
    }

    Timer {
        interval: 100
        running: true
        onTriggered: {
            const tree = {type: "root", nodes: [{type: "output", nodes: [
                {type: "workspace", name: "1", nodes: [{type: "con", nodes: []}]},
                {type: "workspace", name: "2", nodes: [
                    {type: "con", nodes: [{type: "con", shell: "xdg_shell", app_id: null}]}]},
                {type: "workspace", name: "3"},
                {type: "workspace", name: "5", floating_nodes: [
                    {type: "floating_con", nodes: [{type: "con", window: 123}]}]}
            ]}]};
            const occupied = service.occupiedWorkspaceNames(tree);
            const values = [1, 2, 3, 5].map(number => ({
                number, name: String(number), monitor: {name: "TEST"}, active: number === 3,
                urgent: false, occupied: occupied.has(String(number))
            }));
            bar.services = {workspaces: {values}};
            const snapshots = [];
            for (const theme of ["cielo", "retro-terminal"]) {
                Theme.themeName = theme;
                for (const mode of ["transparent", "glass"]) {
                    Theme.background = {mode, color: "auto", transparency: mode === "transparent" ? 100 : 60};
                    for (const look of ["swayshell", "catppuccin"]) {
                        Theme.barLook = look;
                        snapshots.push(Object.assign({theme, mode}, snapshot()));
                    }
                }
            }
            Theme.barLook = "swayshell";
            bar.services = {workspaces: {values: values.map(workspace => {
                if (workspace.number === 2)
                    return Object.assign({}, workspace, {occupied: false});
                if (workspace.number === 3)
                    return Object.assign({}, workspace, {urgent: true});
                return workspace;
            })}};
            console.log("RESULT " + JSON.stringify({snapshots, updated: snapshot()}));
            Qt.quit();
        }
    }
}
""", encoding="utf-8")
            env = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QPA_PLATFORMTHEME": "generic",
                   "QT_QUICK_BACKEND": "software", "XDG_RUNTIME_DIR": directory,
                   "XDG_CACHE_HOME": directory, "XDG_CONFIG_HOME": directory, "XDG_STATE_HOME": directory}
            for variable in ("WAYLAND_DISPLAY", "SWAYSOCK", "I3SOCK"):
                env.pop(variable, None)
            result = run_in_group(
                [QS, "-p", str(shell / "shell.qml"), "--no-color"], env=env,
                timeout=15,
            )
        output = result.stdout + result.stderr
        self.assertEqual(result.returncode, 0, output)
        for error in ("ReferenceError", "TypeError", "Binding loop"):
            self.assertNotIn(error, output)
        payload = next((line.split("RESULT ", 1)[1] for line in output.splitlines()
                        if "RESULT " in line), None)
        self.assertIsNotNone(payload, output)
        result = json.loads(payload)
        self.assertEqual(len(result["snapshots"]), 8)
        expected_foregrounds = {"cielo": "#ffffff", "retro-terminal": "#cdd6f4"}
        for state in result["snapshots"]:
            with self.subTest(theme=state["theme"], mode=state["mode"], flat=state["flat"]):
                self.assertEqual([button["label"] for button in state["buttons"]], list("12345"))
                empty, occupied, active, absent, floating = state["buttons"]
                self.assertEqual(occupied["ink"], expected_foregrounds[state["theme"]])
                self.assertEqual(floating["ink"], state["foreground"])
                self.assertEqual(occupied["opacity"], 1)
                for button in (empty, absent):
                    self.assertEqual(button["ink"], state["muted"])
                    self.assertNotEqual(button["ink"], occupied["ink"])
                    # Told apart by the muted ink alone: Theme.muted keeps 4.5:1 on the bar, a faded one would not.
                    self.assertEqual(button["opacity"], 1)
                self.assertTrue(active["accented"])
                self.assertEqual(active["accent"], state["accent"])
                self.assertFalse(occupied["accented"])
        updated = result["updated"]
        self.assertEqual(updated["buttons"][1]["ink"], updated["muted"])
        self.assertEqual(updated["buttons"][2]["ink"], updated["warning"])
        self.assertTrue(updated["buttons"][2]["accented"])
        self.assertEqual(updated["buttons"][2]["accent"], updated["accent"])


class LateOutputIpc:
    """Servidor i3-ipc falso de un arranque sin salidas: GET_WORKSPACES responde [] hasta plug()."""

    RUN_COMMAND, GET_WORKSPACES, SUBSCRIBE, GET_OUTPUTS = range(4)
    EVENT_WORKSPACE, EVENT_WINDOW = 0x80000000, 0x80000003

    def __init__(self, path):
        self.requests = []  # tipos pedidos, en orden de llegada
        self.moved = False
        self.subscribers = []  # (conexión, temas) de cada suscripción
        self._lock = threading.Lock()
        self.server = socket.socket(socket.AF_UNIX)
        self.server.bind(str(path))
        self.server.listen()
        threading.Thread(target=self._accept, daemon=True).start()

    def close(self):
        try:
            self.server.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        self.server.close()

    def _accept(self):
        while True:
            try:
                client = self.server.accept()[0]
            except OSError:
                return
            client.settimeout(30)
            threading.Thread(target=self._serve, args=(client,), daemon=True).start()

    @staticmethod
    def _send(client, kind, data):
        payload = json.dumps(data).encode()
        client.sendall(struct.pack("=6sII", b"i3-ipc", len(payload), kind) + payload)

    @staticmethod
    def _rect():
        return {"x": 0, "y": 0, "width": 1920, "height": 1080}

    def _workspace(self, number):
        return {"id": 100 + number, "num": number, "name": str(number), "output": "TEST",
                "focused": number == 3, "visible": number == 3, "urgent": False, "rect": self._rect()}

    def _serve(self, client):
        try:
            with client, client.makefile("rb") as reader:
                while len(header := reader.read(14)) == 14:
                    _, length, kind = struct.unpack("=6sII", header)
                    payload = reader.read(length)
                    with self._lock:
                        self.requests.append(kind)
                        if kind == self.SUBSCRIBE:
                            self._send(client, kind, {"success": True})
                            self.subscribers.append((client, json.loads(payload)))
                        elif kind == self.GET_WORKSPACES:
                            numbers = (1, 3, 4, 6) if self.moved else ()
                            self._send(client, kind, [self._workspace(number) for number in numbers])
                        elif kind == self.GET_OUTPUTS:
                            self._send(client, kind, [{
                                "id": 1, "name": "TEST", "active": True, "focused": True,
                                "current_workspace": "3", "scale": 1.0, "rect": self._rect(),
                            }] if self.moved else [])
                        else:
                            self._send(client, kind, [{"success": True}])
        except OSError:
            pass  # el shell ya terminó

    def plug(self):
        """Vuelve la salida: como Sway, solo anuncia cada área con un evento «move»."""
        with self._lock:
            self.moved = True
            for number in (1, 3, 4, 6):
                current = {**self._workspace(number), "type": "workspace"}
                self._emit("workspace", self.EVENT_WORKSPACE,
                           {"change": "move", "current": current, "old": None})

    def move_window(self):
        with self._lock:
            self._emit("window", self.EVENT_WINDOW, {"change": "move", "container": {}})

    def _emit(self, topic, kind, data):
        for client, topics in self.subscribers:
            if topic in topics:
                self._send(client, kind, data)

    def listings(self):
        with self._lock:
            return [kind for kind in self.requests if kind in (self.GET_WORKSPACES, self.GET_OUTPUTS)]


class WorkspaceRelistTests(unittest.TestCase):
    @unittest.skipUnless(QS, "quickshell requerido para probar los espacios de trabajo")
    def test_move_events_relist_workspaces_of_a_late_output(self):
        for moves in (True, False):
            with self.subTest(moves=moves):
                self.check_late_output(moves)

    def check_late_output(self, moves):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            shell = root / "shell"
            shell.mkdir()
            (shell / "core").symlink_to(ROOT / "shell/core", target_is_directory=True)
            (root / "themes").symlink_to(ROOT / "themes", target_is_directory=True)
            (shell / "shell.qml").write_text("""
import QtQuick
import Quickshell
import qs.core

ShellRoot {
    WorkspaceService { id: service }

    Timer {
        interval: 2000
        running: true
        onTriggered: {
            console.log("RESULT " + JSON.stringify(service.values));
            Qt.quit();
        }
    }
}
""", encoding="utf-8")
            sway = LateOutputIpc(root / "sway.sock")
            self.addCleanup(sway.close)
            env = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QPA_PLATFORMTHEME": "generic",
                   "QT_QUICK_BACKEND": "software", "XDG_RUNTIME_DIR": directory,
                   "XDG_CACHE_HOME": directory, "XDG_CONFIG_HOME": directory, "XDG_STATE_HOME": directory,
                   "SWAYSOCK": str(root / "sway.sock"), "I3SOCK": str(root / "sway.sock")}
            env.pop("WAYLAND_DISPLAY", None)
            baseline = []  # listas pedidas antes de los eventos
            finished = threading.Event()

            def plug_when_listed():
                # La salida vuelve cuando el shell ya recibió las listas vacías y están suscritas
                # las dos conexiones: la de Quickshell y la del servicio.
                deadline = time.monotonic() + 10
                while not finished.is_set() and time.monotonic() < deadline:
                    if len(sway.subscribers) >= 2 and len(sway.listings()) >= 2:
                        finished.wait(0.2)
                        baseline.extend(sway.listings())
                        if moves:
                            sway.plug()
                        else:
                            sway.move_window()
                        return
                    finished.wait(0.01)

            plugger = threading.Thread(target=plug_when_listed, daemon=True)
            plugger.start()
            try:
                result = run_in_group(
                    [QS, "-p", str(shell / "shell.qml"), "--no-color"], env=env, timeout=15,
                )
            finally:
                finished.set()
                plugger.join(5)
        output = result.stdout + result.stderr
        self.assertEqual(result.returncode, 0, output)
        for error in ("ReferenceError", "TypeError", "Binding loop"):
            self.assertNotIn(error, output)
        self.assertTrue(baseline, output)
        payload = next((line.split("RESULT ", 1)[1] for line in output.splitlines()
                        if "RESULT " in line), None)
        self.assertIsNotNone(payload, output)
        values = json.loads(payload)
        extra = sway.listings()[len(baseline):]
        if not moves:
            # Sin «move» de un área (el de una ventana no cuenta) no se pide nada más.
            self.assertEqual(values, [])
            self.assertEqual(extra, [], output)
            return
        self.assertEqual(sorted(value["number"] for value in values), [1, 3, 4, 6], output)
        self.assertEqual([value["number"] for value in values if value["focused"]], [3])
        self.assertTrue(all(value["monitor"] == {"name": "TEST"} for value in values), values)
        # Los cuatro «move» se agrupan en una sola petición de cada lista, y en ese orden.
        self.assertEqual(extra, [sway.GET_WORKSPACES, sway.GET_OUTPUTS], output)


@unittest.skipUnless(NODE, "node requerido para ejercitar el modelo usado por QML")
class WorkspaceTests(unittest.TestCase):
    def buttons(self, workspaces, count=5, screen="DP-1"):
        result = subprocess.run(  # noqa: S603 - resolved node, fixed local model script
            [NODE, "-e", """
                const fs = require('fs');
                const vm = require('vm');
                const context = vm.createContext({});
                vm.runInContext(fs.readFileSync(process.argv[1], 'utf8'), context);
                const input = JSON.parse(fs.readFileSync(0, 'utf8'));
                console.log(JSON.stringify(context.buttons(input.workspaces, input.count, input.screen)));
            """, str(ROOT / "shell/modules/workspaces/WorkspaceModel.js")],
            input=json.dumps({"workspaces": workspaces, "count": count, "screen": screen}),
            text=True, capture_output=True, check=True, timeout=5,
        )
        return json.loads(result.stdout)

    def test_empty_sway_still_has_five_workspaces(self):
        buttons = self.buttons([])
        self.assertEqual([button["label"] for button in buttons], ["1", "2", "3", "4", "5"])
        self.assertTrue(all(button["workspace"] is None for button in buttons))

    def test_existing_numbered_workspace_fills_slot_and_extras_follow_fixed_range(self):
        active = {"number": 2, "name": "2: web", "active": True, "urgent": False,
                  "monitor": {"name": "DP-1"}}
        extra = {"number": 9, "name": "9", "active": False, "urgent": True,
                 "monitor": {"name": "DP-1"}}
        named = {"number": -1, "name": "chat", "active": False, "urgent": False,
                 "monitor": {"name": "DP-1"}}
        buttons = self.buttons([extra, active, named])
        self.assertEqual([button["label"] for button in buttons],
                         ["1", "2", "3", "4", "5", "chat", "9"])
        self.assertEqual(buttons[1]["workspace"], active)
        self.assertEqual(buttons[5]["workspace"], named)
        self.assertEqual(buttons[6]["workspace"], extra)
        self.assertIsNone(buttons[0]["workspace"])

    def test_count_changes_range_without_losing_existing_workspaces(self):
        workspaces = [{"number": 2, "name": "2", "monitor": {"name": "DP-1"}}]
        self.assertEqual([button["label"] for button in self.buttons(workspaces, 1)], ["1", "2"])
        buttons = self.buttons(workspaces, 10)
        self.assertEqual([button["number"] for button in buttons], [1, 2, 3, 4, 5, 6, 7, 8, 9, 10])
        self.assertEqual(buttons[1]["workspace"], workspaces[0])

    def test_extras_are_sorted_numerically_and_ties_keep_input_order(self):
        workspaces = [{"number": number, "name": name, "monitor": {"name": "DP-1"}}
                      for number, name in [(12, "12"), (9, "9"), (-1, "chat"),
                                           (9, "9: web"), (6, "6")]]
        extras = self.buttons(workspaces)[5:]
        self.assertEqual([b["number"] for b in extras], [-1, 6, 9, 9, 12])
        self.assertEqual([b["label"] for b in extras], ["chat", "6", "9", "9: web", "12"])

    def click(self, screen, existing=False):
        source = (ROOT / "shell/core/WorkspaceService.qml").read_text(encoding="utf-8")
        handler = re.search(r"function activate\([^\n]+\{(.*?)^    \}", source, re.DOTALL | re.MULTILINE)
        self.assertIsNotNone(handler)
        result = subprocess.run(  # noqa: S603 - resolved node, local QML handler in isolated context
            [NODE, "-e", """
                const fs = require('fs');
                const vm = require('vm');
                const input = JSON.parse(fs.readFileSync(0, 'utf8'));
                const calls = [];
                vm.runInNewContext('(function () {' + input.handler + '})()', {
                    output: input.screen,
                    entry: {number: 3, workspace: input.existing ? {name: '3: web'} : null},
                    I3: {
                        workspaces: {values: [
                            {name: '3: web', lastIpcObject: {output: 'HDMI-1'},
                                activate: () => calls.push('remote')},
                            {name: '3: web', lastIpcObject: {output: 'DP-1'},
                                activate: () => calls.push('activate')},
                        ]},
                        dispatch: command => calls.push(command),
                    },
                }, {timeout: 1000});
                console.log(JSON.stringify(calls));
            """],
            input=json.dumps({"handler": handler.group(1), "screen": screen, "existing": existing}),
            text=True, capture_output=True, check=True, timeout=5,
        )
        return json.loads(result.stdout)

    def test_empty_slot_focuses_own_output_before_creating_workspace(self):
        for screen in ["DP-1", "HDMI-A-1", "eDP_1.2"]:
            with self.subTest(screen=screen):
                self.assertEqual(self.click(screen),
                                 ["focus output " + screen, "workspace number 3"])

    def test_unsafe_output_names_cannot_dispatch_commands(self):
        for screen in ["", "DP-1; exec bad", "DP-1, workspace 9", 'DP-1"', "DP-1\n", None]:
            with self.subTest(screen=screen):
                self.assertEqual(self.click(screen), [])

    def test_existing_workspace_uses_activation(self):
        self.assertEqual(self.click("DP-1", existing=True), ["activate"])

    def test_each_monitor_only_binds_its_own_workspaces_and_extras(self):
        local = {"number": 2, "name": "2", "monitor": {"name": "DP-1"}}
        remote = {"number": 2, "name": "2: web", "active": True,
                  "monitor": {"name": "HDMI-A-1"}}
        remote_only = {"number": 3, "name": "3", "monitor": {"name": "HDMI-A-1"}}
        local_extra = {"number": 9, "name": "9", "monitor": {"name": "DP-1"}}
        remote_extra = {"number": -1, "name": "chat", "monitor": {"name": "HDMI-A-1"}}
        workspaces = [remote, local, remote_only, local_extra, remote_extra,
                      {"number": 4, "name": "4"},
                      {"number": 10, "name": "10", "monitor": None}]
        primary = self.buttons(workspaces)
        secondary = self.buttons(workspaces, screen="HDMI-A-1")
        self.assertEqual(primary[1]["workspace"], local)
        self.assertIsNone(primary[2]["workspace"])
        self.assertIsNone(primary[3]["workspace"])
        self.assertEqual([b["workspace"] for b in primary if b["workspace"]], [local, local_extra])
        self.assertEqual([b["workspace"] for b in secondary if b["workspace"]],
                         [remote, remote_only, remote_extra])

    def test_duplicate_numbers_prefer_focused_then_active_then_first_and_keep_all_reachable(self):
        first = {"number": 2, "name": "2", "monitor": {"name": "DP-1"}}
        second = {"number": 2, "name": "2: web", "monitor": {"name": "DP-1"}}
        third = {"number": 2, "name": "2: code", "monitor": {"name": "DP-1"}}
        for flags, expected in [({}, first), ({"active": True}, second),
                                ({"focused": True}, second)]:
            with self.subTest(flags=flags):
                candidate = {**second, **flags}
                workspaces = [first, candidate, third]
                buttons = self.buttons(workspaces)
                self.assertEqual(buttons[1]["workspace"], candidate if flags else expected)
                represented = [b["workspace"] for b in buttons if b["workspace"]]
                self.assertCountEqual(represented, workspaces)
                self.assertEqual(len(represented), 3)
                self.assertEqual([b["label"] for b in buttons[5:]],
                                 [w["name"] for w in workspaces if w != buttons[1]["workspace"]])
        buttons = self.buttons([{**first, "active": True}, {**second, "focused": True}])
        self.assertTrue(buttons[1]["workspace"]["focused"])

    def test_invalid_counts_fall_back_to_five(self):
        for count in [None, False, True, 0, -1, 11, 1.5, "3", "", [], {}, 1000000000]:
            with self.subTest(count=count):
                buttons = self.buttons([], count)
                self.assertEqual([b["number"] for b in buttons], [1, 2, 3, 4, 5])

    def test_all_valid_counts_define_the_fixed_range(self):
        for count in range(1, 11):
            with self.subTest(count=count):
                self.assertEqual([b["number"] for b in self.buttons([], count)],
                                 list(range(1, count + 1)))
