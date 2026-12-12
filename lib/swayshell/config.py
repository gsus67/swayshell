"""Validation and private, atomic storage for swayshell JSON files."""

import fcntl
from copy import deepcopy
from functools import cache
import json
import logging
import math
import os
from pathlib import Path
import re
import shutil
import stat
import sys
import tempfile
import tomllib

from .i18n import DEFAULT_LANGUAGE, LANGUAGES, normalize_language, t, using_language


SECTIONS = ("left", "center-left", "center", "center-right", "right")
RETIRED_MODULES = {"about", "settings"}
ID_PATTERN = re.compile(r"[a-z][a-z0-9-]{0,63}")
COLOR_PATTERN = re.compile(r"#[0-9a-fA-F]{6}(?:[0-9a-fA-F]{2})?")
RGB_PATTERN = re.compile(r"#[0-9a-fA-F]{6}")
TOML_COLOR_LINE = re.compile(
    r"""[ \t]*([a-zA-Z0-9_-]+)[ \t]*=[ \t]*(['"])(#[0-9a-fA-F]{6})\2[ \t]*(?:#[^\r]*)?\r?"""
)
DEFAULT_THEME = "catppuccin-mocha"
THEME_SOURCES = ("swayshell", "builtin", "omarchy")
APPEARANCE_KEYS = ("panelMode", "accent", "theme.source", "style", "background.mode", "background.color", "groups")
PANEL_MODES = ("dark", "light")
ICON_SETS = ("auto", "unicode", "nerd")
ICON_FONT_PATTERN = re.compile(r"[A-Za-z0-9 -]{0,64}")
MAX_ORDER = 2147483647
LOG = logging.getLogger(__name__)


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
            print(t("migration.skip_app", path=repr(str(entry_relative))),
                  file=sys.stderr)
            continue  # The installer links the current checkout separately.
        destination = target / entry.name
        if entry.is_symlink():
            if not (root and entry.name == "config.json"):
                print(t("migration.skip_symlink", path=repr(str(entry_relative))),
                      file=sys.stderr)
                continue
            # Linked dotfiles were supported. Copy their contents into a private file.
            try:
                entry = entry.resolve(strict=True)
            except (FileNotFoundError, NotADirectoryError, RuntimeError) as error:
                raise ConfigError(t("migration.broken_config")) from error
            if not entry.is_file():
                raise ConfigError(t("migration.config_target"))
        if entry.is_dir():
            destination.mkdir(mode=0o700)
            _copy_config_tree(entry, destination, relative=entry_relative)
        elif entry.is_file():
            descriptor = os.open(entry, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            with os.fdopen(descriptor, "rb") as original:
                if not stat.S_ISREG(os.fstat(original.fileno()).st_mode):
                    raise ConfigError(t("migration.file_changed"))
                descriptor = os.open(destination, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                with os.fdopen(descriptor, "wb") as copy:
                    shutil.copyfileobj(original, copy)
                    copy.flush()
                    os.fsync(copy.fileno())
        else:
            print(t("migration.skip_special", path=repr(str(entry_relative))),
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
        raise ConfigError(t("config.invalid_id"))
    return value


def _pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ConfigError(t("config.duplicate_key"))
        result[key] = value
    return result


def _number(raw):
    value = float(raw)
    if not math.isfinite(value):
        raise ConfigError(t("config.non_finite"))
    return value


def load_json(path):
    try:
        with path.open(encoding="utf-8") as source:
            return json.load(source, object_pairs_hook=_pairs,
                             parse_constant=_number, parse_float=_number)
    except (ValueError, RecursionError) as exc:
        if isinstance(exc, json.JSONDecodeError):
            reason = t("config.invalid_json", line=exc.lineno, column=exc.colno)
        else:
            reason = str(exc) if isinstance(exc, ConfigError) else t("config.invalid_encoding")
        raise ConfigError(f"{path.name}: {reason}") from exc


def configured_language(config_dir=None, *, fallback=DEFAULT_LANGUAGE):
    if config_dir is None:
        config_dir = xdg_dir("XDG_CONFIG_HOME", ".config")
    if not os.path.lexists(config_dir):
        config_dir = config_dir.with_name("sway-bar")
    path = config_dir / "config.json"
    try:
        # Help and diagnostics should still work if the settings file is damaged.
        raw = load_json(path) if stat.S_ISREG(path.stat().st_mode) else {}
    except (ConfigError, OSError):
        raw = {}
    language = raw.get("lang") if isinstance(raw, dict) else None
    return language if language in LANGUAGES else normalize_language(fallback)


def palette_text(path):
    """Read a small regular palette file without following a final symlink."""
    limit = 65536
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as source:
            if not stat.S_ISREG(os.fstat(source.fileno()).st_mode):
                return ""
            raw = source.read(limit + 1)
        if len(raw) > limit:
            return ""
        return raw.decode("utf-8")
    except (OSError, ValueError):
        return ""


def omarchy_colors(path):
    """Preserve palette import for configurations with a legacy theme name."""
    try:
        colors = tomllib.loads(palette_text(path))
    except (ValueError, RecursionError):
        return {}
    return {key: colors[key] for key in ("foreground", "accent")
            if isinstance(colors.get(key), str) and RGB_PATTERN.fullmatch(colors[key])}


def parse_palette_toml(text):
    """Accept only flat, quoted RGB assignments and comments."""
    values = {}
    for line in text.split("\n"):
        if re.fullmatch(r"[ \t\r]*(?:#.*)?", line):
            continue
        match = TOML_COLOR_LINE.fullmatch(line)
        if not match or match[1] in values:
            return {}
        values[match[1]] = match[3]
    return values


OMARCHY_PALETTE_KEYS = {
    "background": "base", "color0": "surface", "foreground": "text", "color15": "muted",
    "accent": "accent", "color3": "warning", "color1": "critical",
}


def omarchy_palette_paths():
    relative = "current/theme/colors.toml"
    return (xdg_dir("XDG_STATE_HOME", ".local/state").with_name("omarchy") / relative,
            Path.home() / ".config/omarchy" / relative)


def palette_overrides(source, config_dir):
    if source == "builtin":
        return {}
    if source == "omarchy":
        for path in omarchy_palette_paths():
            colors = parse_palette_toml(palette_text(path))
            palette = {target: colors[key] for key, target in OMARCHY_PALETTE_KEYS.items() if key in colors}
            if palette:
                return palette
        return {}
    try:
        colors = json.loads(palette_text(config_dir / "palette.json") or palette_text(config_dir / "theme.json"))
    except (ValueError, RecursionError):
        return {}
    if not isinstance(colors, dict):
        return {}
    return {key: colors[key] for key in OMARCHY_PALETTE_KEYS.values()
            if isinstance(colors.get(key), str) and RGB_PATTERN.fullmatch(colors[key])}


def object_fields(data, allowed, label):
    if not isinstance(data, dict):
        raise ConfigError(t("config.expected_object", label=label))
    if data.keys() - allowed:
        raise ConfigError(t("config.unknown_field", label=label))
    return data


@cache
def bundled_accents():
    path = Path(__file__).resolve().parents[2] / "themes" / f"{DEFAULT_THEME}.json"
    return load_json(path)["namedAccents"]


def valid_accent(value):
    return isinstance(value, str) and (
        value == "auto" or RGB_PATTERN.fullmatch(value) is not None or value in bundled_accents()
    )


def bar_groups(value):
    if not isinstance(value, list) or any(not isinstance(group, list) or not group for group in value):
        raise ConfigError(t("config.bar_groups"))
    ids = [identifier(module_id) for group in value for module_id in group]
    if len(ids) != len(set(ids)):
        raise ConfigError(t("config.bar_groups"))
    return value


def change_appearance(raw, fields):
    changed = deepcopy(raw)
    bar = changed.setdefault("bar", {})
    seen = set()
    for key, value in fields:
        if (key in seen or key not in APPEARANCE_KEYS
                or (key == "panelMode" and value not in PANEL_MODES)
                or (key == "accent" and not valid_accent(value))
                or (key == "style" and value not in ("plano", "gotas"))):
            raise ConfigError(t("cli.invalid_appearance", key=key))
        seen.add(key)
        if key == "theme.source":
            changed["theme"] = {"source": value}
        elif key.startswith("background."):
            bar["background"] = {**bar.get("background", {}), key.split(".")[1]: value}
        elif key == "groups":
            bar[key] = [
                [item.strip() for item in group.split(",")] for group in value.split("|")
            ] if value.strip() else []
        else:
            bar[key] = value
    return changed


def remove_module_references(data, module_ids):
    """Remove module overrides and placements while preserving unrelated settings."""
    if not isinstance(data, dict):
        return data
    targets = set(module_ids)

    def clean_groups(groups):
        if not isinstance(groups, list):
            return groups
        result = []
        for group in groups:
            if isinstance(group, list):
                kept = [item for item in group if item not in targets]
                if group and not kept:
                    continue
                result.append(kept)
            else:
                result.append(group)
        return result

    cleaned = dict(data)
    if isinstance(data.get("modules"), dict):
        cleaned["modules"] = {key: value for key, value in data["modules"].items() if key not in targets}
    if isinstance(data.get("layout"), dict):
        cleaned["layout"] = {key: clean_groups(value) for key, value in data["layout"].items()}
    if isinstance(data.get("bar"), dict) and "groups" in data["bar"]:
        cleaned["bar"] = {**data["bar"], "groups": clean_groups(data["bar"]["groups"])}
    return data if cleaned == data else cleaned


def retire_bar_modules(data):
    """Remove retired module overrides and placements while preserving unrelated settings."""
    return remove_module_references(data, RETIRED_MODULES)


def validate_config(data, defaults=None):
    data = retire_bar_modules(data)
    data = object_fields(data, {"version", "lang", "theme", "bar", "layout", "modules"}, "config")
    if type(data.get("version", 1)) is not int or data.get("version", 1) != 1:
        raise ConfigError(t("config.version"))
    defaults = defaults or {}
    lang = normalize_language(data.get("lang", defaults.get("lang", DEFAULT_LANGUAGE)))
    theme = data.get("theme", defaults.get("theme", DEFAULT_THEME))
    if theme == DEFAULT_THEME:
        theme = {"source": "swayshell"}
    if isinstance(theme, dict):
        theme = object_fields(theme, {"source"}, "theme")
        source = theme.get("source", "swayshell")
        if source not in THEME_SOURCES:
            raise ConfigError(t("config.theme_source"))
        theme = {"source": source}
    else:
        theme = identifier(theme)
    bar = {"position": "top", "height": 26, "margin": 4, "look": "omarchy", "style": "islands",
           "opacity": 1.0, "panelOpacity": 1.0, "iconSet": "auto", "iconFont": "",
           "dragReorder": True, "panelMode": "dark", "accent": "auto"}
    default_bar = defaults.get("bar", {})
    if "look" not in default_bar and ({"color", "opacity"} & default_bar.keys()
                                      or default_bar.get("style") in ("islands", "flat")):
        bar["look"] = "catppuccin"
    bar.update(default_bar)
    requested_bar = object_fields(data.get("bar", {}), bar.keys() | {"color", "background", "groups"}, "bar")
    legacy_style = requested_bar.get("style") in ("islands", "flat")
    legacy_background = {"color", "opacity"} & requested_bar.keys()
    if "look" not in requested_bar and (legacy_style or legacy_background):
        bar["look"] = "catppuccin"
    if (legacy_style or legacy_background) and "background" not in requested_bar:
        bar.pop("background", None)
        if "style" not in requested_bar:
            bar["style"] = "islands"
    if "layout" in data and "groups" not in requested_bar:
        bar.pop("groups", None)
    bar.update(requested_bar)
    if bar["position"] not in ("top", "bottom"):
        raise ConfigError(t("config.bar_position"))
    if bar["look"] not in ("omarchy", "catppuccin"):
        raise ConfigError(t("config.bar_look"))
    if bar["style"] not in ("plano", "gotas", "islands", "flat"):
        raise ConfigError(t("config.bar_style"))
    if "background" in bar:
        base_background = {"mode": "transparent", "color": "auto", **default_bar.get("background", {})}
        background = {**base_background, **object_fields(bar["background"], {"mode", "color"}, "bar.background")}
        if background["mode"] not in ("transparent", "glass", "solid"):
            raise ConfigError(t("config.bar_background_mode"))
        color = background["color"]
        if not isinstance(color, str) or (color not in ("auto", "black") and not RGB_PATTERN.fullmatch(color)):
            raise ConfigError(t("config.bar_background_color"))
        bar["background"] = background
    if "groups" in bar:
        bar["groups"] = bar_groups(bar["groups"])
    if not isinstance(bar["iconSet"], str) or bar["iconSet"] not in ICON_SETS:
        raise ConfigError(t("config.icon_set"))
    if not isinstance(bar["iconFont"], str) or not ICON_FONT_PATTERN.fullmatch(bar["iconFont"]):
        raise ConfigError(t("config.icon_font"))
    if type(bar["dragReorder"]) is not bool:
        raise ConfigError(t("config.drag_reorder"))
    for key, minimum, maximum in (("height", 24, 96), ("margin", 0, 48)):
        if type(bar[key]) is not int or not minimum <= bar[key] <= maximum:
            raise ConfigError(t("config.bar_range", key=key))
    for key in ("opacity", "panelOpacity"):
        if type(bar[key]) not in (int, float) or not 0 <= bar[key] <= 1:
            raise ConfigError(t("config.bar_fraction", key=key))
    if "color" in bar and (
        not isinstance(bar["color"], str) or not COLOR_PATTERN.fullmatch(bar["color"])
    ):
        raise ConfigError(t("config.bar_color"))
    with using_language(lang):
        if bar["panelMode"] not in PANEL_MODES:
            LOG.warning(t("config.panel_mode_fallback"))
            bar["panelMode"] = "dark"
        if not valid_accent(bar["accent"]):
            LOG.warning(t("config.accent_fallback"))
            bar["accent"] = "auto"

    requested = object_fields(data.get("layout", {}), set(SECTIONS), "layout")
    layout = {}
    placed = set()
    inherited_layout = {} if "layout" in data else defaults.get("layout", {})
    for section in SECTIONS:
        islands = requested.get(section, inherited_layout.get(section, []))
        if not isinstance(islands, list):
            raise ConfigError(t("config.layout_list", section=section))
        for island in islands:
            if not isinstance(island, list) or not island:
                raise ConfigError(t("config.layout_island", section=section))
            for value in island:
                module_id = identifier(value)
                if module_id in placed:
                    raise ConfigError(t("config.duplicate_position", module_id=module_id))
                placed.add(module_id)
        layout[section] = islands

    modules = {}
    overrides = data.get("modules", {})
    if not isinstance(overrides, dict):
        raise ConfigError(t("config.modules_object"))
    for module_id, entry in overrides.items():
        identifier(module_id)
        object_fields(entry, {"enabled", "settings", "section", "order"}, module_id)
        if "enabled" in entry and type(entry["enabled"]) is not bool:
            raise ConfigError(t("config.module_enabled", module_id=module_id))
        if "section" in entry and entry["section"] not in SECTIONS:
            raise ConfigError(t("config.module_section", module_id=module_id, sections=", ".join(SECTIONS)))
        if "order" in entry and (
            type(entry["order"]) is not int or not 0 <= entry["order"] <= MAX_ORDER
        ):
            raise ConfigError(t("config.module_order", module_id=module_id, MAX_ORDER=MAX_ORDER))
        # Settings are checked during resolution so a bad module stays isolated.
        modules[module_id] = dict(entry)
    return {"version": 1, "lang": lang, "theme": theme, "bar": bar, "layout": layout, "modules": modules}


def atomic_json(path, data):
    encoded = json.dumps(data, ensure_ascii=True, allow_nan=False, indent=2) + "\n"
    atomic_bytes(path, encoded.encode("utf-8"))


def atomic_bytes(path, data):
    # Preserve dotfile-manager links; atomically replace their final target.
    if path.is_symlink():
        try:
            path = path.resolve(strict=True)
        except (OSError, RuntimeError) as error:
            raise ConfigError(t("config.broken_symlink")) from error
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
