"""エコー判定・日本語ヒント分割（play.js と揃えた純 Python 版）。

2026-12-17: ホスト発話の部分フレーズ（「違う感じ」「重なるところ」等）が
ゲスト回答として通ると、司会が一人で会話を進めてしまう。
部分一致・語幹ゆれを含むホスト重複はゲストターンにしない。
"""
from __future__ import annotations

import re

_ECHO_STRIP = re.compile(r"[、。！？!?\s「」『』（）()・…\-ー]")
# カタカナ（長音含む）・漢字連続／漢字+送り仮名・ラテン・ひらがな連続
_HINT_TOKEN = re.compile(
    r"[ァ-ヶー]{2,}|[一-龥]{2,}[ぁ-ん]{0,3}|[一-龥][ぁ-ん]{2,3}|[A-Za-z0-9]{2,}|[ぁ-ん]{3,}"
)
_TRAIL_PARTICLE = re.compile(r"(の|は|が|を|に|と|も|で|へ|や|から|まで)$")
_STEM_TRIM = re.compile(
    r"(ましたか|ました|ますか|ます|でしたか|でした|ですか|です|でしょうか|"
    r"った|んだ|たよ|だよ|た$|だ$|って|という|ですかね)$"
)

# 開口は3ビートあるので、いま再生中＋直近数文まで比較
ECHO_COMPARE_LIMIT = 4
# これ以下のゲスト文がホストに含まれる／語幹一致なら部分エコー
PARTIAL_ECHO_MAX_LEN = 18
PARTIAL_ECHO_MIN_LEN = 2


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


def echo_compare_targets(
    cur_speech: str,
    recent_speech: list[str] | None,
    *,
    limit: int = ECHO_COMPARE_LIMIT,
) -> list[str]:
    """いま再生中 + 直近のホスト文（最大 limit 件）。"""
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


# 短い相づちは「ありますか」語幹一致では落とさない（本番の短答として通す）。
# TTS 漏れの「あるよ」は AI_SPEAK_GATE とクライアント isEcho（部分一致）で抑止。
_SHORT_ACK_ALLOW = frozenset({
    "ある", "あるよ", "あります", "ない", "うん", "ええ", "はい", "そう",
    "yes", "yeah", "yep", "ok", "okay", "sure", "no", "nope",
    "네", "응", "어", "있어요", "없어요",
})


def _guest_stems(g: str) -> list[str]:
    """語幹ゆれ用（変わった ← 変わりました）。"""
    out = [g]
    trimmed = _STEM_TRIM.sub("", g)
    if trimmed and trimmed != g:
        out.append(trimmed)
    # 促音・イ音便のゆるい落とし（変わっ → 変わ）
    soft = re.sub(r"[っり]", "", trimmed or g)
    if soft and soft not in out:
        out.append(soft)
    return [x for x in out if len(x) >= PARTIAL_ECHO_MIN_LEN]


def is_near_full_containment_echo(host: str, guest: str, *, min_len: int = 6, min_ratio: float = 0.55) -> bool:
    """ゲストがホストにほぼ全部含まれ、かつホストの大部分を占めるとき。"""
    h = norm_echo(host)
    g = norm_echo(guest)
    if not h or not g or len(g) < min_len:
        return False
    if g not in h:
        return False
    return (len(g) / max(1, len(h))) >= min_ratio


def is_partial_phrase_echo(host: str, guest: str) -> bool:
    """ホスト文の部分フレーズ・語幹がゲストとして返ってきたらエコー。

    例: ホスト「…それとも違う感じですか？」に対する「違う感じ」
        ホスト「…どう変わりましたか？」に対する「変わった」
        ホスト「…ありますか？」に対する「あるよ」
    長い独自発話（PARTIAL_ECHO_MAX_LEN 超）はここでは落とさない。
    """
    h = norm_echo(host)
    g = norm_echo(guest)
    if not h or not g:
        return False
    if len(g) < PARTIAL_ECHO_MIN_LEN:
        return False
    if len(g) > PARTIAL_ECHO_MAX_LEN:
        return False
    # 短い相づちはホストへの部分一致でも、完全一致以外は通す
    if g in _SHORT_ACK_ALLOW or g.lower() in _SHORT_ACK_ALLOW:
        return g in h and len(g) >= 4  # 「あるよ」がホストにそのまま無い限り通す
    if g in h:
        return True
    # 「変わった」←「変わりました」など、短い過去形は直近質問への読み戻し
    m_past = re.fullmatch(r"(.+?)[っん]?た", g)
    if m_past and len(g) <= 8:
        base = m_past.group(1)
        if len(base) >= 2 and (
            base in h or (base + "り") in h or (base + "っ") in h or (base + "りました") in h
        ):
            return True
    for stem in _guest_stems(g):
        # 2文字語幹（好き等）は開口の「好きに呼びます」に誤爆しやすいので 3+ のみ
        if len(stem) >= 3 and stem in h:
            return True
    # ホスト側の質問核（〜ですか／〜ますか の直前）をそのまま読んだ場合
    # 「あり」のような短い核が長文に含まれるだけでは落とさない
    for m in re.finditer(r"([\w一-龥ぁ-んァ-ヶー]{3,12})(ですか|ますか|ましたか|でしょうか)", host or ""):
        core = norm_echo(m.group(1))
        if not core or len(core) < 3:
            continue
        if core in _SHORT_ACK_ALLOW:
            continue
        if g == core or g in core:
            return True
        if core in g and len(g) <= len(core) + 4:
            return True
    return False


def is_echo(
    heard: str,
    cur_speech: str,
    recent_speech: list[str] | None = None,
    *,
    limit: int = ECHO_COMPARE_LIMIT,
) -> bool:
    g = norm_echo(heard)
    if not g or len(g) < PARTIAL_ECHO_MIN_LEN:
        return False
    for host in echo_compare_targets(cur_speech, recent_speech, limit=limit):
        if is_partial_phrase_echo(host, heard):
            return True
        if is_near_full_containment_echo(host, heard):
            return True
    return False


def recent_host_texts(turns: list[dict] | None, *, limit: int = ECHO_COMPARE_LIMIT) -> list[str]:
    """session.turns から直近ホスト文を新しい順で。"""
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
