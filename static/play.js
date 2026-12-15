/* teatender 試す版（/play）
   - 台本を1行ずつ取り、声（ローカル AivisSpeech / ブラウザ読み上げ / Algieba 作り置き）で読む。BGM・効果音は TTMixer。
   - 話しかけ（マイクの音量 VAD ＋ Web Speech 音声認識、または「話す」ボタン・文字入力）で、AIは話すのをやめる。
   - 返事は /api/interrupt（hold=true）。黙ったら /api/resume（戻りの一言＝mid_return_line / return_line）→ 台本の続き。
   すべて無料。有料APIは呼ばない（Gemini 無料枠はサーバー側で回数上限つき・失敗したらモックの返事）。 */
(() => {
  const $ = (id) => document.getElementById(id);
  const Mixer = window.TTMixer;
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const LS = (k, d) => { const v = localStorage.getItem("ttp_" + k); return v === null ? d : v; };
  const setLS = (k, v) => localStorage.setItem("ttp_" + k, String(v));

  // ---------------- 状態 ----------------
  const S = {
    sid: null, running: false, paused: false, ended: false, loopId: 0,
    state: "idle",                 // idle / speaking / listening / thinking / talking(会話待ち) / paused / ended
    pending: [],                   // 届いたリスナーの発言（文字）
    cut: null,                     // { line } AIが言いかけで止められた行
    bargeAt: 0,                    // 割り込みを検知した時刻
    bargeCooldownUntil: 0,         // 連続エコー割り込み防止
    aiSpeakUntil: 0,               // AI発話終了 + テール（この時刻まで声割り込みゲート）
    curSpeech: "",                 // いま声に出している文
    recentSpeech: [],              // 直近の発話（エコー判定用）
    lineReplayCount: {},           // 行ごとの言い直し回数（1回まで）
    curLine: null,
    events: [],                    // テスト・確認用の記録
    settings: null, status: null,
  };
  const log = (type, data) => { const e = Object.assign({ type, t: Math.round(performance.now()) }, data || {}); S.events.push(e); if (S.events.length > 400) S.events.shift(); return e; };
  function setState(st) {
    S.state = st;
    const b = $("stateBadge");
    b.textContent = { idle: "待機中", speaking: "AIが話し中", listening: "聞いています", thinking: "考え中", talking: "あなたの番", paused: "一時停止", ended: "おしまい" }[st] || st;
    b.className = "status " + st;
    $("talkBtn").classList.toggle("on", st === "listening");
    if (st === "listening") $("talkBtn").textContent = "✓ 話し終わった";
    else if (st === "speaking") $("talkBtn").textContent = "✂ 割り込む";
    else $("talkBtn").textContent = "🎙 話す";
  }
  function voiceBargeOn() { return $("setVoiceBarge") && $("setVoiceBarge").checked; }
  function aiSpeakingGate() {
    // speechSynthesis / バッファ再生中、または終了直後のテール
    if (Voice.speaking()) return true;
    if (S.state === "speaking") return true;
    if (Date.now() < (S.aiSpeakUntil || 0)) return true;
    return false;
  }
  function noteAiSpeech(text) {
    const t = (text || "").trim();
    if (!t) return;
    S.curSpeech = t;
    S.recentSpeech.push(t);
    if (S.recentSpeech.length > 6) S.recentSpeech.shift();
  }
  function markAiSpeakEnd() {
    S.aiSpeakUntil = Date.now() + 600;
  }

  function syncBarPad() {
    const bar = $("bar");
    const h = (!bar || bar.classList.contains("hidden")) ? 0 : Math.ceil(bar.getBoundingClientRect().height);
    document.documentElement.style.setProperty("--bar-h", h + "px");
  }

  // ---------------- 設定（画面右上の ⚙） ----------------
  const DEF = { profile: "dandy", voice: "", opening: "A", name: "1", unapproved: "1", reply: "conversation", replymode: "prepared", automic: "1", voicebarge: "0", talkbgm: "duck", sens: "5", window: "6", turns: "3", showcues: "0", speechdbg: "0", ttsv: "", rate: "92", pitch: "85" };
  function talkBgmMode() {
    const v = ($("setTalkBgm") && $("setTalkBgm").value) || cfg("talkbgm") || "duck";
    return v === "mute" ? "mute" : "duck";
  }
  function userTurnBgm(on) {
    if (on) Mixer.beginUserTurn(talkBgmMode());
    else Mixer.endUserTurn();
  }
  const cfg = (k) => LS(k, DEF[k]);
  const VOICE_SHORT = { aida: "阿井田 茂", browser: "端末の声", aivis_fumifumi: "fumifumi", aivis_lux: "Lux", algieba: "Algieba" };
  const REPLY_MODE_SHORT = { prepared: "用意した返事", llm: "AIが考える" };
  const LLM_SHORT = { mock: "モック", gemini: "Gemini", xai: "xAI" };
  function fillSelect(el, opts, val, shortMap) {
    el.innerHTML = "";
    for (const o of opts) {
      const e = document.createElement("option");
      e.value = o.value;
      const short = (shortMap && shortMap[o.value]) || o.label;
      e.textContent = short + (o.available === false ? "（不可）" : "");
      e.dataset.hint = o.hint || "";
      if (o.available === false) e.disabled = true;
      el.appendChild(e);
    }
    if ([...el.options].some((o) => o.value === val && !o.disabled)) el.value = val;
  }
  function syncHint(selId, hintId) {
    const opt = $(selId).selectedOptions[0];
    $(hintId).textContent = (opt && opt.dataset.hint) || "";
  }
  function applyShowCues() {
    document.body.classList.toggle("show-cues", $("setShowCues").checked);
  }
  function initSettings(st) {
    const se = st.settings, vo = st.voices;
    fillSelect($("setProfile"), se.scene_profiles, cfg("profile"));
    const voiceOpts = vo.options.map((o) => Object.assign({}, o, {
      label: VOICE_SHORT[o.value] || o.label.split("（")[0].trim(),
      hint: o.label,
    }));
    fillSelect($("setVoice"), voiceOpts, cfg("voice") || vo.default);
    if (!$("setVoice").value || !$("setVoice").selectedOptions[0] || $("setVoice").selectedOptions[0].disabled) $("setVoice").value = vo.default;
    fillSelect($("setOpening"), se.opening_styles, cfg("opening"));
    fillSelect($("setReply"), se.reply_styles, cfg("reply"));
    fillSelect($("setReplyMode"), se.reply_modes || [
      { value: "prepared", label: "用意した返事", hint: "定型・課金なし" },
      { value: "llm", label: "AIが考える", hint: "Gemini 無料枠" },
    ], cfg("replymode") || se.default_reply_mode || "prepared");
    $("setName").checked = cfg("name") === "1"; $("setUnapproved").checked = cfg("unapproved") === "1";
    $("setAutoMic").checked = cfg("automic") === "1";
    $("setVoiceBarge").checked = cfg("voicebarge") === "1";
    $("setTalkBgm").value = cfg("talkbgm") === "mute" ? "mute" : "duck";
    $("setShowCues").checked = cfg("showcues") === "1";
    $("setSpeechDebug").checked = cfg("speechdbg") === "1";
    $("setSens").value = cfg("sens"); $("sensVal").textContent = cfg("sens");
    $("setWindow").value = cfg("window"); $("setTurns").value = cfg("turns");
    $("setRate").value = cfg("rate"); $("rateVal").textContent = (cfg("rate") / 100).toFixed(2);
    $("setPitch").value = cfg("pitch"); $("pitchVal").textContent = (cfg("pitch") / 100).toFixed(2);
    $("voiceCredit").textContent = vo.credit || "";
    applyShowCues(); applySpeechDebug();
    syncBrowserVoiceOpts();
    Voice.refreshTtsVoices();
    syncHint("setProfile", "setProfileHint");
    syncHint("setVoice", "setVoiceHint");
    syncHint("setOpening", "setOpeningHint");
    syncHint("setReply", "setReplyHint");
    syncHint("setReplyMode", "setReplyModeHint");
    const save = () => {
      setLS("profile", $("setProfile").value); setLS("voice", $("setVoice").value); setLS("opening", $("setOpening").value);
      setLS("reply", $("setReply").value); setLS("replymode", $("setReplyMode").value || "prepared");
      setLS("name", $("setName").checked ? 1 : 0); setLS("unapproved", $("setUnapproved").checked ? 1 : 0);
      setLS("automic", $("setAutoMic").checked ? 1 : 0); setLS("voicebarge", $("setVoiceBarge").checked ? 1 : 0);
      setLS("talkbgm", $("setTalkBgm").value === "mute" ? "mute" : "duck");
      setLS("sens", $("setSens").value); setLS("window", $("setWindow").value); setLS("turns", $("setTurns").value);
      setLS("showcues", $("setShowCues").checked ? 1 : 0); setLS("speechdbg", $("setSpeechDebug").checked ? 1 : 0);
      setLS("ttsv", $("setTtsVoice").value); setLS("rate", $("setRate").value); setLS("pitch", $("setPitch").value);
      $("sensVal").textContent = $("setSens").value;
      $("rateVal").textContent = (+$("setRate").value / 100).toFixed(2);
      $("pitchVal").textContent = (+$("setPitch").value / 100).toFixed(2);
      voiceBadge(); applyShowCues(); applySpeechDebug(); syncBrowserVoiceOpts();
      syncHint("setProfile", "setProfileHint"); syncHint("setVoice", "setVoiceHint");
      syncHint("setOpening", "setOpeningHint"); syncHint("setReply", "setReplyHint");
      syncHint("setReplyMode", "setReplyModeHint");
    };
    ["setProfile", "setVoice", "setOpening", "setReply", "setReplyMode", "setName", "setAutoMic", "setVoiceBarge", "setTalkBgm", "setSens", "setWindow", "setTurns", "setShowCues", "setSpeechDebug", "setTtsVoice"].forEach((id) => $(id).addEventListener("change", save));
    $("setSens").addEventListener("input", save);
    $("setRate").addEventListener("input", save);
    $("setPitch").addEventListener("input", save);
    $("setUnapproved").addEventListener("change", () => { save(); loadScripts(); });
    $("setAutoMic").addEventListener("change", () => { if (S.running) { if ($("setAutoMic").checked) Mic.start(); else Mic.stopAuto(); } });
    $("ttsTry").onclick = () => { Voice.unlock(); Voice.tryListen(); };
    $("speechDebugCopy").onclick = async () => {
      const t = $("speechDebugLog").textContent || "";
      try { await navigator.clipboard.writeText(t); $("speechDebugCopy").textContent = "コピー済み"; setTimeout(() => { $("speechDebugCopy").textContent = "コピー"; }, 1200); }
      catch (_) { $("speechDebugCopy").textContent = "失敗"; setTimeout(() => { $("speechDebugCopy").textContent = "コピー"; }, 1200); }
    };
    $("speechDebugClear").onclick = () => Voice.clearSpeechDebug();
    voiceBadge();
  }
  function applySpeechDebug() {
    const on = $("setSpeechDebug").checked;
    $("speechDebugBox").classList.toggle("hidden", !on);
    if (on && $("speechDebugLog")) {
      try { $("speechDebugLog").textContent = Voice.getSpeechDebug().join("\n"); } catch (_) {}
    }
  }
  function syncBrowserVoiceOpts() {
    const v = $("setVoice").value || "browser";
    $("browserVoiceOpts").classList.toggle("hidden", v !== "browser");
  }
  function voiceBadge() {
    const o = $("setVoice").selectedOptions[0];
    const rm = $("setReplyMode") && $("setReplyMode").selectedOptions[0];
    $("voiceBadge").textContent = "声: " + (o ? o.textContent.replace(/（.*$/, "") : "—")
      + (rm ? "　返事: " + (REPLY_MODE_SHORT[rm.value] || rm.textContent) : "");
  }
  function replyMode() { return ($("setReplyMode") && $("setReplyMode").value) || cfg("replymode") || "prepared"; }
  $("gear").onclick = () => {
    const open = !$("settings").classList.toggle("hidden");
    $("gear").setAttribute("aria-expanded", open ? "true" : "false");
    if (open) $("settings").scrollTop = 0;
  };

  // ---------------- 声 ----------------
  const Voice = (() => {
    let src = null, utter = null, resolveCur = null, gainNode = null, cancelled = false;
    let aidaEl = null;                 // HTMLAudioElement（阿井田 MP3）
    const utterKeep = [];              // GC 防止（Safari）
    const cache = new Map();
    const aidaPreload = new Map();     // url -> HTMLAudioElement
    const sayText = (t) => t.replace(/teatender/gi, "ティーテンダー").replace(/（間）/g, "、").replace(/\[[^\]]*\]/g, "").trim();
    function provider() { return $("setVoice").value || "aida"; }
    function useAida() { return provider() === "aida"; }
    function fetchBuf(voice, text) {
      const k = voice + "|" + text;
      if (!cache.has(k)) {
        const p = (async () => {
          const res = await fetch("/api/tts?voice=" + encodeURIComponent(voice) + "&text=" + encodeURIComponent(text));
          if (!res.ok) return null;
          const ab = await res.arrayBuffer();
          const ctx = Mixer.ensure(); if (!ctx) return null;
          return await ctx.decodeAudioData(ab);
        })().catch(() => null);
        cache.set(k, p);
        if (cache.size > 200) cache.delete(cache.keys().next().value);
      }
      return cache.get(k);
    }
    function preloadAida(url) {
      if (!url || aidaPreload.has(url)) return;
      try {
        const a = new Audio();
        a.preload = "auto";
        a.src = url;
        aidaPreload.set(url, a);
        if (aidaPreload.size > 24) {
          const first = aidaPreload.keys().next().value;
          aidaPreload.delete(first);
        }
      } catch (_) {}
    }
    function prefetch(items) {
      // items: string[] | {text, audio?}[]
      const v = provider();
      for (const it of items || []) {
        const url = (it && typeof it === "object") ? it.audio : null;
        const text = (it && typeof it === "object") ? (it.text || "") : it;
        if (v === "aida" && url) { preloadAida(url); continue; }
        if (v === "browser" || v === "aida") continue;
        const s = sayText(text); if (s) fetchBuf(v === "algieba" ? "algieba" : v, s);
      }
    }
    function fallbackVoice() {
      const vo = S.status && S.status.voices; return vo && vo.aivis ? "aivis_fumifumi" : "browser";
    }

    function jaVoices() {
      if (!window.speechSynthesis) return [];
      return (speechSynthesis.getVoices() || []).filter((v) => /ja/i.test(v.lang || ""));
    }
    function scoreVoice(v) {
      const n = v.name || "";
      let s = 0;
      if (v.localService) s += 40;
      if (/Enhanced|Premium|拡張|高品質|プレミアム/i.test(n)) s += 100;
      if (/Otoya|Hattori|男|Male/i.test(n)) s += 50;
      else if (/Kyoko|O-ren|Oren|Siri|女|Female/i.test(n)) s += 10;
      if (/Google/i.test(n) && !v.localService) s -= 15; // リモートは使えるが優先度を下げる
      if (/Compact|圧縮/i.test(n)) s -= 30;
      return s;
    }
    function isSafariLike() {
      const ua = navigator.userAgent || "";
      return /iPad|iPhone|iPod/.test(ua) || (/Safari/i.test(ua) && !/Chrome|CriOS|Chromium|Edg|Android/i.test(ua));
    }
    function pickJaVoice() {
      const vs = jaVoices();
      if (!vs.length) return null;
      const pref = cfg("ttsv");
      if (pref) {
        const hit = vs.find((v) => v.name === pref) || vs.find((v) => v.voiceURI === pref);
        if (hit) return hit;
      }
      const local = vs.filter((v) => v.localService);
      const pool = local.length ? local : vs;
      return pool.slice().sort((a, b) => scoreVoice(b) - scoreVoice(a))[0] || null;
    }
    function liveVoice(ref) {
      if (!ref) return null;
      const vs = jaVoices();
      return vs.find((v) => v.name === ref.name && v.lang === ref.lang)
        || vs.find((v) => v.name === ref.name)
        || vs.find((v) => v.voiceURI && ref.voiceURI && v.voiceURI === ref.voiceURI)
        || null;
    }
    function waitVoices(timeoutMs) {
      const ready = jaVoices();
      if (ready.length) return Promise.resolve(ready);
      if (!window.speechSynthesis) return Promise.resolve([]);
      return new Promise((resolve) => {
        let done = false;
        const finish = () => {
          if (done) return;
          done = true;
          try { speechSynthesis.onvoiceschanged = null; } catch (_) {}
          try { speechSynthesis.removeEventListener("voiceschanged", onCh); } catch (_) {}
          resolve(jaVoices());
        };
        const onCh = () => finish();
        try { speechSynthesis.addEventListener("voiceschanged", onCh); } catch (_) {}
        try { speechSynthesis.onvoiceschanged = onCh; } catch (_) {}
        try { speechSynthesis.getVoices(); } catch (_) {}
        setTimeout(finish, timeoutMs || 1500);
      });
    }
    function refreshTtsVoices() {
      const sel = $("setTtsVoice"); if (!sel) return;
      const prev = cfg("ttsv") || sel.value;
      const fill = (vs) => {
        sel.innerHTML = "";
        const auto = document.createElement("option"); auto.value = ""; auto.textContent = "自動（端末の声・高品質優先）"; sel.appendChild(auto);
        const sorted = vs.slice().sort((a, b) => scoreVoice(b) - scoreVoice(a));
        for (const v of sorted) {
          const o = document.createElement("option");
          o.value = v.name;
          const enh = /Enhanced|Premium|拡張|高品質|プレミアム/i.test(v.name);
          o.textContent = v.name + (enh ? " ★" : "") + (v.localService ? "" : "（ネット）");
          sel.appendChild(o);
        }
        if ([...sel.options].some((o) => o.value === prev)) sel.value = prev;
        else sel.value = "";
      };
      fill(jaVoices());
      waitVoices(2000).then(fill);
    }
    function splitSentences(text) {
      const raw = []; let buf = "";
      for (const ch of text) {
        buf += ch;
        if (/[。！？!?]/.test(ch)) { const t = buf.trim(); if (t) raw.push(t); buf = ""; }
      }
      if (buf.trim()) raw.push(buf.trim());
      const out = [];
      for (const p of raw.length ? raw : [text]) {
        if (p.length <= 55) { out.push(p); continue; }
        let i = 0;
        while (i < p.length) {
          let end = Math.min(i + 48, p.length);
          if (end < p.length) {
            const win = p.slice(i, Math.min(i + 64, p.length));
            const br = win.search(/[、，,\s]/);
            if (br >= 16) end = i + br + 1;
          }
          const piece = p.slice(i, end).trim();
          if (piece) out.push(piece);
          i = end;
        }
      }
      return out.filter(Boolean);
    }
    const speechDbg = [];
    function speechLog(msg, data) {
      const line = "[" + new Date().toISOString().slice(11, 23) + "] " + msg
        + (data ? " " + JSON.stringify(data) : "");
      speechDbg.push(line);
      if (speechDbg.length > 200) speechDbg.shift();
      if ($("setSpeechDebug") && $("setSpeechDebug").checked) {
        $("speechDebugLog").textContent = speechDbg.join("\n");
        $("speechDebugLog").scrollTop = $("speechDebugLog").scrollHeight;
      }
    }
    function clearSpeechDebug() {
      speechDbg.length = 0;
      if ($("speechDebugLog")) $("speechDebugLog").textContent = "";
    }
    function showSpeechFail(msg) {
      const el = $("speechFailNote");
      if (!el) return;
      el.textContent = msg || "声が出ませんでした（ブラウザの読み上げが使えません）";
      el.classList.remove("hidden");
    }
    function hideSpeechFail() {
      const el = $("speechFailNote");
      if (!el) return;
      el.textContent = "";
      el.classList.add("hidden");
    }
    function unlock() {
      // ユーザー操作の同期スタック内で呼ぶ。
      // 重要: Chrome では cancel()→speak() すると次の発話が落ちる／無音発話が終わらずキューが詰まる。
      // 阿井田 MP3 も同じジェスチャで HTMLAudio を解禁する（iPhone Safari）。
      try {
        // ジェスチャ内で HTMLAudio を解禁（発話中判定は resolveCur のみを見る）
        const unlockA = new Audio();
        unlockA.muted = true;
        unlockA.src = "data:audio/wav;base64,UklGRiQAAABXQVZFZm10IBAAAAABAAEAESsAACJWAAACABAAZGF0YQAAAAA=";
        const p = unlockA.play();
        if (p && p.then) p.then(() => { try { unlockA.pause(); } catch (_) {} }).catch(() => {});
        aidaEl = aidaEl || unlockA;
      } catch (_) {}
      if (!window.speechSynthesis) { speechLog("unlock", { safari: isSafariLike(), aida: true }); return; }
      try {
        const syn = speechSynthesis;
        try { syn.getVoices(); } catch (_) {}
        try { if (syn.paused) syn.resume(); } catch (_) {}
        if (isSafariLike()) {
          // iOS/Safari だけ、ジェスチャ内の実 speak が必要なことが多い（cancel はしない）
          const u = new SpeechSynthesisUtterance("\u200B");
          u.volume = 0; u.rate = 1; u.lang = "ja-JP";
          utterKeep.push(u);
          syn.speak(u);
          try { if (syn.paused) syn.resume(); } catch (_) {}
        }
        speechLog("unlock", { safari: isSafariLike(), aida: true });
      } catch (e) { speechLog("unlock_error", { e: String(e) }); }
    }
    function ratePitch() {
      return {
        rate: Math.max(0.6, Math.min(1.3, (+cfg("rate") || 92) / 100)),
        pitch: Math.max(0.6, Math.min(1.4, (+cfg("pitch") || 85) / 100)),
      };
    }
    function safetyMsFor(text, rate) {
      // 日本語おおよそ 3.2 文字/秒（rate=1）+ 余裕。短すぎると Chrome で声より先に進む
      const cps = Math.max(1.5, 3.2 * (rate || 1));
      return Math.max(12000, Math.round(text.length / cps * 1000) + 8000);
    }
    function waitSynthIdle(maxMs) {
      if (!window.speechSynthesis) return Promise.resolve();
      const syn = speechSynthesis;
      const t0 = Date.now();
      return new Promise((resolve) => {
        const tick = () => {
          try { if (syn.paused) syn.resume(); } catch (_) {}
          if (!syn.speaking && !syn.pending) return resolve();
          if (Date.now() - t0 >= (maxMs || 2500)) return resolve();
          setTimeout(tick, 40);
        };
        tick();
      });
    }
    function pacedFallback(text, onStart, reason) {
      return new Promise((resolve) => {
        speechLog("fallback", { reason: reason || "unknown", chars: text.length });
        showSpeechFail("声が出ませんでした（ブラウザの読み上げが使えません）");
        if (onStart) onStart();
        const ms = Math.min(10000, Math.max(1200, text.length * 110));
        const t = setTimeout(() => resolve("done"), ms);
        // 外部の stop() から切れるようにする（finish 本体は呼び出し側が .then で繋ぐ）
        resolveCur = (status) => { clearTimeout(t); resolve(status || "cut"); };
      });
    }
    function speakChunk(text, onStart) {
      return new Promise(async (resolve) => {
        if (cancelled) return resolve("cut");
        if (!window.speechSynthesis) return pacedFallback(text, onStart, "no_api").then(resolve);

        const syn = speechSynthesis;
        // 前の発話が残っていると Chrome で次が始まらないことがある → cancel せず待つ
        await waitSynthIdle(2000);
        if (cancelled) return resolve("cut");
        try { if (syn.paused) syn.resume(); } catch (_) {}

        const u = new SpeechSynthesisUtterance(text);
        u.lang = "ja-JP";
        const picked = liveVoice(pickJaVoice());
        // 声オブジェクトは発話直前に getVoices() から取り直す
        if (picked) {
          u.voice = picked;
          u.lang = picked.lang || "ja-JP";
        }
        const rp = ratePitch(); u.rate = rp.rate; u.pitch = rp.pitch;
        utter = u; utterKeep.push(u); if (utterKeep.length > 24) utterKeep.shift();

        speechLog("speak_requested", {
          text: text.slice(0, 40), chars: text.length,
          voice: picked ? picked.name : "(default)",
          lang: u.lang, local: picked ? !!picked.localService : null,
          rate: rp.rate, pitch: rp.pitch,
        });

        let started = false, finished = false;
        const safetyMs = safetyMsFor(text, rp.rate);
        const startDeadline = Math.min(6000, Math.max(2500, Math.floor(safetyMs * 0.35)));
        const watch = setInterval(() => { try { if (syn.speaking && syn.paused) syn.resume(); } catch (_) {} }, 250);

        // 重要: finish は必ずこの Promise の resolve を呼ぶ（resolveCur 経由だとフォールバック時に握りつぶされる）
        const finish = (status) => {
          if (finished) return;
          finished = true;
          clearTimeout(startGuard); clearTimeout(endGuard); clearInterval(watch);
          resolveCur = null;
          resolve(status);
        };
        resolveCur = (forced) => finish(forced || "cut");

        const endGuard = setTimeout(() => {
          if (finished) return;
          if (started) {
            speechLog("safety_end", { chars: text.length, safetyMs });
            // 開始済みならもう少し待ってから諦める（声が遅い端末向け）
            setTimeout(() => { if (!finished) { speechLog("safety_end_force"); finish(cancelled ? "cut" : "done"); } }, 4000);
          }
        }, safetyMs);

        const startGuard = setTimeout(() => {
          if (finished || started) return;
          try { if (syn.paused) syn.resume(); } catch (_) {}
          setTimeout(() => {
            if (finished || started) return;
            speechLog("safety_no_start", { chars: text.length });
            // 始まらない → 明示フォールバック（サイレントに早送りしない）
            pacedFallback(text, onStart, "no_onstart").then((st) => finish(st));
          }, 800);
        }, startDeadline);

        u.onstart = () => {
          if (!started) {
            started = true;
            hideSpeechFail();
            speechLog("onstart", { voice: (u.voice && u.voice.name) || picked && picked.name || "(default)" });
            if (onStart) onStart();
          }
        };
        u.onend = () => { speechLog("onend"); finish(cancelled ? "cut" : "done"); };
        u.onerror = (ev) => {
          const code = (ev && ev.error) || "error";
          speechLog("onerror", { error: code });
          if (!started) {
            pacedFallback(text, onStart, "onerror:" + code).then((st) => finish(st));
            return;
          }
          finish(cancelled ? "cut" : "done");
        };
        try {
          // 重要: speak の直前に cancel() しない（Chrome が次の発話を落とす）
          syn.speak(u);
          setTimeout(() => { try { if (syn.paused) syn.resume(); } catch (_) {} }, 30);
        } catch (e) {
          speechLog("speak_throw", { e: String(e) });
          pacedFallback(text, onStart, "throw").then((st) => finish(st));
        }
      });
    }
    async function speakBrowser(text, onCaption) {
      cancelled = false;
      const chunks = splitSentences(text);
      let shown = false;
      const show = () => { if (!shown) { shown = true; if (onCaption) onCaption(); } };
      if (!chunks.length) { show(); return "done"; }
      await waitVoices(1500);
      speechLog("chunks", { n: chunks.length, first: chunks[0] && chunks[0].slice(0, 24) });
      for (let i = 0; i < chunks.length; i++) {
        if (cancelled || S.cutPending) return "cut";
        const r = await speakChunk(chunks[i], i === 0 ? show : null);
        if (r === "cut") return "cut";
        // チャンク間は cancel せず、エンジンが空くのを待つ
        if (i + 1 < chunks.length) await waitSynthIdle(1500);
      }
      if (!shown) show();
      return "done";
    }
    async function speakBuffer(buf, onCaption) {
      const ctx = Mixer.ensure(); if (ctx.state === "suspended") await ctx.resume();
      if (!gainNode) { gainNode = ctx.createGain(); gainNode.gain.value = 1.0; gainNode.connect(Mixer.out); }
      return new Promise((resolve) => {
        if (cancelled) return resolve("cut");
        const s = ctx.createBufferSource(); s.buffer = buf; s.connect(gainNode);
        src = s;
        resolveCur = (forced) => { try { s.stop(); } catch (_) {} src = null; resolve(forced || "cut"); };
        s.onended = () => { if (resolveCur) { resolveCur = null; src = null; resolve(cancelled ? "cut" : "done"); } };
        if (onCaption) onCaption();
        try { s.start(); } catch (_) { if (onCaption) onCaption(); resolve("done"); }
      });
    }
    function stopAidaEl() {
      if (!aidaEl) return;
      try { aidaEl.onended = null; aidaEl.onerror = null; aidaEl.onplay = null; } catch (_) {}
      try { aidaEl.pause(); aidaEl.currentTime = 0; } catch (_) {}
    }
    async function speakAida(url, text, onCaption) {
      cancelled = false;
      if (!url) return "done";
      try {
        const ctx = Mixer.ensure();
        if (ctx && ctx.state === "suspended") await ctx.resume();
      } catch (_) {}
      return new Promise((resolve) => {
        if (cancelled) return resolve("cut");
        let finished = false;
        const finish = (status) => {
          if (finished) return;
          finished = true;
          resolveCur = null;
          try { if (aidaEl) { aidaEl.onended = null; aidaEl.onerror = null; aidaEl.onplay = null; } } catch (_) {}
          resolve(status);
        };
        resolveCur = (forced) => {
          stopAidaEl();
          finish(forced || "cut");
        };
        let a = aidaPreload.get(url);
        if (!a) {
          a = new Audio();
          a.preload = "auto";
          a.src = url;
        }
        aidaEl = a;
        a.muted = false;
        a.volume = 1;
        let started = false;
        const safety = setTimeout(() => {
          if (finished) return;
          if (!started) {
            speechLog("aida_no_start", { url });
            stopAidaEl();
            finish("fallback");
          } else {
            speechLog("aida_safety_end", { url });
            stopAidaEl();
            finish(cancelled ? "cut" : "done");
          }
        }, 60000);
        a.onplay = () => {
          if (started) return;
          started = true;
          hideSpeechFail();
          speechLog("aida_onstart", { url });
          if (onCaption) onCaption();
        };
        a.onended = () => {
          clearTimeout(safety);
          speechLog("aida_onend");
          finish(cancelled ? "cut" : "done");
        };
        a.onerror = () => {
          clearTimeout(safety);
          speechLog("aida_onerror", { url });
          stopAidaEl();
          finish("fallback");
        };
        const p = a.play();
        if (p && p.then) {
          p.then(() => { /* onplay fires */ }).catch((e) => {
            clearTimeout(safety);
            speechLog("aida_play_reject", { e: String(e) });
            stopAidaEl();
            finish("fallback");
          });
        }
      });
    }
    async function speak(text, opts) {
      const say = sayText(text); if (!say) return "done";
      let how = (opts && opts.forceDevice) ? "browser" : provider();
      const audioUrl = (how === "aida" && opts && opts.audio) ? opts.audio : null;
      const replyModeNow = replyMode();
      const onCaption = (voiceSrc) => {
        noteAiSpeech(text);
        $("nowText").textContent = text;
        $("now").classList.remove("cut");
        const vs = voiceSrc || (how === "aida" ? "aida" : "device");
        log("speak", { text, voice: how, voice_src: vs, reply_mode: replyModeNow });
        speechLog("line", { voice_src: vs, reply_mode: replyModeNow, text: text.slice(0, 40) });
        if (opts && opts.onLog) opts.onLog();
      };
      Mixer.narration("voice", true);
      hideSpeechFail();
      let r = "done";
      try {
        // 阿井田: イベントに audio があれば MP3。無ければ端末の声へ。
        if (how === "aida" && audioUrl) {
          if (S.cutPending) return "cut";
          r = await speakAida(audioUrl, say, () => onCaption("aida"));
          if (r === "fallback") {
            how = "browser(予備)";
            r = await speakBrowser(say, () => onCaption("device"));
          }
        } else if (how === "aida") {
          // 声設定は阿井田だがクリップ無し → 端末
          r = await speakBrowser(say, () => onCaption("device"));
        } else if (how !== "browser") {
          let buf = await fetchBuf(how === "algieba" ? "algieba" : how, say);
          if (!buf && how === "algieba") { how = fallbackVoice(); buf = how === "browser" ? null : await fetchBuf(how, say); }
          if (S.cutPending) return "cut";
          if (buf) { r = await speakBuffer(buf, () => onCaption("device")); }
          else { how = how === "browser" ? how : "browser(予備)"; r = await speakBrowser(say, () => onCaption("device")); }
        } else {
          r = await speakBrowser(say, () => onCaption("device"));
        }
      } finally {
        Mixer.narration("voice", false);
        markAiSpeakEnd();
      }
      return r;
    }
    function stop() {
      cancelled = true;
      speechLog("stop_cancel");
      if (src) { try { src.stop(); } catch (_) {} src = null; }
      stopAidaEl();
      // ユーザー割り込み時のみ cancel。通常のチャンク間では使わない
      if (window.speechSynthesis) { try { speechSynthesis.cancel(); } catch (_) {} }
      if (resolveCur) { const r = resolveCur; resolveCur = null; r("cut"); }
      Mixer.narration("voice", false);
    }
    async function tryListen() {
      const sample = "こんばんは。teatender です。少しだけお付き合いください。";
      const sampleAudio = "/static/voice/aida/88c287b9dd13f708.mp3";
      cancelled = false;
      hideSpeechFail();
      speechLog("try_listen");
      if (useAida()) {
        return speak(sample, { audio: sampleAudio });
      }
      // 試しに聴く: cancel せず、キューが空いてから発話（Chrome 対策）
      if (window.speechSynthesis) await waitSynthIdle(2000);
      return speakBrowser(sample, () => { $("nowText").textContent = sample; });
    }
    // resolveCur があるときだけ「発話中」。unlock 用の空 Audio を speaking と誤認しない
    const speaking = () => !!resolveCur;
    return {
      speak, stop, prefetch, speaking, sayText, unlock, refreshTtsVoices, tryListen,
      waitVoices, pickJaVoice, splitSentences, clearSpeechDebug, speechLog,
      getSpeechDebug: () => speechDbg.slice(),
      safetyMsFor, waitSynthIdle, isSafariLike, preloadAida, useAida,
    };
  })();

  // ---------------- マイク（音量VAD）と音声認識 ----------------
  const Mic = (() => {
    const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
    let rec = null, recOn = false, wantRec = false, stream = null, analyser = null, vadTimer = 0, above = 0, interim = "", lastFinalAt = 0;
    let manual = false;
    let interimHold = { text: "", since: 0 }; // 声割り込み用の持続判定
    function micLog(msg, data) {
      try { Voice.speechLog("mic_" + msg, data); } catch (_) {}
      log("mic_" + msg, data);
    }
    function threshold() {          // 感度 1〜10 → RMS のしきい値。AIが話している間は高め（エコー対策）
      const sens = +$("setSens").value || 5; const base = 0.06 - sens * 0.005;      // 0.055 .. 0.01
      return aiSpeakingGate() ? base * 2.2 : base;
    }
    async function startVad() {
      if (stream || !navigator.mediaDevices) return;
      try {
        stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true } });
        const ctx = Mixer.ensure(); const srcN = ctx.createMediaStreamSource(stream);
        analyser = ctx.createAnalyser(); analyser.fftSize = 1024; srcN.connect(analyser);
        const buf = new Float32Array(analyser.fftSize);
        vadTimer = setInterval(() => {
          analyser.getFloatTimeDomainData(buf); let sum = 0; for (const v of buf) sum += v * v; const rms = Math.sqrt(sum / buf.length);
          $("meterFill").style.width = Math.min(100, rms * 900) + "%";
          if (!$("setAutoMic").checked) return;
          // AI発話中＋テールは VAD では割り込まない（スピーカーエコー対策）。会話待ちのみ。
          if (aiSpeakingGate()) { above = 0; return; }
          if (rms > threshold()) { above += 50; if (above >= 250) { above = 0; micLog("vad_trigger", { rms: +rms.toFixed(4) }); onSpeechStart("vad"); } } else above = Math.max(0, above - 25);
        }, 50);
        $("micNote").textContent = "マイク: オン";
        micLog("start", { vad: true });
      } catch (e) { $("micNote").textContent = "マイクなし（文字か「話す」で）"; log("mic_error", { e: String(e) }); micLog("error", { e: String(e) }); }
    }
    function startRec() {
      if (!SR) { $("micNote").textContent = "このブラウザは音声認識に未対応です。文字入力で話しかけてください。"; return; }
      wantRec = true; if (rec) return;
      rec = new SR(); rec.lang = "ja-JP"; rec.continuous = true; rec.interimResults = true;
      rec.onresult = (ev) => {
        let fin = ""; interim = "";
        for (let i = ev.resultIndex; i < ev.results.length; i++) { const t = ev.results[i][0].transcript; if (ev.results[i].isFinal) fin += t; else interim += t; }
        const heard = (fin || interim).trim();
        if (fin.trim()) micLog("final", { text: fin.trim().slice(0, 80) });
        else if (interim.trim()) micLog("interim", { text: interim.trim().slice(0, 80) });
        if (heard && isEcho(heard)) {
          micLog("ignored_echo", { heard: heard.slice(0, 80) });
          log("echo_ignored", { heard });
          return;
        }
        const gate = aiSpeakingGate();
        // 既定: AI発話中は声の結果を無視（ボタン／字幕タップのみ割り込み可）
        if (gate && !voiceBargeOn() && !manual) {
          micLog("ignored_during_ai", { heard: heard.slice(0, 40) });
          return;
        }
        // 声で割り込み ON: AI発話中は持続・十分な長さの認識だけ通す
        if (gate && voiceBargeOn() && !manual) {
          if (fin.trim()) {
            interimHold = { text: "", since: 0 };
            onSpeechStart("stt");
            lastFinalAt = Date.now(); interim = "";
            onUserText(fin.trim(), "voice");
            return;
          }
          const inter = interim.trim();
          if (inter.length >= 4) {
            if (interimHold.text !== inter) interimHold = { text: inter, since: Date.now() };
            else if (Date.now() - interimHold.since >= 700) {
              micLog("sustained_interim", { text: inter.slice(0, 40), ms: Date.now() - interimHold.since });
              interimHold = { text: "", since: 0 };
              onSpeechStart("stt");
            }
          }
          return;
        }
        // 会話待ちなど、AIが話していないとき
        if (interim.trim().length >= 2) onSpeechStart("stt");
        if (fin.trim()) { lastFinalAt = Date.now(); interim = ""; onUserText(fin.trim(), "voice"); }
      };
      rec.onerror = (e) => { log("stt_error", { e: e.error }); micLog("stt_error", { e: e.error }); if (e.error === "not-allowed") { wantRec = false; $("micNote").textContent = "マイクが許可されていません"; } };
      rec.onend = () => { recOn = false; rec = null; if (wantRec && S.running && !S.ended) setTimeout(startRec, 200); };
      try { rec.start(); recOn = true; micLog("rec_start", {}); } catch (_) {}
    }
    function normEcho(s) { return (s || "").replace(/[、。！？!?\s「」『』（）()・…\-ー]/g, ""); }
    function fuzzyAgainst(hay, needle) {
      const cur = normEcho(hay); const h = normEcho(needle);
      if (!cur || h.length < 2) return false;
      if (cur.includes(h) || h.includes(cur)) return true;
      // 部分一致（短い認識が長い発話の一部）
      if (h.length >= 3 && cur.includes(h.slice(0, Math.min(h.length, 8)))) return true;
      let hit = 0; for (let i = 0; i + 1 < h.length; i++) if (cur.includes(h.slice(i, i + 2))) hit++;
      return h.length > 3 && hit / (h.length - 1) > 0.65;
    }
    function isEcho(heard) {        // AIの声をマイクが拾っただけなら無視
      if (fuzzyAgainst(S.curSpeech, heard)) return true;
      for (let i = S.recentSpeech.length - 1; i >= 0; i--) {
        if (fuzzyAgainst(S.recentSpeech[i], heard)) return true;
      }
      return false;
    }
    function start() { startVad(); if ($("setAutoMic").checked) startRec(); }
    function stopAuto() { wantRec = false; if (rec) try { rec.stop(); } catch (_) {} micLog("rec_stop", {}); }
    function pushStart() { manual = true; startVad(); startRec(); onSpeechStart("button"); }
    function pushEnd() {            // 「話し終わった」：途中までの聞き取りをそのまま送る
      manual = false;
      const t = interim.trim(); interim = "";
      if (t) onUserText(t, "voice"); else if (rec) { try { rec.stop(); } catch (_) {} }
      if (!$("setAutoMic").checked) wantRec = false;
    }
    function shutdown() { wantRec = false; manual = false; if (rec) try { rec.stop(); } catch (_) {} clearInterval(vadTimer); if (stream) stream.getTracks().forEach((t) => t.stop()); stream = null; analyser = null; }
    return { start, stopAuto, pushStart, pushEnd, shutdown, supported: !!SR, isEcho, get interim() { return interim; } };
  })();

  // ---------------- 割り込み ----------------
  const MANUAL_BARGE = { button: 1, caption: 1, typing: 1 };
  function onSpeechStart(how) {
    if (!S.running || S.ended || S.paused) return;
    if (S.state === "listening" || S.state === "thinking") return;
    // 声経路は AI 発話中ゲート＋設定を守る（テストの直接呼び出し vad/stt もゲート対象）
    if (!MANUAL_BARGE[how]) {
      if (aiSpeakingGate() && !voiceBargeOn()) {
        try { Voice.speechLog("barge_blocked", { how }); } catch (_) {}
        return;
      }
      if (Date.now() < (S.bargeCooldownUntil || 0)) {
        try { Voice.speechLog("barge_cooldown", { how }); } catch (_) {}
        return;
      }
    }
    if (S.state === "speaking" || Voice.speaking() || aiSpeakingGate()) {
      S.cutPending = true; S.bargeAt = Date.now();
      S.bargeCooldownUntil = Date.now() + 2800;
      if (S.curLine != null && !S.cut && S.speakingKind === "line") S.cut = { line: S.curLine };
      Voice.stop(); $("now").classList.add("cut");
      log("barge_in", { how, line: S.curLine });
      try { Voice.speechLog("barge_in", { how, line: S.curLine }); } catch (_) {}
    } else if (S.state === "talking") {
      log("barge_in", { how, line: S.curLine });
      try { Voice.speechLog("barge_in", { how, line: S.curLine }); } catch (_) {}
    }
    userTurnBgm(true);
    setState("listening");
    clearTimeout(S.listenTimer);
    const arm = (ms, tries) => { S.listenTimer = setTimeout(() => {
      if (S.state !== "listening" || S.pending.length) return;
      const heard = (Mic.interim || "").trim();
      if (heard && Mic.isEcho(heard)) {
        try { Voice.speechLog("false_barge_echo", { heard: heard.slice(0, 40) }); } catch (_) {}
        log("false_barge", { reason: "echo" });
        S.falseBarge = true; S.cutPending = false; userTurnBgm(false); setState("speaking"); wake();
        return;
      }
      if (heard && tries > 0) return arm(2500, tries - 1);                 // まだ話している途中
      if (heard) return onUserText(heard, "voice");                          // 聞き取れたところまでで送る
      log("false_barge", {}); S.falseBarge = true; S.cutPending = false; userTurnBgm(false); setState("speaking"); wake();   // 物音だけ → 言いかけの文から言い直す
    }, ms); };
    arm(MANUAL_BARGE[how] ? 12000 : 4000, 2);
  }
  function onUserText(text, via) {
    if (!S.running || S.ended || !text.trim()) return;
    clearTimeout(S.listenTimer);
    if (Voice.speaking()) { S.cutPending = true; if (S.curLine != null && !S.cut && S.speakingKind === "line") S.cut = { line: S.curLine }; Voice.stop(); }
    add("me", text + (via === "voice" ? " 🎙" : ""));
    log("user_text", { text, via });
    S.pending.push(text); wake();
  }
  let wakeFn = null; function wake() { if (wakeFn) { const f = wakeFn; wakeFn = null; f(); } }
  function waitFor(ms) { return new Promise((r) => { const t = setTimeout(() => { wakeFn = null; r("timeout"); }, ms); wakeFn = () => { clearTimeout(t); r("wake"); }; }); }

  // ---------------- 表示 ----------------
  function add(cls, text) { const d = document.createElement("div"); d.className = "msg " + cls; if (text) d.textContent = text; $("log").appendChild(d); d.scrollIntoView({ block: "end", behavior: "smooth" }); return d; }
  function chip(el, cls, t) { const c = document.createElement("span"); c.className = "cue " + cls; c.textContent = t; el.appendChild(c); }
  function nowPlaying(kind, id) { const el = $("nowPlaying"); el.dataset[kind] = id || ""; el.textContent = (el.dataset.bgm ? "♪ BGM: " + el.dataset.bgm : "") + (el.dataset.sfx ? "　🔊 " + el.dataset.sfx : ""); }
  function setAI(ai) { if (!ai) return; $("aiBadge").textContent = ai.label + (ai.provider === "gemini" ? "（無料枠 " + ai.calls + "/" + ai.max_calls + "）" : ""); }

  const SFX_WAIT_CAP_SEC = 1.5;
  const SFX_GAP_MS = 250;
  // 同一行内で speech のあとに来る SFX を、その行の先頭（発話前）へ持ち上げる。声の途中で鳴らさない。
  function orderEventsForPlayback(evs) {
    const src = (evs || []).slice();
    const out = [];
    let i = 0;
    while (i < src.length) {
      if (src[i].kind === "return") { out.push(src[i++]); continue; }
      // 番組頭のジングル／BGM（line なし）は発話より前に、出現順のまま
      if (src[i].line == null && src[i].kind !== "speech") {
        while (i < src.length && src[i].line == null && src[i].kind !== "speech" && src[i].kind !== "return") {
          out.push(src[i++]);
        }
        continue;
      }
      const line = src[i].line;
      const block = [];
      while (i < src.length && src[i].kind !== "return") {
        if (src[i].line != null && line != null && src[i].line !== line) break;
        if (src[i].line == null && src[i].kind !== "pause" && block.some((e) => e.kind === "speech")) break;
        block.push(src[i++]);
      }
      const sfx = block.filter((e) => e.kind === "sfx");
      const bgm = block.filter((e) => e.kind === "bgm");
      const other = block.filter((e) => e.kind !== "sfx" && e.kind !== "bgm" && e.kind !== "speech" && e.kind !== "pause");
      const speechish = block.filter((e) => e.kind === "speech" || e.kind === "pause");
      out.push(...bgm, ...sfx, ...other, ...speechish);
    }
    return out;
  }
  async function playCue(ev, opts) {
    if (ev.kind === "music" || ev.autoplay_music) return;          // 商用曲は絶対に流さない
    const ack = (ok) => { if (ev.sound_n && S.sid) api("/api/sound_ack", { session_id: S.sid, n: ev.sound_n, played: !!ok }).catch(() => {}); };
    if (ev.kind === "sfx" && ev.url) {
      // 声の再生中には絶対に重ねない
      if (Voice.speaking()) {
        try { await Voice.waitSynthIdle(2000); } catch (_) {}
        while (Voice.speaking() && !S.cutPending) await sleep(40);
      }
      const waitCap = Math.min(SFX_WAIT_CAP_SEC, Math.max(0.15, +(ev.hold_sec || ev.dur || SFX_WAIT_CAP_SEC)));
      const res = await Mixer.playSfx(ev.url, ev.intensity || 0.9, ev.sfx_id || ev.label, { fadeAfterSec: waitCap });
      const ok = !!(res && res.ok);
      const dur = (res && res.duration) || 0;
      nowPlaying("sfx", ev.sfx_id || ev.label); setTimeout(() => nowPlaying("sfx", ""), 2500);
      ack(ok);
      log("sfx", { id: ev.sfx_id || ev.label, source: ev.source, duration: dur });
      try { Voice.speechLog("sfx_play", { id: ev.sfx_id || ev.label, source: ev.source || "cue", duration: +dur.toFixed(2), wait: waitCap }); } catch (_) {}
      // 鳴り終わり（または上限）まで待ってから短い間 → そのあと声
      const waitMs = Math.round(Math.min(waitCap, dur > 0 ? dur : waitCap) * 1000);
      await sleep(waitMs);
      if (!(opts && opts.skipGap)) await sleep(SFX_GAP_MS);
      return;
    }
    if (ev.kind === "bgm") {
      if (ev.action === "start" && ev.url) { const ok = await Mixer.startBgm(ev.url, (ev.volume || 1) * (ev.intensity || 1), ev.sfx_id || ev.label, ev.stem_url || ""); nowPlaying("bgm", ev.sfx_id || ev.label); ack(ok); log("bgm", { id: ev.sfx_id || ev.label }); }
      else if (ev.action === "gap" && ev.url) { const ok = await Mixer.startGap(ev.url, (ev.volume || 1) * (ev.intensity || 1), ev.sfx_id || ev.label, ev.stem_url || "", ev.hold_sec || 3); ack(ok); }
      else if (ev.action === "stop") { Mixer.stopBgm(0); nowPlaying("bgm", ""); }
      else if (ev.action === "fade_out") { Mixer.stopBgm(2.5); nowPlaying("bgm", ""); }
      else if (ev.action === "segment_dip") Mixer.segmentDip();
      // gap の hold は「黙って聴かせる」用。SFX とは別（声はまだ出ない前提）
      if (ev.action === "gap" && ev.hold_sec) await sleep(Math.min(ev.hold_sec, 6) * 1000);
      else if (ev.action === "start" && ev.hold_sec) await sleep(Math.min(ev.hold_sec, 2) * 1000);
    }
  }

  // 1回分の応答（イベントの列）を順に再生する。割り込まれたら {cut:true, rest} を返す
  async function perform(r, kind) {
    const d = add("host"); const body = document.createElement("span"); d.appendChild(body);
    const rawEvs = r.events || [];
    const evs = orderEventsForPlayback(rawEvs);
    if (r.prefetch) Voice.prefetch(r.prefetch);
    // 次クリップの audio URL も先読み（speech イベント自身 + prefetch）
    Voice.prefetch(evs.filter((e) => e.kind === "speech").map((e) => ({ text: e.text, audio: e.audio })));
    S.speakingKind = kind; S.curLine = kind === "line" ? r.line : null;
    S.sfxActiveUntil = 0;
    for (let i = 0; i < evs.length; i++) {
      const ev = evs[i];
      if (S.cutPending) { chip(body, "cut", "✂ ここで割り込み"); return { cut: true, rest: evs.slice(i), r, d, body }; }
      if (ev.kind === "speech") {
        // SFX の余韻が残っていれば待つ
        const left = (S.sfxActiveUntil || 0) - Date.now();
        if (left > 0) await sleep(left);
        const sp = document.createElement("span");
        setState("speaking");
        // 次の speech を先読み
        for (let j = i + 1; j < evs.length; j++) {
          if (evs[j].kind === "speech") { Voice.prefetch([{ text: evs[j].text, audio: evs[j].audio }]); break; }
        }
        // キャプション／ログは読み上げ開始（onstart）まで出さない
        // 声=阿井田 のときだけ MP3。AIが考える返事は端末の声（クリップ無し想定）
        const llmReply = kind === "reply" && replyMode() === "llm";
        const wantAida = Voice.useAida() && !llmReply;
        const audio = wantAida ? (ev.audio || null) : null;
        const res = await Voice.speak(ev.text, {
          audio,
          forceDevice: llmReply,
          onLog: () => { sp.textContent = ev.text + " "; if (!sp.parentNode) body.appendChild(sp); },
        });
        if (res === "cut") { chip(body, "cut", "✂ ここで割り込み"); return { cut: true, rest: evs.slice(i), r, d, body }; }
      } else if (ev.kind === "pause") { await sleep(Math.min(900, (ev.dur || 0.6) * 700)); }
      else if (ev.kind === "sfx") {
        const ai = ev.source === "reaction"; chip(body, (ai ? "ai" : "sfx") + " dev", (ai ? "🎛 反応の効果音: " : "🔊 ") + (ev.sfx_id || ev.label));
        const t0 = Date.now();
        await playCue(ev);
        S.sfxActiveUntil = Date.now(); // playCue 内で待ち済み
        log("sfx_gap", { id: ev.sfx_id || ev.label, waited_ms: Date.now() - t0 });
      } else if (ev.kind === "bgm") {
        if (ev.action === "start") chip(body, "bgm dev", "♪ " + (ev.sfx_id || ev.label));
        await playCue(ev);
      } else if (ev.kind === "return") chip(body, "ret", "↩ 台本へ");
    }
    if (r.ai) setAI(r.ai);
    if (r.interrupt) debugBox(d, r.interrupt);
    return { cut: false, r, d };
  }
  function debugBox(d, i) {
    const dt = document.createElement("details"); const sm = document.createElement("summary"); sm.textContent = "裏方（判定・効果音・戻り）";
    const pre = document.createElement("pre");
    const how = { ai: "AIが選んだ", ai_invalid: "AIのIDが無効→既定", ai_none: "AIが鳴らさないと判断", class: "判定に応じて（モック）" };
    pre.textContent = "判定: " + i["class"] + "（" + i.reason + "）" + (i.ai_class ? " / AIの判定: " + i.ai_class : "")
      + "\n効果音: " + (((i.dynamic_sfx || []).map((x) => x.sfx_id || x.label).join(", ")) || "なし") + (i.sfx ? "（" + (how[i.sfx.how] || i.sfx.how) + (i.sfx.blocked ? "・抑制: " + i.sfx.blocked : "") + "）" : "")
      + "\n会話: " + (i.held ? i.conversation_turn + "往復目（黙ったら台本へ）" : "この返事で台本へ") + (i.rewound ? " / 言いかけの行から言い直す" : "")
      + "\n戻りの一言: 「" + i.bridge + "」（" + i.return_source + "）→ 行#" + i.resume_pos;
    dt.append(sm, pre); d.appendChild(dt);
  }

  async function api(path, body) {
    const res = await fetch(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    const j = await res.json().catch(() => ({})); if (!res.ok) throw new Error(j.error || res.status); return j;
  }

  // ---------------- 会話（割り込み → 返事 → 黙ったら台本へ） ----------------
  async function converse() {
    let turns = 0;
    const maxTurns = Math.max(1, +$("setTurns").value || 3);
    while (S.pending.length && S.running) {
      const text = S.pending.shift();
      turns += 1;
      const last = turns >= maxTurns;
      setState("thinking"); userTurnBgm(true);
      const cut = S.cut; S.cut = null; S.cutPending = false;
      let r;
      try { r = await api("/api/interrupt", { session_id: S.sid, text, hold: !last, cut_line: cut ? cut.line : null }); }
      catch (e) { add("sys", "通信エラー：" + e.message + "（台本に戻ります）"); break; }
      log("reply", { text: r.text, cls: r.interrupt && r.interrupt["class"], held: r.interrupt && r.interrupt.held, ai: r.ai && r.ai.state, sfx: r.interrupt && r.interrupt.sfx });
      const p = await perform(r, "reply");
      if (p.cut) { if (!S.pending.length) await waitFor(6000); continue; }        // 返事の途中でまた話しかけられた
      if (!r.interrupt || !r.interrupt.held) { userTurnBgm(false); return; }        // 終わり・上限：返事＋戻りの一言まで言った
      // 会話待ち：BGMは小さく流したまま（ユーザーの番）
      setState("talking"); userTurnBgm(true);
      const win = Math.max(2, +$("setWindow").value || 6) * 1000;
      let until = Date.now() + win;
      while (Date.now() < until && !S.pending.length && S.running) {
        await waitFor(Math.max(50, until - Date.now()));
        if (S.state === "listening" && !S.pending.length) until = Math.max(until, Date.now() + 2500);     // 話している最中は待つ
      }
      if (!S.pending.length) break;
    }
    if (!S.running) return;
    S.cutPending = false;
    try { const r = await api("/api/resume", { session_id: S.sid }); log("resume", { text: r.text, source: r.return_source, resume_line: r.resume_line }); if (r.resumed) await perform(r, "bridge"); }
    catch (e) { add("sys", "通信エラー：" + e.message); }
    userTurnBgm(false);
  }

  // ---------------- 番組の進行 ----------------
  async function loop() {
    const my = ++S.loopId;
    let replay = null;            // 物音で止まったときに言い直す残り
    while (my === S.loopId && S.running && !S.ended) {
      if (S.paused) { await waitFor(1000); continue; }
      if (S.pending.length) { await converse(); replay = null; continue; }
      if (S.state === "listening") { await waitFor(500); continue; }
      if (replay && S.falseBarge) {
        S.falseBarge = false; S.cut = null; const rp = replay; replay = null;
        let events = (rp.rest || []).slice();
        const line = rp.r && rp.r.line;
        // 同じ行を先頭から何度も言い直さない（エコー連鎖でオープニングがループするのを防ぐ）
        if (line != null) {
          const n = S.lineReplayCount[line] || 0;
          if (n >= 1) {
            try { Voice.speechLog("replay_skip", { line, n }); } catch (_) {}
            log("replay_skip", { line, n });
            // 既に1回言い直した → 中断された speech を飛ばして続きへ
            if (events.length && events[0].kind === "speech") events = events.slice(1);
            if (!events.length) { replay = null; continue; }
          } else {
            S.lineReplayCount[line] = n + 1;
          }
        }
        const p = await perform(Object.assign({}, rp.r, { events, prefetch: null, interrupt: null }), "line");
        if (p.cut) { replay = p; await waitFor(4500); }
        continue;
      }
      let r;
      try { r = await api("/api/next", { session_id: S.sid }); }
      catch (e) { add("sys", "通信エラー：" + e.message + "（3秒後にやり直します）"); await sleep(3000); continue; }
      log("line", { line: r.line, text: r.text, done: r.done });
      const p = await perform(r, "line");
      if (p.cut) { replay = p; if (!S.pending.length) await waitFor(4500); continue; }
      if (r.done) { S.ended = true; setState("ended"); add("sys", "台本はここまで。「最初から」でもう一度。"); Mixer.stopBgm(3); break; }
      if (r.awaiting_listener) {
        setState("talking"); userTurnBgm(true);
        add("sys", "（問いかけ：" + r.wait_sec + "秒、話しかけを待ちます）");
        const until = Date.now() + (r.wait_sec + 2) * 1000;
        while (Date.now() < until && !S.pending.length) { await waitFor(until - Date.now()); if (S.state === "listening") await waitFor(3000); }
        if (!S.pending.length) {
          // 沈黙タイムアウト: 用意した返事モードなら silence_pool
          if (replyMode() === "prepared") {
            try {
              const sil = await api("/api/silence", { session_id: S.sid });
              if (sil && sil.events && sil.events.length) {
                log("silence", { text: sil.text, reply_mode: sil.reply_mode });
                await perform(sil, "reply");
              }
            } catch (e) { add("sys", "沈黙の返事エラー：" + e.message); }
          }
          userTurnBgm(false);
        }
      } else await sleep(250);
    }
  }

  async function start() {
    // unlock は click ハンドラ側で同期実行済み
    Mixer.ensure();
    try { if (Mixer.ensure().state === "suspended") await Mixer.ensure().resume(); } catch (_) {}
    const body = {
      engine: "narrator", script: $("script").value, llm: $("llm").value,
      scene_profile: $("setProfile").value, opening_style: $("setOpening").value, say_name: $("setName").checked,
      show_unapproved: $("setUnapproved").checked, reply_style: $("setReply").value,
      reply_mode: replyMode(),
    };
    $("startBtn").disabled = true; $("setupErr").textContent = "準備中…";
    try {
      await Voice.waitVoices(800);
      const r = await api("/api/start", body);
      S.sid = r.session_id; S.running = true; S.ended = false; S.paused = false; S.pending = []; S.cut = null; S.cutPending = false;
      S.lineReplayCount = {}; S.recentSpeech = []; S.bargeCooldownUntil = 0; S.aiSpeakUntil = 0;
      setAI(r.ai); log("start", { settings: r.settings });
      $("setup").classList.add("hidden"); $("stage").classList.remove("hidden"); $("bar").classList.remove("hidden");
      if (!$("settings").classList.contains("hidden")) { $("settings").classList.add("hidden"); $("gear").setAttribute("aria-expanded", "false"); }
      add("sys", "番組スタート");
      fetch("/static/sfx/catalog.json").then((x) => x.json()).then((c) => Mixer.preload(c.entries.filter((e) => e.kind === "sfx").map((e) => "/static/sfx/" + e.file))).catch(() => {});
      Mic.start(); loop();
      $("setupErr").textContent = "";
      requestAnimationFrame(syncBarPad);
    } catch (e) { $("setupErr").textContent = "エラー：" + e.message; }
    $("startBtn").disabled = false;
  }

  function reset() {
    S.running = false; S.loopId++; Voice.stop(); Mic.shutdown(); userTurnBgm(false); Mixer.stopBgm(0.5); wake();
    S.sid = null; S.pending = []; $("log").innerHTML = ""; $("nowText").textContent = "…"; nowPlaying("bgm", ""); nowPlaying("sfx", "");
    $("setup").classList.remove("hidden"); $("stage").classList.add("hidden"); $("bar").classList.add("hidden"); setState("idle");
    $("pauseBtn").textContent = "⏸ 一時停止";
    syncBarPad();
  }

  // ---------------- ボタン ----------------
  $("startBtn").onclick = () => {
    // iOS Safari: ユーザー操作の同期スタック内で speechSynthesis を解禁する
    Voice.unlock();
    start();
  };
  $("newBtn").onclick = reset;
  $("talkBtn").onclick = () => { if (S.state === "listening") Mic.pushEnd(); else Mic.pushStart(); };
  const bargeFromCaption = () => {
    if (!S.running || S.ended || S.paused) return;
    if (S.state === "speaking" || Voice.speaking() || aiSpeakingGate()) onSpeechStart("caption");
  };
  $("now").addEventListener("click", bargeFromCaption);
  $("now").addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); bargeFromCaption(); } });
  const sendText = () => { const t = $("text").value.trim(); if (!t) return; $("text").value = ""; onUserText(t, "text"); };
  $("sendBtn").onclick = sendText;
  $("text").addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.isComposing) { e.preventDefault(); sendText(); } });
  $("text").addEventListener("input", () => { if ($("text").value.trim() && (Voice.speaking() || S.state === "speaking")) onSpeechStart("typing"); });
  $("backBtn").onclick = () => {
    S.pending = []; clearTimeout(S.listenTimer);
    if (S.state === "listening" || S.state === "talking" || S.state === "thinking") {
      S.falseBarge = true; S.cutPending = false; setState("speaking");
    }
    userTurnBgm(false);
    wake();
  };
  $("pauseBtn").onclick = () => {
    S.paused = !S.paused; $("pauseBtn").textContent = S.paused ? "▶ 再開" : "⏸ 一時停止";
    if (S.paused) {
      if (Voice.speaking()) { S.cutPending = true; if (S.curLine != null && S.speakingKind === "line") S.cut = { line: S.curLine }; Voice.stop(); S.falseBarge = true; }
      userTurnBgm(true); // 一時停止中も設定どおり小さく／止める（下敷きは破棄しない）
      setState("paused");
    } else {
      S.cutPending = false; userTurnBgm(false); setState("speaking"); wake();
    }
  };
  $("vol").value = Math.round(Mixer.vol * 100);
  $("volVal").textContent = $("vol").value;
  $("vol").oninput = () => { Mixer.setVolume(+$("vol").value / 100); $("volVal").textContent = $("vol").value; };
  window.addEventListener("resize", syncBarPad);

  // ---------------- 起動時 ----------------
  function loadScripts() {
    return fetch("/api/scripts?all=" + ($("setUnapproved").checked ? 1 : 0)).then((x) => x.json()).then((j) => {
      const sel = $("script"), prev = sel.value || LS("script", ""); sel.innerHTML = "";
      const items = (j.items || []).filter((i) => !i.sample).concat((j.items || []).filter((i) => i.sample));
      for (const it of items) { const o = document.createElement("option"); o.value = it.value; o.textContent = it.title; sel.appendChild(o); }
      if ([...sel.options].some((o) => o.value === prev)) sel.value = prev;
      sel.onchange = () => setLS("script", sel.value);
    });
  }
  function showNotion(n) {
    if (!n) return;
    $("notionNote").textContent = n.running ? "同期中…" : (n.message || (n.synced ? "同期済み" : "未同期"));
    $("notionNote").style.color = (n.synced && !n.ok) || (!n.token_present) ? "#a04a1c" : "";
  }
  async function pollNotion(tries) {
    try {
      const n = (await (await fetch("/api/notion/status")).json()).notion;
      showNotion(n);
      if ((n.running || (!n.synced && n.token_present)) && tries > 0) { setTimeout(() => pollNotion(tries - 1), 1500); return; }
      if (n.synced) await loadScripts();
    } catch (_) {}
  }
  $("notionSync").onclick = async () => {
    $("notionSync").disabled = true; $("notionNote").textContent = "同期中…";
    try { const j = await api("/api/notion/sync", {}); showNotion(j.notion); await loadScripts(); }
    catch (e) { $("notionNote").textContent = "エラー：" + e.message; }
    $("notionSync").disabled = false;
  };

  fetch("/api/status").then((x) => x.json()).then((st) => {
    S.status = st; initSettings(st);
    const sel = $("llm"); sel.innerHTML = "";
    st.llm.options.filter((o) => o.value !== "xai").forEach((o) => {
      const e = document.createElement("option");
      e.value = o.value;
      e.textContent = LLM_SHORT[o.value] || o.label.split("（")[0].trim();
      sel.appendChild(e);
    });
    sel.value = LS("llm", st.llm.default === "xai" ? "mock" : st.llm.default);
    const note = () => {
      const o = st.llm.options.find((x) => x.value === sel.value);
      $("llmNote").textContent = o ? o.cost + (o.note ? "　" + o.note : "") + (sel.value === "gemini" ? "　うまくいかないとき（混雑・上限）は自動でモックの返事になります。" : "") : "";
      setLS("llm", sel.value);
    };
    sel.onchange = note; note();
    if (st.notion) showNotion(st.notion);
    return loadScripts().then(() => pollNotion(8));
  }).catch((e) => { $("setupErr").textContent = "サーバーに接続できません：" + e.message; });

  window.__tt = {
    S, Voice, Mic, Mixer, onUserText, onSpeechStart,
    events: () => S.events, state: () => S.state, unlock: () => Voice.unlock(),
    aiSpeakingGate, voiceBargeOn, orderEventsForPlayback, userTurnBgm, talkBgmMode,
  };
})();
