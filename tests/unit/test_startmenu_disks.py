"""Pruebas de «Discos»: generación de líneas, validaciones, escritura marcada y rollback."""

import io
import json
import os
import re
import runpy
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import unittest
import warnings
from pathlib import Path
from types import SimpleNamespace
from typing import ClassVar
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tests.unit import profile_env  # noqa: F401 - throwaway profile

MODULE = ROOT / "shell/modules/startmenu"
sys.path.insert(0, str(MODULE))
import disk_actions
import disks
from swayshell import ownership
from swayshell.i18n import using_language

REQUIRED_KEYS = (
    "startmenu.disks", "startmenu.disks_enable", "startmenu.disks_disable", "startmenu.disks_at_boot",
    "startmenu.disks_available", "startmenu.disks_system_partition", "startmenu.disks_no_uuid",
    "startmenu.disks_unsupported", "startmenu.disks_empty", "startmenu.disks_permissions_warning",
    "startmenu.disks_enabled", "startmenu.disks_disabled", "startmenu.disks_already",
    "startmenu.disks_not_enabled", "startmenu.disks_rejected", "startmenu.disks_failed",
    "startmenu.disks_rolled_back", "startmenu.source_fstab", "startmenu.disks_repair",
    "startmenu.disks_repaired", "startmenu.disks_hidden_in_files", "startmenu.disks_in_fstab",
    "startmenu.disks_mnt_link", "startmenu.disks_mnt_missing", "startmenu.disks_point_busy",
    "startmenu.disks_point_unreadable", "startmenu.disks_mnt_link_unchanged", "startmenu.disks_mnt_absent",
    "startmenu.disks_fstab_changed", "startmenu.disks_cleanup_failed",
    "startmenu.disks_fstab_changed_cleanup_failed", "startmenu.disks_ntfs_hibernated",
    "startmenu.disks_ntfs_unclean", "startmenu.disks_ntfs_mounted", "startmenu.disks_ntfs_unchecked",
    "startmenu.disks_ntfs_no_driver", "startmenu.disks_ntfs_windows_warning",
    "startmenu.disks_ntfs_hibernate_warning", "startmenu.disks_ntfs_confirm",
)


class FakeRunner:
    """Ejecuta los pasos de disco sobre un directorio temporal, sin privilegios y sin shell."""

    def __init__(self, verify_ok=True, mount_ok=True, probe_code=0):
        self.calls = []
        self.mounts = []
        self.started = []
        self.verify_ok = verify_ok
        self.mount_ok = mount_ok
        self.probe_code = probe_code

    def __call__(self, args, check=False, input=None, **kwargs):
        self.calls.append(list(args))
        argv = args[2:] if args[0] == "/usr/bin/sudo" else list(args)
        tool = argv[0].rsplit("/", 1)[-1]
        if tool == "cp":
            shutil.copyfile(argv[-2], argv[-1])
            return SimpleNamespace(returncode=0)
        if tool == "install":
            Path(argv[-1]).write_bytes(input or b"")
            return SimpleNamespace(returncode=0)
        if tool == "python3":
            # El comando de reemplazo (comparar y sustituir) se ejecuta de verdad, sobre los temporales.
            return subprocess.run(  # noqa: S603 - fixed python3 replace script on the test's temp files
                argv, input=input, check=False, capture_output=True, timeout=30)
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
        if tool == "systemd-escape":
            return SimpleNamespace(returncode=0, stdout="mnt-DATOS.mount\n")
        if tool == "systemctl":
            if argv[1] == "start":
                self.started.append(argv[2])
                return SimpleNamespace(returncode=0 if self.mount_ok else 1)
            return SimpleNamespace(returncode=0)
        if tool == "findmnt":
            return SimpleNamespace(returncode=0 if self.verify_ok else 1)
        if tool == "ntfs-3g.probe":
            return SimpleNamespace(returncode=self.probe_code)
        if tool == "notify-send":
            return SimpleNamespace(returncode=0)
        raise AssertionError(f"unexpected command: {args}")


def layout_base():
    """Carpeta donde crear los árboles de prueba: real y sin espacios, como /mnt.

    TMPDIR puede pasar por un enlace (el producto rechaza un punto de montaje así) o llevar espacios
    (fstab, /proc/self/mounts y semanage separan los campos con ellos). Las rutas que admite el
    producto, /mnt/<nombre>, no tienen ninguna de las dos cosas.
    """
    base = os.path.realpath(tempfile.gettempdir())
    if any(map(str.isspace, base)):
        return os.path.realpath("/tmp")  # noqa: S108 - dentro se crea una carpeta privada (0700)
    return base


class DisksLayout(unittest.TestCase):
    temporary_suffix = ""

    def setUp(self):
        self.enterContext(patch("sys.stdin.isatty", return_value=True))
        self.enterContext(patch("sys.stdout", new_callable=io.StringIO))
        self.directory = Path(self.enterContext(
            tempfile.TemporaryDirectory(suffix=self.temporary_suffix, dir=layout_base())))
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
        for value in ("ext4", "btrfs", "xfs", "ntfs", "ntfs3", "exfat", "vfat"):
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
        self.assertEqual(tools, ["cp", "install", "mkdir", "python3", "mount"])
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
        with (patch("builtins.input", return_value=""),
              patch("sys.stdout", new_callable=io.StringIO) as out):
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
        self.assertEqual(tools, ["cp", "install", "python3"])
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
        with patch("sys.stdout", new_callable=io.StringIO) as out:
            self.assertEqual(disks.run("mount-at-boot", "1234-ABCD", 1000, 1000, rows=[self.row()],
                                       runner=runner, **self.paths()), disks.POINT_BUSY)
        self.assertIn(disks.t("startmenu.disks_point_busy", name=str(self.mount_root / "DATOS")), out.getvalue())
        self.assertEqual(runner.calls, [])

    def test_an_unreadable_mount_point_is_not_reported_as_occupied(self):
        self.fstab.write_text("")
        point = self.mount_root / "DATOS"
        point.mkdir()
        runner = FakeRunner()
        # Una carpeta que no se puede listar no se da por vacía, pero tampoco por ocupada.
        for language in ("es", "en"):
            with self.subTest(language=language), using_language(language), \
                    patch.object(disks.Path, "iterdir", side_effect=PermissionError), \
                    patch("sys.stdout", new_callable=io.StringIO) as out:
                self.assertEqual(disks.run(disks.MOUNT_AT_BOOT, "1234-ABCD", 1000, 1000, rows=[self.row()],
                                           runner=runner, **self.paths()), disks.POINT_UNREADABLE)
                self.assertEqual(out.getvalue().strip(),
                                 disks.t("startmenu.disks_point_unreadable", name=str(point)))
                self.assertNotEqual(out.getvalue().strip(),
                                    disks.t("startmenu.disks_point_busy", name=str(point)))
        self.assertEqual(runner.calls, [])
        self.assertEqual(self.fstab.read_text(), "")

    def test_a_mount_point_whose_stat_fails_is_not_taken_for_missing(self):
        self.fstab.write_text("")
        point = self.mount_root / "DATOS"
        point.mkdir()
        runner = FakeRunner()
        real_lstat = disks.Path.lstat

        def lstat(path, *args, **kwargs):
            if path == point:
                raise PermissionError(13, "Permission denied")
            return real_lstat(path, *args, **kwargs)

        # Si no se puede ni consultar la carpeta no se propone crearla: se avisa de que no se lee.
        for language in ("es", "en"):
            with self.subTest(language=language), using_language(language), \
                    patch.object(disks.Path, "lstat", lstat), \
                    patch("sys.stdout", new_callable=io.StringIO) as out:
                self.assertEqual(disks.run(disks.MOUNT_AT_BOOT, "1234-ABCD", 1000, 1000, rows=[self.row()],
                                           runner=runner, **self.paths()), disks.POINT_UNREADABLE)
                self.assertEqual(out.getvalue().strip(),
                                 disks.t("startmenu.disks_point_unreadable", name=str(point)))
        self.assertEqual(runner.calls, [])
        self.assertEqual(self.fstab.read_text(), "")

    def test_only_an_attempted_action_says_that_nothing_was_changed(self):
        for language, phrase in (("es", "no se ha cambiado nada"), ("en", "nothing was changed")):
            with self.subTest(language=language), using_language(language):
                # Estado fijo de la fila y motivo para desactivar Abrir y Desmontar.
                self.assertNotIn(phrase, disks.t("startmenu.disks_mnt_link").lower())
                # Respuesta de «montar al iniciar».
                self.assertIn(phrase, disks.t("startmenu.disks_mnt_link_unchanged").lower())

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
        # fstab no se llegó a reemplazar: no hay nada que restaurar (restaurar pisaría ediciones ajenas).
        self.assertFalse(any(disks.RESTORE_SCRIPT in call for call in runner.calls))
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
        # systemd debe olvidar la unidad .mount generada para la línea retirada.
        self.assertEqual(runner.calls[-1], ["/usr/bin/sudo", "--", "/usr/bin/systemctl", "daemon-reload"])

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
        with (patch("builtins.input", return_value=""),
              patch("sys.stdout", new_callable=io.StringIO) as out):
            result = disks.run("mount-at-boot", "1234-ABCD", 1000, 1000,
                               rows=[self.row(fstype="ext4")], runner=FakeRunner(), **self.paths())
        self.assertEqual(result, 0)
        self.assertIn(disks.t("startmenu.disks_permissions_warning"), out.getvalue())
        self.assertNotIn("uid=1000", self.fstab.read_text())


class NtfsTests(DisksLayout):
    """lsblk llama «ntfs» a estos discos; se montan con ntfs-3g, sin forzar nada."""

    UUID = "01D9A1B2C3D4E5F6"
    PROBE: ClassVar = ["/usr/bin/sudo", "--", "/usr/bin/ntfs-3g.probe", "--readwrite",
                       "/dev/disk/by-uuid/01D9A1B2C3D4E5F6"]
    RELOAD: ClassVar = ["/usr/bin/sudo", "--", "/usr/bin/systemctl", "daemon-reload"]
    START: ClassVar = ["/usr/bin/sudo", "--", "/usr/bin/systemctl", "start", "mnt-DATOS.mount"]

    def setUp(self):
        super().setUp()
        self.fstab.write_text("")
        self.ready = self.enterContext(patch.object(disks, "ntfs_ready", return_value=True))

    def ntfs(self, **changes):
        return self.row(**{"uuid": self.UUID, "fstype": "ntfs", **changes})

    def escape(self):
        return ["/usr/bin/systemd-escape", "--path", "--suffix=mount", str(self.mount_root / "DATOS")]

    def enable(self, runner, row=None, answer="s"):
        with (patch("builtins.input", return_value=answer),
              patch("sys.stdout", new_callable=io.StringIO) as out):
            code = disks.run("mount-at-boot", self.UUID, 1000, 1001, rows=[row or self.ntfs()],
                             runner=runner, **self.paths())
        return code, out.getvalue()

    def assert_untouched(self):
        self.assertEqual(self.fstab.read_text(), "")
        self.assertFalse(self.backup.exists())
        self.assertEqual(list(self.mount_root.iterdir()), [])

    def test_the_menu_offers_an_ntfs_disk(self):
        entry, = disks.entries(rows=[self.ntfs()], fstab=self.fstab, mount_root=self.mount_root)
        self.assertEqual((entry["status"], entry["actionable"]), ("startmenu.disks_available", True))

    def test_the_line_is_safe_and_never_forces(self):
        options = disks.mount_options("ntfs", 1000, 1001).split(",")
        self.assertEqual(options, ["nofail", "x-systemd.device-timeout=5", "x-gvfs-show", "uid=1000",
                                   "gid=1001", "umask=022", "nosuid", "nodev", "norecover", "windows_names"])
        self.assertFalse({"force", "recover", "remove_hiberfile"} & set(options))

    def test_a_clean_disk_is_probed_first_then_enabled(self):
        runner = FakeRunner()
        code, output = self.enable(runner)
        self.assertEqual(code, 0)
        self.assertEqual(runner.calls[:2], [self.escape(), self.PROBE])
        self.assertEqual(runner.calls[-2:], [self.RELOAD, self.START])
        for command in (self.PROBE, self.RELOAD, self.START):
            self.assertIn(shlex.join(command), output)
        point = self.mount_root / "DATOS"
        self.assertEqual((runner.started, runner.mounts), (["mnt-DATOS.mount"], []))
        self.assertEqual(self.fstab.read_text(), disks.fstab_line(self.UUID, str(point), "ntfs", 1000, 1001) + "\n")

    def test_an_unsafe_disk_changes_nothing_and_says_what_to_do(self):
        for exit_code, code, key in (
                (14, disks.NTFS_HIBERNATED, "startmenu.disks_ntfs_hibernated"),
                (15, disks.NTFS_UNCLEAN, "startmenu.disks_ntfs_unclean"),
                (16, disks.NTFS_MOUNTED, "startmenu.disks_ntfs_mounted"),
                (1, disks.NTFS_UNCHECKED, "startmenu.disks_ntfs_unchecked"),
                (13, disks.NTFS_UNCHECKED, "startmenu.disks_ntfs_unchecked")):
            with self.subTest(exit_code=exit_code):
                runner = FakeRunner(probe_code=exit_code)
                result, output = self.enable(runner)
                self.assertEqual(result, code)
                self.assertIn(disks.t(key), output)
                self.assertEqual(runner.calls, [self.escape(), self.PROBE])
                self.assert_untouched()

    def test_a_probe_that_cannot_run_changes_nothing(self):
        escaped = SimpleNamespace(returncode=0, stdout="mnt-DATOS.mount\n")
        runner = unittest.mock.Mock(side_effect=[escaped, OSError()])
        result, _ = self.enable(runner)
        self.assertEqual(result, disks.NTFS_UNCHECKED)
        self.assertEqual(runner.call_count, 2)
        self.assert_untouched()

    def test_without_a_unit_name_nothing_is_changed(self):
        for outcome in (OSError(), SimpleNamespace(returncode=1, stdout=""),
                        SimpleNamespace(returncode=0, stdout="")):
            with self.subTest(outcome=outcome):
                runner = unittest.mock.Mock(side_effect=[outcome])
                self.assertEqual(self.enable(runner)[0], 1)
                self.assertEqual(runner.call_count, 1)
                self.assert_untouched()

    def test_a_failed_reload_or_start_restores_fstab_and_reloads(self):
        for failing in (self.RELOAD, self.START):
            with self.subTest(failing=failing[-1]):
                runner, pending = FakeRunner(), [failing]

                def run(args, *, runner=runner, pending=pending, **kwargs):
                    result = runner(args, **kwargs)
                    if args in pending:
                        pending.remove(args)
                        return SimpleNamespace(returncode=1)
                    return result

                self.assertEqual(self.enable(run)[0], 1)
                self.assertEqual(self.fstab.read_text(), "")
                self.assertEqual(list(self.mount_root.iterdir()), [])
                self.assertEqual(runner.calls[-1], self.RELOAD)

    def test_only_an_explicit_yes_accepts(self):
        for answer in ("", "  ", "n", "x"):
            with self.subTest(answer=answer):
                runner = FakeRunner()
                self.assertIsNone(self.enable(runner, answer=answer)[0])
                self.assertEqual(runner.calls, [self.escape()])
                self.assert_untouched()
        for answer in ("s", "si", "Sí", "y", "YES"):
            with self.subTest(answer=answer), patch("builtins.input", return_value=answer):
                self.assertTrue(disks.confirm_yes("startmenu.disks_ntfs_confirm"))

    def test_nothing_runs_before_the_confirmation(self):
        runner = FakeRunner()
        with patch("builtins.input", return_value="n"):
            self.assertIsNone(disks.run("mount-at-boot", self.UUID, 1000, 1000, rows=[self.ntfs()],
                                        runner=runner, **self.paths()))
        self.assertEqual(runner.calls, [self.escape()])  # Sin privilegios: solo da el nombre.
        self.assert_untouched()

    def test_a_mounted_disk_or_missing_support_stops_before_the_terminal_steps(self):
        for ready, row, code, key in (
                (True, self.ntfs(mountpoint="/run/media/user/DATOS"), disks.NTFS_MOUNTED,
                 "startmenu.disks_ntfs_mounted"),
                (False, self.ntfs(), disks.NTFS_NO_DRIVER, "startmenu.disks_ntfs_no_driver")):
            with self.subTest(code=code):
                self.ready.return_value = ready
                runner = FakeRunner()
                result, output = self.enable(runner, row)
                self.assertEqual(result, code)
                self.assertIn(disks.t(key), output)
                self.assertEqual(runner.calls, [])
                self.assert_untouched()

    def test_system_and_already_configured_partitions_stay_rejected(self):
        for point in ("/", "/home", "/var/log", "/boot"):
            with self.subTest(point=point):
                runner = FakeRunner()
                self.assertEqual(self.enable(runner, self.ntfs(mountpoint=point))[0], 2)
                self.assertEqual(runner.calls, [])
        foreign = f"UUID={self.UUID} /mnt/otro ntfs-3g defaults 0 0\n"
        self.fstab.write_text(foreign)
        runner = FakeRunner()
        self.assertEqual(self.enable(runner)[0], 2)
        self.assertEqual((runner.calls, self.fstab.read_text()), ([], foreign))

    def test_a_hostile_label_cannot_add_fields_or_options(self):
        runner = FakeRunner()
        label = "../x,suid,force 0 0\nUUID=1 / ext4;$(id)"
        self.assertEqual(self.enable(runner, self.ntfs(label=label))[0], 0)
        lines = self.fstab.read_text().splitlines()
        self.assertEqual(len(lines), 1)
        self.assertEqual(Path(lines[0].split()[1]).parent, self.mount_root)
        self.assertEqual(lines[0].split()[3], disks.mount_options("ntfs", 1000, 1001))

    def test_the_messages_tell_what_to_do_in_windows(self):
        for language in ("es", "en"):
            catalog = json.loads((ROOT / f"i18n/{language}.json").read_text(encoding="utf-8"))
            for key in ("startmenu.disks_ntfs_hibernated", "startmenu.disks_ntfs_unclean"):
                with self.subTest(language=language, key=key):
                    self.assertIn("Windows", catalog[key])

    def test_the_windows_recovery_partition_is_never_offered(self):
        for parttype in ("de94bba4-06d1-4d40-a16a-bfd50179d6ac", "DE94BBA4-06D1-4D40-A16A-BFD50179D6AC", "0x27"):
            with self.subTest(parttype=parttype):
                row = self.ntfs(parttype=parttype)
                entry, = disks.entries(rows=[row], fstab=self.fstab, mount_root=self.mount_root)
                self.assertEqual((entry["status"], entry["actionable"]),
                                 ("startmenu.disks_system_partition", False))
                runner = FakeRunner()
                self.assertEqual(self.enable(runner, row)[0], 2)
                self.assertEqual(runner.calls, [])
                self.assert_untouched()

    def test_lsblk_is_asked_for_the_partition_type(self):
        self.assertIn("PARTTYPE", disks.LSBLK_FIELDS.split(","))
        row, = disks.parse_lsblk({"blockdevices": [{"name": "sda4", "type": "part", "parttype": "0x27"}]})
        self.assertEqual(row["parttype"], "0x27")

    def test_the_windows_and_hibernation_warnings_come_before_the_question(self):
        shown = []
        with patch("sys.stdout", new_callable=io.StringIO) as out, \
                patch("builtins.input", side_effect=lambda *_: shown.append(out.getvalue()) or "n"):
            disks.run("mount-at-boot", self.UUID, 1000, 1000, rows=[self.ntfs()], runner=FakeRunner(),
                      **self.paths())
        for key in ("startmenu.disks_ntfs_windows_warning", "startmenu.disks_ntfs_hibernate_warning"):
            with self.subTest(key=key):
                self.assertIn(disks.t(key), shown[0])

    def test_other_filesystems_do_not_get_the_windows_warnings(self):
        with patch("sys.stdout", new_callable=io.StringIO) as out, patch("builtins.input", return_value="n"):
            disks.run("mount-at-boot", "1234-ABCD", 1000, 1000, rows=[self.row()], runner=FakeRunner(),
                      **self.paths())
        self.assertNotIn(disks.t("startmenu.disks_ntfs_windows_warning"), out.getvalue())
        self.assertNotIn(disks.t("startmenu.disks_ntfs_hibernate_warning"), out.getvalue())

    def test_the_warnings_name_the_risk_in_both_languages(self):
        for language in ("es", "en"):
            catalog = json.loads((ROOT / f"i18n/{language}.json").read_text(encoding="utf-8"))
            with self.subTest(language=language):
                self.assertIn("C:", catalog["startmenu.disks_ntfs_windows_warning"])
                self.assertIn("Windows", catalog["startmenu.disks_ntfs_windows_warning"])
                self.assertIn("Windows", catalog["startmenu.disks_ntfs_hibernate_warning"])


class FindmntRunner(FakeRunner):
    """findmnt como el real: falla con un UUID que no está (aun con nofail) o con una línea incompleta."""

    def __init__(self, present, **kwargs):
        super().__init__(**kwargs)
        self.present = present
        self.verified = []

    def __call__(self, args, check=False, input=None, **kwargs):
        if args[0] != disks.FINDMNT:
            return super().__call__(args, check=check, input=input, **kwargs)
        self.calls.append(list(args))
        self.verified.append(Path(args[-1]))
        lines = [line.split() for line in Path(args[-1]).read_text().splitlines()]
        bad = any(fields and not fields[0].startswith("#")
                  and (len(fields) < 4 or fields[0].removeprefix("UUID=") not in self.present)
                  for fields in lines)
        return SimpleNamespace(returncode=int(bad))


class AbsentDiskTests(DisksLayout):
    """Un disco desenchufado con su línea en fstab no impide activar o quitar otro."""

    ABSENT = "UUID=DEAD-BEEF /mnt/usb exfat nofail 0 0 # swayshell:DEAD-BEEF\n"

    def setUp(self):
        super().setUp()
        self.dev = self.directory / "dev"
        (self.dev / "by-uuid").mkdir(parents=True)
        (self.dev / "by-uuid" / "1234-ABCD").touch()
        self.enterContext(patch.object(disks, "DEV_DISK", self.dev))

    def change(self, action, runner):
        with patch("builtins.input", return_value=""), patch("sys.stdout", new_callable=io.StringIO):
            return disks.run(action, "1234-ABCD", 1000, 1000, rows=[self.row()], runner=runner, **self.paths())

    def test_another_disk_can_be_enabled_and_removed(self):
        self.fstab.write_text(self.ABSENT)
        runner = FindmntRunner({"1234-ABCD"})
        self.assertEqual(self.change(disks.MOUNT_AT_BOOT, runner), 0)
        self.assertIn(self.ABSENT, self.fstab.read_text())
        self.assertIn("UUID=1234-ABCD", self.fstab.read_text())
        self.assertEqual(self.change(disks.REMOVE_AT_BOOT, runner), 0)
        self.assertEqual(self.fstab.read_text(), self.ABSENT)
        # Las copias sin las líneas ausentes son temporales y no quedan.
        temporary = [path for path in runner.verified if path not in (self.staged, self.fstab)]
        self.assertTrue(temporary)
        self.assertFalse(any(path.exists() for path in temporary))

    def test_real_errors_are_still_rejected(self):
        for name, text, present in (
                ("required disk", "UUID=DEAD-BEEF /mnt/usb exfat defaults 0 0\n", {"1234-ABCD"}),
                ("incomplete line", "UUID=DEAD-BEEF /mnt/usb nofail\n", {"1234-ABCD"}),
                ("bad number", "UUID=DEAD-BEEF /mnt/usb exfat nofail x 0\n", {"1234-ABCD"}),
                ("new line", self.ABSENT, set())):
            with self.subTest(case=name):
                self.fstab.write_text(text)
                self.assertEqual(self.change(disks.MOUNT_AT_BOOT, FindmntRunner(present)), 1)
                self.assertEqual(self.fstab.read_text(), text)

    def test_only_unplugged_optional_sources_are_left_out(self):
        (self.dev / "by-label").mkdir()
        (self.dev / "by-label" / "My\\x20Disk").touch()
        text = ("LABEL=My\\040Disk /mnt/a ext4 nofail 0 0\n"
                "LABEL=Gone /mnt/b ext4 nofail 0 0\n"
                "PARTUUID=0000-01 /mnt/c ext4 noauto 0 0\n"
                "/dev/swayshell-no-such-disk none swap nofail 0 0\n"
                "/dev/null /mnt/d ext4 nofail 0 0\n"
                "UUID=1234-ABCD /mnt/e ext4 nofail 0 0\n"
                "UUID=DEAD-BEEF /mnt/f ext4 defaults 0 0\n"
                "tmpfs /mnt/g tmpfs nofail 0 0\n")
        self.assertEqual(disks.absent_sources(text),
                         {"LABEL=Gone", "PARTUUID=0000-01", "/dev/swayshell-no-such-disk"})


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
        # No program of this machine is asked anything: not flatpak, whose answer depends on the profile, and
        # not git, which the update check runs through shell_update.available (faked below).
        asked, looked_up = [], []

        def available(path):
            looked_up.append(path)
            return False

        with patch.dict(caps.__globals__, {
            "manager": lambda: "", "distribution": lambda: "", "available": available,
            "probe": lambda *args, **_kwargs: asked.append(args) or "",
            "flathub_scope": lambda: None, "package_context": lambda _installing: None,
        }), patch.object(disks, "entries", return_value=[{"name": "sda1"}]) as entries, \
                patch.object(caps.__globals__["shell_update"], "available", return_value=False) as update:
            self.assertEqual(caps()["disks"], [{"name": "sda1"}])
            entries.assert_called_once()
            update.assert_called_once()
        flatpak = caps.__globals__["FLATPAK"]
        # The probe did look for flatpak, and was told it is not there: nothing asked it anything.
        self.assertIn(flatpak, looked_up)
        self.assertNotIn(flatpak, [args[0] for args in asked])


class InteractiveDiskTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, {"PATH": os.environ.get("PATH", os.defpath)}, clear=True))

    UNIT_COMMAND: ClassVar[list[str]] = ["/usr/bin/systemd-run", "--user", "--collect", "--expand-environment=no",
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
        Quickshell: {screens: [{name: 'DP-1'}], env: () => '', shellPath: path => '/shell/' + path,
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
        '--expand-environment=no', '-p', 'Type=exec', '-p', 'ExitType=cgroup', '--', '/usr/bin/python3', '-B',
        '/shell/../scripts/gtk-appearance.py', 'files', 'computer:///']);
    assert.ok(notification, 'session launch failures must notify the user');
    assert.ok(exit);
    context.maintenance = {launchFinished: vm.runInContext(
        `(success, files) => {${notification[1]}}`, context)};
    context.files = terminal.files;
    const onExited = vm.runInContext(`(code, status) => ${exit[1]}`, context);
    onExited(0, 0);
    assert.equal(messages.length, 0);
    onExited(1, 0); // a user unit that cannot start is a failure.
    assert.equal(messages.length, 1);
    assert.deepEqual(Array.from(messages[0]), ['/usr/bin/notify-send', '--',
        'startmenu.this_pc', 'startmenu.files_failed']);
}
"""
        subprocess.run([node, "-e", script], cwd=ROOT, check=True, timeout=10)  # noqa: S603 - resolved node, script built by this test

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
                self.assertEqual(disk_actions.act("open", name, runner=runner, listing=lambda *, rows=rows: rows),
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
                                         listing=lambda *, point=point: [self.row(mountpoint=point)])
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
                                              listing=lambda *, listing=listing: next(listing)),
                             "startmenu.disks_mount_failed")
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

            def run(args, *, fail_backup=fail_backup, runner=runner, **kwargs):
                if disks.RESTORE_SCRIPT in args or (fail_backup and "/usr/bin/cp" in args):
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

    def changed_scenarios(self):
        """(nombre, acción, texto de fstab, fila): activar, reparar la línea sin x-gvfs-show y desactivar."""
        old = ("UUID=1234-ABCD /mnt/datos ext4 nofail,x-systemd.device-timeout=5 0 0"
               " # swayshell:1234-ABCD\n")
        line = disks.fstab_line("1234-ABCD", "/mnt/DATOS", "exfat", 1000, 1000) + "\n"
        return (("enable", disks.MOUNT_AT_BOOT, "# original\n", self.row()),
                ("repair", disks.MOUNT_AT_BOOT, "# propio\n" + old,
                 self.row(fstype="ext4", mountpoint="/mnt/datos")),
                ("disable", disks.REMOVE_AT_BOOT, line, self.row()))

    def run_changed(self, action, row, edit_after):
        """Ejecuta la acción editando fstab a mano al terminar «edit_after» ('wait' o una herramienta)."""
        runner = FakeRunner()

        def edit():
            self.fstab.write_text(self.fstab.read_text() + "# editado a mano\n")

        def run(args, **kwargs):
            result = runner(args, **kwargs)
            if edit_after != "wait" and edit_after in args:
                edit()
            return result

        def answer(*args):
            if edit_after == "wait":
                edit()
            return ""

        with patch("builtins.input", side_effect=answer), patch("sys.stdout", new_callable=io.StringIO) as out:
            code = disks.run(action, "1234-ABCD", 1000, 1000, rows=[row], runner=run, **self.paths())
        return code, runner, out.getvalue()

    def test_fstab_changed_before_the_replacement_is_kept_in_every_action(self):
        old_codes = set(range(10))
        new_codes = [disks.FSTAB_CHANGED, disks.CLEANUP_FAILED, disks.FSTAB_CHANGED_CLEANUP_FAILED]
        self.assertEqual([10, 11, 12], new_codes)
        self.assertEqual(3, len(set(new_codes)))
        self.assertFalse(old_codes & set(new_codes))
        point = self.mount_root / "DATOS"
        for name, action, text, row in self.changed_scenarios():
            steps = ["wait", disks.CP, disks.INSTALL, disks.FINDMNT]
            if name == "enable":
                steps.insert(3, disks.MKDIR)
            for step in steps:
                with self.subTest(case=name, edited_after=step):
                    self.fstab.write_text(text)
                    self.staged.unlink(missing_ok=True)
                    code, runner, shown = self.run_changed(action, row, step)
                    self.assertEqual(code, disks.FSTAB_CHANGED)
                    self.assertEqual(self.fstab.read_text(), text + "# editado a mano\n")
                    # El reemplazo (comparar y sustituir) se intentó una vez y salió sin sustituir.
                    self.assertEqual(sum(disks.REPLACE_SCRIPT in call for call in runner.calls), 1)
                    restores = [call for call in runner.calls if disks.RESTORE_SCRIPT in call]
                    self.assertEqual(restores, [])
                    self.assertFalse(self.staged.exists())
                    self.assertFalse(point.exists())
                    self.assertEqual(runner.mounts, [])
                    self.assertIn(disks.t("startmenu.disks_fstab_changed"), shown)
                    self.assertNotIn(disks.t("startmenu.disks_rolled_back"), shown)
                    self.assertNotIn(disks.t("startmenu.disks_mnt_link_unchanged"), shown)

    def test_unchanged_fstab_applies_even_if_the_backup_is_unreadable_for_the_user(self):
        # sudo cp crea la copia con umask 077: el usuario no puede leerla, y una anterior puede ser 0600.
        real_read = disks.read_fstab

        def read(path):
            self.assertNotEqual(Path(path), self.backup)
            return real_read(path)

        for name, action, text, row in self.changed_scenarios():
            with self.subTest(case=name):
                self.fstab.write_text(text)
                self.backup.write_text("# copia anterior\n")
                self.backup.chmod(0o600)
                runner = FakeRunner()

                def run(args, *, runner=runner, **kwargs):
                    result = runner(args, **kwargs)
                    if disks.CP in args:
                        self.backup.chmod(0o000)
                    return result

                with patch("builtins.input", return_value=""), patch.object(disks, "read_fstab", read), \
                        patch("sys.stdout", new_callable=io.StringIO) as out:
                    code = disks.run(action, "1234-ABCD", 1000, 1000, rows=[row], runner=run, **self.paths())
                self.backup.chmod(0o600)
                self.assertEqual(code, 0)
                self.assertEqual(self.backup.read_text(), text)
                self.assertNotIn(disks.t("startmenu.disks_fstab_changed"), out.getvalue())
                self.assertTrue(any(disks.REPLACE_SCRIPT in call for call in runner.calls))
                self.assertFalse(self.staged.exists())
                shutil.rmtree(self.mount_root / "DATOS", ignore_errors=True)

    def test_failure_before_the_replacement_keeps_edits_made_after_the_backup(self):
        point = self.mount_root / "DATOS"
        for name, action, text, row in self.changed_scenarios():
            failing = [disks.INSTALL, disks.FINDMNT, disks.PYTHON]
            if name == "enable":
                failing.insert(1, disks.MKDIR)
            for tool in failing:
                with self.subTest(case=name, failing=tool):
                    self.fstab.write_text(text)
                    self.staged.unlink(missing_ok=True)
                    runner = FakeRunner()

                    def run(args, *, tool=tool, runner=runner, **kwargs):
                        if tool in args:
                            return SimpleNamespace(returncode=1)
                        result = runner(args, **kwargs)
                        if disks.CP in args:
                            self.fstab.write_text(self.fstab.read_text() + "# editado a mano\n")
                        return result

                    with patch("builtins.input", return_value=""), \
                            patch("sys.stdout", new_callable=io.StringIO) as out:
                        code = disks.run(action, "1234-ABCD", 1000, 1000, rows=[row], runner=run,
                                         **self.paths())
                    self.assertEqual(code, 1)
                    self.assertEqual(self.fstab.read_text(), text + "# editado a mano\n")
                    self.assertEqual([call for call in runner.calls if disks.RESTORE_SCRIPT in call], [])
                    self.assertFalse(self.staged.exists())
                    self.assertFalse(point.exists())
                    self.assertIn(disks.t("startmenu.disks_rolled_back"), out.getvalue())

    def test_leftovers_after_a_failure_that_did_not_touch_fstab_are_reported(self):
        point = self.mount_root / "DATOS"
        for changed, failing in ((False, disks.RM), (True, disks.RM), (True, disks.RMDIR)):
            with self.subTest(fstab_changed=changed, failing=failing):
                self.fstab.write_text("# original\n")
                self.staged.unlink(missing_ok=True)
                runner = FakeRunner(verify_ok=changed)

                def run(args, *, failing=failing, runner=runner, changed=changed, **kwargs):
                    if failing in args:
                        return SimpleNamespace(returncode=1)
                    result = runner(args, **kwargs)
                    if disks.FINDMNT in args and changed:
                        self.fstab.write_text(self.fstab.read_text() + "# editado a mano\n")
                    return result

                with patch("builtins.input", return_value=""), \
                        patch("sys.stdout", new_callable=io.StringIO) as out:
                    code = disks.run(disks.MOUNT_AT_BOOT, "1234-ABCD", 1000, 1000, rows=[self.row()],
                                     runner=run, **self.paths())
                # Si además fstab cambió, el aviso lo dice: un resultado no tapa al otro.
                shown = ("startmenu.disks_fstab_changed_cleanup_failed" if changed
                         else "startmenu.disks_cleanup_failed")
                self.assertEqual(code, disks.FSTAB_CHANGED_CLEANUP_FAILED if changed else disks.CLEANUP_FAILED)
                self.assertIn(disks.t(shown), out.getvalue())
                for key in ("startmenu.disks_cleanup_failed", "startmenu.disks_fstab_changed_cleanup_failed",
                            "startmenu.disks_rolled_back", "startmenu.disks_restore_failed",
                            "startmenu.disks_fstab_changed"):
                    if key != shown:
                        self.assertNotIn(disks.t(key), out.getvalue())
                edit = "# editado a mano\n" if changed else ""
                self.assertEqual(self.fstab.read_text(), "# original\n" + edit)
                self.assertEqual([call for call in runner.calls if disks.RESTORE_SCRIPT in call], [])
                self.assertEqual(self.staged.exists(), failing == disks.RM)
                self.assertEqual(point.exists(), failing == disks.RMDIR)
                self.staged.unlink(missing_ok=True)
                shutil.rmtree(point, ignore_errors=True)

    def test_unanswered_replacement_restores_only_if_the_replacement_happened(self):
        for happened in (True, False):
            with self.subTest(happened=happened):
                self.fstab.write_text("# original\n")
                self.staged.unlink(missing_ok=True)
                runner = FakeRunner()

                def run(args, *, happened=happened, runner=runner, **kwargs):
                    if disks.REPLACE_SCRIPT in args:
                        if happened:
                            runner(args, **kwargs)
                        raise subprocess.TimeoutExpired(args, 1)
                    result = runner(args, **kwargs)
                    if disks.CP in args and not happened:
                        self.fstab.write_text(self.fstab.read_text() + "# editado a mano\n")
                    return result

                with patch("builtins.input", return_value=""), patch("sys.stdout", new_callable=io.StringIO):
                    code = disks.run(disks.MOUNT_AT_BOOT, "1234-ABCD", 1000, 1000, rows=[self.row()],
                                     runner=run, **self.paths())
                restores = [call for call in runner.calls if disks.RESTORE_SCRIPT in call]
                self.assertEqual(code, 1)
                self.assertEqual(len(restores), 1 if happened else 0)
                self.assertEqual(self.fstab.read_text(),
                                 "# original\n" if happened else "# original\n# editado a mano\n")
                self.assertFalse(self.staged.exists())
                self.assertFalse((self.mount_root / "DATOS").exists())

    def test_fstab_changed_message_names_the_earlier_steps_too(self):
        for language, phrase in (("es", "pasos previos"), ("en", "earlier steps")):
            with self.subTest(language=language), using_language(language):
                self.assertIn(phrase, disks.t("startmenu.disks_fstab_changed"))

    def test_both_actions_verify_before_replacing_fstab(self):
        for action in disks.ACTIONS:
            self.fstab.write_text("" if action == disks.MOUNT_AT_BOOT else
                                  disks.fstab_line("1234-ABCD", "/mnt/data", "exfat", 1000, 1000) + "\n")
            runner = FakeRunner()
            with patch("builtins.input", return_value=""):
                self.assertEqual(disks.run(action, "1234-ABCD", 1000, 1000, rows=[self.row()],
                                           runner=runner, **self.paths()), 0)
            verify = runner.calls.index(disks.verify_step(self.staged))
            replace = next(i for i, call in enumerate(runner.calls) if disks.REPLACE_SCRIPT in call)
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
        self.assertFalse(any(disks.REPLACE_SCRIPT in call for call in runner.calls))
        self.assertEqual(self.fstab.read_text(), "# original\n")

    def test_failures_after_backup_clean_staging_and_only_created_directories(self):
        for action in disks.ACTIONS:
            for existing_point in (False, True):
                for failing_tool in (disks.INSTALL, disks.MKDIR, disks.FINDMNT, disks.PYTHON, disks.MOUNT):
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

                        def run(args, *, failing_tool=failing_tool, runner=runner, **kwargs):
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


class ReplaceStepTests(DisksLayout):
    """El paso que compara /etc/fstab y lo sustituye en un solo comando elevado."""

    def replace(self, original, staged=None, fstab=None):
        staged = self.staged if staged is None else staged
        fstab = self.fstab if fstab is None else fstab
        staged.write_text("nuevo\n")
        args, data = disks.replace_step(staged, fstab, original)
        self.assertEqual(args[:2], [disks.SUDO, "--"])
        return subprocess.run(  # noqa: S603 - fixed python3 replace script on the test's temp files
            args[2:], input=data, check=False, capture_output=True, timeout=30)

    def test_command_is_elevated_once_with_positional_arguments_and_the_text_on_stdin(self):
        awkward = self.directory / "a b$(touch pwned);'x"
        args, data = disks.replace_step(self.staged, awkward, "UUID=1 / ext4 defaults 0 0\n")
        self.assertEqual(args, [disks.SUDO, "--", disks.PYTHON, "-I", "-c", disks.REPLACE_SCRIPT,
                                str(awkward), str(self.staged)])
        self.assertEqual(data, b"UUID=1 / ext4 defaults 0 0\n")
        # Ninguna ruta ni el contenido van dentro del texto del programa.
        self.assertNotIn(str(awkward), disks.REPLACE_SCRIPT)
        self.assertNotIn("UUID", disks.REPLACE_SCRIPT)
        self.assertEqual(disks.PYTHON, "/usr/bin/python3")

    def test_replaces_atomically_only_when_fstab_matches_what_was_read(self):
        for original, current in (("# a\n", b"# a\n"), ("", b""), ("sin salto", b"sin salto"),
                                  ("a\tb  c\n", b"a\tb  c\n")):
            with self.subTest(original=original):
                self.fstab.write_bytes(current)
                result = self.replace(original)
                self.assertEqual(result.returncode, 0)
                self.assertEqual(self.fstab.read_text(), "nuevo\n")
                self.assertFalse(self.staged.exists())

    def test_a_different_fstab_is_never_replaced(self):
        for original, current in (("# a\n", b"# a\n# b\n"), ("# a\n", b""), ("", b"# a\n"),
                                  ("a", b"a\n"), ("a\n", b"a")):
            with self.subTest(original=original, current=current):
                self.fstab.write_bytes(current)
                result = self.replace(original)
                self.assertEqual(result.returncode, disks.FSTAB_CHANGED)
                self.assertEqual(self.fstab.read_bytes(), current)
                self.assertEqual(self.staged.read_text(), "nuevo\n")

    def test_an_unreadable_fstab_fails_without_claiming_it_changed(self):
        self.fstab.unlink(missing_ok=True)
        result = self.replace("# a\n")
        self.assertEqual(result.returncode, 1)
        self.assertFalse(self.fstab.exists())
        self.assertTrue(self.staged.exists())

    def test_crlf_and_non_utf8_texts_are_compared_byte_for_byte(self):
        self.fstab.write_bytes(b"UUID=1 / ext4 defaults 0 0\r\n# fin")
        original = disks.read_fstab(self.fstab)
        self.assertEqual(original, "UUID=1 / ext4 defaults 0 0\r\n# fin")
        self.assertEqual(self.replace(original).returncode, 0)
        self.fstab.write_bytes(b"\xff\xfe")
        self.assertIsNone(disks.read_fstab(self.fstab))

    def test_paths_with_shell_characters_are_not_interpreted(self):
        folder = self.directory / "a b$(touch pwned);'x"
        folder.mkdir()
        fstab = folder / "fstab `touch pwned2`"
        staged = folder / "new*"
        fstab.write_text("# a\n")
        result = self.replace("# a\n", staged=staged, fstab=fstab)
        self.assertEqual(result.returncode, 0)
        self.assertEqual(fstab.read_text(), "nuevo\n")
        self.assertEqual(sorted(entry.name for entry in folder.iterdir()), [fstab.name])
        self.assertFalse((self.directory / "pwned").exists())
        self.assertFalse(Path("pwned").exists())


class DurableFstabTests(DisksLayout):
    """El contenido y el nombre llegan al disco; restaurar nunca trunca /etc/fstab."""

    def traced(self, script, *args, data=b""):
        """Ejecuta el guion anotando cada fsync y cada renombrado."""
        trace = ("import os\n"
                 "real_fsync, real_replace = os.fsync, os.replace\n"
                 "def fsync(fd):\n"
                 "    print('fsync', os.readlink(f'/proc/self/fd/{fd}'))\n"
                 "    real_fsync(fd)\n"
                 "def replace(old, new):\n"
                 "    print('replace', old, new)\n"
                 "    real_replace(old, new)\n"
                 "os.fsync, os.replace = fsync, replace\n")
        result = subprocess.run(  # noqa: S603 - fixed fstab scripts on the test's temp files
            [sys.executable, "-I", "-c", trace + script, *args], input=data, check=False,
            capture_output=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout.decode().splitlines()

    def test_the_new_content_is_synced_before_the_rename_and_the_folder_after_it(self):
        self.fstab.write_text("# a\n")
        self.staged.write_text("nuevo\n")
        self.assertEqual(
            self.traced(disks.REPLACE_SCRIPT, str(self.fstab), str(self.staged), data=b"# a\n"),
            [f"fsync {self.staged}", f"replace {self.staged} {self.fstab}", f"fsync {self.directory}"])

    def test_restoring_renames_a_complete_synced_copy_over_fstab(self):
        self.fstab.write_text("nuevo\n")
        self.backup.write_text("# anterior\n")
        self.backup.chmod(0o600)
        before = self.fstab.stat().st_ino
        args = disks.restore_step(self.backup, self.fstab)
        self.assertEqual(args[:5], [disks.SUDO, "--", disks.PYTHON, "-I", "-c"])
        trace = self.traced(args[5], *args[6:])
        self.assertEqual(self.fstab.read_text(), "# anterior\n")
        self.assertNotEqual(self.fstab.stat().st_ino, before)
        self.assertEqual(self.fstab.stat().st_mode & 0o777, 0o644)
        self.assertEqual(sorted(entry.name for entry in self.directory.iterdir()),
                         ["fstab", "fstab.swayshell.bak", "mnt"])
        self.assertEqual([line.split()[0] for line in trace], ["fsync", "replace", "fsync"])
        self.assertEqual(trace[-1], f"fsync {self.directory}")


class InterruptedFstabTests(DisksLayout):
    """Ctrl+C, terminal cerrado u orden de cierre dejan fstab entero y, sin terminar, como estaba."""

    ORIGINAL = "# original\n"
    NUMBERS = (signal.SIGINT, signal.SIGHUP, signal.SIGTERM)

    def setUp(self):
        super().setUp()

        def interrupt(*_):
            raise KeyboardInterrupt

        # Sin el aplazamiento la señal llega aquí, en mitad del paso (y no mata a las pruebas).
        for number in self.NUMBERS:
            self.addCleanup(signal.signal, number, signal.signal(number, interrupt))

    def enable(self, step, number):
        """Plan de activación cuyo runner recibe la señal al terminar el paso que cumple step."""
        self.fstab.write_text(self.ORIGINAL)
        runner = FakeRunner()
        restoring = []

        def run(args, **kwargs):
            if disks.RESTORE_SCRIPT in args:
                restoring.append(signal.getsignal(signal.SIGINT))
            result = runner(args, **kwargs)
            if step(args):
                signal.raise_signal(number)
            return result

        code, plan = disks.build_enable("1234-ABCD", 1000, 1000, rows=[self.row()], runner=run,
                                        **self.paths())
        self.assertIsNone(code)
        return plan, run, restoring

    def test_an_interrupted_activation_puts_fstab_back_and_leaves_nothing_behind(self):
        steps = {
            "copy": lambda args: disks.CP in args,
            "prepared": lambda args: disks.INSTALL in args,
            "folder": lambda args: disks.MKDIR in args,
            "replace": lambda args: disks.REPLACE_SCRIPT in args,
            "verify": lambda args: args == disks.verify_step(self.fstab),
        }
        for number in self.NUMBERS:
            for name, step in steps.items():
                with self.subTest(signal=number.name, after=name):
                    plan, run, restoring = self.enable(step, number)
                    with self.assertRaises(KeyboardInterrupt):
                        disks.apply(plan, run)
                    self.assertEqual(self.fstab.read_text(), self.ORIGINAL)
                    self.assertFalse(self.staged.exists())
                    self.assertFalse((self.mount_root / "DATOS").exists())
                    # La restauración corre con la interrupción ignorada.
                    self.assertEqual(restoring, [signal.SIG_IGN] if name in ("replace", "verify") else [])

    def test_a_signal_during_a_mount_that_succeeds_keeps_the_change(self):
        plan, run, restoring = self.enable(lambda args: disks.MOUNT in args, signal.SIGINT)
        self.assertEqual(disks.apply(plan, run), 0)
        self.assertIn("UUID=1234-ABCD", self.fstab.read_text())
        self.assertEqual(restoring, [])

    def test_a_restore_that_fails_is_reported_instead_of_the_interruption(self):
        plan, run, _ = self.enable(lambda args: disks.REPLACE_SCRIPT in args, signal.SIGHUP)

        notices = []

        def failing(args, **kwargs):
            if disks.RESTORE_SCRIPT in args:
                return SimpleNamespace(returncode=1)
            if args[0] == disks.NOTIFY:
                notices.append(args[-1])
            return run(args, **kwargs)

        self.assertEqual(disks.apply(plan, failing), 4)
        # La terminal puede estar cerrada: el aviso sale de ella y dice dónde está la copia.
        self.assertEqual(len(notices), 1)
        self.assertIn(str(self.backup), notices[0])

    def test_a_closed_terminal_is_undone_by_the_root_process_that_made_the_change(self):
        """Con la terminal cerrada un sudo nuevo falla: deshace el mismo proceso que hizo el cambio."""
        plan, _, _ = self.enable(lambda args: False, signal.SIGHUP)
        plan["mount"] = plan["reload"] = None
        # Sin sudo: las órdenes corren de verdad sobre los temporales.
        with disks.RootSession(plan, elevate=()) as session:
            def run(args, **kwargs):
                if args[0] == disks.FINDMNT:
                    return SimpleNamespace(returncode=0)
                result = session(args, **kwargs)
                if disks.REPLACE_SCRIPT in args:
                    os.kill(session.process.pid, signal.SIGHUP)
                    signal.raise_signal(signal.SIGHUP)
                return result

            with self.assertRaises(KeyboardInterrupt):
                disks.apply(plan, run)
        self.assertEqual(self.fstab.read_text(), self.ORIGINAL)
        self.assertFalse(self.staged.exists())
        self.assertFalse((self.mount_root / "DATOS").exists())

    def test_an_interrupted_removal_puts_the_line_back(self):
        line = disks.fstab_line("1234-ABCD", str(self.mount_root / "DATOS"), "exfat", 1000, 1000) + "\n"
        self.fstab.write_text(line)
        runner = FakeRunner()

        def run(args, **kwargs):
            result = runner(args, **kwargs)
            if disks.REPLACE_SCRIPT in args:
                signal.raise_signal(signal.SIGHUP)
            return result

        code, plan = disks.build_disable("1234-ABCD", fstab=self.fstab, backup=self.backup,
                                         staged=self.staged)
        self.assertIsNone(code)
        with self.assertRaises(KeyboardInterrupt):
            disks.apply(plan, run)
        self.assertEqual(self.fstab.read_text(), line)
        self.assertFalse(self.staged.exists())
        self.assertFalse(Path("pwned2").exists())


class RuleCoverTests(unittest.TestCase):
    def test_posix_classes_compile_without_future_warning(self):
        re.purge()  # A cached pattern would not warn again.
        with warnings.catch_warnings():
            warnings.simplefilter("error", FutureWarning)
            for spec in ("/srv/posix[[:digit:]]+", "/srv/posix[^[:space:]]*", "/srv/posix[_[:alnum:]]+"):
                with self.subTest(spec=spec):
                    self.assertTrue(disks.rule_covers(spec, "/srv/posix7"))
                    self.assertFalse(disks.rule_covers(spec, "/mnt/data"))


class IconRepairTests(DisksLayout):
    """«Reparar iconos y miniaturas»: etiqueta SELinux de un directorio de /mnt."""

    def setUp(self):
        super().setUp()
        self.point = self.mount_root / "datos"
        self.point.mkdir()
        self.enforce = self.directory / "enforce"
        self.enforce.write_text("1")
        self.mounts = self.directory / "mounts"
        self.mounts.write_text(f"/dev/sda1 {self.point} ext4 rw,seclabel 0 0\n")
        self.tool = self.directory / "tool"
        self.tool.write_text("")
        self.tool.chmod(0o755)
        self.label = "unlabeled_t"
        self.relabelled = "user_home_t"
        self.failing = ""
        self.calls = []
        self.local = ""
        self.device_number = 64
        self.pending = self.directory / "pending"
        self.during_rule = None
        self.during_query = None
        self.during_relabel = None

    def context(self, path):
        return self.label

    def selinux(self):
        return {"enforce": self.enforce, "mounts": self.mounts, "context": self.context,
                "semanage": str(self.tool), "restorecon": str(self.tool),
                "device": lambda path: self.device_number, "pending": self.pending}

    def command(self, *args):
        return [disks.SUDO, "--", str(self.tool), *args]

    def query(self):
        return self.command("fcontext", "-l", "-C", "-n")

    def add(self):
        return self.command("fcontext", "-a", "-t", "user_home_t", f"{self.point}(/.*)?")

    def relabel(self):
        return self.command("-R", str(self.point))

    def undo(self):
        return shlex.join(self.command("fcontext", "-d", f"{self.point}(/.*)?"))

    def local_rule(self, spec, kind="all files", label="user_home_t"):
        return f"{spec:<50} {kind:<18} system_u:object_r:{label}:s0 \n"

    @staticmethod
    def pattern(path):
        """La ruta como texto literal en una expresión de semanage.

        Sin escapar, literal_prefix corta el texto fijo en el primer metacarácter (un «.», por
        ejemplo) y rule_covers, ante la duda, da la regla por conflictiva.
        """
        return re.escape(str(path))

    def unmount(self):
        self.mounts.write_text("/dev/sda2 / ext4 rw,seclabel 0 0\n")

    def runner(self, args, check=False, **kwargs):
        self.calls.append(list(args))
        step = "query" if "-l" in args else "rule" if "-a" in args else "relabel"
        if step == self.failing:
            return SimpleNamespace(returncode=1, stdout="")
        if step == "query":
            if self.during_query:
                self.during_query()
            return SimpleNamespace(returncode=0, stdout=self.local)
        if step == "rule" and self.during_rule:
            self.during_rule()
        if step == "relabel":
            self.label = self.relabelled
            if self.during_relabel:
                self.during_relabel()
        return SimpleNamespace(returncode=0)

    def state(self, **changes):
        options = {key: value for key, value in self.selinux().items() if key not in ("restorecon", "device")}
        options.update(changes)
        return disks.icons_state(str(self.point), mount_root=self.mount_root, **options)

    def repair(self, value=None, answer="y", waiting=None):
        def reply(*_args):
            if waiting:
                waiting()
            return answer

        with (patch("builtins.input", side_effect=reply),
              patch("sys.stdout", new_callable=io.StringIO) as out):
            code = disks.run(disks.REPAIR_ICONS, str(self.point) if value is None else value, 1000, 1000,
                             mount_root=self.mount_root, runner=self.runner, selinux=self.selinux())
        return code, out.getvalue()

    def test_state_offers_the_row_only_with_selinux_semanage_and_a_wrong_label(self):
        for mode in ("0", "1\n"):
            self.enforce.write_text(mode)
            self.assertEqual(self.state(), "")
        self.assertIsNone(self.state(enforce=self.directory / "absent"))
        self.assertIsNone(self.state(semanage=str(self.directory / "absent")))
        self.label = "user_home_t"
        self.assertIsNone(self.state())

    def test_state_explains_filesystems_without_labels(self):
        self.mounts.write_text(f"/dev/sda1 / ext4 rw,seclabel 0 0\n/dev/sdb1 {self.point} exfat rw 0 0\n")
        self.assertEqual(self.state(), "startmenu.disks_labels_unsupported")
        self.assertEqual(self.repair()[0], 2)
        self.assertEqual(self.calls, [])

    def test_only_a_real_direct_child_of_the_mount_root_is_accepted(self):
        (self.mount_root / "enlace").symlink_to(self.point, target_is_directory=True)
        (self.mount_root / "archivo").write_text("")
        (self.mount_root / "a.b").mkdir()
        (self.mount_root / "con espacio").mkdir()
        (self.point / "sub").mkdir()
        root = str(self.mount_root)
        for value in ("", root, f"{root}/", f"{root}/..", f"{root}/.", f"{root}/enlace", f"{root}/archivo",
                      f"{root}/a.b", f"{root}/con espacio", f"{root}/ausente", f"{root}/datos/", f"{root}/datos/sub",
                      f"{root}/datos;id", f"{root}/datos\n", "datos", str(self.directory)):
            with self.subTest(value=value):
                self.assertIsNone(disks.icon_point(value, self.mount_root))
                self.assertEqual(self.repair(value)[0], 2)
        self.assertIsNone(disks.icon_point(None, self.mount_root))
        self.assertEqual(self.calls, [])
        self.assertEqual(disks.icon_point(str(self.point), self.mount_root), self.point)

    def test_a_symlinked_mount_root_not_owned_by_root_is_rejected(self):
        alias = self.directory / "alias"
        alias.symlink_to(self.mount_root, target_is_directory=True)
        # El destino se admite y sus permisos valen con cualquier umask: solo falla el dueño.
        self.mount_root.chmod(0o755)
        with patch.object(disks, "LINKED_ROOTS", frozenset({str(self.mount_root)})), \
                patch.object(disks, "ROOT_UIDS", frozenset({0, os.getuid() + 1})):
            self.assertIsNone(disks.icon_point(str(alias / "datos"), alias))
            self.assertIsNone(disks.icon_point(str(self.point), alias))
            # Solo para mostrar se suma el UID con el que se ve a root, no cualquier dueño.
            with patch.object(ownership, "hidden_root_uids", return_value=frozenset({os.getuid() + 2})):
                self.assertIsNone(disks.linked_root(alias, display=True))

    def link_mount_root(self):
        """Deja mount_root como enlace (como /mnt -> var/mnt) con el disco en la ruta real."""
        real = self.directory / "var_mnt"
        self.mount_root.rename(real)
        # Con umask 002 nacería modificable por el grupo y la base no sería de fiar.
        real.chmod(0o755)
        self.mount_root.symlink_to(real.name, target_is_directory=True)
        self.enterContext(patch.object(disks, "ROOT_UIDS", frozenset({0, os.getuid()})))
        self.enterContext(patch.object(disks, "LINKED_ROOTS", frozenset({str(real)})))
        self.real_point = real / "datos"
        self.mounts.write_text(f"/dev/sda1 {self.real_point} ext4 rw,seclabel 0 0\n")
        self.equivalences = ""
        return real

    def policy_file(self, path):
        if path.endswith(".subs_dist"):
            return self.equivalences
        raise FileNotFoundError(path)

    def linked_repair(self, value):
        selinux = {**self.selinux(), "reader": self.policy_file}
        with patch("builtins.input", return_value="y"), patch("sys.stdout", new_callable=io.StringIO) as out:
            code = disks.run(disks.REPAIR_ICONS, str(value), 1000, 1000, mount_root=self.mount_root,
                             runner=self.runner, selinux=selinux)
        return code, out.getvalue()

    def linked_commands(self, ruled):
        return [self.query(), self.command("fcontext", "-a", "-t", "user_home_t", f"{ruled}(/.*)?"),
                self.command("-R", str(self.real_point))]

    def test_a_mount_root_linked_by_root_is_accepted_with_its_real_path(self):
        self.link_mount_root()
        options = {key: value for key, value in self.selinux().items() if key not in ("restorecon", "device")}
        self.assertEqual(disks.icons_state(str(self.real_point), mount_root=self.mount_root, **options), "")
        # lsblk informa la ruta real; la escrita con la base fija lleva al mismo sitio.
        for value in (self.real_point, self.point):
            with self.subTest(value=value):
                self.assertEqual(disks.icon_point(str(value), self.mount_root), self.real_point)
                self.calls, self.label = [], "unlabeled_t"
                self.assertEqual(self.linked_repair(value)[0], 0)
                self.assertEqual(self.calls, self.linked_commands(self.real_point))

    def test_the_rule_uses_the_fixed_base_when_selinux_declares_the_equivalence(self):
        real = self.link_mount_root()
        self.equivalences = f"# comentario\n/var/home /home\n{real} {self.mount_root}\n"
        self.assertEqual(self.linked_repair(self.real_point)[0], 0)
        self.assertEqual(self.calls, self.linked_commands(self.point))

    def test_unreadable_equivalences_leave_the_real_path(self):
        self.link_mount_root()
        self.equivalences = "una-sola-columna\n"
        self.assertEqual(self.linked_repair(self.real_point)[0], 0)
        self.assertEqual(self.calls, self.linked_commands(self.real_point))

    def test_local_rules_under_either_spelling_of_a_linked_base_stop_the_repair(self):
        real = self.link_mount_root()
        for equivalent in (False, True):
            self.equivalences = f"{real} {self.mount_root}\n" if equivalent else ""
            for line in (self.local_rule(f"{self.pattern(self.point)}/web(/.*)?"),
                         self.local_rule(f"{self.pattern(self.real_point)}/web(/.*)?"),
                         f"{self.mount_root} = /home\n", f"{real} = /home\n"):
                with self.subTest(equivalent=equivalent, line=line):
                    self.local, self.calls = line, []
                    self.assertEqual(self.linked_repair(self.real_point)[0], 1)
                    self.assertEqual(self.calls, [self.query()])

    def test_links_inside_a_linked_mount_root_are_still_rejected(self):
        real = self.link_mount_root()
        elsewhere = self.directory / "otro"
        elsewhere.mkdir()
        (real / "enlace").symlink_to(self.real_point, target_is_directory=True)
        (real / "fuera").symlink_to(elsewhere, target_is_directory=True)
        (self.real_point / "sub").mkdir()
        alias = self.directory / "alias"
        alias.symlink_to(real, target_is_directory=True)
        for value in (real / "enlace", self.mount_root / "enlace", real / "fuera", self.mount_root / "fuera",
                      real / "datos" / "sub", alias / "datos", elsewhere, real):
            with self.subTest(value=value):
                self.mounts.write_text(f"/dev/sda1 {value} ext4 rw,seclabel 0 0\n")
                self.assertIsNone(disks.icon_point(str(value), self.mount_root))
                self.assertEqual(self.linked_repair(value)[0], 2)
        self.assertEqual(self.calls, [])

    def test_an_untrusted_linked_base_is_rejected(self):
        real = self.link_mount_root()
        value = str(self.real_point)
        with patch.object(disks, "ROOT_UIDS", frozenset({0, os.getuid() + 1})):
            self.assertIsNone(disks.icon_point(value, self.mount_root))
        for folder in (real, self.directory):
            for writable in (0o775, 0o757):
                with self.subTest(folder=folder, mode=oct(writable)):
                    mode = folder.stat().st_mode
                    folder.chmod(writable)
                    self.assertIsNone(disks.icon_point(value, self.mount_root))
                    folder.chmod(mode)
        # Un enlace intermedio podría reapuntarse: solo se admite un salto a una carpeta real.
        middle = self.directory / "medio"
        middle.symlink_to(real, target_is_directory=True)
        self.mount_root.unlink()
        self.mount_root.symlink_to(middle, target_is_directory=True)
        self.assertIsNone(disks.icon_point(value, self.mount_root))
        self.assertIsNone(disks.icon_point(str(self.point), self.mount_root))

    def test_only_listed_folders_are_accepted_behind_a_linked_base(self):
        self.link_mount_root()
        row = self.row(mountpoint=str(self.real_point))
        with patch.object(disks, "LINKED_ROOTS", frozenset({"/var/mnt"})), \
                patch.object(disks, "SYSTEM_PREFIXES", (f"{self.directory}/",)):
            self.assertIsNone(disks.linked_root(self.mount_root))
            for value in (self.real_point, self.point):
                with self.subTest(value=value):
                    self.assertIsNone(disks.icon_point(str(value), self.mount_root))
            self.assertTrue(disks.is_system(row, self.mount_root))

    def test_the_only_accepted_linked_base_is_var_mnt(self):
        self.assertEqual(disks.LINKED_ROOTS, frozenset({"/var/mnt"}))

    def test_a_system_mountpoint_stays_system_under_a_linked_base(self):
        self.link_mount_root()
        with patch.object(disks, "SYSTEM_MOUNTPOINTS", frozenset({str(self.real_point)})):
            self.assertTrue(disks.is_system(self.row(mountpoint=str(self.real_point)), self.mount_root))

    def test_unreadable_local_rules_do_not_hide_the_equivalence(self):
        real = self.link_mount_root()
        self.equivalences = f"{real} {self.mount_root}\n"

        def reader(path):
            if path.endswith("file_contexts.local"):
                raise PermissionError(path)
            return self.policy_file(path)

        self.assertEqual(disks.rule_path(self.real_point, self.mount_root, reader), str(self.point))

    def test_a_disk_under_a_linked_mount_root_is_not_a_system_partition(self):
        real = self.link_mount_root()
        row = self.row(mountpoint=str(self.real_point))
        with patch.object(disks, "SYSTEM_PREFIXES", (f"{self.directory}/",)):
            self.assertFalse(disks.is_system(row, self.mount_root))
            for other in (self.row(mountpoint=str(self.directory / "otro")), self.row(mountpoint=f"{real}x/a"),
                          self.row(fstype="swap", mountpoint=str(self.real_point))):
                self.assertTrue(disks.is_system(other, self.mount_root))

    def test_mount_at_boot_sees_the_real_path_of_a_linked_base_as_used(self):
        real = self.link_mount_root()
        for written in (f"{real}/DATOS", f"{real}/DATOS/", f"/{real}//./DATOS"):
            with self.subTest(written=written):
                self.fstab.write_text(f"UUID=FFFF-0000 {written} ext4 defaults 0 0\n")
                runner = FakeRunner()
                self.assertEqual(disks.run(disks.MOUNT_AT_BOOT, "1234-ABCD", 1000, 1000,
                                           rows=[self.row()], runner=runner, **self.paths()), 2)
                self.assertEqual(runner.calls, [])

    def foreign_owner(self, path):
        """Solo path pasa a ser de otro usuario: cada comprobación de dueño se prueba por separado."""
        lstat = os.lstat

        def changed(target, *args, **kwargs):
            result = lstat(target, *args, **kwargs)
            if Path(target) != path:
                return result
            fields = list(result)
            fields[4] = os.getuid() + 1  # st_uid
            return os.stat_result(fields)

        return patch.object(disks.os, "lstat", changed)

    def test_the_link_and_every_folder_of_a_linked_base_must_belong_to_root(self):
        real = self.link_mount_root()
        self.assertEqual(disks.linked_root(self.mount_root), real)
        for path in (self.mount_root, real, self.directory):
            with self.subTest(path=path), self.foreign_owner(path):
                self.assertIsNone(disks.linked_root(self.mount_root))

    def test_the_sticky_bit_only_excuses_the_folders_above_the_linked_base(self):
        real = self.link_mount_root()
        real.chmod(0o1777)
        self.assertIsNone(disks.linked_root(self.mount_root))
        real.chmod(0o755)
        self.directory.chmod(0o1777)
        self.assertEqual(disks.linked_root(self.mount_root), real)
        self.directory.chmod(0o700)

    def test_a_linked_base_must_be_a_folder(self):
        self.link_mount_root()
        target = self.directory / "archivo"
        target.write_text("")
        target.chmod(0o644)
        self.mount_root.unlink()
        self.mount_root.symlink_to(target.name)
        with patch.object(disks, "LINKED_ROOTS", frozenset({str(target)})):
            self.assertIsNone(disks.linked_root(self.mount_root))

    def test_mount_at_boot_accepts_a_disk_mounted_under_a_linked_base(self):
        real = self.link_mount_root()
        self.fstab.write_text("")
        (real / "otra").mkdir()
        (real / "otra" / "foto").write_text("")
        row = self.row(mountpoint=str(real / "otra"))
        with patch.object(disks, "SYSTEM_PREFIXES", (f"{self.directory}/",)):
            code, plan = disks.build_enable("1234-ABCD", 1000, 1000, rows=[row], **self.paths())
        self.assertIsNone(code)
        self.assertEqual(plan["name"], str(real / "DATOS"))

    def test_mount_at_boot_needs_the_folder_with_the_disk_name_to_be_empty(self):
        real = self.link_mount_root()
        self.fstab.write_text("")
        point = real / "DATOS"
        point.mkdir()
        (point / "foto").write_text("")
        row = self.row(mountpoint=str(point))
        with patch.object(disks, "SYSTEM_PREFIXES", (f"{self.directory}/",)):
            self.assertEqual(disks.build_enable("1234-ABCD", 1000, 1000, rows=[row], **self.paths()),
                             (disks.POINT_BUSY, {"name": str(real / "DATOS")}))
            # Desmontado, la carpeta queda vacía.
            (point / "foto").unlink()
            self.assertIsNone(disks.build_enable("1234-ABCD", 1000, 1000, rows=[row], **self.paths())[0])

    def reject_link(self):
        """/mnt -> var/mnt, pero el enlace ya no es de root: se rechaza aunque lleve a la carpeta admitida."""
        self.enterContext(patch.object(disks, "ROOT_UIDS", frozenset({0, os.getuid() + 1})))

    def test_a_written_line_is_repaired_while_mounted_behind_a_link_that_is_not_accepted(self):
        real = self.link_mount_root()
        self.reject_link()
        self.assertIsNone(disks.linked_root(self.mount_root))
        self.fstab.write_text(f"UUID=1234-ABCD {self.mount_root}/DATOS exfat nofail 0 0 # swayshell:1234-ABCD\n")
        row = self.row(mountpoint=str(real / "DATOS"))
        with patch.object(disks, "SYSTEM_PREFIXES", (f"{self.directory}/",)):
            code, plan = disks.build_enable("1234-ABCD", 1000, 1000, rows=[row], **self.paths())
            self.assertIsNone(code)
            self.assertTrue(plan["repair"])
            # Sin línea propia tampoco se escribe nada y el aviso nombra el enlace.
            self.fstab.write_text("")
            self.assertEqual(disks.build_enable("1234-ABCD", 1000, 1000, rows=[row], **self.paths()),
                             (disks.MNT_LINK, None))

    def test_a_system_mount_stays_a_system_partition_behind_a_link_to_any_other_folder(self):
        # /mnt -> /var, /home...: no se sabe qué hay detrás, así que lo montado en rutas del sistema
        # sigue siendo del sistema (no se atribuye al enlace).
        self.link_mount_root()
        self.fstab.write_text("")
        points = (self.real_point, self.directory / "var_mnt", self.directory / "otra" / "DATOS",
                  self.directory / "var_mnt" / "log")
        with patch.object(disks, "LINKED_ROOTS", frozenset({"/var/mnt"})), \
                patch.object(disks, "SYSTEM_PREFIXES", (f"{self.directory}/",)):
            self.assertEqual(disks.rejected_bases(self.mount_root, None), ())
            for point in points:
                with self.subTest(point=point):
                    row = self.row(mountpoint=str(point))
                    self.assertEqual(disks.build_enable("1234-ABCD", 1000, 1000, rows=[row], **self.paths()),
                                     (2, None))
                    entry, = disks.entries(rows=[row], fstab=self.fstab, mount_root=self.mount_root)
                    self.assertEqual((entry["status"], entry["actionable"], entry["system"], entry["mnt_link"],
                                      entry["boot_link"]),
                                     ("startmenu.disks_system_partition", False, True, False, False))

    def test_only_the_folder_a_rejected_link_leads_to_is_attributed_to_the_link(self):
        real = self.link_mount_root()
        self.reject_link()
        self.assertEqual(disks.rejected_bases(self.mount_root, None), (str(real),))
        self.assertIsNone(disks.rejected_bases(self.mount_root, real))
        self.assertIsNone(disks.rejected_bases(self.directory / "ausente", None))

    def test_an_unreadable_fstab_does_not_change_why_a_system_partition_is_refused(self):
        # Sin fstab legible, lo del sistema se rechaza igual (2); el resto no se puede decidir (1).
        for mounted in ("/", "/var/lib"):
            with self.subTest(mountpoint=mounted):
                row = self.row(mountpoint=mounted)
                self.assertEqual(disks.build_enable("1234-ABCD", 1000, 1000, rows=[row], **self.paths()), (2, None))
        self.assertEqual(disks.build_enable("1234-ABCD", 1000, 1000, rows=[self.row()], **self.paths()), (1, None))
        self.link_mount_root()
        self.assertEqual(disks.build_enable("1234-ABCD", 1000, 1000, rows=[self.row(mountpoint="/")],
                                            **self.paths()), (2, None))

    def test_the_menu_and_mount_at_boot_agree_on_a_link_that_is_not_accepted(self):
        real = self.link_mount_root()
        mounted = str(real / "otra")
        own = f"UUID=1234-ABCD {self.mount_root}/DATOS exfat nofail,x-gvfs-show 0 0 # swayshell:1234-ABCD\n"
        foreign = f"UUID=1234-ABCD {self.mount_root}/DATOS exfat nofail 0 0\n"
        link, system = "startmenu.disks_mnt_link", "startmenu.disks_system_partition"
        cases = [
            # fstab, fila, (estado, actionable, mnt_link, boot_link, system), código de «montar al iniciar»
            ("", {}, (link, False, True, True, False), disks.MNT_LINK),
            (foreign, {}, (link, False, True, True, False), disks.MNT_LINK),
            # La línea propia se sigue pudiendo quitar; Abrir y Desmontar no.
            (own, {}, ("startmenu.disks_at_boot", True, True, False, False), 3),
            (own.replace(",x-gvfs-show", ""), {}, ("startmenu.disks_hidden_in_files", True, True, False, False), None),
            ("", {"uuid": ""}, ("startmenu.disks_no_uuid", False, True, True, False), 2),
            ("", {"fstype": "fuseblk"}, ("startmenu.disks_unsupported", False, True, True, False), 2),
            # Un disco sin montar no depende del enlace para Abrir y Desmontar, pero «montar al
            # iniciar» no escribe nada: el menú lo dice en vez de ofrecerlo.
            ("", {"mountpoint": ""}, (link, False, False, True, False), disks.MNT_LINK),
            (foreign, {"mountpoint": ""}, (link, False, False, True, False), disks.MNT_LINK),
            (own, {"mountpoint": ""}, ("startmenu.disks_at_boot", True, False, False, False), 3),
            ("", {"mountpoint": "/run/media/user/DATOS"}, (link, False, False, True, False), disks.MNT_LINK),
            # Una partición del sistema de verdad no cambia de motivo.
            ("", {"mountpoint": "/"}, (system, False, False, False, True), 2),
        ]
        self.reject_link()
        with patch.object(disks, "SYSTEM_PREFIXES", (f"{self.directory}/",)):
            for text, changes, expected, code in cases:
                with self.subTest(fstab=text, **changes):
                    self.fstab.write_text(text)
                    row = self.row(**{"mountpoint": mounted, **changes})
                    entry, = disks.entries(rows=[row], fstab=self.fstab, mount_root=self.mount_root)
                    self.assertEqual((entry["status"], entry["actionable"], entry["mnt_link"], entry["boot_link"],
                                      entry["system"]), expected)
                    uuid = row["uuid"] or "1234-ABCD"
                    self.assertEqual(disks.build_enable(uuid, 1000, 1000, rows=[row], **self.paths())[0], code)
        # Con el enlace admitido no hay aviso: el mismo disco se ofrece con normalidad.
        self.fstab.write_text("")
        with patch.object(disks, "ROOT_UIDS", frozenset({0, os.getuid()})), \
                patch.object(disks, "SYSTEM_PREFIXES", (f"{self.directory}/",)):
            for point in (mounted, ""):
                with self.subTest(accepted_link=point):
                    entry, = disks.entries(rows=[self.row(mountpoint=point)], fstab=self.fstab,
                                           mount_root=self.mount_root)
                    self.assertEqual((entry["status"], entry["actionable"], entry["mnt_link"], entry["boot_link"],
                                      entry["system"]), ("startmenu.disks_available", True, False, False, False))

    def hide_root(self):
        """Como dentro del servicio: el dueño del enlace y las carpetas ya no se ve como UID 0."""
        self.enterContext(patch.object(disks, "ROOT_UIDS", frozenset({0, os.getuid() + 1})))
        self.enterContext(patch.object(ownership, "hidden_root_uids", return_value=frozenset({os.getuid()})))

    def test_the_menu_accepts_the_link_when_root_shows_with_the_overflow_uid(self):
        real = self.link_mount_root()
        self.hide_root()
        row = self.row(mountpoint=str(self.real_point))
        options = {key: value for key, value in self.selinux().items() if key not in ("restorecon", "device")}
        with patch.dict(disks.icons_state.__kwdefaults__, options), \
                patch.object(disks, "SYSTEM_PREFIXES", (f"{self.directory}/",)):
            entry, = disks.entries(rows=[row], fstab=self.fstab, mount_root=self.mount_root)
        self.assertEqual((entry["system"], entry["actionable"], entry["icons"]), (False, True, ""))
        self.assertEqual(disks.linked_root(self.mount_root, display=True), real)

    def test_open_and_unmount_work_when_root_shows_with_the_overflow_uid(self):
        self.link_mount_root()
        self.hide_root()
        row = self.row(mountpoint=str(self.real_point))
        with patch.object(disks.is_system, "__defaults__", (self.mount_root,)), \
                patch.object(disks, "SYSTEM_PREFIXES", (f"{self.directory}/",)):
            for action in ("open", "unmount"):
                with self.subTest(action=action):
                    done = SimpleNamespace(returncode=0)
                    self.assertEqual(disk_actions.act(action, "sda1",
                                                      runner=lambda *a, done=done, **k: done,
                                                      listing=lambda: [row]), "")

    def test_nothing_is_written_on_the_word_of_the_overflow_uid(self):
        self.link_mount_root()
        self.hide_root()
        self.fstab.write_text("")
        self.assertIsNone(disks.linked_root(self.mount_root))
        self.assertIsNone(disks.icon_point(str(self.real_point), self.mount_root))
        self.assertEqual(disks.build_enable("1234-ABCD", 1000, 1000, rows=[self.row()], **self.paths()),
                         (disks.MNT_LINK, None))
        self.assertEqual(self.linked_repair(self.real_point)[0], 2)
        self.assertEqual(self.calls, [])

    def test_mount_at_boot_writes_the_real_path_of_a_linked_base(self):
        # «findmnt --verify» avisa de «non-canonical target path» si fstab nombra /mnt/<nombre> con /mnt enlazado.
        real = self.link_mount_root()
        self.fstab.write_text("")
        with patch.object(disks, "SYSTEM_PREFIXES", (f"{self.directory}/",)):
            code, plan = disks.build_enable("1234-ABCD", 1000, 1000, rows=[self.row()], **self.paths())
        self.assertIsNone(code)
        point = str(real / "DATOS")
        self.assertEqual(plan["name"], point)
        self.assertEqual(plan["mount"], [disks.SUDO, "--", disks.MOUNT, "--", point])
        self.assertEqual(plan["unmountpoint"], [disks.SUDO, "--", disks.RMDIR, "--", point])
        staged = next(data for args, data in plan["commands"] if args[-1] == str(self.staged))
        self.assertIn(disks.fstab_line("1234-ABCD", point, "exfat", 1000, 1000), staged.decode())
        self.assertNotIn(str(self.mount_root), staged.decode())
        self.assertIn(([disks.SUDO, "--", disks.MKDIR, "-m", "0755", "--", point], None), plan["commands"])
        self.assertNotIn(str(self.mount_root / "DATOS"), [part for args, _ in plan["commands"] for part in args])
        # Escrito por el enlace o por la ruta real, el mismo punto sigue contando como ocupado.
        self.fstab.write_text(f"UUID=FFFF-0000 {self.mount_root}/DATOS ext4 defaults 0 0\n")
        self.assertEqual(disks.build_enable("1234-ABCD", 1000, 1000, rows=[self.row()], **self.paths()), (2, None))

    def test_a_missing_linked_folder_is_named(self):
        real = self.link_mount_root()
        shutil.rmtree(real)
        self.fstab.write_text("")
        runner = FakeRunner()
        with patch("sys.stdout", new_callable=io.StringIO) as out:
            self.assertEqual(disks.run(disks.MOUNT_AT_BOOT, "1234-ABCD", 1000, 1000, rows=[self.row()],
                                       runner=runner, **self.paths()), disks.MNT_MISSING)
        self.assertIn(disks.t("startmenu.disks_mnt_missing", name=str(real)), out.getvalue())
        self.assertEqual(runner.calls, [])
        # Un enlace colgante en su lugar, u otro destino ausente, siguen siendo un enlace no admitido.
        real.symlink_to("ausente")
        self.assertEqual(disks.build_enable("1234-ABCD", 1000, 1000, rows=[self.row()], **self.paths()),
                         (disks.MNT_LINK, None))
        real.unlink()
        with patch.object(disks, "LINKED_ROOTS", frozenset({"/var/mnt"})):
            self.assertEqual(disks.build_enable("1234-ABCD", 1000, 1000, rows=[self.row()], **self.paths()),
                             (disks.MNT_LINK, None))

    def test_a_missing_linked_folder_is_only_named_when_creating_it_would_make_the_link_valid(self):
        real = self.link_mount_root()
        shutil.rmtree(real)
        self.fstab.write_text("")
        parent = real.parent
        original = parent.stat().st_mode & 0o7777
        self.addCleanup(parent.chmod, original)
        parent.chmod(0o755)
        self.assertEqual(disks.missing_target(self.mount_root), str(real))
        # Si /var (aquí, la carpeta que la contendría) la puede cambiar otro, crearla no vale.
        for mode in (0o775, 0o757):
            with self.subTest(mode=oct(mode)):
                parent.chmod(mode)
                self.assertIsNone(disks.missing_target(self.mount_root))
                self.assertEqual(disks.build_enable("1234-ABCD", 1000, 1000, rows=[self.row()], **self.paths()),
                                 (disks.MNT_LINK, None))
                entry, = disks.entries(rows=[self.row()], fstab=self.fstab, mount_root=self.mount_root)
                self.assertEqual((entry["status"], entry["mnt_missing"], entry["mnt_link"]),
                                 ("startmenu.disks_mnt_link", False, False))
        # Con «sticky», como /tmp, nadie puede renombrar lo ajeno: sigue valiendo.
        parent.chmod(0o1777)
        self.assertEqual(disks.missing_target(self.mount_root), str(real))
        # Una carpeta de otro dueño tampoco sirve, y que no se pueda ver cómo es no es motivo para avisar.
        parent.chmod(0o755)
        real_lstat = os.lstat

        def foreign(path, *args, **kwargs):
            info = real_lstat(path, *args, **kwargs)
            if str(path) == str(parent):
                return SimpleNamespace(st_mode=info.st_mode, st_uid=info.st_uid + 1)
            return info

        def unreadable(path, *args, **kwargs):
            if str(path) == str(parent):
                raise PermissionError(path)
            return real_lstat(path, *args, **kwargs)

        for fake in (foreign, unreadable):
            with self.subTest(fake=fake.__name__), patch.object(disks.os, "lstat", fake):
                self.assertIsNone(disks.missing_target(self.mount_root))

    def test_the_menu_says_the_linked_folder_is_missing_instead_of_blaming_the_link(self):
        real = self.link_mount_root()
        shutil.rmtree(real)
        self.fstab.write_text("")
        absent = "startmenu.disks_mnt_absent"
        for hidden in (False, True):
            with self.subTest(hidden=hidden):
                if hidden:
                    self.hide_root()
                entry, = disks.entries(rows=[self.row()], fstab=self.fstab, mount_root=self.mount_root)
                self.assertEqual((entry["status"], entry["actionable"], entry["mnt_missing"], entry["mnt_link"]),
                                 (absent, False, True, False))
        # La ruta sale del enlace (LINKED_ROOTS) y se pasa como parámetro, no está escrita en el texto.
        self.assertEqual(entry["status_args"], {"name": str(real)})
        for language in ("en", "es"):
            with self.subTest(language=language), using_language(language):
                self.assertNotIn("/var/mnt", disks.t(absent))
                self.assertEqual(disks.t(absent).count("{name}"), 2)
                shown = disks.t(absent, **entry["status_args"])
                self.assertEqual((shown.count(str(real)), "{" in shown), (2, False))
        # Una línea propia ya escrita se sigue pudiendo quitar; un enlace no admitido sigue avisando del enlace.
        self.fstab.write_text(f"UUID=1234-ABCD {self.mount_root}/DATOS exfat nofail 0 0 # swayshell:1234-ABCD\n")
        entry, = disks.entries(rows=[self.row()], fstab=self.fstab, mount_root=self.mount_root)
        self.assertEqual((entry["actionable"], entry["enabled"], entry["mnt_missing"]), (True, True, False))
        self.assertNotEqual(entry["status"], absent)
        self.fstab.write_text("")
        real.symlink_to("ausente")
        entry, = disks.entries(rows=[self.row()], fstab=self.fstab, mount_root=self.mount_root)
        self.assertEqual((entry["status"], entry["mnt_missing"]), ("startmenu.disks_mnt_link", False))
        self.assertNotIn("status_args", entry)

    def test_the_menu_works_out_the_link_once_per_listing(self):
        self.link_mount_root()
        self.fstab.write_text("")
        rows = [self.row(uuid=f"1234-ABC{n}", mountpoint=f"/run/media/user/D{n}") for n in range(4)]
        with patch.object(disks, "LINKED_ROOTS", frozenset({"/var/mnt"})), \
                patch.object(disks, "linked_root", wraps=disks.linked_root) as work:
            menu = disks.entries(rows=rows, fstab=self.fstab, mount_root=self.mount_root)
        self.assertEqual(len(menu), 4)
        self.assertEqual(work.call_count, 1)

    def test_the_menu_works_out_the_link_once_per_listing_whatever_mnt_is(self):
        rows = [self.row(uuid=f"1234-ABC{n}", mountpoint=f"/run/media/user/D{n}") for n in range(4)]
        self.fstab.write_text("")
        for name in ("plain folder", "accepted link"):
            with self.subTest(mnt=name):
                if name == "accepted link":
                    self.link_mount_root()
                with patch.object(disks, "linked_root", wraps=disks.linked_root) as work:
                    menu = disks.entries(rows=rows, fstab=self.fstab, mount_root=self.mount_root)
                self.assertEqual(len(menu), 4)
                self.assertEqual(work.call_count, 1)

    def test_mount_at_boot_writes_nothing_through_a_link_that_is_not_accepted(self):
        self.link_mount_root()
        self.fstab.write_text("")
        runner = FakeRunner()
        with patch.object(disks, "LINKED_ROOTS", frozenset({"/var/mnt"})):
            with patch("sys.stdout", new_callable=io.StringIO) as out:
                self.assertEqual(disks.run(disks.MOUNT_AT_BOOT, "1234-ABCD", 1000, 1000,
                                           rows=[self.row()], runner=runner, **self.paths()), disks.MNT_LINK)
            self.assertIn(disks.t("startmenu.disks_mnt_link_unchanged"), out.getvalue())
            self.assertNotIn(disks.t("startmenu.disks_rejected"), out.getvalue())
            self.assertEqual(runner.calls, [])
            # Lo que ya estaba escrito se puede seguir reparando y quitando.
            self.fstab.write_text(f"UUID=1234-ABCD {self.mount_root}/DATOS exfat nofail 0 0 # swayshell:1234-ABCD\n")
            code, plan = disks.build_enable("1234-ABCD", 1000, 1000, rows=[self.row()], **self.paths())
            self.assertIsNone(code)
            self.assertTrue(plan["repair"])
            self.assertIsNone(disks.build_disable("1234-ABCD", fstab=self.fstab)[0])

    def test_open_and_unmount_work_for_a_disk_under_a_linked_base(self):
        self.link_mount_root()
        # disk_actions usa la base por defecto de is_system.
        self.enterContext(patch.object(disks.is_system, "__defaults__", (self.mount_root,)))
        self.enterContext(patch.object(disks, "SYSTEM_PREFIXES", (f"{self.directory}/",)))
        mounted = self.row(mountpoint=str(self.real_point))
        runner = unittest.mock.Mock(return_value=SimpleNamespace(returncode=0))
        for action in ("open", "unmount"):
            with self.subTest(action=action):
                self.assertEqual(disk_actions.act(action, "sda1", runner=runner, listing=lambda: [mounted]), "")
        # Sin montar: se monta y la ruta real que aparece después tampoco es del sistema.
        listings = iter([[self.row()], [mounted]])
        self.assertEqual(disk_actions.act("open", "sda1", runner=runner, listing=lambda: next(listings)), "")
        self.assertEqual(runner.call_args.args[0][-1], str(self.real_point))

    def test_a_disk_mounted_on_the_linked_base_itself_is_like_one_on_mnt(self):
        real = self.link_mount_root()
        with patch.object(disks, "SYSTEM_PREFIXES", (f"{self.directory}/",)):
            self.assertFalse(disks.is_system(self.row(mountpoint=str(real)), self.mount_root))

    def test_labels_are_looked_up_under_the_real_path_of_a_linked_base(self):
        self.link_mount_root()
        # Una ruta sin entrada se daría por buena: la real va montada sin seclabel.
        self.mounts.write_text(f"/dev/sda1 / ext4 rw,seclabel 0 0\n/dev/sdb1 {self.real_point} exfat rw 0 0\n")
        options = {key: value for key, value in self.selinux().items() if key not in ("restorecon", "device")}
        self.assertEqual(disks.icons_state(str(self.point), mount_root=self.mount_root, **options),
                         "startmenu.disks_labels_unsupported")

    def test_a_base_that_becomes_a_link_while_waiting_for_the_answer_is_rejected(self):
        real = self.directory / "var_mnt"

        def link():
            # El argumento sigue valiendo, pero ahora lleva a otra ruta.
            self.mount_root.rename(real)
            real.chmod(0o755)
            self.mount_root.symlink_to(real.name, target_is_directory=True)
            self.mounts.write_text(f"/dev/sda1 {self.point} ext4 rw,seclabel 0 0\n"
                                   f"/dev/sda1 {real / 'datos'} ext4 rw,seclabel 0 0\n")
            self.assertEqual(disks.icon_point(str(self.point), self.mount_root), real / "datos")

        with patch.object(disks, "ROOT_UIDS", frozenset({0, os.getuid()})), \
                patch.object(disks, "LINKED_ROOTS", frozenset({str(real)})):
            code, out = self.repair(waiting=link)
        self.assertEqual(code, 2)
        self.assertEqual(self.calls, [])
        self.assertIn(disks.t("startmenu.disks_icons_rejected"), out)

    def test_the_undo_command_names_the_path_of_the_rule(self):
        real = self.link_mount_root()
        self.equivalences = f"{real} {self.mount_root}\n"
        self.failing = "relabel"
        code, out = self.linked_repair(self.real_point)
        self.assertEqual(code, 1)
        self.assertIn(self.undo(), out)

    def test_a_folder_that_becomes_valid_after_the_first_look_is_rejected(self):
        check = disks.icon_point
        calls = []

        def late(value, mount_root):
            calls.append(value)
            return None if len(calls) == 1 else check(value, mount_root)

        with patch.object(disks, "icon_point", late):
            self.assertEqual(self.repair()[0], 2)
        self.assertEqual(self.calls, [])

    def test_repair_queries_local_rules_then_shows_and_runs_the_two_sudo_commands(self):
        code, out = self.repair()
        self.assertEqual(code, 0)
        self.assertEqual(self.calls, [self.query(), self.add(), self.relabel()])
        for call in self.calls:
            self.assertIn(shlex.join(call), out)
        self.assertIn(disks.t("startmenu.disks_icons_warning", name=str(self.point)), out)
        self.assertIn(disks.t("startmenu.disks_icons_done", name=str(self.point)), out)
        self.assertFalse((self.pending / "datos").exists())

    def test_real_binaries_are_absolute_system_paths(self):
        self.assertEqual((disks.SEMANAGE, disks.RESTORECON, disks.SUDO),
                         ("/usr/sbin/semanage", "/usr/sbin/restorecon", "/usr/bin/sudo"))

    def test_cancelling_changes_nothing(self):
        code, out = self.repair(answer="n")
        self.assertIsNone(code)
        self.assertEqual(self.calls, [])
        self.assertIn(shlex.join(self.query()), out)
        self.assertFalse(self.pending.exists())

    def test_nothing_runs_with_sudo_before_the_confirmation(self):
        before = []
        code, _out = self.repair(waiting=lambda: before.extend(self.calls))
        self.assertEqual(code, 0)
        self.assertEqual(before, [])
        self.assertEqual(self.calls, [self.query(), self.add(), self.relabel()])

    def test_failures_are_reported(self):
        for failing, relabelled, calls, key in (
                ("rule", "user_home_t", 2, "startmenu.disks_icons_rule_failed"),
                ("relabel", "user_home_t", 3, "startmenu.disks_icons_failed"),
                ("", "unlabeled_t", 3, "startmenu.disks_icons_failed")):
            with self.subTest(failing=failing, relabelled=relabelled):
                self.failing, self.relabelled, self.calls, self.label = failing, relabelled, [], "unlabeled_t"
                code, out = self.repair()
                self.assertEqual((code, len(self.calls)), (1, calls))
                self.assertIn(disks.t(key, name=str(self.point), command=self.undo()), out)

    def test_a_previous_local_rule_or_subrule_stops_before_any_change(self):
        point = str(self.point)
        # Las dos primeras repiten la expresión del producto; en las demás expresiones la ruta temporal va
        # escapada, o un «.» en ella haría que chocaran por la duda y no por lo que se prueba. Las
        # equivalencias («=») son rutas, no expresiones.
        root, literal = self.pattern(self.mount_root), self.pattern(point)
        for line in (
                self.local_rule(f"{point}(/.*)?", label="httpd_sys_content_t"),
                self.local_rule(f"{point}(/.*)?", kind="regular file"),
                self.local_rule(literal, label="samba_share_t"),
                self.local_rule(f"{literal}/web(/.*)?", label="httpd_sys_content_t"),
                self.local_rule(f"{literal}/a.txt"),
                self.local_rule(f"{root}(/.*)?"),
                self.local_rule(f"{root}/[^/]+/cache(/.*)?"),
                self.local_rule(f"{root}/(datos|otro)(/.*)?"),
                self.local_rule(f"{root}/datosx?"),
                self.local_rule(f"/srv/a|{root}/[^/]+/web(/.*)?"),
                self.local_rule(f"{root}/foo|{root}/dat[o]s/x"),
                f"{point} = /home\n",
                f"{point}/sub = /var/www\n",
                f"/srv/copia = {point}\n",
                f"{self.mount_root} = /home\n"):
            with self.subTest(line=line):
                # La regla propia no basta para seguir si además hay otra.
                self.local, self.calls = self.local_rule(f"{point}(/.*)?") + line, []
                code, out = self.repair()
                self.assertEqual((code, self.calls), (1, [self.query()]))
                self.assertIn(disks.t("startmenu.disks_icons_conflict", name=point), out)
                self.assertIn(" ".join(line.split()), out)

    def test_rules_for_other_paths_do_not_block_the_repair(self):
        root = self.pattern(self.mount_root)
        self.local = "".join(self.local_rule(spec) for spec in (
            f"{root}/datos2(/.*)?", f"{root}/dat(/.*)?", f"{root}/otro/datos(/.*)?", f"{root}/datos-viejos",
            "/srv/web(/.*)?", "/srv/(a|b)(/.*)?", "/srv/[]|]x", "/srv/a\\|b")) + (
            f"/srv/a = /var/www\n{self.mount_root}/datos2 = /home\n")
        self.assertEqual(self.repair()[0], 0)
        self.assertEqual(self.calls, [self.query(), self.add(), self.relabel()])

    def test_a_failed_or_unreadable_query_stops_before_any_change(self):
        for failing, local in (("query", ""), ("", "salida inesperada\n")):
            with self.subTest(failing=failing, local=local):
                self.failing, self.local, self.calls = failing, local, []
                code, out = self.repair()
                self.assertEqual((code, self.calls), (1, [self.query()]))
                self.assertIn(disks.t("startmenu.disks_icons_query_failed"), out)

    def test_an_unmounted_folder_or_another_disk_is_never_changed(self):
        unmounted = disks.t("startmenu.disks_icons_unmounted", name=str(self.point))
        self.unmount()
        code, out = self.repair()
        self.assertEqual((code, self.calls), (2, []))
        self.assertIn(unmounted, out)
        for change in (self.unmount, lambda: setattr(self, "device_number", 65)):
            with self.subTest(change=change):
                self.mounts.write_text(f"/dev/sda1 {self.point} ext4 rw,seclabel 0 0\n")
                self.calls, self.device_number = [], 64
                code, out = self.repair(waiting=change)
                self.assertEqual((code, self.calls), (2, []))
                self.assertIn(unmounted, out)

    def mount_inside(self, target="chroot/dev"):
        with self.mounts.open("a", encoding="utf-8") as mounts:
            mounts.write(f"devtmpfs {self.point}/{target} devtmpfs rw,seclabel 0 0\n")

    def test_a_filesystem_mounted_inside_stops_before_any_command(self):
        for target in ("chroot/dev", "home", "con\\040espacio"):
            with self.subTest(target=target):
                self.mounts.write_text(f"/dev/sda1 {self.point} ext4 rw,seclabel 0 0\n")
                self.mount_inside(target)
                code, out = self.repair()
                self.assertEqual((code, self.calls), (2, []))
                self.assertIn(disks.t("startmenu.disks_icons_nested", name=str(self.point)), out)
                self.assertFalse(self.pending.exists())

    def test_a_sibling_mount_with_the_same_prefix_does_not_block_the_repair(self):
        with self.mounts.open("a", encoding="utf-8") as mounts:
            mounts.write(f"/dev/sdb1 {self.point}2/x ext4 rw,seclabel 0 0\n")
        self.assertEqual(self.repair()[0], 0)

    def test_a_mount_that_appears_while_confirming_stops_before_any_change(self):
        code, out = self.repair(waiting=self.mount_inside)
        self.assertEqual((code, self.calls), (2, []))
        self.assertIn(disks.t("startmenu.disks_icons_nested", name=str(self.point)), out)
        self.assertFalse(self.pending.exists())

    def test_a_disk_that_changes_while_the_query_waits_for_sudo_is_not_ruled(self):
        mounted = f"/dev/sda1 {self.point} ext4 rw,seclabel 0 0\n"
        nested = disks.t("startmenu.disks_icons_nested", name=str(self.point))
        unmounted = disks.t("startmenu.disks_icons_unmounted", name=str(self.point))
        for change, text in ((self.unmount, unmounted), (self.mount_inside, nested)):
            with self.subTest(change=change):
                self.mounts.write_text(mounted)
                self.calls, self.during_query = [], change
                code, out = self.repair()
                self.assertEqual((code, self.calls), (2, [self.query()]))
                self.assertIn(text, out)
                self.assertFalse(self.pending.exists())

    def test_a_mount_that_appears_before_restorecon_prevents_it(self):
        self.during_rule = self.mount_inside
        code, out = self.repair()
        self.assertEqual((code, self.calls), (1, [self.query(), self.add()]))
        self.assertIn(disks.t("startmenu.disks_icons_nested", name=str(self.point)), out)
        self.assertIn(disks.t("startmenu.disks_icons_failed", name=str(self.point), command=self.undo()), out)
        self.assertTrue((self.pending / "datos").exists())

    def test_a_failed_rule_keeps_the_mark_of_an_earlier_interrupted_repair(self):
        self.failing = "rule"
        self.assertEqual(self.repair()[0], 1)
        self.assertFalse((self.pending / "datos").exists())
        (self.pending / "datos").touch()
        self.assertEqual(self.repair()[0], 1)
        self.assertTrue((self.pending / "datos").exists())

    def test_unmounting_during_restorecon_is_not_reported_as_repaired(self):
        self.during_relabel = self.unmount
        code, out = self.repair()
        self.assertEqual(code, 1)
        self.assertNotIn(disks.t("startmenu.disks_icons_done", name=str(self.point)), out)
        self.assertIn(disks.t("startmenu.disks_icons_failed", name=str(self.point), command=self.undo()), out)
        self.assertTrue((self.pending / "datos").exists())

    def test_an_interrupted_restorecon_keeps_the_row_and_retries_only_restorecon(self):
        def interrupt():
            raise KeyboardInterrupt

        # La raíz ya quedó etiquetada, pero el recorrido no terminó.
        self.during_relabel = interrupt
        code, out = self.repair()
        self.assertEqual((code, self.label), (1, "user_home_t"))
        self.assertIn(disks.t("startmenu.disks_icons_failed", name=str(self.point), command=self.undo()), out)
        self.assertEqual(self.state(), "")
        self.during_relabel, self.calls = None, []
        self.local = self.local_rule(f"{self.point}(/.*)?")
        code, out = self.repair()
        self.assertEqual((code, self.calls), (0, [self.query(), self.relabel()]))
        self.assertIn(disks.t("startmenu.disks_icons_rule_exists", name=str(self.point)), out)
        # La consulta va después de confirmar, así que el alta se muestra aunque no se ejecute.
        self.assertIn(shlex.join(self.add()), out)
        self.assertIsNone(self.state())

    def test_an_existing_rule_with_an_unchanged_label_only_runs_restorecon(self):
        self.local = self.local_rule(f"{self.point}(/.*)?")
        self.relabelled = "unlabeled_t"
        code, out = self.repair()
        self.assertEqual((code, self.calls), (1, [self.query(), self.relabel()]))
        self.assertIn(disks.t("startmenu.disks_icons_retry_failed", name=str(self.point)), out)
        self.assertNotIn(self.undo(), out)
        self.assertEqual(self.state(), "")

    def test_entries_add_the_row_state_only_when_it_applies(self):
        rows = [self.row(mountpoint=str(self.point)), self.row(mountpoint="")]
        with patch.object(disks, "icons_state", side_effect=["", None]):
            entries = disks.entries(rows=rows, fstab=self.fstab)
        self.assertEqual(entries[0]["icons"], "")
        self.assertNotIn("icons", entries[1])

    def test_action_reaches_the_terminal_and_has_both_translations(self):
        helper = runpy.run_path(str(MODULE / "maintenance.py"))
        self.assertEqual(helper["ACTIONS"][disks.REPAIR_ICONS], "startmenu.disks_icons")
        with patch.object(disks, "run", return_value=0) as run:
            self.assertEqual(helper["execute"](disks.REPAIR_ICONS, "/mnt/datos"), 0)
            run.assert_called_once_with(disks.REPAIR_ICONS, "/mnt/datos", os.getuid(), os.getgid())
        self.assertIn(f'"{disks.REPAIR_ICONS}": ["startmenu.disks", "startmenu.disks_icons"]',
                      (ROOT / "shell/core/ThemedTerminal.js").read_text(encoding="utf-8"))
        keys = ["startmenu.source_selinux", "startmenu.disks_labels_unsupported"] + [
            "startmenu.disks_icons" + suffix
            for suffix in ("", "_warning", "_done", "_rejected", "_rule_failed", "_failed", "_query_failed",
                           "_conflict", "_rule_exists", "_retry_failed", "_unmounted", "_state_failed", "_nested")]
        for language in ("es", "en"):
            strings = json.loads((ROOT / f"i18n/{language}.json").read_text(encoding="utf-8"))
            self.assertEqual([key for key in keys if not strings.get(key)], [], language)


class HiddenRootTests(unittest.TestCase):
    """UID con el que se ve a root en un espacio de usuarios que no incluye el 0."""

    def setUp(self):
        self.directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.uid = os.getuid()

    def hidden(self, uid_map, overflow="65534\n"):
        (self.directory / "map").write_text(uid_map)
        (self.directory / "overflow").write_text(overflow)
        return ownership.hidden_root_uids(self.directory / "map", self.directory / "overflow")

    def test_only_a_namespace_without_root_yields_the_overflow_uid(self):
        own = f"{self.uid:>10} {self.uid or 1000:>10}          1\n"
        other = str(self.uid + 7)
        self.assertEqual(self.hidden(own, other), {self.uid + 7})
        # Fuera de un espacio de usuarios, o con el root de fuera dentro de él, no hay excepción.
        self.assertEqual(self.hidden("         0          0 4294967295\n"), frozenset())
        self.assertEqual(self.hidden(f"{self.uid} 0 1\n", other), frozenset())
        # Ni si ese UID es el propio o uno con nombre dentro del espacio.
        self.assertEqual(self.hidden(own, str(self.uid)), frozenset())
        self.assertEqual(self.hidden(f"{own}{other} 100000 1\n", other), frozenset())

    def test_unreadable_or_malformed_data_yields_nothing(self):
        self.assertEqual(self.hidden(""), frozenset())
        self.assertEqual(self.hidden("uno dos tres\n"), frozenset())
        self.assertEqual(self.hidden("1000 1000\n"), frozenset())
        self.assertEqual(self.hidden(f"{self.uid} {self.uid} 1\n", "nadie"), frozenset())
        self.assertEqual(ownership.hidden_root_uids(self.directory / "ausente", self.directory / "ausente"),
                         frozenset())


# En un proceso aparte: un espacio de usuarios como el del servicio, donde root se ve como 65534.
USER_NAMESPACE_SCRIPT = """
import os, runpy, sys
from pathlib import Path
from types import SimpleNamespace
uid, gid = os.getuid(), os.getgid()
try:
    os.unshare(os.CLONE_NEWUSER)
    Path("/proc/self/setgroups").write_text("deny")
    Path("/proc/self/uid_map").write_text(f"{uid} {uid} 1")
    Path("/proc/self/gid_map").write_text(f"{gid} {gid} 1")
except (AttributeError, OSError):
    sys.exit(77)
sys.path.insert(0, sys.argv[1])
import disks, disk_actions
assert os.lstat("/bin").st_uid != 0
disks.LINKED_ROOTS = frozenset({"/usr/bin"})
base = Path("/bin")
assert disks.linked_root(base) is None
assert disks.linked_root(base, display=True) == Path("/usr/bin")
row = {"name": "sda1", "uuid": "1234-ABCD", "fstype": "exfat", "label": "DATOS",
       "mountpoint": "/usr/bin/DATOS", "size": "8G", "type": "part", "rm": True}
assert disks.is_system(row, base)
assert not disks.is_system(row, base, display=True)
assert not disks.entries(rows=[row], fstab=Path("/dev/null"), mount_root=base)[0]["system"]
disks.is_system.__defaults__ = (base,)
done = SimpleNamespace(returncode=0)
for action in ("open", "unmount"):
    assert disk_actions.act(action, "sda1", runner=lambda *a, **k: done, listing=lambda: [row]) == ""
helper = runpy.run_path(str(Path(sys.argv[1]) / "maintenance.py"))
assert helper["trusted_btop"]("/usr/bin/true") is None
"""


class UserNamespaceTests(unittest.TestCase):
    @unittest.skipUnless(os.path.islink("/bin") and os.getuid(), "hace falta /bin enlazado y un usuario sin privilegios")
    def test_root_owned_links_are_recognised_inside_a_user_namespace(self):
        result = subprocess.run(  # noqa: S603 - current interpreter running a fixed script on this checkout
            [sys.executable, "-c", USER_NAMESPACE_SCRIPT, str(MODULE)],
            capture_output=True, text=True, timeout=60, check=False)
        if result.returncode == 77:
            self.skipTest("no se permiten espacios de usuarios")
        self.assertEqual(result.returncode, 0, result.stderr)


class DottedPathIconRepairTests(IconRepairTests):
    """Las mismas reparaciones con un punto en la ruta temporal, como con un TMPDIR que lo lleve."""

    temporary_suffix = ".punto"


class HostileTmpdir:
    """Sustituye el TMPDIR del entorno por target, o por un enlace a él llamado link."""

    target = ""
    link = ""

    def setUp(self):
        base = Path(self.enterContext(tempfile.TemporaryDirectory(dir=layout_base())))
        temporary = base / self.target
        temporary.mkdir()
        if self.link:
            (base / self.link).symlink_to(temporary, target_is_directory=True)
            temporary = base / self.link
        self.enterContext(patch.object(tempfile, "tempdir", str(temporary)))
        super().setUp()


class SpacedTmpdirIconRepairTests(HostileTmpdir, IconRepairTests):
    """Las mismas reparaciones con un TMPDIR que lleva espacios."""

    target = "con espacio"


class SymlinkedTmpdirIconRepairTests(HostileTmpdir, IconRepairTests):
    """Las mismas reparaciones con un TMPDIR que pasa por un enlace simbólico."""

    target = "real"
    link = "enlace"


class LayoutBaseTests(unittest.TestCase):
    def test_the_base_is_real_and_has_no_spaces_whatever_the_tmpdir(self):
        base = Path(self.enterContext(tempfile.TemporaryDirectory(dir=layout_base())))
        for name in ("real", "con espacio"):
            (base / name).mkdir()
        (base / "enlace").symlink_to(base / "real", target_is_directory=True)
        (base / "alias").symlink_to(base / "con espacio", target_is_directory=True)
        fallback = os.path.realpath("/tmp")  # noqa: S108 - solo se compara
        for name, expected in (("real", str(base / "real")), ("enlace", str(base / "real")),
                               ("con espacio", fallback), ("alias", fallback)):
            with self.subTest(name=name), patch.object(tempfile, "tempdir", str(base / name)):
                self.assertEqual(layout_base(), expected)


if __name__ == "__main__":
    unittest.main()
