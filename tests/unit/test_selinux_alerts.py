import ast
import json
import os
import random
import re
import string
import sys
import time
import tracemalloc
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tests.unit import profile_env  # noqa: F401 - throwaway profile

sys.path.insert(0, str(ROOT / "lib"))

from tests.unit import fake_accounts
from tests.unit.fake_accounts import FakeAccounts

from swayshell import selinux as se
from swayshell import selinux_alerts as sa

_accounts_patch = None


def setUpModule():
    # The rules are judged over a made-up machine without accounts, never over the real one.
    global _accounts_patch
    _accounts_patch = fake_accounts.use()


def tearDownModule():
    _accounts_patch.stop()

STARS = "*" * 18
KNOWN = ["httpd_can_network_connect", "virt_use_usb", "abrt_anon_write"]

# Output shaped like `sealert -l '*'`: a label alert (catchall_labels + catchall), a boolean alert
# and an alert without a simple fix.
SEALERT_THREE = f"""SELinux is preventing /usr/sbin/httpd from write access on the directory /var/www/cache.

*****  Plugin catchall_labels (83.8 confidence) suggests   {STARS}

If you want to allow httpd to have write access on the cache directory
Then you need to change the label on /var/www/cache
Do
# semanage fcontext -a -t FILE_TYPE '/var/www/cache'
where FILE_TYPE is one of the following: httpd_cache_t, httpd_sys_rw_content_t, httpd_tmp_t.
Then execute:
restorecon -v '/var/www/cache'


*****  Plugin catchall (17.1 confidence) suggests   {STARS}

If you believe that httpd should be allowed write access on the cache directory by default.
Then you should report this as a bug.
You can generate a local policy module to allow this access.
Do
allow this access for now by executing:
# ausearch -c 'httpd' --raw | audit2allow -M my-httpd
# semodule -X 300 -i my-httpd.pp


Additional Information:
Source Context                system_u:system_r:httpd_t:s0
Target Context                unconfined_u:object_r:var_t:s0
Target Objects                /var/www/cache [ dir ]
Source                        httpd
Source Path                   /usr/sbin/httpd
Port                          <Unknown>
Host                          fedora
Source RPM Packages           httpd-core-2.4.62-1.fc41.x86_64
Target RPM Packages
Policy Type                   targeted
Enforcing Mode                Enforcing
Host Name                     fedora
Platform                      Linux fedora 6.11.4-301.fc41.x86_64
Alert Count                   4
First Seen                    2026-12-20 10:00:00 CET
Last Seen                     2026-12-22 10:05:00 CET
Local ID                      8e1a6c0e-4a43-4b7e-9d3f-0a5b1c2d3e4f

Raw Audit Messages
type=AVC msg=audit(1766221200.123:456): avc:  denied  {{ write }} for  pid=1234 comm="httpd" name="cache" dev="dm-0" ino=99 scontext=system_u:system_r:httpd_t:s0 tcontext=unconfined_u:object_r:var_t:s0 tclass=dir permissive=0


Hash: httpd,httpd_t,var_t,dir,write

SELinux is preventing /usr/sbin/httpd from name_connect access on the tcp_socket port 8080.

*****  Plugin catchall_boolean (89.3 confidence) suggests   {STARS}

If you want to allow httpd to can network connect
Then you must tell SELinux about this by enabling the 'httpd_can_network_connect' boolean.

Do
setsebool -P httpd_can_network_connect 1

*****  Plugin catchall (11.6 confidence) suggests   {STARS}

If you believe that httpd should be allowed name_connect access on the port 8080 tcp_socket by default.
Then you should report this as a bug.
You can generate a local policy module to allow this access.
Do
allow this access for now by executing:
# ausearch -c 'httpd' --raw | audit2allow -M my-httpd
# semodule -X 300 -i my-httpd.pp


Additional Information:
Source Context                system_u:system_r:httpd_t:s0
Target Context                system_u:object_r:http_cache_port_t:s0
Target Objects                8080 [ tcp_socket ]
Source                        httpd
Alert Count                   1
First Seen                    2026-12-21 08:15:00 CET
Last Seen                     2026-12-21 08:15:00 CET

Raw Audit Messages
type=AVC msg=audit(1766301300.000:789): avc:  denied  {{ name_connect }} for  pid=77 comm="httpd" dest=8080 scontext=system_u:system_r:httpd_t:s0 tclass=tcp_socket permissive=0


SELinux is preventing /usr/bin/app-local from using the execmem access on a process.

*****  Plugin catchall (100. confidence) suggests   {STARS}

If you believe that app-local should be allowed execmem access on processes labeled app_local_t by default.
Then you should report this as a bug.
You can generate a local policy module to allow this access.
Do
allow this access for now by executing:
# ausearch -c 'app-local' --raw | audit2allow -M my-applocal
# semodule -X 300 -i my-applocal.pp


Additional Information:
Source Context                unconfined_u:unconfined_r:app_local_t:s0
Target Context                unconfined_u:unconfined_r:app_local_t:s0
Target Objects                Unknown [ process ]
Alert Count                   1
First Seen                    2026-12-20 18:00:00 CET
Last Seen                     2026-12-20 18:00:00 CET
"""

MINIMAL_ALERT = (
    "SELinux is preventing /usr/sbin/httpd from read access on the file /srv/web/a.\n"
    f"\n*****  Plugin restorecon (99.5 confidence) suggests   {STARS}\n\n"
    "If you want to fix the label.\nDo\n# /sbin/restorecon -v /srv/web/a\n\n"
    "Additional Information:\nAlert Count                   2\n\n")

PURE_CASES = (
    "setsebool -P b 1", "# setsebool -P httpd_can_network_connect 1", "/sbin/restorecon -v '/srv/web'",
    "restorecon -R /srv/web", "semanage fcontext -a -t httpd_sys_rw_content_t '/srv/web(/.*)?'",
    "semanage port -a -t http_port_t -p tcp 8080", "setenforce 0", "audit2allow -a", "restorecon '/srv/we\ufffdb'")


class ForbiddenEnvironment(dict):
    def _fail(self, *args, **kwargs):
        raise AssertionError("environment access in a pure function")

    __getitem__ = get = __contains__ = __iter__ = keys = items = copy = _fail


def forbidden_io():
    """Patches that make any subprocess, shell, file or environment access fail the test."""
    def forbidden(*args, **kwargs):
        raise AssertionError(f"input or output in a pure function: {args}")

    stack = [patch(target, forbidden) for target in (
        "subprocess.Popen", "subprocess.run", "subprocess.call", "subprocess.check_call",
        "subprocess.check_output", "os.system", "os.popen", "os.posix_spawn", "os.execv", "os.path.isfile",
        "os.path.exists", "os.access", "os.getenv", "builtins.open", "io.open", "os.open", "os.read",
        "os.write", "os.pipe", "os.stat", "os.lstat", "os.listdir", "os.scandir", "os.remove", "os.unlink",
        "os.mkdir", "os.rename", "os.kill", "os.fork", "os.execve", "os.spawnv", "os.putenv")]
    stack.append(patch.object(os, "environ", ForbiddenEnvironment()))
    return stack


def alert_with(*suggestions, **fields):
    return {"suggestions": list(suggestions), **fields}


class AdapterAcceptTests(unittest.TestCase):
    def test_boolean_one_becomes_on_and_keeps_persistence(self):
        result = sa.adapt_suggestion("setsebool -P b 1")
        self.assertEqual(result, {
            "kind": "safe", "reason": None, "original": "setsebool -P b 1", "copyable": True,
            "fields": {"operation": "boolean", "name": "b", "value": "on", "persistent": True},
            "normalizations": [sa.NORM_VALUE]})

    def test_boolean_zero_becomes_off_without_persistence(self):
        result = sa.adapt_suggestion("setsebool b 0")
        self.assertEqual(result["fields"], {"operation": "boolean", "name": "b", "value": "off", "persistent": False})
        self.assertEqual(result["normalizations"], [sa.NORM_VALUE])

    def test_boolean_on_and_off_are_taken_as_they_are(self):
        for value in ("on", "off"):
            with self.subTest(value=value):
                result = sa.adapt_suggestion(f"setsebool -P b {value}")
                self.assertEqual(result["kind"], "safe")
                self.assertEqual(result["fields"]["value"], value)
                self.assertEqual(result["normalizations"], [])

    def test_restorecon_drops_verbose_and_unquotes_the_path(self):
        result = sa.adapt_suggestion("/sbin/restorecon -v '/srv/web'")
        self.assertEqual(result, {
            "kind": "safe", "reason": None, "original": "/sbin/restorecon -v '/srv/web'", "copyable": True,
            "fields": {"operation": "restorecon", "path": "/srv/web", "recursive": False},
            "normalizations": [sa.NORM_PROGRAM, sa.NORM_QUOTES, sa.NORM_VERBOSE]})

    def test_restorecon_flags_in_any_order_each_once(self):
        for line in ("restorecon -R /srv/web", "restorecon -R -v /srv/web", "restorecon -v -R /srv/web"):
            with self.subTest(line=line):
                result = sa.adapt_suggestion(line)
                self.assertEqual(result["kind"], "safe")
                self.assertEqual(result["fields"], {"operation": "restorecon", "path": "/srv/web", "recursive": True})
        plain = sa.adapt_suggestion("restorecon /srv/web")
        self.assertEqual(plain["fields"]["recursive"], False)
        self.assertEqual(plain["normalizations"], [])

    def test_semanage_fcontext_with_the_pattern_unquoted_and_the_path_replaced(self):
        result = sa.adapt_suggestion("/usr/sbin/semanage fcontext -a -t httpd_sys_rw_content_t '/srv/web(/.*)?'")
        self.assertEqual(result["kind"], "safe")
        self.assertEqual(result["fields"], {"operation": "fcontext", "pattern": "/srv/web(/.*)?",
                                            "type": "httpd_sys_rw_content_t"})
        self.assertEqual(result["normalizations"], [sa.NORM_PROGRAM, sa.NORM_QUOTES])

    def test_semanage_port_with_a_port_or_a_range(self):
        for port in ("8080", "8000-8100"):
            with self.subTest(port=port):
                result = sa.adapt_suggestion(f"semanage port -a -t http_port_t -p tcp {port}")
                self.assertEqual(result["fields"], {"operation": "port", "protocol": "tcp", "port": port,
                                                    "type": "http_port_t"})
        self.assertEqual(sa.adapt_suggestion("semanage port -a -t ssh_port_t -p udp 22")["fields"]["protocol"], "udp")

    def test_prefix_is_trimmed_once_and_reported(self):
        for prefix in ("# ", "$ "):
            with self.subTest(prefix=prefix):
                result = sa.adapt_suggestion(prefix + "setsebool -P b 1")
                self.assertEqual(result["kind"], "safe")
                self.assertEqual(result["normalizations"], [sa.NORM_PREFIX, sa.NORM_VALUE])
                self.assertEqual(result["original"], prefix + "setsebool -P b 1")

    def test_the_three_binary_directories_and_double_quotes(self):
        for program in ("restorecon", "/usr/sbin/restorecon", "/sbin/restorecon", "/usr/bin/restorecon"):
            with self.subTest(program=program):
                result = sa.adapt_suggestion(f'{program} "/srv/web"')
                self.assertEqual(result["kind"], "safe")
                self.assertEqual(result["fields"]["path"], "/srv/web")
                self.assertEqual(sa.NORM_PROGRAM in result["normalizations"], program != "restorecon")
                self.assertIn(sa.NORM_QUOTES, result["normalizations"])

    def test_nothing_that_is_returned_is_an_argv_or_a_program(self):
        for line in PURE_CASES[:6]:
            with self.subTest(line=line):
                result = sa.adapt_suggestion(line)
                self.assertEqual(set(result), {"kind", "fields", "normalizations", "reason", "original", "copyable"})
                self.assertEqual(result["kind"], "safe")
                for value in result["fields"].values():
                    self.assertIsInstance(value, (str, bool))
                self.assertNotIn("argv", result["fields"])
                self.assertNotIn("setsebool", result["fields"].values())
                self.assertFalse([v for v in result["fields"].values() if isinstance(v, str) and v.startswith(("/usr/", "/sbin/")) and "/" in v[1:] and v.rsplit("/", 1)[1] in ("setsebool", "restorecon", "semanage")])

    def test_length_limit_is_exactly_1024_characters(self):
        prefix = "restorecon /srv/"
        accepted = sa.adapt_suggestion(prefix + "a" * (1024 - len(prefix)))
        self.assertEqual(accepted["kind"], "safe")
        rejected = sa.adapt_suggestion(prefix + "a" * (1025 - len(prefix)))
        self.assertEqual((rejected["kind"], rejected["reason"], rejected["fields"]), ("advanced", sa.REASON_TOO_LONG, None))

    def test_every_call_returns_a_new_object(self):
        first = sa.adapt_suggestion("restorecon -v /srv/web")
        first["normalizations"].append("x")
        first["fields"]["path"] = "/etc"
        self.assertEqual(sa.adapt_suggestion("restorecon -v /srv/web")["fields"]["path"], "/srv/web")
        self.assertEqual(sa.adapt_suggestion("restorecon -v /srv/web")["normalizations"], [sa.NORM_VERBOSE])


class AdapterRejectTests(unittest.TestCase):
    def reject(self, line, reason):
        result = sa.adapt_suggestion(line)
        self.assertEqual(result["kind"], "advanced", repr(line))
        self.assertEqual(result["reason"], reason, repr(line))
        self.assertIsNone(result["fields"], repr(line))
        self.assertEqual(result["normalizations"], [], repr(line))
        self.assertIn(result["reason"], sa.REASON_KEYS)
        return result

    def test_rule_1_single_command_without_control_characters(self):
        for line in ("setsebool b 1\nrestorecon /srv/web", "restorecon /srv/web\n", "restorecon /srv/web \\\n",
                     "restorecon\t/srv/web", "\x1b[1mrestorecon /srv/web", "restorecon /srv/we\x00b",
                     "restorecon /srv/web\r", "restorecon /srv/\u202eweb", "restorecon /srv/\u200bweb",
                     "restorecon /srv/we\ufffdb", "restorecon /srv/we\x7fb", "restorecon /srv/we\x9bb"):
            with self.subTest(line=line):
                self.reject(line, sa.REASON_CONTROL)

    def test_rule_1_more_than_1024_characters(self):
        long_line = "setsebool -P b " + "1" * 1024
        self.assertGreater(len(long_line), 1024)
        self.reject(long_line, sa.REASON_TOO_LONG)
        self.reject("# " + "restorecon /srv/" + "a" * 1010, sa.REASON_TOO_LONG)

    def test_rule_1_only_one_prefix_and_no_other_trimming(self):
        self.reject("# # setsebool b 1", sa.REASON_SYNTAX)
        self.reject("# $ setsebool b 1", sa.REASON_SHELL)
        self.reject("#setsebool b 1", sa.REASON_SYNTAX)
        self.reject("$setsebool b 1", sa.REASON_SHELL)
        self.reject(" setsebool b 1", sa.REASON_SYNTAX)
        self.reject("#  setsebool b 1", sa.REASON_SYNTAX)
        self.reject("setsebool b 1 ", sa.REASON_SYNTAX)
        self.reject("", sa.REASON_SYNTAX)
        self.reject("# ", sa.REASON_SYNTAX)

    def test_rule_2_single_space_between_arguments(self):
        self.reject("setsebool  b 1", sa.REASON_SYNTAX)
        self.reject("setsebool b  1", sa.REASON_SYNTAX)
        self.reject("restorecon  /srv/web", sa.REASON_SYNTAX)

    def test_rule_2_quotes_must_open_and_close_the_whole_argument(self):
        self.reject("restorecon '/srv/web", sa.REASON_QUOTES)
        self.reject('restorecon "/srv/web', sa.REASON_QUOTES)
        self.reject("restorecon '/srv/we\"b'", sa.REASON_QUOTES)
        self.reject("restorecon \"/srv/we'b\"", sa.REASON_QUOTES)
        self.reject("restorecon '/srv/web'x", sa.REASON_QUOTES)
        self.reject("restorecon x'/srv/web'", sa.REASON_QUOTES)
        self.reject("restorecon /srv/we'b'", sa.REASON_QUOTES)
        self.reject("restorecon '/srv/web''/srv/a'", sa.REASON_QUOTES)
        self.reject("restorecon '/srv/web' '", sa.REASON_QUOTES)
        self.reject("restorecon ''", sa.REASON_SYNTAX)

    def test_rule_2_no_expansions_inside_quotes(self):
        for line in ("restorecon '$(id)'", "restorecon \"$HOME\"", "restorecon '/srv/`id`'", "restorecon '/srv/a\\b'",
                     "restorecon \"/srv/${x}\"", "setsebool b '$(id)'"):
            with self.subTest(line=line):
                self.reject(line, sa.REASON_SHELL)

    def test_rule_2_shell_operators_outside_quotes(self):
        for line in ("restorecon /srv/web; id", "restorecon /srv/web | cat", "restorecon /srv/web && id",
                     "restorecon /srv/web & id", "restorecon /srv/web > /tmp/x", "restorecon /srv/web < /tmp/x",
                     "restorecon (/srv/web)", "restorecon /srv/*", "restorecon /srv/?", "restorecon $HOME",
                     "restorecon $(id)", "restorecon `id`", "restorecon /srv/\\web", "restorecon /srv/web;",
                     "setsebool b 1;", "setsebool b 1|", "restorecon /srv/web || id", "restorecon /srv/web 2>&1"):
            with self.subTest(line=line):
                self.reject(line, sa.REASON_SHELL)

    def test_rule_2_characters_outside_the_closed_set(self):
        for line in ("restorecon /srv/wébo", "restorecon /srv/web#", "restorecon /srv/{a,b}", "restorecon /srv/a,b",
                     "restorecon /srv/[a]", "restorecon /srv/a!", "restorecon ~/x", "restorecon /srv/a%", "~/restorecon /srv/web"):
            with self.subTest(line=line):
                self.reject(line, sa.REASON_SYNTAX)

    def test_rule_3_only_the_exact_programs_and_directories(self):
        for line in ("/tmp/semanage fcontext -a -t httpd_sys_content_t '/srv/web'", "./restorecon /srv/web",  # noqa: S108 - rejected program path, never run
                     "Setsebool b 1", "SETSEBOOL b 1", "/usr/local/sbin/restorecon /srv/web",
                     "/bin/restorecon /srv/web", "/usr/sbin/audit2allow -a", "audit2allow -a",
                     "semodule -i my-httpd.pp", "/usr/sbin/semodule -i x.pp", "sudo restorecon /srv/web",
                     "/usr/sbin/../sbin/restorecon /srv/web", "/usr/sbin/restorecon2 /srv/web", "//sbin/restorecon /x",
                     "/sbin/ restorecon /srv/web", "ausearch -c 'httpd' --raw", "restorecon.sh /srv/web", "-P b 1"):
            with self.subTest(line=line):
                self.reject(line, sa.REASON_PROGRAM)

    def test_rule_4_boolean_values_and_form(self):
        for line in ("setsebool -P b true", "setsebool b yes", "setsebool b ON", "setsebool b On", "setsebool b 2",
                     "setsebool b 01", "setsebool b -1", "setsebool b '1 '", "setsebool b 1x"):
            with self.subTest(line=line):
                self.reject(line, sa.REASON_VALUE)
        for line in ("setsebool -P -P b 1", "setsebool -P b 1 -P", "setsebool b 1 -P", "setsebool b=1", "setsebool -P b=1",
                     "setsebool -P b=x 1", "setsebool b c 1 d 0", "setsebool b 1 c 0", "setsebool b", "setsebool",
                     "setsebool -P", "setsebool -N 1", "setsebool -P -N 1", "setsebool --help 1", "setsebool -P b 1 1",
                     "setsebool -a b 1"):
            with self.subTest(line=line):
                self.reject(line, sa.REASON_ARGUMENTS)

    def test_rule_5_restorecon_flags_and_single_path(self):
        for line in ("restorecon -Rv /srv/web", "restorecon -vR /srv/web", "restorecon -F /srv/web",
                     "restorecon -i /srv/web", "restorecon -n /srv/web", "restorecon -v -v /srv/web",
                     "restorecon -R -R /srv/web", "restorecon -R -F /srv/web", "restorecon -v", "restorecon -R",
                     "restorecon", "restorecon /srv/web /srv/b", "restorecon /srv/web -R", "restorecon -- /srv/web",
                     "restorecon -r /srv/web", "restorecon - /srv/web"):
            with self.subTest(line=line):
                self.reject(line, sa.REASON_ARGUMENTS)

    def test_rule_6_only_fcontext_add_with_type_in_that_order(self):
        for line in ("semanage fcontext -d '/srv/web'", "semanage fcontext -m -t httpd_sys_content_t '/srv/web'",
                     "semanage fcontext -D", "semanage fcontext -e /srv /mnt", "semanage fcontext -l",
                     "semanage fcontext -a -t httpd_sys_content_t", "semanage fcontext -t httpd_sys_content_t -a '/srv/web'",
                     "semanage fcontext -a '/srv/web' -t httpd_sys_content_t",
                     "semanage fcontext -a -t httpd_sys_content_t '/srv/web' extra",
                     "semanage fcontext -a -a -t httpd_sys_content_t '/srv/web'", "semanage fcontext",
                     "semanage fcontext -a -f f -t httpd_sys_content_t '/srv/web'", "semanage login -l", "semanage",
                     "semanage -a fcontext -t httpd_sys_content_t '/srv/web'", "semanage boolean -m --on b"):
            with self.subTest(line=line):
                self.reject(line, sa.REASON_ARGUMENTS)

    def test_rule_6_placeholders_and_odd_types_are_not_types(self):
        for line in ("semanage fcontext -a -t FILE_TYPE '/var/www/cache'", "# semanage fcontext -a -t FILE_TYPE '/var/www/cache'",
                     "semanage fcontext -a -t SOME_TYPE_T '/srv/web'"):
            with self.subTest(line=line):
                self.reject(line, sa.REASON_PLACEHOLDER)
        for line in ("semanage fcontext -a -t httpd '/srv/web'", "semanage fcontext -a -t Httpd_t '/srv/web'",
                     "semanage fcontext -a -t httpd_t:s0 '/srv/web'", "semanage fcontext -a -t _t '/srv/web'",
                     "semanage fcontext -a -t 1http_t '/srv/web'"):
            with self.subTest(line=line):
                self.reject(line, sa.REASON_ARGUMENTS)
        self.reject("semanage fcontext -a -t httpd_sys_content_t,httpd_cache_t '/srv/web'", sa.REASON_SYNTAX)

    def test_rule_7_port_form_markers_and_lists(self):
        self.reject("semanage port -a -t PORT_TYPE -p tcp 8080", sa.REASON_PLACEHOLDER)
        self.reject("semanage port -a -t http_port_t,ssh_port_t -p tcp 8080", sa.REASON_SYNTAX)
        self.reject("semanage port -a -t http_port_t -p tcp 8080,8081", sa.REASON_SYNTAX)
        for line in ("semanage port -a -t http_port_t -p sctp 8080", "semanage port -a -t http_port_t -p TCP 8080",
                     "semanage port -a -t http_port_t -p tcp PORT_NUMBER", "semanage port -a -t http_port_t -p tcp 80a",
                     "semanage port -a -t http_port_t -p tcp 123456", "semanage port -a -t http_port_t -p tcp -80",
                     "semanage port -a -t http_port_t -p tcp 1-2-3", "semanage port -a -t http_port_t -p tcp",
                     "semanage port -a -p tcp -t http_port_t 8080", "semanage port -d -p tcp 8080",
                     "semanage port -d -t http_port_t -p tcp 8080", "semanage port -l",
                     "semanage port -a -t http_port_t -p tcp 8080 extra", "semanage port -m -t http_port_t -p tcp 8080",
                     "semanage port -a -t http_port_t tcp 8080", "semanage port", "semanage port -a -t http_port_t -p tcp 8080 -p udp 90"):
            with self.subTest(line=line):
                self.reject(line, sa.REASON_ARGUMENTS)

    def test_rule_9_setenforce_is_discarded_everywhere(self):
        for line in ("setenforce 0", "setenforce 1", "# setenforce 0", "$ setenforce 1", "setenforce Permissive",
                     "setenforce", "/usr/sbin/setenforce 0", "/sbin/setenforce 1", "setenforce 0 && restorecon /srv/web",
                     "restorecon /srv/web; setenforce 0", "echo 0 | setenforce 0", "set\x00enforce 0", "SETENFORCE 0",
                     "setenforce 0\nrestorecon /srv/web", "sudo setenforce 0", "set\u200benforce 0", "setenforce " + "0" * 2000):
            with self.subTest(line=line):
                result = sa.adapt_suggestion(line)
                self.assertEqual(result, {"kind": "discarded", "fields": None, "normalizations": [],
                                          "reason": sa.REASON_DISCARDED, "original": "", "copyable": False})

    def test_only_a_command_shown_as_written_can_be_copied(self):
        for line in ("restorecon -v /srv/web", "# ausearch -c httpd --raw | audit2allow -M my"):
            with self.subTest(line=line):
                self.assertIs(sa.adapt_suggestion(line)["copyable"], True)
        for line in ("rm /srv/a\u200bb", "rm /srv/a\ufffdb", "rm /srv/" + "a" * sa.MAX_LINE_CHARS,
                     "# echo \\ restorecon /srv/web", "restorecon /srv/web \\"):
            with self.subTest(line=line[:40]):
                self.assertIs(sa.adapt_suggestion(line)["copyable"], False)

    def test_rule_9_everything_else_is_read_only_text(self):
        for line, reason in (
                ("ausearch -c 'httpd' --raw | audit2allow -M my-httpd", sa.REASON_SHELL),
                ("# semodule -X 300 -i my-httpd.pp", sa.REASON_PROGRAM),
                ("semodule -i my-httpd.pp", sa.REASON_PROGRAM),
                ("audit2allow -a > my.te", sa.REASON_SHELL),
                ("restorecon /srv/web && setsebool b 1", sa.REASON_SHELL),
                ("restorecon /srv/web ; setsebool b 1", sa.REASON_SHELL),
                ("restorecon /srv/web setsebool b 1", sa.REASON_ARGUMENTS),
                ("setsebool b 1 restorecon /srv/web", sa.REASON_ARGUMENTS),
                ("setsebool -P b $(id)", sa.REASON_SHELL)):
            with self.subTest(line=line):
                result = self.reject(line, reason)
                self.assertEqual(result["original"], line)

    def test_not_a_string_is_invalid_and_never_an_exception(self):
        class Text(str):
            pass

        for value in (None, 5, 1.5, b"setsebool b 1", ["setsebool"], {"a": 1}, Text("setsebool b 1")):
            with self.subTest(value=value):
                result = self.reject(value, sa.REASON_INVALID)
                self.assertEqual(result["original"], "")

    def test_original_for_display_has_no_control_or_invisible_characters(self):
        result = sa.adapt_suggestion("restorecon \x1b[31m/srv/we\x00b\u202e\x07")
        self.assertEqual(result["kind"], "advanced")
        for character in result["original"]:
            self.assertFalse(ord(character) < 32 or 127 <= ord(character) <= 159 or character == "\u202e")
        self.assertLessEqual(len(sa.adapt_suggestion("a" * 100000)["original"]), sa.MAX_LINE_CHARS)

    def test_the_adapter_never_raises_and_only_safe_has_fields(self):
        generator = random.Random(20260521)  # noqa: S311 - fixed seed, deterministic test
        pieces = ["setsebool", "restorecon", "semanage", "fcontext", "port", "-a", "-t", "-p", "-P", "-R", "-v", "1", "0",
                  "on", "tcp", "'", '"', " ", "  ", "$", "`", "\\", ";", "|", "/srv/web", "'/srv/web(/.*)?'", "# ", "$ ",
                  "b", "http_port_t", "8080", "\n", "\x00", "é", "\ufffd", "/sbin/", "=", "(", ")", "*"]
        for _ in range(3000):
            line = "".join(generator.choice(pieces) for _ in range(generator.randint(0, 14)))
            with self.subTest(line=line):
                result = sa.adapt_suggestion(line)
                self.assertIn(result["kind"], sa.KINDS)
                self.assertEqual(result["fields"] is not None, result["kind"] == "safe")
                self.assertEqual(result["reason"] is None, result["kind"] == "safe")
                if result["reason"] is not None:
                    self.assertIn(result["reason"], sa.REASON_KEYS)
                for key in result["normalizations"]:
                    self.assertIn(key, sa.NORMALIZATION_KEYS)


class ParserTests(unittest.TestCase):
    def test_three_alerts_from_sealert_output(self):
        result = sa.parse_sealert_output(SEALERT_THREE)
        self.assertEqual((result["ok"], result["status"], result["messageKey"], result["total"], result["truncated"]),
                         (True, "ok", "", 3, False))
        self.assertEqual(len(result["alerts"]), 3)
        first, second, third = result["alerts"]
        self.assertEqual(first, {
            "id": 0, "source": "/usr/sbin/httpd", "permission": "write", "class": "directory",
            "target": "/var/www/cache", "count": 4, "firstSeen": "2026-12-20 10:00:00 CET",
            "lastSeen": "2026-12-22 10:05:00 CET", "plugin": "catchall_labels", "confidence": 83.8,
            "suggestions": ["# semanage fcontext -a -t FILE_TYPE '/var/www/cache'", "restorecon -v '/var/www/cache'",
                            "# ausearch -c 'httpd' --raw | audit2allow -M my-httpd", "# semodule -X 300 -i my-httpd.pp"],
            "advice": "If you want to allow httpd to have write access on the cache directory "
                      "Then you need to change the label on /var/www/cache",
            "labelRule": True})
        self.assertEqual(second["id"], 1)
        self.assertEqual((second["permission"], second["class"], second["target"]), ("name_connect", "tcp_socket", "port 8080"))
        self.assertEqual((second["plugin"], second["confidence"], second["count"]), ("catchall_boolean", 89.3, 1))
        self.assertEqual(second["suggestions"][0], "setsebool -P httpd_can_network_connect 1")
        self.assertEqual(second["suggestions"][1:], ["# ausearch -c 'httpd' --raw | audit2allow -M my-httpd",
                                                     "# semodule -X 300 -i my-httpd.pp"])
        self.assertTrue(second["advice"].startswith("If you want to allow httpd to can network connect Then you must tell"))
        self.assertEqual((third["id"], third["source"], third["permission"], third["class"]),
                         (2, "/usr/bin/app-local", "execmem", "process"))
        self.assertEqual((third["target"], third["plugin"], third["confidence"]), ("Unknown", "catchall", 100.0))
        self.assertEqual(third["suggestions"], ["# ausearch -c 'app-local' --raw | audit2allow -M my-applocal",
                                                "# semodule -X 300 -i my-applocal.pp"])

    def test_the_input_is_not_changed_and_the_answer_is_independent(self):
        text = SEALERT_THREE
        first = sa.parse_sealert_output(text)
        self.assertEqual(text, SEALERT_THREE)
        first["alerts"][0]["suggestions"].append("x")
        self.assertEqual(sa.parse_sealert_output(text)["alerts"][0]["suggestions"][-1], "# semodule -X 300 -i my-httpd.pp")

    def test_alert_without_plugin_and_unknown_fields(self):
        result = sa.parse_sealert_output("SELinux is preventing /usr/bin/x from read access on the file /srv/web/a.\n")
        self.assertTrue(result["ok"])
        alert = result["alerts"][0]
        self.assertEqual((alert["plugin"], alert["confidence"], alert["suggestions"], alert["advice"], alert["count"],
                          alert["firstSeen"], alert["lastSeen"]), (None, None, [], "", None, None, None))

    def test_minimal_alert_with_the_short_count_label(self):
        alert = sa.parse_sealert_output(MINIMAL_ALERT.replace("Alert Count ", "Count       "))["alerts"][0]
        self.assertEqual((alert["count"], alert["plugin"], alert["confidence"], alert["suggestions"]),
                         (2, "restorecon", 99.5, ["# /sbin/restorecon -v /srv/web/a"]))

    def test_count_is_a_bounded_int(self):
        for count, expected in (("0", 0), ("7", 7), ("9" * 50, sa.MAX_COUNT), ("1" * 9, 111111111),
                                ("1" * 10, sa.MAX_COUNT), ("-3", None), ("4x", None), ("٣", None), ("1.5", None)):
            with self.subTest(count=count):
                text = MINIMAL_ALERT.replace("2\n", count + "\n")
                self.assertEqual(sa.parse_sealert_output(text)["alerts"][0]["count"], expected)

    def test_confidence_is_a_float_from_zero_to_one_hundred_or_none(self):
        for shown, expected in (("0", 0.0), ("100", 100.0), ("99.5", 99.5), ("100.5", None), ("150", None), ("7.125", 7.125)):
            with self.subTest(shown=shown):
                text = MINIMAL_ALERT.replace("99.5", shown)
                self.assertEqual(sa.parse_sealert_output(text)["alerts"][0]["confidence"], expected)
        odd = MINIMAL_ALERT.replace("(99.5 confidence)", "(very confidence)")
        self.assertIsNone(sa.parse_sealert_output(odd)["alerts"][0]["plugin"])

    def test_the_most_confident_block_gives_plugin_confidence_and_advice(self):
        text = SEALERT_THREE.replace("(89.3 confidence)", "(5.0 confidence)")
        second = sa.parse_sealert_output(text)["alerts"][1]
        self.assertEqual((second["plugin"], second["confidence"]), ("catchall", 11.6))
        self.assertTrue(second["advice"].startswith("If you believe that httpd"))
        self.assertEqual(second["suggestions"][0], "setsebool -P httpd_can_network_connect 1")

    def test_unprefixed_lines_are_commands_only_after_do_or_execute(self):
        text = ("SELinux is preventing /usr/bin/x from read access on the file /srv/a.\n"
                f"*****  Plugin p (50.0 confidence) suggests   {STARS}\n"
                "restorecon -v '/srv/before'\nrun the following\nDo\nwhere you are\n/srv/a default label\n"
                "setsebool -P b 1\nThen execute:\nrestorecon -v '/srv/a'\n")
        alert = sa.parse_sealert_output(text)["alerts"][0]
        self.assertEqual(alert["suggestions"], ["setsebool -P b 1", "restorecon -v '/srv/a'"])
        self.assertEqual(alert["advice"], "restorecon -v '/srv/before' run the following")

    def test_suggestions_are_limited_to_twenty_and_deduplicated(self):
        lines = "".join(f"# restorecon /srv/w{number}\n" for number in range(30))
        text = ("SELinux is preventing /usr/bin/x from read access on the file /srv/a.\n"
                f"*****  Plugin p (50.0 confidence) suggests   {STARS}\nDo\n" + lines + "# restorecon /srv/w0\n")
        suggestions = sa.parse_sealert_output(text)["alerts"][0]["suggestions"]
        self.assertEqual(len(suggestions), sa.MAX_SUGGESTIONS)
        self.assertEqual(suggestions[:2], ["# restorecon /srv/w0", "# restorecon /srv/w1"])
        repeated = ("SELinux is preventing /usr/bin/x from read access on the file /srv/a.\n"
                    f"*****  Plugin p (50.0 confidence) suggests   {STARS}\n" + "# restorecon /srv/w\n" * 5)
        self.assertEqual(sa.parse_sealert_output(repeated)["alerts"][0]["suggestions"], ["# restorecon /srv/w"])

    def test_a_cut_output_drops_only_the_open_alert_and_is_truncated(self):
        one = ("SELinux is preventing /usr/bin/x from read access on the file /srv/a.\n\n"
               "Additional Information:\nAlert Count   3\n\n")
        whole = sa.parse_sealert_output(one * 3)
        self.assertEqual((whole["total"], whole["truncated"]), (3, False))
        cut = sa.parse_sealert_output(one * 3, cut=True)
        self.assertEqual((cut["ok"], cut["total"], cut["truncated"], cut["messageKey"]), (True, 2, True, sa.MORE_ALERTS))
        self.assertEqual([alert["id"] for alert in cut["alerts"]], [0, 1])
        self.assertEqual(cut["alerts"][1]["count"], 3)
        # A last header that cannot be read opens no alert: the one before it was complete.
        broken = sa.parse_sealert_output(one * 2 + "SELinux is preventing /usr/bin/x\n", cut=True)
        self.assertEqual((broken["total"], broken["truncated"]), (2, True))
        # With no complete alert left, or nothing readable, the answer is the too-large error.
        for text in (one, one[:20], "x" * 50):
            with self.subTest(text=text[:10]):
                lone = sa.parse_sealert_output(text, cut=True)
                self.assertEqual((lone["ok"], lone["messageKey"], lone["alerts"]), (False, sa.INPUT_TOO_LARGE, []))
        self.assertEqual(sa.parse_sealert_output("", cut=True)["messageKey"], sa.INPUT_TOO_LARGE)

    def test_the_two_hundred_and_first_alert_truncates(self):
        one = "SELinux is preventing /usr/bin/x from read access on the file /srv/a.\n\n"
        exact = sa.parse_sealert_output(one * sa.MAX_ALERTS)
        self.assertEqual((exact["ok"], exact["total"], exact["truncated"], exact["messageKey"]), (True, 200, False, ""))
        over = sa.parse_sealert_output(one * (sa.MAX_ALERTS + 1))
        self.assertEqual((over["ok"], over["status"], over["total"], over["truncated"], over["messageKey"]),
                         (True, "ok", 200, True, sa.MORE_ALERTS))
        self.assertEqual([alert["id"] for alert in over["alerts"]], list(range(200)))
        many = sa.parse_sealert_output(one * 5000)
        self.assertEqual((many["total"], many["truncated"]), (200, True))

    def test_alerts_are_newest_first_and_the_oldest_are_trimmed(self):
        def alert(name, seen):
            line = f"Last Seen                     {seen}\n" if seen else ""
            return (f"SELinux is preventing /usr/bin/{name} from read access on the file /srv/a.\n\n"
                    f"Additional Information:\n{line}\n")

        text = (alert("old", "2026-12-20 10:05:00 CET") + alert("none", None)
                + alert("new", "2026-12-21 08:15:00 CET") + alert("mid", "2026-12-20 18:00:00 CET"))
        result = sa.parse_sealert_output(text)
        self.assertEqual([item["source"] for item in result["alerts"]],
                         ["/usr/bin/new", "/usr/bin/mid", "/usr/bin/old", "/usr/bin/none"])
        self.assertEqual([item["id"] for item in result["alerts"]], [0, 1, 2, 3])
        self.assertFalse(result["truncated"])
        # Past the limit the newest are kept, wherever sealert listed them.
        old = alert("old", "2026-01-01 00:00:00 CET") * sa.MAX_ALERTS
        newest = alert("new", "2026-12-21 08:15:00 CET")
        over = sa.parse_sealert_output(old + newest)
        self.assertEqual((over["total"], over["truncated"], over["messageKey"]), (200, True, sa.MORE_ALERTS))
        self.assertEqual(over["alerts"][0]["source"], "/usr/bin/new")
        self.assertEqual([item["id"] for item in over["alerts"]], list(range(200)))
        self.assertEqual(sum(item["source"] == "/usr/bin/old" for item in over["alerts"]), 199)
        # Without dates the order of sealert is kept.
        plain = "".join(alert(f"n{index}", None) for index in range(sa.MAX_ALERTS + 1))
        kept = sa.parse_sealert_output(plain)["alerts"]
        self.assertEqual((kept[0]["source"], kept[-1]["source"]), ("/usr/bin/n0", "/usr/bin/n199"))

    @staticmethod
    def seen_alert(name, seen, before=""):
        """An alert whose `Last Seen` is `seen`; `before` is text of the fields in front of it."""
        return (f"SELinux is preventing /usr/bin/{name} from read access on the file /srv/a.\n\n"
                f"Additional Information:\n{before}Alert Count                   4\n"
                f"Last Seen                     {seen}\nLocal ID                      x\n\nRaw Audit Messages\n\n")

    @staticmethod
    def sources(result):
        return [item["source"].rsplit("/", 1)[-1] for item in result["alerts"]]

    def test_equal_dates_keep_the_order_of_sealert(self):
        text = "".join(self.seen_alert(name, seen) for name, seen in (
            ("a", "2026-12-20 10:00:00 CET"), ("b", "2026-12-21 10:00:00 CET"), ("c", "2026-12-20 10:00:00 CET"),
            ("d", "2026-12-21 10:00:00 CET"), ("e", "2026-12-20 10:00:00 CET")))
        self.assertEqual(self.sources(sa.parse_sealert_output(text)), ["b", "d", "a", "c", "e"])
        # Past the limit the later ones of the same date are the ones dropped.
        same = "".join(self.seen_alert(f"n{number}", "2026-12-20 10:00:00 CET") for number in range(sa.MAX_ALERTS + 2))
        kept = self.sources(sa.parse_sealert_output(same))
        self.assertEqual((kept[0], kept[-1], len(kept)), ("n0", f"n{sa.MAX_ALERTS - 1}", sa.MAX_ALERTS))

    def test_a_cut_output_is_also_newest_first_and_drops_the_open_alert(self):
        text = "".join(self.seen_alert(name, seen) for name, seen in (
            ("old", "2026-12-20 10:00:00 CET"), ("new", "2026-12-22 10:00:00 CET"), ("mid", "2026-12-21 10:00:00 CET")))
        text += self.seen_alert("open", "2026-12-23 10:00:00 CET")[:90]
        result = sa.parse_sealert_output(text, cut=True)
        self.assertEqual(self.sources(result), ["new", "mid", "old"])
        self.assertEqual([item["id"] for item in result["alerts"]], [0, 1, 2])
        self.assertEqual((result["truncated"], result["messageKey"]), (True, sa.MORE_ALERTS))
        # The newest ones after what the first 200 held are read too.
        old = self.seen_alert("old", "2026-01-01 00:00:00 CET") * sa.MAX_ALERTS
        later = sa.parse_sealert_output(old + self.seen_alert("new", "2026-12-22 10:00:00 CET")
                                        + self.seen_alert("open", "2026-12-23 10:00:00 CET")[:90], cut=True)
        self.assertEqual((later["total"], self.sources(later)[0]), (sa.MAX_ALERTS, "new"))

    def test_the_repeated_hour_of_the_autumn_is_ordered_by_its_zone(self):
        zone = os.environ.get("TZ")
        os.environ["TZ"] = "CET-1CEST,M3.5.0,M10.5.0/3"  # Central Europe, with no zone database
        time.tzset()
        self.addCleanup(self.restore_zone, zone)
        self.assertEqual(time.tzname, ("CET", "CEST"))
        summer, winter = "2026-10-25 02:50:00 CEST", "2026-10-25 02:10:00 CET"  # 00:50 and 01:10 UTC
        for first, second in ((summer, winter), (winter, summer)):
            with self.subTest(sealert_lists_first=first[-4:]):
                text = self.seen_alert("a", first) + self.seen_alert("b", second)
                result = sa.parse_sealert_output(text)
                self.assertEqual([item["lastSeen"] for item in result["alerts"]], [winter, summer])
        # An unknown zone name does not break the order of what has a known one.
        text = self.seen_alert("a", "2026-10-25 04:00:00 XYZ") + self.seen_alert("b", "2026-10-25 02:10:00 CET")
        self.assertEqual(self.sources(sa.parse_sealert_output(text)), ["a", "b"])

    @staticmethod
    def restore_zone(zone):
        if zone is None:
            os.environ.pop("TZ", None)
        else:
            os.environ["TZ"] = zone
        time.tzset()

    def test_a_date_that_is_not_real_is_unreadable_and_goes_last(self):
        texts = ("2026-99-99 99:99:99", "2026-99-99 99:99:99 CET", "2026-02-30 10:00:00 CET",
                 "2026-12-21 24:00:00 CET", "0000-01-01 00:00:00 CET", "2026-12-21", "tomorrow")
        for bad in texts:
            with self.subTest(bad=bad):
                text = (self.seen_alert("bad", bad) + self.seen_alert("old", "2026-01-01 00:00:00 CET")
                        + self.seen_alert("new", "2026-12-21 08:00:00 CET"))
                result = sa.parse_sealert_output(text)
                self.assertEqual(self.sources(result), ["new", "old", "bad"])
                self.assertEqual(result["alerts"][2]["lastSeen"], bad)
        two = self.seen_alert("x", "2026-99-99 99:99:99") + self.seen_alert("y", "no")
        self.assertEqual(self.sources(sa.parse_sealert_output(two)), ["x", "y"])

    def test_a_zone_without_summer_time_and_the_t_separator_are_ordered(self):
        zone = os.environ.get("TZ")
        os.environ["TZ"] = "UTC0"  # one name for both: the zone equals the summer and the winter name
        time.tzset()
        self.addCleanup(self.restore_zone, zone)
        self.assertEqual(time.tzname, ("UTC", "UTC"))
        for separator in (" ", "T"):
            with self.subTest(separator=separator):
                text = "".join(self.seen_alert(name, f"2026-12-{day}{separator}10:00:00 UTC")
                               for name, day in (("a", "20"), ("b", "22"), ("c", "21")))
                self.assertEqual(self.sources(sa.parse_sealert_output(text)), ["b", "c", "a"])
        # Both separators, and a date without a zone name, in one output.
        text = (self.seen_alert("a", "2026-12-20 10:00:00 UTC") + self.seen_alert("b", "2026-12-21T10:00:00 UTC")
                + self.seen_alert("c", "2026-12-20T23:00:00") + self.seen_alert("d", "2026-12-22 01:00:00 XYZ"))
        self.assertEqual(self.sources(sa.parse_sealert_output(text)), ["d", "b", "c", "a"])
        # The same moment in both separators keeps the order of sealert.
        same = self.seen_alert("a", "2026-12-20T10:00:00 UTC") + self.seen_alert("b", "2026-12-20 10:00:00 UTC")
        self.assertEqual(self.sources(sa.parse_sealert_output(same)), ["a", "b"])

    def test_a_long_output_is_read_in_bounded_time_and_memory(self):
        head = "SELinux is preventing /usr/bin/x from read access on the file /srv/a.\n\n"
        plugin = "*****  Plugin catchall (1.0 confidence) suggests   **********\n\n"
        # Lines that are very short, empty or continued by a backslash, before and inside a plugin
        # block: nothing may be kept per line (a list of 400 000 lines takes 3 MiB even when they are all
        # empty, and 20 MiB or more when they have text; the peak of this parser is about 0.1 to 0.3 MiB).
        shapes = {"empty": (head, "\n"), "short": (head, "ab\n"), "continued": (head, "x\\\n"),
                  "continued_in_plugin": (head + plugin, "x\\\n"), "short_in_plugin": (head + plugin, "ab\n")}
        for name, (start, line) in shapes.items():
            with self.subTest(shape=name):
                text = start + line * 400_000
                began = time.perf_counter()
                result = sa.parse_sealert_output(text)
                self.assertLess(time.perf_counter() - began, 10)
                self.assertEqual((result["ok"], result["total"]), (True, 1))
                tracemalloc.start()
                try:
                    sa.parse_sealert_output(text)
                    peak = tracemalloc.get_traced_memory()[1]
                finally:
                    tracemalloc.stop()
                self.assertLess(peak, 1024 * 1024)

    def test_the_longest_output_is_read_inside_the_budget_of_the_listing(self):
        # The worst parse is the maximum of the shortest lines (about 3.8 s here). With 60 s of
        # `sealert`, up to 10 s of `getsebool` and the 10 s allowed here (60+10+10=80 s) it stays
        # inside the 90 s window of the shell.
        head = "SELinux is preventing /usr/bin/x from read access on the file /srv/a.\n\n"
        text = head + "a\n" * ((sa.MAX_INPUT_CHARS - len(head)) // 2)
        self.assertLessEqual(len(text), sa.MAX_INPUT_CHARS)
        began = time.perf_counter()
        result = sa.parse_sealert_output(text)
        self.assertLess(time.perf_counter() - began, 10)
        self.assertEqual((result["ok"], result["total"]), (True, 1))

    def test_the_lines_and_the_search_of_a_split_word_do_not_depend_on_how_the_text_is_cut(self):
        for text in ("", "\n", "a", "a\n", "\na", "a\n\nb\n", "a\r\nb", "\n\n"):
            self.assertEqual(list(sa._lines(text)), text.split("\n"), text)

        def reference(word, text):  # the search on the whole text, as it was before it was split in pieces
            compact = re.sub(r"[^a-z0-9\x1b\x80-\x9f]+", "", text.casefold())
            if not re.search(r"[\x1b\x80-\x9f]", compact):
                return word in compact
            masks = {}
            for position, letter in enumerate(word):
                masks[letter] = masks.get(letter, 0) | 1 << position
            matched = waiting = 0
            for character in compact:
                if character.isalnum():
                    matched = ((matched | waiting) << 1 | 1) & masks.get(character, 0)
                    if matched & 1 << (len(word) - 1):
                        return True
                else:
                    matched, waiting = 0, waiting | matched
            return False

        rng = random.Random(466)  # noqa: S311 - fixed seed, deterministic test
        noise = ["\x1b[1;2m", "\x9b3", "zz", " ", "\\", "-", "\x1b", "FC", "t", "f", "Ext"]
        found = 0
        for _ in range(4000):
            word = "fcontext"
            cuts = sorted(rng.sample(range(1, len(word)), rng.randint(0, 4)))
            pieces = [word[start:end] for start, end in zip([0, *cuts], [*cuts, len(word)])]
            for _ in range(rng.randint(0, 3)):
                pieces.insert(rng.randint(0, len(pieces)), rng.choice(noise))
            text = "".join(pieces)
            spotter = sa._Spotter("fcontext")
            for piece in pieces:
                spotter.feed(piece)
            self.assertEqual(spotter.found, reference("fcontext", text), pieces)
            self.assertEqual(sa._mentions("fcontext", text), reference("fcontext", text), pieces)
            found += spotter.found
        self.assertGreater(found, 500)  # the cases are not all the same answer
        self.assertLess(found, 3500)

    def test_a_field_with_a_line_break_cannot_put_its_own_dates_in_front_of_the_real_ones(self):
        fake = ("Target Objects                /srv/x\n"
                "Alert Count                   999\nFirst Seen                    2099-01-01 00:00:00 CET\n"
                "Last Seen                     2099-01-01 00:00:00 CET\n")
        with_title = ("Target Objects                /srv/x\nRaw Audit Messages\n"
                      "Last Seen                     2099-01-01 00:00:00 CET\n")
        for name, before in (("fields", fake), ("title", with_title)):
            with self.subTest(name=name):
                text = (self.seen_alert("a", "2026-12-20 10:00:00 CET", before)
                        + self.seen_alert("b", "2026-12-21 10:00:00 CET"))
                result = sa.parse_sealert_output(text)
                self.assertEqual(self.sources(result), ["b", "a"])
                self.assertEqual((result["alerts"][1]["lastSeen"], result["alerts"][1]["count"]),
                                 ("2026-12-20 10:00:00 CET", 4))

    def test_input_that_is_not_text_or_is_too_large(self):
        class Text(str):
            pass

        for value in (None, 0, b"SELinux is preventing", ["x"], {}, Text(SEALERT_THREE)):
            with self.subTest(value=value):
                result = sa.parse_sealert_output(value)
                self.assertEqual((result["ok"], result["status"], result["messageKey"], result["alerts"], result["total"]),
                                 (False, "error", sa.INPUT_INVALID, [], 0))
        big = sa.parse_sealert_output("x" * (sa.MAX_INPUT_CHARS + 1))
        self.assertEqual((big["ok"], big["status"], big["messageKey"], big["alerts"]), (False, "error", sa.INPUT_TOO_LARGE, []))
        at_limit = sa.parse_sealert_output("x" * sa.MAX_INPUT_CHARS)
        self.assertEqual(at_limit["messageKey"], sa.OUTPUT_UNRECOGNIZED)
        huge = sa.parse_sealert_output(SEALERT_THREE * (sa.MAX_INPUT_CHARS // len(SEALERT_THREE) + 1))
        self.assertEqual((huge["ok"], huge["messageKey"]), (False, sa.INPUT_TOO_LARGE))
        # What was above 1 MiB and within the limit is read: the newest alerts after that point are not
        # lost. Above the limit nothing is read (`input_too_large`; the caller that cuts the output of
        # `sealert` there keeps the complete alerts it got, see `cut`).
        self.assertEqual(sa.MAX_INPUT_CHARS, 4 * 1024 * 1024)
        old = self.seen_alert("old", "2026-01-01 00:00:00 CET")
        newest = self.seen_alert("new", "2026-12-31 00:00:00 CET")
        many = sa.parse_sealert_output(old * (3 * 1024 * 1024 // len(old)) + newest)
        self.assertEqual((many["ok"], many["total"], many["truncated"]), (True, sa.MAX_ALERTS, True))
        self.assertEqual(self.sources(many)[:2], ["new", "old"])

    def test_empty_output_is_no_alerts_and_unknown_output_is_an_error(self):
        for text in ("", "\n\n", "   \t\n", "\x1b[0m"):
            with self.subTest(text=text):
                result = sa.parse_sealert_output(text)
                self.assertEqual(result, {"ok": True, "status": "ok", "messageKey": "", "alerts": [], "total": 0,
                                          "truncated": False})
        for text in ("hello", "Traceback (most recent call last):\n  boom", "SELinux is preventing", "SELinux is preventing x"):
            with self.subTest(text=text):
                result = sa.parse_sealert_output(text)
                self.assertEqual((result["ok"], result["status"], result["messageKey"], result["alerts"]),
                                 (False, "error", sa.OUTPUT_UNRECOGNIZED, []))

    def test_ansi_and_control_characters_are_removed_from_every_field(self):
        text = ("\x1b[1;31mSELinux is preventing /usr/sbin/ht\x00tpd from wr\x07ite access on the dir\x1b[0mectory /var/www/ca\x1bcche.\x1b[0m\r\n"
                "\x1b]0;title\x07*****  Plugin catch\x00all_labels (83.8 confidence) suggests   *****\r\n"
                "If you want\x00 to allow \u202eit\u200b now\r\n"
                "Do\r\n"
                "\x1b[32m# restorecon -v '/srv/we\x07b'\x1b[0m\r\n"
                "# setsebool -P b 1\r\n"
                "Additional Information:\r\n"
                "Alert Count                   3\x00\r\n"
                "First Seen                    2026-12-20\x07 10:00:00 CET\r\n")
        alert = sa.parse_sealert_output(text)["alerts"][0]
        self.assertEqual((alert["source"], alert["permission"], alert["class"], alert["target"]),
                         ("/usr/sbin/httpd", "write", "directory", "/var/www/cache"))
        self.assertEqual((alert["plugin"], alert["count"], alert["firstSeen"]), ("catchall_labels", 3, "2026-12-20 10:00:00 CET"))
        self.assertEqual(alert["advice"], "If you want to allow it now")
        # An ANSI sequence or a CR inside a command line stays marked: nothing is cleaned in silence.
        self.assertEqual(alert["suggestions"],
                         ["\ufffd# restorecon -v '/srv/we\ufffdb'\ufffd\ufffd", "# setsebool -P b 1\ufffd"])
        for value in (alert["source"], alert["target"], alert["advice"], alert["firstSeen"]):
            self.assertFalse(sa.UNSAFE_CHARS_RE.search(value))
            self.assertNotIn("\x1b", value)

    def test_a_control_character_inside_a_command_never_gives_a_clean_command(self):
        alert = sa.parse_sealert_output(
            "SELinux is preventing /usr/bin/x from read access on the file /srv/a.\n"
            f"*****  Plugin p (50.0 confidence) suggests   {STARS}\nDo\n# restorecon -v /srv/we\x07b\n")["alerts"][0]
        self.assertEqual(alert["suggestions"], ["# restorecon -v /srv/we\ufffdb"])
        (result,) = sa.classify_alert_suggestions(alert, {"known_names": KNOWN})
        self.assertEqual((result["kind"], result["reason"], result["fields"]), ("advanced", sa.REASON_CONTROL, None))

    def test_field_length_limits(self):
        text = ("SELinux is preventing " + "s" * 400 + " from " + "p" * 100 + " access on the " + "c" * 100 + " "
                + "/t" * 600 + ".\n"
                f"*****  Plugin {'n' * 64} (50.0 confidence) suggests   {STARS}\n" + "word " * 200 + "\nDo\n"
                "Additional Information:\nFirst Seen                    " + "d" * 200 + "\n")
        alert = sa.parse_sealert_output(text)["alerts"][0]
        self.assertEqual(len(alert["source"]), sa.FIELD_LIMITS["source"])
        self.assertEqual(len(alert["permission"]), sa.FIELD_LIMITS["permission"])
        self.assertEqual(len(alert["class"]), sa.FIELD_LIMITS["class"])
        self.assertEqual(len(alert["target"]), sa.FIELD_LIMITS["target"])
        self.assertEqual(len(alert["advice"]), sa.MAX_ADVICE_CHARS)
        self.assertEqual(len(alert["firstSeen"]), sa.FIELD_LIMITS["seen"])
        self.assertEqual(alert["plugin"], "n" * 64)
        too_long_plugin = text.replace("n" * 64, "n" * 65)
        self.assertEqual(sa.parse_sealert_output(too_long_plugin)["alerts"][0]["plugin"], "n" * 64)

    def test_a_command_longer_than_the_line_limit_is_dropped_not_cut(self):
        base = ("SELinux is preventing /usr/bin/x from read access on the file /srv/a.\n"
                f"*****  Plugin p (50.0 confidence) suggests   {STARS}\nDo\n")
        kept = "# restorecon /srv/" + "a" * (sa.MAX_LINE_CHARS - len("# restorecon /srv/"))
        dropped = kept + "a"
        alert = sa.parse_sealert_output(base + kept + "\n" + dropped + "\n# restorecon /srv/ok\n")["alerts"][0]
        self.assertEqual(alert["suggestions"], [kept, "# restorecon /srv/ok"])
        (too_long, short) = sa.classify_alert_suggestions(alert, {"known_names": KNOWN})
        self.assertEqual(too_long["reason"], sa.REASON_TOO_LONG)
        self.assertEqual(short["kind"], "safe")

    def test_blocks_are_limited(self):
        blocks = "".join(f"*****  Plugin p{number} ({number}.0 confidence) suggests   {STARS}\n# restorecon /srv/b{number}\n"
                         for number in range(sa.MAX_BLOCKS + 5))
        alert = sa.parse_sealert_output("SELinux is preventing /usr/bin/x from read access on the file /srv/a.\n" + blocks)["alerts"][0]
        self.assertEqual(len(alert["suggestions"]), sa.MAX_BLOCKS)
        self.assertEqual(alert["plugin"], f"p{sa.MAX_BLOCKS - 1}")

    def test_commands_after_the_additional_information_are_not_suggestions(self):
        alert = sa.parse_sealert_output(
            "SELinux is preventing /usr/bin/x from read access on the file /srv/a.\n"
            f"*****  Plugin p (50.0 confidence) suggests   {STARS}\nDo\n# restorecon /srv/a\n"
            "Additional Information:\n# setsebool -P b 1\nRaw Audit Messages\n# semodule -i x.pp\n")["alerts"][0]
        self.assertEqual(alert["suggestions"], ["# restorecon /srv/a"])

    def test_odd_text_never_raises_and_the_shape_is_always_the_same(self):
        generator = random.Random(1234)  # noqa: S311 - fixed seed, deterministic test
        pieces = ["SELinux is preventing ", " from ", " access on the ", "using the ", f"*****  Plugin p (5 confidence) suggests   {STARS}",
                  "*****  Plugin", "Additional Information:", "Raw Audit Messages", "Alert Count                   3", "Do",
                  "# restorecon -v '/srv/a'", "setsebool -P b 1", "\x00", "\x1b[", "\x1b]", "\u202e", "\n", "\r", "\t", "  ",
                  "é", "\ufffd", "'", "*" * 40, "x" * 5000, "9" * 30, "\x9b", "\n\n"]
        for _ in range(400):
            text = "".join(generator.choice(pieces) for _ in range(generator.randint(0, 30)))
            with self.subTest(text=text[:80]):
                result = sa.parse_sealert_output(text)
                self.assertEqual(set(result), {"ok", "status", "messageKey", "alerts", "total", "truncated"})
                self.assertEqual(result["total"], len(result["alerts"]))
                for alert in result["alerts"]:
                    self.assertEqual(set(alert), {"id", "source", "permission", "class", "target", "count", "firstSeen",
                                                  "lastSeen", "plugin", "confidence", "suggestions", "advice", "labelRule"})
                    self.assertLessEqual(len(alert["suggestions"]), sa.MAX_SUGGESTIONS)
                    sa.classify_alert_suggestions(alert, {"known_names": KNOWN})

    def test_hostile_long_lines_are_linear_enough_to_finish(self):
        header = "SELinux is preventing " + " from " * 600 + " access on the " * 100
        for text in (header + "\n", "*" * 200000 + "\n", "SELinux is preventing " + "a " * 100000, f"*****  Plugin {'x' * 70000}",
                     "\x1b[" + "9;" * 100000, "\x1b]" + "a" * 100000, "  " * 400000, "\x1b]" * 100000,
                     "\x9d" * 200000, HEADER + "set\x1b" * 100000):
            with self.subTest(text=text[:40]):
                self.assertIn("ok", sa.parse_sealert_output(text))


class ClassifyTests(unittest.TestCase):
    def classify(self, *suggestions, known=KNOWN):
        return sa.classify_alert_suggestions(alert_with(*suggestions), {"known_names": known})

    def test_accepted_suggestions_pass_the_validators_with_typed_fields(self):
        results = self.classify("setsebool -P httpd_can_network_connect 1", "restorecon -v '/srv/web'",
                                "semanage port -a -t http_port_t -p tcp 8080")
        self.assertEqual([result["kind"] for result in results], ["safe", "safe", "safe"])
        self.assertEqual(results[0]["fields"], {"operation": "boolean", "name": "httpd_can_network_connect",
                                                "value": "on", "persistent": True})
        self.assertEqual(results[1]["fields"], {"operation": "restorecon", "path": "/srv/web", "recursive": False})
        self.assertEqual(results[2]["fields"], {"operation": "port", "protocol": "tcp", "port": "8080", "type": "http_port_t"})
        fcontext = self.classify("/usr/sbin/semanage fcontext -a -t httpd_sys_rw_content_t '/srv/web(/.*)?'")[0]
        self.assertEqual(fcontext["kind"], "safe")
        self.assertEqual(fcontext["fields"], {"operation": "fcontext", "pattern": "/srv/web(/.*)?",
                                              "type": "httpd_sys_rw_content_t"})
        self.assertEqual(fcontext["normalizations"], [sa.NORM_PROGRAM, sa.NORM_QUOTES])

    def test_what_the_adapter_accepts_and_the_validator_rejects_is_read_only(self):
        for line in (
                "semanage fcontext -a -t httpd_log_t '/srv/web'",       # a type outside the closed list
                "semanage fcontext -a -t shadow_t '/srv/web'",
                "semanage fcontext -a -t httpd_sys_content_t '/etc/x'",  # outside the allowed roots
                "semanage fcontext -a -t httpd_sys_content_t '/srv'",    # equal to a root
                "semanage fcontext -a -t httpd_sys_content_t '/srv/c++'",
                "semanage fcontext -a -t httpd_sys_content_t '/srv/a/../b'",
                "semanage fcontext -a -t httpd_sys_content_t '/srv/web(/.*)*'",
                "semanage fcontext -a -t httpd_sys_content_t 'srv/web'",
                "semanage fcontext -a -t httpd_sys_content_t '/srv/we b'",
                "semanage port -a -t unreserved_port_t -p tcp 8080",
                "semanage port -a -t http_port_t -p tcp 08080",
                "semanage port -a -t http_port_t -p tcp 65536",
                "semanage port -a -t http_port_t -p tcp 0",
                "semanage port -a -t http_port_t -p tcp 9000-8000",
                "restorecon /etc/passwd", "restorecon /srv", "restorecon -R /usr/x", "restorecon /srv/../etc",
                "restorecon srv/web", "restorecon '/srv/we b'", "restorecon '/srv/web(/.*)?'",
                "setsebool -P not_a_boolean 1", "setsebool -P 1bad 1"):
            with self.subTest(line=line):
                self.assertEqual(sa.adapt_suggestion(line)["kind"], "safe")  # the adapter alone accepts it
                result = self.classify(line)[0]
                self.assertEqual((result["kind"], result["fields"], result["normalizations"]), ("advanced", None, []))
                self.assertIn(result["reason"], (sa.REASON_REJECTED, sa.REASON_BOOLEAN_UNKNOWN))
                self.assertEqual(result["original"], line)

    def test_a_boolean_that_locks_the_system_is_not_applicable_nor_copyable_permanently(self):
        known = ["secure_mode_policyload", "secure_mode_insmod"]
        for name in known:
            with self.subTest(name=name):
                (saved, session, off) = self.classify(f"setsebool -P {name} 1", f"setsebool {name} 1",
                                                      f"setsebool -P {name} 0", known=known)
                self.assertEqual((saved["kind"], saved["reason"], saved["fields"], saved["copyable"]),
                                 ("advanced", sa.REASON_SESSION_ONLY, None, False))
                self.assertEqual((session["kind"], off["kind"]), ("safe", "safe"))

    def test_unknown_boolean_has_its_own_reason_and_known_names_are_required(self):
        for known in ([], (), None, "httpd_can_network_connect", {"httpd_can_network_connect": 1}, 5):
            with self.subTest(known=known):
                result = sa.classify_alert_suggestions(alert_with("setsebool b 1"), {"known_names": known})[0]
                self.assertEqual((result["kind"], result["reason"]), ("advanced", sa.REASON_BOOLEAN_UNKNOWN))
        for validators in (None, {}, "x", 5, [], ["b"]):
            with self.subTest(validators=validators):
                result = sa.classify_alert_suggestions(alert_with("setsebool b 1"), validators)[0]
                self.assertEqual(result["reason"], sa.REASON_BOOLEAN_UNKNOWN)
        for known in (["b"], ("b",), {"b"}, frozenset({"b"})):
            with self.subTest(known=known):
                self.assertEqual(self.classify("setsebool b 1", known=known)[0]["kind"], "safe")
        self.assertEqual(self.classify("setsebool B 1", known=["b"])[0]["reason"], sa.REASON_BOOLEAN_UNKNOWN)
        names = ["b"]
        self.classify("setsebool b 1", known=names)
        self.assertEqual(names, ["b"])

    def test_a_label_rule_over_the_home_of_an_account_says_why_it_is_only_shown(self):
        # The home of a real account that only the accounts of the machine reveal (here, nested).
        line = "semanage fcontext -a -t httpd_sys_content_t '/home/dominio/ana(/.*)?'"
        with patch.object(se, "_ACCOUNTS", FakeAccounts(listed=["/home/dominio/ana"])):
            result = self.classify(line)[0]
        self.assertEqual((result["kind"], result["reason"], result["fields"], result["original"]),
                         ("advanced", sa.REASON_HOME, None, line))
        with patch.object(se, "_ACCOUNTS", FakeAccounts()):
            self.assertEqual(self.classify(line)[0]["kind"], "safe")

    def test_a_label_rule_whose_folders_cannot_all_be_checked_says_so_and_not_that_it_is_a_home(self):
        # The walk of the folders below the base fails closed, but the reason is its own: the
        # folder is not a home, it could not be checked (unreadable, vanished, too many, too deep).
        line = "semanage fcontext -a -t httpd_sys_content_t '/srv/roto(/.*)?'"
        with patch.object(se, "_ACCOUNTS", FakeAccounts(below={"/srv/roto": se.HomeScanRefused()})):
            result = self.classify(line)[0]
        self.assertEqual((result["kind"], result["reason"], result["fields"], result["original"]),
                         ("advanced", sa.REASON_HOME_SCAN, None, line))
        self.assertNotEqual(sa.REASON_HOME_SCAN, sa.REASON_HOME)
        # Without the suffix nothing is walked, so the rule stays safe.
        with patch.object(se, "_ACCOUNTS", FakeAccounts(below={"/srv/roto": se.HomeScanRefused()})):
            self.assertEqual(self.classify(line.replace("(/.*)?", ""))[0]["kind"], "safe")

    def test_the_homes_are_worked_out_once_for_all_the_suggestions_that_share_a_snapshot(self):
        accounts = FakeAccounts(listed=["/srv/grupo/bea"])
        snapshot = se.AccountsSnapshot(accounts)
        lines = [f"semanage fcontext -a -t httpd_sys_content_t '/srv/web{number}(/.*)?'" for number in range(3)]
        alert = alert_with(*lines)
        for _ in range(2):
            results = sa.classify_alert_suggestions(alert, {"known_names": KNOWN, "accounts": snapshot})
            self.assertEqual([result["kind"] for result in results], ["safe"] * 3)
        self.assertEqual(accounts.asked.count("homes"), 1)
        for number in range(3):
            self.assertEqual(accounts.asked.count(("below", f"/srv/web{number}")), 1)
        # Anything that is not a snapshot is ignored: the accounts of the machine are asked instead.
        other = FakeAccounts()
        with patch.object(se, "_ACCOUNTS", other):
            sa.classify_alert_suggestions(alert, {"known_names": KNOWN, "accounts": other})
        self.assertEqual(other.asked.count("homes"), 3)
        # A tree that cannot be walked leaves the suggestion read-only.
        broken = se.AccountsSnapshot(FakeAccounts(below={"/srv/web0": se.HomeScanRefused()}))
        results = sa.classify_alert_suggestions(alert, {"known_names": KNOWN, "accounts": broken})
        self.assertEqual([result["kind"] for result in results], ["advanced", "safe", "safe"])

    def test_a_label_rule_that_would_open_a_home_says_why_it_is_only_shown(self):
        for pattern in ("/home/ana", "/home/ana(/.*)?", "/home/ana/.ssh", "/home/ana/docs/.git(/.*)?"):
            line = f"semanage fcontext -a -t httpd_sys_content_t '{pattern}'"
            with self.subTest(pattern=pattern):
                result = self.classify(line)[0]
                self.assertEqual((result["kind"], result["reason"], result["fields"], result["original"]),
                                 ("advanced", sa.REASON_HOME, None, line))

    def test_a_label_rule_whose_path_is_too_long_says_so(self):
        pattern = "/srv/a" + ".b" * 100 + "/" + "x" * 206
        line = f"semanage fcontext -a -t httpd_sys_content_t '{pattern}'"
        result = self.classify(line)[0]
        self.assertEqual((result["kind"], result["reason"], result["fields"], result["original"]),
                         ("advanced", sa.REASON_PATH_TOO_LONG, None, line))

    def test_the_boolean_shape_is_also_checked_by_the_validator(self):
        result = self.classify("setsebool -P b-1 1", known=["b-1"])[0]
        self.assertEqual((result["kind"], result["reason"]), ("advanced", sa.REASON_REJECTED))

    def test_companion_restorecon_of_a_label_rule_is_information_only(self):
        pair = ("semanage fcontext -a -t httpd_sys_rw_content_t '/srv/web(/.*)?'", "restorecon -v '/srv/web'")
        for order in (pair, pair[::-1]):
            with self.subTest(order=order):
                results = self.classify(*order)
                by_line = dict(zip(order, results))
                self.assertEqual(by_line[pair[0]]["kind"], "safe")
                companion = by_line[pair[1]]
                self.assertEqual((companion["kind"], companion["reason"], companion["fields"], companion["normalizations"]),
                                 ("advanced", sa.REASON_COMPANION, None, []))
                self.assertEqual(companion["original"], pair[1])

    def test_companion_also_when_the_label_rule_itself_is_rejected(self):
        for rule in ("semanage fcontext -a -t FILE_TYPE '/srv/web'", "semanage fcontext -a -t httpd_log_t '/srv/web'",
                     "semanage fcontext -d '/srv/web'"):
            with self.subTest(rule=rule):
                results = self.classify(rule, "restorecon -R '/srv/web'")
                self.assertEqual(results[0]["kind"], "advanced")
                self.assertEqual(results[1]["reason"], sa.REASON_COMPANION)

    def test_a_restorecon_alone_or_with_other_operations_stays_applicable(self):
        for others in ((), ("setsebool b 1",), ("semanage port -a -t http_port_t -p tcp 8080",), ("semodule -i x.pp",)):
            with self.subTest(others=others):
                results = self.classify("restorecon -v '/srv/web'", *others)
                self.assertEqual(results[0]["kind"], "safe")
                self.assertEqual(results[0]["fields"]["path"], "/srv/web")

    def test_discarded_and_unknown_items_keep_their_position(self):
        results = self.classify("setenforce 0", "audit2allow -a", "restorecon /srv/web", None, 5)
        self.assertEqual([result["kind"] for result in results], ["discarded", "advanced", "safe", "advanced", "advanced"])
        self.assertEqual(results[0]["original"], "")
        self.assertEqual(results[3]["reason"], sa.REASON_INVALID)

    def test_alerts_of_another_shape_give_no_suggestions(self):
        for alert in (None, {}, [], "x", 5, {"suggestions": None}, {"suggestions": "restorecon /srv/web"},
                      {"suggestions": {"a": "restorecon /srv/web"}}):
            with self.subTest(alert=alert):
                self.assertEqual(sa.classify_alert_suggestions(alert, {"known_names": KNOWN}), [])

    def test_only_twenty_suggestions_are_classified(self):
        results = self.classify(*[f"restorecon /srv/w{number}" for number in range(30)])
        self.assertEqual(len(results), sa.MAX_SUGGESTIONS)
        self.assertEqual(results[-1]["fields"]["path"], "/srv/w19")

    def test_nothing_applicable_comes_out_without_the_closed_validators(self):
        # Every safe result has fields that, given to the validators again, are accepted.
        for line in ("setsebool -P httpd_can_network_connect 1", "restorecon -R /srv/web", "semanage port -a -t ssh_port_t -p udp 22",
                     "semanage fcontext -a -t container_file_t '/srv/data(/.*)?'"):
            with self.subTest(line=line):
                fields = self.classify(line)[0]["fields"]
                if fields["operation"] == "boolean":
                    se.validate_boolean(fields["name"], fields["value"], KNOWN)
                elif fields["operation"] == "restorecon":
                    se.validate_relabel(fields["path"], fields["recursive"])
                elif fields["operation"] == "fcontext":
                    se.validate_file_context(fields["pattern"], fields["type"])
                else:
                    se.validate_port(fields["protocol"], fields["port"], fields["type"])

    def test_the_fixture_alerts_end_to_end(self):
        first, second, third = sa.parse_sealert_output(SEALERT_THREE)["alerts"]
        results = sa.classify_alert_suggestions(first, {"known_names": KNOWN})
        self.assertEqual([(result["kind"], result["reason"]) for result in results], [
            ("advanced", sa.REASON_PLACEHOLDER), ("advanced", sa.REASON_COMPANION),
            ("advanced", sa.REASON_SHELL), ("advanced", sa.REASON_PROGRAM)])
        results = sa.classify_alert_suggestions(second, {"known_names": KNOWN})
        self.assertEqual(results[0]["kind"], "safe")
        self.assertEqual(results[0]["fields"]["name"], "httpd_can_network_connect")
        self.assertEqual([result["kind"] for result in results[1:]], ["advanced", "advanced"])
        self.assertEqual(sa.classify_alert_suggestions(second, {"known_names": []})[0]["reason"], sa.REASON_BOOLEAN_UNKNOWN)
        self.assertTrue(all(result["kind"] == "advanced" for result in sa.classify_alert_suggestions(third, {"known_names": KNOWN})))


def block(plugin="p", confidence="50.0"):
    return f"*****  Plugin {plugin} ({confidence} confidence) suggests   {STARS}\n"


HEADER = "SELinux is preventing /usr/sbin/httpd from read access on the file /srv/web/a.\n"

# A second alert with its own block: what must never end up in the alert before it.
FOREIGN = block("catchall_boolean", "89.3") + "\nIf you want to allow it\nThen you must enable a boolean.\nDo\nsetsebool -P b 1\n"

OBFUSCATED = ("set'enforce' 0", 'set""enforce 0', "s\\etenforce 0", "set\u061cenforce 0", "set\u034fenforce 0",
              "set\x00enforce 0", "echo\x00set\x00enforce 0", "set\x1b[0menforce 0", "set\\\nenforce 0",
              "'setenforce' 0", "/usr/sbin/setenforce 0", "SetEnforce 0", "set\u200benforce 0",
              "set$'enforce' 0", 'set$"enforce" 0', "$'setenforce' 0")


def parse(body, header=HEADER):
    return sa.parse_sealert_output(header + body)


def classify(alert):
    return sa.classify_alert_suggestions(alert, {"known_names": KNOWN})


class ReviewRegressionTests(unittest.TestCase):
    """One test or more per finding of the review of PR 6a, with the output format of setroubleshoot."""

    def test_01_every_real_header_form_is_an_alert_of_its_own(self):
        for header, expected in (
                ("from using the sys_admin capability.", ("sys_admin", "capability", "")),
                ("from using the 'chown, fowner' capabilities.", ("chown, fowner", "capability", "")),
                ("from using the execmem access on a process.", ("execmem", "process", "")),
                ("from using the 'execmem, execstack' accesses on a process.", ("execmem, execstack", "process", "")),
                ("from 'read, write' accesses on the file /srv/web/b.", ("read, write", "file", "/srv/web/b")),
                ("from 'add_name, write' accesses on the directory cache.", ("add_name, write", "directory", "cache"))):
            with self.subTest(header=header):
                text = (HEADER + block("restorecon", "99.5") + "Do\n# /sbin/restorecon -v /srv/web/a\n\n"
                        "SELinux is preventing /usr/sbin/httpd " + header + "\n\n" + FOREIGN)
                result = sa.parse_sealert_output(text)
                self.assertEqual((result["total"], result["truncated"]), (2, False))
                first, second = result["alerts"]
                self.assertEqual((first["plugin"], first["suggestions"]),
                                 ("restorecon", ["# /sbin/restorecon -v /srv/web/a"]))
                self.assertEqual((second["permission"], second["class"], second["target"]), expected)
                self.assertEqual(second["suggestions"], ["setsebool -P b 1"])
                alone = sa.parse_sealert_output("SELinux is preventing /usr/bin/x " + header + "\n")
                self.assertEqual((alone["ok"], alone["total"]), (True, 1))

    def test_01_an_unreadable_header_closes_the_previous_alert_and_is_reported(self):
        text = (HEADER + block("restorecon", "99.5") + "Do\n# /sbin/restorecon -v /srv/web/a\n\n"
                "SELinux is preventing /usr/bin/y from doing something new.\n\n" + FOREIGN)
        result = sa.parse_sealert_output(text)
        self.assertEqual((result["total"], result["truncated"], result["messageKey"]), (1, True, sa.MORE_ALERTS))
        first = result["alerts"][0]
        self.assertEqual((first["plugin"], first["suggestions"]),
                         ("restorecon", ["# /sbin/restorecon -v /srv/web/a"]))

    def test_02_a_single_plugin_at_one_hundred_prints_without_decimals(self):
        alert = parse(block("catchall", "100.") + "\nIf you believe it\nThen report it.\nDo\n"
                      "allow this access for now by executing:\n# ausearch -c 'x' --raw | audit2allow -M my-x\n")["alerts"][0]
        self.assertEqual((alert["plugin"], alert["confidence"]), ("catchall", 100.0))
        self.assertEqual(alert["advice"], "If you believe it Then report it.")
        self.assertEqual(alert["suggestions"], ["# ausearch -c 'x' --raw | audit2allow -M my-x"])

    def test_03_characters_inside_a_command_are_never_cleaned_before_deciding(self):
        for name, line in (
                ("csi", "# restorecon /srv/we\x1b[31mb"), ("osc", "# restorecon /srv/we\x1b]0;t\x07b"),
                ("tab inside", "# restorecon\t/srv/web"), ("tab at the end", "# restorecon /srv/web\t"),
                ("cr at the end", "# restorecon /srv/web\r"), ("cr inside", "# restorecon /srv/we\rb"),
                ("nbsp at the end", "# restorecon /srv/web\xa0"), ("nbsp inside", "# restorecon\xa0/srv/web"),
                ("wrapped in colour", "\x1b[32m# restorecon /srv/web\x1b[0m"),
                ("unicode space", "# restorecon /srv/web\u3000")):
            with self.subTest(name=name):
                alert = parse(block() + "Do\n" + line + "\n")["alerts"][0]
                self.assertEqual(len(alert["suggestions"]), 1)
                (result,) = classify(alert)
                self.assertEqual((result["kind"], result["reason"], result["fields"]),
                                 ("advanced", sa.REASON_CONTROL, None))
                self.assertIn("\ufffd", result["original"])

    def test_03_the_adapter_refuses_unicode_spaces_inside_quotes(self):
        for space in ("\xa0", "\u2003", "\u3000"):
            with self.subTest(space=repr(space)):
                result = sa.adapt_suggestion(f"restorecon '/srv/we{space}b'")
                self.assertEqual((result["kind"], result["reason"]), ("advanced", sa.REASON_CONTROL))

    def test_04_an_unterminated_osc_eats_nothing_after_it(self):
        text = (HEADER + block() + "Do\nStray \x1b]0;title\n# restorecon /srv/a\n\n"
                "SELinux is preventing /usr/bin/y from read access on the file /srv/b.\n")
        result = sa.parse_sealert_output(text)
        self.assertEqual(result["total"], 2)
        self.assertEqual(result["alerts"][0]["suggestions"], ["# restorecon /srv/a"])
        same_line = parse(block() + "Do\n# restorecon /srv/a\x1b]; id\n")["alerts"][0]
        self.assertEqual(same_line["suggestions"], ["# restorecon /srv/a\ufffd; id"])

    def test_05_a_companion_restorecon_is_never_safe(self):
        rule = "semanage fcontext -a -t httpd_sys_content_t '/srv/web(/.*)?'"
        for name, line in (
                ("comma in the type", "semanage fcontext -a -t a_t,b_t '/srv/web(/.*)?'"),
                ("open quote", "semanage fcontext -a -t httpd_sys_content_t '/srv/web"),
                ("two commands", rule + " && true"), ("control", rule + "\x07"),
                ("double space", "semanage  fcontext -a -t httpd_sys_content_t '/srv/web'"),
                ("sudo", "sudo " + rule), ("split quotes", "semanage f'context' -a -t a_t /srv/web"),
                ("with setenforce", rule + "; setenforce 0")):
            with self.subTest(name=name):
                alert = parse(block() + "Do\n# " + line + "\n# restorecon -R /srv/web\n")["alerts"][0]
                companion = classify(alert)[-1]
                self.assertEqual((companion["kind"], companion["reason"]), ("advanced", sa.REASON_COMPANION))

    def test_05_the_rule_beyond_the_limits_still_counts(self):
        fillers = "".join(f"# restorecon -R /srv/w{number}\n" for number in range(20))
        rule = "# semanage fcontext -a -t FILE_TYPE /srv/web\n"
        alert = parse(block() + "Do\n" + fillers + rule)["alerts"][0]
        self.assertEqual({result["reason"] for result in classify(alert)}, {sa.REASON_COMPANION})
        direct = sa.classify_alert_suggestions(alert_with(*fillers.splitlines(), rule.strip()), {"known_names": KNOWN})
        self.assertEqual({result["reason"] for result in direct}, {sa.REASON_COMPANION})
        blocks = "".join(block(f"p{number}") + "Do\n# restorecon -R /srv/web\n" for number in range(16))
        late = parse(blocks + block("late") + "Do\n" + rule)["alerts"][0]
        self.assertEqual(classify(late)[0]["reason"], sa.REASON_COMPANION)

    def test_05_a_split_label_rule_counts_however_long_or_late(self):
        restorecon = "# restorecon -R /srv/web"
        padded = "# semanage " + "x" * sa.MAX_LINE_CHARS
        for name, rule in (
                ("continued", "# semanage fcon\\\ntext -a"),
                ("indented continuation", "# semanage fcon\\\n    text -a"),
                ("odd space in the word", "# semanage fcon\xa0text -a"),
                ("seven characters before", "# semanage fcontex\\\nt -a"),
                ("one character before", "# semanage f\\\ncontext -a"),
                ("three lines and more", "# semanage f\\\nco\\\nnte\\\nxt -a"),
                ("beyond the line limit", padded + " fcontext -a"),
                ("first line too long", padded + " fcon\\\ntext -a")):
            with self.subTest(name=name):
                alert = parse(block() + f"Do\n{restorecon}\n{rule}\n")["alerts"][0]
                self.assertIs(alert["labelRule"], True)
                self.assertEqual(classify(alert)[0]["reason"], sa.REASON_COMPANION)
        blocks = block() + f"Do\n{restorecon}\n" + "".join(block(f"p{number}") for number in range(15))
        for name, rule in (("continued", "# semanage fcon\\\ntext -a"), ("whole", "# semanage fcontext -a")):
            with self.subTest(block=17, name=name):
                alert = parse(blocks + block("late") + f"Do\n{rule}\n")["alerts"][0]
                self.assertIs(alert["labelRule"], True)
                self.assertEqual(classify(alert)[0]["reason"], sa.REASON_COMPANION)

    def test_05_only_joined_lines_before_the_additional_information_count(self):
        restorecon = block() + "Do\n# restorecon -R /srv/web\n"
        header = "SELinux is preventing /usr/sbin/httpd from read access on the file /srv/fcontext/a.\n"
        information = ("\nAdditional Information:\nTarget Objects                /srv/fcontext/a [ file ]\n"
                       "Raw Audit Messages\nfcontext\n")
        for name, result in (
                ("header", parse(restorecon, header)),
                ("information", parse(restorecon + information)),
                ("two lines", parse(restorecon + "fcon\ntext\n")),
                ("blank between", parse(restorecon + "fcon\\\n\ntext\n")),
                ("ended chain", parse(restorecon + "fcon\\\nx\ntext\n"))):
            with self.subTest(name=name):
                self.assertIs(result["alerts"][0]["labelRule"], False)

    def test_06_obfuscated_setenforce_is_discarded(self):
        for line in OBFUSCATED:
            with self.subTest(line=line):
                result = sa.adapt_suggestion(line)
                self.assertEqual((result["kind"], result["original"]), ("discarded", ""))

    def test_06_setenforce_is_looked_for_in_the_compact_form(self):
        # Deliberately conservative: inside another word or split by anything but letters and digits.
        for line in ("restorecon /srv/setenforcement", "restorecon /srv/xsetenforce", "set enforce",
                     "restorecon /srv/set-enforce", "set$enforce 0", "s.e.t.e.n.f.o.r.c.e"):
            with self.subTest(line=line):
                self.assertEqual(sa.adapt_suggestion(line)["kind"], "discarded")

    def test_06_setenforce_never_reaches_advice_or_suggestions(self):
        for line in OBFUSCATED + ("You can run setenforce 0 to debug.",):
            for body in (f"{line}\nDo\n", f"Do\n{line}\n", f"Do\n# {line}\n"):
                with self.subTest(body=body):
                    alert = parse(block() + "If you want it\n" + body + "# restorecon /srv/a\n")["alerts"][0]
                    shown = alert["advice"] + " ".join(alert["suggestions"])
                    for character in ("'", '"', "\\", "\ufffd"):
                        shown = shown.replace(character, "")
                    self.assertNotIn("setenforce", shown.lower())
                    self.assertNotIn("set enforce", shown.lower())
                    self.assertEqual(alert["suggestions"], ["# restorecon /srv/a"])
        split = parse(block() + "Do\n# set\\\nenforce 0\n")["alerts"][0]
        self.assertEqual(split["suggestions"], [])

    def test_07_the_arabic_letter_mark_is_removed_and_refused(self):
        alert = parse(block() + "If you \u061cwant\nDo\n# restorecon /srv/we\u061cb\n",
                      "SELinux is preventing /usr/sbin/htt\u061cpd from read access on the file /srv/a.\n")["alerts"][0]
        self.assertEqual((alert["source"], alert["advice"]), ("/usr/sbin/httpd", "If you want"))
        self.assertEqual(alert["suggestions"], ["# restorecon /srv/we\ufffdb"])
        for character in ("\u061c", "\u034f"):
            result = sa.adapt_suggestion(f"restorecon /srv/we{character}b")
            self.assertEqual(result["reason"], sa.REASON_CONTROL)
            self.assertNotIn(character, result["original"])

    def test_08_dropped_suggestions_are_reported(self):
        thirty = "".join(f"# restorecon /srv/w{number}\n" for number in range(30))
        blocks = "".join(block(f"p{number}") + f"# restorecon /srv/b{number}\n" for number in range(17))
        overlong = "# restorecon /srv/" + "a" * 4096 + "\n"
        for name, body in (("thirty", block() + "Do\n" + thirty), ("blocks", blocks),
                           ("overlong", block() + "Do\n" + overlong)):
            with self.subTest(name=name):
                result = parse(body)
                self.assertEqual((result["ok"], result["truncated"], result["messageKey"]),
                                 (True, True, sa.MORE_SUGGESTIONS))
        repeated = parse(block() + "Do\n" + "# restorecon /srv/w\n" * 30)
        self.assertEqual((repeated["truncated"], repeated["messageKey"]), (False, ""))

    def test_09_commands_without_prefix_after_do_are_shown_read_only(self):
        for command in ("touch /.autorelabel; reboot", "execstack -c /usr/lib64/libfoo.so", "reboot",
                        "/usr/bin/execstack -c /usr/lib64/libfoo.so", "/usr/sbin/reboot", "chcat -L", "xyzzy --fix",
                        "xyzzy /srv/a", "MOZ_PLUGINS=0 firefox", "echo a | tee b"):
            with self.subTest(command=command):
                alert = parse(block("file") + "If you think it is mislabeled\nThen you can relabel.\nDo\n"
                              + command + "\n")["alerts"][0]
                self.assertEqual(alert["suggestions"], [command])
                (result,) = classify(alert)
                self.assertEqual((result["kind"], result["original"]), ("advanced", command))
        prose = parse(block() + "Do\nallow this access for now by executing:\nwhere FILE_TYPE is one of a, b.\n"
                      "turn on full auditing\nContact your administrator -now-\n/srv/a default label should be b.\n")
        self.assertEqual(prose["alerts"][0]["suggestions"], [])

    def test_10_a_continued_line_is_one_read_only_command(self):
        for first, second in (("# echo \\", "restorecon /srv/web"), ("echo \\", "restorecon /srv/web"),
                              ("# restorecon \\", "# restorecon /srv/web")):
            with self.subTest(first=first):
                alert = parse(block() + "Do\n" + first + "\n" + second + "\n")["alerts"][0]
                self.assertEqual(alert["suggestions"], [first + " " + second])
                (result,) = classify(alert)
                self.assertEqual((result["kind"], result["fields"]), ("advanced", None))
        ended = parse(block() + "Do\n# echo \\\n\n# restorecon /srv/web\n")["alerts"][0]
        self.assertEqual(ended["suggestions"], ["# echo \\", "# restorecon /srv/web"])

    def test_10_a_pending_line_is_kept_when_its_block_ends(self):
        pending = "# restorecon /srv/a \\"
        # No newline is added after `pending`: a final empty line would already end it.
        for name, after, others in (
                ("end of the output", "", []),
                ("next alert", "\n" + HEADER, []),
                ("next plugin", "\n" + block("q") + "Do\n# restorecon /srv/b\n", ["# restorecon /srv/b"]),
                ("additional information", "\nAdditional Information:", []),
                ("raw messages", "\nRaw Audit Messages", [])):
            with self.subTest(name=name):
                alert = parse(block() + "Do\n" + pending + after)["alerts"][0]
                self.assertEqual(alert["suggestions"], [pending] + others)

    def test_10_a_chain_longer_than_the_limit_is_omitted_and_reported(self):
        long = "x" * sa.MAX_LINE_CHARS
        half = "x" * (sa.MAX_LINE_CHARS * 3 // 4)
        for name, body in (
                # What is kept of the first line is short: only its length omits the chain.
                ("starts too long", "Do\n# setsebool x 1" + " " * sa.MAX_LINE_CHARS + "\\\ny\n"),
                ("joined too long", f"Do\n# echo {half} \\\n{half}\n"),
                ("backslash beyond the limit", f"Do\n# echo {long}\\\n# setsebool x 1\n"),
                ("advice joined too long", f"If {half} \\\n{half}\n"),
                ("long advice line that continues", f"If {long} \\\ny\n")):
            with self.subTest(name=name):
                result = parse(block() + body)
                self.assertEqual((result["alerts"][0]["suggestions"], result["truncated"], result["messageKey"]),
                                 ([], True, sa.MORE_SUGGESTIONS))

    def test_11_a_target_given_only_by_its_label_comes_from_target_objects(self):
        header = "SELinux is preventing /usr/sbin/httpd from read access on the file labeled var_t.\n"
        alert = parse("\nAdditional Information:\nTarget Objects                /srv/web/a [ file ]\n",
                      header)["alerts"][0]
        self.assertEqual((alert["class"], alert["target"]), ("file", "/srv/web/a"))
        self.assertEqual(parse("", header)["alerts"][0]["target"], "")

    def test_13_the_documentation_describes_the_real_answers(self):
        section = (ROOT / "docs/SELINUX.md").read_text().split("## Avisos de denegaciones", 1)[1]
        flat = " ".join(section.split())
        self.assertIn("`{kind, fields, normalizations, reason, original, copyable}`", flat)
        self.assertIn("`{ok, status, messageKey, alerts, total, truncated}`", flat)
        self.assertIn('`advice` es `""` y `suggestions` es `[]`', flat)
        self.assertIn("el flujo añade su propio `restorecon -R`", flat)
        self.assertNotIn("es el usuario quien", flat)
        self.assertEqual(flat.count("anterior a `Additional Information`, sin contar la cabecera"), 2)
        self.assertIn("`set${x}enforce`", flat)

    def test_06_an_expansion_with_letters_is_not_enumerated(self):
        self.assertEqual(sa.adapt_suggestion("set${x}enforce 0")["kind"], "advanced")

    def test_14_port_needs_the_protocol_option(self):
        for option in ("-x", "--proto", "-P", "tcp"):
            with self.subTest(option=option):
                result = sa.adapt_suggestion(f"semanage port -a -t http_port_t {option} tcp 8080")
                self.assertEqual((result["kind"], result["reason"]), ("advanced", sa.REASON_ARGUMENTS))

    def test_14_every_allowed_punctuation_is_accepted_unquoted(self):
        for character in "._/@+:=-":
            with self.subTest(character=character):
                result = sa.adapt_suggestion(f"restorecon /srv/a{character}b")
                self.assertEqual(result["kind"], "safe")
                self.assertEqual(result["fields"]["path"], f"/srv/a{character}b")

    def test_14_the_limits_are_these_numbers(self):
        self.assertEqual(sa.parse_sealert_output("x" * 4194305)["messageKey"], sa.INPUT_TOO_LARGE)
        self.assertEqual(sa.parse_sealert_output("x" * 4194304)["messageKey"], sa.OUTPUT_UNRECOGNIZED)
        seventeen = "".join(block(f"p{number}") + f"# restorecon /srv/b{number}\n" for number in range(17))
        self.assertEqual(len(parse(seventeen)["alerts"][0]["suggestions"]), 16)
        many = block() + "".join(f"# restorecon /srv/w{number}\n" for number in range(21))
        self.assertEqual(len(parse(many)["alerts"][0]["suggestions"]), 20)

    def assert_label_rule(self, body):
        alert = parse(body)["alerts"][0]
        self.assertIs(alert["labelRule"], True)
        self.assertEqual(classify(alert)[-1]["reason"], sa.REASON_COMPANION)

    def assert_setenforce_dropped(self, lines):
        for where, body in (("advice", f"{lines}\nDo\n"), ("command", f"Do\n# {lines}\n"), ("bare", f"Do\n{lines}\n")):
            with self.subTest(where=where, lines=lines):
                alert = parse(block() + "If you want it\n" + body + "# restorecon /srv/a\n")["alerts"][0]
                self.assertEqual((alert["advice"], alert["suggestions"]), ("If you want it", ["# restorecon /srv/a"]))

    def test_15_a_dollar_apart_from_its_quote_by_marked_characters(self):
        for junk in ("\x1b[0m", "\u200b", "\x01", "\r", "\xa0"):
            with self.subTest(junk=repr(junk)):
                self.assert_setenforce_dropped(f"set${junk}'enforce' 0")
                self.assert_label_rule(block() + f"Do\n# semanage fcon${junk}'text' -a -t a_t /srv/x\n"
                                       "# restorecon -v /srv/x\n")

    def test_16_a_label_rule_split_between_the_dollar_and_the_quote(self):
        for name, rule in (("continued", "fcon$\\\n'text'"), ("double quote", 'fcon$\\\n"text"'),
                           ("indented", "fcon$\\\n    'text'"), ("empty quotes", "fcon$\\\n''\\\ntext"),
                           ("three lines", "f$\\\n'con'$\\\n'text'")):
            with self.subTest(name=name):
                self.assert_label_rule(block() + f"Do\n# restorecon -v /srv/w\n# semanage {rule} -a -t a_t /srv/x\n"
                                       "# restorecon -v /srv/x\n")
        with self.subTest(name="last line of the output"):
            alert = parse(block() + "Do\n# restorecon -v /srv/x\n# semanage fcon$\\\n'text' \\")["alerts"][0]
            self.assertIs(alert["labelRule"], True)

    def test_17_setenforce_split_over_indented_continuations(self):
        for lines in ("sudo\\\n  set\\\nenforce 0", "sudo\\\n set\\\nenforce 0", "sudo\\\n\tset\\\nenforce 0",
                      "echo\\\n    set\\\nen\\\nforce 0"):
            self.assert_setenforce_dropped(lines)

    def test_18_setenforce_is_looked_for_in_what_is_shown_too(self):
        # Without indentation a shell reads `sudosetenforce`, but what is shown has the word.
        for lines in ("sudo\\\nsetenforce 0", "sudo\\\n  setenforce 0"):
            self.assert_setenforce_dropped(lines)

    def test_18_setenforce_beyond_the_cut_of_a_continued_chain_is_not_shown(self):
        # The marked text is longer than the displayed one: nothing is cut before deciding.
        first = "If " + "\x01" * 4000 + " \\"
        second = "x" * 200 + " setenforce 0 \\"
        result = parse(block() + f"{first}\n{second}\nend\n")
        self.assertEqual((result["alerts"][0]["advice"], result["truncated"]), ("", True))

    def test_19_a_label_rule_before_the_first_block_counts(self):
        self.assert_label_rule("# semanage fcontext -a -t a_t /srv/x\n" + block() + "Do\n# restorecon -v /srv/x\n")

    def test_19_a_backslash_followed_by_what_is_not_shown_still_continues(self):
        for ending in ("\r", " ", "\x1b[0m"):
            with self.subTest(ending=repr(ending)):
                self.assert_label_rule(block() + f"Do\n# semanage fcon\\{ending}\ntext -a\n# restorecon -v /srv/x\n")

    def test_19_a_label_rule_in_capitals_counts(self):
        self.assert_label_rule(block() + "Do\n# semanage FCONTEXT -a -t a_t /srv/x\n# restorecon -v /srv/x\n")

    def test_19_a_direct_call_reads_a_label_rule_split_with_quotes(self):
        alert = alert_with("# semanage f'context' -a -t a_t /srv/x", "# restorecon -v /srv/x")
        self.assertEqual(classify(alert)[-1]["reason"], sa.REASON_COMPANION)

    def test_19_continued_advice_lines_are_separated(self):
        alert = parse(block() + "If you want to\\\nallow it\n")["alerts"][0]
        self.assertEqual(alert["advice"], "If you want to\\ allow it")

    def test_19_a_joined_line_of_exactly_the_limit_is_kept(self):
        first = "# echo " + "x" * 2000 + "\\"
        for extra, kept in ((0, True), (1, False)):
            with self.subTest(extra=extra):
                second = "y" * (sa.MAX_LINE_CHARS - len(first) - 1 + extra)
                result = parse(block() + f"Do\n{first}\n{second}\n")
                self.assertEqual((result["alerts"][0]["suggestions"], result["truncated"]),
                                 ([first + " " + second] if kept else [], not kept))


# Escape sequences of every family, also longer than any limit.
ESCAPES = (
    ("charset", "\x1b(B"), ("save cursor", "\x1b7"), ("keypad", "\x1b="), ("reset", "\x1bc"),
    ("7-bit CSI", "\x1b[31m"), ("8-bit CSI", "\x9b31m"), ("8-bit OSC", "\x9d0;t\x07"),
    ("OSC ended by C1", "\x1b]0;t\x9c"), ("OSC ended by ST", "\x1b]0;t\x1b\\"), ("DCS", "\x1bP1$rtext\x1b\\"),
    ("8-bit DCS", "\x90abc\x9c"), ("APC", "\x1b_abc\x1b\\"), ("8-bit APC", "\x9fabc\x9c"), ("PM", "\x1b^abc\x1b\\"),
    ("SOS", "\x1bXabc\x1b\\"), ("8-bit PM", "\x9eabc\x9c"),
    ("long CSI", "\x1b[" + "1;" * 80 + "m"), ("long OSC", "\x1b]0;" + "t" * 600 + "\x07"),
    ("CSI with an intermediate", "\x1b[1 q"), ("CSI with two intermediates", "\x1b[1 !q"),
    ("CSI with sixteen intermediates", "\x1b[1" + " " * 16 + "q"), ("8-bit SOS", "\x98abc\x9c"),
    ("two intermediates", "\x1b$(B"), ("four intermediates", "\x1b" + "$" * 4 + "B"),
)
# What no pattern recognises: it is still not allowed to hide a word.
UNKNOWN_ESCAPES = (
    ("unterminated OSC", "\x1b]0;title"), ("unterminated DCS", "\x90abc"), ("broken CSI", "\x1b[1\x0031m"),
    ("made up", "\x1b\x1b~x1y2"), ("lone C1", "\x85zz9"),
)
IGNORABLE = ("\U0001bca0", "\U0001bca3", "\U0001d173", "\U0001d17a")


class FifthReviewTests(unittest.TestCase):
    """Fifth review of PR 6a: what hides a word, what is cleaned, mutants and exact limits."""

    def assert_hidden_words_are_found(self, junk):
        split = f"set{junk}enforce 0"
        self.assertEqual(sa.adapt_suggestion(split)["kind"], "discarded")
        alert = parse(block() + f"If you want it\nIf {split}\nDo\n# {split}\nsudo {split}\n# restorecon /srv/a\n")["alerts"][0]
        self.assertEqual((alert["advice"], alert["suggestions"]), ("If you want it", ["# restorecon /srv/a"]))
        for rule in (f"semanage f{junk}context -a -t var_t /srv/x", f"semanage f${junk}'context' -a -t var_t /srv/x"):
            alert = parse(block() + f"Do\n# {rule}\n# restorecon -R -v /srv/x\n")["alerts"][0]
            self.assertIs(alert["labelRule"], True)
            self.assertEqual(classify(alert)[-1]["reason"], sa.REASON_COMPANION)
            direct = classify(alert_with("# " + rule, "# restorecon -R -v /srv/x"))
            self.assertEqual(direct[-1]["reason"], sa.REASON_COMPANION)

    def test_no_escape_sequence_hides_a_word(self):
        for name, junk in ESCAPES + UNKNOWN_ESCAPES:
            with self.subTest(name=name):
                self.assert_hidden_words_are_found(junk)

    def test_no_ignorable_character_hides_a_word_or_is_shown(self):
        for character in IGNORABLE:
            with self.subTest(character=repr(character)):
                self.assert_hidden_words_are_found(character)
                header = f"SELinux is preventing /usr/sbin/htt{character}pd from read access on the file /srv/w{character}eb.\n"
                alert = parse(block() + f"If you {character}want\nDo\n# restorecon /srv/we{character}b\n", header)["alerts"][0]
                self.assertEqual((alert["source"], alert["target"], alert["advice"]),
                                 ("/usr/sbin/httpd", "/srv/web", "If you want"))
                self.assertEqual(alert["suggestions"], ["# restorecon /srv/we\ufffdb"])
                result = sa.adapt_suggestion(f"restorecon /srv/we{character}b")
                self.assertEqual((result["reason"], result["original"]), (sa.REASON_CONTROL, "restorecon /srv/web"))

    def test_known_sequences_are_cleaned_and_keep_a_command_advanced(self):
        for name, junk in ESCAPES:
            with self.subTest(name=name):
                header = f"SELinux is preventing /usr/sbin/htt{junk}pd from read access on the file /srv/w{junk}eb.\n"
                alert = parse(block() + f"If you {junk}want\nDo\n# restorecon /srv/we{junk}b\n", header)["alerts"][0]
                self.assertEqual((alert["source"], alert["target"], alert["advice"]),
                                 ("/usr/sbin/httpd", "/srv/web", "If you want"))
                self.assertEqual(alert["suggestions"], ["# restorecon /srv/we\ufffdb"])
                self.assertEqual(sa.adapt_suggestion(f"restorecon /srv/we{junk}b")["kind"], "advanced")

    def test_an_unterminated_sequence_eats_nothing_after_it(self):
        for name, introducer in (("OSC", "\x1b]"), ("8-bit OSC", "\x9d"), ("DCS", "\x1bP"), ("8-bit DCS", "\x90"),
                                 ("APC", "\x1b_"), ("PM", "\x1b^"), ("SOS", "\x1bX")):
            with self.subTest(name=name):
                alert = parse(block() + f"If a {introducer}; kept\nDo\n# restorecon /srv/a{introducer}; id\n"
                              "# restorecon /srv/b\n")["alerts"][0]
                self.assertEqual(alert["advice"], "If a ; kept")
                self.assertEqual(alert["suggestions"], ["# restorecon /srv/a\ufffd; id", "# restorecon /srv/b"])

    def test_a_backslash_before_a_long_sequence_still_continues(self):
        ending = "\x1b[" + "1;" * 80 + "m"
        alert = parse(block() + f"Do\n# semanage fcon\\{ending}\ntext -a\n# restorecon -v /srv/x\n")["alerts"][0]
        self.assertIs(alert["labelRule"], True)

    def test_an_escape_alone_does_not_make_a_word(self):
        for text in ("\x1b[0mset the mode", "set\x1b[0m then enforc", "enforce\x1bset", "s\x1bfcontex"):
            with self.subTest(text=text):
                self.assertEqual(sa.adapt_suggestion(text)["kind"], "advanced")

    def test_direct_calls_read_the_text_as_it_came(self):
        self.assertEqual(sa.adapt_suggestion("\x1b[setenforce 0")["kind"], "discarded")
        alert = alert_with("# semanage f\x1b[31mcontext -a -t a_t /srv/x", "# restorecon -v /srv/x")
        self.assertEqual(classify(alert)[-1]["reason"], sa.REASON_COMPANION)

    def test_only_the_exact_directories_give_a_program(self):
        for line in ("/tmp/sbin/restorecon -v /srv/x", "/opt/a/bin/restorecon -v /srv/x"):  # noqa: S108 - rejected suggestion
            with self.subTest(line=line):
                result = sa.adapt_suggestion(line)
                self.assertEqual((result["kind"], result["reason"]), ("advanced", sa.REASON_PROGRAM))

    def test_semanage_needs_the_type_option(self):
        for line in ("semanage fcontext -a -f httpd_sys_content_t /srv/x",
                     "semanage port -a -r http_port_t -p tcp 8081"):
            with self.subTest(line=line):
                result = sa.adapt_suggestion(line)
                self.assertEqual((result["kind"], result["reason"]), ("advanced", sa.REASON_ARGUMENTS))

    def test_a_new_block_needs_its_own_marker(self):
        alert = parse(block("a", "60.0") + "Do\nrestorecon /srv/a\n" + block("b", "40.0") + "reboot\n")["alerts"][0]
        self.assertEqual(alert["suggestions"], ["restorecon /srv/a"])

    def test_nothing_of_the_seventeenth_block_is_read(self):
        blocks = "".join(block(f"p{number}") + f"# restorecon /srv/b{number}\n" for number in range(16))
        alert = parse(blocks + block("late", "99.0") + "# restorecon /srv/late\n")["alerts"][0]
        self.assertEqual(alert["suggestions"], [f"# restorecon /srv/b{number}" for number in range(16)])

    def test_an_indented_command_is_stripped(self):
        alert = parse(block() + "Do\n    restorecon /srv/a\n")["alerts"][0]
        self.assertEqual(alert["suggestions"], ["restorecon /srv/a"])
        self.assertEqual(classify(alert)[0]["kind"], "safe")

    def test_an_omission_is_still_reported_after_a_short_continuation(self):
        overlong = "# restorecon /srv/" + "a" * 4096
        result = parse(block() + f"Do\n{overlong}\n# echo \\\nx\n")
        self.assertEqual((result["truncated"], result["messageKey"]), (True, sa.MORE_SUGGESTIONS))

    def test_execute_executing_and_run_start_commands_without_do(self):
        for marker in ("Then execute:", "You can fix it by executing:", "Please run:"):
            with self.subTest(marker=marker):
                alert = parse(block() + f"{marker}\nrestorecon -v /srv/a\n")["alerts"][0]
                self.assertEqual(alert["suggestions"], ["restorecon -v /srv/a"])

    def test_a_title_or_a_question_after_do_is_not_a_command(self):
        for line in ("restorecon as follows:", "reboot now?"):
            with self.subTest(line=line):
                self.assertEqual(parse(block() + f"Do\n{line}\n")["alerts"][0]["suggestions"], [])

    def test_a_lone_dash_is_not_a_flag(self):
        self.assertEqual(parse(block() + "Do\nfoo - bar\n")["alerts"][0]["suggestions"], [])

    def test_the_first_of_two_equally_confident_blocks_wins(self):
        alert = parse(block("first", "50.0") + "If one\n" + block("second", "50.0") + "If two\n")["alerts"][0]
        self.assertEqual((alert["plugin"], alert["advice"]), ("first", "If one"))

    def test_the_line_limit_is_exactly_4096_characters(self):
        kept = "# restorecon /srv/" + "a" * (4096 - len("# restorecon /srv/"))
        self.assertEqual(parse(block() + f"Do\n{kept}\n")["alerts"][0]["suggestions"], [kept])
        over = parse(block() + f"Do\n{kept}a\n")
        self.assertEqual((over["alerts"][0]["suggestions"], over["truncated"]), ([], True))

    def test_the_advice_limit_is_exactly_400_characters(self):
        for extra in (0, 1):
            with self.subTest(extra=extra):
                written = "a" * (399 + extra) + "z"
                self.assertEqual(parse(block() + written + "\n")["alerts"][0]["advice"], written[:400])

    def test_the_count_limit_is_exactly_999999999(self):
        for written in ("999999999", "1000000000"):
            with self.subTest(written=written):
                alert = parse(f"\nAdditional Information:\nAlert Count                   {written}\n")["alerts"][0]
                self.assertEqual(alert["count"], 999999999)

    def test_every_field_limit_is_exact(self):
        def fields(name, value):
            values = {"source": "s", "permission": "p", "class": "c", "target": "t", "plugin": "n", "seen": "d",
                      name: value}
            alert = sa.parse_sealert_output(
                f"SELinux is preventing {values['source']} from {values['permission']} access on the "
                f"{values['class']} {values['target']}.\n" + block(values["plugin"])
                + f"\nAdditional Information:\nFirst Seen                    {values['seen']}\n"
                f"Last Seen                    {values['seen']}\n")["alerts"][0]
            return [alert[key] for key in (("firstSeen", "lastSeen") if name == "seen" else (name,))]

        for name, limit in (("source", 256), ("permission", 64), ("class", 64), ("target", 512), ("plugin", 64),
                            ("seen", 64)):
            for extra in (0, 1):
                with self.subTest(name=name, extra=extra):
                    value = "a" * (limit - 1 + extra) + "z"
                    for shown in fields(name, value):
                        self.assertEqual(shown, value[:limit])


# Every range of the characters that are never shown, both ends included.
INVISIBLE_RANGES = (
    (0x00AD, 0x00AD), (0x034F, 0x034F), (0x061C, 0x061C), (0x115F, 0x1160), (0x17B4, 0x17B5), (0x180B, 0x180F),
    (0x200B, 0x200F), (0x2028, 0x202E), (0x2060, 0x206F), (0x3164, 0x3164), (0xFE00, 0xFE0F), (0xFEFF, 0xFEFF),
    (0xFFA0, 0xFFA0), (0xFFF0, 0xFFFB), (0x1BCA0, 0x1BCA3), (0x1D173, 0x1D17A), (0xE0000, 0xE0FFF),
)
SPACE_RANGES = ((0x00A0, 0x00A0), (0x1680, 0x1680), (0x2000, 0x200A), (0x202F, 0x202F), (0x205F, 0x205F),
                (0x3000, 0x3000))


class SixthReviewTests(unittest.TestCase):
    """Sixth review of PR 6a: behaviour that no test fixed."""

    def test_output_that_is_only_noise_before_the_last_line_is_unrecognized(self):
        for text in ("basura\n", "basura\n\n"):
            with self.subTest(text=text):
                result = sa.parse_sealert_output(text)
                self.assertEqual((result["ok"], result["messageKey"]), (False, sa.OUTPUT_UNRECOGNIZED))

    def test_a_failure_is_never_truncated(self):
        for name, text in (("not text", None), ("too large", "x" * (sa.MAX_INPUT_CHARS + 1)), ("noise", "basura")):
            with self.subTest(name=name):
                result = sa.parse_sealert_output(text)
                self.assertIs(result["ok"], False)
                self.assertIs(result["truncated"], False)

    def test_a_header_without_a_source_is_not_an_alert(self):
        unreadable = "SELinux is preventing  from read access on the file /x.\n"
        result = sa.parse_sealert_output(unreadable)
        self.assertEqual((result["ok"], result["alerts"]), (False, []))
        result = parse(unreadable)
        self.assertEqual((result["total"], result["truncated"]), (1, True))

    def test_a_header_without_an_object_has_an_empty_target(self):
        result = sa.parse_sealert_output("SELinux is preventing /usr/bin/x from read access on the file.\n")
        self.assertEqual((result["ok"], result["total"]), (True, 1))
        self.assertEqual((result["alerts"][0]["class"], result["alerts"][0]["target"]), ("file", ""))

    def test_the_target_of_a_process_is_not_an_object(self):
        result = sa.parse_sealert_output("SELinux is preventing /usr/bin/a from ptrace access on the process b.\n")
        alert = result["alerts"][0]
        self.assertEqual((alert["class"], alert["target"]), ("process", ""))

    def test_text_after_a_plugin_header_makes_it_no_header(self):
        alert = parse(block().rstrip("\n") + " x\n# restorecon /srv/a\n")["alerts"][0]
        self.assertEqual((alert["plugin"], alert["confidence"], alert["suggestions"]), (None, None, []))

    def test_a_prefixed_command_before_do_is_not_advice(self):
        alert = parse(block() + "If you want it\n# restorecon /srv/a\nDo\n")["alerts"][0]
        self.assertEqual((alert["advice"], alert["suggestions"]), ("If you want it", ["# restorecon /srv/a"]))

    def test_an_information_line_needs_two_spaces_after_its_key(self):
        alert = parse("\nAdditional Information:\nAlert Count7\n")["alerts"][0]
        self.assertIsNone(alert["count"])

    def test_the_raw_messages_are_not_information(self):
        alert = parse("\nAdditional Information:\nRaw Audit Messages\nAlert Count                   9\n")["alerts"][0]
        self.assertIsNone(alert["count"])

    def test_the_raw_messages_after_the_real_ones_do_not_replace_the_information(self):
        body = ("\nAdditional Information:\nAlert Count                   4\n"
                "Last Seen                     2026-12-20 10:00:00 CET\nRaw Audit Messages\n"
                "Alert Count                   999\nLast Seen                     2099-01-01 00:00:00 CET\n")
        alert = parse(body)["alerts"][0]
        self.assertEqual((alert["count"], alert["lastSeen"]), (4, "2026-12-20 10:00:00 CET"))

    def test_a_fake_raw_title_in_a_path_does_not_hide_the_real_count(self):
        body = ("\nAdditional Information:\nTarget Objects                /srv/x\nRaw Audit Messages\n"
                "Alert Count                   4\nLast Seen                     2026-12-20 10:00:00 CET\n"
                "Raw Audit Messages\ntype=AVC\n")
        alert = parse(body)["alerts"][0]
        self.assertEqual((alert["count"], alert["lastSeen"]), (4, "2026-12-20 10:00:00 CET"))

    def test_a_flag_needs_only_its_first_letter(self):
        self.assertEqual(parse(block() + "Do\nfoo -p80\n")["alerts"][0]["suggestions"], ["foo -p80"])

    def test_every_known_command_is_shown_after_do_without_options_or_path(self):
        for name in ("ausearch", "chcon", "getsebool", "semodule", "execstack", "chmod", "touch", "fixfiles",
                     "setsebool", "restorecon", "semanage", "audit2allow", "load_policy", "reboot", "chown",
                     "auditctl"):
            with self.subTest(name=name):
                line = f"{name} var_t x"
                self.assertEqual(parse(block() + f"Do\n{line}\n")["alerts"][0]["suggestions"], [line])

    def test_a_word_that_only_looks_like_setenforce_after_an_escape_is_kept(self):
        for line in ("\x1btetenforce 0", "\x1b[etenforce 0", "\x1bxetenforce 0", "\x1betenforce 0"):
            with self.subTest(line=line):
                self.assertEqual(sa.adapt_suggestion(line)["kind"], "advanced")

    def test_every_invisible_character_is_removed_and_refused(self):
        for first, last in INVISIBLE_RANGES:
            for code in range(first, last + 1):
                result = sa.adapt_suggestion(f"restorecon /srv/we{chr(code)}b")
                self.assertEqual((result["reason"], result["original"]), (sa.REASON_CONTROL, "restorecon /srv/web"),
                                 hex(code))

    def test_every_odd_space_is_shown_as_a_space_and_refused(self):
        for first, last in SPACE_RANGES:
            for code in range(first, last + 1):
                result = sa.adapt_suggestion(f"restorecon /srv/we{chr(code)}b")
                self.assertEqual((result["reason"], result["original"]), (sa.REASON_CONTROL, "restorecon /srv/we b"),
                                 hex(code))

    def test_an_expansion_or_an_escape_hides_a_label_rule(self):
        # The documented limit: what a shell would expand cannot be enumerated.
        for rule in ("semanage fcon${x}text -a -t var_t /srv/x", "semanage $'\\x66context' -a -t var_t /srv/x"):
            with self.subTest(rule=rule):
                alert = parse(block() + f"Do\n# {rule}\n# restorecon -R /srv/x\n")["alerts"][0]
                self.assertIs(alert["labelRule"], False)
                self.assertEqual([result["kind"] for result in classify(alert)], ["advanced", "safe"])


class SeventhReviewTests(unittest.TestCase):
    """Seventh review of PR 6a: the mutants that were still alive."""

    def advice(self, line):
        return parse(block() + f"{line}\n")["alerts"][0]["advice"]

    def assert_commands_after_do(self, *lines):
        for line in lines:
            with self.subTest(line=line):
                self.assertEqual(parse(block() + f"Do\n{line}\n")["alerts"][0]["suggestions"], [line])

    def test_a_terminated_string_sequence_stops_at_its_first_terminator(self):
        for name, line in (("BEL", "If \x1b]0;t\x07you want\x07"), ("C1 after OSC", "If \x1b]0;t\x9cyou want\x07"),
                           ("C1 after DCS", "If \x1bPt\x9cyou want\x9c"), ("not an OSC", "If \x1b(Byou want\x07")):
            with self.subTest(name=name):
                self.assertEqual(self.advice(line), "If you want")

    def test_both_ends_of_the_c1_range_break_a_string_sequence(self):
        for character in ("\x80", "\x9f"):
            with self.subTest(character=repr(character)):
                self.assertEqual(self.advice(f"If \x1b]0;t{character}you want\x07"), "If 0;tyou want")

    def test_a_type_may_have_digits(self):
        for name in ("l2tpd_var_run_t", "a0_z9_t", "z_t"):
            for line in (f"semanage fcontext -a -t {name} /srv/x", f"semanage port -a -t {name} -p tcp 8080"):
                with self.subTest(line=line):
                    result = sa.adapt_suggestion(line)
                    self.assertEqual(result["kind"], "safe")
                    self.assertEqual(result["fields"]["type"], name)

    def test_a_type_ends_with_underscore_t(self):
        for line in ("semanage fcontext -a -t unit /srv/x", "semanage port -a -t unit -p tcp 8080"):
            with self.subTest(line=line):
                result = sa.adapt_suggestion(line)
                self.assertEqual((result["kind"], result["reason"]), ("advanced", sa.REASON_ARGUMENTS))

    def test_a_placeholder_may_have_digits(self):
        for marker in ("TYPE2", "A0", "Z9_"):
            with self.subTest(marker=marker):
                result = sa.adapt_suggestion(f"semanage fcontext -a -t {marker} /srv/x")
                self.assertEqual((result["kind"], result["reason"]), ("advanced", sa.REASON_PLACEHOLDER))

    def test_every_digit_is_part_of_the_compact_form(self):
        for digit in "0123456789":
            with self.subTest(digit=digit):
                self.assertEqual(sa.adapt_suggestion(f"set{digit}enforce 0")["kind"], "advanced")

    def test_any_number_of_spaces_may_precede_the_confidence(self):
        for spaces in ("", "  "):
            with self.subTest(spaces=spaces):
                header = f"*****  Plugin p{spaces}(50.0 confidence) suggests   {STARS}\n"
                alert = parse(header + "# restorecon /srv/a\n")["alerts"][0]
                self.assertEqual((alert["plugin"], alert["confidence"], alert["suggestions"]),
                                 ("p", 50.0, ["# restorecon /srv/a"]))

    def test_the_period_of_a_capability_is_optional(self):
        result = sa.parse_sealert_output("SELinux is preventing /usr/bin/x from using the sys_admin capability\n")
        self.assertEqual((result["ok"], result["total"]), (True, 1))
        alert = result["alerts"][0]
        self.assertEqual((alert["permission"], alert["class"]), ("sys_admin", "capability"))

    def test_the_article_of_an_object_is_optional_and_any_of_three(self):
        for written, object_class in (("file", "file"), ("the file", "file"), ("a file", "file"),
                                      ("an unix_stream_socket", "unix_stream_socket")):
            with self.subTest(written=written):
                header = f"SELinux is preventing /usr/bin/x from read access on {written} /x.\n"
                result = sa.parse_sealert_output(header)
                self.assertEqual((result["ok"], result["total"]), (True, 1))
                alert = result["alerts"][0]
                self.assertEqual((alert["class"], alert["target"]), (object_class, "/x"))

    def test_every_first_character_of_a_program_word(self):
        self.assert_commands_after_do(*(f"{first}prog -x" for first in ("a", "z", "0", "5", "9", "_", ".", "/", "~")))

    def test_every_later_character_of_a_program_word(self):
        self.assert_commands_after_do(*(f"foo{later} -x" for later in
                                        ("a", "z", "A", "Z", "0", "5", "9", "_", ".", "+", "/bar", "~", "-")))

    def test_a_program_word_has_only_ascii_letters_and_digits(self):
        for other in ("\u00f1", "\u0663"):
            for line in (f"{other}prog -x", f"fo{other}o -x", f"{other}=1", f"a{other}=1"):
                with self.subTest(line=line):
                    self.assertEqual(parse(block() + f"Do\n{line}\n")["alerts"][0]["suggestions"], [])

    def test_a_program_word_may_end_with_a_semicolon(self):
        self.assert_commands_after_do("foo; bar")

    def test_an_assignment_is_a_command(self):
        self.assert_commands_after_do("_foo=1", "afoo=1", "zfoo=1", "Afoo=1", "Zfoo=1", "x_=1", "xa=1", "xz=1",
                                      "xA=1", "xZ=1", "x0=1", "x9=1", "foo=")

    def test_a_path_as_second_word_makes_a_command(self):
        self.assert_commands_after_do("foo /a", "foo '/a'", 'foo "/a"', "foo ~/a", "foo ./a")

    def test_an_unknown_confidence_is_below_zero_and_keeps_the_first_block(self):
        for second, winner in (("999.", "first"), ("0.0", "second")):
            with self.subTest(second=second):
                alert = parse(block("first", "999.") + "If one\n" + block("second", second) + "If two\n")["alerts"][0]
                self.assertEqual(alert["plugin"], winner)

    def test_a_tab_is_shown_as_a_space(self):
        self.assertEqual(self.advice("If\tyou"), "If you")

    def test_only_a_safe_suggestion_has_fields(self):
        results = [sa.adapt_suggestion(line) for line in (None, "audit2allow -a", "setenforce 0", "restorecon '")]
        results += classify(alert_with("semanage fcontext -a -t a_t /srv/x", "restorecon /srv/x",
                                       "setsebool -P unknown 1"))[1:]
        for result in results:
            with self.subTest(result=result):
                self.assertNotEqual(result["kind"], "safe")
                self.assertIsNone(result["fields"])

    def test_dashes_and_points_between_the_odd_spaces_are_kept(self):
        for character in ("\u2010", "\u2013", "\u2027"):
            with self.subTest(character=repr(character)):
                self.assertEqual(self.advice(f"If a {character} b"), f"If a {character} b")
                result = sa.adapt_suggestion(f"restorecon /srv/a{character}b")
                self.assertEqual((result["reason"], result["original"]),
                                 (sa.REASON_SYNTAX, f"restorecon /srv/a{character}b"))


class EighthReviewTests(unittest.TestCase):
    """Eighth review of PR 6a: the closing list of mutants."""

    # DCS, APC, PM and SOS: the four 7-bit and the four 8-bit introducers.
    STRING_INTRODUCERS = ("\x1bP", "\x1b_", "\x1b^", "\x1bX", "\x90", "\x98", "\x9e", "\x9f")

    def advice(self, line):
        return parse(block() + f"{line}\n")["alerts"][0]["advice"]

    def commands_after_do(self, line):
        return parse(block() + f"Do\n{line}\n")["alerts"][0]["suggestions"]

    def test_only_port_is_read_as_a_port_rule(self):
        for word in ("login", "ibpkey"):
            with self.subTest(word=word):
                result = sa.adapt_suggestion(f"semanage {word} -a -t http_port_t -p tcp 8081")
                self.assertEqual((result["kind"], result["reason"], result["fields"]),
                                 ("advanced", sa.REASON_ARGUMENTS, None))

    def test_both_ends_of_the_c1_range_break_every_other_string_sequence(self):
        for introducer in self.STRING_INTRODUCERS:
            # After the low end nothing starts a sequence; the high end is itself an APC introducer.
            for character, expected in (("\x80", "If tyou want"), ("\x9f", "If t")):
                with self.subTest(introducer=repr(introducer), character=repr(character)):
                    self.assertEqual(self.advice(f"If {introducer}t{character}you want\x9c"), expected)

    def test_a_bel_does_not_end_the_other_string_sequences(self):
        for introducer in self.STRING_INTRODUCERS:
            with self.subTest(introducer=repr(introducer)):
                self.assertEqual(self.advice(f"If {introducer}a\x07b\x1b\\you want"), "If you want")

    def test_both_ends_of_the_c1_range_may_hide_letters_of_setenforce(self):
        for character in ("\x80", "\x9f"):
            with self.subTest(character=repr(character)):
                self.assertEqual(sa.adapt_suggestion(f"set{character}xenforce 0")["kind"], "discarded")

    def test_a_type_has_at_most_127_characters_before_underscore_t(self):
        for length, expected in ((127, ("safe", None)), (128, ("advanced", sa.REASON_ARGUMENTS))):
            name = "a" * length + "_t"
            for line in (f"semanage fcontext -a -t {name} /srv/x", f"semanage port -a -t {name} -p tcp 8080"):
                with self.subTest(length=length, line=line):
                    result = sa.adapt_suggestion(line)
                    self.assertEqual((result["kind"], result["reason"]), expected)

    def test_an_assignment_name_may_be_one_letter_but_not_start_with_a_digit(self):
        for line in ("x=1", "x5=1"):
            with self.subTest(line=line):
                self.assertEqual(self.commands_after_do(line), [line])
        for line in ("0x=1", "9x=1"):
            with self.subTest(line=line):
                self.assertEqual(self.commands_after_do(line), [])

    def test_a_placeholder_starts_with_a_capital(self):
        for marker in ("0TYPE", "2TYPE", "9TYPE", "_TYPE"):
            with self.subTest(marker=marker):
                result = sa.adapt_suggestion(f"semanage fcontext -a -t {marker} /srv/x")
                self.assertEqual((result["kind"], result["reason"]), ("advanced", sa.REASON_ARGUMENTS))

    def test_visible_characters_between_the_invisible_ones_are_kept(self):
        for character in ("\u17d4", "\u4e2d", "\ufe8d", "\uffe5", "\u1e00"):
            with self.subTest(character=repr(character)):
                self.assertEqual(self.advice(f"If a {character} b"), f"If a {character} b")
                result = sa.adapt_suggestion(f"restorecon /srv/a{character}b")
                self.assertEqual((result["reason"], result["original"]),
                                 (sa.REASON_SYNTAX, f"restorecon /srv/a{character}b"))


VISIBLE_ASCII = "".join(map(chr, range(0x21, 0x7F)))
LOWER, UPPER, DIGITS = string.ascii_lowercase, string.ascii_uppercase, string.digits


def codes(ranges):
    return {code for first, last in ranges for code in range(first, last + 1)}


# Letters and a digit beyond ASCII (only between quotes do they reach the expressions), and the ways
# to write an argument.
BEYOND_ASCII = "\u00e9\u00f1\u00c9\u00d1\u0663"
WRAPPERS = ("", "'", '"')


def type_rules(written):
    """The two rules that take a type, with `written` as that argument."""
    return (f"semanage fcontext -a -t {written} /srv/x", f"semanage port -a -t {written} -p tcp 8080")


class NinthReviewTests(unittest.TestCase):
    """Ninth review of PR 6a: whole classes of characters instead of single examples."""

    def advice(self, line):
        return parse(block() + f"{line}\n")["alerts"][0]["advice"]

    def test_only_an_ascii_letter_or_digit_splits_setenforce(self):
        for code in range(0x100):
            character = chr(code)
            # `ß` case folds to two ASCII letters.
            kept = character == "ß" or (character.isascii() and character.isalnum())
            with self.subTest(code=hex(code)):
                self.assertEqual(sa.adapt_suggestion(f"set{character}enforce 0")["kind"],
                                 "advanced" if kept else "discarded")

    def test_each_set_of_characters_is_exact_over_all_of_unicode(self):
        everything = "".join(map(chr, range(0x110000)))
        controls = codes(((0x00, 0x1F), (0x7F, 0x9F)))
        invisible, spaces = codes(INVISIBLE_RANGES), codes(SPACE_RANGES)
        for name, pattern, expected in (
                ("controls", sa.CONTROL_CHARS_RE, controls), ("invisible", sa.FORMAT_CHARS_RE, invisible),
                ("spaces", sa.SPACE_CHARS_RE, spaces),
                ("unsafe", sa.UNSAFE_CHARS_RE, controls | invisible | spaces | {0xFFFD})):
            with self.subTest(name=name):
                self.assertEqual({ord(character) for character in pattern.findall(everything)}, expected)

    def assert_port(self, port, safe):
        for quote in WRAPPERS:
            result = sa.adapt_suggestion(f"semanage port -a -t http_port_t -p tcp {quote}{port}{quote}")
            with self.subTest(port=port, quote=quote):
                self.assertEqual(result["kind"], "safe" if safe else "advanced")
                if safe:
                    self.assertEqual(result["fields"]["port"], port)

    def test_every_character_of_a_port_is_a_digit(self):
        for character in " " + VISIBLE_ASCII + BEYOND_ASCII:
            for template in ("{}", "80{}", "{}80", "80-{}", "80-8{}", "{}-80", "8{}-80", "{}0-80"):
                self.assert_port(template.format(character), character in DIGITS)

    def test_each_side_of_a_port_range_has_one_to_five_digits(self):
        for length in range(1, 7):
            number = "9" * length
            for port in (number, f"80-{number}", f"{number}-80", f"{number}-{number}"):
                self.assert_port(port, length <= 5)
        for port in ("80-", "-80", "80--90", "1-2-3"):
            self.assert_port(port, False)

    def assert_types(self, token, reason):
        """Both rules that take a type answer `reason` for `token` (None: safe)."""
        for quote in WRAPPERS:
            for line in type_rules(f"{quote}{token}{quote}"):
                with self.subTest(line=line):
                    result = sa.adapt_suggestion(line)
                    self.assertEqual((result["kind"], result["reason"]),
                                     ("safe" if reason is None else "advanced", reason))

    def test_every_character_of_a_type(self):
        for character in " " + VISIBLE_ASCII + BEYOND_ASCII:
            for template, allowed in (("a{}_t", LOWER + DIGITS + "_"), ("{}a_t", LOWER), ("a_{}", "t"),
                                      ("a{}t", "_")):
                token = template.format(character)
                for quote in WRAPPERS:
                    for line in type_rules(f"{quote}{token}{quote}"):
                        with self.subTest(line=line):
                            self.assertEqual(sa.adapt_suggestion(line)["kind"],
                                             "safe" if character in allowed else "advanced")
        self.assert_types("a_tt", sa.REASON_ARGUMENTS)
        # Underscores count towards the length too.
        self.assert_types("a" + "_" * 130 + "t", sa.REASON_ARGUMENTS)

    def test_every_character_of_a_placeholder(self):
        for character in " " + VISIBLE_ASCII + BEYOND_ASCII:
            for template, allowed in (("A{}", UPPER + DIGITS + "_"), ("{}A", UPPER)):
                token = template.format(character)
                for quote in WRAPPERS:
                    for line in type_rules(f"{quote}{token}{quote}"):
                        with self.subTest(line=line):
                            result = sa.adapt_suggestion(line)
                            self.assertEqual(result["kind"], "advanced")
                            self.assertEqual(result["reason"] == sa.REASON_PLACEHOLDER, character in allowed)

    def test_a_placeholder_has_any_length(self):
        for marker in ("A", "Z", "A" * 200):
            self.assert_types(marker, sa.REASON_PLACEHOLDER)
        self.assert_types("@TYPE", sa.REASON_ARGUMENTS)
        self.assert_types("a_t", None)

    def assert_after_do(self, line, command):
        with self.subTest(line=line):
            suggestions = parse(block() + f"Do\n{line}\n")["alerts"][0]["suggestions"]
            self.assertEqual(suggestions, [line] if command else [])

    def test_every_visible_character_in_a_command_without_prefix(self):
        for character in VISIBLE_ASCII:
            for template, allowed in (
                    ("{}foo -x", LOWER + DIGITS + "_./~"),
                    ("foo{}x -x", LOWER + UPPER + DIGITS + "_.+/~-="),
                    ("foo{} -x", LOWER + UPPER + DIGITS + "_.+/~-=;"),
                    ("{}=1", LOWER + UPPER + "_"),
                    ("a{}=1", LOWER + UPPER + DIGITS + "_=")):
                self.assert_after_do(template.format(character), character in allowed)
            # Any value, but a line that ends like a sentence that announces or asks is prose.
            self.assert_after_do(f"a={character}", character not in ":?")

    def test_a_short_command_and_a_long_value_are_commands(self):
        for line in ("a -x", "foo=abc"):
            self.assert_after_do(line, True)
        for line in ("foo;; -x", "\u00e9foo -x", "fo\u00e9o -x", "\u00e9=1", "a\u00e9=1", "\u0663foo -x"):
            self.assert_after_do(line, False)

    def test_every_control_sequence_is_removed_whole(self):
        sequences = ["m"]
        sequences += [parameter + "m" for parameter in map(chr, range(0x30, 0x40))]
        sequences += [prefix + final for final in map(chr, range(0x40, 0x7F)) for prefix in ("", "1")]
        sequences += ["1" + intermediate + "q" for intermediate in map(chr, range(0x20, 0x30))]
        for introducer in ("\x1b[", "\x9b"):
            for sequence in sequences:
                with self.subTest(sequence=repr(introducer + sequence)):
                    self.assertEqual(self.advice(f"If w{introducer}{sequence}ant"), "If want")

    def test_every_escape_sequence_is_removed_whole(self):
        sequences = [chr(code) for code in range(0x30, 0x7F) if chr(code) != "["]
        sequences += [intermediate + final for intermediate in map(chr, range(0x20, 0x30)) for final in "0B~"]
        for sequence in sequences:
            with self.subTest(sequence=repr(sequence)):
                self.assertEqual(self.advice(f"If w\x1b{sequence}ant"), "If want")

    def test_more_intermediates_than_the_limit_are_not_one_sequence(self):
        self.assertEqual(self.advice("If w\x1b[1" + " " * 17 + "qant"), "If w1 qant")
        self.assertEqual(self.advice("If w\x1b$$$$$Bant"), "If w$$$$$Bant")

    # (introducer, terminators) of every string sequence; the last two are OSC.
    STRINGS = tuple((introducer, ("\x1b\\", "\x9c")) for introducer in
                    ("\x1bP", "\x1b_", "\x1b^", "\x1bX", "\x90", "\x98", "\x9e", "\x9f")) + (
        ("\x1b]", ("\x07", "\x1b\\", "\x9c")), ("\x9d", ("\x07", "\x1b\\", "\x9c")))

    def test_an_empty_string_sequence_is_one_mark_in_a_command(self):
        for introducer, terminators in self.STRINGS:
            for terminator in terminators:
                with self.subTest(sequence=repr(introducer + terminator)):
                    alert = parse(block() + f"# restorecon /srv/a{introducer}{terminator}\n")["alerts"][0]
                    self.assertEqual(alert["suggestions"], ["# restorecon /srv/a\ufffd"])

    def test_only_an_escape_a_line_feed_or_c1_cuts_the_body_of_a_string_sequence(self):
        for introducer, terminators in self.STRINGS:
            cutting = {0x0A, 0x1B, *range(0x80, 0xA0)}
            if "\x07" in terminators:
                cutting.add(0x07)
            for code in set(range(0x100)) - cutting:
                with self.subTest(introducer=repr(introducer), code=hex(code)):
                    self.assertEqual(self.advice(f"If w{introducer}a{chr(code)}b\x9cant"), "If want")

    def confidence_of(self, header):
        alert = parse(header + "\n# restorecon /srv/a\n")["alerts"][0]
        return alert["plugin"], alert["confidence"]

    def test_the_accepted_shapes_of_a_plugin_header(self):
        for written, value in (("0", 0.0), ("5", 5.0), ("50", 50.0), ("100", 100.0), ("100.", 100.0),
                               ("50.1", 50.1), ("50.12", 50.12), ("50.123", 50.123), ("101", None),
                               ("999", None), ("100.001", None)):
            with self.subTest(written=written):
                self.assertEqual(self.confidence_of(f"*** Plugin p ({written} confidence) suggests *"), ("p", value))
        for header in ("****** Plugin p (50 confidence) suggests ******",
                       "***   Plugin p  (50 confidence) suggests    ***",
                       "*** Plugin p(50 confidence) suggests * **"):
            with self.subTest(header=header):
                self.assertEqual(self.confidence_of(header), ("p", 50.0))

    def test_the_rejected_shapes_of_a_plugin_header(self):
        headers = [f"*** Plugin p ({written} confidence) suggests ***"
                   for written in ("", "1000", "0100", "50.1234", ".5", "5..", "-1", "50,5")]
        headers += [
            "** Plugin p (50 confidence) suggests ***", "***Plugin p (50 confidence) suggests ***",
            "x *** Plugin p (50 confidence) suggests ***", "*** Plugin  p (50 confidence) suggests ***",
            "*** Plugin (50 confidence) suggests ***", "*** Plugin p (50  confidence) suggests ***",
            "*** Plugin p (50confidence) suggests ***", "*** Plugin p (50 confidence)  suggests ***",
            "*** Plugin p (50 confidence)suggests ***", "*** Plugin p (50 confidence) suggests***",
            "*** Plugin p (50 confidence) suggests", "*** Plugin p ((50 confidence) suggests ***",
        ]
        # Only ASCII digits are a confidence.
        headers += [f"*** Plugin p ({written} confidence) suggests ***" for written in (
            "\u0663", "\u0665\u0660", "5\u0660", "50.\u0663", "\uff15\uff10")]
        for header in headers:
            with self.subTest(header=header):
                self.assertEqual(self.confidence_of(header), (None, None))

    def summary(self, text):
        """(permission, class, target) of the summary after `from `, None when it is unreadable."""
        result = sa.parse_sealert_output(f"SELinux is preventing /usr/bin/x from {text}\n")
        if not result["alerts"]:
            return None
        alert = result["alerts"][0]
        return alert["permission"], alert["class"], alert["target"]

    def test_the_shapes_of_a_capability_summary(self):
        for noun in ("capability", "capability.", "capabilities", "capabilities."):
            for written, permission in (("sys_admin", "sys_admin"), ("'s'", "s"), ("'a b'", "a b"), ("''", "''")):
                with self.subTest(noun=noun, written=written):
                    self.assertEqual(self.summary(f"using the {written} {noun}"), (permission, "capability", ""))
        for text in ("using the x capability..", "using the  capability", "using the a b capability",
                     "using the x capabilit", "using the x capabilityy", "using the x capabilitys",
                     "using the x capabilitiess", "using  the x capability", "using the x  capability",
                     "x capability", "using the using the x capability"):
            with self.subTest(text=text):
                self.assertIsNone(self.summary(text))

    def test_the_shapes_of_an_access_summary(self):
        for text, expected in (
                ("read access on file /x", ("read", "file", "/x")),
                ("using the read access on file /x", ("read", "file", "/x")),
                ("read accesses on file /x", ("read", "file", "/x")),
                ("'read' access on file /x", ("read", "file", "/x")),
                ("'read, write' accesses on file /x", ("read, write", "file", "/x")),
                ("'' access on file /x", ("''", "file", "/x")),
                ("r access on f t", ("r", "f", "t")),
                ("read access on file", ("read", "file", "")),
                ("read access on file .", ("read", "file", "")),
                ("read access on file /x.", ("read", "file", "/x")),
                ("read access on file /a b..", ("read", "file", "/a b.")),
                ("read access on file  /x", ("read", "file", "/x")),
                ("read access on file  labeled var_t", ("read", "file", "")),
                ("read access on process  labeled x_t", ("read", "process", "")),
                # A class that only starts like an article.
                ("read access on theme /x", ("read", "theme", "/x")),
                ("read access on anon_inode /x", ("read", "anon_inode", "/x")),
                ("read access on the association /x", ("read", "association", "/x"))):
            with self.subTest(text=text):
                self.assertEqual(self.summary(text), expected)
        for text in ("read accesss on file /x", "read accesseses on file /x", "read acces on file /x",
                     "read write access on file /x", "access on file /x", "read  access on file /x",
                     "read access  on file /x", "read access on  file /x", "using the  read access on file /x",
                     "read access on", "using the using the read access on file /x", "read access on the a file",
                     "read access on the the file", "read access on a an file", "read access on the  file",
                     "read access on a  file", "read access on an  file", "read access on the  process labeled x_t",
                     "read access on the", "read access on a", "read access on an", "read access on the."):
            with self.subTest(text=text):
                self.assertIsNone(self.summary(text))


class TenthReviewTests(unittest.TestCase):
    """Tenth review of PR 6a: what is not a sequence, and the expressions themselves."""

    def advice(self, line):
        return parse(block() + f"{line}\n")["alerts"][0]["advice"]

    def test_a_string_introducer_without_escape_starts_no_sequence(self):
        for introducer in ("]", "_", "P", "^", "X"):
            for terminator in ("\x07", "\x1b\\", "\x9c"):
                with self.subTest(sequence=repr(introducer + terminator)):
                    self.assertEqual(self.advice(f"If w{introducer}a{terminator}nt"), f"If w{introducer}ant")

    def test_other_escapes_start_no_string(self):
        for final in ("a", "Z", "0", "\\"):
            for terminator in ("\x1b\\", "\x9c", "\x07"):
                with self.subTest(sequence=repr(final + terminator)):
                    self.assertEqual(self.advice(f"If w\x1b{final}you{terminator}ant"), "If wyouant")

    def test_a_loose_escape_breaks_a_string_sequence(self):
        for introducer, terminators in NinthReviewTests.STRINGS:
            for terminator in terminators:
                for inside, expected in (("a\x1bzb", "If wabnt"), ("a\x1b", "If want")):
                    with self.subTest(sequence=repr(introducer + inside + terminator)):
                        self.assertEqual(self.advice(f"If w{introducer}{inside}{terminator}nt"), expected)

    def test_what_cannot_end_a_sequence_is_kept(self):
        for line, expected in (
                ("If w\x1b[\u00e9ant", "If w\u00e9ant"), ("If w\x1b[1\u00e9ant", "If w1\u00e9ant"),
                ("If w\x9b\u00e9ant", "If w\u00e9ant"), ("If w\x1b\u00e9ant", "If w\u00e9ant"),
                ("If w\x1b[1 0ant", "If w1 0ant"), ("If w\x9b1 0ant", "If w1 0ant")):
            with self.subTest(line=repr(line)):
                self.assertEqual(self.advice(line), expected)

    def test_the_expressions_are_exactly_these(self):
        # Complements the tests of behaviour: any change to these expressions has to be seen here.
        for name, pattern, flags in (
                ("ANSI_RE", (r"(?:\x1b\[|\x9b)[0-?]*[ -/]{0,16}[@-~]"
                             r"|(?:\x1b\]|\x9d)[^\x07\x1b\n\x80-\x9f]*(?:\x07|\x1b\\|\x9c)"
                             r"|(?:\x1b[P_^X]|[\x90\x98\x9e\x9f])[^\x1b\n\x80-\x9f]*(?:\x1b\\|\x9c)"
                             r"|\x1b[ -/]{0,4}[0-~]"), re.UNICODE),
                ("_NOT_COMPACT_RE", r"[^a-z0-9\x1b\x80-\x9f]+", re.UNICODE),
                ("_ESCAPE_RE", r"[\x1b\x80-\x9f]", re.UNICODE),
                ("PLUGIN_RE", r"\*{3,}\s+Plugin (\S+)\s*\((\d{1,3}(?:\.\d{0,3})?) confidence\) suggests\s+\*+",
                 re.ASCII),
                ("CAPABILITY_RE", r"""using the (?:'([^']+)'|(\S+)) capabilit(?:y|ies)\.?""", re.UNICODE),
                ("ACCESS_RE", (r"""(?:using the )?(?:'([^']+)'|(\S+)) access(?:es)? on (?:the |an |a )?"""
                               r"""(?!(?:the|an|a)(?: |$))(\S+)(?: +(.*))?"""), re.UNICODE),
                ("PROGRAM_WORD_RE", r"[a-z0-9_./~][A-Za-z0-9_.+/~-]*;?|[A-Za-z_][A-Za-z0-9_]*=\S*", re.UNICODE),
                ("PORT_SHAPE_RE", r"[0-9]{1,5}(?:-[0-9]{1,5})?", re.ASCII),
                ("TYPE_SHAPE_RE", r"[a-z][a-z0-9_]{0,126}_t", re.ASCII),
                ("PLACEHOLDER_RE", r"[A-Z][A-Z0-9_]*", re.ASCII)):
            with self.subTest(name=name):
                expression = getattr(sa, name)
                self.assertEqual((expression.pattern, expression.flags), (pattern, flags))


class PurityAndCatalogTests(unittest.TestCase):
    def test_no_input_output_subprocess_clock_or_environment(self):
        patchers = forbidden_io()
        for patcher in patchers:
            patcher.start()
        # Not a cleanup: unittest reads the source for a traceback before the cleanups run.
        try:
            for line in PURE_CASES:
                sa.adapt_suggestion(line)
            parsed = sa.parse_sealert_output(SEALERT_THREE)
            for alert in parsed["alerts"]:
                sa.classify_alert_suggestions(alert, {"known_names": KNOWN})
        finally:
            for patcher in reversed(patchers):
                patcher.stop()

    def test_the_module_only_imports_pure_standard_modules_and_the_pure_validators(self):
        # re, heapq, datetime and time only compute (no file, process or network): the heap keeps the
        # newest alerts, datetime tells a real date from one that is not and time gives its moment.
        tree = ast.parse((ROOT / "lib/swayshell/selinux_alerts.py").read_text())
        imported = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.update(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                imported.add(("." * node.level) + (node.module or "") + ":" + ",".join(alias.name for alias in node.names))
        self.assertEqual(imported, {"datetime", "heapq", "re", "time", ".:selinux"})
        names = {node.id for node in ast.walk(tree) if isinstance(node, ast.Name)}
        self.assertFalse(names & {"open", "eval", "exec", "compile", "__import__", "input", "print", "subprocess", "os", "shlex"})

    def test_the_keys_are_in_both_catalogs_and_nowhere_else(self):
        spanish = json.loads((ROOT / "i18n/es.json").read_text())
        english = json.loads((ROOT / "i18n/en.json").read_text())
        for catalog in (spanish, english):
            self.assertEqual({key for key in catalog if key.startswith("selinux.alert.")}, set(sa.ALERT_KEYS))
            for key in sa.ALERT_KEYS:
                self.assertTrue(catalog[key].strip(), key)
        self.assertTrue(sa.ALERT_KEYS.isdisjoint(se.ERROR_KEYS | se.APPLIED_KEYS))
        self.assertEqual(sa.ALERT_KEYS, sa.MESSAGE_KEYS | sa.REASON_KEYS | sa.NORMALIZATION_KEYS)
        self.assertEqual(len(sa.ALERT_KEYS), len(sa.MESSAGE_KEYS) + len(sa.REASON_KEYS) + len(sa.NORMALIZATION_KEYS))

    def test_every_reason_is_reachable(self):
        seen = set()
        samples = ["", None, "a\x00", "x" * 2000, "# # a", "a;b", "'a", "audit2allow -a", "restorecon -Rv /a", "setsebool b true",
                   "semanage fcontext -a -t FILE_TYPE '/a'", "setenforce 0", "a b"]
        for line in samples:
            seen.add(sa.adapt_suggestion(line)["reason"])
        seen.add(sa.classify_alert_suggestions(alert_with("restorecon -R '/srv/a'", "semanage fcontext -a -t x_t '/srv/a'"))[0]["reason"])
        seen.add(sa.classify_alert_suggestions(alert_with("setsebool b 1"))[0]["reason"])
        seen.add(sa.classify_alert_suggestions(alert_with("restorecon /srv"))[0]["reason"])
        seen.add(sa.classify_alert_suggestions(alert_with("setsebool -P secure_mode_insmod 1"),
                                               {"known_names": ["secure_mode_insmod"]})[0]["reason"])
        seen.add(sa.classify_alert_suggestions(
            alert_with("semanage fcontext -a -t httpd_sys_content_t '/home/ana'"))[0]["reason"])
        with patch.object(se, "_ACCOUNTS", FakeAccounts(below={"/srv/roto": se.HomeScanRefused()})):
            seen.add(sa.classify_alert_suggestions(
                alert_with("semanage fcontext -a -t httpd_sys_content_t '/srv/roto(/.*)?'"))[0]["reason"])
        long_path = "/srv/a" + ".b" * 100 + "/" + "x" * 206
        seen.add(sa.classify_alert_suggestions(
            alert_with(f"semanage fcontext -a -t httpd_sys_content_t '{long_path}'"))[0]["reason"])
        self.assertEqual(seen, sa.REASON_KEYS)

    def test_every_normalization_is_reachable(self):
        seen = set()
        for line in ("# /sbin/restorecon -v '/srv/web'", "setsebool b 1"):
            seen.update(sa.adapt_suggestion(line)["normalizations"])
        self.assertEqual(seen, sa.NORMALIZATION_KEYS)


if __name__ == "__main__":
    unittest.main()
