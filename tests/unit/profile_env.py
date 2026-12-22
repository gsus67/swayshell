"""A throwaway user profile for tests that run the installer or write into the profile.

Overriding only some variables is not enough: an inherited XDG_DATA_HOME sends the launcher and the
thumbnailer of the installer into the real profile, pointing at the copy of the code under test.
"""
import atexit
import os
from pathlib import Path
import tempfile
from unittest.mock import patch


# Other ways into the running session or the user's files.
SESSION_VARIABLES = ("DBUS_SESSION_BUS_ADDRESS", "DISPLAY", "I3SOCK", "SWAYSOCK", "WAYLAND_DISPLAY",
                     "WINEPREFIX", "ZDOTDIR")
# Theme of the session: Qt and Gtk load what these name, and some of it needs a display.
THEME_VARIABLES = ("QT_QUICK_CONTROLS_STYLE", "QT_STYLE_OVERRIDE")
# Without a display, as in CI: Qt draws off screen and loads no theme of the desktop.
QT_WITHOUT_DISPLAY = {"QT_QPA_PLATFORM": "offscreen", "QT_QPA_PLATFORMTHEME": "generic"}
# Where mise keeps its tools and settings, with the XDG variable and HOME folder each one defaults to.
MISE_DIRECTORIES = (("MISE_DATA_DIR", "XDG_DATA_HOME", ".local/share"),
                    ("MISE_CONFIG_DIR", "XDG_CONFIG_HOME", ".config"))
# The throwaway HOME of a run: how its folder is named, and the variable that tells its children about it.
PROFILE_PREFIX = "sws-"
PROFILE_MARKER = "SWAYSHELL_TEST_PROFILE"


def mise_directories():
    """Those folders as they are now, so that they can be kept when HOME moves.

    A node or python found on PATH may be a mise shim, which would otherwise find none of its tools in the
    throwaway profile and download them there.
    """
    home = Path(os.environ.get("HOME") or Path.home())
    return {name: os.environ[name] if name in os.environ
            else str(Path(os.environ.get(base) or home / default) / "mise")
            for name, base, default in MISE_DIRECTORIES}


def isolated_environment(home):
    """A copy of the environment with `home` as HOME and nothing that leads to the session of the user.

    No XDG_* variable is inherited, whatever its name. Without them the XDG base directories default to
    folders inside `home`; a test sets the ones it needs. Only XDG_RUNTIME_DIR, which has no default,
    gets a private folder there. With no display left, Qt is told not to need one. Only the folders of
    mise still point outside `home`.
    """
    environment = {name: value for name, value in os.environ.items()
                   if not name.startswith(("GDK_", "GTK_", "XDG_"))
                   and name not in SESSION_VARIABLES + THEME_VARIABLES}
    runtime = Path(home) / "xdg-runtime"
    runtime.mkdir(mode=0o700, parents=True, exist_ok=True)
    environment.update(QT_WITHOUT_DISPLAY)
    environment.update(mise_directories())
    environment["HOME"] = str(home)
    environment["XDG_RUNTIME_DIR"] = str(runtime)
    return environment


def inherited_profile():
    """The throwaway HOME of the run that started this process, if the process still lives in it."""
    home = os.environ.get(PROFILE_MARKER)
    if home and os.environ.get("HOME") == home and Path(home).name.startswith(PROFILE_PREFIX) and Path(home).is_dir():
        return home
    return None


def isolate_run():
    """Move this process, and every child that inherits its environment, to a throwaway profile.

    A child of such a run keeps its profile, which the run removes: a child that is killed could not remove
    one of its own.
    """
    home = inherited_profile()
    if home is None:
        profile = tempfile.TemporaryDirectory(prefix=PROFILE_PREFIX, ignore_cleanup_errors=True)
        atexit.register(profile.cleanup)
        home = profile.name
    environment = isolated_environment(home)
    environment[PROFILE_MARKER] = home
    os.environ.clear()
    os.environ.update(environment)


def isolate_profile(case):
    """Run the rest of `case` in this process with an empty throwaway profile; returns its HOME."""
    home = Path(case.enterContext(tempfile.TemporaryDirectory()))
    case.enterContext(patch.dict(os.environ, isolated_environment(home), clear=True))
    return home
