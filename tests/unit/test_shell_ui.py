import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tests.unit import profile_env  # noqa: F401 - throwaway profile
from tests.unit.probe_process import run_in_group

QS = shutil.which("quickshell") or shutil.which("qs")


def strip_qml_comments(source):
    """Quita los comentarios // y /* */ sin tocar lo que haya dentro de una cadena."""
    pattern = r"""("(?:\\.|[^"\\\n])*"|'(?:\\.|[^'\\\n])*'|`(?:\\.|[^`\\])*`)|//[^\n]*|/\*[\s\S]*?\*/"""
    return re.sub(pattern, lambda m: m.group(1) or " " + "\n" * m.group(0).count("\n"), source)


def icon_buttons(source):
    """El texto de cada `IconButton { ... }` (y de `component X: IconButton { ... }`) sin sus bloques anidados."""
    for start in re.finditer(r"\bIconButton\s*\{", source):
        depth, index, top = 1, start.end(), []
        while depth and index < len(source):
            char = source[index]
            if char in "\"'":  # a brace inside a string does not count
                end = index + 1
                while end < len(source) and source[end] != char:
                    end += 2 if source[end] == "\\" else 1
                if depth == 1:
                    top.append(source[index:end + 1])
                index = end + 1
                continue
            depth += (char == "{") - (char == "}")
            if depth == 1 and char != "}":
                top.append(char)
            index += 1
        yield "".join(top)


class ShellSourceTests(unittest.TestCase):
    def test_local_runner_probe_does_not_start_by_itself(self):
        # Regla 2: la comprobación de existencia no arranca al crear el componente.
        source = strip_qml_comments((ROOT / "shell/core/LocalRunner.qml").read_text(encoding="utf-8"))
        probe = re.search(r"Process\s*\{\s*id:\s*probe\b.*?\n    \}", source, re.DOTALL).group(0)
        self.assertNotRegex(probe, r"\brunning\s*:\s*true")
        deadline = re.search(r"Timer\s*\{\s*id:\s*probeDeadline\b.*?\n    \}", source, re.DOTALL).group(0)
        self.assertNotRegex(deadline, r"\brunning\s*:\s*true")
        # Solo la arrancan check() y, antes del primer run(), el propio run() a través de check().
        self.assertEqual(re.findall(r"\bprobe\.running\s*=\s*true", source), ["probe.running = true"])
        self.assertRegex(source, r"function check\(\)")
        self.assertRegex(source, r"pendingArgs = args;[^\n]*\bcheck\(\)")

    def test_power_service_reads_hibernate_only_when_a_panel_opens(self):
        source = strip_qml_comments((ROOT / "shell/core/PowerService.qml").read_text(encoding="utf-8"))
        self.assertNotIn("onCheckedChanged", source)
        self.assertEqual(len(re.findall(r"\brefreshHibernate\(\)", source)), 1)  # solo su definición
        for panel in ("shell/modules/power/Panel.qml", "shell/modules/startmenu/Panel.qml"):
            text = strip_qml_comments((ROOT / panel).read_text(encoding="utf-8"))
            self.assertIn("power?.refreshHibernate()", text, panel)

    def test_no_runner_consumer_relies_on_the_startup_probe(self):
        # Ningún consumidor espera un `checked` espontáneo: o llama a check() o usa run().
        for path in sorted((ROOT / "shell").rglob("*.qml")):
            source = strip_qml_comments(path.read_text(encoding="utf-8"))
            if "LocalRunner" not in source or path.name == "LocalRunner.qml":
                continue
            if "onCheckedChanged" in source:
                self.assertRegex(source, r"\bcheck\(\)", str(path.relative_to(ROOT)))

    def test_consumers_that_wait_for_checked_also_hear_that_the_check_decided_nothing(self):
        # A check that outlasts its deadline (or is ended by a signal) leaves `checked` false for good:
        # whoever keeps a wait flag until `checked` changes must drop it on probeEnded.
        runner = strip_qml_comments((ROOT / "shell/core/LocalRunner.qml").read_text(encoding="utf-8"))
        self.assertRegex(runner, r"signal probeEnded\(\)")
        self.assertEqual(len(re.findall(r"\bprobeEnded\(\)", runner)), 2)  # the signal and its one emission
        for path, flag in (("shell/modules/quicksettings/GammaProbe.qml", r"probe\.waiting\s*=\s*false"),
                           ("shell/core/KeybindingsService.qml", r"service\.waitingForReader\s*=\s*false"),
                           ("shell/core/NightlightService.qml", r"startPending\s*=\s*false"),
                           ("shell/core/PowerProfilesService.qml", r"onProbeEnded\s*:\s*service\.failPoll\(\)")):
            source = strip_qml_comments((ROOT / path).read_text(encoding="utf-8"))
            self.assertRegex(source, r"onProbeEnded\s*:", path)
            self.assertRegex(source, flag, path)
        keys = strip_qml_comments((ROOT / "shell/core/KeybindingsService.qml").read_text(encoding="utf-8"))
        handler = re.search(r"onProbeEnded\s*:.*?\n        \}", keys, re.DOTALL).group(0)
        self.assertIn('service.message("about.keys.unavailable")', handler)

    def test_services_look_for_nothing_and_start_nothing_at_startup(self):
        # Regla 2: ni `test -x`, ni bluetoothctl, ni brightnessctl, ni sondeo periódico al arrancar.
        def source_of(path):
            return strip_qml_comments((ROOT / path).read_text(encoding="utf-8"))

        def blocks(source, kind):
            found = []
            for match in re.finditer(r"\b" + kind + r"\s*\{", source):
                depth, end = 1, match.end()
                while depth and end < len(source):
                    depth += {"{": 1, "}": -1}.get(source[end], 0)
                    end += 1
                found.append(source[match.start():end])
            return found

        files = {
            "nightlight": source_of("shell/core/NightlightService.qml"),
            "sysfs": source_of("shell/core/SysfsService.qml"),
            "backlight": source_of("shell/modules/quicksettings/Backlight.qml"),
            "bluetooth": source_of("shell/core/BluetoothService.qml"),
            "workspace": source_of("shell/core/WorkspaceService.qml"),
            "taskbar": source_of("shell/core/TaskbarService.qml"),
        }
        controls = source_of("shell/modules/quicksettings/QuickSettings.qml")
        for name, source in files.items():
            with self.subTest(file=name):
                # Ningún Process arranca por sí solo y ningún Timer de sondeo dispara al crearse.
                for process in blocks(source, "Process"):
                    self.assertNotRegex(process, r"\brunning\s*:\s*true")
                for timer in blocks(source, "Timer"):
                    if name != "sysfs":  # su Timer solo recarga archivos de /sys ya listados
                        self.assertNotRegex(timer, r"\brunning\s*:\s*true")
                    if re.search(r"\btriggeredOnStart\s*:\s*true", timer):
                        self.assertNotRegex(timer, r"\brunning\s*:\s*true")
                if name != "nightlight":  # solo ella espera sus dos sondeos, que pide toggle()
                    self.assertNotIn("onCheckedChanged", source)

        # Luz nocturna: disponible hasta que un sondeo no halla ninguna herramienta; check() solo la
        # llama toggle() justo antes de arrancar (el panel y los controles la piden al abrirse).
        nightlight = files["nightlight"]
        self.assertNotIn("Component.onCompleted", nightlight)
        self.assertNotRegex(nightlight, r"onModuleEnabledChanged:[^\n]*\bcheck\(\)")
        self.assertRegex(nightlight, r"readonly property bool available:\s*!\(wlsunset\.missing && gammastep\.missing\)")
        # Llamadas sueltas a check() (sin punto delante ni `: void` detrás): solo la de toggle().
        self.assertEqual(re.findall(r"(?<![.\w])check\(\)(?!\s*:)", nightlight), ["check()"])
        self.assertRegex(nightlight, r"startPending = true;\s*check\(\)")
        self.assertNotRegex(nightlight, r"onCheckedChanged:[^\n]*\bcheck\(\)")
        self.assertIn("check()", source_of("shell/modules/nightlight/Panel.qml"))
        self.assertRegex(controls, r"function panelOpened\(\)[^}]*nightlight\?\.check\(\)")

        # Sysfs: ningún check() automático; el primer run() sondea.
        sysfs = files["sysfs"]
        self.assertNotRegex(sysfs, r"\bcheck\(\)")
        self.assertNotIn("onAvailableChanged", sysfs)
        self.assertNotIn("Component.onCompleted", sysfs)
        self.assertRegex(sysfs, r"writable:[^\n]*writerLoader\.item\s*!==\s*null\s*&&\s*!writerLoader\.item\.missing")

        # Brillo: nada hasta que se abre el panel de controles.
        backlight = files["backlight"]
        self.assertNotRegex(backlight, r"\bcheck\(\)")
        self.assertNotIn("Component.onCompleted", backlight)
        self.assertRegex(backlight, r"property bool watching:\s*false")
        self.assertRegex(backlight, r"running:\s*backlight\.watching\b")
        self.assertRegex(backlight, r"onWatchingChanged:\s*if \(watching\) refresh\(\)")
        self.assertRegex(controls, r"Backlight\s*\{\s*watching:\s*controls\.openPanels\s*>\s*0\s*\}")

        # Bluetooth: ni el módulo suelto ni los controles leen nada al arrancar; solo corre con un
        # panel abierto (watching de los controles o watch() de un panel). El widget suelto es visible
        # (available optimista) hasta que una comprobación o lectura demuestre que falta.
        bluetooth = files["bluetooth"]
        self.assertNotRegex(bluetooth, r"\bcheck\(\)")
        self.assertRegex(bluetooth, r"property bool watching:\s*false")
        self.assertRegex(bluetooth, r"readonly property bool available:\s*!runner\.missing && !failed")
        # El temporizador solo corre con un panel mirando o tras un fallo previo (reintento), nunca con la
        # herramienta ausente ni de forma incondicional.
        self.assertRegex(bluetooth, r"running:\s*service\.watching \|\| service\.viewers > 0 \|\| \(service\.failed && !runner\.missing\)\s*\n\s*repeat:\s*true;\s*triggeredOnStart:\s*true")
        self.assertRegex(controls, r"BluetoothService\s*\{[\s\S]{0,80}?watching:\s*controls\.openPanels\s*>\s*0")
        shell = source_of("shell/shell.qml")
        self.assertNotIn("watching", re.search(r"id: bluetoothLoader.*?\n    \}", shell, re.DOTALL).group(0))
        # La luz nocturna: el gamma espera a que los dos sondeos hayan terminado.
        self.assertRegex(nightlight, r"readonly property bool checked:\s*wlsunset\.checked && gammastep\.checked")
        self.assertRegex(controls, r"nightlight\?\.checked !== true \|\| nightlight\?\.available !== true")

        # Áreas de trabajo y barra de tareas: swaymsg declarado, sin `test -x` previo.
        for name in ("workspace", "taskbar"):
            self.assertNotRegex(files[name], r"\bcheck\(\)")
            reader = [b for b in blocks(files[name], "LocalRunner") if "/usr/bin/swaymsg" in b]
            self.assertEqual(len(reader), 1, name)
            self.assertRegex(reader[0], r"\bdeclared\s*:\s*true")
        runner = source_of("shell/core/LocalRunner.qml")
        self.assertRegex(runner, r"if \(checked \|\| declared\) \{ launch\(args\); return true; \}")

    def test_script_process_reports_signal_deaths_and_stops_with_its_owner(self):
        source = strip_qml_comments((ROOT / "shell/core/ScriptProcess.qml").read_text(encoding="utf-8"))
        # Listas completas: ningún otro manejador puede emitir el código sin mirar el estado.
        self.assertEqual(re.findall(r"\bonExited:\s*(.+?)\s*$", source, re.MULTILINE),
                         ["(code, status) => root.exited(status === 0 ? code : -1)"])
        # Sin comentarios, «exited» aparece solo dos veces: la declaración de la señal y la
        # emisión de onExited. Cualquier otra mención (sin «root.», con «.call» o entre
        # corchetes) falla; un nombre compuesto en tiempo de ejecución no se detecta.
        self.assertEqual(len(re.findall(r"\bexited\b", source)), 2)
        self.assertEqual(re.findall(r"\bstdinEnabled:\s*(.+?)\s*$", source, re.MULTILINE), ["false"])
        self.assertEqual(re.findall(r"\bComponent\.onDestruction:\s*(.+?)\s*$", source, re.MULTILINE),
                         ["process.running = false"])
        # El lanzamiento aparte no depende del hijo que se detiene al destruir.
        self.assertRegex(source, r"function startDetached\(\): void \{\s*"
                                 r"Quickshell\.execDetached\(process\.command\);\s*\}")

    def test_package_window_stops_stale_reads_and_only_counts_the_current_one(self):
        source = strip_qml_comments((ROOT / "shell/core/PackageWindow.qml").read_text(encoding="utf-8"))
        # La carga solo cuenta una lectura del catálogo actual con la ventana visible.
        self.assertRegex(source, r"readonly property bool loading: maintenance\.loading \|\| "
                                 r"\(reader\.running && readerCatalog === catalog && visible\)")
        # La lectura recuerda su catálogo al lanzarse, antes de arrancar el proceso.
        self.assertRegex(source, r"readerCatalog = catalog;\s*"
                                 r"reader\.arguments = removal \? \[\"removable\", catalog\] : \[catalog\];\s*"
                                 r"reader\.running = true;")
        # Cerrar o cambiar de catálogo detiene la lectura obsoleta y la invalida.
        self.assertRegex(source, r"function stopReader\(\): void \{\s*readerCatalog = \"\";\s*"
                                 r"reader\.running = false;\s*\}")
        self.assertEqual(re.findall(r"\bonVisibleChanged:\s*(.+?)\s*$", source, re.MULTILINE),
                         ["if (!visible) stopReader()"])
        self.assertEqual(re.findall(r"\bonCatalogChanged:\s*(.+?)\s*$", source, re.MULTILINE),
                         ["if (readerCatalog !== catalog) stopReader()"])
        # Un resultado de otro catálogo se ignora y se relanza la lectura vigente.
        self.assertRegex(source, r"if \(window\.readerCatalog !== window\.catalog\) \{\s*"
                                 r"Qt\.callLater\(window\.reload\);\s*return;\s*\}")

    def test_package_window_drops_the_file_selector_of_the_previous_list(self):
        source = strip_qml_comments((ROOT / "shell/core/PackageWindow.qml").read_text(encoding="utf-8"))
        self.assertRegex(source, r"function openList\([^)]*\): void \{\s*closeExecutableDialog\(\);")
        self.assertRegex(source, r"if \(window\.exePicker\) \{\s*window\.message = ")
        self.assertRegex(source, r"onRejected: \{\s*if \(window\.exePicker\)\s*window\.visible = false;")

    def test_package_window_marks_the_focused_field_and_the_picked_rows(self):
        source = strip_qml_comments((ROOT / "shell/core/PackageWindow.qml").read_text(encoding="utf-8"))
        for field in ("search", "address"):
            self.assertIn(f"border.color: {field}.activeFocus ? Theme.accent : Theme.muted", source)
        self.assertIn('accessibleDescription: window.selectedRefs.includes(modelData.ref) '
                      '? I18n.t("startmenu.selected") : ""', source)

    def test_services_guard_every_json_parse_against_invalid_data(self):
        for name in ("SystemInfoService", "WorkspaceService"):
            source = (ROOT / f"shell/core/{name}.qml").read_text(encoding="utf-8")
            with self.subTest(service=name):
                guarded = re.findall(r"try \{[^{}]*JSON\.parse\([^{}]*\} catch \(", source)
                self.assertEqual(len(guarded), source.count("JSON.parse("))

    def test_an_invalid_workspace_event_does_not_refresh(self):
        source = (ROOT / "shell/core/WorkspaceService.qml").read_text(encoding="utf-8")
        self.assertRegex(source, r"JSON\.parse\(event\.data\)\.change;\s+\} catch \(error\) \{\s+return;\s+\}")

    def test_invalid_system_details_keep_the_previous_ones(self):
        source = (ROOT / "shell/core/SystemInfoService.qml").read_text(encoding="utf-8")
        # The catch may hold only blank space and comments, so it cannot replace the details.
        ignored = r"(?:\s|//[^\n]*\n|/\*(?:[^*]|\*(?!/))*\*/)*"
        # The whole handler is matched, so no other statement or finally block can touch them.
        self.assertRegex(source, r"onFinished: \(code, data\) => \{"
                                 r"\s*if \(code !== 0\)\s*return;"
                                 r"\s*try \{\s*info\.details = JSON\.parse\(data\);\s*\}"
                                 r"\s*catch \(\w+\) \{" + ignored + r"\}"
                                 r"\s*\}")

    def test_wallpaper_probe_does_not_start_when_the_session_lock_screen_is_used(self):
        wallpaper = strip_qml_comments((ROOT / "shell/core/WallpaperService.qml").read_text(encoding="utf-8"))
        power = strip_qml_comments((ROOT / "shell/core/PowerService.qml").read_text(encoding="utf-8"))
        # El sondeo solo arranca si probeLock lo permite; por defecto se mantiene el comportamiento.
        self.assertEqual(re.findall(r"\bproperty bool probeLock:\s*(.+?)\s*$", wallpaper, re.MULTILINE), ["true"])
        probe = re.search(r"Process \{\s*id: probe\b(.*?)\n    \}", wallpaper, re.DOTALL)
        self.assertIsNotNone(probe)
        self.assertEqual(re.findall(r"\brunning:\s*(.+?)\s*$", probe.group(1), re.MULTILINE), ["service.probeLock"])
        # Con pantalla de bloqueo propia, PowerService ignora ese resultado: no se lanza.
        self.assertEqual(re.findall(r"\bprobeLock:\s*(.+?)\s*$", power, re.MULTILINE), ["!service.lockScreen"])
        self.assertIn('lockScreen ? "" : background.lockReason', power)

    def test_configuration_writer_only_forwards_defined_environment_variables(self):
        source = (ROOT / "shell/core/ConfigurationWriterService.qml").read_text(encoding="utf-8")
        names = ("XDG_CONFIG_HOME", "XDG_STATE_HOME", "XDG_RUNTIME_DIR", "WAYLAND_DISPLAY", "SWAYSOCK")
        listing = r"\[\s*" + r",\s*".join(f'"{name}"' for name in names) + r"\s*\]"
        self.assertRegex(source, r"const environment = " + listing +
                                 r"\s*\.map\(name => \[name, Quickshell\.env\(name\)\]\)"
                                 r"\s*\.filter\(pair => pair\[1\]\)"
                                 r"\s*\.map\(pair => \"--setenv=\" \+ pair\[0\] \+ \"=\" \+ pair\[1\]\);")
        self.assertRegex(source, r"process\.command = \[[^\]]*\.\.\.environment, \"--\",")

    def test_themed_slider_declares_a_hand_cursor(self):
        source = (ROOT / "shell/ui/ThemedSlider.qml").read_text(encoding="utf-8")
        self.assertRegex(source, r"(?m)^Slider \{[\s\S]*?\n    HoverHandler \{[^}]*"
                                 r"\bcursorShape:\s*Qt\.PointingHandCursor\b")

    def test_interactive_ui_controls_declare_a_hand_cursor(self):
        for name in ("ThemedScrollBar", "ListRow", "IconButton"):
            source = (ROOT / f"shell/ui/{name}.qml").read_text(encoding="utf-8")
            with self.subTest(control=name):
                self.assertRegex(source, r"HoverHandler \{[^}]*\bcursorShape:\s*Qt\.PointingHandCursor\b")

    def test_unavailable_buttons_are_dimmed_by_the_button_itself(self):
        # #366: IconButton dims what is unavailable; no instance repeats the same opacity binding.
        redundant = re.compile(
            r"opacity:\s*interactive\s*(?:\|\|\s*highlighted\s*)?\?\s*1\s*:\s*(?:Core\.)?Theme\.disabledControlOpacity\b")
        own = strip_qml_comments((ROOT / "shell/ui/IconButton.qml").read_text(encoding="utf-8"))
        # The option already selected in a group stays full by itself: only groupChoice, checkable and
        # checked, never `highlighted` (a focused Confirm that cannot be used is highlighted and
        # must stay dim) and never checkable alone (a box or a switch dims when it cannot be used).
        # `usable` is `interactive && enabled` (#502): a disabled button dims like an unavailable one.
        self.assertRegex(own, r"readonly property bool usable:\s*interactive\s*&&\s*enabled\b")
        # dimmedByParent (#503) is for a parent that already dims its whole content.
        self.assertRegex(own, r"opacity:\s*dimmedByParent\s*\|\|\s*staticDisplay\s*\|\|\s*usable\s*\|\|"
                              r"\s*\(groupChoice\s*&&\s*checkable\s*&&\s*checked\)"
                              r"\s*\?\s*1\s*:\s*Theme\.disabledControlOpacity")
        for path in sorted((ROOT / "shell").rglob("*.qml")):
            source = strip_qml_comments(path.read_text(encoding="utf-8"))
            # ElevenQuickTile is a Button of its own, not an IconButton.
            if path.name in {"IconButton.qml", "ElevenQuickTile.qml"}:
                continue
            with self.subTest(path=str(path.relative_to(ROOT))):
                self.assertIsNone(redundant.search(source))

    def test_dimmed_by_parent_is_only_set_under_a_parent_that_dims(self):
        # #503: dimmedByParent keeps a button full, so it must follow the `enabled` of a parent that
        # dims itself on that same condition. That parent has to be the file's root object, which holds
        # every button in the file: its own id and opacity, not those of some other element.
        def root_properties(source):
            depth, kept = 0, []
            for char in re.sub(r'"(?:\\.|[^"\\\n])*"', '""', source):
                depth += (char == "{") - (char == "}")
                if depth == 1 and char != "}":
                    kept.append(char)
            return "".join(kept)

        for path in sorted((ROOT / "shell").rglob("*.qml")):
            source = strip_qml_comments(path.read_text(encoding="utf-8"))
            # The declaration's default is not a use.
            source = source.replace("property bool dimmedByParent: false", "")
            for value in re.findall(r"\bdimmedByParent:\s*([^\n;}]*)", source):
                with self.subTest(path=str(path.relative_to(ROOT)), value=value):
                    parent = re.fullmatch(r"!(\w+)\.enabled", value.strip())
                    self.assertIsNotNone(parent)
                    own = root_properties(source)
                    self.assertRegex(own, r"\bid:\s*" + parent.group(1) + r"\b")
                    self.assertRegex(own, r"\bopacity:\s*enabled\s*\?\s*1\s*:\s*Theme\.disabledControlOpacity\b")
                    # An inline component is instantiated elsewhere, outside the root that dims.
                    self.assertNotRegex(source, r"\bcomponent\s+\w+\s*:")

    def test_no_icon_button_sets_an_opacity_that_hides_that_it_is_unavailable(self):
        # #366: an instance's own opacity replaces the button's. One that repeats the dimming
        # (audio, battery), one that dims a single case (power) or one that stays full while the
        # button is not usable (bar layout chips) leaves a dead button looking alive.
        def property_value(block, name):
            found = re.search(r"(?:^|;)\s*" + name + r":([^\n;]*(?:\n\s+[?:|&][^\n;]*)*)", block, re.MULTILINE)
            return " ".join(found.group(1).split()) if found else None

        # What may keep an opacity of its own, and why.
        allowed = {
            # An absent workspace or a module that is not active is told apart by its muted ink, never
            # by a faded label (it would fall under 4.5:1); not usable yet dims through `interactive`.
            # Busy keeps `interactive` true to answer with the notice, so the button cannot dim it.
            "shell/ui/WifiJoinForm.qml": 1,
        }
        redundant = re.compile(r"^(.+?)\s*\?\s*1\s*:\s*(?:Core\.)?Theme\.disabledControlOpacity$")
        seen = {}
        for path in sorted((ROOT / "shell").rglob("*.qml")):
            name = str(path.relative_to(ROOT))
            for block in icon_buttons(strip_qml_comments(path.read_text(encoding="utf-8"))):
                opacity = property_value(block, "opacity")
                if opacity is None:
                    continue
                seen[name] = seen.get(name, 0) + 1
                interactive = property_value(block, "interactive")
                with self.subTest(path=name, opacity=opacity):
                    self.assertIn(name, allowed)
                    if interactive is not None and "||" not in interactive:
                        # Repeating a condition `interactive` already holds adds nothing.
                        found = redundant.match(opacity)
                        self.assertTrue(found is None or found.group(1) not in
                                        [part.strip() for part in interactive.split("&&")])
        self.assertEqual(seen, allowed)
        editor = strip_qml_comments((ROOT / "shell/modules/startmenu/BarLayoutEditor.qml").read_text(encoding="utf-8"))
        self.assertRegex(editor, r'interactive:\s*editor\.ready\b')
        self.assertRegex(editor, r'color:\s*hovered \|\| activeFocus \? Theme\.accent : Theme\.panelBackground')
        self.assertRegex(editor, r'contentColor:\s*hovered \|\| activeFocus \? Theme\.accentText\s*'
                                 r':\s*editor\.modules\?\.\[modelData\]\?\.status === "active"'
                                 r'\s*\?\s*Theme\.text\s*:\s*Theme\.muted')
        # The chip's fill is the accent under the pointer and the focus, so the focus ring is its own ink.
        self.assertRegex(editor, r'focusRing:\s*Theme\.accentText')
        # A bar control under the pointer or the focus sits on barHover, where only the foreground always keeps
        # 4.5:1: the state ink stays where it reads (barHoverInk) and, where it gives way, a line marks the state.
        button = strip_qml_comments((ROOT / "shell/ui/IconButton.qml").read_text(encoding="utf-8"))
        self.assertRegex(button, r'onBarHover:\s*compact && !accentFilled && !externalSurface'
                                 r' && \(hovered \|\| activeFocus\)')
        self.assertRegex(button, r'stateInk:\s*urgent \? Theme\.warning : contentColor')
        self.assertRegex(button, r':\s*button\.onBarHover \? Theme\.barHoverInk\(button\.stateInk\)\s*'
                                 r':\s*button\.stateInk')
        self.assertRegex(button, r'stateMarked:\s*onBarHover && !showWorkspaceMarker && stateShape !== ""'
                                 r'\s*&& !Theme\.barHoverFits\(stateInk\)\s*readonly')
        # The form comes from the kind the owner sets, never from comparing colors: single (warning and urgent, which
        # takes the warning ink), double (critical), dot (accent) and none otherwise. The offscreen probe in test_bar_modules_theme loads it
        # and checks what is drawn.
        self.assertRegex(button, r'property string stateKind:\s*""')
        self.assertRegex(button, r'stateShape:\s*urgent \? \(workspaceIndicator \? "double" : "single"\)\s*'
                                 r':\s*stateKind === "critical" \? "double"\s*'
                                 r':\s*stateKind === "warning" \? "single" : stateKind === "accent" \? "dot" : ""')
        self.assertNotIn("colorEqual", button)
        # The fixed accent that only identifies the start menu and the system menu is no state.
        for module in ("startmenu", "systemmenu"):
            widget = strip_qml_comments((ROOT / f"shell/modules/{module}/Widget.qml").read_text(encoding="utf-8"))
            self.assertNotIn("stateKind", widget)
        self.assertRegex(button, r'objectName: "stateMark"[^\n]*(?:\n[^\n]*)*?visible: button\.stateMarked')
        self.assertEqual(button.count("color: caption.color\n            visible: button.stateShape"), 2)
        self.assertRegex(button, r'border\.color:\s*focusRing')
        self.assertRegex(button, r'property color focusRing:\s*Theme\.accent')
        workspaces = strip_qml_comments((ROOT / "shell/modules/workspaces/Widget.qml").read_text(encoding="utf-8"))
        self.assertRegex(workspaces, r'contentColor:\s*inUse\s*\?\s*Theme\.barForeground\s*:\s*Theme\.muted')

    def test_selected_choices_declare_themselves_checked_so_they_stay_full(self):
        # #366: the option chosen is not usable only because it is the current one, and must not dim.
        groups = {
            "shell/core/FirewallView.qml": [r"id: policyButton\b", r"highlighted: view\.currentTab === index",
                r"highlighted: view\.firewall && view\.firewall\.zone === modelData",
                r"currentInterface\.zone === modelData\)", r"highlighted: view\.firewall\.ruleZone === modelData"],
            "shell/modules/network/Panel.qml": [r"highlighted: panel\.dnsMode === modelData\.mode",
                r"component TabButton: IconButton\b"],
            "shell/ui/Ipv4Form.qml": [r'highlighted: form\.method === "auto"', r'highlighted: form\.method === "manual"'],
            "shell/ui/SecurityPage.qml": [r"highlighted: root\.selectedSession === modelData"],
            "shell/modules/settings/Panel.qml": [r"highlighted: page\.current === minutes"],
            "shell/modules/battery/Panel.qml": [r"highlighted: profile\?\.active === true"],
            "shell/core/SelinuxContextsView.qml": [r"highlighted: view\.tab === modelData",
                r"highlighted: choices\.current === modelData\.value"],
        }
        for name, markers in groups.items():
            source = strip_qml_comments((ROOT / name).read_text(encoding="utf-8"))
            for marker in markers:
                with self.subTest(file=name, group=marker):
                    self.assertRegex(source, marker + r"(?:[^\n]*\n){0,10}?[^\n]*\bcheckable: true\n"
                                                     r"(?:[^\n]*\n){0,3}?[^\n]*\bchecked: highlighted\b\n"
                                                     r"[^\n]*\bgroupChoice: true\n")

    def test_group_choice_marks_the_options_of_a_group_and_never_a_box_or_a_switch(self):
        # #366: the exception that keeps the current option full is only for the options of a group.
        # The risk box, the new-rule switch, the advanced switch and the adaptive-sync box of a
        # screen (#214) and the scenes drop-down of the display panel (#214) are checkable alone and dim.
        alone = {"view.riskAcknowledged", "view.editorOpen", "view.advancedOpen", "entry.modelData.vrr === true",
                 "panel.scenesOpen"}
        found_alone = set()
        groups = 0
        for path in sorted((ROOT / "shell").rglob("*.qml")):
            # The installer's Toggle is a Controls button of its own, not an IconButton.
            if path.name in {"IconButton.qml", "installer.qml"}:
                continue
            lines = strip_qml_comments(path.read_text(encoding="utf-8")).splitlines()
            for number, line in enumerate(lines):
                if line.strip() != "checkable: true":
                    continue
                following = [part.strip() for part in lines[number + 1:number + 3]]
                with self.subTest(path=path.name, line=number + 1):
                    checked = following[0]
                    if checked in {"checked: highlighted", "checked: current"}:
                        self.assertEqual(following[1], "groupChoice: true")
                        groups += 1
                    else:
                        value = checked.removeprefix("checked: ")
                        self.assertIn(value, alone)
                        self.assertNotEqual(following[1], "groupChoice: true")
                        found_alone.add(value)
        self.assertGreater(groups, 20)
        self.assertEqual(found_alone, alone)

    def test_icon_buttons_never_set_accessible_checkable_or_checked_by_hand(self):
        # #370: an IconButton declares checkable, checked and groupChoice, and its own
        # Accessible.checkable/checked follow from them. A hand-set pair (the network tabs had it)
        # leaves the option out of the group's rules, so the current tab would dim when unavailable.
        seen = 0
        for path in sorted((ROOT / "shell").rglob("*.qml")):
            if path.name == "IconButton.qml":
                continue
            source = strip_qml_comments(path.read_text(encoding="utf-8"))
            for block in icon_buttons(source):
                seen += 1
                with self.subTest(path=str(path.relative_to(ROOT)), block=" ".join(block.split())[:60]):
                    self.assertNotRegex(block, r"\bAccessible\.(?:checkable|checked)\s*:")
        self.assertGreater(seen, 50)

    def test_risk_acknowledgement_shows_an_empty_or_ticked_box(self):
        source = strip_qml_comments((ROOT / "shell/core/FirewallView.qml").read_text(encoding="utf-8"))
        block = re.search(r"id: riskAcknowledge\b.*?\n            \}", source, re.DOTALL).group(0)
        self.assertRegex(block, r'icon:\s*Icons\.glyph\(view\.riskAcknowledged \? "checkbox-on" : "checkbox-off"\)')

    def test_thumbnails_use_the_shared_icon_slot_and_keep_the_glyph_fallback(self):
        source = (ROOT / "shell/ui/ListRow.qml").read_text(encoding="utf-8")
        self.assertIn("anchors.centerIn: leadingGlyph", source)
        self.assertIn("width: leadingGlyph.slotSize", source)
        self.assertIn("sourceSize.width: row.iconThumbnail ? 96", source)
        self.assertIn("sourceSize.height: row.iconThumbnail ? 96", source)
        self.assertIn("asynchronous: row.iconThumbnail", source)
        self.assertIn("cache: true", source)
        self.assertIn("row.iconThumbnail ? Image.PreserveAspectCrop", source)
        self.assertIn("radius: Theme.controlRadius", source)
        self.assertIn("maskSource: thumbnailMask", source)
        self.assertIn("visible: leadingImage.status !== Image.Ready", source)

    def test_web_icons_use_theme_ink_only_for_monochrome_images(self):
        ui = ROOT / "shell/ui"
        image = (ui / "IconImage.qml").read_text(encoding="utf-8")
        effect = (ui / "IconInk.qml").read_text(encoding="utf-8")
        self.assertIn("import QtQuick.Effects", effect)
        self.assertIn("MultiEffect {", effect)
        self.assertIn("colorization: 1", effect)
        self.assertIn("contrast: -1", effect)
        self.assertIn("brightness: 0.5", effect)
        self.assertIn('layer.enabled: tone === "dark" || tone === "light"', image)
        self.assertIn("layer.effect: IconInk", image)
        self.assertIn("colorizationColor: image.ink", image)
        for file, owner, ink in (("ListRow.qml", "row", "Theme.text"),
                                 ("IconButton.qml", "button", "caption.color")):
            source = (ui / file).read_text(encoding="utf-8")
            with self.subTest(file=file):
                self.assertIn("IconImage {", source)
                self.assertIn(f"tone: {owner}.iconTone", source)
                self.assertIn(f"ink: {ink}", source)
        row = (ui / "ListRow.qml").read_text(encoding="utf-8")
        self.assertIn("color: row.menuStyle ? Theme.text : Theme.muted", row)
        self.assertIn("monochrome: row.menuStyle", row)
        glyph = (ui / "IconGlyph.qml").read_text(encoding="utf-8")
        self.assertIn("layer.enabled: monochrome && !Icons.useNerd", glyph)
        self.assertIn("layer.effect: IconInk { colorizationColor: slot.color }", glyph)
        for path in ("modules/startmenu/Panel.qml", "core/PackageWindow.qml"):
            source = (ROOT / "shell" / path).read_text(encoding="utf-8")
            # One packaged image per icon: the theme only chooses the ink, not the file.
            self.assertRegex(source, r"WebIcon\.select\([^,;]+\)")
            self.assertIn("iconTone:", source)

    def test_bar_widgets_have_no_text_or_label_bindings(self):
        percent_widgets = {"battery", "cpu", "gpu", "memory"}
        for widget in sorted((ROOT / "shell/modules").glob("*/Widget*.qml")):
            if widget.parent.name in {"clock", "workspaces"}:
                continue
            source = widget.read_text(encoding="utf-8")
            with self.subTest(widget=widget.relative_to(ROOT)):
                if widget.parent.name in percent_widgets:
                    self.assertNotRegex(source, r"\b(?:Text|Label)\s*\{|\blabel\s*:")
                    bindings = re.findall(r"^\s*text\s*:\s*(.+)$", source, re.MULTILINE)
                    self.assertEqual(len(bindings), 1)
                    # The battery button stays without a battery, so there `available` is not its condition.
                    shown = "hasBattery" if widget.parent.name == "battery" else "available"
                    self.assertRegex(
                        bindings[0],
                        rf'^{shown} \? (?:Math\.round\()?monitor(?:\.snapshot)?\.percent\)? \+ "%" : ""$',
                    )
                else:
                    self.assertNotRegex(source, r"\b(?:Text|Label)\s*\{|\b(?:text|label)\s*:")

    def test_scrollable_views_attach_one_themed_vertical_scrollbar(self):
        panels = {
            "about": 1, "audio": 1, "battery": 0, "bluetooth": 1, "brightness": 0,
            "cpu": 1, "gpu": 1, "memory": 1, "network": 1, "nightlight": 0,
            "power": 1, "quicksettings": 1, "settings": 3, "startmenu": 1, "temperature": 1,
            "tray": 1,
        }
        sources = {f"modules/{panel}/Panel.qml": count for panel, count in panels.items()}
        sources["core/SpeedTestWindow.qml"] = 1
        sources["modules/clock/ElevenNotifications.qml"] = 1
        sources["modules/settings/SwayPage.qml"] = 1
        views_pattern = re.compile(r"^([ ]*)(?:Flickable|ListView)\s*\{\n(.*?)^\1\}", re.MULTILINE | re.DOTALL)
        for path, expected_count in sources.items():
            with self.subTest(path=path):
                source = (ROOT / "shell" / path).read_text(encoding="utf-8")
                views = views_pattern.findall(source)
                self.assertEqual(len(views), expected_count)
                for indent, view in views:
                    attachment = rf"^{indent}    (?:\w+\.)?ScrollBar\.vertical:\s*(\w+(?:\.\w+)?)\s*\{{"
                    self.assertEqual(re.findall(attachment, view, re.MULTILINE), ["ThemedScrollBar"])
                    self.assertLessEqual(len(re.findall(rf"^{indent}    WheelHandler\s*\{{", view, re.MULTILINE)), 1)

    def test_themed_scrollbar_is_registered(self):
        ui = ROOT / "shell/ui"
        self.assertTrue((ui / "ThemedScrollBar.qml").is_file())
        self.assertIn("ThemedScrollBar 1.0 ThemedScrollBar.qml", (ui / "qmldir").read_text().splitlines())

    def test_tooltip_width_measures_the_longest_line_with_a_plain_text_probe(self):
        source = (ROOT / "shell/ui/PlainToolTip.qml").read_text(encoding="utf-8")
        self.assertNotIn("TextMetrics", source)
        self.assertRegex(source, r"Text \{\s+id: probe\s+visible: false\s+text: tooltip\.description"
                                 r"\s+textFormat: Text\.PlainText\s+wrapMode: Text\.NoWrap")
        self.assertIn("contentWidth: Math.min(probe.implicitWidth, maximumTextWidth)", source)
        self.assertIn("wrapMode: Text.WrapAtWordBoundaryOrAnywhere", source)
        self.assertNotIn("contentItem.implicitWidth", source)

    def test_real_bar_window_binds_the_flat_background_and_islands(self):
        shell = (ROOT / "shell/shell.qml").read_text(encoding="utf-8")
        bar = shell[shell.index("id: bar\n"):shell.index("id: leftSection\n")]
        self.assertRegex(bar, r"outerMargin: Theme\.flatBar \? 0 : options\.margin\b")
        self.assertRegex(bar, r"surfaceFormat\.opaque: false\s+color: Theme\.clear\b")
        self.assertRegex(bar, r"id: flatBackground\s+anchors\.fill: parent\s+visible: Theme\.flatBar"
                              r"\s+color: Theme\.barBackground\b")
        self.assertNotIn("flatAccent", bar)
        section = shell[shell.index("component Section: Item {"):]
        self.assertRegex(section, r"spacing: Theme\.flatBar \? 0 : Theme\.barPadding\b")
        self.assertRegex(section, r"color: Theme\.flatBar \? Theme\.clear : Theme\.barBackground"
                                  r"\s+border\.width: Theme\.barBorderWidth\b")


@unittest.skipUnless(QS, "quickshell requerido para probar bindings y layout QML")
class ShellUiTests(unittest.TestCase):
    def test_shortcut_rows_group_super_and_show_translated_actions(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            shell = root / "shell"
            about = shell / "modules" / "about"
            about.mkdir(parents=True)
            for name in ("core", "ui"):
                (shell / name).symlink_to(ROOT / "shell" / name, target_is_directory=True)
            (root / "i18n").symlink_to(ROOT / "i18n", target_is_directory=True)
            (about / "Panel.qml").symlink_to(ROOT / "shell/modules/about/Panel.qml")
            (root / "swayshell").mkdir()
            (root / "swayshell/keybindings.conf").touch()
            config = (
                "bindsym --release Super_L exec --no-startup-id ~/.local/bin/swayshell-keys startmenu\n"
                "bindsym --release Super_R exec --no-startup-id ~/.local/bin/swayshell-keys startmenu\n"
                "bindsym Mod4+e exec --no-startup-id ~/.local/bin/swayshell-keys files\n"
                "bindsym Control+Shift+Escape exec --no-startup-id ~/.local/bin/swayshellctl task-manager\n"
                "set $custom custom-tool\n"
                "bindsym F6 exec $custom"
            )
            payload = json.dumps({"managed": True, "config": config})
            (about / "read_sway_config.py").write_text(f"print({payload!r})\n", encoding="utf-8")
            (shell / "shell.qml").write_text('''
import QtQuick
import Quickshell
import qs.core
import "modules/about" as About

ShellRoot {
    About.Panel {
        id: panel
        settings: ({})
        services: ({})
        screen: null
        width: 680
        height: 480
        Component.onCompleted: view = "shortcuts"
    }
    Timer {
        interval: 40
        repeat: true
        running: true
        property int ticks: 0
        property var spanish: null

        function detail(item) {
            if (item.objectName === "shortcutCommand" && item.visible) return [item.text];
            let texts = [];
            for (let index = 0; index < item.children.length; ++index)
                texts = texts.concat(detail(item.children[index]));
            return texts;
        }

        onTriggered: {
            const rows = panel.buttons.filter(item => item.objectName === "shortcutRow");
            if (rows.length === 0 && ++ticks < 100) return;
            const state = rows.map(item => [item.comboLabel, item.actionLabel, detail(item)]);
            if (spanish === null) {
                spanish = state;
                I18n.language = "en";
                return;
            }
            console.info("SHORTCUT_ROWS " + JSON.stringify([spanish, state]));
            Qt.quit();
        }
    }
}
''', encoding="utf-8")
            env = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QPA_PLATFORMTHEME": "generic",
                   "XDG_RUNTIME_DIR": str(root), "XDG_CONFIG_HOME": str(root), "XDG_CACHE_HOME": str(root)}
            env.pop("WAYLAND_DISPLAY", None)
            try:
                result = run_in_group(
                    [QS, "-p", str(shell / "shell.qml"), "--no-color"], env=env,
                    timeout=10,
                )
            except subprocess.TimeoutExpired as error:
                self.fail(error.stderr[-2500:])
            output = result.stdout + result.stderr
            self.assertEqual(result.returncode, 0, output)
            match = re.search(r"SHORTCUT_ROWS (\[.*\])", output)
            self.assertIsNotNone(match, output)
            self.assertEqual(json.loads(match.group(1)), [
                [
                    ["Super (sola)", "Abrir menú de inicio", ["Pulsa y suelta la tecla Super"]],
                    ["Super + E", "Abrir archivos", []],
                    ["Ctrl + Shift + Escape", "Administrador de tareas", []],
                    ["F6", "", ["exec $custom"]],
                ],
                [
                    ["Super (alone)", "Open start menu", ["Press and release the Super key"]],
                    ["Super + E", "Open files", []],
                    ["Ctrl + Shift + Escape", "Task Manager", []],
                    ["F6", "", ["exec $custom"]],
                ],
            ], output)

    def test_workspace_host_drives_bar_window_visibility_without_binding_loops(self):
        source = (ROOT / "shell/shell.qml").read_text(encoding="utf-8")
        visibility = source[source.index("            readonly property int wantedCount:"):
                            source.index("            anchors {\n                top: bar.vertical")]
        visibility = visibility.replace("            screen: modelData\n", "")
        sections = source[source.index("            Section {"):source.index("            BarDrag {")]
        sections = sections.replace("dragController: barDrag", "dragController: null")
        section = source[source.index("    component Section: Item {"):]
        probe = '''
            Timer {
                interval: 25
                running: true
                repeat: true
                property var states: []
                property int ticks: 0

                function setWorkspaces(enabled) {
                    const layout = Resolved.emptyLayout();
                    const modules = {};
                    if (enabled) {
                        layout.left = [["workspaces"]];
                        modules.workspaces = {id: "workspaces", name: "Workspaces",
                            widget: Qt.resolvedUrl("modules/workspaces/Widget.qml"),
                            panel: "", settings: {count: 3}};
                    }
                    root.runtime = Object.assign({}, root.runtime, {layout: layout, modules: modules});
                }

                onTriggered: {
                    const hosts = leftSection.hosts(false);
                    if (++ticks > 160) {
                        console.log("Window state " + JSON.stringify({visible: bar.visible, wanted: bar.wantedCount,
                            hosts: hosts.map(host => [host.wanted, host.failed, host.implicitWidth,
                                host.widget?.available, host.widget?.workspaceButtons.length])}));
                        console.log("RESULT " + JSON.stringify(states));
                        Qt.quit();
                        return;
                    }
                    const expected = [false, true, true, false, true][states.length];
                    if (bar.visible !== expected || leftSection.wanted !== expected
                            || hosts.length !== Number(expected))
                        return;
                    if (expected && (!hosts[0].widget || !hosts[0].widget.available
                            || !hosts[0].wanted || !hosts[0].visible || hosts[0].implicitWidth <= 0))
                        return;
                    if (expected && bar.vertical && hosts[0].height <= bar.width)
                        return;
                    states.push(bar.visible);
                    if (states.length === 5) {
                        console.log("RESULT " + JSON.stringify(states));
                        Qt.quit();
                    } else if (states.length === 2) {
                        bar.vertical = true;
                    } else {
                        setWorkspaces(!expected);
                    }
                }
            }
'''
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name in ("core", "ui", "modules"):
                (root / name).symlink_to(ROOT / "shell" / name, target_is_directory=True)
            # PanelWindow requires a compositor. Qt Quick's offscreen Window
            # still propagates effective visibility through the real delegates.
            fixture = '''
pragma ComponentBehavior: Bound
import QtQuick
import Quickshell
import qs.core
import "core/Resolved.js" as Resolved
import "core/DragModel.js" as DragModel
ShellRoot {
    id: root
    property var runtime: ({layout: Resolved.emptyLayout(), modules: {}})
    property var services: ({workspaces: {values: []}})
    signal panelRequested(string moduleId, string output)
    Window {
        id: bar
        property var modelData: ({name: "TEST"})
        property bool vertical: false
        readonly property real length: vertical ? height : width
        width: vertical ? 26 : 1000
        height: vertical ? 1000 : 26
''' + visibility + sections + probe + "    }\n" + section
            (root / "shell.qml").write_text(fixture, encoding="utf-8")
            env = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QPA_PLATFORMTHEME": "generic",
                   "QT_QUICK_BACKEND": "software", "XDG_RUNTIME_DIR": directory,
                   "XDG_CACHE_HOME": directory, "XDG_CONFIG_HOME": directory, "XDG_STATE_HOME": directory}
            result = run_in_group(
                [QS, "-p", str(root / "shell.qml"), "--no-color"], env=env,
                timeout=15,
            )
            output = result.stdout + result.stderr
            self.assertEqual(result.returncode, 0, output)
            for error in ("ReferenceError", "TypeError", "Binding loop"):
                self.assertNotIn(error, output)
            payload = next((line.split("RESULT ", 1)[1] for line in output.splitlines() if "RESULT " in line), "[]")
            self.assertEqual(json.loads(payload), [False, True, True, False, True], output)

    def test_a_requested_panel_opens_without_a_visible_button(self):
        source = (ROOT / "shell/shell.qml").read_text(encoding="utf-8")
        visibility = source[source.index("            readonly property int wantedCount:"):
                            source.index("            anchors {\n                top: bar.vertical")]
        visibility = visibility.replace("            screen: modelData\n", "")
        sections = source[source.index("            Section {"):source.index("            BarDrag {")]
        sections = sections.replace("dragController: barDrag", "dragController: null")
        section = source[source.index("    component Section: Item {"):]
        probe = '''
            Timer {
                interval: 25
                running: true
                repeat: true
                property int ticks: 0

                function request(moduleId, output) {
                    panelHost.calls = [];
                    root.panelRequested(moduleId, output);
                    return panelHost.calls;
                }

                onTriggered: {
                    const hosts = leftSection.hosts(false);
                    const failing = rightSection.hosts(false);
                    const ready = hosts.length === 2 && hosts.every(host => host.eligible)
                        && hosts[0].visible && !hosts[1].visible
                        && failing.length === 1 && failing[0].failed && failing[0].visible;
                    if (!ready && ++ticks < 160)
                        return;
                    console.log("RESULT " + JSON.stringify([ready, request("display", "TEST"),
                        request("alpha", "TEST"), request("absent", "TEST"), request("nopanel", "TEST"),
                        request("display", "OTHER"), request("broken", "TEST")]));
                    Qt.quit();
                }
            }
'''
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name in ("core", "ui", "modules"):
                (root / name).symlink_to(ROOT / "shell" / name, target_is_directory=True)
            (root / "Fake.qml").write_text('import qs.core\nBarModule { icon: "*"; implicitWidth: 100 }\n',
                                           encoding="utf-8")
            fixture = '''
pragma ComponentBehavior: Bound
import QtQuick
import Quickshell
import qs.core
import "core/Resolved.js" as Resolved
import "core/DragModel.js" as DragModel
ShellRoot {
    id: root
    function entry(id, panel) {
        return {id: id, name: id, settings: {}, panel: panel,
                widget: String(Qt.resolvedUrl("Fake.qml"))};
    }
    property var runtime: {
        const layout = Resolved.emptyLayout();
        layout.left = [["alpha"], ["display"]];
        layout.right = [["broken"]];
        const broken = entry("broken", "panel");
        broken.widget = String(Qt.resolvedUrl("Missing.qml"));
        return {layout: layout, modules: {alpha: entry("alpha", "panel"), display: entry("display", "panel"),
                                          absent: entry("absent", "panel"), nopanel: entry("nopanel", ""),
                                          broken: broken}};
    }
    property var services: ({})
    signal panelRequested(string moduleId, string output)
    QtObject {
        id: panelHost
        property var calls: []
        function toggle(module, screen, along, edge, position) { calls = calls.concat([module.id]); }
    }
    Window {
        id: bar
        property var modelData: ({name: "TEST", width: 300, height: 600})
        property string position: "top"
        property int outerMargin: 0
        property bool vertical: false
        readonly property real length: vertical ? height : width
        width: 300
        height: 26
''' + visibility + sections + probe + "    }\n" + section
            (root / "shell.qml").write_text(fixture, encoding="utf-8")
            env = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QPA_PLATFORMTHEME": "generic",
                   "QT_QUICK_BACKEND": "software", "XDG_RUNTIME_DIR": directory,
                   "XDG_CACHE_HOME": directory, "XDG_CONFIG_HOME": directory, "XDG_STATE_HOME": directory}
            result = run_in_group(
                [QS, "-p", str(root / "shell.qml"), "--no-color"], env=env,
                timeout=15,
            )
            output = result.stdout + result.stderr
            self.assertEqual(result.returncode, 0, output)
            for error in ("ReferenceError", "TypeError", "Binding loop"):
                self.assertNotIn(error, output)
            payload = next((line.split("RESULT ", 1)[1] for line in output.splitlines() if "RESULT " in line), "[]")
            self.assertEqual(json.loads(payload),
                             [True, ["display"], ["alpha"], ["absent"], [], [], ["broken"]], output)

    def test_switching_the_bar_look_styles_existing_controls(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "shell"
            root.mkdir()
            (root.parent / "themes").symlink_to(ROOT / "themes", target_is_directory=True)
            for name in ("core", "ui", "modules"):
                (root / name).symlink_to(ROOT / "shell" / name, target_is_directory=True)
            (root / "shell.qml").write_text('''
import QtQuick
import Quickshell
import qs.core
import qs.ui
ShellRoot {
    IconButton { id: status; compact: true; icon: "E" }
    IconButton { id: clock; compact: true; label: "13:45"; interactive: false }
    IconButton { id: workspace; compact: true; label: "1"; workspaceIndicator: true; highlighted: true }
    IconButton { id: inactive; compact: true; label: "2"; workspaceIndicator: true }
    IconButton { id: urgent; compact: true; label: "3"; workspaceIndicator: true; highlighted: true; urgent: true }
    IconButton { id: custom; compact: true; icon: "E"; label: "4"; contentColor: "#f12345" }
    IconButton { id: panel; label: "Panel"; highlighted: true }

    function part(button, name) {
        for (const child of button.children[1].children) {
            if (child.objectName === name)
                return child;
            // The label sits in a column with the optional second line.
            for (const line of child.children) {
                if (line.objectName === name)
                    return line;
            }
        }
        return null;
    }

    function snapshot() {
        const marker = workspace.children[0];
        const caption = part(inactive, "caption");
        const urgentCaption = part(urgent, "caption");
        return {flat: Theme.flatBar, bar: Theme.barBackground.a, status: status.width,
            barColor: Theme.barBackground.toString(), barLimit: Theme.barContrastLimit,
            barContrast: (Theme.luminance(Theme.barBackground) + 0.05) / (Theme.luminance(Theme.barForeground) + 0.05),
            clock: clock.color.a, font: Theme.barFontFamily,
            mark: [marker.visible, marker.width, marker.height, marker.color.toString()],
            inactive: caption.opacity, panel: [panel.color.toString(), panel.height, Theme.panelBackground.toString()],
            defaultInk: caption.color.toString(),
            urgentInk: urgentCaption.color.toString(),
            urgentMarker: urgent.children[0].visible,
            urgentOpacity: urgentCaption.opacity,
            customInk: part(custom, "glyph").color.toString()};
    }
    Timer {
        interval: 100; running: true
        onTriggered: {
            Theme.palette = {base: "#112233", accent: "#445566", warning: "#faaa11"};
            const swayLook = snapshot();
            Theme.barLook = "catppuccin";
            const catppuccin = snapshot();
            Theme.panelMode = "light";
            Theme.accentChoice = "#123456";
            const light = snapshot();
            Theme.barLook = "swayshell";
            Theme.barOpacity = 0;
            Theme.barColor = "#00000000";
            const lightSwayLook = snapshot();
            Theme.background = {mode: "transparent", color: "auto"};
            const lightFlat = snapshot();
            Theme.barStyle = "gotas";
            Theme.background = {mode: "glass", color: "auto"};
            const lightGotas = snapshot();
            Theme.background = {mode: "transparent", color: "black"};
            console.log("RESULT " + JSON.stringify([swayLook, catppuccin, light, lightSwayLook, lightFlat, lightGotas, snapshot()]));
            Qt.quit();
        }
    }
}
''', encoding="utf-8")
            env = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QPA_PLATFORMTHEME": "generic",
                   "QT_QUICK_BACKEND": "software", "XDG_RUNTIME_DIR": directory,
                   "XDG_CACHE_HOME": directory, "XDG_CONFIG_HOME": directory}
            env.pop("WAYLAND_DISPLAY", None)
            result = run_in_group(
                [QS, "-p", str(root / "shell.qml"), "--no-color"], env=env,
                timeout=15,
            )
            output = result.stdout + result.stderr
            self.assertEqual(result.returncode, 0, output)
            self.assertNotIn("WARN", output)
            payload = next(line.split("RESULT ", 1)[1] for line in output.splitlines() if "RESULT " in line)
            sway_look, catppuccin, light, light_sway_look, light_flat, light_gotas, light_black = json.loads(payload)
            self.assertTrue(sway_look["flat"])
            self.assertEqual((sway_look["bar"], sway_look["status"], sway_look["clock"]), (0, 21, 0))
            self.assertEqual(sway_look["font"], "JetBrainsMono Nerd Font")
            # The accent square holds the number of the current workspace.
            self.assertEqual(sway_look["mark"], [True, 19, 19, "#445566"])
            # An inactive workspace label is never faded: a faded ink would fall under the 4.5:1 of the bar.
            self.assertEqual(sway_look["inactive"], 1)
            self.assertEqual(sway_look["defaultInk"], catppuccin["defaultInk"])
            self.assertEqual(sway_look["urgentInk"], "#faaa11")
            self.assertFalse(sway_look["urgentMarker"])
            self.assertEqual(sway_look["urgentOpacity"], 1)
            self.assertEqual(sway_look["customInk"], "#f12345")
            self.assertFalse(catppuccin["flat"])
            self.assertEqual(catppuccin["bar"], 1)
            self.assertFalse(catppuccin["mark"][0])
            self.assertEqual(catppuccin["inactive"], 1)
            self.assertEqual(sway_look["panel"], ["#445566", 28, "#112233"])
            self.assertEqual(catppuccin["panel"], ["#445566", 28, "#112233"])
            self.assertEqual(light["panel"], ["#123456", 28, "#f8fafc"])
            self.assertNotEqual(light["defaultInk"], catppuccin["defaultInk"])
            self.assertEqual(light["font"], "JetBrainsMono Nerd Font")
            self.assertTrue(light_sway_look["flat"])
            self.assertEqual((light_sway_look["bar"], light_sway_look["barColor"]), (1, light["barColor"]))
            self.assertGreaterEqual(light_sway_look["barContrast"], 4.5)
            self.assertTrue(light_flat["flat"])
            self.assertFalse(light_gotas["flat"])
            # The asked level (70 % transparent, 40 % glass) is cut to the contrast limit of the bar. Qt writes a
            # fully opaque color as #rrggbb and any other as #aarrggbb.
            def bar_color(state, asked, rgb):
                opaque = 100 - min(asked, state["barLimit"])
                alpha = (opaque * 255 * 2 + 100) // 200
                return f"#{rgb}" if alpha == 255 else f"#{alpha:02x}{rgb}"

            self.assertEqual(light_flat["barColor"], bar_color(light_flat, 70, "f8fafc"))
            self.assertEqual(light_gotas["barColor"], bar_color(light_gotas, 40, "f8fafc"))
            self.assertEqual((light_black["barColor"], light_black["defaultInk"]),
                             (bar_color(light_black, 70, "000000"), "#ffffff"))

    def test_unavailable_buttons_look_unavailable_but_labels_do_not(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "shell"
            root.mkdir()
            (root.parent / "themes").symlink_to(ROOT / "themes", target_is_directory=True)
            for name in ("core", "ui", "modules"):
                (root / name).symlink_to(ROOT / "shell" / name, target_is_directory=True)
            (root / "shell.qml").write_text('''
import QtQuick
import Quickshell
import qs.core
import qs.ui
ShellRoot {
    IconButton { id: ready; label: "Ready" }
    IconButton { id: waiting; label: "Waiting"; interactive: false }
    IconButton { id: info; label: "13:45"; interactive: false; staticDisplay: true }
    IconButton { id: chosen; label: "Chosen"; interactive: false; opacity: 1 }
    IconButton { id: picked; label: "Picked"; interactive: false; checkable: true; checked: true; groupChoice: true; highlighted: true }
    IconButton { id: other; label: "Other"; interactive: false; checkable: true; checked: false; groupChoice: true }
    IconButton { id: box; label: "Risk"; interactive: false; checkable: true; checked: true; highlighted: true }
    IconButton { id: marked; label: "Marked"; interactive: false; checked: true; groupChoice: true }
    IconButton { id: focused; label: "Confirm"; interactive: false; highlighted: true }
    Timer {
        interval: 100; running: true
        onTriggered: {
            const first = [ready.opacity, waiting.opacity, info.opacity, chosen.opacity,
                picked.opacity, other.opacity, focused.opacity, box.opacity, marked.opacity];
            waiting.interactive = true;
            ready.interactive = false;
            picked.checked = false;
            other.checked = true;
            console.log("RESULT " + JSON.stringify([first, Theme.disabledControlOpacity, waiting.opacity, ready.opacity,
                picked.opacity, other.opacity]));
            Qt.quit();
        }
    }
}
''', encoding="utf-8")
            env = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QPA_PLATFORMTHEME": "generic",
                   "QT_QUICK_BACKEND": "software", "XDG_RUNTIME_DIR": directory,
                   "XDG_CACHE_HOME": directory, "XDG_CONFIG_HOME": directory}
            env.pop("WAYLAND_DISPLAY", None)
            result = run_in_group(
                [QS, "-p", str(root / "shell.qml"), "--no-color"], env=env,
                timeout=15,
            )
            output = result.stdout + result.stderr
            self.assertEqual(result.returncode, 0, output)
            self.assertNotIn("WARN", output)
            payload = next(line.split("RESULT ", 1)[1] for line in output.splitlines() if "RESULT " in line)
            first, dimmed, now_ready, now_waiting, now_picked, now_other = json.loads(payload)
            # Ready, unavailable, a label, an instance of its own, then the selected choice (full only
            # for being selected in a group), another choice, a highlighted button that is only
            # focused, a ticked box (checkable alone, so it dims) and a group option not checkable.
            self.assertEqual(first, [1, dimmed, 1, 1, 1, dimmed, dimmed, dimmed, dimmed])
            self.assertLess(dimmed, 1)
            self.assertEqual((now_ready, now_waiting), (1, dimmed))
            self.assertEqual((now_picked, now_other), (dimmed, 1))

    def test_disabled_buttons_look_and_read_as_unavailable(self):
        # #502: `enabled: false` (its own or inherited) is told like `interactive: false`: dimmed and
        # announced as unavailable, except a label (staticDisplay) and the current option of a group,
        # which stay full. Both stay as they were once the button can be used again.
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "shell"
            root.mkdir()
            (root.parent / "themes").symlink_to(ROOT / "themes", target_is_directory=True)
            (root.parent / "i18n").symlink_to(ROOT / "i18n", target_is_directory=True)
            for name in ("core", "ui", "modules"):
                (root / name).symlink_to(ROOT / "shell" / name, target_is_directory=True)
            (root / "shell.qml").write_text('''
import QtQuick
import Quickshell
import qs.core
import qs.ui
ShellRoot {
    IconButton { id: ready; label: "Ready" }
    IconButton { id: off; label: "Off"; enabled: false }
    IconButton { id: info; label: "13:45"; enabled: false; staticDisplay: true }
    IconButton { id: picked; label: "Picked"; enabled: false; checkable: true; checked: true; groupChoice: true; highlighted: true }
    IconButton { id: other; label: "Other"; enabled: false; checkable: true; checked: false; groupChoice: true }
    IconButton { id: box; label: "Risk"; enabled: false; checkable: true; checked: true; highlighted: true }
    IconButton { id: again; label: "Again"; enabled: false }
    Item {
        enabled: false
        IconButton { id: inherited; label: "Inherited" }
    }
    Timer {
        interval: 100; running: true
        onTriggered: {
            const all = [ready, off, info, picked, other, box, inherited];
            const first = [all.map(item => item.opacity), all.map(item => item.Accessible.description)];
            again.enabled = true;
            console.log("RESULT " + JSON.stringify([first, Theme.disabledControlOpacity,
                I18n.t("ui.control_unavailable"), again.opacity, again.Accessible.description]));
            Qt.quit();
        }
    }
}
''', encoding="utf-8")
            env = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QPA_PLATFORMTHEME": "generic",
                   "QT_QUICK_BACKEND": "software", "XDG_RUNTIME_DIR": directory,
                   "XDG_CACHE_HOME": directory, "XDG_CONFIG_HOME": directory}
            env.pop("WAYLAND_DISPLAY", None)
            result = run_in_group(
                [QS, "-p", str(root / "shell.qml"), "--no-color"], env=env,
                timeout=15,
            )
            output = result.stdout + result.stderr
            self.assertEqual(result.returncode, 0, output)
            self.assertNotIn("WARN", output)
            payload = next(line.split("RESULT ", 1)[1] for line in output.splitlines() if "RESULT " in line)
            (opacities, notes), dimmed, note, again_opacity, again_note = json.loads(payload)
            self.assertLess(dimmed, 1)
            self.assertNotIn(note, ("", "ui.control_unavailable"))
            # Ready, disabled, a label, the current option of a group (full for being the current one),
            # another option, a ticked box (checkable alone, so it dims) and one disabled by its parent.
            self.assertEqual(opacities, [1, dimmed, 1, 1, dimmed, dimmed, dimmed])
            self.assertEqual(notes, ["", note, "", note, note, note, note])
            self.assertEqual((again_opacity, again_note), (1, ""))

    def test_ipv4_form_buttons_are_dimmed_once(self):
        # #503: a disabled form dims as a whole and its buttons do not dim again; with the form
        # enabled, a button that cannot be used dims by itself. Either way the effective opacity is
        # that of any disabled button and of the rest of the form, and it still reads as unavailable.
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "shell"
            root.mkdir()
            (root.parent / "themes").symlink_to(ROOT / "themes", target_is_directory=True)
            (root.parent / "i18n").symlink_to(ROOT / "i18n", target_is_directory=True)
            for name in ("core", "ui", "modules"):
                (root / name).symlink_to(ROOT / "shell" / name, target_is_directory=True)
            (root / "shell.qml").write_text('''
import QtQuick
import Quickshell
import qs.core
import qs.ui
ShellRoot {
    QtObject {
        id: service
        property bool available: true
        property bool busy: false
        property var pendingIpv4: ({uuid: "pending"})
        signal ipv4Saved(string uuid)
        property var ipv4Profiles: ({
            pending: {method: "auto", address: "", gateway: "", dns: ""},
            loaded: {method: "auto", address: "", gateway: "", dns: ""}
        })
        function ipv4Ready() { return true }
        function needsIpv4() { return false }
        function readIpv4() {}
        function applyIpv4() {}
    }
    Item {
        IconButton { id: alone; label: "Alone"; enabled: false }
        Ipv4Form { id: empty; network: service; uuid: "" }
        Ipv4Form { id: pending; network: service; uuid: "pending" }
        Ipv4Form { id: loading; network: service; uuid: "unread" }
        Ipv4Form { id: loaded; network: service; uuid: "loaded" }
    }
    function effective(item) {
        let value = 1;
        for (let node = item; node; node = node.parent)
            value *= node.opacity;
        return value;
    }
    function describe(form) {
        const fields = form.children[0];
        const buttons = [fields.children[1].children[0], fields.children[1].children[1], fields.children[4]];
        return {
            form: effective(form), field: effective(fields.children[2].children[1]),
            applyShown: buttons[2].visible,
            buttons: buttons.map(button => effective(button)),
            notes: buttons.map(button => button.Accessible.description)
        };
    }
    Timer {
        interval: 100; running: true
        onTriggered: {
            // Only a form with a profile read can hold a choice: an edited, not yet applied one.
            for (const form of [pending, loaded]) {
                form.draftMethod = "manual";
                form.addressEdited = true;
            }
            console.log("RESULT " + JSON.stringify([effective(alone), Theme.disabledControlOpacity,
                I18n.t("ui.control_unavailable"),
                [describe(empty), describe(pending), describe(loading), describe(loaded)]]));
            Qt.quit();
        }
    }
}
''', encoding="utf-8")
            env = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QPA_PLATFORMTHEME": "generic",
                   "QT_QUICK_BACKEND": "software", "XDG_RUNTIME_DIR": directory,
                   "XDG_CACHE_HOME": directory, "XDG_CONFIG_HOME": directory}
            env.pop("WAYLAND_DISPLAY", None)
            result = run_in_group(
                [QS, "-p", str(root / "shell.qml"), "--no-color"], env=env,
                timeout=15,
            )
            output = result.stdout + result.stderr
            self.assertEqual(result.returncode, 0, output)
            self.assertNotIn("WARN", output)
            payload = next(line.split("RESULT ", 1)[1] for line in output.splitlines() if "RESULT " in line)
            alone, dimmed, note, forms = json.loads(payload)
            empty, pending, loading, loaded = forms
            self.assertLess(dimmed, 1)
            self.assertEqual(alone, dimmed)
            # No profile uuid or an apply in progress: the whole form dims once, buttons included.
            for state in (empty, pending):
                self.assertEqual(state["form"], dimmed)
                self.assertEqual(state["field"], dimmed)
                self.assertEqual(state["buttons"], [dimmed] * 3)
                self.assertEqual(state["notes"], [note] * 3)
            self.assertTrue(pending["applyShown"])
            # Profile not read yet: the form is full and both methods, none chosen, dim by themselves.
            self.assertEqual((loading["form"], loading["field"]), (1, 1))
            self.assertEqual(loading["buttons"][:2], [dimmed] * 2)
            self.assertEqual(loading["notes"][:2], [note] * 2)
            # Profile read and edited: the methods and the shown apply button are usable.
            self.assertTrue(loaded["applyShown"])
            self.assertEqual((loaded["form"], loaded["field"], loaded["buttons"]), (1, 1, [1, 1, 1]))
            self.assertEqual(loaded["notes"], [""] * 3)

    def test_power_panel_requires_deliberate_confirmation(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "shell"
            root.mkdir()
            (root.parent / "i18n").symlink_to(ROOT / "i18n", target_is_directory=True)
            for name in ("core", "modules", "ui"):
                (root / name).symlink_to(ROOT / "shell" / name, target_is_directory=True)
            # Keep the real arming, timing and expiry logic while recording commands in memory.
            service = (ROOT / "shell/core/PowerService.qml").read_text(encoding="utf-8")
            service = service.replace('"HardwareModel.js"', '"core/HardwareModel.js"')
            service = service.replace("LocalRunner {", "ProbeRunner {")
            # Hibernating locks first (#406): the session is already locked here, so it goes straight on.
            self.assertIn("property var lockScreen: null", service)
            service = service.replace("property var lockScreen: null", "property var lockScreen: lockedScreen")
            (root / "ProbePower.qml").write_text(service[:service.rindex("}")] + '''
    QtObject {
        id: lockedScreen
        readonly property bool secure: true
        function lock() { throw new Error("the session was already locked"); }
    }
    property var executions: []
    property string hibernateReply: 's "na"'
    component ProbeRunner: Item {
        required property string executable
        readonly property bool exists: true
        readonly property bool busy: false
        readonly property bool checked: true
        signal finished(int code, string data)
        function check() {}
        function run(args) {
            if (args[5] === "CanHibernate")
                finished(0, service.hibernateReply);
            else
                service.executions.push(args[5] || args[0]);
            return true;
        }
    }
}
''', encoding="utf-8")
            (root / "shell.qml").write_text('''
import QtQuick
import QtTest
import Quickshell
import qs.core
import "modules/power" as Power

ShellRoot {
    ProbePower { id: power }
    Window {
        visible: true
        width: 360
        height: 320
        TestEvent { id: keys }
        Power.Panel {
            id: panel
            anchors.fill: parent
            settings: ({})
            screen: null
            services: ({power: power})
        }
    }

    function find(item, label) {
        if (item.label === label)
            return item;
        return item.children.map(child => find(child, label)).find(Boolean);
    }

    function require(condition, message) {
        if (!condition)
            throw new Error(message);
    }

    Timer {
        interval: 30
        running: true
        repeat: true
        property int phase: -1
        property double armedAt: 0

        onTriggered: {
            try {
                check();
            } catch (error) {
                console.error("POWER_FAILED", phase, error);
                Qt.exit(1);
            }
        }

        function check() {
            const original = find(panel, I18n.t("power.hibernate"));
            if (phase === -1) {
                require(!original, "unavailable hibernation has a row");
                power.hibernateReply = 's "yes"';
                power.refreshHibernate();
                phase++;
                return;
            }
            if (!original)
                return;
            const clickX = original.width / 2;
            const clickY = original.height / 2;
            const pos = original.mapToItem(panel, clickX, clickY);
            const confirm = find(panel, I18n.t("common.confirm"));
            const cancel = find(panel, I18n.t("common.cancel"));
            if (phase === 0) {
                const height = panel.implicitHeight;
                keys.mouseClick(original, clickX, clickY, Qt.LeftButton, 0, 0);
                require(power.armedAction === "hibernate" && power.executions.length === 0, "click did not arm safely");
                require(cancel?.activeFocus && confirm?.visible, "Cancel did not receive focus");
                require(panel.implicitHeight === height && !original.interactive, "arming changed the action row");
                keys.keyClick(Qt.Key_Return, 0, 0);
                require(!power.armedAction && !power.executions.length, "Enter on Cancel did not cancel");
                keys.mouseClick(original, clickX, clickY, Qt.LeftButton, 0, 0);
                keys.keyClick(Qt.Key_Right, 0, 0);
                require(confirm.activeFocus, "Right did not focus Confirm");
                keys.keyClick(Qt.Key_Return, 0, 0);
                require(power.armedAction === "hibernate" && !power.executions.length, "confirmed inside 400 ms");
                armedAt = power.armedAt;
                phase++;
            } else if (phase === 1 && Date.now() - armedAt >= 425) {
                keys.mouseClick(panel, pos.x, pos.y, Qt.LeftButton, 0, 0);
                require(power.armedAction === "hibernate" && !power.executions.length, "second click ran the action");
                confirm.parent.activate({isAutoRepeat: true});
                require(power.armedAction === "hibernate" && !power.executions.length, "repeat ran the action");
                keys.keyClick(Qt.Key_Enter, 0, 0);
                require(!power.armedAction && power.executions.join() === "Hibernate", "confirmation did not run once");
                keys.mouseClick(original, clickX, clickY, Qt.LeftButton, 0, 0);
                keys.keyClick(Qt.Key_Escape, 0, 0);
                require(!power.armedAction && power.executions.length === 1, "Escape did not cancel");
                keys.mouseClick(original, clickX, clickY, Qt.LeftButton, 0, 0);
                require(cancel.activeFocus, "Cancel did not regain initial focus");
                phase++;
            } else if (phase === 2 && !power.armedAction) {
                require(!confirm.visible && original.interactive && power.executions.length === 1,
                    "expiry did not dismiss the prompt safely");
                console.log("POWER_PASSED");
                Qt.quit();
            }
        }
    }
}
''', encoding="utf-8")
            env = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QPA_PLATFORMTHEME": "generic",
                   "QT_QUICK_BACKEND": "software", "XDG_RUNTIME_DIR": directory,
                   "XDG_CACHE_HOME": directory, "XDG_CONFIG_HOME": directory}
            env.pop("WAYLAND_DISPLAY", None)
            result = run_in_group(
                [QS, "-p", str(root / "shell.qml"), "--no-color"], env=env,
                timeout=12,
            )
            output = result.stdout + result.stderr
            self.assertEqual(result.returncode, 0, output)
            self.assertIn("POWER_PASSED", output)

    @unittest.skipUnless(QS, "quickshell requerido para probar el teclado de los botones")
    def test_buttons_activate_exactly_once_with_space_return_and_keypad_enter(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            for name in ("i18n", "themes"):
                (base / name).symlink_to(ROOT / name, target_is_directory=True)
            root = base / "shell"
            root.mkdir()
            for name in ("core", "ui"):
                (root / name).symlink_to(ROOT / "shell" / name, target_is_directory=True)
            (root / "shell.qml").write_text('''
import QtQuick
import QtTest
import Quickshell
import qs.core
import qs.ui

ShellRoot {
    id: probe
    property var hits: ({})
    function hit(name) { hits[name] = (hits[name] || 0) + 1; }

    Window {
        visible: true
        width: 400
        height: 300
        TestEvent { id: keys }
        Column {
            IconButton { id: plain; label: "plain"; onClicked: probe.hit("plain") }
            IconButton { id: disabled; label: "disabled"; interactive: false; onClicked: probe.hit("disabled") }
            // As systemmenu: its own keypad Enter.
            IconButton {
                id: ownEnter
                label: "enter"
                onClicked: probe.hit("enter")
                Keys.onEnterPressed: event => { if (!event.isAutoRepeat) clicked(); }
            }
            // As power: its own handler for the three keys.
            IconButton {
                id: ownAll
                label: "all"
                onClicked: probe.hit("all")
                function activate() { ownAll.clicked(); }
                Keys.onReturnPressed: activate()
                Keys.onEnterPressed: activate()
                Keys.onSpacePressed: activate()
            }
            // As tasks and tray: an extra `pressed` handler for another shortcut.
            IconButton {
                id: extra
                label: "extra"
                onClicked: probe.hit("extra")
                Keys.onPressed: event => { if (event.key === Qt.Key_F10) event.accepted = true; }
            }
            // As power and the views with a confirmation: the panel forwards its keys to the focused button.
            Item {
                width: confirmation.width
                height: confirmation.height
                Keys.forwardTo: [confirmation.focusedButton]
                ConfirmationButtons {
                    id: confirmation
                    canConfirm: true
                    onCanceled: probe.hit("cancel")
                    onConfirmed: probe.hit("confirm")
                }
            }
            // The control before a field: Tab goes from one tab stop to the next.
            IconButton { id: beforeField; label: "before" }
            ThemedField { id: field }
        }
    }

    Timer {
        running: true
        interval: 100
        onTriggered: {
            beforeField.forceActiveFocus();
            keys.keyClick(Qt.Key_Tab, Qt.NoModifier, 0);
            console.log("TAB " + field.textInput.activeFocus);
            confirmation.active = true;
            const result = {};
            for (const key of [Qt.Key_Space, Qt.Key_Return, Qt.Key_Enter]) {
                probe.hits = {};
                for (const button of [plain, disabled, ownEnter, ownAll, extra, confirmation.focusedButton]) {
                    button.forceActiveFocus();
                    keys.keyClick(key, Qt.NoModifier, 0);
                }
                keys.keyClick(Qt.Key_Right, Qt.NoModifier, 0);
                keys.keyClick(key, Qt.NoModifier, 0);
                plain.forceActiveFocus();
                result[key === Qt.Key_Space ? "space" : key === Qt.Key_Return ? "return" : "enter"] = probe.hits;
            }
            console.log("RESULT " + JSON.stringify(result));
            Qt.quit();
        }
    }
}
''', encoding="utf-8")
            env = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QPA_PLATFORMTHEME": "generic",
                   "QT_QUICK_BACKEND": "software", "XDG_RUNTIME_DIR": directory,
                   "XDG_CACHE_HOME": directory, "XDG_CONFIG_HOME": directory}
            env.pop("WAYLAND_DISPLAY", None)
            result = run_in_group(
                [QS, "-p", str(root / "shell.qml"), "--no-color"], env=env, timeout=15,
            )
            output = result.stdout + result.stderr
            self.assertEqual(result.returncode, 0, output)
            for error in ("ReferenceError", "TypeError", "Binding loop"):
                self.assertNotIn(error, output)
            payload = next(line.split("RESULT ", 1)[1] for line in output.splitlines() if "RESULT " in line)
            self.assertIn("TAB true", output)
            once = {"plain": 1, "enter": 1, "all": 1, "extra": 1, "cancel": 1, "confirm": 1}
            self.assertEqual(json.loads(payload), {"space": once, "return": once, "enter": once})

    def test_hardware_icons_are_distinct_in_both_tables(self):
        source = (ROOT / "shell/core/Icons.qml").read_text(encoding="utf-8")
        tables = {}
        for table in ("unicode", "nerd"):
            body = source.split(f"readonly property var {table}: ({{", 1)[1].split("\n    })", 1)[0]
            tables[table] = {
                name: re.search(rf'"{name}": "((?:\\u[0-9A-Fa-f]{{4}})+|[^"]+)"', body).group(1)
                for name in ("cpu", "memory", "gpu")
            }
            self.assertEqual(len(set(tables[table].values())), 3, tables[table])
        # Chip with pins on four sides, memory module and expansion card (Nerd Fonts v3).
        self.assertEqual(tables["nerd"], {"cpu": "\\uDB80\\uDF5B", "memory": "\\uF2DB", "gpu": "\\uDB82\\uDCAE"})

    def test_missing_nerd_font_uses_unicode_and_centers_ink(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "core").mkdir()
            (root / "core/qmldir").write_text(
                "module qs.core\nsingleton Icons 1.0 Icons.qml\nsingleton Theme 1.0 Theme.qml\n")
            icons = (ROOT / "shell/core/Icons.qml").read_text()
            (root / "core/Icons.qml").write_text(icons.replace("Qt.fontFamilies()", '["DejaVu Sans"]'))
            for name in ("Theme.qml", "Resolved.js"):
                (root / "core" / name).symlink_to(ROOT / "shell/core" / name)
            (root / "ui").symlink_to(ROOT / "shell/ui", target_is_directory=True)
            (root / "shell.qml").write_text('''
import QtQuick
import Quickshell
import qs.core
import qs.ui
ShellRoot {
    IconGlyph { id: ink; text: Icons.glyph("wifi-high") }
    Timer {
        running: true; interval: 100
        onTriggered: {
            Theme.iconSet = "nerd";
            Theme.configuredIconFont = "DejaVu Sans";
            const child = ink.children[0];
            const b = child.bounds;
            console.log("RESULT " + JSON.stringify({nerd: Icons.useNerd,
                fallback: Object.keys(Icons.unicode).every(id => Icons.glyph(id) === Icons.unicode[id]),
                centerX: child.x + (b.x + b.width / 2) * child.scale,
                centerY: child.y + (child.baselineOffset + b.y + b.height / 2) * child.scale,
                size: Math.max(b.width, b.height) * child.scale,
                width: ink.width, height: ink.height}));
            Qt.quit();
        }
    }
}
''', encoding="utf-8")
            env = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QPA_PLATFORMTHEME": "generic",
                   "QT_QUICK_BACKEND": "software", "XDG_RUNTIME_DIR": directory,
                   "XDG_CACHE_HOME": directory, "XDG_CONFIG_HOME": directory}
            result = run_in_group(
                [QS, "-p", str(root / "shell.qml"), "--no-color"], env=env,
                timeout=15,
            )
            output = result.stdout + result.stderr
            self.assertEqual(result.returncode, 0, output)
            for error in ("ReferenceError", "TypeError", "Binding loop"):
                self.assertNotIn(error, output)
            payload = next(line.split("RESULT ", 1)[1] for line in output.splitlines() if "RESULT " in line)
            actual = json.loads(payload)
            self.assertFalse(actual["nerd"])
            self.assertTrue(actual["fallback"])
            self.assertEqual((actual["width"], actual["height"]), (20, 20))
            self.assertAlmostEqual(actual["centerX"], 10)
            self.assertAlmostEqual(actual["centerY"], 10)
            self.assertAlmostEqual(actual["size"], 16)

    def test_open_panel_tracks_service_replacement_without_reloading(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "core").symlink_to(ROOT / "shell/core", target_is_directory=True)
            (root / "ui").symlink_to(ROOT / "shell/ui", target_is_directory=True)
            # Exercise the production host logic/Binding with a plain Loader:
            # PanelWindow needs a Wayland backend unavailable on offscreen Qt.
            host_source = (ROOT / "shell/core/PanelHost.qml").read_text()
            host_logic = host_source.split("    PanelWindow {", 1)[0]
            host_logic = host_logic.replace("import Quickshell.Wayland\n", "")
            host_logic = host_logic.replace('import "BarGeometry.js"', 'import "core/BarGeometry.js"')
            (root / "ProbeHost.qml").write_text(host_logic + '''
    QtObject { id: backdrop; property bool visible: host.entry !== null && host.panelItem !== null }
    Item { id: dismiss; focus: true }
    Loader { id: content; active: false }
    QtObject { id: entrance; function play(): void {} }
}
''', encoding="utf-8")
            (root / "Probe.qml").write_text('''
import QtQuick
Item {
    required property var services
    required property var settings
    required property var screen
    implicitWidth: 100; implicitHeight: 100
}
''', encoding="utf-8")
            (root / "shell.qml").write_text('''
import QtQuick
import Quickshell
ShellRoot {
    id: root
    property var services: ({audio: null})
    ProbeHost { id: host; services: root.services }
    Timer {
        interval: 100; running: true; repeat: true
        property int phase: 0
        property var original
        property var snapshots: []
        onTriggered: {
            if (phase === 0) {
                host.toggle({id: "probe", panel: Qt.resolvedUrl("Probe.qml"), settings: {}},
                    null, 0, 0, "top");
                phase = 1;
                return;
            }
            if (!host.panelItem) return;
            if (phase === 1) original = host.panelItem;
            snapshots.push({current: host.panelItem.services === root.services,
                same: host.panelItem === original, audio: host.panelItem.services.audio});
            if (phase === 1) root.services = {audio: {available: true}};
            else if (phase === 2) root.services = {audio: null};
            else {
                host.close();
                console.log("RESULT " + JSON.stringify(snapshots));
                Qt.quit();
            }
            phase++;
        }
    }
}
''', encoding="utf-8")
            env = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QPA_PLATFORMTHEME": "generic",
                   "QT_QUICK_BACKEND": "software", "XDG_RUNTIME_DIR": directory,
                   "XDG_CACHE_HOME": directory, "XDG_CONFIG_HOME": directory}
            result = run_in_group(
                [QS, "-p", str(root / "shell.qml"), "--no-color"], env=env,
                timeout=15,
            )
            output = result.stdout + result.stderr
            self.assertEqual(result.returncode, 0, output)
            for error in ("ReferenceError", "TypeError", "Binding loop"):
                self.assertNotIn(error, output)
            payload = next(line.split("RESULT ", 1)[1] for line in output.splitlines() if "RESULT " in line)
            self.assertEqual(json.loads(payload), [
                {"current": True, "same": True, "audio": None},
                {"current": True, "same": True, "audio": {"available": True}},
                {"current": True, "same": True, "audio": None},
            ])

    def test_hosts_survive_failed_widgets_and_track_service_replacement(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name in ("core", "ui", "modules"):
                (root / name).symlink_to(ROOT / "shell" / name, target_is_directory=True)
            (root / "Broken.qml").write_text("import QtQuick\nItem { unresolvedProperty: true }\n")
            (root / "WrongContract.qml").write_text("import QtQuick\nItem {}\n")
            (root / "Legacy.qml").write_text('''
import QtQuick
import qs.core
BarModule { icon: Icons.glyph("application"); text: "100%" }
''', encoding="utf-8")
            (root / "shell.qml").write_text('''
import QtQuick
import Quickshell
import qs.core
ShellRoot {
    id: root
    property var services: ({clock: {date: new Date(2026, 0, 1, 12, 30)},
        workspaces: {values: []}, network: {available: true, icon: "N", status: "online", error: ""}})
    Window {
        visible: true
        ModuleHost {
            id: broken
            entry: ({name: "broken", widget: Qt.resolvedUrl("Broken.qml"), panel: "", settings: {}})
            screen: ({name: "TEST"})
            services: root.services
        }
        ModuleHost {
            id: wrongContract
            entry: ({name: "wrong contract", widget: Qt.resolvedUrl("WrongContract.qml"), panel: "", settings: {}})
            screen: ({name: "TEST"})
            services: root.services
        }
        ModuleHost {
            id: clock
            entry: ({id: "clock", name: "clock", widget: Qt.resolvedUrl("modules/clock/Widget.qml"),
                     panel: "", settings: {}})
            screen: ({name: "TEST"})
            services: root.services
        }
        ModuleHost {
            id: workspaces
            entry: ({name: "workspaces", widget: Qt.resolvedUrl("modules/workspaces/Widget.qml"),
                     panel: "", settings: {count: 3}})
            screen: ({name: "TEST"})
            services: root.services
        }
        ModuleHost {
            id: network
            entry: ({name: "network", widget: Qt.resolvedUrl("modules/network/Widget.qml"),
                     panel: "", settings: {}})
            screen: ({name: "TEST"})
            services: root.services
        }
        ModuleHost {
            id: legacy
            entry: ({id: "legacy", name: "legacy", widget: Qt.resolvedUrl("Legacy.qml"), panel: "", settings: {}})
            screen: ({name: "TEST"})
            services: root.services
        }
    }
    Timer {
        interval: 100; running: true; repeat: true
        property bool replaced: false
        property var before
        function snapshot() {
            return {clock: clock.widget.children[0].label, network: network.widget.icon,
                legacy: legacy.widget.children[0].label, legacyWanted: legacy.wanted,
                workspaces: workspaces.widget.workspaceButtons.length,
                degraded: [broken, wrongContract].every(host =>
                    host.failed && host.wanted && !host.contractValid && host.implicitWidth > 0),
                wanted: [clock.wanted, workspaces.wanted, network.wanted],
                current: [clock, workspaces, network].every(host => host.widget.services === root.services)};
        }
        onTriggered: {
            if (!broken.failed || !wrongContract.failed
                || ![clock, workspaces, network, legacy].every(host => host.contractValid)) return;
            if (!replaced) {
                before = snapshot();
                root.services = {clock: {date: new Date(2026, 0, 1, 13, 45)},
                    workspaces: {values: [{number: 7, name: "web", monitor: {name: "TEST"},
                        active: false, urgent: false}]},
                    network: {available: true, icon: "W", status: "updated", error: ""}};
                replaced = true;
                return;
            }
            console.log("RESULT " + JSON.stringify([before, snapshot()]));
            Qt.quit();
        }
    }
}
''', encoding="utf-8")
            env = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QPA_PLATFORMTHEME": "generic",
                   "QT_QUICK_BACKEND": "software", "XDG_RUNTIME_DIR": directory,
                   "XDG_CACHE_HOME": directory, "XDG_CONFIG_HOME": directory}
            result = run_in_group(
                [QS, "-p", str(root / "shell.qml"), "--no-color"], env=env,
                timeout=15,
            )
            output = result.stdout + result.stderr
            self.assertEqual(result.returncode, 0, output)
            for error in ("ReferenceError", "TypeError", "Binding loop"):
                self.assertNotIn(error, output)
            payload = next(line.split("RESULT ", 1)[1] for line in output.splitlines() if "RESULT " in line)
            before, after = json.loads(payload)
            self.assertEqual(before["clock"], "12:30")
            self.assertEqual(after["clock"], "13:45")
            self.assertEqual(before["network"], "N")
            self.assertEqual(after["network"], "W")
            self.assertEqual(before["workspaces"], 3)
            self.assertEqual(after["workspaces"], 4)
            for state in (before, after):
                self.assertEqual(state["legacy"], "")
                self.assertTrue(state["legacyWanted"])
                self.assertTrue(state["current"])
                self.assertTrue(state["degraded"])
                self.assertEqual(state["wanted"], [True, True, True])

    def test_audio_host_tracks_delayed_service_while_ancestor_is_hidden(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "shell"
            root.mkdir()
            (root.parent / "i18n").symlink_to(ROOT / "i18n", target_is_directory=True)
            for name in ("core", "ui", "modules"):
                (root / name).symlink_to(ROOT / "shell" / name, target_is_directory=True)
            (root / "shell.qml").write_text('''
import QtQuick
import Quickshell
import qs.core
ShellRoot {
    Loader {
        id: audioLoader
        active: false
        source: Qt.resolvedUrl("core/AudioService.qml")
    }
    Window {
        visible: true
        Item {
            visible: false
            ModuleHost {
                id: host
                entry: ({name: "audio", widget: Qt.resolvedUrl("modules/audio/Widget.qml"),
                         panel: "Panel.qml", settings: {}})
                screen: null
                services: ({audio: audioLoader.item})
            }
        }
    }
    Timer {
        interval: 100; running: true; repeat: true
        property int phase: 0
        property var snapshots: []
        function snapshot() {
            return {wanted: host.wanted, width: host.implicitWidth,
                available: host.widget.available, icon: host.widget.icon,
                unavailableIcon: Icons.glyph("audio-unavailable"), tooltip: host.widget.tooltip,
                text: host.widget.text, hasAudio: host.widget.services.audio !== null,
                current: host.widget.services === host.services};
        }
        onTriggered: {
            if (!host.contractValid) return;
            if (phase === 0) {
                snapshots.push(snapshot());
                audioLoader.active = true;
                phase = 1;
                return;
            }
            if (phase === 1 || phase === 3) {
                if (audioLoader.status !== Loader.Ready) return;
                snapshots.push(snapshot());
                if (phase === 1) {
                    audioLoader.active = false;
                    phase = 2;
                    return;
                }
            } else {
                snapshots.push(snapshot());
                audioLoader.active = true;
                phase = 3;
                return;
            }
            console.log("RESULT " + JSON.stringify(snapshots));
            Qt.quit();
        }
    }
}
''', encoding="utf-8")
            env = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QPA_PLATFORMTHEME": "generic",
                   "QT_QUICK_BACKEND": "software", "XDG_RUNTIME_DIR": directory,
                   "PIPEWIRE_RUNTIME_DIR": directory, "PIPEWIRE_REMOTE": "pipewire-test-no-device",
                   "XDG_CACHE_HOME": directory, "XDG_CONFIG_HOME": directory}
            result = run_in_group(
                [QS, "-p", str(root / "shell.qml"), "--no-color"], env=env,
                timeout=15,
            )
            output = result.stdout + result.stderr
            self.assertEqual(result.returncode, 0, output)
            for error in ("ReferenceError", "TypeError", "Binding loop"):
                self.assertNotIn(error, output)
            payload = next(line.split("RESULT ", 1)[1] for line in output.splitlines() if "RESULT " in line)
            actual = json.loads(payload)
            self.assertEqual(len(actual), 4)
            for state, loaded in zip(actual, (False, True, False, True), strict=True):
                self.assertTrue(state["current"], state)
                self.assertEqual(state["hasAudio"], loaded, state)
                self.assertEqual(state["wanted"], loaded, state)
                self.assertEqual(state["available"], loaded, state)
                if loaded:
                    self.assertGreater(state["width"], 0)
                    self.assertTrue(state["icon"])
                    self.assertEqual(state["icon"], state["unavailableIcon"])
                    self.assertEqual(state["text"], "")
                    self.assertEqual(state["tooltip"], "Sin dispositivo")

    def test_unicode_fallback_and_ethernet_only_panel(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "shell"
            root.mkdir()
            (root.parent / "i18n").symlink_to(ROOT / "i18n", target_is_directory=True)
            for name in ("core", "ui", "modules"):
                (root / name).symlink_to(ROOT / "shell" / name, target_is_directory=True)
            (root / "shell.qml").write_text('''
import QtQuick
import Quickshell
import qs.core
import qs.modules.network as Network
ShellRoot {
    NetworkService { id: network }
    Window {
      visible: true
      width: 800; height: 600
      Network.Panel {
        id: panel
        width: implicitWidth
        height: implicitHeight
        settings: ({})
        screen: null
        services: ({network})
      }
    }
    function visibleItems(item) {
        if (!item.visible) return [];
        let result = [item];
        for (const child of item.children || []) result = result.concat(visibleItems(child));
        return result;
    }
    Timer {
        interval: 100; running: true; repeat: true
        property int step: 0
        property int ticks: 0
        readonly property string activeUuid: "aaaaaaaa-1111-2222-3333-444444444444"
        readonly property string savedUuid: "bbbbbbbb-1111-2222-3333-444444444444"
        onTriggered: {
            // Even stale Wi-Fi snapshots must not leak into an Ethernet-only panel.
            if (step === 0) {
                step++;
                network.devices = [{name: "lo", type: "ethernet", state: "connected", connection: "Wired"}];
                network.connectionDetails = [{name: "lo", type: "ethernet", connection: "Wired",
                    address: ["192.0.2.10/24"], gateway: ["192.0.2.1"], dns: []}];
                network.networks = [{active: true, ssid: "stale-ssid", signal: 80, secured: true}];
                network.profiles = [{name: "stale-profile", uuid: "unused"}];
                return;
            }
            if (step === 2) {
                const items = visibleItems(panel);
                const form = items.find(item => typeof item.chooseMethod === "function");
                console.log("WIFI_WITHOUT_PROFILE " + JSON.stringify({
                    uuid: form?.uuid, enabled: form?.enabled, opacity: form?.opacity, ready: form?.ready,
                    notice: items.some(item => item.label === I18n.t("network.ipv4_no_profile"))
                }));
                network.wifiEnabled = true;
                network.devices = [{name: "wlan0", type: "wifi", state: "connected", connection: "office"}];
                network.profiles = [{name: "open-ssid", uuid: savedUuid}, {name: "office", uuid: activeUuid}];
                network.activeWifiProfiles = [{name: "office", uuid: activeUuid}];
                network.networks = [
                    {active: true, ssid: "secured-ssid", signal: 80, security: "WPA2", secured: true},
                    {active: false, ssid: "open-ssid", signal: 20, security: "", secured: false}
                ];
                return step++;
            }
            if (step === 3) {
                const items = visibleItems(panel);
                const active = items.find(item => item.uuid === activeUuid && typeof item.chooseMethod === "function");
                const secure = items.find(item => item.label === "secured-ssid");
                const open = items.find(item => item.label === "open-ssid");
                if (!active || !secure || !open) {
                    console.error("Known networks or shared IPv4 form is missing");
                    Qt.exit(1);
                    return;
                }
                const manualButton = visibleItems(active).find(item => item.label === "Manual");
                const automaticButton = visibleItems(active).find(item => item.label === "Automática");
                const labels = Object.keys(I18n.messages).filter(key => key.startsWith("network.dns_"))
                    .map(key => I18n.t(key));
                const providers = items.filter(item => labels.includes(item.label));
                const publicLabels = ["network.dns_cloudflare", "network.dns_google"].map(key => I18n.t(key));
                const publicButtons = providers.filter(item => publicLabels.includes(item.label));
                const publicTextOnly = publicButtons.length === 2
                    && publicButtons.every(item => !item.hasIcon && String(item.iconSource) === "");
                const highlightedDns = () => providers.find(item => item.highlighted)?.label || "";
                manualButton.clicked();
                const waiting = !manualButton.interactive && !automaticButton.interactive && !active.addressEdited;
                network.ipv4Profiles = {[activeUuid]: {method: "auto", dnsMode: "dhcp", dns: ""}};
                const waitingDns = highlightedDns();
                network.ipv4Profiles = {
                    [activeUuid]: {method: "auto", dnsMode: "dhcp", dns: ""},
                    [savedUuid]: {method: "auto", dnsMode: "public_8", dns: "8.8.8.8, 8.8.4.4"}
                };
                const mixedDns = highlightedDns();
                network.ipv4Profiles = {
                    [activeUuid]: {method: "auto", dnsMode: "dhcp", dns: ""},
                    [savedUuid]: {method: "auto", dnsMode: "dhcp", dns: ""}
                };
                const agreedDns = highlightedDns();
                const dhcp = visibleItems(panel).some(item => item.text === "Usando DHCP automáticamente");
                manualButton.clicked();
                const invalid = !active.ready;
                active.address = "192.0.2.20/24";
                const manual = active.ready;
                const dns = visibleItems(active).some(item => item.label === "DNS");
                automaticButton.clicked();
                const automatic = !active.edited && active.cfg.method === "auto";
                items.find(item => item.selectedUuid !== undefined).selectedUuid = savedUuid;
                const forms = visibleItems(panel).filter(item => typeof item.chooseMethod === "function");
                console.log("WIFI " + JSON.stringify({
                    invalid, manual, automatic, dhcp, dns, waiting, waitingDns, mixedDns, agreedDns,
                    publicTextOnly, enabled: active.enabled,
                    forms: forms.map(item => item.uuid),
                    activeLabel: secure.contextLabel, lock: secure.detailIcon,
                    secureSignal: secure.icon, openSignal: open.icon, openLock: open.detailIcon
                }));
                visibleItems(panel).find(item => item.label === "Punto de acceso").clicked();
                return step++;
            }
            if (step === 4) {
                const items = visibleItems(panel);
                const edit = items.find(item => item.label === "Editar ajustes");
                const dnsFirst = items.find(item => item.text === "Proveedor DNS").mapToItem(panel, 0, 0).y
                    < items.find(item => item.label === "Punto de acceso").mapToItem(panel, 0, 0).y;
                edit.clicked();
                console.log("HOTSPOT " + JSON.stringify({dnsFirst,
                    inactive: items.some(item => item.text === "Inactivo"),
                    editing: visibleItems(panel).some(item => item.password === true)}));
                Qt.quit();
                return;
            }
            const metrics = visibleItems(panel).filter(item => typeof item.labelKey === "string");
            if (++ticks < 25 && !metrics.find(item => item.labelKey === "network.stat_receiving")?.value)
                return;
            Theme.palette = {base: "#80112233"};
            const opaque = Theme.panelBackground.a;
            Theme.panelBackgroundMode = "glass";
            Theme.panelTransparency = 50;
            const half = Theme.panelBackground.a;
            Theme.iconSet = "unicode";
            const unicode = Icons.glyph("audio-high");
            const noFont = Icons.findNerdFont("missing", ["DejaVu Sans"]);
            const nerdFont = Icons.findNerdFont("missing", ["Symbols Nerd Font Mono"]);
            const chosen = Icons.findNerdFont("CaskaydiaMono NF", ["CaskaydiaMono NF", "Symbols Nerd Font Mono"]);
            console.log("RESULT " + JSON.stringify({unicode, noFont, nerdFont, chosen, opaque, half,
                panelLimit: Theme.glassContrastLimit,
                labels: visibleItems(panel).filter(item => typeof item.label === "string").map(item => item.label),
                height: panel.implicitHeight, hasWifi: network.hasWifi,
                metrics: metrics.map(item => ({key: item.labelKey, value: item.value, opacity: item.opacity}))}));
            step++;
            network.available = true;
            network.devices = [{name: "wlan0", type: "wifi", state: "disconnected", connection: "--"}];
            network.profiles = [];
            network.networks = [];
        }
    }
}
''', encoding="utf-8")
            env = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QPA_PLATFORMTHEME": "generic",
                   "QT_QUICK_BACKEND": "software", "XDG_RUNTIME_DIR": directory,
                   "XDG_CACHE_HOME": directory, "XDG_CONFIG_HOME": directory}
            result = run_in_group(
                [QS, "-p", str(root / "shell.qml"), "--no-color"], env=env,
                timeout=15,
            )
            output = result.stdout + result.stderr
            self.assertEqual(result.returncode, 0, output)
            self.assertNotIn("ReferenceError", output)
            self.assertNotIn("TypeError", output)
            payload = next(line.split("RESULT ", 1)[1] for line in output.splitlines() if "RESULT " in line)
            actual = json.loads(payload)
            self.assertEqual(actual["unicode"], "V3")
            self.assertNotIn("Binding loop", output)
            self.assertNotIn("Unable to assign", output)
            self.assertEqual(actual["noFont"], "")
            self.assertEqual(actual["nerdFont"], "Symbols Nerd Font Mono")
            self.assertEqual(actual["chosen"], "CaskaydiaMono NF")
            self.assertAlmostEqual(actual["opaque"], 1)
            # The 50 % asked is cut to the glass cap (25 %) and to the limit the colors keep readable without blur.
            self.assertTrue(0 <= actual["panelLimit"] <= 32)
            self.assertAlmostEqual(actual["half"], 1 - min(25, actual["panelLimit"]) / 100, places=4)
            self.assertFalse(actual["hasWifi"])
            messages = json.loads((ROOT / "i18n/es.json").read_text(encoding="utf-8"))
            dns_labels = [label for key, label in messages.items() if key.startswith("network.dns_")]
            self.assertEqual([label for label in actual["labels"] if label], [
                *dns_labels, "Wi-Fi", messages["network.tab_hotspot"], "Cableado",
                "Wired", messages["network.ipv4_no_profile"],
            ])
            self.assertEqual(len(actual["metrics"]), 8)
            metrics = {metric["key"]: metric for metric in actual["metrics"]}
            self.assertEqual(metrics["network.stat_address"]["value"], "192.0.2.10")
            self.assertEqual(metrics["network.active_gateway"]["value"], "192.0.2.1")
            self.assertEqual(metrics["network.stat_ping"]["value"], "")
            self.assertLess(metrics["network.stat_ping"]["opacity"], 1)
            self.assertTrue(metrics["network.stat_receiving"]["value"])
            self.assertTrue(metrics["network.stat_downloaded"]["value"])
            self.assertGreater(actual["height"], 16)
            self.assertLess(actual["height"], 410)
            payload = next(line.split("WIFI_WITHOUT_PROFILE ", 1)[1] for line in output.splitlines()
                           if "WIFI_WITHOUT_PROFILE " in line)
            without_profile = json.loads(payload)
            self.assertEqual(without_profile, {"uuid": "", "enabled": False, "opacity": 0.55,
                                               "ready": False, "notice": True})
            payload = next(line.split("WIFI ", 1)[1] for line in output.splitlines() if "WIFI " in line)
            wifi = json.loads(payload)
            self.assertTrue(wifi["publicTextOnly"])
            self.assertTrue(wifi["enabled"])
            self.assertTrue(wifi["invalid"])
            self.assertTrue(wifi["manual"])
            self.assertTrue(wifi["automatic"])
            self.assertTrue(wifi["dhcp"])
            self.assertTrue(wifi["dns"])
            self.assertTrue(wifi["waiting"])
            self.assertEqual(wifi["waitingDns"], "")
            self.assertEqual(wifi["mixedDns"], "")
            self.assertEqual(wifi["agreedDns"], "DHCP")
            self.assertEqual(wifi["forms"], ["bbbbbbbb-1111-2222-3333-444444444444"])
            self.assertIn("Conectado", wifi["activeLabel"])
            self.assertTrue(wifi["lock"])
            self.assertEqual(wifi["openLock"], "")
            self.assertNotEqual(wifi["secureSignal"], wifi["openSignal"])
            payload = next(line.split("HOTSPOT ", 1)[1] for line in output.splitlines() if "HOTSPOT " in line)
            self.assertEqual(json.loads(payload), {"dnsFirst": True, "inactive": True, "editing": True})
