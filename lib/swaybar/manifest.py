"""Discovery and schema-1 validation for bundled and user modules."""

import re
import unicodedata

from .config import ConfigError, SECTIONS, identifier, load_json, object_fields


QML_NAME = re.compile(r"[A-Z][A-Za-z0-9_]{0,63}\.qml")
PACKAGE_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9+_.-]{0,127}")
SETTING_TYPES = {"bool": bool, "int": int, "string": str}
MANIFEST_FIELDS = {
    "schema", "id", "name", "widget", "panel", "packages", "network",
    "defaultEnabled", "defaultSection", "settings",
}


def plain_text(value, limit):
    clean = "".join(char for char in value if unicodedata.category(char) not in {
        "Cc", "Cf", "Cs", "Zl", "Zp",
    })
    return clean[:limit]


def _qml(directory, filename):
    if not isinstance(filename, str) or not QML_NAME.fullmatch(filename):
        raise ConfigError("nombre de archivo QML inválido")
    path = directory / filename
    if path.is_symlink() or not path.is_file():
        raise ConfigError("archivo QML ausente o enlace simbólico")
    return path.as_uri()


def setting_value(label, rule, value):
    value_type = SETTING_TYPES[rule["type"]]
    if type(value) is not value_type:
        raise ConfigError(f"{label}: tipo de ajuste incorrecto")
    if value_type is int:
        if ("min" in rule and value < rule["min"]) or ("max" in rule and value > rule["max"]):
            raise ConfigError(f"{label}: ajuste fuera de rango")
    elif value_type is str:
        if not value.isprintable() and value:
            raise ConfigError(f"{label}: ajuste con caracteres de control")
        if len(value) > 256:
            raise ConfigError(f"{label}: ajuste demasiado largo")
    return value


def validate_manifest(data, directory):
    object_fields(data, MANIFEST_FIELDS, "module.json")
    module_id = identifier(data.get("id"))
    if module_id != directory.name:
        raise ConfigError("el ID debe coincidir con el directorio")
    if type(data.get("schema")) is not int or data["schema"] != 1:
        raise ConfigError("schema debe ser 1")
    name = data.get("name")
    if not isinstance(name, str) or not plain_text(name, 80).strip():
        raise ConfigError("nombre de módulo inválido")
    network = data.get("network", False)
    enabled = data.get("defaultEnabled")
    if type(network) is not bool or type(enabled) is not bool:
        raise ConfigError("network y defaultEnabled deben ser booleanos")
    if network and enabled:
        raise ConfigError("network requiere defaultEnabled=false")
    section = data.get("defaultSection")
    if section not in SECTIONS:
        raise ConfigError("defaultSection inválida")

    packages = object_fields(data.get("packages", {}), {"required", "optional"}, "packages")
    for key in ("required", "optional"):
        values = packages.get(key, [])
        if not isinstance(values, list) or any(
            not isinstance(value, str) or not PACKAGE_NAME.fullmatch(value) for value in values
        ):
            raise ConfigError(f"packages.{key}: nombre de paquete inválido")

    settings = data.get("settings", {})
    if not isinstance(settings, dict):
        raise ConfigError("settings: se esperaba un objeto")
    for key, rule in settings.items():
        identifier(key)
        object_fields(rule, {"type", "default", "min", "max"}, key)
        kind = rule.get("type")
        if not isinstance(kind, str) or kind not in SETTING_TYPES or "default" not in rule:
            raise ConfigError(f"{key}: definición de ajuste inválida")
        for bound in ("min", "max"):
            if bound in rule and (kind != "int" or type(rule[bound]) is not int):
                raise ConfigError(f"{key}: límite inválido")
        setting_value(key, rule, rule["default"])

    return {
        "id": module_id, "name": plain_text(name, 80),
        "widget": _qml(directory.absolute(), data.get("widget")),
        "panel": _qml(directory.absolute(), data["panel"]) if "panel" in data else "",
        "packages": packages, "network": network, "defaultEnabled": enabled,
        "defaultSection": section, "settings": settings,
    }


def discover(*roots):
    modules = {}
    errors = {}
    for root in roots:
        if root.is_symlink():
            errors[str(root)] = "la raíz de módulos es un enlace simbólico"
            continue
        if not root.exists():
            continue
        try:
            directories = sorted(root.iterdir())
        except OSError as exc:
            errors[str(root)] = str(exc)
            continue
        for directory in directories:
            module_id = directory.name
            if not (directory.is_symlink() or directory.is_dir()) or module_id.startswith("."):
                continue
            if module_id in modules or module_id in errors:
                modules.pop(module_id, None)
                errors[module_id] = "módulo duplicado"
                continue
            manifest = directory / "module.json"
            try:
                identifier(module_id)
                if directory.is_symlink() or manifest.is_symlink() or not manifest.is_file():
                    raise ConfigError("manifiesto ausente o enlace simbólico")
                modules[module_id] = validate_manifest(load_json(manifest), directory)
            except (ConfigError, OSError) as exc:
                errors[module_id] = str(exc)
    return modules, errors
