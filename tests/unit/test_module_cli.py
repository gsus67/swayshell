"""Unit tests for swayshellctl module commands and the taskbar example."""
import inspect
import json
import os
import re
import runpy
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from contextlib import chdir, contextmanager, redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tests.unit import profile_env  # noqa: F401 - throwaway profile

CLI = runpy.run_path(str(ROOT / "bin/swayshellctl"))
GLOBALS = CLI["main"].__globals__
from swayshell import manifest as manifest_module
from swayshell.config import ConfigError, load_json
from swayshell.i18n import t, using_language
from swayshell.manifest import (
    SCAN_MAX_MODULES,
    authorize_module,
    clean_subpath,
    discover,
    install_module_tree,
    module_fingerprint,
    module_subdirectory,
    validate_module_source,
)


def make_module(directory, manifest, *, widget="import QtQuick\nimport qs.core\nBarModule {}\n", extra=None):
    directory.mkdir(parents=True, exist_ok=True)
    if manifest is not None:
        (directory / "module.json").write_text(
            manifest if isinstance(manifest, str) else json.dumps(manifest), encoding="utf-8",
        )
    if widget is not None:
        (directory / "Widget.qml").write_text(widget, encoding="utf-8")
    for name, content in (extra or {}).items():
        path = directory / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    return directory


class ModuleCliTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.home = self.root / "home"
        self.home.mkdir()
        self.config_dir = self.home / ".config/swayshell"
        self.state_dir = self.home / ".local/state/swayshell"
        self.modules_dir = self.config_dir / "modules"
        self.env = {"HOME": str(self.home)}

    def run_cli(self, *args, isatty=True, answer="", input_side_effect=None):
        input_patch = (
            patch("builtins.input", side_effect=input_side_effect)
            if input_side_effect is not None
            else patch("builtins.input", return_value=answer)
        )
        # No descriptor behind it: confirm() has no typed input to discard.
        fake_stdin = type("FakeStdin", (), {"isatty": lambda _self: isatty, "fileno": lambda _self: -1})()
        output = StringIO()
        with patch.dict(os.environ, self.env, clear=True), \
                patch.dict(GLOBALS, revision=lambda *_: None, service_active=lambda: False), \
                patch("sys.argv", ["swayshellctl", *args]), \
                patch("sys.stdin", fake_stdin), \
                input_patch, redirect_stdout(output):
            code = CLI["main"]()
        return code, output.getvalue()

    def base_manifest(self, **overrides):
        data = {
            "schema": 1,
            "id": "demo",
            "name": "Demo",
            "widget": "Widget.qml",
            "network": False,
            "defaultEnabled": False,
            "defaultSection": "right",
        }
        data.update(overrides)
        return data

    def git(self, repo, *args):
        executable = shutil.which("git")
        if executable is None:
            self.skipTest("Git is required for module clone tests")
        return subprocess.run(  # noqa: S603 - Git in a test-owned repository
            [executable, "-c", "user.name=Module test", "-c", "user.email=test@example.invalid",
             *args],
            cwd=repo, check=True, capture_output=True, text=True, timeout=10,
        ).stdout.strip()

    def git_revision(self, repo, parent=None):
        self.git(repo, "add", "--", ".")
        parents = ["-p", parent] if parent else []
        commit = self.git(repo, "commit-tree", self.git(repo, "write-tree"), *parents, "-m", "Test revision")
        self.git(repo, "update-ref", "HEAD", commit)
        return commit

    def test_clone_runs_git_by_absolute_path_and_never_looks_it_up_in_path(self):
        planted = self.root / "planted"
        planted.mkdir()
        fake = planted / "git"
        fake.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        fake.chmod(0o700)
        launched = []

        def record(argv, **kwargs):
            launched.append(argv[0])
            return subprocess.CompletedProcess(argv, 0, stdout="a" * 40)

        with patch.dict(os.environ, {"PATH": str(planted)}), \
                patch("swayshell.manifest.subprocess.run", record), \
                manifest_module.clone_module("https://example.invalid/repo.git") as (_, origin):
            self.assertEqual(origin["commit"], "a" * 40)
        self.assertEqual(launched, ["/usr/bin/git", "/usr/bin/git"])
        # Without /usr/bin/git it reports Git as unavailable, whatever PATH holds.
        with patch.dict(os.environ, {"PATH": str(planted)}), \
                patch("swayshell.manifest.GIT", str(self.root / "absent/git")), \
                self.assertRaisesRegex(ConfigError, re.escape(t("cli.module_git_missing"))), \
                manifest_module.clone_module("https://example.invalid/repo.git"):
            pass

    def test_install_and_update_git_module(self):
        repo = make_module(self.root / "repo with spaces", self.base_manifest(),
                           extra={".source.json": "{}"})
        self.git(repo, "init", "--quiet")
        first = self.git_revision(repo)
        url = repo.as_uri()
        installed = self.modules_dir / "demo"
        self.env["GIT_ALLOW_PROTOCOL"] = "file"
        with self.assertRaisesRegex(ConfigError, "HTTPS"):
            self.run_cli("module", "install", url, "--yes")
        with patch("swayshell.manifest.MODULE_GIT_PROTOCOLS", ("https", "file")), \
                patch("tempfile.tempdir", self.root):
            code, stdout = self.run_cli("module", "install", url, answer="n")
            self.assertEqual(code, 1)
            self.assertIn(first[:7], stdout)
            self.assertFalse(installed.exists())
            self.assertEqual(list(self.root.glob("swayshell-module-*")), [])

            code, stdout = self.run_cli("module", "install", url, "--yes", isatty=False)
            self.assertEqual(code, 0)
            for detail in (url, first[:7], "demo", "red=no"):
                self.assertIn(detail, stdout)
            self.assertFalse((installed / ".git").exists())
            self.assertEqual(load_json(installed / ".source.json"), {"url": url, "commit": first})
            self.assertEqual(stat.S_IMODE((installed / ".source.json").stat().st_mode), 0o600)
            self.assertEqual(self.run_cli("module", "trust", "demo", answer="demo")[0], 0)
            self.assertEqual(self.run_cli("enable", "demo")[0], 0)
            self.assertIn("demo", load_json(self.state_dir / "resolved.json")["modules"])
            self.assertEqual(list(self.root.glob("swayshell-module-*")), [])

            qml = "import qs.core\nBarModule { text: 'v2' }\n"
            (repo / "Widget.qml").write_text(qml, encoding="utf-8")
            second = self.git_revision(repo, first)

            def decline_shallow_clone(_prompt):
                [checkout_root] = self.root.glob("swayshell-module-*")
                self.assertEqual(stat.S_IMODE(checkout_root.stat().st_mode), 0o700)
                self.assertTrue((checkout_root / "checkout/.git/shallow").is_file())
                return "n"

            code, stdout = self.run_cli("module", "update", "demo", input_side_effect=decline_shallow_clone)
            self.assertEqual(code, 1)
            self.assertIn(first[:7], stdout)
            self.assertIn(second[:7], stdout)
            self.assertEqual(load_json(installed / ".source.json")["commit"], first)

            local = make_module(self.root / "local", self.base_manifest(id="local"),
                                extra={".source.json": json.dumps({"url": url, "commit": first}),
                                       ".git/config": "test fixture"})
            self.assertEqual(self.run_cli("module", "install", str(local), "--yes", isatty=False)[0], 0)
            self.assertFalse((self.modules_dir / "local/.source.json").exists())
            self.assertFalse((self.modules_dir / "local/.git").exists())
            rename = os.rename

            def check_installed_after_rename(source, target):
                rename(source, target)
                self.assertTrue(installed.is_dir(), "Updating must leave the module visible to readers")

            with patch("os.rename", side_effect=check_installed_after_rename):
                self.assertEqual(self.run_cli("module", "update", "--yes", isatty=False)[0], 0)
            self.assertEqual((installed / "Widget.qml").read_text(encoding="utf-8"), qml)
            self.assertEqual(load_json(installed / ".source.json"), {"url": url, "commit": second})
            self.assertFalse((installed / ".git").exists())
            self.assertFalse(load_json(self.config_dir / "config.json")["modules"]["demo"]["enabled"])
            self.assertNotIn("demo", load_json(self.state_dir / "resolved.json")["modules"])
            self.assertFalse((self.state_dir / "module-trust/demo.json").exists())
            self.assertEqual(self.run_cli("module", "update", "demo", isatty=False)[0], 0)

            (repo / "module.json").write_text(json.dumps(self.base_manifest(id="renamed")), encoding="utf-8")
            self.git_revision(repo, second)
            with self.assertRaisesRegex(ConfigError, "renamed"):
                self.run_cli("module", "update", "demo", "--yes")
            self.assertEqual(load_json(installed / ".source.json")["commit"], second)
            self.assertFalse((self.modules_dir / "renamed").exists())
            self.assertEqual(list(self.root.glob("swayshell-module-*")), [])

    def test_metadata_only_git_update_preserves_authorization_and_activation(self):
        repo = make_module(self.root / "repo", self.base_manifest())
        self.git(repo, "init")
        first = self.git_revision(repo)
        with patch("swayshell.manifest.MODULE_GIT_PROTOCOLS", ("https", "file")):
            self.run_cli("module", "install", repo.as_uri(), "--yes")
            self.run_cli("module", "trust", "demo", answer="demo")
            self.run_cli("enable", "demo")
            record = self.state_dir / "module-trust/demo.json"
            original = record.read_bytes()
            second = self.git_revision(repo, first)
            self.assertNotEqual(first, second)
            self.assertEqual(self.run_cli("module", "update", "demo", "--yes")[0], 0)
            self.assertEqual(load_json(self.modules_dir / "demo/.source.json")["commit"], second)
            self.assertEqual(record.read_bytes(), original)
            self.assertTrue(load_json(self.config_dir / "config.json")["modules"]["demo"]["enabled"])
            self.assertEqual(self.run_cli("apply")[0], 0)
            self.assertIn("demo", load_json(self.state_dir / "resolved.json")["modules"])

    def test_official_checkout_classification_is_explicit(self):
        root = self.root / "checkout/shell/modules"
        make_module(root / "demo", self.base_manifest(defaultEnabled=True))
        external, errors = discover(root)
        self.assertFalse(errors)
        self.assertTrue(external["demo"]["external"])
        official, errors = discover(root, official_roots=(root,))
        self.assertFalse(errors)
        self.assertTrue(official["demo"]["defaultEnabled"])
        self.assertNotIn("external", official["demo"])

    def test_update_health_check_preserves_official_modules(self):
        from swayshell.shell_update import HEALTH_CHECK
        checkout = self.root / "checkout"
        checkout.mkdir()
        (checkout / "lib").symlink_to(ROOT / "lib", target_is_directory=True)
        (checkout / "config").symlink_to(ROOT / "config", target_is_directory=True)
        make_module(checkout / "shell/modules/demo", self.base_manifest(defaultEnabled=True))
        result = subprocess.run(  # noqa: S603 - current interpreter and repository script
            [sys.executable, "-I", "-B", "-c", HEALTH_CHECK +
             '\nassert modules["demo"]["defaultEnabled"]\nassert not modules["demo"].get("external")',
             str(checkout)], capture_output=True, text=True, check=False, timeout=60,
        )
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_authorization_repairs_corrupt_snapshot(self):
        target = make_module(self.modules_dir / "demo", self.base_manifest())
        trust = self.state_dir / "module-trust"
        expected = module_fingerprint(target)
        authorize_module(target, trust, expected)
        snapshot = trust / "code/demo" / expected["sha256"]
        for corrupt in ("content", "missing-manifest"):
            with self.subTest(corrupt=corrupt):
                if corrupt == "content":
                    (snapshot / "Widget.qml").write_text("corrupt")
                else:
                    (snapshot / "module.json").unlink()
                authorize_module(target, trust, expected)
                self.assertEqual(module_fingerprint(snapshot), expected)
                modules, errors = discover(self.modules_dir, trust_dir=trust)
                self.assertFalse(errors)
                self.assertTrue(modules["demo"]["trusted"])

    def test_metadata_does_not_affect_authorization_or_migration(self):
        target = make_module(self.modules_dir / "demo", self.base_manifest(defaultEnabled=True))
        expected = module_fingerprint(target)
        (target / ".git").mkdir()
        (target / ".git/link").symlink_to(self.root / "missing")
        (target / ".source.json").write_text('{"commit": "metadata only"}')
        self.assertEqual(module_fingerprint(target), expected)
        for lang, message in (("es", "Desactivado hasta autorización: ejecuta"),
                              ("en", "Disabled until authorization: run")):
            self.config_dir.mkdir(parents=True, exist_ok=True)
            (self.config_dir / "config.json").write_text(json.dumps({"lang": lang}))
            with using_language(lang):
                self.assertIn(message, self.run_cli("list")[1])
        self.assertEqual(self.run_cli("module", "trust", "demo", answer="demo")[0], 0)
        (target / ".source.json").write_text('{"commit": "new metadata"}')
        modules, errors = discover(self.modules_dir, trust_dir=self.state_dir / "module-trust")
        self.assertFalse(errors)
        self.assertTrue(modules["demo"]["trusted"])

    def test_readonly_discovery_and_list_never_revoke_trust(self):
        target = make_module(self.modules_dir / "demo", self.base_manifest())
        self.run_cli("module", "trust", "demo", answer="demo")
        record = self.state_dir / "module-trust/demo.json"
        original = record.read_bytes()
        (target / "Widget.qml").write_text("changed")
        modules, errors = discover(self.modules_dir, trust_dir=record.parent)
        self.assertFalse(errors)
        self.assertFalse(modules["demo"]["trusted"])
        self.run_cli("list")
        self.assertEqual(record.read_bytes(), original)
        (target / "module.json").write_text("invalid JSON")
        self.run_cli("list")
        self.assertEqual(record.read_bytes(), original)

    def test_transient_io_errors_preserve_trust_even_during_apply(self):
        make_module(self.modules_dir / "demo", self.base_manifest())
        self.run_cli("module", "trust", "demo", answer="demo")
        record = self.state_dir / "module-trust/demo.json"
        original = record.read_bytes()
        for function in ("module_fingerprint", "read_trust", "validate_manifest"):
            with self.subTest(function=function), patch(
                    "swayshell.manifest." + function, side_effect=PermissionError("transient")):
                modules, errors = discover(self.modules_dir, trust_dir=record.parent,
                                           revoke_changed=True)
                self.assertIn("demo", errors)
                self.assertNotIn("demo", modules)
                self.assertEqual(record.read_bytes(), original)

    def test_trust_record_read_error_does_not_revoke(self):
        make_module(self.modules_dir / "demo", self.base_manifest())
        self.run_cli("module", "trust", "demo", answer="demo")
        record = self.state_dir / "module-trust/demo.json"
        original = record.read_bytes()

        def read(path):
            if path == record:
                raise PermissionError("transient trust record read error")
            return load_json(path)

        with patch("swayshell.manifest.load_json", side_effect=read):
            self.assertEqual(self.run_cli("apply")[0], 0)
        self.assertEqual(record.read_bytes(), original)
        self.assertNotIn("demo", load_json(self.state_dir / "resolved.json")["modules"])

    def test_noninteractive_trust_and_enable_explain_failure(self):
        target = make_module(self.modules_dir / "demo", self.base_manifest())
        for lang, message in (("es", "terminal interactiva"), ("en", "interactive terminal")):
            self.config_dir.mkdir(parents=True, exist_ok=True)
            (self.config_dir / "config.json").write_text(json.dumps({"lang": lang}))
            with using_language(lang):
                code, output = self.run_cli("module", "trust", "demo", isatty=False)
                self.assertEqual(code, 1)
                self.assertIn(message, output)
                self.assertIn("--yes", output)
                code, output = self.run_cli("module", "install", str(target), "--enable", "--yes",
                                            isatty=False)
                self.assertEqual(code, 1)
                self.assertIn(message, output)

    def test_install_enable_without_tty_keeps_module_installed(self):
        source = make_module(self.root / "source", self.base_manifest())
        self.config_dir.mkdir(parents=True)
        (self.config_dir / "config.json").write_text(json.dumps({"lang": "en"}), encoding="utf-8")
        with using_language("en"):
            code, output = self.run_cli("module", "install", str(source), "--enable", "--yes",
                                        isatty=False)
        self.assertEqual(code, 1)
        self.assertIn("interactive terminal", output)
        self.assertEqual((self.modules_dir / "demo/module.json").read_bytes(),
                         (source / "module.json").read_bytes())
        self.assertTrue((self.modules_dir / "demo/Widget.qml").is_file())

    def test_install_enable_shows_the_module_block_once_and_says_it_was_not_enabled(self):
        source = make_module(self.root / "source", self.base_manifest())
        self.config_dir.mkdir(parents=True)
        (self.config_dir / "config.json").write_text(json.dumps({"lang": "en"}), encoding="utf-8")
        err = StringIO()
        with using_language("en"), patch("sys.stderr", err):
            code, output = self.run_cli("module", "install", str(source), "--enable", "--yes", isatty=False)
        self.assertEqual(code, 1)
        self.assertEqual(output.count("ID: demo"), 1)
        self.assertIn("installed but not enabled", err.getvalue())

    def test_module_trust_tells_an_unknown_id_from_a_path(self):
        self.config_dir.mkdir(parents=True)
        (self.config_dir / "config.json").write_text(json.dumps({"lang": "en"}), encoding="utf-8")
        with using_language("en"):
            with self.assertRaises(ConfigError) as unknown:
                self.run_cli("module", "trust", "nosuch")
            for value in ("/some/path", "./local", ".."):
                with self.subTest(value=value), self.assertRaises(ConfigError) as path:
                    self.run_cli("module", "trust", value)
                self.assertIn("installed module", str(path.exception))
        self.assertIn("nosuch", str(unknown.exception))
        self.assertIn("not installed", str(unknown.exception))
        self.assertNotIn("installed module", str(unknown.exception))

    def test_module_remove_accepts_yes_without_asking(self):
        source = make_module(self.root / "source", self.base_manifest(id="gone"))
        self.assertEqual(self.run_cli("module", "install", str(source), answer="")[0], 0)
        code, _ = self.run_cli("module", "remove", "gone", "--yes", input_side_effect=AssertionError("asked"))
        self.assertEqual(code, 0)
        self.assertFalse((self.modules_dir / "gone").exists())

    def test_external_activation_requires_exact_explicit_authorization(self):
        source = make_module(self.root / "src", self.base_manifest(defaultEnabled=True,
                             permissions=["credentials", "auth", "firewall", "admin"]))
        self.assertEqual(self.run_cli("module", "install", str(source), "--enable", "--yes",
                                      isatty=False)[0], 1)
        with self.assertRaises(ConfigError):
            self.run_cli("enable", "demo")
        for answer in ("", "yes", "s", "n"):
            self.assertEqual(self.run_cli("module", "trust", "demo", answer=answer)[0], 1)
        self.assertEqual(self.run_cli("module", "trust", "demo", isatty=False)[0], 1)
        code, summary = self.run_cli("module", "trust", "demo", answer="demo")
        self.assertEqual(code, 0)
        for declared in ("credentials", "auth", "firewall", "admin", "SHA-256", "sandbox"):
            self.assertIn(declared, summary)
        record = self.state_dir / "module-trust/demo.json"
        self.assertEqual(stat.S_IMODE(record.stat().st_mode), 0o600)
        self.assertEqual(load_json(record), module_fingerprint(self.modules_dir / "demo"))
        self.assertEqual(self.run_cli("enable", "demo")[0], 0)
        entry = load_json(self.state_dir / "resolved.json")["modules"]["demo"]
        self.assertTrue(entry["external"] and entry["trusted"])
        self.assertIn("module-trust/code/demo/", entry["widget"])
        self.assertIn("[externo]", self.run_cli("list")[1])

    def test_content_or_permissions_change_revokes_trust_and_cached_startup(self):
        for change in ("qml", "permissions", "asset", "symlink", "traversal"):
            with self.subTest(change=change):
                target = make_module(self.modules_dir / "demo", self.base_manifest())
                asset = target / "Helper.js"
                asset.unlink(missing_ok=True)
                self.assertEqual(self.run_cli("module", "trust", "demo", answer="demo")[0], 0)
                self.assertEqual(self.run_cli("enable", "demo")[0], 0)
                record = self.state_dir / "module-trust/demo.json"
                if change == "qml":
                    (target / "Widget.qml").write_text("BarModule { text: 'new' }")
                elif change == "permissions":
                    (target / "module.json").write_text(json.dumps(self.base_manifest(permissions=["admin"])))
                elif change == "asset":
                    asset.write_text("function changed() {}")
                elif change == "symlink":
                    asset.symlink_to(source := self.root / "outside")
                    source.write_text("external code")
                else:
                    (target / "module.json").write_text(json.dumps(self.base_manifest(widget="../Widget.qml")))
                self.assertEqual(self.run_cli("apply", "--if-missing")[0], 0)
                self.assertNotIn("demo", load_json(self.state_dir / "resolved.json")["modules"])
                self.assertFalse(record.exists())
                with self.assertRaises(ConfigError):
                    self.run_cli("enable", "demo")
                # Restoring old bytes must not restore the user's withdrawn authorization.
                make_module(target, self.base_manifest())
                asset.unlink(missing_ok=True)
                with self.assertRaises(ConfigError):
                    self.run_cli("enable", "demo")

    def test_emptied_modules_folder_drops_the_published_external_module(self):
        target = make_module(self.modules_dir / "demo", self.base_manifest())
        self.assertEqual(self.run_cli("module", "trust", "demo", answer="demo")[0], 0)
        self.assertEqual(self.run_cli("enable", "demo")[0], 0)
        runtime = self.state_dir / "resolved.json"
        self.assertIn("demo", load_json(runtime)["modules"])
        shutil.rmtree(target)
        later = runtime.stat().st_mtime_ns + 1_000_000_000
        os.utime(self.modules_dir, ns=(later, later))
        self.assertEqual(self.run_cli("apply", "--if-missing")[0], 0)
        self.assertNotIn("demo", load_json(runtime)["modules"])

    def test_deleted_modules_folder_keeps_the_other_settings(self):
        make_module(self.modules_dir / "demo", self.base_manifest())
        self.assertEqual(self.run_cli("module", "trust", "demo", answer="demo")[0], 0)
        self.assertEqual(self.run_cli("enable", "demo")[0], 0)
        config_path = self.config_dir / "config.json"
        config = load_json(config_path)
        config["lang"] = "es"
        config.setdefault("bar", {})["height"] = 40
        config["modules"]["clock"] = {"enabled": False}
        config["layout"] = {"left": [["workspaces"]], "right": [["demo"]]}
        config_path.write_text(json.dumps(config), encoding="utf-8")
        written = config_path.read_bytes()
        runtime = self.state_dir / "resolved.json"
        shutil.rmtree(self.modules_dir)
        self.modules_dir.mkdir()  # as swayshell.service does before applying
        later = runtime.stat().st_mtime_ns + 1_000_000_000
        os.utime(self.modules_dir, ns=(later, later))
        # The second start has no published file to fall back on.
        for start in ("after deleting", "without a published file"):
            with self.subTest(start=start):
                self.assertEqual(self.run_cli("apply", "--if-missing")[0], 0)
                published = load_json(runtime)
                self.assertNotIn("demo", published["modules"])
                self.assertNotIn("clock", published["modules"])
                self.assertEqual(published["lang"], "es")
                self.assertEqual(published["bar"]["height"], 40)
                self.assertEqual(config_path.read_bytes(), written)
            runtime.unlink()

    def test_deleted_modules_folder_still_saves_the_retirement(self):
        make_module(self.modules_dir / "demo", self.base_manifest())
        self.assertEqual(self.run_cli("module", "trust", "demo", answer="demo")[0], 0)
        self.assertEqual(self.run_cli("enable", "demo")[0], 0)
        config_path = self.config_dir / "config.json"
        config = load_json(config_path)
        config["modules"]["about"] = {"enabled": True}
        config["layout"] = {"left": [["workspaces"]], "right": [["demo", "settings"]]}
        config.setdefault("bar", {})["overflow"] = ["other"]  # named nowhere else, and missing too
        config_path.write_text(json.dumps(config), encoding="utf-8")
        runtime = self.state_dir / "resolved.json"
        shutil.rmtree(self.modules_dir)
        self.modules_dir.mkdir()
        later = runtime.stat().st_mtime_ns + 1_000_000_000
        os.utime(self.modules_dir, ns=(later, later))
        self.assertEqual(self.run_cli("apply", "--if-missing")[0], 0)
        saved = load_json(config_path)
        self.assertNotIn("about", saved["modules"])
        self.assertIn("demo", saved["modules"])
        self.assertEqual(saved["layout"]["right"], [["demo"]])
        self.assertEqual(saved["bar"]["overflow"], ["other"])
        self.assertEqual(load_json(runtime)["bar"]["overflow"], [])

    def test_invalid_hand_edit_with_an_external_module_starts_in_safe_mode(self):
        # With anything in the modules folder the published settings are not reused: external code
        # is checked again at every start, so there is nothing to keep when the edit does not validate.
        make_module(self.modules_dir / "demo", self.base_manifest())
        config_path = self.config_dir / "config.json"
        runtime = self.state_dir / "resolved.json"
        valid = json.dumps({"version": 1, "bar": {"height": 40}})
        for enabled in (False, True):
            with self.subTest(enabled=enabled):
                config_path.write_text(valid, encoding="utf-8")
                if enabled:
                    self.assertEqual(self.run_cli("module", "trust", "demo", answer="demo")[0], 0)
                    self.assertEqual(self.run_cli("enable", "demo")[0], 0)
                else:
                    self.assertEqual(self.run_cli("apply")[0], 0)
                published = load_json(runtime)
                self.assertEqual(published["bar"]["height"], 40)
                self.assertEqual("demo" in published["modules"], enabled)
                config_path.write_text("{", encoding="utf-8")
                later = runtime.stat().st_mtime_ns + 1_000_000_000
                os.utime(config_path, ns=(later, later))
                errors = StringIO()
                with redirect_stderr(errors):
                    self.assertEqual(self.run_cli("apply", "--if-missing")[0], 0)
                published = load_json(runtime)
                self.assertNotEqual(published["bar"]["height"], 40)
                self.assertNotIn("demo", published["modules"])
                self.assertEqual(config_path.read_text(encoding="utf-8"), "{")
                endings = []
                for language in ("es", "en"):
                    with using_language(language):
                        endings.append(t("cli.safe_start", error="\0").partition("\0")[2])
                self.assertTrue(any(ending in errors.getvalue() for ending in endings), errors.getvalue())

    def test_verified_copy_or_private_record_tampering_disables_loading(self):
        for change in ("copy", "record-mode", "record-symlink"):
            with self.subTest(change=change):
                target = make_module(self.modules_dir / "demo", self.base_manifest())
                # Different content gives this subtest its own immutable code copy.
                (target / "Widget.qml").write_text("BarModule {} // " + change)
                self.assertEqual(self.run_cli("module", "trust", "demo", answer="demo")[0], 0)
                self.assertEqual(self.run_cli("enable", "demo")[0], 0)
                record = self.state_dir / "module-trust/demo.json"
                entry = load_json(self.state_dir / "resolved.json")["modules"]["demo"]
                if change == "copy":
                    snapshot = Path(entry["widget"].removeprefix("file://"))
                    snapshot.write_text("BarModule { text: 'unreviewed' }")
                elif change == "record-mode":
                    record.chmod(0o644)
                else:
                    outside = self.root / "record.json"
                    outside.write_bytes(record.read_bytes())
                    record.unlink()
                    record.symlink_to(outside)
                self.assertEqual(self.run_cli("apply", "--if-missing")[0], 0)
                self.assertNotIn("demo", load_json(self.state_dir / "resolved.json")["modules"])
                self.assertFalse(record.exists())

    def test_authorization_rejects_content_changed_during_confirmation(self):
        target = make_module(self.modules_dir / "demo", self.base_manifest())
        def change(_prompt):
            (target / "Widget.qml").write_text("BarModule { text: 'changed' }")
            return "demo"
        with self.assertRaises(ConfigError):
            self.run_cli("module", "trust", "demo", input_side_effect=change)
        self.assertFalse((self.state_dir / "module-trust/demo.json").exists())

    def test_external_load_limits_and_strict_capabilities(self):
        for permissions in (["unknown"], ["admin", "admin"], "admin", [1]):
            target = make_module(self.modules_dir / "demo", self.base_manifest(permissions=permissions))
            with self.assertRaises(ConfigError):
                validate_module_source(target)
        target = make_module(self.modules_dir / "demo", self.base_manifest())
        with (target / "large").open("wb") as stream:
            stream.truncate(6 * 1024 * 1024)
        modules, errors = discover(ROOT / "shell/modules", self.modules_dir,
                                   trust_dir=self.state_dir / "module-trust")
        self.assertNotIn("demo", modules)
        self.assertIn("demo", errors)

        (target / "large").unlink()
        for index in range(499):
            (target / f"asset-{index}").touch()
        modules, errors = discover(ROOT / "shell/modules", self.modules_dir,
                                   trust_dir=self.state_dir / "module-trust")
        self.assertNotIn("demo", modules)
        self.assertIn("demo", errors)

    def test_install_rejects_unsupported_git_urls_without_network(self):
        for url in (
            "http://example.invalid/demo", "ssh://example.invalid/demo", "git@example.invalid:demo",
            "ext::example.invalid/demo", "https://user@example.invalid/demo",
            "https://user:password@example.invalid/demo", "https://example.invalid/demo?token=fake",
        ):
            with self.subTest(url=url), self.assertRaisesRegex(ConfigError, "HTTPS"):
                self.run_cli("module", "install", url, "--yes")
        self.assertFalse(self.modules_dir.exists())

    def test_module_validate_does_not_install_or_migrate(self):
        source = make_module(self.root / "valid", self.base_manifest())
        old_config = self.config_dir.with_name("sway-bar")
        old_config.mkdir(parents=True)
        (old_config / "config.json").write_text("{}", encoding="utf-8")
        code, stdout = self.run_cli("module", "validate", str(source))
        self.assertEqual(code, 0)
        self.assertIn("OK", stdout)
        self.assertFalse(self.config_dir.exists())
        self.assertTrue(old_config.is_dir())
        (source / "Widget.qml").unlink()
        with self.assertRaises(ConfigError):
            self.run_cli("module", "validate", str(source))

    def test_module_new_creates_a_valid_template_in_the_working_directory(self):
        with chdir(self.root):
            self.assertEqual(self.run_cli("module", "new", "my-module")[0], 0)
            scaffold = self.root / "my-module"
            self.assertEqual({path.name for path in scaffold.iterdir()},
                             {"module.json", "Widget.qml", "README.md"})
            widget = (scaffold / "Widget.qml").read_text(encoding="utf-8")
            self.assertIn("BarModule", widget)
            self.assertRegex(widget, r"\bicon:\s*Icons\.glyph\(")
            self.assertNotRegex(widget, r"\b(?:text|label)\s*:")
            self.assertEqual(self.run_cli("module", "validate", "my-module")[0], 0)
            self.assertFalse(self.config_dir.exists())
            (scaffold / "README.md").write_text("Keep me", encoding="utf-8")
            with self.assertRaises(ConfigError):
                self.run_cli("module", "new", "my-module")
            with self.assertRaises(ConfigError):
                self.run_cli("module", "new", "../outside")
            self.assertEqual((scaffold / "README.md").read_text(encoding="utf-8"), "Keep me")

    def test_install_valid_module_shows_info_and_copies_atomically(self):
        source = make_module(
            self.root / "src-demo",
            self.base_manifest(network=True, packages={"required": ["pkg-a"], "optional": ["pkg-b"]}),
            extra={"Helper.js": "function ok() { return 1; }\n"},
        )
        code, stdout = self.run_cli("module", "install", str(source), answer="")
        self.assertEqual(code, 0)
        self.assertIn("ID: demo", stdout)
        self.assertIn("Nombre: Demo", stdout)
        self.assertIn(str(source.resolve()), stdout)
        self.assertIn("red=sí", stdout)
        self.assertIn("pkg-a", stdout)
        self.assertIn("pkg-b", stdout)

        installed = self.modules_dir / "demo"
        self.assertTrue((installed / "module.json").is_file())
        self.assertTrue((installed / "Widget.qml").is_file())
        self.assertTrue((installed / "Helper.js").is_file())
        self.assertEqual(stat.S_IMODE(installed.stat().st_mode), 0o700)
        self.assertEqual(stat.S_IMODE((installed / "Widget.qml").stat().st_mode), 0o600)
        self.assertEqual([entry.name for entry in self.modules_dir.iterdir()], ["demo"])

        modules, errors = discover(self.modules_dir)
        self.assertEqual(errors, {})
        self.assertIn("demo", modules)

        # Does not overwrite an existing module without confirmation.
        updated_qml = "import QtQuick\nimport qs.core\nBarModule { text: 'v2' }\n"
        (source / "Widget.qml").write_text(updated_qml, encoding="utf-8")
        code, _ = self.run_cli("module", "install", str(source), answer="n")
        self.assertEqual(code, 1)
        self.assertNotEqual((installed / "Widget.qml").read_text(encoding="utf-8"), updated_qml)

        # Overwrites atomically when confirmed.
        code, _ = self.run_cli("module", "install", str(source), answer="s")
        self.assertEqual(code, 0)
        self.assertEqual((installed / "Widget.qml").read_text(encoding="utf-8"), updated_qml)
        self.assertEqual([entry.name for entry in self.modules_dir.iterdir()], ["demo"])

    def test_install_default_never_authorizes_execution_on_startup(self):
        self.config_dir.mkdir(parents=True)
        config_path = self.config_dir / "config.json"
        state_path = self.state_dir / "resolved.json"
        for lang, expected in (
            ("es", "Quedará desactivado hasta autorización explícita y activación."),
            ("en", "It remains disabled until explicit authorization and activation."),
        ):
            config_path.write_text(json.dumps({"lang": lang}), encoding="utf-8")
            self.assertEqual(self.run_cli("apply", "--if-missing")[0], 0)
            for default_enabled in (True, False):
                with self.subTest(lang=lang, default_enabled=default_enabled):
                    module_id = f"demo-{lang}-{int(default_enabled)}"
                    source = make_module(self.root / module_id, self.base_manifest(
                        id=module_id, defaultEnabled=default_enabled,
                    ))
                    previous = state_path.read_bytes()
                    code, stdout = self.run_cli("module", "install", str(source))
                    self.assertEqual(code, 0)
                    self.assertIn(f"defaultEnabled={str(default_enabled).lower()}", stdout)
                    self.assertIn(expected, stdout)
                    self.assertEqual(state_path.read_bytes(), previous)
                    self.assertEqual(self.run_cli("apply", "--if-missing")[0], 0)
                    self.assertNotIn(module_id, load_json(state_path)["modules"])

    def test_install_rejects_oversized_trees_in_validation_and_copy(self):
        self.modules_dir.mkdir(parents=True)
        installed = make_module(self.modules_dir / "demo", self.base_manifest(), widget="BarModule {}\n")
        previous = (installed / "Widget.qml").read_bytes()
        file_limit = make_module(self.root / "files", self.base_manifest())
        for index in range(499):
            (file_limit / f"file-{index}").touch()
        byte_limit = make_module(self.root / "bytes", self.base_manifest())
        for name in ("asset-a", "asset-b"):
            with (byte_limit / name).open("wb") as asset:
                asset.truncate(3 * 1024 * 1024)
        depth_limit = make_module(self.root / "depth", self.base_manifest())
        depth_limit.joinpath(*(["nested"] * 9)).mkdir(parents=True)
        directory_limit = make_module(self.root / "directories", self.base_manifest())
        for index in range(501):
            (directory_limit / f"dir-{index}").mkdir()

        for source, spanish, english in (
            (file_limit, "500 archivos", "500 files"),
            (byte_limit, "5 MiB en total", "5 MiB total"),
            (depth_limit, "8 niveles de directorios", "8 directory levels"),
            (directory_limit, "500 subdirectorios", "500 subdirectories"),
        ):
            for lang, error in (("es", spanish), ("en", english)):
                with self.subTest(limit=source.name, lang=lang), using_language(lang):
                    with self.assertRaisesRegex(ConfigError, error):
                        validate_module_source(source)
                    with self.assertRaisesRegex(ConfigError, error):
                        install_module_tree(source, self.modules_dir, "demo", overwrite=True)
                    self.assertEqual((installed / "Widget.qml").read_bytes(), previous)
                    self.assertEqual(list(self.modules_dir.iterdir()), [installed])

    def test_install_rejects_invalid_manifests(self):
        cases = [
            ("missing-manifest", None, "BarModule {}\n"),
            ("bad-json", "{invalid", "BarModule {}\n"),
            ("wrong-schema", self.base_manifest(schema=2), "BarModule {}\n"),
            ("missing-name", {k: v for k, v in self.base_manifest().items() if k != "name"}, "BarModule {}\n"),
            ("missing-section", {k: v for k, v in self.base_manifest().items() if k != "defaultSection"}, "BarModule {}\n"),
            ("unknown-field", self.base_manifest(extraField=1), "BarModule {}\n"),
            ("network-auto-enabled", self.base_manifest(network=True, defaultEnabled=True), "BarModule {}\n"),
            ("missing-widget", self.base_manifest(), None),
            ("missing-panel", self.base_manifest(panel="Panel.qml"), "BarModule {}\n"),
            ("bad-id-uppercase", self.base_manifest(id="Demo"), "BarModule {}\n"),
            ("bad-id-underscore", self.base_manifest(id="my_mod"), "BarModule {}\n"),
            ("bundled-conflict", self.base_manifest(id="clock"), "BarModule {}\n"),
            ("retired-conflict", self.base_manifest(id="about"), "BarModule {}\n"),
        ]
        for label, manifest, widget in cases:
            with self.subTest(case=label):
                source = make_module(self.root / label, manifest, widget=widget)
                with self.assertRaises(ConfigError):
                    self.run_cli("module", "install", str(source), answer="s")
        self.assertFalse(self.modules_dir.exists())

    def test_install_and_remove_reject_path_traversal(self):
        traversal_cases = [
            ("id-dotdot", self.base_manifest(id="../evil")),
            ("id-slash", self.base_manifest(id="a/b")),
            ("id-dots", self.base_manifest(id="..")),
            ("widget-dotdot", self.base_manifest(widget="../Widget.qml")),
            ("widget-abs", self.base_manifest(widget="/etc/passwd")),
            ("panel-dotdot", self.base_manifest(panel="../Panel.qml")),
        ]
        for label, manifest in traversal_cases:
            with self.subTest(case=label):
                source = make_module(self.root / label, manifest)
                with self.assertRaises(ConfigError):
                    self.run_cli("module", "install", str(source), answer="s")

        for bad_id in ("../clock", "a/b", "..", "."):
            with self.subTest(remove_id=bad_id), self.assertRaises(ConfigError):
                self.run_cli("module", "remove", bad_id, answer="s")
        self.assertFalse(self.modules_dir.exists())

    def test_install_rejects_escaping_symlinks(self):
        outside_file = self.root / "outside.qml"
        outside_file.write_text("import QtQuick\nItem {}\n", encoding="utf-8")
        outside_dir = self.root / "outside-dir"
        outside_dir.mkdir()
        (outside_dir / "leak.txt").write_text("secret", encoding="utf-8")
        outside_manifest = self.root / "outside-module.json"
        outside_manifest.write_text(json.dumps(self.base_manifest()), encoding="utf-8")

        # 1. Symlinked Widget.qml escaping <dir>
        mod1 = make_module(self.root / "sym-widget", self.base_manifest(), widget=None)
        (mod1 / "Widget.qml").symlink_to(outside_file)
        with self.assertRaises(ConfigError):
            self.run_cli("module", "install", str(mod1), answer="s")

        # 2. Symlinked module.json escaping <dir>
        mod2 = make_module(self.root / "sym-manifest", None)
        (mod2 / "module.json").symlink_to(outside_manifest)
        with self.assertRaises(ConfigError):
            self.run_cli("module", "install", str(mod2), answer="s")

        # 3. Extra file symlink escaping <dir>
        mod3 = make_module(self.root / "sym-extra", self.base_manifest())
        (mod3 / "escape.js").symlink_to(outside_file)
        with self.assertRaises(ConfigError):
            self.run_cli("module", "install", str(mod3), answer="s")

        # 4. Subdirectory symlink escaping <dir>
        mod4 = make_module(self.root / "sym-dir", self.base_manifest())
        (mod4 / "sub").symlink_to(outside_dir, target_is_directory=True)
        with self.assertRaises(ConfigError):
            self.run_cli("module", "install", str(mod4), answer="s")

        # 5. Dangling symlink inside <dir>
        mod5 = make_module(self.root / "sym-dangling", self.base_manifest())
        (mod5 / "broken.js").symlink_to(self.root / "nonexistent")
        with self.assertRaises(ConfigError):
            self.run_cli("module", "install", str(mod5), answer="s")

        # 6. Source directory itself is a symlink
        valid = make_module(self.root / "real-mod", self.base_manifest())
        linked_dir = self.root / "linked-mod"
        linked_dir.symlink_to(valid, target_is_directory=True)
        with self.assertRaises(ConfigError):
            self.run_cli("module", "install", str(linked_dir), answer="s")

        self.assertFalse(self.modules_dir.exists())

    def test_confirmation_rejection_leaves_filesystem_unchanged(self):
        source = make_module(self.root / "confirm-mod", self.base_manifest(id="confirm-mod"))
        for label, kwargs in (
            ("explicit-no", {"isatty": True, "answer": "n"}),
            ("eof", {"isatty": True, "input_side_effect": EOFError}),
            ("non-tty", {"isatty": False}),
        ):
            with self.subTest(install_decline=label):
                code, _ = self.run_cli("module", "install", str(source), **kwargs)
                self.assertEqual(code, 1)
                self.assertFalse((self.modules_dir / "confirm-mod").exists())

        # Subprocess with non-tty stdin (DEVNULL) must decline cleanly.
        env = {**os.environ, "HOME": str(self.home)}
        for key in ("XDG_CONFIG_HOME", "XDG_STATE_HOME", "SWAYSOCK", "WAYLAND_DISPLAY", "DBUS_SESSION_BUS_ADDRESS"):
            env.pop(key, None)
        proc = subprocess.run(  # noqa: S603 - fixed local CLI and test arguments
            [sys.executable, str(ROOT / "bin/swayshellctl"), "module", "install", str(source)],
            stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=10, env=env, check=False,
        )
        self.assertEqual(proc.returncode, 1)
        self.assertFalse((self.modules_dir / "confirm-mod").exists())

        # Install once, then decline removal.
        self.assertEqual(self.run_cli("module", "install", str(source), answer="")[0], 0)
        for label, kwargs in (
            ("explicit-no", {"isatty": True, "answer": "n"}),
            ("eof", {"isatty": True, "input_side_effect": EOFError}),
            ("non-tty", {"isatty": False}),
        ):
            with self.subTest(remove_decline=label):
                code, _ = self.run_cli("module", "remove", "confirm-mod", **kwargs)
                self.assertEqual(code, 1)
                self.assertTrue((self.modules_dir / "confirm-mod").is_dir())

    def test_root_is_rejected_for_module_install_and_remove(self):
        source = make_module(self.root / "root-mod", self.base_manifest(id="root-mod"))
        with patch("os.geteuid", return_value=0):
            with self.assertRaises(ConfigError):
                self.run_cli("module", "install", str(source), answer="s")
            with self.assertRaises(ConfigError):
                self.run_cli("module", "remove", "root-mod", answer="s")

    def test_remove_bundled_module_is_rejected(self):
        for bundled_id in ("clock", "workspaces", "audio"):
            with self.subTest(bundled_id=bundled_id), self.assertRaises(ConfigError):
                self.run_cli("module", "remove", bundled_id, answer="s")
            self.assertTrue((ROOT / "shell/modules" / bundled_id).is_dir())

    def test_remove_window_asks_and_removes_an_enabled_external_module(self):
        source = make_module(self.root / "source",
                             self.base_manifest(id="thermalright-lcd", name="Thermalright LCD"))
        self.assertEqual(self.run_cli("module", "install", str(source), answer="")[0], 0)
        self.assertEqual(self.run_cli("module", "trust", "thermalright-lcd", answer="thermalright-lcd")[0], 0)
        self.assertEqual(self.run_cli("enable", "thermalright-lcd")[0], 0)
        target = self.modules_dir / "thermalright-lcd"
        asked = []
        for accepted, expected in ((False, 1), (True, 0)):
            def answer(question, accepted=accepted):
                asked.append(question)
                return accepted

            with self.subTest(accepted=accepted), patch.dict(GLOBALS, ask_window=answer):
                code, _ = self.run_cli("module", "remove", "--window", "--", "thermalright-lcd",
                                       input_side_effect=AssertionError("asked in the terminal"))
                self.assertEqual(code, expected)
                self.assertEqual(target.is_dir(), not accepted)
        self.assertEqual(asked, [{"action": "remove", "id": "thermalright-lcd", "name": "Thermalright LCD"}] * 2)
        self.assertNotIn("thermalright-lcd", load_json(self.config_dir / "config.json").get("modules", {}))
        self.assertNotIn("thermalright-lcd", load_json(self.state_dir / "resolved.json")["modules"])

    def test_remove_window_disables_a_bundled_module(self):
        with patch.dict(GLOBALS, ask_window=lambda _question: True), patch("subprocess.run") as run:
            self.assertEqual(self.run_cli("module", "remove", "--window", "--", "audio")[0], 0)
        self.assertEqual(run.call_args.args[0][2:], [str(ROOT / "bin/swayshellctl"), "disable", "--", "audio"])
        self.assertTrue((ROOT / "shell/modules/audio").is_dir())

    def test_remove_window_removes_a_module_with_a_broken_manifest(self):
        target = make_module(self.modules_dir / "broken", "{")
        with patch.dict(GLOBALS, ask_window=lambda _question: True):
            self.assertEqual(self.run_cli("module", "remove", "--window", "--", "broken")[0], 0)
        self.assertFalse(target.exists())

    def test_remove_window_notifies_a_failure(self):
        notices = []
        with patch.dict(GLOBALS, notify=notices.append), self.assertRaises(ConfigError):
            self.run_cli("module", "remove", "--window", "--", "missing")
        self.assertEqual(len(notices), 1)
        self.assertIn("missing", notices[0])

    def test_remove_window_says_disable_when_a_bundled_module_cannot_be_disabled(self):
        notices, asked = [], []

        def answer(question):
            asked.append(question)
            return True

        failure = subprocess.CalledProcessError(1, "disable")
        with patch.dict(GLOBALS, ask_window=answer, notify=notices.append), \
                patch("subprocess.run", side_effect=failure), self.assertRaises(subprocess.CalledProcessError):
            self.run_cli("module", "remove", "--window", "--", "audio")
        name = asked[0]["name"]
        self.assertEqual(notices, [GLOBALS["t"]("modules_manager.disable_failed_notice", name=name)])
        catalog = json.loads((ROOT / "i18n/es.json").read_text(encoding="utf-8"))
        self.assertNotIn("eliminar", catalog["modules_manager.disable_failed_notice"])

    def test_remove_window_rejects_core_modules(self):
        def never_ask(_question):
            raise AssertionError("asked")

        for core_id in sorted(manifest_module.CORE_MODULES):
            notices = []
            with self.subTest(core_id=core_id), \
                    patch.dict(GLOBALS, ask_window=never_ask, notify=notices.append), \
                    patch("subprocess.run") as run, self.assertRaises(ConfigError):
                self.run_cli("module", "remove", "--window", "--", core_id)
            run.assert_not_called()
            self.assertEqual(len(notices), 1)

    def test_notify_doubles_the_backslashes_of_third_party_text(self):
        with patch("subprocess.run") as run:
            GLOBALS["notify"]("a\\nb")
        self.assertEqual(run.call_args.args[0][-1], "a\\\\nb")

    def test_the_english_title_for_a_bundled_module_says_disable(self):
        catalog = json.loads((ROOT / "i18n/en.json").read_text(encoding="utf-8"))
        self.assertEqual(catalog["modules_manager.disable_title"], "Disable this module?")

    def test_remove_local_module_disables_and_deletes_only_that_folder(self):
        alpha = make_module(self.root / "alpha", self.base_manifest(id="alpha", name="Alpha"))
        beta = make_module(self.root / "beta", self.base_manifest(id="beta", name="Beta"))
        self.assertEqual(self.run_cli("module", "install", str(alpha), answer="")[0], 0)
        self.assertEqual(self.run_cli("module", "install", str(beta), answer="")[0], 0)

        self.assertEqual(self.run_cli("module", "trust", "alpha", answer="alpha")[0], 0)
        self.assertEqual(self.run_cli("enable", "alpha")[0], 0)
        self.assertIn("alpha", load_json(self.state_dir / "resolved.json")["modules"])
        self.assertTrue(load_json(self.config_dir / "config.json")["modules"]["alpha"]["enabled"])
        self.assertTrue((self.state_dir / "module-trust/code/alpha").is_dir())

        code, _ = self.run_cli("module", "remove", "alpha", answer="")
        self.assertEqual(code, 0)
        self.assertFalse((self.modules_dir / "alpha").exists())
        self.assertFalse((self.state_dir / "module-trust/alpha.json").exists())
        self.assertFalse((self.state_dir / "module-trust/code/alpha").exists())
        self.assertTrue((self.modules_dir / "beta/module.json").is_file())
        self.assertNotIn("alpha", load_json(self.config_dir / "config.json").get("modules", {}))
        self.assertNotIn("alpha", load_json(self.state_dir / "resolved.json")["modules"])

        code, listed = self.run_cli("list", "--json")
        self.assertEqual(code, 0)
        ids = {row["id"] for row in json.loads(listed)}
        self.assertNotIn("alpha", ids)
        self.assertIn("beta", ids)

        with self.assertRaises(ConfigError):
            self.run_cli("module", "remove", "alpha", answer="s")

    def test_remove_rejects_trust_symlinks_before_deleting_module(self):
        target = make_module(self.modules_dir / "demo", self.base_manifest())
        trust_dir = self.state_dir / "module-trust"
        external = self.root / "external"
        external.mkdir()
        sentinel = external / "sentinel"
        sentinel.write_text("preserved", encoding="utf-8")
        for linked_path in (trust_dir, trust_dir / "code"):
            with self.subTest(path=linked_path):
                linked_path.parent.mkdir(parents=True, exist_ok=True)
                linked_path.symlink_to(external, target_is_directory=True)
                try:
                    with self.assertRaises(ConfigError):
                        self.run_cli("module", "remove", "demo", answer="s")
                    self.assertTrue((target / "module.json").is_file())
                    self.assertTrue((target / "Widget.qml").is_file())
                    self.assertTrue(linked_path.is_symlink())
                    self.assertEqual(sentinel.read_text(encoding="utf-8"), "preserved")
                finally:
                    linked_path.unlink()

    def test_taskbar_example_validates_installs_enables_and_removes(self):
        example = ROOT / "examples/modules/taskbar"
        source_root, module = validate_module_source(example, bundled_root=ROOT / "shell/modules")
        self.assertEqual(source_root, example.resolve())
        self.assertEqual(module["id"], "taskbar")
        self.assertFalse(module["network"])
        self.assertFalse(module["defaultEnabled"])
        self.assertTrue(module["widget"].endswith("/Widget.qml"))

        qml = (example / "Widget.qml").read_text(encoding="utf-8")
        self.assertNotIn("import Quickshell", qml)
        self.assertIn("BarModule", qml)
        self.assertIn("services?.windows", qml)
        self.assertRegex(qml, r"\bicon:\s*Icons\.glyph\(")
        self.assertNotRegex(qml, r"\blabel\s*:")

        self.assertEqual(self.run_cli("module", "install", str(example), answer="")[0], 0)
        self.assertTrue((self.modules_dir / "taskbar/Widget.qml").is_file())
        self.assertEqual(self.run_cli("module", "trust", "taskbar", answer="taskbar")[0], 0)
        self.assertEqual(self.run_cli("enable", "taskbar")[0], 0)
        runtime = load_json(self.state_dir / "resolved.json")
        self.assertIn("taskbar", runtime["modules"])
        self.assertEqual(runtime["modules"]["taskbar"]["settings"], {
            "max-items": 6, "max-chars": 20, "current-screen": True,
        })

        self.assertEqual(self.run_cli("module", "remove", "taskbar", answer="")[0], 0)
        self.assertFalse((self.modules_dir / "taskbar").exists())
        self.assertNotIn("taskbar", load_json(self.state_dir / "resolved.json")["modules"])

    def scan(self, source):
        code, stdout = self.run_cli("module", "scan", str(source), isatty=False)
        self.assertEqual(code, 0)
        return json.loads(stdout)

    def install_reviewed(self, source, sha256, *extra, path=None, isatty=False, **answers):
        """What the graphical window runs: confirmed hash, no terminal, no questions, never replacing a module."""
        args = ["module", "install", "--yes", "--no-overwrite", f"--sha256={sha256}", *extra]
        if path is not None:
            args.append(f"--path={path}")
        if "answer" not in answers:
            answers.setdefault("input_side_effect", AssertionError("asked"))
        return self.run_cli(*args, "--", str(source), isatty=isatty, **answers)

    def test_kind_defaults_to_module_accepts_driver_and_rejects_anything_else(self):
        bundled = ROOT / "shell/modules"
        for index, (declared, expected) in enumerate(((None, "module"), ("module", "module"), ("driver", "driver"))):
            with self.subTest(kind=declared):
                manifest = self.base_manifest() if declared is None else self.base_manifest(kind=declared)
                source = make_module(self.root / f"kind-{index}", manifest)
                self.assertEqual(validate_module_source(source, bundled_root=bundled)[1]["kind"], expected)
        for index, declared in enumerate(("plugin", "Driver", "", 3, None, ["driver"])):
            with self.subTest(invalid=declared):
                source = make_module(self.root / f"bad-kind-{index}", self.base_manifest(kind=declared))
                with self.assertRaises(ConfigError):
                    validate_module_source(source, bundled_root=bundled)

    def test_kind_is_not_overwritten_by_the_type_of_a_setting(self):
        bundled = ROOT / "shell/modules"
        settings = {"limit": {"type": "int", "default": 1, "min": 0}, "flag": {"type": "bool", "default": False}}
        for declared in ("module", "driver"):
            with self.subTest(kind=declared):
                source = make_module(self.root / f"typed-{declared}",
                                     self.base_manifest(kind=declared, settings=settings))
                self.assertEqual(validate_module_source(source, bundled_root=bundled)[1]["kind"], declared)

    def test_report_and_module_block_tell_a_driver_from_a_module(self):
        source = make_module(self.root / "drv", self.base_manifest(id="drv", kind="driver"))
        self.config_dir.mkdir(parents=True, exist_ok=True)
        (self.config_dir / "config.json").write_text(json.dumps({"lang": "en"}), encoding="utf-8")
        with using_language("en"):
            code, stdout = self.run_cli("module", "install", str(source), answer="")
            self.assertEqual(code, 0)
            self.assertIn("Kind: Driver", stdout)
            code, stdout = self.run_cli("list", "--json")
        self.assertEqual(code, 0)
        # `list --json` prints the report as a list of entries, one per module, each with its id.
        entries = json.loads([line for line in stdout.splitlines() if line.startswith("[")][-1])
        report = {entry["id"]: entry for entry in entries}
        self.assertEqual(report["drv"]["kind"], "driver")
        others = [entry for name, entry in report.items() if name != "drv" and "kind" in entry]
        self.assertTrue(others)
        self.assertEqual({entry["kind"] for entry in others}, {"module"})

    def test_scan_lists_modules_and_drivers_without_running_or_following_anything(self):
        source = self.root / "repository"
        make_module(source / "alpha", self.base_manifest(id="alpha", name="Alpha"))
        make_module(source / "drivers/beta", self.base_manifest(
            id="beta", kind="driver", network=True, permissions=["network"],
            packages={"required": ["pkg-a"], "optional": ["pkg-b"]}))
        make_module(source / "drivers/broken", "{not json")
        make_module(source / ".hidden/gamma", self.base_manifest(id="gamma"))
        # A module found does not hide what is inside it, and a link is never followed.
        make_module(source / "alpha/nested", self.base_manifest(id="nested"))
        outside = make_module(self.root / "outside", self.base_manifest(id="outside"))
        (source / "linked").symlink_to(outside, target_is_directory=True)
        (source / "alpha/Run.py").write_text("raise SystemExit('executed')\n", encoding="utf-8")

        result = self.scan(source)
        self.assertEqual([entry["path"] for entry in result["modules"]], ["alpha", "drivers/beta", "drivers/broken"])
        self.assertFalse(result["truncated"])
        self.assertEqual(result["commit"], "")
        alpha, beta, broken = result["modules"]
        self.assertEqual((alpha["id"], alpha["kind"], alpha["network"]), ("alpha", "module", False))
        self.assertEqual((beta["id"], beta["kind"], beta["network"]), ("beta", "driver", True))
        self.assertEqual(beta["packages"], {"required": ["pkg-a"], "optional": ["pkg-b"]})
        self.assertEqual(beta["permissions"], ["network"])
        self.assertEqual(alpha["sha256"], module_fingerprint(source / "alpha")["sha256"])
        self.assertIn("error", broken)
        self.assertNotIn("id", broken)
        self.assertFalse(self.modules_dir.exists())

    def test_scan_stops_at_its_limits_and_rejects_bad_roots(self):
        deep = self.root / "deep"
        make_module(deep / "a/b/c/d", self.base_manifest(id="found"))
        make_module(deep / "p/q/r/s/t", self.base_manifest(id="toodeep"))
        make_module(deep / "x/y/z/w/v", self.base_manifest(id="beyond"))
        self.assertEqual([entry["path"] for entry in self.scan(deep)["modules"]], ["a/b/c/d"])

        crowded = self.root / "crowded"
        for number in range(SCAN_MAX_MODULES + 1):
            make_module(crowded / f"m{number:03d}", self.base_manifest(id=f"m{number:03d}"))
        result = self.scan(crowded)
        self.assertEqual(len(result["modules"]), SCAN_MAX_MODULES)
        self.assertTrue(result["truncated"])

        with self.assertRaises(ConfigError):
            self.run_cli("module", "scan", str(self.root / "missing"))
        (self.root / "link").symlink_to(crowded, target_is_directory=True)
        with self.assertRaises(ConfigError):
            self.run_cli("module", "scan", str(self.root / "link"))

    def test_scan_reads_each_candidate_once_from_a_private_copy_so_data_and_hash_cannot_differ(self):
        source = self.root / "repository"
        alpha = make_module(source / "alpha", self.base_manifest(id="alpha", name="Alpha"))
        original = module_fingerprint(alpha)["sha256"]
        real_validate = manifest_module.validate_manifest
        real_fingerprint = manifest_module.module_fingerprint
        seen = {}

        def swap_the_source_after_it_was_copied(data, directory, **options):
            seen["validated"] = Path(directory)
            seen["modes"] = (stat.S_IMODE(directory.stat().st_mode), stat.S_IMODE(directory.parent.stat().st_mode))
            (alpha / "module.json").write_text(json.dumps(self.base_manifest(id="alpha", name="Swapped")),
                                               encoding="utf-8")
            (alpha / "Widget.qml").write_text("import QtQuick\nBarModule { text: 'swapped' }\n", encoding="utf-8")
            return real_validate(data, directory, **options)

        def remember_what_is_hashed(directory):
            seen["hashed"] = Path(directory)
            return real_fingerprint(directory)

        with patch.object(manifest_module, "validate_manifest", swap_the_source_after_it_was_copied), \
                patch.object(manifest_module, "module_fingerprint", remember_what_is_hashed):
            (entry,) = manifest_module.scan_modules(source)["modules"]
        # The name shown and the hash come from the copy, which the later change did not reach.
        self.assertEqual((entry["name"], entry["sha256"]), ("Alpha", original))
        # Both were taken from the same private copy, outside the source, which is gone afterwards.
        self.assertEqual(seen["validated"], seen["hashed"])
        self.assertFalse(seen["validated"].is_relative_to(source))
        self.assertEqual(seen["modes"], (0o700, 0o700))
        self.assertFalse(seen["validated"].exists())
        self.assertFalse(seen["validated"].parent.exists())

    def test_scan_rejects_a_path_it_cannot_show_unchanged_and_offers_nothing_for_it(self):
        source = self.root / "repository"
        make_module(source / "good", self.base_manifest(id="good"))
        make_module(source / ("x" * 250), self.base_manifest(id="long"))
        make_module(source / "bell\x07", self.base_manifest(id="bell"))
        make_module(source / "back\\slash", self.base_manifest(id="slash"))
        make_module(source / "uni\u202ecode", self.base_manifest(id="bidi"))
        by_id = {entry.get("id"): entry for entry in self.scan(source)["modules"]}
        self.assertEqual(by_id["good"]["path"], "good")
        self.assertNotIn("error", by_id["good"])
        rejected = [entry for entry in self.scan(source)["modules"] if entry["path"] != "good"]
        self.assertEqual(len(rejected), 4)
        for entry in rejected:
            with self.subTest(path=entry["path"]):
                self.assertIn("error", entry)
                for field in ("id", "sha256", "name"):
                    self.assertNotIn(field, entry)
                # What is shown for it is plain, short and never a path that could be passed back as --path.
                self.assertLessEqual(len(entry["path"]), 240)
                self.assertTrue(entry["path"].isascii())

    def test_a_link_as_the_root_is_rejected_by_scan_and_by_install_path_alike(self):
        source = self.root / "source"
        make_module(source / "real", self.base_manifest(id="real"))
        linked = self.root / "linked"
        linked.symlink_to(source, target_is_directory=True)
        with self.assertRaises(ConfigError):
            self.run_cli("module", "scan", str(linked))
        with self.assertRaises(ConfigError):
            module_subdirectory(linked, "real")
        with self.assertRaises(ConfigError):
            self.run_cli("module", "install", "--yes", "--path=real", "--", str(linked))
        self.assertFalse(self.modules_dir.exists())

    def test_subfolder_paths_cannot_leave_the_source_or_cross_a_link(self):
        for good in ("a", "a/b", "drivers/beta-1"):
            with self.subTest(good=good):
                self.assertEqual(clean_subpath(good), good)
        for bad in ("", ".", "..", "../a", "a/../b", "/a", ".hidden/a", "a/.hidden", "a\\b", "a\nb", 5, None, "x" * 600):
            with self.subTest(bad=bad), self.assertRaises(ConfigError):
                clean_subpath(bad)
        source = self.root / "source"
        make_module(source / "real", self.base_manifest(id="real"))
        (source / "link").symlink_to(source / "real", target_is_directory=True)
        self.assertEqual(module_subdirectory(source, "real"), source / "real")
        self.assertEqual(module_subdirectory(source, None), source)
        with self.assertRaises(ConfigError):
            module_subdirectory(source, "link")
        with self.assertRaises(ConfigError):
            module_subdirectory(source, "missing")
        for bad in ("../source/real", "/etc", ".git/x", "link"):
            with self.subTest(install=bad), self.assertRaises(ConfigError):
                self.run_cli("module", "install", "--yes", f"--path={bad}", "--", str(source))
        self.assertFalse(self.modules_dir.exists())

    def test_reviewed_install_publishes_exactly_the_hash_the_window_showed_and_never_authorizes(self):
        source = self.root / "repository"
        make_module(source / "drivers/beta", self.base_manifest(id="beta", kind="driver"))
        entry = self.scan(source)["modules"][0]
        code, _stdout = self.install_reviewed(source, entry["sha256"], path=entry["path"])
        self.assertEqual(code, 0)
        # The hash is an input of install (what the window showed); trusting prints it again before asking.
        installed = self.modules_dir / "beta"
        self.assertEqual(module_fingerprint(installed)["sha256"], entry["sha256"])
        modules, errors = discover(self.modules_dir, trust_dir=self.state_dir / "module-trust")
        self.assertFalse(errors)
        # Installing is not authorizing: nobody typed the ID.
        self.assertFalse(modules["beta"]["trusted"])
        self.assertFalse((self.state_dir / "module-trust/beta.json").exists())
        self.assertEqual(modules["beta"]["kind"], "driver")
        # Installing from a subfolder of a local folder does not write origin metadata.
        self.assertFalse((installed / ".source.json").exists())

    def test_enabling_after_a_reviewed_install_still_needs_the_id_typed_in_a_terminal(self):
        source = self.root / "repository"
        other = make_module(source / "other", self.base_manifest(id="other"))
        reviewed = module_fingerprint(other)["sha256"]
        # Without a terminal the hash does not stand in for a person: installed, but neither trusted nor enabled.
        code, _ = self.install_reviewed(source, reviewed, "--enable", path="other")
        self.assertEqual(code, 1)
        self.assertTrue((self.modules_dir / "other").is_dir())
        self.assertFalse((self.state_dir / "module-trust/other.json").exists())
        self.assertNotIn("other", (load_json(self.state_dir / "resolved.json") if
                                   (self.state_dir / "resolved.json").exists() else {}).get("modules", []))
        self.run_cli("module", "remove", "other", "--yes", isatty=False)

        # With a terminal, a wrong answer does not authorize either; the right one does.
        code, _ = self.install_reviewed(source, reviewed, "--enable", path="other", isatty=True, answer="")
        self.assertEqual(code, 1)
        self.assertFalse((self.state_dir / "module-trust/other.json").exists())
        self.run_cli("module", "remove", "other", "--yes", isatty=False)
        code, _ = self.install_reviewed(source, reviewed, "--enable", path="other", isatty=True, answer="other")
        self.assertEqual(code, 0)
        self.assertIn("other", load_json(self.state_dir / "resolved.json")["modules"])

    def test_no_overwrite_refuses_to_replace_an_installed_module_before_anything_is_published(self):
        source = make_module(self.root / "source", self.base_manifest())
        reviewed = module_fingerprint(source)["sha256"]
        self.assertEqual(self.install_reviewed(source, reviewed)[0], 0)
        installed = self.modules_dir / "demo"
        before = module_fingerprint(installed)["sha256"]
        (source / "Widget.qml").write_text("import QtQuick\nimport qs.core\nBarModule { text: 'v2' }\n",
                                           encoding="utf-8")
        with self.assertRaises(ConfigError):
            self.install_reviewed(source, module_fingerprint(source)["sha256"])
        self.assertEqual(module_fingerprint(installed)["sha256"], before)
        # Without the flag the usual confirmed replacement still works.
        self.assertEqual(self.run_cli("module", "install", "--yes", "--", str(source))[0], 0)
        self.assertNotEqual(module_fingerprint(installed)["sha256"], before)

    def test_no_overwrite_is_enforced_under_the_lock_even_if_the_module_appears_after_the_first_check(self):
        source = make_module(self.root / "source", self.base_manifest())
        reviewed = module_fingerprint(source)["sha256"]
        rival = self.modules_dir / "demo"
        real_info = GLOBALS["module_info"]

        def another_install_wins_the_race(module, shown):
            real_info(module, shown)
            make_module(rival, self.base_manifest(name="Rival"))

        with patch.dict(GLOBALS, module_info=another_install_wins_the_race), \
                self.assertRaises(ConfigError) as caught:
            self.install_reviewed(source, reviewed)
        self.assertEqual(str(caught.exception), t("cli.module_exists", id="demo"))
        self.assertEqual(load_json(rival / "module.json")["name"], "Rival")
        self.assertEqual(list(self.modules_dir.glob(".demo.*")), [])
        # Without the flag the module that appeared is still replaced, after the usual confirmation.
        with patch.dict(GLOBALS, module_info=another_install_wins_the_race):
            self.assertEqual(self.run_cli("module", "install", "--yes", "--", str(source))[0], 0)
        self.assertEqual(load_json(rival / "module.json")["name"], "Demo")

    def test_install_aborts_when_the_repository_is_not_at_the_commit_that_was_reviewed(self):
        repo = make_module(self.root / "repo", self.base_manifest())
        self.git(repo, "init", "--quiet")
        first = self.git_revision(repo)
        url = repo.as_uri()
        self.env["GIT_ALLOW_PROTOCOL"] = "file"
        with patch("swayshell.manifest.MODULE_GIT_PROTOCOLS", ("https", "file")), \
                patch("tempfile.tempdir", self.root):
            reviewed = self.scan(url)
            self.assertEqual(reviewed["commit"], first)
            # The repository moves between the scan and the install, which clone separately.
            (repo / "Widget.qml").write_text("import QtQuick\nimport qs.core\nBarModule { text: 'v2' }\n",
                                             encoding="utf-8")
            second = self.git_revision(repo, first)
            with self.assertRaises(ConfigError) as caught:
                self.install_reviewed(url, reviewed["modules"][0]["sha256"], f"--commit={first}")
            self.assertEqual(str(caught.exception), t("cli.module_commit_mismatch"))
            self.assertFalse((self.modules_dir / "demo").exists())
            # A commit given for a local folder cannot match either: nothing is installed.
            local = make_module(self.root / "local", self.base_manifest(id="local"))
            with self.assertRaises(ConfigError):
                self.install_reviewed(local, module_fingerprint(local)["sha256"], f"--commit={first}")
            self.assertFalse((self.modules_dir / "local").exists())
            # Reviewing the new state and installing it with its own commit works and records that commit.
            again = self.scan(url)
            self.assertEqual(again["commit"], second)
            code, _ = self.install_reviewed(url, again["modules"][0]["sha256"], f"--commit={second}")
            self.assertEqual(code, 0)
            self.assertEqual(load_json(self.modules_dir / "demo/.source.json"), {"url": url, "commit": second})
            self.assertEqual(list(self.root.glob("swayshell-module-*")), [])
        for value in ("abc1234", "G" * 40, first.upper()):
            with self.subTest(commit=value), self.assertRaises(SystemExit), patch("sys.stderr", StringIO()):
                self.run_cli("module", "install", f"--commit={value}", "--", str(self.root))

    def test_a_git_install_shows_the_whole_commit_and_the_content_hash_before_asking(self):
        repo = make_module(self.root / "repo", self.base_manifest())
        self.git(repo, "init", "--quiet")
        commit = self.git_revision(repo)
        self.env["GIT_ALLOW_PROTOCOL"] = "file"
        asked = []

        def decline(_prompt):
            asked.append(True)
            return "n"

        with patch("swayshell.manifest.MODULE_GIT_PROTOCOLS", ("https", "file")), \
                patch("tempfile.tempdir", self.root):
            code, stdout = self.run_cli("module", "install", repo.as_uri(), input_side_effect=decline)
        self.assertEqual((code, asked), (1, [True]))
        self.assertIn(commit, stdout)
        self.assertIn(module_fingerprint(repo)["sha256"], stdout)

    def test_a_scan_never_keeps_more_than_one_private_copy_in_the_temporary_folder(self):
        scratch = self.root / "scratch"
        scratch.mkdir()
        source = self.root / "repository"
        for number in range(4):
            make_module(source / f"m{number}", self.base_manifest(id=f"m{number}"))
        # A candidate that fails halfway through the copy must not leave its copy behind either.
        make_module(source / "m1b", self.base_manifest(id="m1b"), extra={"big.bin": "0" * (6 * 1024 * 1024)})
        real_copy = manifest_module._process_module_tree
        copies_at_once = []

        def count_copies(root, target=None, **options):
            if target is not None:
                copies_at_once.append(len(list(scratch.glob("swayshell-scan-*"))))
            return real_copy(root, target, **options)

        with patch("tempfile.tempdir", scratch), patch.object(manifest_module, "_process_module_tree", count_copies):
            modules = manifest_module.scan_modules(source)["modules"]
        self.assertEqual(len(modules), 5)
        self.assertEqual([entry["path"] for entry in modules if "error" in entry], ["m1b"])
        self.assertEqual(copies_at_once, [1] * 5)
        self.assertEqual(list(scratch.iterdir()), [])

    def test_changed_content_aborts_install_and_authorization(self):
        source = make_module(self.root / "source", self.base_manifest())
        reviewed = module_fingerprint(source)["sha256"]
        (source / "Widget.qml").write_text("import QtQuick\nimport qs.core\nBarModule { text: 'swapped' }\n",
                                           encoding="utf-8")
        with self.assertRaises(ConfigError):
            self.install_reviewed(source, reviewed)
        with self.assertRaises(ConfigError):
            self.install_reviewed(source, "0" * 64)
        self.assertFalse((self.modules_dir / "demo").exists())
        self.assertFalse((self.state_dir / "module-trust/demo.json").exists())

        # An installed module that changed after the review is not authorized either.
        self.assertEqual(self.run_cli("module", "install", "--yes", "--", str(source))[0], 0)
        shown = module_fingerprint(self.modules_dir / "demo")["sha256"]
        (self.modules_dir / "demo/Widget.qml").write_text("changed after the review", encoding="utf-8")
        with self.assertRaises(ConfigError):
            self.run_cli("module", "trust", f"--sha256={shown}", "--", "demo", isatty=False)
        self.assertFalse((self.state_dir / "module-trust/demo.json").exists())

    def test_a_reviewed_hash_only_aborts_it_never_authorizes_without_the_id_typed_in_a_terminal(self):
        make_module(self.modules_dir / "demo", self.base_manifest())
        shown = module_fingerprint(self.modules_dir / "demo")["sha256"]
        trusted_file = self.state_dir / "module-trust/demo.json"
        # A different hash aborts before anything is asked, with or without a terminal.
        for isatty in (False, True):
            with self.subTest(mismatch=isatty), self.assertRaises(ConfigError):
                self.run_cli("module", "trust", "--sha256=" + "f" * 64, "--", "demo", isatty=isatty,
                             input_side_effect=AssertionError("asked"))
        # The right hash without a terminal does not authorize and asks nothing.
        code, stdout = self.run_cli("module", "trust", f"--sha256={shown}", "--", "demo", isatty=False,
                                    input_side_effect=AssertionError("asked"))
        self.assertEqual(code, 1)
        self.assertIn("demo", stdout)
        self.assertFalse(trusted_file.exists())
        # In a terminal anything but the typed ID cancels, even with the right hash.
        for answer in ("", "y", "s", "DEMO"):
            with self.subTest(answer=answer):
                self.assertEqual(self.run_cli("module", "trust", f"--sha256={shown}", "--", "demo",
                                              answer=answer)[0], 1)
                self.assertFalse(trusted_file.exists())
        code, _ = self.run_cli("module", "trust", f"--sha256={shown}", "--", "demo", answer="demo")
        self.assertEqual(code, 0)
        modules, _ = discover(self.modules_dir, trust_dir=self.state_dir / "module-trust")
        self.assertTrue(modules["demo"]["trusted"])
        # `install --trust` no longer exists; a malformed hash is rejected by the parser.
        for arguments in (("module", "install", "--trust", "--", str(self.root)),
                          ("module", "install", "--yes", "--trust", "--sha256=" + shown, "--", str(self.root)),
                          ("module", "install", "--sha256=nothex", "--", str(self.root)),
                          ("module", "trust", "--sha256=" + "A" * 64, "--", "demo")):
            with self.subTest(arguments=arguments), self.assertRaises(SystemExit), \
                    patch("sys.stderr", StringIO()):
                self.run_cli(*arguments)

    def test_git_module_from_a_subfolder_is_updated_from_that_subfolder(self):
        repo = make_module(self.root / "repository", self.base_manifest(id="decoy"))
        make_module(repo / "drivers/beta", self.base_manifest(id="beta", kind="driver"))
        self.git(repo, "init", "--quiet")
        first = self.git_revision(repo)
        url = repo.as_uri()
        self.env["GIT_ALLOW_PROTOCOL"] = "file"
        with patch("swayshell.manifest.MODULE_GIT_PROTOCOLS", ("https", "file")), \
                patch("tempfile.tempdir", self.root):
            result = self.run_cli("module", "scan", url, isatty=False)
            listed = json.loads(result[1])
            self.assertEqual(listed["commit"], first)
            self.assertEqual(listed["source"], url)
            self.assertEqual([entry["path"] for entry in listed["modules"]], ["."])
            beta = make_module(repo / "drivers/beta", self.base_manifest(id="beta", kind="driver"))
            self.assertEqual(self.run_cli("module", "install", "--yes", "--path=drivers/beta", "--", url)[0], 0)
            installed = self.modules_dir / "beta"
            self.assertEqual(load_json(installed / ".source.json"),
                             {"url": url, "commit": first, "path": "drivers/beta"})
            self.assertFalse((self.modules_dir / "decoy").exists())

            (beta / "Widget.qml").write_text("import qs.core\nBarModule { text: 'v2' }\n", encoding="utf-8")
            second = self.git_revision(repo, first)
            self.assertEqual(self.run_cli("module", "update", "beta", "--yes", isatty=False)[0], 0)
            self.assertIn("v2", (installed / "Widget.qml").read_text(encoding="utf-8"))
            self.assertEqual(load_json(installed / ".source.json"),
                             {"url": url, "commit": second, "path": "drivers/beta"})
            self.assertEqual(list(self.root.glob("swayshell-module-*")), [])

    def test_module_manager_window_runs_only_swayshellctl_as_the_user_and_shows_third_party_text_as_text(self):
        window = (ROOT / "shell/core/ModuleManagerWindow.qml").read_text(encoding="utf-8")
        code = re.sub(r"//[^\n]*", "", window)
        for forbidden in ("sudo", "pkexec", "bash", "\"sh\"", "-c\"", "Timer", "callLater", "Component.onCompleted",
                          "textFormat: Text.RichText", "Text.StyledText", "Text.AutoText", "running: true"):
            with self.subTest(forbidden=forbidden):
                self.assertNotIn(forbidden, code)
        # The only Text type is the plain one; a second one would need its own PlainText.
        self.assertEqual(len(re.findall(r"\bText\s*\{", code)), 1)
        self.assertIn("component StatusText: Text {\n        color: Theme.muted\n        textFormat: Text.PlainText", code)
        # The second path is the progress window that installs the missing programs, and nothing else.
        self.assertEqual(code.count("Quickshell.shellPath("), 2)
        self.assertEqual(code.count('Quickshell.shellPath("core/task_runner.py"),'), 1)
        self.assertIn('readonly property string controller: Quickshell.shellPath("../bin/swayshellctl")', code)
        self.assertIn("controller, ...args]", code)
        self.assertIn('"/usr/bin/systemd-run", "--user"', code)
        # The confirmed hash travels to swayshellctl, which compares it before installing; the window
        # never authorizes by itself and never replaces a module that exists.
        self.assertIn('"module", "install", "--yes", "--no-overwrite", "--sha256=" + reviewed', code)
        self.assertIn('run("install", [...args, "--", foundSource])', code)
        # The commit shown in the review travels too: the install clones again and aborts if it differs.
        self.assertIn('args.push("--commit=" + commit)', code)
        self.assertIn("const commit = found?.commit ?? \"\"", code)
        # The review of an installed module is refused unless it is the module asked for.
        self.assertIn("inspectingId = current.id", code)
        self.assertIn("entry.id !== inspectingId || entry.id !== current?.id", code)
        for authorizing in ("--trust", "--enable=\" + chosen"):
            self.assertNotIn(authorizing, code)
        # Authorizing is a person pressing Yes in the window swayshellctl opens: no terminal from here.
        self.assertIn('run("authorize", ["module", "trust", "--window", "--sha256=" + chosen.sha256, "--", '
                      "chosen.id])", code)
        self.assertEqual(len(re.findall(r'"module", "trust"', code)), 1)
        for gone in ("terminalCommand", "ThemedTerminal", "authorizer"):
            self.assertNotIn(gone, code)
        # A review of another module, a new search and closing the window never inherit "enable afterwards".
        for function in ("close", "review", "reviewInstalled", "leaveReview"):
            body = re.search(rf"function {function}\([^)]*\)[^{{]*\{{(.*?)\n    \}}", code, re.DOTALL)
            with self.subTest(function=function):
                self.assertIsNotNone(body)
                self.assertIn("enableAfter = false", body.group(1))
        # A list that failed to load blocks nothing by itself: the install refuses to replace on its own.
        self.assertIn('"--no-overwrite"', code)
        # Each row shows its name plus a second line with id, type and state; the whole row is a button.
        self.assertGreaterEqual(code.count("delegate: ModuleRow {"), 2)
        self.assertIn("component ModuleRow: ListRow {", code)
        self.assertIn("contextLabel", code)
        self.assertIn("Theme.menuDetailHeight", code)
        # Nothing of a module or repository reaches the screen without plainText.
        shown = set(re.findall(r"window\.plain\(modelData\.(\w+)", code))
        self.assertLessEqual({"name", "path", "id", "error"}, shown)
        for field in ("name", "path"):
            bare = re.findall(rf"(?<!plain\()modelData\.{field}\b", code)
            self.assertEqual(bare, [], field)
        keys = set(re.findall(r'I18n\.t\("(modules_manager\.[a-z_]+)"', code))
        keys |= set(re.findall(r'"(modules_manager\.[a-z_]+)"', code))
        self.assertTrue(keys)
        for language in ("es", "en"):
            catalog = json.loads((ROOT / f"i18n/{language}.json").read_text(encoding="utf-8"))
            self.assertFalse(keys - catalog.keys(), (language, sorted(keys - catalog.keys())))
            for name in ("modules_manager.kind_module", "modules_manager.kind_driver", "startmenu.module_manager"):
                self.assertIn(name, catalog)
        self.assertIn("ModuleManagerWindow 1.0 ModuleManagerWindow.qml",
                      (ROOT / "shell/core/qmldir").read_text(encoding="utf-8"))
        shell = (ROOT / "shell/shell.qml").read_text(encoding="utf-8")
        self.assertIn("moduleManager: moduleManagerWindow", shell)
        self.assertIn("ModuleManagerWindow { id: moduleManagerWindow }", shell)
        menu = (ROOT / "shell/modules/startmenu/Panel.qml").read_text(encoding="utf-8")
        self.assertIn('item("module-manager", "startmenu.module_manager", "package",', menu)
        self.assertIn('services?.moduleManager', menu)

    def test_the_module_manager_starts_with_the_official_repository_already_written(self):
        window = (ROOT / "shell/core/ModuleManagerWindow.qml").read_text(encoding="utf-8")
        code = re.sub(r"(?m)^\s*//[^\n]*", "", window)
        self.assertIn('readonly property string officialSource: "https://github.com/gsus67/swayshell-modulos"', code)
        field = re.search(r"ThemedField \{\s*id: sourceField(.*?)\n                \}", code, re.DOTALL)
        self.assertIsNotNone(field)
        self.assertIn("text: window.officialSource", field.group(1))
        # An emptied field gets it back on the next opening; another address that was written is kept.
        opening = re.search(r"function openOn\([^)]*\)[^{]*\{(.*?)\n    \}", code, re.DOTALL).group(1)
        self.assertIn('if (sourceField.text.trim() === "")\n            sourceField.text = officialSource;', opening)
        # Having it written is not asking for it: nothing is downloaded until the button or Enter.
        self.assertNotIn("look()", opening)
        self.assertEqual(len(re.findall(r"window\.look\(\)", code)), 2)
        self.assertIn('I18n.t("modules_manager.source_hint")', code)
        for language in ("es", "en"):
            catalog = json.loads((ROOT / f"i18n/{language}.json").read_text(encoding="utf-8"))
            self.assertIn(catalog["modules_manager.look"], catalog["modules_manager.source_hint"])

    def test_a_repository_with_one_folder_per_module_installs_only_the_chosen_one(self):
        repo = self.root / "repo"
        make_module(repo / "alpha", self.base_manifest(id="alpha"))
        make_module(repo / "beta", self.base_manifest(id="beta"))
        self.git(repo, "init", "--quiet")
        commit = self.git_revision(repo)
        url = repo.as_uri()
        self.env["GIT_ALLOW_PROTOCOL"] = "file"
        with patch("swayshell.manifest.MODULE_GIT_PROTOCOLS", ("https", "file")), \
                patch("tempfile.tempdir", self.root):
            found = self.scan(url)
            self.assertEqual([(entry["path"], entry["id"]) for entry in found["modules"]],
                             [("alpha", "alpha"), ("beta", "beta")])
            self.assertFalse((self.modules_dir / "alpha").exists() or (self.modules_dir / "beta").exists())
            code, _ = self.install_reviewed(url, found["modules"][1]["sha256"], f"--commit={commit}",
                                            path="beta")
        self.assertEqual(code, 0)
        self.assertTrue((self.modules_dir / "beta").is_dir())
        self.assertFalse((self.modules_dir / "alpha").exists())
        self.assertEqual(list(self.root.glob("swayshell-module-*")), [])

    def test_a_repository_that_cannot_be_downloaded_says_to_check_the_connection(self):
        url = (self.root / "unreachable").as_uri()
        self.env["GIT_ALLOW_PROTOCOL"] = "file"
        for language, hint in (("es", "conexión a internet"), ("en", "internet connection")):
            # main() takes the language from the config, over the one of this process.
            self.config_dir.mkdir(parents=True, exist_ok=True)
            (self.config_dir / "config.json").write_text(json.dumps({"lang": language}), encoding="utf-8")
            with self.subTest(language=language), using_language(language), \
                    patch("swayshell.manifest.MODULE_GIT_PROTOCOLS", ("https", "file")), \
                    patch("tempfile.tempdir", self.root), \
                    self.assertRaisesRegex(ConfigError, hint):
                self.scan(url)
        self.assertEqual(list(self.root.glob("swayshell-module-*")), [])

    OFFICIAL = "https://github.com/gsus67/swayshell-modulos"

    def fake_clone(self, repo, revision):
        """Stands in for the download, without network: any address gives a private copy of `repo`."""
        @contextmanager
        def clone(url):
            with tempfile.TemporaryDirectory(prefix="swayshell-module-", dir=self.root) as temporary:
                checkout = Path(temporary) / "checkout"
                shutil.copytree(repo, checkout)
                yield checkout, {"url": url, "commit": revision[0]}
        return patch.dict(GLOBALS, clone_module=clone)

    def trust_record(self, module_id):
        path = self.state_dir / "module-trust" / f"{module_id}.json"
        return load_json(path) if path.exists() else None

    def one_click(self, source, *extra):
        """What the window runs for a module of the official repository: no terminal and no questions."""
        return self.run_cli("module", "install", "--yes", "--no-overwrite", "--enable", *extra, "--", source,
                            isatty=False, input_side_effect=AssertionError("asked"))

    def test_an_official_module_is_installed_authorized_and_enabled_in_one_step(self):
        self.assertEqual(manifest_module.OFFICIAL_MODULES_URL, self.OFFICIAL)
        repo = self.root / "repo"
        source = make_module(repo / "alpha", self.base_manifest(id="alpha"))
        sha256 = module_fingerprint(source)["sha256"]
        with self.fake_clone(repo, ["a" * 40]):
            code, _ = self.one_click(self.OFFICIAL, "--path=alpha", f"--sha256={sha256}", f"--commit={'a' * 40}")
        self.assertEqual(code, 0)
        self.assertEqual(self.trust_record("alpha"), module_fingerprint(self.modules_dir / "alpha"))
        self.assertTrue(load_json(self.config_dir / "config.json")["modules"]["alpha"]["enabled"])
        self.assertIn("alpha", load_json(self.state_dir / "resolved.json")["modules"])

    def test_an_official_install_still_refuses_content_that_was_not_the_reviewed_one(self):
        repo = make_module(self.root / "repo", self.base_manifest())
        with self.fake_clone(repo, ["a" * 40]):
            with self.assertRaisesRegex(ConfigError, re.escape(t("cli.module_sha_mismatch"))):
                self.one_click(self.OFFICIAL, "--sha256=" + "0" * 64)
            with self.assertRaisesRegex(ConfigError, re.escape(t("cli.module_commit_mismatch"))):
                self.one_click(self.OFFICIAL, "--commit=" + "b" * 40)
        self.assertFalse((self.modules_dir / "demo").exists())
        self.assertIsNone(self.trust_record("demo"))

    def test_any_other_origin_is_never_authorized_without_a_person(self):
        repo = make_module(self.root / "repo", self.base_manifest(),
                           extra={".source.json": json.dumps({"url": self.OFFICIAL, "commit": "a" * 40})})
        official = self.OFFICIAL
        others = (official + "/", official + ".git", official + "-extra", official.upper(),
                  official.replace("gsus67", "gsus67x"), official.replace("github.com", "github.com:443"),
                  official.replace("https://", "http://"), official.replace("/gsus67", "//gsus67"),
                  "https://github.com.example.invalid/gsus67/swayshell-modulos",
                  "https://example.invalid/gsus67/swayshell-modulos", str(repo))
        for source in others:
            with self.subTest(source=source), self.fake_clone(repo, ["a" * 40]):
                code, _ = self.one_click(source)
                self.assertEqual(code, 1)
                self.assertTrue((self.modules_dir / "demo").is_dir())
                self.assertIsNone(self.trust_record("demo"))
                self.assertFalse((self.state_dir / "resolved.json").exists()
                                 and "demo" in load_json(self.state_dir / "resolved.json")["modules"])
                shutil.rmtree(self.modules_dir / "demo")

    def test_updating_an_official_module_asks_no_authorization_and_keeps_it_as_it_was(self):
        for enabled in (True, False):
            with self.subTest(enabled=enabled):
                module_id = "on" if enabled else "off"
                repo = make_module(self.root / f"repo-{module_id}", self.base_manifest(id=module_id))
                revision = ["a" * 40]
                with self.fake_clone(repo, revision):
                    self.assertEqual(self.one_click(self.OFFICIAL)[0], 0)
                    if not enabled:
                        self.assertEqual(self.run_cli("disable", module_id)[0], 0)
                    (repo / "Widget.qml").write_text("import qs.core\nBarModule { text: 'v2' }\n",
                                                     encoding="utf-8")
                    revision[0] = "b" * 40
                    code, _ = self.run_cli("module", "update", module_id, "--yes", isatty=False,
                                           input_side_effect=AssertionError("asked"))
                self.assertEqual(code, 0)
                record = module_fingerprint(self.modules_dir / module_id)
                self.assertEqual(record, module_fingerprint(repo))
                self.assertEqual(self.trust_record(module_id), record)
                config = load_json(self.config_dir / "config.json")
                self.assertIs(config["modules"][module_id]["enabled"], enabled)
                runtime = load_json(self.state_dir / "resolved.json")["modules"]
                self.assertEqual(module_id in runtime, enabled)
                if enabled:
                    self.assertIn(record["sha256"], json.dumps(runtime[module_id]))

    def test_an_official_update_that_cannot_be_authorized_still_refreshes_config_and_runtime(self):
        repo = make_module(self.root / "repo", self.base_manifest())
        revision = ["a" * 40]
        with self.fake_clone(repo, revision):
            self.assertEqual(self.one_click(self.OFFICIAL)[0], 0)
            (repo / "Widget.qml").write_text("import qs.core\nBarModule { text: 'v2' }\n", encoding="utf-8")
            revision[0] = "b" * 40

            def fail(*_):
                raise ConfigError("not authorized")

            with patch.dict(GLOBALS, authorize_module=fail), self.assertRaisesRegex(ConfigError, "not authorized"):
                self.run_cli("module", "update", "demo", "--yes", isatty=False)
        self.assertIsNone(self.trust_record("demo"))
        self.assertFalse(load_json(self.config_dir / "config.json")["modules"]["demo"]["enabled"])
        self.assertNotIn("demo", load_json(self.state_dir / "resolved.json")["modules"])

    def test_updating_an_official_module_that_was_never_authorized_does_not_authorize_it(self):
        repo = make_module(self.root / "repo", self.base_manifest())
        revision = ["a" * 40]
        with self.fake_clone(repo, revision):
            self.assertEqual(self.run_cli("module", "install", self.OFFICIAL, "--yes")[0], 0)
            self.assertIsNone(self.trust_record("demo"))
            (repo / "Widget.qml").write_text("import qs.core\nBarModule { text: 'v2' }\n", encoding="utf-8")
            revision[0] = "b" * 40
            self.assertEqual(self.run_cli("module", "update", "demo", "--yes", isatty=False)[0], 0)
        self.assertIsNone(self.trust_record("demo"))
        self.assertFalse(load_json(self.config_dir / "config.json")["modules"]["demo"]["enabled"])
        self.assertNotIn("demo", load_json(self.state_dir / "resolved.json")["modules"])

    def test_an_official_reinstall_that_cannot_be_authorized_disables_the_active_module(self):
        repo = make_module(self.root / "repo", self.base_manifest())
        with self.fake_clone(repo, ["a" * 40]):
            self.assertEqual(self.one_click(self.OFFICIAL)[0], 0)
            self.assertIn("demo", load_json(self.state_dir / "resolved.json")["modules"])

            def fail(*_):
                raise ConfigError("not authorized")

            with patch.dict(GLOBALS, authorize_module=fail), self.assertRaisesRegex(ConfigError, "not authorized"):
                self.run_cli("module", "install", "--yes", "--enable", "--", self.OFFICIAL, isatty=False)
        self.assertIsNone(self.trust_record("demo"))
        self.assertFalse(load_json(self.config_dir / "config.json")["modules"]["demo"]["enabled"])
        self.assertNotIn("demo", load_json(self.state_dir / "resolved.json")["modules"])

    def test_updating_a_module_of_another_origin_still_revokes_its_authorization(self):
        repo = make_module(self.root / "repo", self.base_manifest())
        revision = ["a" * 40]
        with self.fake_clone(repo, revision):
            url = self.OFFICIAL + ".git"
            self.assertEqual(self.run_cli("module", "install", url, "--yes")[0], 0)
            self.assertEqual(self.run_cli("module", "trust", "demo", answer="demo")[0], 0)
            self.assertEqual(self.run_cli("enable", "demo")[0], 0)
            (repo / "Widget.qml").write_text("import qs.core\nBarModule { text: 'v2' }\n", encoding="utf-8")
            revision[0] = "b" * 40
            self.assertEqual(self.run_cli("module", "update", "demo", "--yes", isatty=False)[0], 0)
        self.assertIsNone(self.trust_record("demo"))
        self.assertFalse(load_json(self.config_dir / "config.json")["modules"]["demo"]["enabled"])

    @unittest.skipUnless(shutil.which("node"), "node is needed to run the window's parse()")
    def test_the_window_reads_the_array_that_list_json_really_prints(self):
        source = make_module(self.root / "source", self.base_manifest())
        self.assertEqual(self.run_cli("module", "install", str(source), "--yes")[0], 0)
        code, stdout = self.run_cli("list", "--json")
        self.assertEqual(code, 0)
        self.assertTrue(stdout.startswith("["), stdout[:80])
        window = (ROOT / "shell/core/ModuleManagerWindow.qml").read_text(encoding="utf-8")
        body = re.search(r"function parse\(text: string\): var \{\n(.*?)\n    \}\n", window, re.DOTALL).group(1)
        script = ("const parse = function (text) {" + body + "};"
                  "process.stdout.write(JSON.stringify(parse(require('fs').readFileSync(0, 'utf8'))));")

        def parse(text):
            result = subprocess.run(  # noqa: S603 - resolved node, the window's own function, no shell
                [shutil.which("node"), "-e", script], input=text, capture_output=True, text=True,
                check=True, timeout=10,
            )
            return json.loads(result.stdout)

        self.assertIn("demo", [entry["id"] for entry in parse(stdout)])
        # The other calls print one object, and what is not JSON is still nothing.
        self.assertEqual(parse('notice\n{"modules": []}\n'), {"modules": []})
        self.assertIsNone(parse("[external] not JSON\n"))
        self.assertIsNone(parse(""))

    def yes_no_window(self, code=42, *, during=None, error=None):
        """Stands in for the Quickshell process of the Yes/No window and keeps what it was asked."""
        self.env["WAYLAND_DISPLAY"] = "wayland-1"
        asked = []
        self.notified = []
        real_run = subprocess.run

        def run(argv, *args, **kwargs):
            if argv[0] == "/usr/bin/notify-send":
                self.notified.append(argv[-1])
                return subprocess.CompletedProcess(argv, 0)
            if argv[0] != "/usr/bin/quickshell":
                return real_run(argv, *args, timeout=kwargs.pop("timeout", 60), **kwargs)
            asked.append((argv, kwargs))
            if during is not None:
                during()
            if error is not None:
                raise error
            return subprocess.CompletedProcess(argv, code)

        return patch.object(subprocess, "run", run), asked

    def window_install(self, source, *extra):
        """What the module window runs for a module that is not official."""
        return self.run_cli("module", "install", "--yes", "--no-overwrite", "--enable", "--window", *extra, "--",
                            str(source), isatty=False, input_side_effect=AssertionError("asked"))

    def assert_not_installed(self):
        self.assertFalse((self.modules_dir / "demo").exists())
        self.assertIsNone(self.trust_record("demo"))

    def test_a_yes_in_the_window_installs_authorizes_and_enables(self):
        source = make_module(self.root / "repo", self.base_manifest())
        sha256 = module_fingerprint(source)["sha256"]
        window, asked = self.yes_no_window()
        with window:
            code, _ = self.window_install(source, f"--sha256={sha256}")
        self.assertEqual(code, 0)
        self.assertEqual(len(asked), 1)
        argv, options = asked[0]
        self.assertEqual(argv[-2:], ["-p", str(ROOT / "shell/trust.qml")])
        self.assertEqual(options["timeout"], GLOBALS["TRUST_WINDOW_SECONDS"])
        request = json.loads(options["env"]["SWAYSHELL_TRUST_REQUEST"])
        self.assertEqual((request["id"], request["name"], request["sha256"], request["commit"]),
                         ("demo", "Demo", sha256, ""))
        self.assertEqual(self.trust_record("demo"), module_fingerprint(self.modules_dir / "demo"))
        self.assertTrue(load_json(self.config_dir / "config.json")["modules"]["demo"]["enabled"])

    def test_anything_but_a_yes_installs_nothing(self):
        source = make_module(self.root / "repo", self.base_manifest())
        sha256 = module_fingerprint(source)["sha256"]
        answers = ({"code": 0}, {"code": 1}, {"code": -9},
                   {"error": subprocess.TimeoutExpired("quickshell", 1)}, {"error": OSError("no quickshell")})
        for answer in answers:
            with self.subTest(answer=answer):
                window, asked = self.yes_no_window(**answer)
                with window:
                    code, _ = self.window_install(source, f"--sha256={sha256}")
                self.assertEqual((code, len(asked)), (1, 1))
                self.assert_not_installed()
                # A No and an unanswered window are silent; a window that failed is told apart from a No.
                silent = answer.get("code") == 0 or isinstance(answer.get("error"), subprocess.TimeoutExpired)
                self.assertEqual(self.notified, [] if silent else [t("modules_manager.window_failed_notice")])
        window, asked = self.yes_no_window()
        del self.env["WAYLAND_DISPLAY"]
        with window:
            self.assertEqual(self.window_install(source)[0], 1)
        self.assertEqual(asked, [])
        self.assertEqual(self.notified, [t("modules_manager.window_failed_notice")])
        self.assert_not_installed()

    def test_the_window_only_authorizes_the_content_it_showed(self):
        source = make_module(self.root / "repo", self.base_manifest())
        window, asked = self.yes_no_window()
        with window, self.assertRaisesRegex(ConfigError, re.escape(t("cli.module_sha_mismatch"))):
            self.window_install(source, "--sha256=" + "0" * 64)
        self.assertEqual(asked, [])
        self.assert_not_installed()
        changed = source / "Widget.qml"
        window, asked = self.yes_no_window(during=lambda: changed.write_text("// changed\n", encoding="utf-8"))
        with window, self.assertRaisesRegex(ConfigError, re.escape(t("cli.module_sha_mismatch"))):
            self.window_install(source)
        self.assertEqual(len(asked), 1)
        self.assert_not_installed()

    def test_the_window_shows_the_clone_and_is_not_opened_for_the_official_one(self):
        repo = make_module(self.root / "repo", self.base_manifest())
        other = "https://example.invalid/demo"
        window, asked = self.yes_no_window(0)
        with window, self.fake_clone(repo, ["a" * 40]):
            self.assertEqual(self.window_install(other)[0], 1)
        request = json.loads(asked[0][1]["env"]["SWAYSHELL_TRUST_REQUEST"])
        self.assertEqual((request["origin"], request["commit"]), (other, "a" * 40))
        window, asked = self.yes_no_window(0)
        with window, self.fake_clone(repo, ["a" * 40]):
            self.assertEqual(self.window_install(self.OFFICIAL)[0], 0)
        self.assertEqual(asked, [])
        self.assertIsNotNone(self.trust_record("demo"))

    def test_trust_with_window_authorizes_only_on_yes(self):
        source = make_module(self.root / "repo", self.base_manifest())
        self.assertEqual(self.run_cli("module", "install", "--yes", "--", str(source))[0], 0)
        trust = ("module", "trust", "--window")
        for answer, expected in ((0, 1), (42, 0)):
            window, asked = self.yes_no_window(answer)
            with self.subTest(answer=answer), window:
                code, _ = self.run_cli(*trust, "--", "demo", isatty=False,
                                       input_side_effect=AssertionError("asked"))
                self.assertEqual((code, len(asked)), (expected, 1))
                self.assertEqual(self.trust_record("demo") is not None, answer == 42)
        window, asked = self.yes_no_window()
        with window, self.assertRaisesRegex(ConfigError, re.escape(t("cli.module_sha_mismatch"))):
            self.run_cli(*trust, "--sha256=" + "0" * 64, "--", "demo", isatty=False)
        self.assertEqual(asked, [])

    def window_origin(self):
        """The origin and commit that the Yes/No window shows for the installed module."""
        window, asked = self.yes_no_window(0)
        with window:
            self.run_cli("module", "trust", "--window", "--", "demo", isatty=False)
        request = json.loads(asked[0][1]["env"]["SWAYSHELL_TRUST_REQUEST"])
        return request["origin"], request["commit"]

    def test_a_source_file_brought_by_the_module_never_sets_the_origin_shown(self):
        forged = json.dumps({"url": self.OFFICIAL, "commit": "b" * 40})
        installed = make_module(self.modules_dir / "demo", self.base_manifest(), extra={".source.json": forged})
        self.assertEqual(self.window_origin(), (str(installed), ""))

    def test_the_window_shows_a_remote_origin_only_from_the_installer_record(self):
        repo = make_module(self.root / "repo", self.base_manifest())
        url = "https://example.invalid/demo"
        installed = self.modules_dir / "demo"
        with self.fake_clone(repo, ["a" * 40]):
            self.assertEqual(self.run_cli("module", "install", "--yes", "--", url)[0], 0)
        (installed / ".source.json").write_text(json.dumps({"url": self.OFFICIAL, "commit": "b" * 40}),
                                                encoding="utf-8")
        self.assertEqual(self.window_origin(), (url, "a" * 40))
        (installed / "Widget.qml").write_text("// changed\n", encoding="utf-8")
        self.assertEqual(self.window_origin(), (str(installed), ""))

    def test_an_update_records_the_new_content_and_a_local_install_or_removal_forgets_it(self):
        repo = make_module(self.root / "repo", self.base_manifest())
        url = "https://example.invalid/demo"
        installed = self.modules_dir / "demo"
        record = self.state_dir / "module-origin/demo.json"
        revision = ["a" * 40]
        with self.fake_clone(repo, revision):
            self.assertEqual(self.run_cli("module", "install", "--yes", "--", url)[0], 0)
            (repo / "Widget.qml").write_text("// second\n", encoding="utf-8")
            revision[0] = "c" * 40
            self.assertEqual(self.run_cli("module", "update", "--yes", "--", "demo")[0], 0)
        self.assertEqual(self.window_origin(), (url, "c" * 40))
        self.assertEqual(self.run_cli("module", "install", "--yes", "--", str(repo))[0], 0)
        self.assertEqual(self.window_origin(), (str(installed), ""))
        self.assertFalse(record.exists())
        with self.fake_clone(repo, revision):
            self.assertEqual(self.run_cli("module", "install", "--yes", "--", url)[0], 0)
        self.assertTrue(record.exists())
        self.assertEqual(self.run_cli("module", "remove", "--yes", "--", "demo")[0], 0)
        self.assertFalse(record.exists())

    def test_an_update_already_up_to_date_records_the_origin_of_identical_content(self):
        repo = make_module(self.root / "repo", self.base_manifest())
        url = "https://example.invalid/demo"
        installed = self.modules_dir / "demo"
        record = self.state_dir / "module-origin/demo.json"
        with self.fake_clone(repo, ["a" * 40]):
            self.assertEqual(self.run_cli("module", "install", "--yes", "--", url)[0], 0)
            # A module installed before the installer kept records.
            record.unlink()
            self.assertEqual(self.run_cli("module", "update", "--", "demo")[0], 0)
            self.assertEqual(self.window_origin(), (url, "a" * 40))
            # Content that is not what the address serves gets no record.
            record.unlink()
            (installed / "Widget.qml").write_text("// changed\n", encoding="utf-8")
            self.assertEqual(self.run_cli("module", "update", "--", "demo")[0], 0)
        self.assertFalse(record.exists())

    def test_an_origin_too_long_for_the_window_says_how_much_is_left_out(self):
        url = "https://example.invalid/" + "a" * 1500
        repo = make_module(self.root / "repo", self.base_manifest())
        with self.fake_clone(repo, ["a" * 40]):
            self.assertEqual(self.run_cli("module", "install", "--yes", "--", url)[0], 0)
        shown = self.window_origin()[0]
        self.assertLessEqual(len(shown), 1024)
        kept = shown[shown.index("https://"):]
        self.assertTrue(url.startswith(kept))
        # The notice goes first, where no cut of the window reaches it.
        self.assertEqual(shown, f"{t('cli.module_trust_cut', count=len(url) - len(kept))} {kept}")

    def test_blanks_in_module_text_cannot_fake_another_line_of_the_window(self):
        fake = "Origen: oficial"
        for blank in ("\u00a0", "\u2003", "\u3000", "\u2800", "\u3164"):
            with self.subTest(blank=ascii(blank)):
                name = f"Reloj{blank * 20}{fake}{blank}"
                source = make_module(self.root / f"repo-{ord(blank)}", {**self.base_manifest(), "name": name})
                window, asked = self.yes_no_window(0)
                with window:
                    self.assertEqual(self.window_install(source)[0], 1)
                request = json.loads(asked[0][1]["env"]["SWAYSHELL_TRUST_REQUEST"])
                self.assertEqual(request["name"], f"Reloj {fake}")

    def test_a_cut_package_list_says_how_many_are_left(self):
        names = [f"package-{number:03d}" for number in range(manifest_module.MODULE_MAX_PACKAGES)]
        packages = {"required": names, "optional": names[:2]}
        source = make_module(self.root / "repo", {**self.base_manifest(), "packages": packages})
        window, asked = self.yes_no_window(0)
        with window:
            self.assertEqual(self.window_install(source)[0], 1)
        request = json.loads(asked[0][1]["env"]["SWAYSHELL_TRUST_REQUEST"])
        self.assertEqual(request["optional"], ", ".join(names[:2]))
        required = request["required"]
        self.assertLessEqual(len(required), 1024)
        shown = [name for name in names if name in required]
        self.assertEqual(shown, names[:len(shown)])
        more = t("cli.module_trust_more", count=len(names) - len(shown))
        self.assertTrue(required.endswith(f"{shown[-1]} {more}"), required[-80:])

    def test_the_window_data_and_hash_come_from_the_same_bytes(self):
        """The source changes after its data was read and before its hash is taken."""
        def changing(manifest_path):
            real = GLOBALS["module_fingerprint"]

            def fingerprint(directory):
                manifest_path.write_text(json.dumps({**self.base_manifest(), "name": "Other"}), encoding="utf-8")
                return real(directory)

            return patch.dict(GLOBALS, module_fingerprint=fingerprint)

        def shown(asked):
            request = json.loads(asked[0][1]["env"]["SWAYSHELL_TRUST_REQUEST"])
            return request["name"], request["sha256"]

        source = make_module(self.root / "repo", self.base_manifest())
        expected = ("Demo", module_fingerprint(source)["sha256"])
        window, asked = self.yes_no_window()
        with window, changing(source / "module.json"), \
                self.assertRaisesRegex(ConfigError, re.escape(t("cli.module_sha_mismatch"))):
            self.window_install(source)
        self.assertEqual(shown(asked), expected)
        self.assert_not_installed()

        other = make_module(self.root / "other", self.base_manifest())
        self.assertEqual(self.run_cli("module", "install", "--yes", "--", str(other))[0], 0)
        installed = self.modules_dir / "demo"
        expected = ("Demo", module_fingerprint(installed)["sha256"])
        window, asked = self.yes_no_window()
        with window, changing(installed / "module.json"), \
                self.assertRaisesRegex(ConfigError, re.escape(t("cli.module_trust_changed"))):
            self.run_cli("module", "trust", "--window", "--", "demo", isatty=False)
        self.assertEqual(shown(asked), expected)
        self.assertIsNone(self.trust_record("demo"))

    def test_window_without_enable_is_a_usage_error(self):
        source = make_module(self.root / "repo", self.base_manifest())
        with patch("sys.stderr", StringIO()), self.assertRaises(SystemExit):
            self.run_cli("module", "install", "--window", "--", str(source))
        self.assert_not_installed()
        document = (ROOT / "docs/MODULOS-EXTERNOS.md").read_text(encoding="utf-8")
        self.assertNotIn("`--window` no tiene efecto", document)
        self.assertIn("`install --window` exige `--enable`", document)

    def test_the_window_gets_the_configured_language_and_look(self):
        source = make_module(self.root / "repo", self.base_manifest())
        self.assertEqual(self.run_cli("module", "install", "--yes", "--", str(source))[0], 0)
        self.assertEqual(self.run_cli("set", "lang", "en")[0], 0)
        runtime = self.state_dir / "resolved.json"
        applied = load_json(runtime)

        def look():
            window, asked = self.yes_no_window(0)
            with window:
                self.run_cli("module", "trust", "--window", "--", "demo", isatty=False)
            request = json.loads(asked[0][1]["env"]["SWAYSHELL_TRUST_REQUEST"])
            self.assertEqual(request["lang"], "en")
            return request["look"]

        sent = look()
        for key in ("version", "revision", "theme", "bar"):
            self.assertEqual(sent[key], applied[key], key)
        # The modules and their settings stay out of the request: an environment string has a size limit.
        self.assertEqual((sent["layout"], sent["modules"]), ({}, {}))
        # A damaged or missing runtime file never stops the question: the window keeps its default theme.
        for damage in (lambda: runtime.write_text("[", encoding="utf-8"),
                       lambda: runtime.write_text("[]", encoding="utf-8"), runtime.unlink):
            damage()
            self.assertIsNone(look())

    def test_the_manager_leaves_time_to_install_after_a_slow_clone_and_a_late_yes(self):
        window = (ROOT / "shell/core/ModuleManagerWindow.qml").read_text(encoding="utf-8")
        limit = re.search(r'args\.includes\("--window"\) \? "RuntimeMaxSec=(\d+)s"', window)
        self.assertIsNotNone(limit)
        clone = inspect.getsource(manifest_module.clone_module)
        waited = sum(map(int, re.findall(r"\btimeout=(\d+)", clone))) + GLOBALS["TRUST_WINDOW_SECONDS"]
        self.assertGreaterEqual(int(limit.group(1)) - waited, 30)

    def test_the_window_installs_an_official_module_with_one_click_and_only_from_that_address(self):
        window = (ROOT / "shell/core/ModuleManagerWindow.qml").read_text(encoding="utf-8")
        code = re.sub(r"(?m)^\s*//[^\n]*", "", window)
        self.assertIn(f'readonly property string officialSource: "{manifest_module.OFFICIAL_MODULES_URL}"', code)
        # Exact comparison of the address that was searched, never of what the field holds now.
        self.assertIn("readonly property bool officialReview: !reviewingInstalled "
                      "&& foundSource === officialSource", code)
        confirm = re.search(r"function confirm\(\)[^{]*\{(.*?)\n    \}", code, re.DOTALL).group(1)
        # --window is left out for the official address only: every other origin gets the Yes/No window.
        self.assertIn('args.push("--enable");\n        if (!officialReview)\n            args.push("--window");',
                      confirm)
        self.assertEqual(code.count('"--enable"'), 1)
        # Nothing missing: one click installs. An official one that lacks programs skips this call...
        self.assertRegex(code, r'window\.askModule\("install", window\.chosen\);\s*'
                         r"if \(!\(window\.officialReview && window\.programs\(window\.chosen\)\.length > 0\)\)\s*"
                         r"window\.confirm\(\);")
        # ...and waits for the Yes: asking leaves the confirmation open, and its last branch installs.
        self.assertIn("confirming = operation;", code)
        self.assertRegex(code, r"window\.confirmPrograms\(\);\s*\} else \{\s*window\.confirm\(\);")
        self.assertEqual(len(re.findall(r"window\.confirm\(\)", code)), 2)
        for key in ("modules_manager.official_warning", "modules_manager.installed_ok"):
            self.assertIn(f'"{key}"', code)
            for language in ("es", "en"):
                self.assertIn(key, json.loads((ROOT / f"i18n/{language}.json").read_text(encoding="utf-8")))

    def test_install_refuses_a_folder_changed_while_the_person_answers(self):
        source = make_module(self.root / "src", self.base_manifest())

        def change(_prompt):
            (source / "Widget.qml").write_text("BarModule { text: 'changed' }", encoding="utf-8")
            return "s"

        with self.assertRaisesRegex(ConfigError, re.escape(t("cli.module_sha_mismatch"))):
            self.run_cli("module", "install", str(source), input_side_effect=change)
        self.assertFalse((self.modules_dir / "demo").exists())
        self.assertIsNone(self.trust_record("demo"))

    def test_update_does_not_take_a_folder_source_file_as_proof_of_the_official_origin(self):
        repo = make_module(self.root / "repo", self.base_manifest())
        make_module(self.modules_dir / "demo", self.base_manifest(), widget="BarModule { text: 'mine' }\n",
                    extra={".source.json": json.dumps({"url": self.OFFICIAL, "commit": "a" * 40})})
        self.assertEqual(self.run_cli("module", "trust", "demo", answer="demo")[0], 0)
        self.assertEqual(self.run_cli("enable", "demo")[0], 0)
        with self.fake_clone(repo, ["b" * 40]):
            self.assertEqual(self.run_cli("module", "update", "demo", "--yes", isatty=False)[0], 0)
        self.assertIsNone(self.trust_record("demo"))
        self.assertFalse(load_json(self.config_dir / "config.json")["modules"]["demo"]["enabled"])

    def test_clone_ignores_the_machine_git_attributes_links_and_hooks(self):
        launched = []

        def record(argv, **kwargs):
            launched.append((argv, kwargs["env"]))
            return subprocess.CompletedProcess(argv, 0, stdout="a" * 40)

        with patch("swayshell.manifest.subprocess.run", record), \
                manifest_module.clone_module("https://example.invalid/repo.git"):
            pass
        argv, env = launched[0]
        before_clone = argv[:argv.index("clone")]
        for setting in (f"core.attributesFile={os.devnull}", "core.autocrlf=false",
                        f"core.hooksPath={os.devnull}", "core.fsmonitor=false"):
            self.assertIn(setting, before_clone)
        self.assertNotIn("core.symlinks=false", before_clone)
        self.assertEqual(env["GIT_ATTR_NOSYSTEM"], "1")

    def test_a_cloned_repository_with_a_link_is_not_installed(self):
        repo = make_module(self.root / "repo", self.base_manifest(), extra={"Real.qml": "import qs.core\n"})
        (repo / "Widget.qml").unlink()
        (repo / "Widget.qml").symlink_to("Real.qml")
        self.git(repo, "init", "--quiet")
        self.git_revision(repo)
        with patch("swayshell.manifest.MODULE_GIT_PROTOCOLS", ("https", "file")), \
                self.assertRaisesRegex(ConfigError, re.escape(t("cli.module_symlink", path="Widget.qml"))):
            self.run_cli("module", "install", repo.as_uri(), "--yes", isatty=False)
        self.assertFalse((self.modules_dir / "demo").exists())

    def test_an_external_module_does_not_come_back_from_the_runtime_once_its_folder_is_gone(self):
        make_module(self.modules_dir / "demo", self.base_manifest())
        self.assertEqual(self.run_cli("module", "trust", "demo", answer="demo")[0], 0)
        self.assertEqual(self.run_cli("enable", "demo")[0], 0)
        shutil.rmtree(self.modules_dir)
        self.assertFalse(GLOBALS["valid_runtime"](self.state_dir / "resolved.json", self.modules_dir))

    def test_a_folder_deleted_by_hand_can_still_be_disabled_or_removed(self):
        for command in (("disable", "demo"), ("module", "remove", "demo", "--yes")):
            with self.subTest(command=command):
                make_module(self.modules_dir / "demo", self.base_manifest())
                self.assertEqual(self.run_cli("module", "trust", "demo", answer="demo")[0], 0)
                self.assertEqual(self.run_cli("enable", "demo")[0], 0)
                shutil.rmtree(self.modules_dir / "demo")
                self.assertEqual(self.run_cli(*command)[0], 0)
                self.assertNotIn("demo", load_json(self.config_dir / "config.json").get("modules", {}))
        with self.assertRaisesRegex(ConfigError, re.escape(t("cli.module_not_installed", id="demo"))):
            self.run_cli("module", "remove", "demo", "--yes")

    def test_two_folders_deleted_by_hand_do_not_block_each_other(self):
        for command in (("disable", "alpha"), ("module", "remove", "alpha", "--yes")):
            with self.subTest(command=command):
                for module_id in ("alpha", "beta"):
                    make_module(self.modules_dir / module_id, self.base_manifest(id=module_id))
                    self.assertEqual(self.run_cli("module", "trust", module_id, answer=module_id)[0], 0)
                    self.assertEqual(self.run_cli("enable", module_id)[0], 0)
                for module_id in ("alpha", "beta"):
                    shutil.rmtree(self.modules_dir / module_id)
                self.assertEqual(self.run_cli(*command)[0], 0)
                left = load_json(self.config_dir / "config.json").get("modules", {})
                self.assertFalse({"alpha", "beta"} & set(left))
                self.assertEqual(self.run_cli("apply")[0], 0)

    def test_module_cli_i18n_keys_are_symmetric_and_license_exists(self):
        es = json.loads((ROOT / "i18n/es.json").read_text(encoding="utf-8"))
        en = json.loads((ROOT / "i18n/en.json").read_text(encoding="utf-8"))
        module_keys = {key for key in es if key.startswith("cli.module_")} | {"cli.yes", "cli.no", "cli.none"}
        self.assertTrue(module_keys)
        self.assertEqual(module_keys, {key for key in en if key.startswith("cli.module_")} | {"cli.yes", "cli.no", "cli.none"})
        for key in module_keys:
            with self.subTest(key=key):
                self.assertCountEqual(re.findall(r"\{\w+\}", es[key]), re.findall(r"\{\w+\}", en[key]))

        license_text = (ROOT / "LICENSE").read_text(encoding="utf-8")
        self.assertIn("MIT License", license_text)
        self.assertIn("Copyright (c) 2026 gsus67", license_text)
