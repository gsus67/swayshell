import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
NODE = shutil.which("node")
QS = shutil.which("quickshell") or shutil.which("qs")
sys.path.insert(0, str(ROOT))
from tests.unit import profile_env  # noqa: F401 - throwaway profile
from tests.unit.probe_process import run_in_group

UUID = "aabbccdd-1111-2222-3333-444444444444"


def logged_runs(log):
    """Progress for run_in_group: it grows with every run that the fake nmcli writes to `log`.

    The probes cannot be given a fixed time: every run of the fake takes longer on a loaded machine.
    They are stopped when no run has been logged for the timeout (a hang), or by the ceiling.
    """
    def size():
        try:
            return log.stat().st_size
        except FileNotFoundError:
            return 0
    return size


# "nmcli --terse --escape yes ... device show" prints in multiline mode, where values are
# never escaped ("--escape" only applies to terse tabular output).
DEVICE_SHOW = "\n".join([
    "GENERAL.DEVICE:wlan0",
    "IP4.ADDRESS[1]:192.168.1.20/24",
    "IP4.GATEWAY:192.168.1.1",
    "IP4.ROUTE[1]:dst = 192.168.1.0/24, nh = 0.0.0.0, mt = 600",
    "IP4.DNS[1]:192.168.1.1",
    "IP6.ADDRESS[1]:2001:db8::20/64",
    "IP6.ADDRESS[2]:fe80::a8bb:ccff:fedd:eeff/64",
    "IP6.GATEWAY:fe80::1",
    "IP6.ROUTE[1]:dst = fe80::/64, nh = ::, mt = 1024",
    "IP6.DNS[1]:2001:db8::53",
    "IP6.DNS[2]:fe80::1",
    "",
    "GENERAL.DEVICE:eth0",
    "IP4.GATEWAY:",
    "IP6.ADDRESS[1]:fe80::2/64",
    "IP6.GATEWAY:",
]) + "\n"


@unittest.skipUnless(NODE, "node requerido para probar NetworkModel.js")
class NetworkPanelModelTests(unittest.TestCase):
    """Pure validation and argv builders from NetworkModel.js. nmcli is never executed here."""

    def call(self, function, *args):
        result = subprocess.run(  # noqa: S603 - resolved node, fixed local model, data on stdin
            [NODE, "-e", """
                const fs = require('fs');
                const vm = require('vm');
                const context = vm.createContext({});
                vm.runInContext(fs.readFileSync(process.argv[1], 'utf8'), context);
                const input = JSON.parse(fs.readFileSync(0, 'utf8'));
                console.log(JSON.stringify(context[input.function](...input.args)));
            """, str(ROOT / "shell/core/NetworkModel.js")],
            input=json.dumps({"function": function, "args": list(args)}),
            text=True, capture_output=True, check=True, timeout=5,
        )
        return json.loads(result.stdout)

    def test_ipv4_accepts_only_plain_dotted_quads(self):
        # Dato de prueba positivo: 0.0.0.0 es una IPv4 válida, no un bind de red.
        for good in ["0.0.0.0", "192.168.1.20", "255.255.255.255", "10.0.0.1"]:  # noqa: S104 - test data, nothing binds to it
            with self.subTest(good=good):
                self.assertTrue(self.call("validIpv4", good))
        for bad in ["01.2.3.4", "256.1.1.1", "1.2.3", "1.2.3.4.5", "1.2.3.4 ", "1.2.3.4;id",
                    "1.2.3.-4", "+1.2.3.4", "", None, 7]:
            with self.subTest(bad=bad):
                self.assertFalse(self.call("validIpv4", bad))

    def test_address_needs_valid_ip_and_prefix_1_to_32(self):
        self.assertTrue(self.call("validAddress", "192.168.1.20/24"))
        self.assertTrue(self.call("validAddress", "10.0.0.1/32"))
        for bad in ["192.168.1.20", "/24", "192.168.1.20/0", "192.168.1.20/33", "192.168.1.20/24x",
                    "192.168.1.300/24", "192.168.1.20/-1", None]:
            with self.subTest(bad=bad):
                self.assertFalse(self.call("validAddress", bad))

    def test_gateway_may_be_empty_otherwise_must_be_ipv4(self):
        self.assertTrue(self.call("validGateway", ""))
        self.assertTrue(self.call("validGateway", "192.168.1.1"))
        for bad in ["gateway.local", "192.168.1.1/24", "0.0.0.0", "127.0.0.1", "127.255.255.254"]:  # noqa: S104 - rejected gateways, nothing binds to them
            with self.subTest(bad=bad):
                self.assertFalse(self.call("validGateway", bad))

    def test_dns_list_splits_and_rejects_bad_or_too_many_entries(self):
        self.assertEqual(self.call("dnsList", "1.1.1.1, 1.0.0.1;9.9.9.9 4.4.4.4"),
                         ["1.1.1.1", "1.0.0.1", "9.9.9.9", "4.4.4.4"])
        for bad in ["", "   ", "1.1.1.1 example.com", "1.1.1.1 1.0.0.1 9.9.9.9 4.4.4.4 8.8.8.8", None]:
            with self.subTest(bad=bad):
                self.assertIsNone(self.call("dnsList", bad))

    def test_dns_presets_and_modes(self):
        self.assertEqual(self.call("dnsServers", "public_1", ""), ["1.1.1.1", "1.0.0.1"])
        self.assertEqual(self.call("dnsServers", "public_8", ""), ["8.8.8.8", "8.8.4.4"])
        self.assertEqual(self.call("dnsServers", "dhcp", "1.1.1.1"), [])
        self.assertEqual(self.call("dnsServers", "custom", "9.9.9.9"), ["9.9.9.9"])
        self.assertIsNone(self.call("dnsServers", "custom", "bad"))
        self.assertIsNone(self.call("dnsServers", "toString", ""))

    def test_dns_preset_requires_ignoring_automatic_dns(self):
        for addresses, mode in (("1.1.1.1,1.0.0.1", "public_1"), ("8.8.8.8,8.8.4.4", "public_8")):
            with self.subTest(addresses=addresses):
                fields = f"ipv4.method:auto\nipv4.dns:{addresses}\nipv4.ignore-auto-dns:"
                self.assertEqual(self.call("profileIpv4", fields + "yes")["dnsMode"], mode)
                self.assertEqual(self.call("profileIpv4", fields + "no")["dnsMode"], "custom")

    def test_connection_details_keep_ipv4_and_unescaped_ipv6_values(self):
        devices = [{"name": name, "type": kind, "state": "connected", "connection": "c:" + name}
                   for name, kind in (("wlan0", "wifi"), ("eth0", "ethernet"))]
        self.assertEqual(self.call("connectionDetails", DEVICE_SHOW, devices), [
            {"name": "wlan0", "connection": "c:wlan0", "type": "wifi",
             "address": ["192.168.1.20/24", "2001:db8::20/64", "fe80::a8bb:ccff:fedd:eeff/64"],
             "gateway": ["192.168.1.1", "fe80::1"],
             "dns": ["192.168.1.1", "2001:db8::53", "fe80::1"]},
            {"name": "eth0", "connection": "c:eth0", "type": "ethernet",
             "address": ["fe80::2/64"], "gateway": [], "dns": []},
        ])

    def test_multiline_properties_split_only_at_the_first_colon(self):
        text = ("GENERAL.HWADDR:AA:BB:CC:DD:EE:FF\nGENERAL.CONNECTION:cafe: floor\\west\\:\n"
                "IP6.GATEWAY:\n\nno separator\n:no key\nIP4.GATEWAY:bad\x00value\n")
        self.assertEqual(self.call("properties", text), [
            ["GENERAL.HWADDR", "AA:BB:CC:DD:EE:FF"],
            ["GENERAL.CONNECTION", "cafe: floor\\west\\:"],
            ["IP6.GATEWAY", ""],
        ])

    def test_saved_profile_with_an_uneditable_dns_server_offers_no_partial_list(self):
        for servers in ("1.1.1.1,1.0.0.1,dns+tls://9.9.9.9:853", "8.8.8.8,dns+tls://1.1.1.1:853",
                        "9.9.9.9#dns.example", "dns+tls://9.9.9.9"):
            for ignore in ("yes", "no"):
                with self.subTest(servers=servers, ignore=ignore):
                    profile = self.call("profileIpv4", f"ipv4.method:auto\nipv4.dns:{servers}\n"
                                        f"ipv4.ignore-auto-dns:{ignore}\n")
                    self.assertEqual((profile["method"], profile["dns"], profile["dnsMode"]), ("auto", "", ""))

    def test_shown_address_and_gateway_prefer_ipv4_then_routable_ipv6(self):
        link_local, routable = "fe80::2/64", "2001:db8::20/64"
        for addresses, shown in (([routable, "192.168.1.20/24"], "192.168.1.20"),
                                 ([link_local, routable], "2001:db8::20"),
                                 ([link_local], "fe80::2"), ([], "")):
            with self.subTest(addresses=addresses):
                self.assertEqual(self.call("shownAddress", addresses), shown)
        for gateways, shown in ((["fe80::1", "192.168.1.1"], "192.168.1.1"), (["fe80::1"], "fe80::1"),
                                (["0.0.0.0"], ""), ([], "")):  # noqa: S104 - dato de prueba
            with self.subTest(gateways=gateways):
                self.assertEqual(self.call("shownGateway", gateways), shown)

    def test_traffic_rates_use_elapsed_time_and_reset_when_counters_wrap(self):
        line = "  enp1s0: 4200 10 0 0 0 0 0 0 2200 12 0 0 0 0 0 0\n"
        counters = self.call("trafficCounters", line, "enp1s0")
        self.assertEqual(counters, {"rx": 4200, "tx": 2200})
        self.assertIsNone(self.call("trafficCounters", line, "enp1"))
        self.assertIsNone(self.call("trafficCounters", "enp1s0: 400", "enp1s0"))
        rates = self.call("trafficSample", {"rx": 200, "tx": 200, "time": 500}, counters, 2500)
        self.assertEqual((rates["rxRate"], rates["txRate"]), (2000, 1000))
        reset = self.call("trafficSample", rates, {"rx": 12, "tx": 1}, 3500)
        self.assertEqual((reset["rx"], reset["rxRate"], reset["txRate"]), (12, None, None))

    def test_ping_distinguishes_total_loss_from_unavailable_output(self):
        self.assertEqual(self.call("pingArgs", "wlan0", "192.0.2.1"),
                         ["/usr/bin/ping", "-4", "-n", "-I", "wlan0", "-c", "3", "-W", "1", "-w", "4", "192.0.2.1"])
        self.assertEqual(self.call("pingArgs", "-w", "192.0.2.1"), [])
        self.assertEqual(self.call("pingArgs", "wlan0", "--help"), [])
        summary = ("3 packets transmitted, 2 received, 33.3333% packet loss, time 2000ms\n"
                   "rtt min/avg/max/mdev = 7.000/8.000/9.000/1.000 ms\n")
        self.assertEqual(self.call("pingSample", summary), {"loss": 33.3333, "latency": 8})
        self.assertEqual(self.call("pingSample", "3 packets transmitted, 0 received, 100% packet loss"),
                         {"loss": 100, "latency": None})
        self.assertIsNone(self.call("pingSample", "ping: Operation not permitted"))

    def test_ping_args_supports_single_packet_and_rejects_invalid_counts(self):
        self.assertEqual(self.call("pingArgs", "wlan0", "192.0.2.1", 1),
                         ["/usr/bin/ping", "-4", "-n", "-I", "wlan0", "-c", "1", "-W", "1", "-w", "2", "192.0.2.1"])
        self.assertEqual(self.call("pingArgs", "wlan0", "192.0.2.1", 1, 1),
                         ["/usr/bin/ping", "-4", "-n", "-I", "wlan0", "-c", "1", "-W", "1", "-w", "1", "192.0.2.1"])
        for bad in [0, -1, 11, "1", None]:
            with self.subTest(bad=bad):
                self.assertEqual(self.call("pingArgs", "wlan0", "192.0.2.1", bad), [])
        self.assertEqual(self.call("pingArgs", "wlan0", "192.0.2.1", 1, 0), [])

    def test_ping_window_computes_loss_average_slides_and_resets(self):
        self.assertIsNone(self.call("pingWindow", None, None))
        w = self.call("pingWindow", None, {"loss": 0, "latency": 4})
        self.assertEqual((w["loss"], w["latency"], len(w["samples"])), (0, 4, 1))
        w = self.call("pingWindow", w, {"loss": 0, "latency": 8})
        self.assertEqual((w["loss"], w["latency"], len(w["samples"])), (0, 6, 2))
        w = self.call("pingWindow", w, {"loss": 100, "latency": None})
        self.assertAlmostEqual(w["loss"], 100 / 3)
        self.assertEqual(w["latency"], 6)
        w = self.call("pingWindow", w, {"loss": 0, "latency": 12})
        self.assertEqual((w["loss"], w["latency"], len(w["samples"])), (25, 8, 4))
        self.assertEqual(self.call("pingWindow", w, None), w)

        small = None
        for sample in [{"loss": 0, "latency": 10}, {"loss": 100, "latency": None}, {"loss": 100, "latency": None}]:
            small = self.call("pingWindow", small, sample, 2)
        self.assertEqual((small["loss"], small["latency"], len(small["samples"])), (100, None, 2))
        small = self.call("pingWindow", small, {"loss": 0, "latency": 6}, 2)
        self.assertEqual((small["loss"], small["latency"], len(small["samples"])), (50, 6, 2))

        window = None
        for i in range(25):
            sample = {"loss": 100, "latency": None} if i < 5 else {"loss": 0, "latency": 10}
            window = self.call("pingWindow", window, sample)
        self.assertEqual((window["loss"], window["latency"], len(window["samples"])), (0, 10, 20))

        reset = self.call("pingWindow", None, {"loss": 0, "latency": 2})
        self.assertEqual((reset["loss"], reset["latency"], len(reset["samples"])), (0, 2, 1))

    def test_stat_formatters_use_fixed_decimals_and_handle_missing_values(self):
        live = {"loss": 0, "latency": 0.083}
        router = {"loss": 0, "latency": 4.2}
        internet = {"loss": 0, "latency": 25.0}
        self.assertIsNone(self.call("activePingResult", None, None, None))
        self.assertEqual(self.call("activePingResult", None, None, live), live)
        self.assertEqual(self.call("activePingResult", None, router, live), router)
        self.assertEqual(self.call("activePingResult", internet, router, live), internet)

        self.assertEqual(self.call("formatLatency", live), "0.1 ms")
        self.assertEqual(self.call("formatLatency", {"loss": 0, "latency": 0}), "0.0 ms")
        self.assertEqual(self.call("formatLatency", {"loss": 0, "latency": 25}), "25.0 ms")
        for bad in [None, {}, {"loss": 100, "latency": None}, {"loss": 0, "latency": -1}, {"latency": "5"}]:
            with self.subTest(latency_bad=bad):
                self.assertEqual(self.call("formatLatency", bad), "")

        self.assertEqual(self.call("formatLoss", live), "0%")
        self.assertEqual(self.call("formatLoss", {"loss": 33.3333, "latency": 8}), "33%")
        self.assertEqual(self.call("formatLoss", {"loss": 100, "latency": None}), "100%")
        for bad in [None, {}, {"loss": -1}, {"loss": 101}, {"loss": "0"}]:
            with self.subTest(loss_bad=bad):
                self.assertEqual(self.call("formatLoss", bad), "")

        self.assertEqual(self.call("formatAmount", 0, False), "0 B")
        self.assertEqual(self.call("formatAmount", 0, True), "0 B/s")
        self.assertEqual(self.call("formatAmount", 98.1, True), "98 B/s")
        self.assertEqual(self.call("formatAmount", 1024, False), "1.0 KiB")
        self.assertEqual(self.call("formatAmount", 1536, True), "1.5 KiB/s")
        self.assertEqual(self.call("formatAmount", 664024071, False), "633.3 MiB")
        self.assertEqual(self.call("formatAmount", 3634357, False), "3.5 MiB")
        self.assertEqual(self.call("formatAmount", 1024 ** 6, False), "1024.0 PiB")
        for bad in [None, -1, "100"]:
            with self.subTest(amount_bad=bad):
                self.assertEqual(self.call("formatAmount", bad, False), "")

        sample = {"rx": 664024071, "tx": 3634357, "rxRate": 98.1, "txRate": None}
        self.assertEqual(self.call("formatTraffic", sample, "rx", False), "633.3 MiB")
        self.assertEqual(self.call("formatTraffic", sample, "tx", False), "3.5 MiB")
        self.assertEqual(self.call("formatTraffic", sample, "rxRate", True), "98 B/s")
        self.assertEqual(self.call("formatTraffic", sample, "txRate", True), "")
        self.assertEqual(self.call("formatTraffic", None, "rx", False), "")
        self.assertEqual(self.call("formatTraffic", sample, "toString", False), "")

    def test_format_amount_rounds_before_choosing_unit(self):
        cases = [
            (1023.4, True, "1023 B/s"),
            (1023.5, False, "1.0 KiB"),
            (1023.6, True, "1.0 KiB/s"),
            (1023.94 * 1024, True, "1023.9 KiB/s"),
            (1023.96 * 1024, True, "1.0 MiB/s"),
            (1023.96 * 1024 * 1024, False, "1.0 GiB"),
            (1024 ** 6, False, "1024.0 PiB"),
        ]
        for value, rate, expected in cases:
            with self.subTest(value=value, rate=rate):
                self.assertEqual(self.call("formatAmount", value, rate), expected)

    def test_ipv4_plan_updates_only_edited_groups(self):
        untouched = {"method": "auto", "address": "", "gateway": "", "dnsMode": "dhcp", "dns": ""}
        self.assertEqual(self.call("ipv4Plan", UUID, untouched), [])
        self.assertEqual(self.call("ipv4Plan", UUID, {**untouched, "dnsEdited": True, "dnsMode": "public_8"}),
                         ["connection", "modify", "uuid", UUID, "ipv4.dns", "8.8.8.8,8.8.4.4",
                          "ipv4.ignore-auto-dns", "yes"])
        manual = {**untouched, "addressEdited": True, "method": "manual",
                  "address": "192.168.1.20/24", "gateway": "192.168.1.1"}
        self.assertEqual(self.call("ipv4Plan", UUID, manual)[4:],
                         ["ipv4.method", "manual", "ipv4.addresses", "192.168.1.20/24",
                          "ipv4.gateway", "192.168.1.1"])
        self.assertEqual(self.call("ipv4Reactivate", UUID, "aaaaaaaa-1111-2222-3333-444444444444\n"), [])
        self.assertEqual(self.call("ipv4Reactivate", UUID, UUID + "\n"),
                         ["connection", "up", "uuid", UUID])

    def test_ipv4_plan_requires_a_profile_even_with_valid_edits(self):
        manual = {"method": "manual", "address": "192.0.2.20/24", "gateway": "", "addressEdited": True}
        self.assertEqual(self.call("ipv4Plan", "", manual), [])
        self.assertEqual(self.call("ipv4Plan", UUID, manual)[:4], ["connection", "modify", "uuid", UUID])

    def test_applied_profile_ipv4_merges_only_edited_groups(self):
        current = {"method": "auto", "address": "", "gateway": "", "dns": "1.1.1.1, 1.0.0.1", "dnsMode": "public_1"}
        manual = self.call("appliedProfileIpv4", current, {
            "addressEdited": True, "method": "manual", "address": "192.168.1.20/24", "gateway": "192.168.1.1",
            "dnsEdited": False, "dnsMode": "dhcp", "dns": "",
        })
        self.assertEqual(manual, {
            "method": "manual", "address": "192.168.1.20/24", "gateway": "192.168.1.1",
            "dns": "1.1.1.1, 1.0.0.1", "dnsMode": "public_1",
        })
        back_to_auto = self.call("appliedProfileIpv4", manual, {
            "addressEdited": True, "method": "auto", "address": "192.168.1.20/24", "gateway": "192.168.1.1",
            "dnsEdited": False,
        })
        self.assertEqual(back_to_auto, current)
        custom_dns = self.call("appliedProfileIpv4", manual, {
            "addressEdited": False, "dnsEdited": True, "dnsMode": "custom", "dns": "9.9.9.9 4.4.4.4",
        })
        self.assertEqual(custom_dns, {
            "method": "manual", "address": "192.168.1.20/24", "gateway": "192.168.1.1",
            "dns": "9.9.9.9, 4.4.4.4", "dnsMode": "custom",
        })
        static_dns = self.call("appliedProfileIpv4", None, {
            "dnsEdited": True, "dnsMode": "public_8", "dns": "",
        })
        self.assertEqual(static_dns, {
            "method": "", "address": "", "gateway": "", "dns": "8.8.8.8, 8.8.4.4", "dnsMode": "public_8",
        })
        dhcp_dns = self.call("appliedProfileIpv4", custom_dns, {
            "dnsEdited": True, "dnsMode": "dhcp", "dns": "",
        })
        self.assertEqual(dhcp_dns, {
            "method": "manual", "address": "192.168.1.20/24", "gateway": "192.168.1.1",
            "dns": "", "dnsMode": "dhcp",
        })

    def test_ipv4_plan_refuses_any_invalid_part(self):
        good = {"method": "manual", "address": "192.168.1.20/24", "gateway": "192.168.1.1",
                "dnsMode": "dhcp", "dns": "", "addressEdited": True, "dnsEdited": True}
        cases = [
            (UUID, {**good, "method": "shell"}),
            (UUID, {**good, "address": "192.168.1.20"}),
            (UUID, {**good, "gateway": "not-an-ip"}),
            (UUID, {**good, "dnsMode": "custom", "dns": "1.1.1.1; reboot"}),
            ("--ask", good),
            ("x;touch /tmp/x", good),
            (UUID, None),
        ]
        for uuid, cfg in cases:
            with self.subTest(uuid=uuid, cfg=cfg):
                self.assertEqual(self.call("ipv4Plan", uuid, cfg), [])

    def test_global_dns_plan_modes_and_active_reactivation(self):
        wifi_uuid = UUID
        wired_uuid = "11111111-1111-2222-3333-444444444444"
        saved = [
            {"name": "cafe", "uuid": wifi_uuid, "type": "802-11-wireless"},
            {"name": "Wired connection 1", "uuid": wired_uuid, "type": "802-3-ethernet"},
        ]
        self.assertEqual(self.call("globalDnsPlan", saved, "dhcp", "", wifi_uuid + "\n"), [
            ["connection", "modify", "uuid", wifi_uuid, "ipv4.dns", "", "ipv4.ignore-auto-dns", "no"],
            ["connection", "modify", "uuid", wired_uuid, "ipv4.dns", "", "ipv4.ignore-auto-dns", "no"],
            ["connection", "up", "uuid", wifi_uuid],
        ])
        self.assertEqual(self.call("globalDnsPlan", saved, "public_1", "", wired_uuid + "\n"), [
            ["connection", "modify", "uuid", wifi_uuid, "ipv4.dns", "1.1.1.1,1.0.0.1", "ipv4.ignore-auto-dns", "yes"],
            ["connection", "modify", "uuid", wired_uuid, "ipv4.dns", "1.1.1.1,1.0.0.1", "ipv4.ignore-auto-dns", "yes"],
            ["connection", "up", "uuid", wired_uuid],
        ])
        self.assertEqual(self.call("globalDnsPlan", saved, "public_8", "", ""), [
            ["connection", "modify", "uuid", wifi_uuid, "ipv4.dns", "8.8.8.8,8.8.4.4", "ipv4.ignore-auto-dns", "yes"],
            ["connection", "modify", "uuid", wired_uuid, "ipv4.dns", "8.8.8.8,8.8.4.4", "ipv4.ignore-auto-dns", "yes"],
        ])
        self.assertEqual(self.call("globalDnsPlan", saved, "custom", "9.9.9.9, 149.112.112.112", [wifi_uuid, wired_uuid]), [
            ["connection", "modify", "uuid", wifi_uuid, "ipv4.dns", "9.9.9.9,149.112.112.112", "ipv4.ignore-auto-dns", "yes"],
            ["connection", "modify", "uuid", wired_uuid, "ipv4.dns", "9.9.9.9,149.112.112.112", "ipv4.ignore-auto-dns", "yes"],
            ["connection", "up", "uuid", wifi_uuid],
            ["connection", "up", "uuid", wired_uuid],
        ])

    def test_global_dns_plan_rejects_invalid_mode_or_custom_dns(self):
        saved = [{"name": "cafe", "uuid": UUID}]
        cases = [
            ("custom", ""),
            ("custom", "   "),
            ("custom", "999.1.1.1"),
            ("custom", "1.1.1.1; reboot"),
            ("custom", "1.1.1.1 1.0.0.1 8.8.8.8 8.8.4.4 9.9.9.9"),
            ("custom", None),
            ("unknown", ""),
            ("toString", ""),
            ("", ""),
            (None, ""),
        ]
        for mode, custom in cases:
            with self.subTest(mode=mode, custom=custom):
                self.assertEqual(self.call("globalDnsPlan", saved, mode, custom, UUID + "\n"), [])
        self.assertEqual(self.call("globalDnsPlan", [], "public_1", "", UUID + "\n"), [])
        self.assertEqual(self.call("globalDnsPlan", None, "public_1", "", UUID + "\n"), [])

    def test_global_dns_plan_excludes_swayshell_hotspot(self):
        hotspot_uuid = "bbbbbbbb-1111-2222-3333-444444444444"
        wired_uuid = "eeeeeeee-1111-2222-3333-444444444444"
        active = "\n".join([UUID, hotspot_uuid]) + "\n"
        mixed = [
            {"name": "swayshell-hotspot", "uuid": hotspot_uuid},
            {"name": "bad", "uuid": "--ask"},
            {"name": "cafe", "uuid": UUID},
            {"name": "cafe-dup", "uuid": UUID},
            {"name": "eth", "uuid": wired_uuid},
        ]
        self.assertEqual(self.call("globalDnsPlan", mixed, "public_1", "", active), [
            ["connection", "modify", "uuid", UUID, "ipv4.dns", "1.1.1.1,1.0.0.1", "ipv4.ignore-auto-dns", "yes"],
            ["connection", "modify", "uuid", wired_uuid, "ipv4.dns", "1.1.1.1,1.0.0.1", "ipv4.ignore-auto-dns", "yes"],
            ["connection", "up", "uuid", UUID],
        ])
        only_hotspot = [
            {"name": "swayshell-hotspot", "uuid": hotspot_uuid},
        ]
        self.assertEqual(self.call("globalDnsPlan", only_hotspot, "dhcp", "", active), [])

    def test_hotspot_plan_and_qr_and_copy_keep_password_out_of_arguments(self):
        sample = " fake: \\ wifi= "
        plan = self.call("hotspotPlan", "wlan0", "SwayShell", sample)
        self.assertIn("save", plan[0])
        self.assertEqual(plan[0][plan[0].index("save") + 1], "no")
        self.assertEqual(plan[0][plan[0].index("802-11-wireless-security.psk-flags") + 1], "2")
        activate = self.call("hotspotActivateArgs", UUID)
        self.assertEqual(activate[-2:], ["passwd-file", "/dev/stdin"])
        qr = self.call("qrArgs", "SwayShell", sample)
        copy = self.call("copyArgs", sample)
        self.assertEqual(qr, ["/usr/bin/qrencode", "-t", "SVG", "-o", "-"])
        self.assertEqual(copy, ["/usr/bin/wl-copy", "--sensitive"])
        for args in plan + [activate, qr, copy]:
            self.assertFalse(any(sample in arg or arg.startswith("WIFI:") for arg in args))
        encoded = self.call("hotspotStdin", sample)
        self.assertEqual(encoded, r"802-11-wireless-security.psk:\040fake:\040\\\040wifi=\040" + "\n")
        self.assertEqual(self.call("hotspotStopArgs", UUID), ["connection", "delete", "uuid", UUID])

    def test_share_credentials_requires_the_same_active_connection(self):
        credentials = {"uuid": UUID, "path": "/org/freedesktop/NetworkManager/ActiveConnection/42"}
        self.assertTrue(self.call("hotspotShareable", credentials, credentials))
        self.assertFalse(self.call("hotspotShareable", credentials, {**credentials, "path": credentials["path"] + "1"}))
        self.assertFalse(self.call("hotspotShareable", None, credentials))

    def test_hotspot_validation_rules(self):
        cases = [
            ("wlan0", "net", "1234567"),                 # password 7 chars
            ("wlan0", "net", "x" * 64),                  # password 64 chars
            ("wlan0", "net", "pass\nword12"),            # control character
            ("wlan0", "net", "pässwörd"),                # non-ASCII passphrase
            ("wlan0", "", "12345678"),                   # empty SSID
            ("wlan0", "x" * 33, "12345678"),             # SSID over 32 bytes
            ("wlan0", "ñ" * 17, "12345678"),             # 34 UTF-8 bytes
            ("wlan0", "bad\tname", "12345678"),          # control character in SSID
            ("wlan0", "bad\ud800name", "12345678"),      # unpaired UTF-16 surrogate
            ("wlan0", "--ask", "12345678"),              # nmcli would read it as an option
            ("wlan0", "-net", "12345678"),
            ("wlan0;x", "net", "12345678"),              # interface not plain
            ("-wlan", "net", "12345678"),
            ("", "net", "12345678"),
        ]
        for ifname, ssid, password in cases:
            with self.subTest(ifname=ifname, ssid=ssid, password=password):
                self.assertEqual(self.call("hotspotPlan", ifname, ssid, password), [])
        # 16 x 'ñ' is exactly 32 UTF-8 bytes and 63 characters is the longest passphrase.
        plan = self.call("hotspotPlan", "wlan0", "ñ" * 16, "x" * 63)
        self.assertIn("ñ" * 16, plan[0])
        self.assertNotIn("x" * 63, plan[0])

    def test_wifi_payload_escapes_special_characters(self):
        self.assertEqual(self.call("wifiPayload", "casa;1,b:c\"d\\e", "pa;ss,w:rd"),
                         'WIFI:T:WPA;S:casa\\;1\\,b\\:c\\"d\\\\e;P:pa\\;ss\\,w\\:rd;;')
        self.assertEqual(self.call("wifiPayload", "SwayShell", "correct horse"),
                         "WIFI:T:WPA;S:SwayShell;P:correct horse;;")

    def test_qr_and_copy_argv_only_for_valid_input(self):
        self.assertEqual(self.call("qrArgs", "SwayShell", "short"), [])
        self.assertEqual(self.call("copyArgs", "short"), [])

    def test_wired_uuid_matches_cable_device_to_its_profile(self):
        profiles = [{"name": "Wired connection 1", "uuid": UUID}, {"name": "other", "uuid": "x"}]
        cable = {"name": "eth0", "type": "ethernet", "state": "connected", "connection": "Wired connection 1"}
        self.assertEqual(self.call("wiredUuid", profiles, [cable]), UUID)
        unplugged = {**cable, "connection": "--"}
        self.assertEqual(self.call("wiredUuid", profiles, [unplugged]), "")
        self.assertEqual(self.call("wiredUuid", profiles, []), "")

    def test_active_wifi_preserves_uuid_when_profiles_have_the_same_name(self):
        other = "bbbbbbbb-1111-2222-3333-444444444444"
        path = "/org/freedesktop/NetworkManager/ActiveConnection/3"
        active = "\n".join([
            f"office\\:east:{UUID}:802-11-wireless:activated:{path}",
            f"office\\:east:{other}:802-11-wireless:activating:{path}",
            f"swayshell-hotspot:{other}:802-11-wireless:activated:{path}",
            f"office\\:east:{other}:802-3-ethernet:activated:{path}",
        ])
        self.assertEqual(self.call("activeWifiProfiles", active), [{"name": "office:east", "uuid": UUID}])

    def test_hotspot_detection_and_hidden_client_profile(self):
        wifi = {"name": "wlan0", "type": "wifi", "state": "connected", "connection": "swayshell-hotspot"}
        path = "/org/freedesktop/NetworkManager/ActiveConnection/3"
        active = f"swayshell-hotspot:{UUID}:802-11-wireless:activated:{path}"
        self.assertEqual(self.call("activeHotspot", active), {"uuid": UUID, "path": path})
        self.assertIsNone(self.call("activeHotspot", active.replace("activated", "activating")))
        self.assertIsNone(self.call("activeHotspot", active.replace("swayshell-hotspot", "cafe")))
        self.assertEqual(self.call("wifiDevice", [wifi]), "wlan0")
        self.assertEqual(self.call("wifiDevice", []), "")
        text = (f"swayshell-hotspot:{UUID}:802-11-wireless\ncafe:{UUID}:802-11-wireless\n"
                f"wired:{UUID}:802-3-ethernet")
        self.assertEqual(self.call("profiles", text), [{"name": "cafe", "uuid": UUID}])
        self.assertEqual(self.call("profiles", text, "802-3-ethernet"), [{"name": "wired", "uuid": UUID}])

    def test_icon_follows_active_connection_and_offline_state(self):
        wifi_down = {"name": "wlan0", "type": "wifi", "state": "disconnected", "connection": "--"}
        wifi_off = {"name": "wlan0", "type": "wifi", "state": "unavailable", "connection": "--"}
        wifi_up = {"name": "wlan0", "type": "wifi", "state": "connected", "connection": "home"}
        eth_down = {"name": "eth0", "type": "ethernet", "state": "disconnected", "connection": "--"}
        eth_up = {"name": "eth0", "type": "ethernet", "state": "connected", "connection": "Wired"}

        self.assertEqual(self.call("icon", [wifi_down, eth_up], []), "ethernet")
        self.assertEqual(self.call("icon", [wifi_off, eth_up], []), "ethernet")
        self.assertEqual(self.call("icon", [wifi_up, eth_up], [{"active": True, "ssid": "home", "signal": 90}]),
                         "ethernet")
        for signal, expected in [(0, "wifi-low"), (33, "wifi-low"), (34, "wifi-medium"),
                                 (66, "wifi-medium"), (67, "wifi-high"), (100, "wifi-high")]:
            with self.subTest(signal=signal):
                self.assertEqual(
                    self.call("icon", [wifi_up, eth_down], [{"active": True, "ssid": "home", "signal": signal}]),
                    expected,
                )
        self.assertEqual(self.call("icon", [wifi_up, eth_down], []), "wifi-low")
        self.assertEqual(self.call("icon", [wifi_down, eth_down], []), "network-offline")
        self.assertEqual(self.call("icon", [eth_down], []), "network-offline")
        self.assertEqual(self.call("icon", [], []), "network-offline")

        self.assertEqual(self.call("offlineIcon", [wifi_down, eth_down], True), "network-offline")
        self.assertEqual(self.call("offlineIcon", [wifi_off, eth_down], False), "wifi-off")
        self.assertEqual(self.call("offlineIcon", [eth_down], False), "network-offline")
        self.assertEqual(self.call("offlineIcon", [], False), "network-offline")


@unittest.skipUnless(QS, "Quickshell requerido para probar la orquestación de red")
class NetworkServiceTests(unittest.TestCase):
    def test_processes_receive_credentials_on_stdin_and_apply_only_edited_ipv4(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name in ("core", "ui", "modules"):
                (root / name).symlink_to(ROOT / "shell" / name, target_is_directory=True)
            source = (ROOT / "shell/core/NetworkService.qml").read_text()
            model = (ROOT / "shell/core/NetworkModel.js").read_text()
            for name in ("nmcli", "qrencode", "wl-copy"):
                executable = root / name
                executable.write_text("#!/usr/bin/python3\n" + NETWORK_PROCESS)
                executable.chmod(0o700)
                source = source.replace(f'"/usr/bin/{name}"', json.dumps(str(executable)))
                model = model.replace(f'"/usr/bin/{name}"', json.dumps(str(executable)))
            (root / "NetworkModel.js").write_text(model)
            (root / "TestNetwork.qml").write_text("import qs.core\n" + source)
            (root / "shell.qml").write_text(NETWORK_PROBE.replace("CLIENT_UUID", json.dumps(UUID)))
            environment = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QPA_PLATFORMTHEME": "generic",
                           "XDG_RUNTIME_DIR": directory, "XDG_CONFIG_HOME": directory, "XDG_CACHE_HOME": directory}
            environment.pop("WAYLAND_DISPLAY", None)
            # Every nmcli run is logged in `argv`: the probe ends when none has run for 20 s.
            result = run_in_group(
                [QS, "-p", str(root / "shell.qml"), "--no-color"], env=environment,
                timeout=20, progress=logged_runs(root / "argv"),
            )
            output = result.stdout + result.stderr
            self.assertEqual(result.returncode, 0, output)
            for error in ("ReferenceError", "TypeError", "Binding loop", "Unable to assign"):
                self.assertNotIn(error, output)
            self.assertNotIn("sample input", output)
            self.assertEqual((root / "calls").read_text().splitlines(),
                             ["read", "modify", "client-up", "modify", "reapply", "add", "activate",
                              "qr-failure", "qr", "copy", "delete"])

    def test_the_join_form_keeps_the_notices_that_name_a_temporary_profile(self):
        leftover = ["add", "wrong-password", "delete-failed"]
        for name, steps, flags, calls in [
                ("cleanup fails", JOIN_LEFTOVER_STEPS.replace("LEFTOVER_ACTIVE", "false"), ["fail-delete"],
                 leftover + ["add", "up", "autoconnect"]),
                ("leftover connects", JOIN_LEFTOVER_STEPS.replace("LEFTOVER_ACTIVE", "true"),
                 ["fail-delete", "list-active"], leftover),
                ("autoconnect fails", JOIN_TEMPORARY_STEPS, ["fail-autoconnect", "list-active"],
                 ["add", "up", "autoconnect-failed"])]:
            with self.subTest(name), tempfile.TemporaryDirectory() as directory:
                root, result = self.run_form_probe(directory, JOIN_NOTICE_PROBE.replace("STEPS", steps), flags)
                output = result.stdout + result.stderr
                self.assertEqual(result.returncode, 0, output)
                for error in ("ReferenceError", "TypeError", "Binding loop", "Unable to assign"):
                    self.assertNotIn(error, output)
                self.assertEqual((root / "calls").read_text().splitlines(), calls)

    def test_the_busy_notice_stays_until_the_whole_chain_of_reads_ends(self):
        with tempfile.TemporaryDirectory() as directory:
            root, result = self.run_form_probe(directory, JOIN_BUSY_PROBE, ["slow"])
            output = result.stdout + result.stderr
            self.assertEqual(result.returncode, 0, output)
            for error in ("ReferenceError", "TypeError", "Binding loop", "Unable to assign"):
                self.assertNotIn(error, output)
            self.assertFalse((root / "calls").exists(), "nothing was sent")

    def test_saved_networks_past_the_row_limit_are_still_saved(self):
        uuid = "{:08d}-1111-2222-3333-444444444444"
        profiles = {uuid.format(100 + i): (f"saved {i}", f"saved {i}") for i in range(70)}
        profiles[uuid.format(200)] = ("Home", "Casa ñ")
        profiles[uuid.format(201)] = ("swayshell-join-0000000100000000", "Libre")
        with tempfile.TemporaryDirectory() as directory:
            root, result = self.run_form_probe(directory, JOIN_MANY_PROBE, profiles=profiles)
            output = result.stdout + result.stderr
            self.assertEqual(result.returncode, 0, output)
            for error in ("ReferenceError", "TypeError", "Binding loop", "Unable to assign"):
                self.assertNotIn(error, output)
            # The stale profile is deleted detached, which may outlive the shell by a moment.
            calls = root / "calls"
            deadline = time.monotonic() + 5
            while (not calls.exists() or not calls.read_text()) and time.monotonic() < deadline:
                time.sleep(0.05)
            self.assertEqual(calls.read_text().splitlines(), ["delete"])

    def test_the_fake_nmcli_never_exposes_a_half_written_store(self):
        # A detached delete runs next to the service's reads: a store rewritten in place could be
        # read empty, and the failed read left the panel on «nmcli unavailable».
        uuid = "00000001-1111-2222-3333-444444444444"
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "nmcli").write_text(JOIN_PROCESS)
            # The newline tells a rewrite of the same data apart, so ssids.json written in place shows.
            before = json.dumps({uuid: "Old"}) + "\n"
            for name in ("profiles.json", "ssids.json"):
                (root / name).write_text(before)
                # A second name for the file a reader already has open.
                os.link(root / name, root / f"{name}.seen")
            subprocess.run([sys.executable, str(root / "nmcli"), "connection", "delete", "uuid", uuid],  # noqa: S603 - this interpreter and the test's fake nmcli, no shell
                           check=True, timeout=10)
            for name in ("profiles.json", "ssids.json"):
                self.assertEqual((root / f"{name}.seen").read_text(), before, name)
            self.assertEqual(json.loads((root / "profiles.json").read_text()), {})

    def test_rebuilt_rows_keep_the_focus_between_saved_networks_of_the_same_name(self):
        uuid = "{:08d}-1111-2222-3333-444444444444"
        profiles = {uuid.format(1): ("Office", "Guest A"), uuid.format(2): ("Office", "Guest B")}
        with tempfile.TemporaryDirectory() as directory:
            _, result = self.run_form_probe(directory, JOIN_SAME_NAME_PROBE, profiles=profiles)
            output = result.stdout + result.stderr
            self.assertEqual(result.returncode, 0, output)
            for error in ("ReferenceError", "TypeError", "Binding loop", "Unable to assign"):
                self.assertNotIn(error, output)

    def test_a_missing_nmcli_ends_the_first_read_instead_of_leaving_the_service_busy(self):
        with tempfile.TemporaryDirectory() as directory:
            root, result = self.run_form_probe(directory, JOIN_NO_NMCLI_PROBE, missing=True)
            output = result.stdout + result.stderr
            self.assertFalse((root / "nmcli").exists())
            self.assertEqual(result.returncode, 0, output)
            for error in ("ReferenceError", "TypeError", "Binding loop", "Unable to assign"):
                self.assertNotIn(error, output)

    def test_a_join_step_that_fails_ends_with_the_reason_it_failed(self):
        gone = "network.nmcli_unavailable"
        # name, flags of the fake, joined, message, NetworkManager still there, calls that changed something
        for name, flags, joined, key, available, calls in [
                # The fake removes itself, so the next step really has no executable to start.
                ("nmcli removed before adding", ["vanish-after-list"], False, gone, False, []),
                ("nmcli removed before activating", ["vanish-after-add"], False, gone, False, ["add"]),
                ("nmcli removed before saving", ["vanish-after-up"], True, gone, False, ["add", "up"]),
                ("saving exits 8", ["autoconnect-exit-8"], True, gone, True,
                 ["add", "up", "autoconnect-failed"]),
                ("saving exits 127", ["autoconnect-exit-127"], True, gone, True,
                 ["add", "up", "autoconnect-failed"]),
                ("saving passes the output limit", ["autoconnect-flood"], True, "network.output_limit", True,
                 ["add", "up", "autoconnect-failed"]),
                # The read that follows the join finds no NetworkManager: what the join said stays.
                ("NetworkManager leaves after a wrong password", ["reject-password", "gone-after-join"], False,
                 "network.join_wrong_password", False, ["add", "wrong-password", "delete"]),
                ("NetworkManager leaves after a failed cleanup",
                 ["reject-password", "fail-delete", "gone-after-join"], False,
                 "network.join_cleanup_failed", False, ["add", "wrong-password", "delete-failed"])]:
            with self.subTest(name), tempfile.TemporaryDirectory() as directory:
                probe = JOIN_END_PROBE.replace("EXPECTED", json.dumps([joined, key, available]))
                root, result = self.run_form_probe(directory, probe, flags)
                output = result.stdout + result.stderr
                self.assertEqual(result.returncode, 0, output)
                for error in ("ReferenceError", "TypeError", "Binding loop", "Unable to assign"):
                    self.assertNotIn(error, output)
                log = root / "calls"
                self.assertEqual(log.read_text().splitlines() if log.exists() else [], calls)

    def run_form_probe(self, directory, probe, flags=(), profiles=None, missing=False):
        base = Path(directory)
        (base / "i18n").symlink_to(ROOT / "i18n", target_is_directory=True)
        (base / "themes").symlink_to(ROOT / "themes", target_is_directory=True)
        root = base / "shell"
        root.mkdir()
        (root / "core").symlink_to(ROOT / "shell/core", target_is_directory=True)
        shutil.copytree(ROOT / "shell/ui", root / "ui")
        shutil.copytree(ROOT / "shell/modules/network", root / "modules/network")
        # Qt's test events cannot repeat a key: the service says whether this one is a repeat.
        for relative, owner, count in [("modules/network/WifiTab.qml", "wifi", 3),
                                       ("ui/WifiJoinForm.qml", "form", 1)]:
            source = (root / relative).read_text()
            self.assertEqual(source.count("event.isAutoRepeat"), count, relative)
            (root / relative).write_text(source.replace("event.isAutoRepeat", f"{owner}.network.repeating"))
        executable = root / "nmcli"
        if not missing:
            executable.write_text("#!/usr/bin/python3\n" + JOIN_PROCESS)
            executable.chmod(0o700)
        source = (ROOT / "shell/core/NetworkService.qml").read_text()
        source = source.replace('"/usr/bin/nmcli"', json.dumps(str(executable)))
        self.assertIn("    property var joining: null\n", source)
        source = source.replace("    property var joining: null\n",
                                "    property var joining: null\n    property bool repeating: false\n")
        (root / "NetworkModel.js").write_text((ROOT / "shell/core/NetworkModel.js").read_text())
        (root / "TestNetwork.qml").write_text("import qs.core\n" + source)
        # uuid -> (profile name, SSID)
        profiles = profiles or {"99999999-1111-2222-3333-444444444444": ("Office", "Guest")}
        (root / "profiles.json").write_text(json.dumps({uuid: name for uuid, (name, _) in profiles.items()}))
        (root / "ssids.json").write_text(json.dumps({uuid: ssid for uuid, (_, ssid) in profiles.items()}))
        (root / "shell.qml").write_text(probe)
        for flag in flags:
            (root / flag).touch()
        environment = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QPA_PLATFORMTHEME": "generic",
                       "XDG_RUNTIME_DIR": directory, "XDG_CONFIG_HOME": directory, "XDG_CACHE_HOME": directory}
        environment.pop("WAYLAND_DISPLAY", None)
        # The fake logs every nmcli run in `argv`: the probe is stopped when none has run for 20 s.
        result = run_in_group(
            [QS, "-p", str(root / "shell.qml"), "--no-color"], env=environment, timeout=20,
            progress=logged_runs(root / "argv"),
        )
        return root, result

    def test_joining_a_new_network_by_keyboard_sends_the_password_only_on_stdin(self):
        with tempfile.TemporaryDirectory() as directory:
            root, result = self.run_form_probe(directory, JOIN_PROBE)
            output = result.stdout + result.stderr
            self.assertEqual(result.returncode, 0, output)
            for error in ("ReferenceError", "TypeError", "Binding loop", "Unable to assign",
                          "Injection of parameters"):
                self.assertNotIn(error, output)
            argv = (root / "argv").read_text()
            for password in ("bad pass1", "good pass1"):
                self.assertNotIn(password, output)
                self.assertNotIn(password, argv)
            self.assertEqual((root / "calls").read_text().splitlines(),
                             ["add", "wrong-password", "delete", "add", "up", "autoconnect",
                              "add", "up", "autoconnect"])

    def test_network_panel_follows_the_focus_and_shows_a_join_error_only_once(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            (base / "i18n").symlink_to(ROOT / "i18n", target_is_directory=True)
            (base / "themes").symlink_to(ROOT / "themes", target_is_directory=True)
            root = base / "shell"
            root.mkdir()
            for name in ("core", "ui", "modules"):
                (root / name).symlink_to(ROOT / "shell" / name, target_is_directory=True)
            panel_url = (root / "modules/network/Panel.qml").as_uri()
            (root / "shell.qml").write_text(PANEL_JOIN_PROBE.replace("PANEL_URL", json.dumps(panel_url)))
            environment = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QPA_PLATFORMTHEME": "generic",
                           "XDG_RUNTIME_DIR": directory, "XDG_CONFIG_HOME": directory, "XDG_CACHE_HOME": directory}
            environment.pop("WAYLAND_DISPLAY", None)
            # The probe bounds itself (it waits while the panel keeps building, 60 s of clock at most):
            # this is only the ceiling above that, with room for the start and the end of the process,
            # for a probe that dies without ending.
            result = run_in_group(
                [QS, "-p", str(root / "shell.qml"), "--no-color"], env=environment, timeout=100,
            )
            output = result.stdout + result.stderr
            self.assertEqual(result.returncode, 0, output)
            for error in ("ReferenceError", "TypeError", "Binding loop", "Unable to assign"):
                self.assertNotIn(error, output)

    def test_a_profile_added_past_the_deadline_or_by_a_destroyed_service_is_deleted(self):
        # The fake creates the profile and then never answers: no UUID ever reaches the service.
        for name, probe in [("deadline", JOIN_DEADLINE_PROBE), ("destroyed", JOIN_DESTROY_PROBE)]:
            with self.subTest(name), tempfile.TemporaryDirectory() as directory:
                base = Path(directory)
                (base / "i18n").symlink_to(ROOT / "i18n", target_is_directory=True)
                (base / "themes").symlink_to(ROOT / "themes", target_is_directory=True)
                root = base / "shell"
                root.mkdir()
                (root / "core").symlink_to(ROOT / "shell/core", target_is_directory=True)
                executable = root / "nmcli"
                executable.write_text("#!/usr/bin/python3\n" + JOIN_PROCESS)
                executable.chmod(0o700)
                (root / "hang-add").touch()
                source = (ROOT / "shell/core/NetworkService.qml").read_text()
                source = source.replace('"/usr/bin/nmcli"', json.dumps(str(executable)))
                # Only the add call gets a short deadline; the others keep the real one.
                self.assertIn("slow ? 35000 : 15000", source)
                source = source.replace("slow ? 35000 : 15000", 'kind === "joinAdd" ? 3000 : 15000')
                (root / "NetworkModel.js").write_text((ROOT / "shell/core/NetworkModel.js").read_text())
                (root / "TestNetwork.qml").write_text("import qs.core\n" + source)
                (root / "shell.qml").write_text(probe)
                environment = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QPA_PLATFORMTHEME": "generic",
                               "XDG_RUNTIME_DIR": directory, "XDG_CONFIG_HOME": directory,
                               "XDG_CACHE_HOME": directory}
                environment.pop("WAYLAND_DISPLAY", None)
                # Every nmcli run is logged in `argv`: the probe is stopped when none has run for 20 s.
                result = run_in_group(
                    [QS, "-p", str(root / "shell.qml"), "--no-color"], env=environment, timeout=20,
                    progress=logged_runs(root / "argv"),
                )
                output = result.stdout + result.stderr
                self.assertEqual(result.returncode, 0, output)
                for error in ("ReferenceError", "TypeError", "Binding loop", "Unable to assign"):
                    self.assertNotIn(error, output)
                # A detached delete may outlive the shell by a moment.
                deadline = time.monotonic() + 5
                while len((root / "calls").read_text().splitlines()) < 2 and time.monotonic() < deadline:
                    time.sleep(0.05)
                self.assertEqual((root / "calls").read_text().splitlines(), ["add", "delete"])
                self.assertEqual(json.loads((root / "profiles.json").read_text()), {})

    def test_ipv4_saved_updates_form_immediately_and_errors_recover(self):
        fail_uuid = "11111111-2222-3333-4444-555555555555"
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name in ("core", "ui", "modules"):
                (root / name).symlink_to(ROOT / "shell" / name, target_is_directory=True)
            source = (ROOT / "shell/core/NetworkService.qml").read_text()
            model = (ROOT / "shell/core/NetworkModel.js").read_text()
            nmcli = root / "nmcli"
            nmcli.write_text("#!/usr/bin/python3\n" + IPV4_EDGE_PROCESS)
            nmcli.chmod(0o700)
            source = source.replace('"/usr/bin/nmcli"', json.dumps(str(nmcli)))
            (root / "NetworkModel.js").write_text(model)
            (root / "TestNetwork.qml").write_text("import qs.core\n" + source)
            (root / "shell.qml").write_text(
                IPV4_EDGE_PROBE.replace("CLIENT_UUID", json.dumps(UUID))
                .replace("FAIL_UUID", json.dumps(fail_uuid))
            )
            environment = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QPA_PLATFORMTHEME": "generic",
                           "XDG_RUNTIME_DIR": directory, "XDG_CONFIG_HOME": directory, "XDG_CACHE_HOME": directory}
            environment.pop("WAYLAND_DISPLAY", None)
            # Every nmcli run is logged in `argv`: the probe ends when none has run for 20 s.
            result = run_in_group(
                [QS, "-p", str(root / "shell.qml"), "--no-color"], env=environment,
                timeout=20, progress=logged_runs(root / "argv"),
            )
            output = result.stdout + result.stderr
            self.assertEqual(result.returncode, 0, output)
            for error in ("ReferenceError", "TypeError", "Binding loop", "Unable to assign"):
                self.assertNotIn(error, output)
            self.assertEqual((root / "calls").read_text().splitlines(), [
                "status",
                "read-transient-fail", "read-ok",
                "read-fail", "read-fail",
                "modify-manual", "status",
                "read-after-save",
                "client-up", "status",
                "modify-dns", "reapply-fail", "ipv4-up-fail", "status",
            ])

    def test_measurements_live_ping_respects_monitoring_pause_and_link_reset(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name in ("core", "ui", "modules"):
                (root / name).symlink_to(ROOT / "shell" / name, target_is_directory=True)
            source = (ROOT / "shell/core/NetworkMeasurements.qml").read_text()
            model = (ROOT / "shell/core/NetworkModel.js").read_text()
            ping = root / "ping"
            ping.write_text("#!/usr/bin/python3\n" + PING_PROCESS)
            ping.chmod(0o700)
            model = model.replace('"/usr/bin/ping"', json.dumps(str(ping)))
            (root / "NetworkModel.js").write_text(model)
            (root / "TestMeasurements.qml").write_text(source)
            (root / "shell.qml").write_text(MEASUREMENTS_PROBE)
            environment = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QPA_PLATFORMTHEME": "generic",
                           "XDG_RUNTIME_DIR": directory, "XDG_CONFIG_HOME": directory, "XDG_CACHE_HOME": directory}
            environment.pop("WAYLAND_DISPLAY", None)
            result = run_in_group(
                [QS, "-p", str(root / "shell.qml"), "--no-color"], env=environment,
                timeout=10,
            )
            output = result.stdout + result.stderr
            self.assertEqual(result.returncode, 0, output)
            for error in ("ReferenceError", "TypeError", "Binding loop", "Unable to assign"):
                self.assertNotIn(error, output)
            self.assertFalse((root / "overlap").exists(), "overlapping measurement processes detected")
            calls = (root / "calls").read_text().splitlines()
            self.assertFalse(any("192.0.2.99" in line for line in calls), calls)
            self.assertFalse(any("10.0.0.2" in line for line in calls), calls)
            self.assertNotIn("1:1.1.1.1", calls)
            self.assertGreaterEqual(calls.count("1:192.168.1.1"), 3)
            self.assertGreaterEqual(calls.count("1:10.0.0.1"), 1)

    def test_measurements_live_ping_crash_keeps_previous_window(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name in ("core", "ui", "modules"):
                (root / name).symlink_to(ROOT / "shell" / name, target_is_directory=True)
            source = (ROOT / "shell/core/NetworkMeasurements.qml").read_text()
            model = (ROOT / "shell/core/NetworkModel.js").read_text()
            ping = root / "ping"
            ping.write_text("#!/usr/bin/python3\n" + CRASH_PING_PROCESS)
            ping.chmod(0o700)
            model = model.replace('"/usr/bin/ping"', json.dumps(str(ping)))
            (root / "NetworkModel.js").write_text(model)
            (root / "TestMeasurements.qml").write_text(source)
            (root / "shell.qml").write_text(CRASH_PROBE)
            environment = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QPA_PLATFORMTHEME": "generic",
                           "XDG_RUNTIME_DIR": directory, "XDG_CONFIG_HOME": directory, "XDG_CACHE_HOME": directory}
            environment.pop("WAYLAND_DISPLAY", None)
            result = run_in_group(
                [QS, "-p", str(root / "shell.qml"), "--no-color"], env=environment,
                timeout=10,
            )
            output = result.stdout + result.stderr
            self.assertEqual(result.returncode, 0, output)
            for error in ("ReferenceError", "TypeError", "Binding loop", "Unable to assign"):
                self.assertNotIn(error, output)

    def test_network_stats_metrics_update_from_live_measurements(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name in ("core", "ui", "modules"):
                (root / name).symlink_to(ROOT / "shell" / name, target_is_directory=True)
            net_dev = root / "net_dev"
            net_dev.write_text("  wlan0: 664024071 10 0 0 0 0 0 0 3634357 12 0 0 0 0 0 0\n")
            ping = root / "ping"
            ping.write_text("#!/usr/bin/python3\n" + STATS_PING_PROCESS)
            ping.chmod(0o700)
            model = (ROOT / "shell/core/NetworkModel.js").read_text()
            model = model.replace('"/usr/bin/ping"', json.dumps(str(ping)))
            (root / "NetworkModel.js").write_text(model)
            measurements = (ROOT / "shell/core/NetworkMeasurements.qml").read_text()
            measurements = (
                measurements.replace('"/proc/net/dev"', json.dumps(str(net_dev)))
                .replace("property int liveInterval: 2000", "property int liveInterval: 80")
                .replace("interval: 1000", "interval: 80")
            )
            (root / "TestMeasurements.qml").write_text(measurements)
            stats = (ROOT / "shell/modules/network/NetworkStats.qml").read_text()
            (root / "TestStats.qml").write_text(stats.replace("NetworkMeasurements", "TestMeasurements"))
            (root / "shell.qml").write_text(STATS_PROBE)
            environment = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QPA_PLATFORMTHEME": "generic",
                           "XDG_RUNTIME_DIR": directory, "XDG_CONFIG_HOME": directory, "XDG_CACHE_HOME": directory}
            environment.pop("WAYLAND_DISPLAY", None)
            result = run_in_group(
                [QS, "-p", str(root / "shell.qml"), "--no-color"], env=environment,
                timeout=10,
            )
            output = result.stdout + result.stderr
            self.assertEqual(result.returncode, 0, output)
            for error in ("ReferenceError", "TypeError", "Binding loop", "Unable to assign"):
                self.assertNotIn(error, output)

    def test_network_stats_show_full_ipv6_values_without_an_ipv6_ping(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name in ("core", "ui", "modules"):
                (root / name).symlink_to(ROOT / "shell" / name, target_is_directory=True)
            ping = root / "ping"
            ping.write_text("#!/usr/bin/python3\nfrom pathlib import Path\nimport sys\n"
                            "(Path(sys.argv[0]).parent / 'pinged').touch()\n")
            ping.chmod(0o700)
            model = (ROOT / "shell/core/NetworkModel.js").read_text()
            (root / "NetworkModel.js").write_text(model.replace('"/usr/bin/ping"', json.dumps(str(ping))))
            (root / "TestMeasurements.qml").write_text((ROOT / "shell/core/NetworkMeasurements.qml").read_text())
            stats = (ROOT / "shell/modules/network/NetworkStats.qml").read_text()
            (root / "TestStats.qml").write_text(stats.replace("NetworkMeasurements", "TestMeasurements"))
            (root / "shell.qml").write_text(IPV6_STATS_PROBE)
            environment = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QPA_PLATFORMTHEME": "generic",
                           "XDG_RUNTIME_DIR": directory, "XDG_CONFIG_HOME": directory, "XDG_CACHE_HOME": directory}
            environment.pop("WAYLAND_DISPLAY", None)
            result = run_in_group(
                [QS, "-p", str(root / "shell.qml"), "--no-color"], env=environment,
                timeout=10,
            )
            output = result.stdout + result.stderr
            self.assertEqual(result.returncode, 0, output)
            for error in ("ReferenceError", "TypeError", "Binding loop", "Unable to assign"):
                self.assertNotIn(error, output)
            self.assertFalse((root / "pinged").exists(), "ping ran without an IPv4 gateway")

    def test_panel_header_icon_follows_network_service_icon(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            (base / "i18n").symlink_to(ROOT / "i18n", target_is_directory=True)
            (base / "themes").symlink_to(ROOT / "themes", target_is_directory=True)
            root = base / "shell"
            root.mkdir()
            for name in ("core", "ui", "modules"):
                (root / name).symlink_to(ROOT / "shell" / name, target_is_directory=True)
            panel_url = (root / "modules/network/Panel.qml").as_uri()
            (root / "shell.qml").write_text(HEADER_ICON_PROBE.replace("PANEL_URL", json.dumps(panel_url)))
            environment = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QPA_PLATFORMTHEME": "generic",
                           "XDG_RUNTIME_DIR": directory, "XDG_CONFIG_HOME": directory, "XDG_CACHE_HOME": directory}
            environment.pop("WAYLAND_DISPLAY", None)
            result = run_in_group(
                [QS, "-p", str(root / "shell.qml"), "--no-color"], env=environment,
                timeout=10,
            )
            output = result.stdout + result.stderr
            self.assertEqual(result.returncode, 0, output)
            for error in ("ReferenceError", "TypeError", "Binding loop", "Unable to assign"):
                self.assertNotIn(error, output)

    def test_panel_opens_qr_when_hotspot_becomes_shareable(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            (base / "i18n").symlink_to(ROOT / "i18n", target_is_directory=True)
            (base / "themes").symlink_to(ROOT / "themes", target_is_directory=True)
            root = base / "shell"
            root.mkdir()
            for name in ("core", "ui", "modules"):
                (root / name).symlink_to(ROOT / "shell" / name, target_is_directory=True)
            panel_url = (root / "modules/network/Panel.qml").as_uri()
            (root / "shell.qml").write_text(QR_AUTO_PROBE.replace("PANEL_URL", json.dumps(panel_url)))
            environment = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QPA_PLATFORMTHEME": "generic",
                           "XDG_RUNTIME_DIR": directory, "XDG_CONFIG_HOME": directory, "XDG_CACHE_HOME": directory}
            environment.pop("WAYLAND_DISPLAY", None)
            result = run_in_group(
                [QS, "-p", str(root / "shell.qml"), "--no-color"], env=environment,
                timeout=10,
            )
            output = result.stdout + result.stderr
            self.assertEqual(result.returncode, 0, output)
            self.assertNotIn("S3cretPass", output)
            for error in ("ReferenceError", "TypeError", "Binding loop", "Unable to assign"):
                self.assertNotIn(error, output)

    def test_panel_qr_is_black_on_white_with_quiet_zone(self):
        source = (ROOT / "shell/modules/network/Panel.qml").read_text()
        self.assertIn("color: Theme.white", source)
        self.assertIn("quietZone", source)
        self.assertNotIn("qrOpen: true", source)


NETWORK_PROCESS = r"""
from pathlib import Path
import sys

root = Path(sys.argv[0]).parent
name = Path(sys.argv[0]).name
args = sys.argv[1:]
path = "/org/freedesktop/NetworkManager/ActiveConnection/3"
hotspot_id = "bbbbbbbb-1111-2222-3333-444444444444"
client_id = "aabbccdd-1111-2222-3333-444444444444"
active = root / "active"
client = root / "client"
sample = "sample input"
assert not any(sample in argument or argument.startswith("WIFI:") for argument in args)
# The test's progress: no secret reaches here (checked above), and it stays apart from `calls`.
with (root / "argv").open("a") as log:
    print(name, *args, file=log)

def called(action):
    with (root / "calls").open("a") as log:
        print(action, file=log)

if name == "qrencode":
    assert args == ["-t", "SVG", "-o", "-"]
    assert sys.stdin.read() == "WIFI:T:WPA;S:Example AP;P:" + sample + ";;"
    marker = root / "qr-attempt"
    if not marker.exists():
        marker.touch()
        called("qr-failure")
        sys.exit(1)
    called("qr")
    print('<svg xmlns="http://www.w3.org/2000/svg" width="2" height="2"></svg>')
elif name == "wl-copy":
    assert args == ["--sensitive"] and sys.stdin.read() == sample
    called("copy")
else:
    args = args[7:]
    if args == ["--fields", "STATE", "general", "status"]:
        print("connected")
    elif args == ["radio", "wifi"]:
        print("enabled")
    elif args[-2:] == ["device", "status"]:
        connection = "swayshell-hotspot" if active.exists() else "client" if client.exists() else "--"
        print("wlan0:wifi:" + ("disconnected:" if connection == "--" else "connected:") + connection)
    elif args == ["--fields", "GENERAL.DEVICE,IP4,IP6", "device", "show"]:
        print("GENERAL.DEVICE:wlan0\nIP4.ADDRESS[1]:192.168.1.20/24\nIP4.GATEWAY:192.168.1.1"
              "\nIP4.DNS[1]:192.168.1.1\nIP6.ADDRESS[1]:fe80::20/64\nIP6.GATEWAY:fe80::1"
              "\nIP6.DNS[1]:2001:db8::53")
    elif args == ["--fields", "NAME,UUID,TYPE", "connection", "show"]:
        print(f"client:{client_id}:802-11-wireless")
    elif args[:2] == ["--fields", "connection.uuid,802-11-wireless.ssid"]:
        assert args[2:] == ["connection", "show", "uuid", client_id]
        print(f"connection.uuid:{client_id}\n802-11-wireless.ssid:client")
    elif args[:2] == ["--fields", "ipv4.method,ipv4.addresses,ipv4.gateway,ipv4.dns,ipv4.ignore-auto-dns"]:
        assert args[2:] == ["connection", "show", "uuid", client_id]
        print("ipv4.method:auto\nipv4.addresses:\nipv4.gateway:\nipv4.dns:\nipv4.ignore-auto-dns:no")
        called("read")
    elif args[-3:] == ["connection", "show", "--active"]:
        if args[1] == "UUID,DEVICE,ACTIVE-PATH":
            if client.exists():
                print(f"{client_id}:wlan0:{path}")
        elif args[1] == "UUID":
            if client.exists():
                print(client_id)
            if active.exists():
                print(hotspot_id)
        elif client.exists():
            print(f"client:{client_id}:802-11-wireless:activated:{path}")
        elif active.exists():
            print(f"swayshell-hotspot:{hotspot_id}:802-11-wireless:activated:{path}")
    elif args[:2] == ["connection", "modify"]:
        assert args == ["connection", "modify", "uuid", client_id,
                        "ipv4.dns", "8.8.8.8,8.8.4.4", "ipv4.ignore-auto-dns", "yes"]
        called("modify")
    elif args == ["device", "reapply", "wlan0"]:
        assert client.exists()
        called("reapply")
    elif args[:2] == ["connection", "add"]:
        assert args[2:4] == ["save", "no"] and "Example AP" in args and args[-1] == "2"
        called("add")
        print(f"Connection 'swayshell-hotspot' ({hotspot_id}) successfully added.")
    elif args == ["connection", "up", "uuid", client_id]:
        client.touch()
        called("client-up")
    elif args[:2] == ["connection", "up"]:
        assert args == ["connection", "up", "uuid", hotspot_id, "passwd-file", "/dev/stdin"]
        with Path(args[-1]).open() as stream:
            assert stream.read() == r"802-11-wireless-security.psk:sample\040input" + "\n"
        client.unlink()
        active.touch()
        called("activate")
        print(f"Connection successfully activated (D-Bus active path: {path})")
    elif args[:2] == ["connection", "delete"]:
        assert args == ["connection", "delete", "uuid", hotspot_id]
        active.unlink()
        called("delete")
    else:
        assert args[2:5] == ["device", "wifi", "list"]
"""

NETWORK_PROBE = """
import QtQuick
import QtTest
import Quickshell
import qs.ui

ShellRoot {
    TestNetwork { id: network; moduleEnabled: true }
    FloatingWindow {
        implicitWidth: 260
        implicitHeight: 40
        TestEvent { id: events }
        ThemedField {
            id: field
            text: "sample input"
            password: true
            anchors.fill: parent
        }
    }
    Timer {
        running: true
        repeat: true
        interval: 40
        property int step: 0
        property int waitTicks: 0
        property int totalTicks: 0
        property string lastTask: ""

        onTriggered: {
            // It waits for a service that is stuck, not for a slow one: each nmcli run it starts (all
            // take longer on a loaded machine) begins the wait again. The total is a bound for a probe
            // that keeps moving, under the ceiling of the process that runs it.
            if (network.task !== lastTask) {
                lastTask = network.task;
                waitTicks = 0;
            }
            if (++waitTicks > 250 || ++totalTicks > 1500) {
                console.error("Network test timed out at step", step, network.task, network.errorKey);
                Qt.exit(1);
                return;
            }
            if (network.busy || !network.available) return;
            switch (step) {
            case 0:
                network.readIpv4(CLIENT_UUID);
                break;
            case 1:
                if (network.ipv4Profiles[CLIENT_UUID]?.method !== "auto"
                        || network.ipv4Profiles[CLIENT_UUID]?.dnsMode !== "dhcp") {
                    Qt.exit(1);
                    return;
                }
                if (field.children[0].echoMode !== TextInput.Password) {
                    Qt.exit(1);
                    return;
                }
                field.children[1].clicked();
                const input = field.children[0];
                input.forceActiveFocus();
                input.selectAll();
                events.keyClick(Qt.Key_X, Qt.ControlModifier, 0);
                if (input.echoMode !== TextInput.Normal || input.text !== field.text || input.selectByMouse) {
                    Qt.exit(1);
                    return;
                }
                field.text = "";
                if (field.children[0].echoMode !== TextInput.Password || network.applyIpv4(CLIENT_UUID, {}) ||
                    !network.applyIpv4(CLIENT_UUID, {dnsEdited: true, dnsMode: "public_8"})) {
                    Qt.exit(1);
                    return;
                }
                break;
            case 2:
                network.connectProfile(CLIENT_UUID);
                break;
            case 3:
                if (!network.wifiProfileActive(CLIENT_UUID) ||
                    !network.applyIpv4(CLIENT_UUID, {dnsEdited: true, dnsMode: "public_8"})) {
                    Qt.exit(1);
                    return;
                }
                break;
            case 4:
                if (!network.startHotspot("Example AP", "sample input")) {
                    Qt.exit(1);
                    return;
                }
                break;
            case 5:
                if (!network.hotspotShareable) return;
                network.showQr();
                break;
            case 6:
                if (!network.qrMissing) return;
                network.showQr();
                break;
            case 7:
                if (network.qrMissing || !network.qrSvg.startsWith("<svg")) return;
                network.copyPassword();
                break;
            case 8:
                if (network.copyStatusKey !== "network.hotspot_copied") return;
                network.stopHotspot();
                break;
            case 9:
                if (network.hotspotActive || network.hotspotShareable || network.qrSvg || network.copyStatusKey) {
                    Qt.exit(1);
                    return;
                }
                Qt.quit();
                break;
            }
            step++;
            waitTicks = 0;
        }
    }
}
"""

JOIN_PROCESS = r"""
from pathlib import Path
import json
import os
import sys
import time

root = Path(sys.argv[0]).parent
store = root / "profiles.json"
profiles = json.loads(store.read_text()) if store.exists() else {}
with (root / "argv").open("a") as log:
    print(json.dumps(sys.argv[1:]), file=log)
args = sys.argv[1:]
# The shared process prefixes its global options; a detached cleanup runs the bare command.
if args[:1] == ["--terse"]:
    # The plain C locale would mangle network names that are not ASCII.
    assert os.environ.get("LC_ALL") == "C.UTF-8", os.environ.get("LC_ALL")
    args = args[7:]
if (root / "slow").exists():
    time.sleep(0.15)

def vanish(action):
    if (root / f"vanish-after-{action}").exists():
        os.unlink(sys.argv[0])

def called(action):
    with (root / "calls").open("a") as log:
        print(action, file=log)
    vanish(action)

names = root / "ssids.json"
ssids = json.loads(names.read_text()) if names.exists() else {}

def replace(path, data):
    # A detached delete runs next to the service's reads: never expose a half-written file.
    temporary = path.with_name(f"{path.name}.{os.getpid()}")
    temporary.write_text(json.dumps(data))
    temporary.replace(path)

def save():
    replace(store, profiles)
    replace(names, ssids)

if args == ["--fields", "STATE", "general", "status"]:
    log = root / "calls"
    if (root / "gone-after-join").exists() and log.exists() and "delete" in log.read_text():
        sys.exit(8)
    print("connected")
elif args == ["radio", "wifi"]:
    print("enabled")
elif args[-2:] == ["device", "status"]:
    print("wlan0:wifi:disconnected:--")
elif args == ["--fields", "NAME,UUID,TYPE", "connection", "show"]:
    for uuid, name in profiles.items():
        print(f"{name}:{uuid}:802-11-wireless")
elif args[:4] == ["--fields", "connection.uuid,802-11-wireless.ssid", "connection", "show"]:
    for uuid in args[5::2]:
        print(f"connection.uuid:{uuid}\n802-11-wireless.ssid:{ssids[uuid]}")
elif args[-3:] == ["connection", "show", "--active"]:
    active = root / "active"
    if (root / "list-active").exists() and active.exists() and args[1] == "NAME,UUID,TYPE,STATE,ACTIVE-PATH":
        uuid = active.read_text()
        print(f"{profiles[uuid]}:{uuid}:802-11-wireless:activated:/org/freedesktop/NetworkManager/ActiveConnection/1")
elif args[2:5] == ["device", "wifi", "list"]:
    print("no:Casa ñ:80:WPA2\nno:Libre:60:--\nno:Empresa:50:WPA2 802.1X\nno:--ask:40:--\nno:Guest:30:WPA2")
    vanish("list")
elif args[:2] == ["connection", "add"]:
    assert args[2:4] == ["save", "no"]
    name = args[args.index("con-name") + 1]
    assert name.startswith("swayshell-join-")
    (root / "ssid").write_text(args[args.index("ssid") + 1])
    attempts = root / "attempts"
    number = int(attempts.read_text()) + 1 if attempts.exists() else 1
    attempts.write_text(str(number))
    uuid = f"{number:08d}-1111-2222-3333-444444444444"
    profiles[uuid] = name
    ssids[uuid] = args[args.index("ssid") + 1]
    save()
    called("add")
    if (root / "hang-add").exists():
        # Created, but the UUID is never reported.
        print("created", flush=True)
        time.sleep(10)
        sys.exit(1)
    print(f"Connection '{name}' ({uuid}) successfully added.")
elif args[:2] == ["--fields", "ipv4.method,ipv4.addresses,ipv4.gateway,ipv4.dns,ipv4.ignore-auto-dns"]:
    assert args[2:5] == ["connection", "show", "uuid"] and args[5] in profiles
    print("ipv4.method:auto\nipv4.addresses:\nipv4.gateway:\nipv4.dns:\nipv4.ignore-auto-dns:no")
elif args[:3] == ["connection", "delete", "id"]:
    found = [uuid for uuid, name in profiles.items() if name == args[3]]
    if not found:
        sys.exit(10)
    for uuid in found:
        del profiles[uuid]
    save()
    called("delete")
elif args[:3] == ["connection", "up", "uuid"]:
    assert args[3] in profiles
    if args[4:]:
        assert args[4:] == ["passwd-file", "/dev/stdin"]
        secret = sys.stdin.read()
        if secret != "802-11-wireless-security.psk:good\\040pass1\n" or (root / "reject-password").exists():
            called("wrong-password")
            sys.exit(4)
    (root / "active").write_text(args[3])
    called("up")
elif args[:3] == ["connection", "modify", "uuid"]:
    ssid = (root / "ssid").read_text()
    assert profiles[args[3]].startswith("swayshell-join-")
    assert args[4:] == ["connection.id", ssid, "connection.autoconnect", "yes"]
    if (root / "fail-autoconnect").exists():
        called("autoconnect-failed")
        sys.exit(1)
    for code in (8, 127):
        if (root / f"autoconnect-exit-{code}").exists():
            called("autoconnect-failed")
            sys.exit(code)
    if (root / "autoconnect-flood").exists():
        called("autoconnect-failed")
        print("x" * 200000, flush=True)
        time.sleep(10)
        sys.exit(1)
    profiles[args[3]] = ssid
    save()
    called("autoconnect")
elif args[:3] == ["connection", "delete", "uuid"]:
    if (root / "fail-delete").exists():
        # With «list-active» the profile that could not be deleted ends up connected after all.
        (root / "active").write_text(args[3])
        called("delete-failed")
        sys.exit(1)
    del profiles[args[3]]
    save()
    called("delete")
else:
    raise AssertionError(args)
"""

JOIN_PROBE = """
import QtQuick
import QtTest
import Quickshell
import qs.core
import qs.ui
import qs.modules.network as Network

ShellRoot {
    id: probe
    TestNetwork { id: service; moduleEnabled: true }
    Window {
        visible: true
        width: 420
        height: 900
        TestEvent { id: events }
        Network.WifiTab { id: tab; width: 420; network: service }
    }
    function findAll(item, name, found) {
        if (item.objectName === name) found.push(item);
        for (const child of item.children || []) findAll(child, name, found);
        return found;
    }
    function one(name) { return findAll(tab, name, [])[0]; }
    function row(ssid) { return findAll(tab, "newNetwork", []).find(item => item.modelData.ssid === ssid); }
    function require(condition, message) {
        if (condition) return;
        console.error("Join probe:", message);
        Qt.exit(1);
        throw new Error(message);
    }
    function press(key) { events.keyClick(key, Qt.NoModifier, 0); }
    function type(text) {
        for (const character of text) events.keyClickChar(character, Qt.NoModifier, 0);
    }
    Timer {
        running: true
        repeat: true
        interval: 40
        property int step: 0
        property int waitTicks: 0
        property int totalTicks: 0
        property string lastTask: ""

        onTriggered: {
            // It waits for a service that is stuck, not for a slow one: every nmcli run it starts
            // (each takes longer on a loaded machine) begins the wait again. The total is a bound
            // for a probe that keeps moving, under the ceiling of the process that runs it.
            if (service.task !== lastTask) {
                lastTask = service.task;
                waitTicks = 0;
            }
            if (++waitTicks > 250 || ++totalTicks > 1500) {
                console.error("Join probe timed out at step", step, service.task, service.errorKey);
                Qt.exit(1);
                return;
            }
            // The IPv4 form of the saved profile reads it from a timer of its own (every 250 ms until it
            // has) and every key event of this probe lets the event loop run: a read that starts halfway
            // makes the service busy, and the Enter that follows only gets the «busy» notice. The keys
            // are sent once that read is done, which stops the timer.
            if (service.busy || service.joining || !service.available
                    || (tab.uuid !== "" && service.needsIpv4(tab.uuid))) return;
            switch (step) {
            case 0: {
                if (!row("Casa ñ")) return;
                require(!row("Guest"), "a network saved under another profile name is not new");
                require(row("Empresa").Accessible.description === I18n.t("network.join_unsupported"),
                        "a screen reader hears why it cannot be chosen");
                require(row("Casa ñ").supported && row("Libre").supported, "open and WPA2 are offered");
                require(!row("Empresa").supported && !row("--ask").supported, "unsupported networks");
                row("Empresa").forceActiveFocus();
                press(Qt.Key_Return);
                require(!one("wifiJoinPassword").visible, "enterprise opens no form");
                row("Casa ñ").forceActiveFocus();
                service.repeating = true;
                for (const key of [Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space]) press(key);
                require(!one("wifiJoinPassword").visible, "a held key opens no form");
                service.repeating = false;
                press(Qt.Key_Return);
                const input = one("wifiJoinPassword").textInput;
                require(input.activeFocus && input.echoMode === TextInput.Password, "focus on the hidden password");
                press(Qt.Key_Return);
                require(!service.joining, "an empty password is not sent");
                type("bad pass1");
                const notice = I18n.t("network.join_busy");
                service.task = "action";
                press(Qt.Key_Return);
                require(!service.joining && one("wifiJoinStatus").text === notice && input.text === "bad pass1",
                        "Enter while the service is busy says so");
                service.task = "";
                break;
            }
            case 1: {
                const input = one("wifiJoinPassword").textInput;
                const notice = I18n.t("network.join_busy");
                // The form drops the notice from a zero-length Timer after busy falls, and only once
                // the service is idle again (a read of the IPv4 form may start first): this tick can
                // come before that. Wait for it; a notice that never goes ends in the probe's timeout.
                if (one("wifiJoinStatus").text !== "") return;
                input.forceActiveFocus();
                service.task = "action";
                // The button that shows the password is the stop between the field and Connect.
                press(Qt.Key_Tab);
                require(tab.Window.activeFocusItem.label === I18n.t("network.password_show"),
                        "Tab reaches the show password button");
                press(Qt.Key_Tab);
                require(one("wifiJoinConnect").activeFocus && one("wifiJoinConnect").opacity < 1,
                        "the dimmed button takes the focus");
                press(Qt.Key_Space);
                require(!service.joining && one("wifiJoinStatus").text === notice, "and it says so too");
                service.task = "";
                // The service is free again but the form has not heard yet (its Timer has not run): the
                // notice is still up when this attempt is accepted, so it is sent now by the button's
                // clicked(), not by a key (a key lets the event loop run first). Enter in the field is
                // covered by step 2 (Key_Enter) and by JOIN_BUSY_PROBE (Key_Return).
                require(one("wifiJoinStatus").text === notice, "the notice outlives the busy service for an instant");
                one("wifiJoinConnect").clicked();
                require(service.joiningSsid === "Casa ñ" && input.text === "", "joining, field cleared");
                require(row("Casa ñ").Accessible.description === I18n.t("network.join_connecting"),
                        "a screen reader hears that it is connecting");
                break;
            }
            case 2: {
                const input = one("wifiJoinPassword").textInput;
                require(service.errorKey === "network.join_wrong_password" && tab.showsJoinError, "wrong password");
                require(service.wifiProfiles.length === 1, "no broken profile is left");
                require(input.activeFocus && input.text === "", "the password can be typed again");
                const status = one("wifiJoinStatus");
                // The attempt answered the earlier «busy» notice: its error replaces it, also at the instant
                // the service fell idle (before the form's Timer could have dropped the notice).
                const wrong = I18n.t("network.join_wrong_password");
                require(probe.statusWhenIdle === "" || probe.statusWhenIdle === wrong,
                        "the error, not the old busy notice, when the service falls idle: " + probe.statusWhenIdle);
                require(status.text === wrong && status.Accessible.name === status.text
                        && status.Accessible.role === Accessible.AlertMessage, "the error is announced");
                require(input.Accessible.description === status.text, "the error describes the field");
                type("good pass1");
                press(Qt.Key_Enter);
                require(service.joiningSsid === "Casa ñ", "second attempt");
                break;
            }
            case 3:
                // The IPv4 form reads the saved profile: judge errorKey once that read is done.
                if (row("Casa ñ") || service.needsIpv4(tab.uuid)) return;
                require(service.wifiProfiles.length === 2 && service.errorKey === "", "saved after connecting");
                require(!one("wifiJoinPassword").visible, "the form closes");
                require(row("Libre"), "the other network stays");
                row("Libre").forceActiveFocus();
                press(Qt.Key_Space);
                require(one("wifiJoinConnect").activeFocus && !service.joining, "an open network asks first");
                service.repeating = true;
                for (const key of [Qt.Key_Space, Qt.Key_Return, Qt.Key_Enter]) press(key);
                require(!service.joining, "the held key that opened the form does not connect");
                service.repeating = false;
                press(Qt.Key_Escape);
                require(!one("wifiJoinConnect").visible && row("Libre").activeFocus, "Escape goes back to the row");
                press(Qt.Key_Return);
                press(Qt.Key_Tab);
                require(one("wifiJoinCancel").activeFocus, "Tab reaches Cancel");
                press(Qt.Key_Enter);
                require(!one("wifiJoinCancel").visible && row("Libre").activeFocus && !service.joining, "cancel");
                press(Qt.Key_Return);
                press(Qt.Key_Return);
                require(service.joiningSsid === "Libre", "open network joins");
                break;
            case 4:
                if (row("Libre") || service.needsIpv4(tab.uuid)) return;
                require(service.wifiProfiles.length === 3 && service.errorKey === "", "open network saved");
                const saved = findAll(tab, "savedNetwork", []);
                const other = saved.find(item => item.parent.modelData.uuid !== tab.uuid);
                const chosen = other.parent.modelData.uuid;
                other.forceActiveFocus();
                press(Qt.Key_Enter);
                require(tab.uuid === chosen, "the keypad Enter picks a saved network");
                Qt.quit();
                break;
            }
            step++;
            waitTicks = 0;
        }
    }
    // What the join form says the moment the service falls idle after the attempt failed.
    property string statusWhenIdle: ""
    // Read at the fall itself: the form clears its «busy» notice from a Timer that has not run yet.
    Connections {
        target: service
        function onBusyChanged(): void {
            if (!service.busy && !service.joining && service.errorKey === "network.join_wrong_password"
                    && statusWhenIdle === "")
                statusWhenIdle = one("wifiJoinStatus").text;
        }
    }
}
"""

# Head shared by the probes of the notices an attempt leaves behind; `STEPS` holds their switch.
JOIN_NOTICE_PROBE = JOIN_PROBE.split("    Timer {\n")[0] + """    Timer {
        running: true
        repeat: true
        interval: 40
        property int step: 0
        property int waitTicks: 0
        property int totalTicks: 0
        property string lastTask: ""

        onTriggered: {
            // See JOIN_PROBE: only a service that stops moving ends the wait.
            if (service.task !== lastTask) {
                lastTask = service.task;
                waitTicks = 0;
            }
            if (++waitTicks > 250 || ++totalTicks > 1500) {
                console.error("Join probe timed out at step", step, service.task, service.errorKey);
                Qt.exit(1);
                return;
            }
            // See JOIN_PROBE: the keys wait for the read of the IPv4 form, which would make the service busy.
            if (service.busy || service.joining || !service.available
                    || (tab.uuid !== "" && service.needsIpv4(tab.uuid))) return;
            switch (step) {
STEPS
            }
            step++;
            waitTicks = 0;
        }
    }
}
"""

# Enter arrives while a chain of real, slow reads is running.
JOIN_BUSY_PROBE = JOIN_PROBE.split("    Timer {\n")[0] + """    Timer {
        running: true
        repeat: true
        interval: 40
        property bool sent: false
        property int waitTicks: 0
        property int totalTicks: 0
        property string lastTask: ""
        property int busyTicks: 0
        property int settleTicks: 0

        onTriggered: {
            // See JOIN_PROBE: only a service that stops moving ends the wait.
            if (service.task !== lastTask) {
                lastTask = service.task;
                waitTicks = 0;
            }
            if (++waitTicks > 250 || ++totalTicks > 1500) {
                console.error("Join probe timed out", sent, service.task, service.errorKey);
                Qt.exit(1);
                return;
            }
            const notice = I18n.t("network.join_busy");
            if (!sent) {
                if (service.busy || !service.available || !row("Casa ñ")) return;
                row("Casa ñ").forceActiveFocus();
                press(Qt.Key_Return);
                type("good pass1");
                service.refresh(false);
                press(Qt.Key_Return);
                require(!service.joining && one("wifiJoinStatus").text === notice, "it says the service is busy");
                sent = true;
            } else if (service.busy && one("wifiJoinStatus").text === notice) {
                busyTicks++;
                // Another read began after the notice survived one look: a new window to settle.
                settleTicks = 0;
            } else if (!service.busy && one("wifiJoinStatus").text === notice && ++settleTicks < 2) {
                // The form drops the notice from a zero-length Timer, one turn of the event loop after
                // busy falls (it has to see whether another read starts first). This tick may have
                // landed in that turn: look once more, 40 ms later, instead of judging it half way.
                return;
            } else {
                // One nmcli lasts about five ticks and the whole chain several times that. The
                // IPv4 form may start a read of its own right after it, so busy is not judged here.
                require(busyTicks > 12, "the notice left with the first step: " + busyTicks);
                require(one("wifiJoinStatus").text === "" && !service.joining, "it goes once free");
                Qt.quit();
            }
        }
    }
}
"""

# 72 saved profiles: more than the rows the tab draws. The network in range is the last real one.
JOIN_MANY_PROBE = JOIN_NOTICE_PROBE.replace("STEPS", """
            case 0: {
                if (service.wifiProfiles.length !== 71 || !row("Libre")) return;
                const saved = () => findAll(tab, "savedNetwork", []);
                const home = () => saved().find(item => item.parent.modelData.ssid === "Casa ñ");
                require(saved().length === 64, "rows drawn: " + saved().length);
                require(home(), "a saved network in range has its row");
                require(!row("Casa ñ"), "and is not offered as new");
                require(!service.joinNetwork("Casa ñ", "WPA2", "good pass1") && !service.joining,
                        "no second profile for it");
                saved()[1].forceActiveFocus();
                const chosen = saved()[1].parent.modelData.uuid;
                // Out of range: the rows are chosen again and the focused one keeps the keyboard.
                service.networks = service.networks.filter(ap => ap.ssid !== "Casa ñ");
                require(!home() && saved().length === 64, "rows chosen again");
                require(tab.Window.activeFocusItem?.parent.modelData?.uuid === chosen, "the focus stays on its row");
                Qt.quit();
                break;
            }""")

# Two saved profiles share their name: only the uuid tells their rows apart.
JOIN_SAME_NAME_PROBE = JOIN_NOTICE_PROBE.replace("STEPS", """
            case 0: {
                const saved = () => findAll(tab, "savedNetwork", []);
                if (service.wifiProfiles.length !== 2 || saved().length !== 2) return;
                const second = saved()[1];
                const chosen = second.parent.modelData.uuid;
                require(saved()[0].parent.modelData.name === second.parent.modelData.name, "same name");
                require(saved()[0].parent.modelData.uuid !== chosen, "different uuid");
                second.forceActiveFocus();
                require(second.activeFocus, "the second row has the focus");
                // Same profiles, other data: a Repeater keeps its rows when an equal list is assigned.
                service.profiles = service.profiles.map(profile => Object.assign({}, profile, {changed: true}));
                require(saved()[1] !== second, "the rows were built again");
                require(tab.Window.activeFocusItem?.parent.modelData?.uuid === chosen,
                        "the focus stays on its row");
                Qt.quit();
                break;
            }""")

# The temporary profile cannot be deleted. LEFTOVER_ACTIVE says whether it connected after all.
JOIN_LEFTOVER_STEPS = """
            case 0:
                if (!row("Casa ñ")) return;
                row("Casa ñ").forceActiveFocus();
                press(Qt.Key_Return);
                type("bad pass1");
                press(Qt.Key_Return);
                require(service.joiningSsid === "Casa ñ", "joining");
                break;
            case 1: {
                if (service.profiles.length !== 2) return;
                const status = one("wifiJoinStatus");
                const notice = I18n.t("network.join_cleanup_failed", {name: service.joinLeftover});
                require(notice.includes("nmcli connection delete swayshell-join-"), "the command to delete it");
                require(status.visible && status.text === notice, "the form keeps the notice: " + status.text);
                require(tab.showsJoinError, "shown once");
                const input = one("wifiJoinPassword").textInput;
                if (LEFTOVER_ACTIVE) {
                    require(service.wifiProfiles.length === 2, "a connected profile is listed");
                    require(!one("wifiJoinPassword").visible && !one("wifiJoinConnect").visible,
                            "nothing left to send");
                    require(one("wifiJoinCancel").activeFocus && one("wifiJoinCancel").label === I18n.t("common.close"),
                            "the focus goes to Close");
                    press(Qt.Key_Return);
                    require(!one("wifiJoinCancel").visible, "closed by the user");
                    Qt.quit();
                    return;
                }
                require(service.wifiProfiles.length === 1 && findAll(tab, "savedNetwork", []).length === 1,
                        "a leftover is not a saved network");
                require(row("Casa ñ") && input.visible && input.activeFocus, "it can be tried again");
                type("good pass1");
                press(Qt.Key_Return);
                require(service.joiningSsid === "Casa ñ", "the password is sent again");
                break;
            }
            case 2:
                if (row("Casa ñ")) return;
                require(!one("wifiJoinPassword").visible && !one("wifiJoinCancel").visible, "the form closes");
                Qt.quit();
                break;
"""

# Connected, but the profile could not be saved: it stays temporary.
JOIN_TEMPORARY_STEPS = """
            case 0:
                if (!row("Casa ñ")) return;
                row("Casa ñ").forceActiveFocus();
                press(Qt.Key_Return);
                type("good pass1");
                press(Qt.Key_Return);
                require(service.joiningSsid === "Casa ñ", "joining");
                break;
            case 1: {
                if (!service.wifiProfiles.some(profile => profile.ssid === "Casa ñ")) return;
                const status = one("wifiJoinStatus");
                require(status.visible && status.text === I18n.t("network.join_autoconnect_failed")
                        && status.Accessible.name === status.text, "says the profile is temporary: " + status.text);
                require(tab.showsJoinError, "shown once");
                require(!one("wifiJoinPassword").visible && !one("wifiJoinConnect").visible, "nothing left to send");
                const close = one("wifiJoinCancel");
                require(close.visible && close.activeFocus && close.label === I18n.t("common.close"),
                        "the focus goes to Close");
                service.repeating = true;
                press(Qt.Key_Return);
                require(close.visible, "a held key does not close the notice");
                service.repeating = false;
                press(Qt.Key_Return);
                require(!close.visible, "closed by the user");
                Qt.quit();
                break;
            }
"""

PANEL_JOIN_PROBE = """
pragma ComponentBehavior: Bound
import QtQuick
import Quickshell
import qs.core

ShellRoot {
    id: root
    NetworkService {
        id: network
        moduleEnabled: false
        available: true
        wifiEnabled: true
        devices: [{name: "wlan0", type: "wifi", state: "disconnected", connection: "--"}]
        networks: Array.from({length: 30}, (_, index) =>
            ({active: false, ssid: "Net" + index, signal: 50, security: "", secured: false}))
    }
    readonly property var services: ({network: network})

    function findAll(item, match, found) {
        if (!item) return found;
        if (match(item)) found.push(item);
        for (const child of item.children || []) findAll(child, match, found);
        return found;
    }
    function require(condition, message) {
        if (condition) return;
        console.error("Panel probe:", message);
        Qt.exit(1);
        throw new Error(message);
    }

    Window {
        visible: true
        width: 380
        height: 540
        Loader { id: panelLoader; width: 380; height: 540 }
    }
    Component.onCompleted: panelLoader.setSource(PANEL_URL, {settings: {}, screen: null, services: root.services})

    Timer {
        running: true
        repeat: true
        interval: 40
        property int waitTicks: 0
        property double started: Date.now()
        property int loaded: -1

        onTriggered: {
            const panel = panelLoader.item;
            const rows = root.findAll(panel, item => item.objectName === "newNetwork", []);
            const body = root.findAll(panel, item => item.flickableDirection !== undefined, [])[0];
            // The panel takes longer to load on a loaded machine: it is waited for while it keeps
            // building (a new row is progress) and only a load that stops, or the total (60 s by the
            // clock, not by ticks, which a loaded machine stretches), is an error.
            if (rows.length !== loaded) {
                loaded = rows.length;
                waitTicks = 0;
            }
            if (rows.length !== 30 || !body || !(body.height > 0)) {
                if (++waitTicks > 250 || Date.now() - started > 60000)
                    root.require(false, "the panel did not load: " + rows.length + " rows");
                return;
            }
            running = false;
            root.require(body.contentY === 0, "rows below the fold");
            const inside = item => {
                const top = item.mapToItem(body, 0, 0).y;
                return top > -1 && top + item.height < body.height + 1;
            };
            const last = rows[29];
            last.forceActiveFocus(Qt.TabFocusReason);
            root.require(body.contentY > 0 && inside(last), "the body follows the focus down");

            network.errorKey = "network.join_failed";
            const shown = () => root.findAll(panel, item => item.textFormat !== undefined && item.visible
                && item.text === network.error, []);
            root.require(shown().length === 1, "the panel shows the error of the service");
            rows[0].choose();
            const connect = root.findAll(panel, item => item.objectName === "wifiJoinConnect", [])[0];
            root.require(connect.activeFocus && inside(connect), "the body follows the focus to the form");
            network.joinFinished("Net0", false, "network.join_failed");
            root.require(shown().length === 1 && shown()[0].objectName === "wifiJoinStatus",
                         "a join error is shown once, in the form");
            const cancel = root.findAll(panel, item => item.objectName === "wifiJoinCancel", [])[0];
            cancel.clicked();
            root.require(shown().length === 1 && shown()[0].objectName !== "wifiJoinStatus",
                         "and by the panel once the form is closed");
            Qt.quit();
        }
    }
}
"""

JOIN_DEADLINE_PROBE = """
import QtQuick
import Quickshell

ShellRoot {
    id: probe
    property bool started: false
    TestNetwork {
        id: service
        moduleEnabled: true
        onJoinFinished: (ssid, ok, key) => {
            if (ssid === "Libre" && !ok && key === "network.join_save_timeout") Qt.quit();
            else { console.error("Join probe:", ssid, ok, key); Qt.exit(1); }
        }
    }
    Timer {
        running: true
        repeat: true
        interval: 40
        property int waitTicks: 0
        property int totalTicks: 0
        property string lastTask: ""

        onTriggered: {
            // The service's own deadline (3 s here) ends the attempt, and every step of it takes longer
            // on a loaded machine: the wait begins again with each task, and only one that is stuck, or
            // the total, ends the probe.
            if (service.task !== lastTask) {
                lastTask = service.task;
                waitTicks = 0;
            }
            if (++waitTicks > 250 || ++totalTicks > 1500) {
                console.error("Join probe timed out", probe.started, service.task, service.errorKey);
                Qt.exit(1);
                return;
            }
            if (!probe.started && service.available && !service.busy)
                probe.started = service.joinNetwork("Libre", "", "");
        }
    }
}
"""

JOIN_DESTROY_PROBE = """
import QtQuick
import Quickshell

ShellRoot {
    id: probe
    property bool started: false
    Loader {
        id: loader
        sourceComponent: Component { TestNetwork { moduleEnabled: true } }
    }
    Timer {
        running: true
        repeat: true
        interval: 40
        property int waitTicks: 0
        property int totalTicks: 0
        property string lastTask: ""

        onTriggered: {
            const service = loader.item;
            if (!service) return;
            // See JOIN_DEADLINE_PROBE: only a service that is stuck, or the total, ends the probe.
            if (service.task !== lastTask) {
                lastTask = service.task;
                waitTicks = 0;
            }
            if (++waitTicks > 250 || ++totalTicks > 1500) {
                console.error("Join probe timed out", probe.started, service.task, service.errorKey);
                Qt.exit(1);
                return;
            }
            if (!probe.started && service.available && !service.busy)
                probe.started = service.joinNetwork("Libre", "", "");
            else if (probe.started && service.output.includes("created")) {
                loader.active = false;
                quit.start();
            }
        }
    }
    Timer { id: quit; interval: 500; onTriggered: Qt.quit() }
}
"""

# No nmcli at all: Quickshell reports only that the process stopped running, never that it exited.
JOIN_NO_NMCLI_PROBE = """
import QtQuick
import Quickshell

ShellRoot {
    TestNetwork { id: service; moduleEnabled: true }
    Timer {
        running: true
        repeat: true
        interval: 40
        property int busyTicks: 0

        onTriggered: {
            if (service.busy) {
                // A service that stays busy is the problem to report, well before its own deadline
                // (15 s) would hide it as a timeout. It is not a fixed time from the start: a loaded
                // machine delays the first tick, not the count of ticks the service stays busy.
                if (++busyTicks > 125) { console.error("Join probe timed out", service.task); Qt.exit(1); }
                return;
            }
            if (!service.available && service.statusKey === "network.unavailable"
                    && service.errorKey === "network.nmcli_unavailable") Qt.quit();
            else { console.error("Join probe:", service.statusKey, service.errorKey); Qt.exit(1); }
        }
    }
}
"""

# EXPECTED is [joined, message key, NetworkManager still available].
JOIN_END_PROBE = """
import QtQuick
import Quickshell

ShellRoot {
    id: probe
    property bool started: false
    property var ended: null
    TestNetwork {
        id: service
        moduleEnabled: true
        onJoinFinished: (ssid, ok, key) => probe.ended = [ok, key]
    }
    function require(condition, message) {
        if (condition) return;
        console.error("Join probe:", message, JSON.stringify(probe.ended), service.task, service.errorKey);
        Qt.exit(1);
        throw new Error(message);
    }
    Timer {
        running: true
        repeat: true
        interval: 40
        property int waitTicks: 0
        property int totalTicks: 0
        property string lastTask: ""

        onTriggered: {
            // See JOIN_PROBE: the wait begins again with each task of the service (each takes longer on
            // a loaded machine); only one that is stuck, or the total, ends the probe.
            if (service.task !== lastTask) {
                lastTask = service.task;
                waitTicks = 0;
            }
            if (++waitTicks > 250 || ++totalTicks > 1500)
                require(false, "timed out");
            if (service.busy) return;
            if (!probe.started) {
                if (service.available) probe.started = service.joinNetwork("Casa ñ", "WPA2", "good pass1");
                return;
            }
            const [joined, key, available] = EXPECTED;
            require(probe.ended && probe.ended[0] === joined && probe.ended[1] === key, "how it ended");
            require(!service.joining && service.errorKey === key && service.joinFailureKey === key,
                    "what the panels show: " + service.joinFailureKey);
            require(service.available === available, "availability: " + service.available);
            service.refresh(false);
            require(service.joinFailureKey === "", "the next read forgets the failed join");
            Qt.quit();
        }
    }
}
"""

IPV4_EDGE_PROCESS = r"""
from pathlib import Path
import sys

root = Path(sys.argv[0]).parent
# The test's progress: every run is logged, apart from `calls`.
with (root / "argv").open("a") as log:
    print(*sys.argv[1:], file=log)
args = sys.argv[1:][7:]
path = "/org/freedesktop/NetworkManager/ActiveConnection/3"
client_id = "aabbccdd-1111-2222-3333-444444444444"
fail_id = "11111111-2222-3333-4444-555555555555"
active = root / "active"
saved_manual = root / "saved-manual"

def called(action):
    with (root / "calls").open("a") as log:
        print(action, file=log)

if args == ["--fields", "STATE", "general", "status"]:
    called("status")
    print("connected")
elif args == ["radio", "wifi"]:
    print("enabled")
elif args[-2:] == ["device", "status"]:
    print("wlan0:wifi:" + ("connected:client" if active.exists() else "disconnected:--"))
elif args == ["--fields", "GENERAL.DEVICE,IP4,IP6", "device", "show"]:
    print("GENERAL.DEVICE:wlan0\nIP4.ADDRESS[1]:192.168.1.20/24\nIP4.GATEWAY:192.168.1.1")
elif args == ["--fields", "NAME,UUID,TYPE", "connection", "show"]:
    print(f"client:{client_id}:802-11-wireless")
    print(f"broken:{fail_id}:802-11-wireless")
elif args[:2] == ["--fields", "connection.uuid,802-11-wireless.ssid"]:
    assert args[2:] == ["connection", "show", "uuid", client_id, "uuid", fail_id]
    print(f"connection.uuid:{client_id}\n802-11-wireless.ssid:client\n"
          f"connection.uuid:{fail_id}\n802-11-wireless.ssid:broken")
elif args[:2] == ["--fields", "ipv4.method,ipv4.addresses,ipv4.gateway,ipv4.dns,ipv4.ignore-auto-dns"]:
    uuid = args[-1]
    if uuid == fail_id:
        called("read-fail")
        sys.exit(10)
    assert uuid == client_id
    if saved_manual.exists():
        called("read-after-save")
        print("ipv4.method:manual\nipv4.addresses:192.168.1.20/24\nipv4.gateway:192.168.1.1"
              "\nipv4.dns:9.9.9.9\nipv4.ignore-auto-dns:yes")
    elif not (root / "read-once").exists():
        (root / "read-once").touch()
        called("read-transient-fail")
        sys.exit(10)
    else:
        called("read-ok")
        print("ipv4.method:auto\nipv4.addresses:\nipv4.gateway:\nipv4.dns:\nipv4.ignore-auto-dns:no")
elif args[-3:] == ["connection", "show", "--active"]:
    if args[1] == "UUID,DEVICE,ACTIVE-PATH":
        if active.exists():
            print(f"{client_id}:wlan0:{path}")
    elif active.exists():
        print(f"client:{client_id}:802-11-wireless:activated:{path}")
elif args == ["connection", "modify", "uuid", client_id,
              "ipv4.method", "manual", "ipv4.addresses", "192.168.1.20/24",
              "ipv4.gateway", "192.168.1.1", "ipv4.dns", "9.9.9.9", "ipv4.ignore-auto-dns", "yes"]:
    saved_manual.touch()
    called("modify-manual")
elif args == ["connection", "modify", "uuid", client_id,
              "ipv4.dns", "1.1.1.1,1.0.0.1", "ipv4.ignore-auto-dns", "yes"]:
    called("modify-dns")
elif args == ["connection", "up", "uuid", client_id]:
    active.touch()
    called("client-up")
elif args == ["device", "reapply", "wlan0"]:
    called("reapply-fail")
    sys.exit(1)
elif args == ["connection", "up", "uuid", client_id, "ifname", "wlan0"]:
    called("ipv4-up-fail")
    sys.exit(1)
else:
    assert args[2:5] == ["device", "wifi", "list"], args
"""

IPV4_EDGE_PROBE = """
import QtQuick
import Quickshell
import qs.ui

ShellRoot {
    TestNetwork {
        id: service
        moduleEnabled: true
        property int profileChanges: 0
        onIpv4ProfilesChanged: profileChanges++
    }
    FloatingWindow {
        implicitWidth: 260
        implicitHeight: 200
        Ipv4Form {
            id: form
            width: 260
            visible: false
            network: service
            uuid: CLIENT_UUID
        }
    }
    Connections {
        id: observer
        target: service
        property int savedEvents: 0
        property bool savedManualOk: false
        property bool savedDnsOk: false
        function onIpv4Saved(uuid) {
            if (uuid !== CLIENT_UUID)
                return;
            if (savedEvents === 0) {
                savedManualOk = form.saved?.method === "manual"
                    && form.saved?.address === "192.168.1.20/24"
                    && form.saved?.gateway === "192.168.1.1"
                    && form.saved?.dns === "9.9.9.9"
                    && form.saved?.dnsMode === "custom"
                    && service.needsIpv4(CLIENT_UUID);
            } else if (savedEvents === 1) {
                savedDnsOk = form.saved?.method === "manual"
                    && form.saved?.address === "192.168.1.20/24"
                    && form.saved?.dns === "1.1.1.1, 1.0.0.1"
                    && form.saved?.dnsMode === "public_1";
            }
            savedEvents++;
        }
    }
    Timer {
        running: true
        repeat: true
        interval: 40
        property int step: 0
        property int waitTicks: 0
        property int totalTicks: 0
        property string lastTask: ""
        property int changesBeforeReread: 0

        onTriggered: {
            // See NETWORK_PROBE: only a service that stops moving ends the wait.
            if (service.task !== lastTask) {
                lastTask = service.task;
                waitTicks = 0;
            }
            if (++waitTicks > 250 || ++totalTicks > 1500) {
                console.error("IPv4 edge test timed out at step", step, service.task, service.errorKey);
                Qt.exit(1);
                return;
            }
            if (service.busy || !service.available) return;
            const methodRow = form.children[0].children[1];
            const autoBtn = methodRow.children[0];
            const manualBtn = methodRow.children[1];
            switch (step) {
            case 0:
                service.readIpv4(CLIENT_UUID);
                break;
            case 1:
                if (form.saved?.method !== "auto" || form.method !== "auto"
                        || !autoBtn.interactive || !autoBtn.highlighted || manualBtn.highlighted
                        || service.errorKey !== ""
                        || service.needsIpv4(CLIENT_UUID)) {
                    console.error("transient read retry failed", JSON.stringify(form.saved), form.method,
                                  autoBtn.highlighted, manualBtn.highlighted, service.errorKey);
                    Qt.exit(1);
                    return;
                }
                service.readIpv4(FAIL_UUID);
                break;
            case 2:
                if (service.errorKey !== "network.ipv4_read_failed"
                        || service.needsIpv4(FAIL_UUID)
                        || service.ipv4Profiles[FAIL_UUID] !== undefined) {
                    console.error("persistent read failure wrong state", service.errorKey, service.needsIpv4(FAIL_UUID));
                    Qt.exit(1);
                    return;
                }
                form.chooseMethod("manual");
                if (form.method !== "manual" || autoBtn.highlighted || !manualBtn.highlighted) {
                    console.error("manual highlight did not update", form.method, autoBtn.highlighted, manualBtn.highlighted);
                    Qt.exit(1);
                    return;
                }
                form.address = "192.168.1.20/24";
                form.gateway = "192.168.1.1";
                form.addressEdited = true;
                form.dns = "9.9.9.9";
                form.dnsEdited = true;
                if (!form.ready || !form.edited || !service.applyIpv4(form.uuid, form.cfg)) {
                    console.error("applyIpv4 manual failed to start", form.ready, form.edited);
                    Qt.exit(1);
                    return;
                }
                break;
            case 3:
                if (observer.savedEvents !== 1 || !observer.savedManualOk
                        || form.method !== "manual"
                        || autoBtn.highlighted || !manualBtn.highlighted
                        || form.cfg.address !== "192.168.1.20/24"
                        || form.cfg.gateway !== "192.168.1.1"
                        || form.edited
                        || !service.needsIpv4(CLIENT_UUID)) {
                    console.error("ipv4Saved did not update form.saved", observer.savedEvents, observer.savedManualOk,
                                  form.method, form.cfg.address, form.edited);
                    Qt.exit(1);
                    return;
                }
                changesBeforeReread = service.profileChanges;
                service.readIpv4(CLIENT_UUID);
                break;
            case 4:
                if (service.profileChanges !== changesBeforeReread || service.needsIpv4(CLIENT_UUID)) {
                    console.error("identical ipv4Read mutated ipv4Profiles", service.profileChanges, changesBeforeReread);
                    Qt.exit(1);
                    return;
                }
                service.connectProfile(CLIENT_UUID);
                break;
            case 5:
                if (!service.wifiProfileActive(CLIENT_UUID)
                        || !service.applyIpv4(CLIENT_UUID, {dnsEdited: true, dnsMode: "public_1"})) {
                    console.error("applyIpv4 dns on active profile failed to start");
                    Qt.exit(1);
                    return;
                }
                break;
            case 6:
                if (observer.savedEvents !== 2 || !observer.savedDnsOk
                        || service.errorKey !== "network.ipv4_reapply_failed"
                        || form.saved?.dnsMode !== "public_1") {
                    console.error("reapply failure wrong state", observer.savedEvents, observer.savedDnsOk,
                                  service.errorKey, JSON.stringify(form.saved));
                    Qt.exit(1);
                    return;
                }
                Qt.quit();
                break;
            }
            step++;
            waitTicks = 0;
        }
    }
}
"""

PING_PROCESS = r"""
import fcntl
from pathlib import Path
import sys

root = Path(sys.argv[0]).parent
args = sys.argv[1:]
with (root / "lock").open("w") as handle:
    try:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        (root / "overlap").touch()
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
    count = args[args.index("-c") + 1]
    target = args[-1]
    calls = root / "calls"
    with calls.open("a") as log:
        print(f"{count}:{target}", file=log)
    if target == "1.1.1.1":
        print("3 packets transmitted, 3 received, 0% packet loss, time 10ms")
        print("rtt min/avg/max/mdev = 20.000/25.000/30.000/1.000 ms")
    elif target == "10.0.0.1":
        print("1 packets transmitted, 1 received, 0% packet loss, time 0ms")
        print("rtt min/avg/max/mdev = 2.000/2.000/2.000/0.000 ms")
    elif count == "1" and target == "192.168.1.1":
        live_n = sum(1 for line in calls.read_text().splitlines() if line == "1:192.168.1.1")
        if live_n == 2:
            print("1 packets transmitted, 0 received, 100% packet loss, time 0ms")
            sys.exit(1)
        ms = "4.000" if live_n == 1 else "8.000"
        print("1 packets transmitted, 1 received, 0% packet loss, time 0ms")
        print(f"rtt min/avg/max/mdev = {ms}/{ms}/{ms}/0.000 ms")
    else:
        print(f"{count} packets transmitted, {count} received, 0% packet loss, time 0ms")
        print("rtt min/avg/max/mdev = 5.000/5.000/5.000/0.000 ms")
"""

CRASH_PING_PROCESS = r"""
import os
from pathlib import Path
import signal
import sys

root = Path(sys.argv[0]).parent
counter = root / "count"
n = int(counter.read_text()) + 1 if counter.exists() else 1
counter.write_text(str(n))
if n == 2:
    os.kill(os.getpid(), signal.SIGKILL)
print("1 packets transmitted, 1 received, 0% packet loss, time 0ms")
print("rtt min/avg/max/mdev = 4.000/4.000/4.000/0.000 ms")
"""

CRASH_PROBE = """
import QtQuick
import Quickshell

ShellRoot {
    TestMeasurements {
        id: m
        monitoring: true
        liveInterval: 80
        connection: ({name: "wlan0", address: ["192.168.1.20/24"], gateway: ["192.168.1.1"]})
    }
    Timer {
        running: true
        repeat: true
        interval: 40
        property int ticks: 0

        onTriggered: {
            if (++ticks > 120) {
                console.error("Crash probe timed out", JSON.stringify(m.result));
                Qt.exit(1);
                return;
            }
            if (m.liveWindow && m.liveWindow.samples.length >= 2) {
                if (!m.result || m.result.latency !== 4 || m.pingText !== "4.0 ms") {
                    console.error("Did not keep live window across crashed ping",
                                  JSON.stringify(m.result), m.pingText);
                    Qt.exit(1);
                    return;
                }
                Qt.quit();
            }
        }
    }
}
"""

MEASUREMENTS_PROBE = """
import QtQuick
import Quickshell

ShellRoot {
    TestMeasurements {
        id: m
        monitoring: false
        liveInterval: 100
        connection: ({name: "wlan0", address: ["192.0.2.2/24"], gateway: ["192.0.2.99"]})
        property var seenLive: []
        onLiveWindowChanged: if (liveWindow) seenLive.push({
            count: liveWindow.samples.length,
            loss: liveWindow.loss,
            latency: liveWindow.latency,
            gw: gateway
        })
    }
    Timer {
        running: true
        repeat: true
        interval: 40
        property int step: 0
        property int ticks: 0
        property int idleTicks: 0
        property int pausedCount: 0

        onTriggered: {
            if (++ticks > 180) {
                console.error("Measurements test timed out at step", step, JSON.stringify(m.result));
                Qt.exit(1);
                return;
            }
            switch (step) {
            case 0:
                if (++idleTicks < 5)
                    return;
                if (m.result !== null || m.seenLive.length !== 0
                        || m.pingText !== "" || m.lossText !== "") {
                    console.error("Unexpected ping while monitoring=false");
                    Qt.exit(1);
                    return;
                }
                m.connection = ({name: "wlan0", address: ["192.168.1.20/24"], gateway: ["192.168.1.1"]});
                m.monitoring = true;
                step++;
                break;
            case 1:
                if (m.seenLive.length < 3)
                    return;
                if (m.seenLive[0].count !== 1 || m.seenLive[0].loss !== 0 || m.seenLive[0].latency !== 4
                        || m.seenLive[1].count !== 2 || m.seenLive[1].loss !== 50 || m.seenLive[1].latency !== 4
                        || m.seenLive[2].count !== 3 || Math.abs(m.seenLive[2].loss - 100 / 3) > 0.1
                        || m.seenLive[2].latency !== 6
                        || !m.pingText.endsWith(" ms") || !m.lossText.endsWith("%")) {
                    console.error("Unexpected live history", JSON.stringify(m.seenLive), m.pingText, m.lossText);
                    Qt.exit(1);
                    return;
                }
                m.paused = true;
                pausedCount = m.seenLive.length;
                idleTicks = 0;
                step++;
                break;
            case 2:
                if (++idleTicks < 5)
                    return;
                if (m.seenLive.length !== pausedCount || !m.result) {
                    console.error("Live ping ran while paused", m.seenLive.length, pausedCount);
                    Qt.exit(1);
                    return;
                }
                m.paused = false;
                m.connection = ({name: "eth0", address: ["10.0.0.2/24"], gateway: ["10.0.0.1"]});
                step++;
                break;
            case 3: {
                const eth = m.seenLive.find(item => item.gw === "10.0.0.1");
                if (!eth)
                    return;
                if (eth.count !== 1 || eth.loss !== 0 || eth.latency !== 2) {
                    console.error("Window did not reset on link change", JSON.stringify(eth));
                    Qt.exit(1);
                    return;
                }
                m.monitoring = false;
                m.connection = ({name: "eth0", address: ["10.0.0.3/24"], gateway: ["10.0.0.2"]});
                idleTicks = 0;
                step++;
                break;
            }
            case 4:
                if (m.result !== null || m.pingText !== "" || m.lossText !== "") {
                    console.error("Did not stop cleanly on monitoring=false");
                    Qt.exit(1);
                    return;
                }
                if (++idleTicks < 5)
                    return;
                Qt.quit();
                break;
            }
        }
    }
}
"""

STATS_PING_PROCESS = r"""
from pathlib import Path
import sys

root = Path(sys.argv[0]).parent
step_file = root / "step"
step = int(step_file.read_text()) + 1 if step_file.exists() else 1
step_file.write_text(str(step))
rx = 664024071 + step * 512
tx = 3634357 + step * 512
tmp = root / "net_dev.tmp"
tmp.write_text(f"  wlan0: {rx} 10 0 0 0 0 0 0 {tx} 12 0 0 0 0 0 0\n")
tmp.replace(root / "net_dev")
print("1 packets transmitted, 1 received, 0% packet loss, time 0ms")
print("rtt min/avg/max/mdev = 0.083/0.083/0.083/0.000 ms")
"""

STATS_PROBE = """
import QtQuick
import Quickshell

ShellRoot {
    FloatingWindow {
        implicitWidth: 320
        implicitHeight: 200
        TestStats {
            id: stats
            width: 320
            visible: true
            connection: ({name: "wlan0", address: ["192.168.1.20/24"], gateway: ["192.168.1.1"]})
        }
    }
    Timer {
        running: true
        repeat: true
        interval: 40
        property int ticks: 0

        onTriggered: {
            if (++ticks > 150) {
                const values = [];
                for (let i = 0; i < stats.children.length; ++i)
                    values.push(stats.children[i].value);
                console.error("NetworkStats test timed out", JSON.stringify(values));
                Qt.exit(1);
                return;
            }
            if (stats.children.length !== 8) {
                console.error("Unexpected metric count", stats.children.length);
                Qt.exit(1);
                return;
            }
            for (let i = 0; i < 8; ++i) {
                if (!stats.children[i].value)
                    return;
            }
            const m = stats.children;
            if (m[0].value !== "0.1 ms" || m[1].value !== "0%"
                    || !m[2].value.endsWith("/s") || !m[3].value.endsWith("/s")
                    || m[4].value !== "633.3 MiB" || m[5].value !== "3.5 MiB"
                    || m[6].value !== "192.168.1.20" || m[7].value !== "192.168.1.1") {
                console.error("Unexpected metric values", m[0].value, m[1].value, m[2].value, m[3].value,
                              m[4].value, m[5].value, m[6].value, m[7].value);
                Qt.exit(1);
                return;
            }
            for (let i = 0; i < 8; ++i) {
                if (m[i].opacity !== 1 || m[i].children[1].text !== m[i].value) {
                    console.error("Metric visual state mismatch", i, m[i].opacity, m[i].children[1].text, m[i].value);
                    Qt.exit(1);
                    return;
                }
            }
            Qt.quit();
        }
    }
}
"""

IPV6_STATS_PROBE = """
import QtQuick
import Quickshell

ShellRoot {
    FloatingWindow {
        implicitWidth: 320
        implicitHeight: 300
        TestStats {
            id: stats
            width: 320
            visible: true
            connection: ({name: "wlan0", address: ["fe80::a8bb:ccff:fedd:eeff/64",
                "2001:db8:1234:5678:9abc:def0:1234:5678/64"], gateway: ["fe80::a8bb:ccff:fedd:1"]})
        }
    }
    Timer {
        running: true
        interval: 400
        onTriggered: {
            const expected = {6: "2001:db8:1234:5678:9abc:def0:1234:5678", 7: "fe80::a8bb:ccff:fedd:1"};
            for (const index in expected) {
                const metric = stats.children[index];
                const reading = metric.children[1];
                if (reading.text !== expected[index] || reading.truncated || reading.lineCount < 2
                        || reading.contentWidth > reading.width + 1 || metric.height < reading.contentHeight) {
                    console.error("IPv6 value not shown in full", reading.text, reading.truncated,
                                  reading.lineCount, reading.contentWidth, reading.width, metric.height);
                    Qt.exit(1);
                    return;
                }
            }
            Qt.quit();
        }
    }
}
"""

HEADER_ICON_PROBE = """
pragma ComponentBehavior: Bound
import QtQuick
import Quickshell
import qs.core

ShellRoot {
    id: root
    NetworkService {
        id: network
        moduleEnabled: false
        available: true
    }
    readonly property var services: ({network: network})

    function find(item, name) {
        if (!item)
            return null;
        if (item.objectName === name)
            return item;
        for (let i = 0; i < item.children.length; ++i) {
            const match = find(item.children[i], name);
            if (match)
                return match;
        }
        return null;
    }

    FloatingWindow {
        implicitWidth: 380
        implicitHeight: 540
        Loader {
            id: panelLoader
            width: 380
            height: 540
            active: false
        }
    }

    Component.onCompleted: {
        panelLoader.setSource(PANEL_URL, {settings: {}, screen: null, services: root.services});
        panelLoader.active = true;
    }

    Timer {
        id: probeTimer
        running: true
        repeat: true
        interval: 40
        property int ticks: 0

        onTriggered: {
            if (++ticks > 100) {
                console.error("Header icon test timed out", panelLoader.status);
                Qt.exit(1);
                return;
            }
            if (panelLoader.status === Loader.Error) {
                console.error("Failed to load network Panel.qml");
                Qt.exit(1);
                return;
            }
            if (!panelLoader.item)
                return;
            probeTimer.stop();
            const lead = root.find(panelLoader.item, "headerIcon");
            if (!lead) {
                console.error("headerIcon not found");
                Qt.exit(1);
                return;
            }
            const wifiDown = {name: "wlan0", type: "wifi", state: "disconnected", connection: "--"};
            const wifiOff = {name: "wlan0", type: "wifi", state: "unavailable", connection: "--"};
            const wifiUp = {name: "wlan0", type: "wifi", state: "connected", connection: "home"};
            const ethDown = {name: "eth0", type: "ethernet", state: "disconnected", connection: "--"};
            const ethUp = {name: "eth0", type: "ethernet", state: "connected", connection: "Wired"};
            const cases = [
                ["ethernet-with-wifi-on", [wifiDown, ethUp], [], true, "ethernet"],
                ["ethernet-with-wifi-off", [wifiOff, ethUp], [], false, "ethernet"],
                ["ethernet-and-wifi-both", [wifiUp, ethUp],
                 [{active: true, ssid: "home", signal: 90, security: "WPA2", secured: true}], true, "ethernet"],
                ["wifi-low", [wifiUp, ethDown],
                 [{active: true, ssid: "home", signal: 20, security: "WPA2", secured: true}], true, "wifi-low"],
                ["wifi-medium", [wifiUp, ethDown],
                 [{active: true, ssid: "home", signal: 55, security: "WPA2", secured: true}], true, "wifi-medium"],
                ["wifi-high", [wifiUp, ethDown],
                 [{active: true, ssid: "home", signal: 85, security: "WPA2", secured: true}], true, "wifi-high"],
                ["offline-wifi-on", [wifiDown, ethDown], [], true, "network-offline"],
                ["offline-wifi-off", [wifiOff, ethDown], [], false, "wifi-off"],
                ["wired-only-connected", [ethUp], [], false, "ethernet"],
                ["wired-only-offline", [ethDown], [], false, "network-offline"],
                ["no-devices", [], [], false, "network-offline"],
            ];
            for (const [label, devices, networks, wifiEnabled, expectedName] of cases) {
                network.devices = devices;
                network.networks = networks;
                network.wifiEnabled = wifiEnabled;
                const expected = Icons.glyph(expectedName);
                if (lead.text !== expected || lead.text !== network.icon) {
                    console.error("Header icon mismatch for", label, "got:", lead.text,
                                  "expected:", expected, "service:", network.icon);
                    Qt.exit(1);
                    return;
                }
            }
            Qt.quit();
        }
    }
}
"""

QR_AUTO_PROBE = """
pragma ComponentBehavior: Bound
import QtQuick
import Quickshell
import qs.core

ShellRoot {
    id: root
    NetworkService {
        id: network
        moduleEnabled: false
        available: true
    }
    readonly property var services: ({network: network})
    readonly property string uuid: "bbbbbbbb-1111-2222-3333-444444444444"
    readonly property string path: "/org/freedesktop/NetworkManager/ActiveConnection/3"

    function find(item, name) {
        if (!item)
            return null;
        if (item.objectName === name)
            return item;
        for (let i = 0; i < item.children.length; ++i) {
            const match = find(item.children[i], name);
            if (match)
                return match;
        }
        return null;
    }

    function fail(message) {
        console.error(message);
        Qt.exit(1);
    }

    FloatingWindow {
        implicitWidth: 380
        implicitHeight: 540
        Loader {
            id: panelLoader
            width: 380
            height: 540
            active: false
        }
    }

    Component.onCompleted: {
        panelLoader.setSource(PANEL_URL, {settings: {}, screen: null, services: root.services});
        panelLoader.active = true;
    }

    Timer {
        id: probeTimer
        running: true
        repeat: true
        interval: 40
        property int ticks: 0

        onTriggered: {
            if (++ticks > 100)
                return root.fail("QR auto test timed out");
            if (panelLoader.status === Loader.Error)
                return root.fail("Failed to load network Panel.qml");
            const panel = panelLoader.item;
            if (!panel)
                return;
            probeTimer.stop();
            if (panel.qrOpen || panel.showingQr)
                return root.fail("QR must start closed");
            network.hotspotCredentials = {ssid: "Example AP", password: "S3cretPass", uuid: root.uuid, path: root.path};
            network.activeHotspot = {uuid: root.uuid, path: root.path};
            if (!network.hotspotShareable || !panel.qrOpen || !panel.showingQr)
                return root.fail("QR must open when the hotspot becomes shareable");
            const card = root.find(panel, "qrCard");
            const fallback = root.find(panel, "qrFallback");
            if (!card || card.color !== Theme.white || card.quietZone <= 0 || card.width !== card.height)
                return root.fail("QR card must be a white square with a quiet zone");
            if (card.visible || fallback.visible)
                return root.fail("Neither QR nor fallback is shown while checking");
            network.qrSvg = "<svg xmlns='http://www.w3.org/2000/svg' width='10' height='10'/>";
            if (!card.visible)
                return root.fail("QR card must show once the SVG is ready");
            network.qrSvg = "";
            network.qrMissing = true;
            if (card.visible || !fallback.visible)
                return root.fail("Fallback must show SSID and password without qrencode");
            panel.qrOpen = false;
            if (panel.showingQr || fallback.visible)
                return root.fail("QR button must hide the QR");
            panel.requestQr();
            if (!panel.showingQr)
                return root.fail("QR button must show the QR again");
            network.activeHotspot = null;
            if (panel.qrOpen || panel.showingQr)
                return root.fail("QR must close when the hotspot stops");
            Qt.quit();
        }
    }
}
"""

if __name__ == "__main__":
    unittest.main()
