"""Cached full-pinyin, initials, and fuzzy-pinyin (模糊音) matcher for Chinese text."""

from __future__ import annotations

import re
from functools import lru_cache

from .commander.matcher import MIN_SCORE, match_score

try:
    from pypinyin import Style, lazy_pinyin
except Exception:  # pragma: no cover
    lazy_pinyin = None  # type: ignore[assignment]
    Style = None  # type: ignore[assignment]

_HAS_CJK_RE = re.compile(r"[\u4e00-\u9fff]")
_ASCII_QUERY_RE = re.compile(r"^[a-z0-9\s]+$")


def _fuzzy_syllable(syl: str) -> str:
    """Normalize a single lowercase pinyin syllable with common Chinese fuzzy rules."""
    s = syl
    # Initials (声母模糊音): zh/z, ch/c, sh/s, l/n, f/h, r/l
    if s.startswith("zh"):
        s = "z" + s[2:]
    elif s.startswith("ch"):
        s = "c" + s[2:]
    elif s.startswith("sh"):
        s = "s" + s[2:]
    elif s.startswith("n"):
        s = "l" + s[1:]
    elif s.startswith("r"):
        s = "l" + s[1:]
    elif s.startswith("h"):
        s = "f" + s[1:]

    # Finals (韵母模糊音): ang/an, eng/en, ing/in
    if s.endswith("ang"):
        s = s[:-1]
    elif s.endswith("eng"):
        s = s[:-1]
    elif s.endswith("ing"):
        s = s[:-1]
    return s


def _fuzzy_query(q: str) -> str:
    """Apply compatible fuzzy normalization to a continuous ASCII query string."""
    s = q.lower().replace(" ", "")
    s = s.replace("zh", "z").replace("ch", "c").replace("sh", "s")
    s = s.replace("ang", "an").replace("eng", "en").replace("ing", "in")
    # Note: we intentionally avoid globally rewriting every 'n'/'h'/'r' inside an
    # unsegmented query (since 'n' appears in finals like 'an', 'en', 'in'),
    # while initial-only fuzzy pairs like zh/ch/sh and -ng/-n work cleanly on continuous strings.
    return s


@lru_cache(maxsize=4096)
def _pinyin_forms(text: str) -> tuple[str, str, str, str]:
    """Return (full_py, initials, fuzzy_py, fuzzy_initials) for a Chinese-containing string."""
    if lazy_pinyin is None or not text or not _HAS_CJK_RE.search(text):
        return "", "", "", ""
    syls = [s.lower() for s in lazy_pinyin(text, style=Style.NORMAL, errors="default") if s.strip()]
    if not syls:
        return "", "", "", ""
    full_py = "".join(syls)
    initials = "".join(s[0] for s in syls if s)
    fuzzy_syls = [_fuzzy_syllable(s) for s in syls]
    fuzzy_py = "".join(fuzzy_syls)
    fuzzy_initials = "".join(s[0] for s in fuzzy_syls if s)
    return full_py, initials, fuzzy_py, fuzzy_initials


def fuzzy_pinyin_score(query: str, text: str) -> int:
    """Match *query* against *text* with direct fuzzy match + pinyin full/initials/fuzzy."""
    best = match_score(query, text)
    if best >= 98 or lazy_pinyin is None:
        return best

    q_low = query.strip().lower()
    if not q_low or not _ASCII_QUERY_RE.match(q_low):
        return best
    if not _HAS_CJK_RE.search(text):
        return best

    full_py, initials, fuzzy_py, fuzzy_initials = _pinyin_forms(text)
    if not full_py:
        return best

    q_compact = q_low.replace(" ", "")
    fq = _fuzzy_query(q_compact)

    # 1. Exact/substring match on pinyin initials (e.g. "sb" -> "shubiao" / "鼠标")
    if initials and q_compact in initials:
        sc = 92 if initials.startswith(q_compact) else 86
        if sc > best:
            best = sc

    # 2. Match on full pinyin (e.g. "shubiao" -> "鼠标")
    s_full = match_score(q_compact, full_py)
    if s_full >= MIN_SCORE:
        # Slightly below exact literal English match so exact English wins ties
        s_full = max(MIN_SCORE, int(s_full * 0.94))
        if s_full > best:
            best = s_full

    # 3. Fuzzy pinyin match (e.g. "subiao" -> "鼠标", "lanya" -> "蓝牙")
    if fq:
        if fuzzy_initials and fq in fuzzy_initials:
            sc = 88 if fuzzy_initials.startswith(fq) else 82
            if sc > best:
                best = sc
        s_fpy = match_score(fq, fuzzy_py)
        if s_fpy >= MIN_SCORE:
            s_fpy = max(MIN_SCORE, int(s_fpy * 0.90))
            if s_fpy > best:
                best = s_fpy

    return best
