import os
from pathlib import Path
import stat
import sys
import tempfile
import unittest
from unittest.mock import patch


sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "shell/modules/startmenu"))
import exe_thumbnail


class ExeThumbnailTests(unittest.TestCase):
    def setUp(self):
        self.addCleanup(os.umask, os.umask(0o077))
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, {"XDG_DATA_HOME": str(self.root / "user data")}))
        self.enterContext(patch.object(exe_thumbnail, "resource", autospec=True))

    def test_registration_is_user_scoped_and_removal_leaves_other_thumbnailers(self):
        exe_thumbnail.setup(True)
        folder = self.root / "user data/thumbnailers"
        settings = folder / exe_thumbnail.REGISTRATION
        other = folder / "other.thumbnailer"
        other.write_text("other")
        self.assertTrue(exe_thumbnail.registered())
        self.assertEqual(stat.S_IMODE(settings.stat().st_mode), 0o600)
        self.assertIn("%i %o", settings.read_text())
        self.assertIn("application/vnd.microsoft.portable-executable", settings.read_text())
        exe_thumbnail.setup(False)
        self.assertFalse(settings.exists())
        self.assertEqual(other.read_text(), "other")

    def test_registration_never_follows_links(self):
        other = self.root / "other"
        other.write_text("other")
        folder = exe_thumbnail.registration_directory()
        folder.mkdir(parents=True)
        (folder / exe_thumbnail.REGISTRATION).symlink_to(other)
        with self.assertRaises(OSError):
            exe_thumbnail.setup(True)
        with self.assertRaises(OSError):
            exe_thumbnail.setup(False)
        self.assertEqual(other.read_text(), "other")

    def test_output_rejects_symlinks_hardlinks_nonempty_files_and_other_directories(self):
        from_cache = self.root / "cache"
        from_cache.mkdir()
        original = from_cache / "existing.png"
        original.write_bytes(b"existing")
        original.chmod(0o600)
        empty = from_cache / "empty.png"
        empty.touch(mode=0o600)
        linked = from_cache / "linked.png"
        linked.symlink_to(empty)
        os.link(empty, from_cache / "hardlink.png")
        for path in (original, linked, empty):
            with self.subTest(path=path):
                with self.assertRaises((OSError, ValueError)):
                    exe_thumbnail.write_output(path, b"image", from_cache)
        with self.assertRaises(ValueError):
            exe_thumbnail.write_output(Path("/var/thumbnail.png"), b"image", from_cache)
        self.assertEqual(original.read_bytes(), b"existing")
        self.assertEqual(empty.read_bytes(), b"")

    def test_thumbnail_uses_fixed_argv_bounded_process_and_private_cache(self):
        cache = self.root / "cache"
        self.enterContext(patch.dict(os.environ, {"XDG_CACHE_HOME": str(cache)}))
        cache.mkdir(mode=0o700)
        scratch = self.root / "tmp"
        scratch.mkdir(mode=0o700)
        self.enterContext(patch.object(exe_thumbnail.tempfile, "tempdir", str(scratch)))
        file = self.root / "a; program.exe"
        file.write_bytes(b"MZ")
        destination = cache / "thumbnail.png"
        png = exe_thumbnail.PNG + b"\x00\x00\x00\x0dIHDR" + b"\x00\x00\x00\x01" * 2 + b"\x00" * 9

        def render(command, *, stdout, **options):
            self.assertEqual(command[0], exe_thumbnail.BWRAP)
            self.assertIn("--unshare-all", command)
            self.assertIn("--remount-ro", command)
            self.assertNotIn(str(file), command)
            self.assertLessEqual(options["timeout"], 8)
            self.assertNotIn("shell", options)
            work = Path(command[command.index("/input.exe") - 1]).parent
            self.assertEqual(work.parent, scratch)
            self.assertEqual(stat.S_IMODE(work.stat().st_mode), 0o700)
            stdout.write(png)

        with patch.object(exe_thumbnail.subprocess, "run", side_effect=render) as run:
            self.assertEqual(exe_thumbnail.thumbnail(file, destination), 0)
            run.assert_called_once()
        self.assertEqual(destination.read_bytes(), png)
        self.assertEqual(stat.S_IMODE(destination.stat().st_mode), 0o600)
        # The work directory lives in the temporary directory, never in ~/.cache.
        self.assertEqual(list(scratch.iterdir()), [])
        self.assertFalse((cache / "swayshell-exe").exists())
