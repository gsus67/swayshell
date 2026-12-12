"""Read the active Sway config and expand ordinary include paths for the shortcut editor."""

import json
from pathlib import Path
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "lib"))
from swayshell.sway_config import expand_config


def sway_request(kind):
    result = subprocess.run(  # noqa: S603 - fixed binary and caller-supplied IPC type constants
        ["/usr/bin/swaymsg", "-r", "-t", kind], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        timeout=3, check=True,
    )
    return json.loads(result.stdout)


def main():
    try:
        source = Path(sway_request("get_version")["loaded_config_file_name"])
        text = sway_request("get_config")["config"]
        keys_path = Path(sys.argv[1]) if len(sys.argv) > 1 else None
        print(json.dumps(expand_config(text, source, keys_path), ensure_ascii=False))
    except (OSError, ValueError, KeyError, TypeError, RuntimeError, subprocess.SubprocessError):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
