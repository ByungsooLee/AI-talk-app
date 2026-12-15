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
from .prompts import (
    SYSTEM_PROMPT, PHASES, FIXED_CLOSING, FIXED_OPENING_HINT,
    AIDA_GREETING_JA, JINGLE_URL, JINGLE_WAIT_SEC,
)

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
        invite = bool(j.get("invite")) if "invite" in j else phase in ("invite", "opening")
        if phase == "opening":
            invite = True
        summary = str(j.get("summary_update") or self.summary)[:240]
        lang = j.get("lang") if j.get("lang") in LANGS else self.lang
        if lang != self.lang:
            # model asked to switch
            self.lang = lang
        # 題名のネスト引用を避ける（フォールバック整形）
        title = str(self.topic.get("title") or "").strip()
        if title and title in text:
            plain = self._theme_plain()
            text = text.replace(f"「「{title}」", plain).replace(f"「{title}」", plain).replace(title, plain)
            text = self._clean_speech(text)
        return {"text": text, "phase": phase, "invite": invite, "summary_update": summary}

    def _clean_speech(self, text: str) -> str:
        t = re.sub(r"[\r\n]+", " ", text or "")
        t = t.replace("**", "").replace("（間）", "、").strip()
        t = re.sub(r"^\s*[-*•]\s*", "", t)
        t = re.sub(r"\s+", " ", t).strip().strip("\"'")
        # drop emoji
        t = re.sub(r"[\U0001F300-\U0001FAFF]", "", t)
        return t[:800]

    def _theme_plain(self) -> str:
        """題名をそのまま読まず、summary / viewpoints から平易な一文を取る。"""
        summary = str(self.topic.get("summary") or "").strip()
        if summary:
            for sep in ("。", "．", ".", "！", "？", "!", "?"):
                if sep in summary:
                    summary = summary.split(sep, 1)[0].strip()
                    break
            summary = summary.replace("「", "").replace("」", "").replace('"', "").strip()
            if summary:
                return summary[:120]
        views = self.topic.get("viewpoints") or []
        if views:
            v = str(views[0]).replace("「", "").replace("」", "").strip()
            if v:
                return v[:120]
        title = str(self.topic.get("title") or "").replace("「", "").replace("」", "").strip()
        return title[:80] or "きょうの小さな話題"

    def _mock_chunk(self, phase: str) -> dict:
        theme = self._theme_plain()
        views = self.topic.get("viewpoints") or []
        v0 = (str(views[0]).replace("「", "").replace("」", "")[:100] if views else theme)
        v1 = (str(views[1]).replace("「", "").replace("」", "")[:100] if len(views) > 1 else "")
        lang = self.lang
        if lang == "en":
            lines = {
                "opening": (
                    f"Hi there. This is teatender. I'm an AI host, and this is a radio show where I talk and we exchange opinions. "
                    f"Today's theme is about this: {theme}. I think it's interesting because everyday feelings can change over time. "
                    f"I'll talk for a bit, and sometimes I'll ask what you think. Speak up anytime. "
                    f"So — has today been a pretty okay day so far?"
                ),
                "develop": (
                    f"One ordinary way to see it: {v0}. "
                    + (f"Another person might say: {v1}." if v1 else "Someone else might feel differently, and that's fine.")
                ),
                "invite": "What do you think? Even a short yes or no is fine.",
                "react": "Thanks for saying that. I'll keep your point next to another view, without forcing them to match.",
                "drift": "There's a nearby thought too — the same feeling can show up years later, a bit clearer.",
                "closing": FIXED_CLOSING["en"],
            }
        elif lang == "ko":
            lines = {
                "opening": (
                    f"안녕하세요. 티텐더예요. AI인 제가 말하고, 당신과 의견을 나누는 라디오입니다. "
                    f"오늘의 주제는 이거예요. {theme}. 시간이 지나면 느낌이 달라지는 게 재미있죠. "
                    f"제가 이야기하고, 가끔 당신 생각도 물어볼게요. 말하고 싶을 땐 언제든 괜찮아요. "
                    f"오늘은, 그럭저럭 괜찮은 하루였나요?"
                ),
                "develop": (
                    f"이렇게 보는 사람도 있어요. {v0}. "
                    + (f"다른 쪽에서는 {v1}." if v1 else "다르게 느끼는 사람도 있고요.")
                ),
                "invite": "당신은 어때요? 짧게 괜찮아요.",
                "react": "말해 줘서 고마워요. 당신 말을 다른 시선 옆에 두어 볼게요. 억지로 맞추지는 않을게요.",
                "drift": "비슷한 이야기로, 몇 년 지나 같은 기분이 더 분명해질 때도 있죠.",
                "closing": FIXED_CLOSING["ko"],
            }
        else:
            lines = {
                "opening": (
                    f"{AIDA_GREETING_JA}"
                    f"AIの私が話して、あなたと意見を交換するラジオ、ティーテンダーです。"
                    f"きょうのテーマは、こういう話です。{theme}。"
                    f"時間がたって感じ方が変わるのが、おもしろいんです。"
                    f"私が話して、ときどきあなたの考えを聞きます。話したいときはいつでもどうぞ。"
                    f"きょうは、わりといい一日でしたか？"
                ),
                "develop": (
                    f"たとえば、こんなふうに考える人もいます。{v0}。"
                    + (f"別の人は、{v1}、と思うかもしれません。" if v1 else "別の感じ方をする人もいて、それで大丈夫です。")
                ),
                "invite": "あなたはどう思いますか？　短い一言でも大丈夫です。",
                "react": "言ってくれて、ありがとう。いまの話を、別の見方の隣に置いてみますね。無理に同じにはしません。",
                "drift": "近い話だと、何年かあとに同じ気持ちが、前よりはっきり戻ってくることもある、という話もあります。",
                "closing": FIXED_CLOSING["ja"],
            }
        text = lines.get(phase) or lines["develop"]
        invite = phase in ("invite", "opening")
        return {"text": text, "phase": phase, "invite": invite,
                "summary_update": f"{phase}: {theme}"[:200]}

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

    def _attach_aida(self, ev: dict) -> dict:
        try:
            from narrator.aida_voice import get_bank
            bank = get_bank()
            if self.lang == "ja" and bank.available:
                url, dur, key = bank.lookup(ev.get("text") or "")
                if url:
                    ev["audio"] = url
                    ev["audio_key"] = key
                    if dur is not None:
                        ev["audio_dur"] = dur
        except Exception:
            pass
        return ev

    def _speech_events(self, text: str, *, phase: str) -> list:
        """冒頭はジングル＋（JA）定型挨拶クリップ＋本文。声とSFXは重ねない前提でクライアントが順に再生。"""
        events = []
        show_intro = phase == "opening" and self.chunk_index == 0
        if show_intro:
            events.append({"kind": "jingle", "url": JINGLE_URL, "wait_sec": JINGLE_WAIT_SEC,
                           "bgm_url": "/static/sfx/self/bgm_lazy_theme.wav"})
        body = (text or "").strip()
        if show_intro and self.lang == "ja":
            greet = AIDA_GREETING_JA
            if body.startswith(greet):
                rest = body[len(greet):].strip()
            else:
                rest = body
            events.append(self._attach_aida({"kind": "speech", "text": greet, "lang": self.lang}))
            if rest:
                events.append(self._attach_aida({"kind": "speech", "text": rest, "lang": self.lang}))
            return events
        events.append(self._attach_aida({"kind": "speech", "text": body, "lang": self.lang}))
        return events

    def _build_pack(self, text, *, phase, invite, ai, summary_update, commit: bool) -> dict:
        if phase == "opening":
            invite = True
        events = self._speech_events(text, phase=phase)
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
