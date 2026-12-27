"""Offline Windows 10/11 OCR via WinRT Windows.Media.Ocr (zero external models)."""

from __future__ import annotations

import asyncio
import re
import time
from PIL import Image

from ..core.app_log import log_event

_CJK_SPACE_RE = re.compile(r"(?<=[\u4e00-\u9fff\u3040-\u30ff])\s+(?=[\u4e00-\u9fff\u3040-\u30ff])")


def clean_ocr_text(raw: str) -> str:
    """Remove spurious spaces Windows OCR inserts between adjacent CJK characters."""
    lines = [_CJK_SPACE_RE.sub("", ln).strip() for ln in raw.splitlines()]
    return "\n".join(ln for ln in lines if ln)


async def _ocr_async(img: Image.Image, language: str = "auto") -> tuple[bool, str]:
    try:
        from winrt.windows.globalization import Language
        from winrt.windows.graphics.imaging import BitmapAlphaMode, BitmapPixelFormat, SoftwareBitmap
        from winrt.windows.media.ocr import OcrEngine
        from winrt.windows.storage.streams import DataWriter
    except Exception as exc:
        return False, f"Windows WinRT OCR 不可用: {exc}"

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


def ocr_pil_image(img: Image.Image, *, language: str = "auto") -> tuple[bool, str]:
    """Synchronously run offline Windows OCR on a PIL Image."""
    t0 = time.perf_counter()
    log_event("SHOT_OCR", "START", size=f"{img.width}x{img.height}", lang=language)
    try:
        ok, res = asyncio.run(_ocr_async(img, language=language))
        dt_ms = round((time.perf_counter() - t0) * 1000.0, 1)
        log_event("SHOT_OCR", "DONE", level="ok" if ok else "warn", ok=ok, chars=len(res), ms=dt_ms)
        return ok, res
    except Exception as exc:
        log_event("SHOT_OCR", "ERR", level="err", err=str(exc))
        return False, f"OCR 识别失败: {exc}"
