"""advancer：次に話す区間を、構造プランごとに複数の候補として書く。"""
import radio
from .. import phrases
from . import load_prompt

SYSTEM_PERSONA = radio.SYSTEM_PROMPT_PATH


class Advancer:
    def __init__(self, llm):
        self.llm = llm
        self.system = load_prompt("advancer") + "\n\n---\n（番組のペルソナ）\n" + SYSTEM_PERSONA.read_text(encoding="utf-8")
        llm.register("advancer", self.mock)

    def generate(self, common, plans, include_control=False):
        """plans の数だけ候補を作る。include_control=True（モックのみ）なら、型どおりの悪い見本を1つ混ぜる。"""
        cands = []
        for i, plan in enumerate(plans):
            payload = {**common, "plan": plan, "cand_index": i}
            text = self.llm.complete("advancer", self.system, payload, 800).strip()
            cands.append({"id": "ABCDEFG"[len(cands)], "plan_id": plan["id"], "moves": plan["moves"], "text": text})
        if include_control and common["kind"] not in ("opening",):
            payload = {**common, "plan": {"id": "control_ai_style", "moves": ["control"]}, "cand_index": 99}
            text = self.llm.complete("advancer", self.system, payload, 400).strip()
            cands.append({"id": "ABCDEFG"[len(cands)], "plan_id": "control_ai_style", "moves": ["control"], "text": text})
        return cands

    # ---- モック：プランの moves を言い回しの引き出しから実体化する ----
    def mock(self, p):
        plan = p["plan"]
        s = p["slots"]
        rng = radio.stable_rng("advancer", p["seed"], plan["id"], p["cand_index"])
        if plan["id"] == "control_ai_style":
            return phrases.CONTROL_TEXT.format(w=s.get("w") or s["t"], t=s["t"])
        moves = list(plan["moves"])
        codes = set(p.get("judge_feedback_codes") or [])
        if "no_destination" in codes and "destination_nudge" not in moves and p["kind"] != "opening":
            moves.append("destination_nudge")          # judgeの指摘：行き先への言及を足す
        if "question_heavy" in codes:
            moves = [m for m in moves if m != "gentle_question"]  # judgeの指摘：問いを減らす
        if p.get("drift_nudge") and "link_topic" not in moves and p["kind"] != "opening":
            moves.insert(1, "link_topic")               # topic_keeperの指摘：トピックに戻す
        expanded, used_blocks = [], set()
        block_pool = ["everyday_detail", "self_tangent", "link_topic", "reflect", "signpost_next"]
        rng.shuffle(block_pool)
        for m in moves:
            if m == "block":
                pick = next((b for b in block_pool if b not in used_blocks), block_pool[0])
                used_blocks.add(pick)
                m = pick
            expanded.append(m)
        lines = [self._line(m, rng, p, s) for m in expanded]
        lines = [x for x in lines if x]
        out = ""
        for i, line in enumerate(lines):
            out += line
            if i < len(lines) - 1:
                out += "（間）" if rng.random() < 0.65 else ""
        return out + "（モック）"

    def _line(self, move, rng, p, s):
        kind, pattern = p["kind"], p["pattern"]
        if move == "weather":
            key = "weather_given" if s.get("weather") else "weather_none"
        elif move == "news":
            key = "news_given" if s.get("news") else "news_none"
        elif move == "concept_intro":
            key = f"concept_intro_{pattern}"
        elif move == "reflect":
            key = "reflect_share" if pattern == "share" else "explore_frame"
        elif move == "destination_nudge":
            key = "nudge_" + p["stage"] if p["stage"] in ("open", "collect", "converge", "land") else "nudge_collect"
        elif move == "film_aside" and not s.get("f"):
            return ""
        elif move == "mem_echo" and not s.get("mem"):
            return ""
        elif move in ("accept", "pickup_word") and not s.get("w"):
            return ""
        else:
            key = move
        pool = phrases.POOLS[key]
        return rng.choice(pool).format(**{k: (v or "") for k, v in {
            "t": s["t"], "w": s.get("w"), "dest": s["dest"], "mem": s.get("mem"), "f": s.get("f"),
            "weather": s.get("weather"), "news": s.get("news"), "summary": s.get("summary"),
            "common": s.get("common"), "joined": s.get("joined"), "new": s.get("new")}.items()})
