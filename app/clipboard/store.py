"""SQLite clipboard history store (text, HTML/RTF rich text, images, and file lists)."""

from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
import time
from dataclasses import dataclass
from pathlib import Path


@dataclass
class HistoryEntry:
    id: int
    kind: str  # "text" | "rich" | "image" | "files"
    content_hash: str
    text: str  # plain text / preview / joined filenames
    html_bytes: bytes = b""
    rtf_bytes: bytes = b""
    image_path: str = ""
    image_w: int = 0
    image_h: int = 0
    files: tuple[str, ...] = ()
    source_app: str = ""
    pinned: bool = False
    created_at: float = 0.0
    updated_at: float = 0.0


class ClipboardStore:
    """Thread-safe SQLite store for clipboard history."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path.resolve()
        self.images_dir = self.db_path.parent / "clipboard_images"
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.images_dir.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

    def _init_schema(self) -> None:
        with self._lock:
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS history (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    kind TEXT NOT NULL,
                    content_hash TEXT NOT NULL UNIQUE,
                    text_content TEXT NOT NULL,
                    html_bytes BLOB DEFAULT X'',
                    rtf_bytes BLOB DEFAULT X'',
                    image_path TEXT DEFAULT '',
                    image_w INTEGER DEFAULT 0,
                    image_h INTEGER DEFAULT 0,
                    files_json TEXT DEFAULT '[]',
                    source_app TEXT DEFAULT '',
                    pinned INTEGER DEFAULT 0,
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                )
                """
            )
            self._conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_history_updated ON history(pinned DESC, updated_at DESC)"
            )
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            try:
                self._conn.close()
            except Exception:
                pass

    @staticmethod
    def _row_to_entry(row: sqlite3.Row) -> HistoryEntry:
        try:
            files = tuple(json.loads(row["files_json"] or "[]"))
        except Exception:
            files = ()
        return HistoryEntry(
            id=int(row["id"]),
            kind=str(row["kind"]),
            content_hash=str(row["content_hash"]),
            text=str(row["text_content"]),
            html_bytes=bytes(row["html_bytes"] or b""),
            rtf_bytes=bytes(row["rtf_bytes"] or b""),
            image_path=str(row["image_path"] or ""),
            image_w=int(row["image_w"] or 0),
            image_h=int(row["image_h"] or 0),
            files=files,
            source_app=str(row["source_app"] or ""),
            pinned=bool(row["pinned"]),
            created_at=float(row["created_at"] or 0.0),
            updated_at=float(row["updated_at"] or 0.0),
        )

    def add_text(
        self,
        text: str,
        *,
        html_bytes: bytes = b"",
        rtf_bytes: bytes = b"",
        source_app: str = "",
        max_history: int = 500,
    ) -> int:
        if not text:
            return 0
        kind = "rich" if (html_bytes or rtf_bytes) else "text"
        h = hashlib.sha256()
        h.update(kind.encode("ascii"))
        h.update(b"\x00")
        h.update(text.encode("utf-8", errors="replace"))
        if html_bytes:
            h.update(b"\x01")
            h.update(html_bytes[:4096])
        if rtf_bytes:
            h.update(b"\x02")
            h.update(rtf_bytes[:4096])
        digest = h.hexdigest()
        now = time.time()
        with self._lock:
            cur = self._conn.execute(
                """
                INSERT INTO history (kind, content_hash, text_content, html_bytes, rtf_bytes, source_app, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(content_hash) DO UPDATE SET
                    updated_at = excluded.updated_at,
                    source_app = CASE WHEN excluded.source_app != '' THEN excluded.source_app ELSE history.source_app END
                """,
                (kind, digest, text, html_bytes, rtf_bytes, source_app, now, now),
            )
            self._conn.commit()
            row = self._conn.execute("SELECT id FROM history WHERE content_hash = ?", (digest,)).fetchone()
            self._prune_locked(max_history)
            return int(row["id"]) if row else int(cur.lastrowid or 0)

    def add_files(
        self,
        files: list[str],
        *,
        source_app: str = "",
        max_history: int = 500,
    ) -> int:
        clean = [str(f).strip() for f in files if str(f).strip()]
        if not clean:
            return 0
        payload = json.dumps(clean, ensure_ascii=False)
        digest = hashlib.sha256(b"files\x00" + payload.encode("utf-8")).hexdigest()
        names = [Path(f).name or f for f in clean]
        preview = f"{names[0]} (+{len(names) - 1} 项)" if len(names) > 1 else names[0]
        text = preview + "\n" + "\n".join(clean[:10])
        now = time.time()
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO history (kind, content_hash, text_content, files_json, source_app, created_at, updated_at)
                VALUES ('files', ?, ?, ?, ?, ?, ?)
                ON CONFLICT(content_hash) DO UPDATE SET
                    updated_at = excluded.updated_at,
                    source_app = CASE WHEN excluded.source_app != '' THEN excluded.source_app ELSE history.source_app END
                """,
                (digest, text, payload, source_app, now, now),
            )
            self._conn.commit()
            row = self._conn.execute("SELECT id FROM history WHERE content_hash = ?", (digest,)).fetchone()
            self._prune_locked(max_history)
            return int(row["id"]) if row else 0

    def add_image(
        self,
        png_bytes: bytes,
        width: int,
        height: int,
        *,
        source_app: str = "",
        max_history: int = 500,
    ) -> int:
        if not png_bytes or width <= 0 or height <= 0:
            return 0
        digest = hashlib.sha256(b"img\x00" + png_bytes).hexdigest()
        img_file = self.images_dir / f"{digest[:24]}.png"
        if not img_file.exists():
            try:
                img_file.write_bytes(png_bytes)
            except OSError:
                return 0
        text = f"图片 {width}×{height}"
        now = time.time()
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO history (kind, content_hash, text_content, image_path, image_w, image_h, source_app, created_at, updated_at)
                VALUES ('image', ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(content_hash) DO UPDATE SET
                    updated_at = excluded.updated_at,
                    source_app = CASE WHEN excluded.source_app != '' THEN excluded.source_app ELSE history.source_app END
                """,
                (digest, text, str(img_file), width, height, source_app, now, now),
            )
            self._conn.commit()
            row = self._conn.execute("SELECT id FROM history WHERE content_hash = ?", (digest,)).fetchone()
            self._prune_locked(max_history)
            return int(row["id"]) if row else 0

    def list_recent(self, limit: int = 300) -> list[HistoryEntry]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM history ORDER BY pinned DESC, updated_at DESC LIMIT ?",
                (max(1, int(limit)),),
            ).fetchall()
            return [self._row_to_entry(r) for r in rows]

    def count(self) -> int:
        with self._lock:
            row = self._conn.execute("SELECT COUNT(*) AS c FROM history").fetchone()
            return int(row["c"]) if row else 0

    def toggle_pin(self, entry_id: int) -> bool:
        with self._lock:
            row = self._conn.execute("SELECT pinned FROM history WHERE id = ?", (entry_id,)).fetchone()
            if not row:
                return False
            new_val = 0 if row["pinned"] else 1
            self._conn.execute("UPDATE history SET pinned = ? WHERE id = ?", (new_val, entry_id))
            self._conn.commit()
            return bool(new_val)

    def touch(self, entry_id: int) -> None:
        """Update updated_at to now so a recently pasted item floats to the top."""
        with self._lock:
            self._conn.execute("UPDATE history SET updated_at = ? WHERE id = ?", (time.time(), entry_id))
            self._conn.commit()

    def delete(self, entry_id: int) -> None:
        with self._lock:
            row = self._conn.execute("SELECT image_path FROM history WHERE id = ?", (entry_id,)).fetchone()
            self._conn.execute("DELETE FROM history WHERE id = ?", (entry_id,))
            self._conn.commit()
            if row and row["image_path"]:
                self._maybe_unlink_image(str(row["image_path"]))

    def clear_unpinned(self) -> int:
        with self._lock:
            rows = self._conn.execute("SELECT image_path FROM history WHERE pinned = 0 AND image_path != ''").fetchall()
            cur = self._conn.execute("DELETE FROM history WHERE pinned = 0")
            self._conn.commit()
            for r in rows:
                self._maybe_unlink_image(str(r["image_path"]))
            return int(cur.rowcount or 0)

    def _prune_locked(self, max_history: int) -> None:
        rows = self._conn.execute(
            """
            SELECT id, image_path FROM history
            WHERE pinned = 0
            ORDER BY updated_at DESC
            LIMIT -1 OFFSET ?
            """,
            (max(20, int(max_history)),),
        ).fetchall()
        if not rows:
            return
        ids = [(int(r["id"]),) for r in rows]
        self._conn.executemany("DELETE FROM history WHERE id = ?", ids)
        self._conn.commit()
        for r in rows:
            if r["image_path"]:
                self._maybe_unlink_image(str(r["image_path"]))

    def _maybe_unlink_image(self, path_str: str) -> None:
        try:
            ref = self._conn.execute("SELECT 1 FROM history WHERE image_path = ? LIMIT 1", (path_str,)).fetchone()
            if not ref:
                Path(path_str).unlink(missing_ok=True)
        except Exception:
            pass
