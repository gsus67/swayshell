"""Documentation claims that must keep matching the code (issue #412)."""

import json
from pathlib import Path
import re
import sys
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tests.unit import profile_env  # noqa: F401 - throwaway profile


def read(path):
    return (ROOT / path).read_text(encoding="utf-8")


def flat(path):
    """The text with every run of whitespace as one space, so a wrapped line does not hide a phrase."""
    return " ".join(read(path).split())


def default_enabled_modules():
    modules = json.loads(read("config/config.default.json"))["modules"]
    return {name for name, value in modules.items() if value.get("enabled") is True}


class DefaultModulesTest(unittest.TestCase):
    def test_docs_do_not_ask_to_enable_what_is_already_enabled(self):
        enabled = default_enabled_modules()
        self.assertIn("startmenu", enabled)
        self.assertNotIn("quicksettings", enabled)
        for path in ("README.md", "docs/FUNCIONES.md"):
            text = read(path)
            self.assertNotIn("activa solo los espacios de trabajo", text, path)
            self.assertNotIn("activa los espacios de trabajo, el reloj y Ajustes", text, path)
            for command in re.findall(r"swayshellctl enable ([^\n`]+)", text):
                for module in command.split():
                    self.assertNotIn(module, enabled, f"{path}: `enable {module}` ya viene activado")
            self.assertIn("swayshellctl enable quicksettings", text, path)

    def test_module_docs_do_not_call_a_default_module_disabled(self):
        enabled = default_enabled_modules()
        self.assertLessEqual({"cpu", "memory", "audio", "network", "battery", "brightness", "bluetooth",
                              "nightlight", "startmenu"}, enabled)
        self.assertNotIn("power", enabled)
        modules = flat("docs/MODULOS.md")
        for stale in ("`cpu`, `memory`, `gpu` y `temperature` están desactivados",
                      "`audio` y `network` vienen desactivados",
                      "`battery`, `brightness`, `bluetooth`, `nightlight` y `power` están desactivados"):
            self.assertNotIn(stale, modules)
        self.assertNotIn("Actívalo con `swayshellctl enable startmenu`", flat("docs/STARTMENU.md"))
        self.assertIn("`power` está desactivado por defecto", modules)

    def test_docs_list_every_default_module_of_the_bar(self):
        layout = json.loads(read("config/config.default.json"))["layout"]
        placed = {module for section in layout.values() for island in section for module in island}
        self.assertEqual(placed, default_enabled_modules() | {"workspaces", "clock"})
        # The README names the same bar as the layout, left to right.
        readme = read("README.md")
        for label in ("menú de inicio", "espacios de trabajo", "brillo", "luz nocturna", "reloj", "CPU",
                      "memoria", "Bluetooth", "red", "audio", "batería"):
            self.assertIn(label, readme)


class FontTest(unittest.TestCase):
    def test_default_font_is_not_offered_by_the_installer_and_the_docs_say_so(self):
        installer = read("scripts/install.sh")
        self.assertNotRegex(installer, r"(?i)jetbrains")
        self.assertIn("cascadia-mono-nf-fonts", installer)
        for path in ("docs/MODULOS.md", "docs/INSTALACION.md"):
            text = flat(path)
            self.assertIn("JetBrainsMono Nerd Font", text, path)
            self.assertRegex(text, r"el instalador no (la )?ofrece", path)
        for path in ("docs/MODULOS.md", "docs/STARTMENU.md", "docs/TEMAS.md", "docs/INSTALACION.md"):
            self.assertIn("repositorios oficiales de Fedora", flat(path), path)
        self.assertIn("cascadia-mono-nf-fonts", read("docs/MODULOS.md"))


class SecurityDesignDocTest(unittest.TestCase):
    def test_every_cited_qml_file_exists_or_is_marked_as_gone(self):
        for number, line in enumerate(read("docs/DISENO-SELINUX-FIREWALL.md").splitlines(), 1):
            for cited in re.findall(r"`((?:shell/[\w/]+/)?\w+\.qml)`", line):
                if "/" in cited:
                    exists = (ROOT / cited).is_file()
                else:
                    exists = any((ROOT / "shell" / folder / cited).is_file() for folder in ("core", "ui"))
                gone = re.search(r"ya no existe|anterior|retirada|evolucion", line) is not None
                self.assertTrue(exists or gone, f"línea {number}: {cited} no existe")

    def test_the_cards_are_registered_where_the_doc_says(self):
        doc = read("docs/DISENO-SELINUX-FIREWALL.md")
        core = read("shell/core/qmldir")
        for name in ("SecurityCard", "CommandConfirmationCard", "MissingPackageCard"):
            self.assertRegex(core, rf"(?m)^{name} 1\.0 {name}\.qml$")
            self.assertTrue((ROOT / "shell/core" / f"{name}.qml").is_file())
            self.assertNotIn(f"shell/ui/{name}.qml", doc)
        self.assertFalse((ROOT / "shell/core/FirewallWindow.qml").exists())
        self.assertTrue((ROOT / "shell/core/SecurityWindowBody.qml").is_file())


class CiDocTest(unittest.TestCase):
    def test_every_workflow_is_documented_with_its_real_trigger(self):
        doc = flat("docs/CI.md")
        for path in sorted((ROOT / ".github/workflows").glob("*.yml")):
            self.assertIn(f"`{path.name}`", doc, path.name)
        release = read(".github/workflows/release.yml")
        self.assertNotIn("pull_request", release)
        self.assertRegex(release, r"tags:\s*\['v\*'\]")
        self.assertIn("`release.yml` no es una verificación", doc)
        self.assertIn("tag `v*`", doc)
        # The claim "every PR runs every workflow" only covers the workflows that run on PRs.
        for path in sorted((ROOT / ".github/workflows").glob("*.yml")):
            runs_on_pr = "pull_request" in path.read_text(encoding="utf-8")
            self.assertEqual(runs_on_pr, path.name != "release.yml", path.name)


class InstallerGroupsDocTest(unittest.TestCase):
    # Group -> packages that docs/INSTALACION.md must name in the row of that group.
    TABLE = {
        "hotspot": ("qrencode", "wl-clipboard"),
        "network": ("curl", "iputils"),
        "wireguard": ("wireguard-tools",),
        "firewall": ("firewalld", "iproute"),
        "drivers": ("pciutils",),
        "firmware": ("fwupd",),
        "power": ("power-profiles-daemon",),
        "brightness": ("brightnessctl",),
        "audio": ("pipewire", "wireplumber"),
        "privileges": ("polkit",),
        "lock": ("swaylock", "swayidle", "procps-ng"),
        "windows_vm": ("podman",),
        "screenshots": ("grim", "slurp"),
        "disks": ("util-linux", "udisks2", "xdg-utils"),
        "notifications": ("libnotify",),
        "desktop_integration": ("glib2", "desktop-file-utils", "xdg-desktop-portal", "gnome-keyring",
                                "libsecret"),
    }
    # Offered groups described in prose instead of the table.
    PROSE = {"fonts", "chromium", "flatpak", "btop", "bluez", "nightlight", "fastfetch", "fzf", "fuzzel",
             "thunar", "mousepad", "imv", "mpv"}

    def test_every_group_of_the_installer_is_documented(self):
        installer = read("scripts/install.sh")
        offered = set(re.findall(r"(?m)^\s+collect_optional (\w+)", installer))
        self.assertEqual(offered, set(self.TABLE) | self.PROSE)

    def test_the_table_names_the_packages_of_each_group(self):
        doc = read("docs/INSTALACION.md")
        rows = [line for line in doc.splitlines() if line.startswith("| ") and "`" in line]
        text = "\n".join(rows)
        for group, packages in self.TABLE.items():
            for package in packages:
                self.assertIn(f"`{package}`", text, f"{group}: {package}")
        # libnotify belongs to the notifications group, not to the desktop row.
        desktop = next(row for row in rows if row.startswith("| Escritorio "))
        self.assertNotIn("libnotify", desktop)
        notifications = next(row for row in rows if row.startswith("| Notificaciones "))
        self.assertIn("`libnotify`", notifications)

    def test_the_font_packages_are_in_the_prose(self):
        doc = read("docs/INSTALACION.md")
        for package in ("cascadia-mono-nf-fonts", "google-noto-sans-symbols-2-fonts",
                        "google-noto-color-emoji-fonts"):
            self.assertIn(package, doc)
            self.assertIn(package, read("scripts/install.sh"))


class PolkitDocTest(unittest.TestCase):
    def test_restart_syncs_the_installed_units(self):
        text = flat("docs/polkit.md")
        self.assertNotIn("al actualizar hay que ejecutar `scripts/install.sh`", text)
        self.assertIn("swayshellctl restart", text)
        self.assertIn("solo hace falta si la unidad aún no está instalada", text)
        units = read("lib/swayshell/units.py")
        self.assertIn('UNITS = ("swayshell-polkit.service", MAIN_UNIT)', units)
        self.assertIn("swayshellctl restart", read("docs/ACTUALIZACIONES.md"))


class AccentDocTest(unittest.TestCase):
    def test_accent_names_are_documented_per_theme(self):
        design = flat("docs/DISENO.md")
        start = design.index("`bar.accent` admite")
        paragraph = design[start:design.index("Tras editar `config.json`", start)]
        self.assertIn("dependen del tema", paragraph)
        self.assertIn("TEMAS.md#bloque-namedaccents-opcional", paragraph)
        self.assertIn("### Bloque `namedAccents` (opcional)", read("docs/TEMAS.md"))
        seen = {}
        for theme in sorted((ROOT / "themes").glob("*.json")):
            accents = tuple(sorted(json.loads(theme.read_text(encoding="utf-8")).get("namedAccents", {})))
            seen.setdefault(accents, []).append(theme.stem)
            for name in accents:
                self.assertIn(f"`{name}`", paragraph, f"{theme.stem}: {name}")
        self.assertEqual(len(seen), 2, seen)
        for names in seen.values():
            for theme in names:
                self.assertIn(f"`{theme}`", paragraph)


class KeysDocTest(unittest.TestCase):
    NAMES = {"mod4": "Super", "mod1": "Alt", "control": "Ctrl", "shift": "Shift", "escape": "Esc", "tab": "Tab",
             "e": "E", "p": "P"}

    def test_every_binding_the_installer_adds_is_in_teclas(self):
        source = read("scripts/sway-autostart.py")
        combos = re.findall(r'(?m)^[A-Z_]+ = b"bindsym ([\w+]+) ', source)
        self.assertGreaterEqual(len(combos), 6)
        doc = read("docs/TECLAS.md")
        for combo in combos:
            pieces = [self.NAMES[part.lower()] for part in combo.split("+")]
            label = "+".join(pieces)
            self.assertIn(label, doc, combo)


if __name__ == "__main__":
    unittest.main()
