"""Unit tests for wheel quick delete (Del) and Ctrl+release Open URL."""

from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace

from PySide6.QtWidgets import QApplication

from clipwheel.config import Settings
from clipwheel.models import ClipItem, ClipType, QuickApp, extract_openable_url
from clipwheel.platform.base import MonitorRect, PlatformBackend
from clipwheel.storage import ClipboardStorage
from clipwheel.triggers import VK_CONTROL, VK_DELETE, WM_KEYDOWN, WM_KEYUP, TriggerManager
from clipwheel.ui.wheel import RadialWheelWidget


class _StubPlatform(PlatformBackend):
    def get_clipboard_sequence_number(self) -> int:
        return 0

    def read_clipboard(self, max_retries: int = 5):
        return None

    def write_clipboard(self, text=None, html=None, image_png_bytes=None, max_retries: int = 5) -> bool:
        return False

    def snapshot_raw_clipboard(self, max_retries: int = 5):
        return None

    def restore_raw_clipboard(self, raw, max_retries: int = 5) -> bool:
        return False

    def get_foreground_window_handle(self) -> int:
        return 0

    def restore_foreground_window(self, hwnd: int) -> bool:
        return False

    def get_foreground_process_name(self) -> str:
        return ""

    def get_cursor_pos(self) -> tuple[int, int]:
        return (0, 0)

    def get_monitor_for_point(self, x: int, y: int) -> MonitorRect:
        return MonitorRect(0, 0, 1920, 1080)

    def send_paste_shortcut(self) -> bool:
        return False

    def send_copy_shortcut(self) -> bool:
        return False

    def send_middle_click(self, x: int, y: int, extra_info: int = 0) -> bool:
        return False

    def set_window_no_activate(self, win_id: int) -> None:
        return None

    def start_clipboard_listener(self, on_change) -> object:
        return object()

    def stop_clipboard_listener(self, handle: object) -> None:
        return None

    def protect_bytes(self, data: bytes) -> bytes:
        return data

    def unprotect_bytes(self, data: bytes) -> bytes:
        return data

    def set_start_on_boot(self, enabled: bool, app_name: str, command: str) -> bool:
        return False

    def is_start_on_boot(self, app_name: str) -> bool:
        return False


def _ensure_qapp() -> QApplication:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    qapp = QApplication.instance()
    return qapp if isinstance(qapp, QApplication) else QApplication([])


def test_extract_openable_url() -> None:
    url_item = ClipItem(
        id=1,
        clip_type=ClipType.TEXT,
        content_hash="h1",
        text_content="  https://github.com/Mayank-MM/ClipWheel  ",
    )
    assert extract_openable_url(url_item) == "https://github.com/Mayank-MM/ClipWheel"

    html_url = ClipItem(
        id=2,
        clip_type=ClipType.HTML,
        content_hash="h2",
        text_content="http://localhost:8080/docs",
        html_content='<a href="http://localhost:8080/docs">docs</a>',
    )
    assert extract_openable_url(html_url) == "http://localhost:8080/docs"

    prose = ClipItem(
        id=3,
        clip_type=ClipType.TEXT,
        content_hash="h3",
        text_content="Visit https://example.com right now",
    )
    assert extract_openable_url(prose) is None

    bare_scheme = ClipItem(
        id=4,
        clip_type=ClipType.TEXT,
        content_hash="h4",
        text_content="https://",
    )
    assert extract_openable_url(bare_scheme) is None

    app_item = QuickApp(name="Site", target="https://github.com").to_clip_item(0)
    assert extract_openable_url(app_item) is None


def test_wheel_quick_delete_and_storage_sync(tmp_path: Path) -> None:
    _ensure_qapp()
    st = ClipboardStorage(tmp_path)
    try:
        it1 = st.add_text("keep me")
        it2 = st.add_text("delete me")
        settings = Settings(animation_enabled=False, capture_dock_enabled=False)
        wheel = RadialWheelWidget(lambda: settings)

        deleted_ids: list[int] = []

        def on_del(item_id: int) -> None:
            deleted_ids.append(item_id)
            st.delete_item(item_id)
            wheel.refresh_items(st.get_recent(limit=20))

        wheel.delete_requested.connect(on_del)
        wheel.open_at_cursor(st.get_recent(limit=20), hold_mode=True, mode="clipboard")
        # Slice 0 is newest ("delete me")
        wheel._hovered_index = 0
        assert wheel.delete_hovered_item() == it2.id
        assert deleted_ids == [it2.id]
        assert wheel.is_open
        remaining = st.get_recent(limit=20)
        assert [it.id for it in remaining] == [it1.id]

        # Apps mode must never emit delete_requested
        wheel.switch_mode("apps", [QuickApp(name="Note", target="notepad.exe").to_clip_item(0)])
        wheel._hovered_index = 0
        assert wheel.delete_hovered_item() is None
        assert deleted_ids == [it2.id]
        wheel.close_wheel()
    finally:
        st.close()


def test_wheel_ctrl_open_url_vs_normal_paste() -> None:
    _ensure_qapp()
    url_item = ClipItem(
        id=10,
        clip_type=ClipType.TEXT,
        content_hash="u10",
        text_content="https://github.com/Mayank-MM/ClipWheel",
    )
    txt_item = ClipItem(
        id=11,
        clip_type=ClipType.TEXT,
        content_hash="t11",
        text_content="plain text snippet",
    )
    settings = Settings(animation_enabled=False, capture_dock_enabled=False)
    wheel = RadialWheelWidget(lambda: settings)

    pasted: list[ClipItem] = []
    opened: list[ClipItem] = []
    wheel.item_selected.connect(pasted.append)
    wheel.url_open_requested.connect(opened.append)

    # Normal release on URL -> pastes text
    wheel.open_at_cursor([url_item, txt_item], hold_mode=True, mode="clipboard")
    wheel._hovered_index = 0
    wheel.confirm_selection()
    assert len(pasted) == 1 and pasted[0].id == 10
    assert opened == []

    # Release while Ctrl held on URL -> emits url_open_requested instead of paste
    wheel.open_at_cursor([url_item, txt_item], hold_mode=True, mode="clipboard")
    wheel._hovered_index = 0
    wheel.set_ctrl_held(True)
    assert not wheel.grab().isNull()
    wheel.confirm_selection()
    assert len(opened) == 1 and opened[0].id == 10
    assert len(pasted) == 1

    # Release while Ctrl held on non-URL text -> still pastes normally
    wheel.open_at_cursor([url_item, txt_item], hold_mode=True, mode="clipboard")
    wheel._hovered_index = 1
    wheel.set_ctrl_held(True)
    wheel.confirm_selection()
    assert len(pasted) == 2 and pasted[1].id == 11
    assert len(opened) == 1


def test_trigger_manager_del_and_ctrl_while_wheel_open() -> None:
    _ensure_qapp()
    is_open = True
    tm = TriggerManager(_StubPlatform(), lambda: Settings(), lambda: is_open)

    dels: list[str] = []
    ctrls: list[bool] = []
    tm.delete_slice_requested.connect(lambda: dels.append("del"))
    tm.ctrl_held_changed.connect(ctrls.append)

    # While wheel is open, Del is intercepted & suppressed, Ctrl notifies state changes
    res_del = tm._key_event_filter(WM_KEYDOWN, SimpleNamespace(vkCode=VK_DELETE, dwExtraInfo=0))
    assert res_del is False
    assert dels == ["del"]

    tm._key_event_filter(WM_KEYDOWN, SimpleNamespace(vkCode=VK_CONTROL, dwExtraInfo=0))
    tm._key_event_filter(WM_KEYUP, SimpleNamespace(vkCode=VK_CONTROL, dwExtraInfo=0))
    assert ctrls == [True, False]

    # When wheel is closed, Del passes through normally
    is_open = False
    res_del_closed = tm._key_event_filter(WM_KEYDOWN, SimpleNamespace(vkCode=VK_DELETE, dwExtraInfo=0))
    assert res_del_closed is True
    assert dels == ["del"]
