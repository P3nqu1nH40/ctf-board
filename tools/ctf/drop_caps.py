"""Drop all capabilities *inside* the new namespaces before starting a local tool."""
import ctypes
import os
import sys

lib = ctypes.CDLL(None, use_errno=True)


def apply(option, value):
    if lib.prctl(option, value, 0, 0, 0):
        raise OSError(ctypes.get_errno(), "Cannot drop privileges")


# PR_SET_NO_NEW_PRIVS and PR_SET_SECUREBITS (NOROOT | NOROOT_LOCKED).
apply(38, 1)
apply(28, 3)
with open("/proc/sys/kernel/cap_last_cap") as f:
    last = int(f.read())
for cap in range(last + 1):
    apply(24, cap)  # PR_CAPBSET_DROP
header = (ctypes.c_uint32 * 2)(0x20080522, 0)
empty = (ctypes.c_uint32 * 6)()
if lib.capset(header, empty) != 0:
    raise OSError(ctypes.get_errno(), "Cannot clear capabilities")
os.execv(sys.argv[1], sys.argv[1:])
