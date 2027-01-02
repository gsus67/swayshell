"""Install or remove, as root, the helper of the driver permission step (see udev_uaccess_helper.py).

Run by `scripts/install.sh` (`--driver-permissions`, and `--uninstall` for the way back) as the user:

    udev_helper_setup.py install [--yes]
    udev_helper_setup.py remove [--yes | --check]
    udev_helper_setup.py setup ID

`setup` is run by lib/swayshell/module_setup.py after the person reviewed what a module needs: with one `pkexec`
authentication it installs the helper (only when it is missing or differs) and runs `udev-uaccess --setup ID`.
From a terminal `pkexec` is a direct child, so it can ask for the password there when no graphical agent
runs; without a terminal it goes in a named user unit.

The helper has to be owned by root, so it cannot come from the tarball of the user. This program reads the
two files of the repository once (the helper and its Polkit action), shows their SHA-256 and, after the
person confirms, passes exactly those bytes to a fixed program run with `sudo` (a literal below, never a
script that someone can write). That program gets the bytes on its standard input, checks them against the
SHA-256 it was given, and writes them atomically: root opens no path of the user and never reads a file that
the user could change between the review and the write. Nothing runs when the shell starts.
"""

import os
import re
import signal
import stat
import subprocess
import sys
from contextlib import contextmanager
from hashlib import sha256
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib"))

from swayshell import privileged_unit  # noqa: E402
from swayshell.config import configured_language  # noqa: E402
from swayshell.i18n import confirm, t, using_language  # noqa: E402

SUDO = "/usr/bin/sudo"
PKEXEC = "/usr/bin/pkexec"
PYTHON = "/usr/bin/python3"
HELPER_SOURCE = ROOT / "scripts" / "udev_uaccess_helper.py"
POLICY_SOURCE = ROOT / "config" / "polkit" / "org.swayshell.udev-uaccess.policy"
HELPER_TARGET = "/usr/libexec/swayshell/udev-uaccess"
POLICY_TARGET = "/usr/share/polkit-1/actions/org.swayshell.udev-uaccess.policy"
RULES_DIRECTORY = "/etc/udev/rules.d"
MAX_BYTES = 128 * 1024
SUDO_SECONDS = 600
# The authentication and the package installation of `setup`.
SETUP_SECONDS = 2000
# A closed terminal or a stop by whoever called: by default they end Python without any clean-up.
END_SIGNALS = (signal.SIGTERM, signal.SIGHUP)
# `udev_uaccess.HELPER_INCOMPLETE`: what was done as root is not known.
UNCERTAIN = 10
MODULE_ID = re.compile(r"[a-z][a-z0-9-]{0,63}")
# The names the helper generates (the same pattern as the program that runs as root), and those that an
# unfinished removal set aside.
GENERATED_RULE = re.compile(r"70-swayshell-(?:(?:hidraw|tty)-)?[0-9a-f]{4}-[0-9a-f]{4}\.rules(?:\.removing)?")
# Exit status of "remove --check" when there is nothing of ours to remove.
NOTHING_TO_REMOVE = 3

# This literal is passed to the system interpreter: root never runs or reads a writable script.
ROOT_PROGRAM = r'''
import errno
import hashlib
import os
import re
import signal
import stat
import subprocess
import sys
import tempfile

HELPER = "/usr/libexec/swayshell/udev-uaccess"
POLICY = "/usr/share/polkit-1/actions/org.swayshell.udev-uaccess.policy"
RULES = "/etc/udev/rules.d"
RESTORECON = "/usr/sbin/restorecon"
SELINUX_ENFORCE = "/sys/fs/selinux/enforce"
UDEVADM = "/usr/bin/udevadm"
ENVIRONMENT = {"PATH": "/usr/sbin:/usr/bin", "LC_ALL": "C"}
GENERATED = re.compile(r"70-swayshell-(?:(?:hidraw|tty)-)?([0-9a-f]{4})-([0-9a-f]{4})\.rules(?:\.removing)?")
SYSFS_USB = "/sys/bus/usb/devices"
SYSFS_DEVICES = "/sys/devices/"
DIGEST = re.compile(r"[0-9a-f]{64}")
MODULE_ID = re.compile(r"[a-z][a-z0-9-]{0,63}")
LIMIT = 131072


def run(argv):
    result = subprocess.run(argv, stdin=subprocess.DEVNULL, env=ENVIRONMENT, check=False, timeout=60)
    if result.returncode != 0:
        raise OSError(argv[0] + " failed")


def uses_selinux():
    return os.path.exists(SELINUX_ENFORCE) and os.path.exists(RESTORECON)


def publish(path, data, mode):
    directory = os.path.dirname(path)
    descriptor, temporary = tempfile.mkstemp(prefix=".swayshell-", suffix=".tmp", dir=directory)
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fchown(handle.fileno(), 0, 0)
            os.fchmod(handle.fileno(), mode)
            os.fsync(handle.fileno())
        os.rename(temporary, path)
    except BaseException:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass
        raise


def relabel(path):
    if uses_selinux():
        run([RESTORECON, "--", path])


def install(helper_digest, policy_digest):
    header = sys.stdin.buffer.readline(64)
    sizes = header.split()
    if len(sizes) != 2 or not all(size.isdigit() for size in sizes):
        raise ValueError("header")
    helper_size, policy_size = int(sizes[0]), int(sizes[1])
    if helper_size > LIMIT or policy_size > LIMIT:
        raise ValueError("size")
    body = sys.stdin.buffer.read(helper_size + policy_size + 1)
    if len(body) != helper_size + policy_size:
        raise ValueError("size")
    helper, policy = body[:helper_size], body[helper_size:]
    if (hashlib.sha256(helper).hexdigest() != helper_digest
            or hashlib.sha256(policy).hexdigest() != policy_digest):
        raise ValueError("digest")
    if not helper.startswith(b"#!/usr/bin/python3 -I\n") or not os.path.isdir(os.path.dirname(POLICY)):
        raise ValueError("content")
    os.makedirs(os.path.dirname(HELPER), mode=0o755, exist_ok=True)
    os.chmod(os.path.dirname(HELPER), 0o755)
    # The action first: without it, pkexec would run the helper under the generic action, which keeps the
    # authorization for a while.
    publish(POLICY, policy, 0o644)
    relabel(POLICY)
    # A failure up to the rename leaves the previous helper as it was.
    publish(HELPER, helper, 0o755)
    try:
        relabel(HELPER)
    except (OSError, subprocess.SubprocessError):
        # The new one is already in place: no half-installed helper is left.
        try:
            os.unlink(HELPER)
        except FileNotFoundError:
            pass
        raise


def attribute(directory, name):
    """An attribute of a sysfs entry; None only when it is not there (any more)."""
    try:
        with open(os.path.join(directory, name), "rb") as handle:
            return handle.read(257).decode("utf-8", "replace").strip()
    except OSError as error:
        if error.errno in (errno.ENOENT, errno.ENODEV):
            return None
        raise


def device_paths(vendor, product):
    """The real sysfs paths of the USB devices connected now with those identifiers.

    An empty list means that none is connected, never that sysfs could not be read: that raises OSError."""
    names = sorted(name for name in os.listdir(SYSFS_USB) if ":" not in name)
    if len(names) > 1024:
        raise OSError("too many entries in " + SYSFS_USB)
    found = []
    for name in names:
        directory = os.path.join(SYSFS_USB, name)
        if attribute(directory, "idVendor") != vendor or attribute(directory, "idProduct") != product:
            continue
        try:
            path = os.path.realpath(directory, strict=True)
            if not path.startswith(SYSFS_DEVICES) or not stat.S_ISDIR(os.stat(path).st_mode):
                continue
        except FileNotFoundError:
            continue
        found.append(path)
    return found


def remove():
    """Delete the generated rules, the helper and its action. When the rules cannot be listed nothing is
    deleted; a device that cannot be looked up or triggered afterwards makes the whole removal a failure.

    A rule is first set aside under a name that udev does not read, and deleted only once the devices were
    told: an unfinished removal is still found, and repeating it reloads and triggers again."""
    try:
        names = sorted(os.listdir(RULES))
    except FileNotFoundError:
        names = []
    devices = set()
    aside = set()
    for name in names:
        found = GENERATED.fullmatch(name)
        if found:
            devices.add((found.group(1), found.group(2)))
            path = os.path.join(RULES, name)
            if not name.endswith(".removing"):
                os.rename(path, path + ".removing")
                path += ".removing"
            aside.add(path)
    for path in (HELPER, POLICY):
        try:
            os.unlink(path)
        except FileNotFoundError:
            pass
    try:
        os.rmdir(os.path.dirname(HELPER))
    except OSError:
        pass
    if devices:
        run([UDEVADM, "control", "--reload"])
        # `change` on each connected device and all that hangs from it (hidraw, tty), not only on the device.
        for vendor, product in sorted(devices):
            for path in device_paths(vendor, product):
                run([UDEVADM, "trigger", "--action=change", "--parent-match=" + path])
    for path in sorted(aside):
        os.unlink(path)


def main(argv):
    if os.geteuid() != 0:
        return 1
    os.umask(0o022)
    try:
        if argv[:1] == ["install"] and len(argv) == 3 and all(DIGEST.fullmatch(item) for item in argv[1:]):
            install(argv[1], argv[2])
        elif (argv[:1] == ["setup"] and len(argv) == 4 and all(DIGEST.fullmatch(item) for item in argv[1:3])
                and MODULE_ID.fullmatch(argv[3])):
            install(argv[1], argv[2])
            # El proceso pasa a ser la ayuda recién publicada, que decide qué significa el ID: sin padre que,
            # con Ctrl+C o al vencer un plazo, la mate a media instalación.
            os.execve(HELPER, [HELPER, "--setup", argv[3]], ENVIRONMENT)
        elif argv == ["remove"]:
            # Once started it is not cut: Ctrl+C or a closed terminal would leave the devices with the access.
            previous = [(number, signal.signal(number, signal.SIG_IGN))
                        for number in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)]
            try:
                remove()
            finally:
                for number, handler in previous:
                    signal.signal(number, handler)
        else:
            return 2
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        print("udev helper setup failed: " + str(error), file=sys.stderr)
        return 1
    return 0


sys.exit(main(sys.argv[1:]))
'''


def read_regular(path):
    """The bytes of a regular file of the repository, read once and never through a link."""
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
    with os.fdopen(descriptor, "rb") as handle:
        if not stat.S_ISREG(os.fstat(handle.fileno()).st_mode):
            raise OSError(str(path))
        data = handle.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise OSError(str(path))
    return data


def installed_paths(rules_directory=RULES_DIRECTORY):
    """What of this step is on the system: the helper, its action and the generated rules.

    An empty list means that nothing is there, never that it could not be looked up: that raises OSError."""
    found = []
    for path in (HELPER_TARGET, POLICY_TARGET):
        try:
            os.lstat(path)
        except FileNotFoundError:
            continue
        found.append(path)
    try:
        names = sorted(os.listdir(rules_directory))
    except FileNotFoundError:
        return found
    return found + [os.path.join(rules_directory, name) for name in names
                    if GENERATED_RULE.fullmatch(name)]


def elevate(arguments, payload=b""):
    """Run the fixed program as root with sudo; the payload goes on its standard input.

    `SUDO_SECONDS` is not a hard limit: when the kill of a child that already runs as root is refused,
    `subprocess.run` waits without limit until it ends, and only then this returns 1."""
    try:
        return subprocess.run(  # noqa: S603 - fixed argv, without a shell
            [SUDO, "--", PYTHON, "-I", "-c", ROOT_PROGRAM, *arguments], input=payload, check=False,
            timeout=SUDO_SECONDS).returncode
    except (OSError, subprocess.SubprocessError) as error:
        # Also a timeout whose kill is refused because the child already runs as root.
        print("udev helper setup failed: " + str(error), file=sys.stderr)
        return 1


def is_current(path, data):
    """True when the installed file has exactly those bytes."""
    try:
        return read_regular(path) == data
    except OSError:
        return False


class Ended(BaseException):
    """One of `END_SIGNALS` arrived."""


def ignore_end_signals():
    """So that a second signal does not cut the clean-up."""
    for number in END_SIGNALS:
        signal.signal(number, signal.SIG_IGN)


def raise_ended(number, _frame):
    ignore_end_signals()
    raise Ended(number)


@contextmanager
def end_signals_raise():
    """Turn `END_SIGNALS` into `Ended` inside the block; one that was already ignored stays ignored."""
    previous = {number: signal.getsignal(number) for number in END_SIGNALS}
    try:
        for number, handler in previous.items():
            if handler != signal.SIG_IGN:
                signal.signal(number, raise_ended)
        yield
    finally:
        for number, handler in previous.items():
            signal.signal(number, handler)


@contextmanager
def signals_wait():
    """Hold Ctrl+C and `END_SIGNALS` back until the block ends, and deliver the first one then.

    They are caught, not ignored: what is started inside gets them with their default action."""
    received = []
    previous = {number: signal.getsignal(number) for number in (signal.SIGINT, *END_SIGNALS)}
    try:
        for number, handler in previous.items():
            if handler != signal.SIG_IGN:
                signal.signal(number, lambda number, _frame: received.append(number))
        yield
    finally:
        for number, handler in previous.items():
            signal.signal(number, handler)
        if received:
            signal.raise_signal(received[0])


def has_terminal():
    """True with a controlling terminal, where `pkexec` can ask for the password itself."""
    try:
        descriptor = os.open("/dev/tty", os.O_RDWR | os.O_NOCTTY | os.O_CLOEXEC)
    except OSError:
        return False
    os.close(descriptor)
    return True


def setup(module_id):
    """Run the recipe `module_id` as root with one authentication; returns the status of pkexec.

    With a terminal `pkexec` is a direct child, killed on a timeout or an interruption: a user unit has no
    terminal, so its text agent could not ask for the password there. Without one it goes in a named user
    unit, which is what is stopped, so that no password dialog is left behind.

    The user is refused the kill of a child that already runs as root. Then neither `SETUP_SECONDS` nor
    `END_SIGNALS` cut the wait: `subprocess.run` waits without limit until the root process ends (only the
    limits that the root program puts on its own commands apply), and what it did is then unknown."""
    try:
        helper = read_regular(HELPER_SOURCE)
        policy = read_regular(POLICY_SOURCE)
    except OSError:
        print(t("udev_helper.unreadable"), file=sys.stderr)
        return 1
    if is_current(HELPER_TARGET, helper) and is_current(POLICY_TARGET, policy):
        argv, payload = [PKEXEC, HELPER_TARGET, "--setup", module_id], b""
    else:
        argv = [PKEXEC, PYTHON, "-I", "-c", ROOT_PROGRAM, "setup", sha256(helper).hexdigest(),
                sha256(policy).hexdigest(), module_id]
        payload = b"%d %d\n" % (len(helper), len(policy)) + helper + policy
    if not has_terminal():
        argv = [privileged_unit.SYSTEMD_RUN, "--user", "--wait", "--pipe", "--quiet", "--collect",
                "--expand-environment=no", "--service-type=exec", *privileged_unit.unit_flags(SETUP_SECONDS),
                "--", *argv]
    with end_signals_raise():
        try:
            status = subprocess.run(  # noqa: S603 - fixed argv, without a shell
                argv, input=payload, check=False, timeout=SETUP_SECONDS).returncode
            if status < 0:
                # A signal ended only what was started here: the unit may go on; what was done is unknown.
                stop_unit(argv)
                return UNCERTAIN
            return status
        except Ended:
            stop_unit(argv)
            return UNCERTAIN
        except subprocess.TimeoutExpired as error:
            stop_unit(argv)
            print("udev helper setup failed: " + str(error), file=sys.stderr)
            return UNCERTAIN
        except (OSError, subprocess.SubprocessError) as error:
            stop_unit(argv)
            print("udev helper setup failed: " + str(error), file=sys.stderr)
            # With a context it is the refused kill of a child that already runs as root.
            return 1 if error.__context__ is None else UNCERTAIN
        except BaseException:  # reraises - stop the unit and let the interruption go on.
            stop_unit(argv)
            raise


def stop_unit(argv):
    """Stop the unit of `argv`, if it has one; a failure is only reported."""
    stop = privileged_unit.stop_argv(argv)
    if not stop:
        return
    ignore_end_signals()
    try:
        stopped = subprocess.run(  # noqa: S603 - fixed argv, without a shell
            stop, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            check=False, timeout=privileged_unit.STOP_CLIENT_SECONDS)
    except (OSError, subprocess.SubprocessError) as error:
        privileged_unit.report_stop_failure(stop[-1], type(error).__name__)
        return
    if stopped.returncode not in privileged_unit.STOP_DONE:
        privileged_unit.report_stop_failure(stop[-1], "exit status " + str(stopped.returncode))


def install(*, yes=False):
    try:
        helper = read_regular(HELPER_SOURCE)
        policy = read_regular(POLICY_SOURCE)
    except OSError:
        print(t("udev_helper.unreadable"), file=sys.stderr)
        return 1
    helper_digest = sha256(helper).hexdigest()
    policy_digest = sha256(policy).hexdigest()
    print(t("udev_helper.review", helper=HELPER_TARGET, helper_sha256=helper_digest,
            policy=POLICY_TARGET, policy_sha256=policy_digest))
    if not yes and not confirm("udev_helper.confirm_install"):
        print(t("udev_helper.cancelled"))
        return 1
    payload = b"%d %d\n" % (len(helper), len(policy)) + helper + policy
    if elevate(["install", helper_digest, policy_digest], payload) != 0:
        print(t("udev_helper.install_failed"), file=sys.stderr)
        return 1
    print(t("udev_helper.installed"))
    return 0


def remove(*, yes=False, check=False):
    try:
        found = installed_paths()
    except OSError:
        print(t("udev_helper.state_unreadable"), file=sys.stderr)
        return 1
    if not found:
        return NOTHING_TO_REMOVE if check else 0
    if check:
        return 0
    print(t("udev_helper.remove_review", paths="\n".join(found)))
    if not yes and not confirm("udev_helper.confirm_remove"):
        print(t("udev_helper.cancelled"))
        return 1
    # Ctrl+C here would also kill sudo and give the prompt back while root is still working.
    with signals_wait():
        if elevate(["remove"]) != 0:
            print(t("udev_helper.remove_failed"), file=sys.stderr)
            return 1
        print(t("udev_helper.removed"))
        return 0


def main(argv):
    if len(argv) == 2 and argv[0] == "setup" and MODULE_ID.fullmatch(argv[1]):
        with using_language(configured_language()):
            return setup(argv[1])
    options = [item for item in argv[1:] if item in {"--yes", "--check"}]
    if (not argv or argv[0] not in {"install", "remove"} or len(options) != len(argv) - 1
            or (argv[0] == "install" and "--check" in options)):
        print(t("udev_helper.usage"), file=sys.stderr)
        return 2
    with using_language(configured_language()):
        if argv[0] == "install":
            return install(yes="--yes" in options)
        return remove(yes="--yes" in options, check="--check" in options)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
