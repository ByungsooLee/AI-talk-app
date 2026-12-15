/* teatender /play — フリートーク */
(() => {
  const Mixer = window.TTMixer;
  const $ = (id) => document.getElementById(id);
  const LS = (k, d) => { try { const v = localStorage.getItem("ttp_" + k); return v == null ? d : v; } catch (_) { return d; } };
  const setLS = (k, v) => { try { localStorage.setItem("ttp_" + k, String(v)); } catch (_) {} };
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const DEF = {
    profile: "dandy", voice: "browser", lang: "ja", automic: "1", voicebarge: "0",
    talkbgm: "duck", sens: "5", window: "8", speechdbg: "0", rate: "92", pitch: "100",
    duration: "10",
  };
  const WRAP_LABEL = { ja: "締める", en: "Wrap up", ko: "마무리" };
  const SPEAKER_FALLBACK = {
    ja: { host: "ティーテンダー", guest: "あなた" },
    en: { host: "Host", guest: "You" },
    ko: { host: "진행자", guest: "나" },
  };
  const cfg = (k) => LS(k, DEF[k]);
  const STT = { ja: "ja-JP", en: "en-US", ko: "ko-KR" };
  const LANG_VOICE_PREFIX = { ja: "ja", en: "en", ko: "ko" };

  const S = {
    sid: null, running: false, ended: false, paused: false, state: "idle",
    pending: [], cutPending: false, events: [], loopId: 0, queued: [],
    status: null, lang: "ja", topicId: null, chunkIndex: 0, calls: 0,
    aiSpeakUntil: 0, bargeCooldownUntil: 0, recentSpeech: [], curSpeech: "",
    startedAt: 0, targetSec: 600, elapsedSec: 0, clockTimer: 0, wrapPending: false,
  };

  function fmtClock(sec) {
    const s = Math.max(0, Math.floor(sec || 0));
    const m = Math.floor(s / 60);
    const r = s % 60;
    return String(m).padStart(2, "0") + ":" + String(r).padStart(2, "0");
  }
  function syncClock() {
    const el = $("showClock");
    if (!el) return;
    let elapsed = S.elapsedSec || 0;
    if (S.running && S.startedAt) elapsed = Math.max(elapsed, (Date.now() - S.startedAt) / 1000);
    if (S.targetSec > 0) el.textContent = fmtClock(elapsed) + " / " + fmtClock(S.targetSec);
    else el.textContent = fmtClock(elapsed);
  }
  function startClock() {
    stopClock();
    syncClock();
    S.clockTimer = setInterval(syncClock, 1000);
  }
  function stopClock() {
    if (S.clockTimer) clearInterval(S.clockTimer);
    S.clockTimer = 0;
  }
  function applyTiming(r) {
    if (!r) return;
    if (r.target_sec != null) S.targetSec = +r.target_sec || 0;
    if (r.elapsed_sec != null) S.elapsedSec = +r.elapsed_sec || 0;
    syncClock();
  }

  function log(type, data) {
    const e = Object.assign({ type, t: Date.now() }, data || {});
    S.events.push(e);
    if (S.events.length > 400) S.events.shift();
  }
  function setState(st) {
    S.state = st;
    const map = { idle: "待機中", speaking: "ホスト発話中", listening: "聞いています", talking: "あなたの番", thinking: "考え中", paused: "一時停止", ended: "終了" };
    $("stateBadge").textContent = map[st] || st;
    $("stateBadge").className = "status " + st;
  }
  function speakerLabel(who) {
    const lang = S.lang || "ja";
    const fromStatus = S.status && S.status.freetalk && S.status.freetalk.speaker_labels;
    const pack = (fromStatus && fromStatus[lang]) || SPEAKER_FALLBACK[lang] || SPEAKER_FALLBACK.ja;
    if (who === "host") return pack.host || SPEAKER_FALLBACK.ja.host;
    if (who === "user" || who === "guest" || who === "me") return pack.guest || SPEAKER_FALLBACK.ja.guest;
    return "";
  }
  function add(who, text) {
    const d = document.createElement("div");
    const role = who === "user" ? "me" : who; // host | me | sys
    d.className = "msg " + role;
    d.setAttribute("data-who", role);
    if (role === "host" || role === "me") {
      const tag = document.createElement("span");
      tag.className = "msg-who";
      tag.textContent = speakerLabel(who);
      d.appendChild(tag);
      const body = document.createElement("div");
      body.className = "msg-body";
      if (text) body.textContent = text;
      d.appendChild(body);
      $("log").appendChild(d);
      $("log").scrollTop = $("log").scrollHeight;
      return body; // callers append into speech body
    }
    if (text) d.textContent = text;
    $("log").appendChild(d);
    $("log").scrollTop = $("log").scrollHeight;
    return d;
  }
  function setAI(ai) {
    if (!ai) return;
    $("aiBadge").textContent = (ai.label || "AI") + "　" + (ai.calls != null ? ai.calls + "/" + (ai.max_calls || "?") : "");
  }
  function fillSelect(sel, items, cur) {
    sel.innerHTML = "";
    for (const it of items || []) {
      const o = document.createElement("option");
      o.value = it.value; o.textContent = it.label || it.value;
      if (it.hint) o.title = it.hint;
      if (it.available === false) o.disabled = true;
      sel.appendChild(o);
    }
    if (cur != null && [...sel.options].some((o) => o.value === cur && !o.disabled)) sel.value = cur;
  }
  function syncBarPad() {
    const bar = $("bar");
    document.body.style.setProperty("--bar-h", bar.classList.contains("hidden") ? "0px" : (bar.offsetHeight + "px"));
  }
  function applySpeechDebug() {
    $("speechDebugBox").classList.toggle("hidden", !$("setSpeechDebug").checked);
  }
  function talkBgmMode() { return $("setTalkBgm").value === "mute" ? "mute" : "duck"; }
  function userTurnBgm(on) {
    if (on) Mixer.beginUserTurn(talkBgmMode());
    else Mixer.endUserTurn();
  }
  function voiceBargeOn() { return $("setVoiceBarge").checked; }
  function noteAiSpeech(text) {
    const t = (text || "").trim();
    S.aiSpeakUntil = Date.now() + 800;
    if (!t) return;
    S.curSpeech = t;
    S.recentSpeech.push(t);
    if (S.recentSpeech.length > 6) S.recentSpeech.shift();
  }
  function markAiSpeakEnd() { S.aiSpeakUntil = Date.now() + 450; }
  function aiSpeakingGate() {
    return Voice.speaking() || S.state === "speaking" || Date.now() < (S.aiSpeakUntil || 0);
  }
  function applyChunkLang(r) {
    const lang = r && r.lang;
    if (lang && STT[lang] && lang !== S.lang) {
      S.lang = lang;
      setLS("lang", lang);
      try { $("setLang").value = lang; $("setupLang").value = lang; } catch (_) {}
      try { Voice.refreshTtsVoices(); } catch (_) {}
      try { Mic.setLang(lang); } catch (_) {}
      log("lang_sync", { lang });
    }
  }

  // ---- Voice ----
  const Voice = (() => {
    let resolveCur = null, cancelled = false, aidaEl = null, utterKeep = [];
    const speechDbg = [];
    const sayText = (t) => String(t || "").replace(/teatender/gi, "ティーテンダー").trim();
    function provider() { return $("setVoice").value || "browser"; }
    function speechLog(msg, data) {
      const line = "[" + new Date().toISOString().slice(11, 23) + "] " + msg + (data ? " " + JSON.stringify(data) : "");
      speechDbg.push(line); if (speechDbg.length > 200) speechDbg.shift();
      if ($("setSpeechDebug").checked) {
        $("speechDebugLog").textContent = speechDbg.join("\n");
        $("speechDebugLog").scrollTop = $("speechDebugLog").scrollHeight;
      }
    }
    function langCode() { return STT[S.lang] || "ja-JP"; }
    function voicesForLang() {
      if (!window.speechSynthesis) return [];
      const pref = LANG_VOICE_PREFIX[S.lang] || "ja";
      return (speechSynthesis.getVoices() || []).filter((v) => (v.lang || "").toLowerCase().startsWith(pref));
    }
    function scoreVoice(v) {
      const n = v.name || "";
      let s = 0;
      if (v.localService) s += 40;
      if (/Enhanced|Premium|Natural|拡張|高品質|プレミアム|Google/i.test(n)) s += 100;
      if (/Compact|圧縮/i.test(n)) s -= 30;
      return s;
    }
    function pickVoice() {
      const vs = voicesForLang();
      if (!vs.length) return null;
      const key = "ttsv_" + S.lang;
      const pref = LS(key, "") || cfg("ttsv");
      if (pref) {
        const hit = vs.find((v) => v.name === pref) || vs.find((v) => v.voiceURI === pref);
        if (hit) return hit;
      }
      return vs.slice().sort((a, b) => scoreVoice(b) - scoreVoice(a))[0] || null;
    }
    function refreshTtsVoices() {
      const sel = $("setTtsVoice"); if (!sel) return;
      const key = "ttsv_" + S.lang;
      const prev = LS(key, "");
      const vs = voicesForLang().slice().sort((a, b) => scoreVoice(b) - scoreVoice(a));
      sel.innerHTML = "";
      const auto = document.createElement("option"); auto.value = ""; auto.textContent = "自動（高品質優先）"; sel.appendChild(auto);
      for (const v of vs) {
        const o = document.createElement("option");
        o.value = v.name;
        o.textContent = v.name + (/Enhanced|Premium|Natural|拡張|高品質|プレミアム/i.test(v.name) ? " ★" : "");
        sel.appendChild(o);
      }
      if ([...sel.options].some((o) => o.value === prev)) sel.value = prev;
    }
    function unlock() {
      try {
        const a = new Audio();
        a.muted = true;
        a.src = "data:audio/wav;base64,UklGRiQAAABXQVZFZm10IBAAAAABAAEAESsAACJWAAACABAAZGF0YQAAAAA=";
        const p = a.play();
        if (p && p.then) p.then(() => { try { a.pause(); } catch (_) {} }).catch(() => {});
        aidaEl = aidaEl || a;
      } catch (_) {}
      if (!window.speechSynthesis) return;
      try {
        speechSynthesis.getVoices();
        if (/iPad|iPhone|iPod/.test(navigator.userAgent)) {
          const u = new SpeechSynthesisUtterance("\u200B");
          u.volume = 0; utterKeep.push(u); speechSynthesis.speak(u);
        }
      } catch (_) {}
      speechLog("unlock", { lang: S.lang });
    }
    function stopAida() {
      if (!aidaEl) return;
      try { aidaEl.onended = null; aidaEl.pause(); aidaEl.currentTime = 0; } catch (_) {}
    }
    function speakAida(url, onStart) {
      return new Promise((resolve) => {
        if (cancelled) return resolve("cut");
        const a = new Audio(url);
        aidaEl = a;
        let done = false;
        const finish = (st) => { if (done) return; done = true; resolveCur = null; resolve(st); };
        resolveCur = () => { stopAida(); finish("cut"); };
        a.onplay = () => { if (onStart) onStart(); };
        a.onended = () => finish(cancelled ? "cut" : "done");
        a.onerror = () => finish("fallback");
        const p = a.play();
        if (p && p.catch) p.catch(() => finish("fallback"));
      });
    }
    function speakBrowser(text, onStart) {
      return new Promise(async (resolve) => {
        if (cancelled) return resolve("cut");
        if (!window.speechSynthesis) {
          if (onStart) onStart();
          await sleep(Math.min(8000, text.length * 80));
          return resolve("done");
        }
        const syn = speechSynthesis;
        const u = new SpeechSynthesisUtterance(text);
        u.lang = langCode();
        const picked = pickVoice();
        if (picked) { u.voice = picked; u.lang = picked.lang || u.lang; }
        u.rate = Math.max(0.7, Math.min(1.3, (+cfg("rate") || 92) / 100));
        u.pitch = Math.max(0.7, Math.min(1.4, (+cfg("pitch") || 100) / 100));
        utterKeep.push(u);
        let finished = false;
        const finish = (st) => { if (finished) return; finished = true; resolveCur = null; resolve(st); };
        resolveCur = () => finish("cut");
        u.onstart = () => { if (onStart) onStart(); };
        u.onend = () => finish(cancelled ? "cut" : "done");
        u.onerror = () => finish(cancelled ? "cut" : "done");
        try { syn.speak(u); } catch (_) { finish("done"); }
      });
    }
    async function speakGemini(text, onStart) {
      try {
        const res = await fetch("/api/tts?voice=gemini_tts&text=" + encodeURIComponent(text));
        if (!res.ok) return "fallback";
        const blob = await res.blob();
        const url = URL.createObjectURL(blob);
        const r = await speakAida(url, onStart);
        URL.revokeObjectURL(url);
        return r;
      } catch (_) { return "fallback"; }
    }
    async function speak(text, opts) {
      const say = sayText(text); if (!say) return "done";
      const how = provider();
      const audio = opts && opts.audio;
      cancelled = false;
      Mixer.narration("voice", true);
      const onCap = (src) => {
        noteAiSpeech(text);
        $("nowText").textContent = text;
        $("now").classList.remove("cut");
        speechLog("line", { voice_src: src, lang: S.lang, chunk: S.chunkIndex, calls: S.calls, topic: S.topicId, text: text.slice(0, 40) });
        log("speak", { text, voice_src: src, lang: S.lang, chunk_index: S.chunkIndex, calls: S.calls, topic_id: S.topicId });
        if (opts && opts.onLog) opts.onLog();
      };
      let r = "done";
      try {
        if (how === "aida" && audio && S.lang === "ja") {
          r = await speakAida(audio, () => onCap("aida"));
          if (r === "fallback") r = await speakBrowser(say, () => onCap("device"));
        } else if (how === "gemini_tts") {
          r = await speakGemini(say, () => onCap("gemini_tts"));
          if (r === "fallback") r = await speakBrowser(say, () => onCap("device"));
        } else {
          r = await speakBrowser(say, () => onCap("device"));
        }
      } finally {
        Mixer.narration("voice", false);
        markAiSpeakEnd();
      }
      return r;
    }
    function stop() {
      cancelled = true;
      stopAida();
      if (window.speechSynthesis) try { speechSynthesis.cancel(); } catch (_) {}
      if (resolveCur) { const r = resolveCur; resolveCur = null; r("cut"); }
      Mixer.narration("voice", false);
    }
    async function tryListen() {
      const samples = {
        ja: "こんばんは。teatender です。少しだけお付き合いください。",
        en: "Hello. This is teatender. Let's talk for a little while.",
        ko: "안녕하세요. teatender 입니다. 잠깐 이야기해 볼까요.",
      };
      return speak(samples[S.lang] || samples.ja, {});
    }
    return {
      speak, stop, unlock, refreshTtsVoices, tryListen, speechLog,
      speaking: () => !!resolveCur,
      clearSpeechDebug: () => { speechDbg.length = 0; $("speechDebugLog").textContent = ""; },
      getSpeechDebug: () => speechDbg.slice(),
    };
  })();

  // ---- Mic ----
  const Mic = (() => {
    const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
    let rec = null, stream = null, analyser = null, vadTimer = 0, above = 0, interim = "", wantRec = false, manual = false;
    function micLog(m, d) { try { Voice.speechLog("mic_" + m, d); } catch (_) {} }
    function normEcho(s) { return (s || "").replace(/[、。！？!?\s「」『』（）()・…\-ー]/g, ""); }
    function fuzzyAgainst(hay, needle) {
      const cur = normEcho(hay); const h = normEcho(needle);
      if (!cur || h.length < 2) return false;
      if (cur.includes(h) || h.includes(cur)) return true;
      if (h.length >= 3 && cur.includes(h.slice(0, Math.min(h.length, 8)))) return true;
      let hit = 0; for (let i = 0; i + 1 < h.length; i++) if (cur.includes(h.slice(i, i + 2))) hit++;
      return h.length > 3 && hit / (h.length - 1) > 0.65;
    }
    function isEcho(heard) {
      if (fuzzyAgainst(S.curSpeech, heard)) return true;
      for (let i = S.recentSpeech.length - 1; i >= 0; i--) {
        if (fuzzyAgainst(S.recentSpeech[i], heard)) return true;
      }
      return false;
    }
    async function startVad() {
      if (stream) return;
      try {
        stream = await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true } });
        const ctx = Mixer.ensure();
        const src = ctx.createMediaStreamSource(stream);
        analyser = ctx.createAnalyser(); analyser.fftSize = 512;
        src.connect(analyser);
        const data = new Uint8Array(analyser.frequencyBinCount);
        const tick = () => {
          if (!analyser) return;
          analyser.getByteTimeDomainData(data);
          let sum = 0; for (const v of data) { const n = (v - 128) / 128; sum += n * n; }
          const rms = Math.sqrt(sum / data.length);
          const sens = (+$("setSens").value || 5) / 10;
          const thr = 0.02 + (1 - sens) * 0.06;
          $("meterFill").style.width = Math.min(100, Math.round(rms * 400)) + "%";
          if (rms > thr) {
            above += 1;
            if (above >= 3 && voiceBargeOn() && aiSpeakingGate() && Date.now() > S.bargeCooldownUntil) {
              onSpeechStart("vad");
            }
          } else above = 0;
          vadTimer = requestAnimationFrame(tick);
        };
        vadTimer = requestAnimationFrame(tick);
      } catch (e) {
        $("micNote").textContent = "マイク不可";
        log("mic_error", { e: String(e) });
      }
    }
    function startRec() {
      if (!SR || !wantRec) return;
      if (rec) return;
      rec = new SR();
      rec.lang = STT[S.lang] || "ja-JP";
      rec.continuous = true; rec.interimResults = true;
      rec.onresult = (ev) => {
        let fin = ""; interim = "";
        for (let i = ev.resultIndex; i < ev.results.length; i++) {
          const t = ev.results[i][0].transcript;
          if (ev.results[i].isFinal) fin += t; else interim += t;
        }
        const heard = (fin || interim).trim();
        if (heard && isEcho(heard)) {
          micLog("ignored_echo", { heard: heard.slice(0, 80) });
          log("echo_ignored", { heard });
          return;
        }
        const gate = aiSpeakingGate();
        // 既定: AI発話中は声の結果を無視（ボタン／字幕タップのみ割り込み可）
        if (gate && !voiceBargeOn() && !manual) {
          micLog("ignored_during_ai", { heard: (heard || "").slice(0, 40) });
          return;
        }
        if (gate && voiceBargeOn() && !manual) {
          if (fin.trim()) {
            onSpeechStart("stt");
            interim = "";
            onUserText(fin.trim(), "voice");
          } else if (interim.trim().length >= 4) {
            onSpeechStart("stt");
          }
          return;
        }
        if (interim.trim().length >= 2) onSpeechStart("stt");
        if (fin.trim()) { interim = ""; onUserText(fin.trim(), "voice"); }
      };
      rec.onerror = (e) => {
        micLog("error", { error: e.error });
        if (e.error === "not-allowed") {
          wantRec = false;
          $("micNote").textContent = "マイクが許可されていません";
        }
      };
      rec.onend = () => {
        rec = null;
        if (wantRec && S.running && !S.ended) setTimeout(startRec, 200);
      };
      try { rec.start(); micLog("rec_start", { lang: rec.lang }); } catch (_) {}
    }
    async function start() {
      await startVad();
      if ($("setAutoMic").checked) { wantRec = true; startRec(); }
    }
    function setLang(lang) {
      if (rec) {
        try { rec.lang = STT[lang] || "ja-JP"; } catch (_) {}
      }
    }
    function shutdown() {
      wantRec = false; manual = false;
      cancelAnimationFrame(vadTimer); vadTimer = 0;
      try { if (rec) rec.stop(); } catch (_) {}
      rec = null;
      if (stream) stream.getTracks().forEach((t) => t.stop());
      stream = null; analyser = null;
    }
    function pushStart() {
      manual = true;
      setState("listening"); userTurnBgm(true);
      wantRec = true;
      startVad().then(() => startRec());
      onSpeechStart("button");
    }
    function pushEnd() {
      manual = false;
      if (interim.trim()) { const t = interim.trim(); interim = ""; onUserText(t, "voice"); }
      else setState("talking");
      if (!$("setAutoMic").checked) wantRec = false;
    }
    return { start, shutdown, pushStart, pushEnd, setLang, isEcho, get interim() { return interim; } };
  })();

  function onSpeechStart(how) {
    if (!S.running || S.ended || S.paused) return;
    if (!voiceBargeOn() && how === "vad") return;
    if (how !== "button" && how !== "caption" && how !== "typing" && how !== "stt" && !voiceBargeOn()) return;
    if (how === "stt" && !voiceBargeOn() && !(S.state === "talking" || S.state === "listening")) return;
    if (aiSpeakingGate() || S.state === "speaking") {
      S.cutPending = true;
      Voice.stop();
      log("barge_in", { how, chunk: S.chunkIndex });
      setState("listening");
      userTurnBgm(true);
      S.bargeCooldownUntil = Date.now() + 1200;
    }
  }
  function onUserText(text, how) {
    if (!text || !S.running) return;
    if (how === "voice" && Mic.isEcho(text)) {
      log("echo_ignored", { heard: text, how });
      return;
    }
    add("user", text);
    S.pending.push(text);
    S.cutPending = false;
    log("user_text", { text, how });
    setState("thinking");
    wake();
  }

  let wakeFn = null;
  function wake() { if (wakeFn) wakeFn(); }
  function waitFor(ms) {
    return new Promise((r) => {
      const t = setTimeout(() => { wakeFn = null; r("timeout"); }, ms);
      wakeFn = () => { clearTimeout(t); r("wake"); };
    });
  }

  async function api(path, body) {
    const res = await fetch(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body || {}) });
    const j = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(j.error || res.status);
    return j;
  }

  async function performChunk(r) {
    applyChunkLang(r);
    applyTiming(r);
    const d = add("host");
    const body = document.createElement("span");
    d.appendChild(body);
    S.chunkIndex = r.chunk_index || S.chunkIndex;
    S.calls = r.calls || S.calls;
    setAI(r.ai);
    log("ai", { provider: r.ai && r.ai.provider, state: r.ai && r.ai.state, reason: r.ai && r.ai.reason, calls: r.calls, wrap: r.wrap_mode });
    for (const ev of r.events || []) {
      if (S.cutPending) return { cut: true };
      if (ev.kind === "jingle") {
        setState("speaking");
        $("nowText").textContent = "…";
        try {
          if (ev.bgm_url) await Mixer.startBgm(ev.bgm_url, 0.65, "intro_bgm");
        } catch (_) {}
        const waitMs = Math.max(1800, Math.round((+ev.wait_sec || 2.4) * 1000));
        let played = 0;
        try {
          const sfx = await Mixer.playSfx(ev.url || "/static/sfx/self/jingle_short.wav", 0.9, "jingle_intro",
            { fadeAfterSec: Math.min(2.6, (+ev.wait_sec || 2.4) + 0.2) });
          played = (sfx && sfx.duration) ? sfx.duration * 1000 : 0;
        } catch (_) {}
        await sleep(Math.max(waitMs, Math.min(2800, played || waitMs)));
        log("jingle", { wait_ms: waitMs, played_ms: Math.round(played) });
        continue;
      }
      if (ev.kind === "speech") {
        setState("speaking");
        const wantAida = ($("setVoice").value === "aida" || !!ev.audio) && S.lang === "ja";
        const res = await Voice.speak(ev.text, {
          audio: wantAida ? ev.audio : null,
          onLog: () => { body.textContent = (body.textContent || "") + ev.text + " "; },
        });
        if (res === "cut") return { cut: true };
      }
    }
    return { cut: false };
  }

  async function clearCutIfSilent(ms) {
    await waitFor(ms);
    if (!S.pending.length && S.cutPending) {
      S.cutPending = false;
      userTurnBgm(false);
      setState("speaking");
      log("cut_timeout_resume", {});
    }
  }

  async function loop() {
    const my = ++S.loopId;
    while (my === S.loopId && S.running && !S.ended) {
      if (S.paused) { await waitFor(800); continue; }
      if (S.pending.length) {
        const text = S.pending.shift();
        setState("thinking"); userTurnBgm(true);
        S.cutPending = false;
        let r;
        try {
          r = await api("/api/freetalk/chunk", {
            session_id: S.sid, text, lang: S.lang, wrap_up: S.wrapPending || undefined,
          });
          S.wrapPending = false;
        }
        catch (e) { add("sys", "通信エラー：" + e.message); await sleep(1500); continue; }
        log("chunk", { chunk_index: r.chunk_index, phase: r.phase, calls: r.calls, lang: r.lang, wrap: r.wrap_mode, elapsed: r.elapsed_sec });
        userTurnBgm(false);
        const p = await performChunk(r);
        if (p.cut) { if (!S.pending.length) await clearCutIfSilent(4000); continue; }
        if (r.done) { S.ended = true; setState("ended"); add("sys", "きょうはここまで。"); Mixer.stopBgm(2); break; }
        if (r.awaiting_listener) {
          setState("talking"); userTurnBgm(true);
          const until = Date.now() + (Math.max(2, +$("setWindow").value || 8) * 1000);
          while (Date.now() < until && !S.pending.length && S.running) {
            await waitFor(Math.max(50, until - Date.now()));
            if (S.state === "listening") await waitFor(2000);
          }
          if (!S.pending.length) {
            S.cutPending = false;
            userTurnBgm(false);
            try {
              const cont = await api("/api/freetalk/chunk", { session_id: S.sid, silence: true, lang: S.lang });
              log("chunk", { chunk_index: cont.chunk_index, phase: cont.phase, silence: true, calls: cont.calls });
              await performChunk(cont);
              if (cont.done) { S.ended = true; setState("ended"); add("sys", "きょうはここまで。"); Mixer.stopBgm(2); break; }
            } catch (e) { add("sys", "エラー：" + e.message); }
          }
        }
        continue;
      }
      // continue show (or play queued opening chunk)
      let r = (S.queued && S.queued.shift()) || null;
      if (!r) {
        setState("thinking");
        try {
          r = await api("/api/freetalk/chunk", {
            session_id: S.sid, lang: S.lang, wrap_up: S.wrapPending || undefined,
          });
          S.wrapPending = false;
        }
        catch (e) { add("sys", "通信エラー：" + e.message); await sleep(2000); continue; }
      }
      log("chunk", { chunk_index: r.chunk_index, phase: r.phase, calls: r.calls, lang: r.lang, wrap: r.wrap_mode, elapsed: r.elapsed_sec });
      api("/api/freetalk/prefetch", { session_id: S.sid }).catch(() => {});
      const p = await performChunk(r);
      if (p.cut) { if (!S.pending.length) await clearCutIfSilent(4000); continue; }
      if (r.done) { S.ended = true; setState("ended"); add("sys", "きょうはここまで。"); Mixer.stopBgm(2); break; }
      if (r.awaiting_listener) {
        setState("talking"); userTurnBgm(true);
        add("sys", "（あなたの意見を待っています）");
        const until = Date.now() + (Math.max(2, +$("setWindow").value || 8) * 1000);
        while (Date.now() < until && !S.pending.length && S.running) {
          await waitFor(Math.max(50, until - Date.now()));
          if (S.state === "listening") await waitFor(2000);
        }
        if (!S.pending.length) {
          S.cutPending = false;
          userTurnBgm(false);
          try {
            const cont = await api("/api/freetalk/chunk", { session_id: S.sid, silence: true, lang: S.lang });
            await performChunk(cont);
            if (cont.done) { S.ended = true; setState("ended"); Mixer.stopBgm(2); break; }
          } catch (_) {}
        }
      } else await sleep(200);
    }
  }

  async function start() {
    Mixer.ensure();
    try { if (Mixer.ensure().state === "suspended") await Mixer.ensure().resume(); } catch (_) {}
    S.lang = $("setupLang").value || $("setLang").value || "ja";
    setLS("lang", S.lang);
    $("setLang").value = S.lang;
    const topicId = $("setupTopic").value || "random";
    S.topicId = topicId;
    $("startBtn").disabled = true; $("setupErr").textContent = "準備中…";
    try {
      const targetMin = +($("setDuration") && $("setDuration").value);
      const r = await api("/api/start", {
        engine: "freetalk", lang: S.lang, topic_id: topicId, llm: $("llm").value || "mock",
        target_min: Number.isFinite(targetMin) ? targetMin : 10,
      });
      S.sid = r.session_id; S.running = true; S.ended = false; S.paused = false; S.pending = []; S.cutPending = false;
      S.recentSpeech = []; S.curSpeech = ""; S.aiSpeakUntil = 0; S.bargeCooldownUntil = 0;
      S.wrapPending = false; S.startedAt = Date.now();
      S.chunkIndex = r.chunk_index || 1; S.calls = r.calls || 1;
      applyChunkLang(r); applyTiming(r); startClock();
      setAI(r.ai); log("start", { settings: r.settings, topic: r.topic, target_sec: r.target_sec });
      $("setup").classList.add("hidden"); $("stage").classList.remove("hidden"); $("bar").classList.remove("hidden");
      $("wrapBtn").textContent = WRAP_LABEL[S.lang] || WRAP_LABEL.ja;
      add("sys", "フリートーク開始：" + ((r.topic && r.topic.title) || "") + " / " + S.lang);
      S.queued = [r];
      Mic.start();
      loop();
      $("setupErr").textContent = "";
      requestAnimationFrame(syncBarPad);
    } catch (e) { $("setupErr").textContent = "エラー：" + e.message; }
    $("startBtn").disabled = false;
  }

  function reset() {
    S.running = false; S.loopId++; Voice.stop(); Mic.shutdown(); userTurnBgm(false); Mixer.stopBgm(0.5); wake();
    stopClock(); S.wrapPending = false;
    S.sid = null; S.pending = []; $("log").innerHTML = ""; $("nowText").textContent = "…";
    $("setup").classList.remove("hidden"); $("stage").classList.add("hidden"); $("bar").classList.add("hidden");
    setState("idle"); syncBarPad();
  }

  function initSettings(st) {
    S.status = st;
    fillSelect($("setProfile"), st.settings.scene_profiles, cfg("profile"));
    fillSelect($("setVoice"), st.voices.options, cfg("voice") || st.voices.default || "browser");
    fillSelect($("setLang"), st.langs || [], cfg("lang") || st.default_lang || "ja");
    fillSelect($("setupLang"), st.langs || [], cfg("lang") || "ja");
    const ft = st.freetalk || {};
    const langKey = cfg("lang") || "ja";
    const durOpts = (ft.target_options || []).map((o) => ({
      value: String(o.value),
      label: (o.label && (o.label[langKey] || o.label.ja || o.label.en)) || String(o.value),
    }));
    fillSelect($("setDuration"), durOpts, cfg("duration") || String(ft.default_target_min != null ? ft.default_target_min : 10));
    $("wrapBtn").textContent = WRAP_LABEL[langKey] || WRAP_LABEL.ja;
    $("setAutoMic").checked = cfg("automic") === "1";
    $("setVoiceBarge").checked = cfg("voicebarge") === "1";
    $("setTalkBgm").value = cfg("talkbgm") === "mute" ? "mute" : "duck";
    $("setSpeechDebug").checked = cfg("speechdbg") === "1";
    $("setSens").value = cfg("sens"); $("sensVal").textContent = cfg("sens");
    $("setWindow").value = cfg("window");
    $("setRate").value = cfg("rate"); $("rateVal").textContent = (+cfg("rate") / 100).toFixed(2);
    $("setPitch").value = cfg("pitch"); $("pitchVal").textContent = (+cfg("pitch") / 100).toFixed(2);
    $("voiceCredit").textContent = (st.voices && st.voices.credit) || "";
    applySpeechDebug();
    S.lang = $("setLang").value || "ja";
    Voice.refreshTtsVoices();
    syncBrowserVoiceOpts();
    voiceBadge();

    const topics = (st.topics && st.topics.items) || [];
    const tsel = $("setupTopic");
    tsel.innerHTML = "";
    const rnd = document.createElement("option"); rnd.value = "random"; rnd.textContent = "おまかせ（ランダム）"; tsel.appendChild(rnd);
    for (const t of topics) {
      const o = document.createElement("option");
      o.value = t.id; o.textContent = t.title;
      tsel.appendChild(o);
    }
    $("topicSourceNote").textContent = "話題ソース: " + ((st.topics && st.topics.source) || "—")
      + (st.topics && st.topics.error ? "（Notionエラー→スナップショット）" : "");

    const save = () => {
      setLS("profile", $("setProfile").value);
      setLS("voice", $("setVoice").value);
      setLS("lang", $("setLang").value);
      setLS("automic", $("setAutoMic").checked ? 1 : 0);
      setLS("voicebarge", $("setVoiceBarge").checked ? 1 : 0);
      setLS("talkbgm", $("setTalkBgm").value === "mute" ? "mute" : "duck");
      setLS("sens", $("setSens").value); setLS("window", $("setWindow").value);
      setLS("duration", $("setDuration").value);
      setLS("speechdbg", $("setSpeechDebug").checked ? 1 : 0);
      setLS("rate", $("setRate").value); setLS("pitch", $("setPitch").value);
      setLS("ttsv_" + ($("setLang").value || "ja"), $("setTtsVoice").value);
      $("sensVal").textContent = $("setSens").value;
      $("rateVal").textContent = (+$("setRate").value / 100).toFixed(2);
      $("pitchVal").textContent = (+$("setPitch").value / 100).toFixed(2);
      S.lang = $("setLang").value || S.lang;
      $("setupLang").value = S.lang;
      $("wrapBtn").textContent = WRAP_LABEL[S.lang] || WRAP_LABEL.ja;
      Voice.refreshTtsVoices();
      syncBrowserVoiceOpts(); voiceBadge(); applySpeechDebug();
    };
    ["setProfile", "setVoice", "setLang", "setAutoMic", "setVoiceBarge", "setTalkBgm", "setSens", "setWindow", "setDuration", "setSpeechDebug", "setTtsVoice", "setRate", "setPitch"]
      .forEach((id) => $(id).addEventListener("change", save));
    $("setupLang").addEventListener("change", () => {
      $("setLang").value = $("setupLang").value; setLS("lang", $("setupLang").value); S.lang = $("setupLang").value;
      $("wrapBtn").textContent = WRAP_LABEL[S.lang] || WRAP_LABEL.ja;
      Voice.refreshTtsVoices();
    });
    $("ttsTry").onclick = () => { Voice.unlock(); Voice.tryListen(); };
    $("speechDebugCopy").onclick = () => navigator.clipboard.writeText(Voice.getSpeechDebug().join("\n")).catch(() => {});
    $("speechDebugClear").onclick = () => Voice.clearSpeechDebug();
    $("vol").value = Math.round(Mixer.vol * 100);
    $("volVal").textContent = $("vol").value;
    $("vol").oninput = () => { Mixer.setVolume(+$("vol").value / 100); $("volVal").textContent = $("vol").value; };

    const llm = $("llm"); llm.innerHTML = "";
    (st.llm.options || []).filter((o) => o.value !== "xai").forEach((o) => {
      const e = document.createElement("option");
      e.value = o.value; e.textContent = o.label; llm.appendChild(e);
    });
    const gem = (st.llm.options || []).find((x) => x.value === "gemini");
    const preferred = (gem && gem.key_present) ? "gemini" : (st.llm.default === "xai" ? "mock" : (st.llm.default || "mock"));
    let saved = null;
    try { saved = localStorage.getItem("ttp_llm"); } catch (_) {}
    // 古い既定 mock が残っていても、サーバーが gemini 既定かつキーありなら gemini に寄せる（ユーザーが⚙で mock を選んだら ttp_llm_user=1）
    if (saved === "mock" && preferred === "gemini" && LS("llm_user", "") !== "1") {
      saved = "gemini";
      setLS("llm", "gemini");
    }
    if (saved && [...llm.options].some((o) => o.value === saved)) llm.value = saved;
    else llm.value = preferred;
    const note = () => {
      const o = (st.llm.options || []).find((x) => x.value === llm.value);
      $("llmNote").textContent = o ? (o.cost || "") + (o.note ? "　" + o.note : "") : "";
      setLS("llm", llm.value);
    };
    llm.onchange = () => { setLS("llm_user", "1"); note(); };
    note();
  }
  function syncBrowserVoiceOpts() {
    const v = $("setVoice").value || "browser";
    $("browserVoiceOpts").classList.toggle("hidden", v !== "browser" && v !== "aida");
  }
  function voiceBadge() {
    const o = $("setVoice").selectedOptions[0];
    $("voiceBadge").textContent = "声: " + (o ? o.textContent.replace(/（.*$/, "") : "—") + " / " + (S.lang || "");
  }

  // gear
  $("gear").onclick = () => {
    const open = $("settings").classList.toggle("hidden");
    $("gear").setAttribute("aria-expanded", open ? "false" : "true");
  };

  $("startBtn").onclick = () => { Voice.unlock(); start(); };
  $("newBtn").onclick = reset;
  $("talkBtn").onclick = () => { if (S.state === "listening") Mic.pushEnd(); else { if (Voice.speaking()) onSpeechStart("button"); Mic.pushStart(); } };
  $("now").addEventListener("click", () => onSpeechStart("caption"));
  $("sendBtn").onclick = () => { const t = $("text").value.trim(); if (!t) return; $("text").value = ""; onUserText(t, "text"); };
  $("text").addEventListener("keydown", (e) => { if (e.key === "Enter" && !e.isComposing) { e.preventDefault(); $("sendBtn").click(); } });
  $("backBtn").onclick = () => { S.pending = []; S.cutPending = false; userTurnBgm(false); setState("speaking"); wake(); };
  $("wrapBtn").onclick = async () => {
    if (!S.running || S.ended) return;
    S.wrapPending = true;
    add("sys", (WRAP_LABEL[S.lang] || "締める") + "…");
    try { await api("/api/freetalk/wrap", { session_id: S.sid }); } catch (_) {}
    S.cutPending = false;
    userTurnBgm(false);
    setState("speaking");
    wake();
  };
  $("pauseBtn").onclick = () => {
    S.paused = !S.paused; $("pauseBtn").textContent = S.paused ? "▶ 再開" : "⏸ 一時停止";
    if (S.paused) { if (Voice.speaking()) { S.cutPending = true; Voice.stop(); } userTurnBgm(true); setState("paused"); }
    else { S.cutPending = false; userTurnBgm(false); setState("speaking"); wake(); }
  };
  $("notionSync").onclick = async () => {
    $("notionNote").textContent = "更新中…";
    try {
      const j = await api("/api/topics", { refresh: true });
      $("topicSourceNote").textContent = "話題ソース: " + (j.source || "");
      const tsel = $("setupTopic"); const keep = tsel.value;
      tsel.innerHTML = "";
      const rnd = document.createElement("option"); rnd.value = "random"; rnd.textContent = "おまかせ（ランダム）"; tsel.appendChild(rnd);
      for (const t of j.items || []) { const o = document.createElement("option"); o.value = t.id; o.textContent = t.title; tsel.appendChild(o); }
      if ([...tsel.options].some((o) => o.value === keep)) tsel.value = keep;
      $("notionNote").textContent = (j.items || []).length + " 件";
    } catch (e) { $("notionNote").textContent = e.message; }
  };

  fetch("/api/status").then((x) => x.json()).then((st) => {
    initSettings(st);
  }).catch((e) => { $("setupErr").textContent = "サーバーに接続できません：" + e.message; });

  window.__tt = {
    S, Voice, Mic, Mixer, onUserText, onSpeechStart,
    events: () => S.events, state: () => S.state, unlock: () => Voice.unlock(),
  };
})();
