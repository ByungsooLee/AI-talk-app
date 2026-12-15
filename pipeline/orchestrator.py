"""オーケストレーター：1ターンごとに各エージェントをつなぐ。

  memory.recall → topic_keeper.state → advancer(N候補) → judge(採点・選択) → topic_keeper.check
  → closer.decide(着地するか) → 出力。judgeのフィードバックは次ターンのadvancerに渡す。
"""
import uuid

from pathlib import Path

import radio
from . import plans as plan_lib
from .agents.advancer import Advancer
from .agents.closer import Closer
from .agents.judge import Judge
from .agents.memory import Memory
from .agents.topic_keeper import TopicKeeper, GENERIC_COMMON
from .llm import MockLLM

DEFAULT_MEMORY_PATH = Path(__file__).resolve().parent.parent / "data" / "memory_store.json"
FORGET_WORDS = ("覚えないで", "おぼえないで", "/forget")


def sentences_of(text):
    import re
    return [s.strip() for s in re.split(r"[。！？\n]", text) if len(s.strip()) >= 8]


class PipelineSession:
    def __init__(self, topic, film=None, weather=None, news=None, pattern="share", llm=None,
                 memory_path=None, use_memory=True, remember_names=False, opening_chars=700,
                 max_turns=6, n_candidates=3, include_control=None, session_id=None):
        if pattern not in radio.PATTERNS:
            raise ValueError(f"pattern は {radio.PATTERNS} のどれかです")
        self.llm = llm or MockLLM()
        self.topic, self.film, self.weather, self.news, self.pattern = topic, film, weather, news, pattern
        self.opening_chars, self.max_turns, self.n_candidates = opening_chars, max_turns, n_candidates
        self.include_control = (not self.llm.is_live) if include_control is None else include_control
        self.session_id = session_id or uuid.uuid4().hex[:12]
        self.memory = Memory(memory_path or DEFAULT_MEMORY_PATH, self.llm, enabled=use_memory,
                             remember_names=remember_names)
        self.keeper = TopicKeeper(self.llm, max_turns)
        self.advancer, self.judge, self.closer = Advancer(self.llm), Judge(self.llm), Closer(self.llm)
        self.keeper.init(topic, pattern, film)
        self.llm.drain()  # 初期化の呼び出しはコストに含めない（デバッグ表示にも出さない）
        self.totals = {"turns": 0, "requests": 0, "tin": 0, "tout": 0, "est": False}
        self.turn_no = 0
        self.history = []          # [{"role","text","kind","plan"}]
        self.participants = []     # [(話者, 発言)]
        self.last_plan = None
        self.feedback_codes = []
        self.drift_nudge = ""
        self.ended = False

    @property
    def mode(self):
        return "live" if self.llm.is_live else "mock"

    @property
    def live(self):
        return self.llm if self.llm.is_live else None

    # ---- 公開API（radio.Session と同じ形） ----
    def opening(self):
        return self._turn("opening", None, None)

    def reply(self, raw):
        if self.ended:
            raise RuntimeError("このセッションは終了しています")
        low = radio.parse_speaker(raw)[1].strip()
        if low in FORGET_WORDS:
            return self._forget()
        speaker, reply = radio.parse_speaker(raw)
        kind = radio.classify(raw)
        return self._turn(kind, reply, speaker)

    def end(self, word="終わり"):
        if self.ended:
            raise RuntimeError("このセッションは終了しています")
        return self._turn("quit", word, None)

    # ---- 内部 ----
    def _forget(self):
        self.memory.forget(self.session_id)
        rng = radio.stable_rng("forget", self.topic, self.turn_no)
        from .phrases import POOLS
        text = rng.choice(POOLS["forget_ack"]) + "（モック）"
        self.llm.drain()
        self.history.append({"role": "host", "text": text, "kind": "forget", "plan": None})
        self.turn_no += 1
        self.totals["turns"] += 1
        return self._result(text, "forget", {"memory": {"note": "このセッションの保存を停止し、保存済みの分も削除"}}, [], [], False)

    def _slots(self, word, recall, state):
        ps = self.participants
        summary = "、".join(f"{n}は「{radio.pick_word(t)}」" for n, t in ps)
        words = [radio.pick_word(t) for _, t in ps]
        rng = radio.stable_rng("common", self.topic, len(ps))
        return {"t": state["topic"], "w": word, "dest": state["destination"], "mem": recall.get("line"),
                "f": self.film, "weather": self.weather, "news": self.news, "summary": summary,
                "common": rng.choice(GENERIC_COMMON), "joined": "と".join(words[-3:]), "new": None}

    def _turn(self, kind, reply, speaker):
        self.llm.drain()
        seed = f"{self.topic}|{self.turn_no}|{self.pattern}"
        word = radio.pick_word(reply) if kind == "reply" else None
        switched = kind == "switch"
        if kind == "reply":
            self.participants.append((speaker or f"参加者{len(self.participants) + 1}", reply))
            self.keeper.add_words([word])
        new_topic = self.keeper.switch(seed) if switched else None
        # 1) memory.recall
        recall = self.memory.recall(self.topic, word, self.session_id, seed)
        # 2) topic_keeper.state
        last_host = next((h["text"] for h in reversed(self.history) if h["role"] == "host"), "")
        state = self.keeper.state(self.turn_no, len(self.participants), last_host, switched)
        dbg = {"memory": recall, "topic_state": {k: state[k] for k in
               ("stage", "progress", "drift", "drift_reason", "nudge", "destination", "keywords")}}
        stage = state["stage"] if kind != "quit" else "land"
        if kind in ("quit",):
            cands, judged = [], None
            picked_text = ""
        else:
            # 3) advancer：構造プランごとの候補
            nblocks = max(2, self.opening_chars // 150)
            plans = plan_lib.choose(kind, self.pattern, len(self.participants), bool(recall["hit"]),
                                    self.last_plan, seed, self.n_candidates, nblocks, bool(self.film))
            slots = self._slots(word, recall, state)
            slots["new"] = new_topic
            common = {"kind": kind, "pattern": self.pattern, "stage": stage, "seed": seed, "slots": slots,
                      "judge_feedback_codes": list(self.feedback_codes), "drift_nudge": state["nudge"],
                      "listener_reply": reply, "through_line": state["through_line"]}
            cands = self.advancer.generate(common, plans, self.include_control)
            # 4) judge
            recent = [h["text"] for h in self.history if h["role"] == "host"][-3:]
            ctx = {"kind": kind, "word": word, "keywords": state["keywords"], "last_plan": self.last_plan,
                   "recent_openings": [t[:14] for t in recent],
                   "recent_sentences": [s for t in recent for s in sentences_of(t)],
                   "memory_line": recall.get("line"), "memory_text": recall.get("text"),
                   "memory_recent": bool(recall.get("text")) and any(recall["text"] in t for t in recent[-2:]),
                   "weather_given": bool(self.weather), "stage": stage, "pattern": self.pattern,
                   "target_chars": self.opening_chars, "n_participants": len(self.participants)}
            judged = self.judge.run(ctx, cands)
            pick = next(c for c in cands if c["id"] == judged["pick"])
            picked_text = pick["text"]
            self.last_plan = pick["plan_id"]
        dbg["candidates"] = [{**{k: c[k] for k in ("id", "plan_id", "text")},
                              **{k: r[k] for k in ("total", "rubric", "banned_penalty", "breakdown", "banned")}}
                             for c, r in zip(cands, judged["scores"])] if judged else []
        dbg["judge"] = {k: judged[k] for k in ("pick", "pick_plan", "reason", "feedback")} if judged else None
        # 5) topic_keeper.check（選ばれた発言のdrift確認）
        post = self.keeper.check(picked_text) if picked_text else {"drift": False}
        dbg["drift_check"] = post
        # 6) closer
        closing = None
        if self.closer.consider(kind, stage):
            closing = self.closer.decide({
                "kind": kind, "stage": stage, "turn": self.turn_no, "max_turns": self.max_turns,
                "topic": self.topic, "destination": self.keeper.destination, "seed": seed,
                "words": [radio.pick_word(t) for _, t in self.participants], "picked_text": picked_text})
        dbg["closer"] = closing or {"land": False, "reason": f"段階は{stage}。判断はまだ不要（LLM呼び出しを節約）"}
        text = picked_text
        ended = False
        if closing and closing["land"]:
            text = (picked_text + ("（間）" if picked_text else "") + closing["text"])
            ended = True
        # フィードバックは次ターンのadvancerへ
        self.feedback_codes = judged["feedback_codes"] if judged else []
        self.drift_nudge = state["nudge"] if post.get("drift") else ""
        self.history.append({"role": "host", "text": text, "kind": kind, "plan": self.last_plan})
        self.ended = ended
        # memory.commit（発言のたびに上書き保存）
        if kind == "reply":
            self.memory.commit(self.session_id, self.topic, self.pattern, self.participants)
        self.turn_no += 1
        log, notes = self.llm.drain()
        dbg["calls"] = [{k: c[k] for k in ("role", "source", "tin", "tout")} for c in log]
        tin, tout = sum(c["tin"] for c in log), sum(c["tout"] for c in log)
        est = any(c["estimated"] for c in log)
        T = self.totals
        T["turns"] += 1
        T["requests"] += len(log)
        T["tin"] += tin
        T["tout"] += tout
        T["est"] = T["est"] or est
        return self._result(text, kind, dbg, log, notes, ended, tin, tout, est)

    def _result(self, text, kind, dbg, log, notes, ended, tin=0, tout=0, est=True):
        t = self.totals
        live_calls = sum(1 for c in log if c["source"] == "live")
        return {
            "text": text, "kind": kind, "source": "live" if live_calls else "mock", "turn": self.turn_no,
            "cost": {"chars_in": sum(c["cin"] for c in log), "chars_out": len(text), "tokens_in": tin,
                     "tokens_out": tout, "estimated": est, "requests": len(log),
                     "cents": round(radio.cents(tin, tout), 4)},
            "total": {"turns": t["turns"], "requests": t["requests"], "tokens_in": t["tin"], "tokens_out": t["tout"],
                      "estimated": t["est"], "cents": round(radio.cents(t["tin"], t["tout"]), 4)},
            "notes": notes, "ended": ended, "live_remaining": self.llm.remaining, "debug": dbg,
        }


def format_debug(d):
    """--debug 用：各エージェントの出力を読みやすく整形する。"""
    L = []
    m = d["memory"]
    L.append(f"  ┌ memory.recall      : {'ヒット → ' + m['line'] if m['hit'] else '（なし）'}  [{m['reason']}]")
    s = d["topic_state"]
    L.append(f"  ├ topic_keeper.state : 段階={s['stage']} 進捗={s['progress']} drift={'あり' if s['drift'] else 'なし'}"
             + (f"（{s['drift_reason']}）" if s["drift"] else ""))
    L.append(f"  │   行き先: {s['destination']}")
    for c in d["candidates"]:
        flags = ("  ⚠ " + "・".join(h["label"] for h in c["banned"])) if c["banned"] else ""
        bd = " ".join(f"{k}{v:+d}" for k, v in c["breakdown"].items() if v)
        L.append(f"  ├ advancer 候補{c['id']} [{c['plan_id']}] 合計{c['total']:+d}（採点{c['rubric']:+d} / 禁止パターン-{c['banned_penalty']}）{flags}")
        L.append(f"  │     {bd}")
        L.append(f"  │     「{c['text'][:70]}{'…' if len(c['text']) > 70 else ''}」")
    j = d["judge"]
    if j:
        L.append(f"  ├ judge              : {j['reason']}")
        L.append("  │   次ターンへのフィードバック: " + ("、".join(f['note'] for f in j["feedback"]) or "なし"))
    L.append(f"  ├ topic_keeper.check : drift={'あり' if d['drift_check'].get('drift') else 'なし'}")
    c = d["closer"]
    L.append(f"  └ closer             : {'着地する（' + str(c.get('ending_type')) + '）' if c['land'] else '続ける'} — {c['reason']}")
    return "\n".join(L)
