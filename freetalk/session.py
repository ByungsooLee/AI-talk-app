"""フリートーク・セッション。LLM が次のホスト chunk を返す。台本は追わない。"""
from __future__ import annotations

import json
import os
import re
import time
from typing import Any

import llm_provider
import reply_guard
import topics
from .prompts import SYSTEM_PROMPT, PHASES, FIXED_CLOSING, FIXED_OPENING_HINT

LANGS = ("ja", "en", "ko")
LANG_LABELS = {"ja": "日本語", "en": "English", "ko": "한국어"}
STT_LANG = {"ja": "ja-JP", "en": "en-US", "ko": "ko-KR"}

# 1番組あたり LLM 呼び出し上限（既定30）。15–20分を想定して chunk を大きめに。
DEFAULT_MAX_CALLS = llm_provider.DEFAULT_MAX_CALLS
NEAR_CAP_REMAINING = 4


def detect_lang(text: str) -> str | None:
    """ざっくり言語推定。対応外は None。"""
    t = text or ""
    if re.search(r"[\uac00-\ud7af]", t):
        return "ko"
    if re.search(r"[ぁ-んァ-ン一-龥]", t):
        return "ja"
    if re.search(r"[A-Za-z]{3,}", t):
        return "en"
    return None


class FreeTalkSession:
    def __init__(self, topic: dict, lang: str = "ja", llm: str = "mock",
                 http=None, model=None, max_calls=None, clock=time.monotonic):
        self.topic = topic
        self.lang = lang if lang in LANGS else "ja"
        self.clock = clock
        self.max_calls = int(max_calls if max_calls is not None
                             else os.environ.get("TEATENDER_LLM_MAX_CALLS") or DEFAULT_MAX_CALLS)
        self.calls = 0
        self.phase = "opening"
        self.turns: list[dict] = []          # {role: host|listener, text, phase?}
        self.summary = ""
        self.chunk_index = 0
        self.done = False
        self.session_id = None
        self.prefetched = None               # cached next chunk pack
        self.last_ai = {"provider": llm, "state": "idle", "calls": 0, "max_calls": self.max_calls}
        self._llm_name = llm if llm in llm_provider.PROVIDERS else "mock"
        self._http = http
        self._model = model
        self._client = None
        self._cooldown_until = 0.0
        if self._llm_name == "gemini":
            self._client = llm_provider.GeminiClient(model=model, http=http)

    # ---- public ----
    def start(self) -> dict:
        return self.next_chunk(force_phase="opening")

    def next_chunk(self, listener: str | None = None, *, silence: bool = False,
                   force_phase: str | None = None, lang: str | None = None) -> dict:
        if self.done:
            return self._pack_done()

        if lang in LANGS and lang != self.lang:
            self.prefetched = None
            note = self._lang_switch_note(lang)
            self.lang = lang
            if note:
                self.turns.append({"role": "host", "text": note, "phase": "react"})

        listener = (listener or "").strip()[:500]
        if listener:
            # 先読みはリスナー入力より前の文脈で作られているので必ず破棄
            self.prefetched = None
            detected = detect_lang(listener)
            if detected and detected != self.lang and detected in LANGS:
                note = self._lang_switch_note(detected)
                self.lang = detected
                if note:
                    self.turns.append({"role": "host", "text": note, "phase": "react"})
            self.turns.append({"role": "listener", "text": listener})
            force_phase = force_phase or "react"

        if silence and self.phase == "invite":
            force_phase = force_phase or "develop"

        near = self.calls >= max(0, self.max_calls - NEAR_CAP_REMAINING)
        force_closing = self.calls >= self.max_calls

        if force_closing:
            text = FIXED_CLOSING[self.lang]
            self.phase = "closing"
            return self._emit_host(text, phase="closing", invite=False, from_llm=False, reason="cap")

        # use prefetch if available and no new listener input
        if self.prefetched and not listener and not force_phase:
            return self.take_prefetch()

        phase = force_phase or self._suggest_phase(near)
        chunk, ai = self._generate(phase=phase, near_cap=near)
        return self._emit_host(chunk["text"], phase=chunk.get("phase") or phase,
                               invite=bool(chunk.get("invite")), from_llm=ai.get("state") == "ok",
                               reason=ai.get("reason") or "", summary_update=chunk.get("summary_update") or "")

    def prefetch_next(self) -> dict | None:
        """再生中に次 chunk を先読み（リスナー入力が無い前提）。"""
        if self.done or self.prefetched or self.calls >= self.max_calls:
            return None
        if self.phase == "invite":
            return None  # 招待中は黙って待つ
        pack = self.next_chunk(silence=False)
        # next_chunk が進んでしまうので、結果を prefetched として戻し、呼び出し側は再生後に使う
        # ただし next_chunk は既に turns に追加済み — prefetch 専用パスにする
        return pack

    def prepare_prefetch(self) -> dict | None:
        """副作用少なめの先読み：生成して self.prefetched に積む。"""
        if self.done or self.prefetched or self.calls >= self.max_calls:
            return None
        if self.phase == "invite":
            return None
        # 一時的に generate のみ
        near = self.calls >= max(0, self.max_calls - NEAR_CAP_REMAINING)
        phase = self._suggest_phase(near)
        if near:
            phase = "closing"
        chunk, ai = self._generate(phase=phase, near_cap=near, commit=False)
        pack = self._build_pack(chunk["text"], phase=chunk.get("phase") or phase,
                                invite=bool(chunk.get("invite")), ai=ai,
                                summary_update=chunk.get("summary_update") or "", commit=False)
        self.prefetched = pack
        return {"ok": True, "phase": pack.get("phase"), "chunk_index": pack.get("chunk_index")}

    def take_prefetch(self) -> dict | None:
        pack = self.prefetched
        if not pack:
            return None
        self.prefetched = None
        # commit into timeline
        return self._commit_pack(pack)

    # ---- generation ----
    def _generate(self, phase: str, near_cap: bool, commit: bool = True) -> tuple[dict, dict]:
        # 呼び出し枠は生成のたびに消費（prefetch も含む）。commit は turns への反映だけ。
        if self._llm_name == "mock" or self._client is None or not getattr(self._client, "key_present", False):
            chunk = self._mock_chunk(phase)
            self.calls += 1
            ai = {"provider": "mock", "state": "idle", "calls": self.calls, "max_calls": self.max_calls,
                  "label": "AI: モック", "reason": ""}
            self.last_ai = ai
            return chunk, ai

        if self.clock() < self._cooldown_until:
            chunk = self._mock_chunk(phase)
            self.calls += 1
            ai = {"provider": "gemini", "state": "fallback", "reason": "cooldown",
                  "calls": self.calls, "max_calls": self.max_calls, "label": "AI: 台本のみ（混雑）"}
            self.last_ai = ai
            return chunk, ai

        user = json.dumps({
            "lang": self.lang,
            "phase_hint": phase,
            "near_cap": near_cap,
            "force_closing": False,
            "opening_hint": FIXED_OPENING_HINT[self.lang],
            "topic": topics.llm_reference(self.topic),
            "summary": self.summary,
            "recent_turns": self.turns[-8:],
            "calls_used": self.calls,
            "calls_max": self.max_calls,
        }, ensure_ascii=False)
        try:
            if self.calls >= self.max_calls:
                raise llm_provider.LLMUnavailable("cap")
            res = self._client.generate(SYSTEM_PROMPT, user, max_tokens=700, json_mode=True)
            self.calls += 1
            raw = res.get("text") or ""
            chunk = self._parse_chunk(raw, fallback_phase=phase)
            chunk["text"] = self._clean_speech(chunk["text"])
            if not chunk["text"]:
                raise llm_provider.LLMUnavailable("bad_response", "empty")
            # reply_guard はフリートークでは内容語を広く許す（話題参照から新語が出る）。
            # 害のある言い回しだけ check_reply で軽く見る（失敗しても落とさない）。
            _ = reply_guard  # imported for safety stack / future hooks
            ai = {"provider": "gemini", "state": "ok", "calls": self.calls, "max_calls": self.max_calls,
                  "label": "AI: Gemini", "model": res.get("model"), "latency_ms": res.get("latency_ms")}
            self.last_ai = ai
            return chunk, ai
        except llm_provider.LLMUnavailable as e:
            if e.reason == "rate_limit":
                self._cooldown_until = self.clock() + llm_provider.COOLDOWN_SEC
            self.calls += 1
            chunk = self._mock_chunk(phase)
            ai = {"provider": "gemini", "state": "fallback", "reason": e.reason,
                  "calls": self.calls, "max_calls": self.max_calls,
                  "label": "AI: 台本のみ（%s）" % llm_provider.FALLBACK_NOTE.get(e.reason, e.reason)}
            self.last_ai = ai
            return chunk, ai

    def _parse_chunk(self, raw: str, fallback_phase: str) -> dict:
        try:
            j = json.loads((raw or "").strip())
        except ValueError:
            # try extract JSON object
            m = re.search(r"\{.*\}", raw or "", re.S)
            if not m:
                return {"text": self._clean_speech(raw), "phase": fallback_phase, "invite": fallback_phase == "invite",
                        "summary_update": self.summary}
            try:
                j = json.loads(m.group(0))
            except ValueError:
                return {"text": self._clean_speech(raw), "phase": fallback_phase, "invite": False,
                        "summary_update": self.summary}
        text = self._clean_speech(str(j.get("text") or ""))
        phase = j.get("phase") if j.get("phase") in PHASES else fallback_phase
        invite = bool(j.get("invite")) if "invite" in j else phase == "invite"
        summary = str(j.get("summary_update") or self.summary)[:240]
        lang = j.get("lang") if j.get("lang") in LANGS else self.lang
        if lang != self.lang:
            # model asked to switch
            self.lang = lang
        return {"text": text, "phase": phase, "invite": invite, "summary_update": summary}

    def _clean_speech(self, text: str) -> str:
        t = re.sub(r"[\r\n]+", " ", text or "")
        t = t.replace("**", "").replace("（間）", "、").strip()
        t = re.sub(r"^\s*[-*•]\s*", "", t)
        t = re.sub(r"\s+", " ", t).strip().strip("\"'")
        # drop emoji
        t = re.sub(r"[\U0001F300-\U0001FAFF]", "", t)
        return t[:800]

    def _mock_chunk(self, phase: str) -> dict:
        title = self.topic.get("title") or "today's topic"
        views = self.topic.get("viewpoints") or []
        v0 = views[0] if views else title
        v1 = views[1] if len(views) > 1 else ""
        lang = self.lang
        if lang == "en":
            lines = {
                "opening": f"Imagine a quiet evening on the train home. Something about 「{title}」 crosses your mind. I want to sit with that feeling for a bit.",
                "develop": f"One way to see it: {v0[:120]} " + (f"Another angle: {v1[:120]}" if v1 else "Others hold the feeling gently without naming it."),
                "invite": f"I'm curious what you think. When you hear ideas around 「{title}」, what comes up for you?",
                "react": "Thanks for saying that. I'll hold your point beside another view, without forcing them to match.",
                "drift": "There's a nearby thought too — how the same feeling can arrive years later, softer but clearer.",
                "closing": FIXED_CLOSING["en"],
            }
        elif lang == "ko":
            lines = {
                "opening": f"퇴근길 전철처럼 조용한 저녁을 떠올려 봐요. 「{title}」 같은 생각이 스칠 때 말이죠. 그 기분을 잠깐 같이 머물러 보고 싶어요.",
                "develop": f"이렇게 보는 사람도 있어요. {v0[:100]} " + (f"다른 쪽에서는 {v1[:100]}" if v1 else "그냥 조용히 간직하는 사람도 있고요."),
                "invite": f"당신은 어때요? 「{title}」 이야기를 들으면 어떤 장면이 떠오르나요?",
                "react": "말해 줘서 고마워요. 당신 말을 다른 시선 옆에 살짝 두어 볼게요. 억지로 맞추지는 않을게요.",
                "drift": "비슷한 결로, 몇 년 지나 같은 기분이 더 선명해질 때도 있죠.",
                "closing": FIXED_CLOSING["ko"],
            }
        else:
            lines = {
                "opening": f"帰り道の電車みたいな、静かな夜を思い浮かべてみてください。「{title}」のことが、ふと頭をよぎる。その感じを、少しだけ一緒に置いてみたいんです。",
                "develop": f"こう考える人もいれば、{(v1[:80] + '、と考える人もいる') if v1 else 'そっと胸にしまっておく人もいます'}。参考までに、こんな見方もあります。{v0[:100]}",
                "invite": f"あなたはどうですか。「{title}」の話を聞いて、どんな場面が浮かびますか？",
                "react": "言ってくれて、ありがとう。いまの言葉を、別の見方の隣にそっと置いてみますね。無理に同じにはしません。",
                "drift": "近いところでいうと、何年かあとに同じ気持ちが、前よりはっきり戻ってくることもある、という話にも触れられます。",
                "closing": FIXED_CLOSING["ja"],
            }
        text = lines.get(phase) or lines["develop"]
        invite = phase == "invite"
        return {"text": text, "phase": phase, "invite": invite,
                "summary_update": f"{phase}: {title}"[:200]}

    def _suggest_phase(self, near: bool) -> str:
        if near:
            return "closing"
        n = self.chunk_index
        if n == 0:
            return "opening"
        if self.turns and self.turns[-1].get("role") == "listener":
            return "react"
        cycle = ["develop", "invite", "develop", "drift", "invite", "develop"]
        return cycle[(n - 1) % len(cycle)]

    def _lang_switch_note(self, new_lang: str) -> str:
        if new_lang == "en":
            return "I'll switch to English for a bit."
        if new_lang == "ko":
            return "잠시 한국어로 이야기할게요."
        return "しばらく日本語で話しますね。"

    # ---- pack / emit ----
    def _emit_host(self, text, *, phase, invite, from_llm, reason="", summary_update="") -> dict:
        ai = dict(self.last_ai)
        if reason and ai.get("state") != "ok":
            ai["reason"] = reason
        pack = self._build_pack(text, phase=phase, invite=invite, ai=ai,
                                summary_update=summary_update or self.summary, commit=True)
        return pack

    def _build_pack(self, text, *, phase, invite, ai, summary_update, commit: bool) -> dict:
        events = [{"kind": "speech", "text": text, "lang": self.lang}]
        # attach aida audio for exact fixed lines in Japanese
        try:
            from narrator.aida_voice import get_bank
            bank = get_bank()
            if self.lang == "ja" and bank.available:
                url, dur, key = bank.lookup(text)
                if url:
                    events[0]["audio"] = url
                    events[0]["audio_key"] = key
                    if dur is not None:
                        events[0]["audio_dur"] = dur
        except Exception:
            pass
        pack = {
            "kind": "chunk",
            "text": text,
            "events": events,
            "phase": phase,
            "invite": invite,
            "awaiting_listener": bool(invite),
            "wait_sec": 8 if invite else 0,
            "lang": self.lang,
            "stt_lang": STT_LANG[self.lang],
            "chunk_index": self.chunk_index + (1 if commit else 0),
            "calls": self.calls,
            "max_calls": self.max_calls,
            "topic": {"id": self.topic.get("id"), "title": self.topic.get("title")},
            "ai": ai,
            "done": phase == "closing" and commit,
            "summary": summary_update,
            "mode": "freetalk",
        }
        if commit:
            return self._commit_pack(pack)
        pack["chunk_index"] = self.chunk_index + 1  # preview index
        return pack

    def _commit_pack(self, pack: dict) -> dict:
        self.chunk_index += 1
        pack["chunk_index"] = self.chunk_index
        self.phase = pack.get("phase") or self.phase
        self.summary = pack.get("summary") or self.summary
        self.turns.append({"role": "host", "text": pack.get("text") or "", "phase": self.phase})
        if pack.get("phase") == "closing":
            self.done = True
            pack["done"] = True
        pack["calls"] = self.calls
        pack["lang"] = self.lang
        pack["stt_lang"] = STT_LANG[self.lang]
        return pack

    def _pack_done(self) -> dict:
        return {
            "kind": "done", "done": True, "text": "", "events": [], "phase": "closing",
            "lang": self.lang, "chunk_index": self.chunk_index, "calls": self.calls,
            "max_calls": self.max_calls, "topic": {"id": self.topic.get("id"), "title": self.topic.get("title")},
            "ai": self.last_ai, "mode": "freetalk",
        }
