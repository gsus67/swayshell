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
    udev-uaccess --setup thermalright-lcd

`--setup` does in one authentication what a module of the closed list `SETUPS` needs as root (Fedora only): it
installs the missing packages written there, from the Fedora repositories and checking their signatures, and then
writes the rule of the device written there, with every check below. The client only gives the ID: packages,
devices and texts are fixed in this file, and no file of the module is opened.

The rule file is 70-swayshell-<vendor>-<product>.rules for `usb` and 70-swayshell-<subsystem>-<vendor>-<product>.rules
for the others, owned by root, mode 0644. `70` comes before 73-seat-late.rules, where `uaccess` is applied.
The `usb` rule matches only the device (`DEVTYPE=="usb_device"`), never what hangs from it. The `hidraw` and
`tty` rules decide with the identifiers of the `usb_id` builtin, which reads the nearest USB interface or
device even when another bus lies in between (a Bluetooth or I2C node below a USB adapter or bridge gets the
identifiers of that adapter or bridge), not with `ATTRS`, which climbs through every parent and would reach
what hangs below a hub with those identifiers. `ATTRS{idVendor}` and `ATTRS{idProduct}` only come first as a
cheap filter, so that the builtin runs for the nodes that have those identifiers above them and not for every
node of the system; the comparison with what `usb_id` exports is what decides. Each rule is two lines, because
udev evaluates the `ENV` matches of a line before its `IMPORT`: one imports, the next one compares (see
`rule_text`).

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
part of sysfs cannot be read; the search goes down inside the plain HID nodes too and links are never followed. Going over a limit is a
refusal too, never a silent cut. The limits of the USB devices of sysfs and of the interfaces of one device
count for every subsystem: the device counts as one whose class cannot be read (storage, status 3). The
limits of the HID walk (its entries and its depth) count only for `hidraw`: the node counts as a foreign one
(status 8); `usb` and `tty` do not use that walk. Those refusals have no way round. A failure before the new file replaces
the old one (the rename) changes nothing and is a plain failure (status 1). From the rename on, any failure
(`restorecon`, the reload, the listing of the devices or a trigger) is uncertain (status 10): udevd may read
the new rule from then on (a reload that fails or times out may have arrived, a trigger that fails or times out
may have sent its event) and a device connected meanwhile may have been tagged, an access that stays until it
is unplugged. The previous file is put back (or the new one deleted), its SELinux context is restored and
udev reloads it, as far as possible (the reload is tried even if `restorecon` fails, but not if the file could
not be put back, so that udev does not read the new rule), but the outcome is the same status 10 whether that
works or not, also when a removal fails after the file was deleted.
After a change (also a
removal) it triggers a `change` event on the device and everything that hangs from it (`--parent-match`), so
that the rule takes effect for what is connected now. Removing the rule does not take away an access that was
already granted: the access of the node that is connected stays until the device is unplugged.
The rule repeats on every event the refusal of the interface classes (`ID_USB_INTERFACES` of `usb_id`: HID
keyboard 03/protocol 01, wireless e0, storage 08, hub 09) and, for `usb`, of the device class (`bDeviceClass`
e0, 09, 08): a keyboard, a wireless controller, a hub or a storage device that shares the identifiers and is
connected later is not tagged, whatever it declares at that moment. The identifiers alone are not unique
(5131:2007 is also registered for a magnetic card reader that types as a keyboard; that condition excludes
it only if it declares the boot protocol of a keyboard, 03/xx/01, and if it does not it is one more case of
the next risk). What remains: a device that shares the identifiers and does not declare the boot protocol
of a keyboard gets the access too; a bridge without HID children when it is checked may get one later (the
check reads what is connected now); `usb_id` reads the `descriptors` file of the device into a buffer of
18 + 65535 bytes, and the 512 bytes are the list it produces (`ID_USB_INTERFACES`, some 72 different
interfaces), so a device made for it with more different interfaces than fit there could leave one out of a
list that is still whole and so pass the condition of the rule (the check at install time reads sysfs and is
not fooled by that); `usb_id` also stops reading the descriptors at one whose length is under 3 (a `break`)
and still closes the list with its final `:`, and the kernel accepts a descriptor of length 2, so a device
made for it that declares a vendor interface, then a descriptor of length 2 and then a keyboard interface
produces `:ff0000:`, a whole list without the keyboard, and passes the condition of the rule (nothing fails
closed in this case); and through usbfs a process of the user can change the configuration of the device (see
docs/MODULOS-EXTERNOS.md). Those two cases need a device built on purpose, with the identifiers of the list,
that someone connects to the computer; what it gets is what the rule gives any device with those identifiers:
the ACL of `uaccess` for the user of the session on the nodes of that device (usbfs for `usb`; hidraw or tty
for the others), also for an interface that declares a keyboard, which the refusal exists to deny. It does not
give root or access to other devices. An empty, missing or cut list is not one of those risks: the rule
requires a whole list (`ID_USB_INTERFACES=="*:??????:"`) before the refusal, and `usb_id` leaves the list
without its final `:` when a descriptor is longer than the whole `descriptors` file less 9 bytes (it compares
with the size of the file, not with what is left), so in those cases it fails closed and tags nothing.
Everything here uses only the standard library and absolute paths: the interpreter runs isolated (`-I`).
"""

import contextlib
import errno
import hashlib
import os
import platform
import re
import signal
import stat
import subprocess
import sys
import tempfile

RULES_DIRECTORY = "/etc/udev/rules.d"
RESTORECON = "/usr/sbin/restorecon"
# Only there when SELinux is enabled.
SELINUX_ENFORCE = "/sys/fs/selinux/enforce"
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
# What `usb_devices` returns when sysfs lists more entries than `MAX_SYSFS_ENTRIES`: nothing is skipped
# silently. The class cannot be read (so it is refused as storage) and there is no path to trigger.
OVERFLOW = {"path": "", "storage": True, "hub": False, "keyboard": False, "wireless": False,
            "foreign_hid": False}
EXIT_STORAGE = 3
EXIT_NOT_CONNECTED = 4
EXIT_HUB = 5
EXIT_KEYBOARD = 6
EXIT_WIRELESS = 7
EXIT_FOREIGN_HID = 8
EXIT_NOT_ALLOWED = 9
EXIT_INCOMPLETE = 10
EXIT_NOT_FEDORA = 11
EXIT_PACKAGES = 12
DNF = "/usr/bin/dnf"
PACKAGE_SECONDS = 1800
GPG_DIRECTORIES = ("/etc/pki/rpm-gpg", "/usr/share/pki/rpm-gpg")
# What `--setup` serves: ID -> ((package, file that shows it is installed)..., device of ALLOWED_DEVICES).
# lib/swayshell/module_setup.py keeps the same list (a test compares them).
SETUPS = {
    "thermalright-lcd": ((("gcc-c++", "/usr/bin/g++"), ("pkgconf-pkg-config", "/usr/bin/pkg-config"),
                          ("qt6-qtbase-devel", "/usr/lib64/pkgconfig/Qt6Core.pc"),
                          ("libusb1-devel", "/usr/lib64/pkgconfig/libusb-1.0.pc")), ("usb", "0416", "5302")),
}
MAX_RULE_BYTES = 4096
FILE_NOT_BACK = "the rule file could not be put back as it was (or deleted when there was none)"
SUBSYSTEMS = ("usb", "hidraw", "tty")
# The only devices this program serves (subsystem, vendor, product). It is closed on purpose: the client and
# the rules of a driver are not trusted. lib/swayshell/udev_uaccess.py keeps the same list (a test compares them).
ALLOWED_DEVICES = frozenset({
    ("usb", "0416", "5302"),     # Thermalright Trofeo display
    ("hidraw", "5131", "2007"),  # CyberPowerPC display
})
# No keyboard goes on the list, not even to open only some of its interfaces: its hidraw node would let any
# process of the user read the keys as they are typed, the administrator password too.
# What every event of the rule refuses, the same classes as the check at install time. `usb_id` writes
# `ID_USB_INTERFACES` as `:CCSSPP:CCSSPP:` (class, subclass, protocol of each interface, lowercase): a HID
# keyboard (class 03, protocol 01), a wireless controller (e0), mass storage (08) and a hub (09). For `usb`
# the class of the device itself is refused too (`bDeviceClass`, two lowercase digits).
REFUSED_INTERFACES = "*:03??01:*|*:e0????:*|*:08????:*|*:09????:*"
REFUSED_DEVICE_CLASSES = "e0|09|08"
# The rule also requires the list to be whole: at least one interface and a final `:`. `usb_id` cuts the list
# when a descriptor is longer than the whole `descriptors` file less 9 bytes (it leaves `:030101`, without the
# final `:`) and a list that is empty or missing matches no refusal either, so without this condition the `!=`
# above would let a keyboard through. A value that does not end in `:CCSSPP:` (or an unset one) does not match,
# so the rule stops there: it fails closed. It is no defence against a descriptor of length 2, after which
# `usb_id` stops reading but still writes the final `:` (see the docstring of this file).
COMPLETE_INTERFACES = "*:??????:"
HEXADECIMAL = re.compile(r"[0-9a-f]{4}")
DIGEST = re.compile(r"[0-9a-f]{64}")
ENVIRONMENT = {"PATH": "/usr/sbin:/usr/bin", "LC_ALL": "C"}
COMMAND_SECONDS = 30
# Ctrl+C, una orden de cierre y el terminal cerrado.
END_SIGNALS = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)
OPTIONS = ("--subsystem", "--vendor", "--product", "--sha256")


class UsageError(Exception):
    """The arguments are not exactly what this program accepts."""


class Refused(Exception):
    """The device read from sysfs is not one this program serves: carries the exit status."""

    def __init__(self, status, reason):
        super().__init__(reason)
        self.status = status


class Incomplete(Exception):
    """Any failure from the rename of the rule on (udevd may read it from then on, so a device may have been
    tagged): its outcome is uncertain, which is told apart from a plain failure (status 10)."""


def rule_text(subsystem, vendor, product):
    """The only rule this program writes, two lines (the device itself for `usb`, never what hangs from it).

    For `hidraw` and `tty` the identity that decides comes from `usb_id`, which reads the USB device nearest to
    the node (`ENV{ID_VENDOR_ID}` and `ENV{ID_MODEL_ID}`): `ATTRS` matches any parent, so with the identifiers
    of a hub it would tag every node below the hub. Before the builtin, though, `ATTRS{idVendor}` and
    `ATTRS{idProduct}` are only a cheap filter: they let through every node with those identifiers somewhere
    above it (the nearest USB device or one farther up), which is a superset of what `usb_id` accepts, so the
    builtin runs only for those nodes and the exact comparison in the second line is what decides; the filter
    never tags anything by itself.
    Every event repeats the refusal of the install-time check (`REFUSED_INTERFACES`, and for `usb` also
    `REFUSED_DEVICE_CLASSES`): a keyboard, a wireless controller, a hub or a storage device that shares the
    identifiers and is connected later is not tagged. Before that comparison the list has to be whole
    (`COMPLETE_INTERFACES`: at least one interface and a final `:`), so an empty, missing or cut list (a
    corrupt descriptor) fails closed instead of passing the refusal.

    The rule has two lines because udev does not evaluate a line in the order it is written: every `ENV` match
    of a line is evaluated before its `ATTR`, `ATTRS` and `IMPORT`, so in one line the comparisons would see
    what an earlier rule left, not what `usb_id` reads. The first line has the cheap comparisons (`ATTR` for
    `usb`, `ATTRS` for the others) and the import, and only when all of it matches does it set the private
    property `.SWAYSHELL_USB_ID` (a name with a dot is not stored). The second line requires that property, so
    it fails closed when the import did not succeed, repeats the restriction to the device and compares what
    was imported.
    """
    device = vendor + ":" + product
    if subsystem == "usb":
        matches = ('SUBSYSTEM=="usb", ENV{DEVTYPE}=="usb_device", ATTR{idVendor}=="' + vendor
                   + '", ATTR{idProduct}=="' + product + '", ATTR{bDeviceClass}!="' + REFUSED_DEVICE_CLASSES + '", ')
        identity = ""
    else:
        matches = ('SUBSYSTEM=="' + subsystem + '", ATTRS{idVendor}=="' + vendor + '", ATTRS{idProduct}=="'
                   + product + '", ')
        identity = 'ENV{ID_VENDOR_ID}=="' + vendor + '", ENV{ID_MODEL_ID}=="' + product + '", '
    return (matches + 'IMPORT{builtin}="usb_id", ENV{.SWAYSHELL_USB_ID}="' + device + '"\n'
            + matches + 'ENV{.SWAYSHELL_USB_ID}=="' + device + '", ' + identity
            + 'ENV{ID_USB_INTERFACES}=="' + COMPLETE_INTERFACES + '", ENV{ID_USB_INTERFACES}!="'
            + REFUSED_INTERFACES + '", TAG+="uaccess"\n')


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


def write_atomically(directory, name, data, placed=None):
    """Write `data` as `name` (root 0644) so a reader sees the old file or the whole new one.

    `placed`, when it is given, receives `name` right after the rename: from then on the new file is in place, so
    a failure of the sync of the directory that follows has to be undone, while one before it changed nothing.
    """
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
    if placed is not None:
        placed.append(name)
    folder = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(folder)
    finally:
        os.close(folder)


def uses_selinux():
    return os.path.exists(SELINUX_ENFORCE) and os.path.exists(RESTORECON)


def relabel(runner, path):
    """`restorecon` on what was just written, only where SELinux and that program are there."""
    if uses_selinux():
        run_command(runner, [RESTORECON, "--", path])


def run_command(runner, argv):
    # En su propia sesión: Ctrl+C o cerrar el terminal no cortan restorecon ni udevadm.
    result = runner(argv, stdin=subprocess.DEVNULL, env=ENVIRONMENT, check=False, timeout=COMMAND_SECONDS,
                    start_new_session=True)
    if result.returncode != 0:
        raise OSError(argv[0] + " failed")


def sysfs_value(directory, name):
    """A small attribute of sysfs (kernel text). Raises `OSError` when it cannot be read."""
    with open(os.path.join(directory, name), "rb") as handle:
        return handle.read(257).decode("utf-8", "replace").strip()


def sysfs_text(directory, name):
    """The same, or None when it cannot be read: only for callers that treat None as the unsafe answer."""
    try:
        return sysfs_value(directory, name)
    except OSError:
        return None


def same_ids(directory, vendor, product):
    """True when the USB device in `directory` has those identifiers.

    A device that is gone (unplugged since it was listed) has not. Any other read error raises `OSError`:
    that device could be the one asked about, so it is never left out in silence.
    """
    try:
        return sysfs_value(directory, "idVendor") == vendor and sysfs_value(directory, "idProduct") == product
    except OSError as error:
        if error.errno in (errno.ENOENT, errno.ENODEV):
            return False
        raise


def interface_classes(directory, device_name):
    """(classes, keyboard) of a USB device: its `bDeviceClass` and every `bInterfaceClass` (`??` when one
    cannot be read), and whether an interface is a HID keyboard (class 03, protocol 01; a HID interface whose
    protocol cannot be read counts as one). More interfaces than `MAX_SYSFS_ENTRIES` is a refusal, never a
    cut: the class of the ones that would not be read counts as unreadable."""
    classes = {(sysfs_text(directory, "bDeviceClass") or UNREADABLE_CLASS).lower()}
    keyboard = False
    try:
        children = sorted(entry for entry in os.listdir(directory) if entry.startswith(device_name + ":"))
    except OSError:
        return classes | {UNREADABLE_CLASS}, keyboard
    if not children:
        # An unauthorized or unconfigured device has no interfaces, whatever its class: unread.
        return classes | {UNREADABLE_CLASS}, keyboard
    if len(children) > MAX_SYSFS_ENTRIES:
        return classes | {UNREADABLE_CLASS}, keyboard
    for child in children:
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
    is limited in depth and in entries, and an error or a limit counts as foreign. That only makes a refusal
    for hidraw (`check_devices`); the other subsystems do not use this result.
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
    says. A list longer than `MAX_SYSFS_ENTRIES` is not cut: it gives one entry without a path whose class
    cannot be read (`OVERFLOW`), so that an installation is refused as storage and a trigger fails.

    An empty list means that no such device is connected, never that sysfs could not be read: a failure to
    list it, to read the identifiers of a device or to resolve its path raises `OSError`. Only a device that
    is gone since it was listed is left out.
    """
    names = sorted(name for name in os.listdir(sysfs) if ":" not in name)
    if len(names) > MAX_SYSFS_ENTRIES:
        return [dict(OVERFLOW)]
    found = []
    for name in names:
        directory = os.path.join(sysfs, name)
        if not same_ids(directory, vendor, product):
            continue
        try:
            real = os.path.realpath(directory, strict=True)
        except FileNotFoundError:
            continue
        classes, keyboard = interface_classes(directory, name)
        found.append({"path": real,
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
            raise Refused(EXIT_STORAGE, "the device has a mass-storage interface (class 08) or a class that "
                                        "cannot be read")
        if item["hub"]:
            raise Refused(EXIT_HUB, "the device is a hub (class 09)")
        if item["keyboard"]:
            raise Refused(EXIT_KEYBOARD, "the device has a HID keyboard interface (class 03, protocol 01)")
        if item["wireless"]:
            raise Refused(EXIT_WIRELESS, "the device is a wireless controller (class e0)")
        if subsystem == "hidraw" and item["foreign_hid"]:
            raise Refused(EXIT_FOREIGN_HID, "a HID node below the device is not a plain USB one")


def reload_udev(runner):
    run_command(runner, [UDEVADM, "control", "--reload"])


def trigger_targets(vendor, product, sysfs=SYSFS_USB, prefix=SYSFS_DEVICES):
    """The sysfs paths of the connected devices with those ids to trigger `change` on.

    A path outside the kernel's device tree (or gone since it was listed) is never passed to udevadm. A
    list that cannot be read, or too long to be read whole, is an error (`OSError`), never an empty or a cut
    list: a device that was not read would keep what the rule gives or takes.
    """
    targets = []
    for device in usb_devices(vendor, product, sysfs):
        if not device["path"] and device["storage"]:
            raise OSError("sysfs lists more USB devices than this program reads")
        if not device["path"].startswith(prefix):
            continue
        try:
            mode = os.stat(device["path"]).st_mode
        except FileNotFoundError:
            continue
        if stat.S_ISDIR(mode):
            targets.append(device["path"])
    return targets


def trigger_changes(runner, vendor, product, sysfs=SYSFS_USB, prefix=SYSFS_DEVICES, done=None):
    """Trigger `change` on each connected device with those ids and all that hangs from it.

    `--parent-match` reaches the children (hidraw, tty); an `--attr-match` would only reach the device.
    `change` and not `add`: the `add` rules of other packages are not run again. `done`, when it is given,
    receives each path before its trigger runs: a trigger that fails or times out may already have sent its
    event, so a failure says which devices may have been reached, not only those whose trigger worked.
    """
    for path in trigger_targets(vendor, product, sysfs, prefix):
        if done is not None:
            done.append(path)
        run_command(runner, [UDEVADM, "trigger", "--action=change", "--parent-match=" + path])


def reload_rules(runner, vendor, product, sysfs=SYSFS_USB, prefix=SYSFS_DEVICES, done=None):
    """Reload the rules and trigger `change` on each connected device with those ids (see `trigger_changes`)."""
    reload_udev(runner)
    trigger_changes(runner, vendor, product, sysfs, prefix, done)


def read_rule(path):
    """The bytes of the rule file that is in place, or None when there is none (to put it back on a failure).

    Anything that is not a small regular file is an error before anything is written. It is opened without
    waiting (`O_NONBLOCK`): a FIFO in its place would otherwise block the open until someone writes to it, and
    it is an error like any other file that is not a regular one.
    """
    try:
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK)
    except FileNotFoundError:
        return None
    try:
        if not stat.S_ISREG(os.fstat(descriptor).st_mode):
            raise OSError("the rule file in place is not a regular file")
    except BaseException:
        os.close(descriptor)
        raise
    with os.fdopen(descriptor, "rb") as handle:
        data = handle.read(MAX_RULE_BYTES + 1)
    if len(data) > MAX_RULE_BYTES:
        raise OSError("the rule file in place is too big to be put back")
    return data


def restore_rule(runner, directory, name, previous):
    """Put the rule file back as `read_rule` found it (or delete it when there was none) and reload udev.

    Returns None when the file and what udev reads are as they were, else what failed. The steps are the
    file, its SELinux context (`restorecon`) and the reload. The reload is attempted even when `restorecon`
    failed (the file is already back, and udev has to read it), but not when the file could not be put back:
    a reload then would make udev read the new rule. Every step that fails is reported.
    """
    path = os.path.join(directory, name)
    failed, placed = [], []
    try:
        if previous is None:
            try:
                os.unlink(path)
            except FileNotFoundError:
                pass
        else:
            write_atomically(directory, name, previous, placed)
    except (OSError, subprocess.SubprocessError):
        if not placed:
            return FILE_NOT_BACK
        # The file is back (the rename was done); only the sync of its directory failed.
        failed.append("the sync of the rules directory")
    if previous is not None:
        try:
            relabel(runner, path)
        except (OSError, subprocess.SubprocessError):
            failed.append("restorecon")
    try:
        reload_udev(runner)
    except (OSError, subprocess.SubprocessError):
        failed.append("the udev reload")
    if failed:
        state = "put back" if previous is not None else "deleted"
        return "the rule file was " + state + ", but " + " and ".join(failed) + " failed"
    return None


@contextlib.contextmanager
def held_signals():
    """Anota Ctrl+C, SIGTERM y SIGHUP en lugar de cortar lo que está en marcha; da la lista de las recibidas."""
    received = []
    previous = {number: signal.signal(number, lambda signum, _frame: received.append(signum))
                for number in END_SIGNALS}
    try:
        yield received
    finally:
        for number, handler in previous.items():
            signal.signal(number, handler)


# El fichero de la regla y lo que lee udev cambian juntos: una señal no los deja a medias.
@held_signals()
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
        try:
            reload_rules(runner, vendor, product, sysfs, prefix)
        except (OSError, subprocess.SubprocessError) as error:
            # The file is gone but udev may still hold the rule, or a device was not triggered: not a plain failure.
            raise Incomplete("the rule file was removed but udev did not finish applying it: "
                             + str(error)) from error
        return 0
    # An installation, before reading sysfs or touching the rules directory: only the closed list.
    if (subsystem, vendor, product) not in ALLOWED_DEVICES:
        raise Refused(EXIT_NOT_ALLOWED, "the device is not on the list of devices this program serves")
    if request["sha256"] != rule_digest(subsystem, vendor, product):
        raise UsageError("sha256 does not match the rule this program writes")
    check_devices(usb_devices(vendor, product, sysfs), subsystem)
    previous = read_rule(path)
    done, placed = [], []
    try:
        write_atomically(directory, name, rule_text(subsystem, vendor, product).encode("ascii"), placed)
        relabel(runner, path)
        reload_udev(runner)
        trigger_changes(runner, vendor, product, sysfs, prefix, done)
    except BaseException as error:
        if not placed:
            # The new file never replaced anything (the failure was before the rename): nothing was changed.
            raise
        # From the rename on, udevd may read the new rule (a reload that failed or timed out may have arrived,
        # and a device connected in that gap is tagged), so any failure from here is uncertain, never a plain
        # one. Put back what was there (or nothing) as far as possible.
        problem = restore_rule(runner, directory, name, previous)
        if problem is not None:
            # `problem` tells apart a file that is not back (the new rule may be in place) from one that is back
            # and whose context, sync or reload failed (the file is as it was; what udev reads may not be).
            raise Incomplete("the change failed (" + str(error) + ") and it could not be undone: " + problem
                             + ("; the new rule may be in place" if problem == FILE_NOT_BACK else "")) from error
        # The previous rule is back, but a device reached by a trigger (or connected after the rename) may have
        # been tagged, and neither can be told here.
        raise Incomplete("the change failed (" + str(error) + ") after the new rule was put in place ("
                         "triggers started on " + str(len(done)) + " devices): the previous rule was put "
                         "back, but a device that was reached or connected meanwhile keeps its access "
                         "until it is unplugged") from error
    return 0


def package_command(names, release, machine, gpg_directories=GPG_DIRECTORIES):
    """The DNF argv that installs `names`: the same repositories and signature checks as scripts/install.sh."""
    version = release.get("VERSION_ID", "")
    if release.get("ID") != "fedora" or not re.fullmatch(r"[0-9]+", version) \
            or not re.fullmatch(r"[A-Za-z0-9_]+", machine):
        raise Refused(EXIT_NOT_FEDORA, "packages are only installed on Fedora")
    paths = [os.path.join(directory, "RPM-GPG-KEY-fedora-" + version + "-" + machine)
             for directory in gpg_directories]
    key = next((path for path in paths if os.path.isfile(path)), None)
    if key is None:
        raise Refused(EXIT_NOT_FEDORA, "the Fedora signing key of this release is missing")
    # The kernel is left alone, but not kernel-headers: the compiler needs it through glibc-devel.
    argv = [DNF, "--no-plugins", "--repo=fedora", "--repo=updates",
            "--exclude=kernel,kernel-core,kernel-modules*,kernel-uki-virt*,kernel-debug*,kernel-rt*,kernel-64k*",
            "--setopt=install_weak_deps=False", "-y"]
    for repo, channel in (("fedora", "fedora-$releasever"), ("updates", "updates-released-f$releasever")):
        argv += ["--setopt=" + repo + ".baseurl=", "--setopt=" + repo + ".mirrorlist=",
                 "--setopt=" + repo + ".metalink=https://mirrors.fedoraproject.org/metalink?repo=" + channel
                 + "&arch=$basearch",
                 "--setopt=" + repo + ".sslverify=True", "--setopt=" + repo + ".pkg_gpgcheck=True",
                 "--setopt=" + repo + ".gpgkey=file://" + key]
    return [*argv, "install", *names]


def operating_system():
    try:
        return platform.freedesktop_os_release()
    except OSError:
        return {}


def setup(arguments, *, runner=subprocess.run, release=None, machine=None, gpg_directories=GPG_DIRECTORIES,
          directory=RULES_DIRECTORY, sysfs=SYSFS_USB, prefix=SYSFS_DEVICES, exists=os.path.exists):
    """`--setup ID`: the missing packages of that recipe and the rule of its device; returns the status."""
    if len(arguments) != 1 or arguments[0] not in SETUPS:
        raise UsageError("setup")
    packages, (subsystem, vendor, product) = SETUPS[arguments[0]]
    names = [name for name, path in packages if not exists(path)]
    rule = rule_text(subsystem, vendor, product).encode("ascii")
    in_place = read_rule(os.path.join(directory, rule_name(subsystem, vendor, product))) == rule
    if names:
        argv = package_command(names, operating_system() if release is None else release,
                               os.uname().machine if machine is None else machine, gpg_directories)
        # Nothing is installed for a device whose rule is going to be refused.
        if not in_place:
            check_devices(usb_devices(vendor, product, sysfs), subsystem)
        # La descarga es lo único que se puede cortar: el sistema aún no se ha tocado.
        try:
            result = runner([*argv, "--downloadonly"], stdin=subprocess.DEVNULL, env=ENVIRONMENT, check=False,
                            timeout=PACKAGE_SECONDS)
        except subprocess.TimeoutExpired as error:
            raise Incomplete("the download of the packages took too long; nothing was installed") from error
        received = []
        if result.returncode == 0:
            # La transacción va sin plazo y en su sesión (no le llega el terminal): cortarla deja el sistema a medias.
            # Tampoco la corta escribir donde ya nadie lee: restore_signals=False le deja SIGPIPE ignorada.
            with held_signals() as received:
                result = runner(argv, stdin=subprocess.DEVNULL, env=ENVIRONMENT, check=False, start_new_session=True,
                                restore_signals=False)
        if result.returncode != 0:
            raise Refused(EXIT_PACKAGES, "the packages could not be installed")
        if received and not in_place:
            raise Incomplete("interrupted: the packages were installed, but not the rule of the device")
    if in_place:
        return 0
    request = {"remove": False, "subsystem": subsystem, "vendor": vendor, "product": product,
               "sha256": rule_digest(subsystem, vendor, product)}
    return execute(request, directory=directory, runner=runner, sysfs=sysfs, prefix=prefix)


def main(argv):
    if os.geteuid() != 0:
        print("udev-uaccess: it has to run as root through pkexec", file=sys.stderr)
        return 1
    os.umask(0o022)
    try:
        if argv[:1] == ["--setup"]:
            return setup(argv[1:])
        return execute(parse(argv))
    except UsageError as error:
        print("udev-uaccess: rejected: " + str(error), file=sys.stderr)
        return 2
    except Refused as error:
        print("udev-uaccess: refused: " + str(error), file=sys.stderr)
        return error.status
    except Incomplete as error:
        print("udev-uaccess: uncertain: " + str(error), file=sys.stderr)
        return EXIT_INCOMPLETE
    except (OSError, subprocess.SubprocessError) as error:
        print("udev-uaccess: failed: " + str(error), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
