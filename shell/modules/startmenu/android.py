"""Android applications with Waydroid: install, update, open .apk files and remove.

Nothing here runs at startup: the menu only reads which files exist, and every command follows an
action of the person. maintenance.py lends the helpers that elevate and list packages (Host).
"""

import configparser
import glob
import os
import re
import shutil
import stat
import subprocess
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import android_handler
from launch import SESSION_VARIABLES
from swayshell import task_progress
from swayshell.config import ConfigError
from swayshell.i18n import confirm, discard_typed_input, t, window_prompt

SUDO = "/usr/bin/sudo"
ENV = "/usr/bin/env"
RM = "/usr/bin/rm"
SYSTEMD_RUN = "/usr/bin/systemd-run"
WAYDROID = "/usr/bin/waydroid"
# The only source of the Android images (AGENTS.md, rule 1). The Fedora package ships these empty.
SYSTEM_CHANNEL = "https://ota.waydro.id/system"
VENDOR_CHANNEL = "https://ota.waydro.id/vendor"
CHANNEL_ROOT = "https://ota.waydro.id/"

STATE = Path("/var/lib/waydroid")
# Download sizes of the images, to tell the person before they accept.
DOWNLOAD_SIZES = {"": "1,04 GB", "gapps": "1,38 GB"}
SYSTEM_TYPES = {"": "VANILLA", "gapps": "GAPPS"}
FREE_BYTES_NEEDED = 6 * 10**9

ACTIONS = ("install-android", "update-android", "remove-android", "install-apk")
PROGRESS = re.compile(r"\[Downloading\]\s*([0-9]+(?:\.[0-9]+)?)\s*MB\s*/\s*([0-9]+(?:\.[0-9]+)?)\s*MB")
PACKAGE_LINE = re.compile(r"^\s*packageName:\s*(\S+)\s*$", re.MULTILINE)
SESSION_TIMEOUT = 180


@dataclass
class Host:
    """What maintenance.py lends: how to elevate, which packages, and how to report."""

    elevate: Callable  # the command as the window or the terminal runs it
    held: Callable  # context manager: Ctrl-C waits for the command to end
    install_command: Callable  # argv that installs the waydroid package, or None
    removal_command: Callable  # argv that removes it, or None
    preview: Callable  # what a removal would take with it
    say: Callable  # a reason why nothing was done


def images():
    return all((STATE / "images" / name).is_file() for name in ("system.img", "vendor.img"))


def installed():
    """Ready to use: the images are there and the .apk files open with us."""
    return images() and android_handler.registered()


def data_directory():
    base = os.environ.get("XDG_DATA_HOME", "")
    return Path(base if os.path.isabs(base) else Path.home() / ".local/share") / "waydroid"


def state():
    """Read from files only, for the menu."""
    return {
        "installed": installed(),
        "present": (os.path.isfile(WAYDROID) or STATE.is_dir() or data_directory().is_dir()
                    or android_handler.registered()),
    }


def blocker():
    """The message key of what prevents running Android on this computer, or ""."""
    filesystems = Path("/proc/filesystems").read_text(encoding="utf-8").split()
    if "binder" not in filesystems:
        return "startmenu.android_no_binder"
    flags = next((line.partition(":")[2].split() for line in
                  Path("/proc/cpuinfo").read_text(encoding="utf-8", errors="replace").splitlines()
                  if line.startswith("flags")), [])
    if "ssse3" not in flags:
        return "startmenu.android_no_ssse3"
    if not images() and shutil.disk_usage("/var/lib").free < FREE_BYTES_NEEDED:
        return "startmenu.android_no_space"
    return ""


def only_nvidia():
    """Whether the sole graphics driver is NVIDIA's: Android then draws with the processor."""
    drivers = {os.path.basename(os.path.realpath(path))
               for path in glob.glob("/sys/class/drm/card*/device/driver")}
    return drivers == {"nvidia"}


def init_command(variant):
    # An install that was cut leaves the configuration behind: Waydroid then needs -f to download again.
    force = ["-f"] if (STATE / "waydroid.cfg").is_file() else []
    return [SUDO, "--", ENV, "PYTHONUNBUFFERED=1", WAYDROID, "init", *force,
            "-c", SYSTEM_CHANNEL, "-v", VENDOR_CHANNEL, "-s", SYSTEM_TYPES[variant]]


def upgrade_command():
    return [SUDO, "--", ENV, "PYTHONUNBUFFERED=1", WAYDROID, "upgrade"]


def official_channels():
    """Whether an update would download from the approved site: Waydroid uses what it stored."""
    parser = configparser.ConfigParser(interpolation=None)
    try:
        parser.read_string((STATE / "waydroid.cfg").read_text(encoding="utf-8"))
        channels = [parser["waydroid"][key] for key in ("system_ota", "vendor_ota")]
    except (OSError, UnicodeError, KeyError, configparser.Error):
        return False
    return all(channel.startswith(CHANNEL_ROOT) for channel in channels)


class Progress:
    """Turns the download lines of Waydroid into the bar of the window; the rest is printed."""

    def __init__(self, directory):
        self.directory = directory
        self.pending = ""
        self.total = None
        self.part = 0
        self.shown = None

    def feed(self, text):
        *lines, self.pending = re.split(r"[\r\n]+", self.pending + text)
        for line in lines:
            self.line(line)

    def finish(self):
        self.line(self.pending)
        self.pending = ""
        self.publish(percent=-1)

    def line(self, line):
        match = PROGRESS.search(line)
        if not match:
            if line.strip():
                print(line, flush=True)
            return
        done, total = float(match[1]), float(match[2])
        if total <= 0:
            return
        if total != self.total:
            self.total, self.part = total, self.part + 1
        percent = min(100, int(done * 100 / total))
        if (self.part, percent) != self.shown:
            self.shown = self.part, percent
            self.publish(percent=percent, status=t("startmenu.android_downloading", part=min(self.part, 2)))

    def publish(self, **fields):
        try:
            task_progress.update(self.directory, **fields)
        except (OSError, ConfigError):
            pass  # The bar is a courtesy: the download goes on without it.


def download(host, command):
    """Run the elevated download, with its percentage in the window."""
    runnable = host.elevate(command)
    directory = task_progress.active()
    with host.held():
        if directory is None:
            return subprocess.run(runnable, check=False).returncode  # noqa: S603 - fixed command
        progress = Progress(directory)
        with subprocess.Popen(runnable, stdout=subprocess.PIPE,  # noqa: S603 - fixed command
                              stderr=subprocess.STDOUT) as process:
            while chunk := process.stdout.read1(4096):
                progress.feed(chunk.decode("utf-8", errors="replace"))
        progress.finish()
        return process.returncode


def output(*args, timeout=30):
    """What a waydroid command of the person says, or "" if it fails."""
    try:
        result = subprocess.run([WAYDROID, *args], check=False, capture_output=True, text=True,  # noqa: S603
                                errors="replace", timeout=timeout, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        return ""
    return result.stdout if result.returncode == 0 else ""


def session_running():
    return bool(re.search(r"^Session:\s*RUNNING\s*$", output("status"), re.MULTILINE))


def stop_session():
    output("session", "stop", timeout=60)


def wait_until(ready, timeout=SESSION_TIMEOUT):
    """Waits, only after an action of the person, for Android to answer."""
    deadline = time.monotonic() + timeout
    while not ready():
        if time.monotonic() >= deadline:
            return False
        time.sleep(2)
    return True


def session_command():
    setenv = [f"--setenv={name}={os.environ[name]}" for name in SESSION_VARIABLES if name in os.environ]
    # A unit of its own: the session outlives the window and the shell service.
    return [SYSTEMD_RUN, "--user", "--collect", "--quiet", "--expand-environment=no", *setenv,
            "--", WAYDROID, "session", "start"]


def start_session():
    if not session_running():
        started = subprocess.run(session_command(), check=False, timeout=30,  # noqa: S603 - fixed command
                                 stdin=subprocess.DEVNULL)
        if started.returncode:
            return False
    return wait_until(lambda: output("prop", "get", "sys.boot_completed").strip() == "1")


def configure_session():
    """Each Android application in its own window; Android reads the property when it starts."""
    if not start_session():
        return False
    output("prop", "set", "persist.waydroid.multi_windows", "true")
    if output("prop", "get", "persist.waydroid.multi_windows").strip() != "true":
        return False
    stop_session()
    return start_session()


def run_elevated(host, command):
    with host.held():
        return subprocess.run(host.elevate(command), check=False).returncode  # noqa: S603 - fixed command


def install(variant, host):
    if problem := blocker():
        host.say(problem)
        return 1
    package = None
    if not os.path.isfile(WAYDROID) and (package := host.install_command()) is None:
        host.say("startmenu.maintenance_unavailable")
        return 1
    download_needed = not images()
    with task_progress.copied_output() as shown:
        if download_needed:
            print(t("startmenu.android_source", size=DOWNLOAD_SIZES[variant]))
            print(t("startmenu.android_variant_gapps" if variant else "startmenu.android_variant_vanilla"))
        for command in (package, init_command(variant) if download_needed else None):
            if command:
                print(t("startmenu.terminal_command", command=" ".join(command)))
        print(t("startmenu.android_firewall"))
        print(t("startmenu.android_arm"))
        if only_nvidia():
            print(t("startmenu.android_nvidia"))
    if not confirm("startmenu.android_install_confirm", review=shown.getvalue()):
        return None
    if package and (result := run_elevated(host, package)):
        return result
    if download_needed:
        task_progress.status(t("startmenu.android_preparing"))
        if result := download(host, init_command(variant)):
            return result
        # Waydroid can report success without having written the images.
        if not images():
            host.say("startmenu.android_no_images")
            return 1
    task_progress.status(t("startmenu.android_starting"))
    if not configure_session():
        host.say("startmenu.android_session_failed")
        return 1
    android_handler.configure()
    task_progress.note(t("startmenu.android_ready"))
    print(t("startmenu.android_ready"))
    return 0


def update(host):
    if not installed() or not os.path.isfile(WAYDROID):
        host.say("startmenu.android_apk_not_installed")
        return 1
    if not official_channels():
        host.say("startmenu.android_other_source")
        return 1
    command = upgrade_command()
    with task_progress.copied_output() as shown:
        print(t("startmenu.android_update_source"))
        print(t("startmenu.terminal_command", command=" ".join(command)))
    if not confirm("startmenu.android_update_confirm", review=shown.getvalue()):
        return None
    stop_session()
    if result := download(host, command):
        return result
    if not images():
        host.say("startmenu.android_no_images")
        return 1
    task_progress.note(t("startmenu.android_updated"))
    print(t("startmenu.android_updated"))
    return 0


def install_apk(value, host):
    try:
        package = android_handler.inspect(value)
    except android_handler.ApkError as error:
        host.say(error.key)
        return 1
    if not installed() or not os.path.isfile(WAYDROID):
        host.say("startmenu.android_apk_not_installed")
        return 1
    name = "".join(char for char in os.path.basename(value) if char.isprintable())
    if not confirm("startmenu.android_apk_confirm", name=name, review=value):
        return None
    task_progress.status(t("startmenu.android_starting"))
    if not start_session():
        host.say("startmenu.android_session_failed")
        return 1
    output("app", "install", value, timeout=300)
    # Waydroid does not report a failed installation: the list of applications does.
    if not wait_until(lambda: package in PACKAGE_LINE.findall(output("app", "list")), timeout=60):
        host.say("startmenu.android_apk_failed")
        return 1
    task_progress.note(t("startmenu.android_apk_installed", name=name))
    print(t("startmenu.android_apk_installed", name=name))
    return 0


def remove_launchers():
    """The menu entries that Waydroid wrote for Android applications, and only those."""
    for path in (data_directory().parent / "applications").glob("waydroid.*.desktop"):
        try:
            if not stat.S_ISREG(os.lstat(path).st_mode):
                continue
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if re.search(rf"^Exec=(?:{WAYDROID}|waydroid) app ", text, re.MULTILINE):
            path.unlink(missing_ok=True)


def delete_data_accepted():
    """Its own question, and only an explicit yes deletes: Enter alone keeps the data."""
    if (task := task_progress.active()) is not None:
        accepted = task_progress.ask(window_prompt("startmenu.android_data_confirm")) is True
        if not accepted:
            # Keeping the data does not cancel the task: Waydroid is already removed.
            task_progress.update(task, declined=False)
        return accepted
    if sys.stdin is None or not sys.stdin.isatty():
        return False
    discard_typed_input()
    try:
        answer = input(t("startmenu.android_data_confirm") + " ").strip().casefold()
    except (EOFError, KeyboardInterrupt):
        return False
    return answer in {"s", "si", "sí", "y", "yes"}


def data_command():
    paths = []
    for path in (STATE, data_directory()):
        # A link is left alone: root must not follow it to somewhere else.
        if path.is_dir() and not path.is_symlink():
            paths.append(str(path))
    return [SUDO, "--", RM, "-rf", "--one-file-system", "--", *paths] if paths else None


def remove(host):
    package = host.removal_command() if os.path.isfile(WAYDROID) else None
    if os.path.isfile(WAYDROID) and package is None:
        host.say("startmenu.maintenance_unavailable")
        return 1
    with task_progress.copied_output() as shown:
        if package:
            print(t("startmenu.terminal_command", command=" ".join(package)))
            if task_progress.active() is not None:
                print(host.preview([package]))
    if not confirm("startmenu.android_remove_confirm", review=shown.getvalue()):
        return None
    if package:
        stop_session()
        if result := run_elevated(host, package):
            return result
    remove_launchers()
    android_handler.uninstall()
    if (command := data_command()) is not None and delete_data_accepted():
        if result := run_elevated(host, command):
            return result
    elif command is not None:
        print(t("startmenu.android_data_kept"))
    task_progress.note(t("startmenu.android_removed"))
    return 0


def run(action, value, host):
    """One action of the menu; None when the person says no."""
    if action == "install-android" and value in SYSTEM_TYPES:
        return install(value, host)
    if action == "install-apk" and value:
        return install_apk(value, host)
    if value:
        return 2
    if action == "update-android":
        return update(host)
    if action == "remove-android":
        return remove(host)
    return 2
