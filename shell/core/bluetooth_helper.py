"""Bluetooth search and pairing over the BlueZ D-Bus API, run only when the user asks.

`scan <ADAPTER>` searches for SCAN_SECONDS; `pair <ADDRESS> <ADAPTER>` pairs one device. ADAPTER is the
address of the controller `bluetoothctl show` reads, so the panel lists what is done here even with
several adapters. `paired` is sent as soon as BlueZ has paired; trusting and connecting come after it
and cannot turn it into a failure. Every event is one JSON line on standard output. Standard input answers the pairing prompts: `yes <id>`, `no <id>` or `code <id> <value>`;
the agent never confirms a prompt without one of them. BlueZ may still pair a device that has neither
screen nor keyboard ("Just Works") without asking anything. BlueZ ties the search, the agent and a
pairing to this bus connection, so ending the process stops all of them.
"""

import json
import os
import re
import sys


ADDRESS = re.compile(r"(?:[0-9A-F]{2}:){5}[0-9A-F]{2}")
PIN = re.compile(r"[0-9A-Za-z]{1,16}")
PASSKEY = re.compile(r"[0-9]{1,6}")
HIDDEN = re.compile(r"[\x00-\x1f\x7f-\x9f\u00ad\u061c\u200b-\u200f\u2028-\u202e\u2060-\u206f\ud800-\udfff\ufeff]")
SCAN_SECONDS = 30
# How long `pair` searches for a device that BlueZ no longer remembers.
APPEAR_SECONDS = 20
PAIR_SECONDS = 60
MAX_DEVICES = 32
BLUEZ = "org.bluez"
ADAPTER = "org.bluez.Adapter1"
DEVICE = "org.bluez.Device1"
AGENT_PATH = "/io/github/gsus67/swayshell/bluetooth_agent"
AGENT_XML = """<node><interface name="org.bluez.Agent1">
<method name="Release"/>
<method name="RequestPinCode"><arg type="o" direction="in"/><arg type="s" direction="out"/></method>
<method name="DisplayPinCode"><arg type="o" direction="in"/><arg type="s" direction="in"/></method>
<method name="RequestPasskey"><arg type="o" direction="in"/><arg type="u" direction="out"/></method>
<method name="DisplayPasskey"><arg type="o" direction="in"/><arg type="u" direction="in"/>
<arg type="q" direction="in"/></method>
<method name="RequestConfirmation"><arg type="o" direction="in"/><arg type="u" direction="in"/></method>
<method name="RequestAuthorization"><arg type="o" direction="in"/></method>
<method name="AuthorizeService"><arg type="o" direction="in"/><arg type="s" direction="in"/></method>
<method name="Cancel"/>
</interface></node>"""
ERRORS = {
    "org.bluez.Error.AuthenticationFailed": "auth_failed",
    "org.bluez.Error.AuthenticationRejected": "rejected",
    "org.bluez.Error.AuthenticationCanceled": "rejected",
    "org.bluez.Error.AuthenticationTimeout": "timeout",
    "org.bluez.Error.NotReady": "powered_off",
    "org.freedesktop.DBus.Error.NoReply": "timeout",
    "org.freedesktop.DBus.Error.ServiceUnknown": "unavailable",
}
ERROR_CODES = ("auth_failed", "failed", "no_adapter", "not_found", "powered_off", "rejected", "timeout",
               "unavailable")


def parse_arguments(arguments):
    """(mode, address, adapter) of a valid command line, or None."""
    if not all(ADDRESS.fullmatch(argument) for argument in arguments[1:]):
        return None
    if len(arguments) == 2 and arguments[0] == "scan":
        return "scan", None, arguments[1]
    if len(arguments) == 3 and arguments[0] == "pair":
        return "pair", arguments[1], arguments[2]
    return None


def error_code(name):
    """The closed code shown to the user for a D-Bus error name."""
    return ERRORS.get(name, "failed")


def clean(value):
    """A device name is hostile text: no control or invisible characters, bounded length."""
    return HIDDEN.sub("", value).strip()[:80] if isinstance(value, str) else ""


def find_adapter(objects, address):
    """(path, properties) of the adapter with that address, or None."""
    for path, interfaces in sorted(objects.items()):
        if ADAPTER in interfaces and interfaces[ADAPTER].get("Address") == address:
            return path, interfaces[ADAPTER]
    return None


def reachable_devices(objects, adapter):
    """(path, properties) of the devices of that adapter while powered; BlueZ keeps the other ones too."""
    if not objects.get(adapter, {}).get(ADAPTER, {}).get("Powered"):
        return []
    return [(path, interfaces[DEVICE]) for path, interfaces in sorted(objects.items())
            if interfaces.get(DEVICE, {}).get("Adapter") == adapter]


def found_devices(objects, adapter):
    """The unpaired devices the adapter knows, named ones first, at most MAX_DEVICES."""
    rows = {}
    for _path, properties in reachable_devices(objects, adapter):
        if properties.get("Paired"):
            continue
        address = properties.get("Address")
        if isinstance(address, str) and ADDRESS.fullmatch(address):
            rows[address] = {"address": address, "name": clean(properties.get("Name"))}
    return sorted(rows.values(), key=lambda row: (not row["name"], row["address"]))[:MAX_DEVICES]


class Session:
    """What the agent asks and what the user answers. `target_path` is the only device ever answered."""

    def __init__(self, emit):
        self.emit = emit
        self.adapter_path = None
        self.target_path = None
        self.pending = None
        self.prompts = 0
        self.shown = None
        self.listed = None

    def update(self, objects):
        devices = found_devices(objects, self.adapter_path)
        if devices != self.listed:
            self.listed = devices
            self.emit({"event": "devices", "devices": devices})

    def drop_prompt(self):
        if self.pending:
            request, self.pending = self.pending[2], None
            request.reject()

    def close_prompt(self):
        """Nothing is left to answer: reject what is pending and take the question off the screen."""
        self.drop_prompt()
        self.shown = None
        self.emit({"event": "prompt_cancelled"})

    def prompt(self, kind, code=""):
        self.prompts += 1
        self.emit({"event": "prompt", "kind": kind, "id": self.prompts, "code": code})

    def ask(self, kind, request, code=""):
        self.drop_prompt()
        self.shown = None
        self.prompt(kind, code)
        self.pending = (self.prompts, kind, request)

    def show(self, request, code):
        request.accept()
        if code != self.shown:
            self.drop_prompt()
            self.shown = code
            self.prompt("display", code)

    def agent(self, method, arguments, request):
        if method == "Release":
            request.accept()
        elif method == "Cancel":
            self.close_prompt()
            request.accept()
        elif not self.target_path or not arguments or arguments[0] != self.target_path:
            request.reject()
        elif method == "RequestConfirmation":
            self.ask("confirm", request, "%06d" % arguments[1])
        elif method == "RequestAuthorization":
            self.ask("authorize", request)
        elif method == "RequestPinCode":
            self.ask("pin", request)
        elif method == "RequestPasskey":
            self.ask("passkey", request)
        elif method == "DisplayPinCode":
            self.show(request, "".join(PIN.findall(clean(arguments[1])))[:16])
        elif method == "DisplayPasskey":
            self.show(request, "%06d" % arguments[1])
        else:
            # AuthorizeService: the device is trusted before connecting, so BlueZ has no reason to ask.
            request.reject()

    def command(self, line):
        """Apply one answer; anything that does not answer the prompt on screen is ignored."""
        parts = line.split(" ")
        if not self.pending or len(parts) < 2 or parts[1] != str(self.pending[0]):
            return
        kind, request = self.pending[1], self.pending[2]
        if parts[0] == "no" and len(parts) == 2:
            request.reject()
        elif parts[0] == "yes" and len(parts) == 2 and kind in ("confirm", "authorize"):
            request.accept()
        elif parts[0] == "code" and len(parts) == 3 and kind == "pin" and PIN.fullmatch(parts[2]):
            request.accept("(s)", parts[2])
        elif parts[0] == "code" and len(parts) == 3 and kind == "passkey" and PASSKEY.fullmatch(parts[2]):
            request.accept("(u)", int(parts[2]))
        else:
            return
        self.pending = None


def emit(event):
    print(json.dumps(event), flush=True)


def run(mode, address, adapter):
    """The D-Bus side: everything decided above is only wired to the system bus here."""
    from gi.repository import Gio, GLib

    loop = GLib.MainLoop()
    session = Session(emit)
    state = {"code": 0, "searching": False, "pairing": False, "ticks": 0}
    bus = Gio.bus_get_sync(Gio.BusType.SYSTEM, None)

    def call(path, interface, method, parameters=None, reply=None, timeout=10000):
        return bus.call_sync(BLUEZ, path, interface, method, parameters,
                             GLib.VariantType(reply) if reply else None,
                             Gio.DBusCallFlags.NONE, timeout, None)

    def objects():
        return call("/", "org.freedesktop.DBus.ObjectManager", "GetManagedObjects",
                    reply="(a{oa{sa{sv}}})").unpack()[0]

    def finish(event=None, code=None):
        if code:
            event, state["code"] = {"event": "error", "code": code}, 1
        loop.quit()  # first: a closed output pipe must not leave the process running
        if event:
            emit(event)

    def timed_out(error):
        return error.matches(Gio.io_error_quark(), Gio.IOErrorEnum.TIMED_OUT)

    def failure_code(error):
        return "timeout" if timed_out(error) else error_code(Gio.DBusError.get_remote_error(error))

    def fail(error):
        finish(code=failure_code(error))

    def stop_search():
        if state["searching"]:
            state["searching"] = False
            try:
                call(session.adapter_path, ADAPTER, "StopDiscovery")
            except GLib.Error:
                pass  # BlueZ already stopped it; leaving the bus stops it anyway.

    def guarded(callback):
        """A callback that raises must end the helper: GLib would drop the timer and its time limits."""
        def wrapper(*arguments):
            try:
                return callback(*arguments)
            except GLib.Error as error:
                fail(error)
            except Exception:  # noqa: BLE001 - same closed code as main, no detail.
                finish(code="failed")
            return False
        return wrapper

    def done(connection, result, *_data):
        try:
            connection.call_finish(result)
        except GLib.Error:
            pass  # Connecting is a courtesy: the device is paired either way.
        finish()

    def paired(connection, result, *_data):
        try:
            connection.call_finish(result)
        except GLib.Error as error:
            if Gio.DBusError.get_remote_error(error) != "org.bluez.Error.AlreadyExists":
                fail(error)
                return
        session.close_prompt()  # the code on screen is no use once Pair has answered
        path, session.target_path = session.target_path, None  # nothing else is answered from now on
        emit({"event": "paired"})  # before the rest: cancelling or failing later does not unpair
        try:
            call(path, "org.freedesktop.DBus.Properties", "Set",
                 GLib.Variant("(ssv)", (DEVICE, "Trusted", GLib.Variant("b", True))))
        except GLib.Error:
            pass  # Paired all the same; BlueZ has to ask before its services connect.
        bus.call(BLUEZ, path, DEVICE, "Connect", None, None,
                 Gio.DBusCallFlags.NONE, 15000, None, guarded(done), None)

    class Request:
        def __init__(self, invocation):
            self.invocation = invocation

        def accept(self, signature="", value=None):
            self.invocation.return_value(GLib.Variant(signature, (value,)) if signature else None)

        def reject(self):
            self.invocation.return_dbus_error("org.bluez.Error.Rejected", "rejected")

    def agent_call(_connection, sender, _path, _interface, method, parameters, invocation):
        request = Request(invocation)
        if sender != state["owner"]:
            request.reject()
            return
        session.agent(method, parameters.unpack(), request)

    def start_pairing(path):
        stop_search()
        session.target_path = path
        state["pairing"] = True
        node = Gio.DBusNodeInfo.new_for_xml(AGENT_XML)
        bus.register_object(AGENT_PATH, node.interfaces[0], guarded(agent_call), None, None)
        call("/org/bluez", "org.bluez.AgentManager1", "RegisterAgent",
             GLib.Variant("(os)", (AGENT_PATH, "KeyboardDisplay")))
        bus.call(BLUEZ, path, DEVICE, "Pair", None, None, Gio.DBusCallFlags.NONE,
                 PAIR_SECONDS * 1000, None, guarded(paired), None)

    def look():
        known = objects()
        if mode == "scan":
            session.update(known)
            return
        for path, properties in reachable_devices(known, session.adapter_path):
            if properties.get("Address") == address:
                start_pairing(path)
                return

    def tick():
        state["ticks"] += 1
        if not state["pairing"]:
            look()
        if state["searching"] and state["ticks"] >= (SCAN_SECONDS if mode == "scan" else APPEAR_SECONDS):
            stop_search()
            if mode == "scan":
                finish({"event": "done"})
            else:
                finish(code="not_found")
            return False
        return True

    def read(descriptor, _condition, buffer):
        data = os.read(descriptor, 4096)
        buffer.extend(data)
        # The shell closed the pipe (or sent nonsense without end): nothing is left to answer it.
        if not data or len(buffer) > 4096:
            finish()
            return False
        while b"\n" in buffer:
            line, _, rest = bytes(buffer).partition(b"\n")
            buffer[:] = rest
            session.command(line.decode("ascii", "replace"))
        return True

    try:
        state["owner"] = bus.call_sync(
            "org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus", "GetNameOwner",
            GLib.Variant("(s)", (BLUEZ,)), GLib.VariantType("(s)"), Gio.DBusCallFlags.NONE, 10000,
            None).unpack()[0]
    except GLib.Error as error:
        emit({"event": "error", "code": "timeout" if timed_out(error) else "unavailable"})
        return 1
    try:
        chosen = find_adapter(objects(), adapter)
        if not chosen or not chosen[1].get("Powered"):
            emit({"event": "error", "code": "powered_off" if chosen else "no_adapter"})
            return 1
        session.adapter_path = chosen[0]
        if mode == "pair":
            look()
        if not state["pairing"]:
            call(session.adapter_path, ADAPTER, "StartDiscovery")
            state["searching"] = True
            emit({"event": "searching"})
    except GLib.Error as error:
        emit({"event": "error", "code": failure_code(error)})
        return 1
    GLib.timeout_add_seconds(1, guarded(tick))
    GLib.io_add_watch(sys.stdin.fileno(), GLib.PRIORITY_DEFAULT,
                      GLib.IOCondition.IN | GLib.IOCondition.HUP, guarded(read), bytearray())
    loop.run()
    stop_search()
    return state["code"]


def main(arguments):
    parsed = parse_arguments(arguments)
    if parsed is None:
        return 2
    try:
        return run(*parsed)
    except Exception:  # noqa: BLE001 - whatever breaks, the shell gets a closed code and no detail.
        emit({"event": "error", "code": "failed"})
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
