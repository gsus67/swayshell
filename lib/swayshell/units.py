"""Keep the installed systemd user units in step with the installed checkout."""

from contextlib import contextmanager, suppress
from dataclasses import dataclass, field
import hashlib
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile

from swayshell.config import ConfigError, xdg_dir
from swayshell.i18n import t
from swayshell.manifest import plain_text


MAIN_UNIT = "swayshell.service"
# The agent goes first: the main unit starts after it.
UNITS = ("swayshell-polkit.service", MAIN_UNIT)
# SHA-256 of every version of each unit the project has shipped. An installed file with one of these
# contents was not edited by the user and can be replaced. Add the new one when a unit changes.
SHIPPED = {
    "swayshell-polkit.service": frozenset({
        "8d6ea15754ef0f6488f18e2bda9d2903334e26842a6c74ec722806da97aafcdd",
        "b0f3f1d310edc4833019558882e442a39c1fc2cfacbf4cbc54f9585b37c46ad8",
    }),
    MAIN_UNIT: frozenset({
        "ba7eb4aaf3e8745c3b7a5723cbcf1d8523345c72177ea3f4fdb9d20b6dac8376",
        "de27811a4a11505b51f64d3f013ca3b27898ca9acedcf16b5f044f7390dc6ed6",
        "250f4af515a352c8e491d9db51553b4a8dca314818ffd306faff4af01ae9294e",
        "9475ea8e72e0e2c9b261a4e5957ab054e1ddbca4d6a5d73c4be953e9b9b82f51",
        "af072f18f61f39a470fb95b50267fefdf13fb560e355f046f56d0432151e99ea",
        "5aba269c2eee749bf0c395189e77a48a9d47482886612eff57b5cdccf83463a2",
    }),
}


@dataclass
class Refresh:
    installed: bool = False
    # Previous content of each replaced unit, to undo the change.
    changed: dict = field(default_factory=dict)
    # Units left as they are because their content is not one the project shipped.
    kept: list = field(default_factory=list)


def shipped(name, path):
    """True when path is a regular file holding an unedited project version of the unit."""
    try:
        if path.is_symlink() or not path.is_file():
            return False
        return hashlib.sha256(path.read_bytes()).hexdigest() in SHIPPED.get(name, ())
    except OSError:
        return False


def unit_dir():
    return xdg_dir("XDG_CONFIG_HOME", ".config").parent / "systemd/user"


def installed_from(root):
    """True when the units of this session run the code of this checkout."""
    try:
        return (xdg_dir("XDG_CONFIG_HOME", ".config") / "app").resolve(strict=True) == root.resolve(strict=True)
    except (OSError, RuntimeError):
        return False


def replace(path, data, mode):
    descriptor, temporary = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(data)
            os.fchmod(stream.fileno(), mode)
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


def refresh(root, state):
    """Replace the outdated installed units, recording in state what was done."""
    if not installed_from(root):
        return
    directory = unit_dir()
    for name in UNITS:
        path, source = directory / name, root / "systemd" / name
        # Only units that are already installed; an older checkout may not ship all of them.
        if not (path.exists() or path.is_symlink()) or not source.is_file():
            continue
        state.installed = True
        if path.is_symlink() or not path.is_file():
            state.kept.append((path, source))
            continue
        previous, current = path.read_bytes(), source.read_bytes()
        if previous == current:
            continue
        if not shipped(name, path):
            state.kept.append((path, source))
            continue
        mode = stat.S_IMODE(path.stat().st_mode)
        replace(path, current, mode)
        state.changed[name] = previous


def systemctl(*args):
    executable = shutil.which("systemctl")
    if executable is None:
        raise ConfigError(t("cli.systemctl_unavailable"))
    try:
        result = subprocess.run(  # noqa: S603 - executable resolved on PATH, fixed actions and unit names
            [executable, "--user", *args], check=False, stdin=subprocess.DEVNULL,
            capture_output=True, text=True, timeout=30,
        )
    except (OSError, subprocess.SubprocessError) as error:
        raise ConfigError(t("cli.units_systemctl_failed", command=" ".join(args))) from error
    if result.returncode:
        detail = plain_text(" ".join((result.stderr or "").split()), 300)
        message = t("cli.units_systemctl_failed", command=" ".join(args))
        raise ConfigError(f"{message} {detail}".rstrip())


def restart_changed(changed):
    for name in UNITS:
        if name != MAIN_UNIT and name in changed:
            systemctl("try-restart", name)


def revert(changed):
    """Best effort: the failure that leads here is the one to report."""
    directory = unit_dir()
    for name, previous in changed.items():
        try:
            path = directory / name
            replace(path, previous, stat.S_IMODE(path.stat().st_mode))
        except OSError:
            print(t("cli.units_revert_failed", unit=directory / name), file=sys.stderr)
    try:
        systemctl("daemon-reload")
        for name in changed:
            # A version that failed to start may have hit the start limit. systemd refuses this
            # for a unit it has not loaded, which has nothing to reset.
            if name != MAIN_UNIT:
                with suppress(ConfigError):
                    systemctl("reset-failed", name)
        restart_changed(changed)
    except ConfigError as error:
        print(error, file=sys.stderr)


@contextmanager
def refreshed(root):
    """Refresh the installed units, reload systemd and restart the changed agent.

    The main unit is left for the caller to restart inside the block. If the block or any step
    fails, the previous units come back.
    """
    state = Refresh()
    try:
        try:
            refresh(root, state)
        except OSError as error:
            raise ConfigError(t("cli.units_refresh_failed", path=unit_dir())) from error
        for path, source in state.kept:
            print(t("cli.unit_kept", unit=path, source=source), file=sys.stderr)
        if state.installed:
            # Also with nothing to replace: an earlier run may have stopped before reloading.
            systemctl("daemon-reload")
            restart_changed(state.changed)
        yield state
    except BaseException:
        if state.changed:
            revert(state.changed)
        raise
    for name in state.changed:
        print(t("cli.unit_updated", unit=name))
