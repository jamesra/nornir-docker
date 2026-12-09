"""Drop CAP_SYS_ADMIN and CAP_DAC_READ_SEARCH from every Python process in the nornir image, as it starts.

The nornir-build container mounts its CIFS shares itself, so it is created with SYS_ADMIN and DAC_READ_SEARCH (and
AppArmor unconfined). ``drop-sys-admin-after-mounts.sh`` drops both from the entrypoint's workload, but every
``docker exec`` process gets the container's full capability set again, and builds and agent jobs all start that way
(Build2: Host, 2026-12-09: CapEff a82c25ff in exec'd processes). A ``.pth`` file in the image's venv imports this
module at interpreter start, so every build, pipeline and Python agent script, and the processes they start, run
without them. A shell opened with ``docker exec`` keeps them, so a share can still be mounted by hand.

Linux only, and a no-op when the process does not hold the capabilities or may not drop them (not root, no
CAP_SETPCAP): it never raises, so Python always starts.
"""
from __future__ import annotations

import ctypes
import sys

CAP_DAC_READ_SEARCH = 2
CAP_SYS_ADMIN = 21
_DROPPED = (CAP_DAC_READ_SEARCH, CAP_SYS_ADMIN)

_PR_CAPBSET_DROP = 24
_PR_CAP_AMBIENT = 47
_PR_CAP_AMBIENT_LOWER = 3
_LINUX_CAPABILITY_VERSION_3 = 0x20080522


class _CapHeader(ctypes.Structure):
    _fields_ = [('version', ctypes.c_uint32), ('pid', ctypes.c_int)]


class _CapData(ctypes.Structure):
    _fields_ = [('effective', ctypes.c_uint32), ('permitted', ctypes.c_uint32), ('inheritable', ctypes.c_uint32)]


def drop_mount_capabilities() -> None:
    """Remove the mount capabilities from this process's bounding, ambient, inheritable, permitted and effective sets.

    The bounding set goes first, so processes this one starts cannot regain them on exec.
    """
    if not sys.platform.startswith('linux'):
        return
    try:
        libc = ctypes.CDLL(None, use_errno=True)
        for cap in _DROPPED:
            libc.prctl(_PR_CAPBSET_DROP, cap, 0, 0, 0)
            libc.prctl(_PR_CAP_AMBIENT, _PR_CAP_AMBIENT_LOWER, cap, 0, 0)
        header = _CapHeader(_LINUX_CAPABILITY_VERSION_3, 0)
        data = (_CapData * 2)()
        if libc.capget(ctypes.byref(header), data) != 0:
            return
        mask = ~sum(1 << cap for cap in _DROPPED) & 0xFFFFFFFF  # both are below 32, in data[0]
        data[0].effective &= mask
        data[0].permitted &= mask
        data[0].inheritable &= mask
        libc.capset(ctypes.byref(header), data)
    except (OSError, AttributeError):
        pass


drop_mount_capabilities()
