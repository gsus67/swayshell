#!/usr/bin/env python3
"""Download web icons into shell/icons/web so swayshell can use them offline.

Usage: scripts/bundle-icons.py [--force] [entry-id ...]

Needs network access and the system curl. For each entry the candidate direct
image URLs (CANDIDATES) are tried first, then the entry's own site (page icons,
apple-touch-icon and manifest icons) and a few well-known paths on its origin.
Only SVG or PNG icons whose smaller edge is at least MIN_RASTER_EDGE px are kept;
favicons of 16/32 px are rejected. Full-colour icons beat monochrome ones. An
existing icon is replaced only by a better one unless --force is given.

Before storing, normalize() makes icons that Qt cannot render or recolour usable: theme-dependent
SVGs (prefers-color-scheme) are flattened to their light variant, and dark-tile or white-tile sources
of single-colour marks are converted to a black glyph on transparent PNG so the shell recolours them
per theme (needs rsvg-convert and magick for those entries).
"""

import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
from urllib.parse import urlsplit
from xml.etree import ElementTree


ROOT = Path(__file__).resolve().parents[1]
STARTMENU = ROOT / "shell" / "modules" / "startmenu"
sys.path.insert(0, str(ROOT / "lib"))
sys.path.insert(0, str(STARTMENU))

import maintenance  # noqa: E402
import webicons  # noqa: E402

FLATPAK_ICON = ("https://flatpak.org/img/apple-touch-icon.png",)
ARCH_ICON = ("https://archlinux.org/static/archlinux_common_style/apple-touch-icon-144x144.png",)
WINE_ICON = ("https://raw.githubusercontent.com/wine-mirror/wine/master/dlls/wineandroid.drv/wine.svg",)
HEROIC = ("https://raw.githubusercontent.com/Heroic-Games-Launcher/HeroicGamesLauncher/main/"
          "src/frontend/assets/brand/heroic-app-icon.svg")
LUTRIS = "https://raw.githubusercontent.com/lutris/lutris/master/share/icons/hicolor/scalable/apps/net.lutris.Lutris.svg"
ELEMENT = ("https://element.io/assets-32bb636196f91ed59d7a49190e26b42c/5ef25c0d30ee3108da4c25e9/"
           "5f0e1775cd41ebe29c04cac1_webclip.png")

# Direct image URLs preferred over page discovery (higher resolution sources). Entries that
# share a project share the tuple. Every URL is official: the project's own site or repository.
CANDIDATES = {
    "add-flathub": ("https://dl.flathub.org/assets/_next/public/apple-touch-icon.png",),
    "bitwarden": ("https://dl.flathub.org/repo/appstream/x86_64/icons/128x128/com.bitwarden.desktop.png",),
    "rustdesk": ("https://dl.flathub.org/repo/appstream/x86_64/icons/128x128/com.rustdesk.RustDesk.png",),
    "chatgpt": ("https://chatgpt.com/cdn/assets/startup-v2/optimized/assets/favicon-180x180.9e0103ce69.png",),
    "claude": ("https://claude.ai/images/claude_app_icon.png", "https://claude.ai/apple-touch-icon.png"),
    # The official Codex extension icon (OpenAI publishes no other standalone Codex mark): the blossom
    # in white on black, unlike the ChatGPT entry's white disc. Pinned file of the Open VSX listing
    # (the CDN address its API redirects to, since downloads do not follow redirects).
    "codex": ("https://openvsx.eclipsecontent.org/openai/chatgpt/alpine-arm64/26.51209.41427/blossom.dark.png",),
    "element": (ELEMENT,),
    "geforce-now": ("https://play.geforcenow.com/mall/assets/img/GFN_logo1024_v2.png",),
    "grok": ("https://grok.com/images/android-chrome-512x512.png",),
    "hermes": ("https://raw.githubusercontent.com/NousResearch/hermes-agent/main/assets/icon-master.svg",),
    "heroic": (HEROIC,),
    "install-aur": ARCH_ICON,
    "install-flatpak": FLATPAK_ICON,
    "localsend": ("https://raw.githubusercontent.com/localsend/localsend/main/app/assets/img/logo-512.png",),
    "lutris": (LUTRIS,),
    "mesa": ("https://docs.mesa3d.org/_static/logo.svg",),
    "remove-flatpak": FLATPAK_ICON,
    "roblox": ("https://images.rbxcdn.com/905bd722ee0a6ceda3caacde54c0b081.png",),
    "run-exe": WINE_ICON,
    "signal": ("https://raw.githubusercontent.com/signalapp/Signal-Desktop/main/build/icons/png/512x512.png",),
    "steam": ("https://store.steampowered.com/apple-touch-icon.png",),
    "whatsapp": ("https://static.whatsapp.net/rsrc.php/y1/r/FJbTMJqMap7.svg",),
    "xbox-cloud-gaming": ("https://assets.play.xbox.com/playxbox/static/media/manifest-icon-512.8ee22594.png",),
}
# Single-colour marks shipped on a solid tile: light glyph on a dark tile ("light") or dark glyph on a
# white tile ("dark"). They become a black glyph with alpha so the shell can ink them like text.
GLYPH_ON_TILE = {"chatgpt": "light", "codex": "light", "grok": "light", "opencode": "light", "hermes": "dark"}
# SVGs that carry light/dark variants through CSS: only the light variant (black on transparent) is kept.
FLATTEN_SCHEME_SVG = {"pi", "install-mise", "update-mise"}
SVG_NS = "http://www.w3.org/2000/svg"
# Paths tried on the entry's own origin after the candidates and the page itself.
WELL_KNOWN = ("/apple-touch-icon.png", "/apple-touch-icon-precomposed.png", "/favicon.svg", "/icon.svg")


def score(extension, data):
    """Ordering key: full-colour icons beat monochrome ones, then vectors, then the larger raster."""
    if extension == ".svg":
        edge = 1 << 30
    else:
        size = webicons.raster_size(data)
        edge = min(size) if size else 0
    return (edge > 0 and webicons.classify_icon(extension, data) == "color", edge)


def usable(extension, data):
    return extension in webicons.BUNDLED_EXTENSIONS and score(extension, data)[1] >= webicons.MIN_RASTER_EDGE


def sources(entry_id, url):
    """Source groups in priority order: the pinned candidates, then discovery on the entry's site."""
    parts = urlsplit(url)
    origin = "%s://%s" % (parts.scheme, parts.netloc)
    return (CANDIDATES.get(entry_id, ()), (url, *(origin + path for path in WELL_KNOWN)))


def flatten_scheme_svg(data):
    """Drop @media rules, hidden classes and the style element, inlining the remaining class fills."""
    ElementTree.register_namespace("", SVG_NS)
    root = ElementTree.fromstring(data)  # noqa: S314 - icon already accepted by webicons (no DTD or entities)
    rules = {}
    for style in root.iter(f"{{{SVG_NS}}}style"):
        css = re.sub(r"@media[^{]*\{(?:[^{}]*\{[^{}]*\})*[^{}]*\}", "", style.text or "")
        for names, body in re.findall(r"([^{}]+)\{([^{}]*)\}", css):
            for name in re.findall(r"\.([\w-]+)", names):
                rules.setdefault(name, {}).update(
                    (key.strip(), value.strip())
                    for key, _, value in (item.partition(":") for item in body.split(";")) if value)
    parents = {child: parent for parent in root.iter() for child in parent}
    for element in list(root.iter()):
        declared = {}
        for name in element.attrib.pop("class", "").split():
            declared.update(rules.get(name, {}))
        if declared.get("display") == "none":
            parents[element].remove(element)
        elif "fill" in declared:
            element.set("fill", declared["fill"])
    for style in list(root.iter(f"{{{SVG_NS}}}style")):
        parents[style].remove(style)
    return ElementTree.tostring(root, encoding="utf-8", xml_declaration=True)


def glyph_mask(extension, data, tile):
    """Black glyph on transparent 8-bit RGBA PNG whose alpha is the glyph coverage of the source."""
    tools = (shutil.which("magick"), shutil.which("rsvg-convert") if extension == ".svg" else "-")
    if not all(tools):
        raise SystemExit("magick (and rsvg-convert for SVG sources) are required to convert tile icons")
    with tempfile.TemporaryDirectory(prefix="bundle-icons-") as work:
        source = Path(work) / f"source{extension}"
        source.write_bytes(data)
        raster = Path(work) / "raster.png"
        if extension == ".svg":
            subprocess.run([tools[1], "-w", "512", "-a", "-o", str(raster), str(source)], check=True)  # noqa: S603
        else:
            raster = source
        mask = Path(work) / "mask.png"
        flatten = ["-background", "black" if tile == "light" else "white", "-alpha", "remove", "-alpha", "off",
                   "-colorspace", "Gray", "-auto-level"]
        subprocess.run([tools[0], str(raster), *flatten, *(["-negate"] if tile == "dark" else []),  # noqa: S603
                        str(mask)], check=True)
        size = webicons.raster_size(raster.read_bytes()) or (512, 512)
        output = Path(work) / "glyph.png"
        subprocess.run([tools[0], "-size", f"{size[0]}x{size[1]}", "xc:black", str(mask), "-alpha", "off",  # noqa: S603
                        "-compose", "CopyOpacity", "-composite", f"PNG32:{output}"], check=True)
        return ".png", output.read_bytes()


def normalize(entry_id, extension, data):
    if entry_id in FLATTEN_SCHEME_SVG and extension == ".svg":
        return extension, flatten_scheme_svg(data)
    if entry_id in GLYPH_ON_TILE:
        return glyph_mask(extension, data, GLYPH_ON_TILE[entry_id])
    return extension, data


def best_remote(entry_id, url):
    for group in sources(entry_id, url):
        best = ("", b"")
        for source in group:
            extension, data = webicons.favicon(webicons.CURL, source, maintenance.valid_web_url,
                                               page_only=source == maintenance.CORSAIR_URL)
            if usable(extension, data) and (not best[0] or score(extension, data) > score(*best)):
                best = (extension, data)
        if best[0]:
            return best
    return "", b""


def better(old, new):
    """Replace an existing usable icon only by a full-colour one when it is monochrome."""
    return not usable(*old) or (score(*new)[0] and not score(*old)[0])


def existing(directory, entry_id):
    for extension in webicons.BUNDLED_EXTENSIONS:
        path = directory / f"{entry_id}{extension}"
        if path.is_file() and not path.is_symlink():
            return path, extension, path.read_bytes()
    return None, "", b""


def store(directory, entry_id, extension, data):
    directory.mkdir(parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(prefix=f".{entry_id}-", dir=directory)
    with os.fdopen(fd, "wb") as stream:
        stream.write(data)
    os.chmod(temp, 0o644)
    os.replace(temp, directory / f"{entry_id}{extension}")


def main(arguments):
    force = "--force" in arguments
    wanted = [item for item in arguments if item != "--force"]
    entries = maintenance.ALL_WEB_ICON_URLS
    unknown = [item for item in wanted if item not in entries]
    if unknown:
        print(f"unknown entries: {', '.join(unknown)}", file=sys.stderr)
        return 2
    directory = webicons.BUNDLED_DIR
    failed = []
    for entry_id in wanted or sorted(entries):
        extension, data = best_remote(entry_id, entries[entry_id])
        if not extension:
            print(f"{entry_id}: no icon of at least {webicons.MIN_RASTER_EDGE}px found")
            failed.append(entry_id)
            continue
        extension, data = normalize(entry_id, extension, data)
        old_path, old_extension, old_data = existing(directory, entry_id)
        if old_path and not force and not better((old_extension, old_data), (extension, data)):
            print(f"{entry_id}: kept {old_path.name}")
            continue
        if old_path and old_extension != extension:
            old_path.unlink()
        store(directory, entry_id, extension, data)
        size = webicons.raster_size(data)
        print(f"{entry_id}: wrote {entry_id}{extension}" + (f" ({size[0]}x{size[1]})" if size else ""))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
