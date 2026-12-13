import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
NODE = shutil.which("node")
QS = shutil.which("quickshell") or shutil.which("qs")


@unittest.skipUnless(NODE, "node requerido para probar SpeedModel.js")
class SpeedModelTests(unittest.TestCase):
    """Pure validation, statistics, ramp and curl argv tests for SpeedModel.js."""

    def call(self, function, *args):
        result = subprocess.run(  # noqa: S603 - resolved node, fixed local model, data on stdin
            [NODE, "-e", """
                const fs = require('fs');
                const vm = require('vm');
                const context = vm.createContext({});
                vm.runInContext(fs.readFileSync(process.argv[1], 'utf8'), context);
                const input = JSON.parse(fs.readFileSync(0, 'utf8'));
                console.log(JSON.stringify(context[input.function](...input.args)));
            """, str(ROOT / "shell/core/SpeedModel.js")],
            input=json.dumps({"function": function, "args": list(args)}),
            text=True, capture_output=True, check=True, timeout=5,
        )
        return json.loads(result.stdout)

    def test_ramp_tables_match_cloudflare_method(self):
        self.assertEqual(self.call("downloadRamp"), [
            {"bytes": 100000, "count": 10, "warmup": 1},
            {"bytes": 1000000, "count": 8, "warmup": 0},
            {"bytes": 10000000, "count": 6, "warmup": 0},
            {"bytes": 25000000, "count": 4, "warmup": 0},
            {"bytes": 100000000, "count": 3, "warmup": 0},
        ])
        self.assertEqual(self.call("uploadRamp"), [
            {"bytes": 100000, "count": 8, "warmup": 0},
            {"bytes": 1000000, "count": 6, "warmup": 0},
            {"bytes": 10000000, "count": 4, "warmup": 0},
            {"bytes": 25000000, "count": 4, "warmup": 0},
            {"bytes": 50000000, "count": 3, "warmup": 0},
        ])

    def test_percentile_median_and_jitter(self):
        self.assertIsNone(self.call("median", []))
        self.assertIsNone(self.call("percentile", [], 0.9))
        self.assertIsNone(self.call("percentile", [10, 20], -0.1))
        self.assertIsNone(self.call("percentile", [10, 20], 1.1))
        self.assertEqual(self.call("median", [42]), 42)
        self.assertEqual(self.call("median", [30, 10, 20]), 20)
        self.assertEqual(self.call("median", [40, 10, 30, 20]), 25)
        self.assertAlmostEqual(self.call("percentile", [10, 20, 30, 40, 50, 60, 70, 80, 90, 100], 0.9), 91.0)
        self.assertAlmostEqual(self.call("percentile", [8, 40, 80], 0.9), 72.0)
        self.assertEqual(self.call("median", [10, None, -5, "bad", 20]), 15)

        self.assertIsNone(self.call("jitter", []))
        self.assertIsNone(self.call("jitter", [10]))
        self.assertEqual(self.call("jitter", [12, 12, 12]), 0)
        self.assertAlmostEqual(self.call("jitter", [10, 14, 12]), 3.0)
        self.assertAlmostEqual(self.call("jitter", [10, 14, 12, 16]), 10.0 / 3.0)

    def test_timing_parser_latency_and_bandwidth_rules(self):
        parsed = self.call("parseTimingLine", "speed-timing 200 0.010 0.012 0.025 0.125 0\n")
        self.assertEqual(parsed, {
            "httpCode": 200,
            "appconnect": 0.01,
            "pretransfer": 0.012,
            "starttransfer": 0.025,
            "total": 0.125,
            "ok": True,
            "httpProtocol": "",
            "rejection": "",
        })
        self.assertAlmostEqual(self.call("latencyFromTiming", parsed), 15.0)

        for bad in [
            "", "   ", "speed-timing 200 0.01 0.02 0.03 0.04",
            "speed-timing 200 -0.01 0.02 0.03 0.04 0", "speed-timing 200 0,01 0,02 0,03 0,04 0",
            "Header: speed-timing 200 0 0 0 1 0 2", " speed-timing 200 0 0 0 1 0 2", None, 123,
        ]:
            with self.subTest(bad_line=bad):
                self.assertIsNone(self.call("parseTimingLine", bad))

        for line, rejection in (
            ("speed-timing 429 0 0 0 0 22", "limit"),
            ("speed-timing 403 0 0 0 0 22", "blocked"),
            ("speed-timing 503 0 0 0 0 22", ""),
            ("speed-timing 200 0 0 0 1 18", ""),
            ("speed-timing 302 0 0 0 1 0", ""),
        ):
            with self.subTest(line=line):
                failed = self.call("parseTimingLine", line)
                self.assertFalse(failed["ok"])
                self.assertEqual(failed["rejection"], rejection)

        self.assertIsNone(self.call("latencyFromTiming", {"appconnect": 0.05, "starttransfer": 0.01}))

        # Download duration = total - starttransfer = 0.100 s -> 1e6 * 8 / 0.1 / 1e6 = 80 Mbps.
        down = self.call("bandwidthFromTiming", "download", 1000000, parsed)
        self.assertAlmostEqual(down["durationMs"], 100.0)
        self.assertAlmostEqual(down["mbps"], 80.0)
        self.assertTrue(down["valid"])
        self.assertFalse(down["hitThreshold"])

        # Upload duration = total - pretransfer = 0.113 s -> 1e6 * 8 / 0.113 / 1e6.
        up = self.call("bandwidthFromTiming", "upload", 1000000, parsed)
        self.assertAlmostEqual(up["durationMs"], 113.0)
        self.assertAlmostEqual(up["mbps"], 8.0 / 0.113)
        self.assertTrue(up["valid"])
        self.assertFalse(up["hitThreshold"])

        # Fast transfers count as requests and yield no bandwidth sample.
        too_fast = self.call("bandwidthFromTiming", "download", 100000, {
            "appconnect": 0.0, "pretransfer": 0.001, "starttransfer": 0.010, "total": 0.019,
        })
        self.assertIsNone(too_fast["mbps"])
        self.assertFalse(too_fast["valid"])
        self.assertFalse(too_fast["hitThreshold"])

        boundary = self.call("bandwidthFromTiming", "download", 100000, {
            "starttransfer": 0.020, "total": 0.030,
        })
        self.assertTrue(boundary["valid"])
        self.assertAlmostEqual(boundary["mbps"], 80.0)

        # Duration >= 1000 ms marks hitThreshold.
        slow = self.call("bandwidthFromTiming", "download", 1000000, {
            "appconnect": 0.0, "pretransfer": 0.001, "starttransfer": 0.010, "total": 1.010,
        })
        self.assertTrue(slow["hitThreshold"])
        self.assertTrue(slow["valid"])
        self.assertAlmostEqual(slow["mbps"], 8.0)

    def test_server_headers_are_case_insensitive_and_use_curl_protocol(self):
        raw = (
            "HTTP/2 103\r\ncf-meta-city: Ignored\r\ncf-meta-country: XX\r\n\r\n"
            "HTTP/2 200\r\nCf-MeTa-CoLo: MAD\r\nCF-META-CITY: Madrid\u202e\r\n"
            "cf-meta-country: ES\r\ncf-meta-asn: 64500\r\ncf-meta-ip: 198.51.100.7\r\n"
            "fake-protocol: speed-timing 200 0 0 0 1 0 3\r\n\r\n"
            "speed-timing 200 0 0 0 1 0 2\n"
        )
        self.assertEqual(self.call("parseServerHeaders", raw), {
            "colo": "MAD", "city": "Madrid", "country": "ES", "asn": "64500",
            "clientIp": "198.51.100.7", "httpProtocol": "2",
        })

    def test_server_headers_accept_cloudflare_response(self):
        raw = (
            "HTTP/2 200\r\ncf-meta-ip: 198.51.100.7\r\ncf-meta-colo: STL\r\n"
            "colo: STL\r\ncity: Beardstown\r\ncountry: US\r\nasn: 10971\r\n\r\n"
            "speed-timing 200 0 0 0 1 0 2\n"
        )
        self.assertEqual(self.call("parseServerHeaders", raw), {
            "colo": "STL", "city": "Beardstown", "country": "US", "asn": "10971",
            "clientIp": "198.51.100.7", "httpProtocol": "2",
        })

    def test_server_header_fields_are_bounded_printable_ascii(self):
        raw = (
            f"cf-meta-ip: {'a' * 50}\nCoLo: {'b' * 12}\n"
            f"city: {'c' * 80}\ncountry: {'d' * 12}\n"
            "asn: 12345678901\n\nspeed-timing 200 0 0 0 1 0 1.123456789\n"
        )
        self.assertEqual(self.call("parseServerHeaders", raw), {
            "clientIp": "a" * 45, "colo": "b" * 8, "city": "c" * 64, "country": "d" * 8,
            "asn": "", "httpProtocol": "",
        })
        for bad in ("", "x" * 16385, "HTTP/2 200\n\n", "asn: AS123", "ip: 198.51.100.9", None):
            with self.subTest(value_type=type(bad), length=len(bad or "")):
                self.assertIsNone(self.call("parseServerHeaders", bad))

    def test_dial_scale_ticks_fraction_and_formatters(self):
        for value, expected in [
            (0, 100), (50, 100), (100, 100), (100.1, 250), (250, 250),
            (250.5, 500), (500, 500), (501, 1000), (1001, 2500),
            (2501, 5000), (5001, 10000), (25000, 10000), (None, 100),
        ]:
            with self.subTest(value=value):
                self.assertEqual(self.call("dialScale", value), expected)

        # Scale stays monotonic when currentMax is supplied.
        self.assertEqual(self.call("dialScale", 80, 500), 500)
        self.assertEqual(self.call("dialScale", 600, 500), 1000)

        self.assertEqual(self.call("dialTicks", 100), [0, 20, 40, 60, 80, 100])
        self.assertEqual(self.call("dialTicks", 250), [0, 50, 100, 150, 200, 250])
        self.assertEqual(self.call("dialTicks", 1000), [0, 200, 400, 600, 800, 1000])
        self.assertEqual(self.call("formatTick", 1000), "1k")
        self.assertEqual(self.call("formatTick", 2500), "2.5k")
        self.assertAlmostEqual(self.call("dialFraction", 50, 100), 0.5)
        self.assertEqual(self.call("dialFraction", 200, 100), 1)
        self.assertEqual(self.call("dialFraction", None, 100), 0)

        self.assertEqual(self.call("formatMbps", 0), "0.0 Mbps")
        self.assertEqual(self.call("formatMbps", 12.5), "12.5 Mbps")
        self.assertEqual(self.call("formatMbps", 480.4), "480 Mbps")
        self.assertEqual(self.call("formatMbps", None), "")
        self.assertEqual(self.call("formatMs", 12.34), "12.3 ms")
        self.assertEqual(self.call("formatMs", -1), "")
        self.assertEqual(self.call("formatSize", 100000), "100 kB")
        self.assertEqual(self.call("formatSize", 1000000), "1 MB")
        self.assertEqual(self.call("formatSize", 25000000), "25 MB")

    def test_curl_argv_builders_enforce_security_flags_and_reject_invalid_inputs(self):
        lat = self.call("latencyArgs", "wlan0", 21, 20)
        loaded = self.call("latencyArgs", "enp1s0", 1, 5, False)
        down = self.call("downloadArgs", "wlan0", 100000, 10, 25)
        up = self.call("uploadArgs", "wlan0", 1000000, 20)

        for argv, expected_if in ((lat, "if!wlan0"), (down, "if!wlan0"), (up, "if!wlan0"), (loaded, "if!enp1s0")):
            self.assertEqual(argv[0], "/usr/bin/curl")
            self.assertEqual(argv[1:3], ["-q", "-4"])
            self.assertEqual(argv[argv.index("--noproxy") + 1], "*")
            self.assertEqual(argv[argv.index("--proto") + 1], "=https")
            self.assertEqual(argv[argv.index("--interface") + 1], expected_if)
            self.assertNotIn("-L", argv)
            self.assertNotIn("--location", argv)
            urls = [arg for arg in argv if arg.startswith("http")]
            self.assertTrue(urls)
            for url in urls:
                self.assertTrue(
                    url == "https://speed.cloudflare.com/__up"
                    or re.fullmatch(r"https://speed\.cloudflare\.com/__down\?bytes=\d+", url),
                    url,
                )

        self.assertEqual(lat.count("https://speed.cloudflare.com/__down?bytes=0"), 21)
        self.assertEqual(lat.count("/dev/null"), 21)
        split_at = lat.index("--next")
        first, rest = lat[:split_at], lat[split_at + 1:]
        self.assertEqual(first[first.index("-D") + 1], "-")
        self.assertIn("%{http_version}", first[first.index("-w") + 1])
        self.assertEqual(first.count("https://speed.cloudflare.com/__down?bytes=0"), 1)
        self.assertNotIn("-D", rest)
        self.assertNotIn("-D", loaded)
        for flag in ("-4", "--noproxy", "--proto", "--interface", "-f"):
            self.assertIn(flag, rest)
        self.assertEqual(down.count("https://speed.cloudflare.com/__down?bytes=100000"), 10)
        self.assertEqual(down.count("/dev/null"), 10)
        self.assertIn("Content-Length: 1000000", up)
        self.assertIn("--data-binary", up)
        self.assertIn("@-", up)

        for bad_if in ["", "-wlan", "--config", "wlan0;id", "$(id)", "wlan0\n", "a" * 16, None, 42]:
            with self.subTest(bad_if=bad_if):
                self.assertEqual(self.call("latencyArgs", bad_if), [])
                self.assertEqual(self.call("downloadArgs", bad_if, 100000), [])
                self.assertEqual(self.call("uploadArgs", bad_if, 100000), [])

        # Reject non-ramp sizes and out-of-range counts/timeouts.
        for bad_bytes in [0, -1, 12345, 50000000, 250000000, "100000", None]:
            with self.subTest(bad_download_bytes=bad_bytes):
                self.assertEqual(self.call("downloadArgs", "wlan0", bad_bytes), [])
        for bad_bytes in [0, -1, 12345, 100000000, "100000", None]:
            with self.subTest(bad_upload_bytes=bad_bytes):
                self.assertEqual(self.call("uploadArgs", "wlan0", bad_bytes), [])
        self.assertEqual(self.call("downloadArgs", "wlan0", 100000, 11), [])
        self.assertEqual(self.call("downloadArgs", "wlan0", 100000, 0), [])
        self.assertEqual(self.call("latencyArgs", "wlan0", 0), [])
        self.assertEqual(self.call("latencyArgs", "wlan0", 26), [])
        self.assertEqual(self.call("uploadArgs", "wlan0", 100000, 31), [])


class SpeedTestStructureTests(unittest.TestCase):
    def test_overlay_window_uses_fullscreen_layer_shell_theme_tokens_and_no_packet_loss(self):
        qmldir = (ROOT / "shell/core/qmldir").read_text(encoding="utf-8")
        for name in ("SpeedTest", "SpeedGauge", "SpeedTestView", "SpeedTestWindow"):
            self.assertIn(f"{name} 1.0 {name}.qml", qmldir)

        window = (ROOT / "shell/core/SpeedTestWindow.qml").read_text(encoding="utf-8")
        self.assertIn("PanelWindow {", window)
        self.assertIn("WlrLayer.Overlay", window)
        self.assertIn("ExclusionMode.Ignore", window)
        self.assertIn("WlrKeyboardFocus.Exclusive", window)
        self.assertIn("anchors { top: true; bottom: true; left: true; right: true }", window)
        self.assertIn("Keys.onEscapePressed", window)
        self.assertIn("Theme.panelRadius", window)
        self.assertIn("Theme.borderWidth", window)

        gauge = (ROOT / "shell/core/SpeedGauge.qml").read_text(encoding="utf-8")
        self.assertIn("Canvas {", gauge)
        self.assertIn("Theme.controlRadius", gauge)
        self.assertNotRegex(gauge, r"\b(?:NumberAnimation|SequentialAnimation|PropertyAnimation|Timer)\b")

        view = (ROOT / "shell/core/SpeedTestView.qml").read_text(encoding="utf-8")
        self.assertNotIn("stat_loss", view)
        self.assertNotIn("packet_loss", view)
        self.assertNotIn("network.speed_source_note", view, "The server card should omit the measurement footer")
        self.assertIn("network.speed_latency", view)
        self.assertIn("network.speed_latency_download", view)
        self.assertIn("network.speed_latency_upload", view)
        self.assertIn("network.speed_by_size", view)
        self.assertIn("network.speed_server", view)

        # No hardcoded hex colors in any of the new UI QML files.
        for filename in ("SpeedGauge.qml", "SpeedTestView.qml", "SpeedTestWindow.qml"):
            source = (ROOT / "shell/core" / filename).read_text(encoding="utf-8")
            with self.subTest(filename=filename):
                self.assertIsNone(re.search(r'"#[0-9a-fA-F]{3,8}"', source))

        # Network panel loads SpeedTestWindow lazily so offscreen tests without
        # a PanelWindow backend can compile Panel.qml.
        panel = (ROOT / "shell/modules/network/Panel.qml").read_text(encoding="utf-8")
        self.assertNotIn("SpeedTestWindow {", panel)
        self.assertIn("../../core/SpeedTestWindow.qml", panel)

        # Network module keeps the Quickshell boundary intact.
        for path in (ROOT / "shell/modules/network").glob("*.qml"):
            with self.subTest(path=path.name):
                self.assertNotIn("import Quickshell", path.read_text(encoding="utf-8"))


@unittest.skipUnless(QS, "Quickshell requerido para probar SpeedTest.qml y SpeedTestView.qml")
class SpeedTestRuntimeTests(unittest.TestCase):
    def test_speed_test_engine_runs_cloudflare_method_with_fake_curl(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "i18n").symlink_to(ROOT / "i18n", target_is_directory=True)
            for name in ("core", "ui", "modules"):
                (root / name).symlink_to(ROOT / "shell" / name, target_is_directory=True)
            curl = root / "curl"
            curl.write_text("#!/usr/bin/python3\n" + FAKE_CURL_PROCESS, encoding="utf-8")
            curl.chmod(0o700)
            (root / "slow").write_text("0", encoding="utf-8")
            model = (ROOT / "shell/core/SpeedModel.js").read_text(encoding="utf-8")
            model = model.replace('"/usr/bin/curl"', json.dumps(str(curl)))
            (root / "SpeedModel.js").write_text(model, encoding="utf-8")
            engine = (ROOT / "shell/core/SpeedTest.qml").read_text(encoding="utf-8")
            (root / "TestSpeed.qml").write_text(engine, encoding="utf-8")
            (root / "shell.qml").write_text(
                SPEED_ENGINE_PROBE.replace("SLOW_MARKER", json.dumps(str(root / "slow"))),
                encoding="utf-8",
            )
            env = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QPA_PLATFORMTHEME": "generic",
                   "QT_QUICK_BACKEND": "software", "XDG_RUNTIME_DIR": directory,
                   "XDG_CACHE_HOME": directory, "XDG_CONFIG_HOME": directory}
            env.pop("WAYLAND_DISPLAY", None)
            result = subprocess.run(  # noqa: S603 - resolved Quickshell and fixed local fake curl
                [QS, "-p", str(root / "shell.qml"), "--no-color"],
                env=env, capture_output=True, text=True, timeout=15,
            )
            output = result.stdout + result.stderr
            self.assertEqual(result.returncode, 0, output)
            for error in ("ReferenceError", "TypeError", "Binding loop", "Unable to assign"):
                self.assertNotIn(error, output)
            payload = next(line.split("SPEED_RESULT ", 1)[1] for line in output.splitlines() if "SPEED_RESULT " in line)
            data = json.loads(payload)
            self.assertEqual(data["beforeStartCalls"], False)
            self.assertEqual(data["done"]["state"], "done")
            self.assertEqual(data["done"]["server"], {
                "colo": "STL", "city": "Beardstown", "country": "US", "asn": "10971",
                "clientIp": "198.51.100.10", "httpProtocol": "2",
            })
            self.assertEqual(data["done"]["unloadedCount"], 4)
            self.assertAlmostEqual(data["done"]["unloadedMedian"], 13.0)
            self.assertAlmostEqual(data["done"]["unloadedJitter"], 10.0 / 3.0, places=3)
            self.assertEqual(data["done"]["downloadTableLen"], 2)
            self.assertEqual(data["done"]["downloadTier0"], {
                "bytes": 100000, "label": "100 kB", "count": 9, "total": 9, "points": [], "p90": None,
            })
            self.assertEqual(data["done"]["downloadTier1Count"], 2)
            self.assertEqual(data["done"]["uploadTableLen"], 1)
            self.assertEqual(data["done"]["uploadTier0"]["count"], 2)
            self.assertEqual(data["done"]["uploadTier0"]["total"], 3)
            self.assertAlmostEqual(data["done"]["uploadTier0"]["p90"], 20.0)
            self.assertEqual(data["done"]["uploadSpeedText"], "20.0 Mbps")
            self.assertEqual(data["done"]["downloadSpeedText"], "76.0 Mbps")
            self.assertEqual(data["afterDownloadNote"], "blocked")
            self.assertEqual(data["done"]["rampNote"], "limit")
            self.assertGreaterEqual(data["done"]["loadedDownCount"], 1)
            self.assertGreaterEqual(data["done"]["loadedUpCount"], 1)
            self.assertEqual(data["afterLinkReset"], {
                "state": "idle", "download": None, "upload": None, "server": None, "rampNote": "",
            })
            self.assertEqual(data["afterCancel"], "cancelled")

            calls = (root / "calls").read_text(encoding="utf-8").splitlines()
            self.assertIn("lat:5", calls)
            self.assertIn("down:100000:10", calls)
            self.assertIn("down:1000000:2", calls)
            self.assertIn("down:100000000:3", calls)
            self.assertNotIn("down:25000000:2", calls)
            self.assertEqual(calls.count("up:100000"), 3)
            self.assertEqual(calls.count("up:1000000"), 2)
            self.assertNotIn("up:10000000", calls)

    def test_speed_test_view_renders_empty_and_populated_states(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "shell"
            root.mkdir()
            (root.parent / "i18n").symlink_to(ROOT / "i18n", target_is_directory=True)
            (root.parent / "themes").symlink_to(ROOT / "themes", target_is_directory=True)
            for name in ("core", "ui"):
                (root / name).symlink_to(ROOT / "shell" / name, target_is_directory=True)
            (root / "shell.qml").write_text(SPEED_VIEW_PROBE, encoding="utf-8")
            env = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QPA_PLATFORMTHEME": "generic",
                   "QT_QUICK_BACKEND": "software", "XDG_RUNTIME_DIR": directory,
                   "XDG_CACHE_HOME": directory, "XDG_CONFIG_HOME": directory}
            env.pop("WAYLAND_DISPLAY", None)
            result = subprocess.run(  # noqa: S603 - resolved Quickshell and fixed local view probe
                [QS, "-p", str(root / "shell.qml"), "--no-color"],
                env=env, capture_output=True, text=True, timeout=15,
            )
            output = result.stdout + result.stderr
            self.assertEqual(result.returncode, 0, output)
            for error in ("ReferenceError", "TypeError", "Binding loop", "Unable to assign", "WARN"):
                self.assertNotIn(error, output)
            payload = next(line.split("VIEW_RESULT ", 1)[1] for line in output.splitlines() if "VIEW_RESULT " in line)
            actual = json.loads(payload)
            self.assertTrue(actual["emptyHasDash"])
            self.assertTrue(actual["populatedHasSpeed"])
            self.assertTrue(actual["populatedHasServer"])
            self.assertTrue(actual["locationWithoutColoShowsDash"])
            self.assertTrue(actual["emptyRowP90"])
            self.assertTrue(actual["allPlainText"])
            self.assertFalse(actual["emptyHasRampNote"])
            self.assertTrue(actual["blockedNoteBelowTable"])
            self.assertTrue(actual["limitNoteVisible"])
            self.assertLess(actual["desktopHeight"], 760)
            self.assertGreater(actual["compactHeight"], actual["desktopHeight"])


FAKE_CURL_PROCESS = r"""
from pathlib import Path
import sys
import time

root = Path(sys.argv[0]).parent
args = sys.argv[1:]
assert args[0] == "-q", args
assert args[1] == "-4", args
assert args[args.index("--interface") + 1] == "if!wlan0", args
assert args[args.index("--noproxy") + 1] == "*", args
assert args[args.index("--proto") + 1] == "=https", args

if (root / "slow").exists() and (root / "slow").read_text().strip() == "1":
    time.sleep(5)
    sys.exit(0)

calls = root / "calls"
urls = [arg for arg in args if arg.startswith("https://speed.cloudflare.com/")]
assert urls, args

def timing(values):
    print(f"speed-timing {values}")

if urls[0] == "https://speed.cloudflare.com/__down?bytes=0":
    with calls.open("a") as log:
        print(f"lat:{len(urls)}", file=log)
    if len(urls) == 1:
        assert "-D" not in args, args
        timing("200 0.010 0.011 0.040 0.041 0")
    else:
        assert args[args.index("-D") + 1] == "-", args
        print("HTTP/2 200\r\ncf-meta-ip: 198.51.100.10\r\ncf-meta-colo: STL\r\n"
              "colo: STL\r\ncity: Beardstown\r\ncountry: US\r\nasn: 10971\r\n\r")
        timing("200 0.050 0.051 0.500 0.501 0 2")
        timing("200 0.000 0.001 0.010 0.011 0")
        timing("200 0.000 0.001 0.014 0.015 0")
        timing("200 0.000 0.001 0.012 0.013 0")
        timing("200 0.000 0.001 0.016 0.017 0")
elif urls[0].startswith("https://speed.cloudflare.com/__down?bytes="):
    size = int(urls[0].split("bytes=", 1)[1])
    with calls.open("a") as log:
        print(f"down:{size}:{len(urls)}", file=log)
    time.sleep(0.18)
    if size == 100000:
        timing("200 0.010 0.011 0.020 2.020 0")
        for _ in range(9):
            timing("200 0.000 0.001 0.010 0.015 0")
    elif size == 1000000:
        timing("200 0.000 0.001 0.010 0.110 0")
        timing("200 0.000 0.001 0.010 0.210 0")
    elif size == 100000000:
        timing("403 0.000 0.001 0.010 0.110 22")
        timing("503 0.000 0.001 0.010 0.110 22")
        timing("200 0.000 0.001 0.010 0.110 18")
        sys.exit(18)
elif urls == ["https://speed.cloudflare.com/__up"]:
    cl_header = next(arg for arg in args if arg.startswith("Content-Length: "))
    expected_len = int(cl_header.split(": ", 1)[1])
    body = sys.stdin.read()
    assert len(body) == expected_len, (len(body), expected_len)
    with calls.open("a") as log:
        print(f"up:{expected_len}", file=log)
    up_count = sum(1 for line in calls.read_text().splitlines() if line == f"up:{expected_len}")
    time.sleep(0.18)
    if expected_len == 1000000:
        timing("429 0.000 0.010 0.020 0.030 22")
        sys.exit(22)
    elif up_count == 1:
        timing("200 0.000 0.010 0.020 0.050 0")
    elif up_count == 2:
        timing("403 0.000 0.010 0.020 0.030 22")
        sys.exit(22)
    else:
        timing("200 0.000 0.010 0.014 0.015 0")
else:
    raise AssertionError(f"Unexpected URLs: {urls}")
"""

SPEED_ENGINE_PROBE = """
import QtQuick
import Quickshell
import Quickshell.Io

ShellRoot {
    FileView {
        id: slowFlag
        path: SLOW_MARKER
        printErrors: false
    }

    TestSpeed {
        id: speed
        ifname: "wlan0"
        linkKey: "wlan0/192.168.1.20/192.168.1.1"
        unloadedCount: 4
        loadedIntervalMs: 40
        property string afterDownloadNote: ""
        onStateChanged: {
            if (state === "upload")
                afterDownloadNote = speed.rampNote;
        }
        downloadRamp: [
            {bytes: 100000, count: 10, warmup: 1},
            {bytes: 1000000, count: 2, warmup: 0},
            {bytes: 100000000, count: 3, warmup: 0},
            {bytes: 25000000, count: 2, warmup: 0}
        ]
        uploadRamp: [
            {bytes: 100000, count: 3, warmup: 0},
            {bytes: 1000000, count: 2, warmup: 0},
            {bytes: 10000000, count: 2, warmup: 0}
        ]
    }

    Timer {
        running: true
        repeat: true
        interval: 40
        property int step: 0
        property int ticks: 0
        property int idleTicks: 0
        property var doneSnapshot: null
        property var resetSnapshot: null
        property bool beforeStartCalls: false

        onTriggered: {
            if (++ticks > 220) {
                console.error("Speed engine test timed out at step", step, speed.state);
                Qt.exit(1);
                return;
            }
            if (step === 0) {
                if (++idleTicks < 4)
                    return;
                beforeStartCalls = speed.running || speed.state !== "idle";
                speed.start();
                step = 1;
            } else if (step === 1) {
                if (speed.state !== "done")
                    return;
                doneSnapshot = {
                    state: speed.state,
                    server: speed.server,
                    unloadedCount: speed.unloadedLatency.length,
                    unloadedMedian: speed.unloadedMedianMs,
                    unloadedJitter: speed.unloadedJitterMs,
                    downloadTableLen: speed.downloadTable.length,
                    downloadTier0: speed.downloadTable[0],
                    downloadTier1Count: speed.downloadTable[1]?.count ?? -1,
                    uploadTableLen: speed.uploadTable.length,
                    uploadTier0: speed.uploadTable[0],
                    downloadSpeedText: speed.downloadSpeedText,
                    uploadSpeedText: speed.uploadSpeedText,
                    rampNote: speed.rampNote,
                    loadedDownCount: speed.downloadLatency.length,
                    loadedUpCount: speed.uploadLatency.length
                };
                speed.linkKey = "eth0/10.0.0.2/10.0.0.1";
                resetSnapshot = {
                    state: speed.state,
                    download: speed.downloadMbps,
                    upload: speed.uploadMbps,
                    server: speed.server,
                    rampNote: speed.rampNote
                };
                slowFlag.setText("1");
                idleTicks = 0;
                step = 2;
            } else if (step === 2) {
                if (++idleTicks < 3)
                    return;
                speed.start();
                step = 3;
            } else if (step === 3) {
                if (!speed.running)
                    return;
                speed.cancel();
                console.log("SPEED_RESULT " + JSON.stringify({
                    beforeStartCalls: beforeStartCalls,
                    afterDownloadNote: speed.afterDownloadNote,
                    done: doneSnapshot,
                    afterLinkReset: resetSnapshot,
                    afterCancel: speed.state
                }));
                Qt.quit();
            }
        }
    }
}
"""

SPEED_VIEW_PROBE = """
import QtQuick
import Quickshell
import qs.core

ShellRoot {
    QtObject {
        id: mockSpeed
        property string state: "idle"
        property string errorKey: ""
        property string rampNote: ""
        property bool running: false
        property bool canStart: true
        property var displayedDownloadMbps: null
        property var displayedUploadMbps: null
        property var downloadMbps: null
        property var uploadMbps: null
        property int downloadScaleMax: 100
        property int uploadScaleMax: 100
        property var unloadedMedianMs: null
        property var unloadedJitterMs: null
        property var downloadLatencyMedianMs: null
        property var downloadLatencyJitterMs: null
        property var uploadLatencyMedianMs: null
        property var uploadLatencyJitterMs: null
        property var downloadTable: []
        property var uploadTable: []
        property var server: null
        function start() {}
        function cancel() {}
    }

    Window {
        visible: true
        width: 1280
        height: 800

        SpeedTestView {
            id: view
            width: 880
            speedTest: mockSpeed
            title: "Mi Red"
            ifname: "wlan0"
        }
    }

    function allTexts(item) {
        let out = [];
        if (item.text !== undefined && item.textFormat !== undefined)
            out.push(item);
        for (const child of item.children || [])
            out = out.concat(allTexts(child));
        return out;
    }

    Timer {
        interval: 80
        repeat: true
        running: true
        property int phase: 0
        property bool emptyHasDash: false
        property bool populatedHasSpeed: false
        property bool populatedHasServer: false
        property bool emptyRowP90: false
        property bool allPlainText: false
        property bool emptyHasRampNote: false
        property bool blockedNoteBelowTable: false
        property real desktopHeight: 0

        onTriggered: {
            if (phase === 0) {
                const emptyTexts = allTexts(view);
                emptyHasDash = emptyTexts.some(t => t.text === "—");
                emptyHasRampNote = emptyTexts.some(t => t.visible && (t.text === I18n.t("network.speed_ramp_blocked")
                    || t.text === I18n.t("network.speed_ramp_limit")));
                mockSpeed.state = "done";
                mockSpeed.rampNote = "blocked";
                mockSpeed.displayedDownloadMbps = 480;
                mockSpeed.downloadMbps = 480;
                mockSpeed.downloadScaleMax = 500;
                mockSpeed.displayedUploadMbps = 95.5;
                mockSpeed.uploadMbps = 95.5;
                mockSpeed.uploadScaleMax = 100;
                mockSpeed.unloadedMedianMs = 12.4;
                mockSpeed.unloadedJitterMs = 1.8;
                mockSpeed.downloadLatencyMedianMs = 28.5;
                mockSpeed.downloadLatencyJitterMs = 4.2;
                mockSpeed.uploadLatencyMedianMs = 31.0;
                mockSpeed.uploadLatencyJitterMs = 5.1;
                mockSpeed.downloadTable = [
                    {bytes: 100000, label: "100 kB", count: 9, total: 9, points: [], p90: null},
                    {bytes: 1000000, label: "1 MB", count: 8, total: 8, points: [475], p90: 475}
                ];
                mockSpeed.uploadTable = [
                    {bytes: 100000, label: "100 kB", count: 8, total: 8, points: [95.5], p90: 95.5}
                ];
                mockSpeed.server = {
                    colo: "STL", city: "Beardstown", country: "US",
                    asn: "10971", clientIp: "198.51.100.10", httpProtocol: "2"
                };
                phase = 1;
            } else if (phase === 1) {
                desktopHeight = view.implicitHeight;
                const popTexts = allTexts(view);
                populatedHasSpeed = popTexts.some(t => t.text === "480") && popTexts.some(t => t.text === "95.5");
                const location = popTexts.find(t => t.text === I18n.t("network.speed_location"));
                populatedHasServer = !!location && allTexts(location.parent).some(t => t.text === "STL")
                    && ["AS10971", "198.51.100.10", "HTTP/2"].every(value => popTexts.some(t => t.text === value));
                const shortTier = popTexts.find(t => t.text === "9/9");
                emptyRowP90 = !!shortTier && allTexts(shortTier.parent).some(t => t.text === "—");
                const blockedNote = popTexts.find(t => t.visible && t.text === I18n.t("network.speed_ramp_blocked"));
                blockedNoteBelowTable = !!blockedNote && !!shortTier
                    && blockedNote.y >= shortTier.mapToItem(blockedNote.parent, 0, shortTier.height).y;
                allPlainText = popTexts.every(t => t.textFormat === Text.PlainText);
                view.width = 500;
                mockSpeed.server = {city: "Beardstown", country: "US"};
                mockSpeed.rampNote = "limit";
                phase = 2;
            } else {
                const compactHeight = view.implicitHeight;
                const texts = allTexts(view);
                const location = texts.find(t => t.text === I18n.t("network.speed_location"));
                const locationWithoutColoShowsDash = !!location && allTexts(location.parent).some(t => t.text === "—");
                const limitNoteVisible = texts.some(t => t.visible && t.text === I18n.t("network.speed_ramp_limit")
                    && t.textFormat === Text.PlainText);
                console.log("VIEW_RESULT " + JSON.stringify({
                    emptyHasDash, populatedHasSpeed, populatedHasServer, locationWithoutColoShowsDash, emptyRowP90, allPlainText,
                    emptyHasRampNote, blockedNoteBelowTable, limitNoteVisible,
                    desktopHeight, compactHeight
                }));
                Qt.quit();
            }
        }
    }
}
"""


if __name__ == "__main__":
    unittest.main()
