import json
from pathlib import Path
import re
import shutil
import subprocess
import unittest


ROOT = Path(__file__).resolve().parents[2]
NODE = shutil.which("node")


@unittest.skipUnless(NODE, "node requerido para ejercitar el modelo usado por QML")
class WorkspaceTests(unittest.TestCase):
    def buttons(self, workspaces, count=5, screen="DP-1"):
        result = subprocess.run(  # noqa: S603 - resolved node, fixed local model script
            [NODE, "-e", """
                const fs = require('fs');
                const vm = require('vm');
                const context = vm.createContext({});
                vm.runInContext(fs.readFileSync(process.argv[1], 'utf8'), context);
                const input = JSON.parse(fs.readFileSync(0, 'utf8'));
                console.log(JSON.stringify(context.buttons(input.workspaces, input.count, input.screen)));
            """, str(ROOT / "shell/modules/workspaces/WorkspaceModel.js")],
            input=json.dumps({"workspaces": workspaces, "count": count, "screen": screen}),
            text=True, capture_output=True, check=True, timeout=5,
        )
        return json.loads(result.stdout)

    def test_empty_sway_still_has_five_workspaces(self):
        buttons = self.buttons([])
        self.assertEqual([button["label"] for button in buttons], ["1", "2", "3", "4", "5"])
        self.assertTrue(all(button["workspace"] is None for button in buttons))

    def test_existing_numbered_workspace_fills_slot_and_extras_follow_fixed_range(self):
        active = {"number": 2, "name": "2: web", "active": True, "urgent": False,
                  "monitor": {"name": "DP-1"}}
        extra = {"number": 9, "name": "9", "active": False, "urgent": True,
                 "monitor": {"name": "DP-1"}}
        named = {"number": -1, "name": "chat", "active": False, "urgent": False,
                 "monitor": {"name": "DP-1"}}
        buttons = self.buttons([extra, active, named])
        self.assertEqual([button["label"] for button in buttons],
                         ["1", "2", "3", "4", "5", "chat", "9"])
        self.assertEqual(buttons[1]["workspace"], active)
        self.assertEqual(buttons[5]["workspace"], named)
        self.assertEqual(buttons[6]["workspace"], extra)
        self.assertIsNone(buttons[0]["workspace"])

    def test_count_changes_range_without_losing_existing_workspaces(self):
        workspaces = [{"number": 2, "name": "2", "monitor": {"name": "DP-1"}}]
        self.assertEqual([button["label"] for button in self.buttons(workspaces, 1)], ["1", "2"])
        buttons = self.buttons(workspaces, 10)
        self.assertEqual([button["number"] for button in buttons], [1, 2, 3, 4, 5, 6, 7, 8, 9, 10])
        self.assertEqual(buttons[1]["workspace"], workspaces[0])

    def test_extras_are_sorted_numerically_and_ties_keep_input_order(self):
        workspaces = [{"number": number, "name": name, "monitor": {"name": "DP-1"}}
                      for number, name in [(12, "12"), (9, "9"), (-1, "chat"),
                                           (9, "9: web"), (6, "6")]]
        extras = self.buttons(workspaces)[5:]
        self.assertEqual([b["number"] for b in extras], [-1, 6, 9, 9, 12])
        self.assertEqual([b["label"] for b in extras], ["chat", "6", "9", "9: web", "12"])

    def click(self, screen, existing=False):
        source = (ROOT / "shell/core/WorkspaceService.qml").read_text(encoding="utf-8")
        handler = re.search(r"function activate\([^\n]+\{(.*?)^    \}", source, re.S | re.M)
        self.assertIsNotNone(handler)
        result = subprocess.run(  # noqa: S603 - resolved node, local QML handler in isolated context
            [NODE, "-e", """
                const fs = require('fs');
                const vm = require('vm');
                const input = JSON.parse(fs.readFileSync(0, 'utf8'));
                const calls = [];
                vm.runInNewContext('(function () {' + input.handler + '})()', {
                    output: input.screen,
                    entry: {number: 3, workspace: input.existing ? {name: '3: web'} : null},
                    I3: {
                        workspaces: {values: [
                            {name: '3: web', monitor: {name: 'HDMI-1'}, activate: () => calls.push('remote')},
                            {name: '3: web', monitor: {name: 'DP-1'}, activate: () => calls.push('activate')},
                        ]},
                        dispatch: command => calls.push(command),
                    },
                }, {timeout: 1000});
                console.log(JSON.stringify(calls));
            """],
            input=json.dumps({"handler": handler.group(1), "screen": screen, "existing": existing}),
            text=True, capture_output=True, check=True, timeout=5,
        )
        return json.loads(result.stdout)

    def test_empty_slot_focuses_own_output_before_creating_workspace(self):
        for screen in ["DP-1", "HDMI-A-1", "eDP_1.2"]:
            with self.subTest(screen=screen):
                self.assertEqual(self.click(screen),
                                 ["focus output " + screen, "workspace number 3"])

    def test_unsafe_output_names_cannot_dispatch_commands(self):
        for screen in ["", "DP-1; exec bad", "DP-1, workspace 9", 'DP-1"', "DP-1\n", None]:
            with self.subTest(screen=screen):
                self.assertEqual(self.click(screen), [])

    def test_existing_workspace_uses_activation(self):
        self.assertEqual(self.click("DP-1", existing=True), ["activate"])

    def test_each_monitor_only_binds_its_own_workspaces_and_extras(self):
        local = {"number": 2, "name": "2", "monitor": {"name": "DP-1"}}
        remote = {"number": 2, "name": "2: web", "active": True,
                  "monitor": {"name": "HDMI-A-1"}}
        remote_only = {"number": 3, "name": "3", "monitor": {"name": "HDMI-A-1"}}
        local_extra = {"number": 9, "name": "9", "monitor": {"name": "DP-1"}}
        remote_extra = {"number": -1, "name": "chat", "monitor": {"name": "HDMI-A-1"}}
        workspaces = [remote, local, remote_only, local_extra, remote_extra,
                      {"number": 4, "name": "4"},
                      {"number": 10, "name": "10", "monitor": None}]
        primary = self.buttons(workspaces)
        secondary = self.buttons(workspaces, screen="HDMI-A-1")
        self.assertEqual(primary[1]["workspace"], local)
        self.assertIsNone(primary[2]["workspace"])
        self.assertIsNone(primary[3]["workspace"])
        self.assertEqual([b["workspace"] for b in primary if b["workspace"]], [local, local_extra])
        self.assertEqual([b["workspace"] for b in secondary if b["workspace"]],
                         [remote, remote_only, remote_extra])

    def test_duplicate_numbers_prefer_focused_then_active_then_first_and_keep_all_reachable(self):
        first = {"number": 2, "name": "2", "monitor": {"name": "DP-1"}}
        second = {"number": 2, "name": "2: web", "monitor": {"name": "DP-1"}}
        third = {"number": 2, "name": "2: code", "monitor": {"name": "DP-1"}}
        for flags, expected in [({}, first), ({"active": True}, second),
                                ({"focused": True}, second)]:
            with self.subTest(flags=flags):
                candidate = {**second, **flags}
                workspaces = [first, candidate, third]
                buttons = self.buttons(workspaces)
                self.assertEqual(buttons[1]["workspace"], candidate if flags else expected)
                represented = [b["workspace"] for b in buttons if b["workspace"]]
                self.assertCountEqual(represented, workspaces)
                self.assertEqual(len(represented), 3)
                self.assertEqual([b["label"] for b in buttons[5:]],
                                 [w["name"] for w in workspaces if w != buttons[1]["workspace"]])
        buttons = self.buttons([{**first, "active": True}, {**second, "focused": True}])
        self.assertTrue(buttons[1]["workspace"]["focused"])

    def test_invalid_counts_fall_back_to_five(self):
        for count in [None, False, True, 0, -1, 11, 1.5, "3", "", [], {}, 1000000000]:
            with self.subTest(count=count):
                buttons = self.buttons([], count)
                self.assertEqual([b["number"] for b in buttons], [1, 2, 3, 4, 5])

    def test_all_valid_counts_define_the_fixed_range(self):
        for count in range(1, 11):
            with self.subTest(count=count):
                self.assertEqual([b["number"] for b in self.buttons([], count)],
                                 list(range(1, count + 1)))
