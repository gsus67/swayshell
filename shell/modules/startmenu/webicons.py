"""Fetch and cache bounded, same-origin favicons over HTTPS using system curl."""

from concurrent.futures import ThreadPoolExecutor
import hashlib
from html.parser import HTMLParser
import json
import os
from pathlib import Path
import re
import stat
import struct
import subprocess
import tempfile
from urllib.parse import urljoin, urlsplit, urlunsplit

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
SVG_PROLOG = re.compile(r"(?:\s+|<\?xml\b.*?\?>|<!--.*?-->)", re.IGNORECASE | re.DOTALL)
SVG_START = re.compile(r"<svg(?:\s|>|/)")
SVG_FORBIDDEN = re.compile(
    r"<!\s*(?:doctype|entity)\b"
    r"|<\s*(?:[a-z0-9_.-]+:)?(?:script|foreignobject)\b"
    r"|(?<![a-z0-9_.-])(?:xlink:)?href\s*=\s*(?:['\"]\s*)?(?:https?:|file:|//|javascript:)"
    r"|url\s*\(\s*['\"]?\s*(?:https?:|file:|//)",
    re.IGNORECASE,
)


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


class SvgValidator(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.first_tag = ""
        self.safe = True

    def handle_starttag(self, tag, attrs):
        local_tag = tag.rsplit(":", 1)[-1].lower()
        if not self.first_tag:
            self.first_tag = local_tag
        if local_tag in {"script", "foreignobject"}:
            self.safe = False
        for name, value in attrs:
            local = name.rsplit(":", 1)[-1].lower()
            if local.startswith("on"):
                self.safe = False
            if local == "href":
                target = (value or "").strip().lower()
                if target.startswith(("http:", "https:", "file:", "//", "javascript:")):
                    self.safe = False

    def handle_decl(self, decl):
        self.safe = False

    def unknown_decl(self, data):
        if not data.startswith("CDATA["):
            self.safe = False


def _valid_svg(data):
    if not 0 < len(data) <= ICON_MAX_BYTES or b"\x00" in data:
        return False
    try:
        text = data.decode("utf-8").lstrip("\ufeff")
    except UnicodeDecodeError:
        return False
    if SVG_FORBIDDEN.search(text):
        return False
    pos = 0
    while match := SVG_PROLOG.match(text, pos):
        pos = match.end()
    if not SVG_START.match(text, pos):
        return False
    validator = SvgValidator()
    validator.feed(text)
    validator.close()
    return validator.safe and validator.first_tag == "svg"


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
    links.feed(download(curl, page, HTML_MAX_BYTES).decode("utf-8", errors="replace"))
    links.close()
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
    image, _ = _discover_icons(curl, url, valid_url, page_only=page_only)
    return image[:2] if image else ("", b"")


def raster_size(data):
    if data.startswith(PNG_SIGNATURE) and len(data) >= 24 and data[12:16] == b"IHDR":
        return struct.unpack_from(">II", data, 16)
    return None


def bundled_icon(entry_id, directory=None):
    """Return the repository-packaged icon for an entry id, or None. Never touches the network."""
    base = BUNDLED_DIR if directory is None else Path(directory)
    if not isinstance(entry_id, str) or not BUNDLED_ID.fullmatch(entry_id):
        return None
    for extension in BUNDLED_EXTENSIONS:
        candidate = base / f"{entry_id}{extension}"
        try:
            fd = os.open(candidate, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        except OSError:
            continue
        try:
            with os.fdopen(fd, "rb") as stream:
                if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                    continue
                data = stream.read(ICON_MAX_BYTES + 1)
        except OSError:
            continue
        found, accepted = _detect_icon(data)
        if found != extension or not accepted:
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


def _cache_file(resolved, key):
    for extension in CACHE_EXTENSIONS:
        candidate = resolved / f"{key}{extension}"
        try:
            info = candidate.lstat()
        except OSError:
            continue
        if (stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid()
                and 0 < info.st_size <= ICON_MAX_BYTES):
            return candidate
    return None


def _cached_record(resolved, key):
    for tone in ICON_TONES:
        if image := _cache_file(resolved, f"{key}-{tone}"):
            variants = {}
            for shade in ("dark", "light"):
                if variant := _cache_file(resolved, f"{key}-variant-{shade}"):
                    variants[shade] = {"source": variant.as_uri(), "tone": shade}
            return {"source": image.as_uri(), "tone": tone, "variants": variants}
    return None


def _legacy_record(resolved, url):
    if resolved is None or (image := _cache_file(resolved, cache_key(url))) is None:
        return None
    try:
        fd = os.open(image, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as stream:
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                return None
            data = stream.read(ICON_MAX_BYTES + 1)
    except OSError:
        return None
    if not 0 < len(data) <= ICON_MAX_BYTES:
        return None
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
