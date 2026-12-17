"""冒頭おみくじ用の内蔵話題ボックス（ja/en/ko）。政治・宗教・差別・病気・金銭トラブル等は入れない。"""
from __future__ import annotations

import random
import re
from typing import Any

# 各言語 ~30。軽く日常・越境・小さな喜び。実名・曲名は出さない。
TOPICS_JA = [
    "朝ごはんにいちばん好きなもの",
    "雨の日にすること",
    "初めて作れた料理",
    "子どものころよく遊んだ外遊び",
    "近所の小さな公園",
    "旅先で印象に残った香り",
    "電車やバスでぼんやり見ること",
    "季節の変わり目に感じること",
    "好きな温かい飲み物",
    "夜に聴きたくなる音楽の雰囲気",
    "休日の朝の過ごし方",
    "外国で食べてみたい日常の味",
    "子どものころのおやつ",
    "遠くに行きたくなる気分のとき",
    "部屋に一輪あるとうれしい花",
    "友人と話すときつい楽な話題",
    "最近ちょっとうまくいったこと",
    "買い物でつい見てしまう棚",
    "朝の光がきれいだなと思う場所",
    "雨上がりのにおい",
    "休日に歩くコース",
    "初めて使えた道具や家電",
    "好きなパンやお米の食べ方",
    "空を見上げたくなる瞬間",
    "子どものころの学校の帰り道",
    "旅行の荷物で必ず入れるもの",
    "季節の果物がうれしい理由",
    "静かなカフェが好きなとき",
    "友達の家で覚えた料理の味",
    "小さく続けている習慣",
]

TOPICS_EN = [
    "Your favorite simple breakfast",
    "What you do on a rainy day",
    "The first dish you learned to cook",
    "Outdoor games from childhood",
    "A small park near where you live",
    "A smell that stuck with you while traveling",
    "What you watch out the window on a bus",
    "How the seasons changing feels to you",
    "A warm drink you like",
    "The kind of music mood you want at night",
    "How you spend a weekend morning",
    "An everyday food you'd try abroad",
    "A childhood snack you remember",
    "When you suddenly want to go far",
    "A flower that makes a room feel nicer",
    "An easy topic with friends",
    "Something small that went well lately",
    "A store shelf you always glance at",
    "A place where morning light looks good",
    "The smell after rain",
    "A walk you like on days off",
    "A tool or appliance you finally learned",
    "How you like bread or rice",
    "A moment you look up at the sky",
    "The walk home from school as a kid",
    "One thing you always pack for a trip",
    "Why seasonal fruit feels special",
    "When a quiet cafe feels right",
    "A taste you learned at a friend's place",
    "A tiny habit you've kept going",
]

TOPICS_KO = [
    "가장 좋아하는 간단한 아침",
    "비 오는 날 하는 일",
    "처음 만들어 본 요리",
    "어릴 때 밖에서 하던 놀이",
    "집 근처의 작은 공원",
    "여행에서 기억에 남은 냄새",
    "버스나 기차에서 멍하니 보는 것",
    "계절이 바뀔 때 느끼는 것",
    "좋아하는 따뜻한 음료",
    "밤에 듣고 싶은 음악 분위기",
    "휴일 아침을 보내는 방법",
    "외국에서 먹어 보고 싶은 일상 음식",
    "어린 시절 간식",
    "갑자기 멀리 가고 싶어질 때",
    "방에 있으면 기분 좋은 꽃",
    "친구와 말하기 편한 화제",
    "최근에 작게 잘된 일",
    "장을 볼 때 눈이 가는 진열",
    "아침 빛이 예쁜 장소",
    "비 갠 뒤의 냄새",
    "쉬는 날 걷는 길",
    "처음 익숙해진 도구나 가전",
    "빵이나 밥을 좋아하는 방식",
    "하늘을 올려다보고 싶어질 때",
    "어린 시절 하굣길",
    "여행 짐에 꼭 넣는 것",
    "제철 과일이 반가운 이유",
    "조용한 카페가 당길 때",
    "친구 집에서 배운 맛",
    "작게 이어 가고 있는 습관",
]

BY_LANG = {"ja": TOPICS_JA, "en": TOPICS_EN, "ko": TOPICS_KO}

# 禁止フレーズ（自己紹介まわり）
FORBIDDEN_NAME_PHRASES = (
    "本名はいりません",
    "本名はいらなくて",
    "本名は不要",
    "No real names needed",
    "no real name needed",
    "실명은 필요 없",
)


def list_topics(lang: str = "ja") -> list[dict[str, Any]]:
    lang = lang if lang in BY_LANG else "ja"
    out = []
    for i, title in enumerate(BY_LANG[lang]):
        out.append({
            "id": f"lottery-{lang}-{i+1:02d}",
            "title": title,
            "summary": title,
            "viewpoints": [],
            "questions": [],
            "tags": ["lottery", "everyday"],
            "neta": [],
            "source": "builtin_lottery",
            "lang": lang,
        })
    return out


def draw(lang: str = "ja", exclude_ids: set[str] | None = None, rng: random.Random | None = None) -> dict[str, Any]:
    """セッション内重複なしで1件。尽きたら exclude を無視して再抽選。"""
    rng = rng or random
    items = list_topics(lang)
    excl = set(exclude_ids or ())
    pool = [t for t in items if t["id"] not in excl] or items
    return dict(rng.choice(pool))


def title_call(lang: str) -> str:
    """番組タイトルコール。読み上げ用（Latin teatender は入れない）。"""
    if lang == "en":
        return "Tea Tender."
    if lang == "ko":
        return "티텐더."
    return "ティーテンダー。"


def intro_greeting(lang: str) -> str:
    """短い司会あいさつ（タイトルコールの次の1拍）。"""
    if lang == "en":
        return "Hi. I'm an AI host for about ten minutes of radio chat. You can stop anytime."
    if lang == "ko":
        return "안녕하세요. AI가 진행하는, 십 분 정도의 라디오예요. 언제든 그만둬도 괜찮아요."
    return "どうも。AIが司会の、十分くらいのラジオです。いつでもやめて大丈夫です。"


def intro_name_invite(lang: str) -> str:
    """名乗り依頼（文言固定）。"""
    if lang == "en":
        return (
            "Please introduce yourself however you like — a nickname or your real name is fine. "
            "I'll call you the way you prefer."
        )
    if lang == "ko":
        return "가명이든 본명이든, 편하게 자신을 소개해 주세요. 저도 편하게 부를게요."
    return "偽名でも本名でも、好きなように自分を名乗ってください。私も好きに呼びます。"


def intro_lines(lang: str) -> dict[str, Any]:
    """ラジオ開口本文：短いあいさつ＋名乗り依頼（タイトルコールは別イベント）。"""
    text = intro_greeting(lang) + intro_name_invite(lang)
    for bad in FORBIDDEN_NAME_PHRASES:
        if bad in text:
            raise ValueError(f"forbidden phrase in intro: {bad}")
    return {
        "text": text,
        "greeting": intro_greeting(lang),
        "name_invite": intro_name_invite(lang),
        "phase": "opening",
        "invite": True,
    }


def ambient_first_question(lang: str) -> str:
    """話題が無いときのフォールバック質問。"""
    if lang == "en":
        return "What sounds can you hear around you right now?"
    if lang == "ko":
        return "지금 거기서는 어떤 소리가 들리나요?"
    return "いま、そこはどんな音がしますか？"


def first_question(lang: str) -> str:
    """互換：話題なし時は ambient。"""
    return ambient_first_question(lang)


def topic_is_real(topic: dict | None) -> bool:
    if not topic:
        return False
    if (topic.get("source") or "") == "warmup":
        return False
    title = (topic.get("title") or "").strip()
    if not title or title in ("雑談", "warmup", "Warmup"):
        return False
    return True


def topic_easy_question(lang: str, title: str) -> str:
    """話題に沿ったやさしい1問（題名を読み上げたあとに続ける）。"""
    t = title or ""
    songish = any(k in t.lower() for k in ("歌", "曲", "音楽", "song", "music", "melod", "노래", "음악"))
    if lang == "en":
        if songish:
            return "Is there a song you often listened to as a student?"
        return "What's one personal moment that comes to mind with this?"
    if lang == "ko":
        if songish:
            return "학생 때 자주 듣던 곡, 있어요?"
        return "이것과 관련해서, 당신에게 가까운 경험은 뭐예요?"
    if songish:
        return "学生のころよく聴いてた曲、ありますか？"
    return "これにまつわる、あなた自身の話はありますか？"


def _name_prefix(lang: str, name: str) -> str:
    """名乗り直後の短い呼び。『X、ですね』は使わない。空／既定名は付けない。"""
    name = (name or "").strip()
    if not name or name == default_guest_name(lang):
        return ""
    if lang == "en":
        return f"{name}. "
    if lang == "ko":
        return f"{name} 님. "
    return f"{name}さん。"


def topic_open_lines(lang: str, title: str, name: str = "") -> str:
    """名乗りの直後：口語で話題を示し、すぐやさしい質問を1つ（答えやすい具体）。"""
    title = (title or "").strip()
    ack = _name_prefix(lang, name)
    if lang == "en":
        return f"{ack}Today's topic is: {title}. {topic_easy_question(lang, title)}"
    if lang == "ko":
        return f"{ack}오늘의 화제는, {title}. {topic_easy_question(lang, title)}"
    return f"{ack}きょうの話は、{title}。{topic_easy_question(lang, title)}"


def topic_open_lines_no_title(lang: str, name: str = "") -> str:
    """翻訳失敗時：話題名を読まずに言い換える。"""
    ack = _name_prefix(lang, name)
    if lang == "en":
        return f"{ack}Today's topic is a song you might have heard as a student. {topic_easy_question(lang, 'song')}"
    if lang == "ko":
        return f"{ack}오늘은 예전에 듣던 노래 이야기예요. {topic_easy_question(lang, '노래')}"
    return f"{ack}きょうは、むかし聴いてた歌の話です。{topic_easy_question(lang, '歌')}"


def name_ack(lang: str, name: str, topic: dict | None = None) -> str:
    """名乗り後の第一発話。実話題があれば話題導入、なければ ambient。既定名は呼ばない。"""
    name = (name or "").strip()
    if name == default_guest_name(lang):
        name = ""
    if topic_is_real(topic):
        title = topic.get("title") or ""
        # en/ko で日本語題が残っている場合は呼び出し側で翻訳済み title を渡す想定
        return topic_open_lines(lang, title, name)
    q = ambient_first_question(lang)
    prefix = _name_prefix(lang, name)
    return f"{prefix}{q}" if prefix else q


def name_nudge(lang: str) -> str:
    """名乗りが取れなかったときの短い再確認（一言で）。"""
    if lang == "en":
        return "In one word — what should I call you?"
    if lang == "ko":
        return "호칭을 한마디로 알려 주세요."
    return "呼び名を一言で教えてください。"


def default_guest_name(lang: str = "ja") -> str:
    """2回名乗れなかったときの中立な呼び方（ゲストの言葉からは作らない）。"""
    if lang == "en":
        return "friend"
    if lang == "ko":
        return "당신"
    return "あなた"


# 完全一致・語幹一致の種（丁寧形は構造ルール側で落とす）
NAME_ACK_STEMS = frozenset({
    # ja
    "はい", "うん", "ええ", "あっそ", "分かっ", "わかっ", "わかり", "分かり",
    "了解", "りょうかい", "りょーかい", "いいよ", "いいです", "そうです", "そう",
    "おねがい", "お願い", "よろしく", "だいじょうぶ", "大丈夫", "なし", "スキップ",
    "オッケー", "おっけー", "オーケー", "はいはい", "えええ",
    # en stems / phrases (lower)
    "ok", "okay", "yes", "yeah", "yep", "yup", "sure", "hi", "hello", "hey",
    "no", "nope", "pass", "skip", "fine", "alright", "gotit", "gottit", "thanks",
    "thankyou", "please", "right", "cool", "great",
    # ko
    "네", "예", "응", "어", "알았", "알겠", "좋아", "괜찮", "없어", "네네",
})

# 短答・選択・好み・否定そのもの（呼び名ではない）。文字ブロックリストではない。
NAME_SHORT_REPLY_RE = re.compile(
    r"^(ある|あるよ|ない|ないよ|同じ|別|好き|嫌い|うん|ええ|はい|そう|そうそう|"
    r"あります|ありますよ|ないです|特にない|思い浮かばない|別にない|"
    r"yes|yeah|yep|yup|no|nope|ok|okay|sure|same|different|maybe|"
    r"nothing|none|right|true|false|"
    r"있어요|없어요|네|응|어|그래|그래요|같아요|달라요|좋아|싫어)$",
    re.I,
)
NAME_NEGATION_RE = re.compile(
    r"(特にない|ないかな|思い浮かばない|ないです|別にない|ないまま|わからない|分かんない|"
    r"nothing(?:\s+really)?|not\s+really|no\s+idea|none(?:\s+come\s+to\s+mind)?|"
    r"still\s+nothing|not\s+particularly|i\s+don'?t\s+know|can'?t\s+think|"
    r"없어요|딱히|별로(?:\s*없)?|모르겠어요|생각\s*안\s*나|없는데요|없어요)",
    re.I,
)
# 場所・時間の核（全体一致用）。人名の部分一致はしない（山本/海斗/朝倉 等）。
NAME_PLACE_TIME_WHOLE = frozenset({
    "駅", "公園", "学校", "会社", "店", "カフェ", "家", "うち", "部屋", "図書館", "病院", "空港", "海", "山",
    "朝", "昼", "夜", "今朝", "今日", "昨日", "明日", "週末", "午前", "午後",
    "station", "park", "school", "office", "cafe", "home", "room", "library",
    "morning", "evening", "night", "tonight", "today", "yesterday", "tomorrow", "weekend",
    "역", "공원", "학교", "회사", "카페", "집", "방", "도서관", "아침", "저녁", "밤", "오늘", "어제", "내일",
})
# 曜日・月（閉じた語類。単語リスト特別扱いではなく形態クラス）
NAME_WEEKDAY_MONTH_RE = re.compile(
    r"^(?:"
    r"(?:mon|tues|wednes|thurs|fri|satur|sun)day|"
    r"january|february|march|april|may|june|july|august|september|october|november|december|"
    r"(?:月|火|水|木|金|土|日)曜日?|"
    r"(?:一月|二月|三月|四月|五月|六月|七月|八月|九月|十月|十一月|十二月)|"
    r"(?:월|화|수|목|금|토|일)요일|"
    r"(?:1|2|3|4|5|6|7|8|9|10|11|12)\s*월"
    r")$",
    re.I,
)
# 時間・時刻の構造（3時 / 10 o'clock / 오전 9시）
NAME_TIME_STRUCT_RE = re.compile(
    r"(?:\d{1,2}\s*(?:時|分|시|분|:)|"
    r"\d{1,2}\s*(?:o'?clock|am|pm)\b|"
    r"(?:午前|午後|아침|저녁|밤)\s*\d|"
    r"\b(?:am|pm)\s*\d)",
    re.I,
)
# 助詞・前置詞終わり／連体の場所・物フレーズ（駅で / 駅の近く / 鉛筆の音 / from park）
NAME_PLACE_TIME_PHRASE_RE = re.compile(
    r"^.+(で|に|へ|から|まで|에서|으로|로|에)$|"
    r"^.+の(近く|上|中|下|前|後|音|声|味|光|色|中で|そば)$|"
    r"^.+의(근처|위|안|소리|맛)$|"
    r"^(at|in|on|from|to|near|the|a|an|my)\s+\w+$|"
    r"^.+\s+(station|park|school|office|cafe|home|room|library|morning|night|desk|pencil|key)$",
    re.I,
)
# 「XのY」連体（駅の近く / 朝の電車 / 机の上）— 呼び名に「の」はほぼ無い
NAME_NO_COMPOUND_RE = re.compile(r"^.{1,8}の.{1,8}$")
# 動詞・コピュラ終わりの短句
NAME_PLACE_TIME_PRED_RE = re.compile(
    r"(行った|行って|来た|来て|した|して|ある|いる|だった|です|ます|"
    r"went|going|was|were|is|are|"
    r"갔어|가요|했어요|입니다)$",
    re.I,
)
# EN: it's + 形容詞／天候／普通名詞（固有名ではない）
NAME_EN_ITS_NOT_NAME = frozenset({
    "cold", "hot", "warm", "cool", "fine", "nice", "good", "bad", "great", "ok", "okay",
    "rainy", "sunny", "cloudy", "windy", "snowy", "foggy", "humid", "dry",
    "late", "early", "ready", "busy", "tired", "hungry", "thirsty", "happy", "sad",
    "me", "you", "him", "her", "them", "us", "this", "that", "here", "there",
    "morning", "evening", "night", "tonight", "today", "tomorrow", "home", "school",
    "work", "time", "true", "false", "right", "wrong", "possible", "impossible",
})
# KO: 名詞+이요 / 名詞+요。이요 を先に試す（집이요 → 집。요 を先にすると 집이 になる）。
NAME_KO_SHORT_YO_RE = re.compile(r"^([가-힣A-Za-z]{1,12})(?:이요|요)$")


def _ko_yo_stem(text: str) -> str | None:
    t = _strip_punct((text or "").strip())
    if not t:
        return None
    # 長い語尾を先に（| だと短い 요 で先に成功してしまう）
    m = re.match(r"^([가-힣A-Za-z]{1,12})이요$", t)
    if m:
        return m.group(1)
    m = re.match(r"^([가-힣A-Za-z]{1,12})요$", t)
    if m:
        return m.group(1)
    return None


def _is_place_time_object_name(bare: str) -> bool:
    """場所・時間・物フレーズを構造で拒否（個別単語の特例ではなく句・語類で判定）。"""
    b = (bare or "").strip()
    if not b:
        return False
    low = b.lower()
    # 全体一致はひらがな名より先（うち/あさ 等の場所語を落とす。はるな は WHOLE に無い）
    if b in NAME_PLACE_TIME_WHOLE or low in NAME_PLACE_TIME_WHOLE:
        return True
    if NAME_WEEKDAY_MONTH_RE.match(b) or NAME_WEEKDAY_MONTH_RE.match(low):
        return True
    if NAME_TIME_STRUCT_RE.search(b):
        return True
    # カタカナ複合が場所核で始まる（カフェラテ 等）
    if re.fullmatch(r"[ァ-ヶー]{3,16}", b):
        for w in NAME_PLACE_TIME_WHOLE:
            if re.fullmatch(r"[ァ-ヶー]+", w) and b.startswith(w) and len(b) > len(w):
                return True
    # 純ひらがなの短い名は句・述語チェック対象外（はるな 等）。カタカナ語（カフェ）は対象。
    if re.fullmatch(r"[ぁ-ん]{2,8}", b):
        return False
    # KO 短答「집이요」「아침이요」: 語幹が場所/時間なら拒否
    stem = _ko_yo_stem(b)
    if stem and (
        stem in NAME_PLACE_TIME_WHOLE
        or stem.lower() in NAME_PLACE_TIME_WHOLE
        or NAME_WEEKDAY_MONTH_RE.match(stem)
        or NAME_TIME_STRUCT_RE.search(stem)
    ):
        return True
    # 「XのY」連体・助詞終わり・前置詞句
    if NAME_NO_COMPOUND_RE.match(b) and len(b) <= 14:
        return True
    if NAME_PLACE_TIME_PHRASE_RE.match(b) and len(b) <= 24:
        return True
    if NAME_PLACE_TIME_PRED_RE.search(b) and len(b) <= 14:
        # 「山です」のような場所+コピュラ。ただし名乗り「Xです」は extract 側で核を取る。
        stem = re.sub(r"(です|ます|だよ|だね|이에요|예요|입니다)$", "", b)
        if (
            stem in NAME_PLACE_TIME_WHOLE
            or stem.lower() in NAME_PLACE_TIME_WHOLE
            or NAME_WEEKDAY_MONTH_RE.match(stem or "")
        ):
            return True
    return False


def _is_en_proper_name_token(token: str) -> bool:
    """It's X / X here 用: 先頭大文字の固有名っぽい語だけ。形容詞・天候・曜日は不可。"""
    t = (token or "").strip().strip(".,!?")
    if not t or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_\-]{0,20}", t):
        return False
    if t.lower() in NAME_EN_ITS_NOT_NAME or t.lower() in NAME_PLACE_TIME_WHOLE:
        return False
    if NAME_WEEKDAY_MONTH_RE.match(t):
        return False
    # 固有名: 先頭大文字（Pat / Sam）。全部小文字の形容詞は拒否。
    if not t[0].isupper():
        return False
    return True


def _is_ko_short_yo_answer(text: str) -> bool:
    """場所・時間語幹の『집이요』『아침이요』だけ短答。『민수요』等の名乗りは残す。"""
    t = _strip_punct((text or "").strip())
    if not t:
        return False
    # 明示名乗り（이에요/예요/입니다/라고）は短答扱いしない
    if re.search(r"(입니다|이에요|예요|이라고|라고|이름은)", t):
        return False
    stem = _ko_yo_stem(t)
    if not stem:
        return False
    # 場所・時間・曜日語幹のみ短答。人名らしい音節は名乗り候補として残す。
    if (
        stem in NAME_PLACE_TIME_WHOLE
        or stem.lower() in NAME_PLACE_TIME_WHOLE
        or NAME_WEEKDAY_MONTH_RE.match(stem)
        or NAME_TIME_STRUCT_RE.search(stem)
    ):
        return True
    return False

# フィラー・あいづちの種（長音ゆれ含む）
NAME_FILLER_RE = re.compile(
    r"^(えー+|あー+|あのー?|えっと+|えーっと+|えーと+|うーん+|まぁ+|まあ+|ん+|うー+|"
    r"えーとその|その[ー]*|"
    r"um+|uh+|erm+|hmm+|well+|so+|like+|"
    r"그+|음+|어+|저+)$",
    re.I,
)
# 丁寧・述語終わり（名前ではない）。よ/ね 等の終助詞付きも落とす
NAME_POLITE_END_RE = re.compile(
    r"(ます|ました|ません|ましたか|ますか|です|でした|ですね|ですよ|でしょうか|"
    r"ございます|ください|下さい|お願いします|お願いし|"
    r"이에요|예요|입니다|습니다|세요|"
    r"\b(is|are|was|were|am|do|does|did|will|would|can|could|please)\b)"
    r"[よねわっ]*\s*$",
    re.I,
)
# 文・断片っぽい語尾／接続（文末だけ。名前の途中の「は」「ある」は見ない）
NAME_FRAGMENT_RE = re.compile(
    r"(てた|てる|してた|してる|だった|だったよ|聞いてた|聴いてた|思って|見てた|わかんない|"
    r"わからない|分からない|あるよ|ないよ|です|ます|ました|でした)$"
)
NAME_FRAGMENT_START_RE = re.compile(r"^(とか|って|でも|それで|じゃあ|じゃあさ|で$|が$|を$)")
NAME_GREETING_RE = re.compile(
    r"^(こんにちは|こんばんは|おはよう|はじめまして|よろしく|"
    r"hello|hi|hey|good\s*(morning|evening|afternoon)|"
    r"안녕|안녕하세요|반갑습니다)[\s。．.!！?？]*$",
    re.I,
)

# LLM 名乗り抽出（無料キーがあるときのみ）。返答は名前1語か NONE。
NAME_LLM_SYSTEM = (
    "You extract a guest nickname for a radio host. "
    "Reply with ONLY the nickname, or the word NONE. "
    "NONE if the text is acknowledgement, filler, polite sentence, greeting, question, "
    "or not a name (examples: 分かりました, OK, sure, got it, 알겠습니다, はいはい). "
    "If they say a name pattern (Xです / Xって呼んで / Call me X / X라고 불러), return just X. "
    "No honorifics, no quotes, no explanation."
)


def _normalize_name_candidate(text: str) -> str:
    return re.sub(r"[\s　]+", "", (text or "").strip()).strip("「」『』\"'")


def _strip_punct(text: str) -> str:
    return re.sub(r"[。．\.！!？?\s　、,]+$", "", (text or "").strip())


def is_not_a_name(text: str, lang: str = "ja") -> bool:
    """構造ルール：承認・丁寧形・挨拶・疑問・文っぽい発話は名前ではない。

    完全一致リストだけではなく、ます/ました/です などで終わる丁寧形や
    「分かりました」のような語幹付きも落とす（2026-12-17 実害）。
    """
    raw = (text or "").strip()
    if not raw:
        return True
    compact = _normalize_name_candidate(raw)
    bare = _strip_punct(compact)
    low = bare.lower()
    low_nospace = re.sub(r"\s+", "", low)

    # ラテン1文字は拒否。ハングル1音節名（준 等）は許可。
    if re.fullmatch(r"[A-Za-z]", bare):
        return True
    if len(bare) <= 1 and not re.fullmatch(r"[가-힣]", bare):
        return True
    if re.search(r"[？?]", raw):
        return True
    if NAME_GREETING_RE.match(bare) or NAME_GREETING_RE.match(raw.strip()):
        return True
    # 短答・選択・好み・否定そのもの（「はるな」等のひらがな名はここに入らない）
    if NAME_SHORT_REPLY_RE.match(bare) or NAME_SHORT_REPLY_RE.match(low):
        return True
    if NAME_NEGATION_RE.search(bare) or NAME_NEGATION_RE.search(raw.strip()):
        return True
    # 場所・時間・物：全体一致または句のみ（部分一致しない）
    if _is_place_time_object_name(bare):
        return True
    # KO 名詞+이요/요 短答
    if _is_ko_short_yo_answer(bare) or _is_ko_short_yo_answer(raw.strip()):
        return True
    # EN it's + adjective/weather
    m_its = re.match(r"^it'?s\s+([A-Za-z][A-Za-z0-9_\-]{0,20})(?:\s+here)?$", low)
    if m_its and m_its.group(1) in NAME_EN_ITS_NOT_NAME:
        return True
    # フィラーは長音を除いても判定
    filler_probe = re.sub(r"[ー−–]", "", bare)
    if (
        NAME_FILLER_RE.match(bare) or NAME_FILLER_RE.match(low)
        or NAME_FILLER_RE.match(filler_probe) or NAME_FILLER_RE.match(filler_probe.lower())
    ):
        return True
    # 丁寧・述語終わり
    if NAME_POLITE_END_RE.search(bare) or NAME_POLITE_END_RE.search(raw.strip()):
        return True
    # 文末の述語・終助詞（名前の途中に「は」「ある」を含んでもここでは落とさない）
    if re.search(r"(あるよ|ないよ|だよ|だね|です|ます|ました|でした)$", bare):
        return True
    # 一文っぽい好み・選択（「トーストが好き」等）— 名乗りパターン以外
    if re.search(r"(が好き|が嫌い|がいい|が良い)$", bare) and not re.search(r"(です|だよ)$", bare):
        return True
    # EN multi-word acknowledgements
    if re.fullmatch(
        r"(got\s*it|thank\s*you|all\s*right|sounds?\s*good|i\s*see|i\s*understand|"
        r"no\s*problem|of\s*course|go\s*ahead)",
        low,
    ):
        return True
    # KO polite / ack
    if re.search(r"(습니다|세요|이에요|예요)$", bare) or bare in ("네", "예", "응", "알겠습니다"):
        return True
    # 語幹・ブロックリスト（前方一致・完全一致）
    for stem in NAME_ACK_STEMS:
        s = stem.lower()
        if low == s or low_nospace == s.replace(" ", "") or low.startswith(s) or low_nospace.startswith(s.replace(" ", "")):
            # 「はい」だけは短い一致に限定（「はいばら」等の名前を壊さない）
            if s in ("はい", "うん", "ええ", "そう", "네", "예", "응", "어") and len(bare) > len(stem) + 1:
                continue
            return True
    # 文・断片：空白区切り（Call me / It's NAME 等の EN パターン以外）／動詞っぽい語尾
    # low は小文字化済みなので it's 判定は [a-z] 側で（[A-Z] は決してマッチしない）
    if re.search(r"[\s　]", raw.strip()) and not re.search(
        r"(call\s+me|my\s+name|i(?:'m|\s+am)\s|it'?s\s+[a-z]|\bhere\b)", low
    ):
        return True
    if NAME_FRAGMENT_RE.search(bare) or NAME_FRAGMENT_START_RE.match(bare):
        return True
    # 文っぽい：助詞が多い／長い
    if len(bare) > 16:
        return True
    if lang == "ja" and len(re.findall(r"[はがをにでもへとや]", bare)) >= 2 and len(bare) >= 6:
        return True
    return False


def is_name_acknowledgement(text: str) -> bool:
    """後方互換エイリアス。構造ルール is_not_a_name に委譲。"""
    return is_not_a_name(text, "ja")


INVITE_NUDGE_LINES = {
    "ja": (
        "ゆっくりで大丈夫です。思い浮かんだことからで。",
        "急がなくて大丈夫です。一言でも大丈夫です。",
        "思いついたところからで大丈夫ですよ。",
        "まだで大丈夫です。浮かんだら教えてください。",
    ),
    "en": (
        "Take your time. Start with whatever comes to mind.",
        "No rush — even one short line is fine.",
        "Whenever you're ready, start with what pops up.",
        "It's okay to pause. Share whatever comes first.",
    ),
    "ko": (
        "천천히 괜찮아요. 떠오르는 것부터 말해 주세요.",
        "서두르지 않아도 돼요. 한 마디만 해도 괜찮아요.",
        "생각난 것부터 말해 주셔도 돼요.",
        "기다려도 괜찮아요. 떠오르면 알려 주세요.",
    ),
}


def invite_nudge(lang: str, used: list[str] | None = None) -> str:
    """促し文。同じ文を繰り返さないよう、未使用の候補から選ぶ。"""
    lines = INVITE_NUDGE_LINES.get(lang) or INVITE_NUDGE_LINES["ja"]
    used_set = set(used or [])
    for line in lines:
        if line not in used_set:
            return line
    # 全部使い切ったら先頭へ（通常は番組内でここまで来ない）
    return lines[0]


def warn_lottery_line(lang: str) -> str:
    if lang == "en":
        return "In a moment, I'll draw one topic from the Want-to-Talk box."
    if lang == "ko":
        return "조금만 있으면, 말하고 싶은 것 상자에서 화제를 하나 뽑아볼게요."
    return "そろそろ、話したいことボックスから話題をひとつ引いてみますね。"


def announce_draw_line(lang: str) -> str:
    if lang == "en":
        return "Okay — I'll draw one topic from the Want-to-Talk box."
    if lang == "ko":
        return "그럼, 말하고 싶은 것 상자에서 하나 뽑아볼게요."
    return "では、話したいことボックスから、ひとつ引いてみますね。"


def read_topic_line(lang: str, title: str) -> str:
    if lang == "en":
        return f"Today's topic is: {title}. What comes to mind first for you?"
    if lang == "ko":
        return f"오늘의 화제는, {title}. 당신에게 먼저 떠오르는 건 뭐예요?"
    return f"きょうの話題は、「{title}」です。あなたにとって、まず何が浮かびますか？"


def _valid_name_token(name: str, lang: str = "ja") -> str | None:
    """抽出した核が呼び名として使えるか。ダメなら None。

    長さ上限と文末形だけで判定する。ひらがな名に「は」「ある」等が
    含まれていても、それだけで落とさない。
    """
    n = (name or "").strip().strip("「」『』\"'")
    if not n or re.fullmatch(r"[A-Za-z]", n):
        return None
    # ハングル1音節は許可。それ以外の1文字は拒否。
    if len(n) < 2 and not (lang == "ko" and re.fullmatch(r"[가-힣]", n)):
        return None
    # 硬上限（一文を名前にしない）
    if lang == "ja" and len(n) > 8:
        return None
    if lang == "ko" and len(n) > 8:
        return None
    if lang == "en" and len(n) > 16:
        return None
    if len(n) > 16:
        return None
    if n in ("は", "が", "を", "に", "で", "と", "も", "의"):
        return None
    # 呼び名そのものが文末述語・丁寧形なら拒否（部分一致のブロックリストは使わない）
    if re.search(r"(です|ます|ました|でした|だよ|だね|あるよ|ないよ)$", n):
        return None
    if NAME_SHORT_REPLY_RE.match(n) or NAME_NEGATION_RE.search(n):
        return None
    if _is_place_time_object_name(n):
        return None
    if lang == "ko" and _is_ko_short_yo_answer(n):
        return None
    if lang == "en" and n.lower() in NAME_EN_ITS_NOT_NAME:
        return None
    if NAME_WEEKDAY_MONTH_RE.match(n):
        return None
    if is_not_a_name(n, lang):
        return None
    if NAME_FRAGMENT_RE.search(n):
        return None
    return n[:16]


def extract_guest_name(text: str, lang: str = "ja") -> str | None:
    """ゲストの名乗りから呼び名を取る。取れなければ None。

    明示パターン（〇〇です／Call me X 等）を先に試し、残りは構造ルールで落とす。
    「みどりです」は核「みどり」を返す。「分かりました」は全体が丁寧形なので None。
    """
    t = (text or "").strip()
    if not t:
        return None
    low = t.lower()
    skip = (
        r"なし|いらない|スキップ|だいじょうぶ|大丈夫|no\s*name|skip|pass|"
        r"없어요|없어|괜찮|괜찮아요|don't|dont"
    )
    if re.search(skip, t, re.I) and len(t) < 24:
        return None
    if len(t) > 48:
        return None

    # 末尾フィラー／後続節（It's Pat, and … / みどりです、ちなみに）は核の後に許容
    _ja_trail = (
        r"(?:[、,]?\s*(?:ちなみに|ところで|あと|よろしく(?:お願いします)?|"
        r".{0,40})?)?[。．.!！…]*$"
    )
    _en_trail = (
        r"(?:\s*[,.]?\s*(?:by the way|anyway|just saying|though|"
        r"(?:and|but|so)\b.{0,60}|nice to meet you[^.]{0,40}"
        r")?)?[.!?…]*$"
    )
    _ko_trail = r"(?:\s*[,.]?\s*(?:그런데|아무튼|참고로|.{0,40})?)?[.!?…]*$"

    # --- 明示パターンを先に（丁寧接尾があっても核を取る） ---
    if lang == "ja" or re.search(r"[ぁ-んァ-ン一-龥]", t):
        m = re.search(
            r"^[\s　]*(?:私は|わたしは|俺は|僕は|ぼくは|名前は|なまえは)?\s*"
            r"([^\s　、。！？!?]{1,16}?)"
            r"(?:って呼んで(?:ください|下さい)?|と呼んで(?:ください|下さい)?|"
            r"って呼ばれて(?:ます|います)?|でお願いします|といいます|と言います|と申します|っていう|"
            r"ですよ|です|だよ|だね|だ)"
            + _ja_trail,
            t,
        )
        if m:
            got = _valid_name_token(m.group(1), "ja")
            if got:
                return got
        m = re.search(
            r"(?:名前は|なまえは)\s*([^\s　、。！？!?]{1,12})",
            t,
        )
        if m:
            got = _valid_name_token(m.group(1), "ja")
            if got:
                return got
        # 「…って呼んで」が文中
        m = re.search(
            r"([^\s　、。！？!?]{1,12})(?:って呼んで|と呼んで|と申します|って呼ばれて)",
            t,
        )
        if m:
            got = _valid_name_token(m.group(1), "ja")
            if got:
                return got

    if lang == "ko" or re.search(r"[\uac00-\ud7af]", t):
        # 이라고 を先に（준이라고 → 준）。라고 を先にすると「준이」+「라고」で誤抽出する。
        for pat in (
            r"(?:저는|난|나는|제\s*이름은)?\s*([가-힣A-Za-z0-9]{1,12})\s*"
            r"이라고\s*(?:해(?:요|주세요)?|불러\s*(?:요|주세요)?)",
            r"(?:저는|난|나는|제\s*이름은)?\s*([가-힣A-Za-z0-9]{1,12})\s*"
            r"라고\s*(?:해(?:요|주세요)?|불러\s*(?:요|주세요)?)",
            r"(?:저는|난|나는|제\s*이름은)?\s*([가-힣A-Za-z0-9]{1,12})\s*"
            r"(?:입니다|이에요|예요|이야|로\s*불러\s*(?:요|주세요)?)",
            r"([가-힣A-Za-z0-9]{1,12})\s*이라고\s*(?:불러\s*(?:요|주세요)?|해\s*주)",
            r"([가-힣A-Za-z0-9]{1,12})\s*라고\s*(?:불러\s*(?:요|주세요)?|해\s*주)",
            r"제\s*이름은\s*([가-힣A-Za-z0-9]{1,12})",
        ):
            m = re.search(pat + _ko_trail, t)
            if not m:
                m = re.search(pat, t)
            if m:
                got = _valid_name_token(m.group(1), "ko")
                if got:
                    return got

    # EN: Call me / my name's / I go by / I'm （it's は固有名チェック付きで後段）
    m = re.search(
        r"(?:i(?:'m| am)|call me|you can call me|i go by|my name(?:'s| is))"
        r"\s+([A-Za-z][A-Za-z0-9_\-]{0,20})"
        + _en_trail,
        low,
    )
    if m:
        raw_m = re.search(
            r"(?:I(?:'m| am)|[Cc]all me|[Yy]ou can call me|[Ii] go by|"
            r"[Mm]y name(?:'s| is))\s+"
            r"([A-Za-z][A-Za-z0-9_\-]{0,20})",
            t,
        )
        got = _valid_name_token((raw_m.group(1) if raw_m else m.group(1)), "en")
        if got:
            return got

    # EN: It's NAME / It's NAME here — 後続節付きも可。固有名のみ（it's cold / Monday 等は拒否）
    m_its = re.search(
        r"[Ii]t'?s\s+([A-Za-z][A-Za-z0-9_\-]{0,20})(?:\s+[Hh]ere)?"
        r"(?:\s*[,.].*|\s+(?:and|but|so)\b.*)?[.!?…]*$",
        t,
    )
    if m_its and _is_en_proper_name_token(m_its.group(1)):
        got = _valid_name_token(m_its.group(1), "en")
        if got:
            return got

    # EN: NAME here（Alex here / Alex here, …）
    m_here = re.search(
        r"^[\s]*(?:[Ii]t'?s\s+)?([A-Z][a-zA-Z0-9_\-]{1,20})\s+[Hh]ere"
        r"(?:\s*[,.].*)?[.!?…]*$",
        t,
    )
    if m_here and _is_en_proper_name_token(m_here.group(1)):
        got = _valid_name_token(m_here.group(1), "en")
        if got:
            return got

    # --- パターンに当たらない全体が「名前ではない」なら終了 ---
    if is_not_a_name(t, lang):
        return None
    if _is_ko_short_yo_answer(t):
        return None
    # 文っぽい発話は裸抽出に回さない（長さ・文末・空白のみ。文字ブロックリストなし）
    compact_probe = _normalize_name_candidate(t)
    if len(compact_probe) > 12:
        return None
    if re.search(r"(です|ます|ました|でした|あるよ|ないよ|だよ|だね)[。．.!！…]*$", t):
        return None
    # low は小文字化済み → it's の後は [a-z]（[A-Z] は死条件になる）
    if re.search(r"[\s　]", t) and not re.search(
        r"(call\s+me|my\s+name|i(?:'m|\s+am)\s|it'?s\s+[a-z]|\bhere\b)", low,
    ):
        return None

    # --- 裸の短い呼び名 ---
    if lang == "ja" or re.search(r"[ぁ-んァ-ン一-龥]", t):
        compact = _normalize_name_candidate(t)
        if 2 <= len(compact) <= 8 and not re.search(r"[？?。]", t):
            got = _valid_name_token(compact, "ja")
            if got and not re.search(r"(ます|ました|です|でした)$", got):
                return got

    if lang == "ko" or re.search(r"[\uac00-\ud7af]", t):
        compact_ko = _strip_punct(t.strip())
        if _is_ko_short_yo_answer(compact_ko):
            return None
        # 민수요 / 하늘이요 — 語幹だけを名にする（場所語幹は上で拒否済み）
        stem = _ko_yo_stem(compact_ko)
        if stem and not re.search(r"[?？.]", t):
            got = _valid_name_token(stem, "ko")
            if got:
                return got
        if 1 <= len(compact_ko) <= 8 and not re.search(r"[?？.]", t):
            got = _valid_name_token(compact_ko, "ko")
            if got:
                return got

    if re.fullmatch(r"[A-Za-z]{2}[A-Za-z0-9_\-]{0,15}", t.strip()):
        got = _valid_name_token(t.strip(), "en")
        if got:
            return got
    return None


def parse_llm_name_reply(raw: str) -> str | None:
    """LLM の名乗り返答を正規化。NONE / 空 / 拒否語 → None。"""
    t = (raw or "").strip().strip("「」『』\"'")
    if not t:
        return None
    low = t.lower()
    if low in ("none", "null", "n/a", "no", "なし", "無し", "해당없음"):
        return None
    # 一文丸ごとの返答は捨てる
    if len(t) > 24 or " " in t and len(t.split()) > 2:
        return None
    return _valid_name_token(t, "ja") or _valid_name_token(t, "en") or _valid_name_token(t, "ko")
