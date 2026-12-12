"""Smoke tests verifying all package modules and UI classes import cleanly."""

from __future__ import annotations

import importlib


def test_all_modules_import_cleanly() -> None:
    modules = [
        "clipwheel",
        "clipwheel.capture",
        "clipwheel.config",
        "clipwheel.installer_utils",
        "clipwheel.models",
        "clipwheel.paster",
        "clipwheel.platform",
        "clipwheel.platform.base",
        "clipwheel.platform.win32",
        "clipwheel.storage",
        "clipwheel.triggers",
        "clipwheel.watcher",
        "clipwheel.ui.wheel_math",
        "clipwheel.ui.wheel",
        "clipwheel.ui.hover_badge",
        "clipwheel.ui.settings_dialog",
        "clipwheel.ui.tray",
        "main",
    ]
    for mod in modules:
        importlib.import_module(mod)
