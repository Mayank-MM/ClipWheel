"""SQLite + disk storage for clipboard history with optional encryption at rest."""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import io
from pathlib import Path
import sqlite3
import threading
import time
from typing import Callable, Optional
import uuid

from cryptography.fernet import Fernet, InvalidToken
from PIL import Image

from clipwheel.models import ClipItem, ClipType


ENC_PREFIX = b"CWENC1:"


@dataclass
class _StorageCrypto:
    """Handles optional Fernet encryption for text fields and media blobs."""

    enabled: bool = False
    _fernet: Optional[Fernet] = None

    def configure(
        self,
        enabled: bool,
        key_path: Path,
        protect_fn: Optional[Callable[[bytes], bytes]] = None,
        unprotect_fn: Optional[Callable[[bytes], bytes]] = None,
    ) -> None:
        self.enabled = enabled
        if not enabled:
            self._fernet = None
            return
        if key_path.exists():
            raw = key_path.read_bytes()
            key = unprotect_fn(raw) if unprotect_fn else raw
        else:
            key = Fernet.generate_key()
            stored = protect_fn(key) if protect_fn else key
            key_path.parent.mkdir(parents=True, exist_ok=True)
            key_path.write_bytes(stored)
        self._fernet = Fernet(key)

    def encrypt_str(self, value: Optional[str]) -> Optional[str]:
        if value is None or not self.enabled or self._fernet is None:
            return value
        token = self._fernet.encrypt(value.encode("utf-8"))
        return "CWENC1:" + token.decode("ascii")

    def decrypt_str(self, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        if not value.startswith("CWENC1:"):
            return value
        if self._fernet is None:
            return "[Encrypted — enable encryption key to view]"
        try:
            raw = self._fernet.decrypt(value[7:].encode("ascii"))
            return raw.decode("utf-8", errors="replace")
        except InvalidToken:
            return "[Encrypted — key mismatch]"

    def encrypt_bytes(self, data: bytes) -> bytes:
        if not self.enabled or self._fernet is None:
            return data
        if data.startswith(ENC_PREFIX):
            return data
        return ENC_PREFIX + self._fernet.encrypt(data)

    def decrypt_bytes(self, data: bytes) -> bytes:
        if not data.startswith(ENC_PREFIX):
            return data
        if self._fernet is None:
            raise ValueError("Cannot decrypt payload without active encryption key")
        return self._fernet.decrypt(data[len(ENC_PREFIX) :])


class ClipboardStorage:
    """Thread-safe SQLite + filesystem persistence for ClipItems."""

    def __init__(
        self,
        data_dir: Path,
        encrypt_db: bool = False,
        thumbnail_size: int = 128,
        protect_fn: Optional[Callable[[bytes], bytes]] = None,
        unprotect_fn: Optional[Callable[[bytes], bytes]] = None,
    ) -> None:
        self.data_dir = Path(data_dir)
        self.images_dir = self.data_dir / "images"
        self.thumbs_dir = self.data_dir / "thumbs"
        self.db_path = self.data_dir / "history.db"
        self.key_path = self.data_dir / "key.dpapi"
        self.thumbnail_size = thumbnail_size
        self._protect_fn = protect_fn
        self._unprotect_fn = unprotect_fn

        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.images_dir.mkdir(parents=True, exist_ok=True)
        self.thumbs_dir.mkdir(parents=True, exist_ok=True)

        self._lock = threading.RLock()
        self._crypto = _StorageCrypto()
        self._crypto.configure(
            enabled=encrypt_db,
            key_path=self.key_path,
            protect_fn=protect_fn,
            unprotect_fn=unprotect_fn,
        )

        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

    def _init_schema(self) -> None:
        with self._lock:
            cur = self._conn.cursor()
            cur.execute("PRAGMA journal_mode=WAL;")
            cur.execute("PRAGMA synchronous=NORMAL;")
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS clips (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    clip_type TEXT NOT NULL,
                    content_hash TEXT NOT NULL UNIQUE,
                    text_content TEXT,
                    html_content TEXT,
                    image_path TEXT,
                    thumbnail_path TEXT,
                    image_width INTEGER NOT NULL DEFAULT 0,
                    image_height INTEGER NOT NULL DEFAULT 0,
                    source_app TEXT NOT NULL DEFAULT '',
                    pinned INTEGER NOT NULL DEFAULT 0,
                    created_at REAL NOT NULL,
                    last_used_at REAL NOT NULL,
                    size_bytes INTEGER NOT NULL DEFAULT 0
                );
                """
            )
            cur.execute(
                "CREATE INDEX IF NOT EXISTS idx_clips_last_used ON clips(last_used_at DESC, id DESC);"
            )
            cur.execute(
                "CREATE INDEX IF NOT EXISTS idx_clips_pinned ON clips(pinned, last_used_at DESC);"
            )
            # Reclassify text items that also carry rich HTML metadata as 'text'
            # so copied prose/code displays as TXT rather than HTML.
            cur.execute(
                """
                UPDATE clips
                SET clip_type = ?
                WHERE clip_type = ?
                  AND text_content IS NOT NULL
                  AND text_content != ''
                  AND text_content != '(HTML content)'
                """,
                (ClipType.TEXT.value, ClipType.HTML.value),
            )
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    @staticmethod
    def hash_text(text: str, html: Optional[str] = None) -> str:
        h = hashlib.sha256()
        if html is not None:
            h.update(b"html:")
            h.update(text.encode("utf-8", errors="replace"))
            h.update(b"\x00")
            h.update(html.encode("utf-8", errors="replace"))
        else:
            h.update(b"text:")
            h.update(text.encode("utf-8", errors="replace"))
        return h.hexdigest()

    @staticmethod
    def hash_image(image_png_bytes: bytes) -> tuple[str, int, int]:
        """Compute deterministic hash from decoded pixel data + dimensions."""
        try:
            with Image.open(io.BytesIO(image_png_bytes)) as img:
                img.load()
                w, h = img.size
                norm = img.convert("RGBA") if "A" in img.getbands() else img.convert("RGB")
                hasher = hashlib.sha256()
                hasher.update(f"img:{w}x{h}:{norm.mode}:".encode("ascii"))
                hasher.update(norm.tobytes())
                return hasher.hexdigest(), w, h
        except Exception:
            hasher = hashlib.sha256()
            hasher.update(b"img_raw:")
            hasher.update(image_png_bytes)
            return hasher.hexdigest(), 0, 0

    def _make_thumbnail_png(self, image_png_bytes: bytes) -> bytes:
        with Image.open(io.BytesIO(image_png_bytes)) as img:
            img.load()
            thumb = img.copy()
            thumb.thumbnail(
                (self.thumbnail_size, self.thumbnail_size),
                Image.Resampling.LANCZOS,
            )
            out = io.BytesIO()
            thumb.save(out, format="PNG", optimize=True)
            return out.getvalue()

    def _row_to_item(self, row: sqlite3.Row) -> ClipItem:
        return ClipItem(
            id=int(row["id"]),
            clip_type=ClipType(row["clip_type"]),
            content_hash=row["content_hash"],
            text_content=self._crypto.decrypt_str(row["text_content"]),
            html_content=self._crypto.decrypt_str(row["html_content"]),
            image_path=row["image_path"],
            thumbnail_path=row["thumbnail_path"],
            image_width=int(row["image_width"]),
            image_height=int(row["image_height"]),
            source_app=row["source_app"] or "",
            pinned=bool(row["pinned"]),
            created_at=float(row["created_at"]),
            last_used_at=float(row["last_used_at"]),
            size_bytes=int(row["size_bytes"]),
        )

    def add_text(
        self,
        text: str,
        html: Optional[str] = None,
        source_app: str = "",
        max_history: int = 100,
    ) -> ClipItem:
        has_plain_text = bool(text and text != "(HTML content)")
        clip_type = ClipType.TEXT if has_plain_text else (ClipType.HTML if html else ClipType.TEXT)
        content_hash = self.hash_text(text, html)
        size_bytes = len(text.encode("utf-8", errors="replace")) + (
            len(html.encode("utf-8", errors="replace")) if html else 0
        )
        now = time.time()

        with self._lock:
            existing = self._conn.execute(
                "SELECT * FROM clips WHERE content_hash = ?",
                (content_hash,),
            ).fetchone()
            if existing is not None:
                self._conn.execute(
                    """
                    UPDATE clips
                    SET last_used_at = ?, source_app = CASE WHEN ? != '' THEN ? ELSE source_app END
                    WHERE id = ?
                    """,
                    (now, source_app, source_app, existing["id"]),
                )
                self._conn.commit()
                updated = self._conn.execute(
                    "SELECT * FROM clips WHERE id = ?",
                    (existing["id"],),
                ).fetchone()
                return self._row_to_item(updated)

            enc_text = self._crypto.encrypt_str(text)
            enc_html = self._crypto.encrypt_str(html) if html is not None else None
            cur = self._conn.execute(
                """
                INSERT INTO clips (
                    clip_type, content_hash, text_content, html_content,
                    image_path, thumbnail_path, image_width, image_height,
                    source_app, pinned, created_at, last_used_at, size_bytes
                ) VALUES (?, ?, ?, ?, NULL, NULL, 0, 0, ?, 0, ?, ?, ?)
                """,
                (
                    clip_type.value,
                    content_hash,
                    enc_text,
                    enc_html,
                    source_app,
                    now,
                    now,
                    size_bytes,
                ),
            )
            self._conn.commit()
            item_id = int(cur.lastrowid)
            self._prune_excess(max_history)
            row = self._conn.execute("SELECT * FROM clips WHERE id = ?", (item_id,)).fetchone()
            return self._row_to_item(row)

    def add_image(
        self,
        image_png_bytes: bytes,
        source_app: str = "",
        max_history: int = 100,
    ) -> ClipItem:
        content_hash, width, height = self.hash_image(image_png_bytes)
        now = time.time()

        with self._lock:
            existing = self._conn.execute(
                "SELECT * FROM clips WHERE content_hash = ?",
                (content_hash,),
            ).fetchone()
            if existing is not None:
                self._conn.execute(
                    """
                    UPDATE clips
                    SET last_used_at = ?, source_app = CASE WHEN ? != '' THEN ? ELSE source_app END
                    WHERE id = ?
                    """,
                    (now, source_app, source_app, existing["id"]),
                )
                self._conn.commit()
                updated = self._conn.execute(
                    "SELECT * FROM clips WHERE id = ?",
                    (existing["id"],),
                ).fetchone()
                return self._row_to_item(updated)

            file_stem = f"{int(now)}_{uuid.uuid4().hex[:10]}"
            img_path = self.images_dir / f"{file_stem}.png"
            thumb_path = self.thumbs_dir / f"{file_stem}_thumb.png"

            thumb_bytes = self._make_thumbnail_png(image_png_bytes)
            img_path.write_bytes(self._crypto.encrypt_bytes(image_png_bytes))
            thumb_path.write_bytes(self._crypto.encrypt_bytes(thumb_bytes))

            cur = self._conn.execute(
                """
                INSERT INTO clips (
                    clip_type, content_hash, text_content, html_content,
                    image_path, thumbnail_path, image_width, image_height,
                    source_app, pinned, created_at, last_used_at, size_bytes
                ) VALUES (?, ?, NULL, NULL, ?, ?, ?, ?, ?, 0, ?, ?, ?)
                """,
                (
                    ClipType.IMAGE.value,
                    content_hash,
                    str(img_path),
                    str(thumb_path),
                    width,
                    height,
                    source_app,
                    now,
                    now,
                    len(image_png_bytes),
                ),
            )
            self._conn.commit()
            item_id = int(cur.lastrowid)
            self._prune_excess(max_history)
            row = self._conn.execute("SELECT * FROM clips WHERE id = ?", (item_id,)).fetchone()
            return self._row_to_item(row)

    def _delete_media_files(self, image_path: Optional[str], thumb_path: Optional[str]) -> None:
        for path_str in (image_path, thumb_path):
            if not path_str:
                continue
            try:
                Path(path_str).unlink(missing_ok=True)
            except OSError:
                pass

    def _prune_excess(self, max_history: int) -> int:
        """Delete oldest unpinned items beyond max_history."""
        rows = self._conn.execute(
            """
            SELECT id, image_path, thumbnail_path
            FROM clips
            WHERE pinned = 0
            ORDER BY last_used_at DESC, id DESC
            LIMIT -1 OFFSET ?
            """,
            (max(1, int(max_history)),),
        ).fetchall()
        if not rows:
            return 0
        ids = [(int(r["id"]),) for r in rows]
        self._conn.executemany("DELETE FROM clips WHERE id = ?", ids)
        self._conn.commit()
        for r in rows:
            self._delete_media_files(r["image_path"], r["thumbnail_path"])
        return len(rows)

    def prune_to(self, max_history: int) -> int:
        with self._lock:
            return self._prune_excess(max_history)

    def get_recent(self, limit: int = 100, offset: int = 0) -> list[ClipItem]:
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT * FROM clips
                ORDER BY last_used_at DESC, id DESC
                LIMIT ? OFFSET ?
                """,
                (limit, offset),
            ).fetchall()
            return [self._row_to_item(r) for r in rows]

    def get_pinned(self) -> list[ClipItem]:
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT * FROM clips
                WHERE pinned = 1
                ORDER BY last_used_at DESC, id DESC
                """
            ).fetchall()
            return [self._row_to_item(r) for r in rows]

    def get_by_id(self, item_id: int) -> Optional[ClipItem]:
        with self._lock:
            row = self._conn.execute("SELECT * FROM clips WHERE id = ?", (item_id,)).fetchone()
            return self._row_to_item(row) if row is not None else None

    def count_items(self) -> int:
        with self._lock:
            row = self._conn.execute("SELECT COUNT(*) AS c FROM clips").fetchone()
            return int(row["c"]) if row else 0

    def toggle_pin(self, item_id: int) -> Optional[ClipItem]:
        with self._lock:
            row = self._conn.execute("SELECT pinned FROM clips WHERE id = ?", (item_id,)).fetchone()
            if row is None:
                return None
            new_val = 0 if row["pinned"] else 1
            self._conn.execute("UPDATE clips SET pinned = ? WHERE id = ?", (new_val, item_id))
            self._conn.commit()
            updated = self._conn.execute("SELECT * FROM clips WHERE id = ?", (item_id,)).fetchone()
            return self._row_to_item(updated) if updated else None

    def mark_used(self, item_id: int) -> None:
        with self._lock:
            self._conn.execute(
                "UPDATE clips SET last_used_at = ? WHERE id = ?",
                (time.time(), item_id),
            )
            self._conn.commit()

    def delete_item(self, item_id: int) -> bool:
        with self._lock:
            row = self._conn.execute(
                "SELECT image_path, thumbnail_path FROM clips WHERE id = ?",
                (item_id,),
            ).fetchone()
            if row is None:
                return False
            self._conn.execute("DELETE FROM clips WHERE id = ?", (item_id,))
            self._conn.commit()
            self._delete_media_files(row["image_path"], row["thumbnail_path"])
            return True

    def clear_history(self, keep_pinned: bool = True) -> int:
        with self._lock:
            if keep_pinned:
                rows = self._conn.execute(
                    "SELECT id, image_path, thumbnail_path FROM clips WHERE pinned = 0"
                ).fetchall()
                self._conn.execute("DELETE FROM clips WHERE pinned = 0")
            else:
                rows = self._conn.execute(
                    "SELECT id, image_path, thumbnail_path FROM clips"
                ).fetchall()
                self._conn.execute("DELETE FROM clips")
            self._conn.commit()
            for r in rows:
                self._delete_media_files(r["image_path"], r["thumbnail_path"])
            return len(rows)

    def load_image_bytes(self, item: ClipItem) -> Optional[bytes]:
        if not item.image_path:
            return None
        path = Path(item.image_path)
        if not path.exists():
            return None
        raw = path.read_bytes()
        return self._crypto.decrypt_bytes(raw)

    def load_thumbnail_bytes(self, item: ClipItem) -> Optional[bytes]:
        path_str = item.thumbnail_path or item.image_path
        if not path_str:
            return None
        path = Path(path_str)
        if not path.exists():
            return None
        raw = path.read_bytes()
        return self._crypto.decrypt_bytes(raw)

    def set_encryption_enabled(self, enabled: bool) -> None:
        """Migrate existing rows and media files between plaintext and encrypted storage."""
        with self._lock:
            if enabled == self._crypto.enabled:
                return

            # First decrypt everything into memory using the current state.
            items = self.get_recent(limit=10000, offset=0)
            media_blobs: dict[int, tuple[Optional[bytes], Optional[bytes]]] = {}
            for item in items:
                img_b = self.load_image_bytes(item) if item.image_path else None
                thumb_b = self.load_thumbnail_bytes(item) if item.thumbnail_path else None
                if item.id is not None:
                    media_blobs[item.id] = (img_b, thumb_b)

            # Reconfigure crypto to target state.
            self._crypto.configure(
                enabled=enabled,
                key_path=self.key_path,
                protect_fn=self._protect_fn,
                unprotect_fn=self._unprotect_fn,
            )

            for item in items:
                if item.id is None:
                    continue
                enc_text = self._crypto.encrypt_str(item.text_content)
                enc_html = self._crypto.encrypt_str(item.html_content)
                self._conn.execute(
                    "UPDATE clips SET text_content = ?, html_content = ? WHERE id = ?",
                    (enc_text, enc_html, item.id),
                )
                img_b, thumb_b = media_blobs.get(item.id, (None, None))
                if item.image_path and img_b is not None:
                    Path(item.image_path).write_bytes(self._crypto.encrypt_bytes(img_b))
                if item.thumbnail_path and thumb_b is not None:
                    Path(item.thumbnail_path).write_bytes(self._crypto.encrypt_bytes(thumb_b))

            self._conn.commit()
