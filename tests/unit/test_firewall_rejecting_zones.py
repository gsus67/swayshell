"""A zone with the ACCEPT target that ends in a reject of the rest filters (nm-shared, libvirt) (#467).

Only that pattern is recognized, only from the rules in execution, and whatever cannot be checked fails closed.
"""

import sys
import unittest
from pathlib import Path
from unittest.mock import Mock

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tests.unit import profile_env  # noqa: F401 - throwaway profile

sys.path.insert(0, str(ROOT / "lib"))

from swayshell import firewall as fw
from swayshell import firewalld_dbus as dbus

NM_SHARED = ['rule priority="32767" reject']


class RichRulesRejectTheRestTests(unittest.TestCase):
    def test_the_shared_connection_zones_are_recognized(self):
        for rules in (NM_SHARED,
                      ['rule priority="32767" drop'],
                      ['rule priority="32767" reject type="icmp-host-prohibited"'],
                      ['rule priority="32767" log prefix="x" level="info" limit value="1/m" reject'],
                      ['rule priority="-10" service name="ssh" accept', 'rule priority="32767" reject'],
                      # At priority 0 firewalld evaluates what denies before what allows.
                      ['rule accept', 'rule reject'],
                      # A limited accept with conditions, and the elements and their attributes, are conditions.
                      ['rule priority="-10" source address="10.0.0.0/8" accept limit value="1/m" burst="5"',
                       'rule priority="32767" reject'],
                      ['rule priority="-10" protocol value="icmp" accept',
                       'rule priority="-10" forward-port port="80" protocol="tcp" to-port="8080"',
                       'rule priority="-10" nflog group="1" queue-size="10" mark set="1"',
                       'rule priority="32767" reject']):
            with self.subTest(rules=rules):
                self.assertTrue(fw.rich_rules_reject_the_rest(rules))

    def test_an_accept_whose_values_leave_traffic_out_is_recognized(self):
        for condition in ('source address="192.168.1.5"',
                          'source address="192.168.1.0/255.255.255.0"',
                          'destination address="fe80::/64"',
                          'source mac="00:11:22:33:44:55"',
                          'source ipset="lan"',
                          'port port="22" protocol="tcp"',
                          'port port="1000-2000" protocol="udp"',
                          'protocol value="ipv6-icmp"',
                          'icmp-type name="echo-request"',
                          # One condition that narrows is enough.
                          'source address="0.0.0.0/0" service name="ssh"',
                          'source NOT address="10.0.0.0/8" service name="ssh"',
                          'protocol value="esp" log limit value="1/m"'):
            rules = [f'rule priority="-10" {condition} accept', 'rule priority="32767" reject']
            with self.subTest(condition=condition):
                self.assertTrue(fw.rich_rules_reject_the_rest(rules))

    def test_an_accept_whose_values_leave_nothing_out_is_unconditional(self):
        for condition in ('family="ipv4" source address="0.0.0.0/0"',
                          'family="ipv4" destination address="0.0.0.0/0"',
                          'family="ipv6" source address="::/0"',
                          'family="ipv6" destination address="::/0"',
                          'source address="10.1.2.3/0"',
                          'source address="0.0.0.0/0.0.0.0"',
                          'source address="not-an-address"',
                          # An inverted address accepts all the rest.
                          'source NOT address="10.0.0.0/8"',
                          'destination not address="10.0.0.0/8"',
                          'source address="10.0.0.0/8" invert="true"',
                          'source NOT ipset="lan"',
                          'protocol value="tcp"',
                          'protocol value="udp"',
                          'protocol value="all"',
                          'protocol value="ip"',
                          'protocol value="0"',
                          'port port="1-65535" protocol="tcp"',
                          'port port="0-65535" protocol="tcp"',
                          'source-port port="53" protocol="udp"',
                          'service name=""'):
            rules = [f'rule priority="-10" {condition} accept', 'rule priority="32767" reject']
            with self.subTest(condition=condition):
                self.assertFalse(fw.rich_rules_reject_the_rest(rules))

    def test_an_accept_of_almost_every_port_leaves_the_zone_open(self):
        reject = 'rule priority="32767" reject'

        def accept(ports, priority=-10, protocol="tcp"):
            return f'rule priority="{priority}" port port="{ports}" protocol="{protocol}" accept'

        for rules in ([accept("1-65534")],
                      [accept("2-65535")],
                      [accept("1-32768")],
                      [accept("1-1025")],
                      # Several narrow ranges that add up to more than the limit.
                      [accept("1-1024"), accept("1025-2048")],
                      # The same numbers in another protocol are other ports.
                      [accept("1-1024"), accept("1-1024", protocol="udp")],
                      # The family does not make it narrower.
                      ['rule family="ipv4" port port="1-65534" protocol="tcp" accept'],
                      # At an equal priority other than 0 the accept goes before the reject.
                      [accept("1-1024"), accept("1025-2048", priority=32767)]):
            with self.subTest(rules=rules):
                self.assertFalse(fw.rich_rules_reject_the_rest([*rules, reject]))
        for rules in ([accept("1-1024")],
                      [accept("1-1024"), accept("1-1024")],
                      [accept("1-512"), accept("1-512", protocol="udp")],
                      # Restricted by its source too, so the ports are not opened to everyone.
                      ['rule priority="-10" source address="10.0.0.0/8" port port="1-65534" protocol="tcp" accept']):
            with self.subTest(rules=rules):
                self.assertTrue(fw.rich_rules_reject_the_rest([*rules, reject]))
        # Evaluated after the reject.
        self.assertTrue(fw.rich_rules_reject_the_rest(
            [accept("1-1024"), accept("1025-2048", priority=200), 'rule priority="100" reject']))

    def test_accepts_by_address_that_add_up_to_everyone_leave_the_zone_open(self):
        reject = 'rule priority="32767" reject'

        def accept(address, what="", end="source", priority=-10):
            return f'rule priority="{priority}" {end} address="{address}" {what} accept'

        def ports(address, numbers):
            return accept(address, f'port port="{numbers}" protocol="tcp"')

        def blocks(address):
            return [ports(address, f"{first}-{min(first + 1023, 65535)}") for first in range(1, 65536, 1024)]

        halves = ("0.0.0.0/1", "128.0.0.0/1")
        for rules in ([accept(half) for half in halves],
                      [accept("::/1"), accept("8000::/1")],
                      [accept(half, end="destination") for half in halves],
                      [accept(part) for part in ("0.0.0.0/1", "128.0.0.0/2", "192.0.0.0/2")],
                      # A whole protocol or almost every port narrow nothing.
                      [accept(half, 'protocol value="tcp"') for half in halves],
                      [ports(half, "1-65534") for half in halves],
                      # Each half has its ports, and together everyone has more than the limit.
                      [ports(half, numbers) for half in halves for numbers in ("1-1024", "1025-2048")],
                      # One half has everything by its address alone and the other every port, block by block.
                      [accept("0.0.0.0/1"), *blocks("128.0.0.0/1")],
                      [accept("::/1"), *blocks("8000::/1")],
                      [accept("0.0.0.0/1"), *blocks("128.0.0.0/2"), *blocks("192.0.0.0/2")],
                      # Together they are everyone, who has more ports than the limit.
                      [accept("0.0.0.0/1"), ports("128.0.0.0/1", "1-1024"), ports("128.0.0.0/1", "1025-2048")],
                      [accept("8000::/1"), ports("::/1", "1-1024"), ports("::/1", "1025-2048")]):
            with self.subTest(rules=rules):
                self.assertFalse(fw.rich_rules_reject_the_rest([*rules, reject]))
        for rules in ([accept("0.0.0.0/1"), accept("192.0.0.0/2")],
                      # Half of each family is neither of them whole.
                      [accept("0.0.0.0/1"), accept("8000::/1")],
                      [accept(half, 'service name="ssh"') for half in halves],
                      [ports(half, "1-1024") for half in halves],
                      # Restricted by something that is not an address.
                      [ports(half, "1-1024") for half in halves]
                      + ['rule priority="-10" source mac="00:11:22:33:44:55" port port="2000" protocol="tcp" accept'],
                      # Everyone has only the ports of the half that names them, within the limit.
                      [accept("0.0.0.0/1"), ports("128.0.0.0/1", "1-1024")],
                      # Not everyone: part of the addresses is left out, or each half is of another family.
                      [accept("0.0.0.0/1"), *blocks("192.0.0.0/2")],
                      [accept("0.0.0.0/1"), *blocks("8000::/1")]):
            with self.subTest(rules=rules):
                self.assertTrue(fw.rich_rules_reject_the_rest([*rules, reject]))
        # Evaluated after the reject.
        self.assertTrue(fw.rich_rules_reject_the_rest(
            [*(accept(half, priority=200) for half in halves), 'rule priority="100" reject']))
        self.assertTrue(fw.rich_rules_reject_the_rest(
            [accept("0.0.0.0/1", priority=200), *blocks("128.0.0.0/1"), 'rule priority="100" reject']))

    def test_only_at_priority_zero_does_a_reject_go_before_an_accept(self):
        for rules in (['rule priority="32767" accept', 'rule priority="32767" reject'],
                      ['rule priority="-10" accept', 'rule priority="-10" drop']):
            with self.subTest(rules=rules):
                self.assertFalse(fw.rich_rules_reject_the_rest(rules))

    def test_a_rate_limited_reject_does_not_reject_the_rest(self):
        for rules in (['rule priority="32767" reject limit value="1/h"'],
                      ['rule priority="32767" drop limit value="1/h" burst="5"']):
            with self.subTest(rules=rules):
                self.assertFalse(fw.rich_rules_reject_the_rest(rules))

    def test_log_words_and_unknown_words_never_hide_an_accept(self):
        for accept in ('rule priority="-10" nflog accept',
                       'rule priority="-10" log limit value="1/m" burst="5" accept',
                       'rule priority="-10" accept limit value="1/m"',
                       'rule priority="-10" bogus-word accept',
                       'rule priority="-10" accept log'):
            with self.subTest(accept=accept):
                self.assertFalse(fw.rich_rules_reject_the_rest([accept, 'rule priority="32767" reject']))

    def test_anything_that_is_not_a_final_reject_of_everything_is_not(self):
        for rules in ([],
                      # Without a reject, or one that only covers part of the traffic.
                      ['rule priority="32767" family="ipv4" reject'],
                      ['rule priority="32767" service name="ssh" reject'],
                      ['rule priority="32767" port port="22" protocol="tcp" reject'],
                      ['rule priority="32767" source address="10.0.0.0/8" reject'],
                      ['rule priority="32767" masquerade'],
                      ['rule priority="32767" accept'],
                      # An accept without conditions that is evaluated before the reject.
                      ['rule priority="-10" accept', 'rule priority="32767" reject'],
                      ['rule accept', 'rule priority="32767" reject'],
                      # Not understood: a rule that cannot be read, or text that is not a rule at all.
                      ['rule priority="32767" reject', "not a rule"],
                      ['rule priority="32767" reject', 'rule "unclosed'],
                      ['rule priority="32767" bogus-word reject']):
            with self.subTest(rules=rules):
                self.assertFalse(fw.rich_rules_reject_the_rest(rules))

    def test_what_is_not_a_list_of_text_rules_is_not_recognized(self):
        for rules in (None, 'rule priority="32767" reject', {"a": 1}, 3, [None], [["rule", "reject"]],
                      [b"rule reject"]):
            with self.subTest(rules=rules):
                self.assertFalse(fw.rich_rules_reject_the_rest(rules))

    def test_a_log_prefix_cannot_pass_for_the_action(self):
        for rules in (['rule priority="32767" service name="ssh" log prefix="reject" accept'],
                      ['rule priority="32767" log prefix="reject"']):
            with self.subTest(rules=rules):
                self.assertFalse(fw.rich_rules_reject_the_rest(rules))


class FilteringZoneTests(unittest.TestCase):
    def test_accept_filters_only_with_a_verified_final_reject(self):
        self.assertEqual(fw.validate_filtering_zone("nm-shared", "ACCEPT", True), "nm-shared")
        for verified in (False, None, "yes", 1):
            with self.subTest(verified=verified), self.assertRaises(fw.FirewallError) as refused:
                fw.validate_filtering_zone("nm-shared", "ACCEPT", verified)
            self.assertEqual(str(refused.exception), "firewall.zone_open_refused")
        with self.assertRaises(fw.FirewallError) as refused:
            fw.validate_filtering_zone("nm-shared", "ACCEPT")
        self.assertEqual(str(refused.exception), "firewall.zone_open_refused")

    def test_the_final_reject_never_rescues_trusted_or_an_unknown_target(self):
        for zone, target, key in (("trusted", "ACCEPT", "firewall.zone_open_refused"),
                                  ("lab", "CONTINUE", "firewall.zone_target_unknown"),
                                  ("lab", "", "firewall.zone_target_unknown"),
                                  ("lab", None, "firewall.zone_target_unknown")):
            with self.subTest(zone=zone, target=target), self.assertRaises(fw.FirewallError) as refused:
                fw.validate_filtering_zone(zone, target, True)
            self.assertEqual(str(refused.exception), key)

    def test_the_zone_read_in_execution_carries_the_verdict(self):
        def client(target, rules=None):
            client = Mock()
            client.get_zone_settings.return_value = {"target": target, **({"rules_str": rules} if rules else {})}
            return client

        self.assertEqual(fw.read_filtering_zone(client("ACCEPT", NM_SHARED), "nm-shared"),
                         ("nm-shared", "ACCEPT", True))
        self.assertEqual(fw.read_filtering_zone(client("default"), "work"), ("work", "default", False))
        for rules in (None, ['rule family="ipv4" reject']):
            with self.subTest(rules=rules), self.assertRaises(fw.FirewallError) as refused:
                fw.read_filtering_zone(client("ACCEPT", rules), "lab")
            self.assertEqual(str(refused.exception), "firewall.zone_open_refused")
        broken = Mock()
        broken.get_zone_settings.side_effect = dbus.FirewalldDBusError("failed")
        with self.assertRaises(fw.FirewallError) as refused:
            fw.read_filtering_zone(broken, "lab")
        self.assertEqual(str(refused.exception), "firewall.zone_target_unknown")


class RejectingZonesOfThePayloadTests(unittest.TestCase):
    def test_a_runtime_read_names_the_accept_zones_that_reject_the_rest(self):
        for settings, expected in (({"target": "ACCEPT", "rules_str": NM_SHARED}, True),
                                   ({"target": "accept", "rules_str": NM_SHARED}, True),
                                   ({"target": "ACCEPT"}, False),
                                   ({"target": "ACCEPT", "rules_str": ['rule family="ipv4" reject']}, False),
                                   # A zone that does not accept everything is not "rejecting" in this sense.
                                   ({"target": "default", "rules_str": NM_SHARED}, False),
                                   ({"target": "DROP", "rules_str": NM_SHARED}, False),
                                   (None, False), ("ACCEPT", False)):
            with self.subTest(settings=settings):
                self.assertIs(fw._dbus_rejects_rest(settings), expected)

    def test_a_full_listing_names_the_accept_zones_that_reject_the_rest(self):
        sections = {
            "nm-shared": ["nm-shared (active)", "  target: ACCEPT", "  interfaces: virbr0", "  rich rules: ",
                          '\trule priority="32767" reject'],
            "lab": ["lab (active)", "  target: ACCEPT", "  rich rules: ",
                    '\trule priority="32767" family="ipv4" reject'],
            "open": ["open (active)", "  target: ACCEPT"],
            "work": ["work (active)", "  target: default", "  rich rules: ", '\trule priority="32767" reject'],
        }
        targets = {"nm-shared": "ACCEPT", "lab": "ACCEPT", "open": "ACCEPT", "work": "default"}
        self.assertEqual(fw._listed_rejecting_zones(sections, targets), ["nm-shared"])
        # A target that was not read is never taken for ACCEPT-plus-reject.
        self.assertEqual(fw._listed_rejecting_zones(sections, {}), [])

    def test_a_rule_shown_cut_is_not_the_whole_rule(self):
        sections = {"nm-shared": ["nm-shared (active)", "  target: ACCEPT", "  rich rules: ",
                                  '\trule priority="32767" reject' + " " * 3 + "x" * 5000]}
        self.assertEqual(fw._listed_rejecting_zones(sections, {"nm-shared": "ACCEPT"}), [])


if __name__ == "__main__":
    unittest.main()
