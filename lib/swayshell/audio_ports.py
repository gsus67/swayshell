"""Physical ports of the audio devices, read and switched through pactl.

PipeWire's QML API lists devices but neither their ports nor the card profiles, so
the audio panels ask pactl when they open and after each change. Every name travels
as its own argument (there is no shell) and is checked against the current listing
before it is used. The listing that answers a change is read once the devices of the
card are back; what cannot be read is said in the answer, so the panels keep what
they knew.
"""

import contextlib
import json
import os
import subprocess
import sys
import time

PACTL = "/usr/bin/pactl"
TIMEOUT = 5
MAX_ENTRIES = 64
# A new profile creates its devices asynchronously.
PROFILE_ATTEMPTS = 15
PROFILE_DELAY = 0.2
# No new attempt starts this many seconds into a request, however long pactl takes.
WAIT_LIMIT = 15
# Going back to the previous profile starts when the wait is over: it has its own tries.
RESTORE_ATTEMPTS = 3
# direction: (pactl object, pactl listing, profile counter, opposite counter)
DIRECTIONS = {"output": ("sink", "sinks", "sinks", "sources"),
              "input": ("source", "sources", "sources", "sinks")}
# TypeError: pactl output of a shape nothing above expects.
ERRORS = (OSError, subprocess.SubprocessError, ValueError, TypeError)
# A call that fails this way may work next time: refused, too slow or unreadable.
NOT_YET = (subprocess.CalledProcessError, subprocess.TimeoutExpired, ValueError)
# A profile change is also tried again when pactl could not be run.
CHANGE_ERRORS = (OSError, subprocess.SubprocessError, ValueError)


class UnexpectedOutput(TypeError, ValueError):
    """A JSON value of another type than pactl writes: still caught as unreadable (ValueError)."""


def run_pactl(arguments):
    return subprocess.run(  # noqa: S603 - fixed executable, argument list, no shell
        [PACTL, *arguments], capture_output=True, encoding="utf-8", errors="replace",
        timeout=TIMEOUT, check=True, env={**os.environ, "LC_ALL": "C.UTF-8"},
    ).stdout


def _safe(name):
    """A name pactl can receive as an argument without reading it as an option."""
    return isinstance(name, str) and 0 < len(name) <= 256 and name.isprintable() and not name.startswith("-")


def _text(value):
    return value.strip() if isinstance(value, str) else ""


def _mapping(value):
    return value if isinstance(value, dict) else {}


def _named(value):
    """Name and data of each item, whether pactl wrote an object or an array."""
    if isinstance(value, dict):
        items = list(value.items())
    elif isinstance(value, list):
        items = [(item.get("name"), item) for item in value if isinstance(item, dict)]
    else:
        items = []
    return [(name, data) for name, data in items if _safe(name) and isinstance(data, dict)]


def _load(run, listing):
    data = json.loads(run(["-f", "json", "list", listing]))
    if not isinstance(data, list):
        raise UnexpectedOutput("unexpected pactl output")
    return [item for item in data if isinstance(item, dict)]


def _name_key(name):
    """What follows the kind: alsa_card.X and alsa_output.X.* share X, as bluez_* do."""
    return _text(name).partition(".")[2]


def _belongs(device, card, cards):
    properties = _mapping(device.get("properties"))
    device_name, device_alsa = properties.get("device.name"), properties.get("alsa.card")
    if device_name is not None and device_name == card.get("name"):
        return True
    alsa = _mapping(card.get("properties")).get("alsa.card")
    if alsa is not None and device_alsa == alsa:
        return True
    if device_name is not None or device_alsa is not None:
        return False  # The device says which card it has, and it is not this one.
    # Only the node name is left. A second card of the same model is X.2: the longest key wins.
    device_key = _name_key(device.get("name"))
    keys = [key for key in (_name_key(other.get("name")) for other in cards)
            if key and (device_key == key or device_key.startswith(key + "."))]
    return bool(keys) and _name_key(card.get("name")) == max(keys, key=len)


def _port_direction(name):
    # virtual-surround-7.1 (Sennheiser GSX) is an alsa-card-profile output path.
    if name.startswith(("[Out]", "virtual-surround-")) or "output" in name:
        return "output"
    if name.startswith("[In]") or "input" in name:
        return "input"
    return ""


def _card_direction(profiles, port_name, port):
    """Direction of a card port. When the name says none, the only one that all its
    profiles offer, or "" while that does not tell either."""
    known = _port_direction(port_name)
    if known:
        return known
    having = [profiles[name] for name in _profiles_of(port) if name != "off" and name in profiles]
    offered = [direction for direction, spec in DIRECTIONS.items()
               if having and all(_number(profile.get(spec[2])) > 0 for profile in having)]
    return offered[0] if len(offered) == 1 else ""


def _available(port):
    return port.get("availability") != "not available"


def _number(value):
    return value if isinstance(value, (int, float)) else 0


def _is_monitor(device):
    """A monitor source repeats a sink: no profile counts it among its sources."""
    return (_mapping(device.get("properties")).get("device.class") == "monitor"
            or _text(device.get("name")).endswith(".monitor"))


def _device_ports(device, direction):
    """Ports a device offers in its direction. A monitor source is not an input: it
    repeats its sink's ports, also those whose name says no direction."""
    if direction == "input" and _is_monitor(device):
        return []
    return [(name, port) for name, port in _named(device.get("ports"))
            if _port_direction(name) in ("", direction)]


def _profiles_of(port):
    listed = port.get("profiles")
    return [name for name in listed if isinstance(name, str)] if isinstance(listed, list) else []


def _best_profile(card, port, direction, last_resort=False):
    """The profile that exposes the port and disturbs the other direction least.
    ``last_resort`` also admits unavailable profiles, behind every available one."""
    wanted, opposite = DIRECTIONS[direction][2:]
    profiles = dict(_named(card.get("profiles")))
    current = card.get("active_profile")
    active = profiles.get(current, {}) if isinstance(current, str) else {}
    # The plugged ports of the other direction behind each profile. Profile names
    # such as "HiFi (...)" do not say which ones a profile keeps.
    others = {}
    for name, data in _named(card.get("ports")):
        if _card_direction(profiles, name, data) not in ("", direction) and _available(data):
            for profile in _profiles_of(data):
                others.setdefault(profile, set()).add(name)
    current_others = others.get(current, set()) if isinstance(current, str) else set()

    def rank(name):
        profile = profiles[name]
        keeps = not _number(active.get(opposite)) or _number(profile.get(opposite)) > 0
        available = profile.get("available") is not False
        ports = others.get(name, set())
        lost = len(current_others - ports)
        # With nothing plugged to keep, or when this profile keeps none of it,
        # a profile that brings a plugged port is better.
        match = bool(ports) if _number(active.get(opposite)) and not (current_others & ports) else ports == current_others
        return available, keeps, -lost, match, _number(profile.get("priority"))

    candidates = [name for name in _profiles_of(port)
                  if name != "off" and name in profiles
                  and (last_resort or profiles[name].get("available") is not False)
                  and _number(profiles[name].get(wanted)) > 0]
    return max(candidates, key=rank, default=None)


def _entry(port_name, port, **values):
    return {"node": "", "card": "", "profile": "", "port": port_name,
            "label": _text(port.get("description")) or port_name, "detail": "",
            "active": False, "available": _available(port), **values}


def _opposite(direction):
    return "input" if direction == "output" else "output"


def _exposed(devices, direction, card, cards):
    """Ports of the card that have a device in ``direction``."""
    return {name for device in devices if _belongs(device, card, cards)
            for name, _ in _device_ports(device, direction)}


def _owner(device, cards):
    """Name of the device's card. Without the card listing only the device can say it."""
    if cards is None:
        name = _mapping(device.get("properties")).get("device.name")
        return name if _safe(name) else ""
    return next((card["name"] for card in cards
                 if _safe(card.get("name")) and _belongs(device, card, cards)), "")


def _entries(direction, listed, cards):
    """``listed`` holds the devices of each direction; ``cards`` is None when unread."""
    entries = []
    devices, other = listed[direction], _opposite(direction)
    for device in devices:
        node = device.get("name")
        if not _safe(node):
            continue
        owner = _owner(device, cards)
        for port_name, port in _device_ports(device, direction):
            entries.append(_entry(port_name, port, node=node, card=owner,
                                  active=port_name == device.get("active_port")))
    # Ports of a card that only get a device after switching its profile.
    for card in cards or []:
        if not _safe(card.get("name")):
            continue
        # A card port has a single direction: a device of the other one settles it.
        taken = _exposed(devices, direction, card, cards) | _exposed(listed[other], other, card, cards)
        detail = _text(_mapping(card.get("properties")).get("device.description"))
        profiles = dict(_named(card.get("profiles")))
        for port_name, port in _named(card.get("ports")):
            if (_card_direction(profiles, port_name, port) not in ("", direction)
                    or port_name in taken or not _available(port)):
                continue
            profile = _best_profile(card, port, direction)
            if _safe(profile):
                entries.append(_entry(port_name, port, card=card["name"], profile=profile, detail=detail))
    return entries[:MAX_ENTRIES]


def snapshot(run=run_pactl):
    """The ports there are; ``partial`` when the cards could not be read, so the ports
    behind other profiles are missing."""
    try:
        cards = _load(run, "cards")
    except (subprocess.SubprocessError, ValueError):
        cards = None  # Device ports still work without the card listing.
    listed = {direction: _load(run, spec[1]) for direction, spec in DIRECTIONS.items()}
    result = {"ok": True, **{direction + "s": _entries(direction, listed, cards) for direction in DIRECTIONS}}
    if cards is None:
        result["partial"] = True
    return result


def set_port(direction, node, port, card_name="", run=run_pactl, sleep=time.sleep, make_default=False,
             clock=time.monotonic, deadline=None):
    """Switch the port of a device; ``make_default`` when the panel could not prefer it
    itself. A profile change that ran first may have removed the device: the card and
    the port then still say what was asked. No change starts past the deadline."""
    if deadline is None:
        deadline = clock() + WAIT_LIMIT
    try:
        known = snapshot(run)[direction + "s"]
    except NOT_YET:
        if not card_name:
            raise
        known = []  # Not yet: the card can still tell where the port is.
    if clock() >= deadline:
        return False
    if any(entry["node"] == node and entry["port"] == port for entry in known if node):
        kind = DIRECTIONS[direction][0]
        try:
            run([f"set-{kind}-port", node, port])
            if make_default:
                if clock() >= deadline:
                    return False
                run([f"set-default-{kind}", node])
            return True
        except NOT_YET:
            pass  # The device may have gone since the listing: its card can bring it back.
    return bool(card_name) and set_profile(direction, card_name, port, run=run, sleep=sleep, clock=clock,
                                           deadline=deadline)


def _use_exposed_port(direction, card_name, port, run, late):
    """Default to the card's device with the port. False: not yet, as no device has it,
    a pactl call failed while the devices were changing or it is ``late`` to change
    anything; None: no such card."""
    kind, listing = DIRECTIONS[direction][:2]
    try:
        cards = _load(run, "cards")
        card = next((item for item in cards if item.get("name") == card_name), None)
        if card is None:
            return None
        for device in _load(run, listing):
            node = device.get("name")
            if _safe(node) and _belongs(device, card, cards) and port in dict(_device_ports(device, direction)):
                if device.get("active_port") != port:
                    if late():
                        return False
                    run([f"set-{kind}-port", node, port])
                if late():
                    return False
                run([f"set-default-{kind}", node])
                return True
    except NOT_YET:
        pass
    return False


def _in_other_direction(direction, card, cards, port_name, run):
    """Whether a device of the other direction has the port. A card port has a single
    direction, so it cannot be used in this one then."""
    other = _opposite(direction)
    return port_name in _exposed(_load(run, DIRECTIONS[other][1]), other, card, cards)


def _profile_for(direction, card_name, port_name, run):
    """How to get a requested port, or None when it cannot be used: the profile to switch
    to, or "" to stay on the active one (it has the port and its device is still on the
    way); the profile to go back to if the switch is no use, or None; and, for a port
    whose direction nothing settles yet, the card and the cards, else None. An unplugged
    port is not listed as a choice, but it can still be the way back to the device that
    had it."""
    cards = _load(run, "cards")
    card = next((item for item in cards if item.get("name") == card_name), None)
    port = dict(_named(card.get("ports"))).get(port_name) if card and _safe(card_name) else None
    if port is None:
        return None
    profiles = dict(_named(card.get("profiles")))
    known = _card_direction(profiles, port_name, port)
    if known not in ("", direction) or _in_other_direction(direction, card, cards, port_name, run):
        return None
    current = card.get("active_profile")
    if current in _profiles_of(port):
        active = profiles.get(current, {})
        if _number(active.get(DIRECTIONS[direction][2])) > 0:
            return "", None, None
    profile = _best_profile(card, port, direction, last_resort=True)
    if profile is None:
        return None
    previous = current if _safe(current) and current in profiles else None
    return profile, previous, None if known else (card, cards)


def _attempts(clock, deadline):
    """The tries of a wait: PROFILE_ATTEMPTS at most, and none starts past the deadline."""
    for _ in range(PROFILE_ATTEMPTS):
        if clock() >= deadline:
            return
        yield


def _change_profile(card_name, profile, run):
    """Ask for a card profile. True when pactl took it, False when the call failed and None
    when pactl did not answer in time, so the change may have applied."""
    try:
        run(["set-card-profile", card_name, profile])
    except subprocess.TimeoutExpired:
        return None
    except CHANGE_ERRORS:
        return False
    return True


def _restore(card_name, profile, run, sleep):
    """Go back to the profile in force before a switch, unless the card is gone; True when
    pactl took the change, None when it did not and one of the tries got no answer, so it
    may have applied, else False. It does not raise: the request has failed already."""
    unanswered = False
    for number in range(RESTORE_ATTEMPTS):
        if number:
            sleep(PROFILE_DELAY)
        taken = _change_profile(card_name, profile, run)
        if taken:
            return True
        unanswered = unanswered or taken is None
        with contextlib.suppress(*ERRORS):  # While the cards cannot be read, keep trying.
            if all(card.get("name") != card_name for card in _load(run, "cards")):
                break
    return None if unanswered else False


def _of_profile(device, direction, profile, card_ports):
    """Whether the device can be one of ``profile``, not one that an earlier profile has
    not removed yet. A profile named after its mappings ("output:X+input:Y") settles it;
    else the profiles of the device's ports do, and a device that tells neither counts."""
    mapping = _mapping(device.get("properties")).get("device.profile.name")
    prefix = direction + ":"
    mappings = [part[len(prefix):] for part in profile.split("+") if part.startswith(prefix)]
    if mappings and isinstance(mapping, str):
        return mapping in mappings
    listed = [_profiles_of(card_ports[name]) for name, _ in _named(device.get("ports")) if name in card_ports]
    return not any(listed) or any(profile in profiles for profiles in listed)


def _complete(card_name, profile, run):
    """Whether the card says it is on ``profile``, if one is given, and has the devices
    that its active profile offers. True too when the card is gone."""
    cards = _load(run, "cards")
    card = next((item for item in cards if item.get("name") == card_name), None)
    if card is None:
        return True
    name = card.get("active_profile")
    if profile and name != profile:
        return False
    expected = dict(_named(card.get("profiles"))).get(name, {}) if isinstance(name, str) else {}
    card_ports = dict(_named(card.get("ports")))
    for direction, (_, listing, counter, _) in DIRECTIONS.items():
        count = _number(expected.get(counter))
        if count and count > sum(_belongs(device, card, cards) and not _is_monitor(device)
                                 and _of_profile(device, direction, name, card_ports)
                                 for device in _load(run, listing)):
            return False
    return True


def _settle(card_name, profile, run, sleep, clock, deadline):
    """Wait, within the deadline of the request, for the devices of both directions that a
    switch or a restore creates one by one, so the listing that follows has them. It does
    not raise: the outcome of the request is already known."""
    for _ in _attempts(clock, deadline):
        try:
            if _complete(card_name, profile, run):
                return
        except NOT_YET:
            pass  # The devices may be changing.
        except ERRORS:
            return  # Waiting cannot mend this.
        sleep(PROFILE_DELAY)


def set_profile(direction, card_name, port, run=run_pactl, sleep=time.sleep, clock=time.monotonic,
                deadline=None):
    """Use a port that had no device when asked. The card may have changed while the
    request waited, so the profile is chosen now and changed only if the port needs it.
    ``deadline`` is that of a request that began earlier."""
    if deadline is None:
        deadline = clock() + WAIT_LIMIT
    if clock() >= deadline:
        return False

    def late():
        return clock() >= deadline

    used = _use_exposed_port(direction, card_name, port, run, late)
    if used is not False:
        return used is True
    for _ in _attempts(clock, deadline):
        try:
            choice = _profile_for(direction, card_name, port, run)
            break
        except NOT_YET:
            sleep(PROFILE_DELAY)  # Not yet: the devices may be changing.
    else:
        return False
    if choice is None:
        return False
    profile, previous, unsettled = choice
    pending, asked = bool(profile), False
    failure = None
    try:
        for _ in _attempts(clock, deadline):
            if pending:
                asked = True
                pending = not _change_profile(card_name, profile, run)
            used = _use_exposed_port(direction, card_name, port, run, late)
            if used is not False:
                break
            try:
                if unsettled and _in_other_direction(direction, *unsettled, port, run):
                    break  # It will not show up in this direction.
            except NOT_YET:
                pass
            sleep(PROFILE_DELAY)
    except ERRORS as error:
        failure = error
    restored = False
    if used is False and asked and previous:
        restored = _restore(card_name, previous, run, sleep)  # The port could not be used.
    # Whatever stays in force after asking for a change, its devices are on the way.
    if asked or used:
        # The profile pactl last took. When that is unsure, whatever the card says is
        # active: nothing asked; a change refused or unanswered with no restore taken
        # after it (none possible, or refused too); or a restore left unanswered.
        expected = previous if restored else profile if restored is False and asked and not pending else ""
        _settle(card_name, expected, run, sleep, clock, deadline)
    if failure:
        raise failure
    return used is True


def _listing(run, sleep, clock, deadline):
    """The listing that answers a request, read again while a call fails and the deadline
    allows; it is read at least once. None when the devices could not be listed; partial
    when only the cards could not."""
    known = None
    for number in range(PROFILE_ATTEMPTS):
        if number:
            if clock() >= deadline:
                break
            sleep(PROFILE_DELAY)
            if clock() >= deadline:
                break
        try:
            known = snapshot(run)
        except NOT_YET:
            continue
        except ERRORS:
            break  # Waiting cannot mend this.
        if "partial" not in known:
            break
    return known


def main(arguments, run=run_pactl, sleep=time.sleep, clock=time.monotonic):
    """``list``, ``port DIRECTION NODE PORT [CARD]``, ``default-port`` with the same
    arguments or ``profile DIRECTION CARD PORT``. ``ok`` says how the request went;
    ``listed`` is False when there is no listing to replace the known one."""
    failed = {"ok": False, "listed": False, "outputs": [], "inputs": []}
    done = True
    deadline = clock() + WAIT_LIMIT
    try:
        if len(arguments) in (4, 5) and arguments[0] in ("port", "default-port") and arguments[1] in DIRECTIONS:
            done = set_port(*arguments[1:], run=run, sleep=sleep, clock=clock, deadline=deadline,
                            make_default=arguments[0] == "default-port")
        elif len(arguments) == 4 and arguments[0] == "profile" and arguments[1] in DIRECTIONS:
            done = set_profile(*arguments[1:], run=run, sleep=sleep, clock=clock, deadline=deadline)
        elif arguments != ["list"]:
            return failed
    except ERRORS:
        done = False  # A failed change still lists what is there.
    result = _listing(run, sleep, clock, deadline)
    if result is None:
        return {**failed, "ok": done and arguments != ["list"]}
    return {**result, "ok": done}


if __name__ == "__main__":
    json.dump(main(sys.argv[1:]), sys.stdout)
