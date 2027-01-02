import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
QS = shutil.which("quickshell") or shutil.which("qs")
NODE = shutil.which("node")
sys.path.insert(0, str(ROOT))
from tests.unit import profile_env  # noqa: F401 - throwaway profile

sys.path.insert(0, str(ROOT / "lib"))

from tests.unit.probe_process import popen_in_group, run_in_group

from swayshell import lock_exec
from swayshell import wallpapers as bg
from swayshell.config import ConfigError, configured_lock_backend, validate_config

from shell.modules.startmenu import wallpapers as wallpaper_cli


def locker_call():
    """What the locker's unit runs: the guard that checks the requester, then swaylock."""
    return ["--", sys.executable, "-I", "-B", str(ROOT / "lib/swayshell/lock_exec.py"),
            str(os.getpid()), "/usr/bin/swaylock", "-f"]


def probe_call():
    """Only a swaylock on this session's display counts as already open."""
    return ["/usr/bin/pgrep", "-u", str(os.geteuid()), "--env", "WAYLAND_DISPLAY=wayland-1",
            "-x", "swaylock"]


class LockIntegrationTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.config_dir = Path(temporary.name) / "swayshell"
        environment = patch.dict(os.environ, {"XDG_CONFIG_HOME": temporary.name})
        environment.start()
        self.addCleanup(environment.stop)

    def test_the_guard_only_serves_a_live_process_of_this_user(self):
        with patch.object(os, "execv") as execv:
            for arguments in ([], [str(os.getpid())], ["0", "/usr/bin/true"], ["-1", "/usr/bin/true"]):
                self.assertEqual(lock_exec.main(arguments), 1)
            with patch.object(os, "geteuid", return_value=os.geteuid() + 1):
                self.assertEqual(lock_exec.main([str(os.getpid()), "/usr/bin/true"]), 1)
            execv.assert_not_called()
            lock_exec.main([str(os.getpid()), "/usr/bin/true"])
            execv.assert_called_once_with("/usr/bin/true", ["/usr/bin/true"])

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
        self.assertEqual(probe, probe_call())
        self.assertEqual(launch[0], "/usr/bin/systemd-run")
        self.assertEqual(launch[-len(locker_call()):], locker_call())

    @patch("swayshell.wallpapers.confirm_shell_locked", return_value=True)
    @patch("swayshell.wallpapers.run_command", return_value=True)
    @patch("swayshell.wallpapers.executable", side_effect=lambda name: f"/usr/bin/{name}")
    @patch.dict(os.environ, {"WAYLAND_DISPLAY": "wayland-1", "SWAYSOCK": "/run/user/1000/sway.sock"})
    def test_explicit_quickshell_backend_preserves_native_lock(self, _, run, confirm):
        self.config_dir.mkdir()
        (self.config_dir / "config.json").write_text('{"lock":{"backend":"quickshell"}}', encoding="utf-8")
        bg.lock_session()
        run.assert_called_once_with(bg.ipc_lock_command(), timeout=bg.LOCK_IPC_TIMEOUT_S)
        confirm.assert_called_once_with()

    @patch("swayshell.wallpapers.confirm_shell_locked")
    @patch("swayshell.wallpapers.run_command", side_effect=[False, False, False])
    @patch("swayshell.wallpapers.executable", side_effect=lambda name: f"/usr/bin/{name}")
    @patch.dict(os.environ, {"WAYLAND_DISPLAY": "wayland-1", "SWAYSOCK": "/run/user/1000/sway.sock"})
    def test_default_swaylock_failure_is_reported(self, _, run, confirm):
        with self.assertRaisesRegex(bg.WallpaperError, "wallpaper.lock_failed"):
            bg.lock_session()
        self.assertEqual(run.call_count, 3)
        confirm.assert_not_called()

    @patch("swayshell.wallpapers.confirm_shell_locked", return_value=True)
    @patch("swayshell.wallpapers.run_command", return_value=True)
    @patch("swayshell.wallpapers.executable", side_effect=lambda name: "/usr/bin/quickshell" if name == "quickshell" else None)
    @patch.dict(os.environ, {"WAYLAND_DISPLAY": "wayland-1", "SWAYSOCK": "/run/user/1000/sway.sock"})
    def test_lock_session_prefers_shell_ipc_without_swaylock(self, _, run, confirm):
        bg.lock_session()
        run.assert_called_once_with([
            "/usr/bin/quickshell", "ipc", "-p", str(bg.shell_path()), "call", "swayshell", "lock",
        ], timeout=bg.LOCK_IPC_TIMEOUT_S)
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
        self.assertEqual(pgrep_call, probe_call())
        self.assertEqual(fallback_call[0], "/usr/bin/systemd-run")
        self.assertEqual(fallback_call[-len(locker_call()):], locker_call())

    @patch("swayshell.wallpapers.confirm_shell_locked", return_value=False)
    @patch("swayshell.wallpapers.run_command", return_value=True)
    @patch("swayshell.wallpapers.executable", side_effect=lambda name: "/usr/bin/quickshell" if name == "quickshell" else None)
    @patch.dict(os.environ, {"WAYLAND_DISPLAY": "wayland-1", "SWAYSOCK": "/run/user/1000/sway.sock"})
    def test_lock_session_reports_failure_when_is_locked_stays_false_without_fallback(self, _, _run, confirm):
        with patch("swayshell.wallpapers.ipc_is_locked", return_value=False), \
                self.assertRaisesRegex(bg.WallpaperError, "wallpaper.lock_failed"):
            bg.lock_session()
        confirm.assert_called_once_with()

    @patch("swayshell.wallpapers.time.sleep")
    @patch("swayshell.wallpapers.ipc_is_locked", side_effect=[False, True])
    def test_confirm_shell_locked_checks_is_locked_after_delay(self, check, sleep):
        self.assertTrue(bg.confirm_shell_locked(delay=0.1, window=3))
        self.assertEqual(check.call_count, 2)
        self.assertEqual(sleep.call_count, 2)

    @staticmethod
    def _fake_clock(query_seconds):
        """A monotonic clock that only moves when the code sleeps or runs an IPC query."""
        clock = {"now": 1000.0, "queries": 0}

        def sleep(seconds):
            clock["now"] += seconds

        def is_locked(timeout=5):
            clock["queries"] += 1
            clock["now"] += min(query_seconds, timeout)  # a subprocess is killed at its timeout
            return False

        return clock, sleep, is_locked

    def _run_confirm(self, query_seconds):
        clock, sleep, is_locked = self._fake_clock(query_seconds)
        with patch("swayshell.wallpapers.time.monotonic", side_effect=lambda: clock["now"]), \
                patch("swayshell.wallpapers.time.sleep", side_effect=sleep), \
                patch("swayshell.wallpapers.ipc_is_locked", side_effect=is_locked):
            start = clock["now"]
            result = bg.confirm_shell_locked()
        return result, clock["now"] - start, clock["queries"]

    def test_confirm_shell_locked_total_wait_is_bounded_even_with_slow_queries(self):
        # El plazo es de tiempo, no de intentos: con consultas instantáneas, lentas (1 s) o que
        # agotan su plazo (5 s) la espera total no supera la ventana más el mínimo de una consulta.
        limit = bg.LOCK_CONFIRM_WINDOW + bg.LOCK_CONFIRM_MIN_QUERY
        for query_seconds in (0.0, 0.5, 1.0, 5.0):
            with self.subTest(query_seconds=query_seconds):
                result, elapsed, queries = self._run_confirm(query_seconds)
                self.assertFalse(result)
                self.assertGreater(queries, 0)
                self.assertGreaterEqual(elapsed, bg.LOCK_CONFIRM_WINDOW - 1e-6)
                self.assertLessEqual(elapsed, limit + 1e-6)

    def test_confirm_shell_locked_rejects_a_non_positive_delay_or_window(self):
        # Sin pausa se lanzarían consultas sin descanso; sin plazo no se consultaría nunca.
        for kwargs in ({"delay": 0}, {"delay": -1}, {"window": 0}, {"window": -1},
                       {"delay": float("nan")}, {"window": float("nan")}):
            with self.subTest(**kwargs), \
                    patch("swayshell.wallpapers.ipc_is_locked") as check, \
                    patch("swayshell.wallpapers.time.sleep") as sleep:
                with self.assertRaises(ValueError):
                    bg.confirm_shell_locked(**kwargs)
                check.assert_not_called()
                sleep.assert_not_called()

    def test_confirm_shell_locked_bounds_each_query_by_the_time_left(self):
        timeouts = []
        clock = {"now": 0.0}

        def is_locked(timeout=5):
            timeouts.append(timeout)
            clock["now"] += timeout
            return False

        with patch("swayshell.wallpapers.time.monotonic", side_effect=lambda: clock["now"]), \
                patch("swayshell.wallpapers.time.sleep", side_effect=lambda s: clock.update(now=clock["now"] + s)), \
                patch("swayshell.wallpapers.ipc_is_locked", side_effect=is_locked):
            bg.confirm_shell_locked(delay=0.15, window=3.0)
        self.assertGreater(len(timeouts), 0)
        self.assertTrue(all(0 < value <= bg.IPC_QUERY_TIMEOUT for value in timeouts))
        self.assertLessEqual(clock["now"], 3.0 + bg.LOCK_CONFIRM_MIN_QUERY + 1e-6)

    def test_ipc_is_locked_passes_its_timeout_to_the_query(self):
        with patch("swayshell.wallpapers.quickshell_executable", return_value="/usr/bin/quickshell"), \
                patch("swayshell.wallpapers.shell_path", return_value=Path("/x/shell.qml")), \
                patch("swayshell.wallpapers.subprocess.run") as run:
            run.return_value = subprocess.CompletedProcess([], 0, stdout="true\n")
            self.assertTrue(bg.ipc_is_locked(timeout=1.25))
            self.assertEqual(run.call_args.kwargs["timeout"], 1.25)
            run.side_effect = subprocess.TimeoutExpired("qs", 1.25)
            self.assertFalse(bg.ipc_is_locked(timeout=1.25))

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
        self.assertEqual(pgrep_call, probe_call())
        self.assertEqual(fallback_call[0], "/usr/bin/systemd-run")
        self.assertIn("--setenv=XDG_RUNTIME_DIR=/run/user/1000", fallback_call)
        self.assertEqual(fallback_call[-len(locker_call()):], locker_call())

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
                    patch("swayshell.wallpapers.executable", side_effect=lambda name, *, missing=missing: (
                        None if name == missing else f"/usr/bin/{name}")), \
                    patch("swayshell.wallpapers.shell_available", return_value=True), \
                    patch("swayshell.wallpapers.run_command", return_value=True) as run, \
                    patch("swayshell.wallpapers.confirm_shell_locked", return_value=True) as confirm:
                self.assertEqual(bg.lock_dependencies(), "")
                bg.lock_session()
                run.assert_called_once_with(bg.ipc_lock_command(), timeout=bg.LOCK_IPC_TIMEOUT_S)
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
                    patch("swayshell.wallpapers.executable", side_effect=lambda name, *, missing=missing: (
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
                # Sin config.json manda el idioma del sistema (#397): el mensaje esperado es el español.
                "LC_ALL": "es_ES.UTF-8",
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
        completed = re.search(r"Component\.onCompleted:\s*\{(.*?)\n    \}", source, re.DOTALL)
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

    def test_lock_screen_startup_defers_the_username_but_keeps_the_lock_recovery(self):
        # #323 (regla 2): `id -un` solo se lanza en lock(); la recuperación del bloqueo tras un
        # fallo es de seguridad y se sigue comprobando al arrancar, sin esperar al primer bloqueo.
        source = (ROOT / "shell/core/LockScreen.qml").read_text(encoding="utf-8")
        completed = re.search(r"Component\.onCompleted:\s*\{(.*?)\n    \}", source, re.DOTALL)
        self.assertIsNotNone(completed)
        self.assertNotIn("probeUsername", completed.group(1))
        self.assertIn("checkLockRecovery();", completed.group(1))
        definition = source.index("function probeUsername()") + len("function ")
        callers = [m.start() for m in re.finditer(r"\bprobeUsername\(\)", source) if m.start() != definition]
        lock_body = self._qml_function(source, "lock(): void")
        lock_start = source.index(lock_body)
        self.assertEqual(len(callers), 1)
        self.assertIn(callers[0], range(lock_start, lock_start + len(lock_body)))
        self.assertLess(lock_body.index("probeUsername();"), lock_body.index("probeAuthTools();"))
        # authenticate() no verifica contra $USER mientras `id -un` sigue en curso.
        authenticate = self._qml_function(source, "authenticate(secret: string): void")
        self.assertIn("!probedUsername && usernamePending", authenticate)
        self.assertNotIn("userProbe.running", authenticate)
        self.assertLess(authenticate.index("usernamePending"), authenticate.index("currentUsername"))
        # Lo escrito no se descarta en silencio: se avisa con una clave i18n es/en.
        self.assertIn('errorKey = "lock.username_pending"', authenticate)
        for lang in ("es", "en"):
            catalog = json.loads((ROOT / f"i18n/{lang}.json").read_text(encoding="utf-8"))
            self.assertTrue(catalog["lock.username_pending"].strip())
        # `id -un` tiene plazo: colgado (NSS/sssd) se detiene y se recurre a $USER/$LOGNAME.
        deadline = re.search(
            r"Timer\s*\{[^{}]*?interval: LockAuth\.TOOLS_TIMEOUT_MS\s*running: lockScreen\.usernamePending\s*"
            r"onTriggered: lockScreen\.abandonUsernameProbe\(\)\s*\}",
            source,
        )
        self.assertIsNotNone(deadline)
        # El plazo apaga una marca propia (no depende de que el proceso muera) y mata con
        # SIGKILL; la salida tardía del proceso abandonado se ignora.
        abandon = self._qml_function(source, "abandonUsernameProbe(): void")
        self.assertLess(abandon.index("usernamePending = false"), abandon.index("userProbe.abandoned = true"))
        self.assertIn("userProbe.signal(9)", abandon)
        probe_def = re.search(r"id: userProbe\b.*?\n    \}", source, re.DOTALL).group(0)
        self.assertRegex(probe_def, r"if \(abandoned\) \{\s*abandoned = false;\s*return;")

    def test_lock_screen_first_lock_waits_but_is_bounded_and_never_left_unlocked(self):
        # #320/#247: esperar a la comprobación no puede dejar la sesión sin bloquear. Cada
        # resultado reanuda el bloqueo y, si alguno no llega, un plazo recurre al respaldo.
        source = (ROOT / "shell/core/LockScreen.qml").read_text(encoding="utf-8")
        lock_body = self._qml_function(source, "lock(): void")
        self.assertLess(lock_body.index("lockAwaitingTools = true;"), lock_body.index("probeAuthTools();"))
        self.assertLess(lock_body.index("probeAuthTools();"), lock_body.index("continueLock();"))
        # Todo punto que da por comprobada una herramienta o el usuario reanuda el bloqueo (por la señal).
        self.assertIn("onSystemdRunCheckedChanged: continueLock()", source)
        self.assertIn("onHelperCheckedChanged: continueLock()", source)
        self.assertIn("onUsernamePendingChanged: continueLock()", source)
        # Si ya consta que falta una herramienta o un nombre válido no se espera al resto: decide LockAuth.lockStep.
        step = self._qml_function(source, "continueLock(): void")
        self.assertRegex(
            step,
            r"LockAuth\.lockStep\(\s*systemdRunChecked,\s*systemdRunAvailable,\s*helperChecked,\s*helperPath,"
            r"\s*usernamePending,\s*currentUsername\s*\)",
        )
        self.assertLess(step.index('step === "fallback"'), step.index('step === "lock"'))
        self.assertIn("triggerFallbackLock(true);", step)
        self.assertLess(step.index("stopFallback();"), step.index("takeNativeLock();"))
        # Plazos: el temporizador usa la constante y al vencer recurre al respaldo.
        deadline = re.search(r"interval: LockAuth\.TOOLS_TIMEOUT_MS(.*?)\n    \}", source, re.DOTALL)
        self.assertIsNotNone(deadline)
        self.assertIn("running: lockScreen.lockAwaitingTools", deadline.group(1))
        self.assertIn("lockScreen.triggerFallbackLock(true);", deadline.group(1))
        # La espera al compositor del propio shell usa su constante; `swayshellctl` no la usa
        # (espera TOOLS_TIMEOUT_MS más un margen, ver wallpapers.LOCK_CONFIRM_WINDOW).
        self.assertIn("interval: LockAuth.LOCK_VERIFY_MS", source)

    def test_lock_screen_native_lock_is_taken_in_a_single_place(self):
        source = (ROOT / "shell/core/LockScreen.qml").read_text(encoding="utf-8")
        # El bloqueo nativo se toma en un único punto, que solo se alcanza desde
        # continueLock (con las dos herramientas presentes) o desde el último recurso.
        self.assertEqual(source.count("sessionLock.locked = true;"), 1)
        take = self._qml_function(source, "takeNativeLock(): void")
        self.assertIn("sessionLock.locked = true;", take)
        self.assertEqual(len(re.findall(r"\btakeNativeLock\(\);", source)), 3)
        # Sin herramientas comprobadas, tras el último recurso, authenticate() prueba la ruta
        # pendiente aprobada para que la sesión se pueda desbloquear; nunca otra.
        authenticate = self._qml_function(source, "authenticate(secret: string): void")
        self.assertIn("LockAuth.UNIX_CHKPWD_PATHS[helperProbeIndex]", authenticate)
        self.assertIn("LockAuth.buildCommand(effectiveHelper, currentUsername)", authenticate)

    def test_lock_confirmation_window_outlasts_the_tools_deadline_with_a_margin(self):
        # La confirmación de `swayshellctl lock` debe esperar el plazo de la comprobación del
        # primer bloqueo (TOOLS_TIMEOUT_MS) y un margen: pasado el plazo el respaldo lo lanza
        # el shell, y `isLocked` sigue siendo falso mientras.
        auth = (ROOT / "shell/core/LockAuth.js").read_text(encoding="utf-8")
        tools_ms = int(re.search(r"TOOLS_TIMEOUT_MS = (\d+);", auth).group(1))
        self.assertEqual(bg.LOCK_CONFIRM_TOOLS_S * 1000, tools_ms)
        self.assertGreaterEqual(bg.LOCK_CONFIRM_MARGIN_S, 0.5)
        self.assertEqual(bg.LOCK_CONFIRM_WINDOW, bg.LOCK_CONFIRM_TOOLS_S + bg.LOCK_CONFIRM_MARGIN_S)
        result, elapsed, _ = self._run_confirm(0.0)
        self.assertFalse(result)
        self.assertGreater(elapsed * 1000, tools_ms + 500)
        clock, sleep, _ = self._fake_clock(0.0)
        answers = iter([False] * 9 + [True])
        with patch("swayshell.wallpapers.time.monotonic", side_effect=lambda: clock["now"]), \
                patch("swayshell.wallpapers.time.sleep", side_effect=sleep), \
                patch("swayshell.wallpapers.ipc_is_locked", side_effect=lambda timeout=5: next(answers)) as check:
            self.assertTrue(bg.confirm_shell_locked())
        self.assertEqual(check.call_count, 10)

    def _run_lock_with_hung_ipc(self, hung):
        """`lock_session` con un reloj simulado: la IPC `hung` no responde y el resto apura su plazo."""
        clock = {"now": 100.0}
        launches = []

        def run(arguments, **kwargs):
            name = Path(arguments[0]).name
            timeout = kwargs["timeout"]
            if name == "quickshell" and arguments[-1] == hung:
                clock["now"] += timeout
                raise subprocess.TimeoutExpired(arguments, timeout)
            if name == "systemd-run":
                launches.append((clock["now"] - 100.0, timeout))
            else:
                clock["now"] += timeout - 0.001
            return subprocess.CompletedProcess(arguments, 1 if name == "pgrep" else 0, "false\n", "")

        def sleep(seconds):
            clock["now"] += seconds

        environment = {"WAYLAND_DISPLAY": "wayland-1", "SWAYSOCK": "/run/user/1000/sway.sock"}
        with patch.dict(os.environ, environment), \
                patch("swayshell.wallpapers.subprocess.run", side_effect=run), \
                patch("swayshell.wallpapers.configured_lock_backend", return_value="quickshell"), \
                patch("swayshell.wallpapers.executable", side_effect=lambda name: f"/usr/bin/{name}"), \
                patch("swayshell.wallpapers.time.monotonic", side_effect=lambda: clock["now"]), \
                patch("swayshell.wallpapers.time.sleep", side_effect=sleep):
            bg.lock_session()
        return launches

    def test_hung_ipc_still_starts_the_fallback_before_logind_gives_up(self):
        for hung in ("lock", "isLocked"):
            with self.subTest(hung=hung):
                [(started, limit)] = self._run_lock_with_hung_ipc(hung)
                # Contando lo que puede tardar en arrancar el respaldo (#729).
                self.assertLess(started + limit, 5.0)

    def _run_lock(self, answer):
        """`lock_session` simulada; `answer(orden, segundos)` da (código, salida) o None si no responde."""
        clock = {"now": 100.0}
        calls = []

        def run(arguments, **kwargs):
            name = Path(arguments[0]).name
            if name == "quickshell":
                name = arguments[-1]
            calls.append((name, clock["now"] - 100.0))
            reply = answer(name, clock["now"] - 100.0)
            if reply is None:
                clock["now"] += kwargs["timeout"]
                raise subprocess.TimeoutExpired(arguments, kwargs["timeout"])
            clock["now"] += 0.01
            return subprocess.CompletedProcess(arguments, reply[0], reply[1], "")

        def sleep(seconds):
            clock["now"] += seconds

        environment = {"WAYLAND_DISPLAY": "wayland-1", "SWAYSOCK": "/run/user/1000/sway.sock"}
        with patch.dict(os.environ, environment), \
                patch("swayshell.wallpapers.subprocess.run", side_effect=run), \
                patch("swayshell.wallpapers.configured_lock_backend", return_value="quickshell"), \
                patch("swayshell.wallpapers.executable", side_effect=lambda name: f"/usr/bin/{name}"), \
                patch("swayshell.wallpapers.time.monotonic", side_effect=lambda: clock["now"]), \
                patch("swayshell.wallpapers.time.sleep", side_effect=sleep):
            bg.lock_session()
        return calls, clock["now"] - 100.0

    def test_a_lock_order_that_times_out_is_confirmed_before_starting_swaylock(self):
        replies = {"lock": None, "isLocked": (0, "true\n")}
        calls, elapsed = self._run_lock(lambda name, now: replies[name])
        self.assertEqual([name for name, _ in calls], ["lock", "isLocked"])
        self.assertLess(elapsed, bg.LOCK_BUDGET_S)

    def test_a_slow_fallback_keeps_its_requester_alive_until_swaylock_has_locked(self):
        def answer(name, now):
            if name == "systemd-run":
                return None
            if name == "pgrep":
                return (0 if now >= 2 else 1), ""  # el proceso existe antes de haber bloqueado
            return (0, "") if name == "systemctl" and now >= 6 else (1, "")

        calls, elapsed = self._run_lock(answer)
        self.assertEqual([name for name, _ in calls].count("systemd-run"), 1)
        self.assertGreaterEqual(elapsed, 6)

    def test_a_swaylock_that_exists_but_never_locks_is_not_a_success(self):
        def answer(name, now):
            if name == "systemd-run":
                return None
            if name == "pgrep":
                return (0 if now >= 2 else 1), ""
            return 1, ""

        with self.assertRaisesRegex(bg.WallpaperError, "wallpaper.lock_failed"):
            self._run_lock(answer)

    def test_a_swaylock_open_from_before_is_enough(self):
        calls, _ = self._run_lock(lambda name, now: (0, "") if name == "pgrep" else (1, "false\n"))
        self.assertNotIn("systemd-run", [name for name, _ in calls])

    def test_a_shell_that_locks_during_the_extra_wait_is_confirmed(self):
        def answer(name, now):
            if name in ("lock", "systemd-run"):
                return None
            if name == "isLocked":
                return 0, "true\n" if now >= 6 else "false\n"
            return 1, ""

        _, elapsed = self._run_lock(answer)
        self.assertGreaterEqual(elapsed, 6)
        self.assertLess(elapsed, 7)

    def test_a_fallback_that_never_locks_fails_after_a_bounded_wait(self):
        seen = []

        def answer(name, now):
            seen.append(now)
            return None if name == "systemd-run" else (1, "")

        with self.assertRaisesRegex(bg.WallpaperError, "wallpaper.lock_failed"):
            self._run_lock(answer)
        self.assertGreaterEqual(seen[-1], bg.LOCK_LAUNCH_GRACE_S)
        self.assertLess(seen[-1], bg.LOCK_BUDGET_S + bg.LOCK_LAUNCH_GRACE_S + 0.5)

    def test_a_failed_fallback_is_not_reported_when_the_session_is_already_locked(self):
        def run_with(locker):
            launched = []

            def answer(name, now):
                if name == "lock":
                    return 0, ""
                if name == "systemd-run":
                    launched.append(now)
                    return 1, ""
                if name == "pgrep":
                    return (0 if launched and locker == "swaylock" else 1), ""
                return 0, "true\n" if launched and locker == "shell" else "false\n"

            self._run_lock(answer)
            return len(launched)

        for locker in ("swaylock", "shell"):
            with self.subTest(locker=locker):
                self.assertEqual(run_with(locker), 1)

    def test_the_lock_deadlines_add_up_below_the_logind_delay(self):
        worst = (bg.LOCK_IPC_TIMEOUT_S + bg.LOCK_CONFIRM_WINDOW + bg.LOCK_CONFIRM_MIN_QUERY
                 + bg.LOCK_PGREP_TIMEOUT_S + bg.LOCK_LAUNCH_MIN_S)
        self.assertLessEqual(worst, bg.LOCK_BUDGET_S)
        self.assertLess(bg.LOCK_BUDGET_S, 5.0)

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
            r"id:\s*lockVerifyTimer[\s\S]*?if\s*\(sessionLock\.locked\)[\s\S]*?return;[\s\S]*?triggerFallbackLock\(false\);",
        )
        self.assertRegex(
            lock_screen,
            r"LockAuth\.resolveUsername\(\s*probedUsername,\s*Quickshell\.env\(\"USER\"\)",
        )
        self.assertIn("if (probedUsername || userProbe.running)", lock_screen)
        # La decisión sobre las herramientas vive en LockAuth.lockStep (que usa authToolsMissing)
        # y continueLock() la consulta antes de tomar el bloqueo nativo.
        self.assertRegex(lock_auth, r"function lockStep\([^)]*\)\s*\{\s*if \(authToolsMissing\(")
        continue_lock = self._qml_function(lock_screen, "continueLock(): void")
        self.assertLess(
            continue_lock.index("LockAuth.lockStep("),
            continue_lock.index("takeNativeLock();"),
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
        self.assertIn("TOOLS_TIMEOUT_MS = 2000", lock_auth)
        self.assertIn("FALLBACK_TIMEOUT_MS = 3000", lock_auth)
        self.assertIn("MAX_USERNAME_LENGTH = 256", lock_auth)
        self.assertIn("INVALID_USERNAME_CHAR_RE", lock_auth)
        self.assertIn("ALL_DIGITS_RE", lock_auth)
        self.assertNotIn(r"/^[a-z_][a-z0-9_-]*\$?$/", lock_auth)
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

                    // Durante la pausa tras un fallo se conserva lo escrito, pero no se envía.
                    primaryBox.coolingDown = true;
                    events.keyClick(Qt.Key_A, 0, 0);
                    events.keyClick(Qt.Key_Return, 0, 0);
                    if (!root.require(input.text === "a" && root.submittedSecrets.length === 1,
                        "cooldown lost or submitted the typed text")) return;
                    primaryBox.coolingDown = false;
                    events.keyClick(Qt.Key_Return, 0, 0);
                    if (!root.require(root.submittedSecrets.length === 2 && root.submittedSecrets[1] === "a",
                        "text typed during the cooldown was not kept")) return;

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
                "        const goodUsers = ['alice', '_svc-1$', 'ana.perez', 'Ana', 'Ana.Ruiz', 'Root', 'nombre.apellido', 'usuario@dominio', 'a'.repeat(256)];\n"
                "        for (let i = 0; i < goodUsers.length; i++) {\n"
                "            const u = goodUsers[i];\n"
                "            if (!check(LockAuth.validUsername(u), 'valid user rejected: ' + u)) return;\n"
                "            const cmd = LockAuth.buildCommand('/usr/bin/unix_chkpwd', u);\n"
                "            if (!check(cmd !== null && cmd[8] === u, 'valid user buildCommand failed: ' + u)) return;\n"
                "        }\n"
                "        const badUsers = ['', '-', '-root', '-x', '.', '..', '0', '1234', 'a'.repeat(257), 'alice:id', 'a b', '../etc', 'a/b', 'alice\\n', 'alice\\r', 'alice\\t', 'alice\\x00', 'alice\\x7f'];\n"
                "        for (let i = 0; i < badUsers.length; i++) {\n"
                "            if (!check(!LockAuth.validUsername(badUsers[i]) && LockAuth.buildCommand('/usr/bin/unix_chkpwd', badUsers[i]) === null, 'invalid user accepted')) return;\n"
                "        }\n"
                "        if (!check(LockAuth.resolveUsername('realuser', 'spoofed', 'other') === 'realuser', 'id -un must win over $USER')) return;\n"
                "        if (!check(LockAuth.resolveUsername('Ana.Ruiz', 'spoofed', 'other') === 'Ana.Ruiz', 'resolveUsername accepts uppercase and dot')) return;\n"
                "        if (!check(LockAuth.resolveUsername('usuario@dominio', '', '') === 'usuario@dominio', 'resolveUsername accepts domain')) return;\n"
                "        if (!check(LockAuth.resolveUsername('', 'bob', 'charlie') === 'bob', 'resolveUsername $USER fallback')) return;\n"
                "        if (!check(LockAuth.resolveUsername('bad:user', 'bob', 'charlie') === 'bob', 'resolveUsername invalid probed falls back to $USER')) return;\n"
                "        if (!check(LockAuth.resolveUsername('', '-x', 'charlie') === 'charlie', 'resolveUsername LOGNAME fallback')) return;\n"
                "        if (!check(LockAuth.resolveUsername('bad:user', '-x', '') === '', 'resolveUsername rejects all invalid')) return;\n"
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
                "        if (!check(LockAuth.lockStep(true, true, true, good, true, '') === 'wait', 'pending username probe must wait when no valid name yet')) return;\n"
                "        if (!check(LockAuth.lockStep(true, true, true, good, false, '') === 'fallback', 'missing username after probe must fall back')) return;\n"
                "        if (!check(LockAuth.lockStep(false, false, false, '', false, '') === 'fallback', 'missing username falls back without waiting for tools')) return;\n"
                "        if (!check(LockAuth.lockStep(true, true, true, good, false, '-x') === 'fallback', 'invalid username must fall back')) return;\n"
                "        if (!check(LockAuth.lockStep(true, true, true, good, true, 'Ana.Ruiz') === 'lock', 'valid env username may lock while id -un finishes')) return;\n"
                "        if (!check(LockAuth.lockStep(true, true, true, good, false, 'Ana.Ruiz') === 'lock', 'valid probed username may open the native lock')) return;\n"
                "        if (!check(LockAuth.lockStep(true, false, false, '', true, '') === 'fallback', 'missing tool falls back without waiting for id -un')) return;\n"
                "        if (!check(LockAuth.TOOLS_TIMEOUT_MS > 0 && LockAuth.TOOLS_TIMEOUT_MS <= 2000 && LockAuth.FALLBACK_TIMEOUT_MS > 0 && LockAuth.LOCK_VERIFY_MS > 0, 'lock deadlines must be short and bounded')) return;\n"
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


FAKE_PROCESS_QML = """
import QtQuick

QtObject {
    id: process

    property bool running: false
    property var command: []
    property bool stdinEnabled: false
    property var processId: 0
    property QtObject stdout

    onCommandChanged: if (running) Spawned.relaunched++

    signal started()
    signal exited(int code, int status)

    onRunningChanged: if (running) Spawned.add(process, command)

    function write(data) {}

    // Como en un proceso real, la salida llega después: la simula finish().
    function signal(number) { Spawned.signals.push(number); }

    function finish(code) {
        started();
        running = false;
        exited(code, 0);
    }
}
"""

FAKE_SPAWNED_QML = """
pragma Singleton
import QtQuick
import Quickshell

Singleton {
    property var list: []
    property var signals: []
    property int relaunched: 0
    property QtObject sessionLock
    function add(process, command) { list.push({process: process, command: command.join(" ")}); }
}
"""

FAKE_COLLECTOR_QML = """
import QtQuick

QtObject {
    property string text: ""
}
"""

FAKE_SESSION_LOCK_QML = """
import QtQuick

QtObject {
    id: fake

    property bool locked: false
    property bool secure: false

    Component.onCompleted: Spawned.sessionLock = fake
}
"""

LOCK_TOOLS_PROBE_QML = """
import QtQuick
import Quickshell
import qs.core

ShellRoot {
    id: root

    property var screen: null
    property var steps: []
    property int rejected: 0
    property int failed: 0

    Component {
        id: factory
        LockScreen {
            onLockRejected: root.rejected++
            onFallbackFailed: root.failed++
        }
    }

    function matching(part) { return Spawned.list.filter(entry => entry.command.indexOf(part) !== -1); }
    function probes() { return matching("/usr/bin/test "); }
    function fallbacks() { return matching("lock-fallback").length; }
    function last(part) { const found = matching(part); return found[found.length - 1].process; }
    function check(condition, message) {
        if (condition)
            return true;
        console.error("LOCKPROBE_FAILED:", message);
        Qt.exit(1);
        return false;
    }
    function fresh() {
        if (screen)
            screen.destroy();
        Spawned.list.length = 0;
        Spawned.signals.length = 0;
        Spawned.relaunched = 0;
        rejected = 0;
        failed = 0;
        screen = factory.createObject(root);
    }
    function fallbackAnswers(message) {
        const process = last("lock-fallback");
        process.stdout.text = JSON.stringify({message: message});
        process.finish(0);
    }
    function hangFallback() {
        const process = last("lock-fallback");
        process.started();
        process.processId = 4242;
    }
    function stopped() { return Spawned.signals.join() === "9"; }
    function pause(milliseconds) { stepper.interval = milliseconds; }
    function recover(state) {
        const process = last("lock-state check");
        process.stdout.text = state;
        process.finish(0);
    }

    Component.onCompleted: {
        steps = [
            // Arrancar no ejecuta ninguna comprobación.
            () => { fresh(); },
            () => check(probes().length === 0, "tools probed at startup")
                && check(matching("/usr/bin/id").length === 0, "username probed at startup")
                && check(matching("lock-state check").length === 1, "lock recovery not checked at startup"),
            // El primer bloqueo comprueba antes de bloquear; repetirlo no sondea de nuevo.
            () => { screen.lock(); screen.lock(); },
            () => check(matching("/usr/bin/id").length === 1, "username must be probed once, by the first lock")
                && check(probes().length === 2, "each tool must be probed once")
                && check(!screen.isLocked() && screen.lockPending, "locked before the tools were checked"),
            () => { last("systemd-run").finish(0); },
            () => check(!screen.isLocked(), "locked with the helper still unchecked"),
            () => { last("unix_chkpwd").finish(0); },
            () => check(screen.isLocked(), "present tools must lock")
                && check(rejected === 0 && fallbacks() === 0, "unexpected fallback"),
            // Sin unix_chkpwd no se bloquea de entrada: se recurre una sola vez al respaldo.
            () => { fresh(); },
            () => { screen.lock(); screen.lock(); },
            // Un lock() entre las dos rutas del ayudante no reinicia el sondeo.
            () => { last("systemd-run").finish(0); last("unix_chkpwd").finish(1); screen.lock(); },
            () => check(matching("/usr/bin/unix_chkpwd").length === 1
                    && matching("/usr/sbin/unix_chkpwd").length === 1, "helper probe restarted")
                && check(Spawned.relaunched === 0, "running helper probe relaunched"),
            () => { last("unix_chkpwd").finish(1); },
            () => check(!screen.isLocked() && !screen.lockPending, "locked without unix_chkpwd")
                && check(rejected === 1 && fallbacks() === 1, "missing helper must fall back once"),
            // Ya comprobado: el siguiente intento recurre al respaldo sin volver a sondear.
            () => { fallbackAnswers(""); Spawned.list.length = 0; screen.lock(); },
            () => check(!screen.isLocked() && probes().length === 0, "known missing tools probed again")
                && check(fallbacks() === 1, "known missing tools must fall back"),
            // Sin systemd-run no se espera al ayudante, y su respuesta tardía no bloquea.
            () => { fresh(); },
            () => { screen.lock(); },
            () => { last("systemd-run").finish(1); },
            () => check(rejected === 1 && fallbacks() === 1, "missing systemd-run must fall back"),
            () => { last("unix_chkpwd").finish(0); },
            () => check(!screen.isLocked() && !screen.lockPending, "late probe locked without systemd-run")
                && check(rejected === 1 && fallbacks() === 1, "late probe repeated the fallback"),
            // Una comprobación que no responde recurre al respaldo al vencer el plazo,
            // y repetir lock() durante la espera no lo alarga.
            () => { fresh(); },
            () => { screen.lock(); last("systemd-run").finish(0); pause(600); },
            () => { screen.lock(); pause(700);
                return check(screen.lockPending && fallbacks() === 0, "fallback before the deadline"); },
            () => { pause(20);
                return check(!screen.isLocked() && !screen.lockPending, "hung probe left the lock pending")
                    && check(rejected === 1 && fallbacks() === 1, "hung probe must fall back once")
                    && check(screen.errorKey === "lock.auth_unavailable", "hung probe without error"); },
            // Con la comprobación aún colgada, otro intento vuelve a tener plazo.
            () => { fallbackAnswers(""); screen.lock(); pause(1300); },
            () => { pause(20);
                return check(!screen.lockPending && fallbacks() === 2, "second wait without deadline")
                    && check(probes().length === 2, "hung probe launched twice"); },
            // La respuesta tardía no bloquea por sí sola, pero sirve al siguiente intento,
            // y el plazo ya no actúa una vez bloqueado.
            () => { last("unix_chkpwd").finish(0); },
            () => check(!screen.isLocked() && fallbacks() === 2, "late probe locked after the deadline"),
            () => { fallbackAnswers(""); screen.lock(); pause(1300); },
            () => { pause(20);
                return check(screen.isLocked(), "late answer must allow the next lock")
                    && check(rejected === 2 && fallbacks() === 2, "deadline fired after locking"); },
            // Si el respaldo no puede actuar, la sesión se bloquea de forma nativa.
            () => { fresh(); },
            () => { screen.lock(); last("systemd-run").finish(0); last("unix_chkpwd").finish(1); },
            () => { last("unix_chkpwd").finish(1); },
            () => check(!screen.isLocked() && fallbacks() === 1, "fallback must be tried first"),
            // Detener el respaldo solo cancela swaylock si el proceso detenido es el que
            // lo pide: la capa "session" dejaría otro proceso vivo en su propia unidad.
            () => check(matching("wallpapers.py lock-fallback").length === 1,
                "stopping the fallback would not cancel its swaylock"),
            () => { fallbackAnswers("wallpaper.lock_tools_missing"); },
            () => check(screen.isLocked(), "failed fallback left the session unlocked")
                && check(fallbacks() === 1 && failed === 0, "native lock reported as a failed lock")
                && check(screen.errorKey === "lock.auth_unavailable", "native lock without a warning"),
            // Igual si el proceso del respaldo termina con error o no llega a arrancar.
            () => { fresh(); },
            () => { screen.lock(); last("systemd-run").finish(1); },
            () => { last("lock-fallback").finish(1); },
            () => check(screen.isLocked() && failed === 0, "crashed fallback left the session unlocked"),
            () => { fresh(); },
            () => { screen.lock(); last("systemd-run").finish(1); },
            () => { last("lock-fallback").running = false; },
            () => check(screen.isLocked() && failed === 0, "unstarted fallback left the session unlocked"),
            // Si Sway rechaza también ese bloqueo nativo, no se reintenta en bucle.
            () => { Spawned.list.length = 0; Spawned.sessionLock.locked = false; },
            () => { fallbackAnswers("wallpaper.lock_failed"); },
            () => check(!screen.isLocked() && fallbacks() === 1, "rejected native lock retried")
                && check(failed === 1, "rejected native lock not reported"),
            // Con el plazo vencido y sin respaldo también se bloquea, y la contraseña se
            // puede verificar aunque la comprobación siga sin responder.
            () => { fresh(); },
            () => { screen.lock(); last("systemd-run").finish(0); last("unix_chkpwd").finish(1); pause(1300); },
            () => { pause(20); fallbackAnswers("wallpaper.lock_tools_missing"); },
            () => check(screen.isLocked(), "hung probe left the session unlocked")
                && check(screen.errorKey === "", "tools not known to be missing reported as such"),
            // Un `id -un` colgado (NSS/sssd) se detiene al vencer su plazo y la verificación
            // recurre a $USER: `id -un` ya no impide verificar la contraseña.
            () => check(last("/usr/bin/id").running === false, "hung id -un not stopped at the deadline"),
            () => { screen.authenticate("secret"); },
            () => check(matching("--pipe").length === 1, "cannot unlock after the deadline")
                && check(matching("--pipe")[0].command.indexOf("/usr/sbin/unix_chkpwd lockprobe nonull") !== -1,
                    "verifier must use the path still being checked"),
            () => { matching("--pipe")[0].process.finish(0); },
            () => check(!screen.isLocked(), "verified password did not unlock"),
            // Mientras `id -un` responde no se verifica contra $USER: se avisa (sin guardar la
            // contraseña) y, si no responde, vence su plazo y se recurre a $USER.
            () => { fresh(); },
            () => { screen.lock(); last("systemd-run").finish(0); last("unix_chkpwd").finish(0); },
            () => check(screen.isLocked() && last("/usr/bin/id").running, "id -un not pending"),
            () => { screen.authenticate("secret"); },
            () => check(matching("--pipe").length === 0 && !screen.authenticating
                    && screen.errorKey === "lock.username_pending",
                    "dropped the password silently or verified against $USER while id -un was pending"),
            () => { pause(1100); },
            () => { pause(20); return check(last("/usr/bin/id").running === false, "hung id -un not stopped"); },
            () => { screen.authenticate("secret"); },
            () => check(matching("--pipe").length === 1 && screen.errorKey === "",
                    "cannot unlock with a hung id -un")
                && check(matching("--pipe")[0].command.indexOf("/usr/bin/unix_chkpwd lockprobe nonull") !== -1,
                    "hung id -un: verifier must use the confirmed helper and fall back to $USER"),
            () => { matching("--pipe")[0].process.finish(0); },
            () => check(!screen.isLocked(), "verified password did not unlock"),
            // Un `id -un` que NO muere tras el plazo (sigue running, con pid): se le manda
            // SIGKILL, deja de contar como pendiente y la contraseña se verifica contra
            // $USER; ni se relanza ni su salida tardía cambia el nombre.
            () => { fresh(); },
            () => { screen.lock(); last("systemd-run").finish(0); last("unix_chkpwd").finish(0); },
            () => { last("/usr/bin/id").processId = 4242; screen.authenticate("secret"); },
            () => check(screen.usernamePending && screen.errorKey === "lock.username_pending"
                    && matching("--pipe").length === 0, "id -un not pending before the deadline")
                && check(Spawned.signals.length === 0, "id -un killed before the deadline"),
            () => { pause(1100); },
            () => { pause(20);
                return check(stopped(), "lingering id -un not sent SIGKILL at the deadline")
                    && check(last("/usr/bin/id").running === true, "test must keep id -un alive")
                    && check(!screen.usernamePending, "lingering id -un still blocks verification"); },
            () => { screen.authenticate("secret"); screen.probeUsername(); },
            () => check(matching("--pipe").length === 1 && screen.errorKey === "",
                    "cannot unlock while the abandoned id -un lingers")
                && check(matching("/usr/bin/id").length === 1, "abandoned id -un relaunched while alive"),
            () => { matching("--pipe")[0].process.finish(0); },
            () => check(!screen.isLocked(), "verified password did not unlock"),
            () => { const probe = last("/usr/bin/id"); probe.stdout.text = "otro\\n"; probe.finish(0); },
            () => check(screen.probedUsername === "" && !screen.usernamePending,
                    "late output of the abandoned id -un was used"),
            // Un respaldo que no termina no deja la sesión abierta: al vencer su plazo se
            // detiene y se bloquea de forma nativa. Repetir lock() no alarga el plazo.
            () => { fresh(); },
            () => { screen.lock(); last("systemd-run").finish(1); hangFallback(); pause(600); },
            () => { screen.lock(); pause(200);
                return check(!screen.isLocked() && Spawned.signals.length === 0,
                    "native lock before the fallback deadline"); },
            () => { pause(400); },
            () => { pause(20);
                return check(screen.isLocked(), "hung fallback left the session unlocked")
                    && check(stopped(), "hung fallback not stopped")
                    && check(fallbacks() === 1 && failed === 0, "hung fallback reported or repeated")
                    && check(screen.errorKey === "lock.auth_unavailable", "native lock without a warning"); },
            () => { last("lock-fallback").finish(9); },
            () => check(screen.isLocked() && fallbacks() === 1 && failed === 0,
                "stopped fallback result was not ignored"),
            // Si Sway rechaza el bloqueo mientras el respaldo detenido aún no ha salido,
            // se relanza al salir. Ese intento es el único que queda: no tiene plazo.
            () => { fresh(); },
            () => { screen.lock(); last("systemd-run").finish(1); hangFallback(); pause(1100); },
            () => { pause(20); Spawned.sessionLock.locked = false;
                return check(stopped(), "hung fallback not stopped")
                    && check(fallbacks() === 1, "fallback relaunched before the stopped one left"); },
            () => { last("lock-fallback").finish(9); },
            () => check(fallbacks() === 2 && failed === 0, "rejected native lock lost the fallback"),
            () => { hangFallback(); pause(1100); },
            () => { pause(20);
                return check(!screen.isLocked() && stopped() && fallbacks() === 2,
                    "fallback after a rejected lock must not have a deadline"); },
            () => { fallbackAnswers("wallpaper.lock_failed"); },
            () => check(failed === 1, "failed retry not reported"),
            // Un bloqueo nativo por otra vía detiene el respaldo pendiente: no debe
            // lanzar swaylock después de desbloquear.
            () => { fresh(); },
            () => { screen.lock(); last("systemd-run").finish(0); pause(1100); },
            () => { pause(20); hangFallback(); last("unix_chkpwd").finish(0); screen.lock();
                return check(screen.isLocked(), "late answer must allow the next lock")
                    && check(stopped(), "pending fallback survived the native lock"); },
            // Única excepción al arranque sin sondeos: recuperar un bloqueo pendiente.
            () => { fresh(); },
            () => { recover('{"locked": false}'); },
            () => check(probes().length === 0 && !screen.lockPending, "probed without a pending lock"),
            () => { fresh(); },
            () => { recover('{"locked": true}'); },
            () => check(probes().length === 2, "recovery must probe the tools")
                && check(matching("/usr/bin/id").length === 1, "recovery must probe the username")
                && check(!screen.isLocked() && screen.lockPending, "recovery locked before the tools were checked"),
            () => { last("systemd-run").finish(0); last("unix_chkpwd").finish(0); },
            () => check(screen.isLocked() && fallbacks() === 0, "pending lock not recovered"),
            () => { console.log("LOCKPROBE_QML_OK"); Qt.quit(); },
        ];
        stepper.start();
    }

    Timer {
        id: stepper
        interval: 20
        repeat: true
        onTriggered: {
            const step = root.steps.shift();
            if (!step || step() === false)
                stop();
        }
    }
}
"""


# Como el gestor de usuario: la unidad no depende de quien la pide, así que sigue adelante
# aunque ese proceso muera; aquí no arranca su orden hasta que la prueba quiere. Se queda en
# el grupo de procesos de la prueba, que lo termina entero al acabar o vencer un plazo.
FAKE_SYSTEMD_RUN = """
import os, subprocess, sys, time
from pathlib import Path

state = Path(os.environ["LOCKTEST_STATE"])
if sys.argv[1] == "--unit-body":
    (state / "queued").touch()
    deadline = time.monotonic() + 30
    while not (state / "start").exists():
        if not state.exists() or time.monotonic() > deadline:
            sys.exit(1)
        time.sleep(0.01)
    code = subprocess.run(sys.argv[2:], check=False, timeout=10).returncode
    (state / "done.tmp").write_text(str(code))
    (state / "done.tmp").rename(state / "done")
    sys.exit(code)
command = sys.argv[sys.argv.index("--") + 1:]
sys.exit(subprocess.run([sys.executable, __file__, "--unit-body", *command],
                        check=False, timeout=45).returncode)
"""

FAKE_SWAYLOCK = """
import os
from pathlib import Path

(Path(os.environ["LOCKTEST_STATE"]) / "locked").touch()
"""


class CancelledFallbackTests(unittest.TestCase):
    """The real helper, the real locker unit command and a real SIGKILL, as the shell sends it."""

    def wait_for(self, path, timeout):
        deadline = time.monotonic() + timeout
        while not path.exists():
            self.assertLess(time.monotonic(), deadline, f"{path.name} never appeared")
            time.sleep(0.01)

    def run_fallback(self, end_requester):
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory)
            programs = state / "bin"
            programs.mkdir()
            for name, body in (("systemd-run", FAKE_SYSTEMD_RUN), ("swaylock", FAKE_SWAYLOCK),
                               ("pgrep", "raise SystemExit(1)")):
                program = programs / name
                program.write_text(f"#!{sys.executable}\n{body}", encoding="utf-8")
                program.chmod(0o700)
            env = {
                "PATH": str(programs), "LOCKTEST_STATE": directory, "XDG_RUNTIME_DIR": directory,
                "WAYLAND_DISPLAY": "locktest-none", "SWAYSOCK": str(state / "none.sock"),
            }
            helper = ROOT / "shell/modules/startmenu/wallpapers.py"
            command = [sys.executable, "-B", str(helper), "lock-fallback"]
            with popen_in_group(command, env=env, stdout=subprocess.PIPE, text=True) as requester:
                self.wait_for(state / "queued", timeout=10)
                end_requester(requester)
                (state / "start").touch()
                self.wait_for(state / "done", timeout=10)
                output = requester.communicate(timeout=10)[0]
            return (state / "locked").exists(), (state / "done").read_text(), output

    def test_locker_runs_while_the_requester_waits(self):
        locked, code, output = self.run_fallback(lambda requester: None)
        self.assertTrue(locked)
        self.assertEqual(code, "0")
        self.assertEqual(json.loads(output), {"message": ""})

    def test_locker_never_starts_once_the_requester_was_killed(self):
        def kill_unreaped(requester):
            # La shell aún no ha recogido el proceso: queda como zombi.
            requester.kill()
            deadline = time.monotonic() + 10
            while not os.waitid(os.P_PID, requester.pid, os.WEXITED | os.WNOWAIT | os.WNOHANG):
                self.assertLess(time.monotonic(), deadline, "the requester survived SIGKILL")
                time.sleep(0.01)

        def kill_reaped(requester):
            requester.kill()
            requester.wait(timeout=10)

        for end_requester in (kill_unreaped, kill_reaped):
            with self.subTest(end_requester=end_requester.__name__):
                locked, code, _output = self.run_fallback(end_requester)
                self.assertFalse(locked, "swaylock started after the fallback was stopped")
                self.assertNotEqual(code, "0")


@unittest.skipUnless(NODE, "node requerido para probar la tabla de nombres de LockAuth")
class LockAuthTableTests(unittest.TestCase):
    def test_only_a_rejected_password_is_reported_as_wrong(self):
        script = r"""
const assert = require("assert");
const vm = require("vm");
const ctx = {};
vm.runInNewContext(require("fs").readFileSync(process.argv[1], "utf8"), ctx);

assert.strictEqual(ctx.classifyExit(7, 0).errorKey, "lock.failed");
for (const [code, status] of [[1, 0], [4, 0], [9, 0], [203, 0], [0, 1], [7, 1]]) {
    const verdict = ctx.classifyExit(code, status);
    assert.strictEqual(verdict.ok, false, `${code}/${status}`);
    assert.strictEqual(verdict.errorKey, "lock.verify_error", `${code}/${status}`);
    assert.strictEqual(verdict.cooldownMs, 2000, `${code}/${status}`);
}
"""
        result = run_in_group([NODE, "-e", script, str(ROOT / "shell/core/LockAuth.js")], timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        for language in ("es", "en"):
            texts = json.loads((ROOT / f"i18n/{language}.json").read_text(encoding="utf-8"))
            messages = {texts[f"lock.{key}"]
                        for key in ("failed", "verify_error", "verify_timeout", "auth_unavailable")}
            self.assertEqual(len(messages), 4, language)

    def test_username_table_build_command_and_lock_step(self):
        script = r"""
const assert = require("assert");
const fs = require("fs");
const vm = require("vm");

const code = fs.readFileSync(process.argv[1], "utf8");
const ctx = {};
vm.runInNewContext(code, ctx);

const valid = [
    "alice",
    "_svc-1$",
    "nombre.apellido",
    "ana.perez",
    "Ana",
    "Ana.Ruiz",
    "Root",
    "usuario@dominio",
    "ana.perez@example.com",
    "DOMINIO\\ana",
    "1user",
    ".oculto",
    "a".repeat(65),
    "a".repeat(256),
];
for (const name of valid) {
    assert.strictEqual(ctx.validUsername(name), true, `debe aceptar: ${name}`);
    const cmd = ctx.buildCommand("/usr/bin/unix_chkpwd", name);
    assert.ok(Array.isArray(cmd), `buildCommand debe devolver orden para: ${name}`);
    assert.strictEqual(cmd[cmd.length - 2], name);
    assert.strictEqual(cmd[cmd.length - 1], "nonull");
}

const invalid = [
    "",
    null,
    undefined,
    123,
    "-",
    "-x",
    "-root",
    ".",
    "..",
    "0",
    "1000",
    "a".repeat(257),
    "a/b",
    "../etc",
    "/root",
    "a:b",
    ":root",
    "a b",
    " alice",
    "alice ",
    "a\tb",
    "alice\n",
    "alice\r",
    "alice\x00",
    "alice\x1b",
    "alice\x7f",
    "alice\u0085",
];
for (const name of invalid) {
    assert.strictEqual(ctx.validUsername(name), false, `debe rechazar: ${JSON.stringify(name)}`);
    assert.strictEqual(ctx.buildCommand("/usr/bin/unix_chkpwd", name), null, `buildCommand debe rechazar: ${JSON.stringify(name)}`);
}

assert.strictEqual(ctx.resolveUsername("Ana.Ruiz", "otro", ""), "Ana.Ruiz");
assert.strictEqual(ctx.resolveUsername("", "usuario@dominio", ""), "usuario@dominio");
assert.strictEqual(ctx.resolveUsername("-x", "123", "nombre.apellido"), "nombre.apellido");
assert.strictEqual(ctx.resolveUsername("", "-x", "a:b"), "");

const helper = "/usr/bin/unix_chkpwd";
assert.strictEqual(ctx.lockStep(true, true, true, helper, true, ""), "wait");
assert.strictEqual(ctx.lockStep(true, true, true, helper, false, ""), "fallback");
assert.strictEqual(ctx.lockStep(false, false, false, "", false, ""), "fallback");
assert.strictEqual(ctx.lockStep(true, true, true, helper, false, "-x"), "fallback");
assert.strictEqual(ctx.lockStep(true, false, false, "", true, ""), "fallback");
assert.strictEqual(ctx.lockStep(true, true, true, helper, true, "Ana.Ruiz"), "lock");
assert.strictEqual(ctx.lockStep(true, true, true, helper, false, "usuario@dominio"), "lock");
"""
        result = run_in_group([NODE, "-e", script, str(ROOT / "shell/core/LockAuth.js")], timeout=10)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


LOCK_USERNAME_GUARD_QML = """
import QtQuick
import Quickshell
import qs.core

ShellRoot {
    id: root

    property var screen: null
    property var steps: []
    property int rejected: 0
    property int failed: 0

    Component {
        id: factory
        LockScreen {
            onLockRejected: root.rejected++
            onFallbackFailed: root.failed++
        }
    }

    function matching(part) { return Spawned.list.filter(entry => entry.command.indexOf(part) !== -1); }
    function fallbacks() { return matching("lock-fallback").length; }
    function last(part) { const found = matching(part); return found[found.length - 1].process; }
    function check(condition, message) {
        if (condition)
            return true;
        console.error("LOCKUSER_FAILED:", message);
        Qt.exit(1);
        return false;
    }
    function fresh() {
        if (screen)
            screen.destroy();
        Spawned.list.length = 0;
        Spawned.signals.length = 0;
        Spawned.relaunched = 0;
        rejected = 0;
        failed = 0;
        screen = factory.createObject(root);
    }
    function fallbackAnswers(message) {
        const process = last("lock-fallback");
        process.stdout.text = JSON.stringify({message: message});
        process.finish(0);
    }
    function pause(milliseconds) { stepper.interval = milliseconds; }

    Component.onCompleted: {
        steps = [
            // Sin $USER/$LOGNAME válidos: espera a `id -un` y, si falla, recurre a swaylock sin bloqueo nativo.
            () => { fresh(); },
            () => { screen.lock(); last("systemd-run").finish(0); last("unix_chkpwd").finish(0); },
            () => check(!screen.isLocked() && screen.lockPending && fallbacks() === 0,
                "locked natively before id -un resolved an empty username"),
            () => { last("/usr/bin/id").finish(1); },
            () => check(!screen.isLocked() && !screen.lockPending, "took native lock without valid username")
                && check(rejected === 1 && fallbacks() === 1, "unresolved username must fall back once")
                && check(screen.errorKey === "lock.auth_unavailable", "unresolved username without error"),
            // Si `id -un` devuelve un nombre no válido (guion inicial), recurre al respaldo sin bloqueo nativo.
            () => { fresh(); },
            () => { screen.lock(); last("systemd-run").finish(0); last("unix_chkpwd").finish(0); },
            () => { const idProc = last("/usr/bin/id"); idProc.stdout.text = "-x\\n"; idProc.finish(0); },
            () => check(!screen.isLocked() && !screen.lockPending && fallbacks() === 1,
                "invalid probed username must fall back without native lock"),
            // Si `id -un` falla antes que las herramientas, recurre al respaldo sin esperarlas.
            () => { fresh(); },
            () => { screen.lock(); last("/usr/bin/id").finish(1); },
            () => check(!screen.isLocked() && rejected === 1 && fallbacks() === 1,
                "failed id -un must fall back without waiting for tool probes"),
            () => { last("systemd-run").finish(0); last("unix_chkpwd").finish(0); },
            () => check(!screen.isLocked() && fallbacks() === 1, "late tool probes locked without username"),
            // Si `id -un` no llega a arrancar, recurre al respaldo de inmediato.
            () => { fresh(); },
            () => { screen.lock(); last("/usr/bin/id").running = false; },
            () => check(!screen.isLocked() && fallbacks() === 1, "unstarted id -un must fall back"),
            // Si `id -un` se cuelga sin $USER/$LOGNAME, al vencer el plazo recurre al respaldo.
            () => { fresh(); },
            () => { screen.lock(); last("systemd-run").finish(0); last("unix_chkpwd").finish(0); pause(1100); },
            () => { pause(20);
                return check(!screen.isLocked() && !screen.lockPending && fallbacks() === 1
                    && screen.errorKey === "lock.auth_unavailable",
                    "hung id -un without fallback env must use swaylock"); },
            // Si además falla el respaldo, el último recurso toma el bloqueo nativo con aviso.
            () => { fallbackAnswers("wallpaper.lock_tools_missing"); },
            () => check(screen.isLocked() && screen.errorKey === "lock.auth_unavailable",
                "last-resort native lock without username must still lock and warn"),
            // Con un nombre válido con mayúsculas y punto devuelto por `id -un`, bloquea y desbloquea.
            () => { fresh(); },
            () => { screen.lock(); last("systemd-run").finish(0); last("unix_chkpwd").finish(0); },
            () => check(!screen.isLocked() && fallbacks() === 0, "must wait for id -un before locking"),
            () => { const idProc = last("/usr/bin/id"); idProc.stdout.text = "Ana.Ruiz\\n"; idProc.finish(0); },
            () => check(screen.isLocked() && fallbacks() === 0, "valid NSS username from id -un must lock"),
            () => { screen.authenticate("secret"); },
            () => check(matching("--pipe").length === 1
                    && matching("--pipe")[0].command.indexOf("/usr/bin/unix_chkpwd Ana.Ruiz nonull") !== -1,
                    "authenticate must pass Ana.Ruiz to unix_chkpwd"),
            () => { matching("--pipe")[0].process.finish(0); },
            () => check(!screen.isLocked(), "Ana.Ruiz did not unlock"),
            // También con usuario@dominio.
            () => { fresh(); },
            () => { screen.lock(); last("systemd-run").finish(0); last("unix_chkpwd").finish(0); },
            () => { const idProc = last("/usr/bin/id"); idProc.stdout.text = "usuario@dominio\\n"; idProc.finish(0); },
            () => check(screen.isLocked() && fallbacks() === 0, "domain username must lock"),
            () => { screen.authenticate("secret"); },
            () => check(matching("--pipe").length === 1
                    && matching("--pipe")[0].command.indexOf("/usr/bin/unix_chkpwd usuario@dominio nonull") !== -1,
                    "authenticate must pass usuario@dominio to unix_chkpwd"),
            // Un fallo técnico no es una contraseña incorrecta; durante la pausa no se
            // verifica nada y escribir no borra el motivo (#729).
            () => { matching("--pipe")[0].process.finish(4); },
            () => check(screen.isLocked() && screen.coolingDown && screen.errorKey === "lock.verify_error",
                    "technical failure must say so: " + screen.errorKey),
            () => { screen.clearError(); screen.authenticate("secret"); },
            () => check(matching("--pipe").length === 1 && screen.errorKey === "lock.verify_error",
                    "cooldown must keep the message and refuse new attempts"),
            () => { pause(2100); },
            () => { pause(20); },
            () => { screen.authenticate("secret"); last("--pipe").finish(7); },
            () => check(screen.isLocked() && screen.errorKey === "lock.failed",
                    "rejected password: " + screen.errorKey),
            () => { pause(2100); },
            () => { pause(20); },
            () => {
                screen.authenticate("secret");
                const process = last("--pipe");
                process.processId = 42;
                process.started();
                pause(1100);
            },
            () => { pause(20); const process = last("--pipe"); process.running = false; process.exited(9, 0); },
            () => check(screen.isLocked() && screen.errorKey === "lock.verify_timeout",
                    "timeout must say so: " + screen.errorKey),
            () => { pause(2100); },
            () => { pause(20); },
            () => { screen.authenticate("secret"); last("--pipe").finish(0); },
            () => check(!screen.isLocked(), "usuario@dominio did not unlock"),
            () => { console.log("LOCKUSER_QML_OK"); Qt.quit(); },
        ];
        stepper.start();
    }

    Timer {
        id: stepper
        interval: 20
        repeat: true
        onTriggered: {
            const step = root.steps.shift();
            if (!step || step() === false)
                stop();
        }
    }
}
"""


@unittest.skipUnless(QS, "quickshell requerido para probar LockScreen")
class LockToolsProbeQmlTests(unittest.TestCase):
    def _run_lockscreen_probe(self, shell_qml, marker, extra_env=None):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            core = base / "shell/core"
            core.mkdir(parents=True)
            for source in (ROOT / "shell/core").iterdir():
                if source.name not in ("LockScreen.qml", "qmldir"):
                    (core / source.name).symlink_to(source)
            (base / "i18n").symlink_to(ROOT / "i18n", target_is_directory=True)
            (base / "themes").symlink_to(ROOT / "themes", target_is_directory=True)

            # La lógica real de LockScreen con procesos y bloqueo de sesión simulados.
            screen = (ROOT / "shell/core/LockScreen.qml").read_text(encoding="utf-8")
            screen = screen[:screen.index("        surface: Component {")] + "    }\n}\n"
            screen = screen.replace("import Quickshell.Wayland\n", "")
            screen = screen.replace("WlSessionLock {", "FakeSessionLock {")
            screen = re.sub(r"\bProcess \{", "FakeProcess {", screen)
            screen = screen.replace("StdioCollector {", "FakeCollector {")
            # Plazo más corto que el real para no alargar la prueba.
            self.assertIn("interval: LockAuth.TOOLS_TIMEOUT_MS", screen)
            screen = screen.replace("interval: LockAuth.TOOLS_TIMEOUT_MS", "interval: 1000")
            self.assertIn("interval: LockAuth.FALLBACK_TIMEOUT_MS", screen)
            screen = screen.replace("interval: LockAuth.FALLBACK_TIMEOUT_MS", "interval: 1000")
            self.assertIn("interval: LockAuth.AUTH_TIMEOUT_MS", screen)
            screen = screen.replace("interval: LockAuth.AUTH_TIMEOUT_MS", "interval: 1000")
            (core / "LockScreen.qml").write_text(screen, encoding="utf-8")

            qmldir = (ROOT / "shell/core/qmldir").read_text(encoding="utf-8")
            qmldir += (
                "FakeCollector 1.0 FakeCollector.qml\n"
                "FakeProcess 1.0 FakeProcess.qml\n"
                "FakeSessionLock 1.0 FakeSessionLock.qml\n"
                "singleton Spawned 1.0 Spawned.qml\n"
            )
            (core / "qmldir").write_text(qmldir, encoding="utf-8")
            (core / "FakeCollector.qml").write_text(FAKE_COLLECTOR_QML, encoding="utf-8")
            (core / "FakeProcess.qml").write_text(FAKE_PROCESS_QML, encoding="utf-8")
            (core / "FakeSessionLock.qml").write_text(FAKE_SESSION_LOCK_QML, encoding="utf-8")
            (core / "Spawned.qml").write_text(FAKE_SPAWNED_QML, encoding="utf-8")
            (base / "shell/shell.qml").write_text(shell_qml, encoding="utf-8")

            env = {
                **os.environ,
                "QT_QPA_PLATFORM": "offscreen",
                "QT_QPA_PLATFORMTHEME": "generic",
                "QT_QUICK_BACKEND": "software",
                "XDG_RUNTIME_DIR": directory,
                "XDG_CACHE_HOME": directory,
                "XDG_CONFIG_HOME": directory,
                "XDG_STATE_HOME": directory,
                # Sesión ficticia: habilita la recuperación sin tocar la real.
                "WAYLAND_DISPLAY": "lockprobe-none",
                "SWAYSOCK": str(base / "none.sock"),
            }
            if extra_env:
                env.update(extra_env)
            result = run_in_group(
                [QS, "-p", str(base / "shell/shell.qml"), "--no-color"],
                env=env, timeout=20,
            )
            output = result.stdout + result.stderr
            self.assertEqual(result.returncode, 0, output)
            self.assertIn(marker, output)
            for err in ("ReferenceError", "TypeError", "Binding loop", "Unable to assign", "Cannot assign"):
                self.assertNotIn(err, output)

    def test_tools_are_probed_on_first_lock_and_never_at_startup(self):
        # Sin nombre sondeado, el verificador usa el del entorno.
        self._run_lockscreen_probe(LOCK_TOOLS_PROBE_QML, "LOCKPROBE_QML_OK", {"USER": "lockprobe"})

    def test_unresolved_username_falls_back_and_nss_names_unlock(self):
        self._run_lockscreen_probe(
            LOCK_USERNAME_GUARD_QML, "LOCKUSER_QML_OK", {"USER": "", "LOGNAME": ""},
        )


if __name__ == "__main__":
    unittest.main()
