"""返事の後チェック（内容語）：AI の返事が、リスナーの発言・区切りの見出し・問いかけに無い言葉を足していないかを調べる。

形態素解析器は使わない（標準ライブラリのみ）。漢字の連なり・カタカナ語・英数字・よくある副詞（ひらがな）を「内容語」とみなし、
許可する文章（リスナーの発言＋区切りの見出し＋問いかけ）に部分一致で含まれているかを見る。
含まれない言葉があれば「新しい内容を足している」とみなす。使えない返事は、リスナーの言葉だけで作る言い換え（echo_reply）に差し替える。
"""
import re
import unicodedata

KANJI_RE = re.compile(r"[一-龥々]+")
KATA_RE = re.compile(r"[ァ-ヴー]{2,}")
LATIN_RE = re.compile(r"[A-Za-z0-9]+")

# 返事に使ってよい、ふつうのつなぎ語（これだけは、リスナーが言っていなくても許可）
GENERIC_ALLOWED = ("話", "言", "聞", "伝", "受", "取", "声", "今", "方", "教", "気", "答", "番組", "台本", "続")
# ひらがなの副詞など（内容を足しやすい言葉）。リスナーが言っていないのに返事にあれば「足した」とみなす
HIRA_CONTENT = (
    "よく", "いつも", "ずっと", "ときどき", "たまに", "ふと", "もう", "まだ", "すごく", "とても", "ほんとう", "やっぱり", "やはり",
    "たくさん", "いっぱい", "だんだん", "ちょっと", "ほとんど", "はじめて", "もっと", "いちばん", "けっこう", "かなり", "だいぶ",
    "ぜんぜん", "なかなか", "たぶん", "ぜひ", "さっき", "あとで", "まず", "ほら", "むかし", "あのころ", "そのころ", "いまも", "あの頃",
    "ひとり", "いつか", "どんどん", "しっかり", "ゆっくり", "ちゃんと", "ついつい", "なんだか", "どうしても")


def _norm(s):
    return unicodedata.normalize("NFKC", s or "")


def content_words(text):
    """返事・発言から内容語（漢字の連なり、カタカナ語、英数字、ひらがな副詞）を取り出す。"""
    t = _norm(text)
    words = KANJI_RE.findall(t) + KATA_RE.findall(t) + LATIN_RE.findall(t)
    words += [w for w in HIRA_CONTENT if w in t]
    return words


def allowed_text(ctx):
    """許可する文章：リスナーの発言＋区切りの見出し＋問いかけ。"""
    return _norm(" ".join(str(ctx.get(k) or "") for k in ("listener", "segment_label", "ask")))


def novel_words(reply, ctx):
    """返事にあって、許可する文章に無い内容語（新しく足された言葉）のリスト。"""
    allowed = allowed_text(ctx)
    out = []
    for w in content_words(reply):
        if w in allowed or any(w == g or (len(w) == 1 and w in g) for g in GENERIC_ALLOWED):
            continue
        if w in HIRA_CONTENT:
            out.append(w)
            continue
        # 漢字の連なり：許可語のどれかに含まれる（例：「思い出」）か、1文字ずつが全部ふつうのつなぎ語ならOK
        if all(c in "".join(GENERIC_ALLOWED) for c in w):
            continue
        out.append(w)
    seen = []
    for w in out:
        if w not in seen:
            seen.append(w)
    return seen


# ---- 言い換え（echo）：リスナー自身の言葉だけで「〇〇、なんですね。」を作る ----
def echo_reply(listener):
    """リスナーの一言を、足し引きなしで言い直す。作れなければ None（→中立な一言）。"""
    t = _norm(listener).strip()
    t = re.sub(r"[！!。．.]+$", "", t).strip()
    if not t or len(t) > 36 or "？" in t or "?" in t or "http" in t.lower() or "\n" in t:
        return None
    # 最後の文だけを使う
    t = re.split(r"[。！!]", t)[-1].strip()
    if not t:
        return None
    t = re.sub(r"(よね|よー|ねえ|ねぇ|なあ|なぁ)$", "ね", t)
    t = re.sub(r"(です|だ)ね$", "ですね", t)
    m = re.search(r"(.*?)ましたね?$", t)
    if m:
        stem = m.group(1)
        if stem.endswith("し"):
            return stem[:-1] + "した" + "んですね。"
        if stem and (stem[-1] in "えけせてねべめれげ" or re.match(r"[一-龥]", stem[-1])):
            return stem + "た" + "んですね。"
        return t + "、ということですね。"          # 活用が不規則になりやすい動詞は、言い換えずに引用する
    if re.search(r"ていますね?$", t):
        return re.sub(r"ていますね?$", "ている", t) + "んですね。"
    if re.search(r"いですね?$", t) or re.search(r"いです$", t):
        return re.sub(r"いですね?$", "い", t) + "んですね。"
    if re.search(r"(?:でした|だった)ね?$", t):
        return re.sub(r"(?:でした|だった)ね?$", "だった", t) + "んですね。"
    if re.search(r"(?:です|だ)ね?$", t):
        return re.sub(r"(?:です|だ)ね?$", "", t) + "なんですね。"
    m = re.search(r"(.*?)ますね?$", t)
    if m:
        stem = m.group(1)
        if stem.endswith("し"):
            return stem[:-1] + "する" + "んですね。"
        if stem and (stem[-1] in "えけせてねべめれげ" or re.match(r"[一-龥]", stem[-1])):
            return stem + "る" + "んですね。"
        return t + "、ということですね。"
    return None
