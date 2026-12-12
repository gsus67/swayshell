"""List local and removable drives with usage data for the "This computer" view."""

import json
import os
import re
import shutil
import subprocess
import sys


LSBLK_COLUMNS = "NAME,PATH,LABEL,SIZE,TYPE,FSTYPE,MOUNTPOINTS,RM,HOTPLUG,TRAN,PARTTYPE"
NEARLY_FULL_PERCENT = 90.0
ESP_GUIDS = {"c12a7328-f81f-11d2-ba4b-00a0c93ec93b", "bc13c2ff-59e6-4262-a352-b275fd6f7172"}
BOOT_MOUNTS = ("/boot", "/boot/efi", "/efi")
SKIP_FSTYPES = {
    "swap", "crypto_luks", "lvm2_member", "linux_raid_member", "zfs_member", "isw_raid_member",
    "iso9660", "cdrom", "udf", "squashfs", "erofs",
}
SKIP_TYPES = {"loop", "ram"}
OPTICAL_FSTYPES = {"iso9660", "cdrom", "udf"}
DEVICE_PATH = re.compile(r"^/dev/[A-Za-z0-9._/+-]+$")
CONTROL_CHARS = re.compile(r"[\x00-\x1f\x7f]")
TIMEOUT = 15


def _text(value):
    return CONTROL_CHARS.sub("", value).strip() if isinstance(value, str) else ""


def _flag(value):
    return value in (True, 1, "1", "true")


def _int(value):
    try:
        return max(int(value), 0)
    except (TypeError, ValueError):
        return 0


def _mountpoints(node):
    mounts = node.get("mountpoints")
    if not isinstance(mounts, list):
        mounts = [node.get("mountpoint")]
    return [mount for mount in mounts if isinstance(mount, str) and mount.startswith("/")]


def _usage(mountpoint):
    """Return (total, free, used) in bytes for a mounted path, or None."""
    try:
        stat = os.statvfs(mountpoint)
    except OSError:
        return None
    total = stat.f_blocks * stat.f_frsize
    free = stat.f_bavail * stat.f_frsize
    used = (stat.f_blocks - stat.f_bfree) * stat.f_frsize
    return total, free, used


def _kind(node, parents):
    chain = parents + [node]
    if any(n.get("type") == "rom" for n in chain):
        return "optico"
    if any(str(n.get("tran") or "").lower() == "usb" for n in chain):
        return "usb"
    if any(_flag(n.get("rm")) or _flag(n.get("hotplug")) for n in chain):
        return "usb"
    if any(n.get("type") == "disk" for n in chain):
        return "disco"
    return "otro"


def _excluded(node, name):
    if str(node.get("type") or "") in SKIP_TYPES or name.startswith(("zram", "loop", "ram")):
        return True
    fstype = str(node.get("fstype") or "").lower()
    optical_media = node.get("type") == "rom" and fstype in OPTICAL_FSTYPES
    if not fstype or (fstype in SKIP_FSTYPES and not optical_media) or fstype in ("tmpfs", "ramfs"):
        return True
    if fstype.startswith(("nfs", "cifs", "smb", "fuse")):
        return True
    return str(node.get("parttype") or "").lower() in ESP_GUIDS


def _unit(node, parents, usage_of):
    name = _text(node.get("name"))
    size = _int(node.get("size"))
    if not size or _excluded(node, name):
        return None
    mounts = _mountpoints(node)
    candidates = [
        path for path in mounts
        if path not in BOOT_MOUNTS and not path.startswith(("/boot/", "/var/"))
    ]
    if mounts and not candidates:
        return None
    mount = min(candidates, key=len, default=None)
    label = _text(node.get("label"))
    entry = {
        "nombre": name,
        "label": label or name,
        "dispositivo": _text(node.get("path")) or "/dev/" + name,
        "tipo": _kind(node, parents),
        "montaje": mount,
        "montada": mount is not None,
        "total": size,
        "libre": None,
        "usado_pct": None,
        "casi_llena": False,
    }
    usage = usage_of(mount) if mount else None
    if usage:
        total, free, used = usage
        if not total:
            return None
        entry["total"] = total
        entry["libre"] = free
        denominator = used + free
        percent = round(used * 100.0 / denominator, 1) if denominator else 0.0
        entry["usado_pct"] = percent
        entry["casi_llena"] = percent >= NEARLY_FULL_PERCENT
    return entry


def parse_units(lsblk_data, usage_of=_usage):
    """Turn lsblk --json output into the list of drive cards."""
    units = []

    def walk(nodes, parents):
        for node in nodes if isinstance(nodes, list) else []:
            if not isinstance(node, dict) or str(node.get("type") or "") in SKIP_TYPES:
                continue
            unit = _unit(node, parents, usage_of)
            if unit:
                units.append(unit)
            walk(node.get("children"), parents + [node])

    walk(lsblk_data.get("blockdevices") if isinstance(lsblk_data, dict) else None, [])
    return units


def run_lsblk():
    lsblk = shutil.which("lsblk")
    if not lsblk:
        return {"blockdevices": []}
    try:
        result = subprocess.run(  # noqa: S603 - fixed argv, no shell
            [lsblk, "--json", "--bytes", "--output", LSBLK_COLUMNS],
            capture_output=True, text=True, timeout=TIMEOUT, check=False,
        )
        return json.loads(result.stdout or "{}")
    except (OSError, subprocess.SubprocessError, ValueError):
        return {"blockdevices": []}


def list_units():
    return parse_units(run_lsblk())


def mount_unit(device, units=None, runner=subprocess.run):
    """Mount an unmounted unit through udisks (no root). Returns a result dict."""
    device = device if isinstance(device, str) else ""
    known = {u["dispositivo"] for u in (list_units() if units is None else units)}
    if not DEVICE_PATH.match(device) or device not in known:
        return {"ok": False, "montaje": None, "error": "unknown-device"}
    udisksctl = shutil.which("udisksctl")
    if not udisksctl:
        return {"ok": False, "montaje": None, "error": "udisksctl-missing"}
    try:
        result = runner(
            [udisksctl, "mount", "--no-user-interaction", "-b", device],
            capture_output=True, text=True, timeout=TIMEOUT, check=False,
            env={**os.environ, "LC_ALL": "C"},
        )
    except (OSError, subprocess.SubprocessError):
        return {"ok": False, "montaje": None, "error": "udisksctl-failed"}
    if result.returncode != 0:
        return {"ok": False, "montaje": None, "error": _text(result.stderr)[:200] or "mount-failed"}
    match = re.search(r" at (/.+?)\.?\s*$", result.stdout or "")
    return {"ok": True, "montaje": match.group(1) if match else None, "error": ""}


def main(argv):
    if len(argv) == 2 and argv[1] == "list":
        print(json.dumps(list_units(), ensure_ascii=False))
        return 0
    if len(argv) == 3 and argv[1] == "mount":
        result = mount_unit(argv[2])
        print(json.dumps(result, ensure_ascii=False))
        return 0 if result["ok"] else 1
    print("usage: disks.py list | mount /dev/NAME", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
