"""Módulo display: manifiesto, parsers puros, validación de argumentos y CLI con ejecutor inyectado."""

from importlib.util import module_from_spec, spec_from_file_location
from io import StringIO
import json
from pathlib import Path
import re
import subprocess
import sys
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[2]
MODULE_DIR = ROOT / "shell/modules/display"
sys.path.insert(0, str(ROOT / "lib"))

from swayshell.manifest import validate_manifest

_SPEC = spec_from_file_location("display_cli", MODULE_DIR / "display_cli.py")
CLI = module_from_spec(_SPEC)
_SPEC.loader.exec_module(CLI)

OUTPUTS = [
    {
        "name": "eDP-1", "make": "BOE", "model": "0x0BCA", "active": True, "scale": 1.0,
        "current_mode": {"width": 1920, "height": 1080, "refresh": 60001},
        "modes": [
            {"width": 1920, "height": 1080, "refresh": 60001},
            {"width": 1920, "height": 1080, "refresh": 60001},
            {"width": 1920, "height": 1080, "refresh": 48000},
            {"width": 1280, "height": 720, "refresh": 60000},
            {"width": 12, "height": 720, "refresh": 60000},
        ],
    },
    {"name": "HDMI-A-1", "make": "Dell‮\n", "model": "U2720Q", "active": True, "scale": 1.5,
     "current_mode": {"width": 3840, "height": 2160, "refresh": 0},
     "modes": [{"width": 3840, "height": 2160, "refresh": 0}]},
    {"name": "DP-9", "make": "X", "model": "Y", "active": False, "modes": []},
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
    """Sustituye a swaymsg: registra los argv y responde con fixtures."""

    def __init__(self, command_reply=SUCCESS, outputs=OUTPUTS, inputs=INPUTS):
        self.calls = []
        self.command_reply = command_reply
        self.replies = {"get_outputs": json.dumps(outputs), "get_inputs": json.dumps(inputs)}

    def __call__(self, argv):
        self.calls.append(list(argv))
        if argv[:3] == [CLI.SWAYMSG, "-r", "-t"]:
            return self.replies[argv[3]]
        return self.command_reply

    @property
    def commands(self):
        return [call for call in self.calls if "-t" not in call]


def run_main(argv, executor):
    out = StringIO()
    with patch.object(CLI.os, "geteuid", return_value=1000):
        code = CLI.main(argv, executor=executor, stdout=out)
    return code, json.loads(out.getvalue())


class ManifestTests(unittest.TestCase):
    def test_manifest_is_valid_optional_and_offline(self):
        data = json.loads((MODULE_DIR / "module.json").read_text())
        manifest = validate_manifest(data, MODULE_DIR)
        self.assertEqual(data["id"], "display")
        self.assertEqual(data["nameKey"], "module.display.name")
        self.assertIs(data["defaultEnabled"], False)
        self.assertEqual(data["defaultSection"], "right")
        self.assertIs(data["network"], False)
        self.assertEqual(manifest["id"], "display")

    def test_new_catalog_keys_cover_cli_errors_and_qml(self):
        catalogs = {lang: json.loads((ROOT / f"i18n/{lang}.json").read_text()) for lang in ("es", "en")}
        self.assertEqual(catalogs["es"]["module.display.name"], "Pantallas y teclado")
        self.assertEqual(catalogs["en"]["module.display.name"], "Displays and keyboard")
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
        self.assertNotRegex(panel, r"\b(?:Flickable|ListView|ScrollView)\b|\{\s*\.\.\.")
        self.assertIn("ScriptProcess", panel)
        for text in re.findall(r"^\s*Text\s*\{(.*?)^\s*\}\s*$", panel, re.M | re.S):
            self.assertIn("textFormat: Text.PlainText", text)
        self.assertIn('"display"', (ROOT / "shell/core/PanelHost.qml").read_text())

    def test_mode_change_reverts_unless_confirmed(self):
        panel = (MODULE_DIR / "Panel.qml").read_text()
        self.assertIn("readonly property int revertSeconds: 15", panel)
        self.assertIn("onClicked: panel.changeMode(entry.modelData)", panel)
        self.assertNotIn('panel.apply(["mode", entry.modelData.name', panel)
        self.assertIn('apply(["mode", pending.name, pending.previous])', panel)
        self.assertIn("onCanceled: panel.revertMode()", panel)
        self.assertIn("onConfirmed: panel.keepMode()", panel)
        self.assertRegex(panel, r"panel\.revertLeft <= 0\)\s*panel\.revertMode\(\)")
        # Cerrar el panel durante la cuenta atrás también restaura el modo anterior.
        self.assertRegex(panel, r"Component\.onDestruction:[^}]*pendingMode\.previous\][^}]*startDetached\(\)")
        self.assertIn("startDetached", (ROOT / "shell/core/ScriptProcess.qml").read_text())
        self.assertIn("pendingMode !== null", re.search(r"property bool busy:.*", panel).group(0))

    def test_reads_clear_errors_and_poll_while_open(self):
        panel = (MODULE_DIR / "Panel.qml").read_text()
        self.assertIn("readonly property string error: writeError || readError", panel)
        self.assertRegex(panel, r'panel\.keyboard = result\.keyboard;\s*panel\.readError = "";')
        self.assertRegex(panel, r"Timer \{\s*interval: 3000\s*repeat: true\s*running: !panel\.busy\s*"
                                r"onTriggered: panel\.refresh\(\)")
        self.assertIn("Component.onCompleted: refresh()", panel)


class ParserTests(unittest.TestCase):
    def test_outputs_keep_active_valid_entries_with_unique_modes(self):
        outputs = CLI.parse_outputs(OUTPUTS)
        self.assertEqual([o["name"] for o in outputs], ["eDP-1", "HDMI-A-1"])
        first = outputs[0]
        self.assertEqual(first["mode"], "1920x1080@60.001Hz")
        self.assertEqual(first["modes"], ["1920x1080@60.001Hz", "1920x1080@48Hz", "1280x720@60Hz"])
        self.assertEqual((first["make"], first["model"], first["scale"]), ("BOE", "0x0BCA", 1.0))
        self.assertEqual(outputs[1]["mode"], "3840x2160")
        self.assertEqual(outputs[1]["make"], "Dell")
        self.assertEqual(outputs[1]["scale"], 1.5)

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
            CLI.validate_name("DP-9", outputs)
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
        for value in ("0.4", "0", "4.1", "5", "10", "1.25", "1.", ".5", "-1", "1e1", "nan", "inf",
                      "1,5", "", "1 ", "01", "x", None):
            with self.subTest(value=value), self.assertRaises(CLI.DisplayError):
                CLI.validate_scale(value)


class CommandTests(unittest.TestCase):
    def test_status_combines_outputs_and_keyboard(self):
        sway = FakeSway()
        code, result = run_main(["status"], sway)
        self.assertEqual(code, 0)
        self.assertTrue(result["ok"])
        self.assertEqual([o["name"] for o in result["outputs"]], ["eDP-1", "HDMI-A-1"])
        self.assertEqual(result["keyboard"]["active"], "Spanish")
        self.assertEqual(sway.commands, [])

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
        self.assertEqual(sway.commands, [
            [CLI.SWAYMSG, "-r", "--", "output", "eDP-1", "mode", "1280x720@60Hz"],
            [CLI.SWAYMSG, "-r", "--", "output", "HDMI-A-1", "scale", "1.5"],
        ])

    def test_invalid_arguments_never_reach_sway_commands(self):
        cases = [
            (["mode", "eDP-1 reboot", "1280x720@60Hz"], "display.error_invalid_name"),
            (["mode", "eDP-1;reboot", "1280x720@60Hz"], "display.error_invalid_name"),
            (["scale", "$HOME", "1"], "display.error_invalid_name"),
            (["mode", "DP-9", "1280x720@60Hz"], "display.error_unknown_output"),
            (["mode", "eDP-1", "1280x720@60"], "display.error_invalid_mode"),
            (["mode", "eDP-1", "1280x720"], "display.error_unknown_mode"),
            (["mode", "eDP-1", "1024x768@60Hz"], "display.error_unknown_mode"),
            (["scale", "eDP-1", "4.5"], "display.error_invalid_scale"),
            (["scale", "eDP-1", "1.25"], "display.error_invalid_scale"),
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
            with patch.object(CLI.subprocess, "run", return_value=failed):
                with self.assertRaises(CLI.DisplayError):
                    CLI.default_executor([CLI.SWAYMSG])

    def test_tests_never_run_the_real_swaymsg(self):
        with patch.object(CLI.subprocess, "run", side_effect=AssertionError("swaymsg real")):
            code, result = run_main(["status"], FakeSway())
        self.assertEqual(code, 0)
        self.assertTrue(result["ok"])


if __name__ == "__main__":
    unittest.main()
