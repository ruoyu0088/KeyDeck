"""TOML persistence for KeyDeck Screenshot Studio (screenshot.toml)."""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from ..core.config_store import deep_merge_dicts, read_toml_dict
from ..core.toml_config import _toml_val


@dataclass
class OcrModelConfig:
    """Single OCR backend/model entry under ``[ocr.models.<id>]``."""

    id: str
    enabled: bool = True
    backend: str = "windows_ocr"  # "rapidocr_ppocrv5" | "windows_ocr"
    variant: str = "mobile"  # "mobile" | "server" (for rapidocr_ppocrv5)
    model_dir: str = ""
    use_gpu: bool = False
    use_cls: bool = False
    text_score: float = 0.5
    box_thresh: float = 0.5
    unclip_ratio: float = 1.6
    language: str = "auto"  # for windows_ocr
    preprocess: bool = True  # for windows_ocr (grayscale + dark-invert + 2x upscale)

    def resolved_model_dir(self) -> str:
        raw = self.model_dir.strip()
        if not raw:
            return ""
        return str(Path(os.path.expandvars(raw)).expanduser())


def default_ocr_order() -> list[str]:
    return ["paddleocr_v5_mobile", "paddleocr_v5_server", "windows_ocr"]


def default_ocr_models() -> dict[str, OcrModelConfig]:
    return {
        "paddleocr_v5_mobile": OcrModelConfig(
            id="paddleocr_v5_mobile",
            enabled=True,
            backend="rapidocr_ppocrv5",
            variant="mobile",
            model_dir="",
            use_gpu=True,
            use_cls=False,
            text_score=0.5,
            box_thresh=0.5,
            unclip_ratio=1.6,
        ),
        "paddleocr_v5_server": OcrModelConfig(
            id="paddleocr_v5_server",
            enabled=True,
            backend="rapidocr_ppocrv5",
            variant="server",
            model_dir="",
            use_gpu=True,
            use_cls=False,
            text_score=0.5,
            box_thresh=0.5,
            unclip_ratio=1.6,
        ),
        "windows_ocr": OcrModelConfig(
            id="windows_ocr",
            enabled=True,
            backend="windows_ocr",
            language="auto",
            preprocess=True,
        ),
    }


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
    multi_select_mode: str = "bbox"  # "bbox" | "stitch_v" | "stitch_h" | "pack"
    stitch_gap_px: int = 8
    bbox_mask_opacity: int = 55  # 0..100% dim mask over unselected areas in multi-select bbox mode
    copy_path_after_save: bool = True
    ocr_language: str = "auto"  # legacy / default fallback for windows_ocr
    ocr_order: list[str] = field(default_factory=default_ocr_order)
    ocr_models: dict[str, OcrModelConfig] = field(default_factory=default_ocr_models)


def _parse_ocr_model(mid: str, raw: dict, fallback_lang: str = "auto") -> OcrModelConfig:
    backend = str(raw.get("backend", "windows_ocr")).strip().lower() or "windows_ocr"
    variant = str(raw.get("variant", "mobile")).strip().lower() or "mobile"
    if variant not in ("mobile", "server"):
        variant = "mobile"
    return OcrModelConfig(
        id=mid,
        enabled=bool(raw.get("enabled", True)),
        backend=backend,
        variant=variant,
        model_dir=str(raw.get("model_dir", "")).strip(),
        use_gpu=bool(raw.get("use_gpu", variant == "server")),
        use_cls=bool(raw.get("use_cls", False)),
        text_score=max(0.05, min(0.99, float(raw.get("text_score", 0.5)))),
        box_thresh=max(0.05, min(0.95, float(raw.get("box_thresh", 0.5)))),
        unclip_ratio=max(1.0, min(3.0, float(raw.get("unclip_ratio", 1.6)))),
        language=str(raw.get("language", fallback_lang)).strip() or fallback_lang,
        preprocess=bool(raw.get("preprocess", True)),
    )


def _parse_screenshot_dict(data: dict) -> ScreenshotConfig:
    sec = data.get("screenshot", {})
    if not isinstance(sec, dict):
        sec = {}
    img_fmt = str(sec.get("image_format", "png")).strip().lower()
    if img_fmt not in ("png", "jpg"):
        img_fmt = "png"
    ms_mode = str(sec.get("multi_select_mode", "bbox")).strip().lower()
    if ms_mode not in ("bbox", "stitch_v", "stitch_h", "pack"):
        ms_mode = "bbox"
    ocr_lang = str(sec.get("ocr_language", "auto")).strip() or "auto"

    ocr_sec = data.get("ocr", {})
    if not isinstance(ocr_sec, dict):
        ocr_sec = {}

    raw_models = ocr_sec.get("models", {})
    if not isinstance(raw_models, dict) or not raw_models:
        models = default_ocr_models()
        if "windows_ocr" in models:
            models["windows_ocr"].language = ocr_lang
    else:
        models = {}
        for mid, mdict in raw_models.items():
            if isinstance(mdict, dict):
                models[str(mid)] = _parse_ocr_model(str(mid), mdict, fallback_lang=ocr_lang)
        if not models:
            models = default_ocr_models()

    raw_order = ocr_sec.get("order")
    if isinstance(raw_order, list) and raw_order:
        order = [str(x).strip() for x in raw_order if str(x).strip()]
    else:
        order = [k for k in default_ocr_order() if k in models] + [
            k for k in models if k not in default_ocr_order()
        ]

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
        bbox_mask_opacity=max(0, min(100, int(sec.get("bbox_mask_opacity", 55)))),
        copy_path_after_save=bool(sec.get("copy_path_after_save", True)),
        ocr_language=ocr_lang,
        ocr_order=order,
        ocr_models=models,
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


def _serialize_ocr_model_fields(m: OcrModelConfig) -> list[tuple[str, object]]:
    if m.backend == "windows_ocr":
        return [
            ("enabled", bool(m.enabled)),
            ("backend", m.backend),
            ("language", m.language),
            ("preprocess", bool(m.preprocess)),
        ]
    return [
        ("enabled", bool(m.enabled)),
        ("backend", m.backend),
        ("variant", m.variant),
        ("model_dir", m.model_dir),
        ("use_gpu", bool(m.use_gpu)),
        ("use_cls", bool(m.use_cls)),
        ("text_score", round(float(m.text_score), 3)),
        ("box_thresh", round(float(m.box_thresh), 3)),
        ("unclip_ratio", round(float(m.unclip_ratio), 3)),
    ]


def save_screenshot_config(cfg: ScreenshotConfig, path: Path) -> None:
    lines = [
        "# KeyDeck 截图工作区与离线 OCR 设置 (TOML)",
        "# 通用默认保存在 configs/screenshot.toml；本机路径与模型目录覆盖保存在 configs.local/screenshot.toml",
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
        f"bbox_mask_opacity = {_toml_val(int(cfg.bbox_mask_opacity))}",
        f"copy_path_after_save = {_toml_val(bool(cfg.copy_path_after_save))}",
        f"ocr_language = {_toml_val(cfg.ocr_language)}",
        "",
        "[ocr]",
        "# 按顺序尝试列表中第一个可用的 OCR 模型；本机模型目录请在 configs.local/screenshot.toml 中配置",
        f"order = {_toml_val(list(cfg.ocr_order))}",
    ]
    ordered_ids = list(cfg.ocr_order) + [k for k in cfg.ocr_models if k not in cfg.ocr_order]
    for mid in ordered_ids:
        m = cfg.ocr_models.get(mid)
        if m is None:
            continue
        lines.append("")
        lines.append(f"[ocr.models.{mid}]")
        for k, v in _serialize_ocr_model_fields(m):
            lines.append(f"{k} = {_toml_val(v)}")
    lines.append("")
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
        ("bbox_mask_opacity", int(cfg.bbox_mask_opacity), int(base.bbox_mask_opacity)),
        ("copy_path_after_save", bool(cfg.copy_path_after_save), bool(base.copy_path_after_save)),
        ("ocr_language", cfg.ocr_language, base.ocr_language),
    ]
    sec_diffs = [(k, v) for k, v, bv in fields if v != bv]

    order_diff = list(cfg.ocr_order) != list(base.ocr_order)
    model_diffs: dict[str, list[tuple[str, object]]] = {}
    for mid, m in cfg.ocr_models.items():
        bm = base.ocr_models.get(mid)
        cur_f = _serialize_ocr_model_fields(m)
        if bm is None:
            model_diffs[mid] = cur_f
        else:
            base_map = dict(_serialize_ocr_model_fields(bm))
            md = [(k, v) for k, v in cur_f if base_map.get(k) != v]
            if md:
                model_diffs[mid] = md

    if not sec_diffs and not order_diff and not model_diffs:
        local_path.unlink(missing_ok=True)
        return

    lines = ["# KeyDeck 截图与 OCR 本地增量设置（仅保存与 configs/screenshot.toml 的差异）"]
    if sec_diffs:
        lines.append("")
        lines.append("[screenshot]")
        for k, v in sec_diffs:
            lines.append(f"{k} = {_toml_val(v)}")
    if order_diff:
        lines.append("")
        lines.append("[ocr]")
        lines.append(f"order = {_toml_val(list(cfg.ocr_order))}")
    for mid, md in model_diffs.items():
        lines.append("")
        lines.append(f"[ocr.models.{mid}]")
        for k, v in md:
            lines.append(f"{k} = {_toml_val(v)}")
    lines.append("")
    text = "\n".join(lines)
    tomllib.loads(text)
    local_path.parent.mkdir(parents=True, exist_ok=True)
    local_path.write_text(text, encoding="utf-8")
