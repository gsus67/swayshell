from contextlib import chdir
import io
import os
from pathlib import Path
import runpy
import stat
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch


HELPER = Path(__file__).resolve().parents[2] / "shell/modules/startmenu/maintenance.py"
FEDORA = ("/usr/bin/dnf5", ("fedora", "updates"))
ARCH = ("/usr/bin/pacman", ("core", "extra"))


class PackageMenuTests(unittest.TestCase):
    def setUp(self):
        self.helper = runpy.run_path(str(HELPER))
        self.functions = self.helper["package_context"].__globals__

    def test_fedora_only_uses_enabled_verified_stable_repositories(self):
        official = {
            "enabled": "1", "pkg_gpgcheck": "1", "sslverify": "1",
            "metalink": "https://mirrors.fedoraproject.org/metalink?repo=fedora-45&arch=x86_64",
        }
        repos = {
            "renamed": official,
            "copr": {**official, "baseurl": "https://example.invalid/repo"},
            "updates-testing": {**official, "metalink": official["metalink"].replace("fedora-45", "updates-testing-f45")},
            "rawhide": {**official, "metalink": official["metalink"].replace("fedora-45", "rawhide")},
            "disabled": {**official, "enabled": "0"},
            "unsafe*": official,
        }
        with patch.dict(self.functions, {
            "distribution": lambda: "fedora", "available": lambda path: path == FEDORA[0],
            "fedora_repositories": lambda _path: repos,
        }):
            self.assertEqual(self.helper["package_context"](True), (FEDORA[0], ("renamed",)))
            self.assertEqual(self.helper["package_context"](False), (FEDORA[0], ()))

    def test_arch_requires_verified_stable_repos_for_dependencies(self):
        probe = Mock(return_value="core\nextra\n")
        policy = Mock(return_value="arch")
        with patch.dict(self.functions, {
            "distribution": lambda: "arch", "available": lambda _path: True,
            "arch_manager": policy, "probe": probe,
        }):
            self.assertEqual(self.helper["package_context"](True), ARCH)
            policy.assert_called_once_with(stable=True)
            probe.return_value += "external\n"
            self.assertIsNone(self.helper["package_context"](True))
            self.assertEqual(self.helper["package_context"](False), (ARCH[0], ()))
            policy.return_value = "arch-external"
            self.assertIsNone(self.helper["package_context"](True))

    def test_queries_installable_and_installed_packages_with_previews(self):
        cases = (
            (FEDORA, True, ("--repo=fedora,updates", "--color=never", "list", "--available"),
             ("info", "--available", "--"), "Available packages\nfoo.bar.x86_64 1-1.fc45 updates\n"),
            ((FEDORA[0], ()), False, ("--disable-repo=*", "--color=never", "list", "--installed"),
             ("info", "--installed", "--"), "Installed packages\nfoo.bar.noarch 1-1.fc45 @System\n"
             "--bad.x86_64 1-1.fc45 @System\nfoo@bar.noarch 2-1.fc45 @System\n"
             "kernel-core.x86_64 1-1.fc45 @System\n"),
            (ARCH, True, ("-Slq", "core", "extra"), ("-Si", "--"), "foo.bar\n--bad\nlinux-lts\n"),
            ((ARCH[0], ()), False, ("-Qq",), ("-Qi", "--"), "foo.bar\n../bad\nfoo@bar\nlinux-cachyos\n"),
        )
        for context, installing, listing, preview, output in cases:
            with self.subTest(context=context, installing=installing), patch.dict(self.functions, {
                "probe": Mock(return_value=output),
            }), patch("sys.stdout", new=io.StringIO()) as notice:
                self.assertEqual(self.helper["package_names"](context, installing), {"foo.bar"})
                if not installing:
                    self.assertEqual(notice.getvalue(), self.functions["t"]("startmenu.packages_omitted", count=2) + "\n")
                else:
                    self.assertEqual(notice.getvalue(), "")
                args = self.functions["probe"].call_args.args
                self.assertEqual(args[0], context[0])
                self.assertEqual(args[-len(listing):], listing)
                command = self.helper["query_commands"](context, installing)[1]
                self.assertEqual(command[-len(preview):], preview)

    def test_generated_commands_reject_unlisted_names_and_non_package_specs(self):
        command = self.helper["package_command"]
        for name in ("--assumeyes", "https://example.invalid", "a,b", "@group", "foo bar", "foo;id",
                     "foo\n", "foo\x1b", "foo*", "foo=1", "file.rpm", "kernel-core"):
            with self.subTest(name=name):
                self.assertIsNone(command(FEDORA, True, [name], {name}))
        self.assertIsNone(command(FEDORA, True, ["foo"], {"foobar"}))
        self.assertEqual(command(FEDORA, True, ["foo.bar", "g++"], {"foo.bar", "g++"}), [
            "/usr/bin/sudo", "--", FEDORA[0], "--no-plugins", "--repo=fedora,updates",
            "--exclude=kernel,kernel-*", "install", "--", "foo.bar", "g++",
        ])
        probe = Mock(return_value="foo\n")
        with patch.dict(self.functions, {"probe": probe}):
            for installing, dry_run, operation in ((True, "-S", "-S"), (False, "-Rs", "-Rns")):
                self.assertEqual(command(ARCH, installing, ["foo"], {"foo"}),
                                 ["/usr/bin/sudo", "--", ARCH[0], operation, "--", "foo"])
                probe.assert_called_with(ARCH[0], dry_run, "--print", "--print-format", "%n", "--", "foo", timeout=15)

    def test_arch_removal_rejects_protected_targets_and_dependencies(self):
        command = self.helper["package_command"]
        probe = Mock()
        with patch.dict(self.functions, {"probe": probe}):
            for name in ("linux", "linux-lts", "linux-zen", "linux-cachyos", "linux-xanmod", "linux-xanmod-headers",
                         "linux-cachyos-docs", "nvidia-dkms", "nvidia-dkms-headers", "nvidia-dkms-docs",
                         "nvidia-dkms-git", "xone-dkms-git", "foo-dkms-bin", "dkms", "linux-firmware-dkms",
                         "linux-firmware-foo-dkms", "linux-firmware-foo-dkms-git"):
                with self.subTest(name=name):
                    probe.reset_mock()
                    self.assertIsNone(command(ARCH, False, [name], {name}))
                    probe.assert_not_called()
                    probe.return_value = f"foo\n{name}\n"
                    self.assertIsNone(command(ARCH, False, ["foo"], {"foo"}))
            probe.return_value = "bar\n"
            self.assertIsNone(command(ARCH, False, ["foo"], {"foo"}))

    def test_arch_removal_allows_known_non_kernel_packages(self):
        names = ["util-linux", "linuxptp", "linux-firmware", "linux-firmware-amdgpu", "linux-api-headers",
                 "linux-tools", "linux-wifi-hotspot", "linux-enable-ir-emitter"]
        with patch.dict(self.functions, {"probe": Mock(return_value="\n".join(names))}):
            self.assertEqual(self.helper["package_command"](ARCH, False, names, set(names)),
                             ["/usr/bin/sudo", "--", ARCH[0], "-Rns", "--", *names])

    def test_arch_removal_reports_failed_preview_before_and_after_confirmation(self):
        preview = (ARCH[0], "-Rs", "--print", "--print-format", "%n", "--", "foo")
        for codes in ((1,), (0, 1)):
            results = [SimpleNamespace(returncode=code, stdout="foo\n") for code in codes]
            with self.subTest(codes=codes), patch.dict(self.functions, {
                "available": lambda _path: True, "package_context": Mock(return_value=ARCH),
                "package_names": Mock(return_value={"foo"}), "select_packages": Mock(return_value=["foo"]),
            }), patch("sys.stdout", new=io.StringIO()) as output, patch("builtins.input", return_value="y"), \
                    patch("subprocess.run", side_effect=results) as run:
                self.assertEqual(self.helper["execute"]("remove", ""), 1)
                self.assertIn(self.functions["t"]("startmenu.arch_removal_preview_failed"), output.getvalue())
                self.assertNotIn(self.functions["t"]("startmenu.maintenance_unavailable"), output.getvalue())
                self.assertEqual([call.args[0] for call in run.call_args_list], [preview] * len(codes))

    def test_fedora_removal_checks_dnf5_transaction_for_kernel_dependencies(self):
        command = self.helper["package_command"]
        context = (FEDORA[0], ())
        table = (
            "Package        Arch     Version           Repository    Size\n"
            "Removing:\n"
            " foo           x86_64   1-1.fc45          updates    1.0 KiB\n"
            "Removing unused dependencies:\n"
            " {dependency}   x86_64   6.18.0-1.fc45     updates    2.0 MiB\n"
            "\nTransaction Summary:\n Removing: 2 packages\n"
        )
        for dependency in ("kernel", "kernel-core", "kerneltools", None):
            with self.subTest(dependency=dependency), patch("subprocess.run", return_value=SimpleNamespace(
                returncode=1, stdout=table.format(dependency=dependency) if dependency else "",
            )) as run:
                args = command(context, False, ["foo"], {"foo"})
                run.assert_called_once()
                self.assertEqual(run.call_args.args[0], (
                    FEDORA[0], "--no-plugins", "--disable-repo=*",
                    "--color=never", "remove", "--assumeno", "--", "foo",
                ))
                if dependency == "kerneltools":
                    self.assertEqual(args, ["/usr/bin/sudo", "--", FEDORA[0], "--no-plugins",
                                            "--disable-repo=*", "--exclude=kernel,kernel-*", "remove", "--", "foo"])
                else:
                    self.assertIsNone(args)

    def test_picker_uses_fixed_preview_and_supports_multiple_packages(self):
        with patch("subprocess.run", return_value=SimpleNamespace(returncode=0, stdout="foo\nbar\n")) as run:
            self.assertEqual(self.helper["select_packages"](ARCH, True, {"bar", "foo"}), ["foo", "bar"])
            self.assertIn("--multi", run.call_args.args[0])
            self.assertIn("/usr/bin/pacman -Si -- {}", run.call_args.args[0])
            self.assertEqual(run.call_args.kwargs["input"], "bar\nfoo\n")
            self.helper["select_packages"]((ARCH[0], ()), False, {"foo", "Beta", "alpha"})
            self.assertIn("--no-sort", run.call_args.args[0])
            self.assertIn("--preview-window=right,60%,wrap", run.call_args.args[0])
            self.assertEqual(run.call_args.kwargs["input"], "alpha\nBeta\nfoo\n")

    def test_task_manager_runs_btop_without_a_package_manager_or_sudo(self):
        preferred = Mock(return_value="/usr/bin/btop")
        with patch.dict(self.functions, {
            "trusted_btop": preferred,
            "package_context": Mock(side_effect=AssertionError("unexpected package manager lookup")),
        }), patch("shutil.which") as which, patch("subprocess.run", return_value=SimpleNamespace(returncode=0)) as run:
            self.assertEqual(self.helper["execute"]("task-manager", ""), 0)
            self.assertEqual(self.helper["execute"]("task-manager", "arbitrary"), 2)
        preferred.assert_called_once_with("/usr/bin/btop")
        which.assert_not_called()
        run.assert_called_once_with(["/usr/bin/btop"], check=False)

    def test_task_manager_validates_btop_on_path(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            binary = root / "bin" / "btop"
            binary.parent.mkdir()
            binary.parent.chmod(0o700)
            binary.touch()
            binary.chmod(0o700)
            link = root / "btop"
            link.symlink_to(binary)
            install = Mock(return_value=3)
            real_stat = os.stat

            def fixture_stat(path, *args, **kwargs):
                result = real_stat(path, *args, **kwargs)
                # The test runner's temporary directory can have writable ancestors.
                if str(path) in system_parents:
                    return SimpleNamespace(st_mode=result.st_mode & ~0o022, st_uid=0)
                return result

            system_parents = {str(parent) for parent in root.parents}
            cases = (
                ("safe symlink", str(root), 0o700, 0o700, True),
                ("relative PATH", "bin", 0o700, 0o700, False),
                ("empty PATH", "", 0o700, 0o700, False),
                ("empty PATH entry", os.pathsep, 0o700, 0o700, False),
                ("group-writable directory", str(binary.parent), 0o720, 0o700, False),
                ("symlink to other-writable directory", str(root), 0o702, 0o700, False),
                ("group-writable file", str(binary.parent), 0o700, 0o720, False),
            )
            with chdir(root), patch.dict(self.functions, {"BTOP": str(root / "missing"), "execute_packages": install}), \
                    patch("os.stat", side_effect=fixture_stat):
                for case, path, directory_mode, file_mode, launches in cases:
                    with self.subTest(case=case), patch.dict(os.environ, {"PATH": path}), \
                            patch("subprocess.run", return_value=SimpleNamespace(returncode=0)) as run:
                        binary.parent.chmod(directory_mode)
                        binary.chmod(file_mode)
                        install.reset_mock()
                        self.assertEqual(self.helper["execute"]("task-manager", ""), 0 if launches else 3)
                        if launches:
                            run.assert_called_once_with([str(binary)], check=False)
                            install.assert_not_called()
                        else:
                            run.assert_not_called()
                            install.assert_called_once_with("install", ("btop",), label="startmenu.task_manager_install")

    def test_task_manager_rejects_btop_under_foreign_owned_directory(self):
        binary = Path("/foreign/bin/btop")
        uid = os.getuid()

        def fixture_stat(path, **_kwargs):
            path = Path(path)
            mode = (stat.S_IFREG if path == binary else stat.S_IFDIR) | 0o700
            owner = uid + 1 if path == binary.parents[1] else uid
            return SimpleNamespace(st_mode=mode, st_uid=owner)

        with patch("os.path.realpath", return_value=str(binary)), patch("os.access", return_value=True), \
                patch("os.stat", side_effect=fixture_stat):
            self.assertIsNone(self.helper["trusted_btop"](str(binary)))

    def test_task_manager_distinguishes_interruption_from_execution_failure(self):
        for failure, message in ((KeyboardInterrupt, "maintenance_interrupted"), (OSError, "maintenance_exec_failed")):
            with self.subTest(failure=failure), patch.dict(self.functions, {
                "trusted_btop": Mock(return_value="/usr/bin/btop"),
            }), patch("subprocess.run", side_effect=failure), patch("sys.stdout", new=io.StringIO()) as output:
                self.assertEqual(self.helper["execute"]("task-manager", ""), 1)
                self.assertEqual(output.getvalue().strip(), self.functions["t"](f"startmenu.{message}"))

    def test_task_manager_offers_official_btop_install_with_existing_confirmation(self):
        for context, expected in (
            (FEDORA, [FEDORA[0], "--no-plugins", "--repo=fedora,updates",
                      "--exclude=kernel,kernel-*", "install"]),
            (ARCH, [ARCH[0], "-S"]),
        ):
            names = Mock(return_value={"btop"})
            with self.subTest(context=context), patch.dict(self.functions, {
                "available": lambda path: path == "/usr/bin/sudo", "BTOP": "/nonexistent/btop",
                "package_context": Mock(return_value=context), "package_names": names,
                "probe": Mock(return_value="btop\n"),
                "select_packages": Mock(side_effect=AssertionError("unexpected package picker")),
            }), patch("shutil.which", return_value=None), \
                    patch("sys.stdout", new=io.StringIO()) as output, patch("builtins.input", side_effect=["n", "y"]), \
                    patch("subprocess.run", return_value=SimpleNamespace(returncode=0)) as run:
                self.assertEqual(self.helper["execute"]("task-manager", ""), 0)
                run.assert_not_called()
                self.assertEqual(self.helper["execute"]("task-manager", ""), 0)
                run.assert_called_once_with(["/usr/bin/sudo", "--", *expected, "--", "btop"], check=False)
                self.assertIn(self.functions["t"]("startmenu.task_manager_install"), output.getvalue())
                self.assertEqual(names.call_count, 3)
                names.assert_called_with(context, True, ("btop",))

    def test_task_manager_reports_unavailable_official_package_manager(self):
        with patch.dict(self.functions, {
            "available": lambda _path: False, "BTOP": "/nonexistent/btop", "package_context": Mock(return_value=None),
        }), patch("shutil.which", return_value=None), \
                patch("sys.stdout", new=io.StringIO()) as output, patch("subprocess.run") as run:
            self.assertEqual(self.helper["execute"]("task-manager", ""), 1)
        self.assertIn(self.functions["t"]("startmenu.official_packages_unavailable"), output.getvalue())
        run.assert_not_called()

    def test_packages_recheck_database_after_terminal_confirmation(self):
        with patch.dict(self.functions, {
            "package_context": Mock(return_value=FEDORA), "available": lambda _path: True,
            "package_names": Mock(side_effect=[{"lutris"}, set()]), "select_packages": Mock(return_value=["lutris"]),
        }), patch("builtins.input", return_value="s"), patch("subprocess.run") as run, patch("sys.stdout", new=io.StringIO()):
            self.assertEqual(self.helper["execute"]("install", ""), 1)
            run.assert_not_called()

    def test_gaming_catalog_requires_actual_availability_and_keeps_ge_last(self):
        probe = Mock(side_effect=lambda executable, *args, **kwargs: {
            "-Slq": "lutris\numu-launcher\n",
            "-S": "lutris\n",
            "-qf": "umu-launcher",
            "remotes": "flathub\thttps://dl.flathub.org/repo/\n",
            "info": "app/com.valvesoftware.Steam/x86_64/stable\n",
        }.get(args[0], ""))
        context = Mock(return_value=FEDORA)
        names = Mock(return_value={"lutris"})
        with patch.dict(self.functions, {
            "package_context": context, "package_names": names, "probe": probe, "available": lambda _path: True,
        }):
            catalog = self.helper["gaming_catalog"]
            fedora = catalog()
            self.assertEqual(list(fedora), ["steam", "lutris", "umu-launcher", "run-exe", "proton-ge"])
            self.assertTrue(fedora["steam"][0][-1].endswith("/com.valvesoftware.Steam.flatpakref"))
            self.assertTrue(fedora["lutris"])
            self.assertIsNone(fedora["umu-launcher"])
            names.return_value.add("umu-launcher")
            self.assertTrue(catalog()["run-exe"])
            self.assertTrue(catalog()["umu-launcher"])
            self.assertTrue(fedora["proton-ge"][0][-1].endswith(".Proton-GE//stable"))
            context.return_value = ARCH
            arch = catalog()
            self.assertTrue(arch["lutris"])
            self.assertIsNone(arch["umu-launcher"])
            self.assertIsNone(arch["run-exe"])
        with patch.dict(self.functions, {"available": lambda _path: False, "package_context": lambda _install: None}):
            self.assertFalse(any(self.helper["gaming_catalog"]().values()))

    def test_proton_ge_requires_its_own_consent_and_the_general_confirmation(self):
        args = ["/usr/bin/flatpak", "install", "--user", "flathub", "steam-proton-extension"]
        for answers, call_count in ((["n"], 0), (["s", "n"], 0), (["s", "y"], 1)):
            with self.subTest(answers=answers), patch.dict(self.functions, {
                "gaming_catalog": lambda _action: {"proton-ge": (args, "startmenu.source_flathub")},
            }), patch("builtins.input", side_effect=answers) as confirm, patch("sys.stdout", new=io.StringIO()) as output, \
                    patch("subprocess.run", return_value=SimpleNamespace(returncode=0)) as run:
                self.assertEqual(self.helper["execute"]("proton-ge", ""), 0)
                self.assertEqual(run.call_count, call_count)
                self.assertIn("no oficial", confirm.call_args_list[0].args[0])
                self.assertIn("comunitaria", output.getvalue())
