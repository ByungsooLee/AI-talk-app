"""memory：過去セッションの参加者の言葉を、ローカルのJSONから思い出す。

- 保存するのは、参加者の短い発言（最大40字）とトピックだけ。名前は、remember_names=True のときだけ。既定は匿名。
- メールアドレス・電話番号・URLらしきものを含む発言は保存しない。
- use_memory=False（--no-memory）や、セッション中の「覚えないで」で、読み書きをやめる。
- 検索はローカルのルール。言い回し（「前に別の方が〜」）だけ llm の role="memory" で作る。
"""
import json
import re
import time
from pathlib import Path

import radio
from ..llm import parse_json
from . import load_prompt

MAX_ENTRIES = 200
MAX_LINE_CHARS = 40
PII_RE = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+|https?://|\d{2,4}-\d{2,4}-\d{3,4}|\d{10,}")
PHRASES = [
    "前に別の方が「{x}」って話してくれたことがあって",
    "そういえば、前に来てくれた別の方は「{x}」と言っていました",
    "前に、別の方から「{x}」という一言をもらったことがあるんです",
]


def _bigrams(s):
    return {s[i:i + 2] for i in range(len(s) - 1)} or set(s)


class Memory:
    def __init__(self, path, llm, enabled=True, remember_names=False):
        self.path = Path(path)
        self.llm = llm
        self.enabled = enabled
        self.remember_names = remember_names
        self.system = load_prompt("memory")
        self.opted_out = set()
        llm.register("memory", self.mock)

    # ---- ストレージ ----
    def _load(self):
        try:
            return json.loads(self.path.read_text(encoding="utf-8")).get("entries", [])
        except (OSError, ValueError, AttributeError):
            return []

    def _save(self, entries):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"version": 1, "entries": entries[-MAX_ENTRIES:]}, ensure_ascii=False, indent=1),
                       encoding="utf-8")
        tmp.replace(self.path)

    @staticmethod
    def scrub(text):
        t = text.strip()
        if not t or PII_RE.search(t):
            return None
        return t[:MAX_LINE_CHARS]

    def commit(self, session_id, topic, pattern, participants):
        """このセッションの発言を保存する（同じ session_id は上書き）。"""
        if not self.enabled or session_id in self.opted_out:
            return False
        lines = []
        for name, text in participants:
            t = self.scrub(text)
            if t:
                lines.append({"who": name if self.remember_names else "ある参加者", "text": t})
        entries = [e for e in self._load() if e.get("session_id") != session_id]
        if lines:
            entries.append({"session_id": session_id, "topic": topic, "pattern": pattern,
                            "saved_at": time.strftime("%Y-%m-%d"), "lines": lines})
        self._save(entries)
        return True

    def forget(self, session_id):
        """このセッションの保存分を消し、以後の保存もしない。"""
        self.opted_out.add(session_id)
        if self.path.exists():
            self._save([e for e in self._load() if e.get("session_id") != session_id])

    # ---- 想起 ----
    def recall(self, topic, word, session_id, seed):
        res = {"hit": False, "line": None, "text": None, "reason": "メモリなし"}
        if not self.enabled or session_id in self.opted_out:
            res["reason"] = "メモリ無効（スキップ）"
            return res
        best = None
        for e in self._load():
            if e.get("session_id") == session_id:
                continue
            same = e.get("topic") == topic
            for ln in e.get("lines", []):
                ov = len(_bigrams(word) & _bigrams(ln["text"])) if word else 0
                score = (2 if same else 0) + (1 if ov else 0)
                if score >= (1 if not same else 2) and (best is None or score >= best[0]):
                    best = (score, ln["text"], same, e.get("saved_at"))
        if not best:
            res["reason"] = "近い過去の発言なし"
            return res
        out = self.llm.complete("memory", self.system, {"text": best[1], "topic": topic, "seed": seed}, 120)
        j = parse_json(out)
        res.update(hit=True, line=(j or {}).get("line") or PHRASES[0].format(x=best[1]), text=best[1],
                   reason=("同じトピック" if best[2] else "言葉が近い") + f"（{best[3]}）")
        return res

    def mock(self, payload):
        rng = radio.stable_rng("memory", payload["seed"], payload["text"])
        return json.dumps({"line": rng.choice(PHRASES).format(x=payload["text"])}, ensure_ascii=False)

