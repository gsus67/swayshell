"""Installer window: file protocol, text fallback of install.sh and a QML probe."""
import json
import os
import pty
import re
import runpy
import select
import shutil
import signal
import socket
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tests.unit.profile_env import isolate_profile, isolated_environment

sys.path.insert(0, str(ROOT / "lib"))
HELPER = runpy.run_path(str(ROOT / "scripts/installer_ui.py"))
from tests.unit.probe_process import popen_in_group, read_line, run_in_group
from tests.unit.qml_source import block_end

CATALOG = {
    "lang": "es", "theme": "eleven", "ttyLogin": True,
    "themes": [{"id": "eleven"}, {"id": "other"}],
    "modules": [{"id": "on", "enabled": True}, {"id": "off", "enabled": False}],
    "optional": [{"id": "btop"}, {"id": "gvfs thunar"}],
}


class InstallerProtocolTests(unittest.TestCase):
    def setUp(self):
        isolate_profile(self)
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.directory = Path(temporary.name)

    def state(self):
        return json.loads((self.directory / "state.json").read_text(encoding="utf-8"))

    def helper(self, *args, **env):
        return subprocess.run(  # noqa: S603 - bundled helper under test
            [sys.executable, "-B", str(ROOT / "scripts/installer_ui.py"), *args],
            env={**os.environ, **env}, capture_output=True, text=True, check=False, timeout=15,
        )

    def test_state_is_replaced_atomically_and_tracks_progress(self):
        HELPER["update"](self.directory, "assistant", "done", phase="install")
        first = (self.directory / "state.json").stat().st_ino
        HELPER["update"](self.directory, "dependencies", "running")
        self.assertNotEqual((self.directory / "state.json").stat().st_ino, first)
        self.assertEqual(self.state()["percent"], 30)
        self.assertEqual(sorted(path.name for path in self.directory.iterdir()), [".lock", "state.json"])
        HELPER["update"](self.directory, phase="error", error="1")
        self.assertEqual(self.state()["steps"]["dependencies"], "error")
        HELPER["update"](self.directory, phase="done")
        self.assertEqual(self.state()["percent"], 100)

    def test_answers_are_validated_against_the_catalog(self):
        resolve = HELPER["resolve_answers"]
        # Nothing valid: never an installation, and no optional package nor console login.
        defaults = resolve({}, CATALOG)
        self.assertEqual(defaults, {
            "action": "cancel", "lang": "es", "theme": "", "tty": "0",
            "optional": "", "enable": "", "disable": "",
        })
        for invalid in (None, [], "install", {"action": "Install"}, {"action": True}, {"action": "bogus"}):
            self.assertEqual(resolve(invalid, CATALOG)["action"], "cancel", invalid)
        self.assertEqual(resolve({"action": "install"}, CATALOG),
                         {**defaults, "action": "install"})
        hostile = {"action": "install", "lang": "$(id)", "theme": "; rm -rf ~", "optional": ["x"],
                   "modules": {"--help": True, "on": "no"}, "ttyLogin": "yes"}
        self.assertEqual(resolve(hostile, CATALOG), {**defaults, "action": "install"})
        chosen = {"action": "install", "lang": "en", "theme": "other",
                  "modules": {"on": False, "off": True}, "optional": ["btop"], "ttyLogin": True}
        self.assertEqual(resolve(chosen, CATALOG), {
            "action": "install", "lang": "en", "theme": "other", "tty": "1",
            "optional": "btop", "enable": "off", "disable": "on",
        })

    def test_waiting_gives_up_on_timeout_and_notices_a_closed_window(self):
        wait = HELPER["wait_answers"]
        self.assertIsNone(wait(self.directory, CATALOG, lambda: False, 60))
        # No answer in time is not an installation with defaults.
        self.assertIsNone(wait(self.directory, CATALOG, lambda: True, 0))
        HELPER["atomic_json"](self.directory / "answers.json", {"action": "cancel"})
        self.assertEqual(wait(self.directory, CATALOG, lambda: False, 60)["action"], "cancel")
        HELPER["atomic_json"](self.directory / "answers.json", {"action": "install"})
        self.assertEqual(wait(self.directory, CATALOG, lambda: True, 0)["action"], "install")
        (self.directory / "answers.json").write_text("not json", encoding="utf-8")
        self.assertEqual(wait(self.directory, CATALOG, lambda: True, 0)["action"], "cancel")

    def test_answers_are_consumed_once_and_waiting_again_is_harmless(self):
        wait = HELPER["wait_answers"]
        HELPER["atomic_json"](self.directory / "answers.json", {"action": "install"})
        self.assertEqual(wait(self.directory, CATALOG, lambda: True, 0)["action"], "install")
        self.assertFalse((self.directory / "answers.json").exists())
        # Waiting a second time finds nothing (and the missing file breaks nothing).
        self.assertIsNone(wait(self.directory, CATALOG, lambda: True, 0))
        self.assertIsNone(wait(self.directory, CATALOG, lambda: False, 60))
        HELPER["atomic_json"](self.directory / "catalog.json", CATALOG)
        HELPER["atomic_json"](self.directory / "answers.json", {"action": "install"})
        timeout = {"SWAYSHELL_INSTALLER_TIMEOUT": "0"}
        for expected in (0, 3):
            result = self.helper("wait", str(self.directory), str(os.getpid()), **timeout)
            self.assertEqual(result.returncode, expected, result.stderr)

    def test_the_answer_timeout_only_accepts_finite_numbers_of_zero_or_more(self):
        default = HELPER["ANSWER_TIMEOUT"]
        for value, expected in (("0", 0), ("2.5", 2.5), ("nan", default), ("inf", default), ("-inf", default),
                                ("-1", default), ("1e999", default), ("soon", default), ("", default)):
            with self.subTest(value=value), mock.patch.dict(os.environ, {"SWAYSHELL_INSTALLER_TIMEOUT": value}):
                self.assertEqual(HELPER["answer_timeout"](), expected)
        with mock.patch.dict(os.environ):
            os.environ.pop("SWAYSHELL_INSTALLER_TIMEOUT", None)
            self.assertEqual(HELPER["answer_timeout"](), default)

    def test_a_window_that_ignores_the_request_is_forced_to_end_without_an_exception(self):
        code = "import signal, sys, time\nsignal.signal(signal.SIGTERM, signal.SIG_IGN)\nprint('ready', flush=True)\ntime.sleep(60)\n"
        for name in ("stop_window", "close_window"):
            with self.subTest(name=name), popen_in_group(
                [sys.executable, "-c", code], stdout=subprocess.PIPE,
            ) as window:
                self.assertEqual(read_line(window.stdout, timeout=30), b"ready\n")
                result = HELPER[name](window, 0.3)
                self.assertIsNotNone(window.poll())
                if name == "close_window":
                    self.assertEqual(result, window.returncode)

    def test_warnings_are_published_once_and_kept_until_the_end(self):
        HELPER["update"](self.directory, phase="install")
        for warning in ("first", "first", "second"):
            self.assertEqual(self.helper("warn", str(self.directory), warning).returncode, 0)
        HELPER["update"](self.directory, phase="done", log=["line"])
        self.assertEqual(self.state()["warnings"], ["first", "second"])

    def test_wait_command_reports_answers_timeout_and_closed_window(self):
        HELPER["atomic_json"](self.directory / "catalog.json", CATALOG)
        timeout = {"SWAYSHELL_INSTALLER_TIMEOUT": "0"}
        self.assertEqual(self.helper("wait", str(self.directory), str(os.getpid()), **timeout).returncode, 3)
        HELPER["atomic_json"](self.directory / "answers.json", {"action": "install"})
        result = self.helper("wait", str(self.directory), str(os.getpid()), **timeout)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("action=install\n", result.stdout)
        self.assertIn("optional=\n", result.stdout)
        with popen_in_group([sys.executable, "-c", ""]) as finished:
            finished.wait(timeout=30)
        self.assertEqual(self.helper("wait", str(self.directory), str(finished.pid)).returncode, 3)

    def test_wait_command_without_a_usable_catalog_ends_with_a_clear_error(self):
        # With an answer waiting, the missing catalog used to reach resolve_answers as a KeyError.
        HELPER["atomic_json"](self.directory / "answers.json", {"action": "install"})
        timeout = {"SWAYSHELL_INSTALLER_TIMEOUT": "0"}
        incomplete = {key: value for key, value in CATALOG.items() if key != "themes"}
        for content in (None, "not json", [], {}, incomplete):
            catalog = self.directory / "catalog.json"
            catalog.unlink(missing_ok=True)
            if isinstance(content, str):
                catalog.write_text(content, encoding="utf-8")
            elif content is not None:
                HELPER["atomic_json"](catalog, content)
            with self.subTest(content=content):
                result = self.helper("wait", str(self.directory), str(os.getpid()), **timeout)
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertNotIn("Traceback", result.stderr)
                self.assertIn(str(catalog), result.stderr)
                self.assertEqual(result.stdout, "")
        self.assertIsNone(HELPER["read_catalog"](self.directory))
        HELPER["atomic_json"](self.directory / "catalog.json", CATALOG)
        self.assertEqual(HELPER["read_catalog"](self.directory), CATALOG)

    def test_a_catalog_with_the_wrong_types_is_not_usable(self):
        # None of these is a catalog the installer writes. With the answers used here (only
        # "install") the former code failed with a TypeError or a KeyError in resolve_answers for
        # the themes, modules and optional cases and for a module id that is a list; the others
        # (lang="fr", lang as a list, theme=5, enabled=1, a theme id 5, ttyLogin="yes") did not
        # fail but kept a value the window cannot use, and a line break in lang (always printed) or
        # in an id an answer selects put extra lines in the output.
        def changed(**fields):
            return {**CATALOG, **fields}

        cases = {
            "themes is a number": changed(themes=5),
            "themes is text": changed(themes="eleven"),
            "a theme is text": changed(themes=["eleven"]),
            "a theme without id": changed(themes=[{}]),
            "a theme id that is not text": changed(themes=[{"id": 5}]),
            "a theme id with a line break": changed(themes=[{"id": "a\nb"}]),
            "modules is null": changed(modules=None),
            "a module without enabled": changed(modules=[{"id": "m"}]),
            "a module enabled that is not a boolean": changed(modules=[{"id": "m", "enabled": 1}]),
            "a module id that is not text": changed(modules=[{"id": ["m"], "enabled": True}]),
            "optional is an object": changed(optional={"id": "btop"}),
            "an optional without id": changed(optional=[{"name": "x"}]),
            "an optional id with a line break": changed(optional=[{"id": "x\ny=z"}]),
            "lang is not supported": changed(lang="fr"),
            "lang that is not text": changed(lang=["es"]),
            "lang with a line break": changed(lang="es\ninstall=1"),
            "theme that is not text": changed(theme=5),
            "ttyLogin that is not a boolean": changed(ttyLogin="yes"),
        }
        catalog = self.directory / "catalog.json"
        HELPER["atomic_json"](self.directory / "answers.json", {"action": "install"})
        for name, content in cases.items():
            HELPER["atomic_json"](catalog, content)
            with self.subTest(name):
                self.assertIsNone(HELPER["read_catalog"](self.directory))
                result = self.helper("wait", str(self.directory), str(os.getpid()),
                                     SWAYSHELL_INSTALLER_TIMEOUT="0")
                self.assertEqual(result.returncode, 1, result.stderr)
                self.assertNotIn("Traceback", result.stderr)
                self.assertEqual(result.stdout, "")
        # What is valid stays valid: no module, no package, an empty theme and the other language.
        for content in (CATALOG, changed(lang="en", theme="", themes=[], modules=[], optional=[], ttyLogin=False)):
            HELPER["atomic_json"](catalog, content)
            self.assertEqual(HELPER["read_catalog"](self.directory), content)

    def test_the_catalog_the_installer_writes_passes_the_validation(self):
        config = self.directory / "config"
        result = self.helper("catalog", str(self.directory), "--optional", "gvfs thunar|Thunar + GVfs|install.optional_thunar",
                             "--required", "bwrap|bubblewrap", XDG_CONFIG_HOME=str(config))
        self.assertEqual(result.returncode, 0, result.stderr)
        written = json.loads((self.directory / "catalog.json").read_text(encoding="utf-8"))
        self.assertEqual(HELPER["read_catalog"](self.directory), written)
        self.assertTrue(written["themes"] and written["modules"] and written["optional"])
        # Also without a configuration and with the console login on.
        result = self.helper("catalog", str(self.directory), "--tty-login", XDG_CONFIG_HOME=str(config))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIs(HELPER["read_catalog"](self.directory)["ttyLogin"], True)

    def test_a_catalog_written_from_a_theme_name_with_a_line_break_is_usable(self):
        # validate_config accepts any text as the theme name; the catalog keeps it in "theme", which
        # is only compared with the answer and never printed, so `wait` must still work.
        config = self.directory / "config"
        (config / "swayshell").mkdir(parents=True)
        (config / "swayshell/config.json").write_text(json.dumps({"theme": {"name": "a\nb"}}), encoding="utf-8")
        environment = {"XDG_CONFIG_HOME": str(config)}
        result = self.helper("catalog", str(self.directory), **environment)
        self.assertEqual(result.returncode, 0, result.stderr)
        written = json.loads((self.directory / "catalog.json").read_text(encoding="utf-8"))
        self.assertEqual(written["theme"], "a\nb")
        self.assertEqual(HELPER["read_catalog"](self.directory), written)
        HELPER["atomic_json"](self.directory / "answers.json", {"action": "install", "theme": "a\nb"})
        result = self.helper("wait", str(self.directory), str(os.getpid()), SWAYSHELL_INSTALLER_TIMEOUT="0")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        self.assertIn("action=install\n", result.stdout)
        # The line break of the name is not in the output: one `key=value` per line, theme unchanged.
        self.assertTrue(all(re.fullmatch(r"[a-z]+=[^\n]*", line) for line in result.stdout.splitlines()), result.stdout)
        self.assertIn("theme=\n", result.stdout)

    def test_relay_keeps_a_private_log_and_refuses_links(self):
        source, sink = os.pipe()
        copy, output = os.pipe()
        for descriptor in (source, copy, output):
            self.addCleanup(os.close, descriptor)
        os.write(sink, b"one\n\x1b[1mtwo\x1b[0m\r\n")
        os.close(sink)
        log = self.directory / "install.log"
        HELPER["relay"](self.directory, log, source=source, output=output)
        self.assertEqual(stat.S_IMODE(log.stat().st_mode), 0o600)
        self.assertIn(b"two", os.read(copy, 4096))
        self.assertEqual(self.state()["log"], ["one", "two"])
        # An existing log with other permissions is made private again.
        log.chmod(0o644)
        again, sink = os.pipe()
        self.addCleanup(os.close, again)
        os.write(sink, b"three\n")
        os.close(sink)
        HELPER["relay"](self.directory, log, source=again, output=output)
        self.assertEqual(stat.S_IMODE(log.stat().st_mode), 0o600)
        # Each run adds a header and its output after the earlier ones: a failed install is not lost.
        content = log.read_bytes().decode("utf-8")
        headers = re.findall(r"^=== [^\n]+ ===\n", content, re.MULTILINE)
        self.assertEqual(len(headers), 2, content)
        self.assertEqual(content, f"{headers[0]}one\n\x1b[1mtwo\x1b[0m\r\n\n{headers[1]}three\n")

    def test_relay_log_keeps_the_previous_run_when_it_grows_too_big(self):
        log = self.directory / "install.log"
        old = b"x" * (HELPER["LOG_LIMIT"] + 1)
        log.write_bytes(old)
        source, sink = os.pipe()
        copy, output = os.pipe()
        for descriptor in (source, copy, output):
            self.addCleanup(os.close, descriptor)
        os.write(sink, b"new run\n")
        os.close(sink)
        HELPER["relay"](self.directory, log, source=source, output=output)
        self.assertEqual((self.directory / "install.log.1").read_bytes(), old)
        self.assertRegex(log.read_text(encoding="utf-8"), r"\A=== [^\n]+ ===\nnew run\n\Z")
        self.assertEqual(stat.S_IMODE(log.stat().st_mode), 0o600)

    def test_relay_log_never_follows_a_link_when_rotating_or_appending(self):
        target = self.directory / "target"
        target.write_bytes(b"x" * (HELPER["LOG_LIMIT"] + 1))
        log = self.directory / "install.log"
        log.symlink_to(target)
        source, sink = os.pipe()
        copy, output = os.pipe()
        for descriptor in (source, copy, output):
            self.addCleanup(os.close, descriptor)
        os.write(sink, b"still copied\n")
        os.close(sink)
        HELPER["relay"](self.directory, log, source=source, output=output)
        self.assertTrue(log.is_symlink())
        self.assertEqual(target.read_bytes(), b"x" * (HELPER["LOG_LIMIT"] + 1))
        self.assertFalse((self.directory / "install.log.1").exists())
        self.assertEqual(os.read(copy, 4096), b"still copied\n")

    def test_relay_goes_on_when_the_log_cannot_be_used(self):
        log = self.directory / "install.log"
        link = self.directory / "link"
        link.symlink_to(log)
        for path in (link, self.directory / "missing/install.log"):
            source, sink = os.pipe()
            copy, output = os.pipe()
            for descriptor in (source, copy, output):
                self.addCleanup(os.close, descriptor)
            os.write(sink, b"still copied\n")
            os.close(sink)
            HELPER["relay"](self.directory, path, source=source, output=output)
            self.assertEqual(os.read(copy, 4096), b"still copied\n")
            self.assertEqual(self.state()["log"], ["still copied"])
        self.assertFalse(log.exists())

    def test_catalog_skips_essential_modules_and_keeps_package_groups(self):
        catalog = HELPER["build_catalog"](self.directory, ["gvfs thunar|Thunar + GVfs|install.optional_thunar"])
        self.assertNotIn("settings", [item["id"] for item in catalog["modules"]])
        self.assertIn(catalog["theme"], [item["id"] for item in catalog["themes"]])
        self.assertEqual(catalog["optional"],
                         [{"id": "gvfs thunar", "name": "Thunar + GVfs", "reason": "install.optional_thunar"}])
        self.assertEqual(catalog["required"], [])

    def test_catalog_does_not_offer_retired_modules(self):
        # A retired module (about) keeps its folder; if the window offered it and it were ticked,
        # `swayshellctl enable` would reject the whole list (#469).
        from swayshell.config import RETIRED_MODULES
        ids = [item["id"] for item in HELPER["build_catalog"](self.directory)["modules"]]
        self.assertTrue(ids)
        self.assertEqual(set(ids) & RETIRED_MODULES, set())
        self.assertNotIn("about", ids)

    def test_catalog_drops_the_alpha_of_a_theme_base_and_keeps_its_rgb(self):
        # A theme base may be #RRGGBB or #AARRGGBB (docs/TEMAS.md); the window needs #RRGGBB, so the
        # alpha is dropped, not read as part of the colour (#e6000000 must not come out red).
        catalog = HELPER["build_catalog"](self.directory)
        themes = {item["id"]: item for item in catalog["themes"]}
        bundled = json.loads((ROOT / "themes/retro-terminal.json").read_text(encoding="utf-8"))
        self.assertEqual(bundled["base"], "#e6000000")
        self.assertEqual(themes["retro-terminal"]["base"], "#000000")
        for item in catalog["themes"]:
            for key in ("base", "surface", "text", "muted", "accent", "critical"):
                self.assertRegex(item[key], r"^#[0-9a-fA-F]{6}$", (item["id"], key))
        plain = {**bundled, "base": "#123abc"}
        alpha = {**plain, "base": "#80123ABC"}
        (self.directory / "themes").mkdir()
        for name, data in (("plain-base", plain), ("alpha-base", alpha)):
            (self.directory / "themes" / f"{name}.json").write_text(json.dumps(data), encoding="utf-8")
        themes = {item["id"]: item for item in HELPER["build_catalog"](self.directory)["themes"]}
        self.assertEqual(themes["plain-base"]["base"], "#123abc")
        self.assertEqual(themes["alpha-base"]["base"], "#123ABC")

    def test_window_language_follows_the_same_priority_as_the_installer(self):
        # LC_ALL > LC_MESSAGES > LANG, an empty value counts as unset, as in install.sh (system_language).
        cases = (({"LC_ALL": "en", "LANG": "es_ES.UTF-8"}, "en"),
                 ({"LC_ALL": "es_ES.UTF-8", "LANG": "en_US.UTF-8"}, "es"),
                 ({"LC_MESSAGES": "en_US.UTF-8", "LANG": "es_ES.UTF-8"}, "en"),
                 ({"LC_ALL": "", "LC_MESSAGES": "", "LANG": "en_US.UTF-8"}, "en"),
                 ({"LC_ALL": "en@euro", "LC_MESSAGES": "es", "LANG": "es"}, "en"),
                 ({"LC_ALL": "C", "LANG": "en_US.UTF-8"}, "es"),
                 ({"LANG": "es_ES.UTF-8"}, "es"))
        for variables, expected in cases:
            with self.subTest(variables=variables), mock.patch.dict(os.environ, clear=False):
                for name in ("LC_ALL", "LC_MESSAGES", "LANG"):
                    os.environ.pop(name, None)
                os.environ.update(variables)
                # No config.json in the directory: the system language decides.
                self.assertEqual(HELPER["build_catalog"](self.directory)["lang"], expected)
        # The saved language still wins over the system language.
        (self.directory / "config.json").write_text('{"lang": "es"}', encoding="utf-8")
        with mock.patch.dict(os.environ, {"LC_ALL": "en", "LANG": "en_US.UTF-8"}):
            self.assertEqual(HELPER["build_catalog"](self.directory)["lang"], "es")

    def test_window_text_scale_is_read_from_config_json_and_is_one_hundred_before_it_exists(self):
        # No config.json (a first install), or one that does not declare it: the window looks as it always did.
        self.assertEqual(HELPER["build_catalog"](self.directory)["textScale"], 100)
        config = self.directory / "config.json"
        for raw, expected in (('{"lang": "es"}', 100), ('{"textScale": null}', 100), ('{"textScale": 99}', 100),
                              ('{"textScale": "130"}', 100), ('{"textScale": true}', 100),
                              ('{"textScale": 130.0}', 100), ('{"textScale": 115}', 115),
                              ('{"textScale": 130}', 130), ('{"textScale": 150}', 150)):
            with self.subTest(config=raw):
                config.write_text(raw, encoding="utf-8")
                self.assertEqual(HELPER["build_catalog"](self.directory)["textScale"], expected)

    def test_window_scales_its_sizes_from_the_catalog_and_keeps_none_fixed(self):
        source = (ROOT / "shell/installer/installer.qml").read_text(encoding="utf-8")
        self.assertIn("catalog.textScale", source)
        self.assertIn("function sz(", source)
        # Every font and the window itself go through the scale: no literal pixel size is left.
        self.assertEqual(re.findall(r"font\.pixelSize:\s*\d", source), [])
        self.assertIn("implicitWidth: root.fit(720,", source)
        self.assertIn("implicitHeight: root.fit(520,", source)
        # The theme card, its miniature, the switch and the heading spacing grow with the text as well, so the
        # label that grows to 18 px at 150 % is not elided, and the progress shine uses the real bar width.
        self.assertIn("width: root.sz(148)", source)
        self.assertIn("height: Math.max(root.sz(92), root.sz(68) + themeLabel.implicitHeight + 8)", source)
        self.assertIn("width: root.sz(34)", source)
        self.assertIn("height: root.sz(18)", source)
        self.assertIn("topPadding: root.sz(6)", source)
        self.assertIn("to: progressTrack.width", source)
        self.assertIn("y: (track.height - height) / 2", source)
        self.assertNotIn("root.sz(680)", source)
        self.assertNotIn("width: 148", source)
        self.assertNotIn("width: 34\n", source)

    def test_catalog_lists_the_required_packages_without_making_them_selectable(self):
        catalog = HELPER["build_catalog"](self.directory, required=["papirus|papirus-icon-theme", "foot|foot", "bad"])
        self.assertEqual(catalog["required"], [{"id": "papirus", "name": "papirus-icon-theme"},
                                               {"id": "foot", "name": "foot"}])
        # The answers can neither add nor remove them.
        answers = HELPER["resolve_answers"]({"action": "install", "optional": ["papirus"]}, catalog)
        self.assertEqual(answers["optional"], "")
        result = self.helper("catalog", str(self.directory), "--required", "bwrap|bubblewrap",
                             XDG_CONFIG_HOME=str(self.directory / "config"))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads((self.directory / "catalog.json").read_text())["required"],
                         [{"id": "bwrap", "name": "bubblewrap"}])
        self.assertIn("installer.required", (ROOT / "shell/installer/installer.qml").read_text())


class InstallScriptWindowTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.home = Path(temporary.name)
        self.runtime = self.home / "runtime"
        self.runtime.mkdir(mode=0o700)
        self.tools = self.home / "bin"
        self.tools.mkdir()
        self.config = self.home / "config"
        self.env = {
            **isolated_environment(self.home, self.runtime), "SHELL": "/bin/bash", "LANG": "es_ES.UTF-8",
            "XDG_CONFIG_HOME": str(self.config), "XDG_STATE_HOME": str(self.home / "state"),
            "XDG_CACHE_HOME": str(self.home / "cache"),
            "PATH": f"{self.tools}{os.pathsep}{os.defpath}",
        }
        for name in ("sway", "swaybg", "foot", "swaymsg"):
            self.executable(name, "exit 0\n")
        # No running swayshell unit; a display manager is active, so no console login question.
        # An active session target: the installer then never looks for the session script of this computer.
        self.executable("systemctl", 'case "$*" in "--user is-active --quiet sway-session.target") exit 0 ;; '
                                     '"--user is-active"*) exit 3 ;; esac\n')
        self.executable("pgrep", "exit 1\n")
        self.executable("fc-list", 'printf "Cascadia Mono NF\\nNoto Sans Symbols 2\\n"\n')
        # Never reach the real sudo from a test.
        self.executable("sudo", 'printf "%s\\n" "$*" >> "$HOME/sudo.log"\n')
        # On an Arch host the installer asks pacman about packages: not the host's database.
        self.executable("pacman", "exit 0\n")

    def executable(self, name, script):
        path = self.tools / name
        path.write_text("#!/bin/sh\n" + script, encoding="utf-8")
        path.chmod(0o700)

    def window(self, answers):
        self.executable("quickshell", (
            '[ "$1" = --version ] && exit 0\n'
            'case "$*" in *installer.qml*) ;; *) exit 1 ;; esac\n'
            'directory=$SWAYSHELL_INSTALLER_DIR\n'
            'cp "$directory/catalog.json" "$HOME/catalog.json"\n'
            f"printf '%s' '{json.dumps(answers)}' > \"$directory/answers.json\"\n"
            ': > "$directory/ready"\n'
            'i=0\n'
            'while [ "$i" -lt 600 ] && [ -d "$directory" ]; do\n'
            '  if grep -Eq \'"phase": ?"(done|error)"\' "$directory/state.json"; then\n'
            '    cp "$directory/state.json" "$HOME/final-state.json"; : > "$directory/seen"; exit 0\n'
            '  fi\n'
            '  sleep 0.1; i=$((i + 1))\n'
            'done\n'
        ))

    def silent_window(self, close=False):
        """A window that never answers: it stays open until the installer removes its directory, or closes."""
        self.executable("quickshell", (
            '[ "$1" = --version ] && exit 0\n'
            'case "$*" in *installer.qml*) ;; *) exit 1 ;; esac\n'
            'directory=$SWAYSHELL_INSTALLER_DIR\n'
            ': > "$directory/ready"\n'
            + ('exit 0\n' if close else
               'i=0\nwhile [ "$i" -lt 600 ] && [ -d "$directory" ]; do sleep 0.1; i=$((i + 1)); done\n')
        ))

    def hide_system_tools(self, *names):
        """Put a PATH in front of the system's one in which these programs do not exist."""
        shadow = self.home / "shadow"
        shadow.mkdir()
        seen = set(names)
        for directory in os.defpath.split(os.pathsep):
            if not os.path.isdir(directory):
                continue
            for entry in os.scandir(directory):
                if entry.name not in seen:
                    seen.add(entry.name)
                    (shadow / entry.name).symlink_to(os.path.join(directory, entry.name))
        self.env["PATH"] = f"{self.tools}{os.pathsep}{shadow}"

    def sudo_calls(self):
        log = self.home / "sudo.log"
        return log.read_text().splitlines() if log.exists() else []

    def assert_prompts_were_really_answered(self, output):
        self.assertIn("[S/n]", output)
        # Our reply is typed only after a prompt shows up; anything else that followed it was buffered input.
        self.assertEqual(re.findall(r"\[S/n\]\r\n(?!n\r\n)", output), [], output)

    def install_in_terminal(self, keys=b"", replies=()):
        """Run the installer in a terminal; each [S/n] prompt gets the next reply (the last one repeats)."""
        master, terminal = pty.openpty()
        self.addCleanup(os.close, master)
        output = bytearray()
        with popen_in_group([str(ROOT / "scripts/install.sh")], stdin=terminal, stdout=terminal,
                            stderr=terminal, env=self.env) as process:
            os.close(terminal)
            os.write(master, keys)
            deadline = time.monotonic() + 60
            asked = 0
            while time.monotonic() < deadline:
                if select.select([master], [], [], 0.1)[0]:
                    try:
                        chunk = os.read(master, 4096)
                    except OSError:
                        break
                    if not chunk:
                        break
                    output += chunk
                    # Count questions: the echo of an Enter leaves the answered one as the last text on screen.
                    if replies and output.count(b"[S/n]") > asked:
                        os.write(master, replies[min(asked, len(replies) - 1)])
                        asked += 1
                elif process.poll() is not None:
                    break
            process.wait(timeout=10)
        return process.returncode, output.decode("utf-8", "replace")

    def test_without_wayland_the_install_stays_in_text_mode(self):
        self.window({"action": "cancel"})
        code, output = self.install_in_terminal(replies=[b"n\n"])
        self.assertEqual(code, 0, output)
        self.assertEqual(list(self.runtime.iterdir()), [])
        sudo_log = self.home / "sudo.log"
        self.assertNotIn("-v", sudo_log.read_text().splitlines() if sudo_log.exists() else [])
        self.assertFalse((self.home / "state/swayshell/install.log").exists())

    def test_cancel_in_the_window_changes_nothing(self):
        self.env["WAYLAND_DISPLAY"] = "wayland-test"
        self.window({"action": "cancel"})
        code, output = self.install_in_terminal()
        self.assertEqual(code, 1, output)
        self.assertIn("Instalación cancelada", output)
        # Nothing is missing, so no password is asked for.
        self.assertFalse((self.home / "sudo.log").exists())
        self.assertFalse((self.config / "swayshell").exists())
        self.assertEqual(list(self.runtime.iterdir()), [])

    def test_missing_window_programs_are_only_installed_if_the_user_agrees(self):
        self.env["WAYLAND_DISPLAY"] = "wayland-test"
        self.hide_system_tools("quickshell")
        code, output = self.install_in_terminal(replies=[b"n\n"])
        self.assertIn("necesita estos programas: quickshell", output)
        # Rejected: no password is asked for, and the text install goes on (and stops at the
        # required quickshell, which is not installed either).
        self.assertNotIn("-v", self.sudo_calls())
        self.assertEqual(code, 1, output)
        self.assertIn("Instala las dependencias obligatorias", output)
        self.assertEqual(list(self.runtime.iterdir()), [])

    def test_accepting_the_window_programs_asks_for_the_password_first(self):
        self.env["WAYLAND_DISPLAY"] = "wayland-test"
        self.hide_system_tools("quickshell")
        code, output = self.install_in_terminal(replies=[b"\n", b"n\n"])
        self.assertIn("necesita estos programas: quickshell", output)
        self.assertEqual(self.sudo_calls()[0], "-v")
        # The fake sudo installs nothing, so quickshell is still missing for the text install.
        self.assertEqual(code, 1, output)
        self.assertEqual(list(self.runtime.iterdir()), [])

    def test_window_lists_the_required_packages_before_installing_anything(self):
        self.env["WAYLAND_DISPLAY"] = "wayland-test"
        # Neither the package databases nor the programs have the icon and thumbnail packages.
        self.executable("pacman", "exit 1\n")
        self.executable("rpm", "exit 1\n")
        self.window({"action": "cancel"})
        code, output = self.install_in_terminal()
        self.assertEqual(code, 1, output)
        required = json.loads((self.home / "catalog.json").read_text(encoding="utf-8"))["required"]
        names = [item["name"] for item in required]
        self.assertIn("papirus-icon-theme", names)
        self.assertIn("tumbler", names)
        self.assertEqual(len(names), len(set(names)), names)
        # Showing them installs nothing.
        self.assertEqual(self.sudo_calls(), [])

    def fake_os_release(self, content):
        """Make the installer's Python read `content` (bytes), or find no file when None, as os-release.

        The installer runs Python in isolated mode (-I), which ignores PYTHONPATH and the user's site, so
        the interpreter in front of the PATH is a virtual environment of the test's own: its site-packages
        holds a sitecustomize that points the standard platform reader at a file. The system packages stay
        visible (the maintenance module imports gi), so the module loads and decides from that file. The
        installer and the maintenance module run unchanged, and no production variable exists for it.
        """
        release = self.home / "os-release" if content is not None else self.home / "no-such-os-release"
        if content is not None:
            release.write_bytes(content)
        environment = self.home / "python-environment"
        executable = Path(os.path.realpath(sys.executable))
        site = (environment / "lib" / f"python{sys.version_info.major}.{sys.version_info.minor}"
                / "site-packages")
        site.mkdir(parents=True, exist_ok=True)
        (environment / "bin").mkdir(exist_ok=True)
        (environment / "bin/python3").unlink(missing_ok=True)
        (environment / "bin/python3").symlink_to(executable)
        (environment / "pyvenv.cfg").write_text(
            f"home = {executable.parent}\ninclude-system-site-packages = true\n", encoding="utf-8")
        (site / "sitecustomize.py").write_text(
            f"import platform\nplatform._os_release_candidates = ({str(release)!r},)\n"
            "platform._os_release_cache = None\n", encoding="utf-8")
        if str(environment / "bin") not in self.env["PATH"]:
            self.env["PATH"] = f"{environment / 'bin'}{os.pathsep}{self.env['PATH']}"

    def required_package_checks(self, os_release):
        """Names pacman was asked about while the installer listed the required packages."""
        self.fake_os_release(os_release if os_release is None else os_release.encode("utf-8")
                             if isinstance(os_release, str) else os_release)
        self.env["WAYLAND_DISPLAY"] = "wayland-test"
        self.executable("pacman", 'printf "%s\\n" "$*" >> "$HOME/pacman.log"\nexit 1\n')
        self.executable("rpm", "exit 1\n")
        self.window({"action": "cancel"})
        self.install_in_terminal()
        log = self.home / "pacman.log"
        return log.read_text(encoding="utf-8").splitlines() if log.exists() else []

    def test_fedora_never_asks_pacman_about_packages_even_if_it_has_the_command(self):
        # Fedora packages pacman too, so having the command says nothing about the distribution.
        self.assertEqual(self.required_package_checks('NAME="Fedora Linux"\nID=fedora\n'), [])
        self.assertEqual(self.required_package_checks('ID=other\nID_LIKE="rhel fedora"\n'), [])

    def test_an_unreadable_os_release_counts_as_not_arch_without_breaking_the_installer(self):
        for content in (None, b"\xff\xfeID=arch\n"):
            with self.subTest(content=content):
                self.assertEqual(self.required_package_checks(content), [])
                self.assertEqual(self.sudo_calls(), [])
                names = [item["name"] for item in json.loads(
                    (self.home / "catalog.json").read_text(encoding="utf-8"))["required"]]
                self.assertIn("papirus-icon-theme", names)
                self.assertNotIn("python3-gobject-base", names)

    def test_a_system_that_is_neither_fedora_nor_arch_is_not_asked_for_their_gobject_packages(self):
        # Neither package database has anything, so whatever the installer requires here gets listed.
        self.assertEqual(self.required_package_checks('NAME="Other Linux"\nID=other\n'), [])
        names = [item["name"] for item in json.loads(
            (self.home / "catalog.json").read_text(encoding="utf-8"))["required"]]
        self.assertIn("papirus-icon-theme", names)
        for package in ("python3-gobject-base", "python-gobject", "glib2"):
            self.assertNotIn(package, names)

    def test_arch_asks_pacman_about_the_required_packages(self):
        for text in ('ID=arch\n', 'ID=cachyos\nID_LIKE="arch"\n'):
            with self.subTest(text=text):
                (self.home / "pacman.log").unlink(missing_ok=True)
                calls = self.required_package_checks(text)
                self.assertIn("-Qq -- papirus-icon-theme", calls)
                self.assertIn("-Qq -- python-gobject", calls)
                self.assertIn("-Qq -- glib2", calls)
                names = [item["name"] for item in json.loads(
                    (self.home / "catalog.json").read_text(encoding="utf-8"))["required"]]
                self.assertIn("python-gobject", names)
                self.assertIn("glib2", names)
                self.assertNotIn("python3-gobject-base", names)

    def test_no_answer_in_time_goes_on_in_text_mode_without_buffered_keys(self):
        self.env["WAYLAND_DISPLAY"] = "wayland-test"
        self.env["SWAYSHELL_INSTALLER_TIMEOUT"] = "0"
        self.hide_system_tools("btop", "fastfetch", "fzf", "mousepad", "imv", "mpv")
        self.silent_window()
        # Keys typed while the window is open (an Enter accepts every [S/n]) must not answer for the user.
        code, output = self.install_in_terminal(keys=b"\n" * 5, replies=[b"n\n"])
        self.assertIn("Continúa en la ventana del instalador", output)
        self.assertEqual(code, 0, output)
        self.assert_prompts_were_really_answered(output)
        self.assertEqual(self.sudo_calls(), [])
        self.assertEqual(list(self.runtime.iterdir()), [])

    def test_closed_window_goes_on_in_text_mode_without_buffered_keys(self):
        self.env["WAYLAND_DISPLAY"] = "wayland-test"
        self.hide_system_tools("btop", "fastfetch", "fzf", "mousepad", "imv", "mpv")
        self.silent_window(close=True)
        code, output = self.install_in_terminal(keys=b"\n" * 5, replies=[b"n\n"])
        self.assertIn("Continúa en la ventana del instalador", output)
        self.assertEqual(code, 0, output)
        self.assert_prompts_were_really_answered(output)
        self.assertEqual(self.sudo_calls(), [])
        self.assertEqual(list(self.runtime.iterdir()), [])

    def sway_session(self):
        """A Sway socket for the installer and a swaymsg that records what it is told."""
        sock = socket.socket(socket.AF_UNIX)
        self.addCleanup(sock.close)
        sock.bind(str(self.home / "sway.sock"))
        self.env["SWAYSOCK"] = str(self.home / "sway.sock")
        self.env["WAYLAND_DISPLAY"] = "wayland-test"
        self.executable("swaymsg", 'printf "%s\\n" "$*" >> "$HOME/swaymsg.log"\n')

    def swaymsg_calls(self):
        log = self.home / "swaymsg.log"
        return log.read_text().splitlines() if log.exists() else []

    def test_window_rule_is_sent_on_every_run_without_leaving_a_marker(self):
        # Sway discards a for_window rule that repeats the criteria and command of one it has, and a
        # reload drops it: the installer keeps no record of what it sent.
        self.sway_session()
        marker = self.runtime / "swayshell-installer-rule"

        def rules():
            return [call for call in self.swaymsg_calls() if "swayshell-installer$" in call]

        self.window({"action": "cancel"})
        for count in (1, 2):
            self.assertEqual(self.install_in_terminal()[0], 1)
            self.assertEqual(len(rules()), count, self.swaymsg_calls())
            self.assertFalse(marker.exists())
        self.assertEqual(len(set(rules())), 1)
        self.window({"action": "install", "lang": "en", "optional": [], "ttyLogin": False})
        code, output = self.install_in_terminal()
        self.assertEqual(code, 0, output)
        self.assertIn("reload", self.swaymsg_calls())
        self.assertEqual(len(rules()), 3, self.swaymsg_calls())
        self.assertFalse(marker.exists())

    def test_window_opens_in_the_language_of_lc_all_over_lang(self):
        self.env["WAYLAND_DISPLAY"] = "wayland-test"
        self.env.update({"LC_ALL": "en", "LANG": "es_ES.UTF-8"})
        self.window({"action": "cancel"})
        code, output = self.install_in_terminal()
        self.assertEqual(code, 1, output)
        self.assertEqual(json.loads((self.home / "catalog.json").read_text(encoding="utf-8"))["lang"], "en")

    def interrupted_install(self, send, keep_terminal=False):
        """Install from the window and, in the middle of it, call `send` with the installer's pid."""
        self.env["WAYLAND_DISPLAY"] = "wayland-test"
        self.window({"action": "install", "lang": "en", "optional": [], "ttyLogin": False})
        # The first font query after the log exists blocks: the window is already showing the install.
        self.executable("fc-list", 'if [ -f "$XDG_STATE_HOME/swayshell/install.log" ]; then\n'
                        '  : > "$HOME/blocked"; i=0\n'
                        '  while [ "$i" -lt 300 ] && [ ! -e "$HOME/release" ]; do sleep 0.1; i=$((i + 1)); done\n'
                        'fi\n'
                        'printf "Cascadia Mono NF\\nNoto Sans Symbols 2\\n"\n')
        final = self.home / "final-state.json"
        master, terminal = pty.openpty()
        with popen_in_group([str(ROOT / "scripts/install.sh")], stdin=terminal, stdout=terminal,
                            stderr=terminal, env=self.env) as process:
            os.close(terminal)
            try:
                deadline = time.monotonic() + 60
                while time.monotonic() < deadline and not (self.home / "blocked").exists():
                    if select.select([master], [], [], 0.05)[0]:
                        os.read(master, 4096)
                    self.assertIsNone(process.poll(), "the installer ended before the signal")
                self.assertTrue((self.home / "blocked").exists(), "the installer never got to the block")
                send(process.pid)
                if keep_terminal:
                    # Closing it would add a SIGHUP, whose trap bash runs before that of a later signal.
                    (self.home / "release").touch()
                    deadline = time.monotonic() + 30
                    while time.monotonic() < deadline and process.poll() is None:
                        if select.select([master], [], [], 0.05)[0]:
                            try:
                                os.read(master, 4096)
                            except OSError:  # every descriptor of the terminal is closed
                                time.sleep(0.05)
            finally:
                os.close(master)  # the terminal is gone
                (self.home / "release").touch()
            process.wait(timeout=30)
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline and not final.exists():
                time.sleep(0.05)
        return json.loads(final.read_text(encoding="utf-8"))

    def test_closing_the_terminal_during_the_install_ends_in_error(self):
        # A closed terminal hangs up its whole process group.
        state = self.interrupted_install(lambda pid: os.killpg(pid, signal.SIGHUP))
        self.assertEqual((state["phase"], state.get("error")), ("error", "129"))
        self.assertEqual(list(self.runtime.iterdir()), [])

    def test_an_install_cut_short_by_another_signal_ends_in_error(self):
        state = self.interrupted_install(lambda pid: os.kill(pid, signal.SIGUSR1), keep_terminal=True)
        self.assertEqual((state["phase"], state.get("error")), ("error", "138"))

    def test_the_window_is_told_done_only_when_the_last_line_was_reached(self):
        script = (ROOT / "scripts/install.sh").read_text(encoding="utf-8")
        self.assertTrue(script.endswith("\ncompleted=true\n"))
        on_exit = re.search(r"^on_exit\(\) \{\n.*?^\}\n", script, re.MULTILINE | re.DOTALL)
        self.assertIsNotNone(on_exit)
        # An exit nobody announced reaches the trap with status 0, the one of the last command.
        for completed, expected in (("false", ["error 1", "phase error"]), ("true", ["phase done"])):
            with self.subTest(completed=completed):
                states = self.home / f"states-{completed}"
                harness = on_exit.group(0) + (
                    'ui_set() { printf "%s %s\\n" "$1" "$2" >> "$STATES"; }\n'
                    'stop_installer_ui() { :; }\n'
                    f'temporary= gui=true completed={completed} relay_pid= ui_pid= ui_dir=$HOME\n'
                    'exec 3>&1 4>&2\n'
                    'trap on_exit EXIT\n'
                    'true\n')
                result = run_in_group(["bash", "-c", harness], env={**self.env, "STATES": str(states)},
                                      timeout=30)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(states.read_text().splitlines(), expected)

    def test_a_second_signal_does_not_cut_the_final_state_short(self):
        script = (ROOT / "scripts/install.sh").read_text(encoding="utf-8")
        on_exit = re.search(r"^on_exit\(\) \{\n.*?^\}\n", script, re.MULTILINE | re.DOTALL)
        self.assertIsNotNone(on_exit)
        traps = re.findall(r"^ +trap 'exit \d+' [A-Z0-9]+\n", script, re.MULTILINE)
        for second in ("INT", "TERM", "HUP"):
            with self.subTest(second=second):
                states = self.home / f"states-{second}"
                # The second signal arrives while on_exit is reporting the first one.
                harness = on_exit.group(0) + (
                    'ui_set() { printf "%s %s\\n" "$1" "$2" >> "$STATES"; kill -s "$SECOND" "$$"; }\n'
                    'stop_installer_ui() { :; }\n'
                    'temporary= gui=true completed=false relay_pid= ui_pid= ui_dir=$HOME\n'
                    'exec 3>&1 4>&2\n'
                    'trap on_exit EXIT\n'
                    + "".join(traps)
                    + 'kill -s TERM "$$"\n')
                env = {**self.env, "STATES": str(states), "SECOND": second}
                result = run_in_group(["bash", "-c", harness], env=env, timeout=30)
                self.assertEqual(states.read_text().splitlines(), ["error 143", "phase error"])
                self.assertEqual(result.returncode, 143, result.stderr)

    def test_every_warning_of_the_installer_reaches_the_window(self):
        script = (ROOT / "scripts/install.sh").read_text(encoding="utf-8")
        for key in ("bluetooth_blocked", "bluetooth_reboot", "bluetooth_service_failed", "complete_mark_failed",
                    "default_app_failed", "desktop_extras_unavailable", "exe_thumbnails_failed",
                    "icon_tools_unavailable", "mise_dependency", "reload_failed", "reload_rejected",
                    "reload_unchecked", "udev_helper_failed", "ui_apply_failed"):
            with self.subTest(key=key):
                self.assertRegex(script, rf"\bui_warn install\.{key}\b")
                self.assertNotRegex(script, rf"\bmessage install\.{key}\b")
        # The reload helper answers with a key even when it did reload.
        self.assertIn('then ui_warn "$reason"; fi', script)

    def test_optional_packages_that_could_not_be_installed_reach_the_final_screen(self):
        self.env["WAYLAND_DISPLAY"] = "wayland-test"
        # No fonts, and the fake sudo installs nothing.
        self.executable("fc-list", "exit 0\n")
        for chosen, expected in ((["nerd-font symbols-font"], True), ([], False)):
            with self.subTest(chosen=chosen):
                (self.home / "final-state.json").unlink(missing_ok=True)
                self.window({"action": "install", "lang": "en", "optional": chosen, "ttyLogin": False})
                code, output = self.install_in_terminal()
                self.assertEqual(code, 0, output)
                state = json.loads((self.home / "final-state.json").read_text(encoding="utf-8"))
                self.assertEqual(state["phase"], "done")
                warnings = state.get("warnings", [])
                # Only the fonts: this computer may lack other dependencies, with warnings of their own.
                fonts = [text for text in warnings if "Nerd Font + Noto Sans Symbols 2" in text]
                self.assertEqual(len(fonts), 1 if expected else 0, warnings)

    def test_options_from_the_window_that_cannot_be_applied_are_warnings(self):
        script = (ROOT / "scripts/install.sh").read_text(encoding="utf-8")
        functions = [re.search(rf"^{name}\(\) \{{\n.*?^\}}\n", script, re.MULTILINE | re.DOTALL)
                     for name in ("ui_warn", "apply_installer_answers")]
        self.assertNotIn(None, functions, "ui_warn or apply_installer_answers is missing")
        (self.tools / "swayshellctl").write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
        (self.tools / "swayshellctl").chmod(0o700)
        harness = "".join(match.group(0) for match in functions) + (
            'message() { printf "%s\\n" "$1"; }\n'
            'installer_ui() { printf "%s|%s\\n" "$1" "$3" >> "$HOME/warnings"; }\n'
            'root=$HOME ui_dir=$HOME ui_lang=en ui_theme=dark ui_enable=a ui_disable=b\n'
            'apply_installer_answers\n')
        result = run_in_group(["bash", "-c", harness], env=self.env, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(set((self.home / "warnings").read_text().splitlines()), {"warn|install.ui_apply_failed"})
        self.assertIn("install.ui_apply_failed", result.stderr)

    def test_window_answers_drive_the_install(self):
        self.env["WAYLAND_DISPLAY"] = "wayland-test"
        self.window({"action": "install", "lang": "en", "optional": [], "ttyLogin": False})
        code, output = self.install_in_terminal()
        self.assertEqual(code, 0, output)
        state = json.loads((self.home / "final-state.json").read_text(encoding="utf-8"))
        self.assertEqual((state["phase"], state["percent"]), ("done", 100))
        self.assertEqual(json.loads((self.config / "swayshell/config.json").read_text())["lang"], "en")
        log = self.home / "state/swayshell/install.log"
        self.assertEqual(stat.S_IMODE(log.stat().st_mode), 0o600)
        self.assertEqual(list(self.runtime.iterdir()), [])

    def test_window_asks_for_exe_thumbnails_and_applies_the_answer(self):
        self.env["WAYLAND_DISPLAY"] = "wayland-test"
        thumbnailer = self.home / ".local/share/thumbnailers/swayshell-exe.thumbnailer"
        refusal = self.config / "swayshell/exe-thumbnails-opt-out"
        for chosen, accepted in ((["exe-thumbnails"], True), ([], False)):
            with self.subTest(chosen=chosen):
                shutil.rmtree(self.config, ignore_errors=True)
                shutil.rmtree(thumbnailer.parent, ignore_errors=True)
                self.window({"action": "install", "lang": "en", "optional": chosen, "ttyLogin": False})
                code, output = self.install_in_terminal()
                self.assertEqual(code, 0, output)
                offered = json.loads((self.home / "catalog.json").read_text(encoding="utf-8"))["optional"]
                self.assertIn("exe-thumbnails", [item["id"] for item in offered])
                self.assertEqual(thumbnailer.exists(), accepted)
                self.assertEqual(refusal.exists(), not accepted)

    def test_a_second_install_from_the_window_keeps_the_log_of_the_first(self):
        self.env["WAYLAND_DISPLAY"] = "wayland-test"
        self.window({"action": "install", "lang": "en", "optional": [], "ttyLogin": False})
        log = self.home / "state/swayshell/install.log"
        log.parent.mkdir(parents=True)
        log.write_bytes(b"output of the failed install\n")
        code, output = self.install_in_terminal()
        self.assertEqual(code, 0, output)
        content = log.read_text(encoding="utf-8")
        self.assertTrue(content.startswith("output of the failed install\n"), content)
        self.assertGreater(len(content), len("output of the failed install\n"))
        self.assertEqual(stat.S_IMODE(log.stat().st_mode), 0o600)

    def test_the_window_offers_the_console_login_only_for_a_shell_with_a_login_profile(self):
        self.env["WAYLAND_DISPLAY"] = "wayland-test"
        # No display manager is active: the console login is a candidate.
        self.executable("systemctl", 'case "$*" in "is-active --quiet display-manager.service"|'
                        '"--user is-active"*) exit 3 ;; esac\n')
        for shell, offered in (("/bin/bash", True), ("/usr/bin/zsh", True), ("/usr/bin/dash", True),
                               ("/usr/bin/ksh", True), ("/usr/bin/fish", False), ("/usr/bin/tcsh", False),
                               ("/usr/bin/nu", False)):
            with self.subTest(shell=shell):
                self.env["SHELL"] = shell
                self.window({"action": "cancel"})
                (self.home / "catalog.json").unlink(missing_ok=True)
                self.install_in_terminal()
                catalog = json.loads((self.home / "catalog.json").read_text(encoding="utf-8"))
                self.assertIs(catalog["ttyLogin"], offered)

    def test_the_install_from_the_window_says_the_console_login_is_not_offered_for_a_shell_without_a_profile(self):
        # The window does not offer the option for such a shell, so the install says why, as it does in
        # text (and as the dry run does): in the log the window shows, never skipped silently.
        self.env["WAYLAND_DISPLAY"] = "wayland-test"
        self.env["SHELL"] = "/usr/bin/fish"
        log = self.home / "state/swayshell/install.log"
        catalogs = [json.loads((ROOT / f"i18n/{language}.json").read_text(encoding="utf-8"))
                    for language in ("es", "en")]
        said = [catalog["install.tty_login_unsupported"].format(login_shell="fish") for catalog in catalogs]

        def says_it():
            return any(text in log.read_text(encoding="utf-8").splitlines() for text in said)

        # No display manager is active: the question would have been asked.
        self.executable("systemctl", 'case "$*" in "is-active --quiet display-manager.service"|'
                        '"--user is-active"*) exit 3 ;; esac\n')
        self.window({"action": "install", "lang": "en", "optional": [], "ttyLogin": True})
        code, output = self.install_in_terminal()
        self.assertEqual(code, 0, output)
        catalog = json.loads((self.home / "catalog.json").read_text(encoding="utf-8"))
        self.assertIs(catalog["ttyLogin"], False)
        self.assertTrue(says_it(), log.read_text(encoding="utf-8"))
        for name in (".bash_profile", ".bash_login", ".profile", ".zprofile"):
            self.assertFalse((self.home / name).exists(), name)
        # With a display manager the question would not have been asked either: nothing to explain.
        log.unlink()
        self.executable("systemctl", 'case "$*" in "--user is-active"*) exit 3 ;; esac\n')
        code, output = self.install_in_terminal()
        self.assertEqual(code, 0, output)
        self.assertFalse(says_it(), log.read_text(encoding="utf-8"))

    def test_the_window_with_the_console_login_unchecked_leaves_an_old_login_block_as_it_was(self):
        # The window offered the option (no display manager, a shell with a profile) and the user cleared
        # it: that is a no like the one at the text question, so the block of an earlier install stays.
        self.env["WAYLAND_DISPLAY"] = "wayland-test"
        self.executable("systemctl", 'case "$*" in "is-active --quiet display-manager.service"|'
                        '"--user is-active"*) exit 3 ;; esac\n')
        original = (b"# user profile\n"
                    b"# BEGIN swayshell (Sway on tty1)\n"
                    b'if [ -z "${WAYLAND_DISPLAY:-}" ] && [ -z "${DISPLAY:-}" ] &&\n'
                    b'   [ "$(tty 2>/dev/null)" = /dev/tty1 ]; then\n'
                    b"    export XDG_CURRENT_DESKTOP=sway\n"
                    b"    exec sway\n"
                    b"fi\n"
                    b"# END swayshell (Sway on tty1)\n"
                    b"export AFTER=1\n")
        profile = self.home / ".bash_profile"
        profile.write_bytes(original)
        self.window({"action": "install", "lang": "en", "optional": [], "ttyLogin": False})
        code, output = self.install_in_terminal()
        self.assertEqual(code, 0, output)
        catalog = json.loads((self.home / "catalog.json").read_text(encoding="utf-8"))
        self.assertIs(catalog["ttyLogin"], True)
        self.assertEqual(profile.read_bytes(), original)


@unittest.skipUnless(shutil.which("quickshell"), "quickshell is not installed")
class InstallerWindowProbe(unittest.TestCase):
    def test_preview_walks_through_the_steps_without_qml_errors(self):
        self.walk_through_the_steps(None)

    def test_preview_with_a_declared_text_scale_walks_through_the_steps_without_qml_errors(self):
        self.walk_through_the_steps(150)

    def test_long_option_names_and_reasons_wrap_instead_of_being_cut(self):
        source = (ROOT / "shell/installer/installer.qml").read_text(encoding="utf-8")
        start = source.index("component Toggle:")
        component = source[start:block_end(source, source.index("{", start)) + 1]
        long_text = " + ".join(["iwlwifi-mvm-firmware"] * 12)
        with tempfile.TemporaryDirectory() as directory:
            shell = Path(directory) / "shell.qml"
            shell.write_text(f"""import QtQuick
import QtQuick.Controls.Basic
import Quickshell

ShellRoot {{
    id: root
    function sz(size) {{ return size; }}
    {component}
    Toggle {{ id: longOne; width: 300; text: "{long_text}"; detail: "{long_text}" }}
    Toggle {{ id: shortOne; width: 300; text: "btop"; detail: "btop" }}
    function report(name, item) {{
        if (item.truncated !== undefined)
            console.log("TEXT", name, item.truncated, item.lineCount);
        for (const child of item.children)
            report(name, child);
    }}
    Timer {{
        interval: 100
        running: true
        onTriggered: {{
            root.report("long", longOne.contentItem);
            root.report("short", shortOne.contentItem);
            console.log("HEIGHT", longOne.height, longOne.contentItem.children[1].implicitHeight, shortOne.height);
            Qt.quit();
        }}
    }}
}}
""", encoding="utf-8")
            result = run_in_group([shutil.which("quickshell"), "-p", str(shell), "--no-color"],
                                  env=isolated_environment(directory, directory), timeout=30)
        output = result.stdout + result.stderr
        texts = re.findall(r"TEXT (long|short) (true|false) (\d+)", output)
        self.assertEqual(len(texts), 4, output)
        for name, truncated, lines in texts:
            self.assertEqual(truncated, "false", output)
            self.assertEqual(int(lines) > 1, name == "long", output)
        height, labels, short = (float(value) for value in
                                 re.search(r"HEIGHT ([\d.]+) ([\d.]+) ([\d.]+)", output).groups())
        self.assertGreaterEqual(height, labels, output)
        # A short option keeps its usual height (40), give or take the height of the fonts present.
        self.assertTrue(40 <= short < 48, output)

    def test_final_screen_lists_the_warnings_and_opens_the_details(self):
        source = (ROOT / "shell/installer/installer.qml").read_text(encoding="utf-8").rstrip()
        # Reports the texts on screen, first as the window opens and then with the details open.
        probe = """
    Timer {
        interval: 1000
        running: true
        onTriggered: {
            function walk(tag, item) {
                if (!item.visible)
                    return;
                if (typeof item.text === "string" && item.text !== "") {
                    // Every line carries the tag: the warnings share one multiline text.
                    for (const line of item.text.split("\\n"))
                        console.log(tag, line);
                }
                for (const child of item.children)
                    walk(tag, child);
            }
            walk("CLOSED", window.contentItem);
            root.details = true;
            walk("OPENED", window.contentItem);
            Qt.quit();
        }
    }
}
"""
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            shell = base / "shell/installer/installer.qml"
            shell.parent.mkdir(parents=True)
            shell.write_text(source.removesuffix("}") + probe, encoding="utf-8")
            shutil.copytree(ROOT / "i18n", base / "i18n")
            (base / "catalog.json").write_text(json.dumps({"lang": "en"}), encoding="utf-8")
            (base / "state.json").write_text(json.dumps({
                "phase": "done", "percent": 100, "warnings": ["WARNING-ONE", "WARNING-TWO"],
                "log": ["LOG-LINE"], "logPath": "/nowhere/example.log"}), encoding="utf-8")
            result = run_in_group(
                [shutil.which("quickshell"), "-p", str(shell), "--no-color"],
                env={**isolated_environment(directory, directory), "SWAYSHELL_INSTALLER_DIR": directory},
                timeout=30)
        output = result.stdout + result.stderr
        closed = "\n".join(line for line in output.splitlines() if "CLOSED " in line)
        opened = output[output.find("OPENED "):]
        for text in ("WARNING-ONE", "WARNING-TWO", "/nowhere/example.log", "Show details"):
            self.assertIn(text, closed, output)
        self.assertNotIn("LOG-LINE", closed, output)
        self.assertIn("LOG-LINE", opened, output)
        self.assertIn("Hide details", opened, output)
        for problem in ("ReferenceError", "TypeError", "Binding loop", "Unable to assign"):
            self.assertNotIn(problem, output)

    def walk_through_the_steps(self, text_scale):
        with tempfile.TemporaryDirectory() as directory:
            if text_scale is not None:
                config = Path(directory) / "config" / "swayshell"
                config.mkdir(parents=True)
                (config / "config.json").write_text(json.dumps({"textScale": text_scale}), encoding="utf-8")
            env = {
                **isolated_environment(directory, directory),
                "XDG_CONFIG_HOME": str(Path(directory) / "config"), "SWAYSHELL_INSTALLER_AUTO": "1",
            }
            result = run_in_group(
                [str(ROOT / "bin/swayshellctl"), "installer-preview"],
                env=env, timeout=30,
            )
        output = result.stdout + result.stderr
        self.assertEqual(result.returncode, 0, output)
        self.assertIn("INSTALLER questions ", output)
        self.assertIn("INSTALLER done 100 en Done ", output)
        # The window asked for 720x520 at 100 %, grown with the text but never past the smallest screen minus 32
        # (and never under its 100 % size): the same rule as fit() in the QML, checked against the real screens.
        found = re.search(r"INSTALLER window (\d+) (\d+)x(\d+) (\d+)x(\d+)", output)
        self.assertIsNotNone(found, output)
        scale, width, height, screen_width, screen_height = (int(value) for value in found.groups())
        self.assertEqual(scale, text_scale or 100)
        self.assertEqual(width, max(720, min(round(720 * scale / 100), screen_width - 32)))
        self.assertEqual(height, max(520, min(round(520 * scale / 100), screen_height - 32)))
        if scale == 100:
            self.assertEqual((width, height), (720, 520))
        for problem in ("WARN scene", "ReferenceError", "TypeError", "Binding loop", "Unable to assign"):
            self.assertNotIn(problem, output)


if __name__ == "__main__":
    unittest.main()
