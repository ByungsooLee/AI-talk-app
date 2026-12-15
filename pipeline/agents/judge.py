"""judge：候補をルーブリックで採点して選び、次ターンのadvancerへのフィードバックを作る。

構成：(1) banned.py の禁止パターン検査は常にローカルで実行（ライブでも）。
      (2) ルーブリック採点は llm の role="judge" に任せる。モックでは下の rubric() がルールで採点する。
"""
import json
import re

from .. import banned
from ..llm import parse_json
from . import load_prompt

RUBRIC = [
    ("listener_word", "リスナーの言葉を引用して拾えている"),
    ("destination", "今日の行き先に向かって進んでいる"),
    ("question_discipline", "質問は最大1つ（聴いていたい時・締めは0）"),
    ("concrete_detail", "日常の具体的なディテールがある"),
    ("human_voice", "自分の小さな意見・脱線がある"),
    ("variety", "直近と書き出し・構造・文が重ならない"),
    ("memory_use", "思い出した過去の言葉を自然に使っている"),
    ("length_fit", "長さが目標に合っている"),
    ("pacing", "「（間）」で間が取れている"),
    ("pattern_fit", "share=順位をつけない／explore=仮の答えを出す"),
]
SENSORY = ("朝", "夕方", "台所", "湯気", "匂い", "音", "雨", "道", "電車", "窓", "色", "靴", "お茶", "やかん")
DEST_MARKERS = ("行き先", "ゴール", "着地", "目的地", "仮の答え", "持ち帰", "本線", "後半")


def _sentences(t):
    return [s.strip() for s in re.split(r"[。！？\n]", t) if len(s.strip()) >= 8]


def rubric(cand_text, plan_id, ctx):
    """モックの採点（ルールベース）。各項目の点と合計を返す。"""
    t = cand_text
    kind = ctx["kind"]
    b = {}
    word = ctx.get("word")
    if kind in ("reply",):
        b["listener_word"] = 3 if (word and f"「{word}」" in t) else -2
    nq = t.count("？") + t.count("?")
    limit = 0 if kind in ("listen", "quit") else 1
    b["question_discipline"] = 1 if nq <= limit else -3
    keys = ctx.get("keywords") or []
    on_dest = any(m in t for m in DEST_MARKERS) or any(k and k in t for k in keys[:1])
    b["destination"] = 2 if any(m in t for m in DEST_MARKERS) else (1 if on_dest else -1)
    if ctx["stage"] in ("converge", "land") and any(m in t for m in ("仮の答え", "持ち帰", "着地", "着きました")):
        b["destination"] += 1
    b["concrete_detail"] = 1 if any(w in t for w in SENSORY) else 0
    b["human_voice"] = 1 if re.search(r"私|わたし", t) else 0
    var = 0
    if t[:14] in ctx.get("recent_openings", []):
        var -= 2
    else:
        var += 1
    var += -1 if plan_id == ctx.get("last_plan") else 1
    if any(s in ctx.get("recent_sentences", []) for s in _sentences(t)):
        var -= 2
    b["variety"] = var
    if ctx.get("memory_line"):
        used = bool(ctx.get("memory_text")) and ctx["memory_text"] in t
        b["memory_use"] = (-2 if ctx.get("memory_recent") else 2) if used else 0  # 直近で使ったなら繰り返さない
    n = len(t)
    tgt = ctx.get("target_chars")
    if kind == "opening" and tgt:
        b["length_fit"] = 1 if 0.5 * tgt <= n <= 1.6 * tgt else -1
    else:
        b["length_fit"] = 1 if 60 <= n <= 700 else -1
    b["pacing"] = 1 if "（間）" in t else 0
    if ctx["pattern"] == "explore" and ctx.get("n_participants", 0) >= 2 and kind == "reply":
        b["pattern_fit"] = 2 if "仮" in t else -1
    elif ctx["pattern"] == "share":
        b["pattern_fit"] = -2 if re.search(r"一番(いい|正しい)|正解は(?!決めません)", t) else 0
    return b


class Judge:
    def __init__(self, llm):
        self.llm = llm
        self.system = load_prompt("judge") + "\n\n採点項目：\n" + "\n".join(f"- {k}: {v}" for k, v in RUBRIC)
        llm.register("judge", self.mock)

    def run(self, ctx, cands):
        payload = {"context": ctx, "candidates": [{"id": c["id"], "plan_id": c["plan_id"], "text": c["text"]} for c in cands]}
        out = self.llm.complete("judge", self.system, payload, 500)
        j = parse_json(out, {}) or {}
        by_id = {s["id"]: s for s in j.get("scores", []) if "id" in s}
        rows = []
        for c in cands:
            sc = by_id.get(c["id"], {"breakdown": {}, "total": 0})
            hits = banned.check(c["text"], weather_given=ctx.get("weather_given", False),
                                allow_summary=ctx["kind"] in ("quit",))
            pen = banned.penalty(hits)
            rows.append({"id": c["id"], "plan_id": c["plan_id"], "rubric": sc["total"], "banned": hits,
                         "banned_penalty": pen, "total": sc["total"] - pen, "breakdown": sc["breakdown"],
                         "hard": banned.has_hard(hits)})
        ok = [r for r in rows if not r["hard"]] or rows
        best = max(ok, key=lambda r: (r["total"], -rows.index(r)))
        feedback = self._feedback(best, rows, ctx)
        return {"scores": rows, "pick": best["id"], "pick_plan": best["plan_id"],
                "reason": self._reason(best, rows), "feedback": feedback,
                "feedback_codes": [f["code"] for f in feedback]}

    # ---- 語りモード：短い反応・戻りの一言の検査（禁止パターンは常にローカルで検査）----
    @staticmethod
    def vet(text, quoted=(), max_questions=1):
        """リスナーの言葉の引用（quoted）は除いて、禁止パターンと質問の数を調べる。"""
        body = text
        for q in quoted:
            if q:
                body = body.replace(q, "")
        hits = banned.check(body, weather_given=False)
        nq = body.count("？") + body.count("?")
        return {"ok": not hits and nq <= max_questions, "hits": hits, "questions": nq}

    def pick_reaction(self, cands, quoted=(), last_plan=None, fallback=""):
        """候補のうち禁止パターンのないものを選ぶ。前回と同じ構造は後回し。全部だめなら安全な定型文。"""
        rows = []
        for c in cands:
            v = self.vet(c["text"], quoted)
            rows.append({"plan": c["plan"], "text": c["text"], "ok": v["ok"], "hits": v["hits"], "questions": v["questions"]})
        ok = [r for r in rows if r["ok"]]
        fresh = [r for r in ok if r["plan"] != last_plan]
        pick = (fresh or ok or [None])[0]
        if pick is None:
            pick = {"plan": "fallback", "text": fallback, "ok": True, "hits": [], "questions": 0}
        return {"pick": pick, "rows": rows,
                "rejected": [{"plan": r["plan"], "why": [h["label"] for h in r["hits"]] or ["質問が多い"]}
                             for r in rows if not r["ok"]]}

    @staticmethod
    def _reason(best, rows):
        rej = [f"{r['id']}案({r['plan_id']}) {r['total']}点" + (f"［却下: {'・'.join(h['label'] for h in r['banned'])}］" if r["banned"] else "")
               for r in rows if r is not best]
        top = sorted(best["breakdown"].items(), key=lambda kv: -kv[1])[:3]
        pos = "、".join(f"{k}{v:+d}" for k, v in top if v)
        return f"{best['id']}案({best['plan_id']}) {best['total']}点を採用。強み：{pos or '特になし'}。比較：{' / '.join(rej) or 'なし'}"

    @staticmethod
    def _feedback(best, rows, ctx):
        b, fb = best["breakdown"], []
        if b.get("destination", 0) <= 0:
            fb.append({"code": "no_destination", "note": "行き先への言及が弱い。次は行き先に一歩寄せる"})
        if b.get("question_discipline", 0) < 0:
            fb.append({"code": "question_heavy", "note": "質問が多い。次は問いを減らす"})
        if b.get("variety", 0) <= 0:
            fb.append({"code": "repetitive", "note": "直近と書き出し・構造が近い。別の構造に"})
        for r in rows:
            for h in r["banned"]:
                if h["severity"] == "hard":
                    fb.append({"code": "avoid_" + h["id"], "note": f"{r['id']}案が「{h['label']}」に該当して却下。使わない"})
        return fb

    # ---- モック ----
    def mock(self, p):
        ctx = p["context"]
        scores = []
        for c in p["candidates"]:
            b = rubric(c["text"], c["plan_id"], ctx)
            scores.append({"id": c["id"], "breakdown": b, "total": sum(b.values())})
        return json.dumps({"scores": scores}, ensure_ascii=False)
