import json
import os
import runpy
import shlex
import signal
import sys
import unittest
from contextlib import redirect_stderr
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tests.unit import profile_env  # noqa: F401 - throwaway profile

sys.path.insert(0, str(ROOT / "lib"))

from swayshell import wallpapers as bg
from swayshell.sway_config import (
    BEGIN,
    END,
    ConfigBusy,
    config_lock,
    preserved_wallpaper_lines,
)

from shell.modules.startmenu import wallpapers as wallpaper_cli


def png(width=2560, height=1440):
    return (b"\x89PNG\r\n\x1a\n\x00\x00\x00\x0dIHDR"
            + width.to_bytes(4, "big") + height.to_bytes(4, "big") + b"\x08\x06\x00\x00\x00\x00\x00\x00\x00")


class WallpaperTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name)
        self.home = self.base / "home with spaces"
        self.assets = ROOT / "assets/wallpapers"
        self.library = self.home / ".local/share/swayshell/wallpapers"
        self.sway_config = self.home / ".config/sway/config"
        self.lock_config = self.home / ".config/swaylock/config"
        self.sway_config.parent.mkdir(parents=True)
        self.lock_config.parent.mkdir(parents=True)
        self.original_sway = b"# user settings\noutput * bg #181825 solid_color\n" + BEGIN + (
            b"\nclient.focused #000000 #000000 #ffffff #000000 #000000\n"
            + END + b"\n# keep trailing settings\n"
        )
        self.original_lock = b"# personal options\r\nimage=DP-1:/custom/original.png\ncolor=abcdef\nscaling=tile\nclock"
        self.sway_config.write_bytes(self.original_sway)
        self.lock_config.write_bytes(self.original_lock)
        self.lock_config.chmod(0o644)
        self.xdg = self.base / "xdg config"
        self.xdg.mkdir()
        environment = patch.dict(os.environ, {
            "XDG_CONFIG_HOME": str(self.xdg), "SWAYSOCK": str(self.base / "sway.sock"),
        })
        environment.start()
        self.addCleanup(environment.stop)
        validation = patch("swayshell.wallpapers.check_reload", return_value="")
        self.check_reload = validation.start()
        self.addCleanup(validation.stop)

    @staticmethod
    def expected_listener(screen_off, *, before_sleep=True):
        """Managed swayidle directive for a screen-off delay in minutes."""
        lock = shlex.quote(bg.lock_listener_command())
        power_on = shlex.quote('/usr/bin/swaymsg "output * power on"')
        line = f"exec /usr/bin/swayidle -w lock {lock}"
        if before_sleep:
            line += f" before-sleep {lock}"
        if screen_off:
            power_off = shlex.quote('/usr/bin/swaymsg "output * power off"')
            line += f" timeout {screen_off * 60} {power_off} resume {power_on}"
        return os.fsencode(line + f" unlock {power_on}")

    def write_screen_off(self, minutes):
        directory = self.xdg / "swayshell"
        directory.mkdir(parents=True, exist_ok=True)
        (directory / "config.json").write_text(
            json.dumps({"idle": {"screenOff": minutes}}), encoding="utf-8")

    def refresh(self, value, current=(101,), older=()):
        """Run refresh_listener on the temporary Sway config with the live tools mocked.

        `current` are the PIDs running the configured listener and `older` the ones of earlier versions.
        """
        def running(variants):
            return list(current) if len(variants) == 1 else sorted([*current, *older])

        lock = bg.lock_listener_command()
        variants = bg.managed_variants("/usr/bin/swayidle", lock, "/usr/bin/swaymsg")
        environment = {"XDG_CONFIG_HOME": str(self.home / ".config"),
                       "XDG_STATE_HOME": str(self.base / "state")}
        with patch.dict(os.environ, environment), \
                patch("swayshell.wallpapers.executable", side_effect=lambda name: f"/usr/bin/{name}"), \
                patch("swayshell.wallpapers.stop_managed_listener", return_value=[]) as stop, \
                patch("swayshell.wallpapers.managed_listener_pids", side_effect=running), \
                patch("swayshell.wallpapers.apply_live", return_value=True) as live:
            result = bg.refresh_listener(value, home=self.home)
        return result, stop, live, variants

    def seed_listener(self, screen_off):
        self.sway_config.write_bytes(
            self.original_sway.replace(
                END, bg.IDLE_MARKER + b"\n" + self.expected_listener(screen_off) + b"\n" + END))

    @staticmethod
    def write_process(proc, pid, argv, uid=None):
        directory = proc / str(pid)
        directory.mkdir(parents=True)
        (directory / "cmdline").write_bytes(b"".join(os.fsencode(argument) + b"\0" for argument in argv))
        owner = os.geteuid() if uid is None else uid
        (directory / "status").write_text(f"Name:\tswayidle\nUid:\t{owner}\t{owner}\t{owner}\t{owner}\n")

    def image(self, name, content=None):
        path = self.home / name
        path.write_bytes(png() if content is None else content)
        return path

    def change(self, action, target="desktop", mode="fill", value=""):
        return bg.change(action, target, mode, value, home=self.home, assets=self.assets,
                         library=self.library, sway_config=self.sway_config, lock_config=self.lock_config)

    def test_magic_dimensions_and_mismatched_extension(self):
        jpeg = b"\xff\xd8\xff\xe0\x00\x04ab\xff\xc2\x00\x0b\x08\x00\x18\x00\x20\x01\x01\x11\x00"
        gif = b"GIF89a\x20\x00\x18\x00\x00\x00\x00"
        webp = b"RIFF\x16\x00\x00\x00WEBPVP8X\x0a\x00\x00\x00\x00\x00\x00\x00\x1f\x00\x00\x17\x00\x00"
        for suffix, payload in ((".png", png()), (".jpg", jpeg), (".gif", gif), (".webp", webp)):
            with self.subTest(suffix=suffix):
                image = self.image("magic.txt", payload)
                self.assertEqual(bg.read_image(str(image), self.home, self.assets)[2], suffix)
        with self.assertRaisesRegex(bg.WallpaperError, "invalid_image"):
            bg.read_image(str(self.image("fake.png", b"PNG in the name only")), self.home, self.assets)
        for payload in (png(16385, 1), png(1, 0), b"GIF87a\xff\xff\x01\x00\x00\x00\x00"):
            with self.subTest(payload=payload), self.assertRaisesRegex(bg.WallpaperError, "image_dimensions"):
                bg.image_format(payload)
        for width, height in ((16384, 1), (10000, 10000)):
            self.assertEqual(bg.image_format(png(width, height)), ".png")
        for width, height in ((16384, 16384), (10000, 10001)):
            with self.assertRaisesRegex(bg.WallpaperError, "image_dimensions"):
                bg.image_format(png(width, height))
        for payload in (b"GIF89a", b"\xff\xd8\xff\xc0\x00\xff", webp[:-1]):
            with self.assertRaisesRegex(bg.WallpaperError, "invalid_image"):
                bg.image_format(payload)

    def test_bounded_regular_file_reads_and_symlinks(self):
        large = self.image("large.png")
        with large.open("ab") as image:
            image.truncate(bg.MAX_BYTES + 1)
        with self.assertRaisesRegex(bg.WallpaperError, "image_size"):
            bg.read_image(str(large), self.home, self.assets)
        fifo = self.home / "named-pipe.png"
        os.mkfifo(fifo)
        with self.assertRaisesRegex(bg.WallpaperError, "invalid_path"):
            bg.read_image(str(fifo), self.home, self.assets)
        outside = self.base / "outside.png"
        outside.write_bytes(png())
        link = self.home / "link.png"
        link.symlink_to(outside)
        linked_directory = self.home / "linked-directory"
        linked_directory.symlink_to(self.base, target_is_directory=True)
        for path in (link, linked_directory / outside.name, self.home / "missing.png"):
            with self.assertRaisesRegex(bg.WallpaperError, "invalid_path"):
                bg.read_image(str(path), self.home, self.assets)
        link.unlink()
        link.symlink_to(self.image("inside.png"))
        self.assertEqual(bg.read_image(str(link), self.home, self.assets)[2], ".png")

    def test_path_safety_and_durable_copy(self):
        original = self.image("-foto á; $ fiesta.png")
        copied = bg.store_image(original.name, self.home, self.assets, self.library)
        self.assertEqual(copied.read_bytes(), original.read_bytes())
        self.assertRegex(copied.name, r"^[a-zA-Z0-9_-]+\.png$")
        self.assertEqual(copied.stat().st_mode & 0o777, 0o644)
        self.assertEqual(self.library.stat().st_mode & 0o777, 0o700)
        original.unlink()
        self.assertEqual(bg.store_image(str(copied), self.home, self.assets, self.library), copied)
        same = self.library / "-with spaces.png"
        same.write_bytes(png())
        self.assertEqual(bg.store_image(str(same), self.home, self.assets, self.library), same)
        self.assertEqual(bg.desktop_arguments("fit", bg.COLOR, same)[3], f'"{same}"')
        for name in ('double"quote.png', "single'quote.png", "line\nbreak.png"):
            path = self.image(name)
            with self.assertRaisesRegex(bg.WallpaperError, "invalid_path"):
                bg.store_image(str(path), self.home, self.assets, self.library)
        link = self.home / "library-parent-link"
        link.symlink_to(self.base, target_is_directory=True)
        with self.assertRaisesRegex(bg.WallpaperError, "invalid_path"):
            bg.store_image(str(same), self.home, self.assets, link / "wallpapers")
        self.assertFalse((self.base / "wallpapers").exists())

    def test_wallpaper_library_resolves_a_home_data_link_and_keeps_final_directory_private(self):
        dotfiles = self.home / "dotfiles/data"
        dotfiles.mkdir(parents=True, mode=0o750)
        default_data = self.home / ".local/share"
        default_data.parent.mkdir()
        xdg_data = self.home / "custom-data"
        source = self.image("wallpaper.png")
        for data_home in (default_data, xdg_data):
            with self.subTest(data_home=data_home):
                data_home.symlink_to(dotfiles, target_is_directory=True)
                library = data_home / data_home.name / "swayshell/wallpapers"
                previous_umask = os.umask(0)
                try:
                    copied = bg.store_image(str(source), self.home, self.assets, library)
                finally:
                    os.umask(previous_umask)
                actual_library = dotfiles / data_home.name / "swayshell/wallpapers"
                self.assertEqual(copied.parent, actual_library)
                self.assertEqual(copied.read_bytes(), source.read_bytes())
                self.assertEqual(actual_library.stat().st_mode & 0o777, 0o700)
                self.assertEqual(actual_library.parent.stat().st_mode & 0o777, 0o755)
                self.assertEqual(actual_library.parent.parent.stat().st_mode & 0o777, 0o755)

    def test_wallpaper_library_rejects_final_symlinks_inside_home(self):
        existing = self.home / "existing-library"
        existing.mkdir(mode=0o755)
        self.library.parent.mkdir(parents=True)
        source = self.image("wallpaper.png")
        for target in (existing, self.home / "missing-library"):
            with self.subTest(target=target):
                self.library.symlink_to(target, target_is_directory=True)
                with self.assertRaisesRegex(bg.WallpaperError, "invalid_path"):
                    bg.store_image(str(source), self.home, self.assets, self.library)
                self.assertEqual(self.library.readlink(), target)
                self.library.unlink()
        self.assertEqual(list(existing.iterdir()), [])

    def test_catalog_includes_bundle_picture_directories_and_library(self):
        for index, directory in enumerate((self.home / "Pictures", self.home / "Imágenes", self.library)):
            directory.mkdir(parents=True)
            (directory / f"{directory.name}.JPEG").write_bytes(png(width=2560 + index))
            (directory / "unsupported.txt").write_text("skip")
        items = bg.catalog(self.home, self.assets, self.library)
        self.assertEqual({item["name"] for item in items}, {
            "crystalshell-1.png",
            "eleven-horizon.png",
            "swayshell-aurora-acantilado.jpeg",
            "swayshell-aurora-fiordo.jpeg",
            "swayshell-cristal-fluido.jpeg",
            "swayshell-maple-1.png",
            "swayshell-maple-2.png",
            "Pictures.JPEG",
            "Imágenes.JPEG",
            "wallpapers.JPEG",
        })

    def test_bundled_wallpapers_are_credited(self):
        credits = (ROOT / "assets/wallpapers/CREDITS").read_text(encoding="utf-8")
        for path in sorted(self.assets.iterdir()):
            if path.suffix.lower() in bg.IMAGE_SUFFIXES:
                with self.subTest(file=path.name):
                    self.assertIn(path.name, credits)
                    self.assertTrue(bg.read_image(str(path), self.home, self.assets)[1])

    def test_catalog_prefers_original_name_and_tracks_the_identical_stored_copy(self):
        assets = self.base / "assets"
        assets.mkdir()
        original = assets / "maple.png"
        original.write_bytes(png())
        stored = bg.store_image(str(original), self.home, assets, self.library)

        self.assertNotEqual(original.name, stored.name)
        self.assertEqual(bg.catalog(self.home, assets, self.library), [{
            "name": original.name, "path": str(original), "url": original.as_uri(),
            "aliases": [str(stored)],
        }])

        original.unlink()
        self.assertEqual([image["path"] for image in bg.catalog(self.home, assets, self.library)], [str(stored)])

    # Without swayidle no listener line is added, whatever the host has installed.
    @patch("swayshell.wallpapers.executable", return_value=None)
    @patch("swayshell.wallpapers.apply_live", return_value=True)
    def test_both_writes_backup_and_restore(self, live, _):
        image = self.image("forest with spaces.png")
        self.assertEqual(self.change("apply", "both", "fit", str(image)), "wallpaper.saved")
        copied, = list(self.library.iterdir())
        arguments = ["output", "*", "bg", f'"{copied}"', "fit"]
        live.assert_called_once_with(arguments)
        sway = self.sway_config.read_bytes()
        self.assertIn(b"# user settings\noutput * bg #181825 solid_color\n", sway)
        self.assertIn((" ".join(arguments) + "\n").encode(), sway.split(END)[0])
        self.assertTrue(sway.endswith(b"# keep trailing settings\n"))
        self.assertIn(b"client.focused", sway)
        swaylock = self.lock_config.read_bytes()
        self.assertIn(b"scaling=fit\ncolor=181825\nimage=" + os.fsencode(copied), swaylock)
        self.assertIn(bg.LOCK_DISABLED + b"image=DP-1:/custom/original.png\n", swaylock)
        self.assertTrue(swaylock.endswith(b"clock"))
        self.assertEqual(self.lock_config.stat().st_mode & 0o777, 0o644)

        self.assertEqual(self.change("apply", "both", "solid", "#AABBCC"), "wallpaper.saved")
        live.assert_called_with(["output", "*", "bg", "#AABBCC", "solid_color"])
        self.assertNotIn(os.fsencode(copied), self.sway_config.read_bytes())
        self.assertIn(b"scaling=solid_color\ncolor=AABBCC\n", self.lock_config.read_bytes())
        for config, original in ((self.sway_config, self.original_sway), (self.lock_config, self.original_lock)):
            backup = config.with_name(config.name + ".swayshell-wallpaper.bak")
            self.assertEqual(backup.read_bytes(), original)
            self.assertEqual(backup.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.change("restore"), "wallpaper.restored")
        live.assert_called_with(["reload"])
        self.assertEqual(self.sway_config.read_bytes(), self.original_sway)
        self.assertEqual(self.lock_config.read_bytes(), self.original_lock)
        self.assertEqual(self.change("restore"), "wallpaper.restored")
        self.assertEqual(live.call_args_list[-1].args, (["reload"],))
        self.assertEqual(live.call_count, 4)

    @patch("swayshell.wallpapers.executable", return_value=None)
    @patch("swayshell.wallpapers.apply_live", return_value=False)
    def test_restore_keeps_managed_default_wallpaper(self, live, _):
        expected_default = os.fsencode(f'output * bg "{self.assets / "swayshell-maple-1.png"}" fill')
        self.assertEqual(bg.default_desktop_line(), expected_default)
        self.assertEqual(bg.default_desktop_line(self.home / "missing.png"), b"output * bg #000000 solid_color")
        self.assertEqual(bg.default_desktop_line(self.image("unsafe$name.png")), b"output * bg #000000 solid_color")
        original = BEGIN + b"\n" + bg.DEFAULT_WALLPAPER + b"\n" + bg.default_desktop_line() + b"\n" + END + b"\n"
        self.sway_config.write_bytes(original)
        self.assertEqual(preserved_wallpaper_lines(original), [])
        self.change("apply", "desktop", "solid", "#AABBCC")
        updated = self.sway_config.read_bytes()
        self.assertIn(expected_default, updated)
        preserved = preserved_wallpaper_lines(updated)
        self.assertIn(b"output * bg #AABBCC solid_color", preserved)
        self.assertNotIn(expected_default, preserved)
        self.change("restore")
        self.assertEqual(self.sway_config.read_bytes(), original)
        self.assertEqual(live.call_args.args, (["reload"],))

    @patch("swayshell.wallpapers.executable", return_value=None)
    @patch("swayshell.wallpapers.apply_live", return_value=False)
    def test_offline_saves_and_lock_target_does_not_touch_sway(self, live, _):
        self.assertEqual(self.change("apply", "lock", "solid", "#001122"), "wallpaper.saved")
        self.assertEqual(self.sway_config.read_bytes(), self.original_sway)
        live.assert_not_called()
        self.assertEqual(self.change("apply", "desktop", "solid", "#334455"), "wallpaper.saved_offline")
        live.assert_called_once_with(["output", "*", "bg", "#334455", "solid_color"])
        self.assertIn(b"output * bg #334455 solid_color", self.sway_config.read_bytes())

    @patch("swayshell.wallpapers.apply_live", return_value=True)
    def test_gif_and_webp_are_rejected_before_copying_for_lock_destinations(self, live):
        formats = (
            b"GIF89a\x20\x00\x18\x00\x00\x00\x00",
            b"RIFF\x16\x00\x00\x00WEBPVP8X\x0a\x00\x00\x00\x00\x00\x00\x00\x1f\x00\x00\x17\x00\x00",
        )
        for payload in formats:
            source = self.image("disguised.png", payload)
            for target in ("lock", "both"):
                with self.assertRaisesRegex(bg.WallpaperError, "lock_image_format"):
                    self.change("apply", target, value=str(source))
        self.assertFalse(self.library.exists())
        self.assertEqual(self.sway_config.read_bytes(), self.original_sway)
        self.assertEqual(self.lock_config.read_bytes(), self.original_lock)
        live.assert_not_called()
        for suffix, payload in zip((".gif", ".webp"), formats):
            source = self.image("disguised.png", payload)
            self.assertEqual(self.change("apply", value=str(source)), "wallpaper.saved")
            self.assertEqual(len(list(self.library.glob(f"*{suffix}"))), 1)

    @patch("swayshell.wallpapers.run_command", side_effect=[False, True, True])
    @patch("swayshell.wallpapers.executable",
           side_effect=lambda name: f"/usr/bin/{name}" if name not in ("swayidle", "quickshell", "qs") else None)
    @patch.dict(os.environ, {"WAYLAND_DISPLAY": "wayland-1", "SWAYSOCK": "/run/user/1000/sway.sock"})
    def test_lock_without_managed_block_and_repeated_click_use_one_locker(self, executable, run):
        user_config = b"# user's Sway configuration\n"
        self.sway_config.write_bytes(user_config)
        with patch.object(Path, "home", return_value=self.home), patch.object(wallpaper_cli, "config_lock") as lock:
            self.assertEqual(wallpaper_cli.execute("lock", []), {"message": ""})
            self.assertEqual(wallpaper_cli.execute("lock", []), {"message": ""})
        lock.assert_not_called()
        self.assertEqual(self.sway_config.read_bytes(), user_config)
        self.assertEqual(self.lock_config.read_bytes(), self.original_lock)
        self.assertEqual(list(self.sway_config.parent.iterdir()), [self.sway_config])
        first_probe, launch, second_probe = [call.args[0] for call in run.call_args_list]
        self.assertEqual(first_probe, ["/usr/bin/pgrep", "-u", str(os.geteuid()),
                                       "--env", "WAYLAND_DISPLAY=wayland-1", "-x", "swaylock"])
        self.assertEqual(second_probe, first_probe)
        self.assertEqual(launch[0], "/usr/bin/systemd-run")
        self.assertIn("--user", launch)
        # swaylock runs behind the guard that checks the requester is still alive.
        self.assertEqual(launch[-3:], [str(os.getpid()), "/usr/bin/swaylock", "-f"])
        self.assertEqual(launch[-4], str(ROOT / "lib/swayshell/lock_exec.py"))
        self.assertNotIn("swayidle", [call.args[0] for call in executable.call_args_list])

    @patch("swayshell.wallpapers.run_command", side_effect=[False, True, False, True])
    @patch("swayshell.wallpapers.executable",
           side_effect=lambda name: f"/usr/bin/{name}" if name not in ("quickshell", "qs") else None)
    @patch.dict(os.environ, {"WAYLAND_DISPLAY": "wayland-1", "SWAYSOCK": "/run/user/1000/sway.sock"})
    def test_separate_lock_launches_use_distinct_units(self, _, run):
        bg.lock_session()
        bg.lock_session()
        units = [argument for call in run.call_args_list for argument in call.args[0]
                 if argument.startswith("--unit=swayshell-session-lock-")]
        self.assertEqual(len(set(units)), 2)

    @patch("swayshell.wallpapers.executable", side_effect=lambda name: f"/usr/bin/{name}")
    def test_wallpapers_adds_one_listener_and_tolerates_missing_block_for_lock_only(self, _):
        # The delay is the one decided in the code (10 minutes → timeout 600).
        line = self.expected_listener(10)
        self.assertIn(b" timeout 600 ", line)
        self.assertEqual(self.change("apply", "lock", "solid", "#112233"), "wallpaper.saved")
        updated = self.sway_config.read_bytes()
        self.assertIn(line + b"\n" + END, updated)
        self.assertEqual(preserved_wallpaper_lines(updated), [bg.IDLE_MARKER, line])
        self.assertEqual(updated.count(bg.IDLE_MARKER), 1)
        self.assertEqual(updated.count(line), 1)
        self.change("apply", "lock", "solid", "#223344")
        self.assertEqual(self.sway_config.read_bytes(), updated)
        self.assertEqual(self.sway_config.read_bytes().count(bg.IDLE_MARKER), 1)
        self.assertEqual(self.sway_config.read_bytes().count(line), 1)
        unmanaged = b"# unmanaged Sway configuration\n"
        self.sway_config.write_bytes(unmanaged)
        self.assertEqual(self.change("apply", "lock", "solid", "#334455"), "wallpaper.saved")
        self.assertEqual(self.sway_config.read_bytes(), unmanaged)
        with self.assertRaisesRegex(bg.WallpaperError, "sway_config_missing"):
            self.change("apply", "desktop", "solid", "#445566")
        self.sway_config.unlink()
        self.assertEqual(self.change("apply", "lock", "solid", "#445566"), "wallpaper.saved")
        self.assertFalse(self.sway_config.exists())

    @patch("swayshell.wallpapers.executable", side_effect=lambda name: f"/usr/bin/{name}")
    def test_listener_line_without_screen_off_keeps_lock_and_unlock_only(self, _):
        line = self.expected_listener(0)
        self.assertNotIn(b" timeout ", line)
        self.assertNotIn(b" resume ", line)
        self.assertIn(b" unlock ", line)
        for value in (0, "never"):
            with self.subTest(value=value):
                self.assertEqual(bg.listener_line(
                    "/usr/bin/swayidle", bg.lock_listener_command(),
                    screen_off=value, swaymsg="/usr/bin/swaymsg"), line)
        self.assertEqual(bg.listener_lines(self.original_sway, screen_off=0), [bg.IDLE_MARKER, line])
        self.write_screen_off(0)
        self.assertEqual(self.change("apply", "lock", "solid", "#112233"), "wallpaper.saved")
        self.assertEqual(preserved_wallpaper_lines(self.sway_config.read_bytes()), [bg.IDLE_MARKER, line])

    def test_listener_locks_the_session_before_suspend_hibernate_and_lid_close(self):
        # Issue #406: logind's PrepareForSleep reaches swayidle as `before-sleep`; with -w the
        # delay inhibitor is held until the lock command returns, so the machine sleeps locked.
        lock = bg.lock_listener_command()
        for minutes in (0, 10):
            with self.subTest(minutes=minutes):
                arguments = bg.listener_arguments(
                    "/usr/bin/swayidle", lock, screen_off=minutes, swaymsg="/usr/bin/swaymsg")
                self.assertEqual(arguments[1:6], ["-w", "lock", lock, "before-sleep", lock])
        self.assertEqual(bg.listener_arguments("/usr/bin/swayidle", lock),
                         ["/usr/bin/swayidle", "-w", "lock", lock, "before-sleep", lock])
        self.assertEqual(bg.listener_arguments("/usr/bin/swayidle", lock, before_sleep=False),
                         ["/usr/bin/swayidle", "-w", "lock", lock])

    @patch("swayshell.wallpapers.executable", side_effect=lambda name: f"/usr/bin/{name}")
    def test_refresh_listener_migrates_a_listener_without_before_sleep(self, _):
        # A line written by an earlier version has no `before-sleep`: it is not foreign, it is
        # rewritten and its running process is among those stopped.
        old_line = self.expected_listener(10, before_sleep=False)
        self.sway_config.write_bytes(self.original_sway.replace(END, old_line + b"\n" + END))
        result, stop, _live, variants = self.refresh("10")
        self.assertTrue(result)
        updated = self.sway_config.read_bytes()
        self.assertIn(self.expected_listener(10) + b"\n", updated)
        self.assertNotIn(old_line + b"\n", updated)
        lock = bg.lock_listener_command()
        self.assertIn(bg.listener_arguments("/usr/bin/swayidle", lock, screen_off=10,
                                            swaymsg="/usr/bin/swaymsg", before_sleep=False), variants)
        self.assertIn(bg.listener_arguments("/usr/bin/swayidle", lock, before_sleep=False), variants)
        stop.assert_called_once_with(variants)

    def old_listener_config(self, minutes):
        """A configuration whose managed block holds the listener of the previous version."""
        old_line = self.expected_listener(minutes, before_sleep=False)
        self.sway_config.write_bytes(self.original_sway.replace(END, bg.IDLE_MARKER + b"\n" + old_line + b"\n" + END))
        return old_line

    def apply_with_session(self, target, *, live=True):
        """Run `change` with the live tools mocked; returns (message, stop mock, apply_live mock)."""
        with patch("swayshell.wallpapers.executable", side_effect=lambda name: f"/usr/bin/{name}"), \
                patch("swayshell.wallpapers.stop_managed_listener", return_value=[]) as stop, \
                patch("swayshell.wallpapers.apply_live", return_value=live) as apply:
            message = self.change("apply", target, "solid", "#112233")
        return message, stop, apply

    def test_applying_a_wallpaper_migrates_and_relaunches_the_listener_of_the_previous_version(self):
        # Issue #406: `change` kept the old managed line, so an updated install slept unlocked
        # until the next login. The line is replaced, the running process stopped and a new one run.
        lock = bg.lock_listener_command()
        for target in ("lock", "desktop", "both"):
            for minutes in (0, 5, 10):
                with self.subTest(target=target, minutes=minutes):
                    old_line = self.old_listener_config(minutes)
                    message, stop, apply = self.apply_with_session(target)
                    self.assertEqual(message, "wallpaper.saved")
                    updated = self.sway_config.read_bytes()
                    self.assertEqual(updated.count(bg.IDLE_MARKER), 1)
                    self.assertEqual(updated.count(self.expected_listener(minutes) + b"\n"), 1)
                    self.assertNotIn(old_line + b"\n", updated)
                    variants = bg.managed_variants("/usr/bin/swayidle", lock, "/usr/bin/swaymsg")
                    stop.assert_called_once_with(variants)
                    new = bg.listener_arguments("/usr/bin/swayidle", lock, screen_off=minutes,
                                                swaymsg="/usr/bin/swaymsg")
                    self.assertIn(["exec", shlex.join(new)], [call.args[0] for call in apply.call_args_list])
                    # Already current: nothing is rewritten and nothing is relaunched.
                    message, stop, apply = self.apply_with_session(target)
                    self.assertEqual(self.sway_config.read_bytes().count(bg.IDLE_MARKER), 1)
                    stop.assert_not_called()
                    self.assertNotIn("exec", [call.args[0][0] for call in apply.call_args_list])

    def test_applying_a_wallpaper_migrates_the_first_listener_without_swaymsg_clauses(self):
        lock = bg.lock_listener_command()
        legacy = os.fsencode("exec " + shlex.join(bg.listener_arguments("/usr/bin/swayidle", lock, before_sleep=False)))
        self.sway_config.write_bytes(self.original_sway.replace(END, legacy + b"\n" + END))
        message, stop, _ = self.apply_with_session("lock")
        self.assertEqual(message, "wallpaper.saved")
        updated = self.sway_config.read_bytes()
        self.assertNotIn(legacy + b"\n", updated)
        self.assertIn(self.expected_listener(0) + b"\n", updated)
        stop.assert_called_once()

    def test_applying_a_wallpaper_leaves_a_user_listener_alone(self):
        lock = bg.lock_listener_command()
        old_line = self.expected_listener(10, before_sleep=False)
        mine = os.fsencode(f"exec /usr/bin/swayidle -w lock {shlex.quote(lock)} timeout 60 'my command'")
        cases = {
            "inside the block": self.original_sway.replace(END, old_line + b"\n" + mine + b"\n" + END),
            "outside the block": self.original_sway.replace(END, old_line + b"\n" + END) + mine + b"\n",
        }
        for name, content in cases.items():
            with self.subTest(case=name):
                self.sway_config.write_bytes(content)
                message, stop, apply = self.apply_with_session("lock")
                self.assertEqual(message, "wallpaper.saved")
                self.assertEqual(self.sway_config.read_bytes(), content)
                stop.assert_not_called()
                self.assertNotIn("exec", [call.args[0][0] for call in apply.call_args_list])

    def test_a_failed_relaunch_of_the_listener_is_reported_after_saving(self):
        for target in ("lock", "desktop"):
            with self.subTest(target=target):
                self.old_listener_config(10)
                message, _, _ = self.apply_with_session(target, live=False)
                self.assertEqual(message, "sway.listener_failed")
                self.assertIn(self.expected_listener(10) + b"\n", self.sway_config.read_bytes())

    @patch("swayshell.wallpapers.executable", side_effect=lambda name: f"/usr/bin/{name}")
    def test_without_a_session_the_listener_is_migrated_in_the_file_only(self, _):
        self.old_listener_config(10)
        with patch.dict(os.environ), patch("swayshell.wallpapers.stop_managed_listener") as stop, \
                patch("swayshell.wallpapers.apply_live") as apply:
            os.environ.pop("SWAYSOCK")
            self.assertEqual(self.change("apply", "lock", "solid", "#112233"), "wallpaper.saved")
        self.assertIn(self.expected_listener(10) + b"\n", self.sway_config.read_bytes())
        stop.assert_not_called()
        apply.assert_not_called()

    @patch("swayshell.wallpapers.executable", side_effect=lambda name: f"/usr/bin/{name}")
    def test_relaunch_listener_stops_only_managed_lines_then_runs_the_new_one_through_sway(self, _):
        lock = bg.lock_listener_command()
        new = bg.listener_arguments("/usr/bin/swayidle", lock, screen_off=10, swaymsg="/usr/bin/swaymsg")
        events = []
        with patch("swayshell.wallpapers.stop_managed_listener", side_effect=lambda v: events.append(("stop", v))), \
                patch("swayshell.wallpapers.apply_live", side_effect=lambda a: events.append(("live", a)) or True):
            bg.relaunch_listener(new)
        self.assertEqual(events, [("stop", bg.managed_variants("/usr/bin/swayidle", lock, "/usr/bin/swaymsg")),
                                  ("live", ["exec", shlex.join(new)])])
        with (patch("swayshell.wallpapers.stop_managed_listener"),
              patch("swayshell.wallpapers.apply_live", return_value=False),
              self.assertRaisesRegex(bg.WallpaperError, "listener_failed")):
            bg.relaunch_listener(new)

    @patch("swayshell.wallpapers.executable", side_effect=lambda name: f"/usr/bin/{name}")
    def test_the_installer_migrates_and_relaunches_the_listener_of_the_previous_version(self, _):
        # Issue #406: the installer kept the old managed line because `listener_lines` found a
        # swayidle line already there. Update and reinstall now replace it and relaunch the process.
        autostart = runpy.run_path(str(ROOT / "scripts/sway-autostart.py"))
        lock = bg.lock_listener_command()
        keybindings = self.xdg / "swayshell/keybindings.conf"
        keybindings.parent.mkdir(parents=True, exist_ok=True)
        path = self.base / "installed-config"
        path.write_bytes(b"set $mod Mod4\n")
        install = lambda: autostart["update"](path, uninstall=False, dry_run=False, keybindings=keybindings)  # noqa: E731
        install()
        current = self.expected_listener(10) + b"\n"
        self.assertIn(current, path.read_bytes())
        old_line = self.expected_listener(10, before_sleep=False)
        path.write_bytes(path.read_bytes().replace(self.expected_listener(10), old_line))
        with patch("swayshell.wallpapers.stop_managed_listener", return_value=[]) as stop, \
                patch("swayshell.wallpapers.apply_live", return_value=True) as apply:
            install()
            content = path.read_bytes()
            self.assertIn(current, content)
            self.assertNotIn(old_line + b"\n", content)
            self.assertEqual(content.count(bg.IDLE_MARKER), 1)
            stop.assert_called_once_with(bg.managed_variants("/usr/bin/swayidle", lock, "/usr/bin/swaymsg"))
            new = bg.listener_arguments("/usr/bin/swayidle", lock, screen_off=10, swaymsg="/usr/bin/swaymsg")
            apply.assert_called_once_with(["exec", shlex.join(new)])
            # Reinstalling the current version changes and relaunches nothing.
            install()
            self.assertEqual(path.read_bytes(), content)
            stop.assert_called_once()
            apply.assert_called_once()

    @patch("swayshell.wallpapers.executable", side_effect=lambda name: f"/usr/bin/{name}")
    def test_the_installer_respects_a_user_listener_and_reports_a_failed_relaunch(self, _):
        autostart = runpy.run_path(str(ROOT / "scripts/sway-autostart.py"))
        keybindings = self.xdg / "swayshell/keybindings.conf"
        keybindings.parent.mkdir(parents=True, exist_ok=True)
        path = self.base / "installed-config"
        path.write_bytes(b"set $mod Mod4\n")
        install = lambda: autostart["update"](path, uninstall=False, dry_run=False, keybindings=keybindings)  # noqa: E731
        install()
        old_line = self.expected_listener(10, before_sleep=False)
        mine = b"exec /usr/bin/swayidle -w lock 'my lock command'"
        with patch("swayshell.wallpapers.stop_managed_listener") as stop, \
                patch("swayshell.wallpapers.apply_live", return_value=False) as apply:
            # A user listener outside the block: the managed line is not replaced. The installer
            # always keeps the block last, so the user's line goes ahead of it.
            installed = path.read_bytes().replace(self.expected_listener(10), old_line)
            content = installed.replace(b"set $mod Mod4\n", b"set $mod Mod4\n" + mine + b"\n", 1)
            self.assertNotEqual(content, installed)
            path.write_bytes(content)
            install()
            self.assertEqual(path.read_bytes(), content)
            stop.assert_not_called()
            apply.assert_not_called()
            # A relaunch that fails still saves the file and says so.
            path.write_bytes(installed)
            errors = StringIO()
            with redirect_stderr(errors):
                install()
            self.assertIn(self.expected_listener(10) + b"\n", path.read_bytes())
            self.assertIn(autostart["t"]("sway.listener_failed"), errors.getvalue())

    @patch("swayshell.wallpapers.executable", side_effect=lambda name: f"/usr/bin/{name}")
    def test_listener_line_timeout_resume_and_unlock_follow_each_delay(self, _):
        for minutes in (1, 5, 10, 15, 30):
            with self.subTest(minutes=minutes):
                line = self.expected_listener(minutes)
                self.assertIn(f" timeout {minutes * 60} ".encode(), line)
                self.assertEqual(bg.listener_line(
                    "/usr/bin/swayidle", bg.lock_listener_command(),
                    screen_off=minutes, swaymsg="/usr/bin/swaymsg"), line)
                self.assertEqual(bg.listener_lines(self.original_sway, screen_off=minutes),
                                 [bg.IDLE_MARKER, line])
                self.write_screen_off(minutes)
                self.assertEqual(self.change("apply", "lock", "solid", "#112233"), "wallpaper.saved")
                self.assertEqual(preserved_wallpaper_lines(self.sway_config.read_bytes()),
                                 [bg.IDLE_MARKER, line])
                self.sway_config.write_bytes(self.original_sway)

    @patch("swayshell.wallpapers.executable", side_effect=lambda name: f"/usr/bin/{name}")
    def test_refresh_listener_applies_delay_changes_to_the_running_session(self, _):
        self.seed_listener(10)
        result, stop, live, variants = self.refresh("5")
        self.assertTrue(result)
        updated = self.sway_config.read_bytes()
        self.assertIn(self.expected_listener(5) + b"\n", updated)
        self.assertNotIn(b" timeout 600 ", updated)
        self.assertEqual(updated.count(bg.IDLE_MARKER), 1)
        self.assertEqual(updated.count(self.expected_listener(5)), 1)
        lock = bg.lock_listener_command()
        old = bg.listener_arguments("/usr/bin/swayidle", lock, screen_off=10, swaymsg="/usr/bin/swaymsg")
        new = bg.listener_arguments("/usr/bin/swayidle", lock, screen_off=5, swaymsg="/usr/bin/swaymsg")
        # The previous listener is among the exact command lines being stopped.
        self.assertIn(old, variants)
        stop.assert_called_once_with(variants)
        self.assertEqual([call.args[0] for call in live.call_args_list],
                         [["reload"], ["exec", shlex.join(new)]])

    @patch("swayshell.wallpapers.executable", side_effect=lambda name: f"/usr/bin/{name}")
    def test_refresh_listener_never_leaves_no_timeout_alive(self, _):
        for value in ("nunca", "never", "0", 0):
            with self.subTest(value=value):
                self.seed_listener(10)
                result, stop, live, variants = self.refresh(value)
                self.assertTrue(result)
                updated = self.sway_config.read_bytes()
                self.assertIn(self.expected_listener(0) + b"\n", updated)
                self.assertNotIn(b" timeout ", updated)
                stop.assert_called_once_with(variants)
                executed = [call.args[0] for call in live.call_args_list]
                self.assertEqual(executed[0], ["reload"])
                self.assertNotIn("timeout", shlex.split(executed[1][1]))

    @patch("swayshell.wallpapers.executable", side_effect=lambda name: f"/usr/bin/{name}")
    def test_refresh_listener_respects_a_foreign_lock_listener(self, _):
        foreign = b'exec swayidle -w lock "swaylock -f"\n'
        for seed in (b"", self.expected_listener(10) + b"\n"):
            config = self.original_sway.replace(END, seed + END) + foreign
            with self.subTest(managed=bool(seed)):
                self.sway_config.write_bytes(config)
                result, stop, live, _ = self.refresh("5")
                self.assertFalse(result)
                self.assertEqual(self.sway_config.read_bytes(), config)
                stop.assert_not_called()
                live.assert_not_called()

    @patch("swayshell.wallpapers.executable", side_effect=lambda name: f"/usr/bin/{name}")
    def test_refresh_listener_is_idempotent(self, _):
        self.seed_listener(10)
        self.assertTrue(self.refresh("5")[0])
        updated = self.sway_config.read_bytes()
        self.assertEqual(updated.count(bg.IDLE_MARKER), 1)
        self.assertEqual(updated.count(self.expected_listener(5)), 1)
        result, stop, live, _ = self.refresh("5")
        self.assertFalse(result)
        self.assertEqual(self.sway_config.read_bytes(), updated)
        stop.assert_not_called()
        live.assert_not_called()

    def test_refresh_listener_relaunches_a_listener_that_is_not_running_as_configured(self):
        self.seed_listener(5)
        saved = self.sway_config.read_bytes()
        for current, older in (((), ()), ((101,), (102,))):
            with self.subTest(current=current, older=older):
                result, stop, live, variants = self.refresh("5", current=current, older=older)
                self.assertTrue(result)
                stop.assert_called_once_with(variants)
                live.assert_called_once()
                self.assertEqual(live.call_args.args[0][0], "exec")
                self.assertEqual(self.sway_config.read_bytes(), saved)
        self.check_reload.assert_not_called()

    def test_refresh_listener_does_not_wait_forever_for_the_configuration_lock(self):
        self.seed_listener(5)
        with patch("swayshell.wallpapers.config_lock", wraps=config_lock) as lock:
            self.refresh("5")
        lock.assert_called_once_with(10)

    @patch("swayshell.wallpapers.apply_live", return_value=True)
    def test_restore_puts_both_files_back_when_sway_rejects_the_configuration(self, live):
        self.change("apply", "both", "solid", "#AABBCC")
        sway, lock = self.sway_config.read_bytes(), self.lock_config.read_bytes()
        live.reset_mock()
        for reason in ("sway.config_invalid", "sway.validate_unavailable", "sway.validate_timeout"):
            with self.subTest(reason=reason):
                # Rejected from the copy (nothing written) and only once in place (put back).
                for check in (lambda *_, reason=reason, **__: reason,
                              lambda _, *, reason=reason, **copy: "" if copy else reason):
                    self.check_reload.side_effect = check
                    with self.assertRaisesRegex(bg.WallpaperError, reason):
                        self.change("restore")
                    self.assertEqual(self.sway_config.read_bytes(), sway)
                    self.assertEqual(self.lock_config.read_bytes(), lock)
                    live.assert_not_called()

    @patch("swayshell.wallpapers.apply_live", return_value=True)
    def test_a_rejected_configuration_is_never_put_in_place(self, _):
        self.change("apply", "both", "solid", "#AABBCC")
        before = self.sway_config.stat().st_ino
        checked = []

        def reject(written, **_):
            checked.append(written)
            return "sway.config_invalid"

        self.check_reload.side_effect = reject
        with self.assertRaisesRegex(bg.WallpaperError, "^sway.config_invalid$"):
            self.change("restore")
        self.assertEqual(self.sway_config.stat().st_ino, before)
        self.assertEqual([path.name.startswith(".swayshell-check-") for path in checked], [True])
        self.assertFalse(checked[0].exists())

    @patch("swayshell.wallpapers.apply_live", return_value=True)
    def test_a_stop_while_checking_puts_the_previous_files_back(self, live):
        self.change("apply", "both", "solid", "#AABBCC")
        sway, lock = self.sway_config.read_bytes(), self.lock_config.read_bytes()
        live.reset_mock()

        def stop(_, **copy):
            if not copy:
                os.kill(os.getpid(), signal.SIGTERM)
            return ""

        self.check_reload.side_effect = stop
        handler = signal.getsignal(signal.SIGTERM)
        with self.assertRaisesRegex(bg.WallpaperError, "^sway.interrupted$"):
            self.change("restore")
        self.assertEqual(self.sway_config.read_bytes(), sway)
        self.assertEqual(self.lock_config.read_bytes(), lock)
        self.assertEqual(signal.getsignal(signal.SIGTERM), handler)
        live.assert_not_called()
        self.seed_listener(10)
        previous = self.sway_config.read_bytes()
        with self.assertRaisesRegex(bg.WallpaperError, "^sway.interrupted$"):
            self.refresh("5")
        self.assertEqual(self.sway_config.read_bytes(), previous)

    def test_refresh_listener_reloads_while_holding_the_lock(self):
        self.seed_listener(10)
        held = []

        def probe(_):
            try:
                with config_lock(0):
                    held.append(False)
            except ConfigBusy:
                held.append(True)
            return True

        with patch("swayshell.wallpapers.executable", side_effect=lambda name: f"/usr/bin/{name}"), \
                patch("swayshell.wallpapers.stop_managed_listener"), \
                patch("swayshell.wallpapers.apply_live", side_effect=probe), \
                patch.dict(os.environ, {"XDG_CONFIG_HOME": str(self.home / ".config"),
                                        "XDG_STATE_HOME": str(self.base / "state")}):
            self.assertTrue(bg.refresh_listener("5", home=self.home))
        self.assertEqual(held, [True, True])

    def test_refresh_listener_restores_the_file_when_sway_rejects_the_configuration(self):
        self.seed_listener(10)
        previous = self.sway_config.read_bytes()
        self.check_reload.return_value = "sway.config_invalid"
        with patch("swayshell.wallpapers.executable", side_effect=lambda name: f"/usr/bin/{name}"), \
                patch("swayshell.wallpapers.stop_managed_listener") as stop, \
                patch("swayshell.wallpapers.apply_live") as live, \
                patch.dict(os.environ, {"XDG_CONFIG_HOME": str(self.home / ".config")}), \
                self.assertRaisesRegex(bg.WallpaperError, "sway.config_invalid"):
            bg.refresh_listener("5", home=self.home)
        self.assertEqual(self.sway_config.read_bytes(), previous)
        stop.assert_not_called()
        live.assert_not_called()

    @patch("swayshell.wallpapers.apply_live", return_value=True)
    def test_restore_without_a_session_keeps_the_files_for_the_next_one(self, live):
        self.change("apply", "both", "solid", "#AABBCC")
        sway, lock = self.sway_config.read_bytes(), self.lock_config.read_bytes()
        self.check_reload.reset_mock()
        live.reset_mock()
        with patch.dict(os.environ, {"SWAYSOCK": ""}):
            self.assertEqual(self.change("restore"), "wallpaper.saved_offline")
        self.assertNotEqual(self.sway_config.read_bytes(), sway)
        self.assertNotEqual(self.lock_config.read_bytes(), lock)
        self.check_reload.assert_not_called()
        live.assert_not_called()

    def test_refresh_listener_without_a_session_saves_the_delay_for_the_next_one(self):
        self.seed_listener(10)
        self.check_reload.return_value = "sway.config_invalid"
        with patch.dict(os.environ, {"SWAYSOCK": ""}):
            result, stop, live, _ = self.refresh("5")
        self.assertFalse(result)
        self.assertEqual(self.sway_config.read_bytes().count(self.expected_listener(5)), 1)
        self.check_reload.assert_not_called()
        stop.assert_not_called()
        live.assert_not_called()

    @patch("swayshell.wallpapers.apply_live", return_value=True)
    def test_a_file_that_cannot_be_restored_does_not_leave_the_others_in_place(self, _):
        self.change("apply", "both", "solid", "#AABBCC")
        sway = self.sway_config.read_bytes()

        def reject(_, **copy):
            if copy:
                return ""  # the copy checked before anything is written
            self.lock_config.write_bytes(b"# edited meanwhile\n")
            return "sway.config_invalid"

        self.check_reload.side_effect = reject
        with self.assertRaisesRegex(bg.WallpaperError, "^sway.config_invalid_unrestored$"):
            self.change("restore")
        self.assertEqual(self.sway_config.read_bytes(), sway)
        self.assertEqual(self.lock_config.read_bytes(), b"# edited meanwhile\n")

    @patch("swayshell.wallpapers.apply_live", return_value=True)
    def test_a_failed_write_that_cannot_be_undone_says_so(self, live):
        commit = bg.ConfigEdit.commit

        def fail_on_lock(edit):
            if edit.path == self.lock_config:
                self.sway_config.write_bytes(b"# edited meanwhile\n")
                raise bg.WallpaperError("wallpaper.config_changed")
            commit(edit)

        with patch.object(bg.ConfigEdit, "commit", autospec=True, side_effect=fail_on_lock), \
                self.assertRaisesRegex(bg.WallpaperError, "^wallpaper.restore_failed$"):
            self.change("apply", "both", "solid", "#AABBCC")
        self.assertEqual(self.sway_config.read_bytes(), b"# edited meanwhile\n")
        live.assert_not_called()

    def test_refresh_listener_reports_what_sway_did_not_do(self):
        interface = (ROOT / "shell/core/ConfigurationWriterService.qml").read_text(encoding="utf-8")
        for failing, key in (("reload", "sway.reload_failed"), ("exec", "sway.listener_failed")):
            with self.subTest(failing=failing):
                self.seed_listener(10)
                with patch("swayshell.wallpapers.executable", side_effect=lambda name: f"/usr/bin/{name}"), \
                        patch("swayshell.wallpapers.stop_managed_listener"), \
                        patch("swayshell.wallpapers.apply_live",
                              side_effect=lambda arguments, failing=failing: arguments[0] != failing) as live, \
                        patch.dict(os.environ, {"XDG_CONFIG_HOME": str(self.home / ".config"),
                                                "XDG_STATE_HOME": str(self.base / "state")}), \
                        self.assertRaisesRegex(bg.WallpaperError, f"^{key}$"):
                    bg.refresh_listener("5", home=self.home)
                # The listener is started again even when the reload failed.
                self.assertEqual([call.args[0][0] for call in live.call_args_list], ["reload", "exec"])
                self.assertEqual(self.sway_config.read_bytes().count(self.expected_listener(5)), 1)
                # The settings interface only shows the warnings it lists.
                self.assertIn(f'"{key}"', interface)

    @patch("swayshell.wallpapers.apply_live", return_value=True)
    def test_a_sway_that_cannot_start_is_reported_without_holding_anything_back(self, live):
        self.check_reload.return_value = "sway.validate_start_failed"
        self.change("apply", "both", "solid", "#AABBCC")
        live.reset_mock()
        self.assertEqual(self.change("restore"), "sway.validate_start_failed")
        live.assert_called_once_with(["reload"])
        self.seed_listener(10)
        errors = StringIO()
        with redirect_stderr(errors):
            result, _, live, _ = self.refresh("5")
        self.assertTrue(result)
        self.assertEqual(errors.getvalue(), bg.t("sway.validate_start_failed") + "\n")

    def test_a_stop_during_the_reload_of_a_restore_waits_for_it_to_end(self):
        delivered, during = [], []
        self.addCleanup(signal.signal, signal.SIGTERM,
                        signal.signal(signal.SIGTERM, lambda number, _frame: delivered.append(number)))

        def reload(_):
            os.kill(os.getpid(), signal.SIGTERM)
            during.append(list(delivered))
            return True

        with patch("swayshell.wallpapers.apply_live", return_value=True):
            self.change("apply", "both", "solid", "#AABBCC")
        with patch("swayshell.wallpapers.apply_live", side_effect=reload) as live:
            self.assertEqual(self.change("restore"), "wallpaper.restored")
        live.assert_called_once_with(["reload"])
        self.assertEqual(during, [[]])
        self.assertEqual(delivered, [signal.SIGTERM])

    def test_managed_listener_pids_match_exact_command_lines_only(self):
        lock = bg.lock_listener_command()
        managed = bg.listener_arguments("/usr/bin/swayidle", lock, screen_off=10, swaymsg="/usr/bin/swaymsg")
        legacy = ["/usr/bin/swayidle", "-w", "lock", lock]
        foreign = ["/usr/bin/swayidle", "-w", "lock", "swaylock -f"]
        variants = bg.managed_variants("/usr/bin/swayidle", lock, "/usr/bin/swaymsg")
        with TemporaryDirectory() as directory:
            proc = Path(directory)
            self.write_process(proc, 101, managed)
            self.write_process(proc, 106, bg.listener_arguments(
                "/usr/bin/swayidle", lock, screen_off=5, swaymsg="/usr/bin/swaymsg"))
            self.write_process(proc, 102, legacy)
            self.write_process(proc, 103, ["sleep", "infinity"])
            self.write_process(proc, 107, foreign)
            self.write_process(proc, 108, ["swayidle", "-w", "lock", lock])
            self.write_process(proc, 104, managed, uid=os.geteuid() + 1)
            (proc / "105").mkdir()
            (proc / "self").mkdir()
            self.assertEqual(bg.managed_listener_pids([managed], proc=proc), [101])
            # The legacy `exec swayidle -w lock <cmd>` line is migrated like the current ones.
            self.assertEqual(bg.managed_listener_pids([legacy], proc=proc), [102])
            matched = bg.managed_listener_pids(variants, proc=proc)
            self.assertEqual(matched, [101, 102, 106])
            # A lock handler of the user with its own command line stays foreign.
            self.assertFalse({103, 107, 108} & set(matched))

    def test_stop_managed_listener_kills_only_matched_pids_by_pid(self):
        lock = bg.lock_listener_command()
        managed = bg.listener_arguments("/usr/bin/swayidle", lock, screen_off=10, swaymsg="/usr/bin/swaymsg")
        with TemporaryDirectory() as directory:
            proc = Path(directory)
            self.write_process(proc, 101, managed)
            self.write_process(proc, 102, ["/usr/bin/swayidle", "-w", "lock", lock])
            killed = []

            def kill(pid, signal_number):
                killed.append((pid, signal_number))
                (proc / str(pid) / "cmdline").unlink()

            with patch("swayshell.wallpapers.os.kill", side_effect=kill):
                stopped = bg.stop_managed_listener([managed], proc=proc)
            self.assertEqual(stopped, [101])
            self.assertEqual(killed, [(101, signal.SIGTERM)])

    def test_stop_managed_listener_never_signals_a_pid_that_changed_hands(self):
        lock = bg.lock_listener_command()
        managed = bg.listener_arguments("/usr/bin/swayidle", lock, screen_off=10, swaymsg="/usr/bin/swaymsg")
        other = b"sleep\0infinity\0"
        with TemporaryDirectory() as directory:
            proc = Path(directory)
            self.write_process(proc, 101, managed)
            cmdline = proc / "101/cmdline"
            original = cmdline.read_bytes()
            killed, sleeps = [], []

            def kill(pid, signal_number):
                killed.append((pid, signal_number))

            # Reused between the listing and the first signal: none is sent.
            cmdline.write_bytes(other)
            with patch("swayshell.wallpapers.managed_listener_pids", return_value=[101]), \
                    patch("swayshell.wallpapers.os.kill", side_effect=kill):
                self.assertEqual(bg.stop_managed_listener([managed], proc=proc), [])
            self.assertEqual(killed, [])

            # Reused right after SIGTERM, and during the last wait: never SIGKILL.
            for changes_at in (0, 20):
                with self.subTest(changes_at=changes_at):
                    cmdline.write_bytes(original)
                    killed.clear()
                    sleeps.clear()

                    def sleep(_, changes_at=changes_at):
                        sleeps.append(None)
                        if len(sleeps) == changes_at:
                            cmdline.write_bytes(other)

                    def term(pid, signal_number, changes_at=changes_at):
                        kill(pid, signal_number)
                        if not changes_at:
                            cmdline.write_bytes(other)

                    with patch("swayshell.wallpapers.os.kill", side_effect=term), \
                            patch("swayshell.wallpapers.time.sleep", side_effect=sleep):
                        bg.stop_managed_listener([managed], proc=proc)
                    self.assertEqual(killed, [(101, signal.SIGTERM)])

            # A listener that ignores SIGTERM is still killed.
            cmdline.write_bytes(original)
            killed.clear()
            with patch("swayshell.wallpapers.os.kill", side_effect=kill), \
                    patch("swayshell.wallpapers.time.sleep"):
                bg.stop_managed_listener([managed], proc=proc)
            self.assertEqual(killed, [(101, signal.SIGTERM), (101, signal.SIGKILL)])

    def test_the_command_line_of_a_process_keeps_its_empty_arguments(self):
        managed = bg.listener_arguments(
            "/usr/bin/swayidle", bg.lock_listener_command(), screen_off=10, swaymsg="/usr/bin/swaymsg")
        with TemporaryDirectory() as directory:
            proc = Path(directory)
            self.write_process(proc, 101, ["a", "", "b", ""])
            self.write_process(proc, 102, [*managed, ""])
            self.assertEqual(bg.process_command(101, proc=proc), ["a", "", "b", ""])
            self.assertEqual(bg.managed_listener_pids([managed], proc=proc), [])

    def test_a_dangling_sway_config_does_not_hide_the_one_sway_loads(self):
        legacy = self.home / ".sway/config"
        legacy.parent.mkdir()
        legacy.symlink_to(self.base / "gone")
        with patch.dict(os.environ, {"XDG_CONFIG_HOME": "relative"}):
            self.assertEqual(bg.sway_config_path(self.home), self.home / ".config/sway/config")
        self.assertEqual(bg.sway_config_path(self.home), self.xdg / "sway/config")
        with self.assertRaisesRegex(bg.WallpaperError, "^wallpaper.invalid_config$"):
            # An existing link whose target cannot be resolved.
            loop = self.base / "loop"
            loop.symlink_to(loop)
            bg.ConfigEdit.prepare(loop, lambda original: original)

    def test_the_menu_reads_the_sway_config_behind_a_dangling_link(self):
        legacy = self.home / ".sway/config"
        legacy.parent.mkdir()
        legacy.symlink_to(self.base / "gone")
        with patch.object(Path, "home", return_value=self.home), \
                patch.dict(os.environ, {"XDG_CONFIG_HOME": str(self.home / ".config")}), \
                patch.object(wallpaper_cli, "current_wallpapers", return_value={}) as current:
            wallpaper_cli.execute("current", [])
        self.assertEqual(current.call_args.args[0], self.sway_config)

    @patch("swayshell.wallpapers.run_command", return_value=True)
    @patch("swayshell.wallpapers.executable", side_effect=lambda name: f"/usr/bin/{name}")
    def test_turn_screen_off_arms_a_one_shot_listener_on_the_session(self, _, run):
        with patch.dict(os.environ, {"WAYLAND_DISPLAY": "wayland-1", "SWAYSOCK": "/run/sway.1000.sock"}):
            self.assertIsNone(bg.turn_screen_off())
        command = run.call_args.args[0]
        self.assertEqual(command[0], "/usr/bin/systemd-run")
        self.assertIn("--user", command)
        self.assertIn("--setenv=WAYLAND_DISPLAY=wayland-1", command)
        self.assertTrue(any(argument.startswith("--unit=swayshell-screen-off-") for argument in command))
        self.assertEqual(command[command.index("--") + 1:],
                         bg.screen_off_listener_arguments("/usr/bin/swayidle", "/usr/bin/swaymsg"))

    @patch("swayshell.wallpapers.run_command", return_value=False)
    @patch("swayshell.wallpapers.executable", side_effect=lambda name: f"/usr/bin/{name}")
    def test_turn_screen_off_needs_the_session_tools_and_reports_a_failed_launch(self, _, run):
        with (patch.dict(os.environ, {"WAYLAND_DISPLAY": "wayland-1", "SWAYSOCK": "sway.sock"}),
              self.assertRaisesRegex(bg.WallpaperError, "screen_off_failed")):
            bg.turn_screen_off()
        run.assert_called_once()
        # A missing session variable is not a missing tool: each message names what is absent.
        for environment, key in (({"WAYLAND_DISPLAY": "", "SWAYSOCK": "sway.sock"}, "session_no_wayland_display"),
                                 ({"WAYLAND_DISPLAY": "wayland-1", "SWAYSOCK": ""}, "session_no_sway_socket"),
                                 ({"WAYLAND_DISPLAY": "", "SWAYSOCK": ""}, "session_none")):
            with self.subTest(environment=environment), patch.dict(os.environ, environment), \
                    self.assertRaises(bg.WallpaperError) as caught:
                bg.turn_screen_off()
            self.assertEqual(str(caught.exception), "wallpaper." + key)
        for environment in ({"WAYLAND_DISPLAY": "wayland-1", "SWAYSOCK": "sway.sock"},
                            {"WAYLAND_DISPLAY": "", "SWAYSOCK": ""}):
            with self.subTest(tools_missing=environment), patch.dict(os.environ, environment), \
                    patch("swayshell.wallpapers.executable", return_value=None), \
                    self.assertRaises(bg.WallpaperError) as caught:
                bg.turn_screen_off()
            self.assertEqual(str(caught.exception), "wallpaper.screen_off_tools_missing")
        for missing in ("swayidle", "swaymsg"):
            with self.subTest(missing=missing), \
                    patch.dict(os.environ, {"WAYLAND_DISPLAY": "wayland-1", "SWAYSOCK": "sway.sock"}), \
                    patch("swayshell.wallpapers.executable",
                          side_effect=lambda name, *, missing=missing: None if name == missing else f"/usr/bin/{name}"), \
                    self.assertRaises(bg.WallpaperError) as caught:
                bg.turn_screen_off()
            self.assertEqual(str(caught.exception), "wallpaper.screen_off_tools_missing")

    def test_missing_session_error_names_exactly_the_variable_that_is_absent(self):
        both = {"WAYLAND_DISPLAY": "wayland-1", "SWAYSOCK": "/run/sway.1000.sock"}
        cases = (
            (both, ""),
            ({"SWAYSOCK": both["SWAYSOCK"]}, "wallpaper.session_no_wayland_display"),
            ({"WAYLAND_DISPLAY": both["WAYLAND_DISPLAY"]}, "wallpaper.session_no_sway_socket"),
            ({}, "wallpaper.session_none"),
            # An empty variable is as good as an unset one.
            ({"WAYLAND_DISPLAY": "", "SWAYSOCK": both["SWAYSOCK"]}, "wallpaper.session_no_wayland_display"),
            ({"WAYLAND_DISPLAY": both["WAYLAND_DISPLAY"], "SWAYSOCK": ""}, "wallpaper.session_no_sway_socket"),
            ({"WAYLAND_DISPLAY": "", "SWAYSOCK": ""}, "wallpaper.session_none"),
        )
        for environment, expected in cases:
            with self.subTest(environment=environment), patch.dict(os.environ, environment, clear=True):
                self.assertEqual(bg.missing_session_error(), expected)
        # Every key it can return is a real catalog entry, in both languages.
        from swayshell.i18n import t, using_language
        for language in ("es", "en"):
            with using_language(language):
                keys = {key for _, key in cases if key}
                self.assertEqual(len(keys), 3)
                self.assertEqual(len({t(key) for key in keys}), 3)
                for key in keys:
                    self.assertNotEqual(t(key), key)

    def test_swaylock_dependencies_checks_tools_then_the_session_then_systemd_run(self):
        session = {"WAYLAND_DISPLAY": "wayland-1", "SWAYSOCK": "/run/sway.1000.sock"}

        def only(*present):
            return lambda name: f"/usr/bin/{name}" if name in present else None

        everything = ("swaylock", "pgrep", "systemd-run")
        cases = (
            (session, everything, ""),
            (session, ("swaylock", "pgrep"), "wallpaper.lock_session_missing"),
            # A missing locker or pgrep wins over a missing session, which wins over a missing systemd-run.
            (session, ("pgrep", "systemd-run"), "wallpaper.lock_tools_missing"),
            (session, ("swaylock", "systemd-run"), "wallpaper.lock_tools_missing"),
            ({}, ("swaylock", "pgrep"), "wallpaper.session_none"),
            ({}, (), "wallpaper.lock_tools_missing"),
            ({"SWAYSOCK": session["SWAYSOCK"]}, everything, "wallpaper.session_no_wayland_display"),
            ({"WAYLAND_DISPLAY": session["WAYLAND_DISPLAY"]}, ("swaylock", "pgrep"),
             "wallpaper.session_no_sway_socket"),
            ({"WAYLAND_DISPLAY": "", "SWAYSOCK": ""}, everything, "wallpaper.session_none"),
        )
        for environment, present, expected in cases:
            with self.subTest(environment=environment, present=present), \
                    patch.dict(os.environ, environment, clear=True), \
                    patch("swayshell.wallpapers.executable", side_effect=only(*present)):
                self.assertEqual(bg.swaylock_dependencies(), expected)

    @patch("swayshell.wallpapers.executable", side_effect=lambda name: f"/usr/bin/{name}")
    def test_screen_off_listener_arguments_turn_the_display_off_and_wake_it_back(self, _):
        arguments = bg.screen_off_listener_arguments("/usr/bin/swayidle", "/usr/bin/swaymsg")
        self.assertEqual(arguments[0], "/usr/bin/swayidle")
        self.assertEqual(arguments[1:3], ["-w", "timeout"])
        # The one-shot fires right away instead of waiting for the configured delay.
        self.assertLessEqual(int(arguments[3]), 5)
        self.assertEqual(arguments[4], '/usr/bin/swaymsg "output * power off"')
        self.assertEqual(arguments[5], "resume")
        # The wake clause powers the display on and quits its own listener.
        self.assertEqual(arguments[6], '/usr/bin/swaymsg "output * power on"; kill "$PPID"')

    @patch("swayshell.wallpapers.executable", side_effect=lambda name: f"/usr/bin/{name}")
    def test_screen_off_listener_arguments_reject_unsafe_executables(self, _):
        for idle, swaymsg in (("/usr/bin/sway;msg", "/usr/bin/swaymsg"),
                              ("/usr/bin/swayidle", '/usr/bin/sway"msg'),
                              ("/usr/bin/sway\nidle", "/usr/bin/swaymsg"),
                              ("/usr/bin/swayidle", "/usr/bin/say $HI")):
            with self.subTest(idle=idle, swaymsg=swaymsg), self.assertRaises(bg.WallpaperError):
                bg.screen_off_listener_arguments(idle, swaymsg)

    @patch("swayshell.wallpapers.executable", side_effect=lambda name: f"/usr/bin/{name}")
    def test_existing_listener_is_preserved(self, _):
        for listener in (b'exec swayidle -w lock "swaylock -f"\n',
                         b'exec_always /usr/bin/swayidle -w \\\n    lock "swaylock -f"\n',
                         b'exec swayidle -w lock\n',
                         b'exec swayidle -w "lock" "swaylock -f"\n',
                         b"exec swayidle -w 'lock'\n"):
            config = self.original_sway.replace(END, listener + END)
            self.assertEqual(bg.sway_content(config, ensure_listener=True), config)
            self.assertEqual(preserved_wallpaper_lines(config), listener.splitlines())
        for other_event in (b"unlock", b'"lockdown"', b"lock-screen"):
            config = b"exec swayidle -w " + other_event + b"\n" + self.original_sway
            self.assertIn(bg.IDLE_MARKER, bg.sway_content(config, ensure_listener=True))

    @patch("swayshell.wallpapers.run_command", return_value=True)
    @patch("swayshell.wallpapers.executable", return_value="/usr/bin/swaymsg")
    def test_live_ipc_receives_a_list_with_the_quoted_path(self, _, run):
        path = self.library / "-a wallpaper.png"
        self.assertTrue(bg.apply_live(bg.desktop_arguments("tile", bg.COLOR, path)))
        run.assert_called_once_with(["/usr/bin/swaymsg", "--", "output", "*", "bg", f'"{path}"', "tile"])

    @patch("swayshell.wallpapers.apply_live")
    def test_both_rolls_back_sway_if_the_lock_config_cannot_be_replaced(self, live):
        original_write = bg.write_file

        def fail_lock_write(path, *args, **kwargs):
            if path == self.lock_config:
                raise PermissionError("read-only swaylock config")
            return original_write(path, *args, **kwargs)

        with (patch("swayshell.wallpapers.write_file", side_effect=fail_lock_write),
              self.assertRaises(PermissionError)):
            self.change("apply", "both", "solid", "#AABBCC")
        live.assert_not_called()
        self.assertEqual(self.sway_config.read_bytes(), self.original_sway)
        self.assertEqual(self.lock_config.read_bytes(), self.original_lock)

    def test_lock_config_permissions_are_preserved_or_restricted(self):
        for original, expected in ((0o644, 0o644), (0o600, 0o600), (0o640, 0o640), (0o777, 0o644)):
            with self.subTest(original=original):
                self.lock_config.chmod(original)
                self.change("apply", "lock", "solid", "#445566")
                self.assertEqual(self.lock_config.stat().st_mode & 0o777, expected)
        self.lock_config.unlink()
        self.change("apply", "lock", "solid", "#445566")
        self.assertEqual(self.lock_config.stat().st_mode & 0o777, 0o600)

    def test_lock_config_symlink_is_rejected_without_editing_link_or_target(self):
        target = self.home / "personal-lock-config"
        target.write_bytes(self.original_lock)
        self.lock_config.unlink()
        for destination in (target, self.home / "absent-lock-config"):
            with self.subTest(destination=destination):
                self.lock_config.symlink_to(destination)
                with self.assertRaisesRegex(bg.WallpaperError, "lock_config_symlink"):
                    self.change("apply", "lock", "solid", "#445566")
                self.assertEqual(self.lock_config.readlink(), destination)
                self.assertEqual(target.read_bytes(), self.original_lock)
                self.assertEqual(list(self.lock_config.parent.iterdir()), [self.lock_config])
                self.lock_config.unlink()

    def test_config_edit_detects_changed_mtime_size_inode_mode_or_new_file(self):
        for changed in ("mtime", "size", "inode", "mode", "new"):
            with self.subTest(changed=changed):
                if changed == "new":
                    self.lock_config.unlink()
                else:
                    self.lock_config.write_bytes(self.original_lock)
                edit = bg.ConfigEdit.prepare(self.lock_config, lambda _: b"replacement", private=True)
                if changed == "new":
                    self.lock_config.write_bytes(b"added by user")
                else:
                    metadata = self.lock_config.stat()
                    if changed == "mtime":
                        os.utime(self.lock_config, ns=(metadata.st_atime_ns, metadata.st_mtime_ns + 1_000_000))
                    elif changed == "size":
                        self.lock_config.write_bytes(b"edited by user")
                        os.utime(self.lock_config, ns=(metadata.st_atime_ns, metadata.st_mtime_ns))
                    elif changed == "mode":
                        self.lock_config.chmod(0o600)
                    else:
                        replacement = self.lock_config.with_name("replacement")
                        replacement.write_bytes(b"x" * metadata.st_size)
                        os.utime(replacement, ns=(metadata.st_atime_ns, metadata.st_mtime_ns))
                        replacement.replace(self.lock_config)
                user_config = self.lock_config.read_bytes()
                with self.assertRaisesRegex(bg.WallpaperError, "config_changed"):
                    edit.commit()
                self.assertEqual(self.lock_config.read_bytes(), user_config)
                self.assertEqual(list(self.lock_config.parent.iterdir()), [self.lock_config])

    @patch("swayshell.wallpapers.apply_live")
    def test_concurrent_lock_config_change_during_backup_rolls_back_sway(self, live):
        original_write = bg.write_file
        user_config = b"color=aabbcc\n# external edit\n"

        def write_then_edit(path, *args, **kwargs):
            result = original_write(path, *args, **kwargs)
            if path == self.lock_config.with_name("config.swayshell-wallpaper.bak"):
                self.lock_config.write_bytes(user_config)
            return result

        with (patch("swayshell.wallpapers.write_file", side_effect=write_then_edit),
              self.assertRaisesRegex(bg.WallpaperError, "config_changed")):
            self.change("apply", "both", "solid", "#445566")
        self.assertEqual(self.lock_config.read_bytes(), user_config)
        self.assertEqual(self.sway_config.read_bytes(), self.original_sway)
        live.assert_not_called()

    @patch("swayshell.wallpapers.executable", return_value=None)
    def test_missing_locker_disables_lock_without_editing(self, _):
        self.assertEqual(bg.lock_dependencies(), "wallpaper.lock_tools_missing")
        with self.assertRaisesRegex(bg.WallpaperError, "lock_tools_missing"):
            bg.lock_session()
        self.assertEqual(self.sway_config.read_bytes(), self.original_sway)

    def test_catalog_exposes_file_urls_and_deduplicates_links(self):
        pictures = self.home / "Pictures"
        imagenes = self.home / "Imágenes"
        pictures.mkdir(parents=True)
        imagenes.mkdir(parents=True)
        photo = pictures / "my photo #1.png"
        photo.write_bytes(png())
        (imagenes / "alias.png").symlink_to(photo)
        outside = self.base / "outside.png"
        outside.write_bytes(png())
        (pictures / "escaped.png").symlink_to(outside)

        items = bg.catalog(self.home, self.assets, self.library)
        names = [item["name"] for item in items]
        self.assertIn("my photo #1.png", names)
        self.assertNotIn("alias.png", names)
        self.assertNotIn("escaped.png", names)
        entry = next(item for item in items if item["name"] == "my photo #1.png")
        self.assertEqual(entry["path"], str(photo.resolve()))
        self.assertEqual(entry["url"], photo.resolve().as_uri())
        self.assertIn("%20", entry["url"])
        self.assertIn("%23", entry["url"])

    @patch("swayshell.wallpapers.apply_live", return_value=True)
    def test_current_wallpapers_reads_desktop_and_lock_image_and_solid_color(self, _):
        initial = bg.current_wallpapers(self.sway_config, self.lock_config, home=self.home)
        self.assertEqual(initial["desktop"], {"mode": "solid", "path": "", "url": "", "color": "#181825"})
        self.assertEqual(initial["lock"], {
            "mode": "tile", "path": "/custom/original.png", "url": "", "color": "#abcdef",
        })

        image = self.image("lake view.png")
        self.assertEqual(self.change("apply", "both", "fit", str(image)), "wallpaper.saved")
        copied, = list(self.library.iterdir())
        after_image = bg.current_wallpapers(self.sway_config, self.lock_config, home=self.home)
        self.assertEqual(after_image["desktop"], {
            "mode": "fit", "path": str(copied.resolve()), "url": copied.resolve().as_uri(), "color": "",
        })
        self.assertEqual(after_image["lock"], {
            "mode": "fit", "path": str(copied.resolve()), "url": copied.resolve().as_uri(), "color": "#181825",
        })

        self.assertEqual(self.change("apply", "both", "solid", "#AABBCC"), "wallpaper.saved")
        after_color = bg.current_wallpapers(self.sway_config, self.lock_config, home=self.home)
        self.assertEqual(after_color["desktop"], {"mode": "solid", "path": "", "url": "", "color": "#AABBCC"})
        self.assertEqual(after_color["lock"], {"mode": "solid", "path": "", "url": "", "color": "#AABBCC"})

        self.assertEqual(self.change("restore"), "wallpaper.restored")
        restored = bg.current_wallpapers(self.sway_config, self.lock_config, home=self.home)
        self.assertEqual(restored, initial)

    def test_current_wallpapers_handles_output_blocks_symlinks_and_missing_configs(self):
        pictures = self.home / "Pictures"
        pictures.mkdir(parents=True)
        photo = pictures / "view.png"
        photo.write_bytes(png())
        self.sway_config.write_bytes(b"output * {\n    bg ~/Pictures/view.png center #112233\n}\n")
        current = bg.current_wallpapers(self.sway_config, self.lock_config, home=self.home)
        self.assertEqual(current["desktop"], {
            "mode": "center", "path": str(photo.resolve()), "url": photo.resolve().as_uri(), "color": "#112233",
        })

        app_link = self.home / "app-link"
        app_link.symlink_to(self.assets, target_is_directory=True)
        linked_default = app_link / "swayshell-maple-1.png"
        self.sway_config.write_bytes(os.fsencode(f'output * bg "{linked_default}" fill\n'))
        canonical = (self.assets / "swayshell-maple-1.png").resolve()
        self.assertEqual(bg.desktop_current(self.sway_config, self.home)["path"], str(canonical))

        self.sway_config.unlink()
        self.lock_config.unlink()
        empty = {"mode": "", "path": "", "url": "", "color": ""}
        self.assertEqual(bg.current_wallpapers(self.sway_config, self.lock_config, home=self.home),
                         {"desktop": empty, "lock": empty})

        target = self.home / "lock-target"
        target.write_bytes(b"color=223344\n")
        self.lock_config.symlink_to(target)
        self.assertEqual(bg.lock_current(self.lock_config, self.home), empty)

    def test_current_wallpaper_does_not_publish_a_url_for_an_invalid_image(self):
        invalid = self.image("invalid.png")
        invalid.write_bytes(b"not a valid image")
        self.sway_config.write_bytes(os.fsencode(f'output * bg "{invalid}" fill\n'))
        self.lock_config.write_bytes(os.fsencode(f"image={invalid}\n"))
        current = bg.current_wallpapers(self.sway_config, self.lock_config, home=self.home)
        for target in ("desktop", "lock"):
            self.assertEqual(current[target]["path"], str(invalid))
            self.assertEqual(current[target]["url"], "")

    def test_lock_current_allows_symlinked_parent_but_rejects_symlinked_file(self):
        real_dir = self.home / "dotfiles/swaylock"
        real_dir.mkdir(parents=True)
        real_config = real_dir / "config"
        real_config.write_bytes(b"scaling=solid_color\ncolor=334455\n")

        linked_parent = self.home / ".config/swaylock-link"
        linked_parent.symlink_to(real_dir, target_is_directory=True)
        self.assertEqual(
            bg.lock_current(linked_parent / "config", self.home),
            {"mode": "solid", "path": "", "url": "", "color": "#334455"},
        )

        other = self.home / "other-lock-config"
        other.write_bytes(b"scaling=solid_color\ncolor=667788\n")
        real_config.unlink()
        real_config.symlink_to(other)
        empty = {"mode": "", "path": "", "url": "", "color": ""}
        self.assertEqual(bg.lock_current(linked_parent / "config", self.home), empty)

    @patch("swayshell.wallpapers.apply_live", return_value=True)
    def test_cli_catalog_apply_and_restore_include_current_state(self, _):
        env = {
            "XDG_CONFIG_HOME": str(self.home / ".config"),
            "XDG_DATA_HOME": str(self.home / ".local/share"),
            "XDG_STATE_HOME": str(self.home / ".local/state"),
        }
        with patch.dict(os.environ, env), patch.object(Path, "home", return_value=self.home):
            listed = wallpaper_cli.execute("catalog", [])
            self.assertIn("images", listed)
            self.assertTrue(all("url" in item for item in listed["images"]))
            self.assertEqual(listed["current"]["desktop"]["color"], "#181825")

            applied = wallpaper_cli.execute("apply", ["both", "solid", "#224466"])
            self.assertEqual(applied["message"], "wallpaper.saved")
            self.assertEqual(applied["current"]["desktop"], {"mode": "solid", "path": "", "url": "", "color": "#224466"})
            self.assertEqual(applied["current"]["lock"], {"mode": "solid", "path": "", "url": "", "color": "#224466"})

            restored = wallpaper_cli.execute("restore", ["both", "solid", ""])
            self.assertEqual(restored["message"], "wallpaper.restored")
            self.assertEqual(restored["current"]["desktop"]["color"], "#181825")
