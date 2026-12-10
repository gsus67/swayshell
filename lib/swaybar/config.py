"""Validation and private, atomic storage for sway-bar JSON files."""

import json
import math
import os
from pathlib import Path
import re
import tempfile


SECTIONS = ("left", "center", "right")
ID_PATTERN = re.compile(r"[a-z][a-z0-9-]{0,63}")
COLOR_PATTERN = re.compile(r"#[0-9a-fA-F]{6}(?:[0-9a-fA-F]{2})?")


class ConfigError(ValueError):
    """Invalid sway-bar input."""


def xdg_dir(variable, fallback):
    path = Path(os.environ.get(variable, ""))
    return (path if path.is_absolute() else Path.home() / fallback) / "sway-bar"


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
    bar = {"position": "top", "height": 34, "margin": 8, "style": "islands",
           "opacity": 1.0, "panelOpacity": 1.0, "iconSet": "unicode"}
    bar.update(defaults.get("bar", {}))
    bar.update(object_fields(data.get("bar", {}), bar.keys() | {"color"}, "bar"))
    if bar["position"] not in ("top", "bottom"):
        raise ConfigError("bar.position inválida")
    if bar["style"] not in ("islands", "flat"):
        raise ConfigError("bar.style: debe ser islands o flat")
    if bar["iconSet"] not in ("unicode", "nerd"):
        raise ConfigError("bar.iconSet: debe ser unicode o nerd")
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
    for section in SECTIONS:
        islands = requested.get(section, defaults.get("layout", {}).get(section, []))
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
        object_fields(entry, {"enabled", "settings"}, module_id)
        if "enabled" in entry and type(entry["enabled"]) is not bool:
            raise ConfigError(f"{module_id}.enabled debe ser booleano")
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
