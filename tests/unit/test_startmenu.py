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


class ProportionTests(unittest.TestCase):
    def test_menu_sizes_come_from_named_theme_proportions(self):
        sources = "".join((ROOT / path).read_text(encoding="utf-8") for path in (
            "shell/modules/startmenu/Panel.qml", "shell/ui/ListRow.qml", "shell/ui/ConfirmationButtons.qml"))
        theme = (ROOT / "shell/core/Theme.qml").read_text(encoding="utf-8")
        self.assertNotRegex(sources, r"\b(360|270|10)\b")
        for member in ("menuWidth", "menuFallbackHeight", "menuMinHeight", "menuMaxHeightRatio",
                       "menuPadding", "menuRowInset", "menuRowHeight", "menuDetailHeight", "menuRowSpacing",
                       "menuSectionSpacing", "menuDividerHeight", "menuHeaderHeight"):
            with self.subTest(member=member):
                self.assertIn(f"Theme.{member}", sources)
                self.assertRegex(theme, rf"readonly property \w+ {member}:")
        # Other panels keep the shared 28 px row; the menu rows must not change it.
        self.assertRegex(theme, r"readonly property int rowHeight: 28\b")

    def test_flat_bar_has_no_accent_rule(self):
        shell = (ROOT / "shell/shell.qml").read_text(encoding="utf-8")
        self.assertNotRegex(shell, r"height: Theme\.borderWidth\s+color: Theme\.accent\s+visible: Theme\.flatBar")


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
            "name": "Editor", "generic": "Editor de texto", "keywords": ["texto", "notas;listas", "Edición"],
            "path": str(editor), "id": "nested-editor.desktop",
        }])

    def test_original_name_is_shown_and_localized_name_is_only_a_keyword(self):
        self.desktop(self.user, "chromium.desktop",
                     "Name=Chromium\nName[es]=Navegador web Chromium\nKeywords=web;\nKeywords[es]=internet;\n"
                     "Exec=/usr/bin/true\n")
        self.desktop(self.user, "plain.desktop", "Name=Thunar\nExec=/usr/bin/true\n")
        entries = {entry["id"]: entry for entry in self.apps["discover"](self.environment, "es")}
        self.assertEqual(entries["chromium.desktop"]["name"], "Chromium")
        self.assertEqual(entries["chromium.desktop"]["keywords"], ["internet", "Navegador web Chromium"])
        self.assertEqual(entries["plain.desktop"]["name"], "Thunar")
        self.assertEqual(entries["plain.desktop"]["keywords"], [])

    def test_discovery_only_exposes_theme_icon_names(self):
        for index, icon in enumerate(("org.example.Editor", "https://example.invalid/icon.png", str(self.root / "icon.svg"))):
            self.desktop(self.user, f"icon-{index}.desktop",
                         f"Name=Icon {index}\nExec=/usr/bin/true\nIcon={icon}\n")
        entries = self.apps["discover"](self.environment)
        self.assertEqual([entry.get("icon") for entry in entries], ["org.example.Editor", None, None])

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
            "name": "Aplicación", "generic": "", "keywords": [], "path": str(alias), "id": "alias.desktop",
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
            "keywords": [f"$({marker})"], "path": str(entry), "id": "app; false.desktop",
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
        (self.root / "themes").symlink_to(ROOT / "themes", target_is_directory=True)
        menu = session / "modules/startmenu"
        shutil.copytree(MODULE, menu, ignore=shutil.ignore_patterns("__pycache__"))
        (menu.parent / "about").symlink_to(MODULE.parent / "about", target_is_directory=True)
        core = session / "core"
        shutil.copytree(ROOT / "shell/core", core)
        theme = core / "Theme.qml"
        theme.write_text(theme.read_text().replace('tone("muted", text)', '"#e6000000"'))
        (session / "ui").symlink_to(ROOT / "shell/ui", target_is_directory=True)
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

        # Keep the real menu and terminal argv builder. Stand in for the
        # systemd user manager so this test never opens a privileged command.
        test_terminal = self.root / "test-terminal"
        test_terminal.write_text(
            "#!/usr/bin/python3\n"
            "import json, sys\n"
            "from pathlib import Path\n"
            "name = sys.argv[-2]\n"
            "if name == 'install-component': name = sys.argv[-1]\n"
            "args = sys.argv[sys.argv.index('--') + 1:]\n"
            "if Path(args[2]).name == 'gtk-appearance.py':\n"
            "    name = {'/': 'files', '/media/USB Drive': 'mounted'}.get(args[-1], 'home')\n"
            f"(Path({str(self.root)!r}) / (name + '.args.json')).write_text(json.dumps(sys.argv[1:]))\n",
            encoding="utf-8",
        )
        test_terminal.chmod(0o700)
        service = core / "MaintenanceService.qml"
        service.write_text(service.read_text().replace('"/usr/bin/systemd-run"', json.dumps(str(test_terminal))))
        settings_unit = self.root / "settings-unit"
        settings_unit.write_text(
            "#!/usr/bin/python3\n"
            "import os, sys\n"
            "assert {'--user', '--wait', '--pipe', '--expand-environment=no'} <= set(sys.argv)\n"
            "command = sys.argv[sys.argv.index('--') + 1:]\n"
            "os.execv(command[0], command)\n",
            encoding="utf-8",
        )
        settings_unit.chmod(0o700)
        service = core / "ConfigurationWriterService.qml"
        service.write_text(service.read_text().replace(
            "    id: writer", "    id: writer\n    property string testLauncher: " + json.dumps(str(settings_unit)),
        ).replace('"/usr/bin/systemd-run"', "testLauncher"))
        cli = self.root / "bin/swayshellctl"
        cli.parent.mkdir()
        cli.write_text(
            "#!/usr/bin/python3\n"
            "import json, sys, time\n"
            "from pathlib import Path\n"
            "saved = Path(__file__).with_name('saved.json')\n"
            "if sys.argv[1:] == ['list', '--settings']:\n"
            "    print(json.dumps({'modules': [{'id': 'clock', 'name': 'Reloj', 'enabled': not saved.exists()}]}))\n"
            "elif sys.argv[1:] == ['apply', '--disable', 'clock']:\n"
            "    time.sleep(0.2)\n"
            "    saved.write_text(json.dumps(sys.argv[1:]))\n",
            encoding="utf-8",
        )
        warning = json.loads((ROOT / "i18n/es.json").read_text())["cli.sway_colors_failed"]
        with cli.open("a", encoding="utf-8") as stub:
            stub.write(
                "elif sys.argv[1:] == ['appearance', 'accent', '#aabbcc']:\n"
                f"    print({warning!r}, file=sys.stderr)\n"
                "else:\n"
                "    raise SystemExit(1)\n",
            )
        cli.chmod(0o700)
        capabilities = json.dumps({
            "foot": True, "terminal": True, "fzf": True, "manager": "fedora", "firmware": True, "mesa": True,
            "native_packages": True, "flatpak": False, "web_browser": False, "btop": False, "distribution": "fedora",
            "aur": False, "flathub": False, "thunar": True, "files_launch": True,
            "ai": {"antigravity": "", "claude": "installed", "grok": "", "codex": "", "hermes": "",
                   "chatgpt": ""},
            "gpus": ["AMD Radeon"], "zones": ["America/Mexico_City", "Europe/Madrid", "UTC"],
        })
        (menu / "maintenance.py").write_text(
            f"import sys\nprint('{json.dumps({'steam': True})}' if sys.argv[1:] == ['gaming'] else {capabilities!r})\n",
            encoding="utf-8",
        )
        disks = self.root / "lib/swayshell/disks.py"
        disks.parent.mkdir(parents=True)
        units = [
            dict(dispositivo="/dev/vda3", label="System", tipo="disco", montada=True, montaje="/",
                 total=253_900_000_000, libre=88_200_000_000, usado_pct=65.3, casi_llena=False),
            dict(dispositivo="/dev/sdb1", label="USB", tipo="usb", montada=False, montaje=None,
                 total=32_000_000_000, libre=None, usado_pct=None, casi_llena=False),
            dict(dispositivo="/dev/sdc1", label="Full", tipo="disco", montada=True, montaje="/mnt/full",
                 total=100_000_000_000, libre=1_000_000_000, usado_pct=99, casi_llena=True),
            dict(dispositivo="/dev/sr0", label="DVD", tipo="optico", montada=True, montaje="/mnt/dvd",
                 total=1_000_000_000, libre=100_000_000, usado_pct=90, casi_llena=True),
        ]
        disks.write_text(
            "import json, sys\nfrom pathlib import Path\n"
            f"marker = Path({str(self.root / 'mounted-device')!r})\n"
            f"units = {units!r}\n"
            "if sys.argv[1:] == ['mount', '/dev/sdb1']:\n"
            "    marker.touch()\n"
            "    print(json.dumps({'ok': True, 'montaje': '/media/USB Drive'}))\n"
            "elif sys.argv[1:] == ['list']:\n"
            "    print(json.dumps(units[:2] if marker.exists() else units))\n"
            "else:\n"
            "    raise SystemExit(1)\n",
            encoding="utf-8",
        )

        # Offscreen Qt lacks layer shell. Replace just the backdrop window and
        # keep the real popup anchor, forwarding, loader and dismissal logic.
        host = (ROOT / "shell/core/PanelHost.qml").read_text(encoding="utf-8")
        host = host.replace("import Quickshell.Wayland", "import QtTest\nimport qs.core")
        host = host.replace("PanelWindow {", "FloatingWindow {")
        start = host.index("        anchors { top:")
        end = host.index("        color: Theme.clear", start)
        host = host[:start] + "        implicitWidth: 800\n        implicitHeight: 600\n" + host[end:]
        host = host.replace(
            "    function close():",
            "    function press(key, modifiers = 0) { keys.keyClick(key, modifiers, 0); }\n"
            "    function click(item, x = item.width / 2, y = item.height / 2, button = Qt.LeftButton) { keys.mouseClick(item, x, y, button, 0, 0); }\n\n"
            "    function move(item, x = item.width / 2, y = item.height / 2) { keys.mouseMove(item, x, y, 0, 0, 0); }\n\n"
            "    function wheel(item, delta) { keys.mouseWheel(item, item.width / 2, item.height / 2, 0, 0, 0, delta, 0); }\n\n"
            "    function close():",
        )
        host = host.replace("        MouseArea {", "        TestEvent { id: keys }\n\n        MouseArea {", 1)
        (session / "ProbeHost.qml").write_text(host, encoding="utf-8")
        files = core / "FilesWindow.qml"
        files_host = files.read_text(encoding="utf-8")
        start = files_host.index("        anchors { top:")
        end = files_host.index("        color: Theme.clear", start)
        files_host = files_host[:start] + "        implicitWidth: 800\n        implicitHeight: 600\n" + files_host[end:]
        files.write_text(files_host.replace("import Quickshell.Wayland", "import QtTest")
                         .replace("PanelWindow {", "FloatingWindow {")
                         .replace("    function open(screen:", """    property alias testView: view
    property alias testBackdrop: outside
    property alias testPopup: popup
    function press(key) { keys.keyClick(key, 0, 0); }
    function click(item, x = item.width / 2, y = item.height / 2) {
        keys.mouseClick(item, x, y, Qt.LeftButton, 0, 0);
    }
    function open(screen:""")
                         .replace("        MouseArea {", "        TestEvent { id: keys }\n        MouseArea {\n            id: outside"),
                         encoding="utf-8")
        # QtTest sends keys, so expose the IME composition state in the copied input.
        panel = menu / "Panel.qml"
        panel.write_text(panel.read_text(encoding="utf-8").replace(
            'objectName: "menuSearch"', 'objectName: "menuSearch"\n                property string preeditText: ""',
        ).replace(
            "    id: panel", "    id: panel\n    property alias testMaintenance: maintenance",
            1,
        ), encoding="utf-8")
        (session / "shell.qml").write_text(
            QML_PROBE.replace("WIDGET_URL", json.dumps((menu / "Widget.qml").as_uri()))
            .replace("PANEL_URL", json.dumps((menu / "Panel.qml").as_uri())),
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
        try:
            result = subprocess.run(  # noqa: S603 - resolved Quickshell and local, fixed QML fixture
                [QS, "-p", str(session / "shell.qml"), "--no-color"],
                env=environment, text=True, capture_output=True, timeout=12,
            )
        except subprocess.TimeoutExpired as error:
            self.fail(f"Start menu probe timed out\n{error.stdout!r}\n{error.stderr!r}")
        output = result.stdout + result.stderr
        self.assertEqual(result.returncode, 0, output)
        self.assertIn("STARTMENU_PASSED lock,suspend,hibernate,logout,reboot,poweroff true", output)
        self.assertEqual(json.loads(cli.with_name("saved.json").read_text()), ["apply", "--disable", "clock"])
        self.assertIn("No se pudo abrir la aplicación.", output)
        for error in ("ReferenceError", "TypeError", "Binding loop", "Unable to assign"):
            self.assertNotIn(error, output)
        deadline = time.monotonic() + 3
        while not record.exists() and time.monotonic() < deadline:
            time.sleep(0.02)
        self.assertTrue(record.is_file(), output)
        self.assertEqual(json.loads(record.read_text(encoding="utf-8")), [literal])
        self.assertFalse(marker.exists())
        for action in ("install-web-apps", "install-flatpak", "install-messaging", "remove-flatpak", "remove-messaging"):
            self.assertFalse((self.root / f"{action}.args.json").exists(), action)
        for action, value in (("timezone", "America/Mexico_City"), ("install-packages", ""), ("remove-user-packages", ""),
                              ("steam", ""), ("task-manager", ""), ("shell-update", ""), ("add-flathub", "")):
            arguments = json.loads((self.root / f"{action}.args.json").read_text(encoding="utf-8"))
            self.assertIn("--expand-environment=no", arguments)
            self.assertIn(f"--setenv=XDG_CONFIG_HOME={self.root}", arguments)
            self.assertIn(f"--setenv=XDG_DATA_HOME={data_home}", arguments)
            self.assertEqual(arguments[arguments.index("--") + 1:], [
                "/usr/bin/foot", "-a", "swayshell-maintenance", "/usr/bin/python3", "-B",
                str(menu / "maintenance.py"), "run", "en", action, value,
            ])
        arguments = json.loads((self.root / "flatpak.args.json").read_text())
        self.assertEqual(arguments[-4:], ["run", "en", "install-component", "flatpak"])
        arguments = json.loads((self.root / "install-ai.args.json").read_text())
        self.assertEqual(arguments[arguments.index("--") + 1:], [
            "/usr/bin/foot", "-a", "swayshell-maintenance", "/usr/bin/python3", "-B",
            str(menu / "maintenance.py"), "run-floating", "en", "install-ai", "antigravity",
        ])
        arguments = json.loads((self.root / "system-information.args.json").read_text())
        self.assertEqual(arguments[-4:-1], ["run", "en", "system-information"])
        palette = json.loads(arguments[-1])
        self.assertEqual(set(palette), {"accent", "text", "muted"})
        for color in palette.values():
            self.assertRegex(color, r"^#[0-9a-fA-F]{6}$")
        self.assertEqual(palette["muted"], "#000000")
        arguments = json.loads((self.root / "files.args.json").read_text())
        command = arguments[arguments.index("--") + 1:]
        self.assertEqual(command[:2], ["/usr/bin/python3", "-B"])
        self.assertEqual(Path(command[2]).name, "gtk-appearance.py")
        self.assertEqual(command[3:], ["files", "/"])
        for name, expected in (("mounted", ["files", "/media/USB Drive"]), ("home", ["files"])):
            arguments = json.loads((self.root / f"{name}.args.json").read_text())
            self.assertEqual(arguments[arguments.index("--") + 4:], expected)


QML_PROBE = """
import QtQuick
import Quickshell
import qs.core

ShellRoot {
    id: root

    function findButton(item, value, field = "label") {
        if (item[field] === value)
            return item;
        for (const child of item.children) {
            const button = findButton(child, value, field);
            if (button)
                return button;
        }
        return null;
    }

    function searchGeometry(panel) {
        const search = findButton(panel, "menuSearch", "objectName");
        const pos = search.mapToItem(panel, 0, 0);
        return [pos.x, pos.y, search.width, search.height].join(",");
    }

    function selectedVisible(list) {
        const row = list.currentItem;
        return row && row.y >= list.contentY - 1 && row.y + row.height <= list.contentY + list.height + 1;
    }

    function require(condition, message) {
        if (!condition)
            throw new Error(message);
    }

    function checkConfirmation(action) {
        const panel = host.panelItem;
        const original = findButton(panel, action.label);
        const pos = original.mapToItem(panel, 0, 0);
        const clickX = pos.x + original.width / 2;
        const clickY = pos.y + original.height / 2;
        const height = panel.implicitHeight;
        const prior = power.executions.length;
        const key = action.id === "poweroff" ? Qt.Key_Enter : Qt.Key_Return;

        host.press(Qt.Key_Down);
        panel.activateSelection({isAutoRepeat: true});
        require(power.armedAction === "" && power.executions.length === prior, "repeat armed " + action.id);
        host.press(key);
        require(power.armedAction === action.id && power.executions.length === prior, "missing confirmation " + action.id);
        require(panel.implicitHeight === height, "confirmation resized the popup");

        const confirm = findButton(panel, "Confirm");
        const cancel = findButton(panel, "Cancel");
        require(!original.visible && confirm.visible && cancel.visible && cancel.focus && !confirm.focus,
            "confirmation must hide the action list and focus Cancel");
        require(confirm.mapToItem(panel, 0, 0).y >= pos.y + original.height,
            "Confirm overlaps a power action");
        host.click(panel, clickX, clickY);
        require(power.executions.length === prior, "a second click in the original row confirmed");
        host.press(key);
        require(power.armedAction === "" && power.executions.length === prior, "Enter should cancel");
        host.press(key);
        require(power.armedAction === "" && power.executions.length === prior, "Enter re-armed after cancel");

        host.click(original, original.width / 2, original.height / 2);
        require(power.armedAction === action.id, "mouse did not open confirmation");
        host.press(Qt.Key_Escape);
        require(host.isOpen && power.armedAction === "", "Escape should cancel inside Power");
        host.click(original, original.width / 2, original.height / 2);
        require(power.armedAction === action.id, "mouse did not re-open confirmation");
        host.press(Qt.Key_Tab);
        require(confirm.focus && !cancel.focus, "Tab did not focus Confirm");
        host.press(Qt.Key_Backtab, Qt.ShiftModifier);
        require(cancel.focus && !confirm.focus, "Shift-Tab did not focus Cancel");
        host.press(Qt.Key_Left);
        require(cancel.focus && power.armedAction === action.id, "Left on Cancel dismissed confirmation");
        host.press(Qt.Key_Right);
        require(confirm.focus, "Right did not focus Confirm");
        host.press(Qt.Key_Left);
        host.press(Qt.Key_Up);
        require(confirm.focus, "Up did not focus Confirm");
    }

    QtObject {
        id: appearance
        property bool running: false
        property string messageKey: ""
        property var writes: []
        function save(key, value) {
            writes.push(key + ":" + value);
            if (key === "panelMode") Theme.panelMode = value;
            else Theme.accentChoice = value;
        }
    }

    QtObject {
        id: power
        property bool available: false
        property bool hibernateAvailable: false
        property int hibernateChecks: 0
        property bool busy: false
        property string armedAction: ""
        property string message: ""
        property string lockReason: ""
        property var executions: []
        property QtObject wallpapers: QtObject {
            property bool running: false
            property bool loading: false
            property string messageKey: ""
            property var images: [{name: "Maple.png", path: "/images/Maple.png"}]
            property var calls: []
            function refresh() {}
            function run(action, args) {
                calls.push([action, ...args]);
                messageKey = action === "restore" ? "wallpaper.restored" : "wallpaper.saved";
            }
        }
        function refreshHibernate() { hibernateChecks++; }
        function can(action) {
            return action === "hibernate" ? hibernateAvailable : available && (action !== "lock" || !lockReason);
        }
        function needsConfirmation(action) { return action !== "lock"; }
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
    ConfigurationWriterService { id: settingsWriter }
    ConfigurationWriterService { id: appearanceProbe }
    TextMetrics { id: fallbackGlyph; font.family: Icons.iconFont; font.pixelSize: 24 }
    ProbeHost {
        id: host
        services: ({power: power, appearance: appearance, settingsWriter: settingsWriter, openFiles: screen => {
            host.close();
            filesWindow.open(screen);
        }})
    }

    FilesWindow { id: filesWindow }

    Timer {
        interval: 35
        repeat: true
        running: true
        property int phase: 0
        property int ticks: 0
        property int actionIndex: 1
        property double nextAt: 0
        property bool verifying: false
        property real menuHeight: 0
        property real menuWidth: 0
        property var originalZones: []

        onTriggered: {
            // QtTest key events can run a nested event loop during a step.
            if (verifying)
                return;
            verifying = true;
            try {
                verify();
            } catch (error) {
                console.error("STARTMENU_FAILED", phase, error);
                stop();
                Qt.callLater(() => Qt.exit(1));
            } finally {
                verifying = false;
            }
        }

        function verify() {
            const panel = host.panelItem;
            if (++ticks > 230)
                throw new Error("timed out");
            if (phase === 0 && widget.contractValid && widget.widget.tooltip === "Menú de inicio") {
                widget.widget.togglePanel();
                phase++;
            } else if (phase === 1 && host.isOpen && panel.pages.apps.length === 4 && panel.pages.modules.length) {
                root.require(panel.categories.map(entry => entry.id).join(",") ===
                    "apps,install,remove,gaming,update,appearance,modules,system,energy", "wrong Spanish root order");
                root.require(panel.pages.system.map(entry => entry.id).join(",") === "task-manager,system-information,shortcuts,defaults",
                    "System must contain Task Manager, Information, Shortcuts and Default Applications");
                root.require(panel.categories.find(entry => entry.id === "gaming").icon === "gamepad"
                    && Icons.glyph("gamepad"), "Gaming lacks its gamepad icon");
                const entries = panel.categories.concat(panel.pages.install, panel.pages.system);
                for (const [entry, icon] of Object.entries({install: "download", remove: "trash",
                    "install-packages": "package", "install-web-apps": "web", "install-flatpak": "flatpak",
                    "install-messaging": "chat", "task-manager": "cpu"})) {
                    root.require(entries.find(row => row.id === entry)?.icon === icon && Icons.nerd[icon] && Icons.unicode[icon],
                        entry + " lacks its dedicated icon");
                }
                for (const family of [Icons.nerd, Icons.unicode]) {
                    const set = ["download", "trash", "package", "web", "flatpak", "chat", "aur", "shell-update"];
                    root.require(new Set(set.map(id => family[id]).filter(Boolean)).size === set.length,
                        "maintenance glyphs are missing or shared");
                }
                Theme.iconSet = "unicode";
                for (const icon of ["download", "trash", "package", "web", "flatpak", "chat", "aur", "shell-update"]) {
                    fallbackGlyph.text = Icons.glyph(icon);
                    root.require(fallbackGlyph.tightBoundingRect.width > 0, "Unicode glyph has no painted bounds: " + icon);
                }
                Theme.iconSet = "auto";
                root.require(power.hibernateChecks === 1, "opening the menu did not refresh hibernation");
                root.require(panel.categories.every(entry => entry.icon && entry.submenu)
                    && root.findButton(panel, panel.categories[0].label)?.selected,
                    "missing icons, submenu affordances or initial selection: "
                    + panel.categories.map(entry => entry.id + ":" + root.findButton(panel, entry.label)?.selected));
                const normalHeight = menuHeight = panel.implicitHeight;
                menuWidth = panel.width;
                const searchGeometry = root.searchGeometry(panel);
                root.require(normalHeight <= panel.screen.height * Theme.menuMaxHeightRatio, "root menu is too tall");
                const list = root.findButton(panel, "menuList", "objectName");
                list.forceLayout();
                root.require(list.contentHeight <= list.height + 1, "root rows do not all fit");
                const system = root.findButton(panel, "system", "objectName");
                const energy = root.findButton(panel, "energy", "objectName");
                const lastRowGap = energy.mapToItem(list, 0, 0).y - system.mapToItem(list, 0, system.height).y;
                const rootRowsHeight = panel.categories.length * Theme.menuRowHeight
                    + (panel.categories.length - 1) * Theme.menuRowSpacing;
                root.require(Math.abs(lastRowGap - panel.rowSpacing) <= 1 && panel.rootRowsHeight === rootRowsHeight,
                    "Power must follow System with standard row spacing");
                host.move(system, system.width / 2, 1);
                host.move(system);
                root.require(system.selected && list.currentIndex === 7, "mouse motion did not select System");
                host.press(Qt.Key_Down);
                root.require(energy.selected && !system.selected, "keyboard did not take over pointer selection");
                panel.setPage("root");
                root.require(list.currentIndex === 0 && !system.selected, "a stationary pointer stole page selection");
                host.move(system, system.width / 2 + 2, system.height / 2);
                root.require(system.selected, "pointer did not take over again after moving");
                for (const key of [Qt.Key_T, Qt.Key_E, Qt.Key_X, Qt.Key_T, Qt.Key_O])
                    host.press(key);
                root.require(panel.matches.length === 3
                    && panel.matches.filter(match => match.parentLabel === "Aplicaciones").length === 2
                    && panel.matches.some(match => match.parentLabel === "Sistema › Predeterminadas")
                    && panel.implicitHeight === normalHeight, "root search missed apps or changed the menu height");
                host.press(Qt.Key_Escape);
                root.require(host.isOpen && !panel.filtering && panel.implicitHeight === normalHeight,
                    "Escape did not reset the search");
                host.press(Qt.Key_Right);
                root.require(panel.page === "apps" && root.searchGeometry(panel) === searchGeometry
                    && panel.implicitHeight === normalHeight,
                    "Apps did not open with Right or search resized");
                list.forceLayout();
                root.require(list.contentHeight < list.height, "short lists should leave space below their rows");
                host.press(Qt.Key_Escape);
                root.require(panel.page === "root" && root.findButton(panel, "Aplicaciones")?.selected,
                    "Escape did not return to Apps");
                host.press(Qt.Key_Backspace);
                host.click(panel, panel.width / 2, Theme.menuPadding, Qt.BackButton);
                root.require(host.isOpen && panel.page === "root", "back gesture dismissed the root");
                panel.setPage("timezone");
                root.require(root.searchGeometry(panel) === searchGeometry && panel.implicitHeight === normalHeight,
                    "timezone changed menu geometry");
                host.press(Qt.Key_U);
                host.press(Qt.Key_Backspace);
                root.require(panel.page === "timezone" && !panel.filtering, "Backspace did not edit the query");
                host.press(Qt.Key_Backspace);
                root.require(panel.page === "update", "Backspace did not return to Update");
                panel.setPage("energy");
                root.require(panel.page === "energy" && panel.powerActions.map(entry => entry.id).join(",") ===
                    "lock,suspend,hibernate,logout,reboot,poweroff", "unavailable hibernation lost its row");
                power.available = true;
                host.press(Qt.Key_Down);
                host.press(Qt.Key_Down);
                const hibernate = root.findButton(panel, "hibernate", "objectName");
                const suspend = root.findButton(panel, "suspend", "objectName");
                root.require(hibernate?.selected && hibernate.opacity < 1 && hibernate.detail === ""
                    && !root.findButton(hibernate, "No disponible", "text")
                    && panel.statusMessage.includes("hibernación"), "missing hibernation selection or reason");
                const title = root.findButton(hibernate, hibernate.label, "text");
                const glyph = root.findButton(hibernate, hibernate.icon, "text");
                const suspendTitle = root.findButton(suspend, suspend.label, "text");
                const suspendGlyph = root.findButton(suspend, suspend.icon, "text");
                root.require(hibernate.contextLabel === "" && suspend.opacity === 1
                    && hibernate.height === suspend.height && hibernate.height === Theme.menuRowHeight * panel.rowScale,
                    "unavailable hibernation without context must have normal row height");
                root.require(panel.unscaledRowHeight({reason: "Unavailable"}) === Theme.menuRowHeight,
                    "an explicit unavailability reason must keep the normal row height");
                root.require(title && suspendTitle && title.x === suspendTitle.x
                    && Math.abs(title.y + title.height / 2 - hibernate.height / 2) <= 1
                    && Math.abs(title.y - suspendTitle.y) <= 1,
                    "the hibernation title must align with the title of an available action");
                root.require(glyph && suspendGlyph && glyph.x === suspendGlyph.x
                    && Math.abs(glyph.y + glyph.height / 2 - hibernate.height / 2) <= 1
                    && Math.abs(glyph.y - suspendGlyph.y) <= 1,
                    "the hibernation icon must align with the icon of an available action");
                host.press(Qt.Key_Return);
                root.require(!power.armedAction && !power.executions.length, "Enter triggered unavailable hibernation");
                for (const key of [Qt.Key_H, Qt.Key_I, Qt.Key_B])
                    host.press(key);
                root.findButton(panel, "menuList", "objectName").forceLayout();
                const match = root.findButton(panel, "hibernate", "objectName");
                root.require(match?.contextLabel === "Energía" && match.height === Theme.menuDetailHeight * panel.rowScale,
                    "the unavailable hibernation search result must keep two lines for its context");
                const context = root.findButton(match, match.contextLabel, "text");
                const matchTitle = root.findButton(match, match.label, "text");
                root.require(context?.visible && context.y >= matchTitle.y + matchTitle.height
                    && match.detail === "" && !root.findButton(match, "No disponible", "text")
                    && panel.statusMessage.includes("hibernación"), "the search result must show context and reason");
                host.press(Qt.Key_Escape);
                power.available = false;
                for (const entry of panel.powerActions)
                    root.require(panel.menuEntries.some(row => row.id === entry.id) && !panel.interactive(entry),
                        "unavailable action missing or enabled: " + entry.id);
                root.require(root.searchGeometry(panel) === searchGeometry && !root.findButton(panel, "Volver"),
                    "Power changed search geometry or kept the Back button");
                nextAt = Date.now() + 150;
                phase = 10;
            } else if (phase === 10 && Date.now() >= nextAt) {
                const lock = root.findButton(panel, "lock", "objectName");
                host.click(lock, lock.width / 2, lock.height / 2, Qt.ForwardButton);
                root.require(panel.page === "energy", "the forward mouse button navigated back");
                host.click(lock, lock.width / 2, lock.height / 2, Qt.BackButton);
                nextAt = Date.now() + 150;
                phase = 11;
            } else if (phase === 11 && Date.now() >= nextAt) {
                root.require(panel.page === "root" && root.findButton(panel, "Energía")?.selected,
                    "mouse did not return to Power");
                for (const key of [Qt.Key_R, Qt.Key_E, Qt.Key_L, Qt.Key_O, Qt.Key_J])
                    host.press(key);
                root.require(panel.matches.length === 1 && panel.matches[0].parentLabel === "Módulos",
                    "root search missed module toggles");
                const moduleRow = root.findButton(panel, "clock", "objectName");
                root.require(moduleRow?.switchVisible && moduleRow.switchChecked, "enabled module lacks its switch");
                host.click(moduleRow, moduleRow.width - Theme.menuRowInset - Theme.labelFontSize, moduleRow.height / 2);
                root.require(panel.page === "modules" && !panel.filtering,
                    "module search result did not open Modules");
                root.require(panel.height === menuHeight && panel.width === menuWidth
                    && root.findButton(panel, "menuSearch", "objectName").visible, "Modules changed menu geometry");
                const clock = panel.menuEntries[0];
                root.require(clock.module.enabled, "module snapshot not loaded");
                root.require(panel.menuEntries.length === 1
                    && !panel.interactive(clock) && panel.statusMessage === I18n.t("settings.working"),
                    "module toggle did not immediately lock the write");
                panel.activate(clock); // A rapid second activation must not enqueue another write.
                phase = 21;
            } else if (phase === 21 && panel?.pages.modules[0]?.module.enabled === false
                && panel.interactive(panel.menuEntries[0])) {
                root.require(panel.menuEntries.length === 1 && panel.statusMessage === I18n.t("settings.saved"),
                    "module save did not refresh the snapshot");
                panel.activate(panel.menuEntries[0]); // The fixture rejects enabling clock.
                phase = 30;
            } else if (phase === 30 && settingsWriter.messageKey === "settings.apply_failed"
                && panel.interactive(panel.menuEntries[0])) {
                const clock = root.findButton(panel, "clock", "objectName");
                root.require(!clock.Accessible.checked && panel.statusMessage === I18n.t("settings.apply_failed"),
                    "failed module save did not restore the toggle and expose the error");
                settingsWriter.testLauncher += "-missing";
                panel.activate(panel.menuEntries[0]);
                phase = 32;
            } else if (phase === 32 && !settingsWriter.running && settingsWriter.messageKey === "settings.apply_failed"
                && panel.interactive(panel.menuEntries[0])) {
                root.require(panel.statusMessage === I18n.t("settings.apply_failed"),
                    "failure to start the writer did not release the toggle and expose the error");
                appearanceProbe.save("accent", "#aabbcc");
                phase = 22;
            } else if (phase === 22 && !appearanceProbe.running) {
                root.require(appearanceProbe.messageKey === "cli.sway_colors_failed",
                    "successful appearance write did not surface the Sway color warning");
                panel.back();
                panel.activate(panel.menuEntries.find(entry => entry.id === "apps"));
                root.require(panel.page === "apps", "Apps did not open");
                for (const key of [Qt.Key_T, Qt.Key_E, Qt.Key_X, Qt.Key_T, Qt.Key_O])
                    host.press(key);
                phase = 2;
            } else if (phase === 2 && panel?.matches.length === 2) {
                host.press(Qt.Key_Down);
                host.press(Qt.Key_Up);
                host.press(Qt.Key_Down);
                host.press(Qt.Key_Return);
                phase++;
            } else if (phase === 3 && host.isOpen && panel.localMessage === "startmenu.launch_failed") {
                host.press(Qt.Key_Return);
                phase++;
            } else if (phase === 4 && !host.isOpen) {
                I18n.language = "en";
                if (widget.widget.tooltip === "Start menu") {
                    power.available = true;
                    power.hibernateAvailable = true;
                    widget.widget.togglePanel();
                    phase++;
                }
            } else if (phase === 5 && host.isOpen && panel.pages.apps.length === 4) {
                root.require(panel.page === "root", "reopening did not reset navigation");
                root.require(panel.categories.map(entry => entry.id).join(",") ===
                    "apps,install,remove,gaming,update,appearance,modules,system,energy", "wrong English root order");
                root.require(power.hibernateChecks === 2 && panel.powerActions.some(entry => entry.id === "hibernate"),
                    "reopening did not refresh or expose supported hibernation");
                panel.activate(panel.menuEntries.find(entry => entry.id === "appearance"));
                root.require(panel.page === "appearance" && panel.height === menuHeight && panel.width === menuWidth
                    && root.findButton(panel, "menuSearch", "objectName").visible, "Appearance changed menu geometry");
                host.press(Qt.Key_Return);
                root.require(Theme.light, "Theme did not toggle on the open panel");
                host.press(Qt.Key_Down);
                host.press(Qt.Key_Return);
                root.require(panel.page === "accents" && panel.menuEntries.length === 6, "accent list missing");
                host.press(Qt.Key_Down);
                host.press(Qt.Key_Return);
                root.require(Theme.accentChoice === "blue" && appearance.writes.join(",") ===
                    "panelMode:light,accent:blue", "appearance arguments changed");
                const blue = root.findButton(panel, panel.menuEntries[1].label);
                root.require(blue?.selected && blue.detail === "✓", "appearance update changed the selection");
                host.press(Qt.Key_Left);
                host.press(Qt.Key_Down);
                host.press(Qt.Key_Down);
                host.press(Qt.Key_Return);
                root.require(panel.page === "style" && panel.menuEntries.length === 2, "style list missing");
                host.press(Qt.Key_Down);
                host.press(Qt.Key_Return);
                root.require(appearance.writes.join(",") === "panelMode:light,accent:blue,style:gotas",
                    "style arguments changed");
                host.press(Qt.Key_Left);
                host.press(Qt.Key_Down);
                host.press(Qt.Key_Down);
                host.press(Qt.Key_Return);
                root.require(panel.page === "bgcolor", "background color page missing");
                root.require(panel.customEntries.length === 0, "custom entry without a value");
                host.press(Qt.Key_Left);
                panel.activate(panel.menuEntries.find(entry => entry.id === "wallpapers"));
                root.require(panel.page === "wallpapers" && panel.height === menuHeight, "Wallpapers changed menu geometry");
                panel.activate(panel.menuEntries.find(entry => entry.id === "wallpaper-target"));
                panel.activate(panel.menuEntries.find(entry => entry.id === "both"));
                panel.back();
                panel.activate(panel.menuEntries.find(entry => entry.id === "wallpaper-mode"));
                panel.activate(panel.menuEntries.find(entry => entry.id === "fit"));
                panel.back();
                panel.activate(panel.menuEntries.find(entry => entry.id === "wallpaper-image"));
                panel.activate(panel.menuEntries[0]);
                root.require(panel.statusMessage === "Wallpaper saved.", "Wallpaper result did not reach the footer");
                panel.activate(panel.menuEntries.find(entry => entry.id === "wallpaper-file"));
                root.findButton(panel, "menuSearch", "objectName").text = "~/Pictures/-fall colors.png";
                host.press(Qt.Key_Return);
                panel.back();
                panel.back();
                panel.activate(panel.menuEntries.find(entry => entry.id === "wallpaper-restore"));
                root.require(JSON.stringify(power.wallpapers.calls) === JSON.stringify([
                    ["apply", "both", "fit", "/images/Maple.png"],
                    ["apply", "both", "fit", "~/Pictures/-fall colors.png"],
                    ["restore", "both", "fit", ""]
                ]), "Wallpaper selections did not reach the service");
                panel.back();
                host.press(Qt.Key_Left);
                panel.activate(panel.menuEntries.find(entry => entry.id === "energy"));
                power.lockReason = "wallpaper.lock_tools_missing";
                root.require(!panel.interactive(panel.menuEntries[0])
                    && panel.statusMessage === "Locking the session requires swaylock and pgrep.",
                    "Missing lock tools did not disable Lock and show its reason");
                power.lockReason = "";
                const lock = root.findButton(panel, "Lock");
                host.click(lock, lock.width / 2, lock.height / 2);
                root.require(power.executions.join(",") === "lock" && !power.armedAction, "Lock is not single-click");
                phase++;
            } else if (phase === 6 && Date.now() >= nextAt) {
                root.checkConfirmation(panel.powerActions[actionIndex]);
                nextAt = Date.now() + 425;
                phase++;
            } else if (phase === 7 && Date.now() >= nextAt) {
                const action = panel.powerActions[actionIndex];
                const key = action.id === "poweroff" ? Qt.Key_Enter : Qt.Key_Return;
                panel.activateSelection({isAutoRepeat: true});
                root.require(power.armedAction === action.id && power.executions.length === actionIndex,
                    "auto-repeat confirmed " + action.id);
                host.press(key);
                root.require(!power.armedAction && power.executions[actionIndex] === action.id,
                    "Enter did not confirm " + action.id);
                host.press(key);
                root.require(!power.armedAction, "Enter re-armed after confirming " + action.id);
                nextAt = Date.now() + 425;
                phase = ++actionIndex < panel.powerActions.length ? 6 : 8;
            } else if (phase === 8) {
                host.press(Qt.Key_Escape);
                root.require(panel.page === "root" && host.isOpen, "Escape did not return to the root");
                const search = root.findButton(panel, "menuSearch", "objectName");
                search.preeditText = "あ";
                root.require(!search.text, "the search must contain only IME composition");
                host.press(Qt.Key_Escape);
                root.require(panel.page === "root" && host.isOpen, "Escape dismissed the root during IME composition");
                search.preeditText = "";
                host.press(Qt.Key_Escape);
                nextAt = Date.now() + 150;
                phase++;
            } else if (phase === 9 && Date.now() >= nextAt) {
                root.require(!host.isOpen, "Escape did not dismiss the unfiltered root");
                widget.widget.togglePanel();
                phase = 12;
            } else if (phase === 12 && host.isOpen && panel.maintenanceData.zones?.length === 3) {
                for (const key of [Qt.Key_D, Qt.Key_R, Qt.Key_I, Qt.Key_V, Qt.Key_E, Qt.Key_R, Qt.Key_S])
                    host.press(key);
                host.press(Qt.Key_Return);
                root.require(panel.page === "drivers" && panel.menuEntries[0].label === "AMD Radeon",
                    "root search missed Drivers or the driver view missed the GPU");
                host.press(Qt.Key_Left);
                root.require(panel.page === "update" && panel.menuEntries.map(entry => entry.id).join(",") ===
                    "shell-update,system-upgrade,timezone,drivers,firmware", "wrong Update entries");
                host.press(Qt.Key_Up);
                host.press(Qt.Key_Return);
                root.require(panel.page === "timezone" && panel.menuEntries.length === 3, "missing time zone picker");
                originalZones = panel.maintenanceData.zones;
                panel.testMaintenance.data = Object.assign({}, panel.maintenanceData,
                    {zones: originalZones.concat(Array.from({length: 24}, (_, i) => "Test/Zone_" + i))});
                panel.setPage("timezone");
                const list = root.findButton(panel, "menuList", "objectName");
                list.forceLayout();
                root.require(panel.implicitHeight === menuHeight && list.contentHeight > list.height,
                    "an overflowing list resized the menu");
                const middle = root.findButton(panel, "Test/Zone_1", "objectName");
                host.move(middle, middle.width / 2 - 2, middle.height / 2);
                host.move(middle);
                const selected = list.currentIndex;
                root.require(selected > 1, "pointer did not select the middle of the long list");
                host.wheel(list, -120);
                root.require(list.currentIndex === selected && list.contentY > list.originY,
                    "scrolling under a stationary pointer changed a still visible selection: "
                    + selected + " -> " + list.currentIndex + ", y=" + list.contentY);
                host.wheel(list, -960);
                nextAt = Date.now() + 450;
                phase = 27;
            } else if (phase === 27 && Date.now() >= nextAt) {
                const list = root.findButton(panel, "menuList", "objectName");
                root.require(list.contentY > list.originY && root.selectedVisible(list),
                    "wheel did not keep selection visible: y=" + list.contentY + " origin=" + list.originY
                    + " moving=" + list.moving + " index=" + list.currentIndex + " rowY=" + list.currentItem?.y);
                for (let i = 0; i < panel.menuEntries.length; i++)
                    host.press(Qt.Key_Down);
                list.forceLayout();
                root.require(list.currentIndex === panel.menuEntries.length - 1 && root.selectedVisible(list),
                    "arrow keys did not bring the last selected row into view");
                panel.testMaintenance.data = Object.assign({}, panel.maintenanceData, {zones: originalZones});
                panel.setPage("timezone");
                for (const key of [Qt.Key_M, Qt.Key_E, Qt.Key_X, Qt.Key_I, Qt.Key_C, Qt.Key_O])
                    host.press(key);
                root.require(panel.matches.length === 1 && panel.matches[0].id === "America/Mexico_City",
                    "time zone search did not select Mexico City");
                host.press(Qt.Key_Return);
                phase = 13;
            } else if (phase === 13 && !host.isOpen) {
                widget.widget.togglePanel();
                phase = 14;
            } else if (phase === 14 && host.isOpen && panel.maintenanceData.terminal) {
                root.require(root.findButton(panel, "menuList", "objectName").currentIndex === 0,
                    "a stationary pointer stole the selection on reopen");
                panel.activate(panel.menuEntries.find(entry => entry.id === "install"));
                root.require(panel.page === "install" && panel.menuEntries.map(entry => entry.id).join(",") ===
                    "install-packages,install-web-apps,install-flatpak,install-messaging,compatibility,ai", "wrong Fedora Install subentries");
                for (const [index, label, warning] of [[1, "Web apps", "Chromium"],
                         [2, "Flatpak", "Flatpak"], [3, "Messaging", "Flatpak"]]) {
                    const row = root.findButton(panel, label);
                    const point = row.mapToItem(panel, row.width / 2, row.height / 2);
                    host.click(panel, point.x, point.y);
                    root.require(!panel.interactive(panel.menuEntries[index])
                        && row.selected && row.opacity < 1 && row.detail === "",
                        label + " must be selectable and visibly unavailable");
                    host.press(Qt.Key_Return);
                    root.require(panel.statusMessage.includes(warning) && !panel.testMaintenance.launching
                        && panel.implicitHeight === menuHeight,
                        label + " must show its dependency warning without launching a terminal");
                }
                panel.testMaintenance.data = Object.assign({}, panel.maintenanceData,
                    {flatpak: true, flathub: false, fzf: false});
                const flatpakIndex = panel.menuEntries.findIndex(entry => entry.id === "install-flatpak");
                const addFlathub = panel.menuEntries.find(entry => entry.id === "add-flathub");
                panel.setPage("install", flatpakIndex);
                const flatpakRow = root.findButton(panel, "install-flatpak", "objectName");
                root.require(flatpakIndex >= 0 && flatpakRow.selected && flatpakRow.opacity < 1 && !flatpakRow.detail
                    && panel.statusMessage === I18n.t("startmenu.flathub_missing")
                    && panel.interactive(addFlathub), "missing Flathub must dim Flatpak and offer setup without fzf");
                panel.testMaintenance.data = Object.assign({}, panel.maintenanceData, {fzf: true});
                const messaging = panel.menuEntries.find(entry => entry.id === "install-messaging");
                for (const web of [true, false]) {
                    panel.testMaintenance.data = Object.assign({}, panel.maintenanceData,
                        {flatpak: !web, flathub: !web, web_browser: web});
                    root.require(panel.interactive(messaging), "Messaging must work with either backend");
                    panel.activate(messaging);
                    root.require(panel.page === "install-messaging"
                        && panel.menuEntries.filter(entry => panel.interactive(entry)).map(entry => entry.id).join(",")
                            === (web ? "whatsapp" : "telegram,signal,element"),
                        "Messaging did not disable only the apps with a missing backend");
                    panel.back();
                }
                panel.testMaintenance.data = Object.assign({}, panel.maintenanceData,
                    {distribution: "arch", manager: "arch", flatpak: true, flathub: true, aur: true, web_browser: true});
                root.require(panel.menuEntries.map(entry => entry.id).join(",") ===
                    "install-packages,install-web-apps,install-flatpak,install-aur,install-messaging,compatibility,ai",
                    "Arch with an AUR helper must keep Flatpak");
                root.require(panel.interactive(panel.menuEntries[2]) && panel.interactive(panel.menuEntries[3]),
                    "Flatpak and AUR must both be usable on Arch when available");
                panel.testMaintenance.data = Object.assign({}, panel.maintenanceData, {aur: false});
                root.require(panel.menuEntries.map(entry => entry.id).join(",") ===
                    "install-packages,install-web-apps,install-flatpak,install-aur,install-messaging,compatibility,ai"
                    && !panel.interactive(panel.menuEntries[3]), "Arch without a helper must keep AUR disabled");
                host.press(Qt.Key_Escape);
                root.require(panel.page === "root" && host.isOpen, "Escape did not leave Install");
                panel.activate(panel.menuEntries.find(entry => entry.id === "install"));
                host.press(Qt.Key_Return);
                phase = 15;
            } else if (phase === 15 && !host.isOpen) {
                widget.widget.togglePanel();
                phase = 16;
            } else if (phase === 16 && host.isOpen && panel.maintenanceData.terminal) {
                panel.activate(panel.menuEntries.find(entry => entry.id === "remove"));
                root.require(panel.page === "remove" && panel.menuEntries.map(entry => entry.id).join(",") ===
                    "remove-packages,remove-web-apps,remove-flatpak,remove-messaging", "wrong Remove subentries");
                for (const [index, label] of [[2, "Flatpak"]]) {
                    panel.setPage("remove", index);
                    const row = root.findButton(panel, label);
                    root.require(!panel.interactive(panel.menuEntries[index])
                        && row?.opacity < 1 && row.detail === "", label + " removal must be unavailable");
                    host.press(Qt.Key_Return);
                    root.require(!panel.testMaintenance.launching, label + " removal launched a terminal");
                }
                panel.activate(panel.menuEntries[3]);
                root.require(panel.page === "remove-messaging"
                    && panel.interactive(panel.menuEntries.find(entry => entry.id === "whatsapp")),
                    "WhatsApp removal requires an installed browser");
                panel.setPage("remove");
                host.press(Qt.Key_Return);
                root.require(panel.page === "remove-packages" && panel.menuEntries.map(entry => entry.id).join(",") ===
                    "remove-user-packages,remove-all-packages" && root.findButton(panel, "Installed by you")?.selected,
                    "user-installed packages are not selected by default");
                host.click(panel, panel.width / 2, Theme.menuPadding, Qt.BackButton);
                root.require(panel.page === "remove" && root.findButton(panel, "Packages")?.selected,
                    "mouse Back did not go up one level");
                host.press(Qt.Key_Backspace);
                root.require(panel.page === "root" && host.isOpen, "Backspace did not leave Remove");
                panel.activate(panel.menuEntries.find(entry => entry.id === "remove"));
                host.press(Qt.Key_Return);
                host.press(Qt.Key_Return);
                phase = 17;
            } else if (phase === 17 && !host.isOpen) {
                widget.widget.togglePanel();
                phase = 18;
            } else if (phase === 18 && host.isOpen && panel.maintenanceData.terminal) {
                panel.activate(panel.menuEntries.find(entry => entry.id === "gaming"));
                phase = 19;
            } else if (phase === 19 && host.isOpen && panel.interactive(panel.menuEntries[0])) {
                const last = panel.menuEntries[panel.menuEntries.length - 1];
                root.require(panel.page === "gaming" && last.id === "lutris"
                    && panel.menuEntries.length === 2
                    && !panel.menuEntries.some(entry => entry.id === "umu-launcher" || entry.id === "proton-ge"),
                    "gaming must list only Steam and Lutris");
                host.press(Qt.Key_Return);
                phase = 20;
            } else if (phase === 20 && !host.isOpen) {
                widget.widget.togglePanel();
                phase = 23;
            } else if (phase === 23 && host.isOpen && panel.maintenanceData.foot) {
                panel.setPage("system");
                const task = root.findButton(panel, "task-manager", "objectName");
                root.require(task?.opacity < 1 && task.detail === "" && panel.statusMessage.includes("btop"),
                    "missing btop was not reported");
                host.press(Qt.Key_Return);
                root.require(!panel.testMaintenance.launching, "missing btop launched a terminal");
                panel.testMaintenance.data = Object.assign({}, panel.maintenanceData, {btop: true});
                panel.activate(panel.menuEntries.find(entry => entry.id === "task-manager"));
                phase = 24;
            } else if (phase === 24 && !host.isOpen) {
                widget.widget.togglePanel();
                phase = 25;
            } else if (phase === 25 && host.isOpen && panel.maintenanceData.foot) {
                panel.setPage("update");
                const update = panel.menuEntries[0];
                const row = root.findButton(panel, "Update swayshell");
                const title = root.findButton(row, row.label, "text");
                root.require(update.icon === "shell-update" && !panel.interactive(update)
                    && row.opacity < 1 && row.detail === "" && title && !title.truncated
                    && panel.statusMessage.includes("Git checkout"),
                    "Update swayshell must be visibly unavailable without a Git checkout");
                panel.testMaintenance.data = Object.assign({}, panel.maintenanceData,
                    {shell_update: true, terminal: false});
                root.require(panel.interactive(update), "Update swayshell must not require sudo");
                panel.activate(update);
                phase = 28;
            } else if (phase === 28 && !host.isOpen) {
                widget.widget.togglePanel();
                phase = 29;
            } else if (phase === 29 && host.isOpen) {
                panel.setPage("system");
                const information = panel.menuEntries.find(entry => entry.id === "system-information");
                root.require(information?.label === "Information",
                    "Information is missing from System");
                panel.testMaintenance.data = Object.assign({}, panel.maintenanceData, {fastfetch: true, foot: true});
                panel.activate(information);
                phase = 49;
            } else if (phase === 49 && !host.isOpen) {
                widget.widget.togglePanel();
                phase = 50;
            } else if (phase === 50 && host.isOpen && panel.maintenanceData.foot) {
                panel.testMaintenance.data = Object.assign({}, panel.maintenanceData, {flatpak: true, flathub: false});
                panel.setPage("install");
                panel.activate(panel.menuEntries.find(entry => entry.id === "add-flathub"));
                phase = 31;
            } else if (phase === 31 && !host.isOpen) {
                widget.widget.togglePanel();
                phase = 40;
            } else if (phase === 40 && host.isOpen && panel.maintenanceData.terminal) {
                panel.testMaintenance.data = Object.assign({}, panel.maintenanceData,
                    {flatpak: false, component_install: true});
                panel.setPage("install");
                const row = root.findButton(panel, "install-flatpak", "objectName");
                root.require(row && row.opacity < 1 && row.interactive, "missing Flatpak must be dimmed and installable");
                host.click(row);
                phase = 41;
            } else if (phase === 41 && !host.isOpen) {
                widget.widget.togglePanel();
                phase = 42;
            } else if (phase === 42 && host.isOpen && panel.maintenanceData.terminal) {
                panel.setPage("install");
                panel.activate(panel.menuEntries.find(entry => entry.id === "ai"));
                root.require(panel.page === "ai" && panel.menuEntries.map(entry => entry.label).join(",") ===
                    "Google (Antigravity),Claude,Grok,Codex,Hermes,ChatGPT", "wrong AI entries");
                panel.setPage("ai", 5);
                phase = 55;
            } else if (phase === 55 && !panel.testMaintenance.loading) {
                const row = root.findButton(panel, "chatgpt", "objectName");
                if (!row)
                    return;
                if (panel.maintenanceData.ai.chatgpt === "") {
                    root.require(row.interactive && row.opacity === 1,
                        "ChatGPT must be installable when the helper reports DNF support");
                    panel.testMaintenance.data = Object.assign({}, panel.maintenanceData, {ai: Object.assign(
                        {}, panel.maintenanceData.ai, {chatgpt: "startmenu.ai_dnf_required"})});
                    return;
                }
                root.require(row.selected && row.opacity < 1 && !row.interactive, "ChatGPT must be selectable and dimmed");
                host.press(Qt.Key_Return);
                root.require(host.isOpen && panel.statusMessage === I18n.t("startmenu.ai_dnf_required"),
                    "ChatGPT must explain the missing adapter");
                host.press(Qt.Key_Escape);
                root.require(panel.page === "install" && panel.visibleEntries[
                    root.findButton(panel, "menuList", "objectName").currentIndex].id === "ai",
                    "AI must return to Install");
                host.press(Qt.Key_Return);
                phase = 56;
            } else if (phase === 56 && !panel.testMaintenance.loading) {
                const claude = root.findButton(panel, "claude", "objectName");
                root.require(claude && claude.detail === "Installed" && !claude.interactive,
                    "an installed AI tool must show its status");
                host.press(Qt.Key_Return);
                phase = 57;
            } else if (phase === 57 && !host.isOpen) {
                widget.widget.togglePanel();
                phase = 58;
            } else if (phase === 58 && host.isOpen && panel.maintenanceData.terminal) {
                root.require(!panel.categories.some(entry => entry.id === "thispc"), "Files must not be a root entry");
                panel.setPage("apps");
                root.require(panel.menuEntries[0].id === "thispc" && panel.menuEntries[0].label === "Files",
                    "Files must lead Applications");
                host.press(Qt.Key_Return);
                phase = 43;
            } else if (phase === 43 && filesWindow.isOpen && !filesWindow.testView.service.busy
                && filesWindow.testView.service.units.length === 4) {
                const view = filesWindow.testView;
                const popup = filesWindow.testPopup;
                const outside = filesWindow.testBackdrop;
                root.require(!host.isOpen && Math.abs(popup.anchor.rect.x * 2 + popup.width - outside.width) <= 1
                    && Math.abs(popup.anchor.rect.y * 2 + popup.height - outside.height) <= 1, "Files is not centered");
                const system = root.findButton(view, "/dev/vda3", "device");
                const usb = root.findButton(view, "/dev/sdb1", "device");
                const full = root.findButton(view, "/dev/sdc1", "device");
                const dvd = root.findButton(view, "/dev/sr0", "device");
                if (!usb || usb.x === 0)
                    return; // Grid positions its delegates during the next layout pass.
                root.require(system && usb && full && system.x < usb.x && usb.x < full.x && system.y === full.y,
                    "drives must be a grid " + JSON.stringify([view.width, outside.width,
                        [system, usb, full].map(card => card && [card.x, card.y, card.width, card.parent.columns])]));
                root.require(system.capacity === "88.2 GB free of 253.9 GB", "English capacity is wrong");
                root.require(system.usage === "88.2 GB free of 253.9 GB · 65.3% used", "English usage is wrong");
                root.require(view.formatBytes(750000000) === "750.0 MB" && view.formatBytes(1000000000) === "1.0 GB"
                    && view.formatBytes(1000000000000) === "1.0 TB", "capacity units must use decimal thresholds");
                I18n.language = "es";
                root.require(system.capacity === "88,2 GB libres de 253,9 GB", "Spanish capacity is wrong");
                root.require(system.usage === "88,2 GB libres de 253,9 GB · 65,3 % usado", "Spanish usage is wrong");
                I18n.language = "en";
                const bar = root.findButton(full, "filesUsage", "objectName");
                root.require(bar && bar.visible && Qt.colorEqual(bar.color, Theme.critical), "full drive bar must use critical");
                const normalBar = root.findButton(system, "filesUsage", "objectName");
                const warningBar = root.findButton(dvd, "filesUsage", "objectName");
                root.require(normalBar.height >= 6 && Qt.colorEqual(normalBar.color, Theme.accent), "normal drive bar is wrong");
                root.require(Qt.colorEqual(warningBar.color, Theme.warning), "90 percent must still use warning");
                root.require(system.driveIcon === "drive" && usb.driveIcon === "usb-drive" && dvd.driveIcon === "optical-drive",
                    "drive icons must distinguish internal, removable and optical units");
                root.require(view.selection === -1, "Files must open without a selection");
                filesWindow.press(Qt.Key_Down);
                filesWindow.press(Qt.Key_Right);
                root.require(view.selectedDevice === "/dev/sdb1", "arrow keys did not select the second drive");
                filesWindow.press(Qt.Key_Escape);
                phase = 44;
            } else if (phase === 44 && !filesWindow.isOpen) {
                filesWindow.open(Quickshell.screens[0]);
                phase = 45;
            } else if (phase === 45) {
                filesWindow.click(filesWindow.testBackdrop, 2, 2);
                phase = 46;
            } else if (phase === 46 && !filesWindow.isOpen) {
                filesWindow.open(Quickshell.screens[0]);
                phase = 47;
            } else if (phase === 47 && filesWindow.testView.service.loaded && !filesWindow.testView.service.busy) {
                filesWindow.press(Qt.Key_Down);
                filesWindow.press(Qt.Key_Return);
                phase = 48;
            } else if (phase === 48 && !filesWindow.isOpen) {
                filesWindow.open(Quickshell.screens[0]);
                phase = 51;
            } else if (phase === 51 && filesWindow.testView.service.loaded && !filesWindow.testView.service.busy) {
                const usb = root.findButton(filesWindow.testView, "/dev/sdb1", "device");
                filesWindow.click(usb);
                phase = 52;
            } else if (phase === 52 && !filesWindow.isOpen) {
                filesWindow.open(Quickshell.screens[0]);
                phase = 53;
            } else if (phase === 53 && !filesWindow.testView.service.busy && filesWindow.testView.service.units.length === 2) {
                filesWindow.click(root.findButton(filesWindow.testView, "filesHome", "objectName"));
                phase = 54;
            } else if (phase === 54 && !filesWindow.isOpen) {
                console.log("STARTMENU_PASSED", power.executions.join(","), power.armedAction === "");
                Qt.quit();
            }
        }
    }
}
"""
