"""Validation and private, atomic storage for swayshell JSON files."""

import fcntl
import json
import math
import os
from pathlib import Path
import re
import shutil
import stat
import sys
import tempfile
import tomllib


SECTIONS = ("left", "center-left", "center", "center-right", "right")
ID_PATTERN = re.compile(r"[a-z][a-z0-9-]{0,63}")
COLOR_PATTERN = re.compile(r"#[0-9a-fA-F]{6}(?:[0-9a-fA-F]{2})?")
RGB_PATTERN = re.compile(r"#[0-9a-fA-F]{6}")
ICON_SETS = ("auto", "unicode", "nerd")
ICON_FONT_PATTERN = re.compile(r"[A-Za-z0-9 -]{0,64}")
MAX_ORDER = 2147483647


class ConfigError(ValueError):
    """Invalid swayshell input."""


def xdg_dir(variable, fallback):
    path = Path(os.environ.get(variable, ""))
    return (path if path.is_absolute() else Path.home() / fallback) / "swayshell"


def _copy_config_tree(source, target, *, relative=Path()):
    root = relative == Path()
    for entry in sorted(source.iterdir()):
        entry_relative = relative / entry.name
        if root and entry.name == "app":
            print(f"Migración: se omitió {str(entry_relative)!r} (enlace de instalación).",
                  file=sys.stderr)
            continue  # The installer links the current checkout separately.
        destination = target / entry.name
        if entry.is_symlink():
            if not (root and entry.name == "config.json"):
                print(f"Migración: se omitió {str(entry_relative)!r} (enlace simbólico).",
                      file=sys.stderr)
                continue
            # Linked dotfiles were supported. Copy their contents into a private file.
            try:
                entry = entry.resolve(strict=True)
            except (FileNotFoundError, NotADirectoryError, RuntimeError) as error:
                raise ConfigError("config.json: enlace de migración roto o circular") from error
            if not entry.is_file():
                raise ConfigError("config.json: el enlace de migración no apunta a un archivo")
        if entry.is_dir():
            destination.mkdir(mode=0o700)
            _copy_config_tree(entry, destination, relative=entry_relative)
        elif entry.is_file():
            descriptor = os.open(entry, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            with os.fdopen(descriptor, "rb") as original:
                if not stat.S_ISREG(os.fstat(original.fileno()).st_mode):
                    raise ConfigError("un archivo cambió durante la migración")
                descriptor = os.open(destination, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                with os.fdopen(descriptor, "wb") as copy:
                    shutil.copyfileobj(original, copy)
                    copy.flush()
                    os.fsync(copy.fileno())
        else:
            print(f"Migración: se omitió {str(entry_relative)!r} (archivo especial).",
                  file=sys.stderr)
    sync_directory(target)


def migrate_config(config_dir):
    """Publish a private copy of the legacy config once, leaving the source intact."""
    legacy = config_dir.with_name("sway-bar")
    if os.path.lexists(config_dir) or not legacy.is_dir():
        return False
    descriptor = os.open(config_dir.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        fcntl.flock(descriptor, fcntl.LOCK_EX)
        if os.path.lexists(config_dir):
            return False
        with tempfile.TemporaryDirectory(prefix=".swayshell-", dir=config_dir.parent) as staging:
            _copy_config_tree(legacy.resolve(), Path(staging))
            if os.path.lexists(config_dir):
                return False
            os.rename(staging, config_dir)
        os.fsync(descriptor)
    finally:
        os.close(descriptor)
    return True


def identifier(value):
    if not isinstance(value, str) or not ID_PATTERN.fullmatch(value):
        raise ConfigError("ID inválido")
    return value


def _pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ConfigError("clave JSON duplicada")
        result[key] = value
    return result


def _number(raw):
    value = float(raw)
    if not math.isfinite(value):
        raise ConfigError("número JSON no finito")
    return value


def load_json(path):
    try:
        with path.open(encoding="utf-8") as source:
            return json.load(source, object_pairs_hook=_pairs,
                             parse_constant=_number, parse_float=_number)
    except (ValueError, RecursionError) as exc:
        reason = exc.msg if isinstance(exc, json.JSONDecodeError) else (
            str(exc) if isinstance(exc, ConfigError) else "codificación o valor inválido"
        )
        raise ConfigError(f"{path.name}: {reason}") from exc


def omarchy_colors(path):
    """Read the two RGB colors used by the transparent bar, when available."""
    limit = 65536
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as source:
            if not stat.S_ISREG(os.fstat(source.fileno()).st_mode):
                return {}
            raw = source.read(limit + 1)
        if len(raw) > limit:
            return {}
        colors = tomllib.loads(raw.decode("utf-8"))
    except (OSError, ValueError, RecursionError):
        return {}
    return {key: colors[key] for key in ("foreground", "accent")
            if isinstance(colors.get(key), str) and RGB_PATTERN.fullmatch(colors[key])}


def object_fields(data, allowed, label):
    if not isinstance(data, dict):
        raise ConfigError(f"{label}: se esperaba un objeto")
    if data.keys() - allowed:
        raise ConfigError(f"{label}: campo desconocido")
    return data


def validate_config(data, defaults=None):
    data = object_fields(data, {"version", "theme", "bar", "layout", "modules"}, "config")
    if type(data.get("version", 1)) is not int or data.get("version", 1) != 1:
        raise ConfigError("config: version debe ser 1")
    defaults = defaults or {}
    theme = identifier(data.get("theme", defaults.get("theme", "catppuccin-mocha")))
    bar = {"position": "top", "height": 26, "margin": 4, "look": "omarchy", "style": "islands",
           "opacity": 1.0, "panelOpacity": 1.0, "iconSet": "auto", "iconFont": "",
           "dragReorder": True}
    legacy_style = {"style", "color", "opacity"}
    default_bar = defaults.get("bar", {})
    if "look" not in default_bar and legacy_style & default_bar.keys():
        bar["look"] = "catppuccin"
    bar.update(default_bar)
    requested_bar = object_fields(data.get("bar", {}), bar.keys() | {"color"}, "bar")
    if "look" not in requested_bar and legacy_style & requested_bar.keys():
        bar["look"] = "catppuccin"
    bar.update(requested_bar)
    if bar["position"] not in ("top", "bottom"):
        raise ConfigError("bar.position inválida")
    if bar["look"] not in ("omarchy", "catppuccin"):
        raise ConfigError("bar.look: debe ser omarchy o catppuccin")
    if bar["style"] not in ("islands", "flat"):
        raise ConfigError("bar.style: debe ser islands o flat")
    if not isinstance(bar["iconSet"], str) or bar["iconSet"] not in ICON_SETS:
        raise ConfigError("bar.iconSet: debe ser auto, unicode o nerd")
    if not isinstance(bar["iconFont"], str) or not ICON_FONT_PATTERN.fullmatch(bar["iconFont"]):
        raise ConfigError("bar.iconFont: cadena de hasta 64 letras, dígitos, espacios o guiones")
    if type(bar["dragReorder"]) is not bool:
        raise ConfigError("bar.dragReorder: debe ser true o false")
    for key, minimum, maximum in (("height", 24, 96), ("margin", 0, 48)):
        if type(bar[key]) is not int or not minimum <= bar[key] <= maximum:
            raise ConfigError(f"bar.{key}: valor fuera de rango")
    for key in ("opacity", "panelOpacity"):
        if type(bar[key]) not in (int, float) or not 0 <= bar[key] <= 1:
            raise ConfigError(f"bar.{key}: debe ser un número entre 0.0 y 1.0")
    if "color" in bar and (
        not isinstance(bar["color"], str) or not COLOR_PATTERN.fullmatch(bar["color"])
    ):
        raise ConfigError("bar.color: debe ser una cadena #RRGGBB o #RRGGBBAA")

    requested = object_fields(data.get("layout", {}), set(SECTIONS), "layout")
    layout = {}
    placed = set()
    inherited_layout = {} if "layout" in data else defaults.get("layout", {})
    for section in SECTIONS:
        islands = requested.get(section, inherited_layout.get(section, []))
        if not isinstance(islands, list):
            raise ConfigError(f"layout.{section}: se esperaba una lista de islas")
        for island in islands:
            if not isinstance(island, list) or not island:
                raise ConfigError(f"layout.{section}: isla inválida")
            for value in island:
                module_id = identifier(value)
                if module_id in placed:
                    raise ConfigError(f"{module_id}: posición duplicada")
                placed.add(module_id)
        layout[section] = islands

    modules = {}
    overrides = data.get("modules", {})
    if not isinstance(overrides, dict):
        raise ConfigError("modules: se esperaba un objeto")
    for module_id, entry in overrides.items():
        identifier(module_id)
        object_fields(entry, {"enabled", "settings", "section", "order"}, module_id)
        if "enabled" in entry and type(entry["enabled"]) is not bool:
            raise ConfigError(f"{module_id}.enabled debe ser booleano")
        if "section" in entry and entry["section"] not in SECTIONS:
            raise ConfigError(f"{module_id}.section: debe ser una de {', '.join(SECTIONS)}")
        if "order" in entry and (
            type(entry["order"]) is not int or not 0 <= entry["order"] <= MAX_ORDER
        ):
            raise ConfigError(f"{module_id}.order: debe ser un entero entre 0 y {MAX_ORDER}")
        # Settings are checked during resolution so a bad module stays isolated.
        modules[module_id] = dict(entry)
    return {"version": 1, "theme": theme, "bar": bar, "layout": layout, "modules": modules}


def atomic_json(path, data):
    encoded = json.dumps(data, ensure_ascii=True, allow_nan=False, indent=2) + "\n"
    atomic_bytes(path, encoded.encode("utf-8"))


def atomic_bytes(path, data):
    # Preserve dotfile-manager links; atomically replace their final target.
    if path.is_symlink():
        try:
            path = path.resolve(strict=True)
        except (OSError, RuntimeError) as error:
            raise ConfigError("enlace de configuración roto o circular") from error
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb", dir=path.parent, prefix=f".{path.name}.",
            delete=False,
        ) as output:
            temporary = Path(output.name)
            output.write(data)
            output.flush()
            os.fsync(output.fileno())
        temporary.replace(path)
        sync_directory(path.parent)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def sync_directory(path):
    descriptor = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)
