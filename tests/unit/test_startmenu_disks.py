"""Pruebas de «Discos»: generación de líneas, validaciones, escritura marcada y rollback."""

import io
import json
import os
from pathlib import Path
import runpy
import shutil
import sys
import subprocess
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
MODULE = ROOT / "shell/modules/startmenu"
sys.path.insert(0, str(MODULE))
import disks  # noqa: E402
import disk_actions  # noqa: E402

REQUIRED_KEYS = (
    "startmenu.disks", "startmenu.disks_enable", "startmenu.disks_disable", "startmenu.disks_at_boot",
    "startmenu.disks_available", "startmenu.disks_system_partition", "startmenu.disks_no_uuid",
    "startmenu.disks_unsupported", "startmenu.disks_empty", "startmenu.disks_permissions_warning",
    "startmenu.disks_enabled", "startmenu.disks_disabled", "startmenu.disks_already",
    "startmenu.disks_not_enabled", "startmenu.disks_rejected", "startmenu.disks_failed",
    "startmenu.disks_rolled_back", "startmenu.source_fstab", "startmenu.disks_repair",
    "startmenu.disks_repaired", "startmenu.disks_hidden_in_files", "startmenu.disks_in_fstab",
)


class FakeRunner:
    """Ejecuta los pasos de disco sobre un directorio temporal, sin privilegios y sin shell."""

    def __init__(self, verify_ok=True, mount_ok=True):
        self.calls = []
        self.mounts = []
        self.verify_ok = verify_ok
        self.mount_ok = mount_ok

    def __call__(self, args, check=False, input=None, **kwargs):  # noqa: A002
        self.calls.append(list(args))
        argv = args[2:] if args[0] == "/usr/bin/sudo" else list(args)
        tool = argv[0].rsplit("/", 1)[-1]
        if tool == "cp":
            shutil.copyfile(argv[-2], argv[-1])
            return SimpleNamespace(returncode=0)
        if tool == "install":
            Path(argv[-1]).write_bytes(input or b"")
            return SimpleNamespace(returncode=0)
        if tool == "mv":
            os.replace(argv[-2], argv[-1])
            return SimpleNamespace(returncode=0)
        if tool == "mkdir":
            Path(argv[-1]).mkdir(mode=0o755)
            return SimpleNamespace(returncode=0)
        if tool == "rm":
            Path(argv[-1]).unlink(missing_ok=True)
            return SimpleNamespace(returncode=0)
        if tool == "rmdir":
            try:
                os.rmdir(argv[-1])
                return SimpleNamespace(returncode=0)
            except OSError:
                return SimpleNamespace(returncode=1)
        if tool == "mount":
            self.mounts.append(argv[-1])
            return SimpleNamespace(returncode=0 if self.mount_ok else 1)
        if tool == "findmnt":
            return SimpleNamespace(returncode=0 if self.verify_ok else 1)
        raise AssertionError(f"unexpected command: {args}")


class DisksLayout(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch("sys.stdin.isatty", return_value=True))
        self.enterContext(patch("sys.stdout", new_callable=io.StringIO))
        self.directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.fstab = self.directory / "fstab"
        self.backup = self.directory / "fstab.swayshell.bak"
        self.staged = self.directory / "fstab.new"
        self.mount_root = self.directory / "mnt"
        self.mount_root.mkdir()

    def paths(self):
        return {"fstab": self.fstab, "backup": self.backup, "staged": self.staged,
                "mount_root": self.mount_root}

    @staticmethod
    def row(**changes):
        row = {"name": "sda1", "uuid": "1234-ABCD", "fstype": "exfat", "label": "DATOS",
               "mountpoint": "", "size": "8G", "type": "part", "rm": True}
        row.update(changes)
        return row


class LineTests(unittest.TestCase):
    def test_fstab_line_marks_the_entry_and_honours_the_mount_options(self):
        self.assertEqual(
            disks.fstab_line("1234-ABCD", "/mnt/DATOS", "exfat", 1000, 1001),
            "UUID=1234-ABCD /mnt/DATOS exfat nofail,x-systemd.device-timeout=5,x-gvfs-show,uid=1000,gid=1001"
            " 0 0 # swayshell:1234-ABCD")
        for fstype in ("ntfs3", "exfat", "vfat"):
            with self.subTest(fstype=fstype):
                self.assertEqual(disks.mount_options(fstype, 1000, 1000),
                                 "nofail,x-systemd.device-timeout=5,x-gvfs-show,uid=1000,gid=1000")
        for fstype in ("ext4", "btrfs", "xfs"):
            with self.subTest(fstype=fstype):
                self.assertEqual(disks.mount_options(fstype, 1000, 1000),
                                 "nofail,x-systemd.device-timeout=5,x-gvfs-show")

    def test_every_generated_line_carries_its_own_marker(self):
        for uuid in ("1234-ABCD", "d3b51b3a-0e5c-4c2e-9a7f-1a2b3c4d5e6f", "0123456789AB"):
            with self.subTest(uuid=uuid):
                line = disks.fstab_line(uuid, "/mnt/x", "ext4", 1000, 1000)
                self.assertTrue(line.endswith(f"# swayshell:{uuid}"))
                self.assertEqual(disks.marker_uuid(line), uuid)
                self.assertEqual(disks.marked_uuids(line), {uuid})

    def test_disk_messages_exist_in_both_catalogs(self):
        for language in ("es", "en"):
            with self.subTest(language=language):
                catalog = json.loads((ROOT / f"i18n/{language}.json").read_text(encoding="utf-8"))
                self.assertEqual([key for key in REQUIRED_KEYS if key not in catalog], [])


class ValidationTests(unittest.TestCase):
    def test_uuid_accepts_canonical_fat_and_ntfs_serials(self):
        for value in ("1234-ABCD", "0123-4567", "d3b51b3a-0e5c-4c2e-9a7f-1a2b3c4d5e6f",
                      "D3B51B3A-0E5C-4C2E-9A7F-1A2B3C4D5E6F", "0123456789AB",
                      "0123456789ABCDEF0123456789ABCDEF"):
            with self.subTest(value=value):
                self.assertTrue(disks.valid_uuid(value))

    def test_uuid_rejects_injection_and_unknown_shapes(self):
        for value in ("", "1234", "0123456789ABC", "1234-ABCD /etc/passwd", "../1234", "1234-ABCD,uid=0",
                      "1234-ABCD\nUUID=x", "1234-ABCD;id", "--help", "UUID=1234-ABCD",
                      "1234-ABCД", "  1234-ABCD", None, 1234):
            with self.subTest(value=value):
                self.assertFalse(disks.valid_uuid(value))

    def test_fstype_whitelist_rejects_everything_else(self):
        for value in ("ext4", "btrfs", "xfs", "ntfs3", "exfat", "vfat"):
            self.assertTrue(disks.valid_fstype(value))
        for value in ("", "auto", "ext2", "fuseblk", "swap", "crypto_LUKS", "LVM2_member",
                      "squashfs", "iso9660", "ext4,defaults", "ext4 ", "EXT4", None):
            with self.subTest(value=value):
                self.assertFalse(disks.valid_fstype(value))

    def test_ids_and_names_are_canonical(self):
        self.assertTrue(disks.valid_id(1000))
        self.assertTrue(disks.valid_id("1000"))
        for value in ("-1", "10;id", "0x64", "", "100000000000", None, True):
            with self.subTest(value=value):
                self.assertFalse(disks.valid_id(value))
        self.assertTrue(disks.valid_name("Datos_usb-1"))
        for value in ("", "datos usb", "datos/usb", "..", "a" * 65, "datos\u00f1", None):
            with self.subTest(value=value):
                self.assertFalse(disks.valid_name(value))

    def test_mount_name_keeps_only_safe_characters(self):
        self.assertEqual(disks.mount_name("DATOS USB (2024)", "1234-ABCD"), "DATOSUSB2024")
        self.assertEqual(disks.mount_name("nada/que/ver", "1234-ABCD"), "nadaquever")
        self.assertEqual(disks.mount_name("", "1234-ABCD"), "disk-1234abcd")
        self.assertTrue(disks.valid_name(disks.mount_name("", "sin-uuid")))
        self.assertTrue(disks.valid_name(disks.mount_name("a" * 200, "1234-ABCD")))


class LsblkTests(unittest.TestCase):
    def test_parse_lsblk_flattens_the_tree_and_skips_raw_disks(self):
        payload = {
            "blockdevices": [
                {"name": "sda", "fstype": None, "type": "disk", "children": [
                    {"name": "sda1", "uuid": "1234-ABCD", "fstype": "exfat", "label": "DATOS",
                     "mountpoint": None, "size": "8G", "type": "part", "rm": True},
                    {"name": "sda2", "uuid": "ABCD-1234", "fstype": "ext4", "label": "",
                     "mountpoint": "/", "size": "100G", "type": "part", "rm": False},
                ]},
                {"name": "sdb", "uuid": "", "fstype": None, "type": "disk", "children": []},
                {"name": "sdc", "uuid": "9999-AAAA", "fstype": "vfat", "label": "VENTANA",
                 "mountpoint": "", "size": "4G", "type": "disk", "rm": True},
                {"name": "sr0", "uuid": "", "fstype": "iso9660", "type": "rom"},
            ]
        }
        self.assertEqual(disks.parse_lsblk(payload), [
            {"name": "sda1", "uuid": "1234-ABCD", "fstype": "exfat", "label": "DATOS",
             "mountpoint": "", "size": "8G", "type": "part", "rm": True},
            {"name": "sda2", "uuid": "ABCD-1234", "fstype": "ext4", "label": "",
             "mountpoint": "/", "size": "100G", "type": "part", "rm": False},
            {"name": "sdc", "uuid": "9999-AAAA", "fstype": "vfat", "label": "VENTANA",
             "mountpoint": "", "size": "4G", "type": "disk", "rm": True},
        ])

    def test_missing_failed_and_invalid_lsblk_produce_no_entries(self):
        for failure in (FileNotFoundError(), subprocess.TimeoutExpired("lsblk", 5)):
            with self.subTest(failure=failure):
                runner = unittest.mock.Mock(side_effect=failure)
                self.assertEqual(disks.entries(runner=runner), [])
        for result in (SimpleNamespace(returncode=1, stdout=""),
                       SimpleNamespace(returncode=0, stdout="invalid json")):
            self.assertEqual(disks.entries(runner=unittest.mock.Mock(return_value=result)), [])

    def test_system_partitions_are_never_actionable(self):
        for row in ({"mountpoint": "/", "fstype": "ext4"}, {"mountpoint": "/boot", "fstype": "ext4"},
                    {"mountpoint": "/boot/efi", "fstype": "vfat"}, {"mountpoint": "/efi", "fstype": "vfat"},
                    {"mountpoint": "/home", "fstype": "btrfs"}, {"mountpoint": "/var/log", "fstype": "xfs"},
                    {"mountpoint": "", "fstype": "swap"}):
            with self.subTest(row=row):
                self.assertTrue(disks.is_system(row))
        self.assertFalse(disks.is_system({"mountpoint": "", "fstype": "exfat"}))
        self.assertFalse(disks.is_system({"mountpoint": "/mnt/DATOS", "fstype": "ntfs3"}))


class MarkedLineTests(unittest.TestCase):
    TEXT = ("UUID=AAAA-BBBB /mnt/uno ext4 defaults 0 0 # swayshell:AAAA-BBBB\n"
            "UUID=1234-ABCD /mnt/DOS ext4 defaults 0 0\n"
            "UUID=1234-ABCD /mnt/DOS2 ext4 defaults 0 0 # swayshell:9999-9999\n"
            "# comentario suelto\n")

    def test_only_marked_lines_are_removed(self):
        updated, removed = disks.strip_marked(self.TEXT, "1234-ABCD")
        self.assertEqual(removed, [])
        self.assertEqual(updated, self.TEXT)
        updated, removed = disks.strip_marked(self.TEXT, "AAAA-BBBB")
        self.assertEqual(removed, ["UUID=AAAA-BBBB /mnt/uno ext4 defaults 0 0 # swayshell:AAAA-BBBB"])
        self.assertEqual(updated, "UUID=1234-ABCD /mnt/DOS ext4 defaults 0 0\n"
                                  "UUID=1234-ABCD /mnt/DOS2 ext4 defaults 0 0 # swayshell:9999-9999\n"
                                  "# comentario suelto\n")

    def test_marked_uuids_only_reports_valid_uuids(self):
        text = ("UUID=AAAA-BBBB /mnt/uno ext4 defaults 0 0 # swayshell:AAAA-BBBB\n"
                "# swayshell:../etc\n"
                "UUID=CCCC-DDDD /mnt/tres ext4 defaults 0 0 # swayshell:CCCC-DDDD\n")
        self.assertEqual(disks.marked_uuids(text), {"AAAA-BBBB", "CCCC-DDDD"})
        self.assertEqual(disks.referenced_uuids(text), {"AAAA-BBBB", "CCCC-DDDD"})
        self.assertEqual(disks.used_mountpoints(text), {"/mnt/uno", "/mnt/tres"})


class EnableTests(DisksLayout):
    def test_enable_writes_the_marked_line_backs_up_and_mounts(self):
        self.fstab.write_text("# propio\nUUID=FFFF-0000 /mnt/otro ext4 defaults 0 0\n")
        runner = FakeRunner()
        with patch("builtins.input", return_value=""):
            result = disks.run("mount-at-boot", "1234-ABCD", 1000, 1000, rows=[self.row()],
                               runner=runner, **self.paths())
        self.assertEqual(result, 0)
        line = disks.fstab_line("1234-ABCD", str(self.mount_root / "DATOS"), "exfat", 1000, 1000)
        self.assertEqual(self.fstab.read_text(),
                         "# propio\nUUID=FFFF-0000 /mnt/otro ext4 defaults 0 0\n" + line + "\n")
        self.assertEqual(self.backup.read_text(),
                         "# propio\nUUID=FFFF-0000 /mnt/otro ext4 defaults 0 0\n")
        self.assertTrue((self.mount_root / "DATOS").is_dir())
        self.assertEqual(runner.mounts, [str(self.mount_root / "DATOS")])
        self.assertEqual(runner.calls[0][:4], ["/usr/bin/sudo", "--", "/usr/bin/cp", "--"])
        tools = [call[2].rsplit("/", 1)[-1] for call in runner.calls if call[0] == "/usr/bin/sudo"]
        self.assertEqual(tools, ["cp", "install", "mkdir", "mv", "mount"])
        self.assertEqual(runner.calls[-2], ["/usr/bin/findmnt", "--verify", "--tab-file", str(self.fstab)])

    def test_enable_refuses_system_partitions_without_touching_anything(self):
        self.fstab.write_text("")
        for row in (self.row(uuid="AAAA-BBBB", mountpoint="/", fstype="ext4"),
                    self.row(uuid="AAAA-BBBB", mountpoint="/boot", fstype="ext4"),
                    self.row(uuid="AAAA-BBBB", mountpoint="/home", fstype="btrfs"),
                    self.row(uuid="AAAA-BBBB", mountpoint="/boot/efi", fstype="vfat"),
                    self.row(uuid="AAAA-BBBB", mountpoint="", fstype="swap")):
            with self.subTest(row=row):
                runner = FakeRunner()
                self.assertEqual(disks.run("mount-at-boot", row["uuid"], 1000, 1000, rows=[row],
                                           runner=runner, **self.paths()), 2)
                self.assertEqual(runner.calls, [])
        self.assertEqual(self.fstab.read_text(), "")

    def test_enable_rejects_invalid_arguments_and_unknown_devices(self):
        self.fstab.write_text("")
        for uuid, uid, gid, rows in (
            ("../etc", 1000, 1000, None),
            ("1234-ABCD", "1000;id", 1000, None),
            ("1234-ABCD", 1000, -1, None),
            ("9999-9999", 1000, 1000, None),
            ("1234-ABCD", 1000, 1000, [self.row(fstype="fuseblk")]),
            ("1234-ABCD", 1000, 1000, [self.row(uuid="")]),
        ):
            with self.subTest(uuid=uuid, uid=uid, gid=gid, rows=rows):
                runner = FakeRunner()
                self.assertEqual(disks.run("mount-at-boot", uuid, uid, gid,
                                           rows=rows if rows is not None else [self.row(uuid="AAAA-BBBB")],
                                           runner=runner, **self.paths()), 2)
                self.assertEqual(runner.calls, [])

    def test_enable_never_duplicates_lines(self):
        line = disks.fstab_line("1234-ABCD", "/mnt/DATOS", "exfat", 1000, 1000)
        for text, expected in ((line + "\n", 3),
                               ("UUID=1234-ABCD /mnt/otro ext4 defaults 0 0\n", 2)):
            with self.subTest(text=text):
                self.fstab.write_text(text)
                runner = FakeRunner()
                self.assertEqual(disks.run("mount-at-boot", "1234-ABCD", 1000, 1000, rows=[self.row()],
                                           runner=runner, **self.paths()), expected)
                self.assertEqual(runner.calls, [])
                self.assertEqual(self.fstab.read_text(), text)

    def test_enable_adds_gvfs_show_to_a_line_written_before_it_existed(self):
        old = ("UUID=1234-ABCD /mnt/datos ext4 nofail,x-systemd.device-timeout=5 0 0"
               " # swayshell:1234-ABCD\n")
        text = "# propio\nUUID=FFFF-0000 /mnt/otro ext4 defaults 0 0\n" + old
        self.fstab.write_text(text)
        self.assertEqual(disks.repair_uuids(text), {"1234-ABCD"})
        runner = FakeRunner()
        with patch("builtins.input", return_value=""):
            with patch("sys.stdout", new_callable=io.StringIO) as out:
                result = disks.run("mount-at-boot", "1234-ABCD", 1000, 1000,
                                   rows=[self.row(fstype="ext4", mountpoint="/mnt/datos")],
                                   runner=runner, **self.paths())
        self.assertEqual(result, 0)
        self.assertEqual(self.fstab.read_text(), (
            "# propio\nUUID=FFFF-0000 /mnt/otro ext4 defaults 0 0\n"
            "UUID=1234-ABCD /mnt/datos ext4 nofail,x-systemd.device-timeout=5,x-gvfs-show 0 0"
            " # swayshell:1234-ABCD\n"))
        self.assertEqual(self.backup.read_text(), text)
        self.assertFalse(self.staged.exists())
        tools = [call[2].rsplit("/", 1)[-1] for call in runner.calls if call[0] == "/usr/bin/sudo"]
        self.assertEqual(tools, ["cp", "install", "mv"])
        self.assertEqual(runner.mounts, [])
        self.assertIn(disks.t("startmenu.disks_repaired", name="/mnt/datos"), out.getvalue())
        self.assertEqual(disks.repair_uuids(self.fstab.read_text()), set())
        self.assertEqual(disks.run("mount-at-boot", "1234-ABCD", 1000, 1000,
                                   rows=[self.row(fstype="ext4")], runner=FakeRunner(),
                                   **self.paths()), 3)

    def test_repair_rolls_back_when_findmnt_verification_fails(self):
        text = "UUID=1234-ABCD /mnt/datos ext4 nofail 0 0 # swayshell:1234-ABCD\n"
        self.fstab.write_text(text)
        with patch("builtins.input", return_value=""):
            result = disks.run("mount-at-boot", "1234-ABCD", 1000, 1000,
                               rows=[self.row(fstype="ext4")], runner=FakeRunner(verify_ok=False),
                               **self.paths())
        self.assertEqual(result, 1)
        self.assertEqual(self.fstab.read_text(), text)
        self.assertFalse(self.staged.exists())

    def test_enable_refuses_an_occupied_mount_point(self):
        self.fstab.write_text(f"UUID=FFFF-0000 {self.mount_root / 'DATOS'} ext4 defaults 0 0\n")
        runner = FakeRunner()
        self.assertEqual(disks.run("mount-at-boot", "1234-ABCD", 1000, 1000, rows=[self.row()],
                                   runner=runner, **self.paths()), 2)
        self.assertEqual(runner.calls, [])
        (self.mount_root / "DATOS").mkdir()
        (self.mount_root / "DATOS" / "fotos").mkdir()
        self.fstab.write_text("")
        self.assertEqual(disks.run("mount-at-boot", "1234-ABCD", 1000, 1000, rows=[self.row()],
                                   runner=runner, **self.paths()), 2)
        self.assertEqual(runner.calls, [])

    def test_enable_rolls_back_when_findmnt_verification_fails(self):
        self.fstab.write_text("UUID=FFFF-0000 /mnt/otro ext4 defaults 0 0\n")
        original = self.fstab.read_text()
        runner = FakeRunner(verify_ok=False)
        with patch("builtins.input", return_value=""):
            result = disks.run("mount-at-boot", "1234-ABCD", 1000, 1000, rows=[self.row()],
                               runner=runner, **self.paths())
        self.assertEqual(result, 1)
        self.assertEqual(self.fstab.read_text(), original)
        self.assertEqual(self.backup.read_text(), original)
        self.assertEqual(runner.mounts, [])
        self.assertFalse((self.mount_root / "DATOS").exists())
        self.assertTrue(any(call[:3] == ["/usr/bin/sudo", "--", "/usr/bin/cp"]
                            and call[-2] == str(self.backup) for call in runner.calls))
        self.assertFalse(self.staged.exists())

    def test_enable_rolls_back_when_the_mount_fails(self):
        self.fstab.write_text("")
        runner = FakeRunner(mount_ok=False)
        with patch("builtins.input", return_value=""):
            result = disks.run("mount-at-boot", "1234-ABCD", 1000, 1000, rows=[self.row()],
                               runner=runner, **self.paths())
        self.assertEqual(result, 1)
        self.assertEqual(self.fstab.read_text(), "")
        self.assertFalse((self.mount_root / "DATOS").exists())


class DisableTests(DisksLayout):
    TEXT = ("UUID=AAAA-BBBB /mnt/uno ext4 defaults 0 0 # swayshell:AAAA-BBBB\n"
            "UUID=1234-ABCD /mnt/DOS ext4 defaults 0 0\n"
            "UUID=1234-ABCD /mnt/DOS2 ext4 defaults 0 0 # swayshell:9999-9999\n"
            "# comentario suelto\n")

    def test_disable_removes_only_its_own_marked_line(self):
        self.fstab.write_text(self.TEXT)
        runner = FakeRunner()
        with patch("builtins.input", return_value=""):
            result = disks.run("unmount-at-boot", "AAAA-BBBB", 1000, 1000,
                               runner=runner, **self.paths())
        self.assertEqual(result, 0)
        self.assertEqual(self.fstab.read_text(),
                         "UUID=1234-ABCD /mnt/DOS ext4 defaults 0 0\n"
                         "UUID=1234-ABCD /mnt/DOS2 ext4 defaults 0 0 # swayshell:9999-9999\n"
                         "# comentario suelto\n")
        self.assertEqual(self.backup.read_text(), self.TEXT)
        self.assertEqual(runner.mounts, [])

    def test_disable_refuses_unmarked_or_unknown_entries(self):
        text = "UUID=1234-ABCD /mnt/DOS ext4 defaults 0 0\n"
        for uuid, expected in (("1234-ABCD", 3), ("9999-9999", 3), ("../etc", 2)):
            with self.subTest(uuid=uuid):
                self.fstab.write_text(text)
                runner = FakeRunner()
                self.assertEqual(disks.run("unmount-at-boot", uuid, 1000, 1000,
                                           runner=runner, **self.paths()), expected)
                self.assertEqual(runner.calls, [])
                self.assertEqual(self.fstab.read_text(), text)

    def test_disable_rolls_back_when_findmnt_verification_fails(self):
        text = "UUID=1234-ABCD /mnt/DOS ext4 defaults 0 0 # swayshell:1234-ABCD\n"
        self.fstab.write_text(text)
        runner = FakeRunner(verify_ok=False)
        with patch("builtins.input", return_value=""):
            result = disks.run("unmount-at-boot", "1234-ABCD", 1000, 1000,
                               runner=runner, **self.paths())
        self.assertEqual(result, 1)
        self.assertEqual(self.fstab.read_text(), text)


class MenuTests(DisksLayout):
    def test_entries_report_state_and_actionability(self):
        self.fstab.write_text("UUID=AAAA-BBBB /mnt/uno ext4 defaults 0 0 # swayshell:AAAA-BBBB\n")
        rows = [
            self.row(uuid="1234-ABCD", label="DATOS", mountpoint=""),
            self.row(uuid="AAAA-BBBB", label="uno", mountpoint="/mnt/uno"),
            self.row(uuid="9999-9999", label="raiz", mountpoint="/", fstype="ext4"),
            self.row(uuid="", label="sin", mountpoint=""),
            self.row(uuid="CCCC-DDDD", label="rar", mountpoint="", fstype="fuseblk"),
        ]
        entries = disks.entries(rows=rows, fstab=self.fstab)
        self.assertEqual([entry["status"] for entry in entries], [
            "startmenu.disks_available", "startmenu.disks_hidden_in_files", "startmenu.disks_system_partition",
            "startmenu.disks_no_uuid", "startmenu.disks_unsupported"])
        self.assertEqual([entry["actionable"] for entry in entries], [True, True, False, False, False])
        self.assertEqual([entry["repair"] for entry in entries], [False, True, False, False, False])

    def test_foreign_fstab_line_has_its_own_status(self):
        self.fstab.write_text("UUID=1234-ABCD /mnt/datos ext4 defaults 0 0\n")
        entry = disks.entries(rows=[self.row(uuid="1234-ABCD", mountpoint="")], fstab=self.fstab)[0]
        self.assertFalse(entry["actionable"])
        self.assertEqual(entry["status"], "startmenu.disks_in_fstab")

    def test_status_key_repair_wins_over_boot(self):
        self.assertEqual(disks.status_key({"enabled": True, "repair": True}), "startmenu.disks_hidden_in_files")
        self.assertEqual(disks.status_key({"enabled": True, "repair": False}), "startmenu.disks_at_boot")

    def test_run_reports_rejections_and_cancelled_prompts(self):
        self.fstab.write_text("")
        runner = FakeRunner()
        with patch("sys.stdout", new_callable=io.StringIO) as out:
            self.assertEqual(disks.run("mount-at-boot", "9999-9999", 1000, 1000, rows=[],
                                       runner=runner, **self.paths()), 2)
            self.assertIn(disks.t("startmenu.disks_rejected"), out.getvalue())
        with patch("builtins.input", return_value="n"):
            self.assertIsNone(disks.run("mount-at-boot", "1234-ABCD", 1000, 1000, rows=[self.row()],
                                        runner=runner, **self.paths()))
        self.assertEqual(runner.calls, [])
        self.assertEqual(self.fstab.read_text(), "")

    def test_run_warns_before_changing_a_linux_permissions_filesystem(self):
        self.fstab.write_text("")
        with patch("builtins.input", return_value=""):
            with patch("sys.stdout", new_callable=io.StringIO) as out:
                result = disks.run("mount-at-boot", "1234-ABCD", 1000, 1000,
                                   rows=[self.row(fstype="ext4")], runner=FakeRunner(), **self.paths())
        self.assertEqual(result, 0)
        self.assertIn(disks.t("startmenu.disks_permissions_warning"), out.getvalue())
        self.assertNotIn("uid=1000", self.fstab.read_text())


class MaintenanceTests(DisksLayout):
    @classmethod
    def setUpClass(cls):
        cls.helper = runpy.run_path(str(MODULE / "maintenance.py"))

    def test_actions_are_exposed_to_the_menu(self):
        actions = self.helper["ACTIONS"]
        self.assertEqual(actions["mount-at-boot"], "startmenu.disks_enable")
        self.assertEqual(actions["unmount-at-boot"], "startmenu.disks_disable")
        self.assertEqual(set(actions) & set(disks.ACTIONS), set(disks.ACTIONS))

    def test_execute_delegates_disk_actions_to_the_helper(self):
        execute = self.helper["execute"]
        for action in ("mount-at-boot", "unmount-at-boot"):
            with self.subTest(action=action), patch.object(disks, "run", return_value=0) as run:
                self.assertEqual(execute(action, "1234-ABCD"), 0)
                run.assert_called_once_with(action, "1234-ABCD", os.getuid(), os.getgid())

    def test_probe_lists_disks(self):
        caps = self.helper["capabilities"]
        with patch.object(disks, "entries", return_value=[{"name": "sda1"}]) as entries:
            self.assertEqual(caps()["disks"], [{"name": "sda1"}])
            entries.assert_called_once()


class InteractiveDiskTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, {"PATH": os.environ.get("PATH", os.defpath)}, clear=True))

    UNIT_COMMAND = ["/usr/bin/systemd-run", "--user", "--collect", "--expand-environment=no",
                    "-p", "Type=exec"]

    def row(self, **changes):
        return DisksLayout.row(**changes)

    def test_open_mounts_then_refreshes_and_opens_with_fixed_argv(self):
        listing = iter([[self.row()], [self.row(mountpoint="/run/media/user/My files")]])
        calls = []

        def runner(args, **kwargs):
            calls.append(args)
            self.assertNotIn("shell", kwargs)
            self.assertEqual(kwargs["timeout"], 90 if args[0] == "/usr/bin/udisksctl" else 10)
            return SimpleNamespace(returncode=0)

        self.assertEqual(disk_actions.act("open", "sda1", runner=runner,
                                          listing=lambda: next(listing)), "")
        self.assertEqual(calls, [["/usr/bin/udisksctl", "mount", "-b", "/dev/sda1"],
                                 self.UNIT_COMMAND + ["--", "/usr/bin/xdg-open", "/run/media/user/My files"]])

    def test_already_mounted_opens_without_mounting(self):
        runner = unittest.mock.Mock(return_value=SimpleNamespace(returncode=0))
        self.assertEqual(disk_actions.act("open", "sda1", runner=runner,
                                          listing=lambda: [self.row(mountpoint="/mnt/data")]), "")
        self.assertEqual(runner.call_args.args[0], self.UNIT_COMMAND + ["--", "/usr/bin/xdg-open", "/mnt/data"])
        self.assertEqual(runner.call_count, 1)
        self.assertLess(runner.call_args.kwargs["timeout"], 90)

    def test_open_forwards_only_nonempty_session_variables_without_expansion(self):
        session = {
            "WAYLAND_DISPLAY": "wayland-1", "SWAYSOCK": "/run/user/1000/sway sock",
            "DISPLAY": ":1", "XAUTHORITY": "/home/user/.Xauthority",
            "XDG_CURRENT_DESKTOP": "sway", "XDG_RUNTIME_DIR": "/run/user/1000",
            "XDG_CONFIG_HOME": "/home/user/config $literal", "XDG_DATA_HOME": "/home/user/data",
            "XDG_STATE_HOME": "/home/user/state", "XDG_CACHE_HOME": "/home/user/cache",
        }
        runner = unittest.mock.Mock(return_value=SimpleNamespace(returncode=0))
        point = "/mnt/My files $HOME;$(touch nope)"
        with patch.dict(os.environ, {**session, "UNRELATED": "excluded", "LD_PRELOAD": "excluded"}):
            self.assertEqual(disk_actions.act("open", "sda1", runner=runner,
                                              listing=lambda: [self.row(mountpoint=point)]), "")
        self.assertEqual(runner.call_args.args[0], self.UNIT_COMMAND
                         + [f"--setenv={key}={value}" for key, value in session.items()]
                         + ["--", "/usr/bin/xdg-open", point])
        self.assertNotIn("shell", runner.call_args.kwargs)
        with patch.dict(os.environ, {"DISPLAY": ""}):
            disk_actions.act("open", "sda1", runner=runner,
                             listing=lambda: [self.row(mountpoint="/mnt/data")])
        self.assertEqual(runner.call_args.args[0], self.UNIT_COMMAND + ["--", "/usr/bin/xdg-open", "/mnt/data"])

    def test_failed_user_unit_never_falls_back_to_opening_inside_the_shell(self):
        for error in (FileNotFoundError(), subprocess.TimeoutExpired("systemd-run", 10)):
            with self.subTest(error=error):
                runner = unittest.mock.Mock(side_effect=error)
                self.assertEqual(disk_actions.act("open", "sda1", runner=runner,
                                                  listing=lambda: [self.row(mountpoint="/mnt/data")]),
                                 "startmenu.disks_open_failed")
                self.assertEqual(runner.call_count, 1)
                self.assertEqual(runner.call_args.args[0][0], "/usr/bin/systemd-run")

    def test_failed_systemd_run_returncode_reports_open_failure_without_fallback(self):
        runner = unittest.mock.Mock(return_value=SimpleNamespace(returncode=1))
        self.assertEqual(disk_actions.act("open", "sda1", runner=runner,
                                          listing=lambda: [self.row(mountpoint="/mnt/data")]),
                         "startmenu.disks_open_failed")
        runner.assert_called_once_with(
            self.UNIT_COMMAND + ["--", "/usr/bin/xdg-open", "/mnt/data"],
            check=False, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, text=True, timeout=10)

    def test_thispc_ipc_executes_the_launcher_without_a_capability_probe(self):
        node = shutil.which("node")
        if node is None:
            self.skipTest("node no disponible")
        script = r"""
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const service = fs.readFileSync('shell/core/MaintenanceService.qml', 'utf8');
const shell = fs.readFileSync('shell/shell.qml', 'utf8');
function method(source, name) {
    const match = [...source.matchAll(/^\s{4,8}function (\w+)\((.*?)\): \w+ \{([\s\S]*?)^\s{4,8}\}/gm)]
        .find(match => match[1] === name);
    assert.ok(match, name);
    return `function ${name}(${match[2].replace(/:\s*\w+/g, '')}) {${match[3]}}`;
}
const notification = shell.match(/onLaunchFinished: \(success, files\) => \{([\s\S]*?)^        \}/m);
const exit = service.match(/onExited: \(code, status\) => (maintenance.launchFinished[^\n]+)/);
for (const data of [{}, {thunar: false}, {thunar: true}]) {
    const messages = [];
    const terminal = {running: false};
    let closed = 0;
    const context = vm.createContext({data, terminal, launching: false,
        sessionLockScreen: {locked: false},
        Quickshell: {screens: [{name: 'DP-1'}], env: () => '',
            execDetached: args => messages.push(args)},
        workspaceService: {focusedOutput: 'DP-1'}, panelHost: {close: () => closed++},
        I18n: {t: key => key}});
    vm.runInContext(method(service, 'launch') + '\n' + method(service, 'openComputer')
        + '\n' + method(shell, 'open'), context);
    context.sessionMaintenance = {openComputer: context.openComputer};
    context.open('thispc');
    assert.equal(closed, 1);
    assert.equal(terminal.running, true);
    assert.equal(terminal.files, true);
    assert.deepEqual(Array.from(terminal.command), ['/usr/bin/systemd-run', '--user', '--collect',
        '--expand-environment=no', '-p', 'Type=exec', '--', '/usr/bin/thunar', 'computer:///']);
    assert.ok(notification, 'session launch failures must notify the user');
    assert.ok(exit);
    context.maintenance = {launchFinished: vm.runInContext(
        `(success, files) => {${notification[1]}}`, context)};
    context.files = terminal.files;
    const onExited = vm.runInContext(`(code, status) => ${exit[1]}`, context);
    onExited(0, 0);
    assert.equal(messages.length, 0);
    onExited(1, 0); // Type=exec reports a missing Thunar executable as failure.
    assert.equal(messages.length, 1);
    assert.deepEqual(Array.from(messages[0]), ['/usr/bin/notify-send', '--',
        'startmenu.this_pc', 'startmenu.files_failed']);
}
"""
        subprocess.run([node, "-e", script], cwd=ROOT, check=True, timeout=10)  # noqa: S603

    def test_unmount_uses_session_authorization(self):
        runner = unittest.mock.Mock(return_value=SimpleNamespace(returncode=0))
        self.assertEqual(disk_actions.act("unmount", "sda1", runner=runner,
                                          listing=lambda: [self.row(mountpoint="/mnt/data")]), "")
        self.assertEqual(runner.call_args.args[0], ["/usr/bin/udisksctl", "unmount", "-b", "/dev/sda1"])
        self.assertEqual(runner.call_args.kwargs["timeout"], 90)

    def test_rejects_unlisted_ambiguous_system_and_injected_devices(self):
        runner = unittest.mock.Mock()
        for name, rows in (("../sda1", [self.row()]), ("sda1;id", [self.row()]),
                           ("--help", []), ("sdb1", [self.row()]),
                           ("sda1", [self.row(), self.row()]), ("sda1", [self.row(mountpoint="/")])):
            with self.subTest(name=name, rows=rows):
                self.assertEqual(disk_actions.act("open", name, runner=runner, listing=lambda: rows),
                                 "startmenu.disks_rejected")
        runner.assert_not_called()

    def test_failures_do_not_open_and_have_readable_messages(self):
        for action, point, expected in (("open", "", "mount_failed"),
                                         ("open", "/mnt/data", "open_failed"),
                                         ("unmount", "/mnt/data", "unmount_failed"),
                                         ("unmount", "", "not_mounted")):
            with self.subTest(action=action, point=point):
                runner = unittest.mock.Mock(return_value=SimpleNamespace(returncode=1))
                error = disk_actions.act(action, "sda1", runner=runner,
                                         listing=lambda: [self.row(mountpoint=point)])
                self.assertEqual(error, "startmenu.disks_" + expected)
                self.assertLessEqual(runner.call_count, 1)
                for language in ("en", "es"):
                    self.assertIn(error, json.loads((ROOT / f"i18n/{language}.json").read_text()))

    def test_mount_does_not_trust_output_or_disappearing_device(self):
        for refreshed in ([], [self.row(uuid="9999-AAAA", mountpoint="/mnt/data")],
                          [self.row(mountpoint="relative")], [self.row(mountpoint="/mnt/x\ny")],
                          [self.row(mountpoint="/")]):
            listing = iter([[self.row()], refreshed])
            runner = unittest.mock.Mock(return_value=SimpleNamespace(returncode=0, stdout="malicious"))
            self.assertEqual(disk_actions.act("open", "sda1", runner=runner,
                                              listing=lambda: next(listing)), "startmenu.disks_mount_failed")
            self.assertEqual(runner.call_count, 1)

    def test_process_errors_are_reported(self):
        runner = unittest.mock.Mock(side_effect=OSError("unavailable"))
        self.assertEqual(disk_actions.act("open", "sda1", runner=runner,
                                          listing=lambda: [self.row()]), "startmenu.disks_open_failed")


class StagedVerificationTests(DisksLayout):
    def test_failed_backup_or_restore_never_claims_successful_rollback(self):
        self.fstab.write_text("# original\n")
        for fail_backup in (True, False):
            runner = FakeRunner(mount_ok=False)

            def run(args, **kwargs):
                if "/usr/bin/cp" in args and (fail_backup or args[-2] == str(self.backup)):
                    return SimpleNamespace(returncode=1)
                return runner(args, **kwargs)

            with patch("builtins.input", return_value=""), patch("sys.stdout", new_callable=io.StringIO) as out:
                self.assertEqual(disks.run(disks.MOUNT_AT_BOOT, "1234-ABCD", 1000, 1000,
                                           rows=[self.row()], runner=run, **self.paths()), 5 if fail_backup else 4)
            key = "startmenu.disks_backup_failed" if fail_backup else "startmenu.disks_restore_failed"
            self.assertIn(disks.t(key), out.getvalue())
            if fail_backup:
                self.assertEqual(self.fstab.read_text(), "# original\n")
            else:
                self.assertEqual(self.backup.read_text(), "# original\n")
                self.assertIn("UUID=1234-ABCD", self.fstab.read_text())
            self.assertFalse(self.staged.exists())
            if fail_backup:
                self.assertNotIn(disks.t("startmenu.disks_restore_failed"), out.getvalue())
            self.assertNotIn(disks.t("startmenu.disks_rolled_back"), out.getvalue())

    def test_both_actions_verify_before_replacing_fstab(self):
        for action in disks.ACTIONS:
            self.fstab.write_text("" if action == disks.MOUNT_AT_BOOT else
                                  disks.fstab_line("1234-ABCD", "/mnt/data", "exfat", 1000, 1000) + "\n")
            runner = FakeRunner()
            with patch("builtins.input", return_value=""):
                self.assertEqual(disks.run(action, "1234-ABCD", 1000, 1000, rows=[self.row()],
                                           runner=runner, **self.paths()), 0)
            verify = runner.calls.index(disks.verify_step(self.staged))
            replace = next(i for i, call in enumerate(runner.calls) if "/usr/bin/mv" in call)
            self.assertLess(verify, replace)
            if action == disks.MOUNT_AT_BOOT:
                mkdir = next(i for i, call in enumerate(runner.calls) if disks.MKDIR in call)
                self.assertLess(mkdir, verify)

    def test_invalid_staged_fstab_never_replaces_the_original(self):
        self.fstab.write_text("# original\n")
        runner = FakeRunner(verify_ok=False)
        with patch("builtins.input", return_value=""):
            self.assertEqual(disks.run(disks.MOUNT_AT_BOOT, "1234-ABCD", 1000, 1000,
                                       rows=[self.row()], runner=runner, **self.paths()), 1)
        self.assertFalse(any("/usr/bin/mv" in call for call in runner.calls))
        self.assertEqual(self.fstab.read_text(), "# original\n")

    def test_failures_after_backup_clean_staging_and_only_created_directories(self):
        for action in disks.ACTIONS:
            for existing_point in (False, True):
                for failing_tool in (disks.INSTALL, disks.MKDIR, disks.FINDMNT, disks.MV, disks.MOUNT):
                    if action == disks.REMOVE_AT_BOOT and failing_tool in (disks.MKDIR, disks.MOUNT):
                        continue
                    if existing_point and failing_tool == disks.MKDIR:
                        continue
                    with self.subTest(action=action, existing=existing_point, failing=failing_tool):
                        point = self.mount_root / "DATOS"
                        if existing_point:
                            point.mkdir(exist_ok=True)
                        text = "# original\n" if action == disks.MOUNT_AT_BOOT else (
                            disks.fstab_line("1234-ABCD", str(point), "exfat", 1000, 1000) + "\n")
                        self.fstab.write_text(text)
                        runner = FakeRunner()

                        def run(args, **kwargs):
                            if failing_tool in args:
                                if failing_tool == disks.INSTALL:
                                    self.staged.write_text("partial write")
                                return SimpleNamespace(returncode=1)
                            return runner(args, **kwargs)

                        with patch("builtins.input", return_value=""):
                            self.assertEqual(disks.run(action, "1234-ABCD", 1000, 1000,
                                                       rows=[self.row()], runner=run, **self.paths()), 1)
                        self.assertEqual(self.fstab.read_text(), text)
                        self.assertFalse(self.staged.exists())
                        self.assertEqual(point.exists(), existing_point)
                        if existing_point:
                            point.rmdir()

    def test_symlink_mountpoint_is_rejected(self):
        self.fstab.write_text("")
        (self.mount_root / "DATOS").symlink_to(self.directory, target_is_directory=True)
        runner = FakeRunner()
        self.assertEqual(disks.run(disks.MOUNT_AT_BOOT, "1234-ABCD", 1000, 1000,
                                   rows=[self.row()], runner=runner, **self.paths()), 2)
        self.assertEqual(runner.calls, [])


if __name__ == "__main__":
    unittest.main()
