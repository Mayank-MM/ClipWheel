"""Unit tests for radial wheel slice geometry and paging math."""

from __future__ import annotations

from clipwheel.ui.wheel_math import (
    capture_action_from_offset,
    clamp_wheel_center,
    normalize_cw_delta,
    slice_index_from_offset,
    slice_point,
    total_pages,
)


def test_slice_index_clockwise_from_top() -> None:
    # Dead zone cancels (-1)
    assert slice_index_from_offset(0, 0, 8, 50) == -1
    assert slice_index_from_offset(20, 20, 8, 50) == -1

    # 8 slices: 0=Top(12), 1=TR, 2=Right(3), 3=BR, 4=Bottom(6), 5=BL, 6=Left(9), 7=TL
    assert slice_index_from_offset(0, -100, 8, 50) == 0
    assert slice_index_from_offset(100, -100, 8, 50) == 1
    assert slice_index_from_offset(100, 0, 8, 50) == 2
    assert slice_index_from_offset(100, 100, 8, 50) == 3
    assert slice_index_from_offset(0, 100, 8, 50) == 4
    assert slice_index_from_offset(-100, 100, 8, 50) == 5
    assert slice_index_from_offset(-100, 0, 8, 50) == 6
    assert slice_index_from_offset(-100, -100, 8, 50) == 7


def test_clamp_wheel_center_near_edges() -> None:
    cx, cy = clamp_wheel_center(20, 15, 1920, 1080, 200, margin=18)
    assert cx == 218
    assert cy == 218

    cx2, cy2 = clamp_wheel_center(960, 540, 1920, 1080, 200, margin=18)
    assert (cx2, cy2) == (960, 540)


def test_total_pages() -> None:
    assert total_pages(0, 8) == 1
    assert total_pages(8, 8) == 1
    assert total_pages(9, 8) == 2
    assert total_pages(16, 8) == 2
    assert total_pages(17, 8) == 3


def test_capture_dock_hit_testing() -> None:
    outer_r = 200.0
    # Inside main wheel slices never triggers outer capture dock
    assert capture_action_from_offset(0.0, -150.0, outer_r) is None
    assert capture_action_from_offset(*slice_point(0, 0, outer_r, 43.0), outer_r) is None

    # Pushing outside main wheel at top selects 'screenshot'
    assert capture_action_from_offset(0.0, -(outer_r + 32.0), outer_r) == "screenshot"

    # Pushing outside main wheel top-right (~43 deg) selects 'record'
    rx, ry = slice_point(0.0, 0.0, outer_r + 32.0, 43.0)
    assert capture_action_from_offset(rx, ry, outer_r) == "record"

    # Pushing outside main wheel elsewhere (e.g. bottom or left) stays on main slices
    assert capture_action_from_offset(0.0, outer_r + 45.0, outer_r) is None
    assert capture_action_from_offset(-(outer_r + 45.0), 0.0, outer_r) is None
    assert abs(normalize_cw_delta(355.0, 5.0) + 10.0) < 1e-6
