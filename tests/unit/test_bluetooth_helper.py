"""Bluetooth search and pairing helper, with a simulated BlueZ: no bus, no radio."""

import io
import json
import os
import runpy
import sys
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tests.unit import profile_env  # noqa: F401 - throwaway profile

HELPER = ROOT / "shell/core/bluetooth_helper.py"
TARGET = "AA:BB:CC:11:22:33"
HCI0, HCI1 = "/org/bluez/hci0", "/org/bluez/hci1"
PATH = HCI0 + "/dev_AA_BB_CC_11_22_33"
OTHER_PATH = HCI1 + "/dev_AA_BB_CC_11_22_33"
OWNER = ":1.5"
FIRST, SECOND = "00:11:22:33:44:00", "00:11:22:33:44:01"


class Request:
    """What BlueZ waits for: exactly one answer."""

    def __init__(self):
        self.answers = []

    def accept(self, signature="", value=None):
        self.answers.append(("accept", signature, value))

    def reject(self):
        self.answers.append(("reject",))


def adapter(powered=True, address=FIRST):
    return {"org.bluez.Adapter1": {"Powered": powered, "Address": address}}


def device(address, name=None, paired=False, on=HCI0):
    properties = {"Address": address, "Paired": paired, "Adapter": on}
    if name is not None:
        properties["Name"] = name
    return {"org.bluez.Device1": properties}


class GLibError(Exception):
    def __init__(self, name=None, timed_out=False):
        super().__init__(name)
        self.name, self.timed_out = name, timed_out

    def matches(self, _domain, _code):
        return self.timed_out


class Variant:
    def __init__(self, signature, value):
        self.signature, self.value = signature, value


class Reply:
    def __init__(self, value):
        self.value = value

    def unpack(self):
        return self.value


class Invocation:
    def __init__(self):
        self.replies = []

    def return_value(self, value):
        self.replies.append(("value", value))

    def return_dbus_error(self, name, _message):
        self.replies.append(("error", name))


class BlueZ:
    """The system bus, the main loop and the standard input that `run` wires together."""

    def __init__(self, objects):
        self.objects = objects
        self.calls = []
        self.pending = []
        self.agent = None
        self.tick = None
        self.watch = None
        self.quit = False
        self.output = io.StringIO()
        self.failing = {}

    def call_sync(self, _name, path, _interface, method, parameters, *_rest):
        if method in self.failing:
            self.calls.append((method, path, parameters))
            raise self.failing[method]
        if method == "GetNameOwner":
            return Reply((OWNER,))
        if method == "GetManagedObjects":
            if isinstance(self.objects, Exception):
                raise self.objects
            return Reply((self.objects,))
        self.calls.append((method, path, parameters))
        return Reply(())

    def call(self, _name, path, _interface, method, parameters, _reply, _flags, timeout, _cancel,
             callback, _data):
        self.calls.append((method, path, parameters))
        self.pending.append((method, timeout, callback))

    def call_finish(self, result):
        if result is not None:
            raise result

    def register_object(self, _path, _interface, handler, *_rest):
        self.agent = handler

    def reply(self, method, error=None):
        name, _timeout, callback = self.pending.pop(0)
        if name != method:
            raise AssertionError((name, method))
        callback(self, error, None)

    def ask(self, method, *arguments, path=PATH, sender=OWNER):
        invocation = Invocation()
        self.agent(self, sender, "/agent", "org.bluez.Agent1", method, Reply((path, *arguments)), invocation)
        return invocation

    def feed(self, data):
        descriptor, callback, extra = self.watch
        if data:
            os.write(self.writer, data)
        return callback(descriptor, 1, *extra)

    def events(self):
        return [json.loads(line) for line in self.output.getvalue().splitlines()]

    def methods(self):
        return [(method, path) for method, path, _parameters in self.calls]

    def modules(self, script):
        failures = []

        def run():
            try:
                script(self)
            except BaseException as error:  # noqa: BLE001 - `run` is the fake MainLoop.run, called synchronously: it collects any failure, assertions included, so the test fails; `main` would turn it into an event.
                failures.append(error)

        def watch(descriptor, _priority, _condition, callback, *extra):
            self.watch = descriptor, callback, extra

        glib = SimpleNamespace(
            Error=GLibError, Variant=Variant, VariantType=str, PRIORITY_DEFAULT=0,
            IOCondition=SimpleNamespace(IN=1, HUP=16), io_add_watch=watch,
            timeout_add_seconds=lambda _seconds, callback: setattr(self, "tick", callback),
            MainLoop=lambda: SimpleNamespace(run=run, quit=lambda: setattr(self, "quit", True)))
        gio = SimpleNamespace(
            bus_get_sync=lambda *_arguments: self, BusType=SimpleNamespace(SYSTEM=1),
            DBusCallFlags=SimpleNamespace(NONE=0), io_error_quark=lambda: 0,
            IOErrorEnum=SimpleNamespace(TIMED_OUT=24),
            DBusError=SimpleNamespace(get_remote_error=lambda error: error.name),
            DBusNodeInfo=SimpleNamespace(new_for_xml=lambda _xml: SimpleNamespace(interfaces=[None])))
        gi, repository = ModuleType("gi"), ModuleType("gi.repository")
        repository.Gio, repository.GLib, gi.repository = gio, glib, repository
        return {"gi": gi, "gi.repository": repository}, failures


def two_adapters():
    """hci0 is off and still remembers the device; only hci1 can reach it."""
    return {HCI0: adapter(False), HCI1: adapter(address=SECOND),
            PATH: device(TARGET, "Old", on=HCI0), OTHER_PATH: device(TARGET, "New", on=HCI1)}


class BluetoothHelperTest(unittest.TestCase):
    def setUp(self):
        self.helper = SimpleNamespace(**runpy.run_path(str(HELPER)))
        self.events = []
        self.session = self.helper.Session(self.events.append)
        self.session.adapter_path, self.session.target_path = HCI0, PATH

    def ask(self, method, *arguments, path=PATH):
        request = Request()
        self.session.agent(method, (path, *arguments), request)
        return request

    def test_arguments_are_validated_before_anything_runs(self):
        parse = self.helper.parse_arguments
        self.assertEqual(parse(["scan", FIRST]), ("scan", None, FIRST))
        self.assertEqual(parse(["pair", TARGET, FIRST]), ("pair", TARGET, FIRST))
        for arguments in ([], ["scan"], ["scan", "x"], ["pair"], ["pair", TARGET], ["scan", TARGET, FIRST],
                          ["pair", TARGET.lower(), FIRST], ["pair", TARGET + ";id", FIRST],
                          ["pair", TARGET + "\n", FIRST], ["pair", TARGET, "--help"], ["remove", TARGET, FIRST]):
            with self.subTest(arguments=arguments):
                self.assertIsNone(parse(arguments))

    def test_found_devices_are_unpaired_valid_and_stripped_of_hidden_text(self):
        objects = {
            HCI0: adapter(),
            HCI1: adapter(False),
            "/off": device("33:22:33:44:55:66", "Unreachable", on=HCI1),
            "/a": device("11:22:33:44:55:66", "Old\u202e \x1b[31m<img src=x>" + "y" * 200),
            "/b": device(TARGET),
            "/c": device("22:22:33:44:55:66", "Paired", True),
            "/d": device("bad address", "Bad"),
        }
        self.session.update(objects)
        self.session.update(objects)
        self.assertEqual(len(self.events), 1)
        found = self.events[0]["devices"]
        self.assertEqual([row["address"] for row in found], ["11:22:33:44:55:66", TARGET])
        self.assertTrue(found[0]["name"].startswith("Old [31m<img src=x>"))
        self.assertEqual(len(found[0]["name"]), 80)
        self.assertEqual(found[1]["name"], "")
        many = {f"/{n}": device(f"00:00:00:00:00:{n:02X}") for n in range(100)}
        many["/named"] = device("FF:FF:FF:FF:FF:FF", "Named")
        many[HCI0] = adapter()
        self.session.update(many)
        self.assertEqual(len(self.events[-1]["devices"]), 32)
        self.assertEqual(self.events[-1]["devices"][0]["name"], "Named")

    def test_nothing_is_confirmed_without_an_answer_to_that_very_prompt(self):
        for method, arguments in (("RequestConfirmation", (42,)), ("RequestAuthorization", ())):
            with self.subTest(method=method):
                request = self.ask(method, *arguments)
                prompt = self.events[-1]
                self.assertEqual(request.answers, [])
                for stale in ("yes", f"yes {prompt['id'] - 1}", "yes 999", f"code {prompt['id']} 1", "yes x"):
                    self.session.command(stale)
                self.assertEqual(request.answers, [])
                self.session.command(f"yes {prompt['id']}")
                self.session.command(f"yes {prompt['id']}")
                self.assertEqual(request.answers, [("accept", "", None)])
        request = self.ask("RequestConfirmation", 42)
        self.assertEqual(self.events[-1]["code"], "000042")
        self.session.command(f"no {self.events[-1]['id']}")
        self.assertEqual(request.answers, [("reject",)])

    def test_a_new_prompt_or_a_cancel_drops_the_previous_one(self):
        first = self.ask("RequestConfirmation", 1)
        first_id = self.events[-1]["id"]
        second = self.ask("RequestConfirmation", 2)
        self.assertEqual(first.answers, [("reject",)])
        self.session.command(f"yes {first_id}")
        self.assertEqual(second.answers, [])
        cancel = Request()
        self.session.agent("Cancel", (), cancel)
        self.assertEqual(cancel.answers, [("accept", "", None)])
        self.assertEqual(second.answers, [("reject",)])
        self.assertEqual(self.events[-1], {"event": "prompt_cancelled"})

    def test_only_the_chosen_device_is_answered_and_services_are_refused(self):
        for method, arguments in (("RequestConfirmation", (1,)), ("RequestAuthorization", ()),
                                  ("RequestPinCode", ()), ("DisplayPasskey", (1, 0))):
            with self.subTest(method=method):
                other = self.ask(method, *arguments, path="/org/bluez/hci0/dev_other")
                self.assertEqual(other.answers, [("reject",)])
        self.assertEqual(self.ask("AuthorizeService", "uuid").answers, [("reject",)])
        self.assertEqual(self.events, [])

    def test_typed_codes_are_checked_and_shown_codes_are_shown_once(self):
        pin = self.ask("RequestPinCode")
        number = self.events[-1]["id"]
        for bad in (f"code {number} a;b", f"code {number} " + "1" * 17, f"code {number}", f"yes {number}"):
            self.session.command(bad)
        self.assertEqual(pin.answers, [])
        self.session.command(f"code {number} 0000")
        self.assertEqual(pin.answers, [("accept", "(s)", "0000")])
        passkey = self.ask("RequestPasskey")
        number = self.events[-1]["id"]
        for bad in (f"code {number} 1000000", f"code {number} 12a", f"code {number} -1", f"code {number} ²"):
            self.session.command(bad)
        self.assertEqual(passkey.answers, [])
        self.session.command(f"code {number} 004217")
        self.assertEqual(passkey.answers, [("accept", "(u)", 4217)])
        before = len(self.events)
        for entered in range(3):
            self.assertEqual(self.ask("DisplayPasskey", 7, entered).answers, [("accept", "", None)])
        self.assertEqual(len(self.events), before + 1)
        self.assertEqual(self.events[-1]["code"], "000007")
        self.assertEqual(self.events[-1]["kind"], "display")
        self.ask("DisplayPinCode", "12\x1b<b>34")
        self.assertEqual(self.events[-1]["code"], "12b34")

    def test_bluez_errors_become_a_closed_list_of_codes(self):
        code = self.helper.error_code
        for name, expected in (("org.bluez.Error.AuthenticationFailed", "auth_failed"),
                               ("org.bluez.Error.AuthenticationRejected", "rejected"),
                               ("org.bluez.Error.AuthenticationCanceled", "rejected"),
                               ("org.bluez.Error.AuthenticationTimeout", "timeout"),
                               ("org.freedesktop.DBus.Error.NoReply", "timeout"),
                               ("org.freedesktop.DBus.Error.ServiceUnknown", "unavailable"),
                               ("org.bluez.Error.Failed; rm -rf", "failed"), (None, "failed")):
            with self.subTest(name=name):
                self.assertEqual(code(name), expected)
        for language in ("es", "en"):
            texts = json.loads((ROOT / f"i18n/{language}.json").read_text(encoding="utf-8"))
            for value in self.helper.ERROR_CODES:
                self.assertIn(f"bluetooth.error_{value}", texts, language)

    def test_search_time_is_bounded(self):
        self.assertLessEqual(self.helper.SCAN_SECONDS, 60)
        self.assertLessEqual(self.helper.APPEAR_SECONDS, 30)


class BluetoothRunTest(unittest.TestCase):
    """`run` end to end against the simulated bus above."""

    def run_helper(self, arguments, objects, script, failing=None):
        helper = SimpleNamespace(**runpy.run_path(str(HELPER)))
        bus = BlueZ(objects)
        bus.failing = failing or {}
        reader, bus.writer = os.pipe()
        self.addCleanup(os.close, reader)
        self.addCleanup(lambda: bus.writer is not None and os.close(bus.writer))
        modules, failures = bus.modules(script)
        stdin = SimpleNamespace(fileno=lambda: reader)
        with mock.patch.dict(sys.modules, modules), mock.patch.object(sys, "stdin", stdin), \
                redirect_stdout(bus.output):
            status = helper.main(arguments)
        if failures:
            raise failures[0]
        return status, bus

    def test_pairing_uses_the_powered_adapter_answers_only_bluez_and_trusts_before_connecting(self):
        def script(bus):
            self.assertEqual(bus.pending[0][:2], ("Pair", 60000))
            stranger = bus.ask("RequestConfirmation", 1, path=OTHER_PATH, sender=":1.99")
            self.assertEqual(stranger.replies, [("error", "org.bluez.Error.Rejected")])
            self.assertEqual(bus.events(), [])
            question = bus.ask("RequestConfirmation", 42, path=OTHER_PATH)
            self.assertEqual(question.replies, [])
            self.assertTrue(bus.feed(b"yes 1\n"))
            self.assertEqual(question.replies, [("value", None)])
            unanswered = bus.ask("RequestConfirmation", 43, path=OTHER_PATH)
            bus.reply("Pair")
            self.assertEqual(unanswered.replies, [("error", "org.bluez.Error.Rejected")])
            self.assertEqual(bus.events()[-2:], [{"event": "prompt_cancelled"}, {"event": "paired"}])
            self.assertFalse(bus.quit)
            bus.reply("Connect", GLibError("org.bluez.Error.Failed"))
            self.assertTrue(bus.quit)

        status, bus = self.run_helper(["pair", TARGET, SECOND], two_adapters(), script)
        self.assertEqual(status, 0)
        self.assertEqual(bus.events()[-1], {"event": "paired"})
        self.assertEqual(bus.methods(), [("RegisterAgent", "/org/bluez"), ("Pair", OTHER_PATH),
                                         ("Set", OTHER_PATH), ("Connect", OTHER_PATH)])
        trusted = bus.calls[2][2].value
        self.assertEqual(trusted[:2], ("org.bluez.Device1", "Trusted"))
        self.assertIs(trusted[2].value, True)

    def test_pair_timeouts_and_errors_never_trust_the_device(self):
        for error, code in ((GLibError(timed_out=True), "timeout"),
                            (GLibError("org.bluez.Error.AuthenticationFailed"), "auth_failed")):
            with self.subTest(code=code):
                status, bus = self.run_helper(["pair", TARGET, SECOND], two_adapters(),
                                              lambda bus, error=error: bus.reply("Pair", error))
                self.assertEqual(status, 1)
                self.assertEqual(bus.events()[-1], {"event": "error", "code": code})
                self.assertNotIn("Set", [method for method, _path in bus.methods()])

    def test_a_search_uses_the_powered_adapter_and_stops_at_its_limit(self):
        def script(bus):
            results = [bus.tick() for _ in range(30)]
            self.assertEqual(results, [True] * 29 + [False])

        status, bus = self.run_helper(["scan", SECOND], two_adapters(), script)
        self.assertEqual(status, 0)
        self.assertEqual(bus.methods(), [("StartDiscovery", HCI1), ("StopDiscovery", HCI1)])
        self.assertEqual([event["event"] for event in bus.events()], ["searching", "devices", "done"])
        self.assertEqual(bus.events()[1]["devices"], [{"address": TARGET, "name": "New"}])

    def test_a_device_that_never_appears_ends_the_pairing(self):
        def script(bus):
            results = [bus.tick() for _ in range(20)]
            self.assertEqual(results, [True] * 19 + [False])

        status, bus = self.run_helper(["pair", TARGET, FIRST], {HCI0: adapter()}, script)
        self.assertEqual(status, 1)
        self.assertEqual(bus.events()[-1], {"event": "error", "code": "not_found"})
        self.assertEqual(bus.methods(), [("StartDiscovery", HCI0), ("StopDiscovery", HCI0)])

    def test_the_end_of_input_or_endless_input_ends_the_helper(self):
        def closed(bus):
            os.close(bus.writer)
            bus.writer = None
            self.assertFalse(bus.feed(b""))

        def endless(bus):
            self.assertTrue(bus.feed(b"x" * 4096))
            self.assertFalse(bus.feed(b"x"))

        for script in (closed, endless):
            with self.subTest(script=script.__name__):
                status, bus = self.run_helper(["scan", FIRST], {HCI0: adapter()}, script)
                self.assertEqual(status, 0)
                self.assertTrue(bus.quit)
                self.assertEqual(bus.methods()[-1], ("StopDiscovery", HCI0))

    def test_an_error_in_a_callback_ends_the_helper_with_a_closed_code(self):
        for error, code in ((RuntimeError("secret detail"), "failed"),
                            (GLibError("org.freedesktop.DBus.Error.ServiceUnknown"), "unavailable")):
            with self.subTest(code=code):
                def script(bus, error=error):
                    bus.objects = error
                    self.assertFalse(bus.tick())

                status, bus = self.run_helper(["scan", FIRST], {HCI0: adapter()}, script)
                self.assertEqual(status, 1)
                self.assertTrue(bus.quit)
                self.assertEqual(bus.events()[-1], {"event": "error", "code": code})
                self.assertNotIn("secret", bus.output.getvalue())

        def broken_question(bus):
            bus.ask("RequestConfirmation", "not a number", path=OTHER_PATH)
            self.assertTrue(bus.quit)

        status, bus = self.run_helper(["pair", TARGET, SECOND], two_adapters(), broken_question)
        self.assertEqual(status, 1)
        self.assertEqual(bus.events()[-1], {"event": "error", "code": "failed"})

    def test_a_paired_device_is_reported_before_trusting_and_connecting(self):
        def cancelled(bus):
            bus.reply("Pair")
            self.assertEqual(bus.events()[-1], {"event": "paired"})
            late = bus.ask("RequestConfirmation", 1, path=OTHER_PATH)
            self.assertEqual(late.replies, [("error", "org.bluez.Error.Rejected")])
            os.close(bus.writer)  # the shell stops the helper while Connect has not answered
            bus.writer = None
            self.assertFalse(bus.feed(b""))

        status, bus = self.run_helper(["pair", TARGET, SECOND], two_adapters(), cancelled)
        self.assertEqual(status, 0)
        self.assertEqual(bus.events()[-1], {"event": "paired"})

    def test_a_failure_to_trust_does_not_fail_the_pairing(self):
        def script(bus):
            bus.reply("Pair")
            self.assertEqual(bus.events()[-1], {"event": "paired"})
            bus.reply("Connect")

        for error in (GLibError("org.bluez.Error.Failed"), GLibError(timed_out=True)):
            with self.subTest(timed_out=error.timed_out):
                status, bus = self.run_helper(["pair", TARGET, SECOND], two_adapters(), script, {"Set": error})
                self.assertEqual(status, 0)
                self.assertEqual(bus.events()[-1], {"event": "paired"})
                self.assertEqual(bus.methods()[-2:], [("Set", OTHER_PATH), ("Connect", OTHER_PATH)])

    def test_a_timeout_while_starting_is_reported_as_a_timeout(self):
        late = GLibError(timed_out=True)
        for arguments, objects, failing in (
                (["scan", FIRST], {HCI0: adapter()}, {"GetNameOwner": late}),
                (["scan", FIRST], late, None),
                (["scan", FIRST], {HCI0: adapter()}, {"StartDiscovery": late}),
                (["pair", TARGET, SECOND], two_adapters(), {"RegisterAgent": late})):
            with self.subTest(arguments=arguments, failing=failing and list(failing)):
                status, bus = self.run_helper(arguments, objects, lambda bus: self.fail("main loop"), failing)
                self.assertEqual(status, 1)
                self.assertEqual(bus.events(), [{"event": "error", "code": "timeout"}])

    def test_the_adapter_the_shell_reads_is_the_one_used(self):
        both = two_adapters()
        both[HCI0] = adapter()  # both on: the first one by path is not the one asked for
        _status, bus = self.run_helper(["pair", TARGET, SECOND], both, lambda bus: bus.reply("Pair", GLibError()))
        self.assertEqual(bus.methods()[-1], ("Pair", OTHER_PATH))
        _status, bus = self.run_helper(["scan", SECOND], both, lambda bus: None)
        self.assertEqual(bus.methods(), [("StartDiscovery", HCI1), ("StopDiscovery", HCI1)])
        for address, code in ((FIRST, "powered_off"), ("00:11:22:33:44:99", "no_adapter")):
            with self.subTest(code=code):
                status, bus = self.run_helper(["scan", address], two_adapters(), lambda bus: self.fail("main loop"))
                self.assertEqual(status, 1)
                self.assertEqual(bus.events(), [{"event": "error", "code": code}])
                self.assertEqual(bus.methods(), [])


if __name__ == "__main__":
    unittest.main()
