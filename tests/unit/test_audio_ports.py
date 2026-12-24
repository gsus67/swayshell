"""pactl listings and port switching, with a fake pactl."""

import contextlib
import copy
import io
import json
import os
import runpy
import subprocess
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tests.unit import profile_env  # noqa: F401 - throwaway profile

sys.path.insert(0, str(ROOT / "lib"))

from swayshell import audio_ports

CARD = "alsa_card.pci-0000_00_1f.3"
SINK = "alsa_output.pci-0000_00_1f.3.analog-stereo"
HDMI_SINK = "alsa_output.pci-0000_00_1f.3.hdmi-stereo"
SOURCE = "alsa_input.pci-0000_00_1f.3.analog-stereo"
ANALOG = "output:analog-stereo+input:analog-stereo"
HDMI = "output:hdmi-stereo+input:analog-stereo"
HDMI2_SINK = "alsa_output.pci-0000_00_1f.3.hdmi-stereo-extra1"
HDMI2 = "output:hdmi-stereo-extra1+input:analog-stereo"
SURROUND_SINK = "alsa_output.pci-0000_00_1f.3.analog-surround71"
SURROUND = "output:analog-surround71+input:analog-stereo"
# A port of alsa-card-profile with neither "output" nor "input" in its name, and a made-up one.
NAMELESS_PORTS = ("virtual-surround-7.1", "headset-surround")


def port(description, availability="availability unknown", **values):
    return {"description": description, "availability": availability, **values}


def device(name, ports, active):
    return {"name": name, "properties": {"device.name": CARD}, "active_port": active,
            "ports": [{"name": key, **value} for key, value in ports.items()]}


def monitor(sink_name, ports, active):
    """As pactl lists it: a source of the sink's card that repeats the sink's ports."""
    result = device(sink_name + ".monitor", ports, active)
    result["monitor_of_sink"] = sink_name
    result["properties"]["device.class"] = "monitor"
    return result


SPEAKER_PORTS = {"analog-output-speaker": port("Speakers"),
                 "analog-output-headphones": port("Headphones", "not available")}
CARDS = [{
    "name": CARD,
    "properties": {"device.description": "Built-in Audio"},
    "active_profile": ANALOG,
    "profiles": {
        "off": {"sinks": 0, "sources": 0, "priority": 0, "available": True},
        ANALOG: {"sinks": 1, "sources": 1, "priority": 6565, "available": True},
        "output:hdmi-stereo": {"sinks": 1, "sources": 0, "priority": 9000, "available": True},
        HDMI: {"sinks": 1, "sources": 1, "priority": 5965, "available": True},
    },
    "ports": {
        **{name: {**value, "profiles": [ANALOG]} for name, value in SPEAKER_PORTS.items()},
        "hdmi-output-0": port("HDMI", "available", profiles=["output:hdmi-stereo", HDMI]),
        "hdmi-output-1": port("HDMI 2", "not available", profiles=["off"]),
        "analog-input-mic": port("Microphone", profiles=[ANALOG, HDMI]),
    },
}]


class FakePactl:
    def __init__(self):
        self.calls = []
        self.cards = copy.deepcopy(CARDS)
        self.sinks = [device(SINK, SPEAKER_PORTS, "analog-output-speaker")]
        self.sources = [device(SOURCE, {"analog-input-mic": port("Microphone")}, "analog-input-mic"),
                        monitor(SINK, SPEAKER_PORTS, "analog-output-speaker")]

    def __call__(self, arguments):
        if arguments[:3] == ["-f", "json", "list"]:
            return json.dumps(getattr(self, arguments[3]))
        self.calls.append(arguments)
        if arguments[0] == "set-card-profile":
            # As with real pactl, the card then says that profile and has its sink.
            for card in self.cards:
                if card["name"] == arguments[1]:
                    card["active_profile"] = arguments[2]
            if arguments[2] == ANALOG:
                self.sinks = [device(SINK, SPEAKER_PORTS, "analog-output-speaker")]
            else:
                self.sinks = [device(HDMI_SINK, {"hdmi-output-0": port("HDMI", "available")}, "hdmi-output-0")]
        return ""


def keeps_the_microphone(card, profile):
    """The microphone port is also one of ``profile``."""
    mic = card["ports"]["analog-input-mic"]
    mic["profiles"] = [*mic["profiles"], profile]


class SwitchingPactl(FakePactl):
    """A card profile change that leaves the given cards or sinks behind."""

    def __init__(self, **after):
        super().__init__()
        self.after = after

    def __call__(self, arguments):
        output = super().__call__(arguments)
        if arguments[0] == "set-card-profile":
            self.sinks = [device(SINK, SPEAKER_PORTS, "analog-output-speaker")]
            vars(self).update(self.after)
        return output


class TwoHdmiPactl(FakePactl):
    """A second HDMI port behind its own profile; the active profile follows each switch."""

    def __init__(self):
        super().__init__()
        self.cards[0]["profiles"][HDMI2] = {"sinks": 1, "sources": 1, "priority": 5865, "available": True}
        self.cards[0]["ports"]["hdmi-output-1"] = port("HDMI 2", "available", profiles=[HDMI2])
        keeps_the_microphone(self.cards[0], HDMI2)

    def __call__(self, arguments):
        output = super().__call__(arguments)
        if arguments[0] == "set-card-profile" and arguments[2] == HDMI2:
            self.sinks = [device(HDMI2_SINK, {"hdmi-output-1": port("HDMI 2")}, "hdmi-output-1")]
        return output


class RefusingPactl(FakePactl):
    def __call__(self, arguments):
        if arguments[0].startswith("set-"):
            raise subprocess.CalledProcessError(1, audio_ports.PACTL)
        return super().__call__(arguments)


class VanishingPactl(FakePactl):
    """The sink goes away between the listing and the port change."""

    vanished = False

    def __call__(self, arguments):
        if arguments[0] == "set-sink-port" and not self.vanished:
            self.vanished = True
            self.cards[0]["active_profile"] = HDMI
            self.sinks = [device(HDMI_SINK, {"hdmi-output-0": port("HDMI")}, "hdmi-output-0")]
            raise subprocess.CalledProcessError(1, audio_ports.PACTL)
        return super().__call__(arguments)


class BusyPactl(FakePactl):
    """Fails ``times`` calls with ``refused``: a change, or a listing after one."""

    def __init__(self, refused, times, failure="refused"):
        super().__init__()
        self.refused, self.times, self.failure = refused, times, failure

    def __call__(self, arguments):
        if self.times and self.refused in arguments and (self.calls or self.refused.startswith("set-")):
            self.times -= 1
            return fail(self.failure)
        return super().__call__(arguments)


class MicBackPactl(FakePactl):
    """An output-only profile is active: the source returns with the next profile."""

    def __init__(self):
        super().__init__()
        self.cards[0]["active_profile"] = "output:hdmi-stereo"
        self.cards[0]["ports"]["analog-input-mic"]["availability"] = "not available"
        self.sources = [monitor(HDMI_SINK, {"hdmi-output-0": port("HDMI", "available")}, "hdmi-output-0")]

    def __call__(self, arguments):
        output = super().__call__(arguments)
        if arguments[0] == "set-card-profile":
            mic = port("Microphone", "not available")
            self.sources = [device(SOURCE, {"analog-input-mic": mic}, "analog-input-mic")]
        return output


class HifiPactl(FakePactl):
    """UCM names: the profile does not say which directions it keeps, only its ports do."""

    def __init__(self, active, profiles):
        """``profiles``: name to (priority, port names)."""
        super().__init__()
        card = self.cards[0]
        card["active_profile"] = active
        card["profiles"] = {name: {"sinks": 1, "sources": 1, "priority": priority, "available": True}
                            for name, (priority, _) in profiles.items()}
        names = [name for _, listed in profiles.values() for name in listed]
        card["ports"] = {name: port(name, profiles=[profile for profile, (_, listed) in profiles.items()
                                                    if name in listed])
                         for name in names}
        self.sinks, self.sources = [], []

    def __call__(self, arguments):
        output = super().__call__(arguments)
        if arguments[0] == "set-card-profile":
            self.sinks = [device(HDMI_SINK, {"[Out] HDMI": port("HDMI")}, "[Out] HDMI")]
        return output


def outputs(result):
    return [(entry["node"], entry["profile"], entry["port"], entry["active"], entry["available"])
            for entry in result["outputs"]]


class NamelessPortPactl(FakePactl):
    """A card port whose name says no direction, behind its own profile (as a Sennheiser
    GSX has); ``sources`` is what that profile offers in the other direction."""

    def __init__(self, name, sources=1):
        super().__init__()
        self.name = name
        self.cards[0]["profiles"][SURROUND] = {"sinks": 1, "sources": sources,
                                               "priority": 5000, "available": True}
        self.cards[0]["ports"][name] = port("Surround", profiles=[SURROUND])
        if sources:
            keeps_the_microphone(self.cards[0], SURROUND)

    def __call__(self, arguments):
        output = super().__call__(arguments)
        if arguments[0] == "set-card-profile" and arguments[2] == SURROUND:
            ports = {self.name: port("Surround")}
            self.sinks = [device(SURROUND_SINK, ports, self.name)]
            self.sources = [self.sources[0], monitor(SURROUND_SINK, ports, self.name)]
        return output


# A second card of the same model: its name extends the first one.
CARD2 = CARD + ".2"
SINK2 = "alsa_output.pci-0000_00_1f.3.2.hdmi-stereo"


def two_cards(pactl, identified):
    """Add the second card, with an HDMI sink listed first; ``identified`` keeps device.name."""
    def sink(name, card_name):
        result = device(name, {"hdmi-output-0": port("HDMI")}, "hdmi-output-0")
        result["properties"] = {"device.name": card_name} if identified else {}
        return result

    pactl.cards.append({"name": CARD2, "properties": {}, "profiles": {}, "ports": {}})
    return sink(SINK2, CARD2), sink(HDMI_SINK, CARD)


SURROUND_SOURCE = "alsa_input.pci-0000_00_1f.3.analog-surround71"


def behind_surround(pactl, name):
    """Add a card port that says no direction behind a profile that offers both."""
    pactl.cards[0]["profiles"][SURROUND] = {"sinks": 1, "sources": 1, "priority": 5000, "available": True}
    pactl.cards[0]["ports"][name] = port("Surround", profiles=[SURROUND])
    keeps_the_microphone(pactl.cards[0], SURROUND)
    return pactl


# The ways one pactl call fails on its own.
FAILURES = ("refused", "timeout", "bad json")
# The ways one profile change fails on its own.
CHANGE_FAILURES = ("refused", "timeout", "missing", "invalid")


def fail(failure):
    """What a pactl call that fails that way does."""
    if failure == "bad json":
        return "{"
    if failure == "timeout":
        raise subprocess.TimeoutExpired(audio_ports.PACTL, audio_ports.TIMEOUT)
    if failure == "missing":
        raise FileNotFoundError(audio_ports.PACTL)
    if failure == "shape":
        raise TypeError("unexpected shape")
    if failure == "invalid":
        raise ValueError("unreadable pactl output")
    raise subprocess.CalledProcessError(1, audio_ports.PACTL)


def broken_after_change(pactl, listing, failure):
    """``pactl`` whose loads of ``listing`` all fail once something was changed."""
    def run(arguments):
        if pactl.calls and arguments[-2:] == ["list", listing]:
            return fail(failure)
        return pactl(arguments)

    return run


def flaky(pactl, listing, *failures, failure="refused"):
    """``pactl`` whose loads of ``listing`` with those numbers, from 1, fail."""
    loads = []

    def run(arguments):
        if arguments[-2:] == ["list", listing]:
            loads.append(listing)
            if len(loads) in failures:
                return fail(failure)
        return pactl(arguments)

    return run


class LatePactl(FakePactl):
    """A switch after which the sources are ``meanwhile`` until ``arrive``, the sleep, is called."""

    def __init__(self, meanwhile=()):
        super().__init__()
        self.meanwhile, self.back, self.pauses = list(meanwhile), None, []

    def __call__(self, arguments):
        output = super().__call__(arguments)
        if arguments[0] == "set-card-profile":
            self.back, self.sources = self.sources, self.meanwhile
        return output

    def arrive(self, delay):
        self.pauses.append(delay)
        if self.back is not None:
            self.sources = self.back


def old_hdmi_sink():
    """The sink of the HDMI profile, still listed after leaving it."""
    return device(HDMI_SINK, {"hdmi-output-0": port("HDMI")}, "hdmi-output-0")


def other_card_source():
    result = device("alsa_input.usb-other.analog-stereo", {"analog-input-mic": port("Microphone")},
                    "analog-input-mic")
    result["properties"] = {"device.name": "alsa_card.usb-other"}
    return result


def nameless_monitor():
    """A monitor that only its name tells apart."""
    result = monitor(HDMI_SINK, {"hdmi-output-0": port("HDMI")}, "hdmi-output-0")
    del result["properties"]["device.class"]
    return result


def classed_monitor():
    """A monitor that only its class tells apart."""
    result = monitor(HDMI_SINK, {"hdmi-output-0": port("HDMI")}, "hdmi-output-0")
    result["name"] = "loopback"
    return result


class AudioPortsTests(unittest.TestCase):
    def test_lists_device_ports_and_ports_behind_another_profile(self):
        result = audio_ports.main(["list"], run=FakePactl())
        self.assertTrue(result["ok"])
        self.assertEqual(outputs(result), [
            (SINK, "", "analog-output-speaker", True, True),
            (SINK, "", "analog-output-headphones", False, False),
            # The profile keeps the microphone, although an output-only one has more priority.
            ("", HDMI, "hdmi-output-0", False, True),
        ])
        self.assertEqual(result["outputs"][2]["detail"], "Built-in Audio")
        # Device ports name their card too: it still finds them once the device is gone.
        self.assertEqual([entry["card"] for entry in result["outputs"]], [CARD] * 3)
        self.assertEqual([entry["port"] for entry in result["inputs"]], ["analog-input-mic"])

    def test_switches_a_listed_port_with_separate_arguments(self):
        pactl = FakePactl()
        result = audio_ports.main(["port", "output", SINK, "analog-output-headphones"], run=pactl)
        self.assertTrue(result["ok"])
        self.assertEqual(pactl.calls, [["set-sink-port", SINK, "analog-output-headphones"]])

    def test_a_listed_device_port_that_carries_its_card_only_switches_the_port(self):
        pactl = FakePactl()
        result = audio_ports.main(["port", "output", SINK, "analog-output-headphones", CARD], run=pactl)
        self.assertTrue(result["ok"])
        self.assertEqual(pactl.calls, [["set-sink-port", SINK, "analog-output-headphones"]])

    def test_a_port_whose_device_a_profile_switch_removed_switches_the_profile_back(self):
        pactl = FakePactl()
        # Both were clicked on the first listing: HDMI, and then the speaker it takes away.
        for arguments in (["profile", "output", CARD, "hdmi-output-0"],
                          ["port", "output", SINK, "analog-output-speaker", CARD]):
            self.assertTrue(audio_ports.main(arguments, run=pactl, sleep=lambda _: None)["ok"])
        self.assertEqual(pactl.calls, [["set-card-profile", CARD, HDMI], ["set-default-sink", HDMI_SINK],
                                       ["set-card-profile", CARD, ANALOG], ["set-default-sink", SINK]])

    def test_an_unplugged_port_switches_the_profile_back_after_hdmi(self):
        pactl = FakePactl()
        for arguments in (["profile", "output", CARD, "hdmi-output-0"],
                          ["port", "output", SINK, "analog-output-headphones", CARD]):
            self.assertTrue(audio_ports.main(arguments, run=pactl, sleep=lambda _: None)["ok"])
        self.assertEqual(pactl.calls, [["set-card-profile", CARD, HDMI], ["set-default-sink", HDMI_SINK],
                                       ["set-card-profile", CARD, ANALOG],
                                       ["set-sink-port", SINK, "analog-output-headphones"],
                                       ["set-default-sink", SINK]])

    def test_an_unplugged_input_port_brings_its_removed_source_back(self):
        pactl = MicBackPactl()
        result = audio_ports.main(["port", "input", SOURCE, "analog-input-mic", CARD],
                                  run=pactl, sleep=lambda _: None)
        self.assertTrue(result["ok"])
        self.assertEqual(pactl.calls, [["set-card-profile", CARD, HDMI], ["set-default-source", SOURCE]])

    def test_an_unavailable_profile_is_only_the_last_resort(self):
        for unavailable, chosen in (([HDMI], "output:hdmi-stereo"), ([HDMI, "output:hdmi-stereo"], HDMI)):
            with self.subTest(unavailable=unavailable):
                pactl = FakePactl()
                for name in unavailable:
                    pactl.cards[0]["profiles"][name]["available"] = False
                result = audio_ports.main(["profile", "output", CARD, "hdmi-output-0"],
                                          run=pactl, sleep=lambda _: None)
                self.assertTrue(result["ok"])
                self.assertEqual(pactl.calls[0], ["set-card-profile", CARD, chosen])

    def test_a_port_behind_unavailable_profiles_only_is_not_listed(self):
        pactl = FakePactl()
        for name in (HDMI, "output:hdmi-stereo"):
            pactl.cards[0]["profiles"][name]["available"] = False
        result = audio_ports.main(["list"], run=pactl)
        self.assertNotIn("hdmi-output-0", [entry["port"] for entry in result["outputs"]])

    def test_a_device_qml_does_not_know_yet_also_becomes_the_default(self):
        for direction, kind, node, name in (("output", "sink", SINK, "analog-output-headphones"),
                                            ("input", "source", SOURCE, "analog-input-mic")):
            for card in ([], [CARD]):
                with self.subTest(direction=direction, card=card):
                    pactl = FakePactl()
                    result = audio_ports.main(["default-port", direction, node, name, *card], run=pactl)
                    self.assertTrue(result["ok"])
                    self.assertEqual(pactl.calls, [[f"set-{kind}-port", node, name], [f"set-default-{kind}", node]])

    def test_a_port_whose_device_was_renamed_is_found_through_its_card(self):
        pactl = FakePactl()
        result = audio_ports.main(["port", "output", "gone", "analog-output-speaker", CARD], run=pactl)
        self.assertTrue(result["ok"])
        self.assertEqual(pactl.calls, [["set-default-sink", SINK]])

    def test_switches_an_input_port(self):
        pactl = FakePactl()
        self.assertTrue(audio_ports.main(["port", "input", SOURCE, "analog-input-mic"], run=pactl)["ok"])
        self.assertEqual(pactl.calls, [["set-source-port", SOURCE, "analog-input-mic"]])

    def test_rejects_names_that_are_not_listed(self):
        for arguments in (["port", "output", SINK, "--help"], ["port", "output", "other", "analog-output-speaker"],
                          ["port", "output", "", "hdmi-output-0"],
                          ["port", "output", "other", "analog-output-speaker", "other"],
                          ["port", "output", "other", "--help", CARD],
                          ["port", "output", SINK, "analog-output-speaker", CARD, "extra"],
                          ["profile", "output", CARD, HDMI, "hdmi-output-0"],
                          ["default-port", "output", "other", "analog-output-speaker"],
                          ["default-port", "output", SINK, "--help"],
                          ["profile", "output", CARD, "hdmi-output-1"], ["profile", "output", CARD, "--help"],
                          ["profile", "output", "other", "hdmi-output-0"],
                          ["profile", "output", "other", "analog-output-speaker"],
                          ["profile", "input", CARD, "analog-output-speaker"],
                          ["port", "video", SINK, "analog-output-speaker"], ["unload-module", "0"],
                          ["unload-module", "output", CARD, "hdmi-output-0"],
                          ["list", "output", CARD, "hdmi-output-0"]):
            with self.subTest(arguments=arguments):
                pactl = FakePactl()
                self.assertFalse(audio_ports.main(arguments, run=pactl)["ok"])
                self.assertEqual(pactl.calls, [])

    def test_a_port_that_says_no_direction_is_listed_behind_its_profile(self):
        for name in NAMELESS_PORTS:
            with self.subTest(name=name):
                result = audio_ports.main(["list"], run=NamelessPortPactl(name))
                self.assertIn(("", SURROUND, name, False, True), outputs(result))

    def test_a_port_that_says_no_direction_brings_its_removed_sink_back(self):
        for name in NAMELESS_PORTS:
            with self.subTest(name=name):
                pactl = NamelessPortPactl(name)
                result = audio_ports.main(["port", "output", SURROUND_SINK, name, CARD], run=pactl)
                self.assertTrue(result["ok"])
                self.assertEqual(pactl.calls, [["set-card-profile", CARD, SURROUND],
                                               ["set-default-sink", SURROUND_SINK]])

    def test_a_virtual_surround_port_is_an_output_only(self):
        name = "virtual-surround-7.1"
        pactl = NamelessPortPactl(name)
        result = audio_ports.main(["list"], run=pactl)
        self.assertNotIn(name, [entry["port"] for entry in result["inputs"]])
        self.assertFalse(audio_ports.main(["profile", "input", CARD, name], run=pactl)["ok"])
        self.assertEqual(pactl.calls, [])

    def test_a_port_that_says_no_direction_takes_the_one_all_its_profiles_offer(self):
        name = "headset-surround"
        pactl = NamelessPortPactl(name, sources=0)
        result = audio_ports.main(["list"], run=pactl)
        self.assertIn(name, [entry["port"] for entry in result["outputs"]])
        self.assertNotIn(name, [entry["port"] for entry in result["inputs"]])
        self.assertFalse(audio_ports.main(["profile", "input", CARD, name], run=pactl)["ok"])
        self.assertEqual(pactl.calls, [])

    def test_a_port_whose_profiles_offer_both_directions_is_listed_in_both(self):
        name = "headset-surround"
        result = audio_ports.main(["list"], run=NamelessPortPactl(name))
        for direction in ("outputs", "inputs"):
            with self.subTest(direction=direction):
                self.assertIn(name, [entry["port"] for entry in result[direction]])

    def test_a_direction_that_only_some_profiles_offer_is_not_the_ports(self):
        name = "headset-surround"
        # case: (counters of the second profile, extra profile names, direction, the other)
        cases = {
            "both and output only": ((1, 0), [], "output", "input"),
            "both and input only": ((0, 1), [], "input", "output"),
            # "off" offers nothing and says nothing about the port.
            "off among them": ((1, 0), ["off"], "output", "input"),
        }
        for case, ((sinks, sources), extra, direction, other) in cases.items():
            with self.subTest(case=case):
                pactl = behind_surround(FakePactl(), name)
                pactl.cards[0]["profiles"]["second"] = {"sinks": sinks, "sources": sources,
                                                        "priority": 1, "available": True}
                pactl.cards[0]["ports"][name]["profiles"] = [*extra, SURROUND, "second"]
                result = audio_ports.main(["list"], run=pactl)
                self.assertIn(name, [entry["port"] for entry in result[direction + "s"]])
                self.assertNotIn(name, [entry["port"] for entry in result[other + "s"]])
                self.assertFalse(audio_ports.main(["profile", other, CARD, name], run=pactl)["ok"])
                self.assertEqual(pactl.calls, [])

    def test_a_port_of_deduced_direction_is_kept_and_an_ambiguous_one_is_not(self):
        current, speaker, hdmi, name = "HiFi (Mic1, Speaker)", "[Out] Speaker", "[Out] HDMI", "headset-surround"
        with_it, without = "HiFi (HDMI, Headset)", "HiFi (HDMI, Mic2)"
        for deduced, chosen in ((True, with_it), (False, without)):
            with self.subTest(deduced=deduced):
                pactl = HifiPactl(current, {current: (100, [speaker, name]), with_it: (90, [hdmi, name]),
                                            without: (200, [hdmi, *(["[In] Mic2"] if deduced else [])])})
                if deduced:  # A profile with inputs only settles it.
                    pactl.cards[0]["profiles"]["rec"] = {"sinks": 0, "sources": 1,
                                                         "priority": 1, "available": True}
                    pactl.cards[0]["ports"][name]["profiles"].append("rec")
                result = audio_ports.main(["profile", "output", CARD, hdmi], run=pactl, sleep=lambda _: None)
                self.assertTrue(result["ok"])
                self.assertEqual(pactl.calls[0], ["set-card-profile", CARD, chosen])

    def test_a_port_that_a_device_already_has_is_not_offered_in_the_other_direction(self):
        name = "headset-surround"
        for direction, other, node in (("output", "input", SURROUND_SINK), ("input", "output", SURROUND_SOURCE)):
            with self.subTest(direction=direction):
                pactl, pauses = behind_surround(FakePactl(), name), []
                pactl.cards[0]["active_profile"] = SURROUND
                devices = pactl.sinks if direction == "output" else pactl.sources
                devices.append(device(node, {name: port("Surround")}, name))
                result = audio_ports.main(["list"], run=pactl)
                self.assertIn((node, name), [(entry["node"], entry["port"]) for entry in result[direction + "s"]])
                self.assertNotIn(name, [entry["port"] for entry in result[other + "s"]])
                result = audio_ports.main(["profile", other, CARD, name], run=pactl, sleep=pauses.append)
                self.assertFalse(result["ok"])
                self.assertEqual((pactl.calls, pauses), ([], []))

    def test_a_profile_is_restored_when_the_port_turns_out_to_be_of_the_other_direction(self):
        name = "headset-surround"
        pactl, pauses = NamelessPortPactl(name), []
        result = audio_ports.main(["profile", "input", CARD, name], run=pactl, sleep=pauses.append)
        self.assertFalse(result["ok"])
        self.assertEqual(pauses, [])
        self.assertEqual(pactl.calls, [["set-card-profile", CARD, SURROUND], ["set-card-profile", CARD, ANALOG]])

    def test_a_profile_is_restored_when_a_port_of_unknown_direction_never_appears(self):
        name = "headset-surround"
        for direction in ("output", "input"):
            with self.subTest(direction=direction):
                pactl, pauses = behind_surround(FakePactl(), name), []
                result = audio_ports.main(["profile", direction, CARD, name], run=pactl, sleep=pauses.append)
                self.assertFalse(result["ok"])
                self.assertEqual(pauses, [audio_ports.PROFILE_DELAY] * audio_ports.PROFILE_ATTEMPTS)
                self.assertEqual(pactl.calls, [["set-card-profile", CARD, SURROUND],
                                               ["set-card-profile", CARD, ANALOG]])

    def test_no_profile_is_restored_on_a_card_that_disappeared(self):
        name = "headset-surround"
        pactl = behind_surround(SwitchingPactl(cards=[]), name)
        result = audio_ports.main(["profile", "input", CARD, name], run=pactl, sleep=lambda _: None)
        self.assertFalse(result["ok"])
        self.assertEqual(pactl.calls, [["set-card-profile", CARD, SURROUND]])

    def test_a_port_of_a_card_listed_after_another_switches_its_profile_without_waiting(self):
        pactl, pauses = FakePactl(), []
        pactl.cards.insert(0, {"name": CARD2, "properties": {}, "profiles": {}, "ports": {}})
        result = audio_ports.main(["profile", "output", CARD, "hdmi-output-0"], run=pactl, sleep=pauses.append)
        self.assertTrue(result["ok"])
        self.assertEqual(pactl.calls, [["set-card-profile", CARD, HDMI], ["set-default-sink", HDMI_SINK]])
        self.assertEqual(pauses, [])

    def test_a_card_that_disappears_after_an_unanswered_first_reading_changes_nothing(self):
        pactl, loads = FakePactl(), []

        def run(arguments):
            if arguments[-2:] == ["list", "cards"]:
                loads.append(arguments)
                if len(loads) == 1:
                    pactl.cards = []
                    return fail("timeout")
            return pactl(arguments)

        result = audio_ports.main(["profile", "output", CARD, "hdmi-output-0"], run=run, sleep=lambda _: None)
        self.assertFalse(result["ok"])
        self.assertEqual(pactl.calls, [])

    def test_a_failed_check_of_the_other_direction_is_tried_again(self):
        name = "headset-surround"
        pactl, pauses = NamelessPortPactl(name), []
        # Outputs are listed before the switch, and then again to find the port there.
        result = audio_ports.main(["profile", "input", CARD, name],
                                  run=flaky(pactl, "sinks", 2), sleep=pauses.append)
        self.assertFalse(result["ok"])
        self.assertEqual(pauses, [audio_ports.PROFILE_DELAY])
        self.assertEqual(pactl.calls, [["set-card-profile", CARD, SURROUND], ["set-card-profile", CARD, ANALOG]])

    def test_a_profile_is_restored_when_listings_keep_failing_after_the_switch(self):
        name = "headset-surround"
        for failure in FAILURES:
            for direction, listing in (("output", "cards"), ("input", "cards"), ("input", "sources")):
                with self.subTest(failure=failure, direction=direction, listing=listing):
                    pactl = behind_surround(FakePactl(), name)
                    result = audio_ports.main(["profile", direction, CARD, name],
                                              run=broken_after_change(pactl, listing, failure),
                                              sleep=lambda _: None)
                    self.assertFalse(result["ok"])
                    self.assertEqual(pactl.calls, [["set-card-profile", CARD, SURROUND],
                                                   ["set-card-profile", CARD, ANALOG]])

    def test_a_profile_is_restored_after_an_error_that_waiting_cannot_mend(self):
        name = "headset-surround"
        for failure in ("missing", "shape"):
            with self.subTest(failure=failure):
                pactl, pauses = behind_surround(FakePactl(), name), []
                result = audio_ports.main(["profile", "output", CARD, name],
                                          run=broken_after_change(pactl, "cards", failure), sleep=pauses.append)
                self.assertFalse(result["ok"])
                self.assertEqual(pauses, [])
                self.assertEqual(pactl.calls, [["set-card-profile", CARD, SURROUND],
                                               ["set-card-profile", CARD, ANALOG]])

    def test_a_failed_restore_does_not_hide_the_error_that_asked_for_it(self):
        name = "headset-surround"
        pactl = behind_surround(FakePactl(), name)
        broken = broken_after_change(pactl, "cards", "missing")

        def run(arguments):
            if arguments == ["set-card-profile", CARD, ANALOG]:
                pactl.calls.append(arguments)
                return fail("refused")
            return broken(arguments)

        with self.assertRaises(FileNotFoundError):
            audio_ports.set_profile("output", CARD, name, run=run, sleep=lambda _: None)
        self.assertEqual(pactl.calls, [["set-card-profile", CARD, SURROUND],
                                       *([["set-card-profile", CARD, ANALOG]] * audio_ports.RESTORE_ATTEMPTS)])

    def test_a_profile_change_that_times_out_is_awaited_as_it_may_have_applied(self):
        pactl = FakePactl()

        def run(arguments):
            output = pactl(arguments)
            return fail("timeout") if arguments[0] == "set-card-profile" else output

        result = audio_ports.main(["profile", "output", CARD, "hdmi-output-0"], run=run, sleep=lambda _: None)
        self.assertTrue(result["ok"])
        self.assertEqual(pactl.calls, [["set-card-profile", CARD, HDMI], ["set-default-sink", HDMI_SINK]])

    def test_a_profile_change_that_times_out_without_effect_is_undone(self):
        name = "headset-surround"
        pactl, pauses = behind_surround(FakePactl(), name), []

        def run(arguments):
            output = pactl(arguments)
            return fail("timeout") if arguments == ["set-card-profile", CARD, SURROUND] else output

        result = audio_ports.main(["profile", "output", CARD, name], run=run, sleep=pauses.append)
        self.assertFalse(result["ok"])
        self.assertEqual(pauses, [audio_ports.PROFILE_DELAY] * audio_ports.PROFILE_ATTEMPTS)
        self.assertEqual(pactl.calls, [*([["set-card-profile", CARD, SURROUND]] * audio_ports.PROFILE_ATTEMPTS),
                                       ["set-card-profile", CARD, ANALOG]])

    def test_a_single_failed_first_listing_of_any_kind_still_applies_the_click(self):
        for failure in FAILURES:
            for listing in ("sinks", "sources"):
                with self.subTest(failure=failure, listing=listing):
                    pactl = FakePactl()
                    result = audio_ports.main(["port", "output", SINK, "analog-output-headphones", CARD],
                                              run=flaky(pactl, listing, 1, failure=failure), sleep=lambda _: None)
                    self.assertTrue(result["ok"])
                    self.assertEqual(pactl.calls, [["set-sink-port", SINK, "analog-output-headphones"],
                                                   ["set-default-sink", SINK]])

    def test_a_single_failed_port_change_of_any_kind_is_tried_again_through_the_card(self):
        for failure in ("refused", "timeout"):
            with self.subTest(failure=failure):
                pactl = BusyPactl("set-sink-port", 1, failure)
                result = audio_ports.main(["port", "output", SINK, "analog-output-headphones", CARD],
                                          run=pactl, sleep=lambda _: None)
                self.assertTrue(result["ok"])
                self.assertEqual(pactl.calls, [["set-sink-port", SINK, "analog-output-headphones"],
                                               ["set-default-sink", SINK]])

    def test_a_single_failure_of_any_kind_around_a_profile_switch_still_sets_the_default(self):
        # The first load of the cards looks for a device, the second one chooses the profile
        # and the third one looks for the new device.
        cases = [("cards", 1, 0), ("cards", 2, 1), ("cards", 3, 1), ("cards", 4, 1), ("sources", 1, 1),
                 ("sources", 2, 1), ("sinks", 1, 0), ("sinks", 2, 1), ("sinks", 3, 1)]
        for failure in FAILURES:
            for listing, number, paused in cases:
                with self.subTest(failure=failure, listing=listing, number=number):
                    pactl, pauses = FakePactl(), []
                    result = audio_ports.main(["profile", "output", CARD, "hdmi-output-0"],
                                              run=flaky(pactl, listing, number, failure=failure),
                                              sleep=pauses.append)
                    self.assertTrue(result["ok"])
                    self.assertEqual(pauses, [audio_ports.PROFILE_DELAY] * paused)
                    self.assertEqual(pactl.calls, [["set-card-profile", CARD, HDMI],
                                                   ["set-default-sink", HDMI_SINK]])

    def test_a_single_failed_default_change_of_any_kind_is_tried_again(self):
        for failure in ("refused", "timeout"):
            with self.subTest(failure=failure):
                pactl, pauses = BusyPactl("set-default-sink", 1, failure), []
                result = audio_ports.main(["profile", "output", CARD, "hdmi-output-0"],
                                          run=pactl, sleep=pauses.append)
                self.assertTrue(result["ok"])
                self.assertEqual(pauses, [audio_ports.PROFILE_DELAY])
                self.assertEqual(pactl.calls, [["set-card-profile", CARD, HDMI], ["set-default-sink", HDMI_SINK]])

    def test_a_single_failed_check_of_the_other_direction_of_any_kind_is_tried_again(self):
        name = "headset-surround"
        for failure in FAILURES:
            with self.subTest(failure=failure):
                pactl, pauses = NamelessPortPactl(name), []
                result = audio_ports.main(["profile", "input", CARD, name],
                                          run=flaky(pactl, "sinks", 2, failure=failure), sleep=pauses.append)
                self.assertFalse(result["ok"])
                self.assertEqual(pauses, [audio_ports.PROFILE_DELAY])
                self.assertEqual(pactl.calls, [["set-card-profile", CARD, SURROUND],
                                               ["set-card-profile", CARD, ANALOG]])

    def test_a_pactl_that_keeps_timing_out_is_given_up_on_after_a_total_time(self):
        name = "headset-surround"
        attempts = audio_ports.WAIT_LIMIT // audio_ports.TIMEOUT
        self.assertLess(attempts, audio_ports.PROFILE_ATTEMPTS)
        # case: (port, changes made before pactl stops answering, expected changes)
        cases = {
            "before choosing the profile": ("hdmi-output-0", 0, []),
            "after the switch": (name, 1, [["set-card-profile", CARD, SURROUND],
                                           ["set-card-profile", CARD, ANALOG]]),
        }
        for case, (requested, changes, expected) in cases.items():
            with self.subTest(case=case):
                pactl, pauses, now, loads = behind_surround(FakePactl(), name), [], [0], []

                def run(arguments, *, pactl=pactl, now=now, loads=loads, changes=changes):
                    if arguments[-2:] == ["list", "cards"]:
                        loads.append(arguments)
                        # The first load, which looks for a device, still answers.
                        if len(loads) > 1 and len(pactl.calls) >= changes:
                            now[0] += audio_ports.TIMEOUT
                            return fail("timeout")
                    return pactl(arguments)

                result = audio_ports.main(["profile", "output", CARD, requested], run=run,
                                          sleep=pauses.append, clock=lambda *, now=now: now[0])
                self.assertFalse(result["ok"])
                self.assertEqual(len(pauses), attempts)
                self.assertEqual(pactl.calls, expected)

    def test_a_single_failed_profile_change_of_any_kind_is_tried_again(self):
        for failure in CHANGE_FAILURES:
            with self.subTest(failure=failure):
                pactl, pauses = BusyPactl("set-card-profile", 1, failure), []
                result = audio_ports.main(["profile", "output", CARD, "hdmi-output-0"],
                                          run=pactl, sleep=pauses.append)
                self.assertTrue(result["ok"])
                self.assertEqual(pauses, [audio_ports.PROFILE_DELAY])
                self.assertEqual(pactl.calls, [["set-card-profile", CARD, HDMI], ["set-default-sink", HDMI_SINK]])

    def test_a_profile_change_that_keeps_failing_is_given_up_on_when_the_wait_is_over(self):
        pactl, pauses = BusyPactl("set-card-profile", 100), []
        result = audio_ports.main(["profile", "output", CARD, "hdmi-output-0"], run=pactl, sleep=pauses.append)
        self.assertFalse(result["ok"])
        changes = audio_ports.PROFILE_ATTEMPTS + audio_ports.RESTORE_ATTEMPTS
        self.assertEqual(100 - pactl.times, changes)
        self.assertEqual(pauses, [audio_ports.PROFILE_DELAY] * (changes - 1))

    def test_a_failed_profile_change_on_a_card_that_disappeared_is_not_tried_again(self):
        pactl, pauses, changes = FakePactl(), [], []

        def run(arguments):
            if arguments[0] == "set-card-profile":
                changes.append(arguments)
                pactl.cards = []
                return fail("refused")
            return pactl(arguments)

        result = audio_ports.main(["profile", "output", CARD, "hdmi-output-0"], run=run, sleep=pauses.append)
        self.assertFalse(result["ok"])
        self.assertEqual((changes, pauses), ([["set-card-profile", CARD, HDMI]], []))

    def test_a_single_failed_restore_of_any_kind_is_tried_again(self):
        for failure in CHANGE_FAILURES:
            with self.subTest(failure=failure):
                pactl, pauses, failed = SwitchingPactl(), [], []

                def run(arguments, *, pactl=pactl, failed=failed, failure=failure):
                    if arguments == ["set-card-profile", CARD, ANALOG] and not failed:
                        failed.append(arguments)
                        return fail(failure)
                    return pactl(arguments)

                result = audio_ports.main(["profile", "output", CARD, "hdmi-output-0"],
                                          run=run, sleep=pauses.append)
                self.assertFalse(result["ok"])
                self.assertEqual(len(failed), 1)
                self.assertEqual(pactl.calls, [["set-card-profile", CARD, HDMI], ["set-card-profile", CARD, ANALOG]])
                self.assertEqual(pauses, [audio_ports.PROFILE_DELAY] * (audio_ports.PROFILE_ATTEMPTS + 1))

    def test_a_failed_restore_on_a_card_that_disappeared_is_not_tried_again(self):
        pactl, restores = SwitchingPactl(), []

        def run(arguments):
            if arguments == ["set-card-profile", CARD, ANALOG]:
                restores.append(arguments)
                pactl.cards = []
                return fail("refused")
            return pactl(arguments)

        result = audio_ports.main(["profile", "output", CARD, "hdmi-output-0"], run=run, sleep=lambda _: None)
        self.assertFalse(result["ok"])
        self.assertEqual(len(restores), 1)

    def test_both_waits_share_one_deadline(self):
        pactl, pauses, now, loads = SwitchingPactl(), [], [0], []

        def run(arguments):
            if arguments[-2:] == ["list", "cards"]:
                loads.append(arguments)
                # Two time outs before the profile is chosen leave room for one more after it.
                if len(loads) in (2, 3) or len(loads) > 4:
                    now[0] += audio_ports.TIMEOUT
                    return fail("timeout")
            return pactl(arguments)

        self.assertEqual(audio_ports.WAIT_LIMIT, 3 * audio_ports.TIMEOUT)
        result = audio_ports.main(["profile", "output", CARD, "hdmi-output-0"], run=run,
                                  sleep=pauses.append, clock=lambda: now[0])
        self.assertFalse(result["ok"])
        self.assertEqual(len(pauses), 3)
        self.assertEqual(pactl.calls, [["set-card-profile", CARD, HDMI], ["set-card-profile", CARD, ANALOG]])

    def test_the_deadline_applies_to_every_attempt_after_the_switch(self):
        pactl, pauses, now = SwitchingPactl(), [], [0]

        def sleep(delay):
            pauses.append(delay)
            now[0] += audio_ports.WAIT_LIMIT / 4

        result = audio_ports.main(["profile", "output", CARD, "hdmi-output-0"], run=pactl,
                                  sleep=sleep, clock=lambda: now[0])
        self.assertFalse(result["ok"])
        self.assertEqual(len(pauses), 4)

    def test_no_attempt_starts_past_the_deadline(self):
        # case: (arguments, the listing that uses up the time, which of its loads)
        profile = ["profile", "output", CARD, "hdmi-output-0"]
        port_of_a_card = ["port", "output", SINK, "analog-output-speaker", CARD]
        cases = {"choosing the profile": (profile, "cards", 1),
                 "switching": (profile, "cards", 2),
                 "bringing the device of a port back": (port_of_a_card, "sources", 1)}
        for case, (arguments, listing, number) in cases.items():
            with self.subTest(case=case):
                pactl, now, loads = FakePactl(), [0], []
                if arguments[0] == "port":
                    # Only another profile of the card can bring the sink back.
                    pactl.sinks, pactl.cards[0]["active_profile"] = [], HDMI

                def run(asked, *, pactl=pactl, listing=listing, loads=loads, number=number, now=now):
                    if asked[-2:] == ["list", listing]:
                        loads.append(asked)
                        if len(loads) == number:
                            now[0] += audio_ports.WAIT_LIMIT
                    return pactl(asked)

                result = audio_ports.main(arguments, run=run, sleep=lambda _: None, clock=lambda *, now=now: now[0])
                self.assertFalse(result["ok"])
                self.assertEqual(pactl.calls, [])
                # Nothing but the final listing follows the one that used up the time.
                self.assertEqual(len(loads), number + 1)

    def test_the_listing_after_a_switch_waits_for_the_devices_of_both_directions(self):
        for meanwhile in ([], [nameless_monitor()], [classed_monitor()], [other_card_source()]):
            with self.subTest(meanwhile=meanwhile):
                pactl = LatePactl(meanwhile)
                result = audio_ports.main(["profile", "output", CARD, "hdmi-output-0"],
                                          run=pactl, sleep=pactl.arrive)
                self.assertTrue(result["ok"])
                self.assertEqual(pactl.pauses, [audio_ports.PROFILE_DELAY])
                self.assertEqual([(entry["node"], entry["profile"], entry["port"]) for entry in result["inputs"]],
                                 [(SOURCE, "", "analog-input-mic")])

    def test_the_listing_after_a_restore_waits_for_the_devices_to_return(self):
        # pactl took the restore, but the HDMI sink is still there; the card may say either profile.
        for reported in (ANALOG, HDMI):
            with self.subTest(reported=reported):
                pactl, pauses, restored = SwitchingPactl(), [], []
                sinks = pactl.sinks

                def run(arguments, *, pactl=pactl, reported=reported, pauses=pauses, restored=restored):
                    output = pactl(arguments)
                    if arguments == ["set-card-profile", CARD, ANALOG]:
                        pactl.sinks, pactl.cards[0]["active_profile"] = [old_hdmi_sink()], reported
                        restored.append(len(pauses))
                    return output

                def sleep(delay, *, pactl=pactl, pauses=pauses, restored=restored, sinks=sinks):
                    pauses.append(delay)
                    if restored:
                        pactl.sinks, pactl.cards[0]["active_profile"] = sinks, ANALOG

                result = audio_ports.main(["profile", "output", CARD, "hdmi-output-0"], run=run, sleep=sleep)
                self.assertFalse(result["ok"])
                self.assertEqual(len(pauses), restored[0] + 1)
                self.assertIn((SINK, "", "analog-output-speaker", True, True), outputs(result))
                self.assertNotIn(HDMI_SINK, [entry["node"] for entry in result["outputs"]])

    def test_the_new_profile_is_awaited_when_there_is_no_way_back(self):
        # case: (active profile before, whether an unmendable error ends the attempts)
        for current, broken in ((ANALOG, False), ("gone", False), (ANALOG, True), ("gone", True)):
            with self.subTest(current=current, broken=broken):
                pactl, pauses, restores, errors = FakePactl(), [], [], []
                pactl.cards[0]["active_profile"] = current

                def run(arguments, *, pactl=pactl, restores=restores, errors=errors, broken=broken):
                    if arguments == ["set-card-profile", CARD, ANALOG]:
                        restores.append(arguments)
                        return fail("refused")
                    if broken and pactl.calls and not errors and arguments[-2:] == ["list", "sinks"]:
                        errors.append(arguments)
                        return fail("shape")
                    output = pactl(arguments)
                    if arguments[0] == "set-card-profile":
                        pactl.sinks = []
                    return output

                # The attempts and the pauses between the restores come before the wait.
                tries = audio_ports.RESTORE_ATTEMPTS if current == ANALOG else 0
                before = (0 if broken else audio_ports.PROFILE_ATTEMPTS) + max(tries - 1, 0)

                def sleep(delay, *, pactl=pactl, pauses=pauses, before=before):
                    pauses.append(delay)
                    if len(pauses) > before:
                        pactl.sinks = [old_hdmi_sink()]

                result = audio_ports.main(["profile", "output", CARD, "hdmi-output-0"], run=run, sleep=sleep)
                self.assertFalse(result["ok"])
                self.assertEqual((len(restores), len(pauses)), (tries, before + 1))
                self.assertIn((HDMI_SINK, "", "hdmi-output-0", True, True), outputs(result))

    def test_a_restore_that_was_not_answered_awaits_what_the_card_declares(self):
        # One of the restores applies and times out; the others are refused.
        for unanswered in range(audio_ports.RESTORE_ATTEMPTS):
            with self.subTest(unanswered=unanswered):
                pactl, pauses, restores = SwitchingPactl(), [], []

                def run(arguments, *, pactl=pactl, restores=restores, unanswered=unanswered):
                    if arguments == ["set-card-profile", CARD, ANALOG]:
                        restores.append(arguments)
                        if len(restores) != unanswered + 1:
                            return fail("refused")
                        pactl(arguments)
                        return fail("timeout")
                    return pactl(arguments)

                result = audio_ports.main(["profile", "output", CARD, "hdmi-output-0"],
                                          run=run, sleep=pauses.append)
                self.assertFalse(result["ok"])
                self.assertEqual(len(restores), audio_ports.RESTORE_ATTEMPTS)
                # The attempts and the pauses between the restores: none for the wait.
                self.assertEqual(len(pauses), audio_ports.PROFILE_ATTEMPTS + audio_ports.RESTORE_ATTEMPTS - 1)

    def test_a_restore_that_failed_with_an_answer_awaits_the_new_profile(self):
        for failure in ("refused", "missing", "invalid"):
            with self.subTest(failure=failure):
                pactl, pauses, restores = SwitchingPactl(), [], []
                before = audio_ports.PROFILE_ATTEMPTS + audio_ports.RESTORE_ATTEMPTS - 1

                def run(arguments, *, pactl=pactl, restores=restores, failure=failure):
                    if arguments == ["set-card-profile", CARD, ANALOG]:
                        restores.append(arguments)
                        # The card still says the previous profile for a moment.
                        pactl.cards[0]["active_profile"] = ANALOG
                        return fail(failure)
                    return pactl(arguments)

                def sleep(delay, *, pactl=pactl, pauses=pauses, before=before):
                    pauses.append(delay)
                    if len(pauses) > before:
                        pactl.cards[0]["active_profile"], pactl.sinks = HDMI, [old_hdmi_sink()]

                result = audio_ports.main(["profile", "output", CARD, "hdmi-output-0"], run=run, sleep=sleep)
                self.assertFalse(result["ok"])
                self.assertEqual((len(restores), len(pauses)), (audio_ports.RESTORE_ATTEMPTS, before + 1))

    def test_only_the_devices_of_the_expected_profile_complete_it(self):
        def complete(sinks, profile=ANALOG, active=ANALOG):
            pactl = FakePactl()
            pactl.cards[0]["active_profile"] = active
            pactl.cards[0]["profiles"][SURROUND] = {"sinks": 1, "sources": 0}
            pactl.cards[0]["profiles"]["HiFi (Speaker)"] = {"sinks": 1, "sources": 0}
            pactl.cards[0]["ports"]["analog-output-speaker"]["profiles"] = [ANALOG, SURROUND, "HiFi (Speaker)"]
            pactl.sinks = sinks
            return audio_ports._complete(CARD, profile, pactl)

        def sink(ports, mapping=None):
            result = device(SINK, ports, next(iter(ports), None))
            if mapping:
                result["properties"]["device.profile.name"] = mapping
            return result

        speaker = {"analog-output-speaker": port("Speakers")}
        self.assertTrue(complete([sink(speaker)]))
        self.assertFalse(complete([old_hdmi_sink()]))
        self.assertFalse(complete([sink(speaker)], active=HDMI))
        self.assertTrue(complete([sink(speaker)], profile=""))
        # A port that both profiles share: the mapping in the name of the profile tells.
        self.assertTrue(complete([sink(speaker, "analog-stereo")]))
        self.assertFalse(complete([sink(speaker, "analog-surround71")]))
        self.assertTrue(complete([sink(speaker, "analog-surround71")], SURROUND, SURROUND))
        # A device that tells nothing is taken: no ports, or ports the card does not list.
        self.assertTrue(complete([sink({})]))
        self.assertTrue(complete([sink({"unlisted": port("Other")})]))
        # A profile name without mappings leaves it to the ports.
        self.assertTrue(complete([sink(speaker, "HiFi: Speaker: sink")], "HiFi (Speaker)", "HiFi (Speaker)"))

    def test_the_mapping_of_a_source_is_compared_with_the_input_of_the_profile(self):
        for mapping, expected in (("analog-stereo", True), ("hdmi-stereo", False)):
            with self.subTest(mapping=mapping):
                pactl = FakePactl()
                pactl.cards[0]["active_profile"], pactl.sinks = HDMI, [old_hdmi_sink()]
                pactl.sources[0]["properties"]["device.profile.name"] = mapping
                self.assertEqual(audio_ports._complete(CARD, HDMI, pactl), expected)

    def test_one_port_of_the_profile_is_enough_for_a_device_to_be_of_it(self):
        # case: (profiles of each port of the sink, whether the sink can be of ANALOG)
        cases = {"one of two has it": (([ANALOG], [HDMI]), True),
                 "one has another and one says none": (([HDMI], []), False),
                 "one has it and one says none": (([ANALOG], []), True),
                 "none says any": (([], []), True)}
        for case, (listed, expected) in cases.items():
            with self.subTest(case=case):
                pactl = FakePactl()
                for name, profiles in zip(SPEAKER_PORTS, listed):
                    pactl.cards[0]["ports"][name]["profiles"] = profiles
                self.assertEqual(audio_ports._complete(CARD, ANALOG, pactl), expected)

    def test_more_devices_than_the_profile_counts_still_complete_it(self):
        pactl = FakePactl()
        pactl.sinks.append(device(SINK + ".extra", SPEAKER_PORTS, "analog-output-speaker"))
        self.assertTrue(audio_ports._complete(CARD, ANALOG, pactl))

    def test_an_active_profile_of_the_wrong_type_asks_for_no_device(self):
        for active in (["list"], {"name": ANALOG}, None, 5):
            with self.subTest(active=active):
                pactl = FakePactl()
                pactl.cards[0]["active_profile"], pactl.sinks = active, []
                self.assertTrue(audio_ports._complete(CARD, "", pactl))

    def test_the_profile_switch_behind_a_port_keeps_the_deadline_of_the_request(self):
        # No switch brings the sink of the port.
        pactl, pauses, now, loads = SwitchingPactl(sinks=[]), [], [0], []
        pactl.sinks, pactl.cards[0]["active_profile"] = [], HDMI
        first = audio_ports.WAIT_LIMIT - 4

        def run(arguments):
            if arguments[-2:] == ["list", "sinks"]:
                loads.append(arguments)
                if len(loads) == 1:
                    now[0] += first
            return pactl(arguments)

        def sleep(delay):
            pauses.append(delay)
            now[0] += audio_ports.TIMEOUT

        result = audio_ports.main(["port", "output", SINK, "analog-output-speaker", CARD], run=run,
                                  sleep=sleep, clock=lambda: now[0])
        self.assertFalse(result["ok"])
        self.assertEqual((len(pauses), now[0]), (1, first + audio_ports.TIMEOUT))

    def test_the_restore_after_an_unmendable_error_also_waits_for_the_devices(self):
        pactl, pauses, broken = SwitchingPactl(), [], []
        sinks = pactl.sinks

        def run(arguments):
            if pactl.calls and not broken and arguments[-2:] == ["list", "sinks"]:
                broken.append(arguments)
                return fail("shape")
            output = pactl(arguments)
            if arguments == ["set-card-profile", CARD, ANALOG]:
                pactl.sinks = [old_hdmi_sink()]
            return output

        def sleep(delay):
            pauses.append(delay)
            pactl.sinks = sinks

        result = audio_ports.main(["profile", "output", CARD, "hdmi-output-0"], run=run, sleep=sleep)
        self.assertFalse(result["ok"])
        self.assertEqual(pauses, [audio_ports.PROFILE_DELAY])
        self.assertIn((SINK, "", "analog-output-speaker", True, True), outputs(result))

    def test_the_devices_of_a_profile_already_active_are_awaited_in_both_directions(self):
        pactl, pauses = FakePactl(), []
        pactl.cards[0]["active_profile"] = HDMI
        sources, pactl.sinks, pactl.sources = pactl.sources, [], []
        sink = device(HDMI_SINK, {"hdmi-output-0": port("HDMI")}, "hdmi-output-0")

        def sleep(delay):
            pauses.append(delay)
            if pactl.sinks:
                pactl.sources = sources
            pactl.sinks = [sink]

        result = audio_ports.main(["profile", "output", CARD, "hdmi-output-0"], run=pactl, sleep=sleep)
        self.assertTrue(result["ok"])
        self.assertEqual(len(pauses), 2)
        self.assertEqual([entry["node"] for entry in result["inputs"]], [SOURCE])

    def test_the_wait_for_the_devices_ends_with_the_deadline(self):
        pactl, pauses, now = LatePactl(), [], [0]

        def sleep(delay):
            pauses.append(delay)
            now[0] += audio_ports.WAIT_LIMIT / 4

        result = audio_ports.main(["profile", "output", CARD, "hdmi-output-0"], run=pactl,
                                  sleep=sleep, clock=lambda: now[0])
        self.assertTrue(result["ok"])
        self.assertEqual(len(pauses), 4)
        self.assertIn((HDMI_SINK, "", "hdmi-output-0", True, True), outputs(result))

    def test_an_error_while_awaiting_the_devices_does_not_undo_a_correct_change(self):
        for failure in ("missing", "shape"):
            with self.subTest(failure=failure):
                pactl = FakePactl()
                # The third load of the sinks is the first one of that wait.
                result = audio_ports.main(["profile", "output", CARD, "hdmi-output-0"],
                                          run=flaky(pactl, "sinks", 3, failure=failure), sleep=lambda _: None)
                self.assertTrue(result["ok"])
                self.assertEqual(pactl.calls, [["set-card-profile", CARD, HDMI], ["set-default-sink", HDMI_SINK]])

    def test_a_single_failed_final_listing_of_any_kind_keeps_the_change_and_the_ports(self):
        arguments = ["port", "output", SINK, "analog-output-headphones"]
        expected = audio_ports.main(arguments, run=FakePactl())
        for failure in FAILURES:
            # The first load of each listing is the one that checks the request.
            for listing in ("cards", "sinks", "sources"):
                with self.subTest(failure=failure, listing=listing):
                    pauses = []
                    result = audio_ports.main(arguments, sleep=pauses.append,
                                              run=flaky(FakePactl(), listing, 2, failure=failure))
                    self.assertEqual(result, expected)
                    self.assertEqual(pauses, [audio_ports.PROFILE_DELAY])

    def test_a_final_listing_that_never_answers_still_tells_how_the_change_went(self):
        for listing in ("sinks", "sources"):
            for failure in (*FAILURES, "missing", "shape"):
                with self.subTest(listing=listing, failure=failure):
                    pactl, pauses = FakePactl(), []
                    result = audio_ports.main(["port", "output", SINK, "analog-output-headphones"],
                                              run=broken_after_change(pactl, listing, failure), sleep=pauses.append)
                    self.assertEqual(result, {"ok": True, "listed": False, "outputs": [], "inputs": []})
                    # Waiting cannot mend a pactl that cannot run or writes another shape.
                    tries = audio_ports.PROFILE_ATTEMPTS if failure in FAILURES else 1
                    self.assertEqual(pauses, [audio_ports.PROFILE_DELAY] * (tries - 1))

    def test_a_final_listing_is_not_tried_again_past_the_deadline(self):
        for broken in ("cards", "sinks"):
            for slow in ("listing", "sleep"):
                with self.subTest(broken=broken, slow=slow):
                    pactl, pauses, now, loads = FakePactl(), [], [0], []
                    failing = flaky(pactl, broken, *range(1, 40))

                    def run(arguments, *, broken=broken, loads=loads, slow=slow, now=now, failing=failing):
                        if arguments[-2:] == ["list", broken]:
                            loads.append(arguments)
                            if slow == "listing":
                                now[0] += audio_ports.WAIT_LIMIT
                        return failing(arguments)

                    def sleep(delay, *, pauses=pauses, now=now):
                        pauses.append(delay)
                        now[0] += audio_ports.WAIT_LIMIT

                    result = audio_ports.main(["list"], run=run, sleep=sleep, clock=lambda *, now=now: now[0])
                    self.assertEqual((len(loads), len(pauses)), (1, int(slow == "sleep")))
                    self.assertEqual(result["ok"], broken == "cards")

    def test_without_the_card_listing_the_result_says_it_is_partial(self):
        result = audio_ports.main(["list"], run=flaky(FakePactl(), "cards", *range(1, 40)), sleep=lambda _: None)
        self.assertTrue(result["ok"])
        self.assertTrue(result["partial"])
        self.assertEqual({entry["card"] for entry in result["outputs"] + result["inputs"]}, {CARD})
        self.assertNotIn("partial", audio_ports.main(["list"], run=FakePactl()))

    def test_a_partial_listing_is_kept_when_the_devices_fail_afterwards(self):
        run = flaky(flaky(FakePactl(), "cards", *range(1, 40)), "sinks", *range(2, 40))
        result = audio_ports.main(["list"], run=run, sleep=lambda _: None)
        self.assertTrue(result["partial"])
        self.assertEqual(len(result["outputs"]), 2)

    def test_no_port_or_default_change_starts_past_the_deadline(self):
        headphones = ["default-port", "output", SINK, "analog-output-headphones"]
        hdmi = ["profile", "output", CARD, "hdmi-output-0"]
        # case: (arguments, the call that uses up the time, expected changes)
        cases = {
            "the first listing": (headphones, ["list", "sources"], []),
            "the port change": (headphones, ["set-sink-port"],
                                [["set-sink-port", SINK, "analog-output-headphones"]]),
            "finding the device": (hdmi, ["list", "sinks"], []),
            "selecting its port": (hdmi, ["set-sink-port"], [["set-sink-port", HDMI_SINK, "hdmi-output-0"]]),
        }
        for case, (arguments, slow, expected) in cases.items():
            with self.subTest(case=case):
                pactl, now, seen = FakePactl(), [0], []
                if arguments[0] == "profile":
                    ports = {"hdmi-output-0": port("HDMI"), "hdmi-output-1": port("HDMI 2")}
                    pactl.sinks = [device(HDMI_SINK, ports, "hdmi-output-1")]

                def run(asked, *, pactl=pactl, seen=seen, slow=slow, now=now):
                    if not seen and (asked[-2:] == slow or asked[:1] == slow):
                        seen.append(asked)
                        now[0] += audio_ports.WAIT_LIMIT
                    return pactl(asked)

                result = audio_ports.main(arguments, run=run, sleep=lambda _: None, clock=lambda *, now=now: now[0])
                self.assertFalse(result["ok"])
                self.assertEqual(pactl.calls, expected)

    def test_a_deadline_reached_after_the_switch_goes_back_to_the_previous_profile(self):
        ports = {"hdmi-output-0": port("HDMI"), "hdmi-output-1": port("HDMI 2")}
        # The deadline passes before the port would be set, or before the sink would be made the default.
        for active in ("hdmi-output-1", "hdmi-output-0"):
            with self.subTest(active=active):
                pactl, now = SwitchingPactl(sinks=[device(HDMI_SINK, ports, active)]), [0]

                def run(asked, *, pactl=pactl, now=now):
                    if pactl.calls and asked[-2:] == ["list", "sinks"]:
                        now[0] = audio_ports.WAIT_LIMIT
                    return pactl(asked)

                result = audio_ports.main(["profile", "output", CARD, "hdmi-output-0"],
                                          run=run, sleep=lambda _: None, clock=lambda *, now=now: now[0])
                self.assertFalse(result["ok"])
                self.assertEqual(pactl.calls, [["set-card-profile", CARD, HDMI],
                                               ["set-card-profile", CARD, ANALOG]])
                self.assertEqual(pactl.cards[0]["active_profile"], ANALOG)

    def test_an_unreadable_first_listing_of_a_port_without_a_card_is_a_controlled_failure(self):
        pactl = FakePactl()
        result = audio_ports.main(["port", "output", SINK, "analog-output-headphones"],
                                  run=flaky(pactl, "sinks", 1, failure="bad json"), sleep=lambda _: None)
        self.assertFalse(result["ok"])
        self.assertEqual([entry["port"] for entry in result["outputs"]],
                         ["analog-output-speaker", "analog-output-headphones", "hdmi-output-0"])
        self.assertEqual(pactl.calls, [])

    def test_unreadable_cards_during_a_restore_do_not_leave_the_new_profile(self):
        pactl, failed = SwitchingPactl(), []

        def run(asked):
            if asked == ["set-card-profile", CARD, ANALOG] and not failed:
                failed.append("restore")
                return fail("refused")
            if failed == ["restore"] and asked[-2:] == ["list", "cards"]:
                failed.append("cards")
                return fail("bad json")
            return pactl(asked)

        result = audio_ports.main(["profile", "output", CARD, "hdmi-output-0"],
                                  run=run, sleep=lambda _: None)
        self.assertFalse(result["ok"])
        self.assertEqual(failed, ["restore", "cards"])
        self.assertEqual(pactl.calls, [["set-card-profile", CARD, HDMI], ["set-card-profile", CARD, ANALOG]])
        self.assertEqual(pactl.cards[0]["active_profile"], ANALOG)

    def test_a_byte_that_is_not_utf8_does_not_make_the_listing_unreadable(self):
        pactl = FakePactl()

        def run(asked):
            written = pactl(asked).encode().replace(b"Speakers", b"Speak\xffrs")
            # A real child process: the decoding is the one of run_pactl.
            return audio_ports.run_pactl(["-c", f"import sys; sys.stdout.buffer.write({written!r})"])

        with mock.patch.object(audio_ports, "PACTL", sys.executable):
            result = audio_ports.main(["list"], run=run, sleep=lambda _: None)
        self.assertTrue(result["ok"])
        self.assertIn("Speak\ufffdrs", [entry["label"] for entry in result["outputs"]])

    def test_a_request_already_past_its_deadline_reads_nothing(self):
        for now in (10, 11):
            with self.subTest(now=now):
                asked = []
                self.assertFalse(audio_ports.set_profile("output", CARD, "hdmi-output-0", run=asked.append,
                                                         clock=lambda *, now=now: now, deadline=10))
                self.assertEqual(asked, [])

    def test_only_a_listed_previous_profile_is_restored(self):
        for current in ("gone", "", None, ["list"], 5):
            with self.subTest(current=current):
                pactl = SwitchingPactl()
                pactl.cards[0]["active_profile"] = current
                result = audio_ports.main(["profile", "output", CARD, "hdmi-output-0"],
                                          run=pactl, sleep=lambda _: None)
                self.assertFalse(result["ok"])
                # No input is known to be in use: the profile without one is chosen, and
                # there is no way back.
                self.assertEqual(pactl.calls, [["set-card-profile", CARD, "output:hdmi-stereo"]])

    def test_the_limits_of_the_waits(self):
        pactl, pauses = BusyPactl("set-card-profile", 100), []
        audio_ports.main(["profile", "output", CARD, "hdmi-output-0"], run=pactl, sleep=pauses.append)
        # 15 attempts and 3 restores, 0.2 seconds apart.
        self.assertEqual(100 - pactl.times, 15 + 3)
        self.assertEqual(pauses, [0.2] * 17)
        self.assertEqual((audio_ports.PROFILE_ATTEMPTS, audio_ports.PROFILE_DELAY, audio_ports.WAIT_LIMIT,
                          audio_ports.RESTORE_ATTEMPTS), (15, 0.2, 15, 3))

    def test_unplugged_ports_are_not_offered_as_other_outputs_or_inputs(self):
        for direction, name in (("outputs", "hdmi-output-0"), ("inputs", "analog-input-mic")):
            for availability, listed in (("available", True), ("not available", False)):
                with self.subTest(direction=direction, availability=availability):
                    pactl = FakePactl()
                    pactl.sources = []  # The microphone has no device: only its card lists it.
                    pactl.cards[0]["ports"][name]["availability"] = availability
                    result = audio_ports.main(["list"], run=pactl)
                    self.assertEqual(name in [entry["port"] for entry in result[direction]], listed)

    def test_only_a_profile_that_offers_the_direction_exposes_a_port(self):
        capture = "input:analog-stereo"
        pactl = FakePactl()
        # It keeps the microphone and has the most priority, but it has no output.
        pactl.cards[0]["profiles"][capture] = {"sinks": 0, "sources": 1, "priority": 9999, "available": True}
        for name in ("hdmi-output-0", "analog-input-mic"):
            pactl.cards[0]["ports"][name]["profiles"].append(capture)
        result = audio_ports.main(["list"], run=pactl)
        self.assertIn(("", HDMI, "hdmi-output-0", False, True), outputs(result))
        pactl.cards[0]["ports"]["hdmi-output-0"]["profiles"] = [capture]
        result = audio_ports.main(["list"], run=pactl)
        self.assertNotIn("hdmi-output-0", [entry["port"] for entry in result["outputs"]])
        self.assertFalse(audio_ports.main(["profile", "output", CARD, "hdmi-output-0"], run=pactl)["ok"])
        self.assertEqual(pactl.calls, [])

    def test_a_monitor_known_by_name_is_not_an_input_of_a_port_without_direction(self):
        name = "headset-surround"
        monitor_name = SURROUND_SINK + ".monitor"
        for arguments in (["list"], ["port", "input", monitor_name, name],
                          ["default-port", "input", monitor_name, name]):
            with self.subTest(arguments=arguments):
                pactl = NamelessPortPactl(name)
                audio_ports.main(["port", "output", SURROUND_SINK, name, CARD], run=pactl)
                del pactl.sources[1]["properties"]["device.class"]
                pactl.calls.clear()
                result = audio_ports.main(arguments, run=pactl)
                self.assertNotIn(monitor_name, [entry["node"] for entry in result["inputs"]])
                self.assertEqual(pactl.calls, [])

    def test_a_monitor_that_does_not_say_its_class_is_not_an_input(self):
        pactl = FakePactl()
        del pactl.sources[1]["properties"]["device.class"]
        result = audio_ports.main(["list"], run=pactl)
        self.assertEqual([(entry["node"], entry["port"]) for entry in result["inputs"]],
                         [(SOURCE, "analog-input-mic")])
        result = audio_ports.main(["port", "input", SINK + ".monitor", "analog-output-speaker"], run=pactl)
        self.assertFalse(result["ok"])
        self.assertEqual(pactl.calls, [])

    def test_a_failed_first_listing_still_applies_a_port_that_carries_its_card(self):
        for listing in ("sinks", "sources"):
            with self.subTest(listing=listing):
                pactl = FakePactl()
                result = audio_ports.main(["port", "output", SINK, "analog-output-headphones", CARD],
                                          run=flaky(pactl, listing, 1), sleep=lambda _: None)
                self.assertTrue(result["ok"])
                self.assertEqual(pactl.calls, [["set-sink-port", SINK, "analog-output-headphones"],
                                               ["set-default-sink", SINK]])

    def test_a_failed_first_listing_still_brings_a_removed_device_back(self):
        pactl = FakePactl()
        pactl.cards[0]["active_profile"] = HDMI
        pactl.sinks = []
        result = audio_ports.main(["port", "output", SINK, "analog-output-speaker", CARD],
                                  run=flaky(pactl, "sinks", 1), sleep=lambda _: None)
        self.assertTrue(result["ok"])
        self.assertEqual(pactl.calls, [["set-card-profile", CARD, ANALOG], ["set-default-sink", SINK]])

    def test_a_failed_first_listing_without_a_card_changes_nothing(self):
        pactl = FakePactl()
        result = audio_ports.main(["port", "output", SINK, "analog-output-headphones"],
                                  run=flaky(pactl, "sinks", 1))
        self.assertFalse(result["ok"])
        self.assertEqual(pactl.calls, [])

    def test_a_failed_listing_before_choosing_the_profile_is_tried_again(self):
        # The first load of the cards looks for a device; the second one chooses the profile.
        for listing, number in (("cards", 2), ("sources", 1)):
            with self.subTest(listing=listing):
                pactl, pauses = FakePactl(), []
                result = audio_ports.main(["profile", "output", CARD, "hdmi-output-0"],
                                          run=flaky(pactl, listing, number), sleep=pauses.append)
                self.assertTrue(result["ok"])
                self.assertEqual(pauses, [audio_ports.PROFILE_DELAY])
                self.assertEqual(pactl.calls, [["set-card-profile", CARD, HDMI], ["set-default-sink", HDMI_SINK]])

    def test_a_listing_that_keeps_failing_before_choosing_the_profile_changes_nothing(self):
        pactl, pauses = FakePactl(), []
        failures = range(2, 2 + audio_ports.PROFILE_ATTEMPTS)
        result = audio_ports.main(["profile", "output", CARD, "hdmi-output-0"],
                                  run=flaky(pactl, "cards", *failures), sleep=pauses.append)
        self.assertFalse(result["ok"])
        self.assertEqual(pauses, [audio_ports.PROFILE_DELAY] * audio_ports.PROFILE_ATTEMPTS)
        self.assertEqual(pactl.calls, [])

    def test_a_monitor_of_a_port_that_says_no_direction_is_not_an_input(self):
        name = "headset-surround"
        pactl = NamelessPortPactl(name)
        audio_ports.main(["port", "output", SURROUND_SINK, name, CARD], run=pactl)
        pactl.calls.clear()
        monitor_name = SURROUND_SINK + ".monitor"
        result = audio_ports.main(["port", "input", monitor_name, name], run=pactl)
        self.assertFalse(result["ok"])
        self.assertNotIn(monitor_name, [entry["node"] for entry in result["inputs"]])
        self.assertEqual(pactl.calls, [])

    def test_a_monitor_is_not_an_input_and_its_ports_are_not_accepted_as_one(self):
        result = audio_ports.main(["list"], run=FakePactl())
        self.assertEqual([(entry["node"], entry["port"]) for entry in result["inputs"]],
                         [(SOURCE, "analog-input-mic")])
        monitor_name = SINK + ".monitor"
        for arguments in (["port", "input", monitor_name, "analog-output-speaker"],
                          ["port", "input", monitor_name, "analog-output-headphones", CARD],
                          ["default-port", "input", monitor_name, "analog-output-speaker"],
                          ["profile", "input", CARD, "analog-output-speaker"]):
            with self.subTest(arguments=arguments):
                pactl = FakePactl()
                self.assertFalse(audio_ports.main(arguments, run=pactl)["ok"])
                self.assertEqual(pactl.calls, [])

    def test_a_recreated_device_is_awaited_without_leaving_the_profile_that_has_its_port(self):
        for available in (True, False):
            for arguments in (["profile", "output", CARD, "hdmi-output-0"],
                              ["port", "output", HDMI_SINK, "hdmi-output-0", CARD]):
                with self.subTest(arguments=arguments, available=available):
                    pactl = FakePactl()
                    pactl.cards[0]["active_profile"] = HDMI
                    pactl.cards[0]["profiles"][HDMI]["available"] = available
                    pactl.sinks = []
                    sink = device(HDMI_SINK, {"hdmi-output-0": port("HDMI")}, "hdmi-output-0")
                    result = audio_ports.main(arguments, run=pactl, sleep=lambda _, *, pactl=pactl, sink=sink: pactl.sinks.append(sink))
                    self.assertTrue(result["ok"])
                    self.assertEqual(pactl.calls, [["set-default-sink", HDMI_SINK]])

    def test_a_recreated_device_that_never_appears_fails_without_a_profile_change(self):
        pactl, pauses = FakePactl(), []
        pactl.cards[0]["active_profile"] = HDMI
        pactl.sinks = []
        result = audio_ports.main(["profile", "output", CARD, "hdmi-output-0"], run=pactl, sleep=pauses.append)
        self.assertFalse(result["ok"])
        self.assertEqual(pauses, [audio_ports.PROFILE_DELAY] * audio_ports.PROFILE_ATTEMPTS)
        self.assertEqual(pactl.calls, [])

    def test_hifi_profiles_keep_the_ports_of_the_other_direction(self):
        current = "HiFi (Mic1, Speaker)"
        speaker, hdmi, mic, other = "[Out] Speaker", "[Out] HDMI", "[In] Mic1", "[In] Mic2"
        cases = {
            "same microphone": ({"HiFi (HDMI, Mic1)": (90, [hdmi, mic]),
                                 "HiFi (HDMI, Mic2)": (200, [hdmi, other])}, "HiFi (HDMI, Mic1)"),
            "microphone among more": ({"HiFi (HDMI, Mic1, Mic2)": (90, [hdmi, mic, other]),
                                       "HiFi (HDMI, Mic2)": (200, [hdmi, other])}, "HiFi (HDMI, Mic1, Mic2)"),
            "exact match first": ({"HiFi (HDMI, Mic1)": (90, [hdmi, mic]),
                                   "HiFi (HDMI, Mic1, Mic2)": (200, [hdmi, mic, other])}, "HiFi (HDMI, Mic1)"),
        }
        for case, (profiles, chosen) in cases.items():
            with self.subTest(case=case):
                pactl = HifiPactl(current, {current: (100, [speaker, mic]), **profiles})
                result = audio_ports.main(["profile", "output", CARD, hdmi], run=pactl, sleep=lambda _: None)
                self.assertTrue(result["ok"])
                self.assertEqual(pactl.calls[0], ["set-card-profile", CARD, chosen])

    def test_an_unplugged_port_of_the_other_direction_is_not_worth_keeping(self):
        current, speaker, hdmi = "HiFi (Headset, Mic1, Speaker)", "[Out] Speaker", "[Out] HDMI"
        pactl = HifiPactl(current, {current: (100, [speaker, "[In] Mic1", "[In] Headset"]),
                                    "HiFi (HDMI, Mic1)": (90, [hdmi, "[In] Mic1"]),
                                    "HiFi (HDMI, Headset, Mic2)": (200, [hdmi, "[In] Headset", "[In] Mic2"])})
        pactl.cards[0]["ports"]["[In] Headset"]["availability"] = "not available"
        result = audio_ports.main(["profile", "output", CARD, hdmi], run=pactl, sleep=lambda _: None)
        self.assertTrue(result["ok"])
        self.assertEqual(pactl.calls[0], ["set-card-profile", CARD, "HiFi (HDMI, Mic1)"])

    def test_with_nothing_plugged_to_keep_a_profile_with_a_plugged_port_wins(self):
        hdmi, speaker, headset = "[Out] HDMI", "[Out] Speaker", "[Out] Headphones"
        mic, other = "[In] Mic1", "[In] Mic2"
        # case: (active profile, its ports, unplugged port, direction, requested, candidates, chosen)
        cases = {
            "active microphone unplugged": (
                "HiFi (Mic1, Speaker)", [speaker, mic], mic, "output", hdmi,
                {"HiFi (HDMI, Mic1)": (200, [hdmi, mic]), "HiFi (HDMI, Mic2)": (90, [hdmi, other])},
                "HiFi (HDMI, Mic2)"),
            "from pro-audio": (
                "pro-audio", [], None, "output", hdmi,
                {"HiFi (HDMI)": (200, [hdmi]), "HiFi (HDMI, Mic1)": (90, [hdmi, mic])},
                "HiFi (HDMI, Mic1)"),
            "active output unplugged": (
                "HiFi (Headphones, Mic1)", [headset, mic], headset, "input", other,
                {"HiFi (Headphones, Mic2)": (200, [headset, other]),
                 "HiFi (Mic2, Speaker)": (90, [speaker, other])},
                "HiFi (Mic2, Speaker)"),
        }
        for case, (active, ports, unplugged, direction, requested, profiles, chosen) in cases.items():
            with self.subTest(case=case):
                pactl = HifiPactl(active, {active: (100, ports), **profiles})
                if unplugged:
                    pactl.cards[0]["ports"][unplugged]["availability"] = "not available"
                audio_ports.main(["profile", direction, CARD, requested], run=pactl, sleep=lambda _: None)
                self.assertEqual(pactl.calls[0], ["set-card-profile", CARD, chosen])

    def test_when_no_profile_can_keep_the_plugged_port_one_with_a_plugged_port_wins(self):
        current, speaker, hdmi = "HiFi (Mic1, Speaker)", "[Out] Speaker", "[Out] HDMI"
        pactl = HifiPactl(current, {current: (100, [speaker, "[In] Mic1"]),
                                    "HiFi (HDMI, Headset)": (200, [hdmi, "[In] Headset"]),
                                    "HiFi (HDMI, Mic2)": (90, [hdmi, "[In] Mic2"])})
        pactl.cards[0]["ports"]["[In] Headset"]["availability"] = "not available"
        result = audio_ports.main(["profile", "output", CARD, hdmi], run=pactl, sleep=lambda _: None)
        self.assertTrue(result["ok"])
        self.assertEqual(pactl.calls[0], ["set-card-profile", CARD, "HiFi (HDMI, Mic2)"])

    def test_an_unplugged_microphone_still_keeps_the_input_direction(self):
        pactl = FakePactl()
        pactl.cards[0]["ports"]["analog-input-mic"]["availability"] = "not available"
        result = audio_ports.main(["profile", "output", CARD, "hdmi-output-0"], run=pactl, sleep=lambda _: None)
        self.assertTrue(result["ok"])
        self.assertEqual(pactl.calls[0], ["set-card-profile", CARD, HDMI])

    def test_the_priority_breaks_a_tie_between_profiles(self):
        current, speaker, hdmi, mic = "HiFi (Mic1, Speaker)", "[Out] Speaker", "[Out] HDMI", "[In] Mic1"
        # The better one comes last: the first of a tie would win without the priority.
        pactl = HifiPactl(current, {current: (100, [speaker, mic]), "HiFi (HDMI, Mic1)": (90, [hdmi, mic]),
                                    "HiFi (HDMI, Mic1, Deep)": (200, [hdmi, mic])})
        result = audio_ports.main(["profile", "output", CARD, hdmi], run=pactl, sleep=lambda _: None)
        self.assertTrue(result["ok"])
        self.assertEqual(pactl.calls[0], ["set-card-profile", CARD, "HiFi (HDMI, Mic1, Deep)"])

    def test_a_port_of_the_other_direction_does_not_switch_the_profile(self):
        pactl, pauses = FakePactl(), []
        result = audio_ports.main(["profile", "input", CARD, "hdmi-output-0"], run=pactl, sleep=pauses.append)
        self.assertFalse(result["ok"])
        self.assertEqual((pactl.calls, pauses), ([], []))

    def test_a_device_gone_before_the_port_change_comes_back_through_its_card(self):
        pactl = VanishingPactl()
        result = audio_ports.main(["port", "output", SINK, "analog-output-headphones", CARD],
                                  run=pactl, sleep=lambda _: None)
        self.assertTrue(result["ok"])
        self.assertEqual(pactl.calls, [["set-card-profile", CARD, ANALOG],
                                       ["set-sink-port", SINK, "analog-output-headphones"],
                                       ["set-default-sink", SINK]])

    def test_a_failure_while_waiting_for_the_device_is_tried_again(self):
        for refused in ("set-default-sink", "sinks"):
            with self.subTest(refused=refused):
                pactl, pauses = BusyPactl(refused, 1), []
                result = audio_ports.main(["profile", "output", CARD, "hdmi-output-0"],
                                          run=pactl, sleep=pauses.append)
                self.assertTrue(result["ok"])
                self.assertEqual(pauses, [audio_ports.PROFILE_DELAY])
                self.assertEqual(pactl.calls, [["set-card-profile", CARD, HDMI], ["set-default-sink", HDMI_SINK]])

    def test_a_failure_that_lasts_every_attempt_fails(self):
        pactl, pauses = BusyPactl("set-default-sink", 100), []
        result = audio_ports.main(["profile", "output", CARD, "hdmi-output-0"], run=pactl, sleep=pauses.append)
        self.assertFalse(result["ok"])
        self.assertEqual(pauses, [audio_ports.PROFILE_DELAY] * audio_ports.PROFILE_ATTEMPTS)
        self.assertEqual(pactl.calls, [["set-card-profile", CARD, HDMI], ["set-card-profile", CARD, ANALOG]])

    def test_a_failure_on_a_device_already_there_is_tried_again(self):
        pactl = BusyPactl("set-default-sink", 1)
        pactl.cards[0]["active_profile"] = HDMI
        pactl.sinks = [device(HDMI_SINK, {"hdmi-output-0": port("HDMI")}, "hdmi-output-0")]
        result = audio_ports.main(["profile", "output", CARD, "hdmi-output-0"], run=pactl, sleep=lambda _: None)
        self.assertTrue(result["ok"])
        self.assertEqual(pactl.calls, [["set-default-sink", HDMI_SINK]])

    def test_names_that_look_like_options_are_dropped(self):
        pactl = FakePactl()
        pactl.sinks = [device(SINK, {"-s": port("Option"), "a\nb": port("Break")}, "-s")]
        pactl.cards = []
        self.assertEqual(audio_ports.main(["list"], run=pactl)["outputs"], [])

    def test_the_label_is_the_description_of_the_port(self):
        result = audio_ports.main(["list"], run=FakePactl())
        self.assertEqual([entry["label"] for entry in result["outputs"]], ["Speakers", "Headphones", "HDMI"])

    def test_a_port_without_a_description_is_labelled_with_its_name(self):
        for description in ("", "   ", None, 5):
            with self.subTest(description=description):
                pactl = FakePactl()
                for item in (*pactl.sinks[0]["ports"], *pactl.cards[0]["ports"].values()):
                    item["description"] = description
                result = audio_ports.main(["list"], run=pactl)
                self.assertEqual([entry["label"] for entry in result["outputs"]],
                                 ["analog-output-speaker", "analog-output-headphones", "hdmi-output-0"])

    def test_a_device_with_an_unusable_name_does_not_hide_the_next_one(self):
        for name in (None, "", "--help"):
            with self.subTest(name=name):
                pactl = FakePactl()
                pactl.sinks.insert(0, {**pactl.sinks[0], "name": name})
                result = audio_ports.main(["list"], run=pactl)
                self.assertEqual([entry["node"] for entry in result["outputs"] if entry["node"]], [SINK, SINK])

    def test_a_card_with_an_unusable_name_does_not_hide_the_next_one(self):
        for name in (None, "", "--help"):
            with self.subTest(name=name):
                pactl = FakePactl()
                pactl.cards.insert(0, {**pactl.cards[0], "name": name, "properties": {}})
                result = audio_ports.main(["list"], run=pactl)
                self.assertEqual([(entry["card"], entry["port"]) for entry in result["outputs"] if not entry["node"]],
                                 [(CARD, "hdmi-output-0")])

    def test_properties_of_the_wrong_type_are_ignored(self):
        for value in (5, "text", ["list"], None):
            with self.subTest(value=value):
                pactl = FakePactl()
                for item in (*pactl.sinks, *pactl.sources, *pactl.cards):
                    item["properties"] = value
                result = audio_ports.main(["list"], run=pactl)
                self.assertTrue(result["ok"])
                self.assertEqual([entry["port"] for entry in result["outputs"]],
                                 ["analog-output-speaker", "analog-output-headphones", "hdmi-output-0"])
                self.assertEqual(result["outputs"][-1]["detail"], "")

    def test_a_device_with_an_unusable_name_is_never_passed_to_pactl(self):
        pactl = FakePactl()
        pactl.cards[0]["active_profile"] = HDMI
        pactl.sinks = [{**old_hdmi_sink(), "name": "--help"}, old_hdmi_sink()]
        self.assertTrue(audio_ports.main(["profile", "output", CARD, "hdmi-output-0"], run=pactl)["ok"])
        self.assertEqual(pactl.calls, [["set-default-sink", HDMI_SINK]])

    def test_a_card_with_an_unusable_name_is_never_passed_to_pactl(self):
        pactl = FakePactl()
        pactl.cards[0]["name"] = "--help"
        result = audio_ports.main(["profile", "output", "--help", "hdmi-output-0"],
                                  run=pactl, sleep=lambda _: None)
        self.assertFalse(result["ok"])
        self.assertEqual(pactl.calls, [])

    def test_an_active_profile_without_the_direction_is_left_for_one_that_has_it(self):
        capture = "input:analog-stereo"
        pactl = FakePactl()
        pactl.cards[0]["profiles"][capture] = {"sinks": 0, "sources": 1, "priority": 1, "available": True}
        pactl.cards[0]["ports"]["hdmi-output-0"]["profiles"].append(capture)
        pactl.cards[0]["active_profile"] = capture
        pactl.sinks = []
        result = audio_ports.main(["profile", "output", CARD, "hdmi-output-0"], run=pactl, sleep=lambda _: None)
        self.assertTrue(result["ok"])
        self.assertEqual(pactl.calls, [["set-card-profile", CARD, HDMI], ["set-default-sink", HDMI_SINK]])

    def test_an_active_profile_with_only_the_direction_of_the_port_is_kept(self):
        pactl = FakePactl()
        # HDMI, the other profile of the port, keeps a direction this one does not have.
        pactl.cards[0]["active_profile"] = "output:hdmi-stereo"
        pactl.sinks = []

        def arrive(_):
            pactl.sinks = [old_hdmi_sink()]

        result = audio_ports.main(["profile", "output", CARD, "hdmi-output-0"], run=pactl, sleep=arrive)
        self.assertTrue(result["ok"])
        self.assertEqual(pactl.calls, [["set-default-sink", HDMI_SINK]])

    def test_profile_switch_then_makes_the_new_device_default(self):
        pactl = FakePactl()
        result = audio_ports.main(["profile", "output", CARD, "hdmi-output-0"],
                                  run=pactl, sleep=lambda _: None)
        self.assertTrue(result["ok"])
        self.assertEqual(pactl.calls, [["set-card-profile", CARD, HDMI], ["set-default-sink", HDMI_SINK]])

    def test_a_second_profile_switch_of_the_same_card_wins(self):
        pactl = TwoHdmiPactl()
        for name in ("hdmi-output-0", "hdmi-output-1"):
            # Both were clicked on the first listing: the second runs after the card changed.
            result = audio_ports.main(["profile", "output", CARD, name], run=pactl, sleep=lambda _: None)
            self.assertTrue(result["ok"])
        self.assertEqual(pactl.calls, [["set-card-profile", CARD, HDMI], ["set-default-sink", HDMI_SINK],
                                       ["set-card-profile", CARD, HDMI2], ["set-default-sink", HDMI2_SINK]])

    def test_the_profile_is_chosen_from_the_listing_in_force_when_it_runs(self):
        pactl = FakePactl()
        # Since the click the input direction went away, so the output-only profile now wins.
        pactl.cards[0]["active_profile"] = "off"
        # Without an input to keep, the profile with nothing plugged in it wins over priority.
        pactl.cards[0]["profiles"]["output:hdmi-stereo"]["priority"] = 10
        result = audio_ports.main(["profile", "output", CARD, "hdmi-output-0"], run=pactl, sleep=lambda _: None)
        self.assertTrue(result["ok"])
        self.assertEqual(pactl.calls[0], ["set-card-profile", CARD, "output:hdmi-stereo"])

    def test_a_port_already_exposed_is_activated_without_switching_the_profile(self):
        for active, changes in (("hdmi-output-0", [["set-sink-port", HDMI_SINK, "hdmi-output-1"]]),
                                ("hdmi-output-1", [])):
            with self.subTest(active=active):
                pactl = FakePactl()
                pactl.sinks = [device(HDMI_SINK, {"hdmi-output-0": port("HDMI"), "hdmi-output-1": port("HDMI 2")},
                                      active)]
                result = audio_ports.main(["profile", "output", CARD, "hdmi-output-1"], run=pactl)
                self.assertTrue(result["ok"])
                self.assertEqual(pactl.calls, [*changes, ["set-default-sink", HDMI_SINK]])

    def test_an_input_port_already_exposed_becomes_the_default_source(self):
        pactl = FakePactl()
        self.assertTrue(audio_ports.main(["profile", "input", CARD, "analog-input-mic"], run=pactl)["ok"])
        self.assertEqual(pactl.calls, [["set-default-source", SOURCE]])

    def test_profile_switch_also_selects_the_port_when_another_one_is_active(self):
        sink = device(HDMI_SINK, {"hdmi-output-0": port("HDMI"), "hdmi-output-1": port("HDMI 2")}, "hdmi-output-1")
        pactl = SwitchingPactl(sinks=[sink])
        result = audio_ports.main(["profile", "output", CARD, "hdmi-output-0"],
                                  run=pactl, sleep=lambda _: None)
        self.assertTrue(result["ok"])
        self.assertEqual(pactl.calls, [["set-card-profile", CARD, HDMI],
                                       ["set-sink-port", HDMI_SINK, "hdmi-output-0"],
                                       ["set-default-sink", HDMI_SINK]])

    def test_profile_switch_gives_up_when_the_device_never_appears(self):
        pactl, pauses = SwitchingPactl(), []
        result = audio_ports.main(["profile", "output", CARD, "hdmi-output-0"],
                                  run=pactl, sleep=pauses.append)
        self.assertFalse(result["ok"])
        self.assertEqual(pauses, [audio_ports.PROFILE_DELAY] * audio_ports.PROFILE_ATTEMPTS)
        # The direction of the port is known: the previous profile comes back all the same.
        self.assertEqual(pactl.calls, [["set-card-profile", CARD, HDMI], ["set-card-profile", CARD, ANALOG]])
        self.assertEqual(len(result["outputs"]), 3)

    def test_profile_switch_stops_when_the_card_disappears(self):
        pactl, pauses = SwitchingPactl(cards=[]), []
        result = audio_ports.main(["profile", "output", CARD, "hdmi-output-0"],
                                  run=pactl, sleep=pauses.append)
        self.assertFalse(result["ok"])
        self.assertEqual(pauses, [])
        self.assertEqual(pactl.calls, [["set-card-profile", CARD, HDMI]])

    def test_a_failed_change_still_lists_the_ports(self):
        for arguments in (["port", "output", SINK, "analog-output-headphones"],
                          ["profile", "output", CARD, "hdmi-output-0"]):
            with self.subTest(arguments=arguments):
                result = audio_ports.main(arguments, run=RefusingPactl(), sleep=lambda _: None)
                self.assertFalse(result["ok"])
                self.assertEqual(len(result["outputs"]), 3)

    def test_ports_or_profiles_of_the_wrong_type_are_ignored(self):
        for value in (5, 1.5, True, "text", None):
            with self.subTest(value=value):
                pactl = FakePactl()
                pactl.sinks[0]["ports"] = value
                pactl.cards[0]["profiles"] = value
                result = audio_ports.main(["list"], run=pactl)
                self.assertTrue(result["ok"])
                self.assertEqual(result["outputs"], [])
                pactl.cards[0]["ports"] = value
                self.assertEqual(audio_ports.main(["list"], run=pactl)["outputs"], [])

    def test_a_type_error_fails_without_entries(self):
        def broken(arguments):
            raise TypeError("unexpected shape")

        for arguments in (["list"], ["port", "output", SINK, "analog-output-speaker"],
                          ["profile", "output", CARD, "hdmi-output-0"]):
            with self.subTest(arguments=arguments):
                self.assertEqual(audio_ports.main(arguments, run=broken, sleep=lambda _: None),
                                 {"ok": False, "listed": False, "outputs": [], "inputs": []})

    def test_without_cards_device_ports_remain(self):
        pactl = FakePactl()
        pactl.cards = {}
        self.assertEqual(len(audio_ports.main(["list"], run=pactl, sleep=lambda _: None)["outputs"]), 2)

    def test_missing_pactl_or_bad_output_fails_without_entries(self):
        def missing(arguments):
            raise FileNotFoundError(audio_ports.PACTL)

        def timeout(arguments):
            raise subprocess.TimeoutExpired(audio_ports.PACTL, audio_ports.TIMEOUT)

        for run in (missing, timeout, lambda arguments: "not json"):
            self.assertEqual(audio_ports.main(["list"], run=run, sleep=lambda _: None),
                             {"ok": False, "listed": False, "outputs": [], "inputs": []})

    def test_the_sink_of_a_second_card_does_not_hide_the_ports_of_the_first(self):
        for identified in (True, False):
            with self.subTest(identified=identified):
                pactl = FakePactl()
                second, _ = two_cards(pactl, identified)
                pactl.sinks.append(second)
                result = audio_ports.main(["list"], run=pactl)
                self.assertIn(("", HDMI, "hdmi-output-0", False, True), outputs(result))
                self.assertEqual({entry["node"]: entry["card"] for entry in result["outputs"] if entry["node"]},
                                 {SINK: CARD, SINK2: CARD2})

    def test_a_profile_switch_takes_the_device_of_its_own_card(self):
        for identified in (True, False):
            with self.subTest(identified=identified):
                pactl = SwitchingPactl()
                second, first = two_cards(pactl, identified)
                pactl.sinks.append(second)
                pactl.after = {"sinks": [second, first]}
                result = audio_ports.main(["profile", "output", CARD, "hdmi-output-0"],
                                          run=pactl, sleep=lambda _: None)
                self.assertTrue(result["ok"])
                self.assertEqual(pactl.calls, [["set-card-profile", CARD, HDMI], ["set-default-sink", HDMI_SINK]])

    def test_a_device_is_matched_by_name_only_when_it_does_not_say_its_card(self):
        card = {"name": CARD, "properties": {"alsa.card": "0"}}
        second = {"name": CARD2, "properties": {"alsa.card": "1"}}
        bluetooth = {"name": "bluez_card.AA_BB", "properties": {}}
        cards = [card, second, bluetooth]
        cases = [
            ("unrelated", {"device.name": CARD}, [card]),
            (SINK, {"device.name": "alsa_card.other"}, []),
            ("unrelated", {"alsa.card": "1"}, [second]),
            (SINK, {"alsa.card": "7"}, []),
            (SINK, {"device.name": "alsa_card.other", "alsa.card": "0"}, [card]),
            (SINK, {}, [card]),
            (SINK2, {}, [second]),
            ("bluez_output.AA_BB.1", {}, [bluetooth]),
            ("bluez_output.AA_BB", {}, [bluetooth]),
            ("alsa_output.pci-0000_00_1f.30.analog-stereo", {}, []),
        ]
        for name, properties, owners in cases:
            with self.subTest(name=name, properties=properties):
                sink = {"name": name, "properties": properties}
                self.assertEqual([item for item in cards if audio_ports._belongs(sink, item, cards)], owners)

    def test_pactl_runs_without_a_shell_with_a_limit_and_an_untranslated_locale(self):
        with mock.patch.dict(os.environ, {"LC_ALL": "es_ES.UTF-8", "SWAYSHELL_MARK": "1"}), \
                mock.patch.object(audio_ports.subprocess, "run",
                                  return_value=SimpleNamespace(stdout="listing")) as run:
            self.assertEqual(audio_ports.run_pactl(["-f", "json", "list", "cards"]), "listing")
        run.assert_called_once()
        self.assertEqual(run.call_args.args, (["/usr/bin/pactl", "-f", "json", "list", "cards"],))
        options = run.call_args.kwargs
        self.assertNotIn("shell", options)
        self.assertTrue(options["check"])
        self.assertTrue(options["capture_output"])
        self.assertEqual(options["timeout"], audio_ports.TIMEOUT)
        self.assertEqual(options["env"]["LC_ALL"], "C.UTF-8")
        self.assertEqual(options["env"]["SWAYSHELL_MARK"], "1")

    def test_run_as_a_script_writes_the_result_as_json(self):
        script = str(ROOT / "lib/swayshell/audio_ports.py")
        for arguments, extra in ((["list"], {"ok": True}),
                                 (["unload-module", "0"], {"ok": False, "listed": False})):
            with self.subTest(arguments=arguments), \
                    mock.patch.object(sys, "argv", [script, *arguments]), \
                    mock.patch.object(subprocess, "run", return_value=SimpleNamespace(stdout="[]")), \
                    contextlib.redirect_stdout(io.StringIO()) as written:
                runpy.run_path(script, run_name="__main__")
                self.assertEqual(json.loads(written.getvalue()), {**extra, "outputs": [], "inputs": []})


if __name__ == "__main__":
    unittest.main()
