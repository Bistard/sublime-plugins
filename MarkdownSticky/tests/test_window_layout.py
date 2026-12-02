"""Unit tests for `MarkdownSticky.core.window_layout`."""

from __future__ import annotations

import unittest

from core.window_layout import (
    DEFAULT_STICKY_FONT_SIZE,
    MAX_STICKY_FONT_SIZE,
    MIN_STICKY_FONT_SIZE,
    Rect,
    clamp_rect_to_work_area,
    compute_initial_rect,
    normalize_sticky_font_size,
    scale_dip_to_px,
    step_sticky_font_size,
)


class TestWindowLayout(unittest.TestCase):
    def test_rect_roundtrip_and_validation(self) -> None:
        rc = Rect(x=120, y=80, width=380, height=460)
        self.assertEqual(rc.right, 500)
        self.assertEqual(rc.bottom, 540)
        self.assertEqual(Rect.from_dict(rc.to_dict()), rc)

        self.assertIsNone(Rect.from_dict(None))
        self.assertIsNone(Rect.from_dict({"x": True, "y": 0, "width": 300, "height": 300}))
        self.assertIsNone(Rect.from_dict({"x": 0, "y": 0, "width": 0, "height": 300}))

    def test_dpi_scaling(self) -> None:
        self.assertEqual(scale_dip_to_px(380, 96), 380)
        self.assertEqual(scale_dip_to_px(380, 144), 570)
        self.assertEqual(scale_dip_to_px(380, 192), 760)
        self.assertEqual(scale_dip_to_px(380, 0), 380)

    def test_clamp_rect_handles_unplugged_monitor_coords(self) -> None:
        work = Rect(x=0, y=0, width=1920, height=1040)
        offscreen = Rect(x=2600, y=-300, width=400, height=500)
        clamped = clamp_rect_to_work_area(offscreen, work)
        self.assertEqual(clamped, Rect(x=1520, y=0, width=400, height=500))

        huge = Rect(x=-50, y=-50, width=3000, height=2000)
        shrunk = clamp_rect_to_work_area(huge, work)
        self.assertEqual(shrunk, work)

    def test_initial_rect_top_right_and_cascading(self) -> None:
        work = Rect(x=0, y=0, width=1920, height=1040)
        r1 = compute_initial_rect(work_area=work, dpi=96, existing_rects=())
        self.assertEqual(r1, Rect(x=1920 - 380 - 48, y=48, width=380, height=460))

        r2 = compute_initial_rect(work_area=work, dpi=96, existing_rects=(r1,))
        self.assertLess(r2.x, r1.x)
        self.assertGreater(r2.y, r1.y)

    def test_sticky_font_size_normalization_and_stepping(self) -> None:
        self.assertEqual(DEFAULT_STICKY_FONT_SIZE, 12)
        self.assertIsNone(normalize_sticky_font_size(None))
        self.assertEqual(normalize_sticky_font_size(12), 12)
        self.assertEqual(normalize_sticky_font_size(12.0), 12)
        self.assertEqual(normalize_sticky_font_size(12.5), 12.5)
        self.assertEqual(normalize_sticky_font_size(3), MIN_STICKY_FONT_SIZE)
        self.assertEqual(normalize_sticky_font_size(99), MAX_STICKY_FONT_SIZE)
        self.assertEqual(normalize_sticky_font_size("bad"), DEFAULT_STICKY_FONT_SIZE)
        self.assertEqual(normalize_sticky_font_size(True), DEFAULT_STICKY_FONT_SIZE)

        self.assertEqual(step_sticky_font_size(12, 1), 13)
        self.assertEqual(step_sticky_font_size(12, -1), 11)
        self.assertEqual(step_sticky_font_size(None, -1, fallback_size=15), 14)
        self.assertEqual(step_sticky_font_size(MIN_STICKY_FONT_SIZE, -5), MIN_STICKY_FONT_SIZE)
        self.assertEqual(step_sticky_font_size(MAX_STICKY_FONT_SIZE, 5), MAX_STICKY_FONT_SIZE)


if __name__ == "__main__":
    unittest.main()
