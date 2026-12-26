"""Asynchronous multi-directory program scanner for KeyDeck Launcher."""

from __future__ import annotations

import os
import threading
from dataclasses import dataclass
from pathlib import Path

from .config import LauncherConfig


@dataclass(frozen=True)
class ScannedProgram:
    name: str
    path: str
    ext: str
    folder: str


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
                    results.append(
                        ScannedProgram(
                            name=stem,
                            path=str(p),
                            ext=ext,
                            folder=p.parent.name,
                        )
                    )
        results.sort(key=lambda x: x.name.lower())
        return results
