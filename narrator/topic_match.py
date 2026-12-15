"""キーワード判定の補強：リスナーの一言が、台本全体の話題（区切りの見出し・本文）に触れているかを、ゆるく調べる。

mock や LLM が使えないときの判定用。完全一致の単語ではなく、漢字・カタカナの語を台本の文章と部分一致で照らす。
一般的すぎる語（今日・最近など）は数えない。1文字の漢字（歌・曲など）は、台本の中で3回以上出てくるときだけ話題とみなす。
"""
import re

TOKEN_RE = re.compile(r"[一-龥々]+|[ァ-ヴー]{2,}")
STOP_WORDS = {"今日", "最近", "昨日", "明日", "今回", "毎日", "普通", "感じ", "自分", "今朝", "今夜", "午前", "午後", "天気", "何か", "本当"}
STOP_CHARS = set("今日明昨朝昼夜何人事時話気私僕分的中大小多少毎度回間前後上下来行見聞言思出入生有無同方物所一二三四五六七八九十月")
MIN_COUNT_SINGLE = 3


def topic_match(text, script_text):
    """触れている語を返す（無ければ None）。script_text は台本全体（見出し＋本文）。"""
    for tok in TOKEN_RE.findall(text or ""):
        if tok in STOP_WORDS:
            continue
        if len(tok) >= 2 and tok in script_text and not all(c in STOP_CHARS for c in tok):
            return tok
        for ch in tok:
            if ch not in STOP_CHARS and script_text.count(ch) >= MIN_COUNT_SINGLE and len(tok) <= 4:
                return ch if len(tok) == 1 else tok
    return None
