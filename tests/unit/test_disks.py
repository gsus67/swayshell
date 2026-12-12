from pathlib import Path
import sys
import unittest
from unittest.mock import MagicMock, Mock, patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "lib"))

from swayshell import disks

GIB = 1024 ** 3


def node(name, kind, size, fstype=None, label=None, mounts=(None,), rm=False, tran=None, parttype=None, children=None):
    data = {"name": name, "path": "/dev/" + name, "label": label, "size": size, "type": kind,
            "fstype": fstype, "mountpoints": list(mounts), "rm": rm, "hotplug": rm, "tran": tran,
            "parttype": parttype}
    if children:
        data["children"] = children
    return data


LSBLK = {"blockdevices": [
    node("nvme0n1", "disk", 500 * GIB, tran="nvme", children=[
        node("nvme0n1p1", "part", GIB, "vfat", "EFI", ["/boot"], parttype="c12a7328-f81f-11d2-ba4b-00a0c93ec93b"),
        node("nvme0n1p2", "part", 8 * GIB, "swap", None, ["[SWAP]"]),
        node("nvme0n1p3", "part", 400 * GIB, "btrfs", "Sistema", ["/", "/home"]),
    ]),
    node("sda", "disk", 2000 * GIB, tran="sata", children=[
        node("sda1", "part", 1999 * GIB, "ext4", "Datos", ["/mnt/datos"]),
    ]),
    node("sdb", "disk", 32 * GIB, rm=True, tran="usb", children=[
        node("sdb1", "part", 32 * GIB, "vfat", "", [None], rm=True),
    ]),
    node("loop0", "loop", GIB, "squashfs", None, ["/snap/x"]),
    node("zram0", "disk", GIB, "swap", None, ["[SWAP]"]),
    node("sr0", "rom", GIB, "iso9660", "DVD", rm=True, tran="sata"),
]}


def fake_usage(mountpoint):
    # (total, free, used)
    return {"/": (400 * GIB, 100 * GIB, 300 * GIB), "/mnt/datos": (1000 * GIB, 50 * GIB, 950 * GIB)}.get(mountpoint)


class ParseUnitsTests(unittest.TestCase):
    def setUp(self):
        self.units = {u["nombre"]: u for u in disks.parse_units(LSBLK, usage_of=fake_usage)}

    def test_excludes_boot_swap_loop_and_zram_but_identifies_optical_media(self):
        self.assertEqual(set(self.units), {"nvme0n1p3", "sda1", "sdb1", "sr0"})
        self.assertEqual(self.units["sr0"]["tipo"], "optico")

    def test_excludes_cidata_zero_capacity_and_optical_filesystems(self):
        data = {"blockdevices": [
            node("vdb", "disk", 0, "iso9660", "cidata", ["/run/media/user/cidata"]),
            node("vdc", "disk", 0, "ext4", "Empty"),
            node("vdd", "disk", GIB, "iso9660", "Cloud Init"),
            node("vde", "disk", GIB, "cdrom", "Optical"),
            node("vdf", "disk", GIB, "ext4", "No capacity", ["/mnt/empty"]),
            node("sr0", "rom", GIB),
        ]}
        self.assertEqual(disks.parse_units(data, usage_of=lambda _: (0, 0, 0)), [])

    def test_btrfs_prefers_root_even_when_lsblk_lists_it_last(self):
        fedora = node("vda3", "part", GIB, "btrfs", "fedora", [
            "/var/tmp", "[SWAP]", "/home", "/boot", "/",  # noqa: S108 - lsblk fixture
        ])
        usage_of = Mock(return_value=(GIB, GIB, 0))
        unit, = disks.parse_units({"blockdevices": [fedora]}, usage_of=usage_of)
        self.assertEqual(unit["montaje"], "/")
        self.assertTrue(unit["montada"])
        usage_of.assert_called_once_with("/")

    def test_uses_shortest_mountpoint_outside_boot_and_var_subdirectories(self):
        data = {"blockdevices": [
            node("vda3", "part", GIB, "btrfs", "Datos", [
                "/boot", "/var/x", "/mnt/longer", "[SWAP]", "/mnt/data",
            ]),
            node("vda4", "part", GIB, "ext4", "System data", ["/boot/custom", "/var/cache"]),
        ]}
        unit, = disks.parse_units(data, usage_of=lambda _: None)
        self.assertEqual(unit["montaje"], "/mnt/data")

    def test_normal_unit(self):
        unit = self.units["nvme0n1p3"]
        self.assertEqual(unit["label"], "Sistema")
        self.assertEqual(unit["montaje"], "/")
        self.assertEqual(unit["tipo"], "disco")
        self.assertEqual(unit["usado_pct"], 75.0)
        self.assertEqual(unit["libre"], 100 * GIB)
        self.assertFalse(unit["casi_llena"])

    def test_nearly_full_above_ninety_percent(self):
        unit = self.units["sda1"]
        self.assertEqual(unit["usado_pct"], 95.0)
        self.assertTrue(unit["casi_llena"])

    def test_threshold_is_inclusive(self):
        data = {"blockdevices": [node("sdd1", "part", 100, "ext4", "X", ["/x"])]}
        units = disks.parse_units(data, usage_of=lambda _m: (100, 10, 90))
        self.assertTrue(units[0]["casi_llena"])

    def test_unmounted_usb_with_empty_label(self):
        unit = self.units["sdb1"]
        self.assertEqual(unit["tipo"], "usb")
        self.assertIsNone(unit["montaje"])
        self.assertFalse(unit["montada"])
        self.assertEqual(unit["label"], "sdb1")
        self.assertEqual(unit["total"], 32 * GIB)
        self.assertIsNone(unit["usado_pct"])
        self.assertFalse(unit["casi_llena"])

    def test_label_is_sanitised_data(self):
        data = {"blockdevices": [node("sdc1", "part", 5, "ext4", "A\x1b[31m;$(rm -rf)\n")]}
        unit = disks.parse_units(data)[0]
        self.assertNotIn("\x1b", unit["label"])
        self.assertNotIn("\n", unit["label"])

    def test_garbage_input(self):
        self.assertEqual(disks.parse_units({}), [])
        self.assertEqual(disks.parse_units(None), [])
        self.assertEqual(disks.parse_units({"blockdevices": ["x", None]}), [])


class MountTests(unittest.TestCase):
    UNITS = [{"dispositivo": "/dev/sdb1"}]

    def test_rejects_unknown_or_malformed_device(self):
        runner = MagicMock()
        for device in ("/dev/sdz9", "sdb1", "/dev/sdb1; rm -rf /", None):
            result = disks.mount_unit(device, units=self.UNITS, runner=runner)
            self.assertFalse(result["ok"])
        runner.assert_not_called()

    def test_mount_success_without_shell(self):
        runner = MagicMock(return_value=MagicMock(returncode=0, stdout="Mounted /dev/sdb1 at /run/media/u/USB.\n", stderr=""))
        with patch.object(disks.shutil, "which", return_value="/usr/bin/udisksctl"), \
                patch.dict(disks.os.environ, {"LC_ALL": "es_ES.UTF-8", "LANG": "es_ES.UTF-8"}):
            result = disks.mount_unit("/dev/sdb1", units=self.UNITS, runner=runner)
        self.assertEqual(result, {"ok": True, "montaje": "/run/media/u/USB", "error": ""})
        args, kwargs = runner.call_args
        self.assertEqual(args[0], ["/usr/bin/udisksctl", "mount", "--no-user-interaction", "-b", "/dev/sdb1"])
        self.assertNotIn("shell", kwargs)
        self.assertEqual(kwargs["env"]["LC_ALL"], "C")
        self.assertEqual(kwargs["env"]["LANG"], "es_ES.UTF-8")

    def test_mount_failure(self):
        runner = MagicMock(return_value=MagicMock(returncode=1, stdout="", stderr="Error mounting"))
        with patch.object(disks.shutil, "which", return_value="/usr/bin/udisksctl"):
            result = disks.mount_unit("/dev/sdb1", units=self.UNITS, runner=runner)
        self.assertFalse(result["ok"])


if __name__ == "__main__":
    unittest.main()
