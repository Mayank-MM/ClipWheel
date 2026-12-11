"""Unit tests for middle-hold state machine and hotkey parsing."""

from __future__ import annotations

import time

import pytest

from clipwheel.triggers import (
    CtrlSelectCopyStateMachine,
    MiddleHoldStateMachine,
    _CtrlSelectState,
    _HoldState,
    parse_hotkey,
)


def test_parse_hotkey_valid_and_invalid() -> None:
    mods, vk = parse_hotkey("ctrl+alt+v")
    assert mods == frozenset({"ctrl", "alt"})
    assert vk == ord("V")

    mods2, vk2 = parse_hotkey("Ctrl+Shift+F9")
    assert mods2 == frozenset({"ctrl", "shift"})
    assert vk2 == 0x78

    with pytest.raises(ValueError):
        parse_hotkey("ctrl+alt")


def test_quick_middle_click_replays_without_opening_wheel() -> None:
    events: list[tuple] = []
    sm = MiddleHoldStateMachine(
        on_open_wheel=lambda: events.append(("open",)),
        on_confirm_wheel=lambda: events.append(("confirm",)),
        on_replay_click=lambda x, y: events.append(("replay", x, y)),
        get_hold_ms=lambda: 200,
    )
    try:
        sm.on_middle_down(320, 240)
        time.sleep(0.03)
        sm.on_middle_up()
        assert sm.state == _HoldState.IDLE
        assert events == [("replay", 320, 240)]
    finally:
        sm.stop()


def test_hold_opens_wheel_and_release_confirms() -> None:
    events: list[tuple] = []
    sm = MiddleHoldStateMachine(
        on_open_wheel=lambda: events.append(("open",)),
        on_confirm_wheel=lambda: events.append(("confirm",)),
        on_replay_click=lambda x, y: events.append(("replay", x, y)),
        get_hold_ms=lambda: 80,
    )
    try:
        sm.on_middle_down(500, 400)
        time.sleep(0.14)
        assert sm.state == _HoldState.WHEEL_OPEN_HOLD
        sm.on_middle_up()
        assert sm.state == _HoldState.IDLE
        assert events == [("open",), ("confirm",)]
    finally:
        sm.stop()


def test_esc_cancel_absorbs_subsequent_middle_up() -> None:
    events: list[tuple] = []
    sm = MiddleHoldStateMachine(
        on_open_wheel=lambda: events.append(("open",)),
        on_confirm_wheel=lambda: events.append(("confirm",)),
        on_replay_click=lambda x, y: events.append(("replay", x, y)),
        get_hold_ms=lambda: 60,
    )
    try:
        sm.on_middle_down(100, 100)
        time.sleep(0.11)
        assert sm.state == _HoldState.WHEEL_OPEN_HOLD
        sm.on_external_cancel()
        assert sm.state == _HoldState.CANCELLED_WAIT_UP
        sm.on_middle_up()
        assert sm.state == _HoldState.IDLE
        assert events == [("open",)]
    finally:
        sm.stop()


def test_ctrl_drag_select_copies_on_release() -> None:
    events: list[str] = []
    sm = CtrlSelectCopyStateMachine(
        is_enabled=lambda: True,
        is_blocked=lambda: False,
        get_min_drag_px=lambda: 6,
        on_selecting=lambda: events.append("selecting"),
        on_copy_selection=lambda: events.append("copy"),
        on_cancelled=lambda: events.append("cancel"),
    )
    try:
        sm.on_ctrl_down()
        assert sm.state == _CtrlSelectState.CTRL_HELD

        # Quick Ctrl+Click without drag must NOT copy
        sm.on_left_down(200, 200)
        sm.on_left_up(201, 201)
        assert sm.state == _CtrlSelectState.CTRL_HELD
        assert events == []

        # Ctrl+Drag >= 6px copies on mouse release
        sm.on_left_down(200, 200)
        sm.on_mouse_move(240, 204)
        assert sm.state == _CtrlSelectState.DRAGGING
        assert events == ["selecting"]
        sm.on_left_up(240, 204)
        assert sm.state == _CtrlSelectState.CTRL_HELD
        assert events == ["selecting", "copy"]

        sm.on_ctrl_up()
        assert sm.state == _CtrlSelectState.IDLE
    finally:
        sm.stop()


def test_ctrl_select_suppressed_on_ctrl_c_and_handles_early_ctrl_up() -> None:
    events: list[str] = []
    sm = CtrlSelectCopyStateMachine(
        is_enabled=lambda: True,
        is_blocked=lambda: False,
        get_min_drag_px=lambda: 6,
        on_selecting=lambda: events.append("selecting"),
        on_copy_selection=lambda: events.append("copy"),
        on_cancelled=lambda: events.append("cancel"),
    )
    try:
        # Pressing another key suppresses Ctrl+select for that hold
        sm.on_ctrl_down()
        sm.on_other_input()
        assert sm.state == _CtrlSelectState.SUPPRESSED_COMBO
        sm.on_left_down(100, 100)
        sm.on_mouse_move(160, 100)
        sm.on_left_up(160, 100)
        assert events == []
        sm.on_ctrl_up()
        assert sm.state == _CtrlSelectState.IDLE

        # Lifting Ctrl slightly before LMB release after dragging still copies
        sm.on_ctrl_down()
        sm.on_left_down(100, 100)
        sm.on_mouse_move(180, 100)
        sm.on_ctrl_up()
        assert sm.state == _CtrlSelectState.FINISHING_DRAG
        sm.on_left_up(180, 100)
        assert sm.state == _CtrlSelectState.IDLE
        assert events == ["selecting", "copy"]
    finally:
        sm.stop()
