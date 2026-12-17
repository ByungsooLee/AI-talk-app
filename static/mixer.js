/* teatender /play 用ミキサー（static/app.js の Mixer をそのまま切り出したもの。効果音・BGM・ダッキング） */
(() => {
  const Mixer = (() => {
    let ctx = null, master = null, sfxBus = null, sfxDuck = null, bgmBus = null, bgmDuck = null, bgmTone = null, bgmHP = null, bgm = null;
    let voiceGain = null, voiceSrc = null, voiceStopTimer = 0;
    const BGM_BASE = 0.9, DUCK_BGM = 0.25, LISTEN_DUCK_BGM = 0.12, DUCK_SFX = 0.7, DUCK_LP_HZ = 900, OPEN_LP_HZ = 18000, DUCK_HP_HZ = 240, OPEN_HP_HZ = 20,
          MELODY_OUT = 0.3, MELODY_IN = 0.8, MELODY_MIN_SILENCE_MS = 1200, GAP_OUT = 0.3, GAP_IN = 0.4,   // すき間BGM（gap_only）は、しゃべり始めで 0.3 秒で消して止める（戻さない）       // しゃべり始めで 0.3 秒で消し、終わって 1.2 秒以上静かなら 0.8 秒で戻す
          FADE_IN = 2.0, FADE_OUT = 1.8;
    const cache = new Map(), narrating = new Set(), log = [];
    const activeSfx = []; // { id, src, gain, url }
    const clamp = (v) => Math.max(0, Math.min(1, v));
    let vol = clamp(parseFloat(localStorage.getItem("tt_vol") || "0.8")), muted = localStorage.getItem("tt_muted") === "1";
    let userTurnMode = null; // null | "duck" | "mute" — リスナーの番（BGMは止めず小さく／または無音）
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
      voiceGain = ctx.createGain(); voiceGain.gain.value = 1; voiceGain.connect(master);
      applyMaster(true); applyDuck(true);
      return ctx;
    }
    function _ensureVoiceGain() {
      const c = ensure();
      if (!c) return null;
      if (!voiceGain) {
        voiceGain = c.createGain();
        voiceGain.gain.value = 1;
        voiceGain.connect(master);
      }
      return voiceGain;
    }
    /** AI の声を単一 AudioContext 経由で再生（HTMLAudio 回避・GainNode で即ミュート可）。 */
    async function playVoiceUrl(url, opts) {
      const c = ensure(); if (!c || !url) return { ok: false, stop: () => {} };
      if (c.state === "suspended") await c.resume();
      const vg = _ensureVoiceGain(); if (!vg) return { ok: false, stop: () => {} };
      stopVoice(0);
      let buf;
      try {
        const res = await fetch(url);
        const ab = await res.arrayBuffer();
        buf = await c.decodeAudioData(ab.slice(0));
      } catch (_) {
        return { ok: false, stop: () => {} };
      }
      const src = c.createBufferSource();
      src.buffer = buf;
      // playbackRate: Gemini TTS 等で話速を上げる（ピッチは多少上がるが、自然さ優先で rate のみ）
      let rate = 1;
      try {
        rate = Math.max(0.7, Math.min(1.4, +(opts && opts.playbackRate != null ? opts.playbackRate : 1) || 1));
      } catch (_) { rate = 1; }
      try { src.playbackRate.value = rate; } catch (_) {}
      src.connect(vg);
      voiceSrc = src;
      vg.gain.cancelScheduledValues(c.currentTime);
      vg.gain.setValueAtTime(1, c.currentTime);
      let ended = false;
      const finish = () => {
        if (ended) return;
        ended = true;
        if (voiceSrc === src) voiceSrc = null;
        if (opts && opts.onEnded) opts.onEnded();
      };
      try { src.onended = finish; } catch (_) {}
      const t0 = c.currentTime;
      try { src.start(t0); } catch (_) { finish(); return { ok: false, stop: () => {} }; }
      if (opts && opts.onStart) opts.onStart();
      const dur = (buf.duration || 0) / (rate || 1);
      log.push({ type: "voice", t: +t0.toFixed(2), dur: +dur.toFixed(2), rate });
      return {
        ok: true,
        duration: dur,
        stop: (fadeSec) => stopVoice(fadeSec != null ? fadeSec : 0.08),
      };
    }
    function stopVoice(fadeSec) {
      if (voiceStopTimer) { clearTimeout(voiceStopTimer); voiceStopTimer = 0; }
      const c = ctx;
      const src = voiceSrc;
      const vg = voiceGain;
      if (!c || !src) {
        voiceSrc = null;
        return;
      }
      const fade = Math.max(0, Math.min(0.5, fadeSec == null ? 0.08 : +fadeSec));
      try {
        const t = c.currentTime;
        if (vg) {
          vg.gain.cancelScheduledValues(t);
          vg.gain.setValueAtTime(vg.gain.value, t);
          if (fade > 0) {
            vg.gain.linearRampToValueAtTime(0, t + fade);
            voiceStopTimer = setTimeout(() => {
              try { src.stop(); } catch (_) {}
              if (voiceSrc === src) voiceSrc = null;
              try { vg.gain.setValueAtTime(1, c.currentTime); } catch (_) {}
            }, Math.ceil(fade * 1000) + 20);
            return;
          }
          vg.gain.setValueAtTime(0, t);
        }
        try { src.stop(); } catch (_) {}
      } catch (_) {}
      voiceSrc = null;
      try { if (vg) vg.gain.setValueAtTime(1, c.currentTime); } catch (_) {}
    }
    function voicePlaying() {
      return !!voiceSrc;
    }
    function applyMaster(now) {
      if (!ctx) return;
      const g = muted ? 0 : vol * vol;                   // 体感に合わせて2乗カーブ
      if (now) master.gain.value = g; else master.gain.setTargetAtTime(g, ctx.currentTime, 0.03);
    }
    function duckTargets() {
      // 優先: AI声中は DUCK_BGM（声を絶対に隠さない）→ ユーザー番は小さく／無音 → それ以外はフル
      const voiceOn = narrating.size > 0;
      if (voiceOn) return { bgm: DUCK_BGM, sfx: DUCK_SFX, lp: DUCK_LP_HZ, hp: DUCK_HP_HZ, why: "voice" };
      if (userTurnMode === "mute") return { bgm: 0, sfx: DUCK_SFX, lp: DUCK_LP_HZ, hp: DUCK_HP_HZ, why: "user_mute" };
      if (userTurnMode === "duck") return { bgm: LISTEN_DUCK_BGM, sfx: DUCK_SFX, lp: DUCK_LP_HZ, hp: DUCK_HP_HZ, why: "user_duck" };
      return { bgm: 1, sfx: 1, lp: OPEN_LP_HZ, hp: OPEN_HP_HZ, why: "open" };
    }
    function applyDuck(now) {
      if (!ctx) return;
      const d = duckTargets(), t = ctx.currentTime;
      const fast = d.why === "voice" || d.why === "user_mute" || d.why === "user_duck";
      if (now) {
        bgmDuck.gain.value = d.bgm; sfxDuck.gain.value = d.sfx;
        bgmTone.frequency.value = d.lp; bgmHP.frequency.value = d.hp;
        return;
      }
      bgmDuck.gain.setTargetAtTime(d.bgm, t, fast ? 0.15 : 0.6);
      bgmTone.frequency.setTargetAtTime(d.lp, t, fast ? 0.15 : 0.6);
      bgmHP.frequency.setTargetAtTime(d.hp, t, fast ? 0.15 : 0.6);
      sfxDuck.gain.setTargetAtTime(d.sfx, t, fast ? 0.08 : 0.3);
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
      // すき間BGMは AI の声が始まったときだけ消す（ユーザー番のダックでは下敷きBGMを止めない）
      if (on && key === "voice") killGap();
      applyDuck();
      clearTimeout(melodyTimer);
      if (narrating.size > 0 || userTurnMode) { if (melodyOpen) setMelodyGate(false); }
      else if (!melodyOpen) melodyTimer = setTimeout(() => { if (narrating.size === 0 && !userTurnMode) setMelodyGate(true); }, MELODY_MIN_SILENCE_MS);   // チラつき防止
    }
    function beginUserTurn(mode) {
      // mode: "duck"（小さく流す）| "mute"（止める＝ゲイン0。ソースは破棄しない）
      const m = mode === "mute" ? "mute" : "duck";
      userTurnMode = m;
      clearTimeout(bargeTimer);
      applyDuck(true); // 割り込み直後はすぐ下げる（下敷きソースは維持）
      clearTimeout(melodyTimer);
      if (melodyOpen) setMelodyGate(false);
      const t = ctx ? ctx.currentTime : 0;
      log.push({ type: "user_turn", mode: m, t: +t.toFixed(2) });
    }
    function endUserTurn() {
      if (!userTurnMode) return;
      userTurnMode = null;
      clearTimeout(bargeTimer);
      applyDuck(); // 戻りはなめらか
      clearTimeout(melodyTimer);
      if (narrating.size === 0 && !melodyOpen) {
        melodyTimer = setTimeout(() => { if (narrating.size === 0 && !userTurnMode) setMelodyGate(true); }, MELODY_MIN_SILENCE_MS);
      }
      const t = ctx ? ctx.currentTime : 0;
      log.push({ type: "user_turn_end", t: +t.toFixed(2) });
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
    function _dropSfx(entry) {
      const i = activeSfx.indexOf(entry);
      if (i >= 0) activeSfx.splice(i, 1);
    }
    function sfxBusy() {
      return activeSfx.length > 0;
    }
    function stopSfx(id) {
      const list = id ? activeSfx.filter((e) => e.id === id) : activeSfx.slice();
      list.forEach((e) => {
        try { e.src.stop(); } catch (_) {}
        try {
          if (ctx && e.gain) {
            const t = ctx.currentTime;
            e.gain.gain.cancelScheduledValues(t);
            e.gain.gain.setValueAtTime(0, t);
          }
        } catch (_) {}
        _dropSfx(e);
      });
    }
    async function playSfx(url, level = 0.9, id = "", opts) {
      // 戻り値: { ok, duration, stop } — 呼び出し側が声と重ねないよう待ち時間を決める
      const c = ensure(); if (!c || muted) return { ok: false, duration: 0, stop: () => {} };
      if (c.state === "suspended") await c.resume();
      const buf = await load(url); if (!buf) return { ok: false, duration: 0, stop: () => {} };
      const src = c.createBufferSource(); src.buffer = buf;
      const g = c.createGain(); g.gain.value = clamp(level);
      const fadeCap = opts && opts.fadeAfterSec;
      src.connect(g); g.connect(sfxBus);
      const t0 = c.currentTime;
      const entry = { id: id || "sfx", src, gain: g, url };
      activeSfx.push(entry);
      try {
        src.onended = () => _dropSfx(entry);
      } catch (_) {}
      src.start(t0);
      const duration = buf.duration || 0;
      // 声を始めるために早めに切る場合はフェードアウト（ソースは残すが音量を下げる）
      if (fadeCap != null && fadeCap > 0 && duration > fadeCap) {
        const ft = t0 + fadeCap;
        g.gain.setValueAtTime(clamp(level), ft);
        g.gain.linearRampToValueAtTime(0, ft + 0.25);
        try { src.stop(ft + 0.3); } catch (_) {}
      }
      log.push({ type: "sfx", id, t: +t0.toFixed(2), ducked: narrating.size > 0 || !!userTurnMode, duration: +duration.toFixed(2) });
      return {
        ok: true,
        duration,
        stop: () => {
          try { src.stop(); } catch (_) {}
          _dropSfx(entry);
        },
      };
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
    let bargeTimer = 0;
    // 互換: duck/restore。旧実装は 6 秒で自動解除していたが、長話の途中で音楽が戻ってしまい不自然なので明示 end まで維持する
    function duck(mode) { beginUserTurn(mode === "mute" ? "mute" : "duck"); }
    function restore() { endUserTurn(); }
    function state() {
      const tgt = duckTargets();
      return { ctx: ctx ? ctx.state : "none", muted, vol, masterGain: master ? +master.gain.value.toFixed(3) : null,
               bgm: bgm ? bgm.url : null, bgmGain: bgm ? +bgm.gain.gain.value.toFixed(3) : null,
               narrating: [...narrating], userTurnMode, bgmDuck: bgmDuck ? +bgmDuck.gain.value.toFixed(3) : null,
               bgmDuckTarget: tgt.bgm, duckWhy: tgt.why,
               gap: gap ? { id: gap.id, gain: +gap.gain.gain.value.toFixed(3) } : null,
               melody: { open: melodyOpen, gain: bgm && bgm.stemGate ? +bgm.stemGate.gain.value.toFixed(3) : null },
               bgmLowpassHz: bgmTone ? Math.round(bgmTone.frequency.value) : null, bgmHighpassHz: bgmHP ? Math.round(bgmHP.frequency.value) : null,
               sfxDuck: sfxDuck ? +sfxDuck.gain.value.toFixed(3) : null, log: log.slice(-40) };
    }
    // 商用曲は絶対に自動再生しない
    function playCommercial() { return false; }
    return { ensure, playSfx, stopSfx, sfxBusy, playVoiceUrl, stopVoice, voicePlaying, startBgm, startGap, killGap, stopBgm, segmentDip, duck, restore, beginUserTurn, endUserTurn, narration, setVolume, setMuted, preload, state, load,
             DUCK_BGM, LISTEN_DUCK_BGM,
             get ctx() { return ctx; }, get out() { return master; },
             get vol() { return vol; }, get muted() { return muted; }, playCommercial };
  })();
  window.TTMixer = Mixer;
})();
