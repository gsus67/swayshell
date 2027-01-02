"""Módulo display: manifiesto, parsers puros, validación de argumentos y CLI con ejecutor inyectado."""

import fcntl
import itertools
import json
import os
import re
import shutil
import signal
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from functools import partial
from importlib.util import module_from_spec, spec_from_file_location
from io import StringIO
from pathlib import Path
from typing import ClassVar
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[2]
MODULE_DIR = ROOT / "shell/modules/display"
KEYBOARD_DIR = ROOT / "shell/modules/keyboard"
QS = shutil.which("quickshell") or shutil.which("qs")
sys.path.insert(0, str(ROOT / "lib"))
sys.path.insert(0, str(ROOT))
from tests.unit import profile_env  # noqa: F401 - throwaway profile
from tests.unit.probe_process import (
    ending_groups_on_stop,
    lock_within,
    popen_in_group,
    quiet_since_last_mark,
    run_in_group,
)
from tests.unit.qml_source import deferred_handler

from swayshell.manifest import validate_manifest

_SPEC = spec_from_file_location("display_cli", MODULE_DIR / "display_cli.py")
CLI = module_from_spec(_SPEC)
_SPEC.loader.exec_module(CLI)

OUTPUTS = [
    {
        "name": "eDP-1", "make": "BOE", "model": "0x0BCA", "serial": "0x00000000", "active": True, "scale": 1.0,
        "rect": {"x": 0, "y": 0, "width": 1920, "height": 1080}, "transform": "normal",
        "current_mode": {"width": 1920, "height": 1080, "refresh": 60001},
        "modes": [
            {"width": 1920, "height": 1080, "refresh": 60001},
            {"width": 1920, "height": 1080, "refresh": 60001},
            {"width": 1920, "height": 1080, "refresh": 48000},
            {"width": 1280, "height": 720, "refresh": 60000},
            {"width": 12, "height": 720, "refresh": 60000},
        ],
    },
    {"name": "HDMI-A-1", "make": "Dell\u202e\n", "model": "U2720Q", "serial": "AB\n12", "active": True,
     "scale": 1.5, "rect": {"x": -1440, "y": 120, "width": 1440, "height": 2560}, "transform": "90",
     "current_mode": {"width": 3840, "height": 2160, "refresh": 0},
     "modes": [{"width": 3840, "height": 2160, "refresh": 0}]},
    # Salida apagada tal como la describe Sway: sin modo, escala ni giro, y con rect a cero.
    {"name": "DP-9", "make": "X", "model": "Y", "serial": "Z1", "active": False, "non_desktop": False,
     "rect": {"x": 0, "y": 0, "width": 0, "height": 0},
     "modes": [{"width": 1920, "height": 1080, "refresh": 60000}]},
    {"name": "HEADSET-1", "active": False, "non_desktop": True, "modes": []},
    {"name": "bad name;", "active": True, "modes": []},
]
INPUTS = [
    {"identifier": "1:1:pointer", "type": "pointer"},
    {"identifier": "1:1:kbd", "type": "keyboard", "xkb_layout_names": ["Spanish", "English (US)"],
     "xkb_active_layout_name": "Spanish", "xkb_active_layout_index": 0},
    {"identifier": "2:2:kbd", "type": "keyboard", "xkb_layout_names": ["Other"],
     "xkb_active_layout_name": "Other", "xkb_active_layout_index": 0},
]
SUCCESS = json.dumps([{"success": True}])


class FakeSway:
    """Sustituye a swaymsg: registra los argv, aplica los «output» y responde con fixtures.

    `ignore` son palabras con las que Sway responde bien sin aplicar; `fail`, palabras cuyo
    comando rechaza. Con `once`, cada una afecta solo al primer comando que la contiene.
    Como Sway, responde antes de aplicar: el cambio llega tras `delay` esperas del CLI.
    `unlit` son pantallas que al encenderse quedan sin imagen (`power` a false).
    `degrade` es {palabra: pantalla}: al aplicar un comando con esa palabra, Sway no
    admite la configuración y deja esa pantalla sin imagen hasta el cambio siguiente.
    `drift` es {palabra: (pantalla, campos)}: igual, pero Sway le cambia esos campos (otro
    modo u otra posición) por su cuenta hasta el cambio siguiente.
    `went_dark` indica si en algún momento no quedó ninguna con imagen.
    """

    def __init__(self, command_reply=SUCCESS, outputs=OUTPUTS, inputs=INPUTS, ignore=(), fail=(), once=True,
                 delay=1, unlit=(), degrade=None, drift=None):
        self.calls = []
        self.command_reply = command_reply
        self.replies = {"get_outputs": json.dumps(outputs), "get_inputs": json.dumps(inputs)}
        self.ignore, self.fail, self.once = set(ignore), set(fail), once
        self.delay, self.unlit = delay, set(unlit)
        self.degrade, self.degraded = dict(degrade or {}), None
        self.drift, self.drifted = dict(drift or {}), None
        self.pending, self.waited, self.went_dark = [], 0, False

    def __call__(self, argv):
        self.calls.append(list(argv))
        if argv[:3] == [CLI.SWAYMSG, "-r", "-t"]:
            return self.replies[argv[3]]
        if argv[3] == "output" and self.command_reply == SUCCESS:
            words = argv[5:]
            for triggers, reply in ((self.fail, json.dumps([{"success": False}])), (self.ignore, SUCCESS)):
                hit = triggers.intersection(words)
                if hit:
                    if self.once:
                        triggers.difference_update(hit)
                    return reply
            victim, change = None, None
            for word in [word for word in self.degrade if word in words]:
                victim = self.degrade.pop(word) if self.once else self.degrade[word]
            for word in [word for word in self.drift if word in words]:
                change = self.drift.pop(word) if self.once else self.drift[word]
            self.pending.append((argv[4], list(words), victim, change))
        return self.command_reply

    def sleep(self, seconds):
        """El temporizador de Sway (10 ms) solo vence si el CLI espera."""
        if seconds >= 0.01 and self.pending:
            self.waited += 1
            if self.waited >= self.delay:
                self.settle()

    def settle(self):
        """Aplica a la vez todos los cambios pendientes."""
        if not self.pending:
            return
        for name, words, victim, change in self.pending:
            if self.drifted:
                self.update(*self.drifted)
                self.drifted = None
            self.apply(name, list(words))
            # Cada cambio vuelve a buscar una configuración válida para todas.
            if self.degraded:
                self.set_power(self.degraded, True)
            if victim:
                self.set_power(victim, False)
            self.degraded = victim
            if change:
                self.drifted = (change[0], self.update(*change))
        self.pending, self.waited = [], 0
        if not any(item["active"] and item["power"] for item in self.state().values()):
            self.went_dark = True

    def apply(self, name, words):
        outputs = json.loads(self.replies["get_outputs"])
        output = next(item for item in outputs if item.get("name") == name)
        resized = not {"enable", "mode", "scale", "transform"}.isdisjoint(words)
        while words:
            word = words.pop(0)
            if word == "disable":
                output.update(active=False, power=False, rect={"x": 0, "y": 0, "width": 0, "height": 0})
                for key in ("scale", "transform", "current_mode"):
                    output.pop(key, None)
            elif word == "enable":
                output.update(active=True, power=name not in self.unlit)
                output.setdefault("scale", 1.0)
                output.setdefault("transform", "normal")
                output.setdefault("current_mode", output["modes"][0])
            elif word == "mode":
                text = words.pop(0)
                if text == "--custom":
                    size, _, hertz = words.pop(0).removesuffix("Hz").partition("@")
                    width, height = map(int, size.split("x"))
                    output["current_mode"] = {"width": width, "height": height,
                                              "refresh": round(float(hertz or 0) * 1000)}
                    continue
                # Sin --custom, Sway elige el anunciado más parecido o el preferido.
                size = text.partition("@")[0]
                similar = [m for m in output["modes"] if f"{m['width']}x{m['height']}" == size]
                exact = [m for m in similar if CLI.format_mode(m) == text]
                output["current_mode"] = (exact + similar + output["modes"])[0]
            elif word == "scale":
                output["scale"] = round(float(words.pop(0)) * 120) / 120
            elif word == "transform":
                output["transform"] = words.pop(0)
            elif word == "position":
                output["rect"] = {**output["rect"], "x": int(words.pop(0)), "y": int(words.pop(0))}
            elif word == "adaptive_sync":
                # Una salida sin VRR (`no_vrr`) acepta la orden y sigue desactivada, como Sway.
                on = words.pop(0) == "on" and not output.get("no_vrr")
                output["adaptive_sync_status"] = "enabled" if on else "disabled"
            else:
                raise AssertionError(word)
        # Como Sway: el `rect` mide el modo girado y dividido por la escala.
        if resized and output["active"]:
            mode = output["current_mode"]
            size = [mode["width"], mode["height"]]
            if output.get("transform") in CLI.SIDEWAYS:
                size.reverse()
            width, height = (int(pixels / output["scale"] + 1e-6) for pixels in size)
            output["rect"] = {**output["rect"], "width": width, "height": height}
        self.replies["get_outputs"] = json.dumps(outputs)

    def update(self, name, fields):
        """Cambia campos de una pantalla y devuelve los valores que tenían."""
        outputs = json.loads(self.replies["get_outputs"])
        output = next(item for item in outputs if item.get("name") == name)
        previous = {key: output[key] for key in fields}
        output.update(fields)
        self.replies["get_outputs"] = json.dumps(outputs)
        return previous

    def set_power(self, name, power):
        outputs = json.loads(self.replies["get_outputs"])
        for output in outputs:
            if output.get("name") == name and output["active"]:
                output["power"] = power
        self.replies["get_outputs"] = json.dumps(outputs)

    def state(self):
        return {item["name"]: item for item in CLI.parse_outputs(json.loads(self.replies["get_outputs"]))}

    @property
    def commands(self):
        return [call for call in self.calls if "-t" not in call]


def run_main(argv, executor):
    out = StringIO()
    sleep = getattr(executor, "sleep", None)
    with patch.object(CLI.os, "geteuid", return_value=1000), \
            patch.object(CLI.time, "sleep", side_effect=sleep):
        code = CLI.main(argv, executor=executor, stdout=out)
    if sleep:
        # Lo que el CLI no haya esperado, Sway lo aplica igualmente después.
        executor.settle()
    return code, json.loads(out.getvalue())


class ManifestTests(unittest.TestCase):
    def test_keyboard_is_its_own_module_off_by_default(self):
        data = json.loads((KEYBOARD_DIR / "module.json").read_text(encoding="utf-8"))
        validate_manifest(data, KEYBOARD_DIR)
        self.assertEqual((data["id"], data["widget"], data["panel"]), ("keyboard", "Widget.qml", "Panel.qml"))
        self.assertIs(data["defaultEnabled"], False)
        self.assertIs(data["network"], False)
        defaults = json.loads((ROOT / "config/config.default.json").read_text(encoding="utf-8"))
        self.assertNotIn("keyboard", defaults["modules"])
        # Pantallas ya no enseña ni cambia la distribución.
        self.assertNotIn("DisplayEvents", (MODULE_DIR / "Widget.qml").read_text(encoding="utf-8"))
        for word in ("layout-next", "panel.keyboard", "display.keyboard"):
            self.assertNotIn(word, (MODULE_DIR / "Panel.qml").read_text(encoding="utf-8"))
        used = set()
        for name in ("Widget.qml", "Panel.qml"):
            used.update(re.findall(r'I18n\.t\("([^"]+)"', (KEYBOARD_DIR / name).read_text(encoding="utf-8")))
        for lang in ("es", "en"):
            catalog = json.loads((ROOT / f"i18n/{lang}.json").read_text(encoding="utf-8"))
            self.assertFalse(used - catalog.keys(), (lang, sorted(used - catalog.keys())))

    def test_manifest_is_valid_optional_and_offline(self):
        data = json.loads((MODULE_DIR / "module.json").read_text())
        manifest = validate_manifest(data, MODULE_DIR)
        self.assertEqual(data["id"], "display")
        self.assertEqual(data["nameKey"], "module.display.name")
        self.assertIs(data["defaultEnabled"], False)
        self.assertEqual(data["defaultSection"], "right")
        self.assertIs(data["network"], False)
        self.assertEqual(manifest["id"], "display")
        # El módulo declara los programas del brillo (regla 2: la configuración declara lo que hay).
        self.assertEqual(manifest["packages"], {"optional": ["brightnessctl", "ddcutil"]})

    def test_restart_after_installing_ddcutil_is_said_in_both_languages_and_in_the_docs(self):
        for lang, word in (("es", "reinicia"), ("en", "restart")):
            catalog = json.loads((ROOT / f"i18n/{lang}.json").read_text(encoding="utf-8"))
            for key in ("display.brightness_denied", "display.brightness_no_bus"):
                with self.subTest(lang=lang, key=key):
                    self.assertIn(word, catalog[key])
        for name in ("docs/MODULOS.md", "docs/INSTALACION.md"):
            with self.subTest(name=name):
                self.assertIn("reinicia", (ROOT / name).read_text(encoding="utf-8").lower())

    def test_new_catalog_keys_cover_cli_errors_and_qml(self):
        catalogs = {lang: json.loads((ROOT / f"i18n/{lang}.json").read_text()) for lang in ("es", "en")}
        self.assertEqual(catalogs["es"]["module.display.name"], "Pantallas")
        self.assertEqual(catalogs["en"]["module.display.name"], "Displays")
        used = set(re.findall(r'"(display\.error_\w+)"', (MODULE_DIR / "display_cli.py").read_text()))
        for name in ("Widget.qml", "Panel.qml"):
            used.update(re.findall(r'I18n\.t\("([^"]+)"', (MODULE_DIR / name).read_text()))
        self.assertGreaterEqual(len(used), 10)
        for lang, catalog in catalogs.items():
            self.assertFalse(used - catalog.keys(), (lang, sorted(used - catalog.keys())))
        display_keys = {lang: sorted(k for k in catalog if k.startswith("display."))
                        for lang, catalog in catalogs.items()}
        self.assertEqual(display_keys["es"], display_keys["en"])
        self.assertEqual(display_keys["en"], [k for k in catalogs["en"] if k.startswith("display.")])

    def test_qml_follows_module_rules(self):
        panel = (MODULE_DIR / "Panel.qml").read_text()
        self.assertNotRegex(panel, r"\b(?:ListView|ScrollView)\b|\{\s*\.\.\.")
        self.assertIn("ScriptProcess", panel)
        for text in re.findall(r"^\s*Text\s*\{(.*?)^\s*\}\s*$", panel, re.MULTILINE | re.DOTALL):
            self.assertIn("textFormat: Text.PlainText", text)
        self.assertIn('"display"', (ROOT / "shell/core/PanelHost.qml").read_text())

    def test_the_canvas_places_by_drag_and_arrows_and_identify_numbers_the_screens(self):
        panel = (MODULE_DIR / "Panel.qml").read_text()
        identify = (ROOT / "shell/core/IdentifyWindows.qml").read_text()
        self.assertIn('import "Geometry.js" as Geometry', panel)
        self.assertIn('objectName: "displayCanvas"', panel)
        self.assertIn("activeFocusOnTab: true", panel)
        self.assertIn("Geometry.target(panel.placed", panel)
        self.assertIn("Geometry.step(placed, chosen, direction)", panel)
        self.assertIn("Keys.onPressed", panel)
        # El rectángulo enseña solo el número (el de Identificar), ajustado al tamaño; el nombre va a Accessible.
        tile = panel[panel.index("id: tile"):panel.index("// Dónde quedaría el monitor")]
        self.assertIn("text: String(tile.modelData.number)", tile)
        self.assertIn("fontSizeMode: Text.Fit", tile)
        self.assertNotIn("elide:", tile)
        self.assertRegex(tile, r'Accessible\.name: I18n\.t\("display\.monitor_label", \{number: tile\.modelData\.number, name: tile\.modelData\.name\}\)')
        self.assertIn('apply(["move", output.name, String(x), String(y), shown(output)]);', panel)
        # Un monitor que se va, o que cambia por otro, a mitad del arrastre suelta lo agarrado.
        self.assertIn("function grabbed()", panel)
        self.assertIn("function onPlacedChanged()", panel)
        # Sin lecturas ni procesos propios: los números salen de lo ya leído y se apagan solos.
        self.assertIn('objectName: "displayIdentify"', panel)
        self.assertIn("function onFinished() { panel.identifying = false; }", panel)
        # La ventana se carga solo mientras se identifica: PanelWindow no existe sin Wayland.
        self.assertIn("active: panel.identifying", panel)
        self.assertIn('source: Qt.resolvedUrl("../../core/IdentifyWindows.qml")', panel)
        self.assertFalse((MODULE_DIR / "Identify.qml").exists())
        self.assertIn("IdentifyWindows 1.0 IdentifyWindows.qml", (ROOT / "shell/core/qmldir").read_text())
        self.assertNotRegex(panel, r"(?m)^\s*Identify\s*\{")
        self.assertIn("interval: 3000", identify)
        self.assertNotIn("Process", identify)
        self.assertIn("WlrKeyboardFocus.None", identify)
        self.assertIn("textFormat: Text.PlainText", identify)
        for lang in ("es", "en"):
            catalog = json.loads((ROOT / f"i18n/{lang}.json").read_text())
            for key in re.findall(r'I18n\.t\("([^"]+)"', identify):
                self.assertIn(key, catalog)
            for key in ("display.canvas_hint", "display.canvas_name", "display.choose_monitor",
                        "display.identify", "display.identify_description", "display.monitor_label"):
                self.assertIn(key, catalog)

    @unittest.skipUnless(shutil.which("node"), "node requerido")
    def test_canvas_geometry_snaps_aligns_and_keeps_the_layout_joined(self):
        subprocess.run(  # noqa: S603 - local Node and fixed test file
            [shutil.which("node"), str(ROOT / "tests/unit/display_geometry.test.js")], check=True, timeout=10,
        )

    @unittest.skipUnless(shutil.which("node"), "node requerido")
    def test_brightness_queue_keeps_the_last_asked_value_until_a_slow_writer_applies_it(self):
        subprocess.run(  # noqa: S603 - local Node and fixed test file
            [shutil.which("node"), str(ROOT / "tests/unit/display_brightness.test.js")], check=True, timeout=10,
        )

    def test_power_button_uses_an_action_icon_and_vrr_notice_names_the_state_it_returns_to(self):
        panel = (MODULE_DIR / "Panel.qml").read_text()
        block = panel[panel.index('objectName: "displayPower"'):]
        block = block[:block.index("onClicked: panel.switchOutput")]
        # Una casilla marcada junto a una acción («Apagar esta pantalla») se lee al revés.
        self.assertIn('icon: Icons.glyph("power")', block)
        self.assertNotIn("checkbox", block)
        icons = (ROOT / "shell/core/Icons.qml").read_text()
        self.assertEqual(icons.count('"power":'), 2)  # Unicode y Nerd: ya existe, no se duplica
        for lang in ("es", "en"):
            catalog = json.loads((ROOT / f"i18n/{lang}.json").read_text())
            for key in ("display.vrr_keep", "display.vrr_keep_unsaved"):
                self.assertIn("{previous}", catalog[key], (lang, key))
        self.assertIn('args.previous = I18n.t(pending.previous === true ? "display.state_on" : "display.state_off");',
                      panel)

    def test_refused_adaptive_sync_is_forgotten_when_the_monitor_is_unplugged(self):
        panel = (MODULE_DIR / "Panel.qml").read_text()
        self.assertIn("function forgetRefused(): void {", panel)
        self.assertIn("vrrRefused.filter(item => outputs.some(output => sameMonitor(output, item)))", panel)
        # Se olvida en la misma lectura que cambia la lista de pantallas.
        self.assertRegex(panel, r"panel\.outputs = result\.outputs;\s*//[^\n]*\n\s*panel\.forgetRefused\(\);")

    def test_mode_change_reverts_unless_confirmed(self):
        panel = (MODULE_DIR / "Panel.qml").read_text()
        self.assertIn("readonly property int revertSeconds: 15", panel)
        self.assertIn("onClicked: panel.setMode(entry.modelData, modelData, objectName)", panel)
        self.assertIn("onClicked: panel.setSize(entry.modelData, modelData)", panel)
        self.assertIn("onClicked: panel.setScale(entry.modelData, modelData)", panel)
        self.assertIn("onClicked: panel.setVrr(entry.modelData, entry.modelData.vrr !== true)", panel)
        self.assertIn("onClicked: panel.switchOutput(entry.modelData)", panel)
        self.assertNotIn('panel.apply(["mode", entry.modelData.name', panel)
        self.assertIn('change(output, "mode", mode, ["mode", output.name, mode], control);', panel)
        self.assertIn('change(output, "scale", value, ["scale", output.name, String(value)], "displayScale" + value);',
                      panel)
        self.assertIn('change(output, "vrr", on, ["vrr", output.name, on ? "on" : "off"], "displayVrr");', panel)
        self.assertNotIn('panel.apply(["scale"', panel)
        self.assertNotIn('panel.apply(["vrr"', panel)
        # Encender o apagar también espera confirmación, y se repone al deshacer.
        self.assertIn('apply([lighting ? "enable" : "disable", output.name, shown(output)]);', panel)
        self.assertNotIn("changeMode", panel)
        self.assertNotIn("changeScale", panel)
        self.assertIn("onCanceled: panel.revert()", panel)
        self.assertIn("onConfirmed: panel.keep()", panel)
        self.assertRegex(panel, r"panel\.revertLeft <= 0\)\s*panel\.revert\(\)")
        # Cerrar el panel durante la cuenta atrás también restaura el modo anterior.
        self.assertIn("startDetached", (ROOT / "shell/core/ScriptProcess.qml").read_text())
        self.assertIn("pending !== null", re.search(r"property bool busy:.*", panel).group(0))
        # El CLI solo acepta modos anunciados: desde uno personalizado no se podría volver.
        self.assertIn("return (output.modes ?? []).includes(spot(output)?.mode ?? output.mode);", panel)
        self.assertIn('if (busy || !output.active || mode === "" || output.mode === "" || mode === output.mode',
                      panel)
        self.assertIn("|| !(output.modes ?? []).includes(mode) || !revertible(output))", panel)
        self.assertIn("&& panel.revertible(entry.modelData)", panel)

    def test_reads_on_open_and_on_sway_events_without_polling(self):
        panel = (MODULE_DIR / "Panel.qml").read_text()
        widget = (MODULE_DIR / "Widget.qml").read_text()
        events = (ROOT / "shell/core/DisplayEvents.qml").read_text()
        self.assertIn("readonly property string error: writeError || readError", panel)
        self.assertRegex(panel, r'panel\.checkAsked\(\);\s*panel\.outputsRead = true;\s*'
                                r'panel\.readError = "";')
        self.assertIn("Component.onCompleted: refresh()", panel)
        self.assertRegex(panel, r"DisplayEvents \{\s*onChanged: panel\.refresh\(\)")
        # El único temporizador que espera es la cuenta atrás de la reversión; los demás son disparos
        # sin demora que mueren con el panel (#267), en vez de Qt.callLater.
        self.assertEqual(re.findall(r"Timer \{\s*id: (\w+)", panel),
                         ["revertCountdown", "recheckLater", "revealFocusLater", "revealConfirmationLater",
                          "applyLater"])
        self.assertEqual(panel.count("Timer {"), 5)
        self.assertNotIn("callLater", panel)
        self.assertEqual(deferred_handler(panel, "recheckLater"), "panel.refresh()")
        self.assertEqual(deferred_handler(panel, "revealFocusLater"), "panel.revealFocus()")
        self.assertEqual(deferred_handler(panel, "revealConfirmationLater"), "panel.revealConfirmation()")
        self.assertRegex(panel, r"id: applyLater\s+interval: 0\s+property var args: \[\]\s+"
                                r"onTriggered: panel\.apply\(applyLater\.args\)\s+\}")
        for forbidden in ("Timer", "ScriptProcess"):
            self.assertNotIn(forbidden, widget)
        self.assertNotIn("Timer", events)
        self.assertIn('subscriptions: ["output", "input"]', events)
        self.assertIn("DisplayEvents 1.0 DisplayEvents.qml",
                      (ROOT / "shell/core/qmldir").read_text().splitlines())

    def test_disabled_outputs_are_listed_without_mode_or_scale_controls(self):
        panel = (MODULE_DIR / "Panel.qml").read_text()
        self.assertIn('I18n.t("display.output_off")', panel)
        # Los ajustes de un monitor encendido (`entry.settings`) no salen en uno apagado, que solo
        # ofrece encenderlo; el aviso de apagado y el botón de encender sí.
        self.assertIn("readonly property bool settings: modelData.active", panel)
        self.assertGreaterEqual(panel.count("visible: entry.settings"), 8)
        self.assertNotIn("visible: entry.modelData.active\n", panel)
        self.assertIn("visible: !entry.modelData.active\n", panel)
        # Solo se muestran los ajustes del monitor elegido, y la posición ya no son cuatro botones.
        self.assertNotIn("entry.modelData.active && panel.arrangeable", panel)
        self.assertIn("model: panel.outputs.filter(output => output.name === panel.chosen)", panel)
        for gone in ("displaySide", "display.place_", "panel.arrange("):
            self.assertNotIn(gone, panel)


# Titular del cerrojo del brillo con una herramienta viva. Argumentos: el CLI, dónde anotar el PID de la
# herramienta y «1» para que esta sobreviva al titular (sin `die_with_parent`).
LOCK_HOLDER = '''
import subprocess, sys
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
cli_path, pidfile, survives = sys.argv[1:]
spec = spec_from_file_location("display_cli", cli_path)
cli = module_from_spec(spec)
spec.loader.exec_module(cli)
if survives == "1":
    cli.die_with_parent = lambda: None
original = subprocess.Popen._execute_child


def execute_child(process, *args, **kwargs):
    original(process, *args, **kwargs)
    Path(pidfile).write_text(str(process.pid))


subprocess.Popen._execute_child = execute_child
with cli.brightness_lock():
    cli.default_tool(["/usr/bin/sleep", "60"], 60)
'''


def started_tool(pidfile):
    """PID de la herramienta del titular, cuando ya está en marcha."""
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        try:
            return int(pidfile.read_text())
        except (OSError, ValueError):
            time.sleep(0.01)
    raise TimeoutError("La herramienta del titular no arrancó")


def running(pid):
    """Si el proceso sigue vivo: ni desaparecido ni a la espera de que lo recojan."""
    try:
        state = Path(f"/proc/{pid}/stat").read_text().rpartition(") ")[2]
    except (FileNotFoundError, ProcessLookupError):
        return False
    return not state.startswith(("Z", "X"))


# Sustituye a display_cli.py: registra las escrituras y sigue el guion de cada caso.
FAKE_CLI = '''
import fcntl, json, os, signal, sys, time
from pathlib import Path
fixture = Path(os.environ["DISPLAY_FIXTURE"])
args = sys.argv[1:]
behaviour = "ok"
gated = False


def store(state):
    # Atómica: el panel mata al CLI con SIGTERM al cerrarse, y un `write_text` interrumpido tras
    # truncar dejaba `state.json` vacío; la siguiente orden (la que el panel relanza al cerrar)
    # moría al leerlo y no anotaba su escritura (#368).
    temporary = fixture / f"state.json.{os.getpid()}"
    temporary.write_text(json.dumps(state))
    os.replace(temporary, fixture / "state.json")


def brightness_state():
    """El brillo del caso: lo escrito por el propio CLI falso o, la primera vez, lo del caso."""
    for path in (fixture / "brightness.json", fixture / "state.json"):
        for _ in range(100):
            try:
                return json.loads(path.read_text())
            except FileNotFoundError:
                break
            except ValueError:
                time.sleep(0.02)
    return {}


def brightness_log(line):
    with (fixture / "brightness-io.log").open("a") as log:
        log.write(line + "\\n")


# Cada orden anota que ha arrancado: la prueba mide así si el caso avanza (display_progress), y una
# máquina cargada que tarda en lanzar el intérprete no se confunde con un caso parado.
with (fixture / "activity.log").open("a") as log:
    log.write("start\\n")


# El brillo no es de la disposición: ni consume el guion ni consta como escritura de la disposición.
# Fuera del cerrojo, para que una lectura y una escritura puedan solaparse si el panel las lanza a la vez;
# «brightness_delay» las alarga y «brightness-io.log» anota cuándo empieza y acaba cada una.
if args == ["brightness"]:
    snapshot = brightness_state()
    with (fixture / "brightness.log").open("a") as log:
        log.write("read\\n")
    brightness_log("read-start")
    time.sleep(snapshot.get("brightness_delay", 0))
    brightness_log("read-end")
    # «brightness_read_error»: la lectura falla (no es que los monitores no tengan control).
    if snapshot.get("brightness_read_error"):
        print("no es JSON")
        sys.exit(1)
    print(json.dumps({"ok": True, "brightness": snapshot.get("brightness", [])}))
    sys.exit(0)
if args[:1] == ["brightness-set"]:
    snapshot = brightness_state()
    failure = snapshot.get("brightness_error")
    # «brightness_error_ref»: solo falla la escritura de ese dispositivo o bus.
    if snapshot.get("brightness_error_ref", args[2]) != args[2]:
        failure = None
    with (fixture / "writes.log").open("a") as log:
        log.write(json.dumps(args) + "\\n")
    brightness_log("write-start")
    time.sleep(snapshot.get("brightness_delay", 0))
    if not failure:
        for item in snapshot.get("brightness", []):
            if item["ref"] == args[2]:
                item["percent"] = int(args[3])
        temporary = fixture / f"brightness.json.{os.getpid()}"
        temporary.write_text(json.dumps(snapshot))
        os.replace(temporary, fixture / "brightness.json")
    brightness_log("write-end")
    print(json.dumps({"ok": False, "error": failure} if failure else {"ok": True, "percent": int(args[3])}))
    sys.exit(1 if failure else 0)

# Las escenas guardadas del caso («scenes»): leerlas no consume el guion ni consta como escritura.
if args == ["scenes"]:
    # Como el CLI real, lee las pantallas (y con ellas calcula la lista) al empezar: una lectura retenida
    # devuelve lo que había cuando se lanzó, aunque las pantallas cambien mientras espera. El caso reescribe
    # «state.json» a la vez: si se lee a medias se reintenta.
    snapshot = None
    for _ in range(100):
        try:
            snapshot = json.loads((fixture / "state.json").read_text())
            break
        except ValueError:
            time.sleep(0.02)
    if snapshot is None:
        print(json.dumps({"ok": False, "error": "state.json no se pudo interpretar en 100 intentos"}))
        sys.exit(1)
    # Una lectura ya empezada (con sus pantallas leídas) consta en el registro: el guion espera a ella.
    with (fixture / "scene-reads.log").open("a") as log:
        log.write("scenes\\n")
    # «hold-scenes»: cada lectura espera a que exista «release-scenes» (la prueba decide cuándo termina; solo
    # hay un tope de unos 10 s para que una prueba que falla no deje la lectura colgada). Cada lectura soltada
    # consume «release-scenes»: la siguiente vuelve a quedar retenida.
    for _ in range(500):
        if not (fixture / "hold-scenes").exists():
            break
        if (fixture / "release-scenes").exists():
            (fixture / "release-scenes").unlink(missing_ok=True)
            break
        time.sleep(0.02)
    # También devuelve las identidades de los monitores con las que calculó la lista, las mismas que da
    # «status»; «scenes_monitors» en el estado las sustituye (null: el CLI no pudo leer las pantallas).
    monitors = [{key: output.get(key) for key in ("name", "make", "model", "serial")} for output in snapshot["outputs"]]
    print(json.dumps({"ok": True, "scenes": snapshot.get("scenes", []),
                      "monitors": snapshot["scenes_monitors"] if "scenes_monitors" in snapshot else monitors}))
    sys.exit(0)

# «hold_status» (en el estado del caso) o el archivo «hold-status»: la lectura de las pantallas espera a que
# exista «release-status» (que no se consume: las siguientes ya no esperan), con el mismo tope de unos 10 s.
def status_held():
    if (fixture / "hold-status").exists():
        return True
    try:
        return bool(json.loads((fixture / "state.json").read_text()).get("hold_status"))
    except ValueError:  # el caso lo reescribe a la vez
        return False

if args == ["status"]:
    # Las lecturas de las pantallas que han empezado, retenidas o no.
    with (fixture / "status-asks.log").open("a") as log:
        log.write("status\\n")

if args == ["status"] and status_held():
    for _ in range(500):
        if (fixture / "release-status").exists():
            break
        time.sleep(0.02)

with (fixture / "lock").open("w") as lock:
    fcntl.flock(lock, fcntl.LOCK_EX)
    state = json.loads((fixture / "state.json").read_text())
    if args == ["status"]:
        with (fixture / "reads.log").open("a") as log:
            log.write("status\\n")
    if args != ["status"]:
        if state["plan"]:
            behaviour = state["plan"].pop(0)
        # «gate:X»: la orden sigue en marcha hasta que exista «go» y entonces acaba como X.
        gated = behaviour.startswith("gate:")
        behaviour = behaviour.removeprefix("gate:")
        # «X:blind»: acaba como X y falla la lectura siguiente.
        state["blind"] = behaviour.endswith(":blind")
        behaviour = behaviour.removesuffix(":blind")
        entries = []
        if args[0] == "mode":
            entries = [{"name": args[1], "mode": args[2]}]
        elif args[0] == "scale":
            entries = [{"name": args[1], "scale": float(args[2]), "exact_scale": float(args[2])}]
        elif args[0] == "rotate":
            entries = [{"name": args[1], "transform": args[2]}]
        elif args[0] == "vrr":
            entries = [{"name": args[1], "vrr": args[2] == "on"}]
        elif args[0] in ("enable", "disable"):
            entries = [{"name": args[1], "active": args[0] == "enable"}]
        elif args[0] == "position":
            entries = [{"name": args[1], "x": int(args[2]), "y": int(args[3])}]
        elif args[0] == "move":
            # Como el CLI real: la pantalla va a su sitio y la disposición entera queda desde 0 0
            # sin cambiar cómo se relacionan (la movida va primera: lleva la marca del monitor).
            active = [dict(output) for output in state["outputs"] if output.get("active", True)]
            for output in active:
                if output["name"] == args[1]:
                    output.update(x=int(args[2]), y=int(args[3]))
            left = min([output["x"] for output in active], default=0)
            top = min([output["y"] for output in active], default=0)
            entries = [{"name": output["name"], "x": output["x"] - left, "y": output["y"] - top}
                       for output in sorted(active, key=lambda output: output["name"] != args[1])]
        elif args[0] in ("apply", "restore", "apply-save"):
            entries = [dict(entry, exact_scale=entry["scale"]) if "scale" in entry else entry
                       for entry in json.loads(args[1])]
        # Como el CLI real, guardar añade la escena (con los monitores encendidos) y borrar la quita.
        if args[0] == "scene-save" and behaviour in ("ok", "warn", "slow"):
            kept = [scene for scene in state.get("scenes", []) if scene["name"] != args[1]]
            kept.append({"name": args[1], "missing": False, "lit": [
                {key: output.get(key, "") for key in ("name", "make", "model", "serial")}
                for output in state["outputs"] if output.get("active", True)]})
            state["scenes"] = kept
        elif args[0] == "scene-delete" and behaviour in ("ok", "warn", "slow"):
            state["scenes"] = [scene for scene in state.get("scenes", []) if scene["name"] != args[1]]
        # Las órdenes de una pantalla llevan al final qué monitor se mostraba.
        if args[0] in ("mode", "scale", "rotate", "position", "move", "vrr", "enable", "disable"):
            entries[0].update(json.loads(args[-1]))
        # «unrestored»: queda aplicado y el CLI no puede reponerlo.
        if behaviour in ("ok", "warn", "unrestored", "slow"):
            for output in state["outputs"]:
                for entry in entries:
                    if output["name"] == entry["name"] and all(
                            entry.get(key, output[key]) == output[key] for key in ("make", "model", "serial")):
                        output.update(entry)
        store(state)
        # La escritura se anota al final: quien la ve en el registro (el guion del panel espera a
        # ella y cierra el panel, que mata al CLI) ya encuentra el estado guardado.
        with (fixture / "writes.log").open("a") as log:
            log.write(json.dumps(args) + "\\n")
    elif state.pop("blind", False):
        behaviour = "blind"
        store(state)
    elif state.get("status_error"):
        # «status_error» (en el estado del caso): la lectura de las pantallas falla siempre.
        behaviour = "blind"
deadline = time.monotonic() + 10
while gated and not (fixture / "go").exists() and time.monotonic() < deadline:
    time.sleep(0.02)
if behaviour == "blind":
    print(json.dumps({"ok": False, "error": "display.error_swaymsg"}))
    sys.exit(1)
elif args == ["status"]:
    print(json.dumps({"ok": True, "keyboard": state.get("keyboard"), "outputs": state["outputs"]}))
elif behaviour == "hang":
    # Sigue en marcha hasta que el panel o la prueba la matan, o desaparece el caso: un plazo fijo
    # permitía que, con la máquina cargada, acabase antes de cerrar el panel y dejase de deber el
    # guardado que la prueba espera ver relanzado.
    while fixture.exists():
        time.sleep(0.05)
elif behaviour == "kill":
    os.kill(os.getpid(), signal.SIGKILL)
elif behaviour == "fail":
    print(json.dumps({"ok": False, "error": "display.error_timeout"}))
    sys.exit(1)
elif behaviour == "unrestored":
    print(json.dumps({"ok": False, "error": "display.error_restore"}))
    sys.exit(1)
elif behaviour == "slow":
    time.sleep(1)
    print(json.dumps({"ok": True}))
elif behaviour == "same":
    print(json.dumps({"ok": True, "unchanged": True}))
elif behaviour == "unsupported":
    # La pantalla no admite lo pedido: no se aplica nada y el CLI lo dice sin dar error.
    print(json.dumps({"ok": True, "unsupported": True}))
elif behaviour == "warn":
    print(json.dumps({"ok": True, "warnings": ["display.warn_user_outputs", "other"]}))
else:
    print(json.dumps({"ok": True}))
'''

# Ejecuta los pasos del caso sobre el panel real y lo destruye con «close».
DRIVER = '''
import QtQuick
import Quickshell
import "modules/display" as Display

ShellRoot {
    id: driver
    property var steps: JSON.parse(Quickshell.env("DISPLAY_STEPS"))
    property int waited: 0
    // Veces que se ha reasignado `outputs` desde el paso «ready».
    property int changes: 0
    property var seen: []

    Connections {
        target: loader.item
        function onOutputsChanged() { driver.changes += 1; }
    }

    // El primer elemento visible con ese nombre.
    function find(item: var, name: string): var {
        if (item.objectName === name && item.visible)
            return item;
        for (const child of item.children) {
            const found = find(child, name);
            if (found)
                return found;
        }
        return null;
    }

    // Con «*» al final, todos los que empiezan por ese nombre.
    function findAll(item: var, name: string): var {
        const same = name.endsWith("*") ? item.objectName.startsWith(name.slice(0, -1)) : item.objectName === name;
        let found = same && item.visible ? [item] : [];
        for (const child of item.children)
            found = found.concat(findAll(child, name));
        return found;
    }

    // «pantalla control dentro-del-panel» de lo que tiene el teclado.
    function focus(panel: var): string {
        const active = panel.Window.activeFocusItem;
        const cancel = find(panel, "displayConfirm")?.children[0];
        let output = "-";
        let inside = false;
        for (let item = active; item; item = item.parent) {
            if (item.modelData?.name !== undefined)
                output = item.modelData.name;
            inside = inside || item === panel;
        }
        const control = !active ? "none" : active === cancel ? "cancel" : active.objectName || active.label;
        return output + " " + control + " " + inside;
    }

    // El punto del lienzo, en píxeles, que corresponde a un punto lógico.
    function pixels(canvas: var, x: real, y: real): var {
        return {x: (x - canvas.view.left) * canvas.view.scale, y: (y - canvas.view.top) * canvas.view.scale};
    }

    function writes(): int {
        const request = new XMLHttpRequest();
        request.open("GET", "file://" + Quickshell.env("DISPLAY_FIXTURE") + "/writes.log", false);
        request.send();
        return request.responseText.split("\\n").length - 1;
    }

    // Las líneas de un registro del caso (las lecturas que ha empezado el CLI de pruebas).
    function lines(name: string): int {
        const request = new XMLHttpRequest();
        request.open("GET", "file://" + Quickshell.env("DISPLAY_FIXTURE") + "/" + name, false);
        request.send();
        return request.responseText.split("\\n").length - 1;
    }

    // Antes del «Loader» y no después: window_driver envuelve en una ventana lo que hay entre el «Loader» y
    // el «Timer», y `mark` y el arranque tienen que seguir siendo del «ShellRoot» (el «Timer» llama a driver.mark).
    // Marca en el directorio del caso cada paso que se da (empieza con el arranque): la prueba mide así
    // si el caso avanza (display_progress) y no le pone un plazo fijo a un paso, que con la máquina
    // cargada tarda más sin estar parado.
    function mark(name: string): void {
        Quickshell.execDetached(["/usr/bin/touch", Quickshell.env("DISPLAY_FIXTURE") + "/step-" + name]);
    }

    Component.onCompleted: mark("begin")

    Loader {
        id: loader
        sourceComponent: Component {
            Display.Panel {
                settings: ({})
                services: ({})
                screen: null
                width: 400
                height: 600
            }
        }
    }

    Timer {
        interval: 40
        repeat: true
        running: true
        property int grace: 0
        // Desde cuándo espera el paso en curso (ms); solo sirve para dejar dicho, una vez, cuál espera. Es tiempo
        // y no vueltas del «Timer»: con la máquina cargada las vueltas se alargan y el aviso llegaría tarde.
        property double since: Date.now()
        property bool told: false

        // Toda espera de un paso que aún no se cumple pasa por aquí: el aviso sale una vez, pasados 5 s, y dice cuál.
        function waiting(): void {
            if (!told && Date.now() - since > 5000) {
                told = true;
                console.info("DISPLAY_WAITING " + driver.steps[0]);
            }
        }

        // Sin esto, un paso que lanza se repite hasta el límite del caso.
        function fail(reason: string): void {
            console.info("DISPLAY_FAILED " + driver.steps[0] + ": " + reason);
            stop();
            Qt.quit();
        }

        onTriggered: {
            try {
                step();
            } catch (error) {
                fail(String(error));
            }
        }

        function step(): void {
            if (driver.steps.length === 0) {
                if (++grace > 25) {
                    console.info("DISPLAY_DONE");
                    Qt.quit();
                }
                return;
            }
            // Un paso que no se cumple no acaba por tiempo aquí: la prueba corta el caso si deja de avanzar.
            // «wait» espera por diseño sus vueltas: no es un atasco y no cuenta.
            const [verb, value] = driver.steps[0].split(":");
            const panel = loader.item;
            // Si el paso aún no se cumple (el aviso sale solo entonces: uno que se cumple en esta vuelta no espera).
            const unmet = (verb === "idle" && (panel.busy || panel.outputs.length === 0))
                || (verb === "confirm" && (!panel.confirming || panel.stale))
                || (verb === "writes" && driver.writes() < Number(value))
                || (verb === "outputs" && panel.outputs.length < Number(value))
                || (verb === "gone" && panel.outputs.length > Number(value))
                || (verb === "calm" && panel.identifying)
                || (verb === "reads" && driver.lines("reads.log") < Number(value))
                || (verb === "serial" && panel.outputs[1]?.serial !== value)
                || (verb === "lit" && panel.brightness.length === 0)
                // La segunda pantalla aún anuncia más modos que esos.
                || (verb === "modes" && panel.outputs[1]?.modes.length > Number(value));
            if (verb === "wait") {
                since = Date.now();
                told = false;
            }
            else if (unmet) waiting();
            if (unmet) return;
            if (verb === "wait" && ++driver.waited < Number(value)) return;
            driver.waited = 0;
            if (verb === "ready") {
                driver.changes = 0;
                Quickshell.execDetached(["/usr/bin/touch", Quickshell.env("DISPLAY_FIXTURE") + "/ready"]);
            }
            else if (verb === "report") console.info("DISPLAY_CHANGES " + driver.changes);
            // «change» pasa al modo siguiente de la lista que anuncia la pantalla N.
            else if (verb === "change") {
                const output = panel.outputs[Number(value)];
                panel.setMode(output, output.modes[(output.modes.indexOf(output.mode) + 1) % output.modes.length],
                    "displayMode");
            }
            else if (verb === "retry") find(panel, "displayRetry").clicked();
            // «open:prefijo» despliega las opciones de esa fila (solo una a la vez).
            else if (verb === "open") panel.openRow = value;
            // «look»: cuántos controles de cada clase ofrece la vista. Las opciones solo se ven con su
            // fila desplegada: se despliega cada una para contarlas y luego queda como estaba.
            else if (verb === "look") {
                const open = panel.openRow;
                console.info("DISPLAY_LOOK " + ["displayCanvas", "displayIdentify", "displayChoose", "displayPower",
                    "displayRow*", "displayAngle*", "displayResolution*", "displayMode*", "displayScale*",
                    "displayVrr", "displayLastOutput", "displayVrrNote", "displayConfirm"]
                    .map(name => {
                        const row = name.match(/^display(Resolution|Mode|Scale|Angle)/);
                        if (row) panel.openRow = row[0];
                        return name + "=" + findAll(panel, name).length;
                    }).join(" "));
                panel.openRow = open;
            }
            // «can:control»: si el control está a la vista y se puede pulsar («none» si no se ve).
            else if (verb === "can")
                console.info("DISPLAY_CAN " + value + " " + (findAll(panel, value)[0]?.interactive ?? "none"));
            else if (verb === "identify") find(panel, "displayIdentify").clicked();
            else if (verb === "identifying")
                // Si se están numerando las pantallas y si existe la carga de las ventanas.
                console.info("DISPLAY_IDENTIFYING " + panel.identifying + " "
                    + find(panel, "displayIdentifyWindows").active);
            else if (verb === "offered") {
                // «reintento cambios»: si se ofrece reintentar y si se ofrece algún cambio.
                const open = panel.openRow;
                console.info("DISPLAY_OFFERED " + (find(panel, "displayRetry") !== null) + " "
                    + ["displayScale", "displayMode", "displayResolution", "displayAngle"].some(row => {
                        panel.openRow = row;
                        return ["displayScale*", "displayMode*", "displayResolution*", "displayAngle90", "displayVrr",
                                "displayPower", "displayCanvas"]
                            .some(name => findAll(panel, name).some(item => item.interactive));
                    }));
                panel.openRow = open;
            }
            else if (verb === "flip") panel.rotate(panel.outputs[Number(value)], "180");
            // «spoken:fila» dice lo que anuncia su cabecera y «activate:fila» la pulsa como un lector de pantalla.
            else if (verb === "spoken")
                console.info("DISPLAY_SPOKEN " + find(panel, value).Accessible.description);
            else if (verb === "activate") find(panel, value).Accessible.pressAction();
            // «named:control»: lo que se lee en el botón y el nombre que oye el lector de pantalla.
            else if (verb === "named") {
                const control = find(panel, value);
                console.info("DISPLAY_NAMED " + JSON.stringify([control.label, control.Accessible.name]));
            }
            else if (verb === "expire") panel.revertLeft = 0;
            // «press» y «focus» llevan «objectName/índice de pantalla»; el panel solo muestra los
            // ajustes de la pantalla elegida, así que antes se elige. El lienzo se «pulsa» moviendo
            // la pantalla al sitio de las pruebas.
            else if (verb === "press" || verb === "focus") {
                // Sin ventana (arnés sin «window_driver») no hay foco que pedir: se pulsa igual.
                panel.Window.window?.requestActivate();
                const [name, index] = value.split("/");
                const output = panel.outputs[Number(index)];
                if (panel.pending === null) panel.selectedName = output.name;
                // Las opciones solo se ven con su fila desplegada: se despliega antes.
                const row = name.match(/^display(Resolution|Mode|Scale|Angle)/);
                if (row) panel.openRow = row[0];
                const control = findAll(panel, name)[0];
                if (!control) {
                    waiting();
                    return;
                }
                control.forceActiveFocus(Qt.TabFocusReason);
                if (verb === "press" && name === "displayCanvas") panel.moveTo(output, 3840, 0);
                else if (verb === "press") control.clicked();
            }
            else if (verb === "answer")
                find(panel, "displayConfirm").children[value === "cancel" ? 0 : 1].clicked();
            else if (verb === "focused") console.info("DISPLAY_FOCUS " + focus(panel));
            else if (verb === "keep") panel.keep();
            else if (verb === "keepable")
                console.info("DISPLAY_KEEPABLE " + find(panel, "displayConfirm").canConfirm);
            else if (verb === "scrolled") {
                // Se mira nada más cerrar la pregunta: cualquier salto de la vista ya se ha producido.
                const view = find(panel, "displayScroll");
                view.contentY = 20;
                panel[value]();
                console.info("DISPLAY_SCROLL " + view.contentY);
            }
            else if (verb === "offset")
                console.info("DISPLAY_SCROLL " + find(panel, "displayScroll").contentY);
            else if (verb === "asking")
                // Si hay una pregunta a la vista, y su texto.
                console.info("DISPLAY_ASKING " + (find(panel, "displayConfirm") !== null) + " "
                    + JSON.stringify(panel.question()));
            else if (verb === "written") console.info("DISPLAY_WRITTEN " + driver.writes());
            else if (verb === "question")
                console.info("DISPLAY_QUESTION " + find(panel, "displayConfirm").question);
            else if (verb === "revert") panel.revert();
            else if (verb === "rotate") panel.rotate(panel.outputs[Number(value)], "90");
            else if (verb === "place") panel.moveTo(panel.outputs[Number(value)], 3840, 0);
            else if (verb === "state")
                console.info("DISPLAY_STATE " + panel.writeError + " " + JSON.stringify(panel.notices));
            else if (verb === "held")
                // El aviso de un modo que no se puede reponer, o «-» si no está a la vista.
                console.info("DISPLAY_HELD " + (find(panel, "displayModeLost")?.text ?? "-"));
            // «scale» pasa a la escala siguiente de las que ofrece el panel.
            else if (verb === "scale") {
                const output = panel.outputs[Number(value ?? 0)];
                const index = panel.scales.findIndex(item => Math.abs(item - output.scale) < 0.01);
                panel.setScale(output, panel.scales[(index + 1) % panel.scales.length]);
            }
            else if (verb === "view") {
                const view = find(panel, "displayScroll");
                const buttons = find(panel, "displayConfirm");
                const top = buttons.mapToItem(view, 0, 0).y;
                console.info("DISPLAY_VIEW " + (view.contentHeight > view.height) + " "
                    + (top >= 0 && top + buttons.height <= view.height + 0.5) + " " + (panel.implicitHeight <= 520));
            }
            else if (verb === "go")
                Quickshell.execDetached(["/usr/bin/touch", Quickshell.env("DISPLAY_FIXTURE") + "/go"]);
            // «remember», «show» y «drop» imitan una lectura aplicada y aún sin repasar (con otra en
            // cola): cambian lo leído sin pasar por el repaso de lo pendiente.
            else if (verb === "remember") driver.seen = panel.outputs;
            else if (verb === "show") panel.outputs = driver.seen;
            else if (verb === "drop") panel.outputs = panel.outputs.slice(0, 1);
            // «off», «unplug» y «replace» cambian lo leído de la pantalla N como lo haría una lectura
            // nueva: se apaga, desaparece o su conector pasa a tener otro monitor.
            else if (verb === "off")
                panel.outputs = panel.outputs.map((output, index) => index !== Number(value) ? output
                    : Object.assign({}, output, {active: false, x: null, y: null, width: null, height: null}));
            else if (verb === "unplug") panel.outputs = panel.outputs.filter((output, index) => index !== Number(value));
            else if (verb === "replace")
                panel.outputs = panel.outputs.map((output, index) => index !== Number(value) ? output
                    : Object.assign({}, output, {serial: "otro"}));
            else if (verb === "choose") panel.selectedName = panel.outputs[Number(value)].name;
            // «key» pulsa una tecla en el lienzo (el manejador de verdad, no un evento del sistema).
            else if (verb === "key") {
                const accepted = find(panel, "displayCanvas").key(Qt["Key_" + value], Qt.NoModifier, false);
                console.info("DISPLAY_KEY " + accepted + " " + panel.chosen);
            }
            // «take:N», «follow:X/Y» y «finish» arrastran con el puntero del lienzo: agarrar el centro
            // de la pantalla N, llevar el puntero al punto lógico X/Y y soltar.
            else if (verb === "take") {
                const canvas = find(panel, "displayCanvas");
                const spot = panel.placed.find(item => item.name === panel.outputs[Number(value)].name);
                find(canvas, "displayPointer").take(pixels(canvas, spot.x + spot.width / 2, spot.y + spot.height / 2));
            }
            else if (verb === "follow") {
                const canvas = find(panel, "displayCanvas");
                const [x, y] = value.split("/").map(Number);
                find(canvas, "displayPointer").follow(pixels(canvas, x, y));
            }
            else if (verb === "finish") find(find(panel, "displayCanvas"), "displayPointer").finish();
            else if (verb === "holding") {
                // Si se tiene agarrada una pantalla y si hay un contorno a la vista.
                const canvas = find(panel, "displayCanvas");
                console.info("DISPLAY_HOLDING " + (find(canvas, "displayPointer").grab !== null) + " "
                    + (canvas.dragging !== null));
            }
            else if (verb === "places")
                console.info("DISPLAY_PLACES " + panel.outputs.map(output => output.name + ":" + output.x + "," + output.y).join(" "));
            else if (verb === "next") panel.apply(["layout-next"]);
            // «modes:N» espera (arriba) a que la segunda pantalla anuncie como mucho N modos, y «lit» a la
            // lectura del brillo; ninguno hace nada más. «bright» dice cómo se ve el control de brillo del
            // monitor elegido; «slide:N» lo mueve a N y lo suelta.
            else if (verb === "modes" || verb === "lit") {}
            // «names»: el texto que se ve con el nombre de cada monitor de la lista.
            else if (verb === "names")
                console.info("DISPLAY_NAMES " + JSON.stringify(findAll(panel, "displayOutputName").map(item => item.text)));
            else if (verb === "bright") {
                const slider = find(panel, "displayBrightness");
                console.info("DISPLAY_BRIGHT " + (slider ? slider.enabled + " " + slider.value : "none") + " | "
                    + (find(panel, "displayBrightnessNote")?.text || "-") + " | "
                    + (find(panel, "displayBrightnessError")?.text || "-"));
            }
            // «errors»: cuántos controles de brillo se ven y el texto de cada aviso de fallo que se ve.
            else if (verb === "errors")
                console.info("DISPLAY_BRIGHT_ERRORS " + JSON.stringify({
                    sliders: findAll(panel, "displayBrightness").length,
                    errors: findAll(panel, "displayBrightnessError").map(item => item.text)}));
            // «reread»: pide leer el brillo otra vez, como cuando cambian las pantallas encendidas.
            else if (verb === "reread") panel.readBrightness();
            else if (verb === "slide") {
                const slider = find(panel, "displayBrightness");
                slider.value = Number(value);
                slider.commit();
            }
            else if (verb === "close") loader.active = false;
            driver.steps.shift();
            since = Date.now();
            told = false;
            driver.mark(String(driver.steps.length));
        }
    }
}
'''


# Carga el panel del teclado, pulsa su botón y termina al ver la distribución nueva.
KEYBOARD_DRIVER = '''
import QtQuick
import Quickshell
import "modules/display" as Display

ShellRoot {
    id: root
    property bool pressed: false

    function find(item: var, name: string): var {
        if (item.objectName === name)
            return item;
        for (const child of item.children) {
            const found = find(child, name);
            if (found !== null)
                return found;
        }
        return null;
    }

    Display.Panel {
        id: panel
        settings: ({})
        services: ({})
        screen: null
        width: implicitWidth
        height: implicitHeight
    }

    Timer {
        interval: 40
        repeat: true
        running: true
        onTriggered: {
            const active = panel.keyboard?.active;
            if (!root.pressed && active === "Spanish") {
                root.pressed = true;
                console.info("KEYBOARD_ACTIVE " + active);
                root.find(panel, "keyboardNext").clicked();
            } else if (root.pressed && active === "German") {
                running = false;
                console.info("KEYBOARD_ACTIVE " + active);
                console.info("DISPLAY_DONE");
                Qt.quit();
            }
        }
    }
}
'''

# Carga solo el widget, anota cada texto de ayuda y termina al ver la última distribución.
WIDGET_DRIVER = '''
import QtQuick
import Quickshell
import qs.core
import "modules/display" as Display

ShellRoot {
    // Cada texto que se anota deja una marca en el directorio del caso: la prueba mide así si avanza
    // (display_progress) y no le pone un plazo fijo, que con la máquina cargada tarda más sin estar parado.
    property int marks: 0

    Display.Widget {
        id: widget
        settings: ({})
        services: ({})
        screen: null
        // El texto sin distribución no cuenta: también cambia al cargarse el catálogo.
        onTooltipChanged: {
            if (tooltip === I18n.t("keyboard.open_unread"))
                return;
            console.info("DISPLAY_TOOLTIP " + tooltip);
            Quickshell.execDetached(["/usr/bin/touch", Quickshell.env("DISPLAY_FIXTURE") + "/step-" + (++marks)]);
            // El texto avanza: el aviso cuenta desde este cambio y puede salir otra vez si se queda en el siguiente.
            waiter.since = Date.now();
            waiter.told = false;
        }
    }

    Timer {
        id: waiter
        interval: 40
        repeat: true
        running: true
        // Desde el último cambio de texto (ms); solo sirve para dejar dicho, una vez, qué texto tenía.
        property double since: Date.now()
        property bool told: false
        onTriggered: {
            if (widget.tooltip.indexOf("German") < 0) {
                // No acaba por tiempo aquí: la prueba corta el caso si deja de avanzar.
                if (!told && Date.now() - since > 5000) {
                    told = true;
                    console.info("DISPLAY_WAITING sin la última distribución: " + widget.tooltip);
                }
                return;
            }
            console.info("DISPLAY_DONE");
            Qt.quit();
        }
    }
}
'''

# Códigos del protocolo i3-ipc: petición de suscripción y eventos de Sway.
IPC_SUBSCRIBE = 2
IPC_EVENT_OUTPUT = 0x80000001
IPC_EVENT_INPUT = 0x80000015


class FakeSwayIpc:
    """Servidor i3-ipc mínimo: anota las suscripciones y deja al caso emitir eventos.

    Como Sway, envía cada evento una sola vez a cada conexión suscrita. El caso actúa una
    sola vez aunque la suscripción llegue repetida (por la misma conexión o por otra).
    """

    def __init__(self, path, react):
        self.path = str(path)
        self.subscriptions = []
        self.requests = []  # (conexión, temas) de cada petición, para diagnosticar fallos
        self.react = react
        self._connections = itertools.count(1)
        self._subscribers = {}  # conexión -> socket que pidió «input»
        self._clients = []  # todas las conexiones aceptadas, para cortarlas al cerrar
        self._reacted = False
        self._closed = False
        self._idle = threading.Event()  # apagado mientras el caso actúa
        self._idle.set()
        self._lock = threading.Lock()  # protege el estado anterior y no mezcla envíos
        self.server = socket.socket(socket.AF_UNIX)
        self.server.bind(self.path)
        self.server.listen()
        # Más que el límite del shell (20 s): ninguna espera del servidor queda sin fin.
        self.server.settimeout(30)
        self._acceptor = threading.Thread(target=self._accept, daemon=True)
        self._acceptor.start()

    def close(self):
        """Cierra el servidor y las conexiones y espera a que terminen el hilo que acepta y el caso."""
        with self._lock:
            self._reacted = True  # ninguna actuación nueva
            self._closed = True
            for client in self._clients:
                try:
                    client.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass  # ya cerrada
        try:
            self.server.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        self.server.close()
        # Puede no haber llegado aún a accept(). El margen supera el límite del socket (30 s).
        self._acceptor.join(35)
        if self._acceptor.is_alive():
            raise AssertionError("El hilo que acepta sigue vivo tras cerrar el servidor")
        if not self._idle.wait(15):
            raise AssertionError("El caso sigue actuando tras cerrar el servidor")

    def _accept(self):
        while True:
            try:
                client = self.server.accept()[0]
            except OSError:
                return  # cerrado, o sin conexiones en todo el límite
            client.settimeout(30)  # limita cada lectura y cada envío
            with self._lock:
                if self._closed:  # aceptada mientras se cerraba: close() ya no la iba a cortar
                    client.close()
                    return
                self._clients.append(client)
            threading.Thread(target=self._serve, args=(client,), daemon=True).start()

    @staticmethod
    def _send(client, kind, data):
        payload = json.dumps(data).encode()
        client.sendall(struct.pack("=6sII", b"i3-ipc", len(payload), kind) + payload)

    def _broadcast(self, event, data):
        with self._lock:
            for client in self._subscribers.values():
                try:
                    self._send(client, event, data)
                except OSError:
                    pass  # conexión ya cerrada: las demás reciben el evento igualmente

    def _serve(self, client):
        connection = next(self._connections)
        try:
            with client, client.makefile("rb") as reader:
                while len(header := reader.read(14)) == 14:
                    _, length, kind = struct.unpack("=6sII", header)
                    payload = reader.read(length)
                    if kind != IPC_SUBSCRIBE:
                        with self._lock:
                            self._send(client, kind, [])
                        continue
                    topics = json.loads(payload)
                    with self._lock:
                        self.requests.append((connection, topics))
                        self.subscriptions.extend(topics)
                        self._send(client, kind, {"success": True})
                        # Quickshell puede abrir además su propia conexión (escritorios y
                        # pantallas): el caso solo actúa para las del módulo, que piden «input».
                        first = False
                        if "input" in topics:
                            self._subscribers[connection] = client
                            first, self._reacted = not self._reacted, True
                            if first:
                                self._idle.clear()
                    if first:
                        try:
                            self.react(self._broadcast)
                        finally:
                            self._idle.set()
        except OSError:
            pass  # el shell ya terminó
        finally:
            with self._lock:
                self._subscribers.pop(connection, None)


class FakeSwayIpcTests(unittest.TestCase):
    def test_close_cuts_the_connections_it_was_still_reading(self):
        with tempfile.TemporaryDirectory() as directory:
            sway = FakeSwayIpc(Path(directory) / "sway.sock", None)
            self.addCleanup(sway.close)
            with socket.socket(socket.AF_UNIX) as client:
                client.settimeout(5)
                client.connect(sway.path)
                # La respuesta demuestra que el servidor ya aceptó la conexión y la está leyendo.
                client.sendall(struct.pack("=6sII", b"i3-ipc", 0, 1))
                self.assertTrue(client.recv(4096))
                sway.close()
                self.assertEqual(client.recv(4096), b"")

    def test_close_waits_for_the_accepting_thread(self):
        finished = threading.Event()
        accept = FakeSwayIpc._accept

        hold = threading.Event()  # nunca se activa: solo acota las esperas

        def slow_to_start(sway):
            # Como en una máquina cargada: close() llega antes que accept(). Se espera a que
            # close() haya empezado (con límite) en lugar de a un tiempo fijo.
            deadline = time.monotonic() + 10
            while not sway._closed and time.monotonic() < deadline:
                hold.wait(0.001)
            # Sin el join de close() la prueba la comprobaría antes de que acabe esta espera.
            hold.wait(0.5)
            accept(sway)
            finished.set()

        with tempfile.TemporaryDirectory() as directory:
            with patch.object(FakeSwayIpc, "_accept", slow_to_start):
                sway = FakeSwayIpc(Path(directory) / "sway.sock", None)
            sway.close()
            # Si siguiera vivo, llamaría a accept() sobre el servidor que ponga después el caso.
            self.assertTrue(finished.is_set())

    def test_a_connection_accepted_while_closing_is_cut_too(self):
        with tempfile.TemporaryDirectory() as directory:
            sway = FakeSwayIpc(Path(directory) / "sway.sock", None)
            sway.close()
            late, peer = socket.socketpair()
            with late, peer:
                peer.settimeout(5)
                # accept() que ya había devuelto la conexión cuando close() recorrió las demás.
                sway.server = Mock(accept=Mock(side_effect=[(late, ""), OSError]))
                sway._accept()
                sway.server.accept.assert_called_once_with()  # nadie más usa este accept()
                self.assertEqual(peer.recv(1), b"")


def applied(*entries):
    """La orden `apply` tal como la escribe el panel: cada pantalla lleva su marca, modelo y serie."""
    named = [{"name": entry["name"], "make": "", "model": "", "serial": "",
              **{key: value for key, value in entry.items() if key != "name"}} for entry in entries]
    return ["apply", json.dumps(named, separators=(",", ":"))]


def back(first, second):
    """La orden del panel que repone lo confirmado de sus dos pantallas."""
    return applied({"name": "eDP-1", "x": 0, "y": 0, "transform": "normal", **first},
                   {"name": "HDMI-A-1", "x": 1920, "y": 0, "transform": "normal", **second})


def ordered(order):
    """La orden tal como la escribe el panel: las de una pantalla dicen además qué monitor mostraba."""
    if order[0] not in ("mode", "scale", "rotate", "position", "move", "vrr", "enable", "disable"):
        return order
    # Las pantallas del panel de pruebas no tienen marca, modelo ni serie.
    return [*order, '{"make":"","model":"","serial":""}']


def cli_running(root):
    """Si sigue vivo algún display_cli.py del caso: al cerrar, el panel deja el suyo separado del shell."""
    for path in Path("/proc").glob("[0-9]*/cmdline"):
        try:
            cmdline = path.read_bytes()
        except OSError:
            continue  # terminó mientras se miraba
        if os.fsencode(root.name) in cmdline and b"/display_cli.py\0" in cmdline:
            return True
    return False


def display_progress(root, sway):
    """Progreso de un caso para `run_in_group` y para esperar a sus restauraciones: crece con todo lo que hace.

    Cada orden del CLI falso que arranca, cada lectura y escritura que anota, cada paso del guion del
    panel o texto de ayuda del botón de la barra (Display.Widget) y cada petición al servidor de Sway.
    Con la máquina cargada cada una tarda más, y un plazo fijo para todo el caso lo vencía sin que
    estuviese parado: solo lo corta pasar el plazo sin que nada de esto cambie (un paso que no se
    cumple, una orden colgada).
    """
    def seen():
        sizes = []
        for name in ("activity.log", "reads.log", "writes.log", "brightness-io.log"):
            try:
                sizes.append((root / name).stat().st_size)
            except FileNotFoundError:
                sizes.append(0)
        return (*sizes, sum(1 for _ in root.glob("step-*")), len(sway.requests))
    return seen


# Casos a la vez: casi todo su tiempo es esperar, pero hay pasos con margen fijo, así que no más que CPU.
WORKERS = min(8, os.cpu_count() or 1)


class DisplayProgressTests(unittest.TestCase):
    def test_each_thing_a_case_does_changes_its_progress(self):
        # Si una fuente dejase de contar, un caso que avanza pero despacio se cortaría como si estuviese parado.
        sway = Mock(requests=[])
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            seen = display_progress(root, sway)
            first = seen()
            self.assertEqual(seen(), first)  # sin novedad no cambia
            values = [first]
            for name in ("activity.log", "reads.log", "writes.log", "brightness-io.log"):
                with (root / name).open("a", encoding="utf-8") as log:
                    log.write("x\n")
                values.append(seen())
                with (root / name).open("a", encoding="utf-8") as log:
                    log.write("x\n")
                values.append(seen())
            # La marca del arranque («begin») y las de los pasos, que se numeran (0, 1, ...).
            for name in ("step-begin", "step-0", "step-1"):
                (root / name).touch()
                values.append(seen())
            sway.requests.append(("conexión", ["output"]))
            values.append(seen())
        self.assertEqual(len(set(values)), len(values), values)


class FakeCliHangTests(unittest.TestCase):
    def test_a_hanging_command_does_not_end_by_itself(self):
        # Con un plazo fijo, una máquina cargada lo acababa antes de que la prueba cerrase el panel
        # y el guardado en marcha dejaba de deberse (#361): solo acaba si lo matan o desaparece el caso.
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "state.json").write_text(json.dumps({"plan": ["hang"], "outputs": []}), encoding="utf-8")
            slept = []

            def sleep(seconds):
                # Reloj simulado: pasado un minuto sin acabar, desaparece el caso.
                slept.append(seconds)
                if sum(slept) >= 60:
                    shutil.rmtree(root)

            # En este proceso y sin esperar de verdad: el CLI falso es solo su texto.
            with patch.object(sys, "argv", ["display_cli.py", "save"]), \
                    patch.dict(os.environ, {"DISPLAY_FIXTURE": str(root)}), \
                    patch.object(time, "sleep", sleep):
                exec(compile(FAKE_CLI, "display_cli.py", "exec"), {"__name__": "__main__"})  # noqa: S102 - su propio texto
            self.assertGreaterEqual(sum(slept), 60, slept)


class FakeCliStateTests(unittest.TestCase):
    def test_a_command_killed_while_saving_its_state_leaves_it_whole_and_its_write_unlogged(self):
        # El panel mata al CLI con SIGTERM al cerrarse. Si lo hacía entre truncar `state.json` y
        # escribirlo, la orden que el panel relanza moría al leerlo y su escritura no constaba (#368);
        # y si la escritura constaba ya antes de guardar el estado, la prueba cerraba el panel justo ahí.
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            original = json.dumps({"plan": ["ok"], "outputs": []})
            (root / "state.json").write_text(original, encoding="utf-8")
            (root / "writes.log").touch()

            def killed(*_):
                raise SystemExit(-signal.SIGTERM)

            with patch.object(sys, "argv", ["display_cli.py", "save"]), \
                    patch.dict(os.environ, {"DISPLAY_FIXTURE": str(root)}), \
                    patch.object(os, "replace", killed), \
                    self.assertRaises(SystemExit):
                exec(compile(FAKE_CLI, "display_cli.py", "exec"), {"__name__": "__main__"})  # noqa: S102 - su propio texto
            self.assertEqual((root / "state.json").read_text(encoding="utf-8"), original)
            self.assertEqual((root / "writes.log").read_text(encoding="utf-8"), "")


@unittest.skipUnless(QS, "quickshell requerido para probar el comportamiento del panel")
class PanelRestoreTests(unittest.TestCase):
    A: ClassVar[list[str]] = ["mode", "eDP-1", "a2"]
    A_AGAIN: ClassVar[list[str]] = ["mode", "eDP-1", "a3"]
    BACK_A = back({"mode": "a1"}, {})
    B: ClassVar[list[str]] = ["mode", "HDMI-A-1", "b2"]
    BACK_B = back({}, {"mode": "b1"})
    SCALE: ClassVar[list[str]] = ["scale", "eDP-1", "1.2"]
    SCALE_BACK = back({"scale": 1}, {})
    CHANGE: ClassVar[list[str]] = ["idle", "change:0", "confirm"]
    FAILED_REVERT = CHANGE + ["revert", "idle"]
    RETRY: ClassVar[list[str]] = ["retry", "idle"]
    CHANGE_B: ClassVar[list[str]] = ["change:1", "confirm"]
    SAVE: ClassVar[list[str]] = ["save"]
    ROTATE: ClassVar[list[str]] = ["rotate", "eDP-1", "90"]
    PLACE: ClassVar[list[str]] = ["move", "eDP-1", "3840", "0"]
    LAYOUT_BACK = back({}, {})
    TURN: ClassVar[list[str]] = ["idle", "rotate:0", "confirm"]

    def at_once(self, cases):
        """Ejecuta a la vez los casos {clave: llamada}; llamar a cada resultado relanza su fallo en su subTest."""
        with ending_groups_on_stop(), ThreadPoolExecutor(WORKERS) as pool:
            return {key: pool.submit(run).result for key, run in cases.items()}

    def settle(self, root, sway, failed):
        """Espera las restauraciones separadas y cierra el servidor sin tapar por qué falló el sondeo."""
        try:
            try:
                # La restauración se lanza separada: puede acabar después que el shell, también si
                # la prueba falla. Sin ninguna viva, lo escrito ya es todo: no se espera más. Se espera
                # mientras alguna avance (cada una anota su arranque y su escritura), no un tiempo fijo,
                # con un techo total de seis veces el plazo como el de `run_in_group`.
                progress = display_progress(root, sway)
                last = progress()
                started = time.monotonic()
                deadline = started + 15
                ceiling = started + 6 * 15
                while cli_running(root):
                    if (seen := progress()) != last:
                        last, deadline = seen, time.monotonic() + 15
                    if time.monotonic() > min(deadline, ceiling):
                        raise AssertionError("Un display_cli.py separado sigue vivo")
                    time.sleep(0.02)
            finally:
                # El caso puede seguir escribiendo en el directorio desde el hilo del servidor.
                sway.close()
        except (AssertionError, TimeoutError) as error:
            if not failed:
                raise
            # Queda primero el fallo del sondeo; este otro se informa aparte al acabar la prueba.
            self.addCleanup(self.fail, f"Además: {error}")

    def run_panel(self, plan, steps, react=None, driver=DRIVER, view="Panel.qml", files=None, more=(), fields=None,
                  extra=None):
        """`files` sustituye archivos del módulo (nombre: texto) o los añade; `more`, pantallas
        además de las dos de siempre, como (nombre, modos, x); `fields`, campos de más que lee
        cada pantalla (nombre: campos)."""
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            shell = root / "shell"
            module = shell / "modules" / "display"
            module.mkdir(parents=True)
            files = files or {}
            # Los archivos "core/X" sustituyen o añaden uno de shell/core: la carpeta pasa a ser
            # una de enlaces a los reales, menos esos.
            core_files = {name[5:]: text for name, text in files.items() if name.startswith("core/")}
            files = {name: text for name, text in files.items() if not name.startswith("core/")}
            (shell / "ui").symlink_to(ROOT / "shell" / "ui", target_is_directory=True)
            if core_files:
                (shell / "core").mkdir()
                for entry in (ROOT / "shell" / "core").iterdir():
                    if entry.name not in core_files:
                        (shell / "core" / entry.name).symlink_to(entry)
                for name, text in core_files.items():
                    (shell / "core" / name).write_text(text, encoding="utf-8")
                # Los tipos añadidos no están en el qmldir real: se registran en una copia de él.
                real_core = ROOT / "shell" / "core"
                added = [name for name in core_files
                         if name.endswith(".qml") and not (real_core / name).exists()]
                if added:
                    qmldir = shell / "core" / "qmldir"
                    qmldir.unlink(missing_ok=True)
                    lines = (real_core / "qmldir").read_text(encoding="utf-8").splitlines()
                    lines += [f"{name[:-4]} 1.0 {name}" for name in added]
                    qmldir.write_text("\n".join(lines) + "\n", encoding="utf-8")
            else:
                (shell / "core").symlink_to(ROOT / "shell" / "core", target_is_directory=True)
            (root / "i18n").symlink_to(ROOT / "i18n", target_is_directory=True)
            for name in (view, "Brightness.js", "Geometry.js"):
                if name not in files:
                    (module / name).symlink_to(MODULE_DIR / name)
            for name, text in files.items():
                (module / name).write_text(text, encoding="utf-8")
            (module / "display_cli.py").write_text(FAKE_CLI, encoding="utf-8")
            (shell / "shell.qml").write_text(driver, encoding="utf-8")
            outputs = [{"name": name, "make": "", "model": "", "serial": "", "active": True, "scale": 1, "exact_scale": 1,
                        "mode": modes[0], "modes": modes, "x": x, "y": 0, "width": 1920, "height": 1080,
                        "transform": "normal"}
                       for name, modes, x in (("eDP-1", ["a1", "a2", "a3"], 0),
                                              ("HDMI-A-1", ["b1", "b2"], 1920), *more)]
            for output in outputs:
                output.update((fields or {}).get(output["name"], {}))
            state = {"plan": plan, "outputs": outputs, **(extra or {})}
            (root / "state.json").write_text(json.dumps(state), encoding="utf-8")
            log = root / "writes.log"
            log.touch()
            reads = root / "reads.log"
            reads.touch()
            (root / "scene-reads.log").touch()
            (root / "status-asks.log").touch()
            # El socket siempre es el del caso: la prueba no puede hablar con un Sway real.
            sway = FakeSwayIpc(root / "sway.sock", lambda emit: react(root, emit) if react else None)
            env = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QPA_PLATFORMTHEME": "generic",
                   "XDG_RUNTIME_DIR": str(root), "XDG_CONFIG_HOME": str(root), "XDG_CACHE_HOME": str(root),
                   "SWAYSOCK": sway.path, "I3SOCK": sway.path,
                   "DISPLAY_FIXTURE": str(root), "DISPLAY_STEPS": json.dumps(steps),
                   "QML_XHR_ALLOW_FILE_READ": "1"}
            env.pop("WAYLAND_DISPLAY", None)
            failed = True
            try:
                result = run_in_group(
                    [QS, "-p", str(shell / "shell.qml"), "--no-color"], env=env,
                    # Los 20 s son sin avanzar el caso, no de todo él: con otros casos y otras pruebas a la
                    # vez cada paso tarda más, y solo lo corta que ninguno se dé en ese tiempo.
                    timeout=20, progress=display_progress(root, sway),
                )
                output = result.stdout + result.stderr
                self.assertIn("DISPLAY_DONE", output)
                failed = False
            except subprocess.TimeoutExpired as error:
                # Las dos salidas: DISPLAY_WAITING dice qué paso esperaba y sale por la que use Quickshell. Sus
                # líneas se sacan de toda la salida: con mucho texto detrás, la cola de 2500 caracteres no las trae.
                whole = (error.stdout or "") + (error.stderr or "")
                waiting = "\n".join(line for line in whole.splitlines() if "DISPLAY_WAITING" in line)
                # El tiempo desde la última marca y el total viajan con el fallo: la prueba comprueba así que
                # el corte vino de no avanzar y no de un límite de reloj que la carga mueve.
                failure = AssertionError(
                    "El caso se cortó sin cumplir un paso:\n" + log.read_text() + (error.stdout or "")[-2500:]
                    + (error.stderr or "")[-2500:] + "\n" + waiting)
                failure.spent = error.timeout
                failure.quiet = quiet_since_last_mark(
                    root, ("activity.log", "reads.log", "writes.log", "brightness-io.log", "step-*"), error.timeout)
                raise failure from None
            finally:
                self.settle(root, sway, failed)
            self.reads = len(reads.read_text().splitlines())
            # Lecturas de las escenas lanzadas (`scenes` del CLI de pruebas).
            self.scene_reads = len((root / "scene-reads.log").read_text().splitlines())
            self.brightness_reads = len((root / "brightness.log").read_text().splitlines()) \
                if (root / "brightness.log").exists() else 0
            # Cuándo empieza y acaba cada lectura y escritura del brillo, en orden.
            self.brightness_io = (root / "brightness-io.log").read_text().split() \
                if (root / "brightness-io.log").exists() else []
            self.subscriptions = sway.subscriptions
            self.requests = sway.requests
            return [json.loads(line) for line in log.read_text().splitlines()], output

    def test_steps_that_are_never_met_end_the_case_saying_which_one_waited(self):
        # El caso no vence por tiempo en un paso: se corta al pasar 20 s sin avanzar, y el fallo dice qué paso
        # esperaba. «confirm» no se cumple nunca (no hay ningún cambio por confirmar), «modes:0» tampoco (la
        # segunda pantalla anuncia modos) y «press» sin el control a la vista tampoco avanza. Se lanzan a la vez.
        steps = ["confirm", "modes:0", "press:displayNoExiste/0"]
        done = self.at_once({step: partial(self.run_panel, [], ["idle", step]) for step in steps})
        for step, result in done.items():
            with self.subTest(step=step):
                with self.assertRaises(AssertionError) as caught:
                    result()
                self.assertIn("El caso se cortó sin cumplir un paso", str(caught.exception))
                self.assertIn("DISPLAY_WAITING " + step, str(caught.exception))
                # El corte llega unos 20 s después de la última marca del caso, no por un límite de reloj de
                # toda la prueba (que con carga se alarga), y antes del techo del caso (120 s).
                self.assertGreaterEqual(caught.exception.quiet, 19)
                self.assertLess(caught.exception.quiet, 20 + 40)
                self.assertLess(caught.exception.spent, 120)

    def test_reads_once_on_open_when_sway_announces_nothing(self):
        # La respuesta a la suscripción llega por el mismo socket, pero no es un evento.
        writes, _ = self.run_panel([], ["idle", "wait:25", "close"])
        self.assertEqual((writes, self.reads), ([], 1))
        self.assertIn("output", self.subscriptions)

    LAPTOP: ClassVar[dict[str, object]] = {"name": "eDP-1", "kind": "backlight", "state": "ok", "percent": 40, "ref": "intel_backlight"}

    def bright(self, output):
        """Lo que mostró cada «bright»: (activado y valor, nota, error)."""
        return [tuple(part.strip() for part in line.split(" | ")) for line in self.logged(output, "DISPLAY_BRIGHT")]

    @staticmethod
    def texts(key, **values):
        """El texto de la clave en cada idioma del catálogo."""
        return {json.loads((ROOT / "i18n" / f"{lang}.json").read_text(encoding="utf-8"))[key].format(**values)
                for lang in ("es", "en")}

    def test_brightness_is_read_on_open_and_not_after_a_successful_write_and_a_laptop_slider_writes_the_device(self):
        writes, output = self.run_panel(
            [], ["idle", "lit", "bright", "slide:25", "writes:1", "wait:5", "bright", "wait:25", "close"],
            extra={"brightness": [self.LAPTOP]})
        self.assertEqual(writes, [["brightness-set", "backlight", "intel_backlight", "25"]])
        # La escritura devuelve el porcentaje real: se muestra sin repetir la lectura (que incluye ddcutil detect).
        self.assertEqual(self.bright(output), [("true 40", "-", "-"), ("true 25", "-", "-")])
        self.assertEqual(self.brightness_reads, 1)
        self.assertEqual(self.brightness_io, ["read-start", "read-end", "write-start", "write-end"])

    SLOW: ClassVar[dict[str, object]] = {"brightness": [LAPTOP], "brightness_delay": 0.6}
    READ_WRITE_READ: ClassVar[list[str]] = ["read-start", "read-end", "write-start", "write-end", "read-start", "read-end"]

    def test_moving_the_slider_during_a_write_queues_only_the_last_value(self):
        writes, output = self.run_panel(
            [], ["idle", "lit", "slide:25", "writes:1", "slide:60", "slide:80", "writes:2", "wait:60",
                 "bright", "close"], extra=self.SLOW)
        self.assertEqual(writes, [["brightness-set", "backlight", "intel_backlight", "25"],
                                  ["brightness-set", "backlight", "intel_backlight", "80"]])
        self.assertEqual(self.bright(output), [("true 80", "-", "-")])
        # Nunca dos a la vez, y sin releer tras las escrituras que salen bien.
        self.assertEqual(self.brightness_io, ["read-start", "read-end", "write-start", "write-end",
                                              "write-start", "write-end"])

    def test_the_slider_keeps_the_last_asked_value_while_a_slow_write_is_pending(self):
        writes, output = self.run_panel(
            [], ["idle", "lit", "slide:25", "writes:1", "slide:80", "writes:2", "bright", "wait:60",
                 "bright", "close"], extra=self.SLOW)
        self.assertEqual([write[-1] for write in writes], ["25", "80"])
        # Al acabar la primera escritura no vuelve a 25: la segunda sigue en curso.
        self.assertEqual(self.bright(output), [("true 80", "-", "-")] * 2)

    def test_going_back_to_the_read_value_during_a_write_is_written_too(self):
        writes, output = self.run_panel(
            [], ["idle", "lit", "slide:60", "writes:1", "slide:40", "writes:2", "wait:60", "bright",
                 "close"], extra=self.SLOW)
        self.assertEqual([write[-1] for write in writes], ["60", "40"])
        self.assertEqual(self.bright(output), [("true 40", "-", "-")])

    def test_a_change_queued_for_one_monitor_is_not_lost_by_changing_another(self):
        external = {"name": "HDMI-A-1", "kind": "ddc", "state": "ok", "percent": 70, "ref": "5"}
        writes, output = self.run_panel(
            [], ["idle", "lit", "slide:25", "writes:1", "choose:1", "slide:50", "choose:0", "slide:80",
                 "writes:3", "wait:60", "bright", "choose:1", "bright", "close"],
            extra={**self.SLOW, "brightness": [self.LAPTOP, external]})
        self.assertEqual([write[-2:] for write in writes],
                         [["intel_backlight", "25"], ["5", "50"], ["intel_backlight", "80"]])
        self.assertEqual(self.bright(output), [("true 80", "-", "-"), ("true 50", "-", "-")])

    def test_closing_the_panel_during_a_slow_write_still_applies_the_last_asked_values(self):
        external = {"name": "HDMI-A-1", "kind": "ddc", "state": "ok", "percent": 70, "ref": "5"}
        writes, _ = self.run_panel(
            [], ["idle", "lit", "slide:25", "writes:1", "slide:80", "choose:1", "slide:50", "close",
                 "writes:3", "wait:60"], extra={**self.SLOW, "brightness": [self.LAPTOP, external]})
        # Las dos que quedaban se lanzan sueltas y a la vez: su orden entre monitores no importa.
        self.assertEqual(writes[0][-2:], ["intel_backlight", "25"])
        self.assertCountEqual([write[-2:] for write in writes[1:]], [["intel_backlight", "80"], ["5", "50"]])
        # La cortada no termina; las dos sueltas, sí.
        self.assertEqual(self.brightness_io.count("write-end"), 2)

    def test_closing_the_panel_repeats_the_write_it_cuts_off_and_sends_the_one_waiting_for_a_reading(self):
        cases = {"cut": (["slide:25", "writes:1", "close", "writes:2"], ["25", "25"]),
                 "reading": (["reread", "slide:25", "close", "writes:1"], ["25"]),
                 "nothing pending": (["slide:25", "writes:1", "wait:60", "close"], ["25"])}
        done = self.at_once({name: partial(self.run_panel, [], ["idle", "lit", *steps, "wait:60"], extra=self.SLOW)
                             for name, (steps, _) in cases.items()})
        for name, result in done.items():
            with self.subTest(case=name):
                self.assertEqual([write[-1] for write in result()[0]], cases[name][1])

    def test_going_back_to_the_read_value_is_written_even_if_the_write_in_flight_fails(self):
        # Una escritura que falla (agota el plazo) puede haber llegado al monitor: lo leído antes no vale.
        writes, _ = self.run_panel(
            [], ["idle", "lit", "slide:60", "writes:1", "slide:40", "writes:2", "wait:90", "close"],
            extra={**self.SLOW, "brightness_error": "display.error_brightness"})
        self.assertEqual([write[-1] for write in writes], ["60", "40"])
        self.assertEqual(self.brightness_reads, 2)

    def test_a_failed_write_keeps_its_error_and_its_reading_when_another_monitor_is_written_next(self):
        external = {"name": "HDMI-A-1", "kind": "ddc", "state": "ok", "percent": 70, "ref": "5"}
        steps = ["idle", "lit", "slide:25", "writes:1", "choose:1", "slide:50", "writes:2", "wait:90",
                 "errors", "choose:0", "errors", "close"]
        cases = {"only the first fails": {"brightness_error_ref": "intel_backlight"}, "both fail": {}}
        for case, failing in cases.items():
            with self.subTest(case=case):
                _, output = self.run_panel([], steps, extra={
                    **self.SLOW, "brightness": [self.LAPTOP, external],
                    "brightness_error": "display.error_brightness_denied", **failing})
                second, first = [json.loads(line)["errors"]
                                 for line in self.logged(output, "DISPLAY_BRIGHT_ERRORS")]
                self.assertEqual(len(second), 1 if case == "both fail" else 0)
                [error] = first
                self.assertIn(error, self.texts("display.error_brightness_denied"))
                self.assertEqual(self.brightness_io, ["read-start", "read-end", "write-start", "write-end",
                                                      "write-start", "write-end", "read-start", "read-end"])

    def test_an_older_reading_that_ends_after_a_change_does_not_overwrite_it(self):
        writes, output = self.run_panel(
            [], ["idle", "lit", "reread", "slide:25", "writes:1", "wait:60", "bright", "close"],
            extra=self.SLOW)
        self.assertEqual(writes, [["brightness-set", "backlight", "intel_backlight", "25"]])
        self.assertEqual(self.bright(output), [("true 25", "-", "-")])
        # La escritura espera a que acabe la lectura en marcha; nunca se solapan.
        self.assertEqual(self.brightness_io, ["read-start", "read-end", "read-start", "read-end", "write-start",
                                              "write-end"])

    def test_a_reading_requested_during_a_write_waits_for_it_and_is_done_once(self):
        _, output = self.run_panel(
            [], ["idle", "lit", "slide:25", "writes:1", "reread", "wait:60", "bright", "close"],
            extra=self.SLOW)
        self.assertEqual(self.brightness_io, self.READ_WRITE_READ)
        self.assertEqual(self.brightness_reads, 2)
        self.assertEqual(self.bright(output), [("true 25", "-", "-")])

    def test_brightness_is_read_again_only_when_the_lit_monitors_change(self):
        lit = {"name": "DP-2", "make": "", "model": "", "serial": "", "active": True, "scale": 1, "exact_scale": 1,
               "mode": "c1", "modes": ["c1"], "x": 3840, "y": 0, "width": 1920, "height": 1080,
               "transform": "normal"}

        def swap(state):
            state["outputs"][1]["serial"] = "otro"

        def change_mode(state):
            state["outputs"][1]["mode"] = "b2"

        # nombre: (tipo de evento, cambio, qué ocurre en el estado, paso de espera, lecturas del brillo)
        cases = {
            "an input event": (IPC_EVENT_INPUT, "xkb_layout", lambda state: None, "wait:40", 1),
            "an output event that changes nothing lit": (
                IPC_EVENT_OUTPUT, "unspecified", change_mode, "wait:40", 1),
            "an added monitor that is off": (
                IPC_EVENT_OUTPUT, "unspecified",
                lambda state: state["outputs"].append({**lit, "active": False}), "outputs:3", 1),
            "an added monitor that is lit": (
                IPC_EVENT_OUTPUT, "unspecified", lambda state: state["outputs"].append(lit), "outputs:3", 2),
            "another monitor on the same connector": (
                IPC_EVENT_OUTPUT, "unspecified", swap, "serial:otro", 2),
        }
        for name, (kind, change, update, until, reads) in cases.items():
            with self.subTest(name):
                self.announce(kind, change, update, until, extra={"brightness": [self.LAPTOP]})
                self.assertEqual(self.brightness_reads, reads)

    def test_the_brightness_key_includes_the_identity_of_each_lit_monitor(self):
        panel = (MODULE_DIR / "Panel.qml").read_text()
        self.assertIn("[output.name, output.make, output.model, output.serial]", panel)

    def test_the_list_leaves_out_the_unknown_make_and_model_but_keeps_the_identity(self):
        fields = {"eDP-1": {"make": "Unknown", "model": "Unknown"},
                  "HDMI-A-1": {"make": "Dell", "model": "Unknown", "serial": "S1"}}
        # La lista enseña los ajustes de un monitor cada vez: se elige uno y luego el otro.
        writes, output = self.run_panel(
            [], ["idle", "choose:0", "names", "choose:1", "names", "close"], fields=fields)
        names = [json.loads(line) for line in self.logged(output, "DISPLAY_NAMES")]
        self.assertEqual(names, [["eDP-1"], ["HDMI-A-1 Dell"]])
        self.assertEqual(writes, [])
        # Lo que se envía sigue llevando la identidad tal como la escribe Sway.
        writes, _ = self.run_panel(
            [], ["idle", "press:displayVrr/0", "close"], fields={"eDP-1": {**fields["eDP-1"], "vrr": False}})
        self.assertEqual(
            writes[0], ["vrr", "eDP-1", "on", '{"make":"Unknown","model":"Unknown","serial":""}'])

    def test_an_external_monitor_without_access_shows_the_control_disabled_with_the_reason(self):
        external = {"name": "HDMI-A-1", "kind": "ddc", "state": "denied", "percent": None, "ref": ""}
        writes, output = self.run_panel(
            [], ["idle", "lit", "choose:1", "bright", "slide:50", "wait:10", "close"],
            extra={"brightness": [self.LAPTOP, external]})
        [(slider, note, error)] = self.bright(output)
        self.assertEqual((writes, slider, error), ([], "false 1", "-"))
        self.assertIn(note, self.texts("display.brightness_denied"))

    def test_a_missing_tool_names_it_and_an_unanswered_monitor_says_it_has_no_control(self):
        absent = {"name": "HDMI-A-1", "kind": "ddc", "state": "missing", "percent": None, "ref": ""}
        _, output = self.run_panel(
            [], ["idle", "lit", "choose:1", "bright", "close"], extra={"brightness": [self.LAPTOP, absent]})
        self.assertIn(self.bright(output)[0][1], self.texts("display.brightness_missing", tool="ddcutil"))
        _, output = self.run_panel([], ["idle", "wait:25", "choose:1", "bright", "close"])
        self.assertIn(self.bright(output)[0][1], self.texts("display.brightness_unsupported"))

    def test_a_monitor_whose_reading_failed_says_so_and_is_not_said_to_lack_control(self):
        failed = {"name": "HDMI-A-1", "kind": "ddc", "state": "error", "percent": None, "ref": ""}
        _, output = self.run_panel(
            [], ["idle", "lit", "choose:1", "bright", "close"], extra={"brightness": [self.LAPTOP, failed]})
        [(slider, note, error)] = self.bright(output)
        self.assertEqual((slider, error), ("false 1", "-"))
        self.assertIn(note, self.texts("display.brightness_read_error"))
        self.assertNotIn(note, self.texts("display.brightness_unsupported"))

    def test_a_refused_write_shows_the_error_and_restores_the_reading(self):
        _, output = self.run_panel(
            [], ["idle", "lit", "slide:25", "writes:1", "wait:5", "bright", "close"],
            extra={"brightness": [self.LAPTOP], "brightness_error": "display.error_brightness_denied"})
        [(slider, note, error)] = self.bright(output)
        self.assertEqual((slider, note), ("true 40", "-"))
        self.assertIn(error, self.texts("display.error_brightness_denied"))
        # Tras el fallo se lee otra vez lo que el monitor tiene de verdad.
        self.assertEqual(self.brightness_reads, 2)

    def test_a_brightness_error_shows_only_under_the_monitor_it_belongs_to(self):
        external = {"name": "HDMI-A-1", "kind": "ddc", "state": "ok", "percent": 70, "ref": "5"}
        _, output = self.run_panel(
            [], ["idle", "lit", "slide:25", "writes:1", "wait:5", "errors",
                 "choose:1", "errors", "choose:0", "errors", "close"],
            extra={"brightness": [self.LAPTOP, external], "brightness_error": "display.error_brightness_denied"})
        # El panel solo enseña los ajustes del monitor elegido: un control de brillo cada vez.
        affected, other, back = [json.loads(line) for line in self.logged(output, "DISPLAY_BRIGHT_ERRORS")]
        self.assertEqual((affected["sliders"], other["sliders"], back["sliders"]), (1, 1, 1))
        # El fallo del portátil sale bajo el portátil, no bajo el otro monitor, y vuelve al elegirlo de nuevo.
        [error] = affected["errors"]
        self.assertIn(error, self.texts("display.error_brightness_denied"))
        self.assertEqual(other["errors"], [])
        self.assertEqual(back["errors"], [error])

    def test_a_failed_brightness_read_is_not_blamed_on_the_monitors(self):
        _, output = self.run_panel(
            [], ["idle", "wait:25", "choose:1", "bright", "close"],
            extra={"brightness": [self.LAPTOP], "brightness_read_error": True})
        self.assertEqual(self.brightness_reads, 1)
        [(slider, note, error)] = self.bright(output)
        self.assertEqual((slider, error), ("false 1", "-"))
        self.assertIn(note, self.texts("display.brightness_read_error"))
        self.assertNotIn(note, self.texts("display.brightness_unsupported"))

    def test_the_brightness_read_error_is_in_both_languages(self):
        for lang in ("es", "en"):
            catalog = json.loads((ROOT / "i18n" / f"{lang}.json").read_text(encoding="utf-8"))
            self.assertTrue(catalog["display.brightness_read_error"].strip(), lang)
        panel = (MODULE_DIR / "Panel.qml").read_text()
        self.assertIn("display.brightness_read_error", panel)

    def announce(self, kind, change, update, until, extra=None):
        """Con el panel ya en reposo, cambia el estado y anuncia un evento.

        Devuelve la salida del shell y las lecturas hechas antes del evento.
        """
        earlier = []

        def react(root, emit):
            deadline = time.monotonic() + 10
            while not (root / "ready").exists() and time.monotonic() < deadline:
                time.sleep(0.02)
            earlier.append(len((root / "reads.log").read_text().splitlines()))
            with (root / "lock").open("a") as lock:
                lock_within(lock, timeout=10)
                state = json.loads((root / "state.json").read_text())
                update(state)
                (root / "state.json").write_text(json.dumps(state))
            emit(kind, {"change": change})

        steps = ["idle", "wait:25", "ready", until, "wait:25", "report", "close"]
        writes, output = self.run_panel([], steps, react=react, extra=extra)
        self.assertEqual(writes, [])
        return output, earlier

    def test_output_and_input_events_refresh_the_open_panel(self):
        added = {"name": "DP-2", "make": "", "model": "", "active": False, "scale": None,
                 "mode": "", "modes": []}
        for kind, change in ((IPC_EVENT_OUTPUT, "unspecified"), (IPC_EVENT_INPUT, "added")):
            with self.subTest(change=change):
                output, earlier = self.announce(
                    kind, change, lambda state: state["outputs"].append(added), "outputs:3")
                self.assertEqual((earlier, self.reads), ([1], 2), self.requests)
                self.assertIn("DISPLAY_CHANGES 1\n", output)
                self.assertNotIn("Unable to assign", output)

    def test_event_without_output_changes_keeps_the_rows(self):
        keyboard = {"layouts": ["Spanish", "German"], "active": "German", "index": 1}
        output, earlier = self.announce(
            IPC_EVENT_INPUT, "xkb_layout", lambda state: state.update(keyboard=keyboard), "reads:2")
        self.assertEqual((earlier, self.reads), ([1], 2), self.requests)
        # Reasignar `outputs` recrearía las filas y quitaría el foco.
        self.assertIn("DISPLAY_CHANGES 0\n", output)

    def test_the_keyboard_panel_shows_the_layout_and_switches_it(self):
        def switch(root, emit):
            deadline = time.monotonic() + 15
            while "layout-next" not in (root / "writes.log").read_text() and time.monotonic() < deadline:
                time.sleep(0.02)
            with (root / "lock").open("a") as lock:
                lock_within(lock, timeout=10)
                state = json.loads((root / "state.json").read_text())
                state["keyboard"] = {"layouts": ["Spanish", "German"], "active": "German", "index": 1}
                (root / "state.json").write_text(json.dumps(state))
            emit(IPC_EVENT_INPUT, {"change": "xkb_layout"})

        keyboard = {"layouts": ["Spanish", "German"], "active": "Spanish", "index": 0}
        panel = {"Panel.qml": (KEYBOARD_DIR / "Panel.qml").read_text(encoding="utf-8")}
        writes, output = self.run_panel([], [], react=switch, driver=KEYBOARD_DRIVER, files=panel,
                                        extra={"keyboard": keyboard})
        self.assertEqual(writes, [["layout-next"]])
        self.assertIn("KEYBOARD_ACTIVE Spanish", output)
        self.assertIn("KEYBOARD_ACTIVE German", output)

    def test_widget_reads_nothing_and_shows_only_valid_layout_announcements(self):
        events = (
            ("xkb_layout", {}),
            ("xkb_layout", {"xkb_active_layout_name": 42}),
            ("xkb_keymap", {"xkb_active_layout_name": ["Listed"]}),
            ("added", {"xkb_active_layout_name": "Added"}),
            ("libinput_config", {"xkb_active_layout_name": "Libinput"}),
            ("xkb_layout", {"xkb_active_layout_name": "L" * 100}),
            ("xkb_layout", {"xkb_active_layout_name": "Spanish"}),
            # Al cambiar el mapa de teclado Sway anuncia solo `xkb_keymap`.
            ("xkb_keymap", {"xkb_active_layout_name": "Ger\u202eman"}),
        )

        def switch(root, emit):
            # Margen para que una lectura al cargar, que no debe existir, quede registrada.
            time.sleep(1.5)
            for change, keyboard in events:
                emit(IPC_EVENT_INPUT, {"change": change, "input": {"type": "keyboard", **keyboard}})
                time.sleep(0.05)

        # El widget del teclado, puesto en la carpeta del caso.
        widget = {"Widget.qml": (KEYBOARD_DIR / "Widget.qml").read_text(encoding="utf-8")}
        writes, output = self.run_panel([], [], react=switch, driver=WIDGET_DRIVER, view="Widget.qml",
                                        files=widget)
        self.assertEqual((writes, self.reads), ([], 0))
        self.assertIn("input", self.subscriptions)
        tooltips = [line.split("DISPLAY_TOOLTIP ", 1)[1] for line in output.splitlines()
                    if "DISPLAY_TOOLTIP " in line]
        self.assertEqual(len(tooltips), 3, tooltips)
        self.assertIn("L" * 80, tooltips[0])
        self.assertNotIn("L" * 81, tooltips[0])
        self.assertIn("Spanish", tooltips[1])
        self.assertIn("German", tooltips[2])

    def test_closing_restores_only_unconfirmed_modes(self):
        # nombre: (guion del CLI, pasos antes de cerrar, escrituras, restauraciones al cerrar)
        cases = {
            "first change in progress": (["hang"], ["idle", "change:0", "writes:1"], [self.A], [self.BACK_A]),
            "countdown": ([], self.CHANGE, [self.A], [self.BACK_A]),
            "kept": ([], self.CHANGE + ["keep", "idle"], [self.A, self.SAVE], []),
            "mid revert": (["ok", "hang"], self.CHANGE + ["revert", "writes:2"],
                           [self.A, self.BACK_A], [self.BACK_A]),
            "revert succeeded": ([], self.FAILED_REVERT, [self.A, self.BACK_A], []),
            "revert failed": (["ok", "fail"], self.FAILED_REVERT, [self.A, self.BACK_A], [self.BACK_A]),
            "revert killed": (["ok", "kill"], self.FAILED_REVERT, [self.A, self.BACK_A], [self.BACK_A]),
            # El CLI ya ha repuesto lo anterior: cerrar no puede pisar lo que cambie después desde fuera.
            "change failed": (["fail"], ["idle", "change:0", "idle"], [self.A], []),
            "change failed without restore": (
                ["unrestored"], ["idle", "change:0", "idle"], [self.A], [self.BACK_A]),
            "change killed": (["kill"], ["idle", "change:0", "idle"], [self.A], [self.BACK_A]),
            "retry failed": (
                ["ok", "fail", "fail"], self.FAILED_REVERT + self.RETRY,
                [self.A, self.BACK_A, self.BACK_A], [self.BACK_A]),
            "change kept after a retry": (
                ["ok", "fail"], self.FAILED_REVERT + self.RETRY + ["change:0", "confirm", "keep", "idle"],
                [self.A, self.BACK_A, self.BACK_A, self.A, self.SAVE], []),
        }
        self.check_table(cases)

    def test_layout_changes_are_saved_only_after_confirming(self):
        cases = {
            "change in progress": (["hang"], ["idle", "rotate:0", "writes:1"], [self.ROTATE], [self.LAYOUT_BACK]),
            "countdown": ([], self.TURN, [self.ROTATE], [self.LAYOUT_BACK]),
            "position countdown": ([], ["idle", "place:0", "confirm"], [self.PLACE], [self.LAYOUT_BACK]),
            "kept": ([], self.TURN + ["keep", "idle"], [self.ROTATE, self.SAVE], []),
            "position kept": ([], ["idle", "place:0", "confirm", "keep", "idle"], [self.PLACE, self.SAVE], []),
            "reverted": ([], self.TURN + ["revert", "idle"], [self.ROTATE, self.LAYOUT_BACK], []),
            "revert failed": (["ok", "fail"], self.TURN + ["revert", "idle"],
                              [self.ROTATE, self.LAYOUT_BACK], [self.LAYOUT_BACK]),
            "change failed": (["fail"], ["idle", "rotate:0", "idle"], [self.ROTATE], []),
            "change failed without restore": (
                ["unrestored"], ["idle", "rotate:0", "idle"], [self.ROTATE], [self.LAYOUT_BACK]),
            # Cerrar mata el guardado en marcha: se relanza separado.
            "closed while saving": (["ok", "hang"], self.TURN + ["keep", "writes:2"],
                                    [self.ROTATE, self.SAVE], [self.SAVE]),
        }
        self.check_table(cases)

    def test_only_the_retry_is_offered_while_a_change_is_not_undone(self):
        steps = self.FAILED_REVERT + ["offered", "change:1", "scale", "rotate:1", "place:0", "keep",
                                      *self.RETRY, "offered"]
        output = self.check_writes(["ok", "fail"], steps, [self.A, self.BACK_A, self.BACK_A], [])
        self.assertEqual([line.split("DISPLAY_OFFERED ", 1)[1] for line in output.splitlines()
                          if "DISPLAY_OFFERED " in line], ["true false", "false true"])

    def logged(self, output, label):
        return [line.split(label + " ", 1)[1] for line in output.splitlines() if label + " " in line]

    # La orden, la lectura que la sigue (y falla) y margen; con la lectura sin hacer no hay «idle».
    UNREAD: ClassVar[list[str]] = ["idle", "change:1", "writes:1", "wait:25"]

    def test_a_failed_read_after_a_failed_restore_offers_to_read_again_and_keeps_what_was_confirmed(self):
        # Lo leído es de antes de la orden: ni se ofrece otro cambio ni se olvida lo confirmado.
        steps = self.UNREAD + ["offered", "scale", "rotate:0", "place:0", "wait:10", "offered"]
        output = self.check_writes(["unrestored:blind"], steps, [self.B], [self.BACK_B])
        self.assertEqual(self.logged(output, "DISPLAY_OFFERED"), ["true false", "true false"])

    def test_reading_again_after_a_failed_restore_offers_to_undo_it(self):
        steps = self.UNREAD + ["retry", "idle", "offered", *self.RETRY, "offered"]
        output = self.check_writes(["unrestored:blind"], steps, [self.B, self.BACK_B], [])
        self.assertEqual(self.logged(output, "DISPLAY_OFFERED"), ["true false", "false true"])

    def test_a_change_that_could_not_be_read_back_is_kept_only_once_read(self):
        # Con la pregunta abierta no hay «idle»: «confirm» espera a que la lectura valga.
        steps = ["idle", "scale", "writes:1", "wait:25", "keepable", "retry", "confirm", "keepable",
                 "keep", "idle"]
        output = self.check_writes(["ok:blind"], steps, [self.SCALE, self.SAVE], [])
        self.assertEqual(self.logged(output, "DISPLAY_KEEPABLE"), ["false", "true"])

    def unplug_and_plug_again(self, writes_before_plugging, again=False, returns=None, then=None,
                              without_first=False):
        """Desconecta HDMI-A-1 tras «ready» y lo devuelve, como estaba, tras esas escrituras.

        Con `again`, tras un segundo «ready» lo vuelve a desconectar. `returns` cambia lo que trae al
        volver y `then`, tras un segundo «ready», lo que tiene ya conectado; con `without_first`,
        además, eDP-1 se desconecta a la vez.
        """
        def react(root, emit):
            def wait(condition):
                deadline = time.monotonic() + 10
                while not condition() and time.monotonic() < deadline:
                    time.sleep(0.02)

            def edit(change):
                with (root / "lock").open("a") as lock:
                    lock_within(lock, timeout=10)
                    state = json.loads((root / "state.json").read_text())
                    change(state["outputs"])
                    (root / "state.json").write_text(json.dumps(state))
                emit(IPC_EVENT_OUTPUT, {"change": "unspecified"})

            removed = []
            wait((root / "ready").exists)
            (root / "ready").unlink(missing_ok=True)
            edit(lambda outputs: removed.append(outputs.pop()))
            if writes_before_plugging is not None:
                wait(lambda: len((root / "writes.log").read_text().splitlines()) >= writes_before_plugging)
                removed[0].update(returns or {})
                edit(lambda outputs: outputs.extend(removed))
            if again:
                wait((root / "ready").exists)
                edit(lambda outputs: outputs.pop())
            if then is not None:
                wait((root / "ready").exists)
                def later(outputs):
                    outputs[-1].update(then)
                    if without_first:
                        del outputs[0]

                edit(later)
        return react

    def change_after_each_ready(self, *changes):
        """Aplica a las pantallas un cambio de `changes` tras cada «ready»."""
        def react(root, emit):
            for change in changes:
                deadline = time.monotonic() + 10
                while not (root / "ready").exists() and time.monotonic() < deadline:
                    time.sleep(0.02)
                (root / "ready").unlink(missing_ok=True)
                with (root / "lock").open("a") as lock:
                    lock_within(lock, timeout=10)
                    state = json.loads((root / "state.json").read_text())
                    change(state["outputs"])
                    (root / "state.json").write_text(json.dumps(state))
                emit(IPC_EVENT_OUTPUT, {"change": "unspecified"})
        return react

    def test_an_output_returning_while_another_holds_the_save_is_restored_at_once(self):
        # HDMI-A-1 se desconecta girada; DP-1 pierde su modo y retiene el guardado de eDP-1. La que
        # vuelve se recoloca entonces: cuando DP-1 recupera el modo ya no se sabría de ella.
        third = {"name": "DP-1", "make": "", "model": "", "serial": "", "active": True, "scale": 1,
                 "exact_scale": 1, "mode": "c1", "modes": ["c1", "c2"], "x": 3840, "y": 0, "width": 1920,
                 "height": 1080, "transform": "normal"}
        removed = []
        react = self.change_after_each_ready(
            lambda outputs: removed.append(outputs.pop()),
            lambda outputs: outputs.append(third),
            lambda outputs: outputs[1].update(modes=["c2"]),
            lambda outputs: outputs.append(dict(removed[0], transform="normal")),
            lambda outputs: outputs[1].update(modes=["c1", "c2"]))
        steps = ["idle", "rotate:1", "confirm", "ready", "gone:1", "expire", "writes:2", "idle",
                 "ready", "outputs:2", "idle", "change:1", "confirm", "ready", "modes:1", "revert", "writes:4",
                 "idle", "scale", "writes:5", "confirm", "keep", "idle",
                 "ready", "outputs:3", "writes:6", "idle", "ready", "writes:8", "idle", "state"]
        edp = {"name": "eDP-1", "x": 0, "y": 0, "transform": "normal"}
        writes = [["rotate", "HDMI-A-1", "90"], applied(edp), ["mode", "DP-1", "c2"],
                  applied(edp, {"name": "DP-1", "x": 3840, "y": 0, "transform": "normal"}), self.SCALE,
                  self.TURN_HDMI_BACK, applied({"name": "DP-1", "mode": "c1"}), self.SAVE]
        output = self.check_writes([], steps, writes, [], react=react)
        self.assertIn("DISPLAY_STATE  []", output)

    def test_an_output_returning_during_the_restore_before_a_save_is_restored_before_saving(self):
        # DP-1 se desconecta girada sin confirmar, igual que HDMI-A-1. Al conservar un cambio de
        # eDP-1 vuelve HDMI-A-1 y se repone antes de guardar; DP-1 vuelve mientras tanto, con la
        # orden en marcha y la lectura sin repasar. El guardado espera a que también ella se reponga.
        third = {"name": "DP-1", "make": "", "model": "", "serial": "", "active": True, "scale": 1,
                 "exact_scale": 1, "mode": "c1", "modes": ["c1", "c2"], "x": 3840, "y": 0, "width": 1920,
                 "height": 1080, "transform": "normal"}

        def react(root, emit):
            def wait(condition):
                deadline = time.monotonic() + 10
                while not condition() and time.monotonic() < deadline:
                    time.sleep(0.02)

            def edit(change):
                with (root / "lock").open("a") as lock:
                    lock_within(lock, timeout=10)
                    state = json.loads((root / "state.json").read_text())
                    change(state["outputs"])
                    (root / "state.json").write_text(json.dumps(state))
                emit(IPC_EVENT_OUTPUT, {"change": "unspecified"})

            removed = []

            def written(count):
                return lambda: len((root / "writes.log").read_text().splitlines()) >= count

            def next_ready():
                wait((root / "ready").exists)
                (root / "ready").unlink(missing_ok=True)

            next_ready()
            edit(lambda outputs: outputs.append(third))
            next_ready()
            edit(lambda outputs: removed.extend([outputs.pop(), outputs.pop()]))
            # Vuelve HDMI-A-1 durante la cuenta atrás de otro cambio; DP-1, con su giro, al reponerla.
            next_ready()
            edit(lambda outputs: outputs.append(removed[1]))
            wait(written(4))
            edit(lambda outputs: outputs.append(removed[0]))

        steps = ["idle", "ready", "outputs:3", "idle", "rotate:2", "confirm", "ready", "gone:1", "expire",
                 "writes:2", "idle", "scale", "writes:3", "confirm", "ready", "outputs:2", "keep",
                 "writes:4", "outputs:3", "go", "writes:6", "idle"]
        edp = {"name": "eDP-1", "x": 0, "y": 0, "transform": "normal"}
        writes = [["rotate", "DP-1", "90"], applied(edp), self.SCALE, self.TURN_HDMI_BACK,
                  applied({"name": "DP-1", "transform": "normal"}), self.SAVE]
        self.check_writes(["ok", "ok", "ok", "gate:ok"], steps, writes, [], react=react)

    def test_a_change_on_a_disconnected_output_is_undone_when_it_returns(self):
        turn = ["rotate", "HDMI-A-1", "90"]
        edp = {"name": "eDP-1", "x": 0, "y": 0, "transform": "normal"}
        hdmi = {"name": "HDMI-A-1", "x": 1920, "y": 0, "transform": "normal"}
        unplugged = ["idle", "rotate:1", "confirm", "ready", "gone:1", "expire"]
        # nombre: (escrituras antes de reconectar, pasos tras expirar, escrituras)
        cases = {
            "returns when idle": (
                2, ["writes:3", "idle", "scale", "confirm", "keep", "idle"],
                [turn, applied(edp), applied(hdmi), self.SCALE, self.SAVE]),
            # Se repone antes de guardar, sin el sitio que la disposición conservada ya no le debe.
            "returns during another countdown": (
                3, ["writes:2", "idle", "scale", "writes:3", "outputs:2", "confirm", "keep", "writes:5", "idle"],
                [turn, applied(edp), self.SCALE, applied({"name": "HDMI-A-1", "transform": "normal"}), self.SAVE]),
        }
        calls = {name: partial(self.check_writes, [], unplugged + steps, writes, [],
                               react=self.unplug_and_plug_again(before))
                 for name, (before, steps, writes) in cases.items()}
        # Su sitio ya no vale: el CLI tiene que recolocarla aunque no haya nada más que reponer.
        before, steps, writes = cases["returns during another countdown"]
        calls["returns already as confirmed"] = partial(
            self.check_writes, [], unplugged + steps, writes, [],
            react=self.unplug_and_plug_again(before, returns={"transform": "normal"}))
        for name, result in self.at_once(calls).items():
            with self.subTest(case=name):
                result()

    # HDMI-A-1 vuelve durante la cuenta atrás de otro cambio: al conservarlo hay que reponerlo
    # antes de guardar. Los pasos llegan hasta esa reposición, incluida.
    RETURNED: ClassVar[list[str]] = [
        "idle", "rotate:1", "confirm", "ready", "gone:1", "expire", "writes:2", "idle", "scale",
        "writes:3", "outputs:2", "confirm", "keep", "writes:4"]
    TURN_HDMI_BACK = applied({"name": "HDMI-A-1", "transform": "normal"})

    def returned_writes(self):
        return [["rotate", "HDMI-A-1", "90"], applied({"name": "eDP-1", "x": 0, "y": 0, "transform": "normal"}),
                self.SCALE, self.TURN_HDMI_BACK]

    # La pantalla vuelve girada, o ya como se confirmó y sin más que hacer que recolocarla.
    RETURNS: ClassVar[dict[str, object]] = {"turned": None, "already as confirmed": {"transform": "normal"}}

    def test_closing_while_restoring_before_a_save_restores_and_saves_in_one_process(self):
        # Separadas, `save` podía adelantarse a la reposición o guardar aunque fallase.
        done = self.at_once({
            name: partial(self.check_writes, ["ok", "ok", "ok", "hang"], self.RETURNED, self.returned_writes(),
                          [["apply-save", self.TURN_HDMI_BACK[1]]],
                          react=self.unplug_and_plug_again(3, returns=returns))
            for name, returns in self.RETURNS.items()})
        for name, result in done.items():
            with self.subTest(returns=name):
                result()

    def test_a_save_blocked_by_a_failed_restore_is_done_once_it_can_be(self):
        # nombre: (resultados tras el fallo, pasos, escrituras, al cerrar, se desconecta otra vez, estado)
        restore = [["apply-save", self.TURN_HDMI_BACK[1]]]
        cases = {
            "retried": ([], ["retry", "writes:6", "idle", "state"], [self.TURN_HDMI_BACK, self.SAVE], [], False,
                        " []"),
            "retry failed": (["fail"], ["retry", "writes:5", "idle", "state", "offered"], [self.TURN_HDMI_BACK],
                             restore, False, "display.error_timeout []"),
            "unplugged": ([], ["ready", "gone:1", "writes:5", "idle", "state"], [self.SAVE], [], True, " []"),
            "closed": ([], [], [], restore, False, None),
            # Otra orden entre medias no olvida lo que falta por reponer.
            "another order": ([], ["next", "writes:5", "idle", "state", "offered"], [["layout-next"]], restore,
                              False, " []"),
            "another order, then retried": (
                [], ["next", "writes:5", "idle", "retry", "writes:7", "idle", "state"],
                [["layout-next"], self.TURN_HDMI_BACK, self.SAVE], [], False, " []"),
        }
        done = self.at_once({
            (name, returned): partial(
                self.check_writes, ["ok", "ok", "ok", "fail", *plan], self.RETURNED + ["idle", "state"] + steps,
                self.returned_writes() + writes, restored,
                react=self.unplug_and_plug_again(3, again, returns=returns))
            for returned, returns in self.RETURNS.items()
            for name, (plan, steps, writes, restored, again, _) in cases.items()})
        for (name, returned), result in done.items():
            with self.subTest(case=name, returns=returned):
                output, state = result(), cases[name][-1]
                states = [line.split("DISPLAY_STATE ", 1)[1] for line in output.splitlines()
                          if "DISPLAY_STATE " in line]
                self.assertEqual(states, ["display.error_unreverted []"] + ([state] if state else []))
                if name in ("retry failed", "another order"):
                    self.assertIn("DISPLAY_OFFERED true false", output)

    # HDMI-A-1 pasa a b2, se desconecta hasta que expira y vuelve durante la cuenta atrás de otro
    # cambio. Los pasos llegan hasta conservar ese otro cambio.
    MODE_CHANGE_UNPLUGGED: ClassVar[list[str]] = [
        "idle", "change:1", "confirm", "ready", "gone:1", "expire", "writes:2", "idle",
        "scale", "writes:3", "outputs:2", "confirm", "keep"]

    def unplugged_mode_writes(self):
        return [self.B, applied({"name": "eDP-1", "x": 0, "y": 0, "transform": "normal"}), self.SCALE]

    def held_lines(self, output):
        return [line.split("DISPLAY_HELD ", 1)[1] for line in output.splitlines() if "DISPLAY_HELD " in line]

    def assert_warns_about_the_mode(self, line):
        self.assertIn("HDMI-A-1", line)
        self.assertIn("b1", line)

    def test_a_mode_that_is_no_longer_announced_is_not_saved_unconfirmed(self):
        # nombre: (pasos tras el aviso, escrituras tras él, cambios de pantallas, se sigue avisando)
        cases = {
            "closed": ([], [], {}, True),
            "another screen kept": (
                ["scale", "writes:5", "confirm", "keep", "idle", "held"],
                [["scale", "eDP-1", "1.5"]], {}, True),
            "that screen kept": (
                ["scale:1", "writes:5", "confirm", "keep", "writes:6", "idle", "held"],
                [["scale", "HDMI-A-1", "1.2"], self.SAVE], {}, False),
            "disconnected": (["ready", "gone:1", "writes:5", "idle", "held"], [self.SAVE], {"again": True}, False),
            "mode announced again": (
                ["ready", "writes:6", "idle", "held"],
                [applied({"name": "HDMI-A-1", "mode": "b1"}), self.SAVE],
                {"then": {"modes": ["b1", "b2"]}}, False),
            "another monitor on the port": (
                ["ready", "writes:5", "idle", "held"], [self.SAVE], {"then": {"serial": "otro"}}, False),
        }
        done = self.at_once({
            name: partial(self.check_writes, [], self.MODE_CHANGE_UNPLUGGED + ["idle", "held"] + steps,
                          self.unplugged_mode_writes() + [self.TURN_HDMI_BACK] + writes, [],
                          react=self.unplug_and_plug_again(3, returns={"modes": ["b2"]}, **changes))
            for name, (steps, writes, changes, _) in cases.items()})
        for name, result in done.items():
            with self.subTest(case=name):
                lines, warned = self.held_lines(result()), cases[name][-1]
                self.assert_warns_about_the_mode(lines[0])
                if warned:
                    self.assert_warns_about_the_mode(lines[-1])
                else:
                    self.assertEqual(lines[-1], "-")

    def test_another_monitor_on_the_same_port_gets_nothing_that_was_owed(self):
        # nombre: lo que trae el otro monitor, ofrezca o no el modo del anterior.
        cases = {
            "offers the old mode": {"serial": "otro", "mode": "b3", "modes": ["b1", "b3"], "transform": "270"},
            "does not offer it": {"make": "otro", "mode": "b3", "modes": ["b3"]},
        }
        calls = {}
        for name, monitor in cases.items():
            calls[name, "during another countdown"] = partial(
                self.check_writes, [], self.MODE_CHANGE_UNPLUGGED + ["writes:4", "idle", "held"],
                self.unplugged_mode_writes() + [self.SAVE], [],
                react=self.unplug_and_plug_again(3, returns=monitor))
            calls[name, "idle"] = partial(
                self.check_writes, [], ["idle", "change:1", "confirm", "ready", "gone:1", "expire", "writes:2",
                                        "outputs:2", "idle", "wait:25", "held"],
                self.unplugged_mode_writes()[:2], [], react=self.unplug_and_plug_again(2, returns=monitor))
        for (name, when), result in self.at_once(calls).items():
            with self.subTest(case=name, when=when):
                self.assertEqual(self.held_lines(result()), ["-"])

    def test_a_monitor_swapped_during_the_countdown_is_not_reverted_to_the_old_one(self):
        self.check_writes(
            [], ["idle", "change:1", "confirm", "ready", "serial:otro", "expire", "writes:2", "idle"],
            self.unplugged_mode_writes()[:2], [], react=self.unplug_and_plug_again(1, returns={"serial": "otro"}))

    def test_another_monitor_on_the_port_closes_its_question_without_saving(self):
        monitor = {"serial": "otro", "mode": "b3", "modes": ["b1", "b3"]}
        edp = applied({"name": "eDP-1", "x": 0, "y": 0, "transform": "normal"})
        turn = ["rotate", "HDMI-A-1", "90"]
        # nombre: (cambio, su orden, respuesta que ya no puede contar)
        cases = {
            "kept": ("change:1", self.B, "keep"),
            "canceled": ("change:1", self.B, "revert"),
            "countdown run out": ("change:1", self.B, "expire"),
            "layout": ("rotate:1", turn, "keep"),
        }
        # Solo se deshace lo de la otra pantalla: ni b1 para el monitor nuevo ni `save`.
        calls = {name: partial(self.check_writes,
                               [], ["idle", step, "confirm", "ready", "serial:otro", "asking", answer, "writes:2",
                                    "wait:40", "idle"],
                               [write, edp], [], react=self.unplug_and_plug_again(1, returns=monitor))
                 for name, (step, write, answer) in cases.items()}
        calls["while the change is still running"] = partial(
            self.check_writes, ["slow"], ["idle", "change:1", "writes:1", "ready", "serial:otro", "wait:40",
                                          "asking", "writes:2", "idle"],
            [self.B, edp], [], react=self.unplug_and_plug_again(1, returns=monitor))
        keyboard = "keyboard on the question"
        calls[keyboard] = partial(
            self.check_writes, [], ["idle", "press:displayScale1.2/1", "confirm", "ready", "serial:otro", "writes:2",
                                    "idle", "wait:5", "focused"],
            [["scale", "HDMI-A-1", "1.2"], edp], [], self.window_driver(),
            react=self.unplug_and_plug_again(1, returns=monitor))
        for name, result in self.at_once(calls).items():
            with self.subTest(case=name):
                if name == keyboard:
                    self.assertRegex(result(), r"DISPLAY_FOCUS \S+ display[\w.]+ true")
                else:
                    self.assertIn('DISPLAY_ASKING false ""', result())

    def replug(self, *changes):
        """Cada «ready» aplica el cambio siguiente al conector HDMI-A-1.

        None lo deja vacío; un dict conecta el primer monitor que se desconectó, con esos campos.
        """
        def react(root, emit):
            original = None
            for change in changes:
                deadline = time.monotonic() + 10
                while not (root / "ready").exists() and time.monotonic() < deadline:
                    time.sleep(0.02)
                (root / "ready").unlink(missing_ok=True)
                with (root / "lock").open("a") as lock:
                    lock_within(lock, timeout=10)
                    state = json.loads((root / "state.json").read_text())
                    outputs = state["outputs"]
                    if len(outputs) > 1:
                        unplugged = outputs.pop()
                        original = original or unplugged
                    if change is not None:
                        outputs.append({**original, **change})
                    (root / "state.json").write_text(json.dumps(state))
                emit(IPC_EVENT_OUTPUT, {"change": "unspecified"})
        return react

    EDP_BACK = applied({"name": "eDP-1", "x": 0, "y": 0, "transform": "normal"})
    HDMI_BACK = applied({"name": "HDMI-A-1", "x": 1920, "y": 0, "transform": "normal", "mode": "b1"})
    OTHER: ClassVar[dict[str, str]] = {"serial": "otro"}

    def test_the_original_back_before_the_order_ends_is_still_undone(self):
        # Otro monitor pasa por el conector con la orden en marcha: no se pregunta y se deshace.
        output = self.check_writes(
            ["gate:ok"], ["idle", "change:1", "writes:1", "ready", "serial:otro", "ready", "serial:",
                          "wait:10", "go", "writes:2", "idle", "asking"],
            [self.B, self.BACK_B], [], react=self.replug(self.OTHER, {}))
        self.assertIn('DISPLAY_ASKING false ""', output)

    def test_the_original_back_after_the_order_to_an_empty_port_is_still_undone(self):
        output = self.check_writes(
            ["gate:ok"], ["idle", "change:1", "writes:1", "ready", "serial:otro", "ready", "gone:1",
                          "wait:10", "go", "writes:2", "idle", "asking", "ready", "serial:", "writes:3", "idle"],
            [self.B, self.EDP_BACK, self.HDMI_BACK], [], react=self.replug(self.OTHER, None, {}))
        self.assertIn('DISPLAY_ASKING false ""', output)

    def test_what_is_owed_survives_another_monitor_passing_through_the_port(self):
        # nombre: (pasos tras el cambio, cambios del conector)
        cases = {
            "during the countdown": (
                ["confirm", "ready", "serial:otro", "writes:2", "idle", "ready", "serial:"],
                (self.OTHER, {})),
            "while idle": (
                ["confirm", "ready", "gone:1", "expire", "writes:2", "idle", "ready", "serial:otro", "wait:10",
                 "ready", "gone:1", "ready", "serial:"],
                (None, self.OTHER, None, {})),
        }
        done = self.at_once({
            name: partial(self.check_writes, [], ["idle", "change:1", *steps, "writes:3", "idle"],
                          [self.B, self.EDP_BACK, self.HDMI_BACK], [], react=self.replug(*changes))
            for name, (steps, changes) in cases.items()})
        for name, result in done.items():
            with self.subTest(case=name):
                result()

    def test_a_monitor_swapped_while_undoing_keeps_what_is_owed(self):
        # La orden de deshacer acaba bien con otro monitor en el conector: no consta que el
        # anterior la haya recibido.
        self.check_writes(
            ["ok", "gate:ok"], ["idle", "change:1", "confirm", "revert", "writes:2", "ready", "serial:otro",
                                "wait:10", "go", "idle", "ready", "gone:1", "ready", "serial:", "writes:3",
                                "idle"],
            [self.B, self.BACK_B, self.HDMI_BACK], [], react=self.replug(self.OTHER, None, {"mode": "b2"}))

    def test_a_failed_order_with_a_swapped_monitor_forgets_nothing(self):
        swapped = ["idle", "change:1", "writes:1", "ready", "serial:otro"]
        # El anterior ha vuelto sin su modo confirmado: se ofrece reintentar.
        calls = {(plan, "the monitor is back"): partial(
            self.check_writes, [plan], swapped + ["ready", "serial:", "wait:10", "go", "idle", "offered"],
            [self.B], [self.BACK_B], react=self.replug(self.OTHER, mode))
            for plan, mode in (("gate:fail", {"mode": "b2"}), ("gate:unrestored", {}))}
        later = ("gate:unrestored", "the monitor returns later")
        calls[later] = partial(
            self.check_writes, ["gate:unrestored"],
            swapped + ["wait:10", "go", "idle", "ready", "serial:", "writes:2", "idle"],
            [self.B, self.BACK_B], [], react=self.replug(self.OTHER, {}))
        for case, result in self.at_once(calls).items():
            with self.subTest(plan=case[0], when=case[1]):
                output = result()
                if case != later:
                    self.assertIn("DISPLAY_OFFERED true false", output)

    def test_a_disconnection_not_yet_reviewed_is_not_overwritten_by_the_next_order(self):
        failed = ["idle", "change:1", "confirm", "revert", "idle", "drop"]
        kept = applied({"name": "HDMI-A-1", "transform": "normal", "mode": "b1"})
        # nombre: (pasos, escrituras tras el fallo)
        cases = {
            "keyboard layout": (["next", "writes:4", "idle"], [["layout-next"], self.HDMI_BACK]),
            "scale": (["scale", "writes:3", "confirm", "keep", "writes:5", "idle"],
                      [self.SCALE, kept, self.SAVE]),
            "rotation": (["rotate:0", "writes:3", "confirm", "keep", "writes:5", "idle"],
                         [self.ROTATE, kept, self.SAVE]),
        }
        self.check_table({name: (["ok", "fail"], failed + steps, [self.B, self.BACK_B, *writes], [])
                          for name, (steps, writes) in cases.items()})

    def test_what_was_owed_wins_over_what_a_returned_screen_shows(self):
        # La pantalla vuelve y empieza otro cambio antes de repasar lo pendiente; si se va otra
        # vez, sigue valiendo lo que se le debía y no lo que mostraba.
        steps = ["idle", "rotate:1", "confirm", "remember", "ready", "gone:1", "expire", "writes:2", "idle",
                 "show", "scale", "writes:3", "confirm", "revert", "writes:4", "idle", "ready", "serial:",
                 "writes:5", "idle"]
        writes = [["rotate", "HDMI-A-1", "90"], self.EDP_BACK, self.SCALE,
                  applied({"name": "eDP-1", "x": 0, "y": 0, "transform": "normal", "scale": 1}),
                  applied({"name": "HDMI-A-1", "x": 1920, "y": 0, "transform": "normal"})]
        self.check_writes([], steps, writes, [], react=self.replug(None, {}))

    def test_closing_a_question_does_not_jump_back_to_a_warning_already_shown(self):
        driver = DRIVER.replace("height: 600", "height: 200")
        self.assertNotEqual(driver, DRIVER)
        kept = ["scale", "eDP-1", "1.5"]
        done = self.at_once({
            answer: partial(
                self.check_writes, [], self.MODE_CHANGE_UNPLUGGED[:-1] + [
                    "scrolled:keep", "idle", "scale", "writes:5", "confirm",
                    "scrolled:" + answer, "wait:25", "idle", "offset"],
                self.unplugged_mode_writes() + [self.TURN_HDMI_BACK, kept, *extra], [], driver,
                react=self.unplug_and_plug_again(3, returns={"modes": ["b2"]}))
            for answer, extra in (("keep", []), ("revert", [back({"scale": 1.2}, {})]))})
        for answer, result in done.items():
            with self.subTest(answer=answer):
                lines = [line.split("DISPLAY_SCROLL ", 1)[1] for line in result().splitlines()
                         if "DISPLAY_SCROLL " in line]
                # El aviso nuevo sí sube la vista; el ya mostrado, no.
                self.assertEqual(lines, ["0", "20", "20"])

    def test_a_waiting_save_is_done_when_undoing_leaves_nothing_to_restore(self):
        # La deuda que retenía el guardado desaparece durante la cuenta atrás de eDP-1, que además
        # se desconecta: no hay orden de reposición que lance la lectura.
        # «written» va antes de cerrar: al cerrar el panel el guardado pendiente se haría de todos modos.
        done = self.at_once({
            answer: partial(
                self.check_writes, [], self.MODE_CHANGE_UNPLUGGED + [
                    "idle", "scale", "writes:5", "confirm", "ready", "gone:1", "wait:5",
                    answer, "wait:40", "written"],
                self.unplugged_mode_writes() + [self.TURN_HDMI_BACK, ["scale", "eDP-1", "1.5"], self.SAVE],
                [], react=self.unplug_and_plug_again(3, returns={"modes": ["b2"]},
                                                     then={"serial": "otro"}, without_first=True))
            for answer in ("revert", "expire")})
        for answer, result in done.items():
            with self.subTest(answer=answer):
                self.assertIn("DISPLAY_WRITTEN 6\n", result())

    def test_keeping_the_screen_that_was_warned_about_does_not_move_the_view(self):
        driver = DRIVER.replace("height: 600", "height: 200")
        self.assertNotEqual(driver, DRIVER)
        output = self.check_writes(
            [], self.MODE_CHANGE_UNPLUGGED + ["idle", "scale:1", "writes:5", "confirm", "scrolled:keep",
                                              "writes:6", "idle"],
            self.unplugged_mode_writes() + [self.TURN_HDMI_BACK, ["scale", "HDMI-A-1", "1.2"], self.SAVE],
            [], driver,
            react=self.unplug_and_plug_again(3, returns={"modes": ["b2"]}))
        self.assertIn("DISPLAY_SCROLL 20", output)

    def test_the_question_does_not_offer_to_save_while_another_screen_holds_it_back(self):
        # nombre: (cambio tras el aviso, pregunta)
        cases = {
            "scale": ("scale", "display.scale_keep_unsaved"),
            "mode": ("change:0", "display.mode_keep_unsaved"),
            "layout": ("rotate:0", "display.layout_keep_unsaved"),
            "the held screen": ("scale:1", "display.scale_keep"),
        }
        catalogs = [json.loads((ROOT / f"i18n/{lang}.json").read_text()) for lang in ("es", "en")]
        done = self.at_once({
            name: partial(self.run_panel, [],
                          self.MODE_CHANGE_UNPLUGGED + ["idle", step, "writes:5", "confirm", "question", "close"],
                          react=self.unplug_and_plug_again(3, returns={"modes": ["b2"]}))
            for name, (step, _) in cases.items()})
        for name, result in done.items():
            with self.subTest(case=name):
                (_, output), key = result(), cases[name][1]
                [question] = [line.split("DISPLAY_QUESTION ", 1)[1] for line in output.splitlines()
                              if "DISPLAY_QUESTION " in line]
                # Cualquier valor en los huecos: los segundos dependen del momento.
                texts = [".+".join(map(re.escape, re.split(r"\{\w+\}", catalog[key]))) for catalog in catalogs]
                self.assertRegex(question, "(?:" + "|".join(texts) + ")")

    def test_a_save_waiting_for_a_mode_that_disappears_stays_unsaved(self):
        # La reposición falla y la pantalla deja de anunciar el modo: ni queda bloqueado en
        # reintentar ni se guarda. Al cerrar se reintenta solo lo que aún se puede, sin guardar.
        restore = applied({"name": "HDMI-A-1", "transform": "normal", "mode": "b1"})
        output = self.check_writes(
            ["ok", "ok", "ok", "fail"],
            self.MODE_CHANGE_UNPLUGGED + ["writes:4", "idle", "held", "ready", "wait:25", "held", "offered"],
            self.unplugged_mode_writes() + [restore], [self.TURN_HDMI_BACK],
            react=self.unplug_and_plug_again(3, then={"modes": ["b2"]}))
        lines = self.held_lines(output)
        self.assertEqual(lines[0], "-")
        self.assert_warns_about_the_mode(lines[-1])
        self.assertIn("DISPLAY_OFFERED false true", output)

    def test_disconnecting_the_focused_output_keeps_the_keyboard_in_the_panel(self):
        scale = ["scale", "HDMI-A-1", "1.2"]
        edp = applied({"name": "eDP-1", "x": 0, "y": 0, "transform": "normal"})
        cases = {
            "row": (["focus:displayScale1.2/1"], [], []),
            "question": (["press:displayScale1.2/1", "confirm"], [scale], [edp]),
        }
        done = self.at_once({
            name: partial(self.check_writes, [], ["idle", *steps, "wait:5", "ready", "gone:1", "wait:5", "focused"],
                          writes, restored, self.window_driver(), react=self.unplug_and_plug_again(None))
            for name, (steps, writes, restored) in cases.items()})
        for name, result in done.items():
            with self.subTest(case=name):
                # El teclado pasa al primer control del monitor que queda.
                self.assertIn("DISPLAY_FOCUS eDP-1 displayPower true", result())

    def test_disconnecting_a_screen_hides_the_canvas_and_the_choosers_without_losing_the_keyboard(self):
        # Con una sola pantalla se ocultan el lienzo, el botón de identificar y los de elegir monitor:
        # si uno tenía el teclado, pasa al primer control del monitor en vez de salirse del panel.
        done = self.at_once({
            control: partial(self.check_writes, [], ["idle", f"focus:{control}/0", "wait:5", "ready", "gone:1",
                                                     "wait:5", "focused"],
                             [], [], self.window_driver(), react=self.unplug_and_plug_again(None))
            for control in ("displayCanvas", "displayIdentify", "displayChoose")})
        for control, result in done.items():
            with self.subTest(control=control):
                self.assertIn("DISPLAY_FOCUS eDP-1 displayPower true", result())

    def test_a_screen_changing_keeps_the_keyboard_on_the_monitor_button_of_that_screen(self):
        # Al releer se recrean los botones de elegir monitor: el teclado vuelve al de la misma pantalla.
        def react(root, emit):
            deadline = time.monotonic() + 10
            while not (root / "ready").exists() and time.monotonic() < deadline:
                time.sleep(0.02)
            with (root / "lock").open("a") as lock:
                lock_within(lock, timeout=10)
                state = json.loads((root / "state.json").read_text())
                state["outputs"][1]["x"] = 2000
                (root / "state.json").write_text(json.dumps(state))
            emit(IPC_EVENT_OUTPUT, {"change": "unspecified"})

        output = self.check_writes([], ["idle", "focus:displayChoose/0", "wait:5", "ready", "wait:25", "focused"], [], [], self.window_driver(), react=react)
        self.assertIn("DISPLAY_FOCUS eDP-1 displayChoose true", output)

    def test_a_failed_turn_that_changed_nothing_is_forgotten_at_the_next_change(self):
        # Sin esto, cerrar el panel repondría posiciones que Sway pudo recolocar después.
        steps = ["idle", "rotate:0", "idle", "scale", "confirm", "keep", "idle"]
        self.check_writes(["fail"], steps, [self.ROTATE, self.SCALE, self.SAVE], [])

    def test_scale_is_confirmed_reverted_and_saved_like_a_mode(self):
        scaled = ["idle", "scale", "confirm"]
        cases = {
            "change in progress": (["hang"], ["idle", "scale", "writes:1"], [self.SCALE], [self.SCALE_BACK]),
            "countdown": ([], scaled, [self.SCALE], [self.SCALE_BACK]),
            "kept": ([], scaled + ["keep", "idle"], [self.SCALE, self.SAVE], []),
            "reverted": ([], scaled + ["revert", "idle"], [self.SCALE, self.SCALE_BACK], []),
            "revert failed": (["ok", "fail"], scaled + ["revert", "idle"],
                              [self.SCALE, self.SCALE_BACK], [self.SCALE_BACK]),
            "change failed": (["fail"], ["idle", "scale", "idle"], [self.SCALE], []),
            "change failed without restore": (
                ["unrestored"], ["idle", "scale", "idle"], [self.SCALE], [self.SCALE_BACK]),
        }
        self.check_table(cases)

    def test_scale_reverts_when_the_countdown_runs_out(self):
        steps = ["idle", "scale", "confirm", "expire", "writes:2", "idle"]
        self.check_writes([], steps, [self.SCALE, self.SCALE_BACK], [])

    def test_moving_to_a_spot_that_changes_nothing_needs_no_confirmation(self):
        # «idle» no llega con una pregunta pendiente.
        steps = ["idle", "place:0", "idle", "state"]
        output = self.check_writes(["same"], steps, [self.PLACE], [])
        self.assertIn("DISPLAY_STATE  []", output)

    # Una tercera pantalla, a la derecha de las dos de siempre.
    THIRD: ClassVar[list[tuple[str, list[str], int]]] = [("DP-1", ["c1"], 3840)]

    # Estas pruebas usan el panel real, pero no pueden enviar eventos del sistema (el arnés no tiene
    # ventana ni compositor): el guion llama a los manejadores de verdad del lienzo (`key`, y del
    # puntero `take`, `follow` y `finish`, a los que se conectan `Keys.onPressed`, `onPressed`,
    # `onPositionChanged` y `onReleased`) con los puntos del lienzo en píxeles.
    def test_arrow_keys_with_a_switched_off_screen_chosen_move_nothing_and_leave_the_panel_usable(self):
        steps = ["idle", "off:2", "choose:2", "key:Left", "key:Right", "key:Up", "key:Down", "wait:5", "written",
                 # Con una encendida elegida, la misma flecha sí mueve.
                 "choose:1", "key:Down", "confirm", "close"]
        writes, output = self.run_panel([], steps, more=self.THIRD)
        # Cada flecha fue atendida y la apagada siguió elegida, sin error ni orden.
        self.assertEqual(output.count("DISPLAY_KEY true DP-1"), 4, output)
        self.assertIn("DISPLAY_WRITTEN 0", output)
        # Una sola orden: la del monitor encendido; al cerrar con la pregunta abierta se repone.
        self.assertEqual([writes[0][:2], len(writes), writes[1]],
                         [["move", "HDMI-A-1"], 2, ["restore", *self.LAYOUT_BACK[1:]]], writes)

    def test_dragging_with_the_pointer_moves_the_screen_as_one_change_that_can_be_undone(self):
        # El centro de HDMI-A-1 (2880, 540) pasa al (960, 1620): su esquina queda en (0, 1080).
        steps = ["idle", "take:1", "follow:960/1620", "holding", "finish", "holding", "confirm", "expire",
                 "writes:2", "idle", "places"]
        output = self.check_writes([], steps, [["move", "HDMI-A-1", "0", "1080"], self.LAYOUT_BACK], [])
        self.assertLess(output.index("DISPLAY_HOLDING true true"), output.index("DISPLAY_HOLDING false false"))
        self.assertIn("DISPLAY_PLACES eDP-1:0,0 HDMI-A-1:1920,0", output)

    def test_a_canvas_move_leaves_the_layout_from_zero_and_the_cancel_brings_every_screen_back(self):
        # eDP-1 se suelta a la derecha de HDMI-A-1: la disposición, que ya no empieza en 0 0, se
        # desplaza entera dentro de esa misma orden. Al cancelar vuelven las dos, no solo la movida.
        steps = ["idle", "take:0", "follow:4800/540", "finish", "confirm", "places", "expire", "writes:2",
                 "idle", "places"]
        output = self.check_writes([], steps, [self.PLACE, self.LAYOUT_BACK], [])
        moved = "DISPLAY_PLACES eDP-1:1920,0 HDMI-A-1:0,0"
        restored = "DISPLAY_PLACES eDP-1:0,0 HDMI-A-1:1920,0"
        self.assertIn(moved, output)
        self.assertLess(output.index(moved), output.index(restored))

    def test_a_monitor_that_goes_away_or_changes_during_a_drag_is_let_go_without_a_move(self):
        drag = ["idle", "take:1", "follow:960/1620", "holding"]
        cases = {
            "unplugged": drag + ["unplug:1", "holding", "finish", "written", "close"],
            "replaced": drag + ["replace:1", "holding", "finish", "written", "close"],
            "another one unplugged": drag + ["unplug:2", "holding", "finish", "confirm", "close"],
        }
        done = self.at_once({name: partial(self.run_panel, [], steps, more=self.THIRD)
                             for name, steps in cases.items()})
        for name, result in done.items():
            with self.subTest(case=name):
                writes, output = result()
                if name == "another one unplugged":
                    # Se sigue arrastrando la misma pantalla: al soltar se mueve (y al cerrar se repone).
                    self.assertEqual(output.count("DISPLAY_HOLDING true true"), 2, output)
                    self.assertEqual([writes[0][:2], len(writes)], [["move", "HDMI-A-1"], 2], writes)
                    continue
                # Se suelta al cambiar la lectura y al soltar el botón no se ordena nada.
                self.assertEqual(writes, [])
                self.assertLess(output.index("DISPLAY_HOLDING true true"), output.index("DISPLAY_HOLDING false false"))
                self.assertIn("DISPLAY_WRITTEN 0", output)

    def test_a_tall_panel_scrolls_to_the_confirmation(self):
        driver = DRIVER.replace("height: 600", "height: 200")
        self.assertNotEqual(driver, DRIVER)
        steps = ["idle", "scale:1", "confirm", "wait:5", "view"]
        writes = [["scale", "HDMI-A-1", "1.2"]]
        output = self.check_writes([], steps, writes, [back({}, {"scale": 1})], driver)
        self.assertIn("DISPLAY_VIEW true true true", output)

    def test_save_warnings_and_errors_are_shown(self):
        cases = {"warn": ' ["display.warn_user_outputs"]', "fail": "display.error_timeout []"}
        done = self.at_once({
            behaviour: partial(self.check_writes, ["ok", behaviour], self.TURN + ["keep", "idle", "state"],
                               [self.ROTATE, self.SAVE], [])
            for behaviour in cases})
        for behaviour, result in done.items():
            with self.subTest(behaviour=behaviour):
                self.assertIn(f"DISPLAY_STATE {cases[behaviour]}", result())

    # Los controles que cuenta el paso «look», sin el prefijo «display» ni el asterisco.
    LOOKED = ("Canvas", "Identify", "Choose", "Power", "Row", "Angle", "Resolution", "Mode", "Scale", "Vrr",
              "LastOutput", "VrrNote", "Confirm")
    SWITCH_OFF: ClassVar[list[str]] = ["disable", "HDMI-A-1"]
    SWITCH_ON: ClassVar[list[str]] = ["enable", "HDMI-A-1"]
    # Lo que repone un apagado: HDMI-A-1 encendido con lo que tenía; y un encendido: apagado otra vez.
    SWITCH_OFF_BACK = applied(
        {"name": "eDP-1", "x": 0, "y": 0, "transform": "normal"},
        {"name": "HDMI-A-1", "active": True, "x": 1920, "y": 0, "transform": "normal", "mode": "b1", "scale": 1})
    SWITCH_ON_BACK = applied(
        {"name": "eDP-1", "x": 0, "y": 0, "transform": "normal"}, {"name": "HDMI-A-1", "active": False})
    OFF: ClassVar[list[str]] = ["idle", "press:displayPower/1", "confirm"]
    # Un apagado confirmado y guardado, para probar lo que viene después con HDMI-A-1 apagado.
    OFF_KEPT = OFF + ["keep", "idle"]
    VRR_ON: ClassVar[list[str]] = ["vrr", "eDP-1", "on"]
    VRR_BACK = back({"vrr": False}, {})
    ASKS_VRR: ClassVar[list[str]] = ["idle", "press:displayVrr/0"]
    # HDMI-A-1 con resoluciones y frecuencias de verdad.
    RATES: ClassVar[dict[str, dict[str, object]]] = {
        "HDMI-A-1": {"mode": "1920x1080@60Hz", "modes": ["1920x1080@60Hz", "1920x1080@50Hz", "1280x720@60Hz"]}}

    def looks(self, output):
        """Lo que cuenta cada «look»: {control: cuántos se ven}."""
        return [{name.removeprefix("display").rstrip("*"): int(count)
                 for name, count in (item.split("=") for item in line.split())}
                for line in self.logged(output, "DISPLAY_LOOK")]

    def look(self, **counts):
        return {name: counts.get(name, 0) for name in self.LOOKED}

    def test_one_view_shows_the_screen_and_opens_one_list_of_options_at_a_time(self):
        scale = "can:displayScale1.2"
        steps = ["idle", "look", "can:displayPower", "can:displayVrr", scale, "open:displayScale", scale,
                 "open:displayAngle", scale, "can:displayAngle90"]
        output = self.check_writes([], steps, [], [])
        self.assertEqual(self.looks(output), [self.look(Canvas=1, Identify=1, Choose=2, Power=1, Row=3, Angle=4,
                                                        Resolution=3, Scale=4, Vrr=1, VrrNote=1)])
        # Sin que la pantalla diga cómo tiene la sincronización adaptable, no se ofrece. Las opciones solo
        # se ven con su fila desplegada, y al desplegar otra se pliega la anterior.
        self.assertEqual(self.logged(output, "DISPLAY_CAN"),
                         ["displayPower true", "displayVrr false", "displayScale1.2 none", "displayScale1.2 true",
                          "displayScale1.2 none", "displayAngle90 true"])

    def test_a_screen_reader_opens_and_closes_a_row_and_hears_whether_it_is_open(self):
        row, can = "displayRowScale", "can:displayScale1.2"
        steps = ["idle", f"spoken:{row}", f"activate:{row}", f"spoken:{row}", can,
                 f"activate:{row}", f"spoken:{row}", can]
        output = self.check_writes([], steps, [], [])
        states = {json.loads((ROOT / "i18n" / f"{language}.json").read_text(encoding="utf-8"))
                  [f"display.list_{state}"]: state
                  for language in ("es", "en") for state in ("collapsed", "expanded")}
        self.assertEqual([states.get(spoken) for spoken in self.logged(output, "DISPLAY_SPOKEN")],
                         ["collapsed", "expanded", "collapsed"])
        self.assertEqual(self.logged(output, "DISPLAY_CAN"), ["displayScale1.2 true", "displayScale1.2 none"])

    def test_a_switched_off_screen_chosen_offers_only_to_switch_it_on(self):
        steps = self.OFF_KEPT + ["look", "can:displayPower"]
        output = self.check_writes([], steps, [self.SWITCH_OFF, self.SAVE], [])
        self.assertEqual(self.looks(output), [self.look(Identify=1, Choose=2, Power=1)])
        self.assertEqual(self.logged(output, "DISPLAY_CAN"), ["displayPower true"])
        self.assertNotIn("TypeError", output)

    def test_switching_a_screen_off_or_on_has_a_countdown_that_can_be_undone(self):
        again = self.OFF_KEPT + ["press:displayPower/1", "confirm"]
        # nombre: (guion del CLI, pasos, escrituras, reposiciones al cerrar)
        cases = {
            "off, countdown": ([], self.OFF, [self.SWITCH_OFF], [self.SWITCH_OFF_BACK]),
            "off, countdown ran out": ([], self.OFF + ["expire", "writes:2", "idle"],
                                       [self.SWITCH_OFF, self.SWITCH_OFF_BACK], []),
            "off, canceled": ([], self.OFF + ["revert", "idle"], [self.SWITCH_OFF, self.SWITCH_OFF_BACK], []),
            "off, kept": ([], self.OFF_KEPT, [self.SWITCH_OFF, self.SAVE], []),
            "off, failed": (["fail"], ["idle", "press:displayPower/1", "idle"], [self.SWITCH_OFF], []),
            "off, cancel failed": (["ok", "fail"], self.OFF + ["revert", "idle"],
                                   [self.SWITCH_OFF, self.SWITCH_OFF_BACK], [self.SWITCH_OFF_BACK]),
            "on, countdown": ([], again, [self.SWITCH_OFF, self.SAVE, self.SWITCH_ON], [self.SWITCH_ON_BACK]),
            "on, countdown ran out": ([], again + ["expire", "writes:4", "idle"],
                                      [self.SWITCH_OFF, self.SAVE, self.SWITCH_ON, self.SWITCH_ON_BACK], []),
            "on, kept": ([], again + ["keep", "idle"],
                         [self.SWITCH_OFF, self.SAVE, self.SWITCH_ON, self.SAVE], []),
        }
        self.check_table(cases)

    def test_the_last_lit_screen_is_never_switched_off_from_the_panel(self):
        steps = self.OFF_KEPT + ["press:displayPower/0", "wait:5", "written", "look", "can:displayPower"]
        output = self.check_writes([], steps, [self.SWITCH_OFF, self.SAVE], [])
        # Sin orden, y con el botón sin poder pulsarse y su razón a la vista.
        self.assertIn("DISPLAY_WRITTEN 2", output)
        self.assertEqual(self.looks(output), [self.look(Identify=1, Choose=2, Power=1, Row=3, Angle=4, Resolution=3,
                                                        Scale=4, Vrr=1, LastOutput=1, VrrNote=1)])
        self.assertEqual(self.logged(output, "DISPLAY_CAN"), ["displayPower false"])

    def test_a_screen_that_goes_away_or_a_list_that_empties_leaves_the_settings_without_errors(self):
        both_gone = ["idle", "unplug:1", "wait:5", "unplug:0", "wait:5", "look", "state"]
        cases = {
            # La apagada elegida se desconecta: pasa a elegirse la que queda, que es la última encendida.
            "chosen switched off": self.OFF_KEPT + ["unplug:1", "wait:5", "look"],
            "the whole list": both_gone,
            "while asking": ["idle", "press:displayScale1.2/1", "confirm", "unplug:1", "wait:5", "look"],
        }
        done = self.at_once({name: partial(self.run_panel, [], steps + ["close"]) for name, steps in cases.items()})
        outputs = {name: result()[1] for name, result in done.items()}
        for name, output in outputs.items():
            with self.subTest(case=name):
                for error in ("TypeError", "ReferenceError", "is not a function"):
                    self.assertNotIn(error, output)
        self.assertEqual(self.looks(outputs["chosen switched off"]),
                         [self.look(Power=1, Row=3, Angle=4, Resolution=3, Scale=4, Vrr=1, LastOutput=1,
                                    VrrNote=1)])
        self.assertEqual(self.looks(outputs["the whole list"]), [self.look()])
        self.assertIn('DISPLAY_STATE  []', outputs["the whole list"])

    def test_adaptive_sync_is_ordered_confirmed_reverted_and_saved_like_any_other_change(self):
        cases = {
            "countdown": ([], self.ASKS_VRR + ["confirm"], [self.VRR_ON], [self.VRR_BACK]),
            "countdown ran out": ([], self.ASKS_VRR + ["confirm", "expire", "writes:2", "idle"],
                                  [self.VRR_ON, self.VRR_BACK], []),
            "canceled": ([], self.ASKS_VRR + ["confirm", "revert", "idle"], [self.VRR_ON, self.VRR_BACK], []),
            "kept": ([], self.ASKS_VRR + ["confirm", "keep", "idle"], [self.VRR_ON, self.SAVE], []),
            "failed": (["fail"], self.ASKS_VRR + ["idle"], [self.VRR_ON], []),
        }
        done = self.at_once({name: partial(self.check_writes, *case, fields={"eDP-1": {"vrr": False}})
                             for name, case in cases.items()})
        for name, result in done.items():
            with self.subTest(case=name):
                result()

    def test_adaptive_sync_is_turned_off_with_the_same_control(self):
        self.check_writes([], self.ASKS_VRR + ["confirm", "keep", "idle"],
                          [["vrr", "eDP-1", "off"], self.SAVE], [], fields={"eDP-1": {"vrr": True}})

    def test_adaptive_sync_a_screen_does_not_state_or_refuses_is_neither_ordered_nor_faked(self):
        refused = self.check_writes(
            ["unsupported"], self.ASKS_VRR + ["wait:25", "idle", "look", "can:displayVrr", "state"],
            [self.VRR_ON], [], fields={"eDP-1": {"vrr": False}})
        # Sin cuenta atrás ni pregunta ni error: el botón deja de poder pulsarse y se dice por qué.
        self.assertEqual(self.looks(refused), [self.look(Canvas=1, Identify=1, Choose=2, Power=1, Row=3, Angle=4,
                                                         Resolution=3, Scale=4, Vrr=1, VrrNote=1)])
        self.assertEqual(self.logged(refused, "DISPLAY_CAN"), ["displayVrr false"])
        self.assertIn("DISPLAY_STATE  []", refused)
        unstated = self.check_writes([], self.ASKS_VRR + ["wait:5", "written"], [], [])
        self.assertIn("DISPLAY_WRITTEN 0", unstated)

    def test_resolution_and_refresh_rate_offer_only_what_the_screen_announces(self):
        slower = ["mode", "HDMI-A-1", "1920x1080@50Hz"]
        smaller = ["mode", "HDMI-A-1", "1280x720@60Hz"]
        back_to = back({}, {"mode": "1920x1080@60Hz"})
        choose = ["idle", "choose:1"]
        cases = {
            "rate": (choose + ["press:displayMode1920x1080@50Hz/1", "confirm", "expire", "writes:2", "idle"],
                     [slower, back_to]),
            "resolution": (choose + ["press:displayResolution1280x720/1", "confirm", "keep", "idle"],
                           [smaller, self.SAVE]),
            "the mode already in use": (choose + ["press:displayMode1920x1080@60Hz/1", "wait:5", "written"], []),
        }
        done = self.at_once({name: partial(self.check_writes, [], steps, writes, [], fields=self.RATES)
                             for name, (steps, writes) in cases.items()})
        for name, result in done.items():
            with self.subTest(case=name):
                result()
        listing = self.check_writes([], ["idle", "choose:1", "look"], [], [], fields=self.RATES)
        # Dos resoluciones y las dos frecuencias de la que se usa.
        self.assertEqual(self.looks(listing), [self.look(Canvas=1, Identify=1, Choose=2, Power=1, Row=4, Angle=4,
                                                         Resolution=2, Mode=2, Scale=4, Vrr=1, VrrNote=1)])

    def test_the_recommended_mark_is_on_the_preferred_resolution_and_the_highest_rate(self):
        # La pantalla anuncia primero su modo preferido, que no es el de mayor frecuencia.
        fields = {"HDMI-A-1": {"mode": "1920x1080@60Hz",
                               "modes": ["1920x1080@60Hz", "1920x1080@144Hz", "1280x720@60Hz"]}}
        steps = ["idle", "choose:1",
                 "open:displayResolution", "named:displayResolution1920x1080", "named:displayResolution1280x720",
                 "open:displayMode", "named:displayMode1920x1080@60Hz", "named:displayMode1920x1080@144Hz"]
        output = self.check_writes([], steps, [], [], fields=fields)

        def option(texts, label, mode, recommended):
            spoken = texts["display.mode_change"].replace("{mode}", mode)
            if not recommended:
                return [label, spoken]
            return [texts["display.recommended_value"].replace("{value}", text) for text in (label, spoken)]

        expected = []
        for language in ("es", "en"):
            texts = json.loads((ROOT / "i18n" / f"{language}.json").read_text(encoding="utf-8"))
            slow, fast = (texts["display.rate_value"].replace("{rate}", rate) for rate in ("60", "144"))
            expected.append([option(texts, "1920x1080", "1920x1080", True),
                             option(texts, "1280x720", "1280x720", False),
                             option(texts, slow, "1920x1080@60Hz", False),
                             option(texts, fast, "1920x1080@144Hz", True)])
        self.assertIn([json.loads(line) for line in self.logged(output, "DISPLAY_NAMED")], expected)

    def window_driver(self):
        # Para que haya foco, el panel tiene que estar en una ventana.
        driver = DRIVER.replace("    Loader {\n", "    FloatingWindow {\n    implicitWidth: 400\n"
                                "    implicitHeight: 600\n    Loader {\n").replace(
                                "    Timer {\n", "    }\n\n    Timer {\n")
        self.assertNotEqual(driver, DRIVER)
        return driver

    def test_the_keyboard_returns_to_the_control_that_asked(self):
        driver = self.window_driver()
        answers = {
            "cancel": ["answer:cancel", "writes:2"],
            "confirm": ["answer:confirm", "writes:2"],
            "countdown": ["expire", "writes:2"],
        }
        # control: (orden, orden que la deshace, dónde queda el teclado). Elegir una opción pliega su
        # lista: el teclado vuelve a la fila que la abrió.
        controls = {
            "displayScale1.2": (["scale", "HDMI-A-1", "1.2"], back({}, {"scale": 1}), "displayRowScale"),
            "displayResolutionb2": (self.B, self.BACK_B, "displayRowResolution"),
            "displayAngle90": (["rotate", "HDMI-A-1", "90"], self.LAYOUT_BACK, "displayRowAngle"),
            "displayCanvas": (["move", "HDMI-A-1", "3840", "0"], self.LAYOUT_BACK, "displayCanvas"),
        }
        calls = {
            (control, answer): partial(
                self.check_writes, [], ["idle", f"press:{control}/1", "confirm", "wait:5", "focused", *steps,
                                        "idle", "wait:5", "focused"],
                [write, self.SAVE if answer == "confirm" else undo], [], driver)
            for control, (write, undo, _) in controls.items() for answer, steps in answers.items()}
        moved = ("the focus moved elsewhere is left there", None)
        calls[moved] = partial(
            self.check_writes, [], ["idle", "press:displayAngle90/1", "confirm", "focus:displayResolutionb2/1", "expire",
                                    "writes:2", "idle", "wait:5", "focused"],
            [["rotate", "HDMI-A-1", "90"], self.LAYOUT_BACK], [], driver)
        for case, result in self.at_once(calls).items():
            control, answer = case
            with self.subTest(control=control, answer=answer):
                output = result()
                if case == moved:
                    self.assertIn("DISPLAY_FOCUS HDMI-A-1 displayResolutionb2 true", output)
                    continue
                # El lienzo está fuera de las filas de ajustes: el arnés no le atribuye ninguna pantalla («-»),
                # pero sigue dentro del panel.
                owner = "-" if control == "displayCanvas" else "HDMI-A-1"
                self.assertEqual(
                    [line.split("DISPLAY_FOCUS ", 1)[1] for line in output.splitlines() if "DISPLAY_FOCUS " in line],
                    ["HDMI-A-1 cancel true", f"{owner} {controls[control][2]} true"])

    # Hace de ventana del número: PanelWindow necesita un compositor Wayland, que las pruebas no tienen.
    # Anota cuándo aparece cada una, con su pantalla y el número que muestra, y cuándo desaparece.
    BADGE_STAND_IN = """import QtQuick

Item {
    id: stand
    property var screen: null
    property int exclusionMode: 0
    property var mask: null
    property color color: "transparent"

    function shownNumber(item: var): string {
        if (item.text !== undefined)
            return item.text;
        for (const child of item.children) {
            const found = shownNumber(child);
            if (found !== "")
                return found;
        }
        return "";
    }

    Component.onCompleted: Qt.callLater(() => console.info(
        "DISPLAY_BADGE " + stand.screen.name + " " + stand.shownNumber(stand) + " " + stand.visible));
    Component.onDestruction: console.info("DISPLAY_BADGE_GONE " + stand.screen?.name);
}
"""

    def identify_with_stand_in(self):
        """El IdentifyWindows.qml real con la ventana sustituida y las pantallas del panel de pruebas."""
        text = (ROOT / "shell/core/IdentifyWindows.qml").read_text()
        for old, new in (("import Quickshell.Wayland\n", ""),
                         ("Quickshell.screens", '[{name: "eDP-1"}, {name: "HDMI-A-1"}]'),
                         ("PanelWindow {", "Stand {")):
            self.assertIn(old, text)
            text = text.replace(old, new)
        # Los atributos de la capa solo existen en una ventana de Wayland.
        text, removed = re.subn(r"(?m)^[ \t]*WlrLayershell\..*\n", "", text)
        self.assertEqual(removed, 2)
        return text

    def test_identify_numbers_each_screen_and_goes_away_by_itself(self):
        steps = ["idle", "identifying", "identify", "wait:5", "identifying", "calm", "wait:5", "identifying", "close"]
        _, output = self.run_panel(
            [], steps, files={"core/IdentifyWindows.qml": self.identify_with_stand_in(),
                          "core/Stand.qml": self.BADGE_STAND_IN})
        lines = [line.split("DISPLAY_", 1)[1] for line in output.splitlines()
                 if re.search(r"DISPLAY_(BADGE|IDENTIFYING)", line)]
        # Antes de pedirlo no existe nada; al pedirlo, un número por pantalla con el que ya llevan
        # sus cuadros en el panel; a los segundos, sin que nadie lo cierre, todo desaparece.
        self.assertEqual(lines[:1], ["IDENTIFYING false false"], output)
        self.assertEqual(sorted(lines[1:3]), ["BADGE HDMI-A-1 2 true", "BADGE eDP-1 1 true"], output)
        self.assertEqual(lines[3:4], ["IDENTIFYING true true"], output)
        self.assertEqual(sorted(lines[4:6]), ["BADGE_GONE HDMI-A-1", "BADGE_GONE eDP-1"], output)
        self.assertEqual(lines[6:], ["IDENTIFYING false false"], output)
        # El arnés ya tolera el aviso de Quickshell por una importación que no resuelve en el árbol
        # temporal; cualquier otro aviso o error de QML sigue siendo un fallo.
        warnings = [line for line in output.splitlines()
                    if re.search(r"\b(WARN|ERROR)\b", line) and "qml" in line.lower()
                    and "Ignoring unresolvable import" not in line]
        self.assertEqual(warnings, [], output)

    def closing_order(self, plan, steps, writes, react=None):
        """La orden que deja el panel al cerrarse sin haber leído que HDMI-A-1 ya no está."""
        got, _ = self.run_panel(plan, steps + ["close"], react=react)
        self.assertEqual(len(got), writes + 1, got)
        return got[-1]

    def test_closing_before_reading_a_disconnection_restores_the_other_screens(self):
        order = self.closing_order([], ["idle", "rotate:0", "confirm"], 1)
        self.assertIn("HDMI-A-1", order[1])
        # El CLI real la ejecuta cuando HDMI-A-1 ya no está.
        sway = FakeSway(outputs=[screen("eDP-1", width=1080, height=1920, transform="90")])
        self.assertEqual(run_main(order, sway), (0, {"ok": True}))
        self.assertEqual(sway.state()["eDP-1"]["transform"], "normal")

    def test_closing_before_reading_a_disconnection_still_saves(self):
        order = self.closing_order(["ok", "ok", "ok", "hang"], self.RETURNED, len(self.returned_writes()),
                                   react=self.unplug_and_plug_again(3))
        self.assertEqual(order[0], "apply-save")
        self.assertIn("HDMI-A-1", order[1])
        sway = FakeSway(outputs=[screen("eDP-1")])
        with patch.object(CLI, "save_layout", return_value=[]) as save_layout, \
                patch.object(CLI, "config_lock", return_value=nullcontext()):
            self.assertEqual(run_main(order, sway), (0, {"ok": True}))
        save_layout.assert_called_once()

    def test_closing_before_reading_a_replaced_monitor_leaves_the_new_one_alone(self):
        order = self.closing_order([], ["idle", "rotate:0", "confirm"], 1)
        self.assertEqual(order[0], "restore")
        # El CLI real la ejecuta cuando en HDMI-A-1 ya hay otro monitor.
        sway = FakeSway(outputs=[screen("eDP-1", width=1080, height=1920, transform="90"),
                                 dict(screen("HDMI-A-1", 1080, transform="180"), serial="otro")])
        self.assertEqual(run_main(order, sway), (0, {"ok": True}))
        self.assertEqual([sway.state()[name]["transform"] for name in ("eDP-1", "HDMI-A-1")], ["normal", "180"])
        self.assertNotIn("HDMI-A-1", [call[4] for call in sway.commands if "transform" in call])

    def test_closing_before_reading_a_replaced_monitor_saves_without_restoring_it(self):
        order = self.closing_order(["ok", "ok", "ok", "hang"], self.RETURNED, len(self.returned_writes()),
                                   react=self.unplug_and_plug_again(3))
        self.assertEqual(order[0], "apply-save")
        sway = FakeSway(outputs=[screen("eDP-1"), dict(screen("HDMI-A-1", 1920, transform="180"), serial="otro")])
        with patch.object(CLI, "save_layout", return_value=[]) as save_layout, \
                patch.object(CLI, "config_lock", return_value=nullcontext()):
            self.assertEqual(run_main(order, sway), (0, {"ok": True}))
        save_layout.assert_called_once()
        self.assertEqual(sway.state()["HDMI-A-1"]["transform"], "180")
        self.assertEqual(sway.commands, [])

    def test_direct_orders_name_the_monitor_that_was_shown(self):
        identity = {"make": "Dell", "model": "U2720Q", "serial": "AB12"}
        steps = {"mode": "change:1", "scale": "scale:1", "rotate": "rotate:1", "move": "place:1"}
        done = self.at_once({
            action: partial(self.run_panel, [],
                            ["idle", "ready", "serial:AB12", "idle", step, "confirm", "close"],
                            react=self.unplug_and_plug_again(0, returns=identity))
            for action, step in steps.items()})
        for action, result in done.items():
            with self.subTest(action=action):
                writes, _ = result()
                self.assertEqual(len(writes), 2, writes)
                order = writes[0]
                self.assertEqual((order[:2], json.loads(order[-1])), ([action, "HDMI-A-1"], identity))
                if action == "mode":
                    order[2] = "1280x720@60Hz"  # los modos del panel de pruebas no son de Sway
                # Para cuando la CLI la ejecuta, en el conector hay otro monitor.
                sway = FakeSway(outputs=[screen("eDP-1"),
                                         dict(screen("HDMI-A-1", 1920), **{**identity, "serial": "otro"})])
                self.assertEqual(run_main(order, sway),
                                 (1, {"ok": False, "error": "display.error_unknown_output"}))
                self.assertEqual(sway.commands, [])

    def check_writes(self, plan, steps, writes, restored, driver=DRIVER, react=None, fields=None):
        got, output = self.run_panel(plan, steps + ["close"], driver=driver, react=react, fields=fields)
        self.assertEqual(got[:len(writes)], [ordered(order) for order in writes], got)
        # Las restauraciones van separadas y su orden no está garantizado. Al cerrar, lo que con el
        # panel abierto se repone con `apply` va como `restore`, que omite lo que ya no está.
        closing = [["restore", *args[1:]] if args[0] == "apply" else args for args in restored]
        self.assertEqual(sorted(got[len(writes):]), sorted(closing), got)
        return output

    def test_returning_to_the_confirmed_mode_retries_without_asking(self):
        # HDMI-A-1 solo tiene dos modos: tras fallar la reversión, el siguiente es el confirmado.
        steps = ["idle", *self.CHANGE_B, "revert", "idle", *self.RETRY]
        writes = [self.B, self.BACK_B, self.BACK_B]
        cases = {
            "retry failed": (["ok", "fail", "fail"], [self.BACK_B]),
            "retry succeeded": (["ok", "fail"], []),
        }
        self.check_table({name: (plan, steps, writes, restored) for name, (plan, restored) in cases.items()})

    def check_table(self, cases):
        """Casos {nombre: (guion, pasos, escrituras, reposiciones al cerrar)}, a la vez."""
        done = self.at_once({name: partial(self.check_writes, *case) for name, case in cases.items()})
        for name, result in done.items():
            with self.subTest(case=name):
                result()


class ParserTests(unittest.TestCase):
    def test_outputs_keep_valid_entries_with_unique_modes(self):
        outputs = CLI.parse_outputs(OUTPUTS)
        self.assertEqual([o["name"] for o in outputs], ["eDP-1", "HDMI-A-1", "DP-9"])
        first = outputs[0]
        self.assertEqual(first["mode"], "1920x1080@60.001Hz")
        self.assertEqual(first["modes"], ["1920x1080@60.001Hz", "1920x1080@48Hz", "1280x720@60Hz"])
        self.assertEqual((first["make"], first["model"], first["scale"]), ("BOE", "0x0BCA", 1.0))
        self.assertEqual(outputs[1]["mode"], "3840x2160")
        self.assertEqual(outputs[1]["make"], "Dell")
        self.assertEqual(outputs[1]["scale"], 1.5)

    def test_outputs_include_disabled_ones_with_position_rotation_and_identity(self):
        outputs = CLI.parse_outputs(OUTPUTS)
        self.assertEqual(outputs[1], {
            "name": "HDMI-A-1", "make": "Dell", "model": "U2720Q", "serial": "AB12", "active": True, "power": True,
            "mode": "3840x2160", "scale": 1.5, "exact_scale": 1.5, "x": -1440, "y": 120, "width": 1440,
            "height": 2560,
            "transform": "90", "vrr": None, "modes": ["3840x2160"]})
        self.assertEqual(outputs[2], {
            "name": "DP-9", "make": "X", "model": "Y", "serial": "Z1", "active": False, "power": False,
            "mode": "", "scale": None, "exact_scale": None, "x": None, "y": None, "width": None, "height": None,
            "transform": "", "vrr": None,
            "modes": ["1920x1080@60Hz"]})

    def test_outputs_report_adaptive_sync_only_when_sway_states_it(self):
        for status, vrr in (("enabled", True), ("disabled", False), ("on", None), (None, None), (1, None),
                            (["enabled"], None), ({"a": 1}, None)):
            with self.subTest(status=status):
                item = dict(OUTPUTS[0], adaptive_sync_status=status)
                self.assertIs(CLI.parse_outputs([item])[0]["vrr"], vrr)
        # Una salida apagada no la describe, aunque Sway diga algo.
        off = dict(OUTPUTS[0], active=False, adaptive_sync_status="enabled")
        self.assertIsNone(CLI.parse_outputs([off])[0]["vrr"])

    def test_outputs_report_the_logical_size_only_when_it_is_usable(self):
        for width, height in ((0, 1080), (-1, 1080), (True, 1080), ("1920", 1080), (10 ** 9, 1080), (1.5, 1080)):
            with self.subTest(width=width):
                rect = {"x": 0, "y": 0, "width": width, "height": height}
                output = CLI.parse_outputs([dict(OUTPUTS[0], rect=rect)])[0]
                self.assertEqual((output["x"], output["width"], output["height"]), (0, None, None))

    def test_outputs_discard_untrusted_position_rotation_and_state(self):
        for rect, transform in ((None, None), ("0,0", 90), ({"x": "1", "y": 0}, "90; reboot"),
                                ({"x": 0, "y": True}, ["normal"]), ({"x": 10 ** 9, "y": 0}, {"a": 1}),
                                ({"x": 1.5, "y": 0}, "Normal")):
            with self.subTest(rect=rect, transform=transform):
                output = CLI.parse_outputs([dict(OUTPUTS[0], rect=rect, transform=transform)])[0]
                self.assertEqual((output["x"], output["y"], output["transform"]), (None, None, ""))
        # Solo `true` enciende: una apagada lo descarta aunque vengan modo, escala, posición y giro.
        off = CLI.parse_outputs([dict(OUTPUTS[0], active="yes")])[0]
        self.assertEqual({key: off[key] for key in ("active", "mode", "scale", "x", "y", "transform")},
                         {"active": False, "mode": "", "scale": None, "x": None, "y": None, "transform": ""})
        self.assertEqual(CLI.parse_outputs([dict(OUTPUTS[0], serial=7)])[0]["serial"], "")

    def test_outputs_report_whether_they_show_an_image(self):
        for item, power in ((OUTPUTS[0], True), (dict(OUTPUTS[0], power=True), True),
                            (dict(OUTPUTS[0], power=False), False), (dict(OUTPUTS[2], power=True), False)):
            with self.subTest(item=item["name"], power=item.get("power")):
                self.assertIs(CLI.parse_outputs([item])[0]["power"], power)

    def test_outputs_reject_non_list(self):
        with self.assertRaises(CLI.DisplayError) as caught:
            CLI.parse_outputs({"name": "eDP-1"})
        self.assertEqual(caught.exception.key, "display.error_swaymsg")

    def test_keyboard_uses_the_first_keyboard_input(self):
        keyboard = CLI.parse_keyboard(INPUTS)
        self.assertEqual(keyboard, {"layouts": ["Spanish", "English (US)"], "active": "Spanish", "index": 0})
        self.assertIsNone(CLI.parse_keyboard([{"type": "pointer"}]))
        self.assertEqual(CLI.parse_keyboard([{"type": "keyboard", "xkb_active_layout_index": "x"}]),
                         {"layouts": [], "active": "", "index": None})


class ValidationTests(unittest.TestCase):
    def test_names(self):
        for name in ("eDP-1", "HDMI-A-1", "DP-1.2", "a:b_c"):
            self.assertEqual(CLI.validate_name(name), name)
        for name in ("", "a b", "eDP-1;reboot", "$HOME", "x" * 41, "a\nb", "a`b`", None):
            with self.subTest(name=name), self.assertRaises(CLI.DisplayError):
                CLI.validate_name(name)

    def test_name_must_exist(self):
        outputs = CLI.parse_outputs(OUTPUTS)
        self.assertEqual(CLI.validate_name("eDP-1", outputs)["name"], "eDP-1")
        with self.assertRaises(CLI.DisplayError) as caught:
            CLI.validate_name("DP-7", outputs)
        self.assertEqual(caught.exception.key, "display.error_unknown_output")

    def test_modes(self):
        output = CLI.parse_outputs(OUTPUTS)[0]
        self.assertEqual(CLI.validate_mode("1280x720@60Hz", output), "1280x720@60Hz")
        for mode in ("1280x720", "1280x720@60", "1280X720@60Hz", "12x720@60Hz", "1280x720@60Hz;x",
                     "1280x720@60.1234Hz", "$(id)", " 1280x720@60Hz", "1280x720@60Hz\n", ""):
            with self.subTest(mode=mode), self.assertRaises(CLI.DisplayError):
                CLI.validate_mode(mode, output)
        with self.assertRaises(CLI.DisplayError) as caught:
            CLI.validate_mode("1024x768@60Hz", output)
        self.assertEqual(caught.exception.key, "display.error_unknown_mode")

    def test_scales(self):
        self.assertEqual([CLI.validate_scale(v) for v in ("0.5", "1", "1.5", "2.0", "4", "4.0", "3.9")],
                         ["0.5", "1", "1.5", "2", "4", "4", "3.9"])
        self.assertEqual([CLI.validate_scale(v) for v in ("1.25", "1.50", "0.75")], ["1.25", "1.5", "0.75"])
        for value in ("0.4", "0.49", "0", "4.1", "4.01", "5", "10", "1.255", "1.", ".5", "-1", "1e1", "nan",
                      "inf", "1,5", "", "1 ", "01", "x", "\u0661", None):
            with self.subTest(value=value), self.assertRaises(CLI.DisplayError):
                CLI.validate_scale(value)

    def test_the_documented_scale_steps_are_those_each_order_accepts(self):
        # Los pasos de 1/120 de `exact_scale` solo valen en la disposición de `apply`.
        step = round(136 / 120, 6)
        with self.assertRaises(CLI.DisplayError):
            CLI.validate_scale(str(step))
        CLI.validate_entry({"name": "eDP-1", "scale": step})
        document = (ROOT / "docs/MODULOS.md").read_text(encoding="utf-8")
        [row] = [line for line in document.splitlines() if line.startswith("| `scale NOMBRE N`")]
        self.assertNotIn("1/120", row)
        [paragraph] = [text for text in document.split("\n\n") if text.startswith("`apply` recibe")]
        self.assertIn("1/120", paragraph)


class CommandTests(unittest.TestCase):
    def test_status_combines_outputs_and_keyboard(self):
        sway = FakeSway()
        code, result = run_main(["status"], sway)
        self.assertEqual(code, 0)
        self.assertTrue(result["ok"])
        self.assertEqual([o["name"] for o in result["outputs"]], ["eDP-1", "HDMI-A-1", "DP-9"])
        self.assertEqual(result["keyboard"]["active"], "Spanish")
        self.assertEqual(sway.commands, [])

    def test_every_status_field_is_documented(self):
        docs = (ROOT / "docs/MODULOS.md").read_text(encoding="utf-8")
        section = docs.split("### Pantallas (", 1)[1].split("\n### ", 1)[0]
        fields = section.split("`status` devuelve", 1)[1].split("\n\n", 1)[0]
        for name in run_main(["status"], FakeSway())[1]["outputs"][0]:
            with self.subTest(name=name):
                self.assertIn(f"`{name}`", fields)

    def test_layout_next_runs_the_fixed_command(self):
        sway = FakeSway()
        code, result = run_main(["layout-next"], sway)
        self.assertEqual((code, result), (0, {"ok": True}))
        self.assertEqual(sway.commands, [[CLI.SWAYMSG, "-r", "--", "input", "type:keyboard",
                                          "xkb_switch_layout", "next"]])

    def test_mode_and_scale_pass_separate_arguments(self):
        sway = FakeSway()
        self.assertEqual(run_main(["mode", "eDP-1", "1280x720@60Hz"], sway)[0], 0)
        self.assertEqual(run_main(["scale", "HDMI-A-1", "1.5"], sway)[0], 0)
        # Las posiciones de la recolocación se comprueban en ArrangeTests.
        self.assertEqual([call for call in sway.commands if "position" not in call], [
            [CLI.SWAYMSG, "-r", "--", "output", "eDP-1", "mode", "1280x720@60Hz"],
            [CLI.SWAYMSG, "-r", "--", "output", "HDMI-A-1", "scale", "1.5"],
        ])

    def test_invalid_arguments_never_reach_sway_commands(self):
        cases = [
            (["mode", "eDP-1 reboot", "1280x720@60Hz"], "display.error_invalid_name"),
            (["mode", "eDP-1;reboot", "1280x720@60Hz"], "display.error_invalid_name"),
            (["scale", "$HOME", "1"], "display.error_invalid_name"),
            # DP-9 está apagada: figura en la lista, pero no admite modo ni escala.
            (["mode", "DP-9", "1920x1080@60Hz"], "display.error_unknown_output"),
            (["scale", "DP-9", "1"], "display.error_unknown_output"),
            (["mode", "HEADSET-1", "1920x1080@60Hz"], "display.error_unknown_output"),
            (["mode", "eDP-1", "1280x720@60"], "display.error_invalid_mode"),
            (["mode", "eDP-1", "1280x720"], "display.error_unknown_mode"),
            (["mode", "eDP-1", "1024x768@60Hz"], "display.error_unknown_mode"),
            (["scale", "eDP-1", "4.5"], "display.error_invalid_scale"),
            (["scale", "eDP-1", "1.255"], "display.error_invalid_scale"),
            (["scale", "eDP-1"], "display.error_usage"),
            (["status", "extra"], "display.error_usage"),
            (["layout-next", "x"], "display.error_usage"),
            (["reboot"], "display.error_usage"),
            ([], "display.error_usage"),
        ]
        for argv, key in cases:
            with self.subTest(argv=argv):
                sway = FakeSway()
                code, result = run_main(argv, sway)
                self.assertEqual((code, result), (1, {"ok": False, "error": key}))
                self.assertEqual(sway.commands, [])

    def test_swaymsg_failures_are_controlled(self):
        def missing(argv):
            raise CLI.DisplayError(CLI.ERROR_SWAYMSG)

        bad = FakeSway()
        bad.replies["get_outputs"] = "not json"
        for executor, argv in ((missing, ["status"]), (bad, ["status"]),
                               (FakeSway(command_reply="oops"), ["layout-next"]),
                               (FakeSway(command_reply=json.dumps([{"success": False}])), ["layout-next"]),
                               (FakeSway(command_reply="[]"), ["layout-next"])):
            with self.subTest(argv=argv):
                code, result = run_main(argv, executor)
                self.assertEqual((code, result), (1, {"ok": False, "error": "display.error_swaymsg"}))

    def test_refuses_to_run_as_root(self):
        sway = FakeSway()
        out = StringIO()
        with patch.object(CLI.os, "geteuid", return_value=0):
            self.assertEqual(CLI.main(["status"], executor=sway, stdout=out), 1)
        self.assertEqual(json.loads(out.getvalue())["error"], "display.error_root")
        self.assertEqual(sway.calls, [])

    def test_default_executor_is_bounded_and_shell_free(self):
        done = subprocess.CompletedProcess([], 0, stdout=b"[]", stderr=None)
        with patch.object(CLI.subprocess, "run", return_value=done) as run:
            self.assertEqual(CLI.default_executor([CLI.SWAYMSG, "-r", "-t", "get_outputs"]), "[]")
        args, kwargs = run.call_args
        self.assertIsInstance(args[0], list)
        self.assertTrue(args[0][0].startswith("/"))
        self.assertEqual(kwargs["timeout"], 5)
        self.assertNotIn("shell", kwargs)
        self.assertEqual(kwargs["stderr"], subprocess.DEVNULL)
        for error in (FileNotFoundError(), subprocess.TimeoutExpired("swaymsg", 5)):
            with patch.object(CLI.subprocess, "run", side_effect=error):
                with self.assertRaises(CLI.DisplayError) as caught:
                    CLI.default_executor([CLI.SWAYMSG])
                self.assertEqual(caught.exception.key, "display.error_swaymsg")
        for failed in (subprocess.CompletedProcess([], 1, stdout=b"", stderr=None),
                       subprocess.CompletedProcess([], 0, stdout=b"\xff", stderr=None),
                       subprocess.CompletedProcess([], 0, stdout="ñ".encode() * (CLI.MAX_OUTPUT_BYTES // 2 + 1),
                                                   stderr=None)):
            with (patch.object(CLI.subprocess, "run", return_value=failed),
                  self.assertRaises(CLI.DisplayError)):
                CLI.default_executor([CLI.SWAYMSG])

    def test_tests_never_run_the_real_swaymsg(self):
        with patch.object(CLI.subprocess, "run", side_effect=AssertionError("swaymsg real")):
            code, result = run_main(["status"], FakeSway())
        self.assertEqual(code, 0)
        self.assertTrue(result["ok"])

def layout(*entries):
    return ["apply", json.dumps(list(entries))]


def screen(name, x=0, y=0, width=1920, height=1080, transform="normal", active=True, scale=1.0):
    """Una salida de Sway; `width` y `height` son su tamaño lógico."""
    modes = [{"width": 1920, "height": 1080, "refresh": 60000}, {"width": 1920, "height": 1080, "refresh": 48000},
             {"width": 1280, "height": 720, "refresh": 60000}]
    return {"name": name, "active": active, "scale": scale, "transform": transform,
            "modes": modes, "current_mode": modes[0],
            "rect": {"x": x, "y": y, "width": width, "height": height}}


DETECT = """Display 1
   I2C bus:  /dev/i2c-5
   DRM_connector:           card1-HDMI-A-1
   Monitor:                 DEL:DELL U2720Q:ABC

Invalid display
   I2C bus:  /dev/i2c-9
   DRM_connector:           card1-DP-2

Display 2
   I2C bus:  /dev/i2c-7
   DRM connector:           card1-DP-1
"""


def vcp_text(current, maximum):
    """Lo que `ddcutil getvcp 10` (sin --brief) escribe para el brillo."""
    return (f"VCP code 0x10 (Brightness                    ): "
            f"current value = {current:5d}, max value = {maximum:5d}\n")


DEFAULT_VCP = vcp_text(30, 100)


class FakeTools:
    """Sustituye a brightnessctl y ddcutil: registra los argv y responde con lo que se le da."""

    def __init__(self, backlight="intel_backlight,backlight,400,40%,1000\n", detect=DETECT,
                 vcp=DEFAULT_VCP, set_ok=True):
        self.calls = []
        self.unsupported_ok = []
        self.backlight, self.detect, self.vcp, self.set_ok = backlight, detect, vcp, set_ok

    def __call__(self, argv, timeout, unsupported_ok=False):
        self.calls.append((list(argv), timeout))
        self.unsupported_ok.append(unsupported_ok)
        if argv[0] == CLI.BRIGHTNESSCTL:
            return self.backlight if "set" not in argv else (
                "intel_backlight,backlight,250,25%,1000\n" if self.set_ok else None)
        if argv[1:] == ["detect"]:
            return self.detect
        if "setvcp" in argv:
            return "" if self.set_ok else None
        return self.vcp

    @property
    def argvs(self):
        return [argv for argv, _ in self.calls]


def run_brightness(argv, tools, sway=None, i2c="ok", present=(CLI.BRIGHTNESSCTL, CLI.DDCUTIL), owned=None,
                   openable=lambda bus: True, video=lambda sys_dir, name: True, backlights=True):
    with patch.object(CLI, "i2c_state", return_value=i2c), \
            patch.object(CLI, "backlight_present", return_value=backlights), \
            patch.object(CLI, "bus_openable", side_effect=openable), \
            patch.object(CLI, "video_bus", side_effect=video), \
            patch.object(CLI, "backlight_connectors", return_value=owned or {}), \
            patch.object(CLI, "installed", side_effect=lambda path: path in present):
        out = StringIO()
        with patch.object(CLI.os, "geteuid", return_value=1000):
            code = CLI.main(argv, executor=sway or FakeSway(), stdout=out, tool=tools)
        return code, json.loads(out.getvalue())


class BrightnessTests(unittest.TestCase):
    def test_a_laptop_and_an_external_monitor_report_their_percentages_and_references(self):
        tools = FakeTools()
        code, result = run_brightness(["brightness"], tools)
        self.assertEqual((code, result["ok"]), (0, True))
        self.assertEqual(result["brightness"], [
            {"name": "eDP-1", "kind": "backlight", "state": "ok", "percent": 40, "ref": "intel_backlight"},
            {"name": "HDMI-A-1", "kind": "ddc", "state": "ok", "percent": 30, "ref": "5"},
        ])
        self.assertEqual(tools.argvs, [
            [CLI.BRIGHTNESSCTL, "--machine-readable", "--class=backlight", "info"],
            [CLI.DDCUTIL, "detect"],
            [CLI.DDCUTIL, "--bus", "5", "getvcp", "10"],
        ])
        self.assertTrue(all(isinstance(timeout, int) and 0 < timeout <= 20 for _, timeout in tools.calls))

    def test_only_the_brightness_reading_accepts_an_unsupported_answer(self):
        tools = FakeTools()
        self.assertEqual(CLI.vcp_text(tools, "5"), tools.vcp)
        self.assertEqual(tools.argvs, [[CLI.DDCUTIL, "--bus", "5", "getvcp", "10"]])
        self.assertEqual(tools.unsupported_ok, [True])
        # Ninguna otra orden (backlight, detect, setvcp) lo pide.
        for argv in (["brightness"], ["brightness-set", "ddc", "5", "50"],
                     ["brightness-set", "backlight", "intel_backlight", "25"]):
            with self.subTest(argv=argv):
                tools = FakeTools()
                run_brightness(argv, tools)
                self.assertTrue(tools.calls)
                for call, flag in zip(tools.argvs, tools.unsupported_ok):
                    self.assertEqual(flag, call[-2:] == ["getvcp", "10"], call)

    BRIGHTNESS_COMMANDS: ClassVar[tuple[list[str], ...]] = (
        ["brightness"], ["brightness-set", "ddc", "5", "50"])

    def module_lock(self):
        """Un descriptor propio del directorio del módulo, el cerrojo del brillo."""
        descriptor = os.open(MODULE_DIR, os.O_RDONLY)
        self.addCleanup(os.close, descriptor)
        return descriptor

    def test_every_brightness_tool_runs_with_the_brightness_lock_held(self):
        descriptor = self.module_lock()

        class Probing(FakeTools):
            def __call__(self, argv, timeout, unsupported_ok=False):
                try:
                    fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    held.append(True)
                else:
                    held.append(False)
                    fcntl.flock(descriptor, fcntl.LOCK_UN)
                return super().__call__(argv, timeout, unsupported_ok)

        for argv in self.BRIGHTNESS_COMMANDS:
            with self.subTest(argv=argv):
                held = []
                code, _ = run_brightness(argv, Probing())
                self.assertEqual(code, 0)
                self.assertEqual(set(held), {True})
                # Al terminar queda libre.
                fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
                fcntl.flock(descriptor, fcntl.LOCK_UN)

    def test_a_brightness_command_waits_for_the_one_in_progress(self):
        descriptor = self.module_lock()
        for argv in self.BRIGHTNESS_COMMANDS:
            with self.subTest(argv=argv):
                fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
                release = threading.Timer(0.3, fcntl.flock, (descriptor, fcntl.LOCK_UN))
                tools = FakeTools()
                started = time.monotonic()
                release.start()
                try:
                    code, _ = run_brightness(argv, tools)
                finally:
                    release.join(5)
                self.assertFalse(release.is_alive())
                self.assertEqual(code, 0)
                self.assertGreaterEqual(time.monotonic() - started, 0.25)
                self.assertTrue(tools.calls)

    def test_a_brightness_command_does_not_wait_forever_for_the_lock(self):
        descriptor = self.module_lock()
        previous = signal.getsignal(signal.SIGALRM)
        for argv in self.BRIGHTNESS_COMMANDS:
            with self.subTest(argv=argv), patch.object(CLI, "BRIGHTNESS_LOCK_SECONDS", 0.2):
                fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
                # Sin el plazo de la orden, esto lo suelta y la prueba falla en vez de colgarse.
                rescue = threading.Timer(5, fcntl.flock, (descriptor, fcntl.LOCK_UN))
                tools = FakeTools()
                rescue.start()
                try:
                    code, result = run_brightness(argv, tools)
                finally:
                    rescue.cancel()
                    rescue.join(5)
                self.assertFalse(rescue.is_alive())
                self.assertEqual((code, result), (1, {"ok": False, "error": "display.error_brightness"}))
                self.assertEqual(tools.calls, [])
                # No quedan ni el temporizador ni su manejador.
                self.assertEqual(signal.getitimer(signal.ITIMER_REAL), (0.0, 0.0))
                self.assertEqual(signal.getsignal(signal.SIGALRM), previous)

    def test_a_killed_holder_does_not_release_the_brightness_lock_while_its_tool_lives(self):
        # El panel manda SIGTERM y acto seguido SIGKILL: el CLI no llega a limpiar nada.
        descriptor = self.module_lock()
        signals = ((signal.SIGKILL,), (signal.SIGTERM, signal.SIGKILL))
        for sent, survives in itertools.product(signals, (True, False)):
            with self.subTest(sent=sent, survives=survives), tempfile.TemporaryDirectory() as folder:
                pidfile = Path(folder) / "pid"
                holder = Path(folder) / "holder.py"
                holder.write_text(LOCK_HOLDER)
                with popen_in_group([sys.executable, str(holder), str(MODULE_DIR / "display_cli.py"), str(pidfile),
                                     str(int(survives))]) as process:
                    child = started_tool(pidfile)
                    for signum in sent:
                        process.send_signal(signum)
                    self.assertIn(process.wait(timeout=10), [-signum for signum in sent])
                    try:
                        if survives:
                            with self.assertRaises(BlockingIOError):
                                fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
                            self.assertTrue(running(child))
                            os.kill(child, signal.SIGKILL)
                        else:
                            # `die_with_parent`: la herramienta no queda huérfana.
                            deadline = time.monotonic() + 10
                            while running(child):
                                self.assertLess(time.monotonic(), deadline)
                                time.sleep(0.01)
                        lock_within(descriptor, 10)
                    finally:
                        fcntl.flock(descriptor, fcntl.LOCK_UN)

    def test_ddcutil_does_not_run_without_external_monitors(self):
        only_laptop = FakeSway(outputs=OUTPUTS[:1])
        tools = FakeTools()
        run_brightness(["brightness"], tools, sway=only_laptop)
        self.assertEqual([argv[0] for argv in tools.argvs], [CLI.BRIGHTNESSCTL])

    def test_off_outputs_have_no_brightness(self):
        _, result = run_brightness(["brightness"], FakeTools())
        self.assertEqual([entry["name"] for entry in result["brightness"]], ["eDP-1", "HDMI-A-1"])

    def test_the_reason_for_a_disabled_control_is_reported_without_running_ddcutil(self):
        for kwargs, state in (({"i2c": "denied"}, "denied"), ({"i2c": "none"}, "no_bus"),
                              ({"present": (CLI.BRIGHTNESSCTL,)}, "missing")):
            with self.subTest(state=state):
                tools = FakeTools()
                _, result = run_brightness(["brightness"], tools, **kwargs)
                self.assertEqual(result["brightness"][1]["state"], state)
                self.assertEqual(result["brightness"][1]["percent"], None)
                self.assertEqual(result["brightness"][0]["state"], "ok")
                self.assertNotIn(CLI.DDCUTIL, [argv[0] for argv in tools.argvs])

    def test_a_monitor_whose_own_bus_is_denied_is_denied_not_unsupported(self):
        # i2c_state da «ok» porque otro bus de vídeo se abre: solo el bus 5 de este monitor está denegado.
        tools = FakeTools()
        _, result = run_brightness(["brightness"], tools, openable=lambda bus: bus != "5")
        self.assertEqual(result["brightness"][1], {"name": "HDMI-A-1", "kind": "ddc", "state": "denied",
                                                   "percent": None, "ref": ""})
        self.assertNotIn("getvcp", [part for argv in tools.argvs for part in argv])
        # ddcutil lo da por «Invalid display» cuando no puede abrir el bus: también es «denied».
        invalid = DETECT.replace("Display 1\n   I2C bus:  /dev/i2c-5", "Invalid display\n   I2C bus:  /dev/i2c-5")
        self.assertNotEqual(invalid, DETECT)
        _, result = run_brightness(["brightness"], FakeTools(detect=invalid), openable=lambda bus: bus != "5")
        self.assertEqual(result["brightness"][1]["state"], "denied")
        _, result = run_brightness(["brightness"], FakeTools(detect=invalid))
        self.assertEqual(result["brightness"][1]["state"], "unsupported")

    def test_writing_to_a_denied_bus_reports_the_denied_error_without_running_ddcutil(self):
        tools = FakeTools()
        code, result = run_brightness(["brightness-set", "ddc", "5", "50"], tools, openable=lambda bus: False)
        self.assertEqual((code, result), (1, {"ok": False, "error": "display.error_brightness_denied"}))
        self.assertEqual(tools.argvs, [])

    def test_bus_openable_checks_the_permissions_of_that_bus_only(self):
        with tempfile.TemporaryDirectory() as folder:
            dev = Path(folder)
            (dev / "i2c-5").touch(mode=0o600)
            (dev / "i2c-7").touch(mode=0o600)
            (dev / "i2c-7").chmod(0o000)
            self.assertTrue(CLI.bus_openable("5", dev))
            if os.access(dev / "i2c-7", os.R_OK | os.W_OK):  # root ignora los permisos
                self.skipTest("los permisos no se aplican a este usuario")
            self.assertFalse(CLI.bus_openable("7", dev))
            self.assertFalse(CLI.bus_openable("8", dev))
            self.assertFalse(CLI.bus_openable("../5", dev))

    def test_a_missing_brightnessctl_or_an_unmatched_monitor_is_unsupported_or_missing(self):
        _, result = run_brightness(["brightness"], FakeTools(), present=(CLI.DDCUTIL,))
        self.assertEqual([entry["state"] for entry in result["brightness"]], ["missing", "ok"])
        _, result = run_brightness(["brightness"], FakeTools(detect=""))
        self.assertEqual(result["brightness"][1]["state"], "unsupported")

    def test_a_response_that_is_not_a_valid_reading_is_an_error_and_not_unsupported(self):
        for vcp in ("garbage", vcp_text(300, 100), vcp_text(0, 0), "VCP 10 ERR\n"):
            with self.subTest(vcp=vcp):
                _, result = run_brightness(["brightness"], FakeTools(vcp=vcp))
                self.assertEqual(result["brightness"][1]["state"], "error")

    def test_the_getvcp_reading_gives_the_current_and_maximum_values(self):
        self.assertEqual(CLI.parse_vcp(vcp_text(30, 100)), (30, 100))
        self.assertEqual(CLI.parse_vcp("VCP code 0x10: current value = 7, max value = 9"), (7, 9))
        for text in (None, "", "VCP 10 C 30 100", "VCP 10 ERR", "current value = 5, max value = 0"):
            with self.subTest(text=text):
                self.assertIsNone(CLI.parse_vcp(text))

    def test_detect_output_only_gives_valid_displays_by_connector(self):
        self.assertEqual(CLI.parse_detect(DETECT), {"HDMI-A-1": "5", "DP-1": "7"})
        self.assertEqual(CLI.parse_detect(None), {})
        self.assertEqual(CLI.parse_detect("Display 1\n   I2C bus:  /dev/i2c-5; reboot\n"), {})

    def test_backlight_output_is_validated(self):
        self.assertEqual(CLI.parse_backlight("a,backlight,1,1%,3\n"), {"device": "a", "percent": 33})
        for text in (None, "", "a,backlight,1,1%", "a,leds,1,1%,3", "../x,backlight,1,1%,3", "a,backlight,5,1%,3",
                     "a,backlight,x,1%,3", "a,backlight,1,1%,0"):
            with self.subTest(text=text):
                self.assertIsNone(CLI.parse_backlight(text))

    def test_setting_the_laptop_runs_brightnessctl_with_separate_arguments(self):
        tools = FakeTools()
        code, result = run_brightness(["brightness-set", "backlight", "intel_backlight", "25"], tools)
        self.assertEqual((code, result), (0, {"ok": True, "percent": 25}))
        self.assertEqual(tools.argvs, [[CLI.BRIGHTNESSCTL, "--machine-readable", "--class=backlight", "--device",
                                        "intel_backlight", "--min-value=1", "set", "25%"]])

    def test_setting_an_external_monitor_scales_to_its_maximum(self):
        tools = FakeTools(vcp=vcp_text(30, 200))
        code, result = run_brightness(["brightness-set", "ddc", "5", "50"], tools)
        self.assertEqual((code, result), (0, {"ok": True, "percent": 50}))
        self.assertEqual(tools.argvs, [[CLI.DDCUTIL, "--bus", "5", "getvcp", "10"],
                                       [CLI.DDCUTIL, "--bus", "5", "setvcp", "10", "100"]])

    def test_the_lowest_percentage_never_writes_zero_to_a_monitor_with_a_small_maximum(self):
        for maximum, percent, wanted, shown in ((30, "1", "1", 3), (10, "4", "1", 10), (100, "1", "1", 1),
                                                (200, "1", "2", 1), (49, "1", "1", 2)):
            with self.subTest(maximum=maximum, percent=percent):
                tools = FakeTools(vcp=vcp_text(5, maximum))
                code, result = run_brightness(["brightness-set", "ddc", "5", percent], tools)
                self.assertEqual((code, result), (0, {"ok": True, "percent": shown}))
                self.assertEqual(tools.argvs[-1], [CLI.DDCUTIL, "--bus", "5", "setvcp", "10", wanted])

    def test_a_system_with_only_non_video_i2c_buses_reports_the_monitor_as_unsupported(self):
        tools = FakeTools()
        _, result = run_brightness(["brightness"], tools, i2c="no_video")
        self.assertEqual(result["brightness"][1]["state"], "unsupported")
        self.assertNotIn(CLI.DDCUTIL, [argv[0] for argv in tools.argvs])
        code, result = run_brightness(["brightness-set", "ddc", "5", "50"], FakeTools(), i2c="no_video")
        self.assertEqual((code, result), (1, {"ok": False, "error": "display.error_brightness"}))

    def test_each_internal_panel_reads_its_own_backlight_and_one_without_its_own_has_no_control(self):
        two_panels = [dict(OUTPUTS[0]), {**OUTPUTS[0], "name": "eDP-2"}]
        tools = FakeTools()
        _, result = run_brightness(["brightness"], tools, sway=FakeSway(outputs=two_panels),
                                   owned={"eDP-1": "intel_backlight"})
        self.assertEqual(result["brightness"], [
            {"name": "eDP-1", "kind": "backlight", "state": "ok", "percent": 40, "ref": "intel_backlight"},
            {"name": "eDP-2", "kind": "backlight", "state": "unsupported", "percent": None, "ref": ""},
        ])
        self.assertEqual(tools.argvs, [[CLI.BRIGHTNESSCTL, "--machine-readable", "--class=backlight",
                                        "--device", "intel_backlight", "info"]])
        tools = FakeTools()
        _, result = run_brightness(["brightness"], tools, sway=FakeSway(outputs=two_panels),
                                   owned={"eDP-1": "a_bl", "eDP-2": "b_bl"})
        self.assertEqual([entry["state"] for entry in result["brightness"]], ["ok", "ok"])
        self.assertEqual([argv[4] for argv in tools.argvs], ["a_bl", "b_bl"])

    def test_a_single_internal_panel_with_no_connector_bound_backlight_uses_the_default_device(self):
        tools = FakeTools()
        run_brightness(["brightness"], tools, sway=FakeSway(outputs=OUTPUTS[:1]), owned={})
        self.assertEqual(tools.argvs, [[CLI.BRIGHTNESSCTL, "--machine-readable", "--class=backlight", "info"]])

    def test_the_default_backlight_is_not_used_when_another_connector_owns_one(self):
        # El único panel encendido (DSI-1) no tiene la suya, pero eDP-2 (apagado) sí: la predeterminada
        # podría ser la de eDP-2 y moverla cambiaría la luz de otro panel.
        panel = {**OUTPUTS[0], "name": "DSI-1"}
        tools = FakeTools()
        _, result = run_brightness(["brightness"], tools, sway=FakeSway(outputs=[panel]),
                                   owned={"eDP-2": "other_bl"})
        self.assertEqual(result["brightness"], [
            {"name": "DSI-1", "kind": "backlight", "state": "unsupported", "percent": None, "ref": ""}])
        self.assertEqual(tools.argvs, [])

    def test_a_failed_tool_is_an_error_and_not_a_monitor_without_control(self):
        # detect falla o agota su plazo (None): ningún monitor externo sale como «unsupported».
        tools = FakeTools(detect=None)
        _, result = run_brightness(["brightness"], tools)
        self.assertEqual(result["brightness"][1],
                         {"name": "HDMI-A-1", "kind": "ddc", "state": "error", "percent": None, "ref": ""})
        self.assertEqual(result["brightness"][0]["state"], "ok")
        self.assertEqual(tools.argvs[-1], [CLI.DDCUTIL, "detect"])
        # getvcp falla (None) con el monitor ya encontrado.
        tools = FakeTools(vcp=None)
        _, result = run_brightness(["brightness"], tools)
        self.assertEqual(result["brightness"][1]["state"], "error")
        self.assertEqual(result["brightness"][1]["percent"], None)
        # brightnessctl falla en el portátil.
        _, result = run_brightness(["brightness"], FakeTools(backlight=None))
        self.assertEqual([entry["state"] for entry in result["brightness"]], ["error", "ok"])
        # Una respuesta que sí llega pero no es una lectura: «unsupported» en el portátil; en el monitor
        # solo «Unsupported feature code» lo es (el resto, un error).
        _, result = run_brightness(["brightness"], FakeTools(vcp="garbage", backlight="garbage"))
        self.assertEqual([entry["state"] for entry in result["brightness"]], ["unsupported", "error"])

    def test_a_panel_without_any_backlight_in_sysfs_is_unsupported_without_running_brightnessctl(self):
        # brightnessctl sale con código 1 sin dispositivos: no debe quedar en «error».
        tools = FakeTools(backlight=None)
        _, result = run_brightness(["brightness"], tools, sway=FakeSway(outputs=OUTPUTS[:1]), backlights=False)
        self.assertEqual(result["brightness"], [
            {"name": "eDP-1", "kind": "backlight", "state": "unsupported", "percent": None, "ref": ""}])
        self.assertEqual(tools.argvs, [])

    def test_backlight_present_only_checks_that_sysfs_lists_a_device(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "empty").mkdir()
            (root / "full").mkdir()
            (root / "full" / "intel_backlight").mkdir()
            self.assertFalse(CLI.backlight_present(root / "empty"))
            self.assertFalse(CLI.backlight_present(root / "none"))
            self.assertTrue(CLI.backlight_present(root / "full"))

    def test_a_monitor_that_reports_no_brightness_feature_is_unsupported_and_not_an_error(self):
        for vcp in ("VCP code 0x10 (Brightness): Unsupported feature code\n",
                    "Unsupported feature code\n"):
            with self.subTest(vcp=vcp):
                _, result = run_brightness(["brightness"], FakeTools(vcp=vcp))
                self.assertEqual(result["brightness"][1]["state"], "unsupported")

    def test_a_monitor_on_a_non_video_bus_is_unsupported_without_running_getvcp(self):
        tools = FakeTools()
        _, result = run_brightness(["brightness"], tools, video=lambda sys_dir, name: name != "i2c-5")
        self.assertEqual(result["brightness"][1],
                         {"name": "HDMI-A-1", "kind": "ddc", "state": "unsupported", "percent": None, "ref": ""})
        self.assertNotIn("getvcp", [part for argv in tools.argvs for part in argv])

    def test_the_panel_shows_the_error_state_with_the_read_error_text(self):
        panel = (MODULE_DIR / "Panel.qml").read_text()
        self.assertRegex(panel, r'error:\s*I18n\.t\("display\.brightness_read_error"\)')

    def test_writing_to_a_bus_that_is_not_the_video_cards_is_refused_without_running_ddcutil(self):
        tools = FakeTools()
        seen = []

        def video(sys_dir, name):
            seen.append((sys_dir, name))
            return name == "i2c-5"

        code, result = run_brightness(["brightness-set", "ddc", "0", "50"], tools, video=video)
        self.assertEqual((code, result), (1, {"ok": False, "error": "display.error_brightness"}))
        self.assertEqual((tools.argvs, seen), ([], [(CLI.I2C_SYS_DIR, "i2c-0")]))
        code, result = run_brightness(["brightness-set", "ddc", "5", "50"], tools, video=video)
        self.assertEqual((code, result), (0, {"ok": True, "percent": 50}))

    def test_backlights_are_matched_to_their_connector_by_sysfs(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for connector, device in (("card1-eDP-1", "intel_backlight"), ("card1-eDP-2", "second_bl")):
                (root / "devices" / connector / device).mkdir(parents=True)
            (root / "devices" / "platform" / "acpi_video0").mkdir(parents=True)
            (root / "class" / "backlight").mkdir(parents=True)
            for name, target in (("intel_backlight", "card1-eDP-1/intel_backlight"),
                                 ("second_bl", "card1-eDP-2/second_bl"),
                                 ("acpi_video0", "platform/acpi_video0"), ("broken", "missing")):
                (root / "class" / "backlight" / name).symlink_to(root / "devices" / target)
            self.assertEqual(CLI.backlight_connectors(root / "class" / "backlight"),
                             {"eDP-1": "intel_backlight", "eDP-2": "second_bl"})
            self.assertEqual(CLI.backlight_connectors(root / "none"), {})

    def test_i2c_state_only_counts_the_video_card_buses(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            dev, sysfs = root / "dev", root / "sys" / "class" / "i2c-dev"
            dev.mkdir()
            sysfs.mkdir(parents=True)
            self.assertEqual(CLI.i2c_state(dev, sysfs), "none")

            def bus(number, parent, cls):
                # Como sysfs: el bus de vídeo cuelga de la tarjeta PCI, que lleva la clase, a varios niveles.
                folder = root / "sys" / "devices" / parent
                (folder / "drm" / "card1" / f"i2c-{number}").mkdir(parents=True)
                if cls is not None:
                    (folder / "class").write_text(cls + "\n")
                (sysfs / f"i2c-{number}").symlink_to(folder / "drm" / "card1" / f"i2c-{number}")
                node = dev / f"i2c-{number}"
                node.touch()
                return node

            smbus = bus(0, "0000:00:1f.4", "0x0c0500")
            self.assertEqual(CLI.i2c_state(dev, sysfs), "no_video")
            video = bus(7, "0000:00:02.0", "0x030000")
            video.chmod(0o000)
            if os.access(video, os.R_OK | os.W_OK):  # root ignora los permisos
                self.skipTest("los permisos no se aplican a este usuario")
            self.assertEqual(CLI.i2c_state(dev, sysfs), "denied")
            self.assertTrue(os.access(smbus, os.R_OK | os.W_OK))
            self.assertEqual(CLI.i2c_state(dev, sysfs), "denied", "un SMBus abierto no vale")
            video.chmod(0o600)
            self.assertEqual(CLI.i2c_state(dev, sysfs), "ok")
            bus(9, "0000:01:00.0", None)
            (dev / "i2c-x").touch()
            self.assertEqual(CLI.i2c_state(dev, sysfs), "ok")

    def test_i2c_state_accepts_only_the_display_controller_classes_of_the_udev_rule(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            dev, sysfs = root / "dev", root / "sys"
            dev.mkdir()
            sysfs.mkdir()
            (root / "pci" / "i2c-3").mkdir(parents=True)
            (root / "pci" / "class").write_text("0x020000\n")
            (sysfs / "i2c-3").symlink_to(root / "pci" / "i2c-3")
            (dev / "i2c-3").touch(mode=0o600)
            # Una tarjeta de red no es de vídeo.
            self.assertEqual(CLI.i2c_state(dev, sysfs), "no_video")
            (root / "pci" / "class").write_text("0x030000junk")
            self.assertEqual(CLI.i2c_state(dev, sysfs), "no_video")
            # La regla udev es ATTRS{class}=="0x03*": vale cualquier subclase e interfaz (prog-if).
            for value in ("0x030000", "0x038000\n", "0x030001", "0x030200\n", "0x0380ff"):
                (root / "pci" / "class").write_text(value)
                self.assertEqual(CLI.i2c_state(dev, sysfs), "ok", value)

    def test_a_video_class_on_any_ancestor_counts_even_if_a_closer_one_does_not(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            dev, sysfs = root / "dev", root / "sys"
            dev.mkdir()
            sysfs.mkdir()
            (root / "pci" / "port" / "i2c-3").mkdir(parents=True)
            (root / "pci" / "class").write_text("0x030000\n")
            (root / "pci" / "port" / "class").write_text("0x060400\n")
            (sysfs / "i2c-3").symlink_to(root / "pci" / "port" / "i2c-3")
            (dev / "i2c-3").touch(mode=0o600)
            self.assertEqual(CLI.i2c_state(dev, sysfs), "ok")

    def test_invalid_brightness_arguments_never_reach_a_program(self):
        cases = [
            ["brightness-set", "backlight", "intel_backlight", "0"],
            ["brightness-set", "backlight", "intel_backlight", "101"],
            ["brightness-set", "backlight", "intel_backlight", "5%"],
            ["brightness-set", "backlight", "intel_backlight", "-5"],
            ["brightness-set", "backlight", "../x", "50"],
            ["brightness-set", "backlight", "a b", "50"],
            ["brightness-set", "backlight", "-d", "50"],
            ["brightness-set", "ddc", "5;reboot", "50"],
            ["brightness-set", "ddc", "", "50"],
            ["brightness-set", "ddc", "1000", "50"],
            ["brightness-set", "other", "5", "50"],
            ["brightness-set", "ddc", "5"],
            ["brightness", "extra"],
        ]
        for argv in cases:
            with self.subTest(argv=argv):
                tools = FakeTools()
                code, result = run_brightness(argv, tools)
                self.assertEqual((code, result), (1, {"ok": False, "error": "display.error_usage"}))
                self.assertEqual(tools.calls, [])

    def test_failures_are_reported_with_their_own_key(self):
        cases = [
            (["brightness-set", "backlight", "x", "50"], {"present": (CLI.DDCUTIL,)}, {},
             "display.error_brightness_missing"),
            (["brightness-set", "ddc", "5", "50"], {"present": (CLI.BRIGHTNESSCTL,)}, {},
             "display.error_brightness_missing"),
            (["brightness-set", "ddc", "5", "50"], {"i2c": "denied"}, {}, "display.error_brightness_denied"),
            (["brightness-set", "ddc", "5", "50"], {"i2c": "none"}, {}, "display.error_brightness"),
            (["brightness-set", "ddc", "5", "50"], {}, {"set_ok": False}, "display.error_brightness"),
            (["brightness-set", "ddc", "5", "50"], {}, {"vcp": ""}, "display.error_brightness"),
            (["brightness-set", "backlight", "x", "50"], {}, {"set_ok": False}, "display.error_brightness"),
        ]
        for argv, options, tool_options, key in cases:
            with self.subTest(argv=argv, key=key, options=options):
                code, result = run_brightness(argv, FakeTools(**tool_options), **options)
                self.assertEqual((code, result), (1, {"ok": False, "error": key}))

    def test_brightness_refuses_to_run_as_root(self):
        with patch.object(CLI.os, "geteuid", return_value=0):
            out = StringIO()
            tools = FakeTools()
            code = CLI.main(["brightness"], executor=FakeSway(), stdout=out, tool=tools)
        self.assertEqual((code, json.loads(out.getvalue())["error"]), (1, "display.error_root"))
        self.assertEqual(tools.calls, [])

    def test_the_real_tool_runner_returns_none_on_failure_and_on_timeout(self):
        with tempfile.TemporaryDirectory() as folder:
            script = Path(folder) / "tool"
            script.write_text("#!/bin/sh\nif [ \"$1\" = hang ]; then exec sleep 30; fi\n"
                              "if [ \"$1\" = fail ]; then exit 3; fi\n"
                              "if [ \"$1\" = nofeature ]; then echo 'VCP 10 ERR'; exit 1; fi\n"
                              "if [ \"$1\" = nofeature_err ]; then echo 'Unsupported feature code' >&2; exit 1; fi\n"
                              "echo ok\n", encoding="utf-8")
            script.chmod(0o700)
            self.assertEqual(CLI.default_tool([str(script), "fine"], 5), "ok\n")
            self.assertIsNone(CLI.default_tool([str(script), "fail"], 5))
            # El monitor sin control de brillo responde con error a la lectura (`unsupported_ok`): se conserva.
            self.assertEqual(CLI.default_tool([str(script), "nofeature_err"], 5, unsupported_ok=True),
                             "Unsupported feature code\n")
            # Cualquier otro fallo de la lectura (también el «VCP 10 ERR» de --brief) no es una respuesta...
            self.assertIsNone(CLI.default_tool([str(script), "nofeature"], 5, unsupported_ok=True))
            self.assertIsNone(CLI.default_tool([str(script), "fail"], 5, unsupported_ok=True))
            # ... ni lo es ninguna salida con error si quien llama no lo pide, aunque lleve ese texto y
            # sea un `getvcp 10`: un `setvcp` que falla no cuenta como escrito.
            for argv in (["getvcp", "10"], ["setvcp", "10", "5"], ["detect"], []):
                with self.subTest(argv=argv):
                    self.assertIsNone(CLI.default_tool([str(script), "nofeature_err", *argv], 5))
                    self.assertIsNone(CLI.default_tool([str(script), "nofeature_err", *argv], 5,
                                                       unsupported_ok=False))
            started = time.monotonic()
            self.assertIsNone(CLI.default_tool([str(script), "hang"], 1))
            self.assertLess(time.monotonic() - started, 10)
        self.assertIsNone(CLI.default_tool(["/nonexistent/tool"], 1))

    def test_the_brightness_commands_are_documented(self):
        docs = (ROOT / "docs/MODULOS.md").read_text(encoding="utf-8")
        section = docs.split("### Pantallas (", 1)[1].split("\n### ", 1)[0]
        for name in ("brightness", "brightness-set"):
            with self.subTest(name=name):
                self.assertIn(f"| `{name}", section)


class ArrangeTests(unittest.TestCase):
    def arrange(self, argv, *outputs):
        sway = FakeSway(outputs=list(outputs))
        code, result = run_main(argv, sway)
        self.assertEqual((code, result["ok"]), (0, True))
        state = sway.state()
        return ({name: (item["x"], item["y"]) for name, item in state.items() if item["active"]},
                {name: item["transform"] for name, item in state.items() if item["active"]})

    def test_move_leaves_the_layout_from_zero_without_changing_how_the_screens_relate(self):
        # Llevada a la izquierda o encima de las demás, la pantalla tendría coordenadas negativas
        # (Xwayland las rechaza): se desplaza todo el conjunto hasta 0 0.
        outputs = screen("DP-1"), screen("DP-2", 1920, 0, 1280, 720)
        for destination, expected in (
            ((-1280, 0), {"DP-2": (0, 0), "DP-1": (1280, 0)}),
            ((0, -720), {"DP-2": (0, 0), "DP-1": (0, 720)}),
            ((-1280, 360), {"DP-2": (0, 360), "DP-1": (1280, 0)}),
            ((1920, 360), {"DP-1": (0, 0), "DP-2": (1920, 360)}),
            # Lejos, con un hueco: se cierra.
            ((5000, 100), {"DP-1": (0, 0), "DP-2": (1920, 100)}),
        ):
            with self.subTest(destination=destination):
                positions, _ = self.arrange(["move", "DP-2", *map(str, destination)], *outputs)
                self.assertEqual(positions, expected)
                self.assertEqual((min(x for x, _ in positions.values()), min(y for _, y in positions.values())),
                                 (0, 0))

    def test_move_to_a_place_that_leaves_a_gap_closes_the_gap(self):
        # La relación solo se conserva si no quedan huecos: aquí DP-2 queda pegada a DP-1.
        positions, _ = self.arrange(["move", "DP-2", "3000", "0"], screen("DP-1"), screen("DP-2", 1920))
        self.assertEqual(positions, {"DP-1": (0, 0), "DP-2": (1920, 0)})

    def test_move_brings_a_layout_that_does_not_start_at_zero_to_zero(self):
        outputs = screen("DP-1", 100, 50), screen("DP-2", 2020, 50)
        positions, _ = self.arrange(["move", "DP-2", "2020", "50"], *outputs)
        self.assertEqual(positions, {"DP-1": (0, 0), "DP-2": (1920, 0)})

    def test_move_to_where_it_already_is_changes_nothing(self):
        sway = FakeSway(outputs=[screen("DP-1"), screen("DP-2", 1920)])
        self.assertEqual(run_main(["move", "DP-2", "1920", "0"], sway), (0, {"ok": True, "unchanged": True}))
        self.assertEqual(sway.commands, [])

    def test_move_with_three_screens_keeps_their_relation_and_never_goes_negative(self):
        row = screen("DP-1"), screen("DP-2", 1920), screen("DP-3", 3840)
        for name, destination, expected in (
            ("DP-3", (-1920, 0), {"DP-3": (0, 0), "DP-1": (1920, 0), "DP-2": (3840, 0)}),
            ("DP-1", (1920, -1080), {"DP-1": (0, 0), "DP-2": (0, 1080), "DP-3": (1920, 1080)}),
        ):
            with self.subTest(name=name):
                sway = FakeSway(outputs=list(row))
                self.assertEqual(run_main(["move", name, *map(str, destination)], sway), (0, {"ok": True}))
                self.assertEqual({key: (item["x"], item["y"]) for key, item in sway.state().items()}, expected)
                self.assert_tiled(sway)

    def test_a_failed_move_restores_every_screen(self):
        # Sway acepta la orden de DP-1 y no la cumple: vuelven también las demás ya movidas.
        sway = FakeSway(outputs=[screen("DP-1"), screen("DP-2", 1920)], ignore={"1280"})
        before = sway.state()
        self.assertEqual(run_main(["move", "DP-2", "-1280", "0"], sway),
                         (1, {"ok": False, "error": "display.error_not_applied"}))
        self.assertEqual(sway.state(), before)

    def assert_tiled(self, sway):
        """Sin solapes, y cada pantalla encendida unida a las demás por un borde."""
        rects = CLI.geometry(list(sway.state().values()))
        names = list(rects)
        for index, name in enumerate(names):
            for other in names[index + 1:]:
                self.assertFalse(CLI.overlapping(rects[name], rects[other]), rects)
        joined = names[:1]
        for name in joined:
            joined += [other for other in names
                       if other not in joined and CLI.touching(rects[name], rects[other])]
        self.assertEqual(sorted(joined), sorted(names), rects)

    def test_changing_scale_or_mode_repositions_the_neighbours(self):
        row = screen("DP-1"), screen("DP-2", 1920), screen("DP-3", 3840)
        column = screen("DP-1"), screen("DP-2", 0, 1080)
        halved = screen("DP-1", 0, 0, 960, 540, scale=2.0), screen("DP-2", 960)
        for argv, outputs, expected in (
            (["scale", "DP-1", "2"], row, {"DP-1": (0, 0), "DP-2": (960, 0), "DP-3": (2880, 0)}),
            (["scale", "DP-2", "2"], row, {"DP-1": (0, 0), "DP-2": (1920, 0), "DP-3": (2880, 0)}),
            (["scale", "DP-1", "1"], halved, {"DP-1": (0, 0), "DP-2": (1920, 0)}),
            (["scale", "DP-1", "1.5"], column, {"DP-1": (0, 0), "DP-2": (0, 720)}),
            (["mode", "DP-1", "1280x720@60Hz"], row, {"DP-1": (0, 0), "DP-2": (1280, 0), "DP-3": (3200, 0)}),
        ):
            with self.subTest(argv=argv, expected=expected):
                sway = FakeSway(outputs=list(outputs))
                self.assertEqual(run_main(argv, sway), (0, {"ok": True}))
                state = sway.state()
                self.assertEqual({name: (item["x"], item["y"]) for name, item in state.items()}, expected)
                self.assert_tiled(sway)

    def test_resizing_in_a_grid_leaves_no_gaps_or_overlaps(self):
        grid = [screen("DP-1"), screen("DP-2", 1920), screen("DP-3", 0, 1080), screen("DP-4", 1920, 1080)]
        for name in ("DP-1", "DP-2", "DP-3", "DP-4"):
            for value in ("0.5", "1.5", "2", "4"):
                with self.subTest(name=name, scale=value):
                    sway = FakeSway(outputs=grid)
                    self.assertEqual(run_main(["scale", name, value], sway), (0, {"ok": True}))
                    self.assert_tiled(sway)

    def test_a_shorter_neighbour_stays_joined(self):
        # DP-2 cuelga de la mitad baja de DP-1: al encoger DP-1 no puede quedar en diagonal.
        sway = FakeSway(outputs=[screen("DP-1"), screen("DP-2", 1920, 900)])
        self.assertEqual(run_main(["scale", "DP-1", "2"], sway), (0, {"ok": True}))
        self.assert_tiled(sway)

    def test_a_change_that_keeps_the_size_moves_nothing(self):
        for argv, outputs in ((["mode", "DP-1", "1920x1080@48Hz"], [screen("DP-1"), screen("DP-2", 2000)]),
                              (["scale", "DP-1", "2"], [screen("DP-1", 100)])):
            with self.subTest(argv=argv):
                sway = FakeSway(outputs=outputs)
                self.assertEqual(run_main(argv, sway), (0, {"ok": True}))
                self.assertFalse([call for call in sway.commands if "position" in call])

    def test_a_failed_reposition_restores_everything(self):
        # Sway acepta la orden que acerca DP-2 y no la cumple.
        sway = FakeSway(outputs=[screen("DP-1"), screen("DP-2", 1920)], ignore={"960"})
        before = sway.state()
        self.assertEqual(run_main(["scale", "DP-1", "2"], sway),
                         (1, {"ok": False, "error": "display.error_not_applied"}))
        self.assertEqual(sway.state(), before)

    def test_rotating_a_quarter_turn_moves_the_neighbours(self):
        row = screen("DP-1"), screen("DP-2", 1920), screen("DP-3", 3840)
        self.assertEqual(self.arrange(["rotate", "DP-1", "90"], *row)[0],
                         {"DP-1": (0, 0), "DP-2": (1080, 0), "DP-3": (3000, 0)})
        column = screen("DP-1"), screen("DP-2", 0, 1080)
        self.assertEqual(self.arrange(["rotate", "DP-1", "270"], *column)[0],
                         {"DP-1": (0, 0), "DP-2": (0, 1920)})
        turned = screen("DP-1", 0, 0, 1080, 1920, "90"), screen("DP-2", 1080)
        self.assertEqual(self.arrange(["rotate", "DP-1", "0"], *turned)[0],
                         {"DP-1": (0, 0), "DP-2": (1920, 0)})

    def test_rotating_never_leaves_two_outputs_overlapping(self):
        # La alta de la derecha y la de debajo se cruzarían al acercar una y bajar la otra: la alta
        # sigue pegada a la girada y sube lo justo (240) para no pisar a la de debajo.
        sway = FakeSway(outputs=[screen("DP-1"), screen("DP-2", 1920, 0, 1920, 2160), screen("DP-3", 0, 1080)])
        self.assertEqual(run_main(["rotate", "DP-1", "90"], sway), (0, {"ok": True}))
        self.assert_tiled(sway)
        rects = CLI.geometry(list(sway.state().values()))
        self.assertEqual({name: tuple(rect[:2]) for name, rect in rects.items()},
                         {"DP-1": (0, 240), "DP-2": (1080, 0), "DP-3": (0, 2160)})
        # Las que se tocaban se siguen tocando: no queda un hueco que el puntero no pueda cruzar.
        for first, second in (("DP-1", "DP-2"), ("DP-1", "DP-3"), ("DP-2", "DP-3")):
            self.assertTrue(CLI.touching(rects[first], rects[second]), (first, second, rects))

    def test_rotating_leaves_mirrored_outputs_together(self):
        outputs = screen("DP-1"), screen("DP-2", 1920), screen("DP-3", 1920)
        self.assertEqual(self.arrange(["rotate", "DP-1", "90"], *outputs)[0],
                         {"DP-1": (0, 0), "DP-2": (1080, 0), "DP-3": (1080, 0)})

    def test_moving_one_of_two_mirrored_outputs_pulls_it_apart_and_shifts_the_rest_from_zero(self):
        # DP-3 y DP-4 están espejadas; se lleva DP-4 a la izquierda de todas: DP-3 queda donde
        # estaba respecto a DP-2 y todo se desplaza hasta empezar en 0 0.
        outputs = screen("DP-1"), screen("DP-2", 1920), screen("DP-3", 3840), screen("DP-4", 3840)
        self.assertEqual(self.arrange(["move", "DP-4", "-1920", "0"], *outputs)[0],
                         {"DP-4": (0, 0), "DP-1": (1920, 0), "DP-2": (3840, 0), "DP-3": (5760, 0)})

    def test_an_overlapped_output_keeps_its_offset_when_its_group_moves(self):
        outputs = screen("DP-1"), screen("DP-3", 1920), screen("DP-4", 2240, 180, 1280, 720)
        self.assertEqual(self.arrange(["rotate", "DP-1", "90"], *outputs)[0],
                         {"DP-1": (0, 0), "DP-3": (1080, 0), "DP-4": (1400, 180)})

    def test_an_output_between_two_others_does_not_drag_them_into_each_other(self):
        # DP-2 pisa a las otras dos, que no se pisan: con su desfase, DP-3 acabaría bajo DP-1.
        outputs = (screen("DP-1", 0, 0, 1080, 1920, transform="90"), screen("DP-2", 640, 0, 1600, 900),
                   screen("DP-3", 1280, 720, 1280, 720))
        self.assertEqual(self.arrange(["rotate", "DP-1", "0"], *outputs)[0],
                         {"DP-1": (0, 0), "DP-2": (640, 0), "DP-3": (1920, 720)})

    def test_rotating_half_a_turn_joins_outputs_that_only_share_a_corner(self):
        # El tamaño no cambia, pero no puede quedar una disposición unida solo por una esquina.
        for corner in ((1920, 1080), (-1920, 1080), (1920, -1080), (-1920, -1080)):
            with self.subTest(corner=corner):
                sway = FakeSway(outputs=[screen("DP-1"), screen("DP-2", *corner)])
                self.assertEqual(run_main(["rotate", "DP-1", "180"], sway), (0, {"ok": True}))
                self.assert_tiled(sway)

    def test_restore_leaves_out_the_outputs_that_are_gone_or_off(self):
        entries = [{"name": "DP-1", "x": 0, "y": 0, "transform": "normal"},
                   {"name": "DP-2", "x": 1920, "y": 0, "transform": "normal"},
                   {"name": "DP-3", "x": 3840, "y": 0, "transform": "normal"}]
        outputs = [screen("DP-1", 0, 0, 1080, 1920, "90"), screen("DP-3", 0, 0, 0, 0, active=False)]
        sway = FakeSway(outputs=outputs)
        self.assertEqual(run_main(["restore", json.dumps(entries)], sway), (0, {"ok": True}))
        state = sway.state()
        self.assertEqual((state["DP-1"]["transform"], state["DP-3"]["active"]), ("normal", False))
        self.assertEqual({call[4] for call in sway.commands}, {"DP-1"})
        # El `apply` normal sigue siendo estricto: rechaza la orden entera.
        for missing in (entries[1], entries[2]):
            with self.subTest(missing=missing["name"]):
                strict = FakeSway(outputs=outputs)
                self.assertEqual(run_main(["apply", json.dumps([entries[0], missing])], strict),
                                 (1, {"ok": False, "error": "display.error_unknown_output"}))
                self.assertEqual(strict.commands, [])

    def test_restore_with_nothing_left_orders_nothing(self):
        sway = FakeSway(outputs=[screen("DP-1")])
        entries = json.dumps([{"name": "DP-2", "transform": "normal"}])
        self.assertEqual(run_main(["restore", entries], sway), (0, {"ok": True}))
        self.assertEqual(sway.commands, [])

    def test_restore_leaves_out_a_mode_that_is_not_announced(self):
        # En el conector puede haber ya otra pantalla: lo demás se repone igualmente.
        sway = FakeSway(outputs=[screen("DP-1", transform="180"), screen("DP-2", 1920)])
        entries = json.dumps([{"name": "DP-1", "transform": "normal"}, {"name": "DP-2", "mode": "800x600@60Hz"}])
        self.assertEqual(run_main(["restore", entries], sway), (0, {"ok": True}))
        self.assertEqual(sway.state()["DP-1"]["transform"], "normal")
        self.assertFalse([call for call in sway.commands if "mode" in call])

    IDENTITY: ClassVar[dict[str, str]] = {"make": "Dell", "model": "U2720Q", "serial": "AB12"}

    def test_restore_leaves_out_a_different_monitor_on_the_same_connector(self):
        for field in ("make", "model", "serial"):
            with self.subTest(differs=field):
                outputs = [screen("DP-1", transform="180"),
                           dict(screen("DP-2", 1920, transform="180"), **{**self.IDENTITY, field: "otro"})]
                entries = [{"name": "DP-1", "transform": "normal"},
                           {"name": "DP-2", **self.IDENTITY, "x": 0, "y": 1080, "transform": "normal",
                            "scale": 2, "mode": "1280x720@60Hz"}]
                sway = FakeSway(outputs=outputs)
                self.assertEqual(run_main(["restore", json.dumps(entries)], sway), (0, {"ok": True}))
                self.assertEqual(sway.state()["DP-1"]["transform"], "normal")
                self.assertEqual({call[4] for call in sway.commands}, {"DP-1"})
                # `apply`, que es estricto, rechaza la orden entera.
                strict = FakeSway(outputs=outputs)
                self.assertEqual(run_main(["apply", json.dumps(entries)], strict),
                                 (1, {"ok": False, "error": "display.error_unknown_output"}))
                self.assertEqual(strict.commands, [])

    def test_the_same_monitor_is_restored_by_what_status_says_of_it(self):
        # Lo que el panel manda es lo leído: sin caracteres de control y acotado.
        raw = {"make": "Dell\u202e\n", "model": "U" * 200, "serial": "AB\n12"}
        outputs = [dict(screen("DP-1", transform="180"), **raw)]
        read = run_main(["status"], FakeSway(outputs=outputs))[1]["outputs"][0]
        entry = {key: read[key] for key in ("name", "make", "model", "serial")}
        for action in ("restore", "apply"):
            with self.subTest(action=action):
                sway = FakeSway(outputs=outputs)
                argv = [action, json.dumps([{**entry, "transform": "normal"}])]
                self.assertEqual(run_main(argv, sway), (0, {"ok": True}))
                self.assertEqual(sway.state()["DP-1"]["transform"], "normal")

    def test_the_identity_alone_orders_nothing_and_is_validated(self):
        for entry in ({"name": "DP-1", **self.IDENTITY}, {"name": "DP-1", "serial": 1, "transform": "90"},
                      {"name": "DP-1", "make": "x" * (CLI.MAX_TEXT + 1), "transform": "90"},
                      {"name": "DP-1", **self.IDENTITY, "active": False, "transform": "90"}):
            with self.subTest(entry=entry):
                sway = FakeSway(outputs=[screen("DP-1")])
                self.assertEqual(run_main(["restore", json.dumps([entry])], sway),
                                 (1, {"ok": False, "error": "display.error_invalid_layout"}))
                self.assertEqual(sway.commands, [])
        CLI.validate_entry({"name": "DP-1", **self.IDENTITY, "active": False})

    def test_the_longest_identities_of_every_screen_fit_in_a_layout(self):
        longest = "\U0001f5b5" * CLI.MAX_TEXT
        entries = [{"name": f"DP-{index}", "make": longest, "model": longest, "serial": longest,
                    "mode": "1920x1080@60.001Hz", "scale": 1.25, "transform": "flipped-270", "x": -100000,
                    "y": -100000} for index in range(CLI.MAX_OUTPUTS)]
        self.assertEqual(CLI.parse_layout(json.dumps(entries, ensure_ascii=False)), entries)

    # orden y pantallas en las que tiene algo que ordenar o, la última, nada que cambiar.
    DIRECT = (
        (["mode", "DP-2", "1280x720@60Hz"], [screen("DP-1"), screen("DP-2", 1920)]),
        (["scale", "DP-2", "2"], [screen("DP-1"), screen("DP-2", 1920)]),
        (["rotate", "DP-2", "90"], [screen("DP-1"), screen("DP-2", 1920)]),
        (["position", "DP-2", "0", "1080"], [screen("DP-1"), screen("DP-2", 1920)]),
        (["move", "DP-2", "-1920", "0"], [screen("DP-1"), screen("DP-2", 1920)]),
        # Ya está donde se pide: con otro monitor tampoco se responde que no hay nada que cambiar.
        (["move", "DP-2", "1920", "0"], [screen("DP-1"), screen("DP-2", 1920)]),
    )

    def test_a_direct_order_is_not_applied_to_a_different_monitor_on_the_connector(self):
        for order, outputs in self.DIRECT:
            for field in ("make", "model", "serial"):
                with self.subTest(order=order, differs=field):
                    sway = FakeSway(outputs=[outputs[0], dict(outputs[1], **{**self.IDENTITY, field: "otro"})])
                    self.assertEqual(run_main([*order, json.dumps(self.IDENTITY)], sway),
                                     (1, {"ok": False, "error": "display.error_unknown_output"}))
                    self.assertEqual(sway.commands, [])

    def test_a_direct_order_is_applied_to_the_monitor_it_names(self):
        for order, outputs in self.DIRECT:
            with self.subTest(order=order):
                connected = [outputs[0], dict(outputs[1], **self.IDENTITY)]
                named, unnamed = FakeSway(outputs=connected), FakeSway(outputs=connected)
                result = run_main(order, unnamed)
                self.assertEqual(result[0], 0, result)
                self.assertEqual(run_main([*order, json.dumps(self.IDENTITY)], named), result)
                self.assertEqual(named.commands, unnamed.commands)

    def test_the_identity_of_a_direct_order_is_validated(self):
        bad = ("no", "[" * 5000, "[]", "{}", json.dumps({"make": "Dell", "model": "U2720Q"}),
               json.dumps({**self.IDENTITY, "name": "DP-2"}), json.dumps({**self.IDENTITY, "serial": 1}),
               json.dumps({**self.IDENTITY, "make": "x" * (CLI.MAX_TEXT + 1)}),
               json.dumps(self.IDENTITY) + " " * CLI.MAX_LAYOUT_BYTES)
        for order, outputs in self.DIRECT:
            for text in bad:
                with self.subTest(order=order, identity=text[:60]):
                    sway = FakeSway(outputs=outputs)
                    self.assertEqual(run_main([*order, text], sway),
                                     (1, {"ok": False, "error": "display.error_invalid_layout"}))
                    self.assertEqual(sway.commands, [])

    def test_restore_is_validated_like_apply(self):
        for argv, error in ((["restore"], "display.error_usage"),
                            (["restore", "{}"], "display.error_invalid_layout"),
                            (["restore", "[]"], "display.error_invalid_layout")):
            with self.subTest(argv=argv):
                sway = FakeSway(outputs=[screen("DP-1")])
                self.assertEqual(run_main(argv, sway), (1, {"ok": False, "error": error}))
                self.assertEqual(sway.commands, [])

    def test_rotation_keeps_the_flip(self):
        for current, angle, expected in (
            ("normal", "90", "90"), ("90", "0", "normal"), ("normal", "180", "180"),
            ("flipped", "270", "flipped-270"), ("flipped-90", "0", "flipped"),
        ):
            with self.subTest(current=current, angle=angle):
                _, transforms = self.arrange(["rotate", "DP-1", angle], screen("DP-1", transform=current))
                self.assertEqual(transforms, {"DP-1": expected})

    def test_invalid_requests_change_nothing(self):
        outputs = [screen("DP-1"), screen("DP-2", 1920), screen("DP-3", 0, 0, 0, 0, active=False)]
        for argv, error in (
            (["move", "DP-1", "0", "north"], "display.error_invalid_position"),
            (["move", "DP-1", "9999999999", "0"], "display.error_invalid_position"),
            (["move", "DP-1", "0"], "display.error_usage"),
            (["move", "DP-1"], "display.error_usage"),
            (["move", "DP-7", "0", "0"], "display.error_unknown_output"),
            (["move", "DP-3", "0", "0"], "display.error_unknown_output"),
            (["move", "DP 1;", "0", "0"], "display.error_invalid_name"),
            (["rotate", "DP-1", "45"], "display.error_invalid_transform"),
            (["rotate", "DP-3", "90"], "display.error_unknown_output"),
            (["rotate", "DP-1"], "display.error_usage"),
        ):
            with self.subTest(argv=argv):
                sway = FakeSway(outputs=outputs)
                self.assertEqual(run_main(argv, sway), (1, {"ok": False, "error": error}))
                self.assertEqual(sway.commands, [])

    def test_there_is_no_place_order_any_more(self):
        sway = FakeSway(outputs=[screen("DP-1"), screen("DP-2", 1920)])
        self.assertEqual(run_main(["place", "DP-1", "left"], sway),
                         (1, {"ok": False, "error": "display.error_usage"}))
        self.assertEqual(sway.commands, [])
        for name in ("occupies", "place", "SIDES", "ERROR_NO_NEIGHBOR"):
            self.assertFalse(hasattr(CLI, name), name)


class WriteTests(unittest.TestCase):
    def words(self, sway):
        return [call[3:] for call in sway.commands]

    def last_words(self, sway, name):
        """Las palabras del último comando `output` dirigido a esa pantalla."""
        return [words for words in self.words(sway) if words[1] == name][-1]

    def test_single_output_commands_are_applied_and_verified(self):
        for argv, expected, field, value in (
            (["position", "eDP-1", "-1920", "0"], ["position", "-1920", "0"], "x", -1920),
            (["transform", "eDP-1", "flipped-90"], ["transform", "flipped-90"], "transform", "flipped-90"),
            (["scale", "eDP-1", "1.25"], ["scale", "1.25"], "scale", 1.25),
            (["scale", "eDP-1", "1.33"], ["scale", "1.33"], "scale", 1.33),
            (["enable", "DP-9"], ["enable"], "active", True),
            (["disable", "eDP-1"], ["disable"], "active", False),
        ):
            with self.subTest(argv=argv):
                # Con otra encendida, un cambio de tamaño además recoloca (ArrangeTests).
                sway = FakeSway(outputs=[OUTPUTS[0], OUTPUTS[2]]) if argv[0] == "scale" else FakeSway()
                if argv[0] == "enable":
                    # DP-9 recuerda un sitio libre (junto a eDP-1): al encenderla no se mueve nada.
                    free = {**OUTPUTS[2], "rect": {"x": 1920, "y": 0, "width": 0, "height": 0}}
                    sway = FakeSway(outputs=[OUTPUTS[0], OUTPUTS[1], free])
                self.assertEqual(run_main(argv, sway), (0, {"ok": True}))
                self.assertEqual(self.words(sway), [["output", argv[1], *expected]])
                self.assertEqual(sway.state()[argv[1]][field], value)
                self.assertEqual(sway.calls[-1], [CLI.SWAYMSG, "-r", "-t", "get_outputs"])

    def test_enabling_an_active_output_or_disabling_a_disabled_one_does_nothing(self):
        for argv in (["enable", "eDP-1"], ["disable", "DP-9"]):
            with self.subTest(argv=argv):
                sway = FakeSway()
                self.assertEqual(run_main(argv, sway), (0, {"ok": True}))
                self.assertEqual(sway.commands, [])

    def test_the_last_active_output_is_never_disabled(self):
        for argv, outputs in ((["disable", "eDP-1"], [OUTPUTS[0], OUTPUTS[2]]),
                              (layout({"name": "eDP-1", "active": False},
                                      {"name": "HDMI-A-1", "active": False}), OUTPUTS)):
            with self.subTest(argv=argv):
                sway = FakeSway(outputs=outputs)
                self.assertEqual(run_main(argv, sway), (1, {"ok": False, "error": "display.error_last_output"}))
                self.assertEqual(sway.commands, [])

    def test_swapping_the_only_active_output_enables_before_disabling(self):
        sway = FakeSway(outputs=[OUTPUTS[0], OUTPUTS[2]])
        argv = layout({"name": "eDP-1", "active": False}, {"name": "DP-9", "active": True})
        self.assertEqual(run_main(argv, sway), (0, {"ok": True}))
        self.assertEqual(self.words(sway), [["output", "DP-9", "enable"], ["output", "eDP-1", "disable"]])

    def test_the_only_output_stays_on_when_the_replacement_does_not_light_up(self):
        sway = FakeSway(outputs=[OUTPUTS[0], OUTPUTS[2]], ignore={"enable"})
        argv = layout({"name": "eDP-1", "active": False}, {"name": "DP-9", "active": True})
        code, result = run_main(argv, sway)
        self.assertEqual((code, result["error"]), (1, "display.error_not_applied"))
        self.assertNotIn(["output", "eDP-1", "disable"], self.words(sway))
        self.assertTrue(sway.state()["eDP-1"]["active"])

    IDENTITY: ClassVar[dict[str, str]] = {"make": "Dell", "model": "U2720Q", "serial": "AB12"}

    def synced(self, state="disabled", **extra):
        """Dos pantallas encendidas; DP-1 informa de su sincronización adaptable."""
        return [dict(screen("DP-1"), adaptive_sync_status=state, **self.IDENTITY, **extra), screen("DP-2", 1920)]

    def test_adaptive_sync_is_set_and_verified_on_a_screen_that_supports_it(self):
        for argv, state, expected in ((["vrr", "DP-1", "on"], "disabled", True),
                                      (["vrr", "DP-1", "off"], "enabled", False)):
            with self.subTest(argv=argv):
                sway = FakeSway(outputs=self.synced(state))
                self.assertEqual(run_main(argv, sway), (0, {"ok": True}))
                self.assertEqual(self.words(sway), [["output", "DP-1", "adaptive_sync", argv[2]]])
                self.assertIs(sway.state()["DP-1"]["vrr"], expected)
                self.assertEqual(sway.calls[-1], [CLI.SWAYMSG, "-r", "-t", "get_outputs"])

    def test_adaptive_sync_that_the_screen_does_not_take_is_reported_not_faked(self):
        sway = FakeSway(outputs=self.synced(no_vrr=True))
        # Sway responde bien y la salida sigue sin activarla: se repone y no es un fallo.
        self.assertEqual(run_main(["vrr", "DP-1", "on"], sway), (0, {"ok": True, "unsupported": True}))
        self.assertIs(sway.state()["DP-1"]["vrr"], False)
        self.assertEqual(self.words(sway)[0], ["output", "DP-1", "adaptive_sync", "on"])
        self.assertEqual(self.last_words(sway, "DP-1")[-2:], ["adaptive_sync", "off"])
        self.assertTrue(all(item["power"] for item in sway.state().values()))

    def test_adaptive_sync_is_not_ordered_without_the_screen_stating_it(self):
        # Sin `adaptive_sync_status` no hay con qué comprobar el cambio: no se manda nada.
        sway = FakeSway(outputs=[screen("DP-1"), screen("DP-2", 1920)])
        self.assertEqual(run_main(["vrr", "DP-1", "on"], sway), (0, {"ok": True, "unsupported": True}))
        self.assertEqual(sway.commands, [])

    def test_turning_adaptive_sync_off_that_does_not_take_restores_it_and_fails(self):
        sway = FakeSway(outputs=self.synced("enabled"), ignore={"adaptive_sync"})
        code, result = run_main(["vrr", "DP-1", "off"], sway)
        self.assertEqual((code, result), (1, {"ok": False, "error": "display.error_not_applied"}))
        self.assertIs(sway.state()["DP-1"]["vrr"], True)

    def test_turning_adaptive_sync_on_fails_when_something_else_does_not_apply(self):
        # La salida tampoco admite la sincronización adaptable, pero hay otro fallo: no es «unsupported».
        sway_modes = {"width": 1280, "height": 720, "refresh": 60000}
        for label, options in (
                ("otra pantalla pierde la imagen", {"degrade": {"adaptive_sync": "DP-2"}}),
                ("el modo cambia", {"drift": {"adaptive_sync": ("DP-1", {"current_mode": sway_modes})}})):
            with self.subTest(label=label):
                sway = FakeSway(outputs=self.synced(no_vrr=True), **options)
                code, result = run_main(["vrr", "DP-1", "on"], sway)
                self.assertEqual((code, result), (1, {"ok": False, "error": "display.error_not_applied"}))
                # Y se ha repuesto todo: la imagen, el modo y la sincronización.
                state = sway.state()
                self.assertIs(state["DP-1"]["vrr"], False)
                self.assertEqual(state["DP-1"]["mode"], "1920x1080@60Hz")
                self.assertTrue(all(item["power"] for item in state.values()))

    def test_turning_adaptive_sync_on_is_not_unsupported_when_the_state_cannot_be_read(self):
        class Garbled(FakeSway):
            def __call__(self, argv):
                # Tras la primera orden, Sway deja de responder con algo legible.
                if argv[:3] == [CLI.SWAYMSG, "-r", "-t"] and self.commands:
                    return "{"
                return super().__call__(argv)

        sway = Garbled(outputs=self.synced(no_vrr=True))
        code, result = run_main(["vrr", "DP-1", "on"], sway)
        self.assertEqual(code, 1)
        self.assertIs(result["ok"], False)
        self.assertNotIn("unsupported", result)

    def test_adaptive_sync_that_works_is_never_reported_unsupported(self):
        sway = FakeSway(outputs=self.synced())
        self.assertEqual(run_main(["vrr", "DP-1", "on"], sway), (0, {"ok": True}))

    def test_enabling_a_screen_whose_remembered_place_is_taken_finds_it_a_free_one(self):
        # Sway vuelve a la posición que guardó: aquí es la de DP-1, que la pisaría.
        sway = FakeSway(outputs=[screen("DP-1"), screen("DP-2", active=False)])
        self.assertEqual(run_main(["enable", "DP-2"], sway), (0, {"ok": True}))
        state = sway.state()
        self.assertTrue(state["DP-2"]["active"] and state["DP-2"]["power"])
        first = [state["DP-1"][key] for key in ("x", "y", "width", "height")]
        second = [state["DP-2"][key] for key in ("x", "y", "width", "height")]
        self.assertFalse(CLI.overlapping(first, second))
        self.assertTrue(CLI.touching(first, second))
        self.assertEqual((state["DP-1"]["x"], state["DP-1"]["y"]), (0, 0))

    def test_enabling_a_screen_that_would_overlap_moves_only_that_screen(self):
        # Las otras tienen huecos y coordenadas negativas que el usuario no ha pedido cambiar.
        outputs = [OUTPUTS[0], OUTPUTS[1], OUTPUTS[2]]  # DP-9 recuerda 0 0 y pisaría a eDP-1
        sway = FakeSway(outputs=outputs)
        before = sway.state()
        self.assertEqual(run_main(["enable", "DP-9"], sway), (0, {"ok": True}))
        state = sway.state()
        for name in ("eDP-1", "HDMI-A-1"):
            self.assertEqual((state[name]["x"], state[name]["y"]), (before[name]["x"], before[name]["y"]), name)
        self.assertEqual([call[1] for call in self.words(sway) if "position" in call], ["DP-9"])
        rects = {name: [item[key] for key in ("x", "y", "width", "height")]
                 for name, item in state.items() if item["active"]}
        self.assertFalse(any(CLI.overlapping(rects["DP-9"], rects[other]) for other in ("eDP-1", "HDMI-A-1")))
        self.assertTrue(CLI.touching(rects["DP-9"], rects["eDP-1"]) or CLI.touching(rects["DP-9"], rects["HDMI-A-1"]))

    def test_enabling_an_active_screen_without_image_does_not_move_the_others(self):
        # Está activa pero sin imagen: cuenta como recién encendida y las demás conservan sus huecos.
        outputs = [screen("DP-1"), dict(screen("DP-2", 1920, 0), power=False), screen("DP-3", 5000, 0)]
        sway = FakeSway(outputs=outputs)
        self.assertEqual(run_main(["enable", "DP-2"], sway), (0, {"ok": True}))
        state = sway.state()
        self.assertTrue(state["DP-2"]["power"])
        self.assertEqual({name: (item["x"], item["y"]) for name, item in state.items()},
                         {"DP-1": (0, 0), "DP-2": (1920, 0), "DP-3": (5000, 0)})
        self.assertEqual([call for call in self.words(sway) if "position" in call], [])

    def test_enabling_an_active_screen_without_image_keeps_it_duplicating_another(self):
        # Ya estaba en su sitio, encima de DP-1: encenderla no la aparta.
        outputs = [screen("DP-1"), dict(screen("DP-2"), power=False), screen("DP-3", 1920)]
        sway = FakeSway(outputs=outputs)
        self.assertEqual(run_main(["enable", "DP-2"], sway), (0, {"ok": True}))
        state = sway.state()
        self.assertTrue(state["DP-2"]["power"])
        self.assertEqual({name: (item["x"], item["y"]) for name, item in state.items()},
                         {"DP-1": (0, 0), "DP-2": (0, 0), "DP-3": (1920, 0)})
        self.assertEqual([call for call in self.words(sway) if "position" in call], [])

    def test_applying_a_mode_to_an_active_screen_without_image_does_not_move_the_others(self):
        # Sin posición pedida, solo se enciende y se cambia el modo: las demás no se tocan.
        outputs = [screen("DP-1"), dict(screen("DP-2", 1920, 0), power=False), screen("DP-3", 5000, 0)]
        sway = FakeSway(outputs=outputs)
        argv = layout({"name": "DP-2", "active": True, "mode": "1280x720@60Hz"})
        self.assertEqual(run_main(argv, sway), (0, {"ok": True}))
        state = sway.state()
        self.assertTrue(state["DP-2"]["power"])
        self.assertEqual({name: (item["x"], item["y"]) for name, item in state.items()},
                         {"DP-1": (0, 0), "DP-2": (1920, 0), "DP-3": (5000, 0)})
        self.assertEqual([call for call in self.words(sway) if "position" in call], [])

    def test_enabling_a_screen_with_a_free_remembered_place_does_not_move_anything(self):
        sway = FakeSway(outputs=[screen("DP-1"), screen("DP-2", 1920, 0, active=False)])
        self.assertEqual(run_main(["enable", "DP-2"], sway), (0, {"ok": True}))
        state = sway.state()
        self.assertEqual((state["DP-2"]["x"], state["DP-2"]["y"]), (1920, 0))
        self.assertEqual([call for call in self.words(sway) if "position" in call], [])

    def test_adaptive_sync_rejects_a_disabled_screen_an_unknown_one_and_a_different_monitor(self):
        wrong = json.dumps({**self.IDENTITY, "serial": "otro"})
        for argv, outputs, error in (
                (["vrr", "DP-9", "on"], OUTPUTS, "display.error_unknown_output"),
                (["vrr", "DP-7", "on"], OUTPUTS, "display.error_unknown_output"),
                (["vrr", "DP-1", "on", wrong], self.synced(), "display.error_unknown_output"),
                (["vrr", "DP-1", "maybe"], self.synced(), "display.error_usage"),
                (["vrr", "DP-1"], self.synced(), "display.error_usage"),
                (["vrr", "DP-1;x", "on"], self.synced(), "display.error_invalid_name")):
            with self.subTest(argv=argv):
                sway = FakeSway(outputs=outputs)
                self.assertEqual(run_main(argv, sway), (1, {"ok": False, "error": error}))
                self.assertEqual(sway.commands, [])

    def test_adaptive_sync_is_ordered_for_the_monitor_shown(self):
        sway = FakeSway(outputs=self.synced())
        self.assertEqual(run_main(["vrr", "DP-1", "on", json.dumps(self.IDENTITY)], sway), (0, {"ok": True}))
        self.assertIs(sway.state()["DP-1"]["vrr"], True)

    def test_enabling_and_disabling_take_the_identity_of_the_monitor_shown(self):
        wrong = json.dumps({**self.IDENTITY, "model": "otro"})
        for action in ("enable", "disable"):
            with self.subTest(action=action):
                sway = FakeSway(outputs=self.synced(), ignore=())
                self.assertEqual(run_main([action, "DP-1", wrong], sway),
                                 (1, {"ok": False, "error": "display.error_unknown_output"}))
                self.assertEqual(sway.commands, [])
        sway = FakeSway(outputs=self.synced())
        self.assertEqual(run_main(["disable", "DP-1", json.dumps(self.IDENTITY)], sway), (0, {"ok": True}))
        self.assertFalse(sway.state()["DP-1"]["active"])

    def test_the_last_lit_screen_is_not_disabled_even_with_the_identity(self):
        sway = FakeSway(outputs=[dict(screen("DP-1"), **self.IDENTITY), screen("DP-2", 1920, active=False)])
        self.assertEqual(run_main(["disable", "DP-1", json.dumps(self.IDENTITY)], sway),
                         (1, {"ok": False, "error": "display.error_last_output"}))
        self.assertEqual(sway.commands, [])

    def test_apply_takes_adaptive_sync_and_rejects_what_is_not_a_boolean(self):
        sway = FakeSway(outputs=self.synced())
        self.assertEqual(run_main(layout({"name": "DP-1", "vrr": True}), sway), (0, {"ok": True}))
        self.assertIs(sway.state()["DP-1"]["vrr"], True)
        for value in ("on", 1, None, [True]):
            with self.subTest(value=value):
                sway = FakeSway(outputs=self.synced())
                self.assertEqual(run_main(layout({"name": "DP-1", "vrr": value}), sway),
                                 (1, {"ok": False, "error": "display.error_invalid_layout"}))
                self.assertEqual(sway.commands, [])

    def test_a_failed_change_puts_adaptive_sync_back_with_the_rest(self):
        # El cambio de DP-2 no llega a aplicarse: el de DP-1, que sí, se deshace.
        sway = FakeSway(outputs=self.synced("enabled"), ignore={"1280x720@60Hz"})
        argv = layout({"name": "DP-1", "vrr": False}, {"name": "DP-2", "mode": "1280x720@60Hz"})
        self.assertEqual(run_main(argv, sway), (1, {"ok": False, "error": "display.error_not_applied"}))
        self.assertIs(sway.state()["DP-1"]["vrr"], True)
        self.assertEqual(self.last_words(sway, "DP-1")[-2:], ["adaptive_sync", "on"])

    def test_apply_sets_the_whole_layout(self):
        sway = FakeSway()
        argv = layout(
            {"name": "eDP-1", "mode": "1280x720@60Hz", "scale": 1.25, "transform": "180", "x": 0, "y": 0},
            {"name": "DP-9", "active": True, "x": 1024, "y": 0},
            {"name": "HDMI-A-1", "active": False},
        )
        self.assertEqual(run_main(argv, sway), (0, {"ok": True}))
        self.assertEqual(self.words(sway), [
            ["output", "HDMI-A-1", "disable"],
            ["output", "eDP-1", "mode", "1280x720@60Hz", "scale", "1.25", "transform", "180",
             "position", "0", "0"],
            ["output", "DP-9", "enable", "position", "1024", "0"],
        ])
        self.assertEqual([name for name, item in sway.state().items() if item["active"]], ["eDP-1", "DP-9"])

    def test_a_partial_failure_restores_the_previous_layout(self):
        argv = layout(
            {"name": "DP-9", "active": True, "x": 3000, "y": 0},
            {"name": "eDP-1", "mode": "1280x720@60Hz", "scale": 2, "transform": "90", "x": 100, "y": 50},
            {"name": "HDMI-A-1", "active": False},
        )
        for options, key in (({"fail": {"1280x720@60Hz"}}, "display.error_swaymsg"),
                             ({"ignore": {"1280x720@60Hz"}}, "display.error_not_applied")):
            with self.subTest(key=key):
                sway = FakeSway(**{name: set(words) for name, words in options.items()})
                before = sway.state()
                self.assertEqual(run_main(argv, sway), (1, {"ok": False, "error": key}))
                self.assertEqual(sway.state(), before)

    def test_restoring_a_screen_without_a_place_leaves_no_gaps_or_overlaps(self):
        eDP = screen("eDP-1")
        narrow = screen("eDP-1", 0, 0, 960, 540, scale=2.0)
        half = screen("HDMI-A-1", 1920, 0, 960, 540, scale=2.0)
        # nombre: (pantallas tal como están, lo que se repone de HDMI-A-1, posiciones que quedan)
        cases = {
            "turned back beside": ([eDP, screen("HDMI-A-1", 1920, 0, 1080, 1920, "90")],
                                   {"transform": "normal"}, {"eDP-1": (0, 0), "HDMI-A-1": (1920, 0)}),
            "turned back over a neighbour": (
                [screen("eDP-1", 1080), screen("HDMI-A-1", 0, 0, 1080, 1920, "90")], {"transform": "normal"},
                {"eDP-1": (1920, 0), "HDMI-A-1": (0, 0)}),
            "back over a wider neighbour": (
                [eDP, screen("HDMI-A-1", 1600)], {"transform": "normal"},
                {"eDP-1": (0, 0), "HDMI-A-1": (1920, 0)}),
            "back beyond a narrower neighbour": (
                [narrow, screen("HDMI-A-1", 1920)], {"transform": "normal"},
                {"eDP-1": (0, 0), "HDMI-A-1": (960, 0)}),
            "on top of another": (
                [eDP, screen("HDMI-A-1")], {"transform": "normal"}, {"eDP-1": (0, 0), "HDMI-A-1": (0, 1080)}),
            "scaled back": ([eDP, half], {"scale": 1}, {"eDP-1": (0, 0), "HDMI-A-1": (1920, 0)}),
            "scaled back between two": (
                [eDP, half, screen("DP-2", 2880)], {"scale": 1},
                {"eDP-1": (0, 0), "HDMI-A-1": (1920, 0), "DP-2": (3840, 0)}),
            "mirrored, only its mode": (
                [eDP, screen("HDMI-A-1")], {"mode": "1920x1080@48Hz"}, {"eDP-1": (0, 0), "HDMI-A-1": (0, 0)}),
            "mode that leaves a gap": (
                [eDP, screen("HDMI-A-1", 1920), screen("DP-2", 3840)], {"mode": "1280x720@60Hz"},
                {"eDP-1": (0, 0), "HDMI-A-1": (1920, 0), "DP-2": (3200, 0)}),
        }
        for name, (outputs, settings, expected) in cases.items():
            with self.subTest(case=name):
                sway = FakeSway(outputs=outputs)
                self.assertEqual(run_main(layout({"name": "HDMI-A-1", **settings}), sway), (0, {"ok": True}))
                self.assertEqual({other: (item["x"], item["y"]) for other, item in sway.state().items()},
                                 expected)

    def assert_joined(self, sway):
        """Cada pantalla encendida alcanza a las demás por un borde o por estar superpuestas."""
        rects = CLI.geometry(list(sway.state().values()))
        joined = list(rects)[:1]
        for name in joined:
            joined += [other for other in rects if other not in joined
                       and (CLI.touching(rects[name], rects[other]) or CLI.overlapping(rects[name], rects[other]))]
        self.assertEqual(sorted(joined), sorted(rects), rects)

    def test_restoring_a_screen_leaves_no_other_one_loose(self):
        # nombre: (pantallas tal como están, posiciones que quedan al reponer el giro de DP-1)
        cases = {
            "joined only by a corner": (
                [screen("DP-1", 0, 0, 1080, 1920, "90"), screen("DP-2", 0, 0, 1280, 720),
                 screen("DP-3", 1280, 0, 1280, 720)],
                {"DP-1": (0, 720), "DP-2": (0, 0), "DP-3": (1280, 0)}),
            "already loose": (
                [screen("DP-1", 3840), screen("DP-2", 1920), screen("DP-3", 0, 1080)],
                {"DP-1": (3840, 0), "DP-2": (1920, 0), "DP-3": (0, 0)}),
        }
        for name, (outputs, expected) in cases.items():
            with self.subTest(case=name):
                sway = FakeSway(outputs=outputs)
                self.assertEqual(run_main(layout({"name": "DP-1", "transform": "normal"}), sway), (0, {"ok": True}))
                self.assert_joined(sway)
                self.assertEqual({other: (item["x"], item["y"]) for other, item in sway.state().items()},
                                 expected)

    def test_restoring_one_of_three_screens_never_leaves_one_loose(self):
        spots = (0, 0), (1280, 0), (1920, 0), (3840, 0), (0, 720), (0, 1080), (1920, 1080)
        sizes = (1920, 1080), (1280, 720)
        turns = (1080, 1920, "90"), (1920, 1080, "normal")
        loose = []
        for turn, second, third in itertools.product(turns, sizes, sizes):
            for first_spot, second_spot, third_spot in itertools.product(spots, repeat=3):
                sway = FakeSway(outputs=[screen("DP-1", *first_spot, *turn), screen("DP-2", *second_spot, *second),
                                         screen("DP-3", *third_spot, *third)])
                self.assertEqual(run_main(layout({"name": "DP-1", "transform": "normal"}), sway), (0, {"ok": True}))
                rects = CLI.geometry(list(sway.state().values()))
                # La repuesta pide giro: no puede quedar encima de ninguna.
                self.assertFalse(any(CLI.overlapping(rects["DP-1"], rects[other]) for other in ("DP-2", "DP-3")),
                                 rects)
                try:
                    self.assert_joined(sway)
                except AssertionError:
                    loose.append((turn, second, third, first_spot, second_spot, third_spot))
        self.assertEqual(len(loose), 0, loose[:5])

    def test_a_layout_already_in_order_is_not_moved(self):
        # Ni siquiera para llevarla a 0 0: nada la pisa ni queda suelta.
        sway = FakeSway(outputs=[screen("eDP-1", 100), screen("HDMI-A-1", 2020)])
        self.assertEqual(run_main(layout({"name": "HDMI-A-1", "transform": "normal"}), sway), (0, {"ok": True}))
        self.assertEqual(self.words(sway), [["output", "HDMI-A-1", "transform", "normal"]])

    def restore_two(self, outputs, settings):
        """Repone sin posición las pantallas de `settings`, en ambos órdenes; da las posiciones que quedan."""
        results = []
        for names in (list(settings), list(reversed(settings))):
            sway = FakeSway(outputs=outputs)
            argv = layout(*({"name": name, **settings[name]} for name in names))
            self.assertEqual(run_main(argv, sway), (0, {"ok": True}))
            results.append({name: (item["x"], item["y"]) for name, item in sway.state().items()})
        self.assertEqual(results[0], results[1])
        return results[0]

    def test_restoring_two_screens_of_a_valid_row_moves_nothing(self):
        outputs = [screen("eDP-1"), screen("DP-2", 1920), screen("DP-1", 3840)]
        for settings in ({"mode": "1920x1080@60Hz"}, {"scale": 1}, {"transform": "normal"}):
            with self.subTest(settings=settings):
                self.assertEqual(self.restore_two(outputs, {"DP-1": settings, "DP-2": settings}),
                                 {"eDP-1": (0, 0), "DP-2": (1920, 0), "DP-1": (3840, 0)})

    def test_restoring_two_screens_never_takes_the_place_of_the_other(self):
        # DP-1 pisa a eDP-1 y DP-2 ya está en su sitio: DP-1 no puede quitárselo ni duplicarla.
        outputs = [screen("eDP-1"), screen("DP-1"), screen("DP-2", 1920)]
        for settings in ({"mode": "1920x1080@60Hz"}, {"transform": "normal"}):
            with self.subTest(settings=settings):
                # Sin transform, DP-1 puede seguir duplicando a eDP-1.
                expected = (0, 0) if "mode" in settings else (0, 1080)
                self.assertEqual(self.restore_two(outputs, {"DP-1": settings, "DP-2": settings}),
                                 {"eDP-1": (0, 0), "DP-1": expected, "DP-2": (1920, 0)})

    def test_two_mirrored_screens_without_a_place_move_together(self):
        outputs = [screen("eDP-1"), screen("DP-1", 5000), screen("DP-2", 5000)]
        for settings in ({"mode": "1920x1080@60Hz"}, {"scale": 1}):
            with self.subTest(settings=settings):
                self.assertEqual(self.restore_two(outputs, {"DP-1": settings, "DP-2": settings}),
                                 {"eDP-1": (0, 0), "DP-1": (1920, 0), "DP-2": (1920, 0)})

    def test_a_turned_screen_does_not_stay_on_top_of_one_that_only_changes_mode(self):
        outputs = [screen("eDP-1"), screen("DP-1", 1920), screen("DP-2", 1920)]
        self.assertEqual(
            self.restore_two(outputs, {"DP-1": {"transform": "normal"}, "DP-2": {"mode": "1920x1080@60Hz"}}),
            {"eDP-1": (0, 0), "DP-1": (1920, 1080), "DP-2": (1920, 0)})

    def test_a_failed_reattach_restores_everything(self):
        sway = FakeSway(outputs=[screen("eDP-1"), screen("HDMI-A-1", 1600)], ignore={"1920"})
        before = sway.state()
        self.assertEqual(run_main(layout({"name": "HDMI-A-1", "transform": "normal"}), sway),
                         (1, {"ok": False, "error": "display.error_not_applied"}))
        self.assertEqual(sway.state(), before)

    def test_apply_accepts_the_exact_scale_reported_by_status(self):
        # 123/120 no es representable con dos decimales y es lo que hay que reponer.
        for scale, sent in ((round(160 / 120, 6), "1.33333"), (1.025, "1.025")):
            with self.subTest(scale=scale):
                sway = FakeSway()
                self.assertEqual(run_main(layout({"name": "eDP-1", "scale": scale}), sway)[0], 0)
                self.assertEqual(self.words(sway), [["output", "eDP-1", "scale", sent]])

    def test_restoring_keeps_the_exact_scale(self):
        sway = FakeSway(outputs=[dict(OUTPUTS[0], scale=4 / 3), OUTPUTS[1]], ignore={"90"})
        code, result = run_main(["transform", "eDP-1", "90"], sway)
        self.assertEqual((code, result["error"]), (1, "display.error_not_applied"))
        self.assertIn("1.33333", [words for words in self.words(sway) if words[1] == "eDP-1"][-1])

    def test_a_failed_restore_is_reported(self):
        sway = FakeSway()
        # Sway deja la pantalla en otro sitio, tanto al aplicar como al restaurar.
        sway.apply = lambda name, words: FakeSway.apply(sway, name, ["position", "7", "7"])
        code, result = run_main(["position", "eDP-1", "5", "5"], sway)
        self.assertEqual((code, result), (1, {"ok": False, "error": "display.error_restore"}))

    def test_verification_rereads_a_bounded_number_of_times(self):
        sway = FakeSway(ignore={"90"})
        with patch.object(CLI, "restore", return_value=True):
            code, result = run_main(["transform", "eDP-1", "90"], sway)
        self.assertEqual((code, result["error"]), (1, "display.error_not_applied"))
        self.assertEqual(len(sway.calls) - len(sway.commands), 1 + CLI.VERIFY_ATTEMPTS)

    def test_verification_waits_for_a_delayed_change(self):
        # La primera lectura tras el comando aún muestra el estado anterior.
        sway = FakeSway(delay=2)
        self.assertEqual(run_main(["transform", "eDP-1", "270"], sway), (0, {"ok": True}))
        self.assertEqual(len(sway.commands), 1)
        self.assertEqual(sway.state()["eDP-1"]["transform"], "270")

    def disabled(self, sway):
        return [words[1] for words in self.words(sway) if "disable" in words]

    def test_no_output_is_disabled_until_the_new_one_is_active(self):
        sway = FakeSway(ignore={"enable"})
        before = sway.state()
        argv = layout({"name": "eDP-1", "active": False}, {"name": "HDMI-A-1", "active": False},
                      {"name": "DP-9", "active": True})
        self.assertEqual(run_main(argv, sway), (1, {"ok": False, "error": "display.error_not_applied"}))
        self.assertNotIn("eDP-1", self.disabled(sway))
        self.assertNotIn("HDMI-A-1", self.disabled(sway))
        self.assertFalse(sway.went_dark)
        self.assertEqual(sway.state(), before)

    def test_outputs_that_will_be_turned_off_do_not_count_as_on(self):
        # La nueva se enciende sin imagen: apagar las otras dos dejaría todo a oscuras.
        sway = FakeSway(unlit={"DP-9"})
        argv = layout({"name": "eDP-1", "active": False}, {"name": "HDMI-A-1", "active": False},
                      {"name": "DP-9", "active": True})
        self.assertEqual(run_main(argv, sway), (1, {"ok": False, "error": "display.error_last_output"}))
        self.assertNotIn("eDP-1", self.disabled(sway))
        self.assertNotIn("HDMI-A-1", self.disabled(sway))
        self.assertFalse(sway.went_dark)

    def test_the_restore_is_checked_after_sway_applies_it(self):
        # La restauración de eDP-1 no surte efecto, pero justo al enviarla aún se lee lo anterior.
        sway = FakeSway(ignore={"normal"}, fail={"7"})
        argv = layout({"name": "eDP-1", "transform": "180"}, {"name": "HDMI-A-1", "x": 7, "y": 7})
        self.assertEqual(run_main(argv, sway), (1, {"ok": False, "error": "display.error_restore"}))
        self.assertEqual(sway.state()["eDP-1"]["transform"], "180")

    def test_restoring_keeps_a_custom_mode(self):
        custom = {"width": 1920, "height": 1080, "refresh": 75000}
        for options, key in (({"ignore": {"90"}}, "display.error_not_applied"),
                             ({"fail": {"90"}}, "display.error_swaymsg")):
            with self.subTest(key=key):
                sway = FakeSway(outputs=[dict(OUTPUTS[0], current_mode=custom), OUTPUTS[1]],
                                **{name: set(words) for name, words in options.items()})
                before = sway.state()
                self.assertEqual(run_main(["transform", "eDP-1", "90"], sway), (1, {"ok": False, "error": key}))
                self.assertEqual(sway.state(), before)
                self.assertIn(["mode", "--custom", "1920x1080@75Hz"], [words[3:6] for words in self.words(sway)])

    def test_an_advertised_mode_is_restored_without_custom(self):
        # Aunque el modo actual quede fuera de los que se muestran en la lista acotada.
        modes = [{"width": 1000 + index, "height": 700, "refresh": 60000} for index in range(CLI.MAX_MODES + 1)]
        sway = FakeSway(outputs=[dict(OUTPUTS[0], modes=modes, current_mode=modes[-1]), OUTPUTS[1]], ignore={"90"})
        code, result = run_main(["transform", "eDP-1", "90"], sway)
        self.assertEqual((code, result["error"]), (1, "display.error_not_applied"))
        restored = [words for words in self.words(sway) if words[1] == "eDP-1"][-1]
        self.assertEqual(restored[2:4], ["enable", "mode"])
        self.assertNotIn("--custom", restored)

    def test_a_powered_off_output_does_not_count_as_on(self):
        outputs = [dict(OUTPUTS[0], power=False), OUTPUTS[1]]
        for argv in (["disable", "HDMI-A-1"],
                     layout({"name": "eDP-1", "scale": 1.25}, {"name": "HDMI-A-1", "active": False})):
            with self.subTest(argv=argv):
                sway = FakeSway(outputs=outputs)
                self.assertEqual(run_main(argv, sway), (1, {"ok": False, "error": "display.error_last_output"}))
                self.assertEqual(sway.commands, [])
        # La que no tiene imagen sí puede apagarse: queda la otra.
        sway = FakeSway(outputs=outputs)
        self.assertEqual(run_main(["disable", "eDP-1"], sway), (0, {"ok": True}))
        self.assertFalse(sway.went_dark)

    def test_an_output_that_loses_power_before_the_disable_does_not_count(self):
        sway = FakeSway()
        real = CLI.plan_layout

        def plan_then_power_off(entries, before):
            plan = real(entries, before)
            sway.replies["get_outputs"] = json.dumps([OUTPUTS[0], dict(OUTPUTS[1], power=False), OUTPUTS[2]])
            return plan

        with patch.object(CLI, "plan_layout", side_effect=plan_then_power_off):
            code, result = run_main(["disable", "eDP-1"], sway)
        self.assertEqual((code, result["error"]), (1, "display.error_last_output"))
        # No se llegó a enviar nada, así que tampoco se restaura.
        self.assertEqual(sway.commands, [])

    def assert_undone(self, sway, argv):
        before = sway.state()
        self.assertEqual(run_main(argv, sway), (1, {"ok": False, "error": "display.error_not_applied"}))
        self.assertEqual(sway.state(), before)

    def test_an_enabled_output_without_image_is_not_a_success(self):
        for argv in (["enable", "DP-9"], layout({"name": "DP-9", "active": True, "x": 3000, "y": 0})):
            with self.subTest(argv=argv):
                sway = FakeSway(unlit={"DP-9"})
                self.assert_undone(sway, argv)
                self.assertEqual(self.disabled(sway), ["DP-9"])

    def test_a_change_that_leaves_the_only_output_without_image_is_undone(self):
        sway = FakeSway(outputs=[OUTPUTS[0]], degrade={"1.25": "eDP-1"})
        self.assert_undone(sway, ["scale", "eDP-1", "1.25"])
        self.assertTrue(sway.state()["eDP-1"]["power"])

    def test_an_unlisted_output_that_loses_its_image_fails_the_change(self):
        for argv, word in ((["enable", "DP-9"], "enable"), (["scale", "HDMI-A-1", "1.25"], "1.25")):
            with self.subTest(argv=argv):
                self.assert_undone(FakeSway(degrade={word: "eDP-1"}), argv)

    def test_a_restore_that_leaves_an_output_without_image_is_reported(self):
        sway = FakeSway(outputs=[OUTPUTS[0]], ignore={"90"}, degrade={"normal": "eDP-1"})
        self.assertEqual(run_main(["transform", "eDP-1", "90"], sway),
                         (1, {"ok": False, "error": "display.error_restore"}))
        self.assertFalse(sway.state()["eDP-1"]["power"])

    # Modo al que Sway pasa eDP-1 por su cuenta cuando la gráfica no admite la combinación.
    FALLBACK = ("eDP-1", {"current_mode": {"width": 1280, "height": 720, "refresh": 60000}})

    def test_an_unlisted_output_that_changes_mode_fails_the_change(self):
        for argv, word in ((["enable", "DP-9"], "enable"), (["scale", "HDMI-A-1", "1.25"], "1.25")):
            with self.subTest(argv=argv):
                sway = FakeSway(drift={word: self.FALLBACK})
                self.assert_undone(sway, argv)
                self.assertEqual([words for words in self.words(sway)
                                  if words[1] == "eDP-1" and "mode" in words], [])

    def test_a_listed_output_keeps_its_mode_unless_another_is_asked(self):
        for argv, word in ((["scale", "eDP-1", "1.25"], "1.25"), (["transform", "eDP-1", "90"], "90"),
                           (["position", "eDP-1", "5", "5"], "position"),
                           (layout({"name": "eDP-1", "active": True, "scale": 1.25}), "1.25")):
            with self.subTest(argv=argv):
                self.assert_undone(FakeSway(drift={word: self.FALLBACK}), argv)

    def test_a_restore_that_leaves_an_unlisted_output_in_another_mode_is_reported(self):
        # «enable» solo viaja en la restauración de HDMI-A-1; eDP-1 no se ha tocado.
        sway = FakeSway(ignore={"1.25"}, drift={"enable": self.FALLBACK})
        self.assertEqual(run_main(["scale", "HDMI-A-1", "1.25"], sway),
                         (1, {"ok": False, "error": "display.error_restore"}))
        self.assertEqual(sway.state()["eDP-1"]["mode"], "1280x720@60Hz")
        # Solo se comprueba: fijarle un modo cambiaría la configuración de una no pedida.
        self.assertEqual([words for words in self.words(sway) if words[1] == "eDP-1" and "mode" in words], [])

    def test_sway_may_move_an_unlisted_output(self):
        moved = ("eDP-1", {"rect": {"x": 3000, "y": 0, "width": 1920, "height": 1080}})
        sway = FakeSway(drift={"1.25": moved})
        # Con su posición: sin ella, el CLI le buscaría sitio y fijaría el de todas.
        argv = layout({"name": "HDMI-A-1", "scale": 1.25, "x": -1440, "y": 120})
        self.assertEqual(run_main(argv, sway), (0, {"ok": True}))
        self.assertEqual(sway.state()["eDP-1"]["x"], 3000)

    def test_enabling_an_active_output_without_image_retries_and_checks_it(self):
        outputs = [dict(OUTPUTS[0], power=False), OUTPUTS[1]]
        for argv in (["enable", "eDP-1"], layout({"name": "eDP-1", "active": True})):
            with self.subTest(argv=argv, lights=False):
                sway = FakeSway(outputs=outputs, unlit={"eDP-1"})
                self.assert_undone(sway, argv)
                self.assertEqual(self.words(sway)[0], ["output", "eDP-1", "enable"])
            with self.subTest(argv=argv, lights=True):
                sway = FakeSway(outputs=outputs)
                self.assertEqual(run_main(argv, sway), (0, {"ok": True}))
                self.assertEqual(self.words(sway), [["output", "eDP-1", "enable"]])
                self.assertTrue(sway.state()["eDP-1"]["power"])

    def test_an_active_output_without_image_can_replace_the_only_lit_one(self):
        sway = FakeSway(outputs=[dict(OUTPUTS[0], power=False), OUTPUTS[1]])
        argv = layout({"name": "eDP-1", "active": True}, {"name": "HDMI-A-1", "active": False})
        self.assertEqual(run_main(argv, sway), (0, {"ok": True}))
        self.assertEqual(self.words(sway), [["output", "eDP-1", "enable"], ["output", "HDMI-A-1", "disable"]])
        self.assertFalse(sway.went_dark)

    def test_adjusting_a_powered_off_output_does_not_demand_an_image(self):
        sway = FakeSway(outputs=[dict(OUTPUTS[0], power=False)])
        self.assertEqual(run_main(["scale", "eDP-1", "1.25"], sway), (0, {"ok": True}))

    def test_invalid_write_arguments_never_reach_sway_commands(self):
        entry = {"name": "eDP-1", "scale": 1}
        cases = [
            (["position", "eDP-1", "1.5", "0"], "display.error_invalid_position"),
            (["position", "eDP-1", "0", "1 reload"], "display.error_invalid_position"),
            (["position", "eDP-1", "9999999", "0"], "display.error_invalid_position"),
            (["position", "DP-9", "0", "0"], "display.error_unknown_output"),
            (["position", "eDP-1", "0"], "display.error_usage"),
            (["transform", "eDP-1", "45"], "display.error_invalid_transform"),
            (["transform", "eDP-1", "90 anticlockwise"], "display.error_invalid_transform"),
            (["transform", "DP-9", "90"], "display.error_unknown_output"),
            (["enable", "DP-7"], "display.error_unknown_output"),
            (["enable", "*"], "display.error_invalid_name"),
            (["disable", "DP-7"], "display.error_unknown_output"),
            (["disable", "eDP-1;exit"], "display.error_invalid_name"),
            (["apply"], "display.error_usage"),
            (["apply", "no"], "display.error_invalid_layout"),
            (["apply", "[" * 5000], "display.error_invalid_layout"),
            (["apply", layout(entry)[1] + " " * CLI.MAX_LAYOUT_BYTES], "display.error_invalid_layout"),
            (["apply", "{}"], "display.error_invalid_layout"),
            (layout(), "display.error_invalid_layout"),
            (layout(entry, entry), "display.error_invalid_layout"),
            (layout({"name": "eDP-1"}), "display.error_invalid_layout"),
            (layout({"scale": 1, "x": 0}), "display.error_invalid_layout"),
            (layout({**entry, "exec": "x"}), "display.error_invalid_layout"),
            (layout({"name": "eDP-1", "active": 1}), "display.error_invalid_layout"),
            (layout({"name": "eDP-1", "active": False, "scale": 1}), "display.error_invalid_layout"),
            (["apply", '[{"name": "eDP-1", "scale": 1, "scale": 2}]'], "display.error_invalid_layout"),
            (layout({"name": "eDP-1", "scale": "1"}), "display.error_invalid_scale"),
            (layout({"name": "eDP-1", "scale": True}), "display.error_invalid_scale"),
            (layout({"name": "eDP-1", "scale": 1.255}), "display.error_invalid_scale"),
            (["apply", '[{"name": "eDP-1", "scale": NaN}]'], "display.error_invalid_scale"),
            (layout({"name": "eDP-1", "x": 0}), "display.error_invalid_position"),
            (layout({"name": "eDP-1", "x": 0, "y": 1.0}), "display.error_invalid_position"),
            (layout({"name": "eDP-1", "transform": ["90"]}), "display.error_invalid_transform"),
            (layout({"name": "eDP-1", "mode": 1}), "display.error_invalid_mode"),
            (layout({"name": "eDP-1", "mode": "1024x768@60Hz"}), "display.error_unknown_mode"),
            (layout({"name": "DP-9", "scale": 1}), "display.error_unknown_output"),
            (layout({"name": "DP-7", "active": False}), "display.error_unknown_output"),
            # Una entrada no válida detiene toda la disposición.
            (layout(entry, {"name": "HDMI-A-1", "scale": 9}), "display.error_invalid_scale"),
        ]
        for argv, key in cases:
            with self.subTest(argv=argv):
                sway = FakeSway()
                self.assertEqual(run_main(argv, sway), (1, {"ok": False, "error": key}))
                self.assertEqual(sway.commands, [])


if __name__ == "__main__":
    unittest.main()
