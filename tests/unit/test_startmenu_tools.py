"""Catalog tools of the start menu: install, ownership record and removal."""

import io
import json
import os
import re
import runpy
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tests.unit import profile_env  # noqa: F401 - throwaway profile

HELPER = ROOT / "shell/modules/startmenu/maintenance.py"
FEDORA = ("/usr/bin/dnf5", ("fedora", "updates"))
ARCH = ("/usr/bin/pacman", ("core", "extra"))
SUDO = "/usr/bin/sudo"


class CatalogToolTests(unittest.TestCase):
    def setUp(self):
        self.helper = runpy.run_path(str(HELPER))
        self.functions = self.helper["package_context"].__globals__
        # The argv compared here is the command itself, without its wrapper (see TransactionSignalTests).
        self.functions["root_guarded"] = lambda command: command
        state = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, {"XDG_STATE_HOME": state}))
        self.enterContext(patch("sys.stdin.isatty", return_value=True))
        self.output = self.enterContext(patch("sys.stdout", new=io.StringIO()))
        self.record = Path(state) / "swayshell/installed-tools.json"

    def write_record(self, tools):
        self.record.parent.mkdir(parents=True, exist_ok=True)
        self.record.write_text(json.dumps({"version": 1, "tools": tools}), encoding="utf-8")

    def test_menu_rows_and_translations_match_the_tool_tables(self):
        panel = (ROOT / "shell/modules/startmenu/Panel.qml").read_text(encoding="utf-8")
        for prop, table in (("developmentTools", "DEVELOPMENT_TOOLS"), ("creationTools", "CREATION_TOOLS"),
                            ("browserTools", "BROWSER_TOOLS"), ("cybersecurityTools", "CYBERSECURITY_TOOLS")):
            block = panel.split(f"readonly property var {prop}: [", 1)[1].split("\n    ]", 1)[0]
            self.assertEqual(re.findall(r'\["([a-z-]+)", "', block), list(self.helper[table]))
        for language in ("en", "es"):
            messages = json.loads((ROOT / f"i18n/{language}.json").read_text(encoding="utf-8"))
            for name in self.helper["CATALOG_TOOLS"]:
                self.assertIn("startmenu.tool_" + name.replace("-", "_"), messages)
        service = (ROOT / "shell/core/MaintenanceService.qml").read_text(encoding="utf-8")
        for action in self.helper["TOOL_ACTIONS"]:
            self.assertIn(f'"{action}"', service.split('? "run-floating"')[0])

    def test_a_missing_damaged_or_linked_record_owns_nothing(self):
        owned = self.helper["owned_tools"]
        self.assertEqual(owned(), {})
        self.write_record({"git": {"packages": ["git"], "added": []}})
        other = self.record.with_name("other.json")
        self.record.rename(other)
        self.record.symlink_to(other)
        self.assertEqual(owned(), {})
        self.record.unlink()
        for content in ("{", "[]", '{"tools": []}', "null"):
            with self.subTest(content=content):
                self.record.write_text(content, encoding="utf-8")
                self.assertEqual(owned(), {})

    def test_the_record_can_only_name_packages_of_each_tool(self):
        self.write_record({
            "git": {"packages": ["git", "bash"], "added": ["perl-Git", "--repo=x"]},
            "jq": {"packages": ["sudo"], "added": []},
            "gimp": {"flatpak": "--user"},
            "handbrake": {"flatpak": "--installation=x"},
            "unknown": {"packages": ["git"], "added": []},
        })
        self.assertEqual(self.helper["owned_tools"](), {"git": {"packages": ["git"], "added": ["perl-Git"]}})

    def install(self, name, answer, snapshots, context=ARCH, preview=""):
        with patch.dict(self.functions, {
            "available": lambda path: path == SUDO,
            "distribution": lambda: "arch",
            "package_context": lambda _installing: context,
            "installed_package_set": iter(snapshots).__next__,
            "probe": lambda *_args, **_kwargs: preview,
        }), patch("builtins.input", return_value=answer), patch("subprocess.run") as run:
            run.return_value.returncode = 0
            return self.helper["execute"]("install-tool", name), run

    def test_install_confirms_and_records_only_what_was_missing(self):
        before = {"bash", "python"}
        after = before | {"python-pip", "python-packaging"}
        result, run = self.install("python", "s", [before, before, after], preview="python-pip\npython-packaging\n")
        self.assertEqual(result, 0)
        run.assert_called_once_with(
            [SUDO, "--", "/usr/bin/pacman", "-S", "--noconfirm", "--", "python-pip"], check=False)
        self.assertEqual(self.helper["owned_tools"](),
                         {"python": {"packages": ["python-pip"], "added": ["python-packaging", "python-pip"]}})

    def test_a_declined_install_records_nothing(self):
        result, run = self.install("git", "n", [{"bash"}, {"bash"}], preview="git\n")
        self.assertIsNone(result)
        run.assert_not_called()
        self.assertFalse(self.record.exists())

    def test_what_was_already_there_is_never_claimed(self):
        result, run = self.install("git", "s", [{"git"}])
        self.assertEqual(result, 0)
        run.assert_not_called()
        self.assertFalse(self.record.exists())

    def test_nothing_is_installed_without_the_list_of_installed_packages(self):
        result, run = self.install("git", "s", [set()])
        self.assertEqual(result, 1)
        run.assert_not_called()

    def test_removal_needs_a_record(self):
        with patch.dict(self.functions, {
            "package_context": lambda _installing: ARCH,
            "installed_package_set": lambda: {"git"},
        }), patch("subprocess.run") as run:
            self.assertEqual(self.helper["removable_tools"](), set())
            self.assertEqual(self.helper["execute"]("remove-tool", "git"), 1)
            run.assert_not_called()

    def test_removal_takes_the_recorded_packages_and_forgets_them(self):
        self.write_record({"git": {"packages": ["git"], "added": ["git", "perl-Git"]}})
        with patch.dict(self.functions, {
            "available": lambda path: path == SUDO,
            "package_context": lambda _installing: ARCH,
            "installed_package_set": lambda: {"git", "perl-Git"},
            "probe": lambda *_args, **_kwargs: "git\nperl-Git\n",
        }), patch("builtins.input", return_value="s"), patch("subprocess.run") as run:
            run.return_value.returncode = 0
            self.assertEqual(self.helper["execute"]("remove-tool", "git"), 0)
            run.assert_called_once_with([SUDO, "--", "/usr/bin/pacman", "-Rns", "--", "git"], check=False)
        self.assertEqual(self.helper["owned_tools"](), {})

    def test_dnf_removal_never_reaches_beyond_what_was_installed(self):
        self.write_record({"python": {"packages": ["python3-pip"], "added": ["python3-pip"]}})

        def preview(*args, **_kwargs):
            extra = "" if "--setopt=clean_requirements_on_remove=False" in args else (
                "Removing unused dependencies:\n someone-else  noarch  1  fedora  1 KiB\n")
            return ("Package       Arch    Version  Repository  Size\nRemoving:\n"
                    " python3-pip  noarch  1        fedora      1 KiB\n" + extra
                    + "\nTransaction Summary:\n Removing: 1 package\n")

        with patch.dict(self.functions, {
            "available": lambda path: path == SUDO,
            "package_context": lambda _installing: FEDORA,
            "installed_package_set": lambda: {"python3", "python3-pip"},
            "probe": preview,
        }):
            args = self.helper["tool_package_removal"]("python")
        self.assertIn("--setopt=clean_requirements_on_remove=False", args)
        self.assertEqual(args[-3:], ["remove", "--", "python3-pip"])

    def test_dnf_removal_is_refused_when_another_package_depends_on_it(self):
        self.write_record({"git": {"packages": ["git"], "added": ["git"]}})
        table = ("Package  Arch    Version  Repository  Size\nRemoving:\n git  x86_64  1  fedora  1 KiB\n"
                 "Removing dependent packages:\n mytool  x86_64  1  fedora  1 KiB\n"
                 "\nTransaction Summary:\n Removing: 2 packages\n")
        with patch.dict(self.functions, {
            "available": lambda path: path == SUDO,
            "package_context": lambda _installing: FEDORA,
            "installed_package_set": lambda: {"git", "mytool"},
            "probe": lambda *_args, **_kwargs: table,
        }):
            self.assertIsNone(self.helper["tool_package_removal"]("git"))

    def test_fedora_handbrake_uses_flathub_and_records_the_scope(self):
        with patch.dict(self.functions, {
            "available": lambda _path: False,
            "distribution": lambda: "fedora",
            "ensure_flathub": lambda: 0,
            "flathub_scope": lambda: "--user",
            "install_flatpak_app": lambda ref, _entry, **_kwargs: 0 if ref == "app/fr.handbrake.ghb//stable" else 1,
        }):
            self.assertEqual(self.helper["execute"]("install-tool", "handbrake"), 0)
        self.assertEqual(self.helper["owned_tools"](), {"handbrake": {"flatpak": "--user"}})

    def install_from_flathub(self, name, distribution, machine="x86_64"):
        installs = []
        with patch.dict(self.functions, {
            "available": lambda _path: False,
            "distribution": lambda: distribution,
            "ensure_flathub": lambda: 0,
            "flathub_scope": lambda: "--user",
            "install_flatpak_app": lambda ref, _entry, *, warning="": installs.append((ref, warning)) or 0,
        }), patch("platform.machine", return_value=machine):
            return self.helper["execute"]("install-tool", name), installs

    def test_browsers_without_a_package_come_from_flathub_and_warn_if_unverified(self):
        warning = "startmenu.browser_unverified_warning"
        expected = {
            "brave": ("app/com.brave.Browser//stable", ""),
            "librewolf": ("app/io.gitlab.librewolf-community//stable", ""),
            "zen": ("app/app.zen_browser.zen//stable", ""),
            "chrome": ("app/com.google.Chrome//stable", warning),
            "vivaldi": ("app/com.vivaldi.Vivaldi//stable", warning),
            "edge": ("app/com.microsoft.Edge//stable", warning),
        }
        for distribution in ("fedora", "arch"):
            for name, install in expected.items():
                if distribution == "arch" and name in ("librewolf", "vivaldi"):
                    continue
                with self.subTest(distribution=distribution, name=name):
                    self.assertEqual(self.install_from_flathub(name, distribution), (0, [install]))
                    self.assertEqual(self.helper["owned_tools"]()[name], {"flatpak": "--user"})

    def test_librewolf_and_vivaldi_on_arch_use_their_packages(self):
        for name in ("librewolf", "vivaldi"):
            with self.subTest(name=name):
                result, run = self.install(name, "n", [{"bash"}, {"bash"}], preview=f"{name}\n")
                self.assertIsNone(result)
                run.assert_not_called()
                self.assertIn(f"/usr/bin/pacman -S --noconfirm -- {name}", self.output.getvalue())

    def test_edge_is_refused_outside_x86_64(self):
        self.assertEqual(self.install_from_flathub("edge", "fedora", "aarch64"), (1, []))
        self.assertFalse(self.record.exists())
        with patch("platform.machine", return_value="aarch64"):
            self.assertFalse(self.helper["tool_supported"]("edge"))
            self.assertTrue(self.helper["tool_supported"]("brave"))

    def test_handbrake_on_arch_keeps_using_its_package(self):
        result, run = self.install("handbrake", "n", [{"bash"}, {"bash"}], preview="handbrake\n")
        self.assertIsNone(result)
        run.assert_not_called()
        self.assertIn("pacman -S", self.output.getvalue())

    def test_any_launcher_of_a_browser_counts_as_installed(self):
        for name, path in (("chromium", "/usr/bin/chromium-browser"), ("chromium", "/usr/bin/chromium"),
                           ("brave", "/usr/bin/brave")):
            with self.subTest(path=path), patch.dict(self.functions, {"available": {path}.__contains__}):
                self.assertEqual(self.helper["installed_tools"](), [name])

    def test_cybersecurity_tools_come_only_from_official_packages(self):
        catalog = self.helper["CYBERSECURITY_TOOLS"]
        self.assertEqual(list(catalog), ["nmap", "wireshark", "hydra", "medusa", "john", "arp-scan"])
        for name, (paths, fedora, arch) in catalog.items():
            with self.subTest(name=name):
                self.assertEqual(paths, (f"/usr/bin/{name}",))
                self.assertEqual(fedora, (name,))
                self.assertEqual(arch, ("wireshark-qt" if name == "wireshark" else name,))
                self.assertNotIn(name, self.helper["TOOL_FALLBACK_FLATPAKS"])

    def test_cybersecurity_install_warns_before_asking_and_installs_only_the_choice(self):
        result, run = self.install("nmap", "n", [{"bash"}, {"bash"}], preview="nmap\n")
        self.assertIsNone(result)
        run.assert_not_called()
        output = self.output.getvalue()
        self.assertIn(self.functions["t"]("startmenu.cybersecurity_warning"), output)
        self.assertIn("/usr/bin/pacman -S --noconfirm -- nmap", output)

    def test_other_tools_do_not_show_the_cybersecurity_warning(self):
        self.install("git", "n", [{"bash"}, {"bash"}], preview="git\n")
        self.assertNotIn(self.functions["t"]("startmenu.cybersecurity_warning"), self.output.getvalue())

    def test_tool_actions_need_a_floating_terminal_and_a_known_tool(self):
        main = self.helper["main"]
        calls = []
        with patch.dict(self.functions, {
            "has_foot_parent": lambda: True,
            "execute": lambda *args: calls.append(args) or 0,
        }), patch("builtins.input", return_value=""):
            self.assertEqual(main(["run", "en", "install-tool", "git"]), 2)
            self.assertEqual(main(["run-floating", "en", "install-tool", "bash"]), 2)
            self.assertEqual(main(["run-floating", "en", "remove-tool", ""]), 2)
            self.assertEqual(calls, [])
            self.assertEqual(main(["run-floating", "en", "install-tool", "git"]), 0)
        self.assertEqual(calls, [("install-tool", "git")])


if __name__ == "__main__":
    unittest.main()
