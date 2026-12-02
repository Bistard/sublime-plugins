"""Standard-library `ctypes` Win32 window manipulation bridge (pure Python).

Manipulates native Windows `HWND` handles obtained from `sublime.Window.hwnd()`
for topmost pinning, small sticky-note sizing/positioning, monitor work-area
queries, DPI lookup, and optional window opacity. Safely degrades to no-ops on
non-Windows platforms and accepts an injected backend for unit testing.
"""

from __future__ import annotations

import ctypes
import sys
from ctypes import wintypes
from typing import Any, Protocol

from .window_layout import USER_DEFAULT_SCREEN_DPI, Rect

HWND_TOPMOST = -1
HWND_NOTOPMOST = -2

SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOZORDER = 0x0004
SWP_NOACTIVATE = 0x0010
SWP_FRAMECHANGED = 0x0020
SWP_SHOWWINDOW = 0x0040
# Crucial when calling SetWindowPos from Sublime's out-of-process `plugin_host`:
# posts window-pos messages asynchronously instead of synchronous cross-process
# SendMessage, preventing mutual IPC <-> Win32 message-pump deadlocks.
SWP_ASYNCWINDOWPOS = 0x4000

GWL_EXSTYLE = -20
WS_EX_TOPMOST = 0x00000008
WS_EX_LAYERED = 0x00080000
LWA_ALPHA = 0x00000002

MONITOR_DEFAULTTONEAREST = 2
SW_RESTORE = 9

MIN_OPACITY = 0.25
MAX_OPACITY = 1.0


class Win32Backend(Protocol):
    """Minimal abstract interface over `user32` operations for testability."""

    def get_dpi_for_window(self, hwnd: int) -> int: ...
    def get_window_rect(self, hwnd: int) -> Rect | None: ...
    def get_monitor_work_area(self, hwnd: int) -> Rect | None: ...
    def set_window_pos(
        self,
        hwnd: int,
        insert_after: int,
        x: int,
        y: int,
        width: int,
        height: int,
        flags: int,
    ) -> bool: ...
    def get_ex_style(self, hwnd: int) -> int: ...
    def set_ex_style(self, hwnd: int, style: int) -> int: ...
    def set_layered_alpha(self, hwnd: int, alpha: int) -> bool: ...
    def bring_to_front(self, hwnd: int) -> bool: ...


class _RECT(ctypes.Structure):
    _fields_ = [
        ("left", wintypes.LONG),
        ("top", wintypes.LONG),
        ("right", wintypes.LONG),
        ("bottom", wintypes.LONG),
    ]


class _MONITORINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("rcMonitor", _RECT),
        ("rcWork", _RECT),
        ("dwFlags", wintypes.DWORD),
    ]


class _CtypesWin32Backend:
    """Production `ctypes.windll.user32` implementation on 64-bit/32-bit Windows."""

    def __init__(self) -> None:
        user32 = ctypes.windll.user32  # type: ignore[attr-defined]
        self._user32 = user32
        ptr_size = ctypes.sizeof(ctypes.c_void_p)
        long_ptr = ctypes.c_ssize_t if ptr_size == 8 else ctypes.c_long

        self._SetWindowPos = user32.SetWindowPos
        self._SetWindowPos.argtypes = [
            wintypes.HWND,
            wintypes.HWND,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            wintypes.UINT,
        ]
        self._SetWindowPos.restype = wintypes.BOOL

        self._GetWindowRect = user32.GetWindowRect
        self._GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(_RECT)]
        self._GetWindowRect.restype = wintypes.BOOL

        self._MonitorFromWindow = user32.MonitorFromWindow
        self._MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
        self._MonitorFromWindow.restype = wintypes.HMONITOR

        self._GetMonitorInfoW = user32.GetMonitorInfoW
        self._GetMonitorInfoW.argtypes = [
            wintypes.HMONITOR,
            ctypes.POINTER(_MONITORINFO),
        ]
        self._GetMonitorInfoW.restype = wintypes.BOOL

        self._GetDpiForWindow: Any = getattr(user32, "GetDpiForWindow", None)
        if self._GetDpiForWindow is not None:
            self._GetDpiForWindow.argtypes = [wintypes.HWND]
            self._GetDpiForWindow.restype = wintypes.UINT

        get_long_name = "GetWindowLongPtrW" if ptr_size == 8 else "GetWindowLongW"
        set_long_name = "SetWindowLongPtrW" if ptr_size == 8 else "SetWindowLongW"
        self._GetWindowLongPtr = getattr(user32, get_long_name)
        self._GetWindowLongPtr.argtypes = [wintypes.HWND, ctypes.c_int]
        self._GetWindowLongPtr.restype = long_ptr

        self._SetWindowLongPtr = getattr(user32, set_long_name)
        self._SetWindowLongPtr.argtypes = [wintypes.HWND, ctypes.c_int, long_ptr]
        self._SetWindowLongPtr.restype = long_ptr

        self._SetLayeredWindowAttributes = user32.SetLayeredWindowAttributes
        self._SetLayeredWindowAttributes.argtypes = [
            wintypes.HWND,
            wintypes.COLORREF,
            wintypes.BYTE,
            wintypes.DWORD,
        ]
        self._SetLayeredWindowAttributes.restype = wintypes.BOOL

        self._IsIconic = user32.IsIconic
        self._IsIconic.argtypes = [wintypes.HWND]
        self._IsIconic.restype = wintypes.BOOL

        self._ShowWindowAsync = user32.ShowWindowAsync
        self._ShowWindowAsync.argtypes = [wintypes.HWND, ctypes.c_int]
        self._ShowWindowAsync.restype = wintypes.BOOL

        self._SetForegroundWindow = user32.SetForegroundWindow
        self._SetForegroundWindow.argtypes = [wintypes.HWND]
        self._SetForegroundWindow.restype = wintypes.BOOL

    def get_dpi_for_window(self, hwnd: int) -> int:
        if self._GetDpiForWindow is None:
            return USER_DEFAULT_SCREEN_DPI
        dpi = int(self._GetDpiForWindow(hwnd))
        return dpi if dpi > 0 else USER_DEFAULT_SCREEN_DPI

    def get_window_rect(self, hwnd: int) -> Rect | None:
        rc = _RECT()
        if not self._GetWindowRect(hwnd, ctypes.byref(rc)):
            return None
        w = int(rc.right - rc.left)
        h = int(rc.bottom - rc.top)
        if w <= 0 or h <= 0:
            return None
        return Rect(x=int(rc.left), y=int(rc.top), width=w, height=h)

    def get_monitor_work_area(self, hwnd: int) -> Rect | None:
        hmon = self._MonitorFromWindow(hwnd, MONITOR_DEFAULTTONEAREST)
        if not hmon:
            return None
        info = _MONITORINFO()
        info.cbSize = ctypes.sizeof(_MONITORINFO)
        if not self._GetMonitorInfoW(hmon, ctypes.byref(info)):
            return None
        rc = info.rcWork
        w = int(rc.right - rc.left)
        h = int(rc.bottom - rc.top)
        if w <= 0 or h <= 0:
            return None
        return Rect(x=int(rc.left), y=int(rc.top), width=w, height=h)

    def set_window_pos(
        self,
        hwnd: int,
        insert_after: int,
        x: int,
        y: int,
        width: int,
        height: int,
        flags: int,
    ) -> bool:
        # Mask signed HWND_TOPMOST (-1) / HWND_NOTOPMOST (-2) to pointer width
        ptr_mask = (1 << (ctypes.sizeof(ctypes.c_void_p) * 8)) - 1
        h_after = ctypes.c_void_p(insert_after & ptr_mask)
        return bool(
            self._SetWindowPos(hwnd, h_after, x, y, width, height, flags)
        )

    def get_ex_style(self, hwnd: int) -> int:
        return int(self._GetWindowLongPtr(hwnd, GWL_EXSTYLE))

    def set_ex_style(self, hwnd: int, style: int) -> int:
        return int(self._SetWindowLongPtr(hwnd, GWL_EXSTYLE, style))

    def set_layered_alpha(self, hwnd: int, alpha: int) -> bool:
        clamped = min(255, max(0, int(alpha)))
        return bool(
            self._SetLayeredWindowAttributes(hwnd, 0, clamped, LWA_ALPHA)
        )

    def bring_to_front(self, hwnd: int) -> bool:
        if self._IsIconic(hwnd):
            self._ShowWindowAsync(hwnd, SW_RESTORE)
        return bool(self._SetForegroundWindow(hwnd))


def _valid_hwnd(hwnd: Any) -> bool:
    return isinstance(hwnd, int) and not isinstance(hwnd, bool) and hwnd > 0


def clamp_opacity(raw: Any) -> float:
    """Normalize user-configured window opacity into `[0.25, 1.0]`."""
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        return MAX_OPACITY
    return min(MAX_OPACITY, max(MIN_OPACITY, float(raw)))


class Win32WindowController:
    """High-level safe wrapper around `Win32Backend`."""

    def __init__(self, backend: Win32Backend | None = None) -> None:
        if backend is not None:
            self._backend: Win32Backend | None = backend
        elif sys.platform == "win32":
            try:
                self._backend = _CtypesWin32Backend()
            except Exception:
                self._backend = None
        else:
            self._backend = None

    @property
    def is_supported(self) -> bool:
        return self._backend is not None

    def get_dpi(self, hwnd: int) -> int:
        if self._backend is None or not _valid_hwnd(hwnd):
            return USER_DEFAULT_SCREEN_DPI
        try:
            return self._backend.get_dpi_for_window(hwnd)
        except Exception:
            return USER_DEFAULT_SCREEN_DPI

    def get_window_rect(self, hwnd: int) -> Rect | None:
        if self._backend is None or not _valid_hwnd(hwnd):
            return None
        try:
            return self._backend.get_window_rect(hwnd)
        except Exception:
            return None

    def get_work_area(self, hwnd: int) -> Rect | None:
        if self._backend is None or not _valid_hwnd(hwnd):
            return None
        try:
            return self._backend.get_monitor_work_area(hwnd)
        except Exception:
            return None

    def apply_geometry(
        self,
        hwnd: int,
        rect: Rect | None,
        *,
        pinned: bool,
        activate: bool = False,
    ) -> bool:
        if self._backend is None or not _valid_hwnd(hwnd):
            return False
        insert_after = HWND_TOPMOST if pinned else HWND_NOTOPMOST
        flags = SWP_ASYNCWINDOWPOS | (0 if activate else SWP_NOACTIVATE)
        try:
            if rect is None:
                return self._backend.set_window_pos(
                    hwnd,
                    insert_after,
                    0,
                    0,
                    0,
                    0,
                    flags | SWP_NOMOVE | SWP_NOSIZE,
                )
            return self._backend.set_window_pos(
                hwnd,
                insert_after,
                rect.x,
                rect.y,
                rect.width,
                rect.height,
                flags | SWP_SHOWWINDOW,
            )
        except Exception:
            return False

    def set_pinned(self, hwnd: int, pinned: bool) -> bool:
        return self.apply_geometry(hwnd, None, pinned=pinned, activate=False)

    def is_pinned(self, hwnd: int) -> bool:
        if self._backend is None or not _valid_hwnd(hwnd):
            return False
        try:
            return bool(self._backend.get_ex_style(hwnd) & WS_EX_TOPMOST)
        except Exception:
            return False

    def set_opacity(self, hwnd: int, opacity: float) -> bool:
        if self._backend is None or not _valid_hwnd(hwnd):
            return False
        norm = clamp_opacity(opacity)
        try:
            ex_style = self._backend.get_ex_style(hwnd)
            if norm >= 0.999:
                if ex_style & WS_EX_LAYERED:
                    self._backend.set_layered_alpha(hwnd, 255)
                    self._backend.set_ex_style(hwnd, ex_style & ~WS_EX_LAYERED)
                return True

            alpha_byte = min(255, max(64, round(norm * 255)))
            if not (ex_style & WS_EX_LAYERED):
                self._backend.set_ex_style(hwnd, ex_style | WS_EX_LAYERED)
            return self._backend.set_layered_alpha(hwnd, alpha_byte)
        except Exception:
            return False

    def bring_to_front(self, hwnd: int) -> bool:
        if self._backend is None or not _valid_hwnd(hwnd):
            return False
        try:
            return self._backend.bring_to_front(hwnd)
        except Exception:
            return False
