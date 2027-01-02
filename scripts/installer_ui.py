"""Protocolo por archivos entre scripts/install.sh y la ventana del instalador."""

import argparse
import fcntl
import math
import os
import re
import select
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time
from collections import deque
from pathlib import Path

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib"))

from swayshell.config import (  # noqa: E402 - lib goes on sys.path first
    RETIRED_MODULES,
    TEXT_SCALE_CHOICES,
    ConfigError,
    atomic_json,
    canonical_theme_name,
    configured_language,
    discover_themes,
    load_json,
    load_theme_strict,
    xdg_dir,
)
from swayshell.i18n import LANGUAGES, t  # noqa: E402 - lib goes on sys.path first

QML = ROOT / "shell/installer/installer.qml"
# install.log grows with every run; past this size the next run starts a new one (the old is kept as .1).
LOG_LIMIT = 1 << 20
STEPS = ("assistant", "dependencies", "optional", "files", "service")
# Modules the shell cannot be used without; they are not offered as optional.
# Retired modules (RETIRED_MODULES, e.g. settings) are filtered separately.
ESSENTIAL_MODULES = ("workspaces",)
DEMO_OPTIONAL = (
    "btop|btop|install.optional_btop",
    "mousepad|mousepad:Mousepad|install.optional_mousepad",
    "imv|imv|install.optional_imv",
)
DEMO_REQUIRED = ("foot|foot", "papirus|papirus-icon-theme")
# Seconds without answers before the installer gives up on the window (text mode follows).
ANSWER_TIMEOUT = 600
# What resolve_answers reads from the catalog.
CATALOG_FIELDS = frozenset(("lang", "theme", "themes", "modules", "optional", "ttyLogin"))
# ASCII control characters (C0 and DEL); a line break among them would add lines to the output.
CONTROL = re.compile(r"[\x00-\x1f\x7f]")
ANSI = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]|[\x00-\x08\x0b-\x1f\x7f]")


def read_object(path):
    try:
        data = load_json(path)
    except (ConfigError, OSError):
        return {}
    return data if isinstance(data, dict) else {}


def catalog_text(value):
    """A catalog identifier: text without control characters (a line break would add lines to the
    `key=value` output that install.sh reads)."""
    return isinstance(value, str) and not CONTROL.search(value)


def catalog_items(items, *flags):
    """A list of objects with a text `id` and, for each name in flags, a boolean of that name."""
    return isinstance(items, list) and all(
        isinstance(item, dict) and catalog_text(item.get("id"))
        and all(isinstance(item.get(flag), bool) for flag in flags) for item in items)


def read_catalog(directory):
    """The catalog written by `catalog`, or None if it is missing or what resolve_answers reads
    from it (CATALOG_FIELDS) has the wrong type. `theme` is only compared, never printed, so any
    text is fine (a configuration accepts a theme name with a line break); the identifiers that
    reach the output (`lang` and the `id` of each item) may not carry control characters."""
    catalog = read_object(Path(directory) / "catalog.json")
    if not (CATALOG_FIELDS <= catalog.keys()
            and isinstance(catalog["lang"], str) and catalog["lang"] in LANGUAGES
            and isinstance(catalog["theme"], str)
            and isinstance(catalog["ttyLogin"], bool)
            and catalog_items(catalog["themes"])
            and catalog_items(catalog["modules"], "enabled")
            and catalog_items(catalog["optional"])):
        return None
    return catalog


def update(directory, step=None, status=None, warning=None, **fields):
    """Merge changes into state.json; readers always see a complete file."""
    directory = Path(directory)
    with open(directory / ".lock", "ab") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        state = read_object(directory / "state.json")
        steps = state.get("steps") or dict.fromkeys(STEPS, "pending")
        if step is not None:
            steps[step] = status
        state.update(fields)
        warnings = state.get("warnings") or []
        if warning is not None and warning not in warnings:
            state["warnings"] = [*warnings, warning]
        if state.get("phase") == "error":
            steps = {key: "error" if value == "running" else value for key, value in steps.items()}
        state["steps"] = steps
        weight = sum({"done": 1.0, "running": 0.5}.get(value, 0) for value in steps.values())
        state["percent"] = 100 if state.get("phase") == "done" else int(100 * weight / len(STEPS))
        atomic_json(directory / "state.json", state)
    return state


def module_enabled(manifest, overrides, bundled):
    for source in (overrides, bundled):
        entry = source.get(manifest["id"]) if isinstance(source, dict) else None
        if isinstance(entry, dict) and "enabled" in entry:
            return entry["enabled"] is True
    return manifest.get("defaultEnabled") is True


def build_catalog(config_dir, optional=(), tty_login=False, required=()):
    """What the window offers: everything read-only from the current configuration."""
    bundled = read_object(ROOT / "config/config.default.json")
    raw = read_object(Path(config_dir) / "config.json")
    theme = raw.get("theme", bundled["theme"])
    name = theme.get("name") if isinstance(theme, dict) else theme
    themes = []
    for identifier in discover_themes(config_dir):
        palette = load_theme_strict(identifier, config_dir)
        # A theme colour is #RRGGBB or #AARRGGBB (base only): the window is opaque, so the alpha
        # is dropped and the last six digits are kept (case included).
        themes.append({"id": identifier, **{key: "#" + str(palette[key])[-6:] for key in
                      ("base", "surface", "text", "muted", "accent", "critical") if key in palette}})
    modules = []
    for path in sorted((ROOT / "shell/modules").glob("*/module.json")):
        manifest = load_json(path)
        # A retired module keeps its folder but `swayshellctl enable` rejects it: it is never offered (#469).
        if manifest["id"] not in ESSENTIAL_MODULES and manifest["id"] not in RETIRED_MODULES:
            modules.append({"id": manifest["id"], "nameKey": manifest["nameKey"],
                            "enabled": module_enabled(manifest, raw.get("modules"), bundled["modules"])})
    packages = []
    for spec in optional:
        keys, label, reason = spec.split("|", 2)
        label = " + ".join(part.split(":", 1)[-1] for part in label.split(" + "))
        packages.append({"id": keys, "name": label, "reason": reason})
    # Informative only: these are installed when the user presses Install, so the window shows them first.
    needed = [{"id": key, "name": name} for key, name in (spec.split("|", 1) for spec in required if "|" in spec)]
    # The interface text size of config.json: before the setting exists (a first install, an older
    # configuration) or when it is not one of the choices, the window keeps its size of always (100).
    text_scale = raw.get("textScale")
    if type(text_scale) is not int or text_scale not in TEXT_SCALE_CHOICES:
        text_scale = 100
    return {
        "lang": configured_language(Path(config_dir)),
        "textScale": text_scale,
        "theme": canonical_theme_name(name) if isinstance(name, str) else "",
        "themes": themes, "modules": modules, "optional": packages,
        "required": needed, "ttyLogin": bool(tty_login),
    }


def resolve_answers(data, catalog):
    """Validate the window's answers against the catalog.

    Only an exact action "install" installs; anything else is a cancellation. Missing or
    invalid fields fall back to conservative values: no optional package, no console login.
    """
    data = data if isinstance(data, dict) else {}
    lang = data.get("lang")
    theme = data.get("theme")
    modules = data.get("modules") if isinstance(data.get("modules"), dict) else {}
    optional = data.get("optional")
    optional = optional if isinstance(optional, list) else []
    return {
        "action": "install" if data.get("action") == "install" else "cancel",
        "lang": lang if lang in LANGUAGES else catalog["lang"],
        # Empty means unchanged: applying a theme may also rearrange the bar.
        "theme": theme if theme != catalog["theme"]
                 and any(theme == item["id"] for item in catalog["themes"]) else "",
        "tty": "1" if catalog["ttyLogin"] and data.get("ttyLogin") is True else "0",
        "optional": " ".join(item["id"] for item in catalog["optional"] if item["id"] in optional),
        "enable": " ".join(item["id"] for item in catalog["modules"]
                           if not item["enabled"] and modules.get(item["id"]) is True),
        "disable": " ".join(item["id"] for item in catalog["modules"]
                            if item["enabled"] and modules.get(item["id"]) is False),
    }


def process_alive(pid):
    try:
        status = Path(f"/proc/{int(pid)}/stat").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False
    return status.rpartition(")")[2].split()[0] != "Z"


def answer_timeout():
    """Seconds to wait for the answers: SWAYSHELL_INSTALLER_TIMEOUT if it is a finite number of
    zero or more, the default otherwise (`nan` would never expire, a negative has no meaning)."""
    try:
        timeout = float(os.environ.get("SWAYSHELL_INSTALLER_TIMEOUT", ANSWER_TIMEOUT))
    except ValueError:
        return ANSWER_TIMEOUT
    return timeout if math.isfinite(timeout) and timeout >= 0 else ANSWER_TIMEOUT


def wait_answers(directory, catalog, alive, timeout):
    """Return the answers, or None if the window went away or nobody answered in time."""
    path = Path(directory) / "answers.json"
    deadline = time.monotonic() + timeout
    while True:
        # Check the window first: it may answer and close between both checks.
        running = alive()
        if path.exists():
            answers = resolve_answers(read_object(path), catalog)
            path.unlink(missing_ok=True)  # Each answer is consumed only once.
            return answers
        if not running:
            return None
        if time.monotonic() >= deadline:
            return None
        time.sleep(0.1)


def rotate_log(log_path):
    """Move a log past LOG_LIMIT to install.log.1, replacing the older one; never follows a link."""
    try:
        info = os.lstat(log_path)
        if stat.S_ISREG(info.st_mode) and info.st_size > LOG_LIMIT:
            os.replace(log_path, f"{log_path}.1")
    except OSError:
        pass  # Missing, or nothing that can be moved: the log is then used as it is.


def open_log(log_path):
    """The private log file, or None if it cannot be used: the installation does not depend on it.

    A run adds to what earlier runs wrote, behind a header of its own, so the log of a failed or
    interrupted installation is still there after the retry.
    """
    rotate_log(log_path)
    try:
        descriptor = os.open(log_path, os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW, 0o600)
    except OSError:
        return None  # A link, a read-only disk...
    try:
        os.fchmod(descriptor, 0o600)  # An existing log may have had other permissions.
        # Blank line first when an earlier run left something behind.
        separator = "\n" if os.fstat(descriptor).st_size else ""
        stream = os.fdopen(descriptor, "ab")
    except OSError:
        os.close(descriptor)
        return None
    try:
        header = separator + t("install.log_header", date=time.strftime("%Y-%m-%d %H:%M:%S")) + "\n"
        stream.write(header.encode("utf-8"))
        stream.flush()
    except (OSError, ValueError):
        stream.close()
        return None
    return stream


def relay(directory, log_path, source=0, output=1):
    """Copy the installer output to the terminal and the log, and keep its tail in state.json.

    Nothing that fails here may stop the copy: the installer writes into this pipe and
    would die of SIGPIPE half way through the installation.
    """
    log = open_log(log_path)
    tail = deque(maxlen=40)
    partial = b""
    published = 0.0
    pending = False
    try:
        while True:
            ready = select.select([source], [], [], 0.3)[0]
            chunk = os.read(source, 4096) if ready else None
            if chunk:
                try:
                    os.write(output, chunk)
                except OSError:
                    pass  # The terminal was closed; the log and the window go on.
                if log is not None:
                    try:
                        log.write(chunk)
                        log.flush()
                    except (OSError, ValueError):
                        log = None  # Disk full or similar: keep copying without the log.
                lines = (partial + chunk).replace(b"\r", b"\n").split(b"\n")
                partial = lines.pop()[-1000:]
                for line in lines:
                    text = ANSI.sub("", line.decode("utf-8", "replace")).rstrip()
                    if text:
                        tail.append(text[:200])
                pending = True
            if pending and (chunk == b"" or chunk is None or time.monotonic() - published > 0.3):
                try:
                    update(directory, log=list(tail))
                except (OSError, ConfigError):
                    pass  # The private directory is gone once the installer ends.
                published = time.monotonic()
                pending = False
            if chunk == b"":
                return
    finally:
        if log is not None:
            try:
                log.close()
            except OSError:
                pass


def stop_window(window, grace=10):
    """End the window: ask first, and force it if it still runs after `grace` seconds."""
    if window.poll() is not None:
        return
    window.terminate()
    try:
        window.wait(timeout=grace)
    except subprocess.TimeoutExpired:
        window.kill()
        window.wait()


def close_window(window, grace=10):
    """Return the exit code of a window that is closing by itself; end it if it does not."""
    try:
        return window.wait(timeout=grace)
    except subprocess.TimeoutExpired:
        stop_window(window, grace)
        return window.returncode


def preview():
    """Open the window with demonstration data. Nothing is installed or configured."""
    executable = shutil.which("quickshell")
    if not executable:
        print(t("install.ui_quickshell_missing"), file=sys.stderr)
        return 1
    runtime = os.environ.get("XDG_RUNTIME_DIR") or None
    delay = 0.4 if os.environ.get("SWAYSHELL_INSTALLER_AUTO") else 1.2
    with tempfile.TemporaryDirectory(prefix="swayshell-installer.", dir=runtime) as directory:
        catalog = build_catalog(xdg_dir("XDG_CONFIG_HOME", ".config"), DEMO_OPTIONAL, tty_login=True,
                                 required=DEMO_REQUIRED)
        atomic_json(Path(directory) / "catalog.json", catalog)
        update(directory, "assistant", "done", phase="questions")
        window = subprocess.Popen(  # noqa: S603 - resolved executable and bundled QML
            [executable, "--no-color", "-p", str(QML)],
            env={**os.environ, "SWAYSHELL_INSTALLER_DIR": directory},
        )
        try:
            answers = wait_answers(directory, catalog, lambda: window.poll() is None, ANSWER_TIMEOUT)
            if answers is None or answers["action"] == "cancel":
                update(directory, phase="cancelled")
                return close_window(window)
            log = []
            update(directory, phase="install")
            for step in STEPS[1:]:
                update(directory, step, "running", password=step == "dependencies")
                time.sleep(delay)
                log.append(f"demo: {step}")
                update(directory, step, "done", password=False, log=log)
            update(directory, phase="done", logPath="~/.local/state/swayshell/install.log")
            return window.wait()
        finally:
            stop_window(window)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    catalog = commands.add_parser("catalog")
    catalog.add_argument("directory")
    catalog.add_argument("--tty-login", action="store_true")
    catalog.add_argument("--optional", action="append", default=[])
    catalog.add_argument("--required", action="append", default=[])
    step = commands.add_parser("step")
    step.add_argument("directory")
    step.add_argument("step", choices=STEPS)
    step.add_argument("status", choices=("running", "done"))
    setter = commands.add_parser("set")
    setter.add_argument("directory")
    setter.add_argument("key", choices=("phase", "password", "error", "logPath"))
    setter.add_argument("value")
    warn = commands.add_parser("warn")
    warn.add_argument("directory")
    warn.add_argument("text")
    wait = commands.add_parser("wait")
    wait.add_argument("directory")
    wait.add_argument("pid", type=int)
    copy = commands.add_parser("relay")
    copy.add_argument("directory")
    copy.add_argument("log")
    commands.add_parser("preview")
    args = parser.parse_args(argv)
    if args.command == "preview":
        return preview()
    directory = Path(args.directory)
    if args.command == "catalog":
        data = build_catalog(xdg_dir("XDG_CONFIG_HOME", ".config"), args.optional, args.tty_login, args.required)
        atomic_json(directory / "catalog.json", data)
        update(directory, "assistant", "done", phase="questions")
    elif args.command == "step":
        update(directory, args.step, args.status, password=False)
    elif args.command == "set":
        update(directory, **{args.key: args.value == "1" if args.key == "password" else args.value})
    elif args.command == "warn":
        update(directory, warning=args.text)
    elif args.command == "wait":
        catalog = read_catalog(directory)
        if catalog is None:
            print(t("install.ui_catalog_invalid", path=directory / "catalog.json"), file=sys.stderr)
            return 1
        answers = wait_answers(directory, catalog, lambda: process_alive(args.pid), answer_timeout())
        if answers is None:
            return 3
        for key, value in answers.items():
            print(f"{key}={value}")
    else:
        # Ctrl+C ends the installer; the relay still writes its last messages.
        signal.signal(signal.SIGINT, signal.SIG_IGN)
        relay(directory, args.log)
    return 0


if __name__ == "__main__":
    sys.exit(main())
