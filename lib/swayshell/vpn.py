"""WireGuard profiles managed by NetworkManager."""

import errno
import json
import os
import re
import stat
import subprocess
import sys
import tempfile
import unicodedata
from collections import Counter
from contextlib import ExitStack, suppress
from pathlib import Path
from threading import Thread

# The panel runs this file as a script.
LIB_DIR = Path(__file__).resolve().parents[1]
if str(LIB_DIR) not in sys.path:
    sys.path.insert(0, str(LIB_DIR))

from swayshell.child_process import die_with_parent  # noqa: E402 - lib goes on sys.path first

NMCLI = "/usr/bin/nmcli"
WG = "/usr/bin/wg"
FOOT = "/usr/bin/foot"
MAX_CONFIG_SIZE = 64 * 1024
MAX_NAME_SIZE = 255
CONFIG_NAME = re.compile(r"[A-Za-z0-9_.+-]{1,15}\.conf")
MAX_DEVICE_SIZE = 15
# The kernel rule for interface names, which also keeps the name a single path component.
DEVICE_NAME = re.compile(r"[^/: \t\n\v\f\r\0]+")
SYS_NET = Path("/sys/class/net")
TERSE_FIELD = re.compile(r"(?:\\[:\\]|[^:\\])*")
UUID = r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}"
ADDED_UUID = re.compile(rf"\(({UUID})\) successfully added")
OFFLINE_PROBE = ("--offline", "connection", "add", "type", "wireguard", "ifname", "wg-probe")


class VpnError(Exception):
    """An error identified by one or more translation keys, separated by spaces."""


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


def received_traffic(device):
    """Whether the interface has received bytes: it exists before the peer ever answers."""
    if (not DEVICE_NAME.fullmatch(device) or device in {".", ".."}
            or len(device.encode("utf-8", "replace")) > MAX_DEVICE_SIZE):
        return False
    try:
        with open(SYS_NET / device / "statistics" / "rx_bytes", "rb") as counter:
            return int(counter.read(32)) > 0
    except (OSError, ValueError):
        return False


def parse_connections(output):
    rows = list(_connection_rows(output))
    counts = Counter(name for name, _, _ in rows)
    return [
        {"name": name, "kind": "wireguard", "active": device not in ("", "--"),
         "connected": device not in ("", "--") and received_traffic(device),
         "actionable": counts[name] == 1}
        for name, kind, device in rows if kind == "wireguard" and valid_name(name)
    ]


def _nmcli(*arguments, capture=False, descriptors=()):
    return subprocess.run(  # noqa: S603 - fixed executable and separate argv
        [NMCLI, *arguments], check=False, stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE if capture else subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        env={**os.environ, "LC_ALL": "C"}, encoding="utf-8", errors="replace", timeout=18,
        pass_fds=descriptors,
        preexec_fn=die_with_parent(),  # the only way to arm it; see die_with_parent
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


def _set_autoconnect(selector, value, enabled):
    _run_nmcli("connection", "modify", selector, value, "connection.autoconnect",
               "yes" if enabled else "no", failure="vpn.remember_failed")


def _delete_connection(name):
    failure = "vpn.delete_failed"
    # Deleting by UUID removes exactly the profile whose type was checked.
    found = _run_nmcli("-t", "-g", "connection.uuid", "connection", "show", "id", name,
                       failure=failure, capture=True).splitlines()
    if len(found) != 1 or not re.fullmatch(UUID, found[0]):
        raise VpnError(failure)
    uuid = found[0]
    kind = _run_nmcli("-t", "-g", "connection.type", "connection", "show", "uuid", uuid,
                      failure=failure, capture=True)
    if kind.splitlines() != ["wireguard"]:
        raise VpnError(failure)
    try:
        _run_nmcli("--wait", "15", "connection", "delete", "uuid", uuid, failure=failure)
    except VpnError:
        # nmcli can fail or time out after NetworkManager has already removed the profile.
        # If the list cannot be read, the failure of the deletion is the one to report.
        with suppress(VpnError):
            left = _run_nmcli("-t", "-g", "UUID", "connection", "show", failure=failure, capture=True)
            if uuid not in left.splitlines():
                return
        raise


def set_connection(action, name):
    if action not in {"up", "down", "delete"} or not valid_name(name):
        raise VpnError("vpn.invalid_name")
    # A deleted profile has no autoconnect left to store.
    if action == "delete":
        _delete_connection(name)
        return
    # The explicit id selector treats a profile name as data, even if it starts with a dash.
    kind = _run_nmcli("-t", "-g", "connection.type", "connection", "show", "id", name,
                      failure="vpn.action_failed", capture=True)
    if kind.splitlines() != ["wireguard"]:
        raise VpnError("vpn.action_failed")
    try:
        _run_nmcli("--wait", "15", "connection", action, "id", name, failure="vpn.action_failed")
    except VpnError:
        if action == "up":
            raise
        # "down" also fails on an inactive profile: the choice to keep it off still counts.
        _set_autoconnect("id", name, False)
        # If the list cannot be read either, the failure of "down" is the one to report.
        with suppress(VpnError):
            if not any(tunnel["name"] == name and tunnel["active"] for tunnel in list_connections()):
                return
        raise
    # NetworkManager connects autoconnect profiles at startup: store the last choice there.
    _set_autoconnect("id", name, action == "up")


def _wireguard_uuids(name=None):
    """The UUIDs of the WireGuard profiles, or only of those called `name`."""
    output = _run_nmcli("-t", "-g", "UUID,TYPE,NAME", "connection", "show",
                        failure="vpn.import_failed", capture=True)
    rows = (line.split(":", 2) + [""] for line in output.splitlines())
    return {row[0] for row in rows if row[1:2] == ["wireguard"] and name in (None, row[2])}


def _turn_off_new(existing, name, cause):
    """Turns off what a failed import may have left: nmcli adds the profile and activates it before it answers.

    nmcli calls the profile after the file, so only a new one called `name` can be this import's: those that other
    programs add meanwhile are left alone. With several of them none can be told apart: none is touched.
    `cause` is why the import failed: it stays first in what is reported.
    """
    new = set()
    failed = set()
    try:
        new = _wireguard_uuids(name) - existing
        if len(new) > 1:
            new = set()
            failed.add("vpn.action_failed")
    except VpnError:
        # What the import left cannot be known, so it cannot be disconnected either: say so.
        failed.add("vpn.action_failed")
    for uuid in sorted(new):
        try:
            _turn_off(uuid)
        except VpnError as error:
            if "vpn.remember_failed" in str(error).split():
                failed.add("vpn.remember_failed")
            # Only a failed save on its own means that the profile was disconnected.
            if str(error) != "vpn.remember_failed":
                failed.add("vpn.action_failed")
    if failed:
        # The import failed too: say so along with what could not be done about its profile.
        raise VpnError(" ".join([cause, *sorted(failed)]))


def _import_descriptor(descriptor, size, alias):
    existing = _wireguard_uuids()
    # Transfer at most the validated size, inside the kernel when the filesystem allows it, even if the file grows.
    reader, writer = os.pipe()
    remaining = size

    def stream():
        nonlocal remaining
        spliced = True
        try:
            while remaining:
                if spliced:
                    try:
                        count = os.splice(descriptor, writer, remaining)
                    except OSError as error:
                        if error.errno not in (errno.EINVAL, errno.ENOSYS):
                            raise
                        # Some filesystems (FUSE, portals) cannot splice: copy through memory.
                        spliced = False
                        continue
                else:
                    chunk = os.read(descriptor, min(remaining, 65536))
                    pending = memoryview(chunk)
                    while pending:
                        pending = pending[os.write(writer, pending):]
                    count = len(chunk)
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
        try:
            output = _run_nmcli("connection", "import", "type", "wireguard", "file", str(alias),
                                failure="vpn.import_failed", capture=True, descriptors=(reader,))
        finally:
            os.close(reader)
            pump.join()
    except VpnError as error:
        _turn_off_new(existing, alias.stem, str(error))
        raise
    if remaining:
        # The file shrank, but nmcli added a profile anyway: it must not stay connected.
        # What _keep_off could not do is reported too: without its UUID, that the choice could not be saved.
        try:
            _keep_off(output)
        except VpnError as error:
            raise VpnError(f"vpn.import_failed {error}") from error
        raise VpnError("vpn.import_failed")
    return output


def _keep_off(output):
    # NetworkManager adds imported profiles with autoconnect on and activates them at once.
    added = ADDED_UUID.search(output)
    if not added:
        raise VpnError("vpn.remember_failed")
    _turn_off(added[1])


def _turn_off(uuid):
    try:
        _set_autoconnect("uuid", uuid, False)
    except VpnError as unsaved:
        # It must not stay connected either way; if that fails too, both failures are reported.
        try:
            _disconnect(uuid)
        except VpnError as stuck:
            raise VpnError(" ".join(sorted({str(stuck), str(unsaved)}))) from stuck
        raise
    _disconnect(uuid)


def _disconnect(uuid):
    try:
        _run_nmcli("--wait", "15", "connection", "down", "uuid", uuid, failure="vpn.action_failed")
    except VpnError:
        # "down" also fails on an inactive profile: only one still active, or unknown, is a failure.
        with suppress(VpnError):
            active = _run_nmcli("-t", "-g", "UUID", "connection", "show", "--active",
                                failure="vpn.action_failed", capture=True)
            if uuid not in active.splitlines():
                return
        raise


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
            output = _import_descriptor(input_fd, info.st_size, Path(directory) / path.name)
    except (OSError, ValueError):
        raise VpnError("vpn.invalid_file") from None
    _keep_off(output)


def snapshot(arguments):
    result = {"tunnels": [], "active": None, "connected": None, "message": "", "dependency": "",
              "installable": False}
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
            case ["up" | "down" | "delete" as action, name]:
                target = next((tunnel for tunnel in tunnels
                               if tunnel["name"] == name and tunnel["actionable"]), None)
                if target is None:
                    raise VpnError("vpn.invalid_name")
                # Deleting never drops a live connection behind the user's back.
                if action == "delete" and target["active"]:
                    raise VpnError("vpn.delete_active")
                set_connection(action, name)
            case ["import", source]:
                import_config(source)
            case _:
                raise VpnError("vpn.action_failed")
    except VpnError as error:
        result["message"] = str(error)
    if arguments != ["list"]:
        # A failed action may still have changed the tunnel: read the real state again.
        try:
            tunnels = list_connections()
        except VpnError as error:
            result["message"] = result["message"] or str(error)
            return result
    result.update(tunnels=tunnels, active=any(tunnel["active"] for tunnel in tunnels),
                  connected=any(tunnel["connected"] for tunnel in tunnels))
    return result


if __name__ == "__main__":
    print(json.dumps(snapshot(sys.argv[1:])))
