"""Bind the managed Python sidecar lifetime to its parent desktop app on Windows."""

from __future__ import annotations

import os
import threading
from collections.abc import Callable

SYNCHRONIZE = 0x00100000
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
INFINITE = 0xFFFFFFFF
WAIT_OBJECT_0 = 0x00000000


def _kernel32_functions():
    import ctypes
    from ctypes import wintypes

    class FileTime(ctypes.Structure):
        _fields_ = [("low", wintypes.DWORD), ("high", wintypes.DWORD)]

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    open_process = kernel32.OpenProcess
    open_process.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    open_process.restype = wintypes.HANDLE

    get_process_times = kernel32.GetProcessTimes
    get_process_times.argtypes = [
        wintypes.HANDLE,
        ctypes.POINTER(FileTime),
        ctypes.POINTER(FileTime),
        ctypes.POINTER(FileTime),
        ctypes.POINTER(FileTime),
    ]
    get_process_times.restype = wintypes.BOOL

    wait_for_single_object = kernel32.WaitForSingleObject
    wait_for_single_object.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    wait_for_single_object.restype = wintypes.DWORD

    close_handle = kernel32.CloseHandle
    close_handle.argtypes = [wintypes.HANDLE]
    close_handle.restype = wintypes.BOOL
    return open_process, get_process_times, wait_for_single_object, close_handle, FileTime


def _open_parent_process(parent_pid: int):
    open_process, _, _, _, _ = _kernel32_functions()
    return open_process(
        SYNCHRONIZE | PROCESS_QUERY_LIMITED_INFORMATION,
        False,
        parent_pid,
    )


def _process_creation_time(handle) -> int | None:
    import ctypes

    _, get_process_times, _, _, file_time = _kernel32_functions()
    creation = file_time()
    exit_time = file_time()
    kernel = file_time()
    user = file_time()
    if not get_process_times(
        handle,
        ctypes.byref(creation),
        ctypes.byref(exit_time),
        ctypes.byref(kernel),
        ctypes.byref(user),
    ):
        return None
    return (int(creation.high) << 32) | int(creation.low)


def _wait_for_windows_parent(
    handle,
    *,
    wait_for_single_object: Callable | None = None,
    close_handle: Callable | None = None,
    exit_process: Callable[[int], None] = os._exit,
) -> bool:
    """Wait on an already verified process handle; PID reuse cannot retarget it."""
    if wait_for_single_object is None or close_handle is None:
        _, _, default_wait, default_close, _ = _kernel32_functions()
        wait_for_single_object = wait_for_single_object or default_wait
        close_handle = close_handle or default_close
    try:
        result = wait_for_single_object(handle, INFINITE)
    finally:
        close_handle(handle)
    if result != WAIT_OBJECT_0:
        return False
    exit_process(0)
    return True


def start_parent_watchdog(
    parent_pid: int | None = None,
    expected_creation_time: int | None = None,
    *,
    open_parent: Callable[[int], object] = _open_parent_process,
    process_creation_time: Callable[[object], int | None] = _process_creation_time,
    close_handle: Callable | None = None,
    thread_factory: Callable = threading.Thread,
) -> bool:
    """Synchronously verify the parent, then wait for its exact kernel object."""
    if os.name != "nt":
        return False
    raw_pid = parent_pid if parent_pid is not None else os.environ.get("EARLYZ_PARENT_PID", "")
    raw_created = (
        expected_creation_time
        if expected_creation_time is not None
        else os.environ.get("EARLYZ_PARENT_CREATED", "")
    )
    try:
        pid = int(raw_pid)
        created = int(raw_created)
    except (TypeError, ValueError):
        return False
    if pid <= 0 or pid == os.getpid() or created <= 0:
        return False
    if close_handle is None:
        _, _, _, close_handle, _ = _kernel32_functions()
    handle = open_parent(pid)
    if not handle:
        return False
    if process_creation_time(handle) != created:
        close_handle(handle)
        return False
    try:
        thread = thread_factory(
            target=_wait_for_windows_parent,
            args=(handle,),
            name="earlyz-parent-watchdog",
            daemon=True,
        )
        thread.start()
        return True
    except Exception:
        close_handle(handle)
        return False
