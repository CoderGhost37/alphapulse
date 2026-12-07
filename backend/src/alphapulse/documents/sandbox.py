"""The limits a child process that parses an untrusted PDF sets on itself before it reads the
file. `_pdfium_child` and `cas._casparser_child` both call `contain` first.
"""

import ctypes
import math
import os
import resource
import signal
import sys

_PR_SET_PDEATHSIG = 1


def contain(
    *, parent: int, seconds: float, address_space_bytes: int, max_output_bytes: int
) -> None:
    """Bounds this process and ties its life to the parent's. CPU time alone cannot end a child
    that sleeps or waits, so a parent's death and a wall-clock alarm end it too.
    """
    if sys.platform == "linux":
        libc = ctypes.CDLL(None, use_errno=True)
        if libc.prctl(_PR_SET_PDEATHSIG, signal.SIGKILL, 0, 0, 0) != 0:
            raise OSError(ctypes.get_errno(), "prctl(PR_SET_PDEATHSIG) failed")
    # A parent that died before the signal was set sends none, and this process has been
    # handed to another.
    if os.getppid() != parent:
        raise SystemExit("the parent is gone")
    whole = math.ceil(seconds)
    signal.alarm(whole + 1)
    resource.setrlimit(resource.RLIMIT_CPU, (whole, whole + 1))
    resource.setrlimit(resource.RLIMIT_AS, (address_space_bytes,) * 2)
    resource.setrlimit(resource.RLIMIT_FSIZE, (max_output_bytes,) * 2)
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
