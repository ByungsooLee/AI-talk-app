"""場面に合わせた選曲（シーン選曲）。台本の構造（番組の頭／区切りの切り替わり／締め）と、区切りの雰囲気（見出し・キューの言葉）から、
ジングル・すき間BGM・しゃべりの下に流す曲を、毎回同じに（乱数なし）決める。決めた理由も文章で残す（区切りごとの時間ログへ）。

守る決まり：
- しゃべりの下に流す曲（bed）は catalog の speech=safe の曲だけ。
- すき間BGM（gap。speech=gap_only の曲を含む）は、AIが黙っている間（番組の頭・区切りの切り替わり・締めの前）だけ。しゃべり始めで消える（アプリ側 static/app.js）。
"""
from dataclasses import dataclass
from typing import Optional

MAX_HOLD = 8.0


def _norm(s: str) -> str:
    return (s or "").replace(" ", "").replace("　", "")


class SceneDirector:
    def __init__(self, catalog, script):
        self.cat, self.script = catalog, script
        self.cfg = catalog.scenes
        self.plans = {}
        self.last_jingle: Optional[str] = None
        self.last_bed: Optional[str] = None
        self.n_trans = 0

    # ---- 区切りの雰囲気 ----
    def seg_text(self, i: int) -> str:
        seg = self.script.segments[i]
        bits = [seg.title or "", getattr(seg, "topic", "") or ""]
        for ln in seg.lines:
            for it in getattr(ln, "items", []) or []:
                if it.type in ("bgm", "sfx") and it.label:
                    bits.append(it.label)
        return _norm(" ".join(bits))

    def mood_of(self, i: int):
        text = self.seg_text(i)
        for m in self.cfg["moods"]:
            for kw in m["keywords"]:
                if _norm(kw) in text:
                    return m, kw
        return self.cfg["default"], None

    @staticmethod
    def _rotate(options, i, avoid):
        """リストを i 番目から順に見て、直前と同じでない最初のものを選ぶ（なければ先頭）。"""
        n = len(options)
        for k in range(n):
            c = options[(i + k) % n]
            if c != avoid:
                return c
        return options[i % n]

    def jingle_hold(self, e) -> float:
        d = self.cat.duration(e)
        return round(min(MAX_HOLD, max(0.0, d - 0.8)), 2)

    # ---- 計画 ----
    def plan(self, i: int) -> dict:
        if i in self.plans:
            return self.plans[i]
        seg, by = self.script.segments[i], self.cat.by_id
        first = not self.plans
        if first:
            o = self.cfg["open"]
            bed = by[o["bed"]]
            p = {"scene": "show_open", "seg": i, "mood": None, "matched": None, "jingle": by[o["jingle"]], "jingle_hold": self.jingle_hold(by[o["jingle"]]),
                 "gap": None, "gap_hold": 0.0, "bed": bed, "bed_hold": float(o["hold_sec"]),
                 "why": o.get("why") or "番組の頭"}
        elif seg.kind == "closing":
            c = self.cfg["closing"]
            p = {"scene": "closing", "seg": i, "mood": None, "matched": None, "jingle": None, "jingle_hold": 0.0, "outro_jingle": by[c["jingle"]],
                 "gap": by[c["gap"]], "gap_hold": float(c["gap_hold_sec"]), "bed": None, "bed_hold": 0.0, "why": c.get("why") or "締め"}
        else:
            m, kw = self.mood_of(i)
            j = self._rotate(m["jingles"], self.n_trans, self.last_jingle)
            bed = by[self._rotate(m["bed"], i, self.last_bed)]
            gap = by[m["gap"]] if m.get("gap") else None
            why = (f"区切りの雰囲気＝{m.get('label', m.get('mood', 'default'))}" + (f"（言葉『{kw}』に一致）" if kw else "（合う言葉がないので既定）")
                   + f" → ジングル {j}" + ("（直前と同じにならないよう選択）" if self.last_jingle and len(m['jingles']) > 1 and j != m['jingles'][self.n_trans % len(m['jingles'])] else "")
                   + (f"、すき間BGM {gap.id}（声の前の{m['gap_hold_sec']}秒だけ）" if gap else "")
                   + f"、しゃべりの下は {bed.id}")
            p = {"scene": "transition", "seg": i, "mood": m.get("mood", "default"), "matched": kw, "jingle": by[j], "jingle_hold": self.jingle_hold(by[j]),
                 "gap": gap, "gap_hold": float(m.get("gap_hold_sec") or 0), "bed": bed, "bed_hold": 0.0, "why": why}
            self.n_trans += 1
        for k in ("jingle",):
            if p.get(k):
                self.last_jingle = p[k].id
        if p.get("bed"):
            self.last_bed = p["bed"].id
        self.plans[i] = p
        return p

    def bed_for_segment(self, i: int):
        """台本の BGM キュー（type=bgm）が来たときの曲：区切りで決めた下敷きと同じもの（しゃべりの下に流せる曲だけ）。"""
        p = self.plan(i)
        return p.get("bed")

    def summary(self, i: int) -> dict:
        p = self.plan(i)
        return {"scene": p["scene"], "mood": p["mood"], "matched": p["matched"], "why": p["why"],
                "jingle": p["jingle"].id if p.get("jingle") else None, "gap": p["gap"].id if p.get("gap") else None,
                "gap_speech": p["gap"].speech if p.get("gap") else None,
                "bed": p["bed"].id if p.get("bed") else None, "bed_speech": p["bed"].speech if p.get("bed") else None,
                "outro_jingle": p["outro_jingle"].id if p.get("outro_jingle") else None}
