"""Tests for Quick Launch apps model, wheel mode switching, and launch signals."""

from __future__ import annotations

import os
from pathlib import Path
import shutil

from PySide6.QtWidgets import QApplication

from clipwheel.config import Settings
from clipwheel.models import ClipType, QuickApp
from clipwheel.storage import ClipboardStorage
from clipwheel.ui.settings_dialog import SettingsDialog
from clipwheel.ui.wheel import RadialWheelWidget


def test_quick_app_settings_roundtrip() -> None:
    app = QuickApp(name="My Editor", target=r"C:\Tools\editor.exe", args="--new")
    s = Settings()
    s.set_quick_apps([app])
    loaded = Settings.from_dict(s.to_dict()).get_quick_apps()
    assert len(loaded) == 1
    assert loaded[0].name == "My Editor"
    assert loaded[0].target == r"C:\Tools\editor.exe"
    assert loaded[0].args == "--new"


def test_wheel_apps_mode_switch_and_launch_signal(tmp_path: Path) -> None:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    qapp = QApplication.instance() or QApplication([])
    assert qapp is not None

    notepad = shutil.which("notepad.exe") or r"C:\Windows\System32\notepad.exe"
    apps = [
        QuickApp(name="Notepad", target=notepad).to_clip_item(0),
        QuickApp(name="GitHub", target="https://github.com").to_clip_item(1),
    ]
    clip_items = []
    s = Settings(animation_enabled=False)
    wheel = RadialWheelWidget(lambda: s)

    pasted: list = []
    launched: list = []
    wheel.item_selected.connect(pasted.append)
    wheel.app_launched.connect(launched.append)

    wheel.open_at_cursor(clip_items, hold_mode=False, mode="clipboard")
    assert wheel.current_mode == "clipboard"

    wheel.switch_mode("apps", apps)
    assert wheel.current_mode == "apps"
    assert wheel.grab() is not None

    wheel._hovered_index = 0
    selected = wheel.confirm_selection()
    assert selected is not None
    assert selected.clip_type == ClipType.APP
    assert len(launched) == 1
    assert launched[0].app_target == notepad
    assert pasted == []

    # Verify SettingsDialog preserves Quick Launch fields
    st = ClipboardStorage(tmp_path)
    try:
        s.apps_trigger_mode = "both"
        s.apps_hotkey = "ctrl+alt+a"
        s.set_quick_apps([QuickApp(name="Notepad", target=notepad)])
        dlg = SettingsDialog(lambda: s, st)
        built = dlg._build_settings()
        assert built is not None
        assert built.apps_trigger_mode == "both"
        assert built.apps_hotkey == "ctrl+alt+a"
        assert len(built.get_quick_apps()) == 1
        assert built.get_quick_apps()[0].name == "Notepad"
        dlg.close()
    finally:
        st.close()
