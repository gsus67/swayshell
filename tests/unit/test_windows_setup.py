"""Ventana «Instalar Windows»: sin preguntas, por pasos y con un Podman simulado."""

import io
import json
import re
import subprocess
import unittest
from unittest.mock import patch

from tests.unit.test_windows_vm import LIMITS, ROOT, FlowCase, windows_vm

import maintenance
import windows_setup

CHOSEN = {"ram": 8, "cpu": 4, "disk": 64}


class SetupCase(FlowCase):
    def setUp(self):
        super().setUp()
        for patcher in (patch.object(maintenance, "component_available", return_value=True),
                        patch.object(windows_setup.os, "geteuid", return_value=1000),
                        patch("builtins.input", side_effect=AssertionError("la ventana no pregunta"))):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.steps = []

    def unattended(self, resources):
        self.steps.clear()
        with patch("sys.stdout", new_callable=io.StringIO) as output:
            result = windows_vm.install(ensure=lambda: 0, language="es", runner=self.podman,
                                        setup=windows_vm.Unattended(resources, self.steps.append))
        return result, output.getvalue()

    def reconfigure(self, ram, cpu):
        self.steps.clear()
        with patch("sys.stdout", new_callable=io.StringIO):
            return windows_vm.reconfigure(ram, cpu, language="es", runner=self.podman,
                                          report=self.steps.append)

    def installed(self):
        self.assertEqual(self.unattended(CHOSEN)[0], 0)
        self.podman.changes.clear()


class UnattendedTests(SetupCase):
    def test_install_uses_the_chosen_values_without_questions_or_password(self):
        result, output = self.unattended(CHOSEN)
        self.assertEqual(result, 0)
        self.assertEqual(self.podman.changes, ["secret create", "volume create", "pull", "run", "viewer"])
        self.assertIn(windows_vm.run_argv("es", CHOSEN), self.podman.argvs)
        self.assertEqual(self.steps, ["check", "password", "disk", "download", "create", "open"])
        self.assertNotIn(self.podman.password, output)
        self.assertTrue(windows_vm.read_state()["complete"])

    def test_values_out_of_range_change_nothing(self):
        for name in CHOSEN:
            with self.subTest(name=name):
                self.assertEqual(self.unattended({**CHOSEN, name: LIMITS[name][2] + 1})[0], 1)
                self.assertEqual(self.podman.changes, [])
                self.assertIsNone(windows_vm.read_state())

    def test_open_starts_the_existing_machine_and_never_creates_one(self):
        self.assertEqual(self.unattended(None)[0], 1)
        self.assertEqual(self.podman.changes, [])
        self.installed()
        self.assertEqual(self.unattended(None)[0], 0)
        self.assertEqual(self.podman.changes, ["start", "viewer"])
        self.assertEqual(self.steps, ["check", "start", "open"])

    def test_new_memory_and_cores_recreate_only_the_container(self):
        self.installed()
        self.assertEqual(self.reconfigure(6, 3), 0)
        self.assertEqual(self.podman.changes, ["stop", "rm", "run", "viewer"])
        self.assertEqual(self.steps, ["check", "stop", "create", "open"])
        chosen = {"ram": 6, "cpu": 3, "disk": 64}
        self.assertIn(windows_vm.run_argv("es", chosen), self.podman.argvs)
        self.assertEqual(windows_vm.saved_resources(windows_vm.read_state()), chosen)
        self.assertLessEqual({"container", "volume", "secret"}, self.podman.objects.keys())

    def test_nothing_is_shut_down_when_the_change_cannot_be_made(self):
        self.assertEqual(self.reconfigure(6, 3), 1)
        self.installed()
        self.assertEqual(self.reconfigure(99, 3), 1)
        self.assertEqual(self.podman.changes, [])
        self.podman.image = False
        self.podman.fail = "pull"
        self.assertEqual(self.reconfigure(6, 3), 125)
        self.assertEqual(self.podman.changes, ["pull"])


class StatusTests(SetupCase):
    def test_new_then_installed_with_the_current_values(self):
        new = windows_setup.status(self.podman)
        self.assertEqual(new["state"], "new")
        self.assertEqual(new["resources"]["ram"]["value"], LIMITS["ram"][3])
        self.assertFalse(new["packages"])
        self.assertIn(windows_vm.IMAGE, new["notice"])
        self.installed()
        current = windows_setup.status(self.podman)
        self.assertEqual(current["state"], "installed")
        self.assertEqual({name: data["value"] for name, data in current["resources"].items()}, CHOSEN)
        self.assertEqual(self.podman.changes, [])

    def test_somebody_elses_objects_or_missing_kvm_block(self):
        self.podman.objects["volume"] = {}
        self.assertEqual(windows_setup.status(self.podman)["state"], "blocked")
        self.assertEqual(self.podman.changes, [])
        with patch.object(windows_vm, "reason", return_value="startmenu.windows_vm_kvm"):
            self.assertEqual(windows_setup.status(self.podman)["state"], "blocked")


class ProtocolTests(SetupCase):
    def lines(self, *arguments):
        channel = io.StringIO()
        code = windows_setup.main(["es", *arguments], channel, runner=self.podman)
        return code, [json.loads(line) for line in channel.getvalue().splitlines()]

    def test_each_step_and_the_result_are_json_lines_without_the_password(self):
        code, lines = self.lines("install", "8", "4", "64")
        self.assertEqual(code, 0)
        self.assertEqual(lines[0], {"step": "check"})
        self.assertIs(lines[-1]["done"], True)
        self.assertNotIn(self.podman.password, json.dumps(lines))

    def test_failures_end_with_a_message(self):
        self.podman.fail = "run"
        code, lines = self.lines("install", "8", "4", "64")
        self.assertEqual(code, 1)
        self.assertIs(lines[-1]["done"], False)
        self.assertTrue(lines[-1]["message"])
        self.assertIs(self.lines("install", "x", "4", "64")[1][-1]["done"], False)
        self.assertEqual(self.lines("remove")[0], 1)

    def test_packages_are_installed_with_polkit_instead_of_sudo(self):
        order = [maintenance.SUDO, "--", "/usr/bin/dnf5", "install"]
        calls = []

        def runner(argv, **kwargs):
            calls.append(argv)
            return subprocess.CompletedProcess(argv, 0)

        with patch.object(maintenance, "component_available", side_effect=[False, True]), \
                patch.object(maintenance, "component_command", return_value=order), \
                patch.object(maintenance, "available", return_value=True):
            self.assertEqual(windows_setup.install_packages(self.steps.append, runner), 0)
        self.assertEqual(calls, [[maintenance.PKEXEC, "/usr/bin/dnf5", "install"]])
        self.assertEqual(self.steps, ["packages"])


class WindowSourceTests(unittest.TestCase):
    def test_plain_text_only_and_no_remote_addresses(self):
        source = (ROOT / "shell/core/WindowsSetupWindow.qml").read_text(encoding="utf-8")
        # Todo el texto propio pasa por un único componente, que es texto sin formato.
        self.assertEqual(re.findall(r"\bText \{", source), ["Text {"])
        self.assertIn("component StatusText: Text {", source)
        self.assertIn("textFormat: Text.PlainText", source)
        self.assertNotRegex(source, r"https?:|RichText|StyledText|MarkdownText")


if __name__ == "__main__":
    unittest.main()
