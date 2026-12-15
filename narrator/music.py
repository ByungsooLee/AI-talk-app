"""選曲スロット。曲を「おすすめ」として出すだけで、teatender 側では一切再生しない。

方針（Spotify Developer Policy, https://developer.spotify.com/policy を2026-12-14時点で確認した調査結果に基づく）:
  * AIエージェントが Spotify を操作すること、放送・配信すること、Spotify の音声を声や効果音と重ねる／ミックスすることは禁止されている
  * なので「自動再生」は設計しない。ホストが曲を紹介し、UIにリンクカードを出し、リスナーが自分で開く
  * 語りの最中は何も鳴らさない。BGM・効果音はプレースホルダーか自作の音だけ
  * このモジュールに HTTP は無い。リンクは文字列として組み立てるだけ
"""
import urllib.parse
from dataclasses import dataclass, asdict

SPOTIFY_SEARCH = "https://open.spotify.com/search/"
LANG_ORDER = ("ja", "en", "ko")
LANG_JA = {"ja": "日本語", "en": "英語", "ko": "韓国語"}


@dataclass
class Track:
    title: str
    artist: str
    language: str           # ja / en / ko
    reason: str
    link: str = None        # 検索リンク（文字列）。リスナーが自分で開く

    def to_dict(self):
        return asdict(self)


def search_link(title, artist):
    """Spotify の検索ページへのリンクを文字列として作る（通信はしない）。"""
    return SPOTIFY_SEARCH + urllib.parse.quote(f"{title} {artist}", safe="")


# (title, artist, language, moods, reason)  ※理由は主観的な雰囲気の一言だけ。曲の事実（年・記録など）は書かない
CATALOG = [
    ("上を向いて歩こう", "坂本九", "ja", {"calm", "nostalgic", "morning"}, "歩く速さで聴ける、のんびりした曲"),
    ("Lemon", "米津玄師", "ja", {"night", "calm"}, "夜の静かな時間に合う曲"),
    ("夜に駆ける", "YOASOBI", "ja", {"night", "upbeat"}, "夜の帰り道に、足が少し速くなる曲"),
    ("やさしさに包まれたなら", "荒井由実", "ja", {"morning", "sunny", "nostalgic"}, "朝の窓辺に合う、やわらかい曲"),
    ("小さな恋のうた", "MONGOL800", "ja", {"sunny", "upbeat"}, "晴れた日に口ずさみたくなる曲"),
    ("Here Comes the Sun", "The Beatles", "en", {"morning", "sunny"}, "朝のスヌーズ明けにちょうどいい、明るい曲"),
    ("Fly Me to the Moon", "Frank Sinatra", "en", {"night", "calm"}, "夜にお茶を飲みながら聴きたい曲"),
    ("What a Wonderful World", "Louis Armstrong", "en", {"calm", "nostalgic"}, "一日の終わりに合う、穏やかな曲"),
    ("Lovely Day", "Bill Withers", "en", {"sunny", "morning", "upbeat"}, "休みの日の朝に合う、軽い曲"),
    ("Come Away With Me", "Norah Jones", "en", {"night", "calm"}, "静かな夜に合う曲"),
    ("봄날 (Spring Day)", "BTS", "ko", {"calm", "nostalgic"}, "ちょっと会いたい人を思い出す、静かな曲"),
    ("밤편지 (Through the Night)", "IU", "ko", {"night", "calm"}, "夜にひとりで聴く、やさしい曲"),
    ("Palette", "IU", "ko", {"sunny", "morning"}, "気分を切り替えたい朝に合う曲"),
    ("Ditto", "NewJeans", "ko", {"night", "nostalgic"}, "冬の夜の帰り道に合う曲"),
]
MOODS = {"calm", "night", "morning", "sunny", "upbeat", "nostalgic"}


class MusicProvider:
    """おすすめ曲の候補を返す。再生はしない（リスナー側で、自分のアカウントで開く）。"""

    def recommend(self, listener_profile, mood, language_any=True):
        raise NotImplementedError

    def play(self, track):
        """何もしない。再生はリスナーがリンクを開いて自分の端末でやる。"""
        return "listener-side only"


def _pick(profile, mood, language_any, n, with_links):
    profile = profile or {}
    langs = [l for l in profile.get("languages", []) if l in LANG_ORDER]
    pool = [c for c in CATALOG if language_any or not langs or c[2] in langs]
    liked = set(profile.get("likes") or [])
    scored = sorted(pool, key=lambda c: (-(2 * (mood in c[3]) + (c[0] in liked or c[1] in liked)), CATALOG.index(c)))
    # 言語を問わず、気分に合う順で 日本語・英語・韓国語 を交互に出す
    by_lang = {l: [c for c in scored if c[2] == l] for l in LANG_ORDER}
    out, i = [], 0
    while len(out) < n and any(by_lang.values()):
        l = LANG_ORDER[i % len(LANG_ORDER)]
        if by_lang[l]:
            t, a, lg, _m, why = by_lang[l].pop(0)
            out.append(Track(t, a, lg, why, search_link(t, a) if with_links else None))
        i += 1
    return out


class MockMusicProvider(MusicProvider):
    """内蔵の小さなカタログ（実在の有名曲）から選ぶ。ログに「出すだけ」と残す。"""

    def __init__(self, n=3, with_links=True):
        self.n, self.with_links = n, with_links
        self.log = []

    def recommend(self, listener_profile, mood, language_any=True):
        tracks = _pick(listener_profile, mood, language_any, self.n, self.with_links)
        self.log.append(f"recommend(mood={mood}, language_any={language_any}) → " + ", ".join(t.title for t in tracks))
        return tracks

    def play(self, track):
        msg = f"would show link card (listener-side only): {track.title} / {track.artist}"
        self.log.append(msg)
        return msg


class SpotifyLinkProvider(MusicProvider):
    """Spotify の検索ページへのリンクだけを作る。API呼び出し・ログイン・再生制御は一切しない。

    Spotify Developer Policy（https://developer.spotify.com/policy）は、AIエージェントによる Spotify の操作、
    放送・配信、Spotify 音声と声・効果音の重ね合わせを禁じているため、自動再生は設計しない。
    ホストが曲を紹介し、UIがこのリンクをカードで見せ、リスナーが自分で開く。
    曲の選び方は source（既定はモックのカタログ。本番ではLLMが挙げた曲名でもよい）に任せる。
    """

    def __init__(self, source=None):
        self.source = source or MockMusicProvider()

    def recommend(self, listener_profile, mood, language_any=True):
        out = self.source.recommend(listener_profile, mood, language_any)
        for t in out:
            t.link = search_link(t.title, t.artist)
        return out

    def play(self, track):
        return "listener-side only"
