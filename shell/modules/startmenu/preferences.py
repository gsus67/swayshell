"""Private start-menu application preferences, shared by presentations."""

import fcntl
import json
import os
import stat
import sys
from contextlib import contextmanager
from pathlib import Path

from local_files import absolute_directory, atomic_write, regular_file, require_private

LIMIT = 48
LOCK_NAME = ".applications.lock"
LOCK_FLAGS = os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC


def xdg_dir(environment, variable, fallback):
    """Same rule as swayshell.config.xdg_dir over the given environment: a relative path is ignored."""
    value = Path(environment.get(variable) or "")
    return value if value.is_absolute() else Path.home() / fallback


@contextmanager
def exclusive(directory):
    """Serialise whole read-modify-write cycles between processes; the lock dies with its descriptor."""
    descriptor = os.open(LOCK_NAME, LOCK_FLAGS, 0o600, dir_fd=directory)
    try:
        info = os.fstat(descriptor)
        if not stat.S_ISREG(info.st_mode):
            raise ValueError("Expected a regular file")
        require_private(info, 0o600)
        fcntl.flock(descriptor, fcntl.LOCK_EX)
        yield
    finally:
        os.close(descriptor)


def valid_id(value):
    return (isinstance(value, str) and 0 < len(value) <= 255
            and value.endswith(".desktop") and ".." not in value
            and "/" not in value and "\\" not in value and value.isprintable())


def order_ids(value):
    """The pinned ids in the wanted order, from the JSON list the shell sends."""
    try:
        ids = json.loads(value) if len(value) <= 65536 else None
    except RecursionError:
        ids = None
    if not isinstance(ids, list) or len(ids) > LIMIT or not all(valid_id(item) for item in ids):
        raise ValueError("Invalid application order")
    return list(dict.fromkeys(ids))


def clean(data):
    if not isinstance(data, dict):
        data = {}
    result = {key: list(dict.fromkeys(value for value in data.get(key, []) if valid_id(value)))[:LIMIT]
              if isinstance(data.get(key), list) else [] for key in ("pinned", "recent")}
    # "More options" is remembered only while open: a missing key means closed.
    if data.get("moreOpen") is True:
        result["moreOpen"] = True
    return result


def load(directory, environment):
    try:
        with regular_file(directory, "applications.json") as source:
            return clean(json.loads(source.read(65536)))
    except FileNotFoundError:
        legacy = xdg_dir(environment, "XDG_STATE_HOME", ".local/state")
        try:
            with (
                absolute_directory(legacy / "swayshell/startmenu") as old_directory,
                regular_file(old_directory, "applications.json") as source,
            ):
                return clean(json.loads(source.read(65536)))
        except (FileNotFoundError, ValueError):
            return clean({})
    except ValueError:
        return clean({})


def change(directory, action, app_id, environment):
    data = load(directory, environment)
    if action == "toggle":
        if app_id in data["pinned"]:
            data["pinned"] = [value for value in data["pinned"] if value != app_id]
        elif len(data["pinned"]) >= LIMIT:
            raise ValueError("Too many pinned applications")
        else:
            data["pinned"] = [*data["pinned"], app_id]
    elif action == "recent":
        data["recent"] = [app_id, *[value for value in data["recent"] if value != app_id]][:LIMIT]
    elif action == "expand":
        data["moreOpen"] = True
    elif action == "collapse":
        data.pop("moreOpen", None)
    elif action == "reorder":
        # Only the places of the given pins change; pins left out (not installed, hidden) keep theirs.
        moving = [value for value in order_ids(app_id) if value in data["pinned"]]
        places = iter(moving)
        data["pinned"] = [next(places) if value in moving else value for value in data["pinned"]]
    if action != "list":
        atomic_write(directory, "applications.json", json.dumps(data).encode())
    return data


def update(action, app_id="", environment=None):
    environment = os.environ if environment is None else environment
    if (action not in {"list", "toggle", "recent", "expand", "collapse", "reorder"}
            or action in {"toggle", "recent"} and not valid_id(app_id)):
        raise ValueError("Invalid application preference")
    if action == "reorder":
        order_ids(app_id)  # rejected before anything is created on disk
    root = xdg_dir(environment, "XDG_CONFIG_HOME", ".config")
    with absolute_directory(root / "swayshell/startmenu", create=True) as directory:
        if action == "list":
            return change(directory, action, app_id, environment)
        # The lock spans the whole cycle: read, change and replace.
        with exclusive(directory):
            return change(directory, action, app_id, environment)


if __name__ == "__main__":
    try:
        print(json.dumps(update(*sys.argv[1:])))
    except (OSError, ValueError, TypeError):
        sys.exit(1)
