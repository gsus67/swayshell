"""The quick install command: one copy-paste block, identical in README.md and docs/INSTALACION.md."""

import json
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
URL = "https://github.com/gsus67/swayshell.git"
TAG = re.compile(r"v(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)")
FENCE = re.compile(r"^```sh\n(.*?)^```", re.MULTILINE | re.DOTALL)
BRANCH = re.compile(r"--branch (\S+)")


def quick_commands(name):
    text = (ROOT / name).read_text(encoding="utf-8")
    return [block.strip() for block in FENCE.findall(text) if "git clone" in block]


def project_version():
    """The version in the VERSION file; never read from Git tags, which a CI checkout may not have."""
    return (ROOT / "VERSION").read_text(encoding="utf-8").strip()


class QuickInstallTest(unittest.TestCase):
    def command(self, name):
        commands = quick_commands(name)
        self.assertEqual(len(commands), 1, f"{name} must have exactly one quick install block")
        return commands[0]

    def test_command_exists_and_is_one_line_with_two_commands(self):
        for name in ("README.md", "docs/INSTALACION.md"):
            with self.subTest(name=name):
                command = self.command(name)
                self.assertEqual(len(command.splitlines()), 1)
                clone, installer = command.split(" && ")
                self.assertTrue(clone.startswith("git clone --depth 1 --branch "))
                self.assertEqual(installer, "~/.local/share/swayshell-src/scripts/install.sh")
                self.assertTrue(clone.endswith(f" {URL} ~/.local/share/swayshell-src"))

    def test_single_official_url_and_no_download_pipes(self):
        for name in ("README.md", "docs/INSTALACION.md"):
            with self.subTest(name=name):
                command = self.command(name)
                self.assertEqual(command.count("https://"), 1)
                self.assertEqual(command.count(URL), 1)
                self.assertNotIn("curl", command.lower())
                self.assertNotIn("wget", command.lower())
                self.assertNotRegex(command, r"\|\s*(sudo\s+)?(ba|z|da)?sh\b")
                self.assertNotIn("|", command)

    def test_same_command_in_readme_and_installation_guide(self):
        self.assertEqual(self.command("README.md"), self.command("docs/INSTALACION.md"))

    def test_branch_is_the_project_version(self):
        version = project_version()
        self.assertRegex(f"v{version}", TAG)
        for name in ("README.md", "docs/INSTALACION.md"):
            with self.subTest(name=name):
                match = BRANCH.search(self.command(name))
                self.assertIsNotNone(match)
                self.assertEqual(match.group(1), f"v{version}",
                                 "the quick install must clone the tag of the version in VERSION")

    def test_the_changelog_has_a_section_for_the_project_version(self):
        changelog = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
        self.assertRegex(changelog, rf"(?m)^## v{re.escape(project_version())}$")

    def test_verified_procedure_kept_after_the_quick_install(self):
        for name in ("README.md", "docs/INSTALACION.md"):
            with self.subTest(name=name):
                text = (ROOT / name).read_text(encoding="utf-8")
                quick = text.index("Instalación rápida")
                verified = text.index("Instalación verificada (firmas)")
                self.assertLess(quick, verified)
                self.assertIn("sha256sum --check SHA256SUMS", text[verified:])
                self.assertIn("--release \"$release\"", text[verified:])


class InstallerAdoptsReleaseCloneTest(unittest.TestCase):
    """`git clone --branch vX.Y.Z` is detached; updates need a local main tracking origin.

    The installer's behavior on a real tagged clone is tested in tests/unit/test_install.py.
    """

    def test_warning_is_translated(self):
        for language in ("es", "en"):
            catalog = json.loads((ROOT / "i18n" / f"{language}.json").read_text(encoding="utf-8"))
            self.assertIn("{path}", catalog["install.release_branch_failed"])


if __name__ == "__main__":
    unittest.main()
