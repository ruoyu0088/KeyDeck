"""Unified rotating file logger for KeyDeck (data/keydeck.log).

Captures:
- Engine events (debouncer, remapper, enhancer, hotstrings, IME, launcher, clipboard)
- UI lifecycle & interactions (window show/hide, overlays, Enter/key traces, config saves)
- Python standard ``logging`` records (e.g. Flow Commander)
- Uncaught exceptions on main and background threads
"""

from __future__ import annotations

import logging
import sys
import threading
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any

_LOGGER_NAME = "keydeck"
_INIT_LOCK = threading.Lock()
_INITIALIZED = False
_LOG_PATH: Path | None = None

_LEVEL_MAP: dict[str, int] = {
    "debug": logging.DEBUG,
    "info": logging.INFO,
    "ok": logging.INFO,
    "warn": logging.WARNING,
    "warning": logging.WARNING,
    "err": logging.ERROR,
    "error": logging.ERROR,
}


def init_app_log(data_dir: Path) -> Path:
    """Initialize rotating file logging at ``<data_dir>/keydeck.log`` (idempotent)."""
    global _INITIALIZED, _LOG_PATH
    log_path = (data_dir / "keydeck.log").resolve()
    with _INIT_LOCK:
        if _INITIALIZED and _LOG_PATH == log_path:
            return log_path
        log_path.parent.mkdir(parents=True, exist_ok=True)

        handler = RotatingFileHandler(
            log_path,
            maxBytes=2 * 1024 * 1024,
            backupCount=3,
            encoding="utf-8",
            delay=False,
        )
        fmt = logging.Formatter(
            "%(asctime)s.%(msecs)03d [%(levelname)-5s] %(message)s",
            datefmt="%Y-%m-%d %H:%M:%S",
        )
        handler.setFormatter(fmt)

        # Attach to our dedicated logger and also capture commander / app loggers
        for name in (_LOGGER_NAME, "app"):
            lg = logging.getLogger(name)
            lg.setLevel(logging.DEBUG)
            lg.propagate = False
            # Avoid duplicate handlers if re-initialized in tests
            lg.handlers = [h for h in lg.handlers if not isinstance(h, RotatingFileHandler)]
            lg.addHandler(handler)

        _install_excepthooks()
        _INITIALIZED = True
        _LOG_PATH = log_path

    log_event("APP", "=== KeyDeck 日志会话启动 ===", log_file=str(log_path))
    return log_path


def get_log_path() -> Path | None:
    return _LOG_PATH


def _install_excepthooks() -> None:
    orig_sys = sys.excepthook

    def _sys_hook(exc_type, exc_value, exc_tb) -> None:
        logging.getLogger(_LOGGER_NAME).exception(
            "[CRASH] Uncaught main-thread exception",
            exc_info=(exc_type, exc_value, exc_tb),
        )
        orig_sys(exc_type, exc_value, exc_tb)

    sys.excepthook = _sys_hook

    if hasattr(threading, "excepthook"):
        orig_th = threading.excepthook

        def _th_hook(args: threading.ExceptHookArgs) -> None:
            tname = args.thread.name if args.thread else "unknown"
            logging.getLogger(_LOGGER_NAME).exception(
                "[CRASH] Uncaught thread exception in %s",
                tname,
                exc_info=(args.exc_type, args.exc_value, args.exc_traceback),
            )
            orig_th(args)

        threading.excepthook = _th_hook


def log_event(src: str, msg: str, level: str = "info", **kv: Any) -> None:
    """Write a structured single-line event to ``data/keydeck.log``."""
    lg = logging.getLogger(_LOGGER_NAME)
    if not lg.handlers:
        return
    lvl = _LEVEL_MAP.get(level.lower(), logging.INFO)
    if kv:
        extra = " ".join(f"{k}={v!r}" for k, v in kv.items())
        line = f"[{src}] {msg} | {extra}"
    else:
        line = f"[{src}] {msg}"
    lg.log(lvl, line)
