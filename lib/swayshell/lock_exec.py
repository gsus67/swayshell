"""Run the screen locker only while the process that asked for it is still alive.

`lock_exec.py PID PROGRAM [ARGUMENT...]` is what the locker's own unit runs. That unit
outlives whoever requested it, and the shell kills its pending request before taking the
native lock: without this check the locker could start later, even after the user has
unlocked.
"""

import os
import sys


def requester_alive(pid):
    try:
        number = int(pid)
        # Only a process of this user can have asked for this user's screen to be locked.
        if number <= 0 or os.stat(f"/proc/{number}").st_uid != os.geteuid():
            return False
        with open(f"/proc/{number}/stat", "rb") as stat:
            # The state follows the program name, which may itself contain ")" or spaces.
            state = stat.read().rsplit(b")", 1)[1].split()[0]
    except (OSError, ValueError, IndexError):
        return False
    # A killed process stays as a zombie until its parent collects it.
    return state not in (b"Z", b"X")


def main(arguments):
    if len(arguments) < 2:
        return 1
    pid, *command = arguments
    if not requester_alive(pid):
        return 1
    os.execv(command[0], command)  # noqa: S606 - resolved path and fixed arguments, no shell


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
