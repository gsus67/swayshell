"""Validate, store and apply desktop and lock-screen backgrounds."""

import hashlib
import json
import os
import re
import shlex
import shutil
import signal
import stat
import subprocess
import sys
import time
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
from uuid import uuid4

from swayshell.config import (
    RGB_PATTERN,
    SCREEN_OFF_CHOICES,
    configured_lock_backend,
    configured_screen_off,
    screen_off_minutes,
    xdg_dir,
)
from swayshell.i18n import t
from swayshell.sway_config import (
    DEFAULT_WALLPAPER,
    IDLE,
    IDLE_MARKER,
    WALLPAPER,
    block_bounds,
    config_lock,
    file_version,
    logical_lines,
    write_file,
)
from swayshell.sway_reload import (
    INTERRUPTED,
    LOCK_TIMEOUT,
    START_FAILED,
    blocks,
    candidate_file,
    check_reload,
    deferred_stop,
    in_session,
)

MAX_BYTES = 64 * 1024 * 1024
MAX_CONFIG_BYTES = 256 * 1024
MAX_SIDE = 16384
MAX_PIXELS = 100_000_000
MODES = ("fill", "fit", "center", "tile", "solid")
SWAY_MODES = ("fill", "fit", "center", "tile", "stretch")
DESTINATIONS = ("desktop", "lock", "both")
COLOR = "#181825"
ROOT = Path(__file__).resolve().parents[2]
DEFAULT_IMAGE = ROOT / "assets/wallpapers/swayshell-maple-1.png"
DEFAULT_CLI = ROOT / "bin/swayshellctl"
IMAGE_SUFFIXES = (".png", ".jpg", ".jpeg", ".webp", ".gif")
STORED_IMAGE_SUFFIX = re.compile(r"-[0-9a-f]{20}$")
HEX_COLOR = re.compile(r"^#?([0-9a-fA-F]{6})(?:[0-9a-fA-F]{2})?$")
UNSAFE_TEXT = re.compile(r"[\x00-\x1f\x7f\"']")
UNSAFE_CONFIG_PATH = re.compile(r'''[\\$\x60;,:#~*?\[\]{}]''')
LOCK_BEGIN = b"# BEGIN swayshell wallpaper"
LOCK_END = b"# END swayshell wallpaper"
LOCK_DISABLED = b"# swayshell wallpaper disabled: "
LOCK_KEY = re.compile(rb"\s*(?:image|scaling|color)\s*=")
LOCK_STATE_NAME = "swayshell-lock.state"
SCREEN_OFF_EVENT_SECONDS = 1
POWER_MESSAGES = {"off": "output * power off", "on": "output * power on"}


class WallpaperError(ValueError):
    """An error identified by a key in the UI catalog."""


def jpeg_size(data):
    stream = BytesIO(data)
    stream.seek(2)
    while stream.read(1) == b"\xff":
        marker = stream.read(1)
        while marker == b"\xff":
            marker = stream.read(1)
        if marker in (b"", b"\x00", b"\xd9", b"\xda"):
            break
        size = int.from_bytes(stream.read(2), "big")
        if size < 2 or stream.tell() + size - 2 > len(data):
            break
        if marker[0] in (0xc0, 0xc1, 0xc2, 0xc3, 0xc5, 0xc6, 0xc7, 0xc9, 0xca, 0xcb, 0xcd, 0xce, 0xcf):
            frame = stream.read(6) if size >= 8 else b""
            if len(frame) == 6 and frame[5] and size == 8 + 3 * frame[5]:
                return int.from_bytes(frame[3:5], "big"), int.from_bytes(frame[1:3], "big")
            break
        stream.seek(size - 2, os.SEEK_CUR)
    raise WallpaperError("wallpaper.invalid_image")


def webp_size(data):
    kind = data[12:16]
    chunk_size = int.from_bytes(data[16:20], "little")
    declared_size = int.from_bytes(data[4:8], "little") + 8
    if not 20 + chunk_size + chunk_size % 2 <= declared_size <= len(data):
        raise WallpaperError("wallpaper.invalid_image")
    if kind == b"VP8X" and chunk_size == 10:
        return int.from_bytes(data[24:27], "little") + 1, int.from_bytes(data[27:30], "little") + 1
    if kind == b"VP8L" and chunk_size >= 5 and data[20] == 0x2f:
        packed = int.from_bytes(data[21:25], "little")
        return (packed & 0x3fff) + 1, ((packed >> 14) & 0x3fff) + 1
    if kind == b"VP8 " and chunk_size >= 10 and data[20] & 1 == 0 and data[23:26] == b"\x9d\x01\x2a":
        return int.from_bytes(data[26:28], "little") & 0x3fff, int.from_bytes(data[28:30], "little") & 0x3fff
    raise WallpaperError("wallpaper.invalid_image")


def image_format(data):
    if data.startswith(b"\x89PNG\r\n\x1a\n\x00\x00\x00\x0dIHDR") and len(data) >= 33:
        suffix = ".png"
        size = int.from_bytes(data[16:20], "big"), int.from_bytes(data[20:24], "big")
    elif data.startswith(b"\xff\xd8\xff"):
        suffix, size = ".jpg", jpeg_size(data)
    elif data.startswith((b"GIF87a", b"GIF89a")) and len(data) >= 13:
        suffix = ".gif"
        size = int.from_bytes(data[6:8], "little"), int.from_bytes(data[8:10], "little")
    elif data.startswith(b"RIFF") and data[8:12] == b"WEBP" and len(data) >= 20:
        suffix, size = ".webp", webp_size(data)
    else:
        raise WallpaperError("wallpaper.invalid_image")
    width, height = size
    if not (0 < width <= MAX_SIDE and 0 < height <= MAX_SIDE) or width * height > MAX_PIXELS:
        raise WallpaperError("wallpaper.image_dimensions")
    return suffix


def read_image(value, home, assets):
    if not value or UNSAFE_TEXT.search(value):
        raise WallpaperError("wallpaper.invalid_path")
    source = Path(value)
    if value == "~" or value.startswith("~/"):
        source = home / value[2:]
    elif not source.is_absolute():
        source = home / source
    if ".." in source.parts:
        raise WallpaperError("wallpaper.invalid_path")
    try:
        resolved = source.resolve(strict=True)
        if UNSAFE_TEXT.search(str(resolved)):
            raise WallpaperError("wallpaper.invalid_path")
        if resolved != source and not any(resolved.is_relative_to(base.resolve()) for base in (home, assets)):
            raise WallpaperError("wallpaper.invalid_path")
        if not stat.S_ISREG(resolved.lstat().st_mode):
            raise WallpaperError("wallpaper.invalid_path")
        descriptor = os.open(resolved, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(descriptor, "rb") as image:
            metadata = os.fstat(image.fileno())
            opened_path = Path(os.readlink(f"/proc/self/fd/{descriptor}"))
            if not stat.S_ISREG(metadata.st_mode) or opened_path != resolved:
                raise WallpaperError("wallpaper.invalid_path")
            if metadata.st_size > MAX_BYTES:
                raise WallpaperError("wallpaper.image_size")
            data = image.read(MAX_BYTES + 1)
    except (OSError, RuntimeError) as error:
        raise WallpaperError("wallpaper.invalid_path") from error
    if len(data) > MAX_BYTES:
        raise WallpaperError("wallpaper.image_size")
    return resolved, data, image_format(data)


def safe_config_path(path):
    value = str(path)
    if UNSAFE_TEXT.search(value) or UNSAFE_CONFIG_PATH.search(value):
        raise WallpaperError("wallpaper.invalid_path")
    return value


def store_image(value, home, assets, library, *, for_lock=False):
    source, data, suffix = read_image(value, home, assets)
    if for_lock and suffix in (".gif", ".webp"):
        raise WallpaperError("wallpaper.lock_image_format")
    try:
        library = library.parent.resolve() / library.name
        home = home.resolve()
        if library == home or not library.is_relative_to(home) or library.resolve() != library:
            raise WallpaperError("wallpaper.invalid_path")
    except (OSError, RuntimeError) as error:
        raise WallpaperError("wallpaper.invalid_path") from error
    safe_config_path(library)
    missing_parents = []
    parent = library.parent
    while not parent.exists():
        missing_parents.append(parent)
        parent = parent.parent
    if parent.stat().st_uid != os.geteuid():
        raise WallpaperError("wallpaper.invalid_path")
    for parent in reversed(missing_parents):
        parent.mkdir(mode=0o755, exist_ok=True)
    library.mkdir(mode=0o700, exist_ok=True)
    descriptor = os.open(library, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        if os.fstat(descriptor).st_uid != os.geteuid() or library.resolve() != library:
            raise WallpaperError("wallpaper.invalid_path")
        os.fchmod(descriptor, 0o700)
    finally:
        os.close(descriptor)
    if source.parent == library:
        safe_config_path(source)
        return source
    name = re.sub(r"[^a-zA-Z0-9_-]+", "-", source.stem).strip("-_")[:60] or "wallpaper"
    digest = hashlib.sha256(data).hexdigest()[:20]
    destination = library / f"{name}-{digest}{suffix}"
    write_file(destination, data, 0o644)
    return destination


def catalog(home, assets, library):
    images = []
    seen = set()
    by_content = {}
    allowed = tuple(base.resolve() for base in (home, assets, library))
    for directory in (assets, home / "Pictures", home / "Imágenes", library):
        try:
            entries = sorted(directory.iterdir(), key=lambda path: (
                directory == library and bool(STORED_IMAGE_SUFFIX.search(path.stem)),
                path.name.casefold(), path.name,
            ))
        except OSError:
            continue
        for path in entries:
            if path.suffix.lower() not in IMAGE_SUFFIXES or UNSAFE_TEXT.search(path.name):
                continue
            try:
                resolved = path.resolve(strict=True)
                key = str(resolved)
                if key in seen or not any(resolved.is_relative_to(base) for base in allowed):
                    continue
                _, data, _ = read_image(key, home, assets)
            except (OSError, RuntimeError, WallpaperError):
                continue
            seen.add(key)
            digest = hashlib.sha256(data).hexdigest()
            if digest in by_content:
                by_content[digest].setdefault("aliases", []).append(key)
                continue
            entry = {"name": path.name, "path": key, "url": resolved.as_uri()}
            by_content[digest] = entry
            images.append(entry)
    return images


def normalize_color(value):
    match = HEX_COLOR.fullmatch((value or "").strip())
    return f"#{match[1]}" if match else ""


def _read_config(path, *, allow_symlink=True):
    try:
        if not allow_symlink:
            if path.is_symlink():
                return None
            expected = path.parent.resolve(strict=True) / path.name
            target = path.resolve(strict=True)
            if target != expected:
                return None
        else:
            target = path.resolve(strict=True)
        if not stat.S_ISREG(target.lstat().st_mode):
            return None
        descriptor = os.open(target, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(descriptor, "rb") as handle:
            if not stat.S_ISREG(os.fstat(handle.fileno()).st_mode):
                return None
            return handle.read(MAX_CONFIG_BYTES)
    except (OSError, RuntimeError):
        return None


def _resolve_preview_path(value, home):
    if not value or UNSAFE_TEXT.search(value):
        return "", ""
    source = Path(value)
    if value == "~" or value.startswith("~/"):
        source = home / value[2:]
    elif not source.is_absolute():
        source = home / source
    try:
        resolved, _, _ = read_image(value, home, DEFAULT_IMAGE.parent)
        return str(resolved), resolved.as_uri()
    except WallpaperError:
        pass
    return str(source), ""


def _sway_bg_entry(tokens, home):
    if not tokens:
        return None
    first = tokens[0]
    second = tokens[1] if len(tokens) > 1 else ""
    third = tokens[2] if len(tokens) > 2 else ""
    if second == "solid_color" or (not second and normalize_color(first)):
        color = normalize_color(first)
        if not color:
            return None
        return {"mode": "solid", "path": "", "url": "", "color": color}
    path, url = _resolve_preview_path(first, home)
    if not path:
        return None
    mode = second if second in SWAY_MODES else "fill"
    fallback = normalize_color(third) if second in SWAY_MODES else normalize_color(second)
    return {"mode": mode, "path": path, "url": url, "color": fallback}


def desktop_current(sway_config, home):
    empty = {"mode": "", "path": "", "url": "", "color": ""}
    content = _read_config(sway_config, allow_symlink=True)
    if not content:
        return empty
    wildcard = None
    fallback = None
    in_output = None
    for _, _, raw in logical_lines(content.splitlines(keepends=True)):
        line = raw.decode("utf-8", errors="surrogateescape").strip()
        if not line or line.startswith("#"):
            continue
        try:
            words = shlex.split(line, comments=False)
        except ValueError:
            continue
        if not words:
            continue
        head = words[0].lower()
        if head == "output" and len(words) >= 3:
            target = words[1]
            rest = words[2:]
            for idx, word in enumerate(rest):
                if word in ("bg", "background"):
                    entry = _sway_bg_entry(rest[idx + 1:], home)
                    if entry is not None:
                        if target == "*":
                            wildcard = entry
                        else:
                            fallback = entry
                    break
            if "{" in rest and "}" not in rest:
                in_output = target
        elif in_output is not None:
            if head in ("bg", "background"):
                entry = _sway_bg_entry(words[1:], home)
                if entry is not None:
                    if in_output == "*":
                        wildcard = entry
                    else:
                        fallback = entry
            if "}" in words:
                in_output = None
    return wildcard or fallback or empty


def lock_current(lock_config, home):
    empty = {"mode": "", "path": "", "url": "", "color": ""}
    content = _read_config(lock_config, allow_symlink=False)
    if not content:
        return empty
    mode = ""
    color = ""
    image = ""
    for raw in content.splitlines():
        line = raw.decode("utf-8", errors="surrogateescape").strip()
        if not line or line.startswith("#"):
            continue
        if "=" in line:
            key, value = line.split("=", 1)
        else:
            parts = line.split(None, 1)
            if len(parts) != 2:
                continue
            key, value = parts
        key = key.strip().lower()
        value = value.strip()
        if key == "scaling":
            mode = "solid" if value == "solid_color" else (value if value in SWAY_MODES else "")
        elif key == "color":
            parsed = normalize_color(value)
            if parsed:
                color = parsed
        elif key == "image" and value:
            if ":" in value and not value.startswith(("/", "~")):
                _, value = value.split(":", 1)
            image = value
    if mode == "solid" or (not image and color):
        return {"mode": "solid", "path": "", "url": "", "color": color or COLOR}
    if image:
        path, url = _resolve_preview_path(image, home)
        if path:
            return {"mode": mode or "fill", "path": path, "url": url, "color": color}
    return empty


def current_wallpapers(sway_config, lock_config, *, home):
    resolved_home = home.resolve()
    return {
        "desktop": desktop_current(sway_config, resolved_home),
        "lock": lock_current(lock_config, resolved_home),
    }


def executable(name):
    found = shutil.which(name)
    return str(Path(found).resolve()) if found else None


def shell_path():
    shell = ROOT / "shell/shell.qml"
    try:
        installed = xdg_dir("XDG_CONFIG_HOME", ".config") / "app/shell/shell.qml"
        if installed.resolve() == shell:
            return installed
    except OSError:
        pass
    return shell


def missing_session_error():
    """The catalog key naming what an active Sway session lacks; "" when WAYLAND_DISPLAY and SWAYSOCK are set.

    Without WAYLAND_DISPLAY (a plain SSH login) `quickshell ipc` also answers "No running instances", so
    the shell looks absent even when it runs: the message has to name the variable.
    """
    display, socket = os.environ.get("WAYLAND_DISPLAY"), os.environ.get("SWAYSOCK")
    if display and socket:
        return ""
    if socket:
        return "wallpaper.session_no_wayland_display"
    if display:
        return "wallpaper.session_no_sway_socket"
    return "wallpaper.session_none"


def quickshell_executable():
    return executable("quickshell") or executable("qs")


def ipc_lock_command():
    qs = quickshell_executable()
    if not qs:
        return None
    return [qs, "ipc", "-p", str(shell_path()), "call", "swayshell", "lock"]


IPC_QUERY_TIMEOUT = 5


def ipc_is_locked(timeout=IPC_QUERY_TIMEOUT):
    qs = quickshell_executable()
    if not qs:
        return False
    try:
        result = subprocess.run(  # noqa: S603 - resolved executable and fixed IPC query
            [qs, "ipc", "-p", str(shell_path()), "call", "swayshell", "isLocked"],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, timeout=timeout, check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return result.returncode == 0 and result.stdout.strip().lower() == "true"


# Plazo total, en segundos, para que el shell confirme el bloqueo: el de la comprobación de
# herramientas del primer bloqueo (TOOLS_TIMEOUT_MS en shell/core/LockAuth.js, 2 s) más un
# margen. Pasado ese plazo el propio shell lanza el respaldo con swaylock y `isLocked` sigue
# siendo falso; el margen deja tiempo a que ese swaylock exista cuando `lock_session_fallback`
# lo busca con pgrep. Reduce la carrera, no la elimina: si el shell tarda más en lanzarlo,
# ambos pueden lanzar swaylock a la vez. El plazo se mide con un reloj monótono (no es un
# número de intentos) y cada consulta se acota a lo que queda, con un mínimo de
# LOCK_CONFIRM_MIN_QUERY: el total no supera LOCK_CONFIRM_WINDOW más ese mínimo, sin
# contar lo que cuesta lanzar y terminar cada consulta de `quickshell ipc`. La pausa y el
# plazo deben ser positivos: sin pausa se lanzarían consultas sin descanso y sin plazo no
# se consultaría ninguna vez, así que se rechazan con ValueError.
LOCK_CONFIRM_TOOLS_S = 2.0
LOCK_CONFIRM_MARGIN_S = 0.6
LOCK_CONFIRM_WINDOW = LOCK_CONFIRM_TOOLS_S + LOCK_CONFIRM_MARGIN_S
LOCK_CONFIRM_DELAY = 0.15
LOCK_CONFIRM_MIN_QUERY = 0.1

# logind solo retrasa la suspensión InhibitDelayMaxSec (5 s por defecto): todos los plazos del
# bloqueo, contando arrancar el respaldo, caben en LOCK_BUDGET_S, que deja margen para arrancar
# `swayshellctl`. El respaldo recibe lo que quede del plazo y nunca menos de LOCK_LAUNCH_MIN_S.
LOCK_BUDGET_S = 4.5
LOCK_IPC_TIMEOUT_S = 0.8
LOCK_PGREP_TIMEOUT_S = 0.3
LOCK_LAUNCH_MIN_S = 0.5
# Si arrancar el respaldo agota su plazo, cuánto más se espera a que bloquee antes de fallar:
# lock_exec descarta la petición cuando quien la hizo ya no vive.
LOCK_LAUNCH_GRACE_S = 5.0


def confirm_shell_locked(*, delay=LOCK_CONFIRM_DELAY, window=LOCK_CONFIRM_WINDOW):
    if not delay > 0 or not window > 0:
        raise ValueError("confirm_shell_locked needs a positive delay and window")
    deadline = time.monotonic() + window
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return False
        time.sleep(min(delay, remaining))
        remaining = deadline - time.monotonic()
        if ipc_is_locked(timeout=min(IPC_QUERY_TIMEOUT, max(remaining, LOCK_CONFIRM_MIN_QUERY))):
            return True


def lock_state_path():
    runtime_dir = os.environ.get("XDG_RUNTIME_DIR", "")
    if not runtime_dir or not runtime_dir.startswith("/"):
        return None
    base = Path(runtime_dir)
    try:
        if base.is_symlink() or not base.is_dir():
            return None
        if base.lstat().st_uid != os.geteuid():
            return None
    except OSError:
        return None
    return base / LOCK_STATE_NAME


def current_session_identity():
    display = os.environ.get("WAYLAND_DISPLAY", "")
    swaysock = os.environ.get("SWAYSOCK", "")
    if not display or not swaysock:
        return None
    return {"wayland_display": display, "swaysock": swaysock}


def write_lock_state(active):
    path = lock_state_path()
    if path is None:
        return False
    if not active:
        try:
            if not path.is_symlink():
                path.unlink(missing_ok=True)
        except OSError:
            return False
        return True
    identity = current_session_identity()
    if identity is None:
        return False
    payload = json.dumps(identity, sort_keys=True).encode("utf-8")
    try:
        if path.is_symlink():
            return False
        write_file(path, payload, 0o600)
        return True
    except OSError:
        return False


def has_active_lock_state():
    path = lock_state_path()
    identity = current_session_identity()
    if path is None or identity is None:
        return False
    try:
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError:
        return False
    try:
        with os.fdopen(descriptor, "rb") as handle:
            meta = os.fstat(handle.fileno())
            if not stat.S_ISREG(meta.st_mode) or meta.st_uid != os.geteuid():
                return False
            raw = handle.read(4096)
        stored = json.loads(raw.decode("utf-8"))
    except (OSError, UnicodeDecodeError, ValueError):
        return False
    if stored == identity:
        return True
    try:
        if not path.is_symlink():
            path.unlink(missing_ok=True)
    except OSError:
        pass
    return False


def shell_available():
    qs = quickshell_executable()
    if not qs:
        return False
    return run_command([qs, "ipc", "-p", str(shell_path()), "call", "swayshell", "revision"])


def lock_listener_command(cli=DEFAULT_CLI):
    candidate = Path(cli) if cli is not None else None
    if candidate is not None and candidate.is_file():
        try:
            resolved = str(candidate.resolve())
            safe_config_path(resolved)
            return f"{shlex.quote(resolved)} lock"
        except (OSError, WallpaperError):
            pass
    ctl = executable("swayshellctl")
    if ctl:
        try:
            safe_config_path(ctl)
            return f"{shlex.quote(ctl)} lock"
        except WallpaperError:
            pass
    lock = executable("swaylock")
    if lock:
        safe_config_path(lock)
        return f"{shlex.quote(lock)} -f"
    return None


def power_message(state):
    if state not in POWER_MESSAGES:
        raise WallpaperError("wallpaper.invalid_option")
    return POWER_MESSAGES[state]


def power_shell_command(swaymsg, state):
    """Single shell command for a swayidle event, with absolute paths."""
    safe_config_path(swaymsg)
    return f'{shlex.quote(swaymsg)} "{power_message(state)}"'


def listener_arguments(idle, lock_command, *, screen_off=0, swaymsg=None, before_sleep=True):
    """Argv of the managed swayidle listener for a screen-off delay in minutes."""
    safe_config_path(idle)
    minutes = screen_off_minutes(screen_off)
    arguments = [idle, "-w", "lock", lock_command]
    # `before-sleep` fires on logind's PrepareForSleep (suspend, hibernate, lid close) and, with
    # -w, swayidle holds logind's delay inhibitor until the lock command returns, which only
    # happens once the session is locked. logind caps that wait at InhibitDelayMaxSec (5 s by
    # default; swayshell does not change the system configuration): a lock slower than that does
    # not hold the sleep, so every deadline of `lock_session` adds up to less (LOCK_BUDGET_S).
    if before_sleep:
        arguments += ["before-sleep", lock_command]
    if swaymsg:
        safe_config_path(swaymsg)
        wake = power_shell_command(swaymsg, "on")
        # The lock clause keeps its trigger; the screen-off timeout follows it and
        # its resume also covers coming back from the lock screen. The unlock clause
        # wakes the display even when the timeout is disabled.
        if minutes:
            arguments += ["timeout", str(minutes * 60), power_shell_command(swaymsg, "off"), "resume", wake]
        arguments += ["unlock", wake]
    return arguments


def listener_directive(arguments):
    """Sway `exec` directive that runs a given argv."""
    return os.fsencode("exec " + shlex.join(arguments))


def listener_line(idle, lock_command, *, screen_off=0, swaymsg=None):
    """Sway directive that starts the managed swayidle listener."""
    arguments = listener_arguments(idle, lock_command, screen_off=screen_off, swaymsg=swaymsg)
    return listener_directive(arguments)


def screen_off_listener_arguments(idle, swaymsg):
    """Argv for a one-shot swayidle: screen off after idle, on with the next input."""
    safe_config_path(idle)
    safe_config_path(swaymsg)
    # swayidle runs every event through `sh -c`, so the resume quits its own
    # listener after waking; otherwise the timeout would fire again and re-off.
    wake = f'{power_shell_command(swaymsg, "on")}; kill "$PPID"'
    return [idle, "-w", "timeout", str(SCREEN_OFF_EVENT_SECONDS),
            power_shell_command(swaymsg, "off"), "resume", wake]


def updated_listener(content, generated):
    """Replace the managed idle listener directives inside the managed block."""
    source = content.splitlines(keepends=True)
    try:
        bounds = block_bounds(source)
    except ValueError as error:
        raise WallpaperError("wallpaper.invalid_config") from error
    if bounds is None:
        return content
    start, end = bounds
    interior = source[start + 1:end]
    kept = without_listener(interior)
    replacement = [line if line.endswith(b"\n") else line + b"\n" for line in generated]
    return b"".join([*source[:start + 1], *kept, *replacement, *source[end:]])


def without_listener(lines):
    """Lines (with their newline) minus the marker and every swayidle lock directive."""
    kept = []
    for first, last, directive in logical_lines(lines):
        if directive == IDLE_MARKER or IDLE.search(directive):
            continue
        kept.extend(lines[first:last])
    return kept


def idle_directives(content):
    """Logical swayidle lock directives of a configuration text."""
    return [line for _, _, line in logical_lines(content.splitlines(keepends=True)) if IDLE.search(line)]


def listener_upgrade(inside, outside=b""):
    """Argv of the current listener when `inside` only holds managed lines from an older version.

    `inside` is the managed block, `outside` the rest of the file. A swayidle lock directive
    outside the block, or one inside that is not exactly a managed line, belongs to the user:
    nothing is replaced then. Older versions launched the managed line without `before-sleep`
    (and the first ones without the swaymsg clauses): the new line keeps the delay of the old one.
    """
    present = idle_directives(inside)
    if not present or idle_directives(outside):
        return None
    idle = executable("swayidle")
    command = lock_listener_command() if idle else None
    if not (idle and command):
        return None
    swaymsg = executable("swaymsg")
    try:
        variants = managed_variants(idle, command, swaymsg)
        if foreign_lock_listeners(inside, variants):
            return None
        # The very first line had no swaymsg clauses at all: it stands for "never", like screen-off 0.
        outdated = {listener_directive(listener_arguments(idle, command, before_sleep=False)): 0}
        for choice in SCREEN_OFF_CHOICES:
            old = listener_arguments(idle, command, screen_off=choice, swaymsg=swaymsg, before_sleep=False)
            outdated.setdefault(listener_directive(old), choice)
        for directive in present:
            if directive in outdated:
                return listener_arguments(idle, command, screen_off=outdated[directive], swaymsg=swaymsg)
    except WallpaperError:
        return None  # an executable path that cannot go into the configuration: nothing to replace
    return None


def upgraded_listener_lines(arguments):
    """Marker and directive of the managed listener for the argv `listener_upgrade` returned."""
    return [IDLE_MARKER, listener_directive(arguments)]


def config_listener_upgrade(content):
    """`listener_upgrade` for a whole Sway configuration: its managed block against the rest."""
    lines = content.splitlines(keepends=True)
    try:
        bounds = block_bounds(lines)
    except ValueError:
        return None
    if bounds is None:
        return None
    start, end = bounds
    return listener_upgrade(b"".join(lines[start + 1:end]), b"".join([*lines[:start + 1], *lines[end:]]))


def relaunch_listener(arguments):
    """Stop the running managed listener and start `arguments` through the live Sway session.

    Sway only runs `exec` at startup, so a listener of an older version would keep running
    (and sleeping unlocked) until the next login. Only processes whose exact command line is
    a managed one are stopped.
    """
    idle, swaymsg = executable("swayidle"), executable("swaymsg")
    command = lock_listener_command()
    if not (idle and command and swaymsg):
        raise WallpaperError("sway.listener_failed")
    stop_managed_listener(managed_variants(idle, command, swaymsg))
    if not apply_live(["exec", shlex.join(arguments)]):
        raise WallpaperError("sway.listener_failed")


def listener_lines(content, *, screen_off=None):
    idle = executable("swayidle")
    if not idle or any(IDLE.search(line) for _, _, line in logical_lines(content.splitlines(keepends=True))):
        return []
    command = lock_listener_command()
    if not command:
        return []
    minutes = configured_screen_off() if screen_off is None else screen_off
    return [IDLE_MARKER, listener_line(idle, command, screen_off=minutes, swaymsg=executable("swaymsg"))]


def managed_variants(idle, command, swaymsg):
    """Argvs of every managed listener line swayshell may have launched."""
    variants = [listener_arguments(idle, command, screen_off=choice, swaymsg=swaymsg, before_sleep=before_sleep)
                for choice in SCREEN_OFF_CHOICES for before_sleep in (True, False)]
    # Earlier versions launched the line without `before-sleep`, and the first ones as
    # `exec <idle> -w lock <command>` with no swaymsg clauses and no unlock; all are migrated
    # like the current lines. The lock handler of the user keeps a different command line and
    # stays foreign.
    variants.extend(listener_arguments(idle, command, before_sleep=before_sleep)
                    for before_sleep in (True, False))
    return variants


def foreign_lock_listeners(content, variants):
    """Swayidle lock handlers of the user: not one of the managed listener lines."""
    generated = {listener_directive(arguments) for arguments in variants}
    return [text for _, _, line in logical_lines(content.splitlines(keepends=True))
            if IDLE.search(text := line.rstrip(b"\r\n")) and text not in generated]


def process_command(pid, proc=Path("/proc")):
    """Command line of a process as argv, or None when it is gone."""
    try:
        raw = (proc / str(pid) / "cmdline").read_bytes()
    except OSError:
        return None
    if not raw:
        return None
    # Only the final terminator goes: an empty argument is part of the command line.
    return [os.fsdecode(part) for part in raw.removesuffix(b"\0").split(b"\0")]


def process_owner(pid, proc=Path("/proc")):
    """User id a process belongs to, or None when it cannot be read."""
    try:
        status = (proc / str(pid) / "status").read_text(encoding="ascii", errors="replace")
    except OSError:
        return None
    for line in status.splitlines():
        if line.startswith("Uid:"):
            try:
                return int(line.split()[1])
            except (IndexError, ValueError):
                return None
    return None


def is_managed_listener(pid, wanted, proc=Path("/proc")):
    """Whether `pid` is, right now, a process of this user running one of the `wanted` argvs."""
    if process_owner(pid, proc) != os.geteuid():
        return False
    arguments = process_command(pid, proc)
    return arguments is not None and tuple(arguments) in wanted


def managed_listener_pids(variants, proc=Path("/proc")):
    """PIDs of the running processes whose exact command line is a managed listener."""
    wanted = {tuple(arguments) for arguments in variants}
    found = []
    for entry in proc.iterdir():
        if not entry.name.isdecimal():
            continue
        pid = int(entry.name)
        if is_managed_listener(pid, wanted, proc):
            found.append(pid)
    return sorted(found)


def stop_managed_listener(variants, proc=Path("/proc")):
    """Stop only swayshell's own swayidle listeners, one PID at a time."""
    wanted = {tuple(arguments) for arguments in variants}
    stopped = []
    for pid in managed_listener_pids(variants, proc):
        # Checked again before every signal: the PID may belong to another process by now.
        if not is_managed_listener(pid, wanted, proc):
            continue
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            continue
        stopped.append(pid)
        for _ in range(20):
            if not is_managed_listener(pid, wanted, proc):
                break
            time.sleep(0.05)
        else:
            if not is_managed_listener(pid, wanted, proc):
                continue
            try:
                os.kill(pid, signal.SIGKILL)
            except OSError:
                continue
    return stopped


def listener_needs_relaunch(content, managed, variants):
    """Whether `content` declares `managed` but it is not running, or an older one still is."""
    if foreign_lock_listeners(content, variants) or listener_directive(managed) not in idle_directives(content):
        return False
    current = managed_listener_pids([managed])
    return not current or current != managed_listener_pids(variants)


def refresh_listener(screen_off, *, home=None):
    """Rewrite the managed idle listener and apply it to the running Sway session.

    Sway re-runs `exec` directives only at startup, so the managed swayidle of
    swayshell is stopped by exact command line and relaunched through Sway with
    the new arguments. A lock handler of the user is respected as is.
    """
    minutes = screen_off_minutes(screen_off)
    idle, swaymsg = executable("swayidle"), executable("swaymsg")
    command = lock_listener_command()
    target = sway_config_path(home)
    if not (idle and command and swaymsg) or not os.path.lexists(target):
        return False
    managed = listener_arguments(idle, command, screen_off=minutes, swaymsg=swaymsg)
    variants = managed_variants(idle, command, swaymsg)

    def transform(original):
        if foreign_lock_listeners(original, variants):
            return original
        return updated_listener(original, [IDLE_MARKER, listener_line(idle, command,
                                                                     screen_off=minutes, swaymsg=swaymsg)])

    # The lock covers the reload too: nobody else writes between the check and it.
    with config_lock(LOCK_TIMEOUT), deferred_stop() as stopped:
        edit = ConfigEdit.prepare(target, transform)
        # Without a session nothing is reloaded: the file is saved for the next one.
        reloading = edit.updated != edit.original and in_session()
        if reloading:
            check_candidate(edit)
        apply_edits([edit])
        if not reloading:
            if not (in_session() and listener_needs_relaunch(edit.original, managed, variants)):
                return False
            # The file is already current but its listener is not: an earlier relaunch failed, or it
            # was saved without a session.
            stop_managed_listener(variants)
            if not apply_live(["exec", shlex.join(managed)]):
                raise WallpaperError("sway.listener_failed")
            return True
        notice = check_applied([edit], target, stopped)
        if notice:
            print(t(notice), file=sys.stderr)
        stop_managed_listener(variants)
        reloaded = apply_live(["reload"])
        # Also after a failed reload: the previous listener is already stopped.
        if not apply_live(["exec", shlex.join(managed)]):
            raise WallpaperError("sway.listener_failed")
        if not reloaded:
            raise WallpaperError("sway.reload_failed")
        return True


def turn_screen_off():
    """Power the display off now and arm a wake-up on the next input event."""
    idle, swaymsg = executable("swayidle"), executable("swaymsg")
    if not (idle and swaymsg):
        raise WallpaperError("wallpaper.screen_off_tools_missing")
    missing = missing_session_error()
    if missing:
        raise WallpaperError(missing)
    unit = f"--unit=swayshell-screen-off-{uuid4().hex}"
    if not run_command(session_command(unit, "--", *screen_off_listener_arguments(idle, swaymsg))):
        raise WallpaperError("wallpaper.screen_off_failed")


def sway_config_path(home=None):
    home = Path.home() if home is None else home
    legacy = home / ".sway/config"
    # A dangling link must not hide the configuration Sway does load.
    if legacy.is_file():
        return legacy
    configured = Path(os.environ.get("XDG_CONFIG_HOME", ""))
    return (configured if configured.is_absolute() else home / ".config") / "sway/config"


def desktop_arguments(mode, color, image):
    if mode == "solid":
        return ["output", "*", "bg", color, "solid_color"]
    return ["output", "*", "bg", f'"{safe_config_path(image)}"', mode]


def default_desktop_line(image=DEFAULT_IMAGE):
    if image is not None:
        candidate = Path(image)
        if candidate.is_file():
            try:
                return os.fsencode(" ".join(desktop_arguments("fill", None, candidate)))
            except WallpaperError:
                pass
    return os.fsencode(" ".join(desktop_arguments("solid", "#000000", None)))


def sway_content(original, arguments=None, *, ensure_listener=False, allow_missing=False):
    lines = original.splitlines(keepends=True)
    bounds = block_bounds(lines)
    if bounds is None:
        if allow_missing:
            return original
        raise WallpaperError("wallpaper.sway_config_missing")
    start, end = bounds
    interior = lines[start + 1:end]
    if arguments is not None or not ensure_listener:
        interior = [line for index, line in enumerate(interior)
                    if not line.startswith(WALLPAPER)
                    or (index > 0 and interior[index - 1].rstrip(b"\r\n") == DEFAULT_WALLPAPER)]
        if arguments:
            interior.append(os.fsencode(" ".join(arguments)) + b"\n")
    if ensure_listener:
        upgrade = config_listener_upgrade(original)
        if upgrade is not None:
            # Lines of an older version (no `before-sleep`) are replaced by the current one.
            interior = without_listener(interior)
        generated = listener_lines(original) if upgrade is None else upgraded_listener_lines(upgrade)
        interior.extend(line + b"\n" for line in generated)
    return b"".join([*lines[:start + 1], *interior, *lines[end:]])


def swaylock_content(original, options=None):
    lines = original.splitlines(keepends=True)
    markers = [line.rstrip(b"\r\n") for line in lines]
    starts = [index for index, line in enumerate(markers) if line == LOCK_BEGIN]
    ends = [index for index, line in enumerate(markers) if line == LOCK_END]
    if starts or ends:
        if len(starts) != 1 or len(ends) != 1 or starts[0] >= ends[0]:
            raise WallpaperError("wallpaper.invalid_config")
        del lines[starts[0]:ends[0] + 1]
        lines = [line.removeprefix(LOCK_DISABLED) for line in lines]
    if options is None:
        return b"".join(lines)
    managed = b"\n".join([LOCK_BEGIN, *options, LOCK_END, b""])
    return managed + b"".join(LOCK_DISABLED + line if LOCK_KEY.match(line) else line for line in lines)


def swaylock_options(mode, color, image):
    options = [f"scaling={mode if mode != 'solid' else 'solid_color'}".encode(), f"color={color[1:]}".encode()]
    if image is not None:
        options.append(os.fsencode(f"image={safe_config_path(image)}"))
    return options


@dataclass
class ConfigEdit:
    path: Path
    target: Path
    original: bytes
    mode: int
    version: tuple | None
    updated: bytes
    private: bool = False
    written_version: tuple | None = None

    @classmethod
    def prepare(cls, path, transform, *, private=False):
        if private and path.is_symlink():
            raise WallpaperError("wallpaper.lock_config_symlink")
        existed = os.path.lexists(path)
        version = None
        # A dangling or looping link, or a file that cannot be read, is reported like any invalid one.
        try:
            target = path.resolve(strict=existed)
            if private and target != path:
                raise WallpaperError("wallpaper.lock_config_symlink")
            if target.is_relative_to("/etc"):
                raise WallpaperError("wallpaper.invalid_config")
            if existed:
                descriptor = os.open(target, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
                with os.fdopen(descriptor, "rb") as config:
                    metadata = os.fstat(config.fileno())
                    if not stat.S_ISREG(metadata.st_mode):
                        raise WallpaperError("wallpaper.invalid_config")
                    version = file_version(metadata)
                    original = config.read()
                    if file_version(os.fstat(config.fileno())) != version:
                        raise WallpaperError("wallpaper.config_changed")
                mode = stat.S_IMODE(metadata.st_mode)
            else:
                original, mode = b"", 0o600
        except (OSError, RuntimeError) as error:
            raise WallpaperError("wallpaper.invalid_config") from error
        return cls(path, target, original, mode, version, transform(original), private)

    def verify(self, expected):
        try:
            if self.path.resolve() == self.target:
                try:
                    actual = file_version(self.target.lstat())
                except FileNotFoundError:
                    actual = None
                if actual == expected:
                    return
        except (OSError, RuntimeError) as error:
            raise WallpaperError("wallpaper.config_changed") from error
        raise WallpaperError("wallpaper.config_changed")

    def commit(self):
        mode = self.mode & 0o644 if self.private else self.mode & 0o777
        if self.updated == self.original and (self.version is None or not self.private or mode == self.mode):
            return
        self.verify(self.version)
        self.target.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
        if self.version is not None:
            backup = self.path.with_name(self.path.name + ".swayshell-wallpaper.bak")
            write_file(backup, self.original, 0o600, backup=True)
        metadata = write_file(self.target, self.updated, mode, before_replace=lambda: self.verify(self.version))
        self.written_version = file_version(metadata)

    def rollback(self):
        if self.version is not None:
            write_file(self.target, self.original, self.mode, before_replace=lambda: self.verify(self.written_version))
        else:
            self.verify(self.written_version)
            self.target.unlink(missing_ok=True)


def apply_edits(edits):
    completed = []
    try:
        for edit in edits:
            edit.commit()
            if edit.written_version is not None:
                completed.append(edit)
    except (OSError, WallpaperError) as error:
        if rollback_edits(completed):
            raise
        raise WallpaperError("wallpaper.restore_failed") from error


def rollback_edits(edits):
    """Put every written file back, even if one fails; False when any could not be."""
    restored = True
    for edit in reversed(edits):
        if edit.written_version is not None:
            try:
                edit.rollback()
            except (OSError, WallpaperError):
                restored = False
    return restored


def check_candidate(edit):
    """Check the new Sway configuration from a copy, so that a rejected one is never put in place."""
    if edit.updated == edit.original:
        return
    with candidate_file(edit.path, edit.updated) as candidate:
        if candidate is None:
            return
        result = check_reload(candidate, replaced=edit.path)
    if blocks(result):
        raise WallpaperError(result)


def check_applied(edits, sway_config, stopped):
    """Before a reload: put the previous files back when Sway rejects the new ones.

    They are also put back when `stopped` holds a signal asking the process to end.
    Returns the notice to show when Sway could not start to check them.
    """
    result = check_reload(sway_config)
    if stopped:
        result = INTERRUPTED
        stopped.clear()  # answered: the files go back and the message says why
    if blocks(result):
        raise WallpaperError(result if rollback_edits(edits) else f"{result}_unrestored")
    return result


def run_command(arguments, *, timeout=12):
    """True si termina bien; None, no False, si vence el plazo: la orden pudo llegar a cursarse."""
    try:
        return subprocess.run(  # noqa: S603 - resolved executable and separately validated argument list
            arguments, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=timeout, check=False,
        ).returncode == 0
    except subprocess.TimeoutExpired:
        return None
    except (OSError, subprocess.SubprocessError):
        return False


def apply_live(arguments):
    swaymsg = executable("swaymsg")
    try:
        return bool(swaymsg and run_command([swaymsg, "--", *arguments]))
    except (OSError, subprocess.SubprocessError):
        return False


def swaylock_dependencies():
    if not (executable("swaylock") and executable("pgrep")):
        return "wallpaper.lock_tools_missing"
    missing = missing_session_error()
    if missing:
        return missing
    if not executable("systemd-run"):
        return "wallpaper.lock_session_missing"
    return ""


def lock_dependencies():
    missing = swaylock_dependencies()
    if configured_lock_backend() == "swaylock" and not missing:
        return ""
    return "" if shell_available() else missing


def session_command(*arguments):
    runner = executable("systemd-run")
    if not runner:
        raise WallpaperError("wallpaper.session_failed")
    environment = [
        f"--setenv={key}={os.environ[key]}" for key in
        ("WAYLAND_DISPLAY", "SWAYSOCK", "XDG_RUNTIME_DIR", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_STATE_HOME")
        if os.environ.get(key)
    ]
    return [runner, "--user", "--collect", "--quiet", "--expand-environment=no", *environment, *arguments]


def lock_session_fallback(*, ipc_attempted=False, ipc_timed_out=False, deadline=None):
    if deadline is None:
        deadline = time.monotonic() + LOCK_BUDGET_S
    locker, pgrep = executable("swaylock"), executable("pgrep")
    if not (locker and pgrep):
        raise WallpaperError("wallpaper.lock_failed" if ipc_attempted else "wallpaper.lock_tools_missing")
    missing = missing_session_error()
    if missing:
        raise WallpaperError(missing)
    if not executable("systemd-run"):
        raise WallpaperError("wallpaper.lock_session_missing")
    # Only a swaylock on this session's display covers it: one of another session does not count.
    display = f"WAYLAND_DISPLAY={os.environ['WAYLAND_DISPLAY']}"
    probe = [pgrep, "-u", str(os.geteuid()), "--env", display, "-x", "swaylock"]
    if run_command(probe, timeout=LOCK_PGREP_TIMEOUT_S):
        return
    # The unit outlives this process: lock_exec drops the request if this process is gone.
    unit = f"swayshell-session-lock-{uuid4().hex}.service"
    launch = session_command(
        f"--unit={unit}", "--property=Type=forking", "--",
        sys.executable, "-I", "-B", str(ROOT / "lib/swayshell/lock_exec.py"), str(os.getpid()), locker, "-f",
    )
    launched = run_command(launch, timeout=max(deadline - time.monotonic(), LOCK_LAUNCH_MIN_S))
    # Aunque el nuestro falle, otro swaylock puede haber bloqueado ya la sesión.
    if launched or (launched is False and run_command(probe, timeout=LOCK_PGREP_TIMEOUT_S)):
        return
    if launched is None:
        # La unidad puede estar ya en cola: salir ahora la anularía. Matar este proceso sí la anula.
        # `swaylock -f` termina al bloquear: la unidad queda activa entonces, no por existir el proceso.
        systemctl = executable("systemctl")
        grace = time.monotonic() + LOCK_LAUNCH_GRACE_S
        while time.monotonic() < grace:
            time.sleep(LOCK_CONFIRM_DELAY)
            if systemctl and run_command([systemctl, "--user", "is-active", "--quiet", unit],
                                         timeout=LOCK_PGREP_TIMEOUT_S):
                return
            if ipc_timed_out and ipc_is_locked(timeout=LOCK_PGREP_TIMEOUT_S):
                return
    raise WallpaperError("wallpaper.lock_failed")


def lock_session():
    deadline = time.monotonic() + LOCK_BUDGET_S
    if configured_lock_backend() == "swaylock" and not swaylock_dependencies():
        lock_session_fallback(deadline=deadline)
        return
    ipc = ipc_lock_command()
    # None: venció el plazo, pero el shell pudo recibir la orden y estar bloqueando.
    sent = run_command(ipc, timeout=LOCK_IPC_TIMEOUT_S) if ipc else False
    if sent is not False and confirm_shell_locked():
        return
    try:
        lock_session_fallback(ipc_attempted=bool(ipc), ipc_timed_out=sent is None, deadline=deadline)
    except WallpaperError:
        # El shell pudo terminar de bloquear mientras el respaldo fallaba.
        if sent is False or not ipc_is_locked(timeout=LOCK_IPC_TIMEOUT_S):
            raise


def change(action, target, mode, value, *, home, assets, library, sway_config, lock_config):
    if target not in DESTINATIONS or mode not in MODES:
        raise WallpaperError("wallpaper.invalid_option")
    if mode == "solid" and not value:
        value = COLOR
    if action != "restore" and mode == "solid" and not RGB_PATTERN.fullmatch(value):
        raise WallpaperError("wallpaper.invalid_color")
    edits = []
    upgrade = None
    if action == "apply":
        desktop = target in ("desktop", "both")
        lock = target in ("lock", "both")
        image = store_image(value, home, assets, library, for_lock=lock) if mode != "solid" else None
        color = value if mode == "solid" else COLOR
        arguments = desktop_arguments(mode, color, image)
        options = swaylock_options(mode, color, image)
        if desktop or os.path.lexists(sway_config):
            edits.append(ConfigEdit.prepare(sway_config, lambda original: sway_content(
                original, arguments if desktop else None, ensure_listener=True, allow_missing=not desktop,
            )))
            # A managed listener of an older version is replaced in the file and its running
            # process relaunched: Sway only runs `exec` at startup, so it would keep sleeping unlocked.
            upgrade = config_listener_upgrade(edits[0].original)
        if lock:
            edits.append(ConfigEdit.prepare(lock_config, lambda original: swaylock_content(original, options),
                                            private=True))
        live = arguments if desktop else None
    elif action == "restore":
        live = None
        if os.path.lexists(sway_config):
            edits.append(ConfigEdit.prepare(sway_config, lambda original: sway_content(original, allow_missing=True)))
            if block_bounds(edits[-1].original.splitlines(keepends=True)):
                live = ["reload"]
        if os.path.lexists(lock_config):
            edit = ConfigEdit.prepare(lock_config, swaylock_content, private=True)
            if edit.original != edit.updated:
                edits.append(edit)
    else:
        raise WallpaperError("wallpaper.invalid_option")
    notice = ""
    listener_failed = False
    with deferred_stop() as stopped:
        if live == ["reload"] and in_session():
            check_candidate(edits[0])  # the Sway configuration, when it has to be reloaded
        apply_edits(edits)
        if upgrade is not None and in_session():
            try:
                relaunch_listener(upgrade)
            except WallpaperError:
                listener_failed = True
        if live == ["reload"]:
            if not in_session():
                return "wallpaper.saved_offline"
            notice = check_applied(edits, sway_config, stopped)
        # A stop waits for the reload too, not only for the check of what was written.
        if live and not apply_live(live):
            return "sway.listener_failed" if listener_failed else "wallpaper.saved_offline"
    if listener_failed:
        return "sway.listener_failed"
    if notice == START_FAILED:
        return notice
    return "wallpaper.restored" if action == "restore" else "wallpaper.saved"
