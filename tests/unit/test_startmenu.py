import json
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[2]
MODULE = ROOT / "shell/modules/startmenu"
QS = shutil.which("quickshell") or shutil.which("qs")
sys.path.insert(0, str(ROOT / "lib"))
from swayshell.config import validate_config
from swayshell.manifest import discover
from swayshell.resolve import resolve


class ManifestTests(unittest.TestCase):
    def test_enabled_menu_uses_the_module_hosts(self):
        manifests, errors = discover(MODULE.parent)
        self.assertEqual(errors, {})
        for settings in ({}, {"show-power": False}, {"show-power": True}):
            with self.subTest(settings=settings):
                config = validate_config({"modules": {"startmenu": {"enabled": True, "settings": settings}}})
                runtime, _ = resolve(config, manifests, errors, {}, installed=lambda _package: True)
                self.assertIn(["startmenu"], runtime["layout"]["right"])
                self.assertNotIn("power", runtime["modules"])
                self.assertEqual(runtime["modules"]["startmenu"]["widget"], (MODULE / "Widget.qml").as_uri())
                self.assertEqual(runtime["modules"]["startmenu"]["panel"], (MODULE / "Panel.qml").as_uri())

    def test_explicit_power_widget_config_survives_the_disabled_default(self):
        manifests, errors = discover(MODULE.parent)
        defaults = json.loads((ROOT / "config/config.default.json").read_text())
        for config in (validate_config(defaults), validate_config({})):
            runtime, report = resolve(config, manifests, errors, {})
            self.assertNotIn("power", runtime["modules"])
            self.assertNotIn("power", {member for islands in runtime["layout"].values()
                                       for island in islands for member in island})
            self.assertEqual(next(entry["status"] for entry in report if entry["id"] == "power"), "disabled")

        config = validate_config({
            "layout": {"left": [["power"]]}, "modules": {"power": {"enabled": True}},
        }, defaults)
        runtime, _ = resolve(config, manifests, errors, {})
        self.assertIn("power", runtime["modules"])
        self.assertEqual(runtime["layout"]["left"][0], ["power"])


class LaunchTests(unittest.TestCase):
    launcher = runpy.run_path(str(MODULE / "launch.py"))

    def test_systemd_service_uses_literal_arguments_and_session_environment(self):
        path = "/home/test/apps/--foo ; ${HOME} %n.desktop"
        command = self.launcher["launch_command"](path, "/usr/bin/systemd-run", {
            "WAYLAND_DISPLAY": "wayland-1", "SWAYSOCK": "/run/user/sway test.sock", "TMPDIR": "/private/tmp",
        })
        self.assertEqual(command, [
            "/usr/bin/systemd-run", "--user", "--collect", "--expand-environment=no",
            "-p", "Type=forking", "-p", "GuessMainPID=no", "-p", "ExitType=cgroup",
            "-p", "TimeoutStartSec=8s", "--setenv=WAYLAND_DISPLAY=wayland-1",
            "--setenv=SWAYSOCK=/run/user/sway test.sock", "--",
            "/usr/bin/gio", "launch", "--", path,
        ])

    def test_missing_systemd_run_falls_back_to_gio_and_signals_warning(self):
        path = "/home/test/apps/--foo ; ${HOME}.desktop"
        with patch("shutil.which", return_value=None), patch("subprocess.run") as run, patch("sys.stdout") as out:
            run.return_value.returncode = 5
            self.assertEqual(self.launcher["main"](path), 5)
        self.assertEqual(run.call_args.args, (["/usr/bin/gio", "launch", "--", path],))
        out.write.assert_any_call("fallback")

    def test_only_unsupported_expansion_option_retries_failed_systemd_launch(self):
        path = "/home/test/apps/--foo ; ${HOME}.desktop"
        systemd_run = "/usr/bin/systemd-run"
        unsupported = b"systemd-run: unrecognized option '--expand-environment'\n"
        for stderr, retries in (
            (unsupported, True),
            (unsupported.replace(b"environment'", b"environment=no'"), True),
            (b"/usr/bin/systemd-run: unrecognized option '--expand-environment=no'\n", True),
            (b"/usr/bin/systemd-run: unrecognized option '--collect'\n", False),
            (b"Failed to connect to user bus\n", False),
            (b"Failed to start service\n" + unsupported, False),
        ):
            with self.subTest(stderr=stderr), patch("shutil.which", return_value=systemd_run), \
                    patch("subprocess.run") as run, patch("sys.stdout") as out:
                run.side_effect = [
                    subprocess.CompletedProcess([systemd_run], 1, stderr=stderr),
                    subprocess.CompletedProcess(["/usr/bin/gio"], 0),
                ]
                self.assertEqual(self.launcher["main"](path), 0 if retries else 1)
                self.assertEqual(run.call_count, 2 if retries else 1)
                self.assertEqual(run.call_args_list[0].args[0][0], systemd_run)
                if retries:
                    self.assertEqual(run.call_args.args[0], ["/usr/bin/gio", "launch", "--", path])
                    out.write.assert_any_call("fallback")
                else:
                    out.write.assert_not_called()


class DesktopEntryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        try:
            cls.apps = runpy.run_path(str(MODULE / "apps.py"))
        except ImportError as error:
            raise unittest.SkipTest("PyGObject y GioUnix requeridos") from error

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.home = self.root / "usuario"
        self.user = self.home / ".local/share/applications"
        self.system = self.root / "sistema/applications"
        self.environment = {
            "HOME": str(self.home),
            "XDG_DATA_DIRS": f"relativo:{self.system.parent}",
            "XDG_CURRENT_DESKTOP": "sway:wlroots",
        }

    def desktop(self, root, filename, fields):
        path = root / filename
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("[Desktop Entry]\nType=Application\n" + fields, encoding="utf-8")
        return path

    def test_discovery_respects_precedence_desktop_and_localization(self):
        self.desktop(self.system, "masked.desktop", "Name=Anterior\nExec=/usr/bin/true\n")
        self.desktop(self.user, "masked.desktop", "Hidden=true\n")
        self.desktop(self.system, "hidden.desktop", "Name=Oculta\nExec=/usr/bin/true\nNoDisplay=true\n")
        self.desktop(self.system, "other.desktop", "Name=Otro escritorio\nExec=/usr/bin/true\nOnlyShowIn=GNOME;\n")
        self.desktop(self.system, "no.desktop", "Name=No Sway\nExec=/usr/bin/true\nNotShowIn=sway;\n")
        self.desktop(self.system, "nested/editor.desktop", "Name=Anterior\nExec=/usr/bin/true\n")
        editor = self.desktop(
            self.user, "nested-editor.desktop",
            "Name=Editor\nName[es]=Edición\nGenericName=Editor de texto\nKeywords=texto;notas\\;listas;\n"
            "Exec=/usr/bin/true %f\nOnlyShowIn=wlroots;\n",
        )
        self.assertEqual(self.apps["discover"](self.environment, "es"), [{
            "name": "Edición", "generic": "Editor de texto", "keywords": ["texto", "notas;listas"],
            "path": str(editor),
        }])

    def test_discovery_resolves_xdg_root_links_without_traversing_nested_links(self):
        data = self.root / "dotfiles/share"
        catalog = self.root / "dotfiles/catalog"
        data.mkdir(parents=True)
        self.user.parent.parent.mkdir(parents=True)
        self.user.parent.symlink_to(data, target_is_directory=True)
        self.user.symlink_to(catalog, target_is_directory=True)
        entry = self.desktop(catalog, "sub/editor.desktop", "Name=Editor de usuario\nExec=/usr/bin/true\n")
        self.desktop(self.system, "sub-editor.desktop", "Name=Editor del sistema\nExec=/usr/bin/true\n")
        outside = self.desktop(self.root, "outside/extra.desktop", "Name=Ajena\nExec=/usr/bin/true\n")
        (catalog / "linked").symlink_to(outside.parent, target_is_directory=True)
        (catalog / "alias.desktop").symlink_to(outside)
        self.assertEqual(
            [(item["name"], item["path"]) for item in self.apps["discover"](self.environment)],
            [("Ajena", str(catalog / "alias.desktop")), ("Editor de usuario", str(entry))],
        )

    def test_malformed_entries_and_special_files_do_not_interrupt_discovery(self):
        self.user.mkdir(parents=True)
        for name, data in {
            "broken.desktop": b"[Desktop Entry\nName=Incompleto\n",
            "invalid.desktop": b"[Desktop Entry]\nName=\xff\n",
            "nul.desktop": b"[Desktop Entry]\nName=Nombre\x00\n",
            "unclosed.desktop": b'[Desktop Entry]\nName=Invalid\nType=Application\nExec=/usr/bin/true "',
            "no-exec.desktop": b"[Desktop Entry]\nName=Sin comando\nType=Application\n",
            "oversized.desktop": b"#" * (self.apps["MAX_FILE_BYTES"] + 1),
        }.items():
            (self.user / name).write_bytes(data)
        good = self.desktop(self.root, "exported.desktop", "Name=Aplicación\nExec=/usr/bin/true\n")
        alias = self.user / "alias.desktop"
        alias.symlink_to(good)
        pipe = self.user / "pipe.desktop"
        os.mkfifo(pipe, mode=0o600)
        (self.user / "linked-pipe.desktop").symlink_to(pipe)
        (self.user / "linked-device.desktop").symlink_to("/dev/zero")
        (self.user / "dangling.desktop").symlink_to(self.root / "missing.desktop")
        (self.user / "linked-oversized.desktop").symlink_to(self.user / "oversized.desktop")
        self.assertEqual(self.apps["discover"](self.environment), [{
            "name": "Aplicación", "generic": "", "keywords": [], "path": str(alias),
        }])

    def test_invalid_user_entries_do_not_mask_valid_system_copies(self):
        broken = self.desktop(self.user, "broken.desktop", "Name=Incompleto\nExec=/definitely/missing\n")
        invalid_filter = self.desktop(self.user, "filter.desktop", "NoDisplay=true\n")
        hidden = self.desktop(self.user, "hidden.desktop", "Hidden=true\n")
        filtered = self.desktop(
            self.user, "filtered.desktop", "Name=Oculta\nExec=/usr/bin/true\nNoDisplay=true\n",
        )
        for entry in (broken, invalid_filter, hidden, filtered):
            self.desktop(self.system, entry.name, f"Name={entry.stem}\nExec=/usr/bin/true\n")
        entries = self.apps["discover"](self.environment)
        self.assertEqual([entry["path"] for entry in entries], [
            str(self.system / broken.name), str(self.system / invalid_filter.name),
        ])

    def test_suspicious_metadata_stays_plain_and_scanning_executes_nothing(self):
        marker = self.root / "marker"
        entry = self.desktop(
            self.user, "app; false.desktop",
            f'Name=<img src="x">\u202e Editor\nKeywords=$({marker});\n'
            f'Exec=/usr/bin/touch "{marker}"\n',
        )
        self.assertEqual(self.apps["discover"](self.environment), [{
            "name": '<img src="x"> Editor', "generic": "",
            "keywords": [f"$({marker})"], "path": str(entry),
        }])
        self.assertFalse(marker.exists())

    @unittest.skipUnless(QS and Path("/usr/bin/gio").is_file(), "Quickshell y GIO requeridos")
    def test_popup_keyboard_launch_and_reopen(self):
        data_home = self.root / "xdg with spaces"
        user = data_home / "applications"
        marker = self.root / "injected"
        record = self.root / "args.json"
        session = self.root / "shell-copy"
        session.mkdir()
        (self.root / "i18n").symlink_to(ROOT / "i18n", target_is_directory=True)
        (session / "modules").symlink_to(ROOT / "shell/modules", target_is_directory=True)
        for name in ("core", "ui"):
            (session / name).symlink_to(ROOT / "shell" / name, target_is_directory=True)
        self.desktop(user, "first.desktop", "Name=Editor\nGenericName=Texto\nExec=/usr/bin/true\n")
        probe = self.root / "probe.py"
        probe.write_text(
            f"import json, sys\nfrom pathlib import Path\nPath({str(record)!r}).write_text(json.dumps(sys.argv[1:]))\n",
            encoding="utf-8",
        )
        literal = f"$(touch {marker}); dato literal"
        target = self.desktop(
            self.root, "exported.desktop",
            f'Name=Visor\nKeywords=téxto;\nExec=/usr/bin/python3 "{probe}" "{literal}" %f\n',
        )
        (user / "--second;${HOME} %n.desktop").symlink_to(target)
        self.desktop(user, "third.desktop", "Name=Zeta\nExec=/usr/bin/true\n")
        launcher = self.root / "systemd-run"
        launcher.write_text(
            "#!/usr/bin/python3\n"
            "import os, sys\n"
            "from pathlib import Path\n"
            f"first_attempt = Path({str(self.root / 'attempted')!r})\n"
            "if not first_attempt.exists():\n"
            "    first_attempt.touch()\n"
            "    sys.exit(1)\n"
            "gio = sys.argv[sys.argv.index('--') + 1:]\n"
            "os.execv(gio[0], gio)\n",
            encoding="utf-8",
        )
        launcher.chmod(0o700)

        # Offscreen Qt lacks layer shell. Replace just the backdrop window and
        # keep the real popup anchor, forwarding, loader and dismissal logic.
        host = (ROOT / "shell/core/PanelHost.qml").read_text(encoding="utf-8")
        host = host.replace("import Quickshell.Wayland", "import QtTest\nimport qs.core")
        host = host.replace("PanelWindow {", "FloatingWindow {")
        start = host.index("        anchors { top:")
        end = host.index('        color: "transparent"', start)
        host = host[:start] + "        implicitWidth: 800\n        implicitHeight: 600\n" + host[end:]
        host = host.replace(
            "    function close():",
            "    function press(key, modifiers = 0) { keys.keyClick(key, modifiers, 0); }\n"
            "    function click(item, x, y) { keys.mouseClick(item, x, y, Qt.LeftButton, 0, 0); }\n\n"
            "    function close():",
        )
        host = host.replace("        MouseArea {", "        TestEvent { id: keys }\n\n        MouseArea {", 1)
        (session / "ProbeHost.qml").write_text(host, encoding="utf-8")
        (session / "shell.qml").write_text(
            QML_PROBE.replace("WIDGET_URL", json.dumps((MODULE / "Widget.qml").as_uri()))
            .replace("PANEL_URL", json.dumps((MODULE / "Panel.qml").as_uri())),
            encoding="utf-8",
        )
        environment = {
            **os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QPA_PLATFORMTHEME": "generic",
            "QT_QUICK_BACKEND": "software", "XDG_RUNTIME_DIR": str(self.root),
            "XDG_CACHE_HOME": str(self.root), "XDG_CONFIG_HOME": str(self.root),
            "XDG_DATA_DIRS": str(self.root / "empty"), "XDG_DATA_HOME": str(data_home),
            "PATH": f"{self.root}{os.pathsep}{os.defpath}",
        }
        environment.pop("WAYLAND_DISPLAY", None)
        result = subprocess.run(  # noqa: S603 - resolved Quickshell and local, fixed QML fixture
            [QS, "-p", str(session / "shell.qml"), "--no-color"],
            env=environment, text=True, capture_output=True, timeout=12,
        )
        output = result.stdout + result.stderr
        self.assertEqual(result.returncode, 0, output)
        self.assertIn("STARTMENU_PASSED lock,logout,poweroff true", output)
        self.assertIn("No se pudo abrir la aplicación.", output)
        for error in ("ReferenceError", "TypeError", "Binding loop", "Unable to assign"):
            self.assertNotIn(error, output)
        deadline = time.monotonic() + 3
        while not record.exists() and time.monotonic() < deadline:
            time.sleep(0.02)
        self.assertTrue(record.is_file(), output)
        self.assertEqual(json.loads(record.read_text(encoding="utf-8")), [literal])
        self.assertFalse(marker.exists())


QML_PROBE = """
import QtQuick
import Quickshell
import qs.core

ShellRoot {
    id: root

    function findButton(item, label) {
        if (item.label === label)
            return item;
        for (const child of item.children) {
            const button = findButton(child, label);
            if (button)
                return button;
        }
        return null;
    }

    function checkConfirmation(label, action, key) {
        const panel = host.panelItem;
        const original = findButton(panel, label);
        const pos = original.mapToItem(panel, 0, 0);
        const clickX = pos.x + original.width / 2;
        const clickY = pos.y + original.height / 2;
        const height = panel.implicitHeight;
        const prior = power.executions.length;

        host.press(Qt.Key_Down);
        for (let i = 0; i < (action === "logout" ? 2 : 3); i++)
            host.press(Qt.Key_Tab);
        panel.activateSelection({isAutoRepeat: true});
        if (power.armedAction !== "" || power.executions.length !== prior)
            throw new Error("La repetición inició " + label);
        host.press(key);
        if (power.armedAction !== action || power.executions.length !== prior)
            throw new Error("Falta confirmación para " + label);
        if (panel.implicitHeight !== height)
            throw new Error("La confirmación cambió la altura del menú");

        const confirm = findButton(panel, "Confirm");
        const cancel = findButton(panel, "Cancel");
        if (original.visible || !confirm?.visible || !cancel?.visible || !cancel.focus || confirm.focus)
            throw new Error("La fila de confirmación debe sustituir los botones y enfocar Cancelar");
        const confirmPos = confirm.mapToItem(panel, 0, 0);
        if (confirmPos.y !== pos.y || (confirmPos.x < pos.x + original.width
                && pos.x < confirmPos.x + confirm.width))
            throw new Error("Confirmar debe ocupar otra posición dentro de la misma fila");

        host.press(key);
        if (power.armedAction !== "" || power.executions.length !== prior)
            throw new Error("Intro sobre Cancelar confirmó " + label);
        host.click(panel, clickX, clickY);
        if (power.armedAction !== action)
            throw new Error("El primer clic no inició " + label);
        host.click(panel, clickX, clickY);
        if (power.executions.length !== prior)
            throw new Error("Dos clics en la misma posición confirmaron " + label);
        if (!power.armedAction)
            host.click(panel, clickX, clickY);
        host.press(Qt.Key_Escape);
        if (!host.isOpen || power.armedAction !== "")
            throw new Error("Esc debe cancelar y dejar abierto el menú");

        host.click(panel, clickX, clickY);
        host.press(Qt.Key_Tab);
        if (!confirm.focus || cancel.focus)
            throw new Error("Tab debe enfocar Confirmar");
        host.press(Qt.Key_Backtab, Qt.ShiftModifier);
        if (!cancel.focus || confirm.focus)
            throw new Error("Mayús+Tab debe volver a Cancelar");
        host.press(Qt.Key_Tab);
        panel.activateSelection({isAutoRepeat: true});
        if (power.armedAction !== action || power.executions.length !== prior)
            throw new Error("La repetición confirmó " + label);
        host.press(key);
        if (power.armedAction !== "" || power.executions.length !== prior + 1)
            throw new Error("Intro sobre Confirmar no ejecutó " + label);
    }

    QtObject {
        id: power
        property bool available: false
        property bool busy: false
        property string armedAction: ""
        property string message: ""
        property var executions: []
        function can(action) { return available; }
        function arm(action) { armedAction = action; }
        function cancel() { armedAction = ""; }
        function execute(action) {
            cancel();
            executions.push(action);
        }
    }

    Window {
        visible: true
        ModuleHost {
            id: widget
            entry: ({
                id: "startmenu", widget: WIDGET_URL, panel: PANEL_URL, settings: {}
            })
            screen: Quickshell.screens[0]
            services: ({})
            onPanelRequested: host.toggle(entry, screen, 220, 30, false)
        }
    }
    ProbeHost { id: host; services: ({power: power}) }

    Timer {
        interval: 40
        repeat: true
        running: true
        property int phase: 0
        property int ticks: 0
        property real panelHeight: 0

        onTriggered: {
            if (++ticks > 100) {
                console.error("STARTMENU_TIMEOUT", phase, host.isOpen, host.panelItem?.matches.length,
                    host.panelItem?.visible, host.panelItem?.power,
                    root.findButton(host.panelItem ?? widget, "Cerrar sesión")?.visible);
                Qt.quit();
                return;
            }
            if (phase === 0 && widget.contractValid && widget.widget.tooltip === "Menú de inicio") {
                widget.widget.togglePanel();
                phase++;
            } else if (phase === 1 && host.isOpen && host.panelItem.matches.length === 3) {
                for (const label of ["Bloquear", "Cerrar sesión", "Apagar"]) {
                    const button = root.findButton(host.panelItem, label);
                    if (!button?.visible || button.interactive)
                        throw new Error("Falta un control visible y deshabilitado: " + label);
                }
                for (const key of [Qt.Key_T, Qt.Key_E, Qt.Key_X, Qt.Key_T, Qt.Key_O])
                    host.press(key);
                phase++;
            } else if (phase === 2 && host.panelItem?.matches.length === 2) {
                host.press(Qt.Key_Down);
                host.press(Qt.Key_Up);
                host.press(Qt.Key_Down);
                host.press(Qt.Key_Return);
                phase++;
            } else if (phase === 3 && host.isOpen && host.panelItem.launchFailed) {
                host.press(Qt.Key_Return);
                phase++;
            } else if (phase === 4 && !host.isOpen) {
                I18n.language = "en";
                if (widget.widget.tooltip === "Start menu") {
                    power.available = true;
                    widget.widget.togglePanel();
                    phase++;
                }
            } else if (phase === 5 && host.isOpen && host.panelItem.matches.length === 3) {
                panelHeight = host.panelItem.implicitHeight;
                power.arm("logout");
                phase++;
            } else if (phase === 6) {
                phase++;
                if (host.panelItem.implicitHeight !== panelHeight)
                    throw new Error("La confirmación cambió la altura del menú");
                power.cancel();
                power.message = "Operation failed";
            } else if (phase === 7) {
                phase++;
                if (host.panelItem.implicitHeight !== panelHeight)
                    throw new Error("El mensaje de estado cambió la altura del menú");
                power.message = "";
                const lock = root.findButton(host.panelItem, "Lock");
                host.click(lock, lock.width / 2, lock.height / 2);
                if (power.executions.join(",") !== "lock" || power.armedAction)
                    throw new Error("Bloquear requiere un solo clic");
                root.checkConfirmation("Log out", "logout", Qt.Key_Return);
                root.checkConfirmation("Shut down", "poweroff", Qt.Key_Enter);
                host.press(Qt.Key_Escape);
            } else if (phase === 8 && !host.isOpen) {
                console.log("STARTMENU_PASSED", power.executions.join(","), power.armedAction === "");
                Qt.quit();
            }
        }
    }
}
"""
