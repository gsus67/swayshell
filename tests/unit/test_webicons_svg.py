"""The SVG allowlist of the web icons: each element, attribute and limit, at its edge."""

from html import escape
from itertools import chain, product
import math
from pathlib import Path
import re
import runpy
import string
import sys
import unittest
from unittest.mock import patch


sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from tests.unit import profile_env  # noqa: E402,F401 - throwaway profile
ROOT = Path(__file__).resolve().parents[2]
MODULE = ROOT / "shell/modules/startmenu"


XLINK = 'xmlns:xlink="http://www.w3.org/1999/xlink"'


def make_svg(body):
    return f'<svg xmlns="http://www.w3.org/2000/svg" {XLINK} viewBox="0 0 32 32">{body}</svg>'.encode("utf-8")


HEX_DIGITS = frozenset(string.hexdigits)
LETTERS = frozenset(string.ascii_letters)
# The forms the generated values are compared with, written here and never read from the validator.
COLOUR_FUNCTIONS = ("rgb", "rgba", "hsl", "hsla")
# The only spaces of XML and CSS.
SPACES = " \t\r\n"
ARGUMENT_CHARACTERS = frozenset("0123456789.,%" + SPACES)
NUMBER_FORM = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]+)?|\.[0-9]+)(?:[eE][+-]?[0-9]{1,2})?")
ALIGNMENTS = frozenset(f"x{x}Y{y}{meet}" for x, y, meet in product(
    ("Min", "Mid", "Max"), ("Min", "Mid", "Max"), ("", " meet")))
UNITS = ("px", "pt", "pc", "mm", "cm", "in", "%")
LENGTH_FORM = re.compile(rf"({NUMBER_FORM.pattern})({'|'.join(UNITS)})?")
PIXELS = {None: 1, "px": 1, "pt": 4 / 3, "pc": 16, "mm": 96 / 25.4, "cm": 96 / 2.54, "in": 96, "%": 4096 / 100}
ARITIES = {"matrix": (6,), "translate": (1, 2), "scale": (1, 2), "rotate": (1, 3)}
# Outside ASCII, what a Unicode "\w" takes: letters, some that fold to ASCII ones, and digits of
# several kinds. Only an id, and a reference to it, may hold them.
NON_ASCII_WORD = "\u00e9\u0131\u017f\u00aa\u00b2\u0661\u0663\u212a\uff11"
NON_ASCII_SPACES = "\u0085\u00a0\u2003\u2028\u3000"
ID_CHARACTERS = frozenset(string.ascii_letters + string.digits + "_.:-" + NON_ASCII_WORD)
# Printable ASCII, the spaces of XML, other spaces and the characters outside ASCII.
SUBSTITUTES = (*map(chr, range(32, 127)), *"\t\n\r", *NON_ASCII_SPACES, *NON_ASCII_WORD)
TRANSFORM_SEEDS = (
    "matrix(1 0 0 1 0 0)", "matrix(1,0,0,1,0,0)", "translate(1)", "translate (1, 2)", "scale(2)",
    "scale(2 1)", "rotate(1)", "rotate(1 1 1)", "scale(1),rotate(1)", " scale(1) , translate(1) ")
PATH_SEGMENTS = {
    "M": "M1 1", "m": "m1 1", "Z": "Z", "z": "z", "L": "L1 1", "l": "l1 1", "H": "H1", "h": "h1",
    "V": "V1", "v": "v1", "C": "C1 1 2 2 3 3", "c": "c1 1 2 2 3 3", "S": "S1 1 2 2",
    "s": "s1 1 2 2", "Q": "Q1 1 2 2", "q": "q1 1 2 2", "T": "T1 1", "t": "t1 1",
    "A": "A1 1 0 0 1 2 2", "a": "a1 1 0 0 1 2 2",
}
# A number of path data: its exponent has two digits at most and is not cut out of a longer one.
PATH_NUMBER = re.compile(NUMBER_FORM.pattern + "(?![0-9])")
PATH_CHARACTERS = frozenset("".join(PATH_SEGMENTS) + SPACES + ",")


def one_edit(value):
    """Each character deleted or repeated, and each substitute put in its place or at each place."""
    for at in range(len(value)):
        yield value[:at] + value[at + 1:]
        yield value[:at] + value[at] + value[at:]
        for character in SUBSTITUTES:
            yield value[:at] + character + value[at + 1:]
    for at in range(len(value) + 1):
        for character in SUBSTITUTES:
            yield value[:at] + character + value[at:]


def edited(seeds):
    """The seeds and everything one edit away from them, each once."""
    return dict.fromkeys(chain(seeds, *map(one_edit, seeds)))


def reference(value):
    """An attribute text for the value: a literal tab or line break is read as a space, a reference is kept."""
    return "".join(f"&#{ord(c)};" if ord(c) < 32 or ord(c) == 127 else escape(c) for c in value)


def numbers_apart(value):
    """The numbers of a list apart by spaces or one comma, or None."""
    parts = [re.findall(r"[^ \t\r\n]+", part) for part in value.split(",")]
    tokens = [token for part in parts for token in part]
    return tokens if all(parts) and all(map(NUMBER_FORM.fullmatch, tokens)) else None


def is_colour(value):
    if value.startswith("#"):
        return 3 <= len(value) - 1 <= 8 and set(value[1:]) <= HEX_DIGITS
    if value and set(value) <= LETTERS:
        return True
    name, opened, rest = value.partition("(")
    return (name in COLOUR_FUNCTIONS and bool(opened) and len(rest) > 1 and rest.endswith(")")
            and set(rest[:-1]) <= ARGUMENT_CHARACTERS)


def is_transform_list(value):
    rest = value.strip(SPACES)
    while rest:
        name, opened, rest = rest.partition("(")
        arguments, closed, rest = rest.partition(")")
        name = name.rstrip(SPACES)
        numbers = numbers_apart(arguments)
        if not (opened and closed and name in ARITIES and numbers and len(numbers) in ARITIES[name]):
            return False
        rest = rest.lstrip(SPACES)
        if rest.startswith(","):
            rest = rest[1:].lstrip(SPACES)
            if not rest:
                return False
    return True


def is_view_box(value):
    numbers = numbers_apart(value)
    return (bool(numbers) and len(numbers) == 4 and all(abs(float(number)) <= 100_000 for number in numbers)
            and all(1 <= float(side) <= 4096 for side in numbers[2:]))


def length_in(value, low, high, units=(None, *UNITS)):
    """Whether the value is a length in one of the units, with its pixels between low and high."""
    match = LENGTH_FORM.fullmatch(value)
    return bool(match) and match[2] in units and low <= float(match[1]) * PIXELS[match[2]] <= high


def is_path_data(value):
    return (set(PATH_NUMBER.sub("", value)) <= PATH_CHARACTERS
            and all(abs(float(number)) <= 4096 for number in PATH_NUMBER.findall(value)))


class WebIconsSvgTests(unittest.TestCase):
    def setUp(self):
        with patch.object(sys, "path", [str(MODULE), *sys.path]):
            self.webicons = runpy.run_path(str(MODULE / "webicons.py"))

    def assert_svg(self, expected, cases):
        for name, body in cases.items():
            with self.subTest(expected=expected, case=name):
                self.assertIs(self.webicons["_valid_svg"](make_svg(body)), expected, body[:200])

    def assert_documents(self, expected, documents):
        for document in documents:
            with self.subTest(expected=expected, document=document[:200]):
                self.assertIs(self.webicons["_valid_svg"](document), expected)

    def assert_values(self, body, values, valid):
        """Each value, put in the body or whole document, passes exactly when it is valid."""
        wrap = str.encode if body.startswith("<svg") else make_svg
        wrong = [value for value in values
                 if self.webicons["_valid_svg"](wrap(body.format(reference(value)))) is not valid(value)]
        self.assertEqual(wrong[:20], [], f"{len(wrong)} wrong in {body}")

    def assert_edits(self, body, seeds, valid):
        """Each seed and each of its edits passes exactly when it is one of the valid forms."""
        self.assertEqual([seed for seed in seeds if not valid(seed)], [])
        self.assert_values(body, edited(seeds), valid)

    def test_only_the_listed_elements_are_allowed(self):
        accepted = {
            "g": '<g><path d="M0 0h1"/></g>',
            "path": '<path d="M0 0L1 1z"/>',
            "rect": '<rect width="2" height="2"/>',
            "circle": '<circle r="1"/>',
            "ellipse": '<ellipse rx="2" ry="1"/>',
            "line": '<line x2="1" y2="1"/>',
            "polyline": '<polyline points="0,0 1,1"/>',
            "polygon": '<polygon points="0,0 1,0 1,1"/>',
            "defs": "<defs/>",
            "linearGradient": '<linearGradient><stop offset="0"/></linearGradient>',
            "radialGradient": "<radialGradient/>",
            "clipPath": "<clipPath><rect/></clipPath>",
            "title": "<title>t</title>",
            "desc": "<desc>d</desc>",
        }
        self.assertEqual(set(accepted) | {"svg", "stop"}, self.webicons["SVG_ELEMENTS"])
        self.assert_svg(True, accepted)
        self.assert_svg(False, {name: f"<{name}/>" for name in (
            "use", "pattern", "mask", "filter", "feGaussianBlur", "image", "style", "foreignObject", "switch",
            "text", "tspan", "textPath", "animate", "animateTransform", "animateMotion", "set", "script", "a",
            "marker", "symbol", "metadata", "font", "solidColor", "iframe", "svg", "svg:path",
            "sodipodi:namedview",
        )})
        self.assert_documents(False, (
            b"<html><svg/></html>",
            b'<g viewBox="0 0 1 1"/>',
            b'<s:svg xmlns:s="http://www.w3.org/2000/svg" viewBox="0 0 1 1"/>',
        ))

    def test_only_the_listed_attributes_are_allowed(self):
        accepted = {
            "rect": '<rect x="1" y="1" width="2" height="2" rx="1" ry="1"/>',
            "ellipse": '<ellipse cx="1" cy="1" rx="2" ry="1"/>',
            "circle": '<circle cx="1" cy="1" r="1"/>',
            "line": '<line x1="0" y1="0" x2="1" y2="1"/>',
            "hex colour": '<path fill="#12345678" stroke="#fff" color="red"/>',
            "colour words": '<path fill="currentColor" stroke="none"/>',
            "colour functions": '<path fill="rgb(1, 2, 3)" stroke="hsla(1,2%,3%,.5)"/>',
            "opacity": '<path opacity="0.5" fill-opacity="50%" stroke-opacity="1"/>',
            "stroke": '<path stroke-width="1px" stroke-miterlimit="4" stroke-linecap="round"/>',
            "rules": '<path stroke-linejoin="bevel" fill-rule="evenodd" clip-rule="nonzero"/>',
            "hyphenated word": '<path stroke-linejoin="miter-clip"/>',
            "none": '<path stroke-dasharray="none" clip-path="none"/>',
            "path data": '<path d="M0 0a.5.5 0 011 1C1e1-2 3 4 5 6Z"/>',
            "signed path data": '<path d="M+1 +2"/>',
            "transform": '<g transform="translate(1 2) rotate(45, 1, 1) scale(2) matrix(1 0 0 1 0 0)"/>',
            "linear gradient": '<linearGradient id="a" gradientUnits="userSpaceOnUse" spreadMethod="reflect"/>',
            "radial gradient": '<radialGradient fx="0" fy="0" gradientTransform="matrix(1,0,0,1,0,0)"/>',
            "stop": '<linearGradient><stop offset="50%" stop-color="#000" stop-opacity="0"/></linearGradient>',
            "clip path": '<clipPath clipPathUnits="userSpaceOnUse" transform="scale(2)"/>',
        }
        root = (' xmlns="http://www.w3.org/2000/svg" xmlns:svg="http://www.w3.org/2000/svg"'
                ' xmlns:xlink="http://www.w3.org/1999/xlink" version="1.1" viewBox="0 0 8 8"'
                ' width="16px" height="16px" preserveAspectRatio="xMidYMid meet"')
        used = set(re.findall(r' ([\w:-]+)="', root + "".join(accepted.values())))
        listed = self.webicons["SVG_LENGTHS"] | self.webicons["SVG_COLORS"] | self.webicons["SVG_KEYWORDS"]
        self.assertEqual(listed - used, set())
        self.assert_svg(True, accepted)
        self.assert_documents(True, (f"<svg{root}/>".encode(),))
        self.assert_documents(False, (f"<svg{root.replace('1.1', version)}/>".encode() for version in ("1 x", "")))
        self.assert_svg(True, {
            "one argument each": '<g transform="translate(1) rotate(45) scale(1)"/>',
            "two arguments": '<g transform="scale(1 2) translate(1 2)"/>',
            "space before the arguments": '<g transform="translate (1)"/>',
            "spaces before the arguments": '<g transform="translate &#9;&#10;(1)"/>',
            "capital exponent": '<path d="M1E1 0" x="1E1"/>',
            "signed exponent": '<path d="M1e+1 0" x="1e+1"/>',
            "zero in a colour": '<path fill="rgb(0,2,3)"/>',
            "zero in the version": '<g version="1.0"/>',
        })
        self.assertEqual(set(PATH_SEGMENTS), self.webicons["SVG_PATH_COMMANDS"])
        self.assert_svg(True, {name: f'<path d="M0 0{segment}"/>' for name, segment in PATH_SEGMENTS.items()})
        self.assert_svg(False, {attribute: f"<path {attribute}/>" for attribute in (
            'class="a"', 'onload="x()"', 'ev:onload="x()"', 'filter="url(#f)"', 'filter="none"',
            'mask="url(#m)"', 'mask="inherit"', 'marker-end="url(#m)"', 'cursor="url(#c)"', 'href="#a"',
            'xlink:href="#a"', 'xml:base="https://h/"', 'xml:id="a"', 'data-name="a"', 'viewBox="0 0 1 1"',
            'xmlns="http://www.w3.org/1999/xhtml"', 'xmlns:i="urn:i"', 'opacity="x"', 'opacity="inherit"',
            'fill="url(/a.png)"', 'fill="url(data:image/png;base64,AA==)"', 'fill="url(&#104;ttps://h/a)"',
            'fill="url(#a) red"','fill="var(--a)"', r'fill="u\72l(x)"',
            'fill-rule="url(#a)"', 'stroke-dasharray="1 1"', 'd="M0 0 url(x)"', 'points="x"',
            'd="M0;0"', 'd="R0 0"', 'fill-rule="a b c d"',
            'transform="skewX(1)"', 'transform="scale()"', 'transform="scale(1 2 3)"',
            'transform="rotate(1 2)"', 'transform="scale(1) x"',
            # Units and function names are matched with their case.
            'x="1PX"', 'transform="SCALE(1)"',
            # Each value must match as a whole, not only its beginning.
            'x="1 url(http://h)"', 'fill="red url(http://h)"', 'fill-rule="evenodd url(x)"',
            'fill="#12"', 'fill="#123456789"', 'clip-path="inherit"',
            # Only hex digits, only the colour functions and only numbers inside them.
            'fill="#ggg"', 'fill="#GGG"', 'fill="url(1)"', 'color="var(1)"', 'fill="rgb(url(http://h/a)"',
            # Only ASCII digits and spaces: each reader may take the others differently.
            'x="\u0661"', 'd="M\u0661 0"', 'points="\u0661 0"', 'transform="translate(\u0661)"',
            'fill="rgb(1,\u00a02,3)"', 'transform="translate\u00a0(1)"', 'transform="scale(1)\u00a0"',
            # Nothing empty, no function without numbers or with a longer name, and no word to spare.
            'fill=""', 'fill="rgb()"', 'fill="rgbaa(1,2,3)"', 'fill-rule=""', 'fill-rule="evenodd "',
            'preserveAspectRatio="xMidYMid meet meet"',
            # A keyword is a single word.
            'fill-rule="evenodd evenodd"', 'stroke-linecap="round x"',
            # A keyword holds only ASCII letters and hyphens.
            'fill-rule="nonzero2"', 'stroke-linejoin="miter_clip"', 'stroke-linecap="round\u00e9"',
            # No space around a number, and nothing between its digits.
            'opacity=" 1"', 'stroke-width="1_5"', 'style="stroke-width:1&#10;"',
            'style="stroke:#fff "', 'style="stroke:rgb(1,2,3) "',
            # A tab or a line break is a space only where a space may be.
            'fill="red&#9;"', 'fill-rule="evenodd&#10;"', 'preserveAspectRatio="xMidYMid&#9;meet"',
        )})
        self.assert_svg(False, {
            "version with a line break": '<g version="1.1&#13;"/>',
            "href with a line break": '<linearGradient id="g"/><linearGradient href="#g&#10;"/>',
            "url with a tab": '<linearGradient id="g"/><path fill="url(#g)&#9;"/>',
        })
        clip = '<clipPath id="c"/>'
        gradient = '<linearGradient id="g"/>'
        self.assert_svg(False, {
            "paint in capitals": gradient + '<path fill="URL(#g)"/>',
            "href and more": gradient + '<linearGradient href="#g x"/>',
            "clip path and more": clip + '<g clip-path="url(#c) url(http://h)"/>',
            "paint and more": gradient + '<path fill="url(#g) url(http://h/)"/>',
            "filter with a gradient": gradient + '<path filter="url(#g)"/>',
            "gradient transform": '<linearGradient gradientTransform="url(http://h)"/>',
        })
        self.assert_documents(False, ('<svg viewBox="0 0 8 \u0661"/>'.encode("utf-8"),))

    def test_no_value_pattern_takes_another_character(self):
        # Every ASCII character, controls included, is put at each place: exactly the listed ones pass.
        ascii_characters = [chr(code) for code in range(128)]
        letters, digits = string.ascii_letters, string.digits
        foreign = NON_ASCII_WORD + NON_ASCII_SPACES
        spaces = " \t\r\n"
        separators = spaces + ","
        gradient = '<linearGradient id="g"/>'

        def everywhere(value):
            return dict.fromkeys((value[:at] + "{}" + value[at:] for at in range(len(value) + 1)), "")

        def arguments(name):
            places = (name + "({}1,2,3)", name + "(1{}2,3)", name + "(1,2,3{})")
            return dict.fromkeys(places, digits + ".,%" + spaces)

        transforms = {
            "{}translate(1)": spaces, "trans{}late(1)": "", "translate{}(1)": spaces,
            "translate({}1)": spaces + digits + "+-.", "translate(1{})": spaces + digits,
            "translate(1{}2)": separators + digits + ".eE", "translate(1){}": spaces,
            "translate(1){}translate(1)": separators,
            # A second character beside a separator or after the second function.
            "translate(1),{}translate(1)": spaces, "translate(1){},translate(1)": spaces,
            "translate(1) {}translate(1)": separators, "translate(1){} translate(1)": separators,
            "translate(1),translate(1){}": spaces, "translate(1)translate(1){}": spaces,
            "{}translate(1)translate(1)": spaces,
            "translate(1 {}1)": separators + digits + "+-.", "translate(1{} 1)": separators + digits,
            "translate(1, {}1)": spaces + digits + "+-.", "translate(1 ,{}1)": spaces + digits + "+-.",
        }
        # Each letter of each function name: none added, none replaced, none in another case.
        for name, args in (("matrix", "(1 0 0 1 0 0)"), ("translate", "(1)"), ("scale", "(1)"), ("rotate", "(1)")):
            for at in range(len(name) + 1):
                transforms[name[:at] + "{}" + name[at:] + args] = spaces if at in (0, len(name)) else ""
            for at, letter in enumerate(name):
                transforms[name[:at] + "{}" + name[at + 1:] + args] = letter
        # Nothing but its parentheses opens and closes the arguments of each function.
        for name, args in (("matrix", "1 0 0 1 0 0"), ("translate", "1"), ("scale", "1"), ("rotate", "1")):
            transforms[name + "{}" + args + ")"] = "("
            transforms[name + "(" + args + "{}"] = ")"
        # name: a body or a whole document, the places where a character is put with those allowed
        # there, and the non-ASCII characters tried.
        table = {
            "colour word": ('<path fill="{}"/>', dict.fromkeys(("{}red", "con{}fill", "red{}"), letters),
                            foreign),
            "hex colour": ('<path fill="{}"/>', dict.fromkeys(("#{}ff", "#f{}f", "#ff{}"), string.hexdigits),
                           foreign),
            "around a hex colour": ('<path fill="{}"/>', {
                "{}#fff": "", "#fff{}": string.hexdigits, "{}123": "#",
            }, foreign),
            "rgb": ('<path fill="{}"/>', {
                **arguments("rgb"), "{}rgb(1,2,3)": "", "rgb(1,2,3){}": "", "rgb{}(1,2,3)": "a",
                "{}gb(1,2,3)": "r", "r{}b(1,2,3)": "g", "rg{}(1,2,3)": "b", "rgb{}1,2,3)": "(",
                "rgb(1,2,3{}": ")",
            }, foreign),
            "hsla": ('<path fill="{}"/>', {
                **arguments("hsla"), "{}hsla(1,2,3)": "", "hsla(1,2,3){}": "", "hsl{}(1,2,3)": "a",
                "{}sla(1,2,3)": "h", "h{}la(1,2,3)": "s", "hs{}a(1,2,3)": "l",
            }, foreign),
            "colour word in style": ('<path style="stroke:{}"/>', {
                "{}red": letters + spaces, "re{}d": letters, "red{}": letters + ";",
            }, foreign),
            "hex colour in style": ('<path style="stroke:{}"/>', {
                "{}#fff": spaces, "#f{}f": string.hexdigits, "#fff{}": string.hexdigits + ";",
            }, foreign),
            "rgb in style": ('<path style="stroke:{}"/>', {
                **arguments("rgb"), "{}rgb(1,2,3)": spaces, "rgb(1,2,3){}": ";",
            }, foreign),
            "keyword": ('<path fill-rule="{}"/>', dict.fromkeys(("{}ab", "a{}b", "ab{}"), letters + "-"),
                        foreign),
            # An id may hold letters and digits of any language.
            "id": ('<g id="{}"/>',
                   dict.fromkeys(("{}a", "a{}b", "a{}"), letters + digits + "_.:-" + NON_ASCII_WORD),
                   foreign),
            "version": ('<g version="{}"/>', dict.fromkeys(("{}1.1", "1{}1", "1.{}"), digits + "."), foreign),
            "aspect": ('<g preserveAspectRatio="{}"/>', everywhere("xMidYMid"), foreign),
            "aspect with meet": ('<g preserveAspectRatio="{}"/>',
                                 {**everywhere("xMidYMid meet"), "xMidYMid{}meet": " "}, foreign),
            "aspect min max": ('<g preserveAspectRatio="{}"/>', everywhere("xMinYMax"), foreign),
            "aspect max min": ('<g preserveAspectRatio="{}"/>', everywhere("xMaxYMin"), foreign),
            "aspect min max with meet": ('<g preserveAspectRatio="{}"/>',
                                         {**everywhere("xMinYMax meet"), "xMinYMax{}meet": " "}, foreign),
            "aspect max min with meet": ('<g preserveAspectRatio="{}"/>',
                                         {**everywhere("xMaxYMin meet"), "xMaxYMin{}meet": " "}, foreign),
            "url": (gradient + '<path fill="{}"/>', {
                **everywhere("url(#g)"), "{}rl(#g)": "u", "u{}l(#g)": "r", "ur{}(#g)": "l",
                "url{}#g)": "(", "url({}g)": "#", "url(#g{}": ")",
            }, foreign),
            "href": (gradient + '<linearGradient href="{}"/>', dict.fromkeys(("{}#g", "#{}g", "#g{}"), ""),
                     foreign),
            "in place of the hash": (gradient + '<linearGradient href="{}"/>', {"{}g": "#"}, foreign),
            "transform": ('<g transform="{}"/>', transforms, foreign),
            "gradient transform": ('<linearGradient gradientTransform="{}"/>', transforms, foreign),
            "number list": ('<svg viewBox="{}"/>', {
                "{}0 0 24 24": spaces + digits + "+-.", "0{}0 24 24": separators,
                "0{},0 24 24": spaces + digits, "0,{}0 24 24": spaces + digits + "+-.",
                "0 0 24 24{}": spaces + digits,
                # Two characters where one separator may be.
                "0 {}0 24 24": separators + digits + "+-.", "0{} 0 24 24": separators + digits,
                "0, {}0 24 24": spaces + digits + "+-.", "0 ,{}0 24 24": spaces + digits + "+-.",
                "0{} ,0 24 24": spaces + digits, "0 {},0 24 24": spaces,
            }, foreign),
            "number": ('<path opacity="{}"/>', {
                "{}1": digits + "+-.", "1{}1": digits + ".eE", "1{}": digits + "%",
                # After the point and in the exponent; a zero keeps any exponent within the limits.
                "1.{}5": digits, ".{}5": digits, "1.5{}": digits + "%", ".5{}": digits + "%",
                "1.5{}4": digits + "eE", "0e{}1": digits + "+-", "0e+{}1": digits, "0e-{}1": digits,
                "0e1{}": digits + "%", "0E-1{}": digits + "%",
            }, foreign),
            "stroke width": ('<path stroke-width="{}"/>', {
                "{}1": digits + "+.", "1{}1": digits + ".eE", "1{}": digits + "%",
            }, foreign),
            "stroke width in style": ('<path style="stroke-width:{}"/>', {
                "{}1": digits + "+." + spaces, "1{}1": digits + ".eE", "1{}": digits + "%;",
            }, foreign),
            "size without a viewBox": ('<svg width="{}" height="8"/>', {
                "{}8": digits + "+", "8{}8": digits + ".", "8{}": digits,
            }, foreign),
            "path data": ('<path d="M{}"/>', {
                "1{}2": separators + digits + ".+-eE" + "".join(self.webicons["SVG_PATH_COMMANDS"]),
            }, foreign),
        }
        for name, (body, places, others) in table.items():
            accepted, rejected = {}, {}
            for template, allowed in places.items():
                for character in [*ascii_characters, *others]:
                    value = template.format(character)
                    cases = accepted if character in allowed else rejected
                    cases[f"{name} {value!r}"] = body.format(reference(value))
            for expected, cases in ((True, accepted), (False, rejected)):
                if body.startswith("<svg"):
                    self.assert_documents(expected, [case.encode("utf-8") for case in cases.values()])
                else:
                    self.assert_svg(expected, cases)

    def test_every_form_of_a_number_is_read(self):
        signs = ("", "+", "-")
        mantissas = ("0", "7", "10", "98", "1.5", "12.34", ".5", ".06789")
        exponents = ("", "e1", "E1", "e+1", "E-1", "e-12", "E+01", "e00")
        numbers = ["".join(parts) for parts in product(signs, mantissas, exponents)]
        self.assert_svg(True, {f"{body} {number}": body.format(number) for number in numbers for body in (
            '<path x="{}"/>', '<path d="M{} 0"/>', '<g transform="translate({})"/>')})
        broken = ("", ".", "+", "-", "e1", ".e1", "1e", "1e+", "1E-", "++1", "--1", "+-1", "-+1", "1..5",
                  "1.5.", "..5", "1.5.5", "1ee1", "1e1.5", "1e100", "1,5", "0x1", "inf", "nan", "Infinity")
        underscored = ("1_0", "0.5_5", ".5_5", "1_0.5", "1e1_0", "1e-1_0")
        # A space beside the number of an attribute; lists and path data do take it.
        spaced = (".5 ", "1.5 ", " .5", " 1.5", "1e1 ", "1.5e-1 ")
        attributes = ("x", "opacity", "stroke-width", "stroke-miterlimit")
        self.assert_svg(False, {f"{name} {number!r}": f'<path {name}="{number}"/>'
                                for name in attributes for number in broken + underscored + spaced})
        self.assert_svg(False, {f"{body} {number}": body.format(number) for number in underscored for body in (
            '<path d="M{} 0"/>', '<polygon points="{} 0"/>', '<g transform="scale({})"/>',
            '<linearGradient gradientTransform="scale({})"/>', '<path style="stroke-width:{}"/>')})
        self.assert_svg(False, {number: f'<path style="stroke-width:{number}"/>' for number in spaced
                                if number.endswith(" ")})
        self.assert_documents(False, [f'<svg width="{number}" height="8"/>'.encode()
                                      for number in broken + underscored + spaced])

    def test_no_unit_but_the_listed_ones(self):
        units = {"px", "pt", "pc", "mm", "cm", "in"}
        pairs = ["".join(pair) for pair in product(string.ascii_letters, repeat=2)]
        self.assert_svg(True, {unit: f'<path x="1{unit}"/>' for unit in sorted(units)})
        self.assert_svg(False, {unit: f'<path x="1{unit}"/>' for unit in pairs if unit not in units})
        others = ("em", "ex", "rem", "vw", "vh", "vmin", "vmax", "ch", "lh", "q", "Q", " px", "px ",
                  " %", "% ", "p x")
        self.assert_svg(False, {f"{body} {unit!r}": body.format(unit) for unit in others for body in (
            '<path x="1{}"/>', '<path stroke-width="1{}"/>', '<path opacity="1{}"/>')})
        self.assert_svg(False, {unit: f'<path style="stroke-width:1{unit}"/>'
                                for unit in ("em", "ex", "rem", "vw", "PX", "Px")})
        self.assert_documents(False, [f'<svg viewBox="0 0 8 8" {side}="1{unit}"/>'.encode()
                                      for side in ("width", "height") for unit in ("em", "ex", "rem", "vw")])

    def test_a_size_without_a_viewbox_takes_every_number_and_only_pixels(self):
        def documents(value):
            return (f'<svg width="{value}" height="8"/>'.encode(), f'<svg width="8" height="{value}"/>'.encode())

        for value in ("8", "+8", "8.5", "8.25", ".8e1", "8E0", "80e-1", "0.8E+01"):
            self.assert_documents(True, documents(value) + documents(value + "px"))
        for unit in ("pt", "pc", "mm", "cm", "in", "%", "PX", "Px", "pX", "pxpx", "em", "ex", "rem", "vw"):
            self.assert_documents(False, documents("8" + unit))

    def test_every_colour_form_and_no_other(self):
        def paints(values, attribute):
            return {f"{attribute} {value!r}": f'<path {attribute}="{value}"/>' for value in values}

        hexadecimal = ["#" + digits[:length] for digits in ("01234567", "89abcdef", "89ABCDEF", "aB0cD9eF")
                       for length in range(3, 9)]
        functions = [f"{name}({body})" for name in ("rgb", "rgba", "hsl", "hsla")
                     for body in ("1", ".", "%", "0123456789", "1,&#9;2%,&#10;.5,&#13; 3")]
        accepted = hexadecimal + functions + ["a", "Z", "red", "RED", "currentColor"]
        refused = ("#", "#1", "#12", "#123456789", "#1234567890", "##fff", "#fff#fff", " #fff", "#fff ",
                   "#fff;", " red", "red ", "red;", "rgb (1,2,3)", " rgb(1,2,3)", "rgb(1,2,3) ",
                   "rgb(1,2,3);", "rgb(1,2,3", "rgb1,2,3)", "rgb((1,2,3))", "rgb(1,2,3))", "rgb(1)rgb(1)",
                   "rgb()", "rgbaa(1)", "hsll(1)", "RGB(1,2,3)", "Rgb(1,2,3)", "rgbA(1,2,3)", "RGBA(1,2,3)",
                   "HSL(1,2,3)", "hsL(1,2,3)", "HSLA(1,2,3)", "hwb(1,2%,3%)", "lab(1,2,3)", "lch(1,2,3)",
                   "oklab(1,2,3)", "oklch(1,2,3)", "color(1,2,3)", "var(1)", "cmyk(1,2,3)",
                   # No function name, part of one or one written twice.
                   "( )", "(1,2,3)", "a(1,2,3)", "rgbrgb(1,2,3)")
        for attribute in ("fill", "stroke", "color", "stop-color"):
            self.assert_svg(True, paints(accepted, attribute))
            self.assert_svg(False, paints(refused, attribute))

    def test_every_keyword_version_and_long_number(self):
        keywords = self.webicons["SVG_KEYWORDS"] - {"preserveAspectRatio"}
        self.assert_svg(True, {f"{name} {value}": f'<g {name}="{value}"/>' for name in keywords
                               for value in ("a", "Z", "-", "aB-cD", "-a-")})
        self.assert_svg(True, {value: f'<g version="{value}"/>'
                               for value in ("1", "0", ".", "..", "1.1", "0123456789", "1.2.3")})
        self.assert_svg(False, {value: f'<g version="{value}"/>'
                                for value in ("", "v1", "1,1", "-1", "+1", "1e1", " 1", "1 ")})
        # Letters outside ASCII that fold to ASCII ones when case is ignored.
        self.assert_svg(False, {f"{name} {value!r}": f'<g {name}="{value}"/>' for name in keywords
                                for value in ("a\u017fb", "\u212a-b", "a\u0131b", "a\u0130b")})
        # Every digit counts towards the longest run, and another character ends it.
        runs = {digit: "0" * 16 + digit + "0" * 15 for digit in string.digits}
        self.assert_svg(True, {digit: f'<path x="0.{run}"/>' for digit, run in runs.items()})
        self.assert_svg(False, {digit: f'<path x="0.{run}0"/>' for digit, run in runs.items()})
        self.assert_svg(True, {"two runs": f'<path x="{"0" * 32}.{"0" * 32}"/>'})
        self.assert_svg(False, {"far longer": f'<path x="{"0" * 64}"/>'})

    def test_every_reference_takes_every_character_of_an_id(self):
        names = ("g", "Z", "7", "_", ".", ":", "-", "\u00c9t\u00e9", *NON_ASCII_WORD, "aZ_0.:-\u00e9")
        for name in names:
            gradient = f'<linearGradient id="{name}"/>'
            self.assert_svg(True, {
                f"href {name}": gradient + f'<linearGradient href="#{name}"/>',
                f"xlink {name}": gradient + f'<linearGradient xlink:href="#{name}"/>',
                f"fill {name}": gradient + f'<path fill="url(#{name})"/>',
                f"stroke {name}": gradient + f'<path stroke="url(#{name})"/>',
                f"clip {name}": f'<clipPath id="{name}"/><g clip-path="url(#{name})"/>',
            })
        gradient = '<linearGradient id="g"/>'
        for value in ("url(g)", "url#g)", "url(#g", "url(##g)", "url()", "url(#)", "url (#g)", "url( #g)",
                      "url(#g )", "URL(#g)", "Url(#g)", "uRl(#g)", "urL(#g)", "u;rl(#g)", "url(#g);",
                      "url(#g)url(#g)"):
            self.assert_svg(False, {
                f"fill {value}": gradient + f'<path fill="{value}"/>',
                f"stroke {value}": gradient + f'<path stroke="{value}"/>',
                f"clip {value}": f'<clipPath id="g"/><g clip-path="{value}"/>',
            })
        self.assert_svg(False, {value: gradient + f'<linearGradient href="{value}"/>'
                                for value in ("", "#", "g", "##g", " #g", "#g ", "#g;", "#g#g")})

    def test_every_alignment_is_exact(self):
        sides = ("Min", "Mid", "Max")
        aligned = [f"x{x}Y{y}{meet}" for x, y, meet in product(sides, sides, ("", " meet"))]
        self.assert_svg(True, {value: f'<g preserveAspectRatio="{value}"/>' for value in aligned})
        other_case = {value[:at] + value[at].swapcase() + value[at + 1:]
                      for value in aligned for at in range(len(value)) if value[at].isalpha()}
        refused = sorted(other_case) + [wrong for value in aligned for wrong in (
            value + ";", value + " ", " " + value, value + " meet meet", value + "  meet")]
        # A side left out or written twice.
        refused += ["", "xYMin", "xYMid", "xYMax", "xMinY", "xMidY", "xMaxY", "xMidMidYMid", "xMidYMidMin"]
        self.assert_svg(False, {value: f'<g preserveAspectRatio="{value}"/>' for value in refused})

    def test_every_transform_and_list_form_is_exact(self):
        def cases(transforms):
            return {f"{attribute} {value!r}": f'<{tag} {attribute}="{value}"/>' for value in transforms
                    for tag, attribute in (("g", "transform"), ("linearGradient", "gradientTransform"))}

        arities = self.webicons["SVG_TRANSFORMS"]
        self.assertEqual(set(arities), {"matrix", "translate", "scale", "rotate"})

        def call(name, count):
            return f"{name}({' '.join('1' * count)})"

        spaces = "&#9;&#10;&#13;  "
        self.assert_svg(True, cases(
            [call(name, count) for name, counts in arities.items() for count in counts]
            + [f"{name}{spaces}({spaces}{' '.join('1' * counts[0])}{spaces})" for name, counts in arities.items()]
            + [spaces, f"{spaces}scale(1){spaces},{spaces}rotate(1){spaces}translate(1),"
                       f"matrix(1 0 0 1 0 0){spaces}", f"scale(1{spaces},{spaces}1)",
               f"scale({spaces}1{spaces}1{spaces})"]))
        self.assert_svg(False, cases(
            [call(name, count) for name, counts in arities.items() for count in range(8) if count not in counts]
            + [call(wrong, counts[0]) for name, counts in arities.items()
               for wrong in (name.upper(), name.capitalize(), name[:-1] + name[-1].upper(), name + "X",
                             name + "3d")]
            + ["skewX(1)", "skewY(1)", "scale((1))", "scale((1)", "scale(1))", "scale(1", "scale 1)",
               "scale[1]", "scale", "(1)", "translatescale(1)"]))

    def test_a_decimal_or_an_exponent_may_be_followed_by_any_command_sign_point_space_or_unit(self):
        spaces = (" ", "&#9;", "&#10;", "&#13;")
        # A zero keeps any exponent within the limits, and the others are small enough for them.
        numbers = ("0", "1", "0.1", "1.5", ".5", "0e1", "0E1", "0e+12", "0E-12", "1e2", "1.5e-1")
        followers = (*PATH_SEGMENTS.values(), "+2", "-2", ".2", ".5", "+.5", "-.5",
                     *(gap + value for gap in (",", *spaces) for value in ("1 1", ".5", "+.5", "-.5")))
        cases = {}
        for number in numbers:
            for follower in followers:
                cases[f"{number} {follower} in a path"] = f'<path d="M{number}{follower}"/>'
                cases[f"{number} {follower} in points"] = f'<polygon points="{number}{follower}"/>'
            for gap in (",", *spaces):
                for value in ("1", ".5", "-.5"):
                    body = f'<g transform="translate({number}{gap}{value})"/>'
                    cases[f"{number} {gap}{value} in a transform"] = body
            for space in spaces:
                cases[f"{number} {space} ending a transform"] = f'<g transform="translate({number}{space})"/>'
            for unit in UNITS:
                cases[f"{number}{unit}"] = f'<path x="{number}{unit}"/>'
        self.assert_svg(True, cases)

    def test_no_edit_of_a_colour_passes_unless_it_is_a_colour(self):
        seeds = ("rgb(1,2,3)", "rgba(1,2,3,.5)", "hsl(1,2%,3%)", "hsla(1,2%,3%,.5)", "#fff", "#12aB",
                 "#abcde", "#abcdef", "#abcdef1", "#abcdef12", "red", "none", "currentColor")
        for attribute in ("fill", "stroke", "color", "stop-color"):
            self.assert_edits(f'<path {attribute}="{{}}"/>', seeds, is_colour)
        # In a style, spaces before the value and one ";" after it belong to the declaration.
        self.assert_edits('<path style="stroke:{}"/>', seeds,
                          lambda value: is_colour(value.lstrip(SPACES).removesuffix(";")))

    def test_no_edit_of_an_alignment_passes_unless_it_is_an_alignment(self):
        self.assertEqual(len(ALIGNMENTS), 18)
        self.assert_edits('<g preserveAspectRatio="{}"/>', sorted(ALIGNMENTS), ALIGNMENTS.__contains__)

    def test_no_edit_of_a_reference_passes(self):
        gradient = '<linearGradient id="g"/>'
        for body, seed in ((gradient + '<path fill="{}"/>', "url(#g)"),
                           (gradient + '<path stroke="{}"/>', "url(#g)"),
                           ('<clipPath id="g"/><g clip-path="{}"/>', "url(#g)"),
                           (gradient + '<linearGradient href="{}"/>', "#g"),
                           (gradient + '<linearGradient xlink:href="{}"/>', "#g")):
            self.assert_edits(body, (seed,), seed.__eq__)

    def test_no_edit_of_a_transform_passes_unless_it_is_a_transform_list(self):
        # On a gradient, where no limit of the total scale hides what the grammar takes.
        self.assert_edits('<linearGradient gradientTransform="{}"/>', TRANSFORM_SEEDS, is_transform_list)
        # That limit may refuse a list on a group, but nothing else passes there either.
        self.assert_values('<g transform="{}"/>', [value for value in edited(TRANSFORM_SEEDS)
                                                   if not is_transform_list(value)], lambda value: False)

    def test_no_edit_of_a_length_passes_unless_it_is_a_length(self):
        seeds = tuple("1" + unit for unit in ("", *UNITS))
        for name in ("x", "opacity"):
            self.assert_edits(f'<path {name}="{{}}"/>', seeds, lambda value: length_in(value, -100_000, 100_000))
        self.assert_edits('<path stroke-width="{}"/>', seeds, lambda value: length_in(value, 0, 100_000))
        # In a style, spaces before the value and one ";" after it belong to the declaration.
        self.assert_edits('<path style="stroke-width:{}"/>', seeds,
                          lambda value: length_in(value.lstrip(SPACES).removesuffix(";"), 0, 100_000))

    def test_no_edit_of_a_number_passes_unless_it_is_a_length(self):
        self.assert_edits('<path x="{}"/>', ("1", ".5", "1.5", "+.5e1", "-1.5E-1"),
                          lambda value: length_in(value, -100_000, 100_000))

    def test_no_edit_of_path_data_passes_unless_it_is_path_data(self):
        for body in ('<path d="{}"/>', '<polygon points="{}"/>'):
            self.assert_edits(body, ("M1 .5", "M.5-1.5e1z", "1,+2"), is_path_data)

    def test_no_edit_of_a_document_size_passes_unless_it_is_a_size(self):
        self.assert_edits('<svg width="{}" height="8"/>', ("8", "+8", "8.5px", ".5e1"),
                          lambda value: length_in(value, 1, 4096, (None, "px")))
        self.assert_edits('<svg viewBox="0 0 8 8" width="{}"/>', ("8px", "1in", "50%", ".5e1"),
                          lambda value: length_in(value, 1, 4096))

    def test_no_edit_of_a_keyword_passes_unless_it_is_a_word(self):
        def is_word(value):
            return bool(value) and set(value) <= LETTERS | {"-"}

        for name in sorted(self.webicons["SVG_KEYWORDS"] - {"preserveAspectRatio"}):
            self.assert_edits(f'<g {name}="{{}}"/>', ("evenodd", "miter-clip", "userSpaceOnUse"), is_word)

    def test_no_edit_of_a_version_passes_unless_it_is_a_version(self):
        self.assert_edits('<g version="{}"/>', ("1", "1.1"),
                          lambda value: bool(value) and set(value) <= set(string.digits + "."))

    def test_no_edit_of_an_id_passes_unless_it_is_an_id(self):
        self.assert_edits('<g id="{}"/>', ("a", "aZ_0.:-" + NON_ASCII_WORD),
                          lambda value: bool(value) and set(value) <= ID_CHARACTERS)

    def test_no_edit_of_a_view_box_passes_unless_it_is_a_view_box(self):
        self.assert_edits('<svg viewBox="{}"/>', ("0 0 8 8", "0,0,8,8", " 0 , 0 8  8 ", "-.5,.5 8.5 1.5e1"),
                          is_view_box)

    def test_an_unfinished_or_split_list_is_rejected(self):
        self.assert_svg(False, {value: f'<g transform="{value}"/>'
                                for value in ("scale(1)scale(2", "translate(+ 2)")})
        self.assert_documents(False, (b'<svg viewBox=" 0 ,+ 0 24  24 "/>',))

    def test_path_data_with_every_command_and_separator_is_read(self):
        data = ("M0,0&#9;m1 1&#10;L1 1&#13;l1 1H1h1V1v1C1 1 2 2 3 3c1 1 2 2 3 3S1 1 2 2s1 1 2 2"
                "Q1 1 2 2q1 1 2 2T1 1t1 1A1 1 0 0 1 2 2a1 1 0 0 1 2 2Zz")
        self.assertEqual(self.webicons["SVG_PATH_COMMANDS"] - set(data), set())
        self.assert_svg(True, {"all": f'<path d="{data}"/>'})

    def test_a_dropped_transform_list_never_shrinks_a_wide_stroke(self):
        def cases(transforms):
            return {value: f'<path stroke="red" stroke-width="99" transform="{value}"/>' for value in transforms}

        self.assert_svg(True, cases(("scale(.01),scale(1)", "scale(.01 ,.01)", "scale(.01) scale(1)")))
        self.assert_svg(False, cases((
            "scale(.01),;scale(1)", "scale(.01);,scale(1)", "scale(.01) ;scale(1)", "scale(.01),scale(1);",
            "scale(.01),scale(1),;", "scale(.01) scale(1),", "scale(.01 ;.01)", "scale(.01; .01)",
            "scale(.01, ;.01)", "scale(.01;.01)",
        )))

    def test_style_names_are_matched_with_their_case(self):
        self.assert_svg(False, {name: f'<path style="{name}:red"/>'
                                for name in ("FILL", "Fill", "STROKE", "Stroke", "stroKe", "COLOR", "Stop-Color")})
        self.assert_svg(False, {style: f'<g stroke="red"><path style="{style}" stroke-width="1000"/></g>'
                                for style in ("STROKE:none", "Stroke:none", "stroke:NONE", "stroke:None")})
        self.assert_svg(False, {style: f'<g stroke="red" stroke-width="1000"><path style="{style}"/></g>'
                                for style in ("STROKE-WIDTH:1", "Stroke-Width:1")})

    def test_style_sets_only_simple_properties(self):
        values = dict.fromkeys(("opacity", "fill-opacity", "stroke-opacity", "stop-opacity", "stroke-width",
                                "stroke-miterlimit"), "1")
        values.update(dict.fromkeys(("fill", "stroke", "color", "stop-color"), "red"))
        values.update({"stroke-dasharray": "none", "fill-rule": "evenodd", "clip-rule": "evenodd",
                       "stroke-linecap": "round", "stroke-linejoin": "round"})
        self.assertEqual(set(values), self.webicons["SVG_STYLE_PROPERTIES"])
        self.assert_svg(True, {name: f'<path style="{name}:{value}"/>' for name, value in values.items()})
        self.assert_svg(True, {
            "list": '<path style="fill:#fff; opacity:.5;"/>',
            "trailing space": '<path style="fill:red; "/>',
            "space after the colon": '<path style="fill: red"/>',
            "spaces around the name and before the value": '<path style=" fill : red; "/>',
            "line breaks": '<path style="&#13;&#10;&#9;fill&#10;:&#9;red;&#13;&#10;&#9;"/>',
            "empty": '<path style=""/>',
            "only spaces": '<path style=" "/>',
        })
        # A reader may drop a value that ends in a space, or what follows an empty declaration.
        self.assert_svg(False, {style: f'<path style="{style}"/>' for style in (
            "fill:red ", "fill:red ;", "fill:red ;stroke:none", "fill:red&#9;", "fill:red&#10;",
            "fill:red&#13;", ";", ";fill:red", ";;fill:red", "; ;fill:red", "fill:red;;stroke:none",
            "fill:red; ;stroke:none", "fill:red;;",
        )})
        self.assert_svg(False, {style: f'<path style="{style}"/>' for style in (
            "fill:url(#g)", "filter:url(#f)", "mask:url(#m)", "clip-path:url(#c)", "filter:none",
            "fill-rule:evenodd x",
            "stroke-dasharray:1 1", "fill", "fill:red !important","@import 'a.css'", r"fill:u\72l(x)",
            "stroke:red;stroke-width:9", "stroke-miterlimit:11", "d:path('M0 0')", "--a:1",
            "clip-path:none;x:1", "clip-path:none", "x:1",
            # One forbidden declaration spoils the whole style, wherever it is.
            "fill:red;filter:url(http://h/a)", "stroke-dasharray:1 1;fill:red",
            # Only the spaces of XML and CSS: a reader may drop a declaration that holds others.
            "fill:\u00a0red", "fill:red\u00a0", "\u00a0fill:red", "fill\u2003:red", "fill:red;\u00a0",
        )})

    def test_ids_are_unique_plain_tokens(self):
        self.assert_svg(True, {"token": '<linearGradient id="paint0_linear.1-2:a"/>'
                                        '<path fill="url(#paint0_linear.1-2:a)"/>',
                              "token in a link": '<linearGradient id="a.b:c-d"/>'
                                                 '<linearGradient href="#a.b:c-d"/>'
                                                 '<linearGradient xlink:href="#a.b:c-d"/>'})
        rejected = {"duplicate": '<g id="a"/><g id="a"/>'}
        for name, value in (("empty", ""), ("space", "a b"), ("tab", "a&#9;b"), ("newline", "a&#10;b"),
                            ("delete", "a&#x7f;"), ("no-break space", "a&#xa0;"), ("slash", "a/b")):
            rejected[name] = f'<g id="{value}"/>'
        self.assert_svg(False, rejected)

    def test_paints_and_gradients_refer_to_gradients_without_chains(self):
        base = '<linearGradient id="g"/>'
        self.assert_svg(True, {
            "fill": base + '<path fill="url(#g)"/>',
            "stroke": base + '<path stroke="url(#g)"/>',
            "forward": '<path fill="url(#g)"/>' + base,
            "href": base + '<radialGradient id="h" href="#g"/><path fill="url(#h)"/>',
            "xlink": base + '<linearGradient xlink:href="#g"/>',
            "shared": base + '<linearGradient id="a" href="#g"/><linearGradient id="b" href="#g"/>',
        })
        self.assert_svg(False, {
            "missing paint": '<path fill="url(#none)"/>',
            "group paint": '<g id="a"/><path fill="url(#a)"/>',
            "clip path paint": '<clipPath id="c"/><path fill="url(#c)"/>',
            "href on a path": base + '<path href="#g"/>',
            "href to a group": '<g id="a"/><linearGradient href="#a"/>',
            "missing href": '<linearGradient href="#none"/>',
            # Without the "#" it names another file, not the gradient of this one.
            "href without hash": base + '<linearGradient href="g"/>',
            "xlink href without hash": base + '<linearGradient xlink:href="g"/>',
            "paint in single quotes": base + """<path fill="url('#g')"/>""",
            "paint in double quotes": base + '<path fill="url(&quot;#g&quot;)"/>',
            "external href": base + '<linearGradient href="a.svg#g"/>',
            "remote href": base + '<linearGradient href="http://h/a.svg#g"/>',
            "remote xlink href": base + '<linearGradient xlink:href="http://h/a.svg#g"/>',
            "remote fill": base + '<path fill="url(http://h/a.svg#g)"/>',
            "remote stroke": base + '<path stroke="url(http://h/a.svg#g)"/>',
            "self": '<linearGradient id="a" href="#a"/>',
            "cycle": '<linearGradient id="a" href="#b"/><linearGradient id="b" href="#a"/>',
            "id after href": '<linearGradient href="#b" id="a"/><linearGradient href="#a" id="b"/>',
            "chain": base + '<linearGradient id="a" href="#g"/><linearGradient id="b" href="#a"/>',
            "chain forward": '<linearGradient id="b" href="#a"/><linearGradient id="a" href="#g"/>' + base,
            "xlink chain": base + '<linearGradient id="a" xlink:href="#g"/><linearGradient xlink:href="#a"/>',
        })

    def test_clip_paths_are_bounded_and_never_nest(self):
        clip = '<clipPath id="c"><rect width="1" height="1"/></clipPath>'
        use = '<g clip-path="url(#c)"/>'
        self.assert_svg(True, {"at the limit": clip + use * 64})
        self.assert_svg(False, {
            "one over": clip + use * 65,
            "missing": '<g clip-path="url(#none)"/>',
            "remote": clip + '<g clip-path="url(http://h/a.svg#c)"/>',
            "not a clip path": '<linearGradient id="g"/><g clip-path="url(#g)"/>',
            "inside another": clip + '<clipPath><path clip-path="url(#c)"/></clipPath>',
            "deep inside another": clip + '<clipPath><g><path clip-path="url(#c)"/></g></clipPath>',
            "on a clip path": clip + '<clipPath clip-path="url(#c)"/>',
        })

    def test_count_limits(self):
        def stops(count):
            return "<linearGradient>" + "<stop/>" * count + "</linearGradient>"

        def numbers(count):
            return "1 " * count

        self.assert_svg(True, {
            "elements": "<g/>" * 999,
            "depth": "<g>" * 31 + "</g>" * 31,
            "stops": stops(128),
            "path numbers": f'<path d="M{numbers(8000)}"/>',
            "path commands": f'<path d="{"zZ" * 4000}"/>',
        })
        self.assert_svg(False, {
            "elements": "<g/>" * 1000,
            "depth": "<g>" * 32 + "</g>" * 32,
            "huge depth": "<g>" * 30000 + "</g>" * 30000,
            "stops": stops(129),
            "stops in two gradients": stops(64) + stops(65),
            "path numbers": f'<path d="M{numbers(8001)}"/>',
            "path and points numbers": f'<path d="M{numbers(4000)}"/><polyline points="{numbers(4001)}"/>',
            "path commands": f'<path d="{"z" * 8001}"/>',
            "commands in two paths": f'<path d="{"z" * 4000}"/><path d="{"Z" * 4001}"/>',
        })
        limit = 256 * 1024
        fill = limit - len(make_svg("<desc></desc>"))
        self.assert_svg(True, {"bytes": "<desc>" + "a" * fill + "</desc>"})
        self.assert_svg(False, {"bytes": "<desc>" + "a" * (fill + 1) + "</desc>"})

    def test_geometry_limits_hold_for_every_unit(self):
        self.assert_svg(True, {value: f"<path {value}/>" for value in (
            'x="100000"', 'x="-100000"', 'x="100000px"', 'x="75000pt"', 'x="6250pc"', 'x="26458mm"',
            'x="2645cm"', 'x="1041in"', 'x="2441%"', 'x="1mm"', 'x="1cm"', 'transform="translate(100000)"',
        )})
        self.assert_svg(False, {value: f"<path {value}/>" for value in (
            'x="100001"', 'x="-100001"', 'x="100001px"', 'x="75001pt"', 'x="6251pc"', 'x="26459mm"',
            'x="2646cm"', 'x="1042in"', 'x="2442%"', 'x="1e99"', 'd="M1e40 0"', 'd="M-1e30 0"',
            'transform="translate(100001)"', 'transform="translate(-100001)"',
        )})

    def test_path_coordinates_are_bounded_by_the_view(self):
        # Arc flags written against a coordinate read as one number: a small icon still passes.
        self.assert_documents(True, (b'<svg viewBox="0 0 16 16"><path d="M0 0a8 8 0 1112 2"/></svg>',))
        for side, limit in ((1, 128), (32, 4096), (781, 99968), (782, 100000), (4096, 100000)):
            for body in ('<path d="M{} 0"/>', '<path d="M0 -{}"/>', '<polygon points="0 {}"/>',
                         '<polyline points="-{} 0"/>'):
                for expected, number in ((True, limit), (False, limit + 1)):
                    document = f'<svg viewBox="0 0 {side} 1">{body.format(number)}</svg>'
                    self.assert_documents(expected, (document.encode(),))

    def test_nested_clips_and_their_total_work_are_bounded(self):
        def clip(body, name="c"):
            return f'<clipPath id="{name}">{body}</clipPath>'

        def path(numbers, commands="M"):
            return f'<path d="{commands}{"1 " * numbers}"/>'

        def nested(depth):
            return '<g clip-path="url(#c)">' * depth + "</g>" * depth

        def use(name="c"):
            return f'<g clip-path="url(#{name})"/>'

        small = clip("<rect/>")
        self.assert_svg(True, {
            "depth": small + nested(4),
            "depth of siblings": small + nested(4) * 3,
            "no clip is no depth": small + f'<g clip-path="none">{nested(4)}</g>',
        })
        self.assert_svg(False, {
            "one deeper": small + nested(5),
            "deeper through a plain element": small + f'<g clip-path="url(#c)"><g>{nested(4)}</g></g>',
        })
        # The clipPath, its path, the command and the numbers: 4000 for each use.
        half = clip(path(3997))
        polygon = clip(f'<polygon points="{"1 " * 3999}"/>')
        self.assert_svg(True, {
            "work at the limit": half + use() * 2,
            "used before it is declared": use() * 2 + half,
            "unused": clip(path(7999)),
            "outside a clip": path(7999) + small + use() * 64,
        })
        self.assert_svg(False, {
            "one number over": clip(path(3998)) + use() * 2,
            "one command over": clip(path(3997, "Mz")) + use() * 2,
            "one element over": clip("<g/>" + path(3997)) + use() * 2,
            "one use over": half + use() * 3,
            "uses inside one another": half + nested(3),
            "two clips": half + clip(path(3998), "e") + use() + use("e"),
            "points": polygon + use() * 2,
            "inside a group": clip(f"<g>{path(3997)}</g>") + use() * 2,
            "elements alone": clip("<rect/>" * 125) + use() * 64,
        })
        # A clipPath inside another costs the outer one too: two clipPaths, the path, its command
        # and the numbers make 4000.
        self.assert_svg(True, {"nested clip path at the limit": clip(clip(path(3996), "e")) + use() * 2})
        self.assert_svg(False, {"nested clip path one over": clip(clip(path(3997), "e")) + use() * 2})

    def test_numbers_have_digits_after_the_point_and_a_short_exponent(self):
        def cases(number):
            return {f"{name} {number}": body.format(number) for name, body in {
                "length": '<path x="{}"/>',
                "width": '<g stroke-width="1000"><path stroke="red" stroke-width="{}"/></g>',
                "style": '<path style="stroke-width:{}"/>',
                "opacity": '<path opacity="{}"/>',
                "path data": '<path d="M{} 0"/>',
                "points": '<polygon points="{} 0"/>',
                "transform": '<g transform="scale({})"/>',
                "gradient transform": '<linearGradient gradientTransform="scale({})"/>',
            }.items()}

        for number in ("1.0", ".5", "1.5e-3", "1e-99", "0e99", "0E+01"):
            self.assert_svg(True, cases(number))
        # A reader may drop these, and then paint with the value it inherits.
        for number in ("1.", "0.", "1.e-3", "0e999", "0e100", "1e-999", "1E+100",
                       # A third digit, after either letter of an exponent, signed or not.
                       *(f"0{letter}{sign}{digit}00" for letter in "eE" for sign in ("", "+", "-")
                         for digit in string.digits)):
            self.assert_svg(False, cases(number))
        self.assert_documents(False, [f"<svg {attributes}/>".encode() for attributes in (
            'viewBox="0 0 4096. 4096"', 'viewBox="0e999 0 8 8"', 'width="8." height="8"',
            'viewBox="0 0 8 8" width="8."')])
        # A third digit in the exponent, also after two zeros or two ones.
        self.assert_svg(False, {"length": '<path x="1e001"/>', "path data": '<path d="12e-112"/>'})

    def test_a_negative_stroke_width_is_rejected(self):
        self.assert_svg(False, {
            "attribute": '<g stroke-width="1000"><path stroke="red" stroke-width="-1"/></g>',
            "style": '<path style="stroke-width:-1"/>',
            "nothing painted": '<path stroke-width="-1"/>',
        })

    def test_the_root_takes_no_transform(self):
        self.assert_documents(False, [
            f'<svg viewBox="0 0 8 8" transform="{transform}"/>'.encode()
            for transform in ("scale(.001)", "scale(1)")])

    def test_document_size_limits(self):
        accepted = ('viewBox="0 0 4096 4096"', 'viewBox="-5 -5 1 1"', 'width="4096" height="1"',
                    'viewBox="0 0 8 8" width="100%" height="100%"', 'viewBox="0 0 8 8" width="50%" height="50%"',
                    'width="64px" height="64px"', 'width="8" height="8px"', 'viewBox="0,0,8,8"',
                    'viewBox=" 0, 0 ,8  8 "', 'viewBox="0 0 8 8" width="42in" height="1pc"')
        rejected = ("", 'width="8"', 'height="8"', 'viewBox="0 0 4097 1"', 'viewBox="0 0 1 4097"',
                    'viewBox="0 0 0.5 1"', 'viewBox="0 0 32"', 'viewBox="0 0 8 8 8"', 'viewBox="100001 0 8 8"',
                    'width="4097" height="1"', 'width="0" height="1"', 'width="43in" height="1"',
                    'viewBox="0 0 8 8" width="101%"', 'viewBox="0 0 8 8" height="4097"',
                    'viewBox="0 0 8 8 url(x)"', 'viewBox="0 0 8 8" width="43in"',
                    # Without a viewBox, only pixels: a reader may count the rest as other units.
                    'width="100%" height="100%"', 'width="50%" height="50%"', 'width="100%" height="8"',
                    'width="8" height="100%"', 'width="8pt" height="8"', 'width="8" height="8pc"',
                    'width="8mm" height="8"', 'width="8" height="8cm"', 'width="1in" height="8"',
                    # Numbers not split by spaces or commas would leave a reader without a view.
                    'viewBox="0-0 8 8"', 'viewBox="0-0 4096 4096" width="8" height="8"',
                    'viewBox="0.0.0 8 8"',
                    # One comma at most between two numbers, and none around the list.
                    'viewBox="0;,0 24 24"', 'viewBox=",0 0 8 8"', 'viewBox="0,,0 8 8"', 'viewBox="0 0, ,8 8"',
                    'viewBox="0 0 8 8,"')
        self.assert_documents(True, [f"<svg {attributes}/>".encode() for attributes in accepted])
        self.assert_documents(False, [f"<svg {attributes}/>".encode() for attributes in rejected])

    def test_a_percentage_size_needs_a_viewbox_to_paint_a_stroke(self):
        def document(size, width):
            return f'<svg {size} stroke="red" stroke-width="{width}"/>'.encode()

        sizes = ('width="100%" height="100%"', 'width="50%" height="50%"')
        for size in sizes:
            self.assert_documents(True, (document(f'viewBox="0 0 100 100" {size}', 25),))
            self.assert_documents(False, [document(size, width) for width in (1, 25, 50, 100, 1024, "25%")])
            self.assert_documents(False, [document(f'viewBox="0 0 100 100" {size}', width)
                                          for width in (50, 100, 1024)])

    def test_the_view_is_never_cropped_or_stretched(self):
        def document(aspect, box="0 0 32 32", width=1):
            return (f'<svg viewBox="{box}" preserveAspectRatio="{aspect}" stroke="red" '
                    f'stroke-width="{width}"/>').encode()

        self.assert_documents(True, [document(aspect) for aspect in (
            "xMidYMid", "xMidYMid meet", "xMinYMax", "xMaxYMin meet")])
        self.assert_documents(False, [document(aspect) for aspect in (
            "none", "slice", "meet", "xMidYMid slice", "xMidYMid none", "xMidYMid meet slice",
            "defer xMidYMid", "XMidYMid", "xMidYMidmeet")])
        self.assert_documents(False, (document("xMidYMid slice", "0 0 4096 1", 1024),
                                      document("none", "0 0 4096 1", 1024)))

    def test_stroke_width_is_bounded_by_the_view(self):
        # The view of make_svg is 32 wide, so a painted stroke may cover 8 of it.
        gradient = '<linearGradient id="g"/>'
        self.assert_svg(True, {
            "at the limit": '<path stroke="red" stroke-width="8"/>',
            # A point of a percentage counts as one unit here, the view being under 100.
            "percentage read as units": '<path stroke="red" stroke-width="8%"/>',
            "nothing painted": '<path stroke-width="100000"/>',
            "painted none": '<path stroke="none" stroke-width="100"/>',
            "none over a paint": '<g stroke="red"><path stroke="none" stroke-width="100"/></g>',
            "inherited none": '<g stroke="none"><path stroke="inherit" stroke-width="100"/></g>',
            "paint of a sibling": '<g stroke="red"/><path stroke-width="100"/>',
            "width of a sibling": '<g stroke-width="100"/><path stroke="red"/>',
            "width replaced": '<g stroke-width="100"><path stroke="red" stroke-width="2"/></g>',
            "default width scaled": '<g stroke="red" transform="scale(8)"/>',
            "inherit over none": '<g stroke="none">'
                                 '<path stroke="none" style="stroke:inherit" stroke-width="100"/></g>',
        })
        self.assert_svg(False, {
            "one over": '<path stroke="red" stroke-width="9"/>',
            "negative": '<path stroke="red" stroke-width="-9"/>',
            "percentage": '<path stroke="red" stroke-width="9%"/>',
            "percentage barely over": '<path stroke="red" stroke-width="8.1%"/>',
            "percentage in style": '<path stroke="red" style="stroke-width:9%"/>',
            # A reader that drops this "none" paints with the inherited colour.
            "none beside another space": '<g stroke="red">'
                                         '<path style="stroke:none\u00a0" stroke-width="100000"/></g>',
            # The same for a trailing space or an empty declaration, in the paint and in the width.
            **{f"dropped paint {style!r}": f'<g stroke="red"><path style="{style}" stroke-width="1000"/></g>'
               for style in ("stroke:none ", "stroke:none&#10;", "stroke:none ;", "stroke:none ;fill:red",
                             ";stroke:none", ";;stroke:none", "; ;stroke:none")},
            **{f"dropped width {style!r}": f'<g stroke-width="1000"><path stroke="red" style="{style}"/></g>'
               for style in (";stroke-width:1", ";;stroke-width:1", "fill:red;;stroke-width:1",
                             "stroke-width:1 ")},
            "gradient paint": gradient + '<path stroke="url(#g)" stroke-width="9"/>',
            "style": '<path style="stroke:red;stroke-width:9"/>',
            "width in style": '<path stroke="red" style="stroke-width:9"/>',
            "paint in style": '<path stroke-width="9" style="stroke:red"/>',
            "inherited paint": '<g stroke="red"><path stroke-width="9"/></g>',
            "inherited width": '<g stroke-width="9"><path stroke="red"/></g>',
            "default width scaled": '<g stroke="red" transform="scale(9)"/>',
            "scaled below": '<g stroke="red" stroke-width="2"><g transform="scale(5)"/></g>',
            "scaled above": '<g transform="scale(5)"><path stroke="red" stroke-width="2"/></g>',
            "two paints": '<path style="stroke:red;stroke:none;stroke-width:9"/>',
            "paint overridden": '<path stroke="red" style="stroke:none" stroke-width="9"/>',
            "wider attribute": '<path stroke="red" stroke-width="9" style="stroke-width:1"/>',
            "wider style": '<path stroke="red" stroke-width="1" style="stroke-width:9"/>',
            "inherited paint spelt out": '<g stroke="red"><path stroke="inherit" stroke-width="9"/></g>',
            "inherit in style over none": '<g stroke="red" stroke-width="0">'
                                          '<path stroke="none" style="stroke:inherit" stroke-width="100000"/></g>',
            "inherit after none": '<g stroke="red"><path style="stroke:none;stroke:inherit" stroke-width="9"/></g>',
            "paint beside inherit": '<path stroke="inherit" style="stroke:red" stroke-width="9"/>',
            # Keywords are matched exactly: any other spelling counts as a paint.
            "none in capitals": '<g stroke="red"><path stroke="NONE" stroke-width="100000"/></g>',
            "inherit in capitals": '<g stroke="none"><path stroke="INHERIT" stroke-width="100000"/></g>',
        })

    def test_stroke_width_follows_the_size_of_the_document(self):
        def document(size, width):
            return f'<svg {size} stroke="red" stroke-width="{width}"/>'.encode()

        for size, limit in (
            ('viewBox="0 0 32 8"', 8),
            ('viewBox="0 0 8 32"', 8),
            # The origin of the viewBox is not one of its sides.
            ('viewBox="4096 0 32 32"', 8),
            ('viewBox="0 4096 32 32"', 8),
            ('width="32" height="8"', 8),
            ('width="8" height="32"', 8),
            ('viewBox="0 0 32 32" width="4096" height="4096"', 8),
            ('viewBox="0 0 4096 4096" width="8" height="8"', 1024),
        ):
            self.assert_documents(True, (document(size, limit),))
            self.assert_documents(False, (document(size, limit + 1),))
        self.assert_documents(False, (document('viewBox="0 4096 32 32"', 1024),))
        # A stroke starts one unit wide and unscaled.
        self.assert_documents(True, (b'<svg viewBox="0 0 4 4" stroke="red"/>', document('viewBox="0 0 24 24"', 6)))
        self.assert_documents(False, (b'<svg viewBox="0 0 3.99 3.99" stroke="red"/>',
                                      document('viewBox="0 0 24 24"', 6.5)))

    def test_a_percentage_stroke_counts_the_most_a_reader_may_paint(self):
        def document(side, width):
            return f'<svg viewBox="0 0 {side} {side}" stroke="red" stroke-width="{width}%"/>'.encode()

        # A point is one unit or a hundredth of the view, whichever is more.
        for side, limit in ((1, 0.25), (16, 4), (32, 8), (64, 16), (100, 25), (200, 25), (4096, 25)):
            self.assert_documents(True, (document(side, limit),))
            self.assert_documents(False, (document(side, limit + 0.1),))

    def test_miter_limit_is_bounded(self):
        self.assert_svg(True, {value: f'<path stroke-miterlimit="{value}"/>' for value in ("0", "4", "10")})
        self.assert_svg(False, {value: f'<path stroke-miterlimit="{value}"/>'
                                for value in ("10.5", "11", "-1", "100000")})

    def test_scale_limit_covers_nested_transforms(self):
        def scaled(transform, body=""):
            return f'<g transform="{transform}">{body}</g>'

        self.assert_svg(True, {
            "scale": scaled("scale(64)"),
            "nested": scaled("scale(8)", scaled("scale(8)")),
            "siblings": scaled("scale(64)") * 2,
            "shrunk then grown": scaled("scale(0.001)", scaled("scale(64)")),
            "matrix": scaled("matrix(64 0 0 64 0 0)"),
            "skewing matrix": scaled("matrix(45 45 0 0 0 0)"),
            "rotating matrix": scaled("matrix(45 45 -45 45 0 0)"),
            # Rounding takes the value under the square root just below zero.
            "rounded rotation": scaled("matrix(1.29e-8 1 -1 1.29e-8 0 0)"),
        })
        turns = {}
        for degrees in range(360):
            cos, sin = math.cos(math.radians(degrees)), math.sin(math.radians(degrees))
            turns[f"{degrees} degrees"] = scaled(f"matrix({cos!r} {sin!r} {-sin!r} {cos!r} 0 0)")
        self.assert_svg(True, turns)
        self.assert_svg(False, {
            "scale": scaled("scale(65)"),
            "report": scaled("scale(100)"),
            "negative": scaled("scale(-65)"),
            "second axis": scaled("scale(1 65)"),
            "nested": scaled("scale(8)", scaled("scale(9)")),
            "one list": scaled("scale(8) scale(9)"),
            "matrix": scaled("matrix(65 0 0 1 0 0)"),
            "matrix second axis": scaled("matrix(1 0 0 65 0 0)"),
            "sheared by b": scaled("matrix(1 10000 0 1 0 0)"),
            "sheared by c": scaled("matrix(1 0 10000 1 0 0)"),
            "barely sheared by c": scaled("matrix(1 0 100 1 0 0)"),
            "far sheared by c": scaled("matrix(1 0 4000 1 0 0)"),
            "skewing matrix by c": scaled("matrix(46 0 46 0 0 0)"),
            "sheared and stretched": scaled("matrix(1 0 90 90 0 0)"),
            "uneven axes": scaled("matrix(70 0 0 50 0 0)"),
            "one long axis": scaled("matrix(89 0 0 10 0 0)"),
            "skewing matrix": scaled("matrix(46 46 0 0 0 0)"),
            "scale then matrix": scaled("scale(64) matrix(64 0 0 64 0 0)"),
            "matrix then scale": scaled("matrix(64 0 0 64 0 0) scale(64)"),
        })

    def test_transform_numbers_are_apart_by_spaces_or_one_comma(self):
        def cases(transforms):
            return {f"{attribute} {value}": f'<{tag} {attribute}="{value}"/>' for value in transforms
                    for tag, attribute in (("g", "transform"), ("linearGradient", "gradientTransform"))}

        self.assert_svg(True, cases((
            "scale(1,2)", "scale(1 ,2)", "scale(1, 2)", "scale(1 , 2)", "scale( 1 2 )",
            "scale(&#9;1&#10;,&#13;2&#9;)", "scale(1&#9;2)", "scale(1&#10;2)", "scale(1&#13;2)",
            "scale(1  2)", "matrix(1,0,0,1,0,0)",
            # Any run of spaces, wherever one space may be.
            "  scale(1)", "scale(1),  scale(1)", "scale(1)  ", "scale(  1)", "scale(1  ,1)", "scale(1,  1)",
            "scale(1  )",
        )))
        # A reader may ignore the whole list, and then a wide stroke is painted without it.
        self.assert_svg(False, cases((
            "scale(,0.001)", "scale(0.001,,0.001)", "scale(0.001, ,0.001)", "scale(0.001,)",
            "matrix(.001,,0 0 .001 0 0)", "translate(,0) scale(.001)", "rotate(0,,0 0) scale(.001)",
            # Numbers with nothing between them.
            "translate(1-2)", "translate(.5.5)",
            # Anything else among the numbers.
            "scale(.001x)", "scale(x .001)", "scale(.001 url)", "scale(.001 url(x))", "scale(.001;)",
            "scale(.001&#160;)",
            # A repeated sign, a sign that joins two numbers and a point with no digits.
            "scale(--1)", "translate(1,--1)", "rotate(1,0-1)", "rotate(1 0-1)", "translate(10-2)",
            "translate(1,. 2)",
            # A digit is not an exponent letter or a space: the sign after it still joins two numbers.
            *(f"scale(1{digit}-2)" for digit in string.digits),
            "scale(5-12)",
            # Nor is it a space at the start of a list or after a comma.
            *(f"scale({digit}-3)" for digit in string.digits),
            *(f"rotate(1,{digit}+3)" for digit in string.digits),
        )))

    def test_a_sign_is_not_a_separator_of_path_numbers(self):
        self.assert_svg(False, {value: f'<path d="{value}"/>' for value in ("M1-+1 0", "M1+-1 0")})

    def test_letters_and_other_digits_do_not_extend_a_number(self):
        zeros = "0" * 31
        self.assert_svg(True, {
            "letter after an exponent": '<path d="M1.5e-1a 0"/>',
            "capital exponent after a long number": f'<path d="M{zeros}1E2 0"/>',
            "capital command before a long number": f'<path d="M0Z{zeros}1 0"/>',
            # An Arabic digit is not one more of the digits around it.
            "other digit between long numbers": f'<g id="{zeros}0\u0661{zeros}0"/>',
            # Nor is a letter, of either case.
            **{f"{letter} between long numbers": f'<g id="{"0" * 16}{letter}{"0" * 16}"/>'
               for letter in string.ascii_letters},
        })

    def test_a_non_ascii_digit_after_an_ascii_one_is_rejected(self):
        # A reader drops the whole list, and so paints the full stroke: the 0.01 must not be measured.
        def wide(number):
            return f'<path stroke="red" stroke-width="64" transform="scale({number})"/>'

        self.assert_svg(True, {"measured": wide("0.01")})
        self.assert_svg(False, {
            "transform": wide("0.01\u0663"),
            "gradient transform": '<linearGradient gradientTransform="scale(1\u0663)"/>',
        })
        self.assert_documents(False, ('<svg viewBox="0 0 8 8\u0663"/>'.encode("utf-8"),))

    def test_a_length_takes_one_unit_at_most(self):
        # A reader drops such a width and paints with the wide one it inherits.
        def cases(width):
            return {f"{name} {width}": f'<g stroke-width="50000"><path stroke="red" {own}/></g>'
                    for name, own in (("attribute", f'stroke-width="{width}"'),
                                      ("style", f'style="stroke-width:{width}"'))}

        self.assert_svg(True, cases("1px"))
        for width in ("1pxpx", "1px%", "1%px", "1%%"):
            self.assert_svg(False, cases(width))

    def test_transform_functions_are_apart_by_one_comma_at_most(self):
        def cases(transforms):
            return {f"{attribute} {value!r}": f'<{tag} {attribute}="{value}"/>' for value in transforms
                    for tag, attribute in (("g", "transform"), ("linearGradient", "gradientTransform"))}

        self.assert_svg(True, cases((
            "", " ", "scale(1)scale(1)", "scale(1) scale(1)", "scale(1),scale(1)", "scale(1) , scale(1)",
            "scale(1),&#9;scale(1)&#10;&#13;,translate(0)", " scale(1) , scale(1) ",
        )))
        # A reader may ignore the whole list, and then a wide stroke is painted without it.
        self.assert_svg(False, cases((
            ",", " , ", ",scale(.001)", " ,scale(.001)", "scale(.001),", "scale(.001) , ",
            "scale(.001),,scale(1)", "scale(.001), ,scale(1)", "scale(.001),scale(1),",
            "scale(.001);scale(1)", "scale(.001) x scale(1)",
            # A longer name, or text before the list.
            "scale5(.01)", "x scale(.01)",
        )))
        # A reader may drop these, and then the wide stroke is painted without being shrunk.
        self.assert_svg(False, {
            value: f'<path stroke="red" stroke-width="99" transform="{value}"/>'
            for value in ("scale5(.01)", "x scale(.01)")
        })

    def test_no_number_is_long_enough_to_be_cut_in_two(self):
        longest, longer = "0" * 31 + "1", "0" * 32 + "1"

        def cases(digits):
            return {name: body.format(digits) for name, body in {
                "length": '<path x="{}"/>',
                "fraction": '<path x="0.{}"/>',
                "path data": '<path d="M{} 0"/>',
                "points": '<polygon points="{} 0"/>',
                "transform": '<g transform="scale({})"/>',
                "gradient transform": '<linearGradient gradientTransform="scale({})"/>',
                "style": '<path style="stroke-width:{}"/>',
            }.items()}

        self.assert_svg(True, cases(longest))
        self.assert_svg(False, cases(longer))
        self.assert_documents(True, (f'<svg viewBox="0 0 8 {longest}"/>'.encode(),))
        self.assert_documents(False, (f'<svg viewBox="0 0 8 {longer}"/>'.encode(),
                                      f'<svg width="{longer}" height="8"/>'.encode()))

    def test_only_digits_count_towards_a_long_number(self):
        # 32 digits next to each character that may stand by a number: it is not one more of them.
        digits = "00000000000000000000000000000001"
        self.assert_svg(True, {
            "plus": f'<path x="+{digits}"/>',
            "minus": f'<path x="-{digits}"/>',
            "percent": f'<path x="{digits}%"/>',
            "exponent": f'<path x="{digits}e1"/>',
            "fraction and exponent": f'<path x=".{digits}e1"/>',
            "comma": f'<g transform="translate({digits},2)"/>',
            "tab": f'<g transform="translate({digits}&#9;2)"/>',
            "line feed": f'<g transform="translate({digits}&#10;2)"/>',
            "carriage return": f'<g transform="translate({digits}&#13;2)"/>',
            "semicolon": f'<path style="stroke-width:{digits};"/>',
            "number sign": f'<linearGradient id="{digits}"/><linearGradient href="#{digits}"/>',
            "letter a": f'<g id="a{digits}"/>',
            "letter x": f'<g id="x{digits}"/>',
            "low line": f'<g id="_{digits}"/>',
            **{f"{letter!r} before": f'<g id="{letter}{digits}"/>' for letter in NON_ASCII_WORD},
            **{f"{letter!r} after": f'<g id="{digits}{letter}"/>' for letter in NON_ASCII_WORD},
            "long s in a reference": (f'<linearGradient id="{digits}\u017f"/>'
                                      f'<linearGradient href="#{digits}\u017f"/>'),
        })

    def test_every_prefix_is_declared(self):
        def document(root="", first="", link=""):
            return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 8 8" {root}>'
                    f'<linearGradient id="g" {first}/><linearGradient {link} xlink:href="#g"/></svg>').encode()

        self.assert_documents(True, (document(root=XLINK), document(link=XLINK)))
        # A declaration does not reach outside its element.
        self.assert_documents(False, (document(), document(first=XLINK)))

    def test_rejects_what_changes_how_the_document_is_read(self):
        root = b'<svg viewBox="0 0 8 8">'
        self.assert_documents(True, (
            b'\xef\xbb\xbf<?xml version="1.0" encoding="UTF-8"?>\n' + root + b"</svg>",
            b"\xef\xbb\xbf" + root + b"</svg>",
            b"\n " + root + b"</svg>",
            b'<?xml version="1.0" encoding="ISO-8859-1"?>' + root + b"</svg>",
            b'<?xml version="1.0" encoding="us-ascii"?>' + root + b"</svg>",
            b'<?xml version="1.0"?>' + root + b"</svg>",
            root + b"<!-- c --><title>A &amp; B &#169;</title></svg>",
        ))
        self.assert_documents(False, (
            b"",
            root,
            root + b'<path d="M0 0"/>',
            b"<!DOCTYPE svg>" + root + b"</svg>",
            b'<!DOCTYPE svg [<!ENTITY a "b">]>' + root + b"<title>&a;</title></svg>",
            b'<?xml-stylesheet href="o.css"?>' + root + b"</svg>",
            root + b"<?xpacket begin?></svg>",
            b'<?xml version="1.0" encoding="UTF-7"?>' + root + b"</svg>",
            # Encodings that expat reads on its own: only the declaration check refuses them.
            *(f'<?xml version="1.0" encoding="{name}"?>'.encode() + root + b"</svg>"
              for name in ("windows-1252", "koi8-r", "cp1251", "iso-8859-15", "latin-1")),
            # The declaration only opens a document, after one byte order mark at most.
            b' <?xml version="1.0"?>' + root + b"</svg>",
            b'\xef\xbb\xbf\n<?xml version="1.0"?>' + root + b"</svg>",
            b"\xef\xbb\xbf\xef\xbb\xbf" + root + b"</svg>",
            # Bytes outside the declared encoding.
            b'<?xml version="1.0" encoding="us-ascii"?>' + root + b"<title>\xc3\xa9</title></svg>",
            root + b"<desc>\xff</desc></svg>",
            # Valid in the declared encoding, but the validation reads UTF-8 and nothing else.
            b'<?xml version="1.0" encoding="ISO-8859-1"?>' + root + b"<title>\xe9</title></svg>",
            root + b"\0</svg>",
            root + b"<g></svg>",
            root + b"<title>&nbsp;</title></svg>",
            '<svg viewBox="0 0 8 8"/>'.encode("utf-16"),
            # Without a byte order mark these decode as UTF-8, and expat still reads them as UTF-16.
            '<svg viewBox="0 0 8 8"/>'.encode("utf-16-le"),
            '<svg viewBox="0 0 8 8"/>'.encode("utf-16-be"),
            # Readers do not skip other spaces before the root.
            "\u00a0".encode("utf-8") + root + b"</svg>",
        ))

    def test_nothing_beyond_the_tilde_is_taken_by_a_value_pattern(self):
        # U+007F, the controls from U+0080, spaces, digits and letters of other scripts and an astral
        # character, put at each place of a valid value and in the place of each of its characters.
        # A pattern that loses its re.ASCII flag or its explicit class (a "\d", a "\w", a "\s" or a
        # "." in its place) takes some of them. Only an id and its references may hold letters and
        # digits of any language, so there they are tried with what a Unicode "\w" does not take.
        beyond = ("\x7f", "\x80", "\x9f", "\xa0", "\xd7", "\xff", "\u0100", "\u0661", "\u2003", "\u2028",
                  "\u3000", "\uff11", "\U0001d7d8", "\U0001f600")
        not_word = ("\x7f", "\x80", "\x9f", "\xa0", "\xd7", "\u2003", "\u2028", "\u3000", "\U0001f600")
        gradient = '<linearGradient id="g"/>'

        def edits(seed, characters):
            for at in range(len(seed) + 1):
                for character in characters:
                    yield seed[:at] + character + seed[at:]
                    if at < len(seed):
                        yield seed[:at] + character + seed[at + 1:]

        table = (
            ('<path fill="{}"/>', "red", beyond),
            ('<path fill="{}"/>', "#1a2B3c", beyond),
            ('<path fill="{}"/>', "#12345678", beyond),
            ('<path fill="{}"/>', "rgb(1,2,3)", beyond),
            ('<path fill="{}"/>', "hsla(1,2%,.5,1)", beyond),
            ('<path stop-color="{}"/>', "Z", beyond),
            ('<path fill-rule="{}"/>', "evenodd", beyond),
            ('<g gradientUnits="{}"/>', "userSpaceOnUse", beyond),
            ('<g version="{}"/>', "1.1", beyond),
            ('<g preserveAspectRatio="{}"/>', "xMidYMid meet", beyond),
            ('<path opacity="{}"/>', "0.5", beyond),
            ('<path opacity="{}"/>', "-1.5E-3", beyond),
            ('<path opacity="{}"/>', "+.5e1", beyond),
            ('<path x="{}"/>', "10px", beyond),
            ('<path x="{}"/>', "5%", beyond),
            ('<path stroke-width="{}"/>', "1.5", beyond),
            ('<path stroke-miterlimit="{}"/>', "4", beyond),
            ('<path style="{}"/>', "fill:red;stroke:#fff;opacity:.5", beyond),
            ('<g transform="{}"/>', "translate(1,2) scale(2) rotate(1 2 3) matrix(1 0 0 1 0 0)", beyond),
            ('<linearGradient gradientTransform="{}"/>', "scale(2) translate(1 2)", beyond),
            ('<path d="{}"/>', "M1 2L3,4h5V6c1 1 2 2 3 3A1 1 0 0 1 2 2z", beyond),
            ('<polygon points="{}"/>', "1,2 3,4 5.5,-6", beyond),
            ('<svg viewBox="{}"/>', "0 0 24 24", beyond),
            ('<svg viewBox="0 0 8 8" width="{}" height="8"/>', "8px", beyond),
            ('<svg width="{}" height="8"/>', "8px", beyond),
            ('<svg viewBox="0 0 8 8" xmlns="{}"/>', "http://www.w3.org/2000/svg", beyond),
            ('<g id="{}"/>', "a1_.:-b", not_word),
            (gradient + '<linearGradient href="{}"/>', "#g", not_word),
            (gradient + '<path fill="{}"/>', "url(#g)", not_word),
            ('<clipPath id="g"><rect/></clipPath><g clip-path="{}"/>', "url(#g)", not_word),
        )
        for body, seed, characters in table:
            with self.subTest(body=body, seed=seed):
                self.assert_values(body, [seed], lambda value: True)
                self.assert_values(body, set(edits(seed, characters)), lambda value: False)

    def test_every_limit_holds_to_the_hundredth(self):
        def document(template, value):
            body = template.format(value)
            return body.encode() if body.startswith("<svg") else make_svg(body)

        # Where the value goes, the last one that passes and the first one that does not: one hundredth
        # over each limit, so that any wider limit (or a "<" turned into a "<=" in its place) lets it in.
        limits = (
            # The scale of all the transforms together, in each way that makes one.
            ('<g transform="scale({})"/>', "64", "64.01"),
            ('<g transform="scale({})"/>', "-64", "-64.01"),
            ('<g transform="scale(1 {})"/>', "64", "64.01"),
            ('<g transform="scale({} 1)"/>', "64", "64.01"),
            ('<g transform="matrix({0} 0 0 {0} 0 0)"/>', "64", "64.01"),
            ('<g transform="matrix(0 {0} {0} 0 0 0)"/>', "64", "64.01"),
            ('<g transform="scale(8)"><g transform="scale({})"/></g>', "8", "8.01"),
            ('<g transform="scale(8) scale({})"/>', "8", "8.01"),
            # Any number of the geometry, in every place and unit that takes one.
            ('<path x="{}"/>', "100000", "100000.01"),
            ('<path x="{}"/>', "-100000", "-100000.01"),
            ('<path x="{}px"/>', "100000", "100000.01"),
            ('<path x="{}pc"/>', "6250", "6250.01"),
            ('<path x="{}in"/>', "1041.66", "1041.67"),
            ('<path opacity="{}"/>', "100000", "100000.01"),
            ('<path opacity="{}"/>', "-100000", "-100000.01"),
            ('<path stroke-width="{}"/>', "100000", "100000.01"),
            ('<path style="stroke-width:{}"/>', "100000", "100000.01"),
            ('<path style="opacity:{}"/>', "100000", "100000.01"),
            ('<g transform="translate({})"/>', "100000", "100000.01"),
            ('<g transform="translate({})"/>', "-100000", "-100000.01"),
            ('<g transform="translate(0 {})"/>', "100000", "100000.01"),
            ('<g transform="matrix(1 0 0 1 {} 0)"/>', "100000", "100000.01"),
            ('<g transform="matrix(1 0 0 1 0 {})"/>', "-100000", "-100000.01"),
            ('<g transform="rotate(0 0 {})"/>', "100000", "100000.01"),
            ('<linearGradient gradientTransform="translate({})"/>', "100000", "100000.01"),
            ('<linearGradient gradientTransform="translate({})"/>', "-100000", "-100000.01"),
            ('<svg viewBox="{} 0 8 8"/>', "100000", "100000.01"),
            ('<svg viewBox="0 {} 8 8"/>', "-100000", "-100000.01"),
            # The sides of the viewBox and of the document, at both ends.
            ('<svg viewBox="0 0 {} 8"/>', "4096", "4096.01"),
            ('<svg viewBox="0 0 8 {}"/>', "4096", "4096.01"),
            ('<svg viewBox="0 0 {} 8"/>', "1", "0.99"),
            ('<svg viewBox="0 0 8 {}"/>', "1", "0.99"),
            ('<svg viewBox="0 0 8 8" width="{}"/>', "4096", "4096.01"),
            ('<svg viewBox="0 0 8 8" height="{}"/>', "4096", "4096.01"),
            ('<svg viewBox="0 0 8 8" width="{}"/>', "1", "0.99"),
            ('<svg viewBox="0 0 8 8" height="{}"/>', "1", "0.99"),
            ('<svg viewBox="0 0 8 8" width="{}in"/>', "42.66", "42.67"),
            ('<svg viewBox="0 0 8 8" width="{}%"/>', "100", "100.01"),
            ('<svg width="{}" height="8"/>', "4096", "4096.01"),
            ('<svg width="8" height="{}"/>', "4096", "4096.01"),
            ('<svg width="{}" height="8"/>', "1", "0.99"),
            ('<svg width="8" height="{}"/>', "1", "0.99"),
            # The miter limit, in its own units and from below.
            ('<path stroke-miterlimit="{}"/>', "10", "10.01"),
            ('<path stroke-miterlimit="{}"/>', "10", "10.001"),
            ('<path stroke-miterlimit="{}px"/>', "10", "10.01"),
            ('<path stroke-miterlimit="{}pc"/>', "0.625", "0.626"),
            ('<path stroke-miterlimit="{}%"/>', "0.24", "0.25"),
            ('<path style="stroke-miterlimit:{}"/>', "10", "10.01"),
            ('<path stroke-miterlimit="{}"/>', "0", "-0.01"),
            ('<path style="stroke-miterlimit:{}"/>', "0", "-0.01"),
            # A painted stroke may cover a quarter of the view (8 of 32), with every transform applied.
            ('<path stroke="red" stroke-width="{}"/>', "8", "8.01"),
            ('<path stroke="red" stroke-width="{}px"/>', "8", "8.01"),
            ('<path stroke="red" stroke-width="{}%"/>', "8", "8.01"),
            ('<path style="stroke:red;stroke-width:{}"/>', "8", "8.01"),
            ('<g transform="scale(2)"><path stroke="red" stroke-width="{}"/></g>', "4", "4.01"),
            ('<g stroke="red" transform="scale({})"/>', "8", "8.01"),
            ('<svg viewBox="0 0 4096 4096" stroke="red" stroke-width="{}"/>', "1024", "1024.01"),
            ('<svg viewBox="0 0 24 24" stroke="red" stroke-width="{}"/>', "6", "6.01"),
        )
        for template, last, first in limits:
            with self.subTest(template=template, last=last, first=first):
                self.assertIs(self.webicons["_valid_svg"](document(template, last)), True, "the last value")
                self.assertIs(self.webicons["_valid_svg"](document(template, first)), False, "the first over")
        # A number of d or points reaches 128 sides of the view, and never more than 100000.
        for side, limit in ((1, 128), (32, 4096), (781, 99968), (782, 100000), (4096, 100000)):
            for body in ('<path d="M{} 0"/>', '<path d="M0 -{}"/>', '<polygon points="0 {}"/>',
                         '<polyline points="-{} 0"/>'):
                with self.subTest(side=side, body=body):
                    template = f'<svg viewBox="0 0 {side} 1">{body}</svg>'
                    self.assertIs(self.webicons["_valid_svg"](document(template, limit)), True)
                    self.assertIs(self.webicons["_valid_svg"](document(template, f"{limit}.01")), False)

    def test_pattern_classes_quantifiers_and_the_exponent_lookahead_are_exact(self):
        def check(template, accepted, rejected):
            self.assert_values(template, accepted, lambda value: True)
            self.assert_values(template, rejected, lambda value: False)

        # A hex colour has three to eight digits, whatever its place; each end of each range counts, and
        # so does each character beside it ("/" and ":" around 0-9, "@" and "G" around A-F, "`" and "g"
        # around a-f), at every place of a colour.
        digits = "a1B2c3D4" * 2
        ends = ["#" + "0" * at + digit + "0" * (5 - at) for at in range(6) for digit in "09afAF"]
        beside = ["#" + "0" * at + other + "0" * (5 - at) for at in range(6) for other in "/:@G`g"]
        sizes = {length: "#" + digits[:length] for length in range(12)}
        for template in ('<path fill="{}"/>', '<path style="fill:{}"/>'):
            check(template,
                  [sizes[length] for length in range(3, 9)] + ends,
                  [sizes[length] for length in (0, 1, 2, 9, 10, 11)] + beside)
        # Letters of a colour word and of a keyword, with their neighbours in ASCII.
        for template in ('<path fill="{}"/>', '<path style="fill:{}"/>'):
            check(template, ["a", "z", "A", "Z", "red", "aZ", "zA"],
                  ["@", "[", "`", "{", "a@", "[a", "re`d", "a{", "z{", "a/", "a1", "a_", "a b"])
        check('<path fill-rule="{}"/>', ["a", "z", "A", "Z", "-", "even-odd", "-a-", "Z-a"],
              ["", "@", "[", "`", "{", "_", "0", "9", "a1", "a b", "a_", "/"])
        check('<g version="{}"/>', ["0", "9", ".", "1.2", "09"],
              ["", "/", ":", "1/", "1:", "/1", ":1", "a", "1a", "1 1"])
        check('<path fill="{}"/>', ["rgb(1)", "rgba(1)", "hsl(1)", "hsla(1)", "rgb(09.,%)", "rgb(1 2,3)"],
              ["rgb(/)", "rgb(:)", "rgb(1/)", "rgb(1:)", "rgb()", "rgb(1)x", "rgbaa(1)", "rgb(a)"])
        # Digits of a number, its sign and its point, the part after it and one or two of the exponent.
        check('<path opacity="{}"/>', ["0", "9", "09", "0.9", "9.0", ".9", "+1", "-1"],
              ["", "/", ":", "1/", "1:", "/1", ":1", ".", "1.", "a", "+", "-", "1.2.3", "--1", "+-1"])
        exponents = ["0e1", "0e12", "0E+12", "0e-12", "1e-1", "1E-99", "1e+1"]
        check('<path opacity="{}"/>', exponents,
              ["1e", "1E", "1e+", "1e-", "0e123", "0E123", "0e-123", "0e+123", "0e1.5", "1e1e1"])
        # Only a lookahead keeps a third digit of an exponent out of a path, where a number that ends
        # sooner is followed by more numbers: without it "0e123" would read as "0e12" and "3".
        for template in ('<path d="M{} 0"/>', '<polygon points="{} 0"/>'):
            check(template, ["0e1", "0e12", "0E+12", "0e-12", "0E-12"],
                  ["0e123", "0E123", "0e-123", "0E+123", "0e+123"])
        check('<g transform="scale({})"/>', ["0e1", "0e12", "0E-12"], ["0e123", "0e-123", "0E+123"])
        # Each pattern that repeats needs one character at least.
        check('<g id="{}"/>', ["a", "_", "-", ".", ":", "a1_.:-"], ["", " ", "a b"])
        gradient = '<linearGradient id="g"/>'
        check(gradient + '<linearGradient href="{}"/>', ["#g"], ["", "#", "g", "##g", "# g", "#g "])
        check(gradient + '<path fill="{}"/>', ["url(#g)"],
              ["url(#)", "url()", "url(g)", "url(#g", "url #g)", "url(#g)x", "url(#g) ", " url(#g)"])

    def test_bundled_icons_pass_validation(self):
        icons = sorted((ROOT / "shell/icons/web").glob("*.svg"))
        self.assertTrue(icons)
        for icon in icons:
            with self.subTest(icon=icon.name):
                self.assertTrue(self.webicons["_valid_svg"](icon.read_bytes()))


if __name__ == "__main__":
    unittest.main()
