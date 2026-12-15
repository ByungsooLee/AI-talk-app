/* teatender v1 front: transcript, cues, link cards, Web Audio mixer, Web Speech barge-in */
(() => {
  const $ = (id) => document.getElementById(id);
  let sid = null, pattern = "share", busy = false, ended = false;
  let narr = false, paused = false, pending = [], loopId = 0, loopRunningFlag = false, skip = false;

  // ---- Web Audio mixer: 効果音 / BGM / ダッキング / マスター音量・ミュート / BGMのクロスフェード ----
  //   master(音量・ミュート) ← compressor ← [sfxBus ← sfxDuck] + [bgmBus ← bgmTone(ローパス) ← bgmHP(ハイパス) ← bgmDuck ← BGM(曲ごとのゲイン)]
  //   テーマ曲にはメロディのステム（stem_url）があり、AI がしゃべっていない間だけ、同じ時刻に始めた下敷きと同期して重ねる（melodyGate）
  //   ナレーション（文字送り・読み上げ）中は BGM を 0.25 倍にして、BGM の 900Hz より上をローパスで丸め、240Hz より下をハイパスで削る（声の帯域と、低い声の胸の響き 80〜300Hz をあける）。効果音は 0.7 倍
  const Mixer = (() => {
    let ctx = null, master = null, sfxBus = null, sfxDuck = null, bgmBus = null, bgmDuck = null, bgmTone = null, bgmHP = null, bgm = null;
    const BGM_BASE = 0.9, DUCK_BGM = 0.25, DUCK_SFX = 0.7, DUCK_LP_HZ = 900, OPEN_LP_HZ = 18000, DUCK_HP_HZ = 240, OPEN_HP_HZ = 20,
          MELODY_OUT = 0.3, MELODY_IN = 0.8, MELODY_MIN_SILENCE_MS = 1200, GAP_OUT = 0.3, GAP_IN = 0.4,   // すき間BGM（gap_only）は、しゃべり始めで 0.3 秒で消して止める（戻さない）       // しゃべり始めで 0.3 秒で消し、終わって 1.2 秒以上静かなら 0.8 秒で戻す
          FADE_IN = 2.0, FADE_OUT = 1.8;
    const cache = new Map(), narrating = new Set(), log = [];
    const clamp = (v) => Math.max(0, Math.min(1, v));
    let vol = clamp(parseFloat(localStorage.getItem("tt_vol") || "0.8")), muted = localStorage.getItem("tt_muted") === "1";
    if (isNaN(vol)) vol = 0.8;
    function ensure() {
      if (ctx) return ctx;
      const AC = window.AudioContext || window.webkitAudioContext;
      if (!AC) return null;
      ctx = new AC();
      const comp = ctx.createDynamicsCompressor();       // 重なっても割れないように軽く抑える
      comp.threshold.value = -14; comp.ratio.value = 3; comp.attack.value = 0.005; comp.release.value = 0.25;
      master = ctx.createGain(); master.connect(comp); comp.connect(ctx.destination);
      sfxBus = ctx.createGain(); sfxDuck = ctx.createGain(); sfxBus.connect(sfxDuck); sfxDuck.connect(master);
      bgmBus = ctx.createGain(); bgmDuck = ctx.createGain();
      bgmTone = ctx.createBiquadFilter(); bgmTone.type = "lowpass"; bgmTone.frequency.value = OPEN_LP_HZ; bgmTone.Q.value = 0.6;
      bgmHP = ctx.createBiquadFilter(); bgmHP.type = "highpass"; bgmHP.frequency.value = OPEN_HP_HZ; bgmHP.Q.value = 0.707;   // しゃべり中だけ 240Hz まで上げる（普段は 20Hz＝ほぼ素通し）
      bgmBus.connect(bgmTone); bgmTone.connect(bgmHP); bgmHP.connect(bgmDuck); bgmDuck.connect(master);
      applyMaster(true); applyDuck(true);
      return ctx;
    }
    function applyMaster(now) {
      if (!ctx) return;
      const g = muted ? 0 : vol * vol;                   // 体感に合わせて2乗カーブ
      if (now) master.gain.value = g; else master.gain.setTargetAtTime(g, ctx.currentTime, 0.03);
    }
    function applyDuck(now) {
      if (!ctx) return;
      const on = narrating.size > 0, t = ctx.currentTime;
      if (now) { bgmDuck.gain.value = on ? DUCK_BGM : 1; sfxDuck.gain.value = on ? DUCK_SFX : 1; bgmTone.frequency.value = on ? DUCK_LP_HZ : OPEN_LP_HZ; bgmHP.frequency.value = on ? DUCK_HP_HZ : OPEN_HP_HZ; return; }
      bgmDuck.gain.setTargetAtTime(on ? DUCK_BGM : 1, t, on ? 0.15 : 0.6);          // なめらかに下げて、ゆっくり戻す
      bgmTone.frequency.setTargetAtTime(on ? DUCK_LP_HZ : OPEN_LP_HZ, t, on ? 0.15 : 0.6);
      bgmHP.frequency.setTargetAtTime(on ? DUCK_HP_HZ : OPEN_HP_HZ, t, on ? 0.15 : 0.6);
      sfxDuck.gain.setTargetAtTime(on ? DUCK_SFX : 1, t, on ? 0.08 : 0.3);
    }
    function setVolume(v) { vol = clamp(v); localStorage.setItem("tt_vol", String(vol)); applyMaster(); }
    function setMuted(m) { muted = !!m; localStorage.setItem("tt_muted", muted ? "1" : "0"); applyMaster(); }
    let melodyOpen = true, melodyTimer = 0, gap = null;
    function setMelodyGate(open) {          // メロディのステムの出入り（しゃべり始め 0.3 秒で消す／戻りは 0.8 秒でゆっくり）
      melodyOpen = open;
      if (!ctx || !bgm || !bgm.stemGate) return;
      const p = bgm.stemGate.gain, t = ctx.currentTime;
      p.cancelScheduledValues(t); p.setValueAtTime(p.value, t);
      p.linearRampToValueAtTime(open ? 1 : 0, t + (open ? MELODY_IN : MELODY_OUT));
      log.push({ type: "melody", open, t: +t.toFixed(2) });
    }
    function killGap(sec = GAP_OUT) {      // すき間BGM（AIが黙っている間だけ流す曲。speech=gap_only を含む）：声が始まったら消して止める。戻さない
      if (!gap || !ctx) return;
      const g = gap; gap = null; clearTimeout(g.timer);
      const t = ctx.currentTime, p = g.gain.gain;
      p.cancelScheduledValues(t); p.setValueAtTime(p.value, t); p.linearRampToValueAtTime(0, t + sec);
      try { g.src.stop(t + sec + 0.05); if (g.stemSrc) g.stemSrc.stop(t + sec + 0.05); } catch (_) {}
      log.push({ type: "gap_out", id: g.id, t: +t.toFixed(2) });
    }
    async function startGap(url, level = 1, id = "", stemUrl = "", holdSec = 3) {
      const c = ensure(); if (!c) return false;
      if (narrating.size > 0) { log.push({ type: "gap_refused", id, t: +c.currentTime.toFixed(2) }); return false; }   // しゃべっている間は鳴らさない
      if (c.state === "suspended") await c.resume();
      const [buf, sbuf] = await Promise.all([load(url), stemUrl ? load(stemUrl).catch(() => null) : null]);
      if (!buf || narrating.size > 0) return false;                                      // 読み込み中にしゃべりが始まっていたらやめる
      killGap(0.2);
      const src = c.createBufferSource(); src.buffer = buf; src.loop = true;
      const g = c.createGain(); g.gain.value = 0; src.connect(g); g.connect(bgmTone);  // 下敷き用のダッキング（bgmBus・bgmDuck の区切りの下げ）は通さない独立の経路
      let stemSrc = null;
      if (sbuf && sbuf.length === buf.length && sbuf.sampleRate === buf.sampleRate) { stemSrc = c.createBufferSource(); stemSrc.buffer = sbuf; stemSrc.loop = true; stemSrc.connect(g); }
      const t = c.currentTime; src.start(t); if (stemSrc) stemSrc.start(t);
      g.gain.setValueAtTime(0, t); g.gain.linearRampToValueAtTime(BGM_BASE * clamp(level), t + GAP_IN);
      const me = { url, id, src, stemSrc, gain: g, timer: 0 };
      me.timer = setTimeout(() => { if (gap === me) killGap(1.0); }, (holdSec + 1.5) * 1000);   // 万一しゃべりが来なくても、待ち時間のあとに自分で消える
      gap = me; log.push({ type: "gap", id, t: +t.toFixed(2) });
      return !muted;
    }
    function narration(key, on) {
      if (on) narrating.add(key); else narrating.delete(key);
      if (on) killGap();                                  // 声が始まったら、すき間BGMは 0.3 秒で消える
      applyDuck();
      clearTimeout(melodyTimer);
      if (narrating.size > 0) { if (melodyOpen) setMelodyGate(false); }
      else if (!melodyOpen) melodyTimer = setTimeout(() => { if (narrating.size === 0) setMelodyGate(true); }, MELODY_MIN_SILENCE_MS);   // チラつき防止
    }
    async function load(url) {
      if (!url) return null;
      if (cache.has(url)) return cache.get(url);
      const c = ensure(); if (!c) return null;
      const res = await fetch(url); const ab = await res.arrayBuffer();
      const buf = await c.decodeAudioData(ab.slice(0));
      cache.set(url, buf); return buf;
    }
    async function preload(urls) { try { await Promise.all(urls.map(load)); } catch (_) {} }
    async function playSfx(url, level = 0.9, id = "") {
      const c = ensure(); if (!c || muted) return false;
      if (c.state === "suspended") await c.resume();
      const buf = await load(url); if (!buf) return false;
      const src = c.createBufferSource(); src.buffer = buf;
      const g = c.createGain(); g.gain.value = clamp(level);
      src.connect(g); g.connect(sfxBus); src.start();
      log.push({ type: "sfx", id, t: +c.currentTime.toFixed(2), ducked: narrating.size > 0 });
      return true;
    }
    function fadeOutNode(b, sec) {
      const t = ctx.currentTime;
      b.gain.gain.cancelScheduledValues(t); b.gain.gain.setValueAtTime(b.gain.gain.value, t);
      b.gain.gain.linearRampToValueAtTime(0, t + Math.max(0.05, sec));
      try { b.src.stop(t + Math.max(0.05, sec) + 0.05); if (b.stemSrc) b.stemSrc.stop(t + Math.max(0.05, sec) + 0.05); } catch (_) {}
    }
    async function startBgm(url, level = 1, id = "", stemUrl = "") {
      const c = ensure(); if (!c) return false;
      if (c.state === "suspended") await c.resume();
      const target = BGM_BASE * clamp(level);
      if (bgm && bgm.url === url) { bgm.gain.gain.setTargetAtTime(target, c.currentTime, 0.5); return !muted; }   // 同じ曲なら続ける
      const [buf, sbuf] = await Promise.all([load(url), stemUrl ? load(stemUrl).catch(() => null) : null]);   // 下敷きとステムを両方読んでから、同じ時刻に始める
      if (!buf) return false;
      const src = c.createBufferSource(); src.buffer = buf; src.loop = true;
      const g = c.createGain(); g.gain.value = 0; src.connect(g); g.connect(bgmBus);
      let stemSrc = null, stemGate = null;
      if (sbuf && sbuf.length === buf.length && sbuf.sampleRate === buf.sampleRate) {      // 同じ長さのときだけ（ずれないように）
        stemSrc = c.createBufferSource(); stemSrc.buffer = sbuf; stemSrc.loop = true;
        stemGate = c.createGain(); stemGate.gain.value = narrating.size === 0 && melodyOpen ? 1 : 0;
        stemSrc.connect(stemGate); stemGate.connect(g);
      }
      const t = c.currentTime; src.start(t); if (stemSrc) stemSrc.start(t);
      g.gain.setValueAtTime(0, t); g.gain.linearRampToValueAtTime(target, t + FADE_IN);   // フェードイン（前の曲とはクロスフェード）
      const old = bgm; bgm = { url, src, gain: g, id, stemSrc, stemGate };
      if (old) fadeOutNode(old, FADE_OUT);
      log.push({ type: "bgm", id, t: +t.toFixed(2) });
      return !muted;
    }
    function stopBgm(fadeSec = 0) {
      if (!bgm || !ctx) { bgm = null; return; }
      if (fadeSec > 0) fadeOutNode(bgm, fadeSec); else { try { bgm.src.stop(); if (bgm.stemSrc) bgm.stemSrc.stop(); } catch (_) {} }
      bgm = null;
    }
    function segmentDip() {      // 区切りが変わるとき、BGMをいったん下げて（場面転換の音を聞かせて）ゆっくり戻す
      if (!ctx || !bgmBus) return;
      const g = bgmBus.gain, t = ctx.currentTime;
      g.cancelScheduledValues(t); g.setValueAtTime(g.value, t);
      g.linearRampToValueAtTime(0.2, t + 0.7); g.linearRampToValueAtTime(0.2, t + 1.3); g.linearRampToValueAtTime(1, t + 3.0);
      log.push({ type: "dip", t: +t.toFixed(2) });
    }
    let barge = 0;
    function duck() { narration("barge", true); clearTimeout(barge); barge = setTimeout(() => narration("barge", false), 6000); }
    function restore() { clearTimeout(barge); narration("barge", false); }
    function state() {
      return { ctx: ctx ? ctx.state : "none", muted, vol, masterGain: master ? +master.gain.value.toFixed(3) : null,
               bgm: bgm ? bgm.url : null, bgmGain: bgm ? +bgm.gain.gain.value.toFixed(3) : null,
               narrating: [...narrating], bgmDuck: bgmDuck ? +bgmDuck.gain.value.toFixed(3) : null,
               gap: gap ? { id: gap.id, gain: +gap.gain.gain.value.toFixed(3) } : null,
               melody: { open: melodyOpen, gain: bgm && bgm.stemGate ? +bgm.stemGate.gain.value.toFixed(3) : null },
               bgmLowpassHz: bgmTone ? Math.round(bgmTone.frequency.value) : null, bgmHighpassHz: bgmHP ? Math.round(bgmHP.frequency.value) : null,
               sfxDuck: sfxDuck ? +sfxDuck.gain.value.toFixed(3) : null, log: log.slice(-40) };
    }
    // 商用曲は絶対に自動再生しない
    function playCommercial() { return false; }
    return { ensure, playSfx, startBgm, startGap, killGap, stopBgm, segmentDip, duck, restore, narration, setVolume, setMuted, preload, state,
             get vol() { return vol; }, get muted() { return muted; }, playCommercial };
  })();
  window.__mixer = Mixer;     // 動作確認用（ブラウザのコンソール／テスト）

  // ---- Web Speech (ja) + barge-in ----
  const Speech = (() => {
    const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
    let rec = null, listening = false, speaking = false;
    function voicesJa() {
      const vs = speechSynthesis.getVoices() || [];
      return vs.find(v => /ja/i.test(v.lang)) || null;
    }
    function cancelSpeak() {
      try { speechSynthesis.cancel(); } catch (_) {}
      speaking = false;
    }
    function speak(text) {
      if (!$("useTTS").checked || !window.speechSynthesis) return;
      cancelSpeak();
      const u = new SpeechSynthesisUtterance(text.replace(/（間）/g, "…"));
      u.lang = "ja-JP";
      const v = voicesJa(); if (v) u.voice = v;
      u.rate = 1.02; speaking = true;
      u.onend = () => { speaking = false; };
      speechSynthesis.speak(u);
    }
    function startMic() {
      if (!SR || !$("useMic").checked) return;
      if (rec) return;
      rec = new SR();
      rec.lang = "ja-JP"; rec.continuous = true; rec.interimResults = true;
      rec.onresult = (ev) => {
        // 発話開始＝バージイン：TTS を止める
        cancelSpeak();
        Mixer.duck();
        let final = "";
        for (let i = ev.resultIndex; i < ev.results.length; i++) {
          if (ev.results[i].isFinal) final += ev.results[i][0].transcript;
        }
        if (final.trim()) {
          $("text").value = final.trim();
          send(final.trim());
        }
      };
      rec.onerror = () => {};
      rec.onend = () => { listening = false; if ($("useMic").checked && narr && !ended) { try { rec.start(); listening = true; } catch (_) {} } };
      try { rec.start(); listening = true; } catch (_) {}
    }
    function stopMic() {
      $("useMic").checked = false;
      if (rec) { try { rec.stop(); } catch (_) {} rec = null; }
      listening = false;
    }
    return { speak, cancelSpeak, startMic, stopMic, supported: !!SR };
  })();

  function badge(st) {
    const b = $("badge"); b.textContent = st.mode.toUpperCase(); b.className = "badge " + st.mode;
    $("remain").textContent = st.mode === "live"
      ? `残りAPI ${st.live_remaining}/${st.live_max_calls} ・推定 ¥${st.cost_estimate_jpy_per_10min || "—"}/10分`
      : `モック（APIなし）・ライブ時の目安 ¥${st.cost_estimate_jpy_per_10min || "—"}/10分（推定）`;
  }
  let llmInfo = null, curProvider = "mock";
  const MODE_BADGE = { mock: ["MOCK", "mock"], gemini: ["GEMINI 無料枠", "gemini"], xai: ["xAI（有料）", "live"] };
  function setMode(provider) {      // ヘッダーの左のバッジ：いま返事を作っているAI（実際のモード）
    const m = MODE_BADGE[provider] || MODE_BADGE.mock;
    const b = $("badge"); b.textContent = m[0]; b.className = "badge " + m[1];
  }
  const REASON = { no_key: "キー未設定", cap: "上限", rate_limit: "混雑", cooldown: "混雑", server: "通信エラー", network: "通信エラー", timeout: "時間切れ",
                   auth: "キー拒否", blocked: "返答なし", bad_response: "返答を使えず", rejected: "返答を使えず", bad_json: "返答を読めず", not_enabled: "未許可", bad_request: "設定エラー" };
  function metaLine(r) {            // 各メッセージの下の1行：場所・時間・AIの使い方（実際の状態に合わせる）
    const pt = r.spoken || r.pointer || {};   // 待っている間も「いま話した行」の区切り名を出す
    const head = "語りモード・行#" + (pt.pos == null ? "-" : pt.pos) + (pt.segment ? " ・" + pt.segment : "") + " ・推定 " + Math.round(r.elapsed || 0) + "秒 ・";
    const ai = r.ai, p = ai ? ai.provider : curProvider;
    if (p === "mock") return head + "モック・APIなし";
    if (!r.interrupt) return head + "台本どおり（この行はAI不使用）";
    if (ai && ai.state === "ok") {
      const cost = p === "gemini" ? "Gemini 無料枠・0円" : "xAI（有料）・推定 " + ((llmInfo && llmInfo.options.find(o => o.value === "xai") || {}).cost || "");
      return head + cost + (ai.latency_ms ? "・" + ai.latency_ms + "ms" : "") + (ai.class ? "・AI判定 " + ai.class : "")
        + (ai.retried ? "・再生成1回" : "") + (ai.reply_source === "echo" ? "・返事は言い換えで代用" : "");
    }
    return head + "台本のみ（" + (REASON[ai && ai.reason] || "AIなし") + "）・この返事は無料枠も使っていません";
  }
  function setAI(ai) {
    const b = $("aiBadge"); if (!ai) return;
    curProvider = ai.provider; setMode(ai.provider);
    const opt = llmInfo && llmInfo.options.find(o => o.value === ai.provider);
    b.className = "badge ai" + (ai.state === "fallback" ? " fallback" : "");
    b.textContent = ai.label;
    const cost = document.createElement("span"); cost.className = "cost";
    cost.textContent = ai.provider === "gemini" ? "無料枠（0円）" : (ai.provider === "xai" && opt ? opt.cost : "");
    if (cost.textContent) b.appendChild(cost);
    b.title = ai.provider === "mock" ? "モック（APIなし）" : "呼び出し " + ai.calls + "/" + ai.max_calls + (ai.latency_ms ? " ・" + ai.latency_ms + "ms" : "");
  }
  function money(c) { return c.toFixed(3) + "セント"; }
  function costLine(r) {
    const c = r.cost;
    return `入力 ${c.tokens_in}tok / 出力 ${c.tokens_out}tok ${c.estimated ? "（推定）" : ""} 約${money(c.cents)}${c.requests > 1 ? " ・" + c.requests + "リク" : ""} ・${r.source === "live" ? "LIVE" : "モック"}`;
  }
  function setTotal(t) {
    $("total").innerHTML = `合計 ${t.turns}ターン ・ 約${money(t.cents)}${t.estimated ? "（推定）" : ""}<br>入力 ${t.tokens_in}tok / 出力 ${t.tokens_out}tok`;
  }
  function add(cls, text) {
    const d = document.createElement("div"); d.className = "msg " + cls;
    if (text) d.textContent = text; $("chat").appendChild(d); d.scrollIntoView({ block: "end" }); return d;
  }
  function sysMsg(t) { const d = document.createElement("div"); d.className = "sys"; d.textContent = t; $("chat").appendChild(d); }
  function badgeEl(cls, t) { const b = document.createElement("span"); b.className = "cue " + cls; b.textContent = t; return b; }
  const sleep = (ms) => new Promise(r => setTimeout(r, ms));

  async function typeInto(el, text) {
    for (const ch of text) {
      el.append(ch);
      if (!skip) await sleep($("fast").checked ? 4 : (/[。！？]/.test(ch) ? 160 : 26));
    }
  }

  async function typeHost(r) {
    const d = add("host typing"); const body = document.createElement("span"); d.appendChild(body);
    d.onclick = () => skip = true; skip = false;
    Speech.speak(r.text || "");
    const parts = (r.text || "").split("（間）");
    for (let i = 0; i < parts.length; i++) {
      await typeInto(body, parts[i]);
      if (i < parts.length - 1) {
        const p = document.createElement("span"); p.className = "pause"; p.textContent = "…"; body.appendChild(p);
        if (!skip) await sleep($("fast").checked ? 80 : 650); p.textContent = " ";
      }
    }
    d.classList.remove("typing");
    const m = document.createElement("div"); m.className = "meta"; m.textContent = costLine(r); d.appendChild(m);
    setTotal(r.total); badge(r.status); d.scrollIntoView({ block: "end" });
  }

  function ackSound(ev, played) {      // 実際に鳴らしたかをサーバーの区切りログへ（ミュート・オフなら false）
    if (!ev.sound_n || !sid) return;
    api("/api/sound_ack", { session_id: sid, n: ev.sound_n, played: !!played }).catch(() => {});
  }
  function nowPlaying(kind, id) {
    const el = $("nowPlaying"); if (!el) return;
    if (kind === "bgm") el.dataset.bgm = id || ""; else el.dataset.sfx = id || "";
    el.textContent = (el.dataset.bgm ? "♪ " + el.dataset.bgm : "") + (el.dataset.sfx ? "　🔊 " + el.dataset.sfx : "");
  }
  async function playCue(ev) {
    // NEVER auto-play commercial / Spotify audio
    if (ev.kind === "music" || ev.autoplay_music || ev.kind === "stream_music") return;
    if (!$("playAudio").checked) { ackSound(ev, false); return; }
    if (ev.kind === "sfx" && ev.url) {
      const ok = await Mixer.playSfx(ev.url, ev.intensity || 0.9, ev.sfx_id || ev.label);
      nowPlaying("sfx", ev.sfx_id || ev.label); ackSound(ev, ok);
    } else if (ev.kind === "bgm") {
      if (ev.action === "start" && ev.url) {
        const ok = await Mixer.startBgm(ev.url, (ev.volume || 1) * (ev.intensity || 1), ev.sfx_id || ev.label, ev.stem_url || "");
        nowPlaying("bgm", ev.sfx_id || ev.label); ackSound(ev, ok);
      }
      else if (ev.action === "gap" && ev.url) {      // AIが黙っている間だけ流すすき間BGM
        const ok = await Mixer.startGap(ev.url, (ev.volume || 1) * (ev.intensity || 1), ev.sfx_id || ev.label, ev.stem_url || "", ev.hold_sec || 3);
        nowPlaying("bgm", ev.sfx_id || ev.label); ackSound(ev, ok);
      }
      else if (ev.action === "stop") { Mixer.stopBgm(0); nowPlaying("bgm", ""); }
      else if (ev.action === "fade_out") { Mixer.stopBgm(2.5); nowPlaying("bgm", ""); }
      else if (ev.action === "segment_dip") Mixer.segmentDip();
      else if (ev.action === "duck") Mixer.duck();
      else if (ev.action === "restore") Mixer.restore();
    }
  }

  async function renderNarr(r) {
    const d = add("host"); const body = document.createElement("span"); d.appendChild(body);
    skip = false; d.onclick = () => { skip = true; Speech.cancelSpeak(); };
    const speakChunks = [];
    for (const ev of r.events || []) {
      if (ev.kind === "speech") {
        speakChunks.push(ev.text); Mixer.narration("voice", true); await typeInto(body, ev.text); Mixer.narration("voice", false); body.append(" ");
      } else if (ev.kind === "pause") {
        const p = document.createElement("span"); p.className = "pause"; p.textContent = "…"; body.appendChild(p);
        if (!skip) await sleep($("fast").checked ? 60 : Math.min(900, (ev.dur || 0.8) * 700));
      } else if (ev.kind === "sfx") {
        const dyn = (ev.source === "sound_director" || ev.source === "reaction") ? " dyn" : "";
        const nm = ev.sfx_id ? ev.sfx_id + (ev.source === "auto" ? "（自動・" + ({ show_start: "番組開始", segment_change: "場面転換", closing: "締め" }[ev.role] || "") + "）" : "（" + ev.label + "）") : ev.label;
        body.appendChild(badgeEl("sfx" + dyn, (dyn ? "🎛 " : "🔊 ") + "効果音: " + nm));
        await playCue(ev);
        if (!skip) await sleep($("fast").checked ? 40 : (ev.hold_sec ? ev.hold_sec * 1000 : 500));      // シーン選曲：ジングルが鳴り終わるまで、しゃべりを始めない
      } else if (ev.kind === "bgm") {
        const t = { start: "▶ BGM: ", stop: "■ BGM停止: ", fade_out: "↘ BGMフェードアウト: ", duck: "🔉 BGMを小さく: ", restore: "🔊 BGMを戻す: ", segment_dip: "〰 区切りでBGMを下げて戻す: ", gap: "♫ すき間BGM（声が入るまで）: " }[ev.action] || "BGM: ";
        body.appendChild(badgeEl("bgm", t + (ev.action === "start" && ev.sfx_id ? ev.sfx_id + "（" + ev.label + "）" : ev.label)));
        await playCue(ev);
        if (ev.hold_sec && !skip) await sleep($("fast").checked ? 60 : ev.hold_sec * 1000);       // AIが黙ったまま、この曲だけを聞かせる時間
      } else if (ev.kind === "return") {
        body.appendChild(badgeEl("ret", "↩ " + ev.text));
      } else if (ev.kind === "note") {
        body.appendChild(badgeEl("note", ev.text));
      } else if (ev.kind === "music" && ev.card) {
        const c = ev.card;
        const a = document.createElement("a"); a.className = "card";
        const ok = c.link && c.link.indexOf("//open.spotify.com/search/") > 0;
        a.href = ok ? c.link : "#"; a.target = "_blank"; a.rel = "noopener noreferrer";
        // クリックしてもアプリ内では再生しない（リンクカードのみ）
        a.addEventListener("click", (e) => { /* navigate only; no Audio() */ });
        const b = document.createElement("b"); b.textContent = "おすすめ曲：" + c.title + " / " + c.artist;
        a.appendChild(b);
        a.append(document.createTextNode((c.reason || "") + "（" + (c.language || "") + "）"));
        const w = document.createElement("div"); w.className = "warn";
        w.textContent = "自動再生しません。Spotify 検索ページへのリンクです。声や効果音とは重ねません。";
        a.appendChild(w); body.appendChild(a);
      }
    }
    if (speakChunks.length) Speech.speak(speakChunks.join(" "));
    const m = document.createElement("div"); m.className = "meta";
    const pt = r.spoken || r.pointer || {};   // 待っている間も「いま話した行」の区切り名を出す
    if (r.ai) setAI(r.ai);
    m.textContent = metaLine(r);
    d.appendChild(m);
    if (r.ai) setAI(r.ai);
    if (r.interrupt) {
      const i = r.interrupt;
      const dt = document.createElement("details"); dt.className = "dbg";
      const sm = document.createElement("summary"); sm.textContent = "裏方（割り込み → sound_director → 戻り）";
      const pre = document.createElement("pre");
      pre.textContent = "判定: " + i["class"] + "（" + i.reason + "）" + (i.ai_class ? "\nAIの判定: " + i.ai_class : "") + "\n預かり: " + (i.parked ? "あり → " + i.word : "なし")
        + "\n反応の効果音: " + ((i.dynamic_sfx || []).map(x => x.sfx_id || x.label).join(", ") || "なし") + (i.sfx ? "（" + ({ ai: "AIが選択", ai_invalid: "AIのIDが無効→既定のピン", ai_none: "AIが鳴らさないと判断", "class": "判定に応じて" }[i.sfx.how] || i.sfx.how) + (i.sfx.ai_raw ? " / AI案: " + i.sfx.ai_raw : "") + (i.sfx.blocked ? " / 抑制: " + i.sfx.blocked : "") + "）" : "")
        + "\njudge却下: " + (i.rejected.map(x => x.plan + "[" + x.why.join("・") + "]").join(" / ") || "なし")
        + "\n戻り: 行#" + i.resume_pos + "「" + (i.resume_line || "") + "」";
      dt.append(sm, pre); d.appendChild(dt);
    }
    if (r.taste && !r.taste.opted_out) {
      const t = document.createElement("div"); t.className = "meta";
      t.textContent = "好みプロファイル: mood=" + r.taste.mood + " / lang=" + (r.taste.languages || []).join(",") + " / artists=" + ((r.taste.artists || []).join(",") || "—");
      d.appendChild(t);
    }
    setTotal(r.total); d.scrollIntoView({ block: "end" });
  }

  function loopActive() { return loopRunningFlag; }
  async function narrLoop() {
    const my = ++loopId; loopRunningFlag = true;
    try {
      while (my === loopId && narr && !ended && !paused) {
        if (pending.length) {
          const t = pending.shift();
          Speech.cancelSpeak(); Mixer.duck();
          const r = await api("/api/interrupt", { session_id: sid, text: t });
          await renderNarr(r); continue;
        }
        const r = await api("/api/next", { session_id: sid });
        await renderNarr(r);
        if (r.done) { ended = true; sysMsg("台本はここまで。「新しいセッション」でもう一度始められます。"); Mixer.stopBgm(2.5); nowPlaying("bgm", ""); break; }
        if (r.awaiting_listener) {
          sysMsg("（一言どうぞ。" + r.wait_sec + "秒なければ次にいきます）");
          const until = Date.now() + r.wait_sec * 1000;
          while (Date.now() < until && !pending.length) await sleep(150);
        } else await sleep(200);
      }
    } catch (e) { sysMsg("エラー：" + e.message); }
    if (my === loopId) loopRunningFlag = false;
  }

  function narrMode(on) {
    narr = on;
    document.querySelectorAll(".narr").forEach(e => e.classList.toggle("hidden", !on));
    ["listenBtn", "switchBtn"].forEach(i => $(i).classList.toggle("hidden", on));
  }

  async function api(path, body) {
    const res = await fetch(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
    const j = await res.json(); if (!res.ok) throw new Error(j.error || res.status); return j;
  }
  function lock(v) {
    busy = v;
    ["sendBtn", "listenBtn", "switchBtn", "endBtn", "text"].forEach(i => $(i).disabled = v || ended);
  }

  async function send(text) {
    if (narr) {
      if (ended || !sid || !text.trim()) return;
      Speech.cancelSpeak();
      add("me", text); pending.push(text); skip = true; $("text").value = "";
      if (!loopActive()) narrLoop(); return;
    }
    if (busy || ended || !sid) return; lock(true);
    const sp = pattern === "explore" ? $("speaker").value.trim() : "";
    const shown = text.trim() ? (sp ? sp + "： " + text : text) : "（聴いている）";
    add("me", shown);
    try {
      const r = await api("/api/reply", { session_id: sid, text, speaker: sp });
      ended = r.ended; await typeHost(r);
      if (ended) sysMsg("番組はここまで。「新しいセッション」でもう一度始められます。");
    } catch (e) { sysMsg("エラー：" + e.message); }
    lock(false); $("text").value = ""; if (!ended) $("text").focus();
  }

  $("pauseBtn").onclick = () => {
    paused = !paused; $("pauseBtn").textContent = paused ? "再開" : "一時停止";
    if (paused) Speech.cancelSpeak();
    if (!paused) narrLoop();
  };
  $("useMic").onchange = () => { if ($("useMic").checked) Speech.startMic(); else Speech.stopMic(); };
  // ---- 音量・ミュート ----
  function syncSnd() {
    $("vol").value = Math.round(Mixer.vol * 100); $("volVal").textContent = Math.round(Mixer.vol * 100);
    $("muteBtn").textContent = Mixer.muted ? "🔇" : "🔊"; $("muteBtn").setAttribute("aria-pressed", Mixer.muted ? "true" : "false");
    $("muteBtn").title = Mixer.muted ? "ミュート中（押すと音を戻す）" : "ミュート";
    $("sndCtl").classList.toggle("muted", Mixer.muted);
  }
  $("vol").oninput = () => { Mixer.setVolume(+$("vol").value / 100); if (Mixer.muted && +$("vol").value > 0) Mixer.setMuted(false); syncSnd(); };
  $("muteBtn").onclick = () => { Mixer.setMuted(!Mixer.muted); syncSnd(); };
  syncSnd();
  $("startBtn").onclick = async () => {
    Mixer.ensure();
    fetch("/static/sfx/catalog.json").then(r => r.json()).then(c => Mixer.preload(c.entries.filter(e => e.kind === "sfx").map(e => "/static/sfx/" + e.file))).catch(() => {});
    const body = {
      topic: $("topic").value, film: $("film").value, weather: $("weather").value, news: $("news").value,
      pattern: $("pattern").value, opening_chars: $("ochars").value, engine: $("engine").value,
      script: $("script").value, use_memory: $("usemem").value === "1", llm: $("llm").value
    };
    $("startBtn").disabled = true; $("setupErr").textContent = "準備中…";
    try {
      const r = await api("/api/start", body);
      sid = r.session_id; pattern = r.pattern; ended = false;
      if (r.engine === "narrator") {
        narrMode(true); paused = false; pending = []; $("pauseBtn").textContent = "一時停止";
        $("aiBadge").classList.remove("hidden"); setAI(r.ai);
        if (r.log_urls) { $("logJson").href = r.log_urls.json; $("logCsv").href = r.log_urls.csv; }
        $("setup").classList.add("hidden"); $("bar").classList.remove("hidden"); $("speaker").classList.add("hidden");
        sysMsg("語りモード：基本は一人でしゃべります。気が向いたらいつでも話しかけてください。曲はリンクカードのみ（自動再生なし）。");
        if ($("playAudio").checked) $("playAudio").checked = true;
        lock(false); if ($("useMic").checked) Speech.startMic(); narrLoop();
        $("startBtn").disabled = false; $("setupErr").textContent = ""; return;
      }
      narrMode(false);
      $("setup").classList.add("hidden"); $("bar").classList.remove("hidden");
      $("speaker").classList.toggle("hidden", pattern !== "explore");
      sysMsg(`トピック「${r.topic}」・${pattern}`);
      lock(true); await typeHost(r); lock(false); $("text").focus();
    } catch (e) { $("setupErr").textContent = "エラー：" + e.message; }
    $("startBtn").disabled = false; if (sid) $("setupErr").textContent = "";
  };
  $("sendBtn").onclick = () => send($("text").value);
  $("text").addEventListener("keydown", e => { if (e.key === "Enter" && !e.isComposing) { e.preventDefault(); send($("text").value); } });
  $("listenBtn").onclick = () => send("");
  $("switchBtn").onclick = () => send("別の話");
  $("endBtn").onclick = () => send("終わり");
  $("newBtn").onclick = () => {
    sid = null; ended = false; narr = false; pending = []; paused = true; loopId++; loopRunningFlag = false;
    Speech.cancelSpeak(); Speech.stopMic(); Mixer.stopBgm(0); narrMode(false); nowPlaying("bgm", ""); nowPlaying("sfx", "");
    $("aiBadge").classList.add("hidden"); setMode($("llm").value); $("chat").innerHTML = ""; $("bar").classList.add("hidden"); $("setup").classList.remove("hidden"); $("total").textContent = "合計：—";
  };

  if (!Speech.supported) {
    $("useMic").checked = false; $("useMic").disabled = true;
    $("micNote").textContent = "このブラウザは音声認識非対応のため、テキスト入力を使ってください。";
  }
  fetch("/api/status").then(r => r.json()).then(st => {
    badge(st); llmInfo = st.llm; const sel = $("llm"); sel.innerHTML = "";
    st.llm.options.forEach(o => { const e = document.createElement("option"); e.value = o.value; e.disabled = !o.available;
      e.textContent = o.label + (o.available ? "" : "（使えません）"); sel.appendChild(e); });
    sel.value = st.llm.default;
    const note = () => { const o = st.llm.options.find(x => x.value === sel.value); $("llmNote").textContent = o ? (o.cost + (o.note ? "　" + o.note : "")) : ""; };
    sel.onchange = () => { note(); setMode(sel.value); }; note(); setMode(sel.value);
  });
  function loadScripts() { return fetch("/api/scripts").then(r => r.json()).then(j => {
    if (!j.scripts) return;
    const prev = $("script").value;
    const sel = $("script"); sel.innerHTML = "";
    (j.items || j.scripts.map(n => ({ value: n, title: n }))).forEach(it => { const o = document.createElement("option"); o.value = it.value; o.textContent = it.title; sel.appendChild(o); });
    if ([...sel.options].some(o => o.value === prev)) sel.value = prev;
    $("scriptNote").textContent = j.approved_count ? "" : "Notionで「使用OK」の台本がまだありません（サンプル・未承認のみ）";
  }).catch(() => {}); }
  function showNotion(n) {
    if (!n) return;
    $("notionNote").textContent = n.running ? "同期中…" : (n.message || (n.synced ? "" : "未同期"));
    $("notionNote").style.color = (n.synced && !n.ok) || (!n.token_present) ? "#a04a1c" : "";
  }
  async function pollNotion(tries) {
    try {
      const n = (await (await fetch("/api/notion/status")).json()).notion;
      showNotion(n);
      if ((n.running || (!n.synced && n.token_present)) && tries > 0) { setTimeout(() => pollNotion(tries - 1), 1500); return; }
      await loadScripts();
    } catch (_) {}
  }
  $("notionSync").onclick = async () => {
    $("notionSync").disabled = true; $("notionNote").textContent = "同期中…";
    try { const j = await api("/api/notion/sync", {}); showNotion(j.notion); await loadScripts(); }
    catch (e) { $("notionNote").textContent = "エラー：" + e.message; }
    $("notionSync").disabled = false;
  };
  loadScripts().then(() => pollNotion(8));

  // 既定エンジンは語りモード（v1 の主体験）
  $("engine").value = "narrator";
  function syncEngineUI() { document.body.classList.toggle("is-narrator", $("engine").value === "narrator"); }
  $("engine").addEventListener("change", syncEngineUI); syncEngineUI();
})();
