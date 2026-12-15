/* teatender /play 用ミキサー（static/app.js の Mixer をそのまま切り出したもの。効果音・BGM・ダッキング） */
(() => {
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
    return { ensure, playSfx, startBgm, startGap, killGap, stopBgm, segmentDip, duck, restore, narration, setVolume, setMuted, preload, state, load,
             get ctx() { return ctx; }, get out() { return master; },
             get vol() { return vol; }, get muted() { return muted; }, playCommercial };
  })();
  window.TTMixer = Mixer;
})();
