"""WireGuard profiles managed by NetworkManager."""

from collections import Counter
from contextlib import ExitStack
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import tempfile
from threading import Thread
import unicodedata


NMCLI = "/usr/bin/nmcli"
WG = "/usr/bin/wg"
FOOT = "/usr/bin/foot"
MAX_CONFIG_SIZE = 64 * 1024
MAX_NAME_SIZE = 255
CONFIG_NAME = re.compile(r"[A-Za-z0-9_.+-]{1,15}\.conf")
TERSE_FIELD = re.compile(r"(?:\\[:\\]|[^:\\])*")
OFFLINE_PROBE = ("--offline", "connection", "add", "type", "wireguard", "ifname", "wg-probe")


class VpnError(Exception):
    """An error identified by a translation key."""


def executable(path):
    return os.path.isfile(path) and os.access(path, os.X_OK)


def valid_name(name):
    return (
        isinstance(name, str) and bool(name.strip())
        and all(unicodedata.category(char) not in {"Cc", "Cf", "Cs", "Zl", "Zp"} for char in name)
        and len(name.encode("utf-8")) <= MAX_NAME_SIZE
    )


def _connection_rows(output):
    for line in output.split("\n"):
        fields = re.fullmatch(rf"({TERSE_FIELD.pattern}):({TERSE_FIELD.pattern}):({TERSE_FIELD.pattern})", line)
        if fields:
            yield tuple(re.sub(r"\\([:\\])", r"\1", field) for field in fields.groups())


def parse_connections(output):
    rows = list(_connection_rows(output))
    counts = Counter(name for name, _, _ in rows)
    return [
        {"name": name, "active": device not in ("", "--"), "actionable": counts[name] == 1}
        for name, kind, device in rows if kind == "wireguard" and valid_name(name)
    ]


def _nmcli(*arguments, capture=False, descriptors=()):
    return subprocess.run(  # noqa: S603 - fixed executable and separate argv
        [NMCLI, *arguments], check=False, stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE if capture else subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        env={**os.environ, "LC_ALL": "C"}, encoding="utf-8", errors="replace", timeout=18,
        pass_fds=descriptors,
    )


def wireguard_supported():
    """Check the local nmcli build without contacting the daemon."""
    try:
        return _nmcli(*OFFLINE_PROBE).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def _run_nmcli(*arguments, failure, capture=False, descriptors=()):
    try:
        result = _nmcli(*arguments, capture=capture, descriptors=descriptors)
    except FileNotFoundError:
        raise VpnError("vpn.nmcli_missing") from None
    except (OSError, subprocess.SubprocessError):
        raise VpnError(failure) from None
    if result.returncode == 8:
        raise VpnError("vpn.daemon_unavailable")
    if result.returncode:
        raise VpnError(failure)
    return result.stdout


def list_connections():
    output = _run_nmcli("-t", "-f", "NAME,TYPE,DEVICE", "connection", "show",
                        failure="vpn.list_failed", capture=True)
    return parse_connections(output)


def set_connection(action, name):
    if action not in {"up", "down"} or not valid_name(name):
        raise VpnError("vpn.invalid_name")
    # The explicit id selector treats a profile name as data, even if it starts with a dash.
    kind = _run_nmcli("-t", "-g", "connection.type", "connection", "show", "id", name,
                      failure="vpn.action_failed", capture=True)
    if kind.splitlines() != ["wireguard"]:
        raise VpnError("vpn.action_failed")
    _run_nmcli("--wait", "15", "connection", action, "id", name, failure="vpn.action_failed")


def _import_descriptor(descriptor, size, alias):
    # Transfer at most the validated size inside the kernel, even if the file grows.
    reader, writer = os.pipe()
    remaining = size

    def stream():
        nonlocal remaining
        try:
            while remaining:
                count = os.splice(descriptor, writer, remaining)
                if not count:
                    break
                remaining -= count
        except OSError:
            pass
        finally:
            os.close(writer)

    try:
        alias.symlink_to(f"/proc/self/fd/{reader}")
        pump = Thread(target=stream)
        pump.start()
    except (OSError, RuntimeError):
        os.close(reader)
        os.close(writer)
        raise VpnError("vpn.import_failed") from None
    try:
        _run_nmcli("connection", "import", "type", "wireguard", "file", str(alias),
                   failure="vpn.import_failed", descriptors=(reader,))
    finally:
        os.close(reader)
        pump.join()
    if remaining:
        raise VpnError("vpn.import_failed")


def import_config(source):
    if not isinstance(source, str) or not source or "\x00" in source:
        raise VpnError("vpn.invalid_file")
    path = Path(source)
    if not path.is_absolute() or ".." in path.parts or not CONFIG_NAME.fullmatch(path.name):
        raise VpnError("vpn.invalid_file")
    try:
        with ExitStack() as resources:
            flags = os.O_PATH | os.O_NOFOLLOW
            parent = os.open("/", flags | os.O_DIRECTORY)
            resources.callback(os.close, parent)
            for part in path.parts[1:-1]:
                parent = os.open(part, flags | os.O_DIRECTORY, dir_fd=parent)
                resources.callback(os.close, parent)
            descriptor = os.open(path.name, flags, dir_fd=parent)
            resources.callback(os.close, descriptor)
            info = os.fstat(descriptor)
            if not stat.S_ISREG(info.st_mode) or not 0 < info.st_size < MAX_CONFIG_SIZE:
                raise VpnError("vpn.invalid_file")

            input_fd = os.open(f"/proc/self/fd/{descriptor}", os.O_RDONLY)
            resources.callback(os.close, input_fd)
            # nmcli derives the interface name from the basename. The private directory
            # holds only an alias to the pipe, with no configuration bytes on disk.
            directory = resources.enter_context(tempfile.TemporaryDirectory(prefix="swayshell-vpn-"))
            _import_descriptor(input_fd, info.st_size, Path(directory) / path.name)
    except (OSError, ValueError):
        raise VpnError("vpn.invalid_file") from None


def snapshot(arguments):
    result = {"tunnels": [], "active": None, "message": "", "dependency": "", "installable": False}
    if not executable(NMCLI):
        result["dependency"] = "vpn.nmcli_missing"
    elif not wireguard_supported():
        result["dependency"] = "vpn.support_missing"
    if result["dependency"]:
        result["installable"] = executable(FOOT)
        return result

    if not executable(WG):
        result.update(dependency="vpn.tools_missing", installable=executable(FOOT))
    try:
        tunnels = list_connections()
    except VpnError as error:
        result["message"] = str(error)
        return result
    try:
        match arguments:
            case ["list"]:
                pass
            case ["up" | "down" as action, name]:
                if not any(tunnel["name"] == name and tunnel["actionable"] for tunnel in tunnels):
                    raise VpnError("vpn.invalid_name")
                set_connection(action, name)
                tunnels = list_connections()
            case ["import", source]:
                import_config(source)
                tunnels = list_connections()
            case _:
                raise VpnError("vpn.action_failed")
    except VpnError as error:
        result["message"] = str(error)
        if result["message"] in {"vpn.list_failed", "vpn.daemon_unavailable"}:
            return result
    result.update(tunnels=tunnels, active=any(tunnel["active"] for tunnel in tunnels))
    return result


if __name__ == "__main__":
    print(json.dumps(snapshot(sys.argv[1:])))
