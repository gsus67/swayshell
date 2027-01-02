import errno
import json
import os
import stat
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tests.unit import profile_env  # noqa: F401 - throwaway profile

sys.path.insert(0, str(ROOT / "shell/modules/startmenu"))
import exe_saves as saves
from local_files import absolute_directory


class ExeSavesTests(unittest.TestCase):
    def setUp(self):
        self.addCleanup(os.umask, os.umask(0o077))
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.prefix = self.root / "prefix"
        self.user = self.prefix.joinpath(*saves.USER_DIRECTORY)
        self.user.mkdir(parents=True)
        self.base = self.root / "destination"
        self.base.mkdir()
        self.copies = self.base / saves.COPY_DIRECTORY
        self.copies.mkdir(mode=0o700)
        self.copies.chmod(0o700)
        self.enterContext(patch.dict(os.environ, {"WINEPREFIX": str(self.prefix)}))
        self.enterContext(patch.object(saves, "process_active", return_value=False))
        self.user_fd = self.enterContext(absolute_directory(self.user))
        self.copies_fd = self.enterContext(absolute_directory(self.copies))

    def put(self, name, contents):
        path = self.user / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(contents)
        return path

    def backup(self, kind="partidas"):
        return saves.backup(self.user_fd, self.copies_fd, kind)

    def preview(self, name):
        return saves.inspect_copy(self.copies_fd, name)

    def invalid_copy(self, filename, mode=stat.S_IFREG | 0o600):
        name = "partidas-20261213-000000000000.zip"
        path = self.copies / name
        with zipfile.ZipFile(path, "w") as archive:
            member = zipfile.ZipInfo(filename.replace("\x00", "!"))
            member.create_system = 3
            member.external_attr = mode << 16
            archive.writestr(member, b"example")
            archive.comment = saves.FORMAT + b"0" * 64
        if "\x00" in filename:
            path.write_bytes(path.read_bytes().replace(filename.replace("\x00", "!").encode(), filename.encode()))
        path.chmod(0o600)
        return name

    def test_preview_and_backup_include_only_allowed_paths_and_never_follow_links(self):
        names = ["Documents/one", "Saved Games/two", "AppData/Local/game/state",
                 "AppData/LocalLow/three", "AppData/Roaming/four", "Documents/empty"]
        for name in names:
            self.put(name, b"" if name.endswith("/empty") else b"save")
        for area, folder in (("Local", "DXVK"), ("Local", "Temp"), ("Local", "Microsoft"),
                             ("Local", "Programs"), ("Local", "openvr"), ("Roaming", "Microsoft")):
            self.put(f"AppData/{area}/{folder}/excluded", b"skip")
        self.put("Desktop/unrelated", b"skip")
        private = self.root / "outside"
        private.write_bytes(b"secret")
        (self.user / "Documents/symlink").symlink_to(private)
        (self.user / "Documents/directory-link").symlink_to(self.root, target_is_directory=True)
        os.link(private, self.user / "Documents/hardlink")
        os.mkfifo(self.user / "Documents/pipe")

        inventory = saves.inventory(self.user_fd)
        self.assertEqual({"/".join(parts) for parts, is_dir, _ in inventory if not is_dir}, set(names))
        name = saves.backup(self.user_fd, self.copies_fd, "partidas", expected=saves.inventory_token(inventory))
        entries, _ = self.preview(name)
        self.assertEqual({"/".join(parts) for parts, entry in entries.items() if not entry.is_dir()}, set(names))
        self.assertEqual(stat.S_IMODE((self.copies / name).stat().st_mode), 0o600)

    def test_rejects_unsafe_paths_links_and_special_files_before_changing_prefix(self):
        original = self.put("Documents/same", b"current")
        cases = (
            ("Documents/../../../escape", stat.S_IFREG), ("/Documents/escape", stat.S_IFREG),
            ("Documents//escape", stat.S_IFREG), ("Documents/./escape", stat.S_IFREG),
            ("Documents/back\\slash", stat.S_IFREG), ("Documents/escape\x00suffix", stat.S_IFREG),
            ("AppData/Roaming/microsoft/file", stat.S_IFREG), ("Documents/link", stat.S_IFLNK),
            ("Documents/fifo", stat.S_IFIFO),
        )
        for path, file_type in cases:
            with self.subTest(path=path, file_type=file_type):
                name = self.invalid_copy(path, file_type | 0o600)
                with self.assertRaisesRegex(saves.SavesError, "^unsafe$"):
                    saves.restore(self.user_fd, self.copies_fd, name, "")
                self.assertEqual(original.read_bytes(), b"current")
                self.assertEqual(list(self.copies.glob("antes-de-cargar-*")), [])

    def test_archive_and_destination_symlinks_are_rejected(self):
        original = self.put("Documents/save", b"saved")
        name = self.backup()
        _, token = self.preview(name)
        outside = self.root / "outside"
        outside.write_bytes(b"outside")
        original.unlink()
        original.symlink_to(outside)
        with self.assertRaisesRegex(saves.SavesError, "^destination_unsafe$"):
            saves.restore(self.user_fd, self.copies_fd, name, token)
        self.assertEqual(outside.read_bytes(), b"outside")
        linked_name = "partidas-20261213-010000000000.zip"
        (self.copies / linked_name).symlink_to(self.copies / name)
        with self.assertRaises(OSError):
            self.preview(linked_name)

    def test_damaged_archive_and_changed_preview_are_rejected_as_a_whole(self):
        original = self.put("Documents/one", b"saved")
        name = self.backup()
        _, token = self.preview(name)
        original.write_bytes(b"changed")
        archive = self.copies / name
        data = bytearray(archive.read_bytes())
        with zipfile.ZipFile(archive) as zip_file:
            header = zip_file.getinfo("Documents/one").header_offset
        name_size = int.from_bytes(data[header + 26:header + 28], "little")
        extra_size = int.from_bytes(data[header + 28:header + 30], "little")
        offset = header + 30 + name_size + extra_size
        data[offset] ^= 0xff
        archive.write_bytes(data)
        with self.assertRaisesRegex(saves.SavesError, "^damaged$"):
            saves.restore(self.user_fd, self.copies_fd, name, token)
        with self.assertRaisesRegex(saves.SavesError, "^changed$"):
            saves.restore(self.user_fd, self.copies_fd, self.backup(), token)
        self.assertEqual(original.read_bytes(), b"changed")
        self.assertEqual(list(self.copies.glob("antes-de-cargar-*")), [])

    def test_failed_pre_restore_copy_leaves_current_saves_alone(self):
        original = self.put("Documents/one", b"saved")
        name = self.backup()
        _, token = self.preview(name)
        original.write_bytes(b"current")
        with (patch.object(saves, "backup", side_effect=OSError(errno.ENOSPC, "disk full")),
              self.assertRaises(OSError)):
            saves.restore(self.user_fd, self.copies_fd, name, token)
        self.assertEqual(original.read_bytes(), b"current")

    def test_apply_failure_rolls_back_overwrites_new_files_and_directories(self):
        first = self.put("Documents/a", b"saved a")
        added = self.put("Documents/add/b", b"saved b")
        last = self.put("Documents/z", b"saved z")
        name = self.backup()
        _, token = self.preview(name)
        first.write_bytes(b"current a")
        last.write_bytes(b"current z")
        added.unlink()
        added.parent.rmdir()
        replace = os.replace

        def fail_last(source, target, **kwargs):
            if target == "z":
                raise OSError(errno.ENOSPC, "disk full")
            return replace(source, target, **kwargs)

        with (patch.object(saves.os, "replace", side_effect=fail_last),
              self.assertRaisesRegex(saves.SavesError, "^load_failed$")):
            saves.restore(self.user_fd, self.copies_fd, name, token)
        self.assertEqual(first.read_bytes(), b"current a")
        self.assertEqual(last.read_bytes(), b"current z")
        self.assertFalse(added.parent.exists())
        rollback, = self.copies.glob("antes-de-cargar-*")
        self.assertEqual(stat.S_IMODE(rollback.stat().st_mode), 0o600)
        self.assertFalse(list(self.user.glob(".swayshell-restore-*")))

    def test_successful_restore_replaces_saved_files_and_keeps_unlisted_files(self):
        saved = self.put("Documents/save", b"old")
        name = self.backup()
        _, token = self.preview(name)
        saved.write_bytes(b"current")
        extra = self.put("Documents/new", b"keep")
        rollback = saves.restore(self.user_fd, self.copies_fd, name, token)
        self.assertEqual(saved.read_bytes(), b"old")
        self.assertEqual(extra.read_bytes(), b"keep")
        with zipfile.ZipFile(self.copies / rollback) as archive:
            self.assertEqual(archive.read("Documents/save"), b"current")

    def test_refuses_when_wine_is_open_or_destination_mount_is_missing(self):
        self.put("Documents/save", b"save")
        name = self.backup()
        _, token = self.preview(name)
        with patch.object(saves, "process_active", return_value=True):
            with self.assertRaisesRegex(saves.SavesError, "^wine_open$"):
                self.backup()
            with self.assertRaisesRegex(saves.SavesError, "^wine_open$"):
                saves.restore(self.user_fd, self.copies_fd, name, token)
        drive = self.root / "external drive"
        drive.mkdir()
        fstab = self.root / "fstab"
        target = str(drive).replace(" ", "\\040")
        fstab.write_text(f"LABEL=games {target} ext4 defaults 0 2\n")
        mountinfo = self.root / "mountinfo"
        mountinfo.write_text("")
        with patch.multiple(saves, FSTAB=fstab, MOUNTINFO=mountinfo):
            with (self.assertRaisesRegex(saves.SavesError, "^disk_missing$"),
                  saves.copies_directory(str(drive), create=True)):
                self.fail("Unexpected backup destination")
            self.assertFalse((drive / saves.COPY_DIRECTORY).exists())
            mountinfo.write_text(f"1 0 0:1 / {target} rw - ext4 LABEL=games rw\n")
            with saves.copies_directory(str(drive), create=True):
                pass

    def test_folder_has_to_exist_outside_the_prefix_and_cannot_be_a_link(self):
        outside = self.root / "alias"
        outside.symlink_to(self.base, target_is_directory=True)
        with (self.assertRaises(OSError),
              saves.copies_directory(str(outside), create=True)):
            self.fail("Unexpected symbolic destination")
        with self.assertRaisesRegex(saves.SavesError, "^folder_prefix$"):
            saves.copies_path(str(self.prefix / "drive_c"))
        missing = self.root / "missing"
        with (self.assertRaisesRegex(saves.SavesError, "^folder_missing$"),
              saves.copies_directory(str(missing), create=True)):
            self.fail("Unexpected missing destination")
        self.assertFalse(missing.exists())

    def test_startup_is_opt_in_content_based_and_prunes_only_automatic_copies(self):
        source = self.put("Saved Games/slot", b"original")
        manual = self.backup()
        rollback = self.backup("antes-de-cargar")
        state_path = self.root / "state"
        state_path.mkdir()
        with absolute_directory(state_path) as state:
            self.assertEqual(saves.dispatch(state, "startup", []), {})
            with self.assertRaisesRegex(saves.SavesError, "^choose_first$"):
                saves.dispatch(state, "auto", ["on"])
            saves.dispatch(state, "folder", [str(self.base)])
            self.assertEqual(saves.dispatch(state, "startup", []), {})
            saves.dispatch(state, "auto", ["on"])
            self.assertTrue(saves.dispatch(state, "startup", [])["name"])
            self.assertEqual(saves.dispatch(state, "startup", [])["name"], "")
            for index in range(7):
                source.write_bytes(str(index).encode())
                self.assertTrue(saves.dispatch(state, "startup", [])["name"])
            self.assertEqual(len(saves.automatic_names(self.copies_fd)), 5)
            stale = self.copies / "automatica-20200101-000000000000.zip"
            stale.write_bytes((self.copies / saves.automatic_names(self.copies_fd)[0]).read_bytes())
            self.assertEqual(saves.dispatch(state, "startup", [])["name"], "")
            self.assertFalse(stale.exists())
            self.assertTrue((self.copies / manual).exists())
            self.assertTrue((self.copies / rollback).exists())

    def test_unicode_spaces_are_copied_and_unusable_names_are_left_out_and_reported(self):
        kept = {"Documents/one\u3000two", "Documents/three\u00a0four", "Documents/dir\u3000/slot", "Documents/plain"}
        for name in kept:
            self.put(name, b"save")
        self.put("Documents/bad\x01name", b"skip")
        self.put("Documents/bad\tfolder/inside", b"skip")
        self.put(os.fsdecode(b"Documents/latin\xe9"), b"skip")
        skipped = []
        entries = saves.inventory(self.user_fd, skipped)
        self.assertEqual({"/".join(parts) for parts, is_dir, _ in entries if not is_dir}, kept)
        self.assertEqual(sorted(skipped),
                         ["Documents/bad\ufffdfolder/", "Documents/bad\ufffdname", "Documents/latin\ufffd"])
        copied, _ = self.preview(self.backup())
        self.assertEqual({"/".join(parts) for parts, member in copied.items() if not member.is_dir()}, kept)

    def test_status_counts_what_is_left_out_and_names_a_few(self):
        for index in range(7):
            self.put(f"Documents/bad\x01{index}", b"skip")
        result = saves.status(str(self.base), False)
        self.assertNotIn("notice", result)
        self.assertEqual(result["skipped"], 7)
        self.assertEqual(result["skipped_names"], [f"Documents/bad\ufffd{index}" for index in range(5)])

    def startup_state(self, settings):
        state = self.root / "xdg-state/swayshell/exe-saves"
        state.mkdir(parents=True, mode=0o700)
        (state / "settings.json").write_text(settings)
        self.enterContext(patch.dict(os.environ, {"XDG_STATE_HOME": str(self.root / "xdg-state")}))
        self.enterContext(patch.object(saves, "configured_language", return_value="en"))
        self.enterContext(patch("builtins.print"))
        self.sleep = self.enterContext(patch.object(saves.time, "sleep"))
        return self.enterContext(patch.object(saves.subprocess, "run", return_value=Mock(returncode=0)))

    def test_failed_automatic_backup_is_notified(self):
        run = self.startup_state(json.dumps({"folder": str(self.root / "gone"), "auto": True}))
        self.assertEqual(saves.main(["startup"]), 1)
        command = run.call_args.args[0]
        self.assertEqual(command[:3], ["/usr/bin/notify-send", "--", "swayshell · Proton"])
        self.assertIn("automatic backup", command[3])
        self.assertIn("destination folder is missing", command[3])
        run.reset_mock()
        # Actions started from the window report their errors there.
        self.assertEqual(saves.main(["save", "token"]), 1)
        run.assert_not_called()

    def test_unreadable_settings_at_startup_are_notified(self):
        run = self.startup_state("not json")
        self.assertEqual(saves.main(["startup"]), 1)
        run.assert_called_once()

    def test_automatic_backup_notifies_what_it_left_out_only_with_a_new_copy(self):
        run = self.startup_state(json.dumps({"folder": str(self.base), "auto": True}))
        save = self.put("Documents/good", b"save")
        self.assertEqual(saves.main(["startup"]), 0)
        run.assert_not_called()
        self.put("Documents/bad\x01name", b"skip")
        save.write_bytes(b"changed")
        self.assertEqual(saves.main(["startup"]), 0)
        self.assertIn("Documents/bad\ufffdname", run.call_args.args[0][3])
        run.reset_mock()
        self.assertEqual(saves.main(["startup"]), 0)
        run.assert_not_called()

    def test_startup_notification_is_retried_until_it_is_delivered(self):
        run = self.startup_state("not json")
        run.side_effect = [Mock(returncode=1), saves.subprocess.TimeoutExpired("notify-send", 10),
                           OSError(), Mock(returncode=0)]
        self.assertEqual(saves.main(["startup"]), 1)
        self.assertEqual(run.call_count, 4)
        self.assertEqual([call.args for call in self.sleep.call_args_list], [(1,)] * 3)

    def test_startup_notification_retries_are_bounded_and_outside_the_lock(self):
        run = self.startup_state("not json")
        lock = self.root / "xdg-state/swayshell/exe-saves/lock"

        held = []

        def fail(*_args, **_kwargs):
            # Recorded, not raised: the notifier swallows OSError.
            with lock.open("rb") as stream:
                try:
                    saves.fcntl.flock(stream, saves.fcntl.LOCK_EX | saves.fcntl.LOCK_NB)
                    held.append(False)
                except BlockingIOError:
                    held.append(True)
            return Mock(returncode=1)

        run.side_effect = fail
        self.assertEqual(saves.main(["startup"]), 1)
        self.assertEqual(held, [False] * saves.NOTIFY_ATTEMPTS)
        self.assertEqual(self.sleep.call_count, saves.NOTIFY_ATTEMPTS - 1)
