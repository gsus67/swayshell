"""Children of the helpers that must not outlive them."""

import ctypes
import os
import signal

PR_SET_PDEATHSIG = 1
_libc = ctypes.CDLL(None, use_errno=True)


def die_with_parent():
    """A `preexec_fn` that has the kernel kill the child when its parent dies.

    The interface cancels a read with SIGKILL, which the helper cannot catch: without this the
    command it started would go on alone, past every time limit. The kernel drops the setting when
    a setuid program is executed, so a privileged child (pkexec) is not affected.

    `preexec_fn` is not safe in a program with threads (the child could deadlock before `exec`), but
    there is no other way to arm the setting before the program runs. So the function does as little as
    possible in the child: every name it needs is looked up here, in the parent, and it only makes the
    `prctl` and `getppid` calls and, if the parent is gone, `_exit`. The helpers start their children
    from the main thread; the only other threads are a sleeping timer of the D-Bus client and the one that
    feeds a VPN file to nmcli.
    """
    parent = os.getpid()
    prctl = _libc.prctl
    kill = int(signal.SIGKILL)
    getppid = os.getppid
    leave = os._exit

    def arm():
        prctl(PR_SET_PDEATHSIG, kill)
        if getppid() != parent:
            leave(127)  # the parent died before the setting was in place

    return arm
