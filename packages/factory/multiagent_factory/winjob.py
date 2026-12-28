"""Windows job objects: everything a command started ends with it, also when the factory is killed."""

from __future__ import annotations

import contextlib
import subprocess
import sys

if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes

    _KILL_ON_CLOSE = 0x2000
    _EXTENDED_LIMITS = 9

    class _Basic(ctypes.Structure):
        _fields_ = (
            ("PerProcessUserTimeLimit", ctypes.c_int64),
            ("PerJobUserTimeLimit", ctypes.c_int64),
            ("LimitFlags", wintypes.DWORD),
            ("MinimumWorkingSetSize", ctypes.c_size_t),
            ("MaximumWorkingSetSize", ctypes.c_size_t),
            ("ActiveProcessLimit", wintypes.DWORD),
            ("Affinity", ctypes.c_size_t),
            ("PriorityClass", wintypes.DWORD),
            ("SchedulingClass", wintypes.DWORD),
        )

    class _Extended(ctypes.Structure):
        _fields_ = (
            ("BasicLimitInformation", _Basic),
            ("IoInfo", ctypes.c_uint64 * 6),
            ("ProcessMemoryLimit", ctypes.c_size_t),
            ("JobMemoryLimit", ctypes.c_size_t),
            ("PeakProcessMemoryUsed", ctypes.c_size_t),
            ("PeakJobMemoryUsed", ctypes.c_size_t),
        )

    _kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    _kernel.CreateJobObjectW.restype = wintypes.HANDLE
    _kernel.CreateJobObjectW.argtypes = (ctypes.c_void_p, wintypes.LPCWSTR)
    _kernel.SetInformationJobObject.argtypes = (
        wintypes.HANDLE,
        ctypes.c_int,
        ctypes.c_void_p,
        wintypes.DWORD,
    )
    _kernel.AssignProcessToJobObject.argtypes = (wintypes.HANDLE, wintypes.HANDLE)
    _kernel.CloseHandle.argtypes = (wintypes.HANDLE,)


class Job:
    """Holds ``proc`` and its descendants. Closing it, or the end of the factory, ends them all.

    Does nothing where job objects do not exist or are not allowed.
    """

    def __init__(self, proc: subprocess.Popen[bytes]) -> None:
        self._handle: int | None = None
        if sys.platform != "win32":
            return
        with contextlib.suppress(OSError, AttributeError):
            handle = _kernel.CreateJobObjectW(None, None)
            if not handle:
                return
            limits = _Extended()
            limits.BasicLimitInformation.LimitFlags = _KILL_ON_CLOSE
            ready = _kernel.SetInformationJobObject(
                handle, _EXTENDED_LIMITS, ctypes.byref(limits), ctypes.sizeof(limits)
            ) and _kernel.AssignProcessToJobObject(handle, int(proc._handle))  # type: ignore[attr-defined]
            if ready:
                self._handle = handle
            else:
                _kernel.CloseHandle(handle)

    def close(self) -> None:
        """End whatever is still running."""
        if sys.platform == "win32" and self._handle is not None:
            _kernel.CloseHandle(self._handle)
            self._handle = None
