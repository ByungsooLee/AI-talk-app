#!/usr/bin/env python3
"""teatender ラジオ風AIホストのハーネス（標準ライブラリのみ）。

デフォルトはモック（ネットワークに一切接続しない）。--live のときだけ
xAI API を呼ぶ。API呼び出しはデフォルトで1プロセス1回・短い出力に制限し、
途中で切れた返答の自動継続もこの回数上限に含める。
"""
import argparse
import hashlib
import json
import os
import random
import sys
import urllib.error
import urllib.request
from pathlib import Path

# ---- 設定（必要に応じて変更） ---------------------------------------------
API_URL = "https://api.x.ai/v1/chat/completions"
MODEL = "grok-4.7"
PRICE_INPUT_PER_M = 2.00   # USD / 100万入力トークン（2026-12-10, docs.x.ai/docs/models）
PRICE_OUTPUT_PER_M = 6.00  # USD / 100万出力トークン
TARGET_OPENING_CHARS = 4000  # 約10分（400字/分）。モックとプロンプト上の目標
SEGMENT_CHARS = 600          # 返答後の1セグメントの目安（約1.5分）
LIVE_MAX_TOKENS = 300        # --live 時、1回の呼び出しの max_tokens 上限
LIVE_CHARS_PER_TOKEN = 0.8   # live時に依頼する字数 = max_tokens × この値（収まるように控えめ）
DEFAULT_LIVE_CALLS = 1       # --live 時、1プロセスで許可するAPI呼び出し回数（既定）
LIVE_CALLS_HARD_MAX = 5      # --max-live-calls の絶対上限
DEFAULT_MAX_CONTINUATIONS = 2
HTTP_TIMEOUT_SEC = 60
PAYLOAD_PREVIEW_CHARS = 160
SYSTEM_PROMPT_PATH = Path(__file__).parent / "prompts" / "system_ja.md"

QUIT_PREFIXES = ("終わり", "おわり", "止めて", "とめて", "やめて")
QUIT_WORDS = {"stop", "/quit", "quit", "exit"}
SWITCH_WORDS = {"/switch"}
CONTINUE_MSG = "途中で切れました。直前の文の続きから、重複せずに自然に続けてください。"
NATURAL_ENDINGS = tuple("。！？!?」』…）)．.♪〜～")
QUOTE_MAX_CHARS = 20


NOTE_SINKS = []  # Session がターン中の通知（[LIVE] など）を集めるためのリスト群


def log(*a):
    msg = " ".join(str(x) for x in a)
    for sink in NOTE_SINKS:
        sink.append(msg)
    print(msg, file=sys.stderr)


# ---- コスト集計 --------------------------------------------------------------
def cents(tok_in, tok_out):
    usd = tok_in * PRICE_INPUT_PER_M / 1e6 + tok_out * PRICE_OUTPUT_PER_M / 1e6
    return usd * 100


def estimate_tokens(text):
    return len(text)  # 推定: 日本語1字≈1トークン


class CostTracker:
    def __init__(self):
        self.turns = 0
        self.calls = 0
        self.chars_in = self.chars_out = 0
        self.tok_in = self.tok_out = 0
        self.any_estimate = False

    def add(self, chars_in, chars_out, tok_in, tok_out, estimated, calls=1):
        self.turns += 1
        self.calls += calls
        self.chars_in += chars_in
        self.chars_out += chars_out
        self.tok_in += tok_in
        self.tok_out += tok_out
        self.any_estimate |= estimated
        label = "推定" if estimated else "API usage"
        seg = f", {calls}リクエスト分を合算" if calls > 1 else ""
        log(f"[コスト] ターン{self.turns}: 入力 {chars_in}字/{tok_in}tok, "
            f"出力 {chars_out}字/{tok_out}tok ({label}{seg}) "
            f"→ 約{cents(tok_in, tok_out):.3f}セント")

    def summary(self):
        label = "（トークン数は推定を含む: 日本語1字≈1トークン）" if self.any_estimate else ""
        log("\n[セッション合計] "
            f"{self.turns}ターン/{self.calls}リクエスト, 入力 {self.chars_in}字/{self.tok_in}tok, "
            f"出力 {self.chars_out}字/{self.tok_out}tok, "
            f"推定費用 約{cents(self.tok_in, self.tok_out):.3f}セント {label}")


# ---- メッセージ構築 -----------------------------------------------------------
PATTERNS = ("share", "explore")
PATTERN_NOTE = {
    "share": "パターン：share（コンセプト共有）。一つのコンセプトに対する、人それぞれの反応を集めます。順位はつけません。",
    "explore": "パターン：explore（一緒に探る）。何人かの声をつなぎ、共通点から仮の共通の答えを作ります。",
}


def opening_instruction(topic, chars, weather=None, news=None, film=None, pattern="share"):
    w = f"天気の情報：{weather}" if weather else "天気の情報：未提供（具体的な天気は作らず、季節の一般的な話にするか飛ばす）"
    n = f"ニュースの情報：{news}" if news else "ニュースの情報：未提供（具体的なニュースや出来事は作らない。日常や季節の一般的な話にする）"
    f = (f"ついでに聞く作品：映画「{film}」（大まかなことだけ。あらすじを断定せず、セリフは引用しない）"
         if film else "ついでに聞く作品：トピックに合う有名な映画や作品を一つ（大まかなことだけ）")
    return (f"今日のトピック：「{topic}」\n{w}\n{n}\n{f}\n{PATTERN_NOTE[pattern]}\n"
            "番組のオープニングをお願いします。あいさつ → 天気 → ニュースをひとつ → 今日のトピック、"
            "の流れで、時間を埋めるように自然に脱線しながら話してください。途中で作品について一つだけ、ついでに聞きます。"
            f"答えがなくても聴いていられるように続けてください。目安は約{chars}字。")


def reply_instruction(reply, kind, chars=SEGMENT_CHARS, pattern="share", speaker=None, participants=None):
    who = f"リスナー（{speaker}）" if speaker else "リスナー"
    if kind == "listen":
        return ("（リスナーからの入力はありません。聴いていたい、という選択です。"
                f"質問はせずに、自分から話を約{chars}字で続けてください。）")
    if kind == "switch":
        return (f"{who}：「{reply}」\n（話題を変えてほしいという合図です。"
                f"すぐに別の話題へ移り、約{chars}字で話し、最後に軽い問いを一つだけ。）")
    if kind == "quit":
        return (f"{who}：「{reply}」\n（終了の合図です。進行より優先し、"
                f"{min(200, chars)}字以内で短く締めてください。質問はしません。）")
    if pattern == "explore":
        so_far = "、".join(f"{n}「{t}」" for n, t in (participants or []))
        return (f"{who}：「{reply}」\nここまでの参加者の発言：{so_far}\n"
                f"（発言を短くまとめ、共通点をあなたの見立てとして言い、仮の共通の答えを出して、"
                f"一言の修正を誘ってください。約{chars}字。質問は一つまで。）")
    return (f"{who}：「{reply}」\n（この反応の具体的な言葉を一つ拾って引用し、順位をつけずに映し返してください。"
            f"人によって反応が違ってよいことに触れ、約{chars}字で広げ、最後に一言の反応を一つだけ誘ってください。）")


def parse_speaker(reply):
    """「名前: 返答」「名前：返答」の形なら (名前, 返答)。それ以外は (None, 返答)。"""
    for sep in (":", "："):
        if sep in reply:
            name, rest = reply.split(sep, 1)
            name, rest = name.strip(), rest.strip()
            if name and rest and len(name) <= 12 and not name.startswith("/"):
                return name, rest
    return None, reply


def classify(reply):
    s = parse_speaker(reply)[1].strip()
    if not s:
        return "listen"
    if s.lower() in QUIT_WORDS or s.startswith(QUIT_PREFIXES):
        return "quit"
    if s in SWITCH_WORDS or s.startswith("別の話"):
        return "switch"
    return "reply"


def build_payload(messages, max_tokens):
    # temperature は送らない（Gemini 系は非推奨／無視される）
    return {"model": MODEL, "messages": messages, "max_tokens": max_tokens}


def print_payload(payload):
    preview = dict(payload)
    preview["messages"] = []
    for m in payload["messages"]:
        c = m["content"]
        if len(c) > PAYLOAD_PREVIEW_CHARS:
            c = c[:PAYLOAD_PREVIEW_CHARS] + f"…（省略、全{len(m['content'])}字）"
        preview["messages"].append({"role": m["role"], "content": c})
    log("[リクエスト]", json.dumps(preview, ensure_ascii=False, indent=2))


# ---- モック応答（ローカル生成・決定的） ------------------------------------
# モックは実際の天気・ニュース・作品の中身を一切知らない前提で書いている。
# 作品については「名前は知られている」程度の、どの有名作にも当てはまる一般論だけを使う。
def stable_rng(*parts):
    """Pythonのランダム化されたhash()ではなくmd5で、毎回同じ結果になる乱数。"""
    h = hashlib.md5("|".join(map(str, parts)).encode("utf-8")).hexdigest()
    return random.Random(int(h, 16))


def pick_word(reply):
    """返答から拾う言葉を選ぶ（モック用）。最後の節を、最大QUOTE_MAX_CHARS字で。"""
    for sep in "、。，,！!？?　 ":
        reply = reply.replace(sep, "\n")
    parts = [p for p in reply.split("\n") if p]
    w = parts[-1] if parts else reply
    return w if len(w) <= QUOTE_MAX_CHARS else w[:QUOTE_MAX_CHARS] + "…"


OPEN_WELCOME = [
    "はい、こんにちは。teatenderの時間です。今日もゆるっと始めていきます。",
    "どうも、こんにちは。お茶でも片手に、のんびり聴いてください。",
    "こんにちは。来てくれてありがとうございます。今日もしばらく、しゃべらせてください。",
]
WEATHER_GIVEN = [
    "まずは天気から。いただいた情報だと、「{w}」だそうです。（間）こういう日って、出かける前の服選びで、ちょっと迷いますよね。わたしはだいたい一枚多めに持って、結局使わないタイプです。",
    "天気の話をすると、「{w}」とのことで。（間）昼と夜で気分が変わる日って、なんだか一日が二本立てみたいで、わたしは嫌いじゃないです。",
]
WEATHER_NONE = [
    "天気の話は、今日は手元に情報がないので、ざっくりいきます。（間）季節の変わり目って、朝と夜で体感がずれるんですよね。わたしは毎年、上着のタイミングを外します。",
    "天気は、今日は具体的な情報を持ってないので、一般論だけ。（間）窓の外を見てから服を決める人と、決めてから窓を見る人、いますよね。わたしは後者で、だいたい失敗します。",
]
NEWS_GIVEN = [
    "それから、ひとつ話題を。いただいたニュースでは「{n}」ということで。（間）細かいところは、ちゃんとした情報で確かめてほしいんですけど、わたしは見出しの言葉の選び方が気になりました。",
    "ニュースをひとつ。「{n}」という話をいただいています。（間）こういう話、人によって引っかかるところが違うのが、おもしろいところですよね。",
]
NEWS_NONE = [
    "ニュースは、今日は具体的なものを持ってきていないので、作り話はしません。（間）そのかわり身近な話をすると、最近、季節限定って書かれると、つい手に取っちゃうんですよね。",
    "ニュースは、今日は手元に確かな情報がないので、飛ばします。（間）ニュースって、内容より、誰と一緒に聞いたかの方を覚えていたりしませんか。わたしはそっち派です。",
]
TOPIC_INTRO = {
    "share": [
        "で、今日のトピックは「{t}」です。（間）これを一つ置いてみて、聴いている人それぞれの受け取り方を集めてみたいんです。人によって全然ちがう反応になるはずで、それでいいんです。",
        "今日は「{t}」の話をします。（間）正解を決めるんじゃなくて、聞いた人の数だけ反応がある、というのを楽しむ回です。",
    ],
    "explore": [
        "今日のトピックは「{t}」。（間）今日は、何人かの声をつなげて、最後にみんなの答えをひとつ作ってみようと思います。",
        "今日は「{t}」を真ん中に置いて、いろんな人の一言を集めて、共通点を探していきます。（間）最後に、仮の答えを出してみるつもりです。",
    ],
}
RAMBLE = [
    "「{t}」って、名前だけは知ってる、という人も多いと思うんです。（間）わたしもそういうもの、たくさんあります。",
    "想像ですけど、「{t}」の話を十人にしたら、十通りの思い出し方が出てくる気がします。",
    "ちょっと脱線すると、わたしは古いものの話をすると、なぜか自分が子どもだった頃の部屋を思い出すんです。（間）関係ないですね。戻ります。",
    "こういう有名なものって、実際に触れたことがなくても、なんとなくイメージだけ先に持っていたりしますよね。",
    "観た時期や、一緒にいた人によって、覚えている場面が人それぞれ違ったりするんですよね。そこがおもしろい。",
    "わたしの勝手な意見ですけど、有名すぎるものほど、案外ちゃんと味わう機会がなかったりします。",
    "いま、お茶をひと口飲みました。（間）ラジオって、こういう間があってもいいところが好きです。",
    "思い出話って、細かいところが間違っていても、その人にとっての本当があるんですよね。",
    "昔のものを今の目で見ると、当時は普通だったことが、逆に新鮮に見えたりします。",
    "わたし、こういう話をするときは、だいたい途中で別のことを思い出して、自分で迷子になります。",
    "人に勧められたものより、たまたま出会ったものの方が、なぜか長く覚えていませんか。",
    "「{t}」の話をしていると、なんとなく、外に出かけたくなってきますね。（間）出かけないんですけど。",
    "好きなものの話って、うまく説明できないところに、本音があったりするんですよね。",
    "ラジオで何かを語るときって、聴いている人の頭の中にしか絵がないのが、ぜいたくだなと思います。",
    "わたしは、有名なものを「ちゃんと知らない」と言える人、けっこう好きです。正直でいいなと。",
    "たとえば、同じタイトルを聞いて、音を思い出す人と、色を思い出す人がいる。（間）その違いがおもしろいんです。",
]
FILM_Q = [
    "そういえば、「{f}」って映画、観たことあります？（間）答えなくても、もちろん大丈夫です。",
    "ちなみに、「{f}」、観たことありますか？（間）タイトルだけ知ってる、でも全然いいです。",
    "ついでに聞いちゃいますけど、「{f}」って、観たことあります？",
]
TOPIC_Q = [
    "そういえば、「{t}」って聞いて、思い浮かぶ映画とか、何かあります？（間）なくても大丈夫です。",
]
OPEN_TAIL = [
    "このまま聴いているだけでも、全然かまいません。わたしは勝手に続けますので。",
    "思いついたら一言どうぞ。なければ、わたしがもう少ししゃべります。",
]
SHARE_REACT = [
    "「{w}」。（間）その受け取り方、ありますね。",
    "「{w}」ですか。（間）その一言、ちょっと絵が浮かびました。",
    "おお、「{w}」。（間）そう来るか、と思いました。",
]
SHARE_REFLECT = [
    "同じ「{t}」でも、人によってはまったく違う反応になると思うんです。どれが正しい、という話じゃなくて、並べてみるとおもしろい。",
    "わたしだったら、たぶん別のところを思い出しちゃうんですけど、それも含めて、人の数だけ「{t}」がある感じがします。",
    "こういう反応って、詳しいかどうかより、その人の生活の匂いが出るんですよね。わたしはそこが好きです。",
]
SHARE_INVITE = [
    "ほかの方は、一言でいうと、どんな感じですか？",
    "聴いているみなさんの一言も、あればぜひ。",
    "聴いている方の「{t}」も、一言あればぜひ。",
]
EXPLORE_REACT = [
    "「{w}」、いただきました。（間）",
    "おお、「{w}」。（間）",
    "「{w}」、来ました。（間）",
]
EXPLORE_SINGLE = [
    "わたしの見立てですけど、そこには「{t}」の、ふらっと楽しめる感じがある気がします。",
    "わたしの勝手な見立てでは、その言葉、「{t}」の身軽なところに近い気がします。",
]
EXPLORE_TAKE = [
    "わたしの勝手な見立てですけど、どれも「{t}」の、ふらっと楽しめる感じにつながっている気がします。",
    "わたしの見立てでは、みなさん「{t}」の、身軽なところを見ている気がするんです。",
    "わたしの見立てですけど、どの言葉も、ちょっとした寄り道の楽しさに寄っている感じがします。",
]
EXPLORE_ANSWER = [
    "なので、仮の答えにするなら、「{joined}がある{t}」。（間）足したい言葉があれば、一言どうぞ。",
    "いったん、みんなの答えは「{joined}で味わう{t}」ということにしてみます。（間）ちょっと違う、というところがあれば教えてください。",
]
LISTEN_LEAD = [
    "はい、そのまま聴いていてくださいね。（間）じゃあ、ちょっと寄り道を。",
    "大丈夫です、聴いているだけで。（間）わたしから一つ、小さな話を。",
    "では、こちらで勝手に続けます。（間）",
    "うん、そのままで。（間）ちょっと別の角度の話をしますね。",
]
SWITCH_LEAD = [
    "はい、話を変えましょう。（間）じゃあ、まったく別の話。",
    "了解、切り替えます。（間）ここからは別の話題で。",
    "では、ぱっと話題を変えますね。（間）",
]
LISTEN_DETOUR = [
    "最近わたしが気になっているのは、夕方の空の色の名前です。名前を知ると、同じ景色が少しだけ違って見えるんですよね。",
    "ちょっとした話を。駅の階段って、段数を数えたことのある人と、ない人に分かれるらしいです。いや、これは想像ですけど。",
    "最近、知らない町の地図を眺めるのが好きで。行ってないのに、勝手に散歩した気分になれるんです。",
    "お茶でもコーヒーでも、二杯目のほうが落ち着く気がしませんか。一杯目は、まだ気持ちが追いついていないというか。",
    "ノートの最後のページって、なぜか一番自由に書けるんですよね。あれ、不思議です。",
]
SWITCH_TOPIC = [
    ("朝いちばんに聞く音", "わたしは冷蔵庫の音かもしれません。"),
    ("子どものころ好きだったおやつ", "わたしは、名前を思い出せない四角いやつです。"),
    ("最近ちょっと笑ったこと", "わたしは、自動ドアに二回無視されました。"),
    ("行ってみたい場所", "わたしは、近所の、まだ入ったことのない路地です。"),
]
CLOSINGS = [
    "了解です。（間）今日はここまでにしましょう。「{t}」から始まって、いろんな寄り道ができました。ありがとうございました。",
    "はい、ここで締めますね。（間）最初の「{t}」の話、また続きをしましょう。ありがとうございました。",
    "わかりました。（間）今日の一言をあえて選ぶなら、「{t}」ですね。聴いてくれてありがとうございました。",
]



def mock_opening(topic, target, turn=0, weather=None, news=None, film=None, pattern="share"):
    r = stable_rng(topic, turn, "opening", pattern, weather or "", news or "", film or "")
    fmt = lambda x: x.format(t=topic, w=weather or "", n=news or "", f=film or topic)
    parts = [r.choice(OPEN_WELCOME),
             r.choice(WEATHER_GIVEN if weather else WEATHER_NONE),
             r.choice(NEWS_GIVEN if news else NEWS_NONE),
             r.choice(TOPIC_INTRO[pattern])]
    head = "（間）".join(fmt(x) for x in parts) + "（間）\n"
    q = fmt(r.choice(FILM_Q if film else TOPIC_Q))
    tail = fmt(r.choice(OPEN_TAIL))
    ramble = RAMBLE[:]
    r.shuffle(ramble)
    body, i = head, 0
    while len(body) + len(q) + len(tail) < target:
        body += fmt(ramble[i % len(ramble)]) + "（間）"
        i += 1
    return body + "\n" + q + "\n" + tail + "（モック）"


def mock_segment(reply, kind, topic, turn=0, pattern="share", participants=None, speaker=None):
    r = stable_rng(topic, turn, kind, reply, pattern)
    if kind == "listen":
        return r.choice(LISTEN_LEAD) + r.choice(LISTEN_DETOUR) + "（モック）"
    if kind == "quit":
        return r.choice(CLOSINGS).format(t=topic) + "（モック）"
    if kind == "switch":
        subj, mine = r.choice(SWITCH_TOPIC)
        return (r.choice(SWITCH_LEAD) + f"{subj}って、何でしょうね。"
                f"{mine}（間）あなたの{subj}は、何ですか？（モック）")
    w = pick_word(reply)
    if pattern == "explore":
        ps = participants or [(speaker or "参加者1", reply)]
        summary = "、".join(f"{n}が「{pick_word(t)}」" for n, t in ps)
        joined = "と".join(pick_word(t) for _, t in ps[-3:])
        lead = r.choice(EXPLORE_REACT).format(w=w) + f"ここまで、{summary}。（間）"
        if len(ps) < 2:
            return (lead + r.choice(EXPLORE_SINGLE).format(t=topic)
                    + "（間）もう一人くらい声が集まったら、共通の答えを作ってみます。ほかの方、一言どうぞ。（モック）")
        return (lead + r.choice(EXPLORE_TAKE).format(t=topic) + "（間）"
                + r.choice(EXPLORE_ANSWER).format(joined=joined, t=topic) + "（モック）")
    return (r.choice(SHARE_REACT).format(w=w) + r.choice(SHARE_REFLECT).format(t=topic)
            + "（間）" + r.choice(SHARE_INVITE).format(t=topic) + "（モック）")


# ---- 実API呼び出し（--live のみ） -------------------------------------------
class LiveError(Exception):
    """ネットワーク/HTTP/応答形式のエラー。呼び出し側でモックに切り替える。"""


class CapReached(Exception):
    pass


def needs_continuation(text, finish_reason):
    t = text.strip()
    return finish_reason == "length" or (bool(t) and not t.endswith(NATURAL_ENDINGS))


class LiveClient:
    def __init__(self, max_calls=DEFAULT_LIVE_CALLS, max_continuations=DEFAULT_MAX_CONTINUATIONS,
                 api_key=None):
        self.calls = 0
        self.max_calls = max(1, min(max_calls, LIVE_CALLS_HARD_MAX))
        self.max_continuations = max(0, max_continuations)
        self.key = api_key or os.environ.get("XAI_API_KEY")
        if not self.key:
            sys.exit("エラー: --live には環境変数 XAI_API_KEY が必要です。")

    @property
    def remaining(self):
        return self.max_calls - self.calls

    def _call_once(self, messages, max_tokens):
        if self.remaining <= 0:
            raise CapReached()
        self.calls += 1
        payload = build_payload(messages, min(max_tokens, LIVE_MAX_TOKENS))
        req = urllib.request.Request(
            API_URL, data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json",
                     "Authorization": f"Bearer {self.key}"}, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT_SEC) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", "replace")[:500] if e.fp else ""
            raise LiveError(f"HTTP {e.code}: {body}") from e
        except urllib.error.URLError as e:
            raise LiveError(f"接続エラー: {e.reason}") from e
        except (TimeoutError, OSError) as e:
            raise LiveError(f"タイムアウト/通信エラー: {e}") from e
        except ValueError as e:
            raise LiveError(f"応答のJSONを読めません: {e}") from e
        try:
            choice = data["choices"][0]
            text = choice["message"]["content"] or ""
        except (KeyError, IndexError, TypeError) as e:
            raise LiveError(f"応答の形式が想定外です: {str(data)[:300]}") from e
        usage = data.get("usage") or {}
        return text, choice.get("finish_reason"), usage.get("prompt_tokens"), usage.get("completion_tokens")

    def single(self, messages, max_tokens):
        """継続なしの1回呼び出し（回数上限に数える）。(text, prompt_tokens, completion_tokens)を返す。"""
        text, _fr, pt, ct = self._call_once(messages, max_tokens)
        return text, pt, ct

    def complete(self, messages, max_tokens):
        """1ターン分を取得。途中で切れていれば上限内で継続し、つなぎ合わせて返す。"""
        text, fr, pt, ct = self._call_once(messages, max_tokens)
        stitched, calls = text, 1
        tin, tout = pt, ct
        est_in = estimate_tokens("".join(m["content"] for m in messages))
        if tin is None:
            tin = est_in
        if tout is None:
            tout = estimate_tokens(text)
        estimated = pt is None or ct is None
        conts = 0
        while needs_continuation(stitched, fr):
            if conts >= self.max_continuations:
                log(f"[LIVE] 返答が途中で切れています。継続回数の上限({self.max_continuations})のため、ここで止めます。")
                break
            if self.remaining <= 0:
                log(f"[LIVE] 返答が途中で切れています（finish_reason={fr}）。"
                    f"API呼び出し上限({self.max_calls}回)のため継続はスキップしました。"
                    "継続するには --max-live-calls を増やしてください。")
                break
            cont_msgs = messages + [{"role": "assistant", "content": stitched},
                                    {"role": "user", "content": CONTINUE_MSG}]
            text, fr, pt, ct = self._call_once(cont_msgs, max_tokens)
            calls += 1
            conts += 1
            tin += pt if pt is not None else estimate_tokens("".join(m["content"] for m in cont_msgs))
            tout += ct if ct is not None else estimate_tokens(text)
            estimated |= pt is None or ct is None
            piece = text.strip()
            if not piece:
                log("[LIVE] 継続の応答が空だったため、継続を止めます。")
                break
            if piece in stitched:
                log("[LIVE] 継続の応答が既出の内容の繰り返しだったため、採用せずに止めます。")
                break
            stitched += text
            log(f"[LIVE] 継続 {conts} 回目をつなぎました（finish_reason={fr}）。")
        return stitched, tin, tout, estimated, calls


# ---- セッション（CLIとWebアプリで共通） ------------------------------------
class Session:
    """1回の番組。CLI（main）とWebアプリ（app.py）の両方から使う。"""

    def __init__(self, topic, film=None, weather=None, news=None, pattern="share",
                 live=None, opening_chars=TARGET_OPENING_CHARS, show_payload=False):
        if pattern not in PATTERNS:
            raise ValueError(f"pattern は {PATTERNS} のどれかです")
        self.topic, self.film, self.weather, self.news = topic, film, weather, news
        self.pattern, self.live, self.opening_chars = pattern, live, opening_chars
        self.show_payload = show_payload
        system = SYSTEM_PROMPT_PATH.read_text(encoding="utf-8")
        self.messages = [{"role": "system", "content": system}]
        self.tracker = CostTracker()
        self.turn_no = 0
        self.participants = []  # explore用: (話者, 発言)
        self.ended = False
        self.live_chars = int(LIVE_MAX_TOKENS * LIVE_CHARS_PER_TOKEN)

    @property
    def mode(self):
        return "live" if self.live else "mock"

    def _turn(self, make_instruction, max_tokens, mock_fn, kind):
        notes = []
        NOTE_SINKS.append(notes)
        try:
            lv = self.live
            if lv and lv.remaining <= 0:
                log(f"[LIVE] API呼び出し上限({lv.max_calls}回)に達したため、以降はモックで続けます。")
                self.live = lv = None
            instruction = make_instruction(self.live_chars if lv else None)
            self.messages.append({"role": "user", "content": instruction})
            if self.show_payload:
                print_payload(build_payload(self.messages, min(max_tokens, LIVE_MAX_TOKENS) if lv else max_tokens))
            chars_in = sum(len(m["content"]) for m in self.messages)
            text, source = None, "mock"
            if lv:
                try:
                    text, tin, tout, estimated, calls = lv.complete(self.messages, max_tokens)
                    source = "live"
                except LiveError as e:
                    log(f"[LIVE] エラーのためモックに切り替えます: {e}")
                    self.live = None
            if text is None:
                text = mock_fn(self.turn_no)
                tin = estimate_tokens("".join(m["content"] for m in self.messages))
                tout, estimated, calls = estimate_tokens(text), True, 1
            self.messages.append({"role": "assistant", "content": text})
            self.tracker.add(chars_in, len(text), tin, tout, estimated, calls)
            self.turn_no += 1
        finally:
            NOTE_SINKS.remove(notes)
        t = self.tracker
        return {
            "text": text, "kind": kind, "source": source, "turn": self.turn_no,
            "cost": {"chars_in": chars_in, "chars_out": len(text), "tokens_in": tin, "tokens_out": tout,
                     "estimated": estimated, "requests": calls, "cents": round(cents(tin, tout), 4)},
            "total": {"turns": t.turns, "requests": t.calls, "tokens_in": t.tok_in, "tokens_out": t.tok_out,
                      "estimated": t.any_estimate, "cents": round(cents(t.tok_in, t.tok_out), 4)},
            "notes": notes, "ended": self.ended,
            "live_remaining": self.live.remaining if self.live else None,
        }

    def opening(self):
        return self._turn(
            lambda c: opening_instruction(self.topic, c or TARGET_OPENING_CHARS, self.weather,
                                          self.news, self.film, self.pattern),
            int(TARGET_OPENING_CHARS * 1.3),
            lambda n: mock_opening(self.topic, self.opening_chars, n, self.weather, self.news,
                                   self.film, self.pattern),
            "opening")

    def reply(self, raw):
        if self.ended:
            raise RuntimeError("このセッションは終了しています")
        speaker, reply = parse_speaker(raw)
        kind = classify(raw)
        if kind == "reply":
            self.participants.append((speaker or f"参加者{len(self.participants) + 1}", reply))
        if kind == "quit":
            self.ended = True
        ps = list(self.participants)
        return self._turn(
            lambda c: reply_instruction(reply, kind, c or SEGMENT_CHARS, self.pattern, speaker, ps),
            300 if kind == "quit" else int(SEGMENT_CHARS * 1.3),
            lambda n: mock_segment(reply, kind, self.topic, n, self.pattern, ps, speaker),
            kind)

    def end(self, word="終わり"):
        if self.ended:
            raise RuntimeError("このセッションは終了しています")
        self.ended = True
        return self._turn(lambda c: reply_instruction(word, "quit", c or SEGMENT_CHARS), 300,
                          lambda n: mock_segment(word, "quit", self.topic, n), "quit")


# ---- メインループ（CLI） --------------------------------------------------------
def main(argv=None):
    ap = argparse.ArgumentParser(description="teatender ラジオ風AIホスト ハーネス（デフォルトはモック）")
    ap.add_argument("--topic", help="今日のトピック（省略時は --film を使う）")
    ap.add_argument("--film", help="ついでに「観たことあります？」と聞く映画・作品名")
    ap.add_argument("--weather", help="天気の情報（渡した内容だけを話す。省略時は具体的な天気を作らない）")
    ap.add_argument("--news", help="ニュースの情報（渡した内容だけを話す。省略時はニュースを作らない）")
    ap.add_argument("--pattern", choices=PATTERNS, default="share",
                    help="share=コンセプト共有（既定） / explore=複数人で共通の答えを探る")
    add_live_args(ap)
    ap.add_argument("--opening-chars", type=int, default=TARGET_OPENING_CHARS,
                    help="モックの冒頭の文字数")
    ap.add_argument("--quiet-payload", action="store_true", help="リクエスト表示を省略")
    args = ap.parse_args(argv)
    topic = args.topic or args.film
    if not topic:
        ap.error("--topic か --film のどちらかを指定してください")

    live = make_live_client(args)
    mode = f"LIVE（最大{live.max_calls}回）" if live else "MOCK（ネットワーク接続なし）"
    log(f"=== teatender ラジオハーネス [{mode}] model={MODEL} topic={topic} pattern={args.pattern} ===")
    log(f"[入力] 天気: {args.weather or '（なし→具体的な天気は作らない）'} / "
        f"ニュース: {args.news or '（なし→ニュースは作らない）'} / 作品: {args.film or '（なし）'}")
    sess = Session(topic, args.film, args.weather, args.news, args.pattern, live,
                   args.opening_chars, show_payload=not args.quiet_payload)

    def show(res):
        print("\n[ホスト]\n" + res["text"] + "\n", flush=True)

    try:
        show(sess.opening())
        interactive = sys.stdin.isatty()
        while True:
            if interactive:
                print("あなた（空Enter=聴いている / 名前: 返答 / 別の話 / 終わり）> ", end="", flush=True)
            line = sys.stdin.readline()
            if line == "":  # EOF
                show(sess.end())
                break
            raw = line.rstrip("\n")
            if not interactive:
                print(f"あなた> {raw if raw.strip() else '（入力なし：聴いている）'}", flush=True)
            res = sess.reply(raw)
            show(res)
            if res["ended"]:
                break
    except KeyboardInterrupt:
        log("\n[中断されました]")
    finally:
        sess.tracker.summary()
    return sess.tracker


def add_live_args(ap):
    ap.add_argument("--live", action="store_true",
                    help="xAI APIを実際に呼ぶ（既定で1プロセス1回・max_tokens %d まで）" % LIVE_MAX_TOKENS)
    ap.add_argument("--max-live-calls", type=int, default=DEFAULT_LIVE_CALLS,
                    help=f"--live時のAPI呼び出し回数の上限（継続を含む。既定{DEFAULT_LIVE_CALLS}、最大{LIVE_CALLS_HARD_MAX}）")
    ap.add_argument("--max-continuations", type=int, default=DEFAULT_MAX_CONTINUATIONS,
                    help=f"1ターンで途中切れを継続する最大回数（既定{DEFAULT_MAX_CONTINUATIONS}）")


def make_live_client(args):
    if not args.live:
        return None
    if args.max_live_calls > LIVE_CALLS_HARD_MAX:
        log(f"[注意] --max-live-calls は最大{LIVE_CALLS_HARD_MAX}です。{LIVE_CALLS_HARD_MAX}に切り詰めます。")
    return LiveClient(args.max_live_calls, args.max_continuations)


if __name__ == "__main__":
    main()
