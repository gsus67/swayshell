import hashlib
import importlib.util
import io
import json
import os
import pty
import re
import runpy
import select
import shlex
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import textwrap
import threading
import time
import unittest
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tests.unit.profile_env import isolate_profile

# isort: split
from tests.unit.probe_process import end_group, group_running, popen_in_group, reap
from tests.unit.signal_probe import FAKE_CHILD, signal_group

MODULE = ROOT / "shell/modules/startmenu"
ARCH_SIGNATURES = (
    "SigLevel = PackageRequired\nSigLevel = PackageTrustedOnly\n"
    "SigLevel = DatabaseRequired\nSigLevel = DatabaseTrustedOnly\n"
)


# The tests that patch subprocess.run still need the real one to run the script that root would run.
REAL_RUN = subprocess.run

# Stand-ins for dnf5 when running the script that root would run. The first records what it was given
# (argv[1] the record file): the copy, the environment, the modes and owners of the copy and its directory,
# and whether Ctrl-C, hangup and termination reached it as "ignored", which dnf5 must inherit.
FAKE_DNF5_RECORD = """import json, os, signal, stat, sys
copy = sys.argv[2]
folder = os.path.dirname(copy)
open(sys.argv[1], "w").write(json.dumps([
    copy, dict(os.environ),
    [stat.S_IMODE(os.stat(copy).st_mode), stat.S_IMODE(os.stat(folder).st_mode)],
    [os.stat(copy).st_uid, os.stat(folder).st_uid],
    [signal.getsignal(number) == signal.SIG_IGN for number in (signal.SIGHUP, signal.SIGINT, signal.SIGTERM)]]))
"""
# The second is a slow transaction (argv: started, proceed and finished files): it survives Ctrl-C, hangup
# and termination like dnf5 does, waits for the test to let it go, then finishes with status 7.
FAKE_DNF5_TRANSACTION = """import os, signal, sys, time
for number in (signal.SIGHUP, signal.SIGINT, signal.SIGTERM):
    signal.signal(number, lambda number, frame: None)
open(sys.argv[1], "w").close()
deadline = time.monotonic() + 30
while not os.path.exists(sys.argv[2]) and time.monotonic() < deadline:
    time.sleep(0.02)
open(sys.argv[3], "w").write("done")
sys.exit(7)
"""


class FakeRun:
    """Stands in for subprocess.run: maps an argv to a (returncode, stdout) pair.

    Values carry the exit codes systemctl uses so the real probe() faces the same
    failures; a list of pairs is consumed call by call and its last item repeats.
    """

    def __init__(self, outputs=(), default=(0, "")):
        self.outputs = {args: list(value) if isinstance(value, list) else [value]
                        for args, value in dict(outputs).items()}
        self.default = default  # what an argv that is not mapped answers
        self.calls = []

    def __call__(self, args, **kwargs):
        self.calls.append((tuple(args), kwargs))
        values = self.outputs.setdefault(tuple(args), [self.default])
        returncode, output = values.pop(0) if len(values) > 1 else values[0]
        return SimpleNamespace(returncode=returncode, stdout=output, stderr="")

    def module(self):
        """The subprocess namespace the helper sees: only run() is faked."""
        return SimpleNamespace(**{**vars(subprocess), "run": self})


class MaintenanceTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch("sys.stdin.isatty", return_value=True))
        # window_gone reads the descriptor of stdin: here a character device that never hangs up,
        # not the one of the process running the tests (whatever state its terminal is in).
        quiet = self.enterContext(open(os.devnull, "rb"))
        self.enterContext(patch("sys.stdin.fileno", return_value=quiet.fileno()))
        # The terminal prompt takes these over and, a program of its own, gives none back.
        for number in (signal.SIGINT, signal.SIGHUP, signal.SIGTERM, signal.SIGALRM):
            self.addCleanup(signal.signal, number, signal.getsignal(number))
        # The argv compared here is the command itself, without its wrapper (see TransactionSignalTests).
        self.enterContext(patch.dict(self.helper["confirm_commands"].__globals__,
                                     {"root_guarded": lambda command: command}))

    @classmethod
    def setUpClass(cls):
        cls.helper = runpy.run_path(str(MODULE / "maintenance.py"))

    def assert_refused_outside_arch(self, function, action):
        for system in ("fedora", "debian", "ubuntu", "opensuse-tumbleweed"):
            forbidden = {name: Mock(side_effect=AssertionError(name))
                         for name in ("ensure_component", "ensure_aur_helper", "package_context")}
            with (
                self.subTest(system=system, action=action),
                patch.dict(function.__globals__, {"os_release": lambda *, system=system: {"ID": system}, **forbidden}),
                patch("subprocess.run", side_effect=AssertionError("subprocess.run")) as run,
                patch("subprocess.Popen", side_effect=AssertionError("subprocess.Popen")) as popen,
                patch("builtins.input", side_effect=AssertionError("input")) as prompt,
            ):
                self.assertEqual(function(action), 2)
                for mock in (*forbidden.values(), run, popen, prompt):
                    mock.assert_not_called()

    def test_android_removal_is_offered_only_on_fedora(self):
        inventory = self.helper["removal_inventory"]
        functions = inventory.__globals__
        nothing = {name: lambda *_args: None for name in (
            "package_context", "gaming_removal", "ai_removal_command", "localsend_removal", "tool_removal")}
        for system, offered in (("fedora", True), ("arch", False)):
            with (
                self.subTest(system=system),
                patch.dict(functions, {
                    **nothing, "os_release": lambda *, system=system: {"ID": system},
                    "flatpak_catalog": lambda _remote: [], "web_app_entries": dict, "removable_tools": set,
                    "owns_umu_zipapp": lambda: False, "removable_modules": lambda _directory: [],
                }),
                patch.object(functions["exe_thumbnail"], "registered", return_value=False),
                patch.object(functions["windows_vm"], "read_state", return_value=None),
                patch.object(functions["android"], "state", return_value={"present": True}),
            ):
                self.assertIs(inventory()["android"], offered)

    def test_aur_catalog_runs_only_on_arch(self):
        execute_catalog = self.helper["execute_catalog"]
        for action in ("install-aur", "remove-aur"):
            self.assert_refused_outside_arch(execute_catalog, action)
        component = Mock(return_value=7)
        with patch.dict(execute_catalog.__globals__, {
            "os_release": lambda: {"ID": "arch"}, "ensure_component": component,
        }):
            self.assertEqual(execute_catalog("install-aur"), 7)
        component.assert_called_once_with("fzf")

    def test_aur_removal_runs_only_on_arch(self):
        execute_packages = self.helper["execute_packages"]
        self.assert_refused_outside_arch(execute_packages, "remove-aur")
        context = Mock(return_value=None)
        with patch.dict(execute_packages.__globals__, {
            "os_release": lambda: {"ID": "arch"}, "package_context": context,
            "available": lambda _path: True,
        }):
            self.assertEqual(execute_packages("remove-aur"), 2)
        context.assert_called_once_with(False)

    def test_yay_component_installs_only_on_arch(self):
        execute = self.helper["execute"]
        forbidden = {name: Mock(side_effect=AssertionError(name)) for name in (
            "component_available", "ensure_component", "ensure_aur_helper", "package_context",
            "package_source", "component_command", "confirm_command", "confirm_commands")}
        with (
            patch.dict(execute.__globals__, {"is_arch": lambda: False, **forbidden}),
            patch("subprocess.run", side_effect=AssertionError("subprocess.run")) as run,
            patch("subprocess.Popen", side_effect=AssertionError("subprocess.Popen")) as popen,
            patch("builtins.input", side_effect=AssertionError("input")) as prompt,
        ):
            self.assertEqual(execute("install-component", "yay"), 2)
            for mock in (*forbidden.values(), run, popen, prompt):
                mock.assert_not_called()
        confirm = Mock(return_value=7)
        with patch.dict(execute.__globals__, {
            "is_arch": lambda: True, "package_context": Mock(return_value=None),
            "component_command": Mock(return_value=["command"]), "confirm_command": confirm,
        }):
            self.assertEqual(execute("install-component", "yay"), 7)
        confirm.assert_called_once()

    def test_nautilus_installs_only_on_fedora(self):
        execute = self.helper["execute"]
        forbidden = {name: Mock(side_effect=AssertionError(name)) for name in (
            "component_available", "ensure_component", "package_context", "package_source",
            "component_command", "confirm_command", "set_recommended", "confirm")}
        for system in ("arch", "debian", "ubuntu", ""):
            for action, value in (("install-component", "nautilus"), ("install-default", "files")):
                with (
                    self.subTest(system=system, action=action),
                    patch.dict(execute.__globals__, {"distribution": lambda system=system: system, **forbidden}),
                    patch("subprocess.run", side_effect=AssertionError("subprocess.run")) as run,
                    patch("subprocess.Popen", side_effect=AssertionError("subprocess.Popen")) as popen,
                ):
                    self.assertEqual(execute(action, value), 2)
                    for mock in (*forbidden.values(), run, popen):
                        mock.assert_not_called()
        confirm = Mock(return_value=7)
        with patch.dict(execute.__globals__, {
            "distribution": lambda: "fedora", "package_context": Mock(return_value=None),
            "component_command": Mock(return_value=["command"]), "confirm_command": confirm,
        }):
            self.assertEqual(execute("install-component", "nautilus"), 7)
        confirm.assert_called_once()

    def test_installed_nautilus_without_its_addons_can_still_be_completed(self):
        component_command = self.helper["component_command"]
        package_command = Mock(return_value=["command"])
        for present in (False, True):
            with (
                self.subTest(present=present),
                patch.dict(component_command.__globals__, {
                    "available": lambda _path: True, "package_context": Mock(return_value=("dnf", ())),
                    "package_command": package_command,
                }),
                patch("os.path.isfile", return_value=present),
            ):
                self.assertIs(self.helper["component_available"]("nautilus"), present)
                self.assertEqual(component_command("nautilus"), None if present else ["command"])
        package_command.assert_called_once()
        self.assertLessEqual({"nautilus-python", "gvfs-smb"}, set(package_command.call_args.args[2]))

    def test_exe_desktop_needs_update_mime_database_from_shared_mime_info(self):
        component_command = self.helper["component_command"]
        package_command = Mock(return_value=["command"])
        for present in (False, True):
            with self.subTest(present=present), patch.dict(component_command.__globals__, {
                "available": lambda path, present=present: present or path != "/usr/bin/update-mime-database",
                "package_context": Mock(return_value=("dnf", ())), "package_command": package_command,
            }):
                self.assertIs(self.helper["component_available"]("exe-desktop"), present)
                self.assertEqual(component_command("exe-desktop"), None if present else ["command"])
        package_command.assert_called_once()
        self.assertIn("shared-mime-info", package_command.call_args.args[2])

    def test_zone_must_be_safe_and_present_in_current_listing(self):
        zones = self.helper["parse_zones"](
            "UTC\nAmerica/Mexico_City\nEtc/GMT+3\nUTC\n--help\n../UTC\nA//B\nUTC;id\n"
        )
        self.assertEqual(zones, ["UTC", "America/Mexico_City", "Etc/GMT+3"])
        command = self.helper["command"]
        capabilities = {"zones": zones}
        self.assertEqual(command("timezone", "Etc/GMT+3", capabilities), [
            "/usr/bin/sudo", "--", "/usr/bin/timedatectl", "set-timezone", "Etc/GMT+3",
        ])
        for invalid in ("Europe/Madrid", "--help", "../UTC", "UTC;id", "UTC\x1b", "UTC\n"):
            with self.subTest(invalid=invalid):
                self.assertIsNone(command("timezone", invalid, {"zones": [invalid]} if invalid != "Europe/Madrid"
                                          else capabilities))

    def test_only_fixed_official_package_commands_are_built(self):
        command = self.helper["command"]
        expected = ["/usr/bin/sudo", "--", "/usr/bin/dnf", "--no-plugins"]
        self.assertEqual(command("system-upgrade", "", {"manager": "fedora"}), [*expected, "upgrade"])
        self.assertEqual(command("mesa", "", {"manager": "fedora", "mesa": True}),
                         [*expected, "-y", "install", "mesa-dri-drivers"])
        self.assertEqual(command("mesa", "", {"manager": "fedora", "mesa": True, "mesa_installed": True}),
                         [*expected, "-y", "upgrade", "mesa-dri-drivers"])
        self.assertEqual(command("system-upgrade", "", {"manager": "arch"}), [
            "/usr/bin/sudo", "--", "/usr/bin/pacman", "-Syu",
        ])
        self.assertEqual(command("mesa", "", {"manager": "arch", "mesa": True}), [
            "/usr/bin/sudo", "--", "/usr/bin/pacman", "-Syu", "extra/mesa",
        ])
        self.assertEqual(command("firmware", "", {"firmware": True}), [
            "/usr/bin/sudo", "--", "/usr/bin/fwupdmgr", "update",
        ])
        for action, value, caps in (
            ("system-upgrade", "", {"manager": "arch-external"}),
            ("system-upgrade", "", {"manager": "fedora-external"}),
            ("mesa", "", {"manager": "fedora-external", "mesa": True}),
            ("system-upgrade", "--enablerepo=third-party", {"manager": "fedora"}),
            ("mesa", "", {"manager": "fedora", "mesa": False}),
            ("firmware", "", {}),
            ("unknown", "", {"manager": "fedora"}),
        ):
            self.assertIsNone(command(action, value, caps))

    def test_arch_mesa_warns_about_system_upgrade_and_omits_noconfirm(self):
        run = self.helper["execute"]
        for lang, notice in (("es", "todo el sistema"), ("en", "entire system")):
            with (
                self.subTest(language=lang),
                self.helper["using_language"](lang),
                patch.dict(run.__globals__, {"capabilities": lambda: {"manager": "arch", "mesa": True}}),
                patch("sys.stdout", new_callable=io.StringIO) as out,
                patch("builtins.input", side_effect=["n", "y"]),
                patch("subprocess.run", return_value=SimpleNamespace(returncode=0)) as process,
            ):
                self.assertIsNone(run("mesa", ""))
                process.assert_not_called()
                text = out.getvalue()
                self.assertIn(notice, text)
                self.assertIn("/usr/bin/pacman -Syu extra/mesa", text)
                self.assertNotIn("--noconfirm", text)
                self.assertEqual(run("mesa", ""), 0)
                process.assert_called_once_with(
                    ["/usr/bin/sudo", "--", "/usr/bin/pacman", "-Syu", "extra/mesa"], check=False,
                )

    def test_disk_row_boot_and_show_actions_reuse_the_disk_backend_by_uuid(self):
        run = self.helper["execute"]
        disks = run.__globals__["disks"]
        for action in ("mount-at-boot", "unmount-at-boot"):
            with self.subTest(action=action), patch.object(disks, "run", return_value=0) as backend:
                self.assertEqual(run(action, "1234-ABCD"), 0)
                backend.assert_called_once_with(action, "1234-ABCD", os.getuid(), os.getgid())

    def test_detects_gpu_class_and_vendor_separately_from_display_text(self):
        scan = (
            '00:00.0 "Network controller [0280]" "Intel [8086]" "Wireless [aaaa]"\n'
            '01:00.0 "VGA compatible controller [0300]" "NVIDIA [10de]" "GPU [bbbb]"\n'
            '02:00.0 "3D controller [0302]" "AMD [1002]" "Radeon [cccc]"\n'
            '03:00.0 "unclosed\n'
        )
        self.assertEqual(self.helper["parse_gpus"](scan), [
            ("10de", "NVIDIA GPU"), ("1002", "AMD Radeon"),
        ])

    def test_arch_refuses_third_party_repositories(self):
        manager = self.helper["manager"]
        with patch("platform.freedesktop_os_release", return_value={"ID": "arch"}), \
                patch.dict(manager.__globals__, {"available": lambda _path: True}):
            for repos, expected in (
                ("core\nextra\nmultilib\n", "arch"),
                ("core\nextra\nthird-party\n", "arch-external"),
                ("", ""),
            ):
                def probe(_executable, flag, *args, repos=repos):
                    if flag == "--repo-list":
                        return repos
                    if flag == "--verbose":
                        return ARCH_SIGNATURES
                    return f"Server = https://geo.mirror.pkgbuild.com/{args[0]}/os/x86_64\n"

                with self.subTest(repos=repos), patch.dict(manager.__globals__, {"probe": probe}):
                    self.assertEqual(manager(), expected)

    def test_arch_id_like_checks_resolved_servers_and_cache(self):
        manager = self.helper["manager"]
        official = "Server = https://geo.mirror.pkgbuild.com/extra/os/x86_64"
        with patch("platform.freedesktop_os_release", return_value={"ID": "derived", "ID_LIKE": "linux arch"}):
            for extra, expected in (
                (official, "arch"),
                ("Server = https://example.invalid/extra/os/x86_64", "arch-external"),
                (official + "\nCacheServer = https://example.invalid/arch", "arch-external"),
                (official.replace("/extra/", "/core/"), "arch-external"),
                ("", "arch-external"),
            ):
                with self.subTest(extra=extra), patch.dict(manager.__globals__, {
                    "available": lambda path: path == "/usr/bin/pacman",
                    "probe": Mock(side_effect=[
                        "core\nextra\n", ARCH_SIGNATURES,
                        "Server = https://geo.mirror.pkgbuild.com/core/os/x86_64\n", extra,
                    ]),
                }):
                    self.assertEqual(manager(), expected)

    def test_arch_requires_signature_checks_and_the_builtin_downloader(self):
        manager = self.helper["arch_manager"]
        core = "Server = https://geo.mirror.pkgbuild.com/core/os/x86_64\n"
        extra = "Server = https://geo.mirror.pkgbuild.com/extra/os/x86_64\n"
        for global_policy, repo_policy, expected in (
            (ARCH_SIGNATURES, "", "arch"),
            (ARCH_SIGNATURES + "XferCommand = \n", ARCH_SIGNATURES, "arch"),
            (ARCH_SIGNATURES + "XferCommand = /usr/bin/false\n", "", "arch-external"),
            ("", "", "arch-external"),
            (ARCH_SIGNATURES.replace("PackageRequired", "PackageNever"), ARCH_SIGNATURES, "arch-external"),
            (ARCH_SIGNATURES.replace("DatabaseRequired", "DatabaseOptional"), "", "arch-external"),
            (ARCH_SIGNATURES, ARCH_SIGNATURES.replace("DatabaseRequired", "DatabaseNever"), "arch-external"),
            (ARCH_SIGNATURES, ARCH_SIGNATURES.replace("PackageRequired", "PackageOptional"), "arch-external"),
        ):
            def probe(_executable, flag, *args, global_policy=global_policy, repo_policy=repo_policy):
                if flag == "--repo-list":
                    return "core\nextra\n"
                if flag == "--verbose":
                    return global_policy
                settings = core if args[0] == "core" else extra + repo_policy
                return "\n".join(line for line in settings.splitlines() if line.split(" =", 1)[0] in args[2:])

            with self.subTest(global_policy=global_policy, repo_policy=repo_policy), patch.dict(manager.__globals__, {
                "probe": probe,
            }), patch("platform.freedesktop_os_release", return_value={"ID": "arch"}):
                self.assertEqual(manager(), expected)

    def test_fedora_checks_effective_enabled_sources_without_using_repo_ids(self):
        manager = self.helper["manager"]
        base = "https://mirrors.fedoraproject.org/metalink?repo="
        rawhide = (
            '======== "renamed" repository configuration: ========\n'
            f"enabled = 1\nmetalink = {base}rawhide&arch=x86_64\npkg_gpgcheck = 1\nsslverify = 1\n"
        )
        copr = '======== "copr" repository configuration: ========\nenabled = 0\nbaseurl = https://example.invalid\n'
        with (
            patch("platform.freedesktop_os_release", return_value={"ID": "fedora"}),
            patch.dict(manager.__globals__, {"available": lambda path: path == "/usr/bin/dnf"}),
        ):
            for configuration, expected in (
                (rawhide, "fedora"),
                (rawhide.replace("rawhide", "updates-released-f45") + copr, "fedora"),
                (rawhide + copr.replace("enabled = 0", "enabled = 1"), "fedora-external"),
                (rawhide.replace(base, "https://example.invalid/?repo="), "fedora-external"),
                (rawhide.replace("rawhide", "epel-10"), "fedora-external"),
                (rawhide + "baseurl = https://example.invalid\n", "fedora-external"),
                (rawhide.replace("pkg_gpgcheck = 1", "pkg_gpgcheck = 0"), "fedora-external"),
                ("", ""),
            ):
                with self.subTest(configuration=configuration), patch.dict(manager.__globals__, {
                    "probe": Mock(return_value=configuration + "[]" if configuration else ""),
                }):
                    self.assertEqual(manager(), expected)

    def test_capabilities_check_installed_mesa_and_allow_slow_timezone_listing(self):
        capabilities = self.helper["capabilities"]
        process = FakeRun({
            ("/usr/bin/lspci", "-mm", "-nn"):
                (0, '01:00.0 "VGA compatible controller [0300]" "AMD [1002]" "Radeon [cccc]"\n'),
            ("/usr/bin/systemctl", "is-enabled", "sshd.socket"): (4, "not-found\n"),
            ("/usr/bin/systemctl", "is-active", "sshd.service"): (0, "active\n"),
            ("/usr/bin/rpm", "-q", "mesa-dri-drivers"): (0, "mesa-dri-drivers-25.3.0-1.fc45.x86_64\n"),
            ("/usr/bin/timedatectl", "--no-pager", "list-timezones"): (0, "UTC\n"),
        })
        with patch.dict(capabilities.__globals__, {
            "manager": lambda: "fedora", "distribution": lambda: "fedora", "available": Mock(),
            "ssh_system": lambda: "fedora", "subprocess": process.module(),
            "flathub_scope": lambda: None, "package_context": lambda _installing: None,
        }):
            caps = capabilities()
        self.assertEqual(caps["distribution"], "fedora")
        self.assertTrue(caps["native_installer"])
        self.assertFalse(caps["aur_supported"])
        self.assertTrue(caps["mesa_installed"])
        self.assertEqual(caps["zones"], ["UTC"])
        self.assertTrue(caps["ssh"]["installed"])
        self.assertIs(caps["ssh"]["active"], True)
        self.assertIn(("/usr/bin/systemctl", "is-active", caps["ssh"]["unit"]),
                      [args for args, _kwargs in process.calls])
        timezone = next(kwargs for args, kwargs in process.calls
                        if args == ("/usr/bin/timedatectl", "--no-pager", "list-timezones"))
        self.assertEqual(timezone["timeout"], 8)

    def test_capabilities_without_sshd_keep_the_service_state_unprobed(self):
        capabilities = self.helper["capabilities"]
        process = FakeRun()
        with patch.dict(capabilities.__globals__, {
            "manager": lambda: "", "distribution": lambda: "", "available": lambda _path: False,
            "subprocess": process.module(), "ssh_system": lambda: "fedora",
            "flathub_scope": lambda: None, "package_context": lambda _installing: None,
        }):
            caps = capabilities()
        self.assertIs(caps["ssh"]["installed"], False)
        self.assertIs(caps["ssh"]["active"], False)
        self.assertFalse([args for args, _kwargs in process.calls if args[:1] == ("/usr/bin/systemctl",)])

    def test_capabilities_keep_an_unreadable_ssh_state_unknown(self):
        capabilities = self.helper["capabilities"]
        socket = ("/usr/bin/systemctl", "is-enabled", "sshd.socket")
        service = ("/usr/bin/systemctl", "is-active", "sshd.service")
        for outputs, expected in (
            ({socket: (4, "not-found\n"), service: (1, "")}, None),
            ({socket: (4, "not-found\n"), service: (3, "inactive\n")}, False),
        ):
            with self.subTest(expected=expected), patch.dict(capabilities.__globals__, {
                "manager": lambda: "", "distribution": lambda: "fedora", "available": lambda _path: True,
                "subprocess": FakeRun(outputs).module(), "ssh_system": lambda: "fedora",
                "flathub_scope": lambda: None, "package_context": lambda _installing: None,
            }):
                self.assertIs(capabilities()["ssh"]["active"], expected)

    def test_ssh_server_maps_the_unit_the_state_and_the_sudo_command(self):
        ssh_unit = self.helper["ssh_unit"]
        self.assertEqual([ssh_unit(system) for system in ("fedora", "arch", "")],
                         ["sshd.service", "sshd.service", "sshd.service"])
        ssh_state = self.helper["ssh_state"]
        self.assertIs(ssh_state("active\n"), True)
        for output in ("inactive\n", "failed\n", "activating\n", "active\nactive"):
            with self.subTest(output=output):
                self.assertIs(ssh_state(output), False)
        for output in ("", " \n", "\n"):
            with self.subTest(output=output):
                self.assertIsNone(ssh_state(output))
        ssh_socket_present = self.helper["ssh_socket_present"]
        for output in ("enabled\n", "disabled\n", "static\n"):
            with self.subTest(output=output):
                self.assertIs(ssh_socket_present(output), True)
        self.assertIs(ssh_socket_present("not-found\n"), False)
        for output in ("", " \n", "\n"):
            with self.subTest(output=output):
                self.assertIsNone(ssh_socket_present(output))
        toggle = self.helper["ssh_toggle_command"]
        sudo = ["/usr/bin/sudo", "--", "/usr/bin/systemctl"]
        both = ["sshd.service", "sshd.socket"]
        for system, enable, socket, expected in (
            ("fedora", True, True, [*sudo, "enable", "--now", "sshd.service"]),
            ("arch", True, True, [*sudo, "enable", "--now", "sshd.service"]),
            ("fedora", False, True, [*sudo, "disable", "--now", *both]),
            ("arch", False, True, [*sudo, "disable", "--now", *both]),
            ("arch", False, False, [*sudo, "disable", "--now", "sshd.service"]),
        ):
            with self.subTest(system=system, enable=enable, socket=socket):
                self.assertEqual(toggle(system, enable, socket), expected)
        self.assertEqual(self.helper["ssh_package"](""), "openssh-server")
        self.assertEqual(self.helper["ssh_package"]("arch"), "openssh")
        self.assertEqual(self.helper["ssh_package"]("fedora"), "openssh-server")

    def test_ssh_system_follows_id_and_id_like_and_defaults_for_unknown(self):
        ssh_system = self.helper["ssh_system"]
        for release, expected in (
            ({"ID": "fedora"}, "fedora"),
            ({"ID": "arch"}, "arch"),
            ({"ID": "manjaro", "ID_LIKE": "arch"}, "arch"),
            ({"ID": "ubuntu"}, ""),
            ({"ID": "linuxmint", "ID_LIKE": "ubuntu debian"}, ""),
            ({"ID": "rocky", "ID_LIKE": "rhel centos fedora"}, "fedora"),
            ({"ID": "gentoo"}, ""),
            ({}, ""),
        ):
            with self.subTest(release=release), \
                    patch("platform.freedesktop_os_release", return_value=release):
                self.assertEqual(ssh_system(), expected)

    def test_ssh_server_status_counts_the_socket_and_reports_unknown(self):
        status = self.helper["ssh_server_status"]
        socket = ("/usr/bin/systemctl", "is-enabled", "sshd.socket")
        service = ("/usr/bin/systemctl", "is-active", "sshd.service")
        listening = ("/usr/bin/systemctl", "is-active", "sshd.socket")
        for outputs, expected in (
            ({socket: (0, "enabled\n"), listening: (0, "active\n"), service: (3, "inactive\n")}, (True, True)),
            ({socket: (0, "enabled\n"), listening: (3, "inactive\n"), service: (3, "failed\n")}, (False, False)),
            ({socket: (1, "disabled\n"), listening: (3, "inactive\n"), service: (3, "inactive\n")}, (False, False)),
            ({socket: (1, ""), listening: (0, "active\n"), service: (0, "active\n")}, (True, True)),
            ({socket: (4, "not-found\n"), service: (3, "inactive\n")}, (False, False)),
            ({socket: (1, ""), listening: (1, ""), service: (1, "")}, (False, None)),
            ({socket: (0, "enabled\n"), listening: (1, ""), service: (1, "")}, (False, None)),
            ({socket: (0, "enabled\n"), listening: (0, "active\n"), service: (1, "")}, (True, True)),
            # A stopped socket says nothing about an unreadable service.
            ({socket: (1, "disabled\n"), listening: (3, "inactive\n"), service: (1, "")}, (False, None)),
            # An unreadable socket never counts as stopped; an active service still does.
            ({socket: (0, "enabled\n"), listening: (1, ""), service: (3, "inactive\n")}, (False, None)),
            ({socket: (0, "enabled\n"), listening: (0, ""), service: (3, "inactive\n")}, (False, None)),
            ({socket: (0, "enabled\n"), listening: (1, ""), service: (0, "active\n")}, (False, True)),
            ({socket: (1, ""), listening: (1, ""), service: (3, "inactive\n")}, (False, None)),
            ({socket: (1, ""), listening: (4, "inactive\n"), service: (3, "inactive\n")}, (False, False)),
        ):
            with (
                self.subTest(outputs=outputs),
                patch.dict(status.__globals__, {"subprocess": FakeRun(outputs).module()}),
            ):
                self.assertEqual(status("fedora"), expected)

    def test_probe_reads_the_state_from_the_exit_codes_of_inactive_units(self):
        probe = self.helper["probe"]
        status = self.helper["ssh_server_status"]
        # systemctl exits 3 for an inactive service, 1 for a disabled unit file and 4 for a
        # unit it does not know: the state travels in its stdout, so the probe accepts those.
        process = FakeRun({
            ("/usr/bin/systemctl", "is-enabled", "sshd.socket"): (1, "disabled\n"),
            ("/usr/bin/systemctl", "is-active", "sshd.service"): (3, "inactive\n"),
            ("/usr/bin/systemctl", "is-active", "sshd.socket"): (3, "inactive\n"),
        })
        with patch.dict(status.__globals__, {"subprocess": process.module()}):
            self.assertEqual(status("fedora"), (False, False))
        self.assertEqual([args for args, _kwargs in process.calls if args[1] == "is-active"],
                         [("/usr/bin/systemctl", "is-active", "sshd.service"),
                          ("/usr/bin/systemctl", "is-active", "sshd.socket")])
        failing = FakeRun({("tool",): (3, "output\n")})
        with patch.dict(probe.__globals__, {"subprocess": failing.module()}):
            self.assertEqual(probe("tool", accepted_exit_codes=(0, 3)), "output\n")
            self.assertEqual(probe("tool"), "")

    def test_ssh_server_action_offers_the_package_or_confirms_the_toggle(self):
        action = self.helper["execute_ssh_server"]
        globals_ = action.__globals__
        install = Mock(return_value=7)
        with patch.dict(globals_, {"available": lambda _path: False, "ssh_system": lambda: "fedora",
                                   "package_context": lambda _installing: ("pkg", ()),
                                   "execute_packages": install}):
            self.assertEqual(action(""), 7)
            self.assertEqual(action("x"), 2)
        install.assert_called_once_with("install-packages", ["openssh-server"])
        socket = ("/usr/bin/systemctl", "is-enabled", "sshd.socket")
        unit_probe = ("/usr/bin/systemctl", "is-active", "sshd.service")
        service = ("/usr/bin/systemctl", "is-active", "sshd.service")
        listening = ("/usr/bin/systemctl", "is-active", "sshd.socket")
        sudo = ["/usr/bin/sudo", "--", "/usr/bin/systemctl"]
        absent = {socket: (4, "not-found\n")}
        stop_both = [*sudo, "disable", "--now", "sshd.service", "sshd.socket"]

        def translate(key, **args):
            return key + (f" {args['port']}" if "port" in args else "")

        # After the install the action offers to activate the server and shows the port notice.
        confirm, process = Mock(return_value=0), FakeRun({**absent, unit_probe: (3, "inactive\n")})
        with patch.dict(globals_, {"available": lambda _path: False, "ssh_system": lambda: "fedora",
                                   "package_context": lambda _installing: ("pkg", ()),
                                   "execute_packages": Mock(return_value=0),
                                   "subprocess": process.module(), "ssh_ports": lambda: ("2222",),
                                   "confirm_command": confirm, "t": translate}):
            self.assertEqual(action(""), 0)
            command, shown, source, recheck = confirm.call_args.args
            self.assertEqual((command, shown, source),
                             ([*sudo, "enable", "--now", "sshd.service"], "startmenu.ssh_enable",
                              "startmenu.source_local"))
            self.assertEqual(confirm.call_args.kwargs,
                             {"warning": "startmenu.ssh_warning", "warning_args": {"port": "2222"}})
            self.assertEqual(recheck(), command)
            process.outputs[unit_probe] = [(0, "active\n")]
            self.assertIsNone(recheck())
        # The package may start the server right away: then only the notice is shown.
        confirm, process = Mock(), FakeRun({**absent, unit_probe: (0, "active\n")})
        with patch.dict(globals_, {"available": lambda _path: False, "ssh_system": lambda: "fedora",
                                   "package_context": lambda _installing: ("pkg", ()),
                                   "execute_packages": Mock(return_value=0),
                                   "subprocess": process.module(), "ssh_ports": lambda: ("2222",),
                                   "confirm_command": confirm, "t": translate}), \
                patch("sys.stdout", io.StringIO()) as out:
            self.assertEqual(action(""), 0)
        confirm.assert_not_called()
        self.assertIn("startmenu.ssh_warning 2222", out.getvalue())
        # An active socket fixes the port by itself: sshd_config is not read for the notice.
        confirm, ports = Mock(), Mock(return_value=("2222",))
        process = FakeRun({socket: (1, "disabled\n"), listening: (0, "active\n"),
                           service: (3, "inactive\n")})
        with patch.dict(globals_, {"available": lambda _path: False, "ssh_system": lambda: "fedora",
                                   "package_context": lambda _installing: ("pkg", ()),
                                   "execute_packages": Mock(return_value=0),
                                   "subprocess": process.module(), "ssh_ports": ports,
                                   "confirm_command": confirm, "t": translate}), \
                patch("sys.stdout", io.StringIO()) as out:
            self.assertEqual(action(""), 0)
        confirm.assert_not_called()
        ports.assert_not_called()
        self.assertEqual(out.getvalue().strip(), "startmenu.ssh_warning_unknown")
        # An unreadable configuration drops the port claim from the notice.
        confirm, process = Mock(return_value=0), FakeRun({**absent, service: (3, "inactive\n")})
        with patch.dict(globals_, {"available": lambda _path: True, "ssh_system": lambda: "fedora",
                                   "subprocess": process.module(), "ssh_ports": lambda: None,
                                   "confirm_command": confirm, "t": translate}):
            self.assertEqual(action(""), 0)
        self.assertEqual(confirm.call_args.kwargs,
                         {"warning": "startmenu.ssh_warning_unknown", "warning_args": {}})
        for outputs, argv, label, warning in (
            ({**absent, service: (3, "inactive\n")}, [*sudo, "enable", "--now", "sshd.service"],
             "startmenu.ssh_enable", "startmenu.ssh_warning"),
            # Without a socket unit, naming it would make systemctl fail.
            ({**absent, service: (0, "active\n")}, [*sudo, "disable", "--now", "sshd.service"],
             "startmenu.ssh_disable", ""),
            ({socket: (0, "enabled\n"), listening: (0, "active\n"), service: (3, "inactive\n")},
             stop_both, "startmenu.ssh_disable", ""),
            # A stopped or unreadable socket is disabled too: it could open the port later.
            ({socket: (1, "disabled\n"), listening: (3, "inactive\n"), service: (0, "active\n")},
             stop_both, "startmenu.ssh_disable", ""),
            ({socket: (1, ""), listening: (1, ""), service: (0, "active\n")},
             stop_both, "startmenu.ssh_disable", ""),
            ({socket: (1, "disabled\n"), listening: (3, "inactive\n"), service: (3, "failed\n")},
             [*sudo, "enable", "--now", "sshd.service"], "startmenu.ssh_enable", "startmenu.ssh_warning"),
        ):
            confirm, process = Mock(return_value=0), FakeRun(outputs)
            with self.subTest(outputs=outputs), patch.dict(globals_, {
                "available": lambda _path: True, "ssh_system": lambda: "fedora",
                "subprocess": process.module(), "ssh_ports": lambda: ("2222",),
                "confirm_command": confirm, "t": translate,
            }):
                self.assertEqual(action(""), 0)
                command, shown, source, recheck = confirm.call_args.args
                self.assertEqual((command, shown, source), (argv, label, "startmenu.source_local"))
                self.assertEqual(confirm.call_args.kwargs.get("warning"), warning)
                if warning:
                    self.assertEqual(confirm.call_args.kwargs.get("warning_args"), {"port": "2222"})
                # The prompt re-reads the state and refuses when someone else already reached it.
                self.assertEqual(recheck(), command)
                state = (0, "active\n") if label == "startmenu.ssh_enable" else (3, "inactive\n")
                process.outputs.update({service: [state], listening: [state]})
                self.assertIsNone(recheck())
                # A state that can no longer be read refuses as well.
                process.outputs.update({service: [(1, "")], listening: [(1, "")]})
                self.assertIsNone(recheck())

    def test_ssh_server_action_stops_when_the_installation_is_declined(self):
        action = self.helper["execute_ssh_server"]
        install, confirm, process = Mock(return_value=None), Mock(), FakeRun()
        with patch.dict(action.__globals__, {
            "available": lambda _path: False, "ssh_system": lambda: "fedora",
            "package_context": lambda _installing: ("pkg", ()), "execute_packages": install,
            "confirm_command": confirm, "subprocess": process.module(),
            "ssh_ports": lambda: ("22",), "t": lambda key, **_args: key,
        }):
            self.assertIsNone(action(""))
        install.assert_called_once_with("install-packages", ["openssh-server"])
        confirm.assert_not_called()
        self.assertEqual(process.calls, [])

    def test_ssh_server_action_explains_missing_install_support_and_unknown_systems(self):
        action = self.helper["execute_ssh_server"]
        messages = {}

        def translate(key, **args):
            messages[key] = args
            return key

        install, confirm = Mock(), Mock()
        with patch.dict(action.__globals__, {
            "available": lambda _path: False, "ssh_system": lambda: "fedora",
            "package_context": lambda _installing: None, "execute_packages": install,
            "confirm_command": confirm, "t": translate,
        }), patch("sys.stdout", io.StringIO()) as out:
            self.assertEqual(action(""), 1)
        install.assert_not_called()
        confirm.assert_not_called()
        self.assertIn("startmenu.ssh_install_unsupported", out.getvalue())
        self.assertEqual(messages["startmenu.ssh_install_unsupported"], {"package": "openssh-server"})
        with patch.dict(action.__globals__, {"ssh_system": lambda: "", "t": translate}), \
                patch("sys.stdout", io.StringIO()) as out:
            self.assertEqual(action(""), 1)
        self.assertIn("startmenu.ssh_system_unknown", out.getvalue())

    def test_ssh_ports_follow_the_includes_and_default_to_the_ssh_default(self):
        ports = self.helper["ssh_ports"]
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            config = directory / "sshd_config"
            config.write_text("# Port 23\nInclude sshd_config.d/*.conf\nPort 2222\n")
            (directory / "sshd_config.d/extra").mkdir(parents=True)
            (directory / "sshd_config.d/00-extra.conf").write_text("Include sshd_config.d/extra/*.conf\n")
            (directory / "sshd_config.d/extra/ports.conf").write_text("Port 2200\n#Port 2201\nPort 2200\n")
            (directory / "sshd_config.d/50-cloud.conf").write_text("Port 2222\n")
            self.assertEqual(ports(str(config)), ("2200", "2222"))
            config.write_text("ListenAddress 0.0.0.0\n")
            self.assertEqual(ports(str(config)), ("22",))
            self.assertIsNone(ports(str(directory / "missing.conf")))

    def test_ssh_server_action_re_reads_a_failed_probe_instead_of_offering_the_toggle(self):
        action = self.helper["execute_ssh_server"]
        globals_ = action.__globals__
        service = ("/usr/bin/systemctl", "is-active", "sshd.service")
        socket = ("/usr/bin/systemctl", "is-enabled", "sshd.socket")
        listening = ("/usr/bin/systemctl", "is-active", "sshd.socket")
        absent = {socket: (4, "not-found\n")}
        # The first state probe fails and the re-read finds the server running: "Desactivar".
        confirm, process = Mock(return_value=0), FakeRun({**absent, service: [(1, ""), (0, "active\n")]})
        with patch.dict(globals_, {"available": lambda _path: True, "ssh_system": lambda: "fedora",
                                   "subprocess": process.module(), "ssh_ports": lambda: ("22",),
                                   "confirm_command": confirm, "t": lambda key, **_args: key}):
            self.assertEqual(action(""), 0)
        self.assertEqual(confirm.call_args.args[1], "startmenu.ssh_disable")
        self.assertEqual(len([args for args, _kwargs in process.calls
                              if args[:2] == ("/usr/bin/systemctl", "is-active")]), 2)
        # Still unknown: the action reports it instead of labeling the toggle "Activar".
        confirm, process = Mock(), FakeRun({**absent, service: (1, "")})
        with patch.dict(globals_, {"available": lambda _path: True, "ssh_system": lambda: "fedora",
                                   "subprocess": process.module(), "ssh_ports": lambda: ("22",),
                                   "confirm_command": confirm, "t": lambda key, **_args: key}), \
                patch("sys.stdout", io.StringIO()) as out:
            self.assertEqual(action(""), 1)
        confirm.assert_not_called()
        self.assertIn("startmenu.maintenance_unavailable", out.getvalue())
        self.assertEqual(len([args for args, _kwargs in process.calls
                              if args[:2] == ("/usr/bin/systemctl", "is-active")]), 2)
        # The socket exists but cannot be read and the service is stopped: unknown, not "Activar".
        confirm = Mock()
        process = FakeRun({socket: (0, "enabled\n"), listening: (1, ""), service: (3, "inactive\n")})
        with patch.dict(globals_, {"available": lambda _path: True, "ssh_system": lambda: "fedora",
                                   "subprocess": process.module(), "ssh_ports": lambda: ("22",),
                                   "confirm_command": confirm, "t": lambda key, **_args: key}), \
                patch("sys.stdout", io.StringIO()) as out:
            self.assertEqual(action(""), 1)
        confirm.assert_not_called()
        self.assertIn("startmenu.maintenance_unavailable", out.getvalue())

    def test_run_dispatches_the_ssh_server_entry(self):
        main = self.helper["main"]
        confirm, process = Mock(return_value=0), FakeRun({
            ("/usr/bin/systemctl", "is-enabled", "sshd.socket"): (4, "not-found\n"),
            ("/usr/bin/systemctl", "is-active", "sshd.service"): (3, "inactive\n"),
        })
        with patch("os.geteuid", return_value=1000), patch("builtins.input", return_value=""), \
                patch.dict(main.__globals__, {"available": lambda _path: True, "ssh_system": lambda: "fedora",
                                             "subprocess": process.module(), "ssh_ports": lambda: ("22",),
                                             "confirm_command": confirm}), \
                patch("sys.stdout", io.StringIO()):
            self.assertEqual(main(["run", "es", "ssh-server", ""]), 0)
            self.assertEqual(confirm.call_args.args[:3], (["/usr/bin/sudo", "--", "/usr/bin/systemctl",
                                                           "enable", "--now", "sshd.service"],
                                                          "Activar servidor SSH", "startmenu.source_local"))
            self.assertEqual(main(["run", "es", "ssh-server", "x"]), 2)
            self.assertEqual(confirm.call_count, 1)
        self.assertEqual(self.helper["main"](["run", "es", "nothing", ""]), 2)

    def test_capabilities_expose_neutral_installer_flags_by_distribution(self):
        capabilities = self.helper["capabilities"]
        for distro, expected_native, expected_aur in (
            ("fedora", True, False),
            ("arch", True, True),
            ("", False, False),
        ):
            with self.subTest(distribution=distro), patch.dict(capabilities.__globals__, {
                "manager": lambda d=distro: d, "distribution": lambda d=distro: d,
                "available": lambda _path: False, "probe": lambda *_args, **_kwargs: "",
                "flathub_scope": lambda: None, "package_context": lambda _installing: None,
            }):
                caps = capabilities()
            self.assertIs(caps["native_installer"], expected_native)
            self.assertIs(caps["aur_supported"], expected_aur)

    def test_terminal_launches_foot_in_a_user_unit_with_explicit_arguments(self):
        qml = (MODULE.parents[1] / "core/MaintenanceService.qml").read_text(encoding="utf-8")
        self.assertRegex(qml, r'terminal\.command = \["/usr/bin/systemd-run", "--user", "--collect", '
                              r'"--expand-environment=no",\s*"-p", "Type=exec", '
                              r'\.\.\.\(files \? \["-p", "ExitType=cgroup"\] : \[\]\), \.\.\.session, "--", \.\.\.args\]')
        # Closing the file manager must not kill the terminal it opened.
        self.assertRegex(qml, r'gtk-appearance\.py"\), "files", "computer:///"\], true\);')
        panel = (MODULE / "Panel.qml").read_text(encoding="utf-8")
        self.assertIn('I18n.t(recommended.incomplete ? "startmenu.default_complete" : "startmenu.default_install",',
                      panel)
        self.assertIn('const command = ThemedTerminal.maintenance(action, Theme, I18n);', qml)
        self.assertRegex(qml, r'launch\(\[\.\.\.command, "--",\s*'
                              r'"/usr/bin/python3", "-B", helper, entrypoint, I18n\.selectedLanguage, action, value\]')

    def test_window_close_buttons_have_localized_names_and_keyboard_activation(self):
        ui = (ROOT / "shell/ui/IconButton.qml").read_text(encoding="utf-8")
        for binding in ("activeFocusOnTab: !staticDisplay", "Accessible.name:", "Accessible.onPressAction:",
                        "Keys.onPressed:", "Theme.controlFill(button)"):
            self.assertIn(binding, ui)

        for name, handler in (
            ("PackageWindow", "window.visible = false"),
            ("ExeSavesWindow", "window.close()"),
            ("WindowsSetupWindow", "window.close()"),
            ("ModuleManagerWindow", "window.close()"),
            ("SpeedTestView", "view.closeRequested()"),
        ):
            with self.subTest(window=name):
                source = (ROOT / f"shell/core/{name}.qml").read_text(encoding="utf-8")
                self.assertRegex(source, r'CloseButton \{\s+'
                                 r'description: (?:Core\.)?I18n\.t\("common\.close_window"\)\s+'
                                 + r'onClicked: ' + re.escape(handler))

        for lang, label in (("es", "Cerrar ventana"), ("en", "Close window")):
            with self.subTest(language=lang):
                translations = json.loads((ROOT / f"i18n/{lang}.json").read_text(encoding="utf-8"))
                self.assertEqual(translations["common.close_window"], label)

        # Run the button's own key handler and the function it calls: what each key does, also
        # when it auto-repeats, not just that a handler exists.
        node = shutil.which("node")
        if node is None:
            self.skipTest("node requerido")
        handler = re.search(r"\n    Keys\.onPressed: event => \{\n(.*?)\n    \}\n", ui, re.DOTALL)
        self.assertIsNotNone(handler)
        press = re.search(r"\n    function pressKey\(event: var\): void \{\n(.*?)\n    \}\n",
                          ui, re.DOTALL)
        self.assertIsNotNone(press)
        script = r"""
const Qt = {Key_Space: 0x20, Key_Return: 0x01000004, Key_Enter: 0x01000005, Key_A: 0x41};
const handler = new Function('event', 'Qt', 'usable', 'ignoreAutoRepeat', 'clicked',
    'function pressKey(event) {\n' + process.argv[2] + '\n}\n' + process.argv[1]);
const result = {};
for (const name of Object.keys(Qt)) {
    for (const usable of [true, false]) {
        for (const ignore of [true, false]) {
            for (const repeat of [true, false]) {
                const event = {key: Qt[name], accepted: false, isAutoRepeat: repeat};
                let clicks = 0;
                handler(event, Qt, usable, ignore, () => clicks++);
                result[`${name} ${usable} ${ignore} ${repeat}`] = [clicks, event.accepted];
            }
        }
    }
}
console.log(JSON.stringify(result));
"""
        run = subprocess.run(  # noqa: S603 - resolved node, fixed script, code from this repository
            [node, "-e", script, handler.group(1), press.group(1)],
            capture_output=True, text=True, timeout=10, check=False,
        )
        self.assertEqual(run.returncode, 0, run.stderr)
        expected = {}
        for key in ("Key_Space", "Key_Return", "Key_Enter", "Key_A"):
            for interactive in (True, False):
                for ignore in (True, False):
                    for repeat in (True, False):
                        activates = key != "Key_A"
                        clicks = int(activates and interactive and not (ignore and repeat))
                        case = " ".join([key, *(str(flag).lower()
                                                for flag in (interactive, ignore, repeat))])
                        expected[case] = [clicks, activates]
        self.assertEqual(json.loads(run.stdout), expected)

    def test_terminal_titles_cover_maintenance_actions_in_both_languages(self):
        node = shutil.which("node")
        if node is None:
            self.skipTest("node requerido")
        source = ROOT / "shell/core/ThemedTerminal.js"
        actions = sorted(self.helper["ACTIONS"].keys() - {"system-information", "task-manager"})
        script = r"""
const fs = require('node:fs');
const vm = require('node:vm');
const terminal = vm.createContext({});
vm.runInContext(fs.readFileSync(process.argv[1], 'utf8').replace(/^\.pragma library/, ''), terminal);
const actions = JSON.parse(process.argv[2]);
const messages = JSON.parse(fs.readFileSync(process.argv[3], 'utf8'));
const i18n = {t(key) {
    if (!Object.hasOwn(messages, key)) throw new Error(`Missing translation: ${key}`);
    return messages[key];
}};
const theme = {fontFamily: 'DejaVu Sans Mono', bodyFontSize: 14};
console.log(JSON.stringify(actions.map(action => terminal.maintenance(action, theme, i18n))));
"""
        for lang, install, update in (("es", "Instalar", "Actualizar"), ("en", "Install", "Update")):
            with self.subTest(language=lang):
                result = subprocess.run(  # noqa: S603 - resolved Node and fixed local test script
                    [node, "-e", script, str(source), json.dumps(actions), str(ROOT / f"i18n/{lang}.json")],
                    capture_output=True, text=True, timeout=10, check=False,
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                for action, argv in zip(actions, json.loads(result.stdout), strict=True):
                    self.assertEqual(argv[:4], ["/usr/bin/foot", "-a", f"swayshell-maintenance-{action}", "-T"])
                    self.assertTrue(argv[4])
                    # Reviewing an AUR recipe scrolls back, whatever history foot.ini keeps.
                    self.assertEqual("scrollback.lines=10000" in argv, action == "install-aur")
                    if action == "install-mise":
                        self.assertEqual(argv[4], f"{install} · mise")
                    elif action == "update-mise":
                        self.assertEqual(argv[4], f"{update} · {'Herramientas' if lang == 'es' else 'Tools'}")

    def test_probe_cli_outputs_json_even_when_optional_tools_fail(self):
        # The file runs as a script (its __main__ entry, main() and the SIGTERM handler included) and every
        # program it asks, including the lsblk of the disks and the git of the update, fails: the real ones
        # would make the result depend on, and write in, the profile of whoever runs the tests. The files the
        # probe reads (installed packages, desktop entries) still come from this machine.
        # main() would put its own SIGTERM handler (it exits with 143) in the place of the one of the test
        # package, and a SIGTERM in that window would be taken by assertRaises(SystemExit) as the end of the
        # probe: the run would fail but go on. The handler is only recorded, never installed. The one call that
        # goes through is the restore of the default action (SIG_DFL): the handler of the test package makes it
        # when a SIGTERM arrives in that window, and recording it would raise the signal again until Python
        # stops it with a RecursionError.
        installed = []
        real_signal = signal.signal

        def record_signal(number, handler):
            if handler == signal.SIG_DFL:
                return real_signal(number, handler)
            installed.append((number, handler))
            return "previous"

        process = FakeRun(default=(1, ""))
        script = str(MODULE / "maintenance.py")
        with patch.object(subprocess, "run", process), patch.object(sys, "argv", [script, "probe"]), \
                patch.object(signal, "signal", side_effect=record_signal), \
                patch("sys.stdout", new_callable=io.StringIO) as output, \
                self.assertRaises(SystemExit) as leaving:
            runpy.run_path(script, run_name="__main__")
        self.assertEqual(leaving.exception.code, 0)
        self.assertEqual([(number, getattr(handler, "__name__", handler)) for number, handler in installed],
                         [(signal.SIGTERM, "terminate"), (signal.SIGTERM, "previous")])
        self.assertTrue(process.calls)  # the questions went to the fake
        capabilities = json.loads(output.getvalue())
        self.assertIsInstance(capabilities["zones"], list)
        self.assertIsInstance(capabilities["gpus"], list)
        self.assertIsInstance(capabilities["terminal"], bool)
        self.assertIsInstance(capabilities["native_installer"], bool)
        self.assertIsInstance(capabilities["aur_supported"], bool)
        self.assertEqual(list(capabilities["ai"]),
                         ["antigravity", "claude", "grok", "codex", "hermes", "chatgpt", "opencode", "pi"])

    def test_recommended_apps_register_only_supported_types_and_seed_preserves_defaults(self):
        seed = self.helper["set_recommended"]
        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        existing = directory / "mimeapps.list"
        existing.write_text("[Default Applications]\ninode/directory=existing.desktop;\n")
        for role, desktop_id, categories, declared, expected in (
            ("editor", "org.xfce.mousepad.desktop", ["TextEditor"],
             ["text/plain", "text/html", "text/markdown", "application/json"],
             ["text/plain", "application/json", "text/markdown"]),
            ("images", "imv.desktop", ["Graphics", "Viewer"],
             ["image/png", "image/jpeg", "image/*", "text/plain"], ["image/jpeg", "image/png"]),
            ("video", "mpv.desktop", ["Player"],
             ["video/mp4", "video/x-matroska", "audio/mpeg"], ["video/mp4", "video/x-matroska"]),
        ):
            app = {"id": desktop_id, "categories": categories, "mime": declared}

            def register(args, env, *, required, desktop_id=desktop_id, expected=expected):
                self.assertTrue(required)
                self.assertEqual(args, ["/usr/bin/xdg-mime", "default", desktop_id, *expected])
                path = Path(env["XDG_CONFIG_HOME"]) / "mimeapps.list"
                self.assertNotEqual(path, existing)
                with path.open("a") as stream:
                    for mime in expected:
                        stream.write(f"{mime}={desktop_id};\n")

            with self.subTest(role=role), patch.dict(seed.__globals__, {
                "xdg_environment": lambda: {"XDG_CONFIG_HOME": str(directory)},
                "discover": Mock(return_value=[app]), "xdg": register,
                "current_default": Mock(side_effect=["existing.desktop", ""]),
            }):
                original = existing.read_bytes()
                self.assertEqual(seed(role, "en", only_missing=True), 0)
                self.assertEqual(existing.read_bytes(), original)
                self.assertEqual(seed(role, "en", only_missing=True), 0)
                for mime in expected:
                    self.assertIn(f"{mime}={desktop_id};", existing.read_text())
        self.assertIn("inode/directory=existing.desktop;", existing.read_text())

    def test_arch_umu_install_uses_only_the_confirmed_floating_terminal(self):
        main = self.helper["main"]
        expected = ["/usr/bin/sudo", "--", "/usr/bin/pacman", "-S", "--noconfirm", "--", "umu-launcher"]
        for entrypoint, foot, answer, should_run in (
            ("run", True, "yes", False), ("run-floating", False, "yes", False),
            ("run-floating", True, "no", False), ("run-floating", True, "yes", True),
        ):
            with (
                self.subTest(entrypoint=entrypoint, foot=foot, answer=answer),
                patch.dict(main.__globals__, {
                    "available": lambda path: path == "/usr/bin/sudo",
                    "component_available": Mock(side_effect=[False, False, False, True]),
                    "os_release": lambda: {"ID": "arch"},
                    "package_context": lambda _: ("/usr/bin/pacman", ("core", "extra")),
                    "probe": lambda *_args, **_kwargs: "umu-launcher",
                    "has_foot_parent": lambda *, foot=foot: foot,
                }),
                patch("os.geteuid", return_value=1000),
                patch("sys.stdout", new_callable=io.StringIO) as output,
                patch("builtins.input", side_effect=[answer, ""]) as prompt,
                patch("subprocess.run", return_value=SimpleNamespace(returncode=0)) as run,
            ):
                self.assertEqual(main([entrypoint, "en", "install-component", "umu"]),
                                 0 if entrypoint == "run-floating" and foot else 2)
                if entrypoint == "run-floating" and foot:
                    self.assertIn("-S --noconfirm -- umu-launcher", output.getvalue())
                    self.assertIn("Verified package repositories", output.getvalue())
                    self.assertIn("umu-launcher", prompt.call_args_list[0].args[0])
                if should_run:
                    run.assert_called_once_with(expected, check=False)
                else:
                    run.assert_not_called()

    def test_executable_picker_skips_hidden_and_internal_directories(self):
        select = self.helper["select_executable"]
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            kept = root / "Downloads/Example Installer.MSI"
            kept.parent.mkdir(parents=True)
            kept.write_bytes(b"")
            blocked = []
            for directory in (root / ".cache/game", root / ".local/share/tool",
                              root / "node_modules/pkg", root / "snap/app"):
                directory.mkdir(parents=True)
                blocked.append(directory / "fake.EXE")
            for exe in blocked:
                exe.write_bytes(b"")
            with (
                patch.dict(select.__globals__, {"available": lambda _path: True,
                                                "search_roots": lambda **_: [root]}),
                patch("subprocess.run", return_value=SimpleNamespace(
                    returncode=0, stdout=os.fsencode(str(kept)) + b"\0")) as run,
            ):
                self.assertEqual(select(home=root), kept)

            run.assert_called_once()
            argv = run.call_args.args[0]
            self.assertFalse(any(arg.startswith("--walker") for arg in argv))
            self.assertIn("--read0", argv)
            self.assertIn("--print0", argv)
            self.assertNotIn("shell", run.call_args.kwargs)
            self.assertEqual(run.call_args.kwargs["cwd"], Path.home())
            records = set(run.call_args.kwargs["input"].split(b"\0"))
            self.assertIn(os.fsencode(str(kept)), records)
            for exe in blocked:
                self.assertNotIn(os.fsencode(str(exe)), records)

    def test_search_roots_cover_mounted_disks_and_the_game_library(self):
        search = self.helper["search_roots"]
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            home = base / "home"
            library = home / ".local/share/Steam/steamapps/common"
            library.mkdir(parents=True)
            disks = [base / "run/media/tester/hdd", base / "run/media/tester/usb",
                     base / "media/tester/sd", base / "mnt/disk-one", base / "mnt/disk-two"]
            for disk in disks:
                disk.mkdir(parents=True)
            (base / "mnt/notes.txt").write_text("", encoding="utf-8")
            self.assertEqual(search(home=home, base=base, user="tester"), [*disks, library, home])
            self.assertEqual(search(home=base / "empty", base=base / "missing", user="tester"),
                             [base / "empty"])

    def test_search_roots_falls_back_to_the_environment_user(self):
        search = self.helper["search_roots"]
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            home = base / "home"
            disk = base / "run/media/fallback/usb"
            disk.mkdir(parents=True)
            with patch("pwd.getpwuid", side_effect=KeyError), \
                    patch.dict(os.environ, {"USER": "fallback"}):
                self.assertEqual(search(home=home, base=base), [disk, home])

    def test_executable_picker_walks_every_root_and_returns_the_absolute_path(self):
        select = self.helper["select_executable"]
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            roots = [base / "home", base / "mnt/disk", base / "run/media/tester/sd"]
            picks = [roots[0] / "Setup.exe", roots[1] / "Example Installer.MSI", roots[2] / "game.exe"]
            for root, pick in zip(roots, picks, strict=True):
                pick.parent.mkdir(parents=True)
                pick.write_bytes(b"")
            chosen = picks[1]
            with (
                patch.dict(select.__globals__, {"available": lambda _path: True,
                                                "search_roots": lambda **_: roots}),
                patch("subprocess.run", return_value=SimpleNamespace(
                    returncode=0, stdout=os.fsencode(str(chosen)) + b"\0")) as run,
            ):
                self.assertEqual(select(), chosen)

            argv = run.call_args.args[0]
            self.assertFalse(any(arg.startswith("--walker") for arg in argv))
            self.assertIn("--read0", argv)
            self.assertIn("--print0", argv)
            records = set(run.call_args.kwargs["input"].split(b"\0"))
            for pick in picks:
                self.assertIn(os.fsencode(str(pick)), records)

    def test_executable_picker_finds_the_game_library_and_the_fake_mnt_disk(self):
        select = self.helper["select_executable"]
        search = self.helper["search_roots"]
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            home = base / "home"
            library = home / ".local/share/Steam/steamapps/common"
            library.mkdir(parents=True)
            game = base / "mnt/disk/Games/adventure.exe"
            game.parent.mkdir(parents=True)
            game.write_bytes(b"")
            editor = library / "editor.exe"
            editor.write_bytes(b"")
            hidden = home / ".cache/old/hidden.exe"
            hidden.parent.mkdir(parents=True)
            hidden.write_bytes(b"")
            with (
                patch.dict(select.__globals__, {
                    "available": lambda _path: True,
                    "search_roots": lambda **_: search(home=home, base=base, user="tester"),
                }),
                patch("subprocess.run", return_value=SimpleNamespace(
                    returncode=0, stdout=os.fsencode(str(game)) + b"\0")) as run,
            ):
                self.assertEqual(select(home=home), game)

            records = set(run.call_args.kwargs["input"].split(b"\0"))
            self.assertIn(os.fsencode(str(game)), records)
            self.assertIn(os.fsencode(str(editor)), records)
            self.assertNotIn(os.fsencode(str(hidden)), records)
        self.assertEqual(run.call_args.kwargs["cwd"], Path.home())

    def test_executable_search_honors_the_depth_limit(self):
        candidates = self.helper["executable_candidates"]
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            top = root / "top.exe"
            middle = root / "one/mid.MSI"
            deep = root / "one/two/deep.exe"
            deep.parent.mkdir(parents=True)
            middle.write_bytes(b"")
            top.write_bytes(b"")
            deep.write_bytes(b"")
            self.assertEqual(candidates([root], max_depth=2), [str(top), str(middle)])
            self.assertEqual(candidates([root], max_depth=1), [str(top)])
            self.assertEqual(set(candidates([root], max_depth=8)), {str(top), str(middle), str(deep)})

    def test_executable_search_gives_each_root_its_own_limit(self):
        candidates = self.helper["executable_candidates"]
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            first, second = base / "home", base / "mnt/disk"
            for index in range(4):
                (first / f"packed{index}.exe").parent.mkdir(parents=True, exist_ok=True)
                (first / f"packed{index}.exe").write_bytes(b"")
            for name in ("alpha.exe", "beta.exe", "gamma.exe"):
                (second / name).parent.mkdir(parents=True, exist_ok=True)
                (second / name).write_bytes(b"")
            with patch("sys.stderr", new_callable=io.StringIO):
                found = candidates([first, second], limit=2)
            picked_first = [path for path in found if path.startswith(str(first))]
            picked_second = [path for path in found if path.startswith(str(second))]
            self.assertEqual(len(picked_first), 2)
            self.assertEqual(len(picked_second), 2)
            self.assertEqual(found, picked_first + picked_second)

    def test_executable_search_cuts_a_slow_root_without_starving_the_home(self):
        candidates = self.helper["executable_candidates"]
        state = {"now": 0.0}

        def clock():
            state["now"] += 2.0
            return state["now"]

        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            slow, home = base / "mnt/slow", base / "home"
            for index in range(12):
                pick = slow / f"folder{index:02d}" / f"game{index:02d}.exe"
                pick.parent.mkdir(parents=True)
                pick.write_bytes(b"")
            for index in range(3):
                pick = home / f"sub{index}" / f"home{index}.exe"
                pick.parent.mkdir(parents=True)
                pick.write_bytes(b"")
            with patch("sys.stderr", new_callable=io.StringIO) as err, self.helper["using_language"]("en"):
                found = candidates([slow, home], timeout=15.0, clock=clock, home=home)
            slow_found = [path for path in found if path.startswith(str(slow))]
            home_found = [path for path in found if path.startswith(str(home))]
            self.assertGreater(len(slow_found), 0)
            self.assertLess(len(slow_found), 12)
            self.assertEqual(home_found, [str(home / f"sub{index}" / f"home{index}.exe") for index in range(3)])
            self.assertIn(str(slow), err.getvalue())
            self.assertIn("15", err.getvalue())

    def test_executable_search_does_not_follow_symlinked_directories(self):
        candidates = self.helper["executable_candidates"]
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            root, outside = base / "root", base / "outside"
            root.mkdir()
            outside.mkdir()
            (root / "real.exe").write_bytes(b"")
            (outside / "victim.exe").write_bytes(b"")
            (root / "link").symlink_to(outside, target_is_directory=True)
            self.assertEqual(candidates([root]), [str(root / "real.exe")])

    def test_executable_search_deduplicates_roots_by_real_path(self):
        candidates = self.helper["executable_candidates"]
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            real = base / "real"
            real.mkdir()
            (real / "game.exe").write_bytes(b"")
            link = base / "link"
            link.symlink_to(real, target_is_directory=True)
            self.assertEqual(candidates([real, link, real]), [str(real / "game.exe")])

    def test_the_game_library_skips_tooling_and_bundled_redists(self):
        candidates = self.helper["executable_candidates"]
        with tempfile.TemporaryDirectory() as folder:
            home = Path(folder)
            library = home / self.helper["STEAM_LIBRARY"]
            tool, ported = self.helper["STEAM_NOISE"]
            kept = library / "game/launcher.exe"
            kept.parent.mkdir(parents=True)
            kept.write_bytes(b"")
            noise = [library / f"{tool} - experimental" / "loader.exe",
                     library / f"{ported}9-27" / "loader.exe",
                     library / "game/_commonredist" / "helper.exe"]
            for exe in noise:
                exe.parent.mkdir(parents=True, exist_ok=True)
                exe.write_bytes(b"")
            self.assertEqual(candidates([library], home=home), [str(kept)])
            elsewhere = home / "elsewhere" / f"{tool} notes"
            kept_elsewhere = elsewhere / "keep.exe"
            elsewhere.mkdir(parents=True)
            kept_elsewhere.write_bytes(b"")
            self.assertEqual(candidates([home / "elsewhere"], home=home), [str(kept_elsewhere)])

    def test_executable_search_keeps_paths_with_line_breaks(self):
        select = self.helper["select_executable"]
        candidates = self.helper["executable_candidates"]
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            weird = root / "odd\nname.exe"
            weird.write_bytes(b"")
            self.assertEqual(candidates([root]), [str(weird)])
            with (
                patch.dict(select.__globals__, {"available": lambda _path: True,
                                                "search_roots": lambda **_: [root]}),
                patch("subprocess.run", return_value=SimpleNamespace(
                    returncode=0, stdout=os.fsencode(str(weird)) + b"\0")) as run,
            ):
                self.assertEqual(select(), weird)
            self.assertIn(os.fsencode(str(weird)), run.call_args.kwargs["input"].split(b"\0"))

    def test_executable_picker_reports_when_nothing_is_found(self):
        select = self.helper["select_executable"]
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "notes.txt").write_text("", encoding="utf-8")
            with (
                patch.dict(select.__globals__, {"available": lambda _path: True,
                                                "search_roots": lambda **_: [root]}),
                patch("subprocess.run") as run,
                patch("sys.stdout", new_callable=io.StringIO) as out,
                patch("builtins.input") as prompt,
                self.helper["using_language"]("en"),
            ):
                self.assertIsNone(select(home=root))
            run.assert_not_called()
            prompt.assert_not_called()
            self.assertEqual(out.getvalue().strip(), "No .exe or .msi programs were found.")

    def test_executable_picker_pauses_before_closing_when_nothing_is_found(self):
        select = self.helper["select_executable"]
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "notes.txt").write_text("", encoding="utf-8")
            screen = io.StringIO()
            screen.isatty = lambda: True
            with (
                patch.dict(select.__globals__, {"available": lambda _path: True,
                                                "search_roots": lambda **_: [root]}),
                patch("subprocess.run") as run,
                patch("sys.stdout", screen),
                patch("builtins.input", return_value="") as prompt,
                self.helper["using_language"]("en"),
            ):
                self.assertIsNone(select(home=root))
            run.assert_not_called()
            prompt.assert_called_once()
            self.assertIn("No .exe or .msi programs were found.", screen.getvalue())

    def test_search_roots_adds_the_flatpak_game_library(self):
        search = self.helper["search_roots"]
        candidates = self.helper["executable_candidates"]
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            home = base / "home"
            flatpak = home / self.helper["FLATPAK_STEAM_LIBRARY"]
            kept = flatpak / "game/launcher.exe"
            kept.parent.mkdir(parents=True)
            kept.write_bytes(b"")
            tool, _ported = self.helper["STEAM_NOISE"]
            noise = flatpak / f"{tool}-9" / "loader.exe"
            noise.parent.mkdir()
            noise.write_bytes(b"")
            self.assertEqual(search(home=home, base=base, user="tester"), [flatpak, home])
            self.assertEqual(candidates([flatpak], home=home), [str(kept)])

    def test_search_roots_survives_an_unreadable_mount_point(self):
        search = self.helper["search_roots"]
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            home, blocked = base / "home", base / "media/tester"
            first, second = base / "run/media/tester/usb", base / "mnt/disk"
            home.mkdir()
            blocked.mkdir(parents=True)
            first.mkdir(parents=True)
            second.mkdir(parents=True)
            original = Path.iterdir

            def guarded(instance):
                if instance == blocked:
                    raise PermissionError("denied")
                return original(instance)

            with patch.object(Path, "iterdir", guarded):
                roots = search(home=home, base=base, user="tester")
            self.assertEqual(roots, [first, second, home])

    def test_external_disks_scan_hidden_and_internal_folders(self):
        candidates = self.helper["executable_candidates"]
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            home = base / "home"
            home.mkdir()
            disk = base / "mnt/usb"
            kept = []
            for directory in (disk / ".hidden/game", disk / "node_modules/pkg", disk / "snap/app"):
                directory.mkdir(parents=True)
                kept.append(directory / "tool.exe")
            for exe in kept:
                exe.write_bytes(b"")
            found = candidates([disk], home=home)
            self.assertEqual(sorted(found), sorted(str(exe) for exe in kept))

    def test_external_disk_game_libraries_skip_tooling_and_bundled_redists(self):
        candidates = self.helper["executable_candidates"]
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            home = base / "home"
            home.mkdir()
            library = base / "mnt/usb/Games/steamapps/common"
            kept = library / "game/launcher.exe"
            kept.parent.mkdir(parents=True)
            kept.write_bytes(b"")
            tool, ported = self.helper["STEAM_NOISE"]
            noise = [library / f"{tool} - experimental" / "loader.exe",
                     library / f"{ported}9-27" / "loader.exe",
                     library / "game/_commonredist" / "helper.exe"]
            for exe in noise:
                exe.parent.mkdir(parents=True, exist_ok=True)
                exe.write_bytes(b"")
            self.assertEqual(candidates([base / "mnt/usb"], home=home), [str(kept)])

    def test_executable_search_ignores_broken_symlinks_and_deduplicates_by_real_path(self):
        candidates = self.helper["executable_candidates"]
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            real = root / "real.exe"
            real.write_bytes(b"")
            (root / "copy.exe").symlink_to(real)
            (root / "broken.exe").symlink_to(root / "missing.exe")
            found = candidates([root])
            self.assertEqual(len(found), 1)
            self.assertEqual(os.path.realpath(found[0]), os.path.realpath(real))

    def test_executable_search_limit_is_deterministic(self):
        candidates = self.helper["executable_candidates"]
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "sub").mkdir()
            (root / "sub/extra.exe").write_bytes(b"")
            for name in ("charlie.exe", "alpha.exe", "bravo.exe", "delta.exe", "echo.exe"):
                (root / name).write_bytes(b"")
            with patch("sys.stderr", new_callable=io.StringIO):
                first = candidates([root], limit=3)
                second = candidates([root], limit=3)
            self.assertEqual(first, second)
            self.assertEqual(first, [str(root / name) for name in ("alpha.exe", "bravo.exe", "charlie.exe")])

    def test_executable_search_reports_when_the_limit_is_reached(self):
        candidates = self.helper["executable_candidates"]
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for index in range(5):
                (root / f"program{index}.exe").write_bytes(b"")
            with patch("sys.stderr", new_callable=io.StringIO) as err, self.helper["using_language"]("en"):
                found = candidates([root], limit=2)
            self.assertEqual(found, [str(root / "program0.exe"), str(root / "program1.exe")])
            self.assertIn(str(root), err.getvalue())
            self.assertIn("2", err.getvalue())

    def test_replacing_exe_defaults_requires_confirmation(self):
        configure = self.helper["configure_exe_handler"]
        handler = self.helper["exe_handler"]
        defaults = {handler.MIME_TYPES[0]: "another-handler.desktop"}
        with (
            patch.dict(configure.__globals__, {"ensure_component": Mock(return_value=0)}),
            patch.object(handler, "current_defaults", return_value=defaults),
            patch.object(handler, "configure") as mutate,
            self.helper["using_language"]("en"),
            patch("builtins.input", side_effect=["n", "yes"]) as prompt,
            patch("sys.stdout", new_callable=io.StringIO) as output,
        ):
            self.assertIsNone(configure(True))
            mutate.assert_not_called()
            self.assertEqual(configure(True), 0)
            prompt.assert_called_with("Use Run with Proton instead of the default handlers listed above? [Y/n] ")
            self.assertIn("another-handler.desktop", output.getvalue())
            mutate.assert_called_once()

    def test_ai_install_requires_foot_and_confirmed_tty_input(self):
        main = self.helper["main"]
        argv = ["run-floating", "es", "install-ai", "codex"]
        with (
            patch.dict(main.__globals__, {"available": Mock(return_value=True),
                                         "has_foot_parent": Mock(return_value=True),
                                         "ai_status": Mock(return_value="")}),
            patch("os.geteuid", return_value=1000),
            patch("shutil.which", return_value="/usr/bin/npm"),
            patch("sys.stdout", new_callable=io.StringIO) as output,
            patch("builtins.input") as prompt,
            patch("subprocess.run") as process,
        ):
            for entrypoint, parent, tty, answer in (
                ("run", True, True, ""),
                ("run-floating", False, True, ""),
                ("run-floating", True, False, ""),
                ("run-floating", True, True, EOFError()),
                ("run-floating", True, True, "n"),
                ("run-floating", True, True, "NO"),
            ):
                with self.subTest(entrypoint=entrypoint, parent=parent, tty=tty, answer=answer), \
                        patch("sys.stdin.isatty", return_value=tty):
                    main.__globals__["has_foot_parent"].return_value = parent
                    prompt.side_effect = [answer]
                    self.assertEqual(main([entrypoint, *argv[1:]]), 0)
                    process.assert_not_called()
            self.assertEqual(output.getvalue().count("Cancelado."), 6)

            for code, message in ((0, "Completado"), (17, "Falló (código 17)")):
                process.return_value.returncode = code
                prompt.reset_mock()
                prompt.side_effect = ["", ""]
                self.assertEqual(main(argv), code)
                self.assertEqual([call.args for call in prompt.call_args_list], [("¿Instalar Codex? [S/n] ",), ()])
                self.assertIn(f"{message}. Pulsa Enter para cerrar.", output.getvalue())
                process.assert_called_with(
                    ["/usr/bin/npm", "install", "-g", "--ignore-scripts", "--include=optional", "--prefix",
                     str(Path.home() / ".local"), "@openai/codex"],
                    check=False,
                )

    def test_opencode_uses_floating_npm_install_with_visible_command_and_confirmation(self):
        self.assertEqual(self.helper["AI_TOOLS"]["opencode"], ("opencode", "npm", "opencode-ai"))
        self.assertEqual(self.helper["AI_URLS"]["opencode"], "https://opencode.ai/")
        status = self.helper["ai_status"]
        with patch("shutil.which", side_effect=lambda key: "/usr/bin/opencode" if key == "opencode" else None):
            self.assertEqual(status("opencode"), "installed")
        with patch("shutil.which", return_value=None), patch.dict(status.__globals__, {"available": lambda _p: False}):
            self.assertEqual(status("opencode"), "startmenu.ai_npm_missing")
        with patch("shutil.which", side_effect=lambda key: "/usr/bin/npm" if key == "npm" else None), \
                patch.dict(status.__globals__, {"available": lambda _p: False}):
            self.assertEqual(status("opencode"), "")

        main = self.helper["main"]
        argv = ["run-floating", "es", "install-ai", "opencode"]
        expected = ["/usr/bin/npm", "install", "-g", "--ignore-scripts", "--include=optional", "--prefix",
                    str(Path.home() / ".local"), "opencode-ai"]
        with (
            patch.dict(main.__globals__, {"available": Mock(return_value=True),
                                          "has_foot_parent": Mock(return_value=True),
                                          "ai_status": Mock(return_value="")}),
            patch("os.geteuid", return_value=1000),
            patch("shutil.which", return_value="/usr/bin/npm"),
            patch("sys.stdout", new_callable=io.StringIO) as output,
            patch("builtins.input") as prompt,
            patch("subprocess.run") as process,
        ):
            prompt.side_effect = ["n"]
            self.assertEqual(main(argv), 0)
            process.assert_not_called()
            self.assertIn(shlex.join(expected), output.getvalue())
            self.assertIn("Cancelado.", output.getvalue())

            process.return_value.returncode = 0
            prompt.reset_mock()
            prompt.side_effect = ["", ""]
            self.assertEqual(main(argv), 0)
            self.assertEqual([call.args for call in prompt.call_args_list], [("¿Instalar OpenCode? [S/n] ",), ()])
            process.assert_called_once_with(expected, check=False)

        for lang in ("es", "en"):
            catalog = json.loads((ROOT / f"i18n/{lang}.json").read_text(encoding="utf-8"))
            self.assertEqual(catalog["startmenu.ai_opencode"], "OpenCode")

    def test_open_ai_runs_only_known_tools_in_a_floating_terminal(self):
        main = self.helper["main"]
        base = ["run-floating", "es", "open-ai"]
        with (
            patch.dict(main.__globals__, {"has_foot_parent": Mock(return_value=True),
                                         "ai_open_binary": Mock(return_value="/usr/bin/claude")}),
            patch("os.geteuid", return_value=1000),
            patch("os.execv", side_effect=OSError) as execv,
            patch("builtins.input", return_value=""),
            patch("sys.stdout", new_callable=io.StringIO),
        ):
            for argv, tty, parent in (
                ([*base, "desconocido"], True, True),
                ([*base, ""], True, True),
                ([*base, "claude; id"], True, True),
                (["run", "es", "open-ai", "claude"], True, True),
                (base + ["claude"], False, True),
                (base + ["claude"], True, False),
            ):
                with self.subTest(argv=argv, tty=tty, parent=parent), \
                        patch("sys.stdin.isatty", return_value=tty):
                    main.__globals__["has_foot_parent"].return_value = parent
                    self.assertEqual(main(argv), 2)
                    execv.assert_not_called()

            main.__globals__["has_foot_parent"].return_value = True
            with patch("sys.stdin.isatty", return_value=True):
                self.assertEqual(main([*base, "claude"]), 1)
            execv.assert_called_once_with("/usr/bin/claude", ["/usr/bin/claude"])

    def test_open_ai_starts_the_verified_binary_without_a_shell(self):
        execute = self.helper["execute_ai_open"]
        with patch.dict(execute.__globals__, {"ai_open_binary": Mock(return_value="/usr/bin/claude")}), \
                patch("os.execv") as execv, patch("subprocess.run") as process:
            execute("claude")
        execv.assert_called_once_with("/usr/bin/claude", ["/usr/bin/claude"])
        process.assert_not_called()
        self.assertEqual(execute("otro"), 2)

        with patch.dict(execute.__globals__, {"ai_open_binary": Mock(return_value=None),
                                             "ai_status": Mock(return_value="")}), \
                self.helper["using_language"]("es"), patch("os.execv") as execv, \
                patch("sys.stdout", new_callable=io.StringIO) as output:
            self.assertEqual(execute("claude"), 1)
        execv.assert_not_called()
        self.assertIn("Claude", output.getvalue())

    def test_open_ai_binary_rejects_unsafe_files(self):
        locate = self.helper["ai_open_binary"]
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            safe = root / "claude"
            safe.write_text("#!/bin/sh\n")
            safe.chmod(0o755)
            with patch("shutil.which", return_value=str(safe)), patch("pathlib.Path.home", return_value=root / "x"):
                self.assertEqual(locate("claude"), str(safe))
                self.assertIsNone(locate("desconocido"))
                for mode in (0o775, 0o757):
                    safe.chmod(mode)
                    self.assertIsNone(locate("claude"), oct(mode))
                safe.chmod(0o755)
                root.chmod(0o770)
                self.assertIsNone(locate("claude"))
                root.chmod(0o700)
                with patch("os.geteuid", return_value=os.geteuid() + 1):
                    self.assertIsNone(locate("claude"))
                safe.chmod(0o644)
                self.assertIsNone(locate("claude"))
            directory = root / "bin"
            directory.mkdir(mode=0o755)
            with patch("shutil.which", return_value=str(directory)), \
                    patch("pathlib.Path.home", return_value=root / "x"):
                self.assertIsNone(locate("claude"))
            with patch("shutil.which", return_value="claude"), patch("pathlib.Path.home", return_value=root / "x"):
                self.assertIsNone(locate("claude"))
            with patch("shutil.which", return_value=None), patch("pathlib.Path.home", return_value=root / "x"):
                self.assertIsNone(locate("claude"))

    def test_open_ai_names_a_group_writable_folder_instead_of_a_generic_error(self):
        check = self.helper["ai_open_check"]
        execute = self.helper["execute_ai_open"]
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            binary = root / "claude"
            binary.write_text("#!/bin/sh\n")
            binary.chmod(0o755)
            root.chmod(0o775)
            try:
                with patch("shutil.which", return_value=str(binary)), patch("pathlib.Path.home", return_value=root / "x"):
                    self.assertEqual(check("claude"), (None, str(root)))
                    self.assertEqual(check("desconocido"), (None, None))
                    self.assertIsNone(self.helper["ai_open_binary"]("claude"))
                    with patch.dict(execute.__globals__, {"ai_status": Mock(return_value="installed")}), \
                            self.helper["using_language"]("es"), patch("os.execv") as execv, \
                            patch("sys.stdout", new_callable=io.StringIO) as output:
                        self.assertEqual(execute("claude"), 1)
                    execv.assert_not_called()
                    self.assertIn(str(root), output.getvalue())
                    self.assertIn("chmod go-w", output.getvalue())
                    root.chmod(0o755)
                    self.assertEqual(check("claude"), (str(binary), None))
                    binary.chmod(0o775)
                    self.assertEqual(check("claude"), (None, None))
            finally:
                root.chmod(0o755)

    def test_ai_open_and_manual_removal_strings_exist_in_both_languages(self):
        for lang in ("es", "en"):
            catalog = json.loads((ROOT / f"i18n/{lang}.json").read_text(encoding="utf-8"))
            for key in ("startmenu.ai_remove_manual", "taskbar.open", "startmenu.ai_installed",
                        "startmenu.ai_open_unsafe_folder"):
                self.assertTrue(catalog[key], key)
        self.assertEqual(self.helper["ACTIONS"]["open-ai"], "startmenu.ai")
        terminal = (ROOT / "shell/core/ThemedTerminal.js").read_text(encoding="utf-8")
        self.assertIn('"open-ai": ["taskbar.open", "startmenu.ai"]', terminal)

    def test_ai_downloads_official_scripts_to_private_file_and_runs_after_confirmation(self):
        execute = self.helper["execute_ai"]
        urls = {
            "antigravity": "https://antigravity.google/cli/install.sh",
            "claude": "https://claude.ai/install.sh",
            "grok": "https://x.ai/cli/install.sh",
            "hermes": "https://raw.githubusercontent.com/NousResearch/hermes-agent/main/scripts/install.sh",
        }
        payload = b"#!/usr/bin/env bash\necho ok\n"
        digest = hashlib.sha256(payload).hexdigest()
        with (
            patch.dict(execute.__globals__, {"available": Mock(return_value=True),
                                            "ai_status": Mock(return_value="")}),
            self.helper["using_language"]("es"),
            patch("sys.stdout", new_callable=io.StringIO) as output,
            patch("builtins.input") as prompt,
            patch("subprocess.run") as process,
        ):
            for name, url in urls.items():
                for answer, run_code, replace in (("n", 0, False), ("", 22, False), ("", 0, True)):
                    with self.subTest(name=name, answer=answer, run_code=run_code, replace=replace):
                        process.reset_mock()
                        prompt.reset_mock()
                        output.seek(0)
                        output.truncate()
                        # Both callbacks share the downloaded path; it is set once the download runs.
                        seen = SimpleNamespace(downloaded=None)

                        def confirm_script(_, *, seen=seen, answer=answer, replace=replace):
                            downloaded = seen.downloaded
                            text = output.getvalue()
                            self.assertIn(str(downloaded), text)
                            self.assertIn(f"SHA-256: {digest}", text)
                            self.assertIn(f"/usr/bin/bash {downloaded}", text)
                            if replace:
                                downloaded.unlink()
                                downloaded.write_bytes(b"#!/bin/sh\necho tampered\n")
                            return answer

                        def run(args, *, check, seen=seen, url=url, run_code=run_code, **kwargs):
                            self.assertFalse(check)
                            if args[0] == "/usr/bin/curl":
                                stream = kwargs["stdout"]
                                downloaded = seen.downloaded = Path(os.readlink(f"/proc/self/fd/{stream.fileno()}"))
                                self.assertEqual(stat.S_IMODE(downloaded.parent.stat().st_mode), 0o700)
                                self.assertEqual(stat.S_IMODE(downloaded.stat().st_mode), 0o600)
                                self.assertEqual(args[args.index("--proto") + 1], "=https")
                                self.assertEqual(args[args.index("--proto-redir") + 1], "=https")
                                self.assertGreater(int(args[args.index("--max-filesize") + 1]), 0)
                                self.assertEqual(args[-2:], ["--", url])
                                stream.write(payload)
                                stream.flush()
                                return Mock(returncode=0)
                            self.assertEqual(args, ["/usr/bin/bash", str(seen.downloaded)])
                            return Mock(returncode=run_code)

                        prompt.side_effect = confirm_script
                        process.side_effect = run
                        expected = None if answer == "n" else (1 if replace else run_code)
                        self.assertEqual(execute(name), expected)
                        self.assertEqual(process.call_count, 1 if (answer == "n" or replace) else 2)
                        self.assertFalse(seen.downloaded.exists())
                        self.assertFalse(seen.downloaded.parent.exists())
            self.assertNotIn("Ejecuta: hermes desktop", output.getvalue())

            downloaded = None

            def run_hermes(args, *, check, **kwargs):
                nonlocal downloaded
                if args[0] == "/usr/bin/curl":
                    stream = kwargs["stdout"]
                    downloaded = Path(os.readlink(f"/proc/self/fd/{stream.fileno()}"))
                    stream.write(payload)
                    stream.flush()
                    return Mock(returncode=0)
                self.assertEqual(args, ["/usr/bin/bash", str(downloaded)])
                return Mock(returncode=0)

            process.reset_mock()
            prompt.side_effect = lambda _: ""
            process.side_effect = run_hermes
            self.assertEqual(execute("hermes"), 0)
            self.assertEqual(process.call_count, 2)
            self.assertIn("Ejecuta: hermes desktop", output.getvalue())
            self.assertFalse(downloaded.parent.exists())

    def test_ai_detects_installed_binaries_and_checks_the_rpm_adapter_and_architecture(self):
        status = self.helper["ai_status"]
        for name, binary in (("chatgpt", "chatgpt"), ("antigravity", "agy"), ("hermes", "hermes")):
            with patch("shutil.which", side_effect=lambda key, *, binary=binary: f"/usr/bin/{key}" if key == binary else None):
                self.assertEqual(status(name), "installed")
        context = Mock(return_value=("/usr/bin/pacman", ()))
        with patch("shutil.which", return_value=None), patch.dict(status.__globals__, {
            "available": lambda path: str(path) in ("/usr/bin/curl", "/usr/bin/sudo"), "package_context": context,
        }), patch("os.uname") as uname:
            self.assertEqual(status("chatgpt"), "startmenu.ai_installer_required")
            context.return_value = ("/usr/bin/dnf5", ())
            uname.return_value = SimpleNamespace(machine="riscv64")
            self.assertEqual(status("chatgpt"), "startmenu.ai_arch_unsupported")
            uname.return_value = SimpleNamespace(machine="aarch64")
            self.assertEqual(status("chatgpt"), "")
            self.assertEqual(status("codex"), "startmenu.ai_npm_missing")
            self.assertEqual(status("grok"), "startmenu.ai_script_tools_missing")

    def test_chatgpt_downloads_the_matching_rpm_and_cleans_up_on_success_or_failure(self):
        execute = self.helper["execute_ai"]

        def available(path):
            return str(path).startswith("/usr/bin/")

        with (
            patch.dict(execute.__globals__, {"available": available, "package_context": lambda _: ("/usr/bin/dnf5", ("fedora", "updates"))}),
            patch("shutil.which", return_value=None),
            patch("sys.stdout", new_callable=io.StringIO) as output,
            patch("builtins.input") as prompt,
            patch("os.uname") as uname,
            patch("subprocess.run") as process,
        ):
            cases = (("x86_64", 0, 0, False), ("aarch64", 0, 1, False),
                     ("x86_64", 22, 0, False), ("x86_64", 0, 0, True))
            for architecture, download_code, install_code, replace in cases:
                with self.subTest(architecture=architecture, download=download_code, install=install_code, replace=replace):
                    uname.return_value = SimpleNamespace(machine=architecture)
                    process.reset_mock()
                    prompt.reset_mock()
                    output.seek(0)
                    output.truncate()
                    # Both callbacks share the downloaded package; it is set once the download runs.
                    seen = SimpleNamespace(rpm=None)

                    def confirm_rpm(_, *, seen=seen, replace=replace):
                        rpm = seen.rpm
                        self.assertIn(hashlib.sha256(b"mock rpm").hexdigest(), output.getvalue())
                        self.assertIn("Name : ChatGPT?", output.getvalue())
                        self.assertIn("digests signatures OK", output.getvalue())
                        self.assertIn(execute.__globals__["t"]("startmenu.ai_package_install"), output.getvalue())
                        # The command that will run as root is shown before asking, script included.
                        shown = execute.__globals__["t"]("startmenu.terminal_command", command=shlex.join([
                            "/usr/bin/sudo", "--", "/usr/bin/python3", "-I", "-c",
                            execute.__globals__["RPM_INSTALL_SCRIPT"], str(rpm),
                            hashlib.sha256(b"mock rpm").hexdigest(),
                            str(execute.__globals__["CHATGPT_RPM_MAX_BYTES"]),
                            execute.__globals__["t"]("startmenu.ai_rpm_changed"),
                            execute.__globals__["t"]("startmenu.rpm_copy_failed"),
                            "/usr/bin/dnf5", *execute.__globals__["DNF_OPTIONS"],
                            "--repo=fedora,updates", "--exclude=kernel,kernel-*",
                            "--setopt=localpkg_gpgcheck=True", "install", "--"]))
                        self.assertIn(shown, output.getvalue())
                        if replace:
                            rpm.unlink()
                            rpm.symlink_to(__file__)
                        return ""

                    def run(args, *, check, seen=seen, architecture=architecture,
                            download_code=download_code, install_code=install_code, **kwargs):
                        self.assertFalse(check)
                        if args[0] == "/usr/bin/curl":
                            package = kwargs["stdout"]
                            rpm = seen.rpm = Path(package.name)
                            self.assertEqual(rpm.name, f"chatgpt.{architecture}.rpm")
                            self.assertEqual(stat.S_IMODE(rpm.parent.stat().st_mode), 0o700)
                            self.assertEqual(args[1], "-q")
                            self.assertGreater(int(args[args.index("--max-time") + 1]), 0)
                            self.assertGreater(int(args[args.index("--max-filesize") + 1]), 0)
                            self.assertEqual(args[-1], "https://persistent.oaistatic.com/codex-app-prod/linux/"
                                             f"rpm/latest/{rpm.name}")
                            if not download_code:
                                package.write(b"mock rpm")
                                package.flush()
                            return Mock(returncode=download_code)
                        rpm = seen.rpm
                        self.assertEqual(stat.S_IMODE(rpm.stat().st_mode), 0o400)
                        if args[0] == "/usr/bin/rpm":
                            fd, = kwargs["pass_fds"]
                            self.assertIn(args[1], ("-qip", "-K"))
                            self.assertEqual(kwargs["env"]["LC_ALL"], "C")
                            self.assertEqual(args[2], f"/proc/self/fd/{fd}")
                            self.assertTrue(Path(args[-1]).samefile(rpm))
                            if args[1] == "-qip":
                                return Mock(returncode=0, stdout="Name : ChatGPT\x1b\n")
                            return Mock(returncode=0, stdout=f"/proc/self/fd/{fd}: digests signatures OK\n", stderr="")
                        # dnf5 reopens the file by path after sudo: root copies it, checks the SHA-256 of
                        # the copy and dnf5 still checks the signature itself.
                        self.assertEqual(args[:5], ["/usr/bin/sudo", "--", "/usr/bin/python3", "-I", "-c"])
                        self.assertEqual(args[5], execute.__globals__["RPM_INSTALL_SCRIPT"])
                        self.assertEqual(Path(args[6]), rpm)
                        self.assertEqual(args[7:11], [hashlib.sha256(b"mock rpm").hexdigest(),
                                                      str(execute.__globals__["CHATGPT_RPM_MAX_BYTES"]),
                                                      execute.__globals__["t"]("startmenu.ai_rpm_changed"),
                                                      execute.__globals__["t"]("startmenu.rpm_copy_failed")])
                        self.assertEqual(args[11:], ["/usr/bin/dnf5", "--no-plugins",
                                                     "--repo=fedora,updates", "--exclude=kernel,kernel-*",
                                                     "--setopt=localpkg_gpgcheck=True", "install", "--"])
                        return Mock(returncode=install_code)

                    prompt.side_effect = confirm_rpm
                    process.side_effect = run
                    self.assertEqual(execute("chatgpt"), download_code or install_code or int(replace))
                    self.assertEqual(process.call_count, 1 if download_code else 3 if replace else 4)
                    self.assertEqual(prompt.call_count, int(not download_code))
                    self.assertFalse(seen.rpm.parent.exists())

    def test_chatgpt_permission_notice_matches_the_window_or_the_terminal(self):
        install = self.helper["install_chatgpt_rpm"]

        def run(args, **kwargs):
            if args == ["download"]:
                kwargs["stdout"].write(b"mock rpm")
                kwargs["stdout"].flush()
            return Mock(returncode=0, stdout="package: digests signatures OK\n", stderr="")

        for task, shown, hidden in ((None, "", "_window"), (Path("/state"), "_window", "")):
            with (
                self.subTest(window=task is not None),
                patch.dict(install.__globals__, {
                    "available": lambda _: True, "confirm_ai_install": lambda _: False,
                    "dnf_install_context": lambda: ("/usr/bin/dnf5", ("fedora", "updates")),
                }),
                patch.object(install.__globals__["task_progress"], "active", return_value=task),
                patch("sys.stdout", new_callable=io.StringIO) as output,
                patch("subprocess.run", side_effect=run) as process,
            ):
                self.assertIsNone(install(["download"], "https://example.invalid/chatgpt.rpm"))
                translate = install.__globals__["t"]
                self.assertIn(translate("startmenu.ai_package_install" + shown), output.getvalue())
                self.assertNotIn(translate("startmenu.ai_package_install" + hidden), output.getvalue())
                self.assertEqual(process.call_count, 3)

    def test_rpm_verification_failure_never_confirms_or_invokes_privileged_install(self):
        install = self.helper["install_chatgpt_rpm"]
        for verifier, query_code, signature_code in ((False, 0, 0), (True, 1, 0), (True, 0, 1)):
            with self.subTest(verifier=verifier, query=query_code, signature=signature_code):
                calls = []
                seen = SimpleNamespace(package_path=None)

                def run(args, *, calls=calls, seen=seen, query_code=query_code, signature_code=signature_code,
                        **kwargs):
                    calls.append(args)
                    if args == ["download"]:
                        package = kwargs["stdout"]
                        seen.package_path = Path(package.name)
                        package.write(b"test rpm")
                        package.flush()
                        return Mock(returncode=0)
                    self.assertEqual(args[0], install.__globals__["RPM"])
                    code = query_code if args[1] == "-qip" else signature_code
                    return Mock(returncode=code, stdout="invalid signature", stderr="")

                confirm = Mock(return_value=True)
                with patch.dict(install.__globals__, {
                    "available": lambda _, *, verifier=verifier: verifier, "confirm_ai_install": confirm,
                    "dnf_install_context": lambda: ("/usr/bin/dnf5", ("fedora",)),
                }), patch("subprocess.run", side_effect=run), patch("sys.stdout", new=io.StringIO()):
                    self.assertNotEqual(install(["download"], "https://example.invalid/test.rpm"), 0)
                confirm.assert_not_called()
                self.assertFalse(any(args[0] == install.__globals__["SUDO"] for args in calls))
                self.assertFalse(seen.package_path.parent.exists())

    def test_rpm_without_a_verified_signature_is_rejected_before_confirming_or_installing(self):
        install = self.helper["install_chatgpt_rpm"]
        for output, accepted in (
            ("/proc/self/fd/5: digests OK\n", False),
            ("/proc/self/fd/5: digests SIGNATURES NOT OK\n", False),
            ("/proc/self/fd/5: digests signatures OK injected\n", False),
            ("", False),
            ("/proc/self/fd/5: digests signatures OK\n", True),
        ):
            with self.subTest(output=output):
                calls = []

                def run(args, *, calls=calls, output=output, **kwargs):
                    calls.append(args)
                    if args == ["download"]:
                        package = kwargs["stdout"]
                        package.write(b"test rpm")
                        package.flush()
                        return Mock(returncode=0)
                    if args[0] == install.__globals__["SUDO"]:
                        return Mock(returncode=0)
                    if args[1] == "-qip":
                        return Mock(returncode=0, stdout="Name : Example\n")
                    return Mock(returncode=0, stdout=output, stderr="")

                confirm = Mock(return_value=True)
                with patch.dict(install.__globals__, {
                    "available": lambda _: True, "confirm_ai_install": confirm,
                    "dnf_install_context": lambda: ("/usr/bin/dnf5", ("fedora",)),
                }), patch("subprocess.run", side_effect=run), patch("sys.stdout", new=io.StringIO()) as out:
                    status = install(["download"], "https://example.invalid/test.rpm")
                installed = any(args[0] == install.__globals__["SUDO"] for args in calls)
                self.assertEqual(installed, accepted)
                self.assertEqual(confirm.called, accepted)
                self.assertEqual(status, 0 if accepted else 1)
                if not accepted:
                    self.assertIn(install.__globals__["t"]("startmenu.ai_rpm_unsigned"), out.getvalue())

    def test_rpm_signature_check_does_not_depend_on_the_locale(self):
        install = self.helper["install_chatgpt_rpm"]
        rpm_calls = []

        def run(args, **kwargs):
            if args == ["download"]:
                package = kwargs["stdout"]
                package.write(b"test rpm")
                package.flush()
                return Mock(returncode=0)
            if args[0] == install.__globals__["SUDO"]:
                return Mock(returncode=0)
            rpm_calls.append((args[1], kwargs))
            localized = kwargs.get("env", {}).get("LC_ALL") != "C"
            if args[1] == "-qip":
                return Mock(returncode=0, stdout="Nombre : Example\n" if localized else "Name : Example\n")
            fd, = kwargs["pass_fds"]
            output = "resúmenes firmas CORRECTO" if localized else "digests signatures OK"
            return Mock(returncode=0, stdout=f"/proc/self/fd/{fd}: {output}\n", stderr="")

        confirm = Mock(return_value=True)
        with patch.dict(install.__globals__, {
                    "available": lambda _: True, "confirm_ai_install": confirm,
                    "dnf_install_context": lambda: ("/usr/bin/dnf5", ("fedora",)),
                }), patch.dict(os.environ, {"LC_ALL": "es_ES.UTF-8"}), \
                patch("subprocess.run", side_effect=run), patch("sys.stdout", new=io.StringIO()):
            self.assertEqual(install(["download"], "https://example.invalid/test.rpm"), 0)
        self.assertEqual([option for option, _ in rpm_calls], ["-qip", "-K"])
        for _, kwargs in rpm_calls:
            self.assertEqual(kwargs["env"]["LC_ALL"], "C")
        confirm.assert_called_once()

    def check_root_rpm_script(self, args, payload, limit, test_limit=None):
        """Runs the script that sudo would run as root and returns the install command it receives.

        ``args`` is the sudo command, ``payload`` the verified bytes and ``limit`` the size limit the
        program must pass; ``test_limit`` replaces it when the real one is too large to exceed in a test.
        """
        self.assertEqual(args[:5], ["/usr/bin/sudo", "--", "/usr/bin/python3", "-I", "-c"])
        script, source, expected, passed_limit, changed, failed, *command = args[5:]
        self.assertEqual(expected, hashlib.sha256(payload).hexdigest())
        self.assertEqual(int(passed_limit), limit)
        self.assertEqual(command[-1], "--")
        # dnf5 gets a copy checked by root, never the path in the user's directory.
        self.assertNotIn(source, command)
        directory = Path(source).parent
        record = directory / "record"
        fake = [sys.executable, "-c", FAKE_DNF5_RECORD, str(record)]
        target = directory / "target"
        limit = test_limit or limit

        def put(content):
            Path(source).unlink(missing_ok=True)
            Path(source).write_bytes(content)

        def link():
            Path(source).unlink(missing_ok=True)
            target.write_bytes(payload)
            Path(source).symlink_to(target)

        def pipe():
            Path(source).unlink(missing_ok=True)
            os.mkfifo(source)

        def missing():
            Path(source).unlink(missing_ok=True)

        # Each case is the file in the user's directory after the check and the size limit given to root:
        # the same bytes, a file of exactly the limit (also on a chunk boundary) and one byte past it,
        # a replaced package, a link to the right bytes, a FIFO that would block root, a file past the
        # limit and one that is gone.
        cases = ((lambda: put(payload), limit, 0), (lambda: put(payload), len(payload), 0),
                 (lambda: put(payload), len(payload) - 1, 1), (lambda: put(b"replaced package"), limit, 1),
                 (link, limit, 1), (pipe, limit, 1), (lambda: put(payload + bytes(limit)), limit, 1),
                 (missing, limit, 1))
        with tempfile.TemporaryDirectory() as root:
            base = Path(root)
            script = self.root_rpm_script(script, base)
            for prepare, case_limit, status in cases:
                prepare()
                record.unlink(missing_ok=True)
                # TMPDIR points at the user's directory and FOO and LD_LIBRARY_PATH are injected: root must
                # use neither, and the locale and the terminal type must reach dnf5. A wide-open umask
                # must not leave the copy readable by others either.
                result = REAL_RUN(
                    [sys.executable, "-I", "-c", script, source, expected, str(case_limit), changed, failed, *fake],
                    capture_output=True, text=True, check=False, timeout=15, preexec_fn=lambda: os.umask(0),
                    env={**os.environ, "TMPDIR": str(directory), "FOO": "injected",
                         "LD_LIBRARY_PATH": "/nonexistent", "LANG": "es_ES.UTF-8", "LC_MESSAGES": "es_ES.UTF-8",
                         "TERM": "xterm-256color"},
                )
                self.assertEqual(result.returncode, status, result.stderr)
                self.assertEqual(record.exists(), not status)
                self.assertNotIn("Traceback", result.stderr)
                self.assertEqual(list(base.iterdir()), [])
                if status:
                    self.assertEqual(result.stderr.strip(), changed)
                    continue
                copy, environment, modes, owners, ignored = json.loads(record.read_text())
                copy = Path(copy)
                self.assertNotEqual(copy, Path(source))
                self.assertNotIn(directory, copy.parents)
                self.assertEqual(copy.parent.parent, base)
                self.assertEqual(copy.name, "package.rpm")
                self.assertTrue(copy.parent.name.startswith("swayshell-rpm-"))
                # Read-only for its owner and private directory, and both owned by who runs the script.
                self.assertEqual(modes, [0o400, 0o700])
                self.assertEqual(owners, [os.geteuid(), os.geteuid()])
                self.assertFalse(copy.exists())
                self.assertEqual(environment["PATH"], "/usr/bin:/usr/sbin")
                for name in ("FOO", "LD_LIBRARY_PATH", "TMPDIR"):
                    self.assertNotIn(name, environment)
                for name, value in (("LANG", "es_ES.UTF-8"), ("LC_MESSAGES", "es_ES.UTF-8"),
                                    ("TERM", "xterm-256color")):
                    self.assertEqual(environment.get(name), value)
                # sudo relays hangup, Ctrl-C and termination to dnf5: it must inherit them as "ignored".
                self.assertEqual(ignored, [True, True, True])
        return command

    def root_rpm_script(self, script, base):
        """The script that root would run, with its one fixed directory pointed at a throwaway base.

        The base is deliberately not an argument of the real script: a directory chosen by whoever builds
        the command would be one more thing that root-run script has to trust, so the test swaps that
        single literal instead and the rest runs exactly as shipped.
        """
        self.assertEqual(script.count('dir="/var/tmp"'), 1)
        return script.replace('dir="/var/tmp"', f"dir={str(base)!r}")

    def test_root_rpm_script_waits_for_dnf_when_interrupted_hung_up_or_terminated(self):
        script = self.helper["install_umu_rpm"].__globals__["RPM_INSTALL_SCRIPT"]
        payload = b"umu rpm"
        digest = hashlib.sha256(payload).hexdigest()
        # Ctrl-C reaches the whole foreground group (script and dnf5); a hangup or a termination that sudo
        # relays reaches only the script. dnf5 survives all of them (a handler, as dnf5 installs its own).
        for number, group in ((signal.SIGINT, True), (signal.SIGHUP, False), (signal.SIGTERM, False)):
            with self.subTest(signal=number.name), tempfile.TemporaryDirectory() as root, \
                    tempfile.TemporaryDirectory() as user:
                base, user = Path(root), Path(user)
                source, started, proceed, finished = (user / name for name in ("package.rpm", "started", "proceed",
                                                                                "finished"))
                source.write_bytes(payload)
                script_here = self.root_rpm_script(script, base)
                with popen_in_group(  # this interpreter and the script under test
                        [sys.executable, "-I", "-c", script_here, str(source), digest, "1000", "changed", "failed",
                         sys.executable, "-c", FAKE_DNF5_TRANSACTION, str(started), str(proceed), str(finished)],
                        stderr=subprocess.PIPE, text=True) as process:
                    deadline = time.monotonic() + 15
                    while not started.exists() and time.monotonic() < deadline:
                        time.sleep(0.02)
                    self.assertTrue(started.exists())
                    # dnf5 is mid-transaction with its copy in the private directory.
                    self.assertEqual(len(list(base.iterdir())), 1)
                    if group:
                        os.killpg(process.pid, number)
                    else:
                        os.kill(process.pid, number)
                    time.sleep(0.5)
                    self.assertIsNone(process.poll(), "the script left while dnf5 was still installing")
                    proceed.touch()
                    _, stderr = process.communicate(timeout=15)
                # The script returned dnf5's own exit code once it finished, quietly, and cleaned up.
                self.assertEqual(process.returncode, 7)
                self.assertEqual(finished.read_text(), "done")
                self.assertEqual(stderr, "")
                self.assertEqual(list(base.iterdir()), [])

    def test_root_rpm_script_leaves_quietly_when_a_signal_arrives_while_copying(self):
        script = self.helper["install_umu_rpm"].__globals__["RPM_INSTALL_SCRIPT"]
        payload = b"umu rpm"
        digest = hashlib.sha256(payload).hexdigest()
        self.assertEqual(script.count("private.write(chunk)"), 1)
        for number in (signal.SIGHUP, signal.SIGINT, signal.SIGTERM):
            with self.subTest(signal=number.name), tempfile.TemporaryDirectory() as root, \
                    tempfile.TemporaryDirectory() as user:
                base, user = Path(root), Path(user)
                source, record = user / "package.rpm", user / "record"
                source.write_bytes(payload)
                # The signal is raised by the script itself right after it wrote the chunk: it always lands
                # in the middle of the copy, with the private directory and the copy already there.
                interrupted = self.root_rpm_script(script, base).replace(
                    "private.write(chunk)", f"private.write(chunk); os.kill(os.getpid(), {int(number)})")
                result = REAL_RUN(
                    [sys.executable, "-I", "-c", interrupted, str(source), digest, "1000", "changed", "failed",
                     sys.executable, "-c", FAKE_DNF5_RECORD, str(record)],
                    capture_output=True, text=True, check=False, timeout=15)
                self.assertEqual(result.returncode, 128 + number)
                self.assertEqual(result.stderr, "")
                self.assertFalse(record.exists(), "dnf5 ran on a copy that was never verified")
                self.assertEqual(list(base.iterdir()), [])

    def test_root_rpm_script_removes_its_directory_when_a_signal_arrives_during_cleanup(self):
        script = self.helper["install_umu_rpm"].__globals__["RPM_INSTALL_SCRIPT"]
        payload = b"umu rpm"
        self.assertEqual(script.count("def swallow():"), 1)
        # A file that is not what was verified (wrong digest) and one over the limit leave the copy phase
        # with an exit; a signal raised by the cleanup itself must not interrupt removing the directory.
        for name, digest, limit in (("digest", "0" * 64, "1000"), ("size", hashlib.sha256(payload).hexdigest(), "3")):
            for number in (signal.SIGHUP, signal.SIGINT, signal.SIGTERM):
                with self.subTest(case=name, signal=number.name), tempfile.TemporaryDirectory() as root, \
                        tempfile.TemporaryDirectory() as user:
                    base, user = Path(root), Path(user)
                    source, record = user / "package.rpm", user / "record"
                    source.write_bytes(payload)
                    patched = self.root_rpm_script(script, base).replace(
                        "def swallow():",
                        "original_cleanup = tempfile.TemporaryDirectory.cleanup\n"
                        "tempfile.TemporaryDirectory.cleanup = lambda self, *a, **k: "
                        f"(os.kill(os.getpid(), {int(number)}), original_cleanup(self, *a, **k))[1]\n"
                        "def swallow():")
                    result = REAL_RUN(
                        [sys.executable, "-I", "-c", patched, str(source), digest, limit, "changed", "failed",
                         sys.executable, "-c", FAKE_DNF5_RECORD, str(record)],
                        capture_output=True, text=True, check=False, timeout=15)
                    self.assertEqual(result.returncode, 1)
                    self.assertEqual(result.stderr, "changed\n")
                    self.assertFalse(record.exists(), "dnf5 ran on a copy that was never verified")
                    self.assertEqual(list(base.iterdir()), [])

    def test_root_rpm_script_removes_its_directory_when_signals_arrive_before_swallowing(self):
        script = self.helper["install_umu_rpm"].__globals__["RPM_INSTALL_SCRIPT"]
        payload = b"umu rpm"
        self.assertEqual(script.count("            finally:\n                swallow()\n"), 1)
        self.assertEqual(script.count("def swallow():"), 1)
        # A first signal lands just before the copy phase swallows them (so it is not swallowed yet, and the
        # exit for a file that is not what was verified may be in flight); a second one then lands in the
        # middle of removing the directory. Neither may leave it behind.
        for name, digest in (("digest", "0" * 64), ("verified", hashlib.sha256(payload).hexdigest())):
            for number in (signal.SIGHUP, signal.SIGINT, signal.SIGTERM):
                with self.subTest(case=name, signal=number.name), tempfile.TemporaryDirectory() as root, \
                        tempfile.TemporaryDirectory() as user:
                    base, user = Path(root), Path(user)
                    source, record = user / "package.rpm", user / "record"
                    source.write_bytes(payload)
                    patched = self.root_rpm_script(script, base).replace(
                        "def swallow():",
                        "original_remove = tempfile.TemporaryDirectory._rmtree\n"
                        "tempfile.TemporaryDirectory._rmtree = classmethod(lambda cls, *a, **k: "
                        f"(os.kill(os.getpid(), {int(number)}), original_remove(*a, **k))[1])\n"
                        "def swallow():").replace(
                        "            finally:\n                swallow()\n",
                        f"            finally:\n                os.kill(os.getpid(), {int(number)})\n"
                        "                swallow()\n")
                    result = REAL_RUN(
                        [sys.executable, "-I", "-c", patched, str(source), digest, "1000", "changed", "failed",
                         sys.executable, "-c", FAKE_DNF5_RECORD, str(record)],
                        capture_output=True, text=True, check=False, timeout=15)
                    self.assertEqual(result.returncode, 128 + number)
                    self.assertEqual(result.stderr, "")
                    self.assertFalse(record.exists(), "dnf5 ran after a signal")
                    self.assertEqual(list(base.iterdir()), [])

    def test_root_rpm_script_removes_its_directory_when_a_signal_arrives_as_it_is_created(self):
        script = self.helper["install_umu_rpm"].__globals__["RPM_INSTALL_SCRIPT"]
        payload = b"umu rpm"
        digest = hashlib.sha256(payload).hexdigest()
        self.assertEqual(script.count("signal.pthread_sigmask(signal.SIG_BLOCK, signals)"), 1)
        self.assertEqual(script.count("signal.pthread_sigmask(signal.SIG_SETMASK, before)"), 1)
        for number in (signal.SIGHUP, signal.SIGINT, signal.SIGTERM):
            with self.subTest(signal=number.name), tempfile.TemporaryDirectory() as root, \
                    tempfile.TemporaryDirectory() as user:
                base, user = Path(root), Path(user)
                source, record = user / "package.rpm", user / "record"
                source.write_bytes(payload)
                # The script signals itself right after the directory exists, before the cleanup is armed:
                # only blocking the signals while it is created keeps it from being left behind.
                patched = self.root_rpm_script(script, base).replace(
                    "def swallow():",
                    "original_mkdtemp = tempfile.mkdtemp\n"
                    "tempfile.mkdtemp = lambda *a, **k: (lambda path: (os.kill(os.getpid(), "
                    f"{int(number)}), path)[1])(original_mkdtemp(*a, **k))\n"
                    "def swallow():")
                result = REAL_RUN(
                    [sys.executable, "-I", "-c", patched, str(source), digest, "1000", "changed", "failed",
                     sys.executable, "-c", FAKE_DNF5_RECORD, str(record)],
                    capture_output=True, text=True, check=False, timeout=15)
                self.assertEqual(result.returncode, 128 + number)
                self.assertEqual(result.stderr, "")
                self.assertFalse(record.exists(), "dnf5 ran after a signal")
                self.assertEqual(list(base.iterdir()), [])

    def test_root_rpm_script_reports_an_io_failure_without_a_traceback(self):
        script = self.helper["install_umu_rpm"].__globals__["RPM_INSTALL_SCRIPT"]
        payload = b"umu rpm"
        with tempfile.TemporaryDirectory() as root:
            source = Path(root) / "package.rpm"
            source.write_bytes(payload)
            # The base directory cannot be written to (as with a full or failing disk): OSError from root.
            for base in (Path(root) / "missing", source):
                with self.subTest(base=base.name):
                    result = REAL_RUN(
                        [sys.executable, "-I", "-c", self.root_rpm_script(script, base), str(source),
                         hashlib.sha256(payload).hexdigest(), "1000", "changed", "failed", sys.executable, "-c", "pass"],
                        capture_output=True, text=True, check=False, timeout=15)
                    self.assertEqual(result.returncode, 1)
                    self.assertEqual(result.stderr, "failed\n")

    def test_chatgpt_rpm_is_copied_and_hashed_by_root_before_dnf_reads_it(self):
        install = self.helper["install_chatgpt_rpm"]
        limit = install.__globals__["CHATGPT_RPM_MAX_BYTES"]
        # More than one chunk, so the streaming copy is exercised, a small file and one of exactly two
        # chunks, whose exact limit falls on a chunk boundary.
        for payload in (b"chatgpt rpm", bytes(range(256)) * 12288 + b"tail", bytes(range(256)) * 8192):
            with self.subTest(size=len(payload)):
                calls = []

                def run(args, *, calls=calls, payload=payload, **kwargs):
                    calls.append(args)
                    if args == ["download"]:
                        package = kwargs["stdout"]
                        package.write(payload)
                        package.flush()
                    elif args[0] == install.__globals__["SUDO"]:
                        command = self.check_root_rpm_script(args, payload, limit, test_limit=len(payload) + 5)
                        self.assertEqual(command, ["/usr/bin/dnf5", "--no-plugins", "--repo=fedora,updates",
                                                   "--exclude=kernel,kernel-*",
                                                   "--setopt=localpkg_gpgcheck=True", "install", "--"])
                        self.assertEqual(args[9], install.__globals__["t"]("startmenu.ai_rpm_changed"))
                    elif args[1] == "-K":
                        fd, = kwargs["pass_fds"]
                        return Mock(returncode=0, stdout=f"/proc/self/fd/{fd}: digests signatures OK\n", stderr="")
                    else:
                        return Mock(returncode=0, stdout="Name : Example\n")
                    return Mock(returncode=0)

                with patch.dict(install.__globals__, {
                    "available": lambda _: True, "confirm_ai_install": Mock(return_value=True),
                    "dnf_install_context": lambda: ("/usr/bin/dnf5", ("fedora", "updates")),
                }), patch("subprocess.run", side_effect=run), patch("sys.stdout", new=io.StringIO()):
                    self.assertEqual(install(["download"], "https://example.invalid/test.rpm"), 0)
                self.assertEqual(sum(args[0] == install.__globals__["SUDO"] for args in calls), 1)

    def test_ctrl_c_during_a_command_waits_for_it_instead_of_killing_it(self):
        confirm_command = self.helper["confirm_command"]
        translate = confirm_command.__globals__["t"]
        before = signal.getsignal(signal.SIGINT)
        with tempfile.TemporaryDirectory() as root:
            started, proceed, finished = (Path(root) / name for name in ("started", "proceed", "finished"))
            command = [sys.executable, "-I", "-c", FAKE_DNF5_TRANSACTION, str(started), str(proceed), str(finished)]

            def interrupt():
                deadline = time.monotonic() + 15
                while not started.exists() and time.monotonic() < deadline:
                    time.sleep(0.02)
                os.kill(os.getpid(), signal.SIGINT)
                # The command is mid-transaction: subprocess.run would have killed it by now.
                time.sleep(0.3)
                proceed.touch()

            def run(args, **kwargs):
                thread = threading.Thread(target=interrupt)
                thread.start()
                try:
                    return REAL_RUN(args, timeout=15, **kwargs)
                finally:
                    thread.join(timeout=15)

            with patch.dict(confirm_command.__globals__, {"confirm": lambda *_args, **_kwargs: True}), \
                    patch("subprocess.run", side_effect=run), patch("sys.stdout", new=io.StringIO()) as output:
                result = confirm_command(command, "label", "startmenu.source_installed", lambda: command)
            # The command was left to finish, and the interruption is reported once it had.
            self.assertEqual(finished.read_text(), "done")
            self.assertEqual(result, 1)
            self.assertIn(translate("startmenu.maintenance_interrupted"), output.getvalue())
        self.assertIs(signal.getsignal(signal.SIGINT), before)

    def test_ctrl_c_during_the_root_install_of_chatgpt_is_held_until_it_returns(self):
        install = self.helper["install_chatgpt_rpm"]
        sudo = install.__globals__["SUDO"]
        before = signal.getsignal(signal.SIGINT)
        events = []

        def run(args, **kwargs):
            if args == ["download"]:
                kwargs["stdout"].write(b"chatgpt rpm")
                kwargs["stdout"].flush()
            elif args[0] == sudo:
                os.kill(os.getpid(), signal.SIGINT)
                events.append("installed")  # a default handler would have raised before this line
            elif args[1] == "-K":
                fd, = kwargs["pass_fds"]
                return Mock(returncode=0, stdout=f"/proc/self/fd/{fd}: digests signatures OK\n", stderr="")
            elif args[1] == "-qip":
                return Mock(returncode=0, stdout="Name : Example\n")
            return Mock(returncode=0)

        with (
            patch.dict(install.__globals__, {
                "available": lambda _: True, "confirm_ai_install": Mock(return_value=True),
                "dnf_install_context": lambda: ("/usr/bin/dnf5", ("fedora",)),
            }),
            patch("subprocess.run", side_effect=run),
            patch("sys.stdout", new=io.StringIO()),
            self.assertRaises(KeyboardInterrupt),
        ):
            install(["download"], "https://example.invalid/test.rpm")
        self.assertEqual(events, ["installed"])
        self.assertIs(signal.getsignal(signal.SIGINT), before)

    def test_ctrl_c_in_the_chatgpt_install_ends_quietly(self):
        execute = self.helper["execute_ai"]
        translate = execute.__globals__["t"]
        with patch.dict(execute.__globals__, {
            "available": lambda _: True, "ai_status": lambda _: "",
            "install_chatgpt_rpm": Mock(side_effect=KeyboardInterrupt),
        }), patch("sys.stdout", new=io.StringIO()) as output:
            self.assertEqual(execute("chatgpt"), 1)
        self.assertIn(translate("startmenu.maintenance_interrupted"), output.getvalue())

    def test_umu_rpm_is_copied_and_hashed_by_root_before_dnf_reads_it(self):
        install = self.helper["install_umu_rpm"]
        version = install.__globals__["UMU_VERSION"]
        payload = b"umu rpm"
        digest = hashlib.sha256(payload).hexdigest()
        real_run = subprocess.run
        results = []

        @contextmanager
        def asset(filename, expected):
            with tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / filename
                path.write_bytes(payload)
                with path.open("rb") as package:
                    yield package, os.fstat(package.fileno()), 0

        def run(args, **kwargs):
            if args[0] == "/usr/bin/rpm":
                return Mock(returncode=0, stdout=f"umu-launcher\n{version}\n1.fc43\nx86_64\n")
            return real_run(args, timeout=kwargs.pop("timeout", 15), **kwargs)

        def confirm(args, *_args, **_kwargs):
            command = self.check_root_rpm_script(args, payload, install.__globals__["UMU_RPM_MAX_BYTES"])
            self.assertEqual(command[0], "/usr/bin/dnf5")
            self.assertEqual(args[7], digest)
            # A failing check says what failed, not "the digest does not match" for everything.
            self.assertEqual(args[9], install.__globals__["t"]("startmenu.umu_rpm_changed"))
            self.assertEqual(args[10], install.__globals__["t"]("startmenu.rpm_copy_failed"))
            results.append(args)
            return 0

        with patch.dict(install.__globals__, {
            "os_release": lambda: {"VERSION_ID": "43"}, "available": lambda _: True,
            "dnf_install_context": lambda: ("/usr/bin/dnf5", ["fedora"]), "verified_umu_asset": asset,
            "confirm_command": confirm, "UMU_RPM_SHA256": {("43", "x86_64"): digest},
        }), patch("os.uname", return_value=SimpleNamespace(machine="x86_64")), \
                patch("subprocess.run", side_effect=run), patch("sys.stdout", new=io.StringIO()):
            self.assertEqual(install(), 0)
        self.assertEqual(len(results), 1)

    def test_rpm_query_uses_the_open_file_and_rejects_a_replacement_before_install(self):
        install = self.helper["install_chatgpt_rpm"]
        package_path = None

        def run(args, **kwargs):
            nonlocal package_path
            if "stdout" in kwargs:
                package = kwargs["stdout"]
                package_path = Path(package.name)
                package.write(b"original metadata")
                package.flush()
                return Mock(returncode=0)
            self.assertEqual(args[0], "/usr/bin/rpm")
            if args[1] == "-qip":
                package_path.unlink()
                package_path.write_bytes(b"replacement")
            fd, = kwargs["pass_fds"]
            self.assertEqual(args[-1], f"/proc/self/fd/{fd}")
            self.assertEqual(os.pread(fd, 100, 0), b"original metadata")
            if args[1] == "-K":
                return Mock(returncode=0, stdout=f"/proc/self/fd/{fd}: digests signatures OK\n", stderr="")
            return Mock(returncode=0, stdout="Name : Example\n")

        with patch.dict(install.__globals__, {
            "available": lambda _: True, "confirm_ai_install": Mock(return_value=True),
            "dnf_install_context": lambda: ("/usr/bin/dnf5", ("fedora",)),
        }), patch("subprocess.run", side_effect=run) as process, patch("sys.stdout", new=io.StringIO()):
            self.assertEqual(install(["download"], "https://example.invalid/test.rpm"), 1)
            self.assertEqual(process.call_count, 3)
        self.assertFalse(package_path.parent.exists())

    def test_rpm_install_is_limited_to_official_repositories_and_excludes_the_kernel(self):
        install = self.helper["install_chatgpt_rpm"]
        installs = []

        def run(args, **kwargs):
            if args == ["download"]:
                kwargs["stdout"].write(b"test rpm")
                kwargs["stdout"].flush()
            elif args[0] == install.__globals__["SUDO"]:
                installs.append(args)
            elif args[1] == "-K":
                fd, = kwargs["pass_fds"]
                return Mock(returncode=0, stdout=f"/proc/self/fd/{fd}: digests signatures OK\n", stderr="")
            return Mock(returncode=0, stdout="Name : Example\n")

        for context, accepted in ((None, False), (("/usr/bin/dnf5", ("fedora", "updates")), True)):
            with self.subTest(context=context):
                installs.clear()
                confirm = Mock(return_value=True)
                with patch.dict(install.__globals__, {
                    "available": lambda _: True, "confirm_ai_install": confirm,
                    "dnf_install_context": lambda context=context: context,
                }), patch("subprocess.run", side_effect=run) as process, \
                        patch("sys.stdout", new=io.StringIO()) as out:
                    self.assertEqual(install(["download"], "https://example.invalid/test.rpm"), 0 if accepted else 1)
                self.assertEqual(confirm.called, accepted)
                if not accepted:
                    # Sin repositorios oficiales no se descarga nada y el aviso dice el motivo.
                    process.assert_not_called()
                    self.assertIn(install.__globals__["t"]("startmenu.ai_no_official_repos"), out.getvalue())
                    self.assertNotIn(install.__globals__["t"]("startmenu.maintenance_unavailable"), out.getvalue())
                self.assertEqual(len(installs), int(accepted))
                if accepted:
                    # Lo que corre como root es el script de copia y comprobación; dnf5 va al final de sus
                    # argumentos, limitado a los repositorios oficiales, sin kernel y con `--` antes de la ruta.
                    self.assertEqual(installs[0][:5], ["/usr/bin/sudo", "--", "/usr/bin/python3", "-I", "-c"])
                    self.assertEqual(installs[0][11:], [
                        "/usr/bin/dnf5", "--no-plugins", "--repo=fedora,updates", "--exclude=kernel,kernel-*",
                        "--setopt=localpkg_gpgcheck=True", "install", "--"])

        changed = iter([("/usr/bin/dnf5", ("fedora",)), ("/usr/bin/dnf5", ("fedora", "copr"))])
        installs.clear()
        confirm = Mock(return_value=True)
        with patch.dict(install.__globals__, {
            "available": lambda _: True, "confirm_ai_install": confirm,
            "dnf_install_context": lambda: next(changed),
        }), patch("subprocess.run", side_effect=run), patch("sys.stdout", new=io.StringIO()) as out:
            self.assertEqual(install(["download"], "https://example.invalid/test.rpm"), 1)
        confirm.assert_called_once()
        # El aviso dice el motivo: los repositorios cambiaron, no un fallo genérico.
        self.assertIn(install.__globals__["t"]("startmenu.ai_repos_changed"), out.getvalue())
        self.assertNotIn(install.__globals__["t"]("startmenu.maintenance_exec_failed"), out.getvalue())
        self.assertEqual(installs, [])

    def test_terminal_requires_confirmation_and_rechecks_the_timezone(self):
        run = self.helper["execute"]
        with patch("sys.stdout", new_callable=io.StringIO) as out, \
                patch("subprocess.run") as process, patch.dict(run.__globals__, {
                    "capabilities": lambda: {"zones": ["UTC"]},
                }), patch("builtins.input", return_value="n"):
            self.assertIsNone(run("timezone", "UTC"))
            process.assert_not_called()
            self.assertIn("/usr/bin/timedatectl set-timezone UTC", out.getvalue())
        with patch("sys.stdout", new_callable=io.StringIO), patch("subprocess.run") as process, \
                patch.dict(run.__globals__, {"capabilities": Mock(
                    side_effect=[{"zones": ["UTC"]}, {"zones": []}],
                )}), patch("builtins.input", return_value="s"):
            self.assertNotEqual(run("timezone", "UTC"), 0)
            process.assert_not_called()

    def test_successful_timezone_change_refreshes_the_clock_and_notifies(self):
        run = self.helper["execute"]
        with patch("sys.stdout", new_callable=io.StringIO), patch("subprocess.run") as process, \
                patch.dict(run.__globals__, {"capabilities": lambda: {"zones": ["UTC"]}}), \
                patch("builtins.input", return_value="s"):
            process.return_value.returncode = 0
            self.assertEqual(run("timezone", "UTC"), 0)
        argv = [call.args[0] for call in process.call_args_list]
        self.assertEqual(argv, [
            ["/usr/bin/sudo", "--", "/usr/bin/timedatectl", "set-timezone", "UTC"],
            ["/usr/bin/systemctl", "--user", "try-restart", "swayshell.service"],
            ["/usr/bin/notify-send", "--", "Zona horaria", "Zona horaria cambiada a UTC."],
        ])

    def test_terminal_rechecks_repository_policy_before_starting_dnf(self):
        run = self.helper["execute"]
        caps = Mock(side_effect=[{"manager": "fedora"}, {"manager": "fedora-external"}])
        with (
            patch("sys.stdout", new_callable=io.StringIO),
            patch("subprocess.run") as process,
            patch.dict(run.__globals__, {"capabilities": caps}),
            patch("builtins.input", return_value="s"),
        ):
            self.assertEqual(run("system-upgrade", ""), 1)
            process.assert_not_called()

    @unittest.skipUnless(shutil.which("node"), "node requerido")
    def test_search_model(self):
        subprocess.run(  # noqa: S603 - local Node and fixed test file
            [shutil.which("node"), str(ROOT / "tests/unit/startmenu.test.js")], check=True, timeout=10,
        )

    def test_mise_actions_require_a_floating_terminal_and_an_empty_value(self):
        main = self.helper["main"]
        for action in ("install-mise", "update-mise", "corsair-hub",
                       "xbox-cloud-gaming", "geforce-now", "heroic", "roblox",
                       "localsend", "remove-localsend", "bitwarden", "remove-bitwarden",
                       "rustdesk", "remove-rustdesk", "windows-vm", "stop-windows-vm",
                       "open-windows-vm", "repair-windows-vm", "remove-windows-vm"):
            for entrypoint, parent, tty, value in (
                ("run", True, True, ""),
                ("run-floating", False, True, ""),
                ("run-floating", True, False, ""),
                ("run-floating", True, True, "unrecognized"),
            ):
                with (
                    self.subTest(action=action, entrypoint=entrypoint, parent=parent, tty=tty, value=value),
                    patch.dict(main.__globals__, {"has_foot_parent": lambda *, parent=parent: parent}),
                    patch("sys.stdin.isatty", return_value=tty),
                    patch("os.geteuid", return_value=1000),
                    patch("subprocess.run") as process,
                ):
                    self.assertEqual(main([entrypoint, "es", action, value]), 2)
                    process.assert_not_called()

    def test_missing_mise_enables_copr_and_installs_only_after_each_confirmation(self):
        main = self.helper["main"]
        repo = "copr:copr.fedorainfracloud.org:jdxcode:mise"
        for answers, command_count in ((["n"], 0), (["y", "n"], 1), (["y", "y"], 2)):
            with (
                self.subTest(answers=answers),
                patch.dict(main.__globals__, {
                    "has_foot_parent": lambda: True, "mise_binary": lambda: None,
                    "package_context": lambda _: ("/usr/bin/dnf5", ("fedora", "updates")),
                    "fedora_repositories": lambda _: {repo: {"enabled": "1" if run.called else "0"}},
                    "available": lambda path: path == "/usr/bin/sudo",
                }),
                patch("os.geteuid", return_value=1000),
                patch("sys.stdin.isatty", return_value=True),
                patch("sys.stdout", new_callable=io.StringIO) as output,
                patch("builtins.input", side_effect=[*answers, ""]),
                patch("subprocess.run", return_value=SimpleNamespace(returncode=0)) as run,
            ):
                self.assertEqual(main(["run-floating", "en", "install-mise", ""]), 0)
                self.assertEqual(run.call_count, command_count)
                self.assertIn("dnf5 -y copr enable jdxcode/mise", output.getvalue())
                self.assertNotIn("This action is unavailable", output.getvalue())
                if command_count:
                    self.assertEqual(run.call_args_list[0].args[0],
                                     ["/usr/bin/sudo", "--", "/usr/bin/dnf5", "-y", "copr", "enable", "jdxcode/mise"])
                if command_count == 2:
                    self.assertEqual(run.call_args.args[0], [
                        "/usr/bin/sudo", "--", "/usr/bin/dnf5", "--no-plugins", f"--repo=fedora,updates,{repo}",
                        f"--setopt={repo}.pkg_gpgcheck=True", f"--setopt={repo}.sslverify=True",
                        "--exclude=kernel,kernel-*", "-y", "install", "--", "mise",
                    ])

    def test_arch_mise_install_accepts_only_after_the_visible_confirmation(self):
        install = self.helper["install_mise"]
        with (
            patch.dict(install.__globals__, {
                "package_context": lambda _: ("/usr/bin/pacman", ("core", "extra")),
                "probe": lambda *args, **kwargs: "mise\n", "available": lambda _: True,
            }),
            patch("builtins.input", side_effect=["n", "y"]),
            patch("subprocess.run", return_value=SimpleNamespace(returncode=0)) as run,
        ):
            self.assertIsNone(install())
            run.assert_not_called()
            self.assertEqual(install(), 0)
            run.assert_called_once_with(
                ["/usr/bin/sudo", "--", "/usr/bin/pacman", "-S", "--noconfirm", "--", "mise"], check=False,
            )

    def test_terminal_prompt_prefills_a_known_suggestion_and_only_runs_it_on_enter(self):
        helper = ROOT / "shell/core/terminal_prompt.py"
        self.assertTrue(helper.is_file())
        module = runpy.run_path(helper)
        launch, cancelled = module["main"], module["CANCELLED"]
        # Its own code: not success, not a refusal and not the usual one of a failed command.
        self.assertNotIn(cancelled, (0, 1, 2))
        suggestion = "sudo dnf install firewalld && sudo systemctl enable --now firewalld"
        for line in (suggestion, suggestion + " && id", "", None, KeyboardInterrupt):
            with (
                self.subTest(line=line),
                patch("os.geteuid", return_value=1000),
                patch("os.path.samefile", return_value=True),
                patch("sys.stdin.isatty", return_value=True),
                patch("readline.insert_text") as prefill,
                patch("readline.set_startup_hook") as startup_hook,
                patch("subprocess.Popen", return_value=Mock(wait=Mock(return_value=0))) as run,
                patch("sys.stdout", new_callable=io.StringIO),
            ):
                def read_prompt(_prompt, *, line=line):
                    run.assert_not_called()
                    startup_hook.call_args.args[0]()
                    if line is None:
                        raise EOFError
                    if line is KeyboardInterrupt:
                        raise KeyboardInterrupt
                    return line

                with patch("builtins.input", side_effect=read_prompt):
                    self.assertEqual(launch(["en", suggestion]), 0 if line == suggestion else cancelled)
                prefill.assert_called_once_with(suggestion)
                self.assertEqual([call.args[0] for call in run.call_args_list], [
                    ["/usr/bin/sudo", "-v"],
                    ["/usr/bin/sudo", "--", "/usr/bin/dnf", "install", "firewalld"],
                    ["/usr/bin/sudo", "--", "/usr/bin/systemctl", "enable", "--now", "firewalld"],
                ] if line == suggestion else [])

    def test_terminal_prompt_prefills_the_alerts_package_install(self):
        launch = runpy.run_path(ROOT / "shell/core/terminal_prompt.py")["main"]
        suggestion = "sudo dnf install setroubleshoot-server"
        with (
            patch("os.geteuid", return_value=1000),
            patch("os.path.samefile", return_value=True),
            patch("sys.stdin.isatty", return_value=True),
            patch("readline.insert_text"),
            patch("readline.set_startup_hook"),
            patch("subprocess.Popen", return_value=Mock(wait=Mock(return_value=0))) as run,
            patch("builtins.input", return_value=suggestion),
            patch("sys.stdout", new_callable=io.StringIO),
        ):
            self.assertEqual(launch(["en", suggestion]), 0)
        self.assertEqual([call.args[0] for call in run.call_args_list], [
            ["/usr/bin/sudo", "-v"],
            ["/usr/bin/sudo", "--", "/usr/bin/dnf", "install", "setroubleshoot-server"],
        ])

    @staticmethod
    def sudo_process(steps):
        """A sudo whose wait gets the signals of `steps` and then returns its last item."""
        *signals, status = steps

        def wait():
            # Each signal arrives once: a program that waits again after one that raised ends too.
            while signals:
                signal.raise_signal(signals.pop(0))
            return status

        return Mock(wait=Mock(side_effect=wait), kill=Mock(side_effect=PermissionError))

    def test_terminal_prompt_signal_while_sudo_starts_still_waits_for_it(self):
        module = runpy.run_path(ROOT / "shell/core/terminal_prompt.py")
        suggestion = "sudo dnf install setroubleshoot-server"
        # (the sudo that is starting when the window is closed, exit code)
        for closed_at, code in (("-v", module["CANCELLED"]), ("--", module["INTERRUPTED"])):
            processes = []

            def start(argv, *, closed_at=closed_at, processes=processes):
                if argv[1] == closed_at:
                    signal.raise_signal(signal.SIGHUP)
                processes.append(self.sudo_process([int(argv[1] == closed_at)]))
                return processes[-1]

            module["interrupt_on_signals"]()
            with (
                self.subTest(closed_at=closed_at),
                patch("os.geteuid", return_value=1000),
                patch("os.path.samefile", return_value=True),
                patch("sys.stdin.isatty", return_value=True),
                patch("readline.insert_text"),
                patch("readline.set_startup_hook"),
                patch("subprocess.Popen", side_effect=start) as popen,
                patch("builtins.input", return_value=suggestion),
                patch("sys.stdout", new_callable=io.StringIO),
            ):
                try:
                    result = module["main"](["en", suggestion])
                except KeyboardInterrupt:
                    result = "uncaught"  # unittest would stop the whole run on it
                self.assertEqual(result, code)
                self.assertEqual(popen.call_count, len(processes))  # no sudo was abandoned
                for process in processes:
                    process.wait.assert_called_once_with()
                # A second signal of a closed window, or another Ctrl+C, cannot cut the answer.
                try:
                    for number in (signal.SIGINT, signal.SIGHUP, signal.SIGTERM):
                        signal.raise_signal(number)
                except KeyboardInterrupt:
                    self.fail("a signal after the answer raised")

    def test_terminal_prompt_signal_between_the_check_and_sudo_lets_it_start(self):
        """The window the program does not close: the check ahead of a command has passed and sudo
        has not started. Raised inside Popen, the signal lands there."""
        module = runpy.run_path(ROOT / "shell/core/terminal_prompt.py")
        suggestion = "sudo dnf install firewalld && sudo systemctl enable --now firewalld"
        # (the sudo about to start, how many start in all, exit code)
        for late, count, code in ((2, 3, 0), (1, 2, module["INTERRUPTED"])):
            for number in (signal.SIGINT, signal.SIGHUP, signal.SIGTERM):
                started = []

                def start(argv, *, late=late, started=started, number=number):
                    if len(started) == late:
                        signal.raise_signal(number)
                    started.append(argv)
                    return self.sudo_process([0])

                with (
                    self.subTest(late=late, number=number),
                    patch("os.geteuid", return_value=1000),
                    patch("os.path.samefile", return_value=True),
                    patch("sys.stdin.isatty", return_value=True),
                    patch("readline.insert_text"),
                    patch("readline.set_startup_hook"),
                    patch("subprocess.Popen", side_effect=start),
                    patch("builtins.input", return_value=suggestion),
                    patch("sys.stdout", new_callable=io.StringIO),
                ):
                    self.assertEqual(module["main"](["en", suggestion]), code)
                    self.assertEqual(len(started), count)

    def test_terminal_prompt_ignores_a_hang_up_while_it_ends(self):
        numbers = (signal.SIGINT, signal.SIGHUP, signal.SIGTERM)
        with patch("sys.argv", ["terminal_prompt.py"]), self.assertRaises(SystemExit) as ended:
            runpy.run_path(ROOT / "shell/core/terminal_prompt.py", run_name="__main__")
        self.assertEqual(ended.exception.code, 2)
        self.assertEqual([signal.getsignal(number) for number in numbers], [signal.SIG_IGN] * 3)

    @staticmethod
    def signal_at(function, event, call, number):
        """A trace that raises `number` at the `call`th `event` of the prompt function `function`."""
        helper = str(ROOT / "shell/core/terminal_prompt.py")
        seen = []

        def local(_frame, what, _argument):
            if what == event:
                seen.append(what)
                if len(seen) == call:
                    signal.raise_signal(number)
            return local

        def trace(frame, what, argument):
            if frame.f_code.co_filename != helper or frame.f_code.co_name != function:
                return None
            return local(frame, what, argument)

        return trace

    @staticmethod
    def traced(trace, action):
        """What `action` answers under `trace`, with a KeyboardInterrupt that escapes it named."""
        previous = sys.gettrace()
        sys.settrace(trace)
        try:
            return action()
        except SystemExit as ended:
            return ended.code
        except KeyboardInterrupt:
            return "uncaught"  # unittest would stop the whole run on it
        finally:
            sys.settrace(previous)

    def prompt_program(self, trace, answer, output=io.StringIO,
                       arguments=("en", "sudo dnf install setroubleshoot-server")):
        """The exit code and the output of the prompt run as the program it is, under `trace`."""
        helper = ROOT / "shell/core/terminal_prompt.py"
        with (
            patch("sys.argv", [str(helper), *arguments]),
            patch("os.geteuid", return_value=1000),
            patch("os.path.samefile", return_value=True),
            patch("sys.stdin.isatty", return_value=True),
            patch("readline.insert_text"),
            patch("readline.set_startup_hook"),
            patch("subprocess.Popen", return_value=Mock(wait=Mock(return_value=0))),
            patch("builtins.input", side_effect=answer),
            patch("sys.stdout", new_callable=output) as written,
        ):
            code = self.traced(trace, lambda: runpy.run_path(helper, run_name="__main__"))
        return code, written.getvalue()

    def test_terminal_prompt_signal_as_sudo_returns_keeps_what_happened(self):
        module = runpy.run_path(ROOT / "shell/core/terminal_prompt.py")
        interrupted, cancelled = module["INTERRUPTED"], module["CANCELLED"]
        one = "sudo dnf install setroubleshoot-server"
        both = "sudo dnf install firewalld && sudo systemctl enable --now firewalld"
        # (suggestion, the sudo whose return the signal lands on, sudos started, exit code)
        for suggestion, call, started, code in (
            (one, 1, 1, cancelled),       # the password was given: nothing has run
            (one, 2, 2, 0),               # the installation ended well: it is installed
            (both, 2, 2, interrupted),    # the second command does not start
            (both, 3, 3, 0),
        ):
            for number in (signal.SIGINT, signal.SIGHUP, signal.SIGTERM):
                module["interrupt_on_signals"]()
                with (
                    self.subTest(suggestion=suggestion, call=call, number=number),
                    patch("os.geteuid", return_value=1000),
                    patch("os.path.samefile", return_value=True),
                    patch("sys.stdin.isatty", return_value=True),
                    patch("readline.insert_text"),
                    patch("readline.set_startup_hook"),
                    patch("subprocess.Popen", return_value=Mock(wait=Mock(return_value=0))) as popen,
                    patch("builtins.input", return_value=suggestion),
                    patch("sys.stdout", new_callable=io.StringIO) as output,
                ):
                    result = self.traced(self.signal_at("run_sudo", "return", call, number),
                                         lambda *, suggestion=suggestion: module["main"](["en", suggestion]))
                    self.assertEqual(result, code)
                    self.assertEqual(popen.call_count, started)
                    self.assertEqual("Interrupted." in output.getvalue(), code == interrupted)
                    self.assertEqual("Cancelled." in output.getvalue(), code == cancelled)
                    # The alarm of the prompt ends with it.
                    self.assertEqual(signal.getitimer(signal.ITIMER_REAL), (0.0, 0.0))

    def test_terminal_prompt_tick_does_not_cut_what_readline_writes_to_the_tty(self):
        # signal.signal() turns SA_RESTART off for the signal, so the tick must turn it on again
        # after installing its handler and before the timer starts: a tick without it ends a write
        # to a blocked tty with EINTR, which readline does not retry.
        module = runpy.run_path(ROOT / "shell/core/terminal_prompt.py")
        calls = Mock()
        with (
            patch("signal.signal", calls.signal),
            patch("signal.siginterrupt", calls.siginterrupt),
            patch("signal.setitimer", calls.setitimer),
            patch("builtins.input", calls.input),
        ):
            module["read_answer"]()
        names = [call[0] for call in calls.mock_calls]
        self.assertEqual(names, ["signal", "siginterrupt", "setitimer", "input", "setitimer"])
        self.assertEqual(calls.siginterrupt.call_args.args, (signal.SIGALRM, False))
        self.assertEqual(calls.signal.call_args.args[0], signal.SIGALRM)

    def test_terminal_prompt_ignore_signals_stops_the_tick_and_ignores_every_signal(self):
        module = runpy.run_path(ROOT / "shell/core/terminal_prompt.py")
        watched = (*module["SIGNALS"], signal.SIGALRM)
        before = {number: signal.getsignal(number) for number in watched}
        for number in watched:
            self.addCleanup(signal.signal, number, before[number])
        # Registered after the restores: cleanups run in reverse, so the tick stops first, while
        # SIGALRM still has the harmless handler below and not the default action (which ends us).
        self.addCleanup(signal.setitimer, signal.ITIMER_REAL, 0)
        # A tick armed, as when a signal cut read_answer before it stopped it.
        signal.signal(signal.SIGALRM, lambda _number, _frame: None)
        signal.setitimer(signal.ITIMER_REAL, 60)
        self.assertGreater(signal.getitimer(signal.ITIMER_REAL)[0], 0)

        module["ignore_signals"]()

        self.assertEqual(signal.getitimer(signal.ITIMER_REAL), (0.0, 0.0))
        for number in watched:
            with self.subTest(number=number):
                self.assertEqual(signal.getsignal(number), signal.SIG_IGN)

    def test_terminal_prompt_signal_around_its_answer_leaves_it_as_it_is(self):
        cancelled = runpy.run_path(ROOT / "shell/core/terminal_prompt.py")["CANCELLED"]
        suggestion = "sudo dnf install setroubleshoot-server"
        for number in (signal.SIGINT, signal.SIGHUP, signal.SIGTERM):
            # (when the signal lands, what is typed, exit code)
            for event, typed, code in (
                ("return", suggestion, 0),        # main has answered and not yet ignored the signals
                ("return", "", cancelled),
                ("call", suggestion, cancelled),  # before anything: nothing runs
            ):
                with self.subTest(number=number, event=event, typed=typed):
                    result, _written = self.prompt_program(
                        self.signal_at("main", event, 1, number), lambda _prompt, typed=typed: typed)
                    self.assertEqual(result, code)

    def test_terminal_prompt_signal_as_it_refuses_keeps_the_refusal(self):
        """Nothing was offered or run, and the code says why: 2 for a call it does not accept, 1 for
        a command it does not know. A signal landing as main returns must not turn that into 125."""
        for number in (signal.SIGINT, signal.SIGHUP, signal.SIGTERM):
            # (arguments, exit code)
            for arguments, code in (
                (("en",), 2),
                (("en", "sudo dnf install firewalld", "extra"), 2),
                (("en", "sudo dnf install nothing-known"), 1),
            ):
                with self.subTest(number=number, arguments=arguments):
                    result, _written = self.prompt_program(
                        self.signal_at("main", "return", 1, number), lambda _prompt: "", arguments=arguments)
                    self.assertEqual(result, code)

    def test_terminal_prompt_signal_while_it_checks_the_call_keeps_the_refusal(self):
        for number in (signal.SIGINT, signal.SIGHUP, signal.SIGTERM):
            with self.subTest(number=number):
                def geteuid(*, number=number):
                    signal.raise_signal(number)
                    return 0  # root: refused

                helper = ROOT / "shell/core/terminal_prompt.py"
                with (
                    patch("sys.argv", [str(helper), "en", "sudo dnf install setroubleshoot-server"]),
                    patch("os.geteuid", geteuid),
                    patch("sys.stdout", new_callable=io.StringIO),
                ):
                    result = self.traced(None, lambda *, helper=helper: runpy.run_path(helper, run_name="__main__"))
                self.assertEqual(result, 2)

    def test_terminal_prompt_second_ctrl_c_while_it_cancels_is_not_a_crash(self):
        cancelled = runpy.run_path(ROOT / "shell/core/terminal_prompt.py")["CANCELLED"]

        class Pressed(io.StringIO):
            def write(self, text):
                if "Cancelled." in text:
                    signal.raise_signal(signal.SIGINT)
                return super().write(text)

        result, written = self.prompt_program(
            None, lambda _prompt: signal.raise_signal(signal.SIGINT), output=Pressed)
        self.assertEqual(result, cancelled)
        self.assertIn("Cancelled.", written)

    def test_terminal_prompt_interrupted_while_a_command_runs_waits_for_it_and_says_so(self):
        module = runpy.run_path(ROOT / "shell/core/terminal_prompt.py")
        interrupted, cancelled = module["INTERRUPTED"], module["CANCELLED"]
        self.assertNotIn(interrupted, (0, 1, 2, cancelled))
        install = "sudo dnf install setroubleshoot-server"
        both = "sudo dnf install firewalld && sudo systemctl enable --now firewalld"
        ctrl_c = signal.SIGINT
        # (suggestion, the signals and the status of the wait of each started command, exit code)
        for suggestion, waits, code in (
            # Ctrl+C reaches Python while sudo goes on: it is waited for, never killed.
            (install, [[ctrl_c, ctrl_c, 1]], interrupted),
            # It ended well all the same: the package is installed.
            (install, [[ctrl_c, 0]], 0),
            # With the pty of sudo only the status tells.
            (install, [[-signal.SIGINT]], interrupted),
            (install, [[interrupted]], interrupted),
            # The second command does not start after a Ctrl+C on the first one.
            (both, [[ctrl_c, 0]], interrupted),
            (both, [[0], [ctrl_c, 1]], interrupted),
            # A command that ran never reads as "cancelled, nothing ran".
            (install, [[cancelled]], 1),
            # Nor as "killed by the terminal", which only a closed window means.
            (install, [[module["KILLED"]]], 1),
        ):
            # The password is asked for first, on its own.
            waits = [[0], *waits]
            processes = [self.sudo_process(steps) for steps in waits]
            with (
                self.subTest(suggestion=suggestion, waits=waits),
                patch("os.geteuid", return_value=1000),
                patch("os.path.samefile", return_value=True),
                patch("sys.stdin.isatty", return_value=True),
                patch("readline.insert_text"),
                patch("readline.set_startup_hook"),
                patch("subprocess.Popen", side_effect=processes) as popen,
                patch("builtins.input", return_value=suggestion),
                patch("sys.stdout", new_callable=io.StringIO) as output,
            ):
                self.assertEqual(module["main"](["en", suggestion]), code)
                self.assertEqual(popen.call_count, len(waits))
                for process in processes:
                    process.wait.assert_called_once_with()
                    process.kill.assert_not_called()
                self.assertEqual("Interrupted." in output.getvalue(), code == interrupted)

    def test_terminal_prompt_stopped_at_the_password_is_a_cancellation(self):
        module = runpy.run_path(ROOT / "shell/core/terminal_prompt.py")
        interrupted, cancelled = module["INTERRUPTED"], module["CANCELLED"]
        suggestion = "sudo dnf install setroubleshoot-server"
        # (what `sudo -v` does while it asks for the password, exit code)
        for waits, code in (
            ([signal.SIGINT, 1], cancelled),
            # The password was already accepted: the user still said stop, and nothing ran.
            ([signal.SIGINT, 0], cancelled),
            ([-signal.SIGINT], cancelled),
            ([interrupted], cancelled),
            ([-signal.SIGHUP], cancelled),
            # A wrong password is a failure, not a cancellation, and its status is not a code of ours.
            ([1], 1),
            ([cancelled], 1),
        ):
            with (
                self.subTest(waits=waits),
                patch("os.geteuid", return_value=1000),
                patch("os.path.samefile", return_value=True),
                patch("sys.stdin.isatty", return_value=True),
                patch("readline.insert_text"),
                patch("readline.set_startup_hook"),
                patch("subprocess.Popen", return_value=self.sudo_process(waits)) as popen,
                patch("builtins.input", return_value=suggestion),
                patch("sys.stdout", new_callable=io.StringIO) as output,
            ):
                self.assertEqual(module["main"](["en", suggestion]), code)
                popen.assert_called_once_with(["/usr/bin/sudo", "-v"])
                self.assertNotIn("Interrupted.", output.getvalue())
                self.assertEqual("Cancelled." in output.getvalue(), code == cancelled)

    def test_terminal_prompt_closed_window_says_whether_anything_ran(self):
        module = runpy.run_path(ROOT / "shell/core/terminal_prompt.py")
        # (where the window is closed, how, how sudo ends, exit code, what happens to the signals)
        self.close_the_window_on_the_prompt((
            ("prompt", "close", "eof", module["CANCELLED"], "free"),
            ("prompt", "term", "eof", module["CANCELLED"], "free"),
            # A signal taken by another thread, which readline does not notice.
            ("prompt", "unnoticed", "eof", module["CANCELLED"], "free"),
            # sudo reads the end of the terminal where it asks for the password.
            ("password", "close", "eof", module["CANCELLED"], "free"),
            ("command", "close", "eof", module["INTERRUPTED"], "free"),
            # A package transaction outlasts the hang up: the terminal ends by killing the program.
            ("command", "close", "transaction", -module["KILLED"], "free"),
        ))

    def test_terminal_prompt_closed_window_is_known_when_sudo_ends_before_the_signal(self):
        """Sudo and the signal of the closed window race, and under load the program may see sudo
        end first (#310). Holding the signals back makes that order certain: the hung up
        terminal alone has to say the window was closed."""
        module = runpy.run_path(ROOT / "shell/core/terminal_prompt.py")
        self.close_the_window_on_the_prompt((
            ("password", "close", "eof", module["CANCELLED"], "held"),
            ("command", "close", "eof", module["INTERRUPTED"], "held"),
            # `sudo -v` ends well with the window closed: the first command must not start either
            # (nothing ran: cancelled, not interrupted).
            ("password", "close", "chain", module["CANCELLED"], "held"),
            # The first of two commands ends well while the window is closed: the second must not
            # start, though no signal ever arrives.
            ("command", "close", "chain", module["INTERRUPTED"], "held"),
        ))

    def test_terminal_prompt_closed_window_is_known_when_the_signal_is_missed(self):
        """A signal that arrives just before readline (or the wait for sudo) blocks sets the flag
        Python reads but interrupts nothing, and the program would sleep through it (#310). Here
        the signals always go to another thread, which is that order made certain: the program
        has to wake itself up. Without a hang up of the terminal (`term`), nothing else tells."""
        module = runpy.run_path(ROOT / "shell/core/terminal_prompt.py")
        self.close_the_window_on_the_prompt((
            ("prompt", "term", "eof", module["CANCELLED"], "lost"),
            ("prompt", "close", "eof", module["CANCELLED"], "lost"),
            ("password", "close", "eof", module["CANCELLED"], "lost"),
            ("command", "close", "eof", module["INTERRUPTED"], "lost"),
        ))

    def test_terminal_prompt_closed_window_cannot_kill_it_while_python_ends(self):
        """Python puts the default action back on the signals it handled while it finishes, and
        the hang ups of a closed window keep coming (foot sends them to the whole group): one
        that arrived then killed the program with SIGHUP (-1) instead of its code. Here they come
        without pause from the moment the code is known."""
        module = runpy.run_path(ROOT / "shell/core/terminal_prompt.py")
        self.close_the_window_on_the_prompt((
            ("prompt", "close", "eof", module["CANCELLED"], "flood"),
            ("command", "close", "eof", module["INTERRUPTED"], "flood"),
        ))

    def test_terminal_prompt_window_gone_is_only_a_hung_up_terminal(self):
        module = runpy.run_path(ROOT / "shell/core/terminal_prompt.py")
        master, slave = pty.openpty()
        reader, writer = os.pipe()
        os.close(writer)  # a pipe whose writer ended reports a hang up too, and is no window
        try:
            with patch("sys.stdin", SimpleNamespace(fileno=lambda: slave)):
                self.assertFalse(module["window_gone"]())
                os.close(master)
                master = None
                self.assertTrue(module["window_gone"]())
            with patch("sys.stdin", SimpleNamespace(fileno=lambda: reader)):
                self.assertFalse(module["window_gone"]())
        finally:
            if master is not None:
                os.close(master)
            os.close(slave)
            os.close(reader)

    def test_terminal_prompt_window_closed_before_the_call_is_checked_is_a_cancellation(self):
        """A window closed before main checks its terminal leaves one that is hung up and no
        longer says it is a tty. Nothing ran, so that is a cancellation (125) and not a refused
        call (2), whether the terminal says so or a signal was noted; a call that is not on a
        terminal at all, with nothing noted, stays refused (#310)."""
        module = runpy.run_path(ROOT / "shell/core/terminal_prompt.py")
        suggestion = "sudo dnf install setroubleshoot-server"
        master, slave = pty.openpty()
        reader, writer = os.pipe()
        os.close(writer)
        os.close(master)  # the window is closed: the slave end is left hung up
        try:
            # (the descriptor standing for stdin, what was noted, exit code)
            for descriptor, noted, code in (
                (slave, set(), module["CANCELLED"]),            # hung up: the terminal tells
                (reader, {signal.SIGHUP}, module["CANCELLED"]),  # the signal tells
                (reader, set(), 2),                             # no terminal, no window
            ):
                # isatty is False, as it is on a hung up terminal; the descriptor is real
                stdin = SimpleNamespace(isatty=lambda: False, fileno=lambda d=descriptor: d)
                with (
                    self.subTest(descriptor=descriptor, noted=noted),
                    patch("sys.stdin", stdin),
                    patch("sys.stdout", new_callable=io.StringIO) as written,
                    patch("os.geteuid", return_value=1000),
                    patch("os.path.samefile", return_value=True),
                ):
                    self.assertEqual(module["main"](["en", suggestion], noted), code)
                    if code == module["CANCELLED"]:
                        self.assertIn("Cancelled", written.getvalue())
        finally:
            os.close(slave)
            os.close(reader)

    def test_terminal_prompt_handler_of_the_window_never_waits_for_a_lock(self):
        """A signal can arrive while the main thread holds any lock, and its handler runs on that
        very thread: one that waited for a lock would never return (a first handler cut by a
        second hang up). The program keeps its state in plain variables and a set, so nothing
        here waits today; this guards that it stays so: Event, Condition and Semaphore are
        replaced before it loads by stand-ins that wait for a lock the main thread holds while
        the signals arrive, so any return to one of them would hang."""
        program = textwrap.dedent("""
            import os, runpy, signal, sys, threading, time
            lock = threading.Lock()
            class Locked:
                def __init__(self, *_arguments, **_keywords):
                    pass
                def set(self):
                    with lock:
                        pass
                def is_set(self):
                    with lock:
                        return False
                def wait(self, timeout=None):
                    with lock:
                        return False
                def clear(self):
                    with lock:
                        pass
                def acquire(self, *_arguments, **_keywords):
                    with lock:
                        return True
                def release(self):
                    with lock:
                        pass
                def notify(self, *_arguments):
                    with lock:
                        pass
            threading.Event = threading.Condition = threading.Semaphore = Locked
            module = runpy.run_path(sys.argv[1])
            module["interrupt_on_signals"]()
            with lock:
                try:
                    os.kill(os.getpid(), signal.SIGHUP)
                    time.sleep(5)
                except KeyboardInterrupt:
                    print("RAISED", flush=True)
                os.kill(os.getpid(), signal.SIGHUP)
                os.kill(os.getpid(), signal.SIGTERM)
                os.kill(os.getpid(), signal.SIGINT)
                time.sleep(0.3)
                received = module["note_signals"]()
                os.kill(os.getpid(), signal.SIGHUP)
                time.sleep(0.3)
                print("SURVIVED", sorted(received) == [signal.SIGHUP], flush=True)
            os._exit(0)
        """)
        try:
            result = subprocess.run([sys.executable, "-I", "-B", "-c", program,  # noqa: S603 - this interpreter and a local fixture
                                     str(ROOT / "shell/core/terminal_prompt.py")],
                                    capture_output=True, text=True, timeout=10, check=False)
        except subprocess.TimeoutExpired:
            self.fail("the handler of the closed window waited for a lock held by the program")
        self.assertEqual(result.stdout.split(), ["RAISED", "SURVIVED", "True"], result.stderr)

    def test_terminal_prompt_window_found_gone_answers_before_a_late_hang_up(self):
        """When sudo ends first, the hung up terminal says the window was closed and the answer
        is a Ctrl+C. A hang up that arrives afterwards, while the message is being written, must
        not raise: the program ends with its code and says it was interrupted (#310)."""
        program = textwrap.dedent("""
            import os, runpy, signal, subprocess, sys, time
            from types import SimpleNamespace
            from unittest.mock import Mock
            module = runpy.run_path(sys.argv[1])
            scope = module["main"].__globals__
            suggestion = "sudo dnf install setroubleshoot-server"
            module["interrupt_on_signals"]()
            os.geteuid = lambda: 1000
            os.path.samefile = lambda first, second: True
            sys.stdin = SimpleNamespace(isatty=lambda: True)
            statuses = iter([0, 1])  # the password is accepted, then the command fails
            closed = []
            def wait():
                status = next(statuses)
                if status:
                    closed.append(True)  # the window closes while the command runs
                return status
            subprocess.Popen = lambda argv: Mock(wait=wait)
            import builtins
            builtins.input = lambda prompt="": suggestion
            scope["window_gone"] = lambda: bool(closed)  # sudo ended first: only the terminal tells
            real_say = scope["say"]
            def late(key):
                if key == "startmenu.terminal_interrupted":
                    os.kill(os.getpid(), signal.SIGHUP)  # the next hang up of the window
                    time.sleep(0.2)
                real_say(key)
            scope["say"] = late
            try:
                code = module["main"](["en", suggestion])
            except KeyboardInterrupt:
                code = "UNCAUGHT"
            print("CODE", code, flush=True)
            os._exit(0)
        """)
        result = subprocess.run([sys.executable, "-I", "-B", "-c", program,  # noqa: S603 - this interpreter and a local fixture
                                 str(ROOT / "shell/core/terminal_prompt.py")],
                                capture_output=True, text=True, timeout=20, check=False)
        self.assertIn("CODE 130", result.stdout, result.stderr)
        self.assertIn("Interrupted.", result.stdout)

    def test_terminal_prompt_window_found_gone_is_an_answer(self):
        module = runpy.run_path(ROOT / "shell/core/terminal_prompt.py")
        scope = module["main"].__globals__
        # (how sudo ended, whether the terminal is hung up, a signal noted, stopped, what is noted)
        for ending, gone, noted, stopped, expected in (
            (1, True, None, True, {signal.SIGHUP}),    # sudo failed first: the terminal tells
            (1, False, None, False, set()),            # a plain failure
            (0, True, None, False, set()),             # it ended well: a hung up terminal is late news
            (1, False, signal.SIGINT, True, {signal.SIGINT}),
            (-signal.SIGHUP, False, None, True, set()),  # its status says it
        ):
            received = set() if noted is None else {noted}
            with (
                self.subTest(ending=ending, gone=gone, noted=noted),
                patch.dict(scope, {"window_gone": lambda gone=gone: gone}),
            ):
                self.assertIs(module["stopped"](ending, received), stopped)
                self.assertEqual(received, expected)

    def test_terminal_prompt_a_signal_on_any_line_still_gives_the_code(self):
        """The first signal of a closed window can land on any line of the program, also the ones
        that settle its code (the `except`, the `finally`, leaving the language context): it must
        come out as that code, never as a KeyboardInterrupt that ends the program with the signal
        (#310). Here it is raised, one after the other, on every line the program runs, in each
        way it can end; where it lands decides only whether a command had started."""
        helper = str(ROOT / "shell/core/terminal_prompt.py")
        source = Path(helper).read_text(encoding="utf-8")
        program = compile(source, helper, "exec")
        module_codes = runpy.run_path(helper)
        # The handlers go in with the signals blocked, and the mask is put back right after: a
        # signal raised up to then stays pending and is noted as soon as the last handler is in
        # (Python's own startup and the lines before the handlers, which block nothing, stay
        # outside). From the first line after that the handlers are installed, so every line of the
        # program counts, also its module level before `if __name__`.
        restored = next(number for number, text in enumerate(source.splitlines(), 1)
                        if text.strip().startswith("signal.pthread_sigmask(signal.SIG_SETMASK"))
        install = "sudo dnf install setroubleshoot-server"
        both = "sudo dnf install firewalld && sudo systemctl enable --now firewalld"
        # (suggestion, what is typed, the status of each sudo that starts)
        for suggestion, typed, waits in (
            (install, install, [0, 0]),   # installed
            (install, "", []),            # said no
            (install, install, [1]),      # wrong password
            (install, install, [0, 1]),   # the command failed
            (both, both, [0, 0, 0]),      # both installed
            (both, both, [0, 0, 1]),      # the second failed
        ):
            for number in (signal.SIGINT, signal.SIGHUP, signal.SIGTERM):
                landed = 0
                for line in range(1, 1000):
                    seen = []

                    def local(frame, what, _argument, line=line, seen=seen, number=number):
                        if what == "line" and (frame.f_code.co_name != "<module>" or frame.f_lineno > restored):
                            seen.append(frame.f_lineno)
                            if len(seen) == line:
                                signal.raise_signal(number)
                        return local

                    def trace(frame, what, argument, local=local):
                        return local(frame, what, argument) if frame.f_code.co_filename == helper else None

                    steps = iter(waits)
                    started = []

                    def popen(argv, steps=steps, started=started):
                        started.append(argv)
                        return Mock(wait=Mock(return_value=next(steps)))

                    with (
                        patch("sys.argv", [helper, "en", suggestion]),
                        patch("sys.path", list(sys.path)),  # the program inserts its own path: do not accumulate
                        patch("os.geteuid", return_value=1000),
                        patch("os.path.samefile", return_value=True),
                        patch("sys.stdin.isatty", return_value=True),
                        patch("readline.insert_text"),
                        patch("readline.set_startup_hook"),
                        patch("subprocess.Popen", side_effect=popen),
                        patch("builtins.input", return_value=typed),
                        patch("sys.stdout", new_callable=io.StringIO),
                    ):
                        result = self.traced(
                            trace, lambda: exec(program, {"__name__": "__main__", "__file__": helper}))  # noqa: S102 - the program under test
                    if len(seen) < line:
                        break  # the program has no more lines than that: all of them were tried
                    landed += 1
                    with self.subTest(suggestion=suggestion, typed=typed, waits=waits, number=number,
                                      line=seen[line - 1]):
                        self.assertIsInstance(result, int, "the signal must come out as an exit code")
                        # The code says how far the program had got when the signal was noted.
                        # A finished installation is a success, whatever arrives after it.
                        commands = suggestion.count("&&") + 1
                        if not started:
                            expected = {module_codes["CANCELLED"]}
                        elif len(started) == 1:  # only the password: nothing ran
                            expected = {module_codes["CANCELLED"]} | ({1} if waits[0] else set())
                        elif len(started) - 1 == commands and waits[-1] == 0:
                            expected = {0}
                        elif waits[len(started) - 1] == 0:  # the next command was kept from starting
                            expected = {module_codes["INTERRUPTED"]}
                        else:
                            expected = {1, module_codes["INTERRUPTED"]}  # it failed, or was stopped as well
                        self.assertIn(result, expected)
                self.assertGreater(landed, 20, "the program should have many lines to land on")
                self.assertLess(line, 999, "the range of lines is too short for the program")

    def run_the_terminal_prompt(self, module, suggestion, typed, popen):
        """main() on the stand-ins of the user, the terminal and sudo; (code, what it printed)."""
        with (
            patch("os.geteuid", return_value=1000),
            patch("os.path.samefile", return_value=True),
            patch("sys.stdin.isatty", return_value=True),
            patch("readline.insert_text"),
            patch("readline.set_startup_hook"),
            patch("subprocess.Popen", side_effect=popen),
            patch("builtins.input", return_value=typed),
            patch("sys.stdout", new_callable=io.StringIO) as output,
        ):
            try:
                return module["main"](["en", suggestion]), output.getvalue()
            except KeyboardInterrupt:
                self.fail("a stop must come out as an exit code")

    def test_terminal_prompt_a_stop_while_sudo_cannot_start_is_a_cancellation(self):
        """Popen failing after a stop had been noted: nothing ran, so it is what the window
        answers (125), not an "exec failed" (1). A plain failure stays 1."""
        module = runpy.run_path(ROOT / "shell/core/terminal_prompt.py")
        install = "sudo dnf install setroubleshoot-server"
        both = "sudo dnf install firewalld && sudo systemctl enable --now firewalld"

        def failing(number):
            def start(*_arguments):
                if number is not None:
                    os.kill(os.getpid(), number)  # noted while sudo is being started
                raise PermissionError
            return start

        def starts(*steps):
            """Each step is a process that ends with 0, or a signal (or None) and a failure."""
            queue = iter(steps)

            def popen(*_arguments):
                step = next(queue)
                if step == "ok":
                    return Mock(wait=Mock(return_value=0))
                return failing(step[0])()
            return popen

        # (suggestion, steps of the Popen calls, code, message)
        for suggestion, steps, code, message in (
            # At the password: the user closed the window, nothing ran.
            (install, [(signal.SIGHUP,)], 125, "Cancelled."),
            (install, [(signal.SIGTERM,)], 125, "Cancelled."),
            (install, [(signal.SIGINT,)], 125, "Cancelled."),
            # At the first command: still nothing ran.
            (install, ["ok", (signal.SIGHUP,)], 125, "Cancelled."),
            # At the second one the first did run.
            (both, ["ok", "ok", (signal.SIGHUP,)], 130, "Interrupted."),
            (both, ["ok", "ok", (signal.SIGINT,)], 130, "Interrupted."),
            # Without a stop it is a failure of the launch.
            (install, [(None,)], 1, "Could not run"),
        ):
            with self.subTest(suggestion=suggestion, steps=steps):
                result, printed = self.run_the_terminal_prompt(
                    module, suggestion, suggestion, starts(*steps))
                self.assertEqual(result, code)
                self.assertIn(message, printed)

    def close_the_window_on_the_prompt(self, cases):
        """The real program on a real pty, closed as a terminal window closes it. No sudo runs: a
        Python process stands for it. The real one is root, so the signals of the user do not reach
        it: the stand-in ignores them and ends, if at all, when the terminal is gone."""
        single = "sudo dnf install setroubleshoot-server"
        both = "sudo dnf install firewalld && sudo systemctl enable --now firewalld"
        asleep = textwrap.dedent("""
            import os, signal, sys, time
            signal.signal(signal.SIGHUP, signal.SIG_IGN)
            signal.signal(signal.SIGTERM, signal.SIG_IGN)
            print('ASLEEP', flush=True)
            if sys.argv[1] == 'transaction':
                time.sleep(30)
            try:
                while os.read(0, 1024):
                    pass
            except OSError:
                pass
            time.sleep(0.2)  # a command takes a moment to end: the signal reaches the program first
            sys.exit(0 if sys.argv[1] == 'chain' else 1)  # chain: the first of two ends well
        """)
        program = textwrap.dedent("""
            import atexit, os, runpy, signal, subprocess, sys, threading, time
            os.path.samefile = lambda first, second: True
            # A signal taken by another thread does not interrupt the read of readline: what happens
            # to one that lands just before readline blocks, and here every time.
            signal.pthread_sigmask(signal.SIG_BLOCK, [signal.SIGUSR1])
            def take():
                # Not this thread that takes the signals of the closed window (see `mode` below).
                signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGHUP, signal.SIGTERM})
                signal.sigwait([signal.SIGUSR1])
                time.sleep(0.3)  # readline is back in its read
                # The one signal this thread does take: blocked, the one it sends itself would
                # stay pending here and no program could ever notice it.
                signal.pthread_sigmask(signal.SIG_UNBLOCK, {signal.SIGTERM})
                signal.pthread_kill(threading.get_ident(), signal.SIGTERM)
            threading.Thread(target=take, daemon=True).start()
            popen, helper, sleeping, ending, asleep, suggestion, mode, sent = subprocess.Popen, *sys.argv[1:]
            if mode == "lost":  # the signals of the closed window go to this thread, not the main one
                threading.Thread(target=threading.Event().wait, daemon=True).start()
            if mode in ("held", "lost"):
                # held: the signals stay pending and never arrive; lost: they arrive, but elsewhere
                signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGHUP, signal.SIGTERM})
            if mode == "flood":
                # Hang ups without pause, from the moment the program leaves with its code. The
                # flooder lives in a session of its own: in the group of the window it would die
                # with the first hang up of the close, and the flood would never come.
                # The file `sent` says that a hang up was sent to the program while it was alive:
                # the flooder writes it only if, right after a `kill` that succeeded, the program
                # is not a zombie (`kill` also succeeds on a zombie, which never gets anything).
                # The program waits for that file at exit (up to 5 s) so that it is alive when the
                # first hang up is sent, however loaded the machine is. The test ends the flooder
                # (the file `sent.stop`, then waits for the pid in `sent.pid` to go) before it
                # reaps the program, so that no hang up can reach whatever gets the pid it leaves.
                gate, release = os.pipe()
                popen(["/bin/sh", "-c",
                       'echo $$ > "$2.pid"; read -r _;'
                       'while [ ! -e "$2.stop" ] && kill -HUP "$1" 2>/dev/null; do '
                       '[ -e "$2" ] || { if read -r line < "/proc/$1/stat"; then '
                       'case "$line" in *") Z "*) ;; *) : > "$2";; esac; fi; } 2>/dev/null; done',
                       "sh", str(os.getpid()), sent], stdin=gate, stdout=subprocess.DEVNULL,
                      stderr=subprocess.DEVNULL, start_new_session=True)
                def wait_for_the_flood():
                    # At exit, in the shutdown of Python: alive until a hang up has been sent.
                    deadline = time.monotonic() + 5
                    while not os.path.exists(sent) and time.monotonic() < deadline:
                        time.sleep(0.005)
                atexit.register(wait_for_the_flood)
                leave = sys.exit
                def exit_flooded(code=None):
                    os.write(release, b"\\n")
                    leave(code)
                sys.exit = exit_flooded
            def stand_in(argv):
                here = (argv[1] == "-v") == (sleeping == "password")
                return popen([sys.executable, "-c", asleep if here else "", ending])
            subprocess.Popen = stand_in
            sys.argv = [helper, "en", suggestion]
            runpy.run_path(helper, run_name="__main__")
        """)
        helper = str(ROOT / "shell/core/terminal_prompt.py")
        scratch = Path(self.enterContext(tempfile.TemporaryDirectory()))
        for number, (where, how, ending, code, mode) in enumerate(cases):
            sent = scratch / str(number)
            suggestion = both if ending == "chain" else single
            with self.subTest(where=where, how=how, ending=ending, mode=mode):
                child, master = pty.fork()
                if child == 0:
                    os.execv(sys.executable,  # noqa: S606 - this interpreter and a local fixture
                             [sys.executable, "-B", "-c", program, helper, where, ending, asleep,
                              suggestion, mode, str(sent)])
                status = None
                try:
                    def read_until(marker, master=master):
                        seen = b""
                        deadline = time.monotonic() + 10
                        while marker not in seen and time.monotonic() < deadline:
                            if select.select([master], [], [], 0.1)[0]:
                                seen += os.read(master, 1024)
                        self.assertIn(marker, seen)

                    def stop_flood(mode=mode, sent=sent):
                        """Ends the flooder while the program is still unreaped (a zombie keeps its
                        pid), so that no hang up can reach whatever gets that pid next."""
                        if mode != "flood":
                            return
                        pid_file = sent.with_name(sent.name + ".pid")
                        sent.with_name(sent.name + ".stop").touch()
                        deadline = time.monotonic() + 10
                        while time.monotonic() < deadline:
                            try:
                                flooder = int(pid_file.read_text())
                                state = Path(f"/proc/{flooder}/stat").read_text().rpartition(")")[2].split()[0]
                            except FileNotFoundError:
                                return  # never started, or gone
                            except (OSError, ValueError, IndexError):
                                state = ""  # the pid is being written: look again
                            if state == "Z":
                                return
                            time.sleep(0.02)

                    def wait_for_end(seconds, child=child):
                        deadline = time.monotonic() + seconds
                        while time.monotonic() < deadline:
                            # Looks without reaping: the program keeps its pid until the flood is over.
                            if os.waitid(os.P_PID, child, os.WEXITED | os.WNOHANG | os.WNOWAIT):
                                stop_flood()
                                # It has ended (seen above): reaping it does not wait.
                                return os.waitpid(child, os.WNOHANG)[1]
                            time.sleep(0.02)
                        return None

                    read_until(b"$ ")
                    if where != "prompt":
                        os.write(master, b"\r")
                        read_until(b"ASLEEP")
                    if how in ("term", "unnoticed"):
                        os.kill(child, signal.SIGTERM if how == "term" else signal.SIGUSR1)
                    else:
                        os.close(master)
                        master = None
                        # What foot does: SIGHUP to the group, SIGTERM 30 s later and SIGKILL at
                        # 60 s (here, without the long waits).
                        os.killpg(child, signal.SIGHUP)
                    if ending == "transaction":
                        status = wait_for_end(0.5)
                        self.assertIsNone(status)
                        os.killpg(child, signal.SIGTERM)
                        status = wait_for_end(0.5)
                        self.assertIsNone(status)
                        os.killpg(child, signal.SIGKILL)
                    if status is None:
                        status = wait_for_end(10)
                finally:
                    if master is not None:
                        os.close(master)
                    # pty.fork made it the leader: what it started goes with it.
                    if status is None:
                        os.kill(child, signal.SIGKILL)  # even if it has not made its session yet
                        stop_flood()
                        end_group(child)
                        reap(child, timeout=10)
                    elif group_running(child):
                        end_group(child)
                self.assertIsNotNone(status)
                self.assertEqual(os.waitstatus_to_exitcode(status), code)
                if mode == "flood":
                    self.assertTrue(sent.exists(), "no hang up was sent to the program while it was alive")

    def test_terminal_prompt_only_admits_the_fedora_commands(self):
        helper = runpy.run_path(ROOT / "shell/core/terminal_prompt.py")
        self.assertEqual(list(helper["INSTALL_COMMANDS"]),
                         ["sudo dnf install firewalld && sudo systemctl enable --now firewalld",
                          "sudo dnf install setroubleshoot-server"])
        for suggestion in ("sudo pacman -S ufw && sudo systemctl enable --now ufw",
                           "sudo apt install ufw && sudo ufw enable"):
            with (
                self.subTest(suggestion=suggestion),
                patch("os.geteuid", return_value=1000),
                patch("os.path.samefile", return_value=True),
                patch("sys.stdin.isatty", return_value=True),
                patch("subprocess.Popen") as run,
                patch("builtins.input") as prompt,
                patch("sys.stdout", new_callable=io.StringIO),
            ):
                self.assertEqual(helper["main"](["en", suggestion]), 1)
                run.assert_not_called()
                prompt.assert_not_called()

    def test_starting_the_shell_never_looks_for_mise_nor_offers_it(self):
        sources = {name: (ROOT / "shell" / name).read_text(encoding="utf-8")
                   for name in ("shell.qml", "core/MaintenanceService.qml", "core/ThemedTerminal.js")}
        for name, source in sources.items():
            with self.subTest(source=name):
                for leftover in ("mise-pending", "offer-mise", "offerMise"):
                    self.assertNotIn(leftover, source)
        # The only thing the service may run by itself is the probe, which the session instance turns off.
        service = sources["core/MaintenanceService.qml"]
        self.assertEqual(service.count("Process {"), 2)
        self.assertEqual(re.findall(r"\brunning:\s*([^\n]+)", service), ["maintenance.probeOnStart"])
        for starter in ("Component.onCompleted", "Timer"):
            self.assertNotIn(starter, service)
        shell = sources["shell.qml"]
        self.assertRegex(shell, r"id: sessionMaintenance\s+probeOnStart: false\n")
        self.assertEqual(set(re.findall(r"sessionMaintenance\.(\w+)", shell)), {"openComputer", "openTaskManager"})

    def test_mise_is_installed_from_the_menu_and_never_offered_unprompted(self):
        main = self.helper["main"]
        install = Mock(return_value=None)
        with (
            tempfile.TemporaryDirectory() as state,
            patch.dict(os.environ, {"XDG_STATE_HOME": state}),
            patch.dict(main.__globals__, {
                "has_foot_parent": lambda: True, "mise_binary": lambda: None, "install_mise": install,
            }),
            patch("os.geteuid", return_value=1000),
            patch("sys.stdin.isatty", return_value=True),
            patch("sys.stdout", new_callable=io.StringIO),
        ):
            self.assertEqual(main(["mise-pending"]), 2)
            self.assertEqual(main(["run-floating", "en", "offer-mise", ""]), 2)
            install.assert_not_called()
            self.assertEqual(os.listdir(state), [])
            main(["run-floating", "en", "install-mise", ""])
            install.assert_called_once_with()

    def test_the_installer_message_points_to_the_menu_entry(self):
        for language in ("es", "en"):
            with self.subTest(language=language):
                messages = json.loads((ROOT / f"i18n/{language}.json").read_text(encoding="utf-8"))
                path = " → ".join(messages[f"startmenu.{key}"] for key in ("install", "development", "mise"))
                self.assertIn(path, messages["install.mise_dependency"])

    def test_mise_update_previews_commands_then_runs_both_updates_if_confirmed(self):
        main = self.helper["main"]
        real_run = subprocess.run
        with (
            tempfile.TemporaryDirectory() as home,
            patch.dict(os.environ, {"HOME": home, "PATH": home, "XDG_CONFIG_HOME": home}),
            patch.dict(main.__globals__, {
                "has_foot_parent": lambda: True,
                "probe": lambda *_args, **_kwargs: "",
                "aur_helper": lambda: None,
            }),
            patch("os.geteuid", return_value=1000),
            patch("sys.stdout", new_callable=io.StringIO),
        ):
            binary = Path(home) / ".local/bin/mise"
            binary.parent.mkdir(parents=True)
            binary.touch(mode=0o700)
            commands = []

            def run(args, **kwargs):
                if args[0] == str(binary):
                    commands.append(args[1])
                    return SimpleNamespace(returncode=7 if args[1] == "self-update" else 0)
                self.assertNotEqual(args[0], "/usr/bin/curl")
                return real_run(args, timeout=kwargs.pop("timeout", 60), **kwargs)

            with patch("subprocess.run", side_effect=run), patch("builtins.input") as prompt:
                self.assertEqual(main(["run-floating", "en", "install-mise", ""]), 0)
                self.assertEqual(commands, [])
                prompt.side_effect = ["n"]
                self.assertEqual(main(["run-floating", "en", "update-mise", ""]), 0)
                self.assertEqual(commands, ["ls", "outdated"])
                commands.clear()
                prompt.side_effect = ["y", ""]
                self.assertEqual(main(["run-floating", "en", "update-mise", ""]), 7)
                self.assertEqual(commands, ["ls", "outdated", "self-update", "upgrade"])

    def test_tools_update_label_in_spanish_and_english(self):
        es = json.loads((ROOT / "i18n/es.json").read_text(encoding="utf-8"))
        en = json.loads((ROOT / "i18n/en.json").read_text(encoding="utf-8"))
        self.assertEqual(es["startmenu.update_mise"], "Herramientas")
        self.assertEqual(en["startmenu.update_mise"], "Tools")
        for key in ("startmenu.tools_step", "startmenu.tools_none_installed", "startmenu.tools_git_modules"):
            self.assertIn(key, es)
            self.assertIn(key, en)
            self.assertCountEqual(re.findall(r"\{\w+\}", es[key]), re.findall(r"\{\w+\}", en[key]))

    def test_tool_update_steps_include_and_omit_each_tool(self):
        steps_fn = self.helper["tool_update_steps"]
        proton_ref = self.helper["GAMING_FLATPAKS"]["proton-ge"]
        with tempfile.TemporaryDirectory() as home_str:
            home = Path(home_str)
            available_paths = set()
            probes = {}
            distro = [""]

            def fake_available(path):
                return str(path) in available_paths

            def fake_which(name):
                candidate = f"/usr/bin/{name}"
                return candidate if candidate in available_paths else None

            def fake_probe(*args, **_kwargs):
                return probes.get(args, "")

            with (
                patch.dict(os.environ, {"HOME": home_str, "PATH": home_str, "XDG_CONFIG_HOME": home_str}),
                patch.dict(steps_fn.__globals__, {
                    "available": fake_available,
                    "probe": fake_probe,
                    "distribution": lambda: distro[0],
                }),
                patch("shutil.which", side_effect=fake_which),
                self.helper["using_language"]("es"),
            ):
                # Nothing installed -> empty list.
                self.assertEqual(steps_fn(), [])

                # Standalone mise -> self-update + upgrade.
                local_mise = str(home / ".local/bin/mise")
                available_paths.add(local_mise)
                self.assertEqual(steps_fn(), [
                    ("mise", [local_mise, "self-update", "--yes"]),
                    ("mise", [local_mise, "upgrade"]),
                ])

                # System mise -> upgrade only.
                available_paths.remove(local_mise)
                available_paths.add("/usr/bin/mise")
                self.assertEqual(steps_fn(), [("mise", ["/usr/bin/mise", "upgrade"])])
                available_paths.clear()

                # Flatpak without apps -> omitted.
                available_paths.add("/usr/bin/flatpak")
                self.assertEqual(steps_fn(), [])

                # Flatpak user apps (e.g., Heroic/LocalSend/Sober) -> user update only.
                user_list = ("/usr/bin/flatpak", "list", "--user", "--app", "--columns=ref")
                system_list = ("/usr/bin/flatpak", "list", "--system", "--app", "--columns=ref")
                probes[user_list] = "app/com.heroicgameslauncher.hgl/x86_64/stable\n"
                self.assertEqual(steps_fn(), [
                    ("Flatpak (Usuario)", ["/usr/bin/flatpak", "update", "--user", "-y"]),
                ])

                # Flatpak system apps too -> both scopes.
                probes[system_list] = "app/org.localsend.localsend_app/x86_64/stable\n"
                self.assertEqual(steps_fn(), [
                    ("Flatpak (Usuario)", ["/usr/bin/flatpak", "update", "--user", "-y"]),
                    ("Flatpak (Sistema)", ["/usr/bin/flatpak", "update", "--system", "-y"]),
                ])

                # Proton-GE present in user scope -> explicit Proton-GE step.
                proton_user = ("/usr/bin/flatpak", "info", "--user", "--show-ref", "--", proton_ref)
                probes[proton_user] = f"{proton_ref}\n"
                self.assertEqual(steps_fn(), [
                    ("Flatpak (Usuario)", ["/usr/bin/flatpak", "update", "--user", "-y"]),
                    ("Flatpak (Sistema)", ["/usr/bin/flatpak", "update", "--system", "-y"]),
                    ("Proton-GE (Usuario)", ["/usr/bin/flatpak", "update", "--user", "-y", "--", proton_ref]),
                ])
                probes.clear()
                available_paths.clear()

                # npm AI tools (codex, opencode): omitted without npm, included with npm.
                codex_bin = str(home / ".local/bin/codex")
                opencode_bin = str(home / ".local/bin/opencode")
                available_paths.update({codex_bin, opencode_bin})
                self.assertEqual(steps_fn(), [])
                available_paths.add("/usr/bin/npm")
                prefix = str(home / ".local")
                self.assertEqual(steps_fn(), [
                    ("Codex", ["/usr/bin/npm", "install", "-g", "--ignore-scripts", "--include=optional",
                               "--prefix", prefix, "@openai/codex@latest"]),
                    ("OpenCode", ["/usr/bin/npm", "install", "-g", "--ignore-scripts", "--include=optional",
                                  "--prefix", prefix, "opencode-ai@latest"]),
                ])
                available_paths.clear()

                # AUR helper on Arch: omitted without foreign packages, included when foreign packages exist.
                distro[0] = "arch"
                available_paths.update({"/usr/bin/yay", "/usr/bin/pacman"})
                self.assertEqual(steps_fn(), [])
                probes[("/usr/bin/pacman", "-Qmq")] = "example-aur\n"
                self.assertEqual(steps_fn(), [("AUR", ["/usr/bin/yay", "-Sua"])])
                probes.clear()
                available_paths.clear()
                distro[0] = ""

                # External Git modules: included only when a non-symlink module has MODULE_SOURCE_FILE.
                module_dir = home / "swayshell/modules/custom"
                module_dir.mkdir(parents=True)
                self.assertEqual(steps_fn(), [])
                source_meta = module_dir / self.helper["MODULE_SOURCE_FILE"]
                source_meta.write_text('{"url": "https://example.invalid/mod.git"}\n', encoding="utf-8")
                self.assertEqual(steps_fn(), [
                    ("Módulos externos", [sys.executable, "-B", str(ROOT / "bin/swayshellctl"), "module", "update"]),
                ])
                source_meta.unlink()
                self.assertEqual(steps_fn(), [])

    def test_execute_tools_update_prints_visible_steps_confirms_and_rechecks(self):
        main = self.helper["main"]
        proton_ref = self.helper["GAMING_FLATPAKS"]["proton-ge"]
        with tempfile.TemporaryDirectory() as home_str:
            home = Path(home_str)
            local_mise = str(home / ".local/bin/mise")
            codex_bin = str(home / ".local/bin/codex")
            available_paths = set()
            probes = {}

            def fake_available(path):
                return str(path) in available_paths

            def fake_which(name):
                candidate = f"/usr/bin/{name}"
                return candidate if candidate in available_paths else None

            def fake_probe(*args, **_kwargs):
                return probes.get(args, "")

            with (
                patch.dict(os.environ, {"HOME": home_str, "PATH": home_str, "XDG_CONFIG_HOME": home_str}),
                patch.dict(main.__globals__, {
                    "has_foot_parent": lambda: True,
                    "available": fake_available,
                    "probe": fake_probe,
                    "aur_helper": lambda: None,
                }),
                patch("os.geteuid", return_value=1000),
                patch("shutil.which", side_effect=fake_which),
                patch("sys.stdout", new_callable=io.StringIO) as output,
                patch("builtins.input") as prompt,
                patch("subprocess.run", return_value=SimpleNamespace(returncode=0)) as run,
            ):
                # No tools installed -> prints notice and exits 0 without running commands.
                prompt.side_effect = [""]
                self.assertEqual(main(["run-floating", "es", "update-mise", ""]), 0)
                self.assertIn("No hay herramientas instaladas para actualizar.", output.getvalue())
                run.assert_not_called()

                # Populate mise, Flatpak, Proton-GE, Codex, and an external Git module.
                available_paths.update({local_mise, "/usr/bin/flatpak", "/usr/bin/npm", codex_bin})
                probes[("/usr/bin/flatpak", "list", "--user", "--app", "--columns=ref")] = (
                    "app/org.vinegarhq.Sober/x86_64/stable\n"
                )
                probes[("/usr/bin/flatpak", "info", "--user", "--show-ref", "--", proton_ref)] = f"{proton_ref}\n"
                module_dir = home / "swayshell/modules/custom"
                module_dir.mkdir(parents=True)
                (module_dir / self.helper["MODULE_SOURCE_FILE"]).write_text("{}\n", encoding="utf-8")

                # Declined -> lists every present tool and runs only mise preview.
                output.seek(0)
                output.truncate()
                prompt.side_effect = ["n"]
                self.assertEqual(main(["run-floating", "es", "update-mise", ""]), 0)
                text = output.getvalue()
                self.assertIn("Acción · Herramientas", text)
                for expected in ("[mise]", "[Flatpak (Usuario)]", "[Proton-GE (Usuario)]",
                                 "[Codex]", "[Módulos externos]", "flatpak update --user -y",
                                 proton_ref, "@openai/codex@latest", "module update"):
                    self.assertIn(expected, text)
                self.assertEqual([call.args[0] for call in run.call_args_list], [
                    [local_mise, "ls"],
                    [local_mise, "outdated"],
                ])

                # Confirmed -> runs every step with fixed argv and no shell.
                run.reset_mock()
                prompt.side_effect = ["s", ""]
                self.assertEqual(main(["run-floating", "es", "update-mise", ""]), 0)
                for call in run.call_args_list:
                    self.assertFalse(call.kwargs.get("shell", False))
                self.assertEqual([call.args[0] for call in run.call_args_list], [
                    [local_mise, "ls"],
                    [local_mise, "outdated"],
                    [local_mise, "self-update", "--yes"],
                    [local_mise, "upgrade"],
                    ["/usr/bin/flatpak", "update", "--user", "-y"],
                    ["/usr/bin/flatpak", "update", "--user", "-y", "--", proton_ref],
                    ["/usr/bin/npm", "install", "-g", "--ignore-scripts", "--include=optional",
                     "--prefix", str(home / ".local"), "@openai/codex@latest"],
                    [sys.executable, "-B", str(ROOT / "bin/swayshellctl"), "module", "update"],
                ])

                # State changes before confirmation completes -> aborts without running updates.
                run.reset_mock()
                mutated = [False]

                def mutate_on_confirm(_prompt=""):
                    if not mutated[0]:
                        mutated[0] = True
                        available_paths.remove(codex_bin)
                        return "s"
                    return ""

                prompt.side_effect = mutate_on_confirm
                self.assertEqual(main(["run-floating", "es", "update-mise", ""]), 1)
                self.assertEqual([call.args[0] for call in run.call_args_list], [
                    [local_mise, "ls"],
                    [local_mise, "outdated"],
                ])

class ExeHandlerTests(unittest.TestCase):
    def setUp(self):
        isolate_profile(self)
        self.handler = runpy.run_path(str(MODULE / "maintenance.py"))["exe_handler"]
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(Path, "home", return_value=self.home))
        self.enterContext(patch.dict(os.environ, {"XDG_DATA_HOME": str(self.home / ".local/share")}))
        self.desktop = self.handler.desktop_path()
        self.env = {"XDG_CONFIG_HOME": str(self.home / ".config"), "XDG_CURRENT_DESKTOP": "sway"}

    def test_register_and_remove_exe_defaults_preserving_other_handlers(self):
        types = (
            "application/x-ms-dos-executable", "application/vnd.microsoft.portable-executable",
            "application/x-msdownload", "application/x-msi", "application/x-ms-installer",
            "application/vnd.ms-msi", "application/x-swayshell-exe",
        )
        self.assertEqual(self.handler.MIME_TYPES, types)
        config = Path(self.env["XDG_CONFIG_HOME"]) / "sway-mimeapps.list"
        config.parent.mkdir()
        previous = (
            "[Default Applications]\napplication/x-msi=other.desktop;fallback.desktop;\n"
            "text/plain=editor.desktop;\n[Added Associations]\napplication/x-msi=other.desktop;\n"
        )
        config.write_text(previous)
        other_desktop = self.desktop.with_name("other.desktop")
        other_desktop.parent.mkdir(parents=True)
        other_desktop.write_text("[Desktop Entry]\nName=Other Handler\n")
        defaults = dict.fromkeys(types, "other.desktop")

        def xdg(args, env, *, required):
            self.assertTrue(required)
            if args[0] == "/usr/bin/update-desktop-database":
                self.assertEqual(args[1:], [str(self.desktop.parent)])
                return ""
            if args[0] == "/usr/bin/update-mime-database":
                return ""
            self.assertEqual(args, ["/usr/bin/xdg-mime", "default", "swayshell-run-exe.desktop", *types])
            staging = Path(env["XDG_CONFIG_HOME"])
            self.assertNotEqual(staging, config.parent)
            (staging / "mimeapps.list").write_text("[Default Applications]\n" + "".join(
                f"{mime}=swayshell-run-exe.desktop\n" for mime in types
            ))
            return ""

        with patch.object(self.handler, "current_defaults", return_value=defaults), \
                patch.object(self.handler, "xdg", side_effect=xdg) as call:
            self.handler.configure(True, self.env, expected=defaults)
            self.assertTrue(self.handler.registered())
            entry = self.desktop.read_text()
            self.assertIn(f'Exec={self.handler.open_command()} %f\n', entry)
            self.assertIn(f'MimeType={";".join(types)};\n', entry)
            self.assertIn("NoDisplay=true\n", entry)
            self.assertIn("Terminal=false\n", entry)
            self.assertIn("Name=Ejecutar con Proton\n", entry)
            self.assertFalse((self.home / ".local/share/swayshell").exists())
            self.assertIn("application/x-msi=swayshell-run-exe.desktop;other.desktop;fallback.desktop;",
                          config.read_text())
            self.handler.configure(False, self.env)
            self.assertFalse(self.handler.registered())
            self.assertFalse(self.desktop.exists())
            self.assertEqual(config.read_text(), previous)
            self.assertEqual(other_desktop.read_text(), "[Desktop Entry]\nName=Other Handler\n")
            self.assertEqual(call.call_count, 5)

    def test_registration_rejects_foreign_files_and_links_with_reserved_names(self):
        foreign = self.home / "foreign"
        foreign.write_text("user contents\n")
        self.desktop.parent.mkdir(parents=True)
        for symlink in (False, True):
            with self.subTest(symlink=symlink), patch.object(self.handler, "xdg") as xdg:
                if symlink:
                    self.desktop.symlink_to(foreign)
                else:
                    self.desktop.write_text(foreign.read_text())
                try:
                    for enable in (True, False):
                        with self.assertRaises(OSError):
                            self.handler.configure(enable, self.env)
                    xdg.assert_not_called()
                    self.assertEqual(self.desktop.read_text(), "user contents\n")
                    self.assertEqual(self.desktop.is_symlink(), symlink)
                finally:
                    self.desktop.unlink()
        self.assertEqual(foreign.read_text(), "user contents\n")


class ExeLauncherTests(unittest.TestCase):
    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.bin = self.home / "bin"
        self.bin.mkdir()
        self.launcher = MODULE / "run-exe.sh"
        self.cache = self.home / "cache" / "swayshell-exe"
        self.argv = self.home / "argv"
        self.notification = self.home / "notification"
        self.env = {"HOME": str(self.home), "XDG_CACHE_HOME": str(self.cache.parent),
                    "PATH": f"{self.bin}:/usr/bin", "EXE_ARGV": str(self.argv), "EXE_NOTIFY": str(self.notification),
                    # Fixed, so that the language does not depend on the machine running the tests.
                    "LANG": "en_US.UTF-8"}
        self.stub("umu-run", 'printf "%s\\0" "$PWD" "$WINEPREFIX" "$GAMEID" "$PROTONPATH" "$@" > "$EXE_ARGV"\n'
                  'exit "${EXE_STATUS:-0}"\n')
        self.stub("notify-send", 'printf "%s\\0" "$@" > "$EXE_NOTIFY"\n')

    def stub(self, command, body):
        path = self.bin / command
        path.write_text(f"#!/usr/bin/bash\n{body}")
        path.chmod(0o700)

    def launch(self, target):
        return subprocess.run(  # noqa: S603 - repository script with a temporary program path and commands
            [str(self.launcher), str(target)], env=self.env, check=False, timeout=10,
        ).returncode

    def isolate_launcher_path(self):
        for tool in ("realpath", "mkdir", "chmod", "flock", "date", "mktemp", "ln", "readlink", "rm"):
            (self.bin / tool).symlink_to(Path("/usr/bin") / tool)
        self.env["PATH"] = str(self.bin)

    def test_launches_exe_and_msi_with_their_own_directory_and_argv(self):
        for name, prefix, gameid, protonpath in (
            ("game & test.ExE", str(self.home / ".local/share/umu/default"), "umu-default", "GE-Proton"),
            ("setup & test.MsI", str(self.home / "custom prefix"), "custom", "/custom proton"),
        ):
            with self.subTest(name=name):
                target = self.home / name
                target.touch()
                start = ["msiexec", "/i"] if target.suffix.casefold() == ".msi" else []
                if start:
                    self.env.update(WINEPREFIX=prefix, GAMEID=gameid, PROTONPATH=protonpath)
                self.assertEqual(self.launch(target), 0)
                self.assertEqual(os.fsdecode(self.argv.read_bytes()).split("\0")[:-1],
                                 [str(self.home), prefix, gameid, protonpath, *start, str(target)])
                latest = self.cache / "latest.log"
                self.assertTrue(latest.is_symlink())
                self.assertEqual(stat.S_IMODE(latest.stat().st_mode), 0o600)
                self.assertEqual(latest.read_bytes().splitlines()[0], b"swayshell exe log")

    def test_failure_notification_is_plain_text_without_html_entities(self):
        target = self.home / "a\\&<b>.exe"
        target.touch()
        self.env["EXE_STATUS"] = "23"
        self.assertEqual(self.launch(target), 23)
        argv = os.fsdecode(self.notification.read_bytes()).split("\0")[:-1]
        self.assertEqual(argv[0], "--")
        # Plain text, no HTML entities; the backslash is doubled because
        # notify-send interprets backslash escapes, so the user sees it once.
        self.assertIn(r"a\\&<b>.exe (exit 23)", argv[2])
        self.assertNotIn("&amp;", argv[2])
        self.assertNotIn("&lt;", argv[2])

    def test_failure_notification_replaces_control_characters_in_the_name(self):
        target = self.home / "a\nb\x1b[31mc\td.exe"
        target.touch()
        self.env["EXE_STATUS"] = "23"
        self.assertEqual(self.launch(target), 23)
        body = os.fsdecode(self.notification.read_bytes()).split("\0")[:-1][2]
        self.assertIn("a�b�[31mc�d.exe (exit 23)", body)
        self.assertEqual(body.count("\n"), 0)
        self.assertNotIn("\x1b", body)

    def test_failure_notification_applies_the_display_name_rule_in_any_locale(self):
        # The same rule as display_name in cleanup.py, not only the control characters:
        # U+202E (bidi override, Cf), U+2028/2029 (separators), U+0085 (C1), a zero-width space (Cf).
        spec = importlib.util.spec_from_file_location("cleanup_for_run_exe_test", MODULE / "cleanup.py")
        cleanup = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cleanup)
        name = "x\u202egnp\u2028a\u2029b\u0085c\u200bd\\e é.exe"
        target = self.home / name
        target.touch()
        for locale in ("C", "POSIX", "C.UTF-8", "en_US.UTF-8"):
            with self.subTest(locale=locale):
                self.env.update(LC_ALL=locale, EXE_STATUS="23")
                self.assertEqual(self.launch(target), 23)
                body = os.fsdecode(self.notification.read_bytes()).split("\0")[:-1][2]
                expected = cleanup.display_name(str(target)).replace("\\", "\\\\")
                # LC_ALL also picks the language (es under C), so only the name and what follows it are fixed.
                self.assertIn(f"{expected} (", body)
                self.assertEqual(expected.count("\ufffd"), 5)
                for forbidden in ("\u202e", "\u2028", "\u2029", "\u0085", "\u200b"):
                    self.assertNotIn(forbidden, body)
                self.assertIn("é", body)  # letters are not cut

    def test_failure_notification_without_python_replaces_everything_but_printable_ascii(self):
        target = self.home / "x\u202egnp\u2028é\\.exe"
        target.touch()
        self.isolate_launcher_path()
        self.env.update(LC_ALL="C", EXE_STATUS="23")
        self.assertEqual(self.launch(target), 23)
        body = os.fsdecode(self.notification.read_bytes()).split("\0")[:-1][2]
        self.assertNotIn("\u202e", body)
        self.assertNotIn("\u2028", body)
        self.assertNotIn("é", body)
        # LC_ALL=C with no config.json: the default language is Spanish, and the
        # accented word must reach notify-send intact even without python.
        self.assertIn("\\\\.exe (código 23)", body)
        self.assertIn("código", body)

    def test_runner_rejects_relative_paths_symlinked_files_and_symlinked_parents(self):
        target = self.home / "real.exe"
        target.touch()
        link = self.home / "linked.exe"
        link.symlink_to(target)
        folder = self.home / "linked-folder"
        folder.symlink_to(self.home, target_is_directory=True)
        for value in ("relative.exe", link, folder / target.name, self.home / "missing.msi"):
            with self.subTest(value=value):
                self.assertEqual(self.launch(value), 2)
                self.assertFalse(self.argv.exists())
                self.assertIn(b"Select an existing .exe or .msi file.", self.notification.read_bytes())

    def test_launches_zipapp_when_umu_is_absent_from_path(self):
        original = self.bin / "umu-run"
        zipapp = self.home / "umu-run"
        original.rename(zipapp)
        self.isolate_launcher_path()
        script = self.launcher.read_text().replace("/usr/local/bin/umu-run", str(zipapp))
        self.launcher = self.home / "run-exe.sh"
        self.launcher.write_text(script)
        self.launcher.chmod(0o700)
        target = self.home / "test.exe"
        target.touch()
        self.assertEqual(self.launch(target), 0)
        self.assertEqual(os.fsdecode(self.argv.read_bytes()).split("\0")[-2], str(target))

    def isolate_system_umu(self):
        script = self.launcher.read_text()
        self.assertIn("umu=/usr/local/bin/umu-run", script)
        # A copy inside the same tree layout, so that no system-wide umu-run is ever reached.
        self.launcher = self.home / "tree/shell/modules/startmenu/run-exe.sh"
        self.launcher.parent.mkdir(parents=True, exist_ok=True)
        self.launcher.write_text(script.replace("/usr/local/bin/umu-run", str(self.home / "no-umu-run")))
        self.launcher.chmod(0o700)
        library = self.home / "tree/lib"
        if not library.exists():
            library.symlink_to(MODULE.parents[2] / "lib", target_is_directory=True)

    def test_missing_umu_notifies_and_preserves_unowned_logs_during_pruning(self):
        (self.bin / "umu-run").unlink()
        self.isolate_system_umu()
        self.isolate_launcher_path()
        self.cache.mkdir(parents=True)
        for index in range(32):
            (self.cache / f"launch-2000-{index:02d}.log").write_text("swayshell exe log\n")
        foreign = self.cache / "launch-1900-foreign.log"
        foreign.write_text("unrelated\n")
        linked = self.cache / "launch-1900-link.log"
        linked.symlink_to(self.cache / "launch-2000-31.log")
        target = self.home / "test.exe"
        target.touch()
        self.assertEqual(self.launch(target), 127)
        self.assertEqual(foreign.read_text(), "unrelated\n")
        self.assertTrue(linked.is_symlink())
        self.assertEqual(len(list(self.cache.glob("launch-*.log"))), 32)
        self.assertIn(b"umu-run is missing.", self.notification.read_bytes())

    def test_a_failure_after_a_long_run_is_not_reported_as_unable_to_open(self):
        script = self.launcher.read_text()
        self.assertIn("early_failure_seconds=30\n", script)
        # A copy with a short threshold, so that the test does not wait half a minute.
        self.launcher = self.home / "run-exe.sh"
        self.launcher.write_text(script.replace("early_failure_seconds=30\n", "early_failure_seconds=1\n"))
        self.launcher.chmod(0o700)
        self.stub("umu-run", "sleep 2\nexit 3\n")
        target = self.home / "game.exe"
        target.touch()
        registry = self.home / ".local/share/umu/default/system.reg"
        # On the first launch the time includes the preparation: do not claim that the program was used.
        for prepared in (False, True):
            with self.subTest(prepared=prepared):
                if prepared:
                    registry.parent.mkdir(parents=True, exist_ok=True)
                    registry.touch()
                self.assertEqual(self.launch(target), 3)
                body = os.fsdecode(self.notification.read_bytes()).split("\0")[-2]
                self.assertIn(f"{target} ended with exit 3. Log: ", body)
                self.assertNotIn("Could not open", body)
                self.assertEqual("The Windows environment setup or " in body, not prepared)

    def test_first_environment_preparation_is_announced_before_launching(self):
        self.stub("notify-send", 'printf "%s\\0" "$@" >> "$EXE_NOTIFY"\n')
        # The program keeps what had been notified when it started.
        self.stub("umu-run", 'cp -- "$EXE_NOTIFY" "$EXE_ARGV"\nmkdir -p -- "$WINEPREFIX"\n'
                  ': > "$WINEPREFIX/system.reg"\n')
        target = self.home / "game.exe"
        target.touch()
        self.assertEqual(self.launch(target), 0)
        self.assertIn(b"for the first time", self.argv.read_bytes())
        self.notification.unlink()
        self.assertEqual(self.launch(target), 0)
        self.assertFalse(self.notification.exists())

    def assert_notifications(self, language, *, python_fails=False):
        """Run every failure path and compare the body of each notification."""
        shutil.rmtree(self.cache, ignore_errors=True)
        for tool in self.bin.iterdir():
            tool.unlink()
        if python_fails:
            self.stub("python3", "exit 1\n")  # The launcher then picks the language in shell.
        self.stub("umu-run", 'exit 23\n')
        self.stub("notify-send", 'printf "%s\\0" "$@" > "$EXE_NOTIFY"\n')
        self.env.update(PATH=f"{self.bin}:/usr/bin", XDG_CACHE_HOME=str(self.cache.parent))
        self.launcher = MODULE / "run-exe.sh"  # A failed subtest must not leave the rewritten copy behind.
        target = self.home / "test & game.exe"
        target.touch()
        unsupported = self.home / "test.txt"
        unsupported.touch()
        bodies = []

        def run(path, status):
            self.notification.unlink(missing_ok=True)
            self.assertEqual(self.launch(path), status)
            bodies.append(os.fsdecode(self.notification.read_bytes()).split("\0")[-2])

        run(self.home / "missing.exe", 2)
        run(unsupported, 2)
        run(target, 23)
        failed = (self.cache / "latest.log").resolve()
        self.env["XDG_CACHE_HOME"] = str(target)  # A file cannot hold the log directory.
        run(target, 1)
        self.env["XDG_CACHE_HOME"] = str(self.cache.parent)
        self.isolate_system_umu()
        (self.bin / "umu-run").unlink()
        self.isolate_launcher_path()
        if not python_fails:
            (self.bin / "python3").symlink_to("/usr/bin/python3")
        run(target, 127)
        missing = (self.cache / "latest.log").resolve()

        name = str(target)  # Plain text: no HTML entities.
        expected = {
            "es": ["Selecciona un archivo .exe o .msi que exista."] * 2 + [
                f"No se pudo abrir {name} (código 23). Registro: {failed}",
                "No se pudo crear el registro de ejecución.",
                f"Falta umu-run. Registro: {missing}"],
            "en": ["Select an existing .exe or .msi file."] * 2 + [
                f"Could not open {name} (exit 23). Log: {failed}",
                "Could not create the launch log.",
                f"umu-run is missing. Log: {missing}"],
        }[language]
        self.assertEqual(bodies, expected)

    def test_notifications_use_configured_language_before_locale(self):
        config = self.home / ".config/swayshell/config.json"
        config.parent.mkdir(parents=True)
        for language, locale in (("es", "en_US.UTF-8"), ("en", "es_ES.UTF-8")):
            with self.subTest(language=language):
                config.write_text(json.dumps({"lang": language}))
                self.env.update(LANG=locale)
                self.assert_notifications(language)

    def test_notifications_follow_locale_precedence_without_configured_language(self):
        for override, messages, lang, language in (
            ("", "", "es_ES.UTF-8", "es"), ("", "es_ES.UTF-8", "en_US.UTF-8", "es"),
            ("en_US.UTF-8", "es_ES.UTF-8", "es_ES.UTF-8", "en"), ("", "", "", "es"),
            # The installer's rule: English only for en, en_*, en-*, en.* and en@*.
            ("", "", "fr_FR.UTF-8", "es"), ("C", "", "en_US.UTF-8", "es"), ("", "", "english", "es"),
            ("en-GB", "", "es_ES.UTF-8", "en"), ("", "en.UTF-8", "es_ES.UTF-8", "en"),
            ("", "", "en@euro", "en"),
        ):
            with self.subTest(override=override, messages=messages, lang=lang):
                self.env.update(LC_ALL=override, LC_MESSAGES=messages, LANG=lang)
                self.assert_notifications(language)

    def test_notifications_with_damaged_config_follow_the_installer_rule(self):
        config = self.home / ".config/swayshell/config.json"
        config.parent.mkdir(parents=True)
        for content, locale, language in (
            (b"{broken", "en_US.UTF-8", "en"), (b"\xff\xfe", "fr_FR.UTF-8", "es"), (b"[]", "en_US.UTF-8", "en"),
            (b'{"lang": "fr"}', "en_US.UTF-8", "en"), (b'{"lang": "en", "bar": 5}', "es_ES.UTF-8", "en"),
            (b'{"a": 1, "a": 2}', "en_US.UTF-8", "en"), (b'{"x": 1e999}', "es_ES.UTF-8", "es"),
        ):
            with self.subTest(content=content, locale=locale):
                config.write_bytes(content)
                self.env.update(LC_ALL="", LC_MESSAGES="", LANG=locale)
                self.assert_notifications(language)

    def test_notifications_fall_back_to_the_shell_rule_when_python_fails(self):
        config = self.home / ".config/swayshell/config.json"
        config.parent.mkdir(parents=True)
        # The installer's rule for the locale, with no config.json and with a damaged one.
        for content, locale, language in (
            (None, "en_US.UTF-8", "en"), (None, "fr_FR.UTF-8", "es"), (None, "es_ES.UTF-8", "es"),
            (b"{broken", "en_US.UTF-8", "en"), (b"{broken", "fr_FR.UTF-8", "es"),
        ):
            with self.subTest(content=content, locale=locale):
                config.unlink(missing_ok=True)
                if content is not None:
                    config.write_bytes(content)
                self.env.update(LC_ALL="", LC_MESSAGES="", LANG=locale)
                self.assert_notifications(language, python_fails=True)

    @unittest.skipUnless(shutil.which("shellcheck"), "ShellCheck is unavailable")
    def test_launcher_passes_shellcheck(self):
        result = subprocess.run(  # noqa: S603 - local linter and a fixed repository script
            [shutil.which("shellcheck"), str(self.launcher)], capture_output=True, text=True, check=False, timeout=10,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


# Carga maintenance.py (argv[2]) con todo lo externo simulado: cada orden es el hijo falso.
SIGNAL_DRIVER = """import runpy, subprocess, sys
from pathlib import Path
folder, module, child, mode = sys.argv[1:]
helper = runpy.run_path(module, run_name="signal_probe_maintenance")
run = subprocess.run


def fake(args, **_options):
    name = "makepkg" if mode == "aur" else args[0]
    return run([sys.executable, "-I", "-c", child, folder, name], check=False)


def fetched(args, *_args, **_options):
    (Path(args[-1]) / ".git").mkdir(parents=True)
    return 0


built = iter([None, "yay"])
function = helper["ensure_aur_helper" if mode == "aur" else "execute_tools_update"]
function.__globals__.update(
    aur_helper=lambda: next(built), package_context=lambda *_: (helper["PACMAN"],),
    package_names=lambda *_: [], available=lambda *_: True, probe=lambda *_: True,
    confirm_command=fetched, confirm=lambda *_: True, recipe_files=lambda *_: [],
    recipe_rows=lambda *_: [], mise_binary=lambda: None,
    tool_update_steps=lambda: [("AUR", ["first"]), ("Flatpak", ["second"])])
subprocess.run = fake
try:
    function()
except KeyboardInterrupt:
    print("INTERRUPTED")
    sys.exit(3)
"""


class TransactionSignalTests(unittest.TestCase):
    """Ctrl+C o cerrar el terminal no cortan una compilación con instalación ni una actualización."""

    def interrupted(self, mode, ready, signum):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        status, output = signal_group(
            [sys.executable, "-B", "-c", SIGNAL_DRIVER, str(folder), str(MODULE / "maintenance.py"),
             FAKE_CHILD, mode],
            folder / f"{ready}.started", signum, env={**os.environ, "TMPDIR": str(folder)})
        return folder, status, output

    def test_the_helper_build_and_each_tool_update_end_and_nothing_else_starts(self):
        for mode, name in (("aur", "makepkg"), ("tools", "first")):
            for signum in (signal.SIGINT, signal.SIGHUP):
                with self.subTest(mode=mode, signal=signum.name):
                    folder, status, output = self.interrupted(mode, name, signum)
                    self.assertTrue((folder / f"{name}.done").exists(), output)
                    self.assertFalse((folder / "second.started").exists(), output)
                    self.assertEqual(status, 3, output)

    def test_the_root_process_of_an_elevated_command_survives_a_closed_terminal(self):
        guard = runpy.run_path(str(MODULE / "maintenance.py"))["root_guarded"]
        self.assertEqual(guard(["/usr/bin/mise", "upgrade"]), ["/usr/bin/mise", "upgrade"])
        done = Path(self.enterContext(tempfile.TemporaryDirectory())) / "done"
        # Signalled as sudo would relay them and then writing where nobody reads any more.
        script = 'for name in HUP INT TERM; do kill -s "$name" $$; done; echo progress; : > "$1"'
        command = guard(["/usr/bin/sudo", "--", "/bin/sh", "-c", script, "sh", str(done)])
        self.assertEqual(command[:4], ["/usr/bin/sudo", "--", "/usr/bin/env", "--ignore-signal=HUP,INT,TERM,PIPE"])
        read, write = os.pipe()
        os.close(read)
        self.addCleanup(os.close, write)
        # Without sudo: what it would run as root.
        subprocess.run(command[2:], stdout=write, stderr=subprocess.DEVNULL, check=False, timeout=30)  # noqa: S603 - literal test script and temporary path, without sudo
        self.assertTrue(done.exists())

    def test_a_hang_up_or_a_termination_of_this_program_waits_for_the_command(self):
        held = runpy.run_path(str(MODULE / "maintenance.py"))["interrupt_held"]
        for signum in (signal.SIGHUP, signal.SIGTERM):
            with self.subTest(signal=signum.name):
                # Sin el aplazamiento lo recibe este manejador en mitad de la orden.
                previous = signal.signal(signum, lambda *_: self.fail("the signal was not held"))
                self.addCleanup(signal.signal, signum, previous)
                mask = signal.pthread_sigmask(signal.SIG_BLOCK, ())
                ended = []
                with self.assertRaises(KeyboardInterrupt), held():
                    signal.raise_signal(signum)
                    ended.append(True)
                self.assertEqual(ended, [True])
                self.assertEqual(signal.pthread_sigmask(signal.SIG_BLOCK, ()), mask)
