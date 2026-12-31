"""Validation and private, atomic storage for swayshell JSON files."""

import fcntl
import json
import logging
import math
import os
import re
import shutil
import stat
import sys
import tempfile
from copy import deepcopy
from functools import cache
from pathlib import Path

from .i18n import (
    DEFAULT_LANGUAGE,
    LANGUAGES,
    language_or_system,
    normalize_language,
    system_language,
    t,
    using_language,
)

SECTIONS = ("left", "center-left", "center", "center-right", "right")
RETIRED_MODULES = {"about", "settings"}
ID_PATTERN = re.compile(r"[a-z][a-z0-9-]{0,63}")
COLOR_PATTERN = re.compile(r"#[0-9a-fA-F]{6}(?:[0-9a-fA-F]{2})?")
RGB_PATTERN = re.compile(r"#[0-9a-fA-F]{6}")
DEFAULT_THEME = "retro-terminal"
FALLBACK_THEME = "cielo"
LEGACY_THEME = "catppuccin-mocha"
THEME_NAME_PATTERN = re.compile(r"[a-z0-9-]{1,40}")
THEME_MAX_BYTES = 65536
THEME_SOURCES = ("swayshell", "builtin")
THEME_BAR_STYLES = ("plano", "gotas")
THEME_SWITCH_SHAPES = ("square", "pill")
THEME_ROW_STYLES = ("flat", "card")
ACCENT_NAME_PATTERN = re.compile(r"[a-z][a-z0-9-]{0,31}")
BUNDLED_THEMES_DIR = Path(__file__).resolve().parents[2] / "themes"
PALETTE_COLOR_KEYS = ("base", "surface", "text", "muted", "accent", "warning", "critical")
APPEARANCE_KEYS = ("panelMode", "accent", "folderColor", "theme", "theme.source", "style", "background.mode",
                   "background.color", "background.transparency", "panels.background.mode",
                   "panels.background.transparency", "panels.startMenuPosition", "panels.animation", "groups", "iconFont", "font",
                   "textScale", "position", "taskbarGrouping", "dock.enabled", "dock.position", "dock.autohide")
BAR_POSITIONS = ("top", "right", "bottom", "left")
PANEL_MODES = ("dark", "light")
BACKGROUND_MODES = ("solid", "glass", "transparent")
BACKGROUND_CHOICES = ("auto", *BACKGROUND_MODES)
ICON_SETS = ("auto", "unicode", "nerd")
ICON_FONT_PATTERN = re.compile(r"[A-Za-z0-9 -]{0,64}")
# A theme names one of the bundled pictures, never a path.
THEME_WALLPAPER_PATTERN = re.compile(r"[a-z0-9][a-z0-9-]{0,63}\.(?:png|jpe?g)")
MAX_ORDER = 2147483647
SCREEN_OFF_CHOICES = (0, 1, 5, 10, 15, 30)
DEFAULT_SCREEN_OFF = 10
# Interface text size in percent of the base size; 100 is the default.
TEXT_SCALE_CHOICES = (100, 115, 130, 150)
LOCK_BACKENDS = ("swaylock", "quickshell")
DEFAULT_LOCK_BACKEND = "swaylock"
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
        raise ConfigError(t("config.invalid_id", value=repr(value)[:80]))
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


def configured_language(config_dir=None, *, fallback=None):
    """The `lang` of config.json; without a readable es or en, `fallback`, else the installer's system language."""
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
    return language if language in LANGUAGES else normalize_language(fallback or system_language())


def default_settings(bundled):
    """The bundled defaults, validated; their language is the system's (config.default.json's `lang` is no choice)."""
    return {**validate_config(bundled), "lang": system_language()}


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


def palette_overrides(source, config_dir):
    if source == "builtin":
        return {}
    try:
        colors = json.loads(palette_text(config_dir / "palette.json") or palette_text(config_dir / "theme.json"))
    except (ValueError, RecursionError):
        return {}
    if not isinstance(colors, dict):
        return {}
    return {key: colors[key] for key in PALETTE_COLOR_KEYS
            if isinstance(colors.get(key), str) and RGB_PATTERN.fullmatch(colors[key])}


def object_fields(data, allowed, label):
    if not isinstance(data, dict):
        raise ConfigError(t("config.expected_object", label=label))
    if data.keys() - allowed:
        raise ConfigError(t("config.unknown_field", label=label))
    return data


def valid_theme_name(value):
    return isinstance(value, str) and THEME_NAME_PATTERN.fullmatch(value) is not None


def canonical_theme_name(name):
    return DEFAULT_THEME if name == LEGACY_THEME else name


def theme_dirs(config_dir=None, *, bundled_dir=None):
    """Return (user_dir, bundled_dir) in lookup priority order."""
    if config_dir is None:
        config_dir = xdg_dir("XDG_CONFIG_HOME", ".config")
    return Path(config_dir) / "themes", BUNDLED_THEMES_DIR if bundled_dir is None else Path(bundled_dir)


def _valid_theme_color(key, value):
    pattern = COLOR_PATTERN if key == "base" else RGB_PATTERN
    return isinstance(value, str) and pattern.fullmatch(value) is not None


def _read_theme_json(path):
    """Read a regular UTF-8 JSON file strictly smaller than 64 KiB without following a final symlink."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError as exc:
        raise ConfigError(t("config.theme_unreadable", name=path.name)) from exc
    try:
        with os.fdopen(fd, "rb") as source:
            if not stat.S_ISREG(os.fstat(source.fileno()).st_mode):
                raise ConfigError(t("config.theme_regular", name=path.name))
            raw = source.read(THEME_MAX_BYTES)
    except ConfigError:
        raise
    except OSError as exc:
        raise ConfigError(t("config.theme_unreadable", name=path.name)) from exc
    if len(raw) >= THEME_MAX_BYTES:
        raise ConfigError(t("config.theme_too_large", name=path.name))
    try:
        return json.loads(raw.decode("utf-8"), object_pairs_hook=_pairs,
                          parse_constant=_number, parse_float=_number)
    except (ValueError, RecursionError) as exc:
        if isinstance(exc, json.JSONDecodeError):
            reason = t("config.invalid_json", line=exc.lineno, column=exc.colno)
        else:
            reason = str(exc) if isinstance(exc, ConfigError) else t("config.invalid_encoding")
        raise ConfigError(f"{path.name}: {reason}") from exc


def _validate_theme_shape(raw):
    if not isinstance(raw, dict):
        raise ConfigError(t("config.theme_invalid_field", field="shape"))
    shape = {}
    if "switch" in raw:
        if not isinstance(raw["switch"], str) or raw["switch"] not in THEME_SWITCH_SHAPES:
            raise ConfigError(t("config.theme_invalid_field", field="shape.switch"))
        shape["switch"] = raw["switch"]
    for key, maximum in (("controlRadius", 24), ("panelRadius", 32), ("borderWidth", 3)):
        if key in raw:
            value = raw[key]
            if type(value) is not int or not 0 <= value <= maximum:
                raise ConfigError(t("config.theme_invalid_field", field=f"shape.{key}"))
            shape[key] = value
    if "rowStyle" in raw:
        if not isinstance(raw["rowStyle"], str) or raw["rowStyle"] not in THEME_ROW_STYLES:
            raise ConfigError(t("config.theme_invalid_field", field="shape.rowStyle"))
        shape["rowStyle"] = raw["rowStyle"]
    return shape


def validate_theme(data):
    """Validate a theme JSON object with strict ranges and enums; ignore unknown keys."""
    if not isinstance(data, dict):
        raise ConfigError(t("config.expected_object", label="theme"))
    result = {}
    for key in PALETTE_COLOR_KEYS:
        if key not in data or not _valid_theme_color(key, data[key]):
            raise ConfigError(t("config.theme_invalid_field", field=key))
        result[key] = data[key]
    if "light" in data:
        light_raw = data["light"]
        if not isinstance(light_raw, dict):
            raise ConfigError(t("config.theme_invalid_field", field="light"))
        light = {}
        for key in PALETTE_COLOR_KEYS:
            if key in light_raw:
                if not _valid_theme_color(key, light_raw[key]):
                    raise ConfigError(t("config.theme_invalid_field", field=f"light.{key}"))
                light[key] = light_raw[key]
        result["light"] = light
    if "namedAccents" in data:
        accents_raw = data["namedAccents"]
        if not isinstance(accents_raw, dict) or len(accents_raw) > 32:
            raise ConfigError(t("config.theme_invalid_field", field="namedAccents"))
        accents = {}
        for name, pair in accents_raw.items():
            if (not isinstance(name, str) or name == "auto" or not ACCENT_NAME_PATTERN.fullmatch(name)
                    or not isinstance(pair, list) or len(pair) != 2
                    or not all(isinstance(color, str) and RGB_PATTERN.fullmatch(color) for color in pair)):
                raise ConfigError(t("config.theme_invalid_field", field=f"namedAccents.{name}"))
            accents[name] = list(pair)
        result["namedAccents"] = accents
    if "shape" in data:
        result["shape"] = _validate_theme_shape(data["shape"])
    for key in ("font", "iconFont"):
        if key in data:
            value = data[key]
            if not isinstance(value, str) or not ICON_FONT_PATTERN.fullmatch(value):
                raise ConfigError(t("config.theme_invalid_field", field=key))
            result[key] = value
    for key, minimum, maximum in (("radius", 0, 48), ("spacing", 2, 24), ("barHeight", 24, 96)):
        if key in data:
            value = data[key]
            if type(value) is not int or not minimum <= value <= maximum:
                raise ConfigError(t("config.theme_invalid_field", field=key))
            result[key] = value
    for key, choices in (("barStyle", THEME_BAR_STYLES), ("barBackgroundMode", BACKGROUND_MODES),
                         ("panelMode", PANEL_MODES)):
        if key in data:
            if data[key] not in choices:
                raise ConfigError(t("config.theme_invalid_field", field=key))
            result[key] = data[key]
    if "panelOpacity" in data:
        value = data["panelOpacity"]
        if type(value) not in (int, float) or not math.isfinite(value) or not 0 <= value <= 1:
            raise ConfigError(t("config.theme_invalid_field", field="panelOpacity"))
        result["panelOpacity"] = value
    if "wallpaper" in data:
        value = data["wallpaper"]
        if not isinstance(value, str) or not THEME_WALLPAPER_PATTERN.fullmatch(value):
            raise ConfigError(t("config.theme_invalid_field", field="wallpaper"))
        result["wallpaper"] = value
    return result


def find_theme_path(name, config_dir=None, *, bundled_dir=None):
    """Find a theme file by validated name; user themes override bundled ones."""
    if not valid_theme_name(name):
        return None
    user_dir, pkg_dir = theme_dirs(config_dir, bundled_dir=bundled_dir)
    for directory in (user_dir, pkg_dir):
        candidate = directory / f"{canonical_theme_name(name)}.json"
        if os.path.lexists(candidate):
            return candidate
    return None


def load_theme_strict(name, config_dir=None, *, bundled_dir=None):
    """Load and validate a theme by name without falling back."""
    if not valid_theme_name(name):
        raise ConfigError(t("config.theme_invalid_name", name=name))
    path = find_theme_path(name, config_dir, bundled_dir=bundled_dir)
    if path is None:
        raise ConfigError(t("cli.unknown_theme"))
    return validate_theme(_read_theme_json(path))


def load_theme(name, config_dir=None, *, bundled_dir=None, lang=None):
    """Load and validate a theme by name, using Cielo when the request fails."""
    target = canonical_theme_name(name) if isinstance(name, str) else ""
    try:
        return load_theme_strict(target, config_dir, bundled_dir=bundled_dir), target
    except ConfigError as error:
        with using_language(lang or DEFAULT_LANGUAGE):
            LOG.warning(t("config.theme_fallback", name=target, error=error))
        if target != FALLBACK_THEME:
            try:
                return load_theme_strict(FALLBACK_THEME, config_dir, bundled_dir=bundled_dir), FALLBACK_THEME
            except ConfigError as fallback_error:
                with using_language(lang or DEFAULT_LANGUAGE):
                    LOG.warning(t("config.theme_fallback", name=FALLBACK_THEME, error=fallback_error))
        _, pkg_dir = theme_dirs(config_dir, bundled_dir=bundled_dir)
        return validate_theme(_read_theme_json(pkg_dir / f"{FALLBACK_THEME}.json")), FALLBACK_THEME


def discover_themes(config_dir=None, *, bundled_dir=None):
    """Return sorted names of valid themes in bundled and user directories."""
    user_dir, pkg_dir = theme_dirs(config_dir, bundled_dir=bundled_dir)
    candidates = {}
    for directory in (pkg_dir, user_dir):
        if not directory.is_dir():
            continue
        for entry in sorted(directory.iterdir()):
            if entry.suffix != ".json":
                continue
            name = entry.stem
            if valid_theme_name(name) and name != LEGACY_THEME:
                candidates[name] = entry
    valid = []
    for name in sorted(candidates):
        try:
            validate_theme(_read_theme_json(candidates[name]))
        except ConfigError:
            continue
        valid.append(name)
    return valid


@cache
def bundled_accents():
    path = BUNDLED_THEMES_DIR / f"{DEFAULT_THEME}.json"
    return load_json(path)["namedAccents"]


def valid_accent(value, named_accents=None):
    accents = bundled_accents() if named_accents is None else named_accents
    return isinstance(value, str) and (
        value == "auto" or RGB_PATTERN.fullmatch(value) is not None or value in accents
    )


def bar_groups(value):
    if not isinstance(value, list) or any(not isinstance(group, list) or not group for group in value):
        raise ConfigError(t("config.bar_groups"))
    ids = [identifier(module_id) for group in value for module_id in group]
    if len(ids) != len(set(ids)):
        raise ConfigError(t("config.bar_groups"))
    return value


def bar_overflow(value):
    """Modules kept behind the tray chevron instead of on the bar; the chevron itself cannot be one."""
    if not isinstance(value, list) or len(value) > 64:
        raise ConfigError(t("config.bar_overflow"))
    ids = [identifier(module_id) for module_id in value]
    if len(ids) != len(set(ids)) or "tray" in ids:
        raise ConfigError(t("config.bar_overflow"))
    return ids


def validate_layout(value, defaults=None):
    requested = object_fields(value, set(SECTIONS), "layout")
    layout = {}
    placed = set()
    for section in SECTIONS:
        islands = requested.get(section, (defaults or {}).get(section, []))
        if not isinstance(islands, list):
            raise ConfigError(t("config.layout_list", section=section))
        for island in islands:
            if not isinstance(island, list) or not island:
                raise ConfigError(t("config.layout_island", section=section))
            for member in island:
                module_id = identifier(member)
                if module_id in placed:
                    raise ConfigError(t("config.duplicate_position", module_id=module_id))
                placed.add(module_id)
        layout[section] = islands
    return layout


def screen_off_minutes(value):
    """Return the validated screen-off delay in minutes; 0 disables it."""
    if isinstance(value, str):
        if value in ("never", "nunca"):
            return 0
        if not value.isdecimal():
            raise ConfigError(t("config.screen_off"))
        try:
            value = int(value)
        except ValueError as error:
            raise ConfigError(t("config.screen_off")) from error
    if type(value) is not int or value not in SCREEN_OFF_CHOICES:
        raise ConfigError(t("config.screen_off"))
    return value


def configured_screen_off(config_dir=None):
    """Return the configured screen-off delay in minutes without touching the system."""
    directory = config_dir if config_dir is not None else xdg_dir("XDG_CONFIG_HOME", ".config")
    try:
        raw = load_json(directory / "config.json")
        idle = raw.get("idle") if isinstance(raw, dict) else None
        return screen_off_minutes(
            idle.get("screenOff", DEFAULT_SCREEN_OFF) if isinstance(idle, dict) else DEFAULT_SCREEN_OFF)
    except (ConfigError, OSError, ValueError, TypeError, RecursionError):
        return DEFAULT_SCREEN_OFF


def lock_backend(value):
    """Accept only known backend names, never commands or executable paths."""
    if not isinstance(value, str) or value not in LOCK_BACKENDS:
        raise ConfigError(t("config.lock_backend"))
    return value


def configured_lock_backend(config_dir=None):
    """Read the lock preference; damaged or absent settings use swaylock."""
    directory = config_dir if config_dir is not None else xdg_dir("XDG_CONFIG_HOME", ".config")
    try:
        raw = load_json(directory / "config.json")
        lock = raw.get("lock") if isinstance(raw, dict) else None
        return lock_backend(
            lock.get("backend", DEFAULT_LOCK_BACKEND) if isinstance(lock, dict) else DEFAULT_LOCK_BACKEND)
    except (ConfigError, OSError, ValueError, TypeError, RecursionError):
        return DEFAULT_LOCK_BACKEND


def change_screen_off(raw, value):
    """Return a copy of raw with the validated screen-off delay stored."""
    changed = deepcopy(raw)
    changed.setdefault("version", 1)
    existing = changed.get("idle")
    if existing is not None and not isinstance(existing, dict):
        raise ConfigError(t("config.expected_object", label="idle"))
    changed["idle"] = {**(existing or {}), "screenOff": screen_off_minutes(value)}
    return changed


def change_first_steps(raw, value):
    """Return a copy of raw with the First steps page dismissed or shown again."""
    if value not in ("dismissed", "shown"):
        raise ConfigError(t("config.first_steps_dismissed"))
    changed = deepcopy(raw)
    changed.setdefault("version", 1)
    changed["firstSteps"] = {"dismissed": value == "dismissed"}
    return changed


def first_steps_dismissed(directory):
    """Whether the user asked not to see First steps at session start."""
    try:
        return load_json(directory / "config.json")["firstSteps"]["dismissed"] is True
    except (ConfigError, OSError, ValueError, TypeError, KeyError, RecursionError):
        return False


def background_transparency(value, key):
    if value == "auto" or (type(value) is int and 0 <= value <= 100):
        return value
    raise ConfigError(t("config.background_transparency", key=key))


APPEARANCE_CHOICES = {
    "panelMode": ("auto", *PANEL_MODES),
    "panels.startMenuPosition": ("button", "center"),
    "position": BAR_POSITIONS,
    "dock.position": BAR_POSITIONS,
    "dock.enabled": ("true", "false"),
    "dock.autohide": ("true", "false"),
    "panels.animation": ("true", "false"),
    "textScale": tuple(str(choice) for choice in TEXT_SCALE_CHOICES),
    "taskbarGrouping": ("combined", "independent"),
    "style": ("auto", *THEME_BAR_STYLES),
    "theme.source": THEME_SOURCES,
    "background.mode": BACKGROUND_CHOICES,
    "panels.background.mode": BACKGROUND_CHOICES,
}


def invalid_appearance(key, value, named_accents=None):
    """The description of what `key` accepts when `value` is not valid for it; None when it is."""
    if key in APPEARANCE_CHOICES:
        if value not in APPEARANCE_CHOICES[key]:
            return t("cli.expected_choices", choices=", ".join(APPEARANCE_CHOICES[key]))
    elif key == "accent":
        if not valid_accent(value, named_accents):
            return t("cli.expected_accent")
    elif key == "folderColor":
        if not isinstance(value, str) or (value != "auto" and not RGB_PATTERN.fullmatch(value)):
            return t("cli.expected_folder_color")
    elif key == "theme":
        if not valid_theme_name(value):
            return t("cli.expected_theme_name")
    elif key == "background.color":
        if not isinstance(value, str) or (value not in ("auto", "black") and not RGB_PATTERN.fullmatch(value)):
            return t("cli.expected_color")
    elif key in ("font", "iconFont") and (not isinstance(value, str) or not ICON_FONT_PATTERN.fullmatch(value)):
        return t("cli.expected_font")
    return None


def _object_section(parent, key, label):
    """The object under key, created when absent; a present value that is not an object, null
    included, is rejected as validate_config does."""
    section = parent.setdefault(key, {})
    if not isinstance(section, dict):
        raise ConfigError(t("config.expected_object", label=label))
    return section


def _theme_section(raw):
    """The `theme` of raw as an object to extend; absent gives an empty one.

    A text is the legacy form validate_config still accepts (`"theme": "eleven"`, the theme's
    name): it is migrated to an object that keeps it as the name. Any other value (a number, a
    list, a boolean or null) is rejected, as in the other sections.
    """
    existing = raw.get("theme", {})
    if isinstance(existing, str):
        return {"name": existing}
    if not isinstance(existing, dict):
        raise ConfigError(t("config.expected_object", label="theme"))
    return existing


def change_appearance(raw, fields, *, named_accents=None):
    changed = deepcopy(raw)
    bar = _object_section(changed, "bar", "bar")
    seen = set()
    for key, value in fields:
        if key not in APPEARANCE_KEYS:
            raise ConfigError(t("cli.unknown_appearance", key=key))
        if key in seen:
            raise ConfigError(t("cli.duplicate_appearance", key=key))
        expected = invalid_appearance(key, value, named_accents)
        if expected is not None:
            raise ConfigError(t("cli.invalid_appearance", key=key, expected=expected))
        seen.add(key)
        if key.endswith(".transparency"):
            if isinstance(value, str) and re.fullmatch(r"[0-9]{1,3}", value):
                value = int(value)
            value = background_transparency(value, key)
        if key == "theme.source":
            changed["theme"] = {**_theme_section(changed), "source": value}
        elif key == "theme":
            changed["theme"] = {**_theme_section(changed), "name": canonical_theme_name(value)}
        elif key.startswith("panels.background."):
            panels = _object_section(changed, "panels", "panels")
            _object_section(panels, "background", "panels.background")[key.rsplit(".", 1)[1]] = value
        elif key == "panels.startMenuPosition":
            _object_section(changed, "panels", "panels")["startMenuPosition"] = value
        elif key == "panels.animation":
            _object_section(changed, "panels", "panels")["animation"] = value == "true"
        elif key.startswith("dock."):
            # Compare with the literal: bool("false") is True.
            _object_section(changed, "dock", "dock")[key.split(".")[1]] = (
                value if key == "dock.position" else value == "true")
        elif key == "font":
            changed[key] = value
        elif key == "textScale":
            changed[key] = int(value)
        elif key.startswith("background."):
            bar["background"] = {**_object_section(bar, "background", "bar.background"), key.split(".")[1]: value}
        elif key == "groups":
            bar[key] = [
                [item.strip() for item in group.split(",")] for group in value.split("|")
            ] if value.strip() else []
        else:
            bar[key] = value
    if not bar and "bar" not in raw:
        changed.pop("bar", None)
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
                kept = [item for item in group if not isinstance(item, str) or item not in targets]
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
    if isinstance(data.get("bar"), dict):
        cleaned["bar"] = {key: clean_groups(value) if key in (*SECTIONS, "groups") else value
                          for key, value in data["bar"].items()}
        overflow = data["bar"].get("overflow")
        if isinstance(overflow, list):
            cleaned["bar"]["overflow"] = [item for item in overflow
                                          if not isinstance(item, str) or item not in targets]
    return data if cleaned == data else cleaned


def referenced_module_ids(data):
    """The module ids that remove_module_references can drop from `data`."""
    if not isinstance(data, dict):
        return set()
    modules, layout, bar = (data.get(key) for key in ("modules", "layout", "bar"))
    found = set(modules) if isinstance(modules, dict) else set()
    sections = list(layout.values()) if isinstance(layout, dict) else []
    groups = []
    if isinstance(bar, dict):
        sections += [bar.get(key) for key in (*SECTIONS, "groups")]
        groups.append(bar.get("overflow"))
    for section in sections:
        if isinstance(section, list):
            groups += section
    for group in groups:
        if isinstance(group, list):
            found.update(item for item in group if isinstance(item, str))
    return found


def retire_bar_modules(data):
    """Remove retired module overrides and placements while preserving unrelated settings."""
    return remove_module_references(data, RETIRED_MODULES)


def validate_config(data, defaults=None, *, named_accents=None):
    data = retire_bar_modules(data)
    data = object_fields(data, {"version", "lang", "theme", "bar", "panels", "font", "textScale", "layout", "modules", "idle", "lock", "updateChannel", "dock", "firstSteps"},
                         "config")
    if type(data.get("version", 1)) is not int or data.get("version", 1) != 1:
        raise ConfigError(t("config.version"))
    # Kept out of the runtime: saving it must not reload or close any panel.
    first_steps = object_fields(data.get("firstSteps", {}), {"dismissed"}, "firstSteps")
    if "dismissed" in first_steps and type(first_steps["dismissed"]) is not bool:
        raise ConfigError(t("config.first_steps_dismissed"))
    defaults = defaults or {}
    update_channel = data.get("updateChannel", defaults.get("updateChannel", "stable"))
    if update_channel not in ("stable", "main"):
        raise ConfigError(t("startmenu.shell_update_channel_invalid"))
    lang = language_or_system(data.get("lang", defaults.get("lang")))
    default_theme = defaults.get("theme", {"source": "swayshell", "name": DEFAULT_THEME})
    if isinstance(default_theme, dict):
        default_source = default_theme.get("source", "swayshell")
        default_name = default_theme.get("name", DEFAULT_THEME)
    else:
        default_source = "swayshell"
        default_name = DEFAULT_THEME
    theme = data.get("theme", default_theme)
    if theme in (DEFAULT_THEME, LEGACY_THEME):
        theme = {"source": "swayshell", "name": DEFAULT_THEME}
    if isinstance(theme, dict):
        theme = object_fields(theme, {"source", "name"}, "theme")
        source = theme.get("source", default_source)
        if not isinstance(source, str):
            raise ConfigError(t("config.theme_source"))
        if source not in THEME_SOURCES:
            source = "swayshell"
        name = canonical_theme_name(theme.get("name", default_name))
        if not isinstance(name, str):
            raise ConfigError(t("config.theme_name"))
        if not valid_theme_name(name):
            with using_language(lang):
                LOG.warning(t("config.theme_name_fallback", name=name))
            name = FALLBACK_THEME
        theme = {"source": source, "name": name}
    else:
        theme = identifier(theme)
    bar = {"position": "top", "height": 26, "margin": 4, "look": "swayshell", "style": "islands",
           "opacity": 1.0, "panelOpacity": 1.0, "iconSet": "auto", "iconFont": "",
           "dragReorder": True, "panelMode": "dark", "accent": "auto", "folderColor": "auto",
           "taskbarGrouping": "combined",
           "overflow": []}
    default_bar = defaults.get("bar", {})
    if "look" not in default_bar and ({"color", "opacity"} & default_bar.keys()
                                      or default_bar.get("style") in ("islands", "flat")):
        bar["look"] = "catppuccin"
    bar.update(default_bar)
    requested_bar = object_fields(data.get("bar", {}), bar.keys()
                                  | {"color", "background", "groups", "thumbnails", *SECTIONS}, "bar")
    section_layout = {key: requested_bar[key] for key in SECTIONS if key in requested_bar}
    if section_layout and "layout" in data:
        raise ConfigError(t("config.layout_sources"))
    requested_bar = {key: value for key, value in requested_bar.items() if key not in SECTIONS}
    legacy_style = requested_bar.get("style") in ("islands", "flat")
    legacy_background = {"color", "opacity"} & requested_bar.keys()
    if "look" not in requested_bar and (legacy_style or legacy_background):
        bar["look"] = "catppuccin"
    if (legacy_style or legacy_background) and "background" not in requested_bar:
        bar.pop("background", None)
        if "style" not in requested_bar:
            bar["style"] = "islands"
    if ("layout" in data or section_layout) and "groups" not in requested_bar:
        bar.pop("groups", None)
    bar.update(requested_bar)
    if bar["position"] not in BAR_POSITIONS:
        raise ConfigError(t("config.bar_position"))
    bar["overflow"] = bar_overflow(bar["overflow"])
    if not isinstance(bar["look"], str):
        raise ConfigError(t("config.bar_look"))
    if bar["look"] not in ("swayshell", "catppuccin"):
        bar["look"] = "swayshell"
    if bar["style"] == "auto":
        default_style = default_bar.get("style")
        bar["style"] = default_style if default_style in THEME_BAR_STYLES else "plano"
    if bar["style"] not in ("plano", "gotas", "islands", "flat"):
        raise ConfigError(t("config.bar_style"))
    if "background" in bar:
        base_background = {"mode": "transparent", "color": "auto", **default_bar.get("background", {})}
        background = {**base_background, **object_fields(
            bar["background"], {"mode", "color", "transparency"}, "bar.background")}
        if background["mode"] not in BACKGROUND_CHOICES:
            raise ConfigError(t("config.bar_background_mode"))
        color = background["color"]
        if not isinstance(color, str) or (color not in ("auto", "black") and not RGB_PATTERN.fullmatch(color)):
            raise ConfigError(t("config.bar_background_color"))
        if "transparency" in background:
            background_transparency(background["transparency"], "bar.background.transparency")
        bar["background"] = background
    panels = object_fields(data.get("panels", {}), {"background", "startMenuPosition", "animation"}, "panels")
    start_menu_position = panels.get("startMenuPosition", defaults.get("panels", {}).get("startMenuPosition", "button"))
    if start_menu_position not in ("button", "center"):
        raise ConfigError(t("config.start_menu_position"))
    panel_animation = panels.get("animation", defaults.get("panels", {}).get("animation", True))
    if type(panel_animation) is not bool:
        raise ConfigError(t("config.panels_animation"))
    panel_background = {"mode": "auto", **defaults.get("panels", {}).get("background", {}),
                        **object_fields(panels.get("background", {}), {"mode", "transparency"}, "panels.background")}
    if panel_background["mode"] not in BACKGROUND_CHOICES:
        raise ConfigError(t("config.panels_background_mode"))
    if "transparency" in panel_background:
        background_transparency(panel_background["transparency"], "panels.background.transparency")
    default_dock = defaults.get("dock")
    dock = {"enabled": False, "position": "bottom", "autohide": False,
            **(default_dock if isinstance(default_dock, dict) else {}),
            **object_fields(data.get("dock", {}), {"enabled", "position", "autohide"}, "dock")}
    if type(dock["enabled"]) is not bool:
        raise ConfigError(t("config.dock_enabled"))
    if dock["position"] not in BAR_POSITIONS:
        raise ConfigError(t("config.dock_position"))
    if type(dock["autohide"]) is not bool:
        raise ConfigError(t("config.dock_autohide"))
    lock = object_fields(data.get("lock", {}), {"backend"}, "lock")
    default_lock = defaults.get("lock")
    backend = lock_backend(lock.get(
        "backend",
        (default_lock if isinstance(default_lock, dict) else {}).get("backend", DEFAULT_LOCK_BACKEND),
    ))
    idle = object_fields(data.get("idle", {}), {"screenOff"}, "idle")
    default_idle = defaults.get("idle")
    screen_off = screen_off_minutes(idle.get(
        "screenOff",
        (default_idle if isinstance(default_idle, dict) else {}).get("screenOff", DEFAULT_SCREEN_OFF),
    ))
    font = data.get("font", defaults.get("font", ""))
    if not isinstance(font, str) or not ICON_FONT_PATTERN.fullmatch(font):
        raise ConfigError(t("config.font"))
    # Absent from the result while neither config.json nor the defaults declare it (so a validated
    # configuration validates again): the text scaling factor of GTK in the user's session is then
    # left alone and the text of swayshell stays at 100 %.
    declared_text_scale = "textScale" in data
    text_scale = data["textScale"] if declared_text_scale else defaults.get("textScale")
    if (declared_text_scale or text_scale is not None) \
            and (type(text_scale) is not int or text_scale not in TEXT_SCALE_CHOICES):
        raise ConfigError(t("config.text_scale"))
    if "groups" in bar:
        bar["groups"] = bar_groups(bar["groups"])
        if section_layout:
            bar.pop("groups")
    if not isinstance(bar["iconSet"], str) or bar["iconSet"] not in ICON_SETS:
        raise ConfigError(t("config.icon_set"))
    if not isinstance(bar["iconFont"], str) or not ICON_FONT_PATTERN.fullmatch(bar["iconFont"]):
        raise ConfigError(t("config.icon_font"))
    if bar["taskbarGrouping"] not in ("combined", "independent"):
        raise ConfigError(t("config.taskbar_grouping"))
    if type(bar["dragReorder"]) is not bool:
        raise ConfigError(t("config.drag_reorder"))
    # Optional: absent means on.
    if "thumbnails" in bar and type(bar["thumbnails"]) is not bool:
        raise ConfigError(t("config.thumbnails"))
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
        if bar["panelMode"] not in ("auto", *PANEL_MODES):
            LOG.warning(t("config.panel_mode_fallback"))
            bar["panelMode"] = "dark"
        if not valid_accent(bar["accent"], named_accents):
            LOG.warning(t("config.accent_fallback"))
            bar["accent"] = "auto"
        if invalid_appearance("folderColor", bar["folderColor"]) is not None:
            LOG.warning(t("config.folder_color_fallback"))
            bar["folderColor"] = "auto"

    inherited_layout = {} if "layout" in data or section_layout else defaults.get("layout", {})
    layout = validate_layout(data.get("layout", section_layout), inherited_layout)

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
    return {"version": 1, "lang": lang, "theme": theme, "bar": bar, "updateChannel": update_channel,
            "panels": {"background": panel_background, "startMenuPosition": start_menu_position,
                       "animation": panel_animation}, "font": font,
            **({} if text_scale is None else {"textScale": text_scale}),
            "layout": layout, "modules": modules, "idle": {"screenOff": screen_off}, "lock": {"backend": backend},
            "dock": dock}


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
