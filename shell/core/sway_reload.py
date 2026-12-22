#!/usr/bin/env python3
"""Validate the Sway configuration and reload it, for the installer.

Takes the edited file as an optional argument: it is validated besides the files a
reload reads, even when the session would not read it (`sway -c other`). Anything
to report goes to stdout as an i18n key, and each caller words it for what it did.
The exit status is 1 when Sway was not reloaded.
"""

from pathlib import Path
import sys

sys.dont_write_bytecode = True  # the installer runs this from the installed tree
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "lib"))
from swayshell.sway_config import config_lock  # noqa: E402
from swayshell.sway_reload import blocks, reload_config  # noqa: E402


def main(arguments):
    # Nothing else writes the configuration between the check and the reload.
    with config_lock():
        result = reload_config(Path(arguments[0]) if arguments else None)
    if result:
        print(result)
    return 1 if blocks(result) else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
