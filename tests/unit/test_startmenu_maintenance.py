import io
import json
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
import unittest
from unittest.mock import Mock, patch


ROOT = Path(__file__).resolve().parents[2]
MODULE = ROOT / "shell/modules/startmenu"
ARCH_SIGNATURES = (
    "SigLevel = PackageRequired\nSigLevel = PackageTrustedOnly\n"
    "SigLevel = DatabaseRequired\nSigLevel = DatabaseTrustedOnly\n"
)


class MaintenanceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.helper = runpy.run_path(str(MODULE / "maintenance.py"))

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
                         [*expected, "install", "mesa-dri-drivers"])
        self.assertEqual(command("mesa", "", {"manager": "fedora", "mesa": True, "mesa_installed": True}),
                         [*expected, "upgrade", "mesa-dri-drivers"])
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
                ("core\nextra\nomarchy\n", "arch-external"),
                ("", ""),
            ):
                def probe(_executable, flag, *args):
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
            def probe(_executable, flag, *args):
                if flag == "--repo-list":
                    return "core\nextra\n"
                if flag == "--verbose":
                    return global_policy
                settings = core if args[0] == "core" else extra + repo_policy
                return "\n".join(line for line in settings.splitlines() if line.split(" =", 1)[0] in args[2:])

            with self.subTest(global_policy=global_policy, repo_policy=repo_policy), patch.dict(manager.__globals__, {
                "probe": probe,
            }):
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
        probe = Mock(side_effect=[
            '01:00.0 "VGA compatible controller [0300]" "AMD [1002]" "Radeon [cccc]"\n',
            "mesa-dri-drivers-25.3.0-1.fc45.x86_64\n", "UTC\n",
        ])
        with patch.dict(capabilities.__globals__, {
            "manager": lambda: "fedora", "distribution": lambda: "fedora", "available": Mock(), "probe": probe,
            "flathub_scope": lambda: None,
        }):
            caps = capabilities()
        self.assertEqual(caps["distribution"], "fedora")
        self.assertTrue(caps["mesa_installed"])
        self.assertEqual(caps["zones"], ["UTC"])
        probe.assert_called_with("/usr/bin/timedatectl", "--no-pager", "list-timezones", timeout=8)

    def test_terminal_launches_foot_in_a_user_unit_with_explicit_arguments(self):
        qml = (MODULE.parents[1] / "core/MaintenanceService.qml").read_text(encoding="utf-8")
        self.assertRegex(qml, r'terminal\.command = \["/usr/bin/systemd-run", "--user", "--collect", '
                              r'"--expand-environment=no",\s*"-p", "Type=exec", \.\.\.session, "--",\s*'
                              r'"/usr/bin/foot", "-a", "swayshell-maintenance", "--hold",\s*'
                              r'"/usr/bin/python3", "-B", helper, "run", I18n\.selectedLanguage, action, value\]')

    def test_probe_cli_outputs_json_even_when_optional_tools_fail(self):
        result = subprocess.run(  # noqa: S603 - local Python and fixed probe
            [sys.executable, "-B", str(MODULE / "maintenance.py"), "probe"],
            capture_output=True, text=True, timeout=25, check=True,
        )
        capabilities = json.loads(result.stdout)
        self.assertIsInstance(capabilities["zones"], list)
        self.assertIsInstance(capabilities["gpus"], list)
        self.assertIsInstance(capabilities["terminal"], bool)

    def test_terminal_requires_confirmation_and_rechecks_the_timezone(self):
        run = self.helper["execute"]
        with patch("sys.stdout", new_callable=io.StringIO) as out, \
                patch("subprocess.run") as process, patch.dict(run.__globals__, {
                    "capabilities": lambda: {"zones": ["UTC"]},
                }), patch("builtins.input", return_value=""):
            self.assertEqual(run("timezone", "UTC"), 0)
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
