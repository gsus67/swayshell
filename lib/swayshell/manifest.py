"""Discovery and schema-1 validation for bundled and user modules."""

import ctypes
import hashlib
import os
import re
import shutil
import stat
import subprocess
import tempfile
import unicodedata
from contextlib import contextmanager
from pathlib import Path, PurePosixPath
from urllib.parse import urlsplit

from .config import (
    RETIRED_MODULES,
    SECTIONS,
    ConfigError,
    atomic_json,
    identifier,
    load_json,
    object_fields,
    sync_directory,
)
from .i18n import t

QML_NAME = re.compile(r"[A-Z][A-Za-z0-9_]{0,63}\.qml")
PACKAGE_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9+_.-]{0,127}")
SETTING_TYPES = {"bool": bool, "int": int, "string": str}
MANIFEST_FIELDS = {
    "schema", "id", "name", "nameKey", "widget", "panel", "packages", "network",
    "defaultEnabled", "defaultSection", "settings", "permissions", "kind",
}
MODULE_KINDS = ("module", "driver")
# Bundled modules the desktop cannot do without: they are never offered or accepted for removal.
CORE_MODULES = {"startmenu", "workspaces", "power", "settings", "clock", "about", "quicksettings"}
MODULE_MAX_FILES = 500
MODULE_MAX_DIRECTORIES = 500
MODULE_MAX_MIB = 5
MODULE_MAX_DEPTH = 8
# What the module window installs in one go.
MODULE_MAX_PACKAGES = 100
SCAN_MAX_DEPTH = 4
SCAN_MAX_DIRECTORIES = 2000
SCAN_MAX_MODULES = 50
SCAN_PATH_LIMIT = 240
MODULE_SOURCE_FILE = ".source.json"
MODULE_GIT_PROTOCOLS = ("https",)
# The repository of swayshell's own modules. Only an address that is exactly this one is treated as official.
OFFICIAL_MODULES_URL = "https://github.com/gsus67/swayshell-modulos"
GIT = "/usr/bin/git"
GIT_COMMIT = re.compile(r"(?:[0-9a-f]{40}|[0-9a-f]{64})")


def plain_text(value, limit):
    clean = "".join(char for char in value if unicodedata.category(char) not in {
        "Cc", "Cf", "Cs", "Zl", "Zp",
    })
    return clean[:limit]


def _qml(directory, filename):
    if not isinstance(filename, str) or not QML_NAME.fullmatch(filename):
        raise ConfigError(t("manifest.qml_filename"))
    path = directory / filename
    if path.is_symlink() or not path.is_file():
        raise ConfigError(t("manifest.qml_file"))
    resolved_root = directory.resolve(strict=True)
    if not path.resolve(strict=True).is_relative_to(resolved_root):
        raise ConfigError(t("manifest.qml_file"))
    return path.as_uri()


def setting_value(label, rule, value):
    value_type = SETTING_TYPES[rule["type"]]
    if type(value) is not value_type:
        raise ConfigError(t("manifest.setting_type", label=label))
    if value_type is int:
        if ("min" in rule and value < rule["min"]) or ("max" in rule and value > rule["max"]):
            raise ConfigError(t("manifest.setting_range", label=label))
    elif value_type is str:
        if not value.isprintable() and value:
            raise ConfigError(t("manifest.setting_control", label=label))
        if len(value) > 256:
            raise ConfigError(t("manifest.setting_length", label=label))
    return value


def validate_manifest(data, directory, *, check_directory_name=True):
    object_fields(data, MANIFEST_FIELDS, "module.json")
    module_id = identifier(data.get("id"))
    if check_directory_name and module_id != directory.name:
        raise ConfigError(t("manifest.directory_id"))
    if type(data.get("schema")) is not int or data["schema"] != 1:
        raise ConfigError(t("manifest.schema"))
    name = data.get("name")
    if not isinstance(name, str) or not plain_text(name, 80).strip():
        raise ConfigError(t("manifest.name"))
    name_key = data.get("nameKey")
    if "nameKey" in data and name_key != f"module.{module_id}.name":
        raise ConfigError(t("manifest.name_key", id=module_id))
    kind = data.get("kind", "module")
    if not isinstance(kind, str) or kind not in MODULE_KINDS:
        raise ConfigError(t("manifest.kind"))
    network = data.get("network", False)
    enabled = data.get("defaultEnabled")
    if type(network) is not bool or type(enabled) is not bool:
        raise ConfigError(t("manifest.network_enabled"))
    if network and enabled:
        raise ConfigError(t("manifest.network_opt_in"))
    section = data.get("defaultSection")
    if section not in SECTIONS:
        raise ConfigError(t("manifest.default_section"))

    packages = object_fields(data.get("packages", {}), {"required", "optional"}, "packages")
    for key in ("required", "optional"):
        values = packages.get(key, [])
        if not isinstance(values, list) or any(
            not isinstance(value, str) or not PACKAGE_NAME.fullmatch(value) for value in values
        ):
            raise ConfigError(t("manifest.package_name", key=key))
    if any(len(packages.get(key, [])) > MODULE_MAX_PACKAGES for key in ("required", "optional")):
        raise ConfigError(t("manifest.package_limit", limit=MODULE_MAX_PACKAGES))

    permissions = data.get("permissions", [])
    if (not isinstance(permissions, list) or any(
        not isinstance(value, str) or value not in {
            "files", "process", "network", "credentials", "auth", "firewall", "admin",
        } for value in permissions
    ) or len(set(permissions)) != len(permissions)):
        raise ConfigError(t("manifest.permissions"))

    settings = data.get("settings", {})
    if not isinstance(settings, dict):
        raise ConfigError(t("manifest.settings_object"))
    for key, rule in settings.items():
        identifier(key)
        object_fields(rule, {"type", "default", "min", "max"}, key)
        setting_type = rule.get("type")
        if not isinstance(setting_type, str) or setting_type not in SETTING_TYPES or "default" not in rule:
            raise ConfigError(t("manifest.setting_definition", key=key))
        for bound in ("min", "max"):
            if bound in rule and (setting_type != "int" or type(rule[bound]) is not int):
                raise ConfigError(t("manifest.setting_bound", key=key))
        setting_value(key, rule, rule["default"])

    return {
        "id": module_id, "name": plain_text(name, 80), "kind": kind,
        **({"nameKey": name_key} if name_key is not None else {}),
        "widget": _qml(directory.absolute(), data.get("widget")),
        "panel": _qml(directory.absolute(), data["panel"]) if "panel" in data else "",
        "packages": packages, "network": network, "defaultEnabled": enabled,
        "defaultSection": section, "settings": settings, "permissions": permissions,
    }


def discover(*roots, official_roots=(), trust_dir=None, revoke_changed=False):
    """Inspect modules; callers requesting revocation must hold the state lock."""
    modules = {}
    errors = {}
    for root in roots:
        external = root not in official_roots
        if root.is_symlink():
            errors[str(root)] = t("manifest.root_symlink")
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
            if (module_id in RETIRED_MODULES or module_id.startswith(".")
                    or not (directory.is_symlink() or directory.is_dir())):
                continue
            if module_id in modules or module_id in errors:
                modules.pop(module_id, None)
                errors[module_id] = t("manifest.duplicate_module")
                continue
            manifest = directory / "module.json"
            try:
                identifier(module_id)
                if directory.is_symlink() or manifest.is_symlink() or not manifest.is_file():
                    raise ConfigError(t("manifest.missing"))
                if external:
                    _process_module_tree(directory.resolve(strict=True))
                module = validate_manifest(load_json(manifest), directory)
                if external:
                    module.update(external=True, trusted=False, defaultEnabled=False)
                    try:
                        record = module_fingerprint(directory)
                        trusted = read_trust(trust_dir, module_id)
                        if trusted == record:
                            snapshot = trust_dir / "code" / module_id / record["sha256"]
                            if (not (trust_dir / "code").is_symlink()
                                    and not snapshot.parent.is_symlink()
                                    and module_fingerprint(snapshot) == record):
                                frozen = validate_manifest(load_json(snapshot / "module.json"),
                                                           snapshot, check_directory_name=False)
                                module.update(widget=frozen["widget"], panel=frozen["panel"], trusted=True)
                        if revoke_changed and not module["trusted"]:
                            revoke_trust(trust_dir, module_id)
                    except ConfigError:
                        if revoke_changed:
                            revoke_trust(trust_dir, module_id)
                        raise
                modules[module_id] = module
            except (ConfigError, OSError) as exc:
                if external and revoke_changed and isinstance(exc, ConfigError):
                    revoke_trust(trust_dir, module_id)
                errors[module_id] = str(exc)
    return modules, errors


def _copy_module_file(source, target, relative, remaining_bytes):
    fd_in = os.open(source, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd_in, "rb") as original:
        if not stat.S_ISREG(os.fstat(original.fileno()).st_mode):
            raise ConfigError(t("cli.module_special_file", path=relative))
        # The source may have grown since the directory entry was checked.
        data = original.read(remaining_bytes + 1)
    if len(data) > remaining_bytes:
        raise ConfigError(t("cli.module_size_limit", limit=MODULE_MAX_MIB))
    fd_out = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd_out, "wb") as copy:
        copy.write(data)
        copy.flush()
        os.fsync(copy.fileno())
    return len(data)


def _process_module_tree(root, target=None, *, skip_metadata=True):
    """Check the source before confirmation and recheck it while copying."""
    remaining_bytes = MODULE_MAX_MIB * 1024 * 1024
    files = directories = 0

    def visit(source, destination, depth):
        nonlocal remaining_bytes, files, directories
        with os.scandir(source) as entries:
            for entry in entries:
                if skip_metadata and (entry.name == ".git" or (depth == 0 and entry.name == MODULE_SOURCE_FILE)):
                    continue
                path = Path(entry.path)
                relative = plain_text(str(path.relative_to(root)), 120)
                info = entry.stat(follow_symlinks=False)
                if stat.S_ISLNK(info.st_mode):
                    raise ConfigError(t("cli.module_symlink", path=relative))
                is_directory = stat.S_ISDIR(info.st_mode)
                if not is_directory and not stat.S_ISREG(info.st_mode):
                    raise ConfigError(t("cli.module_special_file", path=relative))
                if not path.resolve(strict=True).is_relative_to(root):
                    raise ConfigError(t("cli.module_outside_dir"))
                target_path = None if destination is None else destination / entry.name
                if is_directory:
                    if depth >= MODULE_MAX_DEPTH:
                        raise ConfigError(t("cli.module_depth_limit", limit=MODULE_MAX_DEPTH))
                    directories += 1
                    if directories > MODULE_MAX_DIRECTORIES:
                        raise ConfigError(t("cli.module_directory_limit", limit=MODULE_MAX_DIRECTORIES))
                    if target_path is not None:
                        target_path.mkdir(mode=0o700)
                    visit(path, target_path, depth + 1)
                else:
                    files += 1
                    if files > MODULE_MAX_FILES:
                        raise ConfigError(t("cli.module_file_limit", limit=MODULE_MAX_FILES))
                    size = info.st_size
                    if size > remaining_bytes:
                        raise ConfigError(t("cli.module_size_limit", limit=MODULE_MAX_MIB))
                    if target_path is not None:
                        size = _copy_module_file(path, target_path, relative, remaining_bytes)
                    remaining_bytes -= size
        if destination is not None:
            sync_directory(destination)

    visit(root, target, 0)


def review_copy(directory, holder):
    """Copy a module folder into holder, a private temporary folder.

    What is shown before an authorization and its SHA-256 are both read from this copy, so they describe
    the same bytes even if the folder changes meanwhile.
    """
    staging = Path(holder) / "module"
    staging.mkdir(mode=0o700)
    _process_module_tree(directory.resolve(strict=True), staging)
    return staging


def module_fingerprint(directory):
    """Hash installed code and relative names, excluding installer metadata."""
    if directory.is_symlink() or not directory.is_dir():
        raise ConfigError(t("cli.module_source_symlink"))
    directory = directory.resolve(strict=True)
    _process_module_tree(directory)
    module = validate_manifest(load_json(directory / "module.json"), directory,
                               check_directory_name=False)
    digest = hashlib.sha256()
    remaining = MODULE_MAX_MIB * 1024 * 1024
    paths = []
    def walk_error(error):
        raise error

    for parent, directories, filenames in os.walk(directory, onerror=walk_error):
        directories[:] = sorted(name for name in directories if name != ".git"
                                and not (Path(parent) == directory and name == MODULE_SOURCE_FILE))
        paths.extend(Path(parent) / name for name in filenames)
    for path in sorted(paths):
        relative = path.relative_to(directory)
        if ".git" in relative.parts or relative == Path(MODULE_SOURCE_FILE):
            continue
        if path.is_dir():
            continue
        descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(descriptor, "rb") as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                raise ConfigError(t("cli.module_special_file", path=path.name))
            content = stream.read(remaining + 1)
        if len(content) > remaining:
            raise ConfigError(t("cli.module_size_limit", limit=MODULE_MAX_MIB))
        remaining -= len(content)
        name = path.relative_to(directory).as_posix().encode("utf-8")
        digest.update(len(name).to_bytes(4, "big") + name)
        digest.update(len(content).to_bytes(8, "big") + content)
    return {"sha256": digest.hexdigest(), "permissions": {
        "network": module["network"], "packages": module["packages"],
        "permissions": module["permissions"],
    }}


def read_trust(trust_dir, module_id):
    if trust_dir is None:
        return None
    path = trust_dir / (identifier(module_id) + ".json")
    try:
        info = path.lstat()
        if (trust_dir.is_symlink() or not stat.S_ISREG(info.st_mode)
                or stat.S_IMODE(info.st_mode) != 0o600 or info.st_size > 65536):
            return None
        return load_json(path)
    except (FileNotFoundError, ConfigError):
        return None


def revoke_trust(trust_dir, module_id):
    if (trust_dir is not None and not trust_dir.is_symlink()
            and re.fullmatch(r"[a-z][a-z0-9-]{0,63}", module_id)):
        (trust_dir / (module_id + ".json")).unlink(missing_ok=True)


def record_module_origin(record_dir, module_id, origin, sha256):
    """Keep, outside the module folder, where the installer downloaded this exact content from.

    Without an origin (a local folder) the previous record is removed.
    """
    revoke_trust(record_dir, module_id)
    if origin is None:
        return
    if record_dir.is_symlink():
        raise ConfigError(t("manifest.root_symlink"))
    record_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(record_dir, 0o700)
    atomic_json(record_dir / (identifier(module_id) + ".json"), {**origin, "sha256": sha256})


def read_module_origin(record_dir, module_id, sha256):
    """The installer's record for this content, or None. It never reads the module folder."""
    # Same file checks as a trust record: a private regular file, not a link.
    record = read_trust(record_dir, module_id)
    if not isinstance(record, dict) or record.get("sha256") != sha256:
        return None
    return record


def authorize_module(directory, trust_dir, expected):
    """Publish only the exact content the user reviewed, in a separate code tree."""
    module_id = identifier(load_json(directory / "module.json")["id"])
    if module_fingerprint(directory) != expected:
        raise ConfigError(t("cli.module_trust_changed"))
    if trust_dir.is_symlink():
        raise ConfigError(t("manifest.root_symlink"))
    trust_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(trust_dir, 0o700)
    snapshots = trust_dir / "code" / module_id
    if snapshots.is_symlink() or snapshots.parent.is_symlink():
        raise ConfigError(t("manifest.root_symlink"))
    snapshot = snapshots / expected["sha256"]
    try:
        valid_snapshot = module_fingerprint(snapshot) == expected
    except (ConfigError, OSError):
        valid_snapshot = False
    if not valid_snapshot:
        install_module_tree(directory.resolve(strict=True), snapshots, expected["sha256"],
                            overwrite=snapshot.exists(), snapshot=True)
    if module_fingerprint(snapshot) != expected or module_fingerprint(directory) != expected:
        raise ConfigError(t("cli.module_trust_changed"))
    path = trust_dir / (module_id + ".json")
    # atomic_json follows links for user configuration; trust records must not.
    if path.is_symlink():
        raise ConfigError(t("manifest.root_symlink"))
    atomic_json(path, expected)


def _module_git_protocol(url):
    error = t("cli.module_git_url")
    if url != plain_text(url, 4096) or any(char.isspace() or char in "\\?#" for char in url):
        raise ConfigError(error)
    try:
        parts = urlsplit(url)
        hostname = parts.hostname
        port = parts.port
    except ValueError as exc:
        raise ConfigError(error) from exc
    if parts.scheme not in MODULE_GIT_PROTOCOLS or not url.startswith(f"{parts.scheme}://"):
        raise ConfigError(error)
    if parts.scheme == "https" and hostname and port != 0 and not set(parts.netloc) & {"@", "%"}:
        return "https"
    if parts.scheme == "file" and not parts.netloc and parts.path.startswith("/"):
        return "file"
    raise ConfigError(error)


@contextmanager
def clone_module(url):
    protocol = _module_git_protocol(url)
    # Absolute path, like swayshell.shell_update: a Git planted earlier in PATH is never run.
    executable = GIT
    if not os.access(executable, os.X_OK):
        raise ConfigError(t("cli.module_git_missing"))
    env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    env.update(GIT_TERMINAL_PROMPT="0", GIT_ALLOW_PROTOCOL=protocol,
               GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull, GIT_ATTR_NOSYSTEM="1")
    # The checkout is only what the repository holds: no attributes, hooks or line rewriting from here.
    # Links stay links (Git's default), so validation rejects them instead of installing their target's name.
    isolation = [argument for setting in (
        "http.followRedirects=false", f"core.attributesFile={os.devnull}", "core.autocrlf=false",
        f"core.hooksPath={os.devnull}", "core.fsmonitor=false")
        for argument in ("-c", setting)]
    with tempfile.TemporaryDirectory(prefix="swayshell-module-") as temporary:
        checkout = Path(temporary) / "checkout"
        try:
            subprocess.run(  # noqa: S603 - Git by absolute path, validated URL after --
                [executable, *isolation, "clone", "--depth", "1", "--template=", "--", url, str(checkout)],
                cwd=temporary, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL, timeout=60, check=True,
            )
            commit = subprocess.run(  # noqa: S603 - fixed Git command inside the clone
                [executable, "rev-parse", "--verify", "HEAD"],
                cwd=checkout, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL, text=True, encoding="ascii", errors="replace",
                timeout=5, check=True,
            ).stdout.strip()
        except (OSError, subprocess.SubprocessError) as exc:
            raise ConfigError(t("cli.module_git_failed")) from exc
        if not GIT_COMMIT.fullmatch(commit):
            raise ConfigError(t("cli.module_git_failed"))
        yield checkout, {"url": url, "commit": commit}


def read_module_source(directory):
    path = directory / MODULE_SOURCE_FILE
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    error = t("cli.module_source_metadata", id=directory.name)
    if not stat.S_ISREG(info.st_mode) or info.st_size > 32 * 1024:
        raise ConfigError(error)
    source = load_json(path)
    if (not isinstance(source, dict) or source.keys() not in ({"url", "commit"}, {"url", "commit", "path"})
            or not isinstance(source["url"], str) or not isinstance(source["commit"], str)
            or not GIT_COMMIT.fullmatch(source["commit"])):
        raise ConfigError(error)
    if "path" in source:
        try:
            clean_subpath(source["path"])
        except ConfigError as exc:
            raise ConfigError(error) from exc
    return source


def clean_subpath(value):
    """Return the relative POSIX path of a module folder inside a source, or raise."""
    error = t("cli.module_path_invalid")
    if (not isinstance(value, str) or not value or len(value) > 512 or value != plain_text(value, 512)
            or "\\" in value):
        raise ConfigError(error)
    parts = PurePosixPath(value).parts
    if value.startswith("/") or not parts or any(part in {".", ".."} or part.startswith(".") for part in parts):
        raise ConfigError(error)
    return PurePosixPath(*parts).as_posix()


def module_subdirectory(root, relative):
    """Return the module folder `relative` inside root, without crossing a link on the way."""
    # The source root is treated the same way by `scan` and by `install --path`: a link is refused.
    if root.is_symlink():
        raise ConfigError(t("cli.module_source_symlink"))
    if relative in (None, "", "."):
        return root
    directory = root
    for part in PurePosixPath(clean_subpath(relative)).parts:
        directory = directory / part
        if directory.is_symlink() or not directory.is_dir():
            raise ConfigError(t("cli.module_path_invalid"))
    if not directory.resolve(strict=True).is_relative_to(root.resolve(strict=True)):
        raise ConfigError(t("cli.module_outside_dir"))
    return directory


def scan_modules(root, *, bundled_root=None):
    """List the module folders under root without running or following anything.

    Each folder with a regular module.json counts as one module (its own subfolders are not searched).
    Links are never followed and folders whose name starts with a dot are skipped. A folder that does
    not validate is listed with its error, so one broken module does not hide the others.
    """
    if root.is_symlink():
        raise ConfigError(t("cli.module_source_symlink"))
    if not root.is_dir():
        raise ConfigError(t("cli.module_source_missing"))
    root = root.resolve(strict=True)
    found = []
    queue = [(root, 0)]
    visited = 0
    truncated = False
    while queue:
        directory, depth = queue.pop(0)
        visited += 1
        if visited > SCAN_MAX_DIRECTORIES:
            truncated = True
            break
        if os.path.lexists(directory / "module.json"):
            if len(found) >= SCAN_MAX_MODULES:
                truncated = True
                break
            found.append(directory)
            continue
        if depth >= SCAN_MAX_DEPTH:
            continue
        try:
            with os.scandir(directory) as entries:
                children = sorted(entry.name for entry in entries
                                  if not entry.name.startswith(".") and entry.is_dir(follow_symlinks=False))
        except OSError:
            continue
        queue.extend((directory / name, depth + 1) for name in children)
    modules = []
    # Each candidate is copied into /tmp (usually tmpfs, i.e. memory) and the copy is deleted before the next
    # one is copied: the most a scan holds at once is one module (MODULE_MAX_MIB), not SCAN_MAX_MODULES of them.
    for directory in found:
        relative = directory.relative_to(root).as_posix()
        entry = {"path": relative}
        try:
            _check_scan_path(relative)
            module, fingerprint = _scan_candidate(directory, root, bundled_root)
        except (ConfigError, OSError) as exc:
            # A path that cannot be shown exactly as it is is never offered: only the error says why.
            entry["path"] = plain_text(relative, SCAN_PATH_LIMIT)
            entry["error"] = plain_text(str(exc), 240)
        else:
            entry.update(
                id=module["id"], name=module["name"], kind=module["kind"], network=module["network"],
                packages={key: module["packages"].get(key, []) for key in ("required", "optional")},
                permissions=module["permissions"], sha256=fingerprint["sha256"],
            )
        modules.append(entry)
    return {"modules": modules, "truncated": truncated}


def _check_scan_path(relative):
    """The path of a candidate is shown and later passed back as --path: it must be both, unchanged."""
    try:
        if relative != ".":
            clean_subpath(relative)
        safe = len(relative) <= SCAN_PATH_LIMIT and relative == plain_text(relative, SCAN_PATH_LIMIT)
    except ConfigError:
        safe = False
    if not safe:
        raise ConfigError(t("cli.module_scan_path_unsafe"))


def _scan_candidate(directory, scan_root, bundled_root):
    """Read one candidate once: copy it into a private folder, then take the data and the hash from the copy.

    The manifest shown and the SHA-256 the user confirms come from the same bytes, so the source cannot
    change between the two reads. The copy is deleted when this returns.
    """
    resolved = directory.resolve(strict=True)
    if directory.is_symlink() or not resolved.is_relative_to(scan_root):
        raise ConfigError(t("cli.module_outside_dir"))
    with tempfile.TemporaryDirectory(prefix="swayshell-scan-") as holder:
        staging = Path(holder) / "module"
        staging.mkdir(mode=0o700)
        _process_module_tree(resolved, staging)
        manifest = staging / "module.json"
        if manifest.is_symlink() or not manifest.is_file():
            raise ConfigError(t("manifest.missing"))
        module = validate_manifest(load_json(manifest), staging, check_directory_name=False)
        _reject_bundled_conflict(module["id"], bundled_root)
        return module, module_fingerprint(staging)


def _reject_bundled_conflict(module_id, bundled_root):
    if module_id in RETIRED_MODULES or (
        bundled_root is not None
        and ((bundled_root / module_id).exists() or (bundled_root / module_id).is_symlink())
    ):
        raise ConfigError(t("cli.module_bundled_conflict", id=module_id))


def validate_module_source(source, *, bundled_root=None):
    """Validate an external module directory without executing any module code."""
    source_path = Path(source)
    if source_path.is_symlink():
        raise ConfigError(t("cli.module_source_symlink"))
    if not source_path.is_dir():
        raise ConfigError(t("cli.module_source_missing"))
    source_root = source_path.resolve(strict=True)
    _process_module_tree(source_root)
    manifest_path = source_root / "module.json"
    if manifest_path.is_symlink() or not manifest_path.is_file():
        raise ConfigError(t("manifest.missing"))
    if not manifest_path.resolve(strict=True).is_relative_to(source_root):
        raise ConfigError(t("cli.module_outside_dir"))
    module = validate_manifest(load_json(manifest_path), source_root, check_directory_name=False)
    _reject_bundled_conflict(module["id"], bundled_root)
    return source_root, module


def _exchange_module_directories(staging, target):
    # Linux can atomically exchange two populated directory entries.
    rename_exchange = 2
    renameat2 = getattr(ctypes.CDLL(None, use_errno=True), "renameat2", None)
    if renameat2 is None:
        raise ConfigError(t("cli.module_exchange_unavailable"))
    directory = os.open(target.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        if renameat2(directory, os.fsencode(staging.name), directory, os.fsencode(target.name),
                     rename_exchange) != 0:
            error = ctypes.get_errno()
            raise OSError(error, os.strerror(error), target)
    finally:
        os.close(directory)


def install_module_tree(source_root, modules_dir, module_id, *, overwrite=False, origin=None, snapshot=False,
                        expected_sha256=None):
    """Copy a validated module directory into modules_dir/<id> atomically.

    With expected_sha256 the copy is compared with the reviewed hash before it is published.
    """
    if not snapshot:
        identifier(module_id)
    elif not re.fullmatch(r"[0-9a-f]{64}", module_id):
        raise ConfigError(t("cli.module_trust_changed"))
    if modules_dir.is_symlink():
        raise ConfigError(t("manifest.root_symlink"))
    modules_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
    if not modules_dir.is_dir():
        raise ConfigError(t("cli.module_dest_invalid"))
    resolved_dest = modules_dir.resolve(strict=True)
    if resolved_dest.is_relative_to(source_root):
        raise ConfigError(t("cli.module_source_invalid"))
    target = modules_dir / module_id
    if target.is_symlink():
        raise ConfigError(t("cli.module_dest_symlink", id=module_id))
    if target.exists() and not overwrite:
        raise ConfigError(t("cli.module_exists", id=module_id))
    staging = Path(tempfile.mkdtemp(prefix=f".{module_id}.", dir=modules_dir))
    try:
        os.chmod(staging, 0o700)
        _process_module_tree(source_root, staging)
        module = validate_manifest(load_json(staging / "module.json"), staging, check_directory_name=False)
        if not snapshot and module["id"] != module_id:
            raise ConfigError(t("cli.module_id_changed", old=module_id, new=module["id"]))
        if expected_sha256 is not None and module_fingerprint(staging)["sha256"] != expected_sha256:
            raise ConfigError(t("cli.module_sha_mismatch"))
        if origin is not None:
            atomic_json(staging / MODULE_SOURCE_FILE, origin)
        if target.is_symlink():
            raise ConfigError(t("cli.module_dest_symlink", id=module_id))
        if target.exists():
            if not overwrite:
                raise ConfigError(t("cli.module_exists", id=module_id))
            if not target.is_dir():
                raise ConfigError(t("cli.module_dest_invalid"))
            _exchange_module_directories(staging, target)
        else:
            os.rename(staging, target)
        sync_directory(modules_dir)
        if staging.exists():
            shutil.rmtree(staging)
            sync_directory(modules_dir)
        return target
    finally:
        if staging.exists():
            shutil.rmtree(staging, ignore_errors=True)
