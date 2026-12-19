"""Private start-menu application preferences, shared by presentations."""

import json
import os
from pathlib import Path
import sys

from local_files import absolute_directory, atomic_write, regular_file


LIMIT = 48


def valid_id(value):
    return (isinstance(value, str) and 0 < len(value) <= 255
            and value.endswith(".desktop") and ".." not in value
            and "/" not in value and "\\" not in value and value.isprintable())


def clean(data):
    if not isinstance(data, dict):
        data = {}
    result = {key: list(dict.fromkeys(value for value in data.get(key, []) if valid_id(value)))[:LIMIT]
              if isinstance(data.get(key), list) else [] for key in ("pinned", "recent")}
    # "More options" is remembered only while open: a missing key means closed.
    if data.get("moreOpen") is True:
        result["moreOpen"] = True
    return result


def update(action, app_id="", environment=None):
    environment = os.environ if environment is None else environment
    if (action not in {"list", "toggle", "recent", "expand", "collapse"}
            or action in {"toggle", "recent"} and not valid_id(app_id)):
        raise ValueError("Invalid application preference")
    root = Path(environment.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    with absolute_directory(root / "swayshell/startmenu", create=True) as directory:
        try:
            with regular_file(directory, "applications.json") as source:
                data = clean(json.loads(source.read(65536)))
        except FileNotFoundError:
            legacy = Path(environment.get("XDG_STATE_HOME") or Path.home() / ".local/state")
            try:
                with absolute_directory(legacy / "swayshell/startmenu") as old_directory:
                    with regular_file(old_directory, "applications.json") as source:
                        data = clean(json.loads(source.read(65536)))
            except (FileNotFoundError, ValueError):
                data = clean({})
        except ValueError:
            data = clean({})
        if action == "toggle":
            data["pinned"] = ([value for value in data["pinned"] if value != app_id]
                              if app_id in data["pinned"] else [*data["pinned"], app_id])[:LIMIT]
        elif action == "recent":
            data["recent"] = [app_id, *[value for value in data["recent"] if value != app_id]][:LIMIT]
        elif action == "expand":
            data["moreOpen"] = True
        elif action == "collapse":
            data.pop("moreOpen", None)
        if action != "list":
            atomic_write(directory, "applications.json", json.dumps(data).encode())
        return data


if __name__ == "__main__":
    try:
        print(json.dumps(update(*sys.argv[1:])))
    except (OSError, ValueError, TypeError):
        sys.exit(1)
