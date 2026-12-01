"""Cross-platform subprocess Job Object wrapper preventing Windows VST3 teardown deadlocks."""

from __future__ import annotations

import ctypes
import os
import signal
import subprocess
import sys
from typing import Any

_WIN32 = sys.platform == "win32"

if sys.platform == "win32":
    from ctypes import wintypes

    _JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x2000
    _JOB_OBJECT_EXTENDED_LIMIT_INFO = 9

    class _IO_COUNTERS(ctypes.Structure):
        _fields_ = [
            ("ReadOperationCount", ctypes.c_uint64),
            ("WriteOperationCount", ctypes.c_uint64),
            ("OtherOperationCount", ctypes.c_uint64),
            ("ReadTransferCount", ctypes.c_uint64),
            ("WriteTransferCount", ctypes.c_uint64),
            ("OtherTransferCount", ctypes.c_uint64),
        ]

    class _JOBOBJECT_BASIC_LIMIT_INFO(ctypes.Structure):
        _fields_ = [
            ("PerProcessUserTimeLimit", ctypes.c_int64),
            ("PerJobUserTimeLimit", ctypes.c_int64),
            ("LimitFlags", wintypes.DWORD),
            ("MinimumWorkingSetSize", ctypes.c_size_t),
            ("MaximumWorkingSetSize", ctypes.c_size_t),
            ("ActiveProcessLimit", wintypes.DWORD),
            ("Affinity", ctypes.c_size_t),
            ("PriorityClass", wintypes.DWORD),
            ("SchedulingClass", wintypes.DWORD),
        ]

    class _JOBOBJECT_EXTENDED_LIMIT_INFO(ctypes.Structure):
        _fields_ = [
            ("BasicLimitInformation", _JOBOBJECT_BASIC_LIMIT_INFO),
            ("IoInfo", _IO_COUNTERS),
            ("ProcessMemoryLimit", ctypes.c_size_t),
            ("JobMemoryLimit", ctypes.c_size_t),
            ("PeakProcessMemoryUsed", ctypes.c_size_t),
            ("PeakJobMemoryUsed", ctypes.c_size_t),
        ]

    _kernel32: Any = ctypes.WinDLL("kernel32", use_last_error=True)
    _kernel32.CreateJobObjectW.argtypes = [wintypes.LPVOID, wintypes.LPCWSTR]
    _kernel32.CreateJobObjectW.restype = wintypes.HANDLE
    _kernel32.SetInformationJobObject.argtypes = [
        wintypes.HANDLE,
        ctypes.c_int,
        wintypes.LPVOID,
        wintypes.DWORD,
    ]
    _kernel32.SetInformationJobObject.restype = wintypes.BOOL
    _kernel32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    _kernel32.AssignProcessToJobObject.restype = wintypes.BOOL
    _kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    _kernel32.CloseHandle.restype = wintypes.BOOL


class WorkerJob:
    """Manages an isolated worker subprocess bound to a kill-on-close Job Object on Windows."""

    def __init__(self, proc: subprocess.Popen[str]) -> None:
        self.proc = proc
        self._job_handle: int = 0
        if sys.platform == "win32" and _WIN32:
            job = int(_kernel32.CreateJobObjectW(None, None))
            if not job:
                raise ctypes.WinError(ctypes.get_last_error())
            info = _JOBOBJECT_EXTENDED_LIMIT_INFO()
            info.BasicLimitInformation.LimitFlags = _JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            ok = _kernel32.SetInformationJobObject(
                wintypes.HANDLE(job),
                _JOB_OBJECT_EXTENDED_LIMIT_INFO,
                ctypes.byref(info),
                ctypes.sizeof(info),
            )
            if not ok:
                err = ctypes.get_last_error()
                _kernel32.CloseHandle(wintypes.HANDLE(job))
                raise ctypes.WinError(err)
            raw_handle = getattr(proc, "_handle", None)
            if not raw_handle:
                _kernel32.CloseHandle(wintypes.HANDLE(job))
                raise RuntimeError("Missing Win32 Popen._handle")
            proc_handle = int(raw_handle)
            if not _kernel32.AssignProcessToJobObject(wintypes.HANDLE(job), wintypes.HANDLE(proc_handle)):
                err = ctypes.get_last_error()
                _kernel32.CloseHandle(wintypes.HANDLE(job))
                raise ctypes.WinError(err)
            self._job_handle = job

    @classmethod
    def spawn(cls, cmd: list[str]) -> WorkerJob:
        """Start subprocess with piped stdin/stdout and attach to Job Object / process group."""
        kwargs: dict[str, Any] = {
            "stdin": subprocess.PIPE,
            "stdout": subprocess.PIPE,
            "stderr": subprocess.PIPE,
            "text": True,
            "encoding": "utf-8",
            "errors": "replace",
            "bufsize": 1,
        }
        if not _WIN32:
            kwargs["start_new_session"] = True
        proc = subprocess.Popen(cmd, **kwargs)
        return cls(proc)

    def terminate_immediately(self) -> None:
        """Close Job Object handle (Windows) or kill process group (POSIX)."""
        if sys.platform == "win32" and _WIN32 and self._job_handle:
            _kernel32.CloseHandle(wintypes.HANDLE(self._job_handle))
            self._job_handle = 0
            try:
                self.proc.wait(timeout=3.0)
            except subprocess.TimeoutExpired:
                pass
            return

        if self.proc.poll() is None:
            killpg_fn = getattr(os, "killpg", None)
            sigkill = getattr(signal, "SIGKILL", None)
            if not _WIN32 and killpg_fn is not None and sigkill is not None:
                try:
                    killpg_fn(self.proc.pid, sigkill)
                except OSError:
                    self.proc.kill()
            else:
                self.proc.kill()
            try:
                self.proc.wait(timeout=3.0)
            except subprocess.TimeoutExpired:
                pass

    def close(self) -> None:
        """Release Job handle cleanly after normal worker exit."""
        if sys.platform == "win32" and _WIN32 and self._job_handle:
            _kernel32.CloseHandle(wintypes.HANDLE(self._job_handle))
            self._job_handle = 0
