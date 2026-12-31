"""Documentation claims that must keep matching the code (issue #412)."""

import itertools
import json
import re
import shlex
import sys
import unittest
from pathlib import Path
from typing import ClassVar

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "lib"))
from tests.unit import profile_env  # noqa: F401 - throwaway profile

from swayshell import units


def read(path):
    return (ROOT / path).read_text(encoding="utf-8")


def flat(path):
    """The text with every run of whitespace as one space, so a wrapped line does not hide a phrase."""
    return " ".join(read(path).split())


def default_enabled_modules():
    modules = json.loads(read("config/config.default.json"))["modules"]
    return {name for name, value in modules.items() if value.get("enabled") is True}


class DefaultModulesTest(unittest.TestCase):
    # Module id -> how the README paragraph "Primeros pasos" names it.
    README_LABELS: ClassVar[dict[str, str]] = {
        "startmenu": "menú de inicio", "workspaces": "espacios de trabajo", "brightness": "brillo",
        "nightlight": "luz nocturna", "clock": "reloj", "cpu": "CPU", "memory": "memoria",
        "display": "pantallas", "bluetooth": "Bluetooth", "network": "red", "audio": "audio",
        "battery": "batería"}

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
        # A new default module must get a README label, and the README names the bar as the layout does.
        self.assertEqual(set(self.README_LABELS), placed)
        readme = flat("README.md")
        start = readme.index("## Primeros pasos")
        paragraph = readme[start:readme.index("```", start)]
        position = 0
        for section in ("left", "center", "right"):
            for island in layout[section]:
                for module in island:
                    label = self.README_LABELS[module]
                    found = re.compile(rf"(?<!\w){re.escape(label)}(?!\w)").search(paragraph, position)
                    self.assertIsNotNone(found, f"README: «{label}» falta o está fuera de orden")
                    position = found.end()


class ModuleRecordsDocTest(unittest.TestCase):
    def test_the_records_section_names_every_module_state_folder(self):
        folders = set(re.findall(r'state_dir / "(module-[a-z]+)"', read("bin/swayshellctl")))
        self.assertIn("module-origin", folders)
        section = read("docs/MODULOS-EXTERNOS.md").split("## Registro y cambios")[1].split("\n## ")[0]
        for folder in folders:
            self.assertIn(f"{folder}/", section)

    def test_the_architecture_table_names_every_module_state_folder(self):
        folders = set(re.findall(r'state_dir / "(module-[a-z]+)"', read("bin/swayshellctl")))
        section = read("docs/ARQUITECTURA.md").split("## Datos y estado")[1].split("\n## ")[0]
        for folder in folders:
            self.assertIn(f"swayshell/{folder}/", section)


class ModuleAuthorizationDocTest(unittest.TestCase):
    def test_the_features_page_says_the_window_authorizes_without_a_terminal(self):
        text = flat("docs/FUNCIONES.md")
        self.assertNotIn("autorizar el código se hace después en una terminal", text)
        self.assertIn("«Instalar» instala, autoriza y activa", text)
        self.assertIn("pregunta Sí o No en una ventana", text)

    def test_the_audit_names_the_window_way_of_module_trust(self):
        [finding] = [line for line in read("docs/AUDITORIA.md").splitlines()
                     if line.startswith("- Estado actual:") and "`module trust`" in line]
        self.assertIn("`--window`", finding)
        self.assertIn("Sí o No sin terminal", finding)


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
                name = re.escape(cited)
                gone = re.search(rf"`{name}` \(ya no existe\)|ventana anterior,? `{name}`", line) is not None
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
        self.assertRegex(release, r"""tags:\s*(?:\[\s*|\n\s*-\s*)['"]?v\*['"]?""")
        self.assertIn("`release.yml` no es una verificación", doc)
        self.assertIn("tag `v*`", doc)
        # The claim "every PR runs every workflow" only covers the workflows that run on PRs.
        for path in sorted((ROOT / ".github/workflows").glob("*.yml")):
            runs_on_pr = "pull_request" in path.read_text(encoding="utf-8")
            self.assertEqual(runs_on_pr, path.name != "release.yml", path.name)


class InstallerGroupsDocTest(unittest.TestCase):
    # Group -> row of docs/INSTALACION.md that must name the packages the installer offers for it.
    ROWS: ClassVar[dict[str, str]] = {
        "hotspot": "Punto de acceso", "network": "Red", "wireguard": "VPN", "firewall": "Cortafuegos",
        "drivers": "Controladores y firmware", "firmware": "Controladores y firmware",
        "power": "Energía y brillo", "brightness": "Energía y brillo", "audio": "Audio",
        "privileges": "Privilegios", "lock": "Bloqueo", "windows_vm": "Máquina virtual de Windows",
        "disks": "Discos",
        "desktop_integration": "Escritorio", "wifi": "Adaptador Wi-Fi",
    }
    # Offered groups described in prose instead of the table.
    PROSE: ClassVar[set[str]] = {"fonts", "chromium", "flatpak", "btop", "bluez", "nightlight", "fastfetch", "fzf",
                                 "fuzzel", "thunar", "mousepad", "imv", "mpv"}

    @staticmethod
    def installer_groups():
        """Group -> Fedora packages, read from the `collect_optional group command[:name]` lines of install.sh."""
        installer = read("scripts/install.sh")
        # The Fedora adapter's table: command -> package.
        start = installer.index("packages=([quickshell]=quickshell")
        adapter = installer[start:installer.index("manager_command=(", start)]
        table = dict(re.findall(r"\[([\w-]+)\]=([\w+.-]+)", adapter))
        groups = {}
        for group, entries in re.findall(r"(?m)^\s+collect_optional (\w+) (.+)$", installer.replace("\\\n", " ")):
            for entry in shlex.split(entries):
                command = entry.split(":", 1)[0]
                # Names that only exist on Arch (iproute2, bluez-utils) are not in the Fedora table.
                if command in table:
                    groups.setdefault(group, set()).add(table[command])
        return groups

    def test_every_group_of_the_installer_is_documented(self):
        offered = set(re.findall(r"(?m)^\s+collect_optional (\w+)", read("scripts/install.sh")))
        self.assertEqual(offered, set(self.ROWS) | self.PROSE)
        self.assertLessEqual(set(self.ROWS), set(self.installer_groups()))

    def test_the_table_names_the_packages_of_each_group(self):
        doc = read("docs/INSTALACION.md")
        rows = [line for line in doc.splitlines() if line.startswith("| ") and "`" in line]
        groups = self.installer_groups()
        for group, label in self.ROWS.items():
            row = next((line for line in rows if line.startswith(f"| {label} ")), None)
            self.assertIsNotNone(row, f"{group}: falta la fila «{label}»")
            for package in sorted(groups[group]):
                self.assertIn(f"`{package}`", row, f"{group}: {package}")
        # The Print key tools ship with the base installation, so the prose names them.
        for package in ("grim", "slurp", "wl-clipboard", "libnotify"):
            self.assertIn(f"`{package}`", doc)
        desktop = next(row for row in rows if row.startswith("| Escritorio "))
        self.assertNotIn("libnotify", desktop)

    def test_the_font_packages_are_in_the_prose(self):
        doc = read("docs/INSTALACION.md")
        fonts = self.installer_groups()["fonts"]
        self.assertEqual(fonts, {"cascadia-mono-nf-fonts", "google-noto-sans-symbols-2-fonts",
                                 "google-noto-color-emoji-fonts"})
        for package in sorted(fonts):
            self.assertIn(package, doc)


class PolkitDocTest(unittest.TestCase):
    def test_restart_syncs_the_installed_units(self):
        text = flat("docs/polkit.md")
        self.assertNotIn("al actualizar hay que ejecutar `scripts/install.sh`", text)
        self.assertIn("swayshellctl restart", text)
        self.assertNotIn("solo hace falta si la unidad aún no está instalada", text)
        self.assertIn("hace falta si la unidad aún no está instalada", text)
        self.assertIn("modificada o es un enlace", text)
        self.assertIn("swayshell-polkit.service", text)
        updates = flat("docs/ACTUALIZACIONES.md")
        self.assertIn("swayshellctl restart", updates)
        for unit in units.UNITS:
            self.assertIn(unit, updates, unit)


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


class FirewallDocTest(unittest.TestCase):
    def test_accepts_by_address_that_add_up_to_everything_are_documented(self):
        # #688: the accepts by address that cover every IPv4 or IPv6 address together leave the zone open.
        doc = flat("docs/FIREWALL.md")
        for claim in ("limitadas solo por dirección cubren juntas todo IPv4 o todo IPv6",
                      "sus puertos cuentan en aquella suma como abiertos a cualquiera"):
            self.assertIn(claim, doc)


class ChangelogTest(unittest.TestCase):
    def test_every_version_heading_follows_a_blank_line(self):
        lines = read("CHANGELOG.md").splitlines()
        glued = [line for previous, line in itertools.pairwise(lines)
                 if line.startswith("## ") and previous.strip()]
        self.assertEqual(glued, [])


class IconReorderDocTest(unittest.TestCase):
    def test_pins_are_only_promised_first_until_the_icons_are_dragged(self):
        modules = flat("docs/MODULOS.md")
        for heading, following in (("### Barra de tareas integrada", "###"), ("## Dock", "## ")):
            section = modules.partition(f" {heading} ")[2].partition(f" {following}")[0]
            self.assertIn("mientras no reordenes los iconos", section, heading)

    def test_the_mouse_reorder_section_covers_the_task_icons(self):
        section = (flat("docs/MODULOS.md").partition("### Reordenar con el ratón")[2]
                   .partition("## Espacios de trabajo")[0])
        for claim in ("barra de tareas", "dock", "`Escape` no cancela", "ya no se arrastra desde los iconos"):
            self.assertIn(claim, section)


class WorkspacesDocTest(unittest.TestCase):
    def test_each_bar_only_promises_the_workspaces_of_its_screen(self):
        self.assertIn("workspace.monitor?.name === screenName", read("shell/modules/workspaces/WorkspaceModel.js"))
        section = flat("docs/MODULOS.md").partition("## Espacios de trabajo")[2].partition(" ## ")[0]
        self.assertNotIn("de todas las pantallas", section)
        self.assertIn("solo los workspaces de su pantalla", section)


class ThumbnailDocTest(unittest.TestCase):
    def test_modules_doc_names_the_programs_that_watch_swaylock_for_the_thumbnails(self):
        source = read("shell/core/ThumbnailCache.qml")
        text = flat("docs/MODULOS.md")
        for program in ("pgrep", "pidwait"):
            self.assertIn(f"/usr/bin/{program}", source)
            self.assertIn(f"`{program}`", text)


class StartupDocTest(unittest.TestCase):
    def test_modules_doc_states_that_startup_may_add_the_new_shortcuts(self):
        self.assertIn('"--new-shortcuts"', read("bin/swayshellctl"))
        section = flat("docs/MODULOS.md").partition("## Estado, aplicación")[2].partition("Ante un fallo")[0]
        self.assertNotIn("No modifica la configuración del usuario", section)
        self.assertIn("atajos nuevos", section)
        self.assertIn("solo lectura", section)


class KeysDocTest(unittest.TestCase):
    NAMES: ClassVar[dict[str, str]] = {"mod4": "Super", "mod1": "Alt", "control": "Ctrl", "shift": "Shift",
                                       "escape": "Esc", "tab": "Tab", "e": "E", "p": "P",
                                       "space": "Espacio", "f4": "F4"}

    def test_every_binding_the_installer_adds_is_in_teclas(self):
        source = read("scripts/sway-autostart.py")
        combos = re.findall(r'(?m)^[A-Z_]+ = b"bindsym ([\w+]+) ', source)
        self.assertGreaterEqual(len(combos), 6)
        # The new shortcuts are listed in one tuple.
        new = re.search(r"(?ms)^NEW_SHORTCUTS = \(\n(.*?)^\)", source).group(1)
        combos += re.findall(r'b"bindsym (?:--no-warn )?([\w+]+) ', new)
        self.assertTrue({"Mod4+space", "Mod4+Control+space", "Mod1+F4"} <= set(combos), combos)
        doc = read("docs/TECLAS.md")
        for combo in combos:
            pieces = [self.NAMES[part.lower()] for part in combo.split("+")]
            label = "+".join(pieces)
            self.assertIn(label, doc, combo)


if __name__ == "__main__":
    unittest.main()
