"""El control forbidden-words exceptúa archivos por coincidencia, no archivos enteros."""
import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path
from typing import ClassVar

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tests.unit import profile_env  # noqa: F401 - throwaway profile
from tests.unit.test_ci_workflows import jobs

# Las palabras vigiladas se construyen por partes para que este archivo no las contenga.
WORD_A = "goo" + "gle"
WORD_B = "cloud" + "flare"
OTHER_SYSTEM = "o" + "marchy"
FONT = f"{WORD_A}-noto-color-emoji-fonts"


def job_script() -> str:
    """Devuelve el script del paso «Check forbidden terms» tal como lo ejecuta el CI."""
    text = (ROOT / ".github" / "workflows" / "security.yml").read_text(encoding="utf-8")
    block = jobs(text)["forbidden-words"]
    run = block.split("        run: |\n", 1)[1]
    return textwrap.dedent(run)


def run_check(files: dict[str, str | bytes], env: dict[str, str] | None = None
              ) -> subprocess.CompletedProcess:
    """Ejecuta el control sobre un árbol temporal con esos archivos."""
    with tempfile.TemporaryDirectory(prefix="sws-forbidden-") as tmp:
        for name, content in files.items():
            path = Path(tmp) / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content if isinstance(content, bytes) else content.encode("utf-8"))
        return subprocess.run(  # noqa: S603 - fixed bash, script read from the repo workflow
            ["/usr/bin/bash", "-c", job_script()], cwd=tmp, capture_output=True,
            text=True, errors="replace", timeout=60, check=False, env=env)


class ForbiddenWordsJobTest(unittest.TestCase):
    def test_listed_match_in_listed_file_passes(self):
        result = run_check({"docs/MODULOS.md": f"sudo dnf install {FONT}\n"})
        self.assertEqual(0, result.returncode, result.stderr)

    def test_new_watched_word_in_listed_file_fails(self):
        for extra in (f"{WORD_A}-analytics", WORD_B, f"https://{WORD_A}.com/x", f"{FONT}x"):
            with self.subTest(extra=extra):
                result = run_check({"docs/MODULOS.md": f"sudo dnf install {FONT}\n{extra}\n"})
                self.assertEqual(1, result.returncode, result.stderr)
                self.assertIn(f"./docs/MODULOS.md:2: {extra}", result.stderr)
                self.assertNotIn(f"./docs/MODULOS.md:1: {FONT}\n", result.stderr)

    def test_match_allowed_for_another_file_fails(self):
        result = run_check({"docs/MODULOS.md": f"https://antigravity.{WORD_A}/cli/install.sh\n"})
        self.assertEqual(1, result.returncode, result.stderr)

    def test_watched_word_in_unlisted_file_fails(self):
        result = run_check({"README.md": f"{FONT}\n"})
        self.assertEqual(1, result.returncode, result.stderr)
        self.assertIn(f"./README.md:1: {FONT}", result.stderr)

    def test_the_repository_passes_its_own_check(self):
        listed = subprocess.run(
            ["/usr/bin/git", "ls-files", "-z"], cwd=ROOT, capture_output=True,
            text=True, timeout=60, check=True).stdout.split("\0")
        with tempfile.TemporaryDirectory(prefix="sws-forbidden-") as tmp:
            for name in filter(None, listed):
                source = ROOT / name
                if not source.is_file():
                    continue
                target = Path(tmp) / name
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, target, follow_symlinks=False)
            result = subprocess.run(  # noqa: S603 - fixed bash, script read from the repo workflow
                ["/usr/bin/bash", "-c", job_script()], cwd=tmp, capture_output=True,
                text=True, timeout=120, check=False)
        self.assertEqual(0, result.returncode, result.stderr)

    def test_different_case_in_listed_file_fails(self):
        for extra in (FONT.upper(), FONT.capitalize(), f"{WORD_A.capitalize()}-noto-color-emoji-fonts"):
            with self.subTest(extra=extra):
                result = run_check({"docs/MODULOS.md": f"sudo dnf install {FONT}\n{extra}\n"})
                self.assertEqual(1, result.returncode, result.stderr)
                self.assertIn(f"./docs/MODULOS.md:2: {extra}", result.stderr)

    def test_workflow_itself_is_not_exempt(self):
        for content in (f"echo {WORD_A}\n", f"echo {WORD_B}\n", f"echo {FONT}\n"):
            with self.subTest(content=content):
                result = run_check({".github/workflows/security.yml": content})
                self.assertEqual(1, result.returncode, result.stderr)
                self.assertIn("./.github/workflows/security.yml:1: ", result.stderr)

    def test_other_system_name_in_workflow_fails(self):
        for word in (OTHER_SYSTEM, OTHER_SYSTEM.capitalize(), OTHER_SYSTEM.upper()):
            with self.subTest(word=word):
                result = run_check({".github/workflows/security.yml": f"# x\necho {word}\n"})
                self.assertEqual(1, result.returncode, result.stderr)
                self.assertIn(f"./.github/workflows/security.yml:2:echo {word}", result.stderr)

    def test_error_names_file_line_and_token(self):
        result = run_check({"docs/MODULOS.md": f"uno\ndos\nsudo dnf install {FONT}\n{WORD_B}: x\n"})
        self.assertEqual(1, result.returncode, result.stderr)
        self.assertIn(f"./docs/MODULOS.md:4: {WORD_B}:\n", result.stderr)
        self.assertNotIn("./docs/MODULOS.md:3:", result.stderr)

    def test_backslash_belongs_to_the_token(self):
        # Texto tal como aparece en tests/unit/test_speed_test.py: barras invertidas literales.
        body = f"https://speed\\.{WORD_B}\\.com/__down\\?bytes=\\d+"
        line = f're.fullmatch(r"{body}", url)\n'
        ok = run_check({"tests/unit/test_speed_test.py": line})
        self.assertEqual(0, ok.returncode, ok.stderr)
        bad = run_check({"tests/unit/test_speed_test.py": f'{line}r = "{body}x"\n'})
        self.assertEqual(1, bad.returncode, bad.stderr)
        self.assertIn(f'./tests/unit/test_speed_test.py:2: "{body}x"', bad.stderr)

    def test_bracketed_words_in_workflow_do_not_trigger(self):
        text = (ROOT / ".github" / "workflows" / "security.yml").read_text(encoding="utf-8")
        result = run_check({".github/workflows/security.yml": text})
        self.assertEqual(0, result.returncode, result.stderr)

    def test_token_is_not_cut_by_url_characters(self):
        speed = f"https://speed.{WORD_B}.com"
        for tail in ("%2F@otro.host", "?x=1", "#frag", "=y", "+z", "~u", "/__up?bytes=1", "&a=b"):
            with self.subTest(tail=tail):
                result = run_check({"shell/core/SpeedModel.js": f'var BASE_URL = "{speed}";\n'
                                    f"var X = {speed}{tail}\n"})
                self.assertEqual(1, result.returncode, result.stderr)
                self.assertIn(f"./shell/core/SpeedModel.js:2: {speed}{tail}", result.stderr)

    def test_any_punctuation_glued_to_an_allowed_url_fails(self):
        # El token es la secuencia maxima sin espacios: ni ; , ' ( ) [ ] ni nada pegado a una
        # direccion permitida la corta para dejar pasar lo que sigue.
        cases = {
            "shell/icons/CREDITS": (f"https://antigravity.{WORD_A}/", "  antigravity.svg -> {}\n"),
            "docs/STARTMENU.md": (f"https://antigravity.{WORD_A}/cli/install.sh", "`{}`,\n"),
            "shell/modules/startmenu/maintenance.py": (
                f"https://antigravity.{WORD_A}/", '    "antigravity": "{}",\n'),
        }
        for name, (url, template) in cases.items():
            ok = run_check({name: template.format(url)})
            self.assertEqual(0, ok.returncode, f"{name}: {ok.stderr}")
            for char in ";,'()[]":
                for token in (f"{url}{char}", f"{char}{url}", f"{url}{char}v=2",
                              f"{url}{char}https://otro.host/"):
                    with self.subTest(name=name, token=token):
                        result = run_check({name: template.format(url) + f"x {token}\n"})
                        self.assertEqual(1, result.returncode, result.stderr)
                        self.assertIn(f"./{name}:2: {token}\n", result.stderr)
                        self.assertNotIn(f"./{name}:1:", result.stderr)

    def test_punctuation_changes_which_token_is_allowed(self):
        # Cada excepcion es el token exacto con su puntuacion: sin la coma o con otra, falla.
        for name, text in (("docs/STARTMENU.md", f"`https://antigravity.{WORD_A}/cli/install.sh`"),
                           ("shell/core/SwayKeys.js", f'"{WORD_A}-chrome-stable"'),
                           ("tests/unit/test_install.py", f'"{WORD_A}-chrome"')):
            with self.subTest(name=name):
                result = run_check({name: f"{text}\n"})
                self.assertEqual(1, result.returncode, result.stderr)
                self.assertIn(f"./{name}:1: {text}\n", result.stderr)

    def test_trailing_colon_is_kept_in_the_token(self):
        result = run_check({"docs/MODULOS.md": f"sudo dnf install {FONT}\n{FONT}:\n"})
        self.assertEqual(1, result.returncode, result.stderr)
        self.assertIn(f"./docs/MODULOS.md:2: {FONT}:", result.stderr)

    def test_bare_word_does_not_inherit_a_listed_value(self):
        key = f'"network.dns_{WORD_A}": "{WORD_A.capitalize()}"'
        ok = run_check({"i18n/en.json": f"{{\n  {key},\n  \"x\": \"y\"\n}}\n"})
        self.assertEqual(0, ok.returncode, ok.stderr)
        for line in (f'"x": "{WORD_A.capitalize()} Drive"', f'"x": "{WORD_A.capitalize()}"',
                     f'"x": "Powered by {WORD_B.capitalize()}"'):
            with self.subTest(line=line):
                result = run_check({"i18n/en.json": f"{{\n  {key},\n  {line}\n}}\n"})
                self.assertEqual(1, result.returncode, result.stderr)

    def test_license_only_allows_the_exact_no_endorsement_clause(self):
        name = "shell/icons/licenses/BSD-3-Clause-chromium.txt"
        clause = f"//    * Neither the name of {WORD_A.capitalize()} LLC nor the names of its"
        ok = run_check({name: f"// uno\n{clause}\n// dos\n"})
        self.assertEqual(0, ok.returncode, ok.stderr)
        for other in (f"// Copyright {WORD_A.capitalize()} LLC", f"// {WORD_A.capitalize()}",
                      f"{clause} x", f"// {clause}", f"// otra frase con {WORD_A.capitalize()} dentro"):
            with self.subTest(other=other):
                result = run_check({name: f"{clause}\n{other}\n"})
                self.assertEqual(1, result.returncode, result.stderr)
                self.assertIn(f"./{name}:2: ", result.stderr)
                self.assertNotIn(f"./{name}:1:", result.stderr)

    # --- #437: archivos con bytes NUL -------------------------------------------------------

    def test_text_file_with_nul_bytes_is_still_checked(self):
        for name, content in (
                ("docs/NOTAS.md", f"a\0b\n{WORD_A}\n".encode()),
                ("docs/NOTAS.md", f"{WORD_B}\0\n".encode()),
                ("scripts/x.sh", f"\0\0echo {WORD_A}-chrome\n".encode()),
                ("README.md", f"\0{WORD_A.upper()}\n".encode())):
            with self.subTest(name=name, content=content):
                result = run_check({name: content})
                self.assertEqual(1, result.returncode, result.stderr)
                self.assertIn(f"./{name}:", result.stderr)

    def test_other_system_name_in_a_file_with_nul_bytes_fails(self):
        result = run_check({"docs/NOTAS.md": f"ok\n\0{OTHER_SYSTEM}\n".encode()})
        self.assertEqual(1, result.returncode, result.stderr)
        self.assertIn("./docs/NOTAS.md:2:", result.stderr)

    def test_words_split_by_nul_bytes_are_found_in_utf16_text(self):
        # UTF-16 (o\0m\0a...) parte la palabra con los \001: se cuenta tambien sin NUL.
        # Cada palabra la detecta su control y el mensaje dice cual: el nombre del otro sistema
        # en la primera comprobacion, las palabras vigiladas en la segunda (lista de excepciones).
        first = ("termino prohibido detectado en el repositorio",
                 "./README.md: termino prohibido oculto por bytes NUL")
        second = ("apariciones no permitidas fuera de la lista de excepciones",
                  "./README.md: palabra vigilada oculta por bytes NUL")
        for word, (header, line), (other, _) in (
                (OTHER_SYSTEM, first, second), (WORD_A, second, first), (WORD_B, second, first)):
            for codec in ("utf-16-le", "utf-16-be"):
                with self.subTest(word=word, codec=codec):
                    result = run_check({"README.md": f"ok {word}\n".encode(codec)})
                    self.assertEqual(1, result.returncode, result.stderr)
                    self.assertIn(header, result.stderr)
                    self.assertIn(line, result.stderr)
                    self.assertNotIn(other, result.stderr)
        # Un UTF-16 sin palabras vigiladas, y un NUL entre otras palabras, siguen limpios.
        result = run_check({"README.md": "hola mundo\n".encode("utf-16-le")})
        self.assertEqual(0, result.returncode, result.stderr)

    def test_utf16_text_hides_the_other_system_name_in_an_image_too(self):
        result = run_check({"assets/x.png": b"\x89PNG\r\n\x1a\n\0" + OTHER_SYSTEM.encode("utf-16-le")})
        self.assertEqual(1, result.returncode, result.stderr)
        self.assertIn("./assets/x.png: termino prohibido oculto por bytes NUL", result.stderr)

    def test_nul_belongs_to_the_token(self):
        # Un NUL pegado a un token permitido es otro token: no lo cuela ni lo corta.
        for tail in ("\0x", "\0", "\0\0"):
            with self.subTest(tail=tail):
                result = run_check({"docs/MODULOS.md": f"sudo dnf install {FONT}\n{FONT}{tail}\n".encode()})
                self.assertEqual(1, result.returncode, result.stderr)
                self.assertIn(f"./docs/MODULOS.md:2: {FONT}{tail.replace(chr(0), '<NUL|^A>')}", result.stderr)
                self.assertNotIn("./docs/MODULOS.md:1:", result.stderr)

    def test_nul_counts_as_a_character_in_an_exact_line(self):
        # La linea de i18n debe ser exacta: un NUL al inicio, en medio o al final no la
        # deja pasar (bash descarta los NUL de $(...), asi que se comprueba con \001).
        key, val = f'"network.dns_{WORD_A}":', f'"{WORD_A.capitalize()}",'
        line = f"  {key} {val}"
        for name in ("i18n/en.json", "i18n/es.json"):
            ok = run_check({name: f"{{\n{line}\n}}\n".encode()})
            self.assertEqual(0, ok.returncode, f"{name}: {ok.stderr}")
            for bad in (f"\0{line}", f" \0 {line[2:]}", f"  {key}\0 {val}", f"{line}\0"):
                with self.subTest(name=name, line=bad):
                    result = run_check({name: f"{{\n{bad}\n}}\n".encode()})
                    self.assertEqual(1, result.returncode, result.stderr)
                    self.assertIn(f"./{name}:2: ", result.stderr)

    def test_log_output_is_bounded_and_escaped(self):
        # Un binario de cientos de KB sin saltos de linea y con bytes de control: el registro
        # solo lleva un trozo acotado de cada coincidencia, con lo no imprimible escapado.
        blob = b"\x1b[31m\x07\x00\xff" * 50_000 + OTHER_SYSTEM.encode() + b"\x1b]0;x\x07\x00\xe9" * 50_000
        result = run_check({"datos.bin": blob})
        self.assertEqual(1, result.returncode, result.stderr)
        self.assertIn("./datos.bin:1:", result.stderr)
        self.assertLess(len(result.stderr), 1000, len(result.stderr))
        for char in result.stderr:
            self.assertTrue(char == "\n" or " " <= char <= "~", repr(char))
        self.assertIn("<NUL|^A>", result.stderr)
        self.assertIn("^[", result.stderr)
        self.assertIn("M-", result.stderr)

    def test_a_real_x01_byte_is_not_shown_as_a_false_nul(self):
        # El paso cambia NUL por \001, asi que ambos bytes salen con la misma marca <NUL|^A>,
        # que dice que puede ser cualquiera de los dos; nunca un "<NUL>" que afirme un NUL.
        result = run_check({"datos.bin": b"a\x01" + OTHER_SYSTEM.encode() + b"\n"})
        self.assertEqual(1, result.returncode, result.stderr)
        self.assertIn("a<NUL|^A>" + OTHER_SYSTEM, result.stderr)
        self.assertNotIn("<NUL>", result.stderr)

    def assert_log_is_clean(self, result, limit):
        self.assertEqual(1, result.returncode, result.stderr)
        self.assertLess(len(result.stderr), limit, len(result.stderr))
        for char in result.stderr:
            self.assertTrue(char == "\n" or " " <= char <= "~", repr(char))

    def test_exception_check_log_is_bounded_and_escaped(self):
        # Segundo control: un binario que no es imagen, con la palabra vigilada dentro de una
        # secuencia larga sin espacios, bytes de control y NUL, en un archivo de la lista de
        # excepciones o fuera de ella: solo sale un trozo acotado y escapado.
        blob = (b"\x1b[31m\x07\x00\xff" * 1000 + WORD_A.encode()
                + b"\x1b]0;x\x07\x00\xe9" * 1000)
        for name in ("datos.bin", "i18n/en.json", "shell/icons/licenses/BSD-3-Clause-chromium.txt"):
            with self.subTest(name=name):
                result = run_check({name: blob})
                self.assert_log_is_clean(result, 1000)
                self.assertIn(f"{name}:1:", result.stderr.replace("./", ""))
                self.assertIn("<NUL|^A>", result.stderr)
                self.assertIn("^[", result.stderr)

    def test_many_repetitions_show_five_per_file_and_a_summary_in_both_checks(self):
        # 20.000 apariciones en un mismo archivo (una por linea, y separadas por NUL): el
        # registro lleva como mucho 5 por archivo mas una linea "... y N mas".
        cases = (
            ("primera", "datos.bin", f"{OTHER_SYSTEM}\n" * 20_000, 19_995),
            ("primera", "datos.bin", (OTHER_SYSTEM + "\0") * 20_000, None),
            ("segunda", "datos.bin", f"{WORD_A}\n" * 20_000, 19_995),
            ("segunda", "i18n/en.json", f"{WORD_A}\n" * 20_000, 19_995),
            ("segunda", "datos.bin", (WORD_A + "\0 ") * 20_000, None),
        )
        for check, name, content, more in cases:
            with self.subTest(check=check, name=name, more=more):
                result = run_check({name: content.encode()})
                self.assert_log_is_clean(result, 2500)
                shown = [ln for ln in result.stderr.splitlines() if ln.startswith(f"./{name}:")]
                summary = [ln for ln in shown if " ... y " in ln]
                self.assertEqual(6, len(shown), result.stderr)
                self.assertEqual(1, len(summary), result.stderr)
                if more is not None:
                    self.assertEqual(f"./{name}: ... y {more} mas", summary[0])
                else:
                    self.assertRegex(summary[0], r": \.\.\. y [1-9][0-9]* mas$")
        # Con cinco apariciones o menos no hay linea de resumen.
        result = run_check({"datos.bin": f"{OTHER_SYSTEM}\n" * 5})
        self.assertNotIn("...", result.stderr)
        self.assertEqual(5, result.stderr.count("./datos.bin:"), result.stderr)

    def test_a_long_path_keeps_its_line_number_and_the_match_in_both_checks(self):
        # El numero de linea y el separador se conservan siempre (el nombre se corta a 200 bytes),
        # tambien con rutas de unos 195 caracteres o mas largas que ese limite.
        for total in (195, 197, 250):
            directory = "/".join("d" * 60 for _ in range(3))
            name = f"{directory}/{'f' * (total - len(directory) - 4)}.md"
            self.assertEqual(total, len(name))
            label = f"./{name}"[:200]
            for check, word in (("primera", OTHER_SYSTEM), ("segunda", WORD_A)):
                with self.subTest(total=total, check=check):
                    result = run_check({name: f"{word}\n".encode()})
                    self.assert_log_is_clean(result, 1500)
                    self.assertIn(f"{label}:1:", result.stderr)
                    self.assertIn(word, result.stderr.lower())

    def test_control_characters_in_a_file_name_are_escaped_in_the_log(self):
        result = run_check({"a\x1b[2Jb.md": f"{OTHER_SYSTEM}\n".encode()})
        self.assertEqual(1, result.returncode, result.stderr)
        self.assertNotIn("\x1b", result.stderr)
        # Lo mismo en el control de excepciones, con un binario que no es imagen.
        result = run_check({"a\x1b[2Jb.bin": b"\0" + WORD_A.encode() + b"\0\n"})
        self.assert_log_is_clean(result, 1000)
        self.assertIn("apariciones no permitidas", result.stderr)

    def test_non_ascii_file_name_is_escaped_in_both_checks(self):
        # Una unica funcion sanea los nombres: el registro es solo ASCII, tambien el de la
        # segunda comprobacion (ñ en UTF-8 sale como M-CM-1).
        for content, expected in ((OTHER_SYSTEM, "primera"), (f"\0{WORD_A}\0", "segunda")):
            with self.subTest(check=expected):
                result = run_check({"ñ.bin": content.encode()})
                self.assert_log_is_clean(result, 1000)
                self.assertIn("M-CM-1.bin", result.stderr)

    def test_read_error_after_the_readable_check_fails_the_step(self):
        # Un fallo de lectura posterior a la comprobacion -r (aqui, un tr falso que sale con
        # error) no deja el archivo por limpio: hace fallar el paso.
        with tempfile.TemporaryDirectory(prefix="sws-forbidden-bin-") as tmp:
            fake = Path(tmp) / "tr"
            fake.write_text("#!/usr/bin/bash\nexit 1\n", encoding="utf-8")
            fake.chmod(0o755)
            env = {**os.environ, "PATH": f"{tmp}:{os.environ['PATH']}"}
            result = run_check({"docs/NOTAS.md": "limpio\n"}, env=env)
        self.assertEqual(1, result.returncode, result.stderr)
        self.assertIn("no se pudo leer o revisar", result.stderr)

    def test_failed_nul_count_fails_the_step(self):
        # El recuento sin NUL (tr -d '\0') es la unica llamada a tr con -d: un tr falso que
        # solo falla con -d deja pasar la lectura y el escaneo, y debe hacer fallar el paso.
        script = '#!/usr/bin/bash\nfor a in "$@"; do [[ "$a" == -d ]] && exit 1; done\nexec /usr/bin/tr "$@"\n'
        with tempfile.TemporaryDirectory(prefix="sws-forbidden-bin-") as tmp:
            fake = Path(tmp) / "tr"
            fake.write_text(script, encoding="utf-8")
            fake.chmod(0o755)
            env = {**os.environ, "PATH": f"{tmp}:{os.environ['PATH']}"}
            result = run_check({"docs/NOTAS.md": "limpio\n"}, env=env)
        self.assertEqual(1, result.returncode, result.stderr)
        self.assertIn("no se pudo leer o revisar", result.stderr)

    def test_nul_in_a_file_without_watched_words_passes(self):
        result = run_check({"docs/NOTAS.md": b"uno\0dos\n", "datos.bin": bytes(range(256))})
        self.assertEqual(0, result.returncode, result.stderr)

    # Las tres unicas rutas exentas de la lista de excepciones (y solo con firma JPEG).
    EXEMPT_IMAGES = (
        "assets/wallpapers/swayshell-aurora-acantilado.jpeg",
        "assets/wallpapers/swayshell-aurora-fiordo.jpeg",
        "assets/wallpapers/swayshell-cristal-fluido.jpeg",
    )
    JPEG = b"\xff\xd8\xff\xe1\0\x10Exif\0\0"
    # Imagenes con firma valida de su formato, en cualquier otro sitio: no estan exentas.
    OTHER_IMAGES: ClassVar[dict[str, bytes]] = {
        "shell/icons/web/a.png": b"\x89PNG\r\n\x1a\n\0\0\0\rIHDR",
        "docs/x.png": b"\x89PNG\r\n\x1a\n\0\0\0\rIHDR",
        "assets/wallpapers/b.jpeg": JPEG,
        "assets/wallpapers/c.JPG": b"\xff\xd8\xff\xe0\0\x10JFIF\0",
        "assets/d.gif": b"GIF89a\0\0",
        "assets/e.webp": b"RIFF\x10\0\0\0WEBPVP8 ",
        "assets/f.ico": b"\0\0\x01\0\x01\0",
        "shell/a.ico": b"\0\0\x01\0",
    }

    def test_exempt_wallpapers_with_watched_words_in_their_bytes_pass_the_exception_check(self):
        # Los metadatos de un JPEG pueden nombrar a la herramienta: estos tres fondos solo quedan
        # fuera de la lista de excepciones, no de la busqueda del nombre del otro sistema.
        words = f"{WORD_A} {WORD_B} {WORD_A.capitalize()}".encode()
        for name in self.EXEMPT_IMAGES:
            with self.subTest(name=name):
                result = run_check({name: self.JPEG + b"\0\0" + words + b"\0\n"})
                self.assertEqual(0, result.returncode, result.stderr)

    def test_any_other_image_is_checked_against_the_exception_list_as_text(self):
        # Una imagen con firma valida fuera de las tres rutas exactas no se salta la lista.
        words = f"{WORD_A}-analytics".encode()
        for name, header in self.OTHER_IMAGES.items():
            with self.subTest(name=name):
                content = header + b"\0\0" + words + b"\0\n"
                # La linea sale del contenido: la firma PNG ya lleva saltos de linea.
                line = content.count(b"\n", 0, content.index(words)) + 1
                result = run_check({name: content})
                self.assertEqual(1, result.returncode, result.stderr)
                self.assertIn(f"./{name}:{line}: ", result.stderr)

    def test_other_system_name_in_an_image_fails(self):
        images = {**self.OTHER_IMAGES, **{name: self.JPEG for name in self.EXEMPT_IMAGES}}
        for name, header in images.items():
            for word in (OTHER_SYSTEM, OTHER_SYSTEM.upper()):
                with self.subTest(name=name, word=word):
                    result = run_check({name: header + b"\0\0" + word.encode() + b"\0\n"})
                    self.assertEqual(1, result.returncode, result.stderr)
                    self.assertIn(f"./{name}:", result.stderr)

    def test_png_with_signature_and_the_other_system_name_as_text_fails(self):
        result = run_check({"assets/a.png": b"\x89PNG\r\n\x1a\n" + OTHER_SYSTEM.encode() + b"\n"})
        self.assertEqual(1, result.returncode, result.stderr)
        self.assertIn("./assets/a.png:", result.stderr)

    def test_wallpaper_exemption_needs_the_exact_path_and_the_jpeg_signature(self):
        words = f"{WORD_A}\n".encode()
        exact = self.EXEMPT_IMAGES[0]
        for name, content in (
                (exact, words),                                      # texto con la ruta exenta
                (exact, b"\xff\xd8\0" + words),                      # firma incompleta
                (exact, b"\x89PNG\r\n\x1a\n\0" + words),             # firma de otro formato
                (exact, b""),                                        # vacio
                (exact, b"\xff\xd8"),                                # truncado, sin palabra
                (exact.upper().replace("ASSETS", "assets"), self.JPEG + words),  # otra mayuscula
                (exact + ".txt", self.JPEG + words),                 # otra extension
                (exact.replace("assets/wallpapers", "assets"), self.JPEG + words),  # otra carpeta
                ("x/" + exact, self.JPEG + words),                   # ruta anidada
                (exact.replace("acantilado", "otro"), self.JPEG + words),
                ("shell/icons/web/b.png", b"\xff\xd8\xff\0" + words),
                ("assets/h.webp", b"RIFF\x10\0\0\0WAVEfmt " + words),
                ("assets/f.txt", b"\x89PNG\r\n\x1a\n\0" + words)):
            with self.subTest(name=name):
                result = run_check({name: content})
                if content.endswith(words):
                    self.assertEqual(1, result.returncode, result.stderr)
                    self.assertIn(f"./{name}:", result.stderr)
                else:
                    self.assertEqual(0, result.returncode, result.stderr)

    def test_other_files_are_still_checked_next_to_images(self):
        jpeg = self.JPEG + WORD_A.encode()
        result = run_check({self.EXEMPT_IMAGES[0]: jpeg, "README.md": f"{WORD_B}\n"})
        self.assertEqual(1, result.returncode, result.stderr)
        self.assertIn(f"./README.md:1: {WORD_B}", result.stderr)
        self.assertNotIn("swayshell-aurora", result.stderr)

    def test_log_escapes_utf8_as_documented(self):
        # El registro es solo ASCII por diseno: el UTF-8 imprimible sale en notacion M-.
        result = run_check({"README.md": f"ñá{WORD_B}\n"})
        self.assertEqual(1, result.returncode, result.stderr)
        self.assertIn(f"./README.md:1: M-CM-1M-CM-!{WORD_B}", result.stderr)

    def test_unreadable_file_fails_the_step(self):
        if os.geteuid() == 0:
            self.skipTest("root lee cualquier archivo")
        for name, content in (("docs/NOTAS.md", b"limpio\n"),
                              ("assets/a.png", b"\x89PNG\r\n\x1a\n\0")):
            with self.subTest(name=name), tempfile.TemporaryDirectory(prefix="sws-forbidden-") as tmp:
                for other, data in ((name, content), ("README.md", b"limpio\n")):
                    path = Path(tmp) / other
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_bytes(data)
                (Path(tmp) / name).chmod(0)
                result = subprocess.run(  # noqa: S603 - fixed bash, script read from the repo workflow
                    ["/usr/bin/bash", "-c", job_script()], cwd=tmp, capture_output=True,
                    text=True, errors="replace", timeout=60, check=False)
            self.assertEqual(1, result.returncode, result.stderr)
            self.assertIn(f"no se puede leer ./{name}", result.stderr)

    def test_empty_tree_fails_but_a_tree_of_only_images_passes(self):
        empty = run_check({})
        self.assertEqual(1, empty.returncode, empty.stderr)
        self.assertIn("no hay archivos que revisar", empty.stderr)
        # Solo el directorio .git cuenta como vacio: find lo poda y no encuentra nada.
        only_git = run_check({".git/config": "x\n"})
        self.assertEqual(1, only_git.returncode, only_git.stderr)
        self.assertIn("no hay archivos que revisar", only_git.stderr)
        only_image = run_check({self.EXEMPT_IMAGES[0]: self.JPEG + WORD_A.encode()})
        self.assertEqual(0, only_image.returncode, only_image.stderr)

    def test_find_failure_in_the_process_substitution_fails_the_step(self):
        # Un find que lista un archivo y despues falla no debe dejar pasar el paso en silencio.
        with tempfile.TemporaryDirectory(prefix="sws-fakebin-") as fake:
            find = Path(fake) / "find"
            find.write_text("#!/usr/bin/bash\nprintf './README.md\\0'\nexit 2\n", encoding="utf-8")
            find.chmod(0o700)
            env = {"PATH": f"{fake}:/usr/bin:/bin", "LC_ALL": "C"}
            result = run_check({"README.md": "limpio\n"}, env=env)
        self.assertEqual(1, result.returncode, result.stderr)
        self.assertIn("no se pudo listar el arbol de archivos", result.stderr)

    # --- #438: cada excepcion es un literal que existe hoy -----------------------------------

    def test_chrome_in_startmenu_packages_test_is_not_a_family_of_names(self):
        name = "tests/unit/test_startmenu_packages.py"
        ok = run_check({name: (f'"available": lambda path: path in {{chromium, "/usr/bin/{WORD_A}-chrome"}},\n'
                               f'"available": lambda path: path == "/usr/bin/{WORD_A}-chrome",\n'
                               f'("/usr/bin/{WORD_A}-chrome-stable", "https://x",\n')})
        self.assertEqual(0, ok.returncode, ok.stderr)
        for text in (f'"/usr/bin/{WORD_A}-chrome-stable",', f'"/usr/bin/{WORD_A}-chrome-beta",',
                     f'"/usr/bin/{WORD_A}-chrome-unstable",', f'("/usr/bin/{WORD_A}-chrome",',
                     f'("/usr/bin/{WORD_A}-chrome-beta",', f'"/usr/bin/{WORD_A}-chrome"),',
                     f'"/usr/bin/{WORD_A}-chrome-stable"}},'):
            with self.subTest(text=text):
                result = run_check({name: f"{text}\n"})
                self.assertEqual(1, result.returncode, result.stderr)
                self.assertIn(f"./{name}:1: {text}", result.stderr)

    def test_fonts_in_docs_match_code_test_keep_their_own_punctuation(self):
        name = "tests/unit/test_docs_match_code.py"
        symbols = f"{WORD_A}-noto-sans-symbols-2-fonts"
        emoji = f"{WORD_A}-noto-color-emoji-fonts"
        ok = run_check({name: f'fonts, {{"cascadia", "{symbols}",\n               "{emoji}"}})\n'})
        self.assertEqual(0, ok.returncode, ok.stderr)
        for text in (f'"{symbols}"}})', f'"{emoji}",', f'"{symbols}"', f'"{emoji}"', f'"{symbols}"),',
                     f'"{emoji}"}}'):
            with self.subTest(text=text):
                result = run_check({name: f"{text}\n"})
                self.assertEqual(1, result.returncode, result.stderr)
                self.assertIn(f"./{name}:1: {text}", result.stderr)

    def test_i18n_line_needs_each_key_and_value_with_its_comma(self):
        cf, g = WORD_B, WORD_A
        key_cf, key_g = f'"network.dns_{cf}":', f'"network.dns_{g}":'
        val_cf, val_g = f'"{cf.capitalize()}"', f'"{g.capitalize()}"'
        for name in ("i18n/en.json", "i18n/es.json"):
            ok = run_check({name: f"{{\n  {key_cf} {val_cf},\n  {key_g} {val_g},\n  \"x\": 1\n}}\n"})
            self.assertEqual(0, ok.returncode, f"{name}: {ok.stderr}")
            for line in (f"  {key_cf} {val_cf}",             # sin la coma final
                         f"  {key_g} {val_g}",
                         f"  {key_cf} {val_g},",             # valor del otro
                         f"  {key_g} {val_cf},",
                         f"    {key_g} {val_g},",            # otra sangria
                         f"  {key_g} {val_g}, ",            # espacio final
                         f"  {key_g} {val_g},,"):
                with self.subTest(name=name, line=line):
                    result = run_check({name: f"{{\n{line}\n}}\n"})
                    self.assertEqual(1, result.returncode, result.stderr)
                    self.assertIn(f"./{name}:2: ", result.stderr)

    def test_speed_urls_are_only_allowed_where_they_exist(self):
        name = "tests/unit/test_speed_test.py"
        base = f"https://speed.{WORD_B}.com"
        real = (f'url == "{base}/__up"\n',
                f'self.assertEqual(lat.count("{base}/__down?bytes=0"), 21)\n',
                f'self.assertEqual(first.count("{base}/__down?bytes=0"), 1)\n',
                f'self.assertEqual(down.count("{base}/__down?bytes=100000"), 1)\n',
                f'self.assertEqual(final_down.count("{base}/__down?bytes=50000000"), 1)\n',
                f'urls = [arg for arg in args if arg.startswith("{base}/")]\n',
                f'if urls[0] == "{base}/__down?bytes=0":\n',
                f'elif urls[0].startswith("{base}/__down?bytes="):\n',
                f'elif urls == ["{base}/__up"]:\n')
        for line in real:
            with self.subTest(real=line):
                ok = run_check({name: line})
                self.assertEqual(0, ok.returncode, ok.stderr)
        for text in (f'"{base}"', f'"{base}/"', f'"{base}/__up":', f'"{base}/__down?bytes=0"',
                     f'"{base}/__down?bytes=7":', f'"{base}/__down?bytes=":', f'["{base}/__down?bytes=0"]:',
                     f'x.count("{base}/__up"),', f'self.assertEqual(lat.count("{base}/__up"),',
                     f'self.assertEqual(down.count("{base}/__down?bytes=0"),',
                     f'self.assertEqual(lat.count("{base}/__down?bytes=100000"),',
                     f'arg.startswith("{base}/__up")]', f'urls[0].startswith("{base}/"):'):
            with self.subTest(text=text):
                result = run_check({name: f"{text}\n"})
                self.assertEqual(1, result.returncode, result.stderr)
                self.assertIn(f"./{name}:1: ", result.stderr)

    def test_dns_keys_in_panel_keep_their_own_punctuation(self):
        name = "shell/modules/network/Panel.qml"
        cf, g = f'"network.dns_{WORD_B}"', f'"network.dns_{WORD_A}"'
        good = run_check({name: f'{{mode: "public_1", labelKey: {cf}}},\n'
                                f'{{mode: "public_8", labelKey: {g}}},\n'})
        self.assertEqual(0, good.returncode, good.stderr)
        for text in (cf, g, f"{cf},", f"{g}}}", f"{cf})", f"{cf}}}}},"):
            with self.subTest(text=text):
                result = run_check({name: f"{text}\n"})
                self.assertEqual(1, result.returncode, result.stderr)

    def test_dns_keys_in_shell_ui_test_keep_their_own_punctuation(self):
        name = "tests/unit/test_shell_ui.py"
        cf, g = f'"network.dns_{WORD_B}"', f'"network.dns_{WORD_A}"'
        ok = run_check({name: f"[{cf},\n{g}].map(key => key)\n"})
        self.assertEqual(0, ok.returncode, ok.stderr)
        for text in (f"[{g},", f"{cf}].map(key", f"{cf}", f"{g},", f"[{cf}]"):
            with self.subTest(text=text):
                result = run_check({name: f"{text}\n"})
                self.assertEqual(1, result.returncode, result.stderr)
                self.assertIn(f"./{name}:1: {text}", result.stderr)


if __name__ == "__main__":
    unittest.main()
