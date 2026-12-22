#!/usr/bin/env python3
"""Validate the Sway configuration and reload it, for the installer and Settings.

The installer passes the edited file as an optional argument: it is validated besides
the files a reload reads, even when the session would not read it (`sway -c other`).
The Settings button passes `--errors` instead: it gets the wrong lines after the key,
and `sway.busy` rather than waiting for ever for another change. Anything to report
goes to stdout as an i18n key, and each caller words it for what it did. The exit
status is 1 when Sway was not reloaded.
"""

from pathlib import Path
import sys

sys.dont_write_bytecode = True  # the installer runs this from the installed tree
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "lib"))
from swayshell.sway_config import ConfigBusy, config_lock  # noqa: E402
from swayshell.sway_reload import LOCK_TIMEOUT, blocks, reload_config  # noqa: E402


def main(arguments):
    button = arguments == ["--errors"]
    written = Path(arguments[0]) if arguments and not button else None
    errors = []
    try:
        # Nothing else writes the configuration between the check and the reload.
        with config_lock(LOCK_TIMEOUT if button else None):
            result = reload_config(written, errors=errors)
    except ConfigBusy:
        result = "sway.busy"
    if result:
        print(result, *(errors if button else ()), sep="\n")
    return 1 if blocks(result) else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
