"""Download web icons into shell/icons/web so swayshell can use them offline.

Usage: python3 scripts/bundle-icons.py [--force] [entry-id ...]

Without entry ids, the entries listed in shell/icons/web/PENDIENTES.tsv are skipped: their mark and
licence are not verified yet, so they are only downloaded when named. The same goes for LOCAL_COPIES,
even with --force: a web download would make their credit in shell/icons/CREDITS false (update it when
you replace one).

Needs network access and the system curl. For each entry the candidate direct
image URLs (CANDIDATES) are tried first, then the entry's own site (page icons,
apple-touch-icon and manifest icons) and a few well-known paths on its origin.
Only SVG or PNG icons whose smaller edge is at least MIN_RASTER_EDGE px are kept;
favicons of 16/32 px are rejected. Full-colour icons beat monochrome ones. An
existing icon is replaced only by a better one unless --force is given.

Downloads pass the same SVG allowlist as the shell: an SVG with style sheets, filters, masks, patterns
or <use> is skipped, so such a mark has to be adapted by hand. Before storing, normalize() converts
dark-tile or white-tile sources of single-colour marks to a black glyph on transparent PNG so the shell
recolours them per theme (needs rsvg-convert and magick for those entries).
"""

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
STARTMENU = ROOT / "shell" / "modules" / "startmenu"
sys.path.insert(0, str(ROOT / "lib"))
sys.path.insert(0, str(STARTMENU))

import maintenance  # noqa: E402 - the startmenu dir goes on sys.path first
import webicons  # noqa: E402 - the startmenu dir goes on sys.path first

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
GLYPH_ON_TILE = {"chatgpt": "light", "codex": "light", "grok": "light", "opencode": "light", "hermes": "dark",
                 "jq": "dark"}
# Not downloaded from the web: taken from a Fedora package or copied from shell/icons/system.
LOCAL_COPIES = frozenset({"audacity", "blender", "chromium", "firefox", "gimp", "inkscape", "kdenlive", "krita",
                          "neovim", "obs-studio", "wireshark"})
# Paths tried on the entry's own origin after the candidates and the page itself.
WELL_KNOWN = ("/apple-touch-icon.png", "/apple-touch-icon-precomposed.png", "/favicon.svg", "/icon.svg")
# Seconds for each conversion: a downloaded SVG within every limit can still keep a painter busy for minutes.
RENDER_TIMEOUT = 30


def score(extension, data):
    """Ordering key: full-colour icons beat monochrome ones, then vectors, then the larger raster."""
    if extension == ".svg":
        edge = 1 << 30
    else:
        size = webicons.raster_size(data)
        edge = min(size) if size else 0
    return (edge > 0 and webicons.classify_icon(extension, data) == "color", edge)


def usable(extension, data):
    # A vector scores by its extension alone, so no bytes must be ruled out first.
    return (bool(data) and extension in webicons.BUNDLED_EXTENSIONS
            and score(extension, data)[1] >= webicons.MIN_RASTER_EDGE)


def sources(entry_id, url):
    """Source groups in priority order: the pinned candidates, then discovery on the entry's site."""
    parts = urlsplit(url)
    origin = f"{parts.scheme}://{parts.netloc}"
    return (CANDIDATES.get(entry_id, ()), (url, *(origin + path for path in WELL_KNOWN)))


def glyph_mask(extension, data, tile):
    """Black glyph on transparent 8-bit RGBA PNG whose alpha is the glyph coverage of the source.

    An icon that cannot be converted, or not in time, gives ("", b"").
    """
    try:
        return _render_glyph(extension, data, tile)
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
        return "", b""


def _render_glyph(extension, data, tile):
    tools = (shutil.which("magick"), shutil.which("rsvg-convert") if extension == ".svg" else "-")
    if not all(tools):
        raise SystemExit("magick (and rsvg-convert for SVG sources) are required to convert tile icons")
    with tempfile.TemporaryDirectory(prefix="bundle-icons-") as work:
        source = Path(work) / f"source{extension}"
        source.write_bytes(data)
        raster = Path(work) / "raster.png"
        if extension == ".svg":
            subprocess.run(  # noqa: S603 - rsvg-convert resolved on PATH, private temporary paths, no shell
                [tools[1], "-w", "512", "-a", "-o", str(raster), str(source)], check=True, timeout=RENDER_TIMEOUT)
        else:
            raster = source
        mask = Path(work) / "mask.png"
        flatten = ["-background", "black" if tile == "light" else "white", "-alpha", "remove", "-alpha", "off",
                   "-colorspace", "Gray", "-auto-level"]
        subprocess.run(  # noqa: S603 - magick resolved on PATH, fixed options and private paths, no shell
            [tools[0], str(raster), *flatten, *(["-negate"] if tile == "dark" else []), str(mask)],
            check=True, timeout=RENDER_TIMEOUT)
        size = webicons.raster_size(raster.read_bytes()) or (512, 512)
        output = Path(work) / "glyph.png"
        subprocess.run(  # noqa: S603 - magick resolved on PATH, numeric size and private paths, no shell
            [tools[0], "-size", f"{size[0]}x{size[1]}", "xc:black", str(mask), "-alpha", "off",
             "-compose", "CopyOpacity", "-composite", f"PNG32:{output}"], check=True, timeout=RENDER_TIMEOUT)
        return ".png", output.read_bytes()


def normalize(entry_id, extension, data):
    if entry_id in GLYPH_ON_TILE:
        return glyph_mask(extension, data, GLYPH_ON_TILE[entry_id])
    return extension, data


def page_icons_only(url):
    """Like valid_web_url, but without the site-wide /favicon.ico: that is not the icon of the page."""
    return maintenance.valid_web_url(url) and urlsplit(url).path != "/favicon.ico"


def best_remote(entry_id, url):
    for group in sources(entry_id, url):
        best = ("", b"")
        for source in group:
            extension, data = webicons.favicon(
                webicons.CURL, source,
                page_icons_only if source == maintenance.CORSAIR_URL else maintenance.valid_web_url)
            if usable(extension, data) and (not best[0] or score(extension, data) > score(*best)):
                best = (extension, data)
        if best[0]:
            return best
    return "", b""


def better(old, new):
    """Replace an existing usable icon only by a full-colour one when it is monochrome."""
    return not usable(*old) or (score(*new)[0] and not score(*old)[0])


def existing(directory, entry_id):
    """The stored icon the shell loads as (path, extension, data), else the first one it does not.

    data is b"" when that file is not an icon at all.
    """
    unused = None
    for extension in webicons.BUNDLED_EXTENSIONS:
        path = directory / f"{entry_id}{extension}"
        if path.is_file() and not path.is_symlink():
            found = path, extension, webicons.read_icon(path, extension)
            if usable(*found[1:]):
                return found
            unused = unused or found
    return unused or (None, "", b"")


def pending_entries(directory):
    """Entry ids listed in PENDIENTES.tsv: no verified icon yet."""
    listed = (directory / "PENDIENTES.tsv").read_text(encoding="utf-8").splitlines()
    return {line.split("\t", 1)[0] for line in listed}


def store(directory, entry_id, extension, data):
    directory.mkdir(parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(prefix=f".{entry_id}-", dir=directory)
    with os.fdopen(fd, "wb") as stream:
        stream.write(data)
    os.chmod(temp, 0o644)
    os.replace(temp, directory / f"{entry_id}{extension}")
    for other in webicons.BUNDLED_EXTENSIONS:
        if other != extension:
            (directory / f"{entry_id}{other}").unlink(missing_ok=True)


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
    for entry_id in wanted or sorted(set(entries) - pending_entries(directory) - LOCAL_COPIES):
        extension, data = best_remote(entry_id, entries[entry_id])
        if not extension:
            print(f"{entry_id}: no icon of at least {webicons.MIN_RASTER_EDGE}px found")
            failed.append(entry_id)
            continue
        extension, data = normalize(entry_id, extension, data)
        if not extension:
            print(f"{entry_id}: icon rejected, its conversion failed or took too long")
            failed.append(entry_id)
            continue
        if not webicons.valid_icon(extension, data):
            print(f"{entry_id}: icon rejected, the shell would not load it")
            failed.append(entry_id)
            continue
        old_path, old_extension, old_data = existing(directory, entry_id)
        if old_path and not force and not better((old_extension, old_data), (extension, data)):
            print(f"{entry_id}: kept {old_path.name}")
            continue
        store(directory, entry_id, extension, data)
        size = webicons.raster_size(data)
        print(f"{entry_id}: wrote {entry_id}{extension}" + (f" ({size[0]}x{size[1]})" if size else ""))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
