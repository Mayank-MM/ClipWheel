"""Data models for clipboard history items and UI state."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
import time
from typing import Any, Optional
from urllib.parse import urlsplit


class ClipType(str, Enum):
    """Supported clipboard and quick-launch payload types."""

    TEXT = "text"
    HTML = "html"
    IMAGE = "image"
    APP = "app"


@dataclass(slots=True)
class QuickApp:
    """Represents a user-configured Quick Launch application, folder, or URL."""

    name: str
    target: str
    args: str = ""
    working_dir: str = ""

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "QuickApp":
        return cls(
            name=str(raw.get("name", "")).strip() or Path(str(raw.get("target", ""))).stem or "App",
            target=str(raw.get("target", "")).strip(),
            args=str(raw.get("args", "")).strip(),
            working_dir=str(raw.get("working_dir", "")).strip(),
        )

    def to_dict(self) -> dict[str, str]:
        return {
            "name": self.name,
            "target": self.target,
            "args": self.args,
            "working_dir": self.working_dir,
        }

    def to_clip_item(self, index: int = 0) -> "ClipItem":
        return ClipItem(
            id=-(index + 1),
            clip_type=ClipType.APP,
            content_hash=f"app:{index}:{self.target}",
            text_content=self.name,
            app_target=self.target,
            app_args=self.args,
            app_workdir=self.working_dir,
            pinned=True,
        )


@dataclass(slots=True)
class ClipItem:
    """Represents a single captured clipboard entry."""

    clip_type: ClipType
    content_hash: str
    text_content: Optional[str] = None
    html_content: Optional[str] = None
    image_path: Optional[str] = None
    thumbnail_path: Optional[str] = None
    image_width: int = 0
    image_height: int = 0
    source_app: str = ""
    app_target: str = ""
    app_args: str = ""
    app_workdir: str = ""
    pinned: bool = False
    created_at: float = field(default_factory=time.time)
    last_used_at: float = field(default_factory=time.time)
    size_bytes: int = 0
    id: Optional[int] = None

    @property
    def short_label(self) -> str:
        """Compact single-line label (~30 chars) for wheel slices."""
        if self.clip_type == ClipType.IMAGE:
            if self.image_width and self.image_height:
                return f"{self.image_width}×{self.image_height}"
            return "Image"
        if self.clip_type == ClipType.APP:
            label = (self.text_content or Path(self.app_target).stem or "App").strip()
            return label if len(label) <= 22 else label[:21] + "…"
        raw = (self.text_content or "").replace("\r\n", " ").replace("\n", " ").replace("\t", " ")
        collapsed = " ".join(raw.split())
        if not collapsed:
            return "(empty)"
        if len(collapsed) <= 28:
            return collapsed
        return collapsed[:27] + "…"

    @property
    def center_preview(self) -> str:
        """Longer preview string for the wheel center hub."""
        if self.clip_type == ClipType.IMAGE:
            dims = f"{self.image_width} × {self.image_height} px" if self.image_width else "Image"
            kb = max(1, self.size_bytes // 1024) if self.size_bytes else 0
            size_str = f" • {kb} KB" if kb else ""
            src = f"\nfrom {self.source_app}" if self.source_app else ""
            return f"{dims}{size_str}{src}"
        if self.clip_type == ClipType.APP:
            name = (self.text_content or Path(self.app_target).stem or "App").strip()
            target = self.app_target
            if len(target) > 46:
                target = "…" + target[-45:]
            return f"{name}\n{target}" if target else name
        raw = (self.text_content or "").strip()
        if not raw:
            return "(whitespace)"
        lines = [ln.strip() for ln in raw.splitlines() if ln.strip()]
        snippet = "\n".join(lines[:4])
        if len(snippet) > 160:
            snippet = snippet[:157] + "…"
        return snippet


def extract_openable_url(item: Optional[ClipItem]) -> Optional[str]:
    """Return a clean http/https URL if item represents a standalone web link."""
    if item is None or item.clip_type not in (ClipType.TEXT, ClipType.HTML):
        return None
    raw = (item.text_content or "").strip()
    if not raw or len(raw) > 2048 or any(ch.isspace() for ch in raw):
        return None
    parts = urlsplit(raw)
    if parts.scheme.lower() in ("http", "https") and bool(parts.netloc):
        return raw
    return None
