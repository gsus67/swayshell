"""One-step setup of a module: the recipe, its root part (never run for real here) and the user step."""

import fnmatch
import hashlib
import importlib.util
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "lib"))
from tests.unit import profile_env  # noqa: F401 - throwaway profile
from tests.unit import test_module_cli as harness
from tests.unit.probe_process import run_in_group

from swayshell import module_setup, udev_uaccess
from swayshell.manifest import (
    authorize_module,
    module_fingerprint,
    record_module_origin,
)


def load_script(name, path):
    spec = importlib.util.spec_from_file_location(name, ROOT / path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


helper = load_script("module_setup_helper", "scripts/udev_uaccess_helper.py")
installer = load_script("module_setup_installer", "scripts/udev_helper_setup.py")

MODULE = "thermalright-lcd"
QS = shutil.which("quickshell")
FEDORA = {"ID": "fedora", "VERSION_ID": "43"}
KERNEL_EXCLUDES = ("kernel,kernel-core,kernel-modules*,kernel-uki-virt*,kernel-debug*,kernel-rt*,"
                   "kernel-64k*")


class Runner:
    """Records each call and answers with the next status (0 when there are no more)."""

    def __init__(self, *statuses):
        self.statuses = list(statuses)
        self.calls = []

    def __call__(self, argv, **kwargs):
        self.calls.append((argv, kwargs))
        return subprocess.CompletedProcess(argv, self.statuses.pop(0) if self.statuses else 0)


class TemporaryCase(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))


class RootRecipeTests(TemporaryCase):
    def setUp(self):
        super().setUp()
        (self.root / "RPM-GPG-KEY-fedora-43-x86_64").write_text("key\n")
        self.rules = self.root / "rules.d"
        self.rules.mkdir()
        # Como las de usb_devices; sin ruta queda fuera del árbol del kernel y no se dispara nada.
        device = {"path": "", "storage": False, "hub": False, "keyboard": False, "wireless": False,
                  "foreign_hid": False}
        self.devices = self.enterContext(patch.object(helper, "usb_devices", return_value=[device]))

    def setup_recipe(self, runner, *, release=FEDORA, present=False, **kwargs):
        return helper.setup([MODULE], runner=runner, release=release, machine="x86_64",
                            gpg_directories=[str(self.root)], directory=str(self.rules),
                            exists=lambda path: present, **kwargs)

    def test_the_root_side_and_the_user_side_name_the_same_recipes(self):
        self.assertEqual(set(helper.SETUPS), set(module_setup.RECIPES))
        for module_id, (packages, device) in helper.SETUPS.items():
            entry = module_setup.RECIPES[module_id]
            self.assertEqual(dict(packages), entry["packages"])
            self.assertEqual(device, entry["device"])
            self.assertIn(device, helper.ALLOWED_DEVICES)

    def test_the_recipe_installs_everything_the_module_needs_to_compile(self):
        self.assertEqual({name for name, _path in helper.SETUPS[MODULE][0]},
                         {"gcc-c++", "pkgconf-pkg-config", "qt6-qtbase-devel", "libusb1-devel"})

    def test_an_id_outside_the_recipes_is_rejected_before_anything_runs(self):
        runner = Runner()
        for arguments in ([], ["other"], ["../" + MODULE], [MODULE, "extra"]):
            with self.subTest(arguments=arguments), self.assertRaises(helper.UsageError):
                helper.setup(arguments, runner=runner)
        with patch("os.geteuid", return_value=0), patch("os.umask"), redirect_stderr(io.StringIO()):
            self.assertEqual(helper.main(["--setup", "other"]), 2)
        self.assertEqual(runner.calls, [])

    def test_the_package_command_is_fixed_to_the_fedora_repositories_and_their_key(self):
        key = str(self.root / "RPM-GPG-KEY-fedora-43-x86_64")
        expected = ["/usr/bin/dnf", "--no-plugins", "--repo=fedora", "--repo=updates",
                    "--exclude=" + KERNEL_EXCLUDES, "--setopt=install_weak_deps=False", "-y"]
        for repo, channel in (("fedora", "fedora-$releasever"), ("updates", "updates-released-f$releasever")):
            expected += [f"--setopt={repo}.baseurl=", f"--setopt={repo}.mirrorlist=",
                         (f"--setopt={repo}.metalink=https://mirrors.fedoraproject.org/metalink?repo={channel}"
                          "&arch=$basearch"),
                         f"--setopt={repo}.sslverify=True", f"--setopt={repo}.pkg_gpgcheck=True",
                         f"--setopt={repo}.gpgkey=file://{key}"]
        self.assertEqual(helper.package_command(["gcc"], FEDORA, "x86_64", [str(self.root)]),
                         [*expected, "install", "gcc"])

    def test_the_kernel_is_excluded_but_not_the_headers_the_compiler_needs(self):
        argv = helper.package_command(["gcc-c++"], FEDORA, "x86_64", [str(self.root)])
        patterns = next(item for item in argv if item.startswith("--exclude=")).partition("=")[2].split(",")
        for name in ("kernel", "kernel-core", "kernel-modules", "kernel-modules-core", "kernel-debug-core"):
            self.assertTrue(any(fnmatch.fnmatch(name, pattern) for pattern in patterns), name)
        # gcc-c++ needs gcc, gcc needs glibc-devel and glibc-devel needs kernel-headers.
        self.assertFalse(any(fnmatch.fnmatch("kernel-headers", pattern) for pattern in patterns))

    def test_nothing_is_installed_outside_fedora_or_without_its_key(self):
        runner = Runner()
        for release in ({"ID": "other", "VERSION_ID": "43"}, {"ID": "fedora", "VERSION_ID": "44"}, {}):
            with self.subTest(release=release), self.assertRaises(helper.Refused) as caught:
                self.setup_recipe(runner, release=release)
            self.assertEqual(caught.exception.status, helper.EXIT_NOT_FEDORA)
        self.assertEqual(runner.calls, [])

    def test_a_package_failure_stops_before_the_rule(self):
        runner = Runner(1)
        with self.assertRaises(helper.Refused) as caught:
            self.setup_recipe(runner)
        self.assertEqual(caught.exception.status, helper.EXIT_PACKAGES)
        self.assertEqual(len(runner.calls), 1)
        self.assertEqual(list(self.rules.iterdir()), [])

    def test_the_packages_are_downloaded_apart_and_installed_without_a_time_limit(self):
        runner = Runner()
        self.assertEqual(self.setup_recipe(runner), 0)
        (download, cut), (install, uncut) = runner.calls[:2]
        self.assertEqual(download, [*install, "--downloadonly"])
        self.assertEqual(install[0], helper.DNF)
        self.assertEqual(cut["timeout"], helper.PACKAGE_SECONDS)
        # Ni plazo (acabaría en SIGKILL a media transacción) ni las señales del terminal.
        self.assertNotIn("timeout", uncut)
        self.assertIs(uncut["start_new_session"], True)

    def test_a_download_that_runs_out_of_time_is_an_uncertain_outcome_and_installs_nothing(self):
        calls = []

        def runner(argv, **kwargs):
            calls.append(argv)
            raise subprocess.TimeoutExpired(argv, kwargs["timeout"])

        with self.assertRaises(helper.Incomplete):
            self.setup_recipe(runner)
        self.assertEqual(len(calls), 1)
        self.assertEqual(list(self.rules.iterdir()), [])

    def test_nothing_is_installed_for_a_device_that_is_not_connected(self):
        self.devices.return_value = []
        runner = Runner()
        with self.assertRaises(helper.Refused) as caught:
            self.setup_recipe(runner)
        self.assertEqual(caught.exception.status, helper.EXIT_NOT_CONNECTED)
        self.assertEqual(runner.calls, [])

    def test_with_the_packages_and_the_rule_in_place_nothing_runs(self):
        device = ("usb", "0416", "5302")
        (self.rules / helper.rule_name(*device)).write_text(helper.rule_text(*device))
        runner = Runner()
        self.assertEqual(self.setup_recipe(runner, present=True), 0)
        self.assertEqual(runner.calls, [])


class ElevationTests(TemporaryCase):
    def setUp(self):
        super().setUp()
        self.helper = Path(installer.HELPER_SOURCE).read_bytes()
        self.policy = Path(installer.POLICY_SOURCE).read_bytes()

    def run_setup(self, helper_bytes):
        target, policy = self.root / "helper", self.root / "policy"
        if helper_bytes is not None:
            target.write_bytes(helper_bytes)
            policy.write_bytes(self.policy)
        runner = Runner()
        with patch.object(installer, "HELPER_TARGET", str(target)), \
                patch.object(installer, "POLICY_TARGET", str(policy)), \
                patch.object(installer, "has_terminal", return_value=False), \
                patch.object(installer.subprocess, "run", runner):
            self.assertEqual(installer.setup(MODULE), 0)
        self.assertEqual(len(runner.calls), 1)
        argv, kwargs = runner.calls[0]
        self.assertEqual(argv[0], "/usr/bin/systemd-run")
        return str(target), (argv[argv.index("--") + 1:], kwargs)

    def test_a_current_helper_is_asked_once_and_receives_only_the_id(self):
        target, (argv, kwargs) = self.run_setup(self.helper)
        self.assertEqual(argv, ["/usr/bin/pkexec", target, "--setup", MODULE])
        self.assertEqual(kwargs["input"], b"")

    def test_a_missing_or_old_helper_is_installed_in_the_same_elevation(self):
        for helper_bytes in (None, b"old\n"):
            with self.subTest(helper_bytes=helper_bytes):
                _target, (argv, kwargs) = self.run_setup(helper_bytes)
                self.assertEqual(argv, ["/usr/bin/pkexec", "/usr/bin/python3", "-I", "-c", installer.ROOT_PROGRAM,
                                        "setup", hashlib.sha256(self.helper).hexdigest(),
                                        hashlib.sha256(self.policy).hexdigest(), MODULE])
                self.assertEqual(kwargs["input"], b"%d %d\n" % (len(self.helper), len(self.policy))
                                 + self.helper + self.policy)

    def test_a_bad_id_elevates_nothing(self):
        with patch.object(installer.subprocess, "run", side_effect=AssertionError("pkexec")), \
                redirect_stderr(io.StringIO()):
            self.assertEqual(installer.main(["setup", "../x"]), 2)

    def test_the_root_program_publishes_the_helper_and_then_becomes_it(self):
        space = {"__name__": "root_program"}
        source = installer.ROOT_PROGRAM.rsplit("sys.exit(main(", 1)[0]
        exec(compile(source, "root_program", "exec"), space)  # noqa: S102 - the repository's own literal
        steps = []
        space["install"] = lambda *digests: steps.append(digests)

        def run(argv, **kwargs):
            raise AssertionError("un padre que espera puede matar a la ayuda: " + str(argv))

        def execve(path, argv, environment):
            steps.append((path, argv, environment))
            raise SystemExit(12)

        space["subprocess"] = SimpleNamespace(run=run, DEVNULL=subprocess.DEVNULL,
                                              SubprocessError=subprocess.SubprocessError)
        first, second = "a" * 64, "b" * 64
        with patch("os.geteuid", return_value=0), patch("os.umask"), patch("os.execve", execve):
            with self.assertRaises(SystemExit) as caught:
                space["main"](["setup", first, second, MODULE])
            self.assertEqual(space["main"](["setup", first, second, "--remove"]), 2)
        self.assertEqual(caught.exception.code, 12)
        self.assertEqual(steps, [(first, second), (space["HELPER"], [space["HELPER"], "--setup", MODULE],
                                                   space["ENVIRONMENT"])])


class UserStepTests(TemporaryCase):
    def setUp(self):
        super().setUp()
        self.config, self.state = self.root / "config", self.root / "state"
        module = self.config / "modules" / MODULE
        (module / "bin").mkdir(parents=True)
        (module / "Widget.qml").write_text("import QtQuick\nItem {}\n")
        (module / "bin/thermalright_lcd.py").write_text("raise SystemExit(0)\n")
        (module / "module.json").write_text(json.dumps({
            "schema": 1, "id": MODULE, "name": "LCD", "kind": "driver", "widget": "Widget.qml",
            "defaultEnabled": False, "defaultSection": "right"}))
        authorize_module(module, self.state / "module-trust", module_fingerprint(module))
        self.module = module
        self.enable(True)
        self.enterContext(patch.object(module_setup, "fedora", return_value=True))
        self.packages = self.enterContext(patch.object(module_setup, "missing_packages", return_value=[]))
        self.rule = self.enterContext(patch.object(udev_uaccess, "installed_rule", return_value=True))
        self.enterContext(patch.object(udev_uaccess, "connected_devices", return_value=["device"]))

    def enable(self, enabled):
        (self.config / "config.json").write_text(json.dumps({"modules": {MODULE: {"enabled": enabled}}}))

    def test_a_disabled_module_is_not_set_up(self):
        runner = Runner()
        for enabled in (False, None):
            with self.subTest(enabled=enabled):
                self.enable(enabled)
                self.assertEqual(module_setup.apply(MODULE, self.config, self.state, runner=runner),
                                 "module_setup.disabled")
        (self.config / "config.json").unlink()
        self.assertEqual(module_setup.apply(MODULE, self.config, self.state, runner=runner), "module_setup.disabled")
        self.assertEqual(runner.calls, [])

    def test_the_status_says_whether_something_is_still_to_be_stopped(self):
        self.assertFalse(self.status()["stopPending"])
        module_setup.finish(MODULE, self.config, self.state, runner=Runner())
        self.assertTrue(self.status()["stopPending"])
        module_setup.stop(MODULE, self.config, self.state, runner=Runner(1))
        self.assertTrue(self.status()["stopPending"])
        module_setup.stop(MODULE, self.config, self.state, runner=Runner())
        self.assertFalse(self.status()["stopPending"])

    def status(self):
        return module_setup.status(MODULE, self.config, self.state)

    def test_a_module_without_a_recipe_has_no_setup(self):
        self.assertEqual(module_setup.status("demo", self.config, self.state), {"id": "demo", "supported": False})
        self.assertEqual(module_setup.stop("demo", self.config, self.state), "")

    def test_the_status_says_what_needs_root(self):
        self.assertEqual(self.status()["root"], False)
        self.packages.return_value = ["gcc"]
        self.rule.return_value = False
        status = self.status()
        self.assertEqual((status["packages"], status["permission"], status["root"], status["done"]),
                         (["gcc"], True, True, False))

    def test_the_user_step_runs_the_authorized_snapshot_and_is_remembered(self):
        runner = Runner()
        self.assertEqual(module_setup.apply(MODULE, self.config, self.state, runner=runner), "")
        argv, kwargs = runner.calls[0]
        self.assertEqual([call[3] for call, _kwargs in runner.calls], ["build", "service-enable"])
        self.assertTrue(Path(argv[2]).is_relative_to(self.state / "module-trust" / "code"))
        self.assertEqual(argv[:2], [sys.executable, "-B"])
        self.assertEqual(kwargs["stdout"], 2)
        self.assertTrue(self.status()["done"])

    def test_the_recipe_only_asks_for_actions_the_module_script_has(self):
        # The published bin/thermalright_lcd.py refuses any other word.
        entry = module_setup.RECIPES[MODULE]
        self.assertEqual((entry["apply"], entry["remove"]), (("build", "service-enable"), ("service-disable",)))

    def test_a_failed_action_runs_no_further_one(self):
        runner = Runner(1)
        self.assertEqual(module_setup.finish(MODULE, self.config, self.state, runner=runner),
                         "module_setup.unfinished")
        self.assertEqual(len(runner.calls), 1)

    def test_a_failed_stop_does_not_leave_the_setup_as_done(self):
        self.assertEqual(module_setup.finish(MODULE, self.config, self.state, runner=Runner()), "")
        self.assertEqual(module_setup.stop(MODULE, self.config, self.state, runner=Runner(1)),
                         "module_setup.stop_failed")
        # What a removal leaves behind: the same code installed again has to repeat the setup.
        self.assertFalse(self.status()["done"])

    def test_an_interrupted_stop_does_not_leave_the_setup_as_done(self):
        def interrupt(*args, **kwargs):
            raise KeyboardInterrupt

        self.assertEqual(module_setup.finish(MODULE, self.config, self.state, runner=Runner()), "")
        with self.assertRaises(KeyboardInterrupt):
            module_setup.stop(MODULE, self.config, self.state, runner=interrupt)
        status = self.status()
        self.assertEqual((status["done"], status["stopPending"]), (False, True))

    def test_a_failed_user_step_stays_pending_and_a_retry_completes_it(self):
        self.assertEqual(module_setup.apply(MODULE, self.config, self.state, runner=Runner(1)),
                         "module_setup.unfinished")
        self.assertFalse(self.status()["done"])
        self.assertEqual(module_setup.apply(MODULE, self.config, self.state, runner=Runner()), "")
        self.assertTrue(self.status()["done"])

    def test_the_root_part_receives_only_the_id_and_a_cancel_stops_there(self):
        self.rule.return_value = False
        runner = Runner(126)
        self.assertEqual(module_setup.apply(MODULE, self.config, self.state, runner=runner), "udev.cancelled")
        self.assertEqual([argv for argv, _kwargs in runner.calls],
                         [[sys.executable, "-B", str(module_setup.SETUP_PROGRAM), "setup", MODULE]])
        self.assertFalse(self.status()["done"])

    def test_a_module_disabled_during_the_root_part_is_not_started(self):
        self.rule.return_value = False
        calls = []

        def disable_meanwhile(argv, **kwargs):
            calls.append(argv)
            self.enable(False)
            return subprocess.CompletedProcess(argv, 0)

        self.assertEqual(module_setup.apply(MODULE, self.config, self.state, runner=disable_meanwhile),
                         "module_setup.disabled")
        self.assertEqual(calls, [[sys.executable, "-B", str(module_setup.SETUP_PROGRAM), "setup", MODULE]])
        self.assertEqual(module_setup.marked(MODULE, self.state), "")

    def test_a_module_disabled_while_its_service_is_enabled_is_stopped_again(self):
        actions = []

        def disable_meanwhile(argv, **kwargs):
            actions.append(argv[3])
            if argv[3] == "service-enable":
                self.enable(False)
            return subprocess.CompletedProcess(argv, 0)

        self.assertEqual(module_setup.apply(MODULE, self.config, self.state, runner=disable_meanwhile),
                         "module_setup.disabled")
        self.assertEqual(actions, ["build", "service-enable", "service-disable"])
        self.assertEqual(module_setup.marked(MODULE, self.state), "")

    def test_code_that_is_not_the_authorized_one_asks_for_nothing(self):
        self.rule.return_value = False
        (self.module / "bin/thermalright_lcd.py").write_text("changed\n")
        runner = Runner()
        self.assertEqual(module_setup.apply(MODULE, self.config, self.state, runner=runner),
                         "module_setup.untrusted")
        self.assertEqual(runner.calls, [])

    def test_a_module_changed_after_its_setup_is_still_stopped_with_the_authorized_copy(self):
        self.assertEqual(module_setup.finish(MODULE, self.config, self.state, runner=Runner()), "")
        (self.module / "bin/thermalright_lcd.py").write_text("changed\n")
        runner = Runner()
        self.assertEqual(module_setup.stop(MODULE, self.config, self.state, runner=runner), "")
        argv = runner.calls[0][0]
        self.assertEqual(argv[3], "service-disable")
        self.assertTrue(Path(argv[2]).is_relative_to(self.state / "module-trust" / "code"))
        self.assertEqual(Path(argv[2]).read_text(), "raise SystemExit(0)\n")

    def test_without_the_device_no_password_is_asked_for_its_permission(self):
        self.rule.return_value = False
        runner = Runner()
        with patch.object(udev_uaccess, "connected_devices", return_value=[]):
            self.assertEqual(module_setup.apply(MODULE, self.config, self.state, runner=runner),
                             udev_uaccess.HELPER_REFUSALS[udev_uaccess.HELPER_NOT_CONNECTED])
        self.assertEqual(runner.calls, [])

    def test_without_the_device_the_missing_packages_are_still_installed_when_the_rule_is_in_place(self):
        self.packages.return_value = ["gcc-c++"]
        runner = Runner()
        with patch.object(udev_uaccess, "connected_devices", return_value=[]):
            self.assertEqual(module_setup.apply(MODULE, self.config, self.state, runner=runner), "")
        self.assertEqual(runner.calls[0][0],
                         [sys.executable, "-B", str(module_setup.SETUP_PROGRAM), "setup", MODULE])
        changelog = " ".join((ROOT / "CHANGELOG.md").read_text(encoding="utf-8").split())
        self.assertIn("solo se instalan los paquetes que falten si el permiso ya está puesto", changelog)

    def test_stopping_runs_only_after_a_setup_and_forgets_it(self):
        runner = Runner()
        self.assertEqual(module_setup.stop(MODULE, self.config, self.state, runner=runner), "")
        self.assertEqual(runner.calls, [])
        self.assertEqual(module_setup.finish(MODULE, self.config, self.state, runner=runner), "")
        self.assertEqual(module_setup.stop(MODULE, self.config, self.state, runner=Runner(1)),
                         "module_setup.stop_failed")
        self.assertTrue(module_setup.marked(MODULE, self.state))
        self.assertEqual(module_setup.stop(MODULE, self.config, self.state, runner=runner), "")
        self.assertEqual(runner.calls[-1][0][3], "service-disable")
        self.assertFalse(module_setup.marked(MODULE, self.state))

    def test_an_unreadable_rule_does_not_leave_a_finished_setup_pending(self):
        self.rule.return_value = None
        self.assertTrue(self.status()["permission"])
        self.assertEqual(module_setup.apply(MODULE, self.config, self.state, runner=Runner()), "")
        status = self.status()
        self.assertEqual((status["permission"], status["root"], status["done"]), (False, False, True))


class CliStopTests(TemporaryCase):
    """Every way the command turns the module off or replaces it stops what its setup started."""

    run_cli = harness.ModuleCliTests.run_cli

    def setUp(self):
        super().setUp()
        self.home = self.root / "home"
        self.home.mkdir()
        self.env = {"HOME": str(self.home)}
        config, self.state = self.home / ".config/swayshell", self.home / ".local/state/swayshell"
        self.installed = config / "modules" / MODULE
        self.url = "https://example.invalid/repo.git"
        self.make(self.installed, "old")
        self.write_source(self.url)
        authorize_module(self.installed, self.state / "module-trust", module_fingerprint(self.installed))
        self.assertEqual(self.run_cli("enable", MODULE)[0], 0)
        self.old = module_fingerprint(self.installed)["sha256"]
        module_setup.atomic_bytes(module_setup.marker(MODULE, self.state), self.old.encode())
        self.actions = []
        self.enterContext(patch.object(module_setup, "run_module_action", self.record))

    def record(self, code, entry, action, runner, **kwargs):
        self.actions.append((action, code.name))
        return True

    def make(self, directory, version):
        return harness.make_module(directory, {
            "schema": 1, "id": MODULE, "name": "LCD", "kind": "driver", "widget": "Widget.qml",
            "defaultEnabled": False, "defaultSection": "right",
        }, extra={"bin/thermalright_lcd.py": f"# {version}\n"})

    def write_source(self, url):
        (self.installed / ".source.json").write_text(json.dumps({"url": url, "commit": "a" * 40}))

    def assert_stopped_once_with_the_old_code(self):
        self.assertEqual(self.actions, [("service-disable", self.old)])
        self.assertEqual(module_setup.marked(MODULE, self.state), "")

    def test_disable_stops_the_service(self):
        self.assertEqual(self.run_cli("disable", MODULE)[0], 0)
        self.assert_stopped_once_with_the_old_code()

    def test_apply_disable_stops_the_service(self):
        self.assertEqual(self.run_cli("apply", "--disable", MODULE)[0], 0)
        self.assert_stopped_once_with_the_old_code()

    def test_disabling_a_modified_module_still_stops_the_service(self):
        # The command revokes the authorization of the changed files before it stops the service.
        for command in (("disable", MODULE), ("apply", "--disable", MODULE)):
            with self.subTest(command=command):
                self.actions.clear()
                authorize_module(self.installed, self.state / "module-trust", module_fingerprint(self.installed))
                self.assertEqual(self.run_cli("enable", MODULE)[0], 0)
                old = module_fingerprint(self.installed)["sha256"]
                module_setup.atomic_bytes(module_setup.marker(MODULE, self.state), old.encode())
                (self.installed / "bin/thermalright_lcd.py").write_text(f"# changed for {command[0]}\n")
                self.assertEqual(self.run_cli(*command)[0], 0)
                self.assertFalse((self.state / "module-trust" / f"{MODULE}.json").exists())
                self.assertEqual(self.actions, [("service-disable", old)])
                self.assertEqual(module_setup.marked(MODULE, self.state), "")

    def test_installing_over_the_module_stops_the_service(self):
        source = self.make(self.root / "new", "new")
        self.assertEqual(self.run_cli("module", "install", str(source), "--yes", isatty=False)[0], 0)
        self.assert_stopped_once_with_the_old_code()

    def test_an_install_refused_for_its_hash_stops_nothing(self):
        source = self.make(self.root / "new", "new")
        with self.assertRaises(harness.ConfigError):
            self.run_cli("module", "install", str(source), "--yes", "--sha256=" + "0" * 64, isatty=False)
        self.assertEqual(self.actions, [])

    def test_removing_a_module_whose_stop_failed_keeps_the_code_that_can_stop_it(self):
        snapshot = self.state / "module-trust" / "code" / MODULE / self.old
        with patch.object(module_setup, "run_module_action", return_value=False):
            self.assertEqual(self.run_cli("module", "remove", MODULE, "--yes", isatty=False)[0], 0)
        self.assertTrue(snapshot.is_dir())
        self.assertEqual(module_setup.marked(MODULE, self.state), f"unfinished {self.old}")
        self.assertEqual(self.run_cli("module", "setup", MODULE, "--remove", isatty=False)[0], 0)
        self.assert_stopped_once_with_the_old_code()
        self.assertFalse(snapshot.parent.exists())

    def test_a_link_in_place_of_the_setup_marker_is_not_written_through(self):
        outside = self.root / "outside"
        outside.write_text("untouched")
        marker = module_setup.marker(MODULE, self.state)
        marker.unlink()
        marker.symlink_to(outside)
        with self.assertRaises(harness.ConfigError):
            module_setup.mark_unfinished(MODULE, self.state, self.old)
        self.assertEqual(outside.read_text(), "untouched")

    def test_a_link_in_place_of_the_setup_marker_does_not_block_disabling(self):
        outside = self.root / "outside"
        outside.write_text("untouched")
        marker = module_setup.marker(MODULE, self.state)
        marker.unlink()
        marker.symlink_to(outside)
        with redirect_stderr(io.StringIO()) as errors:
            self.assertEqual(self.run_cli("disable", MODULE, isatty=False)[0], 0)
        self.assertIn(str(marker), errors.getvalue())
        self.assertEqual(outside.read_text(), "untouched")

    def update(self, url):
        repo = self.make(self.root / "repo", "new")
        self.write_source(url)
        # The installer's record: the folder's own .source.json proves nothing about where it came from.
        record_module_origin(self.state / "module-origin", MODULE, {"url": url, "commit": "a" * 40},
                             module_fingerprint(self.installed)["sha256"])
        with harness.ModuleCliTests.fake_clone(self, repo, ["b" * 40]):
            self.assertEqual(self.run_cli("module", "update", MODULE, "--yes", isatty=False)[0], 0)

    def test_an_update_that_leaves_the_module_disabled_stops_the_service(self):
        self.update(self.url)
        self.assert_stopped_once_with_the_old_code()

    def test_an_official_update_restarts_the_service_with_the_new_code(self):
        self.update(harness.ModuleCliTests.OFFICIAL)
        new = module_fingerprint(self.installed)["sha256"]
        self.assertEqual(self.actions, [("service-disable", self.old), ("build", new), ("service-enable", new)])
        self.assertEqual(module_setup.marked(MODULE, self.state), new)

    def assert_started_again(self):
        self.assertEqual(self.actions, [("service-disable", self.old), ("build", self.old),
                                        ("service-enable", self.old)])
        self.assertEqual(module_setup.marked(MODULE, self.state), self.old)

    def test_a_failed_install_or_update_starts_the_service_again(self):
        def refuse(*args, **kwargs):
            raise harness.ConfigError("boom")

        # The names the script already imported.
        failure = patch.dict(harness.GLOBALS, install_module_tree=refuse)
        source = self.make(self.root / "new", "new")
        with self.subTest("install"), failure, self.assertRaises(harness.ConfigError):
            self.run_cli("module", "install", str(source), "--yes", isatty=False)
        self.assert_started_again()
        self.actions.clear()
        with self.subTest("update"), failure, self.assertRaises(harness.ConfigError):
            self.update(self.url)
        self.assert_started_again()

    def test_an_interrupted_change_starts_the_service_again(self):
        def interrupt(*args, **kwargs):
            raise KeyboardInterrupt

        # One patch each: the removal is interrupted while publishing, the others while installing.
        failure = patch.dict(harness.GLOBALS, install_module_tree=interrupt)
        source = self.make(self.root / "new", "new")
        with self.subTest("install"):
            with failure, self.assertRaises(KeyboardInterrupt):
                self.run_cli("module", "install", str(source), "--yes", isatty=False)
            self.assert_started_again()
        self.actions.clear()
        with self.subTest("update"):
            with failure, self.assertRaises(KeyboardInterrupt):
                self.update(self.url)
            self.assert_started_again()
        self.actions.clear()
        with self.subTest("remove"):
            with patch.dict(harness.GLOBALS, publish=interrupt), self.assertRaises(KeyboardInterrupt):
                self.run_cli("module", "remove", MODULE, "--yes", isatty=False)
            self.assertTrue(self.installed.is_dir())
            self.assert_started_again()
        self.actions.clear()
        with self.subTest("remove, before publishing"):
            with patch.dict(harness.GLOBALS, default_settings=interrupt), self.assertRaises(KeyboardInterrupt):
                self.run_cli("module", "remove", MODULE, "--yes", isatty=False)
            self.assertTrue(self.installed.is_dir())
            self.assert_started_again()

    def test_interrupting_the_stop_itself_starts_the_service_again(self):
        def interrupt(code, entry, action, runner, **kwargs):
            self.record(code, entry, action, runner, **kwargs)
            if action == "service-disable":
                raise KeyboardInterrupt
            return True

        source = self.make(self.root / "new", "new")
        changes = {
            "install": lambda: self.run_cli("module", "install", str(source), "--yes", isatty=False),
            "update": lambda: self.update(self.url),
            "remove": lambda: self.run_cli("module", "remove", MODULE, "--yes", isatty=False),
        }
        for name, change in changes.items():
            self.actions.clear()
            with self.subTest(name):
                with patch.object(module_setup, "run_module_action", interrupt), \
                        self.assertRaises(KeyboardInterrupt):
                    change()
                self.assertTrue(self.installed.is_dir())
                self.assert_started_again()

    def test_an_official_update_interrupted_while_enabling_repeats_the_setup(self):
        def interrupt(*args, **kwargs):
            raise KeyboardInterrupt

        with patch.dict(harness.GLOBALS, publish=interrupt), self.assertRaises(KeyboardInterrupt):
            self.update(harness.ModuleCliTests.OFFICIAL)
        new = module_fingerprint(self.installed)["sha256"]
        self.assertEqual(self.actions, [("service-disable", self.old), ("build", new), ("service-enable", new)])
        self.assertEqual(module_setup.marked(MODULE, self.state), new)

    def assert_restarted_after_an_interrupted_tail(self, replaced):
        with patch.dict(harness.GLOBALS, replaced), self.assertRaises(KeyboardInterrupt):
            self.update(harness.ModuleCliTests.OFFICIAL)
        new = module_fingerprint(self.installed)["sha256"]
        self.assertEqual(self.actions, [("service-disable", self.old), ("build", new), ("service-enable", new)])
        self.assertEqual(module_setup.marked(MODULE, self.state), new)

    def test_interrupting_the_update_notice_starts_the_service_again(self):
        notice = harness.GLOBALS["t"]("cli.module_updated", id=MODULE)

        def interrupted_print(*args, **kwargs):
            if args and args[0] == notice:
                raise KeyboardInterrupt

        self.assert_restarted_after_an_interrupted_tail({"print": interrupted_print})

    def test_interrupting_the_clone_removal_starts_the_service_again(self):
        remove = tempfile.TemporaryDirectory.__exit__

        def interrupted_removal(temporary, *args):
            remove(temporary, *args)
            if Path(temporary.name).name.startswith("swayshell-module-"):
                raise KeyboardInterrupt

        with patch.object(tempfile.TemporaryDirectory, "__exit__", interrupted_removal):
            self.assert_restarted_after_an_interrupted_tail({})

    def test_a_modified_module_is_not_started_again_after_a_failed_update(self):
        def refuse(*args, **kwargs):
            raise harness.ConfigError("boom")

        (self.installed / "bin/thermalright_lcd.py").write_text("# changed\n")
        with patch.dict(harness.GLOBALS, install_module_tree=refuse), self.assertRaises(harness.ConfigError):
            self.update(self.url)
        self.assertEqual(self.actions, [("service-disable", self.old)])
        self.assertEqual(module_setup.marked(MODULE, self.state), "")
        changelog = " ".join((ROOT / "CHANGELOG.md").read_text(encoding="utf-8").split())
        self.assertIn("salvo que sus archivos se hayan modificado", changelog)

    def test_a_failed_removal_starts_the_service_again(self):
        def refuse(*args, **kwargs):
            raise harness.ConfigError("boom")

        with patch.dict(harness.GLOBALS, publish=refuse), self.assertRaises(harness.ConfigError):
            self.run_cli("module", "remove", MODULE, "--yes", isatty=False)
        self.assertTrue(self.installed.is_dir())
        self.assert_started_again()


@unittest.skipUnless(QS, "quickshell requerido")
class WindowDisableTests(TemporaryCase):
    """The real module window under an offscreen quickshell, with a controller that only records its calls."""

    def disable(self, stop_status, pending=True, then=""):
        shell = self.root / "shell"
        shell.mkdir()
        for name in ("core", "ui", "modules"):
            (shell / name).symlink_to(ROOT / "shell" / name, target_is_directory=True)
        window = (ROOT / "shell/core/ModuleManagerWindow.qml").read_text(encoding="utf-8")
        for old, new in (('import qs.ui\n', 'import qs.core\nimport qs.ui\n'),
                         ('return ["/usr/bin/systemd-run", "--user", "--wait", "--pipe"',
                          ('return [controller, ...args];\n        return ["/usr/bin/systemd-run", "--user", '
                           '"--wait", "--pipe"')),
                         ("const source = cleanSource(sourceField.text);",
                          'const source = "https://example.test/modules";')):
            self.assertIn(old, window)
            window = window.replace(old, new)
        (shell / "Probe.qml").write_text(window, encoding="utf-8")
        (self.root / "bin").mkdir()
        controller = self.root / "bin/swayshellctl"
        controller.write_text(f'''#!/usr/bin/sh
echo "$*" >> "{self.root}/calls"
case "$1 $2" in
"module setup")
    if [ "$3" = --check ]; then
        echo '{{"id": "demo", "supported": true, "stopPending": {json.dumps(pending)}}}'; exit 0
    fi
    echo '{{"error": "x", "message": "no se detuvo"}}'; exit {stop_status};;
"list --json") echo '[]';;
esac
''', encoding="utf-8")
        controller.chmod(0o700)
        (shell / "shell.qml").write_text('''import QtQuick
import Quickshell
ShellRoot {
    Probe { id: manager }
    // Once the window has loaded, so that a process it starts is running from the next statement on.
    Timer {
        interval: 100; running: true
        onTriggered: { manager.disableModule("demo"); ''' + then + ''' }
    }
    Timer {
        interval: 100; running: true; repeat: true
        onTriggered: if (manager.notice !== "" && !manager.busy) {
            console.log("RESULT " + manager.notice + "|" + manager.detail + "|");
            Qt.quit();
        }
    }
}
''', encoding="utf-8")
        directory = str(self.root)
        env = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QPA_PLATFORMTHEME": "generic",
               "QT_QUICK_BACKEND": "software", "XDG_RUNTIME_DIR": directory, "XDG_CACHE_HOME": directory,
               "XDG_CONFIG_HOME": directory}
        try:
            result = run_in_group([QS, "-p", str(shell / "shell.qml"), "--no-color"], env=env, timeout=12)
            output = result.stdout + result.stderr
        except subprocess.TimeoutExpired as error:
            output = f"timeout {error}"
        log = self.root / "calls"
        calls = log.read_text(encoding="utf-8").splitlines() if log.exists() else []
        found = re.search(r"RESULT ([^|]*)\|([^|]*)\|", output)
        self.assertIsNotNone(found, f"{output}\n{calls}")
        return calls, found.group(1), found.group(2)

    def test_the_module_is_disabled_after_its_service_is_stopped(self):
        calls, notice, detail = self.disable(0)
        self.assertEqual(calls[:2], ["module setup --remove -- demo", "apply --disable=demo"])
        self.assertEqual((notice, detail), ("modules_manager.disabled_ok", ""))

    def test_a_failed_stop_is_shown_as_a_warning(self):
        calls, notice, detail = self.disable(1)
        self.assertEqual(calls[:2], ["module setup --remove -- demo", "apply --disable=demo"])
        # A notice that ends in "failed" is drawn in the warning colour.
        self.assertEqual((notice, detail), ("modules_manager.disabled_stop_failed", "no se detuvo"))
        for language in ("es", "en"):
            catalog = json.loads((ROOT / f"i18n/{language}.json").read_text(encoding="utf-8"))
            self.assertIn(notice, catalog)

    def test_a_stop_that_works_on_the_retry_is_not_reported_as_failed(self):
        calls, notice, detail = self.disable(1, pending=False)
        self.assertEqual(calls[:3], ["module setup --remove -- demo", "apply --disable=demo",
                                     "module setup --check -- demo"])
        self.assertEqual((notice, detail), ("modules_manager.disabled_ok", ""))

    def test_a_search_during_the_stop_does_not_swallow_the_disable(self):
        calls, notice, _detail = self.disable(0, then="manager.look();")
        self.assertEqual(calls[:2], ["module setup --remove -- demo", "apply --disable=demo"])
        self.assertEqual(notice, "modules_manager.disabled_ok")


class DocumentationTests(unittest.TestCase):
    def read(self, name):
        return " ".join((ROOT / "docs" / name).read_text(encoding="utf-8").split())

    def test_the_external_modules_guide_says_the_helper_also_installs_packages(self):
        text = self.read("MODULOS-EXTERNOS.md")
        self.assertNotIn("solo se puede escribir esa regla fija", text)
        self.assertIn("`--setup ID`", text)
        self.assertIn("paquetes de Fedora", text)

    def test_the_external_modules_guide_says_every_way_the_helper_is_installed(self):
        text = self.read("MODULOS-EXTERNOS.md")
        self.assertIn("El ayudante no viene instalado", text)
        paragraph = text[text.index("El ayudante no viene instalado"):][:600]
        for way in ("scripts/install.sh --driver-permissions", "«Configurar»", "swayshellctl module setup ID"):
            self.assertIn(way, paragraph)

    def test_the_installation_guide_says_the_helper_also_installs_packages(self):
        text = self.read("INSTALACION.md")
        self.assertNotIn("sin esa opción no se instala nada de esto", text)
        self.assertIn("el instalador no instala nada de esto", text)
        self.assertIn("paquetes de Fedora de una lista cerrada", text)

    def test_the_documentation_describes_the_module_setup(self):
        text = self.read("MODULOS-EXTERNOS.md")
        for part in ("swayshellctl module setup ID --check", "swayshellctl module setup ID --remove", "«Configurar»"):
            self.assertIn(part, text)


class CommandAndTextTests(TemporaryCase):
    def test_the_window_looks_up_the_new_selection_when_it_checks_the_setup(self):
        # `current` may not be updated yet when onSelectedIdChanged runs.
        window = (ROOT / "shell/core/ModuleManagerWindow.qml").read_text(encoding="utf-8")
        body = re.search(r"\n    function checkSetup\(\).*?\n    \}\n", window, re.DOTALL).group(0)
        self.assertIn("installed.find(item => item.id === selectedId)", body)
        self.assertNotIn("current", body)

    def run_ctl(self, *arguments):
        environment = {**os.environ, "XDG_CONFIG_HOME": str(self.root), "XDG_STATE_HOME": str(self.root),
                       "HOME": str(self.root)}
        return subprocess.run(  # noqa: S603 - this interpreter and the repository script
            [sys.executable, str(ROOT / "bin/swayshellctl"), "module", "setup", *arguments],
            env=environment, capture_output=True, text=True, check=False, timeout=30)

    def test_the_command_answers_in_json_for_a_module_without_a_recipe(self):
        result = self.run_ctl("demo", "--check")
        self.assertEqual((result.returncode, json.loads(result.stdout)), (0, {"id": "demo", "supported": False}))
        result = self.run_ctl("demo", "--remove")
        self.assertEqual((result.returncode, json.loads(result.stdout)), (0, {"error": "", "message": ""}))
        self.assertEqual(self.run_ctl("demo", "--check", "--remove").returncode, 2)

    def test_every_error_has_a_text_in_both_languages(self):
        source = Path(module_setup.__file__).read_text(encoding="utf-8")
        keys = set(re.findall(r'"(module_setup\.[a-z_]+)"', source)) | set(module_setup.ROOT_ERRORS.values())
        for language in ("es", "en"):
            catalog = json.loads((ROOT / f"i18n/{language}.json").read_text(encoding="utf-8"))
            self.assertEqual(sorted(keys - set(catalog)), [], language)

    def test_the_refusal_texts_do_not_promise_that_nothing_changed(self):
        # The same status is a missing signing key, and the helper may already have been installed.
        for language, key, promise in (("es", "clave de firma", "No se cambió nada"),
                                       ("en", "signing key", "Nothing was changed")):
            catalog = json.loads((ROOT / f"i18n/{language}.json").read_text(encoding="utf-8"))
            self.assertIn(key, catalog["module_setup.not_fedora"])
            self.assertNotIn(promise, catalog["module_setup.not_fedora"])
            self.assertNotIn(promise, catalog["module_setup.rejected"])

    def test_the_texts_shown_before_elevating_say_what_root_installs(self):
        window = (ROOT / "shell/core/ModuleManagerWindow.qml").read_text(encoding="utf-8")
        self.assertRegex(window, r'if \(setup\.root === true\) \{\s*'
                                 r'lines\.push\(I18n\.t\("modules_manager\.setup_helper"')
        for language, packages, permanent in (("es", "paquetes de Fedora", "permanente"),
                                              ("en", "Fedora packages", "permanently")):
            catalog = json.loads((ROOT / f"i18n/{language}.json").read_text(encoding="utf-8"))
            with self.subTest("review", language=language):
                self.assertIn(packages, catalog["udev_helper.review"])
                self.assertIn("dnf", catalog["udev_helper.review"])
            with self.subTest("window", language=language):
                self.assertIn(permanent, catalog.get("modules_manager.setup_helper", ""))
                self.assertIn("Polkit", catalog.get("modules_manager.setup_helper", ""))

    def test_the_window_asks_to_connect_the_device_only_when_its_permission_is_missing(self):
        window = (ROOT / "shell/core/ModuleManagerWindow.qml").read_text(encoding="utf-8")
        self.assertRegex(window, r'if \(setup\.permission === true && setup\.connected !== true\)\s*'
                                 r'lines\.push\(I18n\.t\("modules_manager\.setup_disconnected"')

    def test_no_process_of_a_disable_is_started_again_from_its_own_exit(self):
        window = (ROOT / "shell/core/ModuleManagerWindow.qml").read_text(encoding="utf-8")
        self.assertCountEqual(re.findall(r'runStop\("(\w+)"', window), ["setup_stop", "stop_check"])
        self.assertNotRegex(window, r'\brun\("(?:setup_stop|stop_check)"')
        self.assertRegex(window, r"readonly property bool busy: [^\n]*\bstopper\.running\b")

    def test_the_changelog_separates_the_unreleased_section_from_the_last_release(self):
        self.assertIn("\n\n## v0.1.125\n", (ROOT / "CHANGELOG.md").read_text(encoding="utf-8"))

    def test_the_window_waits_longer_than_the_module_script_may_take(self):
        window = (ROOT / "shell/core/ModuleManagerWindow.qml").read_text(encoding="utf-8")
        setup_limit, limit = map(int, re.search(r'\? "(\d+)s" : "(\d+)s";', window).groups())
        entry = module_setup.RECIPES[MODULE]
        self.assertLess(module_setup.ROOT_TIMEOUT_SECONDS + len(entry["apply"]) * module_setup.USER_TIMEOUT_SECONDS,
                        setup_limit)
        self.assertLess(module_setup.STOP_TIMEOUT_SECONDS, limit)
        runner = Runner()
        with patch.object(module_setup, "marked", return_value="x"), \
                patch.object(module_setup, "setup_copy", return_value=self.root), \
                patch.object(module_setup, "marker", return_value=self.root / "marker"):
            self.assertEqual(module_setup.stop(MODULE, self.root, self.root, runner=runner), "")
        self.assertEqual(runner.calls[0][1]["timeout"], module_setup.STOP_TIMEOUT_SECONDS)

    def test_the_window_sets_up_after_the_click_or_from_the_retry_and_only_that_call_may_elevate(self):
        window = (ROOT / "shell/core/ModuleManagerWindow.qml").read_text(encoding="utf-8")
        code = re.sub(r"(?m)^\s*//[^\n]*", "", window)
        # The button, and the chain that only installing or enabling arms.
        self.assertEqual(len(re.findall(r"window\.finishSetup\(\)", code)), 1)
        self.assertEqual(len(re.findall(r"(?m)^ +finishSetup\(\);$", code)), 1)
        self.assertEqual(re.findall(r'chainId = (?!"")([^;\n]+);', code),
                         ['operation === "install" ? justInstalled : runner.target'])
        self.assertEqual(len(re.findall(r'run\("setup", ', code)), 1)
        self.assertIn('operation === "setup" ? unitCommand(args, false) : command(args)', code)
        self.assertIn('command(["module", "setup", "--check", "--", entry.id])', code)


if __name__ == "__main__":
    unittest.main()
