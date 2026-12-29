"""Recursos elegidos al instalar y ventana propia de la máquina virtual de Windows."""

import io
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from typing import ClassVar
from unittest.mock import patch

from tests.unit.test_windows_vm import GIB, LIMITS, FakePodman, FlowCase, windows_vm

import windows_viewer


class ResourceLimitTests(unittest.TestCase):
    def limits(self, *, total=15.5, free=200.0, cores=8, **options):
        with tempfile.TemporaryDirectory() as directory:
            meminfo = Path(directory) / "meminfo"
            meminfo.write_text(f"MemTotal: {int(total * GIB) // 1024} kB\n")
            usage = type("Usage", (), {"free": int(free * GIB)})()
            with patch("shutil.disk_usage", return_value=usage):
                return windows_vm.resource_limits(meminfo=meminfo, storage=Path(directory), cores=cores,
                                                  **options)

    def test_the_maximums_leave_resources_to_the_host(self):
        self.assertEqual(self.limits(), {"ram": (15, 4, 13, 8), "cpu": (8, 2, 7, 4),
                                         "disk": (200, 64, 184, 64)})

    def test_a_small_machine_is_offered_the_windows_minimums(self):
        self.assertEqual(self.limits(total=6, free=50, cores=2),
                         {"ram": (6, 4, 4, 4), "cpu": (2, 2, 2, 2), "disk": (50, 64, 64, 64)})

    def test_a_large_disk_is_recommended_only_with_plenty_of_space(self):
        self.assertEqual(self.limits(free=255)["disk"][3], 64)
        self.assertEqual(self.limits(free=256)["disk"][3], 128)

    def test_unknown_resources_keep_the_defaults_as_maximum(self):
        with patch("shutil.disk_usage", side_effect=OSError), patch("os.cpu_count", return_value=None):
            self.assertEqual(windows_vm.resource_limits(meminfo=Path("/nonexistent"), storage=Path("/")),
                             {"ram": (None, 4, 4, 4), "cpu": (None, 2, 2, 2), "disk": (None, 64, 64, 64)})

    def test_saved_values_become_the_recommendation_when_they_still_fit(self):
        limits = self.limits(saved={"ram": 6, "cpu": 99, "disk": 100})
        self.assertEqual([limits[name][3] for name in ("ram", "cpu", "disk")], [6, 4, 100])

    def test_an_existing_windows_disk_cannot_shrink(self):
        self.assertEqual(self.limits(free=60, saved={"disk": 128}, keep_disk=True)["disk"], (60, 128, 128, 128))

    def test_a_single_core_machine_is_blocked(self):
        with patch("shutil.disk_usage", return_value=type("Usage", (), {"free": 200 * GIB})()), \
                patch("os.cpu_count", return_value=1):
            blockers, _ = windows_vm.preflight(meminfo=Path("/nonexistent"), storage=Path("/"), ports=())
        self.assertEqual(blockers, [("startmenu.windows_vm_cpu_low", {"total": 1, "needed": 2})])


class AskResourcesTests(unittest.TestCase):
    def ask(self, *answers, tty=True, language="es"):
        with patch("sys.stdin.isatty", return_value=tty), \
                patch.object(windows_vm, "discard_typed_input") as discard, \
                patch("builtins.input", side_effect=answers) as prompt, \
                patch("sys.stdout", new_callable=io.StringIO) as output, \
                windows_vm.using_language(language):
            chosen = windows_vm.ask_resources(LIMITS)
        self.questions = [call.args[0] for call in prompt.call_args_list]
        self.discarded = discard.call_count
        return chosen, output.getvalue()

    def test_enter_accepts_the_recommended_values(self):
        for language in windows_vm.LANGUAGES:
            with self.subTest(language=language):
                chosen, _ = self.ask("", "", "", language=language)
                self.assertEqual(chosen, {"ram": 4, "cpu": 2, "disk": 64})
                self.assertEqual(self.discarded, 3)
                for question, (have, low, high, default) in zip(self.questions, LIMITS.values(), strict=True):
                    for value in (str(have), str(low), str(high), f"[{default}]"):
                        self.assertIn(value, question)

    def test_values_outside_the_limits_are_asked_again(self):
        chosen, output = self.ask("3", "15", "mucho", "8", "1", "4", "63", "85", "80")
        self.assertEqual(chosen, {"ram": 8, "cpu": 4, "disk": 80})
        self.assertEqual(len(self.questions), 9)
        self.assertEqual(output.count("\n"), 7)  # La indicación y los seis rechazos.

    def test_closing_the_input_or_having_no_terminal_cancels(self):
        for error in (EOFError, KeyboardInterrupt):
            self.assertIsNone(self.ask(error)[0])
        self.assertIsNone(self.ask(tty=False)[0])
        self.assertEqual(self.questions, [])


class ChosenResourcesTests(FlowCase):
    CHOSEN: ClassVar[dict[str, int]] = {"ram": 8, "cpu": 4, "disk": 80}

    def environment(self):
        argv = next(argv for argv in reversed(self.podman.argvs) if "run" in argv)
        return [item for item in argv if item.startswith(("RAM_SIZE=", "CPU_CORES=", "DISK_SIZE="))]

    def create(self):
        result, output = self.install(resources=("8", "4", "80"))
        self.assertEqual(result, 0)
        return output

    def test_the_chosen_values_create_the_machine_and_are_remembered(self):
        output = self.create()
        self.assertEqual(self.prompts, 4)
        self.assertEqual(self.environment(), ["RAM_SIZE=8G", "CPU_CORES=4", "DISK_SIZE=80G"])
        self.assertIn("8 GB", output)
        self.assertEqual(windows_vm.read_state()["resources"], self.CHOSEN)

    def test_an_existing_machine_is_neither_asked_about_nor_recreated(self):
        self.create()
        self.podman.changes.clear()
        with patch.object(windows_vm, "resource_limits", side_effect=AssertionError("asked")):
            self.assertEqual(self.install()[0], 0)
        self.assertEqual((self.prompts, self.podman.changes), (0, ["start", "viewer"]))
        self.assertEqual(windows_vm.read_state()["resources"], self.CHOSEN)

    def test_repair_keeps_the_chosen_values(self):
        self.create()
        with patch("builtins.input", return_value="s"), patch("sys.stdout", new_callable=io.StringIO):
            self.assertEqual(windows_vm.repair(ensure=lambda: 0, language="es", runner=self.podman), 0)
        self.assertEqual(self.environment(), ["RAM_SIZE=8G", "CPU_CORES=4", "DISK_SIZE=80G"])
        self.assertEqual(windows_vm.read_state()["resources"], self.CHOSEN)

    def test_a_state_without_valid_values_uses_the_original_ones(self):
        for resources in (None, {"ram": "8; x", "cpu": True, "disk": 1}, [8]):
            with self.subTest(resources=resources):
                windows_vm.atomic_json(windows_vm.state_path(), {"resources": resources})
                self.assertEqual(windows_vm.saved_resources(windows_vm.read_state()), {})
        self.assertIn("RAM_SIZE=4G", windows_vm.run_argv("es", {}))

    def test_closing_a_question_creates_nothing(self):
        with patch("builtins.input", side_effect=EOFError), patch("sys.stdout", new_callable=io.StringIO):
            self.assertIsNone(windows_vm.install(ensure=lambda: 0, language="es", runner=self.podman))
        self.assertEqual(self.podman.changes, [])
        self.assertIsNone(windows_vm.read_state())


class OwnWindowTests(FlowCase):
    def test_install_opens_the_own_window_instead_of_the_browser(self):
        result, output = self.install()
        self.assertEqual(result, 0)
        self.assertEqual(self.podman.argvs[-1], windows_vm.window_argv(os.environ))
        self.assertEqual(self.podman.argvs[-1][-3:], ["/usr/bin/python3", "-IB",
                                                      str(windows_vm.VIEWER_SCRIPT)])
        self.assertTrue(windows_vm.VIEWER_SCRIPT.is_file())
        self.assertIn(windows_vm.VIEWER_URL, output)
        self.assertNotIn("/usr/bin/xdg-open", str(self.podman.argvs))

    def test_without_webkit_the_browser_is_still_offered(self):
        with patch.object(windows_vm, "viewer_ready", return_value=False):
            self.assertEqual(self.install()[0], 0)
        self.assertEqual(self.podman.argvs[-1], windows_vm.viewer_argv(os.environ))


class FakeRequest:
    def __init__(self, *, host="127.0.0.1", port=18006, proxy=False, retry=False):
        self.host, self.port, self.proxy, self.retry = host, port, proxy, retry
        self.credential, self.cancelled = None, False

    def get_host(self):
        return self.host

    def get_port(self):
        return self.port

    def is_for_proxy(self):
        return self.proxy

    def is_retry(self):
        return self.retry

    def authenticate(self, credential):
        self.credential = credential

    def cancel(self):
        self.cancelled = True


class ViewerWindowTests(unittest.TestCase):
    def setUp(self):
        self.podman = FakePodman()
        self.podman.objects = {"container": self.podman.labels, "secret": self.podman.labels}
        self.podman.password = "clave-secreta"  # noqa: S105 - clave falsa de prueba
        self.running = True

    def runner(self, argv, **kwargs):
        if argv == windows_vm.running_argv():
            return subprocess.CompletedProcess(argv, 0, stdout=f"{str(self.running).lower()}\n")
        return self.podman(argv, **kwargs)

    def authenticate(self, **options):
        request = FakeRequest(**options)
        self.assertTrue(windows_viewer.authenticate(request, lambda *pair: pair, self.runner))
        self.assertNotEqual(request.cancelled, request.credential is not None)
        return request.credential

    def test_the_stored_password_answers_the_local_viewer(self):
        self.assertEqual(self.authenticate(), ("swayshell", "clave-secreta"))

    def test_nobody_else_gets_the_password(self):
        for options in ({"host": "example.org"}, {"port": 80}, {"proxy": True}, {"retry": True}):
            with self.subTest(options=options):
                self.assertIsNone(self.authenticate(**options))
        # Con la máquina parada, quien escuche en el puerto no es el visor.
        self.running = False
        self.assertIsNone(self.authenticate())
        self.running, self.podman.objects["container"] = True, {}
        self.assertIsNone(self.authenticate())

    def test_only_the_local_viewer_can_be_navigated_to(self):
        for uri, allowed in (("http://127.0.0.1:18006/", True), ("http://127.0.0.1:18006/vnc.html?x=1", True),
                             ("about:blank", True), ("https://127.0.0.1:18006/", False),
                             ("http://127.0.0.1:18006@example.org/", False), ("http://127.0.0.1/", False),
                             ("file:///etc/passwd", False), ("http://[bad", False)):
            with self.subTest(uri=uri):
                self.assertIs(windows_viewer.allowed(uri), allowed)

    def test_the_window_loads_the_viewer_in_a_private_session(self):
        log = []

        class Widget:
            def __init__(self, **options):
                self.options, self.signals = options, {}
                log.append(self)

            def connect(self, name, handler):
                self.signals[name] = handler

            def set_child(self, child):
                self.child = child

            def load_uri(self, uri):
                self.uri = uri

            def present(self):
                self.shown = True

        class View(Widget):
            pass

        class Window(Widget):
            pass

        class Application(Widget):
            def get_active_window(self):
                return None

            def run(self, _arguments):
                self.signals["activate"](self)
                return 0

        webkit = SimpleNamespace(WebView=View, NetworkSession=SimpleNamespace(new_ephemeral=lambda: "ephemeral"))
        repository = SimpleNamespace(GLib=SimpleNamespace(), WebKit=webkit,
                                     Gtk=SimpleNamespace(Application=Application, ApplicationWindow=Window))
        gi = SimpleNamespace(require_version=lambda *_: None, repository=repository)
        with patch.dict(sys.modules, {"gi": gi, "gi.repository": repository}), \
                patch.object(windows_viewer, "configured_language", return_value="en"):
            self.assertEqual(windows_viewer.main(), 0)
        app, view, window = log
        self.assertEqual(app.options["application_id"], "org.swayshell.WindowsVm")
        self.assertEqual(view.options["network_session"], "ephemeral")
        self.assertEqual(view.uri, windows_vm.VIEWER_URL)
        self.assertEqual(sorted(view.signals), ["authenticate", "decide-policy", "load-failed"])
        self.assertIs(window.child, view)
        self.assertTrue(window.shown)


if __name__ == "__main__":
    unittest.main()
