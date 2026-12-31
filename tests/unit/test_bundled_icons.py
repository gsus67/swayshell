import io
import os
import re
import runpy
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
import zlib
from pathlib import Path
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tests.unit import profile_env  # noqa: F401 - throwaway profile

MODULE = ROOT / "shell/modules/startmenu"
BUNDLE = ROOT / "shell/icons/web"
# Entries still waiting for their file: entry, destination, official URL and reason.
PENDING = BUNDLE / "PENDIENTES.tsv"


def pending_icons():
    return [line.split("\t") for line in PENDING.read_text(encoding="utf-8").splitlines()]


# AI entries whose official icon has not been downloaded yet (run scripts/bundle-icons.py <id>).
# The ratchet below fails when an id listed here is packaged, so the list can only shrink.
AI_NOT_YET_BUNDLED = set()


def rgba_png(width, height, pixel=(10, 120, 200, 255)):
    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    scanline = b"\0" + bytes(pixel) * width
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(scanline * height)) + chunk(b"IEND", b""))


SVG = b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32"><circle cx="16" cy="16" r="14" fill="#08c"/></svg>'


class BundledIconsTests(unittest.TestCase):
    def setUp(self):
        with patch.object(sys, "path", [str(MODULE), *sys.path]):
            self.webicons = runpy.run_path(str(MODULE / "webicons.py"))
            self.maintenance = runpy.run_path(str(MODULE / "maintenance.py"))
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def bundled(self):
        return sorted(path for path in BUNDLE.iterdir() if path != PENDING) if BUNDLE.is_dir() else []

    def test_every_packaged_icon_is_svg_or_png_of_at_least_64px(self):
        detect = self.webicons["_detect_icon"]
        raster_size = self.webicons["raster_size"]
        minimum = self.webicons["MIN_RASTER_EDGE"]
        self.assertGreaterEqual(minimum, 64)
        for path in self.bundled():
            with self.subTest(icon=path.name):
                self.assertFalse(path.is_symlink())
                self.assertIn(path.suffix, (".svg", ".png"))
                self.assertRegex(path.stem, r"^[a-z0-9][a-z0-9-]*$")
                extension, data = detect(path.read_bytes())
                self.assertEqual(extension, path.suffix, "formato inválido o no permitido")
                size = raster_size(data)
                if size:
                    self.assertGreaterEqual(min(size), minimum, f"{path.name}: raster {size} menor de {minimum}px")

    def test_packaged_ids_belong_to_a_known_icon_entry(self):
        known = {*self.maintenance["ALL_WEB_ICON_URLS"], *self.maintenance["OWN_ICONS"]}
        for path in self.bundled():
            self.assertIn(path.stem, known, path.name)

    def test_no_ai_entry_is_left_without_an_icon(self):
        ai = set(self.maintenance["AI_URLS"])
        self.assertEqual(ai, set(self.maintenance["AI_TOOLS"]))
        self.assertTrue(AI_NOT_YET_BUNDLED <= ai)
        bundled_icon = self.webicons["bundled_icon"]
        for entry_id in sorted(ai):
            record = bundled_icon(entry_id)
            if entry_id in AI_NOT_YET_BUNDLED:
                self.assertIsNone(record, f"{entry_id} ya está empaquetado: quítalo de AI_NOT_YET_BUNDLED")
            else:
                self.assertIsNotNone(record, f"{entry_id} no tiene icono en shell/icons/web")
                self.assertTrue(record["source"].startswith("file:///"))
        for entry_id in ("codex", "chatgpt"):
            self.assertIn(entry_id, ai)
            self.assertIn(entry_id, self.maintenance["AI_URLS"])

    def test_every_icon_entry_has_a_packaged_icon_or_is_listed_as_pending(self):
        entries = {*self.maintenance["ALL_WEB_ICON_URLS"], *self.maintenance["OWN_ICONS"]}
        packaged = {path.stem for path in self.bundled()}
        pending = {row[0] for row in pending_icons()}
        # An exact match: a pending entry that gets its file has to leave the list.
        self.assertEqual(entries - packaged, pending, "entradas sin icono en shell/icons/web")
        self.assertEqual(set(self.webicons["bundled_icons"](sorted(entries))), entries - pending)

    def test_pending_icons_name_their_destination_source_and_reason(self):
        urls = self.maintenance["ALL_WEB_ICON_URLS"]
        rows = pending_icons()
        self.assertEqual(len(rows), len({row[0] for row in rows}), "entradas repetidas")
        for row in rows:
            with self.subTest(row=row):
                entry_id, destination, url, reason = row
                self.assertIn(destination, (f"shell/icons/web/{entry_id}.svg", f"shell/icons/web/{entry_id}.png"))
                self.assertEqual(url, urls[entry_id])
                self.assertTrue(reason.strip())

    def test_pending_icons_without_a_fedora_package_say_why(self):
        tools = self.maintenance["CATALOG_TOOLS"]
        # Proton-GE is outside CATALOG_TOOLS and comes from Flathub; umu-launcher is not in Fedora.
        outside = {name for name, (_, fedora, _) in tools.items() if not fedora} | {"proton-ge", "umu-launcher"}
        rows = {row[0]: row[3] for row in pending_icons()}
        for entry_id in sorted(outside & rows.keys()):
            with self.subTest(entry=entry_id):
                self.assertIn("no está en los repos oficiales de Fedora", rows[entry_id])

    def test_the_wine_icon_is_credited_with_its_licence(self):
        credits = (ROOT / "shell/icons/CREDITS").read_text(encoding="utf-8")
        entry = re.search(r"^  run-exe\.svg -> .*\n(?:    .*\n)*", credits, re.MULTILINE)
        self.assertIsNotNone(entry)
        self.assertIn("LGPL-2.1-or-later", entry[0])
        self.assertIn("licenses/LGPL-2.1.txt", entry[0])
        licence = (ROOT / "shell/icons/licenses/LGPL-2.1.txt").read_text(encoding="utf-8")
        self.assertIn("Version 2.1", licence)

    def test_fedora_package_icons_are_bundled_and_credited(self):
        credits = (ROOT / "shell/icons/CREDITS").read_text(encoding="utf-8")
        packages = {
            "audacity": "audacity", "blender": "blender", "firefox": "firefox", "gimp": "gimp",
            "inkscape": "inkscape", "kdenlive": "kdenlive", "krita": "krita", "neovim": "neovim",
            "obs-studio": "obs-studio", "wireshark": "wireshark",
        }
        for entry_id, package in packages.items():
            with self.subTest(entry=entry_id):
                self.assertIsNotNone(self.webicons["bundled_icon"](entry_id))
                entry = re.search(
                    rf"^  {entry_id}\.(?:svg|png) -> paquete de Fedora {package}-\d.*\n(?:    .*\n)*",
                    credits, re.MULTILINE)
                self.assertIsNotNone(entry)
                for licence in re.findall(r"licenses/[\w.-]+\.txt", entry[0]):
                    self.assertTrue((ROOT / "shell/icons" / licence).is_file(), licence)

    def test_icons_taken_from_their_websites_are_bundled_and_credited(self):
        credits = (ROOT / "shell/icons/CREDITS").read_text(encoding="utf-8")
        urls = self.maintenance["ALL_WEB_ICON_URLS"]
        pending = {row[0] for row in pending_icons()}
        files = {"brave": "png", "handbrake": "png", "jq": "png", "python": "png", "vivaldi": "png", "zen": "svg"}
        for entry_id, extension in files.items():
            with self.subTest(entry=entry_id):
                record = self.webicons["bundled_icon"](entry_id)
                self.assertIsNotNone(record)
                self.assertTrue(record["source"].endswith(f"/{entry_id}.{extension}"))
                self.assertNotIn(entry_id, pending)
                self.assertRegex(credits, rf"(?m)^  {entry_id}\.{extension} -> {re.escape(urls[entry_id])}\n    Marca ")

    def test_every_credit_arrow_is_surrounded_by_spaces(self):
        credits = (ROOT / "shell/icons/CREDITS").read_text(encoding="utf-8")
        for line in credits.splitlines():
            if "->" in line:
                with self.subTest(line=line):
                    self.assertEqual(line.count("->"), line.count(" -> "))

    def test_bundle_script_takes_the_white_tile_off_the_jq_mark(self):
        self.assertEqual(self.bundle_script()["GLYPH_ON_TILE"].get("jq"), "dark")

    def test_entries_left_with_a_glyph_say_their_website_gave_no_icon(self):
        rows = {row[0]: row[3] for row in pending_icons()}
        for entry_id in ("git", "nodejs", "gh", "ffmpeg", "librewolf", "chrome", "edge", "nmap", "john", "ripgrep",
                         "hydra", "medusa", "arp-scan", "proton-ge", "umu-launcher"):
            with self.subTest(entry=entry_id):
                self.assertIn("su web no dio un icono propio", rows.get(entry_id, ""))

    def test_icon_texts_describe_the_pending_list_and_the_system_folder(self):
        docs = " ".join((ROOT / "docs/STARTMENU.md").read_text(encoding="utf-8").split())
        self.assertNotIn("la licencia por verificar", docs)
        self.assertIn("su URL oficial y el motivo", docs)
        self.assertIn("En `shell/icons/system` no hay icono de fastfetch ni de Firefox", docs)
        system_icons = (ROOT / "shell/core/SystemIcons.js").read_text(encoding="utf-8")
        self.assertIn("without an icon in that folder (fastfetch, firefox)", system_icons)

    def test_pending_icons_keep_the_words_the_security_workflow_rejects_out(self):
        for row in pending_icons():
            with self.subTest(entry=row[0]):
                self.assertNotRegex("\t".join(row), r"(?i)goo[g]le|cloud[f]lare")

    def test_toolchain_and_module_icons_do_not_share_shapes(self):
        shapes = [set(re.findall(r'M[^Mz"]+z', (BUNDLE / f"{name}.svg").read_text(encoding="utf-8")))
                  for name in ("toolchain", "menu-modules")]
        self.assertTrue(all(shapes))
        self.assertFalse(shapes[0] & shapes[1])

    def test_signal_icon_is_a_sharp_full_colour_raster(self):
        data = (BUNDLE / "signal.png").read_bytes()
        self.assertGreaterEqual(min(self.webicons["raster_size"](data)), 256)
        self.assertEqual(self.webicons["bundled_icon"]("signal")["tone"], "color")

    def test_custom_bundle_adds_to_the_repository_bundle(self):
        icons = self.root / "web"
        icons.mkdir()
        (icons / "signal.png").write_bytes(rgba_png(128, 128))
        packaged = self.maintenance["packaged_web_icons"](["signal", "codex"], icons)
        self.assertEqual(Path(packaged["signal"]["source"].removeprefix("file://")).parent, icons.resolve())
        self.assertEqual(Path(packaged["codex"]["source"].removeprefix("file://")).parent, BUNDLE.resolve())

    def test_bundled_icon_accepts_good_icons_and_rejects_small_or_unsafe_ones(self):
        icons = self.root / "web"
        icons.mkdir()
        (icons / "good.png").write_bytes(rgba_png(128, 128))
        (icons / "vector.svg").write_bytes(SVG)
        (icons / "tiny.png").write_bytes(rgba_png(32, 32))
        (icons / "wide.png").write_bytes(rgba_png(128, 16))
        (icons / "fake.svg").write_bytes(b"not an image")
        (icons / "evil.svg").write_bytes(SVG.replace(b"</svg>", b"<script>x</script></svg>"))
        (self.root / "outside.png").write_bytes(rgba_png(128, 128))
        os.symlink(self.root / "outside.png", icons / "link.png")
        bundled_icon = self.webicons["bundled_icon"]
        self.assertTrue(bundled_icon("good", icons)["source"].startswith("file:///"))
        self.assertTrue(bundled_icon("vector", icons)["source"].endswith("vector.svg"))
        for name in ("tiny", "wide", "fake", "evil", "link", "missing", "../outside", "UP", ""):
            self.assertIsNone(bundled_icon(name, icons), name)
        self.assertEqual(set(self.webicons["bundled_icons"](["good", "tiny", "vector"], icons)), {"good", "vector"})

    def test_bundled_icon_over_the_size_limit_is_rejected(self):
        icons = self.root / "web"
        icons.mkdir()
        limit = 256 * 1024
        (icons / "full.png").write_bytes(rgba_png(128, 128).ljust(limit, b"\0"))
        (icons / "heavy.png").write_bytes(rgba_png(128, 128).ljust(limit + 1, b"\0"))
        self.assertIsNotNone(self.webicons["bundled_icon"]("full", icons))
        self.assertIsNone(self.webicons["bundled_icon"]("heavy", icons))

    def test_runtime_uses_packaged_icons_without_network_or_cache(self):
        icons = self.root / "web"
        icons.mkdir()
        for entry_id in ("signal", "chatgpt", "codex"):
            (icons / f"{entry_id}.png").write_bytes(rgba_png(128, 128))
        log = self.root / "curl.log"
        fake_curl = self.root / "fake-curl"
        fake_curl.write_text(f"#!{sys.executable}\nfrom pathlib import Path\nPath({str(log)!r}).touch()\nraise SystemExit(22)\n",
                             encoding="utf-8")
        fake_curl.chmod(0o700)
        packaged = self.maintenance["packaged_web_icons"]
        with patch.dict(packaged.__globals__, {"CURL": str(fake_curl)}):
            records = packaged(sorted(self.maintenance["ALL_WEB_ICON_URLS"]), icons)
        for entry_id in ("signal", "chatgpt", "codex"):
            self.assertEqual(Path(records[entry_id]["source"].removeprefix("file://")).parent, icons.resolve(), entry_id)
        self.assertFalse(log.exists(), "los iconos empaquetados no deben consultar la red")

    def test_bundle_script_is_present_and_keeps_quality_bar(self):
        source = (ROOT / "scripts/bundle-icons.py").read_text(encoding="utf-8")
        self.assertIn("MIN_RASTER_EDGE", source)
        for entry_id in ("codex", "chatgpt", "signal"):
            self.assertIn(f'"{entry_id}"', source)

    def bundle_script(self):
        # The script imports the start menu modules by name: forget them afterwards.
        with patch.object(sys, "path", [str(MODULE), *sys.path]), patch.dict(sys.modules):
            return runpy.run_path(str(ROOT / "scripts/bundle-icons.py"))

    def test_bundle_script_reads_existing_icons_with_the_shell_checks(self):
        script = self.bundle_script()
        good = rgba_png(64, 64)
        limit = script["webicons"].ICON_MAX_BYTES
        invalid = {".png": (b"not an image", good + b"\0" * limit),
                   ".svg": (b'<svg xmlns="http://www.w3.org/2000/svg"><script/></svg>', good,
                            SVG + b" " * limit)}
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            (directory / "fine.png").write_bytes(good)
            self.assertEqual(script["existing"](directory, "fine"), (directory / "fine.png", ".png", good))
            for extension, contents in invalid.items():
                for data in contents:
                    path = directory / f"bad{extension}"
                    path.write_bytes(data)
                    with self.subTest(extension=extension, data=data[:40], size=len(data)):
                        # Still reported, so that it is replaced, but none of its bytes count as an icon.
                        self.assertEqual(script["existing"](directory, "bad"), (path, extension, b""))
                    path.unlink()
                    # A vector scores by its extension: without bytes it must not be kept.
                    self.assertTrue(script["better"]((extension, b""), (".png", good)))

    def test_bundle_script_keeps_the_icon_the_shell_loads(self):
        script = self.bundle_script()
        good = rgba_png(256, 256)
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            (directory / "mixed.svg").write_bytes(b"not an icon")
            (directory / "mixed.png").write_bytes(good)
            self.assertEqual(script["existing"](directory, "mixed"), (directory / "mixed.png", ".png", good))
            # Storing leaves one file for the entry: no broken or outdated sibling stays behind.
            script["store"](directory, "mixed", ".png", good)
            self.assertEqual([path.name for path in directory.iterdir()], ["mixed.png"])

    def test_bundle_script_does_not_store_an_icon_over_the_size_limit(self):
        script = self.bundle_script()
        main = script["main"]
        entry_id = min(script["maintenance"].ALL_WEB_ICON_URLS)
        limit = script["webicons"].ICON_MAX_BYTES
        store = Mock()
        with patch.dict(main.__globals__, {
            "best_remote": lambda *_args: (".png", rgba_png(64, 64)),
            "normalize": lambda *_args: (".png", rgba_png(64, 64) + b"\0" * limit),
            "existing": lambda *_args: (None, "", b""),
            "store": store,
        }), patch("sys.stdout", new=io.StringIO()):
            self.assertEqual(main([entry_id]), 1)
        store.assert_not_called()

    def test_bundle_script_skips_pending_entries_unless_named(self):
        script = self.bundle_script()
        main = script["main"]
        entries = set(script["maintenance"].ALL_WEB_ICON_URLS)
        pending = {row[0] for row in pending_icons()}
        self.assertTrue(pending)
        unnamed = entries - pending - script["LOCAL_COPIES"]
        for arguments, expected in (([], unnamed), (["--force"], unnamed), ([min(pending)], {min(pending)})):
            visited = []

            def best_remote(entry_id, _url, *, visited=visited):
                visited.append(entry_id)
                return "", b""

            with self.subTest(arguments=arguments), \
                    patch.dict(main.__globals__, {"best_remote": best_remote}), \
                    patch("sys.stdout", new=io.StringIO()):
                main(arguments)
                self.assertEqual(set(visited), expected)

    def test_bundle_script_only_replaces_local_copies_when_named(self):
        credits = (ROOT / "shell/icons/CREDITS").read_text(encoding="utf-8")
        local = set(re.findall(r"^  ([a-z0-9-]+)\.(?:svg|png) -> (?:paquete de Fedora|copia de) ",
                               credits, re.MULTILINE))
        self.assertTrue({"chromium", "neovim"} <= local)
        main = self.bundle_script()["main"]
        icons = self.root / "web"
        icons.mkdir()
        (icons / "PENDIENTES.tsv").write_text("", encoding="utf-8")
        packaged, downloaded = rgba_png(128, 128), rgba_png(256, 256)
        for entry_id in local:
            (icons / f"{entry_id}.png").write_bytes(packaged)
        replaced = {"best_remote": lambda *_: (".png", downloaded),
                    "normalize": lambda _entry_id, extension, data: (extension, data)}
        # The script works on BUNDLED_DIR: never let this test reach the icons of the repository.
        with patch.object(main.__globals__["webicons"], "BUNDLED_DIR", icons), \
                patch.dict(main.__globals__, replaced), patch.object(sys, "stdout", io.StringIO()):
            self.assertEqual(main(["--force"]), 0)
            for entry_id in sorted(local):
                with self.subTest(entry=entry_id):
                    self.assertEqual((icons / f"{entry_id}.png").read_bytes(), packaged)
            self.assertEqual(main(["--force", "chromium"]), 0)
        self.assertEqual((icons / "chromium.png").read_bytes(), downloaded)
        self.assertEqual((icons / "neovim.png").read_bytes(), packaged)

    def test_the_neovim_logo_is_credited_to_its_author_and_licence(self):
        credits = (ROOT / "shell/icons/CREDITS").read_text(encoding="utf-8")
        entry = re.search(r"^  neovim\.png -> .*\n(?:    .*\n)*", credits, re.MULTILINE)
        self.assertIsNotNone(entry)
        self.assertIn("Jason Long", entry[0])
        self.assertIn("CC BY 3.0 (https://creativecommons.org/licenses/by/3.0/)", entry[0])
        self.assertNotIn("Apache", entry[0])

    def test_converting_a_tile_icon_is_bounded_in_time(self):
        script = self.bundle_script()
        limit = 30  # seconds for each conversion, as docs/STARTMENU.md states
        errors = (subprocess.TimeoutExpired("tool", limit), subprocess.CalledProcessError(1, "tool"))
        for error in errors:
            # The three calls: rsvg-convert, then magick twice.
            for failing in range(3):
                timeouts = []

                def run(command, *, timeouts=timeouts, failing=failing, error=error, **options):
                    timeouts.append(options.get("timeout"))
                    if len(timeouts) == failing + 1:
                        # As the real run: without check, a failing tool only reports its status.
                        if isinstance(error, subprocess.CalledProcessError) and not options.get("check"):
                            return subprocess.CompletedProcess(command, error.returncode)
                        raise error
                    output = command[command.index("-o") + 1] if "-o" in command else command[-1]
                    Path(output.removeprefix("PNG32:")).write_bytes(rgba_png(64, 64))

                with self.subTest(error=type(error).__name__, failing=failing), \
                        patch.object(shutil, "which", lambda name: name), patch.object(subprocess, "run", run):
                    self.assertEqual(script["glyph_mask"](".svg", SVG, "light"), ("", b""))
                    self.assertEqual(timeouts, [limit] * (failing + 1))

    def test_the_conversion_tools_get_their_exact_arguments(self):
        script = self.bundle_script()
        cases = ((".svg", "light", "black", []), (".png", "dark", "white", ["-negate"]))
        for extension, tile, background, negate in cases:
            data = SVG if extension == ".svg" else rgba_png(96, 80)
            commands, sources, options = [], [], []

            def run(command, *, commands=commands, options=options, sources=sources, **given):
                commands.append(command)
                options.append(given)
                if command[0] == "rsvg-convert":
                    sources.append(Path(command[-1]).read_bytes())
                    Path(command[command.index("-o") + 1]).write_bytes(rgba_png(96, 80))
                else:
                    Path(command[-1].removeprefix("PNG32:")).write_bytes(rgba_png(96, 80))

            with self.subTest(extension=extension, tile=tile), \
                    patch.object(shutil, "which", lambda name: name), patch.object(subprocess, "run", run):
                self.assertEqual(script["glyph_mask"](extension, data, tile)[0], ".png")
                work = Path(commands[-1][-1].removeprefix("PNG32:")).parent
                source, raster, mask = work / f"source{extension}", work / "raster.png", work / "mask.png"
                expected = []
                if extension == ".svg":
                    expected.append(["rsvg-convert", "-w", "512", "-a", "-o", str(raster), str(source)])
                    self.assertEqual(sources, [data])
                else:
                    raster = source
                expected.append(["magick", str(raster), "-background", background, "-alpha", "remove", "-alpha", "off",
                                 "-colorspace", "Gray", "-auto-level", *negate, str(mask)])
                expected.append(["magick", "-size", "96x80", "xc:black", str(mask), "-alpha", "off",
                                 "-compose", "CopyOpacity", "-composite", f"PNG32:{work / 'glyph.png'}"])
                self.assertEqual(commands, expected)
                self.assertEqual(options, [{"check": True, "timeout": 30}] * len(expected))

    def test_a_rejected_conversion_stores_nothing_even_when_forced(self):
        main = self.bundle_script()["main"]
        icons = self.root / "web"
        icons.mkdir()
        good = rgba_png(128, 128)
        (icons / "codex.png").write_bytes(good)
        store = Mock()
        replaced = {"best_remote": lambda *_: (".svg", SVG), "normalize": lambda *_: ("", b""), "store": store}
        rejected = "".join(f"{entry_id}: icon rejected, its conversion failed or took too long\n"
                           for entry_id in ("codex", "grok"))
        # The script works on BUNDLED_DIR: never let this test reach the icons of the repository.
        with patch.object(main.__globals__["webicons"], "BUNDLED_DIR", icons), \
                patch.dict(main.__globals__, replaced):
            for arguments in (["codex", "grok"], ["--force", "codex", "grok"]):
                with self.subTest(arguments=arguments), patch.object(sys, "stdout", io.StringIO()) as output:
                    self.assertEqual(main(arguments), 1)
                    self.assertEqual(output.getvalue(), rejected)
                    store.assert_not_called()
                    self.assertEqual([path.name for path in icons.iterdir()], ["codex.png"])
                    self.assertEqual((icons / "codex.png").read_bytes(), good)

    def test_a_converted_icon_is_stored(self):
        main = self.bundle_script()["main"]
        icons = self.root / "web"
        good = rgba_png(128, 128)
        replaced = {"best_remote": lambda *_: (".svg", SVG), "normalize": lambda *_: (".png", good)}
        # The real store writes the file, in a temporary BUNDLED_DIR.
        with patch.object(main.__globals__["webicons"], "BUNDLED_DIR", icons), \
                patch.dict(main.__globals__, replaced), patch.object(sys, "stdout", io.StringIO()) as output:
            self.assertEqual(main(["codex"]), 0)
        self.assertEqual([path.name for path in icons.iterdir()], ["codex.png"])
        self.assertEqual((icons / "codex.png").read_bytes(), good)
        self.assertEqual(output.getvalue(), "codex: wrote codex.png (128x128)\n")


if __name__ == "__main__":
    unittest.main()
