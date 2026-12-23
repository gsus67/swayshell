"""Deferred calls must die with the object that asked for them (issue #267).

Qt.callLater keeps the call (a closure or a method reference) alive after its panel, row or window is destroyed,
and it then fails with a TypeError. A child Timer with interval 0 does the same work and is destroyed with its owner.
"""
import json
import re
import shutil
import subprocess
import unittest
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SHELL = ROOT / "shell"
NODE = shutil.which("node")

# Objects that live as long as the shell process: nothing can be destroyed before the call runs.
PROCESS_LIFETIME = {
    "shell.qml": 3,
    # The root Scope, declared once in shell.qml: the fallback retry, the helper probe and the lock-state write.
    "core/LockScreen.qml": 3,
    "core/PanelHost.qml": 1,
    "core/PackageWindow.qml": 1,
    "core/ExeSavesWindow.qml": 1,
    "modules/quicksettings/QuickSettings.qml": 1,
}

LITERALS = r"""("(?:\\.|[^"\\\n])*"|'(?:\\.|[^'\\\n])*'|`(?:\\.|[^`\\])*`)|//[^\n]*|/\*[\s\S]*?\*/"""
# What builds objects that can die before the shell does: a screen's surface, the rows of a list.
SHORT_LIVED = re.compile(r"\b(?:(?:delegate|sourceComponent):\s*[\w.]+|component \w+:\s*[\w.]+"
                         r"|Component|Variants|Repeater|WlSessionLockSurface)\s*\{")


def code(path):
    """The file without its comments."""
    return re.sub(LITERALS, lambda match: match.group(1) or "", path.read_text(encoding="utf-8"))


def bare(source):
    """The source without comments and with empty strings: its braces and words are those of the code."""
    return re.sub(LITERALS, lambda match: '""' if match.group(1) else "", source)


def block_end(text, start):
    """Index of the brace that closes the one at start."""
    depth = 0
    for index in range(start, len(text)):
        depth += {"{": 1, "}": -1}.get(text[index], 0)
        if depth == 0:
            return index
    raise ValueError("unbalanced braces")


def short_lived_blocks(source):
    return [source[match.start():block_end(source, match.end() - 1) + 1]
            for match in SHORT_LIVED.finditer(source)]


def trigger_handlers(source):
    """What each onTriggered runs: its whole block, or the rest of its line."""
    handlers = []
    for match in re.finditer(r"\bonTriggered:\s*(?:\([^()]*\)\s*=>\s*|function\s*\([^()]*\)\s*)?", source):
        start = match.end()
        if source.startswith("{", start):
            handlers.append(source[start:block_end(source, start) + 1])
        else:
            handlers.append(source[start:].split("\n", 1)[0])
    return handlers


def deferred_handler(source, name):
    """The one call made by the Timer called name if it only defers it (zero interval, one shot), or None."""
    match = re.search(rf"(?:\bTimer\s*\{{\s*id: {name}\b|\bproperty Timer {name}: Timer\s*\{{)"
                      r"[\s;]*interval: 0[\s;]+onTriggered:[ \t]*([\w.?]+\([^()\n]*\))\s*\}", bare(source))
    return match.group(1) if match else None


TIMER = re.compile(r"(?:\bTimer\s*\{\s*id:\s*(\w+)|\bproperty Timer (\w+):\s*Timer\s*\{)")

# Every Timer with a zero interval of the shell: file -> name -> what each of its declarations runs (whitespace
# collapsed). The name is also started from its own file. A new one has to be added here.
DEFERRED_TIMERS = {
    "core/ApplicationService.qml": {"preferenceLater": ["apps.runNextPreference()"],
                                    "reloadQueued": ["apps.refresh()"]},
    "core/AudioService.qml": {"portsLater": ["audio.nextPorts()"]},
    "core/BarDrag.qml": {"settleLater": [
        "{ if (!mover.running && deadline.running) { deadline.stop(); saveError.restart(); } }"]},
    "core/BluetoothView.qml": {"placeKeyboardLater": ["view.placeKeyboard()"]},
    "core/FirewallView.qml": {"activityLater": ["view.loadActivity()"], "keepFocusLater": ["view.keepFocus()"],
                              "restoreFocusLater": ["view.restoreFocus()"]},
    "core/LockBox.qml": {"focusLater": ["box.focusInput()"]},
    "core/NightlightService.qml": {"toggleLater": ["service.toggle()"]},
    "core/NotificationService.qml": {"limitLater": ["service.enforceLimit()"]},
    "core/PolkitPrompt.qml": {"focusLater": ["prompt.focusInput()"]},
    "core/PolkitPromptWindow.qml": {"focusLater": ["prompt.focusInput()"]},
    "core/SecurityWindowBody.qml": {"focusPageLater": ["rootItem.focusCurrentPage()"]},
    "core/SelinuxAlertsView.qml": {"restoreFocusLater": ["view.restoreLostFocus()"]},
    "core/SelinuxSummaryView.qml": {"keepFocusLater": ["view.keepFocus()"]},
    "core/SysfsService.qml": {"updateLater": ["service.updateEntries()"]},
    "core/SystemInfoService.qml": {"writeDefaultLater": [
        "{ if (!info.configReady) fastfetchFile.setText(About.fastfetchConfig({ accent: String(Theme.accent), "
        "text: String(Theme.text), muted: String(Theme.muted) })); }"]},
    "modules/clock/ElevenNotifications.qml": {"syncLater": ["center.sync()"]},
    "modules/display/Panel.qml": {"recheckLater": ["panel.refresh()"], "revealFocusLater": ["panel.revealFocus()"],
                                  "revealConfirmationLater": ["panel.revealConfirmation()"],
                                  "applyLater": ["panel.apply(applyLater.args)"]},
    "modules/network/Panel.qml": {"unloadLater": ["panel.unloadSpeedOverlay()"]},
    "modules/quicksettings/Backlight.qml": {"writeLater": ["backlight.writePending()"]},
    "modules/quicksettings/Panel.qml": {"settleLater": [
        "{ const lost = wifiRepeater.focusedSsid !== \"\"; wifiRepeater.focusedSsid = \"\"; "
        "panel.settleListFocus(wifiRepeater, wifiRows, lost, Qt.OtherFocusReason); }",
        "{ const lost = bluetoothRepeater.focusedAddress !== \"\"; bluetoothRepeater.focusedAddress = \"\"; "
        "panel.settleListFocus(bluetoothRepeater, bluetoothRows, lost, Qt.OtherFocusReason); }"]},
    "modules/startmenu/Panel.qml": {
        "searchFocusLater": ["search.forceActiveFocus()"],
        "defaultsLater": ['if (panel.page in panel.defaultPages) panel.loadDefaults(panel.page, "")']},
    "modules/tray/Panel.qml": {"restoreFocusLater": ["panel.restoreFocus()"],
                               "focusLater": ["panel.focusFirstModule()"]},
    "shell.qml": {"shownLater": ["bar.updateShown()"], "replacedLater": ["bar.applyReplaced()"]},
    "ui/RefocusRepeater.qml": {"settleLater": ["repeater.settle()"]},
    "ui/WifiJoinForm.qml": {"settleLater": ["form.settle()"]},
}


def zero_timers(source):
    """The Timers of a file that only defer a call: name -> what each declaration runs, whitespace collapsed.

    A Timer counts if its interval is 0 and it neither repeats nor starts running by itself."""
    text = bare(source)
    found = {}
    for match in TIMER.finditer(text):
        brace = text.index("{", match.start())
        body = text[brace + 1:block_end(text, brace)]
        if not re.search(r"\binterval:\s*0(?![\w.])", body) or re.search(r"\b(?:repeat|running):\s*true\b", body):
            continue
        trigger = re.search(r"\bonTriggered:[ \t]*", body)
        if trigger is None:
            continue
        start = trigger.end()
        text_run = body[start:block_end(body, start) + 1] if body.startswith("{", start) \
            else body[start:].split("\n", 1)[0]
        found.setdefault(match.group(1) or match.group(2), []).append(" ".join(text_run.split()))
    return found


def sources():
    return sorted([*SHELL.rglob("*.qml"), *SHELL.rglob("*.js")])


class DeferredCallTests(unittest.TestCase):
    def test_only_objects_that_live_as_long_as_the_shell_use_call_later(self):
        found = Counter()
        for path in sources():
            count = len(re.findall(r"\bcallLater\b", code(path)))
            if count:
                found[path.relative_to(SHELL).as_posix()] = count
        self.assertEqual(dict(found), PROCESS_LIFETIME,
                         "use a child Timer with interval 0: it dies with the object")

    def test_the_deferred_calls_of_the_shell_file_are_those_of_its_root_functions(self):
        # The count alone would let one move to a per-screen bar, which dies with its screen.
        shell = code(SHELL / "shell.qml")
        names = ("openTaskManager", "openStartPage", "openModule")
        self.assertEqual(len(names), PROCESS_LIFETIME["shell.qml"])
        for name in names:
            with self.subTest(function=name):
                body = re.search(rf"^    function {name}\([^)]*\) \{{$(.*?)^    \}}$", shell, re.M | re.S)
                self.assertIsNotNone(body)
                self.assertEqual(len(re.findall(r"\bcallLater\b", body.group(1))), 1)

    def test_no_allowed_call_later_belongs_to_a_screen_surface_or_a_row(self):
        # The same for the other files: moving one there would keep the count.
        for name in PROCESS_LIFETIME:
            with self.subTest(file=name):
                for block in short_lived_blocks(bare((SHELL / name).read_text(encoding="utf-8"))):
                    self.assertNotIn("callLater", block)

    def test_a_call_later_in_a_short_lived_block_is_found(self):
        call = "onClicked: { if (ready) { Qt.callLater(root.reload); } }"
        for opener in ("delegate: ListRow", "sourceComponent: Item", "component Row: Item", "surface: Component",
                       "Variants", "Repeater", "WlSessionLockSurface"):
            with self.subTest(opener=opener):
                blocks = short_lived_blocks(bare(f"Scope {{ {opener} {{ {call} }} }}"))
                self.assertTrue(any("callLater" in block for block in blocks))
        outside = f"Scope {{ Process {{ {call} }} Repeater {{ model: 1 }} Component.onCompleted: go() }}"
        self.assertFalse(any("callLater" in block for block in short_lived_blocks(bare(outside))))

    def test_only_a_zero_one_shot_timer_counts_as_a_deferred_call(self):
        for source in ("Timer { id: later; interval: 0\n onTriggered: view.sync() }",
                       "Timer {\n id: later\n interval: 0\n onTriggered: view.sync()\n }",
                       "property Timer later: Timer {\n interval: 0\n onTriggered: view.sync()\n }"):
            with self.subTest(source=source):
                self.assertEqual(deferred_handler(source, "later"), "view.sync()")
        for body in ("interval: 100\n onTriggered: view.sync()",
                     "interval: 0\n repeat: true\n onTriggered: view.sync()",
                     "interval: 0\n onTriggered: view.sync()\n running: true",
                     "interval: 0"):
            with self.subTest(body=body):
                self.assertIsNone(deferred_handler(f"Timer {{\n id: later\n {body}\n }}", "later"))
        running = "Timer {\n running: true\n id: later\n interval: 0\n onTriggered: view.sync()\n }"
        self.assertIsNone(deferred_handler(running, "later"))

    def test_every_deferred_timer_runs_the_call_it_replaced_and_is_started(self):
        # The count of callLater only says that none came back: this pins each Timer (its owner, its call and
        # that something starts it), so a broken handler, a wrong id or a deleted start() fails here.
        found = {}
        for path in sources():
            timers = zero_timers(path.read_text(encoding="utf-8"))
            if timers:
                found[path.relative_to(SHELL).as_posix()] = timers
        self.assertEqual(found, DEFERRED_TIMERS)
        for name, timers in DEFERRED_TIMERS.items():
            source = code(SHELL / name)
            for timer in timers:
                with self.subTest(file=name, timer=timer):
                    self.assertRegex(source, rf"\b{timer}\.(?:start|restart)\(\)")

    def test_a_deferred_timer_that_is_broken_is_found(self):
        good = "Timer {\n id: later\n interval: 0\n onTriggered: view.sync()\n }\nonX: later.start()"
        self.assertEqual(zero_timers(good), {"later": ["view.sync()"]})
        for broken in (good.replace("view.sync()", "view.syncc()"), good.replace("later\n", "lates\n", 1),
                       good.replace("interval: 0", "interval: 5"), good.replace("view.sync()", "{ view.sync(); }")):
            with self.subTest(source=broken):
                self.assertNotEqual(zero_timers(broken), {"later": ["view.sync()"]})
        block = "property Timer later: Timer {\n interval: 0\n onTriggered: {\n a();\n b();\n }\n}"
        self.assertEqual(zero_timers(block), {"later": ["{ a(); b(); }"]})

    @unittest.skipUnless(NODE, "node requerido para ejecutar la función de la captura")
    def test_an_image_grabbed_for_a_drag_checks_that_the_drag_still_exists(self):
        found = re.search(r"\.grabToImage\((result => \{.*?\})\);", code(SHELL / "core/BarDrag.qml"), re.S)
        self.assertIsNotNone(found)
        callback = found.group(1)
        unguarded = callback.replace("drag?.", "drag.")
        self.assertNotEqual(unguarded, callback)
        script = """
            const vm = require('vm');
            const run = (callback, drag, url = 'grab') => {
                const scope = {gesture: {}, ghostImage: {source: ''}, result: url && {url}};
                scope.drag = drag && {dragging: drag.dragging,
                                      ghostCapture: drag.stale ? {} : scope.gesture};
                try {
                    vm.runInNewContext('(' + callback + ')(result)', scope);
                } catch (error) {
                    return error.name;
                }
                return scope.ghostImage.source;
            };
            const [guarded, unguarded] = process.argv.slice(1);
            console.log(JSON.stringify({
                alive: run(guarded, {dragging: true}),
                destroyed: run(guarded, null),
                dropped: run(guarded, {dragging: false}),
                superseded: run(guarded, {dragging: true, stale: true}),
                failed: run(guarded, {dragging: true}, ''),
                unguarded: run(unguarded, null)}));
        """
        result = subprocess.run(  # noqa: S603 - resolved node, fixed script and the callback of BarDrag.qml
            [NODE, "-e", script, callback, unguarded], text=True, capture_output=True, check=True, timeout=5)
        self.assertEqual(json.loads(result.stdout),
                         {"alive": "grab", "destroyed": "", "dropped": "", "superseded": "", "failed": "",
                          "unguarded": "TypeError"})


if __name__ == "__main__":
    unittest.main()
