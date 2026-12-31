"""The system step of a driver: a `uaccess` udev rule for its device, generated and never copied.

A driver may ship `instalar-permisos.sh` and a `.rules` file of its vendor. Nothing of that is ever run, and
root never reads it: this module only *analyses* the text (once, as the user), keeps the vendor, the product
and the subsystem of each device, and builds the rule itself from a fixed template. What the person reviews
is the generated rule; the privileged helper builds the same text from the same arguments. The SHA-256 is
only shown so that the text can be compared, and the helper checks it as a consistency test: it is not what
limits the helper. What limits it is a closed list of devices (`ALLOWED_DEVICES`: subsystem, vendor and
product), fixed in the helper itself as root: it writes the fixed template for those devices and for no
other. Removing the rule is always possible for a well-formed id, on the list or not: it never widens access
and only deletes the file the helper names itself. This module keeps the same list (a test compares them) and
rejects the installation of any other device, even one the driver declares, with a clear message. Adding a device means changing swayshell
(both lists) and installing the helper again.

The rule of a `usb` device matches the device itself (`DEVTYPE=="usb_device"`) and never what hangs from it
(disks, input, sound), but it gives raw access to the device through usbfs. The rule of a `hidraw` or `tty`
node decides with the identifiers that the `usb_id` builtin reads from the nearest USB interface or device,
not with those of every parent (as `ATTRS`, which climbs through every parent, would), so it never reaches
the nodes of another USB device that hangs below a device with those identifiers (`ATTRS{idVendor}` and
`ATTRS{idProduct}` only come first as a cheap filter, so that the builtin runs for the nodes that have those
identifiers above them and not for every node of the system). Each rule is two lines, because udev evaluates
the `ENV` matches of a line before its `IMPORT`: one imports, the next one compares (see `rule_text`).
`usb_id` does not stop at another bus, though: a
Bluetooth or I2C node below a USB adapter or bridge gets the identifiers of the adapter or bridge. A request
for hidraw or tty never produces the usbfs rule, even when the vendor's rule also says `SUBSYSTEMS=="usb"`.

So the identity of the connected device is read from sysfs as the user and shown, and a device is refused (no
way to skip it) when it has a mass-storage interface (class 08), is a hub (class 09, also as an interface), has
a HID keyboard interface (class 03, protocol 01; an unreadable protocol counts as a keyboard), is a wireless
controller (class e0, the device or an interface; a Bluetooth adapter, for every subsystem), or has a class
that cannot be read; all of that also inside a composite device. For hidraw it is also refused when, below the
USB device, there is a HID node (`BBBB:VVVV:PPPP.NNNN`) that is not on bus 0003 or does not hang directly from
an interface of that device (also one nested below another HID node: the I2C adapter of a CP2112 or MCP2221
hangs from the HID node of the bridge, and the keyboard behind a receiver from the one of the receiver), or when
that part of sysfs cannot be read (links are not followed). Going over a limit is a refusal too, never a
silent cut. The limits of the USB devices of sysfs and of the interfaces of one device count for every
subsystem: the device counts as one whose class cannot be read (storage, status 3). The limits of the HID
walk (its entries and its depth) count only for hidraw: the node counts as a foreign one (status 8); usb and
tty do not use that walk. The helper checks the same in sysfs as
root: its client is not trusted. A failure before the new file replaces the old one (the rename) changes
nothing and is a plain failure (status 1). From the rename on, any failure (`restorecon`, the reload, the
listing of the devices or a trigger) is uncertain (status 10): udevd may read the new rule from then on (a
reload that failed or timed out may have arrived, a trigger that failed may have sent its event) and a device
connected meanwhile may have been tagged. The helper puts the previous file back as far as it can, but the
answer is status 10 whether that works or not, and the state is read again.

The written rule repeats that refusal on every event (the interface classes through `ID_USB_INTERFACES`, and
for `usb` the device class through `bDeviceClass`), so a keyboard, a wireless controller, a hub or a storage
device that shares the identifiers and is connected later is not tagged. The identifiers alone are not unique:
5131:2007 is also registered for a magnetic card reader that types as a keyboard; that condition excludes it
only if it declares the boot protocol of a keyboard (03/xx/01), and if it does not it is one more case of the
risk below.

Risks that remain, and that are documented in docs/MODULOS-EXTERNOS.md: a counterfeit device that is connected
later with the same identifiers and does not declare a keyboard boot protocol, a wireless, hub or storage
class gets the access (the check reads what is connected now); a bridge without HID children when it is
checked may get one later; `usb_id` reads the `descriptors` file of the device into a buffer of 18 + 65535
bytes, and the 512 bytes are the list it produces (`ID_USB_INTERFACES`, some 72 different interfaces), so a
device made for it with more different interfaces than fit there could leave one out of a list that is still
whole and so pass the condition of the rule (the check at install time reads sysfs and is not fooled by that);
`usb_id` also stops reading the descriptors at one whose length is under 3 (a `break`) and still closes the
list with its final `:`, and the kernel accepts a descriptor of length 2, so a device made for it that declares
a vendor interface, then a descriptor of length 2 and then a keyboard interface produces `:ff0000:`, a whole
list without the keyboard, and passes the condition of the rule (nothing fails closed in this case); those two
cases need a device built on purpose, with the identifiers of the list, that someone connects to the computer,
and what it gets is what the rule gives any device with those identifiers: the ACL of `uaccess` for the user of
the session on the nodes of that device (usbfs for `usb`; hidraw or tty for the others), also for an interface
that declares a keyboard, which the refusal exists to deny (it does not give root or access to other devices);
a list that is empty, missing or cut is not one of those risks: the rule requires a whole list
(`ID_USB_INTERFACES=="*:??????:"`) before the refusal, and `usb_id` leaves the list without its final `:` when
a descriptor is longer than the whole `descriptors` file less 9 bytes (it compares with the size of the file,
not with what is left), so in those cases it fails closed and tags nothing; usbfs lets a process of the user change the
configuration of the device; the ACL that `uaccess` grants to a node that already exists
stays until the device is unplugged, also after the rule is removed (the `change` event the helper triggers
does not take it away; removing the rule only stops granting it to what is connected later); and a keyboard
that does not declare the HID boot protocol cannot be told from sysfs.

Anything this module cannot represent exactly is rejected with the reason: `RUN`, `PROGRAM`, `IMPORT`,
`ENV`, `GOTO`, `OWNER` and `GROUP`, a `MODE` more permissive than 0660, attributes other than the vendor and
the product, and any line it does not recognise.

Nothing here runs when the shell starts: it is called when the person asks for the step of a driver.
"""

import errno
import hashlib
import os
import re
import stat
import subprocess
import traceback

from swayshell import privileged_unit
from swayshell.i18n import t
from swayshell.manifest import plain_text

SCRIPT_NAME = "instalar-permisos.sh"
RULES_SUFFIX = ".rules"
HELPER = "/usr/libexec/swayshell/udev-uaccess"
# What `installed_rule` answers for a file with the name of the rule and another text.
OTHER_TEXT = "other"
PKEXEC = "/usr/bin/pkexec"
SYSTEMD_RUN = "/usr/bin/systemd-run"
RULES_DIRECTORY = "/etc/udev/rules.d"
SYSFS_USB = "/sys/bus/usb/devices"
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
# What `connected_devices` returns when sysfs lists more entries than `MAX_SYSFS_ENTRIES`: nothing is skipped
# silently. The class cannot be read, so the device is refused as storage.
OVERFLOW = {"manufacturer": "-", "product": "-", "classes": [UNREADABLE_CLASS], "storage": True, "hub": False,
            "keyboard": False, "wireless": False, "foreign_hid": False}
SUBSYSTEMS = ("usb", "hidraw", "tty")
MAX_FILE_BYTES = 256 * 1024
MAX_RULES_FILES = 8
MAX_DEVICES = 16
MAX_LINES = 4000
MAX_LINE_CHARS = 4096
CHANGE_TIMEOUT_SECONDS = 120
# What every event of the rule refuses, the same as the helper (a test compares them): see
# scripts/udev_uaccess_helper.py.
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
# Exit statuses of pkexec: 126 is the person dismissing the authentication dialog; 127 is no authorization (not
# authorized, no authentication agent) or an error executing the command, so it is not a cancelled dialog.
PKEXEC_CANCELLED = (126,)
PKEXEC_NOT_AUTHORIZED = 127
# Exit status of the helper when it rejects the request (arguments or a digest that is not the rule it writes,
# before it changes anything): a helper installed from another version of swayshell answers it for a request
# of this one, so the person has to install it again.
HELPER_REJECTED = 2
# Exit statuses of the helper when it refuses: mass storage, no device, a hub, a HID keyboard, a wireless
# controller, a HID node that is not a plain USB one (all after reading sysfs as root), and a device that is
# not on its list (when installing, before reading anything; a removal is never refused for that).
HELPER_NOT_CONNECTED = 4
HELPER_REFUSALS = {3: "udev.storage", HELPER_NOT_CONNECTED: "udev.not_connected", 5: "udev.hub",
                   6: "udev.keyboard", 7: "udev.wireless", 8: "udev.foreign_hid", 9: "udev.not_allowed"}
# Exit status of the helper for any failure from the rename of the rule on (udevd may read it from then on and a
# device may have been tagged, whether or not the previous file could be put back), and for a removal that failed
# after the file was deleted: not a refusal and not a plain failure.
HELPER_INCOMPLETE = 10
# The only devices the step serves (subsystem, vendor, product): the same list the helper has, fixed there as
# root (scripts/udev_uaccess_helper.py; a test compares them).
ALLOWED_DEVICES = frozenset({
    ("usb", "0416", "5302"),     # Thermalright Trofeo display
    ("hidraw", "5131", "2007"),  # CyberPowerPC display
})
# No keyboard goes on the list, not even to open only some of its interfaces: its hidraw node would let any
# process of the user read the keys as they are typed, the administrator password too.

FORBIDDEN_KEYS = frozenset({"RUN", "PROGRAM", "IMPORT", "ENV", "GOTO", "OWNER", "GROUP"})
# Keys that only narrow what the vendor's rule matches: the generated rule is the device's, so they are not carried over.
IGNORED_KEYS = frozenset({"ACTION", "DRIVER", "DRIVERS", "KERNEL", "KERNELS", "SYMLINK", "TAG"})
ATTRIBUTES = {"idVendor": "vendor", "idProduct": "product"}
ASSIGNMENT_TEXT = r'([A-Za-z_]+)(?:\{([^{}"]*)\})?\s*(==|!=|\+=|-=|:=|=)\s*"([^"\\]*)"\s*(?:,|$)'
TOKEN = re.compile(r'\s*' + ASSIGNMENT_TEXT)
# To search inside a line of the script: a match starts only at the start of a word, never on the spaces before
# it or in the middle of one, so that a long run of either does not make the search quadratic.
SCRIPT_TOKEN = re.compile(r'(?<![A-Za-z_])' + ASSIGNMENT_TEXT)
FORBIDDEN_TOKEN = re.compile(r'\b(RUN|PROGRAM|IMPORT|ENV|GOTO|OWNER|GROUP)\b(?:\{[^{}"]*\})?\s*'
                             r'(?:==|!=|\+=|-=|:=|=)\s*["\']')
MODE_ASSIGNMENT = re.compile(r'\bMODE\s*(==|!=|\+=|-=|:=|=)\s*"([^"\\]*)"')
DEVICE_LINE = re.compile(r"idVendor|idProduct")


class Rejected(Exception):
    """The text cannot be represented exactly as the fixed rule: carries the translated reason."""


def rule_text(subsystem, vendor, product):
    """The only rule that is ever written, two lines (the same template as scripts/udev_uaccess_helper.py).

    For `usb` it is the device itself: with `SUBSYSTEMS=="usb"` and `ATTRS` it would also tag every node that
    hangs from the device (disks, input, sound), which the vendor's rule did not. For `hidraw` and `tty` the
    identity that decides comes from `usb_id`, which reads the USB device nearest to the node
    (`ENV{ID_VENDOR_ID}` and `ENV{ID_MODEL_ID}`): `ATTRS` matches any parent, so with the identifiers of a hub
    it would tag every node below the hub. Before the builtin, though, `ATTRS{idVendor}` and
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


def logical_lines(text, source):
    """The lines of `text` with a trailing backslash joined to the next one, as (number, text)."""
    lines = text.splitlines()
    if len(lines) > MAX_LINES:
        raise Rejected(t("udev.too_long", file=plain_text(source, 80)))
    joined, number, pending = [], 0, ""
    for index, line in enumerate(lines, 1):
        number = number or index
        if line.endswith("\\"):
            pending += line[:-1] + " "
            continue
        joined.append((number, pending + line))
        number, pending = 0, ""
    if pending:
        joined.append((number, pending))
    if any(len(line) > MAX_LINE_CHARS for _number, line in joined):
        raise Rejected(t("udev.line_too_long", file=plain_text(source, 80)))
    return joined


def tokens_of(line):
    """The (key, attribute, operator, value) tokens of one rule line; None unless all of it is recognised."""
    found, position = [], 0
    while position < len(line):
        match = TOKEN.match(line, position)
        if match is None:
            return None
        found.append((match.group(1), match.group(2), match.group(3), match.group(4)))
        position = match.end()
    return found


def check_mode(operator, value, where):
    """Rejected unless `MODE` is an octal assignment that grants nothing beyond 0660."""
    if operator not in {"=", ":="} or not re.fullmatch(r"[0-7]{3,4}", value):
        raise Rejected(t("udev.mode_invalid", **where))
    if int(value, 8) & ~0o660:
        raise Rejected(t("udev.mode_permissive", mode=value, **where))


def device_of(tokens, source, number):
    """(subsystem, vendor, product) of one recognised rule line, or Rejected."""
    where = {"file": plain_text(source, 80), "line": number}
    values, subsystem, subsystems, kernels = {}, "", "", []
    for key, attribute, operator, value in tokens:
        name = key.upper()
        if name in FORBIDDEN_KEYS:
            raise Rejected(t("udev.forbidden_key", key=name, **where))
        if key == "MODE":
            check_mode(operator, value, where)
        elif key in {"ATTR", "ATTRS"}:
            if attribute not in ATTRIBUTES or operator != "==" or not re.fullmatch(r"[0-9A-Fa-f]{4}", value):
                raise Rejected(t("udev.attribute_unsupported", **where))
            if ATTRIBUTES[attribute] in values:
                raise Rejected(t("udev.repeated", **where))
            values[ATTRIBUTES[attribute]] = value.lower()
        elif key in {"SUBSYSTEM", "SUBSYSTEMS"}:
            if operator != "==" or value not in SUBSYSTEMS:
                raise Rejected(t("udev.subsystem_unsupported", **where))
            if key == "SUBSYSTEM":
                subsystem = value
            else:
                subsystems = value
        elif key in IGNORED_KEYS:
            if key in {"KERNEL", "KERNELS"} and operator == "==":
                kernels.append(value)
        else:
            raise Rejected(t("udev.key_unsupported", key=plain_text(key, 40), **where))
    if "vendor" not in values or "product" not in values:
        raise Rejected(t("udev.no_ids", **where))
    chosen = subsystem or subsystems
    guesses = {guess for guess in (kernel_subsystem(item) for item in kernels) if guess}
    if len(guesses) > 1 or (guesses and chosen in {"hidraw", "tty"} and chosen not in guesses):
        raise Rejected(t("udev.subsystem_unsupported", **where))
    if guesses:
        # A request for hidraw or tty (`KERNEL=="hidraw*"`, `ttyUSB*`) is never the usbfs rule, whatever the
        # `SUBSYSTEMS=="usb"` of the vendor says: the usbfs rule is the broadest one.
        chosen = next(iter(guesses))
    if not chosen:
        raise Rejected(t("udev.no_subsystem", **where))
    return chosen, values["vendor"], values["product"]


def kernel_subsystem(pattern):
    """The subsystem a kernel-name pattern implies (`ttyUSB*`, `hidraw*`), or ""."""
    if pattern.startswith(("ttyUSB", "ttyACM")):
        return "tty"
    if pattern.startswith("hidraw"):
        return "hidraw"
    return ""


def analyse_rules(text, source):
    """The devices of a `.rules` file; every line has to be recognised or the whole file is rejected."""
    devices = []
    for number, line in logical_lines(text, source):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        tokens = tokens_of(stripped)
        if tokens is None:
            raise Rejected(t("udev.unrecognised", file=plain_text(source, 80), line=number))
        devices.append(device_of(tokens, source, number))
    return devices


def analyse_script(text, source):
    """The devices written inside the vendor's script, which is only read: never run.

    A line that mentions a vendor or a product has to be a rule written out as a whole; a line that
    sets any of the forbidden keys is rejected whatever else it says.
    """
    devices = []
    for number, line in logical_lines(text, source):
        if FORBIDDEN_TOKEN.search(line):
            key = FORBIDDEN_TOKEN.search(line).group(1)
            raise Rejected(t("udev.forbidden_key", key=key, file=plain_text(source, 80), line=number))
        if not DEVICE_LINE.search(line):
            continue
        # Wherever it sits in the line (inside quotes of an `echo`, for example), a MODE is checked.
        for mode in MODE_ASSIGNMENT.finditer(line):
            check_mode(mode.group(1), mode.group(2), {"file": plain_text(source, 80), "line": number})
        tokens =[(match.group(1), match.group(2), match.group(3), match.group(4))
                  for match in SCRIPT_TOKEN.finditer(line)]
        if not tokens:
            raise Rejected(t("udev.unrecognised", file=plain_text(source, 80), line=number))
        devices.append(device_of(tokens, source, number))
    return devices


def read_once(directory_fd, name):
    """The text of a regular file of the module, read one time; a link or a large file is rejected."""
    try:
        descriptor = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK, dir_fd=directory_fd)
    except OSError as error:
        raise Rejected(t("udev.unreadable", file=plain_text(name, 80))) from error
    with os.fdopen(descriptor, "rb") as handle:
        if not stat.S_ISREG(os.fstat(handle.fileno()).st_mode):
            raise Rejected(t("udev.not_regular", file=plain_text(name, 80)))
        data = handle.read(MAX_FILE_BYTES + 1)
    if len(data) > MAX_FILE_BYTES:
        raise Rejected(t("udev.too_big", file=plain_text(name, 80)))
    try:
        return data.decode("utf-8"), hashlib.sha256(data).hexdigest()
    except UnicodeDecodeError as error:
        raise Rejected(t("udev.not_text", file=plain_text(name, 80))) from error


def installed_rule(subsystem, vendor, product, directory=RULES_DIRECTORY):
    """Whether the generated rule is in place: True (a regular file with exactly that text), False (no file),
    `OTHER_TEXT` (a regular file of that name with another text: an older rule or a change made by hand, which
    can be removed) or None when that cannot be known (it cannot be read, or it is not a regular file)."""
    path = os.path.join(directory, rule_name(subsystem, vendor, product))
    expected = rule_text(subsystem, vendor, product).encode("ascii")
    try:
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK)
    except FileNotFoundError:
        return False
    except OSError:
        return None
    try:
        if not stat.S_ISREG(os.fstat(descriptor).st_mode):
            return None
        data = os.read(descriptor, len(expected) + 1)
    except OSError:
        return None
    finally:
        os.close(descriptor)
    return True if data == expected else OTHER_TEXT


def helper_missing():
    """True only when the privileged helper is certainly not there (it is installed by hand, once).

    `pkexec` answers 127 both when it cannot run the program and when the person was not authorized, so a
    missing helper is told apart before starting anything. Any other error leaves the answer to `pkexec`.
    """
    try:
        os.stat(HELPER)
    except FileNotFoundError:
        return True
    except OSError:
        return False
    return False


def sysfs_value(directory, name):
    """A small attribute of sysfs (kernel text). Raises `OSError` when it cannot be read."""
    with open(os.path.join(directory, name), "rb") as handle:
        return handle.read(257).decode("utf-8", "replace").strip()


def sysfs_text(directory, name):
    """The same, or None when it cannot be read: only where None refuses or is shown as unknown."""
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
    if "00" in classes and not children:
        # Class 00 means "see the interfaces", and an unauthorized or unconfigured device has none: unread.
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
    for hidraw (`refusal_key`); the other subsystems do not use this result.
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


def refusal_key(device, subsystem):
    """The key of the message that refuses a connected device, or "" when it is not refused.

    Mass storage (and a class that cannot be read), a hub, a HID keyboard and a wireless controller are
    refused for every subsystem, and a HID node that is not a plain USB one also for hidraw, with no way round
    it: usbfs would give a process of the user the disk, the power and reset of the ports of the hub, the keys
    that are typed or the radio, and the identifiers of an adapter or bridge would also reach the Bluetooth or
    I2C nodes below it.
    """
    if device["storage"]:
        return "udev.storage"
    if device["hub"]:
        return "udev.hub"
    if device["keyboard"]:
        return "udev.keyboard"
    if device["wireless"]:
        return "udev.wireless"
    if subsystem == "hidraw" and device["foreign_hid"]:
        return "udev.foreign_hid"
    return ""


def connected_devices(vendor, product, sysfs=SYSFS_USB):
    """The USB devices connected now with those identifiers, read from sysfs as the user (nothing is run).

    [{"manufacturer", "product", "classes": [text], "storage": bool, "hub": bool, "keyboard": bool,
    "wireless": bool, "foreign_hid": bool}]. `storage` is true for a mass-storage interface (class 08, also in
    a composite device) and for a class that cannot be read: it fails closed. `hub` is true for class 09 (the
    device or an interface), `keyboard` for a HID keyboard interface (class 03, protocol 01), `wireless` for
    class e0 (the device or an interface) and `foreign_hid` as `foreign_hid` says. A list longer than
    `MAX_SYSFS_ENTRIES` is not cut: it gives one entry (`OVERFLOW`) whose class cannot be read, so that it is
    refused as storage.

    An empty list means that no such device is connected, never that sysfs could not be read: a failure to
    list it or to read the identifiers of a device raises `OSError`. Only a device that is gone since it was
    listed is left out.
    """
    names = sorted(name for name in os.listdir(sysfs) if ":" not in name)
    if len(names) > MAX_SYSFS_ENTRIES:
        return [dict(OVERFLOW)]
    found = []
    for name in names:
        directory = os.path.join(sysfs, name)
        if not same_ids(directory, vendor, product):
            continue
        classes, keyboard = interface_classes(directory, name)
        found.append({
            "manufacturer": plain_text(sysfs_text(directory, "manufacturer") or "-", 80),
            "product": plain_text(sysfs_text(directory, "product") or "-", 80),
            "classes": sorted(plain_text(item, 8) for item in classes),
            "storage": STORAGE_CLASS in classes or UNREADABLE_CLASS in classes,
            "hub": HUB_CLASS in classes,
            "keyboard": keyboard,
            "wireless": WIRELESS_CLASS in classes,
            "foreign_hid": foreign_hid(directory, name),
        })
    return found


def identity_text(devices):
    """What was read of the connected device(s), as shown to the person."""
    if not devices:
        return t("udev.not_connected_state")
    return "; ".join(t("udev.identity", manufacturer=item["manufacturer"], product=item["product"],
                       classes=", ".join(item["classes"])) for item in devices)


def first_refusal(devices, subsystem):
    """The key of the message that refuses any of the connected devices for that subsystem, or ""."""
    return next((key for key in (refusal_key(device, subsystem) for device in devices) if key), "")


def blocked_text(devices, subsystem):
    key = first_refusal(devices, subsystem)
    return t(key) if key else ""


def plan(module_directory, *, rules_directory=RULES_DIRECTORY, sysfs=SYSFS_USB):
    """What the step would do for the module in `module_directory`, from one read of its files.

    {"available": bool, "rejected": [text], "devices": [{subsystem, vendor, product, name, rule,
    sha256, installed, connected, identity, blocked}], "script": {name, sha256}, "rules": [{name, sha256}]}.
    `installed` is what `installed_rule` answers: true, false, "other" or null.
    `connected` and `identity` come from sysfs; `blocked` is "" or the reason the device is refused
    (not on `ALLOWED_DEVICES`, whether it is connected or not, or else mass storage, a hub, a HID keyboard, a
    wireless controller or, for hidraw, a HID node that is not a plain USB one). It only limits installing:
    removing a rule that is in place is always possible. Nothing is written or run.

    What cannot be read is never shown as absent: `installed` is None when the state of the rule is unknown;
    when sysfs cannot be read `connected` is false and `identity` and `blocked` say so; and a module folder
    that is there but cannot be opened is `rejected`.
    """
    result = {"available": False, "rejected": [], "devices": [], "script": None, "rules": []}
    try:
        folder = os.open(module_directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    except OSError as error:
        if error.errno in (errno.ENOENT, errno.ENOTDIR, errno.ELOOP):
            return result  # there is no folder there (a link is not followed): the driver has no step
        result["available"] = True
        name = plain_text(os.path.basename(str(module_directory)), 80)
        result["rejected"].append(t("udev.unreadable", file=name))
        return result
    try:
        with os.scandir(folder) as entries:
            listing = list(entries)
        names = sorted(entry.name for entry in listing if entry.is_file(follow_symlinks=False))
        links = sorted(entry.name for entry in listing if entry.is_symlink())
        rules = [name for name in names if name.endswith(RULES_SUFFIX)]
        if SCRIPT_NAME not in names and SCRIPT_NAME not in links:
            return result
        result["available"] = True
        found = set()
        try:
            for name in links:
                if name == SCRIPT_NAME or name.endswith(RULES_SUFFIX):
                    raise Rejected(t("udev.link", file=plain_text(name, 80)))
            if len(rules) > MAX_RULES_FILES:
                raise Rejected(t("udev.too_many_files"))
            if not rules:
                raise Rejected(t("udev.no_rules"))
            text, digest = read_once(folder, SCRIPT_NAME)
            result["script"] = {"name": SCRIPT_NAME, "sha256": digest}
            found.update(analyse_script(text, SCRIPT_NAME))
            for name in rules:
                text, digest = read_once(folder, name)
                result["rules"].append({"name": plain_text(name, 80), "sha256": digest})
                found.update(analyse_rules(text, name))
            if not found:
                raise Rejected(t("udev.no_devices"))
            if len(found) > MAX_DEVICES:
                raise Rejected(t("udev.too_many_devices", limit=MAX_DEVICES))
        except Rejected as error:
            result["rejected"].append(str(error))
            return result
        for subsystem, vendor, product in sorted(found):
            try:
                connected = connected_devices(vendor, product, sysfs)
                identity, blocked = identity_text(connected), blocked_text(connected, subsystem)
            except OSError:
                traceback.print_exc()
                connected = []
                identity, blocked = t("udev.identity_unreadable"), t("udev.sysfs_unreadable")
            result["devices"].append({
                "subsystem": subsystem, "vendor": vendor, "product": product,
                "name": rule_name(subsystem, vendor, product), "rule": rule_text(subsystem, vendor, product),
                "sha256": rule_digest(subsystem, vendor, product),
                "installed": installed_rule(subsystem, vendor, product, rules_directory),
                "connected": bool(connected), "identity": identity,
                "blocked": (t("udev.not_allowed") if (subsystem, vendor, product) not in ALLOWED_DEVICES
                            else blocked),
            })
        return result
    finally:
        os.close(folder)


class Interrupted(Exception):
    """The wait for the privileged command failed after it started: the change may have been made."""


def run_client(args, *, stdin, stdout, stderr, timeout):
    """Like `subprocess.run`, but any error after the start is `Interrupted` (or a timeout)."""
    with subprocess.Popen(args, stdin=stdin, stdout=stdout, stderr=stderr) as process:  # noqa: S603 - fixed argv
        try:
            process.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            process.kill()
            raise
        except Exception as error:  # reraises - any failure of the wait means the change may have been made.
            process.kill()
            raise Interrupted(type(error).__name__ + ": " + str(error)) from error
        except BaseException:  # reraises - stop the client and let the interruption go on.
            process.kill()
            raise
    return subprocess.CompletedProcess(args, process.returncode)


def prepare(remove, subsystem, vendor, product, sha256="", *, sysfs=SYSFS_USB):
    """The argv of the change (the helper under `pkexec`, in a named user unit) or an error key."""
    if (subsystem not in SUBSYSTEMS or not HEXADECIMAL.fullmatch(vendor)
            or not HEXADECIMAL.fullmatch(product)):
        return "udev.invalid"
    if not remove and (subsystem, vendor, product) not in ALLOWED_DEVICES:
        # The helper checks the list again as root: nothing is started to install another device. A removal
        # needs no list (it never widens access), so it always goes on for a well-formed id.
        return "udev.not_allowed"
    if not remove and (not DIGEST.fullmatch(sha256) or sha256 != rule_digest(subsystem, vendor, product)):
        # What was reviewed is not what would be written: nothing is started.
        return "udev.changed"
    if helper_missing():
        # For installing and for removing: without the helper `pkexec` would answer as a cancelled dialog.
        return "udev.helper_missing"
    if not remove:
        # The same check that the helper repeats as root: the person is not asked for a rule that it would refuse.
        connected = connected_devices(vendor, product, sysfs)
        if not connected:
            return "udev.not_connected"
        refusal = first_refusal(connected, subsystem)
        if refusal:
            return refusal
    arguments = [HELPER, *(["--remove"] if remove else []), "--subsystem", subsystem, "--vendor", vendor,
                 "--product", product, *([] if remove else ["--sha256", sha256])]
    return [SYSTEMD_RUN, "--user", "--wait", "--pipe", "--quiet", "--collect", "--expand-environment=no",
            "--service-type=exec", *privileged_unit.unit_flags(CHANGE_TIMEOUT_SECONDS), "--",
            PKEXEC, *arguments]


def change(remove, subsystem, vendor, product, sha256="", *, runner=None, sysfs=SYSFS_USB):
    """Install (or remove) the rule of one device; "" when done, else the key of the message."""
    runner = runner or run_client
    try:
        args = prepare(remove, subsystem, vendor, product, sha256, sysfs=sysfs)
    except (OSError, ValueError, TypeError, UnicodeError):
        traceback.print_exc()
        return "udev.failed"
    if isinstance(args, str):
        return args
    try:
        result = runner(args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL, timeout=CHANGE_TIMEOUT_SECONDS)
        # A negative status is a signal that ended the client: what it did is unknown.
        if result.returncode >= 0:
            if result.returncode == 0:
                return ""
            if result.returncode in PKEXEC_CANCELLED:
                return "udev.cancelled"
            if result.returncode == PKEXEC_NOT_AUTHORIZED:
                return "udev.not_authorized"
            if result.returncode == HELPER_REJECTED:
                return "udev.helper_rejected"
            if result.returncode == HELPER_INCOMPLETE:
                return "udev.incomplete"
            return HELPER_REFUSALS.get(result.returncode, "udev.failed")
    except (subprocess.TimeoutExpired, Interrupted):
        pass
    except (OSError, subprocess.SubprocessError):
        return "udev.failed"
    except Exception:  # noqa: BLE001 - the runner reports a started client as Interrupted: this never started.
        traceback.print_exc()
        return "udev.failed"
    # Only the client is dead: stop the unit too. The answer stays "uncertain"; the state is read again.
    try:
        stop = privileged_unit.stop_argv(args)
        try:
            stopped = runner(stop, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, timeout=privileged_unit.STOP_CLIENT_SECONDS)
        except (OSError, subprocess.SubprocessError) as error:
            privileged_unit.report_stop_failure(stop[-1], type(error).__name__)
        else:
            if stopped.returncode not in privileged_unit.STOP_DONE:
                privileged_unit.report_stop_failure(stop[-1], "exit status " + str(stopped.returncode))
    except Exception:  # noqa: BLE001 - the unit was already launched: never report a plain failure.
        traceback.print_exc()
    return "udev.uncertain"
