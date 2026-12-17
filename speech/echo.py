"""エコー判定・日本語ヒント分割（play.js と揃えた純 Python 版）。

レビュー指摘:
- isEcho は「いま再生中の1文+直前の1文」だけと比較
- ゲスト文がホストにほぼ全部含まれ、かつ6文字以上、かつホストの大部分であるときだけエコー
- 短い返事やホスト語を借りた答えは通す
- tokenizeHint は「ー」で割らず、カタカナ／漢字連続を語にする
"""
from __future__ import annotations

import re

_ECHO_STRIP = re.compile(r"[、。！？!?\s「」『』（）()・…\-ー]")
# カタカナ（長音含む）・漢字連続／漢字+送り仮名・ラテン・ひらがな連続
_HINT_TOKEN = re.compile(
    r"[ァ-ヶー]{2,}|[一-龥]{2,}[ぁ-ん]{0,3}|[一-龥][ぁ-ん]{2,3}|[A-Za-z0-9]{2,}|[ぁ-ん]{3,}"
)
_TRAIL_PARTICLE = re.compile(r"(の|は|が|を|に|と|も|で|へ|や|から|まで)$")


def norm_echo(s: str) -> str:
    return _ECHO_STRIP.sub("", s or "")


def tokenize_hint(s: str) -> list[str]:
    """カタカナ（長音含む）・漢字・ラテン・ひらがな連続を語として取る。"""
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


def echo_compare_targets(cur_speech: str, recent_speech: list[str] | None) -> list[str]:
    """いま再生中 + 直前の1文だけ。"""
    out: list[str] = []
    cur = (cur_speech or "").strip()
    if cur:
        out.append(cur)
    for t in reversed(recent_speech or []):
        t = (t or "").strip()
        if t and t != cur:
            out.append(t)
            break
    return out


def is_near_full_containment_echo(host: str, guest: str, *, min_len: int = 6, min_ratio: float = 0.55) -> bool:
    """ゲストがホストにほぼ全部含まれ、かつホストの大部分を占めるときだけエコー。"""
    h = norm_echo(host)
    g = norm_echo(guest)
    if not h or not g or len(g) < min_len:
        return False
    if g not in h:
        return False
    return (len(g) / max(1, len(h))) >= min_ratio


def is_echo(heard: str, cur_speech: str, recent_speech: list[str] | None = None) -> bool:
    g = norm_echo(heard)
    if not g or len(g) < 6:
        return False
    for host in echo_compare_targets(cur_speech, recent_speech):
        if is_near_full_containment_echo(host, heard):
            return True
    return False
