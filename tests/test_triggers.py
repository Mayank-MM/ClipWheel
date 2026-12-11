"""Unit tests for middle-hold state machine and hotkey parsing."""

from __future__ import annotations

import time

import pytest

from clipwheel.triggers import MiddleHoldStateMachine, _HoldState, parse_hotkey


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
