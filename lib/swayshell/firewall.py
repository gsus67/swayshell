"""Firewall backend detection, strict validation, argv construction and output parsing.

Supports firewalld (firewall-cmd) and ufw without invoking a shell or storing credentials.
Read operations avoid root privileges whenever possible. Firewalld runtime, zone and
service state writes use D-Bus/Polkit; other writes use validated pkexec arguments.
"""

import contextlib
import hashlib
import ipaddress
import os
import re
import shlex
import stat
import subprocess
import time
import unicodedata
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path

from . import firewalld_dbus as _dbus
from . import privileged_unit
from .child_process import die_with_parent
from .firewalld_dbus import FirewalldClient, FirewalldDBusError

FIREWALL_CMD_PATHS = (
    "/usr/bin/firewall-cmd",
    "/usr/sbin/firewall-cmd",
    "/bin/firewall-cmd",
    "/sbin/firewall-cmd",
)
UFW_PATHS = (
    "/usr/bin/ufw",
    "/usr/sbin/ufw",
    "/bin/ufw",
    "/sbin/ufw",
)
PKEXEC_PATHS = ("/usr/bin/pkexec",)
SYSTEMCTL_PATHS = ("/usr/bin/systemctl", "/bin/systemctl")
SYSTEMD_RUN_PATHS = ("/usr/bin/systemd-run",)
ENV_PATH = "/usr/bin/env"
# What fixes the language of a command: ufw (Python) reads LANGUAGE before LC_ALL and pkexec keeps it, so an empty
# LANGUAGE is part of the set. The same assignments go in the env prefix and, with --setenv=, in the unit.
LANGUAGE_ENV = ("LC_ALL=C", "LANG=C", "LANGUAGE=")
FOOT_PATHS = ("/usr/bin/foot",)
SS_PATHS = ("/usr/bin/ss", "/usr/sbin/ss")
JOURNALCTL_PATHS = ("/usr/bin/journalctl",)
WRITE_TIMEOUT_SECONDS = 60
KILL_WAIT_SECONDS = 2  # reaping a killed child; one that refused the signal is left behind
# A read of firewalld that may ask Polkit for the password (#294): the time to type it, like a write.
READ_PRIVILEGED_TIMEOUT_SECONDS = 45
DBUS_READ_SECONDS = 8  # all the D-Bus calls of one status read that asks nothing
DBUS_READ_PRIVILEGED_SECONDS = READ_PRIVILEGED_TIMEOUT_SECONDS  # the same read when it may ask for the password

BACKENDS = ("firewalld", "ufw")
PROTOCOLS = ("tcp", "udp")
UFW_DIRECTIONS = ("incoming", "outgoing")
UFW_POLICIES = ("allow", "deny", "reject")
UFW_RULE_ACTIONS = ("allow", "deny", "reject", "limit")
UFW_RULE_DIRECTIONS = ("in", "out")
# What a zone does with the traffic no rule covers when it keeps filtering (firewalld never reports another one).
FILTERING_TARGETS = ("DEFAULT", "DROP", "REJECT", "%%REJECT%%")

UFW_CONF_PATH = Path("/etc/ufw/ufw.conf")
UFW_DEFAULT_PATH = Path("/etc/default/ufw")
FIREWALLD_VENDOR_DIR = Path("/usr/lib/firewalld/zones")
FIREWALLD_CONFIG_DIR = Path("/etc/firewalld/zones")
PROC_STATUS_PATH = Path("/proc/self/status")
SYS_CLASS_NET_DIR = Path("/sys/class/net")

SINGLE_PORT_RE = re.compile(r"[1-9][0-9]{0,4}", re.ASCII)
PORT_RANGE_RE = re.compile(r"([1-9][0-9]{0,4})[-:]([1-9][0-9]{0,4})", re.ASCII)
FIREWALLD_PORT_RE = re.compile(r"([1-9][0-9]{0,4})(?:-([1-9][0-9]{0,4}))?/(tcp|udp|sctp|dccp)", re.ASCII)
UFW_TARGET_RE = re.compile(r"([1-9][0-9]{0,4})(?::([1-9][0-9]{0,4}))?(?:/(tcp|udp))?", re.ASCII)
SERVICE_NAME_RE = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}", re.ASCII)
ZONE_NAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}", re.ASCII)
HEADER_ANNOTATION_RE = re.compile(r"(\S*[^\s:])\s+\((?:default|active)(?:, (?:default|active))*\)")
CONTROL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f-\x9f]")
# Kernel names have at most 15 bytes. "+" (a firewalld wildcard), "/", ":" and spaces are refused.
INTERFACE_NAME_RE = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.@-]{0,14}", re.ASCII)

UFW_RULE_LINE_RE = re.compile(
    r"^(?:\[\s*[0-9]+\s*\]\s+)?"
    r"(?P<to>.+?)\s+"
    r"(?P<action>ALLOW|DENY|REJECT|LIMIT)"
    r"(?:\s+(?P<direction>IN|OUT|FWD)\s+|\s{2,})"
    r"(?P<source>.+)$",
    re.ASCII,
)
# The other lines `ufw status` prints above its table (the status and default lines are parsed).
UFW_PREAMBLE_RE = re.compile(
    r"(?:logging|registro|new profiles|perfiles nuevos|nuevos perfiles)\s*:"
    r"|(?:to\s+action\s+from|hasta\s+acci[oó]n\s+desde)$",
    re.IGNORECASE,
)
UFW_DEFAULT_IN_RE = re.compile(r"\b(allow|deny|reject)\s*\((?:incoming|entrante)\)", re.IGNORECASE)
UFW_DEFAULT_OUT_RE = re.compile(r"\b(allow|deny|reject)\s*\((?:outgoing|saliente)\)", re.IGNORECASE)
UFW_DEFAULT_ROUTED_RE = re.compile(r"\b(allow|deny|reject|disabled)\s*\((?:routed|enrutado)\)", re.IGNORECASE)
UFW_DEFAULT_PART_RE = re.compile(
    r"(?:allow|deny|reject)\s*\((?:incoming|entrante|outgoing|saliente)\)"
    r"|(?:allow|deny|reject|disabled)\s*\((?:routed|enrutado)\)", re.IGNORECASE)
UFW_STATES = {"active": True, "activo": True, "inactive": False, "inactivo": False}
# Keys that follow a zone name in the listing of active zones.
FIREWALLD_BINDING_KEYS = ("interfaces", "sources")
FIREWALLD_LIST_KINDS = {
    "interfaces": "interface", "sources": "source", "protocols": "protocol",
    "forward-ports": "forward-port", "source-ports": "source-port", "icmp-blocks": "icmp-block",
}
FIREWALLD_FLAG_KINDS = ("forward", "masquerade", "icmp-block-inversion")
# Shown only when they differ from the default, 0.
FIREWALLD_PRIORITY_KINDS = ("ingress-priority", "egress-priority")
# They describe the zone and are not settings.
FIREWALLD_METADATA_KEYS = ("summary", "description", "short", "version")
# Longest text read for one field. A longer one is cut with an ellipsis and marked "truncated".
READ_LIMIT = 2048

UFW_FILE_POLICY_MAP = {
    "ACCEPT": "allow",
    "DROP": "deny",
    "REJECT": "reject",
}

# "ports" is everything the firewalld service of that name opens (/usr/lib/firewalld/services), and what the window
# shows. "destination" limits those ports to those addresses. "ufw" is the one ufw rule that opens the very same ports
# from anywhere, or None when no single rule does: Samba and Syncthing mix protocols and mDNS is limited to a
# destination, so ufw offers them no shortcut (the ports are added by hand there).
COMMON_SERVICES = (
    {"id": "ssh", "label": "SSH", "ports": ("22/tcp",), "firewalld": "ssh", "ufw": "22/tcp"},
    {"id": "wireguard", "label": "WireGuard", "ports": ("51820/udp",), "firewalld": "wireguard", "ufw": "51820/udp"},
    {"id": "http", "label": "HTTP", "ports": ("80/tcp",), "firewalld": "http", "ufw": "80/tcp"},
    {"id": "https", "label": "HTTPS", "ports": ("443/tcp",), "firewalld": "https", "ufw": "443/tcp"},
    {"id": "dns", "label": "DNS", "ports": ("53/tcp", "53/udp"), "firewalld": "dns", "ufw": "53"},
    {"id": "mdns", "label": "mDNS", "ports": ("5353/udp",), "destination": ("224.0.0.251", "ff02::fb"),
     "firewalld": "mdns", "ufw": None},
    {"id": "ftp", "label": "FTP", "ports": ("21/tcp",), "firewalld": "ftp", "ufw": "21/tcp"},
    {"id": "smtp", "label": "SMTP", "ports": ("25/tcp",), "firewalld": "smtp", "ufw": "25/tcp"},
    {"id": "samba", "label": "Samba", "ports": ("137/udp", "138/udp", "139/tcp", "445/tcp"),
     "firewalld": "samba", "ufw": None},
    {"id": "vnc-server", "label": "VNC", "ports": ("5900-5903/tcp",), "firewalld": "vnc-server",
     "ufw": "5900:5903/tcp"},
    {"id": "syncthing", "label": "Syncthing", "ports": ("22000/tcp", "22000/udp", "21027/udp"),
     "firewalld": "syncthing", "ufw": None},
)
COMMON_SERVICES_BY_ID = {entry["id"]: entry for entry in COMMON_SERVICES}

SESSION_ENV_KEYS = (
    "DISPLAY",
    "WAYLAND_DISPLAY",
    "XAUTHORITY",
    "XDG_RUNTIME_DIR",
    "DBUS_SESSION_BUS_ADDRESS",
    "XDG_SESSION_ID",
    "XDG_SESSION_TYPE",
    "XDG_CURRENT_DESKTOP",
    "SWAYSOCK",
)

AUTH_REQUIRED_MARKERS = (
    "need to be root",
    "must be root",
    "authorization failed",
    "not authorized",
    "permission denied",
    "accessdenied",
    "authentication is required",
)

POLKIT_AGENT_MISSING_MARKERS = (
    "no authentication agent found",
    "no polkit authentication agent",
    "error starting text authentication agent",
    "failed to start authentication agent",
    "error opening current controlling terminal",
    "unable to open controlling terminal",
    "no controlling tty",
    "cannot open /dev/tty",
)


class FirewallError(ValueError):
    """Validation or execution error identified by an i18n message key."""


@dataclass(frozen=True)
class CommandResult:
    returncode: int
    stdout: str = ""
    stderr: str = ""
    os_error: bool = False
    timed_out: bool = False
    interrupted: bool = False  # a signal or a read error cut it off: what it did is unknown


def available(path):
    return os.path.isfile(path) and os.access(path, os.X_OK)


def first_executable(paths, exists=available):
    for candidate in paths:
        if exists(candidate):
            return candidate
    return ""


def detect_binaries(exists=available):
    return {
        "firewall_cmd": first_executable(FIREWALL_CMD_PATHS, exists),
        "ufw": first_executable(UFW_PATHS, exists),
        "pkexec": first_executable(PKEXEC_PATHS, exists),
        "systemctl": first_executable(SYSTEMCTL_PATHS, exists),
        "systemd_run": first_executable(SYSTEMD_RUN_PATHS, exists),
        "foot": first_executable(FOOT_PATHS, exists),
    }


def suggest_install_command():
    return "sudo dnf install firewalld && sudo systemctl enable --now firewalld"


def sanitize_text(value, limit=120):
    if not isinstance(value, str):
        return ""
    # Terminal escapes go first, with their payload: dropping only the ESC byte would leave "[31m" or an OSC title
    # on screen. Then every invisible character goes (bidirectional controls, zero-width and format characters,
    # line and paragraph separators), which can make a rule read differently from what it is. No length cut before
    # this: with limit=None the caller is the one that reports a cut, so no text may vanish unseen. The one thing
    # that takes the rest of a field without a length cut is a string command that never ends: _read_text marks
    # that field as cut (see _swallows_the_rest).
    cleaned = _drop_controls(_strip_terminal_sequences(value, None)).strip()
    return cleaned[:limit]


def _failure_detail(result):
    """What a failed command said, on one line; empty when we have no output of its own.

    A timeout (`timed_out`) and a command that could not start (`os_error`, whose text is
    Python's English OSError message with a path) are ours, not the command's. A -1 return
    code alone is not a timeout: a process killed by SIGHUP also gives -1 and its output is real.
    """
    if result.timed_out or result.os_error:
        return ""
    # What a stream says is what is left once its escapes and controls are gone: a stderr with only an escape
    # sequence or a control character says nothing, so stdout then gives the cause.
    for stream in (result.stderr, result.stdout):
        said = _clean_output(stream)
        if said:
            return said
    return ""


def _clean_output(value):
    """One stream of a command on one line, without escapes, controls or invisible characters."""
    if not isinstance(value, str):
        return ""
    # Escapes go before the whitespace is collapsed: joining first would turn "ESC, newline, x" into the escape
    # "ESC space x" and eat real text. Removing format characters can leave runs of spaces: collapse again.
    stripped = _strip_terminal_sequences(value)
    return " ".join(_drop_controls(" ".join(stripped.split())).split())[:140].strip()


def _read_text(value):
    """A field that was read, and whether it had to be cut.

    A field that is too long ends in an ellipsis; one that an unterminated string swallowed is marked without it.
    """
    cleaned = sanitize_text(value, None)
    # An OSC/DCS/APC string that never ends drops the rest of the field: that is a cut too, and it is marked.
    swallowed = isinstance(value, str) and _swallows_the_rest(value)
    if len(cleaned) <= READ_LIMIT:
        return cleaned, swallowed
    return cleaned[:READ_LIMIT - 1] + "\u2026", True


def _id_part(original, joined=False):
    """A field as part of a rule id: itself when it has nothing to clean, else a digest of the original.

    The id must not carry escapes or invisible characters, and two fields that differ only in them must not
    share one. A field that starts with the digest marker is digested too, so no literal field can pass for
    the digest of another. With `joined`, the field sits before another one in an id joined with ":": one that
    holds a ":" (an IPv6 address or a port range such as "1000:2000/tcp") is digested too, so the join cannot
    read two ways ("2001:db8::1" + "2" and "2001:db8::1:2" would give the same id).
    """
    if (not original.startswith("~") and original == sanitize_text(original, None)
            and not (joined and ":" in original)):
        return original
    return "~" + _digest(original)[:16]


def _cut_mark(cut):
    return {"truncated": True} if cut else {}


def _check_port_number(text):
    number = int(text)
    if not 1 <= number <= 65535:
        raise FirewallError("firewall.port_invalid")
    return number


def validate_protocol(protocol):
    if not isinstance(protocol, str) or not protocol.isascii() or protocol != protocol.strip():
        raise FirewallError("firewall.protocol_invalid")
    lowered = protocol.lower()
    if lowered not in PROTOCOLS:
        raise FirewallError("firewall.protocol_invalid")
    return lowered


def validate_port_input(value):
    if not isinstance(value, str):
        raise FirewallError("firewall.port_invalid")
    single = SINGLE_PORT_RE.fullmatch(value)
    if single:
        return (_check_port_number(single.group(0)), None)
    ranged = PORT_RANGE_RE.fullmatch(value)
    if ranged:
        start = _check_port_number(ranged.group(1))
        end = _check_port_number(ranged.group(2))
        if start >= end:
            raise FirewallError("firewall.port_invalid")
        return (start, end)
    raise FirewallError("firewall.port_invalid")


def format_port_spec(backend, port_value, protocol):
    if backend not in BACKENDS:
        raise FirewallError("firewall.backend_unsupported")
    start, end = validate_port_input(port_value)
    proto = validate_protocol(protocol)
    if end is None:
        return "".join((str(start), "/", proto))
    separator = "-" if backend == "firewalld" else ":"
    return "".join((str(start), separator, str(end), "/", proto))


def validate_firewalld_port_spec(spec):
    if not isinstance(spec, str):
        raise FirewallError("firewall.port_invalid")
    match = FIREWALLD_PORT_RE.fullmatch(spec)
    if not match:
        raise FirewallError("firewall.port_invalid")
    start = _check_port_number(match.group(1))
    end_text = match.group(2)
    if end_text is not None:
        end = _check_port_number(end_text)
        if start >= end:
            raise FirewallError("firewall.port_invalid")
    return spec


def validate_ufw_target(target):
    if not isinstance(target, str):
        raise FirewallError("firewall.port_invalid")
    match = UFW_TARGET_RE.fullmatch(target)
    if not match:
        raise FirewallError("firewall.port_invalid")
    start = _check_port_number(match.group(1))
    end_text = match.group(2)
    proto = match.group(3)
    if end_text is not None:
        end = _check_port_number(end_text)
        if start >= end or proto is None:
            raise FirewallError("firewall.port_invalid")
    return target


def validate_common_service(service):
    if not isinstance(service, str) or service not in COMMON_SERVICES_BY_ID:
        raise FirewallError("firewall.service_invalid")
    return COMMON_SERVICES_BY_ID[service]


def validate_firewalld_service(service):
    if not isinstance(service, str) or not SERVICE_NAME_RE.fullmatch(service):
        raise FirewallError("firewall.service_invalid")
    return service


def validate_zone(zone):
    if not isinstance(zone, str) or ".." in zone or not ZONE_NAME_RE.fullmatch(zone):
        raise FirewallError("firewall.zone_invalid")
    return zone


def validate_not_open_zone(zone):
    """A zone name that is not "trusted" (the zone that accepts everything), for the layers that know no target."""
    zone = validate_zone(zone)
    if zone == "trusted":
        raise FirewallError("firewall.zone_open_refused")
    return zone


# The words that restrict a rich rule to some traffic: a rule that has none of them applies to all of it.
RICH_RULE_CONDITIONS = frozenset((
    "service", "port", "protocol", "source", "destination", "icmp-block", "icmp-type", "forward-port",
    "source-port", "masquerade",
    # The attributes of those elements.
    "name", "address", "mac", "ipset", "invert", "NOT", "not", "to-port", "to-addr"))
# The words of the log and audit of a rich rule, which restrict nothing. They go before the action.
RICH_RULE_NEUTRAL = frozenset((
    "log", "nflog", "audit", "prefix", "level", "group", "queue-size", "limit", "value", "burst"))
# The words of a limit: after the action, they restrict the action itself.
RICH_RULE_LIMIT = frozenset(("limit", "value", "burst"))
# The protocols that reach no service of the computer: the only ones whose accept leaves the zone filtering.
RICH_RULE_NARROW_PROTOCOLS = frozenset(("ah", "esp", "gre", "icmp", "icmpv6", "igmp", "ipv6-icmp"))
# The most (protocol, port) pairs the accepts restricted only by port may open in total: beyond it, the zone is open.
RICH_RULE_MAX_PORTS = 1024


def _rich_rule_ports(value):
    """The ports a port="..." attribute names; empty when it cannot be read."""
    try:
        start, end = validate_port_input(value)
    except FirewallError:
        return range(0)
    return range(start, (start if end is None else end) + 1)


def _rich_rule_narrows(element, word, value):
    """Whether this attribute of an element, by its value, leaves traffic out. When in doubt it does not."""
    if element in {"source", "destination"}:
        if word == "address":
            try:
                return ipaddress.ip_network(value, strict=False).prefixlen > 0
            except ValueError:
                return False
        return word in {"mac", "ipset"} and bool(value)
    if element in {"service", "icmp-type"}:
        return word == "name" and bool(value)
    if element == "port" and word == "port":
        return 0 < len(_rich_rule_ports(value)) <= RICH_RULE_MAX_PORTS
    return element == "protocol" and word == "value" and value in RICH_RULE_NARROW_PROTOCOLS


def _rich_rule_parts(rule):
    """(priority, action, has family, has conditions, narrowed by traffic, narrowed by address, ports, networks,
    protocol) of one rich rule; None when it cannot be read.

    `ports` are those the rule names and `networks` the addresses that narrow it, to add each up with those of other
    rules.
    """
    try:
        tokens = shlex.split(rule) if isinstance(rule, str) else []
    except ValueError:
        return None
    if not tokens or tokens[0] != "rule":
        return None
    priority = 0
    action = ""
    family = False
    conditional = False
    element = ""
    inverted = False
    by_address = False
    by_traffic = False
    port = {}
    networks = []
    for token in tokens[1:]:
        word, separator, value = token.partition("=")
        if word == "priority" and re.fullmatch(r"-?[0-9]{1,5}", value):
            priority = int(value)
        elif word == "family" and value in {"ipv4", "ipv6"}:
            family = True
        elif token in {"accept", "reject", "drop", "mark"} and not action:
            action = token
            element = ""
        elif element == "protocol" and word == "value":
            by_traffic = by_traffic or _rich_rule_narrows(element, word, value)
        elif (word == "type" and action == "reject") or (word == "set" and action == "mark"):
            continue
        elif word in RICH_RULE_CONDITIONS:
            conditional = True
            if word in {"NOT", "not", "invert"}:
                inverted = True
            elif not separator:
                element = word
            elif element in {"source", "destination"}:
                if _rich_rule_narrows(element, word, value):
                    by_address = True
                    if word == "address":
                        networks.append(ipaddress.ip_network(value, strict=False))
            else:
                if element == "port":
                    port[word] = value
                by_traffic = by_traffic or _rich_rule_narrows(element, word, value)
        elif not action and word in RICH_RULE_NEUTRAL:
            element = ""
        elif action and word in RICH_RULE_LIMIT:
            # A rate-limited reject or drop lets the rest through; a limited accept still accepts.
            conditional = conditional or action in {"reject", "drop"}
        else:
            # Not understood: the whole list is not recognized.
            return None
    by_address = by_address and not inverted  # An inverted address accepts everything but what it names.
    ports, protocol = _rich_rule_ports(port.get("port", "")), port.get("protocol", "")
    return priority, action, family, conditional, by_traffic, by_address, ports, networks, protocol


def _covers_a_whole_family(networks):
    """Whether these networks add up to every IPv4 address or every IPv6 one."""
    networks = list(networks)
    return any(merged.prefixlen == 0
               for version in (4, 6)
               for merged in ipaddress.collapse_addresses(n for n in networks if n.version == version))


def rich_rules_reject_the_rest(rules):
    """Whether the rich rules of a zone end in a reject or drop that covers all the traffic nothing else allows.

    The zones firewalld has for shared connections (nm-shared, libvirt) have the target ACCEPT and one last rule
    ``rule priority="32767" reject``: they filter what reaches the computer. Only that pattern is recognized: a
    reject or drop without conditions (no family, address, service, port or rate limit), and no accept evaluated
    before it unless its conditions, by their values, leave traffic out (see _rich_rule_narrows: a /0 address, an
    inverted one or a whole protocol such as tcp do not). The ports opened by the accepts that nothing but the port
    restricts are added up by protocol: over RICH_RULE_MAX_PORTS leaves the zone open. The addresses of the accepts
    are added up too: those that nothing but the address restricts leave the zone open when together they are every
    IPv4 or IPv6 address, and when those of the accepts with ports are, alone or with the former, their ports count as
    opened to everyone. A list that cannot be read in full is not recognized: it fails closed.
    """
    if not isinstance(rules, (list, tuple)):
        return False
    rejects = []
    accepts = []
    address_accepts = []
    port_accepts = []
    for rule in rules:
        parts = _rich_rule_parts(rule)
        if parts is None:
            return False
        priority, action, family, conditional, by_traffic, by_address, ports, networks, protocol = parts
        if action in {"reject", "drop"} and not family and not conditional:
            rejects.append(priority)
        elif action != "accept":
            continue
        elif not by_traffic and not by_address:
            accepts.append(priority)
        elif not by_traffic:
            address_accepts.append((priority, networks))
        elif ports:
            # None: the ports are open to any address.
            port_accepts.append((priority, (protocol, ports), networks if by_address else None))
    if not rejects:
        return False
    first = min(rejects)
    # Only at priority 0 does firewalld evaluate what denies before what allows; at any other equal priority the
    # accept goes first.

    def after_the_reject(priority):
        return priority > first or priority == first == 0

    allowed = [n for priority, networks in address_accepts if not after_the_reject(priority) for n in networks]
    if _covers_a_whole_family(allowed):
        return False
    before = [(ports, networks) for priority, ports, networks in port_accepts if not after_the_reject(priority)]
    everyone = _covers_a_whole_family([*allowed, *(n for _, networks in before for n in networks or ())])
    opened = set()
    for (protocol, ports), networks in before:
        if networks is None or (everyone and networks):
            opened.update((protocol, number) for number in ports)
    return len(opened) <= RICH_RULE_MAX_PORTS and all(map(after_the_reject, accepts))


def validate_filtering_zone(zone, target, rejects_rest=False):
    """A zone the default zone or an interface may be given: one that keeps filtering incoming traffic.

    The "trusted" zone and a zone whose target is ACCEPT accept everything, which is the same as having no
    firewall (#150, #467), unless a last rule rejects the rest (`rejects_rest`, see rich_rules_reject_the_rest:
    the zones of the shared connections of NetworkManager and of libvirt). `target` is the one firewalld reports
    for the zone in execution (see read_filtering_zone). It fails closed: a target that is not a known filtering
    one (it could not be read or is something else) is refused too.
    """
    zone = validate_not_open_zone(zone)
    value = target.strip().upper() if isinstance(target, str) else ""
    if value == "ACCEPT":
        if rejects_rest is not True:
            raise FirewallError("firewall.zone_open_refused")
        return zone
    if value not in FILTERING_TARGETS:
        raise FirewallError("firewall.zone_target_unknown")
    return zone


def read_filtering_zone(client, zone):
    """(zone, target, rejects_rest) of a zone that keeps filtering, read in execution from firewalld.

    The administrator's zone files cannot be read by the user (/etc/firewalld is 0750 root on Fedora), so the
    files never decide it. A zone that cannot be read, or whose target is unknown, is refused. One with the
    target ACCEPT is accepted only when its rich rules, read now, end in a reject of the rest (`rejects_rest`).
    """
    zone = validate_not_open_zone(zone)
    try:
        settings = client.get_zone_settings(zone)
    except FirewalldDBusError as error:
        raise FirewallError("firewall.zone_invalid" if error.kind == "invalid_zone"
                            else "firewall.zone_target_unknown") from error
    target = settings.get("target") if isinstance(settings, dict) else None
    rejects_rest = isinstance(settings, dict) and rich_rules_reject_the_rest(settings.get("rules_str", []))
    return validate_filtering_zone(zone, target, rejects_rest), target.strip(), rejects_rest


def validate_interface(name):
    if (not isinstance(name, str) or name == "lo" or ".." in name
            or not INTERFACE_NAME_RE.fullmatch(name)):
        raise FirewallError("firewall.interface_invalid")
    return name


def validate_ufw_policy(direction, policy):
    if not isinstance(direction, str) or direction not in UFW_DIRECTIONS:
        raise FirewallError("firewall.policy_invalid")
    if not isinstance(policy, str) or policy not in UFW_POLICIES:
        raise FirewallError("firewall.policy_invalid")
    if direction == "incoming" and policy == "allow":
        # Allowing all incoming traffic is the same as having no firewall (#150, #467).
        raise FirewallError("firewall.policy_open_refused")
    return direction, policy


def validate_ufw_rule(action, direction, target):
    if not isinstance(action, str) or action not in UFW_RULE_ACTIONS:
        raise FirewallError("firewall.rule_invalid")
    if not isinstance(direction, str) or direction not in UFW_RULE_DIRECTIONS:
        raise FirewallError("firewall.rule_invalid")
    validated_target = validate_ufw_target(target)
    return action, direction, validated_target


def _require_binary(binaries, key, error_key="firewall.backend_unsupported"):
    path = binaries.get(key, "") if isinstance(binaries, dict) else ""
    if not path or not path.startswith("/"):
        raise FirewallError(error_key)
    return path


def argv_set_enabled(backend, enabled, *, binaries):
    # Only activation exists: the firewall is never switched off.
    if enabled is not True:
        raise FirewallError("firewall.action_invalid")
    pkexec = _require_binary(binaries, "pkexec", "firewall.pkexec_missing")
    if backend == "ufw":
        ufw = _require_binary(binaries, "ufw")
        return [pkexec, ufw, "--force", "enable"]
    raise FirewallError("firewall.backend_unsupported")


def argv_set_policy(direction, policy, *, binaries):
    valid_dir, valid_policy = validate_ufw_policy(direction, policy)
    pkexec = _require_binary(binaries, "pkexec", "firewall.pkexec_missing")
    ufw = _require_binary(binaries, "ufw")
    return [pkexec, ufw, "default", valid_policy, valid_dir]


def optional_zone_arg(zone):
    # An empty zone means "default zone": firewall-cmd picks it on its own.
    if zone == "":
        return []
    return ["".join(("--zone=", validate_zone(zone)))]


def argv_add_port(backend, port_value, protocol, *, zone="", binaries):
    spec = format_port_spec(backend, port_value, protocol)
    pkexec = _require_binary(binaries, "pkexec", "firewall.pkexec_missing")
    if backend == "firewalld":
        zone_arg = optional_zone_arg(zone)
        firewall_cmd = _require_binary(binaries, "firewall_cmd")
        return [pkexec, firewall_cmd] + zone_arg + ["--add-port=" + spec]
    if backend == "ufw":
        ufw = _require_binary(binaries, "ufw")
        return [pkexec, ufw, "allow", spec]
    raise FirewallError("firewall.backend_unsupported")


def argv_remove_port(backend, spec, *, zone="", binaries):
    pkexec = _require_binary(binaries, "pkexec", "firewall.pkexec_missing")
    if backend == "firewalld":
        zone_arg = optional_zone_arg(zone)
        valid_spec = validate_firewalld_port_spec(spec)
        firewall_cmd = _require_binary(binaries, "firewall_cmd")
        return [pkexec, firewall_cmd] + zone_arg + ["--remove-port=" + valid_spec]
    if backend == "ufw":
        valid_target = validate_ufw_target(spec)
        ufw = _require_binary(binaries, "ufw")
        return [pkexec, ufw, "--force", "delete", "allow", valid_target]
    raise FirewallError("firewall.backend_unsupported")


def argv_add_service(backend, service, *, zone="", binaries):
    entry = validate_common_service(service)
    pkexec = _require_binary(binaries, "pkexec", "firewall.pkexec_missing")
    if backend == "firewalld":
        zone_arg = optional_zone_arg(zone)
        firewall_cmd = _require_binary(binaries, "firewall_cmd")
        return [pkexec, firewall_cmd] + zone_arg + [
            "--add-service=" + entry["firewalld"],
        ]
    if backend == "ufw":
        ufw = _require_binary(binaries, "ufw")
        if entry["ufw"] is None:
            # No single ufw rule opens what this service opens: never open a part of it under its name.
            raise FirewallError("firewall.service_invalid")
        return [pkexec, ufw, "allow", entry["ufw"]]
    raise FirewallError("firewall.backend_unsupported")


def argv_remove_service(service, *, zone="", binaries):
    zone_arg = optional_zone_arg(zone)
    valid_service = validate_firewalld_service(service)
    pkexec = _require_binary(binaries, "pkexec", "firewall.pkexec_missing")
    firewall_cmd = _require_binary(binaries, "firewall_cmd")
    return [pkexec, firewall_cmd] + zone_arg + [
        "--remove-service=" + valid_service,
    ]


def argv_remove_ufw_rule(action, direction, target, *, binaries):
    valid_action, valid_direction, valid_target = validate_ufw_rule(action, direction, target)
    pkexec = _require_binary(binaries, "pkexec", "firewall.pkexec_missing")
    ufw = _require_binary(binaries, "ufw")
    if valid_direction == "out":
        return [pkexec, ufw, "--force", "delete", valid_action, "out", valid_target]
    return [pkexec, ufw, "--force", "delete", valid_action, valid_target]


def argv_firewalld_permanent(action, zone, target, *, binaries):
    """The pkexec step that persists one firewalld port or service change."""
    if action not in {"add-port", "remove-port", "add-service", "remove-service"}:
        raise FirewallError("firewall.action_invalid")
    zone = validate_zone(zone)
    target = (validate_firewalld_port_spec(target) if action.endswith("port")
              else validate_firewalld_service(target))
    return [_require_binary(binaries, "pkexec", "firewall.pkexec_missing"),
            _require_binary(binaries, "firewall_cmd"), "--permanent", "--zone=" + zone,
            "--" + action + "=" + target]


def argv_firewalld_interface_permanent(zone, interface, *, binaries, target=None, rejects_rest=False):
    """The pkexec step that persists the zone of one network interface.

    `target` and `rejects_rest` are those of validate_filtering_zone, read in execution: the saved target of the
    zone is not read here (docs/FIREWALL.md, "Límite conocido del guardado permanente").
    """
    zone = validate_filtering_zone(zone, target, rejects_rest)
    return _interface_permanent_argv(zone, validate_interface(interface), binaries)


def _interface_permanent_argv(zone, interface, binaries):
    # Both names are already validated by the caller.
    return [_require_binary(binaries, "pkexec", "firewall.pkexec_missing"),
            _require_binary(binaries, "firewall_cmd"), "--permanent", "--zone=" + zone,
            "--change-interface=" + interface]


def argv_firewalld_runtime_to_permanent(*, binaries):
    pkexec = _require_binary(binaries, "pkexec", "firewall.pkexec_missing")
    firewall_cmd = _require_binary(binaries, "firewall_cmd")
    return [pkexec, firewall_cmd, "--runtime-to-permanent"]


def argv_privileged_status(backend, *, zone="", binaries):
    pkexec = _require_binary(binaries, "pkexec", "firewall.pkexec_missing")
    if backend == "ufw":
        ufw = _require_binary(binaries, "ufw")
        return [pkexec, ufw, "status", "verbose"]
    if backend == "firewalld":
        firewall_cmd = _require_binary(binaries, "firewall_cmd")
        if zone:
            valid_zone = validate_zone(zone)
            return [pkexec, firewall_cmd, "--zone=" + valid_zone, "--list-all"]
        return [pkexec, firewall_cmd, "--list-all"]
    raise FirewallError("firewall.backend_unsupported")


def has_no_new_privs(status_path=PROC_STATUS_PATH):
    try:
        content = Path(status_path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False
    for line in content.splitlines():
        if line.startswith("NoNewPrivs:"):
            return line.split(":", 1)[1].strip() == "1"
    return False


def wrap_privileged_argv(argv, binaries, *, env=None, no_new_privs=None, timeout=WRITE_TIMEOUT_SECONDS):
    # swayshell.service runs with NoNewPrivileges=yes, which blocks setuid pkexec.
    # Run pkexec in a transient user systemd unit whenever systemd-run is available
    # so it executes outside the shell's cgroup and NoNewPrivileges context.
    _ = no_new_privs
    systemd_run = binaries.get("systemd_run", "") if isinstance(binaries, dict) else ""
    if not systemd_run:
        # Without the unit nothing else fixes the language: ufw would answer in the one of the session (LANGUAGE
        # included), and its status is read only in the C one.
        return [ENV_PATH, *LANGUAGE_ENV, *argv]
    source_env = os.environ if env is None else env
    env_flags = []
    for key in SESSION_ENV_KEYS:
        value = source_env.get(key)
        if value:
            env_flags.append("--setenv=" + key + "=" + value)
    env_flags.extend("--setenv=" + assignment for assignment in LANGUAGE_ENV)
    return [
        systemd_run,
        "--user",
        "--pipe",
        "--quiet",
        "--collect",
        "--wait",
        "--expand-environment=no",
        "-p",
        "Type=exec",
        *privileged_unit.unit_flags(timeout),
        *env_flags,
        "--",
        *argv,
    ]


def _run_privileged(runner, argv, binaries, *, no_new_privs, timeout=WRITE_TIMEOUT_SECONDS):
    """Run one pkexec argv; after a deadline or a cut also stop the transient unit that carries it."""
    wrapped = wrap_privileged_argv(argv, binaries, no_new_privs=no_new_privs, timeout=timeout)
    result = runner(wrapped, timeout=timeout)
    # Only the client is dead: the unit, and pkexec in it, would still be able to apply the change.
    stop = privileged_unit.stop_argv(wrapped)
    if stop and result.returncode == -1 and not result.os_error:
        stopped = runner(stop, timeout=privileged_unit.STOP_CLIENT_SECONDS)
        if stopped.os_error:
            privileged_unit.report_stop_failure(stop[-1], "could not run")
        elif stopped.interrupted:
            privileged_unit.report_stop_failure(stop[-1], "interrupted")
        elif stopped.timed_out:
            privileged_unit.report_stop_failure(stop[-1], "timed out")
        elif stopped.returncode not in privileged_unit.STOP_DONE:
            privileged_unit.report_stop_failure(stop[-1], "exit status " + str(stopped.returncode))
    return result


def parse_firewalld_zones(text):
    zones = []
    for token in (text or "").split():
        if ".." not in token and ZONE_NAME_RE.fullmatch(token) and token not in zones:
            zones.append(token)
    return zones


def _firewalld_header(line):
    """The zone named on a header line, alone or followed by "(default, active)"; None otherwise."""
    name, *rest = line.split(maxsplit=1)
    annotation = rest[0].strip() if rest else ""
    if ".." in name or not ZONE_NAME_RE.fullmatch(name):
        return None
    if annotation:
        if not (annotation.startswith("(") and annotation.endswith(")")):
            return None
        if {part.strip() for part in annotation[1:-1].split(",")} - {"default", "active"}:
            return None
    return name


def _full_match(shown, value):
    """What to compare between configurations when the shown text is not the whole value."""
    return {} if shown == value else {"match": [_digest(value)]}


def _id_suffix(shown, value):
    return "" if shown == value else "#" + _digest(value)[:16]


def parse_firewalld_list_all(text):
    """Read one zone's listing. A line that is not understood is kept as an unrecognized entry."""
    zone = ""
    target = ""
    target_cut = False
    interfaces = []
    sources = []
    services = []
    ports = []
    rich_rules = []
    settings = []
    unknown = []
    section = ""

    # Only "\n" ends a line: a Unicode line separator inside a value must not start another one.
    for raw_line in (text or "").split("\n"):
        stripped = raw_line.strip()
        if not stripped:
            continue
        if not raw_line.startswith((" ", "\t")):
            section = ""
            name = _firewalld_header(stripped)
            if not zone and name:
                zone = name
            else:
                unknown.append(stripped)
            continue
        if section == "rich rules" and stripped.startswith("rule "):
            rich_rules.append(stripped)
            continue
        if section == "forward-ports" and stripped.startswith("port="):
            settings.append(("forward-port", stripped))
            continue
        # Items listed under a key are indented further than the keys.
        if raw_line.startswith(("\t", "    ")):
            unknown.append(section + ": " + stripped if section else stripped)
            continue
        key, separator, raw_value = stripped.partition(":")
        if not separator:
            section = ""
            unknown.append(stripped)
            continue
        key = key.strip().lower()
        value = raw_value.strip()
        section = key
        if key == "target":
            target, target_cut = _read_text(value)
        elif key == "interfaces":
            interfaces = [_read_text(item)[0] for item in value.split()]
            settings.extend(("interface", item) for item in value.split())
        elif key == "sources":
            sources = [_read_text(item)[0] for item in value.split()]
            settings.extend(("source", item) for item in value.split())
        # Reading keeps every entry: the write validators only decide what can be removed.
        elif key == "services":
            services = list(dict.fromkeys([*services, *value.split()]))
        elif key == "ports":
            ports = list(dict.fromkeys([*ports, *value.split()]))
        elif key == "rich rules":
            if value:
                rich_rules.append(value)
        elif key in FIREWALLD_LIST_KINDS:
            settings.extend((FIREWALLD_LIST_KINDS[key], item) for item in value.split())
        elif key in FIREWALLD_FLAG_KINDS and value in {"yes", "no", ""}:
            if value == "yes":
                settings.append((key, ""))
        elif key in FIREWALLD_PRIORITY_KINDS and re.fullmatch(r"-?[0-9]+", value):
            if value.strip("-0"):
                settings.append((key, value))
        elif value and key not in FIREWALLD_METADATA_KEYS:
            unknown.append(stripped)

    rules = []
    for svc in services:
        name, cut = _read_text(svc)
        writable = not cut and _accepted(validate_firewalld_service, svc)
        rules.append({
            "id": "".join(("service:", name, _id_suffix(name, svc))),
            "kind": "service",
            "target": name,
            "protocol": "",
            "action": "allow",
            "direction": "in",
            "from": "",
            "families": "",
            "removable": writable,
            **({} if writable else {"unrecognized": True}),
            **_full_match(name, svc),
            **_cut_mark(cut),
        })
    for port_spec in ports:
        spec, cut = _read_text(port_spec)
        writable = not cut and _accepted(validate_firewalld_port_spec, port_spec)
        rules.append({
            "id": "".join(("port:", spec, _id_suffix(spec, port_spec))),
            "kind": "port",
            "target": spec,
            "protocol": port_spec.rsplit("/", 1)[1] if writable else "",
            "action": "allow",
            "direction": "in",
            "from": "",
            "families": "",
            "removable": writable,
            **({} if writable else {"unrecognized": True}),
            **_full_match(spec, port_spec),
            **_cut_mark(cut),
        })
    for index, rich in enumerate(rich_rules):
        shown, cut = _read_text(rich)
        rules.append({
            "id": "".join(("rich:", str(index))),
            "kind": "rich",
            "target": shown,
            "protocol": "",
            "action": "rule",
            "direction": "",
            "from": "",
            "families": "",
            "removable": False,
            **_cut_mark(cut),
        })

    for kind, value in settings:
        shown, cut = _read_text(value)
        rules.append({
            "id": kind + ":" + shown + _id_suffix(shown, value),
            "kind": kind,
            "target": shown,
            "removable": False,
            **_cut_mark(cut),
        })

    rules.extend(_unrecognized_entry(line, "".join(("unrecognized:", str(index))))
                 for index, line in enumerate(unknown))

    return {
        "zone": zone,
        "target": target,
        **({"target_truncated": True} if target_cut else {}),
        "interfaces": interfaces,
        "sources": sources,
        "services": services,
        "ports": ports,
        "rules": rules,
    }


def _firewalld_zone_sections(text, stray=None, first_keys=("target",), annotated_wins=True):
    """Lines per zone. What belongs to no zone is added to ``stray`` instead of being dropped.

    A header is an unindented zone name followed by one of the ``first_keys`` of a zone, so that
    another line printed in the middle of a zone never starts one. With ``annotated_wins``, an
    annotated header stays the header when other unindented lines separate it from that key. It is
    for listings where every zone has keys: the listing of active zones can name the default zone
    alone, right before the next one.
    """
    stray = [] if stray is None else stray
    lines = text.split("\n")
    headers = {}
    refused = set()
    run = []
    for index, line in enumerate(lines):
        if line.strip() and not line[0].isspace():
            run.append(index)
            continue
        if run and line.strip().partition(":")[0] in first_keys:
            chosen = run[-1]
            if annotated_wins:
                chosen = next((i for i in run if "(" in lines[i] and _firewalld_header(lines[i])), chosen)
            name = _firewalld_header(lines[chosen])
            if name:
                headers[chosen] = name
            else:
                refused.add(chosen)
        run = []

    sections = {}
    zone = ""
    prefix = ""
    for index, line in enumerate(lines):
        stripped = line.strip()
        if index in headers:
            zone, prefix = headers[index], ""
            sections.setdefault(zone, [line])
        elif index in refused:
            # What follows belongs to a header that names no zone, not to the previous one.
            zone, prefix = "", line.split()[0].rstrip(":") + ": "
            stray.append(stripped)
        elif not stripped:
            continue
        elif not line[0].isspace():
            stray.append(stripped)
        elif zone:
            sections[zone].append(line)
        else:
            stray.append(prefix + stripped)
    return sections


def _firewalld_factory_entries(zone, vendor_dir):
    path = Path(vendor_dir) / (validate_zone(zone) + ".xml")
    try:
        if path.is_symlink():
            return set()
        root = ET.parse(path).getroot()  # noqa: S314 - fixed system package directory, never user-supplied XML
    except (OSError, ET.ParseError):
        return set()
    entries = {("target", root.get("target", "default"))}
    for element in root:
        attrs = element.attrib
        if element.tag in {"service", "interface", "icmp-block"}:
            entries.add((element.tag, attrs.get("name", "")))
        elif element.tag in {"port", "source-port"}:
            entries.add((element.tag, "/".join((attrs.get("port", ""), attrs.get("protocol", "")))))
        elif element.tag == "protocol":
            entries.add((element.tag, attrs.get("value", "")))
        elif element.tag == "source":
            entries.add((element.tag, attrs.get("address") or "ipset:" + attrs.get("ipset", "")))
        elif element.tag == "forward-port":
            fields = (("port", "port"), ("proto", "protocol"), ("toport", "to-port"), ("toaddr", "to-addr"))
            entries.add((element.tag, ":".join(key + "=" + attrs.get(attr, "") for key, attr in fields)))
        elif element.tag in FIREWALLD_FLAG_KINDS:
            entries.add((element.tag, ""))
    return entries


def _firewalld_zone_file_target(directory, name):
    """The target in one zone file: (found, target). found is False only when the file does not exist.

    A file that exists but cannot be used (the directory or the file is not readable by the user, it is not a
    file, or it is not valid XML) raises ValueError: its target is unknown. Following a link counts as the file.
    """
    path = Path(directory) / name
    try:
        mode = os.stat(path).st_mode  # Follows links. Not Path.is_file: that one hides a permission error.
    except (FileNotFoundError, NotADirectoryError):
        return False, ""
    except OSError as error:
        raise ValueError("unreadable") from error
    if not stat.S_ISREG(mode):  # A pipe or a device would block the read.
        raise ValueError("not a file")
    try:
        return True, ET.parse(path).getroot().get("target", "default")  # noqa: S314 - fixed system directories
    except (OSError, ET.ParseError) as error:
        raise ValueError("unreadable") from error


def _firewalld_zone_targets(zones, vendor_dir, config_dir, known=None):
    """What each zone does with traffic no rule covers ("default", "ACCEPT", "DROP" or "%%REJECT%%").

    The target that firewalld itself reported (`known`: the "target:" line of the listing or the "target" key of
    getZoneSettings2) is the one that counts. For the other zones it is read from the saved zone file (the zone of
    the administrator wins over the one of the package). The administrator's directory is not readable by the
    user on Fedora (/etc/firewalld is 0750 root): a zone whose file cannot be checked is left out as unknown, and
    never takes the target of the package, which the administrator may have changed. Only a zone file that does
    not exist falls back to the package one. A link counts as its file.
    """
    targets = {}
    for zone, target in (known or {}).items():
        if isinstance(zone, str) and isinstance(target, str) and target.strip():
            targets[zone] = target.strip()
    for zone in zones:
        if zone in targets:
            continue
        try:
            name = validate_zone(zone) + ".xml"
        except FirewallError:
            continue
        for directory in (config_dir, vendor_dir):
            try:
                found, target = _firewalld_zone_file_target(directory, name)
            except ValueError:
                break
            if found:
                targets[zone] = target
                break
    return targets


def _listed_zone_targets(sections):
    """The target firewalld printed for each zone of a full listing, for the zones that state one."""
    targets = {}
    for zone, lines in sections.items():
        target = parse_firewalld_list_all("\n".join(lines))["target"]
        if target:
            targets[zone] = target
    return targets


def _listed_rejecting_zones(sections, targets):
    """The zones of a full listing with the target ACCEPT whose rich rules end in a reject of the rest."""
    rejecting = []
    for zone, lines in sections.items():
        if str(targets.get(zone, "")).strip().upper() != "ACCEPT":
            continue
        rich = [rule for rule in parse_firewalld_list_all("\n".join(lines))["rules"] if rule["kind"] == "rich"]
        # A rule shown cut is not the whole rule: such a list is not recognized.
        if (not any(rule.get("truncated") for rule in rich)
                and rich_rules_reject_the_rest([rule["target"] for rule in rich])):
            rejecting.append(zone)
    return rejecting


def _rule_zone_targets(rules):
    """The target of each zone whose rules were read (its "target" entry)."""
    return {rule["zone"]: rule["target"] for rule in rules if rule.get("kind") == "target" and rule.get("zone")}


def _firewalld_zone_rules(zone, lines, vendor_dir):
    parsed = parse_firewalld_list_all("\n".join(lines))
    factory = _firewalld_factory_entries(zone, vendor_dir)
    if parsed["target"]:
        parsed["rules"].insert(0, {
            "id": "target",
            "kind": "target",
            "target": parsed["target"],
            "system": parsed["target"] == "default",
            "removable": False,
            **_cut_mark(parsed.get("target_truncated", False)),
        })
    for rule in parsed["rules"]:
        rule["system"] = rule.get("system", False) or (rule["kind"], rule["target"]) in factory
        rule["removable"] = rule["removable"] and not rule["system"]
        rule["zone"] = zone
        rule["id"] = ":".join((zone, rule["id"]))
    return parsed["rules"]


def _strip_v6_suffix(text):
    cleaned = text.strip()
    if cleaned.endswith("(v6)"):
        return cleaned[:-4].strip(), True
    address = cleaned.split(maxsplit=1)[0] if cleaned else ""
    try:
        return cleaned, ipaddress.ip_interface(address).version == 6
    except ValueError:
        pass
    return cleaned, False


def _accepted(validator, value):
    """Whether a write validator accepts a value that was read. Reading never discards it."""
    try:
        validator(value)
    except FirewallError:
        return False
    return True


def _digest(text):
    return hashlib.sha256(text.encode("utf-8", "surrogatepass")).hexdigest()


def _unrecognized_entry(line, entry_id):
    shown, cut = _read_text(line)
    # A header that names no zone is the same header with or without its annotation.
    header = HEADER_ANNOTATION_RE.fullmatch(line)
    compared = header[1] if header else line
    # "key: a b" and one line per item are the same configuration.
    key, separator, rest = compared.partition(": ")
    listed = separator and not any(char.isspace() for char in key)
    # Under a refused header a line reads "zone: key: a b": each key is compared on its own.
    name, nested, values = rest.partition(": ")
    if nested and not any(char.isspace() for char in name):
        key, rest = key + ": " + name, values
    # A rich rule is one value: its words never stand for those of another rule.
    match = [_digest(key + "\0" + token) for token in rest.split()] if listed and not rest.startswith("rule ") else []
    return {
        "id": entry_id,
        "kind": "rule",
        "target": shown,
        "protocol": "",
        "action": "",
        "direction": "",
        "from": "",
        "families": "",
        "removable": False,
        "unrecognized": True,
        "match": match or [_digest(compared)],
        **_cut_mark(cut),
    }


def _unrecognized_ufw_line(line, index):
    return _unrecognized_entry(line, "".join(("ufw:unrecognized:", str(index))))


def parse_ufw_status(text):
    active = None  # Unknown until a status line is understood.
    incoming = ""
    outgoing = ""
    routed = ""
    in_table = False
    rules = []
    by_key = {}

    for raw_line in (text or "").split("\n"):
        # Only spaces and the carriage return go: str.strip() would also take controls and separators that end a
        # comment (U+001F, U+0085, U+2028…), and a comment that differs only in them is another comment.
        line = raw_line.strip(" \r")
        if not line.strip():
            continue
        lower = line.lower()
        if not in_table and lower.startswith(("status:", "estado:")):
            state_val = lower.split(":", 1)[1].strip()
            if state_val in UFW_STATES:
                active = UFW_STATES[state_val]
            else:
                rules.append(_unrecognized_ufw_line(line, len(rules)))
            continue
        if not in_table and lower.startswith(("default:", "predeterminado:")):
            match_in = UFW_DEFAULT_IN_RE.search(line)
            match_out = UFW_DEFAULT_OUT_RE.search(line)
            match_routed = UFW_DEFAULT_ROUTED_RE.search(line)
            if match_in:
                incoming = match_in.group(1).lower()
            if match_out:
                outgoing = match_out.group(1).lower()
            if match_routed:
                routed = match_routed.group(1).lower()
            if not all(UFW_DEFAULT_PART_RE.fullmatch(part.strip())
                       for part in line.split(":", 1)[1].split(",")):
                rules.append(_unrecognized_ufw_line(line, len(rules)))
            continue
        if line.startswith("--") and set(line.replace(" ", "")) == {"-"}:
            in_table = True
            continue
        if not in_table:
            # Without the table separator every rule would end up here.
            if not UFW_PREAMBLE_RE.match(line):
                rules.append(_unrecognized_ufw_line(line, len(rules)))
            continue

        match = UFW_RULE_LINE_RE.match(line)
        if not match:
            rules.append(_unrecognized_ufw_line(line, len(rules)))
            continue
        raw_to = match.group("to").strip()
        action = match.group("action").lower()
        raw_dir = (match.group("direction") or "IN").lower()
        raw_from, _, raw_comment = match.group("source").partition(" # ")
        comment, comment_cut = _read_text(raw_comment)
        original_comment = raw_comment.strip(" ")

        target, to_v6 = _strip_v6_suffix(raw_to)
        source, from_v6 = _strip_v6_suffix(raw_from)
        is_v6 = to_v6 or from_v6

        clean_target, target_cut = _read_text(target)
        clean_source, source_cut = _read_text(source)
        if not clean_target:
            rules.append(_unrecognized_ufw_line(line, len(rules)))
            continue

        proto = ""
        if "/" in clean_target:
            tail = clean_target.rsplit("/", 1)[1]
            if tail in PROTOCOLS:
                proto = tail

        removable = (
            raw_dir in UFW_RULE_DIRECTIONS
            and action in UFW_RULE_ACTIONS
            and clean_source == "Anywhere"
            and target == clean_target
            and source == clean_source
            and not original_comment
            and _accepted(validate_ufw_target, clean_target)
        )
        # The original comment, not the shown one: a comment that is all invisible characters or an unterminated
        # escape shows as empty but exists, so its rule is not removable and not the same rule as the one without
        # it; two rules whose comments differ only past the cut or in hidden characters are still two rules.
        dedup_key = (action, raw_dir, target, source, original_comment)
        if dedup_key in by_key:
            existing = by_key[dedup_key]
            if is_v6 and existing["families"] == "IPv4":  # noqa: SIM114 - one branch per family: it reads as the rule
                existing["families"] = "IPv4/IPv6"
            elif not is_v6 and existing["families"] == "IPv6":
                existing["families"] = "IPv4/IPv6"
            continue

        rule = {
            "id": "ufw:" + ":".join((
                action, raw_dir, _id_part(target, joined=True), _id_part(source, joined=True),
                *((_id_part(original_comment),) if original_comment else ()))),
            "kind": "port" if _accepted(validate_ufw_target, clean_target) else "rule",
            "target": clean_target,
            "protocol": proto,
            "action": action,
            "direction": raw_dir,
            "from": clean_source,
            "families": "IPv6" if is_v6 else "IPv4",
            "removable": removable,
            "comment": comment,
            **_cut_mark(target_cut or source_cut or comment_cut),
        }
        by_key[dedup_key] = rule
        rules.append(rule)

    # "ufw delete" takes no comment and removes the IPv4 and the IPv6 rule: where one of the rules it would reach
    # cannot be removed, none of them can.
    protected = {key[:4] for key, rule in by_key.items() if not rule["removable"]}
    for key, rule in by_key.items():
        if key[:4] in protected:
            rule["removable"] = False

    return {
        "active": active,
        "incoming": incoming,
        "outgoing": outgoing,
        "routed": routed,
        "rules": rules,
    }


# ufw-init sources /etc/default/ufw and then ufw.conf with the shell, under "set -e": a line
# that fails aborts the load. The shell is not imitated. Only blank lines, comments and
# NAME=value are read, the value bare or wholly quoted, with nothing to interpret. A CR, a
# NUL or anything else leaves the state untold.
UFW_BLANK_RE = re.compile(r"[ \t]*(?:#[^\r\x00]*)?")
UFW_BARE_CHARS = r"A-Za-z0-9_./:,+=@%\-"
UFW_ASSIGNMENT_RE = re.compile(
    r"([A-Za-z_][A-Za-z0-9_]*)="
    r"(?:([" + UFW_BARE_CHARS + r"]*)|'([ " + UFW_BARE_CHARS + r"]*)'|\"([ " + UFW_BARE_CHARS + r"]*)\")")
# Only the names ufw itself defines in these two files are accepted. The shell gives special
# meaning to many others (UID, PATH, IFS, DATA_DIR, EXECIGNORE, FUNCNEST, GLOBIGNORE, BASH_ENV,
# LD_PRELOAD...): assigning them is refused or breaks the commands ufw-init runs afterwards, so
# a closed list is safer than a list of the ones known to do it.
UFW_FILE_NAMES = frozenset({
    "ENABLED", "LOGLEVEL", "IPV6", "DEFAULT_INPUT_POLICY", "DEFAULT_OUTPUT_POLICY", "DEFAULT_FORWARD_POLICY",
    "DEFAULT_APPLICATION_POLICY", "MANAGE_BUILTINS", "IPT_SYSCTL", "IPT_MODULES", "IPT_MODULES_EXTRA"})


def _ufw_assignments(text):
    """(name, value) per assignment of a ufw file; None if unread or any line is not understood."""
    if text is None:
        return None
    assignments = []
    for line in text.split("\n"):
        if UFW_BLANK_RE.fullmatch(line):
            continue
        match = UFW_ASSIGNMENT_RE.fullmatch(line)
        if not match or match.group(1) not in UFW_FILE_NAMES:
            return None
        assignments.append((match.group(1), next(value for value in match.groups()[1:] if value is not None)))
    return assignments


def ufw_files_enabled(ufw_conf_text, default_ufw_text):
    """Whether ufw-init loads rules with these two files; None when that cannot be told."""
    conf = _ufw_assignments(ufw_conf_text)
    defaults = _ufw_assignments(default_ufw_text)
    if conf is None or defaults is None:
        return None
    # ufw-init exits with status 1 on either empty file and loads no rules: ufw is not
    # started at boot.
    if not ufw_conf_text or not default_ufw_text:
        return False
    # The only two spellings ufw-init accepts; ufw.conf is sourced last.
    return dict(defaults + conf).get("ENABLED") in ("yes", "YES")


# ufw reads ENABLED on its own, apart from the shell: the lines of /etc/default/ufw and then of
# ufw.conf that start NAME=value or NAME="value" (a value in single quotes is not one), the
# name and the value in lower case with double and single quotes stripped from both ends, the
# last one winning. It reads the files as text with universal newlines: a lone CR ends a line
# as well as LF and CRLF. It writes ENABLED=yes unless that says yes.
UFW_OWN_LINE_RE = re.compile(r'\w+="?\w+"?')
UFW_OWN_BREAK_RE = re.compile(r"\r\n|\r|\n")


def ufw_reads_enabled(ufw_conf_text, default_ufw_text):
    """Whether ufw itself reads ENABLED as yes in these two files (what "ufw status" goes by)."""
    enabled = ""
    for text in (default_ufw_text, ufw_conf_text):
        for line in UFW_OWN_BREAK_RE.split(text or ""):
            if UFW_OWN_LINE_RE.match(line):
                name, value = line.strip().split("=")[:2]
                if name.lower() == "enabled":
                    enabled = value.lower().strip("\"'")
    return enabled == "yes"


def ufw_enable_rewrites(ufw_conf_text, default_ufw_text):
    """Whether "ufw enable" writes ENABLED=yes: ufw does not read the line as yes."""
    return not ufw_reads_enabled(ufw_conf_text, default_ufw_text)


UFW_SET_LINE_RE = re.compile(r"ENABLED=")


def ufw_enable_repairs_conf(ufw_conf_text):
    """Whether the ENABLED=yes that "ufw enable" writes ends up as a line of its own in ufw.conf.

    ufw rewrites a line that starts with ENABLED= (upper case) and, with none, appends the line
    to the file as it is: if the last line has no line break the new one is glued to it, and
    ufw.conf stays broken however many times ufw is enabled. An empty file has no last line.
    """
    text = ufw_conf_text or ""
    if not text or text.endswith(("\n", "\r")):
        return True
    return any(UFW_SET_LINE_RE.match(line) for line in UFW_OWN_BREAK_RE.split(text))


def parse_ufw_config_files(ufw_conf_text, default_ufw_text, *, include_routed=False):
    # Whether it starts at boot (ufw_files_enabled) is one question and whether it is on now
    # another: the second is ufw's own reading of the files, whatever the strict one says. An
    # unreadable ufw.conf says nothing, so it is not on.
    active = ufw_conf_text is not None and ufw_reads_enabled(ufw_conf_text, default_ufw_text)
    incoming = ""
    outgoing = ""
    routed = ""
    for key, value in _ufw_assignments(default_ufw_text) or ():
        mapped = UFW_FILE_POLICY_MAP.get(value.upper(), "")
        if key == "DEFAULT_INPUT_POLICY" and mapped:
            incoming = mapped
        elif key == "DEFAULT_OUTPUT_POLICY" and mapped:
            outgoing = mapped
        elif key == "DEFAULT_FORWARD_POLICY" and mapped:
            routed = mapped
    result = {
        "active": active,
        "incoming": incoming,
        "outgoing": outgoing,
    }
    if include_routed:
        result["routed"] = routed
    return result


def _set_ufw_rules(payload, parsed):
    for key in ("active", "incoming", "outgoing"):
        payload[key] = parsed[key]
    policies = [
        {"id": "policy:" + direction, "kind": "policy", "target": "", "action": parsed[key],
         "direction": direction, "system": True, "removable": False}
        for direction, key in (("in", "incoming"), ("out", "outgoing"), ("fwd", "routed"))
        if parsed.get(key)
    ]
    payload["rules"] = policies + parsed.get("rules", [])


def run_argv(argv, *, timeout=15):
    """Run a fixed argv without a shell. It returns at the deadline even if the child cannot be killed."""
    # LANGUAGE wins over LC_ALL in gettext (ufw is Python): it is emptied too.
    env = {**os.environ, "LC_ALL": "C", "LANG": "C", "LANGUAGE": ""}
    try:
        process = subprocess.Popen(  # noqa: S603 - validated absolute executables and list argv, no shell
            list(argv),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            errors="replace",
            env=env,
            # Killed with the helper; a privileged one (pkexec) is setuid and keeps running.
            preexec_fn=die_with_parent(),  # noqa: PLW1509 - the only way to arm it; see die_with_parent
        )
    except OSError as error:
        return CommandResult(-2, "", str(error), os_error=True)
    try:
        stdout, stderr = process.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        return CommandResult(-1, "", "timeout", timed_out=True)
    except OSError:
        # It did start: what it did is unknown, but no deadline passed.
        return CommandResult(-1, interrupted=True)
    finally:
        if process.poll() is None:
            # A root (setuid) child refuses the signal: `subprocess.run` would then wait for it to end.
            with contextlib.suppress(OSError):
                process.kill()
            with contextlib.suppress(OSError, subprocess.TimeoutExpired):
                process.wait(timeout=KILL_WAIT_SECONDS)
        for pipe in (process.stdout, process.stderr):
            with contextlib.suppress(OSError):
                pipe.close()
    if process.returncode < 0:
        # A negative status is the signal number: it must not be read as one of the codes above.
        return CommandResult(-1, stdout, stderr, interrupted=True)
    return CommandResult(process.returncode, stdout, stderr)


ACTIVITY_LIMIT = 100
ACTIVITY_OUTPUT_LIMIT = 1024 * 1024


# String commands (OSC window title, DCS, SOS, PM, APC; ESC ] P X ^ _ or the 8-bit U+0090/0098/009D-009F) end with
# BEL or ST (ESC \ or U+009C); an unterminated one runs to the end. As in a terminal's parser, CAN, SUB, ESC and any
# other 8-bit control abort one, so the real text after it survives. An aborting ESC goes with the short sequence it
# starts (ESC [ ... final, ESC ( B, ESC =) or alone when no sequence follows (ESC ESC, DEL, a newline). An ESC that
# introduces another string command (ESC ] P X ^ _) is not consumed: the first string ends before it and the next
# match swallows the second. A C1 control is left in place because it may open a new sequence, and the controls
# still left are dropped afterwards.
_STRING_SEQUENCE_RE = re.compile(
    r"(?:\x1b[\]PX^_]|[\x90\x98\x9d\x9e\x9f])[^\x07\x18\x1a\x1b\x80-\x9f]*"
    r"(?:\x07|\x9c|[\x18\x1a]|\x1b(?![\]PX^_])(?:\[[0-?]*[ -/]*[@-~]|[ -/]*[0-~])?|(?=\x1b[\]PX^_])|(?=[\x80-\x9b\x9d-\x9f])|\Z)")
# CSI is ESC [ or the 8-bit control U+009B. Without a final byte (the text ends, or an ESC or another control
# comes first) it is cut short and its parameters go with it instead of staying visible.
_CSI_RE = re.compile(r"(?:\x1b\[|\x9b)[0-?]*[ -/]*[@-~]?")
# Any other escape: charset selection such as ESC ( B (tput sgr0) and two-character ones.
_SHORT_ESCAPE_RE = re.compile(r"\x1b[ -/]*[0-~]")


# The same string-command opener and body as above, up to the end of the text with no terminator: what
# _STRING_SEQUENCE_RE removes together with everything after it.
_UNTERMINATED_STRING_RE = re.compile(r"(?:\x1b[\]PX^_]|[\x90\x98\x9d\x9e\x9f])[^\x07\x18\x1a\x1b\x80-\x9f]*\Z")


def _swallows_the_rest(value):
    """Whether an unterminated string command (OSC, DCS, SOS, PM, APC) takes the end of ``value`` with it."""
    return _UNTERMINATED_STRING_RE.search(value) is not None


def _strip_terminal_sequences(value, limit=4096):
    """Text without terminal escape sequences (first cut to ``limit`` characters, None for no cut); controls stay."""
    # String commands go first: a colour sequence inside one must not be removed beforehand, or the string would
    # swallow the text after it.
    value = _STRING_SEQUENCE_RE.sub("", value[:limit])
    return _SHORT_ESCAPE_RE.sub("", _CSI_RE.sub("", value))


def _drop_controls(value):
    """Text without control, format (bidirectional, zero-width), unassigned and private-use characters, nor line and
    paragraph separators."""
    kept = []
    for char in value:
        category = unicodedata.category(char)
        if not category.startswith("C") and category not in ("Zl", "Zp"):
            kept.append(char)
    return "".join(kept)


def sanitize_activity_text(value, limit=512):
    """Bound untrusted display text, removing terminal escapes and controls; markup remains literal."""
    if not isinstance(value, str):
        return ""
    return _drop_controls(_strip_terminal_sequences(value)).strip()[:limit]


def _socket_endpoint(value):
    host, separator, port = value.rpartition(":")
    if not separator or not (port == "*" or port.isascii() and port.isdigit() and len(port) <= 5 and int(port) <= 65535):
        return False
    host = host.split("%", 1)[0].removeprefix("[").removesuffix("]")
    if host == "*":
        return True
    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        return False


def parse_connections(text):
    """Return bounded ss rows and truncation, prioritizing established sockets."""
    rows = []
    if not isinstance(text, str):
        return {"connections": [], "connectionsTruncated": False}
    for line in text[:ACTIVITY_OUTPUT_LIMIT].splitlines()[:10000]:
        fields = line[:4096].split(None, 6)
        if len(fields) < 6:
            continue
        protocol, state, recv, send, local, peer = fields[:6]
        if protocol not in PROTOCOLS or state not in ("LISTEN", "ESTAB", "UNCONN"):
            continue
        if state == "UNCONN" and protocol != "udp":
            continue
        if not all(re.fullmatch(r"[0-9]{1,12}", queue) for queue in (recv, send)):
            continue
        if not all(_socket_endpoint(endpoint) for endpoint in (local, peer)):
            continue
        rows.append({"protocol": protocol, "state": state,
                     "local": sanitize_activity_text(local), "peer": sanitize_activity_text(peer),
                     "process": sanitize_activity_text(fields[6] if len(fields) > 6 else "")})
    rows.sort(key=lambda row: row["state"] != "ESTAB")
    return {"connections": rows[:ACTIVITY_LIMIT],
            "connectionsTruncated": len(rows) > ACTIVITY_LIMIT or len(text) > ACTIVITY_OUTPUT_LIMIT
            or len(text[:ACTIVITY_OUTPUT_LIMIT].splitlines()) > 10000}


def parse_firewall_logs(text):
    if not isinstance(text, str):
        return []
    lines = text[-ACTIVITY_OUTPUT_LIMIT:].splitlines()[-ACTIVITY_LIMIT:]
    return [cleaned for line in lines
            if (cleaned := sanitize_activity_text(line, 1024)) and cleaned != "-- No entries --"]


def read_activity(kind, *, runner=run_argv, exists=available):
    """Read sockets or the firewalld journal without authentication or backend calls."""
    commands = {
        "connections": (SS_PATHS, ["-H", "-tunap"], parse_connections),
        "logs": (JOURNALCTL_PATHS, ["-u", "firewalld", "-n", "100", "--no-pager", "-o", "short"], parse_firewall_logs),
    }
    if kind not in commands:
        raise FirewallError("firewall.action_failed")
    paths, arguments, parser = commands[kind]
    payload = {"ok": True, kind: [], kind + "MessageKey": ""}
    if kind == "connections":
        payload["connectionsTruncated"] = False
    binary = first_executable(paths, exists)  # fixed absolute paths: PATH is never searched
    if not binary:
        payload[kind + "MessageKey"] = "firewall." + kind + "_missing"
        return payload
    result = runner([binary, *arguments], timeout=8)
    diagnostic = (result.stderr[:4096] + ("\n" + result.stdout[:4096] if result.returncode != 0 else "")).lower()
    denied = any(marker in diagnostic for marker in (
        "permission denied", "access denied", "insufficient permissions", "not seeing messages",
        "no journal files were opened due to insufficient permissions",
    ))
    if denied:
        payload[kind + "MessageKey"] = "firewall." + kind + "_denied"
    elif result.returncode != 0:
        payload[kind + "MessageKey"] = "firewall.timeout" if result.timed_out else "firewall." + kind + "_failed"
    if result.returncode == 0:
        if kind == "connections":
            payload.update(parser(result.stdout))
        else:
            payload[kind] = parser(result.stdout)
    return payload


def _needs_auth_error(result):
    combined = " ".join((result.stdout or "", result.stderr or "")).lower()
    return any(marker in combined for marker in AUTH_REQUIRED_MARKERS)


def _missing_polkit_agent_error(result):
    combined = " ".join((result.stdout or "", result.stderr or "")).lower()
    return any(marker in combined for marker in POLKIT_AGENT_MISSING_MARKERS)


def _read_text_file(path, unreadable):
    try:
        # Newlines untranslated: the shell keeps the CR of a CRLF file in the value.
        with open(path, encoding="utf-8", errors="replace", newline="") as handle:
            return handle.read()
    except OSError:
        return unreadable


def _ufw_file_reader(ufw_conf_path, ufw_default_path):
    """A function giving (ufw.conf, /etc/default/ufw) as text, None when unreadable.

    The files are read the first time it is called and never again: one query sees one version
    of them, even if they change meanwhile.
    """
    cache = []

    def read():
        if not cache:
            cache.append((_read_text_file(ufw_conf_path, None), _read_text_file(ufw_default_path, None)))
        return cache[0]

    return read


def detect_backend(binaries=None, *, runner=run_argv, ufw_conf_path=UFW_CONF_PATH,
                   ufw_default_path=UFW_DEFAULT_PATH, ufw_files=None):
    bins = detect_binaries() if binaries is None else binaries
    has_fwd = bool(bins.get("firewall_cmd"))
    has_ufw = bool(bins.get("ufw"))
    if not has_fwd and not has_ufw:
        return "none"
    if has_fwd and not has_ufw:
        return "firewalld"
    if has_ufw and not has_fwd:
        return "ufw"

    state = runner([bins["firewall_cmd"], "--state"], timeout=5)
    if state.returncode == 0 and state.stdout.strip() == "running":
        return "firewalld"

    if bins.get("systemctl"):
        if _needs_auth_error(state):
            fw_unit = runner([bins["systemctl"], "is-active", "firewalld.service"], timeout=5)
            if fw_unit.returncode == 0 and fw_unit.stdout.strip() == "active":
                return "firewalld"
        ufw_unit = runner([bins["systemctl"], "is-active", "ufw.service"], timeout=5)
        if ufw_unit.returncode == 0 and ufw_unit.stdout.strip() == "active":
            return "ufw"

    read_files = ufw_files or _ufw_file_reader(ufw_conf_path, ufw_default_path)
    conf = parse_ufw_config_files(*read_files())
    if conf["active"]:
        return "ufw"
    return "firewalld"


def read_boot_state(backend, binaries, runner, ufw_files):
    """Whether the engine comes up at boot, as (state, conf_off, conf_fixable).

    State is enabled, disabled, masked, masked_runtime (firewalld only), conf_disabled or
    unknown. Activating does not enable the unit, so this says what a restart will do.
    ufw.service loads no rules unless ufw's files leave ENABLED=yes: conf_off reports that whatever the unit says, and an enabled
    unit then reads as conf_disabled. conf_fixable says that activating rewrites the line.
    Read-only and unprivileged: nothing is ever enabled from here.
    """
    enabled, fixable = None, False
    if backend == "ufw":
        conf_text, default_text = ufw_files()
        enabled = ufw_files_enabled(conf_text, default_text)
        # An empty /etc/default/ufw stops ufw-init whatever ufw.conf says: writing the line fixes nothing.
        # Nor does it when the line is glued to a last line of ufw.conf that has no line break.
        fixable = (enabled is False and bool(default_text) and ufw_enable_rewrites(conf_text, default_text)
                   and ufw_enable_repairs_conf(conf_text))
    conf_off = enabled is False
    if not binaries.get("systemctl"):
        return "unknown", conf_off, fixable
    state = runner([binaries["systemctl"], "is-enabled", backend + ".service"], timeout=3).stdout.strip()
    if state == "enabled" and backend == "ufw":
        if enabled is None:
            return "unknown", conf_off, fixable
        return ("conf_disabled" if conf_off else state), conf_off, fixable
    if state in {"enabled", "masked"}:
        return state, conf_off, fixable
    # A mask in /run is lifted by the next boot, but until then systemd refuses to start the unit.
    # ufw is activated without going through its unit, so for it the answer stays unknown.
    if state == "masked-runtime" and backend == "firewalld":
        return "masked_runtime", conf_off, fixable
    # "enabled-runtime" and "linked" units are not started by the next boot.
    disabled = state in {"disabled", "enabled-runtime", "linked", "linked-runtime"}
    return ("disabled" if disabled else "unknown"), conf_off, fixable


def public_common_services(backend="firewalld"):
    """The shortcuts of a backend with every port they open. "match" lists the plain port rules that are the same."""
    services = []
    for item in COMMON_SERVICES:
        if backend == "ufw":
            if item["ufw"] is None:
                continue
            ports = [port.replace("-", ":") for port in item["ports"]]
            match = [item["ufw"]]
        else:
            ports = list(item["ports"])
            match = ports if len(ports) == 1 and "destination" not in item else []
        shown = ", ".join(ports)
        if "destination" in item:
            shown = " ".join((shown, "→", ", ".join(item["destination"])))
        services.append({"id": item["id"], "label": item["label"], "port": shown, "match": match})
    return services


def _base_payload(backend, binaries, exists=available):
    return {
        "ok": True,
        "backend": backend,
        "available": backend in BACKENDS,
        "active": False,
        "bootState": "",
        "bootConfOff": False,
        "bootConfFixable": False,
        "zone": "",
        "zones": [],
        "zoneTargets": {},
        "ruleZones": [],
        # The zones in use (with an interface or a source) and the ones with the target ACCEPT whose rules,
        # read in execution, end in a reject of the rest: only those keep filtering (rich_rules_reject_the_rest).
        "activeZones": [],
        "rejectingZones": [],
        "interfaces": [],
        "incoming": "",
        "outgoing": "",
        "rules": [],
        "rulesLoaded": False,
        "permanentRules": [],
        "permanentLoaded": False,
        "needsAuth": False,
        # The UI deduces "pkexec is missing" from canMutate=false (FirewallView shows firewall.pkexec_missing
        # and the authorization card hint relies on it); there is no separate flag, keep both in step.
        "canMutate": backend == "firewalld" or bool(binaries.get("pkexec")),
        "canSetZone": backend == "firewalld",
        "canSetEnabled": backend == "firewalld" or bool(binaries.get("pkexec")),
        "canSavePermanent": backend == "firewalld" and bool(binaries.get("pkexec")),
        "commonServices": public_common_services(backend),
        "installHint": suggest_install_command() if backend == "none" else "",
        "canOpenTerminal": bool(binaries.get("foot")),
        "messageKey": "",
        "detail": "",
    }


def _classify_write_failure(result):
    """Like `_classify_privileged_failure`, for a change: cut off, it may have applied or still apply."""
    if result.interrupted:
        return "firewall.change_uncertain"
    key = _classify_privileged_failure(result)
    return "firewall.timeout_uncertain" if key == "firewall.timeout" else key


def _classify_privileged_failure(result):
    if result.os_error or result.returncode == -2:
        return "firewall.action_failed"
    if result.interrupted:
        return "firewall.action_failed"
    if result.timed_out:
        return "firewall.timeout"
    if _missing_polkit_agent_error(result):
        return "firewall.polkit_agent_missing"
    if result.returncode == 126:
        return "firewall.auth_cancelled"
    if result.returncode == 127:
        return "firewall.auth_failed"
    if _needs_auth_error(result):
        return "firewall.auth_failed"
    return "firewall.action_failed"


def _dbus_unknown_value(value):
    """One line of text for a setting this version does not know, whatever its type."""
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, dict):
        return " ".join("=".join((str(key), _dbus_unknown_value(item))) for key, item in value.items())
    if isinstance(value, (list, tuple)):
        return " ".join("/".join(map(_dbus_unknown_value, item)) if isinstance(item, (list, tuple))
                        else _dbus_unknown_value(item) for item in value)
    return str(value)


def _dbus_zone_target(zone, settings):
    """{zone: target} from the runtime settings of a zone that carries no rule here; only its target is checked."""
    target = settings.get("target") if isinstance(settings, dict) else None
    if not isinstance(target, str) or CONTROL_CHARS_RE.search(target):
        raise FirewalldDBusError("failed")
    return _listed_zone_targets({zone: [zone, "  target: " + target]})


def _dbus_rejects_rest(settings):
    """Whether a zone with the target ACCEPT ends in a rule that rejects the rest, from its runtime settings."""
    return (isinstance(settings, dict) and str(settings.get("target", "")).strip().upper() == "ACCEPT"
            and rich_rules_reject_the_rest(settings.get("rules_str", [])))


def _dbus_zone_lines(zone, settings):
    """Adapt typed runtime settings to the existing rule/metadata parser."""
    if not isinstance(settings, dict):
        raise FirewalldDBusError("failed")

    def text(value):
        if not isinstance(value, str) or CONTROL_CHARS_RE.search(value):
            raise FirewalldDBusError("failed")
        return value

    def sequence(value):
        if not isinstance(value, (list, tuple)):
            raise FirewalldDBusError("failed")
        return value

    # The dictionary keys use underscores; the generated lines use the names firewall-cmd prints.
    # firewalld always sends the target and the booleans, and leaves empty lists out.
    if not {"target", "masquerade", "forward", "icmp_block_inversion"} <= settings.keys():
        raise FirewalldDBusError("failed")
    target = text(settings["target"])
    lines = [zone, "  target: " + target]
    # A list is joined with spaces, so an item that is not one word is shown on its own.
    # An empty target or rich rule would leave no entry, so it is shown on its own too.
    unknown = [] if target.strip() else ["target:"]

    def words(name, items):
        kept = []
        for item in items:
            if item.split() == [item]:
                kept.append(item)
            else:
                unknown.append((name + ": " + item).strip())
        return " ".join(kept)

    for name in ("interfaces", "sources", "services", "protocols", "icmp-blocks"):
        items = sequence(settings.get(name.replace("-", "_"), []))
        lines.append("  " + name + ": " + words(name, [text(item) for item in items]))
    for name in ("ports", "source-ports"):
        ports = []
        for pair in sequence(settings.get(name.replace("-", "_"), [])):
            if len(sequence(pair)) != 2:
                raise FirewalldDBusError("failed")
            ports.append("/".join(text(item) for item in pair))
        lines.append("  " + name + ": " + words(name, ports))
    for name in FIREWALLD_FLAG_KINDS:
        enabled = settings[name.replace("-", "_")]
        if not isinstance(enabled, bool):
            raise FirewalldDBusError("failed")
        lines.append("  " + name + ": " + ("yes" if enabled else "no"))
    lines.append("  forward-ports:")
    for forward in sequence(settings.get("forward_ports", [])):
        if len(sequence(forward)) != 4:
            raise FirewalldDBusError("failed")
        lines.append("    " + ":".join(key + "=" + text(item) for key, item in
                                      zip(("port", "proto", "toport", "toaddr"), forward)))
    lines.append("  rich rules:")
    for rule in map(text, sequence(settings.get("rules_str", []))):
        if rule.strip():
            lines.append("    " + rule)
        else:
            unknown.append("rich rules:")
    for name in FIREWALLD_PRIORITY_KINDS:
        priority = settings.get(name.replace("-", "_"), 0)
        if type(priority) is not int:  # A boolean is not a priority.
            raise FirewalldDBusError("failed")
        lines.append("  " + name + ": " + str(priority))
    # firewall-cmd's list-all order determines the order of setting rules in JSON.
    order = ("target", *FIREWALLD_PRIORITY_KINDS, "icmp-block-inversion", "interfaces", "sources",
             "services", "ports", "protocols", "forward", "masquerade", "forward-ports",
             "source-ports", "icmp-blocks", "rich rules")
    blocks = {}
    key = ""
    for line in lines[1:]:
        if line.startswith("  ") and not line.startswith("    "):
            key = line.strip().split(":", 1)[0]
            blocks[key] = []
        blocks[key].append(line)
    known = {name.replace("-", "_") for name in (*order, *FIREWALLD_METADATA_KEYS)} - {"rich rules"}
    known.add("rules_str")
    # Unindented lines are never read as a key, so an unknown one cannot pass for a known one.
    for key, value in settings.items():
        if key in known or value in ("", [], (), {}):
            continue
        line = ": ".join((str(key).replace("_", "-"), _dbus_unknown_value(value)))
        # The line stays as firewalld sent it, so the same setting compares equal in the runtime and permanent
        # configurations (the match digest is made from this text). Only "\n" is neutralized, because it would start
        # another line, and leading spaces or tabs would make it an indented line read as a known key or an item of
        # one; _read_text cleans what is shown and marks an unterminated string command as a cut.
        unknown.append(line.replace("\n", " ").lstrip(" \t"))
    return [zone, *(line for key in order for line in blocks[key]), *unknown]


def _interface_list(bound, default_zone):
    """Every assignable interface with its zone; ``bound`` maps names firewalld has assigned."""
    try:
        present = [entry.name for entry in SYS_CLASS_NET_DIR.iterdir() if entry.is_dir()]
    except OSError:
        present = []
    interfaces = []
    for name in sorted({*present, *bound}):
        try:
            validate_interface(name)
        except FirewallError:
            continue
        # firewalld reads a trailing "+" as "every interface whose name starts like this".
        matches = {target for pattern, target in bound.items()
                   if pattern.endswith("+") and name.startswith(pattern[:-1])}
        if name in bound:
            matches.add(bound[name])
        assigned = bool(matches)
        zone = default_zone
        if assigned:
            # Rule priority and zone name decide among several zones, even against an exact
            # binding: report it as unknown ("").
            zone = matches.pop() if len(matches) == 1 else ""
        if zone or assigned:
            interfaces.append({"name": name, "zone": zone, "assigned": assigned})
    return interfaces


def _dbus_bindings(active):
    bound = {}
    for zone, details in active.items():
        names = details.get("interfaces", []) if isinstance(details, dict) else None
        if not isinstance(names, (list, tuple)) or any(not isinstance(name, str) for name in names):
            raise FirewalldDBusError("failed")
        bound.update(dict.fromkeys(names, zone))
    return bound


def _cli_bindings(sections, stray=()):
    """Interfaces per zone from the indented "interfaces:" line of each zone section."""
    bound = {}
    for zone, lines in sections.items():
        for line in lines[1:]:
            key, separator, value = line.strip().partition(":")
            if separator and key == "interfaces":
                bound.update(dict.fromkeys(value.split(), zone))
    # An interface listed under a header that names no zone is assigned, to an unknown one.
    for line in stray:
        match = re.fullmatch(r"(?:[^\s:]+: )?interfaces:(.*)", line)
        if match:
            for name in match[1].split():
                bound.setdefault(name, "")
    return bound


def _cli_active_zones(text):
    stray = []
    sections = _firewalld_zone_sections(text, stray, FIREWALLD_BINDING_KEYS, annotated_wins=False)
    return list(sections), _cli_bindings(sections, stray)


# Internal flag between the D-Bus read and the permanent read: never part of the payload sent.
_SKIP_PERMANENT_READ = "_skipPermanentRead"


def _read_firewalld_dbus(payload, client, vendor_dir, requested_zone="", *, privileged=False):
    # The detail getters may open the Polkit dialog: the read waits as long as it takes to type the
    # password, and a deadline that passes meanwhile is a pending authorization, not a failed read.
    deadline = time.monotonic() + (DBUS_READ_PRIVILEGED_SECONDS if privileged else DBUS_READ_SECONDS)
    client.deadline = deadline
    # Only a privileged read widens the limit of the Polkit-authorized getters; any other keeps the base one.
    client.authorization_timeout = READ_PRIVILEGED_TIMEOUT_SECONDS if privileged else client.timeout

    def read(method, *args):
        if time.monotonic() >= deadline:
            raise FirewalldDBusError("timeout")
        result = method(*args)
        if time.monotonic() >= deadline:
            raise FirewalldDBusError("timeout")
        return result

    if not read(client.has_owner):
        payload.update(active=False, rulesLoaded=True)
        return payload
    default = read(client.get_default_zone)
    active = read(client.get_active_zones)
    zones = read(client.get_zones)
    if (not isinstance(default, str) or parse_firewalld_zones(default) != [default]
            or not isinstance(active, dict) or not isinstance(zones, (list, tuple))
            or any(not isinstance(zone, str) or parse_firewalld_zones(zone) != [zone]
                   for zone in [*zones, *active])):
        raise FirewalldDBusError("failed")
    rule_zones = list(dict.fromkeys([default, *active, *([requested_zone] if requested_zone else [])]))
    payload.update(active=True, zone=default, zones=list(dict.fromkeys([*zones, *rule_zones])),
                   ruleZones=rule_zones, activeZones=list(active),
                   interfaces=_interface_list(_dbus_bindings(active), default))
    # Even runtime detail getters require config.info on some distributions.
    # Omitting interactive flags does not prevent firewalld from asking Polkit.
    if not privileged:
        payload.update(needsAuth=True, rulesLoaded=False, rules=[], incoming="", outgoing="")
        return payload
    rules = []
    other_targets = {}
    rejecting = []
    try:
        for zone in rule_zones:
            settings = read(client.get_zone_settings, zone)
            lines = _dbus_zone_lines(zone, settings)
            rules.extend(_firewalld_zone_rules(zone, lines, vendor_dir))
            if _dbus_rejects_rest(settings):
                rejecting.append(zone)
        if time.monotonic() >= deadline:
            raise FirewalldDBusError("timeout")
        # The authorization is already granted: the zones that carry no rule here (not active, not asked for)
        # are read only for their target, so a zone that accepts everything is never left as "unknown".
        for zone in zones:
            if zone in rule_zones:
                continue
            try:
                settings = read(client.get_zone_settings, zone)
                other_targets.update(_dbus_zone_target(zone, settings))
                if _dbus_rejects_rest(settings):
                    rejecting.append(zone)
            except FirewalldDBusError as error:
                if error.kind == "failed":
                    # A zone that cannot be read (it vanished, its settings are not valid) stays unknown: it
                    # does not undo the rest of the read, nor send it to firewall-cmd and a second password.
                    # A read never classifies an error as cancelled or invalid_zone (only a write does).
                    continue
                if error.kind in ("denied", "timeout"):
                    # The rules are already read: the zones left are not asked for again (a new dialog per
                    # zone, or another wait) and stay unknown, with no firewall-cmd fallback. A closed
                    # dialog arrives here as denied. After a denial or a timeout the permanent read must
                    # not open another dialog either.
                    payload[_SKIP_PERMANENT_READ] = True
                    break
                # inactive and unavailable mean firewalld is gone or unreachable: the read as a whole fails.
                raise
    except FirewalldDBusError as error:
        if error.kind != "timeout":
            raise
        # Falling back to firewall-cmd would open a second dialog for the same password.
        payload.update(ok=False, needsAuth=True, rulesLoaded=False, messageKey="firewall.timeout",
                       detail=str(error))
        return payload
    payload.update(active=True, zone=default, zones=list(dict.fromkeys([*zones, *rule_zones])),
                   ruleZones=rule_zones, rules=rules, rulesLoaded=True, rejectingZones=rejecting,
                   zoneTargets={**other_targets, **_rule_zone_targets(rules)})
    return payload


def _read_firewalld(payload, bins, runner, privileged, no_new_privs, vendor_dir, dbus_client=None, requested_zone=""):
    try:
        return _read_firewalld_dbus(payload, dbus_client or FirewalldClient(runner=runner), vendor_dir, requested_zone, privileged=privileged)
    except FirewalldDBusError as error:
        if error.kind == "inactive":
            payload.update(active=False, rulesLoaded=True)
            return payload
        dbus_error = error
    result = _read_firewalld_cmd(payload, bins, runner, privileged, no_new_privs, vendor_dir, requested_zone)
    if not result["rulesLoaded"]:
        result["detail"] = "; ".join(filter(None, (result["detail"], str(dbus_error))))
        if not result["ok"] and result["messageKey"] == "firewall.read_failed":
            result["messageKey"] = {
                "timeout": "firewall.timeout",
                "denied": "firewall.denied",
                "unavailable": "firewall.unavailable",
            }.get(dbus_error.kind, result["messageKey"])
    return result


def _read_firewalld_cmd(payload, bins, runner, privileged, no_new_privs, vendor_dir, requested_zone=""):
    firewall_cmd = bins["firewall_cmd"]
    state = runner([firewall_cmd, "--state"], timeout=3)
    active = state.returncode == 0 and state.stdout.strip() == "running"
    inactive = state.returncode == 252 or state.stdout.strip() == "not running"
    if not active and not inactive and bins.get("systemctl"):
        unit = runner([bins["systemctl"], "is-active", "firewalld.service"], timeout=3)
        active = unit.returncode == 0 and unit.stdout.strip() == "active"
        inactive = unit.stdout.strip() in {"inactive", "failed"}
    payload["active"] = active
    if not active:
        payload["rulesLoaded"] = inactive
        if not inactive:
            payload["ok"] = False
            payload["messageKey"] = "firewall.read_failed"
            payload["detail"] = _failure_detail(state)
        return payload

    zone_res = runner([firewall_cmd, "--get-default-zone"], timeout=3)
    default_zone = zone_res.stdout.strip() if zone_res.returncode == 0 else ""
    if parse_firewalld_zones(default_zone) != [default_zone] or not default_zone:
        default_zone = ""
    zones_res = runner([firewall_cmd, "--get-zones"], timeout=3)
    payload["zone"] = default_zone
    payload["zones"] = parse_firewalld_zones(zones_res.stdout) if zones_res.returncode == 0 else []

    if not privileged:
        active_res = runner([firewall_cmd, "--get-active-zones"], timeout=3)
        active_zones = []
        # Unreadable bindings are unknown: never present them as the default zone.
        if active_res.returncode == 0:
            active_zones, bound = _cli_active_zones(active_res.stdout)
            payload["interfaces"] = _interface_list(bound, default_zone)
        payload.update(needsAuth=True, rulesLoaded=False, rules=[], incoming="", outgoing="",
                       activeZones=list(active_zones),
                       ruleZones=list(dict.fromkeys(([default_zone] if default_zone else []) + active_zones)))
        payload["zones"] = list(dict.fromkeys([*payload["zones"], *payload["ruleZones"]]))
        return payload

    argv = [firewall_cmd, "--list-all-zones"]
    # firewall-cmd may open the Polkit dialog itself: it gets the time to type the password.
    result = runner(argv, timeout=READ_PRIVILEGED_TIMEOUT_SECONDS)
    if result.timed_out:
        # The password was not given in time: the authorization is still pending, the read did not fail.
        payload.update(ok=False, needsAuth=True, messageKey="firewall.timeout", detail=_failure_detail(result))
        return payload
    if result.returncode and privileged and _needs_auth_error(result):
        if not bins.get("pkexec"):
            payload.update(ok=False, needsAuth=True, messageKey="firewall.pkexec_missing",
                           detail=_failure_detail(result))
            return payload
        result = _run_privileged(runner, [bins["pkexec"], *argv], bins, no_new_privs=no_new_privs,
                                 timeout=READ_PRIVILEGED_TIMEOUT_SECONDS)
        if result.returncode:
            payload.update(ok=False, needsAuth=True, messageKey=_classify_privileged_failure(result),
                           detail=_failure_detail(result))
            return payload

    payload["needsAuth"] = result.returncode != 0 and _needs_auth_error(result)
    stray = []
    sections = _firewalld_zone_sections(result.stdout, stray) if result.returncode == 0 else {}
    # The full listing names every binding; a partial one does not.
    bound = _cli_bindings(sections, stray) if sections else None
    if not default_zone:
        default_zone = next((zone for zone, lines in sections.items() if "(default" in lines[0]), "")
    if bound is None:
        active_res = runner([firewall_cmd, "--get-active-zones"], timeout=3)
        if active_res.returncode == 0:
            bound = _cli_active_zones(active_res.stdout)[1]
    if not sections or default_zone not in sections:
        zone_flag = ["--zone=" + default_zone] if default_zone else []
        default_result = runner([firewall_cmd, *zone_flag, "--list-all"], timeout=READ_PRIVILEGED_TIMEOUT_SECONDS)
        if default_result.returncode == 0:
            default_stray = []
            default_sections = _firewalld_zone_sections(default_result.stdout, default_stray)
            stray.extend([line for line in default_stray if line not in stray])
            if default_sections:
                default_zone = next(iter(default_sections))
                sections.update(default_sections)
        elif not sections:
            payload["detail"] = _failure_detail(default_result) or _failure_detail(result)
            payload["needsAuth"] = (_needs_auth_error(result) or _needs_auth_error(default_result)
                                    or default_result.timed_out)
            if default_result.timed_out:
                # Like the listing of every zone: the password was not given in time.
                payload.update(ok=False, messageKey="firewall.timeout")
            elif not payload["needsAuth"]:
                payload.update(ok=False, messageKey="firewall.read_failed")
            return payload
    if not sections:
        payload.update(ok=False, messageKey="firewall.read_failed",
                       detail=_failure_detail(result))
        return payload

    payload["zone"] = default_zone
    if bound is not None:
        payload["interfaces"] = _interface_list(bound, default_zone)
    payload["zones"] = list(dict.fromkeys([*payload["zones"], *sections]))
    rule_zones = [default_zone] if default_zone in sections else []
    for zone, lines in sections.items():
        if zone not in rule_zones and "active)" in lines[0]:
            rule_zones.append(zone)
    if requested_zone and requested_zone in sections and requested_zone not in rule_zones:
        rule_zones.append(requested_zone)
    payload["ruleZones"] = rule_zones
    payload["activeZones"] = [zone for zone, lines in sections.items() if "active)" in lines[0]]
    payload["rules"] = [
        rule for zone in rule_zones for rule in _firewalld_zone_rules(zone, sections[zone], vendor_dir)
    ]
    payload["rules"] += [_unrecognized_entry(line, "".join(("unrecognized:", str(index))))
                         for index, line in enumerate(stray)]
    payload["rulesLoaded"] = bool(rule_zones or stray)
    # The listing of every zone states the target of each one: the saved files need no read.
    payload["zoneTargets"] = _listed_zone_targets(sections)
    payload["rejectingZones"] = _listed_rejecting_zones(sections, payload["zoneTargets"])
    return payload


def _compared_with_permanent(rule):
    """Entries listed from the permanent configuration too: an unrecognized one is never left out."""
    return rule["kind"] in {"port", "service"} or rule.get("unrecognized", False)


def _read_permanent(payload, bins, runner, vendor_dir):
    """Read persistence once; unknown configuration must never look empty."""
    payload.update(permanentRules=[], permanentLoaded=False)
    if not payload["active"] or not payload["rulesLoaded"] or not bins.get("firewall_cmd"):
        return payload
    # The permanent configuration has its own Polkit action: this read may ask for the password too.
    result = runner([bins["firewall_cmd"], "--permanent", "--list-all-zones"],
                    timeout=READ_PRIVILEGED_TIMEOUT_SECONDS)
    stray = []
    sections = _firewalld_zone_sections(result.stdout, stray) if result.returncode == 0 else {}
    if not sections or any(zone not in sections for zone in payload["ruleZones"]):
        return payload
    permanent = [rule for zone in payload["ruleZones"]
                 for rule in _firewalld_zone_rules(zone, sections[zone], vendor_dir)
                 if _compared_with_permanent(rule)]
    permanent += [_unrecognized_entry(line, "".join(("unrecognized:", str(index))))
                  for index, line in enumerate(stray)]
    # Unrecognized ids are positions, which mean something else in the other configuration.
    for rule in permanent:
        if rule["kind"] == "rule":
            rule["id"] = "permanent:" + rule["id"]

    def identity(rule):
        # The whole value, not the text cut for display.
        return {(rule.get("zone", ""), rule["kind"], item) for item in rule.get("match") or [rule["target"]]}

    runtime_ids = set().union(*map(identity, payload["rules"]))
    permanent_ids = set().union(*map(identity, permanent))
    for rule in payload["rules"]:
        if _compared_with_permanent(rule):
            rule.update(runtime=True, permanent=identity(rule) <= permanent_ids)
    for rule in permanent:
        rule.update(runtime=identity(rule) <= runtime_ids, permanent=True)
    payload.update(permanentRules=permanent, permanentLoaded=True)
    return payload


def read_status(
    *,
    privileged=False,
    binaries=None,
    runner=run_argv,
    exists=available,
    ufw_conf_path=UFW_CONF_PATH,
    ufw_default_path=UFW_DEFAULT_PATH,
    no_new_privs=None,
    firewalld_vendor_dir=FIREWALLD_VENDOR_DIR,
    firewalld_config_dir=FIREWALLD_CONFIG_DIR,
    dbus_client=None,
    firewalld_zone="",
    firewalld_cli=False,
    firewalld_permanent=True,
):
    if firewalld_zone:
        validate_zone(firewalld_zone)
    bins = detect_binaries(exists) if binaries is None else binaries
    ufw_files = _ufw_file_reader(ufw_conf_path, ufw_default_path)
    backend = detect_backend(bins, runner=runner, ufw_files=ufw_files)
    payload = _base_payload(backend, bins, exists=exists)
    if backend == "none":
        return payload
    payload["bootState"], payload["bootConfOff"], payload["bootConfFixable"] = read_boot_state(
        backend, bins, runner, ufw_files)
    if backend == "firewalld" and payload["bootState"] in {"masked", "masked_runtime"}:
        # systemd refuses to start a masked unit, also one masked only until the next boot:
        # activating cannot work until it is unmasked.
        payload["canSetEnabled"] = False

    if backend == "firewalld":
        if firewalld_cli:
            payload = _read_firewalld_cmd(payload, bins, runner, False, no_new_privs, firewalld_vendor_dir)
        else:
            payload = _read_firewalld(payload, bins, runner, privileged, no_new_privs, firewalld_vendor_dir, dbus_client, firewalld_zone)
        # What firewalld reported wins; the files cover the zones it did not list, and a directory the user cannot
        # read leaves a zone unknown (the window warns), never the target of the package.
        payload["zoneTargets"] = _firewalld_zone_targets(
            payload["zones"], firewalld_vendor_dir, firewalld_config_dir, known=payload.get("zoneTargets"))
        # A refused or pending authorization (denied, timeout) would get a second dialog from the permanent read.
        skip_permanent_read = payload.pop(_SKIP_PERMANENT_READ, False)
        # Permanent queries use the config API and may trigger Polkit themselves.
        # Only an explicit authorized load may inspect that configuration.
        if privileged and firewalld_permanent and not skip_permanent_read:
            return _read_permanent(payload, bins, runner, firewalld_vendor_dir)
        return payload

    # backend == "ufw"
    ufw = bins["ufw"]
    # None when unreadable: an empty file is read.
    ufw_conf_text, ufw_default_text = ufw_files()
    # Unreadable, or beyond what is read of them: the files do not say whether ufw is on.
    conf_unknown = ufw_files_enabled(ufw_conf_text, ufw_default_text) is None
    conf = parse_ufw_config_files(ufw_conf_text, ufw_default_text, include_routed=True)
    _set_ufw_rules(payload, conf)
    if privileged:
        if not bins.get("pkexec"):
            payload.update(ok=False, needsAuth=True, messageKey="firewall.pkexec_missing")
            return payload
        cmd = argv_privileged_status("ufw", binaries=bins)
        status_res = _run_privileged(runner, cmd, bins, no_new_privs=no_new_privs, timeout=WRITE_TIMEOUT_SECONDS)
        if status_res.returncode != 0:
            payload.update(ok=False, needsAuth=True, messageKey=_classify_privileged_failure(status_res),
                           detail=_failure_detail(status_res))
            return payload
    else:
        status_res = runner([ufw, "status", "verbose"], timeout=8)
    if status_res.returncode == 0 and status_res.stdout.strip():
        parsed = parse_ufw_status(status_res.stdout)
        for key in ("incoming", "outgoing", "routed"):
            parsed[key] = parsed[key] or conf[key]
        if parsed["active"] is None:
            parsed["active"] = conf["active"]
        _set_ufw_rules(payload, parsed)
        payload["rulesLoaded"] = True
        return payload

    # The readable configuration still supplies default policies. The unit is asked only when
    # ufw.conf cannot be read at all: ufw.service stays active (RemainAfterExit) with ENABLED=no,
    # so its answer must never replace ufw's own reading of a file that is there.
    if ufw_conf_text is None and bins.get("systemctl"):
        unit = runner([bins["systemctl"], "is-active", "ufw.service"], timeout=5)
        if unit.returncode == 0 and unit.stdout.strip() == "active":
            payload["active"] = True
    if payload["active"] or conf_unknown:
        payload["needsAuth"] = True
        payload["rulesLoaded"] = False
    else:
        payload["needsAuth"] = False
        payload["rulesLoaded"] = True
    return payload


def _firewalld_runtime_target(action, args):
    """Validate the arguments of a firewalld rule action; return (target, zone)."""
    if action == "add-port" and 2 <= len(args) <= 3:
        return format_port_spec("firewalld", args[0], args[1]), (args[2] if len(args) == 3 else "")
    if action == "remove-port" and 1 <= len(args) <= 2:
        return validate_firewalld_port_spec(args[0]), (args[1] if len(args) == 2 else "")
    if action in {"add-service", "remove-service"} and 1 <= len(args) <= 2:
        target = (validate_common_service(args[0])["firewalld"] if action == "add-service"
                  else validate_firewalld_service(args[0]))
        return target, (args[1] if len(args) == 2 else "")
    raise FirewallError("firewall.action_invalid")


def _perform_firewalld_runtime(action, args, client, read, permanent_write=None):
    """Write runtime and optional persistence, then return an independent snapshot."""
    zone = ""
    error_key = ""
    detail = ""
    try:
        # Validate all user input before even resolving the default zone.
        target, zone = _firewalld_runtime_target(action, args)
        if zone != "":
            validate_zone(zone)
        else:
            zone = validate_zone(client.get_default_zone())
        if action.endswith("port"):
            port, protocol = target.rsplit("/", 1)
            method = client.add_port if action == "add-port" else client.remove_port
            method(zone, port, protocol)
        else:
            method = client.add_service if action == "add-service" else client.remove_service
            method(zone, target)
    except FirewallError as error:
        error_key = str(error)
        zone = ""  # Invalid data must not reach the read transport either.
    except FirewalldDBusError as error:
        error_key = {
            "denied": "firewall.runtime_denied",
            "cancelled": "firewall.runtime_cancelled",
            "already_enabled": "firewall.runtime_already_exists",
            "not_enabled": "firewall.runtime_not_enabled",
            "unavailable": "firewall.unavailable",
            "invalid_zone": "firewall.zone_invalid",
        }.get(error.kind, "firewall.runtime_uncertain")
        detail = str(error)

    # A separate persistence write is safe only after a definite runtime result.
    permanent_error = ""
    if permanent_write and (not error_key or error_key in {
            "firewall.runtime_already_exists", "firewall.runtime_not_enabled"}):
        error_key = ""
        try:
            result = permanent_write(zone, target)
            if result.returncode:
                permanent_error = _classify_write_failure(result)
                detail = _failure_detail(result)
        except FirewallError as error:
            permanent_error = str(error)
        if permanent_error:
            detail = permanent_error + (": " + detail if detail else "")
    # Never retry an ambiguous runtime write through a different transport.
    state = read(zone)
    if error_key:
        state.update(ok=False, messageKey=error_key, detail=detail)
    elif not state["ok"] or not state["rulesLoaded"] or zone not in state["ruleZones"]:
        state.update(ok=False, messageKey="firewall.runtime_uncertain")
    else:
        kind = "port" if action.endswith("port") else "service"
        present = any(
            rule.get("zone") == zone and rule.get("kind") == kind and rule.get("target") == target
            for rule in state["rules"]
        )
        if present != action.startswith("add-"):
            state.update(ok=False, messageKey="firewall.runtime_uncertain")
        else:
            state["messageKey"] = "firewall.rule_added" if present else "firewall.rule_removed"
    if permanent_write and error_key in {"", "firewall.runtime_uncertain", "firewall.unavailable"}:
        kind = "port" if action.endswith("port") else "service"
        desired = action.startswith("add-")

        def matches(rule):
            return rule.get("zone") == zone and rule.get("kind") == kind and rule.get("target") == target

        runtime_ok = (state.get("rulesLoaded") and zone in state.get("ruleZones", [])
                      and any(matches(rule) for rule in state["rules"]) == desired)
        permanent_ok = (state.get("permanentLoaded")
                        and any(matches(rule) for rule in state["permanentRules"]) == desired)
        if runtime_ok and permanent_ok:
            state.update(ok=True, messageKey="firewall.rule_added" if desired else "firewall.rule_removed",
                         detail="")
        else:
            known = (state.get("rulesLoaded") and zone in state.get("ruleZones", [])
                     and state.get("permanentLoaded"))
            state.update(ok=False, messageKey=permanent_error or (
                "firewall.rule_partial" if known and runtime_ok != permanent_ok
                else "firewall.rule_uncertain"), detail=detail)
    return state


FIREWALLD_RULE_ACTIONS = ("add-port", "remove-port", "add-service", "remove-service")


def _split_scope(args):
    """Split the trailing --permanent/--runtime flag; return (arguments, permanent)."""
    args = list(args)
    permanent = bool(args and args[-1] == "--permanent")
    if args and args[-1] in {"--permanent", "--runtime"}:
        args.pop()
    return args, permanent


def _interface_args(args, client):
    """Return (interface, zone, target, rejects_rest) of a set-interface action.

    The zone keeps filtering; target and rejects_rest are those read in execution (see read_filtering_zone).
    """
    if len(args) != 2:
        raise FirewallError("firewall.action_invalid")
    interface = validate_interface(args[0])
    zone, target, rejects_rest = read_filtering_zone(client, args[1])
    return interface, zone, target, rejects_rest


def _perform_firewalld_interface(args, client, read, permanent_write):
    """Bind an interface to a zone now, optionally persist it, then read it back."""
    args, permanent = _split_scope(args)
    interface = zone = error_key = permanent_error = detail = ""
    try:
        interface, zone, _target, _rejects_rest = _interface_args(args, client)
        client.change_zone_of_interface(zone, interface)
    except FirewallError as error:
        error_key = str(error)
    except FirewalldDBusError as error:
        # Already bound there: nothing to change now, persistence may still be missing.
        if error.kind != "already_enabled":
            error_key = {
                "denied": "firewall.runtime_denied",
                "cancelled": "firewall.runtime_cancelled",
                "unavailable": "firewall.unavailable",
                "invalid_zone": "firewall.zone_invalid",
            }.get(error.kind, "firewall.runtime_uncertain")
            detail = str(error)

    # Persistence only follows a definite runtime result.
    if permanent and not error_key:
        try:
            result = permanent_write(zone, interface)
            if result.returncode:
                permanent_error = _classify_write_failure(result)
                detail = _failure_detail(result)
        except FirewallError as error:
            permanent_error = str(error)
        if permanent_error:
            detail = permanent_error + (": " + detail if detail else "")

    state = read()
    current = next((item["zone"] for item in state["interfaces"] if item["name"] == interface), "")
    if error_key:
        state.update(ok=False, messageKey=error_key, detail=detail)
    elif not state["ok"] or current != zone:
        state.update(ok=False, messageKey=permanent_error or "firewall.change_uncertain", detail=detail)
    elif permanent_error:
        # The missing-agent key is what offers the terminal retry; an uncertain write is not "partial".
        state.update(ok=False, detail=detail, messageKey=(
            permanent_error if permanent_error in {
                "firewall.polkit_agent_missing", "firewall.timeout_uncertain", "firewall.change_uncertain"}
            else "firewall.interface_partial"))
    else:
        state["messageKey"] = "firewall.interface_saved"
    return state


def _preview_zone(zone, default_zone):
    # An action without a zone resolves the default zone before writing; show it resolved.
    return validate_zone(zone if zone != "" else default_zone)


def _preview_interface(args):
    """(interface, zone) of a set-interface preview, checked by name only (see preview_dbus)."""
    if len(args) != 2:
        raise FirewallError("firewall.action_invalid")
    return validate_interface(args[0]), validate_not_open_zone(args[1])


def preview_command(action, args, *, backend, binaries=None, default_zone=""):
    """Return exactly the privileged argv (``pkexec`` first) the action would run.

    No privilege is used and nothing is executed or changed. It reuses the argv constructors that perform_action
    uses. Actions that only use D-Bus, and firewalld rule changes limited to the running state, run no argv and
    give []. The backend is passed in; the caller already detected it and no capability is probed. Nothing is
    read from firewalld (see preview_dbus).
    """
    bins = detect_binaries() if binaries is None else binaries
    args = list(args)
    if backend == "firewalld" and action in {"set-zone", "set-enabled"}:
        return []
    if backend == "firewalld" and action == "set-interface":
        args, permanent = _split_scope(args)
        interface, zone = _preview_interface(args)
        return _interface_permanent_argv(zone, interface, bins) if permanent else []
    if backend == "firewalld" and action in FIREWALLD_RULE_ACTIONS:
        args, permanent = _split_scope(args)
        target, zone = _firewalld_runtime_target(action, args)
        if not permanent:
            return []
        return argv_firewalld_permanent(action, _preview_zone(zone, default_zone), target, binaries=bins)
    return _privileged_command(action, args, backend, bins)[0]


def preview_dbus(action, args, *, backend, default_zone=""):
    """Return the D-Bus call (see firewalld_dbus.preview_call) of a firewalld action, or None.

    A zone of set-zone or set-interface is only checked by its name: reading its settings may ask for the
    password, so perform_action does it, after the confirmation, and refuses one that accepts everything.
    """
    args = list(args)
    if backend != "firewalld":
        return None
    if action == "set-zone" and len(args) == 1:
        return _dbus.preview_call("setDefaultZone", validate_not_open_zone(args[0]))
    if action == "set-enabled" and args == ["on"]:
        return _dbus.preview_call("StartUnit", "firewalld.service", "replace")
    if action == "set-interface":
        interface, zone = _preview_interface(_split_scope(args)[0])
        return _dbus.preview_call("changeZoneOfInterface", zone, interface)
    if action not in FIREWALLD_RULE_ACTIONS:
        return None
    args, _permanent = _split_scope(args)
    target, zone = _firewalld_runtime_target(action, args)
    zone = _preview_zone(zone, default_zone)
    adding = action.startswith("add-")
    if action.endswith("port"):
        port, protocol = target.rsplit("/", 1)
        call = _dbus.FirewalldClient._port_args(zone, port, protocol)
        return _dbus.preview_call("addPort", *call, 0) if adding else _dbus.preview_call("removePort", *call)
    call = _dbus.FirewalldClient._service_args(zone, target)
    return _dbus.preview_call("addService", *call, 0) if adding else _dbus.preview_call("removeService", *call)


def _masked_wrapped(argv, binaries, env):
    # Technical detail: the real systemd-run wrapper, session variable values and the random part of
    # the unit name shown as "…".
    # Returns (argv, hidden): hidden tells the card that values were left out on purpose.
    wrapped = wrap_privileged_argv(argv, binaries, env=env)
    masked = []
    hidden = False
    for item in wrapped:
        if item.startswith("--unit="):
            # A new random name on every launch: showing this one would not name the real unit.
            item = "--unit=" + privileged_unit.UNIT_PREFIX + "….service"
            hidden = True
        if item.startswith("--setenv=") and item not in {"--setenv=" + fixed for fixed in LANGUAGE_ENV}:
            item = item.split("=", 2)[0] + "=" + item.split("=", 2)[1] + "=…"
            hidden = True
        masked.append(item)
    return masked, hidden


def preview_action(action, args, *, backend, binaries=None, default_zone="", env=None):
    """Return the exact, ordered steps a confirmed action would run.

    Each step is a D-Bus call (``type: "dbus"``, no copyable command) or a
    privileged argv (``type: "argv"``, with its shell-quoted ``command``). Raises
    FirewallError for anything perform_action would reject.

    It runs, changes and reads nothing: no D-Bus client is created, so no password is asked before the person
    confirms. The zones that accept everything are refused by perform_action, which reads them from firewalld.
    """
    bins = detect_binaries() if binaries is None else binaries
    steps = []
    call = preview_dbus(action, args, backend=backend, default_zone=default_zone)
    if call is not None:
        steps.append(call)
    argv = preview_command(action, args, backend=backend, binaries=bins, default_zone=default_zone)
    if argv:
        details, hidden = _masked_wrapped(argv, bins, env)
        steps.append({
            "type": "argv",
            "argv": argv,
            "command": shlex.join(argv),
            "details": shlex.join(details),
            "detailsMasked": hidden,
            "copyable": True,
        })
    if not steps:
        raise FirewallError("firewall.action_invalid")
    return {"ok": True, "steps": steps}


def _privileged_command(action, args, backend, bins):
    """Return (argv, success message key) of the pkexec step for one action."""
    if action == "set-enabled" and len(args) == 1 and args[0] == "on":
        return argv_set_enabled(backend, True, binaries=bins), "firewall.enabled_saved"
    if action == "set-policy" and len(args) == 2 and backend == "ufw":
        return argv_set_policy(args[0], args[1], binaries=bins), "firewall.policy_saved"
    if action == "add-port" and 2 <= len(args) <= 3:
        zone = args[2] if len(args) == 3 else ""
        return argv_add_port(backend, args[0], args[1], zone=zone, binaries=bins), "firewall.rule_added"
    if action == "remove-port" and 1 <= len(args) <= 2:
        zone = args[1] if len(args) == 2 else ""
        return argv_remove_port(backend, args[0], zone=zone, binaries=bins), "firewall.rule_removed"
    if action == "add-service" and 1 <= len(args) <= 2:
        zone = args[1] if len(args) == 2 else ""
        return argv_add_service(backend, args[0], zone=zone, binaries=bins), "firewall.rule_added"
    if action == "remove-service" and 1 <= len(args) <= 2 and backend == "firewalld":
        zone = args[1] if len(args) == 2 else ""
        return argv_remove_service(args[0], zone=zone, binaries=bins), "firewall.rule_removed"
    if action == "remove-rule" and len(args) == 3 and backend == "ufw":
        return argv_remove_ufw_rule(args[0], args[1], args[2], binaries=bins), "firewall.rule_removed"
    if action == "save-permanent" and len(args) == 0 and backend == "firewalld":
        return argv_firewalld_runtime_to_permanent(binaries=bins), "firewall.permanent_saved"
    raise FirewallError("firewall.action_invalid")


def _save_refusal(client):
    """(message key, zone) that refuses saving the running configuration; ("", "") when it may be saved.

    Saving copies what runs now: the default zone and every zone in use (with an interface or a source) are
    read from firewalld itself (its target and rich rules, which the zone files cannot tell the user). One that
    accepts everything, or whose target cannot be read, is not saved, and the message names it. A zone with the
    target ACCEPT whose rules end in a reject of the rest (NetworkManager's shared connections, libvirt) filters
    and does not stop the saving. With firewalld not running there is nothing to read: firewall-cmd reports it.
    A bus that cannot be read (no python-gi and no gdbus, or no system bus) is a target that cannot be known:
    nothing is saved.
    """
    # These reads may ask for the password: the person needs time to type it.
    client.deadline = time.monotonic() + DBUS_READ_PRIVILEGED_SECONDS
    client.authorization_timeout = READ_PRIVILEGED_TIMEOUT_SECONDS
    zone = ""

    def named():
        # The name goes into a message: only a valid zone name is shown.
        try:
            return validate_zone(zone)
        except FirewallError:
            return ""

    try:
        default, active = client.get_default_zone(), client.get_active_zones()
        if not isinstance(active, dict):
            raise FirewalldDBusError("failed")
        for zone in dict.fromkeys([default, *active]):
            read_filtering_zone(client, zone)
    except FirewallError as error:
        if str(error) == "firewall.zone_open_refused":
            return "firewall.save_open_refused", named()
        if str(error) == "firewall.zone_target_unknown" and named():
            return "firewall.save_unknown_refused", named()
        return str(error), ""
    except FirewalldDBusError as error:
        # Only firewalld not running leaves nothing to check (firewall-cmd says it). "unavailable" also means no
        # python-gi and no gdbus, or an unreachable system bus: nothing would have been checked, so it fails closed.
        if error.kind == "inactive":
            return "", ""
        return ("firewall.save_unknown_refused", named()) if named() else ("firewall.zone_target_unknown", "")
    finally:
        client.deadline = None
    return "", ""


def perform_action(
    action,
    args,
    *,
    binaries=None,
    runner=run_argv,
    exists=available,
    ufw_conf_path=UFW_CONF_PATH,
    ufw_default_path=UFW_DEFAULT_PATH,
    no_new_privs=None,
    dbus_client=None,
    backend=None,
):
    """Run one change. `backend` is the one the caller already detected and validated the change for."""
    bins = detect_binaries(exists) if binaries is None else binaries
    if backend is None:
        backend = detect_backend(bins, runner=runner, ufw_conf_path=ufw_conf_path, ufw_default_path=ufw_default_path)
    if backend == "none":
        payload = _base_payload("none", bins, exists=exists)
        payload["ok"] = False
        payload["messageKey"] = "firewall.backend_unsupported"
        return payload
    if backend not in BACKENDS:
        # A value that is not a detected backend must never fall through to the ufw path.
        payload = _base_payload("none", bins, exists=exists)
        payload["ok"] = False
        payload["messageKey"] = "firewall.action_invalid"
        return payload

    if backend == "firewalld" and action in {"set-zone", "set-enabled"}:
        client = dbus_client or FirewalldClient(runner=runner)
        # Reading the zone may ask for the password: the person needs time to type it.
        client.authorization_timeout = READ_PRIVILEGED_TIMEOUT_SECONDS
        error_key = ""
        detail = ""
        try:
            if action == "set-zone" and len(args) == 1:
                client.set_default_zone(read_filtering_zone(client, args[0])[0])
            elif action == "set-enabled" and len(args) == 1 and args[0] == "on":
                client.set_enabled(True)
            else:
                raise FirewallError("firewall.action_invalid")
        except FirewallError as error:
            error_key = str(error)
        except FirewalldDBusError as error:
            error_key = {
                "denied": "firewall.auth_failed",
                "cancelled": "firewall.auth_cancelled",
                "unavailable": "firewall.unavailable",
                "invalid_zone": "firewall.zone_invalid",
            }.get(error.kind, "firewall.change_uncertain")
            detail = str(error)
        # Even an ambiguous result is read back, never retried via pkexec.
        state = read_status(
            privileged=False, binaries=bins, runner=runner, exists=exists,
            ufw_conf_path=ufw_conf_path, ufw_default_path=ufw_default_path,
            no_new_privs=no_new_privs, dbus_client=client,
            # Keep the immediate systemd job readback on the CLI status path.
            firewalld_cli=action == "set-enabled",
        )
        if error_key:
            state.update(ok=False, messageKey=error_key, detail=detail)
        elif (not state["ok"]
              or (action == "set-zone" and state["zone"] != args[0])
              or (action == "set-enabled" and not state["active"])):
            # systemd returns a queued job; acceptance alone is not success.
            state.update(ok=False, messageKey="firewall.change_uncertain")
        else:
            state["messageKey"] = ("firewall.zone_saved" if action == "set-zone" else
                                   "firewall.enabled_saved")
        return state

    if backend == "firewalld" and action == "set-interface":
        client = dbus_client or FirewalldClient(runner=runner)
        client.authorization_timeout = READ_PRIVILEGED_TIMEOUT_SECONDS  # as for set-zone

        def read_interfaces():
            return read_status(
                privileged=False, binaries=bins, runner=runner, exists=exists,
                ufw_conf_path=ufw_conf_path, ufw_default_path=ufw_default_path,
                no_new_privs=no_new_privs, dbus_client=client,
            )

        def write_interface(zone, interface):
            # The target is read again at the privileged boundary, never taken from the earlier step.
            _zone, target, rejects_rest = read_filtering_zone(client, zone)
            cmd = argv_firewalld_interface_permanent(
                zone, interface, binaries=bins, target=target, rejects_rest=rejects_rest)
            return _run_privileged(runner, cmd, bins, no_new_privs=no_new_privs)

        return _perform_firewalld_interface(args, client, read_interfaces, write_interface)

    if backend == "firewalld" and action in {"add-port", "remove-port", "add-service", "remove-service"}:
        client = dbus_client or FirewalldClient(runner=runner)

        def read(zone):
            return read_status(
                privileged=bool(zone), firewalld_permanent=permanent, binaries=bins, runner=runner, exists=exists,
                ufw_conf_path=ufw_conf_path, ufw_default_path=ufw_default_path,
                no_new_privs=no_new_privs, dbus_client=client, firewalld_zone=zone,
            )

        args, permanent = _split_scope(args)

        def write_permanent(zone, target):
            # Revalidate at the privileged boundary; never copy all runtime rules.
            cmd = argv_firewalld_permanent(action, zone, target, binaries=bins)
            return _run_privileged(runner, cmd, bins, no_new_privs=no_new_privs)

        return _perform_firewalld_runtime(action, args, client, read,
                                         write_permanent if permanent else None)

    if backend == "firewalld" and action == "save-permanent" and not args:
        # What runs now is what gets saved: a default zone or an interface zone that accepts everything is not.
        refusal, refused_zone = _save_refusal(dbus_client or FirewalldClient(runner=runner))
        if refusal:
            state = read_status(
                privileged=False, binaries=bins, runner=runner, exists=exists,
                ufw_conf_path=ufw_conf_path, ufw_default_path=ufw_default_path,
                no_new_privs=no_new_privs,
            )
            state.update(ok=False, messageKey=refusal, messageZone=refused_zone)
            return state

    try:
        cmd, success_key = _privileged_command(action, args, backend, bins)
    except FirewallError as error:
        state = read_status(
            privileged=False,
            binaries=bins,
            runner=runner,
            exists=exists,
            ufw_conf_path=ufw_conf_path,
            ufw_default_path=ufw_default_path,
            no_new_privs=no_new_privs,
        )
        state["ok"] = False
        state["messageKey"] = str(error)
        return state

    result = _run_privileged(runner, cmd, bins, no_new_privs=no_new_privs)
    state = read_status(
        privileged=False,
        binaries=bins,
        runner=runner,
        exists=exists,
        ufw_conf_path=ufw_conf_path,
        ufw_default_path=ufw_default_path,
        no_new_privs=no_new_privs,
    )
    if result.returncode != 0:
        state["ok"] = False
        state["messageKey"] = _classify_write_failure(result)
        state["detail"] = _failure_detail(result)
        return state

    if action == "set-enabled" and not state.get("active"):
        # The helper returned 0 but the readback still shows it inactive.
        state["ok"] = False
        state["messageKey"] = "firewall.change_uncertain"
        return state

    state["ok"] = True
    state["messageKey"] = success_key
    return state
