"""Nautilus extension (nautilus-python): «Open terminal here» on a folder and on its background.

gtk-appearance.py links it into the user's nautilus-python extensions folder.
"""

import subprocess
import sys
from pathlib import Path

from gi.repository import GObject, Nautilus

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))
from swayshell.i18n import system_language, t, using_language

FOOT = "/usr/bin/foot"


class SwayShellTerminal(GObject.GObject, Nautilus.MenuProvider):
    def get_file_items(self, files):
        if len(files) != 1 or not files[0].is_directory():
            return []
        return self._items(files[0], "SwayShell::terminal_folder")

    def get_background_items(self, folder):
        return self._items(folder, "SwayShell::terminal_background")

    def _items(self, folder, name):
        path = folder.get_location().get_path()
        if path is None:  # a virtual or network folder without a local path
            return []
        with using_language(system_language()):  # the language Nautilus itself is shown in
            item = Nautilus.MenuItem(name=name, label=t("nautilus.open_terminal_here"))
        item.connect("activate", self._open, path)
        return [item]

    def _open(self, _item, path):
        try:
            subprocess.Popen([FOOT, "-D", path], start_new_session=True)  # noqa: S603 - fixed program
        except OSError:
            pass  # without foot there is no terminal to open
