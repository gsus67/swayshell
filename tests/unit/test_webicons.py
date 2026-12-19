import base64
import io
import json
import os
from pathlib import Path
import re
import runpy
import shutil
import stat
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import zlib


ROOT = Path(__file__).resolve().parents[2]
MODULE = ROOT / "shell/modules/startmenu"


def make_png(width=32, height=32, extra_bytes=0):
    header = b"\x89PNG\r\n\x1a\n\0\0\0\x0dIHDR" + struct.pack(">II", width, height) + bytes(9)
    return header + (b"\0" * extra_bytes)


def make_ico(extra_bytes=0):
    return b"\0\0\x01\0\x01\0" + bytes(16) + (b"\0" * extra_bytes)


def make_svg(body='<circle cx="16" cy="16" r="14"/>', prefix=""):
    return f'{prefix}<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32">{body}</svg>'.encode("utf-8")


def rgba_png(*pixels, size=None):
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    width, height = size or (len(pixels), 1)
    row = bytes(channel for pixel in pixels for channel in pixel)
    scanline = b"\0" + row * (width // len(pixels))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(scanline * height)) + chunk(b"IEND", b""))


class WebIconsTests(unittest.TestCase):
    def setUp(self):
        with patch.object(sys, "path", [str(MODULE), *sys.path]):
            self.webicons = runpy.run_path(str(MODULE / "webicons.py"))
            self.maintenance = runpy.run_path(str(MODULE / "maintenance.py"))
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        # These tests exercise discovery and cache: hide the icons packaged in the repository.
        self.enterContext(patch.object(sys.modules["webicons"], "BUNDLED_DIR", self.root / "no-bundle"))
        self.cache = self.root / "cache" / "swayshell" / "webicons"
        self.log = self.root / "curl.log"
        self.responses_file = self.root / "responses.json"
        self.fake_curl = self.root / "fake-curl"
        self.fake_curl.write_text(
            f"#!{sys.executable}\n"
            "import base64, json, sys\n"
            "from pathlib import Path\n"
            f"log = Path({str(self.log)!r})\n"
            f"responses = json.loads(Path({str(self.responses_file)!r}).read_text(encoding='utf-8'))\n"
            "args = sys.argv[1:]\n"
            "with log.open('a', encoding='utf-8') as stream:\n"
            "    stream.write(json.dumps(args) + '\\n')\n"
            "url = args[-1]\n"
            "entry = responses.get(url)\n"
            "if entry is None:\n"
            "    sys.exit(22)\n"
            "code = entry.get('code', 0)\n"
            "body = base64.b64decode(entry.get('body', ''))\n"
            "if body:\n"
            "    sys.stdout.buffer.write(body)\n"
            "sys.exit(code)\n",
            encoding="utf-8",
        )
        self.fake_curl.chmod(0o700)

    def write_responses(self, mapping):
        encoded = {}
        for url, value in mapping.items():
            if isinstance(value, tuple):
                code, body = value
            else:
                code, body = 0, value
            encoded[url] = {"code": code, "body": base64.b64encode(body).decode("ascii")}
        self.responses_file.write_text(json.dumps(encoded), encoding="utf-8")

    def curl_calls(self):
        if not self.log.exists():
            return []
        return [json.loads(line) for line in self.log.read_text(encoding="utf-8").splitlines() if line]

    def test_page_discovery_prefers_the_largest_declared_touch_icon(self):
        page = "https://icons.example/"
        small = rgba_png((8, 16, 222, 255), size=(48, 48))
        large = rgba_png((8, 16, 222, 255), size=(180, 180))
        self.write_responses({
            page: (b'<link rel="icon" sizes="48x48" href="/small.png">'
                   b'<link rel="apple-touch-icon" sizes="180x180" href="/large.png">'),
            page + "small.png": small,
            page + "large.png": large,
        })
        discover = self.webicons["favicon"]
        valid = self.maintenance["valid_web_url"]
        with patch.dict(discover.__globals__, {}):
            extension, data = discover(str(self.fake_curl), page, valid)
        self.assertEqual((extension, data), (".png", large))

    def test_classification_uses_visible_pixels_and_svg_paints(self):
        classify = self.webicons["classify_icon"]
        black = (12, 12, 12, 255)
        white = (245, 245, 245, 255)
        hidden = (160, 20, 60, 0)
        dark_png = rgba_png(black, hidden)
        ico = (b"\0\0\x01\0\x01\0"
               + struct.pack("<BBBBHHII", 2, 1, 0, 0, 1, 32, len(dark_png), 22) + dark_png)
        dib = (struct.pack("<IiiHHIIiiII", 40, 2, 2, 1, 24, 0, 0, 0, 0, 0, 0)
               + bytes((255, 255, 255, 180, 32, 90, 0, 0)) + b"\x40\0\0\0")
        dib_ico = (b"\0\0\x01\0\x01\0"
                   + struct.pack("<BBBBHHII", 2, 1, 0, 0, 1, 24, len(dib), 22) + dib)
        for extension, data, tone in (
            (".png", dark_png, "dark"),
            (".png", rgba_png(white, hidden), "light"),
            (".png", rgba_png(black, white), "color"),
            (".png", rgba_png((100, 10, 20, 255)), "color"),
            (".ico", ico, "dark"),
            (".ico", dib_ico, "light"),
            (".svg", make_svg(), "dark"),
            (".svg", make_svg('<path style="fill:none; stroke:#fff" d="M0 0L1 1"/>'), "light"),
            (".svg", make_svg('<path fill="blue" d="M0 0L1 1"/>'), "color"),
        ):
            with self.subTest(extension=extension, tone=tone):
                self.assertEqual(classify(extension, data), tone)

    def test_hub_prefers_largest_eligible_manifest_icon_and_caches_both_variants(self):
        page = self.maintenance["CORSAIR_URL"]
        base = page.removesuffix("index.html")
        small = rgba_png((220, 15, 30, 255), size=(192, 192))
        large = rgba_png((15, 220, 30, 255), size=(512, 512))
        black = rgba_png((0, 0, 0, 255))
        white = rgba_png((255, 255, 255, 255))
        urls = {
            page: (b'<link rel="icon" href="./assets/images/favicon_32_black.png">'
                   b'<link rel="icon" href="./assets/images/favicon_32_white.png">'
                   b'<link rel="manifest" href="./manifest.webmanifest">'),
            base + "manifest.webmanifest": json.dumps({"icons": [
                {"src": "./assets/images/mask.png", "sizes": "512x512", "purpose": "maskable"},
                {"src": "https://foreign.example/icon.png", "sizes": "512x512", "purpose": "any"},
                {"src": "./assets/images/too-big.png", "sizes": "1024x1024", "purpose": "any"},
                {"src": "./assets/images/pwa-192x192.png", "sizes": "192x192", "purpose": "any"},
                {"src": "./assets/images/pwa-512x512.png", "sizes": "512x512", "purpose": "any"},
            ]}).encode(),
            base + "assets/images/pwa-192x192.png": small,
            base + "assets/images/pwa-512x512.png": large,
            base + "assets/images/favicon_32_black.png": black,
            base + "assets/images/favicon_32_white.png": white,
        }
        self.write_responses(urls)
        fetch = self.maintenance["fetch_web_icons"]
        with patch.dict(fetch.__globals__, {"CURL": str(self.fake_curl)}):
            icon = fetch("gaming", self.cache)["corsair-hub"]
        for item, expected, tone in (
            (icon, large, "color"), (icon["variants"]["dark"], black, "dark"),
            (icon["variants"]["light"], white, "light"),
        ):
            self.assertEqual(item["tone"], tone)
            self.assertEqual(Path(item["source"].removeprefix("file://")).read_bytes(), expected)
        calls = [command[-1] for command in self.curl_calls() if command[-1].startswith(base)
                 or command[-1].startswith(("https://www.corsair.com/favicon", "https://foreign.example/"))]
        self.assertCountEqual(calls, list(urls.keys())[:2] + [
            base + "assets/images/pwa-512x512.png", base + "assets/images/favicon_32_black.png",
            base + "assets/images/favicon_32_white.png",
        ])
        self.assertEqual(self.maintenance["cached_web_icons"](self.cache)["corsair-hub"], icon)

    def test_hub_falls_back_to_smaller_accepted_manifest_icon_instead_of_legacy_cache(self):
        page = self.maintenance["CORSAIR_URL"]
        base = page.removesuffix("index.html")
        small = rgba_png((8, 16, 222, 255), size=(192, 192))
        self.cache.mkdir(parents=True)
        (self.cache / (self.webicons["cache_key"](page) + ".ico")).write_bytes(make_ico())
        self.assertNotIn("corsair-hub", self.maintenance["cached_web_icons"](self.cache))
        self.write_responses({
            page: b'<link rel="manifest" href="./meta/app.webmanifest">',
            base + "meta/app.webmanifest": json.dumps({"icons": [
                {"src": "../assets/large.png", "sizes": "512x512"},
                {"src": "../assets/small.png", "sizes": "192x192", "purpose": "any"},
            ]}).encode(),
            base + "assets/large.png": make_png(512, 512, extra_bytes=self.webicons["ICON_MAX_BYTES"]),
            base + "assets/small.png": small,
        })
        resolve = self.webicons["resolve_icons"]
        results = resolve({"corsair-hub": page}, curl=str(self.fake_curl), directory=self.cache, page_only=(page,))
        self.assertEqual(results["corsair-hub"]["tone"], "color")
        self.assertEqual(Path(results["corsair-hub"]["source"].removeprefix("file://")).read_bytes(), small)
        self.assertEqual([call[-1] for call in self.curl_calls()], [
            page, base + "meta/app.webmanifest", base + "assets/large.png", base + "assets/small.png",
        ])

    def test_hub_does_not_use_domain_favicon_when_the_page_has_no_icon(self):
        page = self.maintenance["CORSAIR_URL"]
        self.write_responses({page: b"<html></html>", "https://www.corsair.com/favicon.ico": make_ico()})
        resolve = self.webicons["resolve_icons"]
        self.assertEqual(resolve({"corsair-hub": page}, curl=str(self.fake_curl), directory=self.cache,
                                 page_only=(page,)), {})
        self.assertEqual([call[-1] for call in self.curl_calls()], [page])

    @unittest.skipUnless(shutil.which("node"), "node requerido")
    def test_theme_selects_black_or_white_but_prioritizes_color(self):
        source = (ROOT / "shell/ui/WebIcon.js").read_text(encoding="utf-8")
        script = source.removeprefix(".pragma library\n") + """
            const dark = {source: 'file:///black.png', tone: 'dark'};
            const light = {source: 'file:///white.png', tone: 'light'};
            const variants = {dark, light};
            const mono = {...dark, variants};
            const color = {source: 'file:///color.png', tone: 'color', variants};
            console.log(JSON.stringify([select(mono, false), select(mono, true),
                select(color, false), select(color, true), select(dark, false)]));
        """
        result = subprocess.run(  # noqa: S603 - resolved node, fixed local evaluator
            [shutil.which("node"), "-e", script], text=True, capture_output=True, check=True,
        )
        self.assertEqual([icon["source"] for icon in json.loads(result.stdout)], [
            "file:///white.png", "file:///black.png", "file:///color.png", "file:///color.png", "file:///black.png",
        ])

    def test_fake_curl_fetches_same_origin_favicon_without_browser_headers_and_caches_in_user_dir(self):
        png = make_png(32, 32)
        page = "https://example.org/portal"
        self.write_responses({
            page: (
                b'<html><head>'
                b'<link rel="icon" href="https://other.example/evil.png">'
                b'<link rel="shortcut icon" href="/assets/logo.png">'
                b"</head></html>"
            ),
            "https://example.org/assets/logo.png": png,
        })
        cached_favicon = self.webicons["cached_favicon"]
        valid_url = self.maintenance["valid_web_url"]
        uri = cached_favicon(page, curl=str(self.fake_curl), valid_url=valid_url, directory=self.cache)
        self.assertTrue(uri.startswith("file:///"))
        cached_path = Path(uri.removeprefix("file://"))
        self.assertTrue(cached_path.is_file())
        self.assertEqual(cached_path.parent, self.cache.resolve())
        self.assertEqual(cached_path.read_bytes(), png)
        self.assertEqual(stat.S_IMODE(cached_path.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(self.cache.stat().st_mode), 0o700)

        calls = self.curl_calls()
        self.assertEqual(len(calls), 2)
        for argv in calls:
            self.assertIn("--proto", argv)
            self.assertIn("=https", argv)
            self.assertIn("--max-filesize", argv)
            self.assertEqual(argv[-2], "--")
            for forbidden in ("-A", "--user-agent", "-H", "--header", "-L", "--location"):
                self.assertNotIn(forbidden, argv)
        self.assertEqual([argv[-1] for argv in calls], [page, "https://example.org/assets/logo.png"])

        # Second call uses the user cache and never runs curl again.
        second = cached_favicon(page, curl=str(self.fake_curl), valid_url=valid_url, directory=self.cache)
        self.assertEqual(second, uri)
        self.assertEqual(len(self.curl_calls()), 2)

    def test_size_limits_and_invalid_images_are_rejected_silently(self):
        valid_url = self.maintenance["valid_web_url"]
        cached_favicon = self.webicons["cached_favicon"]
        too_big = make_png(32, 32, extra_bytes=256 * 1024 + 1)
        too_wide = make_png(1024, 1024)
        self.write_responses({
            "https://big.example/": b'<link rel="icon" href="/big.png">',
            "https://big.example/big.png": too_big,
            "https://wide.example/": b'<link rel="icon" href="/wide.png">',
            "https://wide.example/wide.png": too_wide,
            "https://html.example/": b"<html>not an image</html>",
            "https://html.example/favicon.ico": b"<html>still not an ico</html>",
        })
        for url in ("https://big.example/", "https://wide.example/", "https://html.example/"):
            with self.subTest(url=url):
                self.assertEqual(
                    cached_favicon(url, curl=str(self.fake_curl), valid_url=valid_url, directory=self.cache),
                    "",
                )
        self.assertFalse(self.cache.exists() and any(self.cache.iterdir()))

    def test_silent_failure_on_curl_error_missing_binary_or_symlink_cache(self):
        valid_url = self.maintenance["valid_web_url"]
        cached_favicon = self.webicons["cached_favicon"]
        self.write_responses({
            "https://down.example/": (22, b""),
            "https://down.example/favicon.ico": (22, b""),
            "https://ok.example/": b"",
            "https://ok.example/favicon.ico": make_ico(),
        })
        self.assertEqual(
            cached_favicon("https://down.example/", curl=str(self.fake_curl), valid_url=valid_url, directory=self.cache),
            "",
        )
        self.assertEqual(
            cached_favicon("https://ok.example/", curl=str(self.root / "missing-curl"),
                           valid_url=valid_url, directory=self.cache),
            "",
        )
        # Refuse a symlinked cache directory silently.
        target = self.root / "real-dir"
        target.mkdir()
        linked = self.root / "linked-cache"
        linked.symlink_to(target, target_is_directory=True)
        self.assertEqual(
            cached_favicon("https://ok.example/", curl=str(self.fake_curl), valid_url=valid_url, directory=linked),
            "",
        )
        self.assertEqual(list(target.iterdir()), [])

    def test_svg_favicons_accept_safe_svg_and_reject_active_or_external_content(self):
        valid_url = self.maintenance["valid_web_url"]
        cached_favicon = self.webicons["cached_favicon"]
        plain_svg = make_svg()
        prolog_svg = (
            b"\xef\xbb\xbf  <?xml version=\"1.0\" encoding=\"UTF-8\"?>\n"
            b"<!-- safe icon -->\n"
            b'<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" viewBox="0 0 32 32">'
            b'<defs><linearGradient id="g"/></defs><use xlink:href="#g" fill="url(#g)"/></svg>'
        )
        oversized_svg = make_svg("<g>" + ("a" * (256 * 1024 + 1)) + "</g>")
        self.write_responses({
            "https://plain.example/": b'<link rel="icon" type="image/svg+xml" href="/favicon.svg">',
            "https://plain.example/favicon.svg": plain_svg,
            "https://prolog.example/": b'<link rel="icon" href="/brand.svg">',
            "https://prolog.example/brand.svg": prolog_svg,
            "https://cross.example/": b'<link rel="icon" href="https://other.example/logo.svg">',
            "https://other.example/logo.svg": plain_svg,
            "https://script.example/": b'<link rel="icon" href="/bad.svg">',
            "https://script.example/bad.svg": make_svg("<script>alert(1)</script>"),
            "https://foreign.example/": b'<link rel="icon" href="/bad.svg">',
            "https://foreign.example/bad.svg": make_svg("<foreignObject><div/></foreignObject>"),
            "https://href-https.example/": b'<link rel="icon" href="/bad.svg">',
            "https://href-https.example/bad.svg": make_svg('<image href="https://other.example/x.png"/>'),
            "https://xlink-http.example/": b'<link rel="icon" href="/bad.svg">',
            "https://xlink-http.example/bad.svg": (
                b'<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink">'
                b'<image xlink:href="http://other.example/x.png"/></svg>'
            ),
            "https://href-file.example/": b'<link rel="icon" href="/bad.svg">',
            "https://href-file.example/bad.svg": make_svg('<image href="file:///etc/passwd"/>'),
            "https://href-entity.example/": b'<link rel="icon" href="/bad.svg">',
            "https://href-entity.example/bad.svg": make_svg('<image href="&#104;ttps://other.example/x.png"/>'),
            "https://entity.example/": b'<link rel="icon" href="/bad.svg">',
            "https://entity.example/bad.svg": (
                b'<!DOCTYPE svg [<!ENTITY xxe SYSTEM "file:///etc/passwd">]>'
                b'<svg xmlns="http://www.w3.org/2000/svg">&xxe;</svg>'
            ),
            "https://html-svg.example/": b'<link rel="icon" href="/bad.svg">',
            "https://html-svg.example/bad.svg": b"<html><body><svg/></body></html>",
            "https://big-svg.example/": b'<link rel="icon" href="/big.svg">',
            "https://big-svg.example/big.svg": oversized_svg,
        })

        for url, expected in (("https://plain.example/", plain_svg), ("https://prolog.example/", prolog_svg)):
            with self.subTest(valid_svg=url):
                uri = cached_favicon(url, curl=str(self.fake_curl), valid_url=valid_url, directory=self.cache)
                self.assertTrue(uri.startswith("file:///") and uri.endswith(".svg"), uri)
                cached_path = Path(uri.removeprefix("file://"))
                self.assertEqual(cached_path.read_bytes(), expected)
                self.assertEqual(stat.S_IMODE(cached_path.stat().st_mode), 0o600)
                before = len(self.curl_calls())
                self.assertEqual(
                    cached_favicon(url, curl=str(self.fake_curl), valid_url=valid_url, directory=self.cache),
                    uri,
                )
                self.assertEqual(len(self.curl_calls()), before)

        for rejected in (
            "https://cross.example/", "https://script.example/", "https://foreign.example/",
            "https://href-https.example/", "https://xlink-http.example/", "https://href-file.example/",
            "https://href-entity.example/", "https://entity.example/", "https://html-svg.example/",
            "https://big-svg.example/",
        ):
            with self.subTest(rejected_svg=rejected):
                self.assertEqual(
                    cached_favicon(rejected, curl=str(self.fake_curl), valid_url=valid_url, directory=self.cache),
                    "",
                )
        self.assertNotIn("https://other.example/logo.svg", [argv[-1] for argv in self.curl_calls()])

    def test_direct_image_url_fetches_image_directly_without_html_lookup(self):
        valid_url = self.maintenance["valid_web_url"]
        cached_favicon = self.webicons["cached_favicon"]
        png = make_png(128, 128)
        direct_png = "https://icons.example/games/icon/app.png"
        bad_svg = "https://icons.example/games/icon/bad.svg"
        self.write_responses({
            direct_png: png,
            bad_svg: make_svg("<script>alert(1)</script>"),
        })
        uri = cached_favicon(direct_png, curl=str(self.fake_curl), valid_url=valid_url, directory=self.cache)
        self.assertTrue(uri.startswith("file:///") and uri.endswith(".png"), uri)
        self.assertEqual(Path(uri.removeprefix("file://")).read_bytes(), png)
        self.assertEqual([argv[-1] for argv in self.curl_calls()], [direct_png])

        # Second lookup returns the cached file without running curl again.
        self.assertEqual(
            cached_favicon(direct_png, curl=str(self.fake_curl), valid_url=valid_url, directory=self.cache),
            uri,
        )
        self.assertEqual(len(self.curl_calls()), 1)

        # Direct URLs still apply HTTPS validation and image safety checks.
        self.assertEqual(
            cached_favicon("http://icons.example/games/icon/app.png", curl=str(self.fake_curl),
                           valid_url=valid_url, directory=self.cache),
            "",
        )
        self.assertEqual(
            cached_favicon(bad_svg, curl=str(self.fake_curl), valid_url=valid_url, directory=self.cache),
            "",
        )

    def test_maintenance_web_icons_cli_fetches_allowlisted_groups_and_probe_never_hits_network(self):
        ico = make_ico()
        png = make_png(128, 128)
        responses = {}
        for group_name in self.maintenance["ICON_GROUPS"]:
            for url in self.maintenance["ICON_GROUPS"][group_name].values():
                if url.lower().endswith(self.webicons["CACHE_EXTENSIONS"]):
                    responses[url] = png
                else:
                    responses[url] = b""
                    origin_base = re.match(r"https://[^/]+", url)[0]
                    responses[origin_base + "/favicon.ico"] = ico
        hub = self.maintenance["CORSAIR_URL"]
        responses[hub] = b'<link rel="icon" href="./icon.png">'
        responses[hub.removesuffix("index.html") + "icon.png"] = png
        self.write_responses(responses)

        main = self.maintenance["main"]
        funcs = main.__globals__
        with (
            patch.dict(os.environ, {"XDG_CACHE_HOME": str(self.root / "xdg-cache")}),
            patch.dict(funcs, {"CURL": str(self.fake_curl)}),
            patch("sys.stdout", new_callable=io.StringIO) as out,
        ):
            self.assertEqual(main(["web-icons", "unknown-group"]), 2)
            self.assertEqual(main(["web-icons", "gaming"]), 0)
            gaming = json.loads(out.getvalue())
            for key in ("xbox-cloud-gaming", "geforce-now", "corsair-hub", "heroic", "battlenet", "steam", "lutris", "roblox"):
                self.assertTrue(gaming.get(key, {}).get("source", "").startswith("file:///"), key)
            first_count = len(self.curl_calls())
            self.assertGreater(first_count, 0)

            # Second fetch for gaming is fully served from cache without calling curl.
            out.seek(0)
            out.truncate()
            self.assertEqual(main(["web-icons", "gaming"]), 0)
            self.assertEqual(json.loads(out.getvalue()), gaming)
            self.assertEqual(len(self.curl_calls()), first_count)

            # Other icon groups resolve their configured entries.
            for group_name, expected in (
                ("ai", ("antigravity", "claude", "grok", "codex", "hermes", "chatgpt", "opencode", "pi")),
                ("messaging", ("telegram", "signal", "element", "whatsapp")),
                ("drivers", ("mesa",)),
            ):
                out.seek(0)
                out.truncate()
                self.assertEqual(main(["web-icons", group_name]), 0)
                fetched = json.loads(out.getvalue())
                for key in expected:
                    self.assertTrue(fetched.get(key, {}).get("source", "").startswith("file:///"), (group_name, key))

            # Cache-only lookup returns cached icons without calling curl.
            before_cache_only = len(self.curl_calls())
            cached_all = self.maintenance["cached_web_icons"]()
            self.assertEqual(len(self.curl_calls()), before_cache_only)
            for key in ("xbox-cloud-gaming", "heroic", "battlenet", "antigravity", "claude", "chatgpt", "pi",
                        "telegram", "whatsapp", "mesa"):
                self.assertTrue(cached_all.get(key, {}).get("source", "").startswith("file:///"), key)
            self.assertEqual(main(["web-icons", "dns"]), 2)
            self.assertEqual(len(self.curl_calls()), before_cache_only)
            self.assertTrue({"public_1", "public_8"}.isdisjoint(cached_all))

        # Verify no icon files were written inside the repository.
        self.assertFalse((MODULE / "webicons").exists())

    def test_url_constants_are_valid_https_and_cover_icon_groups(self):
        valid_url = self.maintenance["valid_web_url"]
        self.assertEqual(self.webicons["CACHE_EXTENSIONS"], (".png", ".ico", ".svg"))
        for name in ("CORSAIR_URL", "HEROIC_URL", "BATTLENET_URL", "STEAM_URL", "LUTRIS_URL",
                     "ROBLOX_URL", "WINE_URL", "FLATHUB_URL", "AUR_URL", "MISE_URL", "MESA_URL",
                     "LOCALSEND_URL"):
            self.assertTrue(valid_url(self.maintenance[name]), name)
        self.assertEqual(self.maintenance["HEROIC_URL"], "https://heroicgameslauncher.com/")
        self.assertEqual(self.maintenance["BATTLENET_URL"], "https://lutris.net/games/icon/battlenet.png")
        self.assertEqual(self.maintenance["MESA_URL"], "https://www.mesa3d.org/")
        self.assertEqual(self.maintenance["ICON_GROUPS"]["drivers"], {"mesa": "https://www.mesa3d.org/"})
        self.assertEqual(set(self.maintenance["AI_URLS"]), set(self.maintenance["AI_TOOLS"]))
        self.assertEqual(set(self.maintenance["MESSAGING_URLS"]), {"telegram", "signal", "element", "whatsapp"})
        self.assertNotIn("dns", self.maintenance["ICON_GROUPS"])
        for group, urls in self.maintenance["ICON_GROUPS"].items():
            for key, url in urls.items():
                self.assertTrue(valid_url(url), (group, key, url))

    def test_messaging_gaming_ai_and_install_never_fall_back_to_generic_when_icon_exists(self):
        panel = (MODULE / "Panel.qml").read_text(encoding="utf-8")
        # Messaging entries must keep dedicated fallback glyphs and resolve installed/Flatpak/favicon icons.
        for name in ("telegram", "signal", "element"):
            self.assertRegex(panel, rf'messagingApp\("{name}",')
        self.assertIn('appItem("whatsapp", "startmenu.messaging_whatsapp"', panel)
        self.assertIn('"WhatsApp", "whatsapp"', panel)
        self.assertIn('webIcon(id)', panel)
        for key in ("steam", "lutris", "battlenet", "corsair-hub", "heroic", "roblox"):
            self.assertIn(f'webIcon("{key}")', panel)
        for key in ("install-flatpak", "add-flathub", "install-aur", "install-mise",
                    "mesa", "localsend", "bitwarden", "rustdesk"):
            self.assertIn(f'webIcon("{key}")', panel)
        # Lazy first-open icon fetch must cover every app/service submenu.
        # Only the keys of iconPageGroups count: a page name elsewhere in the panel fetches nothing.
        groups = re.search(r"iconPageGroups: \(\{(.*?)\}\)", panel, re.S)[1]
        pages = {quoted or bare for quoted, bare in re.findall(r'(?:"([\w-]+)"|(\w+)):', groups)}
        for page in ("install-gaming", "ai", "remove-ai", "install-messaging", "remove-messaging",
                     "install", "development", "tools", "remove-tools", "compatibility", "drivers"):
            self.assertIn(page, pages)

    @unittest.skipUnless(shutil.which("node"), "node requerido")
    def test_app_icon_priority_keeps_installed_desktop_icon_over_cached_favicon_and_generic(self):
        source = (ROOT / "shell/core/ApplicationService.qml").read_text(encoding="utf-8")
        app_fn = re.search(r"function appIcon\(.*?\n    \}", source, re.S)[0]
        cleaned = re.sub(r": (?:string|var|bool|real)", "", app_fn)
        system_icons = (ROOT / "shell/core/SystemIcons.js").read_text(encoding="utf-8").replace(".pragma library", "")
        script = system_icons + """
            const PackagedIcons = {resolve: (names, options) => resolve(names, {
                base: "file:///shell/icons/system/", theme: name => Quickshell.iconPath(name, true),
                themeFirst: options?.themeFirst === true, generic: options?.generic ?? "",
            })};
        """ + cleaned + """
            const Quickshell = {
                iconPath(name) {
                    const theme = {
                        "org.telegram.desktop": "file:///theme/telegram.svg",
                        "application-x-executable": "file:///theme/generic.svg",
                    };
                    return theme[name] || "";
                }
            };
            let entries = [
                {id: "org.telegram.desktop.desktop", icon: "file:///installed/telegram.png"},
                {id: "xbox.desktop", icon: "file:///installed/xbox.png"},
            ];
            const out = {
                installedBeatsFavicon: appIcon(["xbox.desktop"], ["file:///cache/xbox.png"], "application-x-executable"),
                installedMessagingBeatsTheme: appIcon(["org.telegram.desktop.desktop"], ["org.telegram.desktop", "file:///cache/tg.png"], ""),
                uninstalledUsesFavicon: appIcon(["missing.desktop"], ["", "file:///cache/claude.png"], "application-x-executable"),
                uninstalledMessagingUsesTheme: appIcon(["other.desktop"], ["org.telegram.desktop", "file:///cache/tg.png"], ""),
                offlineDedicatedGlyphReturnsEmpty: appIcon(["missing.desktop"], ["missing", ""], ""),
                offlineGenericFallback: appIcon(["missing.desktop"], ["missing", ""], "application-x-executable"),
            };
            console.log(JSON.stringify(out));
        """
        result = subprocess.run(  # noqa: S603 - resolved node, fixed local evaluator
            [shutil.which("node"), "-e", script], text=True, capture_output=True, check=True,
        )
        self.assertEqual(json.loads(result.stdout), {
            "installedBeatsFavicon": "file:///installed/xbox.png",
            "installedMessagingBeatsTheme": "file:///installed/telegram.png",
            "uninstalledUsesFavicon": "file:///cache/claude.png",
            "uninstalledMessagingUsesTheme": "file:///theme/telegram.svg",
            "offlineDedicatedGlyphReturnsEmpty": "",
            "offlineGenericFallback": "file:///shell/icons/system/application-x-executable.svg",
        })


if __name__ == "__main__":
    unittest.main()
