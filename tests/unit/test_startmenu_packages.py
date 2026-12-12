from contextlib import chdir
import io
import json
import os
from pathlib import Path
import runpy
import stat
import subprocess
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
        self.enterContext(patch("sys.stdin.isatty", return_value=True))

    def test_component_install_has_a_fixed_package_list_and_requires_a_tty(self):
        expected = ["/usr/bin/sudo", "--", "/usr/bin/dnf5", "--no-plugins", "--repo=fedora,updates",
                    "--exclude=kernel,kernel-*", "--assumeyes", "install", "--",
                    "Thunar", "gvfs", "papirus-icon-theme"]
        with patch.dict(self.functions, {
            "available": lambda path: path == "/usr/bin/sudo",
            "package_context": lambda _installing: FEDORA,
        }), patch("sys.stdout", new=io.StringIO()), patch("subprocess.run") as run:
            run.return_value.returncode = 0
            for answer, tty, should_run in (("", False, False), (EOFError(), True, False),
                                            ("n", True, False), ("continuar", True, False),
                                            ("", True, True), ("sí", True, True)):
                with self.subTest(answer=answer, tty=tty), patch("sys.stdin.isatty", return_value=tty), \
                        patch("builtins.input", side_effect=[answer, ""]) as prompt:
                    self.assertEqual(self.helper["main"](["run", "es", "install-component", "thunar"]), 0)
                    if tty:
                        prompt.assert_any_call("¿Instalar Thunar? [S/n] ")
                    else:
                        prompt.assert_not_called()
                    if should_run:
                        run.assert_called_once_with(expected, check=False)
                    else:
                        run.assert_not_called()
                    run.reset_mock()
            self.assertEqual(self.helper["main"](["run", "es", "install-component", "--repo=third-party"]), 2)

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

    def test_explicit_removal_lists_use_the_native_install_reason(self):
        for backend, flags, protected in (
            (FEDORA[0], ("repoquery", "--userinstalled", "--queryformat=%{name}\\n"), "kernel-core"),
            (ARCH[0], ("-Qeq",), "linux-lts"),
        ):
            with self.subTest(backend=backend), patch.dict(self.functions, {
                "probe": Mock(return_value=f"editor\n{protected}\n../unsafe\n"),
            }), patch("sys.stdout", new=io.StringIO()):
                names = self.helper["package_names"]((backend, ()), False, user_only=True)
                self.assertEqual(names, {"editor"})
                self.assertEqual(self.functions["probe"].call_args.args[-len(flags):], flags)

    def test_aur_uses_an_existing_helper_and_validated_search_results(self):
        helper = "/usr/bin/paru"
        with patch.dict(self.functions, {
            "distribution": lambda: "arch", "available": lambda path: path == helper,
            "probe": Mock(return_value="editor-git\n--bad\nlinux-lts\n"),
        }):
            self.assertEqual(self.helper["aur_catalog"]("editor"), {
                "editor-git": ([helper, "-S", "--aur", "--", "editor-git"], "startmenu.source_aur"),
            })
            self.functions["probe"].assert_called_once_with(
                helper, "-Ssq", "--aur", "--", "editor", timeout=30,
                no_matches=1,
                error_key="startmenu.aur_query_failed",
            )
            self.assertEqual(self.helper["aur_catalog"]("--bad"), {})
            self.functions["distribution"] = lambda: "fedora"
            self.assertEqual(self.helper["aur_catalog"]("editor"), {})
            self.functions["distribution"] = lambda: "arch"
            self.functions["available"] = lambda _path: False
            self.assertIsNone(self.helper["aur_helper"]())

    def test_arch_reports_aur_and_flathub_independently(self):
        for helper in (None, "/usr/bin/paru", "/usr/bin/yay"):
            for flatpak in (None, "/usr/bin/flatpak"):
                with self.subTest(helper=helper, flatpak=flatpak), patch.dict(self.functions, {
                    "distribution": lambda: "arch", "manager": lambda: "arch",
                    "available": lambda path: path == helper or path == flatpak,
                    "probe": lambda _program, operation, *_options, **_kwargs:
                        "flathub https://dl.flathub.org/repo\n" if operation == "remotes" else "",
                }):
                    caps = self.helper["capabilities"]()
                    self.assertTrue(caps["native_installer"])
                    self.assertTrue(caps["aur_supported"])
                    self.assertEqual(caps["aur"], helper is not None)
                    self.assertEqual(caps["flatpak"], flatpak is not None)
                    self.assertEqual(caps["flathub"], flatpak is not None)

    def test_aur_warns_about_the_pkgbuild_and_sudo_before_confirmation(self):
        for language, third_party in (("es", "terceros"), ("en", "third-party")):
            with self.subTest(language=language), patch.dict(self.functions, {
                "distribution": lambda: "arch", "available": lambda _path: True,
                "probe": Mock(return_value="editor-git\n"), "pick_rows": Mock(return_value=["editor-git"]),
            }), patch("builtins.input", side_effect=["editor", "n"]), \
                    patch("sys.stdout", new=io.StringIO()) as output, patch("subprocess.run") as run:
                self.assertEqual(self.helper["main"](["run", language, "install-aur", ""]), 0)
                for fragment in (third_party, "PKGBUILD", "sudo"):
                    self.assertIn(fragment, output.getvalue())
                run.assert_not_called()

    def test_invalid_aur_query_reports_an_error_without_searching(self):
        for language, message in (("es", "Consulta de AUR no válida"), ("en", "Invalid AUR query")):
            with self.subTest(language=language), patch.dict(self.functions, {
                "distribution": lambda: "arch", "available": lambda _path: True, "probe": Mock(),
            }), patch("builtins.input", return_value="--invalid"), patch("sys.stdout", new=io.StringIO()) as output:
                self.assertEqual(self.helper["main"](["run", language, "install-aur", ""]), 1)
                self.assertIn(message, output.getvalue())
                self.functions["probe"].assert_not_called()

    def test_flatpak_remote_timeout_is_distinct_from_an_empty_listing(self):
        for action in ("install-flatpak", "install-messaging"):
            for language, timeout_message, empty_message in (
                ("es", "No se pudo consultar Flathub", "No hay resultados"),
                ("en", "Could not query Flathub", "No results"),
            ):
                for times_out in (False, True):
                    def run(args, **options):
                        if args[1] == "remotes":
                            return SimpleNamespace(returncode=0, stdout="flathub https://dl.flathub.org/repo\n")
                        self.assertEqual(args[1], "remote-ls")
                        if times_out:
                            raise subprocess.TimeoutExpired(args, options["timeout"])
                        return SimpleNamespace(returncode=0, stdout="")

                    with self.subTest(action=action, language=language, times_out=times_out), patch.dict(self.functions, {
                        "available": lambda path: path in {"/usr/bin/flatpak", "/usr/bin/fzf"},
                    }), patch("subprocess.run", side_effect=run), patch("sys.stdout", new=io.StringIO()) as output:
                        self.assertEqual(self.helper["main"](["run", language, action, ""]), 1)
                        self.assertIn(timeout_message if times_out else empty_message, output.getvalue())

    def test_installed_flatpak_without_a_remote_offers_to_add_flathub(self):
        probe = Mock(return_value="")
        with patch.dict(self.functions, {
            "available": lambda path: path == "/usr/bin/flatpak",
            "probe": probe,
        }), patch("sys.stdin.isatty", return_value=True), patch("builtins.input", return_value="n"), \
                patch("subprocess.run") as run, patch("sys.stdout", new=io.StringIO()) as output:
            caps = self.helper["capabilities"]()
            self.assertTrue(caps["flatpak"])
            self.assertFalse(caps["flathub"])
            run.reset_mock()
            self.assertEqual(self.helper["main"](["run", "en", "add-flathub", ""]), 0)
            self.assertIn("remote-add --user --if-not-exists flathub", output.getvalue())
            run.assert_not_called()

    def test_add_flathub_confirms_and_uses_the_fixed_user_remote(self):
        args = ["/usr/bin/flatpak", "remote-add", "--user", "--if-not-exists", "flathub",
                "https://dl.flathub.org/repo/flathub.flatpakrepo"]
        for answer, tty, should_run in (("", True, True), ("yes", True, True),
                                        ("continue", True, False), (" NO ", True, False),
                                        (EOFError(), True, False), ("", False, False)):
            with (
                self.subTest(answer=answer, tty=tty),
                patch.dict(self.functions, {"available": lambda path: path == args[0], "flathub_scope": lambda _scopes: None}),
                patch("sys.stdin.isatty", return_value=tty),
                patch("builtins.input", side_effect=[answer, ""]) as prompt,
                patch("subprocess.run", return_value=SimpleNamespace(returncode=0)) as run,
                patch("sys.stdout", new=io.StringIO()),
            ):
                self.assertEqual(self.helper["main"](["run", "es", "add-flathub", ""]), 0)
                if tty:
                    self.assertIn("[S/n]", prompt.call_args_list[0].args[0])
                else:
                    prompt.assert_not_called()
                if should_run:
                    run.assert_called_once_with(args, check=False)
                else:
                    run.assert_not_called()

    def test_add_flathub_rechecks_the_remote_and_rejects_extra_arguments(self):
        with (
            patch.dict(self.functions, {
                "available": lambda path: path == "/usr/bin/flatpak",
                "flathub_scope": Mock(side_effect=[None, "--system"]),
            }),
            patch("builtins.input", return_value=""),
            patch("subprocess.run") as run,
            patch("sys.stdout", new=io.StringIO()),
        ):
            self.assertEqual(self.helper["main"](["run", "en", "add-flathub", "--system"]), 2)
            self.assertEqual(self.helper["main"](["run", "en", "add-flathub", ""]), 1)
            run.assert_not_called()

    def test_install_actions_report_errors_while_preparing_the_command(self):
        for action, value, helper in (("install-component", "thunar", "component_command"),
                                      ("add-flathub", "", "available")):
            for error, message in ((RuntimeError(), "This action is unavailable."),
                                   (subprocess.TimeoutExpired("probe", 3), "Could not run the command.")):
                with (
                    self.subTest(action=action, error=error),
                    patch.dict(self.functions, {helper: Mock(side_effect=error)}),
                    patch("sys.stdout", new=io.StringIO()) as output,
                    patch("builtins.input", return_value="") as pause,
                ):
                    self.assertEqual(self.helper["main"](["run", "en", action, value]), 1)
                    self.assertIn(message, output.getvalue())
                    self.assertIn("Failed (code 1). Press Enter to close.", output.getvalue())
                    pause.assert_called_once_with()

    def test_aur_no_matches_and_helper_failures_are_distinct(self):
        catalog = self.helper["aur_catalog"]
        with patch.dict(self.functions, {"aur_helper": lambda: "/usr/bin/yay"}), patch("subprocess.run") as run:
            run.return_value = SimpleNamespace(returncode=1, stdout="", stderr="")
            self.assertEqual(catalog("editor"), {})
            self.assertEqual(run.call_args.kwargs["env"]["LC_ALL"], "C")
            for message in ("warning: no packages found in AUR", "Error al consultar AUR", "\n",
                            "AUR RPC request failed", "dial tcp: lookup aur.archlinux.org: no such host",
                            "exec: git: executable file not found in $PATH"):
                with self.subTest(message=message):
                    run.return_value.stderr = message
                    with self.assertRaisesRegex(self.helper["CatalogError"], "startmenu.aur_query_failed"):
                        catalog("editor")
            run.return_value = SimpleNamespace(returncode=2, stdout="", stderr="")
            with self.assertRaisesRegex(self.helper["CatalogError"], "startmenu.aur_query_failed"):
                catalog("editor")
            run.side_effect = subprocess.TimeoutExpired(["yay"], 30)
            with self.assertRaisesRegex(self.helper["CatalogError"], "startmenu.aur_query_failed"):
                catalog("editor")

    def test_web_app_directory_accepts_group_writes_only_for_a_private_primary_group(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            path.chmod(0o775)
            open_directory = self.helper["open_app_directory"]
            group = path.stat().st_gid
            owner = SimpleNamespace(pw_name="owner", pw_gid=group, pw_uid=os.getuid())
            with patch("grp.getgrgid", return_value=SimpleNamespace(gr_mem=[])), \
                    patch("pwd.getpwall", return_value=[owner]):
                with open_directory(path) as fd:
                    self.assertIsNotNone(fd)
                shared = SimpleNamespace(pw_name="peer", pw_gid=group, pw_uid=os.getuid() + 1)
                with patch("pwd.getpwall", return_value=[owner, shared]):
                    with self.assertRaisesRegex(self.helper["CatalogError"], "startmenu.web_app_directory_invalid"):
                        with open_directory(path):
                            self.fail("opened a directory writable by another primary group member")
                with patch("grp.getgrgid", return_value=SimpleNamespace(gr_mem=["peer"])):
                    with self.assertRaisesRegex(self.helper["CatalogError"], "startmenu.web_app_directory_invalid"):
                        with open_directory(path):
                            self.fail("opened a directory writable by a supplementary group member")
            with patch("os.getgid", return_value=path.stat().st_gid + 1):
                with self.assertRaisesRegex(self.helper["CatalogError"], "startmenu.web_app_directory_invalid"):
                    with open_directory(path):
                        self.fail("opened a directory writable by a different group")
            path.chmod(0o777)
            with self.assertRaisesRegex(self.helper["CatalogError"], "startmenu.web_app_directory_invalid"):
                with open_directory(path):
                    self.fail("opened a world-writable directory")

    def test_messaging_install_requires_flatpak_or_browser_before_opening_the_picker(self):
        with patch.dict(self.functions, {
            "available": lambda path: path == "/usr/bin/fzf", "pick_rows": Mock(return_value=[]),
        }), patch("sys.stdout", new=io.StringIO()) as output:
            self.assertEqual(self.helper["main"](["run", "en", "install-messaging", ""]), 1)
            self.assertIn("install Flatpak and configure the Flathub remote", output.getvalue())
            self.functions["pick_rows"].assert_not_called()

    def test_whatsapp_removal_works_without_flatpak_or_browser(self):
        with patch.dict(self.functions, {
            "available": lambda path: False, "web_browser": Mock(return_value=None),
            "flatpak_catalog": Mock(return_value={}),
            "web_app_command": Mock(return_value=["remove-web"]), "confirm_command": Mock(return_value=0),
        }):
            self.assertEqual(self.helper["main"](["run", "en", "remove-messaging", "whatsapp"]), 0)
            self.functions["flatpak_catalog"].assert_not_called()
            self.functions["web_browser"].assert_not_called()
            self.functions["web_app_command"].assert_called_once_with(
                False, self.functions["web_app_id"]("https://web.whatsapp.com"))
            self.assertEqual(self.functions["confirm_command"].call_args.args[0], ["remove-web"])

    def test_browser_only_messaging_can_select_whatsapp_without_flatpak_or_fzf(self):
        with patch.dict(self.functions, {
            "available": lambda path: path == "/usr/bin/chromium", "flatpak_catalog": Mock(),
            "web_app_command": Mock(return_value=["web"]), "confirm_command": Mock(return_value=0),
        }):
            self.assertEqual(self.helper["main"](["run", "en", "install-messaging", "whatsapp"]), 0)
            self.functions["flatpak_catalog"].assert_not_called()
            self.functions["web_app_command"].assert_called_once_with(True, "WhatsApp", "https://web.whatsapp.com")
            self.assertEqual(self.functions["confirm_command"].call_args.args[0], ["web"])

    def test_flatpak_only_uses_configured_flathub_and_valid_app_refs(self):
        flatpak = "/usr/bin/flatpak"
        ref = "app/org.signal.Signal/x86_64/stable"
        def probe(_program, operation, scope, *_options, **_kwargs):
            if operation == "remotes":
                return "flathub https://dl.flathub.org/repo/\n" if scope == "--system" else "flathub https://other.example/repo\n"
            if operation == "remote-ls":
                return f"{ref.removeprefix('app/')}\nruntime/org.signal.Signal/x86_64/stable\napp/--bad/x86_64/stable\n"
            return f"{ref}\tsystem\n{ref.removeprefix('app/')}\tuser\n{ref}\tgames\n{ref}\t--bad\n"

        with patch.dict(self.functions, {"available": lambda path: path == flatpak, "probe": probe}):
            install = self.helper["flatpak_catalog"](True)
            self.assertEqual(list(install), [("--system", ref)])
            self.assertEqual(install["--system", ref][0], [flatpak, "install", "--system", "--", "flathub", ref])
            remove = self.helper["flatpak_catalog"](False)
            self.assertEqual(remove["--user", ref][0], [flatpak, "uninstall", "--user", "--", ref])
            self.assertEqual(set(remove), {("--user", ref), ("--system", ref), ("--installation=games", ref)})

    def test_web_apps_validate_input_and_only_remove_marked_desktop_files(self):
        valid_url = self.helper["valid_web_url"]
        for url in ("https://example.org/path?a=b%20c&d=2#anchor", "https://example.org:443/", "https://[::1]:8443/"):
            self.assertTrue(valid_url(url))
        for url in ("http://example.org", "https://", "https://me@example.org", "https://example.org:99999",
                    "https://example.org/\";id", "https://example.org/\\bad", "https://example.org/%ZZ",
                    "https://[::1]invalid/", "https://example.org/\nExec=anything"):
            self.assertFalse(valid_url(url), url)

        with tempfile.TemporaryDirectory() as directory, patch.dict(self.functions, {
            "web_app_directory": lambda: Path(directory), "available": lambda path: path == "/usr/bin/chromium",
        }):
            root = Path(directory)
            mutation = self.helper["web_app_mutation"]
            url = "https://example.org/?a=b%20c"
            app_id = self.helper["web_app_id"](url)
            self.assertEqual(mutation(["create", "--", "Vídeo", url, "/usr/bin/chromium"]), 0)
            entry = root / app_id
            contents = entry.read_text(encoding="utf-8")
            self.assertIn('Exec=/usr/bin/chromium "--app=https://example.org/?a=b%%20c"', contents)
            self.assertEqual(stat.S_IMODE(entry.stat().st_mode), 0o600)
            with patch("sys.stdout", new=io.StringIO()):
                self.assertEqual(mutation(["create", "--", "Vídeo", url, "/usr/bin/chromium"]), 1)
            self.assertEqual(mutation(["create", "--", "bad\nExec=anything", "https://other.example/", "/usr/bin/chromium"]), 2)
            unmarked = root / self.helper["web_app_id"]("https://other.example/")
            unmarked.write_text("[Desktop Entry]\nName=Other\n", encoding="utf-8")
            self.assertEqual(set(self.helper["web_app_entries"]()), {app_id})
            for unsafe in (unmarked.name, f"../{app_id}"):
                self.assertNotEqual(mutation(["remove", "--", unsafe]), 0)
            renamed = entry.rename(root / "linked-target.desktop")
            entry.symlink_to(renamed)
            self.assertEqual(self.helper["web_app_entries"](), {})
            self.assertEqual(mutation(["remove", "--", app_id]), 1)
            self.assertEqual(renamed.read_text(encoding="utf-8"), contents)
            renamed.replace(entry)
            self.assertEqual(mutation(["remove", "--", app_id]), 0)
            self.assertFalse(entry.exists())
            self.assertTrue(unmarked.is_file())

    def test_messaging_catalog_filters_flathub_and_whatsapp_to_the_fixed_apps(self):
        refs = ("org.telegram.desktop", "org.signal.Signal", "im.riot.Riot", "org.example.Unrelated")
        flatpaks = {("--user", f"app/{app}/x86_64/stable"): ([app], "startmenu.source_flathub") for app in refs}
        with patch.dict(self.functions, {
            "flatpak_catalog": Mock(return_value=flatpaks), "web_browser": lambda: "/usr/bin/chromium",
            "web_app_command": Mock(side_effect=[["web"], None, ["web"]]),
        }):
            with self.functions["using_language"]("en"):
                install = self.helper["messaging_catalog"](True)
                self.assertEqual(list(install), ["Telegram", "Signal", "Element", "WhatsApp (unofficial web app)"])
                self.functions["web_app_command"].assert_called_once_with(True, "WhatsApp", "https://web.whatsapp.com")
                self.assertEqual(list(self.helper["messaging_catalog"](False)), ["Telegram", "Signal", "Element"])
                self.assertEqual(list(self.helper["messaging_catalog"](False))[-1], "WhatsApp (unofficial web app)")

    def test_web_app_can_be_created_and_found_in_a_symlinked_applications_directory(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            target = root / "managed"
            target.mkdir(mode=0o700)
            applications = root / "applications"
            applications.symlink_to(target, target_is_directory=True)
            with patch.dict(os.environ, {"XDG_DATA_HOME": directory}), patch.dict(self.functions, {
                "available": lambda path: path == "/usr/bin/chromium",
            }):
                url = "https://example.org/"
                create = self.helper["web_app_command"](True, "Editor", url)
                self.assertEqual(self.helper["web_app_mutation"](create[4:]), 0)
                app_id = self.helper["web_app_id"](url)
                self.assertTrue((target / app_id).is_file())
                self.assertEqual(self.helper["web_app_entries"](), {app_id: "Editor"})
                self.assertTrue(applications.is_symlink())

    def test_web_app_reports_an_unsafe_applications_symlink_target(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            target = root / "shared"
            target.mkdir()
            target.chmod(0o777)
            (root / "applications").symlink_to(target, target_is_directory=True)
            with patch.dict(os.environ, {"XDG_DATA_HOME": directory}), patch.dict(self.functions, {
                "available": lambda path: path == "/usr/bin/chromium",
            }), patch("builtins.input", side_effect=["Editor", "https://example.org/", ""]), \
                    patch("sys.stdout", new=io.StringIO()) as output:
                self.assertEqual(self.helper["main"](["run", "en", "install-web-apps", ""]), 1)
                self.assertIn("applications directory", output.getvalue())
                self.assertIn("owned by your user", output.getvalue())
                self.assertEqual(list(target.iterdir()), [])

    def test_web_app_reports_a_symlink_target_that_is_not_a_directory(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            target = root / "file"
            target.touch()
            (root / "applications").symlink_to(target)
            with patch.dict(os.environ, {"XDG_DATA_HOME": directory}), patch.dict(self.functions, {
                "available": lambda path: path == "/usr/bin/fzf",
            }), patch("sys.stdout", new=io.StringIO()) as output:
                self.assertEqual(self.helper["main"](["run", "en", "remove-web-apps", ""]), 1)
                self.assertIn("applications directory", output.getvalue())

    def test_web_app_rejects_a_directory_owned_by_another_user(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            target = root / "managed"
            target.mkdir(mode=0o700)
            (root / "applications").symlink_to(target, target_is_directory=True)
            with patch.dict(os.environ, {"XDG_DATA_HOME": directory}), patch.dict(self.functions, {
                "available": lambda path: path == "/usr/bin/fzf",
            }), patch("os.getuid", return_value=target.stat().st_uid + 1), patch("sys.stdout", new=io.StringIO()) as output:
                self.assertEqual(self.helper["main"](["run", "en", "remove-web-apps", ""]), 1)
                self.assertIn("owned by your user", output.getvalue())

    def test_web_app_reports_name_url_and_duplicate_errors_in_each_language(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(self.functions, {
            "web_app_directory": lambda: Path(directory), "available": lambda path: path == "/usr/bin/chromium",
        }):
            url = "https://example.org/"
            self.assertEqual(self.helper["web_app_mutation"](["create", "--", "Editor", url, "/usr/bin/chromium"]), 0)
            for inputs, spanish, english in (
                (["Editor /"], "nombre del acceso no es válido", "shortcut name is invalid"),
                (["Editor", "http://example.org/"], "URL HTTPS no es válida", "HTTPS URL is invalid"),
                (["Editor", url], "Ya existe un acceso", "A shortcut already exists"),
            ):
                for language, message in (("es", spanish), ("en", english)):
                    with self.subTest(inputs=inputs, language=language), patch("builtins.input", side_effect=[*inputs, ""]), \
                            patch("sys.stdout", new=io.StringIO()) as output:
                        self.assertEqual(self.helper["main"](["run", language, "install-web-apps", ""]), 1)
                        self.assertIn(message, output.getvalue())

    def test_web_app_operations_run_only_after_terminal_confirmation(self):
        with tempfile.TemporaryDirectory() as directory, patch.dict(self.functions, {
            "web_app_directory": lambda: Path(directory), "available": lambda _path: True,
        }), patch("subprocess.run") as run, patch("sys.stdout", new=io.StringIO()) as output:
            name, url = "Editor", "https://example.org/"
            args = self.helper["web_app_command"](True, name, url)
            for answer, count in (("n", 0), ("", 1)):
                with patch("builtins.input", side_effect=[name, url, answer]) as prompt:
                    run.return_value = SimpleNamespace(returncode=0)
                    self.assertEqual(self.helper["execute"]("install-web-apps", ""), 0 if count else None)
                    self.assertEqual(run.call_count, count)
                    self.assertIn("[S/n]", prompt.call_args.args[0])
            run.assert_called_once_with(args, check=False)
            self.assertIn(url, output.getvalue())

            self.assertEqual(self.helper["web_app_mutation"](args[4:]), 0)
            removal = self.helper["web_app_removals"]()
            with patch.dict(self.functions, {"pick_rows": Mock(return_value=list(removal))}), \
                    patch("builtins.input", side_effect=["n", "s"]):
                run.reset_mock()
                self.assertIsNone(self.helper["execute"]("remove-web-apps", ""))
                run.assert_not_called()
                self.assertEqual(self.helper["execute"]("remove-web-apps", ""), 0)
                run.assert_called_once_with(next(iter(removal.values()))[0], check=False)

    def test_arch_removal_rejects_protected_targets_and_dependencies(self):
        command = self.helper["package_command"]
        probe = Mock()
        with patch.dict(self.functions, {"probe": probe}):
            for name in ("linux", "linux-lts", "linux-zen", "linux-cachyos", "linux-xanmod", "linux-xanmod-headers",
                         "linux-cachyos-docs", "nvidia-dkms", "nvidia-dkms-headers", "nvidia-dkms-docs",
                         "nvidia-dkms-git", "xone-dkms-git", "foo-dkms-bin", "dkms", "linux-firmware-dkms",
                         "linux-firmware-foo-dkms", "linux-firmware-foo-dkms-git", "python3-gobject-base"):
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

    def test_removal_hides_essential_packages_without_hiding_similar_names(self):
        protected = {"sway", "quickshell", "quickshell-git", "kernel-core", "selinux-policy-targeted", "dnf5-plugins",
                     "systemd-resolved", "glibc", "bash", "NetworkManager-wifi", "pacman", "sudo",
                     "libselinux", "python3-dnf", "python3-gobject-base", "python3-pip", "glibc-langpack-en"}
        allowed = {"swaylock-effects", "kerneltools", "systemdgenie", "bashate", "networkmanagerapplet", "editor",
                   "python310"}
        with patch.dict(self.functions, {"probe": Mock(return_value="\n".join(protected | allowed))}):
            for backend in (FEDORA[0], ARCH[0]):
                with self.subTest(backend=backend):
                    self.assertEqual(self.helper["package_names"]((backend, ()), False, user_only=True), allowed)
                    self.assertTrue(self.helper["valid_package"]("quickshell", backend, True))
                    self.assertTrue(self.helper["valid_package"]("python3-gobject-base", backend, True))

    def test_fedora_removal_checks_dnf5_transaction_for_essential_dependencies(self):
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
        for dependency in ("kernel", "kernel-core", "systemd-udev", "NetworkManager", "glibc\n ",
                           "python3-gobject-base", "kerneltools", None):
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
            with chdir(root), patch.dict(self.functions, {"BTOP": str(root / "missing"), "package_context": lambda _installing: None}), \
                    patch("os.stat", side_effect=fixture_stat):
                for case, path, directory_mode, file_mode, launches in cases:
                    with self.subTest(case=case), patch.dict(os.environ, {"PATH": path}), \
                            patch("subprocess.run", return_value=SimpleNamespace(returncode=0)) as run, \
                            patch("sys.stdout", new=io.StringIO()):
                        binary.parent.chmod(directory_mode)
                        binary.chmod(file_mode)
                        self.assertEqual(self.helper["execute"]("task-manager", ""), 0 if launches else 1)
                        if launches:
                            run.assert_called_once_with([str(binary)], check=False)
                        else:
                            run.assert_not_called()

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

    def test_task_manager_offers_to_install_missing_btop(self):
        for outcome in (None, 1):
            install = Mock(return_value=outcome)
            with self.subTest(outcome=outcome), patch.dict(self.functions, {
                "BTOP": "/nonexistent/btop", "execute": install,
            }), patch("shutil.which", return_value=None), patch("subprocess.run") as run:
                self.assertEqual(self.helper["execute_task_manager"](), outcome)
            install.assert_called_once_with("install-component", "btop")
            run.assert_not_called()

    def test_task_manager_runs_btop_after_a_successful_install(self):
        with patch.dict(self.functions, {
            "execute": Mock(return_value=0), "task_manager_binary": Mock(side_effect=[None, "/usr/bin/btop"]),
        }), patch("subprocess.run", return_value=Mock(returncode=0)) as run:
            self.assertEqual(self.helper["execute_task_manager"](), 0)
        run.assert_called_once_with(["/usr/bin/btop"], check=False)

    def test_terminal_closing_messages(self):
        finish = self.helper["finish_terminal"]
        t = self.functions["t"]
        for result, message, expected in ((None, "startmenu.terminal_cancelled", 0),
                                          (0, "startmenu.terminal_completed", 0),
                                          (3, "startmenu.terminal_error", 3)):
            with self.subTest(result=result), patch("builtins.input", return_value="") as wait, \
                    patch("sys.stdout", new=io.StringIO()) as output:
                self.assertEqual(finish(result), expected)
            self.assertEqual(output.getvalue().strip(), t(message, code=result))
            self.assertEqual(wait.called, result is not None)
        self.assertIn("Enter", t("startmenu.terminal_completed"))

    def test_packages_recheck_database_after_terminal_confirmation(self):
        with patch.dict(self.functions, {
            "package_context": Mock(return_value=FEDORA), "available": lambda _path: True,
            "package_names": Mock(side_effect=[{"lutris"}, set()]), "select_packages": Mock(return_value=["lutris"]),
        }), patch("builtins.input", return_value="s"), patch("subprocess.run") as run, patch("sys.stdout", new=io.StringIO()):
            self.assertEqual(self.helper["execute"]("install", ""), 1)
            run.assert_not_called()

    def test_gaming_catalog_requires_actual_availability_and_keeps_ge_last(self):
        probe = Mock(side_effect=lambda executable, *args, **kwargs: {
            "-S": "lutris\n",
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
            self.assertEqual(list(fedora), ["steam", "lutris", "battlenet", "run-exe", "proton-ge"])
            self.assertEqual(fedora["steam"][0], [
                "/usr/bin/flatpak", "install", "--user", "--from",
                "https://dl.flathub.org/repo/appstream/com.valvesoftware.Steam.flatpakref",
            ])
            self.assertTrue(fedora["lutris"])
            self.assertEqual(fedora["battlenet"], (
                ["/usr/bin/lutris", "lutris:battlenet"], "startmenu.source_lutris_battlenet",
            ))
            self.assertEqual(fedora["run-exe"][0], ["/usr/bin/wine"])
            self.assertTrue(fedora["proton-ge"][0][-1].endswith(".Proton-GE//stable"))
            context.return_value = ARCH
            with patch.dict(self.functions, {"available": lambda path: path != "/usr/bin/wine"}):
                arch = catalog()
            self.assertTrue(arch["lutris"])
            self.assertTrue(arch["battlenet"])
            self.assertIsNone(arch["run-exe"])
        with patch.dict(self.functions, {"available": lambda _path: False, "package_context": lambda _install: None}):
            self.assertFalse(any(self.helper["gaming_catalog"]().values()))

    def test_battlenet_requires_lutris_and_reports_missing_message(self):
        with patch.dict(self.functions, {"available": lambda path: path == "/usr/bin/lutris"}):
            self.assertEqual(
                self.helper["gaming_catalog"]("battlenet")["battlenet"],
                (["/usr/bin/lutris", "lutris:battlenet"], "startmenu.source_lutris_battlenet"),
            )
        for installed in (True, False):
            with patch.dict(self.functions, {
                "distribution": lambda: "fedora", "manager": lambda: "fedora",
                "available": lambda path, present=installed: present and path == "/usr/bin/lutris",
                "probe": lambda *_args, **_kwargs: "",
            }):
                self.assertEqual(self.helper["capabilities"]()["lutris"], installed)
            with patch.dict(self.functions, {
                "available": lambda path, present=installed: present and path == "/usr/bin/lutris",
                "package_context": lambda _installing: None,
            }), patch("sys.stdout", new=io.StringIO()) as output:
                self.assertEqual(self.helper["main"](["gaming"]), 0)
                self.assertEqual(json.loads(output.getvalue())["battlenet"], installed)
        with patch.dict(self.functions, {"available": lambda _path: False}), \
                patch("os.geteuid", return_value=1000), patch("subprocess.run") as run:
            self.assertIsNone(self.helper["gaming_catalog"]("battlenet")["battlenet"])
            self.assertEqual(self.helper["execute"]("battlenet", "extra"), 2)
            for language, message in (
                ("es", "Instala Lutris desde los repositorios de paquetes de tu sistema."),
                ("en", "Install Lutris from your system’s package repositories."),
            ):
                with self.subTest(language=language), patch("builtins.input", return_value="") as pause, \
                        patch("sys.stdout", new=io.StringIO()) as output:
                    self.assertEqual(self.helper["main"](["run", language, "battlenet", ""]), 1)
                    self.assertIn(message, output.getvalue())
                    pause.assert_called_once_with()
            run.assert_not_called()

    def test_battlenet_confirmation_and_fixed_arguments(self):
        args = ["/usr/bin/lutris", "lutris:battlenet"]
        for answer, tty, should_run in (("", True, True), ("s", True, True), ("yes", True, True),
                                        ("n", True, False), ("continuar", True, False),
                                        (EOFError(), True, False), ("", False, False)):
            with (
                self.subTest(answer=answer, tty=tty),
                patch.dict(self.functions, {"available": lambda path: path == "/usr/bin/lutris"}),
                patch("sys.stdin.isatty", return_value=tty),
                patch("builtins.input", side_effect=[answer]) as prompt,
                patch("sys.stdout", new=io.StringIO()) as output,
                patch("subprocess.run", return_value=SimpleNamespace(returncode=0)) as run,
            ):
                self.assertEqual(self.helper["execute"]("battlenet", ""), 0 if should_run else None)
                text = output.getvalue()
                for fragment in ("Battle.net", "lutris.net", "Blizzard", "/usr/bin/lutris lutris:battlenet"):
                    self.assertIn(fragment, text)
                self.assertNotIn("sudo", text)
                if tty:
                    prompt.assert_called_once_with("¿Continuar? [S/n] ")
                else:
                    prompt.assert_not_called()
                if should_run:
                    run.assert_called_once_with(args, check=False)
                else:
                    run.assert_not_called()
        lutris_present = iter([True, False])
        with (
            patch.dict(self.functions, {
                "available": lambda path: next(lutris_present) if path == "/usr/bin/lutris" else False,
            }),
            patch("builtins.input", return_value=""),
            patch("sys.stdout", new=io.StringIO()),
            patch("subprocess.run") as run,
        ):
            self.assertEqual(self.helper["execute"]("battlenet", ""), 1)
            run.assert_not_called()

    def test_battlenet_present_in_panel_and_i18n_catalogs(self):
        root = HELPER.parents[3]
        panel = HELPER.with_name("Panel.qml").read_text(encoding="utf-8")
        games_block = panel[panel.index("readonly property var installGames:"):panel.index("readonly property var choices:")]
        self.assertIn('item("battlenet", "startmenu.game_battlenet",', games_block)
        self.assertLess(games_block.index('"battlenet"'), games_block.index('"proton-ge"'))
        self.assertIn('entry.id === "battlenet"', panel)
        self.assertIn("!maintenanceData.lutris", panel)
        self.assertIn('"startmenu.lutris_missing"', panel)
        self.assertNotIn("lutris:battlenet", panel)
        for language in ("es", "en"):
            catalog = json.loads((root / f"i18n/{language}.json").read_text(encoding="utf-8"))
            with self.subTest(language=language):
                for key in ("startmenu.game_battlenet", "startmenu.lutris_missing", "startmenu.source_lutris_battlenet"):
                    self.assertTrue(catalog.get(key), key)
                self.assertIn("Battle.net", catalog["startmenu.game_battlenet"])
                self.assertIn("lutris.net", catalog["startmenu.source_lutris_battlenet"])
                self.assertIn("Blizzard", catalog["startmenu.source_lutris_battlenet"])

    def test_steam_install_uses_a_flatpakref_without_querying_remotes(self):
        with patch.dict(self.functions, {"available": lambda _path: True, "probe": Mock(return_value="")}):
            args, _source = self.helper["gaming_catalog"]("steam")["steam"] or ([], "")
            self.assertEqual(args[-2:], [
                "--from", "https://dl.flathub.org/repo/appstream/com.valvesoftware.Steam.flatpakref",
            ])
            self.functions["probe"].assert_not_called()

    def test_proton_ge_uses_the_flathub_scope_with_steam_installed(self):
        for remote_scopes, steam_scope in (
            ({"--user"}, "--user"), ({"--system"}, "--system"), ({"--user", "--system"}, "--system"),
            ({"--system"}, "--user"),
        ):
            def probe(_program, operation, scope, *_options):
                if operation == "remotes" and scope in remote_scopes:
                    return "flathub https://dl.flathub.org/repo\n"
                if operation == "info" and scope == steam_scope:
                    return "app/com.valvesoftware.Steam/x86_64/stable\n"
                return ""

            with self.subTest(remote_scopes=remote_scopes, steam_scope=steam_scope), patch.dict(self.functions, {
                "available": lambda _path: True, "probe": probe,
            }):
                entry = self.helper["gaming_catalog"]("proton-ge")["proton-ge"]
                if steam_scope not in remote_scopes:
                    self.assertIsNone(entry)
                else:
                    self.assertIsNotNone(entry)
                    args, source = entry
                    self.assertEqual(args[2], steam_scope)
                    self.assertEqual(source, "startmenu.source_flathub" if steam_scope == "--user"
                                     else "startmenu.source_flathub_system")

    def test_proton_ge_requires_its_own_consent_and_the_general_confirmation(self):
        args = ["/usr/bin/flatpak", "install", "--user", "flathub", "steam-proton-extension"]
        cases = ((["n"], True, False), ([EOFError()], True, False), (["", "NO"], True, False),
                 (["", EOFError()], True, False), (["", ""], True, True),
                 (["continuar"], True, False), (["sí", "continuar"], True, False),
                 (["sí", "yes"], True, True), ([], False, False))
        for answers, tty, should_run in cases:
            with (
                self.subTest(answers=answers, tty=tty),
                patch.dict(self.functions, {"gaming_catalog": lambda _action: {"proton-ge": (args, "startmenu.source_flathub")}}),
                patch("sys.stdin.isatty", return_value=tty),
                patch("builtins.input", side_effect=answers) as confirm,
                patch("sys.stdout", new=io.StringIO()) as output,
                patch("subprocess.run", return_value=SimpleNamespace(returncode=0)) as run,
            ):
                self.assertEqual(self.helper["execute"]("proton-ge", ""), 0 if should_run else None)
                self.assertEqual(run.call_count, int(should_run))
                self.assertEqual(confirm.call_count, len(answers))
                if tty:
                    self.assertIn("no oficial", confirm.call_args_list[0].args[0])
                self.assertIn("comunitaria", output.getvalue())

    def test_windows_program_confirmation(self):
        target = Path(self.enterContext(tempfile.TemporaryDirectory())) / "example.exe"
        target.touch()
        args = ["/usr/bin/wine"]
        for answer, tty, should_run in (("", True, True), ("s", True, True),
                                        ("continuar", True, False), ("no", True, False),
                                        (EOFError(), True, False), ("", False, False)):
            with (
                self.subTest(answer=answer, tty=tty),
                patch.dict(self.functions, {
                    "gaming_catalog": lambda _action: {"run-exe": (args, "startmenu.source_wine")},
                    "ensure_component": Mock(return_value=0),
                    "select_executable": lambda: str(target),
                }),
                patch("sys.stdin.isatty", return_value=tty),
                patch("builtins.input", side_effect=[answer]) as confirm,
                patch("sys.stdout", new=io.StringIO()),
                patch("subprocess.run", return_value=SimpleNamespace(returncode=0)) as run,
            ):
                self.assertEqual(self.helper["execute"]("run-exe", ""), 0 if should_run else None)
                if tty:
                    confirm.assert_called_once_with("¿Continuar? [S/n] ")
                else:
                    confirm.assert_not_called()
                if should_run:
                    run.assert_called_once_with([*args, str(target)], check=False)
                else:
                    run.assert_not_called()

    def test_windows_installer_prepares_wine_and_picker_before_opening_an_msi(self):
        installer = Path(self.enterContext(tempfile.TemporaryDirectory())) / "Windows Installer.MSI"
        installer.touch()
        prepare = Mock(return_value=0)
        select = Mock(return_value=installer)
        with patch.dict(self.functions, {"ensure_component": prepare, "select_executable": select,
                                         "available": lambda path: path == "/usr/bin/wine"}), \
                patch("builtins.input", return_value=""), patch("sys.stdout", new=io.StringIO()), \
                patch("subprocess.run", return_value=SimpleNamespace(returncode=0)) as run:
            self.assertEqual(self.helper["execute"]("run-exe", ""), 0)
            self.assertEqual([call.args for call in prepare.call_args_list], [("wine",), ("fzf",)])
            run.assert_called_once_with(["/usr/bin/wine", "msiexec", "/i", str(installer)], check=False)
            select.reset_mock()
            prepare.return_value = None
            self.assertIsNone(self.helper["execute"]("run-exe", ""))
            select.assert_not_called()

    def test_flatpak_app_list_sanitizes_metadata_and_requires_an_offered_ref(self):
        ref = "app/org.example.PrettyViewer/x86_64/stable"
        other = "app/org.example.AnotherApp/x86_64/stable"
        with patch.dict(self.functions, {
            "flathub_scope": lambda: "--user",
            "probe": Mock(return_value=f"{ref}\tPretty Viewer\tView images\n"
                          f"{other}\torg.example.AnotherApp\tAnother tool\n"
                          "app/org.example.Other/../../\tInvalid\tInvalid\n"),
        }), patch("builtins.input", return_value=""), patch("sys.stdout", new=io.StringIO()), \
                patch("subprocess.run", return_value=SimpleNamespace(returncode=0)) as run:
            entries = self.helper["flatpak_install_entries"]()
            self.assertEqual(entries, {other: {"ref": other, "name": "Another App", "summary": "Another tool"},
                                       ref: {"ref": ref, "name": "Pretty Viewer", "summary": "View images"}})
            self.assertEqual(self.helper["execute"]("install-flatpak-app", "app/org.example.Unknown/x86_64/stable"), 2)
            run.assert_not_called()
            self.assertEqual(self.helper["execute"]("install-flatpak-app", ref), 0)
            run.assert_called_once_with(["/usr/bin/flatpak", "install", "--user", "--", "flathub", ref], check=False)

    def test_gaming_removal_only_runs_selected_install_scope_after_consent(self):
        steam = self.helper["GAMING_FLATPAKS"]["steam"]
        with patch.dict(self.functions, {
            "available": lambda path: path == "/usr/bin/flatpak",
            "probe": lambda *args: steam if args[1:3] == ("info", "--user") and args[-1] == steam else "",
        }), patch("builtins.input", side_effect=["1", "n", "1", ""]), patch("sys.stdout", new=io.StringIO()), \
                patch("subprocess.run", return_value=SimpleNamespace(returncode=0)) as run:
            remove = self.helper["execute"]
            self.assertIsNone(remove("remove-gaming", ""))
            run.assert_not_called()
            self.assertEqual(remove("remove-gaming", ""), 0)
            run.assert_called_once_with(["/usr/bin/flatpak", "uninstall", "--user", "--", steam], check=False)

    def test_module_removal_archives_user_modules_and_rolls_back_on_failed_apply(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        directory = root / "modules"
        directory.mkdir(mode=0o700)
        module = directory / "optional-example"
        module.mkdir(mode=0o700)
        (module / "keep.txt").write_text("module files")
        (directory / "symlinked").symlink_to(module, target_is_directory=True)
        archive = self.helper["archive_module"]
        with patch("subprocess.run", side_effect=[SimpleNamespace(returncode=1), SimpleNamespace(returncode=0)]) as run, \
                patch("sys.stdout", new=io.StringIO()):
            self.assertRaises(self.helper["CatalogError"], archive, directory, "startmenu")
            self.assertRaises(self.helper["CatalogError"], archive, directory, "symlinked")
            run.assert_not_called()
            self.assertEqual(archive(directory, module.name), 1)
            self.assertTrue(module.is_dir())
            self.assertEqual(list(directory.glob(".removed-*")), [])
            self.assertEqual(archive(directory, module.name), 0)
            self.assertFalse(module.exists())
            backup, = directory.glob(".removed-*")
            self.assertEqual(stat.S_IMODE(backup.stat().st_mode), 0o700)
            self.assertEqual((backup / module.name / "keep.txt").read_text(), "module files")

    def test_core_modules_are_protected_from_removal(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        directory = root / "modules"
        directory.mkdir(mode=0o700)
        core = {"startmenu", "workspaces", "power", "settings", "clock", "about", "quicksettings"}
        self.assertTrue(core <= self.helper["CORE_MODULES"])
        removable = {name for name, _ in self.helper["removable_modules"](directory).values()}
        self.assertTrue(removable.isdisjoint(core))
        archive = self.helper["archive_module"]
        with patch("subprocess.run") as run:
            for name in sorted(core):
                with self.subTest(module=name):
                    self.assertRaises(self.helper["CatalogError"], archive, directory, name)
            run.assert_not_called()
