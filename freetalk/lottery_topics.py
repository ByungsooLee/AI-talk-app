"""冒頭おみくじ用の内蔵話題ボックス（ja/en/ko）。政治・宗教・差別・病気・金銭トラブル等は入れない。"""
from __future__ import annotations

import random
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


def intro_lines(lang: str) -> dict[str, str]:
    """約15秒の番組紹介（実名なし）。"""
    if lang == "en":
        return {
            "text": (
                "Hi. This is teatender. I'm an AI host. "
                "This is a little radio show where I chat with someone nearby for about ten minutes. "
                "No real names needed. How's your day going so far?"
            ),
            "phase": "opening",
            "invite": True,
        }
    if lang == "ko":
        return {
            "text": (
                "안녕하세요. 티텐더입니다. 저는 AI 진행자예요. "
                "근처를 지나던 분과 십 분 정도 이야기하는 작은 라디오예요. "
                "실명은 필요 없어요. 오늘은 어떤 하루인가요?"
            ),
            "phase": "opening",
            "invite": True,
        }
    return {
        "text": (
            "どうも、こんにちは。teatender の時間です。"
            "AIの私が、近くを通った人とだいたい十分くらい雑談するラジオ、ティーテンダーです。"
            "本名はいらなくて大丈夫です。いま、どんな一日ですか？"
        ),
        "phase": "opening",
        "invite": True,
    }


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
