"""Multi-backend offline OCR dispatcher (PaddleOCR v5 RapidOCR ONNX + enhanced Windows WinRT OCR).

Backends are configured in ``screenshot.toml`` under ``[ocr]`` (ordered ``order`` list)
and ``[ocr.models.<id>]``. The dispatcher picks the first usable model in ``order``
and gracefully falls through to the next usable model on error.
"""

from __future__ import annotations

import asyncio
import importlib.util
import os
import re
import subprocess
import tempfile
import threading
import time
from pathlib import Path

import numpy as np
from PIL import Image, ImageOps

from ..core.app_log import log_event
from .config import OcrModelConfig, ScreenshotConfig

# Strip spurious spaces between adjacent CJK chars AND around CJK full-width punctuation
_CJK_CLASS = r"\u4e00-\u9fff\u3040-\u30ff\u3400-\u4dbf"
_CJK_PUNCT = r"，。！？；：（）【】《》、．“”‘’"
_CJK_SPACE_RE = re.compile(rf"(?<=[{_CJK_CLASS}])\s+(?=[{_CJK_CLASS}])")
_CJK_PUNCT_LEFT_RE = re.compile(rf"\s+(?=[{_CJK_PUNCT}])")
_CJK_PUNCT_RIGHT_RE = re.compile(rf"(?<=[{_CJK_PUNCT}])\s+(?=[{_CJK_CLASS}{_CJK_PUNCT}])")
_BULLET_START_RE = re.compile(r"^(?:[•·▪▫◦●○◆◇►▸\-*—–]|\d+[.、)）]|[（(]\d+[)）])\s*")
_TERM_PUNCT = set("。！？：；!?")

_RAPIDOCR_CACHE_LOCK = threading.Lock()
_RAPIDOCR_ENGINE_CACHE: dict[tuple[str, str, str, str, bool], object] = {}
_HAS_RAPIDOCR_DEPS: bool | None = None
_CUDA_DLLS_PRELOADED = False
_DLL_DIR_HANDLES: list[object] = []


def _ensure_cuda_dlls_preloaded() -> None:
    """Register NVIDIA CUDA/cuDNN wheel DLL directories and call ort.preload_dlls() once."""
    global _CUDA_DLLS_PRELOADED
    if _CUDA_DLLS_PRELOADED:
        return
    _CUDA_DLLS_PRELOADED = True
    try:
        import site
        import onnxruntime as ort

        extra_dirs: list[str] = []
        for sp in site.getsitepackages():
            nv_root = os.path.join(sp, "nvidia")
            if not os.path.isdir(nv_root):
                continue
            for sub in os.listdir(nv_root):
                for rel in (("bin", "x86_64"), ("bin",)):
                    cand = os.path.join(nv_root, sub, *rel)
                    if os.path.isdir(cand) and cand not in extra_dirs:
                        extra_dirs.append(cand)

        if extra_dirs:
            cur_path = os.environ.get("PATH", "")
            to_prepend = [d for d in extra_dirs if d.lower() not in cur_path.lower()]
            if to_prepend:
                os.environ["PATH"] = os.pathsep.join(to_prepend) + os.pathsep + cur_path
            if hasattr(os, "add_dll_directory"):
                for d in extra_dirs:
                    try:
                        _DLL_DIR_HANDLES.append(os.add_dll_directory(d))
                    except OSError:
                        pass

        if hasattr(ort, "preload_dlls"):
            ort.preload_dlls(cuda=True, cudnn=True, msvc=True)
    except Exception:
        pass

_PS_OCR_SCRIPT = r"""
param([string]$ImgPath, [string]$LangTag)
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

Add-Type -AssemblyName System.Runtime.WindowsRuntime
$asTaskGeneric = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and
    $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
})[0]

function Await-WinRT($WinRtTask, $ResultType) {
    $asTask = $asTaskGeneric.MakeGenericMethod($ResultType)
    $netTask = $asTask.Invoke($null, @($WinRtTask))
    try {
        $netTask.Wait(-1) | Out-Null
    } catch {
        $ex = $_.Exception
        while ($null -ne $ex.InnerException) { $ex = $ex.InnerException }
        throw $ex
    }
    return $netTask.Result
}

[Windows.Graphics.Imaging.BitmapDecoder, Windows.Graphics.Imaging, ContentType=WindowsRuntime] | Out-Null
[Windows.Graphics.Imaging.SoftwareBitmap, Windows.Graphics.Imaging, ContentType=WindowsRuntime] | Out-Null
[Windows.Globalization.Language, Windows.Globalization, ContentType=WindowsRuntime] | Out-Null
[Windows.Media.Ocr.OcrEngine, Windows.Media.Ocr, ContentType=WindowsRuntime] | Out-Null
[Windows.Media.Ocr.OcrResult, Windows.Media.Ocr, ContentType=WindowsRuntime] | Out-Null

$engine = $null
if ($LangTag -and $LangTag.ToLower() -ne 'auto') {
    try {
        $lang = [Windows.Globalization.Language]::new($LangTag)
        if ([Windows.Media.Ocr.OcrEngine]::IsLanguageSupported($lang)) {
            $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage($lang)
        }
    } catch {}
    if ($null -eq $engine) {
        $prefix = ($LangTag -split '-')[0].ToLower()
        foreach ($avail in [Windows.Media.Ocr.OcrEngine]::AvailableRecognizerLanguages) {
            if ($avail.LanguageTag.ToLower().StartsWith($prefix)) {
                $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage($avail)
                if ($null -ne $engine) { break }
            }
        }
    }
}
if ($null -eq $engine) {
    $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
}
if ($null -eq $engine) {
    $avails = [Windows.Media.Ocr.OcrEngine]::AvailableRecognizerLanguages
    if ($avails.Count -gt 0) {
        $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage($avails[0])
    }
}
if ($null -eq $engine) {
    [Console]::Error.WriteLine('NO_OCR_LANG')
    exit 2
}

$fs = [System.IO.File]::OpenRead($ImgPath)
try {
    $stream = [System.IO.WindowsRuntimeStreamExtensions]::AsRandomAccessStream($fs)
    try {
        $decoder = Await-WinRT ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
        $bitmap = Await-WinRT ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
        try {
            $res = Await-WinRT ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])
            if ($null -ne $res -and $null -ne $res.Lines) {
                foreach ($ln in $res.Lines) {
                    [Console]::Out.WriteLine($ln.Text)
                }
            }
        } finally {
            $bitmap.Dispose()
        }
    } finally {
        $stream.Dispose()
    }
} finally {
    $fs.Dispose()
}
"""


def clean_ocr_text(raw: str) -> str:
    """Remove spurious spaces Windows OCR inserts between adjacent CJK characters & punctuation."""
    out: list[str] = []
    for ln in raw.splitlines():
        s = _CJK_SPACE_RE.sub("", ln)
        s = _CJK_PUNCT_LEFT_RE.sub("", s)
        s = _CJK_PUNCT_RIGHT_RE.sub("", s)
        s = s.strip()
        if s:
            out.append(s)
    return "\n".join(out)


def _has_rapidocr_deps() -> bool:
    global _HAS_RAPIDOCR_DEPS
    if _HAS_RAPIDOCR_DEPS is None:
        _HAS_RAPIDOCR_DEPS = bool(
            importlib.util.find_spec("rapidocr") is not None
            and importlib.util.find_spec("onnxruntime") is not None
        )
    return _HAS_RAPIDOCR_DEPS


def _find_onnx(model_dir: str, preferred: list[str], keyword: str) -> str:
    for fn in preferred:
        p = os.path.join(model_dir, fn)
        if os.path.isfile(p):
            return p
    if os.path.isdir(model_dir):
        for fn in sorted(os.listdir(model_dir)):
            if fn.lower().endswith(".onnx") and keyword in fn.lower():
                return os.path.join(model_dir, fn)
    return ""


def _resolve_ppocrv5_files(model_dir: str, variant: str) -> tuple[str, str, str]:
    is_server = variant == "server"
    det = _find_onnx(
        model_dir,
        ["ch_PP-OCRv5_det_server.onnx", "ch_PP-OCRv5_det_mobile.onnx"]
        if is_server
        else ["ch_PP-OCRv5_det_mobile.onnx", "ch_PP-OCRv5_det_server.onnx"],
        "det",
    )
    cls = _find_onnx(
        model_dir,
        ["ch_PP-LCNet_x1_0_textline_ori_cls_server.onnx", "ch_PP-LCNet_x0_25_textline_ori_cls_mobile.onnx"]
        if is_server
        else ["ch_PP-LCNet_x0_25_textline_ori_cls_mobile.onnx", "ch_PP-LCNet_x1_0_textline_ori_cls_server.onnx"],
        "cls",
    )
    rec = _find_onnx(
        model_dir,
        ["ch_PP-OCRv5_rec_server.onnx", "ch_PP-OCRv5_rec_mobile.onnx"]
        if is_server
        else ["ch_PP-OCRv5_rec_mobile.onnx", "ch_PP-OCRv5_rec_server.onnx"],
        "rec",
    )
    return det, cls, rec


def check_ocr_model_usable(m: OcrModelConfig) -> tuple[bool, str]:
    """Fast non-blocking check returning ``(usable, status_message)`` for *m*."""
    if not m.enabled:
        return False, "已禁用"
    if m.backend == "rapidocr_ppocrv5":
        if not _has_rapidocr_deps():
            return False, "未安装 rapidocr / onnxruntime"
        mdir = m.resolved_model_dir()
        if not mdir:
            return False, "未配置模型路径 (configs.local)"
        if not os.path.isdir(mdir):
            return False, "模型目录不存在"
        det, _cls, rec = _resolve_ppocrv5_files(mdir, m.variant)
        if not det or not rec:
            return False, "目录缺少 det/rec .onnx 文件"
        return True, f"可用 (PP-OCRv5 {m.variant.upper()})"
    if m.backend == "windows_ocr":
        return True, "可用 (Windows 内置)"
    return False, f"未知后端: {m.backend}"


def _get_rapidocr_engine(m: OcrModelConfig):
    mdir = m.resolved_model_dir()
    det_path, cls_path, rec_path = _resolve_ppocrv5_files(mdir, m.variant)
    if not det_path or not rec_path:
        raise FileNotFoundError(f"PP-OCRv5 缺少 det/rec 模型文件: {mdir}")

    if m.use_gpu:
        _ensure_cuda_dlls_preloaded()

    import onnxruntime as ort
    from rapidocr import EngineType, ModelType, OCRVersion, RapidOCR

    cuda_ok = bool(m.use_gpu and "CUDAExecutionProvider" in ort.get_available_providers())
    ck = (det_path, cls_path, rec_path, m.variant, cuda_ok)
    with _RAPIDOCR_CACHE_LOCK:
        cached = _RAPIDOCR_ENGINE_CACHE.get(ck)
        if cached is not None:
            return cached

    mtype = ModelType.SERVER if m.variant == "server" else ModelType.MOBILE
    params: dict = {
        "Det.engine_type": EngineType.ONNXRUNTIME,
        "Det.ocr_version": OCRVersion.PPOCRV5,
        "Det.model_type": mtype,
        "Det.model_path": det_path,
        "Rec.engine_type": EngineType.ONNXRUNTIME,
        "Rec.ocr_version": OCRVersion.PPOCRV5,
        "Rec.model_type": mtype,
        "Rec.model_path": rec_path,
        "EngineConfig.onnxruntime.use_cuda": cuda_ok,
    }
    if cls_path and os.path.isfile(cls_path):
        params.update({
            "Cls.engine_type": EngineType.ONNXRUNTIME,
            "Cls.ocr_version": OCRVersion.PPOCRV5,
            "Cls.model_type": mtype,
            "Cls.model_path": cls_path,
        })

    engine = RapidOCR(params=params)
    with _RAPIDOCR_CACHE_LOCK:
        _RAPIDOCR_ENGINE_CACHE[ck] = engine
    return engine


def _join_segments(prev: str, curr: str, *, gap_px: float = 0.0, line_h: float = 16.0) -> str:
    """Join two adjacent text spans on the same line or across a soft wrap."""
    if not prev:
        return curr
    if not curr:
        return prev
    a = prev[-1]
    b = curr[0]
    a_ascii = a.isascii() and (a.isalnum() or a in "_./)")
    b_ascii = b.isascii() and (b.isalnum() or b in "_(/")
    if a_ascii and b_ascii:
        return f"{prev} {curr}"
    # Preserve space when there is a clear visual gap between mixed CJK/ASCII spans
    if gap_px > line_h * 0.45 and (a.isascii() != b.isascii()):
        return f"{prev} {curr}"
    return f"{prev}{curr}"


def reconstruct_ocr_paragraphs(boxes, txts) -> str:
    """Reconstruct natural visual lines and soft-wrapped paragraphs from OCR bounding boxes."""
    spans: list[tuple[float, float, float, float, str]] = []
    for quad, txt in zip(boxes, txts):
        s = str(txt).strip()
        if not s:
            continue
        q = np.asarray(quad, dtype=np.float32).reshape(-1, 2)
        x1 = float(np.min(q[:, 0]))
        y1 = float(np.min(q[:, 1]))
        x2 = float(np.max(q[:, 0]))
        y2 = float(np.max(q[:, 1]))
        spans.append((x1, y1, x2, y2, s))

    if not spans:
        return ""

    # 1. Cluster spans on the same horizontal visual line
    spans.sort(key=lambda sp: ((sp[1] + sp[3]) * 0.5, sp[0]))
    raw_lines: list[list[tuple[float, float, float, float, str]]] = []
    for sp in spans:
        x1, y1, x2, y2, _ = sp
        yc = (y1 + y2) * 0.5
        h = max(1.0, y2 - y1)
        placed = False
        for grp in raw_lines:
            gy1 = min(g[1] for g in grp)
            gy2 = max(g[3] for g in grp)
            gyc = (gy1 + gy2) * 0.5
            gh = max(1.0, gy2 - gy1)
            overlap = min(y2, gy2) - max(y1, gy1)
            if abs(yc - gyc) <= 0.55 * min(h, gh) or overlap >= 0.45 * min(h, gh):
                grp.append(sp)
                placed = True
                break
        if not placed:
            raw_lines.append([sp])

    # Sort visual lines top-to-bottom and merge same-line spans left-to-right
    lines: list[tuple[float, float, float, float, str]] = []
    for grp in raw_lines:
        grp.sort(key=lambda g: g[0])
        lx1 = grp[0][0]
        lx2 = max(g[2] for g in grp)
        ly1 = min(g[1] for g in grp)
        ly2 = max(g[3] for g in grp)
        lh = max(1.0, ly2 - ly1)
        merged = grp[0][4]
        prev_x2 = grp[0][2]
        for g in grp[1:]:
            gap = g[0] - prev_x2
            merged = _join_segments(merged, g[4], gap_px=gap, line_h=lh)
            prev_x2 = max(prev_x2, g[2])
        lines.append((lx1, ly1, lx2, ly2, merged))

    lines.sort(key=lambda ln: ln[1])
    if len(lines) == 1:
        return lines[0][4]

    # 2. Merge soft-wrapped visual lines into logical paragraphs
    heights = sorted(max(1.0, ln[3] - ln[1]) for ln in lines)
    med_h = heights[len(heights) // 2]
    max_x2 = max(ln[2] for ln in lines)

    paragraphs: list[str] = [lines[0][4]]
    prev = lines[0]
    for curr in lines[1:]:
        px1, py1, px2, py2, ptxt = prev
        cx1, cy1, cx2, cy2, ctxt = curr
        lh = max(med_h, py2 - py1, cy2 - cy1)
        v_gap = cy1 - py2
        right_slack = max_x2 - px2

        starts_bullet = bool(_BULLET_START_RE.match(ctxt))
        ends_strong = bool(ptxt) and (ptxt[-1] in _TERM_PUNCT)
        indented = (cx1 - px1) > 1.5 * med_h
        big_vgap = v_gap > 0.75 * lh
        prev_short = right_slack > 3.2 * med_h
        ends_para = ends_strong and right_slack > 1.6 * med_h

        if big_vgap or starts_bullet or indented or prev_short or ends_para:
            paragraphs.append(ctxt)
        else:
            paragraphs[-1] = _join_segments(paragraphs[-1], ctxt, gap_px=0.0, line_h=lh)
        prev = curr

    return "\n".join(paragraphs)


def _pad_for_ppocrv5(img: Image.Image) -> Image.Image:
    """Add seamless background-color margin so DBNet detects tightly-cropped / single-line text."""
    rgb_img = img.convert("RGB")
    arr = np.asarray(rgb_img, dtype=np.uint8)
    h, w = arr.shape[:2]
    if h == 0 or w == 0:
        return rgb_img
    border_pixels = np.concatenate(
        [arr[0, :, :], arr[-1, :, :], arr[:, 0, :], arr[:, -1, :]],
        axis=0,
    )
    med = np.median(border_pixels, axis=0).astype(np.uint8)
    fill = (int(med[0]), int(med[1]), int(med[2]))
    pad_x = max(48, (160 - w + 1) // 2)
    pad_y = max(48, (160 - h + 1) // 2)
    return ImageOps.expand(rgb_img, border=(pad_x, pad_y, pad_x, pad_y), fill=fill)


def _ocr_rapidocr_ppocrv5(img: Image.Image, m: OcrModelConfig) -> tuple[bool, str]:
    engine = _get_rapidocr_engine(m)
    padded = _pad_for_ppocrv5(img)
    rgb = np.asarray(padded, dtype=np.uint8)
    bgr = np.ascontiguousarray(rgb[:, :, ::-1])
    res = engine(
        bgr,
        use_det=True,
        use_cls=bool(m.use_cls),
        use_rec=True,
        text_score=float(m.text_score),
        box_thresh=float(m.box_thresh),
        unclip_ratio=float(m.unclip_ratio),
    )
    boxes = getattr(res, "boxes", None)
    txts = getattr(res, "txts", None) or []
    if boxes is not None and len(boxes) == len(txts) and len(txts) > 0:
        text = reconstruct_ocr_paragraphs(boxes, txts)
    else:
        lines = [str(t).strip() for t in txts if str(t).strip()]
        text = "\n".join(lines)
    if not text:
        return False, "未识别到文字"
    return True, text


def _preprocess_for_windows_ocr(img: Image.Image) -> Image.Image:
    """Grayscale + auto dark-theme invert + 2x Lanczos upscale + white margin for Windows OCR."""
    gray = img.convert("L")
    arr = np.asarray(gray, dtype=np.uint8)
    if float(arr.mean()) < 128.0:
        gray = ImageOps.invert(gray)
    w, h = gray.size
    if max(w, h) < 1600:
        gray = gray.resize((w * 2, h * 2), Image.Resampling.LANCZOS)
    padded = ImageOps.expand(gray, border=20, fill=255)
    return padded.convert("RGB")


async def _ocr_python_winrt_async(img: Image.Image, language: str = "auto") -> tuple[bool, str]:
    from winrt.windows.globalization import Language
    from winrt.windows.graphics.imaging import BitmapAlphaMode, BitmapPixelFormat, SoftwareBitmap
    from winrt.windows.media.ocr import OcrEngine
    from winrt.windows.storage.streams import DataWriter

    engine = None
    if language and language.lower() != "auto":
        try:
            lang = Language(language)
            if OcrEngine.is_language_supported(lang):
                engine = OcrEngine.try_create_from_language(lang)
        except Exception:
            engine = None
    if engine is None:
        engine = OcrEngine.try_create_from_user_profile_languages()
    if engine is None:
        return False, "系统未安装可用的 Windows OCR 语言包"

    rgba = img.convert("RGBA")
    w, h = rgba.size
    writer = DataWriter()
    writer.write_bytes(rgba.tobytes())
    buf = writer.detach_buffer()
    sb = SoftwareBitmap.create_copy_from_buffer(
        buf,
        BitmapPixelFormat.RGBA8,
        w,
        h,
        BitmapAlphaMode.PREMULTIPLIED,
    )
    res = await engine.recognize_async(sb)
    lines = [str(ln.text) for ln in res.lines] if res and res.lines else []
    text = clean_ocr_text("\n".join(lines))
    if not text:
        return False, "未识别到文字"
    return True, text


def _ocr_powershell_winrt(img: Image.Image, language: str = "auto") -> tuple[bool, str]:
    """Zero-dependency fallback using Windows PowerShell 5.1 native WinRT OcrEngine."""
    work_img = img.convert("RGB")
    if work_img.width < 48 or work_img.height < 28:
        work_img = work_img.resize((work_img.width * 2, work_img.height * 2), Image.Resampling.LANCZOS)

    fd_img, img_path = tempfile.mkstemp(prefix="keydeck_ocr_", suffix=".png")
    fd_ps, ps_path = tempfile.mkstemp(prefix="keydeck_ocr_", suffix=".ps1")
    try:
        os.close(fd_img)
        os.close(fd_ps)
        work_img.save(img_path, format="PNG")
        Path(ps_path).write_text(_PS_OCR_SCRIPT, encoding="utf-8-sig")

        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        proc = subprocess.run(
            [
                "powershell.exe",
                "-NoProfile",
                "-NonInteractive",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                ps_path,
                "-ImgPath",
                img_path,
                "-LangTag",
                language or "auto",
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=15,
            creationflags=flags,
        )
        if proc.returncode == 2 or "NO_OCR_LANG" in (proc.stderr or ""):
            return False, "系统未安装可用的 Windows OCR 语言包"
        if proc.returncode != 0:
            err = (proc.stderr or proc.stdout or f"exit {proc.returncode}").strip()
            return False, f"Windows OCR 执行失败: {err[:160]}"
        text = clean_ocr_text(proc.stdout or "")
        if not text:
            return False, "未识别到文字"
        return True, text
    finally:
        for p in (img_path, ps_path):
            try:
                Path(p).unlink(missing_ok=True)
            except Exception:
                pass


def _ocr_windows(img: Image.Image, m: OcrModelConfig) -> tuple[bool, str]:
    work = _preprocess_for_windows_ocr(img) if m.preprocess else img
    try:
        return asyncio.run(_ocr_python_winrt_async(work, language=m.language))
    except ImportError:
        return _ocr_powershell_winrt(work, language=m.language)


def ocr_pil_image_detailed(
    img: Image.Image,
    *,
    cfg: ScreenshotConfig | None = None,
    language: str = "auto",
) -> tuple[bool, str, str]:
    """Run OCR using the first usable model in ``cfg.ocr_order``.

    Returns ``(ok, text_or_error, used_model_id)``.
    """
    t0 = time.perf_counter()
    if cfg is None:
        models = [OcrModelConfig(id="windows_ocr", backend="windows_ocr", language=language, preprocess=True)]
    else:
        models = [cfg.ocr_models[mid] for mid in cfg.ocr_order if mid in cfg.ocr_models]
        if not models:
            models = [OcrModelConfig(id="windows_ocr", backend="windows_ocr", language=cfg.ocr_language, preprocess=True)]

    log_event(
        "SHOT_OCR",
        "START",
        size=f"{img.width}x{img.height}",
        candidates=[m.id for m in models],
    )
    last_err = "没有可用的 OCR 模型"
    for m in models:
        usable, reason = check_ocr_model_usable(m)
        if not usable:
            log_event("SHOT_OCR", "SKIP", model=m.id, reason=reason)
            continue
        try:
            if m.backend == "rapidocr_ppocrv5":
                ok, res = _ocr_rapidocr_ppocrv5(img, m)
            elif m.backend == "windows_ocr":
                ok, res = _ocr_windows(img, m)
            else:
                continue
            dt_ms = round((time.perf_counter() - t0) * 1000.0, 1)
            log_event(
                "SHOT_OCR",
                "DONE",
                level="ok" if ok else "warn",
                model=m.id,
                backend=m.backend,
                ok=ok,
                chars=len(res),
                ms=dt_ms,
            )
            return ok, res, m.id
        except Exception as exc:
            last_err = f"{m.id} 失败: {exc}"
            log_event("SHOT_OCR", "BACKEND_ERR", level="warn", model=m.id, err=str(exc))
            continue

    log_event("SHOT_OCR", "ALL_FAILED", level="err", err=last_err)
    return False, last_err, ""


def ocr_pil_image(
    img: Image.Image,
    *,
    cfg: ScreenshotConfig | None = None,
    language: str = "auto",
) -> tuple[bool, str]:
    """Synchronously run offline OCR on a PIL Image."""
    ok, res, _mid = ocr_pil_image_detailed(img, cfg=cfg, language=language)
    return ok, res
