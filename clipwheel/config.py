"""Configuration management and persistent settings."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import json
import os
from pathlib import Path
import shutil
from typing import Any

from clipwheel.models import QuickApp


DEFAULT_IGNORED_APPS: list[str] = [
    "keepass.exe",
    "keepassxc.exe",
    "1password.exe",
    "bitwarden.exe",
    "lastpass.exe",
    "dashlane.exe",
    "enpass.exe",
    "roboform.exe",
    "nordpass.exe",
    "protonpass.exe",
    "vaultwarden.exe",
    "credentialuibroker.exe",
]


def default_data_dir() -> Path:
    """Return the per-user application data directory."""
    local_app_data = os.environ.get("LOCALAPPDATA")
    if local_app_data:
        return Path(local_app_data) / "ClipWheel"
    return Path.home() / ".clipwheel"


def default_quick_apps() -> list[dict[str, str]]:
    """Return starter quick-launch apps verified on this machine."""
    candidates = [
        ("Notepad", "notepad.exe"),
        ("Calculator", "calc.exe"),
        ("Explorer", "explorer.exe"),
        ("Terminal", "wt.exe"),
        ("PowerShell", "powershell.exe"),
    ]
    apps: list[dict[str, str]] = []
    for name, exe in candidates:
        resolved = shutil.which(exe)
        if resolved:
            apps.append({"name": name, "target": resolved, "args": "", "working_dir": ""})
        if len(apps) >= 4:
            break
    return apps


@dataclass
class Settings:
    """Persistent application settings."""

    max_history: int = 100
    wheel_slices: int = 8
    wheel_size: int = 400
    theme: str = "dark"  # "dark" | "light"
    blur_enabled: bool = True
    blur_radius: int = 20
    glass_opacity: int = 26  # 15..90 (%)
    animation_enabled: bool = True
    animation_duration_ms: int = 120
    trigger_mode: str = "middle_hold"  # "middle_hold" | "hotkey" | "both"
    hold_threshold_ms: int = 200
    hotkey: str = "ctrl+alt+v"
    apps_trigger_mode: str = "hotkey"  # "hotkey" | "x1_hold" | "both"
    apps_hotkey: str = "ctrl+alt+a"
    quick_apps: list[dict[str, str]] = field(default_factory=default_quick_apps)
    ctrl_select_copy_enabled: bool = True
    ctrl_select_min_drag_px: int = 6
    capture_dock_enabled: bool = True
    screenshot_mode: str = "region"  # "region" | "fullscreen"
    recording_mode: str = "region"  # "region" | "fullscreen"
    save_captures_to_disk: bool = True
    capture_dir: str = ""
    record_audio: bool = False
    auto_paste: bool = True
    restore_clipboard: bool = True
    paused: bool = False
    encrypt_db: bool = False
    start_on_boot: bool = False
    ignored_apps: list[str] = field(default_factory=lambda: list(DEFAULT_IGNORED_APPS))
    thumbnail_size: int = 128

    def clamp(self) -> None:
        """Ensure numeric and enum settings stay within safe bounds."""
        self.max_history = max(8, min(1000, int(self.max_history)))
        self.wheel_slices = max(4, min(16, int(self.wheel_slices)))
        self.wheel_size = max(280, min(640, int(self.wheel_size)))
        self.blur_radius = max(0, min(40, int(self.blur_radius)))
        self.glass_opacity = max(15, min(90, int(self.glass_opacity)))
        self.animation_duration_ms = max(40, min(150, int(self.animation_duration_ms)))
        self.hold_threshold_ms = max(100, min(600, int(self.hold_threshold_ms)))
        self.ctrl_select_min_drag_px = max(3, min(40, int(self.ctrl_select_min_drag_px)))
        if self.theme not in ("dark", "light"):
            self.theme = "dark"
        if self.trigger_mode not in ("middle_hold", "hotkey", "both"):
            self.trigger_mode = "middle_hold"
        if self.apps_trigger_mode not in ("hotkey", "x1_hold", "both"):
            self.apps_trigger_mode = "hotkey"
        if self.screenshot_mode not in ("region", "fullscreen"):
            self.screenshot_mode = "region"
        if self.recording_mode not in ("region", "fullscreen"):
            self.recording_mode = "region"
        self.capture_dir = str(self.capture_dir or "").strip()
        cleaned_apps: list[dict[str, str]] = []
        for raw in self.quick_apps:
            if isinstance(raw, dict) and str(raw.get("target", "")).strip():
                cleaned_apps.append(QuickApp.from_dict(raw).to_dict())
        self.quick_apps = cleaned_apps
        self.ignored_apps = [app.strip().lower() for app in self.ignored_apps if app.strip()]

    def get_quick_apps(self) -> list[QuickApp]:
        return [QuickApp.from_dict(item) for item in self.quick_apps if item.get("target")]

    def set_quick_apps(self, apps: list[QuickApp]) -> None:
        self.quick_apps = [app.to_dict() for app in apps if app.target.strip()]

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "Settings":
        valid_fields = {f for f in cls.__dataclass_fields__}
        filtered = {k: v for k, v in raw.items() if k in valid_fields}
        instance = cls(**filtered)
        instance.clamp()
        return instance

    def to_dict(self) -> dict[str, Any]:
        self.clamp()
        return asdict(self)


class ConfigManager:
    """Loads and saves Settings to a JSON file on disk."""

    def __init__(self, data_dir: Path | None = None) -> None:
        self.data_dir = Path(data_dir) if data_dir else default_data_dir()
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.config_path = self.data_dir / "settings.json"
        self.settings = self.load()

    def load(self) -> Settings:
        if not self.config_path.exists():
            settings = Settings()
            settings.clamp()
            return settings
        try:
            data = json.loads(self.config_path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return Settings.from_dict(data)
        except (OSError, json.JSONDecodeError, TypeError, ValueError):
            pass
        settings = Settings()
        settings.clamp()
        return settings

    def save(self, settings: Settings | None = None) -> Settings:
        if settings is not None:
            self.settings = settings
        self.settings.clamp()
        self.data_dir.mkdir(parents=True, exist_ok=True)
        tmp_path = self.config_path.with_suffix(".tmp")
        tmp_path.write_text(
            json.dumps(self.settings.to_dict(), indent=2),
            encoding="utf-8",
        )
        tmp_path.replace(self.config_path)
        return self.settings
