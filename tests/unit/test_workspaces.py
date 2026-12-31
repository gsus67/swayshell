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
from typing import ClassVar

ROOT = Path(__file__).resolve().parents[2]
NODE = shutil.which("node")
QS = shutil.which("quickshell") or shutil.which("qs")
SWAY = shutil.which("sway")
SWAYMSG = shutil.which("swaymsg")
sys.path.insert(0, str(ROOT))
from tests.unit import profile_env  # noqa: F401 - throwaway profile
from tests.unit.probe_process import popen_in_group, run_in_group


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
                   "XDG_CACHE_HOME": directory, "XDG_CONFIG_HOME": directory, "XDG_STATE_HOME": directory,
                   "QT_LOGGING_RULES": "qml.debug=true;js.debug=true"}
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
    """Servidor i3-ipc falso de un arranque sin salidas: GET_WORKSPACES responde [] hasta move()."""

    RUN_COMMAND, GET_WORKSPACES, SUBSCRIBE, GET_OUTPUTS, GET_TREE = range(5)
    EVENT_WORKSPACE, EVENT_WINDOW = 0x80000000, 0x80000003

    def __init__(self, path):
        self.requests = []  # tipos pedidos, en orden de llegada
        self.layout = {}  # número de área -> salida
        self.focused = None  # número del área enfocada
        self.shown = {}  # salida -> número del área que muestra
        self.names = {}  # número de área -> nombre, si se renombró
        self.panel = False  # un panel tiene el foco de teclado: ningún nodo del árbol está «focused»
        self.subscribers = []  # (conexión, temas) de cada suscripción
        self.failures = []  # respuestas erróneas para los próximos GET_TREE
        self.held = None  # lista: los GET_TREE quedan sin responder, con el árbol del momento de pedirlos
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
        return {"id": 100 + number, "num": number, "name": self.names.get(number, str(number)),
                "output": self.layout[number],
                "focused": number == self.focused, "visible": number == self.shown[self.layout[number]],
                "urgent": False, "rect": self._rect()}

    def _outputs(self):
        return [{"id": index, "name": name, "active": True, "focused": name == self.layout[self.focused],
                 "current_workspace": str(self.shown[name]), "scale": 1.0, "rect": self._rect()}
                for index, name in enumerate(sorted(set(self.layout.values())), 1)]

    def _tree(self):
        # Como Sway: cada lista «focus» ordena los hijos por foco reciente, haya o no un nodo «focused».
        numbers = sorted(self.layout, key=lambda number: number != self.focused)
        ids = {name: index for index, name in enumerate(dict.fromkeys(self.layout[n] for n in numbers), 1)}
        return {"type": "root", "focus": list(ids.values()), "nodes": [
            {"type": "output", "id": ids[name], "name": name,
             "focus": [100 + number for number in sorted(numbers, key=lambda n: n != self.shown[name])
                       if self.layout[number] == name],
             "nodes": [
                 {"type": "workspace", "id": 100 + number, "num": number,
                  "name": self.names.get(number, str(number)), "urgent": False,
                  "focused": number == self.focused and not self.panel}
                 for number, output in self.layout.items() if output == name]}
            for name in sorted(ids)]}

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
                            self._send(client, kind, [self._workspace(number) for number in self.layout])
                        elif kind == self.GET_OUTPUTS:
                            self._send(client, kind, self._outputs())
                        elif kind == self.GET_TREE:
                            if self.failures:
                                self._send(client, kind, self.failures.pop(0))
                            elif self.held is not None:
                                self.held.append((client, self._tree()))
                            else:
                                self._send(client, kind, self._tree())
                        else:
                            self._send(client, kind, [{"success": True}])
        except OSError:
            pass  # el shell ya terminó
        finally:
            with self._lock:
                self.subscribers = [item for item in self.subscribers if item[0] is not client]

    def move(self, layout, focused):
        """Cambian las salidas: como Sway, solo anuncia cada área con un evento «move»."""
        with self._lock:
            self.layout, self.focused = dict(layout), focused
            # Cada salida muestra su primera área, y la enfocada la suya.
            self.shown = {output: number for number, output in reversed(self.layout.items())}
            self.shown[self.layout[focused]] = focused
            for number in self.layout:
                current = {**self._workspace(number), "type": "workspace"}
                self._emit("workspace", self.EVENT_WORKSPACE,
                           {"change": "move", "current": current, "old": None})

    def move_to_output(self, number, output):
        """«move workspace to output»: el área vacía que mostraba el destino se cierra antes del «move»."""
        with self._lock:
            closed = self.shown[output]
            self._emit("workspace", self.EVENT_WORKSPACE,
                       {"change": "empty", "current": {**self._workspace(closed), "type": "workspace"},
                        "old": None})
            del self.layout[closed]
            source, self.layout[number] = self.layout[number], output
            self.shown[output] = number
            if self.shown[source] == number:
                self.shown[source] = next(n for n, name in self.layout.items() if name == source)
            current = {**self._workspace(number), "type": "workspace"}
            self._emit("workspace", self.EVENT_WORKSPACE,
                       {"change": "move", "current": current, "old": None})

    def focus(self, number):
        with self._lock:
            old = {**self._workspace(self.focused), "type": "workspace"}
            self.focused = number
            self.shown[self.layout[number]] = number
            current = {**self._workspace(number), "type": "workspace"}
            self._emit("workspace", self.EVENT_WORKSPACE,
                       {"change": "focus", "current": current, "old": old})

    def create(self, number, changes):
        """Un área nueva en «TEST»: al ir a ella, Sway anuncia «init» y después «focus»."""
        with self._lock:
            old = {**self._workspace(self.focused), "type": "workspace"}
            self.layout[number] = "TEST"
            for change in changes:
                if change == "focus":
                    self.focused = self.shown["TEST"] = number
                current = {**self._workspace(number), "type": "workspace"}
                self._emit("workspace", self.EVENT_WORKSPACE,
                           {"change": change, "current": current, "old": old if change == "focus" else None})

    def answer_held_tree(self):
        with self._lock:
            client, tree = self.held[0]
            self._send(client, self.GET_TREE, tree)

    def rename(self, number, name):
        with self._lock:
            self.names[number] = name
            current = {**self._workspace(number), "type": "workspace"}
            self._emit("workspace", self.EVENT_WORKSPACE,
                       {"change": "rename", "current": current, "old": None})

    def move_window(self):
        with self._lock:
            self._emit("window", self.EVENT_WINDOW, {"change": "move", "container": {}})

    def _emit(self, topic, kind, data):
        for client, topics in self.subscribers:
            if topic in topics:
                try:
                    self._send(client, kind, data)
                except OSError:
                    pass  # conexión ya cerrada: las demás reciben el evento igual

    def count(self, kind):
        with self._lock:
            return self.requests.count(kind)

    def listings(self):
        with self._lock:
            return [kind for kind in self.requests if kind in (self.GET_WORKSPACES, self.GET_OUTPUTS)]


class WorkspaceRelistTests(unittest.TestCase):
    LAYOUT: ClassVar[dict[int, str]] = {1: "TEST", 3: "TEST", 4: "TEST", 6: "TEST"}

    @unittest.skipUnless(QS, "quickshell requerido para probar los espacios de trabajo")
    def test_move_events_show_workspaces_of_a_late_output(self):
        for moves in (True, False):
            with self.subTest(moves=moves):
                baseline = []  # árboles pedidos antes del evento

                def plug(sway, baseline=baseline, moves=moves):
                    baseline.append(sway.count(sway.GET_TREE))
                    if moves:
                        sway.move(self.LAYOUT, 3)
                    else:
                        sway.move_window()

                sway, states, output = self.run_service([plug])
                values = states[-1][1]
                self.assertGreater(sway.count(sway.GET_TREE), baseline[0], output)
                if not moves:
                    self.assertEqual(values, [])
                    continue
                self.assertEqual(sorted(value["number"] for value in values), [1, 3, 4, 6], output)
                self.assertEqual([value["number"] for value in values if value["focused"]], [3])
                self.assertEqual([value["number"] for value in values if value["active"]], [3])
                self.assertTrue(all(value["monitor"] == {"name": "TEST"} for value in values), values)

    def test_no_shell_file_uses_the_i3_singleton(self):
        # #641: cualquier uso crea el controlador de Quickshell que se cierra al quitar una salida.
        for path in sorted((ROOT / "shell").rglob("*.qml")):
            with self.subTest(path=str(path.relative_to(ROOT))):
                source = re.sub(r"//.*", "", path.read_text(encoding="utf-8"))
                self.assertNotRegex(source, r"(?<![\w.])I3\b")

    @staticmethod
    def marks(values, flag):
        return sorted((value["monitor"]["name"], value["number"]) for value in values if value[flag])

    @unittest.skipUnless(QS, "quickshell requerido para probar los espacios de trabajo")
    def test_each_output_marks_the_workspace_it_shows(self):
        both = {**self.LAYOUT, 6: "OTHER"}
        _, states, output = self.run_service([
            lambda sway: sway.move(both, 3),
            lambda sway: sway.focus(6),  # TEST sigue mostrando la 3, ya sin el foco
            lambda sway: sway.focus(4),
            lambda sway: sway.move(self.LAYOUT, 4),  # la otra salida se va
            lambda sway: sway.move(both, 4),  # y vuelve
        ])
        seen = iter((self.marks(values, "active"), self.marks(values, "focused")) for _, values in states)
        # Estos estados aparecen en este orden (puede haber intermedios) y el último se mantiene.
        for active, focused in (
            ([("OTHER", 6), ("TEST", 3)], [("TEST", 3)]),
            ([("OTHER", 6), ("TEST", 3)], [("OTHER", 6)]),
            ([("OTHER", 6), ("TEST", 4)], [("TEST", 4)]),
            ([("TEST", 4)], [("TEST", 4)]),
            ([("OTHER", 6), ("TEST", 4)], [("TEST", 4)]),
        ):
            self.assertIn((active, focused), seen, output)
        self.assertEqual(self.marks(states[-1][1], "active"), [("OTHER", 6), ("TEST", 4)], output)

    @unittest.skipUnless(QS, "quickshell requerido para probar los espacios de trabajo")
    def test_a_move_that_closes_the_empty_workspace_of_the_other_output(self):
        both = {**self.LAYOUT, 6: "OTHER"}
        # run_service comprueba que el shell termina con código 0: no se cierra por la secuencia.
        _, states, output = self.run_service([
            lambda sway: sway.move(both, 3),
            lambda sway: sway.focus(6),  # Quickshell anota la 6 como el área de OTHER
            lambda sway: sway.focus(3),
            lambda sway: sway.move_to_output(3, "OTHER"),  # «empty» de la 6 y «move» de la 3
        ])
        before = [values for _, values in states if len(values) == len(both)]
        self.assertTrue(before, output)
        self.assertEqual(self.marks(before[-1], "active"), [("OTHER", 6), ("TEST", 3)], output)
        name, values = states[-1]
        self.assertEqual(name, "OTHER", output)
        self.assertEqual(sorted(value["number"] for value in values), [1, 3, 4], output)
        self.assertEqual(self.marks(values, "focused"), [("OTHER", 3)], output)
        self.assertEqual(self.marks(values, "active"), [("OTHER", 3), ("TEST", 1)], output)

    @unittest.skipUnless(QS, "quickshell requerido para probar los espacios de trabajo")
    def test_focus_follows_an_output_that_leaves_and_returns(self):
        both = {**self.LAYOUT, 6: "OTHER"}
        _, states, output = self.run_service([
            lambda sway: sway.move(both, 3),
            lambda sway: sway.focus(6),
            lambda sway: sway.move(self.LAYOUT, 3),  # la salida se va sin ningún evento «focus»
            lambda sway: sway.move(both, 6),  # y vuelve, también sin él
        ])
        seen = iter((name, [value["number"] for value in values if value["focused"]])
                    for name, values in states)
        # Los cuatro estados aparecen en este orden (puede haber intermedios) y el último se mantiene.
        for expected in (("TEST", [3]), ("OTHER", [6]), ("TEST", [3]), ("OTHER", [6])):
            self.assertIn(expected, seen, output)
        self.assertEqual(states[-1][0], "OTHER", output)
        self.assertEqual([value["number"] for value in states[-1][1] if value["focused"]], [6], output)

    @unittest.skipUnless(QS, "quickshell requerido para probar los espacios de trabajo")
    def test_tree_without_a_focused_node_follows_the_focus_lists(self):
        both = {**self.LAYOUT, 6: "OTHER"}

        def unplug_with_panel(sway):
            sway.panel = True
            sway.move(self.LAYOUT, 3)  # la salida enfocada se va sin ningún evento «focus»
            sway.move_window()

        _, states, output = self.run_service([
            lambda sway: sway.move(both, 3),
            lambda sway: sway.focus(6),
            unplug_with_panel,
        ])
        self.assertIn("OTHER", [name for name, _ in states], output)
        self.assertEqual(states[-1][0], "TEST", output)
        self.assertEqual([value["number"] for value in states[-1][1] if value["focused"]], [3], output)

    @unittest.skipUnless(QS, "quickshell requerido para probar los espacios de trabajo")
    def test_renaming_the_focused_workspace_keeps_it_focused(self):
        _, states, output = self.run_service([
            lambda sway: sway.move(self.LAYOUT, 3),
            lambda sway: sway.rename(3, "3:web"),
        ])
        focused = [(value["number"], value["name"]) for value in states[-1][1] if value["focused"]]
        self.assertEqual(focused, [(3, "3:web")], output)

    @unittest.skipUnless(QS, "quickshell requerido para probar los espacios de trabajo")
    def test_events_list_a_new_workspace_before_its_tree_is_read(self):
        for changes, current in ((("init", "focus"), 7), (("focus",), 7), (("init",), 3)):
            with self.subTest(changes=changes):

                def create(sway, changes=changes):
                    sway.held = []  # ningún árbol posterior responde: solo cuentan los eventos
                    sway.create(7, changes)

                _, states, output = self.run_service([lambda sway: sway.move(self.LAYOUT, 3), create])
                values = states[-1][1]
                self.assertIn({"number": 7, "name": "7", "monitor": {"name": "TEST"},
                               "focused": current == 7, "active": current == 7,
                               "urgent": False, "occupied": False}, values, output)
                self.assertEqual(self.marks(values, "focused"), [("TEST", current)], output)
                self.assertEqual(self.marks(values, "active"), [("TEST", current)], output)

    @unittest.skipUnless(QS, "quickshell requerido para probar los espacios de trabajo")
    def test_a_tree_older_than_the_event_keeps_the_new_workspace(self):
        def read(sway):
            sway.held = []
            sway.move_window()

        _, states, output = self.run_service([
            lambda sway: sway.move(self.LAYOUT, 3),
            read,
            lambda sway: sway.create(7, ("init", "focus")),
            lambda sway: sway.answer_held_tree(),  # la lectura siguiente queda sin responder
        ])
        self.assertEqual(self.marks(states[-1][1], "focused"), [("TEST", 7)], output)
        self.assertEqual(self.marks(states[-1][1], "active"), [("TEST", 7)], output)

    @unittest.skipUnless(QS, "quickshell requerido para probar los espacios de trabajo")
    def test_a_failed_tree_read_is_retried_twice(self):
        # None: swaymsg falla; {}: responde algo que no es el árbol; broken: un árbol que no se puede
        # aplicar, que tampoco debe reiniciar la cuenta de intentos.
        broken = {"type": "root", "nodes": [None]}
        for reply, failures, name in ((None, 2, "3:web"), ({}, 2, "3:web"), (None, 3, "3"), (broken, 3, "3")):
            with self.subTest(reply=reply, failures=failures):
                baseline = []

                def fail(sway, reply=reply, failures=failures, baseline=baseline):
                    baseline.append(sway.count(sway.GET_TREE))
                    sway.failures = [reply] * failures
                    sway.names[3] = "3:web"
                    sway.move_window()

                sway, states, output = self.run_service([lambda sway: sway.move(self.LAYOUT, 3), fail])
                self.assertEqual([value["name"] for value in states[-1][1] if value["number"] == 3],
                                 [name], output)
                self.assertEqual(sway.count(sway.GET_TREE) - baseline[0], 3, output)

    def run_service(self, steps):
        """Ejecuta el servicio, aplica cada paso y devuelve el servidor, los estados leídos y la salida."""
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            shell = root / "shell"
            shell.mkdir()
            shutil.copytree(ROOT / "shell/core", shell / "core")
            (root / "themes").symlink_to(ROOT / "themes", target_is_directory=True)
            # swaymsg falso: pide el árbol al servidor falso, así la prueba no depende de tener Sway.
            swaymsg = root / "swaymsg"
            swaymsg.write_text(f"""#!{sys.executable} -I
import os, socket, struct, sys

connection = socket.socket(socket.AF_UNIX)
connection.connect(os.environ["SWAYSOCK"])
connection.sendall(struct.pack("=6sII", b"i3-ipc", 0, {LateOutputIpc.GET_TREE}))
reader = connection.makefile("rb")
length = struct.unpack("=6sII", reader.read(14))[1]
data = reader.read(length)
sys.stdout.buffer.write(data)
sys.exit(data == b"null")
""", encoding="utf-8")
            swaymsg.chmod(0o700)
            service = shell / "core/WorkspaceService.qml"
            source = service.read_text(encoding="utf-8")
            self.assertIn('"/usr/bin/swaymsg"', source)
            service.write_text(source.replace('"/usr/bin/swaymsg"', json.dumps(str(swaymsg))),
                               encoding="utf-8")
            (shell / "shell.qml").write_text("""
import QtQuick
import Quickshell
import qs.core

ShellRoot {
    WorkspaceService { id: service }

    Timer {
        interval: 200
        running: true
        repeat: true
        onTriggered: console.log("STATE " + JSON.stringify([service.focusedOutput, service.values]))
    }

    Timer {
        interval: """ + str(3000 + 1000 * len(steps)) + """
        running: true
        onTriggered: Qt.quit()
    }
}
""", encoding="utf-8")
            sway = LateOutputIpc(root / "sway.sock")
            self.addCleanup(sway.close)
            env = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QPA_PLATFORMTHEME": "generic",
                   "QT_QUICK_BACKEND": "software", "XDG_RUNTIME_DIR": directory,
                   "XDG_CACHE_HOME": directory, "XDG_CONFIG_HOME": directory, "XDG_STATE_HOME": directory,
                   "SWAYSOCK": str(root / "sway.sock"), "I3SOCK": str(root / "sway.sock"),
                   "QT_LOGGING_RULES": "qml.debug=true;js.debug=true"}
            env.pop("WAYLAND_DISPLAY", None)
            applied = []  # pasos ya aplicados
            finished = threading.Event()

            def drive():
                # Empieza cuando el shell ya pidió el árbol y el servicio está suscrito.
                deadline = time.monotonic() + 10
                while not finished.is_set() and time.monotonic() < deadline:
                    if sway.subscribers and sway.count(sway.GET_TREE):
                        for step in steps:
                            if finished.wait(0.8):
                                return
                            step(sway)
                            applied.append(step)
                        return
                    finished.wait(0.01)

            driver = threading.Thread(target=drive, daemon=True)
            driver.start()
            try:
                result = run_in_group(
                    [QS, "-p", str(shell / "shell.qml"), "--no-color"], env=env, timeout=20,
                )
            finally:
                finished.set()
                driver.join(5)
        output = result.stdout + result.stderr
        self.assertEqual(result.returncode, 0, output)
        for error in ("ReferenceError", "TypeError", "Binding loop"):
            self.assertNotIn(error, output)
        self.assertEqual(len(applied), len(steps), output)
        # Solo el controlador de Quickshell pide estas listas: no debe existir (#641).
        self.assertEqual(sway.listings(), [], output)
        states = [json.loads(line.split("STATE ", 1)[1]) for line in output.splitlines()
                  if "STATE " in line]
        self.assertTrue(states, output)
        return sway, states, output


@unittest.skipUnless(NODE and SWAY and SWAYMSG, "node, sway y swaymsg requeridos")
class SwayWorkspaceNameTests(unittest.TestCase):
    # Un Sway sin pantalla y con su propio socket: nunca el de la sesión de quien ejecuta la prueba.
    def test_quoted_names_reach_sway_unchanged(self):
        names = ["a\\b", "a\\\\b", "c\\", "d\\\\", "\\", 'e\\"f', "g\\'h", 'i"j', "k'l", 'm"\'n',
                 'o"; exit; "p', "q; exit, r", "s  t"]
        quoted = json.loads(subprocess.run(  # noqa: S603 - resolved node, fixed local model script
            [NODE, "-e", """
                const fs = require('fs');
                const vm = require('vm');
                const model = vm.createContext({});
                vm.runInContext(fs.readFileSync(process.argv[1], 'utf8'), model);
                const names = JSON.parse(fs.readFileSync(0, 'utf8'));
                console.log(JSON.stringify(names.map(name => model.quoteName(name))));
            """, str(ROOT / "shell/core/TaskbarModel.js")],
            input=json.dumps(names), text=True, capture_output=True, check=True, timeout=5,
        ).stdout)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "config").write_text("xwayland disable\n", encoding="utf-8")
            sock = str(root / "sway.sock")
            env = {"PATH": os.environ.get("PATH", os.defpath), "HOME": directory, "XDG_RUNTIME_DIR": directory,
                   "XDG_CONFIG_HOME": directory, "SWAYSOCK": sock, "WLR_BACKENDS": "headless",
                   "WLR_LIBINPUT_NO_DEVICES": "1", "WLR_RENDERER": "pixman"}

            def message(*arguments):
                return subprocess.run(  # noqa: S603 - resolved swaymsg, private socket
                    [SWAYMSG, "-s", sock, *arguments], env=env, capture_output=True, text=True, timeout=5,
                    check=False,
                )

            log = root / "sway.log"
            with log.open("wb") as output, popen_in_group(
                [SWAY, "-c", str(root / "config")], env=env, stdout=output, stderr=output,
            ) as sway:
                deadline = time.monotonic() + 10
                while message("-t", "get_version").returncode != 0:
                    self.assertTrue(sway.poll() is None and time.monotonic() < deadline,
                                    log.read_text(errors="replace"))
                    time.sleep(0.05)
                for name, argument in zip(names, quoted, strict=True):
                    with self.subTest(name=name):
                        reply = message("--", "workspace " + argument)
                        self.assertEqual(reply.returncode, 0, reply.stdout + reply.stderr)
                        listed = json.loads(message("-t", "get_workspaces").stdout)
                        self.assertEqual([item["name"] for item in listed if item["focused"]], [name])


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

    def test_moving_a_group_sends_one_command(self):
        source = (ROOT / "shell/core/TaskbarService.qml").read_text(encoding="utf-8")
        handler = re.search(r"function move\([^\n]+\{(.*?)^    \}", source, re.DOTALL | re.MULTILINE)
        self.assertIsNotNone(handler)
        result = subprocess.run(  # noqa: S603 - resolved node, local QML handler in isolated context
            [NODE, "-e", """
                const fs = require('fs');
                const vm = require('vm');
                const handler = JSON.parse(fs.readFileSync(0, 'utf8'));
                const model = vm.createContext({});
                vm.runInContext(fs.readFileSync(process.argv[1], 'utf8'), model);
                const run = ids => {
                    const calls = [];
                    vm.runInNewContext('(function () {' + handler + '})()', {
                        item: {windows: ids.map(id => ({id}))},
                        workspace: 3,
                        workspaces: [{name: 3}],
                        values: [{id: 7}, {id: 8}, {id: 9}],
                        SwayIpc: {dispatch: command => calls.push(command)},
                        Model: model,
                    }, {timeout: 1000});
                    return calls;
                };
                // 5 is no longer in the latest snapshot.
                console.log(JSON.stringify([run([9, 5, 7, 8]), run([5]), run([])]));
            """, str(ROOT / "shell/core/TaskbarModel.js")],
            input=json.dumps(handler.group(1)), text=True, capture_output=True, check=True, timeout=5,
        )
        command = "; ".join(f"[con_id={number}] move container to workspace number 3" for number in (9, 7, 8))
        self.assertEqual(json.loads(result.stdout), [[command], [], []])

    def click(self, screen, existing=False, name="3: web"):
        source = (ROOT / "shell/core/WorkspaceService.qml").read_text(encoding="utf-8")
        handler = re.search(r"function activate\([^\n]+\{(.*?)^    \}", source, re.DOTALL | re.MULTILINE)
        self.assertIsNotNone(handler)
        result = subprocess.run(  # noqa: S603 - resolved node, local QML handler in isolated context
            [NODE, "-e", """
                const fs = require('fs');
                const vm = require('vm');
                const input = JSON.parse(fs.readFileSync(0, 'utf8'));
                const calls = [];
                const model = vm.createContext({});
                vm.runInContext(fs.readFileSync(process.argv[1], 'utf8'), model);
                vm.runInNewContext('(function () {' + input.handler + '})()', {
                    output: input.screen,
                    entry: {number: 3, workspace: input.existing ? {name: input.name} : null},
                    service: {listed: [{name: input.name, output: 'DP-1'}]},
                    SwayIpc: {dispatch: command => calls.push(command)},
                    Model: model,
                }, {timeout: 1000});
                console.log(JSON.stringify(calls));
            """, str(ROOT / "shell/core/TaskbarModel.js")],
            input=json.dumps({"handler": handler.group(1), "screen": screen, "existing": existing, "name": name}),
            text=True, capture_output=True, check=True, timeout=5,
        )
        return json.loads(result.stdout)

    def test_empty_slot_focuses_own_output_before_creating_workspace(self):
        for screen in ["DP-1", "HDMI-A-1", "eDP_1.2"]:
            with self.subTest(screen=screen):
                self.assertEqual(self.click(screen),
                                 ["focus output " + screen + "; workspace number 3"])

    def test_unsafe_output_names_cannot_dispatch_commands(self):
        for screen in ["", "DP-1; exec bad", "DP-1, workspace 9", 'DP-1"', "DP-1\n", None]:
            with self.subTest(screen=screen):
                self.assertEqual(self.click(screen), [])

    def test_existing_workspace_uses_activation(self):
        self.assertEqual(self.click("DP-1", existing=True), ['workspace "3: web"'])
        # Un área que ya no está en esa salida no se activa.
        self.assertEqual(self.click("HDMI-1", existing=True), [])
        # Sway no deshace escapes: la barra invertida va tal cual.
        self.assertEqual(self.click("DP-1", existing=True, name="a\\\\b"), ['workspace "a\\\\b"'])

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
