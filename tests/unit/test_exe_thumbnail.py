import hashlib
import os
import runpy
import stat
import struct
import subprocess
import sys
import tempfile
import unittest
import zlib
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tests.unit.profile_env import isolate_profile

sys.path.insert(0, str(ROOT / "shell/modules/startmenu"))
import exe_thumbnail

CLI = runpy.run_path(str(ROOT / "bin/swayshellctl"))


def chunk(kind, data):
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))


def png(side):
    header = struct.pack(">II", side, side) + b"\x08\x06\x00\x00\x00"
    return exe_thumbnail.PNG + chunk(b"IHDR", header) + chunk(b"IDAT", b"pixels") + chunk(b"IEND", b"")


def damaged_pngs():
    image = png(48)
    return {"without IEND": image[:-12], "cut inside a chunk": image[:-15], "cut checksum": image[:-1],
            "wrong checksum": image.replace(b"pixels", b"pixelz"), "data after IEND": image + b"junk"}


def text_chunks(data):
    """PNG tEXt entries found after IHDR, with their checksums verified."""
    found, offset = {}, 33
    while data[offset + 4:offset + 8] == b"tEXt":
        length = struct.unpack(">I", data[offset:offset + 4])[0]
        body = data[offset + 4:offset + 8 + length]
        if struct.unpack(">I", data[offset + 8 + length:offset + 12 + length])[0] != zlib.crc32(body):
            raise AssertionError("tEXt chunk checksum mismatch")
        key, value = body[4:].split(b"\0")
        found[key.decode()] = value.decode("latin-1")
        offset += 12 + length
    return found


def with_text(image, entries):
    """The image with tEXt entries right after IHDR, as another file manager would write them."""
    return image[:33] + b"".join(chunk(b"tEXt", f"{key}\0{value}".encode()) for key, value in entries.items()) + image[33:]


def digest_name(uri):
    return hashlib.md5(uri.encode(), usedforsecurity=False).hexdigest() + ".png"


class ExeThumbnailTests(unittest.TestCase):
    def setUp(self):
        self.addCleanup(os.umask, os.umask(0o077))
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        isolate_profile(self)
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

    def test_actions_record_the_refusal_without_touching_what_was_not_asked(self):
        config = self.root / "user config"
        folder = exe_thumbnail.registration_directory()
        refusal = config / "swayshell/exe-thumbnails-opt-out"
        with patch.dict(os.environ, {"XDG_CONFIG_HOME": str(config)}):
            self.assertEqual(exe_thumbnail.main(["decline"]), 0)
            self.assertTrue(refusal.is_file())
            self.assertFalse(folder.exists())
            self.assertEqual(exe_thumbnail.main(["install"]), 0)
            self.assertTrue(exe_thumbnail.registered())
            self.assertFalse(refusal.exists())
            self.assertEqual(exe_thumbnail.main(["remove"]), 0)
            self.assertFalse(exe_thumbnail.registered())
            self.assertEqual(stat.S_IMODE(refusal.stat().st_mode), 0o600)
            # The uninstaller removes through setup(): that is not the person refusing them.
            refusal.unlink()
            exe_thumbnail.setup(True)
            exe_thumbnail.setup(False)
            self.assertFalse(refusal.exists())

    def test_recording_the_refusal_never_follows_a_link(self):
        config = self.root / "user config"
        (config / "swayshell").mkdir(parents=True)
        target = self.root / "target"
        (config / "swayshell/exe-thumbnails-opt-out").symlink_to(target)
        with patch.dict(os.environ, {"XDG_CONFIG_HOME": str(config)}):
            self.assertEqual(exe_thumbnail.main(["decline"]), 0)
        self.assertFalse(target.exists())

    def test_registration_never_follows_links(self):
        other = self.root / "other"
        other.write_text("other")
        folder = exe_thumbnail.registration_directory()
        folder.mkdir(parents=True)
        (folder / exe_thumbnail.REGISTRATION).symlink_to(other)
        for enable in (True, False):
            with self.subTest(enable=enable), self.assertRaises(exe_thumbnail.Conflict):
                exe_thumbnail.setup(enable)
        self.assertFalse(exe_thumbnail.removable())
        self.assertEqual(other.read_text(), "other")
        # A dangling link and a folder are not ours either, and are neither followed nor removed.
        for kind in ("dangling link", "folder"):
            with self.subTest(kind=kind):
                path = folder / exe_thumbnail.REGISTRATION
                path.unlink(missing_ok=True)
                if kind == "folder":
                    path.mkdir()
                else:
                    path.symlink_to(self.root / "missing")
                for enable in (True, False):
                    with self.assertRaises(exe_thumbnail.Conflict):
                        exe_thumbnail.setup(enable)
                self.assertFalse(exe_thumbnail.removable())
                self.assertTrue(path.is_symlink() or path.is_dir())
                if kind == "folder":
                    path.rmdir()

    def test_removable_reads_only_and_agrees_with_setup(self):
        self.assertFalse(exe_thumbnail.removable())  # Nothing registered, not even the folder.
        self.assertFalse(exe_thumbnail.registration_directory().exists())
        exe_thumbnail.setup(True)
        self.assertTrue(exe_thumbnail.removable())
        path = exe_thumbnail.registration_directory() / exe_thumbnail.REGISTRATION
        path.write_text("[Thumbnailer Entry]\nExec=/usr/bin/mine %i %o\n")
        self.assertFalse(exe_thumbnail.removable())

    def test_removable_fails_like_setup_when_the_path_cannot_be_used_but_only_a_conflict_is_kept(self):
        with patch.dict(os.environ, {"XDG_DATA_HOME": str(self.root / "data/../other")}):
            with self.assertRaises(ValueError) as raised:
                exe_thumbnail.setup(False)
            self.assertNotIsInstance(raised.exception, exe_thumbnail.Conflict)
            with self.assertRaises(ValueError):
                exe_thumbnail.removable()
        exe_thumbnail.setup(True)
        with patch.object(exe_thumbnail, "registration", side_effect=ValueError("Invalid thumbnailer path")), \
                self.assertRaises(ValueError):
            exe_thumbnail.removable()
        path = exe_thumbnail.registration_directory() / exe_thumbnail.REGISTRATION
        path.write_text("[Thumbnailer Entry]\nExec=/usr/bin/mine %i %o\n")
        with self.assertRaises(exe_thumbnail.Conflict):
            exe_thumbnail.setup(False)
        self.assertFalse(exe_thumbnail.removable())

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
            with self.subTest(path=path), self.assertRaises((OSError, ValueError)):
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
        image = png(1)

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
            stdout.write(image)

        with patch.object(exe_thumbnail.subprocess, "run", side_effect=render) as run:
            self.assertEqual(exe_thumbnail.thumbnail(file, destination), 0)
            run.assert_called_once()
        self.assertEqual(destination.read_bytes(), image)
        self.assertEqual(stat.S_IMODE(destination.stat().st_mode), 0o600)
        # The work directory lives in the temporary directory, never in ~/.cache.
        self.assertEqual(list(scratch.iterdir()), [])
        self.assertFalse((cache / "swayshell-exe").exists())

    def exe_icons_tree(self, names):
        """A folder with those programs, the external tools reported present and the extractor mocked."""
        tree = self.root / "games"
        tree.mkdir()
        for name in names:
            (tree / name).write_bytes(b"MZ")
        self.enterContext(patch("os.access", return_value=True))
        return tree, self.enterContext(patch.object(exe_thumbnail.subprocess, "run"))

    @staticmethod
    def exe_icons(directory):
        return CLI["exe_icons"](directory)

    @staticmethod
    def message(key, **values):
        return CLI["t"](key, **values)

    def seed_environment(self):
        cache = self.root / "cache"
        self.enterContext(patch.dict(os.environ, {"XDG_CACHE_HOME": str(cache)}))
        program = self.root / "My game ñ.exe"
        program.write_bytes(b"MZ game")
        os.utime(program, ns=(1700000000999999999, 1700000000999999999))
        return cache / "thumbnails", program

    def renderer(self, command, *, stdout, **options):
        self.assertEqual(command[0], exe_thumbnail.BWRAP)
        self.assertIn("--unshare-all", command)
        self.assertEqual(command[-2:], ["extract", "cache"])
        stdout.write(struct.pack(">I", len(png(48))) + png(48) + png(256))

    def test_uri_and_name_follow_the_freedesktop_specification(self):
        uri = exe_thumbnail.file_uri(Path("/games/a b/ñ;#?%[1] (x)&+=,@:$!*'~.exe"))
        self.assertEqual(uri, "file:///games/a%20b/%C3%B1%3B%23%3F%25%5B1%5D%20(x)&+=,@:$!*'~.exe")
        self.assertEqual(exe_thumbnail.thumbnail_name(uri), digest_name(uri))
        self.assertEqual(exe_thumbnail.file_uri(Path(os.fsdecode(b"/\xff.exe"))), "file:///%FF.exe")

    def test_largest_frame_within_each_cache_size_is_chosen(self):
        frames = [png(16), png(48), png(256), png(512)]
        self.assertEqual(exe_thumbnail.choose(frames, 128), png(48))
        self.assertEqual(exe_thumbnail.choose(frames, 256), png(256))
        self.assertEqual(exe_thumbnail.choose(frames, 1024), png(512))
        # A bigger frame never goes into normal/; large/ still takes the smallest one.
        self.assertEqual(exe_thumbnail.choose(frames[2:], 128), b"")
        self.assertEqual(exe_thumbnail.choose(frames[3:], 256), png(512))

    def test_cache_is_seeded_with_metadata_and_private_permissions(self):
        thumbnails, program = self.seed_environment()
        with patch.object(exe_thumbnail.subprocess, "run", side_effect=self.renderer) as run:
            self.assertEqual(exe_thumbnail.main(["cache", str(program)]), 0)
            run.assert_called_once()
        uri = exe_thumbnail.file_uri(program)
        for flavor, side in (("normal", 48), ("large", 256)):
            image = thumbnails / flavor / digest_name(uri)
            data = image.read_bytes()
            self.assertEqual(data[:33], png(side)[:33])
            self.assertTrue(data.endswith(png(side)[33:]))
            self.assertEqual(text_chunks(data),
                             {"Thumb::URI": uri, "Thumb::MTime": "1700000000.999999","Thumb::Size": "7"})
            self.assertEqual(stat.S_IMODE(image.stat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(image.parent.stat().st_mode), 0o700)
            self.assertEqual(list(image.parent.iterdir()), [image])
        self.assertEqual(stat.S_IMODE(thumbnails.stat().st_mode), 0o700)

    def test_current_thumbnail_is_reused_until_the_program_changes(self):
        _, program = self.seed_environment()
        with patch.object(exe_thumbnail.subprocess, "run", side_effect=self.renderer) as run:
            exe_thumbnail.cache_thumbnail(program)
            self.assertEqual(exe_thumbnail.cache_thumbnail(program), 0)
            run.assert_called_once()
            os.utime(program, (1800000000, 1800000000))
            self.assertEqual(exe_thumbnail.cache_thumbnail(program), 0)
            self.assertEqual(run.call_count, 2)

    def test_modification_time_is_whole_seconds_unless_there_are_microseconds(self):
        thumbnails, program = self.seed_environment()
        image = thumbnails / "large" / digest_name(exe_thumbnail.file_uri(program))
        with patch.object(exe_thumbnail.subprocess, "run", side_effect=self.renderer) as run:
            # Whole seconds are valid for GIO too; microseconds (tumbler) are told apart.
            for count, (nanoseconds, expected) in enumerate(((1800000000000000000, "1800000000"),
                                                             (1800000001000042000, "1800000001.000042"),
                                                             (1800000001000043000, "1800000001.000043")), 1):
                os.utime(program, ns=(nanoseconds, nanoseconds))
                self.assertEqual(exe_thumbnail.cache_thumbnail(program), 0)
                self.assertEqual(run.call_count, count)
                self.assertEqual(text_chunks(image.read_bytes())["Thumb::MTime"], expected)

    def test_thumbnail_written_by_another_file_manager_is_reused_untouched(self):
        thumbnails, program = self.seed_environment()
        uri = exe_thumbnail.file_uri(program)
        # GIO writes whole seconds; the program has microseconds, but the same second matches.
        theirs = {"Thumb::URI": uri, "Thumb::MTime": "1700000000"}
        stale = {"Thumb::URI": uri, "Thumb::MTime": "1700000001"}
        for flavor, side in (("normal", 48), ("large", 256)):
            (thumbnails / flavor).mkdir(parents=True)
            (thumbnails / flavor / digest_name(uri)).write_bytes(with_text(png(side), theirs))
        with patch.object(exe_thumbnail.subprocess, "run", side_effect=self.renderer) as run:
            self.assertEqual(exe_thumbnail.cache_thumbnail(program), 0)
            run.assert_not_called()
            # Microsecond form, as tumbler writes it, is current as well.
            for flavor, side in (("normal", 48), ("large", 256)):
                (thumbnails / flavor / digest_name(uri)).write_bytes(
                    with_text(png(side), {**theirs, "Thumb::MTime": "1700000000.999999"}))
            self.assertEqual(exe_thumbnail.cache_thumbnail(program), 0)
            run.assert_not_called()
            # Another program version, another URI, or another size is not current.
            for other in (stale, {**theirs, "Thumb::URI": uri + "x"}, {**theirs, "Thumb::Size": "99"}):
                (thumbnails / "large" / digest_name(uri)).write_bytes(with_text(png(256), other))
                self.assertEqual(exe_thumbnail.cache_thumbnail(program), 0)
            self.assertEqual(run.call_count, 3)
        self.assertEqual(text_chunks((thumbnails / "large" / digest_name(uri)).read_bytes())["Thumb::URI"], uri)

    def test_program_without_icon_is_remembered_until_it_changes(self):
        thumbnails, program = self.seed_environment()
        uri = exe_thumbnail.file_uri(program)

        def no_icon(command, **options):
            raise subprocess.CalledProcessError(exe_thumbnail.NO_ICON, command)

        with patch.object(exe_thumbnail.subprocess, "run", side_effect=no_icon) as run:
            self.assertEqual(exe_thumbnail.cache_thumbnail(program), 1)
            self.assertEqual(exe_thumbnail.cache_thumbnail(program), 1)
            run.assert_called_once()
            note = thumbnails / "fail/swayshell-exe-2" / digest_name(uri)
            self.assertEqual(text_chunks(note.read_bytes())["Thumb::URI"], uri)
            self.assertEqual(stat.S_IMODE(note.stat().st_mode), 0o600)
            self.assertFalse((thumbnails / "normal").exists() or (thumbnails / "large").exists())
            os.utime(program, (1800000000, 1800000000))
            self.assertEqual(exe_thumbnail.cache_thumbnail(program), 1)
            self.assertEqual(run.call_count, 2)

    def test_other_failures_are_not_remembered(self):
        thumbnails, program = self.seed_environment()
        for error in (subprocess.TimeoutExpired("bwrap", 8), subprocess.CalledProcessError(1, "bwrap")):
            with self.subTest(error=error), patch.object(exe_thumbnail.subprocess, "run", side_effect=error):
                self.assertEqual(exe_thumbnail.main(["cache", str(program)]), 1)
        self.assertFalse(thumbnails.exists())

    def test_extractor_temporary_files_are_removed_when_the_timeout_kills_it(self):
        scratch = self.root / "tmp"
        scratch.mkdir(mode=0o700)
        self.enterContext(patch.object(exe_thumbnail.tempfile, "tempdir", str(scratch)))
        seen = []

        def killed(command, **options):
            folder = Path(options["env"]["TMPDIR"])
            leftover = folder / "swayshell-exe-left"
            leftover.mkdir()
            (leftover / "input.exe").write_bytes(b"MZ")
            seen.append(folder)
            raise subprocess.TimeoutExpired(command, 10)

        with patch.object(exe_thumbnail.subprocess, "run", side_effect=killed), \
                self.assertRaises(subprocess.TimeoutExpired):
            exe_thumbnail.run_extractor(Path("/x/exe_thumbnail.py"), ["cache", "/a.exe"], 10)
        self.assertEqual(len(seen), 1)
        self.assertEqual(list(scratch.iterdir()), [])

    def test_extraction_keeps_only_drawing_chunks(self):
        image = png(48)
        foreign = chunk(b"tEXt", b"Thumb::URI\0file:///evil") + chunk(b"tEXt", b"Thumb::MTime\0 1")
        dirty = image[:33] + foreign + image[33:] + b"junk after IEND"
        self.assertEqual(exe_thumbnail.clean_png(dirty), image)
        self.assertTrue(exe_thumbnail.png_complete(image))
        # What reaches the file cache must already be clean.
        self.assertFalse(exe_thumbnail.png_complete(dirty))
        self.assertIsNone(exe_thumbnail.clean_png(image.replace(b"pixels", b"pixelz")))
        # No pixel data at all.
        self.assertIsNone(exe_thumbnail.clean_png(image[:33] + image[33 + 12 + 6:]))

    def test_a_damaged_frame_is_skipped_and_the_others_still_count(self):
        frames = self.root / "frames"
        frames.mkdir()
        (frames / "1.png").write_bytes(png(16).replace(b"pixels", b"pixelz"))
        (frames / "2.png").write_bytes(png(48) + b"junk")
        (frames / "3.png").write_bytes(png(256)[:-5])
        (frames / "4.png").write_bytes(b"not an image")
        (frames / "5.png").write_bytes(png(32))
        (frames / "6.png").write_bytes(b"\0" * (exe_thumbnail.MAX_IMAGE + 1))
        self.assertEqual(exe_thumbnail.read_frames(frames), [png(48), png(32)])
        for broken in frames.glob("[1-46].png"):
            broken.unlink()
        self.assertEqual(exe_thumbnail.read_frames(frames), [png(32)])
        (frames / "5.png").unlink()
        self.assertEqual(exe_thumbnail.read_frames(frames), [])

    def test_exe_icons_reports_the_programs_it_prepared(self):
        tree, run = self.exe_icons_tree(("one.exe", "two.exe"))
        run.side_effect = [subprocess.CompletedProcess([], 0), subprocess.CompletedProcess([], 1)]
        output = StringIO()
        with redirect_stdout(output):
            self.assertEqual(self.exe_icons(tree), 0)
        self.assertEqual(output.getvalue().strip(), self.message("cli.exe_icons_result", done=1, failed=1))
        arguments = [call.args[0] for call in run.call_args_list]
        self.assertEqual([argument[-2:] for argument in arguments],
                         [["cache", str(tree / "one.exe")], ["cache", str(tree / "two.exe")]])
        self.assertTrue(all(call.kwargs["timeout"] <= 15 and "shell" not in call.kwargs
                            for call in run.call_args_list))

    def test_exe_icons_fails_when_no_program_could_be_prepared(self):
        tree, run = self.exe_icons_tree(("one.exe", "two.exe"))
        run.return_value = subprocess.CompletedProcess([], 1)
        output = StringIO()
        with redirect_stdout(output):
            self.assertEqual(self.exe_icons(tree), 1)
        self.assertEqual(output.getvalue().strip(), self.message("cli.exe_icons_result", done=0, failed=2))

    def test_exe_icons_tells_when_the_limit_cut_the_list(self):
        tree, run = self.exe_icons_tree(("one.exe",))
        run.return_value = subprocess.CompletedProcess([], 0)
        output = StringIO()
        with patch.object(exe_thumbnail, "find_programs", return_value=([tree / "one.exe"], True)), \
                redirect_stdout(output):
            self.assertEqual(self.exe_icons(tree), 0)
        self.assertEqual(output.getvalue().splitlines(),
                         [self.message("cli.exe_icons_result", done=1, failed=0),
                          self.message("cli.exe_icons_limit", limit=exe_thumbnail.MAX_PROGRAMS)])

    def test_exe_icons_stops_early_when_the_tools_are_missing(self):
        tree, run = self.exe_icons_tree(("one.exe",))
        with patch("os.access", return_value=False), self.assertRaises(CLI["ConfigError"]) as error:
            self.exe_icons(tree)
        self.assertEqual(str(error.exception), self.message("cli.exe_icons_missing"))
        run.assert_not_called()

    def test_exe_icons_counts_a_timeout_as_failed_and_goes_on(self):
        tree, run = self.exe_icons_tree(("one.exe", "two.exe"))
        run.side_effect = [subprocess.TimeoutExpired("python3", 15), subprocess.CompletedProcess([], 0)]
        output = StringIO()
        with redirect_stdout(output):
            self.assertEqual(self.exe_icons(tree), 0)
        self.assertEqual(output.getvalue().strip(), self.message("cli.exe_icons_result", done=1, failed=1))
        self.assertEqual(run.call_count, 2)

    def test_only_a_big_frame_is_cached_as_large_alone_and_reused(self):
        thumbnails, program = self.seed_environment()

        def render(command, *, stdout, **options):
            stdout.write(struct.pack(">I", 0) + png(256))

        with patch.object(exe_thumbnail.subprocess, "run", side_effect=render) as run:
            self.assertEqual(exe_thumbnail.cache_thumbnail(program), 0)
            self.assertEqual(exe_thumbnail.cache_thumbnail(program), 0)
            run.assert_called_once()
        self.assertEqual([path.name for path in thumbnails.iterdir()], ["large"])
        data = (thumbnails / "large" / digest_name(exe_thumbnail.file_uri(program))).read_bytes()
        self.assertTrue(data.endswith(png(256)[33:]))

    def test_missing_normal_thumbnail_is_seeded_again(self):
        thumbnails, program = self.seed_environment()
        with patch.object(exe_thumbnail.subprocess, "run", side_effect=self.renderer) as run:
            exe_thumbnail.cache_thumbnail(program)
            normal = thumbnails / "normal" / digest_name(exe_thumbnail.file_uri(program))
            normal.unlink()
            self.assertEqual(exe_thumbnail.cache_thumbnail(program), 0)
            self.assertEqual(run.call_count, 2)
        self.assertTrue(normal.exists())

    def test_current_thumbnail_of_one_size_is_kept_while_the_other_is_made(self):
        thumbnails, program = self.seed_environment()
        uri = exe_thumbnail.file_uri(program)
        # Another file manager's large/ for this exact version; its image differs from ours.
        theirs = with_text(png(200), {"Thumb::URI": uri, "Thumb::MTime": "1700000000"})
        large = thumbnails / "large" / digest_name(uri)
        large.parent.mkdir(parents=True)
        large.write_bytes(theirs)
        with patch.object(exe_thumbnail.subprocess, "run", side_effect=self.renderer) as run:
            self.assertEqual(exe_thumbnail.cache_thumbnail(program), 0)
            run.assert_called_once()
            self.assertEqual(large.read_bytes(), theirs)
            normal = thumbnails / "normal" / digest_name(uri)
            self.assertTrue(normal.exists())
            self.assertEqual(text_chunks(normal.read_bytes())["Thumb::URI"], uri)
            # Now both are current: nothing is rendered again.
            self.assertEqual(exe_thumbnail.cache_thumbnail(program), 0)
            run.assert_called_once()
            # The same holds the other way round: a stale large/ is replaced, a current normal/ is not.
            large.write_bytes(with_text(png(200), {"Thumb::URI": uri, "Thumb::MTime": "1"}))
            normal.write_bytes(with_text(png(40), {"Thumb::URI": uri, "Thumb::MTime": "1700000000"}))
            kept = normal.read_bytes()
            self.assertEqual(exe_thumbnail.cache_thumbnail(program), 0)
            self.assertEqual(normal.read_bytes(), kept)
            self.assertNotEqual(large.read_bytes(), theirs)
            self.assertTrue(large.read_bytes().endswith(png(256)[33:]))

    def test_unreadable_last_frame_does_not_make_the_icon_count_as_missing(self):
        work = self.root / "work"
        work.mkdir()
        ico = struct.pack("<HHH", 0, 1, 3)

        def run(command, *, stdout=None, **options):
            if command[0] == exe_thumbnail.WRESTOOL:
                stdout.write(ico)
                return subprocess.CompletedProcess(command, 0)
            # icotool writes the readable frames, then fails on the last one.
            self.assertFalse(options.get("check"))
            (work / "resources_1_16x16x32.png").write_bytes(png(16))
            (work / "resources_2_48x48x32.png").write_bytes(png(48))
            (work / "resources_3_256x256x32.png").write_bytes(b"cut")
            return subprocess.CompletedProcess(command, 1)

        stdout = self.root / "stdout"
        for cache, expected in ((True, struct.pack(">I", len(png(48))) + png(48) + png(48)),
                                (False, png(48))):
            with self.subTest(cache=cache), patch.object(exe_thumbnail, "WORK", work), \
                    patch.object(exe_thumbnail.subprocess, "run", side_effect=run), \
                    patch.object(exe_thumbnail.sys, "stdout", create=True) as out:
                out.buffer = stdout.open("wb")
                try:
                    self.assertEqual(exe_thumbnail.extract_icon(cache=cache), 0)
                finally:
                    out.buffer.close()
                self.assertEqual(stdout.read_bytes(), expected)
        # With no readable frame at all the program really has no icon.
        for broken in work.glob("*_[12]_*.png"):
            broken.unlink()

        def only_broken(command, *, stdout=None, **options):
            if command[0] == exe_thumbnail.WRESTOOL:
                stdout.write(ico)
            else:
                (work / "resources_3_256x256x32.png").write_bytes(b"cut")
            return subprocess.CompletedProcess(command, 0 if command[0] == exe_thumbnail.WRESTOOL else 1)

        with patch.object(exe_thumbnail, "WORK", work), \
                patch.object(exe_thumbnail.subprocess, "run", side_effect=only_broken):
            self.assertEqual(exe_thumbnail.extract_icon(), exe_thumbnail.NO_ICON)

    def test_disable_userns_is_left_out_only_where_selinux_refuses_it(self):
        program = self.root / "program.exe"
        program.write_bytes(b"MZ")
        attribute = self.root / "attribute"
        self.enterContext(patch.object(exe_thumbnail, "SELINUX_CONTEXT", str(attribute)))
        confined = b"system_u:system_r:thumb_t:s0-s0:c0.c1023\0"
        unconfined = b"unconfined_u:unconfined_r:unconfined_t:s0-s0:c0.c1023\0"
        refused = (1, b"bwrap: sysctl user.max_user_namespaces = 1: Permission denied\n")
        other = (1, b"bwrap: Can't mount tmpfs\n")
        no_icon = (exe_thumbnail.NO_ICON, b"")
        # Context (None: unreadable), failed runs, whether each run disabled user namespaces, outcome.
        cases = (
            (confined, (), [False], None),
            (confined, (refused,), [False], subprocess.CalledProcessError),
            (unconfined, (), [True], None),
            (unconfined, (refused,), [True], subprocess.CalledProcessError),
            (None, (), [True], None),
            (None, (refused,), [True, False], None),
            (None, (other,), [True], subprocess.CalledProcessError),
            (None, (refused, refused), [True, False], subprocess.CalledProcessError),
            (None, (refused, no_icon), [True, False], exe_thumbnail.NoIcon),
        )
        for context, failures, disabled, error in cases:
            attribute.unlink(missing_ok=True)
            if context is not None:
                attribute.write_bytes(context)
            pending, commands = list(failures), []

            def run(command, *, stdout, stderr, pending=pending, commands=commands, **options):
                commands.append(list(command))
                if not pending:
                    stdout.write(png(48))
                    return
                status, message = pending.pop(0)
                if stderr != subprocess.DEVNULL:
                    stderr.write(message)
                raise subprocess.CalledProcessError(status, command)

            with self.subTest(context=context, failures=failures), \
                    patch.object(exe_thumbnail.subprocess, "run", side_effect=run):
                if error:
                    with self.assertRaises(error):
                        exe_thumbnail.render(program, ["extract"])
                else:
                    self.assertEqual(exe_thumbnail.render(program, ["extract"]), png(48))
                self.assertEqual(["--disable-userns" in command for command in commands], disabled)
                for command in commands:
                    self.assertLessEqual({"--unshare-all", "--unshare-user", "--die-with-parent", "--new-session",
                                          "--clearenv", "--cap-drop", "--remount-ro"}, set(command))

    def extract_from_group(self, group, images):
        """Run the extractor on a program whose plain group extraction yields nothing.

        Return its status and every .ico that reached icotool.
        """
        work = Path(self.enterContext(tempfile.TemporaryDirectory(dir=self.root)))
        icons = []

        def run(command, *, stdout=None, **options):
            if command[0] != exe_thumbnail.WRESTOOL:
                icons.append(Path(command[-1]).read_bytes())
                (work / "resources_1_48x48x32.png").write_bytes(png(48))
            elif "--raw" in command and "--type=14" in command:
                stdout.write(group)
            elif "--raw" in command:
                self.assertIn("--type=3", command)
                name = next(part for part in command if part.startswith("--name="))
                stdout.write(images.get(int(name.removeprefix("--name=")), b""))
            return subprocess.CompletedProcess(command, 0)

        with patch.object(exe_thumbnail, "WORK", work), \
                patch.object(exe_thumbnail.subprocess, "run", side_effect=run), \
                patch.object(exe_thumbnail.sys, "stdout", create=True):
            return exe_thumbnail.extract_icon(), icons

    def test_icon_whose_group_and_images_differ_in_language_is_rebuilt(self):
        small, big = b"small image", b"the big image"
        group = struct.pack("<HHH", 0, 1, 2) + \
            struct.pack("<BBBBHHIH", 16, 16, 0, 0, 1, 32, len(small), 7) + \
            struct.pack("<BBBBHHIH", 48, 48, 0, 0, 1, 32, len(big), 9)
        expected = struct.pack("<HHH", 0, 1, 2) + \
            struct.pack("<BBBBHHII", 16, 16, 0, 0, 1, 32, len(small), 38) + \
            struct.pack("<BBBBHHII", 48, 48, 0, 0, 1, 32, len(big), 38 + len(small)) + small + big
        # wrestool appends every language: only the first group and each entry's own size count.
        status, icons = self.extract_from_group(group * 2, {7: small + b"other language", 9: big})
        self.assertEqual((status, icons), (0, [expected]))
        # An image the program lacks is left out and the others still count.
        status, icons = self.extract_from_group(group, {9: big})
        only_big = struct.pack("<HHH", 0, 1, 1) + struct.pack("<BBBBHHII", 48, 48, 0, 0, 1, 32, len(big), 22) + big
        self.assertEqual((status, icons), (0, [only_big]))

    def test_icon_that_cannot_be_rebuilt_is_reported_as_missing(self):
        entry = struct.pack("<BBBBHHIH", 16, 16, 0, 0, 1, 32, 5, 7)
        cases = {"no group": b"", "not an icon group": struct.pack("<HHH", 0, 2, 1) + entry,
                 "cut entries": struct.pack("<HHH", 0, 1, 2) + entry,
                 "too many entries": struct.pack("<HHH", 0, 1, 65) + entry * 65,
                 "no images": struct.pack("<HHH", 0, 1, 1) + entry}
        for reason, group in cases.items():
            images = {} if reason == "no images" else {7: b"image"}
            with self.subTest(reason=reason):
                self.assertEqual(self.extract_from_group(group, images), (exe_thumbnail.NO_ICON, []))

    def test_missing_icon_notes_of_the_previous_extractor_are_retried(self):
        thumbnails, program = self.seed_environment()
        failure = subprocess.CalledProcessError(exe_thumbnail.NO_ICON, "bwrap")
        with patch.object(exe_thumbnail.subprocess, "run", side_effect=failure):
            self.assertEqual(exe_thumbnail.cache_thumbnail(program), 1)
        (thumbnails / "fail/swayshell-exe-2").rename(thumbnails / "fail/swayshell-exe")
        with patch.object(exe_thumbnail.subprocess, "run", side_effect=self.renderer):
            self.assertEqual(exe_thumbnail.cache_thumbnail(program), 0)

    def test_damaged_png_is_never_written(self):
        thumbnails, program = self.seed_environment()
        destination = self.root / "cache/thumbnail.png"
        destination.parent.mkdir()
        for case, damaged in damaged_pngs().items():
            outputs = ((damaged, [str(program), str(destination)]),
                       (struct.pack(">I", len(damaged)) + damaged + png(256), ["cache", str(program)]),
                       (struct.pack(">I", len(png(48))) + png(48) + damaged, ["cache", str(program)]))
            for output, arguments in outputs:
                def render(command, *, stdout, data=output, **options):
                    stdout.write(data)

                with self.subTest(case=case, output=output), \
                        patch.object(exe_thumbnail.subprocess, "run", side_effect=render):
                    self.assertEqual(exe_thumbnail.main(arguments), 1)
        self.assertFalse(thumbnails.exists())
        self.assertFalse(destination.exists())

    def test_cache_never_writes_outside_the_thumbnail_folders(self):
        thumbnails, program = self.seed_environment()
        elsewhere = self.root / "elsewhere"
        elsewhere.mkdir()
        thumbnails.mkdir(parents=True)
        (thumbnails / "normal").symlink_to(elsewhere, target_is_directory=True)
        linked = self.root / "linked.exe"
        linked.symlink_to(program)
        with patch.object(exe_thumbnail.subprocess, "run", side_effect=self.renderer) as run:
            for source in (linked, Path("relative.exe"), self.root / "missing.exe", elsewhere):
                self.assertEqual(exe_thumbnail.main(["cache", str(source)]), 1)
            run.assert_not_called()
            self.assertEqual(exe_thumbnail.main(["cache", str(program)]), 1)
        self.assertEqual(list(elsewhere.iterdir()), [])
        self.assertEqual(sorted(path.name for path in thumbnails.iterdir()), ["normal"])

    def test_invalid_render_leaves_the_cache_untouched(self):
        thumbnails, program = self.seed_environment()
        for output in (b"", b"junk", struct.pack(">I", 999) + png(48), struct.pack(">I", 4) + b"junk" + png(48)):
            def render(command, *, stdout, data=output, **options):
                stdout.write(data)

            with self.subTest(output=output), patch.object(exe_thumbnail.subprocess, "run", side_effect=render):
                self.assertEqual(exe_thumbnail.main(["cache", str(program)]), 1)
        self.assertFalse(thumbnails.exists())

    def test_search_is_bounded_and_only_returns_regular_programs(self):
        tree = self.root / "tree"
        (tree / "a/b/c").mkdir(parents=True)
        for name in ("top.EXE", "a/two.exe", "a/b/three.exe", "a/b/c/too-deep.exe", "readme.txt"):
            (tree / name).write_bytes(b"MZ")
        (tree / "link.exe").symlink_to(tree / "top.EXE")
        (tree / "linked folder").symlink_to(tree / "a", target_is_directory=True)
        (tree / "folder.exe").mkdir()
        os.mkfifo(tree / "pipe.exe")
        found, truncated = exe_thumbnail.find_programs(tree)
        self.assertEqual(found, [tree / "top.EXE", tree / "a/two.exe", tree / "a/b/three.exe"])
        self.assertFalse(truncated)
        self.assertEqual(exe_thumbnail.find_programs(tree, limit=3), (found, False))
        self.assertEqual(exe_thumbnail.find_programs(tree, limit=2), (found[:2], True))
        self.assertEqual(exe_thumbnail.MAX_PROGRAMS, 500)
        for invalid in (tree / "linked folder", tree / "missing", tree / "readme.txt"):
            with self.assertRaises(OSError):
                exe_thumbnail.find_programs(invalid)

    def test_command_reports_in_the_configured_language(self):
        empty = self.root / "empty"
        empty.mkdir()
        environment = {"PATH": "/usr/bin", "HOME": str(self.root), "XDG_CONFIG_HOME": str(self.root / "config"),
                       "XDG_CACHE_HOME": str(self.root / "cache")}
        command = [sys.executable, "-B", str(ROOT / "bin/swayshellctl")]
        settings = self.root / "config/swayshell"
        settings.mkdir(parents=True)
        for lang, message in (("es", "No se encontraron archivos .exe."), ("en", "No .exe files were found.")):
            (settings / "config.json").write_text(f'{{"lang": "{lang}"}}')
            result = subprocess.run([*command, "exe-icons"], cwd=empty, env=environment,  # noqa: S603 - current interpreter and repository CLI
                                    capture_output=True, text=True, check=False, timeout=60)
            self.assertEqual((result.returncode, result.stdout.strip()), (0, message), result.stderr)
        missing = subprocess.run([*command, "exe-icons", str(empty / "no")], env=environment,  # noqa: S603 - repository CLI, test-owned path
                                 capture_output=True, text=True, check=False, timeout=60)
        self.assertEqual(missing.returncode, 1)
        self.assertIn("folder", missing.stderr)
        self.assertFalse((self.root / "cache/thumbnails").exists())
