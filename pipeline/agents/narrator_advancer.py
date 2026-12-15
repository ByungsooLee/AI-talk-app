"""narrator_advancer：語りモードで割り込まれたときの、ホストの短い反応を複数案つくる（advancerの語りモード版）。

出力は judge.pick_reaction が禁止パターンで検査して1つ選ぶ。モックには、わざと悪い例（control）を1つ混ぜて、judge の却下を見えるようにしてある。
"""
import json

import radio
from ..llm import parse_json
from . import load_prompt

# 質問に短く答えるための、安全な一般論だけの小さな辞書（モック用。断定しすぎない）
KB = [
    ("賞味期限", "賞味期限は、おいしく食べられる目安の日付です。過ぎたらすぐ危ない、という意味ではないんですが、開けたものは早めに、が基本ですね。見た目や匂いに違和感があれば、やめておきましょう。"),
    ("消費期限", "消費期限は、安全に食べられる期限の目安なので、賞味期限より慎重に見たほうがいいです。"),
    ("スヌーズ", "スヌーズは、止めたあと数分おいて、もう一度鳴らしてくれる機能です。"),
    ("二度寝", "二度寝は気持ちいいですけど、中途半端に寝直すと、かえってだるくなることもあるみたいです。"),
    ("階段", "階段で足を踏み外したときは、痛みがあるなら無理に歩かず、休んで様子を見てください。"),
]
GENERIC_ANSWER = "ちゃんとした答えは私も持っていないので、言い切るのはやめておきますね。気になったら、あとで調べてみてください。"

POOLS = {
    "question": [
        ("echo_answer", "「{w}」の件ですね。{answer}"),
        ("short_answer", "{answer}（間）私に言えるのは、そのくらいです。"),
        ("noticed", "あ、そこ聞いてくれましたか。{answer}（間）詳しいことは、あとで調べてみてください。"),
    ],
    "tangent": [
        ("park_quiet", "「{w}」ですか。（間）その話、ちょっと聞きたくなりますけど、今は{topic}の途中なので、あとで拾わせてください。"),
        ("park_detour", "{w}。（間）その脱線、嫌いじゃないです。ここは一旦預かって、あとでゆっくり。"),
        ("park_list", "「{w}」。（間）私もちょっと気になってきました。これは「あとで拾う話」に入れておきます。"),
        ("park_ask", "「{w}」って、どんな場面でしたか？（間）長くなりそうなので、続きはあとで拾います。"),
    ],
    "on_topic": [
        ("fold_in", "「{w}」。（間）そこ、まさに今の話とつながってます。そのまま乗せて続けますね。"),
        ("same_spot", "{w}、ですか。（間）同じところを見てくれてて、ちょっとうれしいです。"),
        ("nod_small", "「{w}」。（間）うん、その感じです。"),
    ],
    "pickup_reply": [
        ("pickup_got", "「{w}」。（間）教えてくれて、ありがとうございます。"),
        ("pickup_aruaru", "{w}、なんですね。（間）聞かせてもらえて、うれしいです。"),
        ("pickup_thanks", "「{w}」、受け取りました。（間）なるほど、そうなんですね。"),
    ],
    "end": [
        ("end_ack", "了解です。（間）では、ここで締めにいきますね。"),
        ("end_ack2", "わかりました。（間）残りは駆け足で、締めに入ります。"),
    ],
    "declined": [
        ("decline", "その言い方は、この番組では拾わないでおきますね。（間）別の話なら、いつでもどうぞ。"),
    ],
}
CONTROL_BAD = ("control_bad", "いい質問ですね！承知しました。じゃあ{topic}はどうですか？")


class NarratorAdvancer:
    def __init__(self, llm, include_control=True):
        self.llm = llm
        self.include_control = include_control
        self.system = load_prompt("narrator_advancer")
        llm.register("narrator_advancer", self.mock)

    def candidates(self, payload):
        out = self.llm.complete("narrator_advancer", self.system, payload, 400)
        j = parse_json(out, {}) or {}
        return [c for c in j.get("candidates", []) if c.get("text")]

    def mock(self, p):
        cls, w, topic = p["class"], p["word"], p["topic"]
        answer = next((a for k, a in KB if k in p.get("text", "")), GENERIC_ANSWER)
        rng = radio.stable_rng("narr_react", p["seed"], cls)
        pool = list(POOLS[cls])
        rng.shuffle(pool)
        cands = [{"plan": plan, "text": tpl.format(w=w, topic=topic, answer=answer)} for plan, tpl in pool[:3]]
        if self.include_control and cls in ("tangent", "question", "on_topic"):
            cands.append({"plan": CONTROL_BAD[0], "text": CONTROL_BAD[1].format(topic=topic)})
        return json.dumps({"candidates": cands}, ensure_ascii=False)
