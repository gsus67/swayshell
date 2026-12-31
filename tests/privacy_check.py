"""Falla si aparece un correo electrónico o un dato de sesión de un asistente de IA (job `privacy` del CI).

Uso: `python3 -I tests/privacy_check.py` desde la raíz del repositorio. Revisa los archivos versionados y, en un PR,
además los mensajes, autores y confirmantes de los commits `BASE_SHA..HEAD_SHA` y el título y el cuerpo del PR
(`PR_TITLE`, `PR_BODY`). Todo lo del PR es texto de terceros y llega solo por variables de entorno.

Los registros del CI son públicos: NUNCA se imprime el valor encontrado, solo el motivo y dónde está (archivo y línea
o hash del commit). Si el propio nombre de un archivo es un hallazgo, se sustituye por su posición en `git ls-files`.
Códigos de salida: 0 limpio, 1 hay hallazgos, 2 no se pudo revisar.
"""
import os
import re
import subprocess
import sys
from collections.abc import Iterator, Mapping
from pathlib import Path
from urllib.parse import unquote

GIT = "/usr/bin/git"

EMAIL = re.compile(r"([\w.%+-]+)@((?:(?:[^\W_]|-)+\.)+(?:xn--[A-Za-z0-9-]+|[^\W\d_]{2,}))")
# Dominios reservados para ejemplos y pruebas (ellos y sus subdominios).
EXAMPLE_DOMAINS = ("example", "example.com", "example.net", "example.org", "invalid", "localhost", "test")
# `nombre@2x.png` o `unidad@instancia.service` son nombres de archivo o unidades systemd, no correos.
FILE_SUFFIXES = frozenset({
    "gif", "ico", "jpeg", "jpg", "png", "svg", "webp",
    "automount", "device", "mount", "path", "scope", "service", "slice", "socket", "swap", "target", "timer",
})
NOREPLY_LOCALS = frozenset({"noreply", "no-reply"})
# Direcciones de servicio, no de personas. La última firma los commits de Dependabot.
ALLOWED_ADDRESSES = frozenset({"git@github.com", "support" + "@" + "github.com"})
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
    rf"claude\.ai/(?:chat|share|code|project|artifact|public/artifacts)/{ID}",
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
    r"^[\s>*-]*(?:aider|amp|chatgpt|claude|codex|copilot|cursor|gemini|grok|opencode)"
    r"-(?:chat|conversation|session|thread)(?:-(?:id|url))?\s*:\s*\S",
    # Identificador de sesión suelto y orden para reanudarla.
    r"session_01[A-Za-z0-9]{20,}",
    r"(?:claude|codex)\s+(?:--resume|resume|--session-id)[\s=]+[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}",
))


def email_allowed(path: str | None, local: str, domain: str) -> bool:
    """True si la dirección es legítima; `path` es el archivo donde aparece, o None fuera de los archivos."""
    domain = domain.lower()
    return (
        any(domain == known or domain.endswith(f".{known}") for known in EXAMPLE_DOMAINS)
        or domain.rsplit(".", 1)[-1] in FILE_SUFFIXES
        or domain == "users.noreply.github.com"
        or local.lower() in NOREPLY_LOCALS
        or f"{local}@{domain}".lower() in ALLOWED_ADDRESSES
        or domain in ALLOWED_IN_FILE.get(path or "", ())
    )


def scan(text: str, path: str | None = None) -> list[tuple[int, str]]:
    """Devuelve (línea, motivo) de cada hallazgo, sin el valor. Mira también el texto sin NUL ni `%XX`."""
    found = set()
    variants = [text, text.replace("\0", "")] if "\0" in text else [text]
    for variant in variants:
        for number, line in enumerate(variant.split("\n"), 1):
            for candidate in {line, unquote(line)}:
                if any(not email_allowed(path, *match.groups()) for match in EMAIL.finditer(candidate)):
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
            data = file.read_bytes()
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
                yield f"commit {sha}: el correo del {role} no es una dirección noreply de GitHub"
        for reason in sorted({reason for _, reason in scan(f"{author_name}\n{committer_name}\n{message}")}):
            yield f"commit {sha}: {reason} en el mensaje o en los nombres"


def check(root: Path, env: Mapping[str, str]) -> Iterator[str]:
    yield from check_files(root)
    base, head = env.get("BASE_SHA", ""), env.get("HEAD_SHA", "")
    # En un PR los dos son obligatorios: si faltan, no se da por limpio lo que no se ha revisado.
    if base or head or env.get("GITHUB_EVENT_NAME") == "pull_request":
        yield from check_commits(root, base, head)
    for label, variable in (("título del PR", "PR_TITLE"), ("cuerpo del PR", "PR_BODY")):
        for number, reason in scan(env.get(variable, "")):
            yield f"{label}, línea {number}: {reason}"


def main() -> int:
    try:
        findings = list(check(Path.cwd(), os.environ))
    except Exception as error:  # el mensaje podría llevar el valor: solo se imprime el tipo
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
