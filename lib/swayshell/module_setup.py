"""One-step setup of a module that needs Fedora packages and access to a USB device.

The recipes are written here and, for the part that needs root, again in scripts/udev_uaccess_helper.py (a test
compares them): a module cannot declare or change what is installed. Root only receives the ID of the recipe;
the module's own code runs as the user, from the authorized snapshot. Nothing here runs when the shell
starts: it is called after the person installs or enables the module, or asks to retry.
"""

import os
import platform
import re
import shutil
import subprocess
import sys
from pathlib import Path

from swayshell import udev_uaccess
from swayshell.config import ConfigError, atomic_bytes, load_json
from swayshell.i18n import t
from swayshell.manifest import module_fingerprint, read_trust

ROOT = Path(__file__).resolve().parents[2]
SETUP_PROGRAM = ROOT / "scripts" / "udev_helper_setup.py"
# `packages` maps each Fedora package to the file that shows it is installed, `device` is one of
# `udev_uaccess.ALLOWED_DEVICES`, and `apply` and `remove` are actions of the module's `script`, run in order.
RECIPES = {
    "thermalright-lcd": {
        # What the module compiles with: the compiler, pkg-config and the Qt and libusb headers.
        "packages": {"gcc-c++": "/usr/bin/g++", "pkgconf-pkg-config": "/usr/bin/pkg-config",
                     "qt6-qtbase-devel": "/usr/lib64/pkgconfig/Qt6Core.pc",
                     "libusb1-devel": "/usr/lib64/pkgconfig/libusb-1.0.pc"},
        "device": ("usb", "0416", "5302"),
        "script": "bin/thermalright_lcd.py",
        "apply": ("build", "service-enable"),
        "remove": ("service-disable",),
    },
}
# Longer than what the root side allows itself (the package installation and the rule).
ROOT_TIMEOUT_SECONDS = 2100
USER_TIMEOUT_SECONDS = 600
# Shorter than the 180 s the module window gives a call: it must not cut a stop halfway.
STOP_TIMEOUT_SECONDS = 120
# Exit statuses of `udev_helper_setup.py setup`, those of pkexec and of the helper.
ROOT_ERRORS = {**udev_uaccess.HELPER_REFUSALS,
               udev_uaccess.HELPER_REJECTED: "module_setup.rejected",
               udev_uaccess.HELPER_INCOMPLETE: "udev.incomplete",
               11: "module_setup.not_fedora",
               12: "module_setup.packages_failed",
               126: "udev.cancelled",
               udev_uaccess.PKEXEC_NOT_AUTHORIZED: "udev.not_authorized"}


def recipe(module_id):
    return RECIPES.get(module_id)


def fedora():
    try:
        return platform.freedesktop_os_release().get("ID") == "fedora"
    except OSError:
        return False


def missing_packages(entry):
    return [name for name, path in entry["packages"].items() if not os.path.exists(path)]


def enabled(module_id, config_dir):
    """Whether the person has the module turned on: an external module is off unless config.json says so."""
    try:
        return load_json(config_dir / "config.json")["modules"][module_id]["enabled"] is True
    except (ConfigError, OSError, KeyError, TypeError):
        return False


def authorized_copy(module_id, state_dir):
    """(snapshot, sha256) of the authorized copy, checked against its own record only, or None."""
    trust_dir = state_dir / "module-trust"
    try:
        record = read_trust(trust_dir, module_id)
        if not isinstance(record, dict):
            return None
        snapshot = trust_dir / "code" / module_id / record["sha256"]
        if ((trust_dir / "code").is_symlink() or snapshot.parent.is_symlink()
                or module_fingerprint(snapshot) != record):
            return None
    except (ConfigError, OSError, KeyError, TypeError):
        return None
    return snapshot, record["sha256"]


def trusted_code(module_id, config_dir, state_dir):
    """The authorized copy, only while the installed module is still the code that was authorized, or None."""
    code = authorized_copy(module_id, state_dir)
    try:
        if code is None or module_fingerprint(config_dir / "modules" / module_id)["sha256"] != code[1]:
            return None
    except (ConfigError, OSError):
        return None
    return code


def marker(module_id, state_dir):
    """The file that records which code finished its setup, or "unfinished" and the code that started one."""
    return state_dir / "module-setup" / module_id


def marked(module_id, state_dir):
    try:
        return marker(module_id, state_dir).read_text(encoding="ascii").strip()
    except (OSError, UnicodeDecodeError):
        return ""


def setup_copy(module_id, state_dir):
    """The copy whose setup the marker records, or None.

    It is checked against its name, not against the trust record: a command run after the module's files
    changed revokes that record, and what the copy started still has to be stopped.
    """
    sha256 = marked(module_id, state_dir).split(" ")[-1]
    code = state_dir / "module-trust" / "code"
    snapshot = code / module_id / sha256
    try:
        if (not re.fullmatch("[0-9a-f]{64}", sha256) or code.is_symlink() or snapshot.parent.is_symlink()
                or module_fingerprint(snapshot)["sha256"] != sha256):
            return None
    except (ConfigError, OSError):
        return None
    return snapshot


def write_marker(module_id, state_dir, text):
    path = marker(module_id, state_dir)
    # A state file of ours: a link in its place is not followed to write wherever it points.
    if path.is_symlink():
        raise ConfigError(t("cli.state_symlink", path=path))
    atomic_bytes(path, text.encode("ascii"))


def mark_unfinished(module_id, state_dir, sha256):
    write_marker(module_id, state_dir, f"unfinished {sha256}")


def discard_snapshots(module_id, state_dir):
    """Delete a removed module's authorized copies, but the one a setup still has to be stopped with."""
    code = state_dir / "module-trust" / "code"
    snapshots = code / module_id
    if code.is_symlink():
        return
    if snapshots.is_symlink():
        snapshots.unlink()
    elif snapshots.is_dir():
        keep = marked(module_id, state_dir).split(" ")[-1]
        if re.fullmatch("[0-9a-f]{64}", keep) and (snapshots / keep).is_dir():
            for entry in snapshots.iterdir():
                if entry.name != keep:
                    if entry.is_dir() and not entry.is_symlink():
                        shutil.rmtree(entry)
                    else:
                        entry.unlink()
        else:
            shutil.rmtree(snapshots)


def status(module_id, config_dir, state_dir):
    """What is missing, read from files only (no process is started)."""
    entry = recipe(module_id)
    if entry is None or not fedora():
        return {"id": module_id, "supported": False}
    packages = missing_packages(entry)
    rule = udev_uaccess.installed_rule(*entry["device"])
    try:
        connected = bool(udev_uaccess.connected_devices(*entry["device"][1:]))
    except OSError:
        connected = False
    code = trusted_code(module_id, config_dir, state_dir)
    finished = code is not None and marked(module_id, state_dir) == code[1]
    # None: this user cannot read the rule. A finished setup means that root has already seen it in place.
    permission = rule is not True and not (rule is None and finished)
    root = bool(packages) or permission
    return {"id": module_id, "supported": True, "packages": packages, "permission": permission,
            "connected": connected, "root": root, "done": not root and finished,
            "stopPending": bool(marked(module_id, state_dir))}


def run_module_action(code, entry, action, runner, *, timeout=USER_TIMEOUT_SECONDS):
    """Run one action of the authorized script as the user; True when it succeeded.

    Without bytecode files: one written inside the snapshot would change its fingerprint.
    """
    try:
        # What it prints goes to stderr: the standard output of the command is its JSON answer.
        result = runner([sys.executable, "-B", str(code / entry["script"]), action], stdin=subprocess.DEVNULL,
                        stdout=2, env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}, check=False,
                        timeout=timeout)
    except (OSError, subprocess.SubprocessError):
        return False
    return result.returncode == 0


def finish(module_id, config_dir, state_dir, *, runner=subprocess.run):
    """The user step (compile if needed and enable the service); returns "" or the i18n key of the failure."""
    entry = recipe(module_id)
    if entry is None:
        return "module_setup.unsupported"
    code = trusted_code(module_id, config_dir, state_dir)
    if code is None:
        return "module_setup.untrusted"
    # Written before the actions: a setup that fails halfway may have started something, so it is stopped too.
    mark_unfinished(module_id, state_dir, code[1])
    if not all(run_module_action(code[0], entry, action, runner) for action in entry["apply"]):
        return "module_setup.unfinished"
    write_marker(module_id, state_dir, code[1])
    return ""


def apply(module_id, config_dir, state_dir, *, runner=subprocess.run):
    """Do what is missing: the root part in one elevation, then the user step. Returns "" or an i18n key."""
    entry = recipe(module_id)
    if entry is None or not fedora():
        return "module_setup.unsupported"
    # A module that was turned off must not have its service started.
    if not enabled(module_id, config_dir):
        return "module_setup.disabled"
    # Before asking for the password: without authorized code the setup could not be finished.
    if trusted_code(module_id, config_dir, state_dir) is None:
        return "module_setup.untrusted"
    current = status(module_id, config_dir, state_dir)
    if current["root"]:
        # The root side would refuse the rule: said before the password is asked.
        if current["permission"] and not current["connected"]:
            return udev_uaccess.HELPER_REFUSALS[udev_uaccess.HELPER_NOT_CONNECTED]
        try:
            result = runner([sys.executable, "-B", str(SETUP_PROGRAM), "setup", module_id], stdout=2,
                            check=False, timeout=ROOT_TIMEOUT_SECONDS)
        except (OSError, subprocess.SubprocessError):
            return "module_setup.root_failed"
        if result.returncode != 0:
            return ROOT_ERRORS.get(result.returncode, "module_setup.root_failed")
        # It may have been turned off while the password or the packages were being waited for.
        if not enabled(module_id, config_dir):
            return "module_setup.disabled"
    key = finish(module_id, config_dir, state_dir, runner=runner)
    # Turned off while it was being prepared or enabled: that command may have found nothing to stop yet.
    if not enabled(module_id, config_dir):
        return stop(module_id, config_dir, state_dir, runner=runner) or "module_setup.disabled"
    return key


def stop(module_id, config_dir, state_dir, *, runner=subprocess.run):
    """Stop what the setup started, before the module is disabled or removed; "" when there was nothing."""
    entry = recipe(module_id)
    if entry is None or not marked(module_id, state_dir):
        return ""
    # The installed tree may have been changed; what stops the service is the authorized copy, still intact.
    code = setup_copy(module_id, state_dir)
    # Written before the actions: a stop that fails or is interrupted leaves it marked, so it is stopped again
    # later, but no longer done: the setup has to be repeated.
    mark_unfinished(module_id, state_dir, marked(module_id, state_dir).split(" ")[-1])
    if code is None or not all(run_module_action(code, entry, action, runner, timeout=STOP_TIMEOUT_SECONDS)
                               for action in entry["remove"]):
        return "module_setup.stop_failed"
    marker(module_id, state_dir).unlink(missing_ok=True)
    # The copy kept for a removed module has done its job.
    if not os.path.lexists(config_dir / "modules" / module_id):
        discard_snapshots(module_id, state_dir)
    return ""


def message(key):
    return t(key) if key else ""
