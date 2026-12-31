import json
import os
import re
import runpy
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tests.unit import profile_env  # noqa: F401 - throwaway profile

MODULE = ROOT / "shell/modules/startmenu"
QS = shutil.which("quickshell") or shutil.which("qs")
sys.path.insert(0, str(ROOT / "lib"))
sys.path.insert(0, str(MODULE))
from tests.unit.probe_process import probe_clock, run_in_group, with_probe_clock
from tests.unit.test_panelhost import probe_host

import windows_vm
from swayshell.config import validate_config
from swayshell.manifest import discover
from swayshell.resolve import resolve


class ManifestTests(unittest.TestCase):
    def test_enabled_menu_uses_the_module_hosts(self):
        manifests, errors = discover(MODULE.parent, official_roots=(MODULE.parent,))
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
        manifests, errors = discover(MODULE.parent, official_roots=(MODULE.parent,))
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

    @unittest.skipUnless(QS, "Quickshell requerido")
    def test_ipc_toggles_startmenu_using_the_existing_panel_request(self):
        source = (ROOT / "shell/shell.qml").read_text(encoding="utf-8")
        handler = source[source.index("    IpcHandler {"):source.index("    PanelHost {")]
        handler = handler.replace("    IpcHandler {", "    IpcHandler {\n        id: ipc", 1)
        probe = """
import QtQuick
import Quickshell
import Quickshell.Io

ShellRoot {
    id: root
    property string loadedRevision: ""
    signal panelRequested(string moduleId, string output)
    onPanelRequested: (moduleId, output) => {
        if (output !== Quickshell.screens[0].name)
            throw new Error("Wrong output: " + output);
        panelHost.entry = {id: moduleId};
    }
    QtObject {
        id: securityWindow
        property var lastScreen: null
        property string lastPage: "selinux"
        property int opens: 0
        function openOn(screen, page) { lastScreen = screen; lastPage = page; opens++; }
        // The IPC entry of SecurityWindow: "security" goes back to the section visited last.
        function openModule(screen, moduleId) {
            openOn(screen, moduleId === "security" ? lastPage : moduleId);
        }
    }
    QtObject { id: workspaceService; property string focusedOutput: "" }
    QtObject { id: sessionLockScreen; property bool locked: false }
    QtObject {
        id: panelHost
        property var entry: ({id: "clock"})
        readonly property bool isOpen: entry !== null
        function close() { entry = null; }
    }
    HANDLER
    Timer {
        interval: 0; running: true
        onTriggered: {
            ipc.toggleStartMenu();
            const opened = panelHost.entry?.id === "startmenu";
            ipc.toggleStartMenu();
            const closed = !panelHost.isOpen;
            panelHost.entry = {id: "clock"};
            workspaceService.focusedOutput = Quickshell.screens[0].name;
            ipc.open("firewall");
            const firewallOpened = securityWindow.opens === 1 && !panelHost.isOpen
                && securityWindow.lastScreen === Quickshell.screens[0]
                && securityWindow.lastPage === "firewall";
            panelHost.entry = {id: "clock"};
            ipc.open("selinux");
            const selinuxOpened = securityWindow.opens === 2 && !panelHost.isOpen
                && securityWindow.lastPage === "selinux";
            panelHost.entry = {id: "clock"};
            ipc.open("security");
            const securityOpened = securityWindow.opens === 3 && !panelHost.isOpen
                && securityWindow.lastPage === "selinux";
            sessionLockScreen.locked = true;
            ipc.open("firewall");
            ipc.open("selinux");
            const firewallLocked = securityWindow.opens === 3;
            console.log("FIREWALL_IPC", firewallOpened, firewallLocked);
            console.log("SECURITY_IPC", selinuxOpened, securityOpened);
            ipc.toggleStartMenu();
            console.log("STARTMENU_TOGGLE", opened, closed, panelHost.isOpen);
            Qt.quit();
        }
    }
}
"""
        with tempfile.TemporaryDirectory() as directory:
            config = Path(directory) / "shell.qml"
            config.write_text(probe.replace("HANDLER", handler), encoding="utf-8")
            env = {**os.environ, "XDG_RUNTIME_DIR": directory, "QT_QPA_PLATFORM": "offscreen",
                   "QT_QPA_PLATFORMTHEME": "generic"}
            env.pop("WAYLAND_DISPLAY", None)
            result = run_in_group(
                [QS, "-p", str(config), "--no-color"], timeout=10,
                env=env,
            )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("STARTMENU_TOGGLE true true false", result.stdout + result.stderr)
        self.assertIn("FIREWALL_IPC true true", result.stdout + result.stderr)
        self.assertIn("SECURITY_IPC true true", result.stdout + result.stderr)


class ProportionTests(unittest.TestCase):
    def test_wallpaper_thumbnails_use_only_backend_file_urls(self):
        source = (MODULE / "Panel.qml").read_text(encoding="utf-8")
        self.assertIn('wallpaperRow("wallpaper-image-" + index,', source)
        self.assertIn('wallpaperRow("wallpaper-current",', source)
        self.assertIn("Resolved.localQml(image.url)", source)
        self.assertIn("iconNames: [image.url]", source)
        self.assertIn("iconThumbnail: !!entry.thumbnail", source)
        self.assertIn('"✓ " + I18n.t("wallpaper.current")', source)

    def test_wallpaper_file_picker_and_text_share_the_apply_path(self):
        source = (MODULE / "Panel.qml").read_text(encoding="utf-8")
        self.assertIn("import QtQuick.Dialogs", source)
        self.assertIn("fileMode: FileDialog.OpenFile", source)
        self.assertIn("*.png *.jpg *.jpeg *.webp *.bmp", source)
        self.assertIn("StandardPaths.LocateDirectory", source)
        self.assertIn("StandardPaths.HomeLocation", source)
        self.assertIn("decodeURIComponent", source)
        self.assertIn('activate({id: "wallpaper-apply", page: "wallpaper-file", path})', source)
        self.assertIn("entry.path ?? search.text", source)
        self.assertIn("onRejected: panel.finishWallpaperPicker()", source)
        host = (ROOT / "shell/core/PanelHost.qml").read_text(encoding="utf-8")
        self.assertIn("visible: host.isOpen && !host.externalDialogOpen", host)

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
        panel_source = (ROOT / "shell/modules/startmenu/Panel.qml").read_text(encoding="utf-8")
        self.assertNotRegex(panel_source, r"\bImage\s*\{")
        for removed in ("wallpaperGridColumns", "wallpaperPreviewHeight", "wallpaperTilePreviewHeight",
                        "wallpaperTileHeight"):
            with self.subTest(removed=removed):
                self.assertNotIn(removed, panel_source)
                self.assertNotIn(removed, theme)
        # Other panels keep the shared 28 px row; the menu rows must not change it.
        self.assertRegex(theme, r"readonly property int rowHeight: 28\b")

    def test_update_tools_entry_uses_dedicated_tools_glyph(self):
        panel_source = (MODULE / "Panel.qml").read_text(encoding="utf-8")
        icons_source = (ROOT / "shell/core/Icons.qml").read_text(encoding="utf-8")
        self.assertIn('item("update-mise", "startmenu.update_mise", "tools",', panel_source)
        self.assertNotIn('webIcon("update-mise")', panel_source)
        icons_source = (ROOT / "shell/core/Icons.qml").read_text(encoding="utf-8")
        self.assertIn(r'"tools": "⚒\uFE0E"', icons_source)
        self.assertIn('item("task-manager", "startmenu.task_manager", "cpu",', panel_source)
        self.assertNotIn('"btop.desktop"', panel_source)
        self.assertNotIn('update: "development"', panel_source)
        self.assertEqual(icons_source.count('"tools":'), 2)

    def test_transparency_slider_follows_the_contrast_limit_and_says_when_it_is_off(self):
        # The slider spans 0 to the limit the theme keeps readable (Theme.transparencyLimit), never a fixed
        # maximum; at 0 it is disabled and both the note and the accessible description say why.
        panel_source = (MODULE / "Panel.qml").read_text(encoding="utf-8")
        slider = panel_source[panel_source.index('objectName: "transparencySlider"'):]
        slider = slider[:slider.index('objectName: "transparencyUnavailable"')]
        self.assertIn("to: Theme.transparencyLimit(transparency.mode, !transparency.forBar)", slider)
        self.assertIn("enabled: to > 0", slider)
        self.assertIn('Accessible.description: to > 0 ? "" : I18n.t("startmenu.transparency_unavailable")', slider)
        self.assertNotRegex(slider, r"\bto:\s*\d")
        note = panel_source[panel_source.index('objectName: "transparencyUnavailable"'):]
        note = note[:note.index("}")]
        self.assertIn("visible: transparencySlider.to === 0", note)
        self.assertIn('text: I18n.t("startmenu.transparency_unavailable")', note)
        # The note exists in both languages.
        for language in ("es", "en"):
            messages = json.loads((ROOT / f"i18n/{language}.json").read_text(encoding="utf-8"))
            self.assertTrue(messages.get("startmenu.transparency_unavailable"), language)

    def test_ssh_server_entry_shows_the_state_and_needs_sudo(self):
        panel_source = (MODULE / "Panel.qml").read_text(encoding="utf-8")
        self.assertIn('item("ssh-server", "startmenu.ssh_server", "locked",', panel_source)
        self.assertIn('description: I18n.t("startmenu.ssh_menu_note")', panel_source)
        self.assertIn('maintenance.run("ssh-server", "")', panel_source)
        self.assertIn("Requirements.actionReason(entry.id", panel_source)
        self.assertIn("terminal: maintenanceData.terminal", panel_source)
        for key in ("startmenu.ssh_active", "startmenu.ssh_inactive", "startmenu.ssh_unknown",
                    "startmenu.ssh_missing"):
            self.assertIn(f'I18n.t("{key}")', panel_source)
        # Only a known False reads as stopped: null (unreadable) falls through to unknown.
        self.assertIn('maintenanceData.ssh.active === true ? I18n.t("startmenu.ssh_active")', panel_source)
        self.assertIn('maintenanceData.ssh.active === false ? I18n.t("startmenu.ssh_inactive")', panel_source)
        for language, label, default in (("es", "Servidor SSH", "22 por defecto"),
                                         ("en", "SSH server", "22 by default")):
            messages = json.loads((ROOT / f"i18n/{language}.json").read_text(encoding="utf-8"))
            with self.subTest(language=language):
                self.assertEqual(messages["startmenu.ssh_server"], label)
                self.assertTrue(messages["startmenu.ssh_active"])
                self.assertTrue(messages["startmenu.ssh_inactive"])
                self.assertTrue(messages["startmenu.ssh_unknown"])
                # The notice reports the port read from the configuration and the row keeps
                # it to one short line without claiming a default port.
                self.assertIn("{port}", messages["startmenu.ssh_warning"])
                self.assertNotIn(default, messages["startmenu.ssh_warning"])
                self.assertNotIn(default, messages["startmenu.ssh_warning_unknown"])
                self.assertNotIn("\n", messages["startmenu.ssh_menu_note"])
                self.assertNotIn(default, messages["startmenu.ssh_menu_note"])
                self.assertLess(len(messages["startmenu.ssh_menu_note"]),
                                len(messages["startmenu.ssh_warning"]))

    def test_security_is_a_system_subcategory_that_houses_its_entries(self):
        panel_source = (MODULE / "Panel.qml").read_text(encoding="utf-8")
        categories = panel_source[panel_source.index("readonly property var categories:"):
                                 panel_source.index("readonly property var powerActions:")]
        self.assertNotIn('item("security"', categories)
        self.assertNotIn("autologinParent", panel_source)
        system = panel_source[panel_source.index("        system: ["):
                              panel_source.index("        cleanup: cleanupData")]
        security = panel_source[panel_source.index("        security: ["):
                                panel_source.index("        system: [")]
        self.assertIn('item("security", "security.title", "locked"', system)
        for entry in ('item("firewall"', 'item("disks"', 'item("autologin"'):
            with self.subTest(entry=entry):
                self.assertNotIn(entry, system)
                self.assertIn(entry, security)
                self.assertEqual(panel_source.count(entry), 1,
                                 f"{entry} must be declared once, only inside Security")
        self.assertGreaterEqual(security.count("Security Seguridad"), 3,
                                "Security entries must keep the bilingual search keywords")
        self.assertNotIn("automount", panel_source.replace("Automatic disk mounting mount automount boot", ""),
                         "the automatic mounting shortcut must not be a separate entry")
        self.assertIn("Montaje automático discos", security,
                      "Disks must inherit the automatic mounting search words")
        for parent in ('security: "system"', 'firewall: "security"', 'disks: "security"',
                       'autologin: "security"'):
            with self.subTest(parent=parent):
                self.assertIn(parent, panel_source)
        self.assertIn('active: panel.page === "autologin"', panel_source)
        self.assertIn("sourceComponent: SecurityPage {}", panel_source)
        settings_source = (ROOT / "shell/modules/settings/Panel.qml").read_text(encoding="utf-8")
        for duplicate in ('key: "security"', 'SecurityPage', '"startmenu.firewall"',
                          '"startmenu.disks"', '"startmenu.autologin"'):
            with self.subTest(settings_entry=duplicate):
                self.assertNotIn(duplicate, settings_source)


class LaunchTests(unittest.TestCase):
    launcher = runpy.run_path(str(MODULE / "launch.py"))

    def test_systemd_service_uses_literal_arguments_and_session_environment(self):
        path = "/home/test/apps/--foo ; ${HOME} %n.desktop"
        command = self.launcher["launch_command"](path, "/usr/bin/systemd-run", {
            "WAYLAND_DISPLAY": "wayland-1", "SWAYSOCK": "/run/user/sway test.sock", "TMPDIR": "/private/tmp",
            "XDG_SESSION_TYPE": "wayland",
        })
        self.assertEqual(command, [
            "/usr/bin/systemd-run", "--user", "--collect", "--expand-environment=no",
            "-p", "Type=forking", "-p", "GuessMainPID=no", "-p", "ExitType=cgroup",
            "-p", "TimeoutStartSec=8s", "--setenv=WAYLAND_DISPLAY=wayland-1",
            "--setenv=SWAYSOCK=/run/user/sway test.sock", "--setenv=XDG_SESSION_TYPE=wayland", "--",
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


CATALOGUE_PROBE = with_probe_clock("""
import QtQuick
import Quickshell
import Quickshell.Io
import qs.core
ShellRoot {
    id: root
    readonly property bool shared: Quickshell.env("WITH_TASKBAR") === "1"
    property bool dropped: false
    property var report: ({})
    // The taskbar's catalogue: the real service, and only when there is a taskbar.
    Loader {
        id: taskbar
        active: root.shared
        sourceComponent: ApplicationService {}
    }
    QtObject {
        id: power
        property string armedAction: ""
        property bool busy: false
        property string message: ""
        property string lockReason: ""
        function refreshHibernate() {}
        function can(action) { return true; }
        function cancel() {}
    }
    ProbeHost {
        id: host
        services: root.shared && !root.dropped ? {power: power, taskbar: {applications: taskbar.item}} : {power: power}
    }
    FileView { id: marker; path: Quickshell.env("SCAN_MARKER"); blockAllReads: true; printErrors: false }
    function scans() {
        marker.reload();
        return marker.text().split("\\n").filter(line => line !== "").length;
    }
    // While it says "hold", a run of apps.py does not end.
    FileView { id: gate; path: Quickshell.env("SCAN_GATE"); blockWrites: true; printErrors: false }
    function releaseScan() { gate.setText(""); }
    Timer { id: release; interval: 0; onTriggered: root.releaseScan() }
    function openMenu() {
        host.toggle({id: "startmenu", panel: PANEL_URL, settings: {}}, Quickshell.screens[0], 40, 60, "top");
    }
    // As shell.qml does at session start: open the menu and turn to the guide at once.
    function openFirstSteps() {
        openMenu();
        host.panelItem.setPage("first-steps");
    }
    function reopen(open) {
        host.unload();
        open();
    }
    readonly property var steps: [
        ["start", () => {}],
        ["firstSteps", () => openFirstSteps()],
        ["windows", () => {
            const row = host.panelItem.visibleEntries.find(e => e.id === "step-windows");
            console.log("WINDOWS_ROW " + (row !== undefined));
            // The guide asks the system first, and opens the machine with the answer.
            if (row !== undefined) host.panelItem.activate(row);
        }],
        ["leaveGuide", () => {
            // Opening the machine closes the menu: the guide is asked for again.
            if (!host.isOpen)
                openFirstSteps();
            // Read once the system has answered: the guide does not ask for it by itself.
            const tool = host.panelItem.pages.tools.find(e => e.id === "windows-vm");
            console.log("WINDOWS_TOOL " + (tool ? host.panelItem.catalogState(tool) : "absent"));
            host.panelItem.setPage("root");
        }],
        ["samePanel", () => { host.panelItem.setPage("first-steps"); host.panelItem.setPage("apps"); }],
        // As behind a file picker, should the window take the panel's visibility with it.
        ["hiddenAndShown", () => { host.panelItem.visible = false; host.panelItem.visible = true; }],
        ["first", () => reopen(openMenu)],
        ["reopen", () => { host.close(); openMenu(); }],
        ["guideSearch", () => { reopen(openFirstSteps); host.panelItem.searchField.text = "a"; }],
        // Unloaded in the turn that created it: nothing it left pending may run afterwards.
        ["discarded", () => { reopen(openMenu); host.unload(); }]
    ].concat(shared ? [
        // The scan lasts until the opened menu has decided whether to ask for one: timers of the same
        // interval fire in the order they start, so the release runs after the panel's own request.
        ["scanUnderWay", () => {
            host.unload();
            gate.setText("hold");
            taskbar.item.refresh();
            openMenu();
            release.restart();
        }],
        ["taskbarGone", () => root.dropped = true]
    ] : [])
    Timer {
        running: true; interval: 100; repeat: true
        property int step: -1
        // PROBE_CLOCK
        property int quiet: 0
        property int before: 0
        property int seen: -1
        onTriggered: {
            if (clockMissing())
                return;
            if (Date.now() - launchedAt > limit) {
                console.error("CATALOGUE_TIMEOUT", step, "after", Date.now() - launchedAt, "ms");
                Qt.exit(1);
                return;
            }
            const count = root.scans();
            const panel = host.panelItem;
            const busy = taskbar.item?.busy() === true || panel?.applications.busy() === true
                || (panel !== null && !panel.probePending && panel.maintenanceData.terminal === undefined);
            // Long enough for a queued second scan to start.
            quiet = !busy && count === seen ? quiet + 1 : 0;
            seen = count;
            if (quiet < 15) return;
            // The first step counts from zero: it is what ran while the shell was starting.
            if (step >= 0) {
                root.report[root.steps[step][0]] = {scans: count - before,
                    entries: panel ? panel.applications.entries.length : -1};
                before = count;
            }
            quiet = 0;
            if (++step === root.steps.length) {
                stop();
                console.log("CATALOGUE_REPORT " + JSON.stringify(root.report));
                Qt.quit();
                return;
            }
            try {
                root.steps[step][1]();
            } catch (error) {
                console.error("CATALOGUE_FAIL", root.steps[step][0], error);
                Qt.exit(1);
            }
        }
    }
}
""", "CATALOGUE")


# The deadline gives up on a held run of apps.py, and the list is asked for before its killed process has gone:
# both happen in one turn, so the exit cannot have been handled in between.
ABANDONED_SCAN_PROBE = with_probe_clock("""
import QtQuick
import Quickshell
import Quickshell.Io
import qs.core
ShellRoot {
    id: root
    ApplicationService { id: service; autoScan: false }
    FileView { id: marker; path: Quickshell.env("SCAN_MARKER"); blockAllReads: true; printErrors: false }
    FileView { id: gate; path: Quickshell.env("SCAN_GATE"); blockWrites: true; printErrors: false }
    function scans() {
        marker.reload();
        return marker.text().split("\\n").filter(line => line !== "").length;
    }
    function sample() {
        return {busy: service.busy(), loading: service.loading, failed: service.failed};
    }
    Timer {
        running: true; interval: 100; repeat: true
        property int phase: 0
        // PROBE_CLOCK
        property var report: ({})
        onTriggered: {
            if (clockMissing())
                return;
            if (Date.now() - launchedAt > limit) {
                console.error("ABANDONED_TIMEOUT", phase, "after", Date.now() - launchedAt, "ms");
                Qt.exit(1);
                return;
            }
            try {
                if (phase === 0) {
                    gate.setText("hold");
                    service.refresh();
                    phase = 1;
                } else if (phase === 1 && root.scans() === 1) {
                    service.expire();
                    report.expired = root.sample();
                    service.refresh();
                    report.asked = root.sample();
                    gate.setText("");
                    phase = 2;
                } else if (phase === 2 && !service.loading && !service.busy()) {
                    report.done = root.sample();
                    report.scans = root.scans();
                    report.entries = service.entries.length;
                    stop();
                    console.log("ABANDONED_REPORT " + JSON.stringify(report));
                    Qt.quit();
                }
            } catch (error) {
                console.error("ABANDONED_FAIL", phase, error);
                Qt.exit(1);
            }
        }
    }
}
""", "ABANDONED")


# The guide opens and nothing reads the application list; choosing the step of the Windows machine, when the
# probe finds somebody else's file under the name of its shortcut, makes the list the only thing that can say
# what that file is: it is read then, and the step goes on when it ends.
GUIDE_STEP_PROBE = with_probe_clock("""
import QtQuick
import Quickshell
import Quickshell.Io
import qs.core
ShellRoot {
    id: root
    QtObject {
        id: power
        property string armedAction: ""
        property bool busy: false
        property string message: ""
        property string lockReason: ""
        function refreshHibernate() {}
        function can(action) { return true; }
        function cancel() {}
    }
    readonly property bool shared: Quickshell.env("WITH_TASKBAR") === "1"
    Loader {
        id: taskbar
        active: root.shared
        sourceComponent: ApplicationService {}
    }
    ProbeHost {
        id: host
        services: root.shared ? {power: power, taskbar: {applications: taskbar.item}} : {power: power}
    }
    FileView { id: marker; path: Quickshell.env("SCAN_MARKER"); blockAllReads: true; printErrors: false }
    function scans() {
        marker.reload();
        return marker.text().split("\\n").filter(line => line !== "").length;
    }
    Timer {
        running: true; interval: 100; repeat: true
        property int phase: 0
        // PROBE_CLOCK
        property int quiet: 0
        property int seen: -1
        property var report: ({})
        onTriggered: {
            if (clockMissing())
                return;
            if (Date.now() - launchedAt > limit) {
                console.error("GUIDE_TIMEOUT", phase, "after", Date.now() - launchedAt, "ms");
                Qt.exit(1);
                return;
            }
            try {
                if (phase === 0) {
                    if (root.shared && taskbar.item?.loading !== false)
                        return;
                    host.toggle({id: "startmenu", panel: PANEL_URL, settings: {}}, Quickshell.screens[0], 40, 60, "top");
                    host.panelItem.setPage("first-steps");
                    phase = 1;
                    return;
                }
                const panel = host.panelItem;
                const count = root.scans();
                // Idle: no scan under way, and the probe, once asked, has answered.
                const busy = taskbar.item?.busy() === true || panel.applications.busy() === true
                    || (!panel.probePending && panel.maintenanceData.terminal === undefined);
                quiet = !busy && count === seen ? quiet + 1 : 0;
                seen = count;
                if (quiet < 15)
                    return;
                quiet = 0;
                const row = panel.visibleEntries.find(entry => entry.id === "step-windows");
                if (phase === 1) {
                    report.opened = {scans: count, row: row !== undefined, pending: panel.pendingStep,
                        probePending: panel.probePending};
                    // Another step may ask the probe first: by then it has answered, and the list was not read.
                    const first = panel.visibleEntries.find(entry => entry.id === FIRST_STEP);
                    if (first) {
                        panel.activate(first);
                        phase = 2;
                    } else {
                        panel.activate(row);
                        phase = 3;
                    }
                } else if (phase === 2) {
                    report.answered = {scans: count, pending: panel.pendingStep, probePending: panel.probePending,
                        reason: panel.unavailableReason(row), interactive: panel.interactive(row)};
                    panel.activate(row);
                    phase = 3;
                } else {
                    report.chosen = {scans: count, pending: panel.pendingStep, loading: panel.applications.loading,
                        reason: panel.unavailableReason(row), interactive: panel.interactive(row)};
                    stop();
                    console.log("GUIDE_REPORT " + JSON.stringify(report));
                    Qt.quit();
                }
            } catch (error) {
                console.error("GUIDE_FAIL", phase, error);
                Qt.exit(1);
            }
        }
    }
}
""", "GUIDE")


# Leaving the guide while apps.py runs (held by the gate), after something was installed: without a taskbar the
# list is still unread; with one, the list in hand predates the install.
PENDING_LIST_PROBE = with_probe_clock("""
import QtQuick
import Quickshell
import Quickshell.Io
import qs.core
ShellRoot {
    id: root
    QtObject {
        id: power
        property string armedAction: ""
        property bool busy: false
        property string message: ""
        property string lockReason: ""
        function refreshHibernate() {}
        function can(action) { return true; }
        function cancel() {}
    }
    readonly property bool shared: Quickshell.env("WITH_TASKBAR") === "1"
    Loader {
        id: taskbar
        active: root.shared
        sourceComponent: ApplicationService {}
    }
    ProbeHost {
        id: host
        services: root.shared ? {power: power, taskbar: {applications: taskbar.item}} : {power: power}
    }
    FileView { id: gate; path: Quickshell.env("SCAN_GATE"); blockWrites: true; printErrors: false }
    // What apps.py finds from now on.
    FileView { id: found; path: Quickshell.env("SCAN_FOUND"); blockWrites: true; printErrors: false }
    property int settled: 0
    Connections {
        target: host.panelItem?.applications ?? null
        function onLoadingChanged() { if (!host.panelItem.applications.loading) root.settled++; }
    }
    // What a row lets the user do.
    function offer(entry) {
        if (!entry)
            return "absent";
        if (entry.installedGame)
            return "installed";
        if (!host.panelItem.interactive(entry))
            return "inert";
        return entry.catalogAction === "open" ? "open" : "install";
    }
    function sample() {
        const panel = host.panelItem;
        const report = {};
        const queries = {signal: "signal", telegram: "telegram", steam: "steam", battlenet: "battle.net"};
        for (const id in queries) {
            panel.searchField.text = queries[id];
            report["search " + id] = offer(panel.visibleEntries.find(e => e.id === id));
        }
        panel.searchField.text = "";
        panel.setPage("install-gaming");
        for (const id of ["steam", "heroic", "battlenet"])
            report["page " + id] = offer(panel.visibleEntries.find(e => e.id === id));
        // Pages whose rows carry no catalog action of their own. FFmpeg has no launcher to look for.
        const pages = {"install-messaging": ["signal", "telegram"], creation: ["tool-obs-studio", "tool-ffmpeg"],
            tools: ["localsend", "bitwarden", "rustdesk"]};
        for (const page in pages) {
            panel.setPage(page);
            for (const id of pages[page])
                report["page " + id] = offer(panel.visibleEntries.find(e => e.id === id));
        }
        panel.setPage("install");
        return report;
    }
    Timer {
        running: true; interval: 100; repeat: true
        property int phase: 0
        // PROBE_CLOCK
        property var report: ({})
        onTriggered: {
            if (clockMissing())
                return;
            if (Date.now() - launchedAt > limit) {
                console.error("PENDING_TIMEOUT", phase, "after", Date.now() - launchedAt, "ms");
                Qt.exit(1);
                return;
            }
            const panel = host.panelItem;
            try {
                if (phase === 0 && (!root.shared || taskbar.item?.loading === false)) {
                    found.setText(Quickshell.env("SCAN_LATER"));
                    gate.setText("hold");
                    host.toggle({id: "startmenu", panel: PANEL_URL, settings: {}}, Quickshell.screens[0], 40, 60, "top");
                    // Sampled in the turn that opens the menu: the system probe has not answered yet.
                    report.probing = root.sample();
                    host.panelItem.setPage("first-steps");
                    phase = 1;
                } else if (phase === 1 && panel.maintenanceData.foot) {
                    // Sampled in the turn that leaves the guide, and again while the scan runs.
                    panel.setPage("install");
                    report.leaving = root.sample();
                    phase = 2;
                } else if (phase === 2) {
                    report.reading = root.sample();
                    // Asked again during the run, as for a new window: one more run is queued.
                    panel.applications.refresh();
                    gate.setText("");
                    phase = 3;
                } else if (phase === 3 && !panel.applications.loading) {
                    report.read = root.sample();
                    report.settled = root.settled;
                    stop();
                    console.log("PENDING_REPORT " + JSON.stringify(report));
                    Qt.quit();
                }
            } catch (error) {
                console.error("PENDING_FAIL", phase, error);
                Qt.exit(1);
            }
        }
    }
}
""", "PENDING")


# What the Windows rows offer before the first answer of the probe, once it answers and while it runs again.
WINDOWS_PROBE = with_probe_clock("""
import QtQuick
import Quickshell
import qs.core
ShellRoot {
    id: root
    QtObject {
        id: power
        property string armedAction: ""
        property bool busy: false
        property string message: ""
        property string lockReason: ""
        function refreshHibernate() {}
        function can(action) { return true; }
        function cancel() {}
    }
    readonly property bool shared: Quickshell.env("WITH_TASKBAR") === "1"
    Loader {
        id: taskbar
        active: root.shared
        sourceComponent: ApplicationService {}
    }
    ProbeHost {
        id: host
        services: root.shared ? {power: power, taskbar: {applications: taskbar.item}} : {power: power}
    }
    function openMenu() {
        host.toggle({id: "startmenu", panel: PANEL_URL, settings: {}}, Quickshell.screens[0], 40, 60, "top");
    }
    function offer(entry) {
        if (!entry)
            return "absent";
        if (!host.panelItem.interactive(entry))
            return "inert";
        return entry.catalogAction === "open" ? "open" : "install";
    }
    function sample() {
        const panel = host.panelItem;
        const report = {};
        panel.setPage("first-steps");
        report.step = offer(panel.visibleEntries.find(e => e.id === "step-windows"));
        panel.setPage("tools");
        report.tools = offer(panel.visibleEntries.find(e => e.id === "windows-vm"));
        panel.searchField.text = "windows";
        report.search = offer(panel.visibleEntries.find(e => e.id === "windows-vm"));
        panel.searchField.text = "";
        panel.setPage("all-apps");
        report.listed = panel.visibleEntries.some(e => e.id === "windows-vm");
        panel.setPage("root");
        return report;
    }
    Timer {
        running: true; interval: 100; repeat: true
        property int phase: 0
        // PROBE_CLOCK
        property var report: ({})
        onTriggered: {
            if (clockMissing())
                return;
            if (Date.now() - launchedAt > limit) {
                console.error("WINDOWS_TIMEOUT", phase, "after", Date.now() - launchedAt, "ms");
                Qt.exit(1);
                return;
            }
            const panel = host.panelItem;
            try {
                if (phase === 0 && (!root.shared || taskbar.item?.loading === false)) {
                    root.openMenu();
                    report.probing = root.sample();
                    phase = 1;
                } else if (phase === 1 && !panel.maintenanceData.terminal) {
                    // The state file is read before the probe answers: sampled then, the step is already listed.
                    const early = root.sample();
                    if (early.step !== "absent" && !report.loaded)
                        report.loaded = early;
                } else if (phase === 1 && !panel.applications.loading && !panel.applications.busy()) {
                    report.read = root.sample();
                    // Probed again, as after an action: the previous answer is still in hand.
                    for (let i = 0; i < panel.resources.length; i++)
                        if (panel.resources[i].launching !== undefined && panel.resources[i].data !== undefined)
                            panel.resources[i].refresh();
                    report.reprobing = root.sample();
                    stop();
                    console.log("WINDOWS_REPORT " + JSON.stringify(report));
                    Qt.quit();
                }
            } catch (error) {
                console.error("WINDOWS_FAIL", phase, error);
                Qt.exit(1);
            }
        }
    }
}
""", "WINDOWS")


# A launch closes the menu at once. What it left under way (the launch, its recent entry and the notice of a
# failure) goes on when another panel takes over or the menu is opened and closed again. SERVICE and LAUNCHER
# are the launching service and its entry in the services of shell.qml.
LAUNCH_PROBE = with_probe_clock("""
import QtQuick
import Quickshell
import Quickshell.Io
import qs.core
ShellRoot {
    id: root
    readonly property bool shared: Quickshell.env("WITH_TASKBAR") === "1"
    // shell.qml's: resolved.json has been read.
    property string loadedRevision: "1"
    property var report: ({})
    Loader {
        id: taskbarLoader
        active: root.shared
        sourceComponent: Item {
            readonly property alias applications: list
            ApplicationService { id: list; preferencesEnabled: true }
        }
    }
    SERVICE
    QtObject {
        id: power
        property string armedAction: ""
        property bool busy: false
        property string message: ""
        property string lockReason: ""
        function refreshHibernate() {}
        function can(action) { return true; }
        function cancel() { armedAction = ""; }
    }
    ProbeHost {
        id: host
        services: ({power: power, LAUNCHER, taskbar: taskbarLoader.item})
    }
    FileView {
        id: saved
        path: Quickshell.env("XDG_CONFIG_HOME") + "/swayshell/startmenu/applications.json"
        blockAllReads: true
        printErrors: false
    }
    readonly property var launching: host.services.LAUNCHER_NAME
    function press(id) {
        host.toggle({id: id, panel: PANEL_URL, settings: {}}, Quickshell.screens[0], 40, 60, "top");
    }
    function shown() { return host.backdropArea.Window.window?.visible === true; }
    function row(id) { return host.panelItem?.visibleEntries.find(entry => entry.id === id); }
    function ready() {
        if (host.entry?.id !== "startmenu" || host.panelItem === null || host.panelItem.applications.loading
                || launching.launchPending)
            return false;
        host.panelItem.setPage("apps");
        return row("ok.desktop") !== undefined;
    }
    // True when the menu is gone as soon as the launch is asked for.
    function launch(id) {
        host.panelItem.activate(row(id));
        return !shown() && !host.isOpen;
    }
    Timer {
        running: true; interval: 100; repeat: true
        property int phase: 0
        // PROBE_CLOCK
        onTriggered: {
            if (clockMissing())
                return;
            if (Date.now() - launchedAt > limit) {
                console.error("LAUNCH_TIMEOUT", phase, "after", Date.now() - launchedAt, "ms");
                Qt.exit(1);
                return;
            }
            if (phase === 0) {
                Theme.themeName = "eleven";
                root.press("startmenu");
                phase = 1;
            } else if (phase === 1 && root.ready()) {
                // Another panel takes over while the application is starting.
                root.report.failingClosed = root.launch("a.desktop");
                root.press("other");
                root.report.failingOther = host.entry.id;
                phase = 2;
            } else if (phase === 2 && !root.launching.launchPending) {
                root.press("startmenu");
                phase = 3;
            } else if (phase === 3 && root.ready()) {
                root.report.workingClosed = root.launch("ok.desktop");
                root.press("other");
                // Reopened while the application is starting: its list is read before the recent entry is written.
                root.press("startmenu");
                phase = 4;
            } else if (phase === 4 && !root.launching.launchPending
                    && host.panelItem?.applications.recentIds.includes("ok.desktop")) {
                root.report.lateRecent = true;
                saved.reload();
                root.report.recent = JSON.parse(saved.text()).recent;
                root.press("other");
                root.press("startmenu");
                phase = 5;
            } else if (phase === 5 && root.ready()) {
                // Another launch is under way: the request is refused, and the menu stays and says why.
                root.launching.launch(root.row("ok.desktop"));
                root.launch("ok.desktop");
                root.report.busy = [root.shown(),
                    host.panelItem.statusMessage === I18n.t("startmenu.launch_busy")];
                host.panelItem.close();
                // Asked for again during a launch: a new opening, whose confirmation dies with it.
                root.press("startmenu");
                root.report.reopened = root.shown() && host.panelItem.page === "root";
                power.armedAction = "poweroff";
                host.close();
                phase = 6;
            } else if (phase === 6 && host.panelItem === null && !root.launching.launchPending) {
                root.report.disarmed = power.armedAction === "";
                root.press("startmenu");
                root.report.confirming = host.panelItem.confirming;
                stop();
                console.log("LAUNCH_REPORT " + JSON.stringify(root.report));
                Qt.quit();
            }
        }
    }
}
""", "LAUNCH")


@unittest.skipUnless(QS, "Quickshell requerido")
class CatalogueScanTests(unittest.TestCase):
    """Runs of apps.py per opening of the Start menu, hosted by PanelHost (hidden until the panel loads)."""

    # Seconds. The probes give up at the limit, counted from the launch of qs, before the test is killed.
    PROBE_LIMIT = 75
    PROBE_TIMEOUT = 90

    def session(self, probe, with_taskbar, windows="complete", listed=(), later=None):
        """Runs probe over a private copy of the menu. windows: "complete" (installed), "kept" (removed, data
        kept), "foreign" (kept, with somebody else's file in place of the shortcut) or "absent". listed: applications
        that apps.py finds besides A, as (id, path); a path of None is the shortcut's. later: what the probe makes it
        find from then on.

        Returns the output, the path of the Windows shortcut and the paths handed to launch.py."""
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            session = root / "shell"
            (session / "modules").mkdir(parents=True)
            for name in ("ui", "icons"):
                (session / name).symlink_to(ROOT / "shell" / name, target_is_directory=True)
            # A copy, so that the Windows step reports what it would run instead of running it.
            shutil.copytree(ROOT / "shell/core", session / "core", ignore=shutil.ignore_patterns("__pycache__"))
            service = session / "core/MaintenanceService.qml"
            source = service.read_text(encoding="utf-8")
            signature = "function run(action: string, value: string): void {"
            self.assertIn(signature, source)
            service.write_text(source.replace(
                signature, signature + '\n        console.log("MAINTENANCE " + action);\n        return;'),
                encoding="utf-8")
            # Lets a probe run out the deadline of a scan without waiting for it.
            catalogue_service = session / "core/ApplicationService.qml"
            source = catalogue_service.read_text(encoding="utf-8")
            signature = "function busy(): bool {"
            self.assertIn(signature, source)
            catalogue_service.write_text(source.replace(
                signature, "function expire(): void { catalogDeadline.triggered(); }\n    " + signature)
                # A probe records the notices instead of sending them to the desktop.
                .replace("Quickshell.execDetached(", 'console.log("NOTICE " + '),
                encoding="utf-8")
            for module in (ROOT / "shell/modules").iterdir():
                if module != MODULE:
                    (session / "modules" / module.name).symlink_to(module)
            menu = session / "modules/startmenu"
            shutil.copytree(MODULE, menu, ignore=shutil.ignore_patterns("__pycache__"))
            for name in ("i18n", "themes", "bin", "lib", "config"):
                (root / name).symlink_to(ROOT / name, target_is_directory=True)
            marker = root / "scans"
            gate = root / "gate"
            gate.write_text("", encoding="utf-8")
            found = root / "found"
            # Only a run of apps.py is a scan: other helpers import it as a library.
            (menu / "apps.py").write_text(
                "def discover():\n"
                "    return []\n"
                "if __name__ == '__main__':\n"
                "    import pathlib, time\n"
                f"    open({str(marker)!r}, 'a').write('scan\\n')\n"
                f"    while pathlib.Path({str(gate)!r}).read_text() == 'hold':\n"
                "        time.sleep(0.01)\n"
                f"    print(pathlib.Path({str(found)!r}).read_text())\n", encoding="utf-8")
            # The machine's state and shortcut are the real ones; the rest of the probe must not inspect the host.
            data = {"XDG_STATE_HOME": str(root / "state"), "XDG_DATA_HOME": str(root / "data")}
            with patch.dict(os.environ, data):
                if windows != "absent":
                    windows_vm.write_state(complete=True)
                if windows == "complete":
                    windows_vm.write_launcher()
                shortcut = str(windows_vm.desktop_path())
            if windows == "foreign":
                Path(shortcut).parent.mkdir(parents=True)
                Path(shortcut).write_text("[Desktop Entry]\nType=Application\nName=Other\n", encoding="utf-8")

            def catalogue(extra):
                return json.dumps([{"id": identifier, "name": identifier, "path": path or shortcut, "generic": "",
                                    "keywords": [], "icon": ""}
                                   for identifier, path in (("a.desktop", "/nonexistent"), *extra)])

            found.write_text(catalogue(listed), encoding="utf-8")
            (menu / "maintenance.py").write_text(
                "import json, windows_vm\n"
                "print(json.dumps({'foot': True, 'terminal': True, 'lutris': True, 'windows_vm_reason': '',\n"
                "                  'windows_vm_launcher': windows_vm.launcher_entry(),\n"
                "                  'windows_vm_launcher_gone': windows_vm.launcher_gone(),\n"
                "                  'removals': {'windows_vm': windows_vm.read_state() is not None}}))\n",
                encoding="utf-8")
            # Opening the shortcut is only recorded, and fails. Only a path ending in /ok launches.
            launches = root / "launches"
            (menu / "launch.py").write_text(
                "import sys\n"
                f"open({str(launches)!r}, 'a').write(sys.argv[1] + '\\n')\n"
                "sys.exit(0 if sys.argv[1].endswith('/ok') else 1)\n", encoding="utf-8")
            (session / "ProbeHost.qml").write_text(probe_host(), encoding="utf-8")
            (session / "shell.qml").write_text(
                probe.replace("PANEL_URL", json.dumps((menu / "Panel.qml").as_uri())), encoding="utf-8")
            env = {**os.environ, "HOME": directory, "QT_QPA_PLATFORM": "offscreen",
                   "QT_QPA_PLATFORMTHEME": "generic", "QT_QUICK_BACKEND": "software",
                   "XDG_RUNTIME_DIR": directory, "XDG_CACHE_HOME": directory,
                   "XDG_CONFIG_HOME": str(root / "config-home"), "XDG_STATE_HOME": str(root / "state"),
                   "XDG_DATA_HOME": str(root / "data"), "SCAN_MARKER": str(marker), "SCAN_GATE": str(gate),
                   "WITH_TASKBAR": "1" if with_taskbar else "", "SCAN_FOUND": str(found),
                   "SCAN_LATER": catalogue(listed if later is None else later),
                   **probe_clock(self.PROBE_LIMIT, self.PROBE_TIMEOUT)}
            env.pop("WAYLAND_DISPLAY", None)
            result = run_in_group(
                [QS, "-p", str(session / "shell.qml"), "--no-color"], timeout=self.PROBE_TIMEOUT, env=env)
            output = result.stdout + result.stderr
            self.assertEqual(result.returncode, 0, output)
            for error in ("TypeError", "ReferenceError", "Binding loop", "invalid context"):
                self.assertNotIn(error, output)
            opened = launches.read_text(encoding="utf-8").splitlines() if launches.exists() else []
            return output, shortcut, opened

    def launching(self, with_taskbar):
        """Runs LAUNCH_PROBE with what shell.qml launches with. Returns its report, its output and what it opened."""
        source = (ROOT / "shell/shell.qml").read_text(encoding="utf-8")
        service = re.search(r"(?ms)^    ApplicationService \{\n        id: menuApplications$.*?^    \}$", source)
        launcher = re.search(r"\b(launcher): [^\n]*(?=,$)", source, re.MULTILINE)
        self.assertIsNotNone(service)
        self.assertIsNotNone(launcher)
        probe = (LAUNCH_PROBE.replace("SERVICE", service[0]).replace("LAUNCHER_NAME", launcher[1])
                 .replace("LAUNCHER", launcher[0]))
        output, _, opened = self.session(probe, with_taskbar, "absent", (("ok.desktop", "/nonexistent/ok"),))
        return json.loads(output.split("LAUNCH_REPORT ", 1)[1].splitlines()[0]), output, opened

    def test_a_launch_closes_the_menu_and_does_not_depend_on_it(self):
        for with_taskbar in (False, True):
            with self.subTest(with_taskbar=with_taskbar):
                report, output, opened = self.launching(with_taskbar)
                self.assertEqual([report[key] for key in ("failingClosed", "failingOther", "workingClosed", "recent")],
                                 [True, "other", True, ["ok.desktop"]])
                # The menu reopened meanwhile learns of the recent entry without another opening.
                self.assertTrue(report["lateRecent"])
                self.assertEqual(opened, ["/nonexistent", "/nonexistent/ok", "/nonexistent/ok"])
                # The one failure is told once, by the service: no panel of the menu is left to show it.
                self.assertEqual(output.count("NOTICE /usr/bin/notify-send,--,"), 1)

    def test_a_power_confirmation_does_not_survive_closing_the_menu_opened_during_a_launch(self):
        for with_taskbar in (False, True):
            with self.subTest(with_taskbar=with_taskbar):
                report, _, _ = self.launching(with_taskbar)
                self.assertEqual([report[key] for key in ("reopened", "disarmed", "confirming")], [True, True, False])

    def test_a_request_during_a_launch_is_not_ignored_in_silence(self):
        for with_taskbar in (False, True):
            with self.subTest(with_taskbar=with_taskbar):
                report, _, opened = self.launching(with_taskbar)
                self.assertEqual(report["busy"], [True, True])
                self.assertEqual(opened, ["/nonexistent", "/nonexistent/ok", "/nonexistent/ok"])

    def scans(self, with_taskbar, windows="complete", listed=()):
        output, shortcut, opened = self.session(CATALOGUE_PROBE, with_taskbar, windows, listed)
        report = json.loads(output.split("CATALOGUE_REPORT ", 1)[1].splitlines()[0])
        commands = [line.split("MAINTENANCE ", 1)[1].strip() for line in output.splitlines()
                    if "MAINTENANCE " in line]
        row = output.split("WINDOWS_ROW ", 1)[1].split()[0] == "true"
        self.tool_state = output.split("WINDOWS_TOOL ", 1)[1].split()[0]
        # What the Windows step did: whether it was offered, what it opened and what it ran.
        return report, (row, [path == shortcut for path in opened], commands)

    def check(self, report, expected):
        self.assertEqual({step: result["scans"] for step, result in report.items()}, expected)
        for step in ("leaveGuide", "first", "reopen"):
            self.assertEqual(report[step]["entries"], 1, step)

    def test_with_the_taskbar_the_menu_refreshes_its_catalogue_once_per_opening(self):
        report, windows = self.scans(with_taskbar=True)
        # "start" is the taskbar's own scan; a second list of the menu would add to it.
        self.check(report, {"start": 1, "firstSteps": 0, "windows": 0, "leaveGuide": 1, "samePanel": 0,
                            "hiddenAndShown": 0, "first": 1, "reopen": 1, "guideSearch": 1, "discarded": 0,
                            "scanUnderWay": 1, "taskbarGone": 1})
        self.assertEqual(report["taskbarGone"]["entries"], 1)
        # An installed machine is opened through its shortcut.
        self.assertEqual(windows, (True, [True], []))

    def test_without_the_taskbar_the_menu_reads_its_list_once_per_opening(self):
        report, windows = self.scans(with_taskbar=False, windows="kept")
        self.check(report, {"start": 0, "firstSteps": 0, "windows": 0, "leaveGuide": 1, "samePanel": 0,
                            "hiddenAndShown": 0, "first": 1, "reopen": 1, "guideSearch": 1, "discarded": 0})
        # Removed keeping its data: there is no shortcut, so the step creates the machine again.
        self.assertEqual(windows, (True, [], ["windows-vm"]))

    def test_a_list_older_than_the_removal_does_not_open_the_deleted_shortcut(self):
        stale = [("swayshell-windows-vm.desktop", None)]
        for with_taskbar in (True, False):
            with self.subTest(with_taskbar=with_taskbar):
                report, windows = self.scans(with_taskbar, windows="kept", listed=stale)
                # The list still has the entry: the probe, which is newer, wins over it.
                self.assertEqual(report["leaveGuide"]["entries"], 2)
                self.assertEqual(windows, (True, [], ["windows-vm"]))
                self.assertEqual(self.tool_state, "missing")

    def windows_rows(self, with_taskbar, windows):
        listed = [("swayshell-windows-vm.desktop", None)]
        output, _, _ = self.session(WINDOWS_PROBE, with_taskbar, windows, listed)
        return json.loads(output.split("WINDOWS_REPORT ", 1)[1].splitlines()[0])

    def test_nothing_offers_to_open_the_windows_machine_until_the_probe_answers(self):
        rows = ("step", "tools", "search", "listed")
        read = {"complete": ("open", "open", "open", True), "kept": ("install", "install", "install", False)}
        for windows, expected in read.items():
            for with_taskbar in (True, False):
                with self.subTest(windows=windows, with_taskbar=with_taskbar):
                    report = self.windows_rows(with_taskbar, windows)
                    # Nothing is known yet: the list may still hold a shortcut deleted since it was read.
                    for sampled in ("probing", "loaded"):
                        self.assertIn(sampled, report)
                        self.assertNotEqual(report[sampled]["step"], "open", sampled)
                        self.assertNotEqual(report[sampled]["tools"], "open", sampled)
                        self.assertNotEqual(report[sampled]["search"], "open", sampled)
                    # The state file only says there is a machine: the step is listed, but cannot be opened yet.
                    self.assertEqual(report["loaded"]["step"], "inert")
                    self.assertEqual(report["read"], dict(zip(rows, expected)))
                    self.assertEqual(report["reprobing"], dict(zip(rows, ("inert", "inert", "inert", False))))

    def test_a_foreign_file_in_place_of_the_shortcut_stays_an_application(self):
        for with_taskbar in (True, False):
            with self.subTest(with_taskbar=with_taskbar):
                report = self.windows_rows(with_taskbar, "foreign")
                # It opens as any application; the guide is about our machine, so it creates it again.
                self.assertEqual(report["read"],
                                 {"step": "install", "tools": "open", "search": "open", "listed": True})

    def test_an_installed_application_is_never_offered_while_the_list_is_being_read(self):
        before = [("signal.desktop", "/nonexistent")]
        later = before + [(name, "/nonexistent") for name in ("steam.desktop", "net.lutris.battlenet.desktop")]
        keys = ["search signal", "search telegram", "search steam", "search battlenet",
                "page steam", "page heroic", "page battlenet", "page signal", "page telegram",
                "page tool-obs-studio", "page localsend", "page bitwarden", "page rustdesk"]
        for with_taskbar in (False, True):
            with self.subTest(with_taskbar=with_taskbar):
                output, _, _ = self.session(PENDING_LIST_PROBE, with_taskbar, "absent", before, later)
                report = json.loads(output.split("PENDING_REPORT ", 1)[1].splitlines()[0])
                waiting = dict.fromkeys(keys, "inert")
                # The taskbar's older list already has Signal: its row stays as it was through the rescan.
                if with_taskbar:
                    waiting.update({"search signal": "open", "page signal": "install"})
                # The same rows wait for the system probe.
                self.assertEqual({key: report["probing"][key] for key in keys}, waiting, "probing")
                for moment in ("leaving", "reading"):
                    self.assertEqual(report[moment], {**waiting, "page tool-ffmpeg": "install"}, moment)
                self.assertEqual(report["read"], {
                    "search signal": "open", "search telegram": "install", "search steam": "open",
                    "search battlenet": "installed", "page steam": "installed", "page heroic": "install",
                    "page battlenet": "installed",
                    **dict.fromkeys(("page signal", "page telegram", "page tool-obs-studio", "page tool-ffmpeg",
                                     "page localsend", "page bitwarden", "page rustdesk"), "install")})
                # The queued run keeps the list marked as being read: it settles once, after both.
                self.assertEqual(report["settled"], 1)

    def test_a_list_asked_for_while_a_hung_scan_is_being_killed_is_still_read(self):
        output, _, _ = self.session(ABANDONED_SCAN_PROBE, False, "absent")
        report = json.loads(output.split("ABANDONED_REPORT ", 1)[1].splitlines()[0])
        # The abandoned run is not one to wait for, and what is asked after it counts as being read.
        self.assertEqual(report["expired"], {"busy": False, "loading": False, "failed": True})
        # The failure stays, as after any other: only a list that was read ends it.
        self.assertEqual(report["asked"], {"busy": True, "loading": True, "failed": True})
        self.assertEqual(report["done"], {"busy": False, "loading": False, "failed": False})
        self.assertEqual((report["scans"], report["entries"]), (2, 1))

    def test_the_windows_step_reads_the_list_when_a_foreign_file_has_the_name_of_its_shortcut(self):
        foreign = [("swayshell-windows-vm.desktop", None)]
        # "step-files": that step asked the probe first, so it had answered when the Windows step was chosen.
        for first in ("", "step-files"):
            for with_taskbar in (False, True):
                with self.subTest(first=first, with_taskbar=with_taskbar):
                    output, _, _ = self.session(
                        GUIDE_STEP_PROBE.replace("FIRST_STEP", json.dumps(first)), with_taskbar, "foreign", foreign)
                    report = json.loads(output.split("GUIDE_REPORT ", 1)[1].splitlines()[0])
                    commands = [line.split("MAINTENANCE ", 1)[1].strip() for line in output.splitlines()
                                if "MAINTENANCE " in line]
                    # Opening the guide reads nothing: the taskbar's own scan is the only one there is.
                    self.assertEqual(report["opened"], {"scans": 1 if with_taskbar else 0, "row": True,
                                                        "pending": "", "probePending": True})
                    if first:
                        # The probe answered and nothing read the list: the row is not left waiting for it.
                        self.assertEqual(report["answered"], {
                            "scans": 1 if with_taskbar else 0, "pending": "", "probePending": False,
                            "reason": "", "interactive": True})
                    else:
                        self.assertNotIn("answered", report)
                    # Choosing the step asks the probe, which cannot tell: the list is read, once, and not waited
                    # for forever. Somebody else's file is an application, and the guide creates its own machine.
                    self.assertEqual(report["chosen"], {"scans": 2 if with_taskbar else 1, "pending": "",
                                                        "loading": False, "reason": "", "interactive": True})
                    self.assertEqual(commands, ["windows-vm"])

    def test_the_guide_does_not_mention_an_absent_windows_machine(self):
        report, windows = self.scans(with_taskbar=False, windows="absent")
        self.check(report, {"start": 0, "firstSteps": 0, "windows": 0, "leaveGuide": 1, "samePanel": 0,
                            "hiddenAndShown": 0, "first": 1, "reopen": 1, "guideSearch": 1, "discarded": 0})
        self.assertEqual(windows, (False, [], []))


class DesktopEntryTests(unittest.TestCase):
    # Seconds. The keyboard probe gives up at the limit, counted from the launch of qs, before the test is killed.
    PROBE_LIMIT = 100
    PROBE_TIMEOUT = 120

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

    def test_catalog_exposes_startup_class_for_window_matching(self):
        self.desktop(self.user, "editor.desktop",
                     "Name=Editor\nExec=/usr/bin/true\nStartupWMClass=LegacyEditor\n")
        entries = self.apps["discover"](self.environment)
        self.assertEqual(entries[0]["startupClass"], "LegacyEditor")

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

    def test_catalog_points_at_the_icon_file_installed_by_the_package(self):
        self.desktop(self.user, "vncviewer.desktop", "Name=TigerVNC\nExec=/usr/bin/true\nIcon=tigervnc\n")

        def icon_file():
            return self.apps["discover"](self.environment)[0].get("iconFile")

        def install(relative):
            path = self.system.parent / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"icon")
            return path.resolve().as_uri()

        self.assertIsNone(icon_file())
        pixmap = install("pixmaps/tigervnc.png")
        self.assertEqual(icon_file(), pixmap)
        raster = install("icons/hicolor/48x48/apps/tigervnc.png")
        self.assertEqual(icon_file(), raster)
        scalable = install("icons/hicolor/scalable/apps/tigervnc.svg")
        self.assertEqual(icon_file(), scalable)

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
        self.run_keyboard_probe(with_clock=True)

    @unittest.skipUnless(QS and Path("/usr/bin/gio").is_file(), "Quickshell y GIO requeridos")
    def test_the_keyboard_probe_without_its_clock_fails_at_once_with_its_name(self):
        # The real probe, whose call to clockMissing() is inside verify(), under the guard and the try/finally (#441).
        self.run_keyboard_probe(with_clock=False)

    def run_keyboard_probe(self, with_clock):
        data_home = self.root / "xdg with spaces"
        user = data_home / "applications"
        marker = self.root / "injected"
        record = self.root / "args.json"
        session = self.root / "shell-copy"
        session.mkdir()
        (self.root / "i18n").symlink_to(ROOT / "i18n", target_is_directory=True)
        (self.root / "themes").symlink_to(ROOT / "themes", target_is_directory=True)
        menu = session / "modules/startmenu"
        shutil.copytree(MODULE, menu, ignore=shutil.ignore_patterns("__pycache__", "maintenance.py"))
        # Copy, not link: the probe exposes the shortcuts editor state.
        about = menu.parent / "about"
        shutil.copytree(MODULE.parent / "about", about, ignore=shutil.ignore_patterns("__pycache__"))
        # Start imports the settings panel ("../settings"): the partial copy must carry that directory too.
        (menu.parent / "settings").symlink_to(MODULE.parent / "settings", target_is_directory=True)
        about_panel = about / "Panel.qml"
        about_source = about_panel.read_text(encoding="utf-8")
        about_marker = "    KeybindingsService {\n        id: keys\n    }"
        self.assertIn(about_marker, about_source)
        about_panel.write_text(about_source.replace(
            about_marker, "    property alias testKeys: keys\n\n" + about_marker, 1), encoding="utf-8")
        core = session / "core"
        shutil.copytree(ROOT / "shell/core", core)
        theme = core / "Theme.qml"
        # A muted color with alpha (the exports drop it). It reads on the panel in each mode (black on the light
        # one, white on the dark one): an unreadable fixture would leave the glass limit at 0 and the slider off.
        theme.write_text(theme.read_text().replace('tone("muted", text)', 'light ? "#e6000000" : "#e6ffffff"'))
        service = core / "ApplicationService.qml"
        # The probe's failed launch does not send its notice to the desktop.
        service.write_text(service.read_text(encoding="utf-8").replace(
            "Quickshell.execDetached(", 'console.log("NOTICE " + '), encoding="utf-8")
        (session / "ui").symlink_to(ROOT / "shell/ui", target_is_directory=True)
        self.desktop(user, "first.desktop", "Name=Editor\nGenericName=Texto\nExec=/usr/bin/true\n")
        probe = self.root / "probe.py"
        probe.write_text(
            # Renamed into place: whoever sees the record sees all of it.
            f"import json, sys\nfrom pathlib import Path\npartial = Path({str(record) + '.partial'!r})\n"
            f"partial.write_text(json.dumps(sys.argv[1:]))\npartial.replace({str(record)!r})\n",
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
            "import subprocess, sys, time\n"
            "from pathlib import Path\n"
            f"first_attempt = Path({str(self.root / 'attempted')!r})\n"
            "if not first_attempt.exists():\n"
            "    first_attempt.touch()\n"
            "    sys.exit(1)\n"
            "gio = sys.argv[sys.argv.index('--') + 1:]\n"
            "status = subprocess.run(gio, check=False).returncode\n"
            # GIO does not wait for the application: the menu must not move on before it has run.
            "deadline = time.monotonic() + 5\n"
            f"while not Path({str(record)!r}).exists() and time.monotonic() < deadline:\n"
            "    time.sleep(0.02)\n"
            "sys.exit(status)\n",
            encoding="utf-8",
        )
        launcher.chmod(0o700)

        # Keep the real menu and terminal argv builder. Stand in for the
        # systemd user manager so this test never opens a privileged command.
        disk_log = self.root / "disks.log"
        (menu / "disk_actions.py").write_text(
            "import json, sys\n"
            f"with open({str(disk_log)!r}, 'a') as log: log.write(json.dumps(sys.argv[1:]) + '\\n')\n"
            "print(json.dumps({'error': ''}))\n",
            encoding="utf-8",
        )
        test_terminal = self.root / "test-terminal"
        test_terminal.write_text(
            "#!/usr/bin/python3\n"
            "import json, sys\n"
            "from pathlib import Path\n"
            "name = sys.argv[-2]\n"
            "if name == 'install-component': name = sys.argv[-1]\n"
            "if sys.argv[-3] == 'terminal': name = 'cleanup'\n"
            f"with open({str(self.root / 'launches.log')!r}, 'a') as log:\n"
            "    log.write(json.dumps([name, sys.argv[-1]]) + '\\n')\n"
            "args = sys.argv[sys.argv.index('--') + 1:]\n"
            "if args[-1] == 'computer:///': name = 'files'\n"
            "if name in ('mount-at-boot', 'unmount-at-boot'):\n"
            f"    with open({str(disk_log)!r}, 'a') as log: log.write(json.dumps([name, sys.argv[-1]]) + '\\n')\n"
            "    sys.exit(1)  # A failed launch keeps the panel open for the next action.\n"
            f"(Path({str(self.root)!r}) / (name + '.args.json')).write_text(json.dumps(sys.argv[1:]))\n",
            encoding="utf-8",
        )
        test_terminal.chmod(0o700)
        service = core / "MaintenanceService.qml"
        service.write_text(service.read_text().replace('"/usr/bin/systemd-run"', json.dumps(str(test_terminal)))
            .replace("readonly property bool launching: terminal.running",
                "property bool testLaunching: false\n    readonly property bool launching: terminal.running || testLaunching"))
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
            "saved_layout = Path(__file__).with_name('bar-layout.json')\n"
            "layout = json.loads(saved_layout.read_text()) if saved_layout.exists() else {\n"
            "    'left': [['workspaces']], 'center-left': [], 'center': [['clock']], 'center-right': [], 'right': []}\n"
            "if sys.argv[1:] == ['list', '--settings']:\n"
            "    print(json.dumps({'bar': {'position': 'left'}, 'barLayout': layout,\n"
            "        'dock': {'enabled': True, 'autohide': True}, 'modules': [\n"
            "        {'id': 'clock', 'name': 'Reloj', 'enabled': not saved.exists()},\n"
            "        {'id': 'workspaces', 'name': 'Espacios de trabajo', 'enabled': True, 'status': 'active'}]}))\n"
            "elif len(sys.argv) == 4 and sys.argv[1] == 'bar-layout':\n"
            "    assert json.loads(sys.argv[2]) == layout\n"
            "    saved_layout.write_text(sys.argv[3])\n"
            "elif sys.argv[1:] == ['eleven-layout', 'apply']:\n"
            "    Path(__file__).with_name('eleven.json').write_text(json.dumps(sys.argv[1:]))\n"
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
            "native_packages": True, "native_installer": True, "aur_supported": False,
            "flatpak": False, "web_browser": False, "btop": False, "distribution": "fedora",
            "aur": False, "flathub": False, "lutris": False, "thunar": True, "files_launch": True,
            "heroic": {"id": "com.heroicgameslauncher.hgl", "icon": ""},
            "localsend": {"id": "org.localsend.localsend_app", "icon": ""},
            "bitwarden": {"id": "com.bitwarden.desktop", "icon": ""},
            "rustdesk": {"id": "com.rustdesk.RustDesk", "icon": ""},
            "roblox": {"id": "org.vinegarhq.Sober", "icon": ""},
            "ai": {"antigravity": "", "claude": "installed", "grok": "", "codex": "", "hermes": "",
                   "chatgpt": "", "opencode": "", "pi": "installed"},
            "removals": {"packages": True, "user_packages": True, "messaging": ["telegram", "whatsapp"],
                         "ai": ["pi"]},
            "gpus": ["AMD Radeon"], "zones": ["America/Mexico_City", "Europe/Madrid", "UTC"],
        })
        flatpak_apps = json.dumps([{"ref": "app/org.example.Viewer/x86_64/stable",
                                   "name": "Example Viewer", "summary": "Open example files"}])
        native_apps = json.dumps([{"ref": "example", "name": "example"}])
        (menu / "maintenance.py").write_text(
            f"import sys\nprint(dict(zip(('flatpak-apps', 'native-packages'), ({flatpak_apps!r}, {native_apps!r})))"
            f".get(sys.argv[1], {capabilities!r}))\n",
            encoding="utf-8",
        )
        cleanup_listing = json.dumps({"rows": [{"id": "tmp", "size": 4096}, {"id": "cache", "size": 0}],
                                      "folders": [{"name": "large", "size": 104857600, "marked": False, "cost": "rebuild"},
                                                  {"name": "small", "size": 4096, "marked": False, "cost": "thumbnails"}],
                                      "large": 104857600})
        (menu / "cleanup.py").write_text(
            "import json, sys\n"
            f"if sys.argv[1:] == ['list']: print({cleanup_listing!r})\n"
            "elif sys.argv[1:] == ['mark', 'small', 'on']: print(json.dumps(['small']))\n"
            "else: raise SystemExit(1)\n",
            encoding="utf-8",
        )
        # Offscreen Qt lacks layer shell. Replace just the backdrop window and
        # keep the real panel geometry, forwarding, loader and dismissal logic.
        host = (ROOT / "shell/core/PanelHost.qml").read_text(encoding="utf-8")
        host = host.replace('import "BarGeometry.js"', 'import "core/BarGeometry.js"')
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
        # QtTest sends keys, so expose the IME composition state in the copied input.
        panel = menu / "Panel.qml"
        # The removal order is recorded instead of sent: the probe must never reach the real systemd-run.
        removal_order = "removalRunner.running = true;"
        panel_source = panel.read_text(encoding="utf-8")
        self.assertEqual(panel_source.count(removal_order), 1)
        panel.write_text(panel_source.replace(
            removal_order,
            "panel.testRemovals.push(Array.from(removalRunner.command)); "
            "removalRunner.command = panel.testRemovalProgram; removalRunner.running = true;",
        ).replace(
            'objectName: "menuSearch"', 'objectName: "menuSearch"\n                property string preeditText: ""',
        ).replace(
            "    id: panel", "    id: panel\n    property alias testMaintenance: maintenance\n"
            "    property var testRemovals: []\n"
            "    property var testRemovalProgram: []\n"
            "    property alias testShortcuts: shortcutPanel\n"
            "    property alias testDiskRunner: diskRunner\n"
            "    property alias testConfiguration: configuration\n"
            "    property alias testWallpaperDialog: wallpaperFileDialog",
            1,
        ), encoding="utf-8")
        images_dir = self.root / "images"
        images_dir.mkdir()
        maple_image = images_dir / "Maple.png"
        ocean_image = images_dir / "Ocean.png"
        picked_image = images_dir / "Paisaje ñ #1%.png"
        for image in (maple_image, ocean_image, picked_image):
            shutil.copyfile(ROOT / "assets/wallpapers/swayshell-maple-1.png", image)
        (session / "shell.qml").write_text(
            QML_PROBE.replace("WIDGET_URL", json.dumps((menu / "Widget.qml").as_uri()))
            .replace("PANEL_URL", json.dumps((menu / "Panel.qml").as_uri()))
            .replace("MAPLE_PATH", json.dumps(str(maple_image)))
            .replace("OCEAN_PATH", json.dumps(str(ocean_image)))
            .replace("PICKED_URL", json.dumps(picked_image.as_uri()))
            .replace("PICKED_PATH", json.dumps(str(picked_image))),
            encoding="utf-8",
        )
        environment = {
            **os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QPA_PLATFORMTHEME": "generic",
            "QT_QUICK_BACKEND": "software", "XDG_RUNTIME_DIR": str(self.root),
            "XDG_CACHE_HOME": str(self.root), "XDG_CONFIG_HOME": str(self.root),
            "XDG_DATA_DIRS": str(self.root / "empty"), "XDG_DATA_HOME": str(data_home),
            "PATH": f"{self.root}{os.pathsep}{os.defpath}",
            # The probe counts its 100 s from here, not from its first tick: qs may take long to start.
            **(probe_clock(self.PROBE_LIMIT, self.PROBE_TIMEOUT) if with_clock else {}),
        }
        for variable in () if with_clock else ("PROBE_LAUNCHED_AT", "PROBE_LIMIT_MS"):
            environment.pop(variable, None)
        environment.pop("WAYLAND_DISPLAY", None)
        try:
            result = run_in_group(
                [QS, "-p", str(session / "shell.qml"), "--no-color"],
                # About 24 s on an idle computer, its own inner waits included; a loaded one has gone past 45 s.
                env=environment, timeout=self.PROBE_TIMEOUT,
            )
        except subprocess.TimeoutExpired as error:
            self.fail(f"Start menu probe timed out\n{error.stdout!r}\n{error.stderr!r}")
        output = result.stdout + result.stderr
        if not with_clock:
            self.assertEqual(result.returncode, 1, output)
            self.assertIn("STARTMENU_NOCLOCK", output)
            self.assertNotIn("STARTMENU_FAILED", output)
            return
        self.assertEqual(result.returncode, 0, output)
        self.assertIn("STARTMENU_PASSED lock,suspend,hibernate,logout,reboot,poweroff true", output)
        cleanup = json.loads((self.root / "cleanup.args.json").read_text(encoding="utf-8"))
        self.assertIn("swayshell-maintenance-cleanup", cleanup)
        self.assertIn("--expand-environment=no", cleanup)
        self.assertEqual(cleanup[-3:], ["terminal", "en", "cache"])
        self.assertEqual([json.loads(line) for line in (self.root / "disks.log").read_text().splitlines()], [
            ["open", "sda1"], ["unmount", "sda1"], ["mount-at-boot", "1234-ABCD"],
            ["mount-at-boot", "1234-ABCD"], ["unmount-at-boot", "1234-ABCD"],
        ])
        self.assertEqual(json.loads(cli.with_name("saved.json").read_text()), ["apply", "--disable", "clock"])
        self.assertEqual(json.loads(cli.with_name("eleven.json").read_text()), ["eleven-layout", "apply"])
        self.assertEqual(json.loads(cli.with_name("bar-layout.json").read_text()), {
            "left": [["workspaces"]], "center-left": [], "center": [["clock"]], "center-right": [], "right": [],
        })
        self.assertIn("No se pudo abrir la aplicación.", output)
        for error in ("ReferenceError", "TypeError", "Binding loop", "Unable to assign"):
            self.assertNotIn(error, output)
        self.assertTrue(record.is_file(), output)
        self.assertEqual(json.loads(record.read_text(encoding="utf-8")), [literal])
        self.assertFalse(marker.exists())
        for action in ("install-web-apps", "install-flatpak", "install-messaging", "remove-flatpak", "remove-messaging",
                       "remove-user-packages"):
            self.assertFalse((self.root / f"{action}.args.json").exists(), action)
        for action, value, title, entrypoint in (
            ("timezone", "America/Mexico_City", "Time zone", "run"),
            ("install-package", "example", "Install · Packages", "run"),
            ("steam", "", "Steam", "run"),
            ("shell-update", "", "Update swayshell", "run"),
            ("add-flathub", "", "Add Flathub", "run"),
            ("install-flatpak-app", "app/org.example.Viewer/x86_64/stable", "Install · Flatpak", "run"),
            ("heroic", "", "Install · Flatpak", "run-floating"),
            ("localsend", "", "Install · LocalSend", "run-floating"),
            ("remove-localsend", "", "Remove · LocalSend", "run-floating"),
            ("bitwarden", "", "Install · Bitwarden", "run-floating"),
            ("remove-bitwarden", "", "Remove · Bitwarden", "run-floating"),
            ("rustdesk", "", "Install · RustDesk", "run-floating"),
            ("remove-rustdesk", "", "Remove · RustDesk", "run-floating"),
            ("remove-game", "heroic", "Remove · Gaming", "run-floating"),
            ("xbox-cloud-gaming", "", "Xbox Cloud Gaming", "run-floating"),
            ("roblox", "", "Roblox (Sober)", "run-floating"),
            ("install-ai", "antigravity", "Install · AI", "run-floating"),
            ("remove-ai", "pi", "Remove · AI", "run-floating"),
            ("install-mise", "", "Install · mise", "run-floating"),
            ("update-mise", "", "Update · Tools", "run-floating"),
        ):
            arguments = json.loads((self.root / f"{action}.args.json").read_text(encoding="utf-8"))
            self.assertIn("--expand-environment=no", arguments)
            self.assertIn(f"--setenv=XDG_CONFIG_HOME={self.root}", arguments)
            self.assertIn(f"--setenv=XDG_DATA_HOME={data_home}", arguments)
            command = arguments[arguments.index("--") + 1:]
            self.assertEqual(command[:5], ["/usr/bin/foot", "-a", f"swayshell-maintenance-{action}", "-T", title])
            self.assertIn("locked-title=yes", command)
            self.assertEqual(command[command.index("--") + 1:], [
                "/usr/bin/python3", "-B", str(menu / "maintenance.py"), entrypoint, "en", action, value,
            ])
        # Root search: Enter installed Lutris. "All applications": the right click removed Pi a second time.
        launches = [json.loads(line) for line in (self.root / "launches.log").read_text().splitlines()]
        self.assertEqual(launches.count(["lutris", ""]), 1)
        self.assertEqual(launches.count(["remove-ai", "pi"]), 2)
        arguments = json.loads((self.root / "system-information.args.json").read_text())
        information = arguments[arguments.index("--") + 1:]
        self.assertEqual(information[:5], [
            "/usr/bin/foot", "-a", "swayshell-system-information", "-T", "System information",
        ])
        self.assertIn("locked-title=yes", information)
        self.assertIn("120x30", information)
        self.assertIn("--hold", information)
        self.assertEqual(arguments[-4:-1], ["run", "en", "system-information"])
        palette = json.loads(arguments[-1])
        self.assertEqual(set(palette), {"accent", "text", "muted"})
        for color in palette.values():
            self.assertRegex(color, r"^#[0-9a-fA-F]{6}$")
        self.assertEqual(palette["muted"], "#000000")
        self.assertIn(f"colors-dark.foreground={palette['text'][1:]}", information)
        self.assertIn("colors-dark.background=f8fafc", information)
        self.assertIn(f"colors-dark.bright0={palette['muted'][1:]}", information)
        arguments = json.loads((self.root / "files.args.json").read_text())
        command = arguments[arguments.index("--") + 1:]
        self.assertEqual(command[:2] + command[3:], ["/usr/bin/python3", "-B", "files", "computer:///"])
        self.assertTrue(command[2].endswith("scripts/gtk-appearance.py"), command[2])
        arguments = json.loads((self.root / "task-manager.args.json").read_text())
        command = arguments[arguments.index("--") + 1:]
        self.assertEqual(command[:5], ["/usr/bin/foot", "-a", "swayshell-task-manager", "-T", "Task Manager"])
        self.assertEqual(command[command.index("--") + 1:-1], [
            "/usr/bin/python3", "-B", str(menu / "maintenance.py"), "run", "en", "task-manager",
        ])
        task_palette = json.loads(command[-1])
        self.assertEqual(task_palette["base"], "#f8fafc")
        for key, option in (("text", "foreground"), ("muted", "bright0"), ("accent", "selection-background")):
            self.assertIn(f"colors-dark.{option}={task_palette[key][1:]}", command)
        self.assertTrue(any(option.startswith("colors-dark.alpha=") for option in command))
        self.assertIn("locked-title=yes", command)
        self.assertIn("JetBrainsMono Nerd Font:pixelsize=13", command)


QML_PROBE = with_probe_clock("""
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

    function childObject(item, name) {
        for (let i = 0; i < item.data.length; i++)
            if (item.data[i]?.objectName === name)
                return item.data[i];
        return null;
    }

    // Instantiates and selects the row of the first visible entry matching the predicate.
    function listRow(panel, predicate) {
        const list = findButton(panel, "menuList", "objectName");
        const index = panel.visibleEntries.findIndex(predicate);
        require(index >= 0, "The expected row is not listed");
        list.positionViewAtIndex(index, 4); // ListView.Contain
        list.forceLayout();
        list.currentIndex = index;
        return findButton(list.itemAtIndex(index), panel.visibleEntries[index].id, "objectName");
    }

    // What the user sees and what a screen reader hears, not just the row properties.
    function showsInstalled(row) {
        const installed = I18n.t("startmenu.app_installed");
        const label = row && findButton(row, installed, "text");
        return !!label && label.visible && label.width > 0
            && row.Accessible.description.split(" · ").includes(installed);
    }

    function removeItem(menu) {
        for (let i = 0; i < menu.count; i++)
            if (menu.itemAt(i).objectName === "applicationRemove")
                return menu.itemAt(i);
        return null;
    }

    function searchGeometry(panel) {
        const search = findButton(panel, "menuSearch", "objectName");
        const pos = search.mapToItem(panel, 0, 0);
        return [pos.x, pos.y, search.width, search.height].join(",");
    }

    function checkSubmenuSearch(panel) {
        const search = findButton(panel, "menuSearch", "objectName");
        const list = findButton(panel, "menuList", "objectName");
        const geometry = searchGeometry(panel);
        const height = panel.height;
        panel.setPage("development");
        host.press(Qt.Key_Backspace);
        require(panel.page === "install" && panel.visibleEntries[list.currentIndex]?.id === "development",
            "Backspace in Development must return to Install with Development selected");
        panel.setPage("install");
        const installTitle = findButton(panel, "Instalar", "text");
        require(installTitle?.visible && installTitle.color === Theme.muted && !search.cursorVisible,
            "Install must show its themed title in the idle header");
        panel.setPage("remove-messaging");
        const title = findButton(panel, "Mensajería", "text");
        require(title?.visible && searchGeometry(panel) === geometry && panel.height === height,
            "The nested submenu must show its own title in the same header");
        host.press(Qt.Key_Space);
        require(!panel.filtering && title.visible && panel.visibleEntries.some(entry => entry.id === "telegram"),
            "Whitespace must keep the submenu entries visible");
        search.clear();

        host.press(Qt.Key_T);
        require(search.text === "t" && search.cursorVisible && !title.visible && panel.filtering,
            "The first printable key must switch the header to search");
        for (const key of [Qt.Key_E, Qt.Key_L, Qt.Key_E, Qt.Key_G, Qt.Key_R, Qt.Key_A, Qt.Key_M])
            host.press(key);
        // Inside Remove the search only offers to remove what is installed: one row, no install twin.
        const removeMatch = panel.visibleEntries.findIndex(entry => entry.page === "remove-messaging");
        require(removeMatch >= 0 && panel.removing
            && !panel.visibleEntries.some(entry => entry.page === "install-messaging")
            && panel.visibleEntries.filter(entry => entry.app === "messaging:telegram").length === 1
            && panel.visibleEntries[removeMatch].catalogAction === "remove",
            "Search inside Remove must only offer removing Telegram");
        list.forceLayout();
        const row = findButton(list.itemAtIndex(removeMatch), "telegram", "objectName");
        const label = findButton(row, "Telegram", "text");
        const path = findButton(row, "Eliminar › Mensajería", "text");
        require(path?.visible && path.font.pixelSize < label.font.pixelSize && path.y >= label.y + label.height,
            "The result must show its original path below its label");
        search.text = "claude";
        require(panel.visibleEntries.length === 1 && panel.visibleEntries[0].id === "manual-claude"
            && panel.visibleEntries[0].displayOnly
            && panel.visibleEntries[0].detail === "Eliminar a mano (sin desinstalador compatible)",
            "A CLI without a supported uninstaller must show an informative row inside Remove");
        search.text = "pi";
        require(panel.visibleEntries.some(entry => entry.id === "pi" && entry.catalogAction === "remove"),
            "A CLI with a supported uninstaller must offer removal inside Remove");
        search.text = "e";
        list.currentIndex = 0;
        require(panel.visibleEntries.length > 1, "Several removal results are needed to move the selection");
        host.press(Qt.Key_Down);
        require(list.currentIndex === 1, "Down must select the next global result");
        host.press(Qt.Key_Up);
        require(list.currentIndex === 0, "Up must select the previous global result");
        host.press(Qt.Key_Escape);
        require(panel.page === "remove-messaging" && title.visible && !search.text && !search.cursorVisible,
            "Escape must restore the nested submenu and its title");

        host.press(Qt.Key_T);
        host.press(Qt.Key_E);
        host.press(Qt.Key_Backspace);
        require(search.text === "t" && panel.filtering, "Backspace must keep a nonempty search active");
        host.press(Qt.Key_Backspace);
        require(panel.page === "remove-messaging" && title.visible && !panel.filtering,
            "Deleting the last character must restore the nested submenu");
        host.press(Qt.Key_Backspace);
        require(panel.page === "remove", "Backspace in the restored submenu must go to its parent");

        panel.setPage("shortcuts");
        require(findButton(panel, "Atajos", "text")?.visible, "Shortcuts must show its title");
        host.press(Qt.Key_Space);
        require(panel.showingShortcuts && !search.text, "Pressing space in shortcuts must keep their focus");
        search.text = " ";
        require(panel.showingShortcuts && !panel.filtering, "Whitespace must keep the shortcuts visible");
        search.clear();
        for (const key of [Qt.Key_E, Qt.Key_N, Qt.Key_E, Qt.Key_R, Qt.Key_G])
            host.press(key);
        list.forceLayout();
        require(search.text === "energ" && panel.visibleEntries[0]?.id === "energy"
            && findButton(list.currentItem, "Menú principal", "text")?.visible,
            "Typing in Shortcuts must search the menu and show the path of a top-level result");
        host.press(Qt.Key_Escape);
        require(panel.page === "shortcuts" && findButton(panel, "Atajos", "text")?.visible,
            "Escape must return to the Shortcuts submenu");
        for (const key of [Qt.Key_E, Qt.Key_N, Qt.Key_E, Qt.Key_R, Qt.Key_G])
            host.press(key);
        host.press(Qt.Key_Return);
        require(panel.page === "energy" && !search.text, "Enter must open the selected global result");

        panel.setPage("groups");
        require(!search.enabled && !list.visible && findButton(panel, "newGroup-center", "objectName")?.visible,
            "Groups must open the click editor instead of accepting text");

        for (const [page, placeholder] of [["wallpaper-file", "Ruta de la imagen"], ["wallpaper-color", "#RRGGBB"]]) {
            panel.setPage(page);
            require(findButton(panel, placeholder, "text")?.visible && search.cursorVisible,
                "Wallpaper input must show its own placeholder and cursor: " + page);
            require(!panel.statusMessage, "Wallpaper input must open without a footer: " + page);
            search.text = "telegram";
            const actions = page === "wallpaper-file" ? "wallpaper-apply,wallpaper-browse" : "wallpaper-apply";
            require(panel.visibleEntries.map(entry => entry.id).join(",") === actions,
                "Wallpaper input must show its apply action and allow reopening the file picker: " + page);
        }
        panel.setPage("root");

        // Outside Remove: one row per app; installed apps are opened, missing ones installed, nothing while loading.
        search.text = "claude";
        let rows = panel.visibleEntries.filter(entry => entry.app === "ai:claude");
        require(rows.length === 1 && rows[0].catalogAction === "open" && rows[0].page === "ai",
            "An installed CLI must be offered to open, never to reinstall");
        search.text = "codex";
        rows = panel.visibleEntries.filter(entry => entry.app === "ai:codex");
        require(rows.length === 1 && rows[0].catalogAction === "install",
            "A missing CLI must be offered to install");
        search.text = "telegram";
        rows = panel.visibleEntries.filter(entry => entry.app === "messaging:telegram");
        require(rows.length === 1 && rows[0].page === "install-messaging" && rows[0].catalogAction !== "install",
            "An installed app must not be offered to install again and appears once");
        const probe = panel.testMaintenance.loading;
        panel.testMaintenance.loading = true;
        search.text = "codex";
        rows = panel.visibleEntries.filter(entry => entry.app === "ai:codex");
        require(rows.length === 1 && rows[0].displayOnly && !rows[0].catalogAction && !panel.interactive(rows[0]),
            "Nothing must be offered before the installation state is known");
        // The rows of the catalog pages wait for the probe too: inactive, saying so, as search does.
        for (const [group, id] of [["install-messaging", "element"], ["install-gaming", "battlenet"],
                ["ai", "codex"]]) {
            panel.setPage(group);
            const waitingRow = panel.menuEntries.find(entry => entry.id === id);
            require(waitingRow && !panel.interactive(waitingRow)
                && panel.reasonText(waitingRow) === I18n.t("startmenu.maintenance_loading"),
                "A catalog page row must wait for the system probe: " + group + "/" + id);
        }
        panel.setPage("root");
        panel.testMaintenance.loading = probe;
        // apps.py failed: an app listed nowhere is unknown, in search and in its page, and nothing installs it.
        const read = panel.apps.failed;
        panel.apps.failed = true;
        search.text = "element";
        rows = panel.visibleEntries.filter(entry => entry.app === "messaging:element");
        require(rows.length === 1 && rows[0].displayOnly && !rows[0].catalogAction && !panel.interactive(rows[0])
            && rows[0].detail === I18n.t("startmenu.state_unknown"),
            "A failed application list must show the app as unknown, not offer to install it");
        require(panel.statusMessage === I18n.t("startmenu.apps_unknown"),
            "Search must warn that the application list failed: " + panel.statusMessage);
        search.clear();
        panel.setPage("install-messaging");
        const unknown = panel.menuEntries.find(entry => entry.id === "element");
        require(unknown && unknown.detail === I18n.t("startmenu.state_unknown") && !panel.interactive(unknown)
            && panel.reasonText(unknown) === I18n.t("startmenu.apps_unknown"),
            "A page row of unknown state must say so and install nothing");
        // Battle.net is found by its launcher, not by the catalog: it is unknown too.
        panel.setPage("install-gaming");
        const battle = panel.menuEntries.find(entry => entry.id === "battlenet");
        require(battle && battle.unknownState && battle.detail === I18n.t("startmenu.state_unknown")
            && !panel.interactive(battle) && panel.reasonText(battle) === I18n.t("startmenu.apps_unknown"),
            "Battle.net must be unknown, not installable, when the application list failed");
        panel.apps.failed = read;
        // Until apps.py has answered once nothing is offered to install: not Battle.net, not an app of the catalog.
        const readLoaded = panel.apps.loaded;
        const readLoading = panel.apps.loading;
        panel.apps.loaded = false;
        panel.apps.loading = true;
        const waiting = panel.menuEntries.find(entry => entry.id === "battlenet");
        require(waiting && !panel.interactive(waiting) && panel.reasonText(waiting) === I18n.t("startmenu.loading"),
            "Battle.net must not offer installing before the first answer");
        panel.setPage("install-messaging");
        const pending = panel.menuEntries.find(entry => entry.id === "element");
        require(pending && !panel.interactive(pending) && panel.reasonText(pending) === I18n.t("startmenu.loading"),
            "A catalog app must not offer installing before the first answer");
        search.text = "element";
        rows = panel.visibleEntries.filter(entry => entry.app === "messaging:element");
        require(rows.length === 1 && rows[0].displayOnly && !rows[0].catalogAction && !panel.interactive(rows[0]),
            "Search must not offer installing before the first answer");
        search.clear();
        panel.apps.loaded = readLoaded;
        panel.apps.loading = readLoading;
        panel.apps.failed = true;
        const data = panel.testMaintenance.data;
        const withMachine = Object.assign({}, data,
            {removals: Object.assign({}, data.removals, {windows_vm: true})});
        panel.testMaintenance.data = withMachine;
        // Before the probe the guide has asked nothing: the step can be chosen, with no state and no warning,
        // whether the list failed or is still loading. Choosing it asks, and only then is the machine Unknown.
        const wasPending = panel.probePending;
        panel.probePending = true;
        panel.setPage("first-steps");
        for (const [failed, loading] of [[true, false], [false, true]]) {
            panel.apps.loaded = false;
            panel.apps.failed = failed;
            panel.apps.loading = loading;
            const early = panel.menuEntries.find(entry => entry.id === "step-windows");
            require(early && panel.interactive(early) && !early.unknownState
                && early.detail !== I18n.t("startmenu.state_unknown")
                && panel.applicationsReason(early) === "" && panel.unavailableReason(early) === ""
                && panel.statusMessage !== I18n.t("startmenu.apps_unknown")
                && panel.statusMessage !== I18n.t("startmenu.loading"),
                "Before the probe the guide step must be offered without state or warning: " + failed + "/"
                + loading);
        }
        panel.apps.failed = true;
        panel.apps.loading = readLoading;
        panel.probePending = false;
        panel.setPage("tools");
        panel.setPage("first-steps");
        const machine = panel.menuEntries.find(entry => entry.id === "step-windows");
        require(machine && !panel.interactive(machine)
            && panel.unavailableReason(machine) === "startmenu.apps_unknown",
            "The guide must not install a machine of unknown state");
        // The step says Unknown on its row and the footer warns about the list, as the machine row of Tools does.
        require(machine.unknownState && machine.detail === I18n.t("startmenu.state_unknown")
            && panel.statusMessage === I18n.t("startmenu.apps_unknown"),
            "The guide step of an unknown machine must say Unknown and the footer must warn: " + machine.detail
            + " / " + panel.statusMessage);
        // A running action is said before the unknown state of the list: nothing starts meanwhile.
        panel.testMaintenance.testLaunching = true;
        const busyStep = panel.menuEntries.find(entry => entry.id === "step-windows");
        require(busyStep && panel.applicationsReason(busyStep) === "startmenu.apps_unknown"
            && panel.unavailableReason(busyStep) === "settings.working",
            "A running action must be said before an unknown list on the guide step: "
            + (busyStep && panel.unavailableReason(busyStep)));
        panel.setPage("tools");
        const busyRow = panel.menuEntries.find(entry => entry.id === "windows-vm");
        require(busyRow && panel.applicationsReason(busyRow) === "startmenu.apps_unknown"
            && panel.unavailableReason(busyRow) === "settings.working",
            "A running action must be said before an unknown list on a catalog row: "
            + (busyRow && panel.unavailableReason(busyRow)));
        panel.testMaintenance.testLaunching = false;
        require(panel.unavailableReason(busyRow) === "startmenu.apps_unknown",
            "Without a running action the unknown state must be said again");
        // The probe saw the shortcut of the machine gone: that row does not wait for the list, so a list that
        // failed does not make it Unknown, in Tools and in the guide; the other apps stay Unknown.
        panel.testMaintenance.data = Object.assign({}, withMachine, {windows_vm_launcher_gone: "/tmp/gone.desktop"});
        for (const id of ["windows-vm", "repair-windows-vm"]) {
            const goneRow = panel.menuEntries.find(entry => entry.id === id);
            require(goneRow && !goneRow.unknownState && goneRow.detail !== I18n.t("startmenu.state_unknown")
                && panel.applicationsReason(goneRow) === "",
                "A machine whose shortcut is gone must not be Unknown when the list failed: " + id);
        }
        panel.setPage("first-steps");
        const goneStep = panel.menuEntries.find(entry => entry.id === "step-windows");
        require(goneStep && !goneStep.unknownState && goneStep.detail !== I18n.t("startmenu.state_unknown")
            && panel.applicationsReason(goneStep) === ""
            && panel.statusMessage !== I18n.t("startmenu.apps_unknown"),
            "The guide step of a machine whose shortcut is gone must not be Unknown when the list failed: "
            + (goneStep && goneStep.detail));
        panel.setPage("install-messaging");
        const stillUnknown = panel.menuEntries.find(entry => entry.id === "element");
        require(stillUnknown && stillUnknown.unknownState
            && panel.applicationsReason(stillUnknown) === "startmenu.apps_unknown",
            "The other apps must stay Unknown when the list failed, whatever the probe saw of the machine");
        // The same when the machine was never created: nothing in place of the shortcut either, so the row
        // does not wait for the list and offers creating it instead of saying Unknown.
        // The guide has no step for a machine that does not exist, so only the row of Tools is checked.
        panel.testMaintenance.data = Object.assign({}, data,
            {native_installer: true, windows_vm_launcher_gone: "/tmp/gone.desktop"});
        panel.setPage("tools");
        const newRow = panel.menuEntries.find(entry => entry.id === "windows-vm");
        require(newRow && !newRow.unknownState && newRow.detail !== I18n.t("startmenu.state_unknown")
            && panel.applicationsReason(newRow) === "",
            "A machine never created must not be Unknown when the list failed");
        panel.testMaintenance.data = withMachine;
        panel.setPage("first-steps");
        // Without /dev/kvm that is what the machine says, before the unknown state of the list.
        // The machine is still there: only /dev/kvm is missing, so the guide still lists its step.
        panel.testMaintenance.data = Object.assign({}, withMachine, {windows_vm_reason: "startmenu.windows_vm_kvm"});
        require(panel.unavailableReason(machine) === "startmenu.windows_vm_kvm"
            && panel.unavailableReason(panel.windowsVmEntry("windows-vm")) === "startmenu.windows_vm_kvm"
            && panel.unavailableReason(panel.windowsVmEntry("repair-windows-vm")) === "startmenu.windows_vm_kvm",
            "A missing /dev/kvm must be said before an unknown application list");
        const blockedStep = panel.menuEntries.find(entry => entry.id === "step-windows");
        require(!blockedStep.unknownState && blockedStep.detail !== I18n.t("startmenu.state_unknown")
            && panel.reasonText(blockedStep) === I18n.t("startmenu.windows_vm_kvm")
            && panel.statusMessage !== I18n.t("startmenu.apps_unknown"),
            "Without /dev/kvm the guide step must give that reason, not Unknown nor the list warning: "
            + blockedStep.detail + " / " + panel.statusMessage);
        // The same on the row of Tools and in search: the reason of /dev/kvm, never Unknown.
        panel.setPage("tools");
        for (const id of ["windows-vm", "repair-windows-vm"]) {
            const vmRow = panel.menuEntries.find(entry => entry.id === id);
            require(vmRow && !vmRow.unknownState && vmRow.detail !== I18n.t("startmenu.state_unknown")
                && panel.reasonText(vmRow) === I18n.t("startmenu.windows_vm_kvm"),
                "Without /dev/kvm the machine row must give that reason, not Unknown: " + id);
            // The list warning of the footer belongs to the other rows of Tools (LocalSend, Bitwarden...), which
            // are of unknown state; the machine rows themselves must not contribute to it.
            require(panel.applicationsReason(vmRow) === "",
                "Without /dev/kvm the machine row must not ask for the list warning: " + id);
        }
        search.text = "windows virtual machine";
        const searched = panel.visibleEntries.find(entry => entry.id === "windows-vm");
        require(searched && searched.detail !== I18n.t("startmenu.state_unknown")
            && panel.reasonText(searched) === I18n.t("startmenu.windows_vm_kvm"),
            "Search must give the reason of /dev/kvm for the machine, not Unknown");
        require(!panel.visibleEntries.some(entry => entry.app === "tools:windows_vm"
                && panel.applicationsReason(entry) === "startmenu.apps_unknown"),
            "Without /dev/kvm the machine rows of search must not warn about the list");
        // The same while apps.py has not answered yet: the reason of /dev/kvm, never "Loading applications".
        panel.apps.loaded = false;
        panel.apps.loading = true;
        panel.apps.failed = false;
        const waitingVm = panel.visibleEntries.find(entry => entry.id === "windows-vm");
        require(waitingVm && panel.reasonText(waitingVm) === I18n.t("startmenu.windows_vm_kvm")
            && panel.unavailableReason(waitingVm) === "startmenu.windows_vm_kvm"
            && panel.applicationsReason(waitingVm) === "",
            "Search must give the reason of /dev/kvm for the machine while the list is loading");
        panel.setPage("tools");
        for (const id of ["windows-vm", "repair-windows-vm"]) {
            const toolsVm = panel.menuEntries.find(entry => entry.id === id);
            require(toolsVm && panel.unavailableReason(toolsVm) === "startmenu.windows_vm_kvm",
                "Tools must give the reason of /dev/kvm while the list is loading: " + id);
        }
        panel.setPage("first-steps");
        const waitingStep = panel.menuEntries.find(entry => entry.id === "step-windows");
        require(waitingStep && panel.unavailableReason(waitingStep) === "startmenu.windows_vm_kvm"
            && panel.reasonText(waitingStep) === I18n.t("startmenu.windows_vm_kvm"),
            "The guide step must give the reason of /dev/kvm while the list is loading, not Loading");
        panel.apps.loaded = readLoaded;
        panel.apps.loading = readLoading;
        panel.apps.failed = true;
        search.clear();
        panel.testMaintenance.data = data;
        panel.probePending = wasPending;
        panel.setPage("first-steps");
        panel.setPage("root");
        panel.apps.failed = read;
    }

    function checkMouseBack(panel) {
        const list = findButton(panel, "menuList", "objectName");
        const search = findButton(panel, "menuSearch", "objectName");
        const failures = [];
        // Pages whose list may be empty in the fixture (no disks, groups hidden):
        // only the zones that exist are required for them.
        const mayBeEmpty = ["disks", "groups"];
        for (const page of ["install", "security", "disks", "groups", "remove"]) {
            panel.setPage(page);
            panel.back();
            const parent = panel.page;
            for (const button of [Qt.BackButton, Qt.ExtraButton4]) {
                for (const zone of ["search", "firstRow", "blank"]) {
                    panel.setPage(page);
                    list.forceLayout();
                    let target = panel;
                    let x = 1;
                    let y = panel.height - 1;
                    if (zone === "search") {
                        target = search;
                        x = search.width / 2;
                        y = search.height / 2;
                    } else if (zone === "firstRow") {
                        target = list.itemAtIndex(0);
                        if (!target) {
                            // Empty-capable pages have no row; every other page must have one.
                            if (!mayBeEmpty.includes(page))
                                failures.push(page + ":firstRow:" + button + "->missing");
                            continue;
                        }
                        x = target.width / 2;
                        y = target.height / 2;
                    }
                    host.click(target, x, y, button);
                    if (panel.page !== parent)
                        failures.push(page + ":" + zone + ":" + button + "->" + panel.page);
                }
            }
        }
        for (const button of [Qt.BackButton, Qt.ExtraButton4]) {
            panel.setPage("shortcuts");
            const editor = panel.testShortcuts.item?.testKeys;
            if (!editor) {
                failures.push("shortcuts:editor-missing");
                break;
            }
            editor.editIndex = 0;
            host.click(panel, 1, panel.height - 1, button);
            if (panel.page !== "shortcuts" || editor.editIndex !== -1)
                failures.push("shortcuts:edit:" + button + "->" + panel.page + "/" + editor.editIndex);
            host.click(panel, 1, panel.height - 1, button);
            if (panel.page === "shortcuts")
                failures.push("shortcuts:exit:" + button);
        }
        panel.setPage("root");
        require(host.isOpen && !failures.length, "mouse back button failed: " + failures.join(" "));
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
        property var elevenWrites: []
        function saveElevenLayout(operation) { elevenWrites.push(operation); }
        property var crystalWrites: []
        function saveCrystalLayout(operation) { crystalWrites.push(operation); }
        function save(key, value) {
            writes.push(key + ":" + value);
            if (key === "dock.enabled" || key === "dock.autohide") {
                const configuration = host.panelItem.testConfiguration;
                const dock = Object.assign({}, configuration.data.dock, {[key.slice(5)]: value === "true"});
                configuration.data = Object.assign({}, configuration.data, {dock: dock});
            } else if (key === "panelMode") Theme.panelMode = value;
            else if (key === "accent") Theme.accentChoice = value;
            else if (key === "folderColor") Theme.folderColorChoice = value;
            else if (key === "panels.background.mode") Theme.panelBackgroundMode = value;
            else if (key === "panels.background.transparency")
                Theme.panelTransparency = value === "auto" ? value : Number(value);
            else if (key === "background.transparency")
                Theme.background = Object.assign({}, Theme.background, {
                    transparency: value === "auto" ? value : Number(value)
                });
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
            id: wallpaperFixture
            property bool running: false
            property bool loading: false
            property string messageKey: ""
            property var images: [
                {name: "Maple.png", path: MAPLE_PATH, url: "file://" + MAPLE_PATH, aliases: [MAPLE_PATH + ".copy"]},
                {name: "Ocean.png", path: OCEAN_PATH, url: "file://" + OCEAN_PATH}
            ]
            readonly property var current: catalogWallpapers.current
            property WallpaperService catalogSource: WallpaperService {
                id: catalogWallpapers
                images: wallpaperFixture.images
                configuredCurrent: wallpaperFixture.configuredCurrent
            }
            property var configuredCurrent: ({
                desktop: {mode: "fill", path: MAPLE_PATH + ".copy", color: ""},
                lock: {mode: "solid", path: "", color: "#335577"}
            })
            property var calls: []
            function refresh() {}
            function run(action, args) {
                calls.push([action, ...args]);
                if (action === "apply") {
                    const state = args[1] === "solid"
                        ? {mode: "solid", path: "", color: args[2] || "#181825"}
                        : {mode: args[1], path: args[2], color: ""};
                    configuredCurrent = {
                        desktop: args[0] === "lock" ? current.desktop : state,
                        lock: args[0] === "desktop" ? current.lock : state
                    };
                }
                messageKey = action === "restore" ? "wallpaper.restored" : "wallpaper.saved";
            }
        }
        function refreshHibernate() { hibernateChecks++; }
        function can(action) {
            return action === "hibernate" ? hibernateAvailable : available && (action !== "lock" || !lockReason);
        }
        function offered(action) { return can(action); }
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
            onPanelRequested: host.toggle(entry, screen, 220, 30, "top")
        }
    }
    QtObject {
        id: firewall
        property int opened: 0
        property var lastScreen: null
        function openOn(targetScreen) {
            opened++;
            lastScreen = targetScreen;
        }
        property string lastModule: ""
        function openModule(targetScreen, moduleId) {
            lastModule = moduleId;
            openOn(targetScreen);
        }
    }
    QtObject {
        id: exeSaves
        property var lastScreen: null
        function openOn(targetScreen) { lastScreen = targetScreen; }
    }
    ConfigurationWriterService { id: settingsWriter }
    ConfigurationWriterService { id: appearanceProbe }
    PackageWindow { id: catalog; firewall: firewall }
    TextMetrics { id: fallbackGlyph; font.family: Icons.iconFont; font.pixelSize: 24 }
    // As shell.qml does: what launches outlives the menu, which closes at once.
    property int failedLaunches: 0
    ApplicationService {
        id: shellApps
        autoScan: false
        onLaunchFinished: (success, origin) => {
            if (!success)
                root.failedLaunches++;
        }
    }
    ProbeHost {
        id: host
        services: ({power: power, appearance: appearance, settingsWriter: settingsWriter, firewall: firewall,
            packages: catalog, exeSaves: exeSaves, launcher: shellApps})
    }

    Timer {
        interval: 35
        repeat: true
        running: true
        property int phase: 0
        property var removalRow: null
        property int ticks: 0
        property int lastPhase: -1
        // PROBE_CLOCK
        property double phaseSince: 0
        property int actionIndex: 1
        property double nextAt: 0
        property bool verifying: false
        property real menuHeight: 0
        property real menuWidth: 0
        property var originalZones: []
        property int dockChecks: 0

        // Runs check once, while the reload is pending; dockChecks counts the checks that passed.
        function whileLoading(configuration, check) {
            const handler = () => {
                if (!configuration.loading)
                    return;
                configuration.loadingChanged.disconnect(handler);
                check();
                dockChecks++;
            };
            configuration.loadingChanged.connect(handler);
        }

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
            // The limits are in time, not in ticks (#418): a tick lasts at least 35 ms but as long as the probe
            // work in it, so a count of ticks measured how fast this computer spawns the helpers of each reopening
            // (apps.py, the maintenance probe), not whether a condition ever arrives. A phase that does not move
            // in 30 s waits for something that never comes (the slowest legitimate wait is the 10 s launch deadline
            // of shell/core/ApplicationService.qml plus up to 5 s of the fake systemd-run of this test); the
            // whole run, counted from the launch of qs (the test passes it in PROBE_LAUNCHED_AT) and not from the
            // first tick, gets less than the 120 s of the outer timeout, so that the failure is this one, with its
            // state, and not a bare kill. clockMissing() ends with a synchronous Qt.exit(1), unlike the error path
            // below (stop() + Qt.callLater), which has nested QtTest event loops to leave: it fails on the first
            // tick, before any key event is sent, so there is no nested loop yet.
            if (clockMissing())
                return;
            const now = Date.now();
            ++ticks;
            if (phase !== lastPhase) {
                lastPhase = phase;
                phaseSince = now;
            }
            if (now - phaseSince > 30000 || now - launchedAt > limit) {
                throw new Error("timed out after " + (now - launchedAt) + " ms and " + ticks + " ticks, "
                    + (now - phaseSince) + " ms in this phase; menu " + host.isOpen + ", catalog " + catalog.visible
                    + " (" + catalog.catalog + ", " + catalog.entries.length + " entries, " + catalog.message + "), "
                    + "maintenance loading " + panel?.testMaintenance.loading
                    + ", applications loading " + panel?.apps.loading + " loaded " + panel?.apps.loaded
                    + " failed " + panel?.apps.failed);
            }
            // Catalog rows offer nothing until apps.py has answered once.
            if (host.isOpen && panel && panel.apps.loading && !panel.apps.loaded)
                return;
            if (phase === 0 && widget.contractValid && widget.widget.tooltip === "Menú de inicio") {
                widget.widget.togglePanel();
                phase++;
            } else if (phase === 1 && host.isOpen && panel.pages.apps.length === 5 && panel.pages.modules.length) {
                root.require(panel.categories.map(entry => entry.id).join(",") ===
                    "apps,install,remove,update,appearance,modules,system,first-steps,energy", "wrong Spanish root order");
                root.require(!panel.categories.some(entry => entry.id === "security"),
                    "Security must not be a first-level category");
                const securityIds = ["firewall", "disks", "autologin"];
                root.require(panel.pages.security.map(entry => entry.id).join(",") === securityIds.join(","),
                    "Security must contain SELinux and firewall, Disks and automatic login in order");
                for (const id of securityIds) {
                    const owners = Object.keys(panel.pages).filter(page => panel.pages[page].some(entry => entry.id === id));
                    root.require(owners.join(",") === "security", "Security entry duplicated or moved: " + id);
                }
                panel.setPage("system");
                const security = panel.menuEntries.find(entry => entry.id === "security");
                root.require(security?.icon === "locked" && security.submenu, "System must offer Security");
                panel.activate(security);
                root.require(panel.page === "security", "Security must open inside System");
                for (const id of ["autologin", "disks"]) {
                    panel.activate(panel.menuEntries.find(entry => entry.id === id));
                    root.require(panel.page === (id === "autologin" ? "autologin" : "disks"),
                        "Security must reuse the existing page for " + id);
                    panel.back();
                    root.require(panel.page === "security"
                        && panel.visibleEntries[root.findButton(panel, "menuList", "objectName").currentIndex]?.id === id,
                        "Security action returned to the wrong parent or row: " + id);
                }
                panel.back();
                root.require(panel.page === "system"
                    && panel.visibleEntries[root.findButton(panel, "menuList", "objectName").currentIndex]?.id === "security",
                    "Security must return to its row inside System");
                for (const language of ["es", "en"]) {
                    I18n.language = language;
                    for (const [query, id] of [
                        ["inicio sesión automático", "autologin"],
                        ["automatic login", "autologin"],
                        ["montaje automático", "disks"],
                        ["automatic disk mount", "disks"],
                        ["automatic disk mounting", "disks"],
                        ["mounting", "disks"],
                        ["cortafuegos", "firewall"],
                        ["firewall", "firewall"],
                        ["selinux", "firewall"],
                        ["discos", "disks"],
                        ["disks", "disks"]
                    ]) {
                        panel.setPage("root");
                        panel.searchField.text = query;
                        const results = panel.matches.filter(entry => entry.id === id);
                        root.require(results.length === 1 && results[0].page === "security",
                            "Global search must find each Security action once: " + language + " " + query);
                        if (id !== "firewall") {
                            panel.activate(results[0]);
                            root.require(panel.page === (id === "autologin" ? "autologin" : "disks"),
                                "Search opened the wrong Security page: " + id);
                            panel.back();
                            root.require(panel.page === "security"
                                && panel.visibleEntries[root.findButton(panel, "menuList", "objectName").currentIndex]?.id === id,
                                "Search result returned to the wrong Security row: " + id);
                            panel.back();
                            root.require(panel.page === "system", "Search result lost the System parent");
                        }
                    }
                    for (const query of ["puertos", "ports", "puerto", "port"]) {
                        panel.setPage("root");
                        panel.searchField.text = query;
                        const results = panel.matches.filter(entry => entry.id === "firewall");
                        root.require(results.length === 1 && results[0].page === "security",
                            "Global search must find Firewall once by a port substring: " + language + " " + query);
                    }
                    for (const query of ["booleanos", "booleans", "contextos", "contexts",
                                         "avisos", "alerts", "setroubleshoot"]) {
                        panel.setPage("root");
                        panel.searchField.text = query;
                        const results = panel.matches.filter(entry => entry.id === "firewall");
                        root.require(results.length === 1 && results[0].page === "security",
                            "Global search must find SELinux by what its window shows: " + language + " " + query);
                    }
                    for (const query of ["Security", "Seguridad"]) {
                        panel.setPage("root");
                        panel.searchField.text = query;
                        for (const id of securityIds)
                            root.require(panel.matches.filter(entry => entry.id === id).length === 1,
                                "Security keyword must find each action once: " + query + " " + id);
                    }
                }
                I18n.language = "es";
                panel.setPage("root");
                const originalDiskData = panel.maintenanceData;
                // The probe may still be running here; while it does, every disk action says "loading".
                const diskProbe = panel.testMaintenance.loading;
                panel.testMaintenance.loading = false;
                panel.testMaintenance.data = Object.assign({}, originalDiskData, {disks: [{
                    name: "sda1", uuid: "1234-ABCD", label: "DATA", mountpoint: "/mnt/data",
                    status: "startmenu.disks_at_boot", enabled: true, actionable: true, system: false
                }]});
                const diskId = "disk-1234-ABCD";
                const actions = () => panel.pages[diskId];
                const actionNames = () => actions().map(entry => entry.diskAction).join(",");
                root.require(panel.pages.disks.map(entry => entry.id).join(",") === diskId
                    && panel.pages.disks[0].label === "DATA" && panel.pages.disks[0].submenu,
                    "Disks must list one row per disk, identified by UUID");
                root.require(actionNames() === "open,unmount,boot,repair",
                    "Disk actions missing: " + actionNames());
                root.require(actions()[2].label === I18n.t("startmenu.disks_disable"),
                    "Boot mount action does not reflect enabled state");
                root.require(actions()[3].label === I18n.t("startmenu.disks_repair")
                    && panel.unavailableReason(Object.assign({page: diskId}, actions()[3]))
                        === "startmenu.disks_already_shown",
                    "A visible disk must explain why there is nothing to show");
                panel.setPage("disks");
                panel.activate(panel.menuEntries[0]);
                root.require(panel.page === diskId && panel.pageTitle === "DATA"
                    && panel.menuEntries.length === 4, "Disk row must open its actions");
                panel.back();
                root.require(panel.page === "disks"
                    && panel.visibleEntries[root.findButton(panel, "menuList", "objectName").currentIndex]?.id === diskId,
                    "Disk actions must return to their disk row");
                panel.testMaintenance.data = Object.assign({}, originalDiskData, {disks: [
                    {name: "sda1", uuid: "1234-ABCD", label: "DATA", mountpoint: "",
                        status: "startmenu.disks_available", enabled: false, actionable: true, system: false},
                    {name: "sdb1", uuid: "", label: "", mountpoint: "",
                        status: "startmenu.disks_no_uuid", enabled: false, actionable: false, system: false},
                    {name: "sdc1", uuid: "AAAA-BBBB", label: "CLONE", mountpoint: "",
                        status: "startmenu.disks_available", enabled: false, actionable: true, system: false},
                    {name: "sdd1", uuid: "AAAA-BBBB", label: "CLONE", mountpoint: "",
                        status: "startmenu.disks_available", enabled: false, actionable: true, system: false}
                ]});
                const rowIds = panel.pages.disks.map(entry => entry.id).join(",");
                root.require(rowIds === "disk-1234-ABCD,disk-sdb1,disk-AAAA-BBBB-sdc1,disk-AAAA-BBBB-sdd1",
                    "Disk rows must be unique: " + rowIds);
                root.require(actionNames() === "open,unmount,boot,repair",
                    "An unmounted disk must keep its four actions");
                root.require(panel.unavailableReason(Object.assign({page: diskId}, actions()[1]))
                    === "startmenu.disks_not_mounted", "Unmount must be disabled when not mounted");
                root.require(panel.unavailableReason(Object.assign({page: diskId}, actions()[3]))
                    === "startmenu.disks_show_needs_boot", "Show in files needs a startup mount");
                panel.page = "disks";
                panel.diskMessage = "startmenu.disks_mount_failed";
                panel.page = "root";
                root.require(panel.statusMessage === I18n.t("startmenu.disks_mount_failed"),
                    "Disk errors from search are hidden outside the disk page");
                panel.page = "disks";
                root.require(panel.statusMessage === I18n.t("startmenu.disks_mount_failed"),
                    "Disk error disappeared during navigation or list refresh");
                panel.diskMessageOwner = "sda1";
                panel.setPage(diskId);
                root.require(panel.diskMessage === "startmenu.disks_mount_failed",
                    "A disk must keep its own error when its page is opened again");
                panel.diskMessageOwner = "sdb1";
                panel.setPage(diskId);
                root.require(panel.diskMessage === "", "Another disk's page must not show the previous error");
                panel.diskMessageOwner = "";
                panel.testMaintenance.data = Object.assign({}, originalDiskData, {disks: [{
                    name: "sda1", uuid: "1234-ABCD", label: "DATA", mountpoint: "/mnt/data",
                    status: "startmenu.disks_hidden_in_files", enabled: true, actionable: true, system: false,
                    repair: true
                }]}, {foot: true, terminal: true});
                panel.testMaintenance.loading = false;
                root.require(panel.pages.disks.length === 1
                    && panel.pages.disks[0].description === I18n.t("startmenu.disks_hidden_in_files"),
                    "A hidden disk must stay a single row that says so");
                root.require(actionNames() === "open,unmount,boot,repair"
                    && panel.unavailableReason(Object.assign({page: diskId}, actions()[3])) === "",
                    "A hidden disk must offer to show itself");
                const hidden = panel.testMaintenance.data;
                for (const reason of ["", "startmenu.disks_labels_unsupported"]) {
                    panel.testMaintenance.data = Object.assign({}, hidden,
                        {disks: [Object.assign({}, hidden.disks[0], {icons: reason})]});
                    root.require(actionNames() === "open,unmount,boot,repair,icons"
                        && panel.unavailableReason(Object.assign({page: diskId}, actions()[4])) === reason,
                        "The label repair row must follow the probe: " + actionNames());
                }
                panel.testMaintenance.data = hidden;
                const reasons = () => actions()
                    .map(entry => panel.unavailableReason(Object.assign({page: diskId}, entry))).join(",");
                const loadingReason = "startmenu.maintenance_loading";
                panel.page = "disks";
                panel.testMaintenance.loading = true;
                root.require(reasons() === Array(4).fill(loadingReason).join(",")
                    && panel.unavailableReason(panel.menuEntries[0]) === loadingReason
                    && panel.statusMessage === I18n.t(loadingReason),
                    "Disks must wait for the probe: " + reasons());
                panel.testMaintenance.loading = false;
                panel.testMaintenance.data = Object.assign({}, panel.maintenanceData, {disks: [{
                    name: "sda1", uuid: "1234-ABCD", label: "DATA", mountpoint: "/",
                    status: "startmenu.disks_system_partition", enabled: false, actionable: false, system: true
                }]});
                root.require(reasons() === Array(4).fill("startmenu.disks_system_partition").join(","),
                    "A system partition must disable every action: " + reasons());
                panel.testMaintenance.data = Object.assign({}, panel.maintenanceData, {disks: [{
                    name: "sda1", uuid: "1234-ABCD", label: "DATA", mountpoint: "/var/mnt/DATA",
                    status: "startmenu.disks_mnt_link", enabled: false, actionable: false, system: false,
                    mnt_link: true
                }]});
                root.require(reasons() === Array(4).fill("startmenu.disks_mnt_link").join(","),
                    "A disk behind a rejected /mnt link must name the link: " + reasons());
                panel.testMaintenance.data = Object.assign({}, panel.maintenanceData, {disks: [{
                    name: "sda1", uuid: "1234-ABCD", label: "DATA", mountpoint: "",
                    status: "startmenu.disks_mnt_absent", status_args: {name: "/var/mnt"},
                    enabled: false, actionable: false, system: false, mnt_link: false,
                    boot_link: true, mnt_missing: true
                }]});
                // Estado real de entries(): sin montar y sin mnt_link; solo montar al iniciar y reparar nombran la carpeta.
                const absentText = I18n.t("startmenu.disks_mnt_absent", {name: "/var/mnt"});
                const absentRow = panel.diskRows[0].description;
                const absentReasons = actions()
                    .map(entry => panel.reasonText(Object.assign({page: diskId}, entry)));
                root.require(absentText.includes("/var/mnt") && !absentText.includes("{")
                    && absentText !== I18n.t("startmenu.disks_mnt_link")
                    && absentRow === absentText && absentReasons.length === 4
                    && absentReasons[2] === absentText && absentReasons[3] === absentText
                    && absentReasons[0] === ""
                    && absentReasons[1] === I18n.t("startmenu.disks_not_mounted"),
                    "The missing /mnt folder must be named in the menu row and in the boot and repair reasons: "
                    + absentRow + " | " + absentReasons.join(" | "));
                panel.testMaintenance.data = Object.assign({}, panel.maintenanceData, {disks: [{
                    name: "sda1", uuid: "1234-ABCD", label: "DATA", mountpoint: "/var/mnt/DATA",
                    status: "startmenu.disks_at_boot", enabled: true, actionable: true, system: false,
                    mnt_link: true
                }]}, {foot: true, terminal: true});
                root.require(reasons() === "startmenu.disks_mnt_link,startmenu.disks_mnt_link,,"
                    + "startmenu.disks_already_shown",
                    "Its own line must stay removable while open and unmount are blocked: " + reasons());
                panel.testMaintenance.data = Object.assign({}, panel.maintenanceData, {disks: [{
                    name: "sda1", uuid: "1234-ABCD", label: "DATA", mountpoint: "",
                    status: "startmenu.disks_mnt_link", enabled: false, actionable: false, system: false,
                    boot_link: true
                }]});
                root.require(reasons() === ",startmenu.disks_not_mounted,startmenu.disks_mnt_link,"
                    + "startmenu.disks_mnt_link",
                    "An unmounted disk behind a rejected /mnt link must say why boot and repair do nothing: "
                    + reasons());
                panel.testMaintenance.data = Object.assign({}, panel.maintenanceData, {disks: [{
                    name: "sda1", uuid: "1234-ABCD", label: "DATA", mountpoint: "",
                    status: "startmenu.disks_in_fstab", enabled: false, actionable: false, system: false
                }]});
                root.require(reasons() === ",startmenu.disks_not_mounted,startmenu.disks_in_fstab,"
                    + "startmenu.disks_in_fstab", "A foreign fstab line must say why: " + reasons());
                panel.setPage(diskId);
                panel.testMaintenance.loading = false;
                panel.testMaintenance.data = Object.assign({}, panel.maintenanceData, {disks: [{
                    name: "sdb1", uuid: "5678-EF01", label: "OTHER", mountpoint: "",
                    status: "startmenu.disks_available", enabled: false, actionable: true, system: false
                }]});
                panel.back();
                root.require(panel.page === "disks"
                    && root.findButton(panel, "menuList", "objectName").currentIndex === 0,
                    "Back from an unplugged disk must select the first row");
                panel.page = "root";
                panel.testMaintenance.data = originalDiskData;
                panel.testMaintenance.loading = diskProbe;
                root.require(panel.pages.system.map(entry => entry.id).join(",") ===
                    "task-manager,system-information,settings,cleanup,shortcuts,defaults,ssh-server,exe-saves,security",
                    "wrong Spanish System order");
                root.require(panel.pages.system.find(entry => entry.id === "cleanup")?.label === "Limpieza"
                    && panel.pages.system.find(entry => entry.id === "exe-saves")?.label === "Guardados de .exe",
                    "System must include the localized labels for Cleanup and EXE saves");
                root.require(!panel.categories.some(entry => entry.id === "gaming")
                    && panel.pages.install.find(entry => entry.id === "install-gaming").icon === "gamepad"
                    && Icons.glyph("gamepad"), "Games live only under Install, with their gamepad icon");
                const entries = panel.categories.concat(panel.pages.install, panel.pages.system, panel.pages.security, panel.pages.update);
                for (const [entry, icon] of Object.entries({install: "download", remove: "trash",
                    "install-packages": "package", "install-web-apps": "web", "install-flatpak": "flatpak",
                    "install-messaging": "chat", "task-manager": "cpu", "firewall": "firewall", "exe-saves": "package",
                    "ssh-server": "locked", "update-mise": "tools"})) {
                    root.require(entries.find(row => row.id === entry)?.icon === icon && Icons.nerd[icon] && Icons.unicode[icon],
                        entry + " lacks its dedicated icon");
                }
                for (const family of [Icons.nerd, Icons.unicode]) {
                    const set = ["download", "trash", "package", "web", "flatpak", "chat", "aur", "shell-update", "tools"];
                    root.require(new Set(set.map(id => family[id]).filter(Boolean)).size === set.length,
                        "maintenance glyphs are missing or shared");
                }
                Theme.iconSet = "unicode";
                for (const icon of ["download", "trash", "package", "web", "flatpak", "chat", "aur", "shell-update", "tools"]) {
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
                panel.setPage("defaults");
                list.forceLayout();
                for (const [role, glyph] of Object.entries({browser: "web", files: "folder", terminal: "terminal",
                    editor: "text-editor", images: "wallpaper", video: "video"})) {
                    const row = root.findButton(panel, "defaults-" + role, "objectName");
                    root.require(row?.icon === Icons.glyph(glyph) && !row.entry.appIcon && String(row.iconSource) === "",
                        "Default role must use its own glyph: " + role);
                }
                panel.setPage("root");
                list.forceLayout();
                root.require(list.contentHeight <= list.height + 1, "root rows do not all fit");
                const steps = root.findButton(panel, "first-steps", "objectName");
                const energy = root.findButton(panel, "energy", "objectName");
                const lastRowGap = energy.mapToItem(list, 0, 0).y - steps.mapToItem(list, 0, steps.height).y;
                const rootRowsHeight = panel.categories.length * Theme.menuRowHeight
                    + (panel.categories.length - 1) * Theme.menuRowSpacing;
                root.require(Math.abs(lastRowGap - panel.rowSpacing) <= 1 && panel.rootRowsHeight === rootRowsHeight,
                    "Power must follow First steps with standard row spacing");
                host.move(steps, steps.width / 2, 1);
                host.move(steps);
                root.require(steps.selected && list.currentIndex === 7, "mouse motion did not select First steps");
                host.press(Qt.Key_Down);
                root.require(energy.selected && !steps.selected, "keyboard did not take over pointer selection");
                panel.setPage("root");
                root.require(list.currentIndex === 0 && !steps.selected, "a stationary pointer stole page selection");
                host.move(steps, steps.width / 2 + 2, steps.height / 2);
                root.require(steps.selected, "pointer did not take over again after moving");
                for (const key of [Qt.Key_T, Qt.Key_E, Qt.Key_X, Qt.Key_T, Qt.Key_O])
                    host.press(key);
                // Settings is found by its «Tamaño del texto» search words. Search is by substring, so «contextos»
                // (SELinux) also contains «texto»: it scores lower than Settings, which has «texto» as a word, and comes last.
                root.require(panel.matches.length === 5
                    && panel.matches.filter(match => match.parentLabel === "Aplicaciones").length === 2
                    && panel.matches.some(match => match.parentLabel === "Sistema › Predeterminadas")
                    && panel.matches.filter(match => match.id === "settings").length === 1
                    && panel.matches.filter(match => match.id === "firewall").length === 1
                    && panel.matches[4].id === "firewall"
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
                root.checkSubmenuSearch(panel);
                root.checkMouseBack(panel);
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
                const clock = panel.menuEntries.find(entry => entry.id === "clock");
                root.require(clock.module.enabled, "module snapshot not loaded");
                root.require(!panel.interactive(clock) && panel.statusMessage === I18n.t("settings.working"),
                    "module toggle did not immediately lock the write");
                panel.activate(clock); // A rapid second activation must not enqueue another write.
                phase = 21;
            } else if (phase === 21 && panel?.pages.modules.find(entry => entry.id === "clock")?.module.enabled === false
                && panel.interactive(panel.menuEntries.find(entry => entry.id === "clock"))) {
                root.require(panel.statusMessage === I18n.t("settings.saved"),
                    "module save did not refresh the snapshot");
                panel.activate(panel.menuEntries.find(entry => entry.id === "clock"));
                phase = 30;
            } else if (phase === 30 && settingsWriter.messageKey === "settings.apply_failed"
                && panel.interactive(panel.menuEntries.find(entry => entry.id === "clock"))) {
                const clock = root.findButton(panel, "clock", "objectName");
                root.require(!clock.Accessible.checked && panel.statusMessage === I18n.t("settings.apply_failed"),
                    "failed module save did not restore the toggle and expose the error");
                host.click(root.findButton(panel, "groups", "objectName"));
                phase = 70;
            } else if (phase === 70 && root.findButton(panel, "barChip-workspaces", "objectName")?.interactive) {
                const chip = root.findButton(panel, "barChip-workspaces", "objectName");
                root.require(chip.icon, "each chip needs an icon");
                host.click(chip);
                phase = 71;
            } else if (phase === 71) {
                const actions = root.findButton(panel, "barLayoutActions", "objectName");
                actions.forceLayout();
                const join = root.findButton(actions.contentItem, "Unir a Centro · Reloj");
                root.require(join?.visible, "the chip menu must offer the existing center group");
                // With the keypad Enter; the next action of this menu is taken with the pointer.
                join.forceActiveFocus(Qt.TabFocusReason);
                host.press(Qt.Key_Enter);
                phase = 72;
            } else if (phase === 72 && root.findButton(panel, "restoreBarLayout", "objectName")?.interactive) {
                const chip = root.findButton(panel, "barChip-workspaces", "objectName");
                const clock = root.findButton(panel, "barChip-clock", "objectName");
                root.require(chip.parent === clock.parent, "the new snapshot must show both chips in one group");
                host.click(root.findButton(panel, "newGroup-left", "objectName"));
                phase = 73;
            } else if (phase === 73) {
                const actions = root.findButton(panel, "barLayoutActions", "objectName");
                actions.forceLayout();
                const clock = root.findButton(actions.contentItem, "Reloj");
                root.require(clock?.visible, "New group must offer a first module");
                host.click(clock);
                phase = 74;
            } else if (phase === 74 && root.findButton(panel, "restoreBarLayout", "objectName")?.interactive) {
                const chip = root.findButton(panel, "barChip-workspaces", "objectName");
                const clock = root.findButton(panel, "barChip-clock", "objectName");
                root.require(chip.parent !== clock.parent, "New group must split the selected module");
                host.click(root.findButton(panel, "restoreBarLayout", "objectName"));
                phase = 75;
            } else if (phase === 75 && root.findButton(panel, "barChip-clock", "objectName")?.interactive) {
                root.require(!root.findButton(panel, "restoreBarLayout", "objectName").interactive,
                    "Restore must recover the initial arrangement");
                host.click(root.findButton(panel, "barLayoutBack", "objectName"));
                root.require(panel.page === "modules", "Back must return to the Modules entry point");
                settingsWriter.testLauncher += "-missing";
                panel.activate(panel.menuEntries.find(entry => entry.id === "clock"));
                phase = 32;
            } else if (phase === 32 && !settingsWriter.running && settingsWriter.messageKey === "settings.apply_failed"
                && panel.interactive(panel.menuEntries.find(entry => entry.id === "clock"))) {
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
            } else if (phase === 2) {
                const target = panel.matches.findIndex(entry => entry.label === "Visor" && entry.page === "apps");
                root.require(target >= 0 && panel.matches.some(entry => entry.page === "defaults"),
                    "Search from Apps must include the desktop launcher and the matching Defaults submenu");
                for (let i = 0; i < target; i++)
                    host.press(Qt.Key_Down);
                host.press(Qt.Key_Return);
                phase++;
            } else if (phase === 3 && !host.isOpen && root.failedLaunches === 1) {
                // The first attempt fails with the menu already gone: asked for again, it launches.
                widget.widget.togglePanel();
                phase = 300;
            } else if (phase === 300 && host.isOpen) {
                panel.activate(panel.menuEntries.find(entry => entry.id === "apps"));
                for (const key of [Qt.Key_T, Qt.Key_E, Qt.Key_X, Qt.Key_T, Qt.Key_O])
                    host.press(key);
                phase = 301;
            } else if (phase === 301) {
                const target = panel.matches.findIndex(entry => entry.label === "Visor" && entry.page === "apps");
                root.require(target >= 0, "The launcher must still be found after a failed launch");
                for (let i = 0; i < target; i++)
                    host.press(Qt.Key_Down);
                host.press(Qt.Key_Return);
                phase = 4;
            } else if (phase === 4 && !host.isOpen && !shellApps.launchPending) {
                I18n.language = "en";
                if (widget.widget.tooltip === "Start menu") {
                    power.available = true;
                    power.hibernateAvailable = true;
                    widget.widget.togglePanel();
                    phase = 400;
                }
            } else if (phase >= 400 && phase <= 405 && host.isOpen && !panel.testMaintenance.loading
                       && !panel.testMaintenance.launching && !panel.testDiskRunner.running) {
                // One disk action per phase: each launches a process that the next phase waits for.
                if (phase === 405) {
                    panel.localMessage = "";
                    panel.testMaintenance.refresh();
                    phase = 5;
                } else {
                    const [action, enabled] = [["open", false], ["unmount", false], ["boot", false],
                        ["repair", true], ["boot", true]][phase - 400];
                    panel.testMaintenance.data = Object.assign({}, panel.maintenanceData, {
                        foot: true, terminal: true, disks: [{
                            name: "sda1", uuid: "1234-ABCD", label: "DATA", mountpoint: "/mnt/data",
                            status: "startmenu.disks_available", enabled, actionable: true, system: false,
                            repair: action === "repair"
                        }]});
                    const entry = panel.pages["disk-1234-ABCD"].find(row => row.diskAction === action);
                    const row = Object.assign({page: "disk-1234-ABCD"}, entry);
                    root.require(panel.interactive(row), "Disk action must be enabled: " + action);
                    panel.activate(row);
                    phase++;
                }
            } else if (phase === 5 && host.isOpen && panel.pages.apps.length === 5
                       && panel.currentChoice("bar-position") === "left") {
                root.require(panel.page === "root", "reopening did not reset navigation");
                root.require(panel.categories.map(entry => entry.id).join(",") ===
                    "apps,install,remove,update,appearance,modules,system,first-steps,energy", "wrong English root order");
                root.require(power.hibernateChecks === 3 && panel.powerActions.some(entry => entry.id === "hibernate"),
                    "reopening did not refresh or expose supported hibernation");
                panel.activate(panel.menuEntries.find(entry => entry.id === "appearance"));
                root.require(panel.page === "appearance" && panel.height === menuHeight && panel.width === menuWidth
                    && root.findButton(panel, "menuSearch", "objectName").visible, "Appearance changed menu geometry");
                // The Layout section follows Wallpapers, and only for a theme that has a layout.
                const loaded = panel.testConfiguration.data;
                const sections = themeName => {
                    panel.testConfiguration.data = Object.assign({}, loaded, {themeName});
                    return panel.menuEntries.map(entry => entry.label).join(",");
                };
                const common = "Bar,Panels,Theme,Fonts,Wallpapers";
                for (const [themeName, expected] of [["eleven", common + ",Layout"],
                        ["crystalshell", common + ",Layout"], ["retro-terminal", common]])
                    root.require(sections(themeName) === expected,
                        "Appearance sections are out of order for " + themeName);
                panel.testConfiguration.data = loaded;
                root.require(panel.menuEntries.map(entry => entry.label).join(",") === common,
                    "Appearance sections are out of order");
                panel.activate(panel.menuEntries.find(entry => entry.id === "appearance-bar"));
                root.require(panel.menuEntries.map(entry => entry.id).join(",") ===
                    "tasks,taskbar-grouping,style,bgmode,bar-position,menu-position,"
                    + "dock-enabled,dock-position,dock-autohide",
                    "Unexpected Bar entries: " + panel.menuEntries.map(entry => entry.id).join(","));
                root.require(panel.menuEntries.find(entry => entry.id === "bar-position")?.label === "Bar position"
                    && panel.menuEntries.find(entry => entry.id === "menu-position")?.label === "Menu position",
                    "Bar must show the short position labels");
                panel.activate(panel.menuEntries.find(entry => entry.id === "bar-position"));
                root.require(panel.menuEntries.map(entry => entry.label).join(",") === "Top,Right,Bottom,Left",
                    "Bar position must list all four edges");
                const left = root.findButton(panel, "Left");
                root.require(left?.selected && left.detail === "✓", "The saved bar edge must be selected");
                panel.activate(panel.menuEntries.find(entry => entry.id === "right"));
                root.require(appearance.writes[0] === "position:right", "The selected bar edge must be saved");
                panel.back();
                panel.activate(panel.menuEntries.find(entry => entry.id === "menu-position"));
                root.require(panel.menuEntries.map(entry => entry.id).join(",") === "button,center"
                    && panel.menuEntries.map(entry => entry.label).join(",") === "Next to button,Centered"
                    && panel.menuEntries.every(entry => !entry.description), "Expected only the position labels");
                host.startMenuPosition = "center";
                root.require(host.centered, "the start menu did not use centered placement");
                host.startMenuPosition = "button";
                root.require(!host.centered, "the default did not use button placement");
                panel.back();
                phase = 500;
            } else if (phase === 500 && host.isOpen && !panel.testConfiguration.busy) {
                const configuration = panel.testConfiguration;
                const requireBlocked = (reason, state) => {
                    const count = appearance.writes.length;
                    for (const id of ["dock-enabled", "dock-autohide"]) {
                        const row = panel.menuEntries.find(entry => entry.id === id);
                        root.require(!panel.interactive(row) && panel.unavailableReason(row) === reason,
                            "Dock switch must wait with " + state + ": " + id);
                        panel.activate(row);
                    }
                    root.require(appearance.writes.length === count, "Dock switch wrote with " + state);
                };
                configuration.data = null;
                configuration.failed = true;
                requireBlocked("settings.load_failed", "a failed load");
                configuration.failed = false;
                requireBlocked("settings.working", "no data");
                whileLoading(configuration, () => requireBlocked("settings.working", "a pending load"));
                configuration.reload();
                phase = 501;
            } else if (phase === 501 && host.isOpen && dockChecks === 1 && !panel.testConfiguration.busy) {
                const configuration = panel.testConfiguration;
                configuration.data = Object.assign({}, configuration.data, {dock: {enabled: true, autohide: false}});
                const list = root.findButton(panel, "menuList", "objectName");
                list.currentIndex = panel.visibleEntries.findIndex(entry => entry.id === "dock-autohide");
                const row = panel.visibleEntries[list.currentIndex];
                root.require(row?.switchOn === false && panel.interactive(row), "Dock auto-hide must start off");
                panel.activate(row);
                root.require(appearance.writes.pop() === "dock.autohide:true", "A switched off row must save true");
                root.require(panel.page === "appearance-bar", "A dock switch must not leave the Bar page");
                const count = appearance.writes.length;
                whileLoading(configuration, () => {
                    for (let press = 0; press < 2; press++)
                        panel.activate(panel.menuEntries.find(entry => entry.id === "dock-autohide"));
                    root.require(appearance.writes.length === count, "A dock switch wrote again during the reload");
                });
                appearance.running = true;
                appearance.running = false;
                phase = 502;
            } else if (phase === 502 && host.isOpen && dockChecks === 2 && !panel.testConfiguration.busy) {
                const list = root.findButton(panel, "menuList", "objectName");
                const selected = panel.visibleEntries[list.currentIndex];
                root.require(selected?.id === "dock-autohide" && selected.switchOn === true,
                    "The reload must keep Dock auto-hide selected and on");
                host.press(Qt.Key_Return);
                root.require(appearance.writes.pop() === "dock.autohide:false", "A switched on row must save false");
                const enabled = panel.menuEntries.find(entry => entry.id === "dock-enabled");
                root.require(enabled?.switchOn === true && panel.interactive(enabled), "The dock must start on");
                panel.activate(enabled);
                root.require(appearance.writes.pop() === "dock.enabled:false", "A switched on dock must save false");
                panel.activate(panel.menuEntries.find(entry => entry.id === "dock-position"));
                root.require(panel.menuEntries.map(entry => entry.id).join(",") === "top,right,bottom,left",
                    "Dock position must list all four edges");
                panel.activate(panel.menuEntries.find(entry => entry.id === "left"));
                root.require(appearance.writes.pop() === "dock.position:left", "The dock edge must be saved");
                panel.back();
                root.require(panel.page === "appearance-bar", "Back from the dock edge must return to Bar");
                phase = 503;
            } else if (phase === 503 && host.isOpen && !panel.testConfiguration.busy) {
                // Moving down before a save finishes: the new data must not jump to the first row.
                const list = root.findButton(panel, "menuList", "objectName");
                list.currentIndex = panel.visibleEntries.findIndex(entry => entry.id === "dock-enabled");
                host.press(Qt.Key_Return);
                appearance.writes.pop();
                whileLoading(panel.testConfiguration, () => {
                    host.press(Qt.Key_Down);
                    root.require(panel.visibleEntries[list.currentIndex]?.id === "dock-position",
                        "Down must reach Dock position during the reload");
                });
                appearance.running = true;
                appearance.running = false;
                phase = 504;
            } else if (phase === 504 && host.isOpen && dockChecks === 3 && !panel.testConfiguration.busy) {
                const list = root.findButton(panel, "menuList", "objectName");
                root.require(panel.visibleEntries[list.currentIndex]?.id === "dock-position",
                    "The reload after a save must keep Dock position selected");
                panel.searchField.text = "dock";
                list.currentIndex = panel.visibleEntries.findIndex(entry => entry.id === "dock-autohide");
                root.require(list.currentIndex > 0, "Dock auto-hide must not be the first dock result");
                panel.activate(panel.visibleEntries[list.currentIndex]);
                appearance.writes.pop();
                root.require(panel.visibleEntries[list.currentIndex]?.id === "dock-autohide",
                    "A switch in the search results must keep its row selected");
                panel.searchField.text = "dock ";
                root.require(list.currentIndex === 0, "A changed search must select the first result");
                panel.searchField.text = "";
                panel.back();
                panel.activate(panel.menuEntries.find(entry => entry.id === "appearance-panels"));
                const transparency = root.findButton(panel, "transparencySlider", "objectName");
                const autoTransparency = root.findButton(panel, "autoTransparency", "objectName");
                root.require(!transparency.visible, "Solid panels show a transparency slider");
                panel.activate(panel.menuEntries.find(entry => entry.id === "panel-bgmode"));
                root.require(panel.menuEntries.map(entry => entry.id).join(",") === "auto,transparent,glass,solid",
                    "Panel transparency is missing a mode");
                root.require(panel.menuEntries.find(entry => entry.id === "transparent")?.description
                    === I18n.t("startmenu.panel_background_transparent")
                    && panel.menuEntries.find(entry => entry.id === "glass")?.description
                    === I18n.t("startmenu.panel_background_glass"), "Missing panel mode descriptions");
                panel.activate(panel.menuEntries.find(entry => entry.id === "glass"));
                panel.back();
                // Without blur the glass is cut to what the theme keeps readable (Theme.glassContrastLimit).
                const panelLimit = Theme.transparencyLimit("glass", true);
                const panelDefault = Math.min(20, panelLimit);
                root.require(panelLimit >= 1 && panelLimit <= 25, "Glass panels need a limit of 1 to 25%");
                root.require(transparency.visible && transparency.to === panelLimit && transparency.value === panelDefault,
                    "Glass panels need their limit (25% at most) and a 20% default cut to it");
                root.require(transparency.enabled && !root.findButton(panel, "transparencyUnavailable", "objectName").visible,
                    "A panel with a limit shows no unavailable note");
                // The fixed maxima (25% glass, 32% transparent) lie above every theme limit: both modes share it.
                root.require(Theme.transparencyLimit("transparent", true) === panelLimit,
                    "Glass and transparent panels must share the contrast limit");
                host.press(Qt.Key_Tab);
                host.press(Qt.Key_Left);
                root.require(Theme.panelTransparency === panelDefault - 1,
                    "The panel slider did not save a keyboard change");
                host.click(autoTransparency, autoTransparency.width / 2, autoTransparency.height / 2);
                root.require(Theme.panelTransparency === "auto" && transparency.value === panelDefault,
                    "Auto did not restore the default glass transparency");
                panel.activate(panel.menuEntries.find(entry => entry.id === "panel-mode"));
                panel.activate(panel.menuEntries.find(entry => entry.id === "light"));
                root.require(Theme.light, "Theme did not toggle on the open panel");
                panel.back();
                panel.back();
                panel.activate(panel.menuEntries.find(entry => entry.id === "appearance-theme"));
                root.require(panel.page === "appearance-theme"
                    && panel.menuEntries.map(entry => entry.id).join(",") === "themes,accents,folder-colors",
                    "Theme submenu must only list palette, accent and folder color");
                panel.activate(panel.menuEntries.find(entry => entry.id === "accents"));
                root.require(panel.page === "accents" && panel.menuEntries.length === 6, "accent list missing");
                root.require(!panel.statusMessage, "Accent must open without a footer");
                host.press(Qt.Key_Down);
                host.press(Qt.Key_Return);
                root.require(Theme.accentChoice === "blue" && appearance.writes.join(",") ===
                    "position:right,panels.background.mode:glass,panels.background.transparency:"
                    + (panelDefault - 1) + ",panels.background.transparency:auto,panelMode:light,accent:blue",
                    "appearance arguments changed");
                const blue = root.findButton(panel, panel.menuEntries[1].label);
                root.require(blue?.selected && blue.detail === "✓", "appearance update changed the selection");
                const accentInput = root.findButton(panel, "menuSearch", "objectName");
                accentInput.text = "#aabbcg";
                root.require(!panel.customEntries.length, "Accent accepted an invalid hex value");
                accentInput.text = "#AaBbCc";
                root.require(panel.visibleEntries[0]?.id === "custom", "Accent did not offer the typed hex value");
                host.press(Qt.Key_Return);
                root.require(Theme.accentChoice === "#AaBbCc" && !accentInput.text, "Custom accent was not saved");
                panel.back();
                // A named color is saved as the hex of the current mode: the page opens on its row and marks it.
                const tone = Theme.namedAccents.blue[Theme.light ? 1 : 0];
                Theme.folderColorChoice = tone.toUpperCase();
                panel.activate(panel.menuEntries.find(entry => entry.id === "folder-colors"));
                root.require(panel.page === "folder-colors" && panel.menuEntries.length === 6,
                    "folder color list missing");
                const named = root.findButton(panel, panel.menuEntries[1].label);
                root.require(named?.selected && named.detail === "✓", "Saved folder hex must mark its name");
                Theme.folderColorChoice = "auto";
                root.require(named.detail === "", "Auto folder color kept a named mark");
                panel.activate(panel.menuEntries.find(entry => entry.id === "blue"));
                root.require(appearance.writes.pop() === "folderColor:" + tone && named.detail === "✓",
                    "A named folder color must save the hex of the current mode");
                accentInput.text = "#aabbcg";
                root.require(!panel.customEntries.length, "Folder color accepted an invalid hex value");
                accentInput.text = "#AaBbCc";
                root.require(panel.visibleEntries[0]?.id === "custom", "Folder color did not offer the typed value");
                host.press(Qt.Key_Return);
                root.require(appearance.writes.pop() === "folderColor:#AaBbCc" && !accentInput.text,
                    "Typed folder color was not saved as written");
                panel.back();
                panel.back();
                panel.activate(panel.menuEntries.find(entry => entry.id === "appearance-bar"));
                root.require(panel.pages.modules.some(entry => entry.id === "groups")
                    && !panel.pages.appearance.some(entry => entry.id === "modules" || entry.id === "groups"),
                    "Group editor must be reached from Modules");
                // The pale custom accent just saved cannot be read as ink over the light bar, so it would leave no glass
                // to slide (limit 0); the theme's own accent leaves some.
                Theme.accentChoice = "auto";
                Theme.background = {mode: "transparent", color: "auto"};
                // The bar has no blur either: its limit (100% at most) is what Theme.barContrastLimit keeps readable.
                const barLimit = Theme.transparencyLimit("transparent", false);
                root.require(barLimit >= 1 && barLimit <= 100, "A transparent bar needs a limit of 1 to 100%");
                root.require(transparency.visible && transparency.to === barLimit
                    && transparency.value === Math.min(70, barLimit),
                    "Transparent bar needs its limit (100% at most) and a 70% default cut to it");
                host.click(transparency, transparency.width - 1, transparency.height / 2);
                root.require(Theme.background.transparency === barLimit && Theme.panelTransparency === "auto",
                    "The bar slider must save independently and reach its limit");
                // Colors that allow no glass leave a limit of 0: the slider is off and the page says why.
                Theme.background = {mode: "transparent", color: "#808080"};
                const unavailable = root.findButton(panel, "transparencyUnavailable", "objectName");
                root.require(transparency.to === 0 && !transparency.enabled && transparency.value === 0,
                    "A bar color that allows no transparency must switch the slider off");
                root.require(unavailable.visible && unavailable.text === I18n.t("startmenu.transparency_unavailable"),
                    "A slider that is off must say why");
                Theme.background = {mode: "transparent", color: "auto", transparency: barLimit};
                root.require(transparency.enabled && !unavailable.visible, "The note must go with the limit");
                root.require(Theme.transparencyLimit("glass", false) === barLimit,
                    "Glass and transparent bars must share the contrast limit");
                panel.activate(panel.menuEntries.find(entry => entry.id === "style"));
                root.require(panel.menuEntries.map(entry => entry.id).join(",") === "auto,plano,gotas", "style list missing");
                panel.activate(panel.menuEntries.find(entry => entry.id === "gotas"));
                root.require(appearance.writes[appearance.writes.length - 1] === "style:gotas",
                    "style arguments changed");
                panel.back();
                panel.back();
                panel.activate(panel.menuEntries.find(entry => entry.id === "appearance-fonts"));
                panel.activate(panel.menuEntries.find(entry => entry.id === "shell-font"));
                panel.activate(panel.menuEntries.find(entry => entry.id === "auto"));
                root.require(appearance.writes[appearance.writes.length - 1] === "font:",
                    "Interface font Auto must save an empty value");
                panel.back();
                panel.back();
                panel.activate(panel.menuEntries.find(entry => entry.id === "wallpapers"));
                root.require(panel.page === "wallpapers" && panel.height === menuHeight, "Wallpapers changed menu geometry");
                const wpSummary = root.findButton(panel, "wallpaperSummary", "objectName");
                const wpName = root.findButton(wpSummary, "currentWallpaperName", "objectName");
                const wpMode = root.findButton(wpSummary, "currentWallpaperMode", "objectName");
                const wpList = root.findButton(panel, "menuList", "objectName");
                root.require(wpSummary?.visible && wpName?.text === "Maple.png" && wpMode?.text === "Fill"
                    && wpList.y >= wpSummary.y + wpSummary.height
                    && !root.findButton(panel, "wallpaperPreview", "objectName")
                    && !root.findButton(panel, "currentWallpaperImage", "objectName"),
                    "Wallpapers page must show a text summary row with the current wallpaper name and mode without preview images");
                panel.activate(panel.menuEntries.find(entry => entry.id === "wallpaper-target"));
                panel.activate(panel.menuEntries.find(entry => entry.id === "lock"));
                panel.back();
                root.require(wpSummary.visible && wpName.text === "#335577" && wpMode.text === "Solid color",
                    "Lock solid color wallpaper must show its color and mode in the text summary row");
                panel.activate(panel.menuEntries.find(entry => entry.id === "wallpaper-image"));
                wpList.forceLayout();
                root.require(wpList.visible && !wpSummary.visible && wpSummary.height === 0
                    && !root.findButton(panel, "wallpaperGrid", "objectName")
                    && !root.findButton(panel, "wallpaperThumbnail", "objectName")
                    && !root.findButton(panel, "wallpaperSwatch", "objectName"),
                    "Wallpaper image picker must use the row list without thumbnail grid or preview boxes");
                const colorRow = root.findButton(wpList, "wallpaper-current-color", "objectName");
                root.require(colorRow?.label === "#335577" && colorRow.detail === "✓ Current"
                    && String(colorRow.iconSource) === "",
                    "Solid color active wallpaper must appear in the list marked with a check");
                panel.back();
                panel.activate(panel.menuEntries.find(entry => entry.id === "wallpaper-target"));
                panel.activate(panel.menuEntries.find(entry => entry.id === "desktop"));
                panel.back();
                panel.activate(panel.menuEntries.find(entry => entry.id === "wallpaper-image"));
                wpList.forceLayout();
                const mapleRow = root.findButton(wpList, "wallpaper-image-0", "objectName");
                const oceanRow = root.findButton(wpList, "wallpaper-image-1", "objectName");
                const otherRow = root.findButton(wpList, "wallpaper-file", "objectName");
                root.require(mapleRow?.label === "Maple.png" && mapleRow.detail === "✓ Current"
                    && String(mapleRow.iconSource) === "file://" + MAPLE_PATH && mapleRow.iconThumbnail
                    && oceanRow?.label === "Ocean.png" && oceanRow.detail === ""
                    && String(oceanRow.iconSource) === "file://" + OCEAN_PATH && oceanRow.iconThumbnail
                    && otherRow?.label === "Other file…" && otherRow.detail === ">",
                    "Wallpaper list must show filenames, mark the current wallpaper with a check, and keep Other file");
                root.require(wpList.currentIndex === 0, "Wallpaper list did not select the current wallpaper");
                host.press(Qt.Key_Down);
                root.require(wpList.currentIndex === 1, "Down arrow did not move to the next wallpaper row");
                host.press(Qt.Key_Down);
                root.require(wpList.currentIndex === 2, "Down arrow did not reach Other file");
                host.press(Qt.Key_Right);
                root.require(panel.page === "wallpaper-file" && panel.wallpaperDialogOpen,
                    "Right arrow did not open the file picker");
                phase = 170;
            } else if (phase === 170) {
                root.require(panel.testWallpaperDialog.visible && host.externalDialogOpen && host.isOpen,
                    "Qt file picker must be visible while the menu yields the overlay");
                panel.testWallpaperDialog.reject();
                root.require(power.wallpapers.calls.length === 0, "Cancelling changed the wallpaper");
                phase = 171;
            } else if (phase === 171 && root.findButton(panel, "menuSearch", "objectName")?.activeFocus) {
                const wpList = root.findButton(panel, "menuList", "objectName");
                host.press(Qt.Key_Left);
                root.require(panel.page === "wallpaper-image" && wpList.currentIndex === 2,
                    "Left arrow did not return from Other file to the wallpaper list: "
                    + panel.page + ", " + wpList.currentIndex);
                host.press(Qt.Key_Up);
                host.press(Qt.Key_Up);
                root.require(wpList.currentIndex === 0, "Up arrow did not return to the first wallpaper row");
                host.press(Qt.Key_M);
                root.require(panel.filtering && wpList.visible, "Typing in the wallpaper list must switch to search results");
                host.press(Qt.Key_Escape);
                root.require(!panel.filtering && panel.page === "wallpaper-image" && wpList.visible,
                    "Escape must restore the wallpaper list");
                host.press(Qt.Key_Left);
                root.require(panel.page === "wallpapers", "Left arrow did not return from wallpaper list to Wallpapers");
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
                phase = 172;
            } else if (phase === 172) {
                panel.testWallpaperDialog.selectedFile = Qt.resolvedUrl(PICKED_URL);
                panel.testWallpaperDialog.accepted();
                const calls = power.wallpapers.calls;
                root.require(calls[calls.length - 1][3] === PICKED_PATH,
                    "Picking a file must decode its local path: " + JSON.stringify(power.wallpapers.calls));
                panel.activate(panel.menuEntries.find(entry => entry.id === "wallpaper-browse"));
                panel.testWallpaperDialog.reject();
                phase = 173;
            } else if (phase === 173 && root.findButton(panel, "menuSearch", "objectName")?.activeFocus) {
                root.findButton(panel, "menuSearch", "objectName").text = "~/Pictures/-fall colors.png";
                host.press(Qt.Key_Return);
                panel.back();
                panel.back();
                panel.activate(panel.menuEntries.find(entry => entry.id === "wallpaper-restore"));
                root.require(JSON.stringify(power.wallpapers.calls) === JSON.stringify([
                    ["apply", "both", "fit", MAPLE_PATH],
                    ["apply", "both", "fit", PICKED_PATH],
                    ["apply", "both", "fit", "~/Pictures/-fall colors.png"],
                    ["restore", "both", "fit", ""]
                ]), "Wallpaper selections did not reach the service");
                panel.back();
                host.press(Qt.Key_Left);
                panel.activate(panel.menuEntries.find(entry => entry.id === "energy"));
                power.lockReason = "wallpaper.lock_tools_missing";
                root.require(!panel.interactive(panel.menuEntries[0])
                    && panel.statusMessage === I18n.t("wallpaper.lock_tools_missing"),
                    "Missing lock tools did not disable Lock and show its reason");
                power.lockReason = "";
                const lock = root.findButton(panel, "Lock");
                host.click(lock, lock.width / 2, lock.height / 2);
                root.require(power.executions.join(",") === "lock" && !power.armedAction, "Lock is not single-click");
                phase = 6;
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
                    "shell-update,shell-update-main,shell-rollback,system-upgrade,update-mise,timezone,drivers,firmware", "wrong Update entries");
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
            } else if (phase === 14 && host.isOpen && panel.maintenanceData.terminal && !panel.testMaintenance.loading
                    && !panel.apps.loading) {
                root.require(root.findButton(panel, "menuList", "objectName").currentIndex === 0,
                    "a stationary pointer stole the selection on reopen");
                panel.activate(panel.menuEntries.find(entry => entry.id === "install"));
                root.require(panel.page === "install" && panel.menuEntries.map(entry => entry.id).join(",") ===
                    "install-packages,install-web-apps,install-flatpak,install-messaging,install-gaming,compatibility,ai,tools,development,creation,browsers,cybersecurity",
                    "wrong Install subentries");
                for (const [index, label] of [[1, "Web apps"], [2, "Flatpak"], [3, "Messaging"]]) {
                    const row = root.findButton(panel, label);
                    root.require(panel.interactive(panel.menuEntries[index]) && row.opacity === 1,
                        label + " must stay interactive when a dependency is missing");
                }
                panel.testMaintenance.data = Object.assign({}, panel.maintenanceData,
                    {flatpak: true, flathub: false, fzf: false});
                const flatpakIndex = panel.menuEntries.findIndex(entry => entry.id === "install-flatpak");
                const addFlathub = panel.menuEntries.find(entry => entry.id === "add-flathub");
                panel.setPage("install", flatpakIndex);
                const flatpakRow = root.findButton(panel, "install-flatpak", "objectName");
                root.require(flatpakIndex >= 0 && flatpakRow.selected && flatpakRow.opacity === 1
                    && panel.interactive(addFlathub), "Flatpak and Flathub setup must be usable without fzf");
                panel.testMaintenance.data = Object.assign({}, panel.maintenanceData, {fzf: true});
                const messaging = panel.menuEntries.find(entry => entry.id === "install-messaging");
                for (const web of [true, false]) {
                    panel.testMaintenance.data = Object.assign({}, panel.maintenanceData,
                        {flatpak: !web, flathub: !web, web_browser: web});
                    root.require(panel.interactive(messaging), "Messaging must work with either backend");
                    panel.activate(messaging);
                    root.require(panel.page === "install-messaging"
                        && panel.menuEntries.filter(entry => panel.interactive(entry)).map(entry => entry.id).join(",")
                            === "telegram,signal,element,whatsapp",
                        "Messaging must offer all apps while dependencies are missing");
                    panel.back();
                }
                panel.activate(panel.menuEntries.find(entry => entry.id === "compatibility"));
                const windowsProgram = panel.menuEntries.find(entry => entry.id === "run-exe");
                root.require(windowsProgram && panel.interactive(windowsProgram)
                    && root.findButton(panel, "run-exe", "objectName")?.opacity === 1,
                    "The .exe and .msi entry must be available before installing umu-launcher");
                panel.back();
                panel.testMaintenance.data = Object.assign({}, panel.maintenanceData,
                    {distribution: "arch", manager: "arch", native_installer: true, aur_supported: true,
                        flatpak: true, flathub: true, aur: true, web_browser: true});
                root.require(panel.menuEntries.map(entry => entry.id).join(",") ===
                    "install-packages,install-web-apps,install-flatpak,install-aur,install-messaging,install-gaming,compatibility,ai,tools,development,creation,browsers,cybersecurity",
                    "Arch with an AUR helper must keep Flatpak");
                root.require(panel.interactive(panel.menuEntries[2]) && panel.interactive(panel.menuEntries[3]),
                    "Flatpak and AUR must both be usable on Arch when available");
                panel.testMaintenance.data = Object.assign({}, panel.maintenanceData, {aur: false});
                root.require(panel.menuEntries.map(entry => entry.id).join(",") ===
                    "install-packages,install-web-apps,install-flatpak,install-aur,install-messaging,install-gaming,compatibility,ai,tools,development,creation,browsers,cybersecurity"
                    && panel.interactive(panel.menuEntries[3]), "AUR must offer setup when its helper is missing");
                panel.testMaintenance.data = Object.assign({}, panel.maintenanceData,
                    {native_installer: false, aur_supported: false});
                root.require(panel.menuEntries.map(entry => entry.id).join(",") ===
                    "install-web-apps,install-flatpak,install-messaging,install-gaming,compatibility,ai,tools,development,creation,browsers,cybersecurity",
                    "systems without a native installer must hide native package and AUR entries");
                panel.testMaintenance.data = Object.assign({}, panel.maintenanceData, {native_installer: true});
                host.press(Qt.Key_Escape);
                root.require(panel.page === "root" && host.isOpen, "Escape did not leave Install");
                panel.activate(panel.menuEntries.find(entry => entry.id === "install"));
                host.press(Qt.Key_Return);
                phase = 15;
            } else if (phase === 15 && !host.isOpen && catalog.entries.length === 1) {
                root.require(catalog.visible && catalog.title === "Packages" && !catalog.flatpak,
                    "Packages must open the shared catalog window");
                catalog.toggle("example");
                catalog.install();
                catalog.visible = false;
                widget.widget.togglePanel();
                phase = 16;
            } else if (phase === 16 && host.isOpen && panel.maintenanceData.terminal) {
                // The search from the root hides the same empty Remove sections as the Remove page.
                const loadedData = panel.maintenanceData;
                const removeSearch = root.findButton(panel, "menuSearch", "objectName");
                const removeFound = () => panel.visibleEntries.filter(entry => entry.page === "remove")
                    .map(entry => entry.id);
                panel.testMaintenance.data = Object.assign({}, loadedData, {removals: {}, ai: {}});
                removeSearch.text = "messaging";
                root.require(panel.visibleEntries.length > 0 && removeFound().length === 0,
                    "Root search must not offer empty Remove sections");
                panel.testMaintenance.data = loadedData;
                root.require(removeFound().includes("remove-messaging"),
                    "Root search must offer a Remove section with content");
                removeSearch.text = "";
                panel.activate(panel.menuEntries.find(entry => entry.id === "remove"));
                const originalMaintenance = panel.maintenanceData;
                for (const arch of [false, true]) {
                    panel.testMaintenance.data = Object.assign({}, originalMaintenance, {aur_supported: arch});
                    const install = panel.pages.install.filter(entry => entry.id !== "add-flathub"
                        && (entry.id !== "development" || panel.removals.mise || panel.removals.development?.length)
                        && (entry.id !== "creation" || panel.removals.creation?.length)
                        && (entry.id !== "browsers" || panel.removals.browsers?.length)
                        && (entry.id !== "cybersecurity" || panel.removals.cybersecurity?.length)
                        && (entry.id !== "tools" || panel.removals.localsend || panel.removals.bitwarden
                            || panel.removals.rustdesk || panel.removals.windows_vm));
                    const remove = panel.pages.remove;
                    root.require(remove.map(entry => entry.id).join(",") === install
                        .map(entry => "remove-" + entry.id.replace(/^install-/, "")).concat("remove-modules").join(","),
                        "Remove ids and order must match Install plus Modules");
                    root.require(remove.slice(0, -1).map(entry => entry.label).join(",") ===
                        install.map(entry => entry.label).join(","), "Remove section labels must match Install");
                }
                for (const localsend of [false, true]) {
                    for (const bitwarden of [false, true]) {
                        for (const rustdesk of [false, true]) {
                            panel.testMaintenance.data = Object.assign({}, originalMaintenance,
                                {removals: {localsend, bitwarden, rustdesk}});
                            root.require(panel.pages.remove.some(entry => entry.id === "remove-tools")
                                === (localsend || bitwarden || rustdesk),
                                "Remove Tools must be visible only when LocalSend, Bitwarden or RustDesk is installed");
                        }
                    }
                }
                // Nothing installed at all: installed AI CLIs without an uninstaller would show an informative manual row.
                panel.testMaintenance.data = Object.assign({}, originalMaintenance, {aur_supported: true, removals: {}, ai: {}});
                root.require(panel.menuEntries.map(entry => entry.id).join(",") === "nothing-to-remove",
                    "Remove must not offer empty sections");
                for (const section of panel.pages.remove) {
                    panel.activate(section);
                    const [empty] = panel.menuEntries;
                    root.require(panel.page === section.id && panel.menuEntries.length === 1
                        && empty.label === "Nothing to remove" && empty.displayOnly && !panel.interactive(empty),
                        section.id + " must stay visible with a non-interactive empty state");
                    panel.activate(empty);
                    root.require(!panel.testMaintenance.launching, "Empty state launched a terminal");
                    panel.back();
                    root.require(panel.page === "remove", section.id + " must return to Remove");
                }
                panel.testMaintenance.data = originalMaintenance;
                root.require(panel.menuEntries.map(entry => entry.id).join(",")
                    === "remove-packages,remove-messaging,remove-ai", "Remove must list only sections with content");
                panel.activate(panel.menuEntries.find(entry => entry.id === "remove-messaging"));
                root.require(panel.page === "remove-messaging"
                    && panel.menuEntries.map(entry => entry.id).join(",") === "telegram,whatsapp"
                    && panel.menuEntries.every(entry => panel.interactive(entry)), "Only installed messaging entries may be removed");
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
                root.require(catalog.visible && catalog.catalog === "remove-user-packages",
                    "the packages to remove are not picked in the package window");
                catalog.visible = false;
                widget.widget.togglePanel();
                phase = 917;
            } else if (phase === 917 && host.isOpen && panel.maintenanceData.terminal) {
                // Remove → Modules: one row per module of the inventory, and the order a row sends.
                const inventory = panel.maintenanceData;
                panel.testMaintenance.data = Object.assign({}, inventory, {ai: {}, removals: {modules: [
                    {id: "zeta", name: "Reloj"}, {id: "alpha", name: "Reloj"}]}});
                panel.setPage("remove");
                root.require(panel.menuEntries.map(entry => entry.id).join(",") === "remove-modules",
                    "Remove must offer Modules when there is a module to remove");
                panel.activate(panel.menuEntries[0]);
                root.require(panel.page === "remove-modules"
                    && panel.menuEntries.map(entry => entry.id).join(",") === "remove-module-zeta,remove-module-alpha"
                    && panel.menuEntries.map(entry => entry.label).join(",") === "Reloj · zeta,Reloj · alpha"
                    && panel.menuEntries.every(entry => panel.interactive(entry))
                    && root.findButton(panel, "remove-module-zeta", "objectName")?.labelElide === Text.ElideMiddle,
                    "wrong module removal rows");
                removalRow = panel.menuEntries[1];
                panel.testMaintenance.data = inventory;
                // First a systemd-run that does not exist, then one that fails and one that works.
                panel.testRemovalProgram = ["/nonexistent/systemd-run"];
                panel.activate(removalRow);
                const sent = panel.testRemovals[0] ?? [];
                root.require(panel.testRemovals.length === 1 && !panel.testMaintenance.launching
                    && sent.slice(0, 11).join(" ") === "/usr/bin/systemd-run --user --quiet --collect "
                        + "--expand-environment=no -p NoNewPrivileges=yes -p UMask=0077 -p RuntimeMaxSec=240s"
                    && sent.slice(11, -7).every(value => value.startsWith("--setenv="))
                    && sent.slice(11, -7).some(value => value.startsWith("--setenv=XDG_CONFIG_HOME="))
                    && sent.slice(-7)[0] === "--" && String(sent.slice(-6)[0]).endsWith("/bin/swayshellctl")
                    && sent.slice(-5).join(" ") === "module remove --window -- alpha",
                    "wrong module removal order: " + JSON.stringify(panel.testRemovals));
                phase = 9171;
            } else if (phase === 9171 && panel.localMessage === "startmenu.module_remove_failed") {
                root.require(host.isOpen, "A systemd-run that cannot start must be told in the menu");
                panel.localMessage = "";
                panel.testRemovalProgram = ["/usr/bin/false"];
                panel.activate(removalRow);
                phase = 9172;
            } else if (phase === 9172 && panel.localMessage === "startmenu.module_remove_failed") {
                root.require(host.isOpen, "A failed systemd-run must be told in the menu");
                panel.testRemovalProgram = ["/usr/bin/true"];
                panel.activate(removalRow);
                root.require(panel.testRemovals.length === 3, "wrong number of removal orders");
                phase = 918;
            } else if (phase === 918 && !host.isOpen) {
                widget.widget.togglePanel();
                phase = 18;
            } else if (phase === 18 && host.isOpen && panel.maintenanceData.terminal) {
                panel.activate(panel.menuEntries.find(entry => entry.id === "install"));
                panel.activate(panel.menuEntries.find(entry => entry.id === "install-gaming"));
                phase = 19;
            // Reopening reloads the catalog: wait for it, or it would replace the applications injected below.
            } else if (phase === 19 && host.isOpen && panel.interactive(panel.menuEntries[0])
                    && !panel.apps.loading && !panel.apps.refreshPending) {
                root.require(panel.page === "install-gaming" && panel.menuEntries.map(entry => entry.id).join(",")
                    === "steam,heroic,lutris,battlenet,roblox,xbox-cloud-gaming,geforce-now,proton-ge,corsair-hub",
                    "wrong Gaming subentries");
                const cloudGames = panel.menuEntries.filter(entry => ["xbox-cloud-gaming", "geforce-now"].includes(entry.id));
                root.require(cloudGames.map(entry => entry.label).join("|") === "Xbox Cloud Gaming|NVIDIA GeForce NOW"
                    && cloudGames.every(entry => entry.description
                        === I18n.t("startmenu.game_" + entry.id.replace(/-/g, "_") + "_description")),
                    "Cloud games must show the compatibility note");
                const roblox = panel.pages["install-gaming"].find(entry => entry.id === "roblox");
                root.require(roblox?.label === "Roblox (Sober)"
                    && roblox.description === I18n.t("startmenu.game_roblox_description")
                    && roblox.desktopIds[0] === "org.vinegarhq.Sober.desktop"
                    && roblox.iconNames[0] === "org.vinegarhq.Sober", "Roblox must show its warning and app icon");
                const list = root.findButton(panel, "menuList", "objectName");
                const gamesData = panel.maintenanceData;
                panel.testMaintenance.data = Object.assign({}, gamesData,
                    {removals: Object.assign({}, gamesData.removals, {gaming: ["steam"]})});
                list.forceLayout();
                const steamRow = root.findButton(panel, "steam", "objectName");
                root.require(panel.menuEntries[0].installedGame && !panel.interactive(panel.menuEntries[0])
                    && steamRow?.opacity < 1 && root.showsInstalled(steamRow)
                    && panel.unavailableReason(panel.menuEntries[0]) === "",
                    "An installed game must be dimmed, inert and say so");
                host.press(Qt.Key_Return);
                root.require(host.isOpen && !panel.testMaintenance.launching, "An installed game was installed again");
                panel.testMaintenance.data = gamesData;
                panel.setPage("install-gaming", 3);
                list.forceLayout();
                const battlenetRow = root.findButton(panel, "battlenet", "objectName");
                root.require(battlenetRow && !panel.interactive(panel.menuEntries[3]) && battlenetRow.opacity < 1
                    && panel.statusMessage === I18n.t("startmenu.lutris_missing"),
                    "Battle.net must stay visible, dimmed and report missing Lutris");
                host.press(Qt.Key_Return);
                root.require(!panel.testMaintenance.launching, "unavailable Battle.net launched a terminal");
                panel.testMaintenance.data = Object.assign({}, panel.maintenanceData, {lutris: true});
                list.forceLayout();
                root.require(panel.interactive(panel.menuEntries[3])
                    && root.findButton(panel, "battlenet", "objectName")?.opacity === 1,
                    "Battle.net must be interactive when Lutris is installed");
                // Installed Proton-GE and Battle.net are not catalog apps: inert in their pages and in search.
                const launchers = panel.apps.entries;
                const offered = [["install-gaming", "proton-ge"], ["compatibility", "proton-ge"],
                    ["install-gaming", "battlenet"]];
                const listed = (level, id) => {
                    panel.setPage(level);
                    return panel.menuEntries.find(entry => entry.id === id);
                };
                panel.testMaintenance.data = Object.assign({}, panel.maintenanceData, {lutris: true,
                    removals: Object.assign({}, panel.removals, {proton_ge: false})});
                for (const [level, id] of offered) {
                    const entry = listed(level, id);
                    root.require(!entry.installedGame && panel.interactive(entry),
                        "A missing game must be installable: " + level + " " + id);
                }
                const searches = [["Proton-GE", "proton-ge", "compatibility,install-gaming"],
                    ["Battle.net", "battlenet", "install-gaming"]];
                const searched = (query, id) => {
                    panel.setPage("root");
                    panel.searchField.text = query;
                    return panel.matches.filter(entry => entry.id === id);
                };
                for (const [query, id, levels] of searches) {
                    const found = searched(query, id);
                    root.require(found.map(entry => entry.page).sort().join(",") === levels
                        && found.every(entry => !entry.installedGame && panel.interactive(entry)),
                        "Search must offer a missing game: " + query);
                }
                panel.testMaintenance.data = Object.assign({}, panel.maintenanceData,
                    {removals: Object.assign({}, panel.removals, {proton_ge: true})});
                panel.apps.entries = launchers.concat([{id: "net.lutris.battlenet.desktop", name: "Battle.net",
                    path: "", generic: "", keywords: [], icon: ""}]);
                const installed = entry => entry.installedGame && !panel.interactive(entry)
                    && entry.detail === I18n.t("startmenu.app_installed") && panel.unavailableReason(entry) === "";
                for (const [level, id] of offered) {
                    root.require(installed(listed(level, id)),
                        "An installed game must be inert: " + level + " " + id);
                    root.require(root.showsInstalled(root.listRow(panel, entry => entry.id === id)),
                        "An installed game row must say that it is installed: " + level + " " + id);
                }
                for (const [query, id, levels] of searches) {
                    const found = searched(query, id);
                    root.require(found.map(entry => entry.page).sort().join(",") === levels && found.every(installed),
                        "Search must show an installed game as installed: " + query);
                    const row = root.listRow(panel, entry => entry.id === id);
                    root.require(row.opacity < 1 && root.showsInstalled(row) && panel.statusMessage === "",
                        "The installed search row must be dimmed and say so: " + query);
                    host.press(Qt.Key_Return);
                    root.require(host.isOpen && !panel.testMaintenance.launching,
                        "Search installed an installed game again: " + query);
                }
                panel.apps.entries = launchers;
                panel.testMaintenance.data = Object.assign({}, gamesData, {lutris: false});
                panel.setPage("install-gaming", 0);
                host.press(Qt.Key_Return);
                phase = 20;
            } else if (phase === 20 && !host.isOpen) {
                widget.widget.togglePanel();
                phase = 23;
            } else if (phase === 23 && host.isOpen && panel.maintenanceData.foot) {
                panel.setPage("system");
                const task = root.findButton(panel, "task-manager", "objectName");
                root.require(task && panel.interactive(panel.menuEntries[0]) && !panel.maintenanceData.btop
                    && task.icon === Icons.glyph("cpu") && String(task.iconSource) === "",
                    "Task Manager must be available without btop");
                host.press(Qt.Key_Return);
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
            } else if (phase === 29 && host.isOpen && !panel.testMaintenance.loading) {
                panel.setPage("system");
                const information = panel.menuEntries.find(entry => entry.id === "system-information");
                root.require(information?.label === "Information",
                    "Information is missing from System");
                panel.testMaintenance.data = Object.assign({}, panel.maintenanceData, {fastfetch: true, foot: true});
                root.require(panel.interactive(information), "System information must be available with Foot and Fastfetch");
                panel.activate(information);
                phase = 49;
            } else if (phase === 49 && !host.isOpen) {
                widget.widget.togglePanel();
                phase = 50;
            } else if (phase === 50 && host.isOpen && panel.maintenanceData.foot) {
                panel.testMaintenance.data = Object.assign({}, panel.maintenanceData, {flatpak: true, flathub: true});
                panel.setPage("install");
                panel.activate(panel.menuEntries.find(entry => entry.id === "install-flatpak"));
                phase = 51;
            } else if (phase === 51 && catalog.entries.length === 1) {
                const app = catalog.entries[0];
                root.require(!host.isOpen && catalog.visible && catalog.title === "Flatpak" && catalog.flatpak
                    && app.name === "Example Viewer" && app.summary === "Open example files",
                    "Flatpak must open the shared window and preserve its app metadata");
                catalog.toggle(app.ref);
                root.require(catalog.selectedRefs[0] === app.ref, "selecting Flatpak should retain the exact ref");
                catalog.install();
                catalog.visible = false;
                phase = 31;
            } else if (phase === 31 && !host.isOpen) {
                widget.widget.togglePanel();
                phase = 40;
            } else if (phase === 40 && host.isOpen && panel.maintenanceData.terminal) {
                panel.testMaintenance.data = Object.assign({}, panel.maintenanceData,
                    {flatpak: false, flathub: false, component_install: true});
                panel.setPage("install");
                const row = root.findButton(panel, "install-flatpak", "objectName");
                root.require(row && row.opacity === 1 && row.interactive, "missing Flatpak must have usable setup");
                host.click(row);
                phase = 41;
            } else if (phase === 41 && !host.isOpen) {
                root.require(catalog.visible && catalog.needsFlathub, "Flatpak setup must be offered from its window");
                catalog.install();
                catalog.visible = false;
                widget.widget.togglePanel();
                phase = 42;
            } else if (phase === 42 && host.isOpen && panel.maintenanceData.terminal) {
                panel.setPage("install");
                const ai = panel.menuEntries.find(entry => entry.id === "ai");
                root.require(ai.icon === "robot", "AI must use the robot icon");
                panel.activate(ai);
                root.require(panel.page === "ai" && panel.menuEntries.map(entry => entry.label).join(",") ===
                    "Antigravity,Claude,Grok,Codex,Hermes,ChatGPT,OpenCode,Pi", "wrong AI entries");
                panel.setPage("ai", 5);
                phase = 55;
            } else if (phase === 55 && !panel.testMaintenance.loading) {
                const chatgpt = panel.menuEntries.find(entry => entry.id === "chatgpt");
                root.require(chatgpt && panel.interactive(chatgpt), "ChatGPT must be interactive on supported systems");
                panel.testMaintenance.data = Object.assign({}, panel.maintenanceData, {ai: Object.assign(
                    {}, panel.maintenanceData.ai, {chatgpt: "startmenu.ai_installer_required"})});
                root.require(!panel.menuEntries.some(entry => entry.id === "chatgpt"),
                    "ChatGPT must be hidden when its adapter does not apply");
                host.press(Qt.Key_Escape);
                root.require(panel.page === "install" && panel.visibleEntries[
                    root.findButton(panel, "menuList", "objectName").currentIndex].id === "ai",
                    "AI must return to Install");
                host.press(Qt.Key_Return);
                phase = 56;
            } else if (phase === 56 && !panel.testMaintenance.loading) {
                const claude = root.findButton(panel, "claude", "objectName");
                root.require(claude && claude.detail === "Installed" && claude.interactive && claude.opacity === 1,
                    "an installed AI tool must show its status");
                host.press(Qt.Key_Return);
                phase = 57;
            } else if (phase === 57 && !host.isOpen) {
                widget.widget.togglePanel();
                phase = 58;
            } else if (phase === 58 && host.isOpen && panel.maintenanceData.terminal) {
                root.require(!panel.categories.some(entry => entry.id === "thispc"), "Files must not be a root entry");
                panel.setPage("all-apps");
                const names = panel.menuEntries.map(entry => entry.label);
                root.require(panel.visibleEntries.length > 0
                    && panel.menuEntries.every(entry => entry.detail)
                    && panel.menuEntries.some(entry => entry.detail === "Installed")
                    && names.join() === names.slice().sort((a, b) => a.localeCompare(b, "en")).join()
                    && new Set(panel.menuEntries.map(entry => entry.id)).size === names.length,
                    "All applications must list every app once, sorted, with its status");
                panel.back();
                root.require(panel.page === "apps", "Back from All applications must return to Applications");
                panel.setPage("apps", 1);
                const computer = panel.menuEntries[1];
                root.require(panel.menuEntries[0].id === "all-apps" && panel.menuEntries[0].submenu
                    && computer.id === "thispc" && computer.label === "This PC",
                    "All applications must lead Applications, followed by This PC");
                panel.testMaintenance.data = Object.assign({}, panel.maintenanceData,
                    {thunar: false, nautilus: false});
                root.require(!panel.interactive(computer)
                    && panel.statusMessage.includes("No file manager is installed")
                    && root.findButton(panel, "thispc", "objectName")?.opacity < 1,
                    "This PC must stay visible and report that no file manager is installed");
                panel.testMaintenance.data = Object.assign({}, panel.maintenanceData, {thunar: true});
                host.press(Qt.Key_Return);
                phase = 43;
            } else if (phase === 43 && !host.isOpen) {
                widget.widget.togglePanel();
                phase = 59;
            } else if (phase === 59 && host.isOpen && !panel.testMaintenance.loading) {
                panel.testMaintenance.data = Object.assign({}, panel.maintenanceData, {terminal: false});
                panel.setPage("install");
                panel.activate(panel.menuEntries.find(entry => entry.id === "development"));
                const mise = panel.menuEntries[0];
                root.require(panel.page === "development" && mise?.label === "mise" && panel.interactive(mise),
                    "Install → Development must offer mise in foot");
                panel.activate(mise);
                phase = 60;
            } else if (phase === 60 && !host.isOpen) {
                widget.widget.togglePanel();
                phase = 61;
            } else if (phase === 61 && host.isOpen && !panel.testMaintenance.loading) {
                panel.testMaintenance.data = Object.assign({}, panel.maintenanceData, {terminal: false});
                panel.setPage("update");
                root.findButton(panel, "menuList", "objectName").forceLayout();
                const tools = panel.menuEntries.find(entry => entry.id === "update-mise");
                const toolsRow = root.findButton(panel, "update-mise", "objectName");
                root.require(tools?.label === "Tools" && tools.icon === "tools" && !tools.appIcon
                    && String(toolsRow?.iconSource ?? "") === "" && toolsRow?.icon === Icons.glyph("tools")
                    && panel.interactive(tools),
                    "Update must offer Tools with its dedicated tools icon in foot");
                panel.activate(tools);
                phase = 62;
            } else if (phase === 62 && !host.isOpen) {
                widget.widget.togglePanel();
                phase = 63;
            } else if (phase === 63 && host.isOpen) {
                panel.setPage("system");
                const cleanup = panel.menuEntries.find(entry => entry.id === "cleanup");
                root.require(cleanup?.label === "Cleanup" && !panel.cleanupData.rows.length,
                    "Cleanup measured disk usage before opening");
                panel.activate(cleanup);
                phase = 65;
            } else if (phase === 65 && panel.cleanupData.rows.length) {
                root.require(panel.page === "cleanup" && panel.menuEntries.map(entry => entry.id).join(",") ===
                    "cleanup-tmp,cleanup-cache", "Cleanup showed empty categories or omitted available ones");
                panel.activate(panel.menuEntries[1]);
                root.require(!panel.interactive(panel.menuEntries[1]), "Unmarked caches can be cleaned");
                panel.activate(panel.menuEntries[0]);
                root.require(panel.page === "cleanup-choose" && panel.menuEntries[0].cacheFolder.name === "large"
                    && panel.menuEntries[1].label === "Others", "Cleanup did not group cache choices by size");
                panel.activate(panel.menuEntries[1]);
                const small = panel.menuEntries[0];
                root.require(!small.cacheFolder.marked && small.description.includes("previews"),
                    "Cleanup cache choice omitted its cost or began marked");
                panel.activate(small);
                phase = 66;
            } else if (phase === 66 && panel?.menuEntries[0]?.cacheFolder?.marked) {
                panel.back();
                panel.back();
                root.require(panel.page === "cleanup-cache" && panel.interactive(panel.menuEntries[1]),
                    "Marked cache did not enable cleaning");
                panel.activate(panel.menuEntries[1]);
                phase = 67;
            } else if (phase === 67 && !host.isOpen) {
                widget.widget.togglePanel();
                phase = 68;
            } else if (phase === 68 && host.isOpen) {
                panel.setPage("system");
                panel.activate(panel.menuEntries.find(entry => entry.id === "security"));
                const fw = panel.menuEntries.find(entry => entry.id === "firewall");
                root.require(fw?.label === I18n.t("startmenu.firewall") && panel.interactive(fw),
                    "System > Security must offer SELinux and firewall");
                panel.activate(fw);
                phase = 64;
            } else if (phase === 64 && !host.isOpen) {
                root.require(firewall.opened === 1 && firewall.lastScreen !== null
                    && firewall.lastModule === "security",
                    "The Security window must open on the active screen, on its last section");
                widget.widget.togglePanel();
                phase = 93;
            } else if (phase === 93 && host.isOpen) {
                panel.activate(panel.menuEntries.find(entry => entry.id === "system"));
                const saves = panel.menuEntries.find(entry => entry.id === "exe-saves");
                root.require(panel.page === "system" && saves?.label === "EXE saves" && panel.interactive(saves),
                    "System must offer EXE saves");
                panel.activate(saves);
                phase = 94;
            } else if (phase === 94 && !host.isOpen) {
                root.require(exeSaves.lastScreen === Quickshell.screens[0],
                    "EXE saves must open its own window on the active screen");
                widget.widget.togglePanel();
                phase = 80;
            } else if (phase === 80 && host.isOpen && !panel.testMaintenance.loading && !panel.apps.loading) {
                panel.testMaintenance.data = Object.assign({}, panel.maintenanceData, {flatpak: true, flathub: true});
                panel.setPage("install-gaming");
                panel.activate(panel.menuEntries.find(entry => entry.id === "heroic"));
                phase = 81;
            } else if (phase === 81 && !host.isOpen) {
                root.require(catalog.visible && catalog.flatpak && !catalog.loading && catalog.entries.length === 1
                    && catalog.entries[0].name === "Epic Games (Heroic)"
                    && catalog.selectedRefs[0] === "com.heroicgameslauncher.hgl",
                    "Heroic must open the Flatpak window with its local entry selected");
                catalog.install();
                catalog.visible = false;
                widget.widget.togglePanel();
                phase = 82;
            } else if (phase === 82 && host.isOpen && !panel.testMaintenance.loading && !panel.apps.loading) {
                panel.setPage("install-gaming");
                panel.activate(panel.menuEntries.find(entry => entry.id === "xbox-cloud-gaming"));
                phase = 83;
            } else if (phase === 83 && !host.isOpen) {
                widget.widget.togglePanel();
                phase = 84;
            } else if (phase === 84 && host.isOpen && !panel.testMaintenance.loading && !panel.apps.loading) {
                panel.setPage("install-gaming");
                panel.activate(panel.menuEntries.find(entry => entry.id === "roblox"));
                phase = 85;
            } else if (phase === 85 && !host.isOpen) {
                widget.widget.togglePanel();
                phase = 86;
            } else if (phase === 86 && host.isOpen && !panel.testMaintenance.loading && !panel.apps.loading) {
                panel.testMaintenance.data = Object.assign({}, panel.maintenanceData, {flatpak: true, flathub: true});
                panel.setPage("install");
                panel.activate(panel.menuEntries.find(entry => entry.id === "tools"));
                root.require(panel.page === "tools" && panel.menuEntries.map(entry => entry.id).join(",")
                    === "localsend,bitwarden,rustdesk,windows-vm",
                    "Tools must offer LocalSend, Bitwarden, RustDesk and the Windows VM");
                root.require(!panel.pages.install.some(entry => entry.id === "localsend"),
                    "LocalSend must not appear loose in the Install root");
                root.require(panel.pages.development.map(entry => entry.id).join(",")
                    === "install-mise,tool-git,tool-toolchain,tool-python,tool-nodejs,tool-neovim,tool-ripgrep,tool-jq,tool-gh",
                    "Development must keep mise, then the tools, without LocalSend");
                panel.back();
                root.require(panel.page === "install" && panel.visibleEntries[root.findButton(panel, "menuList", "objectName").currentIndex]?.id === "tools",
                    "Back from Tools must select Tools in Install");
                const searchVm = (page, ids) => {
                    const interfaceLanguage = I18n.language;
                    for (const language of ["es", "en"]) {
                        I18n.language = language;
                        for (const query of ["máquina virtual", "virtual machine"]) {
                            panel.setPage(page);
                            panel.searchField.text = query;
                            for (const id of ids)
                                root.require(panel.matches.filter(entry => entry.id === id).length === 1,
                                    "Search must find the Windows VM row: " + language + " " + query + " " + id);
                        }
                    }
                    I18n.language = interfaceLanguage;
                    panel.setPage("tools");
                };
                searchVm("root", ["windows-vm"]);
                panel.setPage("tools");
                const bitwarden = panel.menuEntries.find(entry => entry.id === "bitwarden");
                root.require(bitwarden?.label === "Bitwarden" && bitwarden.desktopIds[0] === "com.bitwarden.desktop.desktop"
                    && bitwarden.iconNames[0] === "com.bitwarden.desktop"
                    && bitwarden.aliases.includes("Bitwarden Passwords Password Manager Contraseñas"),
                    "Bitwarden must expose its app icon and search keywords");
                const rustdesk = panel.menuEntries.find(entry => entry.id === "rustdesk");
                root.require(rustdesk?.label === "RustDesk" && rustdesk.desktopIds[0] === "com.rustdesk.RustDesk.desktop"
                    && rustdesk.iconNames[0] === "com.rustdesk.RustDesk"
                    && rustdesk.aliases.includes("RustDesk Remote Desktop Escritorio remoto Control remoto"),
                    "RustDesk must expose its app icon and search keywords");
                const localsend = panel.menuEntries.find(entry => entry.id === "localsend");
                root.require(localsend?.label === "LocalSend"
                    && localsend.description === I18n.t("startmenu.localsend_menu_note")
                    && localsend.desktopIds[0] === "org.localsend.localsend_app.desktop"
                    && localsend.iconNames[0] === "org.localsend.localsend_app",
                    "LocalSend must show its firewall note and app icon in Install → Tools");
                const toolsData = panel.maintenanceData;
                const vm = () => panel.pages.tools.find(entry => entry.id === "windows-vm");
                root.require(vm().label === "Windows" && vm().icon === "windows-vm" && vm().appIcon === false
                    && !vm().catalogAction
                    && vm().description === I18n.t("startmenu.windows_vm_description")
                    && vm().desktopIds[0] === "swayshell-windows-vm.desktop" && panel.interactive(vm()),
                    "Without a virtual machine the row must offer to install it");
                panel.testMaintenance.data = Object.assign({}, toolsData,
                    {removals: Object.assign({}, panel.removals, {windows_vm: true})});
                root.require(panel.pages.tools.map(entry => entry.id).join(",")
                    === "localsend,bitwarden,rustdesk,windows-vm,windows-vm-settings,stop-windows-vm,repair-windows-vm",
                    "With something to remove, Tools must offer settings, stopping and repairing");
                root.require(panel.pages.remove.some(entry => entry.id === "remove-tools")
                    && panel.pages["remove-tools"].some(entry => entry.id === "remove-windows-vm"
                        && entry.app === "tools:windows_vm" && entry.iconName === "swayshell-windows-vm"),
                    "Remove → Tools must offer the Windows VM with its icon");
                searchVm("root", ["stop-windows-vm", "repair-windows-vm"]);
                searchVm("remove", ["remove-windows-vm"]);
                panel.testMaintenance.data = Object.assign({}, panel.maintenanceData,
                    {windows_vm_reason: "startmenu.windows_vm_kvm"});
                for (const id of ["windows-vm", "windows-vm-settings", "stop-windows-vm", "repair-windows-vm"]) {
                    const row = panel.pages.tools.find(entry => entry.id === id);
                    root.require(panel.interactive(row) === (id === "stop-windows-vm")
                        && panel.reasonText(row) === (id === "stop-windows-vm" ? "" : I18n.t("startmenu.windows_vm_kvm")),
                        "Without KVM only stopping must stay available: " + id);
                }
                panel.testMaintenance.data = Object.assign({}, toolsData, {native_installer: false});
                root.require(!vm(), "Without a native installer or existing state the row must be hidden");
                panel.testMaintenance.data = toolsData;
                panel.activate(localsend);
                phase = 87;
            } else if (phase === 87 && !host.isOpen) {
                const note = root.findButton(catalog.contentItem, "localsendFirewallNote", "objectName");
                const fwBtn = root.findButton(catalog.contentItem, "localsendOpenFirewall", "objectName");
                root.require(catalog.visible && catalog.flatpak && catalog.localsend && !catalog.loading
                    && catalog.entries.length === 1 && catalog.entries[0].name === "LocalSend"
                    && catalog.selectedRefs[0] === "org.localsend.localsend_app"
                    && note?.visible && note.text.includes("53317") && fwBtn?.visible,
                    "LocalSend must open the Flatpak window with its entry, firewall note and Firewall link");
                catalog.install();
                catalog.openFirewall();
                root.require(!catalog.visible && firewall.opened === 2,
                    "LocalSend Firewall link must close the catalog and open Firewall");
                widget.widget.togglePanel();
                phase = 880;
            } else if (phase === 880 && host.isOpen && !panel.testMaintenance.loading && !panel.apps.loading) {
                panel.testMaintenance.data = Object.assign({}, panel.maintenanceData, {flatpak: true, flathub: true});
                panel.setPage("tools");
                panel.activate(panel.menuEntries.find(entry => entry.id === "bitwarden"));
                phase = 881;
            } else if (phase === 881 && !host.isOpen) {
                root.require(catalog.visible && catalog.flatpak && !catalog.localsend && !catalog.loading
                    && catalog.entries.length === 1 && catalog.entries[0].name === "Bitwarden"
                    && catalog.selectedRefs[0] === "com.bitwarden.desktop",
                    "Bitwarden must open its fixed Flatpak catalog");
                catalog.install();
                catalog.visible = false;
                widget.widget.togglePanel();
                phase = 882;
            } else if (phase === 882 && host.isOpen && !panel.testMaintenance.loading && !panel.apps.loading) {
                panel.testMaintenance.data = Object.assign({}, panel.maintenanceData, {flatpak: true, flathub: true});
                panel.setPage("tools");
                panel.activate(panel.menuEntries.find(entry => entry.id === "rustdesk"));
                phase = 883;
            } else if (phase === 883 && !host.isOpen) {
                root.require(catalog.visible && catalog.flatpak && !catalog.localsend && !catalog.loading
                    && catalog.entries.length === 1 && catalog.entries[0].name === "RustDesk"
                    && catalog.selectedRefs[0] === "com.rustdesk.RustDesk",
                    "RustDesk must open its fixed Flatpak catalog");
                catalog.install();
                catalog.visible = false;
                widget.widget.togglePanel();
                phase = 88;
            } else if (phase === 88 && host.isOpen && !panel.testMaintenance.loading) {
                panel.testMaintenance.data = Object.assign({}, panel.maintenanceData, {
                    flatpak: true, flathub: true, removals: Object.assign({}, panel.removals, {localsend: true, bitwarden: true, rustdesk: true, mise: false})
                });
                panel.setPage("remove");
                root.require(!panel.menuEntries.some(entry => entry.id === "remove-development"),
                    "Remove must hide Development when mise is absent");
                root.require(!panel.menuEntries.some(entry => entry.id === "remove-localsend"),
                    "LocalSend must not appear loose in the Remove root");
                panel.activate(panel.menuEntries.find(entry => entry.id === "remove-tools"));
                root.require(panel.pages["remove-tools"].some(entry => entry.id === "remove-bitwarden"
                    && entry.removalAction === "remove-bitwarden"), "Tools must offer Bitwarden removal");
                root.require(panel.pages["remove-tools"].some(entry => entry.id === "remove-rustdesk"
                    && entry.removalAction === "remove-rustdesk"), "Tools must offer RustDesk removal");
                const removeLocalsend = panel.menuEntries.find(entry => entry.id === "remove-localsend");
                root.require(panel.page === "remove-tools" && removeLocalsend?.label === "LocalSend"
                    && removeLocalsend.removalAction === "remove-localsend" && panel.interactive(removeLocalsend),
                    "Remove → Tools must offer LocalSend");
                panel.back();
                root.require(panel.page === "remove"
                    && panel.visibleEntries[root.findButton(panel, "menuList", "objectName").currentIndex]?.id
                        === "remove-tools",
                    "Back from Remove → Tools must return to Remove with Tools selected");
                panel.activate(panel.menuEntries.find(entry => entry.id === "remove-tools"));
                panel.activate(panel.menuEntries.find(entry => entry.id === "remove-localsend"));
                phase = 90;
            } else if (phase === 90 && !host.isOpen) {
                widget.widget.togglePanel();
                phase = 900;
            } else if (phase === 900 && host.isOpen && !panel.testMaintenance.loading) {
                panel.testMaintenance.data = Object.assign({}, panel.maintenanceData, {
                    removals: Object.assign({}, panel.removals, {bitwarden: true})
                });
                panel.setPage("remove-tools");
                panel.activate(panel.menuEntries.find(entry => entry.id === "remove-bitwarden"));
                phase = 901;
            } else if (phase === 901 && !host.isOpen) {
                widget.widget.togglePanel();
                phase = 902;
            } else if (phase === 902 && host.isOpen && !panel.testMaintenance.loading) {
                panel.testMaintenance.data = Object.assign({}, panel.maintenanceData, {
                    removals: Object.assign({}, panel.removals, {rustdesk: true})
                });
                panel.setPage("remove-tools");
                panel.activate(panel.menuEntries.find(entry => entry.id === "remove-rustdesk"));
                phase = 903;
            } else if (phase === 903 && !host.isOpen) {
                widget.widget.togglePanel();
                phase = 91;
            } else if (phase === 91 && host.isOpen && !panel.testMaintenance.loading) {
                panel.setPage("remove");
                panel.activate(panel.menuEntries.find(entry => entry.id === "remove-ai"));
                root.require(panel.page === "remove-ai" && panel.menuEntries.map(entry => entry.id).join(",") ===
                    "pi,manual-claude", "Remove AI must list the removable tool plus informative rows for CLIs without an uninstaller");
                const manualClaude = panel.menuEntries.find(entry => entry.id === "manual-claude");
                root.require(manualClaude?.displayOnly && !manualClaude.removalAction && !panel.interactive(manualClaude),
                    "The manual-* row must not be activable as a removal");
                phase = 92;
            } else if (phase === 92 && !panel.testMaintenance.loading) {
                const pi = panel.menuEntries.find(entry => entry.id === "pi");
                root.require(pi && panel.interactive(pi), "Pi must be interactive in Remove AI");
                panel.activate(pi);
                phase = 95;
            } else if (phase === 95 && !host.isOpen) {
                widget.widget.togglePanel();
                phase = 96;
            } else if (phase === 96 && host.isOpen && !panel.testMaintenance.loading) {
                panel.testMaintenance.data = Object.assign({}, panel.maintenanceData, {
                    removals: Object.assign({}, panel.removals, {gaming: ["heroic"]})
                });
                panel.setPage("remove-gaming");
                const [game] = panel.menuEntries;
                root.require(panel.menuEntries.length === 1 && game.id === "heroic"
                    && game.iconNames.join(",") === panel.installGames.find(entry => entry.id === game.id).iconNames.join(","),
                    "Remove Gaming must show the installed launcher with its Install icon");
                panel.activate(game);
                root.require(!catalog.visible, "Removing an installed launcher must use the terminal");
                nextAt = Date.now() + 150;
                phase = 89;
            } else if (phase === 89 && !host.isOpen && Date.now() >= nextAt) {
                widget.widget.togglePanel();
                phase = 910;
            // The reopened panel offers nothing to install until apps.py has answered.
            } else if (phase === 910 && host.isOpen && !panel.testMaintenance.loading && !panel.apps.loading) {
                panel.setPage("all-apps");
                const search = root.findButton(panel, "menuSearch", "objectName");
                search.text = "claude";
                const claude = root.listRow(panel, entry => entry.app === "ai:claude");
                const claudeMenu = root.childObject(claude, "applicationMenu");
                root.require(claude.removal === null && panel.removalRow(claude.entry) === null,
                    "An app without a supported uninstaller must not offer Remove");
                host.click(claude, claude.width / 2, claude.height / 2, Qt.RightButton);
                root.require(!claudeMenu.visible, "Right click without any action must not open a menu");
                search.text = "lutris";
                root.require(!panel.visibleEntries.some(entry => entry.app === "gaming:lutris"),
                    "All applications must not list an app that is not installed");
                panel.setPage("root");
                search.text = "lutris";
                const lutris = root.listRow(panel, entry => entry.app === "gaming:lutris");
                root.require(lutris.entry.detail === "Install" && lutris.entry.catalogAction === "install"
                    && panel.visibleEntries.filter(entry => entry.app === "gaming:lutris").length === 1
                    && panel.visibleEntries[0].app === "gaming:lutris",
                    "The root search must find an installable app once, first");
                host.press(Qt.Key_Return);
                phase = 911;
            } else if (phase === 911 && !host.isOpen) {
                widget.widget.togglePanel();
                phase = 912;
            } else if (phase === 912 && host.isOpen && !panel.testMaintenance.loading) {
                panel.setPage("all-apps");
                root.findButton(panel, "menuSearch", "objectName").text = "pi";
                const pi = root.listRow(panel, entry => entry.app === "ai:pi");
                root.require(pi.entry.detail === "Installed" && pi.entry.catalogAction === "open",
                    "An installed AI CLI without a launcher must be listed and only open");
                host.click(pi, pi.width / 2, pi.height / 2, Qt.RightButton);
                const menu = root.childObject(pi, "applicationMenu");
                const remove = root.removeItem(menu);
                root.require(menu.visible && remove?.visible && remove.enabled,
                    "Right click must offer Remove for an app with an uninstaller");
                remove.triggered();
                menu.close();
                phase = 913;
            } else if (phase === 913 && !host.isOpen) {
                widget.widget.togglePanel();
                phase = 914;
            } else if (phase === 914 && host.isOpen && !panel.testMaintenance.loading
                    && panel.pages.apps.length === 5) {
                // A reopened panel lists no installed application until apps.py answers.
                panel.setPage("all-apps");
                root.findButton(panel, "menuSearch", "objectName").text = "editor";
                const editor = root.listRow(panel, entry => entry.id === "first.desktop");
                root.require(editor.entry.detail === "Installed" && editor.removal === null,
                    "An installed application outside the catalog must only open");
                host.press(Qt.Key_Return);
                phase = 915;
            } else if (phase === 915 && !host.isOpen) {
                widget.widget.togglePanel();
                phase = 916;
            } else if (phase === 916 && host.isOpen && !panel.testMaintenance.loading
                    && panel.testConfiguration.data) {
                const row = id => panel.menuEntries.find(entry => entry.id === id);
                // Set right after navigating: the reload that a page change starts answers later.
                const openLayout = (themeName, extra) => {
                    panel.setPage("appearance");
                    panel.testConfiguration.data = Object.assign({}, panel.testConfiguration.data,
                        {themeName}, extra);
                    if (row("appearance-layout"))
                        panel.activate(row("appearance-layout"));
                };
                openLayout("retro-terminal", {elevenLayoutUndo: false, crystalLayoutUndo: false});
                root.require(panel.page === "appearance" && !row("appearance-layout") && !row("eleven-layout")
                    && !row("crystal-layout"), "A theme without a layout must offer none");
                // A copy left by another theme can still be removed, and only removed.
                openLayout("retro-terminal", {elevenLayoutUndo: true, crystalLayoutUndo: true});
                root.require(panel.page === "appearance-layout" && row("eleven-layout-undo")
                    && row("crystal-layout-undo") && !row("eleven-layout") && !row("crystal-layout"),
                    "A theme without a layout must still offer to remove the copies");
                panel.testConfiguration.data = Object.assign({}, panel.testConfiguration.data,
                    {elevenLayoutUndo: false, crystalLayoutUndo: false});
                root.require(panel.page === "appearance" && !row("appearance-layout"),
                    "Removing the last copy must leave the empty layout page");
                openLayout("eleven", {crystalLayoutUndo: true});
                root.require(row("eleven-layout") && row("crystal-layout-undo") && !row("eleven-layout-undo"),
                    "Eleven must offer to remove a Crystal copy");
                panel.testConfiguration.data = Object.assign({}, panel.testConfiguration.data,
                    {crystalLayoutUndo: false});
                openLayout("eleven");
                root.require(panel.page === "appearance-layout" && row("eleven-layout")
                    && !row("eleven-layout-undo") && !row("crystal-layout"),
                    "Eleven must offer only its layout, without removal");
                panel.activate(row("eleven-layout"));
                root.require(panel.confirming && !appearance.elevenWrites.length, "Eleven layout must ask first");
                host.press(Qt.Key_Return);
                root.require(!panel.confirming && !appearance.elevenWrites.length, "Cancel applied the layout");
                panel.activate(row("eleven-layout"));
                host.press(Qt.Key_Escape);
                root.require(!panel.confirming && panel.page === "appearance-layout"
                    && !appearance.elevenWrites.length, "Escape must only cancel the layout");
                panel.activate(row("eleven-layout"));
                panel.setPage("root");
                root.require(!panel.confirming, "Changing page must disarm the layout");
                openLayout("eleven");
                panel.activate(row("eleven-layout"));
                host.press(Qt.Key_Right);
                host.press(Qt.Key_Return);
                root.require(!panel.confirming && appearance.elevenWrites.join(",") === "apply",
                    "Confirm must apply the layout once");
                openLayout("crystalshell");
                root.require(row("crystal-layout") && !row("crystal-layout-undo") && !row("eleven-layout"),
                    "Crystal must offer only its layout, without removal");
                panel.activate(row("crystal-layout"));
                root.require(panel.confirming && !appearance.crystalWrites.length, "Crystal layout must ask first");
                host.press(Qt.Key_Right);
                host.press(Qt.Key_Return);
                root.require(!panel.confirming && appearance.crystalWrites.join(",") === "apply"
                    && appearance.elevenWrites.join(",") === "apply", "Confirm must apply only Crystal");
                panel.testConfiguration.data = Object.assign({}, panel.testConfiguration.data,
                    {crystalLayoutUndo: true});
                panel.activate(row("crystal-layout-undo"));
                root.require(!panel.confirming && appearance.crystalWrites.join(",") === "apply,undo",
                    "Crystal undo must run without confirmation");
                panel.testConfiguration.data = Object.assign({}, panel.testConfiguration.data,
                    {elevenLayoutUndo: true});
                panel.activate(row("crystal-layout"));
                panel.activate(row("crystal-layout-undo"));
                root.require(!panel.confirming && appearance.crystalWrites.join(",") === "apply,undo",
                    "Crystal must wait for the Eleven undo");
                panel.testConfiguration.data = Object.assign({}, panel.testConfiguration.data,
                    {elevenLayoutUndo: true, themes: ["eleven"]});
                panel.activate(row("eleven-layout-undo"));
                root.require(!panel.confirming && appearance.elevenWrites.join(",") === "apply,undo",
                    "Undo must run without confirmation");
                panel.setPage("themes");
                panel.activate(row("eleven"));
                root.require(appearance.writes[appearance.writes.length - 1] === "theme:eleven"
                    && appearance.elevenWrites.join(",") === "apply,undo",
                    "Choosing the Eleven theme must not change the layout");
                appearanceProbe.saveElevenLayout("apply");
                panel.close();
                phase = 917;
            } else if (phase === 917 && !host.isOpen && appearanceProbe.messageKey !== "") {
                // `running` stays false until Process emits started; wait for the exit result.
                root.require(appearanceProbe.messageKey === "settings.saved",
                    "Eleven layout command failed: " + appearanceProbe.messageKey);
                console.log("STARTMENU_PASSED", power.executions.join(","), power.armedAction === "");
                Qt.quit();
            }
        }
    }
}
""", "STARTMENU")
