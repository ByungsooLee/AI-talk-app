#!/usr/bin/env python3
"""teatender text-chat E2E runner (conversation-review-v2 C8).

Runs a whole show through app.AppState.freetalk_chunk (same server path as the browser)
with typed guest lines. ClientSim mirrors play.js: after a host pack with awaiting_guest,
the client waits (silence API) instead of requesting host-only continues.

Usage:
  GEMINI_API_KEY=... python3 tools/chat_e2e/chat_e2e.py tools/chat_e2e/scenarios/ja_basic.json --out tools/chat_e2e/transcripts
  Never print GEMINI_API_KEY.
"""
from __future__ import annotations

import json
import os
import pathlib
import re
import sys
import time

HERE = pathlib.Path(__file__).resolve().parent
REPO = os.environ.get("TEATENDER_REPO") or str(HERE.parent.parent)
sys.path.insert(0, REPO)
_CWD = os.getcwd()
os.chdir(REPO)

import app as appmod  # noqa: E402
from speech.echo import tokenize_hint  # noqa: E402


def host_text(pack):
    ev = [e.get("text") or "" for e in (pack.get("events") or []) if e.get("kind") == "speech"]
    return " ".join(x for x in ev if x.strip()) or (pack.get("text") or "")


class ClientSim:
    def __init__(self, scenario, llm):
        self.sc = scenario
        self.state = appmod.AppState(llm=llm)
        self.rows = []
        self.sid = None
        self.sess = None

    def api(self, **body):
        body["session_id"] = self.sid
        t0 = time.monotonic()
        calls0 = self.sess.calls
        pack = self.state.freetalk_chunk(body)
        ms = int((time.monotonic() - t0) * 1000)
        return pack, ms, self.sess.calls - calls0

    def log_pack(self, kind, pack, ms=None, dcalls=None, guest=None):
        ai = pack.get("ai") or {}
        self.rows.append({
            "kind": kind, "guest": guest, "host": host_text(pack), "phase": pack.get("phase"),
            "invite": pack.get("invite"),
            "awaiting": pack.get("awaiting_guest", pack.get("awaiting_listener")),
            "keep_waiting": pack.get("keep_waiting"), "echo_ignored": pack.get("echo_ignored"),
            "done": pack.get("done"), "ai_state": ai.get("state"), "ai_reason": ai.get("reason"),
            "guest_name": pack.get("guest_name"), "opening_stage": pack.get("opening_stage"),
            "ms": ms, "llm_calls_this_request": dcalls, "prefetch_ready": pack.get("prefetch_ready"),
            "topic": (pack.get("topic") or {}).get("title"),
        })

    def waits_for_guest(self, pack):
        # C1: awaiting_guest（phase 名に依存しない）
        if pack.get("awaiting_guest") is not None:
            return bool(pack.get("awaiting_guest"))
        return pack.get("opening_stage") == "await_name" or bool(pack.get("awaiting_listener"))

    def run(self):
        sc = self.sc
        # 公開 E2E はテスト専用話題フィクスチャのみ（lottery / Notion DB と独立）
        fixture = HERE / "fixtures" / "test_topics.json"
        os.environ["TEATENDER_TOPICS_SNAPSHOT"] = str(fixture)
        os.environ["TEATENDER_TOPICS_FORCE_SNAPSHOT"] = "1"
        try:
            import topics as _topics
            _topics._cache.update(t=0.0, topics=None, source=None, error=None)
        except Exception:
            pass
        start = self.state._start_freetalk({
            "lang": sc["lang"], "llm": "gemini", "cost_mode": "free",
            "lottery": sc.get("lottery", True), "topic_id": sc.get("topic_id", "random"),
            "hum": False, "ai_sfx": "off",
        })
        self.sid = start["session_id"]
        self.sess = self.state.sessions[self.sid]
        self.log_pack("start", start)
        last = start
        for step in sc["steps"]:
            if step.get("seed_host"):
                # ホスト二択などを LLM を介さず注入し、そのあとゲストが答える
                seed = str(step["seed_host"]).strip()
                if seed and self.sess is not None:
                    self.sess.turns.append({"role": "host", "text": seed})
                    self.sess.awaiting_guest = True
                    if hasattr(self.sess, "phase"):
                        self.sess.phase = "invite"
                    fake = {
                        "text": seed,
                        "events": [{"kind": "speech", "text": seed}],
                        "phase": "invite",
                        "invite": True,
                        "awaiting_guest": True,
                        "awaiting_listener": True,
                        "done": False,
                        "echo_ignored": False,
                        "keep_waiting": False,
                        "ai": {"state": "ok", "reason": "seed_host"},
                        "guest_name": self.sess.guest_name,
                        "opening_stage": self.sess.opening_stage,
                        "topic": {"title": (self.sess.topic or {}).get("title")},
                        "prefetch_ready": False,
                    }
                    self.log_pack("seed_host:" + step.get("tag", "choice"), fake, 0, 0)
                    if step.get("expect"):
                        self.rows[-1]["expect"] = step.get("expect")
                    last = fake
            elif "say" in step:
                if not self.waits_for_guest(last) and not last.get("done"):
                    extra = 0
                    while not self.waits_for_guest(last) and extra < 3 and not last.get("done"):
                        pack, ms, dc = self.api()
                        self.log_pack("host_continue(no guest text)", pack, ms, dc)
                        last = pack
                        extra += 1
                text = step["say"]
                if step.get("echo_of_last_host"):
                    text = next((r["host"] for r in reversed(self.rows) if r["host"]), "")[: step.get("chars", 14)]
                pack, ms, dc = self.api(text=text, lang=sc["lang"])
                self.log_pack("guest_text:" + step.get("tag", ""), pack, ms, dc, guest=text)
                self.rows[-1]["expect"] = step.get("expect")
                last = pack
            elif step.get("silence"):
                for _ in range(step.get("rounds", 1)):
                    pack, ms, dc = self.api(silence=True, lang=sc["lang"])
                    self.log_pack("silence", pack, ms, dc)
                    last = pack
            elif step.get("wrap"):
                pack, ms, dc = self.api(wrap_up=True, lang=sc["lang"])
                self.log_pack("wrap_request", pack, ms, dc)
                last = pack
                n = 0
                while not last.get("done") and n < 6:
                    if self.waits_for_guest(last):
                        pack, ms, dc = self.api(silence=True, lang=sc["lang"], wrap_up=True)
                        self.log_pack("wrap_silence_wait", pack, ms, dc)
                    else:
                        pack, ms, dc = self.api(lang=sc["lang"], wrap_up=True)
                        self.log_pack("wrap_continue", pack, ms, dc)
                    last = pack
                    n += 1
        return self.rows


PARROT_JA = re.compile(r"^[^。？?]{1,14}[、,](ですね|ですか|なんですね|なんですか|ね)[。？?]")
PARROT_KO = re.compile(r"^[^.?？]{1,24}(요|군요|네요)\.\s+\S")
# EN: "<fragment>. …" or "<fragment>, I see/okay"
PARROT_EN_DOT = re.compile(r"^[\"'“]?([^.!?\n]{1,60}?)\.\s+\S")
PARROT_EN_COMMA = re.compile(
    r"^[\"'“]?([^,\n]{1,60}?),\s*(I see|okay|ok|right|yeah|huh)\b",
    re.I,
)
EN_GREETING_OPEN = re.compile(
    r"^(hi|hello|hey|thanks|thank you|good\s+(morning|evening|afternoon)|welcome)\b",
    re.I,
)


def _en_opener_fragment(host: str) -> str | None:
    """先頭の短いオウム返し候補だけ取る。挨拶・普通の文は None。"""
    t = (host or "").strip()
    if not t or EN_GREETING_OPEN.match(t):
        return None
    m = PARROT_EN_COMMA.match(t)
    if m:
        return (m.group(1) or "").strip()
    m = PARROT_EN_DOT.match(t)
    if m:
        return (m.group(1) or "").strip()
    return None


def _is_en_parrot_line(host: str, guest: str) -> bool:
    """EN R5: 先頭断片が ≤5語で、その語がすべて直前ゲスト発話に含まれるときだけ。"""
    frag = _en_opener_fragment(host)
    if not frag:
        return False
    words = [w.lower() for w in re.findall(r"[A-Za-z']+", frag)]
    if not words or len(words) > 5:
        return False
    # 普通の文（主語+動詞のフル文）はオウム返しにしない
    if re.search(r"\b(i|we|you|they|it|that|this|there|what|how|why|when|where)\b", frag, re.I) and len(words) >= 3:
        return False
    guest_words = {w.lower() for w in re.findall(r"[A-Za-z']+", guest or "")}
    if not guest_words:
        return False
    return all(w in guest_words for w in words)


def _is_parrot_line(host: str, guest: str | None = None) -> bool:
    t = (host or "").strip()
    if not t:
        return False
    if PARROT_JA.match(t):
        return True
    if _is_en_parrot_line(t, guest or ""):
        return True
    if PARROT_KO.match(t) and ("?" in t or "？" in t):
        return True
    return False


def step_expect(rows):
    out = {}
    for i, r in enumerate(rows):
        e = r.get("expect")
        if not e:
            continue
        ok = True
        why = []
        if "echo_ignored" in e and bool(r["echo_ignored"]) != e["echo_ignored"]:
            ok = False
            why.append("echo_ignored=%s" % r["echo_ignored"])
        if "keep_waiting" in e and bool(r["keep_waiting"]) != e["keep_waiting"]:
            ok = False
            why.append("keep_waiting=%s" % r["keep_waiting"])
        if "llm_calls_max" in e and (r["llm_calls_this_request"] or 0) > e["llm_calls_max"]:
            ok = False
            why.append("llm_calls=%s" % r["llm_calls_this_request"])
        if "name" in e and r.get("guest_name") != e["name"]:
            ok = False
            why.append("name=%s" % r.get("guest_name"))
        if "host_contains_any" in e and not any(x in r["host"] for x in e["host_contains_any"]):
            ok = False
            why.append("host lacks %s" % e["host_contains_any"])
        if "must_pickup" in e and not all(x in r["host"] for x in e["must_pickup"]):
            ok = False
            why.append("must_pickup missing %s" % [x for x in e["must_pickup"] if x not in r["host"]])
        if "host_not_contains" in e and any(x in r["host"] for x in e["host_not_contains"]):
            ok = False
            why.append("host has forbidden")
        out["step%d:%s" % (i, r["kind"])] = ok if ok else "FAIL " + "; ".join(why)
    return out


def auto_checks(rows, sc):
    res = {}
    host_rows = [r for r in rows if r["host"].strip()]
    after = [r for r in rows if r["kind"].startswith("guest_text") and not r["echo_ignored"]]
    res["R3_one_question_per_turn"] = all(len(re.findall(r"[？?]", r["host"])) <= 1 for r in host_rows[1:])
    res["R4_no_host_monologue_while_awaiting"] = not any(r["kind"].startswith("host_continue") for r in rows)
    parrot_hits = sum(1 for r in after if _is_parrot_line(r["host"], r.get("guest") or ""))
    res["R5_no_parroting"] = parrot_hits <= max(1, len(after) // 10)
    norm = lambda s: re.sub(r"[\s、。？?！!]", "", s)
    lines = [norm(r["host"]) for r in host_rows if len(norm(r["host"])) >= 8]
    res["R6_no_repeated_lines"] = len(lines) == len(set(lines))
    sil = [r for r in rows if r["kind"] == "silence"]
    res["R1_no_answering_for_guest_on_silence"] = all(
        (r["llm_calls_this_request"] or 0) == 0 or not r["host"].strip() or r.get("keep_waiting")
        for r in sil
    )
    res["R1b_silence_makes_no_llm_calls"] = all((r["llm_calls_this_request"] or 0) == 0 for r in sil)
    ok_states = (
        "ok", "first_question", "invite_nudge", "keep_waiting", "idle", "echo_ignored",
        "deduped", "lottery_intro", "lottery_warn", "lottery_draw", "name_nudge", "hum",
        "llm_retry", None,
    )
    # LLM 置換定型は R10 不合格。短答・否定のみの LLM なし締めは許容（別カウント）。
    fail_template_states = (
        "llm_retry_template", "closing_template", "template_override", "unclear_word_template",
    )
    allowed_template_states = ("closing_short_only",)
    res["_R10_template_fallback_count"] = sum(
        1 for r in rows if r.get("ai_state") in fail_template_states
    )
    res["_R10_short_only_closing_count"] = sum(
        1 for r in rows if r.get("ai_state") in allowed_template_states
    )
    res["R10_no_mock_fallback"] = all(
        r["ai_state"] in ok_states or r["ai_state"] in allowed_template_states
        for r in rows
    )
    res["R13_no_json_leak"] = not any(r["host"].lstrip().startswith("{") or '"text"' in r["host"] for r in rows)
    gt = [r for r in rows if r["kind"].startswith("guest_text") and r["llm_calls_this_request"] is not None]
    res["R11_one_llm_call_per_guest_turn"] = all(
        (r["llm_calls_this_request"] or 0) <= 1 for r in gt if r["ai_state"] == "ok"
    )
    ms = sorted(r["ms"] for r in gt if r["ms"] is not None)
    res["R11b_p50_latency_ms<=3500"] = bool(ms) and ms[len(ms) // 2] <= 3500
    fin = [r for r in rows if r.get("done")]
    res["R9_show_can_end"] = (not any(s.get("wrap") for s in sc["steps"])) or bool(fin)
    # R2: 字面一致は参考値のみ（合否に入れない）。言い換えの正しい返事を落とすため。
    ok = 0
    n = 0
    for r in rows:
        if r["kind"].startswith("guest_text") and r["guest"] and not r["echo_ignored"] and r.get("opening_stage") == "done":
            g = tokenize_hint(r["guest"])
            if len(norm(r["guest"])) >= 4 and g:
                n += 1
                if any(t in r["host"] for t in g):
                    ok += 1
    res["_R2_reacts_advisory"] = (ok / n >= 0.6) if n else True
    res["_react_stats"] = f"{ok}/{n}"
    names = [r["guest_name"] for r in rows if r.get("guest_name")]
    # C5: 「あなた」は不合格。expect_name があれば最終名が一致。
    if sc.get("expect_default_name"):
        res["R7_name_ok"] = not names or names[-1] not in ("あなた", "friend", "당신")
    elif sc.get("expect_name"):
        res["R7_name_ok"] = bool(names) and names[-1] == sc["expect_name"]
    else:
        res["R7_name_ok"] = not names or names[-1] not in ("あなた", "friend", "당신")
    res["_final_name"] = names[-1] if names else None
    closing = [r for r in host_rows if r["phase"] == "closing"]
    res["R14_closing_has_no_question"] = not any(("？" in r["host"] or "?" in r["host"]) for r in closing) if closing else True
    if sc["lang"] != "ja":
        res["R15_no_japanese_text_in_en_ko_show"] = not any(re.search(r"[぀-ヿ一-鿿]", r["host"]) for r in host_rows)
    for k, v in step_expect(rows).items():
        res["E_" + k] = v if v is True else False
    res["_step_expect_detail"] = {k: v for k, v in step_expect(rows).items() if v is not True}
    return res


JUDGE = """You are a harsh, literal judge of a live AI radio-style conversation (guest = a real person on a phone). Score the HOST only. Output JSON only.
Method: first list every violation you can find as {turn, criterion, quote}. Then score. Default score is 3. 5 requires ZERO violations of that criterion. 4 = one minor violation. 2 = two or more violating turns. 1 = pervasive.
Criteria:
reacts: the host's reply is about what the guest actually just said (their new words/content), not about the host's own question words. A reply that only echoes the guest's word and then asks a generic next question counts as a violation.
no_answer_for_guest: host never answers for the guest, never assumes or invents what the guest felt/did/meant (e.g. turns a one-word answer into a detailed claim), never invents experiences or statistics.
waits: after a question the host stops (no monologue, no second prompt). Host lines before the guest has spoken count too.
one_question: at most one question per turn. Choice questions ('A or B?') count as one question only if phrased as a single sentence.
no_parrot: the formula 'X, desu ne / X, desu ka / X, nan desu ne' (or the English/Korean equivalent: 'X, I see.' 'X, huh?') used as the opening of a reply is a violation each time it occurs.
no_repeat: no repeated sentences or re-asked questions, and no telling the guest they have not answered when they did.
name_ok: addresses the guest by a sensible name or not at all; never uses an acknowledgement/filler as a name; does not over-use the name.
topic_clear: the topic is stated clearly once and the host stays on it.
natural: concrete plain words, no AI jokes, nothing inflammatory, closing line makes sense and does not ask a new question.
Return {"violations":[{"turn":int,"criterion":str,"quote":str}],"scores":{criterion:int},"worst_turn":int|null,"summary":"<=200 chars"}."""


def llm_judge(rows):
    import llm_provider
    cl = llm_provider.GeminiClient(http=None)
    conv = []
    for i, r in enumerate(rows):
        if r["guest"]:
            conv.append(f"[{i}] GUEST: {r['guest']}" + ("  (system: ignored as echo)" if r["echo_ignored"] else ""))
        if r["host"].strip():
            conv.append(f"[{i}] HOST: {r['host']}")
        elif r["kind"] == "silence":
            conv.append(f"[{i}] (silence; host stays quiet)")
    res = cl.generate(JUDGE, "\n".join(conv), max_tokens=700, json_mode=True)
    try:
        j = json.loads(res["text"])
        sc_ = j.get("scores", {})
        j["pass"] = bool(sc_) and min(sc_.values()) >= 3 and sum(sc_.values()) / len(sc_) >= 4
        return j
    except Exception:
        return {"raw": res.get("text", "")[:400], "pass": None}


def main():
    sc_path = pathlib.Path(_CWD) / sys.argv[1] if not os.path.isabs(sys.argv[1]) else pathlib.Path(sys.argv[1])
    if not sc_path.exists():
        sc_path = HERE / "scenarios" / pathlib.Path(sys.argv[1]).name
    sc = json.loads(sc_path.read_text(encoding="utf-8"))
    out = pathlib.Path(_CWD) / (sys.argv[sys.argv.index("--out") + 1] if "--out" in sys.argv else "transcripts")
    out.mkdir(parents=True, exist_ok=True)
    if not os.environ.get("GEMINI_API_KEY", "").strip():
        print("GEMINI_API_KEY missing; refuse to run (never invent a key).", file=sys.stderr)
        sys.exit(2)
    sim = ClientSim(sc, "gemini")
    rows = sim.run()
    checks = auto_checks(rows, sc)
    judge = llm_judge(rows) if "--judge" in sys.argv else None
    name = sc_path.stem
    (out / f"{name}.json").write_text(
        json.dumps({"scenario": sc, "rows": rows, "auto": checks, "judge": judge}, ensure_ascii=False, indent=1),
        encoding="utf-8",
    )
    md = [f"# {name}", ""]
    for i, r in enumerate(rows):
        if r["guest"]:
            md.append(f"- **GUEST**[{i}] {r['guest']}" + ("  _(echo_ignored by server)_" if r["echo_ignored"] else ""))
        if r["host"].strip():
            md.append(
                f"- HOST[{i}] ({r['phase']},invite={r['invite']},{r['ai_state']},{r['ms']}ms,calls+{r['llm_calls_this_request']}) {r['host']}"
            )
        else:
            md.append(f"- ({r['kind']}) host silent [{r['ai_state']}]")
    md += ["", "## auto", "\n".join(f"- {k}: {v}" for k, v in checks.items()), "", "## judge",
           json.dumps(judge, ensure_ascii=False, indent=1) if judge else "(not run)"]
    (out / f"{name}.md").write_text("\n".join(md), encoding="utf-8")
    fails = [k for k, v in checks.items() if v is False]
    print(name, "AUTO FAIL:" if fails else "AUTO PASS", fails)
    if judge:
        print("judge pass:", judge.get("pass"), judge.get("scores"))


if __name__ == "__main__":
    main()
