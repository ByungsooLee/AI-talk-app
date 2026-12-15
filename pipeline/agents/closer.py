"""closer：いつ、どう着地するか決めて、締めの言葉を書く。"""
import json

import radio
from ..llm import parse_json
from . import load_prompt

ENDINGS = {
    "callback": "最初に「{t}」と置いたところに戻ると、{words}が並びました。出発点より、ちょっと遠くまで来られた気がします。今日はここまで。",
    "light_laugh": "結局、私は一度も正解を出さないまま、一言ずつ集めただけでした。でも、そういう回があってもいいと思います。",
    "new_angle": "{words}。並べてみると、「{t}」は大きな出来事より、小さな場面でできているのかもしれません。想像ですけど。",
    "afterglow": "ここで一度、静かにします。お茶が冷めないうちに。聴いてくれて、ありがとうございました。",
}
TAKEAWAY = "持ち帰りの一言は、「{joined}のある{t}」。"
CALLBACKS = [
    "あ、そうだ。さっき「{w}」って話が出ましたよね。預かったままでした。（間）今日はもう時間なので、宿題にします。次の休憩時間に、続きを聞かせてください。",
    "最後にひとつ。さっき預かった「{w}」の話、忘れてません。（間）今日は拾いきれなかったので、次回の最初に置いておきますね。",
]
QUIT_ACK = ["はい、ここで締めますね。", "了解です。", "わかりました。"]


class Closer:
    def __init__(self, llm):
        self.llm = llm
        self.system = load_prompt("closer") + "\n\n---\n（番組のペルソナ）\n" + radio.SYSTEM_PROMPT_PATH.read_text(encoding="utf-8")
        llm.register("closer", self.mock)

    @staticmethod
    def consider(kind, stage):
        """LLMを呼ぶ価値があるか（呼び出し回数を節約する事前判定）。"""
        return kind == "quit" or stage in ("converge", "land")

    def decide(self, payload):
        out = self.llm.complete("closer", self.system, payload, 400)
        j = parse_json(out, {}) or {}
        return {"land": bool(j.get("land")), "reason": j.get("reason", ""), "ending_type": j.get("ending_type"),
                "text": (j.get("text") or "").strip()}

    def callback(self, parked, seed):
        """語りモード：預かっていた脱線を、締めで1つだけ回収する一言。"""
        out = self.llm.complete("closer", self.system, {"op": "callback", "parked": parked, "seed": seed}, 200)
        return (parse_json(out, {}) or {}).get("text", "")

    def mock(self, p):
        if p.get("op") == "callback":
            rng = radio.stable_rng("callback", p["seed"])
            w = p["parked"]["word"]
            text = rng.choice(CALLBACKS).format(w=w)
            return json.dumps({"text": text}, ensure_ascii=False)
        kind, stage = p["kind"], p["stage"]
        if not (kind == "quit" or stage == "land"):
            return json.dumps({"land": False, "reason": f"段階は{stage}。まだ行き先の手前なので続ける"}, ensure_ascii=False)
        rng = radio.stable_rng("closer", p["seed"])
        words = "と".join(f"「{w}」" for w in p["words"][-3:])
        has_words = bool(p["words"])
        etype = rng.choice(["callback", "new_angle"] if has_words else ["light_laugh", "afterglow"])
        body = ENDINGS[etype].format(t=p["topic"], words=words)
        lead = rng.choice(QUIT_ACK) + "（間）" if kind == "quit" else ""
        joined = "と".join(p["words"][-3:]) if has_words else ""
        take = ("（間）" + TAKEAWAY.format(joined=joined, t=p["topic"])) if has_words and kind != "quit" else ""
        why = "リスナーの終了の合図が最優先" if kind == "quit" else "最後の段階に到達したので着地する"
        return json.dumps({"land": True, "reason": why, "ending_type": etype,
                           "text": lead + body + take + "（モック）"}, ensure_ascii=False)
