"""Read-only JSON CLI bridge for the swayshell SELinux views (summary and booleans)."""

import json
import os
from pathlib import Path
import sys


LIB_DIR = Path(__file__).resolve().parents[2] / "lib"
if LIB_DIR.is_dir():
    sys.path.insert(0, str(LIB_DIR))

from swayshell.selinux import SelinuxError, read_booleans, read_summary

READERS = {"summary": read_summary, "booleans": read_booleans}


def main(arguments, **options):
    try:
        if (options.get("euid") or os.geteuid)() == 0:
            return {"ok": False, "messageKey": "selinux.root_unsupported"}
        if len(arguments) != 1 or arguments[0] not in READERS:
            return {"ok": False, "messageKey": "selinux.action_invalid"}
        return READERS[arguments[0]](**options)
    except SelinuxError as error:
        return {"ok": False, "messageKey": str(error)}
    except Exception:
        return {"ok": False, "messageKey": "selinux.read_failed"}


if __name__ == "__main__":
    print(json.dumps(main(sys.argv[1:])))
