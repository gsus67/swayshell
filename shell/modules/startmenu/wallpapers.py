"""Entry point for the menu's wallpaper and screen-lock operations."""

import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "lib"))

from swayshell.config import xdg_dir  # noqa: E402 - lib goes on sys.path first
from swayshell.sway_config import ConfigBusy, config_lock  # noqa: E402 - lib goes on sys.path first
from swayshell.sway_reload import LOCK_TIMEOUT  # noqa: E402 - lib goes on sys.path first
from swayshell.wallpapers import (  # noqa: E402 - lib goes on sys.path first
    WallpaperError,
    catalog,
    change,
    current_wallpapers,
    has_active_lock_state,
    lock_dependencies,
    lock_session,
    lock_session_fallback,
    session_command,
    write_lock_state,
)


def execute(action, arguments):
    if action == "lock" and not arguments:
        lock_session()
        return {"message": ""}
    if action == "lock-fallback" and not arguments:
        lock_session_fallback(ipc_attempted=True)
        return {"message": ""}
    if action == "lock-state" and len(arguments) == 1:
        if arguments[0] == "check":
            return {"locked": has_active_lock_state()}
        if arguments[0] in ("set", "clear"):
            return {"ok": write_lock_state(arguments[0] == "set")}
    if action == "probe":
        return {"reason": lock_dependencies()}

    home = Path.home().resolve()
    assets = ROOT / "assets/wallpapers"
    library = xdg_dir("XDG_DATA_HOME", ".local/share") / "wallpapers"
    config_home = xdg_dir("XDG_CONFIG_HOME", ".config").parent
    legacy = home / ".sway/config"
    sway_config = legacy if os.path.lexists(legacy) else config_home / "sway/config"
    lock_config = config_home / "swaylock/config"
    if action == "current" and not arguments:
        return {"current": current_wallpapers(sway_config, lock_config, home=home)}
    if action == "catalog":
        return {
            "images": catalog(home, assets, library),
            "current": current_wallpapers(sway_config, lock_config, home=home),
        }

    with config_lock(LOCK_TIMEOUT):
        if action in ("apply", "restore") and len(arguments) == 3:
            message = change(action, *arguments, home=home, assets=assets, library=library,
                             sway_config=sway_config, lock_config=lock_config)
            return {
                "message": message,
                "current": current_wallpapers(sway_config, lock_config, home=home),
            }
    raise WallpaperError("wallpaper.invalid_option")


def main(args):
    try:
        action, *arguments = args
        if action == "session":
            # The shell service protects the Sway and swaylock configuration paths.
            # Use a short-lived service of the same user, with the session environment.
            command = session_command(
                "--wait", "--pipe", "--property=Type=exec", "--",
                sys.executable, "-B", str(Path(__file__).resolve()), *arguments,
            )
            result = subprocess.run(  # noqa: S603 - resolved binary and fixed entry point, no shell
                command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                timeout=60, check=False, text=True,  # lock, two checks and a reload
            )
            if result.returncode != 0:
                raise WallpaperError("wallpaper.session_failed")
            return json.loads(result.stdout)
        return execute(action, arguments)
    except WallpaperError as error:
        return {"message": str(error)}
    except ConfigBusy:
        return {"message": "sway.busy"}
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError):
        return {"message": "wallpaper.operation_failed"}


if __name__ == "__main__":
    print(json.dumps(main(sys.argv[1:])))
