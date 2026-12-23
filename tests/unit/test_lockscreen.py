import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[2]
QS = shutil.which("quickshell") or shutil.which("qs")
sys.path.insert(0, str(ROOT / "lib"))

from swayshell import wallpapers as bg
from swayshell.config import ConfigError, configured_lock_backend, validate_config
from shell.modules.startmenu import wallpapers as wallpaper_cli
sys.path.insert(0, str(ROOT))
from tests.unit.probe_process import run_in_group


class LockIntegrationTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.config_dir = Path(temporary.name) / "swayshell"
        environment = patch.dict(os.environ, {"XDG_CONFIG_HOME": temporary.name})
        environment.start()
        self.addCleanup(environment.stop)

    def test_lock_backend_configuration_defaults_and_validates(self):
        self.assertEqual(validate_config({})["lock"], {"backend": "swaylock"})
        for backend in ("swaylock", "quickshell"):
            raw = {"lock": {"backend": backend}}
            self.assertEqual(validate_config(raw)["lock"], raw["lock"])
            self.assertEqual(validate_config({}, raw)["lock"], raw["lock"])
        for lock in (None, [], "quickshell", {"backend": []}, {"backend": True},
                     {"backend": "swaylock; id"}, {"backend": "/usr/bin/swaylock"},
                     {"backend": "other"}, {"command": "id"}):
            with self.subTest(lock=lock), self.assertRaises(ConfigError):
                validate_config({"lock": lock})

    def test_configured_lock_backend_defaults_for_missing_or_invalid_settings(self):
        self.assertEqual(configured_lock_backend(), "swaylock")
        self.config_dir.mkdir()
        path = self.config_dir / "config.json"
        for raw in ([], {}, {"lock": []}, {"lock": {"backend": "swaylock; id"}},
                    {"lock": {"backend": []}}, {"lock": {"backend": "quickshell"}}):
            path.write_text(json.dumps(raw), encoding="utf-8")
            expected = "quickshell" if raw == {"lock": {"backend": "quickshell"}} else "swaylock"
            self.assertEqual(configured_lock_backend(), expected)
        path.write_text("{", encoding="utf-8")
        self.assertEqual(configured_lock_backend(), "swaylock")

    @patch("swayshell.wallpapers.confirm_shell_locked")
    @patch("swayshell.wallpapers.run_command", side_effect=[False, True])
    @patch("swayshell.wallpapers.executable", side_effect=lambda name: f"/usr/bin/{name}")
    @patch.dict(os.environ, {"WAYLAND_DISPLAY": "wayland-1", "SWAYSOCK": "/run/user/1000/sway.sock"})
    def test_lock_session_prefers_swaylock_even_when_quickshell_is_available(self, _, run, confirm):
        bg.lock_session()
        confirm.assert_not_called()
        probe, launch = [call.args[0] for call in run.call_args_list]
        self.assertEqual(probe, ["/usr/bin/pgrep", "-u", str(os.geteuid()), "-x", "swaylock"])
        self.assertEqual(launch[0], "/usr/bin/systemd-run")
        self.assertEqual(launch[-3:], ["--", "/usr/bin/swaylock", "-f"])

    @patch("swayshell.wallpapers.confirm_shell_locked", return_value=True)
    @patch("swayshell.wallpapers.run_command", return_value=True)
    @patch("swayshell.wallpapers.executable", side_effect=lambda name: f"/usr/bin/{name}")
    @patch.dict(os.environ, {"WAYLAND_DISPLAY": "wayland-1", "SWAYSOCK": "/run/user/1000/sway.sock"})
    def test_explicit_quickshell_backend_preserves_native_lock(self, _, run, confirm):
        self.config_dir.mkdir()
        (self.config_dir / "config.json").write_text('{"lock":{"backend":"quickshell"}}', encoding="utf-8")
        bg.lock_session()
        run.assert_called_once_with(bg.ipc_lock_command())
        confirm.assert_called_once_with()

    @patch("swayshell.wallpapers.confirm_shell_locked")
    @patch("swayshell.wallpapers.run_command", side_effect=[False, False])
    @patch("swayshell.wallpapers.executable", side_effect=lambda name: f"/usr/bin/{name}")
    @patch.dict(os.environ, {"WAYLAND_DISPLAY": "wayland-1", "SWAYSOCK": "/run/user/1000/sway.sock"})
    def test_default_swaylock_failure_is_reported(self, _, run, confirm):
        with self.assertRaisesRegex(bg.WallpaperError, "wallpaper.lock_failed"):
            bg.lock_session()
        self.assertEqual(run.call_count, 2)
        confirm.assert_not_called()

    @patch("swayshell.wallpapers.confirm_shell_locked", return_value=True)
    @patch("swayshell.wallpapers.run_command", return_value=True)
    @patch("swayshell.wallpapers.executable", side_effect=lambda name: "/usr/bin/quickshell" if name == "quickshell" else None)
    @patch.dict(os.environ, {"WAYLAND_DISPLAY": "wayland-1", "SWAYSOCK": "/run/user/1000/sway.sock"})
    def test_lock_session_prefers_shell_ipc_without_swaylock(self, _, run, confirm):
        bg.lock_session()
        run.assert_called_once_with([
            "/usr/bin/quickshell", "ipc", "-p", str(bg.shell_path()), "call", "swayshell", "lock",
        ])
        confirm.assert_called_once_with()

    @patch("swayshell.wallpapers.confirm_shell_locked", return_value=False)
    @patch("swayshell.wallpapers.run_command", side_effect=[True, False, True])
    @patch("swayshell.wallpapers.executable", side_effect=lambda name: f"/usr/bin/{name}")
    @patch.dict(os.environ, {
        "WAYLAND_DISPLAY": "wayland-1",
        "SWAYSOCK": "/run/user/1000/sway.sock",
        "XDG_RUNTIME_DIR": "/run/user/1000",
    })
    @patch("swayshell.wallpapers.configured_lock_backend", return_value="quickshell")
    def test_lock_session_falls_back_to_swaylock_when_is_locked_stays_false(self, _backend, _, run, confirm):
        bg.lock_session()
        confirm.assert_called_once_with()
        ipc_call, pgrep_call, fallback_call = [call.args[0] for call in run.call_args_list]
        self.assertEqual(ipc_call[-3:], ["call", "swayshell", "lock"])
        self.assertEqual(pgrep_call, ["/usr/bin/pgrep", "-u", str(os.geteuid()), "-x", "swaylock"])
        self.assertEqual(fallback_call[0], "/usr/bin/systemd-run")
        self.assertEqual(fallback_call[-3:], ["--", "/usr/bin/swaylock", "-f"])

    @patch("swayshell.wallpapers.confirm_shell_locked", return_value=False)
    @patch("swayshell.wallpapers.run_command", return_value=True)
    @patch("swayshell.wallpapers.executable", side_effect=lambda name: "/usr/bin/quickshell" if name == "quickshell" else None)
    @patch.dict(os.environ, {"WAYLAND_DISPLAY": "wayland-1", "SWAYSOCK": "/run/user/1000/sway.sock"})
    def test_lock_session_reports_failure_when_is_locked_stays_false_without_fallback(self, _, _run, confirm):
        with self.assertRaisesRegex(bg.WallpaperError, "wallpaper.lock_failed"):
            bg.lock_session()
        confirm.assert_called_once_with()

    @patch("swayshell.wallpapers.time.sleep")
    @patch("swayshell.wallpapers.ipc_is_locked", side_effect=[False, True])
    def test_confirm_shell_locked_checks_is_locked_after_delay(self, check, sleep):
        self.assertTrue(bg.confirm_shell_locked(delay=0.1, attempts=3))
        self.assertEqual(check.call_count, 2)
        self.assertEqual(sleep.call_count, 2)

    def test_lock_state_marker_tracks_current_sway_session_only(self):
        with tempfile.TemporaryDirectory() as runtime_dir:
            env = {
                "XDG_RUNTIME_DIR": runtime_dir,
                "WAYLAND_DISPLAY": "wayland-1",
                "SWAYSOCK": "/run/user/1000/sway-ipc.1.sock",
            }
            with patch.dict(os.environ, env, clear=False):
                self.assertFalse(bg.has_active_lock_state())
                self.assertTrue(bg.write_lock_state(True))
                marker = Path(runtime_dir) / bg.LOCK_STATE_NAME
                self.assertTrue(marker.is_file())
                self.assertEqual(marker.stat().st_mode & 0o777, 0o600)
                self.assertTrue(bg.has_active_lock_state())

            with patch.dict(os.environ, {**env, "SWAYSOCK": "/run/user/1000/sway-ipc.2.sock"}, clear=False):
                self.assertFalse(bg.has_active_lock_state())
                self.assertFalse(marker.exists())

            with patch.dict(os.environ, env, clear=False):
                self.assertTrue(bg.write_lock_state(True))
                self.assertTrue(bg.write_lock_state(False))
                self.assertFalse(marker.exists())
                self.assertFalse(bg.has_active_lock_state())

                target = Path(runtime_dir) / "target"
                target.write_text("{}", encoding="utf-8")
                marker.symlink_to(target)
                self.assertFalse(bg.write_lock_state(True))
                self.assertFalse(bg.has_active_lock_state())

    @patch("swayshell.wallpapers.run_command", side_effect=[False, False, True])
    @patch("swayshell.wallpapers.executable", side_effect=lambda name: f"/usr/bin/{name}")
    @patch.dict(os.environ, {
        "WAYLAND_DISPLAY": "wayland-1",
        "SWAYSOCK": "/run/user/1000/sway.sock",
        "XDG_RUNTIME_DIR": "/run/user/1000",
    })
    @patch("swayshell.wallpapers.configured_lock_backend", return_value="quickshell")
    def test_lock_session_falls_back_to_swaylock_when_ipc_is_unavailable(self, _backend, _, run):
        bg.lock_session()
        ipc_call, pgrep_call, fallback_call = [call.args[0] for call in run.call_args_list]
        self.assertEqual(ipc_call[-3:], ["call", "swayshell", "lock"])
        self.assertEqual(pgrep_call, ["/usr/bin/pgrep", "-u", str(os.geteuid()), "-x", "swaylock"])
        self.assertEqual(fallback_call[0], "/usr/bin/systemd-run")
        self.assertIn("--setenv=XDG_RUNTIME_DIR=/run/user/1000", fallback_call)
        self.assertEqual(fallback_call[-3:], ["--", "/usr/bin/swaylock", "-f"])

    @patch("swayshell.wallpapers.run_command", return_value=False)
    @patch("swayshell.wallpapers.executable", side_effect=lambda name: "/usr/bin/quickshell" if name == "quickshell" else None)
    @patch.dict(os.environ, {"WAYLAND_DISPLAY": "wayland-1", "SWAYSOCK": "/run/user/1000/sway.sock"})
    def test_lock_session_reports_failure_when_ipc_fails_and_no_fallback_exists(self, _, _run):
        with self.assertRaisesRegex(bg.WallpaperError, "wallpaper.lock_failed"):
            bg.lock_session()

    @patch("swayshell.wallpapers.shell_available", return_value=True)
    @patch("swayshell.wallpapers.executable", return_value=None)
    @patch.dict(os.environ, {"WAYLAND_DISPLAY": "wayland-1", "SWAYSOCK": "/run/user/1000/sway.sock"})
    def test_lock_dependencies_accepts_running_shell_without_swaylock(self, _, _available):
        self.assertEqual(bg.lock_dependencies(), "")

    @patch("swayshell.wallpapers.shell_available", return_value=False)
    @patch("swayshell.wallpapers.executable", side_effect=lambda name: f"/usr/bin/{name}" if name in ("swaylock", "pgrep") else None)
    @patch.dict(os.environ, {}, clear=True)
    def test_lock_dependencies_requires_session_for_fallback(self, _, _available):
        self.assertEqual(bg.lock_dependencies(), "wallpaper.session_none")

    def test_selected_swaylock_uses_native_lock_when_requirements_are_missing(self):
        for missing in ("pgrep", "systemd-run", "WAYLAND_DISPLAY", "SWAYSOCK"):
            environment = {"WAYLAND_DISPLAY": "wayland-1", "SWAYSOCK": "/run/user/1000/sway.sock"}
            environment.pop(missing, None)
            with self.subTest(missing=missing), \
                    patch.dict(os.environ, environment, clear=True), \
                    patch("swayshell.wallpapers.configured_lock_backend", return_value="swaylock"), \
                    patch("swayshell.wallpapers.executable", side_effect=lambda name: (
                        None if name == missing else f"/usr/bin/{name}")), \
                    patch("swayshell.wallpapers.shell_available", return_value=True), \
                    patch("swayshell.wallpapers.run_command", return_value=True) as run, \
                    patch("swayshell.wallpapers.confirm_shell_locked", return_value=True) as confirm:
                self.assertEqual(bg.lock_dependencies(), "")
                bg.lock_session()
                run.assert_called_once_with(bg.ipc_lock_command())
                confirm.assert_called_once_with()

    def test_selected_swaylock_reports_missing_requirements_without_native_lock(self):
        for missing, error in (("pgrep", "wallpaper.lock_tools_missing"),
                               ("systemd-run", "wallpaper.lock_session_missing"),
                               ("WAYLAND_DISPLAY", "wallpaper.session_no_wayland_display"),
                               ("SWAYSOCK", "wallpaper.session_no_sway_socket")):
            environment = {"WAYLAND_DISPLAY": "wayland-1", "SWAYSOCK": "/run/user/1000/sway.sock"}
            environment.pop(missing, None)
            with self.subTest(missing=missing), \
                    patch.dict(os.environ, environment, clear=True), \
                    patch("swayshell.wallpapers.configured_lock_backend", return_value="swaylock"), \
                    patch("swayshell.wallpapers.executable", side_effect=lambda name: (
                        None if name == missing else f"/usr/bin/{name}")), \
                    patch("swayshell.wallpapers.shell_available", return_value=False), \
                    patch("swayshell.wallpapers.ipc_lock_command", return_value=None):
                self.assertEqual(bg.lock_dependencies(), error)
                with self.assertRaisesRegex(bg.WallpaperError, error):
                    bg.lock_session()

    def test_fallback_names_the_missing_session_before_the_missing_systemd_run(self):
        # Without a session AND without systemd-run, the session is what the user has to fix first.
        for environment, error in (
            ({}, "wallpaper.session_none"),
            ({"SWAYSOCK": "/run/user/1000/sway.sock"}, "wallpaper.session_no_wayland_display"),
            ({"WAYLAND_DISPLAY": "wayland-1"}, "wallpaper.session_no_sway_socket"),
            ({"WAYLAND_DISPLAY": "wayland-1", "SWAYSOCK": "/run/user/1000/sway.sock"}, "wallpaper.lock_session_missing"),
        ):
            with self.subTest(environment=sorted(environment)), \
                    patch.dict(os.environ, environment, clear=True), \
                    patch("swayshell.wallpapers.executable", side_effect=lambda name: (
                        None if name == "systemd-run" else f"/usr/bin/{name}")), \
                    patch("swayshell.wallpapers.run_command", return_value=True) as run:
                with self.assertRaises(bg.WallpaperError) as raised:
                    bg.lock_session_fallback()
                self.assertEqual(str(raised.exception), error)
                run.assert_not_called()

    @patch("swayshell.wallpapers.executable", side_effect=lambda name: "/usr/bin/swayidle" if name == "swayidle" else None)
    def test_swayidle_listener_uses_swayshellctl_lock_without_swaylock(self, _):
        lines = bg.listener_lines(b"set $mod Mod4\n")
        self.assertEqual(len(lines), 2)
        self.assertEqual(lines[0], bg.IDLE_MARKER)
        expected_cmd = f"{bg.DEFAULT_CLI.resolve()} lock"
        self.assertEqual(lines[1], bg.listener_line("/usr/bin/swayidle", expected_cmd))

    @patch("swayshell.wallpapers.executable", side_effect=lambda name: "/usr/bin/swaylock" if name == "swaylock" else None)
    def test_listener_command_falls_back_to_swaylock_when_cli_missing(self, _):
        self.assertEqual(bg.lock_listener_command(cli=None), "/usr/bin/swaylock -f")

    def test_swayshellctl_lock_invokes_ipc_and_reports_error_when_unavailable(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            tools = home / "bin"
            tools.mkdir()
            log = home / "qs.args"
            qs = tools / "quickshell"
            qs.write_text(
                '#!/bin/sh\n'
                'printf "%s\\n" "$@" >> "$HOME/qs.args"\n'
                'if [ "$6" = "isLocked" ]; then\n'
                '  if [ -f "$HOME/not-locked" ]; then printf "false\\n"; else printf "true\\n"; fi\n'
                'fi\n',
                encoding="utf-8",
            )
            qs.chmod(0o700)
            env = {
                **os.environ,
                "HOME": str(home),
                "XDG_CONFIG_HOME": str(home / "config"),
                "XDG_STATE_HOME": str(home / "state"),
                "WAYLAND_DISPLAY": "wayland-1",
                "SWAYSOCK": "/run/user/1000/sway.sock",
                "PATH": str(tools),
            }
            result = subprocess.run(  # noqa: S603 - fixed local CLI and test environment
                [sys.executable, str(ROOT / "bin/swayshellctl"), "lock"],
                env=env, capture_output=True, text=True, check=False, timeout=10,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(log.read_text(encoding="utf-8").splitlines(), [
                "ipc", "-p", str(ROOT / "shell/shell.qml"), "call", "swayshell", "lock",
                "ipc", "-p", str(ROOT / "shell/shell.qml"), "call", "swayshell", "isLocked",
            ])

            (home / "not-locked").touch()
            env["PATH"] = str(tools)
            rejected = subprocess.run(  # noqa: S603 - fixed local CLI and test environment
                [sys.executable, str(ROOT / "bin/swayshellctl"), "lock"],
                env=env, capture_output=True, text=True, check=False, timeout=10,
            )
            self.assertNotEqual(rejected.returncode, 0)
            self.assertIn("No se pudo bloquear", rejected.stderr)

            qs.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
            failed = subprocess.run(  # noqa: S603 - fixed local CLI and test environment
                [sys.executable, str(ROOT / "bin/swayshellctl"), "lock"],
                env=env, capture_output=True, text=True, check=False, timeout=10,
            )
            self.assertNotEqual(failed.returncode, 0)
            self.assertIn("No se pudo bloquear", failed.stderr)

    def test_wallpapers_cli_current_returns_desktop_and_lock_state(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            sway_cfg = home / ".config/sway/config"
            sway_cfg.parent.mkdir(parents=True)
            sway_cfg.write_bytes(b"output * bg #223344 solid_color\n")
            env = {
                "XDG_CONFIG_HOME": str(home / ".config"),
                "XDG_DATA_HOME": str(home / ".local/share"),
                "XDG_STATE_HOME": str(home / ".local/state"),
            }
            with patch.dict(os.environ, env), patch.object(Path, "home", return_value=home):
                data = wallpaper_cli.execute("current", [])
            self.assertEqual(data["current"]["desktop"]["color"], "#223344")
            self.assertEqual(data["current"]["lock"]["path"], "")

    @staticmethod
    def _qml_function(source, signature):
        start = source.index(f"    function {signature}")
        end = source.index("\n    }\n", start)
        return source[start:end]

    def test_lock_screen_does_not_probe_auth_tools_at_startup(self):
        # Regla 2 (#320): `/usr/bin/test -x` no se ejecuta al arrancar el shell. Solo lo lanza
        # lock() la primera vez que se bloquea (también el rescate de un bloqueo previo, que
        # llama a lock() desde checkLockRecovery).
        source = (ROOT / "shell/core/LockScreen.qml").read_text(encoding="utf-8")
        completed = re.search(r"Component\.onCompleted:\s*\{(.*?)\n    \}", source, re.S)
        self.assertIsNotNone(completed)
        self.assertNotIn("probeAuthTools", completed.group(1))
        self.assertNotIn("startNextHelperProbe", completed.group(1))
        # Fuera de su definición, solo lock() lanza la comprobación.
        callers = [m.start() for m in re.finditer(r"\bprobeAuthTools\(\)", source)]
        definition = source.index("function probeAuthTools()")
        outside = [pos for pos in callers if pos != definition + len("function ")]
        self.assertEqual(len(outside), 1)
        lock_body = self._qml_function(source, "lock(): void")
        self.assertIn("probeAuthTools();", lock_body)
        self.assertIn(outside[0], range(source.index(lock_body), source.index(lock_body) + len(lock_body)))

    def test_lock_screen_first_lock_waits_but_is_bounded_and_never_left_unlocked(self):
        # #320: esperar a la comprobación no puede dejar la sesión sin bloquear. Cada
        # resultado reanuda el bloqueo y, si alguno no llega, un plazo cierra la espera.
        source = (ROOT / "shell/core/LockScreen.qml").read_text(encoding="utf-8")
        lock_body = self._qml_function(source, "lock(): void")
        self.assertIn('lockStep() === "wait"', lock_body)
        wait = lock_body[lock_body.index('lockStep() === "wait"'):]
        self.assertLess(wait.index("lockAfterProbe = true;"), wait.index("probeAuthTools();"))
        self.assertLess(wait.index("probeAuthTools();"), wait.index("probeDeadline.restart();"))
        self.assertLess(wait.index("probeDeadline.restart();"), wait.index("return;"))
        # Si ya consta que falta una herramienta no se espera a la otra: lock() sigue a performLock().
        self.assertTrue(lock_body.rstrip().endswith("performLock();"))
        # Plazo: el temporizador usa la constante y al vencer fija el resultado y bloquea.
        deadline = re.search(r"id:\s*probeDeadline\b(.*?)\n    \}", source, re.S)
        self.assertIsNotNone(deadline)
        self.assertIn("interval: LockAuth.PROBE_TIMEOUT_MS", deadline.group(1))
        self.assertIn("lockScreen.expireProbes()", deadline.group(1))
        expire = self._qml_function(source, "expireProbes(): void")
        self.assertIn("LockAuth.settleProbes(", expire)
        for assigned in ("systemdRunChecked", "systemdRunAvailable", "helperChecked", "helperPath"):
            self.assertRegex(expire, rf"\b{assigned} = settled\.{assigned};")
        self.assertTrue(expire.rstrip().endswith("performLock();"))
        # Todo punto que da por comprobada una herramienta reanuda el bloqueo.
        for match in re.finditer(r"\b(?:systemdRunChecked|helperChecked) = true;", source):
            self.assertIn("resumeLockAfterProbe();", source[match.end():match.end() + 80], match.group(0))
        resume = self._qml_function(source, "resumeLockAfterProbe(): void")
        self.assertIn('lockStep() !== "wait"', resume)
        # La cadena de comprobación del ayudante no sigue tras fijarse el resultado por plazo.
        nxt = self._qml_function(source, "startNextHelperProbe(): void")
        self.assertLess(nxt.index("if (helperChecked)"), nxt.index("helperProbeIndex >="))
        # El plazo y la espera al compositor salen de las mismas constantes que usa `swayshellctl`.
        self.assertIn("interval: LockAuth.LOCK_VERIFY_MS", source)

    def test_lock_screen_perform_lock_fails_closed_before_opening_the_session(self):
        source = (ROOT / "shell/core/LockScreen.qml").read_text(encoding="utf-8")
        perform = self._qml_function(source, "performLock(): void")
        # Sale de la espera y, si no hay herramientas comprobadas y presentes, usa swaylock.
        self.assertLess(perform.index("lockAfterProbe = false;"), perform.index("sessionLock.locked = true;"))
        self.assertLess(perform.index("probeDeadline.stop();"), perform.index("sessionLock.locked = true;"))
        guard = re.search(r'if \(lockStep\(\) !== "lock"\) \{(.*?)\n        \}', perform, re.S)
        self.assertIsNotNone(guard)
        self.assertIn("triggerFallbackLock();", guard.group(1))
        self.assertIn("return;", guard.group(1))
        self.assertLess(guard.start(), perform.index("sessionLock.locked = true;"))
        # El bloqueo nativo es la única vía que abre la sesión y solo se alcanza desde aquí.
        self.assertEqual(source.count("sessionLock.locked = true;"), 1)
        # authenticate() ya no improvisa herramientas sin comprobar: nunca se llega a él sin ellas.
        authenticate = self._qml_function(source, "authenticate(secret: string): void")
        self.assertNotIn("Checked", authenticate)
        self.assertIn("systemdRunAvailable ? LockAuth.buildCommand(helperPath, currentUsername) : null", authenticate)
        self.assertNotIn("UNIX_CHKPWD_PATHS", authenticate)

    def test_lock_confirmation_window_outlasts_probe_deadline_and_compositor_wait(self):
        # La confirmación de `swayshellctl lock` debe esperar más que el peor primer bloqueo
        # del shell; si no, swaylock y el bloqueo nativo se lanzarían a la vez.
        auth = (ROOT / "shell/core/LockAuth.js").read_text(encoding="utf-8")
        probe = int(re.search(r"PROBE_TIMEOUT_MS = (\d+);", auth).group(1))
        verify = int(re.search(r"LOCK_VERIFY_MS = (\d+);", auth).group(1))
        with patch("swayshell.wallpapers.time.sleep") as sleep, \
                patch("swayshell.wallpapers.ipc_is_locked", return_value=False):
            self.assertFalse(bg.confirm_shell_locked())
        waited_ms = sum(call.args[0] for call in sleep.call_args_list) * 1000
        self.assertGreater(waited_ms, probe + verify)
        with patch("swayshell.wallpapers.time.sleep"), \
                patch("swayshell.wallpapers.ipc_is_locked", side_effect=[False] * 9 + [True]) as check:
            self.assertTrue(bg.confirm_shell_locked())
        self.assertEqual(check.call_count, 10)

    def test_lock_i18n_and_security_invariants(self):
        es = json.loads((ROOT / "i18n/es.json").read_text(encoding="utf-8"))
        en = json.loads((ROOT / "i18n/en.json").read_text(encoding="utf-8"))
        self.assertEqual(es["lock.password"], "Contraseña")
        self.assertEqual(en["lock.password"], "Password")
        es_lock = {key for key in es if key.startswith("lock.")}
        en_lock = {key for key in en if key.startswith("lock.")}
        self.assertEqual(es_lock, en_lock)
        for key in ("lock.password", "lock.failed", "lock.auth_unavailable", "cli.lock_help"):
            self.assertIn(key, es)
            self.assertIn(key, en)

        shell_qml = (ROOT / "shell/shell.qml").read_text(encoding="utf-8")
        lock_box = (ROOT / "shell/core/LockBox.qml").read_text(encoding="utf-8")
        lock_screen = (ROOT / "shell/core/LockScreen.qml").read_text(encoding="utf-8")
        lock_auth = (ROOT / "shell/core/LockAuth.js").read_text(encoding="utf-8")
        for source in (lock_box, lock_screen, lock_auth):
            self.assertNotRegex(source, r"\bconsole\.(?:log|warn|error|debug|info)\b")
            self.assertNotRegex(source, r"\bproperty\s+string\s+(?:password|secret)\b")

        self.assertIn("WlSessionLock", lock_screen)
        self.assertIn("WlSessionLockSurface", lock_screen)
        self.assertIn("MultiEffect", lock_screen)
        for forbidden in ("Quickshell.Services.Pam", "PamContext", 'configDirectory: "/etc/pam.d"', 'config: "login"', "PamResult"):
            self.assertNotIn(forbidden, lock_screen)
        self.assertEqual(len(re.findall(r"sessionLock\.locked\s*=\s*false", lock_screen)), 1)
        self.assertIn("return sessionLockScreen.isLocked();", shell_qml)
        self.assertNotRegex(lock_screen, r"\bproperty\s+bool\s+isLocked\b")
        self.assertRegex(
            lock_screen,
            r"function\s+isLocked\(\)\s*:\s*bool\s*\{\s*return\s+Boolean\(sessionLock\.locked\);\s*\}",
        )
        self.assertRegex(
            lock_screen,
            r"id:\s*lockVerifyTimer[\s\S]*?if\s*\(sessionLock\.locked\)[\s\S]*?return;[\s\S]*?triggerFallbackLock\(\);",
        )
        self.assertRegex(
            lock_screen,
            r"LockAuth\.resolveUsername\(\s*probedUsername,\s*Quickshell\.env\(\"USER\"\)",
        )
        self.assertIn("if (!probedUsername && !userProbe.running)", lock_screen)
        # La decisión sobre las herramientas vive en LockAuth.lockStep (que usa authToolsMissing)
        # y performLock() la consulta antes de abrir la sesión nativa.
        self.assertIn("return LockAuth.lockStep(", self._qml_function(lock_screen, "lockStep(): string"))
        self.assertRegex(lock_auth, r"function lockStep\([^)]*\)\s*\{\s*if \(authToolsMissing\(")
        perform_lock = self._qml_function(lock_screen, "performLock(): void")
        self.assertLess(
            perform_lock.index('lockStep() !== "lock"'),
            perform_lock.index("sessionLock.locked = true;"),
        )
        self.assertIn("LockAuth.buildCommand", lock_screen)
        self.assertIn("LockAuth.takePayload", lock_screen)
        self.assertIn("LockAuth.classifyExit", lock_screen)
        self.assertIn("cooldownTimer", lock_screen)
        self.assertIn("lock.auth_unavailable", lock_screen)
        self.assertIn("lock-fallback", lock_screen)
        self.assertIn("lock-state", lock_screen)

        self.assertIn('"/usr/bin/systemd-run"', lock_auth)
        self.assertIn('"/usr/bin/unix_chkpwd"', lock_auth)
        self.assertIn('"/usr/sbin/unix_chkpwd"', lock_auth)
        self.assertIn("RETRY_DELAY_MS = 2000", lock_auth)
        self.assertIn(r"/^[a-z_][a-z0-9_-]*\$?$/", lock_auth)
        for token in ('"--user"', '"--pipe"', '"--quiet"', '"--collect"', '"--wait"', '"nonull"'):
            self.assertIn(token, lock_auth)
        self.assertNotIn('"nullok"', lock_auth)

        service = (ROOT / "systemd/swayshell.service").read_text(encoding="utf-8")
        self.assertIn("NoNewPrivileges=yes", service.splitlines())


@unittest.skipUnless(QS, "quickshell requerido para probar LockBox")
class LockBoxQmlTests(unittest.TestCase):
    def test_lock_box_offscreen_theme_input_focus_and_error_flow(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            shell = base / "shell"
            shell.mkdir()
            (shell / "core").symlink_to(ROOT / "shell/core", target_is_directory=True)
            (shell / "ui").symlink_to(ROOT / "shell/ui", target_is_directory=True)
            (base / "i18n").symlink_to(ROOT / "i18n", target_is_directory=True)
            (base / "themes").symlink_to(ROOT / "themes", target_is_directory=True)
            (shell / "shell.qml").write_text("""
import QtQuick
import QtTest
import Quickshell
import qs.core

ShellRoot {
    id: root

    property var submittedSecrets: []
    property int editCount: 0
    property bool firstActive: true

    function findByName(item, name) {
        if (!item) return null;
        if (item.objectName === name) return item;
        const list = item.children || [];
        for (let i = 0; i < list.length; i++) {
            const found = findByName(list[i], name);
            if (found) return found;
        }
        return null;
    }

    function require(condition, message) {
        if (!condition) {
            console.error("LOCKBOX_FAILED:", message);
            Qt.exit(1);
            return false;
        }
        return true;
    }

    FloatingWindow {
        id: win
        implicitWidth: 640
        implicitHeight: 360

        LockBox {
            id: primaryBox
            anchors.left: parent.left
            anchors.verticalCenter: parent.verticalCenter
            anchors.leftMargin: 20
            active: root.firstActive
            onSubmitted: secret => root.submittedSecrets.push(secret)
            onEdited: {
                root.editCount++;
                errorText = "";
            }
        }

        LockBox {
            id: secondaryBox
            anchors.right: parent.right
            anchors.verticalCenter: parent.verticalCenter
            anchors.rightMargin: 20
            active: !root.firstActive
        }

        TestEvent { id: events }
    }

    Timer {
        interval: 40
        repeat: true
        running: true
        property int step: 0
        property int ticks: 0
        property bool verifying: false

        onTriggered: {
            if (verifying)
                return;
            verifying = true;
            try {
                if (!root.require(++ticks < 60, "timed out")) return;
                if (step === 0) {
                    if (!primaryBox.inputActiveFocus)
                        return;
                    const frame = root.findByName(primaryBox, "lockFrame");
                    const placeholder = root.findByName(primaryBox, "lockPlaceholder");
                    const errorLabel = root.findByName(primaryBox, "lockError");
                    const input = primaryBox.textInput;
                    if (!root.require(primaryBox.inputActiveFocus && !secondaryBox.inputActiveFocus,
                        "focus must stay only on the active box")) return;
                    if (!root.require(!secondaryBox.textInput.enabled, "inactive input must be disabled")) return;
                    if (!root.require(Qt.colorEqual(frame.color, Theme.panelBackground)
                        && Qt.colorEqual(frame.border.color, Theme.accent)
                        && frame.border.width === Theme.borderWidth
                        && frame.radius === Theme.panelRadius, "frame must follow Theme tokens")) return;
                    if (!root.require(input.echoMode === TextInput.Password
                        && input.passwordCharacter === "•"
                        && input.font.family === Theme.fontFamily
                        && input.font.pixelSize === Theme.bodyFontSize, "input must mask with dots and use Theme font")) return;
                    if (!root.require(placeholder.visible && placeholder.text === "Contraseña",
                        "Spanish placeholder missing")) return;
                    if (!root.require(!errorLabel.visible, "error must stay hidden initially")) return;

                    I18n.language = "en";
                    step = 1;
                } else if (step === 1) {
                    const frame = root.findByName(primaryBox, "lockFrame");
                    const placeholder = root.findByName(primaryBox, "lockPlaceholder");
                    const errorLabel = root.findByName(primaryBox, "lockError");
                    const input = primaryBox.textInput;
                    if (placeholder.text !== "Password") {
                        if (ticks >= 59)
                            root.require(false, "English placeholder missing");
                        return;
                    }
                    if (!primaryBox.inputActiveFocus)
                        return;

                    // Empty Enter must not submit.
                    events.keyClick(Qt.Key_Return, 0, 0);
                    if (!root.require(root.submittedSecrets.length === 0, "empty Enter submitted")) return;

                    // Type password, verify dots/hidden placeholder, Enter submits & clears buffer.
                    events.keyClick(Qt.Key_A, 0, 0);
                    events.keyClick(Qt.Key_B, 0, 0);
                    events.keyClick(Qt.Key_C, 0, 0);
                    if (!root.require(primaryBox.inputLength === 3 && !placeholder.visible,
                        "typing did not update password buffer")) return;
                    events.keyClick(Qt.Key_Return, 0, 0);
                    if (!root.require(root.submittedSecrets.length === 1
                        && root.submittedSecrets[0] === "abc"
                        && primaryBox.inputLength === 0
                        && input.text === "", "Enter did not submit and clear buffer")) return;

                    // Error state renders briefly and clears when typing resumes.
                    primaryBox.errorText = I18n.t("lock.failed");
                    if (!root.require(errorLabel.visible && errorLabel.text === "Incorrect password"
                        && Qt.colorEqual(frame.border.color, Theme.critical), "error message or border missing")) return;
                    events.keyClick(Qt.Key_X, 0, 0);
                    if (!root.require(primaryBox.errorText === "" && !errorLabel.visible
                        && primaryBox.inputLength === 1, "typing did not clear error")) return;

                    // Escape clears buffer without submitting.
                    events.keyClick(Qt.Key_Escape, 0, 0);
                    if (!root.require(primaryBox.inputLength === 0 && root.submittedSecrets.length === 1,
                        "Escape did not clear buffer")) return;

                    // Switching active screen clears previous buffer and moves focus.
                    events.keyClick(Qt.Key_Z, 0, 0);
                    root.firstActive = false;
                    step = 2;
                } else if (step === 2) {
                    if (!secondaryBox.inputActiveFocus)
                        return;
                    if (!root.require(primaryBox.inputLength === 0 && !primaryBox.inputActiveFocus
                        && secondaryBox.inputActiveFocus, "switching active screen did not transfer focus and clear")) return;
                    console.log("LOCKBOX_QML_OK");
                    Qt.quit();
                }
            } finally {
                verifying = false;
            }
        }
    }
}
""", encoding="utf-8")
            env = {
                **os.environ,
                "QT_QPA_PLATFORM": "offscreen",
                "QT_QPA_PLATFORMTHEME": "generic",
                "QT_QUICK_BACKEND": "software",
                "XDG_RUNTIME_DIR": directory,
                "XDG_CACHE_HOME": directory,
                "XDG_CONFIG_HOME": directory,
                "XDG_STATE_HOME": directory,
            }
            env.pop("WAYLAND_DISPLAY", None)
            result = run_in_group(
                [QS, "-p", str(shell / "shell.qml"), "--no-color"],
                env=env, timeout=10,
            )
            output = result.stdout + result.stderr
            self.assertEqual(result.returncode, 0, output)
            self.assertIn("LOCKBOX_QML_OK", output)
            for err in ("ReferenceError", "TypeError", "Binding loop", "Unable to assign", "Cannot assign"):
                self.assertNotIn(err, output)

    def test_lock_auth_helper_argv_stdin_rc_and_cooldown_in_qml(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            shell = base / "shell"
            shell.mkdir()
            (shell / "core").symlink_to(ROOT / "shell/core", target_is_directory=True)
            helper = base / "fake_chkpwd.py"
            helper.write_text(
                "import json, os, sys\n"
                "data = sys.stdin.buffer.read()\n"
                "secrets = ('s3cr3t-pass', 'wrong-pass')\n"
                "with open(sys.argv[1], 'w', encoding='utf-8') as fh:\n"
                "    json.dump({\n"
                "        'argv': sys.argv[1:],\n"
                "        'env_has_secret': any(s in val for s in secrets for val in os.environ.values()),\n"
                "        'stdin_hex': data.hex(),\n"
                "    }, fh)\n"
                "raise SystemExit(0 if data == (secrets[0] + '\\0').encode('utf-8') else 7)\n",
                encoding="utf-8",
            )
            report_ok = base / "ok.json"
            report_bad = base / "bad.json"
            (shell / "shell.qml").write_text(
                "import QtQuick\n"
                "import Quickshell\n"
                "import Quickshell.Io\n"
                'import "core/LockAuth.js" as LockAuth\n\n'
                "ShellRoot {\n"
                "    id: root\n"
                "    property int stage: 0\n"
                "    property bool okPassed: false\n"
                "    property bool badPassed: false\n"
                "    function fail(msg) { console.error('LOCKAUTH_FAILED:', msg); Qt.exit(1); }\n"
                "    function check(cond, msg) { if (!cond) { fail(msg); return false; } return true; }\n"
                "    Process {\n"
                "        id: proc\n"
                "        stdinEnabled: false\n"
                "        onStarted: {\n"
                "            const payload = LockAuth.takePayload();\n"
                "            if (payload === null) { root.fail('missing payload'); return; }\n"
                "            write(payload);\n"
                "            stdinEnabled = false;\n"
                "        }\n"
                "        onExited: (code, status) => {\n"
                "            const verdict = LockAuth.classifyExit(code, status);\n"
                "            if (root.stage === 0) {\n"
                "                if (!root.check(verdict.ok && verdict.errorKey === '' && verdict.cooldownMs === 0, 'rc 0 must succeed')) return;\n"
                "                root.okPassed = true;\n"
                "                root.stage = 1;\n"
                "                Qt.callLater(() => {\n"
                "                    LockAuth.begin('wrong-pass');\n"
                f"                    proc.command = [{json.dumps(sys.executable)}, {json.dumps(str(helper))}, {json.dumps(str(report_bad))}];\n"
                "                    proc.stdinEnabled = true;\n"
                "                    proc.running = true;\n"
                "                });\n"
                "            } else {\n"
                "                if (!root.check(!verdict.ok && verdict.errorKey === 'lock.failed' && verdict.cooldownMs === 2000, 'rc 7 must fail with 2s cooldown')) return;\n"
                "                root.badPassed = true;\n"
                "                console.log('LOCKAUTH_QML_OK');\n"
                "                Qt.quit();\n"
                "            }\n"
                "        }\n"
                "    }\n"
                "    Component.onCompleted: {\n"
                "        const cmdBin = LockAuth.buildCommand('/usr/bin/unix_chkpwd', 'alice');\n"
                "        const expectedBin = ['/usr/bin/systemd-run', '--user', '--pipe', '--quiet', '--collect', '--wait', '--', '/usr/bin/unix_chkpwd', 'alice', 'nonull'];\n"
                "        if (!check(JSON.stringify(cmdBin) === JSON.stringify(expectedBin), 'unexpected /usr/bin argv')) return;\n"
                "        const cmdSbin = LockAuth.buildCommand('/usr/sbin/unix_chkpwd', '_svc-1$');\n"
                "        const expectedSbin = ['/usr/bin/systemd-run', '--user', '--pipe', '--quiet', '--collect', '--wait', '--', '/usr/sbin/unix_chkpwd', '_svc-1$', 'nonull'];\n"
                "        if (!check(JSON.stringify(cmdSbin) === JSON.stringify(expectedSbin), 'unexpected /usr/sbin argv')) return;\n"
                "        if (!check(LockAuth.buildCommand('/tmp/unix_chkpwd', 'alice') === null, 'arbitrary helper path must be rejected')) return;\n"
                "        if (!check(LockAuth.buildCommand('/usr/bin/unix_chkpwd', 'alice', '/tmp/systemd-run') === null, 'arbitrary runner path must be rejected')) return;\n"
                "        const badUsers = ['', '-root', 'Root', 'alice;id', 'a b', '../etc', 'alice\\n'];\n"
                "        for (let i = 0; i < badUsers.length; i++) {\n"
                "            if (!check(LockAuth.buildCommand('/usr/bin/unix_chkpwd', badUsers[i]) === null, 'invalid user accepted')) return;\n"
                "        }\n"
                "        if (!check(LockAuth.resolveUsername('realuser', 'spoofed', 'other') === 'realuser', 'id -un must win over $USER')) return;\n"
                "        if (!check(LockAuth.resolveUsername('', 'bob', 'charlie') === 'bob', 'resolveUsername $USER fallback')) return;\n"
                "        if (!check(LockAuth.resolveUsername('bad;user', 'bob', 'charlie') === 'bob', 'resolveUsername invalid probed falls back to $USER')) return;\n"
                "        if (!check(LockAuth.resolveUsername('', '-x', 'charlie') === 'charlie', 'resolveUsername LOGNAME fallback')) return;\n"
                "        if (!check(LockAuth.resolveUsername('bad;user', '-x', '') === '', 'resolveUsername rejects all invalid')) return;\n"
                "        if (!check(!LockAuth.authToolsMissing(false, false, false, ''), 'unchecked probes are not missing')) return;\n"
                "        if (!check(!LockAuth.authToolsMissing(true, true, true, '/usr/bin/unix_chkpwd'), 'present auth tools are not missing')) return;\n"
                "        if (!check(LockAuth.authToolsMissing(true, false, true, '/usr/bin/unix_chkpwd'), 'missing systemd-run must block WlSessionLock')) return;\n"
                "        if (!check(LockAuth.authToolsMissing(true, true, true, ''), 'missing unix_chkpwd must block WlSessionLock')) return;\n"
                "        if (!check(LockAuth.authToolsMissing(true, true, true, '/tmp/unix_chkpwd'), 'invalid unix_chkpwd path must block WlSessionLock')) return;\n"
                "        if (!check(LockAuth.authToolsMissing(false, false, true, ''), 'checked missing helper blocks even if runner probe pending')) return;\n"
                "        if (!check(LockAuth.authToolsMissing(true, false, false, ''), 'checked missing runner blocks even if helper probe pending')) return;\n"
                "        const good = '/usr/bin/unix_chkpwd';\n"
                "        if (!check(LockAuth.lockStep(false, false, false, '') === 'wait', 'nothing probed yet must wait')) return;\n"
                "        if (!check(LockAuth.lockStep(true, true, false, '') === 'wait', 'pending helper probe must wait')) return;\n"
                "        if (!check(LockAuth.lockStep(false, false, true, good) === 'wait', 'pending runner probe must wait')) return;\n"
                "        if (!check(LockAuth.lockStep(true, false, false, '') === 'fallback', 'known missing runner falls back without waiting for the helper probe')) return;\n"
                "        if (!check(LockAuth.lockStep(false, false, true, '') === 'fallback', 'known missing helper falls back without waiting for the runner probe')) return;\n"
                "        if (!check(LockAuth.lockStep(true, true, true, '/tmp/unix_chkpwd') === 'fallback', 'invalid helper path falls back')) return;\n"
                "        if (!check(LockAuth.lockStep(true, true, true, good) === 'lock', 'both tools present may open the native lock')) return;\n"
                "        const lateRunner = LockAuth.settleProbes(false, false, true, good);\n"
                "        if (!check(lateRunner.systemdRunChecked && !lateRunner.systemdRunAvailable && lateRunner.helperPath === good, 'unanswered runner probe becomes unavailable')) return;\n"
                "        if (!check(LockAuth.lockStep(lateRunner.systemdRunChecked, lateRunner.systemdRunAvailable, lateRunner.helperChecked, lateRunner.helperPath) === 'fallback', 'deadline with a silent runner probe falls back')) return;\n"
                "        const lateHelper = LockAuth.settleProbes(true, true, false, '');\n"
                "        if (!check(lateHelper.helperChecked && lateHelper.helperPath === '' && lateHelper.systemdRunAvailable, 'unanswered helper probe becomes unavailable')) return;\n"
                "        if (!check(LockAuth.lockStep(lateHelper.systemdRunChecked, lateHelper.systemdRunAvailable, lateHelper.helperChecked, lateHelper.helperPath) === 'fallback', 'deadline with a silent helper probe falls back')) return;\n"
                "        const lateBoth = LockAuth.settleProbes(false, false, false, '');\n"
                "        if (!check(LockAuth.lockStep(lateBoth.systemdRunChecked, lateBoth.systemdRunAvailable, lateBoth.helperChecked, lateBoth.helperPath) === 'fallback', 'deadline with no probe answered falls back')) return;\n"
                "        const answered = LockAuth.settleProbes(true, true, true, good);\n"
                "        if (!check(LockAuth.lockStep(answered.systemdRunChecked, answered.systemdRunAvailable, answered.helperChecked, answered.helperPath) === 'lock', 'the deadline never discards a probe that already answered')) return;\n"
                "        const forged = LockAuth.settleProbes(true, true, true, '/tmp/unix_chkpwd');\n"
                "        if (!check(forged.helperPath === '' && LockAuth.lockStep(forged.systemdRunChecked, forged.systemdRunAvailable, forged.helperChecked, forged.helperPath) === 'fallback', 'settling never keeps an unapproved helper path')) return;\n"
                "        if (!check(LockAuth.PROBE_TIMEOUT_MS > 0 && LockAuth.PROBE_TIMEOUT_MS <= 2000 && LockAuth.LOCK_VERIFY_MS > 0, 'probe deadline must be short and bounded')) return;\n"
                "        LockAuth.begin('secret-once');\n"
                "        const once = LockAuth.takePayload();\n"
                "        if (!check(once === 'secret-once\\0' && once.length === 12 && once.charCodeAt(11) === 0, 'payload must end with NUL')) return;\n"
                "        if (!check(LockAuth.takePayload() === null, 'buffer must clear after takePayload')) return;\n"
                "        LockAuth.begin('secret-clear');\n"
                "        LockAuth.clear();\n"
                "        if (!check(LockAuth.takePayload() === null, 'buffer must clear after clear()')) return;\n"
                "        if (!check(LockAuth.classifyExit(9, 0).cooldownMs === 2000 && !LockAuth.classifyExit(0, 1).ok, 'non-zero or crash exit must fail')) return;\n"
                "        LockAuth.begin('s3cr3t-pass');\n"
                f"        proc.command = [{json.dumps(sys.executable)}, {json.dumps(str(helper))}, {json.dumps(str(report_ok))}];\n"
                "        proc.stdinEnabled = true;\n"
                "        proc.running = true;\n"
                "    }\n"
                "}\n",
                encoding="utf-8",
            )
            env = {
                **os.environ,
                "QT_QPA_PLATFORM": "offscreen",
                "QT_QPA_PLATFORMTHEME": "generic",
                "QT_QUICK_BACKEND": "software",
                "XDG_RUNTIME_DIR": directory,
                "XDG_CACHE_HOME": directory,
                "XDG_CONFIG_HOME": directory,
                "XDG_STATE_HOME": directory,
            }
            env.pop("WAYLAND_DISPLAY", None)
            result = run_in_group(
                [QS, "-p", str(shell / "shell.qml"), "--no-color"],
                env=env, timeout=10,
            )
            output = result.stdout + result.stderr
            self.assertEqual(result.returncode, 0, output)
            self.assertIn("LOCKAUTH_QML_OK", output)
            for err in ("ReferenceError", "TypeError", "Binding loop", "Unable to assign", "Cannot assign"):
                self.assertNotIn(err, output)

            ok_data = json.loads(report_ok.read_text(encoding="utf-8"))
            self.assertEqual(ok_data["stdin_hex"], b"s3cr3t-pass\x00".hex())
            self.assertFalse(ok_data["env_has_secret"])
            self.assertFalse(any("s3cr3t-pass" in arg for arg in ok_data["argv"]))

            bad_data = json.loads(report_bad.read_text(encoding="utf-8"))
            self.assertEqual(bad_data["stdin_hex"], b"wrong-pass\x00".hex())
            self.assertFalse(bad_data["env_has_secret"])
            self.assertFalse(any("wrong-pass" in arg for arg in bad_data["argv"]))


if __name__ == "__main__":
    unittest.main()
