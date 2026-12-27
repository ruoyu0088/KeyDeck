"""Offline Windows 10/11 OCR via WinRT Windows.Media.Ocr (zero external models).

Tries in-process Python ``winrt`` bindings first; if those sub-packages are not
installed, automatically falls back to Windows PowerShell 5.1 native WinRT
``Windows.Media.Ocr.OcrEngine`` (works out-of-the-box on any Windows 10/11 PC).
"""

from __future__ import annotations

import asyncio
import os
import re
import subprocess
import tempfile
import time
from pathlib import Path
from PIL import Image

from ..core.app_log import log_event

_CJK_SPACE_RE = re.compile(r"(?<=[\u4e00-\u9fff\u3040-\u30ff])\s+(?=[\u4e00-\u9fff\u3040-\u30ff])")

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
    """Remove spurious spaces Windows OCR inserts between adjacent CJK characters."""
    lines = [_CJK_SPACE_RE.sub("", ln).strip() for ln in raw.splitlines()]
    return "\n".join(ln for ln in lines if ln)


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
    # Upscale very small crops slightly so Windows OCR can read them reliably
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


def ocr_pil_image(img: Image.Image, *, language: str = "auto") -> tuple[bool, str]:
    """Synchronously run offline Windows OCR on a PIL Image."""
    t0 = time.perf_counter()
    log_event("SHOT_OCR", "START", size=f"{img.width}x{img.height}", lang=language)
    backend = "winrt_py"
    try:
        try:
            ok, res = asyncio.run(_ocr_python_winrt_async(img, language=language))
        except ImportError:
            backend = "winrt_ps"
            ok, res = _ocr_powershell_winrt(img, language=language)
        dt_ms = round((time.perf_counter() - t0) * 1000.0, 1)
        log_event(
            "SHOT_OCR",
            "DONE",
            level="ok" if ok else "warn",
            backend=backend,
            ok=ok,
            chars=len(res),
            ms=dt_ms,
        )
        return ok, res
    except Exception as exc:
        log_event("SHOT_OCR", "ERR", level="err", backend=backend, err=str(exc))
        return False, f"OCR 识别失败: {exc}"
