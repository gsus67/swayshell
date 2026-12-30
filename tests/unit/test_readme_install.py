"""The quick install command: one copy-paste block, identical in README.md and docs/INSTALACION.md.

It always installs the latest version: it clones the official repository without pinning a tag or a
branch, so the copy lands on `main` tracking origin, which the menu update and the bootstrap require.
"""

import hashlib
import json
import re
import subprocess
import sys
import tempfile
import unittest
from itertools import pairwise
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tests.unit import profile_env  # noqa: F401 - throwaway profile

URL = "https://github.com/gsus67/swayshell.git"
DESTINATION = "~/.local/share/swayshell-src"
INSTALLER = f"{DESTINATION}/scripts/install.sh"
FENCE = re.compile(r"^```sh\n(.*?)^```", re.MULTILINE | re.DOTALL)
VERSION_TAG = re.compile(r"\bv?\d+\.\d+\.\d+\b")
README_MAX_LINES = 60
VERIFIED_HEADING = "Instalación verificada (firmas)"
VERIFIED_LINK = "docs/INSTALACION.md#instalación-verificada-firmas"
TARBALL_CHECK = ('awk -v f="swayshell-$release.tar.gz" \'$2 == f || $2 == "*" f\' SHA256SUMS'
                 " | sha256sum --check")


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
                self.assertEqual(installer, INSTALLER)
                self.assertEqual(clone, f"git clone --depth 1 {URL} {DESTINATION}")

    def test_clones_the_official_repository_without_pinning_a_version(self):
        for name in ("README.md", "docs/INSTALACION.md"):
            with self.subTest(name=name):
                clone = self.command(name).split(" && ")[0]
                self.assertEqual(clone.split(), ["git", "clone", "--depth", "1", URL, DESTINATION])
                for pinned in ("--branch", "-b", "--revision", "--single-branch", "#", "@"):
                    self.assertNotIn(pinned, clone.split() if pinned.startswith("-") else clone)
                self.assertIsNone(VERSION_TAG.search(clone), "the quick install must not pin a version")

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

    def test_the_guide_explains_the_copy_stays_on_main(self):
        text = (ROOT / "docs/INSTALACION.md").read_text(encoding="utf-8")
        quick = text[text.index("## Instalación rápida"):text.index(f"## {VERIFIED_HEADING}")]
        self.assertIn("la última", quick)
        self.assertIn("rama `main`", quick)

    def test_the_changelog_has_a_section_for_the_project_version(self):
        changelog = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
        self.assertRegex(changelog, rf"(?m)^## v{re.escape(project_version())}$")

    def test_every_changelog_section_follows_a_blank_line(self):
        lines = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8").splitlines()
        self.assertEqual([line for before, line in pairwise(lines)
                          if line.startswith("## ") and before.strip()], [])

    def test_the_changelog_does_not_announce_a_fix_for_a_double_read_never_released(self):
        changelog = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
        self.assertNotIn("ya no se leen dos veces", " ".join(changelog.split()))

    def test_the_start_menu_guide_says_where_a_failed_launch_is_told(self):
        guide = " ".join((ROOT / "docs/STARTMENU.md").read_text(encoding="utf-8").split())
        self.assertIn("error de lanzamiento llega como notificación del escritorio, no en el menú", guide)

    def test_the_failed_launch_notice_is_not_promised_without_notify_send(self):
        for name in ("docs/STARTMENU.md", "CHANGELOG.md"):
            text = " ".join((ROOT / name).read_text(encoding="utf-8").split())
            self.assertIn("si no está `notify-send` (`libnotify`), solo queda en el diario", text, name)


class ReadmeTest(unittest.TestCase):
    def test_readme_is_short(self):
        lines = (ROOT / "README.md").read_text(encoding="utf-8").splitlines()
        self.assertLessEqual(len(lines), README_MAX_LINES)

    def test_readme_keeps_the_basics_and_links_to_the_docs(self):
        text = (ROOT / "README.md").read_text(encoding="utf-8")
        for heading in ("## Instalación rápida", "## Primeros pasos", "## Documentación", "## Licencia"):
            self.assertIn(heading, text)
        for link in ("docs/INSTALACION.md", "docs/FUNCIONES.md", "docs/STARTMENU.md", "docs/MODULOS.md",
                     "docs/TEMAS.md", "docs/DISENO.md", "SECURITY.md", "CONTRIBUTING.md", "CHANGELOG.md"):
            self.assertIn(f"]({link})", text, link)
        # The start menu is already on in a new install: only quicksettings is left to enable.
        self.assertIn("swayshellctl enable quicksettings", text)
        self.assertNotIn("swayshellctl enable startmenu", text)

    def test_every_local_link_in_the_readme_exists(self):
        text = (ROOT / "README.md").read_text(encoding="utf-8")
        for target in re.findall(r"\]\((?!https?://)([^)#]+)(?:#[^)]*)?\)", text):
            self.assertTrue((ROOT / target).is_file(), target)

    def test_signature_verification_stays_in_the_guide_and_the_readme_links_to_it(self):
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        self.assertIn(f"]({VERIFIED_LINK})", readme)
        guide = (ROOT / "docs/INSTALACION.md").read_text(encoding="utf-8")
        self.assertIn(f"\n## {VERIFIED_HEADING}\n", guide)
        quick = guide.index("## Instalación rápida")
        verified = guide.index(f"## {VERIFIED_HEADING}")
        self.assertLess(quick, verified)
        # The release sums may list files that are not downloaded (the ISO of swayshell-iso), and
        # `--ignore-missing` would pass without checking anything when the tarball line is absent: only
        # the line of the tarball is checked, and an absent line fails.
        self.assertNotIn("--ignore-missing", guide)
        self.assertEqual(2, guide.count(TARBALL_CHECK))
        self.assertIn(TARBALL_CHECK, guide[verified:])
        self.assertNotIn("sha256sum --check SHA256SUMS", guide)
        self.assertIn("--release \"$release\"", guide[verified:])

    def test_the_documented_checksum_check_fails_when_the_tarball_line_is_missing(self):
        digest = hashlib.sha256(b"tarball").hexdigest()
        other = hashlib.sha256(b"iso").hexdigest()
        cases = (
            # (SHA256SUMS contents, tarball contents, expected exit status)
            (f"{digest}  swayshell-vX.Y.Z.tar.gz\n{other}  swayshell-iso.iso\n", b"tarball", 0),
            (f"{digest} *swayshell-vX.Y.Z.tar.gz\n", b"tarball", 0),
            (f"{other}  swayshell-iso.iso\n", b"tarball", 1),
            # A name that only starts with the tarball name is not the tarball.
            (f"{digest}  swayshell-vX.Y.Z.tar.gz.sig\n", b"tarball", 1),
            (f"{digest}  swayshell-vX.Y.Z.tar.gz.algo\n{other}  swayshell-iso.iso\n", b"tarball", 1),
            (f"{digest} *swayshell-vX.Y.Z.tar.gz.algo\n", b"tarball", 1),
            ("", b"tarball", 1),
            (f"{digest}  swayshell-vX.Y.Z.tar.gz\n", b"changed", 1),
        )
        for sums, content, expected in cases:
            with self.subTest(sums=sums, content=content), tempfile.TemporaryDirectory() as directory:
                (Path(directory) / "SHA256SUMS").write_text(sums, encoding="utf-8")
                (Path(directory) / "swayshell-vX.Y.Z.tar.gz").write_bytes(content)
                result = subprocess.run(  # noqa: S603 - fixed local shell and a documented line
                    ["/usr/bin/bash", "-c", TARBALL_CHECK], cwd=directory, env={"release": "vX.Y.Z", "PATH": "/usr/bin"},
                    stdin=subprocess.DEVNULL, capture_output=True, text=True, check=False, timeout=15)
                self.assertEqual(result.returncode, expected, result.stderr)

    def test_detail_moved_out_of_the_readme_is_in_the_docs(self):
        functions = (ROOT / "docs/FUNCIONES.md").read_text(encoding="utf-8")
        for needle in ("## Qué incluye", "## Configuración", "`bar.position`", "`lock.backend`",
                       "swayshellctl module install", "## Arranque manual en Sway", "## Módulos externos"):
            self.assertIn(needle, functions, needle)
        contributing = (ROOT / "CONTRIBUTING.md").read_text(encoding="utf-8")
        self.assertIn("node tests/unit/layout.test.js", contributing)
        # Quickshell 0.2.1 hides console.log: the debugging note must name the switch that shows it.
        self.assertIn("Quickshell 0.2.1", contributing)
        self.assertIn("console.log", contributing)
        self.assertIn("QT_LOGGING_RULES=qml.debug=true", contributing)
        self.assertIn("systemctl --user edit swayshell.service", contributing)
        self.assertIn("Environment=QT_LOGGING_RULES=qml.debug=true", contributing)
        self.assertIn("systemctl --user restart swayshell.service", contributing)
        self.assertIn("journalctl --user -u swayshell.service", contributing)
        self.assertIn("systemctl --user revert swayshell.service", contributing)
        self.assertIn("`codeql.yml`", (ROOT / "docs/CI.md").read_text(encoding="utf-8"))


class InstallerAdoptsReleaseCloneTest(unittest.TestCase):
    """A clone made earlier at a release tag is detached; updates need a local main tracking origin.

    The quick install clone is already on main. The installer's behavior on both kinds of clone is
    tested in tests/unit/test_install.py.
    """

    def test_warning_is_translated(self):
        for language in ("es", "en"):
            catalog = json.loads((ROOT / "i18n" / f"{language}.json").read_text(encoding="utf-8"))
            self.assertIn("{path}", catalog["install.release_branch_failed"])
            # A rejected copy is never told to run Git commands by hand: those would honor its local settings.
            unsupported = catalog["install.release_config_unsupported"]
            self.assertIn("{path}", unsupported)
            self.assertNotIn("git -C", unsupported)


if __name__ == "__main__":
    unittest.main()
