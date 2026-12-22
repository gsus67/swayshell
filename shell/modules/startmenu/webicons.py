"""Fetch and cache bounded, same-origin favicons over HTTPS using system curl."""

from concurrent.futures import ThreadPoolExecutor
import hashlib
from html.parser import HTMLParser
from itertools import chain
import json
import math
import os
from pathlib import Path
import re
import stat
import struct
import subprocess
import tempfile
from urllib.parse import urljoin, urlsplit, urlunsplit
from xml.parsers import expat

from icon_colors import MAX_EDGE, PNG_SIGNATURE, classify_icon


CURL = "/usr/bin/curl"
HTML_MAX_BYTES = 512 * 1024
ICON_MAX_BYTES = 256 * 1024
CACHE_EXTENSIONS = (".png", ".ico", ".svg")
BUNDLED_DIR = Path(__file__).resolve().parents[2] / "icons" / "web"
BUNDLED_EXTENSIONS = (".svg", ".png")
BUNDLED_ID = re.compile(r"[a-z0-9][a-z0-9-]{0,63}")
MIN_RASTER_EDGE = 64
ICON_TONES = ("color", "dark", "light")
# SVG allowlist: whatever is not listed here is refused. Nothing in it can repeat or filter other
# content, so the drawing cost stays within the limits below.
SVG_GRADIENTS = frozenset(("linearGradient", "radialGradient"))
SVG_ELEMENTS = SVG_GRADIENTS | frozenset((
    "svg", "g", "defs", "stop", "clipPath", "title", "desc",
    "path", "rect", "circle", "ellipse", "line", "polyline", "polygon",
))
SVG_LENGTHS = frozenset((
    "x", "y", "width", "height", "rx", "ry", "cx", "cy", "r", "fx", "fy", "x1", "y1", "x2", "y2",
    "offset", "opacity", "fill-opacity", "stroke-opacity", "stop-opacity", "stroke-width",
    "stroke-miterlimit",
))
SVG_COLORS = frozenset(("fill", "stroke", "color", "stop-color"))
SVG_KEYWORDS = frozenset((
    "fill-rule", "clip-rule", "stroke-linecap", "stroke-linejoin", "gradientUnits",
    "spreadMethod", "clipPathUnits", "preserveAspectRatio",
))
# Properties a style attribute may set, always without url().
SVG_STYLE_PROPERTIES = SVG_COLORS | frozenset((
    "opacity", "fill-opacity", "stroke-opacity", "stop-opacity", "fill-rule", "clip-rule",
    "stroke-width", "stroke-linecap", "stroke-linejoin", "stroke-miterlimit", "stroke-dasharray",
))
SVG_NAMESPACES = {
    "xmlns": "http://www.w3.org/2000/svg",
    "xmlns:svg": "http://www.w3.org/2000/svg",
    "xmlns:xlink": "http://www.w3.org/1999/xlink",
}
# Allowed transform functions and how many arguments each one takes.
SVG_TRANSFORMS = {"matrix": (6,), "translate": (1, 2), "scale": (1, 2), "rotate": (1, 3)}
# Digits after a point, and an exponent of two digits at most: a reader may drop a value such as "1."
# or "0e999", and then paint with the one it inherits.
SVG_NUMBER = re.compile(r"[-+]?(?:\d+(?:\.\d+)?|\.\d+)(?:[eE][-+]?\d{1,2}(?!\d))?", re.ASCII)
SVG_LENGTH = re.compile(rf"({SVG_NUMBER.pattern})(px|pt|pc|mm|cm|in|%)?", re.ASCII)
SVG_COLOR = re.compile(r"#[0-9a-fA-F]{3,8}|[a-zA-Z]+|(?:rgb|hsl)a?\([0-9.,%\s]+\)", re.ASCII)
SVG_KEYWORD = re.compile(r"[a-zA-Z-]+")
SVG_ID = re.compile(r"[\w.:-]+")
SVG_HREF = re.compile(r"#([\w.:-]+)")
SVG_URL = re.compile(r"url\(#([\w.:-]+)\)")
SVG_VERSION = re.compile(r"[0-9.]+")
# A side of a document that has no viewBox: no percentages and no physical units.
SVG_PIXELS = re.compile(rf"{SVG_NUMBER.pattern}(?:px)?", re.ASCII)
# Only alignments that keep the whole view inside the icon: no "slice" and no "none".
SVG_ASPECT = re.compile(r"x(?:Min|Mid|Max)Y(?:Min|Mid|Max)(?: meet)?")
# The only spaces of XML and CSS. Python also strips others, which a reader may not take as such.
SVG_SPACES = " \t\r\n"
SVG_SEPARATORS = frozenset(SVG_SPACES + ",")
SVG_TRANSFORM = re.compile(rf"(matrix|translate|scale|rotate)[{SVG_SPACES}]*\(([^()]*)\)", re.ASCII)
# Functions apart by spaces and one comma at most, with no comma before the first or after the last.
SVG_TRANSFORM_LIST = re.compile(
    rf"[{SVG_SPACES}]*(?:{SVG_TRANSFORM.pattern}"
    rf"(?:[{SVG_SPACES}]*(?:,[{SVG_SPACES}]*)?{SVG_TRANSFORM.pattern})*[{SVG_SPACES}]*)?", re.ASCII)
# Numbers apart by spaces or by one comma. At a comma that leads or repeats, a reader may drop
# the whole list, and so paint without the transform that was measured.
SVG_NUMBER_LIST = re.compile(
    rf"[{SVG_SPACES}]*{SVG_NUMBER.pattern}"
    rf"(?:(?:[{SVG_SPACES}]*,[{SVG_SPACES}]*|[{SVG_SPACES}]+){SVG_NUMBER.pattern})*[{SVG_SPACES}]*", re.ASCII)
# A reader may cut a long number in two and read other values. No run of digits reaches its cut.
SVG_LONG_NUMBER = re.compile(r"[0-9]{33}")
SVG_PATH_COMMANDS = frozenset("MmZzLlHhVvCcSsQqTtAa")
SVG_MAX_ELEMENTS = 1000
SVG_MAX_DEPTH = 32
SVG_MAX_STOPS = 128
SVG_MAX_PATH_NUMBERS = 8_000  # in all d and points attributes together
SVG_MAX_PATH_COMMANDS = 8_000  # likewise: a command without numbers costs some readers too
SVG_MAX_CLIP_USES = 64
SVG_MAX_CLIP_DEPTH = 4  # elements with a clip-path, one inside another
SVG_MAX_CLIP_WORK = 8_000  # elements, numbers and commands of a clipPath, added up over all its uses
# A number of d or points, in larger sides of the view. The flags of an arc may be written against the
# coordinate that follows ("1112" for 1, 1 and 12) and are then measured as one number: keep room for it.
SVG_MAX_REACH = 128
SVG_MAX_VALUE = 100_000  # any number of the geometry
SVG_MAX_STROKE_SHARE = 0.25  # of the larger side of the view, with every transform applied
SVG_MAX_MITER = 10
SVG_MAX_VIEW = 4096  # sides of the viewBox and of the document
SVG_MAX_SCALE = 64  # of all the nested transforms together
# Pixels in one unit, so that a unit cannot get past a limit. A percentage counts against the
# largest viewport, except in a stroke width: there a point is worth a hundredth of the view of
# the document, and never less than a unit, since some readers paint 25% as 25 units.
SVG_UNITS = {None: 1, "px": 1, "pt": 4 / 3, "pc": 16, "mm": 96 / 25.4, "cm": 96 / 2.54, "in": 96,
             "%": SVG_MAX_VIEW / 100}
XML_ENCODINGS = ("utf-8", "us-ascii", "iso-8859-1")


APPLE_ICON_RELS = ("apple-touch-icon", "apple-touch-icon-precomposed")
PAGE_ICON_LIMIT = 4


def _declared_edge(sizes):
    """Largest edge declared in a sizes="48x48 180x180" attribute, 0 when absent or not numeric."""
    edge = 0
    for token in (sizes or "").lower().split():
        if re.fullmatch(r"[1-9][0-9]{0,3}x[1-9][0-9]{0,3}", token):
            edge = max(edge, *map(int, token.split("x")))
    return edge


class IconLinks(HTMLParser):
    def __init__(self):
        super().__init__()
        self.icons = []
        self.manifest = ""

    def handle_starttag(self, tag, attrs):
        fields = dict(attrs)
        href = (fields.get("href") or "").strip()
        if tag != "link" or not href:
            return
        rel = (fields.get("rel") or "").lower().split()
        if "icon" in rel or any(token in APPLE_ICON_RELS for token in rel):
            self.icons.append((href, fields.get("media") or "", _declared_edge(fields.get("sizes"))))
        if "manifest" in rel and not self.manifest:
            self.manifest = href


def download(curl, url, limit):
    try:
        response = subprocess.run(  # noqa: S603 - fixed curl, validated HTTPS URL after option delimiter
            [curl, "-q", "-fgsS", "--proto", "=https", "--max-time", "5",
             "--max-filesize", str(limit), "--", url],
            capture_output=True, timeout=6, check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return b""
    return response.stdout if response.returncode == 0 and len(response.stdout) <= limit else b""


def _require(condition):
    if not condition:
        raise ValueError("SVG outside the allowlist")


def _svg_numbers(value):
    _require(SVG_NUMBER_LIST.fullmatch(value))
    numbers = [float(number) for number in SVG_NUMBER.findall(value)]
    _require(all(abs(number) <= SVG_MAX_VALUE for number in numbers))
    return numbers


def _path_size(value, reach):
    """How many numbers and how many commands a d or points attribute holds, none past reach."""
    numbers = SVG_NUMBER.findall(value)
    rest = SVG_NUMBER.sub("", value)
    _require(set(rest) <= SVG_SEPARATORS | SVG_PATH_COMMANDS)
    _require(all(abs(float(number)) <= reach for number in numbers))
    return len(numbers), sum(character in SVG_PATH_COMMANDS for character in rest)


def _transform_scale(value):
    """The most a list of transforms can enlarge a length."""
    _require(SVG_TRANSFORM_LIST.fullmatch(value))
    scale = 1.0
    for name, arguments in SVG_TRANSFORM.findall(value):
        numbers = _svg_numbers(arguments)
        _require(len(numbers) in SVG_TRANSFORMS[name])
        if name == "scale":
            scale *= max(map(abs, numbers))
        elif name == "matrix":
            a, b, c, d = numbers[:4]
            squares = a * a + b * b + c * c + d * d
            spread = math.sqrt(max(squares * squares - 4 * (a * d - b * c) ** 2, 0))
            scale *= math.sqrt((squares + spread) / 2)
    return scale


def _length(value, percent=SVG_UNITS["%"]):
    """A length in pixels, a percentage being worth that many for each point."""
    match = SVG_LENGTH.fullmatch(value)
    _require(match)
    return float(match[1]) * (percent if match[2] == "%" else SVG_UNITS[match[2]])


def _valid_property(name, value):
    if name == "stroke-miterlimit":
        # A long miter makes each corner of an outline cover far more than the stroke does.
        return 0 <= _length(value) <= SVG_MAX_MITER
    if name == "stroke-width":
        # A negative width is an error: a reader may drop it and paint with the inherited one.
        return 0 <= _length(value) <= SVG_MAX_VALUE
    if name in SVG_LENGTHS:
        return abs(_length(value)) <= SVG_MAX_VALUE
    if name in SVG_COLORS:
        return bool(SVG_COLOR.fullmatch(value))
    if name == "preserveAspectRatio":
        # The others enlarge the view past what the stroke limit is measured against.
        return bool(SVG_ASPECT.fullmatch(value))
    if name in SVG_KEYWORDS:
        return bool(SVG_KEYWORD.fullmatch(value))
    if name == "version":
        return bool(SVG_VERSION.fullmatch(value))
    # Dashes multiply the outlines to draw: only their absence is accepted.
    return name in ("stroke-dasharray", "clip-path") and value == "none"


def _style_declarations(value):
    """The (name, colon, value) of each declaration of a style attribute."""
    declarations = value.split(";")
    # Only what follows the last ";" may be empty, and a value keeps its trailing spaces so that it
    # is refused: a reader may drop such declarations and paint with the inherited value.
    if not declarations[-1].strip(SVG_SPACES):
        declarations.pop()
    for declaration in declarations:
        name, colon, text = declaration.partition(":")
        yield name.strip(SVG_SPACES), colon, text.lstrip(SVG_SPACES)


def _valid_style(value):
    return all(colon and name in SVG_STYLE_PROPERTIES and _valid_property(name, text)
               for name, colon, text in _style_declarations(value))


def _document_view(attrs):
    """Check the size of the document and return the larger side of its view."""
    lengths = [_length(attrs[name]) for name in ("width", "height") if name in attrs]
    _require(all(1 <= length <= SVG_MAX_VIEW for length in lengths))
    if "viewBox" not in attrs:
        # Width and height are then the view, and a reader may take 100% or 8pc as far fewer
        # units than the pixels they stand for, which would widen every stroke.
        _require(all(SVG_PIXELS.fullmatch(attrs.get(name, "")) for name in ("width", "height")))
        return max(lengths)
    # A reader may split it only at spaces and commas, and ignore one such as "0-0 8 8".
    box = _svg_numbers(attrs["viewBox"])
    _require(len(box) == 4 and all(1 <= side <= SVG_MAX_VIEW for side in box[2:]))
    return max(box[2:])


class SvgValidator:
    """Check the document as an XML reader sees it and raise ValueError at the first excess."""

    def __init__(self):
        # accumulated scale, clipPath ids around, clip-path depth, stroke width, stroke painted
        self.stack = [(1.0, None, 0, 1.0, False)]
        self.view = 0
        self.elements = self.stops = self.numbers = self.commands = 0
        self.ids = {}
        self.paints, self.clips, self.links, self.linked = [], [], [], set()
        self.work = {}  # what drawing each clipPath costs

    def parse(self, text):
        parser = expat.ParserCreate()
        parser.XmlDeclHandler = self.declaration
        # A DOCTYPE stops the parser before it can declare any entity.
        parser.StartDoctypeDeclHandler = parser.ProcessingInstructionHandler = self.refuse
        parser.StartElementHandler = self.start
        parser.EndElementHandler = self.end
        parser.Parse(text, True)
        _require(len(self.clips) <= SVG_MAX_CLIP_USES)
        _require(all(self.ids.get(ref) == "clipPath" for ref in self.clips))
        _require(sum(self.work.get(ref, 0) for ref in self.clips) <= SVG_MAX_CLIP_WORK)
        _require(all(self.ids.get(ref) in SVG_GRADIENTS for ref in chain(self.paints, self.links)))
        # A gradient takes its stops from one that borrows from no other: no chains, no cycles.
        _require(self.linked.isdisjoint(self.links))

    def declaration(self, _version, encoding, _standalone):
        # Another reader could decode the same bytes differently (UTF-7, for instance).
        _require(not encoding or encoding.lower() in XML_ENCODINGS)

    def refuse(self, *_args):
        _require(False)

    def start(self, tag, attrs):
        scale, clips, depth, width, painted = self.stack[-1]
        root = len(self.stack) == 1
        self.elements += 1
        self.stops += tag == "stop"
        _require(tag in SVG_ELEMENTS and (tag == "svg") == root)
        _require(len(self.stack) <= SVG_MAX_DEPTH and self.elements <= SVG_MAX_ELEMENTS)
        _require(self.stops <= SVG_MAX_STOPS)
        if tag == "clipPath":
            clips = (*(clips or ()), attrs.get("id"))
        depth += attrs.get("clip-path", "none") != "none"
        _require(depth <= SVG_MAX_CLIP_DEPTH)
        self.cost(clips, 1)
        if root:
            self.view = _document_view(attrs)
        for name, value in attrs.items():
            _require(not SVG_LONG_NUMBER.search(value))
            if name == "transform":
                # A reader may not apply it to the root, and then a wide stroke is painted without it.
                _require(not root)
                scale *= _transform_scale(value)
                _require(scale <= SVG_MAX_SCALE)
            else:
                self.attribute(tag, name, value, clips)
        if "id" in attrs and ("href" in attrs or "xlink:href" in attrs):
            self.linked.add(attrs["id"])
        width, painted = self.stroke(attrs, width, painted)
        # Outlining and filling a wide stroke costs far more than the path it follows.
        _require(not painted or width * scale <= self.view * SVG_MAX_STROKE_SHARE)
        self.stack.append((scale, clips, depth, width, painted))

    def stroke(self, attrs, width, painted):
        """The stroke width of an element and whether it paints one, from what it inherits."""
        declared = list(attrs.items())
        declared += [(name, text) for name, _colon, text in _style_declarations(attrs.get("style", ""))]
        # Readers may differ on which declaration wins: take the most expensive one.
        paints = [value for name, value in declared if name == "stroke"]
        if paints:
            painted = any(painted if value == "inherit" else value != "none" for value in paints)
        widths = [_length(value, max(self.view / 100, 1)) for name, value in declared if name == "stroke-width"]
        return max(widths, default=width), painted

    def cost(self, clips, amount):
        for clip in clips or ():
            self.work[clip] = self.work.get(clip, 0) + amount

    def attribute(self, tag, name, value, clips):
        if name == "id":
            _require(SVG_ID.fullmatch(value) and value not in self.ids)
            self.ids[value] = tag
        elif name in ("href", "xlink:href"):
            link = SVG_HREF.fullmatch(value)
            _require(link and tag in SVG_GRADIENTS)
            self.links.append(link[1])
        elif name == "clip-path" and value != "none":
            url = SVG_URL.fullmatch(value)
            # Never inside a clipPath, so clipping cannot recurse.
            _require(url and clips is None)
            self.clips.append(url[1])
        elif name in ("fill", "stroke") and (url := SVG_URL.fullmatch(value)):
            self.paints.append(url[1])
        elif name in ("d", "points"):
            numbers, commands = _path_size(value, min(self.view * SVG_MAX_REACH, SVG_MAX_VALUE))
            self.cost(clips, numbers + commands)
            self.numbers += numbers
            self.commands += commands
            _require(self.numbers <= SVG_MAX_PATH_NUMBERS and self.commands <= SVG_MAX_PATH_COMMANDS)
        elif name == "style":
            _require(_valid_style(value))
        elif name == "gradientTransform":
            _transform_scale(value)
        elif name in SVG_NAMESPACES:
            _require(value == SVG_NAMESPACES[name])
        elif name == "viewBox":
            _require(tag == "svg")
        else:
            _require(_valid_property(name, value))

    def end(self, _tag):
        self.stack.pop()


def _valid_svg(data):
    if not 0 < len(data) <= ICON_MAX_BYTES or b"\x00" in data:
        return False
    try:
        SvgValidator().parse(data.decode("utf-8-sig"))
        # Readers get these bytes as they are and with namespaces: they refuse an undeclared prefix or
        # anything before the XML declaration. Only after the validation, which refuses any DOCTYPE.
        expat.ParserCreate(namespace_separator=" ").Parse(data, True)
    except (expat.ExpatError, ValueError):
        return False
    return True


def _detect_icon(data):
    if data.startswith(PNG_SIGNATURE) and len(data) >= 33 and data[12:16] == b"IHDR":
        width, height = struct.unpack_from(">II", data, 16)
        if 0 < width <= MAX_EDGE and 0 < height <= MAX_EDGE:
            return ".png", data
    if data.startswith(b"\0\0\x01\0") and len(data) >= 22:
        return ".ico", data
    if _valid_svg(data):
        return ".svg", data
    return "", b""


def _direct_icon_url(parsed):
    return parsed.path.lower().endswith(CACHE_EXTENSIONS)


def _origin(parts):
    return parts.scheme, parts.hostname, parts.port or 443


def _same_origin_url(base, path, valid_url):
    try:
        target = urljoin(base, path)
        parts = urlsplit(target)
        if valid_url(target) and parts.username is None and _origin(parts) == _origin(urlsplit(base)):
            return parts._replace(fragment="").geturl()
    except ValueError:
        pass
    return ""


def _manifest_targets(curl, manifest, valid_url):
    try:
        root = json.loads(download(curl, manifest, HTML_MAX_BYTES))
    except (ValueError, RecursionError):
        return []
    entries = root.get("icons") if isinstance(root, dict) else None
    if not isinstance(entries, list):
        return []
    sizes = {}
    for entry in entries[:32]:
        if not isinstance(entry, dict):
            continue
        src, declared, purpose = (entry.get(key, default) for key, default in (
            ("src", ""), ("sizes", ""), ("purpose", "any")))
        if not all(isinstance(value, str) for value in (src, declared, purpose)) or not src.strip():
            continue
        if "any" not in purpose.lower().split():
            continue
        area = 0
        for token in declared.lower().split():
            if re.fullmatch(r"[1-9][0-9]{0,2}x[1-9][0-9]{0,2}", token):
                width, height = map(int, token.split("x"))
                if max(width, height) <= MAX_EDGE:
                    area = max(area, width * height)
        if area and (target := _same_origin_url(manifest, src, valid_url)):
            sizes[target] = max(sizes.get(target, 0), area)
    return sorted(sizes, key=sizes.get, reverse=True)[:3]


def _get_image(curl, target):
    extension, data = _detect_icon(download(curl, target, ICON_MAX_BYTES))
    if extension:
        return extension, data, classify_icon(extension, data)
    return None


def _page_links(curl, page, valid_url, links, primary):
    variants = {}
    seen = set()
    for href, media, _ in links:
        target = _same_origin_url(page, href, valid_url)
        if not target or target in seen:
            continue
        named_variant = ("prefers-color-scheme" in media.lower()
                         or re.search(r"(?:^|[_.-])(?:black|white)(?=[_.-]|$)", Path(urlsplit(target).path).name, re.I))
        if primary and not named_variant:
            continue
        seen.add(target)
        if image := _get_image(curl, target):
            primary = primary or image
            if named_variant and image[2] in ("dark", "light"):
                variants.setdefault(image[2], image)
    return primary, variants


def _discover_icons(curl, url, valid_url, *, page_only=False):
    if not url.startswith("https://") or not valid_url(url):
        return None, {}
    parsed = urlsplit(url)
    page = urlunsplit(("https", parsed.netloc, parsed.path or "/", "", ""))
    if _direct_icon_url(parsed):
        return (_get_image(curl, page) if valid_url(page) else None), {}
    links = IconLinks()
    try:
        links.feed(download(curl, page, HTML_MAX_BYTES).decode("utf-8", errors="replace"))
        links.close()
    except (ValueError, AssertionError):
        pass  # A malformed page (huge character reference) keeps the links read and the fallback.
    manifest_icon = None
    if links.manifest and (manifest := _same_origin_url(page, links.manifest, valid_url)):
        for target in _manifest_targets(curl, manifest, valid_url):
            if image := _get_image(curl, target):
                manifest_icon = manifest_icon or image
                if image[2] == "color":
                    manifest_icon = image
                    break
    primary, variants = _page_links(curl, page, valid_url, sorted(links.icons, key=lambda link: -link[2])[:PAGE_ICON_LIMIT], manifest_icon)
    if primary is None and not page_only:
        target = _same_origin_url(page, "/favicon.ico", valid_url)
        if target:
            primary = _get_image(curl, target)
    return primary, variants


def favicon(curl, url, valid_url, *, page_only=False):
    try:
        image, _ = _discover_icons(curl, url, valid_url, page_only=page_only)
    except (OSError, ValueError, RuntimeError):
        return "", b""
    return image[:2] if image else ("", b"")


def raster_size(data):
    if data.startswith(PNG_SIGNATURE) and len(data) >= 24 and data[12:16] == b"IHDR":
        return struct.unpack_from(">II", data, 16)
    return None


def _read_regular(path):
    """Up to one byte over the icon limit of a regular file, never through a link, or b""."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        try:
            # Checked before fdopen, which fails on a directory and leaves the descriptor open.
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                return b""
            with os.fdopen(fd, "rb", closefd=False) as stream:
                data = stream.read(ICON_MAX_BYTES + 1)
                return data if len(data) <= ICON_MAX_BYTES else b""
        finally:
            os.close(fd)
    except OSError:
        return b""


def valid_icon(extension, data):
    """Whether these bytes are within the limit and accepted as an icon of that extension."""
    return bool(extension) and len(data) <= ICON_MAX_BYTES and _detect_icon(data)[0] == extension


def read_icon(path, extension):
    """The bytes of a regular icon file accepted as that extension, or b""."""
    data = _read_regular(path)
    return data if valid_icon(extension, data) else b""


def bundled_icon(entry_id, directory=None):
    """Return the repository-packaged icon for an entry id, or None. Never touches the network."""
    base = BUNDLED_DIR if directory is None else Path(directory)
    if not isinstance(entry_id, str) or not BUNDLED_ID.fullmatch(entry_id):
        return None
    for extension in BUNDLED_EXTENSIONS:
        candidate = base / f"{entry_id}{extension}"
        accepted = read_icon(candidate, extension)
        if not accepted:
            continue
        size = raster_size(accepted)
        if size and min(size) < MIN_RASTER_EDGE:
            continue
        return {"source": candidate.resolve().as_uri(), "tone": classify_icon(extension, accepted), "variants": {}}
    return None


def bundled_icons(entry_ids, directory=None):
    return {entry_id: record for entry_id in entry_ids if (record := bundled_icon(entry_id, directory))}


def cache_directory():
    xdg = Path(os.environ.get("XDG_CACHE_HOME", ""))
    base = xdg if xdg.is_absolute() else Path.home() / ".cache"
    return base / "swayshell" / "webicons"


def cache_key(url):
    return hashlib.sha256(url.encode("utf-8")).hexdigest()[:32]


def _safe_cache_dir(directory, *, create=False):
    path = Path(directory)
    try:
        if create:
            if path.parent.is_symlink():
                return None
            path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            path.mkdir(mode=0o700, exist_ok=True)
        fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except OSError:
        return None
    try:
        info = os.fstat(fd)
        if info.st_uid != os.getuid() or info.st_mode & stat.S_IWOTH:
            return None
        return path.resolve(strict=True)
    except OSError:
        return None
    finally:
        os.close(fd)


def _read_cached(candidate):
    """Cached bytes that still pass today's validation, or b""."""
    data = _read_regular(candidate)
    found, accepted = _detect_icon(data)
    return accepted if found == candidate.suffix else b""


def _cache_file(resolved, key):
    for extension in CACHE_EXTENSIONS:
        candidate = resolved / f"{key}{extension}"
        try:
            info = candidate.lstat()
        except OSError:
            continue
        if (stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid()
                and 0 < info.st_size <= ICON_MAX_BYTES and (data := _read_cached(candidate))):
            return candidate, data
    return None


def _cached_record(resolved, key):
    for tone in ICON_TONES:
        if image := _cache_file(resolved, f"{key}-{tone}"):
            variants = {}
            for shade in ("dark", "light"):
                if variant := _cache_file(resolved, f"{key}-variant-{shade}"):
                    variants[shade] = {"source": variant[0].as_uri(), "tone": shade}
            return {"source": image[0].as_uri(), "tone": tone, "variants": variants}
    return None


def _legacy_record(resolved, url):
    if resolved is None or (cached := _cache_file(resolved, cache_key(url))) is None:
        return None
    image, data = cached
    return {"source": image.as_uri(), "tone": classify_icon(image.suffix, data), "variants": {}}


def _store_icon(directory, key, extension, data):
    if extension not in CACHE_EXTENSIONS or not 0 < len(data) <= ICON_MAX_BYTES:
        return ""
    resolved = _safe_cache_dir(directory, create=True)
    if resolved is None:
        return ""
    temp_name = None
    try:
        fd, temp_name = tempfile.mkstemp(prefix=f".{key}-", dir=resolved)
        try:
            os.fchmod(fd, 0o600)
            with os.fdopen(fd, "wb") as stream:
                stream.write(data)
        except BaseException:
            Path(temp_name).unlink(missing_ok=True)
            raise
        target = resolved / f"{key}{extension}"
        os.replace(temp_name, target)
        temp_name = None
        return target.as_uri()
    except OSError:
        if temp_name:
            Path(temp_name).unlink(missing_ok=True)
        return ""


def _resolve_favicon(url, curl, valid_url, directory, fetch, page_only):
    if not isinstance(url, str) or not url.startswith("https://") or (valid_url is not None and not valid_url(url)):
        return None
    key = cache_key(f"v2:{'page' if page_only else 'site'}:{url}")
    resolved = _safe_cache_dir(directory)
    if resolved is not None and (record := _cached_record(resolved, key)):
        return record
    if fetch and (os.path.isfile(curl) and os.access(curl, os.X_OK)):
        validator = valid_url if valid_url is not None else (lambda value: value.startswith("https://"))
        image, variants = _discover_icons(curl, url, validator, page_only=page_only)
        if image:
            stored = {}
            for shade, (extension, data, tone) in variants.items():
                if source := _store_icon(directory, f"{key}-variant-{shade}", extension, data):
                    stored[shade] = {"source": source, "tone": tone}
            extension, data, tone = image
            if source := _store_icon(directory, f"{key}-{tone}", extension, data):
                return {"source": source, "tone": tone, "variants": stored}
    return None if page_only else _legacy_record(resolved, url)


def cached_favicon(url, *, curl=CURL, valid_url=None, directory=None, fetch=True):
    target_dir = cache_directory() if directory is None else Path(directory)
    record = _resolve_favicon(url, curl, valid_url, target_dir, fetch, False)
    return record["source"] if record else ""


def resolve_icons(items, *, curl=CURL, valid_url=None, directory=None, fetch=True, page_only=()):
    target_dir = cache_directory() if directory is None else Path(directory)
    urls = dict.fromkeys(url for url in items.values() if isinstance(url, str))

    def resolve(url):
        try:
            return _resolve_favicon(url, curl, valid_url, target_dir, fetch, url in page_only)
        except (OSError, ValueError, RuntimeError):
            return None

    if fetch and len(urls) > 1:
        with ThreadPoolExecutor(max_workers=min(4, len(urls))) as pool:
            records = dict(zip(urls, pool.map(resolve, urls)))
    else:
        records = {url: resolve(url) for url in urls}
    return {entry_id: records[url] for entry_id, url in items.items()
            if isinstance(url, str) and records[url]}
