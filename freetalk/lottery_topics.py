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


def topic_open_lines(lang: str, title: str, name: str = "") -> str:
    """名乗りの直後：話題を一文で示し、話題についてのやさしい質問を1つ。"""
    title = (title or "").strip()
    name = (name or "").strip()
    if lang == "en":
        ack = f"{name}. " if name else ""
        return f"{ack}Today's topic is '{title}'. {topic_easy_question(lang, title)}"
    if lang == "ko":
        ack = f"{name} 님, " if name else ""
        return f"{ack}오늘의 화제는 『{title}』예요. {topic_easy_question(lang, title)}"
    ack = f"{name}さん、ですね。" if name else ""
    return f"{ack}今日の話題は『{title}』です。{topic_easy_question(lang, title)}"


def name_ack(lang: str, name: str, topic: dict | None = None) -> str:
    """名乗り後の第一発話。実話題があれば話題導入、なければ ambient。"""
    name = (name or "").strip()
    if topic_is_real(topic):
        return topic_open_lines(lang, topic.get("title") or "", name)
    q = ambient_first_question(lang)
    if not name:
        return q
    if lang == "en":
        return f"{name}. Nice to meet you. {q}"
    if lang == "ko":
        return f"{name} 님, 반갑습니다. {q}"
    return f"{name}さん、ですね。{q}"


def name_nudge(lang: str) -> str:
    """名乗りが取れなかったときの短い再確認。"""
    if lang == "en":
        return "What should I call you?"
    if lang == "ko":
        return "어떻게 부르면 될까요?"
    return "なんて呼べばいいですか？"


# 名乗りとして採用しない短応答（はい／分かった 等）
NAME_ACK_BLOCKLIST = frozenset({
    # ja
    "はい", "うん", "ええ", "あっそ", "分かった", "わかった", "了解", "りょうかい",
    "いいよ", "いいです", "そうです", "そう", "おねがい", "お願い", "よろしく",
    "だいじょうぶ", "大丈夫", "なし", "スキップ",
    # en
    "ok", "okay", "yes", "yeah", "yep", "yup", "sure", "hi", "hello", "hey",
    "no", "nope", "pass", "skip", "fine", "alright", "all right",
    # ko
    "네", "예", "응", "어", "알았어", "알겠어요", "좋아요", "괜찮아요", "없어요",
})


def _normalize_name_candidate(text: str) -> str:
    return re.sub(r"[\s　]+", "", (text or "").strip()).strip("「」『』\"'")


def is_name_acknowledgement(text: str) -> bool:
    """分かった／はい／OK など、名前ではない短応答か。"""
    raw = (text or "").strip()
    if not raw:
        return True
    compact = _normalize_name_candidate(raw).lower()
    if compact in NAME_ACK_BLOCKLIST:
        return True
    # 句読点だけ違う場合
    bare = re.sub(r"[。．\.！!？?\s　]+$", "", compact)
    if bare.lower() in NAME_ACK_BLOCKLIST:
        return True
    return False


def invite_nudge(lang: str) -> str:
    if lang == "en":
        return "Take your time. Start with whatever comes to mind."
    if lang == "ko":
        return "천천히 괜찮아요. 떠오르는 것부터 말해 주세요."
    return "ゆっくりで大丈夫です。思い浮かんだことからで。"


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


def extract_guest_name(text: str, lang: str = "ja") -> str | None:
    """ゲストの名乗りから呼び名を取る。取れなければ None。

    方針: 安価なルール＋ブロックリスト。LLM がある場合は session 側で先に試し、
    ここはフォールバック。分かった／はい／OK 等は名前にしない。長文も拒否。
    """
    t = (text or "").strip()
    if not t:
        return None
    if is_name_acknowledgement(t):
        return None
    low = t.lower()
    skip = (
        r"なし|いらない|スキップ|だいじょうぶ|大丈夫|no\s*name|skip|pass|"
        r"없어요|없어|괜찮|괜찮아요|don't|dont"
    )
    if re.search(skip, t, re.I) and len(t) < 24:
        return None
    # 長文・複文は名乗り以外とみなす
    if len(t) > 24 or t.count("。") + t.count(".") + t.count("!") + t.count("？") + t.count("?") > 0:
        # ただし「〇〇です。」のような短い名乗りは下のパターンで拾う
        if len(t) > 28:
            return None

    if lang == "ja" or re.search(r"[ぁ-んァ-ン一-龥]", t):
        m = re.search(
            r"^[\s　]*(?:私は|わたしは|俺は|僕は|ぼくは)?\s*"
            r"([^\s　、。！？!?]{2,16}?)"
            r"(?:です|だよ|だね|ですよ|といいます|と言います|っていう|って呼んで|と呼んで|でお願いします|で$)",
            t,
        )
        if m:
            name = m.group(1).strip("「」『』\"'")
            if name and len(name) >= 2 and not is_name_acknowledgement(name) and not re.fullmatch(r"[A-Za-z]", name):
                return name[:24]
        # 短い一言はそのまま名前候補（承認語・疑問・1文字は除外）
        compact = _normalize_name_candidate(t)
        # 「Dです」のような誤認識も、接尾を除いた核が短ければ却下
        core = re.sub(
            r"(ですよ|です|だよ|だね|といいます|と言います|っていう|って呼んで|と呼んで|でお願いします|で)$",
            "",
            compact,
        )
        if 2 <= len(core) <= 12 and not re.search(r"[？?。]", t) and not is_name_acknowledgement(core):
            if core not in ("は", "が", "を", "に", "で", "と", "も") and not re.fullmatch(r"[A-Za-z]", core):
                return core[:24]

    if lang == "ko" or re.search(r"[\uac00-\ud7af]", t):
        m = re.search(
            r"(?:저는|난|나는)?\s*([가-힣A-Za-z0-9]{2,12})\s*(?:입니다|이에요|예요|이야|라고\s*해|로\s*불러)",
            t,
        )
        if m:
            name = m.group(1).strip()
            if name and not is_name_acknowledgement(name):
                return name[:24]
        compact_ko = t.strip()
        if 2 <= len(compact_ko) <= 12 and not re.search(r"[?？.]", t) and not is_name_acknowledgement(t):
            return compact_ko[:24]

    # EN / Latin
    m = re.search(
        r"(?:i(?:'m| am)|call me|my name(?:'s| is))\s+([A-Za-z][A-Za-z0-9_\-]{0,20})",
        low,
    )
    if m:
        raw = re.search(
            r"(?:I(?:'m| am)|[Cc]all me|[Mm]y name(?:'s| is))\s+([A-Za-z][A-Za-z0-9_\-]{0,20})",
            t,
        )
        name = (raw.group(1) if raw else m.group(1))[:24]
        if name and not is_name_acknowledgement(name):
            return name
    # ラテン名は2文字以上（単独 "D" などは誤認識として却下）
    if re.fullmatch(r"[A-Za-z]{2}[A-Za-z0-9_\-]{0,19}", t.strip()):
        if not is_name_acknowledgement(t.strip()):
            return t.strip()[:24]
    # パターンに当たらない長い一文は名前ではない（スペースなし日本語など）
    compact_final = _normalize_name_candidate(t)
    if len(compact_final) > 12:
        return None
    core_final = re.sub(
        r"(ですよ|です|だよ|だね|といいます|と言います|っていう)$",
        "",
        compact_final,
    )
    # 1文字・ラテン1文字は誤認識として却下
    if len(core_final) < 2 or re.fullmatch(r"[A-Za-z]", core_final):
        return None
    words = t.split()
    if 1 <= len(words) <= 2 and len(t) <= 16 and not t.endswith("?"):
        if not is_name_acknowledgement(t):
            return core_final[:24]
    return None
