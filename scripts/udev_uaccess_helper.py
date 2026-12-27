#!/usr/bin/python3 -I
"""Root helper of the driver permission step: one `uaccess` udev rule for one USB device of a closed list.

Installed once, by root, as /usr/libexec/swayshell/udev-uaccess (root:root 0755; see
scripts/udev_helper_setup.py) and run with `pkexec`. It never reads a file of the user and never runs a
script of a vendor: the arguments are checked with strict expressions and the text of the rule is built here
from a fixed template. The interface shows the same text (and its SHA-256) before asking. `--sha256` is only
a consistency check (this program computes the same hash from the same arguments). What limits this
program is `ALLOWED_DEVICES`: it writes the rule of the devices of that closed list, fixed in this file, and
of no other (status 9), whatever the client asks. Removing is not limited by the list: it never widens
access and only deletes the file of that name, built here from arguments checked with strict expressions,
so it works for any well-formed id. Adding a device means changing swayshell
(this list and the one of lib/swayshell/udev_uaccess.py, which a test compares) and installing the helper
again.

    udev-uaccess --subsystem usb --vendor 0416 --product 5302 --sha256 HASH
    udev-uaccess --remove --subsystem usb --vendor 0416 --product 5302

The rule file is 70-swayshell-<vendor>-<product>.rules for `usb` and 70-swayshell-<subsystem>-<vendor>-<product>.rules
for the others, owned by root, mode 0644. `70` comes before 73-seat-late.rules, where `uaccess` is applied.
The `usb` rule matches only the device (`DEVTYPE=="usb_device"`), never what hangs from it. The `hidraw` and
`tty` rules take the identifiers from the `usb_id` builtin, which reads the nearest USB interface or device
even when another bus lies in between (a Bluetooth or I2C node below a USB adapter or bridge gets the
identifiers of that adapter or bridge), not from `ATTRS`, which climbs through every parent and would reach
what hangs below a hub with those identifiers.

The client is not trusted, so, before writing anything and once the arguments are validated, the list is
checked here as root to install (status 9; a removal is not checked against the list). Then it reads sysfs
as root: the device has to be connected (status 4) and none of its interfaces may be mass storage (class 08,
status 3), a hub (class 09, the device or an interface, status 5), a HID keyboard (class 03, protocol 01,
status 6) or a wireless controller (class e0, the device or an interface, a Bluetooth adapter for example,
status 7), also inside a composite device. A class that cannot be read counts as storage, and a HID interface
whose protocol cannot be read as a keyboard. For `hidraw` it also refuses (status 8) when, below the device,
there is a HID node (`BBBB:VVVV:PPPP.NNNN`) that is not on bus 0003 or does not hang directly from an interface
of that device (a Bluetooth keyboard below an adapter, a HID device behind an I2C bridge, whose adapter hangs
from the HID node of the bridge itself, or a keyboard nested below the HID node of a receiver), or when that
part of sysfs cannot be read; the search goes down inside the plain HID nodes too and links are never followed. Those refusals have no way round. After a change (also a
removal) it triggers a `change` event on the device and everything that hangs from it (`--parent-match`), so
that the rule takes effect for what is connected now. Removing the rule does not take away an access that was
already granted: the access of the node that is connected stays until the device is unplugged.
The rule repeats on every event the refusal of the interface classes (`ID_USB_INTERFACES` of `usb_id`: HID
keyboard 03/protocol 01, wireless e0, storage 08, hub 09) and, for `usb`, of the device class (`bDeviceClass`
e0, 09, 08): a keyboard, a wireless controller, a hub or a storage device that shares the identifiers and is
connected later is not tagged, whatever it declares at that moment. The identifiers alone are not unique
(5131:2007 is also registered for a magnetic card reader that types as a keyboard, which that condition
excludes). What remains: a device that shares the identifiers and does not declare the boot protocol of a
keyboard gets the access too; a bridge without HID children when it is checked may get one later (the check
reads what is connected now); and through usbfs a process of the user can change the configuration of the
device (see docs/MODULOS-EXTERNOS.md).
Everything here uses only the standard library and absolute paths: the interpreter runs isolated (`-I`).
"""

import hashlib
import os
import re
import subprocess
import sys
import tempfile

RULES_DIRECTORY = "/etc/udev/rules.d"
RESTORECON = "/usr/sbin/restorecon"
UDEVADM = "/usr/bin/udevadm"
SYSFS_USB = "/sys/bus/usb/devices"
SYSFS_DEVICES = "/sys/devices/"
STORAGE_CLASS = "08"
HUB_CLASS = "09"
WIRELESS_CLASS = "e0"
HID_CLASS = "03"
KEYBOARD_PROTOCOL = "01"
UNREADABLE_CLASS = "??"
USB_HID_BUS = "0003"
HID_NODE = re.compile(r"([0-9a-f]{4}):[0-9a-f]{4}:[0-9a-f]{4}\.[0-9a-f]{4}", re.IGNORECASE)
MAX_SYSFS_ENTRIES = 1024
MAX_WALK_ENTRIES = 8192
MAX_WALK_DEPTH = 8
EXIT_STORAGE = 3
EXIT_NOT_CONNECTED = 4
EXIT_HUB = 5
EXIT_KEYBOARD = 6
EXIT_WIRELESS = 7
EXIT_FOREIGN_HID = 8
EXIT_NOT_ALLOWED = 9
SUBSYSTEMS = ("usb", "hidraw", "tty")
# The only devices this program serves (subsystem, vendor, product). It is closed on purpose: the client and
# the rules of a driver are not trusted. lib/swayshell/udev_uaccess.py keeps the same list (a test compares them).
ALLOWED_DEVICES = frozenset({
    ("usb", "0416", "5302"),     # Thermalright Trofeo display
    ("hidraw", "1b1c", "2b0d"),  # Corsair
    ("hidraw", "5131", "2007"),  # CyberPowerPC display
})
# What every event of the rule refuses, the same classes as the check at install time. `usb_id` writes
# `ID_USB_INTERFACES` as `:CCSSPP:CCSSPP:` (class, subclass, protocol of each interface, lowercase): a HID
# keyboard (class 03, protocol 01), a wireless controller (e0), mass storage (08) and a hub (09). For `usb`
# the class of the device itself is refused too (`bDeviceClass`, two lowercase digits).
REFUSED_INTERFACES = "*:03??01:*|*:e0????:*|*:08????:*|*:09????:*"
REFUSED_DEVICE_CLASSES = "e0|09|08"
HEXADECIMAL = re.compile(r"[0-9a-f]{4}")
DIGEST = re.compile(r"[0-9a-f]{64}")
ENVIRONMENT = {"PATH": "/usr/sbin:/usr/bin", "LC_ALL": "C"}
COMMAND_SECONDS = 30
OPTIONS = ("--subsystem", "--vendor", "--product", "--sha256")


class UsageError(Exception):
    """The arguments are not exactly what this program accepts."""


class Refused(Exception):
    """The device read from sysfs is not one this program serves: carries the exit status."""

    def __init__(self, status, reason):
        super().__init__(reason)
        self.status = status


def rule_text(subsystem, vendor, product):
    """The only rule this program writes (the device itself for `usb`, never what hangs from it).

    For `hidraw` and `tty` the identifiers come from `usb_id`, which reads the USB device nearest to the node:
    `ATTRS` matches any parent, so with the identifiers of a hub it would tag every node below the hub.
    Every event repeats the refusal of the install-time check (`REFUSED_INTERFACES`, and for `usb` also
    `REFUSED_DEVICE_CLASSES`): a keyboard, a wireless controller, a hub or a storage device that shares the
    identifiers and is connected later is not tagged. The comparison with `usb_id` goes after the one that
    is cheap (`ATTR` for `usb`), so the builtin runs only for the device of the rule.
    """
    if subsystem == "usb":
        return ('SUBSYSTEM=="usb", ENV{DEVTYPE}=="usb_device", ATTR{idVendor}=="' + vendor
                + '", ATTR{idProduct}=="' + product + '", ATTR{bDeviceClass}!="' + REFUSED_DEVICE_CLASSES
                + '", IMPORT{builtin}="usb_id", ENV{ID_USB_INTERFACES}!="' + REFUSED_INTERFACES
                + '", TAG+="uaccess"\n')
    return ('SUBSYSTEM=="' + subsystem + '", IMPORT{builtin}="usb_id", ENV{ID_VENDOR_ID}=="' + vendor
            + '", ENV{ID_MODEL_ID}=="' + product + '", ENV{ID_USB_INTERFACES}!="' + REFUSED_INTERFACES
            + '", TAG+="uaccess"\n')


def rule_name(subsystem, vendor, product):
    middle = "" if subsystem == "usb" else subsystem + "-"
    return "70-swayshell-" + middle + vendor + "-" + product + ".rules"


def rule_digest(subsystem, vendor, product):
    return hashlib.sha256(rule_text(subsystem, vendor, product).encode("ascii")).hexdigest()


def parse(argv):
    """The validated request: {remove, subsystem, vendor, product, sha256}."""
    remove = False
    values = {}
    items = list(argv)
    index = 0
    while index < len(items):
        item = items[index]
        if item == "--remove" and not remove:
            remove = True
            index += 1
        elif item in OPTIONS and item not in values and index + 1 < len(items):
            values[item] = items[index + 1]
            index += 2
        else:
            raise UsageError("arguments")
    if remove and "--sha256" in values:
        raise UsageError("arguments")
    required = ("--subsystem", "--vendor", "--product") if remove else OPTIONS
    if set(values) != set(required):
        raise UsageError("arguments")
    if values["--subsystem"] not in SUBSYSTEMS:
        raise UsageError("subsystem")
    for option in ("--vendor", "--product"):
        if not HEXADECIMAL.fullmatch(values[option]):
            raise UsageError(option[2:])
    if not remove and not DIGEST.fullmatch(values["--sha256"]):
        raise UsageError("sha256")
    return {"remove": remove, "subsystem": values["--subsystem"], "vendor": values["--vendor"],
            "product": values["--product"], "sha256": values.get("--sha256", "")}


def write_atomically(directory, name, data):
    """Write `data` as `name` (root 0644) so a reader sees the old file or the whole new one."""
    os.makedirs(directory, mode=0o755, exist_ok=True)
    descriptor, temporary = tempfile.mkstemp(prefix=".swayshell-", suffix=".tmp", dir=directory)
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fchmod(handle.fileno(), 0o644)
            os.fsync(handle.fileno())
        os.rename(temporary, os.path.join(directory, name))
    except BaseException:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass
        raise
    folder = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(folder)
    finally:
        os.close(folder)


def run_command(runner, argv):
    result = runner(argv, stdin=subprocess.DEVNULL, env=ENVIRONMENT, check=False, timeout=COMMAND_SECONDS)
    if result.returncode != 0:
        raise OSError(argv[0] + " failed")


def sysfs_text(directory, name):
    """A small attribute of sysfs (kernel text), or None when it cannot be read."""
    try:
        with open(os.path.join(directory, name), "rb") as handle:
            return handle.read(257).decode("utf-8", "replace").strip()
    except OSError:
        return None


def interface_classes(directory, device_name):
    """(classes, keyboard) of a USB device: its `bDeviceClass` and every `bInterfaceClass` (`??` when one
    cannot be read), and whether an interface is a HID keyboard (class 03, protocol 01; a HID interface whose
    protocol cannot be read counts as one)."""
    classes = {(sysfs_text(directory, "bDeviceClass") or UNREADABLE_CLASS).lower()}
    keyboard = False
    try:
        children = sorted(entry for entry in os.listdir(directory) if entry.startswith(device_name + ":"))
    except OSError:
        return classes | {UNREADABLE_CLASS}, keyboard
    for child in children[:MAX_SYSFS_ENTRIES]:
        path = os.path.join(directory, child)
        interface_class = (sysfs_text(path, "bInterfaceClass") or UNREADABLE_CLASS).lower()
        classes.add(interface_class)
        if interface_class == HID_CLASS and sysfs_text(path, "bInterfaceProtocol") in {None, "", KEYBOARD_PROTOCOL}:
            keyboard = True
    return classes, keyboard


def foreign_hid(directory, device_name):
    """True when a HID node below the USB device is not a plain USB one, or the tree cannot be read.

    A HID node is named `BBBB:VVVV:PPPP.NNNN` in sysfs. It is plain only when its bus is 0003 and it hangs
    directly from an interface of this device (`<device>:<configuration>.<interface>`); any other one (a
    Bluetooth keyboard below an adapter, bus 0005, a device behind an I2C bridge, bus 0018, or a HID node
    nested below another HID node, as the I2C adapter of a CP2112 or MCP2221 or the keyboard behind a
    Logitech receiver) is foreign, wherever it is. The walk goes down inside the plain nodes too, because the
    kernel hangs what a bridge or a receiver creates from its own HID node. Links are not followed, the walk
    is limited in depth and in entries, and an error or a limit counts as foreign.
    """
    pending = [(directory, 0)]
    budget = MAX_WALK_ENTRIES
    while pending:
        path, depth = pending.pop()
        try:
            with os.scandir(path) as entries:
                for entry in entries:
                    budget -= 1
                    if budget < 0:
                        return True
                    match = HID_NODE.fullmatch(entry.name)
                    if match is not None:
                        own = depth == 1 and os.path.basename(path).startswith(device_name + ":")
                        if match.group(1) != USB_HID_BUS or not own:
                            return True
                    if entry.is_dir(follow_symlinks=False):
                        if depth + 1 > MAX_WALK_DEPTH:
                            return True
                        pending.append((entry.path, depth + 1))
        except OSError:
            return True
    return False


def usb_devices(vendor, product, sysfs=SYSFS_USB):
    """The USB devices connected now with those identifiers.

    [{"path": real sysfs path, "storage": bool, "hub": bool, "keyboard": bool, "wireless": bool,
    "foreign_hid": bool}], read as root from sysfs, whatever the client said. `storage` is true for a
    mass-storage interface (class 08, also in a composite device) and for a class that cannot be read. `hub`
    is true for class 09 (the device or an interface), `keyboard` for a HID keyboard interface (class 03,
    protocol 01), `wireless` for class e0 (the device or an interface) and `foreign_hid` as `foreign_hid`
    says.
    """
    try:
        names = sorted(os.listdir(sysfs))
    except OSError:
        return []
    found = []
    for name in names[:MAX_SYSFS_ENTRIES]:
        directory = os.path.join(sysfs, name)
        if ":" in name or sysfs_text(directory, "idVendor") != vendor or sysfs_text(directory, "idProduct") != product:
            continue
        classes, keyboard = interface_classes(directory, name)
        found.append({"path": os.path.realpath(directory),
                      "storage": STORAGE_CLASS in classes or UNREADABLE_CLASS in classes,
                      "hub": HUB_CLASS in classes, "keyboard": keyboard, "wireless": WIRELESS_CLASS in classes,
                      "foreign_hid": foreign_hid(directory, name)})
    return found


def check_devices(devices, subsystem):
    """Refused unless the device is connected and is not mass storage, a hub, a HID keyboard or a wireless
    controller (and, for `hidraw`, has no HID node that is not a plain USB one).

    There is no way round a refusal. The same order as the user side (storage, hub, keyboard, wireless
    controller, foreign HID node, per device).
    """
    if not devices:
        raise Refused(EXIT_NOT_CONNECTED, "the device is not connected")
    for item in devices:
        if item["storage"]:
            raise Refused(EXIT_STORAGE, "the device has a mass-storage interface (class 08)")
        if item["hub"]:
            raise Refused(EXIT_HUB, "the device is a hub (class 09)")
        if item["keyboard"]:
            raise Refused(EXIT_KEYBOARD, "the device has a HID keyboard interface (class 03, protocol 01)")
        if item["wireless"]:
            raise Refused(EXIT_WIRELESS, "the device is a wireless controller (class e0)")
        if subsystem == "hidraw" and item["foreign_hid"]:
            raise Refused(EXIT_FOREIGN_HID, "a HID node below the device is not a plain USB one")


def reload_rules(runner, vendor, product, sysfs=SYSFS_USB, prefix=SYSFS_DEVICES):
    """Reload the rules and trigger `change` on each connected device with those ids and all that hangs from it.

    `--parent-match` reaches the children (hidraw, tty); an `--attr-match` would only reach the device.
    `change` and not `add`: the `add` rules of other packages are not run again.
    """
    run_command(runner, [UDEVADM, "control", "--reload"])
    for device in usb_devices(vendor, product, sysfs):
        # A path outside the kernel's device tree (or gone since it was listed) is never passed to udevadm.
        if device["path"].startswith(prefix) and os.path.isdir(device["path"]):
            run_command(runner, [UDEVADM, "trigger", "--action=change", "--parent-match=" + device["path"]])


def execute(request, *, directory=RULES_DIRECTORY, runner=subprocess.run, sysfs=SYSFS_USB,
            prefix=SYSFS_DEVICES):
    """Install the rule of a device of the closed list, or remove that of any well-formed id; returns the status."""
    subsystem, vendor, product = request["subsystem"], request["vendor"], request["product"]
    name = rule_name(subsystem, vendor, product)
    path = os.path.join(directory, name)
    # A removal never widens access and only deletes the file this program names from validated arguments, so
    # it needs no list: it works for any well-formed id (a rule left by an older version of the list goes too).
    if request["remove"]:
        try:
            os.unlink(path)
        except FileNotFoundError:
            pass
        reload_rules(runner, vendor, product, sysfs, prefix)
        return 0
    # An installation, before reading sysfs or touching the rules directory: only the closed list.
    if (subsystem, vendor, product) not in ALLOWED_DEVICES:
        raise Refused(EXIT_NOT_ALLOWED, "the device is not on the list of devices this program serves")
    if request["sha256"] != rule_digest(subsystem, vendor, product):
        raise UsageError("sha256 does not match the rule this program writes")
    check_devices(usb_devices(vendor, product, sysfs), subsystem)
    write_atomically(directory, name, rule_text(subsystem, vendor, product).encode("ascii"))
    run_command(runner, [RESTORECON, "--", path])
    reload_rules(runner, vendor, product, sysfs, prefix)
    return 0


def main(argv):
    if os.geteuid() != 0:
        print("udev-uaccess: it has to run as root through pkexec", file=sys.stderr)
        return 1
    os.umask(0o022)
    try:
        return execute(parse(argv))
    except UsageError as error:
        print("udev-uaccess: rejected: " + str(error), file=sys.stderr)
        return 2
    except Refused as error:
        print("udev-uaccess: refused: " + str(error), file=sys.stderr)
        return error.status
    except (OSError, subprocess.SubprocessError) as error:
        print("udev-uaccess: failed: " + str(error), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
