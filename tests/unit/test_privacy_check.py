"""El control `privacy` del CI detecta correos y datos de sesión sin imprimirlos."""
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
import zlib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tests.unit import profile_env  # noqa: F401 - throwaway profile

# isort: split
from tests import privacy_check
from tests.unit.test_ci_workflows import jobs

SCRIPT = ROOT / "tests" / "privacy_check.py"
GIT = "/usr/bin/git"

# Los ejemplos se construyen por partes para que este archivo no sea un hallazgo.
AT = "@"
PERSON = "persona" + AT + "correo-real.es"
NOREPLY = "1+alguien" + AT + "users.noreply.github.com"
ITEM = "abcd1234-ejemplo"
CHAT = "https://claude" + ".ai/chat/" + ITEM
TRAILER = "Claude" + "-Session: " + ITEM
EMAIL_REASON = "correo electrónico"
SESSION_REASON = "dato de sesión de un asistente de IA"


def png(*chunks: tuple[bytes, bytes], tail: bytes = b"") -> bytes:
    body = b"".join(
        len(data).to_bytes(4, "big") + kind + data + zlib.crc32(kind + data).to_bytes(4, "big")
        for kind, data in chunks)
    return privacy_check.PNG_SIGNATURE + body + tail


def jpeg(comment: bytes = b"", pixels: bytes = b"", tail: bytes = b"") -> bytes:
    segments = b"".join(
        b"\xff" + marker + (len(data) + 2).to_bytes(2, "big") + data
        for marker, data in ((b"\xfe", comment), (b"\xda", b"\x00")))
    return b"\xff\xd8" + segments + pixels + b"\xff\x00\xff\xd0" + pixels + b"\xff\xd9" + tail


def webp(*chunks: tuple[bytes, bytes]) -> bytes:
    body = b"".join(
        kind + len(data).to_bytes(4, "little") + data + b"\0" * (len(data) % 2) for kind, data in chunks)
    return b"RIFF" + (len(body) + 4).to_bytes(4, "little") + b"WEBP" + body


class ScanTest(unittest.TestCase):
    def test_emails_are_found(self):
        for text in (PERSON, f"<{PERSON}>", f"mailto:{PERSON}", f"_{PERSON}_", PERSON.replace(AT, "%40"),
                     "\0".join(PERSON), "nombre.apellido+x" + AT + "sub.dominio.org",
                     PERSON.replace(AT, "&#64;"), PERSON.replace(AT, "&#x40;"), PERSON.replace(AT, "&commat;"),
                     PERSON.replace(AT, "%26%2364%3B"), '"persona falsa"' + AT + "correo-real.es",
                     "&quot;persona&quot;" + AT + "correo-real.es", "noreply" + AT + "correo-real.es",
                     "no-reply" + AT + "correo-real.es", PERSON.replace(AT, "%2540"),
                     PERSON.replace(AT, "\\u0040"), PERSON.replace(AT, "\\\\u0040"),
                     PERSON.replace(AT, "%5Cu0040"), PERSON.replace(AT, "\\x40"),
                     PERSON.replace(AT, "\\\\x40"), PERSON.replace(AT, "\\u{40}"),
                     PERSON.replace(AT, "\\u{0040}"), PERSON.replace(AT, "\uff20"),
                     PERSON.replace(AT, "%EF%BC%A0"), PERSON.replace(AT, "&#xFF20;")):
            with self.subTest(text=text.replace(AT, " at ")):
                self.assertEqual([(1, EMAIL_REASON)], privacy_check.scan(text))

    def test_legitimate_addresses_pass(self):
        for text in ("a" + AT + "example.com", "a" + AT + "sub.example.org", "a" + AT + "example.invalid",
                     NOREPLY, "noreply" + AT + "anthropic.com", "git" + AT + "github.com:alguien/repo.git",
                     "icono" + AT + "2x.png", "getty" + AT + "tty1.service", "user" + AT + "1000.service",
                     "uses: actions/checkout" + AT + "3d3c42e5", "npm i paquete" + AT + "1.2.3",
                     "paquete" + AT + "1.2.3-beta.rc", "python" + AT + "3.12.rb", "openssl" + AT + "3.rb",
                     "a" + AT + "override.conf", "git" + AT + "gitlab.com:x/y",
                     "noreply" + AT + "openai.com", "noreply" + AT + "github.com",
                     '"a" + "' + AT + 'correo-real.es"', '["x","' + AT + 'correo-real.es"]',
                     "a\\x40example.com", "a\\u{40}example.com", "a\uff20example.com", 'b"\\x40\\0\\0\\0"'):
            with self.subTest(text=text.replace(AT, " at ")):
                self.assertEqual([], privacy_check.scan(text))

    def test_git_user_passes_only_as_ssh_remote(self):
        address = "git" + AT + "correo-real.es"
        for text in (address + ":alguien/repo.git", address + ":~/repo", address + ":/srv/repo",
                     "ssh://" + address + "/repo.git", "git+ssh://" + address + ":22/repo"):
            with self.subTest(text=text.replace(AT, " at ")):
                self.assertEqual([], privacy_check.scan(text))
        for text in (address, f"<{address}>", "mailto:" + address, address + ": hola",
                     "https://" + address, f"ssh://servidor {address}"):
            with self.subTest(text=text.replace(AT, " at ")):
                self.assertEqual([(1, EMAIL_REASON)], privacy_check.scan(text))

    def test_domain_that_looks_like_a_version_unit_or_file_is_found(self):
        for domain in ("1.2.correo-real.es", "1.2-correo.es", "v2.0.correo-real.es", "correo-real.target",
                       "correo-real.es.target", "correo-real.es.png", "correo-real.es.conf",
                       "correo-real.es-foto.jpg", "correo-real.es.service"):
            with self.subTest(domain=domain):
                self.assertEqual([(1, EMAIL_REASON)], privacy_check.scan("persona" + AT + domain))

    def test_long_local_part_and_numeric_domain_are_found(self):
        for text in ("x" * 100 + AT + "correo-real.es", "persona" + AT + "163.com"):
            with self.subTest(text=text[-12:].replace(AT, " at ")):
                self.assertEqual([(1, EMAIL_REASON)], privacy_check.scan(text))

    def test_third_party_credit_is_allowed_only_in_its_file(self):
        name, domains = next((name, domains) for name, domains in privacy_check.ALLOWED_IN_FILE.items()
                             if name.startswith("shell/icons/"))
        credit = f"autor{AT}{next(iter(domains))}"
        self.assertEqual([], privacy_check.scan(credit, name))
        self.assertEqual([(1, EMAIL_REASON)], privacy_check.scan(credit, "README.md"))

    def test_session_data_is_found(self):
        uuid = "01234567-89ab-cdef-0123-456789abcdef"
        samples = (
            CHAT,
            "claude" + ".ai/code/session_" + ITEM,
            "https://claude" + ".ai/share/" + ITEM,
            "https://chatgpt" + ".com/c/" + ITEM,
            "https://chatgpt" + ".com/share/" + ITEM,
            "https://chatgpt" + ".com/codex/tasks/" + ITEM,
            "https://chat.openai" + ".com/share/" + ITEM,
            "https://gemini.goo" + "gle.com/app/" + ITEM,
            "https://g" + ".co/gemini/share/" + ITEM,
            "https://grok" + ".com/share/" + ITEM,
            "https://www.perplexity" + ".ai/search/" + ITEM,
            "https://copilot.microsoft" + ".com/shares/" + ITEM,
            TRAILER,
            "Codex" + "-Thread-ID: " + ITEM,
            "session_" + "01" + "A1b2" * 6,
            "claude" + " --resume " + uuid,
            "claude" + " -r " + uuid,
            "claude" + " -p --resume " + uuid,
            "claude" + " --model opus --resume " + uuid,
            "codex" + " exec resume " + uuid,
            "claude" + ' --resume="' + uuid + '"',
            "grok" + " --resume " + uuid,
            "claude" + ".ai/code/artifact/" + uuid,
            "opencode" + " --session ses" + "_" + "0a1B" * 6,
            "https://opncd" + ".ai/share/" + ITEM,
            "https://opencode" + ".ai/s/" + ITEM,
            "~/.claude" + "/projects/-home-x-repo/" + uuid + ".jsonl",
            "https://claude" + ".com/code/session_" + ITEM,
            "gemini" + " --resume " + uuid,
            "~/.codex" + "/sessions/2026/01/02/rollout.jsonl",
            "~/.codex" + "/sessions/rollout-2026-01-02.jsonl",
            "/home/x/.codex" + "/sessions/" + uuid + ".jsonl",
        )
        for text in samples:
            with self.subTest(text=text[:12]):
                self.assertEqual([(2, SESSION_REASON)], privacy_check.scan(f"uno\n{text}\n"))

    def test_product_pages_pass(self):
        for text in ("https://claude" + ".ai/install.sh", "https://claude" + ".ai/",
                     "https://chatgpt" + ".com/cdn/assets/a.png", "https://grok" + ".com/images/a.png",
                     "https://claude" + ".ai/code/routines", "https://claude" + ".ai/code/onboarding",
                     "proces" + "ses_" + "abcd1234" * 3,
                     "https://claude" + ".com/code", "~/.codex" + "/sessions/", "gemini" + " --resume latest",
                     "Co-Authored-By: Claude <noreply" + AT + "anthropic.com>"):
            with self.subTest(text=text.replace(AT, " at ")):
                self.assertEqual([], privacy_check.scan(text))


class ImageTest(unittest.TestCase):
    def reasons(self, data: bytes) -> list[str]:
        text = privacy_check.without_pixels(data).decode("utf-8", errors="replace")
        return [reason for _, reason in privacy_check.scan(text)]

    def test_compressed_pixels_are_not_searched(self):
        pixels = f" {PERSON} ".encode()
        for name, data in (("png", png((b"IDAT", pixels), (b"fdAT", pixels), (b"IEND", b""))),
                           ("jpeg", jpeg(pixels=pixels)),
                           ("webp", webp((b"VP8 ", pixels), (b"VP8L", pixels)))):
            with self.subTest(name=name):
                self.assertEqual([], self.reasons(data))

    def test_image_metadata_is_searched(self):
        value = PERSON.encode()
        packed = zlib.compress(value)
        samples = {
            "tEXt": png((b"tEXt", b"Author\0" + value)),
            "zTXt": png((b"zTXt", b"Author\0\0" + packed)),
            "tras el zlib": png((b"zTXt", b"Author\0\0" + zlib.compress(b"limpio") + value)),
            "iTXt": png((b"iTXt", b"Author\0\0\0\0\0" + value)),
            "iTXt comprimido": png((b"iTXt", b"Author\0\x01\0es\0Autor\0" + packed)),
            "iCCP": png((b"iCCP", b"perfil\0\0" + packed)),
            "eXIf": png((b"IDAT", b"x"), (b"eXIf", value)),
            "tras IEND": png((b"IEND", b""), tail=value),
            "PNG cortado": png(tail=value),
            "comentario JPEG": jpeg(comment=value),
            "tras JPEG": jpeg(tail=value),
            "EXIF WEBP": webp((b"VP8 ", b"x"), (b"EXIF", value)),
        }
        for name, data in samples.items():
            with self.subTest(name=name):
                self.assertEqual([EMAIL_REASON], self.reasons(data))

    def test_oversized_compressed_text_fails_closed(self):
        data = png((b"zTXt", b"k\0\0" + zlib.compress(b" " * privacy_check.MAX_TEXT)))
        with self.assertRaises(ValueError):
            privacy_check.without_pixels(data)

    def test_damaged_compressed_text_fails_closed(self):
        packed = zlib.compress(PERSON.encode())
        samples = {
            "zTXt sin final": png((b"zTXt", b"k\0\0" + packed[:-4])),
            "iTXt sin final": png((b"iTXt", b"k\0\x01\0\0\0" + packed[:-4])),
            "suma errónea": png((b"zTXt", b"k\0\0" + packed[:-1] + bytes([packed[-1] ^ 1]))),
            "bloque cortado": png((b"zTXt", b"k\0\0" + packed))[:-8],
            "iCCP sin final": png((b"iCCP", b"k\0\0" + packed[:-4])),
            "iCCP cortado": png((b"iCCP", b"k\0\0" + packed))[:-8],
        }
        for name, data in samples.items():
            with self.subTest(name=name), self.assertRaises((ValueError, zlib.error)):
                privacy_check.without_pixels(data)


class CheckTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory(prefix="sws-privacy-")
        self.addCleanup(temporary.cleanup)
        self.repo = Path(temporary.name)
        self.git("init", "-q")
        self.base = self.commit("base", files={"README.md": "limpio\n"})

    def git(self, *args: str, email: str = NOREPLY, committer: str = NOREPLY) -> str:
        env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": email,
               "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": committer}
        return subprocess.run(  # noqa: S603 - fixed git, test repository
            [GIT, "-C", str(self.repo), "-c", "commit.gpgsign=false", *args],
            capture_output=True, text=True, check=True, timeout=60, env=env).stdout.strip()

    def commit(self, message: str, files: dict[str, str] | None = None, **identity: str) -> str:
        for name, content in (files or {}).items():
            (self.repo / name).write_text(content, encoding="utf-8")
        self.git("add", "-A")
        self.git("commit", "-q", "--allow-empty", "-m", message, **identity)
        return self.git("rev-parse", "HEAD")

    def event(self, content: str) -> str:
        path = self.repo / ".git" / "event.json"
        path.write_text(content, encoding="utf-8")
        return str(path)

    def run_check(self, head: str | None = None, title: str = "Cambio", body: str | None = "",
                  **env: str) -> subprocess.CompletedProcess:
        base = {key: value for key, value in os.environ.items()
                if key not in {"BASE_SHA", "HEAD_SHA", "GITHUB_EVENT_NAME", "GITHUB_EVENT_PATH"}}
        if head:
            event = self.event(json.dumps({"pull_request": {"title": title, "body": body}}))
            base.update(BASE_SHA=self.base, HEAD_SHA=head, GITHUB_EVENT_NAME="pull_request", GITHUB_EVENT_PATH=event)
        return subprocess.run(  # noqa: S603 - this interpreter and the versioned script
            [sys.executable, "-I", str(SCRIPT)], cwd=self.repo, capture_output=True,
            text=True, timeout=60, check=False, env={**base, **env})

    def assert_finding(self, result: subprocess.CompletedProcess, *locations: str):
        self.assertEqual(1, result.returncode, result.stderr)
        for location in locations:
            self.assertIn(location, result.stderr)
        output = result.stdout + result.stderr
        for secret in (PERSON, PERSON.split(AT)[1], CHAT, ITEM):
            self.assertNotIn(secret, output)

    def test_clean_pull_request_passes(self):
        head = self.commit("cambio\n\nCo-Authored-By: Claude <noreply" + AT + "anthropic.com>")
        for body in ("", None):  # GitHub manda null si el PR no tiene cuerpo
            with self.subTest(body=body):
                result = self.run_check(head, body=body)
                self.assertEqual(0, result.returncode, result.stderr)

    def test_file_reports_name_and_line_only(self):
        self.commit("cambio", files={"notas.md": f"uno\n{PERSON}\n{CHAT}\n"})
        self.assert_finding(self.run_check(), "notas.md:2: " + EMAIL_REASON, "notas.md:3: " + SESSION_REASON)

    def test_image_files_report_only_their_metadata(self):
        (self.repo / "limpia.png").write_bytes(png((b"IDAT", f" {PERSON} ".encode())))
        (self.repo / "autor.png").write_bytes(png((b"tEXt", b"Author\0" + PERSON.encode())))
        self.commit("cambio")
        result = self.run_check()
        self.assert_finding(result, "autor.png:")
        self.assertNotIn("limpia.png", result.stderr)

    def test_very_long_line_is_checked_in_time(self):
        self.commit("cambio", files={"largo.txt": "a" * 500_000 + AT})
        result = self.run_check()  # con coste cuadrático agotaría el plazo
        self.assertEqual(0, result.returncode, result.stderr)

    def test_file_name_with_an_address_is_not_printed(self):
        self.commit("cambio", files={PERSON: f"{PERSON}\n"})
        self.assert_finding(self.run_check(), "nombre oculto")

    def test_commit_message_reports_the_hash(self):
        head = self.commit(f"cambio\n\n{TRAILER}\nSigned-off-by: x <{PERSON}>")
        self.assert_finding(self.run_check(head), f"commit {head}: {EMAIL_REASON}",
                            f"commit {head}: {SESSION_REASON}")

    def test_author_and_committer_must_be_github_noreply(self):
        for identity, role in (({"email": PERSON}, "autor"), ({"committer": PERSON}, "confirmante"),
                               ({"email": "noreply" + AT + "anthropic.com"}, "autor")):
            with self.subTest(role=role):
                head = self.commit("cambio", **identity)
                self.assert_finding(self.run_check(head), f"commit {head}: el correo del {role}")
                self.git("reset", "-q", "--hard", self.base)

    def test_github_web_committer_passes(self):
        head = self.commit("cambio", committer="noreply" + AT + "github.com")
        result = self.run_check(head)
        self.assertEqual(0, result.returncode, result.stderr)

    def test_commits_outside_the_pull_request_are_not_checked(self):
        self.base = self.commit("ya integrado", email=PERSON)
        result = self.run_check(self.commit("cambio"))
        self.assertEqual(0, result.returncode, result.stderr)

    def test_title_and_body_are_checked_as_data(self):
        head = self.commit("cambio")
        result = self.run_check(head, title=f"$(touch pwned) {PERSON}", body=f"texto\r\n{CHAT}\r\n")
        self.assert_finding(result, "título del PR, línea 1", "cuerpo del PR, línea 2")
        self.assertFalse((self.repo / "pwned").exists())

    def test_pull_request_without_commit_range_fails(self):
        result = self.run_check(GITHUB_EVENT_NAME="pull_request")
        self.assertEqual(2, result.returncode, result.stderr)

    def test_pull_request_without_readable_title_and_body_fails(self):
        head = self.commit("cambio")
        for content in (None, "", PERSON, "{}", '{"pull_request": {"body": ""}}',
                        '{"pull_request": {"title": "x"}}', '{"pull_request": {"title": null, "body": ""}}',
                        '{"pull_request": {"title": "x", "body": 1}}'):
            with self.subTest(content=(content or "").replace(AT, " at ")):
                path = str(self.repo / "no-existe.json") if content is None else self.event(content)
                result = self.run_check(BASE_SHA=self.base, HEAD_SHA=head, GITHUB_EVENT_NAME="pull_request",
                                        GITHUB_EVENT_PATH=path)
                self.assertEqual(2, result.returncode, result.stderr)
                self.assertNotIn(PERSON, result.stdout + result.stderr)
        result = self.run_check(BASE_SHA=self.base, HEAD_SHA=head, GITHUB_EVENT_NAME="pull_request")
        self.assertEqual(2, result.returncode, result.stderr)

    def test_unknown_commit_fails_closed(self):
        result = self.run_check("0" * 40)
        self.assertEqual(2, result.returncode, result.stderr)


class RepositoryTest(unittest.TestCase):
    def test_the_repository_files_pass(self):
        self.assertEqual([], list(privacy_check.check_files(ROOT)))

    def test_workflow_keeps_third_party_text_out_of_the_log(self):
        text = (ROOT / ".github" / "workflows" / "privacy.yml").read_text(encoding="utf-8")
        block = jobs(text)["privacy"]
        self.assertIn("fetch-depth: 0", block)
        # El registro imprime el `env:` de cada paso: del evento solo pueden entrar los dos commits.
        self.assertEqual(["github.event.pull_request.base.sha", "github.event.pull_request.head.sha"],
                         re.findall(r"github\.event\b[\w.]*", text))
        self.assertEqual(["        run: python3 -I tests/privacy_check.py"],
                         [line for line in block.splitlines() if "run:" in line])


if __name__ == "__main__":
    unittest.main()
