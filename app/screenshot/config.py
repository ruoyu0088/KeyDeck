"""TOML persistence for KeyDeck Screenshot Studio (screenshot.toml)."""

from __future__ import annotations

import tomllib
from dataclasses import dataclass
from pathlib import Path

from ..core.config_store import deep_merge_dicts, read_toml_dict
from ..core.toml_config import _toml_val


@dataclass
class ScreenshotConfig:
    enabled: bool = True
    save_dir: str = r"%USERPROFILE%\Pictures\KeyDeck"
    filename_template: str = "KeyDeck_{date:%Y%m%d}_{time:%H%M%S}.png"
    image_format: str = "png"  # "png" | "jpg"
    jpg_quality: int = 92
    enable_uia_tree: bool = True
    uia_max_depth: int = 4
    uia_timeout_ms: int = 220
    smart_expand_px: int = 3
    show_magnifier: bool = True
    magnifier_zoom: int = 4
    multi_select_mode: str = "bbox"  # "bbox" | "stitch_v" | "stitch_h"
    stitch_gap_px: int = 8
    copy_path_after_save: bool = True
    ocr_language: str = "auto"  # "auto" | "zh-Hans-CN" | "en-US" | "ja"


def _parse_screenshot_dict(data: dict) -> ScreenshotConfig:
    sec = data.get("screenshot", {})
    if not isinstance(sec, dict):
        sec = {}
    img_fmt = str(sec.get("image_format", "png")).strip().lower()
    if img_fmt not in ("png", "jpg"):
        img_fmt = "png"
    ms_mode = str(sec.get("multi_select_mode", "bbox")).strip().lower()
    if ms_mode not in ("bbox", "stitch_v", "stitch_h"):
        ms_mode = "bbox"
    return ScreenshotConfig(
        enabled=bool(sec.get("enabled", True)),
        save_dir=str(sec.get("save_dir", r"%USERPROFILE%\Pictures\KeyDeck")).strip()
        or r"%USERPROFILE%\Pictures\KeyDeck",
        filename_template=str(
            sec.get("filename_template", "KeyDeck_{date:%Y%m%d}_{time:%H%M%S}.png")
        ).strip()
        or "KeyDeck_{date:%Y%m%d}_{time:%H%M%S}.png",
        image_format=img_fmt,
        jpg_quality=max(50, min(100, int(sec.get("jpg_quality", 92)))),
        enable_uia_tree=bool(sec.get("enable_uia_tree", True)),
        uia_max_depth=max(1, min(8, int(sec.get("uia_max_depth", 4)))),
        uia_timeout_ms=max(50, min(1500, int(sec.get("uia_timeout_ms", 220)))),
        smart_expand_px=max(0, min(16, int(sec.get("smart_expand_px", 3)))),
        show_magnifier=bool(sec.get("show_magnifier", True)),
        magnifier_zoom=max(2, min(8, int(sec.get("magnifier_zoom", 4)))),
        multi_select_mode=ms_mode,
        stitch_gap_px=max(0, min(40, int(sec.get("stitch_gap_px", 8)))),
        copy_path_after_save=bool(sec.get("copy_path_after_save", True)),
        ocr_language=str(sec.get("ocr_language", "auto")).strip() or "auto",
    )


def load_screenshot_config(path: Path) -> ScreenshotConfig:
    if not path.exists():
        cfg = ScreenshotConfig()
        save_screenshot_config(cfg, path)
        return cfg
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return ScreenshotConfig()
    return _parse_screenshot_dict(data)


def load_screenshot_config_merged(
    repo_path: Path | None,
    local_path: Path | None,
) -> ScreenshotConfig:
    has_repo = repo_path is not None and repo_path.exists()
    has_local = local_path is not None and local_path.exists()
    if not has_repo and not has_local:
        target = local_path or repo_path
        cfg = ScreenshotConfig()
        if target is not None:
            save_screenshot_config(cfg, target)
        return cfg
    base = read_toml_dict(repo_path) if has_repo and repo_path is not None else {}
    over = read_toml_dict(local_path) if has_local and local_path is not None else {}
    return _parse_screenshot_dict(deep_merge_dicts(base, over))


def save_screenshot_config(cfg: ScreenshotConfig, path: Path) -> None:
    lines = [
        "# KeyDeck 截图工作区设置 (TOML)",
        "",
        "[screenshot]",
        f"enabled = {_toml_val(bool(cfg.enabled))}",
        f"save_dir = {_toml_val(cfg.save_dir)}",
        f"filename_template = {_toml_val(cfg.filename_template)}",
        f"image_format = {_toml_val(cfg.image_format)}",
        f"jpg_quality = {_toml_val(int(cfg.jpg_quality))}",
        f"enable_uia_tree = {_toml_val(bool(cfg.enable_uia_tree))}",
        f"uia_max_depth = {_toml_val(int(cfg.uia_max_depth))}",
        f"uia_timeout_ms = {_toml_val(int(cfg.uia_timeout_ms))}",
        f"smart_expand_px = {_toml_val(int(cfg.smart_expand_px))}",
        f"show_magnifier = {_toml_val(bool(cfg.show_magnifier))}",
        f"magnifier_zoom = {_toml_val(int(cfg.magnifier_zoom))}",
        f"multi_select_mode = {_toml_val(cfg.multi_select_mode)}",
        f"stitch_gap_px = {_toml_val(int(cfg.stitch_gap_px))}",
        f"copy_path_after_save = {_toml_val(bool(cfg.copy_path_after_save))}",
        f"ocr_language = {_toml_val(cfg.ocr_language)}",
        "",
    ]
    text = "\n".join(lines)
    tomllib.loads(text)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def save_screenshot_config_delta(
    cfg: ScreenshotConfig,
    repo_path: Path | None,
    local_path: Path,
) -> None:
    if repo_path is None or repo_path.resolve() == local_path.resolve() or not repo_path.exists():
        save_screenshot_config(cfg, local_path)
        return
    base = load_screenshot_config(repo_path)
    fields = [
        ("enabled", bool(cfg.enabled), bool(base.enabled)),
        ("save_dir", cfg.save_dir, base.save_dir),
        ("filename_template", cfg.filename_template, base.filename_template),
        ("image_format", cfg.image_format, base.image_format),
        ("jpg_quality", int(cfg.jpg_quality), int(base.jpg_quality)),
        ("enable_uia_tree", bool(cfg.enable_uia_tree), bool(base.enable_uia_tree)),
        ("uia_max_depth", int(cfg.uia_max_depth), int(base.uia_max_depth)),
        ("uia_timeout_ms", int(cfg.uia_timeout_ms), int(base.uia_timeout_ms)),
        ("smart_expand_px", int(cfg.smart_expand_px), int(base.smart_expand_px)),
        ("show_magnifier", bool(cfg.show_magnifier), bool(base.show_magnifier)),
        ("magnifier_zoom", int(cfg.magnifier_zoom), int(base.magnifier_zoom)),
        ("multi_select_mode", cfg.multi_select_mode, base.multi_select_mode),
        ("stitch_gap_px", int(cfg.stitch_gap_px), int(base.stitch_gap_px)),
        ("copy_path_after_save", bool(cfg.copy_path_after_save), bool(base.copy_path_after_save)),
        ("ocr_language", cfg.ocr_language, base.ocr_language),
    ]
    diffs = [(k, v) for k, v, bv in fields if v != bv]
    if not diffs:
        local_path.unlink(missing_ok=True)
        return
    lines = ["# KeyDeck 截图本地增量设置（仅保存与 configs/screenshot.toml 的差异）", "", "[screenshot]"]
    for k, v in diffs:
        lines.append(f"{k} = {_toml_val(v)}")
    lines.append("")
    text = "\n".join(lines)
    tomllib.loads(text)
    local_path.parent.mkdir(parents=True, exist_ok=True)
    local_path.write_text(text, encoding="utf-8")
