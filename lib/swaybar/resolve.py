"""Build the runtime model and report why each module is active or omitted."""

from .config import ConfigError, SECTIONS
from .manifest import setting_value


def resolve(config, modules, errors, theme, installed=None):
    placed = {
        module_id for islands in config["layout"].values()
        for island in islands for module_id in island
    }
    unknown = (placed | config["modules"].keys()) - modules.keys() - errors.keys()
    if unknown:
        raise ConfigError("módulo desconocido: " + ", ".join(sorted(unknown)))

    layout = {section: [] for section in SECTIONS}
    active = {}
    report = {module_id: {"id": module_id, "status": "error", "reason": reason}
              for module_id, reason in errors.items()}
    for module_id, module in modules.items():
        overrides = config["modules"].get(module_id, {})
        enabled = overrides.get("enabled", module["defaultEnabled"])
        requested = overrides.get("settings", {})
        rules = module["settings"]
        try:
            if not isinstance(requested, dict):
                raise ConfigError(f"{module_id}.settings debe ser un objeto")
            if requested.keys() - rules.keys():
                raise ConfigError(f"{module_id}: ajuste desconocido")
            settings = {
                key: setting_value(f"{module_id}.{key}", rule, requested.get(key, rule["default"]))
                for key, rule in rules.items()
            }
        except ConfigError as error:
            report[module_id] = {"id": module_id, "status": "error", "reason": str(error)}
            continue
        packages = module["packages"]
        missing = [package for package in packages.get("required", [])
                   if enabled and installed is not None and not installed(package)]
        optional = [package for package in packages.get("optional", [])
                    if enabled and installed is not None and not installed(package)]
        entry = {
            "id": module_id, "name": module["name"], "network": module["network"],
            "status": "disabled", "reason": "desactivado",
            "missing": missing, "optional": optional,
        }
        report[module_id] = entry
        if not enabled:
            continue
        if missing:
            entry.update(status="missing", reason="faltan paquetes requeridos")
            continue
        entry.update(status="active", reason="activo")
        active[module_id] = {
            "id": module_id, "name": module["name"], "widget": module["widget"],
            "panel": module["panel"], "settings": settings,
        }

    for section, islands in config["layout"].items():
        for island in islands:
            visible = [module_id for module_id in island if module_id in active]
            if visible:
                layout[section].append(visible)
    for module_id in active:
        if module_id not in placed:
            layout[modules[module_id]["defaultSection"]].append([module_id])

    return {
        "version": 1, "theme": theme, "bar": config["bar"],
        "layout": layout, "modules": active,
    }, [report[module_id] for module_id in sorted(report)]
