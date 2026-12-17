import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "lib"))
sys.path.insert(0, str(ROOT / "shell/modules/startmenu"))
import windows_vm

LABEL = "swayshell.component=windows-vm"
DIGEST = ("docker.io/dockurr/windows@sha256:"
          "16fd7c39a3e48bb946d29c59dc6015942e5b900a1fa5d7e5552053bfc48ee2ea")
GIB = 1024 ** 3


def every_argv():
    return [windows_vm.pull_argv(), windows_vm.run_argv("es"), windows_vm.run_argv("en"),
            windows_vm.start_argv(), windows_vm.stop_argv(), windows_vm.rm_argv(),
            windows_vm.volume_create_argv(), windows_vm.volume_rm_argv(),
            windows_vm.secret_create_argv(), windows_vm.secret_rm_argv()]


class ArgvTests(unittest.TestCase):
    def test_run_argv_is_exact(self):
        self.assertEqual(windows_vm.run_argv("es"), [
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
        self.assertEqual(windows_vm.start_argv(), [podman, "start", "swayshell-windows"])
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
    def check(self, *, total=16, available=12, free=200, ports=()):
        with tempfile.TemporaryDirectory() as directory:
            meminfo = Path(directory) / "meminfo"
            meminfo.write_text(f"MemTotal: {int(total * GIB) // 1024} kB\n"
                               f"MemAvailable: {int(available * GIB) // 1024} kB\n")
            usage = type("Usage", (), {"free": int(free * GIB)})()
            with patch("shutil.disk_usage", return_value=usage):
                return windows_vm.preflight(meminfo=meminfo, storage=Path(directory) / "absent/storage",
                                            ports=ports)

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
        problems = [*sum(self.check(total=4, free=10), []), *sum(self.check(available=3, free=50), []),
                    ("startmenu.windows_vm_port_busy", {"port": 1}),
                    ("startmenu.windows_vm_arch", {}), ("startmenu.windows_vm_kvm", {})]
        for key, params in problems:
            for name, messages in catalogs.items():
                with self.subTest(key=key, language=name):
                    self.assertIn(key, messages)
                    for param in params:
                        self.assertIn("{%s}" % param, messages[key])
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
        self.assertEqual(windows_vm.read_state(), {"version": 1, "image": DIGEST})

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
        received = []

        def answer():
            connection, _ = server.accept()
            with connection:
                received.append(connection.recv(64))
                if reply:
                    connection.sendall(reply)

        thread = threading.Thread(target=answer, daemon=True)
        thread.start()
        ready = windows_vm.rdp_ready(port=server.getsockname()[1], timeout=2)
        thread.join(2)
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


if __name__ == "__main__":
    unittest.main()
