"""Fuzzy matching for Flow Commander results.

Flow Launcher's own matcher only accepts contiguous runs (it falls back to
acronyms), so typing ``copyname`` never finds ``cm_CopyFullNamesToClip``.
This module implements the same "smart" feel but allows the query characters
to be spread out, rewarding matches that start words (camelCase humps and
separators such as ``_``), which is what makes ``copyname`` land on
``cm_CopyFullNamesToClip`` and ``cfnc`` on nothing at all.

Scores are 0-100 so they can be handed to Flow Launcher as ``Result.score``:

* ``0``      — no match (drop the row)
* ``30+``    — usable fuzzy match
* ``60+``    — good match
* ``90+``    — exact / prefix / dense match
"""

from __future__ import annotations

import re

# Characters that separate words in a command name.
_SEPARATORS = " _-.:/\\()[]{}+*&|<>="

# A match below this is treated as noise (a stray character match).
MIN_SCORE = 30


def _word_starts(text: str) -> set[int]:
    """Indexes that start a word: position 0, after a separator, camel hump."""
    starts = {0}
    for i in range(1, len(text)):
        ch = text[i]
        prev = text[i - 1]
        if prev in _SEPARATORS:
            starts.add(i)
        elif ch.isupper() and prev.islower():
            starts.add(i)
        elif ch.isdigit() and not prev.isdigit():
            starts.add(i)
    return starts


def _score_one(token: str, text: str) -> int:
    """Score one query token against one text (0 = no match)."""
    if not token or not text:
        return 0

    haystack = text.lower()
    needle = token.lower()
    starts = _word_starts(text)
    n = len(haystack)

    # 1) Contiguous hit: strongest, scored by position and density.
    pos = haystack.find(needle)
    if pos >= 0:
        length_bonus = 0
        if n - len(needle) < 5:
            length_bonus = 20
        elif n - len(needle) < 10:
            length_bonus = 10
        boundary = 10 if pos in starts else 0
        prefix = 15 if pos == 0 else 0
        tail = 5 if len(needle) == n else 0
        score = 55 + len(needle) * 4 + length_bonus + boundary + prefix + tail
        return min(100, score)

    # 2) Subsequence hit: the characters must appear in order, anywhere.
    idxs: list[int] = []
    cursor = 0
    for ch in needle:
        i = haystack.find(ch, cursor)
        if i < 0:
            return 0
        # Prefer the nearest occurrence that starts a word (within a window):
        # "n" in "copyname" should bind to "Names", not to a stray letter.
        stop = min(n, i + 10)
        for j in range(i, stop):
            if haystack[j] == ch and j in starts:
                i = j
                break
        idxs.append(i)
        cursor = i + 1

    span = idxs[-1] - idxs[0] + 1
    gaps = span - len(needle)
    runs = sum(1 for a, b in zip(idxs, idxs[1:]) if b == a + 1)
    boundary_hits = sum(1 for i in idxs if i in starts)

    density = 100.0 * (len(needle) + 1) / ((1 + idxs[0]) + (span + 1))
    score = (
        density * 0.55
        + boundary_hits * 7
        + runs * 5
        + (12 if idxs[0] in starts else 0)
        - gaps * 2
    )
    if score <= 0:
        return 0
    # Characters picked up in the middle of words are much weaker evidence
    # than ones that start a word: that is what separates a real match
    # ("cfn" → CopyFullNames…) from a coincidence ("cfn" → MainFontZoomIn).
    alignment = boundary_hits / len(needle)
    score *= 0.65 + 0.35 * alignment
    return min(95, int(score))


def match_score(query: str, text: str) -> int:
    """Score a (possibly multi-token) query against a single text."""
    q = (query or "").strip()
    if not q:
        return 0
    tokens = q.split()
    if len(tokens) == 1:
        return _score_one(tokens[0], text)
    scores = [_score_one(t, text) for t in tokens]
    if any(s == 0 for s in scores):
        return 0
    return min(scores)


def best_match(
    query: str, name: str, keyword: str = "", subtitle: str = ""
) -> int:
    """Best score over the searchable fields of one result.

    The command name dominates, the category keyword comes next and the
    description last, so "copy" ranks ``cm_Copy`` above a row that merely
    mentions copying in its hint.
    """
    q = (query or "").strip()
    if not q:
        return 50

    name_score = match_score(q, name)
    # Double Commander commands all start with "cm_": also match the rest.
    short = name[3:] if name.lower().startswith("cm_") else ""
    if short:
        name_score = max(name_score, match_score(q, short))

    keyword_score = int(match_score(q, keyword) * 0.9)
    subtitle_score = int(match_score(q, subtitle) * 0.75)

    return max(name_score, keyword_score, subtitle_score)


def is_match(query: str, name: str, keyword: str = "", subtitle: str = "") -> bool:
    return best_match(query, name, keyword, subtitle) >= MIN_SCORE
