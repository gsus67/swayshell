"""#488 (B1): the device permission step of a driver, a declarative `uaccess` udev rule.

Temporary directories and injected runners only: nothing here writes under /etc, runs pkexec or reads a file
outside the temporary folder.
"""
import errno
import fnmatch
import hashlib
import importlib.util
import io
import json
import os
import re
import runpy
import signal
import subprocess
import sys
import tempfile
import textwrap
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from xml.etree import ElementTree

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "lib"))
from tests.unit import profile_env  # noqa: F401 - throwaway profile
from tests.unit.signal_probe import END_SIGNALS, FAKE_CHILD, signal_group

from swayshell import privileged_unit, udev_uaccess
from swayshell.config import ConfigError
from swayshell.i18n import using_language


def load_script(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


helper = load_script("udev_uaccess_helper", ROOT / "scripts/udev_uaccess_helper.py")
setup = load_script("udev_helper_setup", ROOT / "scripts/udev_helper_setup.py")
CLI = runpy.run_path(str(ROOT / "bin/swayshellctl"))
GLOBALS = CLI["main"].__globals__

SUBSYSTEMS_UNDER_TEST = ("usb", "hidraw", "tty")
REAL_ALLOWED = udev_uaccess.ALLOWED_DEVICES
REAL_HELPER_ALLOWED = helper.ALLOWED_DEVICES
REAL_HELPER_MISSING = udev_uaccess.helper_missing
REAL_USES_SELINUX = helper.uses_selinux
THE_DEVICES_OF_THE_LIST = frozenset({("usb", "0416", "5302"), ("hidraw", "5131", "2007")})
LISTED_RULE = 'SUBSYSTEMS=="usb", ATTRS{idVendor}=="0416", ATTRS{idProduct}=="5302", MODE="0660", TAG+="uaccess"\n'


class EveryDevice:
    """Stands in for the closed list in every test that is not about the list.

    Those tests use generic identifiers (1a86:5722 and others) to check the refusals, the commands and the
    answers; `ClosedListTests` and `ClosedListClientTests` are the ones that use the real list.
    """

    def __contains__(self, _device):
        return True


_PATCHES = []


def setUpModule():
    # The commands are checked as on a system with SELinux, whatever the one that runs the tests has.
    patcher = patch.object(helper, "uses_selinux", return_value=True)
    patcher.start()
    _PATCHES.append(patcher)
    for module in (udev_uaccess, helper):
        patcher = patch.object(module, "ALLOWED_DEVICES", EveryDevice())
        patcher.start()
        _PATCHES.append(patcher)
    # The machine that runs the tests has no helper installed; its absence has its own test.
    patcher = patch.object(udev_uaccess, "helper_missing", return_value=False)
    patcher.start()
    _PATCHES.append(patcher)


def tearDownModule():
    while _PATCHES:
        _PATCHES.pop().stop()


VENDOR_RULE = 'SUBSYSTEMS=="usb", ATTRS{idVendor}=="1a86", ATTRS{idProduct}=="5722", MODE="0660", TAG+="uaccess"\n'
VENDOR_SCRIPT = (
    "#!/bin/bash\n"
    "set -e\n"
    "cp 70-vendor.rules /etc/udev/rules.d/\n"
    "udevadm control --reload\n"
)


def answer(code=0):
    return subprocess.CompletedProcess([], code)


class FakeUsb:
    """A fake `/sys/bus/usb/devices` (links into a fake device tree) inside a temporary directory."""

    def __init__(self, root):
        self.sysfs = Path(root) / "bus-usb-devices"
        self.tree = Path(root) / "devices"
        self.sysfs.mkdir()
        self.tree.mkdir()
        self.prefix = os.path.realpath(self.tree) + os.sep

    def add(self, name="1-1", vendor="1a86", product="5722", classes=("03",), device_class="00",
            manufacturer="Acme", title="Gadget", unreadable=(), protocols=(), unreadable_protocols=()):
        """A USB device with one interface per class in `classes`; returns the real path of the device.

        `protocols` is the bInterfaceProtocol of each interface (default 00, which is not a keyboard); the
        interfaces in `unreadable_protocols` have no readable protocol.
        """
        device = self.tree / name
        device.mkdir()
        (device / "idVendor").write_text(vendor + "\n")
        (device / "idProduct").write_text(product + "\n")
        (device / "bDeviceClass").write_text(device_class + "\n")
        (device / "manufacturer").write_text(manufacturer + "\n")
        (device / "product").write_text(title + "\n")
        (self.sysfs / name).symlink_to(device)
        for number, interface_class in enumerate(classes):
            interface = device / (name + ":1." + str(number))
            interface.mkdir()
            if number not in unreadable:
                (interface / "bInterfaceClass").write_text(interface_class + "\n")
            if number not in unreadable_protocols:
                protocol = protocols[number] if number < len(protocols) else "00"
                (interface / "bInterfaceProtocol").write_text(protocol + "\n")
            (self.sysfs / interface.name).symlink_to(interface)
        return os.path.realpath(device)

    @staticmethod
    def add_node(device, *parts):
        """A directory below the real path of a device (what the kernel registers below it); returns it."""
        node = Path(device).joinpath(*parts)
        node.mkdir(parents=True)
        return node


class Folder(unittest.TestCase):
    """A driver folder and a rules directory, both temporary."""

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.module = self.root / "driver"
        self.module.mkdir()
        self.rules_directory = self.root / "rules.d"
        self.rules_directory.mkdir()
        self.usb = FakeUsb(self.root)
        self.enterContext(using_language("en"))

    def write(self, rules=VENDOR_RULE, script=VENDOR_SCRIPT, rules_name="70-vendor.rules"):
        if script is not None:
            (self.module / udev_uaccess.SCRIPT_NAME).write_text(script, encoding="utf-8")
        if rules is not None:
            (self.module / rules_name).write_text(rules, encoding="utf-8")

    def plan(self):
        return udev_uaccess.plan(self.module, rules_directory=str(self.rules_directory), sysfs=str(self.usb.sysfs))


class RuleTemplateTests(unittest.TestCase):
    def test_the_user_side_and_the_helper_build_the_same_text_name_and_digest(self):
        for subsystem in ("usb", "hidraw", "tty"):
            with self.subTest(subsystem=subsystem):
                self.assertEqual(udev_uaccess.rule_text(subsystem, "1a86", "5722"),
                                 helper.rule_text(subsystem, "1a86", "5722"))
                self.assertEqual(udev_uaccess.rule_name(subsystem, "1a86", "5722"),
                                 helper.rule_name(subsystem, "1a86", "5722"))
                self.assertEqual(udev_uaccess.rule_digest(subsystem, "1a86", "5722"),
                                 helper.rule_digest(subsystem, "1a86", "5722"))
        self.assertEqual(udev_uaccess.SUBSYSTEMS, helper.SUBSYSTEMS)

    def test_the_rule_is_the_fixed_template_with_only_the_two_identifiers(self):
        refusal = ('ENV{ID_USB_INTERFACES}=="*:??????:", '
                   'ENV{ID_USB_INTERFACES}!="*:03??01:*|*:e0????:*|*:08????:*|*:09????:*", TAG+="uaccess"\n')
        usb = ('SUBSYSTEM=="usb", ENV{DEVTYPE}=="usb_device", ATTR{idVendor}=="1a86", '
               'ATTR{idProduct}=="5722", ATTR{bDeviceClass}!="e0|09|08", ')
        imports = 'IMPORT{builtin}="usb_id", ENV{.SWAYSHELL_USB_ID}="1a86:5722"\n'
        marked = 'ENV{.SWAYSHELL_USB_ID}=="1a86:5722", '
        identity = 'ENV{ID_VENDOR_ID}=="1a86", ENV{ID_MODEL_ID}=="5722", '
        for module in (helper, udev_uaccess):
            self.assertEqual(module.rule_text("usb", "1a86", "5722"), usb + imports + usb + marked + refusal)
            for subsystem in ("hidraw", "tty"):
                node = 'SUBSYSTEM=="' + subsystem + '", ATTRS{idVendor}=="1a86", ATTRS{idProduct}=="5722", '
                self.assertEqual(module.rule_text(subsystem, "1a86", "5722"),
                                 node + imports + node + marked + identity + refusal)
        self.assertEqual(helper.rule_name("usb", "1a86", "5722"), "70-swayshell-1a86-5722.rules")
        self.assertEqual(helper.rule_name("tty", "1a86", "5722"), "70-swayshell-tty-1a86-5722.rules")
        for subsystem in SUBSYSTEMS_UNDER_TEST:
            text = helper.rule_text(subsystem, "1a86", "5722")
            for key in ("RUN", "PROGRAM", "GOTO", "OWNER", "GROUP", "MODE"):
                self.assertNotRegex(text, rf"\b{key}\b")
            # The only IMPORT is the builtin `usb_id` (in the three rules); the only ENV ever assigned is the
            # private mark of the import.
            self.assertEqual(re.findall(r"IMPORT\{[^}]*\}=\S*", text), ['IMPORT{builtin}="usb_id",'])
            self.assertEqual(re.findall(r"ENV\{([^}]*)\}\s*[+:]?=(?!=)", text), [".SWAYSHELL_USB_ID"])

    def test_the_import_and_the_comparisons_are_on_different_lines_because_udev_reorders_a_line(self):
        # udev evaluates every `ENV` match of a line before its `ATTR`, `ATTRS` and `IMPORT`: in one line the
        # comparisons would see what an earlier rule left, not what `usb_id` reads.
        for module in (udev_uaccess, helper):
            for subsystem in SUBSYSTEMS_UNDER_TEST:
                with self.subTest(module=module.__name__, subsystem=subsystem):
                    text = module.rule_text(subsystem, "1a86", "5722")
                    self.assertTrue(text.endswith("\n"))
                    lines = [line.split(", ") for line in text.splitlines()]
                    self.assertEqual(len(lines), 2)
                    imports, compares = lines
                    self.assertEqual(imports[-2:],
                                     ['IMPORT{builtin}="usb_id"', 'ENV{.SWAYSHELL_USB_ID}="1a86:5722"'])
                    self.assertFalse([token for token in imports if token.startswith(("ENV{ID_", "TAG"))])
                    self.assertFalse([token for token in compares if token.startswith("IMPORT")])
                    # The second line repeats the restriction to the device and needs the mark of the first one.
                    restriction = imports[:-2]
                    self.assertEqual(compares[:len(restriction)], restriction)
                    self.assertEqual(compares[len(restriction)], 'ENV{.SWAYSHELL_USB_ID}=="1a86:5722"')
                    self.assertEqual(compares[-1], 'TAG+="uaccess"')
                    self.assertIn('ENV{ID_USB_INTERFACES}=="*:??????:"', compares)
                    if subsystem != "usb":
                        self.assertIn('ENV{ID_VENDOR_ID}=="1a86"', compares)
                        self.assertIn('ENV{ID_MODEL_ID}=="5722"', compares)
                    # The window makes each line plain with this limit: nothing of the review is cut.
                    self.assertLessEqual(max(map(len, text.splitlines())), 400)

    def test_the_documentation_quotes_the_three_rules_exactly_as_written(self):
        docs = (ROOT / "docs/MODULOS-EXTERNOS.md").read_text(encoding="utf-8")
        for subsystem in SUBSYSTEMS_UNDER_TEST:
            with self.subTest(subsystem=subsystem):
                block = "```\n" + helper.rule_text(subsystem, "VVVV", "PPPP") + "```\n"
                self.assertIn(textwrap.indent(block, "  "), docs)

    def test_the_usb_rule_matches_only_the_device_and_never_what_hangs_from_it(self):
        # `SUBSYSTEMS=="usb"` with `ATTRS` would tag every node below the device (disks, input, sound).
        for module in (udev_uaccess, helper):
            text = module.rule_text("usb", "1a86", "5722")
            self.assertNotIn("SUBSYSTEMS", text)
            self.assertNotIn("ATTRS", text)
            self.assertIn('SUBSYSTEM=="usb"', text)
            self.assertIn('ENV{DEVTYPE}=="usb_device"', text)
            self.assertIn('ATTR{idVendor}=="1a86"', text)
            self.assertIn('ATTR{idProduct}=="5722"', text)

    def test_the_hidraw_and_tty_rules_only_use_attrs_as_a_filter_before_the_import(self):
        # `ATTRS` matches any ancestor: with the ids of a hub, every node below the hub would match it. So it is
        # only a cheap filter ahead of `usb_id` (it keeps the builtin from running for every node); what decides
        # is `ENV{ID_VENDOR_ID}`/`ENV{ID_MODEL_ID}`, which come from the USB device nearest to the node.
        for module in (udev_uaccess, helper):
            for subsystem in ("hidraw", "tty"):
                with self.subTest(module=module.__name__, subsystem=subsystem):
                    text = module.rule_text(subsystem, "1a86", "5722")
                    self.assertNotIn("SUBSYSTEMS", text)
                    self.assertNotIn("ATTR{", text)
                    self.assertTrue(text.startswith('SUBSYSTEM=="' + subsystem + '", ATTRS{idVendor}=="1a86", '
                                                    'ATTRS{idProduct}=="5722", IMPORT{builtin}="usb_id", '))
                    # Exactly the two identifiers are filtered, in each line, and both before the import.
                    self.assertEqual(re.findall(r"ATTRS\{[^}]*\}\S*", text),
                                     ['ATTRS{idVendor}=="1a86",', 'ATTRS{idProduct}=="5722",'] * 2)
                    self.assertLess(text.splitlines()[0].rindex("ATTRS"), text.index("IMPORT"))
                    # The import comes before the comparisons that use what it sets, and those decide.
                    self.assertLess(text.index("IMPORT"), text.index("ENV{ID_VENDOR_ID}"))
                    self.assertLess(text.index("IMPORT"), text.index("ENV{ID_MODEL_ID}"))
                    self.assertIn('ENV{ID_VENDOR_ID}=="1a86"', text)
                    self.assertIn('ENV{ID_MODEL_ID}=="5722"', text)
                    self.assertLess(text.index("ENV{ID_MODEL_ID}"), text.index("TAG+="))

    def test_the_docstrings_say_that_attrs_is_only_a_filter(self):
        for path in ("scripts/udev_uaccess_helper.py", "lib/swayshell/udev_uaccess.py"):
            source = (ROOT / path).read_text(encoding="utf-8")
            with self.subTest(path=path):
                self.assertIn("cheap filter", source)
                self.assertNotIn("never `ATTRS`", source)

    def test_every_event_repeats_the_refusal_of_keyboards_wireless_hubs_and_storage(self):
        # A device that shares the identifiers and is connected after the install-time check (a card reader
        # that types as a keyboard, a counterfeit hub) must not be tagged: the rule itself refuses it.
        for module in (udev_uaccess, helper):
            self.assertEqual(module.REFUSED_INTERFACES, "*:03??01:*|*:e0????:*|*:08????:*|*:09????:*")
            self.assertEqual(module.REFUSED_DEVICE_CLASSES, "e0|09|08")
            for subsystem in SUBSYSTEMS_UNDER_TEST:
                with self.subTest(module=module.__name__, subsystem=subsystem):
                    text = module.rule_text(subsystem, "5131", "2007")
                    self.assertEqual(text.count("IMPORT{builtin}"), 1)
                    self.assertEqual(text.count('ENV{ID_USB_INTERFACES}!="' + module.REFUSED_INTERFACES + '"'), 1)
                    # The comparison uses what `usb_id` exports, so it comes after the import, and the tag after it.
                    self.assertLess(text.index("IMPORT{builtin}"), text.index("ENV{ID_USB_INTERFACES}"))
                    self.assertLess(text.index("ENV{ID_USB_INTERFACES}"), text.index("TAG+="))
                    self.assertEqual(text.count("TAG+="), 1)
                    # Keyboard with the boot protocol, wireless controller, storage and hub.
                    for pattern in ("*:03??01:*", "*:e0????:*", "*:08????:*", "*:09????:*"):
                        self.assertIn(pattern, text)
                    if subsystem == "usb":
                        self.assertEqual([line.count('ATTR{bDeviceClass}!="e0|09|08"')
                                          for line in text.splitlines()], [1, 1])
                        self.assertLess(text.index("ATTR{idProduct}"), text.index("ATTR{bDeviceClass}"))
                        self.assertLess(text.index("ATTR{bDeviceClass}"), text.index("IMPORT{builtin}"))
                    else:
                        self.assertNotIn("bDeviceClass", text)

    def test_the_interface_condition_matches_what_usb_id_writes(self):
        # `usb_id` writes ID_USB_INTERFACES as `:CCSSPP:CCSSPP:` (lowercase hexadecimal); udev matches `|` as
        # alternation and `*` and `?` as globs, which fnmatch does the same for these patterns.
        patterns = udev_uaccess.REFUSED_INTERFACES.split("|")
        self.assertEqual(len(patterns), 4)

        def refused(value):
            return any(fnmatch.fnmatchcase(value, pattern) for pattern in patterns)
        for value in (":030101:", ":030101:030000:", ":ff0000:030101:", ":e00101:", ":ff0000:e00104:", ":080650:",
                      ":ff0000:080650:", ":090000:", ":030000:090000:"):
            with self.subTest(value=value):
                self.assertTrue(refused(value))
        # A mouse (protocol 02), a generic HID, a vendor interface and the sample display are not refused.
        for value in (":030102:", ":030000:", ":ff0000:", ":030000:ff0000:", ":0a0000:", ""):
            with self.subTest(value=value):
                self.assertFalse(refused(value))

    def test_the_list_must_be_whole_and_a_cut_empty_or_missing_one_fails_closed(self):
        # `usb_id` cuts the list at a descriptor longer than the whole `descriptors` file less 9 bytes (":030101",
        # no final ":"); an empty or a missing list matches no refusal either. The rule must not tag any of them: the `==` that comes first
        # stops the rule, and only a whole list (one interface or more, and the final ":") goes on to the `!=`.
        self.assertEqual(udev_uaccess.COMPLETE_INTERFACES, "*:??????:")
        self.assertEqual(helper.COMPLETE_INTERFACES, "*:??????:")
        refused = udev_uaccess.REFUSED_INTERFACES.split("|")

        def tagged(value):
            # Same order as the rule: the whole-list `==`, then the refusal `!=` (an unset value is None).
            if value is None or not fnmatch.fnmatchcase(value, udev_uaccess.COMPLETE_INTERFACES):
                return False
            return not any(fnmatch.fnmatchcase(value, pattern) for pattern in refused)
        for value in (None, "", ":", ":030101", ":030000:030101", ":0301", "030101", ":03:", ":030101:03"):
            with self.subTest(value=value):
                self.assertFalse(tagged(value))
        for value in (":030000:", ":ff0000:", ":030000:ff0000:"):
            with self.subTest(value=value):
                self.assertTrue(tagged(value))
        for value in (":030101:", ":030000:030101:", ":e00101:", ":080650:", ":090000:"):
            with self.subTest(value=value):
                self.assertFalse(tagged(value))
        for module in (udev_uaccess, helper):
            for subsystem in SUBSYSTEMS_UNDER_TEST:
                with self.subTest(module=module.__name__, subsystem=subsystem):
                    text = module.rule_text(subsystem, "5131", "2007")
                    whole = 'ENV{ID_USB_INTERFACES}=="*:??????:"'
                    self.assertEqual(text.count(whole), 1)
                    # It comes after the import that sets the list and before the refusal and the tag.
                    self.assertLess(text.index("IMPORT{builtin}"), text.index(whole))
                    self.assertLess(text.index(whole), text.index('ENV{ID_USB_INTERFACES}!="'))
                    self.assertLess(text.index(whole), text.index("TAG+="))

    def test_the_new_text_changes_the_digest_and_the_two_copies_hold_the_same_one(self):
        refusal = 'ENV{ID_USB_INTERFACES}!="*:03??01:*|*:e0????:*|*:08????:*|*:09????:*", TAG+="uaccess"\n'
        old = {"usb": [('SUBSYSTEM=="usb", ENV{DEVTYPE}=="usb_device", ATTR{idVendor}=="5131", '
                       'ATTR{idProduct}=="2007", TAG+="uaccess"\n')],
               "hidraw": [('SUBSYSTEM=="hidraw", IMPORT{builtin}="usb_id", ENV{ID_VENDOR_ID}=="5131", '
                          'ENV{ID_MODEL_ID}=="2007", TAG+="uaccess"\n')]}
        old["tty"] = [old["hidraw"][0].replace("hidraw", "tty")]
        # The text before the list had to be whole (the refusal alone), which let a cut or empty list through.
        old["usb"].append('SUBSYSTEM=="usb", ENV{DEVTYPE}=="usb_device", ATTR{idVendor}=="5131", '
                          'ATTR{idProduct}=="2007", ATTR{bDeviceClass}!="e0|09|08", '
                          'IMPORT{builtin}="usb_id", ' + refusal)
        old["hidraw"].append('SUBSYSTEM=="hidraw", ATTRS{idVendor}=="5131", ATTRS{idProduct}=="2007", '
                             'IMPORT{builtin}="usb_id", ENV{ID_VENDOR_ID}=="5131", '
                             'ENV{ID_MODEL_ID}=="2007", ' + refusal)
        old["tty"].append(old["hidraw"][1].replace("hidraw", "tty"))
        # One line with the import and the comparisons (udev evaluated the `ENV` ones before the import).
        for texts in old.values():
            texts.append(texts[1].replace(refusal, 'ENV{ID_USB_INTERFACES}=="*:??????:", ' + refusal))
        for subsystem, texts in old.items():
            with self.subTest(subsystem=subsystem):
                for text in texts:
                    before = hashlib.sha256(text.encode("ascii")).hexdigest()
                    self.assertNotEqual(helper.rule_digest(subsystem, "5131", "2007"), before)
                    self.assertNotEqual(udev_uaccess.rule_digest(subsystem, "5131", "2007"), before)
                self.assertEqual(helper.rule_digest(subsystem, "5131", "2007"),
                                 udev_uaccess.rule_digest(subsystem, "5131", "2007"))
                self.assertEqual(helper.rule_digest(subsystem, "5131", "2007"),
                                 hashlib.sha256(helper.rule_text(subsystem, "5131", "2007").encode("ascii"))
                                 .hexdigest())

    def test_the_text_of_the_helper_and_of_the_user_side_are_the_same_in_the_file_too(self):
        # The two copies are written by hand: the constants of each file are compared as written there.
        for name in ("REFUSED_INTERFACES", "REFUSED_DEVICE_CLASSES", "COMPLETE_INTERFACES"):
            values = []
            for path in ("scripts/udev_uaccess_helper.py", "lib/swayshell/udev_uaccess.py"):
                source = (ROOT / path).read_text(encoding="utf-8")
                match = re.search(r"^" + name + r' = "([^"]*)"$', source, re.MULTILINE)
                self.assertIsNotNone(match, (path, name))
                values.append(match.group(1))
            self.assertEqual(values[0], values[1])

    def test_the_rule_files_match_the_names_that_the_uninstaller_removes(self):
        for subsystem in ("usb", "hidraw", "tty"):
            self.assertTrue(setup.GENERATED_RULE.fullmatch(helper.rule_name(subsystem, "1a86", "5722")))
        self.assertIsNone(setup.GENERATED_RULE.fullmatch("70-swayshell-1a86-5722.rules.bak"))
        self.assertIsNone(setup.GENERATED_RULE.fullmatch("70-swayshell-evil.rules"))


class AnalysisTests(Folder):
    def test_a_vendor_rule_is_reduced_to_the_generated_one(self):
        self.write()
        plan = self.plan()
        self.assertTrue(plan["available"])
        self.assertEqual(plan["rejected"], [])
        self.assertEqual(len(plan["devices"]), 1)
        device = plan["devices"][0]
        self.assertEqual((device["subsystem"], device["vendor"], device["product"]), ("usb", "1a86", "5722"))
        # What is shown is not the vendor's text: no MODE, only the fixed template.
        self.assertEqual(device["rule"], helper.rule_text("usb", "1a86", "5722"))
        self.assertNotIn("MODE", device["rule"])
        self.assertEqual(device["sha256"], hashlib.sha256(device["rule"].encode("ascii")).hexdigest())
        self.assertEqual(device["name"], "70-swayshell-1a86-5722.rules")
        self.assertFalse(device["installed"])
        self.assertEqual(plan["script"]["sha256"],
                         hashlib.sha256(VENDOR_SCRIPT.encode()).hexdigest())

    def test_a_device_that_is_not_connected_says_so_and_is_not_blocked(self):
        self.write()
        device = self.plan()["devices"][0]
        self.assertFalse(device["connected"])
        self.assertEqual(device["blocked"], "")
        self.assertIn("not connected", device["identity"])

    def test_the_identity_of_the_connected_device_is_read_from_sysfs_and_shown(self):
        self.write()
        self.usb.add(classes=("03", "ff"), manufacturer="Acme Ltd", title="Gadget 2")
        self.usb.add("1-2", vendor="1a86", product="9999", classes=("08",))
        device = self.plan()["devices"][0]
        self.assertTrue(device["connected"])
        self.assertEqual(device["blocked"], "")
        self.assertEqual(device["identity"], "Acme Ltd · Gadget 2 (USB classes: 00, 03, ff)")
        self.assertEqual(udev_uaccess.connected_devices("1a86", "5722", str(self.usb.sysfs)), [
            {"manufacturer": "Acme Ltd", "product": "Gadget 2", "classes": ["00", "03", "ff"], "storage": False,
             "hub": False, "keyboard": False, "wireless": False, "foreign_hid": False}])

    def test_strings_of_the_device_are_plain_text_and_limited(self):
        self.write()
        self.usb.add(manufacturer="Acme\x1b[31m\u202eevil", title="P" * 500)
        found = udev_uaccess.connected_devices("1a86", "5722", str(self.usb.sysfs))[0]
        self.assertNotIn("\x1b", found["manufacturer"])
        self.assertNotIn("\u202e", found["manufacturer"])
        self.assertLessEqual(len(found["product"]), 80)

    def test_mass_storage_is_blocked_also_in_a_composite_device_or_with_an_unreadable_class(self):
        self.write()
        for options in ({"classes": ("08",)}, {"classes": ("03", "08")}, {"classes": ("03",), "device_class": "08"},
                        {"classes": ("03", "03"), "unreadable": (1,)}):
            with self.subTest(options=options):
                usb = FakeUsb(self._fresh())
                usb.add(**options)
                plan = udev_uaccess.plan(self.module, rules_directory=str(self.rules_directory),
                                         sysfs=str(usb.sysfs))
                device = plan["devices"][0]
                self.assertTrue(device["connected"])
                self.assertIn("mass-storage", device["blocked"])
                # Nothing is started for it either, whatever the person did in the window.
                self.assertEqual(
                    udev_uaccess.prepare(False, "usb", "1a86", "5722", device["sha256"], sysfs=str(usb.sysfs)),
                    "udev.storage")
                # Removing is always possible.
                self.assertIsInstance(
                    udev_uaccess.prepare(True, "usb", "1a86", "5722", sysfs=str(usb.sysfs)), list)

    def _fresh(self):
        return Path(self.enterContext(tempfile.TemporaryDirectory()))

    def test_a_hub_is_refused_as_a_device_or_as_an_interface_for_every_subsystem(self):
        for rule, subsystem in ((VENDOR_RULE, "usb"),
                                ('SUBSYSTEM=="hidraw", ATTRS{idVendor}=="1a86", ATTRS{idProduct}=="5722"\n', "hidraw"),
                                ('KERNEL=="ttyUSB*", ATTRS{idVendor}=="1a86", ATTRS{idProduct}=="5722"\n', "tty")):
            for options in ({"classes": ("00",), "device_class": "09"}, {"classes": ("03", "09")},
                            {"classes": ("09",)}):
                with self.subTest(subsystem=subsystem, options=options):
                    self.write(rule)
                    usb = FakeUsb(self._fresh())
                    usb.add(**options)
                    plan = udev_uaccess.plan(self.module, rules_directory=str(self.rules_directory),
                                             sysfs=str(usb.sysfs))
                    device = plan["devices"][0]
                    self.assertEqual(device["subsystem"], subsystem)
                    self.assertTrue(device["connected"])
                    self.assertIn("hub", device["blocked"])
                    self.assertEqual(
                        udev_uaccess.prepare(False, subsystem, "1a86", "5722",
                                             udev_uaccess.rule_digest(subsystem, "1a86", "5722"),
                                             sysfs=str(usb.sysfs)), "udev.hub")
                    # Removing is always possible.
                    self.assertIsInstance(
                        udev_uaccess.prepare(True, subsystem, "1a86", "5722", sysfs=str(usb.sysfs)), list)

    def test_a_hid_keyboard_is_refused_also_in_a_composite_device_or_with_an_unreadable_protocol(self):
        for subsystem in SUBSYSTEMS_UNDER_TEST:
            for name, options in (("keyboard", {"classes": ("03",), "protocols": ("01",)}),
                                  ("composite", {"classes": ("ff", "03"), "protocols": ("00", "01")}),
                                  ("with a mouse", {"classes": ("03", "03"), "protocols": ("02", "01")}),
                                  ("unreadable protocol", {"classes": ("03",), "unreadable_protocols": (0,)})):
                with self.subTest(subsystem=subsystem, name=name):
                    self.write(VENDOR_RULE)
                    usb = FakeUsb(self._fresh())
                    usb.add(**options)
                    plan = udev_uaccess.plan(self.module, rules_directory=str(self.rules_directory),
                                             sysfs=str(usb.sysfs))
                    device = plan["devices"][0]
                    self.assertIn("keyboard", device["blocked"])
                    self.assertIn("cannot be skipped", device["blocked"])
                    self.assertEqual(
                        udev_uaccess.prepare(False, subsystem, "1a86", "5722",
                                             udev_uaccess.rule_digest(subsystem, "1a86", "5722"),
                                             sysfs=str(usb.sysfs)), "udev.keyboard")

    def test_a_hid_device_that_is_not_a_keyboard_and_other_protocols_are_not_refused(self):
        self.write()
        for options in ({"classes": ("03",), "protocols": ("00",)}, {"classes": ("03",), "protocols": ("02",)},
                        {"classes": ("ff",), "protocols": ("01",)}, {"classes": ("ff", "03"), "protocols": ("01", "00")},
                        {"classes": ("ff",), "unreadable_protocols": (0,)}):
            with self.subTest(options=options):
                usb = FakeUsb(self._fresh())
                usb.add(**options)
                plan = udev_uaccess.plan(self.module, rules_directory=str(self.rules_directory),
                                         sysfs=str(usb.sysfs))
                self.assertEqual(plan["devices"][0]["blocked"], "")
                self.assertIsInstance(
                    udev_uaccess.prepare(False, "usb", "1a86", "5722", udev_uaccess.rule_digest("usb", "1a86", "5722"),
                                         sysfs=str(usb.sysfs)), list)

    def test_a_bluetooth_adapter_is_refused_for_every_subsystem_with_or_without_a_child(self):
        child = ("1-1:1.0", "bluetooth", "hci0", "hci0:1", "0005:1a86:5722.0001", "hidraw", "hidraw3")
        for name, options, nodes in (("device class", {"classes": ("00",), "device_class": "e0"}, ()),
                                     ("interface", {"classes": ("e0",)}, ()),
                                     ("with a Bluetooth keyboard below", {"classes": ("e0",)}, child),
                                     ("composite", {"classes": ("ff", "e0")}, ()),
                                     ("upper case", {"classes": ("E0",)}, ())):
            for subsystem in SUBSYSTEMS_UNDER_TEST:
                with self.subTest(name=name, subsystem=subsystem):
                    usb = FakeUsb(self._fresh())
                    device = usb.add(**options)
                    if nodes:
                        usb.add_node(device, *nodes)
                    self.assertEqual(
                        udev_uaccess.prepare(False, subsystem, "1a86", "5722",
                                             udev_uaccess.rule_digest(subsystem, "1a86", "5722"),
                                             sysfs=str(usb.sysfs)), "udev.wireless")
                    # Removing is always possible.
                    self.assertIsInstance(
                        udev_uaccess.prepare(True, subsystem, "1a86", "5722", sysfs=str(usb.sysfs)), list)
        self.write('SUBSYSTEM=="usb", ATTRS{idVendor}=="1a86", ATTRS{idProduct}=="5722"\n')
        usb = FakeUsb(self._fresh())
        usb.add(classes=("e0",))
        plan = udev_uaccess.plan(self.module, rules_directory=str(self.rules_directory), sysfs=str(usb.sysfs))
        self.assertIn("wireless controller", plan["devices"][0]["blocked"])
        self.assertIn("cannot be skipped", plan["devices"][0]["blocked"])

    def test_a_hid_node_that_is_not_a_plain_usb_one_is_refused_for_hidraw_only(self):
        bluetooth = ("1-1:1.0", "bluetooth", "hci0", "hci0:1", "0005:1a86:5722.0001", "hidraw", "hidraw3")
        bridge = ("1-1:1.0", "i2c-7", "7-0010", "0018:1a86:5722.0001", "hidraw", "hidraw1")
        # What the kernel really builds for a CP2112 or an MCP2221 (hid-cp2112, hid-mcp2221: the I2C adapter hangs
        # from the HID node of the bridge itself) and for a Logitech receiver (hid-logitech-dj: the HID node of
        # the keyboard hangs from the HID node of the receiver).
        class_bridge = ("1-1:1.0", "0003:1a86:5722.0001", "i2c-7", "7-0010", "0018:1a86:5722.0002", "hidraw",
                        "hidraw1")
        receiver = ("1-1:1.0", "0003:1a86:5722.0001", "0003:1a86:5723.0002", "hidraw", "hidraw1")
        for name, options, nodes in (
                ("Bluetooth keyboard below an adapter", {"classes": ("ff",)}, bluetooth),
                ("device behind an I2C bridge", {"classes": ("ff",)}, bridge),
                ("I2C bridge that also declares HID", {"classes": ("03",)}, bridge),
                ("device behind the I2C adapter of a HID bridge (CP2112, MCP2221)", {"classes": ("03",)},
                 class_bridge),
                ("HID node below the HID node of a receiver", {"classes": ("03",)}, receiver),
                ("HID node below a plain one, with other folders in between", {"classes": ("03",)},
                 ("1-1:1.0", "0003:1a86:5722.0001", "a", "b", "0003:1a86:5723.0002")),
                ("USB bus but not from an interface", {"classes": ("03",)}, ("1-1:1.0", "extra", "0003:1a86:5722.0001")),
                ("USB bus on the device itself", {"classes": ("03",)}, ("0003:1a86:5722.0001",)),
                ("USB bus below a folder that is not an interface", {"classes": ("03",)},
                 ("other", "0003:1a86:5722.0001")),
                ("USB bus below an interface of another device", {"classes": ("03",)},
                 ("2-2:1.0", "0003:1a86:5722.0001")),
                ("USB bus below an interface of a longer name", {"classes": ("03",)},
                 ("1-10:1.0", "0003:1a86:5722.0001")),
                ("too deep", {"classes": ("ff",)}, tuple("abcdefghi"))):
            with self.subTest(name=name):
                usb = FakeUsb(self._fresh())
                device = usb.add(**options)
                usb.add_node(device, *nodes)
                sysfs = str(usb.sysfs)
                digest = udev_uaccess.rule_digest("hidraw", "1a86", "5722")
                self.assertTrue(udev_uaccess.connected_devices("1a86", "5722", sysfs)[0]["foreign_hid"])
                self.assertEqual(udev_uaccess.prepare(False, "hidraw", "1a86", "5722", digest, sysfs=sysfs),
                                 "udev.foreign_hid")
                # Only hidraw looks at what hangs below the device.
                for subsystem in ("usb", "tty"):
                    self.assertIsInstance(
                        udev_uaccess.prepare(False, subsystem, "1a86", "5722",
                                             udev_uaccess.rule_digest(subsystem, "1a86", "5722"), sysfs=sysfs), list)
                self.assertIsInstance(udev_uaccess.prepare(True, "hidraw", "1a86", "5722", sysfs=sysfs), list)

    def test_a_plain_usb_hid_node_and_a_bridge_without_children_are_not_refused_for_hidraw(self):
        plain = ("1-1:1.0", "0003:1a86:5722.0001", "hidraw", "hidraw0")
        for name, options, nodes in (
                ("plain HID", {"classes": ("03",)}, plain),
                ("plain HID with input", {"classes": ("03",)}, ("1-1:1.0", "0003:1a86:5722.0001", "input", "input5")),
                ("two interfaces", {"classes": ("03", "03")},
                 ("1-1:1.1", "0003:1a86:5722.0002", "hidraw", "hidraw1")),
                ("composite, vendor interface and HID", {"classes": ("ff", "03")},
                 ("1-1:1.1", "0003:1a86:5722.0001", "hidraw", "hidraw0")),
                ("bridge that has no child yet", {"classes": ("ff",)}, ()),
                ("HID bridge whose adapter has no HID child yet", {"classes": ("03",)},
                 ("1-1:1.0", "0003:1a86:5722.0001", "i2c-7", "7-0010")),
                ("deepest allowed folder", {"classes": ("ff",)}, tuple("abcdefgh"))):
            with self.subTest(name=name):
                usb = FakeUsb(self._fresh())
                device = usb.add(**options)
                if nodes:
                    usb.add_node(device, *nodes)
                sysfs = str(usb.sysfs)
                self.assertFalse(udev_uaccess.connected_devices("1a86", "5722", sysfs)[0]["foreign_hid"])
                self.assertIsInstance(
                    udev_uaccess.prepare(False, "hidraw", "1a86", "5722",
                                         udev_uaccess.rule_digest("hidraw", "1a86", "5722"), sysfs=sysfs), list)
        self.write('SUBSYSTEM=="hidraw", ATTRS{idVendor}=="1a86", ATTRS{idProduct}=="5722"\n')
        usb = FakeUsb(self._fresh())
        device = usb.add(classes=("ff",))
        usb.add_node(device, "1-1:1.0", "bluetooth", "hci0", "0005:1a86:5722.0001")
        plan = udev_uaccess.plan(self.module, rules_directory=str(self.rules_directory), sysfs=str(usb.sysfs))
        self.assertEqual(plan["devices"][0]["subsystem"], "hidraw")
        self.assertIn("not a plain USB one", plan["devices"][0]["blocked"])
        self.assertIn("cannot be skipped", plan["devices"][0]["blocked"])

    def test_links_below_the_device_are_not_followed_and_what_cannot_be_read_is_refused(self):
        usb = FakeUsb(self._fresh())
        device = usb.add(classes=("03",))
        outside = Path(self._fresh()) / "outside"
        (outside / "0005:1a86:5722.0001").mkdir(parents=True)
        interface = os.path.join(device, "1-1:1.0")
        os.symlink(outside, os.path.join(interface, "link"))
        os.symlink(device, os.path.join(interface, "again"))
        sysfs = str(usb.sysfs)
        self.assertFalse(udev_uaccess.connected_devices("1a86", "5722", sysfs)[0]["foreign_hid"])
        self.assertFalse(helper.usb_devices("1a86", "5722", sysfs)[0]["foreign_hid"])
        real_scandir = os.scandir

        def failing(path):
            if str(path).endswith("1-1:1.0"):
                raise PermissionError(13, "denied")
            return real_scandir(path)

        with patch("os.scandir", side_effect=failing):
            self.assertTrue(udev_uaccess.connected_devices("1a86", "5722", sysfs)[0]["foreign_hid"])
            self.assertTrue(helper.usb_devices("1a86", "5722", sysfs)[0]["foreign_hid"])
        with patch.object(udev_uaccess, "MAX_WALK_ENTRIES", 2), patch.object(helper, "MAX_WALK_ENTRIES", 2):
            self.assertTrue(udev_uaccess.connected_devices("1a86", "5722", sysfs)[0]["foreign_hid"])
            self.assertTrue(helper.usb_devices("1a86", "5722", sysfs)[0]["foreign_hid"])

    def test_the_texts_of_the_new_refusals_exist_in_both_languages(self):
        for key in ("udev.wireless", "udev.foreign_hid"):
            texts = []
            for language in ("en", "es"):
                with using_language(language):
                    text = udev_uaccess.t(key)
                    self.assertNotEqual(text, key)
                    self.assertNotIn("udev.", text)
                    texts.append(text)
            self.assertNotEqual(*texts)

    def test_the_refusals_are_told_apart_and_texts_exist_in_both_languages(self):
        for options, key in (({"classes": ("08",)}, "udev.storage"), ({"classes": ("09",)}, "udev.hub"),
                             ({"classes": ("03",), "protocols": ("01",)}, "udev.keyboard")):
            with self.subTest(key=key):
                usb = FakeUsb(self._fresh())
                usb.add(**options)
                found = udev_uaccess.connected_devices("1a86", "5722", str(usb.sysfs))
                self.assertEqual(udev_uaccess.first_refusal(found, "usb"), key)
                for language in ("en", "es"):
                    with using_language(language):
                        text = udev_uaccess.blocked_text(found, "usb")
                        self.assertTrue(text)
                        self.assertNotIn("udev.", text)
                        self.assertEqual(text, udev_uaccess.t(key))
        self.assertEqual(udev_uaccess.first_refusal([], "usb"), "")

    def test_storage_is_blocked_for_the_hidraw_and_tty_rules_too(self):
        self.write('SUBSYSTEM=="hidraw", ATTRS{idVendor}=="1a86", ATTRS{idProduct}=="5722"\n')
        self.usb.add(classes=("03", "08"))
        device = self.plan()["devices"][0]
        self.assertEqual(device["subsystem"], "hidraw")
        self.assertTrue(device["blocked"])

    def test_a_hidraw_or_tty_request_is_never_the_usbfs_rule_even_with_subsystems_usb(self):
        for rule, expected in (
                ('SUBSYSTEMS=="usb", KERNEL=="hidraw*", ATTRS{idVendor}=="1a86", ATTRS{idProduct}=="5722"', "hidraw"),
                ('KERNEL=="hidraw*", SUBSYSTEMS=="usb", ATTRS{idVendor}=="1a86", ATTRS{idProduct}=="5722"', "hidraw"),
                ('SUBSYSTEMS=="usb", KERNEL=="ttyUSB*", ATTRS{idVendor}=="1a86", ATTRS{idProduct}=="5722"', "tty"),
                ('SUBSYSTEMS=="usb", KERNEL=="ttyACM[0-9]*", ATTRS{idVendor}=="1a86", ATTRS{idProduct}=="5722"', "tty"),
                ('SUBSYSTEMS=="usb", KERNELS=="hidraw*", ATTRS{idVendor}=="1a86", ATTRS{idProduct}=="5722"', "hidraw"),
                ('SUBSYSTEM=="usb", KERNEL=="hidraw*", ATTRS{idVendor}=="1a86", ATTRS{idProduct}=="5722"', "hidraw"),
                ('SUBSYSTEM=="hidraw", SUBSYSTEMS=="usb", ATTRS{idVendor}=="1a86", ATTRS{idProduct}=="5722"', "hidraw"),
                ('SUBSYSTEMS=="usb", ATTRS{idVendor}=="1a86", ATTRS{idProduct}=="5722"', "usb"),
                ('SUBSYSTEM=="usb", KERNEL=="1-2", ATTR{idVendor}=="1a86", ATTR{idProduct}=="5722"', "usb")):
            with self.subTest(rule=rule):
                self.write(rule + "\n")
                plan = self.plan()
                self.assertEqual(plan["rejected"], [])
                self.assertEqual([item["subsystem"] for item in plan["devices"]], [expected])
                self.assertEqual(plan["devices"][0]["rule"], helper.rule_text(expected, "1a86", "5722"))
                if expected != "usb":
                    self.assertNotIn("usb_device", plan["devices"][0]["rule"])
                    self.assertNotIn("usb", plan["devices"][0]["name"])
        # The vendor's script, with the same two lines, gives the same answer.
        self.write(rules=VENDOR_RULE,
                   script='echo \'SUBSYSTEMS=="usb", KERNEL=="hidraw*", ATTRS{idVendor}=="1a86", '
                          'ATTRS{idProduct}=="5722", MODE="0660"\' > x\n')
        self.assertEqual(sorted(item["subsystem"] for item in self.plan()["devices"]), ["hidraw", "usb"])

    def test_a_request_that_contradicts_itself_is_rejected_instead_of_guessed(self):
        for rule in ('SUBSYSTEM=="hidraw", KERNEL=="ttyUSB*", ATTRS{idVendor}=="1a86", ATTRS{idProduct}=="5722"',
                     'SUBSYSTEM=="tty", KERNEL=="hidraw*", ATTRS{idVendor}=="1a86", ATTRS{idProduct}=="5722"',
                     'KERNEL=="hidraw*", KERNEL=="ttyUSB*", ATTRS{idVendor}=="1a86", ATTRS{idProduct}=="5722"'):
            with self.subTest(rule=rule):
                self.write(rule + "\n")
                plan = self.plan()
                self.assertEqual(plan["devices"], [])
                self.assertEqual(len(plan["rejected"]), 1)

    def test_uppercase_ids_hidraw_tty_and_kernel_names_are_understood(self):
        self.write(
            'SUBSYSTEM=="hidraw", ATTRS{idVendor}=="1A86", ATTRS{idProduct}=="5722", MODE="0660"\n'
            'KERNEL=="ttyUSB*", ATTRS{idVendor}=="0403", ATTRS{idProduct}=="6001"\n')
        plan = self.plan()
        self.assertEqual(plan["rejected"], [])
        self.assertEqual([(d["subsystem"], d["vendor"], d["product"]) for d in plan["devices"]],
                         [("hidraw", "1a86", "5722"), ("tty", "0403", "6001")])

    def test_every_forbidden_key_rejects_the_whole_step_and_says_why(self):
        for key, assignment in (
                ("RUN", 'RUN+="/bin/sh -c x"'), ("PROGRAM", 'PROGRAM=="/bin/x"'), ("IMPORT", 'IMPORT{program}="x"'),
                ("ENV", 'ENV{ID_X}="1"'), ("GOTO", 'GOTO="end"'), ("OWNER", 'OWNER="root"'),
                ("GROUP", 'GROUP="wheel"')):
            with self.subTest(key=key):
                self.write(VENDOR_RULE + 'SUBSYSTEMS=="usb", ATTRS{idVendor}=="1a86", ATTRS{idProduct}=="5723", '
                           + assignment + "\n")
                plan = self.plan()
                self.assertEqual(plan["devices"], [])
                self.assertEqual(len(plan["rejected"]), 1)
                self.assertIn(key, plan["rejected"][0])
                self.assertIn("70-vendor.rules", plan["rejected"][0])

    def test_a_mode_more_permissive_than_0660_is_rejected_and_explained(self):
        for mode in ("0666", "0664", "0670", "0777", "0661", "1660"):
            with self.subTest(mode=mode):
                self.write(f'SUBSYSTEMS=="usb", ATTRS{{idVendor}}=="1a86", ATTRS{{idProduct}}=="5722", MODE="{mode}"\n')
                plan = self.plan()
                self.assertEqual(plan["devices"], [])
                self.assertIn("0660", plan["rejected"][0])
                self.assertIn(mode, plan["rejected"][0])

    def test_modes_up_to_0660_are_accepted_and_a_mode_that_is_not_octal_is_not(self):
        for mode in ("0660", "0600", "0640", "0440", "660"):
            with self.subTest(mode=mode):
                self.write(f'SUBSYSTEMS=="usb", ATTRS{{idVendor}}=="1a86", ATTRS{{idProduct}}=="5722", MODE="{mode}"\n')
                self.assertEqual(self.plan()["rejected"], [])
        for mode in ("rw", "0o660", "66", "0668", ""):
            with self.subTest(mode=mode):
                self.write(f'SUBSYSTEMS=="usb", ATTRS{{idVendor}}=="1a86", ATTRS{{idProduct}}=="5722", MODE="{mode}"\n')
                self.assertEqual(len(self.plan()["rejected"]), 1)

    def test_forbidden_keys_and_permissive_modes_in_the_script_are_rejected_too(self):
        for line in ('echo \'SUBSYSTEM=="usb", ATTRS{idVendor}=="1a86", ATTRS{idProduct}=="5722", RUN+="/x"\'',
                     'echo \'SUBSYSTEM=="usb", ATTRS{idVendor}=="1a86", ATTRS{idProduct}=="5722", MODE="0666"\'',
                     'echo \'GROUP="plugdev"\' >> /etc/udev/rules.d/x.rules',
                     'echo \'OWNER="root"\''):
            with self.subTest(line=line):
                self.write(script=VENDOR_SCRIPT + line + "\n")
                plan = self.plan()
                self.assertEqual(plan["devices"], [])
                self.assertEqual(len(plan["rejected"]), 1)
                self.assertIn(udev_uaccess.SCRIPT_NAME, plan["rejected"][0])

    def test_the_script_alone_never_makes_a_device_and_a_mention_that_is_not_a_rule_is_rejected(self):
        self.write(rules=VENDOR_RULE, script=VENDOR_SCRIPT + "echo idVendor is 1a86\n")
        self.assertEqual(len(self.plan()["rejected"]), 1)

    def test_identifiers_that_are_not_four_hexadecimal_digits_are_rejected(self):
        for vendor, product in (("1a8", "5722"), ("1a86g", "5722"), ("1a86", "57 2"), ("*", "5722"),
                                ("1a86", "5722 "), ("0x1a86", "5722"), ("1a86\u0661", "5722")):
            with self.subTest(vendor=vendor, product=product):
                self.write(f'SUBSYSTEMS=="usb", ATTRS{{idVendor}}=="{vendor}", ATTRS{{idProduct}}=="{product}"\n')
                plan = self.plan()
                self.assertEqual(plan["devices"], [])
                self.assertTrue(plan["rejected"])

    def test_other_attributes_operators_subsystems_and_unknown_text_are_rejected(self):
        for rule in (
                'SUBSYSTEMS=="usb", ATTRS{serial}=="1", ATTRS{idVendor}=="1a86", ATTRS{idProduct}=="5722"',
                'SUBSYSTEMS=="usb", ATTRS{idVendor}!="1a86", ATTRS{idProduct}=="5722"',
                'SUBSYSTEMS=="net", ATTRS{idVendor}=="1a86", ATTRS{idProduct}=="5722"',
                'SUBSYSTEMS=="usb", ATTRS{idVendor}=="1a86", ATTRS{idVendor}=="1a87", ATTRS{idProduct}=="5722"',
                'SUBSYSTEMS=="usb", ATTRS{idVendor}=="1a86"',
                'ATTRS{idVendor}=="1a86", ATTRS{idProduct}=="5722"',
                'SUBSYSTEMS=="usb", ATTRS{idVendor}=="1a86", ATTRS{idProduct}=="5722", NAME="x"',
                'SUBSYSTEMS=="usb", ATTRS{idVendor}=="1a86", ATTRS{idProduct}=="5722" $(id)',
                'this is not a rule'):
            with self.subTest(rule=rule):
                self.write(rule + "\n")
                plan = self.plan()
                self.assertEqual(plan["devices"], [])
                self.assertTrue(plan["rejected"])

    def test_comments_blank_lines_and_continuations_are_read_but_not_executed_or_trusted(self):
        self.write('# vendor\n\nSUBSYSTEMS=="usb", \\\n  ATTRS{idVendor}=="1a86", ATTRS{idProduct}=="5722"\n')
        plan = self.plan()
        self.assertEqual(plan["rejected"], [])
        self.assertEqual(len(plan["devices"]), 1)

    def test_a_driver_without_the_script_does_not_offer_the_step(self):
        self.write(script=None)
        plan = self.plan()
        self.assertFalse(plan["available"])
        self.assertEqual(plan["devices"], [])

    def test_a_driver_with_the_script_but_without_rules_or_devices_is_rejected(self):
        self.write(rules=None)
        self.assertIn("rules", self.plan()["rejected"][0])
        self.write(rules="# nothing\n")
        self.assertEqual(self.plan()["devices"], [])
        self.assertTrue(self.plan()["rejected"])

    def test_links_big_files_special_files_and_binary_text_are_rejected(self):
        self.write()
        outside = self.root / "outside.rules"
        outside.write_text(VENDOR_RULE, encoding="utf-8")
        (self.module / "extra.rules").symlink_to(outside)
        plan = self.plan()
        self.assertEqual(plan["devices"], [])
        self.assertTrue(plan["rejected"])
        (self.module / "extra.rules").unlink()
        self.write(rules=VENDOR_RULE + "# " + "x" * udev_uaccess.MAX_FILE_BYTES + "\n")
        self.assertTrue(self.plan()["rejected"])
        (self.module / "70-vendor.rules").write_bytes(b"\xff\xfe\x00")
        self.assertTrue(self.plan()["rejected"])
        (self.module / "70-vendor.rules").unlink()
        os.mkfifo(self.module / "70-vendor.rules")
        self.assertEqual(self.plan()["devices"], [])
        (self.module / "70-vendor.rules").unlink()
        self.write()
        (self.module / udev_uaccess.SCRIPT_NAME).unlink()
        (self.module / udev_uaccess.SCRIPT_NAME).symlink_to(outside)
        self.assertTrue(self.plan()["rejected"])

    def test_a_linked_module_folder_is_not_followed(self):
        self.write()
        link = self.root / "link"
        link.symlink_to(self.module)
        self.assertFalse(udev_uaccess.plan(link, rules_directory=str(self.rules_directory))["available"])

    def test_too_many_files_or_devices_are_rejected(self):
        self.write()
        for number in range(udev_uaccess.MAX_RULES_FILES):
            (self.module / f"extra{number}.rules").write_text(VENDOR_RULE, encoding="utf-8")
        self.assertTrue(self.plan()["rejected"])
        for path in self.module.glob("extra*.rules"):
            path.unlink()
        rules = "".join(
            f'SUBSYSTEMS=="usb", ATTRS{{idVendor}}=="1a86", ATTRS{{idProduct}}=="{number:04x}"\n'
            for number in range(udev_uaccess.MAX_DEVICES + 1))
        self.write(rules=rules)
        self.assertTrue(self.plan()["rejected"])

    def test_the_state_of_the_rule_is_read_from_the_rules_directory(self):
        self.write()
        (self.rules_directory / "70-swayshell-1a86-5722.rules").write_text(
            helper.rule_text("usb", "1a86", "5722"), encoding="ascii")
        self.assertTrue(self.plan()["devices"][0]["installed"])
        # A file with our name and another text is not "not installed": it is there and can be removed.
        (self.rules_directory / "70-swayshell-1a86-5722.rules").write_text("other\n", encoding="ascii")
        self.assertEqual(self.plan()["devices"][0]["installed"], "other")
        (self.rules_directory / "70-swayshell-1a86-5722.rules").unlink()
        self.assertIs(self.plan()["devices"][0]["installed"], False)

    def test_nothing_of_the_module_is_executed_and_it_is_read_once(self):
        self.write()
        opened = []
        real = os.open

        def spy(path, *args, **kwargs):
            opened.append(str(path))
            return real(path, *args, **kwargs)

        with patch("os.open", side_effect=spy), \
                patch("subprocess.run", side_effect=AssertionError("run")), \
                patch("subprocess.Popen", side_effect=AssertionError("popen")), \
                patch("os.system", side_effect=AssertionError("system")):
            self.plan()
        # The installed rule is also opened (to tell its state); it is not a file of the module.
        installed = str(self.rules_directory) + os.sep
        self.assertEqual(sorted(name for name in opened
                                if name.endswith((".rules", ".sh")) and not name.startswith(installed)),
                         ["70-vendor.rules", udev_uaccess.SCRIPT_NAME])

    def test_criterion_1_a_file_changed_after_the_review_gives_a_different_rule_or_a_rejection(self):
        # The review showed the rule of 1a86:5722 with its SHA-256. The file now says another device: reading
        # again shows the new rule (new SHA-256), and the old SHA-256 cannot be used for it.
        self.write()
        reviewed = self.plan()["devices"][0]
        self.write(rules=VENDOR_RULE.replace("5722", "5799"))
        changed = self.plan()["devices"][0]
        self.assertNotEqual(changed["sha256"], reviewed["sha256"])
        self.assertEqual(udev_uaccess.prepare(False, "usb", "1a86", "5799", reviewed["sha256"]), "udev.changed")
        # And a file that now carries a forbidden key is rejected instead of giving any rule.
        self.write(rules=VENDOR_RULE.replace('TAG+="uaccess"', 'RUN+="/bin/x"'))
        self.assertEqual(self.plan()["devices"], [])
        self.assertTrue(self.plan()["rejected"])


class LongLineTests(unittest.TestCase):
    def test_a_line_longer_than_the_limit_is_rejected_in_the_script_and_in_the_rules(self):
        line = " " * udev_uaccess.MAX_LINE_CHARS + "idVendor"
        joined = ("x" * 3000 + "\\\n") * 2 + "idVendor"
        for analyse in (udev_uaccess.analyse_script, udev_uaccess.analyse_rules):
            for text in (line, joined):
                with self.subTest(analyse=analyse.__name__), using_language("en"), \
                        self.assertRaisesRegex(udev_uaccess.Rejected, "too long"):
                    analyse(text, "file")

    def test_the_search_in_a_script_line_does_not_start_on_spaces_or_inside_a_word(self):
        # What made the search quadratic: an attempt on every space or letter of a long run.
        self.assertIsNone(udev_uaccess.SCRIPT_TOKEN.match(' MODE="0660"'))
        self.assertIsNone(udev_uaccess.SCRIPT_TOKEN.match('MODE="0660"', 1))
        line = 'echo SUBSYSTEM=="usb", ATTRS{idVendor}=="0416", MODE="0660"'
        self.assertEqual([match.group(1) for match in udev_uaccess.SCRIPT_TOKEN.finditer(line)],
                         ["SUBSYSTEM", "ATTRS", "MODE"])


class ApplyTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(using_language("en"))
        self.digest = udev_uaccess.rule_digest("usb", "1a86", "5722")
        # The device is connected (and is not storage): the same check that the helper makes as root.
        self.usb = FakeUsb(self.enterContext(tempfile.TemporaryDirectory()))
        self.usb.add()
        self.sysfs = str(self.usb.sysfs)

    def test_going_over_a_limit_of_sysfs_is_a_refusal_as_storage_and_not_a_cut(self):
        def runner(*_args, **_kwargs):
            raise AssertionError("started")

        # Another device: sysfs lists two devices and, besides, the interface entries, which do not count.
        self.usb.add("1-2", vendor="046d", product="c52b")
        with patch.object(udev_uaccess, "MAX_SYSFS_ENTRIES", 2):
            found = udev_uaccess.connected_devices("1a86", "5722", self.sysfs)
            self.assertEqual(len(found), 1)
            self.assertFalse(found[0]["storage"])
        with patch.object(udev_uaccess, "MAX_SYSFS_ENTRIES", 1):
            found = udev_uaccess.connected_devices("1a86", "5722", self.sysfs)
            self.assertEqual(len(found), 1)
            self.assertTrue(found[0]["storage"])
            self.assertEqual(found[0]["classes"], [udev_uaccess.UNREADABLE_CLASS])
            for subsystem in SUBSYSTEMS_UNDER_TEST:
                with self.subTest(subsystem=subsystem):
                    self.assertEqual(udev_uaccess.first_refusal(found, subsystem), "udev.storage")
                    self.assertEqual(
                        udev_uaccess.change(False, subsystem, "1a86", "5722",
                                            udev_uaccess.rule_digest(subsystem, "1a86", "5722"), runner=runner,
                                            sysfs=self.sysfs), "udev.storage")
        # Too many interfaces in one device are not cut either: the ones that would not be read are unreadable.
        many = FakeUsb(self.enterContext(tempfile.TemporaryDirectory()))
        many.add(classes=("03", "03", "03"))
        self.assertFalse(udev_uaccess.connected_devices("1a86", "5722", str(many.sysfs))[0]["storage"])
        with patch.object(udev_uaccess, "MAX_SYSFS_ENTRIES", 2):
            self.assertTrue(udev_uaccess.connected_devices("1a86", "5722", str(many.sysfs))[0]["storage"])
            self.assertEqual(udev_uaccess.change(False, "usb", "1a86", "5722", self.digest, runner=runner,
                                                 sysfs=str(many.sysfs)), "udev.storage")

    def test_installing_needs_the_device_connected_and_not_storage_before_anything_is_started(self):
        def runner(*_args, **_kwargs):
            raise AssertionError("started")

        empty = FakeUsb(self.enterContext(tempfile.TemporaryDirectory()))
        self.assertEqual(udev_uaccess.change(False, "usb", "1a86", "5722", self.digest, runner=runner,
                                             sysfs=str(empty.sysfs)), "udev.not_connected")
        storage = FakeUsb(self.enterContext(tempfile.TemporaryDirectory()))
        storage.add(classes=("03", "08"))
        self.assertEqual(udev_uaccess.change(False, "usb", "1a86", "5722", self.digest, runner=runner,
                                             sysfs=str(storage.sysfs)), "udev.storage")
        for options, key in (({"classes": ("09",)}, "udev.hub"), ({"classes": ("00", "09")}, "udev.hub"),
                             ({"classes": ("03",), "protocols": ("01",)}, "udev.keyboard"),
                             ({"classes": ("ff", "03"), "protocols": ("00", "01")}, "udev.keyboard")):
            refused = FakeUsb(self.enterContext(tempfile.TemporaryDirectory()))
            refused.add(**options)
            for subsystem in SUBSYSTEMS_UNDER_TEST:
                with self.subTest(key=key, options=options, subsystem=subsystem):
                    self.assertEqual(
                        udev_uaccess.change(False, subsystem, "1a86", "5722",
                                            udev_uaccess.rule_digest(subsystem, "1a86", "5722"), runner=runner,
                                            sysfs=str(refused.sysfs)), key)
        # Removing does not need the device.
        self.assertEqual(udev_uaccess.change(True, "usb", "1a86", "5722", runner=lambda *a, **k: answer(0),
                                             sysfs=str(empty.sysfs)), "")

    def test_the_refusals_of_the_helper_as_root_are_told_apart(self):
        for code, key in ((3, "udev.storage"), (4, "udev.not_connected"), (5, "udev.hub"), (6, "udev.keyboard"),
                          (7, "udev.wireless"), (8, "udev.foreign_hid"), (9, "udev.not_allowed"),
                          (2, "udev.helper_rejected"), (1, "udev.failed"), (10, "udev.incomplete"),
                          (11, "udev.failed")):
            with self.subTest(code=code):
                self.assertEqual(udev_uaccess.change(False, "usb", "1a86", "5722", self.digest, sysfs=self.sysfs,
                                                     runner=lambda *a, code=code, **k: answer(code)), key)
        # A removal that ends uncertain is told the same way.
        self.assertEqual(udev_uaccess.change(True, "usb", "1a86", "5722", sysfs=self.sysfs,
                                             runner=lambda *a, **k: answer(10)), "udev.incomplete")

    def test_the_uncertain_result_has_a_text_in_both_languages_that_does_not_say_it_failed_cleanly(self):
        texts = []
        for language in ("en", "es"):
            with using_language(language):
                text = udev_uaccess.t("udev.incomplete")
            self.assertNotEqual(text, "udev.incomplete")
            self.assertNotEqual(text, udev_uaccess.t("udev.failed"))
            texts.append(text)
        self.assertNotEqual(*texts)
        for language in ("en", "es"):
            data = json.loads((ROOT / f"i18n/{language}.json").read_text(encoding="utf-8"))
            self.assertIn("udev.incomplete", data)
        # It is not a refusal: the table of refusals does not have it.
        self.assertNotIn("udev.incomplete", udev_uaccess.HELPER_REFUSALS.values())

    def test_the_command_is_pkexec_with_the_helper_inside_a_named_user_unit(self):
        argv = udev_uaccess.prepare(False, "usb", "1a86", "5722", self.digest, sysfs=self.sysfs)
        self.assertEqual(argv[:2], ["/usr/bin/systemd-run", "--user"])
        self.assertIn("--wait", argv)
        self.assertIn("--expand-environment=no", argv)
        tail = argv[argv.index("--") + 1:]
        self.assertEqual(tail, ["/usr/bin/pkexec", "/usr/libexec/swayshell/udev-uaccess", "--subsystem", "usb",
                                "--vendor", "1a86", "--product", "5722", "--sha256", self.digest])
        self.assertTrue(any(item.startswith("--unit=" + privileged_unit.UNIT_PREFIX) for item in argv), argv)
        removal = udev_uaccess.prepare(True, "usb", "1a86", "5722")
        self.assertEqual(removal[removal.index("--") + 1:],
                         ["/usr/bin/pkexec", "/usr/libexec/swayshell/udev-uaccess", "--remove", "--subsystem",
                          "usb", "--vendor", "1a86", "--product", "5722"])

    def test_nothing_is_started_for_invalid_data_or_a_digest_that_is_not_the_reviewed_rule(self):
        for arguments in ((False, "net", "1a86", "5722", self.digest), (False, "usb", "1A86", "5722", self.digest),
                          (False, "usb", "1a86", "57221", self.digest), (True, "usb", "1a86", "--x"),
                          (True, "usb\n", "1a86", "5722"), (True, "usb", "1a86 ", "5722")):
            with self.subTest(arguments=arguments):
                self.assertEqual(udev_uaccess.prepare(*arguments), "udev.invalid")
        for digest in ("", "0" * 64, self.digest.upper(), self.digest[:-1], "x" * 64):
            with self.subTest(digest=digest):
                self.assertEqual(udev_uaccess.prepare(False, "usb", "1a86", "5722", digest), "udev.changed")

        def runner(*_args, **_kwargs):
            raise AssertionError("started")

        self.assertEqual(udev_uaccess.change(False, "usb", "1a86", "5722", "0" * 64, runner=runner), "udev.changed")
        self.assertEqual(udev_uaccess.change(False, "net", "1a86", "5722", self.digest, runner=runner),
                         "udev.invalid")

    def test_the_answer_distinguishes_done_cancelled_and_failed(self):
        calls = []

        def runner_with(code):
            def runner(args, **kwargs):
                calls.append(args)
                return answer(code)
            return runner

        self.assertEqual(udev_uaccess.change(False, "usb", "1a86", "5722", self.digest, sysfs=self.sysfs,
                                             runner=runner_with(0)), "")
        # Only 126 is the dialog dismissed; 127 is no authorization, no agent or an error running the command.
        self.assertEqual(
            udev_uaccess.change(False, "usb", "1a86", "5722", self.digest, sysfs=self.sysfs,
                                runner=runner_with(126)), "udev.cancelled")
        self.assertEqual(
            udev_uaccess.change(False, "usb", "1a86", "5722", self.digest, sysfs=self.sysfs,
                                runner=runner_with(127)), "udev.not_authorized")
        # A helper installed from another template rejects the request (status 2): it has to be installed again.
        for remove in (False, True):
            self.assertEqual(
                udev_uaccess.change(remove, "usb", "1a86", "5722", "" if remove else self.digest,
                                    sysfs=self.sysfs, runner=runner_with(2)), "udev.helper_rejected")
        for code in (1, 255):
            self.assertEqual(
                udev_uaccess.change(True, "usb", "1a86", "5722", runner=runner_with(code)), "udev.failed")
        # One call per answer above: 0, 126, 127, 2 (install and removal) and 1 and 255 (removal).
        self.assertEqual(len(calls), 7)

    def test_the_messages_of_a_not_authorized_pkexec_and_of_an_old_helper_are_true_and_in_both_languages(self):
        cancelled = {}
        for language in ("es", "en"):
            data = json.loads((ROOT / f"i18n/{language}.json").read_text(encoding="utf-8"))
            for key in ("udev.not_authorized", "udev.helper_rejected",
                        "modules_manager.permission_other_text_blocked", "cli.module_udev_remove_sha256"):
                self.assertIn(key, data)
            cancelled[language] = data["udev.cancelled"]
            self.assertNotEqual(data["udev.not_authorized"], data["udev.cancelled"])
            self.assertIn("scripts/install.sh --driver-permissions", data["udev.helper_rejected"])
            with using_language(language):
                self.assertIn("scripts/install.sh --driver-permissions", udev_uaccess.t("udev.helper_rejected"))
                self.assertNotEqual(udev_uaccess.t("udev.not_authorized"), udev_uaccess.t("udev.failed"))
        self.assertNotEqual(*cancelled.values())

    def test_a_helper_that_is_not_installed_says_how_to_install_it_and_nothing_is_started(self):
        # `pkexec` answers 127 for a program that is not there too: it must not read as a cancelled dialog.
        calls = []

        def runner(args, **kwargs):
            calls.append(args)
            return answer(127)
        path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "udev-uaccess"
        with patch.object(udev_uaccess, "helper_missing", REAL_HELPER_MISSING), \
                patch.object(udev_uaccess, "HELPER", str(path)):
            for remove, digest in ((False, self.digest), (True, "")):
                self.assertEqual(udev_uaccess.change(remove, "usb", "1a86", "5722", digest, sysfs=self.sysfs,
                                                     runner=runner), "udev.helper_missing")
            self.assertEqual(calls, [])
            # With the helper in place, 127 is the authorization that could not be obtained, not a dismissed dialog.
            path.write_text("", encoding="ascii")
            self.assertEqual(udev_uaccess.change(True, "usb", "1a86", "5722", runner=runner),
                             "udev.not_authorized")
            self.assertEqual(len(calls), 1)
        for language in ("es", "en"):
            with using_language(language):
                self.assertIn("scripts/install.sh --driver-permissions", udev_uaccess.t("udev.helper_missing"))

    def test_criterion_6_a_timeout_or_an_interruption_stops_the_unit_and_answers_uncertain(self):
        for error in (subprocess.TimeoutExpired(["x"], 1), udev_uaccess.Interrupted("boom")):
            calls = []

            def runner(args, error=error, calls=calls, **kwargs):
                calls.append(args)
                if len(calls) == 1:
                    raise error
                return answer(0)

            with self.subTest(error=type(error).__name__):
                self.assertEqual(
                    udev_uaccess.change(False, "usb", "1a86", "5722", self.digest, sysfs=self.sysfs,
                                        runner=runner), "udev.uncertain")
                self.assertEqual(len(calls), 2)
                self.assertEqual(calls[1], privileged_unit.stop_argv(calls[0]))

    def test_a_signal_that_ended_the_client_is_uncertain_and_a_failed_stop_is_still_uncertain(self):
        calls = []

        def runner(args, **kwargs):
            calls.append(args)
            return answer(-9 if len(calls) == 1 else 1)

        with redirect_stderr(io.StringIO()), patch.object(privileged_unit.syslog, "syslog"):
            self.assertEqual(udev_uaccess.change(False, "usb", "1a86", "5722", self.digest, sysfs=self.sysfs,
                                                 runner=runner), "udev.uncertain")
        self.assertEqual(len(calls), 2)

    def test_a_client_that_cannot_start_is_a_plain_failure(self):
        def runner(args, **kwargs):
            raise FileNotFoundError(args[0])

        self.assertEqual(udev_uaccess.change(False, "usb", "1a86", "5722", self.digest, sysfs=self.sysfs,
                                             runner=runner), "udev.failed")


class HelperTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.directory = self.root / "rules.d"
        self.digest = helper.rule_digest("usb", "1a86", "5722")
        self.commands = []
        # One connected device (a HID that is not a keyboard) and another one of another vendor.
        self.usb = FakeUsb(self.root)
        self.device = self.usb.add("1-1", classes=("03",))
        self.other = self.usb.add("1-2", vendor="046d", product="c52b", classes=("03",))
        self.fake = {"sysfs": str(self.usb.sysfs), "prefix": self.usb.prefix}

    def runner(self, argv, **kwargs):
        self.commands.append((list(argv), kwargs))
        return answer(0)

    def execute(self, request, **overrides):
        options = {"directory": str(self.directory), "runner": self.runner, **self.fake}
        options.update(overrides)
        return helper.execute(request, **options)

    def request(self, **overrides):
        data = {"remove": False, "subsystem": "usb", "vendor": "1a86", "product": "5722", "sha256": self.digest}
        data.update(overrides)
        return data

    def test_an_interruption_that_is_not_an_oserror_also_puts_the_previous_rule_back(self):
        self.directory.mkdir()
        path = self.directory / "70-swayshell-1a86-5722.rules"
        path.write_text("previous\n")
        reloads = []

        def runner(argv, **kwargs):
            if argv[1:] == ["control", "--reload"]:
                reloads.append(path.read_text())
                if len(reloads) == 1:
                    raise KeyboardInterrupt
            return answer(0)

        try:
            with self.assertRaises(helper.Incomplete):
                self.execute(self.request(), runner=runner)
        except KeyboardInterrupt:
            self.fail("the interruption left: " + path.read_text())
        self.assertEqual(path.read_text(), "previous\n")
        self.assertEqual(reloads[-1], "previous\n")

    def test_the_arguments_are_checked_strictly(self):
        good =["--subsystem", "usb", "--vendor", "1a86", "--product", "5722", "--sha256", self.digest]
        self.assertEqual(helper.parse(good), self.request())
        self.assertEqual(helper.parse(["--remove", "--subsystem", "tty", "--vendor", "0403", "--product", "6001"]),
                         self.request(remove=True, subsystem="tty", vendor="0403", product="6001", sha256=""))
        for bad in ([], good[:-2], good + ["--extra", "1"], good + good,
                    ["--subsystem", "net", *good[2:]], ["--subsystem", "usb", "--vendor", "1A86", *good[4:]],
                    ["--subsystem", "usb", "--vendor", "1a86", "--product", "572", *good[6:]],
                    [*good[:-1], "ABC"], ["--remove", *good], ["--remove", "--remove", *good[:6]],
                    ["--subsystem", "usb", "--vendor", "1a86", "--product", "5722", "--sha256"],
                    ["--subsystem=usb", "--vendor=1a86", "--product=5722", "--sha256=" + self.digest],
                    ["--subsystem", "usb", "--vendor", "../..", "--product", "5722", "--sha256", self.digest]):
            with self.subTest(bad=bad), self.assertRaises(helper.UsageError):
                helper.parse(bad)

    def test_the_rule_is_written_atomically_as_root_readable_0644_text_then_the_commands_run(self):
        code = self.execute(self.request())
        self.assertEqual(code, 0)
        path = self.directory / "70-swayshell-1a86-5722.rules"
        self.assertEqual(path.read_text(encoding="ascii"), helper.rule_text("usb", "1a86", "5722"))
        self.assertEqual(path.stat().st_mode & 0o7777, 0o644)
        self.assertEqual(sorted(entry.name for entry in self.directory.iterdir()), [path.name])
        # `change` on the device and everything below it (`--parent-match`), only that device, never `add`
        # and never every device of the vendor.
        self.assertEqual([item[0] for item in self.commands], [
            ["/usr/sbin/restorecon", "--", str(path)],
            ["/usr/bin/udevadm", "control", "--reload"],
            ["/usr/bin/udevadm", "trigger", "--action=change", "--parent-match=" + self.device]])
        for _argv, kwargs in self.commands:
            self.assertEqual(kwargs["env"], helper.ENVIRONMENT)
            self.assertIs(kwargs["check"], False)
        for argv, _kwargs in self.commands:
            self.assertFalse(any(item.startswith(("--attr-match", "--action=add")) for item in argv), argv)

    def test_the_trigger_reaches_the_children_of_the_device_and_each_device_with_those_ids(self):
        second = self.usb.add("2-3", classes=("03",))
        self.execute(self.request())
        triggers = [item[0] for item in self.commands if item[0][1] == "trigger"]
        self.assertEqual(triggers, [["/usr/bin/udevadm", "trigger", "--action=change", "--parent-match=" + path]
                                    for path in sorted((self.device, second))])
        self.assertNotIn(self.other, [argv[-1].split("=", 1)[1] for argv in triggers])

    def test_a_path_outside_the_device_tree_or_gone_is_never_passed_to_udevadm(self):
        self.execute(self.request(), prefix="/sys/devices/")
        path = self.directory / "70-swayshell-1a86-5722.rules"
        self.assertEqual([item[0] for item in self.commands], [
            ["/usr/sbin/restorecon", "--", str(path)], ["/usr/bin/udevadm", "control", "--reload"]])
        # A device that disappeared after it was listed is skipped too.
        self.commands.clear()
        gone = [{"path": self.usb.prefix + "gone", "storage": False, "hub": False, "keyboard": False,
                 "wireless": False, "foreign_hid": False}]
        with patch.object(helper, "usb_devices", return_value=gone):
            self.execute(self.request())
        self.assertFalse(any(item[0][1] == "trigger" for item in self.commands))

    def test_a_digest_that_is_not_the_one_of_the_generated_rule_writes_nothing(self):
        with self.assertRaises(helper.UsageError):
            self.execute(self.request(sha256="0" * 64))
        with self.assertRaises(helper.UsageError):
            self.execute(self.request(product="5723"))
        self.assertFalse(self.directory.exists() and any(self.directory.iterdir()))
        self.assertEqual(self.commands, [])

    def failing(self, *words, only_first=False):
        """A runner that fails each command with one of `words` in its argv (only the first such one if asked)."""
        failed = []

        def runner(argv, **kwargs):
            self.commands.append((list(argv), kwargs))
            if any(word in item for item in argv for word in words) and not (only_first and failed):
                failed.append(list(argv))
                return answer(1)
            return answer(0)
        return runner

    def make_rule(self, content="old\n"):
        self.directory.mkdir(exist_ok=True)
        path = self.directory / "70-swayshell-1a86-5722.rules"
        if content is not None:
            path.write_text(content, encoding="ascii")
        return path

    def test_an_existing_rule_is_replaced_whole(self):
        path = self.make_rule()
        self.execute(self.request())
        self.assertEqual(path.read_text(encoding="ascii"), helper.rule_text("usb", "1a86", "5722"))

    def test_a_failed_restorecon_puts_the_previous_rule_back_and_is_an_uncertain_result(self):
        # The rename already happened: udevd may read the new rule from then on, so it is never a plain failure.
        path = self.make_rule()
        with self.assertRaises(helper.Incomplete):
            self.execute(self.request(), runner=self.failing("restorecon", only_first=True))
        self.assertEqual(path.read_text(encoding="ascii"), "old\n")
        self.assertEqual(path.stat().st_mode & 0o7777, 0o644)
        self.assertEqual(sorted(entry.name for entry in self.directory.iterdir()), [path.name])
        # The new file failed its context, then the old one got its context back and udev read it again.
        self.assertEqual([item[0] for item in self.commands], [
            ["/usr/sbin/restorecon", "--", str(path)], ["/usr/sbin/restorecon", "--", str(path)],
            ["/usr/bin/udevadm", "control", "--reload"]])

    def test_a_failed_restorecon_without_a_previous_rule_deletes_the_new_one(self):
        path = self.make_rule(None)
        with self.assertRaises(helper.Incomplete):
            self.execute(self.request(), runner=self.failing("restorecon"))
        self.assertFalse(path.exists())
        self.assertEqual(list(self.directory.iterdir()), [])
        self.assertEqual([item[0] for item in self.commands], [
            ["/usr/sbin/restorecon", "--", str(path)], ["/usr/bin/udevadm", "control", "--reload"]])

    def test_a_failed_reload_is_undone_and_is_an_uncertain_result(self):
        # A reload that failed or timed out may have reached udevd, which then reads the new rule: a device
        # connected before the previous file is back may have been tagged. Nothing was triggered here.
        path = self.make_rule()
        with self.assertRaises(helper.Incomplete):
            self.execute(self.request(), runner=self.failing("--reload", only_first=True))
        self.assertEqual(path.read_text(encoding="ascii"), "old\n")
        # The last thing run is the reload that makes udev read the file that was put back.
        self.assertEqual(self.commands[-1][0], ["/usr/bin/udevadm", "control", "--reload"])
        self.assertFalse(any(item[0][1] == "trigger" for item in self.commands))

    def test_a_failure_after_udev_read_the_new_rule_is_an_uncertain_result_even_for_the_first_trigger(self):
        # A trigger that fails or times out may already have sent its event, and a device connected between
        # the rename and the restore may have been tagged: neither is a plain failure ("nothing changed").
        path = self.make_rule()
        with self.assertRaises(helper.Incomplete):
            self.execute(self.request(), runner=self.failing("trigger", only_first=True))
        self.assertEqual(path.read_text(encoding="ascii"), "old\n")
        self.assertEqual(self.commands[-1][0], ["/usr/bin/udevadm", "control", "--reload"])
        self.assertFalse(any(item[0][1] == "trigger" and item[0][-1].endswith("1-2") for item in self.commands))
        # Nor can a list of devices that is read after the reload be a plain failure.
        self.commands.clear()
        path = self.make_rule()
        with patch.object(helper, "trigger_targets", side_effect=OSError("sysfs lists too much")), \
                self.assertRaises(helper.Incomplete):
            self.execute(self.request())
        self.assertEqual(path.read_text(encoding="ascii"), "old\n")
        self.assertFalse(any(item[0][1] == "trigger" for item in self.commands))
        # A rule that did not exist before is deleted, and it is still uncertain.
        path.unlink()
        with patch.object(helper, "trigger_targets", side_effect=OSError("sysfs lists too much")), \
                self.assertRaises(helper.Incomplete):
            self.execute(self.request())
        self.assertFalse(path.exists())

    def test_a_path_is_recorded_before_its_trigger_runs_so_a_failed_trigger_counts_as_reached(self):
        done = []
        with self.assertRaises(OSError):
            helper.trigger_changes(self.failing("trigger"), "1a86", "5722", done=done, **self.fake)
        self.assertEqual(done, [self.device])
        done = []
        with self.assertRaises(OSError):
            helper.reload_rules(self.failing("trigger"), "1a86", "5722", done=done, **self.fake)
        self.assertEqual(done, [self.device])

    def test_a_trigger_that_fails_after_another_worked_is_an_uncertain_result(self):
        second = self.usb.add("2-3", classes=("03",))
        path = self.make_rule()
        with self.assertRaises(helper.Incomplete):
            self.execute(self.request(), runner=self.failing(second))
        # What was written is gone, but the first device already got its ACL: that is what is reported.
        self.assertEqual(path.read_text(encoding="ascii"), "old\n")
        self.assertEqual(self.commands[-1][0], ["/usr/bin/udevadm", "control", "--reload"])
        self.assertTrue(any(item[0][1] == "trigger" and item[0][-1].endswith(self.device) for item in self.commands))

    def test_a_failure_that_cannot_be_undone_is_an_uncertain_result(self):
        # With a previous rule: the file is put back, but neither its context nor the reload can be done (every
        # command fails), so what udev reads is not known.
        path = self.make_rule()
        with self.assertRaises(helper.Incomplete) as raised:
            self.execute(self.request(), runner=lambda *a, **k: answer(1))
        self.assertEqual(path.read_text(encoding="ascii"), "old\n")
        self.assertIn("the rule file was put back, but restorecon and the udev reload failed", str(raised.exception))
        self.assertNotIn("the new rule may be in place", str(raised.exception))
        # Without one: the new file is deleted, but udev cannot be told to read the directory again.
        path.unlink()
        with self.assertRaises(helper.Incomplete) as raised:
            self.execute(self.request(), runner=lambda *a, **k: answer(1))
        self.assertFalse(path.exists())
        self.assertIn("the rule file was deleted, but the udev reload failed", str(raised.exception))

    def test_the_reload_of_the_undo_is_tried_even_when_restorecon_fails_again(self):
        # restorecon fails for the new file and again for the old one: the old file is back and udev has to
        # read it, so the last command is still the reload, and the message says the file is back.
        path = self.make_rule()
        with self.assertRaises(helper.Incomplete) as raised:
            self.execute(self.request(), runner=self.failing("restorecon"))
        self.assertEqual(path.read_text(encoding="ascii"), "old\n")
        self.assertEqual([item[0] for item in self.commands], [
            ["/usr/sbin/restorecon", "--", str(path)], ["/usr/sbin/restorecon", "--", str(path)],
            ["/usr/bin/udevadm", "control", "--reload"]])
        self.assertIn("the rule file was put back, but restorecon failed", str(raised.exception))
        self.assertNotIn("the new rule may be in place", str(raised.exception))

    def test_a_reload_that_fails_again_in_the_undo_says_the_file_is_back(self):
        path = self.make_rule()
        with self.assertRaises(helper.Incomplete) as raised:
            self.execute(self.request(), runner=self.failing("--reload"))
        self.assertEqual(path.read_text(encoding="ascii"), "old\n")
        self.assertEqual(self.commands[-1][0], ["/usr/bin/udevadm", "control", "--reload"])
        self.assertIn("the rule file was put back, but the udev reload failed", str(raised.exception))
        self.assertNotIn("the new rule may be in place", str(raised.exception))

    def test_a_file_that_cannot_be_put_back_says_the_new_rule_may_be_in_place_and_does_not_reload(self):
        # A reload would make udev read the new rule that stays in the file: it is not run in the undo.
        path = self.make_rule()
        real_write = helper.write_atomically
        calls = []

        def write_once(directory, name, data, placed=None):
            calls.append(name)
            if len(calls) == 2:
                raise OSError("no space")
            return real_write(directory, name, data, placed)
        with patch.object(helper, "write_atomically", side_effect=write_once), \
                self.assertRaises(helper.Incomplete) as raised:
            self.execute(self.request(), runner=self.failing("restorecon", only_first=True))
        self.assertEqual(path.read_text(encoding="ascii"), helper.rule_text("usb", "1a86", "5722"))
        self.assertEqual([item[0] for item in self.commands], [["/usr/sbin/restorecon", "--", str(path)]])
        self.assertIn(helper.FILE_NOT_BACK, str(raised.exception))
        self.assertIn("the new rule may be in place", str(raised.exception))

    def test_restore_rule_tells_what_failed_and_reloads_after_a_file_that_is_back(self):
        path = self.make_rule()
        self.assertIsNone(helper.restore_rule(self.runner, str(self.directory), path.name, b"back\n"))
        self.assertEqual(path.read_bytes(), b"back\n")
        self.assertEqual([item[0] for item in self.commands], [
            ["/usr/sbin/restorecon", "--", str(path)], ["/usr/bin/udevadm", "control", "--reload"]])
        self.commands.clear()
        problem = helper.restore_rule(self.failing("restorecon"), str(self.directory), path.name, b"again\n")
        self.assertEqual(problem, "the rule file was put back, but restorecon failed")
        self.assertEqual(self.commands[-1][0], ["/usr/bin/udevadm", "control", "--reload"])
        self.commands.clear()
        problem = helper.restore_rule(lambda *a, **k: answer(1), str(self.directory), path.name, None)
        self.assertEqual(problem, "the rule file was deleted, but the udev reload failed")
        self.assertFalse(path.exists())
        # A file that cannot be put back: nothing else is run.
        self.commands.clear()
        with patch.object(helper, "write_atomically", side_effect=OSError("no space")):
            self.assertEqual(helper.restore_rule(self.runner, str(self.directory), path.name, b"x\n"),
                             helper.FILE_NOT_BACK)
        self.assertEqual(self.commands, [])

    def test_the_texts_about_the_limits_of_the_walks_say_which_subsystems_they_count_for(self):
        # The limits of the HID walk (entries, depth) only make a refusal for hidraw (status 8, `check_devices`);
        # those of the sysfs devices and of the interfaces of one device are storage (status 3) for every subsystem.
        for path in ("scripts/udev_uaccess_helper.py", "lib/swayshell/udev_uaccess.py"):
            source = " ".join((ROOT / path).read_text(encoding="utf-8").split())
            with self.subTest(path=path):
                self.assertIn("The limits of the USB devices of sysfs and of the interfaces of one device count "
                              "for every subsystem", source)
                self.assertIn("The limits of the HID walk (its entries and its depth) count only for", source)
                self.assertNotIn("Going over any limit of those walks", source)
        docs = " ".join((ROOT / "docs/MODULOS-EXTERNOS.md").read_text(encoding="utf-8").split())
        self.assertIn("cuentan para todos los subsistemas", docs)
        self.assertIn("solo cuentan para `hidraw`", docs)
        self.assertNotIn("Superar cualquier límite de recorrido", docs)

    def test_a_rule_that_cannot_be_read_back_stops_the_install_before_anything_is_written(self):
        target = self.root / "target"
        target.write_text("x\n")
        self.directory.mkdir()
        path = self.directory / "70-swayshell-1a86-5722.rules"
        for name, make in (("symlink", lambda: path.symlink_to(target)), ("directory", path.mkdir),
                           ("too big", lambda: path.write_bytes(b"#" * (helper.MAX_RULE_BYTES + 1)))):
            with self.subTest(name=name):
                make()
                with self.assertRaises(OSError):
                    self.execute(self.request())
                self.assertEqual(self.commands, [])
                self.assertEqual(target.read_text(), "x\n")
                if path.is_dir():
                    path.rmdir()
                else:
                    path.unlink()
        self.assertEqual(helper.read_rule(str(path)), None)
        path.write_bytes(b"a" * helper.MAX_RULE_BYTES)
        self.assertEqual(helper.read_rule(str(path)), b"a" * helper.MAX_RULE_BYTES)

    def test_a_fifo_in_the_place_of_the_rule_is_an_error_and_never_blocks(self):
        # Opened without `O_NONBLOCK`, the open of a FIFO waits for a writer that never comes.
        self.directory.mkdir()
        path = self.directory / "70-swayshell-1a86-5722.rules"
        os.mkfifo(path)

        def blocked(_signal, _frame):
            raise AssertionError("read_rule waited on a FIFO")
        previous_handler = signal.signal(signal.SIGALRM, blocked)
        signal.alarm(5)
        try:
            with self.assertRaises(OSError):
                helper.read_rule(str(path))
            with self.assertRaises(OSError):
                self.execute(self.request())
        finally:
            signal.alarm(0)
            signal.signal(signal.SIGALRM, previous_handler)
        self.assertEqual(self.commands, [])
        self.assertEqual(sorted(entry.name for entry in self.directory.iterdir()), [path.name])

    def test_a_failure_of_the_sync_after_the_rename_puts_the_previous_rule_back_and_is_uncertain(self):
        # The rename already replaced the file when the directory is synced: that failure is undone like any
        # other, and, as any failure from the rename on, it is an uncertain result and never a plain failure.
        real_fsync = os.fsync
        calls = []

        def failing_second_sync(descriptor):
            calls.append(descriptor)
            if len(calls) == 2:
                raise OSError("sync of the directory failed")
            return real_fsync(descriptor)
        path = self.make_rule()
        with patch.object(helper.os, "fsync", side_effect=failing_second_sync), \
                self.assertRaises(helper.Incomplete):
            self.execute(self.request())
        self.assertEqual(path.read_text(encoding="ascii"), "old\n")
        self.assertEqual(sorted(entry.name for entry in self.directory.iterdir()), [path.name])
        # The old file got its context back and udev read it again; nothing was triggered.
        self.assertEqual([item[0] for item in self.commands], [
            ["/usr/sbin/restorecon", "--", str(path)], ["/usr/bin/udevadm", "control", "--reload"]])
        # Without a previous rule the new one is deleted.
        self.commands.clear()
        calls.clear()
        path.unlink()
        with patch.object(helper.os, "fsync", side_effect=failing_second_sync), \
                self.assertRaises(helper.Incomplete):
            self.execute(self.request())
        self.assertFalse(path.exists())
        self.assertEqual(list(self.directory.iterdir()), [])
        self.assertEqual([item[0] for item in self.commands], [["/usr/bin/udevadm", "control", "--reload"]])

    def test_a_sync_failure_that_cannot_be_undone_is_an_uncertain_result(self):
        real_fsync = os.fsync
        calls = []

        def failing_second_sync(descriptor):
            calls.append(descriptor)
            if len(calls) == 2:
                raise OSError("sync of the directory failed")
            return real_fsync(descriptor)
        self.make_rule()
        with patch.object(helper.os, "fsync", side_effect=failing_second_sync), \
                self.assertRaises(helper.Incomplete):
            self.execute(self.request(), runner=lambda *a, **k: answer(1))

    def test_a_failure_before_the_rename_changes_nothing_and_is_a_plain_failure(self):
        path = self.make_rule()
        with patch.object(helper.tempfile, "mkstemp", side_effect=OSError("no space")), \
                self.assertRaises(OSError) as raised:
            self.execute(self.request())
        self.assertNotIsInstance(raised.exception, helper.Incomplete)
        self.assertEqual(path.read_text(encoding="ascii"), "old\n")
        self.assertEqual(self.commands, [])

    def test_the_texts_about_usb_id_are_the_ones_the_source_of_the_builtin_supports(self):
        # `usb_id` reads `descriptors` into 18 + 65535 bytes; the 512 bytes are the list it produces. A cut,
        # empty or missing list is closed by the rule. A descriptor of length 2 is not: `usb_id` stops reading
        # (`break`, length under 3) and still writes the final ":", so the list is whole and the texts say that
        # nothing fails closed there. The cut happens only above the whole file less 9 bytes, not "what is left".
        for path in ("scripts/udev_uaccess_helper.py", "lib/swayshell/udev_uaccess.py"):
            source = " ".join((ROOT / path).read_text(encoding="utf-8").split())
            with self.subTest(path=path):
                self.assertIn("18 + 65535", source)
                self.assertIn("some 72 different interfaces", source)
                self.assertIn('ID_USB_INTERFACES=="*:??????:"', source)
                self.assertIn("a descriptor of length 2", source)
                self.assertIn("`:ff0000:`, a whole list without the keyboard", source)
                self.assertIn("nothing fails closed in this case", source)
                self.assertIn("longer than the whole `descriptors` file less 9 bytes", source)
                self.assertNotIn("larger than what is left", source)
                self.assertNotIn("fixed-size buffer", source)
        docs = " ".join((ROOT / "docs/MODULOS-EXTERNOS.md").read_text(encoding="utf-8").split())
        self.assertIn("18 + 65535", docs)
        self.assertIn("unas 72 interfaces distintas", docs)
        self.assertIn('ID_USB_INTERFACES=="*:??????:"', docs)
        self.assertIn("descriptor de longitud 2", docs)
        self.assertIn("`:ff0000:`: una lista completa sin el teclado", docs)
        self.assertIn("**En este caso la regla no falla cerrada.**", docs)
        self.assertIn("más largo que **el archivo `descriptors` entero** menos 9 bytes", docs)
        self.assertNotIn("mayor que lo que queda", docs)
        self.assertNotIn("no se puede cerrar desde la regla", docs)
        self.assertNotIn("menor que 3", docs)
        self.assertNotIn("búfer de unos 512 bytes", docs)

    def test_a_descriptor_of_length_2_gives_a_whole_list_that_the_rule_does_not_stop(self):
        # Model of `dev_if_packed_info` of systemd (as read in its source): the descriptors are walked by their
        # length; one under 3 stops the walk (`break`) and the list is still closed with ":"; one longer than the
        # whole file less 9 bytes is "Corrupt data" and leaves the list without its final ":".
        def usb_id_list(descriptors, size):
            result, position = ":", 0
            for length, interface in descriptors:
                if position + 9 >= size:
                    break
                if length < 3:
                    break
                if length > size - 9:
                    return result.rstrip(":")
                position += length
                if interface:
                    result += interface + ":"
            return result
        refused = udev_uaccess.REFUSED_INTERFACES.split("|")

        def tagged(value):
            return (fnmatch.fnmatchcase(value, udev_uaccess.COMPLETE_INTERFACES)
                    and not any(fnmatch.fnmatchcase(value, pattern) for pattern in refused))
        honest = [(9, "ff0000"), (9, "030101")]
        self.assertEqual(usb_id_list(honest, 40), ":ff0000:030101:")
        self.assertFalse(tagged(usb_id_list(honest, 40)))
        # The case of the finding: a vendor interface, a descriptor of length 2, then a keyboard interface.
        crafted = [(9, "ff0000"), (2, ""), (9, "030101")]
        self.assertEqual(usb_id_list(crafted, 40), ":ff0000:")
        self.assertTrue(tagged(usb_id_list(crafted, 40)))
        # A length over the whole file less 9 bytes is the case that does fail closed.
        corrupt = [(9, "030101"), (35, "")]
        self.assertEqual(usb_id_list(corrupt, 40), ":030101")
        self.assertFalse(tagged(usb_id_list(corrupt, 40)))
        # "What is left" is not the limit: 27 bytes are left at the third descriptor, which claims 30, and the
        # list is still whole (what comes after is not read), not cut.
        overshoot = [(9, "ff0000"), (9, "ff0100"), (30, ""), (9, "030101")]
        self.assertEqual(usb_id_list(overshoot, 45), ":ff0000:ff0100:")
        self.assertTrue(tagged(usb_id_list(overshoot, 45)))

    def test_the_texts_say_that_any_failure_from_the_rename_on_is_uncertain(self):
        for path in ("scripts/udev_uaccess_helper.py", "lib/swayshell/udev_uaccess.py"):
            source = " ".join((ROOT / path).read_text(encoding="utf-8").split())
            with self.subTest(path=path):
                self.assertIn("any failure (`restorecon`, the reload, the listing of the devices or a trigger) "
                              "is uncertain (status 10)", source)
                self.assertNotIn("had not been told to read the new rule", source)
                self.assertNotIn("as long as udev had not been told", source)
        docs = " ".join((ROOT / "docs/MODULOS-EXTERNOS.md").read_text(encoding="utf-8").split())
        self.assertIn("**cualquier** fallo (`restorecon`, la recarga, el listado de dispositivos o un `trigger`) "
                      "es **incierto** (estado 10)", docs)
        self.assertNotIn("lo comunica como un fallo normal (estado 1)", docs)
        self.assertNotIn("algún `trigger` ya había llegado", docs)

    def test_a_removal_that_cannot_finish_after_the_file_is_gone_is_an_uncertain_result(self):
        for word in ("--reload", "trigger"):
            with self.subTest(word=word):
                path = self.make_rule()
                with self.assertRaises(helper.Incomplete):
                    self.execute(self.request(remove=True, sha256=""), runner=self.failing(word))
                self.assertFalse(path.exists())

    def test_without_selinux_the_rule_is_installed_and_restorecon_is_not_run(self):
        with patch.object(helper, "uses_selinux", return_value=False):
            self.assertEqual(self.execute(self.request()), 0)
        self.assertNotIn(helper.RESTORECON, [item[0][0] for item in self.commands])

    def test_a_device_without_interfaces_is_refused_on_both_sides_whatever_its_class(self):
        for device_class in ("00", "02", "ef", "ff"):
            with self.subTest(device_class=device_class):
                usb = FakeUsb(self.enterContext(tempfile.TemporaryDirectory()))
                usb.add(classes=(), device_class=device_class)
                self.assertTrue(udev_uaccess.connected_devices("1a86", "5722", str(usb.sysfs))[0]["storage"])
                with self.assertRaises(helper.Refused) as raised:
                    self.execute(self.request(), sysfs=str(usb.sysfs), prefix=usb.prefix)
                self.assertEqual(raised.exception.status, helper.EXIT_STORAGE)

    def test_going_over_the_limit_of_devices_is_a_refusal_and_not_a_cut(self):
        # Two devices; the interfaces are listed in sysfs too, but they do not count against the limit.
        with patch.object(helper, "MAX_SYSFS_ENTRIES", 2):
            found = helper.usb_devices("1a86", "5722", str(self.usb.sysfs))
            self.assertEqual([item["path"] for item in found], [self.device])
            self.assertFalse(found[0]["storage"])
            self.assertEqual(self.execute(self.request()), 0)
        self.commands.clear()
        self.directory.joinpath("70-swayshell-1a86-5722.rules").unlink()
        with patch.object(helper, "MAX_SYSFS_ENTRIES", 1):
            found = helper.usb_devices("1a86", "5722", str(self.usb.sysfs))
            self.assertEqual(len(found), 1)
            self.assertTrue(found[0]["storage"])
            self.assertEqual(found[0]["path"], "")
            for subsystem in SUBSYSTEMS_UNDER_TEST:
                with self.assertRaises(helper.Refused) as raised:
                    self.execute(self.request(subsystem=subsystem,
                                              sha256=helper.rule_digest(subsystem, "1a86", "5722")))
                self.assertEqual(raised.exception.status, helper.EXIT_STORAGE)
            self.assertEqual(self.commands, [])
            self.assertEqual(list(self.directory.iterdir()), [])
            # Nor is a list that is too long triggered in part: it is an error, and a removal says it is uncertain.
            with self.assertRaises(OSError):
                helper.trigger_targets("1a86", "5722", str(self.usb.sysfs), self.usb.prefix)
            self.make_rule()
            with self.assertRaises(helper.Incomplete):
                self.execute(self.request(remove=True, sha256=""))
            self.assertEqual([item[0] for item in self.commands], [["/usr/bin/udevadm", "control", "--reload"]])

    def test_going_over_the_limit_of_interfaces_is_a_refusal_and_not_a_cut(self):
        usb = FakeUsb(self.enterContext(tempfile.TemporaryDirectory()))
        usb.add(classes=("03", "03", "03"))
        self.assertFalse(helper.usb_devices("1a86", "5722", str(usb.sysfs))[0]["storage"])
        with patch.object(helper, "MAX_SYSFS_ENTRIES", 2):
            self.assertTrue(helper.usb_devices("1a86", "5722", str(usb.sysfs))[0]["storage"])
            with self.assertRaises(helper.Refused) as raised:
                self.execute(self.request(), sysfs=str(usb.sysfs))
            self.assertEqual(raised.exception.status, helper.EXIT_STORAGE)

    def test_main_answers_10_for_an_uncertain_result_and_1_for_a_plain_failure(self):
        arguments = ["--subsystem", "usb", "--vendor", "1a86", "--product", "5722", "--sha256", self.digest]
        self.assertEqual(helper.EXIT_INCOMPLETE, 10)
        for status, error in ((10, helper.Incomplete("udev may not have read it")), (1, OSError("restorecon failed"))):
            with self.subTest(status=status), patch("os.geteuid", return_value=0), patch("os.umask"), \
                    patch.object(helper, "execute", side_effect=error), redirect_stderr(io.StringIO()) as stderr:
                self.assertEqual(helper.main(arguments), status)
                self.assertIn("uncertain" if status == 10 else "failed", stderr.getvalue())

    def test_removing_deletes_only_the_generated_file_and_triggers_change_on_the_device_tree(self):
        self.directory.mkdir()
        mine = self.directory / "70-swayshell-1a86-5722.rules"
        other = self.directory / "70-other-1a86-5722.rules"
        mine.write_text("x\n")
        other.write_text("y\n")
        self.assertEqual(self.execute(self.request(remove=True, sha256="")), 0)
        self.assertFalse(mine.exists())
        self.assertTrue(other.exists())
        self.assertEqual([item[0] for item in self.commands], [
            ["/usr/bin/udevadm", "control", "--reload"],
            ["/usr/bin/udevadm", "trigger", "--action=change", "--parent-match=" + self.device]])
        # Nothing to remove is not an error, and a device that is not connected is not triggered.
        self.commands.clear()
        self.usb = FakeUsb(self.enterContext(tempfile.TemporaryDirectory()))
        self.execute(self.request(remove=True, sha256=""), sysfs=str(self.usb.sysfs))
        self.assertEqual([item[0] for item in self.commands], [["/usr/bin/udevadm", "control", "--reload"]])

    def test_a_device_that_is_not_connected_is_refused_before_anything_is_written(self):
        empty = FakeUsb(self.enterContext(tempfile.TemporaryDirectory()))
        with self.assertRaises(helper.Refused) as raised:
            self.execute(self.request(), sysfs=str(empty.sysfs))
        self.assertEqual(raised.exception.status, 4)
        self.assertFalse(self.directory.exists() and any(self.directory.iterdir()))
        self.assertEqual(self.commands, [])

    def test_mass_storage_is_refused_as_root_whatever_the_client_said(self):
        for name, options in (("interface", {"classes": ("08",)}), ("composite", {"classes": ("03", "08")}),
                              ("device", {"classes": ("03",), "device_class": "08"}),
                              ("unreadable", {"classes": ("03", "03"), "unreadable": (0,)})):
            with self.subTest(name=name):
                usb = FakeUsb(self.enterContext(tempfile.TemporaryDirectory()))
                usb.add(**options)
                for subsystem in ("usb", "hidraw", "tty"):
                    request = self.request(subsystem=subsystem, sha256=helper.rule_digest(subsystem, "1a86", "5722"))
                    with self.assertRaises(helper.Refused) as raised:
                        self.execute(request, sysfs=str(usb.sysfs))
                    self.assertEqual(raised.exception.status, 3)
                self.assertFalse(self.directory.exists() and any(self.directory.iterdir()))
                self.assertEqual(self.commands, [])

    def test_a_hub_is_refused_as_root_whatever_the_client_said(self):
        for name, options in (("device", {"classes": ("00",), "device_class": "09"}),
                              ("interface", {"classes": ("09",)}), ("composite", {"classes": ("03", "09")})):
            with self.subTest(name=name):
                usb = FakeUsb(self.enterContext(tempfile.TemporaryDirectory()))
                usb.add(**options)
                for subsystem in ("usb", "hidraw", "tty"):
                    request = self.request(subsystem=subsystem, sha256=helper.rule_digest(subsystem, "1a86", "5722"))
                    with self.assertRaises(helper.Refused) as raised:
                        self.execute(request, sysfs=str(usb.sysfs))
                    self.assertEqual(raised.exception.status, 5)
                self.assertFalse(self.directory.exists() and any(self.directory.iterdir()))
                self.assertEqual(self.commands, [])

    def test_a_hid_keyboard_is_refused_as_root_whatever_the_client_said(self):
        for name, options in (("keyboard", {"classes": ("03",), "protocols": ("01",)}),
                              ("composite", {"classes": ("ff", "03"), "protocols": ("00", "01")}),
                              ("unreadable protocol", {"classes": ("03",), "unreadable_protocols": (0,)})):
            with self.subTest(name=name):
                usb = FakeUsb(self.enterContext(tempfile.TemporaryDirectory()))
                usb.add(**options)
                for subsystem in ("usb", "hidraw", "tty"):
                    request = self.request(subsystem=subsystem, sha256=helper.rule_digest(subsystem, "1a86", "5722"))
                    with self.assertRaises(helper.Refused) as raised:
                        self.execute(request, sysfs=str(usb.sysfs))
                    self.assertEqual(raised.exception.status, 6)
                self.assertFalse(self.directory.exists() and any(self.directory.iterdir()))
                self.assertEqual(self.commands, [])

    def test_a_wireless_controller_is_refused_as_root_whatever_the_client_said(self):
        child = ("1-1:1.0", "bluetooth", "hci0", "hci0:1", "0005:1a86:5722.0001", "hidraw", "hidraw3")
        for name, options, nodes in (("device", {"classes": ("00",), "device_class": "e0"}, ()),
                                     ("interface", {"classes": ("e0",)}, ()),
                                     ("with a Bluetooth keyboard below", {"classes": ("e0",)}, child),
                                     ("composite", {"classes": ("ff", "e0")}, ())):
            with self.subTest(name=name):
                usb = FakeUsb(self.enterContext(tempfile.TemporaryDirectory()))
                device = usb.add(**options)
                if nodes:
                    usb.add_node(device, *nodes)
                for subsystem in ("usb", "hidraw", "tty"):
                    request = self.request(subsystem=subsystem, sha256=helper.rule_digest(subsystem, "1a86", "5722"))
                    with self.assertRaises(helper.Refused) as raised:
                        self.execute(request, sysfs=str(usb.sysfs))
                    self.assertEqual(raised.exception.status, 7)
                self.assertFalse(self.directory.exists() and any(self.directory.iterdir()))
                self.assertEqual(self.commands, [])

    def test_a_hid_node_that_is_not_a_plain_usb_one_is_refused_as_root_for_hidraw_only(self):
        bluetooth = ("1-1:1.0", "bluetooth", "hci0", "hci0:1", "0005:1a86:5722.0001", "hidraw", "hidraw3")
        bridge = ("1-1:1.0", "i2c-7", "7-0010", "0018:1a86:5722.0001", "hidraw", "hidraw1")
        # The topology of a CP2112 or an MCP2221 (the I2C adapter hangs from the HID node of the bridge) and of a
        # Logitech receiver (the HID node of the keyboard hangs from the HID node of the receiver).
        class_bridge = ("1-1:1.0", "0003:1a86:5722.0001", "i2c-7", "7-0010", "0018:1a86:5722.0002", "hidraw",
                        "hidraw1")
        receiver = ("1-1:1.0", "0003:1a86:5722.0001", "0003:1a86:5723.0002", "hidraw", "hidraw1")
        for name, options, nodes in (("Bluetooth keyboard", {"classes": ("ff",)}, bluetooth),
                                     ("I2C bridge", {"classes": ("ff",)}, bridge),
                                     ("I2C adapter of a HID bridge (CP2112, MCP2221)", {"classes": ("03",)},
                                      class_bridge),
                                     ("HID node below the HID node of a receiver", {"classes": ("03",)}, receiver),
                                     ("not from an interface", {"classes": ("03",)},
                                      ("1-1:1.0", "extra", "0003:1a86:5722.0001"))):
            with self.subTest(name=name):
                usb = FakeUsb(self.enterContext(tempfile.TemporaryDirectory()))
                device = usb.add(**options)
                usb.add_node(device, *nodes)
                rules = Path(self.enterContext(tempfile.TemporaryDirectory()))
                self.commands.clear()
                request = self.request(subsystem="hidraw", sha256=helper.rule_digest("hidraw", "1a86", "5722"))
                with self.assertRaises(helper.Refused) as raised:
                    self.execute(request, sysfs=str(usb.sysfs), directory=str(rules))
                self.assertEqual(raised.exception.status, 8)
                self.assertEqual(list(rules.iterdir()), [])
                self.assertEqual(self.commands, [])
                # The other rules do not depend on what hangs below the device.
                for subsystem in ("usb", "tty"):
                    self.execute(self.request(subsystem=subsystem,
                                              sha256=helper.rule_digest(subsystem, "1a86", "5722")),
                                 sysfs=str(usb.sysfs), directory=str(rules))
                    self.assertTrue((rules / helper.rule_name(subsystem, "1a86", "5722")).is_file())

    def test_a_plain_usb_hid_node_is_accepted_as_root_for_hidraw(self):
        usb = FakeUsb(self.enterContext(tempfile.TemporaryDirectory()))
        device = usb.add(classes=("03",))
        usb.add_node(device, "1-1:1.0", "0003:1a86:5722.0001", "hidraw", "hidraw0")
        request = self.request(subsystem="hidraw", sha256=helper.rule_digest("hidraw", "1a86", "5722"))
        self.assertEqual(self.execute(request, sysfs=str(usb.sysfs)), 0)
        self.assertEqual((self.directory / helper.rule_name("hidraw", "1a86", "5722")).read_text(encoding="ascii"),
                         helper.rule_text("hidraw", "1a86", "5722"))

    def test_a_device_that_is_not_a_keyboard_is_not_refused_as_root(self):
        for options in ({"classes": ("03",), "protocols": ("02",)}, {"classes": ("ff",), "protocols": ("01",)}):
            with self.subTest(options=options):
                usb = FakeUsb(self.enterContext(tempfile.TemporaryDirectory()))
                usb.add(**options)
                helper.check_devices(helper.usb_devices("1a86", "5722", str(usb.sysfs)), "usb")

    def test_the_user_side_and_the_helper_read_the_same_class_of_every_device(self):
        usb = FakeUsb(self.enterContext(tempfile.TemporaryDirectory()))
        # (storage, hub, keyboard, wireless, foreign HID node)
        cases = (({"classes": ("03",)}, (False, False, False, False, False)),
                 ({"classes": ("08",)}, (True, False, False, False, False)),
                 ({"classes": ("03", "08")}, (True, False, False, False, False)),
                 ({"classes": ("03",), "device_class": "08"}, (True, False, False, False, False)),
                 ({"classes": ("03", "03"), "unreadable": (1,)}, (True, False, False, False, False)),
                 ({"classes": ()}, (True, False, False, False, False)),
                 ({"classes": ("00",), "device_class": "09"}, (False, True, False, False, False)),
                 ({"classes": ("09",)}, (False, True, False, False, False)),
                 ({"classes": ("03", "09")}, (False, True, False, False, False)),
                 ({"classes": ("03",), "protocols": ("01",)}, (False, False, True, False, False)),
                 ({"classes": ("ff", "03"), "protocols": ("00", "01")}, (False, False, True, False, False)),
                 ({"classes": ("03",), "protocols": ("02",)}, (False, False, False, False, False)),
                 ({"classes": ("ff",), "protocols": ("01",)}, (False, False, False, False, False)),
                 ({"classes": ("03",), "unreadable_protocols": (0,)}, (False, False, True, False, False)),
                 ({"classes": ("09", "03"), "protocols": ("00", "01")}, (False, True, True, False, False)),
                 ({"classes": ("00",), "device_class": "e0"}, (False, False, False, True, False)),
                 ({"classes": ("e0",)}, (False, False, False, True, False)),
                 ({"classes": ("E0",)}, (False, False, False, True, False)),
                 ({"classes": ("ff", "e0")}, (False, False, False, True, False)),
                 ({"classes": ("ff",), "nodes": ("1-1:1.0", "bluetooth", "hci0", "0005:1a86:5722.0001")},
                  (False, False, False, False, True)),
                 ({"classes": ("ff",), "nodes": ("1-1:1.0", "i2c-7", "7-0010", "0018:1a86:5722.0001")},
                  (False, False, False, False, True)),
                 ({"classes": ("03",), "nodes": ("1-1:1.0", "0003:1a86:5722.0001", "hidraw", "hidraw0")},
                  (False, False, False, False, False)),
                 ({"classes": ("03",), "nodes": ("1-1:1.0", "0003:1a86:5722.0001", "i2c-7", "7-0010",
                                                 "0018:1a86:5722.0002", "hidraw", "hidraw1")},
                  (False, False, False, False, True)),
                 ({"classes": ("03",), "nodes": ("1-1:1.0", "0003:1a86:5722.0001", "0003:1a86:5723.0002",
                                                 "hidraw", "hidraw1")},
                  (False, False, False, False, True)),
                 ({"classes": ("03",), "nodes": ("1-1:1.0", "0003:1a86:5722.0001", "i2c-7", "7-0010")},
                  (False, False, False, False, False)))
        for position, (options, _expected) in enumerate(cases):
            # Letters, not numbers: sysfs is read in sorted order and "3-10" would come before "3-2".
            name = "3-" + chr(ord("a") + position)
            options = dict(options)
            nodes = options.pop("nodes", ())
            device = usb.add(name, **options)
            if nodes:
                usb.add_node(device, *[part.replace("1-1", name) for part in nodes])
        keys = ("storage", "hub", "keyboard", "wireless", "foreign_hid")
        user = [tuple(item[key] for key in keys)
                for item in udev_uaccess.connected_devices("1a86", "5722", str(usb.sysfs))]
        root = [tuple(item[key] for key in keys) for item in helper.usb_devices("1a86", "5722", str(usb.sysfs))]
        self.assertEqual(user, root)
        self.assertEqual(user, [expected for _options, expected in cases])
        self.assertEqual(udev_uaccess.STORAGE_CLASS, helper.STORAGE_CLASS)
        self.assertEqual(udev_uaccess.HUB_CLASS, helper.HUB_CLASS)
        self.assertEqual(udev_uaccess.HID_CLASS, helper.HID_CLASS)
        self.assertEqual(udev_uaccess.KEYBOARD_PROTOCOL, helper.KEYBOARD_PROTOCOL)
        self.assertEqual(udev_uaccess.UNREADABLE_CLASS, helper.UNREADABLE_CLASS)
        self.assertEqual(udev_uaccess.WIRELESS_CLASS, helper.WIRELESS_CLASS)
        self.assertEqual(udev_uaccess.USB_HID_BUS, helper.USB_HID_BUS)
        self.assertEqual(udev_uaccess.HID_NODE.pattern, helper.HID_NODE.pattern)
        self.assertEqual(udev_uaccess.MAX_WALK_ENTRIES, helper.MAX_WALK_ENTRIES)
        self.assertEqual(udev_uaccess.MAX_WALK_DEPTH, helper.MAX_WALK_DEPTH)
        self.assertEqual(udev_uaccess.MAX_SYSFS_ENTRIES, helper.MAX_SYSFS_ENTRIES)
        self.assertEqual(udev_uaccess.HELPER_INCOMPLETE, helper.EXIT_INCOMPLETE)
        self.assertEqual(helper.EXIT_INCOMPLETE, 10)
        self.assertEqual(udev_uaccess.OVERFLOW["classes"], [helper.UNREADABLE_CLASS])
        self.assertTrue(udev_uaccess.OVERFLOW["storage"] and helper.OVERFLOW["storage"])
        self.assertEqual((helper.EXIT_STORAGE, helper.EXIT_NOT_CONNECTED, helper.EXIT_HUB, helper.EXIT_KEYBOARD,
                          helper.EXIT_WIRELESS, helper.EXIT_FOREIGN_HID, helper.EXIT_NOT_ALLOWED),
                         (3, 4, 5, 6, 7, 8, 9))
        self.assertEqual(udev_uaccess.HELPER_REFUSALS, {helper.EXIT_STORAGE: "udev.storage",
                                                         helper.EXIT_NOT_CONNECTED: "udev.not_connected",
                                                         helper.EXIT_HUB: "udev.hub",
                                                         helper.EXIT_KEYBOARD: "udev.keyboard",
                                                         helper.EXIT_WIRELESS: "udev.wireless",
                                                         helper.EXIT_FOREIGN_HID: "udev.foreign_hid",
                                                         helper.EXIT_NOT_ALLOWED: "udev.not_allowed"})

    def test_the_user_side_and_the_helper_refuse_in_the_same_order_and_for_the_same_reason(self):
        status_of = {helper.EXIT_STORAGE: "udev.storage", helper.EXIT_HUB: "udev.hub",
                     helper.EXIT_KEYBOARD: "udev.keyboard", helper.EXIT_WIRELESS: "udev.wireless",
                     helper.EXIT_FOREIGN_HID: "udev.foreign_hid"}
        bluetooth = ("1-1:1.0", "bluetooth", "hci0", "hci0:1", "0005:1a86:5722.0001", "hidraw", "hidraw3")
        for options in ({"classes": ("08", "09"), "protocols": ("00", "00")},
                        {"classes": ("09", "03"), "protocols": ("00", "01")},
                        {"classes": ("03",), "protocols": ("01",)}, {"classes": ("09",)}, {"classes": ("08",)},
                        {"classes": ("e0",)}, {"classes": ("e0", "09")}, {"classes": ("03", "e0"), "protocols": ("01", "00")},
                        {"classes": ("e0",), "nodes": bluetooth}, {"classes": ("ff",), "nodes": bluetooth}):
            for subsystem in SUBSYSTEMS_UNDER_TEST:
                with self.subTest(options=options, subsystem=subsystem):
                    usb = FakeUsb(self.enterContext(tempfile.TemporaryDirectory()))
                    spec = dict(options)
                    nodes = spec.pop("nodes", ())
                    device = usb.add(**spec)
                    if nodes:
                        usb.add_node(device, *nodes)
                    found = udev_uaccess.connected_devices("1a86", "5722", str(usb.sysfs))
                    if subsystem != "hidraw" and spec["classes"] == ("ff",):
                        # Only hidraw looks at the nodes below the device.
                        self.assertEqual(udev_uaccess.first_refusal(found, subsystem), "")
                        helper.check_devices(helper.usb_devices("1a86", "5722", str(usb.sysfs)), subsystem)
                        continue
                    with self.assertRaises(helper.Refused) as raised:
                        helper.check_devices(helper.usb_devices("1a86", "5722", str(usb.sysfs)), subsystem)
                    self.assertEqual(status_of[raised.exception.status],
                                     udev_uaccess.first_refusal(found, subsystem))

    def test_criterion_2_the_helper_opens_only_the_rules_directory_and_sysfs_never_a_path_it_was_given(self):
        opened = []
        real_open, real_os_open = open, os.open

        def spy_open(path, *args, **kwargs):
            opened.append(str(path))
            return real_open(path, *args, **kwargs)

        def spy_os_open(path, *args, **kwargs):
            opened.append(str(path))
            return real_os_open(path, *args, **kwargs)

        with patch("builtins.open", side_effect=spy_open), patch("os.open", side_effect=spy_os_open):
            self.execute(self.request())
            self.execute(self.request(remove=True, sha256=""))
        self.assertTrue(opened)
        for path in opened:
            self.assertTrue(path == str(self.directory)
                            or path.startswith((str(self.directory) + os.sep, str(self.usb.sysfs) + os.sep)), path)
        # The program has no way to be given a path: its whole interface is the four options.
        source = (ROOT / "scripts/udev_uaccess_helper.py").read_text(encoding="utf-8")
        self.assertEqual(helper.OPTIONS, ("--subsystem", "--vendor", "--product", "--sha256"))
        self.assertNotIn("sys.stdin", source)
        self.assertNotIn("expanduser", source)
        self.assertNotIn("environ", source)
        # The only `open(` reads an attribute of sysfs (the fixed directory and a name the kernel listed).
        self.assertEqual(re.findall(r"\bopen\(", source.replace("os.open(", "").replace("os.fdopen(", "")),
                         ["open("])
        self.assertIn('with open(os.path.join(directory, name), "rb") as handle:', source)
        # The directory of sysfs is fixed: not an option, not an argument, not the environment.
        self.assertEqual(helper.SYSFS_USB, "/sys/bus/usb/devices")
        self.assertEqual(helper.SYSFS_DEVICES, "/sys/devices/")

    def test_main_refuses_to_run_without_root_and_reports_what_it_rejects(self):
        with patch("os.geteuid", return_value=1000), redirect_stderr(io.StringIO()):
            self.assertEqual(helper.main(["--remove", "--subsystem", "usb", "--vendor", "1a86",
                                          "--product", "5722"]), 1)
        with patch("os.geteuid", return_value=0), patch("os.umask"), redirect_stderr(io.StringIO()):
            self.assertEqual(helper.main(["--subsystem", "usb"]), 2)
            self.assertEqual(helper.main(["--subsystem", "usb", "--vendor", "1a86", "--product", "5722",
                                          "--sha256", "0" * 64]), 2)

    def test_main_answers_with_a_distinct_status_for_storage_and_for_a_device_that_is_not_connected(self):
        arguments = ["--subsystem", "usb", "--vendor", "1a86", "--product", "5722", "--sha256", self.digest]
        for status, error in ((3, helper.Refused(3, "storage")), (4, helper.Refused(4, "gone")),
                              (5, helper.Refused(5, "hub")), (6, helper.Refused(6, "keyboard")),
                              (7, helper.Refused(7, "wireless")), (8, helper.Refused(8, "foreign HID")),
                              (9, helper.Refused(9, "not on the list"))):
            with self.subTest(status=status), patch("os.geteuid", return_value=0), patch("os.umask"), \
                    patch.object(helper, "execute", side_effect=error), redirect_stderr(io.StringIO()):
                self.assertEqual(helper.main(arguments), status)

    def test_the_helper_is_a_script_for_the_isolated_system_interpreter(self):
        first = (ROOT / "scripts/udev_uaccess_helper.py").read_bytes().split(b"\n", 1)[0]
        self.assertEqual(first, b"#!/usr/bin/python3 -I")
        tree = (ROOT / "scripts/udev_uaccess_helper.py").read_text(encoding="utf-8")
        names = re.findall(r"^import (\w+)$", tree, re.MULTILINE)
        self.assertTrue(names)
        self.assertNotIn("from swayshell", tree)
        for name in names:
            self.assertIn(name, sys.stdlib_module_names)


class ClosedListTests(unittest.TestCase):
    """The closed list of devices (#488): the root helper and the client serve only these two, no others."""

    def setUp(self):
        self.enterContext(using_language("en"))
        # The module patches the list for the other tests; these ones use the real one.
        self.enterContext(patch.object(helper, "ALLOWED_DEVICES", REAL_HELPER_ALLOWED))
        self.enterContext(patch.object(udev_uaccess, "ALLOWED_DEVICES", REAL_ALLOWED))
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.directory = self.root / "rules.d"
        self.commands = []
        self.usb = FakeUsb(self.root)

    def runner(self, argv, **kwargs):
        self.commands.append((list(argv), kwargs))
        return answer(0)

    def execute(self, remove, subsystem, vendor, product):
        request = {"remove": remove, "subsystem": subsystem, "vendor": vendor, "product": product,
                   "sha256": "" if remove else helper.rule_digest(subsystem, vendor, product)}
        return helper.execute(request, directory=str(self.directory), runner=self.runner,
                              sysfs=str(self.usb.sysfs), prefix=self.usb.prefix)

    def test_the_list_is_the_two_devices_and_the_helper_and_the_client_have_the_same_one(self):
        self.assertEqual(REAL_HELPER_ALLOWED, THE_DEVICES_OF_THE_LIST)
        self.assertEqual(REAL_ALLOWED, THE_DEVICES_OF_THE_LIST)
        self.assertEqual(REAL_ALLOWED, REAL_HELPER_ALLOWED)

    def test_the_membership_is_exact_in_the_subsystem_the_vendor_and_the_product(self):
        for allowed in (REAL_ALLOWED, REAL_HELPER_ALLOWED):
            for device in THE_DEVICES_OF_THE_LIST:
                self.assertIn(device, allowed)
            for device in (("tty", "0416", "5302"), ("hidraw", "0416", "5302"), ("usb", "1b1c", "2b0d"),
                           ("usb", "0416", "5303"), ("usb", "1a86", "5722"), ("hidraw", "5131", "2008"),
                           ("hidraw", "1b1c", "2b0d")):
                with self.subTest(device=device):
                    self.assertNotIn(device, allowed)

    def test_the_keyboard_1b1c_2b0d_is_refused_and_gets_no_rule(self):
        # A CORSAIR VANGUARD 96, four HID interfaces (030102, 030101, 030000, 030000): its hidraw nodes would
        # let any process of the user read the keys as typed. No interface of it is opened either.
        self.usb.add(vendor="1b1c", product="2b0d", classes=("03",) * 4, protocols=("02", "01", "00", "00"))
        for subsystem in SUBSYSTEMS_UNDER_TEST:
            digest = helper.rule_digest(subsystem, "1b1c", "2b0d")
            with self.subTest(subsystem=subsystem):
                with self.assertRaises(helper.Refused) as raised:
                    self.execute(False, subsystem, "1b1c", "2b0d")
                self.assertEqual(raised.exception.status, helper.EXIT_NOT_ALLOWED)
                self.assertEqual(udev_uaccess.change(False, subsystem, "1b1c", "2b0d", digest, runner=self.runner,
                                                     sysfs=str(self.usb.sysfs)), "udev.not_allowed")
        self.assertFalse(self.directory.exists())
        self.assertEqual(self.commands, [])
        docs = " ".join((ROOT / "docs/MODULOS-EXTERNOS.md").read_text(encoding="utf-8").split())
        self.assertIn("Un teclado no está en la lista ni recibe permiso", docs)
        self.assertNotIn("1b1c", docs)
        for language in ("es", "en"):
            catalog = json.loads((ROOT / f"i18n/{language}.json").read_text(encoding="utf-8"))
            for key in ("modules_manager.permission_intro", "udev.not_allowed"):
                self.assertNotIn("1b1c", catalog[key], (language, key))

    def test_a_rule_file_with_another_text_is_told_apart_and_the_helper_removes_it(self):
        self.directory.mkdir()
        path = self.directory / helper.rule_name("hidraw", "5131", "2007")
        path.write_text('SUBSYSTEM=="hidraw", TAG+="uaccess"\n', encoding="ascii")
        self.assertEqual(udev_uaccess.installed_rule("hidraw", "5131", "2007", str(self.directory)), "other")
        self.assertEqual(self.execute(True, "hidraw", "5131", "2007"), 0)
        self.assertFalse(path.exists())

    def test_every_device_of_the_list_is_accepted_by_the_helper_when_it_passes_the_class_checks(self):
        for subsystem, vendor, product in sorted(THE_DEVICES_OF_THE_LIST):
            with self.subTest(device=(subsystem, vendor, product)):
                usb = FakeUsb(self.enterContext(tempfile.TemporaryDirectory()))
                usb.add(vendor=vendor, product=product, classes=("03",))
                directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
                request = {"remove": False, "subsystem": subsystem, "vendor": vendor, "product": product,
                           "sha256": helper.rule_digest(subsystem, vendor, product)}
                self.assertEqual(helper.execute(request, directory=str(directory), runner=self.runner,
                                                sysfs=str(usb.sysfs), prefix=usb.prefix), 0)
                self.assertEqual((directory / helper.rule_name(subsystem, vendor, product)).read_text(
                    encoding="ascii"), helper.rule_text(subsystem, vendor, product))

    def test_the_helper_refuses_to_install_a_device_outside_the_list_before_reading_or_writing_anything(self):
        self.usb.add(vendor="1a86", product="5722", classes=("03",))
        for device in (("usb", "1a86", "5722"), ("hidraw", "1a86", "5722"), ("tty", "0403", "6001"),
                       ("tty", "0416", "5302"), ("hidraw", "1b1c", "2b0e")):
            with self.subTest(device=device):
                with patch.object(helper, "usb_devices", side_effect=AssertionError("sysfs read")), \
                        self.assertRaises(helper.Refused) as raised:
                    self.execute(False, *device)
                self.assertEqual(raised.exception.status, helper.EXIT_NOT_ALLOWED)
                self.assertEqual(helper.EXIT_NOT_ALLOWED, 9)
                self.assertFalse(self.directory.exists())
                self.assertEqual(self.commands, [])

    def test_a_removal_of_a_rule_outside_the_list_is_served_and_deletes_only_that_file(self):
        # Removing never widens access: it works for any well-formed id, on the list or not.
        self.directory.mkdir()
        foreign = self.directory / helper.rule_name("usb", "1a86", "5722")
        foreign.write_text("x\n", encoding="ascii")
        neighbour = self.directory / helper.rule_name("usb", "1a86", "5723")
        neighbour.write_text("y\n", encoding="ascii")
        self.assertEqual(self.execute(True, "usb", "1a86", "5722"), 0)
        self.assertFalse(foreign.exists())
        self.assertTrue(neighbour.exists())
        self.assertEqual(self.commands[0][0], [helper.UDEVADM, "control", "--reload"])

    def test_a_removal_of_any_device_outside_the_list_succeeds_even_without_a_rule(self):
        for device in (("usb", "1a86", "5722"), ("hidraw", "1a86", "5722"), ("tty", "0403", "6001"),
                       ("tty", "0416", "5302"), ("hidraw", "1b1c", "2b0e")):
            with self.subTest(device=device):
                self.assertEqual(self.execute(True, *device), 0)
        self.assertEqual(list(self.directory.iterdir()) if self.directory.exists() else [], [])

    def test_a_removal_of_a_device_of_the_list_is_served(self):
        self.directory.mkdir()
        rule = self.directory / helper.rule_name("usb", "0416", "5302")
        rule.write_text("x\n", encoding="ascii")
        self.assertEqual(self.execute(True, "usb", "0416", "5302"), 0)
        self.assertFalse(rule.exists())

    def test_a_wireless_adapter_with_any_vendor_is_refused_as_not_on_the_list_not_as_a_new_device(self):
        # An adapter of class e0 with a Bluetooth keyboard below, and an I2C bridge: neither is on the list.
        child = ("1-1:1.0", "bluetooth", "hci0", "hci0:1", "0005:1a86:5722.0001", "hidraw", "hidraw3")
        # The real topology of a HID bridge: the I2C adapter hangs from the HID node of the bridge.
        bridge = ("1-2:1.0", "0003:1a86:5723.0001", "i2c-7", "7-0010", "0018:1a86:5723.0002", "hidraw", "hidraw1")
        adapter = self.usb.add("1-1", vendor="1a86", product="5722", classes=("e0",))
        self.usb.add_node(adapter, *child)
        converter = self.usb.add("1-2", vendor="1a86", product="5723", classes=("03",))
        self.usb.add_node(converter, *bridge)
        for product in ("5722", "5723"):
            for subsystem in ("usb", "hidraw", "tty"):
                with self.subTest(product=product, subsystem=subsystem), \
                        self.assertRaises(helper.Refused) as raised:
                    self.execute(False, subsystem, "1a86", product)
                self.assertEqual(raised.exception.status, 9)
        self.assertFalse(self.directory.exists())
        self.assertEqual(self.commands, [])

    def test_a_device_of_the_list_that_is_a_wireless_controller_is_still_refused_as_wireless(self):
        for options in ({"classes": ("e0",)}, {"classes": ("00",), "device_class": "e0"}):
            with self.subTest(options=options):
                usb = FakeUsb(self.enterContext(tempfile.TemporaryDirectory()))
                usb.add(vendor="0416", product="5302", **options)
                request = {"remove": False, "subsystem": "usb", "vendor": "0416", "product": "5302",
                           "sha256": helper.rule_digest("usb", "0416", "5302")}
                with self.assertRaises(helper.Refused) as raised:
                    helper.execute(request, directory=str(self.directory), runner=self.runner,
                                   sysfs=str(usb.sysfs), prefix=usb.prefix)
                self.assertEqual(raised.exception.status, helper.EXIT_WIRELESS)
                self.assertFalse(self.directory.exists())
                self.assertEqual(self.commands, [])

    def test_the_command_line_answers_with_the_status_of_the_list(self):
        digest = helper.rule_digest("usb", "1a86", "5722")
        argv = ["--subsystem", "usb", "--vendor", "1a86", "--product", "5722", "--sha256", digest]
        # The list is checked before the rules directory or the device tree are touched, so nothing real is read.
        errors = io.StringIO()
        with patch.object(helper.os, "geteuid", return_value=0), patch.object(helper.os, "umask"), \
                redirect_stderr(errors):
            self.assertEqual(helper.main(argv), 9)
        self.assertIn("refused", errors.getvalue())

    def test_the_command_line_serves_a_removal_outside_the_list(self):
        # `execute` is stood in for: the real one would touch /etc/udev/rules.d.
        with patch.object(helper.os, "geteuid", return_value=0), patch.object(helper.os, "umask"), \
                patch.object(helper, "execute", return_value=0) as served:
            self.assertEqual(helper.main(["--remove", "--subsystem", "hidraw", "--vendor", "1a86",
                                          "--product", "5722"]), 0)
        served.assert_called_once()
        self.assertTrue(served.call_args.args[0]["remove"])


class ClosedListClientTests(unittest.TestCase):
    """The same closed list on the user side: nothing outside it is shown as installable or started."""

    def setUp(self):
        self.enterContext(using_language("en"))
        self.enterContext(patch.object(udev_uaccess, "ALLOWED_DEVICES", REAL_ALLOWED))
        self.usb = FakeUsb(self.enterContext(tempfile.TemporaryDirectory()))
        self.calls = []

    def runner(self, args, **kwargs):
        self.calls.append(args)
        return answer(0)

    def test_a_device_outside_the_list_is_not_started_to_install(self):
        self.usb.add(vendor="1a86", product="5722", classes=("03",))
        sysfs = str(self.usb.sysfs)
        for subsystem, vendor, product in (("usb", "1a86", "5722"), ("tty", "0403", "6001"),
                                           ("tty", "0416", "5302"), ("hidraw", "1b1c", "2b0e")):
            digest = udev_uaccess.rule_digest(subsystem, vendor, product)
            with self.subTest(device=(subsystem, vendor, product)):
                self.assertEqual(udev_uaccess.prepare(False, subsystem, vendor, product, digest, sysfs=sysfs),
                                 "udev.not_allowed")
                self.assertEqual(udev_uaccess.change(False, subsystem, vendor, product, digest,
                                                     runner=self.runner, sysfs=sysfs), "udev.not_allowed")
        self.assertEqual(self.calls, [])

    def test_a_removal_is_started_for_any_well_formed_device_on_the_list_or_not(self):
        # Removing never widens access: the Remove button must never fail because of the list.
        for subsystem, vendor, product in (("usb", "1a86", "5722"), ("tty", "0403", "6001"),
                                           ("tty", "0416", "5302"), ("hidraw", "1b1c", "2b0e"),
                                           ("usb", "0416", "5302")):
            with self.subTest(device=(subsystem, vendor, product)):
                args = udev_uaccess.prepare(True, subsystem, vendor, product)
                self.assertIsInstance(args, list)
                self.assertEqual(args[-8:], [udev_uaccess.HELPER, "--remove", "--subsystem", subsystem,
                                             "--vendor", vendor, "--product", product])
                self.calls.clear()
                self.assertEqual(udev_uaccess.change(True, subsystem, vendor, product, runner=self.runner), "")
                self.assertEqual(len(self.calls), 1)

    def test_a_removal_with_an_ill_formed_id_is_still_invalid(self):
        for subsystem, vendor, product in (("serial", "1a86", "5722"), ("usb", "1A86", "5722"),
                                           ("usb", "1a86", "572"), ("usb", "1a86", "5722; id")):
            with self.subTest(device=(subsystem, vendor, product)):
                self.assertEqual(udev_uaccess.prepare(True, subsystem, vendor, product), "udev.invalid")
        self.assertEqual(self.calls, [])

    def test_a_wireless_adapter_with_any_vendor_is_not_on_the_list(self):
        adapter = self.usb.add(vendor="1a86", product="5722", classes=("e0",))
        self.usb.add_node(adapter, "1-1:1.0", "bluetooth", "hci0", "hci0:1", "0005:1a86:5722.0001", "hidraw",
                          "hidraw3")
        digest = udev_uaccess.rule_digest("hidraw", "1a86", "5722")
        self.assertEqual(udev_uaccess.change(False, "hidraw", "1a86", "5722", digest, runner=self.runner,
                                             sysfs=str(self.usb.sysfs)), "udev.not_allowed")
        self.assertEqual(self.calls, [])

    def test_a_device_of_the_list_that_is_a_wireless_controller_is_refused_as_wireless(self):
        self.usb.add(vendor="0416", product="5302", classes=("e0",))
        digest = udev_uaccess.rule_digest("usb", "0416", "5302")
        self.assertEqual(udev_uaccess.change(False, "usb", "0416", "5302", digest, runner=self.runner,
                                             sysfs=str(self.usb.sysfs)), "udev.wireless")
        self.assertEqual(self.calls, [])

    def test_the_plan_blocks_a_device_declared_outside_the_list_and_only_that_one(self):
        # The same plan() as the interface calls, with the real list (the other tests stand in for it).
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        module = root / "driver"
        module.mkdir()
        rules_directory = root / "rules.d"
        rules_directory.mkdir()
        (module / udev_uaccess.SCRIPT_NAME).write_text(VENDOR_SCRIPT, encoding="utf-8")
        (module / "70-vendor.rules").write_text(VENDOR_RULE + LISTED_RULE, encoding="utf-8")
        self.usb.add("1-1", vendor="1a86", product="5722", classes=("03",))
        self.usb.add("1-2", vendor="0416", product="5302", classes=("03",))
        plan = udev_uaccess.plan(module, rules_directory=str(rules_directory), sysfs=str(self.usb.sysfs))
        self.assertEqual(plan["rejected"], [])
        devices = {(item["subsystem"], item["vendor"], item["product"]): item for item in plan["devices"]}
        self.assertEqual(sorted(devices), [("usb", "0416", "5302"), ("usb", "1a86", "5722")])
        outside, listed = devices[("usb", "1a86", "5722")], devices[("usb", "0416", "5302")]
        # Connected, harmless by class and declared by the driver, but not on the closed list: no button.
        self.assertTrue(outside["connected"])
        self.assertEqual(outside["blocked"], udev_uaccess.t("udev.not_allowed"))
        self.assertNotEqual(outside["blocked"], "")
        self.assertTrue(listed["connected"])
        self.assertEqual(listed["blocked"], "")
        # The refusal by class still applies to a device of the list.
        self.usb.add("1-3", vendor="0416", product="5302", classes=("e0",))
        plan = udev_uaccess.plan(module, rules_directory=str(rules_directory), sysfs=str(self.usb.sysfs))
        blocked = {(item["vendor"], item["product"]): item["blocked"] for item in plan["devices"]}
        self.assertEqual(blocked[("1a86", "5722")], udev_uaccess.t("udev.not_allowed"))
        self.assertIn("wireless controller", blocked[("0416", "5302")])
        # Not connected: a device of the list is not blocked (the button waits for `connected`).
        empty = FakeUsb(self.enterContext(tempfile.TemporaryDirectory()))
        plan = udev_uaccess.plan(module, rules_directory=str(rules_directory), sysfs=str(empty.sysfs))
        blocked = {(item["vendor"], item["product"]): item["blocked"] for item in plan["devices"]}
        self.assertEqual(blocked[("0416", "5302")], "")
        self.assertEqual(blocked[("1a86", "5722")], udev_uaccess.t("udev.not_allowed"))

    def test_a_device_of_the_list_is_started_with_pkexec(self):
        self.usb.add(vendor="5131", product="2007", classes=("03",))
        digest = udev_uaccess.rule_digest("hidraw", "5131", "2007")
        self.assertEqual(udev_uaccess.change(False, "hidraw", "5131", "2007", digest, runner=self.runner,
                                             sysfs=str(self.usb.sysfs)), "")
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(udev_uaccess.change(True, "hidraw", "5131", "2007", runner=self.runner), "")
        self.assertEqual(len(self.calls), 2)

    def test_the_message_exists_in_both_languages_and_names_the_way_to_add_a_device(self):
        texts = {}
        for language in ("es", "en"):
            with using_language(language):
                texts[language] = udev_uaccess.t("udev.not_allowed")
            self.assertNotEqual(texts[language], "udev.not_allowed")
        self.assertNotEqual(texts["es"], texts["en"])
        for text in texts.values():
            for name in ("0416:5302", "5131:2007"):
                self.assertIn(name, text)


class PolicyTests(unittest.TestCase):
    def setUp(self):
        text = (ROOT / "config/polkit/org.swayshell.udev-uaccess.policy").read_text(encoding="utf-8")
        self.text = text
        self.action = ElementTree.fromstring(text).find("action")  # noqa: S314 - the repository's own file

    def test_the_action_always_asks_the_administrator_and_names_the_helper(self):
        self.assertEqual(self.action.get("id"), "org.swayshell.udev-uaccess")
        defaults = {child.tag: child.text for child in self.action.find("defaults")}
        self.assertEqual(defaults, {"allow_any": "auth_admin", "allow_inactive": "auth_admin",
                                    "allow_active": "auth_admin"})
        self.assertNotIn("_keep", self.text)
        self.assertNotIn("yes", [value.lower() for value in defaults.values()])
        annotations = {item.get("key"): item.text for item in self.action.findall("annotate")}
        self.assertEqual(annotations["org.freedesktop.policykit.exec.path"], udev_uaccess.HELPER)
        self.assertEqual(annotations["org.freedesktop.policykit.exec.allow_gui"], "false")
        self.assertEqual(self.action.get("id"), "org.swayshell.udev-uaccess")

    def test_the_message_shows_the_exact_command_with_the_device_in_both_languages(self):
        messages = self.action.findall("message")
        self.assertEqual(len(messages), 2)
        for message in messages:
            self.assertIn("$(command_line)", message.text)
        self.assertEqual(len(self.action.findall("description")), 2)

    def test_no_doctype_and_no_rule_that_grants_without_a_password(self):
        self.assertNotIn("<!DOCTYPE", self.text)
        self.assertEqual(list((ROOT / "config/polkit").glob("*.rules")), [])
        self.assertEqual(list((ROOT / "config/polkit").iterdir()),
                         [ROOT / "config/polkit/org.swayshell.udev-uaccess.policy"])

    def test_the_target_paths_of_the_installer_match_the_policy_and_the_user_side(self):
        self.assertEqual(setup.HELPER_TARGET, udev_uaccess.HELPER)
        self.assertEqual(setup.POLICY_TARGET,
                         "/usr/share/polkit-1/actions/" + self.action.get("id") + ".policy")


class SetupTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(using_language("en"))
        self.helper = (ROOT / "scripts/udev_uaccess_helper.py").read_bytes()
        self.policy = (ROOT / "config/polkit/org.swayshell.udev-uaccess.policy").read_bytes()

    def program(self):
        """The program that runs as root, without its last line, so that the tests call its functions."""
        source = setup.ROOT_PROGRAM.rsplit("sys.exit(main(", 1)[0]
        space = {"__name__": "root_program"}
        exec(compile(source, "root_program", "exec"), space)  # noqa: S102 - the repository's own literal
        space.update(HELPER=str(self.root / "libexec/swayshell/udev-uaccess"),
                     POLICY=str(self.root / "actions/org.swayshell.udev-uaccess.policy"),
                     RULES=str(self.root / "rules.d"), run=lambda argv: self.ran.append(list(argv)),
                     SYSFS_USB=str(self.root / "no-sysfs"), SYSFS_DEVICES=str(self.root / "no-devices") + os.sep,
                     uses_selinux=lambda: True)
        self.ran = []
        (self.root / "actions").mkdir(exist_ok=True)
        (self.root / "rules.d").mkdir(exist_ok=True)
        return space

    def payload(self, helper_bytes=None, policy_bytes=None):
        helper_bytes = self.helper if helper_bytes is None else helper_bytes
        policy_bytes = self.policy if policy_bytes is None else policy_bytes
        return b"%d %d\n" % (len(helper_bytes), len(policy_bytes)) + helper_bytes + policy_bytes

    def run_install(self, space, payload, helper_digest=None, policy_digest=None):
        stdin = SimpleNamespace(buffer=io.BytesIO(payload))
        with patch("sys.stdin", stdin), patch("os.fchown"):
            space["install"](helper_digest or hashlib.sha256(self.helper).hexdigest(),
                             policy_digest or hashlib.sha256(self.policy).hexdigest())

    def test_the_root_program_publishes_exactly_the_bytes_it_received_on_standard_input(self):
        space = self.program()
        self.run_install(space, self.payload())
        installed = Path(space["HELPER"])
        self.assertEqual(installed.read_bytes(), self.helper)
        self.assertEqual(installed.stat().st_mode & 0o7777, 0o755)
        self.assertEqual(Path(space["POLICY"]).read_bytes(), self.policy)
        self.assertEqual(Path(space["POLICY"]).stat().st_mode & 0o7777, 0o644)
        self.assertEqual([item[0] for item in self.ran], ["/usr/sbin/restorecon"] * 2)

    def test_the_action_is_published_before_the_helper_and_a_helper_that_fails_then_is_removed(self):
        space = self.program()

        def run(argv):
            self.ran.append(argv[-1])
            if argv[-1] == space["HELPER"]:
                raise OSError("restorecon failed")

        space["run"] = run
        with self.assertRaises(OSError):
            self.run_install(space, self.payload())
        self.assertEqual(self.ran, [space["POLICY"], space["HELPER"]])
        self.assertFalse(os.path.exists(space["HELPER"]))
        self.assertTrue(os.path.exists(space["POLICY"]))

    def test_without_selinux_the_files_are_installed_and_restorecon_is_not_run(self):
        space = self.program()
        space["uses_selinux"] = lambda: False
        self.run_install(space, self.payload())
        self.assertEqual(self.ran, [])
        self.assertTrue(os.path.exists(space["HELPER"]))
        self.assertTrue(os.path.exists(space["POLICY"]))

    def test_restorecon_needs_selinux_and_the_program_on_both_sides(self):
        present, absent = str(self.root), str(self.root / "absent")
        space = {"__name__": "root_program"}
        source = setup.ROOT_PROGRAM.rsplit("sys.exit(main(", 1)[0]
        exec(compile(source, "root_program", "exec"), space)  # noqa: S102 - the repository's own literal
        for enforce, program, expected in ((present, present, True), (absent, present, False),
                                           (present, absent, False)):
            with self.subTest(enforce=enforce, program=program):
                space.update(SELINUX_ENFORCE=enforce, RESTORECON=program)
                self.assertIs(space["uses_selinux"](), expected)
                with patch.object(helper, "SELINUX_ENFORCE", enforce), patch.object(helper, "RESTORECON", program):
                    self.assertIs(REAL_USES_SELINUX(), expected)

    def run_setup_call(self, first, calls, *, terminal=False):
        """`setup` where `first()` is what the call of pkexec does; the argv of every call goes to `calls`."""
        def fake_run(argv, **kwargs):
            calls.append(argv)
            return first() if len(calls) == 1 else answer(0)

        with patch.object(setup.subprocess, "run", fake_run), patch.object(setup, "is_current", return_value=False), \
                patch.object(setup, "has_terminal", return_value=terminal), redirect_stderr(io.StringIO()):
            return setup.setup("thermalright-lcd")

    def keep_end_signals(self):
        """`stop_unit` ignores them for the rest of the program: not for the rest of the tests."""
        for number in setup.END_SIGNALS:
            self.addCleanup(signal.signal, number, signal.getsignal(number))

    @staticmethod
    def failing(error):
        def first():
            raise error
        return first

    def test_a_setup_that_times_out_or_is_interrupted_stops_its_unit(self):
        self.keep_end_signals()
        cases = (("timeout", self.failing(subprocess.TimeoutExpired("x", 1)), udev_uaccess.HELPER_INCOMPLETE),
                 ("start", self.failing(PermissionError("exec")), 1),
                 ("dead client", lambda: answer(-9), udev_uaccess.HELPER_INCOMPLETE),
                 ("ctrl-c", self.failing(KeyboardInterrupt()), None))
        for name, first, expected in cases:
            calls = []
            with self.subTest(name):
                if expected is None:
                    with self.assertRaises(KeyboardInterrupt):
                        self.run_setup_call(first, calls)
                else:
                    self.assertEqual(self.run_setup_call(first, calls), expected)
                self.assertEqual(calls[0][0], "/usr/bin/systemd-run")
                self.assertEqual(calls[1:], [privileged_unit.stop_argv(calls[0])])
                self.assertTrue(calls[1])

    def test_sigterm_and_sighup_stop_the_unit_and_the_handlers_come_back(self):
        self.keep_end_signals()
        for number in (signal.SIGTERM, signal.SIGHUP):
            signal.signal(number, signal.SIG_DFL)

            def send(number=number):
                # Never with the default action: it would end the tests.
                self.assertIs(signal.getsignal(number), setup.raise_ended)
                signal.raise_signal(number)
                self.fail("the signal was not turned into an exception")

            calls = []
            with self.subTest(number.name):
                self.assertEqual(self.run_setup_call(send, calls), udev_uaccess.HELPER_INCOMPLETE)
                self.assertEqual(calls[1:], [privileged_unit.stop_argv(calls[0])])
                self.assertIs(signal.getsignal(number), signal.SIG_DFL)

    def test_a_signal_that_was_ignored_stays_ignored(self):
        self.keep_end_signals()
        signal.signal(signal.SIGTERM, signal.SIG_DFL)
        signal.signal(signal.SIGHUP, signal.SIG_IGN)
        with setup.end_signals_raise():
            self.assertIs(signal.getsignal(signal.SIGHUP), signal.SIG_IGN)
            self.assertIs(signal.getsignal(signal.SIGTERM), setup.raise_ended)
        self.assertIs(signal.getsignal(signal.SIGHUP), signal.SIG_IGN)
        self.assertIs(signal.getsignal(signal.SIGTERM), signal.SIG_DFL)

    def test_from_a_terminal_pkexec_is_a_direct_child_and_no_unit_is_stopped(self):
        def refused_kill():
            try:
                raise subprocess.TimeoutExpired("x", 1)
            except subprocess.TimeoutExpired:
                raise PermissionError("kill") from None  # `__context__` stays set, as subprocess.run leaves it

        cases = ((lambda: answer(0), 0),
                 (self.failing(subprocess.TimeoutExpired("x", 1)), udev_uaccess.HELPER_INCOMPLETE),
                 (refused_kill, udev_uaccess.HELPER_INCOMPLETE))
        for first, expected in cases:
            calls = []
            with self.subTest(expected=expected):
                self.assertEqual(self.run_setup_call(first, calls, terminal=True), expected)
                self.assertEqual([argv[0] for argv in calls], ["/usr/bin/pkexec"])

    def test_the_terminal_is_the_controlling_one(self):
        with patch.object(setup.os, "open", side_effect=OSError(errno.ENXIO, "no tty")):
            self.assertFalse(setup.has_terminal())
        with patch.object(setup.os, "open", return_value=99) as opened, patch.object(setup.os, "close") as closed:
            self.assertTrue(setup.has_terminal())
        self.assertEqual(opened.call_args.args[0], "/dev/tty")
        closed.assert_called_once_with(99)

    def test_an_update_that_fails_before_the_rename_keeps_the_previous_helper(self):
        space = self.program()
        self.run_install(space, self.payload())
        installed = Path(space["HELPER"])
        installed.write_bytes(b"the previous helper\n")
        with patch("os.rename", side_effect=self.disk_full_for(installed, os.rename)), self.assertRaises(OSError):
            self.run_install(space, self.payload())
        self.assertEqual(installed.read_bytes(), b"the previous helper\n")
        self.assertEqual([path.name for path in installed.parent.iterdir()], [installed.name])

    @staticmethod
    def disk_full_for(target, rename):
        def fake_rename(source, destination):
            if str(destination) == str(target):
                raise OSError(errno.ENOSPC, "disk full")
            rename(source, destination)
        return fake_rename

    def test_a_sudo_that_times_out_is_a_failure_and_not_a_traceback(self):
        for raised in (subprocess.TimeoutExpired("x", 1), PermissionError("kill")):
            with self.subTest(raised=type(raised).__name__), \
                    patch.object(setup.subprocess, "run", side_effect=raised), \
                    redirect_stderr(io.StringIO()), redirect_stdout(io.StringIO()):
                self.assertEqual(setup.install(yes=True), 1)

    def test_a_digest_a_size_or_a_content_that_does_not_match_installs_nothing(self):
        space = self.program()
        for payload, helper_digest in (
                (self.payload(), "0" * 64),
                (self.payload(self.helper + b"# changed\n"), None),
                (self.payload()[:-1], None),
                (b"x y\n", None),
                (b"10\n", None),
                (self.payload(b"#!/bin/sh\n", self.policy), hashlib.sha256(b"#!/bin/sh\n").hexdigest())):
            with self.subTest(payload=payload[:20]), self.assertRaises(ValueError):
                self.run_install(space, payload, helper_digest)
        self.assertFalse(Path(space["HELPER"]).exists())
        self.assertFalse(Path(space["POLICY"]).exists())

    def test_the_root_program_reads_only_standard_input_and_the_fixed_targets(self):
        # Criterion 2: no path coming from the user reaches `open`: the program has no `open(` at all, and
        # the only input is the standard input and the arguments (two digests checked as such).
        source = setup.ROOT_PROGRAM
        # The only `open(` reads an attribute of sysfs (a fixed directory and a name that the kernel listed).
        self.assertEqual(re.findall(r"(?<![\w.])open\(", source), ["open("])
        self.assertIn('with open(os.path.join(directory, name), "rb") as handle:', source)
        self.assertIn("sys.stdin.buffer", source)
        self.assertNotIn("expanduser", source)
        self.assertNotIn("environ", source)
        self.assertEqual(len(re.findall(r"sys\.argv", source)), 1)
        for line in source.splitlines():
            if "os.listdir" in line or "glob.glob" in line:
                self.assertTrue("RULES" in line or "SYSFS_USB" in line, line)
        self.assertIn('SYSFS_USB = "/sys/bus/usb/devices"', source)
        self.assertIn('SYSFS_DEVICES = "/sys/devices/"', source)

    def test_removing_deletes_only_what_was_generated_and_triggers_change_on_each_device_tree(self):
        space = self.program()
        usb = FakeUsb(self.root)
        first = usb.add("1-1", vendor="1a86", product="5722")
        second = usb.add("1-2", vendor="0403", product="6001")
        usb.add("1-3", vendor="1a86", product="9999")
        space.update(SYSFS_USB=str(usb.sysfs), SYSFS_DEVICES=usb.prefix)
        self.run_install(space, self.payload())
        rules = Path(space["RULES"])
        for name in ("70-swayshell-1a86-5722.rules", "70-swayshell-tty-0403-6001.rules",
                     "70-swayshell-evil.rules", "70-other.rules", "70-swayshell-1a86-5722.rules.bak"):
            (rules / name).write_text("x\n")
        self.ran.clear()
        space["remove"]()
        self.assertEqual(sorted(path.name for path in rules.iterdir()),
                         ["70-other.rules", "70-swayshell-1a86-5722.rules.bak", "70-swayshell-evil.rules"])
        self.assertFalse(Path(space["HELPER"]).exists())
        self.assertFalse(Path(space["POLICY"]).exists())
        self.assertIn(["/usr/bin/udevadm", "control", "--reload"], self.ran)
        triggers = [item for item in self.ran if item[1] == "trigger"]
        self.assertEqual(triggers, [["/usr/bin/udevadm", "trigger", "--action=change", "--parent-match=" + path]
                                    for path in (second, first)])
        for item in self.ran:
            self.assertFalse(any(part.startswith(("--attr-match", "--action=add")) for part in item), item)

    def installed_for_removal(self):
        """The root program with its helper installed, one generated rule and its device connected."""
        space = self.program()
        usb = FakeUsb(self.root)
        usb.add("1-1", vendor="1a86", product="5722")
        space.update(SYSFS_USB=str(usb.sysfs), SYSFS_DEVICES=usb.prefix)
        self.run_install(space, self.payload())
        rule = Path(space["RULES"]) / "70-swayshell-1a86-5722.rules"
        rule.write_text("x\n")
        self.ran.clear()
        return space, usb, rule

    def remove_as_root(self, space):
        with patch("os.geteuid", return_value=0), patch("os.umask"), redirect_stderr(io.StringIO()):
            return space["main"](["remove"])

    def test_the_root_removal_fails_and_deletes_nothing_when_the_rules_cannot_be_listed(self):
        space, _usb, rule = self.installed_for_removal()
        with patch("os.listdir", failing_on(os.listdir, space["RULES"], errno.EACCES)):
            self.assertEqual(self.remove_as_root(space), 1)
        self.assertTrue(rule.exists())
        self.assertTrue(Path(space["HELPER"]).exists())
        self.assertEqual(self.ran, [])

    def test_the_root_removal_is_a_failure_when_a_device_cannot_be_looked_up(self):
        for name, target in (("listing", ()), ("identifier", ("1-1", "idVendor"))):
            with self.subTest(name=name):
                self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
                space, usb, rule = self.installed_for_removal()
                path = os.path.join(str(usb.sysfs), *target) if target else str(usb.sysfs)
                what, real = ("builtins.open", open) if target else ("os.listdir", os.listdir)
                with patch(what, failing_on(real, path)):
                    self.assertEqual(self.remove_as_root(space), 1)
                # The rule is gone and udev read that; only the devices were not told.
                self.assertFalse(rule.exists())
                self.assertEqual(self.ran, [["/usr/bin/udevadm", "control", "--reload"]])

    def test_an_unfinished_root_removal_is_found_and_repeating_it_tells_the_devices(self):
        space, _usb, rule = self.installed_for_removal()
        working = space["run"]

        def failing(argv):
            working(argv)
            raise OSError(argv[0] + " failed")

        space["run"] = failing
        self.assertEqual(self.remove_as_root(space), 1)
        absent = str(self.root / "no-helper")
        with patch.object(setup, "HELPER_TARGET", absent), patch.object(setup, "POLICY_TARGET", absent):
            self.assertEqual(setup.installed_paths(str(rule.parent)), [str(rule) + ".removing"])
        space["run"] = working
        self.ran.clear()
        self.assertEqual(self.remove_as_root(space), 0)
        self.assertEqual([item[1] for item in self.ran], ["control", "trigger"])
        self.assertEqual(list(rule.parent.iterdir()), [])

    def test_a_signal_does_not_cut_the_root_removal_between_the_rules_and_the_devices(self):
        space, _usb, rule = self.installed_for_removal()
        working = space["run"]

        def interrupted(argv):
            signal.raise_signal(signal.SIGINT)
            signal.raise_signal(signal.SIGHUP)
            working(argv)

        space["run"] = interrupted
        previous = signal.getsignal(signal.SIGINT)
        self.assertEqual(self.remove_as_root(space), 0)
        self.assertEqual([item[1] for item in self.ran], ["control", "trigger"])
        self.assertEqual(list(rule.parent.iterdir()), [])
        self.assertIs(signal.getsignal(signal.SIGINT), previous)

    def test_ctrl_c_while_removing_waits_for_root_and_then_ends_the_command(self):
        finished = []

        def fake_run(argv, **kwargs):
            signal.raise_signal(signal.SIGINT)
            finished.append(argv)
            return answer(0)

        with patch.object(setup, "installed_paths", return_value=["/x"]), \
                patch.object(setup.subprocess, "run", fake_run), redirect_stdout(io.StringIO()), \
                self.assertRaises(KeyboardInterrupt):
            setup.remove(yes=True)
        self.assertEqual(len(finished), 1)

    def test_what_is_installed_is_never_reported_as_nothing_when_it_cannot_be_looked_up(self):
        rules = self.root / "rules.d"
        rules.mkdir()
        absent = str(self.root / "no-helper")
        with patch.object(setup, "HELPER_TARGET", absent), patch.object(setup, "POLICY_TARGET", absent):
            self.assertEqual(setup.installed_paths(str(self.root / "no-rules")), [])
            for what, real, target in (("os.listdir", os.listdir, str(rules)), ("os.lstat", os.lstat, absent)):
                with self.subTest(what=what), patch(what, failing_on(real, target, errno.EACCES)), \
                        self.assertRaises(OSError):
                    setup.installed_paths(str(rules))
        for check in (True, False):
            with self.subTest(check=check), \
                    patch.object(setup, "installed_paths", side_effect=PermissionError("rules.d")), \
                    patch.object(setup.subprocess, "run", side_effect=AssertionError("sudo")), \
                    redirect_stderr(io.StringIO()) as stderr:
                self.assertEqual(setup.remove(yes=True, check=check), 1)
                self.assertTrue(stderr.getvalue().strip())

    def test_the_root_program_refuses_to_run_without_root_and_any_other_arguments(self):
        source = setup.ROOT_PROGRAM.rsplit("sys.exit(main(", 1)[0]
        space = {"__name__": "root_program"}
        exec(compile(source, "root_program", "exec"), space)  # noqa: S102 - the repository's own literal
        with patch("os.geteuid", return_value=1000):
            self.assertEqual(space["main"](["remove"]), 1)
        with patch("os.geteuid", return_value=0), patch("os.umask"):
            for arguments in ([], ["install"], ["install", "x", "y"], ["remove", "--x"], ["shell"]):
                with self.subTest(arguments=arguments):
                    self.assertEqual(space["main"](arguments), 2)

    def test_the_installer_sends_the_files_it_read_once_to_sudo_with_the_system_interpreter(self):
        calls = []

        def fake_run(argv, **kwargs):
            calls.append((argv, kwargs))
            return answer(0)

        with patch.object(setup.subprocess, "run", fake_run), redirect_stdout(io.StringIO()) as shown:
            self.assertEqual(setup.install(yes=True), 0)
        argv, kwargs = calls[0]
        helper_digest = hashlib.sha256(self.helper).hexdigest()
        policy_digest = hashlib.sha256(self.policy).hexdigest()
        self.assertEqual(argv[:6], ["/usr/bin/sudo", "--", "/usr/bin/python3", "-I", "-c", setup.ROOT_PROGRAM])
        self.assertEqual(argv[6:], ["install", helper_digest, policy_digest])
        self.assertEqual(kwargs["input"], self.payload())
        # What is shown before asking carries both digests.
        self.assertIn(helper_digest, shown.getvalue())
        self.assertIn(policy_digest, shown.getvalue())
        # No path of the repository travels to root.
        self.assertFalse([item for item in argv if str(ROOT) in item])

    def test_without_yes_a_refusal_changes_nothing_and_a_failure_is_reported(self):
        with patch.object(setup.subprocess, "run", side_effect=AssertionError("sudo")), \
                patch.object(setup, "confirm", return_value=False), redirect_stdout(io.StringIO()):
            self.assertEqual(setup.install(yes=False), 1)
        with patch.object(setup.subprocess, "run", return_value=answer(1)), \
                redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            self.assertEqual(setup.install(yes=True), 1)

    def test_remove_check_tells_whether_something_of_the_step_is_on_the_system(self):
        rules = self.root / "rules.d"
        rules.mkdir()
        with patch.object(setup, "HELPER_TARGET", str(self.root / "no-helper")), \
                patch.object(setup, "POLICY_TARGET", str(self.root / "no-policy")):
            self.assertEqual(setup.installed_paths(str(rules)), [])
            (rules / "70-swayshell-1a86-5722.rules").write_text("x\n")
            (rules / "70-swayshell-evil.rules").write_text("x\n")
            (rules / "70-swayshell-1a86-5722.rules.bak").write_text("x\n")
            self.assertEqual(setup.installed_paths(str(rules)), [str(rules / "70-swayshell-1a86-5722.rules")])
        with patch.object(setup, "installed_paths", return_value=[]):
            self.assertEqual(setup.remove(check=True), setup.NOTHING_TO_REMOVE)
            self.assertEqual(setup.remove(yes=True), 0)
        with patch.object(setup, "installed_paths", return_value=["/x"]), \
                patch.object(setup.subprocess, "run", side_effect=AssertionError("sudo")):
            self.assertEqual(setup.remove(check=True), 0)

    def test_the_options_of_the_installer_script_are_checked(self):
        with redirect_stderr(io.StringIO()):
            for arguments in ([], ["install", "--check"], ["remove", "--x"], ["other"], ["install", "--yes", "x"]):
                with self.subTest(arguments=arguments):
                    self.assertEqual(setup.main(arguments), 2)


class CommandLineTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.home = self.root / "home"
        self.modules = self.home / ".config/swayshell/modules"
        (self.modules / "driver").mkdir(parents=True)
        (self.modules / "driver" / udev_uaccess.SCRIPT_NAME).write_text(VENDOR_SCRIPT, encoding="utf-8")
        (self.modules / "driver" / "70-vendor.rules").write_text(VENDOR_RULE, encoding="utf-8")
        self.env = {"HOME": str(self.home)}
        self.enterContext(patch("os.geteuid", return_value=1000))
        self.enterContext(patch.object(udev_uaccess, "installed_rule", return_value=False))

    def run_cli(self, *args):
        output = io.StringIO()
        with patch.dict(os.environ, self.env, clear=True), \
                patch.dict(GLOBALS, revision=lambda *_: None, service_active=lambda: False), \
                patch("sys.argv", ["swayshellctl", *args]), redirect_stdout(output):
            code = CLI["main"]()
        return code, output.getvalue()

    def test_udev_plan_prints_one_json_object_with_the_generated_rule(self):
        usb = FakeUsb(self.root)
        usb.add("1-1", classes=("08",))
        real = udev_uaccess.connected_devices
        with patch.object(udev_uaccess, "connected_devices",
                          side_effect=lambda vendor, product, *_: real(vendor, product, str(usb.sysfs))):
            code, text = self.run_cli("module", "udev-plan", "driver")
        self.assertEqual(code, 0)
        plan = json.loads(text)
        self.assertEqual(plan["rejected"], [])
        device = plan["devices"][0]
        self.assertEqual(device["rule"], helper.rule_text("usb", "1a86", "5722"))
        self.assertEqual(device["sha256"], helper.rule_digest("usb", "1a86", "5722"))
        # The identity read from sysfs and the refusal of mass storage travel in the plan.
        self.assertTrue(device["connected"])
        self.assertIn("Acme", device["identity"])
        self.assertTrue(device["blocked"].strip())
        self.assertNotEqual(device["blocked"], "udev.storage")

    def test_udev_plan_refuses_unknown_modules_bad_ids_links_and_root(self):
        with self.assertRaises(ConfigError):
            self.run_cli("module", "udev-plan", "missing")
        with self.assertRaises(ConfigError):
            self.run_cli("module", "udev-plan", "../driver")
        (self.modules / "linked").symlink_to(self.modules / "driver")
        with self.assertRaises(ConfigError):
            self.run_cli("module", "udev-plan", "linked")
        with patch("os.geteuid", return_value=0), self.assertRaises(ConfigError):
            self.run_cli("module", "udev-plan", "driver")

    def test_udev_apply_forwards_only_validated_values_and_prints_the_translated_result(self):
        digest = helper.rule_digest("usb", "1a86", "5722")
        with patch.object(udev_uaccess, "change", return_value="") as change:
            code, text = self.run_cli("module", "udev-apply", "--subsystem=usb", "--vendor=1a86",
                                      "--product=5722", "--sha256=" + digest)
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(text), {"error": "", "message": ""})
        change.assert_called_once_with(False, "usb", "1a86", "5722", digest)
        with patch.object(udev_uaccess, "change", return_value="udev.cancelled") as change:
            code, text = self.run_cli("module", "udev-apply", "--remove", "--subsystem=tty", "--vendor=0403",
                                      "--product=6001")
        self.assertEqual(code, 1)
        answer_text = json.loads(text)
        self.assertEqual(answer_text["error"], "udev.cancelled")
        self.assertTrue(answer_text["message"].strip())
        self.assertNotEqual(answer_text["message"], "udev.cancelled")
        change.assert_called_once_with(True, "tty", "0403", "6001", "")

    def test_udev_apply_rejects_values_that_are_not_what_the_helper_takes(self):
        for arguments in (("--subsystem=net", "--vendor=1a86", "--product=5722"),
                          ("--subsystem=usb", "--vendor=1A86", "--product=5722"),
                          ("--subsystem=usb", "--vendor=1a86", "--product=57221"),
                          ("--subsystem=usb", "--vendor=1a86", "--product=5722", "--sha256=xyz"),
                          ("--subsystem=usb", "--vendor=1a86")):
            with self.subTest(arguments=arguments), patch.object(udev_uaccess, "change") as change, \
                    redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                self.run_cli("module", "udev-apply", *arguments)
            change.assert_not_called()

    def test_udev_apply_is_refused_as_root(self):
        arguments = SimpleNamespace(remove=False, subsystem="usb", vendor="1a86", product="5722", sha256="0" * 64)
        with patch("os.geteuid", return_value=0), patch.object(udev_uaccess, "change") as change, \
                self.assertRaises(ConfigError):
            GLOBALS["module_udev_apply"](arguments)
        change.assert_not_called()


def failing_on(real, target, code=errno.EIO):
    """`real`, except for the path `target`, where it raises the `OSError` of `code`."""
    def call(path=".", *args, **kwargs):
        if str(path) == str(target):
            raise OSError(code, os.strerror(code), str(path))
        return real(path, *args, **kwargs)
    return call


class UnreadableSysfsTests(unittest.TestCase):
    """What cannot be read is never taken as "there is nothing": it fails closed."""

    def setUp(self):
        self.enterContext(using_language("en"))
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.directory = self.root / "rules.d"
        self.directory.mkdir()
        self.usb = FakeUsb(self.root)
        self.device = self.usb.add("1-1")
        self.sysfs = str(self.usb.sysfs)
        self.identifier = os.path.join(self.sysfs, "1-1", "idVendor")
        self.rule = self.directory / "70-swayshell-1a86-5722.rules"
        self.commands = []

    def runner(self, argv, **_kwargs):
        self.commands.append(list(argv))
        return answer(0)

    def execute(self, remove=False):
        request = {"remove": remove, "subsystem": "usb", "vendor": "1a86", "product": "5722",
                   "sha256": "" if remove else helper.rule_digest("usb", "1a86", "5722")}
        return helper.execute(request, directory=str(self.directory), runner=self.runner, sysfs=self.sysfs,
                              prefix=self.usb.prefix)

    def listing_fails_after(self, successes):
        """The listing of the USB devices of sysfs works `successes` times and then fails."""
        real = os.listdir
        calls = []

        def listdir(path="."):
            if str(path) == self.sysfs:
                calls.append(path)
                if len(calls) > successes:
                    raise OSError(errno.EIO, os.strerror(errno.EIO), self.sysfs)
            return real(path)
        return patch("os.listdir", listdir)

    def test_a_listing_that_fails_after_the_check_undoes_the_rule_and_is_uncertain(self):
        for previous in ("old\n", None):
            with self.subTest(previous=previous):
                self.commands.clear()
                if previous is not None:
                    self.rule.write_text(previous, encoding="ascii")
                with self.listing_fails_after(1), self.assertRaises(helper.Incomplete):
                    self.execute()
                if previous is None:
                    self.assertFalse(self.rule.exists())
                else:
                    self.assertEqual(self.rule.read_text(encoding="ascii"), previous)
                    self.rule.unlink()
                self.assertFalse(any("trigger" in argv for argv in self.commands))
                self.assertEqual(self.commands[-1], ["/usr/bin/udevadm", "control", "--reload"])

    def test_a_removal_that_cannot_list_the_devices_is_uncertain(self):
        self.rule.write_text("old\n", encoding="ascii")
        with self.listing_fails_after(0), self.assertRaises(helper.Incomplete):
            self.execute(remove=True)
        self.assertFalse(self.rule.exists())
        self.assertEqual(self.commands, [["/usr/bin/udevadm", "control", "--reload"]])

    def test_an_installation_that_cannot_list_the_devices_is_a_failure_that_changes_nothing(self):
        with self.listing_fails_after(0), self.assertRaises(OSError):
            self.execute()
        self.assertEqual(list(self.directory.iterdir()), [])
        self.assertEqual(self.commands, [])

    def test_identifiers_that_cannot_be_read_are_an_error_in_both_copies(self):
        for code in (errno.EIO, errno.EACCES):
            for function in (helper.usb_devices, udev_uaccess.connected_devices):
                with self.subTest(code=code, function=function.__name__), \
                        patch("builtins.open", failing_on(open, self.identifier, code)), \
                        self.assertRaises(OSError):
                    function("1a86", "5722", self.sysfs)

    def test_only_a_device_that_is_gone_is_left_out(self):
        second = self.usb.add("1-2")
        for code in (errno.ENOENT, errno.ENODEV):
            with self.subTest(code=code), patch("builtins.open", failing_on(open, self.identifier, code)):
                self.assertEqual([item["path"] for item in helper.usb_devices("1a86", "5722", self.sysfs)],
                                 [second])
                self.assertEqual(len(udev_uaccess.connected_devices("1a86", "5722", self.sysfs)), 1)

    def test_a_path_that_cannot_be_resolved_is_an_error_unless_the_device_is_gone(self):
        link = os.path.join(self.sysfs, "1-1")
        real = os.path.realpath
        with patch("os.path.realpath", failing_on(real, link, errno.EACCES)), self.assertRaises(OSError):
            helper.usb_devices("1a86", "5722", self.sysfs)
        with patch("os.path.realpath", failing_on(real, link, errno.ENOENT)):
            self.assertEqual(helper.usb_devices("1a86", "5722", self.sysfs), [])

    def test_a_target_that_cannot_be_looked_up_is_an_error(self):
        with patch("os.stat", failing_on(os.stat, self.device, errno.EACCES)), \
                patch.object(helper, "usb_devices", return_value=[{"path": self.device, "storage": False}]), \
                self.assertRaises(OSError):
            helper.trigger_targets("1a86", "5722", self.sysfs, self.usb.prefix)

    def test_the_client_starts_no_installation_when_sysfs_cannot_be_read(self):
        def runner(*_args, **_kwargs):
            raise AssertionError("started")

        digest = udev_uaccess.rule_digest("usb", "1a86", "5722")
        with self.listing_fails_after(0), redirect_stderr(io.StringIO()):
            self.assertEqual(udev_uaccess.change(False, "usb", "1a86", "5722", digest, runner=runner,
                                                 sysfs=self.sysfs), "udev.failed")
        # A removal does not depend on sysfs.
        with self.listing_fails_after(0):
            self.assertEqual(udev_uaccess.change(True, "usb", "1a86", "5722", sysfs=self.sysfs,
                                                 runner=lambda *a, **k: answer(0)), "")


class UnreadablePlanTests(Folder):
    """The reading that the window shows never presents what it could not read as absent."""

    def setUp(self):
        super().setUp()
        self.usb.add()
        self.write()

    def test_a_sysfs_that_cannot_be_read_blocks_the_installation_and_says_so(self):
        with patch("os.listdir", failing_on(os.listdir, self.usb.sysfs)), redirect_stderr(io.StringIO()):
            device = self.plan()["devices"][0]
        self.assertFalse(device["connected"])
        self.assertEqual(device["identity"], udev_uaccess.t("udev.identity_unreadable"))
        self.assertEqual(device["blocked"], udev_uaccess.t("udev.sysfs_unreadable"))
        self.assertIs(device["installed"], False)

    def test_a_rule_that_cannot_be_read_has_an_unknown_state(self):
        device = self.plan()["devices"][0]
        path = self.rules_directory / device["name"]
        with patch("os.open", failing_on(os.open, path, errno.EACCES)):
            self.assertIsNone(self.plan()["devices"][0]["installed"])
        path.mkdir()
        self.assertIsNone(self.plan()["devices"][0]["installed"])
        path.rmdir()
        path.symlink_to(self.root / "elsewhere")
        self.assertIsNone(self.plan()["devices"][0]["installed"])

    def test_a_driver_folder_that_cannot_be_opened_is_rejected_and_an_absent_one_has_no_step(self):
        with patch("os.open", failing_on(os.open, self.module, errno.EACCES)):
            result = self.plan()
        self.assertTrue(result["available"])
        self.assertEqual(result["rejected"], [udev_uaccess.t("udev.unreadable", file="driver")])
        self.assertEqual(result["devices"], [])
        absent = udev_uaccess.plan(self.root / "nothing", rules_directory=str(self.rules_directory),
                                   sysfs=str(self.usb.sysfs))
        self.assertFalse(absent["available"])
        self.assertEqual(absent["rejected"], [])


class WindowAndInstallerTests(unittest.TestCase):
    def setUp(self):
        window = (ROOT / "shell/core/ModuleManagerWindow.qml").read_text(encoding="utf-8")
        self.code = re.sub(r"//[^\n]*", "", window)

    def test_the_window_elevates_only_through_swayshellctl_with_validated_values_after_a_confirmation(self):
        code = self.code
        self.assertEqual(len(re.findall(r'"module", "udev-apply"', code)), 1)
        self.assertEqual(len(re.findall(r"elevator\.running = true", code)), 1)
        for expression in ('/^(usb|hidraw|tty)$/', '/^[0-9a-f]{4}$/', '/^[0-9a-f]{64}$/'):
            self.assertIn(expression, code)
        self.assertIn('"--sha256=" + device.sha256', code)
        # It starts from the confirmation of what was shown, never from the button that asks.
        self.assertIn('window.elevate(window.confirming === "unpermit")', code)
        self.assertIn('confirming = removing ? "unpermit" : "permit"', code)
        # Only the elevating call drops NoNewPrivileges (pkexec is setuid); every other call keeps it.
        self.assertIn("unitCommand(args, true)", code)
        self.assertIn("unitCommand(args, false)", code)
        self.assertEqual(len(re.findall(r"elevatedCommand\(", code)), 2)
        self.assertEqual(code.count('"-p", "NoNewPrivileges=yes"'), 1)
        # After any answer the state is read again; the plan is read only when asked.
        self.assertIn("readPermissions();", code)
        self.assertNotIn("Component.onCompleted", code)

    def test_the_review_shows_the_generated_rule_and_its_hash_as_plain_text(self):
        self.assertIn("window.plain(deviceBlock.modelData.sha256", self.code)
        # `plain` strips line breaks: each line of the rule is made plain on its own.
        self.assertRegex(self.code, r'String\(deviceBlock\.modelData\.rule \?\? ""\)\.trim\(\)\.split\("\\n"\)\s*'
                                    r'\.map\(line => window\.plain\(line, 400\)\)\.join\("\\n"\)')
        self.assertIn("window.plain(modelData, 400)", self.code)
        self.assertIn('window.current?.kind === "driver"', self.code)

    def test_the_review_shows_the_identity_read_from_sysfs_and_blocks_what_is_refused(self):
        for field in ("deviceBlock.modelData.identity", "deviceBlock.modelData.blocked"):
            self.assertIn(f"window.plain({field}", self.code)
        self.assertIn('"modules_manager.permission_identity"', self.code)
        # Permitting needs the device connected and not blocked; removing only needs a rule that may be there.
        self.assertRegex(self.code, r"installed !== false\s*\|\|\s*\(deviceBlock\.modelData\.connected === true\s*"
                                    r"&&\s*window\.plain\(deviceBlock\.modelData\.blocked, 400\) === \"\"\)")
        # A state that could not be read (null) is neither shown as absent nor offered for installing.
        self.assertIn('"modules_manager.permission_state_unknown"', self.code)
        self.assertIn("window.askPermission(deviceBlock.index, deviceBlock.modelData.installed !== false)", self.code)
        # No claim that the hash binds what root runs.
        for language in ("es", "en"):
            catalog = json.loads((ROOT / f"i18n/{language}.json").read_text(encoding="utf-8"))
            for key in ("modules_manager.permission_intro", "modules_manager.confirm_permit",
                        "cli.module_udev_sha256_help"):
                self.assertNotRegex(catalog[key].lower(), r"(binds|vincula|garantiza|guarantees)", (language, key))

    def test_a_rule_with_another_text_has_its_own_state_in_the_window(self):
        # The state is its own one ("other"), not "absent" nor "unknown", and its text promises that removing the
        # file allows installing only when the rule can be installed (connected and not refused, as the button).
        self.assertRegex(self.code,
                         r'installed === "other"\s*\?\s*\(deviceBlock\.modelData\.connected === true\s*'
                         r'&&\s*window\.plain\(deviceBlock\.modelData\.blocked, 400\) === ""\s*'
                         r'\?\s*"modules_manager\.permission_other_text"\s*'
                         r':\s*"modules_manager\.permission_other_text_blocked"\)')

    def test_the_header_comment_counts_the_closed_list_among_the_limits_of_the_helper(self):
        window = (ROOT / "shell/core/ModuleManagerWindow.qml").read_text(encoding="utf-8")
        comments = " ".join(re.sub(r"\n\s*//", " ", window).split())
        self.assertIn("real limit is its closed list of devices, its fixed template and its strict arguments",
                      comments)

    def test_the_texts_do_not_say_that_the_rule_depends_only_on_the_vendor_and_the_product(self):
        for language, claim in (("es", "solo depende"), ("en", "depends only")):
            catalog = json.loads((ROOT / f"i18n/{language}.json").read_text(encoding="utf-8"))
            intro = catalog["modules_manager.permission_intro"]
            self.assertNotIn(claim, intro)
            self.assertIn("bDeviceClass", intro)
        changelog = " ".join((ROOT / "CHANGELOG.md").read_text(encoding="utf-8").split())
        self.assertNotIn("solo por `idVendor:idProduct`", changelog)
        self.assertIn("la regla depende del fabricante, del producto, de las clases de las interfaces", changelog)

    def test_the_refusal_of_a_hub_gives_its_real_reason(self):
        # The rule of a device never reaches what hangs from it: the reason is what access to a hub allows.
        for language, reason, false_reason in (
                ("es", "cortar la alimentación o reiniciar sus puertos", "la regla alcanzaría"),
                ("en", "ports can be powered off or reset", "the rule would also reach what")):
            catalog = json.loads((ROOT / f"i18n/{language}.json").read_text(encoding="utf-8"))
            self.assertIn(reason, catalog["udev.hub"])
            self.assertNotIn(false_reason, catalog["udev.hub"])

    def test_every_window_and_installer_key_exists_in_both_languages(self):
        keys = set(re.findall(r'"(modules_manager\.permission[a-z_]*|modules_manager\.permissions|'
                              r'modules_manager\.confirm_(?:permit|unpermit)|modules_manager\.waiting_authorization)"',
                              self.code))
        keys |= {"modules_manager.confirm_permit", "modules_manager.confirm_unpermit"}
        for language in ("es", "en"):
            catalog = json.loads((ROOT / f"i18n/{language}.json").read_text(encoding="utf-8"))
            self.assertFalse(keys - catalog.keys(), (language, sorted(keys - catalog.keys())))
            for key in catalog:
                if key.startswith(("udev.", "udev_helper.")):
                    self.assertTrue(catalog[key].strip(), key)

    def test_the_catalogs_have_the_same_udev_keys_and_placeholders(self):
        catalogs = {language: json.loads((ROOT / f"i18n/{language}.json").read_text(encoding="utf-8"))
                    for language in ("es", "en")}
        pick = lambda catalog: {key for key in catalog if key.startswith(("udev.", "udev_helper."))}  # noqa: E731
        self.assertEqual(pick(catalogs["es"]), pick(catalogs["en"]))
        for key in pick(catalogs["es"]):
            with self.subTest(key=key):
                self.assertEqual(set(re.findall(r"\{(\w+)\}", catalogs["es"][key])),
                                 set(re.findall(r"\{(\w+)\}", catalogs["en"][key])))

    def test_the_installer_installs_the_helper_only_when_asked_and_removes_it_on_uninstall(self):
        script = (ROOT / "scripts/install.sh").read_text(encoding="utf-8")
        self.assertIn("--driver-permissions) driver_permissions=true ;;", script)
        self.assertIn("driver_permissions=false", script)
        self.assertEqual(script.count('scripts/udev_helper_setup.py" install'), 1)
        self.assertEqual(script.count('scripts/udev_helper_setup.py" remove'), 2)
        install_call = script.index('scripts/udev_helper_setup.py" install')
        self.assertLess(script.rindex("if $driver_permissions; then", 0, install_call + 1),
                        install_call)
        self.assertIn("[--driver-permissions]", script)
        # A dry run that could not check says so; only "nothing of ours" (3) is silent.
        self.assertRegex(script, r"elif \(\( udev_status != 3 \)\); then\s+"
                                 r"message install\.dry_uninstall_udev_helper_unchecked")
        for language in ("es", "en"):
            catalog = json.loads((ROOT / f"i18n/{language}.json").read_text(encoding="utf-8"))
            self.assertIn("install.dry_uninstall_udev_helper_unchecked", catalog)
            usage = json.loads((ROOT / f"i18n/{language}.json").read_text(encoding="utf-8"))["install.usage"]
            self.assertIn("[--driver-permissions]", usage)


# Guion que corre la ayuda (`setup` o `execute`) en su propio grupo, con un hijo falso en lugar de DNF y
# udevadm. `argv`: ayuda, carpeta, hijo falso y modo.
SIGNAL_DRIVER = """
import importlib.util, subprocess, sys
source, root, child, mode = sys.argv[1:5]
spec = importlib.util.spec_from_file_location("helper", source)
helper = importlib.util.module_from_spec(spec)
spec.loader.exec_module(helper)
helper.uses_selinux = lambda: False
device = {"path": root, "storage": False, "hub": False, "keyboard": False, "wireless": False, "foreign_hid": False}
helper.usb_devices = lambda *args, **kwargs: [device]
helper.trigger_targets = lambda *args, **kwargs: [root]

def runner(argv, **kwargs):
    if argv[0] == helper.DNF:
        name = "download" if "--downloadonly" in argv else "install"
    else:
        name = argv[1]
    return subprocess.run([sys.executable, "-I", child, root, name], **kwargs)

try:
    if mode == "setup":
        status = helper.setup(["thermalright-lcd"], runner=runner, release={"ID": "fedora", "VERSION_ID": "43"},
                              machine="x86_64", gpg_directories=[root], directory=root + "/rules.d",
                              exists=lambda path: False)
    else:
        request = {"remove": False, "subsystem": "usb", "vendor": "0416", "product": "5302",
                   "sha256": helper.rule_digest("usb", "0416", "5302")}
        status = helper.execute(request, directory=root + "/rules.d", runner=runner)
except helper.Incomplete:
    status = helper.EXIT_INCOMPLETE
sys.exit(status)
"""


class HelperSignalTests(unittest.TestCase):
    """Ctrl+C, SIGTERM o cerrar el terminal con DNF o udev a medias."""

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (self.root / "rules.d").mkdir()
        (self.root / "RPM-GPG-KEY-fedora-43-x86_64").write_text("key\n")
        self.child = self.root / "child.py"
        self.child.write_text(FAKE_CHILD)

    def interrupt(self, mode, during, signum):
        for mark in [*self.root.glob("*.started"), *self.root.glob("*.done"), *(self.root / "rules.d").iterdir()]:
            mark.unlink()
        args = [sys.executable, "-c", SIGNAL_DRIVER, str(ROOT / "scripts/udev_uaccess_helper.py"),
                str(self.root), str(self.child), mode]
        return signal_group(args, self.root / (during + ".started"), signum)

    def test_the_package_transaction_ends_by_itself_and_the_outcome_is_uncertain(self):
        for signum in END_SIGNALS:
            with self.subTest(signal=signum.name):
                status, output = self.interrupt("setup", "install", signum)
                self.assertTrue((self.root / "install.done").exists(), output)
                self.assertEqual(status, helper.EXIT_INCOMPLETE, output)
                self.assertEqual(list((self.root / "rules.d").iterdir()), [])

    def test_the_package_transaction_survives_an_output_that_nobody_reads(self):
        done = self.root / "written"
        read, write = os.pipe()
        os.close(read)
        self.addCleanup(os.close, write)

        def runner(argv, **kwargs):
            if "--downloadonly" in argv:
                return SimpleNamespace(returncode=0)
            subprocess.run(["/bin/sh", "-c", 'echo progress; : > "$1"', "sh", str(done)], stdout=write,  # noqa: S603 - literal test script and temporary path
                           stderr=subprocess.DEVNULL, restore_signals=kwargs.get("restore_signals", True),
                           check=False, timeout=30)
            return SimpleNamespace(returncode=1)  # Nada que hacer después: termina ahí.

        with patch.object(helper, "check_devices"), patch.object(helper, "usb_devices", return_value=[]), \
                self.assertRaises(helper.Refused):
            helper.setup(["thermalright-lcd"], runner=runner, release={"ID": "fedora", "VERSION_ID": "43"},
                         machine="x86_64", gpg_directories=[str(self.root)], directory=str(self.root / "rules.d"),
                         exists=lambda path: False)
        self.assertTrue(done.exists())

    def test_the_rule_and_udev_are_never_left_halfway(self):
        for signum in END_SIGNALS:
            with self.subTest(signal=signum.name):
                status, output = self.interrupt("execute", "control", signum)
                self.assertEqual(status, 0, output)
                self.assertTrue((self.root / "control.done").exists(), output)
                self.assertTrue((self.root / "trigger.done").exists(), output)


if __name__ == "__main__":
    unittest.main()
