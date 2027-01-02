"""Ventana «Instalar Windows»: sin preguntas, por pasos y con un Podman simulado."""

import io
import json
import re
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from tests.unit import profile_env  # noqa: F401 - throwaway profile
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

    def test_the_window_keeps_a_used_disk_of_an_unfinished_install(self):
        self.podman.objects["volume"] = self.podman.labels
        windows_vm.write_state(resources=CHOSEN, disk_used=True)
        self.assertEqual(windows_setup.status(self.podman)["state"], "new")
        self.assertTrue(windows_vm.resource_limits.call_args.kwargs["keep_disk"])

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
        self.assertEqual(self.podman.changes, ["stop", "rename", "run", "rm", "viewer"])
        self.assertNotIn(windows_vm.PREVIOUS_NAME, self.podman.objects)
        self.assertEqual(self.steps, ["check", "stop", "create", "open"])
        chosen = {"ram": 6, "cpu": 3, "disk": 64}
        self.assertIn(windows_vm.run_argv("es", chosen), self.podman.argvs)
        self.assertEqual(windows_vm.saved_resources(windows_vm.read_state()), chosen)
        self.assertLessEqual({"container", "volume", "secret"}, self.podman.objects.keys())

    def test_a_change_without_a_state_keeps_the_disk_of_the_container(self):
        previous = {"ram": 8, "cpu": 4, "disk": 80}
        chosen = {"ram": 6, "cpu": 3, "disk": 80}
        self.assertEqual(self.unattended(previous)[0], 0)
        # Con «run» fallido quedan anotados los anteriores; correcto, los nuevos.
        for step, code, saved in (("run", 125, previous), ("", 0, chosen)):
            with self.subTest(step=step):
                self.podman.objects["container"] = self.podman.labels
                windows_vm.state_path().unlink()
                self.podman.argvs.clear()
                self.podman.fail = step
                self.assertEqual(self.reconfigure(6, 3), code)
                self.assertIn(windows_vm.run_argv("es", chosen), self.podman.argvs)
                state = windows_vm.read_state()
                self.assertTrue(windows_vm.disk_in_use(state))
                self.assertEqual(windows_vm.saved_resources(state), saved)

    def test_nothing_is_shut_down_when_the_change_cannot_be_made(self):
        self.assertEqual(self.reconfigure(6, 3), 1)
        self.installed()
        self.assertEqual(self.reconfigure(99, 3), 1)
        self.assertEqual(self.podman.changes, [])
        self.podman.image = False
        self.podman.fail = "pull"
        self.assertEqual(self.reconfigure(6, 3), 125)
        self.assertEqual(self.podman.changes, ["pull"])

    def test_a_failed_change_keeps_the_previous_values_and_can_be_retried(self):
        self.installed()
        for step in ("stop", "rename", "run"):
            with self.subTest(step=step):
                self.podman.fail = step
                self.assertEqual(self.reconfigure(6, 3), 125)
                self.assertEqual(windows_vm.saved_resources(windows_vm.read_state()), CHOSEN)
        # «run» falló: vuelve el contenedor anterior y ya se puede repetir el cambio.
        self.podman.fail = ""
        self.assertEqual(self.unattended(CHOSEN)[0], 0)
        self.assertEqual(self.reconfigure(6, 3), 0)
        self.assertEqual(windows_vm.saved_resources(windows_vm.read_state()),
                         {"ram": 6, "cpu": 3, "disk": 64})

    def test_a_container_left_by_a_failed_run_is_removed(self):
        self.installed()
        podman = self.podman
        old = podman.objects["container"] = dict(podman.labels)

        def runner(argv, **kwargs):
            done = podman(argv, **kwargs)
            if argv == windows_vm.run_argv("es", {"ram": 6, "cpu": 3, "disk": 64}):
                podman.objects["container"] = podman.labels
                done.returncode = 125
            return done

        with patch("sys.stdout", new_callable=io.StringIO):
            self.assertEqual(windows_vm.reconfigure(6, 3, language="es", runner=runner,
                                                    report=self.steps.append), 125)
        # Se quita el que dejó «run» y vuelve el anterior con su nombre.
        self.assertIs(podman.objects["container"], old)
        self.assertNotIn(windows_vm.PREVIOUS_NAME, podman.objects)
        self.assertEqual(podman.changes, ["stop", "rename", "run", "rm", "rename"])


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

    def test_without_a_state_the_current_values_come_from_the_container(self):
        chosen = {"ram": 8, "cpu": 4, "disk": 80}
        self.assertEqual(self.unattended(chosen)[0], 0)
        windows_vm.state_path().unlink()
        current = windows_setup.status(self.podman)
        self.assertEqual({name: data["value"] for name, data in current["resources"].items()}, chosen)
        self.assertEqual(windows_vm.resource_limits.call_args.kwargs["saved"], chosen)
        self.assertIsNone(windows_vm.read_state())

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

    def test_the_password_travels_only_in_the_pipe_and_on_request(self):
        self.installed()
        self.podman.argvs.clear()
        code, lines = self.lines("password")
        self.assertEqual(code, 0)
        self.assertEqual(lines[0], {"user": windows_vm.USERNAME, "password": self.podman.password})
        self.assertIs(lines[-1]["done"], True)
        self.assertNotIn(self.podman.password, json.dumps(lines[1:]))
        self.assertNotIn(self.podman.password, repr(self.podman.argvs))
        self.assertEqual(self.podman.changes, [])

    def test_the_password_of_a_missing_or_foreign_secret_is_not_read(self):
        for objects in ({}, {"secret": {}}):
            with self.subTest(objects=objects):
                self.podman.objects, self.podman.argvs = objects, []
                code, lines = self.lines("password")
                self.assertEqual(code, 1)
                self.assertEqual(len(lines), 1)
                self.assertTrue(lines[0]["message"])
                self.assertFalse([argv for argv in self.podman.argvs if "--showsecret" in argv])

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

    def test_settings_open_directly_and_the_password_is_copied_through_stdin(self):
        source = (ROOT / "shell/core/WindowsSetupWindow.qml").read_text(encoding="utf-8")
        panel = (ROOT / "shell/modules/startmenu/Panel.qml").read_text(encoding="utf-8")
        self.assertIn('openWindowsSetup(entry.id === "windows-vm-settings");', panel)
        self.assertIn("setup.openOn(screen, settings);", panel)
        self.assertIn('command: ["/usr/bin/wl-copy", "--sensitive"]', source)
        self.assertIn('write(window.credentials?.password ?? "");', source)
        self.assertNotRegex(source, r"console\.")


if __name__ == "__main__":
    unittest.main()
