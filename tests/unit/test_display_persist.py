"""Persistencia de pantallas: `save` escribe outputs.conf y `rescue` evita quedarse sin ninguna."""

import copy
import json
import os
import runpy
import shlex
import signal
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from tests.unit import profile_env  # noqa: F401 - throwaway profile
from tests.unit.test_display import CLI, OUTPUTS, ROOT, FakeSway, run_main

sys.path.insert(0, str(ROOT / "lib"))
from swayshell.sway_config import config_lock

BEGIN = "# BEGIN swayshell outputs"
END = "# END swayshell outputs"
RESCUE = "exec_always --no-startup-id ~/.local/bin/swayshellctl display-rescue"
PANEL = 'output "BOE 0x0BCA 0x00000000" enable mode 1920x1080@60.001Hz scale 1 transform normal position 0 0'
# La serie de HDMI-A-1 lleva un salto de línea: no puede ir en la configuración y se usa el conector.
EXTERNAL = 'output "HDMI-A-1" enable mode 3840x2160 scale 1.5 transform 90 position -1440 120'
OFF = 'output "X Y Z1" disable'
# Lee la configuración y sus include como Sway: una variable sin `set` anterior es un error.
STRICT_SWAY = """import re, shlex, sys
from pathlib import Path

known = set()


def check(path):
    for line in Path(path).read_text().splitlines():
        words = shlex.split(line, comments=True)
        if words[:1] == ["include"]:
            check(words[1])
        elif words[:1] == ["set"]:
            known.add(words[1])
        elif words and not known.issuperset(re.findall(r"[$][a-z_]+", line)):
            sys.exit("Error on line: unknown variable")


check(sys.argv[3])
"""


class SaveTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name)
        self.bin = self.base / "bin"
        self.bin.mkdir()
        self.path = self.base / "xdg config/swayshell/outputs.conf"
        self.config = self.base / "sway-config"
        self.include()
        environment = patch.dict(os.environ, {
            "PATH": str(self.bin), "HOME": str(self.base), "XDG_STATE_HOME": str(self.base / "state"),
            "XDG_CONFIG_HOME": str(self.base / "xdg config"), "SWAYSOCK": "",
        })
        environment.start()
        self.addCleanup(environment.stop)
        version = json.dumps({"loaded_config_file_name": str(self.config)})
        self.fake("swaymsg", f"printf '%s' {shlex.quote(version)}")
        self.fake("sway", "exit 0")

    def include(self, before="", after=""):
        self.config.write_text(f"{before}include {shlex.quote(str(self.path))}\n{after}")

    def fake(self, name, body):
        path = self.bin / name
        path.write_text(f"#!/usr/bin/sh\n{body}\n")
        path.chmod(0o700)

    def sway(self, outputs=OUTPUTS, **options):
        sway = FakeSway(outputs=outputs, **options)
        sway.replies["get_version"] = json.dumps({"loaded_config_file_name": str(self.config)})
        return sway

    def save(self, outputs=OUTPUTS):
        sway = self.sway(outputs)
        code, result = run_main(["save"], sway)
        self.assertEqual(sway.commands, [], "guardar solo lee")
        return code, result

    def entries(self):
        lines = self.path.read_text().splitlines()
        return [line for line in lines[lines.index(BEGIN) + 1:lines.index(END)] if not line.startswith("#")]

    def put(self, *entries, before="", after=""):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(before + "\n".join([BEGIN, *entries, END, ""]) + after)

    def test_save_writes_every_connected_output_in_a_private_managed_block(self):
        self.assertEqual(self.save(), (0, {"ok": True}))
        self.assertEqual(self.entries(), [EXTERNAL, PANEL, OFF, RESCUE])
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(self.path.parent.stat().st_mode), 0o700)
        self.assertNotIn(" bg ", self.path.read_text())

    def test_the_rescue_line_is_only_written_while_a_screen_is_saved_as_off(self):
        self.assertEqual(self.save(OUTPUTS[:2])[0], 0)
        self.assertEqual(self.entries(), [EXTERNAL, PANEL])

    def test_a_missing_or_repeated_serial_falls_back_to_the_connector(self):
        # Una copia por pantalla: deepcopy de la lista mantendría el mismo objeto repetido.
        outputs = [copy.deepcopy(output) for output in (OUTPUTS[0], OUTPUTS[2], OUTPUTS[2])]
        outputs[0]["serial"] = "Unknown"
        outputs[2]["name"] = "DP-8"
        self.assertEqual(self.save(outputs)[0], 0)
        self.assertEqual(self.entries(), [PANEL.replace("BOE 0x0BCA 0x00000000", "eDP-1"),
                                          'output "DP-9" disable', 'output "DP-8" disable', RESCUE])

    def test_identifiers_that_sway_would_reinterpret_are_not_written(self):
        for serial in ('a"b', "a$b", "a\\b", "a;b", "", "x" * 300):
            with self.subTest(serial=serial):
                outputs = copy.deepcopy([OUTPUTS[0]])
                outputs[0]["serial"] = serial
                self.assertEqual(self.save(outputs)[0], 0)
                self.assertEqual(self.entries(), [PANEL.replace("BOE 0x0BCA 0x00000000", "eDP-1")])
                self.path.unlink()

    def test_an_identifier_longer_than_sway_compares_is_not_written(self):
        # «BOE 0x0BCA » ocupa 11 bytes; cada «ñ», dos.
        for serial, kept in (("x" * 116, True), ("x" * 117, False), ("ñ" * 58, True), ("ñ" * 59, False)):
            with self.subTest(serial=serial):
                outputs = copy.deepcopy([OUTPUTS[0]])
                outputs[0]["serial"] = serial
                self.assertEqual(self.save(outputs)[0], 0)
                name = f"BOE 0x0BCA {serial}" if kept else "eDP-1"
                self.assertEqual(self.entries(), [PANEL.replace("BOE 0x0BCA 0x00000000", name)])
                self.path.unlink()

    def test_adaptive_sync_is_saved_only_when_sway_states_it(self):
        for state, suffix in (("enabled", " adaptive_sync on"), ("disabled", " adaptive_sync off"), (None, "")):
            with self.subTest(state=state):
                outputs = copy.deepcopy([OUTPUTS[0]])
                if state:
                    outputs[0]["adaptive_sync_status"] = state
                self.assertEqual(self.save(outputs)[0], 0)
                self.assertEqual(self.entries(), [PANEL + suffix])
                self.path.unlink()

    def test_a_custom_mode_is_saved_as_custom(self):
        outputs = copy.deepcopy([OUTPUTS[0]])
        outputs[0]["current_mode"] = {"width": 1600, "height": 900, "refresh": 60000}
        self.assertEqual(self.save(outputs)[0], 0)
        self.assertIn(" mode --custom 1600x900@60Hz ", self.entries()[0])

    def test_saving_keeps_disconnected_screens_and_the_users_own_lines(self):
        away = 'output "Acme Projector 77" enable mode 1280x720@60Hz scale 1 transform normal position 0 0'
        self.put(away, 'output "BOE 0x0BCA 0x00000000" disable', 'output "eDP-1" disable',
                 'output "HDMI-A-1" disable', "workspace 1 output eDP-1", RESCUE,
                 before="# mine\n", after="set $mine 1\n")
        self.assertEqual(self.save(OUTPUTS[:2])[0], 0)
        self.assertEqual(self.entries(), [EXTERNAL, away, PANEL])
        content = self.path.read_text()
        self.assertTrue(content.startswith(f"# mine\n{BEGIN}\n"))
        self.assertTrue(content.endswith(f"{END}\nset $mine 1\n"))

    def test_saving_keeps_a_disconnected_screen_with_adaptive_sync(self):
        away = [f'output "Acme Projector {state}" enable mode 1280x720@60Hz scale 1 transform normal '
                f"position 0 0 adaptive_sync {state}" for state in ("on", "off")]
        self.put(*away)
        self.assertEqual(self.save(OUTPUTS[:2])[0], 0)
        for entry in away:
            self.assertIn(entry, self.entries())

    def test_lines_by_connector_go_before_the_ones_by_identifier(self):
        # Al recargar, Sway deja que una línea posterior por conector sustituya a la de «marca modelo serie».
        away = 'output "Dell X 1" enable scale 2'
        connector = 'output "DP-9" disable'
        self.put(away, connector)
        self.assertEqual(self.save(OUTPUTS[:2])[0], 0)
        self.assertEqual(self.entries(), [connector, EXTERNAL, away, PANEL, RESCUE])
        before = self.path.read_bytes()
        self.assertEqual(self.save(OUTPUTS[:2])[0], 0)
        self.assertEqual(self.path.read_bytes(), before)

    def test_disconnected_screens_are_bounded_dropping_the_oldest(self):
        away = [f'output "Acme Screen {number}" disable' for number in range(40)]
        self.put(*away)
        self.assertEqual(self.save([OUTPUTS[0]])[0], 0)
        self.assertEqual(self.entries(), [*away[-CLI.outputs_config.MAX_KEPT:], PANEL, RESCUE])
        # Si sobran, las guardadas por conector se descartan antes, estén donde estén en el archivo.
        kept = away[:CLI.outputs_config.MAX_KEPT]
        self.put(*kept, 'output "DP-9" disable')
        self.assertEqual(self.save([OUTPUTS[0]])[0], 0)
        self.assertEqual(self.entries(), [*kept, PANEL, RESCUE])

    def test_saving_the_same_layout_does_not_rewrite_the_file(self):
        self.assertEqual(self.save()[0], 0)
        before = self.path.stat()
        self.fake("sway", "exit 1")  # tampoco se vuelve a validar
        self.assertEqual(self.save(), (0, {"ok": True}))
        self.assertEqual(self.path.stat().st_ino, before.st_ino)

    def test_saving_twice_is_stable_when_the_users_text_lacks_a_final_newline(self):
        for text in ("# mine", "# mine\n", "# mine\n\n"):
            with self.subTest(text=text):
                self.path.parent.mkdir(parents=True, exist_ok=True)
                self.path.write_text(text)
                self.fake("sway", "exit 0")
                self.assertEqual(self.save(), (0, {"ok": True}))
                content, before = self.path.read_bytes(), self.path.stat()
                self.fake("sway", "exit 1")
                self.assertEqual(self.save(), (0, {"ok": True}))
                self.assertEqual(self.path.read_bytes(), content)
                self.assertEqual(self.path.stat().st_ino, before.st_ino)
                self.assertTrue(content.startswith(text.encode()))

    def test_nothing_is_saved_without_an_image_on_every_active_screen(self):
        dark = copy.deepcopy(OUTPUTS)
        dark[1]["power"] = False
        no_mode = copy.deepcopy(OUTPUTS)
        del no_mode[0]["current_mode"]
        for outputs in (dark, no_mode, [OUTPUTS[2]], []):
            with self.subTest(outputs=outputs):
                self.assertEqual(self.save(outputs), (1, {"ok": False, "error": "display.error_no_image"}))
                self.assertFalse(self.path.exists())

    def test_a_configuration_that_does_not_include_the_file_is_reported(self):
        self.config.write_text("output * bg /x fill\n")
        self.assertEqual(self.save(), (1, {"ok": False, "error": "display.error_not_included"}))
        self.assertFalse(self.path.exists())
        self.put(OFF)
        self.assertEqual(self.save()[1]["error"], "display.error_not_included")
        self.assertEqual(self.entries(), [OFF])

    def test_a_configuration_that_cannot_be_read_is_reported(self):
        self.config.unlink()
        self.assertEqual(self.save()[1]["error"], "display.error_config_unreadable")
        self.assertFalse(self.path.exists())

    def test_the_quoted_include_of_a_path_with_spaces_counts_before_the_file_exists(self):
        # The other form that sway-autostart.py writes: without the file, only the line says it.
        self.config.write_text(f"include /.'{self.path}'\n")
        self.assertFalse(self.path.exists())
        self.assertEqual(self.save(), (0, {"ok": True}))

    def test_a_dynamic_include_does_not_stop_saving(self):
        self.include(before="include '$(/usr/bin/true)'\n")
        self.assertEqual(self.save(), (0, {"ok": True}))

    def test_the_layered_include_of_fedora_is_read_and_never_run(self):
        # The files its patterns match are part of what Sway loaded, so an output of one of them is seen;
        # any other command in an include stays unread (and nothing runs).
        layered = self.base / "layered.d"
        layered.mkdir()
        (layered / "20-outputs.conf").write_text("output eDP-1 scale 2\n")
        ran = self.base / "ran"
        pattern = f"{layered}/*.conf"
        for name, command, warned in (
            ("the command of Fedora", f'/usr/libexec/sway/layered-include "{pattern}"', True),
            ("shell syntax", f'/usr/libexec/sway/layered-include "{pattern}"; touch {shlex.quote(str(ran))}', False),
            ("another command", f'/usr/bin/echo "{pattern}"', False),
        ):
            with self.subTest(name):
                self.path.unlink(missing_ok=True)
                self.include(before=f"include '$({command})'\n")
                expected = {"ok": True, "warnings": ["display.warn_user_outputs"]} if warned else {"ok": True}
                self.assertEqual(self.save(), (0, expected))
        self.assertFalse(ran.exists(), "no se ejecuta nada de la configuración")

    def test_what_cannot_be_followed_does_not_hide_the_other_included_files(self):
        warned = (0, {"ok": True, "warnings": ["display.warn_user_outputs"]})
        (self.base / "a-directory.conf").mkdir()
        nested = self.base / "nested.conf"
        nested.write_bytes(b"# caf\xe9\noutput eDP-1 scale 2\n")
        ran = self.base / "ran"
        for line in (f"include '$(/usr/bin/touch {shlex.quote(str(ran))})'", "include a-directory.conf",
                     "include 'unbalanced"):
            with self.subTest(line=line):
                self.include(before=f"{line}\ninclude {nested.name}\n")
                self.assertEqual(self.save(), warned)
        self.assertFalse(ran.exists(), "no se ejecuta nada de la configuración")

    def test_a_large_configuration_is_reviewed_whole_or_reported(self):
        padding = "# " + "x" * 200 + "\n"
        self.include(before="output eDP-1 scale 2\n" + padding * 1000)
        self.assertEqual(self.save(), (0, {"ok": True, "warnings": ["display.warn_user_outputs"]}))
        self.path.unlink()
        self.include(before=padding * 6000)
        self.assertEqual(self.save(), (1, {"ok": False, "error": "display.error_config_too_large"}))
        self.assertFalse(self.path.exists())

    def test_the_include_is_found_through_other_included_files(self):
        self.path.parent.mkdir(parents=True)
        self.path.touch()
        nested = self.base / "nested.conf"
        nested.write_text(f"include {shlex.quote(str(self.path))}\n")
        self.config.write_text(f"include {nested.name}\n")
        self.assertEqual(self.save(), (0, {"ok": True}))

    def check_variables(self):
        """A `sway` that, like the real one, rejects variables not set in what it reads."""
        path = self.bin / "sway"
        path.write_text(f"#!{sys.executable}\n" + STRICT_SWAY)
        path.chmod(0o700)

    def test_outputs_conf_is_checked_inside_the_configuration_that_sets_its_variables(self):
        own = "bindsym $mod+p exec foot\noutput eDP-1 bg $wall fill\n"
        nested = self.base / "nested.conf"
        nested.write_text(f"include {shlex.quote(str(self.path))}\n")
        self.check_variables()
        for name, include in (("directo", self.path), ("a través de otro archivo", nested)):
            with self.subTest(name):
                self.config.write_text(f"set $mod Mod4\nset $wall /x.png\ninclude {shlex.quote(str(include))}\n")
                self.put(OFF, after=own)
                self.assertEqual(self.save(), (0, {"ok": True}))
                self.assertEqual(self.entries(), [EXTERNAL, PANEL, OFF, RESCUE])
                self.assertTrue(self.path.read_text().endswith(own))

    def test_a_variable_that_nothing_sets_is_still_rejected(self):
        self.put(OFF, after="bindsym $mod+p exec foot\n")
        previous = self.path.read_bytes()
        self.check_variables()
        self.assertEqual(self.save(), (1, {"ok": False, "error": "display.error_config_invalid"}))
        self.assertEqual(self.path.read_bytes(), previous)

    def test_a_rejected_text_is_never_put_in_place(self):
        self.put(OFF)
        previous, before = self.path.read_bytes(), self.path.stat()
        seen = self.base / "seen"
        # Anota lo que hay en outputs.conf mientras se comprueba cada archivo.
        note = f"/usr/bin/cat {shlex.quote(str(self.path))} >> {shlex.quote(str(seen))}\n"
        # Falla con cualquier archivo menos el vacío de control: Sway arranca y la config está mal.
        for body, key in (('[ "$3" = /dev/null ]', "display.error_config_invalid"),
                          ("exec /usr/bin/sleep 5", "display.error_unchecked")):
            with self.subTest(key=key):
                seen.unlink(missing_ok=True)
                self.fake("sway", note + body)
                with patch.object(CLI.sway_reload, "VALIDATE_TIMEOUT", 0.5):
                    self.assertEqual(self.save(), (1, {"ok": False, "error": key}))
                self.assertEqual(set(seen.read_bytes().splitlines()), set(previous.splitlines()))
                self.assertEqual(self.path.read_bytes(), previous)
                self.assertEqual((self.path.stat().st_ino, self.path.stat().st_mtime_ns),
                                 (before.st_ino, before.st_mtime_ns))
                self.assertEqual(list(self.path.parent.iterdir()), [self.path])

    def test_a_file_rejected_once_in_place_is_restored(self):
        self.put(OFF)
        previous = self.path.read_bytes()
        # La copia pasa; la configuración ya con el archivo en su sitio, no.
        config = shlex.quote(str(self.config))
        for body, key in ((f'[ "$3" != {config} ]', "display.error_config_invalid"),
                          (f'[ "$3" != {config} ] || exec /usr/bin/sleep 5', "display.error_unchecked")):
            with self.subTest(key=key):
                self.fake("sway", body)
                with patch.object(CLI.sway_reload, "VALIDATE_TIMEOUT", 0.5):
                    self.assertEqual(self.save(), (1, {"ok": False, "error": key}))
                self.assertEqual(self.path.read_bytes(), previous)
                self.assertEqual(list(self.path.parent.iterdir()), [self.path])

    def test_a_request_to_stop_while_the_copy_is_checked_leaves_the_file_alone(self):
        self.put(OFF)
        previous = self.path.read_bytes()
        received = []
        # Un receptor propio: la señal se reenvía al terminar y no debe acabar con las pruebas.
        handler = signal.signal(signal.SIGHUP, lambda number, _frame: received.append(number))
        self.addCleanup(signal.signal, signal.SIGHUP, handler)
        self.fake("sway", "kill -HUP $PPID")
        self.assertEqual(self.save(), (1, {"ok": False, "error": "display.error_unchecked"}))
        self.assertEqual(received, [signal.SIGHUP])
        self.assertEqual(self.path.read_bytes(), previous)
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])

    def test_an_edit_made_while_the_file_is_checked_is_not_written_or_restored_over(self):
        config = shlex.quote(str(self.config))
        edit = f"printf '# mine\\n' > {shlex.quote(str(self.path))}\n"
        for body, key in ((edit, "display.error_outputs_file"),  # mientras se comprueba la copia
                          (f'[ "$3" = {config} ] || exit 0\n{edit}exit 1', "display.error_restore_file")):
            with self.subTest(key=key):
                self.put(OFF)
                self.fake("sway", body)
                self.assertEqual(self.save()[1]["error"], key)
                self.assertEqual(self.path.read_text(), "# mine\n")

    def test_a_sway_that_cannot_start_saves_and_says_so(self):
        self.fake("sway", "exit 1")
        self.assertEqual(self.save(), (0, {"ok": True, "warnings": ["display.warn_unchecked"]}))
        self.assertEqual(self.entries(), [EXTERNAL, PANEL, OFF, RESCUE])

    def test_both_warnings_are_given_together(self):
        self.fake("sway", "exit 1")
        self.include(before="output eDP-1 scale 2\n")
        self.assertEqual(self.save(), (0, {"ok": True, "warnings": ["display.warn_unchecked",
                                                                    "display.warn_user_outputs"]}))

    def test_output_lines_written_with_variables_are_warned(self):
        warned = (0, {"ok": True, "warnings": ["display.warn_user_outputs"]})
        for lines in ("set $s scale 2\noutput eDP-1 $s", "set $o output\n$o eDP-1 scale 2",
                      'set $s "scale 2"\noutput eDP-1 $s', "set $a scale\nset $b $a 2\noutput eDP-1 $b",
                      "set $s bg\nset $ss scale\noutput eDP-1 $ss 2", "set $s transform\noutput eDP-1 {\n  $s 90\n}"):
            with self.subTest(lines=lines):
                self.include(before=lines + "\n")
                self.assertEqual(self.save(), warned)
        with self.subTest("definida en la configuración y usada en outputs.conf"):
            self.include(before="set $s scale 2\n")
            self.put(OFF, after="output eDP-1 $s\n")
            self.assertEqual(self.save(), warned)
        with self.subTest("variables que solo ponen el fondo"):
            self.path.unlink()
            self.include(before='set $bg bg "/a b/x.png" fill\nset $m eDP-1\noutput $m $bg\n')
            self.assertEqual(self.save(), (0, {"ok": True}))

    def test_own_output_lines_in_the_configuration_are_warned(self):
        warned = (0, {"ok": True, "warnings": ["display.warn_user_outputs"]})
        for line in ("output eDP-1 scale 2", "output * mode 1920x1080", "output DP-1 disable",
                     "output \"A B C\" position 0 0", "output eDP-1 bg /x fill transform 90",
                     "output eDP-1 {\n    res 1920x1080\n}"):
            with self.subTest(line=line):
                self.include(before=line + "\n")
                self.assertEqual(self.save(), warned)
        with self.subTest("dentro de outputs.conf, fuera del bloque"):
            self.include()
            self.put(OFF, after="output eDP-1 scale 2\n")
            self.assertEqual(self.save(), warned)

    def test_variable_names_of_any_length_are_replaced(self):
        for length in (63, 64, 500):
            with self.subTest(length=length):
                name = "$" + "v" * length
                lines = f"set {name} scale\noutput eDP-1 {name} 2\n"
                self.assertTrue(CLI.outputs_config.sets_geometry(lines.encode()))

    def test_every_way_sway_reads_a_geometry_line_is_found(self):
        for lines in ("output eDP-1\n{\n    scale 2\n}", "output eDP-1\n\n    {\n    scale 2\n}",
                      'output eDP-1 "scale" 2', "output eDP-1 'res' 1920x1080", 'output eDP-1 {\n    "pos" 0 0\n}',
                      "output eDP-1 toggle", "output eDP-1 power on scale 2", "output eDP-1 bg /x fill toggle"):
            with self.subTest(lines=lines):
                self.assertTrue(CLI.outputs_config.sets_geometry(f"{lines}\n".encode()))

    def test_power_toggles_and_wallpaper_values_are_not_geometry(self):
        for lines in ("output eDP-1 power toggle", "output eDP-1 dpms toggle", 'output * "dpms" "toggle"',
                      "output * {\n    power toggle\n}", 'output * bg "scale" fill', "output * background mode fill",
                      "output eDP-1\n{\n    bg /x fill\n}\nfloating_modifier Mod4 normal\n{\n    scale 2",
                      "output eDP-1\nexec foot\n{\n    scale 2", "output eDP-1\n# x\n{\n    scale 2",
                      "output eDP-1 adaptive_sync toggle", "output eDP-1 adaptive_sync enable",
                      "output * allow_tearing toggle", "output * {\n    allow_tearing enable\n}",
                      "output eDP-1 hdr toggle"):
            with self.subTest(lines=lines):
                self.assertFalse(CLI.outputs_config.sets_geometry(f"{lines}\n".encode()))

    def test_wallpaper_and_power_lines_are_not_warned(self):
        self.include(before='output * bg "/a b/mode.png" fill #000000\noutput * {\n    bg /x fill\n}\n'
                            "# output eDP-1 scale 2\noutput * power on\nworkspace 1 output eDP-1\n")
        self.assertEqual(self.save(), (0, {"ok": True}))

    def test_a_file_that_is_not_ours_to_rewrite_is_left_alone(self):
        self.path.parent.mkdir(parents=True)
        target = self.base / "elsewhere"
        target.write_text("# mine\n")
        self.path.symlink_to(target)
        self.assertEqual(self.save()[1]["error"], "display.error_outputs_file")
        self.assertEqual(target.read_text(), "# mine\n")
        self.path.unlink()
        for content in (f"{BEGIN}\n", f"{END}\n{BEGIN}\n", "#" * (CLI.outputs_config.MAX_FILE_BYTES + 1)):
            with self.subTest(content=content[:40]):
                self.path.write_text(content)
                self.assertEqual(self.save()[1]["error"], "display.error_outputs_file")
                self.assertEqual(self.path.read_text(), content)

    def test_a_file_that_would_outgrow_its_limit_is_not_written(self):
        self.path.parent.mkdir(parents=True)
        content = "#" * (CLI.outputs_config.MAX_FILE_BYTES - 1) + "\n"
        self.path.write_text(content)
        self.assertEqual(self.save(), (1, {"ok": False, "error": "display.error_outputs_file"}))
        self.assertEqual(self.path.read_text(), content)

    def test_only_the_first_64_files_of_the_configuration_are_reviewed(self):
        screen = self.base / "screen.conf"
        screen.write_text("output eDP-1 scale 2\n")
        for index in range(63):
            (self.base / f"empty-{index}.conf").touch()
        # El principal cuenta: tras 62 incluidos, `screen` es el archivo 64; tras 63, ya no entra.
        for ahead, warnings in ((62, ["display.warn_user_outputs"]), (63, None)):
            with self.subTest(ahead=ahead):
                empty = "".join(f"include empty-{index}.conf\n" for index in range(ahead))
                self.include(before=f"{empty}include {screen.name}\n")
                self.assertEqual(self.save()[1].get("warnings"), warnings)

    def test_another_change_to_the_configuration_makes_saving_give_up(self):
        with config_lock(), patch.object(CLI.sway_reload, "LOCK_TIMEOUT", 0):
            self.assertEqual(self.save(), (1, {"ok": False, "error": "display.error_busy"}))
        self.assertFalse(self.path.exists())

    def test_apply_save_restores_before_saving_and_saves_nothing_if_that_fails(self):
        entries = json.dumps([{"name": "eDP-1", "transform": "90"}])
        self.assertEqual(run_main(["apply-save", entries], self.sway(fail=("transform",))),
                         (1, {"ok": False, "error": "display.error_swaymsg"}))
        self.assertFalse(self.path.exists())
        self.assertEqual(run_main(["apply-save", entries], self.sway()), (0, {"ok": True}))
        # Lo guardado es lo ya repuesto, no lo que había antes.
        self.assertEqual(self.entries()[1], PANEL.replace("transform normal", "transform 90"))

    def test_apply_save_restores_and_saves_the_rest_when_a_screen_is_gone(self):
        # El panel se cierra sin haber releído que HDMI-A-1 ya no está: su línea se conserva.
        self.put(EXTERNAL)
        entries = json.dumps([{"name": "eDP-1", "transform": "90"},
                              {"name": "HDMI-A-1", "transform": "normal", "mode": "800x600@60Hz"}])
        self.assertEqual(run_main(["apply-save", entries], self.sway([OUTPUTS[0]])), (0, {"ok": True}))
        self.assertEqual(self.entries(), [EXTERNAL, PANEL.replace("transform normal", "transform 90")])

    def test_apply_save_leaves_a_replaced_monitor_alone_and_keeps_the_previous_line(self):
        # En HDMI-A-1 hay ya otro monitor: no recibe el giro del anterior. La línea guardada por marca,
        # modelo y serie se conserva; la guardada por conector pasa a describir al que lo ocupa.
        previous = 'output "Dell U2720Q AB12" enable mode 3840x2160 scale 1.5 transform 90 position -1440 120'
        other = dict(OUTPUTS[1], make="LG", model="27UK", serial="ZZ99", transform="180")
        entries = json.dumps([{"name": "eDP-1", "transform": "90"},
                              {"name": "HDMI-A-1", "make": "Dell", "model": "U2720Q", "serial": "AB12",
                               "transform": "normal", "mode": "800x600@60Hz"}])
        for saved_by, line, kept in (("identifier", previous, True), ("connector", EXTERNAL, False)):
            with self.subTest(saved_by=saved_by):
                self.put(line)
                sway = self.sway([OUTPUTS[0], other])
                self.assertEqual(run_main(["apply-save", entries], sway), (0, {"ok": True}))
                self.assertEqual({call[4] for call in sway.commands}, {"eDP-1"})
                saved = self.entries()
                self.assertEqual(line in saved, kept, saved)
                self.assertFalse([item for item in saved if '"HDMI-A-1"' in item])
                self.assertIn(PANEL.replace("transform normal", "transform 90"), saved)
                other_line = next(item for item in saved if '"LG 27UK ZZ99"' in item)
                self.assertIn("transform 180", other_line)

    def test_apply_save_restores_the_rest_but_does_not_save_an_unconfirmed_mode(self):
        # El panel se cierra sin haber releído que la pantalla ya no anuncia el modo que hay que reponer.
        self.put(EXTERNAL)
        previous = self.path.read_text()
        mode = {"name": "eDP-1", "mode": "800x600@60Hz"}
        cases = {
            "with other settings": [{**mode, "transform": "90"}],
            "only the mode, and another screen": [mode, {"name": "HDMI-A-1", "transform": "normal"}],
            "nothing else to restore": [mode],
            # Encenderla con otro modo tampoco confirma el que tome.
            "a screen to switch on": [{"name": "DP-9", "active": True, "mode": "800x600@60Hz"}],
        }
        for case, entries in cases.items():
            with self.subTest(case=case):
                sway = self.sway()
                self.assertEqual(run_main(["apply-save", json.dumps(entries)], sway),
                                 (1, {"ok": False, "error": "display.error_unreverted"}))
                self.assertFalse([call for call in sway.commands if "mode" in call])
                for entry in entries:
                    for key in ("transform", "active"):
                        if key in entry:
                            self.assertEqual(sway.state()[entry["name"]][key], entry[key])
                self.assertEqual(self.path.read_text(), previous)

    def test_apply_save_saves_a_mode_already_in_use_even_if_it_is_not_announced(self):
        # Un modo propio que ya está puesto no queda por reponer.
        custom = [dict(OUTPUTS[0], modes=[])]
        entries = json.dumps([{"name": "eDP-1", "mode": "1920x1080@60.001Hz"}])
        self.assertEqual(run_main(["apply-save", entries], self.sway(custom)), (0, {"ok": True}))
        self.assertEqual(self.entries(), [PANEL.replace("enable mode", "enable mode --custom")])

    def test_apply_save_saves_no_gap_left_by_a_screen_without_a_place(self):
        # HDMI-A-1 quedó 320 px antes del borde de eDP-1 y solo se le repone el giro.
        external = dict(OUTPUTS[1], scale=1.0, transform="normal",
                        current_mode={"width": 1920, "height": 1080, "refresh": 60000},
                        rect={"x": 1600, "y": 0, "width": 1920, "height": 1080})
        entries = json.dumps([{"name": "HDMI-A-1", "transform": "normal"}])
        self.assertEqual(run_main(["apply-save", entries], self.sway([OUTPUTS[0], external]))[0], 0)
        saved = "\n".join(self.entries())
        self.assertIn("position 1920 0", saved)
        self.assertNotIn("position 1600 0", saved)

    def test_save_takes_no_arguments_and_never_runs_as_root(self):
        self.assertEqual(run_main(["save", "x"], self.sway())[1]["error"], "display.error_usage")
        with patch.object(CLI.os, "geteuid", return_value=0), self.assertRaises(CLI.DisplayError):
            CLI.run(["save"], self.sway())
        self.assertFalse(self.path.exists())


class RescueTests(unittest.TestCase):
    def test_every_screen_is_enabled_when_none_is_left(self):
        outputs = [copy.deepcopy(OUTPUTS[2]) for _ in range(2)]
        outputs[1]["name"] = "DP-8"
        sway = FakeSway(outputs=outputs)
        self.assertEqual(run_main(["rescue"], sway), (0, {"ok": True}))
        self.assertEqual([call[3:] for call in sway.commands],
                         [["output", "DP-9", "enable"], ["output", "DP-8", "enable"]])

    def test_nothing_changes_while_a_screen_is_on(self):
        dark = copy.deepcopy(OUTPUTS)
        dark[0]["power"] = dark[1]["power"] = False  # apagadas por inactividad: siguen activas
        for outputs in (OUTPUTS, dark, []):
            with self.subTest(outputs=outputs):
                sway = FakeSway(outputs=outputs)
                self.assertEqual(run_main(["rescue"], sway), (0, {"ok": True}))
                self.assertEqual(sway.commands, [])

    def test_a_screen_that_does_not_come_back_is_reported(self):
        sway = FakeSway(outputs=[OUTPUTS[2]], fail={"enable"}, once=False)
        self.assertEqual(run_main(["rescue"], sway), (1, {"ok": False, "error": "display.error_not_applied"}))

    def test_swayshellctl_runs_the_rescue(self):
        ctl = runpy.run_path(str(ROOT / "bin/swayshellctl"))
        with patch.object(ctl["subprocess"], "run") as run, patch.object(ctl["sys"], "argv",
                                                                       ["swayshellctl", "display-rescue"]):
            run.return_value.returncode = 0
            self.assertEqual(ctl["main"](), 0)
        self.assertEqual(run.call_args.args[0][1:], ["-B", str(ROOT / "shell/modules/display/display_cli.py"),
                                                     "rescue"])


if __name__ == "__main__":
    unittest.main()
