"""エコー判定・日本語ヒント分割（play.js と揃えた純 Python 版）。

C3: ほぼ全文一致 + サーバー安全網（連続部分文字列 ≥8 / 英語は3語以上）。
短い答えは絶対に文字列で捨てない。選択肢は狭い形だけ保護する。
"""
from __future__ import annotations

import re

_ECHO_STRIP = re.compile(r"[、。．.!！？?\s　「」『』（）()・…\-ー〜~,:;']+")
_HINT_TOKEN = re.compile(
    r"[ァ-ヶー]{2,}|[一-龥]{2,}[ぁ-ん]{0,3}|[一-龥][ぁ-ん]{2,3}|[A-Za-z0-9]{2,}|[ぁ-ん]{3,}"
)
_TRAIL_PARTICLE = re.compile(r"(の|は|が|を|に|と|も|で|へ|や|から|まで)$")

ECHO_COMPARE_LIMIT = 4
ECHO_HOST_WINDOW = 3  # 直近ホスト発話の比較窓
NEAR_FULL_MIN_LEN = 10
NEAR_FULL_MIN_RATIO = 0.80
SUBSTR_ECHO_MIN_LEN = 8  # 文中部分一致（短答・6字級フレーズは落とさない）
SUBSTR_ECHO_PREFIX_MIN_LEN = 6  # ホスト先頭からの TTS 漏れ
SUBSTR_ECHO_MIN_WORDS_EN = 3
CHOICE_OPT_MAX_LEN = 12


def _kata_to_hira(s: str) -> str:
    out = []
    for ch in s or "":
        o = ord(ch)
        if 0x30A1 <= o <= 0x30F6:
            out.append(chr(o - 0x60))
        else:
            out.append(ch)
    return "".join(out)

SHORT_KEEP = frozenset({
    "ある", "あるよ", "あります", "ない", "ないよ", "うん", "ええ", "はい", "そう",
    "同じ", "別", "yes", "yeah", "yep", "ok", "okay", "sure", "same", "different",
    "no", "nope", "네", "응", "있어요", "없어요", "비슷해요", "다른",
})


def norm_echo(s: str) -> str:
    """句読点除去・カタカナ→ひらがな・小文字化。"""
    t = _ECHO_STRIP.sub("", (s or ""))
    t = _kata_to_hira(t)
    return t.lower()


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
    """選択肢抽出。日本語は「A、それとも B」「AかBか」のみ。各選択肢は12文字以内。

    文中の単独「か」（後半から 等）には当てない。
    """
    raw = (host or "").strip()
    if not raw:
        return []
    opts: list[str] = []
    patterns = (
        # JA: A、それとも B / A それとも B
        r"(.+?)[、,]?\s*それとも\s*(.+?)(?:[？?]|$)",
        # JA: AかBか（直後が読点・文末・疑問、または対になる「か」）
        r"([^か？?\n]{1,12}?)か[、,]?\s*([^か？?\n]{1,12}?)か(?:[？?、,]|$)",
        # EN / KO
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
            n = norm_echo(t)
            if 1 <= len(n) <= CHOICE_OPT_MAX_LEN:
                opts.append(t)
    return opts


def is_protected_choice_answer(heard: str, hosts: list[str]) -> bool:
    """保護は完全一致、または「選択肢＋かな/です/だよ」だけ。部分一致はしない。"""
    raw = (heard or "").strip()
    if not raw:
        return False
    g = norm_echo(raw)
    if not g or len(g) > 24:
        return False
    # 末尾の軽い接尾を外した核
    cores = {g}
    for suf in ("かな", "です", "だよ", "だね", "ね", "よ", "か"):
        if g.endswith(suf) and len(g) > len(suf):
            cores.add(g[: -len(suf)])
    for host in hosts:
        for opt in extract_choice_options(host):
            o = norm_echo(opt)
            if not o:
                continue
            if o in cores or g == o:
                return True
    return False


def is_short_keep_answer(heard: str) -> bool:
    compact = re.sub(r"[\s。．！？!?、,「」\"']+", "", (heard or "").strip()).lower()
    return compact in SHORT_KEEP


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


def is_contiguous_substr_echo(host: str, guest: str) -> bool:
    """ホスト文と正規化後の連続部分が ≥8 文字（英語は単語3つ以上）重なる。"""
    raw_g = (guest or "").strip()
    if not raw_g or is_short_keep_answer(raw_g):
        return False
    h = norm_echo(host)
    g = norm_echo(guest)
    if not h or not g:
        return False
    if len(g) >= SUBSTR_ECHO_MIN_LEN and g in h:
        return True
    g_words = re.findall(r"[a-z0-9']+", (guest or "").lower())
    h_words = re.findall(r"[a-z0-9']+", (host or "").lower())
    if len(g_words) >= SUBSTR_ECHO_MIN_WORDS_EN and len(h_words) >= SUBSTR_ECHO_MIN_WORDS_EN:
        gw = " ".join(g_words)
        hw = " ".join(h_words)
        if gw in hw:
            return True
    return False


def is_echo(
    heard: str,
    cur_speech: str,
    recent_speech: list[str] | None = None,
    *,
    limit: int = ECHO_COMPARE_LIMIT,
) -> bool:
    """ほぼ全文一致 + 連続部分一致の安全網。短い答え・狭い選択肢だけ捨てない。

    直近ホスト（既定3本）に対し、句読点・カナ・大文字を正規化して断片漏れを検出。
    """
    if is_short_keep_answer(heard):
        return False
    g = norm_echo(heard)
    if not g:
        return False
    # 直近ホスト窓（cur + recent）を最大 ECHO_HOST_WINDOW 本に絞る
    hosts = echo_compare_targets(cur_speech, recent_speech, limit=max(limit, ECHO_HOST_WINDOW))
    hosts = hosts[:ECHO_HOST_WINDOW]
    if is_protected_choice_answer(heard, hosts):
        return False
    for host in hosts:
        if len(g) >= NEAR_FULL_MIN_LEN and is_near_full_containment_echo(host, heard):
            return True
        if is_contiguous_substr_echo(host, heard):
            return True
        h = norm_echo(host)
        if not h or not g:
            continue
        # 先頭からの断片漏れ（句読点・カナ正規化後）
        if len(g) >= SUBSTR_ECHO_PREFIX_MIN_LEN and h.startswith(g):
            return True
        # 文中の長め断片
        if len(g) >= SUBSTR_ECHO_MIN_LEN and g in h:
            return True
    return False


def recent_host_texts(turns: list[dict] | None, *, limit: int = ECHO_HOST_WINDOW) -> list[str]:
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
