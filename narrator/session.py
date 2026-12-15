"""語りモードのセッション：台本を1行ずつ進め、リスナーの割り込みを受けて、台本に戻る。

役割分担（既存パイプラインの役を流用）：
  topic_keeper … ランダウン・ポインタ、割り込みの判定（質問／台本内／脱線）、「あとで拾う話」、戻りの言い回し
  advancer     … narrator_advancer。割り込みへの短い反応を複数案つくる（台本の本文は台本の書き手＝advancer系が事前に作る想定）
  sound_director … 動的効果音（play_sfx / タグ照合）。商用曲は流さない
  judge        … 反応・戻りの一言を禁止パターンで検査して選ぶ（banned.py）＋キュー制限（cue_guard）
  closer       … 締めで、預かった脱線を1つだけ回収する
  memory/taste … 好みプロファイル（個人情報なし）。曲は MusicProvider が候補を出すだけで、再生しない
  音の再生      … CueEngine + バックエンド（モック or ローカルファイル）
"""
import re

import radio
from pipeline.agents.closer import Closer
from pipeline.agents.cue_guard import CueGuard
from pipeline.agents.judge import Judge
from pipeline.agents.narrator_advancer import NarratorAdvancer
from pipeline.agents.sound_director import SoundDirector
from pipeline.agents.topic_keeper import TopicKeeper, SENSITIVE_RE, QUESTION_RE, terms_of
from pipeline.llm import MockLLM

from .cues import CPM, CueEngine, MockBackend
from .music import MockMusicProvider, MOODS
from .script import Item, Line, load_script, parse
from .sound_library import SoundLibrary
from .sfx_catalog import SfxCatalog  # noqa: F401
from .taste import TasteBuilder, TasteProfile
from .topic_match import topic_match

MAX_INTERRUPT_CHARS = 120
LISTENER_CPS = 6.0            # リスナーの発話の推定：1秒あたり6字
END_WORDS = ("終わり", "おわり", "もういい", "締めて")
# JSON台本で、区切りの途中に割り込まれ、mid_return_line が無いときの中立な戻り（区切りの締めの return_line は使わない）
NEUTRAL_MID_RETURNS = ("では、続きです。", "それでは、続けますね。", "話を戻しますね。")
# LLM が使えないとき（429・5xx・タイムアウト・キー無し・上限）の「台本のみ」の返事：中立なあいづち（＋従来どおり戻りの一言）
NEUTRAL_ACKS = ("はい、聞こえています。", "はい、受け取りました。", "ありがとうございます、聞こえています。")
SAFE_FALLBACK = {"tangent": "はい、聞こえてます。（間）その話は、あとで拾いますね。", "default": "はい、聞こえてます。（間）受け取りました。"}


def _mood_for(seg):
    text = seg.title + "".join(l.text for l in seg.lines)
    if seg.kind == "closing":
        return "calm"
    if re.search(r"朝|スヌーズ|目覚まし", text):
        return "morning"
    if re.search(r"夜|冷蔵庫", text):
        return "night"
    return "calm"


class NarratorSession:
    mode = "mock"
    weather = news = film = None

    def __init__(self, script, llm=None, backend=None, profile=None, music=None, cpm=CPM, seed="narrator",
                 include_control=True, pickup_wait=6, sound_library=None, sfx_catalog=None, theme_jingle=False,
                 intro_lines=None, intro_after_first=None, aida=None, reply_mode="prepared"):
        if isinstance(script, str):
            script = parse(script) if "\n" in script else load_script(script)
        self.script = script
        self.llm = llm or MockLLM()
        if self.llm.is_live:
            raise RuntimeError("語りモードはモック専用です（実APIは呼びません）")
        from .aida_voice import get_bank
        self.aida = aida if aida is not None else get_bank()
        self.reply_mode = "llm" if reply_mode == "llm" else "prepared"
        self._recent_reply_keys = []
        self._recent_silence_keys = []
        self.engine = CueEngine(backend or MockBackend(), cpm, aida=self.aida if self.aida.available else None)
        self.taste = TasteBuilder(TasteProfile())
        if profile:
            # 旧 API 互換：dict プロファイルを好みに流し込む
            self.taste.profile.languages = list(profile.get("languages") or ["ja", "en", "ko"])
            self.taste.profile.likes = list(profile.get("likes") or [])
            if profile.get("mood") in MOODS:
                self.taste.profile.mood = profile["mood"]
        self.profile = self.taste.profile.to_music_profile()
        self.music = music or MockMusicProvider()
        self.seed, self.pickup_wait = seed, pickup_wait
        self.library = sound_library or SoundLibrary()
        self.theme_jingle = bool(theme_jingle)       # True なら番組の頭・締めの音をテーマジングル（catalog.theme_jingle）に差し替える
        self.sfx_catalog = sfx_catalog          # SfxCatalog（アプリ内で鳴らす自作音のカタログ）。None なら従来どおり
        self._sound_n = 0
        self.scenes = None                      # シーン選曲（SceneDirector）。カタログが scene_mode のときだけ
        if sfx_catalog is not None and getattr(sfx_catalog, "scene_mode", False):
            from .scenes import SceneDirector
            self.scenes = SceneDirector(sfx_catalog, script)
            if hasattr(self.engine.backend, "director"):
                self.engine.backend.director = self.scenes
        self.sound_director = SoundDirector(self.llm, self.library)
        self.cue_guard = CueGuard()
        self.keeper = TopicKeeper(self.llm)
        self.keeper.init(script.title, "share")
        self.keeper.destination = "ネタを順に語りきって、締めでひとつ回収して終わること"
        self.judge, self.closer = Judge(self.llm), Closer(self.llm)
        self.advancer = NarratorAdvancer(self.llm, include_control)
        self.llm.drain()
        self.script_terms = sorted({t for ln in script.lines for t in terms_of(ln.text)} | {t for sg in script.segments for t in terms_of(sg.title)})
        self.script_text = " ".join([sg.title for sg in script.segments] + [l.text for l in script.lines])
        self.pos = 0
        self.pickups_used = {}
        self.awaiting_pickup = False
        self.current_bgm = None
        self.callback_done = False
        self.finished = False
        self.interrupts, self.log, self.used_returns = [], [], []
        self.last_plan = None
        self.totals = {"turns": 0, "requests": 0, "tin": 0, "tout": 0}
        self.history = []
        self.last_dynamic_sfx = []
        self.session_id = ""
        self.reactor = None            # llm_provider.Reactor（None/mock なら従来のルールベースの返事）
        self.script_id = getattr(script, "source_id", "") or ""
        self.seg_log = []              # 区切りごとの時間ログ（再生数分析用）
        self._seg_open = None
        import time as _time
        self._clock = _time.time
        self.started_at = self._clock()
        # 試す用の設定（オープニングの型・冒頭の名乗り）：台本は変えず、最初の行の前／後に、決まった一言だけを足す
        self.intro_lines = [t for t in (intro_lines or []) if t]
        self.intro_after_first = [t for t in (intro_after_first or []) if t]
        self._intro_stage = 0          # 0=まだ / 1=前の一言は済み（後の一言待ち） / 2=済み
        self.held = None               # 会話中（台本に戻る前）の状態。resume() で戻りの一言を言って台本へ

    # ---- ポインタ ----
    def pointer(self, pos=None):
        pos = self.pos if pos is None else pos
        if pos >= len(self.script.lines) or pos < 0:
            return {"pos": pos, "segment": None, "line_in_segment": None, "done": True}
        ln = self.script.lines[pos]
        seg = self.script.segments[ln.seg]
        return {"pos": pos, "segment": seg.title, "segment_index": seg.index, "seg_id": seg.seg_id,
                "line_in_segment": seg.lines.index(ln), "done": False}

    @property
    def parked(self):
        return self.keeper.parked

    # ---- 公開API ----
    def opening(self):
        from speech import BrowserSTTHint, BrowserTTSHint
        return self._pack("start", [], extra={
            "outline": self.script.outline(), "title": self.script.title,
            "autoplay_music": False,
            "speech": {"stt": BrowserSTTHint().to_dict(), "tts": BrowserTTSHint().to_dict()},
            "intro_note": "基本は一人でしゃべります。気が向いたらいつでも話しかけてください。",
        })

    def step(self):
        """次の1行を話す。直前がピックアップ行で、リスナーが何も言わなかったなら、沈黙として次へ進む。"""
        resume_evs = self._resume_events() if self.held else []
        if self.awaiting_pickup:
            self.silence()
        lines = self.script.lines
        while self.pos < len(lines) and lines[self.pos].skipped:
            self.pos += 1
        if self.pos >= len(lines):
            return self._finish()
        ln = lines[self.pos]
        if self._should_callback(ln):
            return self._callback()
        if ln.pickup and self.pickups_used.get(ln.seg, 0) >= 1:     # 念のための実行時の上限チェック
            self.pos += 1
            return self.step()
        pre = self._enter_segment(ln.seg)         # 区切りが変わったときの自動の音（番組開始・場面転換・締め／BGMのフェード）
        intro_pre, intro_post = [], []
        if self._intro_stage == 0:
            for t in self.intro_lines:
                intro_pre.append(self.engine.speak(t, line=ln.idx, seg=ln.seg, who="host", intro=True))
            if self.intro_lines:
                intro_pre.append(self.engine.emit("pause", 0.5, line=ln.idx, seg=ln.seg))
            self._intro_stage = 1
            first_line = True
        else:
            first_line = False
        items = self._expand(ln)
        events = self.engine.deliver(items, line=ln.idx, seg=ln.seg)
        if first_line:
            for t in self.intro_after_first:
                intro_post.append(self.engine.speak(t, line=ln.idx, seg=ln.seg, who="host", intro=True))
            self._intro_stage = 2
        events = intro_pre + events + intro_post
        if ln.pickup:
            self.pickups_used[ln.seg] = self.pickups_used.get(ln.seg, 0) + 1
            self.awaiting_pickup = True
        self._track_bgm(events)
        self._log_sounds(self._seg_open, pre + events)
        events = resume_evs + pre + events
        idx = ln.idx
        self.pos += 1
        shown = " ".join([e["text"] for e in events if e.get("intro") and e in intro_pre] + [ln.display] + [e["text"] for e in intro_post])
        res = self._pack("line", events, shown, extra={"line": idx, "spoken": self.pointer(idx),
                                                            "awaiting_listener": ln.pickup,
                                                            "wait_sec": self.pickup_wait if ln.pickup else 0,
                                                            "pickup": ln.pickup})
        self.log.append({"type": "line", "line": idx})
        return res

    def silence(self):
        """ピックアップ行のあと、リスナーが黙っていた。何も足さずに次へ。"""
        self.awaiting_pickup = False
        ev = self.engine.emit("note", 0.0, text="リスナーは沈黙 → そのまま次へ")
        self.log.append({"type": "silence", "pos": self.pos})
        return ev

    def reply(self, raw):
        """app.py 用：文字があれば割り込み、空なら沈黙として次へ。"""
        raw = (raw or "").strip()
        return self.interrupt(raw) if raw else self.step()

    def end(self):
        return self.interrupt("終わり")

    def play_all(self):
        out = []
        while True:
            r = self.step()
            out.append(r)
            if r["kind"] == "done":
                return out

    # ---- 割り込み ----
    def interrupt(self, text, hold=False, cut_line=None):
        """リスナーの割り込み。
        hold=True  : 返事だけ言って、台本には戻らない（会話を続ける）。戻りの一言は最初の割り込みで決めて取っておき、resume() で言う。
        cut_line   : AIが言い終わる前に割り込まれた行の番号。直前に話した行なら、台本に戻ったときにその行から言い直す。"""
        text = re.sub(r"\s+", " ", (text or "")).strip()[:MAX_INTERRUPT_CHARS]
        if not text:
            return self.resume() if self.held else self.step()
        rewound = False
        if self.held is None and isinstance(cut_line, int) and not isinstance(cut_line, bool) and cut_line == self.pos - 1 and cut_line >= 0:
            cl = self.script.lines[cut_line]
            if cl.is_speech and not cl.pickup and not cl.skipped:
                self.pos, rewound = cut_line, True       # 言いかけの行は、戻ったあとに言い直す
        self.llm.drain()
        # 好みプロファイル更新（個人情報は TasteBuilder 側で除外。「覚えないで」対応）
        self.taste.observe(text)
        self.profile = self.taste.profile.to_music_profile()
        at_pickup, self.awaiting_pickup = self.awaiting_pickup, False
        n = len(self.interrupts)
        pos0 = self.pos
        done = pos0 >= len(self.script.lines)
        ln = None if done else self.script.lines[pos0]
        # 区切り：セグメントの頭で割り込まれたら次の話の入り方、途中なら今のセグメントへの戻り方
        seg = self.script.segments[ln.seg if ln else -1]
        prev_seg = self.script.segments[self.script.lines[pos0 - 1].seg] if pos0 > 0 else seg
        boundary = bool(ln and ln.first_in_seg and pos0 > 0)
        cur_seg = prev_seg if boundary else seg
        if rewound:                          # 言い直す行の区切りの「途中」に戻る扱い
            boundary, cur_seg = False, seg
        held = self.held
        if held is not None:                 # 会話の続き：最初の割り込みの場所・区切りのまま
            at_pickup, boundary, cur_seg, seg = held["at_pickup"], held["boundary"], held["cur_seg"], held["seg"]
        self.engine.emit("listener", max(1.5, len(text) / LISTENER_CPS), text=text, line=pos0)
        duck = self.current_bgm
        if duck:
            self.engine.emit("bgm", 0.0, label=duck, action="duck")
        seed = f"{self.seed}|{n}|{text}"
        word = self._label(text)
        # 1) 終了・不適切・質問/脱線の判定（topic_keeper）
        if any(text.startswith(w) or text == w for w in END_WORDS):
            cls, info = "end", {"drift": False, "question": False, "reason": "終了の合図"}
        elif SENSITIVE_RE.search(text):
            cls, info = "declined", {"drift": False, "question": False, "reason": "中傷や強い言葉は拾わない"}
        else:
            seg_terms = sorted({t for l in cur_seg.lines for t in terms_of(l.text)} | set(terms_of(cur_seg.title)))
            info = self.keeper.classify_interrupt(text, cur_seg.title, seg_terms, self.script_terms)
            if info["cls"] == "tangent":
                hit = topic_match(text, self.script_text)       # 完全一致でなくても、台本の話題（歌・年齢など）に触れていれば脱線にしない
                if hit:
                    info = dict(info, cls="on_topic", drift=False, reason="台本の話題「" + hit + "」に触れている")
            cls = info["cls"]
            if info.get("question"):
                cls_key = "question"
            elif at_pickup:
                # 問いかけへの直接の答えは「脱線」扱いしない（預からない）
                cls_key = "pickup_reply"
                info["drift"] = False
                info["reason"] = "問いかけへの答え"
            else:
                cls_key = cls
            info["class_key"] = cls_key
            cls = cls_key
        # 1b) LLM（gemini / xai）：返事の方式が llm のときだけ。用意した返事モードでは呼ばない（無料枠・課金ゼロ）
        ai, ai_reply = None, None
        ai_sfx, ai_has_sfx = None, False
        prepared = self.reply_mode == "prepared" and self.aida and self.aida.available
        llm_on = (not prepared) and self.reactor is not None and self.reactor.provider != "mock" and cls not in ("end", "declined")
        if llm_on:
            ctx = self._llm_context(text, cur_seg, pos0, at_pickup)
            if held is not None and held["turns"]:
                ctx["conversation_so_far"] = held["turns"][-4:]
            decision, ai = self.reactor.react(ctx)
            if decision:
                cls, info = self._apply_llm_class(decision["class"], info, at_pickup)
                ai_reply = decision["reply"]
                ai_sfx, ai_has_sfx = decision.get("sfx"), "sfx" in decision
                if ai_reply and not self.judge.vet(ai_reply, [word])["ok"]:      # 既存の禁止パターンにかかる返事は使わない
                    ai_reply, ai = None, self.reactor.mark_rejected("rejected")
                    ai["class"] = decision["class"]
        # 2) 反応（advancer の複数案 → judge が禁止パターンで検査して選ぶ）
        quoted = [word]
        if cls == "end":
            cands = self.advancer.candidates({"class": "end", "word": word, "topic": cur_seg.topic, "text": text, "seed": seed})
        elif cls == "declined":
            cands = self.advancer.candidates({"class": "declined", "word": "", "topic": cur_seg.topic, "text": "", "seed": seed})
            quoted = []
        else:
            cands = self.advancer.candidates({"class": cls, "word": word, "topic": cur_seg.topic, "text": text, "seed": seed})
        pr = self.judge.pick_reaction(cands, quoted, self.last_plan,
                                      SAFE_FALLBACK["tangent" if cls == "tangent" else "default"])
        reaction = pr["pick"]["text"]
        self.last_plan = pr["pick"]["plan"]
        # 2a) 用意した返事 / LLM の返事。台本・戻りの一言は変えない
        if prepared and cls not in ("end", "declined"):
            t, key = self.aida.pick_pool(self.aida.reply_pool, self._recent_reply_keys[-3:], radio.stable_rng("aida_reply", seed))
            if t:
                reaction = t
                self._recent_reply_keys.append(key)
                if len(self._recent_reply_keys) > 12:
                    self._recent_reply_keys = self._recent_reply_keys[-12:]
                ai = {"provider": "prepared", "label": "用意した返事", "state": "ok", "reply_source": "pool"}
        elif llm_on:
            reaction = ai_reply or (reaction if cls == "end" else radio.stable_rng("neutral_ack", seed).choice(NEUTRAL_ACKS))
        # 2b) sound_director：動的 SFX（play_sfx / タグ照合）→ cue_guard でレート制限
        mood = self.taste.profile.mood or _mood_for(cur_seg)
        topic_blob = f"{cur_seg.title} {text} {reaction}"
        enriched = self.sound_director.enrich_reaction(
            reaction, listener_text=text, segment_title=cur_seg.title, mood=mood, seed=seed)
        reaction = enriched.get("host_text") or reaction
        sfx_info = None
        cues = enriched.get("cues") or []
        if self.sfx_catalog:
            # カタログがあるときは、反応の音はカタログだけから（AIの sfx は「反応」ショートリストのIDだけ有効）
            sid, how = self.sfx_catalog.resolve_reaction(ai_sfx, cls, from_ai=ai_has_sfx)
            ent = self.sfx_catalog.by_id.get(sid) if sid else None
            cues = [self.sfx_catalog.play_dict(ent, "reaction", 0.5)] if ent else []
            sfx_info = {"id": sid, "how": how, "ai_raw": (str(ai_sfx)[:40] if ai_has_sfx and ai_sfx is not None else None)}
        guard = self.cue_guard.allow(now_t=self.engine.t, topic_text=topic_blob, cues=cues)
        if sfx_info and sfx_info["id"] and not guard["allowed"]:
            sfx_info["blocked"] = guard.get("reason")
        dynamic_sfx = guard["allowed"]
        self.last_dynamic_sfx = dynamic_sfx
        # 3) 預かり（脱線は捨てずに「あとで拾う話」へ）
        parked = False
        if cls not in ("end", "declined") and info.get("drift"):
            self.keeper.park(word, text, cur_seg.title)
            parked = True
        # 4) 台本への戻り
        if cls == "end":
            self.pos = next((l.idx for l in self.script.lines if self.script.segments[l.seg].kind == "closing"), len(self.script.lines))
            kind, topic = "closing", "締め"
        elif done:
            kind, topic = "closing", "締め"
        elif boundary:
            kind, topic = "next", seg.topic
        elif seg.kind == "opening":
            kind, topic = "opening", seg.topic
        elif seg.kind == "closing":
            kind, topic = "closing", seg.topic
        else:
            kind, topic = "mid", seg.topic
        if held is not None and cls != "end":
            bridge, return_source = held["bridge"], held["return_source"]
        else:
            bridge = self.keeper.return_phrase(kind, topic, self.used_returns, seed)
            return_source = "builtin"
        if held is not None and cls != "end":
            pass
        elif cur_seg.seg_id and kind != "closing" and cls != "end":
            # JSON台本：問いかけ（区切りの最後）への返事 → return_line、途中 → mid_return_line、無ければ中立な一言
            if at_pickup and boundary and cur_seg.return_line:
                bridge, return_source = cur_seg.return_line, "return_line"
            elif not boundary and cur_seg.mid_return_line:
                bridge, return_source = cur_seg.mid_return_line, "mid_return_line"
            elif not boundary:
                fresh = [t for t in NEUTRAL_MID_RETURNS if t not in self.used_returns] or list(NEUTRAL_MID_RETURNS)
                bridge, return_source = radio.stable_rng("neutral_mid", seed).choice(fresh), "neutral"
        bv = self.judge.vet(bridge)
        if not bv["ok"] or not bridge:
            bridge, return_source = "では、続けますね。", "fallback"
        hold = bool(hold) and cls != "end"
        if held is None or cls == "end":
            self.used_returns.append(bridge)
        combined = reaction + "（間）" + bridge
        if not self.judge.vet(combined, quoted)["ok"]:      # 反応＋戻りを合わせても質問は1つまで
            reaction = SAFE_FALLBACK["default"]
            combined = reaction + "（間）" + bridge
        if hold:
            combined = reaction
        # 5) 時間軸に並べる（動的SFX → 反応 → 戻り。BGMは一旦小さく → 戻したら元に）
        evs = []
        for cue in dynamic_sfx:
            evs.append(self.engine.emit(
                "sfx", cue.get("duration_sec") or 1.2,
                label=cue.get("label") or "", file=cue.get("file"), url=cue.get("url"),
                intensity=cue.get("intensity"), source=("sound_director" if not cue.get("sfx_id") else cue.get("source") or "reaction"),
                line=pos0, seg=cur_seg.index, **({"sfx_id": cue["sfx_id"]} if cue.get("sfx_id") else {})))
        for k, part in enumerate(p for p in reaction.split("（間）") if p.strip()):
            if k:
                evs.append(self.engine.emit("pause", 0.6))       # 「（間）」は文字で出さず、間（ポーズ）にする
            evs.append(self.engine.speak(part.strip(), line=pos0, seg=cur_seg.index, who="host"))
        if hold:
            if held is None:
                held = {"bridge": bridge, "return_source": return_source, "at_pickup": at_pickup, "boundary": boundary,
                        "cur_seg": cur_seg, "seg": seg, "pos0": pos0, "duck": duck, "turns": [], "rewound": rewound}
            held["turns"].append({"listener": text, "host": reaction})
            self.held = held
        else:
            self.held = None
            evs.append(self.engine.emit("pause", 0.8))
            evs.append(self.engine.emit("return", 0.0, text=f"台本へ戻る → 行#{self.pos}から再開", line=self.pos))
            evs.append(self.engine.speak(bridge, line=pos0, seg=cur_seg.index, who="host", bridge=True, return_source=return_source))
            if duck:
                self.engine.emit("bgm", 0.0, label=duck, action="restore")
        resume = None if self.pos >= len(self.script.lines) else self.script.lines[self.pos]
        rec = {"n": n + 1, "at": pos0, "text": text, "class": cls, "reason": info.get("reason", ""), "word": word,
               "parked": parked, "reaction": reaction, "bridge": bridge, "plan": self.last_plan,
               "rejected": pr["rejected"], "resume_pos": self.pos,
               "resume_line": resume.display[:40] if resume else None, "segment": cur_seg.title,
               "at_pickup": at_pickup, "return_source": return_source, "seg_id": cur_seg.seg_id, "ai": ai,
               "ai_class": (ai or {}).get("class") if ai else None,
               "dynamic_sfx": [{"label": c.get("label"), "url": c.get("url"), "sfx_id": c.get("sfx_id")} for c in dynamic_sfx],
               "sfx": sfx_info,
               "cue_rejected": guard.get("rejected") or [],
               "held": hold, "rewound": rewound, "conversation_turn": len(held["turns"]) if hold else 0}
        self.interrupts.append(rec)
        seg_entry = self._log_interrupt(cur_seg, rec, count_return=not hold)
        self._log_sounds(seg_entry, [e for e in evs if e.get("sfx_id")])
        self.log.append({"type": "interrupt", **{k: rec[k] for k in ("at", "class", "parked", "resume_pos")}})
        return self._pack("interrupt", evs, combined, extra={
            "interrupt": rec, "ai": ai, "spoken": self.pointer(pos0 - 1 if pos0 > 0 else 0),
            "parked_list": [p["word"] for p in self.parked],
            "taste": self.taste.profile.to_dict(),
            "dynamic_sfx": rec["dynamic_sfx"],
            "autoplay_music": False,
        })

    def _resume_events(self):
        """会話を終えて台本へ戻る：取っておいた戻りの一言（mid_return_line / return_line / 中立）を言う。"""
        h, self.held = self.held, None
        if not h:
            return []
        evs = [self.engine.emit("pause", 0.6),
               self.engine.emit("return", 0.0, text=f"台本へ戻る → 行#{self.pos}から再開", line=self.pos),
               self.engine.speak(h["bridge"], line=h["pos0"], seg=h["cur_seg"].index, who="host", bridge=True,
                                 return_source=h["return_source"])]
        if h["duck"]:
            evs.append(self.engine.emit("bgm", 0.0, label=h["duck"], action="restore"))
        e = next((x for x in reversed(self.seg_log) if x["index"] == h["cur_seg"].index), None)
        if e is not None:
            e["returns"].append({"source": h["return_source"], "text": h["bridge"], "class": "conversation",
                                 "at_line": h["pos0"], "at_sec": round(self.engine.t, 2), "turns": len(h["turns"])})
        self.log.append({"type": "resume", "pos": self.pos, "turns": len(h["turns"])})
        return evs

    def next_speech_texts(self):
        """次に話す行の本文（画面側が声を先に作っておくため）。"""
        lines = self.script.lines
        i = self.pos
        while i < len(lines) and lines[i].skipped:
            i += 1
        if i >= len(lines):
            return []
        return [it.text for it in lines[i].items if it.type == "speech" and it.text][:3]

    def next_speech_prefetch(self):
        """prefetch 用: [{text, audio?}, ...]。"""
        out = []
        for t in self.next_speech_texts():
            item = {"text": t}
            if self.engine.aida:
                url, dur, _k = self.engine.aida.lookup(t)
                if url:
                    item["audio"] = url
                    if dur is not None:
                        item["audio_dur"] = dur
            out.append(item)
        return out

    def silence_line(self):
        """問いかけ待ちで沈黙したとき。用意した返事モードなら silence_pool の一文を返す。"""
        self.awaiting_pickup = False
        if self.reply_mode != "prepared" or not (self.aida and self.aida.available and self.aida.silence_pool):
            return self._pack("silence", [], "", extra={"silenced": True, "reply_mode": self.reply_mode})
        t, key = self.aida.pick_pool(
            self.aida.silence_pool, self._recent_silence_keys[-3:],
            radio.stable_rng("aida_silence", self.seed, str(self.pos)))
        if not t:
            return self._pack("silence", [], "", extra={"silenced": True, "reply_mode": self.reply_mode})
        self._recent_silence_keys.append(key)
        if len(self._recent_silence_keys) > 8:
            self._recent_silence_keys = self._recent_silence_keys[-8:]
        ev = self.engine.speak(t, who="host", silence=True)
        return self._pack("silence", [ev], t, extra={"silenced": True, "reply_mode": self.reply_mode})

    def resume(self):
        """会話（hold）を終えて、戻りの一言だけを返す。台本の次の行は step() で。"""
        h = self.held
        evs = self._resume_events()
        resume = None if self.pos >= len(self.script.lines) else self.script.lines[self.pos]
        return self._pack("resume", evs, h["bridge"] if h else "", extra={
            "resumed": bool(h), "return_source": h["return_source"] if h else None,
            "resume_pos": self.pos, "resume_line": resume.display[:40] if resume else None,
            "conversation_turns": len(h["turns"]) if h else 0, "autoplay_music": False})

    # ---- 内部 ----
    def _llm_context(self, text, cur_seg, pos0, at_pickup):
        """LLM に渡す文脈：区切りの見出し・ここまでの本文・問いかけ・全体の見出し。（台本の外の情報は渡さない）"""
        so_far = [l.text for l in cur_seg.lines if l.is_speech and l.idx < pos0]
        ask = next((l.text for l in cur_seg.lines if l.pickup), None)
        return {"listener": text, "waiting_at_ask": bool(at_pickup), "script_title": self.script.title,
                "segment_label": cur_seg.title, "segment_lines_so_far": so_far[-6:], "ask": ask,
                "all_segment_labels": [s.title for s in self.script.segments if s.kind != "closing"],
                **({"sfx_choices": self.sfx_catalog.reaction_choices()} if self.sfx_catalog else {})}

    @staticmethod
    def _apply_llm_class(llm_cls, info, at_pickup):
        """LLM の判定（answer / on_topic / tangent / end）を、既存の分類（pickup_reply / on_topic / tangent / end）に直す。"""
        base = dict(info, question=False, ai=True)
        if llm_cls == "end":
            return "end", dict(base, cls="end", drift=False, reason="AIの判定：番組を終わりにしたい")
        if llm_cls == "tangent":
            return "tangent", dict(base, cls="tangent", drift=True, reason="AIの判定：台本と関係のない話")
        key = "pickup_reply" if at_pickup else "on_topic"
        return key, dict(base, cls="on_topic", drift=False, class_key=key,
                         reason="AIの判定：" + ("問いかけへの答え" if llm_cls == "answer" else "台本の話題に関係がある"))

    @staticmethod
    def _label(text):
        w = radio.pick_word(text)
        if QUESTION_RE.search(text.strip()) or len(w) > 14:
            ts = sorted(terms_of(text), key=len, reverse=True)
            if ts:
                return ts[0]
        if len(w) > 14:
            ts = sorted(terms_of(text), key=len, reverse=True)
            w = ts[0] if ts else w[:14]
        return w

    def _track_bgm(self, events):
        for e in events:
            if e["kind"] == "bgm":
                self.current_bgm = e["label"] if e["action"] == "start" else None

    def _expand(self, ln):
        out = []
        for it in ln.items:
            if it.type != "music":
                out.append(it)
                continue
            out += self._music_slot(it, ln)
        return out

    def _music_slot(self, it, ln):
        """曲紹介 → リンクカード（リスナーが自分で開く。自動再生なし）→ 戻り。語りの最中は何も鳴らさない。"""
        # 会話から育てた好みプロファイルを優先。ムードはキュー指定 → プロファイル → セグメント推定
        self.profile = self.taste.profile.to_music_profile()
        mood = it.label if it.label in MOODS else (self.taste.profile.mood if self.taste.profile.mood in MOODS else _mood_for(self.script.segments[ln.seg]))
        tracks = self.music.recommend(self.profile, mood, language_any=True)
        done = {c["title"] for c in getattr(self, "_recommended", [])}
        tracks = [t for t in tracks if t.title not in done] or tracks
        t = tracks[0]
        self._recommended = getattr(self, "_recommended", []) + [t.to_dict()]
        from .music import LANG_JA
        intro = (f"ここで一曲いきましょう。{LANG_JA[t.language]}で、{t.artist}の「{t.title}」。{t.reason}です。"
                 "曲はリンクを置いておくので、聴きたい人は、自分のタイミングで、自分のアカウントで開いてください。"
                 "ここでは流しません。")
        back = "おかえりなさい。さて、続けますね。"
        play_result = self.music.play(t)            # リスナー側で開くので、何もしない（ログだけ）
        assert play_result == "listener-side only" or play_result.startswith("would show")
        card = {**t.to_dict(), "mood": mood, "note": "リスナーが自分で開く（自動再生なし）",
                "autoplay": False, "overlay_voice": False,
                "taste": {"mood": mood, "languages": self.profile.get("languages"), "artists": self.taste.profile.artists}}
        return [Item("speech", text=intro, tag="music"), Item("pause", sec=0.8, tag="music"),
                Item("music_card", label=t.title, card=card, tag="music"),
                Item("pause", sec=3.0, tag="music"), Item("speech", text=back, tag="music")]

    def _should_callback(self, ln):
        if self.callback_done or not self.parked:
            return False
        seg = self.script.segments[ln.seg]
        if seg.kind != "closing":
            return False
        last = max(l.idx for l in seg.lines if l.is_speech)
        return ln.idx == last

    def _callback(self):
        self.callback_done = True
        item = self.keeper.pick_parked()
        item["called_back"] = True
        text = self.closer.callback(item, f"{self.seed}|cb")
        v = self.judge.vet(text, [item["word"]])
        if not text or not v["ok"]:
            return self.step_after_callback()
        ln = self.script.lines[self.pos]
        # 「（間）」で分割：後半は定型なので常に事前クリップ、前半は listener の語を含むのでヒットすれば使う
        evs = []
        for k, part in enumerate(p for p in text.split("（間）") if p.strip()):
            if k:
                evs.append(self.engine.emit("pause", 0.6))
            evs.append(self.engine.speak(part.strip(), line=self.pos, seg=ln.seg, who="host", callback=True))
        self.log.append({"type": "callback", "word": item["word"]})
        self.callback_text = text
        return self._pack("callback", evs, text, extra={"callback": {"word": item["word"], "segment": item["segment"]}})

    def step_after_callback(self):
        return self.step()

    def _finish(self):
        outro = []
        if not self.finished:
            self.finished = True
            outro = self._outro()
            self._log_sounds(self._seg_open, outro)
            self._close_segment()
        return self._pack("done", outro, "", extra={"done": True, "total_seconds": self.engine.total_seconds,
                                                  "parked_left": [p["word"] for p in self.parked if not p.get("called_back")],
                                                  "interrupts": len(self.interrupts)})

    # ---- 区切りごとの時間ログ ----
    def _seg_entry(self, seg):
        return {"seg_id": seg.seg_id or f"seg{seg.index}", "index": seg.index, "label": seg.title, "kind": seg.kind,
                "start_sec": None, "end_sec": None, "duration_sec": None, "start_wall": None, "end_wall": None,
                "interruptions": 0, "at_ask_replies": 0, "returns": [], "sounds": [], "scene": None}

    def _enter_segment(self, seg_index):
        """区切りに入る。カタログがあれば、番組開始／場面転換／締めの音と、BGMのフェード（下げて戻す・締めで消す）を返す。"""
        if self._seg_open is not None and self._seg_open["index"] == seg_index:
            return []
        first = not self.seg_log
        self._close_segment()
        seg = self.script.segments[seg_index]
        e = self._seg_entry(seg)
        e["start_sec"], e["start_wall"] = round(self.engine.t, 2), round(self._clock() - self.started_at, 2)
        self.seg_log.append(e)
        self._seg_open = e
        pre = []
        cat = self.sfx_catalog
        if not cat:
            return pre
        if self.scenes:
            return self._enter_scene(seg_index, e)
        role = "show_start" if first else ("closing" if seg.kind == "closing" else "segment_change")
        if not first and self.current_bgm:
            if seg.kind == "closing":
                pre.append(self.engine.emit("bgm", 0.0, label=self.current_bgm, action="fade_out", seg=seg_index))
                self.current_bgm = None
            else:
                pre.append(self.engine.emit("bgm", 0.0, label=self.current_bgm, action="segment_dip", seg=seg_index))
        ent = cat.role_entry(role, theme=self.theme_jingle)
        if ent:
            pre.append(self.engine.emit("sfx", 0.0, label=ent.id, sfx_id=ent.id, file=ent.file, url=ent.url,
                                        intensity=ent.gain, loop=False, source="auto", role=role, seg=seg_index))
        return pre

    def _scene_event(self, kind, ent, p, **kw):
        """シーン選曲のイベント。選んだ理由（scene・why）と、しゃべりとの相性（speech）を付けて、時間ログに残す。"""
        base = dict(label=ent.id, sfx_id=ent.id, file=ent.file, url=ent.url, intensity=ent.gain, loop=ent.loop, source="auto",
                    scene=p["scene"], why=p["why"], speech=ent.speech or None)
        if ent.stem:
            base["stem_url"] = self.sfx_catalog.stem_url(ent)
        base.update(kw)
        return self.engine.emit(kind, 0.0, **base)

    def _enter_scene(self, seg_index, entry):
        """区切りに入る（シーン選曲）：番組の頭／区切りの切り替わり／締めの前。しゃべり出す前の音だけを、ここで出す。"""
        p = self.scenes.plan(seg_index)
        entry["scene"] = self.scenes.summary(seg_index)
        pre, cur = [], self.current_bgm
        if p["scene"] == "show_open":
            pre.append(self._scene_event("sfx", p["jingle"], p, role="show_start", seg=seg_index, hold_sec=p["jingle_hold"]))
            pre.append(self._scene_event("bgm", p["bed"], p, action="start", role="scene_bed", seg=seg_index, hold_sec=p["bed_hold"]))
            self.current_bgm = p["bed"].id
        elif p["scene"] == "closing":
            if cur:
                pre.append(self.engine.emit("bgm", 0.0, label=cur, action="fade_out", seg=seg_index))
                self.current_bgm = None
            pre.append(self._scene_event("bgm", p["gap"], p, action="gap", gap_only=True, role="pre_closing", seg=seg_index, hold_sec=p["gap_hold"]))
        else:
            if cur:
                pre.append(self.engine.emit("bgm", 0.0, label=cur, action="segment_dip", seg=seg_index))
            pre.append(self._scene_event("sfx", p["jingle"], p, role="segment_change", seg=seg_index, hold_sec=p["jingle_hold"]))
            if p["gap"]:
                pre.append(self._scene_event("bgm", p["gap"], p, action="gap", gap_only=True, role="transition_gap", seg=seg_index, hold_sec=p["gap_hold"]))
            pre.append(self._scene_event("bgm", p["bed"], p, action="start", role="scene_bed", seg=seg_index, continued=(cur == p["bed"].id)))
            self.current_bgm = p["bed"].id
        return pre

    def _outro(self):
        """シーン選曲：最後のひと言のあと、やわらかいテーマジングルで終わる（BGMが残っていればフェードアウト）。"""
        if not self.scenes:
            return []
        last = [i for i, sg in enumerate(self.script.segments) if sg.kind == "closing"]
        i = last[-1] if last else len(self.script.segments) - 1
        c = self.sfx_catalog.by_id[self.sfx_catalog.scenes["closing"]["jingle"]]
        p = dict(self.scenes.plan(i) if i in self.scenes.plans else {"scene": "closing", "why": "締め"})
        p["why"] = "最後のひと言のあと：テーマジングル " + c.id + " で終わる（BGMはフェードアウト）"
        evs = []
        if self.current_bgm:
            evs.append(self.engine.emit("bgm", 0.0, label=self.current_bgm, action="fade_out"))
            self.current_bgm = None
        evs.append(self._scene_event("sfx", c, p, role="closing"))
        return evs

    def _log_sounds(self, entry, events):
        """鳴らす音（sfx_id つきのイベント）を、区切りごとのログに（seg_id・sfx_id・番組内秒）で残す。"""
        if entry is None:
            return
        for ev in events:
            if not ev.get("sfx_id") or (ev.get("kind") == "bgm" and ev.get("action", "start") not in ("start", "gap")):
                continue
            self._sound_n += 1
            ev["sound_n"] = self._sound_n
            entry["sounds"].append({"n": self._sound_n, "seg_id": entry["seg_id"], "sfx_id": ev["sfx_id"], "kind": ev["kind"],
                                    "source": ev.get("source") or "cue", "mood": ev.get("label") if ev.get("source") != "auto" else ev.get("role"),
                                    "at_sec": ev.get("t"), "at_wall": round(self._clock() - self.started_at, 2), "played": None,
                                    **({"scene": ev["scene"], "action": ev.get("action"), "speech": ev.get("speech"), "why": ev["why"]} if ev.get("scene") else {})})

    def ack_sound(self, n, played):
        """ブラウザからの「実際に鳴らした（ミュート・オフなら鳴らしていない）」の知らせ。ログの played を更新する。"""
        for e in self.seg_log:
            for s in e["sounds"]:
                if s["n"] == n:
                    s["played"] = bool(played)
                    return True
        return False

    def _close_segment(self):
        e = self._seg_open
        if e is None:
            return
        e["end_sec"], e["end_wall"] = round(self.engine.t, 2), round(self._clock() - self.started_at, 2)
        e["duration_sec"] = round(e["end_sec"] - e["start_sec"], 2)
        self._seg_open = None

    def _log_interrupt(self, seg, rec, count_return=True):
        e = next((x for x in reversed(self.seg_log) if x["index"] == seg.index), None)
        if e is None:
            e = self._seg_entry(seg)
            e["start_sec"], e["start_wall"] = round(self.engine.t, 2), round(self._clock() - self.started_at, 2)
            self.seg_log.append(e)
        e["interruptions"] += 1
        if rec["at_pickup"]:
            e["at_ask_replies"] += 1
        if count_return:
            e["returns"].append({"source": rec["return_source"], "text": rec["bridge"], "class": rec["class"],
                                 "at_line": rec["at"], "at_sec": round(self.engine.t, 2)})
        return e

    def timing_log(self):
        return {"session_id": self.session_id, "script_id": self.script_id, "title": self.script.title,
                "mode": "mock", "started_at_unix": round(self.started_at, 3), "finished": self.finished,
                "time_basis": "start_sec/end_sec は読み上げ推定の番組内秒、*_wall は実時間（セッション開始からの秒）",
                "total_sec": self.engine.total_seconds, "interruptions_total": len(self.interrupts),
                "sound_events": [dict(s) for e in self.seg_log for s in e["sounds"]],
                "segments": [dict(e, returns=list(e["returns"]), sounds=[dict(s) for s in e["sounds"]]) for e in self.seg_log]}

    def timing_csv(self):
        import csv, io
        buf = io.StringIO()
        cols = ["session_id", "script_id", "seg_id", "label", "start_sec", "end_sec", "duration_sec",
                "start_wall", "end_wall", "interruptions", "at_ask_replies", "returns", "sounds", "music_scene"]
        w = csv.writer(buf)
        w.writerow(cols)
        for e in self.seg_log:
            w.writerow([self.session_id, self.script_id, e["seg_id"], e["label"], e["start_sec"], e["end_sec"],
                        e["duration_sec"], e["start_wall"], e["end_wall"], e["interruptions"], e["at_ask_replies"],
                        " | ".join(f"{r['source']}:{r['text']}" for r in e["returns"]),
                        " | ".join(f"{s['sfx_id']}@{s['at_sec']}" + ("" if s["played"] is None else ("" if s["played"] else "(muted)")) for s in e["sounds"]),
                        (e.get("scene") or {}).get("why", "")])
        return buf.getvalue()

    def _pack(self, kind, events, text="", extra=None):
        log, notes = self.llm.drain()
        tin, tout = sum(c["tin"] for c in log), sum(c["tout"] for c in log)
        T = self.totals
        T["turns"] += 1
        T["requests"] += len(log)
        T["tin"] += tin
        T["tout"] += tout
        res = {"kind": kind, "text": text, "events": events, "pointer": self.pointer(), "source": "mock",
               "turn": T["turns"], "ended": kind == "done", "done": kind == "done",
               "cost": {"tokens_in": tin, "tokens_out": tout, "estimated": True, "requests": len(log),
                        "cents": round(radio.cents(tin, tout), 4), "chars_in": 0, "chars_out": len(text)},
               "total": {"turns": T["turns"], "requests": T["requests"], "tokens_in": T["tin"], "tokens_out": T["tout"],
                         "estimated": True, "cents": round(radio.cents(T["tin"], T["tout"]), 4)},
               "notes": notes, "live_remaining": None, "elapsed": self.engine.total_seconds}
        res.update(extra or {})
        return res
