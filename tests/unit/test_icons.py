import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from tests.unit import profile_env  # noqa: E402,F401 - throwaway profile

ROOT = Path(__file__).resolve().parents[2]
SOURCE = (ROOT / "shell/core/Icons.qml").read_text(encoding="utf-8")


def table(name):
    body = re.search(rf"property var {name}: \(\{{(.*?)\}}\)", SOURCE, re.S)[1]
    return dict(re.findall(r'"([\w-]+)": "([^"]+)"', body))


class IconTests(unittest.TestCase):
    def test_tables_cover_every_reference_and_have_unique_glyphs(self):
        unicode = table("unicode")
        nerd = table("nerd")
        self.assertEqual(unicode.keys(), nerd.keys())
        self.assertTrue(all(unicode.values()))
        self.assertTrue(all(nerd.values()))
        for name, icons in (("unicode", unicode), ("nerd", nerd)):
            with self.subTest(icon_set=name):
                glyphs = [json.loads(f'"{raw}"') for raw in icons.values()]
                self.assertEqual(len({glyph.removesuffix("\ufe0e") for glyph in glyphs}), len(icons))
                self.assertTrue({"appearance", "timezone", "energy"} <= icons.keys())
        for key in ("appearance", "timezone", "energy"):
            self.assertTrue(json.loads(f'"{unicode[key]}"').endswith("\ufe0e"), key)
        declared = set(re.findall(r"\bproperty\s+\w+\s+(\w+)\s*:", SOURCE))
        declared.update(re.findall(r"\bfunction\s+(\w+)\s*\(", SOURCE))
        for path in (ROOT / "shell").rglob("*"):
            if path.suffix not in {".qml", ".js"}:
                continue
            text = path.read_text(encoding="utf-8")
            with self.subTest(path=path):
                self.assertFalse(set(re.findall(r"\bIcons\.(\w+)", text)) - declared)
                self.assertFalse(set(re.findall(r'Icons.glyph\("([\w-]+)"\)', text)) - unicode.keys())
                # State selectors return ids, not duplicated glyph literals.
                ids = re.findall(r'"((?:audio|wifi|battery|network)-[\w-]+)"', text)
                self.assertFalse(set(ids) - unicode.keys())

    def test_security_card_icons_exist_with_their_own_text_glyphs(self):
        unicode = table("unicode")
        nerd = table("nerd")
        for key in ("shield", "port", "copy"):
            with self.subTest(icon=key):
                self.assertIn(key, unicode)
                self.assertIn(key, nerd)
                self.assertTrue(json.loads('"' + unicode[key] + '"').endswith("\ufe0e"))
                # No other icon of either table shares the glyph.
                for icons in (unicode, nerd):
                    owners = [name for name, raw in icons.items()
                              if json.loads('"' + raw + '"').removesuffix("\ufe0e")
                              == json.loads('"' + icons[key] + '"').removesuffix("\ufe0e")]
                    self.assertEqual(owners, [key])
        # Nerd Fonts v3: Material Design shield (plane 15) and Font Awesome port and copy.
        self.assertEqual(json.loads('"' + nerd["shield"] + '"'), "\U000F0498")
        self.assertEqual(json.loads('"' + nerd["port"] + '"'), "\uF0E8")
        self.assertEqual(json.loads('"' + nerd["copy"] + '"'), "\uF0C5")
        card = (ROOT / "shell/core/CommandConfirmationCard.qml").read_text(encoding="utf-8")
        self.assertIn('Icons.glyph("copy")', card)

    def test_icon_font_flows_from_config_through_theme_into_icons(self):
        shell = (ROOT / "shell/shell.qml").read_text(encoding="utf-8")
        theme = (ROOT / "shell/core/Theme.qml").read_text(encoding="utf-8")
        self.assertIn("property string iconFont", theme)
        self.assertIn("Theme.configuredIconFont = candidate.bar.iconFont", shell)
        self.assertIn("configuredIconFont || livePalette.iconFont || palette.iconFont", theme)
        self.assertRegex(SOURCE, r"nerdFont: findNerdFont\(Theme\.iconFont, families\)")
        self.assertIn("Theme.iconSet", SOURCE)

    @unittest.skipUnless(shutil.which("node"), "node requerido")
    def test_use_nerd_and_icon_font_expressions_in_qml(self):
        use_nerd = re.search(r"readonly property bool useNerd: (.*)", SOURCE)[1]
        icon_font = re.search(r"readonly property string iconFont: (.*?)\n\n", SOURCE, re.S)[1]
        script = f"""
            const input = JSON.parse(require('fs').readFileSync(0, 'utf8'));
            const out = input.map(([iconSet, nerdFont, families]) => {{
                const Theme = {{iconSet}};
                const useNerd = {use_nerd};
                return [useNerd, {icon_font}];
            }});
            console.log(JSON.stringify(out));
        """
        cases = [
            # iconSet, detected Nerd family, installed families -> useNerd, icon font
            ("auto", "Symbols Nerd Font Mono", ["DejaVu Sans"], True, "Symbols Nerd Font Mono"),
            ("nerd", "Symbols Nerd Font Mono", ["DejaVu Sans"], True, "Symbols Nerd Font Mono"),
            ("unicode", "Symbols Nerd Font Mono", ["DejaVu Sans"], False, "DejaVu Sans"),
            ("auto", "Cascadia Mono NF", ["Noto Sans Symbols 2"], True, "Cascadia Mono NF"),
            ("unicode", "Cascadia Mono NF", ["Noto Sans Symbols 2"], False, "Noto Sans Symbols 2"),
            # No Nerd family: both auto and nerd degrade to Unicode.
            ("auto", "", ["DejaVu Sans", "Noto Sans Symbols 2"], False, "DejaVu Sans"),
            ("auto", "", ["DejaVu Sans"], False, "DejaVu Sans"),
            ("nerd", "", ["Noto Sans Symbols 2"], False, "Noto Sans Symbols 2"),
            ("auto", "", ["Symbola"], False, "Symbola"),
            ("auto", "", ["Liberation Mono", "Liberation Sans"], False, "sans-serif"),
        ]
        result = subprocess.run(  # noqa: S603 - resolved node, fixed local evaluator
            [shutil.which("node"), "-e", script], text=True, capture_output=True, check=True,
            input=json.dumps([case[:3] for case in cases]), timeout=60,
        )
        self.assertEqual(json.loads(result.stdout), [[case[3], case[4]] for case in cases])

    @unittest.skipUnless(shutil.which("node"), "node requerido")
    def test_font_fallback_and_battery_thresholds(self):
        functions = SOURCE[SOURCE.index("    function findNerdFont"):SOURCE.rfind("}")]
        functions = re.sub(r": (?:string|var|real|bool)", "", functions)
        cases = [
            ["", [], ""], ["DejaVu Sans", ["DejaVu Sans"], ""],
            ["missing", ["CaskaydiaMono NF"], "CaskaydiaMono NF"],
            ["", ["CaskaydiaMono NFM"], "CaskaydiaMono NFM"],
            ["", ["Cascadia Mono NF"], "Cascadia Mono NF"],
            ["", ["Cascadia Mono NF ExtraLight", "Cascadia Mono NF", "Cascadia Mono NF SemiBold"], "Cascadia Mono NF"],
            ["Cascadia Mono NF", ["Cascadia Mono NF", "Symbols Nerd Font Mono"], "Cascadia Mono NF"],
            ["", ["Symbols Nerd Font Mono"], "Symbols Nerd Font Mono"],
            # A requested plain font still falls back to an installed Nerd Font.
            ["", ["Symbols Nerd Font Mono", "Liberation Mono"], "Symbols Nerd Font Mono"],
            ["", ["Liberation Mono", "DejaVu Sans"], ""],
            ["Liberation Mono", ["Liberation Mono"], ""],
            ["Liberation Mono", ["Liberation Mono", "Symbols Nerd Font Mono"], "Symbols Nerd Font Mono"],
            ["Liberation Mono", ["Symbols Nerd Font Mono"], "Symbols Nerd Font Mono"],
            # Strict family pattern: "Nerd Font" words, or " NF"/" NFM"/" NFP" optionally
            # followed by style words ("NF Semibold").
            ["", ["Nerd Font"], "Nerd Font"],
            ["", ["Hack NFP"], "Hack NFP"],
            ["", ["NF"], ""], ["", ["Inferno Fonts"], ""], ["", ["Nerdy Fonts"], ""],
            ["", ["Hack NF Light"], "Hack NF Light"],
            ["", ["CaskaydiaMono NF Semibold"], "CaskaydiaMono NF Semibold"],
            ["", ["Hack NFM Light Italic"], "Hack NFM Light Italic"],
            ["CaskaydiaMono NF Semibold", ["CaskaydiaMono NF Semibold", "Hack NF"], "CaskaydiaMono NF Semibold"],
            ["", ["Hack NF 2"], ""], ["", ["Hack NF-Light"], ""],
            ["", ["Some NFX"], ""], ["", ["nerd font"], ""],
            # "Nerd Font" families are searched first, whatever the install order.
            ["", ["Hack NF Semibold", "Some Nerd Font"], "Some Nerd Font"],
            ["", ["Fantasque Sans Mono", "Hack NFM"], "Hack NFM"],
            ["Nerd Fontastic", ["Nerd Fontastic", "DejaVu Sans"], ""],
            ["JetBrainsMono Nerd Font", ["DejaVu Sans", "JetBrainsMono Nerd Font", "Liberation Mono"], "JetBrainsMono Nerd Font"],
            ["", ["Noto Sans", "CaskaydiaMono NF", "JetBrainsMono Nerd Font"], "JetBrainsMono Nerd Font"],
            ["DejaVu Sans", ["DejaVu Sans", "CaskaydiaMono NF"], "CaskaydiaMono NF"],
            ["CaskaydiaMono NF", ["Liberation Mono", "CaskaydiaMono NF"], "CaskaydiaMono NF"],
        ]
        script = functions + """
            const input = JSON.parse(require('fs').readFileSync(0, 'utf8'));
            let useNerd;
            const unicode = input.unicode, nerd = input.nerd;
            for (const [preferred, installed, expected] of input.cases) {
                if (findNerdFont(preferred, installed) !== expected) throw Error('font');
                useNerd = findNerdFont(preferred, installed) !== '';
                for (const id of Object.keys(unicode)) {
                    const actual = glyph(id);
                    if (!actual || (!useNerd && actual !== unicode[id])) throw Error(id);
                }
            }
            // Return state names to exercise every boundary independently of font choice.
            glyph = name => name;
            console.log(JSON.stringify([0,10,11,30,31,60,61,90,91,100].map(
                percent => [batteryIcon(percent, false), batteryIcon(percent, true)])));
        """
        result = subprocess.run(  # noqa: S603 - resolved node, fixed local evaluator
            [shutil.which("node"), "-e", script], text=True, capture_output=True,
            input=json.dumps({"cases": cases, "unicode": table("unicode"), "nerd": table("nerd")}), timeout=60,
            check=True,
        )
        levels = ["empty", "empty", "low", "low", "medium", "medium", "high", "high", "full", "full"]
        self.assertEqual(json.loads(result.stdout), [
            ["battery" if level == "full" else "battery-" + level, "battery-charging"] for level in levels
        ])

    @unittest.skipUnless(shutil.which("node"), "node requerido")
    def test_battery_icon_status_variants_and_profile_glyphs(self):
        unicode = table("unicode")
        nerd = table("nerd")
        for key in ("profile-power-saver", "profile-balanced", "profile-performance"):
            self.assertIn(key, unicode)
            self.assertIn(key, nerd)
        functions = SOURCE[SOURCE.index("    function findNerdFont"):SOURCE.rfind("}")]
        functions = re.sub(r": (?:string|var|real|bool)", "", functions)
        script = functions + """
            glyph = name => name;
            const out = {
                charging: batteryIcon(12, false, "Charging"),
                notCharging: batteryIcon(80, false, "Not charging"),
                full: batteryIcon(100, false, "Full"),
                dischargingLow: batteryIcon(12, false, "Discharging"),
                dischargingFull: batteryIcon(95, false, "Discharging"),
                unknownMid: batteryIcon(50, false, "Unknown")
            };
            console.log(JSON.stringify(out));
        """
        result = subprocess.run(  # noqa: S603 - resolved node, fixed local evaluator
            [shutil.which("node"), "-e", script], text=True, capture_output=True, check=True, timeout=60,
        )
        self.assertEqual(json.loads(result.stdout), {
            "charging": "battery-charging",
            "notCharging": "battery-charging",
            "full": "battery-charging",
            "dischargingLow": "battery-low",
            "dischargingFull": "battery",
            "unknownMid": "battery-medium",
        })

    def test_nerd_glyphs_use_nerd_fonts_v3_codepoints(self):
        # Font Awesome 4 and Material Design survive in v3; the old Material range
        # (U+F500-FD46) and other leftovers of v2 do not.
        allowed = (range(0xF000, 0xF2E1), range(0xF0001, 0xF1AF1))
        for key, raw in table("nerd").items():
            for char in json.loads('"' + raw + '"'):
                with self.subTest(icon=key, codepoint=hex(ord(char))):
                    # Plain Unicode shared with the fallback table needs no Nerd font.
                    self.assertTrue(ord(char) < 0x2800 or any(ord(char) in span for span in allowed))

    def test_every_startmenu_tool_has_its_own_glyph(self):
        panel = (ROOT / "shell/modules/startmenu/Panel.qml").read_text(encoding="utf-8")
        tools = set(re.findall(r'\["[\w-]+", "(tool-[\w-]+)"', panel))
        self.assertIn("tool-krita", tools)
        for name in ("unicode", "nerd"):
            with self.subTest(icon_set=name):
                glyphs = table(name)
                wanted = tools | {"windows-vm"}
                self.assertFalse(wanted - glyphs.keys())
                self.assertEqual(len({glyphs[tool] for tool in wanted}), len(wanted))
        # Krita draws: a paint brush, not the eyedropper next to it in the font.
        self.assertEqual(table("nerd")["tool-krita"], r"\uF1FC")

    @unittest.skipUnless(shutil.which("fc-list") and shutil.which("fc-query"), "fontconfig requerido")
    def test_startmenu_glyphs_exist_in_an_installed_nerd_font(self):
        faces = subprocess.run(  # noqa: S603 - resolved fc-list, fixed format
            [shutil.which("fc-list"), "-f", "%{family}\t%{file}\n"],
            text=True, capture_output=True, check=True, timeout=60,
        ).stdout.splitlines()
        entries = [(face.split("\t", 1)[0].split(","), face.split("\t", 1)[1]) for face in faces if "\t" in face]
        patterns = (r"\bNerd Font\b", r"^.+ NF[MP]?$", r"^.+ NF[MP]?( [A-Za-z]+)*$")
        path = next(
            (file_path for pattern in patterns for names, file_path in entries
             if any(re.search(pattern, name) for name in names)),
            None,
        )
        if path is None:
            self.skipTest("Nerd Font no instalada")
        ranges = subprocess.run(  # noqa: S603 - resolved fc-query, local fontconfig path
            [shutil.which("fc-query"), "-f", "%{charset}\n", path],
            text=True, capture_output=True, check=True, timeout=60,
        ).stdout.split()
        endpoints = [tuple(int(part, 16) for part in bounds.split("-")) for bounds in ranges]
        nerd = table("nerd")
        for key in ("download", "trash", "package", "web", "flatpak", "chat", "aur", "shell-update",
                    "tools", "appearance", "timezone", "energy", "palette", "windows-vm",
                    "shield", "port", "copy",
                    *sorted(name for name in nerd if name.startswith("tool-"))):
            codepoint = ord(json.loads('"' + nerd[key] + '"'))
            with self.subTest(icon=key, codepoint=hex(codepoint)):
                self.assertTrue(any(bounds[0] <= codepoint <= bounds[-1] for bounds in endpoints))

    @unittest.skipUnless(shutil.which("fc-list") and shutil.which("fc-match"), "fontconfig requerido")
    def test_unicode_fallback_is_covered_by_the_installed_font_chain(self):
        faces = subprocess.run(  # noqa: S603 - resolved fc-list, fixed format
            [shutil.which("fc-list"), "-f", "%{family}\n"],
            text=True, capture_output=True, check=True, timeout=60,
        ).stdout.splitlines()
        families = {family for face in faces for family in face.split(",")}
        if families.isdisjoint({"Noto Sans Symbols 2", "Symbola"}):
            self.skipTest("la cadena de respaldo requiere Noto Sans Symbols 2 o Symbola")

        checked = False
        for family in ("DejaVu Sans", "Noto Sans Symbols 2"):
            if family not in families:
                continue
            checked = True
            # Qt uses Fontconfig to find the next font when the chosen symbol face
            # lacks an icon, for example a pictograph provided by an emoji font.
            ranges = subprocess.run(  # noqa: S603 - resolved fc-match, fixed family names
                [shutil.which("fc-match"), "--sort", "-f", "%{charset}\n", family],
                text=True, capture_output=True, check=True, timeout=60,
            ).stdout.split()
            charset = set()
            for bounds in ranges:
                first, _, last = bounds.partition("-")
                charset.update(range(int(first, 16), int(last or first, 16) + 1))
            for key, raw in table("unicode").items():
                for char in json.loads('"' + raw + '"'):
                    if char.isascii() or char == "\ufe0e":
                        continue  # short text uses Qt's Latin font; VS15 is not a glyph
                    with self.subTest(family=family, icon=key, codepoint=hex(ord(char))):
                        self.assertTrue(ord(char) in charset)
        if not checked:
            self.skipTest("ni DejaVu Sans ni Noto Sans Symbols 2 instaladas")
