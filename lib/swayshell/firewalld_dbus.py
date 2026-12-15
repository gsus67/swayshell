"""Read-only firewalld system-bus client; no authentication or mutation calls."""

import ast
import math
import os
import re
import subprocess
import threading
import time

BUS_NAME = "org.fedoraproject.FirewallD1"
OBJECT_PATH = "/org/fedoraproject/FirewallD1"
ZONE_INTERFACE = BUS_NAME + ".zone"
GDBUS_PATHS = ("/usr/bin/gdbus", "/bin/gdbus")
# Method names, interfaces and signatures are never supplied by callers.
METHODS = {
    "getDefaultZone": (BUS_NAME, "()"),
    "getActiveZones": (ZONE_INTERFACE, "()"),
    "getZones": (ZONE_INTERFACE, "()"),
    "getZoneSettings2": (ZONE_INTERFACE, "(s)"),
    "getServices": (ZONE_INTERFACE, "(s)"),
    "queryPort": (ZONE_INTERFACE, "(sss)"),
}


class FirewalldDBusError(ValueError):
    """A stable error category with a human-readable, non-remote message."""

    def __init__(self, kind):
        self.kind = kind
        super().__init__({
            "unavailable": "firewalld D-Bus service is unavailable",
            "denied": "Permission denied reading firewalld over D-Bus",
            "timeout": "Timeout reading firewalld over D-Bus",
            "failed": "Invalid or failed firewalld D-Bus read",
        }[kind])


def _error(error):
    text = str(error).lower()
    if any(word in text for word in ("accessdenied", "notauthorized", "permission denied", "not authorized", "not_authorized")):
        return FirewalldDBusError("denied")
    if any(word in text for word in ("timeout", "timed out", "noreply", "cancelled")):
        return FirewalldDBusError("timeout")
    if any(word in text for word in ("serviceunknown", "namehasnoowner", "not provided", "could not connect", "no such file")):
        return FirewalldDBusError("unavailable")
    return FirewalldDBusError("failed")


# gdbus prints GVariant, not JSON. Parse only its data grammar, never execute it.
_TOKEN = re.compile(r"\s*(\"(?:\\.|[^\"\\])*\"|'(?:\\.|[^'\\])*'|@[a-zA-Z0-9{}()]+|[A-Za-z][A-Za-z0-9]*|-?[0-9]+|[{}\[\]()<>,:])")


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
        if lexeme.startswith("@") or lexeme in {"byte", "int16", "uint16", "int32", "uint32", "int64", "uint64"}:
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
        if lexeme in {"true", "false"}:
            return lexeme == "true"
        if re.fullmatch(r"-?[0-9]+", lexeme):
            return int(lexeme)
        raise ValueError("Invalid value")

    result = value()
    if index != len(lexemes) or not isinstance(result, list) or len(result) != 1:
        raise ValueError("Invalid method reply")
    return result[0]


class FirewalldClient:
    def __init__(self, *, runner=None, timeout=3, use_gio=True):
        self.runner = runner
        self.timeout = timeout
        self.deadline = None
        self.gio = self.glib = None
        if use_gio:
            try:
                from gi.repository import Gio, GLib
                self.gio, self.glib = Gio, GLib
            except (ImportError, ValueError):
                pass

    def _call(self, method, *args):
        interface, signature = METHODS[method]
        if any(not isinstance(arg, str) or len(arg) > 128 or "\x00" in arg for arg in args):
            raise FirewalldDBusError("failed")
        try:
            budget = self.deadline - time.monotonic() if self.deadline is not None else self.timeout + 1
            if budget <= 0:
                raise FirewalldDBusError("timeout")
            timeout = min(self.timeout, budget)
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
                    reply = connection.call_sync(
                        BUS_NAME, OBJECT_PATH, interface, method,
                        self.glib.Variant(signature, args), None,
                        self.gio.DBusCallFlags.NO_AUTO_START, remaining, cancellable,
                    )
                finally:
                    timer.cancel()
                return reply.unpack()[0]
            executable = next((path for path in GDBUS_PATHS if os.path.isfile(path) and os.access(path, os.X_OK)), "")
            if not executable:
                raise FirewalldDBusError("unavailable")
            argv = [executable, "call", "--system", "--dest", BUS_NAME,
                    "--object-path", OBJECT_PATH, "--method", interface + "." + method,
                    "--timeout", str(math.ceil(timeout)), *[repr(arg) for arg in args]]
            if self.runner is None:
                result = subprocess.run(  # noqa: S603 - fixed absolute executable and allowlisted methods; no shell
                    argv, capture_output=True, text=True, check=False,
                    stdin=subprocess.DEVNULL, timeout=min(self.timeout + 1, budget),
                )
            else:
                result = self.runner(argv, timeout=min(self.timeout + 1, budget))
            if result.returncode == -1:
                raise FirewalldDBusError("timeout")
            if result.returncode:
                raise _error(result.stderr)
            return parse_reply(result.stdout)
        except FirewalldDBusError:
            raise
        except subprocess.TimeoutExpired as error:
            raise FirewalldDBusError("timeout") from error
        except (ValueError, SyntaxError, TypeError, KeyError, RecursionError) as error:
            raise FirewalldDBusError("failed") from error
        except Exception as error:
            # GLib.Error is optional, so classify without importing it globally.
            raise _error(error) from error

    def get_default_zone(self):
        return self._call("getDefaultZone")

    def get_active_zones(self):
        return self._call("getActiveZones")

    def get_zones(self):
        return self._call("getZones")

    def get_zone_settings(self, zone):
        return self._call("getZoneSettings2", zone)

    def get_services(self, zone):
        return self._call("getServices", zone)

    def query_port(self, zone, port, protocol):
        return self._call("queryPort", zone, port, protocol)
