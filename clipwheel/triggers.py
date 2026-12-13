"""Global mouse (middle-hold) and keyboard (hotkey, Esc, Tab) triggers via pynput."""

from __future__ import annotations

import ctypes
from enum import Enum, auto
import math
import threading
from typing import Callable, Optional

from PySide6.QtCore import QObject, Signal
from pynput import keyboard, mouse

from clipwheel.config import Settings
from clipwheel.platform.base import PlatformBackend
from clipwheel.platform.win32 import SYNTHETIC_INPUT_TAG


WM_MOUSEMOVE = 0x0200
WM_LBUTTONDOWN = 0x0201
WM_LBUTTONUP = 0x0202
WM_RBUTTONDOWN = 0x0204
WM_MBUTTONDOWN = 0x0207
WM_MBUTTONUP = 0x0208
WM_MOUSEWHEEL = 0x020A
WM_XBUTTONDOWN = 0x020B
WM_XBUTTONUP = 0x020C
XBUTTON1 = 1

WM_KEYDOWN = 0x0100
WM_KEYUP = 0x0101
WM_SYSKEYDOWN = 0x0104
WM_SYSKEYUP = 0x0105

VK_TAB = 0x09
VK_ESCAPE = 0x1B
VK_SPACE = 0x20
VK_DELETE = 0x2E
VK_SHIFT = 0x10
VK_LSHIFT = 0xA0
VK_RSHIFT = 0xA1
VK_CONTROL = 0x11
VK_LCONTROL = 0xA2
VK_RCONTROL = 0xA3
VK_MENU = 0x12
VK_LMENU = 0xA4
VK_RMENU = 0xA5
VK_LWIN = 0x5B
VK_RWIN = 0x5C

MODIFIER_VKS = {
    VK_SHIFT: "shift",
    VK_LSHIFT: "shift",
    VK_RSHIFT: "shift",
    VK_CONTROL: "ctrl",
    VK_LCONTROL: "ctrl",
    VK_RCONTROL: "ctrl",
    VK_MENU: "alt",
    VK_LMENU: "alt",
    VK_RMENU: "alt",
    VK_LWIN: "win",
    VK_RWIN: "win",
}

SPECIAL_KEY_VKS = {
    "space": 0x20,
    "insert": 0x2D,
    "ins": 0x2D,
    "home": 0x24,
    "end": 0x23,
    "pageup": 0x21,
    "pagedown": 0x22,
    "grave": 0xC0,
    "`": 0xC0,
    **{f"f{i}": 0x6F + i for i in range(1, 13)},
}


def parse_hotkey(spec: str) -> tuple[frozenset[str], int]:
    """Parse a hotkey string like 'ctrl+alt+v' into (modifiers, vk_code)."""
    parts = [p.strip().lower() for p in spec.split("+") if p.strip()]
    if not parts:
        raise ValueError("Empty hotkey")
    mods: set[str] = set()
    key_vk: Optional[int] = None
    for part in parts:
        if part in ("ctrl", "control"):
            mods.add("ctrl")
        elif part in ("alt", "menu"):
            mods.add("alt")
        elif part == "shift":
            mods.add("shift")
        elif part in ("win", "super", "meta"):
            mods.add("win")
        elif len(part) == 1 and ("a" <= part <= "z" or "0" <= part <= "9"):
            key_vk = ord(part.upper())
        elif part in SPECIAL_KEY_VKS:
            key_vk = SPECIAL_KEY_VKS[part]
        else:
            raise ValueError(f"Unsupported key token: {part}")

    if key_vk is None:
        raise ValueError(f"No primary key found in hotkey: {spec}")
    return frozenset(mods), key_vk


class _HoldState(Enum):
    IDLE = auto()
    PENDING_HOLD = auto()
    WHEEL_OPEN_HOLD = auto()
    CANCELLED_WAIT_UP = auto()


class MiddleHoldStateMachine:
    """Testable state machine for middle-button hold vs quick middle-click."""

    def __init__(
        self,
        on_open_wheel: Callable[[], None],
        on_confirm_wheel: Callable[[], None],
        on_replay_click: Callable[[int, int], None],
        get_hold_ms: Callable[[], int],
    ) -> None:
        self._on_open_wheel = on_open_wheel
        self._on_confirm_wheel = on_confirm_wheel
        self._on_replay_click = on_replay_click
        self._get_hold_ms = get_hold_ms

        self._lock = threading.Lock()
        self._state = _HoldState.IDLE
        self._down_pos = (0, 0)
        self._timer: Optional[threading.Timer] = None

    @property
    def state(self) -> _HoldState:
        with self._lock:
            return self._state

    def on_middle_down(self, x: int, y: int) -> None:
        with self._lock:
            if self._timer is not None:
                self._timer.cancel()
                self._timer = None
            self._state = _HoldState.PENDING_HOLD
            self._down_pos = (x, y)
            delay_sec = max(0.05, self._get_hold_ms() / 1000.0)
            timer = threading.Timer(delay_sec, self._on_hold_elapsed)
            timer.daemon = True
            self._timer = timer
            timer.start()

    def _on_hold_elapsed(self) -> None:
        fire_open = False
        with self._lock:
            if self._state == _HoldState.PENDING_HOLD:
                self._state = _HoldState.WHEEL_OPEN_HOLD
                self._timer = None
                fire_open = True
        if fire_open:
            self._on_open_wheel()

    def on_middle_up(self) -> None:
        replay_pos: Optional[tuple[int, int]] = None
        confirm = False
        with self._lock:
            if self._timer is not None:
                self._timer.cancel()
                self._timer = None

            if self._state == _HoldState.PENDING_HOLD:
                replay_pos = self._down_pos
            elif self._state == _HoldState.WHEEL_OPEN_HOLD:
                confirm = True
            self._state = _HoldState.IDLE

        if replay_pos is not None:
            self._on_replay_click(replay_pos[0], replay_pos[1])
        elif confirm:
            self._on_confirm_wheel()

    def on_external_cancel(self) -> None:
        """Called when Esc cancels a wheel that was opened by holding middle button."""
        with self._lock:
            if self._timer is not None:
                self._timer.cancel()
                self._timer = None
            if self._state == _HoldState.WHEEL_OPEN_HOLD:
                self._state = _HoldState.CANCELLED_WAIT_UP

    def stop(self) -> None:
        with self._lock:
            if self._timer is not None:
                self._timer.cancel()
                self._timer = None
            self._state = _HoldState.IDLE


class _CtrlSelectState(Enum):
    IDLE = auto()
    CTRL_HELD = auto()
    DRAGGING = auto()
    FINISHING_DRAG = auto()
    SUPPRESSED_COMBO = auto()


class CtrlSelectCopyStateMachine:
    """Testable state machine: hold Ctrl and drag-select text to auto-copy on mouse release."""

    def __init__(
        self,
        is_enabled: Callable[[], bool],
        is_blocked: Callable[[], bool],
        get_min_drag_px: Callable[[], int],
        on_selecting: Callable[[], None],
        on_copy_selection: Callable[[], None],
        on_cancelled: Callable[[], None],
    ) -> None:
        self._is_enabled = is_enabled
        self._is_blocked = is_blocked
        self._get_min_drag_px = get_min_drag_px
        self._on_selecting = on_selecting
        self._on_copy_selection = on_copy_selection
        self._on_cancelled = on_cancelled

        self._lock = threading.Lock()
        self._state = _CtrlSelectState.IDLE
        self._start_pos = (0, 0)
        self._dragged = False

    @property
    def state(self) -> _CtrlSelectState:
        with self._lock:
            return self._state

    def on_ctrl_down(self) -> None:
        with self._lock:
            if self._state != _CtrlSelectState.IDLE:
                return
            if not self._is_enabled() or self._is_blocked():
                return
            self._state = _CtrlSelectState.CTRL_HELD
            self._dragged = False

    def on_left_down(self, x: int, y: int) -> None:
        with self._lock:
            if self._state != _CtrlSelectState.CTRL_HELD:
                return
            if not self._is_enabled() or self._is_blocked():
                self._state = _CtrlSelectState.IDLE
                return
            self._state = _CtrlSelectState.DRAGGING
            self._start_pos = (x, y)
            self._dragged = False

    def on_mouse_move(self, x: int, y: int) -> None:
        fire_selecting = False
        with self._lock:
            if self._state not in (_CtrlSelectState.DRAGGING, _CtrlSelectState.FINISHING_DRAG):
                return
            if not self._dragged:
                dist = math.hypot(x - self._start_pos[0], y - self._start_pos[1])
                if dist >= max(3, self._get_min_drag_px()):
                    self._dragged = True
                    fire_selecting = True
        if fire_selecting:
            self._on_selecting()

    def on_left_up(self, x: int, y: int) -> None:
        fire_copy = False
        fire_cancel = False
        with self._lock:
            if self._state == _CtrlSelectState.DRAGGING:
                dist = math.hypot(x - self._start_pos[0], y - self._start_pos[1])
                dragged = self._dragged or (dist >= max(3, self._get_min_drag_px()))
                self._dragged = False
                self._state = _CtrlSelectState.CTRL_HELD
                if dragged and self._is_enabled() and not self._is_blocked():
                    fire_copy = True
            elif self._state == _CtrlSelectState.FINISHING_DRAG:
                dist = math.hypot(x - self._start_pos[0], y - self._start_pos[1])
                dragged = self._dragged or (dist >= max(3, self._get_min_drag_px()))
                self._dragged = False
                self._state = _CtrlSelectState.IDLE
                if dragged and self._is_enabled() and not self._is_blocked():
                    fire_copy = True
                else:
                    fire_cancel = True
        if fire_copy:
            self._on_copy_selection()
        elif fire_cancel:
            self._on_cancelled()

    def on_other_input(self) -> None:
        cancel_badge = False
        with self._lock:
            if self._state != _CtrlSelectState.IDLE:
                cancel_badge = self._dragged
                self._dragged = False
                if self._state != _CtrlSelectState.SUPPRESSED_COMBO:
                    self._state = _CtrlSelectState.SUPPRESSED_COMBO
        if cancel_badge:
            self._on_cancelled()

    def on_ctrl_up(self) -> None:
        cancel_badge = False
        with self._lock:
            if self._state == _CtrlSelectState.DRAGGING and self._dragged:
                self._state = _CtrlSelectState.FINISHING_DRAG
                return
            cancel_badge = self._dragged
            self._dragged = False
            self._state = _CtrlSelectState.IDLE
        if cancel_badge:
            self._on_cancelled()

    def stop(self) -> None:
        with self._lock:
            self._dragged = False
            self._state = _CtrlSelectState.IDLE


class TriggerManager(QObject):
    """Global mouse/keyboard listener emitting thread-safe Qt signals."""

    open_wheel_requested = Signal(bool)  # hold_mode
    open_apps_wheel_requested = Signal(bool)  # hold_mode
    confirm_wheel_requested = Signal()
    cancel_wheel_requested = Signal()
    toggle_mode_requested = Signal()
    page_requested = Signal(int)  # +1 next, -1 prev
    cursor_moved = Signal(int, int)
    delete_slice_requested = Signal()
    ctrl_held_changed = Signal(bool)
    ctrl_select_dragging = Signal()
    ctrl_select_copy_requested = Signal()
    ctrl_select_cancelled = Signal()

    def __init__(
        self,
        platform: PlatformBackend,
        get_settings: Callable[[], Settings],
        is_wheel_open: Callable[[], bool],
    ) -> None:
        super().__init__(None)
        self._platform = platform
        self._get_settings = get_settings
        self._is_wheel_open = is_wheel_open

        self._mouse_listener: Optional[mouse.Listener] = None
        self._key_listener: Optional[keyboard.Listener] = None
        self._pressed_mods: set[str] = set()
        self._ctrl_vks_down: set[int] = set()
        self._hotkey_mods: frozenset[str] = frozenset({"ctrl", "alt"})
        self._hotkey_vk: int = ord("V")
        self._apps_hotkey_mods: frozenset[str] = frozenset({"ctrl", "alt"})
        self._apps_hotkey_vk: int = ord("A")
        self.reload_hotkey()

        self._hold_sm = MiddleHoldStateMachine(
            on_open_wheel=lambda: self.open_wheel_requested.emit(True),
            on_confirm_wheel=lambda: self.confirm_wheel_requested.emit(),
            on_replay_click=lambda x, y: self._replay_click_async(self._platform.send_middle_click, x, y),
            get_hold_ms=lambda: self._get_settings().hold_threshold_ms,
        )
        self._x1_hold_sm = MiddleHoldStateMachine(
            on_open_wheel=lambda: self.open_apps_wheel_requested.emit(True),
            on_confirm_wheel=lambda: self.confirm_wheel_requested.emit(),
            on_replay_click=lambda x, y: self._replay_click_async(self._platform.send_x1_click, x, y),
            get_hold_ms=lambda: self._get_settings().hold_threshold_ms,
        )
        self._select_sm = CtrlSelectCopyStateMachine(
            is_enabled=lambda: self._get_settings().ctrl_select_copy_enabled and not self._get_settings().paused,
            is_blocked=self._is_wheel_open,
            get_min_drag_px=lambda: self._get_settings().ctrl_select_min_drag_px,
            on_selecting=lambda: self.ctrl_select_dragging.emit(),
            on_copy_selection=lambda: self.ctrl_select_copy_requested.emit(),
            on_cancelled=lambda: self.ctrl_select_cancelled.emit(),
        )

    def reload_hotkey(self) -> None:
        s = self._get_settings()
        try:
            mods, vk = parse_hotkey(s.hotkey)
            self._hotkey_mods = mods
            self._hotkey_vk = vk
        except ValueError:
            self._hotkey_mods = frozenset({"ctrl", "alt"})
            self._hotkey_vk = ord("V")

        try:
            amods, avk = parse_hotkey(s.apps_hotkey)
            self._apps_hotkey_mods = amods
            self._apps_hotkey_vk = avk
        except ValueError:
            self._apps_hotkey_mods = frozenset({"ctrl", "alt"})
            self._apps_hotkey_vk = ord("A")

    def start(self) -> None:
        if self._mouse_listener is None:
            self._mouse_listener = mouse.Listener(
                on_move=self._on_mouse_move,
                win32_event_filter=self._mouse_event_filter,
            )
            self._mouse_listener.start()

        if self._key_listener is None:
            self._key_listener = keyboard.Listener(
                win32_event_filter=self._key_event_filter,
            )
            self._key_listener.start()

    def stop(self) -> None:
        self._hold_sm.stop()
        self._x1_hold_sm.stop()
        self._select_sm.stop()
        if self._mouse_listener is not None:
            try:
                self._mouse_listener.stop()
            except Exception:
                pass
            self._mouse_listener = None
        if self._key_listener is not None:
            try:
                self._key_listener.stop()
            except Exception:
                pass
            self._key_listener = None

    def notify_wheel_cancelled(self) -> None:
        self._hold_sm.on_external_cancel()
        self._x1_hold_sm.on_external_cancel()

    def _replay_click_async(self, sender_fn: Callable[[int, int, int], bool], x: int, y: int) -> None:
        # Must run outside WH_MOUSE_LL hook callback to avoid stalling Windows input.
        t = threading.Thread(
            target=sender_fn,
            args=(x, y, SYNTHETIC_INPUT_TAG),
            daemon=True,
        )
        t.start()

    def _on_mouse_move(self, x: int, y: int) -> None:
        ix, iy = int(x), int(y)
        if self._is_wheel_open():
            self.cursor_moved.emit(ix, iy)
        else:
            self._select_sm.on_mouse_move(ix, iy)

    def _mouse_event_filter(self, msg: int, data: object) -> bool:
        settings = self._get_settings()
        middle_enabled = settings.trigger_mode in ("middle_hold", "both")

        # Never intercept our own replayed synthetic middle-clicks.
        extra = getattr(data, "dwExtraInfo", 0) or 0
        if int(extra) == SYNTHETIC_INPUT_TAG:
            return True

        if msg == WM_LBUTTONDOWN:
            pt = getattr(data, "pt", None)
            x = int(pt.x) if pt is not None else 0
            y = int(pt.y) if pt is not None else 0
            self._select_sm.on_left_down(x, y)
            return True

        if msg == WM_LBUTTONUP:
            pt = getattr(data, "pt", None)
            x = int(pt.x) if pt is not None else 0
            y = int(pt.y) if pt is not None else 0
            self._select_sm.on_left_up(x, y)
            return True

        if msg in (WM_RBUTTONDOWN, WM_MBUTTONDOWN, WM_XBUTTONDOWN):
            self._select_sm.on_other_input()

        if msg == WM_MBUTTONDOWN:
            if not middle_enabled:
                return True
            if self._is_wheel_open():
                return True
            pt = getattr(data, "pt", None)
            x = int(pt.x) if pt is not None else 0
            y = int(pt.y) if pt is not None else 0
            self._hold_sm.on_middle_down(x, y)
            if self._mouse_listener is not None:
                self._mouse_listener.suppress_event()
            return False

        if msg == WM_MBUTTONUP:
            if self._hold_sm.state != _HoldState.IDLE:
                self._hold_sm.on_middle_up()
                if self._mouse_listener is not None:
                    self._mouse_listener.suppress_event()
                return False
            return True

        x_btn = (int(getattr(data, "mouseData", 0) or 0) >> 16) & 0xFFFF
        x1_enabled = settings.apps_trigger_mode in ("x1_hold", "both")
        if msg == WM_XBUTTONDOWN and x_btn == XBUTTON1:
            if not x1_enabled or self._is_wheel_open():
                return True
            pt = getattr(data, "pt", None)
            x = int(pt.x) if pt is not None else 0
            y = int(pt.y) if pt is not None else 0
            self._x1_hold_sm.on_middle_down(x, y)
            if self._mouse_listener is not None:
                self._mouse_listener.suppress_event()
            return False

        if msg == WM_XBUTTONUP and x_btn == XBUTTON1:
            if self._x1_hold_sm.state != _HoldState.IDLE:
                self._x1_hold_sm.on_middle_up()
                if self._mouse_listener is not None:
                    self._mouse_listener.suppress_event()
                return False
            return True

        if msg == WM_MOUSEWHEEL and self._is_wheel_open():
            mouse_data = int(getattr(data, "mouseData", 0) or 0)
            delta = ctypes.c_short((mouse_data >> 16) & 0xFFFF).value
            if delta > 0:
                self.page_requested.emit(-1)
            elif delta < 0:
                self.page_requested.emit(1)
            if self._mouse_listener is not None:
                self._mouse_listener.suppress_event()
            return False

        return True

    def _key_event_filter(self, msg: int, data: object) -> bool:
        extra = getattr(data, "dwExtraInfo", 0) or 0
        if int(extra) == SYNTHETIC_INPUT_TAG:
            return True

        vk = int(getattr(data, "vkCode", 0) or 0)
        is_down = msg in (WM_KEYDOWN, WM_SYSKEYDOWN)
        is_up = msg in (WM_KEYUP, WM_SYSKEYUP)

        wheel_open = self._is_wheel_open()
        mod_name = MODIFIER_VKS.get(vk)
        if mod_name is not None:
            if mod_name == "ctrl":
                if is_down:
                    was_empty = len(self._ctrl_vks_down) == 0
                    self._ctrl_vks_down.add(vk)
                    self._pressed_mods.add("ctrl")
                    if was_empty and self._pressed_mods == {"ctrl"}:
                        self._select_sm.on_ctrl_down()
                    if wheel_open:
                        self.ctrl_held_changed.emit(True)
                elif is_up:
                    self._ctrl_vks_down.discard(vk)
                    if not self._ctrl_vks_down:
                        self._pressed_mods.discard("ctrl")
                        self._select_sm.on_ctrl_up()
                        if wheel_open:
                            self.ctrl_held_changed.emit(False)
            else:
                if is_down:
                    self._pressed_mods.add(mod_name)
                    self._select_sm.on_other_input()
                elif is_up:
                    self._pressed_mods.discard(mod_name)
            return True

        if is_down:
            self._select_sm.on_other_input()

        if wheel_open and is_down:
            if vk == VK_ESCAPE:
                self._hold_sm.on_external_cancel()
                self._x1_hold_sm.on_external_cancel()
                self.cancel_wheel_requested.emit()
                if self._key_listener is not None:
                    self._key_listener.suppress_event()
                return False
            if vk == VK_DELETE:
                self.delete_slice_requested.emit()
                if self._key_listener is not None:
                    self._key_listener.suppress_event()
                return False
            if vk == VK_TAB:
                direction = -1 if "shift" in self._pressed_mods else 1
                self.page_requested.emit(direction)
                if self._key_listener is not None:
                    self._key_listener.suppress_event()
                return False
            if vk == VK_SPACE:
                self.toggle_mode_requested.emit()
                if self._key_listener is not None:
                    self._key_listener.suppress_event()
                return False

        settings = self._get_settings()
        hotkey_enabled = settings.trigger_mode in ("hotkey", "both")
        if (
            hotkey_enabled
            and not wheel_open
            and is_down
            and vk == self._hotkey_vk
            and self._hotkey_mods.issubset(self._pressed_mods)
        ):
            self.open_wheel_requested.emit(False)
            if self._key_listener is not None:
                self._key_listener.suppress_event()
            return False

        apps_hotkey_enabled = settings.apps_trigger_mode in ("hotkey", "both")
        if (
            apps_hotkey_enabled
            and not wheel_open
            and is_down
            and vk == self._apps_hotkey_vk
            and self._apps_hotkey_mods.issubset(self._pressed_mods)
        ):
            self.open_apps_wheel_requested.emit(False)
            if self._key_listener is not None:
                self._key_listener.suppress_event()
            return False

        return True
