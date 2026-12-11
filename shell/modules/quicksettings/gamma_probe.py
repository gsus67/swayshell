"""Check whether a Wayland output offers a gamma ramp, without setting one."""

import os
from pathlib import Path
import socket
import struct


GAMMA_MANAGER = b"zwlr_gamma_control_manager_v1"
OUTPUT = b"wl_output"


def words(*values):
    return struct.pack(f"={len(values)}I", *values)


class Registry:
    """The Wayland display, registry and sync requests used by the probe."""

    def __init__(self, client, reader):
        self.client = client
        self.reader = reader
        self.next_id = 2  # The display is object 1.
        self.id = self.create(1, 1)  # wl_display.get_registry

    def send(self, obj, opcode, payload=b""):
        header = words(obj, ((len(payload) + 8) << 16) | opcode)
        self.client.sendall(header + payload)

    def create(self, obj, opcode, before=b"", after=b""):
        new_id = self.next_id
        self.next_id += 1
        self.send(obj, opcode, before + words(new_id) + after)
        return new_id

    def bind(self, name, interface):
        # Registry bind takes an interface string and a version before the new ID.
        length = len(interface) + 1
        padded = interface.ljust((length + 3) & ~3, b"\0")
        return self.create(self.id, 0, words(name, length) + padded + words(1))

    def events(self):
        done = self.create(1, 0)  # wl_display.sync
        for _ in range(4096):
            obj, header = struct.unpack("=II", self.reader.read(8))
            size, opcode = header >> 16, header & 0xFFFF
            if size < 8 or size % 4:
                raise ValueError("invalid Wayland message")
            payload = self.reader.read(size - 8)
            if len(payload) != size - 8 or (obj == 1 and opcode == 0):
                raise ValueError("incomplete Wayland message or display error")
            if obj == done and opcode == 0:
                return
            yield obj, opcode, payload
        raise ValueError("too many Wayland events")


def supports_gamma(registry):
    manager = None
    outputs = []
    for obj, opcode, payload in registry.events():
        if obj != registry.id or opcode != 0:
            continue
        name, length = struct.unpack_from("=II", payload)
        interface = payload[8:8 + length]
        if interface == GAMMA_MANAGER + b"\0":
            manager = name
        elif interface == OUTPUT + b"\0" and len(outputs) < 64:
            outputs.append(name)
    if manager is None or not outputs:
        return False

    manager = registry.bind(manager, GAMMA_MANAGER)
    controls = set()
    for name in outputs:
        output = registry.bind(name, OUTPUT)
        # get_gamma_control returns a new control, then takes the output object.
        controls.add(registry.create(manager, 0, after=words(output)))
    supported = set()
    for obj, opcode, payload in registry.events():
        if obj in controls and opcode == 0 and struct.unpack("=I", payload)[0] > 0:
            supported.add(obj)
        elif obj in controls and opcode == 1:
            supported.discard(obj)
    for obj in sorted(controls):
        registry.send(obj, 1)  # destroy, releasing control before starting Night Light
    for _ in registry.events():
        pass
    return bool(supported)


def main():
    display = Path(os.environ.get("WAYLAND_DISPLAY") or "wayland-0")
    if not display.is_absolute():
        runtime = Path(os.environ.get("XDG_RUNTIME_DIR", ""))
        if not runtime.is_absolute():
            return 1
        display = runtime / display
    try:
        with socket.socket(socket.AF_UNIX) as client:
            client.settimeout(1)
            client.connect(str(display))
            with client.makefile("rb") as reader:
                return 0 if supports_gamma(Registry(client, reader)) else 1
    except (OSError, ValueError, struct.error):
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
