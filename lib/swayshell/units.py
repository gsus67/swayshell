"""Keep the installed systemd user units in step with the installed checkout."""

import hashlib
import os
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field
from pathlib import Path

from swayshell.config import ConfigError, xdg_dir
from swayshell.i18n import t
from swayshell.manifest import plain_text

MAIN_UNIT = "swayshell.service"
# The unit of the project before the rename (86c46fac, f5274728): no release shipped it, but a checkout
# of those days installed it. The installer retires it (see scripts/install.sh); it is not refreshed.
LEGACY_UNIT = "sway-bar.service"
# The agent goes first: the main unit starts after it.
UNITS = ("swayshell-polkit.service", MAIN_UNIT)
SYSTEMCTL_TIMEOUT = 30
RESTART_TIMEOUT = 60
# The slowest restart: ask whether each unit runs, reload, try-restart the agent, restart the main unit
# and, when that fails, reload, reset-failed and restart both again. The updater waits longer.
RESTART_BUDGET = 2 * RESTART_TIMEOUT + 8 * SYSTEMCTL_TIMEOUT
# SHA-256 of every version of each unit the project has shipped. An installed file with one of these
# contents was not edited by the user and can be replaced. Add the new one when a unit changes.
SHIPPED = {
    "swayshell-polkit.service": frozenset({
        "8d6ea15754ef0f6488f18e2bda9d2903334e26842a6c74ec722806da97aafcdd",
        "b0f3f1d310edc4833019558882e442a39c1fc2cfacbf4cbc54f9585b37c46ad8",
        "dc926176049eb918b765eec437ca5287b6a4b30f72a27a9b51fbe5152d92b07b",
        "f187b8e5bd234bc91983e5bbdfe4b62c322d24378ca948fa03fa6d47f8b5c3dd",
    }),
    MAIN_UNIT: frozenset({
        "ba7eb4aaf3e8745c3b7a5723cbcf1d8523345c72177ea3f4fdb9d20b6dac8376",
        "de27811a4a11505b51f64d3f013ca3b27898ca9acedcf16b5f044f7390dc6ed6",
        "250f4af515a352c8e491d9db51553b4a8dca314818ffd306faff4af01ae9294e",
        "9475ea8e72e0e2c9b261a4e5957ab054e1ddbca4d6a5d73c4be953e9b9b82f51",
        "af072f18f61f39a470fb95b50267fefdf13fb560e355f046f56d0432151e99ea",
        "5aba269c2eee749bf0c395189e77a48a9d47482886612eff57b5cdccf83463a2",
        "759bbd72c490898b8b0a3cf5df8ab9e22d172192642bca6fad8ac8c39a9f53c3",
        "8833627d193330d613295823d3c6d622998b1ebe8704acba2880b1df22f8167e",
        "c9c9c204d8801f73e5af5051befd924cf096267f57dd938e13d0a20d028a1f4b",
    }),
    LEGACY_UNIT: frozenset({
        "a66fd35cf038e9ca1baed52e531e0db7e8bf5a773af8b7571dd2cb88ba6f1c12",
        "60ce8b21248cd9db01f283b689ef17bc17f67dde7aa216faa2c58a190464305b",
    }),
}


class SystemctlError(ConfigError):
    """A systemctl step failed. An interruption by a signal is never one of these."""


@dataclass
class Refresh:
    installed: bool = False
    # Previous content and mode of each replaced unit, to undo the change.
    changed: dict = field(default_factory=dict)
    # Units left as they are, each with the message that says why.
    kept: list = field(default_factory=list)
    # Installed agents, masked ones apart: they run code of the checkout and restart with it.
    agents: list = field(default_factory=list)
    # Replaced units that were running, which have to run again if that is undone.
    running: list = field(default_factory=list)


def shipped(name, path, abandoned=None):
    """True when path is a regular file holding an unedited project version of the unit.

    abandoned adds the hashes of a version this process may not know about.
    """
    try:
        if path.is_symlink() or not path.is_file():
            return False
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return False
    return digest in SHIPPED.get(name, ()) or digest == (abandoned or {}).get(name)


def source_hashes(root):
    """SHA-256 of the units a checkout ships. To be read before leaving that version."""
    hashes = {}
    for name in UNITS:
        path = root / "systemd" / name
        with suppress(OSError):
            if not path.is_symlink() and path.is_file():
                hashes[name] = hashlib.sha256(path.read_bytes()).hexdigest()
    return hashes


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


def refresh_unit(root, name, state, abandoned=None):
    """Replace one outdated installed unit, recording in state what was done."""
    path, source = unit_dir() / name, root / "systemd" / name
    # Only units that are already installed; an older checkout may not ship all of them.
    # A linked source counts as not shipped, as in source_hashes().
    if not (path.exists() or path.is_symlink()) or source.is_symlink() or not source.is_file():
        return
    state.installed = True
    # Also with an edited or linked unit, but not a masked one (/dev/null or an empty file).
    if name != MAIN_UNIT and path.is_file() and path.stat().st_size:
        state.agents.append(name)
    # A link, a link to /dev/null or an empty file: the last two are masked units for systemd.
    previous = b"" if path.is_symlink() or not path.is_file() else path.read_bytes()
    if not previous:
        state.kept.append(("cli.unit_linked", path, source))
        return
    current = source.read_bytes()
    if previous != current and not shipped(name, path, abandoned):
        state.kept.append(("cli.unit_kept", path, source))
        return
    if previous == current:
        return
    mode = stat.S_IMODE(path.stat().st_mode)
    # Recorded first: an interruption right after the replacement must still be undone.
    state.changed[name] = (previous, mode)
    try:
        replace(path, current, mode)
    except OSError:
        del state.changed[name]
        raise


def refresh(root, state):
    """Replace the outdated installed units."""
    if installed_from(root):
        for name in UNITS:
            refresh_unit(root, name, state)


def report_kept(state):
    for message, path, source in state.kept:
        print(t(message, unit=path, source=source), file=sys.stderr)


def systemctl(*args):
    executable = shutil.which("systemctl")
    if executable is None:
        raise SystemctlError(t("cli.systemctl_unavailable"))
    # Restarting the main unit (to undo a failed refresh) takes as long as any other restart of it.
    restarts = (("restart", MAIN_UNIT), ("try-restart", MAIN_UNIT))
    timeout = RESTART_TIMEOUT if args in restarts else SYSTEMCTL_TIMEOUT
    try:
        result = subprocess.run(  # noqa: S603 - executable resolved on PATH, fixed actions and unit names
            [executable, "--user", *args], check=False, stdin=subprocess.DEVNULL,
            capture_output=True, text=True, timeout=timeout,
        )
    except (OSError, subprocess.SubprocessError) as error:
        raise SystemctlError(t("cli.units_systemctl_failed", command=" ".join(args))) from error
    if result.returncode:
        detail = plain_text(" ".join((result.stderr or "").split()), 300)
        message = t("cli.units_systemctl_failed", command=" ".join(args))
        raise SystemctlError(f"{message} {detail}".rstrip())


def holds(query, name):
    """True when `systemctl <query>` (is-active, is-failed) says so about the unit."""
    try:
        systemctl(query, "--quiet", name)
    except SystemctlError:
        return False
    return True


def active(name):
    return holds("is-active", name)


@contextmanager
def recovery_guard():
    """Ignore termination requests until what is being put back is complete."""
    previous = {}
    try:
        for signum in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT):
            # SIG_IGN survives exec, protecting Git, systemctl and the restarted CLI too.
            previous[signum] = signal.signal(signum, signal.SIG_IGN)
        yield
    finally:
        for signum, handler in previous.items():
            signal.signal(signum, handler)


def revert(state):
    """Best effort: the failure that leads here is the one to report."""
    directory = unit_dir()
    with recovery_guard():
        for name, (previous, mode) in state.changed.items():
            try:
                replace(directory / name, previous, mode)
            except OSError:
                print(t("cli.units_revert_failed", unit=directory / name), file=sys.stderr)
        # Each step on its own: a failed reload must not leave the agent stopped.
        try:
            systemctl("daemon-reload")
        except ConfigError as error:
            print(error, file=sys.stderr)
        for name in state.changed:
            # A version that failed to start may have hit the start limit. systemd refuses
            # this for a unit it has not loaded, which has nothing to reset.
            with suppress(ConfigError):
                systemctl("reset-failed", name)
            # After that try-restart would leave stopped a unit that had been running.
            try:
                systemctl("restart" if name in state.running else "try-restart", name)
            except ConfigError as error:
                print(error, file=sys.stderr)


@contextmanager
def refreshed(root):
    """Refresh the installed units, reload systemd and restart the agent.

    The main unit is left for the caller to restart inside the block, which runs even when a unit
    cannot be written or systemctl fails before it: that failure is raised afterwards. If anything
    fails, the previous units come back.
    """
    state, failures = Refresh(), []
    try:
        try:
            refresh(root, state)
        except OSError:
            failures.append(t("cli.units_refresh_failed", path=unit_dir()))
        report_kept(state)
        if state.installed:
            # Asked before anything restarts, also about the main unit, which the caller restarts.
            state.running = [name for name in state.changed if active(name)]
            # The reload also with nothing to replace: an earlier run may have stopped before it.
            # The restart also with the agent's unit unchanged: it runs code of the checkout.
            for args in (("daemon-reload",), *(("try-restart", name) for name in state.agents)):
                try:
                    systemctl(*args)
                except SystemctlError as error:
                    failures.append(str(error))
        try:
            yield state
        except BaseException:  # reraises - print the pending failures, then let the failure or stop go on.
            for failure in failures:
                print(failure, file=sys.stderr)
            raise
        if failures:
            raise ConfigError(" ".join(failures))
    except BaseException:  # reraises - undo the changed units, then let the failure or stop go on.
        if state.changed:
            try:
                revert(state)
            except (KeyboardInterrupt, ConfigError):
                # A signal cut in before the guard of the undo was up; revert() raises neither.
                revert(state)
        raise
    for name in state.changed:
        print(t("cli.unit_updated", unit=name))


def restore(root, abandoned):
    """Bring the installed units back to a restored checkout and restart the agent.

    abandoned maps each unit to its hash in the version being left, which this process may not know.
    Unlike refreshed(), a failure undoes nothing: the previous units belong to that version. Every
    step is tried and the failures are raised together. The caller restarts the main unit next.
    """
    state, failures = Refresh(), []
    if installed_from(root):
        for name in UNITS:
            try:
                refresh_unit(root, name, state, abandoned)
            except OSError:
                failures.append(t("cli.units_refresh_failed", path=unit_dir() / name))
    # A checkout with this module reports them itself in the restart that follows.
    if not (root / "lib/swayshell/units.py").is_file():
        report_kept(state)
    if state.installed:
        try:
            systemctl("daemon-reload")
        except ConfigError as error:
            failures.append(str(error))
        # Any of them may have hit the start limit in the abandoned version.
        for name in state.agents:
            # Asked first: the reset leaves a failed unit inactive, which try-restart does not start.
            verb = "restart" if active(name) or holds("is-failed", name) else "try-restart"
            with suppress(ConfigError):
                systemctl("reset-failed", name)
            try:
                systemctl(verb, name)
            except ConfigError as error:
                failures.append(str(error))
        with suppress(ConfigError):
            systemctl("reset-failed", MAIN_UNIT)
    for name in state.changed:
        print(t("cli.unit_updated", unit=name))
    if failures:
        raise ConfigError(" ".join(failures))
