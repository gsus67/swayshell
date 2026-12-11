"""Read the active Sway config and expand ordinary include paths for the shortcut editor."""

import glob
from itertools import islice
import json
import os
from pathlib import Path
import re
import shlex
import stat
import subprocess
import sys


MAX_BYTES = 128 * 1024
MAX_FILES = 64


def config_lines(text):
    pending = ""
    for line in text.splitlines():
        if not line.startswith("#") and line.endswith("\\"):
            pending += line[:-1]
        else:
            yield pending + line
            pending = ""
    if pending:
        yield pending


def expand_config(text, source, keys_path):
    seen = {source.resolve()}
    keys_path = Path(os.path.abspath(keys_path))
    keys_target = keys_path.resolve()
    budget = MAX_BYTES - len(text.encode())
    managed = False
    variables = dict(os.environ)

    def expand(content, directory):
        nonlocal budget, managed
        for line in config_lines(content):
            directive = line.strip()
            setting = re.fullmatch(r"set\s+\$([\w-]+)\s+(.+)", directive)
            if setting:
                variables[setting[1]] = setting[2].strip("\"'")
            if not re.match(r"^include\s+", directive):
                yield line
                continue

            # Shell commands in include expressions are never evaluated.
            expression = directive.split(None, 1)[1]
            if "$(" in expression or "`" in expression:
                raise ValueError("dynamic include")
            for token in shlex.split(expression, comments=True):
                token = re.sub(r"\${([A-Za-z_]\w*)}|\$([A-Za-z_]\w*)",
                               lambda match: variables.get(match[1] or match[2], match[0]), token)
                pattern = directory / os.path.expanduser(token)
                matches = list(islice(glob.iglob(str(pattern)), MAX_FILES + 1))
                if len(matches) > MAX_FILES:
                    raise ValueError("too many includes")
                for candidate in sorted(map(Path, matches)):
                    if Path(os.path.abspath(candidate)) == keys_path:
                        managed = not candidate.is_symlink() and candidate.is_file()
                        continue
                    try:
                        candidate = candidate.resolve(strict=True)
                    except FileNotFoundError:
                        continue
                    if candidate == keys_target:
                        continue
                    if candidate in seen:
                        continue
                    if len(seen) >= MAX_FILES:
                        raise ValueError("too many includes")
                    seen.add(candidate)
                    if not stat.S_ISREG(candidate.lstat().st_mode):
                        raise ValueError("include is not a regular file")
                    fd = os.open(candidate, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
                    with os.fdopen(fd, "rb") as handle:
                        if not stat.S_ISREG(os.fstat(handle.fileno()).st_mode):
                            raise ValueError("include is not a regular file")
                        data = handle.read(budget + 1)
                    budget -= len(data)
                    if budget < 0:
                        raise ValueError("configuration too large")
                    yield from expand(data.decode(), candidate.parent)

    if budget < 0:
        raise ValueError("configuration too large")
    config = "\n".join(expand(text, source.parent))
    return {"config": config, "managed": managed}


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
        print(json.dumps(expand_config(text, source, Path(sys.argv[1])), ensure_ascii=False))
    except (OSError, ValueError, KeyError, TypeError, RuntimeError, subprocess.SubprocessError):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
