"""Pure-Python window geometry, DPI scaling, cascading, and monitor clamping."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Sequence

USER_DEFAULT_SCREEN_DPI = 96
DEFAULT_WIDTH_DIP = 380
DEFAULT_HEIGHT_DIP = 460
MIN_WINDOW_WIDTH = 220
MIN_WINDOW_HEIGHT = 180
DEFAULT_CASCADE_STEP_DIP = 28
DEFAULT_EDGE_MARGIN_DIP = 48
MAX_CASCADE_SLOTS = 12

DEFAULT_STICKY_FONT_SIZE = 12
MIN_STICKY_FONT_SIZE = 8
MAX_STICKY_FONT_SIZE = 36


def _clean_font_number(val: int | float) -> int | float:
    if isinstance(val, float) and val.is_integer():
        return int(val)
    return round(val, 2) if isinstance(val, float) else int(val)


def normalize_sticky_font_size(
    raw: Any,
    *,
    default_size: int | float = DEFAULT_STICKY_FONT_SIZE,
) -> int | float | None:
    """Validate Sticky Note font size; ``None`` means inherit global editor size."""
    if raw is None:
        return None
    if isinstance(raw, (int, float)) and not isinstance(raw, bool) and raw > 0:
        clamped = min(max(raw, MIN_STICKY_FONT_SIZE), MAX_STICKY_FONT_SIZE)
        return _clean_font_number(clamped)
    clamped_default = min(
        max(default_size, MIN_STICKY_FONT_SIZE),
        MAX_STICKY_FONT_SIZE,
    )
    return _clean_font_number(clamped_default)


def step_sticky_font_size(
    current_raw: Any,
    delta: int | float,
    *,
    fallback_size: Any = DEFAULT_STICKY_FONT_SIZE,
) -> int | float:
    """Step Sticky Note font size by ``delta`` within ``[MIN, MAX]`` bounds."""
    base = normalize_sticky_font_size(current_raw)
    if base is None:
        base = normalize_sticky_font_size(fallback_size)
    if base is None:
        base = DEFAULT_STICKY_FONT_SIZE

    step_val = (
        delta
        if isinstance(delta, (int, float)) and not isinstance(delta, bool)
        else 0
    )
    clamped = min(max(base + step_val, MIN_STICKY_FONT_SIZE), MAX_STICKY_FONT_SIZE)
    return _clean_font_number(clamped)


@dataclass(frozen=True)
class Rect:
    """Screen rectangle in physical pixels."""

    x: int
    y: int
    width: int
    height: int

    @property
    def right(self) -> int:
        return self.x + self.width

    @property
    def bottom(self) -> int:
        return self.y + self.height

    def to_dict(self) -> dict[str, int]:
        return {
            "x": int(self.x),
            "y": int(self.y),
            "width": int(self.width),
            "height": int(self.height),
        }

    @classmethod
    def from_dict(cls, raw: Any) -> Rect | None:
        if not isinstance(raw, dict):
            return None
        x = raw.get("x")
        y = raw.get("y")
        width = raw.get("width")
        height = raw.get("height")
        if not all(
            isinstance(v, int) and not isinstance(v, bool)
            for v in (x, y, width, height)
        ):
            return None
        if width <= 0 or height <= 0:
            return None
        return cls(x=x, y=y, width=width, height=height)


def scale_dip_to_px(length_dip: int, dpi: int = USER_DEFAULT_SCREEN_DPI) -> int:
    """Convert Device-Independent Pixels (DIPs) to physical screen pixels."""
    effective_dpi = dpi if isinstance(dpi, int) and dpi > 0 else USER_DEFAULT_SCREEN_DPI
    return max(1, round(length_dip * effective_dpi / USER_DEFAULT_SCREEN_DPI))


def clamp_rect_to_work_area(
    rect: Rect,
    work_area: Rect,
    *,
    min_width: int = MIN_WINDOW_WIDTH,
    min_height: int = MIN_WINDOW_HEIGHT,
) -> Rect:
    """Clamp ``rect`` so it stays fully visible inside ``work_area``."""
    eff_min_w = min(max(1, min_width), max(1, work_area.width))
    eff_min_h = min(max(1, min_height), max(1, work_area.height))

    width = min(max(rect.width, eff_min_w), max(eff_min_w, work_area.width))
    height = min(max(rect.height, eff_min_h), max(eff_min_h, work_area.height))

    max_x = max(work_area.x, work_area.right - width)
    max_y = max(work_area.y, work_area.bottom - height)

    x = min(max(rect.x, work_area.x), max_x)
    y = min(max(rect.y, work_area.y), max_y)
    return Rect(x=x, y=y, width=width, height=height)


def compute_initial_rect(
    *,
    work_area: Rect,
    default_width_dip: int = DEFAULT_WIDTH_DIP,
    default_height_dip: int = DEFAULT_HEIGHT_DIP,
    dpi: int = USER_DEFAULT_SCREEN_DPI,
    existing_rects: Sequence[Rect] = (),
    cascade_step_dip: int = DEFAULT_CASCADE_STEP_DIP,
    margin_dip: int = DEFAULT_EDGE_MARGIN_DIP,
) -> Rect:
    """Compute a clean top-right sticky note rectangle with multi-window cascading."""
    width = scale_dip_to_px(default_width_dip, dpi)
    height = scale_dip_to_px(default_height_dip, dpi)
    step = max(12, scale_dip_to_px(cascade_step_dip, dpi))
    margin = max(0, scale_dip_to_px(margin_dip, dpi))
    min_w = scale_dip_to_px(MIN_WINDOW_WIDTH, dpi)
    min_h = scale_dip_to_px(MIN_WINDOW_HEIGHT, dpi)

    base_x = work_area.right - width - margin
    base_y = work_area.y + margin
    threshold = max(12, step // 2)

    for slot in range(MAX_CASCADE_SLOTS):
        # Step inward (left & down) from top-right so cascaded windows stay visible
        cand = clamp_rect_to_work_area(
            Rect(
                x=base_x - slot * step,
                y=base_y + slot * step,
                width=width,
                height=height,
            ),
            work_area,
            min_width=min_w,
            min_height=min_h,
        )
        occupied = any(
            abs(other.x - cand.x) < threshold and abs(other.y - cand.y) < threshold
            for other in existing_rects
        )
        if not occupied:
            return cand

    return clamp_rect_to_work_area(
        Rect(x=base_x, y=base_y, width=width, height=height),
        work_area,
        min_width=min_w,
        min_height=min_h,
    )
