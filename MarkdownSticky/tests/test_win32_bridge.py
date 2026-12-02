"""Unit tests for `MarkdownSticky.core.win32_bridge`."""

from __future__ import annotations

import ctypes
import sys
import threading
import time
import unittest
from ctypes import wintypes

from core.win32_bridge import (
    HWND_NOTOPMOST,
    HWND_TOPMOST,
    SWP_ASYNCWINDOWPOS,
    SWP_NOMOVE,
    SWP_NOSIZE,
    WS_EX_LAYERED,
    WS_EX_TOPMOST,
    Win32WindowController,
    clamp_opacity,
)
from core.window_layout import Rect


class _FakeWin32Backend:
    def __init__(self) -> None:
        self.dpi = 144
        self.rect = Rect(x=100, y=120, width=380, height=460)
        self.work_area = Rect(x=0, y=0, width=2560, height=1400)
        self.ex_style = 0
        self.alpha = 255
        self.pos_calls: list[tuple[int, int, int, int, int, int, int]] = []
        self.fronted: list[int] = []

    def get_dpi_for_window(self, hwnd: int) -> int:
        return self.dpi

    def get_window_rect(self, hwnd: int) -> Rect | None:
        return self.rect

    def get_monitor_work_area(self, hwnd: int) -> Rect | None:
        return self.work_area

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
        self.pos_calls.append((hwnd, insert_after, x, y, width, height, flags))
        if insert_after == HWND_TOPMOST:
            self.ex_style |= WS_EX_TOPMOST
        elif insert_after == HWND_NOTOPMOST:
            self.ex_style &= ~WS_EX_TOPMOST
        if not (flags & SWP_NOMOVE) and not (flags & SWP_NOSIZE):
            self.rect = Rect(x=x, y=y, width=width, height=height)
        return True

    def get_ex_style(self, hwnd: int) -> int:
        return self.ex_style

    def set_ex_style(self, hwnd: int, style: int) -> int:
        prev = self.ex_style
        self.ex_style = style
        return prev

    def set_layered_alpha(self, hwnd: int, alpha: int) -> bool:
        self.alpha = alpha
        return True

    def bring_to_front(self, hwnd: int) -> bool:
        self.fronted.append(hwnd)
        return True


class TestWin32Bridge(unittest.TestCase):
    def test_pin_geometry_and_opacity_lifecycle(self) -> None:
        fake = _FakeWin32Backend()
        ctrl = Win32WindowController(backend=fake)
        hwnd = 0x102030

        self.assertTrue(ctrl.is_supported)
        self.assertEqual(ctrl.get_dpi(hwnd), 144)
        self.assertFalse(ctrl.is_pinned(hwnd))

        target = Rect(x=400, y=200, width=420, height=500)
        self.assertTrue(ctrl.apply_geometry(hwnd, target, pinned=True, activate=True))
        self.assertTrue(ctrl.is_pinned(hwnd))
        self.assertEqual(ctrl.get_window_rect(hwnd), target)
        self.assertTrue(bool(fake.pos_calls[-1][6] & SWP_ASYNCWINDOWPOS))

        self.assertTrue(ctrl.set_pinned(hwnd, False))
        self.assertFalse(ctrl.is_pinned(hwnd))
        self.assertEqual(fake.pos_calls[-1][1], HWND_NOTOPMOST)
        self.assertTrue(bool(fake.pos_calls[-1][6] & SWP_ASYNCWINDOWPOS))

        # Opacity < 1 enables WS_EX_LAYERED; restoring 1.0 removes WS_EX_LAYERED
        self.assertTrue(ctrl.set_opacity(hwnd, 0.8))
        self.assertTrue(bool(fake.ex_style & WS_EX_LAYERED))
        self.assertEqual(fake.alpha, round(0.8 * 255))

        self.assertTrue(ctrl.set_opacity(hwnd, 1.0))
        self.assertFalse(bool(fake.ex_style & WS_EX_LAYERED))
        self.assertEqual(fake.alpha, 255)

        self.assertTrue(ctrl.bring_to_front(hwnd))
        self.assertEqual(fake.fronted, [hwnd])

    def test_unsupported_or_invalid_hwnd_graceful_fallback(self) -> None:
        ctrl = Win32WindowController(backend=None)
        ctrl._backend = None  # Force unsupported platform state
        self.assertFalse(ctrl.is_supported)
        self.assertFalse(ctrl.set_pinned(123, True))
        self.assertIsNone(ctrl.get_window_rect(123))
        self.assertEqual(clamp_opacity(-5), 0.25)
        self.assertEqual(clamp_opacity(2.0), 1.0)
        self.assertEqual(clamp_opacity("bad"), 1.0)

    @unittest.skipUnless(sys.platform == "win32", "Windows live HWND deadlock regression test")
    def test_live_hwnd_does_not_deadlock_when_owner_thread_blocks(self) -> None:
        user32 = ctypes.windll.user32
        user32.CreateWindowExW.restype = wintypes.HWND

        ready = threading.Event()
        wake_owner = threading.Event()
        state: dict[str, int] = {}

        def _owner_ui_thread() -> None:
            hwnd = int(
                user32.CreateWindowExW(
                    0, "STATIC", "sticky_test", 0, 0, 0, 640, 480, None, None, None, None
                )
            )
            state["hwnd"] = hwnd
            ready.set()
            # Simulate `sublime_text.exe` UI thread blocked on `plugin_host` IPC
            wake_owner.wait(timeout=2.0)
            msg = wintypes.MSG()
            while user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 1):
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))
            user32.DestroyWindow(wintypes.HWND(hwnd))

        owner = threading.Thread(target=_owner_ui_thread, daemon=True)
        owner.start()
        self.assertTrue(ready.wait(timeout=2.0))

        ctrl = Win32WindowController()
        target = Rect(x=180, y=140, width=380, height=460)
        t0 = time.perf_counter()
        ok = ctrl.apply_geometry(state["hwnd"], target, pinned=True, activate=False)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0

        wake_owner.set()
        owner.join(timeout=2.0)

        self.assertTrue(ok)
        # Without SWP_ASYNCWINDOWPOS this would block until wake_owner timeout (~2000ms)
        self.assertLess(elapsed_ms, 200.0)


if __name__ == "__main__":
    unittest.main()
