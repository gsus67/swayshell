"""The permissive domains of SELinux (`semanage permissive -l`): one explicit privileged read.

Nothing here runs a real program: every run() is scripted and the real semanage is never started.
"""
import importlib.util
import json
import re
import shlex
import sys
import unittest
from pathlib import Path
from typing import ClassVar

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tests.unit import profile_env  # noqa: F401 - throwaway profile

sys.path.insert(0, str(ROOT / "lib"))

from swayshell import selinux as se

PKEXEC = "/usr/bin/pkexec"
SEMANAGE = "/usr/sbin/semanage"
BINARIES = {"sestatus": "/usr/sbin/sestatus", "getenforce": "/usr/sbin/getenforce",
            "getsebool": "/usr/sbin/getsebool", "pkexec": PKEXEC, "semanage": SEMANAGE}
USER = {"euid": lambda: 1000}
COMMAND = [PKEXEC, SEMANAGE, "permissive", "-l"]
OUTPUT = ("Builtin Permissive Types \n\nsmokeping_t\nsvirt_t\n\n"
          "Customized Permissive Types\n\nmy_app_t\n")
DOMAINS = [{"name": "smokeping_t", "kind": "builtin"}, {"name": "svirt_t", "kind": "builtin"},
           {"name": "my_app_t", "kind": "custom"}]


def done(stdout="", returncode=0, **flags):
    return se.CommandResult(returncode, stdout, **flags)


class Scripted:
    """A run() that records every call and answers with one scripted result."""

    def __init__(self, result):
        self.result, self.calls, self.options = result, [], []

    def __call__(self, argv, **options):
        self.calls.append(list(argv))
        self.options.append(options)
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


def no_run(argv, **options):
    raise AssertionError(f"nothing may run: {argv}")


class ParsePermissiveTests(unittest.TestCase):
    def test_reads_both_headings_in_any_order_and_the_empty_output(self):
        self.assertEqual(se.parse_permissive_domains(OUTPUT), DOMAINS)
        self.assertEqual(se.parse_permissive_domains(""), [])
        self.assertEqual(se.parse_permissive_domains("\n  \n"), [])
        self.assertEqual(se.parse_permissive_domains("Customized Permissive Types\nx_t\n"),
                         [{"name": "x_t", "kind": "custom"}])
        self.assertEqual(se.parse_permissive_domains("Builtin Permissive Types\n"), [])

    def test_an_output_that_cannot_be_understood_is_never_none(self):
        for text in ("smokeping_t\n",  # a name before any heading
                     "Builtin Permissive Types\nnot a name!\n",
                     "Builtin Permissive Types\nsmokeping_t extra\n",
                     "Builtin Permissive Types\n9starts_with_digit\n",
                     "Builtin Permissive Types\n" + "a" * 129 + "\n",
                     "ValueError: no policy\n",
                     "Builtin Permissive Types\n/etc/passwd\n"):
            with self.subTest(text=text), self.assertRaises(se.SelinuxError) as raised:
                se.parse_permissive_domains(text)
            self.assertEqual(str(raised.exception), "selinux.permissive_read_failed")

    def test_has_a_limit(self):
        lines = "".join(f"d{number}_t\n" for number in range(se.MAX_PERMISSIVE_DOMAINS))
        self.assertEqual(len(se.parse_permissive_domains("Builtin Permissive Types\n" + lines)),
                         se.MAX_PERMISSIVE_DOMAINS)
        with self.assertRaises(se.SelinuxError) as raised:
            se.parse_permissive_domains("Builtin Permissive Types\n" + lines + "extra_t\n")
        self.assertEqual(str(raised.exception), "selinux.output_too_large")

    def test_the_key_of_the_failure_is_a_listed_error_key(self):
        self.assertIn("selinux.permissive_read_failed", se.ERROR_KEYS)
        self.assertEqual(se.error_key("selinux.permissive_read_failed"), "selinux.permissive_read_failed")


class ListPermissiveTests(unittest.TestCase):
    def test_the_command_only_lists(self):
        self.assertEqual(se.build_list_permissive(BINARIES), COMMAND)
        self.assertNotIn("-a", COMMAND)
        self.assertNotIn("-d", COMMAND)

    def test_the_preview_runs_nothing(self):
        self.assertEqual(se.preview_list_permissive(binaries=BINARIES, run=no_run, **USER),
                         {"ok": True, "messageKey": "", "command": shlex.join(COMMAND)})

    def test_one_privileged_read_with_the_command_and_its_domains(self):
        run = Scripted(done(OUTPUT))
        result = se.list_permissive(binaries=BINARIES, run=run, **USER)
        self.assertEqual(run.calls, [COMMAND])
        self.assertEqual(run.options, [{"timeout": 75}])
        self.assertEqual(result, {"ok": True, "messageKey": "", "command": shlex.join(COMMAND),
                                  "domains": DOMAINS})
        self.assertEqual(json.loads(json.dumps(result)), result)

    def test_the_unit_that_carries_the_read_fixes_the_language_of_semanage(self):
        # gettext reads LANGUAGE before LC_ALL and pkexec keeps it: it is emptied in the unit too.
        run = Scripted(done(OUTPUT))
        wrapped = {**BINARIES, "systemd_run": "/usr/bin/systemd-run"}
        result = se.list_permissive(binaries=wrapped, run=run, env={}, **USER)
        self.assertEqual(result["domains"], DOMAINS)
        call = run.calls[0]
        separator = call.index("--")
        self.assertEqual(call[separator + 1:], COMMAND)
        for flag in ("--setenv=LC_ALL=C", "--setenv=LANG=C", "--setenv=LANGUAGE="):
            self.assertIn(flag, call[:separator])

    def test_a_read_that_found_none_is_ok_with_an_empty_list(self):
        result = se.list_permissive(binaries=BINARIES, run=Scripted(done("")), **USER)
        self.assertEqual(result, {"ok": True, "messageKey": "", "command": shlex.join(COMMAND), "domains": []})

    def test_every_failure_is_an_error_with_a_listed_key_and_no_domains(self):
        for outcome, key in ((done("", returncode=-1, timed_out=True), "selinux.timeout"),
                             (done("", returncode=-1, truncated=True), "selinux.output_too_large"),
                             (done("", returncode=1), "selinux.permissive_read_failed"),
                             (done("", returncode=126), "selinux.permissive_read_failed"),
                             (done(OUTPUT, returncode=1), "selinux.permissive_read_failed"),
                             (done("", returncode=-1, os_error=True), "selinux.permissive_read_failed"),
                             (done("", returncode=-1, interrupted=True), "selinux.permissive_read_failed"),
                             (done("garbage\n"), "selinux.permissive_read_failed")):
            with self.subTest(key=key, outcome=outcome):
                result = se.list_permissive(binaries=BINARIES, run=Scripted(outcome), **USER)
                self.assertEqual(result, {"ok": False, "messageKey": key, "command": shlex.join(COMMAND)})
                self.assertIn(key, se.ERROR_KEYS)

    def test_refused_for_root_and_without_the_programs(self):
        with self.assertRaises(se.SelinuxError) as raised:
            se.list_permissive(binaries=BINARIES, run=no_run, euid=lambda: 0)
        self.assertEqual(str(raised.exception), "selinux.root_unsupported")
        for binaries in ({**BINARIES, "pkexec": ""}, {**BINARIES, "semanage": ""}):
            run = Scripted(done(""))
            with self.assertRaises(se.SelinuxError) as raised:
                se.list_permissive(binaries=binaries, run=run, **USER)
            self.assertEqual(str(raised.exception), "selinux.privilege_unavailable")
            self.assertEqual(run.calls, [])


class PermissiveBridgeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        spec = importlib.util.spec_from_file_location("swayshell_selinux_cli_permissive",
                                                      ROOT / "shell/core/selinux_cli.py")
        cls.cli = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.cli)

    def test_the_actions_take_no_argument_and_are_never_run_by_the_terminal(self):
        for name, function in (("preview-list-permissive", se.preview_list_permissive),
                               ("list-permissive", se.list_permissive)):
            self.assertEqual(self.cli.CONTEXT_ACTIONS[name], (function, 0, 0))
            self.assertNotIn(name, self.cli.TERMINAL_ACTIONS)

    def test_the_cli_answers_with_the_domains_and_refuses_arguments(self):
        run = Scripted(done(OUTPUT))
        result = self.cli.main(["list-permissive"], binaries=BINARIES, run=run, **USER)
        self.assertEqual((result["ok"], result["domains"]), (True, DOMAINS))
        self.assertEqual(run.calls, [COMMAND])
        result = self.cli.main(["preview-list-permissive"], binaries=BINARIES, run=no_run, **USER)
        self.assertEqual(result["command"], shlex.join(COMMAND))
        result = self.cli.main(["list-permissive", "x"], binaries=BINARIES, run=no_run, **USER)
        self.assertEqual(result, {"ok": False, "messageKey": "selinux.action_invalid"})


class PermissiveInterfaceTests(unittest.TestCase):
    """What the interface promises, read from the sources (the harness of the window needs Qt)."""

    def read(self, relative):
        return (ROOT / relative).read_text(encoding="utf-8")

    def test_the_texts_exist_in_both_languages_with_the_same_placeholders(self):
        english = json.loads(self.read("i18n/en.json"))
        spanish = json.loads(self.read("i18n/es.json"))
        keys = [key for key in english if key.startswith("selinux.permissive_")]
        self.assertGreaterEqual(len(keys), 12)
        for key in keys:
            with self.subTest(key=key):
                self.assertIn(key, spanish)
                self.assertTrue(english[key] and spanish[key])
                self.assertEqual(sorted(re.findall(r"\{(\w+)\}", english[key])),
                                 sorted(re.findall(r"\{(\w+)\}", spanish[key])))
        self.assertEqual(set(keys), {key for key in spanish if key.startswith("selinux.permissive_")})

    def test_the_keys_the_read_lets_through_do_not_speak_of_a_change(self):
        # The read of the permissive domains changes nothing, yet it shows these four keys as they are
        # (`permissiveReadFailureKey`): none may say "this change" (#150). The answer of a read that
        # takes too long does keep its conditional "if it was a change", which is true of both.
        service = self.read("shell/core/SelinuxService.qml")
        start = service.index("function permissiveReadFailureKey")
        passed = re.findall(r'"(selinux\.\w+)"', service[start:service.index("\n    }", start)])
        self.assertEqual(sorted(set(passed) - {"selinux.permissive_read_failed"}),
                         ["selinux.output_too_large", "selinux.privilege_unavailable",
                          "selinux.root_unsupported", "selinux.timeout"])
        for language in ("es", "en"):
            catalog = json.loads(self.read(f"i18n/{language}.json"))
            for key in passed:
                with self.subTest(language=language, key=key):
                    self.assertNotRegex(catalog[key], r"(?i)\b(este|ese) cambio\b|\bthis change\b|\bthe change\b")
            self.assertRegex(catalog["selinux.privilege_unavailable"],
                             r"(?i)\b(esta operación|this SELinux operation)\b")

    def test_the_services_know_the_new_error_key(self):
        for relative in ("shell/core/SelinuxService.qml", "shell/core/SelinuxContextsService.qml"):
            source = self.read(relative)
            start = source.index("readonly property var errorKeys")
            self.assertIn('"selinux.permissive_read_failed"', source[start:source.index("]", start)])

    def test_the_read_is_explicit_previewed_and_never_started_by_itself(self):
        service = self.read("shell/core/SelinuxService.qml")
        view = self.read("shell/core/SelinuxSummaryView.qml")
        self.assertIn('"preview-list-permissive"', service)
        self.assertIn('"list-permissive"', service)
        # Only the confirmation of the exact command loads it: no timer or completion starts it.
        self.assertEqual(view.count("selinux.loadPermissive()"), 1)
        self.assertEqual(view.count("selinux.requestPermissivePreview()"), 1)
        self.assertIn("function confirmRead()", view)
        self.assertNotIn("Component.onCompleted", view)
        self.assertNotIn("loadPermissive()", service.replace("function loadPermissive()", ""))

    def test_the_read_and_the_changes_never_ask_for_authorization_at_once(self):
        # One prompt of Polkit at a time, whichever starts second: the read refuses while a change runs, and
        # every change that asks for authorization refuses while the read waits for it.
        service = self.read("shell/core/SelinuxService.qml")
        for function in ("function requestPermissivePreview()", "function loadPermissive()"):
            start = service.index(function)
            guard = service[start:service.index("return false;", start)]
            for running in ("applying", "actionApplying", "terminal.running"):
                self.assertIn(running, guard, function)
        for function in ("function applyBoolean(", "function applyActionRequest(",
                         "readonly property bool canRetryInTerminal"):
            start = service.index(function)
            guard = service[start:service.index("\n\n", start)]
            self.assertIn("permissiveLoading", guard, function)
            # The process of a dropped read outlives its flag: its prompt may still be open.
            self.assertIn("permissiveRunning", guard, function)
        # The privileged processes (the change, the action, the terminal) start from one place each, and
        # those places are the guarded functions above: the other processes only read.
        for process, function in (("applyProcess", "function applyBoolean("),
                                  ("actionProcess", "function applyActionRequest("),
                                  ("terminal", "function retryInTerminal(")):
            self.assertEqual(service.count(process + ".running = true;"), 1, process)
            start = service.index(function)
            self.assertIn(process + ".running = true;", service[start:service.index("\n    }\n", start)], process)
        view = self.read("shell/core/SelinuxSummaryView.qml")
        self.assertIn("readonly property bool permissiveBusy: permissiveReading || permissiveRunning", view)
        for function in ("function armEnforcing()", "function confirmEnforcing()", "function confirmRead()",
                         "function armPermissive()"):
            start = view.index(function)
            self.assertIn("permissiveBusy", view[start:view.index("\n    }", start)], function)
        self.assertIn("!view.permissiveBusy && !view.windowWorking && !view.confirming", view)
        self.assertIn("!selinux.permissiveLoading", view[view.index("property bool canReload"):])
        window = self.read("shell/core/SecurityWindow.qml")
        self.assertIn("(page === \"selinux\" && summaryWorking)", window)
        # The window gives the keyboard up while ANY of its services works, whatever the page on screen
        # (the window may have been closed with a change running and shown again on another page), and
        # the surface takes the keyboard only when the window does not release it.
        # The firewall counts as working on its own page (its reads); on every page it releases the keyboard
        # while it can ask Polkit (`firewallAuthorizing`).
        self.assertIn('readonly property bool keyboardReleased: Boolean(firewallAuthorizing '
                      '|| (page === "firewall" && firewallWorking)\n        || selinuxWorking || contextsWorking '
                      '|| summaryWorking || permissiveBusy)', window)
        self.assertNotIn("(page === \"selinux\" && (summaryWorking || permissiveBusy || otherServicesWorking))",
                         window)
        self.assertIn("WlrLayershell.keyboardFocus: visible && !overlay.keyboardReleased", window)
        start = window.index("function refresh()")
        self.assertIn("page === \"selinux\" && permissiveWorking", window[start:window.index("function selectPage")])

    def test_the_services_of_the_window_never_ask_for_authorization_at_once(self):
        # The window knows what its other services do: the summary waits while the contexts (and ports and
        # fixes of the alerts) or the firewall change something, even after the x button or Esc closed
        # the window and `open selinux` shows it again; and those pages wait while the read holds its prompt.
        view = self.read("shell/core/SelinuxSummaryView.qml")
        self.assertIn("property bool windowWorking: false", view)
        for function in ("function armPermissive()", "function confirmRead()", "function armEnforcing()",
                         "function confirmEnforcing()"):
            start = view.index(function)
            self.assertIn("windowWorking", view[start:view.index("\n    }", start)], function)
        for name, end in (("selinuxReturnEnforcing", "onClicked"), ("selinuxPermissiveLoad", "onClicked"),
                          ("selinuxPermissiveConfirmation", "onConfirmed"),
                          ("selinuxEnforcingConfirmation", "onConfirmed")):
            start = view.index(f'objectName: "{name}"')
            self.assertIn("view.windowWorking", view[start:view.index(end, start)], name)
        window = self.read("shell/core/SecurityWindow.qml")
        # Only what asks Polkit holds the summary: the firewall reads without authorization do not.
        self.assertIn("readonly property bool otherServicesWorking: contextsWorking || firewallAuthorizing "
                      "|| installTerminalRunning", window)
        self.assertIn("firewall.authorizing || firewall.terminalRunning", window)
        firewall = self.read("shell/core/FirewallService.qml")
        authorizing = firewall[firewall.index("readonly property bool authorizing:"):]
        authorizing = authorizing[:authorizing.index("\n\n")]
        self.assertIn('pendingRequest[0] === "status-auth" || isChange(pendingRequest)', authorizing)
        self.assertIn("selinux.permissiveLoading || selinux.permissiveRunning", window)
        body = self.read("shell/core/SecurityWindowBody.qml")
        self.assertIn("windowWorking: rootItem.controller.otherServicesWorking", body)
        self.assertEqual(body.count("permissiveBusy: rootItem.controller.permissiveBusy"), 4)
        for relative, gate in (("shell/core/FirewallView.qml", "&& !permissiveBusy && !windowWorking"),
                               ("shell/core/SelinuxBooleansView.qml", "|| permissiveBusy || windowWorking"),
                               ("shell/core/SelinuxContextsView.qml",
                                "readonly property bool idle: quiet && !permissiveBusy && !windowWorking"),
                               ("shell/core/SelinuxAlertsView.qml", "|| permissiveBusy || windowWorking")):
            source = self.read(relative)
            self.assertIn("property bool permissiveBusy: false", source, relative)
            self.assertIn("property bool windowWorking: false", source, relative)
            self.assertIn(gate, source, relative)

    # The inventory of the window: who holds an authorization prompt, and what can open one. One criterion
    # for all of it: a control that can open a prompt waits while ANOTHER service holds one (its own is in
    # its view's `busy`), and the read of the permissive domains holds one too. A new holder or a new
    # opener must be added here (and gated), or these tests fail.
    PROMPT_HOLDERS: ClassVar[dict] = {
        # holder: the expression of SecurityWindow that says it holds a prompt
        "selinux": "selinuxWorking", "permissive": "permissiveBusy", "contexts": "contextsWorking",
        "firewall": "firewallAuthorizing", "installTerminal": "installTerminalRunning"}
    # page -> (view, property of the controller that the body passes as `windowWorking`, the holders
    # other than its own that the property lists). `permissiveBusy` is passed separately for every page
    # but the summary, whose view reads the service itself.
    PROMPT_PAGES: ClassVar[dict] = {
        "selinux": ("SelinuxSummaryView", "otherServicesWorking", {"contexts", "firewall", "installTerminal"}),
        "booleans": ("SelinuxBooleansView", "otherServicesWorking", {"contexts", "firewall", "installTerminal"}),
        "contexts": ("SelinuxContextsView", "contextsBlocked", {"selinux", "firewall", "installTerminal"}),
        "alerts": ("SelinuxAlertsView", "alertsBlocked", {"firewall", "installTerminal"}),
        "firewall": ("FirewallView", "firewallBlocked", {"selinux", "contexts", "installTerminal"})}
    # Every place that starts a process, per file: (the ones that can ask for an authorization, Polkit or
    # sudo in a terminal; the ones that run as the user and never ask: reads and previews).
    PROMPT_PROCESS_FILES: ClassVar[dict] = {
        "shell/core/SelinuxService.qml": (
            ("terminal", "applyProcess", "actionProcess", "permissiveProcess", "localBooleansProcess"),
            ("process", "booleansProcess", "previewProcess", "alertsProcess", "permissivePreviewProcess",
             "actionPreviewProcess", "localBooleansPreviewProcess")),
        "shell/core/SelinuxContextsService.qml": (("terminal", "applyProcess"), ("previewProcess", "readProcess")),
        "shell/core/FirewallService.qml": (("terminal", "process"), ("previewProcess",)),
        "shell/core/SelinuxPackageTerminal.qml": (("terminal",), ())}
    # The calls of the views that reach those processes, each one with the gate that holds it back.
    PROMPT_CALLS = (
        ("shell/core/SelinuxSummaryView.qml", "selinux.loadPermissive()", "!permissiveBusy && !windowWorking"),
        ("shell/core/SelinuxSummaryView.qml", "selinux.applyEnforcing()", "!permissiveBusy && !windowWorking"),
        ("shell/core/SelinuxBooleansView.qml", "selinux.retryInTerminal(", "canConfirmPending"),
        ("shell/core/SelinuxBooleansView.qml", "selinux.applyBoolean(", "canConfirmPending"),
        ("shell/core/SelinuxBooleansView.qml", "selinux.loadLocalBooleans()", "!busy"),
        ("shell/core/SelinuxContextsView.qml", "contexts.retryInTerminal(", "canConfirmPending"),
        ("shell/core/SelinuxContextsView.qml", "contexts.applyRequest(", "canConfirmPending"),
        ("shell/core/SelinuxAlertsView.qml", "selinux.applyFix(", "canConfirmPending"),
        ("shell/core/SelinuxAlertsView.qml", "contexts.applyRequest(", "canConfirmPending"),
        ("shell/core/SelinuxAlertsView.qml", "installTerminal.open(", "view.busy"),
        ("shell/core/FirewallView.qml", "firewall.openTerminal()", "terminalBlocked"),
        ("shell/core/FirewallView.qml", "firewall.retryInTerminal()", "interactive"),
        ("shell/core/FirewallView.qml", "firewall.refreshPrivileged()", "interactive"),
        ("shell/core/FirewallView.qml", "firewall.activate()", "canConfirmPending"))

    def test_the_inventory_of_the_prompts_of_the_window_is_complete(self):
        window = self.read("shell/core/SecurityWindow.qml")
        body = self.read("shell/core/SecurityWindowBody.qml")
        # The holders of the controller say what they say, and nothing else holds a prompt.
        holders = {
            "selinuxWorking": ("selinux.applying", "selinux.terminalRunning", "selinux.actionApplying"),
            "contextsWorking": ("contexts.applying", "contexts.terminalRunning", "contexts.terminalStarting"),
            "firewallAuthorizing": ("firewall.authorizing", "firewall.terminalRunning"),
            "permissiveBusy": ("selinux.permissiveLoading", "selinux.permissiveRunning",
                               "selinux.localBooleansLoading", "selinux.localBooleansRunning"),
            "installTerminalRunning": ("packageTerminal.running",)}
        for name, members in holders.items():
            start = window.index(f"readonly property bool {name}:")
            expression = window[start:window.index("\n    readonly", start)]
            for member in members:
                self.assertIn(member, expression, name)
        self.assertEqual(set(self.PROMPT_HOLDERS.values()), set(holders))
        # Each page waits for the holders that are not its own, through the property the body passes it.
        for page, (view_name, prop, others) in self.PROMPT_PAGES.items():
            start = window.index(f"readonly property bool {prop}:")
            expression = window[start:window.index("\n    readonly", start)].split(":", 1)[1]
            listed = {holder for holder, name in self.PROMPT_HOLDERS.items()
                      if re.search(rf"\b{name}\b", expression)}
            self.assertEqual(listed, others, page)
            block = body[body.index(f"\n                {view_name} {{"):]
            block = block[:block.index("\n                }\n")]
            self.assertIn(f"windowWorking: rootItem.controller.{prop}", block, page)
            if page != "selinux":
                self.assertIn("permissiveBusy: rootItem.controller.permissiveBusy", block, page)
        # Every process that asks for an authorization starts where the inventory says, and nowhere else
        # in the files of the window.
        for relative, (asking, plain) in self.PROMPT_PROCESS_FILES.items():
            source = self.read(relative)
            found = re.findall(r"\b(\w+)\.running = true;", source)
            self.assertEqual(sorted(set(found)), sorted(set(asking + plain)), relative)
        names = {Path(relative).name for relative in self.PROMPT_PROCESS_FILES}
        for path in sorted((ROOT / "shell/core").glob("*.qml")):
            if path.name in names or not re.match(r"(Selinux|Firewall|Security)", path.name):
                continue
            self.assertNotRegex(path.read_text(encoding="utf-8"), r"\b(terminal|\w*Process)\.running = true;",
                                path.name)
        # Every call that reaches them is gated in its view, in the function that makes it.
        for relative, call, gate in self.PROMPT_CALLS:
            source = self.read(relative)
            self.assertIn(call, source, (relative, call))
            at = source.index(call)
            line = source[source.rfind("\n", 0, at):source.index("\n", at)]
            function = source.rfind("\n    function ", 0, at)
            scope = source[function:at] if function != -1 and "\n    }\n" not in source[function:at] else ""
            self.assertTrue(gate in line or gate in scope, (relative, call, gate))

    def test_the_terminals_that_install_a_package_wait_for_every_other_prompt(self):
        card = self.read("shell/core/MissingPackageCard.qml")
        self.assertIn("property bool terminalBlocked: false", card)
        self.assertIn("interactive: !card.terminalBlocked", card)
        self.assertIn("onClicked: if (interactive) card.openTerminalRequested()", card)
        firewall = self.read("shell/core/FirewallView.qml")
        self.assertIn("terminalBlocked: view.terminalBlocked", firewall)
        self.assertIn("onOpenTerminalRequested: if (!view.terminalBlocked) view.firewall.openTerminal()", firewall)
        start = firewall.index("readonly property bool terminalBlocked:")
        gate = firewall[start:firewall.index("\n    readonly property bool readyToMutate", start)]
        for name in ("permissiveBusy", "windowWorking", "firewall.authorizing", "firewall.terminalRunning"):
            self.assertIn(name, gate)
        alerts = self.read("shell/core/SelinuxAlertsView.qml")
        self.assertIn("terminalBlocked: view.busy", alerts)
        self.assertIn("onOpenTerminalRequested: if (!view.busy) view.installTerminal.open(", alerts)

    def test_the_install_terminal_of_the_alerts_page_never_shows_the_notice_of_another_operation(self):
        # Only the alerts page opens the install terminal, and the window hides its surface while that
        # terminal runs: `alertsBlocked` lists it (the controls stay held) but its notice is never on screen.
        callers = [path.name for path in (ROOT / "shell/core").glob("*.qml")
                   if "installTerminal.open(" in path.read_text(encoding="utf-8")]
        self.assertEqual(callers, ["SelinuxAlertsView.qml"])
        window = self.read("shell/core/SecurityWindow.qml")
        start = window.index("readonly property bool surfaceVisible:")
        self.assertIn("packageTerminal.running", window[start:window.index("\n\n", start)])
        self.assertIn("visible: overlay.surfaceVisible", window)

    def test_a_stopped_read_blocks_the_next_one_until_its_process_ends(self):
        service = self.read("shell/core/SelinuxService.qml")
        self.assertIn("readonly property bool permissiveRunning: permissiveProcess.running\n", service)
        for function in ("function requestPermissivePreview()", "function loadPermissive()"):
            start = service.index(function)
            guard = service[start:service.index("return false;", start)]
            self.assertIn("permissiveRunning", guard, function)
        # The service forgets the list whenever it reads the summary (refresh, first thing, so no caller
        # can forget to do it: the window reading it again, the page reloaded, the return to enforcing);
        # the window forgets it too when it closes. A page forgotten from outside closes the
        # confirmation of the read.
        start = service.index("function refresh()")
        body = service[start:service.index("function summaryStart()", start)]
        self.assertLess(body.index("forgetPermissive();"), body.index("if (loading"))
        self.assertEqual(service.count("forgetPermissive();"), 1)
        window = self.read("shell/core/SecurityWindow.qml")
        self.assertEqual(window.count("selinux.forgetPermissive()"), 1)
        window_refresh = window[window.index("function refresh()"):window.index("function selectPage")]
        self.assertNotIn("forgetPermissive", window_refresh)
        self.assertIn("signal permissiveForgotten()", service)
        self.assertIn("permissiveForgotten();", service[service.index("function forgetPermissive()"):])
        # Forgetting drops the read in flight but never kills it: its Polkit prompt lives in a
        # systemd-run unit that nobody would stop, so the service stays busy until the helper ends.
        forget = service[service.index("function forgetPermissive()"):]
        forget = forget[:forget.index("\n    }\n")]
        self.assertIn("discardPermissive();", forget)
        self.assertNotIn("stopPermissive", forget)
        self.assertNotIn("killProcess", forget)
        discard = service[service.index("function discardPermissive()"):]
        discard = discard[:discard.index("\n    }\n")]
        self.assertNotIn("killProcess", discard)
        self.assertIn("permissiveDiscarded = permissiveRunning || permissiveStarting;", discard)
        self.assertIn("service.expirePermissive()", service)
        self.assertEqual(service.count("stopPermissive();"), 2)  # the deadline helper and the destruction
        complete = service[service.index("function completePermissive("):]
        self.assertIn("permissiveDiscarded = false;", complete[:complete.index("\n    }\n")])
        view = self.read("shell/core/SelinuxSummaryView.qml")
        self.assertIn("function onPermissiveForgotten()", view)
        self.assertNotIn("forgetPermissive", view)

    def test_a_failed_read_is_never_shown_as_none(self):
        view = self.read("shell/core/SelinuxSummaryView.qml")
        start = view.index("readonly property string permissiveText")
        block = view[start:view.index("implicitHeight", start)]
        self.assertLess(block.index('permissiveStatus === "error"'), block.index("selinux.permissive_none"))
        self.assertIn('permissiveStatus === "ok" ? selinux.permissiveDomains', view)
        self.assertIn("selinux.permissive_warning", view)


if __name__ == "__main__":
    unittest.main()
