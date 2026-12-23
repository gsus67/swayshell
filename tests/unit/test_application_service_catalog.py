"""The catalog refresh and failure state of the real ApplicationService, under an offscreen quickshell (#313)."""

import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[2]
QS = shutil.which("quickshell") or shutil.which("qs")
sys.path.insert(0, str(ROOT))
from tests.unit import profile_env  # noqa: E402,F401 - throwaway profile
from tests.unit.probe_process import run_in_group  # noqa: E402

# Stands in for apps.py: each run does the next step of the plan: "hang", "fail" (exit 1), "garbage" (exit 0 with
# text that is not JSON) or the id it lists.
FAKE_APPS = r'''import json, os, sys, time
from pathlib import Path

state = Path(os.environ["APPS_STATE"])
with (state / "runs").open("a") as runs:
    runs.write("run\n")
plan = json.loads((state / "plan.json").read_text())
step = plan[min(len((state / "runs").read_text().splitlines()), len(plan)) - 1]
if step == "hang":
    time.sleep(60)
if step == "fail":
    sys.exit(1)
if step == "garbage":
    print("not json")
    sys.exit(0)
print(json.dumps([{"id": step}]))
'''


@unittest.skipUnless(QS, "quickshell requerido")
class CatalogRefreshTests(unittest.TestCase):
    def probe(self, scenario, plan):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "shell"
            root.mkdir()
            for name in ("i18n", "themes"):
                (root.parent / name).symlink_to(ROOT / name, target_is_directory=True)
            shutil.copytree(ROOT / "shell/core", root / "core", ignore=shutil.ignore_patterns("__pycache__"))
            service = root / "core/ApplicationService.qml"
            source = service.read_text(encoding="utf-8")
            # Only the catalog deadline, shortened so the probe does not wait for the real one.
            self.assertEqual(source.count("interval: 5000"), 1)
            source = source.replace("interval: 5000", "interval: 3000")
            # A hook right after the deadline stops the process: it was asked to end but has not exited yet.
            marker = "            catalog.running = false;\n"
            self.assertEqual(source.count(marker), 1)
            source = source.replace(marker, marker + "            apps.deadlineKilled();\n")
            flag = "    property bool refreshPending: false\n"
            self.assertEqual(source.count(flag), 1)
            service.write_text(source.replace(flag, flag + "    signal deadlineKilled()\n"), encoding="utf-8")
            helper = root / "modules/startmenu/apps.py"
            helper.parent.mkdir(parents=True)
            helper.write_text(FAKE_APPS, encoding="utf-8")
            (root.parent / "plan.json").write_text(json.dumps(plan), encoding="utf-8")
            (root / "shell.qml").write_text(PROBE, encoding="utf-8")
            env = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QPA_PLATFORMTHEME": "generic",
                   "QT_QUICK_BACKEND": "software", "XDG_RUNTIME_DIR": directory,
                   "XDG_CACHE_HOME": directory, "XDG_CONFIG_HOME": directory,
                   "XDG_STATE_HOME": directory, "XDG_DATA_HOME": directory,
                   "APPS_STATE": directory, "SCENARIO": scenario}
            env.pop("WAYLAND_DISPLAY", None)
            result = run_in_group([QS, "-p", str(root / "shell.qml"), "--no-color"], env=env, timeout=40)
            output = result.stdout + result.stderr
            self.assertEqual(result.returncode, 0, output)
            self.assertIn("CATALOG_REFRESH_PASSED", output)
            for error in ("ReferenceError", "TypeError", "Binding loop"):
                self.assertNotIn(error, output)

    def test_a_refresh_queued_before_the_deadline_is_not_dropped(self):
        self.probe("queued", ["hang", "second.desktop"])

    def test_a_refresh_asked_while_the_timed_out_read_still_runs_is_not_dropped(self):
        self.probe("late", ["hang", "second.desktop"])

    def test_a_failure_stays_until_a_list_is_read(self):
        self.probe("failure", ["fail", "fail", "read.desktop"])

    def test_a_failure_after_a_good_read_keeps_the_list_and_reports_it(self):
        self.probe("after_good", ["good.desktop", "fail", "second.desktop"])

    def test_an_exit_0_with_invalid_json_is_a_failure(self):
        self.probe("invalid", ["garbage", "garbage", "read.desktop"])


PROBE = r'''
import QtQuick
import Quickshell
import qs.core

ShellRoot {
    id: root
    readonly property string scenario: Quickshell.env("SCENARIO")
    property int step: 0
    property bool asked: false

    function require(condition, message) {
        if (!condition)
            throw new Error(message);
    }

    function fail(message) {
        console.error("CATALOG_REFRESH_FAILED", scenario, message);
        Qt.exit(1);
    }

    function passed() {
        console.log("CATALOG_REFRESH_PASSED");
        Qt.quit();
    }

    ApplicationService {
        id: service
        // The deadline has stopped the process, which has not exited yet: a request made now is still owed.
        onDeadlineKilled: if (root.scenario === "late" && !root.asked) {
            root.asked = true;
            service.refresh();
            if (!service.refreshPending)
                root.fail("the request did not arrive while the killed process was running");
        }
    }

    Timer {
        running: true; repeat: true; interval: 100
        property int ticks: 0
        onTriggered: {
            try {
                root.require(++ticks < 150, "timed out at step " + root.step + ", loading " + service.loading
                    + ", failed " + service.failed + ", " + JSON.stringify(service.entries));
                if (root.scenario === "after_good") {
                    if (service.loading)
                        return;
                    if (root.step === 0) {
                        root.require(service.loaded && !service.failed && service.entries[0]?.id === "good.desktop",
                            "The first read must list the application");
                        service.refresh();
                        root.require(service.loading, "The refresh must start");
                        root.step++;
                        return;
                    }
                    if (root.step === 1) {
                        root.require(service.failed && service.loaded && service.entries[0]?.id === "good.desktop",
                            "A failure after a good read must be reported and keep the last list");
                        service.refresh();
                        root.step++;
                        return;
                    }
                    root.require(!service.failed && service.loaded && service.entries[0]?.id === "second.desktop",
                        "A list that was read must clear the failure");
                    stop();
                    root.passed();
                    return;
                }
                if (root.scenario === "failure" || root.scenario === "invalid") {
                    if (service.loading)
                        return;
                    if (root.step < 2) {
                        root.require(service.failed && !service.loaded, "A failed read must be reported");
                        service.refresh();
                        root.require(service.loading && service.failed,
                            "A retry must keep the state unknown until it reads a list");
                        root.step++;
                        return;
                    }
                    root.require(!service.failed && service.loaded && service.entries[0]?.id === "read.desktop",
                        "A list that was read must clear the failure");
                    stop();
                    root.passed();
                    return;
                }
                if (root.scenario === "queued" && root.step === 0) {
                    service.refresh();
                    root.require(service.refreshPending, "The first read must still be running");
                    root.step++;
                } else if (service.entries[0]?.id === "second.desktop" && !service.loading) {
                    root.require(!service.failed && service.loaded, "The second read must clear the failure");
                    stop();
                    root.passed();
                }
            } catch (error) {
                stop();
                root.fail(error.message);
            }
        }
    }
}
'''


if __name__ == "__main__":
    unittest.main()
