import json
from pathlib import Path
import re
import shutil
import subprocess
import unittest


ROOT = Path(__file__).resolve().parents[2]
SOURCE = (ROOT / "shell/core/Icons.qml").read_text(encoding="utf-8")


def table(name):
    body = re.search(rf"property var {name}: \(\{{(.*?)\}}\)", SOURCE, re.S)[1]
    return dict(re.findall(r'"([\w-]+)": "([^"]+)"', body))


class IconTests(unittest.TestCase):
    def test_tables_cover_every_reference_and_have_no_duplicate_unicode(self):
        unicode = table("unicode")
        nerd = table("nerd")
        self.assertEqual(unicode.keys(), nerd.keys())
        self.assertTrue(all(unicode.values()))
        self.assertTrue(all(nerd.values()))
        self.assertEqual(len(set(unicode.values())), len(unicode))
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

    def test_icon_font_flows_from_config_through_theme_into_icons(self):
        shell = (ROOT / "shell/shell.qml").read_text(encoding="utf-8")
        theme = (ROOT / "shell/core/Theme.qml").read_text(encoding="utf-8")
        self.assertIn("property string iconFont", theme)
        self.assertRegex(shell, r'Theme\.iconFont = candidate\.bar\.iconFont !== ""\s*'
                                r'\? candidate\.bar\.iconFont\s*:\s*\(typeof candidate\.theme\.iconFont === "string"'
                                r' \? candidate\.theme\.iconFont : ""\)')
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
            # No Nerd family: both auto and nerd degrade to Unicode.
            ("auto", "", ["DejaVu Sans", "Noto Sans Symbols 2"], False, "DejaVu Sans"),
            ("nerd", "", ["Noto Sans Symbols 2"], False, "Noto Sans Symbols 2"),
            ("auto", "", ["omarchy", "Liberation Sans"], False, "sans-serif"),
        ]
        result = subprocess.run(  # noqa: S603 - resolved node, fixed local evaluator
            [shutil.which("node"), "-e", script], text=True, capture_output=True, check=True,
            input=json.dumps([case[:3] for case in cases]),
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
            ["", ["Symbols Nerd Font Mono"], "Symbols Nerd Font Mono"],
            # omarchy is not a Nerd family: never selected, not even when requested.
            ["", ["Symbols Nerd Font Mono", "omarchy"], "Symbols Nerd Font Mono"],
            ["", ["omarchy", "DejaVu Sans"], ""],
            ["omarchy", ["omarchy"], ""],
            ["omarchy", ["omarchy", "Symbols Nerd Font Mono"], "Symbols Nerd Font Mono"],
            ["omarchy", ["Symbols Nerd Font Mono"], "Symbols Nerd Font Mono"],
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
            ["JetBrainsMono Nerd Font", ["DejaVu Sans", "JetBrainsMono Nerd Font", "omarchy"], "JetBrainsMono Nerd Font"],
            ["", ["Noto Sans", "CaskaydiaMono NF", "JetBrainsMono Nerd Font"], "JetBrainsMono Nerd Font"],
            ["DejaVu Sans", ["DejaVu Sans", "CaskaydiaMono NF"], "CaskaydiaMono NF"],
            ["CaskaydiaMono NF", ["omarchy", "CaskaydiaMono NF"], "CaskaydiaMono NF"],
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
            input=json.dumps({"cases": cases, "unicode": table("unicode"), "nerd": table("nerd")}),
            check=True,
        )
        levels = ["empty", "empty", "low", "low", "medium", "medium", "high", "high", "full", "full"]
        self.assertEqual(json.loads(result.stdout), [
            ["battery" if level == "full" else "battery-" + level, "battery-charging"] for level in levels
        ])

    def test_nerd_glyphs_use_nerd_fonts_v3_codepoints(self):
        # Font Awesome 4 and Material Design survive in v3; the old Material range
        # (U+F500-FD46) and other leftovers of v2 do not.
        allowed = (range(0xF000, 0xF2E1), range(0xF0001, 0xF1AF1))
        for key, raw in table("nerd").items():
            for char in json.loads('"' + raw + '"'):
                with self.subTest(icon=key, codepoint=hex(ord(char))):
                    # Plain Unicode shared with the fallback table needs no Nerd font.
                    self.assertTrue(ord(char) < 0x2800 or any(ord(char) in span for span in allowed))

    @unittest.skipUnless(shutil.which("fc-list") and shutil.which("fc-query"), "fontconfig requerido")
    def test_unicode_fallback_is_covered_by_the_installed_symbol_fonts(self):
        checked = False
        for family in ("DejaVu Sans", "Noto Sans Symbols 2"):
            faces = subprocess.run(  # noqa: S603 - resolved fc-list, fixed family names
                [shutil.which("fc-list"), "-f", "%{file}\n", family],
                text=True, capture_output=True, check=True,
            ).stdout.splitlines()
            if not faces:
                continue
            checked = True
            charset = set()
            for face in faces:
                ranges = subprocess.run(  # noqa: S603 - resolved fc-query, fontconfig file
                    [shutil.which("fc-query"), "-f", "%{charset}\n", face],
                    text=True, capture_output=True, check=True,
                ).stdout.split()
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
