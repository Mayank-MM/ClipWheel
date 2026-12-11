"""Data models for clipboard history items and UI state."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
import time
from typing import Optional


class ClipType(str, Enum):
    """Supported clipboard payload types."""

    TEXT = "text"
    HTML = "html"
    IMAGE = "image"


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
        raw = (self.text_content or "").strip()
        if not raw:
            return "(whitespace)"
        lines = [ln.strip() for ln in raw.splitlines() if ln.strip()]
        snippet = "\n".join(lines[:4])
        if len(snippet) > 160:
            snippet = snippet[:157] + "…"
        return snippet
