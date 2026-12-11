"""Platform backend factory."""

from __future__ import annotations

import sys

from clipwheel.platform.base import (
    ClipboardSnapshot,
    MonitorRect,
    PlatformBackend,
    RawClipboardData,
)

__all__ = [
    "ClipboardSnapshot",
    "MonitorRect",
    "PlatformBackend",
    "RawClipboardData",
    "get_platform_backend",
]


def get_platform_backend() -> PlatformBackend:
    """Instantiate the PlatformBackend for the active OS."""
    if sys.platform == "win32":
        from clipwheel.platform.win32 import WindowsPlatformBackend

        return WindowsPlatformBackend()
    raise NotImplementedError(
        f"Unsupported platform '{sys.platform}'. Implement a PlatformBackend subclass to add support."
    )
