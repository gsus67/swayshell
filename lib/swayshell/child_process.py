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
    """
    parent = os.getpid()
    prctl = _libc.prctl

    def arm():
        prctl(PR_SET_PDEATHSIG, signal.SIGKILL)
        if os.getppid() != parent:
            os._exit(127)  # the parent died before the setting was in place

    return arm
