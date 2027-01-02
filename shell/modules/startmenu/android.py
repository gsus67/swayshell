"""Android applications with Waydroid: install, update, open .apk files and remove.

Nothing here runs at startup: the menu only reads which files exist, and every command follows an
action of the person. maintenance.py lends the helpers that elevate and list packages (Host).
"""

import configparser
import glob
import os
import platform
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
import cleanup
from swayshell import task_progress
from swayshell.config import ConfigError
from swayshell.i18n import confirm, discard_typed_input, t, window_prompt

SUDO = "/usr/bin/sudo"
ENV = "/usr/bin/env"
RM = "/usr/bin/rm"
SYSTEMD_RUN = "/usr/bin/systemd-run"
SYSTEMCTL = "/usr/bin/systemctl"
PYTHON = "/usr/bin/python3"
WAYDROID = "/usr/bin/waydroid"
# The only source of the Android images (AGENTS.md, rule 1). The Fedora package ships these empty.
SYSTEM_CHANNEL = "https://ota.waydro.id/system"
VENDOR_CHANNEL = "https://ota.waydro.id/vendor"
CHANNEL_ROOT = "https://ota.waydro.id/"

STATE = Path("/var/lib/waydroid")
# Download sizes of the images, to tell the person before they accept, written as their language does.
DOWNLOAD_SIZES = {"": "startmenu.android_size_vanilla", "gapps": "startmenu.android_size_gapps"}
SYSTEM_TYPES = {"": "VANILLA", "gapps": "GAPPS"}
FREE_BYTES_NEEDED = 6 * 10**9

ACTIONS = ("install-android", "update-android", "remove-android", "install-apk")
PROGRESS = re.compile(r"\[Downloading\]\s*([0-9]+(?:\.[0-9]+)?)\s*MB\s*/\s*([0-9]+(?:\.[0-9]+)?)\s*MB")
PACKAGE_LINE = re.compile(r"^\s*packageName:\s*(\S+)\s*$", re.MULTILINE)
SESSION_TIMEOUT = 180
CONTAINER_UNIT = "waydroid-container.service"
# What systemctl stop answers for a unit that does not exist: there is nothing to stop.
UNIT_NOT_LOADED = 5
# A session that is still closing keeps its D-Bus name and makes a new one leave: it is started again.
RELAUNCH_SECONDS = 10
UPDATER_OFF = "waydroid.updater.disabled"
# Runs as root. Turns off the updater inside Android (rule 3) in the properties Waydroid applies. With
# image paths, they are of no use: they go, and what Waydroid noted of their download too.
PREPARE_SCRIPT = """
import configparser, os, sys, tempfile
path, stale = sys.argv[1], sys.argv[2:]
config = configparser.ConfigParser(interpolation=None)
try:
    config.read(path, encoding="utf-8")
except (configparser.Error, UnicodeError):
    config = configparser.ConfigParser(interpolation=None)  # It cannot be parsed: written again.
if stale:
    config.remove_section("waydroid")
    for image in stale:
        if os.path.lexists(image):
            os.remove(image)
if not config.has_section("properties"):
    config.add_section("properties")
config.set("properties", "waydroid.updater.disabled", "true")
os.umask(0o022)
os.makedirs(os.path.dirname(path), exist_ok=True)
descriptor, temporary = tempfile.mkstemp(dir=os.path.dirname(path))
with os.fdopen(descriptor, "w", encoding="utf-8") as output:
    config.write(output)
os.chmod(temporary, 0o644)
os.replace(temporary, path)
"""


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
    return os.path.isfile(WAYDROID) and images() and android_handler.registered()


def data_directory():
    base = os.environ.get("XDG_DATA_HOME", "")
    return Path(base if os.path.isabs(base) else Path.home() / ".local/share") / "waydroid"


def state():
    """Read from files only, for the menu."""
    return {
        "installed": installed(),
        "updatable": official_channels(),  # update() refuses images from another source
        "present": os.path.isfile(WAYDROID) or bool(own_data_paths()) or android_handler.registered(),
    }


def blocker():
    """The message key of what prevents running Android on this computer, or ""."""
    if platform.machine() != "x86_64":
        return "startmenu.android_arch"
    filesystems = Path("/proc/filesystems").read_text(encoding="utf-8").split()
    if "binder" not in filesystems:
        return "startmenu.android_no_binder"
    flags = next((line.partition(":")[2].split() for line in
                  Path("/proc/cpuinfo").read_text(encoding="utf-8", errors="replace").splitlines()
                  if line.startswith("flags")), [])
    if "ssse3" not in flags:
        return "startmenu.android_no_ssse3"
    return ""


def only_nvidia():
    """Whether the sole graphics driver is NVIDIA's: Android then draws with the processor."""
    drivers = {os.path.basename(os.path.realpath(path))
               for path in glob.glob("/sys/class/drm/card*/device/driver")}
    return drivers == {"nvidia"}


def init_command(variant):
    # The configuration is written before (and an install that was cut leaves it): without -f, Waydroid
    # may take Android for installed and download nothing.
    return [SUDO, "--", ENV, "PYTHONUNBUFFERED=1", WAYDROID, "init", "-f",
            "-c", SYSTEM_CHANNEL, "-v", VENDOR_CHANNEL, "-s", SYSTEM_TYPES[variant]]


def upgrade_command():
    return [SUDO, "--", ENV, "PYTHONUNBUFFERED=1", WAYDROID, "upgrade"]


def regenerate_command():
    """Waydroid writes again what Android reads at startup, without downloading."""
    return [SUDO, "--", WAYDROID, "upgrade", "--offline"]


def prepare_command(stale=()):
    return [SUDO, "--", PYTHON, "-I", "-c", PREPARE_SCRIPT, str(STATE / "waydroid.cfg"), *stale]


def show_preparation(stale=()):
    """Say and show what runs as root in prepare_command(), with its program left out."""
    command = prepare_command(stale)
    command[command.index(PREPARE_SCRIPT)] = "…"
    print(t("startmenu.android_prepare", path=STATE / "waydroid.cfg"))
    if any(os.path.lexists(image) for image in stale):
        print(t("startmenu.android_delete_images"))
    print(t("startmenu.terminal_command", command=" ".join(command)))


def configuration():
    """waydroid.cfg, or None if it cannot be read."""
    parser = configparser.ConfigParser(interpolation=None)
    try:
        parser.read_string((STATE / "waydroid.cfg").read_text(encoding="utf-8"))
    except (OSError, UnicodeError, configparser.Error):
        return None
    return parser


def channels():
    """The addresses Waydroid stored for the two images, or () if they are not there."""
    parser = configuration()
    try:
        return tuple(parser["waydroid"][key] for key in ("system_ota", "vendor_ota")) if parser else ()
    except KeyError:
        return ()


def official_channels():
    """Whether an update would download from the approved site: Waydroid uses what it stored."""
    stored = channels()
    return bool(stored) and all(channel.startswith(CHANNEL_ROOT) for channel in stored)


def download_cut():
    """A download from our channels that did not end: Waydroid notes each date only once it extracted."""
    if not official_channels():
        return False
    parser = configuration()
    return any(parser.get("waydroid", key, fallback="0") == "0" for key in ("system_datetime", "vendor_datetime"))


def stored_type():
    """The variant of the images of the approved site: VANILLA, GAPPS, or "" if it is not known."""
    if not official_channels():
        return ""
    name = channels()[0].rsplit("/", 1)[-1].removesuffix(".json")
    return name if name in SYSTEM_TYPES.values() else ""


def image_dates():
    """The dates Waydroid noted of the two images; a download changes them."""
    parser = configuration()
    keys = ("system_datetime", "vendor_datetime")
    return tuple(parser.get("waydroid", key, fallback="") for key in keys) if parser else ()


def updater_disabled():
    parser = configuration()
    return bool(parser) and parser.get("properties", UPDATER_OFF, fallback="") == "true"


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
    # A unit of its own: the session outlives the window and the shell service.
    return [SYSTEMD_RUN, "--user", "--collect", "--quiet", "--expand-environment=no",
            *android_handler.session_settings(),
            "--", WAYDROID, "session", "start"]


def start_session():
    """Starts Android, again while no session runs, and waits for it to answer."""
    deadline = time.monotonic() + SESSION_TIMEOUT
    launch_after = 0.0
    while True:
        if not session_running():
            if time.monotonic() >= launch_after:
                started = subprocess.run(session_command(), check=False, timeout=30,  # noqa: S603 - fixed command
                                         stdin=subprocess.DEVNULL)
                if started.returncode:
                    return False
                launch_after = time.monotonic() + RELAUNCH_SECONDS
        elif output("prop", "get", "sys.boot_completed").strip() == "1":
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(2)


def configure_session():
    """Each Android application in its own window; Android reads the property when it starts."""
    if not start_session():
        return False
    output("prop", "set", "persist.waydroid.multi_windows", "true")
    if output("prop", "get", "persist.waydroid.multi_windows").strip() != "true":
        return False
    stop_session()
    # The old session still answers for a moment: the new one is started once it is gone.
    return wait_until(lambda: not session_running(), timeout=60) and start_session()


def run_elevated(host, command):
    with host.held():
        return subprocess.run(host.elevate(command), check=False).returncode  # noqa: S603 - fixed command


def install(variant, host):
    if problem := blocker():
        host.say(problem)
        return 1
    # configure() would refuse it at the end, with Android already downloaded and started.
    if android_handler.foreign_launcher():
        host.say("startmenu.android_launcher_taken")
        return 1
    package = None
    if not os.path.isfile(WAYDROID) and (package := host.install_command()) is None:
        host.say("startmenu.maintenance_unavailable")
        return 1
    present = images()
    configured = (STATE / "waydroid.cfg").is_file()
    kind = stored_type()
    other = bool(kind) and kind != SYSTEM_TYPES[variant]
    # A waydroid.cfg that cannot be parsed is of no use to Waydroid either: Android is downloaded anew.
    broken = configured and configuration() is None and os.access(STATE / "waydroid.cfg", os.R_OK)
    # A download cancelled before the channels were stored leaves what was written here: [properties].
    unfinished = configured and configuration() is not None and not channels()
    # Images of the other variant are replaced. So is what a cut download left, even with both files
    # there: with the dates it noted, or without channels, they cannot be taken for complete.
    replace = other or broken or unfinished or (configured and (not present or download_cut()))
    download_needed = replace or not present or not configured
    # Before anything is deleted: without room for the new images, the old ones stay.
    if download_needed and shutil.disk_usage("/var/lib").free < FREE_BYTES_NEEDED:
        host.say("startmenu.android_no_space")
        return 1
    prepare = download_needed or not updater_disabled()
    stale = [str(STATE / "images" / name) for name in ("system.img", "vendor.img")] if replace else []
    second = init_command(variant) if download_needed else regenerate_command() if prepare else None
    with task_progress.copied_output() as shown:
        if download_needed:
            print(t("startmenu.android_source", size=t(DOWNLOAD_SIZES[variant])))
            print(t("startmenu.android_variant_gapps" if variant else "startmenu.android_variant_vanilla"))
        elif not kind:
            print(t("startmenu.android_variant_unknown"))
        if broken:
            print(t("startmenu.android_config_broken"))
        if other and present:
            print(t("startmenu.android_replace"))
        if prepare:
            print(t("startmenu.android_updater_off"))
        if package:
            print(t("startmenu.terminal_command", command=" ".join(package)))
        if prepare:
            show_preparation(stale)
            print(t("startmenu.terminal_command", command=" ".join(second)))
        print(t("startmenu.android_firewall"))
        print(t("startmenu.android_arm"))
        if only_nvidia():
            print(t("startmenu.android_nvidia"))
    if not confirm("startmenu.android_install_confirm", review=shown.getvalue()):
        return None
    if package and (result := run_elevated(host, package)):
        return result
    if prepare:
        stop_session()
        if result := run_elevated(host, prepare_command(stale)):
            return result
    if download_needed:
        task_progress.status(t("startmenu.android_preparing"))
        if result := download(host, init_command(variant)):
            return result
        # Waydroid can report success without having written the images.
        if not images():
            host.say("startmenu.android_no_images")
            return 1
    elif prepare and (result := run_elevated(host, regenerate_command())):
        return result
    task_progress.status(t("startmenu.android_starting"))
    if not configure_session():
        host.say("startmenu.android_session_failed")
        return 1
    try:
        android_handler.configure()
    except (OSError, subprocess.SubprocessError):
        host.say("startmenu.android_association_failed")
        return 1
    task_progress.note(t("startmenu.android_ready"))
    print(t("startmenu.android_ready"))
    return 0


def update(host):
    if not installed():
        host.say("startmenu.android_apk_not_installed")
        return 1
    if not official_channels():
        host.say("startmenu.android_other_source")
        return 1
    if shutil.disk_usage("/var/lib").free < FREE_BYTES_NEEDED:
        host.say("startmenu.android_no_space")
        return 1
    command = upgrade_command()
    with task_progress.copied_output() as shown:
        print(t("startmenu.android_update_source"))
        print(t("startmenu.android_update_variant"))
        if not updater_disabled():
            print(t("startmenu.android_updater_off"))
            show_preparation()
        print(t("startmenu.terminal_command", command=" ".join(command)))
    if not confirm("startmenu.android_update_confirm", review=shown.getvalue()):
        return None
    before = image_dates()
    stop_session()
    if not updater_disabled() and (result := run_elevated(host, prepare_command())):
        return result
    if result := download(host, command):
        return result
    if not images():
        host.say("startmenu.android_no_images")
        return 1
    key = "startmenu.android_up_to_date" if image_dates() == before else "startmenu.android_updated"
    task_progress.note(t(key))
    print(t(key))
    return 0


def applications():
    """The ids of the Android applications, or [] if Waydroid does not say."""
    return PACKAGE_LINE.findall(output("app", "list"))


def install_apk(value, host):
    try:
        package = android_handler.inspect(value)
    except android_handler.ApkError as error:
        host.say(error.key)
        return 1
    if not installed():
        host.say("startmenu.android_apk_not_installed")
        return 1
    name = "".join(char for char in os.path.basename(value) if char.isprintable())
    if not confirm("startmenu.android_apk_confirm", name=name, review=value):
        return None
    task_progress.status(t("startmenu.android_starting"))
    if not start_session():
        host.say("startmenu.android_session_failed")
        return 1
    before = applications()
    output("app", "install", value, timeout=300)
    # Waydroid does not report a failed installation, nor versions: only an application that was not
    # there and now is proves it. For one that was there, or an unread list, success is not claimed.
    if not wait_until(lambda: package in applications(), timeout=60):
        host.say("startmenu.android_apk_failed")
        return 1
    key = ("startmenu.android_apk_installed" if before and package not in before
           else "startmenu.android_apk_unconfirmed")
    task_progress.note(t(key, name=name))
    print(t(key, name=name))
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


def data_paths():
    return STATE, data_directory()


def own_data_paths():
    """The data directories that remove() can delete, and so the ones that make Android present."""
    # A link is left alone: root must not follow it to somewhere else.
    return [path for path in data_paths() if path.is_dir() and not path.is_symlink()]


class MountedData(Exception):
    """Hay algo montado en los datos de Android; args: los puntos de montaje."""


def data_command():
    """La orden de root que borra los datos, o None sin ellos. MountedData si hay algo montado."""
    paths = own_data_paths()
    if not paths:
        return None
    # --one-file-system no para en un montaje bind del mismo sistema de archivos: rm lo vaciaría.
    real = [os.path.realpath(path) for path in paths]
    if mounted := sorted(point for point in cleanup.mount_points(cleanup.PROC)
                         if any(Path(point).is_relative_to(path) for path in real)):
        raise MountedData(*mounted)
    return [SUDO, "--", RM, "-rf", "--one-file-system", "--", *map(str, paths)]


def stop_container_command():
    return [SUDO, "--", SYSTEMCTL, "stop", CONTAINER_UNIT]


def remove(host):
    package = host.removal_command() if os.path.isfile(WAYDROID) else None
    if os.path.isfile(WAYDROID) and package is None:
        host.say("startmenu.maintenance_unavailable")
        return 1
    # Without the package there may still be data, and a container left running on it.
    running = bool(package) or bool(own_data_paths())
    with task_progress.copied_output() as shown:
        if running:
            print(t("startmenu.terminal_command", command=" ".join(stop_container_command())))
        if package:
            print(t("startmenu.terminal_command", command=" ".join(package)))
            if task_progress.active() is not None:
                print(host.preview([package]))
    if not confirm("startmenu.android_remove_confirm", review=shown.getvalue()):
        return None
    if running:
        # Before anything is deleted, and without counting on the package to do it.
        stop_session()
        if (result := run_elevated(host, stop_container_command())) not in (0, UNIT_NOT_LOADED):
            return result
    if package and (result := run_elevated(host, package)):
        return result
    remove_launchers()
    try:
        android_handler.uninstall()
    except (OSError, subprocess.SubprocessError):
        warning = t("install.android_handler_remove_failed")
        print(warning)
        task_progress.note(warning, keep=True)  # The removal goes on: the data is still to be asked about.
    if own_data_paths():
        if delete_data_accepted():
            # Los montajes se leen ahora, con el contenedor parado y justo antes de borrar.
            try:
                command = data_command()
            except MountedData as error:
                paths = ", ".join("".join(c if c.isprintable() else "?" for c in point) for point in error.args)
                message = t("startmenu.android_data_mounted", paths=paths)
                print(message)
                task_progress.note(message, keep=True)
                return 1
            except (cleanup.CleanupError, OSError):
                # Sin saber qué hay montado no se borra nada.
                message = t("startmenu.android_data_mounts_unknown")
                print(message)
                task_progress.note(message, keep=True)
                return 1
            if command and (result := run_elevated(host, command)):
                return result
        else:
            print(t("startmenu.android_data_kept"))
            task_progress.note(t("startmenu.android_data_kept"), keep=True)
    # data_command() leaves links alone, so what they point to is still on the disk: say where.
    kept = [t("startmenu.android_removed_link_kept", path=path, target=os.path.realpath(path))
            for path in data_paths() if path.is_symlink()]
    message = " ".join(kept) or t("startmenu.android_removed")
    task_progress.note(message)
    print(message)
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
