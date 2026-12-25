"""Escenas de pantallas: guardar, listar, recuperar y borrar la disposición con un nombre."""

import copy
import json
import os
import re
import stat
import subprocess
import sys
import tempfile
import time
import unicodedata
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from tests.unit import profile_env  # noqa: F401 - throwaway profile
from tests.unit import test_display as display_tests
from tests.unit.probe_process import lock_within
from tests.unit.test_display import CLI, DRIVER, OUTPUTS, QS, ROOT, FakeSway, run_main

PANEL = ROOT / "shell/modules/display/Panel.qml"
SCRIPT = ROOT / "shell/modules/display/display_cli.py"
NAME = "Trabajo"


def without(name, outputs=OUTPUTS):
    return [item for item in outputs if item["name"] != name]


class SceneTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name)
        self.path = self.base / "config/swayshell/display-scenes.json"
        environment = patch.dict(os.environ, {
            "HOME": str(self.base), "XDG_STATE_HOME": str(self.base / "state"),
            "XDG_CONFIG_HOME": str(self.base / "config"), "SWAYSOCK": "",
        })
        environment.start()
        self.addCleanup(environment.stop)

    def run_cli(self, *argv, sway=None):
        return run_main(list(argv), sway or FakeSway())

    def stored(self):
        return json.loads(self.path.read_text())["scenes"]

    def save(self, name=NAME, outputs=OUTPUTS, replace=False):
        argv = ("scene-save", name, "replace") if replace else ("scene-save", name)
        self.assertEqual(self.run_cli(*argv, sway=FakeSway(outputs=outputs)), (0, {"ok": True}))

    def monitors_of(self, outputs=OUTPUTS):
        """Las identidades de las pantallas tal como las da `status` (lo que recibe el panel)."""
        code, result = self.run_cli("status", sway=FakeSway(outputs=outputs))
        self.assertEqual(code, 0)
        return [{key: output[key] for key in ("name", "make", "model", "serial")} for output in result["outputs"]]

    def test_the_list_gives_the_monitors_it_was_computed_with_cleaned_as_status_gives_them(self):
        self.save()
        code, result = self.run_cli("scenes")
        self.assertEqual(code, 0)
        # Marca, modelo y serie saneados (sin caracteres de control ni de formato): los de HDMI-A-1 venían sucios.
        self.assertEqual(result["monitors"][:2], [
            {"name": "eDP-1", "make": "BOE", "model": "0x0BCA", "serial": "0x00000000"},
            {"name": "HDMI-A-1", "make": "Dell", "model": "U2720Q", "serial": "AB12"}])
        # Las mismas, y en el mismo orden, que las de `status`, también apagadas y sin las que `status` omite.
        self.assertEqual(result["monitors"], self.monitors_of())
        self.assertNotIn("HEADSET-1", [monitor["name"] for monitor in result["monitors"]])
        # Cada lista lleva los monitores de cuando se calculó, no los de otra vez.
        for outputs in (without("eDP-1"), without("HDMI-A-1"), without("eDP-1", without("HDMI-A-1"))):
            code, result = self.run_cli("scenes", sway=FakeSway(outputs=outputs))
            self.assertEqual(code, 0)
            self.assertEqual(result["monitors"], self.monitors_of(outputs))
        # Con el mismo conjunto de monitores, aunque cambien escala, posición o modo, salen las mismas identidades.
        moved = copy.deepcopy(OUTPUTS)
        moved[1].update(scale=2.0, rect={"x": 2400, "y": 0, "width": 1440, "height": 2560})
        self.assertEqual(self.run_cli("scenes", sway=FakeSway(outputs=moved))[1]["monitors"], self.monitors_of())

    def test_empty_until_saved_and_listed_sorted(self):
        self.assertEqual(self.run_cli("scenes"), (0, {"ok": True, "scenes": [], "monitors": self.monitors_of()}))
        for name in ("zeta", "Beta", "alfa"):
            self.save(name)
        code, result = self.run_cli("scenes")
        self.assertEqual(code, 0)
        self.assertEqual([item["name"] for item in result["scenes"]], ["alfa", "Beta", "zeta"])
        self.assertFalse(any(item["missing"] for item in result["scenes"]))

    def test_file_is_private_atomic_and_has_no_stray_files(self):
        self.save()
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(self.path.parent.stat().st_mode) & 0o077, 0)
        self.assertEqual([item.name for item in self.path.parent.iterdir()], [self.path.name])

    def test_save_keeps_stable_identity_and_layout(self):
        self.save()
        entries = {entry["key"]: entry for entry in self.stored()[NAME]}
        panel = entries["BOE 0x0BCA 0x00000000"]
        self.assertEqual((panel["name"], panel["active"], panel["mode"]), ("eDP-1", True, "1920x1080@60.001Hz"))
        self.assertEqual((panel["x"], panel["y"], panel["transform"]), (0, 0, "normal"))
        # Con una serie no utilizable manda el conector; el monitor apagado también consta.
        self.assertIn("HDMI-A-1", entries)
        self.assertIs(entries["X Y Z1"]["active"], False)
        self.assertNotIn("mode", entries["X Y Z1"])

    def test_overwrite_same_name(self):
        self.save()
        self.save(replace=True)
        self.assertEqual(list(self.stored()), [NAME])

    def test_a_monitor_lit_while_waiting_for_the_lock_is_still_turned_off(self):
        self.save(NAME, [copy.deepcopy(OUTPUTS[0]), copy.deepcopy(OUTPUTS[1])])
        sway = FakeSway()
        real_lock = CLI.output_lock

        @contextmanager
        def connecting_lock():
            # Mientras otro cambio tenía el cerrojo se enciende un monitor ajeno a la escena.
            with real_lock():
                sway.apply("DP-9", ["enable"])
                yield

        with patch.object(CLI, "output_lock", connecting_lock):
            self.assertEqual(self.run_cli("scene-apply", NAME, sway=sway), (0, {"ok": True}))
        self.assertFalse(sway.state()["DP-9"]["active"])
        # Las demás, que ya estaban como la escena, solo reciben su posición.
        self.assertEqual({call[4] for call in sway.commands}, {"DP-9", "eDP-1", "HDMI-A-1"})
        self.assertTrue(all(call[5] == "position" for call in sway.commands if call[4] != "DP-9"))

    @contextmanager
    def changed_while_waiting(self, change):
        """Otro proceso cambia el archivo de escenas mientras este espera el cerrojo, y lo suelta."""
        real_lock = CLI.output_lock

        @contextmanager
        def other_process_first():
            with real_lock():
                change()
                yield

        with patch.object(CLI, "output_lock", other_process_first):
            yield

    def test_recall_reads_the_scene_under_the_lock_so_a_delete_in_between_is_honoured(self):
        self.save()
        sway = FakeSway()
        sway.apply("eDP-1", ["position", "700", "50"])
        with self.changed_while_waiting(lambda: CLI.write_scenes(self.path, {})):
            self.assertEqual(self.run_cli("scene-apply", NAME, sway=sway),
                             (1, {"ok": False, "error": "display.error_scene_unknown"}))
        self.assertEqual(sway.commands, [])

    def test_recall_reads_the_scene_under_the_lock_so_a_replacement_in_between_is_honoured(self):
        self.save()

        def replace():
            scenes = self.stored()
            for entry in scenes[NAME]:
                if entry["name"] == "eDP-1":
                    entry["x"], entry["y"] = 300, 20
            CLI.write_scenes(self.path, scenes)

        sway = FakeSway()
        with self.changed_while_waiting(replace):
            self.assertEqual(self.run_cli("scene-apply", NAME, sway=sway), (0, {"ok": True}))
        state = sway.state()["eDP-1"]
        self.assertEqual((state["x"], state["y"]), (300, 20))

    def test_recall_of_a_file_broken_while_waiting_is_an_error_and_orders_nothing(self):
        self.save()
        sway = FakeSway()
        with self.changed_while_waiting(lambda: self.path.write_text("no es json")):
            self.assertEqual(self.run_cli("scene-apply", NAME, sway=sway),
                             (1, {"ok": False, "error": "display.error_scenes_file"}))
        self.assertEqual(sway.commands, [])

    def test_recall_reads_the_screens_once_before_ordering_anything(self):
        self.save()
        sway = FakeSway()
        sway.apply("eDP-1", ["position", "700", "50"])
        self.assertEqual(self.run_cli("scene-apply", NAME, sway=sway), (0, {"ok": True}))
        before_first_order = []
        for call in sway.calls:
            if "--" in call:
                break
            before_first_order.append(call)
        self.assertEqual([call[3] for call in before_first_order], ["get_outputs"])

    def test_recall_orders_saved_layout_through_the_same_path(self):
        self.save()
        moved = FakeSway()
        moved.apply("eDP-1", ["position", "700", "50"])
        self.assertEqual(self.run_cli("scene-apply", NAME, sway=moved), (0, {"ok": True}))
        self.assertTrue(moved.commands)
        self.assertTrue(all(call[3] == "output" and "--" in call for call in moved.commands))
        state = moved.state()
        self.assertEqual((state["eDP-1"]["x"], state["eDP-1"]["y"]), (0, 0))
        self.assertFalse(moved.went_dark)

    def test_recall_unchanged_when_nothing_differs(self):
        self.save()
        sway = FakeSway()
        self.assertEqual(self.run_cli("scene-apply", NAME, sway=sway), (0, {"ok": True, "unchanged": True}))
        self.assertEqual(sway.commands, [])

    def test_recall_turns_on_and_off_monitors_of_the_scene(self):
        self.save()
        # Otro estado: DP-9 encendido y la pantalla del portátil apagada.
        sway = FakeSway()
        sway.apply("DP-9", ["enable"])
        sway.apply("eDP-1", ["disable"])
        self.assertEqual(self.run_cli("scene-apply", NAME, sway=sway), (0, {"ok": True}))
        state = sway.state()
        self.assertTrue(state["eDP-1"]["active"])
        self.assertFalse(state["DP-9"]["active"])
        self.assertFalse(sway.went_dark)

    def test_a_lit_monitor_outside_the_scene_is_turned_off_and_never_left_on_top(self):
        self.save(NAME, [copy.deepcopy(OUTPUTS[0]), copy.deepcopy(OUTPUTS[1])])
        sway = FakeSway()
        sway.apply("DP-9", ["enable"])
        self.assertEqual(self.run_cli("scene-apply", NAME, sway=sway), (0, {"ok": True}))
        state = sway.state()
        self.assertFalse(state["DP-9"]["active"])
        self.assertTrue(state["eDP-1"]["active"])
        self.assertTrue(state["HDMI-A-1"]["active"])
        self.assertFalse(sway.went_dark)
        # Las demás, que ya estaban como la escena, solo reciben su posición.
        self.assertEqual({call[4] for call in sway.commands}, {"DP-9", "eDP-1", "HDMI-A-1"})
        self.assertTrue(all(call[5] == "position" for call in sway.commands if call[4] != "DP-9"))

    def test_a_stray_monitor_is_turned_off_together_with_the_changes_of_the_scene(self):
        self.save(NAME, [copy.deepcopy(OUTPUTS[0]), copy.deepcopy(OUTPUTS[1])])
        sway = FakeSway()
        sway.apply("DP-9", ["enable"])
        sway.apply("eDP-1", ["position", "700", "50"])
        self.assertEqual(self.run_cli("scene-apply", NAME, sway=sway), (0, {"ok": True}))
        state = sway.state()
        self.assertFalse(state["DP-9"]["active"])
        self.assertEqual(state["eDP-1"]["x"], 0)
        self.assertFalse(sway.went_dark)

    def test_an_unlit_monitor_outside_the_scene_is_not_touched(self):
        self.save(NAME, [copy.deepcopy(OUTPUTS[0]), copy.deepcopy(OUTPUTS[1])])
        sway = FakeSway()
        self.assertEqual(self.run_cli("scene-apply", NAME, sway=sway), (0, {"ok": True, "unchanged": True}))
        self.assertEqual(sway.commands, [])

    @staticmethod
    def side_by_side():
        """eDP-1 en 0 0 y HDMI-A-1 en 1920 0, como en la escena guardada."""
        outputs = [copy.deepcopy(OUTPUTS[0]), copy.deepcopy(OUTPUTS[1])]
        outputs[1].update(scale=1.0, transform="normal", rect={"x": 1920, "y": 0, "width": 3840, "height": 2160})
        return outputs

    @staticmethod
    def relocating(outputs, stubborn=False, refuse_scale=False):
        """Un Sway que recoloca eDP-1 al ajustar otra pantalla mientras no tenga posición fija.

        Una orden `position` se la fija (salvo con `stubborn`, que no la aplica). Con `refuse_scale`,
        la primera escala que se pide a HDMI-A-1 no se aplica. Hasta `live`, solo prepara el estado.
        """
        class Relocating(FakeSway):
            live = False

            def __init__(self, *args, **kwargs):
                super().__init__(*args, **kwargs)
                self.pinned = set()
                self.refuse = refuse_scale

            def apply(self, name, words):
                if not self.live:
                    return super().apply(name, words)
                words = list(words)
                if stubborn and name == "eDP-1" and "position" in words:
                    del words[words.index("position"):words.index("position") + 3]
                if self.refuse and name == "HDMI-A-1" and "scale" in words:
                    del words[words.index("scale"):words.index("scale") + 2]
                    self.refuse = False
                if "position" in words:
                    self.pinned.add(name)
                super().apply(name, words)
                if name != "eDP-1" and "eDP-1" not in self.pinned:
                    super().apply("eDP-1", ["position", "700", "50"])

        return Relocating(outputs=outputs)

    def scaled_apart(self, **options):
        """La escena guardada con HDMI-A-1 a escala 1; ahora está a escala 2 y eDP-1 sin posición fija."""
        self.save(NAME, self.side_by_side())
        sway = self.relocating(self.side_by_side(), **options)
        sway.apply("HDMI-A-1", ["scale", "2"])
        sway.live = True
        return sway

    def test_an_unchanged_monitor_that_sway_relocates_gets_its_position_and_is_verified(self):
        sway = self.scaled_apart()
        self.assertEqual(self.run_cli("scene-apply", NAME, sway=sway), (0, {"ok": True}))
        state = sway.state()
        self.assertEqual((state["eDP-1"]["x"], state["eDP-1"]["y"]), (0, 0))
        self.assertEqual((state["HDMI-A-1"]["x"], state["HDMI-A-1"]["scale"]), (1920, 1.0))
        self.assertIn(["position", "0", "0"], [call[5:] for call in sway.commands if call[4] == "eDP-1"])

    def test_the_position_of_an_unchanged_monitor_is_verified_at_the_end(self):
        # Sway responde bien a la posición de eDP-1 pero no la aplica: no puede decirse ok.
        sway = self.scaled_apart(stubborn=True)
        self.assertEqual(self.run_cli("scene-apply", NAME, sway=sway),
                         (1, {"ok": False, "error": "display.error_restore"}))

    def test_a_failed_recall_puts_the_position_of_every_monitor_back(self):
        sway = self.scaled_apart(refuse_scale=True)
        before = {name: (item["x"], item["y"], item["scale"]) for name, item in sway.state().items()}
        self.assertEqual(self.run_cli("scene-apply", NAME, sway=sway),
                         (1, {"ok": False, "error": "display.error_not_applied"}))
        after = {name: (item["x"], item["y"], item["scale"]) for name, item in sway.state().items()}
        self.assertEqual(after["HDMI-A-1"], before["HDMI-A-1"])
        self.assertEqual(after["eDP-1"][:2], (0, 0))
        # Una vez al aplicar y otra al volver atrás.
        self.assertEqual(sum(call[4] == "eDP-1" and "position" in call for call in sway.commands), 2)

    def test_nothing_is_ordered_to_an_unchanged_monitor_when_nothing_changes(self):
        self.save(NAME, self.side_by_side())
        sway = self.relocating(self.side_by_side())
        sway.live = True
        self.assertEqual(self.run_cli("scene-apply", NAME, sway=sway), (0, {"ok": True, "unchanged": True}))
        self.assertEqual(sway.commands, [])

    def test_the_list_and_the_delete_work_without_sway(self):
        self.save()

        def failing(argv):
            raise CLI.DisplayError(CLI.ERROR_SWAYMSG)

        self.assertEqual(self.run_cli("scenes", sway=failing),
                         (0, {"ok": True, "scenes": [{"name": NAME, "missing": None, "lit": None}], "monitors": None}))
        self.assertEqual(self.run_cli("scene-apply", NAME, sway=failing),
                         (1, {"ok": False, "error": "display.error_swaymsg"}))
        self.assertEqual(self.run_cli("scene-delete", NAME, sway=failing), (0, {"ok": True}))
        self.assertEqual(self.stored(), {})

    def test_names_are_normalized_so_one_name_is_one_scene(self):
        composed, decomposed = "Caf\u00e9", "Cafe\u0301"
        self.save(decomposed)
        self.assertEqual(list(self.stored()), [composed])
        # La misma «é» compuesta es la misma escena: ya existe, así que sin `replace` se rechaza y con él se sustituye.
        self.assertEqual(self.run_cli("scene-save", composed), (1, {"ok": False, "error": "display.error_scene_exists"}))
        self.assertEqual(list(self.stored()), [composed])
        self.save(composed, replace=True)
        self.assertEqual(list(self.stored()), [composed])
        self.assertEqual(self.run_cli("scene-apply", decomposed), (0, {"ok": True, "unchanged": True}))
        self.assertEqual(self.run_cli("scene-delete", decomposed), (0, {"ok": True}))
        self.assertEqual(self.stored(), {})

    def test_the_length_counts_code_points_after_nfc_and_not_utf16_units(self):
        # El campo del panel no limita la longitud: lo cuenta solo el CLI, y así.
        decomposed = "e\u0301" * 40  # 80 puntos de código y 40 tras NFC
        astral = "\U00010400" * 40  # 40 puntos de código y 80 unidades UTF-16
        self.assertEqual((len(decomposed), len(unicodedata.normalize("NFC", decomposed))), (80, 40))
        self.assertEqual(len(astral.encode("utf-16-le")) // 2, 80)
        for name in (decomposed, astral):
            with self.subTest(name=name):
                self.save(name)
                self.assertIn(unicodedata.normalize("NFC", name), self.stored())
        for name in ("e\u0301" * 41, "\U00010400" * 41):
            with self.subTest(name=name):
                self.assertEqual(self.run_cli("scene-save", name),
                                 (1, {"ok": False, "error": "display.error_invalid_scene"}))

    def test_a_file_with_a_name_that_is_not_normalized_is_refused(self):
        self.save()
        data = json.loads(self.path.read_text())
        data["scenes"]["Cafe\u0301"] = data["scenes"].pop(NAME)
        self.path.write_text(json.dumps(data))
        self.assertEqual(self.run_cli("scenes"), (1, {"ok": False, "error": "display.error_scenes_file"}))

    def test_missing_monitor_is_reported_and_nothing_is_ordered(self):
        self.save()
        sway = FakeSway(outputs=without("eDP-1"))
        self.assertEqual(self.run_cli("scene-apply", NAME, sway=sway),
                         (1, {"ok": False, "error": "display.error_scene_missing"}))
        self.assertEqual(sway.commands, [])
        code, result = self.run_cli("scenes", sway=FakeSway(outputs=without("eDP-1")))
        self.assertEqual((code, [(item["name"], item["missing"]) for item in result["scenes"]]), (0, [(NAME, True)]))

    def lit_of(self, name, outputs=OUTPUTS):
        code, result = self.run_cli("scenes", sway=FakeSway(outputs=outputs))
        self.assertEqual(code, 0)
        return next(item["lit"] for item in result["scenes"] if item["name"] == name)

    def test_the_list_says_which_monitors_the_scene_leaves_lit(self):
        # El panel pregunta por uno de ellos: no puede ser uno que la escena apague.
        off = copy.deepcopy(OUTPUTS)
        off[0]["active"] = False
        self.save("sin portatil", off)
        self.save("todo")
        identity = ("name", "make", "model", "serial")
        saved = {name: [{key: entry[key] for key in identity} for entry in entries if entry["active"]]
                 for name, entries in self.stored().items()}
        self.assertEqual([item["name"] for item in saved["sin portatil"]], ["HDMI-A-1"])
        self.assertEqual(self.lit_of("sin portatil"), saved["sin portatil"])
        self.assertEqual(self.lit_of("todo"), saved["todo"])
        self.assertEqual([item["name"] for item in saved["todo"]], ["eDP-1", "HDMI-A-1"])

    def test_the_lit_monitors_carry_the_connector_of_now_and_skip_the_missing_ones(self):
        self.save()
        moved = copy.deepcopy(OUTPUTS)
        moved[0]["name"] = "eDP-2"
        self.assertEqual([item["name"] for item in self.lit_of(NAME, moved)], ["eDP-2", "HDMI-A-1"])
        self.assertEqual([item["name"] for item in self.lit_of(NAME, without("eDP-1"))], ["HDMI-A-1"])

    def test_missing_monitor_that_was_off_does_not_block(self):
        self.save()
        sway = FakeSway(outputs=without("DP-9"))
        self.assertEqual(self.run_cli("scene-apply", NAME, sway=sway)[0], 0)
        self.assertEqual(sway.commands, [])

    def test_other_monitor_on_the_same_connector_counts_as_missing(self):
        self.save()
        other = copy.deepcopy(OUTPUTS)
        other[0]["serial"] = "0x00000001"
        sway = FakeSway(outputs=other)
        self.assertEqual(self.run_cli("scene-apply", NAME, sway=sway),
                         (1, {"ok": False, "error": "display.error_scene_missing"}))
        self.assertEqual(sway.commands, [])

    def test_monitor_is_found_by_serial_when_the_connector_changes(self):
        self.save()
        moved = copy.deepcopy(OUTPUTS)
        moved[0]["name"] = "eDP-2"
        moved[0]["rect"] = {"x": 300, "y": 0, "width": 1920, "height": 1080}
        sway = FakeSway(outputs=moved)
        self.assertEqual(self.run_cli("scene-apply", NAME, sway=sway), (0, {"ok": True}))
        # La que ya estaba como la escena solo recibe su posición.
        self.assertTrue(all("eDP-2" in call or call[5] == "position" for call in sway.commands))
        self.assertEqual(sway.state()["eDP-2"]["x"], 0)

    @staticmethod
    def twin(name, x=None):
        """Otro monitor idéntico al primero (misma marca, modelo y serie) en otro conector."""
        twin = copy.deepcopy(OUTPUTS[0])
        twin["name"] = name
        if x is None:
            twin.update(active=False, rect={"x": 0, "y": 0, "width": 0, "height": 0})
            for field in ("scale", "transform", "current_mode"):
                del twin[field]
        else:
            twin["rect"]["x"] = x
        return twin

    def assert_scene_found(self, outputs):
        code, result = self.run_cli("scenes", sway=FakeSway(outputs=outputs))
        self.assertEqual((code, [(item["name"], item["missing"]) for item in result["scenes"]]), (0, [(NAME, False)]))
        sway = FakeSway(outputs=outputs)
        self.assertEqual(self.run_cli("scene-apply", NAME, sway=sway)[0], 0)
        return sway

    def assert_scene_missing(self, outputs):
        code, result = self.run_cli("scenes", sway=FakeSway(outputs=outputs))
        self.assertEqual((code, [(item["name"], item["missing"]) for item in result["scenes"]]), (0, [(NAME, True)]))
        sway = FakeSway(outputs=outputs)
        self.assertEqual(self.run_cli("scene-apply", NAME, sway=sway),
                         (1, {"ok": False, "error": "display.error_scene_missing"}))
        self.assertEqual(sway.commands, [])

    def test_a_twin_connected_later_does_not_lose_the_monitor_of_the_same_connector(self):
        # Con un gemelo idéntico la clave pasa a ser el conector: la guardada ya no aparece.
        self.save()
        self.assertEqual(self.stored()[NAME][0]["key"], "BOE 0x0BCA 0x00000000")
        sway = self.assert_scene_found(OUTPUTS + [self.twin("DP-2")])
        self.assertEqual(sway.commands, [])

    def test_a_twin_gone_later_does_not_lose_the_monitor_saved_under_its_connector(self):
        self.save(outputs=OUTPUTS + [self.twin("DP-2")])
        self.assertEqual(self.stored()[NAME][0]["key"], "eDP-1")
        sway = self.assert_scene_found(OUTPUTS)
        self.assertEqual(sway.commands, [])

    def test_a_monitor_is_found_by_identity_when_it_is_the_only_candidate(self):
        # Su marca no se puede escribir en una clave: se guardó bajo el conector y ahora está en otro.
        self.save()
        self.assertEqual(self.stored()[NAME][1]["key"], "HDMI-A-1")
        moved = copy.deepcopy(OUTPUTS)
        moved[1]["name"] = "HDMI-A-2"
        self.assert_scene_found(moved)

    def test_identical_candidates_are_never_chosen_between(self):
        self.save()
        # El monitor guardado en eDP-1 pudo ser cualquiera de los dos, que ya no están en ese conector.
        moved = copy.deepcopy(OUTPUTS)
        moved[0]["name"] = "eDP-2"
        self.assert_scene_missing(moved + [self.twin("DP-2")])
        # Y el guardado junto a un gemelo apagado no se reconoce en un conector nuevo: pudo ser el gemelo.
        self.save("pareja", OUTPUTS + [self.twin("DP-2")])
        self.assertEqual(self.run_cli("scene-apply", "pareja", sway=FakeSway(outputs=moved))[0], 1)

    def test_one_monitor_is_never_assigned_to_two_entries_of_the_scene(self):
        self.save(outputs=[self.twin("DP-1", 0), self.twin("DP-2", 1920)] + OUTPUTS[1:2])
        self.assertEqual([entry["key"] for entry in self.stored()[NAME][:2]], ["DP-1", "DP-2"])
        # Solo queda un gemelo y en un conector nuevo: podría ser cualquiera de las dos entradas.
        self.assert_scene_missing([self.twin("DP-3", 0)] + OUTPUTS[1:2])

    def test_never_leaves_every_monitor_off(self):
        only = [copy.deepcopy(OUTPUTS[0]), copy.deepcopy(OUTPUTS[2])]
        self.save("a", only)
        saved = self.stored()["a"]

        def bare(entry, active):
            """El monitor de la escena solo con su identidad y si está encendido."""
            return {**{key: entry[key] for key in ("key", "name", "make", "model", "serial")}, "active": active}

        # Escena a mano con todas apagadas: el archivo se rechaza antes de ordenar nada.
        self.path.write_text(json.dumps({"scenes": {"off": [bare(entry, False) for entry in saved]}}))
        sway = FakeSway(outputs=only)
        self.assertEqual(self.run_cli("scene-apply", "off", sway=sway),
                         (1, {"ok": False, "error": "display.error_scenes_file"}))
        self.assertEqual(sway.commands, [])
        # Apagaría la pantalla encendida para encender otra que no está conectada: no se ordena nada.
        swap = [bare(saved[0], False), bare(saved[1], True)]
        self.path.write_text(json.dumps({"scenes": {"swap": swap}}))
        sway = FakeSway(outputs=[copy.deepcopy(OUTPUTS[0])])
        self.assertEqual(self.run_cli("scene-apply", "swap", sway=sway),
                         (1, {"ok": False, "error": "display.error_scene_missing"}))
        self.assertEqual(sway.commands, [])
        self.assertFalse(sway.went_dark)
        self.assertTrue(sway.state()["eDP-1"]["active"])

    def test_scene_that_leaves_no_image_on_recall_is_reverted(self):
        self.save()
        sway = FakeSway()
        sway.apply("DP-9", ["enable"])
        sway.apply("eDP-1", ["disable"])
        # La pantalla que la escena enciende no da imagen: se repone lo anterior.
        broken = FakeSway(outputs=json.loads(sway.replies["get_outputs"]), unlit=("eDP-1",))
        code, result = self.run_cli("scene-apply", NAME, sway=broken)
        self.assertEqual(code, 1)
        self.assertFalse(result["ok"])
        self.assertTrue(broken.state()["DP-9"]["active"])

    def test_cannot_save_without_picture(self):
        dark = copy.deepcopy(OUTPUTS)
        for item in dark:
            if item["name"] in ("eDP-1", "HDMI-A-1"):
                item["power"] = False
        code, result = self.run_cli("scene-save", NAME, sway=FakeSway(outputs=dark))
        self.assertEqual((code, result), (1, {"ok": False, "error": "display.error_no_image"}))
        self.assertFalse(self.path.exists())

    def test_delete_and_unknown(self):
        self.save()
        self.save("otra")
        self.assertEqual(self.run_cli("scene-delete", NAME), (0, {"ok": True}))
        self.assertEqual(list(self.stored()), ["otra"])
        self.assertEqual(self.run_cli("scene-delete", NAME), (1, {"ok": False, "error": "display.error_scene_unknown"}))
        self.assertEqual(self.run_cli("scene-apply", NAME), (1, {"ok": False, "error": "display.error_scene_unknown"}))

    def test_names_are_validated_and_never_paths(self):
        for name in ("", " ", "../x", "a/b", "a\\b", "-x", ".hidden", "..", "x" * 41, " lead", "trail ", "a\nb",
                     "a\x00b", "a;b", "$(x)", "é\u202e", "a_b", "_x", "x_",
                     # Numéricos que no son letra ni dígito decimal (categorías No y Nl), solos o dentro.
                     "½", "①", "Ⅻ", "²", "a½", "x²", "1①", "Ⅻ a", "a Ⅻ"):
            for action in ("scene-save", "scene-apply", "scene-delete"):
                with self.subTest(name=name, action=action):
                    sway = FakeSway()
                    self.assertEqual(self.run_cli(action, name, sway=sway),
                                     (1, {"ok": False, "error": "display.error_invalid_scene"}))
                    self.assertEqual(sway.commands, [])
        self.assertFalse(self.path.exists())
        for name in ("Trabajo", "Casa 2", "Cine (4K)", "a" * 40, "Sala+TV", "Ñandú", "v1.0-x"):
            with self.subTest(name=name):
                self.save(name)

    def test_names_accept_combining_marks_after_a_letter_or_digit_only(self):
        hindi = "\u0939\u093f\u0928\u094d\u0926\u0940"  # हिन्दी: letras con vocales y virama (marcas M)
        for name in (hindi, hindi + " 2", "\u0928\u0942\u0924\u0928 (" + hindi + ")", "e\u0301\u0323x", "1\u0301",
                     "a" * 39 + "\u0301", "\u0915" + "\u094d\u0915" * 19):
            with self.subTest(name=name):
                self.assertEqual(CLI.validate_scene_name(name), unicodedata.normalize("NFC", name))
                self.save(name)
                self.assertIn(unicodedata.normalize("NFC", name), self.stored())
        self.assertEqual(self.run_cli("scene-delete", hindi), (0, {"ok": True}))
        for name in ("\u0301a", "\u094d", " \u0301a", "a \u0301", "a.\u0301", "a-\u0301", "a(\u0301", "a_\u0301",
                     "a\u0301_", hindi + "_", "\u0915" + "\u094d\u0915" * 20, "\u0915" * 40 + "\u094d",
                     "a\u0301 ", "a\u200b", "a\u0301/", "a\u0301\u202e", "a\u0301\n"):
            with self.subTest(rejected=name):
                with self.assertRaises(CLI.DisplayError):
                    CLI.validate_scene_name(name)
                self.assertEqual(self.run_cli("scene-save", name), (1, {"ok": False, "error": "display.error_invalid_scene"}))

    def test_names_accept_zero_width_joiners_only_between_two_base_characters(self):
        persian = "\u0645\u06cc\u200c\u062e\u0648\u0627\u0647\u0645"  # می‌خواهم: ZWNJ entre dos letras
        conjunct = "\u0915\u094d\u200d\u0937"  # क्‍ष: virama (marca) + ZWJ + letra
        for name in (persian, persian + " 2", "a\u200cb", "a\u200db", "1\u200c2", conjunct,
                     "x " + conjunct, "\u0915\u094d\u200c\u0937", "e\u0301\u200cb", "a" * 38 + "\u200cb"):
            with self.subTest(name=name):
                self.assertEqual(CLI.validate_scene_name(name), unicodedata.normalize("NFC", name))
                self.save(name)
                self.assertIn(unicodedata.normalize("NFC", name), self.stored())
        for name in ("\u200ca", "\u200da", "a\u200c", "a\u200d", "a\u200c\u200d", "a\u200c\u200cb", "a\u200d\u200db",
                     "a\u200c\u200db", "a \u200cb", "a\u200c b", "a-\u200db", "a.\u200cb", "(\u200cb", "a\u200c\u0301b",
                     "\u0915\u094d\u200d", "\u0915\u094d\u200d\u094d\u0937", "a\u200c_b", "a\u200c½", "a\u200c\u2060b",
                     "a" * 39 + "\u200c", "\u200c" * 3, "a\u200cb\u200c", "a\u200c\u200bb"):
            with self.subTest(rejected=name):
                with self.assertRaises(CLI.DisplayError):
                    CLI.validate_scene_name(name)
                self.assertEqual(self.run_cli("scene-save", name), (1, {"ok": False, "error": "display.error_invalid_scene"}))

    def test_names_refuse_invisible_characters_that_pass_as_letters_or_marks(self):
        fillers = "\u115f\u1160\u3164\uffa0"  # rellenos Hangul: categoría Lo, sin glifo
        invisible = ("\u034f", "\ufe0f", "\ufe00", "\u180b", "\u180d", "\u180f", "\U000e0100", "\U000e01ef",
                     "\u17b4", "\u17b5", "\U00016fe4", "\u2d7f", "\U0001107f")
        names = list(fillers) + [fillers, "\u3164 a", "a \u3164", "a\u3164", "a-\uffa0", "\u1160" * 40, "\u200c\u3164",
                                 "a\u200c\u3164", "a\u3164\u200cb", "a\u115f", "\u115fa"]
        for mark in invisible:
            names += [mark, mark + "a", "a" + mark, "a" + mark + "b", "1" + mark, "a\u0301" + mark, "a" + mark * 2,
                      "a\u200c" + mark + "b", "a " + mark]
        for name in names:
            with self.subTest(rejected=name):
                with self.assertRaises(CLI.DisplayError):
                    CLI.validate_scene_name(name)
                self.assertEqual(self.run_cli("scene-save", name), (1, {"ok": False, "error": "display.error_invalid_scene"}))
        # Las letras visibles vecinas (Hangul con sílabas, vocales Jungseong) siguen valiendo.
        for name in ("\ud55c\uad6d\uc5b4", "\u1112\u1161\u11ab", "a\u0301", "\u0645\u06cc\u200c\u062e"):
            with self.subTest(name=name):
                self.assertEqual(CLI.validate_scene_name(name), unicodedata.normalize("NFC", name))

    def test_walking_unicode_finds_no_letter_or_mark_without_a_glyph_that_a_name_accepts(self):
        # Los sin glifo que existen en las categorías L*, M* y Nd (Unicode 16) y su nombre oficial.
        known = {0x034f, 0x115f, 0x1160, 0x17b4, 0x17b5, 0x180b, 0x180c, 0x180d, 0x180f, 0x2d7f, 0x3164, 0xffa0,
                 0x1107f, 0x16fe4} | set(range(0xfe00, 0xfe10)) | set(range(0xe0100, 0xe01f0))
        words = ("FILLER", "VARIATION SELECTOR", "GRAPHEME JOINER", "INHERENT", "NUMBER JOINER", "CONSONANT JOINER")
        # Default_Ignorable_Code_Point (DerivedCoreProperties.txt): ninguno puede ser base ni marca de un nombre.
        ignorable = ((0xad, 0xad), (0x34f, 0x34f), (0x61c, 0x61c), (0x115f, 0x1160), (0x17b4, 0x17b5),
                     (0x180b, 0x180f), (0x200b, 0x200f), (0x202a, 0x202e), (0x2060, 0x206f), (0x3164, 0x3164),
                     (0xfe00, 0xfe0f), (0xfeff, 0xfeff), (0xffa0, 0xffa0), (0xfff0, 0xfff8), (0x1bca0, 0x1bca3),
                     (0x1d173, 0x1d17a), (0xe0000, 0xe0fff))
        hidden = set()
        for first, last in ignorable:
            hidden.update(range(first, last + 1))
        hidden -= {0x200c, 0x200d}
        refused = set()
        for code in range(0x110000):
            character = chr(code)
            category = unicodedata.category(character)
            letter_or_mark = category[0] in "LM" or category == "Nd"
            if code in hidden:
                self.assertFalse(CLI.scene_name_ok("a" + character + "b"), hex(code))
                self.assertFalse(CLI.scene_name_ok(character + "a"), hex(code))
            if not letter_or_mark:
                continue
            if any(word in unicodedata.name(character, "") for word in words) or code in hidden:
                self.assertIn(code, known, f"{code:#x} {unicodedata.name(character, '')}: añadirlo a SCENE_INVISIBLE")
            if not CLI.scene_visible(character):
                refused.add(code)
                self.assertFalse(CLI.scene_name_ok(character), hex(code))
                self.assertFalse(CLI.scene_name_ok("a" + character), hex(code))
                self.assertFalse(CLI.scene_name_ok("a" + character + "b"), hex(code))
            elif category[0] == "M":
                self.assertTrue(CLI.scene_name_ok("a" + character), hex(code))
                self.assertFalse(CLI.scene_name_ok(character), hex(code))
                self.assertFalse(CLI.scene_name_ok("a " + character), hex(code))
            else:
                self.assertTrue(CLI.scene_name_ok(character), hex(code))
        self.assertEqual(refused, known)

    def test_names_take_at_most_four_combining_marks_in_a_row_and_real_scripts_fit(self):
        accepted = (
            "Ti\u00ea\u0301ng Vi\u00ea\u0323\u0302t",  # vietnamita: dos marcas por vocal
            "\u0e17\u0e35\u0e48\u0e19\u0e35\u0e48\u0e44\u0e17\u0e22",  # tailandés: vocal y tono tras la consonante
            "\u0939\u093f\u0928\u094d\u0926\u0940 \u0938\u094d\u0924\u094d\u0930\u0940\u0902",  # hindi
            "\u0f56\u0f66\u0f92\u0fb2\u0f74\u0f56\u0f66",  # tibetano apilado: tres marcas
            "\u05e9\u05bc\u05c1\u05b8\u05bd",  # hebreo con puntos y acento: justo cuatro
            "\u0645\u064e\u0651\u0670",  # árabe: shadda, fatha y alef voladora
            "x\u0301\u0302\u0303\u0304",  # justo cuatro
            "x\u0301\u0302\u0303\u0304y\u0301\u0302\u0303\u0304 1\u0301\u0302\u0303\u0304",  # cuatro por cada base
            "a\u20dd", "1\u20e3", "x\u0301\u20dd\u20e2\u0302",  # las que envuelven (Me) cuentan como marcas
        )
        for name in accepted:
            with self.subTest(name=name):
                self.assertEqual(CLI.validate_scene_name(name), unicodedata.normalize("NFC", name))
        self.save(accepted[0])
        self.assertIn(unicodedata.normalize("NFC", accepted[0]), self.stored())
        rejected = (
            "x\u0301\u0302\u0303\u0304\u0305", "1\u0301\u0302\u0303\u0304\u0305", "Z" + "\u0300\u0301\u0302\u0303" * 4,
            "x" + "\u20dd" * 5, "x\u0301\u0302\u20dd\u20e2\u20e3", "\u0915\u0951\u0952\u0953\u0954\u0301",
            "ok x\u0301\u0302\u0303\u0304\u0305", "x\u0301\u0302\u0303\u0304\u0305 ok", "\u20dd", "\u20dda",
            "a \u20dd", "a.\u20dd", "(\u20dd", "1\ufe0f\u20e3",
        )
        for name in rejected:
            with self.subTest(rejected=name):
                with self.assertRaises(CLI.DisplayError):
                    CLI.validate_scene_name(name)
                self.assertEqual(self.run_cli("scene-save", name), (1, {"ok": False, "error": "display.error_invalid_scene"}))

    def test_names_never_hold_two_spaces_in_a_row_or_end_with_a_space(self):
        for name in ("a  b", "a   b", "Cine  (4K)", "a  ", "a ( b)  c", "a\u0301  b", "a  \u0301", "a \u00a0b"):
            with self.subTest(rejected=name):
                with self.assertRaises(CLI.DisplayError):
                    CLI.validate_scene_name(name)
                self.assertEqual(self.run_cli("scene-save", name), (1, {"ok": False, "error": "display.error_invalid_scene"}))
        self.assertFalse(CLI.scene_name_ok("a "))
        for name in ("Cine (4K)", "a - b", "a. b", "a ( b", "a b c d"):
            with self.subTest(name=name):
                self.assertEqual(CLI.validate_scene_name(name), name)

    def test_names_only_take_ascii_spaces_and_signs_and_nothing_unassigned(self):
        spaces = ("\u00a0", "\u1680", "\u2000", "\u2002", "\u2003", "\u2007", "\u2009", "\u200a", "\u202f", "\u205f",
                  "\u3000", "\u0085", "\u2028", "\u2029", "\u200b", "\u2060", "\ufeff", "\u00ad", "\t", "\r")
        signs = ("\uff08", "\uff09", "\uff0b", "\uff0d", "\uff0e", "\u2010", "\u2011", "\u2012", "\u2013", "\u2014",
                 "\u2212", "\u00b7", "\u2019", "'", ",", ":", ";", "!", "&", "@", "#", "\u3001", "\u3002", "\ufe63")
        names = ["a" + character + "b" for character in spaces + signs]
        names += ["a\u00a0\u0301b", "a\u3000\u20ddb", "a\u00a0", "\u00a0a"]
        for name in names:
            with self.subTest(rejected=name):
                with self.assertRaises(CLI.DisplayError):
                    CLI.validate_scene_name(name)
                self.assertEqual(self.run_cli("scene-save", name), (1, {"ok": False, "error": "display.error_invalid_scene"}))
        # Sustitutos sueltos, uso privado, no asignados y no caracteres: ni letra ni marca ni dígito.
        for name in ("a\ud800", "a\udfffb", "\ue000a", "a\U000f0000", "a\U0010ffff", "a\u0378", "a\ufdd0", "a\ufffe",
                     "a\U0001fffe", "a\ufffcb", "a\u2800b"):
            with self.subTest(rejected=name):
                self.assertFalse(CLI.scene_name_ok(name))
        # Las letras y dígitos de ancho completo o de otro sistema de numeración sí son letras y dígitos.
        for name in ("\uff21\uff11", "\u0661\u0662", "\u0661 \u0662"):
            with self.subTest(name=name):
                self.assertTrue(CLI.scene_name_ok(name))

    def test_limit_of_scenes(self):
        for number in range(CLI.MAX_SCENES):
            self.save(f"escena {number}")
        code, result = self.run_cli("scene-save", "una más")
        self.assertEqual((code, result), (1, {"ok": False, "error": "display.error_scenes_limit"}))
        # Sustituir una existente no suma: cabe aunque la lista esté llena (y sin `replace`, se pregunta antes).
        self.assertEqual(self.run_cli("scene-save", "escena 3"), (1, {"ok": False, "error": "display.error_scene_exists"}))
        self.assertEqual(self.run_cli("scene-save", "escena 3", "replace"), (0, {"ok": True}))
        self.assertEqual(len(self.stored()), CLI.MAX_SCENES)

    def test_an_existing_name_is_refused_unless_replacing_is_asked_and_nothing_is_touched(self):
        self.save()
        before = self.path.read_bytes()
        other = without("DP-9")  # otra disposición: sin el monitor apagado
        self.assertEqual(self.run_cli("scene-save", NAME, sway=FakeSway(outputs=other)),
                         (1, {"ok": False, "error": "display.error_scene_exists"}))
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(self.run_cli("scene-save", NAME, "replace", sway=FakeSway(outputs=other)), (0, {"ok": True}))
        self.assertNotEqual(self.path.read_bytes(), before)
        self.assertEqual(list(self.stored()), [NAME])

    def test_replace_on_a_new_name_just_saves_it(self):
        self.assertEqual(self.run_cli("scene-save", "nueva", "replace"), (0, {"ok": True}))
        self.assertEqual(list(self.stored()), ["nueva"])

    def test_existence_is_checked_under_the_lock_not_on_a_list_read_before(self):
        # El panel leyó la lista sin el nombre; otro proceso lo guarda mientras este espera el cerrojo.
        self.save("otra")
        listed = self.run_cli("scenes")[1]["scenes"]
        self.assertEqual([item["name"] for item in listed], ["otra"])
        theirs = self.stored()["otra"]
        with self.changed_while_waiting(lambda: CLI.write_scenes(self.path, {"otra": theirs, NAME: theirs})):
            self.assertEqual(self.run_cli("scene-save", NAME),
                             (1, {"ok": False, "error": "display.error_scene_exists"}))
        self.assertEqual(self.stored(), {"otra": theirs, NAME: theirs})

    def test_replace_is_the_only_word_allowed_after_the_name(self):
        for argv in (("scene-save", "a", "Replace"), ("scene-save", "a", "--replace"), ("scene-save", "a", "")):
            with self.subTest(argv=argv):
                sway = FakeSway()
                self.assertEqual(self.run_cli(*argv, sway=sway), (1, {"ok": False, "error": "display.error_usage"}))
                self.assertEqual(sway.calls, [])
        self.assertFalse(self.path.exists())

    def test_broken_files_are_refused_and_left_untouched(self):
        self.save()
        good = json.loads(self.path.read_text())
        wrong = [
            "no es json",
            "[]",
            '{"scenes": {}, "extra": 1}',
            '{"scenes": []}',
            '{"scenes": {"x": []}}',
            f'{{"scenes": {{"../x": {json.dumps(good["scenes"][NAME])}}}}}',
            # Clave repetida en el JSON.
            f'{{"scenes": {{"x": {json.dumps(good["scenes"][NAME])}, "x": {json.dumps(good["scenes"][NAME])}}}}}',
            # Todas apagadas.
            json.dumps({"scenes": {"x": [{**entry, "active": False} for entry in good["scenes"][NAME]]}}),
            # Mismo monitor dos veces.
            json.dumps({"scenes": {"x": good["scenes"][NAME] * 2}}),
            # Valores fuera de rango.
            json.dumps({"scenes": {"x": [{**good["scenes"][NAME][0], "scale": 99}]}}),
            json.dumps({"scenes": {"x": [{**good["scenes"][NAME][0], "key": 3}]}}),
        ]
        # Cada pantalla lleva `active`, y booleano: sin él (o con otro tipo) la escena no es válida aunque
        # alguna otra esté encendida.
        entries = good["scenes"][NAME]
        for index in range(len(entries)):
            without_active = [{key: value for key, value in entry.items() if not (key == "active" and number == index)}
                              for number, entry in enumerate(entries)]
            wrong.append(json.dumps({"scenes": {"x": without_active}}))
            for value in ("yes", 1, 0, None):
                wrong.append(json.dumps({"scenes": {"x": [
                    {**entry, "active": value} if number == index else entry
                    for number, entry in enumerate(entries)]}}))
        for text in wrong:
            with self.subTest(text=text[:60]):
                self.path.write_text(text)
                for argv in (("scenes",), ("scene-save", "nueva"), ("scene-delete", "x"), ("scene-apply", "x")):
                    sway = FakeSway()
                    self.assertEqual(self.run_cli(*argv, sway=sway), (1, {"ok": False, "error": "display.error_scenes_file"}))
                    self.assertEqual(sway.commands, [])
                self.assertEqual(self.path.read_text(), text)

    def test_oversized_file_and_symlink_are_refused(self):
        self.save()
        self.path.write_bytes(b" " * (CLI.outputs_config.MAX_FILE_BYTES + 1))
        self.assertEqual(self.run_cli("scenes"), (1, {"ok": False, "error": "display.error_scenes_file"}))
        target = self.base / "elsewhere.json"
        target.write_text('{"scenes": {}}')
        self.path.unlink()
        self.path.symlink_to(target)
        self.assertEqual(self.run_cli("scenes"), (1, {"ok": False, "error": "display.error_scenes_file"}))
        self.assertEqual(self.run_cli("scene-save", NAME), (1, {"ok": False, "error": "display.error_scenes_file"}))
        self.assertEqual(target.read_text(), '{"scenes": {}}')

    def test_custom_mode_is_not_stored(self):
        custom = copy.deepcopy(OUTPUTS)
        custom[0]["current_mode"] = {"width": 1600, "height": 900, "refresh": 60000}
        self.save(NAME, custom)
        panel = next(entry for entry in self.stored()[NAME] if entry["name"] == "eDP-1")
        self.assertNotIn("mode", panel)
        self.assertIn("scale", panel)

    def test_extra_arguments_are_a_usage_error(self):
        for argv in (("scenes", "x"), ("scene-save",), ("scene-save", "a", "b"), ("scene-apply",), ("scene-delete",)):
            with self.subTest(argv=argv):
                sway = FakeSway()
                self.assertEqual(self.run_cli(*argv, sway=sway)[0], 1)
                self.assertEqual(sway.calls, [])

    def test_real_process_validates_names_before_touching_anything(self):
        env = {**os.environ, "HOME": str(self.base), "XDG_CONFIG_HOME": str(self.base / "config")}
        for action in ("scene-save", "scene-apply", "scene-delete"):
            with self.subTest(action=action):
                done = subprocess.run(  # noqa: S603 - this interpreter, the module's own script, no shell
                    [sys.executable, "-I", str(SCRIPT), action, "../escape"], env=env, stdin=subprocess.DEVNULL,
                    capture_output=True, text=True, timeout=20, check=False)
                self.assertNotEqual(done.returncode, 0)
                self.assertEqual(json.loads(done.stdout), {"ok": False, "error": "display.error_invalid_scene"})
        self.assertFalse(self.path.exists())
        self.assertEqual(list(self.base.rglob("escape*")), [])


class ScenePanelTests(unittest.TestCase):
    """El panel pide la escena con la cuenta atrás de los demás cambios de disposición."""

    @classmethod
    def setUpClass(cls):
        cls.source = PANEL.read_text()

    def function(self, name):
        start = self.source.index(f"    function {name}(")
        return self.source[start:self.source.index("\n    }\n", start)]

    def test_recall_uses_the_layout_countdown_and_revert(self):
        body = self.function("applyScene")
        for part in ("defer();", "confirmed = sceneSnapshot();", "layout: true", '["scene-apply", scene.name]'):
            self.assertIn(part, body)
        # Sin saber si falta alguno (missing null) o cuáles quedan encendidos no se recupera.
        # Ni con lo leído de otros monitores (no fresco).
        self.assertIn("busy || unsettled || !scenesFresh || scene.missing !== false || kept === undefined", body)

    def test_the_countdown_asks_about_a_monitor_the_scene_keeps_lit(self):
        # El primer monitor encendido podría ser uno que la escena apaga: se elige entre los que deja
        # encendidos (`lit` de la lista), mejor uno que ya lo esté.
        body = self.function("sceneAnchor")
        # `lit` llega por modelData de un Repeater como secuencia de QML: Array.isArray daría falso.
        self.assertNotIn("Array.isArray", body)
        self.assertIn("Array.from(lit)", body)
        self.assertIn("saved.some(entry => sameMonitor(output, entry))", body)
        self.assertIn("kept.find(output => output.active) ?? kept[0]", body)
        apply = self.function("applyScene")
        self.assertIn("identity(kept)", apply)
        self.assertNotIn("outputs.find(output => output.active)", apply)
        # El botón tampoco se ofrece si no hay ninguno que preguntar.
        start = self.source.index('objectName: "displayScene"')
        button = self.source[start:self.source.index("onClicked: panel.applyScene", start)]
        self.assertIn("scene.modelData.missing === false", button)
        self.assertIn("panel.sceneAnchor(scene.modelData) !== undefined", button)
        # Tampoco con lo leído de otros monitores; el botón sigue ahí (no se oculta ni se quita, así el teclado
        # no lo pierde: IconButton conserva el foco con interactive falso).
        self.assertIn("panel.scenesFresh", button)
        self.assertNotIn("visible:", button)
        # Y si queda desactivado sin que falte un monitor, el aviso de «no se pudo comprobar» sale siempre.
        start = self.source.index('objectName: "displaySceneUnknownNote"')
        note = self.source[start:self.source.index("text: I18n.t", start)]
        self.assertIn("scene.modelData.missing !== true", note)
        self.assertIn("scene.modelData.missing !== false", note)
        self.assertIn("panel.sceneAnchor(scene.modelData) === undefined", note)
        # Sin datos frescos (leídos para los monitores de ahora) ni este aviso ni el de monitor ausente se ven,
        # salvo que no haya forma de tenerlos porque no se pueden leer las pantallas (scenesSaid).
        self.assertIn("panel.scenesSaid &&", note)
        start = self.source.index('objectName: "displaySceneMissingNote"')
        missing = self.source[start:self.source.index("text: I18n.t", start)]
        self.assertIn("panel.scenesSaid && scene.modelData.missing === true", missing)
        # La frescura se deriva: no queda ninguna bandera que se encienda y se apague a mano.
        self.assertNotIn("scenesStale", self.source)
        self.assertNotIn("scenesRead", self.function("readScenes"))

    def test_the_freshness_of_the_scenes_is_derived_from_the_set_of_monitors(self):
        # La clave: las identidades de los monitores (lo único de lo que dependen `missing`, `lit` y la ancla),
        # ordenadas, e inválida (vacía) sin haber leído las pantallas; escala, posición o modo no entran.
        start = self.source.index("function monitorsKeyOf(")
        key = self.source[start:self.source.index("property string scenesMonitors", start)]
        self.assertIn("[item.name, item.make, item.model, item.serial]", key)
        self.assertIn(".sort()", key)
        self.assertEqual(re.findall(r"item\.(\w+)", key), ["name", "make", "model", "serial"])
        # La del panel es vacía (inválida) sin haber leído las pantallas.
        self.assertIn('readonly property string monitorsKey: outputsRead ? monitorsKeyOf(outputs) : ""', self.source)
        # La de lo leído viene de la propia respuesta del CLI (los monitores con los que calculó la lista),
        # no de lo que el panel creyera al lanzarla; si la lectura falla o el CLI no vio las pantallas, vacía.
        reader = self.reader()
        self.assertIn("key = panel.monitorsKeyOf(result.monitors);", reader)
        self.assertIn("panel.scenesMonitors = key;", reader)
        self.assertEqual(self.source.count("scenesMonitors = "), 1)
        self.assertNotIn("readingMonitors", self.source)
        # Fresco: escenas y pantallas leídas y el mismo conjunto devuelto que el de ahora; es una expresión
        # derivada, sin contadores ni banderas que se enciendan y se apaguen a mano.
        self.assertIn("readonly property bool scenesFresh: scenesRead && outputsRead && scenesMonitors !== \"\"\n"
                      "        && scenesMonitors === monitorsKey", self.source)
        for name in ("probesAsked", "probesStarted", "probesCovered", "scenesAwait", "onMonitorsKeyChanged"):
            self.assertNotIn(name, self.source)
        # Si al acabar una lectura buena de las pantallas, con la sección abierta, lo publicado no es de este
        # conjunto, se relee (una vez: encadenada si hay una en marcha); el mismo conjunto no relee nada.
        body = self.function("revalidateScenes")
        self.assertIn('!scenesOpen || monitorsKey === ""', body)
        self.assertIn("!sceneReader.running && scenesMonitors === monitorsKey", body)
        self.assertIn("readScenes();", body)
        probe = self.source[self.source.index("id: probe"):self.source.index("id: writer")]
        self.assertEqual(probe.count("revalidateScenes"), 1)
        self.assertNotIn("readScenes", probe)
        # Sin un CLI que no pudo leer las pantallas la lista llega sin comparar: se dice que no se pudo comprobar.
        self.assertIn("panel.scenesBlind = blind;", reader)
        self.assertIn("blind = result.monitors === null;", reader)
        # Desplegar siempre relee (plegada no se relee nada y lo leído puede ser de otros monitores).
        self.assertIn("readScenes();", self.function("toggleScenes"))

    def test_the_name_field_does_not_count_utf16_units_the_cli_judges_the_name(self):
        start = self.source.index('objectName: "displaySceneName"')
        field = self.source[start:self.source.index("onAccepted: {", start)]
        self.assertNotIn("maximumLength", field)
        self.assertIn("sceneKey(sceneName.trim())", self.function("saveScene"))

    def test_the_invalid_name_text_says_what_the_names_allow_in_both_languages(self):
        for language, words in (("es", ("40 caracteres", "marcas combinantes")),
                                ("en", ("40 characters", "combining marks"))):
            messages = json.loads((ROOT / f"i18n/{language}.json").read_text(encoding="utf-8"))
            for word in words:
                self.assertIn(word, messages["display.error_invalid_scene"], language)

    def test_recall_snapshot_keeps_off_monitors_so_revert_turns_them_back(self):
        body = self.function("sceneSnapshot")
        self.assertIn("entry.active = output.active", body)
        self.assertIn("if (!output.active)", body)

    def test_scenes_are_read_only_when_the_section_is_open_or_after_writing(self):
        # Plegada de inicio: abrir el panel no lanza ninguna orden más que antes.
        self.assertIn("property bool scenesOpen: false", self.source)
        self.assertNotIn("readScenes", self.function("refresh"))
        self.assertNotIn("Component.onCompleted: panel.readScenes", self.source)
        self.assertIn("if (scenesOpen) {", self.function("toggleScenes"))
        self.assertIn("readScenes();", self.function("toggleScenes"))
        # Un cambio de monitores solo relee si la sección está abierta (revalidateScenes, desde la clave).
        self.assertIn("!scenesOpen", self.function("revalidateScenes"))
        # Las otras lecturas: tras guardar o borrar, y la que se pidió mientras se leía.
        self.assertEqual(self.source.count("panel.readScenes();"), 2)

    def reader(self):
        start = self.source.index("id: sceneReader")
        return self.source[start:self.source.index("\n    }\n", start)]

    def writer(self):
        start = self.source.index("id: writer")
        return self.source[start:self.source.index("\n    ScriptProcess {\n        id: sceneReader", start)]

    def test_a_reply_without_a_list_is_an_error_not_an_empty_list(self):
        body = self.reader()
        self.assertIn('if (!Array.isArray(result.scenes) || (result.monitors !== null && !Array.isArray(result.monitors)))\n'
                      '                    throw new Error("");', body)
        self.assertIn("read = result.scenes;", body)
        self.assertNotIn("panel.scenes = result.scenes;", self.source)

    def test_an_unreadable_reply_has_its_own_text_and_not_the_one_about_sway(self):
        body = self.reader()
        self.assertIn('failed = reason.startsWith("display.error_") ? reason : "display.error_scenes_read";', body)
        # Ni el nombre del error de Sway ni su filtro (errorKey) se usan para las escenas.
        self.assertNotIn("errorKey", body)
        self.assertNotIn("error_swaymsg", body)
        for language in ("es", "en"):
            messages = json.loads((ROOT / f"i18n/{language}.json").read_text(encoding="utf-8"))
            self.assertIn("display.error_scenes_read", messages, language)
            self.assertNotEqual(messages["display.error_scenes_read"], messages["display.error_swaymsg"], language)

    def test_the_list_is_reassigned_only_when_it_changes_so_the_buttons_keep_the_focus(self):
        self.assertIn("JSON.stringify(read) !== JSON.stringify(panel.scenes)", self.source)
        self.assertEqual(self.source.count("panel.scenes = "), 1)

    def test_a_failed_read_is_an_error_and_not_an_empty_list(self):
        self.assertIn("property string scenesError", self.source)
        self.assertIn("objectName: \"displayScenesError\"", self.source)
        self.assertIn('panel.scenesError === ""', self.source)
        self.assertIn("panel.scenesError = failed;", self.source)

    def test_the_empty_messages_wait_for_a_finished_read(self):
        # Mientras corre la primera lectura la lista vacía es «aún no se sabe», no «no hay».
        self.assertIn("property bool scenesRead: false", self.source)
        self.assertIn("panel.scenesOpen && panel.scenesRead && panel.scenesError === \"\"", self.source)
        # Solo al desplegar vuelve a ser «aún no se sabe»: una relectura no parpadea el «sin escenas».
        self.assertIn("scenesRead = false;", self.function("toggleScenes"))
        self.assertEqual(self.source.count("scenesRead = false;"), 1)
        # Con otra lectura pendiente no se quita lo que ya se sabía: solo se marca como sabido al acabar la última.
        self.assertIn("if (!panel.scenesAgain)\n                panel.scenesRead = true;", self.source)
        self.assertNotIn("scenesRead = !", self.source)
        self.assertIn("property bool outputsRead: false", self.source)
        self.assertIn("visible: panel.outputsRead && panel.outputs.length === 0", self.source)
        self.assertIn("panel.outputsRead = true;", self.source)

    def test_delete_and_replace_ask_first(self):
        for part in ("function askDeleteScene(", "function confirmScene(", "property var sceneAsk",
                     "display.scene_delete_confirm", "display.scene_replace_confirm",
                     'objectName: "displaySceneDeleteConfirmation"',
                     'objectName: "displaySceneReplaceConfirmation"'):
            self.assertIn(part, self.source)
        # El botón de borrar ya no borra: pregunta.
        self.assertIn("panel.askDeleteScene(scene.modelData.name)", self.source)
        self.assertNotIn("function deleteScene(", self.source)

    def test_enter_in_the_name_field_does_not_save_under_the_replace_question(self):
        # Intro y el botón cumplen la misma condición: con la pregunta de sustituir abierta no se guarda.
        start = self.source.index('objectName: "displaySceneName"')
        field = self.source[start:self.source.index('objectName: "displaySceneSave"', start)]
        accepted = field[field.index("onAccepted: {"):]
        self.assertIn('if (panel.sceneAsk?.kind !== "replace")\n                        panel.saveScene();', accepted)
        self.assertNotIn("onAccepted: panel.saveScene()", self.source)
        button = self.source[self.source.index('objectName: "displaySceneSave"'):]
        self.assertIn('panel.sceneAsk?.kind !== "replace"', button[:button.index("onClicked")])

    def test_whether_a_name_exists_is_decided_by_the_cli_and_not_by_the_panel_list(self):
        # La lista puede estar desfasada o sin leer: el panel guarda sin preguntar y es el CLI quien se niega.
        body = self.function("saveScene")
        self.assertIn('apply(["scene-save", name]);', body)
        for stale in ("scenes", "sceneAsk", "sceneReader", "scenesError"):
            self.assertNotIn(stale, body)
        start = self.source.index('objectName: "displaySceneSave"')
        button = self.source[start:self.source.index("onClicked: panel.saveScene()", start)]
        self.assertNotIn("sceneReader", button)
        self.assertNotIn("scenesError", button)
        # La pregunta de sustituir sale de la respuesta del CLI, y solo si el campo sigue con ese nombre.
        body = self.writer()
        self.assertIn('result.error === "display.error_scene_exists"', body)
        self.assertIn('command[0] === "scene-save" && command.length === 2', body)
        self.assertIn('asks = exists && panel.sceneFieldIs(command[1]);', body)
        self.assertIn('if (asks)\n                panel.sceneAsk = {kind: "replace", name: command[1]};', body)
        # Con la pregunta, ese rechazo no es un error que mostrar, y la lista desfasada se relee.
        self.assertIn('panel.writeError = asks ? "" : panel.errorKey(result.error ?? "");', body)
        self.assertIn('if (sceneCommand && (!ok || ["scene-save", "scene-delete"].includes(command[0])))', body)
        # Confirmada la pregunta se repite pidiendo sustituir.
        self.assertIn('["scene-save", asked.name, "replace"]', self.function("confirmScene"))

    def test_a_failed_scene_command_rereads_the_list_and_keeps_its_error(self):
        # Otro proceso borró o cambió el archivo: scene-delete/scene-apply fallan con scene_unknown,
        # scene_missing o scenes_file y la fila vieja no puede quedarse; el error mostrado no se borra.
        body = self.writer()
        self.assertIn('const sceneCommand = String(command[0]).startsWith("scene-");', body)
        condition = 'if (sceneCommand && (!ok || ["scene-save", "scene-delete"].includes(command[0])))'
        self.assertEqual(body.count("panel.readScenes();"), 1)
        reread = body.index(condition)
        self.assertEqual(body[reread:].split("\n")[1].strip(), "panel.readScenes();")
        # La relectura no toca writeError: ni la función ni el lector lo escriben.
        self.assertNotIn("writeError", self.function("readScenes"))
        self.assertNotIn("writeError", self.reader())
        # Va tras el catch: se relee tanto si no hay JSON como si el CLI trae la clave del fallo.
        self.assertLess(body.index("} catch (failure) {"), reread)
        for language in ("es", "en"):
            messages = json.loads((ROOT / f"i18n/{language}.json").read_text(encoding="utf-8"))
            for key in ("display.error_scene_unknown", "display.error_scene_missing", "display.error_scenes_file"):
                self.assertIn(key, messages, language)

    def test_the_name_field_is_only_cleared_if_it_still_holds_the_saved_name(self):
        body = self.writer()
        self.assertIn('if (ok && command[0] === "scene-save" && panel.sceneFieldIs(command[1]))\n'
                      '                panel.sceneName = "";', body)
        self.assertNotIn('if (writer.arguments[0] === "scene-save")\n                    panel.sceneName', body)
        field = self.function("sceneFieldIs")
        self.assertIn('name !== "" && sceneKey(sceneName.trim()) === name', field)

    def test_a_refusal_for_a_name_no_longer_in_the_field_is_shown_and_not_swallowed(self):
        # El usuario cambió el campo mientras se guardaba y el nombre ya existía: no se guardó nada, no se
        # pregunta por un nombre que ya no es el escrito y el aviso (que ya existe) no se pierde.
        body = self.writer()
        decided = body.index("asks = exists && panel.sceneFieldIs(command[1]);")
        shown = body.index('panel.writeError = asks ? "" : panel.errorKey(result.error ?? "");')
        self.assertLess(decided, shown)
        # El error solo se calla si de verdad se pregunta; si no, pasa por errorKey y se muestra la clave del CLI.
        self.assertNotIn('writeError = exists ?', body)
        self.assertIn("display.error_scene_exists", json.loads((ROOT / "i18n/es.json").read_text(encoding="utf-8")))
        self.assertIn("display.error_scene_exists", json.loads((ROOT / "i18n/en.json").read_text(encoding="utf-8")))
        self.assertIn('startsWith("display.error_")', self.function("errorKey"))

    def test_the_confirmed_comment_matches_what_the_scene_snapshot_holds(self):
        # `confirmed` también guarda las pantallas apagadas y el modo, la escala y la sincronización adaptable.
        start = self.source.index("property var confirmed: null")
        comment = self.source[self.source.rindex("// Lo último confirmado", 0, start):start]
        for part in ("sceneSnapshot", "apagadas", "`mode`", "`scale`", "`vrr`", "`active: false`"):
            self.assertIn(part, comment)
        snapshot = self.function("sceneSnapshot")
        for part in ("entry.active = output.active", "entry.mode =", "entry.scale =", "entry.vrr ="):
            self.assertIn(part, snapshot)
        self.assertIn("{name, missing, lit}", self.source)

    def test_the_delete_question_keeps_the_keyboard_when_the_list_is_reassigned(self):
        # La pregunta se recrea con la fila: el teclado vuelve a su «Cancelar» (ConfirmationButtons solo
        # lo enfoca al activarse, y recreada ya está activa).
        self.assertIn('"displaySceneDeleteConfirmation"', self.function("outsideFocus"))
        start = self.source.index('objectName: "displaySceneDeleteConfirmation"')
        confirmation = self.source[start:self.source.index("onCanceled:", start)]
        self.assertIn("property string sceneOf: scene.modelData.name", confirmation)
        self.assertIn("function sceneConfirmation(", self.source)
        body = self.function("returnFocus")
        self.assertIn('mark.control === "displaySceneDeleteConfirmation"', body)
        self.assertIn("confirmation.cancelItem.forceActiveFocus(mark.reason)", body)
        # Si la pregunta ya no está, al botón de borrar de la misma escena.
        self.assertIn('control: "displaySceneDelete"', body)

    def test_the_scene_controls_are_tab_stops_that_keep_and_give_back_the_focus(self):
        body = self.function("outsideFocus")
        for name in ("displayCanvas", "displayIdentify", "displayChoose", "displayScene", "displaySceneDelete",
                     "displaySceneDeleteConfirmation", "displaySceneSave", "displaySceneName"):
            self.assertIn(f'"{name}"', body)
        self.assertIn("function sceneButton(", self.source)
        self.assertIn("row.giveBackFocus(asked.control, asked.scene", self.source)
        self.assertIn('control: "displayScene"', self.function("applyScene"))
        self.assertIn("scene.modelData.missing === true", self.source)

    def test_texts_exist_in_both_languages(self):
        keys = {"display.scenes", "display.scenes_empty", "display.scene_name", "display.scene_save",
                "display.scene_apply", "display.scene_delete", "display.scene_delete_named",
                "display.scene_missing_note", "display.scene_unknown_note", "display.scene_delete_confirm",
                "display.scene_replace_confirm",
                "display.error_invalid_scene", "display.error_scene_missing", "display.error_scene_exists",
                "display.error_scene_unknown", "display.error_scenes_file", "display.error_scenes_limit",
                "display.error_scenes_read"}
        for language in ("es", "en"):
            messages = json.loads((ROOT / f"i18n/{language}.json").read_text(encoding="utf-8"))
            self.assertFalse(keys - messages.keys(), (language, sorted(keys - messages.keys())))
        for key in ("display.error_invalid_scene", "display.error_scene_missing", "display.error_scene_unknown",
                    "display.error_scene_exists", "display.error_scenes_file", "display.error_scenes_limit"):
            self.assertIn(f'"{key}"', (ROOT / "shell/modules/display/display_cli.py").read_text())


def scene_driver(window=False):
    """El guion del panel con verbos más (con `window`, el panel va en una ventana: sin ella no hay foco de
    teclado, como en window_driver() de test_display): `scenes` despliega o pliega la sección, `drawn:nombre` espera a que se
    vea un control, `note:nombre` anota su texto, `isfresh` anota si lo leído de las escenas es fresco (el CLI lo
    calculó con los monitores de ahora), `fresh` espera a que lo sea, `read` espera a que acabe la lectura de las
    escenas, `started:n` espera a que hayan empezado n lecturas de las escenas (con las pantallas ya leídas por
    el CLI), `asked:n` espera a que hayan empezado n lecturas de las pantallas, `chained` espera a que arranque la
    lectura encadenada (ya no hay otra pedida), `moved:n` espera a
    que el segundo monitor esté en x = n, `gap` anota la distancia entre los botones de las dos primeras
    escenas (los avisos que salen o se van entre ellas la mueven), `flips` anota cuántas veces ha cambiado
    `scenesFresh`, `rows:n` espera a que se vean n botones de escena, `savescene:nombre` y `deletescene:nombre`
    guardan o borran una escena como el panel (el borrado, con su pregunta confirmada), `release` suelta la lectura retenida (una por vez) y `signal:nombre` crea ese archivo en el
    caso para avisar al Sway del caso."""
    waiting = '            if (verb === "wait" &&'
    chain = '            else if (verb === "retry")'
    counting = '    function writes(): int {'
    for anchor in (waiting, chain, counting):
        if DRIVER.count(anchor) != 1:
            raise AssertionError("El guion del panel ya no tiene dónde añadir los verbos de las escenas")
    base = DRIVER
    if window:
        base = DRIVER.replace("    Loader {\n", "    FloatingWindow {\n    implicitWidth: 400\n"
                              "    implicitHeight: 600\n    Loader {\n").replace(
                              "    Timer {\n", "    }\n\n    Timer {\n")
        if base == DRIVER:
            raise AssertionError("El guion del panel ya no tiene dónde poner la ventana")
    return base.replace(
        counting, '    // Veces que ha cambiado la frescura de lo leído de las escenas.\n'
                  '    property int flips: 0\n'
                  '    Connections {\n'
                  '        target: loader.item\n'
                  '        function onScenesFreshChanged() { driver.flips += 1; }\n'
                  '    }\n\n' + counting
    ).replace(
        waiting, '            // Como los pasos del guion base: si no se cumple, deja dicho cuál espera (waiting()).\n'
                 '            if (verb === "drawn" && findAll(panel, value).length === 0) { waiting(); return; }\n'
                 '            if (verb === "fresh" && !panel.scenesFresh) { waiting(); return; }\n'
                 '            if (verb === "read" && !panel.scenesRead) { waiting(); return; }\n'
                 '            if (verb === "rows" && findAll(panel, "displayScene").length !== Number(value))\n'
                 '                { waiting(); return; }\n'
                 '            if (verb === "chained" && panel.scenesAgain) { waiting(); return; }\n'
                 '            if (verb === "started" && driver.lines("scene-reads.log") < Number(value))\n'
                 '                { waiting(); return; }\n'
                 '            if (verb === "asked" && driver.lines("status-asks.log") < Number(value))\n'
                 '                { waiting(); return; }\n'
                 '            if (verb === "moved" && panel.outputs[1]?.x !== Number(value)) { waiting(); return; }\n'
                 + waiting
    ).replace(
        chain, '            else if (verb === "scenes") panel.toggleScenes();\n'
               '            else if (verb === "savescene") {\n'
               '                panel.sceneName = value;\n'
               '                panel.saveScene();\n'
               '            }\n'
               '            else if (verb === "deletescene") {\n'
               '                panel.askDeleteScene(value);\n'
               '                panel.confirmScene();\n'
               '            }\n'
               '            else if (verb === "isfresh") console.info("DISPLAY_FRESH " + panel.scenesFresh);\n'
               '            else if (verb === "flips") console.info("DISPLAY_FLIPS " + driver.flips);\n'
               '            else if (verb === "gap") {\n'
               '                const buttons = findAll(panel, "displayScene");\n'
               '                console.info("DISPLAY_GAP " + Math.round(buttons[1].mapToItem(buttons[0], 0, 0).y));\n'
               '            }\n'
               '            else if (verb === "signal")\n'
               '                Quickshell.execDetached(["/usr/bin/touch", Quickshell.env("DISPLAY_FIXTURE") + "/" + value]);\n'
               '            else if (verb === "release")\n'
               '                Quickshell.execDetached(["/usr/bin/touch", Quickshell.env("DISPLAY_FIXTURE") + "/release-scenes"]);\n'
               '            else if (verb === "note")\n'
               '                console.info("DISPLAY_NOTE " + (findAll(panel, value)[0]?.text ?? "-"));\n' + chain)


@unittest.skipUnless(QS, "quickshell requerido para probar el comportamiento del panel")
class SceneRowDrawnTests(unittest.TestCase):
    """La fila de la escena, dibujada por el panel real: `scene` llega por modelData de un Repeater (#448)."""

    # Las ayudas del panel, sin traer la clase de pruebas al ámbito del módulo (se ejecutaría dos veces).
    _panel = display_tests.PanelRestoreTests
    run_panel = _panel.run_panel
    settle = _panel.settle
    logged = _panel.logged
    texts = staticmethod(_panel.texts)
    del _panel

    MONITORS = tuple({"name": name, "make": "", "model": "", "serial": ""} for name in ("eDP-1", "HDMI-A-1"))

    def test_the_button_of_a_scene_with_all_its_monitors_can_be_pressed_and_recalls_it(self):
        scene = {"name": NAME, "missing": False, "lit": self.MONITORS}
        writes, output = self.run_panel(
            [], ["idle", "scenes", "drawn:displayScene", "can:displayScene", "note:displaySceneUnknownNote",
                 "press:displayScene/0", "writes:1"],
            driver=scene_driver(), extra={"scenes": [scene]})
        self.assertEqual(self.logged(output, "DISPLAY_CAN"), ["displayScene true"])
        # Con el botón activo no hay aviso de «no se pudo comprobar» (findAll solo devuelve lo visible).
        self.assertEqual(self.logged(output, "DISPLAY_NOTE"), ["-"])
        self.assertEqual(writes[:1], [["scene-apply", NAME]])

    def test_a_scene_step_that_is_never_met_ends_the_case_saying_which_one_waited(self):
        # Los pasos de las escenas avisan como los del guion base: «rows:99» (solo hay una escena) no se
        # cumple nunca y el fallo dice cuál esperaba, con el corte unos 20 s tras la última marca.
        scene = {"name": NAME, "missing": False, "lit": self.MONITORS}
        with self.assertRaises(AssertionError) as caught:
            self.run_panel([], ["idle", "scenes", "rows:99"], driver=scene_driver(), extra={"scenes": [scene]})
        self.assertIn("El caso se cortó sin cumplir un paso", str(caught.exception))
        self.assertIn("DISPLAY_WAITING rows:99", str(caught.exception))
        self.assertGreaterEqual(caught.exception.quiet, 19)
        self.assertLess(caught.exception.quiet, 20 + 40)
        self.assertLess(caught.exception.spent, 120)

    def test_a_scene_whose_monitors_do_not_match_any_connected_one_stays_off_and_says_why(self):
        # missing false, pero su monitor encendido no coincide con ninguna salida: sin por quién preguntar.
        elsewhere = ({"name": "DP-9", "make": "", "model": "", "serial": ""},)
        scene = {"name": NAME, "missing": False, "lit": elsewhere}
        _, output = self.run_panel(
            [], ["idle", "scenes", "drawn:displaySceneUnknownNote", "can:displayScene",
                 "note:displaySceneUnknownNote", "note:displaySceneMissingNote", "wait:5"],
            driver=scene_driver(), extra={"scenes": [scene]})
        self.assertEqual(self.logged(output, "DISPLAY_CAN"), ["displayScene false"])
        notes = self.logged(output, "DISPLAY_NOTE")
        self.assertEqual(len(notes), 2)
        self.assertIn(notes[0], self.texts("display.scene_unknown_note"))
        self.assertEqual(notes[1], "-")

    def test_a_scene_whose_monitors_are_unknown_stays_off_and_says_why(self):
        scene = {"name": NAME, "missing": None, "lit": None}
        _, output = self.run_panel(
            [], ["idle", "scenes", "drawn:displaySceneUnknownNote", "can:displayScene",
                 "note:displaySceneUnknownNote", "note:displaySceneMissingNote", "wait:5"],
            driver=scene_driver(), extra={"scenes": [scene]})
        self.assertEqual(self.logged(output, "DISPLAY_CAN"), ["displayScene false"])
        notes = self.logged(output, "DISPLAY_NOTE")
        self.assertEqual(len(notes), 2)
        self.assertIn(notes[0], self.texts("display.scene_unknown_note"))
        # El aviso de monitor ausente no se ve (findAll solo devuelve lo visible, y anota «-» si no hay nada).
        self.assertEqual(notes[1], "-")

    @staticmethod
    def displays_change_while_the_scenes_are_held(change, then=None):
        """El Sway del caso: al llegar el guion a «ready» retiene las lecturas de las escenas (`hold-scenes`, cada
        una hasta un «release» del guion), aplica `change(state)` al estado y avisa de un cambio de pantallas.
        Con `then`, espera al «signal:again» del guion (la lectura ya retenida) y hace otro cambio igual."""
        def wait_for(root, name):
            deadline = time.monotonic() + 10
            while not (root / name).exists() and time.monotonic() < deadline:
                time.sleep(0.02)

        def apply(root, emit, how):
            with (root / "lock").open("a") as lock:
                lock_within(lock, timeout=10)
                state = json.loads((root / "state.json").read_text())
                how(state)
                (root / "state.json").write_text(json.dumps(state))
            emit(display_tests.IPC_EVENT_OUTPUT, {"change": "unspecified"})

        def react(root, emit):
            wait_for(root, "ready")
            (root / "hold-scenes").touch()
            apply(root, emit, change)
            if then is not None:
                wait_for(root, "again")
                apply(root, emit, then)
        return react

    @staticmethod
    def unplug_the_last_monitor(state):
        state["outputs"].pop()
        for scene in state["scenes"]:
            scene["missing"] = True

    @staticmethod
    def plug_in_a_monitor(state):
        state["outputs"].append({**state["outputs"][0], "name": "DP-2", "x": 3840})
        for scene in state["scenes"]:
            scene["missing"] = False

    def test_a_monitor_unplugged_does_not_show_the_unknown_note_while_the_scenes_are_read_again(self):
        # La escena solo enciende HDMI-A-1. Al desconectarlo, y hasta que se relean las escenas, lo leído sigue
        # diciendo «no falta ninguno»: sin un monitor por el que preguntar se vería el aviso de «no se pudo
        # comprobar» y luego, ya releído, el de «falta un monitor». La lectura espera a que la prueba la suelte.
        scene = {"name": NAME, "missing": False, "lit": self.MONITORS[1:]}
        _, output = self.run_panel(
            [], ["idle", "scenes", "drawn:displayScene", "ready", "gone:1", "isfresh",
                 "can:displayScene", "note:displaySceneUnknownNote", "note:displaySceneMissingNote",
                 "release", "fresh", "isfresh", "drawn:displaySceneMissingNote", "note:displaySceneMissingNote",
                 "note:displaySceneUnknownNote", "wait:5"],
            react=self.displays_change_while_the_scenes_are_held(self.unplug_the_last_monitor),
            driver=scene_driver(), extra={"scenes": [scene]})
        self.assertEqual(self.logged(output, "DISPLAY_FRESH"), ["false", "true"])
        self.assertEqual(self.logged(output, "DISPLAY_CAN"), ["displayScene false"])
        notes = self.logged(output, "DISPLAY_NOTE")
        self.assertEqual(len(notes), 4)
        # Mientras la lectura está pendiente no se dice nada; releída, solo el aviso del monitor ausente.
        self.assertEqual(notes[:2], ["-", "-"])
        self.assertIn(notes[2], self.texts("display.scene_missing_note"))
        self.assertEqual(notes[3], "-")

    def test_a_monitor_unplugged_while_the_section_is_folded_shows_no_note_until_the_read_after_unfolding(self):
        # Plegada la sección no se relee nada: lo leído sigue siendo del conjunto de monitores de antes del
        # cambio y no es fresco. Al desplegarla la lectura (retenida) aún no ha vuelto: ningún aviso hasta que
        # termine y sea la de los monitores de ahora.
        scene = {"name": NAME, "missing": False, "lit": self.MONITORS[1:]}
        _, output = self.run_panel(
            [], ["idle", "scenes", "drawn:displayScene", "scenes", "ready", "gone:1", "isfresh", "scenes",
                 "drawn:displayScene", "isfresh", "can:displayScene", "note:displaySceneUnknownNote",
                 "note:displaySceneMissingNote", "release", "fresh", "isfresh", "drawn:displaySceneMissingNote",
                 "note:displaySceneMissingNote", "note:displaySceneUnknownNote", "wait:5"],
            react=self.displays_change_while_the_scenes_are_held(self.unplug_the_last_monitor),
            driver=scene_driver(), extra={"scenes": [scene]})
        self.assertEqual(self.logged(output, "DISPLAY_FRESH"), ["false", "false", "true"])
        self.assertEqual(self.logged(output, "DISPLAY_CAN"), ["displayScene false"])
        notes = self.logged(output, "DISPLAY_NOTE")
        self.assertEqual(len(notes), 4)
        # Mientras la lectura está pendiente no se dice nada; releída, solo el aviso del monitor ausente.
        self.assertEqual(notes[:2], ["-", "-"])
        self.assertIn(notes[2], self.texts("display.scene_missing_note"))
        self.assertEqual(notes[3], "-")

    def test_a_monitor_plugged_back_in_hides_the_missing_note_while_the_scenes_are_read_again(self):
        # La escena enciende un monitor que no está (aviso de monitor ausente). Al conectarlo, y hasta que se
        # relean las escenas, lo leído sigue diciendo «falta»: el aviso se calla en vez de decir lo que ya no
        # es cierto, y al releer no queda ningún aviso y el botón se puede pulsar.
        lit = (self.MONITORS[0], {"name": "DP-2", "make": "", "model": "", "serial": ""})
        scene = {"name": NAME, "missing": True, "lit": lit}
        _, output = self.run_panel(
            [], ["idle", "scenes", "drawn:displaySceneMissingNote", "ready", "outputs:3", "isfresh",
                 "can:displayScene", "note:displaySceneMissingNote", "note:displaySceneUnknownNote",
                 "release", "fresh", "isfresh", "can:displayScene", "note:displaySceneMissingNote",
                 "note:displaySceneUnknownNote", "wait:5"],
            react=self.displays_change_while_the_scenes_are_held(self.plug_in_a_monitor),
            driver=scene_driver(), extra={"scenes": [scene]})
        self.assertEqual(self.logged(output, "DISPLAY_FRESH"), ["false", "true"])
        self.assertEqual(self.logged(output, "DISPLAY_CAN"), ["displayScene false", "displayScene true"])
        self.assertEqual(self.logged(output, "DISPLAY_NOTE"), ["-", "-", "-", "-"])

    def test_the_empty_message_stays_while_the_scenes_are_read_again_after_the_displays_change(self):
        # Sin ninguna escena, una relectura retenida no hace parpadear el «no hay escenas guardadas».
        _, output = self.run_panel(
            [], ["idle", "scenes", "drawn:displayScenesEmpty", "ready", "gone:1", "isfresh",
                 "note:displayScenesEmpty", "release", "fresh", "isfresh", "note:displayScenesEmpty", "wait:5"],
            react=self.displays_change_while_the_scenes_are_held(self.unplug_the_last_monitor),
            driver=scene_driver(), extra={"scenes": []})
        self.assertEqual(self.logged(output, "DISPLAY_FRESH"), ["false", "true"])
        notes = self.logged(output, "DISPLAY_NOTE")
        self.assertEqual(len(notes), 2)
        for note in notes:
            self.assertIn(note, self.texts("display.scenes_empty"))

    def test_the_empty_message_stays_through_two_chained_reads_after_two_changes_of_displays(self):
        # El segundo cambio llega con la primera relectura retenida: al soltarla se encadena otra (también
        # retenida). Entre ambas el «no hay escenas guardadas» sigue a la vista: ya se sabía que no había.
        _, output = self.run_panel(
            [], ["idle", "scenes", "drawn:displayScenesEmpty", "ready", "gone:1", "started:2", "signal:again",
                 "outputs:2",
                 "isfresh", "note:displayScenesEmpty", "release", "chained", "isfresh", "note:displayScenesEmpty",
                 "release", "fresh", "isfresh", "note:displayScenesEmpty", "wait:5"],
            react=self.displays_change_while_the_scenes_are_held(self.unplug_the_last_monitor,
                                                                 then=self.plug_in_a_monitor),
            driver=scene_driver(), extra={"scenes": []})
        self.assertEqual(self.logged(output, "DISPLAY_FRESH"), ["false", "false", "true"])
        notes = self.logged(output, "DISPLAY_NOTE")
        self.assertEqual(len(notes), 3)
        for note in notes:
            self.assertIn(note, self.texts("display.scenes_empty"))

    @staticmethod
    def react_with(prepare, change):
        """El Sway del caso: al llegar el guion a «ready» hace `prepare(root)` (retener lecturas), aplica
        `change(state)` al estado y avisa de un cambio de pantallas."""
        def react(root, emit):
            deadline = time.monotonic() + 10
            while not (root / "ready").exists() and time.monotonic() < deadline:
                time.sleep(0.02)
            prepare(root)
            with (root / "lock").open("a") as lock:
                lock_within(lock, timeout=10)
                state = json.loads((root / "state.json").read_text())
                change(state)
                (root / "state.json").write_text(json.dumps(state))
            emit(display_tests.IPC_EVENT_OUTPUT, {"change": "unspecified"})
        return react

    @staticmethod
    def retune_the_second_monitor(state):
        # Escala, posición y modo cambian; el conjunto de monitores no.
        state["outputs"][1].update(x=2400, scale=2, exact_scale=2, mode="b2")

    def test_changing_scale_position_or_mode_keeps_the_notes_and_does_not_move_the_column(self):
        # Dos escenas: la primera con aviso de monitor ausente y la segunda sin él. Cambiar escala, posición y
        # modo de un monitor no cambia qué monitores hay: lo leído sigue fresco, no se relee, no se oculta el
        # aviso ni salta la columna (distancia entre los botones).
        lit = (self.MONITORS[0], {"name": "DP-2", "make": "", "model": "", "serial": ""})
        scenes = [{"name": NAME, "missing": True, "lit": lit},
                  {"name": NAME + " 2", "missing": False, "lit": self.MONITORS}]
        _, output = self.run_panel(
            [], ["idle", "scenes", "drawn:displaySceneMissingNote", "fresh", "isfresh", "gap", "flips",
                 "ready", "moved:2400", "isfresh", "gap", "flips", "note:displaySceneMissingNote", "wait:5"],
            react=self.react_with(lambda root: None, self.retune_the_second_monitor),
            driver=scene_driver(), extra={"scenes": scenes})
        self.assertEqual(self.logged(output, "DISPLAY_FRESH"), ["true", "true"])
        gaps = self.logged(output, "DISPLAY_GAP")
        self.assertEqual(len(gaps), 2)
        self.assertEqual(gaps[0], gaps[1])
        flips = self.logged(output, "DISPLAY_FLIPS")
        self.assertEqual(len(flips), 2)
        self.assertEqual(flips[0], flips[1])
        self.assertIn(self.logged(output, "DISPLAY_NOTE")[0], self.texts("display.scene_missing_note"))
        self.assertEqual(self.scene_reads, 1)

    def test_unfolding_before_the_first_read_of_the_displays_says_nothing_until_they_arrive(self):
        # La primera lectura de las pantallas está retenida: no hay conjunto de monitores con el que comparar y
        # lo leído de las escenas no es fresco (ningún aviso, botón apagado). Al llegar las pantallas el CLI ya
        # había devuelto ese mismo conjunto: no hace falta releer, y sale el aviso de «no se pudo comprobar» (la
        # escena no dice qué monitores enciende).
        scene = {"name": NAME, "missing": None, "lit": None}
        _, output = self.run_panel(
            [], ["scenes", "drawn:displayScene", "read", "isfresh", "can:displayScene",
                 "note:displaySceneUnknownNote", "signal:release-status", "outputs:2", "fresh", "isfresh",
                 "note:displaySceneUnknownNote", "wait:5"],
            driver=scene_driver(), extra={"scenes": [scene], "hold_status": True})
        self.assertEqual(self.logged(output, "DISPLAY_FRESH"), ["false", "true"])
        self.assertEqual(self.logged(output, "DISPLAY_CAN"), ["displayScene false"])
        notes = self.logged(output, "DISPLAY_NOTE")
        self.assertEqual(len(notes), 2)
        self.assertEqual(notes[0], "-")
        self.assertIn(notes[1], self.texts("display.scene_unknown_note"))
        self.assertEqual(self.scene_reads, 1)

    def test_a_read_of_the_scenes_finishing_before_the_answer_of_the_displays_says_nothing_until_it_arrives(self):
        # Llega el aviso de un cambio de pantallas y la lectura de las mismas queda retenida. Plegar y desplegar
        # lanza una lectura de escenas que acaba antes de esa respuesta: devuelve ya los monitores de ahora, pero
        # el panel aún conoce los de antes. Ningún aviso hasta que llegue la respuesta; entonces coinciden, no
        # hace falta releer y sale el aviso de monitor ausente.
        scene = {"name": NAME, "missing": False, "lit": self.MONITORS[1:]}

        def hold_the_displays(root):
            (root / "hold-status").touch()

        _, output = self.run_panel(
            [], ["idle", "scenes", "drawn:displayScene", "fresh", "ready", "asked:2", "scenes", "scenes", "read",
                 "isfresh", "can:displayScene", "note:displaySceneMissingNote", "note:displaySceneUnknownNote",
                 "signal:release-status", "gone:1", "fresh", "isfresh", "note:displaySceneMissingNote",
                 "wait:5"],
            react=self.react_with(hold_the_displays, self.unplug_the_last_monitor),
            driver=scene_driver(), extra={"scenes": [scene]})
        self.assertEqual(self.logged(output, "DISPLAY_FRESH"), ["false", "true"])
        self.assertEqual(self.logged(output, "DISPLAY_CAN"), ["displayScene false"])
        notes = self.logged(output, "DISPLAY_NOTE")
        self.assertEqual(len(notes), 3)
        self.assertEqual(notes[:2], ["-", "-"])
        self.assertIn(notes[2], self.texts("display.scene_missing_note"))
        self.assertEqual(self.scene_reads, 2)

    def test_the_apply_button_off_for_stale_data_keeps_the_keyboard_and_does_nothing_when_pressed(self):
        # El botón con el foco del teclado pierde la opción de pulsarse al cambiar los monitores (lectura
        # retenida) pero no el foco, y pulsarlo no escribe nada.
        scene = {"name": NAME, "missing": False, "lit": self.MONITORS}
        writes, output = self.run_panel(
            [], ["idle", "scenes", "drawn:displayScene", "fresh", "can:displayScene", "focus:displayScene/0",
                 "focused", "ready", "gone:1", "can:displayScene", "focused", "press:displayScene/0", "wait:5",
                 "release", "wait:2"],
            react=self.displays_change_while_the_scenes_are_held(self.unplug_the_last_monitor),
            driver=scene_driver(window=True), extra={"scenes": [scene]})
        self.assertEqual(self.logged(output, "DISPLAY_CAN"), ["displayScene true", "displayScene false"])
        focus = self.logged(output, "DISPLAY_FOCUS")
        self.assertEqual(len(focus), 2)
        self.assertEqual(focus[0], focus[1])
        self.assertIn("displayScene", focus[0])
        self.assertTrue(focus[0].endswith("true"))
        self.assertEqual(writes, [])

    @staticmethod
    def there_and_back():
        """Dos cambios para el Sway del caso: se desconecta el último monitor y, después, se vuelve a conectar el
        mismo (A -> B -> A)."""
        kept = {}

        def away(state):
            kept["outputs"] = copy.deepcopy(state["outputs"])
            SceneRowDrawnTests.unplug_the_last_monitor(state)

        def back(state):
            state["outputs"] = kept["outputs"]
            for scene in state["scenes"]:
                scene["missing"] = False
        return away, back

    def test_displays_that_change_and_come_back_while_the_scenes_are_read_end_fresh_and_say_nothing_stale(self):
        # A -> B -> A con la primera relectura (la de B) retenida: lo leído de A sigue valiendo al volver, pero la
        # relectura de B, al acabar, no (y no es para los monitores de ahora): ni aviso ni botón hasta que acaba la
        # encadenada, que ya los lee con A.
        away, back = self.there_and_back()
        scene = {"name": NAME, "missing": False, "lit": self.MONITORS[1:]}
        _, output = self.run_panel(
            [], ["idle", "scenes", "drawn:displayScene", "fresh", "ready", "gone:1", "started:2", "signal:again",
                 "outputs:2", "isfresh", "release", "chained", "isfresh", "note:displaySceneMissingNote",
                 "can:displayScene", "release", "fresh", "isfresh", "can:displayScene",
                 "note:displaySceneMissingNote", "note:displaySceneUnknownNote", "wait:5"],
            react=self.displays_change_while_the_scenes_are_held(away, then=back),
            driver=scene_driver(), extra={"scenes": [scene]})
        self.assertEqual(self.logged(output, "DISPLAY_FRESH"), ["true", "false", "true"])
        self.assertEqual(self.logged(output, "DISPLAY_CAN"), ["displayScene false", "displayScene true"])
        self.assertEqual(self.logged(output, "DISPLAY_NOTE"), ["-", "-", "-"])

    def test_a_set_of_monitors_that_the_read_never_matches_is_read_again_only_once(self):
        # El CLI devuelve siempre un conjunto distinto del que ve el panel (aquí, sin el segundo monitor): tras la
        # respuesta de pantallas que llega con la sección abierta hay una sola relectura, no un bucle.
        only_the_first = [self.MONITORS[0]]
        scene = {"name": NAME, "missing": False, "lit": self.MONITORS}
        _, output = self.run_panel(
            [], ["idle", "scenes", "read", "ready", "started:2", "wait:30", "isfresh", "can:displayScene"],
            react=self.react_with(lambda root: None, lambda state: None),
            driver=scene_driver(), extra={"scenes": [scene], "scenes_monitors": only_the_first})
        self.assertEqual(self.logged(output, "DISPLAY_FRESH"), ["false"])
        self.assertEqual(self.logged(output, "DISPLAY_CAN"), ["displayScene false"])
        self.assertEqual(self.scene_reads, 2)

    def test_a_cli_that_cannot_read_the_displays_says_it_could_not_check_and_does_not_read_in_a_loop(self):
        # Sin las pantallas el CLI da `monitors` null: no hay con qué comparar. La escena no se puede recuperar y
        # se dice (no se pudo comprobar), en vez de quedar apagada sin explicación; y no se relee.
        scene = {"name": NAME, "missing": None, "lit": None}
        _, output = self.run_panel(
            [], ["idle", "scenes", "drawn:displaySceneUnknownNote", "isfresh", "can:displayScene",
                 "note:displaySceneUnknownNote", "wait:30"],
            driver=scene_driver(), extra={"scenes": [scene], "scenes_monitors": None})
        self.assertEqual(self.logged(output, "DISPLAY_FRESH"), ["false"])
        self.assertEqual(self.logged(output, "DISPLAY_CAN"), ["displayScene false"])
        notes = self.logged(output, "DISPLAY_NOTE")
        self.assertEqual(len(notes), 1)
        self.assertIn(notes[0], self.texts("display.scene_unknown_note"))
        self.assertEqual(self.scene_reads, 1)

    def test_when_the_panel_cannot_read_the_displays_the_button_stays_off_and_says_it_could_not_check(self):
        # La lectura de las pantallas del panel falla siempre: no hay conjunto con el que comparar lo leído de las
        # escenas, que nunca será fresco. El botón queda apagado y el aviso de «no se pudo comprobar» lo explica.
        scene = {"name": NAME, "missing": False, "lit": self.MONITORS}
        _, output = self.run_panel(
            [], ["scenes", "drawn:displaySceneUnknownNote", "isfresh", "can:displayScene",
                 "note:displaySceneUnknownNote", "wait:5"],
            driver=scene_driver(), extra={"scenes": [scene], "status_error": True})
        self.assertEqual(self.logged(output, "DISPLAY_FRESH"), ["false"])
        self.assertEqual(self.logged(output, "DISPLAY_CAN"), ["displayScene false"])
        notes = self.logged(output, "DISPLAY_NOTE")
        self.assertEqual(len(notes), 1)
        self.assertIn(notes[0], self.texts("display.scene_unknown_note"))

    def test_saving_or_deleting_a_scene_keeps_the_rows_fresh_and_the_notes_in_place_while_the_list_is_read(self):
        # Dos escenas con aviso de monitor ausente en la primera. Guardar una tercera o borrar la segunda hace
        # releer las escenas (retenida): mientras tanto lo ya dibujado no cambia (ni la frescura, ni los avisos, ni
        # la columna), y al acabar la lista tiene una fila más o una menos.
        scenes = [{"name": NAME, "missing": True, "lit": self.MONITORS},
                  {"name": NAME + " 2", "missing": False, "lit": self.MONITORS}]
        for steps, rows in ((["savescene:Nueva"], 3), (["deletescene:" + NAME + " 2"], 1)):
            with self.subTest(steps=steps):
                _, output = self.run_panel(
                    [], ["idle", "scenes", "drawn:displaySceneMissingNote", "fresh", "isfresh", "gap", "flips",
                         "note:displaySceneMissingNote", "ready", "moved:2400"] + steps +
                        ["writes:1", "started:2", "isfresh", "gap", "flips", "note:displaySceneMissingNote",
                         "release", "rows:" + str(rows), "fresh", "isfresh", "flips", "note:displaySceneMissingNote",
                         "wait:5"],
                    react=self.react_with(lambda root: (root / "hold-scenes").touch(), self.retune_the_second_monitor),
                    driver=scene_driver(), extra={"scenes": scenes})
                self.assertEqual(self.logged(output, "DISPLAY_FRESH"), ["true", "true", "true"])
                flips = self.logged(output, "DISPLAY_FLIPS")
                self.assertEqual(len(flips), 3)
                self.assertEqual(len(set(flips)), 1, flips)
                notes = self.logged(output, "DISPLAY_NOTE")
                self.assertEqual(len(notes), 3)
                for note in notes:
                    self.assertIn(note, self.texts("display.scene_missing_note"))
                gaps = self.logged(output, "DISPLAY_GAP")
                self.assertEqual(len(gaps), 2)
                self.assertEqual(gaps[0], gaps[1])

    def test_the_empty_message_stays_while_the_list_is_read_after_saving_the_first_scene(self):
        # Sin ninguna escena, guardar una hace releer la lista (retenida): hasta que llega sigue el «no hay
        # escenas guardadas» (ya se sabía), sin parpadeo ni apagón de frescura; después sale la fila.
        _, output = self.run_panel(
            [], ["idle", "scenes", "drawn:displayScenesEmpty", "fresh", "flips", "ready", "moved:2400",
                 "savescene:Nueva", "writes:1", "started:2", "isfresh", "flips", "note:displayScenesEmpty",
                 "release", "rows:1", "isfresh", "flips", "note:displayScenesEmpty", "wait:5"],
            react=self.react_with(lambda root: (root / "hold-scenes").touch(), self.retune_the_second_monitor),
            driver=scene_driver(), extra={"scenes": []})
        self.assertEqual(self.logged(output, "DISPLAY_FRESH"), ["true", "true"])
        flips = self.logged(output, "DISPLAY_FLIPS")
        self.assertEqual(len(flips), 3)
        self.assertEqual(len(set(flips)), 1, flips)
        notes = self.logged(output, "DISPLAY_NOTE")
        self.assertEqual(len(notes), 2)
        self.assertIn(notes[0], self.texts("display.scenes_empty"))
        self.assertEqual(notes[1], "-")

    def test_a_scene_with_a_monitor_missing_stays_off_and_has_its_own_note_only(self):
        scene = {"name": NAME, "missing": True, "lit": self.MONITORS}
        _, output = self.run_panel(
            [], ["idle", "scenes", "drawn:displayScene", "drawn:displaySceneMissingNote", "can:displayScene",
                 "note:displaySceneMissingNote", "note:displaySceneUnknownNote", "wait:5"],
            driver=scene_driver(), extra={"scenes": [scene]})
        self.assertEqual(self.logged(output, "DISPLAY_CAN"), ["displayScene false"])
        notes = self.logged(output, "DISPLAY_NOTE")
        self.assertEqual(len(notes), 2)
        self.assertIn(notes[0], self.texts("display.scene_missing_note"))
        self.assertEqual(notes[1], "-")


if __name__ == "__main__":
    unittest.main()
