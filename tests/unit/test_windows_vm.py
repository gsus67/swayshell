import io
import json
import os
import runpy
import socket
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from typing import ClassVar
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tests.unit import profile_env  # noqa: F401 - throwaway profile

sys.path.insert(0, str(ROOT / "lib"))
sys.path.insert(0, str(ROOT / "shell/modules/startmenu"))
import maintenance
import windows_vm

LABEL = "swayshell.component=windows-vm"
DIGEST = ("docker.io/dockurr/windows@sha256:"
          "16fd7c39a3e48bb946d29c59dc6015942e5b900a1fa5d7e5552053bfc48ee2ea")
GIB = 1024 ** 3
# (lo que tiene el equipo, mínimo, máximo, recomendado)
LIMITS = {"ram": (16, 4, 14, 4), "cpu": (8, 2, 7, 2), "disk": (100, 64, 84, 64)}


def every_argv():
    return [windows_vm.pull_argv(), windows_vm.run_argv("es"), windows_vm.run_argv("en"),
            windows_vm.start_argv(), windows_vm.stop_argv(), windows_vm.rm_argv(),
            windows_vm.rename_argv(windows_vm.NAME, windows_vm.PREVIOUS_NAME),
            windows_vm.volume_create_argv(), windows_vm.volume_rm_argv(),
            windows_vm.secret_create_argv(), windows_vm.secret_rm_argv(),
            windows_vm.secret_show_argv(), windows_vm.image_exists_argv(), windows_vm.viewer_argv({}),
            windows_vm.window_argv({}), windows_vm.running_argv(),
            windows_vm.rdp_argv("/usr/bin/xfreerdp3"), windows_vm.fix_root_argv(),
            windows_vm.reload_dns_argv()]


# Prefijo con el que run y start sobreviven al cierre del terminal flotante.
SCOPE = ["/usr/bin/systemd-run", "--user", "--scope", "--collect", "--quiet", "--"]
# El cliente de FreeRDP se lanza a través del programa que vigila su ventana.
WATCH = ["/usr/bin/python3", "-IB", str(windows_vm.VIEWER_SCRIPT), "rdp"]


class ArgvTests(unittest.TestCase):
    def test_run_argv_is_exact(self):
        self.assertEqual(windows_vm.run_argv("es"), [
            *SCOPE,
            "/usr/bin/podman", "run", "--detach",
            "--name", "swayshell-windows",
            "--label", LABEL,
            "--pull", "never",
            "--device", "/dev/kvm",
            "--publish", "127.0.0.1:18006:8006/tcp",
            "--publish", "127.0.0.1:13389:3389/tcp",
            "--volume", "swayshell-windows-data:/storage",
            "--secret", "swayshell-windows-password,type=env,target=PASSWORD",
            "--env", "NETWORK=user",
            "--env", "PROTECT=Y",
            "--env", "VERSION=11",
            "--env", "USERNAME=swayshell",
            "--env", "LANGUAGE=Spanish",
            "--env", "RAM_SIZE=4G",
            "--env", "CPU_CORES=2",
            "--env", "DISK_SIZE=64G",
            "--stop-timeout", "120",
            DIGEST,
        ])

    def test_windows_language_follows_the_interface(self):
        self.assertIn("LANGUAGE=English", windows_vm.run_argv("en"))
        self.assertIn("LANGUAGE=English", windows_vm.run_argv("xx"))

    def test_other_argv_are_exact(self):
        podman = "/usr/bin/podman"
        self.assertEqual(windows_vm.pull_argv(), [podman, "pull", DIGEST])
        self.assertEqual(windows_vm.start_argv(), [*SCOPE, podman, "start", "swayshell-windows"])
        self.assertEqual(windows_vm.stop_argv(),
                         [podman, "stop", "--time", "120", "swayshell-windows"])
        self.assertEqual(windows_vm.rm_argv(), [podman, "rm", "swayshell-windows"])
        self.assertEqual(windows_vm.volume_create_argv(),
                         [podman, "volume", "create", "--label", LABEL, "swayshell-windows-data"])
        self.assertEqual(windows_vm.volume_rm_argv(),
                         [podman, "volume", "rm", "swayshell-windows-data"])
        self.assertEqual(windows_vm.secret_create_argv(),
                         [podman, "secret", "create", "--label", LABEL, "swayshell-windows-password", "-"])
        self.assertEqual(windows_vm.secret_rm_argv(),
                         [podman, "secret", "rm", "swayshell-windows-password"])

    def test_every_publication_is_local_only(self):
        argv = windows_vm.run_argv("es")
        published = [argv[index + 1] for index, word in enumerate(argv) if word == "--publish"]
        self.assertEqual(len(published), 2)
        for value in published:
            self.assertTrue(value.startswith("127.0.0.1:"), value)
        for short in ("-p", "-P", "--publish-all"):
            self.assertNotIn(short, argv)

    def test_no_argv_contains_the_password_or_forbidden_options(self):
        forbidden = ("--privileged", "label=disable", "setsebool", "usermod", "enable-linger",
                     "sudo", "NET_ADMIN", "NET_RAW", "/dev/net/tun", "--cap-add", "PASSWORD=")
        for argv in every_argv():
            with self.subTest(argv=argv):
                joined = " ".join(argv)
                for word in forbidden:
                    self.assertNotIn(word, joined)


class ReasonTests(unittest.TestCase):
    def test_reason_reads_files_and_never_starts_a_process(self):
        with tempfile.TemporaryDirectory() as directory, \
                patch.object(subprocess, "Popen", side_effect=AssertionError("process")), \
                patch.object(os, "system", side_effect=AssertionError("process")):
            kvm = Path(directory) / "kvm"
            self.assertEqual(windows_vm.reason(machine="x86_64", kvm=kvm), "startmenu.windows_vm_kvm")
            kvm.touch()
            self.assertEqual(windows_vm.reason(machine="x86_64", kvm=kvm), "")
            self.assertEqual(windows_vm.reason(machine="aarch64", kvm=kvm), "startmenu.windows_vm_arch")

    def test_reason_requires_read_and_write_access(self):
        with patch.object(os, "access", return_value=False) as access:
            self.assertEqual(windows_vm.reason(machine="x86_64", kvm=Path("/dev/kvm")),
                             "startmenu.windows_vm_kvm")
        access.assert_called_once_with(Path("/dev/kvm"), os.R_OK | os.W_OK)


class PreflightTests(unittest.TestCase):
    def check(self, *, total=16, available=12, free=200, ports=(), **options):
        with tempfile.TemporaryDirectory() as directory:
            meminfo = Path(directory) / "meminfo"
            meminfo.write_text(f"MemTotal: {int(total * GIB) // 1024} kB\n"
                               f"MemAvailable: {int(available * GIB) // 1024} kB\n")
            usage = type("Usage", (), {"free": int(free * GIB)})()
            with patch("shutil.disk_usage", return_value=usage):
                return windows_vm.preflight(meminfo=meminfo, storage=Path(directory) / "absent/storage",
                                            ports=ports, **options)

    def keys(self, problems):
        return [key for key, _ in problems]

    def test_healthy_system_has_no_problems(self):
        self.assertEqual(self.check(), ([], []))

    def test_disk_blocks_below_40_and_warns_below_72_gib(self):
        for free, blocked, warned in ((39, True, False), (40, False, True),
                                      (71, False, True), (72, False, False)):
            with self.subTest(free=free):
                blockers, warnings = self.check(free=free)
                self.assertEqual("startmenu.windows_vm_disk_low" in self.keys(blockers), blocked)
                self.assertEqual("startmenu.windows_vm_disk_tight" in self.keys(warnings), warned)

    def test_little_free_space_only_warns_when_the_disk_is_kept(self):
        # Ese disco ocupa parte de lo que falta: bloquear dejaría sin salida a quien lo tiene.
        for free, warned in ((5, True), (39, True), (71, True), (72, False)):
            with self.subTest(free=free):
                blockers, warnings = self.check(free=free, keep_disk=True)
                self.assertEqual(blockers, [])
                self.assertEqual("startmenu.windows_vm_disk_tight" in self.keys(warnings), warned)

    def test_memory_blocks_small_machines_and_warns_when_busy(self):
        self.assertEqual(self.keys(self.check(total=4)[0]), ["startmenu.windows_vm_ram_low"])
        blockers, warnings = self.check(available=3)
        self.assertEqual(blockers, [])
        self.assertEqual(self.keys(warnings), ["startmenu.windows_vm_ram_tight"])

    def test_unreadable_memory_information_is_not_fatal(self):
        with patch("shutil.disk_usage", return_value=type("Usage", (), {"free": 200 * GIB})()):
            self.assertEqual(windows_vm.preflight(meminfo=Path("/nonexistent"), storage=Path("/"),
                                                  ports=()), ([], []))

    def test_busy_port_blocks(self):
        with socket.socket() as server:
            server.bind(("127.0.0.1", 0))
            server.listen()
            port = server.getsockname()[1]
            blockers, _ = self.check(ports=(port,))
        self.assertEqual(blockers, [("startmenu.windows_vm_port_busy", {"port": port})])

    def test_default_ports_match_the_publications(self):
        self.assertEqual(windows_vm.PORTS, (18006, 13389))

    def test_messages_exist_with_the_same_placeholders_in_both_catalogs(self):
        catalogs = {name: json.loads((ROOT / f"i18n/{name}.json").read_text()) for name in ("es", "en")}
        problems = [*(item for group in self.check(total=4, free=10) for item in group),
                    *(item for group in self.check(available=3, free=50) for item in group),
                    ("startmenu.windows_vm_port_busy", {"port": 1}),
                    ("startmenu.windows_vm_arch", {}), ("startmenu.windows_vm_kvm", {})]
        for key, params in problems:
            for name, messages in catalogs.items():
                with self.subTest(key=key, language=name):
                    self.assertIn(key, messages)
                    for param in params:
                        self.assertIn(f"{{{param}}}", messages[key])
                    self.assertEqual(messages[key].count("{"), len(params))


class StateTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        environment = patch.dict(os.environ, {"XDG_STATE_HOME": directory.name})
        environment.start()
        self.addCleanup(environment.stop)
        self.path = Path(directory.name) / "swayshell/windows-vm.json"

    def test_state_lives_in_the_private_state_directory(self):
        self.assertEqual(windows_vm.state_path(), self.path)
        self.assertIsNone(windows_vm.read_state())
        windows_vm.write_state()
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)
        # Sin un estado anterior, el tamaño queda anotado como desconocido.
        self.assertEqual(windows_vm.read_state(),
                         {"version": 1, "image": DIGEST, "resources": None})

    def test_a_damaged_state_still_means_there_is_something_to_remove(self):
        self.path.parent.mkdir(parents=True)
        for content in ("not json", "[1]", "x" * 70000):
            with self.subTest(content=content[:10]):
                self.path.write_text(content)
                self.assertEqual(windows_vm.read_state(), {})

    def test_a_symlinked_state_is_not_followed(self):
        self.path.parent.mkdir(parents=True)
        target = self.path.parent / "other.json"
        target.write_text('{"version": 1}')
        self.path.symlink_to(target)
        self.assertEqual(windows_vm.read_state(), {})


class OwnedTests(unittest.TestCase):
    def runner(self, payload, code=0, exists=0):
        self.calls = []

        def run(argv, **kwargs):
            self.calls.append(argv)
            status = exists if argv[2] == "exists" else code
            return subprocess.CompletedProcess(argv, status, stdout=json.dumps(payload), stderr="")

        return run

    def payload(self, kind, labels):
        if kind == "container":
            return [{"Config": {"Labels": labels}}]
        if kind == "secret":
            return [{"Spec": {"Labels": labels}}]
        return [{"Labels": labels}]

    def test_only_the_own_label_is_accepted(self):
        ours = {"swayshell.component": "windows-vm"}
        for kind, name in (("container", "swayshell-windows"), ("volume", "swayshell-windows-data"),
                           ("secret", "swayshell-windows-password")):
            for labels, expected in ((ours, True), ({}, False), (None, False),
                                     ({"swayshell.component": "other"}, False)):
                with self.subTest(kind=kind, labels=labels):
                    runner = self.runner(self.payload(kind, labels))
                    self.assertIs(windows_vm.owned(kind, runner=runner), expected)
                    self.assertEqual(self.calls, [["/usr/bin/podman", kind, "exists", name],
                                                  ["/usr/bin/podman", kind, "inspect", name]])

    def test_missing_objects_are_reported_as_absent(self):
        for kind, name in (("container", "swayshell-windows"), ("volume", "swayshell-windows-data"),
                           ("secret", "swayshell-windows-password")):
            with self.subTest(kind=kind):
                runner = self.runner([], exists=1)
                self.assertEqual(windows_vm.owned(kind, runner=runner), windows_vm.ABSENT)
                self.assertEqual(self.calls, [["/usr/bin/podman", kind, "exists", name]])

    def test_podman_failures_are_not_reported_as_absent(self):
        for codes in ({"exists": 125}, {"code": 125}, {"code": 1}):
            with self.subTest(codes=codes):
                self.assertIsNone(windows_vm.owned(runner=self.runner([], **codes)))
        for error in (FileNotFoundError("podman"), subprocess.TimeoutExpired("podman", 30)):
            with self.subTest(error=type(error).__name__), \
                    patch.object(subprocess, "run", side_effect=error):
                self.assertIsNone(windows_vm.owned())

    def test_unexpected_output_is_rejected(self):
        for payload in ({}, [], [None], [{"Config": None}], "text"):
            with self.subTest(payload=payload):
                self.assertIs(windows_vm.owned(runner=self.runner(payload)), False)


class RdpReadyTests(unittest.TestCase):
    def serve(self, reply):
        server = socket.socket()
        self.addCleanup(server.close)
        server.bind(("127.0.0.1", 0))
        server.listen()
        server.settimeout(5)  # the thread must not outlive a probe that never connects
        received = []

        def answer():
            try:
                connection, _ = server.accept()
                with connection:
                    connection.settimeout(5)
                    received.append(connection.recv(64))
                    if reply:
                        connection.sendall(reply)
            except OSError:
                return  # nobody connected, or the probe hung up: `received` tells the test

        thread = threading.Thread(target=answer, daemon=True)
        thread.start()
        ready = windows_vm.rdp_ready(port=server.getsockname()[1], timeout=2)
        thread.join(11)  # longer than the accept and the read together
        self.assertFalse(thread.is_alive(), "The fake RDP server is still waiting")
        return ready, received

    def test_a_tpkt_answer_means_ready(self):
        ready, received = self.serve(bytes.fromhex("030000130ed000001234000200080002000000"))
        self.assertTrue(ready)
        self.assertEqual(received, [bytes.fromhex("030000130ee000000000000100080003000000")])

    def test_accepting_without_answering_is_not_ready(self):
        self.assertFalse(self.serve(b"")[0])

    def test_another_protocol_is_not_ready(self):
        self.assertFalse(self.serve(b"HTTP/1.1 400 Bad Request\r\n")[0])

    def test_closed_port_is_not_ready(self):
        with socket.socket() as unused:
            unused.bind(("127.0.0.1", 0))
            port = unused.getsockname()[1]
        self.assertFalse(windows_vm.rdp_ready(port=port, timeout=1))


class FakePodman:
    """Recuerda lo creado y apunta cada orden que cambia algo."""

    def __init__(self):
        self.objects = {}
        self.password = None
        self.image = False
        self.changes = []
        self.argvs = []
        self.env = []
        self.fail = ""
        self.running = False
        self.labels = {"swayshell.component": "windows-vm"}

    def __call__(self, argv, **kwargs):
        self.argvs.append(argv)
        code, stdout = 0, ""
        if argv[:len(SCOPE)] == SCOPE:
            argv = argv[len(SCOPE):]
        kind, action = argv[1], argv[2]

        def key(name):  # El contenedor apartado se guarda con su nombre.
            return "container" if name == windows_vm.NAME else name

        if argv == windows_vm.running_argv():
            stdout = "true\n" if self.running else "false\n"
        elif argv[0] != windows_vm.PODMAN:
            self.changes.append("viewer")
        elif kind == "exec":
            code = 125 if self.fail == "exec" else 0  # No crea ni borra nada.
        elif kind == "rename":
            self.changes.append("rename")
            if self.fail == "rename" or key(argv[3]) in self.objects or key(action) not in self.objects:
                code = 125
            else:
                self.objects[key(argv[3])] = self.objects.pop(key(action))
        elif "rm" in (kind, action):
            # «podman rm NOMBRE» es del contenedor; el resto, «podman TIPO rm».
            step = "rm" if kind == "rm" else f"{kind} rm"
            self.changes.append(step)
            if step == self.fail:
                code = 125
            elif kind == "image":
                self.image = False
            else:
                self.objects.pop(key(argv[-1]) if kind == "rm" else kind, None)
        elif action == "exists":
            name = key(argv[-1]) if kind == "container" else kind
            found = self.image if kind == "image" else name in self.objects
            code = 0 if found else 1
        elif action == "inspect" and "--showsecret" in argv:
            stdout = f"{self.password}\n"
        elif action == "inspect":
            data = {"Labels": self.objects[key(argv[-1]) if kind == "container" else kind]}
            if kind == "container":
                data["Env"] = self.env
            stdout = json.dumps([{"Config": data} if kind == "container" else
                                 {"Spec": data} if kind == "secret" else data])
        else:
            step = f"{kind} {action}" if action == "create" else kind
            self.changes.append(step)
            if step == self.fail:
                code = 125
            elif step == "secret create":
                self.password = kwargs["input"]
                self.objects["secret"] = self.labels
            elif step == "volume create":
                self.objects["volume"] = self.labels
            elif step == "pull":
                self.image = True
            elif step == "run":
                self.objects["container"] = self.labels
                self.env = [argv[index + 1] for index, word in enumerate(argv) if word == "--env"]
        return subprocess.CompletedProcess(argv, code, stdout=stdout, stderr="")


class FlowCase(unittest.TestCase):
    """Entorno aislado para crear, abrir y detener con un Podman simulado."""

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        data = Path(directory.name) / "data"
        self.desktop = data / "applications/swayshell-windows-vm.desktop"
        for patcher in (patch.dict(os.environ, {"XDG_STATE_HOME": directory.name,
                                                "XDG_DATA_HOME": str(data)}),
                        patch.object(windows_vm, "reason", return_value=""),
                        patch.object(windows_vm, "preflight", return_value=([], [])),
                        patch.object(windows_vm, "resource_limits", return_value=LIMITS),
                        patch.object(windows_vm, "viewer_ready", return_value=True),
                        patch.object(windows_vm, "podman_installed", return_value=True),
                        patch("sys.stdin.isatty", return_value=True)):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.podman = FakePodman()

    def install(self, answer="s", ensure=lambda: 0, language="es", resources=()):
        """resources: respuestas a memoria, núcleos y disco; sin ellas, Enter."""
        typed = iter(resources or ("", "", ""))

        def reply(question):
            return answer if "[S/n]" in question or "[Y/n]" in question else next(typed)

        with patch("builtins.input", side_effect=reply) as prompt, \
                patch("sys.stdout", new_callable=io.StringIO) as output:
            result = windows_vm.install(ensure=ensure, language=language, runner=self.podman)
        self.prompts = prompt.call_count
        return result, output.getvalue()


class FlowTests(FlowCase):
    CREATE: ClassVar[list[str]] = ["secret create", "volume create", "pull", "run", "viewer"]

    def stop(self):
        with patch("sys.stdout", new_callable=io.StringIO):
            return windows_vm.stop(runner=self.podman)

    def test_cancelling_creates_nothing(self):
        result, output = self.install("n")
        self.assertIsNone(result)
        self.assertIn(DIGEST, output)
        self.assertEqual(self.podman.changes, [])
        self.assertIsNone(windows_vm.read_state())

    def test_install_shows_the_password_once_and_never_in_an_argv(self):
        result, output = self.install()
        self.assertEqual(result, 0)
        self.assertEqual(self.podman.changes, self.CREATE)
        self.assertGreaterEqual(len(self.podman.password), 20)
        self.assertEqual(output.count(self.podman.password), 1)
        self.assertNotIn(self.podman.password, str(self.podman.argvs))
        self.assertNotIn(self.podman.password, windows_vm.state_path().read_text())
        self.assertTrue(windows_vm.read_state()["complete"])

        self.podman.changes.clear()
        result, output = self.install()
        self.assertEqual((result, self.prompts), (0, 0))
        self.assertEqual(self.podman.changes, ["start", "viewer"])
        self.assertNotIn(self.podman.password, output)

    def test_run_and_start_live_in_their_own_scope(self):
        self.assertEqual(self.install()[0], 0)
        self.assertEqual(self.install()[0], 0)
        for action in ("run", "start"):
            with self.subTest(action=action):
                argv = next(argv for argv in self.podman.argvs if action in argv)
                self.assertEqual(argv[:len(SCOPE) + 2], [*SCOPE, "/usr/bin/podman", action])
                self.assertNotIn(self.podman.password, str(argv))

    def test_a_failed_step_leaves_state_and_repeating_continues(self):
        for index, step in enumerate(self.CREATE[:-1]):
            with self.subTest(step=step):
                self.podman = FakePodman()
                windows_vm.state_path().unlink(missing_ok=True)
                self.podman.fail = step
                result, output = self.install()
                self.assertEqual(result, 125)
                self.assertNotIn("viewer", self.podman.changes)
                self.assertNotIn("complete", windows_vm.read_state())
                if self.podman.password:
                    self.assertNotIn(self.podman.password, output)

                self.podman.fail = ""
                self.podman.changes.clear()
                result, output = self.install()
                self.assertEqual(result, 0)
                self.assertEqual(self.podman.changes, self.CREATE[index:])
                self.assertEqual(output.count(self.podman.password), 1)

    def test_failed_retries_keep_the_existing_disk(self):
        self.assertEqual(self.install()[0], 0)
        del self.podman.objects["container"]
        self.podman.fail = "run"
        for attempt in (1, 2, 3):
            with self.subTest(attempt=attempt):
                self.assertEqual(self.install()[0], 125)
                self.assertTrue(windows_vm.resource_limits.call_args.kwargs["keep_disk"])
                self.assertTrue(windows_vm.read_state().get("complete"))

    def test_a_failed_retry_keeps_the_previous_resources(self):
        self.assertEqual(self.install()[0], 0)
        saved = windows_vm.read_state()["resources"]
        for step in ("pull", "run"):
            with self.subTest(step=step):
                self.podman.objects.pop("container", None)
                self.podman.image = False
                self.podman.fail = step
                self.assertEqual(self.install(resources=("", "", "80"))[0], 125)
                self.assertEqual(windows_vm.read_state()["resources"], saved)
        self.podman.fail = ""
        self.assertEqual(self.install(resources=("", "", "80"))[0], 0)
        self.assertEqual(windows_vm.read_state()["resources"], {**saved, "disk": 80})

    def test_a_failed_retry_removes_the_container_with_the_new_resources(self):
        self.assertEqual(self.install()[0], 0)
        del self.podman.objects["container"]
        podman = self.podman

        def run_creates_and_fails(argv, **kwargs):
            result = podman(argv, **kwargs)
            if "run" in argv:
                podman.objects["container"] = podman.labels
                result.returncode = 125
            return result

        self.podman = run_creates_and_fails
        self.assertEqual(self.install(resources=("", "", "80"))[0], 125)
        self.assertNotIn("container", podman.objects)

    def test_dying_after_the_run_does_not_forget_the_grown_disk(self):
        self.assertEqual(self.install()[0], 0)
        del self.podman.objects["container"]
        podman = self.podman

        def run_succeeds_and_dies(argv, **kwargs):
            result = podman(argv, **kwargs)
            if "run" in argv:
                raise KeyboardInterrupt
            return result

        self.podman = run_succeeds_and_dies
        with self.assertRaises(KeyboardInterrupt):
            self.install(resources=("8", "", "80"))
        saved = windows_vm.saved_resources(windows_vm.read_state())
        # El contenedor puede existir ya con lo elegido y el disco, medir 80.
        self.assertEqual(saved, {"ram": 8, "cpu": 2, "disk": 80})

    def test_a_failed_password_display_still_remembers_the_disk(self):
        for left_by_run in (False, True):
            with self.subTest(left_by_run=left_by_run):
                self.podman = FakePodman()
                windows_vm.state_path().unlink(missing_ok=True)
                podman = self.podman

                def run(argv, *, podman=podman, left_by_run=left_by_run, **kwargs):
                    result = podman(argv, **kwargs)
                    if left_by_run and "run" in argv:
                        result.returncode = 125  # creado, pero «run» falla
                    if "--showsecret" in argv:
                        result.returncode = 125
                    return result

                self.podman = run
                if left_by_run:
                    self.assertEqual(self.install()[0], 125)
                self.assertEqual(self.install()[0], 125)
                self.assertNotIn("complete", windows_vm.read_state())
                del podman.objects["container"]
                self.install()
                self.assertTrue(windows_vm.resource_limits.call_args.kwargs["keep_disk"])

    def test_a_new_secret_for_an_existing_disk_is_shown_even_if_a_later_step_fails(self):
        self.assertEqual(self.install()[0], 0)
        del self.podman.objects["container"], self.podman.objects["secret"]
        self.podman.fail = "run"
        result, output = self.install()
        self.assertEqual(result, 125)
        self.assertEqual(output.count(self.podman.password), 1)

    def test_nothing_is_created_when_a_check_fails(self):
        for kind in ("container", "volume", "secret"):
            with self.subTest(foreign=kind):
                self.podman = FakePodman()
                self.podman.objects[kind] = {}
                self.assertEqual(self.install()[0], 1)
                self.assertEqual((self.podman.changes, self.prompts), ([], 0))
        self.podman = FakePodman()
        blocked = ([("startmenu.windows_vm_port_busy", {"port": 1})], [])
        with patch.object(windows_vm, "preflight", return_value=blocked):
            self.assertEqual(self.install()[0], 1)
        self.assertIsNone(self.install(ensure=lambda: None)[0])
        with patch.object(windows_vm, "reason", return_value="startmenu.windows_vm_kvm"):
            self.assertEqual(self.install(ensure=lambda: self.fail("packages"))[0], 1)
        self.assertEqual(self.podman.changes, [])
        self.assertIsNone(windows_vm.read_state())

    def test_stop_only_touches_the_own_container(self):
        self.assertEqual(self.stop(), 0)
        self.assertEqual(self.podman.changes, [])
        self.podman.objects["container"] = {}
        self.assertEqual(self.stop(), 1)
        self.assertEqual(self.podman.changes, [])
        self.podman.objects["container"] = self.podman.labels
        self.assertEqual(self.stop(), 0)
        self.assertEqual(self.podman.argvs[-1], windows_vm.stop_argv())

    def test_the_viewer_outlives_the_terminal(self):
        argv = windows_vm.viewer_argv({"WAYLAND_DISPLAY": "wayland-1", "SECRET_TOKEN": "x"})
        self.assertEqual(argv, [
            "/usr/bin/systemd-run", "--user", "--collect", "--expand-environment=no",
            "-p", "Type=exec", "-p", "ExitType=cgroup", "--setenv=WAYLAND_DISPLAY=wayland-1",
            "--", "/usr/bin/xdg-open", "http://127.0.0.1:18006/",
        ])


class ImagePermissionTests(FlowCase):
    """Con una máscara restrictiva (0077), lo que crea Podman no debe heredarla.

    Con esa máscara la raíz de la imagen quedaba 0500 y dnsmasq, como «nobody»,
    respondía REFUSED a cualquier nombre.
    """

    def setUp(self):
        super().setUp()
        self.addCleanup(os.umask, os.umask(0o077))
        self.fake = self.podman
        self.masks = []
        self.podman = self.recording

    def recording(self, argv, **kwargs):
        mask = os.umask(0)
        os.umask(mask)
        words = argv[len(SCOPE):] if argv[:len(SCOPE)] == SCOPE else argv
        self.masks.append((words[1], words[2], mask))
        return self.fake(argv, **kwargs)

    def boots(self):
        return [verb for verb, _, _ in self.masks if verb in ("run", "start", "exec")]

    def call(self, function, *args, **kwargs):
        self.masks.clear()
        with patch.object(windows_vm, "confirm", return_value=True), \
                patch("sys.stdout", new_callable=io.StringIO):
            return function(*args, language="es", runner=self.podman, **kwargs)

    def open(self):
        self.masks.clear()
        with patch.object(windows_vm, "rdp_ready", return_value=False), \
                patch.object(windows_vm, "rdp_client", return_value="/usr/bin/xfreerdp3"), \
                patch.object(windows_vm, "RDP_WAIT_SECONDS", 0), \
                patch("sys.stdout", new_callable=io.StringIO):
            return windows_vm.open_vm(runner=self.podman)

    def assert_masks(self, *created):
        """Solo la descarga y las creaciones usan 022; secretos y lo demás, 077."""
        opened = []
        for verb, action, mask in self.masks:
            creates = verb in ("pull", "run") or (verb, action) == ("volume", "create")
            self.assertEqual(mask, 0o022 if creates else 0o077, (verb, action))
            if creates:
                opened.append(verb)
        self.assertEqual(opened, list(created))
        self.assertEqual(os.umask(0o077), 0o077)

    def test_the_repair_argv_is_exact(self):
        self.assertEqual(windows_vm.fix_root_argv(),
                         ["/usr/bin/podman", "exec", "swayshell-windows", "chmod", "555", "/"])
        self.assertEqual(windows_vm.reload_dns_argv(),
                         ["/usr/bin/podman", "exec", "swayshell-windows",
                          "dd", "if=/dev/null", "of=/etc/resolv.dnsmasq",
                          "conv=nocreat,notrunc", "status=none"])

    def test_the_reload_command_neither_creates_nor_truncates(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "resolv.dnsmasq"
            argv = [f"of={path}" if arg == "of=/etc/resolv.dnsmasq" else arg
                    for arg in windows_vm.reload_dns_argv()[3:]]
            self.assertIn(f"of={path}", argv)
            missing = subprocess.run(  # noqa: S603 - fixed dd arguments, private temporary file
                argv, check=False, capture_output=True, timeout=30)
            self.assertEqual(missing.returncode, 1)
            self.assertFalse(path.exists())
            path.write_bytes(b"nameserver 192.0.2.1\n")
            present = subprocess.run(  # noqa: S603 - fixed dd arguments, private temporary file
                argv, check=False, capture_output=True, timeout=30)
            self.assertEqual(present.returncode, 0)
            self.assertEqual(path.read_bytes(), b"nameserver 192.0.2.1\n")

    def test_install_downloads_and_creates_with_a_readable_mask(self):
        self.assertEqual(self.install()[0], 0)
        self.assert_masks("volume", "pull", "run")
        self.assertIn(("secret", "create", 0o077), self.masks)

    def test_reconfigure_and_repair_download_and_create_with_a_readable_mask(self):
        self.assertEqual(self.install()[0], 0)
        for function, args, extra in ((windows_vm.reconfigure, (8, 2), {}),
                                      (windows_vm.repair, (), {"ensure": lambda: 0})):
            with self.subTest(function=function.__name__):
                self.fake.image = False
                self.assertEqual(self.call(function, *args, **extra), 0)
                self.assert_masks("pull", "run")
                self.assertEqual(self.boots(), ["run", "exec", "exec"])

    def test_a_failed_download_restores_the_mask(self):
        def fail(argv, **kwargs):
            if argv == windows_vm.pull_argv():
                raise KeyboardInterrupt
            return self.recording(argv, **kwargs)

        self.podman = fail
        with self.assertRaises(KeyboardInterrupt):
            self.install()
        self.assertEqual(os.umask(0o077), 0o077)

    def test_every_boot_repairs_the_root_directory(self):
        self.assertEqual(self.install()[0], 0)
        self.assertEqual(self.boots(), ["run", "exec", "exec"])
        self.masks.clear()
        self.assertEqual(self.install()[0], 0)
        self.assertEqual(self.boots(), ["start", "exec", "exec"])
        self.assertEqual(self.open(), 0)
        self.assertEqual(self.boots(), ["start", "exec", "exec"])

    def test_a_machine_already_running_makes_the_name_server_read_again(self):
        self.assertEqual(self.install()[0], 0)
        self.fake.argvs.clear()
        # Con el contenedor encendido, «start» termina bien sin reiniciar dnsmasq.
        self.assertEqual(self.open(), 0)
        start = self.fake.argvs.index(windows_vm.start_argv())
        self.assertEqual(self.fake.argvs[start + 1:start + 3],
                         [windows_vm.fix_root_argv(), windows_vm.reload_dns_argv()])

    def test_a_failed_boot_is_not_repaired(self):
        self.fake.fail = "run"
        self.assertEqual(self.install()[0], 125)
        self.assertNotIn(windows_vm.fix_root_argv(), self.fake.argvs)
        self.assertNotIn(windows_vm.reload_dns_argv(), self.fake.argvs)

    def test_a_failed_repair_does_not_stop_windows_from_starting(self):
        self.fake.fail = "exec"
        self.assertEqual(self.install()[0], 0)
        self.assertEqual(self.open(), 0)
        self.assertIn("viewer", self.fake.changes)
        for failing in (windows_vm.fix_root_argv(), windows_vm.reload_dns_argv()):
            for error in (OSError(), subprocess.TimeoutExpired("podman", 30)):
                with self.subTest(command=failing[3], error=type(error).__name__):
                    def broken(argv, *, failing=failing, error=error, **kwargs):
                        if argv == failing:
                            raise error
                        return self.fake(argv, **kwargs)

                    self.podman = broken
                    self.assertEqual(self.open(), 0)


class FakeClient:
    """Cliente de escritorio remoto que apunta lo que recibe por la entrada estándar."""

    def __init__(self, code=None):
        self.code = code  # None: sigue abierto pasado el margen.
        self.argv = None
        self.kwargs = {}
        self.options = ""

    def __call__(self, argv, **kwargs):
        self.argv, self.kwargs = argv, kwargs
        client = self

        class Input(io.StringIO):
            def close(self):
                if not self.closed:
                    client.options = self.getvalue()
                super().close()

        self.stdin = Input()
        return self

    def wait(self, timeout):
        if self.code is None:
            raise subprocess.TimeoutExpired(self.argv, timeout)
        return self.code


class OpenTests(FlowCase):
    CLIENT = "/usr/bin/xfreerdp3"

    def setUp(self):
        super().setUp()
        self.assertEqual(self.install()[0], 0)
        self.podman.changes.clear()
        self.podman.argvs.clear()
        self.client = FakeClient()

    def open(self, *, ready=True):
        with patch.object(windows_vm, "rdp_ready", return_value=ready), \
                patch.object(windows_vm, "rdp_client", return_value=self.CLIENT), \
                patch.object(windows_vm, "RDP_WAIT_SECONDS", 0), \
                patch("sys.stdout", new_callable=io.StringIO) as output:
            result = windows_vm.open_vm(runner=self.podman, popen=self.client)
        return result, output.getvalue()

    def test_open_starts_the_vm_and_sends_every_option_through_stdin(self):
        result, output = self.open()
        self.assertEqual(result, 0)
        self.assertEqual(self.podman.changes, ["start"])
        self.assertIn(windows_vm.start_argv(), self.podman.argvs)
        self.assertEqual(self.client.argv, [*SCOPE, *WATCH, self.CLIENT])
        self.assertTrue(self.client.kwargs["start_new_session"])
        self.assertEqual(self.client.options.splitlines(), [
            "/v:127.0.0.1:13389", "/u:swayshell", f"/p:{self.podman.password}", "/cert:tofu",
            "+clipboard", "/dynamic-resolution", "/wm-class:swayshell-windows-vm",
        ])
        self.assertNotIn(self.podman.password, str([self.client.argv, self.podman.argvs]))
        self.assertNotIn(self.podman.password, output)

    def test_sway_tiles_the_window_of_either_client(self):
        self.open()
        name = next(line.partition(":")[2] for line in self.client.options.splitlines()
                    if line.startswith("/wm-class:"))
        sway = runpy.run_path(str(ROOT / "scripts/sway-autostart.py"))
        block = sway["with_block"](b"", Path("keys"), [], [], bindings=[])
        # app_id en Wayland (sdl-freerdp) y class en XWayland (xfreerdp).
        for criterion in ("app_id", "class"):
            with self.subTest(criterion=criterion):
                rule = f'for_window [{criterion}="^{name}$"] floating disable'.encode()
                self.assertIn(rule, sway["WINDOW_RULES"])
                self.assertIn(rule + b"\n", block)

    def test_opening_updates_an_older_launcher_and_installs_its_icon(self):
        icon = windows_vm.icon_path()
        icon.unlink()
        self.desktop.write_bytes(windows_vm.DESKTOP_MARKER + b"Icon=computer\n")
        self.assertEqual(self.open()[0], 0)
        self.assertIn(b"Icon=swayshell-windows-vm\n", self.desktop.read_bytes())
        self.assertEqual(icon.read_bytes(), windows_vm.ICON_SOURCE.read_bytes())

    def test_without_rdp_it_opens_the_viewer_and_notifies(self):
        result, output = self.open(ready=False)
        self.assertEqual(result, 0)
        self.assertIsNone(self.client.argv)
        self.assertEqual(self.podman.changes, ["start", "viewer", "viewer"])
        self.assertEqual(self.podman.argvs[-2][0], "/usr/bin/notify-send")
        self.assertIn(windows_vm.VIEWER_URL, self.podman.argvs[-2][-1])
        self.assertIn(windows_vm.VIEWER_URL, output)
        self.assertNotIn(windows_vm.secret_show_argv(), self.podman.argvs)

    def test_a_client_that_fails_at_once_falls_back_to_the_viewer(self):
        self.client = FakeClient(code=131)
        self.assertEqual(self.open()[0], 0)
        self.assertEqual(self.podman.argvs[-1], windows_vm.window_argv(os.environ))

    def test_closing_the_window_at_once_does_not_open_the_viewer(self):
        for code in (0, 11, 145):
            with self.subTest(code=code):
                self.client = FakeClient(code=code)
                self.podman.argvs.clear()
                self.assertEqual(self.open()[0], 0)
                self.assertNotIn(windows_vm.window_argv(os.environ), self.podman.argvs)

    def test_open_touches_nothing_without_an_own_container(self):
        for objects in ({}, {"container": {}}):
            with self.subTest(objects=objects):
                self.podman.objects = objects
                self.assertEqual(self.open()[0], 1)
                self.assertEqual(self.podman.changes, [])
                self.assertIsNone(self.client.argv)

    def test_a_second_window_does_nothing(self):
        with patch("sys.stdout", new_callable=io.StringIO), windows_vm._exclusive() as free:
            self.assertTrue(free)
            self.assertEqual(self.open()[0], 1)
            self.assertEqual(self.install()[0], 1)
        self.assertEqual(self.podman.argvs, [])

    def test_install_writes_the_launcher(self):
        content = self.desktop.read_bytes()
        self.assertTrue(content.startswith(b"[Desktop Entry]\nX-Swayshell-WindowsVm=true\n"))
        self.assertIn(b"Icon=swayshell-windows-vm\n", content)
        self.assertIn(b"StartupWMClass=org.swayshell.WindowsVm\n", content)
        self.assertIn(b'windows_vm.py" open\n', content)
        self.assertNotIn(self.podman.password.encode(), content)

    def test_install_puts_the_icon_in_the_user_theme(self):
        icon = self.desktop.parents[1] / "icons/hicolor/scalable/apps/swayshell-windows-vm.svg"
        content = icon.read_bytes()
        self.assertTrue(content.startswith(windows_vm.ICON_MARKER))
        self.assertEqual(content, windows_vm.ICON_SOURCE.read_bytes())

    def test_a_foreign_icon_is_left_alone(self):
        icon = windows_vm.icon_path()
        icon.write_bytes(b"<svg/>\n")
        self.assertEqual(self.install()[0], 0)
        self.assertEqual(icon.read_bytes(), b"<svg/>\n")
        self.assertTrue(self.desktop.exists())

    def test_a_foreign_launcher_is_left_alone(self):
        foreign = b"[Desktop Entry]\nName=Other\n"
        self.desktop.write_bytes(foreign)
        result, output = self.install()
        self.assertEqual(result, 0)
        self.assertEqual(self.desktop.read_bytes(), foreign)
        self.assertIn(str(self.desktop), output)


class InstallingCase(FlowCase):
    """Máquina en marcha sin «ready»: Windows puede estar instalándose."""

    def setUp(self):
        super().setUp()
        self.assertEqual(self.install()[0], 0)
        self.podman.changes.clear()
        self.podman.running = True

    def act(self, name, *, rdp=False, answer=""):
        calls = {"apply": lambda: windows_vm.reconfigure(6, 3, language="es", runner=self.podman),
                 "stop": lambda: windows_vm.stop(runner=self.podman),
                 "repair": lambda: windows_vm.repair(ensure=lambda: 0, language="es",
                                                     runner=self.podman)}
        with patch.object(windows_vm, "rdp_ready", return_value=rdp), \
                patch("builtins.input", return_value=answer) as prompt, \
                patch("sys.stdout", new_callable=io.StringIO) as output, \
                windows_vm.using_language("es"):
            result = calls[name]()
        self.questions = [call.args[0] for call in prompt.call_args_list]
        return result, output.getvalue()


class InstallingTests(InstallingCase):
    def test_apply_is_refused_while_windows_installs(self):
        result, output = self.act("apply", answer="s")
        self.assertEqual((result, self.podman.changes, self.questions), (1, [], []))
        self.assertIn("instalándose", output)
        self.assertNotIn("ready", windows_vm.read_state())

    def test_stop_and_repair_need_an_explicit_yes_while_windows_installs(self):
        for name in ("stop", "repair"):
            for answer in ("", "n"):
                with self.subTest(name=name, answer=answer):
                    self.assertIsNone(self.act(name, answer=answer)[0])
                    self.assertEqual(self.podman.changes, [])
                    self.assertEqual(len(self.questions), 1)
                    self.assertIn("instalándose", self.questions[0])
                    self.assertIn("[s/N]", self.questions[0])
        self.assertEqual(self.act("stop", answer="s")[0], 0)
        self.assertEqual(self.podman.changes, ["stop"])
        self.podman.changes.clear()
        self.assertEqual(self.act("repair", answer="s")[0], 0)
        self.assertEqual(self.podman.changes, ["stop", "rename", "run", "rm"])

    def test_the_window_asks_with_its_buttons(self):
        for name in ("stop", "repair"):
            with self.subTest(name=name), \
                    patch.object(windows_vm.task_progress, "active", return_value="task"), \
                    patch.object(windows_vm, "confirm", return_value=False) as confirm:
                self.assertIsNone(self.act(name)[0])
                confirm.assert_called_once_with(f"startmenu.windows_vm_{name}_installing_confirm")
                self.assertEqual(self.podman.changes, [])

    def test_an_installed_windows_goes_on_as_before(self):
        for ready, rdp in ((True, False), (False, True)):
            for name, changes in (("apply", ["stop", "rename", "run", "rm", "viewer"]),
                                  ("stop", ["stop"]),
                                  ("repair", ["stop", "rename", "run", "rm"])):
                with self.subTest(name=name, ready=ready, rdp=rdp):
                    windows_vm.atomic_json(windows_vm.state_path(),
                                           {"version": 1, "complete": True, "ready": ready,
                                            "resources": windows_vm.RESOURCES})
                    self.podman.changes.clear()
                    self.assertEqual(self.act(name, rdp=rdp, answer="s")[0], 0)
                    self.assertEqual(self.podman.changes, changes)
                    self.assertNotIn("instalándose", "".join(self.questions))
                    self.assertIs(windows_vm.read_state()["ready"], True)

    def test_a_stopped_machine_has_no_installation_to_cut(self):
        self.podman.running = False
        self.assertEqual(self.act("apply")[0], 0)
        self.assertEqual(self.podman.changes, ["stop", "rename", "run", "rm", "viewer"])

    def test_nothing_is_cut_when_podman_does_not_say_whether_it_runs(self):
        podman = self.podman

        def silent(argv, **kwargs):
            if argv == windows_vm.running_argv():
                raise subprocess.TimeoutExpired(argv, 30)
            return podman(argv, **kwargs)

        self.podman = silent
        for name in ("apply", "stop", "repair"):
            with self.subTest(name=name):
                self.assertEqual(self.act(name, answer="s")[0], 1)
                self.assertEqual(podman.changes, [])

    def test_opening_probes_once_while_windows_installs(self):
        for ready, answers in ((False, [False, True]), (True, [False, False, True])):
            with self.subTest(ready=ready):
                if ready:
                    windows_vm.mark_ready(self.podman)
                with patch.object(windows_vm, "rdp_ready", side_effect=answers) as probe, \
                        patch.object(windows_vm, "rdp_client", return_value="/usr/bin/xfreerdp3"), \
                        patch.object(windows_vm.time, "sleep"), \
                        patch("sys.stdout", new_callable=io.StringIO):
                    self.assertEqual(windows_vm.open_vm(runner=self.podman, popen=FakeClient()), 0)
                self.assertEqual(probe.call_count, 3 if ready else 1)


class ReplaceTests(InstallingCase):
    """El contenedor anterior solo se borra cuando el nuevo arranca."""

    PREVIOUS = "swayshell-windows-previous"

    def setUp(self):
        super().setUp()
        self.podman.running = False

    def test_a_failed_run_gives_the_old_container_its_name_back(self):
        saved = windows_vm.read_state()["resources"]
        for name in ("apply", "repair"):
            with self.subTest(name=name):
                self.podman.changes.clear()
                self.podman.fail = "run"
                self.assertEqual(self.act(name, answer="s")[0], 125)
                self.assertEqual(self.podman.changes, ["stop", "rename", "run", "rename"])
                self.assertIn("container", self.podman.objects)
                self.assertNotIn(self.PREVIOUS, self.podman.objects)
                self.assertEqual(windows_vm.read_state()["resources"], saved)

    def test_a_failed_stop_or_rename_replaces_nothing(self):
        for name in ("apply", "repair"):
            for step, changes in (("stop", ["stop"]), ("rename", ["stop", "rename"])):
                with self.subTest(name=name, step=step):
                    self.podman.changes.clear()
                    self.podman.fail = step
                    self.assertEqual(self.act(name, answer="s")[0], 125)
                    self.assertEqual(self.podman.changes, changes)
                    self.assertIn("container", self.podman.objects)

    def test_a_leftover_of_a_cut_change_does_not_block_the_next_one(self):
        self.podman.objects[self.PREVIOUS] = self.podman.labels
        self.assertEqual(self.act("apply")[0], 0)
        self.assertEqual(self.podman.changes, ["stop", "rm", "rename", "run", "rm", "viewer"])
        self.assertNotIn(self.PREVIOUS, self.podman.objects)

    def test_repair_after_a_cut_change_removes_the_leftover_once_it_runs(self):
        self.podman.objects[self.PREVIOUS] = self.podman.objects.pop("container")
        self.assertEqual(self.act("repair", answer="s")[0], 0)
        self.assertEqual(self.podman.changes, ["run", "rm"])
        self.assertNotIn(self.PREVIOUS, self.podman.objects)

    def test_removing_also_removes_the_leftover_but_never_a_foreign_one(self):
        for labels, left in ((self.podman.labels, False), ({}, True)):
            with self.subTest(foreign=left):
                self.podman.objects[self.PREVIOUS] = labels
                with patch("builtins.input", side_effect=["s", "n"]), \
                        patch("sys.stdout", new_callable=io.StringIO):
                    self.assertEqual(windows_vm.remove(runner=self.podman), 0)
                self.assertEqual(self.PREVIOUS in self.podman.objects, left)


class RemoveTests(FlowCase):
    def setUp(self):
        super().setUp()
        config = self.desktop.parents[2] / "config"
        patcher = patch.dict(os.environ, {"XDG_CONFIG_HOME": str(config)})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.certificate = config / "freerdp/server/127.0.0.1_13389.pem"
        self.certificate.parent.mkdir(parents=True)
        self.certificate.write_text("certificate")
        self.assertEqual(self.install()[0], 0)
        self.podman.changes.clear()

    def remove(self, *answers):
        with patch("builtins.input", side_effect=answers) as prompt, \
                patch("sys.stdout", new_callable=io.StringIO) as output:
            result = windows_vm.remove(runner=self.podman)
        self.assertEqual(prompt.call_count, len(answers))
        return result, output.getvalue()

    def repair(self, answer="s"):
        with patch("builtins.input", return_value=answer), \
                patch("sys.stdout", new_callable=io.StringIO) as output:
            result = windows_vm.repair(ensure=lambda: 0, language="es", runner=self.podman)
        return result, output.getvalue()

    def test_removing_the_vm_removes_only_its_own_icon(self):
        icon = windows_vm.icon_path()
        self.assertTrue(icon.exists())
        self.assertEqual(self.remove("s", "n")[0], 0)
        self.assertFalse(icon.exists())
        icon.write_bytes(b"<svg/>\n")
        self.assertEqual(self.remove("n")[0], 0)
        self.assertEqual(icon.read_bytes(), b"<svg/>\n")

    def test_the_launcher_entry_follows_the_shortcut_not_the_kept_state(self):
        entry = {"id": "swayshell-windows-vm.desktop", "path": str(self.desktop)}
        self.assertEqual(windows_vm.launcher_entry(), entry)
        self.assertEqual(self.remove("s", "n")[0], 0)
        # The installation stays recorded as complete, but there is nothing to open.
        self.assertIs(windows_vm.read_state().get("complete"), True)
        self.assertIsNone(windows_vm.launcher_entry())
        self.desktop.write_bytes(b"[Desktop Entry]\nName=Other\n")
        self.assertIsNone(windows_vm.launcher_entry())

    def test_only_an_empty_place_counts_as_a_deleted_shortcut(self):
        gone = str(self.desktop.parent.resolve() / self.desktop.name)
        self.assertEqual(windows_vm.launcher_gone(), "")
        self.desktop.unlink()
        self.assertEqual(windows_vm.launcher_gone(), gone)
        # Somebody else's file or link under that name is theirs, not a deleted shortcut.
        self.desktop.write_bytes(b"[Desktop Entry]\nName=Other\n")
        self.assertEqual(windows_vm.launcher_gone(), "")
        self.desktop.unlink()
        self.desktop.symlink_to(self.desktop.parent / "nothing")
        self.assertEqual(windows_vm.launcher_gone(), "")
        self.desktop.unlink()
        # apps.py reports resolved paths, so a linked data folder must not hide the match.
        data = self.desktop.parent.parent
        linked = data.with_name(data.name + "-linked")
        linked.symlink_to(data)
        with patch.dict(os.environ, {"XDG_DATA_HOME": str(linked)}):
            self.assertEqual(windows_vm.launcher_gone(), gone)

    def test_cancelling_removes_nothing(self):
        self.assertIsNone(self.remove("n")[0])
        self.assertEqual(self.podman.changes, [])
        self.assertTrue(self.desktop.exists())
        self.assertTrue(self.certificate.exists())

    def test_data_is_kept_unless_explicitly_accepted(self):
        for answer in ("", "n", "otra cosa"):
            with self.subTest(answer=answer):
                result, output = self.remove("s", answer)
                self.assertEqual(result, 0)
                self.assertEqual(self.podman.changes, ["stop", "rm", "image rm"])
                self.assertEqual(set(self.podman.objects), {"volume", "secret"})
                self.assertIsNotNone(windows_vm.read_state())
                self.assertFalse(self.desktop.exists())
                self.assertFalse(self.certificate.exists())
                self.assertIn("FreeRDP", output)
                # Reinstalar reutiliza el volumen y el secreto.
                password = self.podman.password
                self.podman.changes.clear()
                self.assertEqual(self.install()[0], 0)
                self.assertEqual(self.podman.changes, ["pull", "run", "viewer"])
                self.assertEqual(self.podman.password, password)
                self.podman.changes.clear()

    def test_typed_input_is_discarded_before_asking_to_delete_the_data(self):
        steps = []
        answers = iter(("s", "n"))
        with patch.object(windows_vm, "discard_typed_input", side_effect=lambda: steps.append("discard")), \
                patch("builtins.input", side_effect=lambda _prompt: steps.append("ask") or next(answers)), \
                patch("sys.stdout", new_callable=io.StringIO):
            self.assertEqual(windows_vm.remove(runner=self.podman), 0)
        # The first question is confirm(), which discards on its own.
        self.assertEqual(steps, ["ask", "discard", "ask"])
        self.assertIn("volume", self.podman.objects)

    def test_accepting_both_leaves_nothing_and_removing_twice_is_fine(self):
        self.assertEqual(self.remove("s", "s")[0], 0)
        self.assertEqual(self.podman.changes, ["stop", "rm", "image rm", "volume rm", "secret rm"])
        self.assertEqual(self.podman.objects, {})
        self.assertIsNone(windows_vm.read_state())
        self.assertFalse(self.desktop.exists())
        self.assertFalse(self.certificate.exists())
        self.podman.changes.clear()
        self.assertEqual(self.remove()[0], 0)
        self.assertEqual(self.podman.changes, [])

    def test_kept_data_can_be_deleted_later(self):
        self.remove("s", "n")
        self.assertEqual(self.remove("s")[0], 0)
        self.assertEqual(self.podman.objects, {})
        self.assertIsNone(windows_vm.read_state())

    def test_foreign_objects_and_launchers_are_left_alone(self):
        self.podman.objects = {kind: {} for kind in ("container", "volume", "secret")}
        self.podman.image = False
        foreign = b"[Desktop Entry]\nName=Other\n"
        self.desktop.write_bytes(foreign)
        self.assertEqual(self.remove()[0], 0)
        self.assertEqual(self.podman.changes, [])
        self.assertEqual(set(self.podman.objects), {"container", "volume", "secret"})
        self.assertEqual(self.desktop.read_bytes(), foreign)

    def test_removing_without_a_state_remembers_the_disk_size_of_the_container(self):
        self.remove("s", "s")
        self.assertEqual(self.install(resources=("8", "4", "80"))[0], 0)
        windows_vm.state_path().unlink()
        self.assertEqual(self.remove("s", "n")[0], 0)
        state = windows_vm.read_state()
        self.assertTrue(windows_vm.disk_in_use(state))
        self.assertEqual(windows_vm.saved_resources(state), {"ram": 8, "cpu": 4, "disk": 80})

    def test_a_failed_container_removal_keeps_the_state_and_the_data(self):
        self.podman.fail = "rm"
        self.assertEqual(self.remove("s")[0], 125)
        self.assertIsNotNone(windows_vm.read_state())
        self.assertIn("volume", self.podman.objects)
        self.assertTrue(self.desktop.exists())

    def test_only_a_pinned_previous_image_is_accepted(self):
        old = "docker.io/dockurr/windows@sha256:" + "a" * 64
        for image, expected in ((old, old), ("docker.io/library/alpine", None), (5, None)):
            with self.subTest(image=image):
                windows_vm.atomic_json(windows_vm.state_path(), {"image": image})
                self.assertEqual(windows_vm._previous_image(), expected)

    def test_repair_recreates_the_container_with_the_same_data(self):
        result, output = self.repair()
        self.assertEqual(result, 0)
        self.assertEqual(self.podman.changes, ["stop", "rename", "run", "rm"])
        self.assertNotIn(windows_vm.PREVIOUS_NAME, self.podman.objects)
        self.assertIn(windows_vm.run_argv("es"), self.podman.argvs)
        self.assertNotIn(self.podman.password, output)
        self.assertTrue(windows_vm.read_state()["complete"])

    def test_repair_without_a_state_keeps_the_resources_of_the_container(self):
        self.remove("s", "s")
        self.assertEqual(self.install(resources=("8", "4", "80"))[0], 0)
        chosen = {"ram": 8, "cpu": 4, "disk": 80}
        # Con «run» correcto y fallido: en los dos casos queda anotado el disco.
        for step, code in (("", 0), ("run", 125)):
            with self.subTest(step=step):
                windows_vm.state_path().unlink()
                self.podman.argvs.clear()
                self.podman.fail = step
                self.assertEqual(self.repair()[0], code)
                self.assertIn(windows_vm.run_argv("es", chosen), self.podman.argvs)
                state = windows_vm.read_state()
                self.assertTrue(windows_vm.disk_in_use(state))
                self.assertEqual(windows_vm.saved_resources(state), chosen)

    def test_an_unknown_size_stops_repair_and_changes(self):
        windows_vm.state_path().unlink()
        self.podman.env = []
        with patch("sys.stdout", new_callable=io.StringIO) as output:
            changed = windows_vm.reconfigure(6, 3, language="es", runner=self.podman)
        for name, (result, printed) in (("reconfigure", (changed, output.getvalue())),
                                        ("repair", self.repair())):
            with self.subTest(name=name):
                self.assertEqual(result, 1)
                self.assertIn(windows_vm.t("startmenu.windows_vm_size_unknown"), printed)
        self.assertEqual(self.podman.changes, [])
        self.assertIsNone(windows_vm.read_state())

    def test_repair_without_a_container_records_the_disk_before_run(self):
        def dies(argv, **kwargs):
            if "run" in argv:
                raise KeyboardInterrupt
            return self.podman(argv, **kwargs)

        del self.podman.objects["container"]
        # Legible y sin «resources», como lo dejaba una versión anterior: se puede reparar.
        windows_vm.atomic_json(windows_vm.state_path(), {"version": 1})
        with patch("builtins.input", return_value="s"), \
                patch("sys.stdout", new_callable=io.StringIO), \
                self.assertRaises(KeyboardInterrupt):
            windows_vm.repair(ensure=lambda: 0, language="es", runner=dies)
        self.assertTrue(windows_vm.read_state()["disk_used"])
        # Un «run» que falla sin dejar contenedor no usó el disco: no se fija su tamaño.
        windows_vm.atomic_json(windows_vm.state_path(), {"version": 1})
        self.podman.fail = "run"
        self.assertEqual(self.repair()[0], 125)
        self.assertNotIn("disk_used", windows_vm.read_state())

    def test_repair_without_a_container_needs_a_readable_state(self):
        del self.podman.objects["container"]
        path = windows_vm.state_path()
        partial = json.dumps({"version": 1, "resources": {"ram": 8}})
        for name, text in (("missing", None), ("damaged", "{"), ("partial", partial)):
            with self.subTest(state=name):
                path.unlink(missing_ok=True)
                if text is not None:
                    path.write_text(text)
                result, output = self.repair()
                self.assertEqual(result, 1)
                self.assertIn(windows_vm.t("startmenu.windows_vm_size_unknown_absent"), output)
                self.assertEqual(self.podman.changes, [])
                self.assertEqual(path.read_text() if path.exists() else None, text)

    def assert_repair_needs_install(self):
        self.podman.changes.clear()
        result, output = self.repair()
        self.assertEqual(result, 1)
        self.assertIn(windows_vm.t("startmenu.windows_vm_size_unknown_absent"), output)
        self.assertEqual(self.podman.changes, [])

    def test_keeping_the_data_without_container_or_state_does_not_fake_a_size(self):
        del self.podman.objects["container"]
        # Sin imagen ni acceso directo anota _remove_data; con imagen, _remove.
        for name, image in (("data", False), ("image", True)):
            with self.subTest(written_by=name):
                windows_vm.state_path().unlink(missing_ok=True)
                self.desktop.unlink(missing_ok=True)
                self.podman.image = image
                self.assertEqual(self.remove(*(("s", "n") if image else ("n",)))[0], 0)
                self.assert_repair_needs_install()

    def test_removing_an_unreadable_container_does_not_fake_a_size(self):
        windows_vm.state_path().unlink()
        self.podman.env = []
        self.assertEqual(self.remove("s", "n")[0], 0)
        self.assert_repair_needs_install()

    def test_marking_windows_ready_without_a_state_does_not_fake_a_size(self):
        del self.podman.objects["container"]
        for name, text in (("missing", None), ("damaged", "{")):
            with self.subTest(state=name):
                path = windows_vm.state_path()
                path.unlink(missing_ok=True)
                if text is not None:
                    path.write_text(text)
                windows_vm.mark_ready(self.podman)
                self.assert_repair_needs_install()

    def test_a_failed_install_over_an_unknown_size_keeps_it_unknown(self):
        del self.podman.objects["container"]
        windows_vm.atomic_json(windows_vm.state_path(),
                               {"version": 1, "disk_used": True, "resources": None})
        self.podman.fail = "run"
        self.assertEqual(self.install(resources=("8", "4", "80"))[0], 125)
        self.assert_repair_needs_install()

    def test_repair_changes_nothing_when_cancelled_or_the_download_fails(self):
        self.assertIsNone(self.repair("n")[0])
        self.podman.image = False
        self.podman.fail = "pull"
        self.assertEqual(self.repair()[0], 125)
        self.assertEqual(self.podman.changes, ["pull"])
        self.assertIn("container", self.podman.objects)

    def test_a_failed_repair_remembers_the_previous_image(self):
        old = "docker.io/dockurr/windows@sha256:" + "a" * 64
        for step in ("stop", "rename", "run"):
            with self.subTest(step=step):
                self.podman.objects["container"] = self.podman.labels
                windows_vm.atomic_json(windows_vm.state_path(), {"image": old, "complete": True})
                self.podman.fail = step
                self.assertEqual(self.repair()[0], 125)
                self.assertEqual(windows_vm.read_state()["previous"], old)

                # Instalar entre medias no puede olvidar la referencia.
                self.podman.fail = ""
                self.assertEqual(self.install()[0], 0)
                self.assertEqual(windows_vm.read_state()["previous"], old)

                self.podman.argvs.clear()
                self.assertEqual(self.repair()[0], 0)
                self.assertIn(windows_vm.image_rm_argv(old), self.podman.argvs)
                self.assertNotIn("previous", windows_vm.read_state())

    def test_an_old_container_that_stays_keeps_its_image_remembered(self):
        old = "docker.io/dockurr/windows@sha256:" + "a" * 64

        def apply():
            with patch("sys.stdout", new_callable=io.StringIO):
                return windows_vm.reconfigure(6, 3, language="es", runner=self.podman)

        actions = {"repair": lambda: self.repair()[0], "apply": apply}
        for name, action in actions.items():
            with self.subTest(name=name):
                windows_vm.atomic_json(windows_vm.state_path(), {"image": old, "complete": True})
                self.podman.argvs.clear()
                self.podman.fail = "rm"
                # El nuevo ya arrancó: termina bien, pero el anterior aún usa su imagen.
                self.assertEqual(action(), 0)
                self.assertIn(windows_vm.PREVIOUS_NAME, self.podman.objects)
                self.assertNotIn(windows_vm.image_rm_argv(old), self.podman.argvs)
                self.assertEqual(windows_vm.read_state()["previous"], old)

                self.podman.fail = ""
                self.assertEqual(action(), 0)
                self.assertNotIn(windows_vm.PREVIOUS_NAME, self.podman.objects)
                self.assertIn(windows_vm.image_rm_argv(old), self.podman.argvs)
                self.assertNotIn("previous", windows_vm.read_state())

    def test_removing_without_podman_cleans_up(self):
        def missing(argv, **kwargs):
            raise FileNotFoundError(argv[0])

        self.podman = missing
        with patch.object(windows_vm, "podman_installed", return_value=False):
            self.assertIsNone(self.remove("n")[0])
            self.assertTrue(self.desktop.exists())
            state = windows_vm.read_state()
            self.assertIsNotNone(state)
            self.assertEqual(self.remove("s")[0], 0)
            self.assertFalse(self.desktop.exists())
            self.assertFalse(self.certificate.exists())
            # El disco puede seguir en Podman: no se olvida lo que mide.
            self.assertEqual(windows_vm.read_state(), state)
            # Sin acceso directo no queda nada que preguntar.
            self.assertEqual(self.remove()[0], 0)
            self.assertEqual(windows_vm.read_state(), state)

    def test_a_launcher_replaced_while_asking_is_left_alone(self):
        foreign = b"[Desktop Entry]\nName=Other\n"

        def answer(*_):
            self.desktop.write_bytes(foreign)
            return "s"

        with patch("builtins.input", side_effect=answer), \
                patch("sys.stdout", new_callable=io.StringIO):
            windows_vm.remove(runner=self.podman)
        self.assertEqual(self.desktop.read_bytes(), foreign)

    def test_the_removal_question_mentions_the_certificate(self):
        for language in windows_vm.LANGUAGES:
            with self.subTest(language=language), windows_vm.using_language(language):
                question = windows_vm.t("startmenu.windows_vm_remove_confirm")
                self.assertIn("FreeRDP", question)

    def test_repair_needs_the_data(self):
        del self.podman.objects["volume"]
        self.assertEqual(self.repair()[0], 1)
        self.assertEqual(self.podman.changes, [])

    def test_a_second_window_cannot_stop_repair_or_remove(self):
        self.podman.argvs.clear()
        with patch("sys.stdout", new_callable=io.StringIO), windows_vm._exclusive():
            self.assertEqual(windows_vm.stop(runner=self.podman), 1)
            self.assertEqual(self.repair()[0], 1)
            self.assertEqual(self.remove()[0], 1)
        self.assertEqual(self.podman.argvs, [])


class LauncherTests(unittest.TestCase):
    def test_the_launcher_opens_a_floating_terminal(self):
        calls = []
        with patch.object(windows_vm, "configured_language", return_value="en"):
            windows_vm.open_terminal(execv=lambda *args: calls.append(args))
        (program, argv), = calls
        self.assertEqual(program, "/usr/bin/foot")
        self.assertEqual(argv[:3], ["/usr/bin/foot", "-a", "swayshell-maintenance-open-windows-vm"])
        self.assertEqual(argv[argv.index("--") + 1:], [
            "/usr/bin/python3", "-B", str(windows_vm.MAINTENANCE), "run-floating", "en",
            "open-windows-vm", "",
        ])

    def test_only_open_is_accepted(self):
        with patch.object(windows_vm, "open_terminal") as terminal:
            self.assertEqual(windows_vm.main(["stop"]), 2)
        terminal.assert_not_called()


class WiringTests(unittest.TestCase):
    def test_a_successful_open_closes_the_terminal_without_pausing(self):
        with patch.object(maintenance, "has_foot_parent", return_value=True), \
                patch("sys.stdin.isatty", return_value=True), \
                patch("os.geteuid", return_value=1000), \
                patch.object(windows_vm, "run", return_value=0), \
                patch("builtins.input") as prompt, \
                patch("sys.stdout", new_callable=io.StringIO):
            self.assertEqual(maintenance.main(["run-floating", "es", windows_vm.OPEN_ACTION, ""]), 0)
        prompt.assert_not_called()

    def test_maintenance_dispatches_with_the_interface_language(self):
        with patch.object(windows_vm, "run", return_value=0) as run:
            for action in windows_vm.ACTIONS:
                self.assertEqual(maintenance.execute(action, "value"), 2)
                with maintenance.using_language("en"):
                    self.assertEqual(maintenance.execute(action, ""), 0)
                self.assertEqual(run.call_args.args, (action,))
                self.assertEqual(run.call_args.kwargs["language"], "en")
        with patch("os.geteuid", return_value=0), patch.object(windows_vm, "run") as run:
            for action in windows_vm.ACTIONS:
                self.assertEqual(maintenance.main(["run-floating", "es", action, ""]), 1)
            run.assert_not_called()

    def test_actions_open_a_floating_terminal(self):
        service = (ROOT / "shell/core/MaintenanceService.qml").read_text(encoding="utf-8")
        terminal = (ROOT / "shell/core/ThemedTerminal.js").read_text(encoding="utf-8")
        for action in windows_vm.ACTIONS:
            with self.subTest(action=action):
                self.assertIn(f'"{action}"', service.split("? \"run-floating\"")[0])
                self.assertIn(f'"{action}": [', terminal)
                self.assertIn(action, maintenance.FLOATING_TOOLS)


if __name__ == "__main__":
    unittest.main()
