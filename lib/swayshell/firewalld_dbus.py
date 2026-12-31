"""User-session firewalld system-bus client with runtime-only rule writes."""

import ast
import math
import os
import re
import shlex
import subprocess
import threading
import time

BUS_NAME = "org.fedoraproject.FirewallD1"
OBJECT_PATH = "/org/fedoraproject/FirewallD1"
ZONE_INTERFACE = BUS_NAME + ".zone"
SYSTEMD_NAME = "org.freedesktop.systemd1"
SYSTEMD_PATH = "/org/freedesktop/systemd1"
SYSTEMD_INTERFACE = SYSTEMD_NAME + ".Manager"
GDBUS_PATHS = ("/usr/bin/gdbus", "/bin/gdbus")
DBUS_NAME = "org.freedesktop.DBus"
DBUS_PATH = "/org/freedesktop/DBus"
READ_TIMEOUT_SECONDS = 3  # one read call; a gdbus client is given one second more
WRITE_TIMEOUT_SECONDS = 60  # one write call (the user may be asked for a password)
# Method names, interfaces and signatures are never supplied by callers.
METHODS = {
    "NameHasOwner": (DBUS_NAME, "(s)"),
    "getDefaultZone": (BUS_NAME, "()"),
    "setDefaultZone": (BUS_NAME, "(s)"),
    "StartUnit": (SYSTEMD_INTERFACE, "(ss)"),
    "getActiveZones": (ZONE_INTERFACE, "()"),
    "changeZoneOfInterface": (ZONE_INTERFACE, "(ss)"),
    "getZones": (ZONE_INTERFACE, "()"),
    "getZoneSettings2": (ZONE_INTERFACE, "(s)"),
    "getServices": (ZONE_INTERFACE, "(s)"),
    "queryPort": (ZONE_INTERFACE, "(sss)"),
    "addPort": (ZONE_INTERFACE, "(sssi)"),
    "removePort": (ZONE_INTERFACE, "(sss)"),
    "addService": (ZONE_INTERFACE, "(ssi)"),
    "removeService": (ZONE_INTERFACE, "(ss)"),
}

# Reads that firewalld authorizes through Polkit, which may open the password dialog (#294).
# Their limit is the `authorization_timeout` of the client, which a privileged read widens to the time
# it takes to type the password; any other read keeps `timeout`.
AUTHORIZED_READ_METHODS = frozenset({"getZoneSettings2"})

WRITE_METHODS = frozenset({"addPort", "removePort", "addService", "removeService",
                           "setDefaultZone", "StartUnit", "changeZoneOfInterface"})


ERROR_MESSAGES = {
    "unavailable": "firewalld D-Bus service is unavailable",
    "inactive": "firewalld service is stopped",
    "denied": "Permission denied accessing firewalld over D-Bus",
    "timeout": "Timeout accessing firewalld over D-Bus",
    "failed": "Invalid or failed firewalld D-Bus operation",
    "cancelled": "Firewalld authorization cancelled",
    "already_enabled": "Firewalld rule already enabled",
    "not_enabled": "Firewalld rule not enabled",
    "invalid_zone": "Firewalld rejected the zone",
}


class FirewalldDBusError(ValueError):
    """A stable error category with a human-readable, non-remote message."""

    def __init__(self, kind):
        self.kind = kind
        super().__init__(ERROR_MESSAGES[kind])


def _error(error, *, writing=False):
    text = str(error).lower()
    if writing:
        if any(word in text for word in ("cancelled", "canceled", "dismissed")):
            return FirewalldDBusError("cancelled")
        if "already_enabled" in text:
            return FirewalldDBusError("already_enabled")
        if "not_enabled" in text:
            return FirewalldDBusError("not_enabled")
        if "zone_already_set" in text:
            return FirewalldDBusError("already_enabled")
        if "invalid_zone" in text:
            return FirewalldDBusError("invalid_zone")
    if any(word in text for word in ("accessdenied", "notauthorized", "permission denied", "not authorized", "not_authorized", "interactiveauthorizationrequired", "authenticationfailed", "interactive authentication required", "authentication is required")):
        return FirewalldDBusError("denied")
    if any(word in text for word in ("timeout", "timed out", "noreply", "cancelled")):
        return FirewalldDBusError("timeout")
    if any(word in text for word in ("serviceunknown", "namehasnoowner", "not provided", "could not connect", "no such file")):
        return FirewalldDBusError("unavailable")
    return FirewalldDBusError("failed")


# gdbus prints GVariant, not JSON. Parse only its data grammar, never execute it.
_TOKEN = re.compile(r"\s*(b?\"(?:\\.|[^\"\\])*\"|b?'(?:\\.|[^'\\])*'|@[a-zA-Z0-9{}()]+|-inf|[A-Za-z][A-Za-z0-9]*|0x[0-9a-fA-F]+|-?[0-9]+(?:\.[0-9]*)?(?:[eE][+-]?[0-9]+)?|[{}\[\]()<>,:])")


def parse_reply(text):
    if len(text) > 1048576:
        raise ValueError("Reply too large")
    text = text.strip()
    lexemes = []
    offset = 0
    while offset < len(text):
        match = _TOKEN.match(text, offset)
        if not match:
            raise ValueError("Invalid GVariant")
        lexemes.append(match[1])
        offset = match.end()
    index = 0

    def value(depth=0):
        nonlocal index
        if depth > 32 or index >= len(lexemes):
            raise ValueError("Invalid GVariant nesting")
        lexeme = lexemes[index]
        index += 1
        if lexeme.startswith("@") or lexeme in {"byte", "int16", "uint16", "int32", "uint32", "int64", "uint64", "objectpath", "signature"}:
            return value(depth + 1)
        if lexeme in {"(", "[", "{", "<"}:
            end = {"(": ")", "[": "]", "{": "}", "<": ">"}[lexeme]
            items = {} if lexeme == "{" else []
            while index < len(lexemes) and lexemes[index] != end:
                item = value(depth + 1)
                if lexeme == "{":
                    if index >= len(lexemes) or lexemes[index] != ":":
                        raise ValueError("Missing dictionary separator")
                    index += 1
                    items[item] = value(depth + 1)
                else:
                    items.append(item)
                if index < len(lexemes) and lexemes[index] == ",":
                    index += 1
                elif index >= len(lexemes) or lexemes[index] != end:
                    raise ValueError("Missing separator")
            if index >= len(lexemes):
                raise ValueError("Unclosed GVariant")
            index += 1
            if lexeme == "<":
                if len(items) != 1:
                    raise ValueError("Invalid variant")
                return items[0]
            return items
        if lexeme.startswith(("'", '"')):
            return ast.literal_eval(lexeme)
        if lexeme.startswith(("b'", 'b"')):
            # A bytestring: the bytes of the text and the final NUL, as Gio unpacks it.
            return [*ast.literal_eval(lexeme), 0]
        if lexeme in {"true", "false"}:
            return lexeme == "true"
        if re.fullmatch(r"-?[0-9]+", lexeme):
            return int(lexeme)
        if lexeme.startswith("0x"):
            return int(lexeme, 16)
        if lexeme in {"inf", "-inf", "nan"} or lexeme[:1] in "-0123456789":
            return float(lexeme)
        raise ValueError("Invalid value")

    result = value()
    if index != len(lexemes) or not isinstance(result, list) or len(result) > 1:
        raise ValueError("Invalid method reply")
    return result[0] if result else None


def call_spec(method, args):
    """Validate one call and return (destination, path, interface, signature, writing).

    The client and preview_call share it, so both describe the same logical call.
    """
    if method not in METHODS:
        raise FirewalldDBusError("failed")
    interface, signature = METHODS[method]
    systemd = method == "StartUnit"
    destination, path = (SYSTEMD_NAME, SYSTEMD_PATH) if systemd else (BUS_NAME, OBJECT_PATH)
    if systemd and tuple(args) != ("firewalld.service", "replace"):
        raise FirewalldDBusError("failed")
    data_args = args[:-1] if method in {"addPort", "addService"} else args
    if any(not isinstance(arg, str) or len(arg) > 128 or "\x00" in arg for arg in data_args):
        raise FirewalldDBusError("failed")
    if method == "NameHasOwner":
        destination, path = DBUS_NAME, DBUS_PATH
    return destination, path, interface, signature, method in WRITE_METHODS


def gdbus_argv(executable, destination, path, interface, method, timeout, args, writing):
    """The gdbus fallback argv for one call, used when Gio is unavailable."""
    argv = [executable, "call", "--system", "--dest", destination,
            "--object-path", path, "--method", interface + "." + method,
            "--timeout", str(math.ceil(timeout)), *[repr(arg) for arg in args]]
    if writing:
        argv.insert(2, "--interactive")
    return argv


def gdbus_executable():
    """First existing, executable gdbus of GDBUS_PATHS, or "" when there is none.

    The one place that chooses it: the client runs it and the preview shows it.
    """
    return next((path for path in GDBUS_PATHS if os.path.isfile(path) and os.access(path, os.X_OK)), "")


def preview_call(method, *args):
    """Describe, without sending anything, the write call the client would make.

    Only write methods are previewed. The fields are the real bus, destination,
    object path, interface, method, signature and arguments; ``parameters`` renders
    the arguments the way the gdbus fallback receives them.
    """
    destination, path, interface, signature, writing = call_spec(method, args)
    if not writing:
        raise FirewalldDBusError("failed")
    # The same logical call when Gio is unavailable: the 60 s write timeout of _call,
    # through the very gdbus the client would pick. Without one no path is invented.
    executable = gdbus_executable()
    fallback = gdbus_argv(executable, destination, path, interface, method, WRITE_TIMEOUT_SECONDS, args, True) if executable else []
    return {
        "type": "dbus",
        "bus": "system",
        "destination": destination,
        "path": path,
        "interface": interface,
        "method": method,
        "signature": signature,
        "arguments": [repr(arg) for arg in args],
        "parameters": "(" + ", ".join(repr(arg) for arg in args) + ("," if len(args) == 1 else "") + ")",
        "interactive": True,
        "fallback": fallback,
        "fallbackAvailable": bool(fallback),
        "fallbackCommand": shlex.join(fallback),
        "copyable": False,
    }


class FirewalldClient:
    def __init__(self, *, runner=None, timeout=READ_TIMEOUT_SECONDS, use_gio=True):
        self.runner = runner
        self.timeout = timeout
        # The limit of one read that may wait for the password; the same as any read until a caller widens it.
        self.authorization_timeout = timeout
        self.deadline = None
        self.gio = self.glib = None
        if use_gio:
            try:
                from gi.repository import Gio, GLib
                self.gio, self.glib = Gio, GLib
            except (ImportError, ValueError):
                pass

    def has_owner(self, *, ignore_deadline=False):
        owner = self._call("NameHasOwner", BUS_NAME, ignore_deadline=ignore_deadline)
        if not isinstance(owner, bool):
            raise FirewalldDBusError("failed")
        return owner

    def _call(self, method, *args, ignore_deadline=False):
        destination, path, interface, signature, writing = call_spec(method, args)
        if method not in {"NameHasOwner", "StartUnit"} and not self.has_owner(ignore_deadline=writing):
            raise FirewalldDBusError("inactive")
        cancellable = None
        if writing:
            call_timeout = WRITE_TIMEOUT_SECONDS
        elif method in AUTHORIZED_READ_METHODS:
            call_timeout = self.authorization_timeout
        else:
            call_timeout = self.timeout
        try:
            budget = (self.deadline - time.monotonic()
                      if self.deadline is not None and not writing and not ignore_deadline
                      else call_timeout + 1)
            if budget <= 0:
                raise FirewalldDBusError("timeout")
            timeout = min(call_timeout, budget)
            if self.gio is not None:
                # Include bus acquisition in the deadline, not just the method call.
                cancellable = self.gio.Cancellable()
                timer = threading.Timer(timeout, cancellable.cancel)
                timer.daemon = True
                started = time.monotonic()
                timer.start()
                try:
                    connection = self.gio.bus_get_sync(self.gio.BusType.SYSTEM, cancellable)
                    remaining = int((timeout - (time.monotonic() - started)) * 1000)
                    if remaining <= 0:
                        raise FirewalldDBusError("timeout")
                    flags = self.gio.DBusCallFlags.NO_AUTO_START
                    if writing:
                        flags |= self.gio.DBusCallFlags.ALLOW_INTERACTIVE_AUTHORIZATION
                    reply = connection.call_sync(
                        destination, path, interface, method,
                        self.glib.Variant(signature, args), None,
                        flags, remaining, cancellable,
                    )
                finally:
                    timer.cancel()
                values = reply.unpack()
                return values[0] if values else None
            executable = gdbus_executable()
            if not executable:
                raise FirewalldDBusError("unavailable")
            argv = gdbus_argv(executable, destination, path, interface, method, timeout, args, writing)
            if self.runner is None:
                result = subprocess.run(  # noqa: S603 - fixed absolute executable and allowlisted methods; no shell
                    argv, capture_output=True, text=True, check=False,
                    stdin=subprocess.DEVNULL, timeout=min(call_timeout + 1, budget),
                )
            else:
                result = self.runner(argv, timeout=min(call_timeout + 1, budget))
            if getattr(result, "interrupted", False):
                # A read ended by a signal simply failed; a write stays as unknown as a time-out.
                raise FirewalldDBusError("timeout" if writing else "failed")
            if getattr(result, "timed_out", False):
                raise FirewalldDBusError("timeout")
            if self.runner is None and writing and result.returncode < 0:
                # subprocess.run sets no interrupted flag: a gdbus write killed by a signal is as unknown as a time-out.
                raise FirewalldDBusError("timeout")
            if result.returncode:
                raise _error(result.stderr, writing=writing)
            return parse_reply(result.stdout)
        except FirewalldDBusError:
            raise
        except subprocess.TimeoutExpired as error:
            raise FirewalldDBusError("timeout") from error
        except (ValueError, SyntaxError, TypeError, KeyError, RecursionError) as error:
            raise FirewalldDBusError("failed") from error
        except Exception as error:  # reraises - every failure becomes a FirewalldDBusError, none is swallowed.
            # GLib.Error is optional, so classify without importing it globally.
            if writing and cancellable is not None and cancellable.is_cancelled():
                raise FirewalldDBusError("timeout") from error
            raise _error(error, writing=writing) from error

    def get_default_zone(self):
        return self._call("getDefaultZone")

    def set_default_zone(self, zone):
        from .firewall import validate_not_open_zone
        return self._call("setDefaultZone", validate_not_open_zone(zone))

    def set_enabled(self, enabled):
        from .firewall import FirewallError
        # Only activation exists: the firewall is never switched off.
        if enabled is not True:
            raise FirewallError("firewall.action_invalid")
        return self._call("StartUnit", "firewalld.service", "replace")

    def get_active_zones(self):
        return self._call("getActiveZones")

    def change_zone_of_interface(self, zone, interface):
        from .firewall import validate_interface, validate_not_open_zone
        return self._call("changeZoneOfInterface", validate_not_open_zone(zone), validate_interface(interface))

    def get_zones(self):
        return self._call("getZones")

    def get_zone_settings(self, zone):
        return self._call("getZoneSettings2", zone)

    def get_services(self, zone):
        return self._call("getServices", zone)

    def query_port(self, zone, port, protocol):
        return self._call("queryPort", zone, port, protocol)

    @staticmethod
    def _port_args(zone, port, protocol):
        # Lazy import avoids the firewall/client module cycle.
        from .firewall import FirewallError, validate_firewalld_port_spec, validate_protocol, validate_zone  # noqa: I001 - one line: docs/DISENO-SELINUX-FIREWALL.md cites the lines below
        zone = validate_zone(zone)
        protocol = validate_protocol(protocol)
        if not isinstance(port, str):
            raise FirewallError("firewall.port_invalid")
        spec = validate_firewalld_port_spec(port + "/" + protocol)
        return zone, spec.rsplit("/", 1)[0], protocol

    def add_port(self, zone, port, protocol):
        return self._call("addPort", *self._port_args(zone, port, protocol), 0)

    def remove_port(self, zone, port, protocol):
        return self._call("removePort", *self._port_args(zone, port, protocol))

    @staticmethod
    def _service_args(zone, service):
        from .firewall import validate_firewalld_service, validate_zone
        return validate_zone(zone), validate_firewalld_service(service)

    def add_service(self, zone, service):
        return self._call("addService", *self._service_args(zone, service), 0)

    def remove_service(self, zone, service):
        return self._call("removeService", *self._service_args(zone, service))
