"""Build the runtime model and report why each module is active or omitted."""

from .config import MAX_ORDER, SECTIONS, ConfigError
from .i18n import language_or_system, t, using_language
from .manifest import setting_value

# Optional packages that do the same job: having either one is enough to drop the notice.
INTERCHANGEABLE_PACKAGES = {"wlsunset": ("gammastep",), "gammastep": ("wlsunset",)}


def resolve(config, modules, errors, theme, installed=None):
    lang = language_or_system(config.get("lang"))
    with using_language(lang):
        return _resolve(config, modules, errors, theme, installed, lang)


def _resolve(config, modules, errors, theme, installed, lang):
    requested_layout, positions = module_layout(config, modules, errors)
    # Slot in the section as `move --index` counts it (disabled modules keep theirs).
    slots = {key: number for islands in requested_layout.values()
             for number, key in enumerate(member for island in islands for member in island)}
    layout = {section: [] for section in SECTIONS}
    active = {}
    report = {module_id: {"id": module_id, "status": "error", "reason": reason}
              for module_id, reason in errors.items()}
    for module_id in errors.keys() & positions.keys():
        report[module_id].update(positions[module_id], index=slots[module_id])
    for module_id, module in modules.items():
        overrides = config["modules"].get(module_id, {})
        authorized = not module.get("external") or module.get("trusted") is True
        enabled = authorized and overrides.get("enabled", module["defaultEnabled"])
        name = t(module["nameKey"], default=module["name"]) if "nameKey" in module else module["name"]
        requested = overrides.get("settings", {})
        rules = module["settings"]
        try:
            if not isinstance(requested, dict):
                raise ConfigError(t("resolve.settings_object", module_id=module_id))
            if requested.keys() - rules.keys():
                raise ConfigError(t("resolve.unknown_setting", module_id=module_id))
            settings = {
                key: setting_value(f"{module_id}.{key}", rule, requested.get(key, rule["default"]))
                for key, rule in rules.items()
            }
        except ConfigError as error:
            report[module_id] = {"id": module_id, "name": name, "enabled": enabled,
                                 "status": "error", "reason": str(error),
                                 **positions[module_id], "index": slots[module_id]}
            continue
        packages = module["packages"]
        missing = [package for package in packages.get("required", [])
                   if enabled and installed is not None and not installed(package)]
        optional = [package for package in packages.get("optional", [])
                    if enabled and installed is not None and not installed(package)
                    and not any(installed(other) for other in INTERCHANGEABLE_PACKAGES.get(package, ()))]
        entry = {
            "id": module_id, "name": name, "kind": module.get("kind", "module"), "network": module["network"],
            "enabled": enabled,
            "status": "disabled", "reason": t("resolve.disabled") if authorized else t("cli.module_trust_required", id=module_id),
            "external": module.get("external", False), "trusted": authorized,
            "missing": missing, "optional": optional,
        }
        entry.update(positions[module_id], index=slots[module_id])
        report[module_id] = entry
        if not enabled:
            continue
        if missing:
            entry.update(status="missing", reason=t("resolve.missing"))
            continue
        entry.update(status="active", reason=t("resolve.active"))
        active[module_id] = {
            "id": module_id, "name": name, "widget": module["widget"],
            "panel": module["panel"], "settings": settings, **positions[module_id],
            "external": module.get("external", False), "trusted": authorized,
        }

    for section, islands in requested_layout.items():
        for island in islands:
            visible = [module_id for module_id in island if module_id in active]
            if visible:
                layout[section].append(visible)

    section_rank = {section: rank for rank, section in enumerate(SECTIONS)}
    ordered_report = sorted(
        report.values(),
        key=lambda entry: (
            0 if entry.get("section") in section_rank and "index" in entry else 1,
            section_rank.get(entry.get("section"), len(SECTIONS)),
            entry.get("index", 0),
            entry["id"],
        ),
    )

    return {
        "version": 1, "lang": lang, "theme": theme, "bar": config["bar"],
        "panels": config["panels"], "font": config["font"],
        "textScale": config.get("textScale"),
        "idle": config["idle"], "dock": config["dock"],
        "layout": layout, "modules": active,
    }, ordered_report


def unlisted_order(module_id):
    """Sort key of unlisted modules: the tray chevron closes them, with only quick settings after it."""
    return {"tray": 1, "quicksettings": 2}.get(module_id, 0), module_id


def module_layout(config, modules, errors=None, *, edit_groups=False):
    """Resolve positions for known modules, including disabled and configured broken ones.

    Preserve existing islands where their members remain adjacent. Explicit
    positioning extracts a module into its own island. Equal orders use the
    original layout index, then ID, independently of discovery dictionary order.
    """
    base = {}
    groups = {}
    for section in SECTIONS:
        index = 0
        for group, island in enumerate(config["layout"].get(section, [])):
            for module_id in island:
                base[module_id] = (section, index)
                groups[module_id] = (section, group)
                index += 1
    configured = base.keys() | config["modules"].keys()
    unavailable = configured - modules.keys()
    broken = unavailable & set(errors or {})
    unknown = unavailable - broken
    if unknown:
        raise ConfigError(t("resolve.unknown_modules", ids=", ".join(sorted(unknown))))
    # A broken manifest cannot provide a default section. Keep its explicit slot
    # or use the same right-section fallback as the move command.
    modules = {**modules, **{key: {"defaultSection": "right"} for key in broken}}
    unlisted = sorted(modules, key=unlisted_order)
    for section in SECTIONS:
        index = sum(1 for where, _ in base.values() if where == section)
        for module_id in unlisted:
            if module_id not in base and modules[module_id]["defaultSection"] == section:
                base[module_id] = (section, index)
                index += 1
    positions = {}
    layout = {section: [] for section in SECTIONS}
    for module_id in modules:
        section, order = base[module_id]
        override = config["modules"].get(module_id, {})
        positions[module_id] = {"section": override.get("section", section),
                                "order": override.get("order", order)}
    # A module moved to another section without an explicit order goes to the end
    # of that section: its old index there would land it among foreign islands.
    relocated = sorted(
        (key for key in modules
         if "section" in config["modules"].get(key, {}) and "order" not in config["modules"][key]
         and positions[key]["section"] != base[key][0]),
        key=lambda key: (base[key][1], key))
    for number, module_id in enumerate(relocated):
        pending = set(relocated[number:])
        section = positions[module_id]["section"]
        # Never above the schema maximum (config.py and Resolved.js reject larger orders);
        # equal orders fall back to the original index, then the ID.
        positions[module_id]["order"] = min(MAX_ORDER, 1 + max(
            (item["order"] for key, item in positions.items()
             if key not in pending and item["section"] == section), default=-1))
    for section in SECTIONS:
        ordered = sorted((key for key in modules if positions[key]["section"] == section),
                         key=lambda key: (positions[key]["order"], base[key][1], key))
        previous = None
        for module_id in ordered:
            override = config["modules"].get(module_id, {})
            group = groups.get(module_id, module_id)
            if "section" in override or "order" in override:
                group = module_id
            if layout[section] and group == previous:
                layout[section][-1].append(module_id)
            else:
                layout[section].append([module_id])
            previous = group
    if (edit_groups or config["bar"]["style"] == "gotas") and "groups" in config["bar"]:
        # Place each pill at its first member's slot, keeping the section and member order.
        memberships = {key: index for index, members in enumerate(config["bar"]["groups"]) for key in members}
        for section, islands in layout.items():
            pills = {}
            for island in islands:
                for key in island:
                    pills.setdefault(memberships.get(key, key), []).append(key)
            layout[section] = list(pills.values())
    return layout, positions
