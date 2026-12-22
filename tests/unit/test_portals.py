import configparser
from pathlib import Path
import re
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from tests.unit import profile_env  # noqa: E402,F401 - throwaway profile

ROOT = Path(__file__).resolve().parents[2]
PACKAGES = (
    "xdg-desktop-portal", "xdg-desktop-portal-wlr", "xdg-desktop-portal-gtk",
    "gnome-keyring", "libsecret",
)


class PortalTests(unittest.TestCase):
    def test_fedora_maps_every_portal_keyring_and_emoji_package(self):
        script = (ROOT / "scripts/install.sh").read_text()
        fedora = re.search(r"packages=\(\[quickshell\](.*?)\)", script, re.S).group(1)
        emoji = re.search(r"\[([^\]]*noto-color-emoji-fonts)\]", fedora).group(1)
        packages = (*PACKAGES, emoji)
        for package in packages:
            with self.subTest(package=package):
                self.assertIn(f"[{package}]={package}", fedora)
        optionals = script.split("collect_optionals() {", 1)[1].split("show_optionals()", 1)[0]
        for package in packages:
            self.assertIn(package, optionals)
        required = re.search(r"required=\(([^)]*)\)", script).group(1).split()
        self.assertTrue(set(packages).isdisjoint(required))

    def test_sway_portal_preferences(self):
        config = configparser.ConfigParser()
        config.optionxform = str
        config.read(ROOT / "config/sway-portals.conf")
        self.assertEqual(dict(config["preferred"]), {
            "default": "wlr;gtk",
            "org.freedesktop.impl.portal.Settings": "gtk",
            "org.freedesktop.impl.portal.FileChooser": "gtk",
            "org.freedesktop.impl.portal.Secret": "gnome-keyring",
        })

    def test_sway_exports_activation_environment_without_starting_extra_daemon(self):
        lines = (ROOT / "config/sway-base.conf").read_text().splitlines()
        self.assertIn(
            "exec dbus-update-activation-environment --systemd "
            "WAYLAND_DISPLAY SWAYSOCK XDG_CURRENT_DESKTOP=sway DISPLAY", lines,
        )
        self.assertFalse(any(line.startswith("exec") and "gnome-keyring-daemon" in line
                             for line in lines))
