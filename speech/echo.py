"""エコー判定・日本語ヒント分割（play.js と揃えた純 Python 版）。

C3 (conversation-review-v2): 文字列エコーは「ほぼ全文一致」だけ。
短い答えは絶対に文字列で捨てない。選択肢（A それとも B）は保護する。
"""
from __future__ import annotations

import re

_ECHO_STRIP = re.compile(r"[、。！？!?\s「」『』（）()・…\-ー]")
_HINT_TOKEN = re.compile(
    r"[ァ-ヶー]{2,}|[一-龥]{2,}[ぁ-ん]{0,3}|[一-龥][ぁ-ん]{2,3}|[A-Za-z0-9]{2,}|[ぁ-ん]{3,}"
)
_TRAIL_PARTICLE = re.compile(r"(の|は|が|を|に|と|も|で|へ|や|から|まで)$")

ECHO_COMPARE_LIMIT = 4
# C3: ほぼ全文一致だけ（10文字以上・ホストの80%以上）
NEAR_FULL_MIN_LEN = 10
NEAR_FULL_MIN_RATIO = 0.80


def norm_echo(s: str) -> str:
    return _ECHO_STRIP.sub("", (s or "")).lower()


def tokenize_hint(s: str) -> list[str]:
    text = s or ""
    out: list[str] = []
    seen: set[str] = set()
    for m in _HINT_TOKEN.finditer(text):
        w = _TRAIL_PARTICLE.sub("", m.group(0)).lower()
        if len(w) < 2:
            continue
        if w not in seen:
            seen.add(w)
            out.append(w)
    return out


def echo_compare_targets(
    cur_speech: str,
    recent_speech: list[str] | None,
    *,
    limit: int = ECHO_COMPARE_LIMIT,
) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    cur = (cur_speech or "").strip()
    if cur:
        out.append(cur)
        seen.add(cur)
    for t in reversed(recent_speech or []):
        t = (t or "").strip()
        if not t or t in seen:
            continue
        out.append(t)
        seen.add(t)
        if len(out) >= max(1, limit):
            break
    return out


def extract_choice_options(host: str) -> list[str]:
    """「A、それとも B」「A or B」「A 아니면 B」などから選択肢を取る。"""
    raw = (host or "").strip()
    if not raw:
        return []
    opts: list[str] = []
    patterns = (
        r"(.+?)[、,]?\s*それとも\s*(.+?)(?:[？?]|$)",
        r"(.+?)[、,]?\s*か\s*(.+?)(?:[？?]|$)",
        r"(.+?)\s+or\s+(.+?)(?:[?？]|$)",
        r"(.+?)\s+아니면\s+(.+?)(?:[?？]|$)",
    )
    for pat in patterns:
        m = re.search(pat, raw, re.I)
        if not m:
            continue
        for g in m.groups():
            t = re.sub(r"[。．.！!？?\s　]+$", "", (g or "").strip())
            t = re.sub(r"^(いま|今|それとも|or|아니면)\s*", "", t, flags=re.I)
            if 1 <= len(norm_echo(t)) <= 24:
                opts.append(t)
    return opts


def is_protected_choice_answer(heard: str, hosts: list[str]) -> bool:
    g = norm_echo(heard)
    if not g or len(g) > 24:
        return False
    for host in hosts:
        for opt in extract_choice_options(host):
            o = norm_echo(opt)
            if not o:
                continue
            if g == o or g in o or o in g:
                return True
    return False


def is_near_full_containment_echo(
    host: str,
    guest: str,
    *,
    min_len: int = NEAR_FULL_MIN_LEN,
    min_ratio: float = NEAR_FULL_MIN_RATIO,
) -> bool:
    h = norm_echo(host)
    g = norm_echo(guest)
    if not h or not g or len(g) < min_len:
        return False
    if g not in h:
        return False
    return (len(g) / max(1, len(h))) >= min_ratio


def is_echo(
    heard: str,
    cur_speech: str,
    recent_speech: list[str] | None = None,
    *,
    limit: int = ECHO_COMPARE_LIMIT,
) -> bool:
    """ほぼ全文一致のみ。短い答えは捨てない。選択肢は保護。"""
    g = norm_echo(heard)
    if not g or len(g) < NEAR_FULL_MIN_LEN:
        return False
    hosts = echo_compare_targets(cur_speech, recent_speech, limit=limit)
    if is_protected_choice_answer(heard, hosts):
        return False
    for host in hosts:
        if is_near_full_containment_echo(host, heard):
            return True
    return False


def recent_host_texts(turns: list[dict] | None, *, limit: int = ECHO_COMPARE_LIMIT) -> list[str]:
    out: list[str] = []
    for t in reversed(turns or []):
        if t.get("role") != "host":
            continue
        text = (t.get("text") or "").strip()
        if text:
            out.append(text)
        if len(out) >= limit:
            break
    return out
