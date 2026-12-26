"""Asynchronous multi-directory program scanner for KeyDeck Launcher."""

from __future__ import annotations

import ctypes
import os
import struct
import threading
from dataclasses import dataclass
from pathlib import Path

from .config import LauncherConfig

_LNK_CLSID = b"\x01\x14\x02\x00\x00\x00\x00\x00\xc0\x00\x00\x00\x00\x00\x00\x46"
try:
    _shlwapi = ctypes.WinDLL("shlwapi", use_last_error=True)
    _shlwapi.SHLoadIndirectString.argtypes = [
        ctypes.c_wchar_p,
        ctypes.c_wchar_p,
        ctypes.c_uint,
        ctypes.c_void_p,
    ]
    _shlwapi.SHLoadIndirectString.restype = ctypes.c_long
except Exception:
    _shlwapi = None


def _resolve_indirect_string(text: str) -> str:
    """Resolve Windows MUI indirect strings like '@%systemroot%\\system32\\Taskmgr.exe,-33551'."""
    if not text.startswith("@"):
        return text
    if _shlwapi is not None:
        buf = ctypes.create_unicode_buffer(512)
        if _shlwapi.SHLoadIndirectString(text, buf, len(buf), None) == 0 and buf.value.strip():
            return " ".join(buf.value.split()).strip()
    return ""


def read_lnk_description(path: Path) -> str:
    """Fast, pure-Python MS-SHLLINK (.lnk) parser extracting the Description (NAME_STRING)."""
    try:
        data = path.read_bytes()
    except OSError:
        return ""
    if len(data) < 76:
        return ""
    header_size = struct.unpack_from("<I", data, 0)[0]
    if header_size != 0x4C or data[4:20] != _LNK_CLSID:
        return ""

    flags = struct.unpack_from("<I", data, 0x14)[0]
    has_idlist = bool(flags & 0x01)
    has_linkinfo = bool(flags & 0x02)
    has_name = bool(flags & 0x04)
    is_unicode = bool(flags & 0x80)
    if not has_name:
        return ""

    pos = 0x4C
    if has_idlist:
        if pos + 2 > len(data):
            return ""
        id_size = struct.unpack_from("<H", data, pos)[0]
        pos += 2 + id_size

    if has_linkinfo:
        if pos + 4 > len(data):
            return ""
        li_size = struct.unpack_from("<I", data, pos)[0]
        if li_size < 4:
            return ""
        pos += li_size

    if pos + 2 > len(data):
        return ""
    char_count = struct.unpack_from("<H", data, pos)[0]
    pos += 2
    if char_count <= 0:
        return ""

    if is_unicode:
        byte_len = char_count * 2
        if pos + byte_len > len(data):
            return ""
        text = data[pos : pos + byte_len].decode("utf-16-le", errors="replace")
    else:
        if pos + char_count > len(data):
            return ""
        raw = data[pos : pos + char_count]
        try:
            text = raw.decode("mbcs", errors="replace")
        except LookupError:
            text = raw.decode("utf-8", errors="replace")

    cleaned = " ".join(text.replace("\x00", "").split()).strip()
    return _resolve_indirect_string(cleaned)


@dataclass(frozen=True)
class ScannedProgram:
    name: str
    path: str
    ext: str
    folder: str
    description: str = ""


class ProgramScanner:
    """Scans configured directories in a background thread for launchable apps."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._items: list[ScannedProgram] = []
        self._scanning = False
        self._version = 0

    @property
    def scanning(self) -> bool:
        with self._lock:
            return self._scanning

    @property
    def count(self) -> int:
        with self._lock:
            return len(self._items)

    def snapshot(self) -> list[ScannedProgram]:
        with self._lock:
            return list(self._items)

    def start_scan(self, cfg: LauncherConfig, on_done=None) -> None:
        with self._lock:
            self._version += 1
            ver = self._version
            self._scanning = True

        def _worker() -> None:
            found = self._scan_sync(cfg)
            with self._lock:
                if ver == self._version:
                    self._items = found
                    self._scanning = False
            if on_done is not None:
                on_done(len(found))

        threading.Thread(target=_worker, name="launcher-scanner", daemon=True).start()

    @staticmethod
    def _scan_sync(cfg: LauncherConfig) -> list[ScannedProgram]:
        exts = {e.lower() if e.startswith(".") else f".{e.lower()}" for e in cfg.extensions}
        excludes = [x.lower() for x in cfg.exclude_keywords if x.strip()]
        seen_names: set[str] = set()
        results: list[ScannedProgram] = []

        for spec in cfg.scan_dirs:
            if not spec.enabled or not spec.path.strip():
                continue
            root = Path(os.path.expandvars(spec.path)).expanduser()
            if not root.exists() or not root.is_dir():
                continue
            root_depth = len(root.parts)
            for dirpath, dirnames, filenames in os.walk(root):
                cur_depth = len(Path(dirpath).parts) - root_depth
                if cur_depth >= spec.max_depth:
                    dirnames[:] = []
                else:
                    dirnames[:] = [
                        d for d in dirnames
                        if not d.startswith(".") and d.lower() not in ("__pycache__", "node_modules", ".git")
                    ]
                for fname in filenames:
                    p = Path(dirpath) / fname
                    ext = p.suffix.lower()
                    if ext not in exts:
                        continue
                    stem = p.stem
                    low = stem.lower()
                    if any(ex in low for ex in excludes):
                        continue
                    key = f"{low}|{p.parent.name.lower()}"
                    if key in seen_names:
                        continue
                    seen_names.add(key)
                    desc = read_lnk_description(p) if ext == ".lnk" else ""
                    results.append(
                        ScannedProgram(
                            name=stem,
                            path=str(p),
                            ext=ext,
                            folder=p.parent.name,
                            description=desc,
                        )
                    )
        results.sort(key=lambda x: x.name.lower())
        return results
