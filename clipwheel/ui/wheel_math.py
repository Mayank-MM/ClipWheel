"""Pure geometry and paging math for the radial wheel."""

from __future__ import annotations

import math


def slice_index_from_offset(
    dx: float,
    dy: float,
    num_slices: int,
    dead_zone_radius: float,
) -> int:
    """Return 0-based slice index clockwise from 12 o'clock, or -1 in dead zone."""
    if num_slices <= 0:
        return -1
    dist = math.hypot(dx, dy)
    if dist < dead_zone_radius:
        return -1
    # Clockwise angle from straight up (0, -1): 0 deg = top, 90 = right, 180 = bottom.
    angle_deg = (math.degrees(math.atan2(dx, -dy)) + 360.0) % 360.0
    span = 360.0 / num_slices
    idx = int(((angle_deg + span * 0.5) % 360.0) // span) % num_slices
    return idx


def slice_center_angle_cw(index: int, num_slices: int) -> float:
    """Return center angle in degrees clockwise from 12 o'clock for slice index."""
    if num_slices <= 0:
        return 0.0
    return (index * (360.0 / num_slices)) % 360.0


def slice_point(cx: float, cy: float, radius: float, cw_angle_deg: float) -> tuple[float, float]:
    """Convert polar (radius, clockwise degrees from top) to Cartesian screen coords."""
    rad = math.radians(cw_angle_deg)
    return cx + radius * math.sin(rad), cy - radius * math.cos(rad)


def clamp_wheel_center(
    cursor_x: float,
    cursor_y: float,
    screen_w: float,
    screen_h: float,
    outer_radius: float,
    margin: float = 18.0,
) -> tuple[float, float]:
    """Keep the entire wheel inside screen bounds while staying centered on cursor when possible."""
    pad = outer_radius + margin
    if screen_w <= pad * 2:
        cx = screen_w * 0.5
    else:
        cx = max(pad, min(screen_w - pad, cursor_x))

    if screen_h <= pad * 2:
        cy = screen_h * 0.5
    else:
        cy = max(pad, min(screen_h - pad, cursor_y))
    return cx, cy


def total_pages(total_items: int, page_size: int) -> int:
    """Compute number of wheel pages (>= 1)."""
    if page_size <= 0 or total_items <= 0:
        return 1
    return (total_items + page_size - 1) // page_size
