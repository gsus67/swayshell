"""Validate, store and apply desktop and lock-screen backgrounds."""

from dataclasses import dataclass
import hashlib
from io import BytesIO
import os
from pathlib import Path
import re
import shlex
import shutil
import stat
import subprocess
from uuid import uuid4

from swayshell.config import RGB_PATTERN
from swayshell.sway_config import (
    DEFAULT_WALLPAPER, IDLE, IDLE_MARKER, WALLPAPER, block_bounds, logical_lines, write_file,
)


MAX_BYTES = 64 * 1024 * 1024
MAX_SIDE = 16384
MAX_PIXELS = 100_000_000
MODES = ("fill", "fit", "center", "tile", "solid")
DESTINATIONS = ("desktop", "lock", "both")
COLOR = "#181825"
DEFAULT_IMAGE = Path(__file__).resolve().parents[2] / "assets/wallpapers/swayshell-maple-1.png"
IMAGE_SUFFIXES = (".png", ".jpg", ".jpeg", ".webp", ".gif")
UNSAFE_TEXT = re.compile(r"[\x00-\x1f\x7f\"']")
UNSAFE_CONFIG_PATH = re.compile(r'''[\\$\x60;,:#~*?\[\]{}]''')
LOCK_BEGIN = b"# BEGIN swayshell wallpaper"
LOCK_END = b"# END swayshell wallpaper"
LOCK_DISABLED = b"# swayshell wallpaper disabled: "
LOCK_KEY = re.compile(rb"\s*(?:image|scaling|color)\s*=")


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
    for directory in (assets, home / "Pictures", home / "Imágenes", library):
        try:
            entries = sorted(directory.iterdir(), key=lambda path: (path.name.casefold(), path.name))
            images.extend({"name": path.name, "path": str(path)} for path in entries
                          if path.suffix.lower() in IMAGE_SUFFIXES
                          and not UNSAFE_TEXT.search(path.name) and path.is_file())
        except OSError:
            continue
    return images


def executable(name):
    found = shutil.which(name)
    return str(Path(found).resolve()) if found else None


def listener_line(idle, lock):
    safe_config_path(idle)
    safe_config_path(lock)
    return os.fsencode(f"exec {shlex.quote(idle)} -w lock {shlex.quote(shlex.quote(lock) + ' -f')}")


def listener_lines(content):
    idle, lock = executable("swayidle"), executable("swaylock")
    if not idle or not lock or any(IDLE.search(line) for _, _, line in logical_lines(content.splitlines(keepends=True))):
        return []
    return [IDLE_MARKER, listener_line(idle, lock)]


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
        interior.extend(line + b"\n" for line in listener_lines(original))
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


def file_version(metadata):
    return metadata.st_mtime_ns, metadata.st_size, metadata.st_dev, metadata.st_ino, metadata.st_mode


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
        target = path.resolve(strict=existed)
        if private and target != path:
            raise WallpaperError("wallpaper.lock_config_symlink")
        if target.is_relative_to("/etc"):
            raise WallpaperError("wallpaper.invalid_config")
        version = None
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
    except (OSError, WallpaperError):
        for edit in reversed(completed):
            edit.rollback()
        raise


def run_command(arguments):
    return subprocess.run(  # noqa: S603 - resolved executable and separately validated argument list
        arguments, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=12, check=False,
    ).returncode == 0


def apply_live(arguments):
    swaymsg = executable("swaymsg")
    try:
        return bool(swaymsg and run_command([swaymsg, "--", *arguments]))
    except (OSError, subprocess.SubprocessError):
        return False


def lock_dependencies():
    if not (executable("swaylock") and executable("pgrep")):
        return "wallpaper.lock_tools_missing"
    if not (executable("systemd-run") and os.environ.get("WAYLAND_DISPLAY") and os.environ.get("SWAYSOCK")):
        return "wallpaper.lock_session_missing"
    return ""


def session_command(*arguments):
    runner = executable("systemd-run")
    if not runner:
        raise WallpaperError("wallpaper.session_failed")
    environment = [
        f"--setenv={key}={os.environ[key]}" for key in
        ("WAYLAND_DISPLAY", "SWAYSOCK", "XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_STATE_HOME")
        if os.environ.get(key)
    ]
    return [runner, "--user", "--collect", "--quiet", "--expand-environment=no", *environment, *arguments]


def lock_session():
    reason = lock_dependencies()
    if reason:
        raise WallpaperError(reason)
    pgrep = executable("pgrep")
    if pgrep and run_command([pgrep, "-u", str(os.geteuid()), "-x", "swaylock"]):
        return
    locker = executable("swaylock")
    if not locker or not run_command(session_command(
        f"--unit=swayshell-session-lock-{uuid4().hex}", "--property=Type=forking", "--", locker, "-f",
    )):
        raise WallpaperError("wallpaper.lock_failed")


def change(action, target, mode, value, *, home, assets, library, sway_config, lock_config):
    if target not in DESTINATIONS or mode not in MODES:
        raise WallpaperError("wallpaper.invalid_option")
    if mode == "solid" and not value:
        value = COLOR
    if action != "restore" and mode == "solid" and not RGB_PATTERN.fullmatch(value):
        raise WallpaperError("wallpaper.invalid_color")
    edits = []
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
    apply_edits(edits)
    if live and not apply_live(live):
        return "wallpaper.saved_offline"
    return "wallpaper.restored" if action == "restore" else "wallpaper.saved"
