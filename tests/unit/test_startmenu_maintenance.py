import hashlib
import io
import json
import os
from pathlib import Path
import runpy
import shutil
import stat
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch


ROOT = Path(__file__).resolve().parents[2]
MODULE = ROOT / "shell/modules/startmenu"
ARCH_SIGNATURES = (
    "SigLevel = PackageRequired\nSigLevel = PackageTrustedOnly\n"
    "SigLevel = DatabaseRequired\nSigLevel = DatabaseTrustedOnly\n"
)


class MaintenanceTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch("sys.stdin.isatty", return_value=True))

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
                ("core\nextra\nthird-party\n", "arch-external"),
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
        probe = Mock(side_effect=[
            '01:00.0 "VGA compatible controller [0300]" "AMD [1002]" "Radeon [cccc]"\n',
            "mesa-dri-drivers-25.3.0-1.fc45.x86_64\n", "UTC\n",
        ])
        with patch.dict(capabilities.__globals__, {
            "manager": lambda: "fedora", "distribution": lambda: "fedora", "available": Mock(), "probe": probe,
            "flathub_scope": lambda: None, "package_context": lambda _installing: None,
        }):
            caps = capabilities()
        self.assertEqual(caps["distribution"], "fedora")
        self.assertTrue(caps["native_installer"])
        self.assertFalse(caps["aur_supported"])
        self.assertTrue(caps["mesa_installed"])
        self.assertEqual(caps["zones"], ["UTC"])
        probe.assert_called_with("/usr/bin/timedatectl", "--no-pager", "list-timezones", timeout=8)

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
                              r'"--expand-environment=no",\s*"-p", "Type=exec", \.\.\.session, "--", \.\.\.args\]')
        self.assertRegex(qml, r'launch\(\["/usr/bin/foot", "-a", "swayshell-maintenance",\s*'
                              r'"/usr/bin/python3", "-B", helper, entrypoint, I18n\.selectedLanguage, action, value\]')

    def test_probe_cli_outputs_json_even_when_optional_tools_fail(self):
        result = subprocess.run(  # noqa: S603 - local Python and fixed probe
            [sys.executable, "-B", str(MODULE / "maintenance.py"), "probe"],
            capture_output=True, text=True, timeout=25, check=True,
        )
        capabilities = json.loads(result.stdout)
        self.assertIsInstance(capabilities["zones"], list)
        self.assertIsInstance(capabilities["gpus"], list)
        self.assertIsInstance(capabilities["terminal"], bool)
        self.assertIsInstance(capabilities["native_installer"], bool)
        self.assertIsInstance(capabilities["aur_supported"], bool)
        self.assertEqual(list(capabilities["ai"]), ["antigravity", "claude", "grok", "codex", "hermes", "chatgpt"])

    def test_recommended_apps_register_only_supported_types_and_seed_preserves_defaults(self):
        seed = self.helper["set_recommended"]
        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        existing = directory / "mimeapps.list"
        existing.write_text("[Default Applications]\ninode/directory=existing.desktop;\n")
        for role, desktop_id, declared, expected in (
            ("editor", "org.xfce.mousepad.desktop", ["text/plain", "text/html", "text/markdown", "application/json"],
             ["text/plain", "application/json", "text/markdown"]),
            ("images", "imv.desktop", ["image/png", "image/jpeg", "image/*", "text/plain"], ["image/jpeg", "image/png"]),
            ("video", "mpv.desktop", ["video/mp4", "video/x-matroska", "audio/mpeg"], ["video/mp4", "video/x-matroska"]),
        ):
            app = {"id": desktop_id, "mime": declared}

            def register(args, env, *, required):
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

    def test_ai_runs_official_scripts_in_a_pipeline_and_prints_the_hermes_command(self):
        execute = self.helper["execute_ai"]
        with (
            patch.dict(execute.__globals__, {"available": Mock(return_value=True),
                                            "ai_status": Mock(return_value="")}),
            self.helper["using_language"]("es"),
            patch("sys.stdout", new_callable=io.StringIO) as output,
            patch("builtins.input", return_value=""),
            patch("subprocess.run") as process,
        ):
            urls = {
                "antigravity": "https://antigravity.google/cli/install.sh",
                "claude": "https://claude.ai/install.sh",
                "grok": "https://x.ai/cli/install.sh",
                "hermes": "https://raw.githubusercontent.com/NousResearch/hermes-agent/main/scripts/install.sh",
            }
            for name, url in urls.items():
                with self.subTest(name=name):
                    process.return_value.returncode = 22
                    self.assertEqual(execute(name), 22)
                    command = process.call_args.args[0]
                    self.assertEqual(command[:4], ["/usr/bin/bash", "-o", "pipefail", "-c"])
                    self.assertIn('"$@" | "$bash_path"', command[4])
                    self.assertEqual(command[-1], url)
            self.assertNotIn("Ejecuta: hermes desktop", output.getvalue())
            process.reset_mock()
            process.return_value.returncode = 0
            self.assertEqual(execute("hermes"), 0)
            process.assert_called_once()
            self.assertIn("Ejecuta: hermes desktop", output.getvalue())

    def test_ai_detects_installed_binaries_and_checks_the_rpm_adapter_and_architecture(self):
        status = self.helper["ai_status"]
        for name, binary in (("chatgpt", "chatgpt"), ("antigravity", "agy"), ("hermes", "hermes")):
            with patch("shutil.which", side_effect=lambda key: f"/usr/bin/{key}" if key == binary else None):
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
        available = lambda path: str(path).startswith("/usr/bin/")
        with (
            patch.dict(execute.__globals__, {"available": available, "package_context": lambda _: ("/usr/bin/dnf5", ())}),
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
                    rpm = None

                    def confirm_rpm(_):
                        self.assertIn(hashlib.sha256(b"mock rpm").hexdigest(), output.getvalue())
                        self.assertIn("Name : ChatGPT?", output.getvalue())
                        self.assertIn(execute.__globals__["t"]("startmenu.ai_package_install"), output.getvalue())
                        if replace:
                            rpm.unlink()
                            rpm.symlink_to(__file__)
                        return ""

                    def run(args, *, check, **kwargs):
                        nonlocal rpm
                        self.assertFalse(check)
                        if args[0] == "/usr/bin/curl":
                            package = kwargs["stdout"]
                            rpm = Path(package.name)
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
                        self.assertEqual(stat.S_IMODE(rpm.stat().st_mode), 0o400)
                        if args[0] == "/usr/bin/rpm":
                            fd, = kwargs["pass_fds"]
                            self.assertEqual(args[1:], ["-qip", f"/proc/self/fd/{fd}"])
                            self.assertTrue(Path(args[-1]).samefile(rpm))
                            return Mock(returncode=0, stdout="Name : ChatGPT\x1b\n")
                        self.assertEqual(args[:-1], ["/usr/bin/sudo", "--", "/usr/bin/dnf5", "install"])
                        self.assertEqual(Path(args[-1]), rpm)
                        return Mock(returncode=install_code)

                    prompt.side_effect = confirm_rpm
                    process.side_effect = run
                    self.assertEqual(execute("chatgpt"), download_code or install_code or int(replace))
                    self.assertEqual(process.call_count, 1 if download_code else 2 if replace else 3)
                    self.assertEqual(prompt.call_count, int(not download_code))
                    self.assertFalse(rpm.parent.exists())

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
            package_path.unlink()
            package_path.write_bytes(b"replacement")
            fd, = kwargs["pass_fds"]
            self.assertEqual(args[-1], f"/proc/self/fd/{fd}")
            self.assertEqual(os.pread(fd, 100, 0), b"original metadata")
            return Mock(returncode=0, stdout="Name : Example\n")

        with patch.dict(install.__globals__, {"available": lambda _: True, "confirm_ai_install": Mock(return_value=True)}), \
                patch("subprocess.run", side_effect=run) as process, patch("sys.stdout", new=io.StringIO()):
            self.assertEqual(install(["download"], "https://example.invalid/test.rpm"), 1)
            self.assertEqual(process.call_count, 2)
        self.assertFalse(package_path.parent.exists())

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
