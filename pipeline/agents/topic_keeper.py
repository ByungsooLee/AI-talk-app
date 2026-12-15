"""topic_keeper：トピックと「今日の行き先」を持ち、段階と逸脱（drift）を見張る。"""
import json
import re

import radio
from ..llm import parse_json
from . import load_prompt

SWITCH_TOPICS = ["朝いちばんに聞く音", "子どものころ好きだったおやつ", "最近ちょっと笑ったこと", "行ってみたい場所"]
GENERIC_COMMON = ["暮らしの小さな場面から出てきている", "手の届く距離にあるものを見ている", "ちょっとした楽しみ方に寄っている"]


# ---- 語りモード：割り込みの判定と、台本への戻り ----
TERM_RE = re.compile(r"[一-龥々]{2,}|[ァ-ヴー]{2,}")
STOP_TERMS = {"今日", "昨日", "明日", "最近", "自分", "毎日", "一日", "人間", "時間", "結局", "本当", "大丈夫", "普通", "全然", "感じ", "気持ち"}
QUESTION_RE = re.compile(r"[？?]\s*$|ですか|ますか|でしょうか|なの[？?]?$|かな[？?]?$|教えて|って何|どうして|なんで|なぜ|どういう")
SENSITIVE_RE = re.compile(r"死ね|殺す|殺せ|馬鹿|バカ|アホ|クソ|ブス|デブ|ガイジ|キチガイ|きちがい|チョン|ジャップ")
RETURN_MID = ["さて、さっきの{topic}の話に戻ると、", "では、{topic}の続きです。", "ちょっと脱線しましたが、{topic}に戻りますね。",
              "で、{topic}です。さっきのところから。", "話を戻して、{topic}の続きにいきます。"]
RETURN_NEXT = ["さて、次の話にいきましょう。次は{topic}です。", "ここで切り替えて、次は{topic}の話。", "では、{topic}の話へ。"]
RETURN_GENERIC = ["ということで、続けますね。", "さて、続きに戻ります。", "では、台本の続きにいきます。"]
RETURN_CLOSING = ["では、締めに入りますね。", "さて、そろそろ締めです。"]


def terms_of(text):
    return [t for t in TERM_RE.findall(text) if t not in STOP_TERMS]


def stage_for(turn, replies, max_turns):
    if turn == 0:
        return "open"
    if turn >= max_turns - 1:
        return "land"
    if turn >= max_turns - 3 or replies >= 3:
        return "converge"
    return "collect"


class TopicKeeper:
    def __init__(self, llm, max_turns=6):
        self.llm = llm
        self.system = load_prompt("topic_keeper")
        self.max_turns = max_turns
        self.topic = self.destination = self.through_line = None
        self.keywords = []
        self.pattern = "share"
        self.parked = []   # 語りモード：「あとで拾う話」
        llm.register("topic_keeper", self.mock)

    # ---- 状態の初期化・切り替え ----
    def init(self, topic, pattern, film=None):
        self.topic, self.pattern = topic, pattern
        out = self.llm.complete("topic_keeper", self.system,
                                {"op": "init", "topic": topic, "pattern": pattern, "film": film}, 300)
        j = parse_json(out, {})
        self.destination = j.get("destination") or f"「{topic}」の一言をいくつか集めて、最後に一言で持ち帰ること"
        self.through_line = j.get("through_line") or f"「{topic}」を入口に、人それぞれの一言を集める"
        self.keywords = [topic]
        return self.snapshot()

    def switch(self, seed):
        new = radio.stable_rng("switch", seed).choice([t for t in SWITCH_TOPICS if t != self.topic])
        out = self.llm.complete("topic_keeper", self.system,
                                {"op": "init", "topic": new, "pattern": self.pattern, "film": None}, 300)
        j = parse_json(out, {})
        self.topic = new
        self.destination = j.get("destination") or self.destination
        self.through_line = j.get("through_line") or self.through_line
        self.keywords = [new] + [k for k in self.keywords[1:]]
        return new

    def add_words(self, words):
        for w in words:
            if w and w not in self.keywords:
                self.keywords.append(w)

    def snapshot(self):
        return {"topic": self.topic, "destination": self.destination, "through_line": self.through_line,
                "keywords": list(self.keywords)}

    # ---- 毎ターンの状態 ----
    def state(self, turn, replies, last_host_text, switched=False):
        out = self.llm.complete("topic_keeper", self.system, {
            "op": "state", "turn": turn, "replies": replies, "max_turns": self.max_turns,
            "last_host_text": last_host_text, "switched": switched, **self.snapshot()}, 300)
        j = parse_json(out, {})
        return {"stage": j.get("stage", "collect"), "progress": j.get("progress", 0),
                "drift": bool(j.get("drift")), "drift_reason": j.get("drift_reason", ""),
                "nudge": j.get("nudge", ""), **self.snapshot()}

    def check(self, text):
        """選ばれた発言が、トピック・行き先・参加者の言葉のどれかに触れているか。"""
        out = self.llm.complete("topic_keeper", self.system,
                                {"op": "check", "text": text, **self.snapshot()}, 200)
        return parse_json(out, {"drift": False})

    # ---- 語りモード：割り込み・戻り・預かり ----
    def classify_interrupt(self, text, seg_title, seg_terms, script_terms):
        out = self.llm.complete("topic_keeper", self.system, {
            "op": "interrupt", "text": text, "segment": seg_title, "segment_terms": seg_terms,
            "script_terms": script_terms}, 200)
        return parse_json(out, {"cls": "tangent", "question": False, "drift": True, "reason": ""})

    def return_phrase(self, kind, topic, used, seed):
        """kind: mid / next / opening / closing。直前に使った言い回し（used）は避ける。"""
        out = self.llm.complete("topic_keeper", self.system, {
            "op": "return", "kind": kind, "topic": topic, "used": used, "seed": seed}, 120)
        return (parse_json(out, {}) or {}).get("text", "")

    def park(self, word, text, segment):
        self.parked.append({"word": word, "text": text, "segment": segment})

    def pick_parked(self):
        """締めで1つだけ回収する対象（いちばん古い預かり）。"""
        return self.parked[0] if self.parked else None

    def _mock_interrupt(self, p):
        terms = terms_of(p["text"])
        seg = p["segment_terms"]
        near = [t for t in terms if any(t in s or s in t for s in seg)]
        far = [t for t in terms if t not in near and any(t in s or s in t for s in p["script_terms"])]
        q = bool(QUESTION_RE.search(p["text"].strip()))
        if near or far:
            cls, why = "on_topic", "今のセグメントの言葉「" + "・".join((near or far)[:2]) + "」に触れている"
        else:
            cls, why = "tangent", "今の話・台本のどの言葉にも触れていない"
        return json.dumps({"cls": cls, "question": q, "drift": cls == "tangent", "reason": why, "terms": terms[:5]},
                          ensure_ascii=False)

    def _mock_return(self, p):
        pool = {"mid": RETURN_MID, "next": RETURN_NEXT, "opening": RETURN_GENERIC, "closing": RETURN_CLOSING}[p["kind"]]
        fresh = [t for t in pool if t.format(topic=p["topic"]) not in p["used"]] or pool
        rng = radio.stable_rng("return", p["seed"])
        return json.dumps({"text": rng.choice(fresh).format(topic=p["topic"])}, ensure_ascii=False)

    # ---- モック（ルールベース） ----
    def mock(self, p):
        op = p["op"]
        if op == "interrupt":
            return self._mock_interrupt(p)
        if op == "return":
            return self._mock_return(p)
        t = p.get("topic")
        if op == "init":
            if p["pattern"] == "explore":
                dest = f"何人かの一言から、「{t}」の仮の答えを一つ作ること"
            else:
                dest = f"「{t}」の一言をいくつか集めて、最後に一言で持ち帰ること"
            return json.dumps({"destination": dest, "through_line": f"「{t}」を入口に、人それぞれの一言を集める"},
                              ensure_ascii=False)
        if op == "state":
            turn, replies, mx = p["turn"], p["replies"], p["max_turns"]
            stage = stage_for(turn, replies, mx)
            if p.get("switched") and stage == "converge":
                stage = "collect"  # 話題を変えた直後は、集め直す
            drift, why = False, ""
            last = p.get("last_host_text") or ""
            if last and not p.get("switched") and not any(k and k in last for k in p["keywords"]):
                drift, why = True, "直前のホストの発言に、トピックも参加者の言葉も出てこない"
            nudge = f"「{p['topic']}」に戻る：{p['destination']}" if drift else ""
            return json.dumps({"stage": stage, "progress": round(min(1.0, turn / max(1, mx - 1)), 2),
                               "drift": drift, "drift_reason": why, "nudge": nudge}, ensure_ascii=False)
        if op == "check":
            hit = any(k and k in p["text"] for k in p["keywords"]) or "行き先" in p["text"]
            return json.dumps({"drift": not hit, "reason": "" if hit else "トピック・参加者の言葉・行き先のどれにも触れていない"},
                              ensure_ascii=False)
        return "{}"
