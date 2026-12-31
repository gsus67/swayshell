"""Falla si aparece un correo electrónico o un dato de sesión de un asistente de IA (job `privacy` del CI).

Uso: `python3 -I tests/privacy_check.py` desde la raíz del repositorio. Revisa los archivos versionados y, en un PR,
además los mensajes, autores y confirmantes de los commits `BASE_SHA..HEAD_SHA` y el título y el cuerpo del PR.
El título y el cuerpo son texto de terceros y se leen del JSON del evento (`GITHUB_EVENT_PATH`): nunca por el `env:`
del paso, porque GitHub Actions imprime ese bloque con sus valores en el registro.

Los registros del CI son públicos: NUNCA se imprime el valor encontrado, solo el motivo y dónde está (archivo y línea
o hash del commit). Si el propio nombre de un archivo es un hallazgo, se sustituye por su posición en `git ls-files`.
Códigos de salida: 0 limpio, 1 hay hallazgos, 2 no se pudo revisar.
"""
import html
import json
import os
import re
import subprocess
import sys
import zlib
from collections.abc import Iterator, Mapping
from pathlib import Path
from urllib.parse import unquote

GIT = "/usr/bin/git"

# La parte local se acota a 64 caracteres: sin tope, una línea larga cuesta un tiempo cuadrático.
# La parte local puede ir entre comillas; sin espacios en los extremos y con alguna letra o número, para no
# tomar por dirección el código que hay entre dos cadenas.
EMAIL = re.compile(
    r'([\w.%+-]{1,64}|"(?=[^"\n]{0,62}\w)[^"\s\\](?:[^"\n]{0,62}[^"\s\\])?")'
    r"@((?:(?:[^\W_]|-)+\.)+(?:xn--[A-Za-z0-9-]+|[^\W\d_]{2,}))")
# Dominios reservados para ejemplos y pruebas (ellos y sus subdominios).
EXAMPLE_DOMAINS = ("example", "example.com", "example.net", "example.org", "invalid", "localhost", "test")
# `nombre@2x.png`, `unidad@instancia.service` o `unidad@override.conf` son nombres de archivo o unidades
# systemd, no correos. Sin `target`: es un dominio de primer nivel.
FILE_SUFFIXES = frozenset({
    "conf", "gif", "ico", "jpeg", "jpg", "png", "rb", "svg", "webp",
    "automount", "device", "mount", "path", "scope", "service", "slice", "socket", "swap", "timer",
})
# Antes de esa extensión solo cabe un nombre sin puntos o una versión: con otro punto es un dominio.
FILE_STEM = re.compile(r"[^.]+|v?\d+(?:\.\d+)*")
# `paquete@1.2.3-beta.rc` es una versión, no un dominio: tiene que serlo entera.
VERSION_DOMAIN = re.compile(
    r"v?\d+(?:\.\d+)+-(?:alpha|beta|canary|dev|next|nightly|pre|preview|rc)(?:\.(?:alpha|beta|rc|\d+))*")
# `git` es el usuario de los remotos SSH: solo ahí (`git@servidor:ruta` o tras `ssh://`) no es un correo.
SSH_USER = "git"
SSH_PATH = re.compile(r":\.?[\w~/${]")
# Direcciones de servicio exactas: la firma de Dependabot, el confirmante web de GitHub y las colas
# `Co-Authored-By` de los asistentes. Un `noreply` de otro dominio es un hallazgo.
ALLOWED_ADDRESSES = frozenset({
    "support" + "@" + "github.com",
    "noreply" + "@" + "github.com",
    "noreply" + "@" + "anthropic.com",
    "noreply" + "@" + "openai.com",
})
# Créditos de terceros y datos de prueba ya existentes: solo ese dominio y solo en ese archivo.
ALLOWED_IN_FILE = {
    ".github/workflows/security.yml": frozenset({"otro.host"}),
    "shell/icons/licenses/breeze-COPYING-ICONS.txt": frozenset({"nitrux.in"}),
    "tests/unit/test_forbidden_words_job.py": frozenset({"otro.host"}),
    "tests/unit/test_startmenu_packages.py": frozenset({"bar.noarch"}),
}
# Único correo admitido como autor o confirmante de un commit.
GITHUB_NOREPLY = re.compile(r"[^@\s]+@users\.noreply\.github\.com|noreply@github\.com", re.IGNORECASE)

ID = r"[A-Za-z0-9_-]{4,}"
SESSIONS = tuple(re.compile(pattern, re.IGNORECASE) for pattern in (
    rf"claude\.ai/(?:chat|share|project|artifact|public/artifacts)/{ID}",
    # En `code/` el identificador lleva alguna cifra: sin ella es una página pública (`code/routines`).
    rf"claude\.ai/code/(?:[A-Za-z_-]+/)?(?=[A-Za-z_-]*\d){ID}",
    rf"claude\.com/code/session_{ID}",
    rf"(?:opncd\.ai/(?:s|share)|opencode\.ai/s)/{ID}",
    rf"(?:chatgpt\.com|chat\.openai\.com)/(?:c|s|share|g/[\w-]+/c|codex(?:/cloud)?/tasks)/{ID}",
    rf"(?:gemini\.goo[g]le\.com/(?:app|share)|g\.co/gemini/share)/{ID}",
    rf"jules\.goo[g]le\.com/(?:session|task)/{ID}",
    rf"grok\.com/(?:c|chat|share)/{ID}",
    rf"perplexity\.ai/(?:search|page)/{ID}",
    rf"copilot\.microsoft\.com/(?:chats|shares)/{ID}",
    rf"github\.com/copilot/(?:c|share)/{ID}",
    rf"chat\.mistral\.ai/chat/{ID}",
    rf"chat\.deepseek\.com/(?:a/chat/s|share)/{ID}",
    # Líneas de cola de commit con la sesión del asistente.
    (r"^[\s>*-]*(?:aider|amp|chatgpt|claude|codex|copilot|cursor|gemini|grok|opencode)"
     r"-(?:chat|conversation|session|thread)(?:-(?:id|url))?\s*:\s*\S"),
    # Identificador de sesión suelto y orden para reanudarla, con opciones o subcomandos en medio (con tope:
    # sin él, una línea larga cuesta un tiempo cuadrático).
    r"session_01[A-Za-z0-9]{20,}",
    r"(?<![A-Za-z0-9])ses_[A-Za-z0-9]{20,}",
    (r"(?:claude|codex|gemini|grok)\s(?:[^\n]{0,200}?\s)?(?:--resume|resume|--session-id|-r)[\s=]+[\"']?"
     r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}"),
    # Ruta a la transcripción local de una sesión.
    r"\.claude/projects/\S{0,200}?[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}",
    # En Codex van por fecha (`sessions/AAAA/…/rollout-…`); nombrar la carpeta a secas no es un hallazgo.
    r"\.codex/sessions/(?:\d{4}/|rollout-\d|\S{0,200}?[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12})",
))

# Arroba escrita como escape (`\u0040`, `\x40` o `\u{40}`, con una o más barras) o de ancho completo (U+FF20).
# El escape solo empieza en la primera barra: tiempo lineal.
ESCAPED_AT = re.compile(r"(?<!\\)\\+(?:u0040|x40|u\{0*40\})|\uff20")

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
# Tope al descomprimir un texto de un PNG: uno mayor no se revisa y el control falla.
MAX_TEXT = 4 * 1024 * 1024
# En JPEG, fin de los píxeles comprimidos: un FF que no es relleno, byte escapado ni reinicio.
JPEG_MARKER = re.compile(rb"\xff[^\x00\xd0-\xd7\xff]")


def inflate(data: bytes) -> bytes:
    """Abre un texto o perfil comprimido de un PNG, con lo que lo siga; si está dañado o cortado, el control falla."""
    decompressor = zlib.decompressobj()
    text = decompressor.decompress(data, MAX_TEXT)
    if len(text) >= MAX_TEXT:
        raise ValueError("texto comprimido demasiado grande")
    if not decompressor.eof:
        raise ValueError("texto comprimido cortado")
    return text + b"\n" + decompressor.unused_data


def png_parts(data: bytes) -> Iterator[bytes]:
    """Bloques de un PNG sin los píxeles (IDAT, fdAT) y con los textos comprimidos abiertos."""
    position = len(PNG_SIGNATURE)
    while position + 12 <= len(data):
        end = position + 12 + int.from_bytes(data[position:position + 4], "big")
        if end > len(data):
            if data[position + 4:position + 8] in {b"zTXt", b"iTXt", b"iCCP"}:
                raise ValueError("bloque comprimido PNG cortado")
            break
        kind, body = data[position + 4:position + 8], data[position + 8:end - 4]
        position = end
        if kind in {b"IDAT", b"fdAT"}:
            continue
        if kind in {b"zTXt", b"iCCP"}:  # nombre, método y datos comprimidos
            keyword, _, rest = body.partition(b"\0")
            body = keyword + b"\n" + inflate(rest[1:])
        elif kind == b"iTXt":
            keyword, _, rest = body.partition(b"\0")
            if rest[:1] == b"\x01":
                language, _, rest = rest[2:].partition(b"\0")
                translated, _, text = rest.partition(b"\0")
                body = b"\n".join((keyword, language, translated, inflate(text)))
        yield body
    yield data[position:]


def jpeg_parts(data: bytes) -> Iterator[bytes]:
    """Segmentos de un JPEG sin los píxeles comprimidos que siguen a cada SOS."""
    position = 0
    while position + 2 <= len(data) and data[position] == 0xFF:
        marker = data[position + 1]
        if marker == 0xFF:  # relleno
            position += 1
        elif marker == 0x01 or 0xD0 <= marker <= 0xD9:  # marcadores sin datos
            position += 2
        else:
            length = int.from_bytes(data[position + 2:position + 4], "big")
            end = position + 2 + length
            if length < 2 or end > len(data):
                break
            yield data[position + 4:end]
            position = end
            if marker == 0xDA:
                following = JPEG_MARKER.search(data, position)
                if following is None:
                    break
                position = following.start()
    yield data[position:]


def webp_parts(data: bytes) -> Iterator[bytes]:
    """Bloques de un WEBP sin los de imagen."""
    position = 12
    while position + 8 <= len(data):
        length = int.from_bytes(data[position + 4:position + 8], "little")
        end = position + 8 + length
        if end > len(data):
            break
        if data[position:position + 4] not in {b"VP8 ", b"VP8L", b"ALPH", b"ANMF"}:
            yield data[position + 8:end]
        position = end + length % 2
    yield data[position:]


def without_pixels(data: bytes) -> bytes:
    """Quita de un PNG, JPEG o WEBP los píxeles comprimidos, que leídos como texto parecen correos.

    Los metadatos y lo añadido tras la imagen se conservan; lo que no es una de esas imágenes no cambia.
    """
    if data.startswith(PNG_SIGNATURE):
        return b"\n".join(png_parts(data))
    if data.startswith(b"\xff\xd8\xff"):
        return b"\n".join(jpeg_parts(data))
    if data.startswith(b"RIFF") and data[8:12] == b"WEBP":
        return b"\n".join(webp_parts(data))
    return data


def email_allowed(path: str | None, local: str, domain: str) -> bool:
    """True si la dirección es legítima; `path` es el archivo donde aparece, o None fuera de los archivos."""
    domain = domain.lower()
    stem, _, suffix = domain.rpartition(".")
    return (
        any(domain == known or domain.endswith(f".{known}") for known in EXAMPLE_DOMAINS)
        or (suffix in FILE_SUFFIXES and FILE_STEM.fullmatch(stem) is not None)
        or VERSION_DOMAIN.fullmatch(domain) is not None
        or domain == "users.noreply.github.com"
        or f"{local}@{domain}".lower() in ALLOWED_ADDRESSES
        or domain in ALLOWED_IN_FILE.get(path or "", ())
    )


def ssh_remote(text: str, match: re.Match[str]) -> bool:
    """True si la coincidencia de `EMAIL` en `text` es el usuario y el servidor de un remoto SSH."""
    return match[1].lower() == SSH_USER and (
        text.endswith("ssh://", 0, match.start()) or SSH_PATH.match(text, match.end()) is not None)


def scan(text: str, path: str | None = None) -> list[tuple[int, str]]:
    """Devuelve (línea, motivo) de cada hallazgo, sin el valor.

    Mira también el texto sin NUL, sin `%XX` (una o dos veces), sin entidades HTML y con las formas de
    `ESCAPED_AT` como arroba.
    """
    found = set()
    variants = [text, text.replace("\0", "")] if "\0" in text else [text]
    for variant in variants:
        for number, line in enumerate(variant.split("\n"), 1):
            once = unquote(line)
            decoded = {line, once, html.unescape(once), html.unescape(unquote(once))}
            for candidate in decoded | {ESCAPED_AT.sub("@", item) for item in decoded}:
                if "@" in candidate and any(
                        not (ssh_remote(candidate, match) or email_allowed(path, *match.groups()))
                        for match in EMAIL.finditer(candidate)):
                    found.add((number, "correo electrónico"))
                if any(pattern.search(candidate) for pattern in SESSIONS):
                    found.add((number, "dato de sesión de un asistente de IA"))
    return sorted(found)


def git(root: Path, *args: str) -> str:
    result = subprocess.run(  # noqa: S603 - fixed git, fixed options and validated commit ids
        [GIT, "-C", str(root), *args], capture_output=True, check=True, timeout=120)
    return result.stdout.decode("utf-8", errors="surrogateescape")


def check_files(root: Path) -> Iterator[str]:
    names = [name for name in git(root, "ls-files", "-z").split("\0") if name]
    if not names:
        raise ValueError("no hay archivos versionados")
    for index, name in enumerate(names, 1):
        label = "".join(char if char.isprintable() else "?" for char in name)
        if scan(name):
            label = f"(nombre oculto, n.º {index} de git ls-files)"
            yield f"{label}: el nombre del archivo tiene un correo o un dato de sesión"
        file = root / name
        if file.is_symlink():
            data = os.fsencode(os.readlink(file))
        elif file.is_dir():  # submódulo
            continue
        else:
            data = without_pixels(file.read_bytes())
        for number, reason in scan(data.decode("utf-8", errors="replace"), name):
            yield f"{label}:{number}: {reason}"


def check_commits(root: Path, base: str, head: str) -> Iterator[str]:
    if not all(re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", sha) for sha in (base, head)):
        raise ValueError("BASE_SHA y HEAD_SHA deben ser identificadores de commit completos")
    fields = git(root, "log", "-z", "--no-show-signature", "--encoding=UTF-8",
                 "--format=%H%x00%ae%x00%ce%x00%an%x00%cn%x00%B", f"{base}..{head}", "--").split("\0")
    if fields[-1] == "":
        fields.pop()
    if len(fields) % 6:
        raise ValueError("salida de git log inesperada")
    for start in range(0, len(fields), 6):
        sha, author, committer, author_name, committer_name, message = fields[start:start + 6]
        for role, email in (("autor", author), ("confirmante", committer)):
            if not GITHUB_NOREPLY.fullmatch(email):
                yield (f"commit {sha}: el correo del {role} no es una dirección noreply de GitHub (pon la tuya, de "
                       "Settings > Emails, en git config user.email y rehaz el commit con --reset-author)")
        for reason in sorted({reason for _, reason in scan(f"{author_name}\n{committer_name}\n{message}")}):
            yield f"commit {sha}: {reason} en el mensaje o en los nombres"


def pull_request_texts(env: Mapping[str, str]) -> tuple[tuple[str, str], tuple[str, str]]:
    """Título y cuerpo del PR desde el JSON del evento; si no se pueden leer, el control falla."""
    pull_request = json.loads(Path(env["GITHUB_EVENT_PATH"]).read_bytes())["pull_request"]
    title, body = pull_request["title"], pull_request["body"]
    if not isinstance(title, str) or not isinstance(body, str | None):
        raise TypeError("el evento no trae el título y el cuerpo del PR")
    return ("título del PR", title), ("cuerpo del PR", body or "")


def check(root: Path, env: Mapping[str, str]) -> Iterator[str]:
    yield from check_files(root)
    base, head = env.get("BASE_SHA", ""), env.get("HEAD_SHA", "")
    # En un PR los dos son obligatorios: si faltan, no se da por limpio lo que no se ha revisado.
    if base or head or env.get("GITHUB_EVENT_NAME") == "pull_request":
        yield from check_commits(root, base, head)
    if env.get("GITHUB_EVENT_NAME") == "pull_request":
        for label, text in pull_request_texts(env):
            for number, reason in scan(text):
                yield f"{label}, línea {number}: {reason}"


def main() -> int:
    try:
        findings = list(check(Path.cwd(), os.environ))
    except Exception as error:  # noqa: BLE001 - el mensaje podría llevar el valor: solo se imprime el tipo
        print(f"ERROR: no se pudo completar la revisión de privacidad ({type(error).__name__})", file=sys.stderr)
        return 2
    if findings:
        print("ERROR: correos o datos de sesión (el valor no se muestra):", file=sys.stderr)
        for finding in findings:
            print(finding, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
