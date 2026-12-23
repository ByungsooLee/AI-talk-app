/* teatender /play — フリートーク */
(() => {
  const Mixer = window.TTMixer;
  const $ = (id) => document.getElementById(id);
  const LS = (k, d) => { try { const v = localStorage.getItem("ttp_" + k); return v == null ? d : v; } catch (_) { return d; } };
  const setLS = (k, v) => { try { localStorage.setItem("ttp_" + k, String(v)); } catch (_) {} };
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  // 旧キー移行: voice → tts_free、setup の cost_mode は共通
  (function migrateLs() {
    try {
      if (localStorage.getItem("ttp_tts_free") == null && localStorage.getItem("ttp_voice") != null) {
        localStorage.setItem("ttp_tts_free", localStorage.getItem("ttp_voice"));
      }
    } catch (_) {}
  })();
  const DEF = {
    profile: "dandy", voice: "browser", lang: "ja", automic: "1", voicebarge: "0",
    talkbgm: "duck", sens: "5", window: "6", speechdbg: "0", rate: "120", pitch: "100",
    tempo: "fast",
    duration: "10", lottery: "1", lottery_chat: "60", lottery_source: "builtin",
    ai_sfx: "soft", hum: "1", hum_pick: "random",
    tts_free: "browser", tts_paid: "chirp3_hd", cost_mode: "auto",
    scene_preset: "daily", pushtotalk: "0",
    stt_engine: "device", webaudio_voice: "1",
  };
  // 話速プリセット（Gemini/端末: はやい=1.20。Chirp は落ち着いた別レーン）
  const TEMPO_RATES = { slow: 0.95, normal: 1.1, fast: 1.2 };
  const CHIRP_TEMPO_RATES = { slow: 0.85, normal: 0.95, fast: 1.05 };
  // 割り込み: VAD 最短継続。iOS は audio.volume 無視のため Gain で ~80ms 停止
  const BARGE_VAD_MS = 300;
  const BARGE_FADE_MS = 80;
  const RING_BUFFER_MS = 1000;
  const STALL_HIGH_RMS_MS = 700;
  const STALL_NO_RESULT_MS = 1500;
  // 発話確定: 短い無音では確定しない（断片送信防止）。短い文字ほど長く待つ。
  const UTTERANCE_DEBOUNCE_MS = 1100;
  const UTTERANCE_DEBOUNCE_SHORT_MS = 1400;
  const LIVE_SEGMENT_SILENCE_MS = 1000;
  const AI_SPEAK_GATE_START_MS = 350;
  // TTS 終了後ガード（既定 900/1200ms）。⚙ debug の post_tts_guard_ms で上書き可
  const AI_SPEAK_GATE_END_MS = 900;
  const AI_SPEAK_GATE_END_OPENING_MS = 1200;
  const POST_TTS_GUARD_LS_KEY = "post_tts_guard_ms";
  const ECHO_COMPARE_LIMIT = 4; // 開口3ビートをカバー
  const PARTIAL_ECHO_MAX_LEN = 18;
  const PARTIAL_ECHO_MIN_LEN = 2;
  const LOOP_IDLE_MS = 80;
  const LISTENING_CUE = "うん、聞いてます";
  const STT_MAX_ALTS = 3;
  const REDO_LABEL = { ja: "言い直す", en: "Say again", ko: "다시 말하기" };
  // 使い方プリセット（料金・LLM・声を一括）。Render では Aivis 非想定。
  const SCENE_PRESET_DEFS = [
    {
      id: "practice",
      label: "練習（無料）",
      note: "料金かかりません（無料枠の回数に上限あり）",
      cost_mode: "free",
      llm_free: "gemini",
      llm_paid: "gemini_paid",
      tts_free: "gemini_tts",
      tts_free_fallback: "browser",
      tts_paid: "chirp3_hd",
      style: "dandy_algieba",
      gemini_voice: "Algieba",
    },
    {
      id: "daily",
      label: "ふだん（両キー・おすすめ）",
      badge: "おすすめ",
      note: "開発キーと本番キーを両方選べます（自動では有料へ上がりません）",
      cost_mode: "auto",
      llm_free: "gemini",
      llm_paid: "gemini_paid",
      tts_free: "gemini_tts",
      tts_free_fallback: "browser",
      tts_paid: "chirp3_hd",
      tts_paid_fallback: "browser",
      style: "dandy_algieba",
      gemini_voice: "Algieba",
      chirp_voice: "Algieba",
    },
    {
      id: "gachi",
      label: "本番ゲスト（有料キー）",
      note: "有料キー。有料TTS既定は Chirp 3 HD Algieba（Gemini dandy は⚙で聞き比べ）",
      cost_mode: "gachi",
      llm_free: "gemini",
      llm_paid: "gemini_paid",
      tts_free: "browser",
      tts_paid: "chirp3_hd",
      tts_paid_fallback: "gemini_tts",
      style: "dandy_algieba",
      gemini_voice: "Algieba",
      chirp_voice: "Algieba",
    },
    {
      id: "device",
      label: "端末だけ（完全無料）",
      note: "端末の読み上げのみ。料金はかかりません（LLMの無料枠は使います）",
      cost_mode: "free",
      llm_free: "gemini",
      llm_paid: "gemini_paid",
      tts_free: "browser",
      tts_paid: "browser",
      style: "none",
    },
    {
      id: "custom",
      label: "カスタム",
      note: "項目ごとに好みで設定します",
    },
  ];
  const AI_SFX_GAP_MS = 2500; // ゲスト確定後この時間を過ぎたら AI 効果音は捨てる
  const WRAP_LABEL = { ja: "締める", en: "Wrap up", ko: "마무리" };
  const SPEAKER_FALLBACK = {
    ja: { host: "ティーテンダー", guest: "あなた" },
    en: { host: "Host", guest: "You" },
    ko: { host: "진행자", guest: "나" },
  };
  const DEF_LLM_FREE = "gemini";
  const DEF_LLM_PAID = "gemini_paid";
  const DEF_TTS_FREE = "browser";
  const DEF_TTS_PAID = "chirp3_hd";
  const cfg = (k) => LS(k, DEF[k]);
  const STT = { ja: "ja-JP", en: "en-US", ko: "ko-KR" };
  const LANG_VOICE_PREFIX = { ja: "ja", en: "en", ko: "ko" };

  const S = {
    sid: null, running: false, ended: false, paused: false, state: "idle",
    pending: [], cutPending: false, events: [], loopId: 0, queued: [],
    status: null, lang: "ja", topicId: null, chunkIndex: 0, calls: 0,
    aiSpeakUntil: 0, bargeCooldownUntil: 0, recentSpeech: [], curSpeech: "",
    openingStage: "", phase: "", guestName: null, awaitingGuest: true, recGen: 0,
    needRecRebuild: false, recRebuildTimer: 0, echoWindowUntil: 0,
    bargeFloorRms: 0, bargeFloorUntil: 0,
    startedAt: 0, targetSec: 600, elapsedSec: 0, clockTimer: 0, wrapPending: false,
    paid: false, tts: "browser", paidNotice: "", costMode: "auto", keyLane: "dev",
    // 計測・発話デバウンス
    measureLog: [], latencyGuestEndAt: 0, latencyPending: false,
    lastLatencyMs: null, inFlightUtterance: false,
    utteranceBuf: "", utteranceTimer: 0, lastSentUtterance: "", lastSentAt: 0,
    utteranceSeq: 0, activeReplyId: null, staleReplyIds: Object.create(null),
    inFlightAbort: null, provisionalUntilPlay: null,
    timelineLog: [],
    sfxQueue: [], aiSfxLog: [], humLog: [], lotteryEnabled: true,
    humEnabled: true, humClipId: null, humStop: null,
    humManualPlaying: false, humQueued: false,
    humPlaylistRunning: false, humPlaylistStop: false,
    redoAbortText: null, inFlightGuestText: "", micWarmed: false,
    sttEngine: "device", sttEngineUsed: "device", redoCount: 0,
    speechMetrics: { echo_drops: 0, barge_ins: 0, stalls: 0, stt_latency_ms: [], redo: 0 },
    quality: { turns: 0, guest_chars: 0, ai_chars: 0, stt_sec: 0 },
    // 入力ゲート：認識文・確度・RMS 推移（音声本体は保存しない）
    sttGateLog: [], clarifyCount: 0, turnId: 0,
    lastSttConfidence: null, lastSttAlts: null,
    rmsSpeechSamples: [], rmsSpeechSince: 0,
  };
  function isIOSLike() {
    try { return /iPad|iPhone|iPod/.test(navigator.userAgent) || (navigator.platform === "MacIntel" && navigator.maxTouchPoints > 1); }
    catch (_) { return false; }
  }
  function webAudioVoiceOn() {
    try {
      if ($("setWebAudioVoice")) return !!$("setWebAudioVoice").checked;
    } catch (_) {}
    const v = cfg("webaudio_voice");
    if (v === "0") return false;
    if (v === "1") return true;
    return isIOSLike(); // 未設定時 iOS は既定オン
  }
  /**
   * 聞き取りの入り口:
   * - iPhone/iPad: 必ずアプリが getUserMedia で取る（Web Speech は入り口にしない）
   * - それ以外: 設定の stt_engine（既定 device）。gemini_live なら同様にアプリ取得
   * 転写は既存の無料 Gemini Transcribe Live（有料キーへは上げない）。
   */
  function defaultSttEngine() {
    return isIOSLike() ? "gemini_live" : "device";
  }
  function sttEngineChoice() {
    // iPhone は設定 UI より前でも Live 固定（Web Speech を入り口にしない）
    if (isIOSLike()) return "gemini_live";
    try {
      if ($("setSttEngine") && $("setSttEngine").value) return $("setSttEngine").value;
    } catch (_) {}
    return cfg("stt_engine") || "device";
  }
  /** アプリがマイクを取り、PCM を転写エンジンへ送る経路か（iPhone は常に true）。 */
  function listeningUsesAppCapture() {
    return isIOSLike() || sttEngineChoice() === "gemini_live";
  }
  function speechDbgLog(tag, data) {
    try { if (typeof Voice !== "undefined" && Voice.speechLog) Voice.speechLog(tag, data); } catch (_) {}
  }
  function ensureAudioSession() {
    try {
      if (navigator.audioSession && typeof navigator.audioSession.type !== "undefined") {
        navigator.audioSession.type = "play-and-record";
        speechDbgLog("audio_session", { type: navigator.audioSession.type || "play-and-record" });
        return navigator.audioSession.type || "play-and-record";
      }
    } catch (_) {}
    speechDbgLog("audio_session", { type: "unavailable" });
    return null;
  }
  /**
   * 端末 Web Speech がマイクを専有する経路か。
   * アプリ取得経路（iPhone / Live）では false。デスクトップ端末認識かつ barge オフのとき true
   * （並行 getUserMedia で認識が無音になるのを防ぐ）。
   */
  function deviceSttOwnsMic() {
    if (listeningUsesAppCapture()) return false;
    return !voiceBargeOn();
  }
  function metricBump(key, extra) {
    try {
      if (S.speechMetrics && key in S.speechMetrics && typeof S.speechMetrics[key] === "number") {
        S.speechMetrics[key] += 1;
      }
      speechDbgLog("metric_" + key, Object.assign({ totals: Object.assign({}, S.speechMetrics) }, extra || {}));
    } catch (_) {}
  }
  // 発話確定の無音待ち（短いほどテンポが上がる；誤分割とのバランス）
  // UTTERANCE_DEBOUNCE_MS は上部定数（既定 1100）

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
    if (r.cost_mode) S.costMode = r.cost_mode;
    if (r.key_lane) S.keyLane = r.key_lane;
    if (r.paid != null) S.paid = !!r.paid;
    if (r.tts) S.tts = r.tts;
    if (r.paid_notice != null) S.paidNotice = r.paid_notice || "";
    if (r.switch_notices && r.switch_notices.length) {
      r.switch_notices.forEach((msg) => { if (msg) add("sys", msg); });
      S.paidNotice = r.switch_notices[r.switch_notices.length - 1] || S.paidNotice;
    }
    syncPaidUi();
    syncClock();
    if (r.usage) renderQuota(r.usage);
  }
  function currentCostMode() {
    const v = ($("setCostMode") && $("setCostMode").value)
      || ($("setupCostMode") && $("setupCostMode").value)
      || S.costMode || cfg("cost_mode") || "auto";
    return ["free", "auto", "gachi"].includes(v) ? v : "auto";
  }
  function setFieldEnabled(el, on) {
    if (!el) return;
    el.disabled = !on;
    el.setAttribute("aria-disabled", on ? "false" : "true");
    const wrap = el.closest(".field") || el.closest("label");
    if (wrap) wrap.classList.toggle("field-disabled", !on);
  }
  function setFieldVisible(el, on) {
    if (!el) return;
    const wrap = el.closest(".field") || el.closest("label") || el;
    wrap.classList.toggle("hidden", !on);
    if (!on) {
      el.disabled = true;
      el.setAttribute("aria-disabled", "true");
      wrap.classList.add("field-disabled");
    }
  }
  /** 料金モード／端末プリセットに合わせて無料・有料欄の表示と選択可否を揃える。 */
  function syncCostModeFields() {
    const mode = currentCostMode();
    const preset = (window.__ttScenePresets && window.__ttScenePresets.getCurrent)
      ? window.__ttScenePresets.getCurrent() : (cfg("scene_preset") || "daily");
    const deviceOnly = preset === "device";
    const showFree = mode === "free" || mode === "auto" || deviceOnly;
    const showPaid = (mode === "gachi" || mode === "auto") && !deviceOnly;
    const enableFreeLlm = mode === "free" || mode === "auto" || deviceOnly;
    const enableFreeVoice = mode === "free" || mode === "auto" || deviceOnly;
    const enablePaid = showPaid;

    setFieldVisible($("llmFree"), showFree);
    setFieldVisible($("llmPaid"), showPaid);
    setFieldVisible($("setVoice"), showFree);
    setFieldVisible($("ttsPaid"), showPaid);

    setFieldEnabled($("llmFree"), enableFreeLlm);
    setFieldEnabled($("llmPaid"), enablePaid);
    setFieldEnabled($("setVoice"), enableFreeVoice);
    setFieldEnabled($("ttsPaid"), enablePaid);

    // 端末だけ：声はブラウザのみに固定（LLM無料は使える）
    if (deviceOnly && $("setVoice")) {
      if ([...$("setVoice").options].some((o) => o.value === "browser")) {
        $("setVoice").value = "browser";
        if ($("ttsFree")) $("ttsFree").value = "browser";
        setLS("tts_free", "browser");
        setLS("voice", "browser");
      }
      [...($("setVoice").options || [])].forEach((o) => {
        o.disabled = o.value !== "browser";
      });
    } else if ($("setVoice") && mode === "gachi") {
      // ガチでは無料の声欄自体を隠すので追加操作なし
    } else if ($("setVoice")) {
      [...($("setVoice").options || [])].forEach((o) => {
        if (o.disabled && o.textContent && o.textContent.indexOf("無効") >= 0) return;
        if (deviceOnly) return;
        // fillProviderSelect が付けた available=false 以外は再有効化
        if (o.textContent && o.textContent.indexOf("無効") >= 0) o.disabled = true;
        else if (o.value) o.disabled = false;
      });
    }

    let hint = "";
    if (deviceOnly) {
      hint = "端末だけ：端末の読み上げのみ（有料の声・有料モデルは使いません）";
    } else if (mode === "free") {
      hint = "開発・テスト（無料キー）：有料キーのモデルと声は選べません";
    } else if (mode === "gachi") {
      hint = "本番ゲスト（有料キー）：無料キー欄は使いません。有料TTS既定は Chirp Algieba";
    } else {
      hint = "両キー併用：無料キーと有料キーを手動で選びます（自動では切り替わりません）";
    }
    if ($("costModeFieldHint")) $("costModeFieldHint").textContent = hint;
    if ($("costModeVoiceHint")) {
      $("costModeVoiceHint").textContent = hint;
      $("costModeVoiceHint").classList.toggle("hidden", mode === "auto" && !deviceOnly);
    }
    if ($("setVoiceHint")) {
      if (deviceOnly) $("setVoiceHint").textContent = "端末の読み上げのみ";
      else if (mode === "gachi") $("setVoiceHint").textContent = "本番ゲストでは有料の声（既定 Chirp Algieba）を使います";
      else if (mode === "free") $("setVoiceHint").textContent = "開発・テストでは無料キーの声を使います";
      else $("setVoiceHint").textContent = "両キー併用でも自動では有料へ上がりません（手動切替）";
    }
  }
  function syncPaidUi() {
    const badge = $("paidBadge");
    if (badge) {
      badge.textContent = S.paid ? "有料" : "無料";
      badge.className = "paid-badge " + (S.paid ? "paid" : "free");
    }
    const chk = $("sessionPaid");
    // 手動ガチ＝有料寄り。auto で未昇格ならオフ
    if (chk) chk.checked = S.costMode === "gachi" || (S.costMode === "auto" && S.paid);
    const note = $("paidNotice");
    if (note) {
      note.textContent = S.paidNotice || "";
      note.classList.toggle("hidden", !S.paidNotice);
    }
    const active = S.tts || (S.paid ? (cfg("tts_paid") || DEF_TTS_PAID) : (cfg("tts_free") || cfg("voice") || DEF_TTS_FREE));
    if ($("setVoice") && !$("setVoice").disabled
        && [...$("setVoice").options].some((o) => o.value === active && !o.disabled)) {
      $("setVoice").value = active;
    }
    if ($("ttsFree") && $("setVoice")) $("ttsFree").value = $("setVoice").value;
    syncCostModeFields();
    syncVoiceEngineOpts();
    syncBrowserVoiceOpts();
    voiceBadge();
  }
  function usageDayKey() {
    return new Date().toISOString().slice(0, 10);
  }
  function usageMonthKey() {
    return new Date().toISOString().slice(0, 7);
  }
  function loadDeviceUsage() {
    try {
      const raw = localStorage.getItem("ttp_usage_tally");
      const j = raw ? JSON.parse(raw) : null;
      if (!j || typeof j !== "object") return { day: usageDayKey(), month: usageMonthKey(), free: {}, paid: {} };
      if (j.day !== usageDayKey()) j.free = {}, j.day = usageDayKey();
      if (j.month !== usageMonthKey()) {
        j.paid = Object.assign({}, j.paid || {}, { month_llm_calls: 0, month_tts_chars: 0 });
        j.month = usageMonthKey();
      }
      return j;
    } catch (_) {
      return { day: usageDayKey(), month: usageMonthKey(), free: {}, paid: {} };
    }
  }
  function saveDeviceUsage(u) {
    try { localStorage.setItem("ttp_usage_tally", JSON.stringify(u)); } catch (_) {}
  }
  function bumpDeviceUsage(kind, field, n) {
    const u = loadDeviceUsage();
    const bucket = kind === "paid" ? (u.paid = u.paid || {}) : (u.free = u.free || {});
    bucket[field] = (+bucket[field] || 0) + (n || 1);
    if (kind === "paid" && field === "llm_calls") {
      bucket.month_llm_calls = (+bucket.month_llm_calls || 0) + (n || 1);
    }
    if (kind === "paid" && field === "tts_chars") {
      bucket.month_tts_chars = (+bucket.month_tts_chars || 0) + (n || 0);
    }
    saveDeviceUsage(u);
  }
  function mergeUsage(server) {
    const dev = loadDeviceUsage();
    const out = JSON.parse(JSON.stringify(server || {}));
    const maxN = (a, b) => Math.max(+a || 0, +b || 0);
    if (out.free) {
      out.free.llm_calls_used = maxN(out.free.llm_calls_used, (dev.free || {}).llm_calls);
      out.free.tts_requests_used = maxN(out.free.tts_requests_used, (dev.free || {}).tts_requests);
      out.free.llm_calls_remaining = Math.max(0, (+out.free.llm_calls_cap || 0) - out.free.llm_calls_used);
      out.free.tts_requests_remaining = Math.max(0, (+out.free.tts_requests_cap || 0) - out.free.tts_requests_used);
      out.free.kind = out.free.kind || "estimated";
      out.free.device_merged = true;
    }
    if (out.paid) {
      out.paid.llm_calls_used = maxN(out.paid.llm_calls_used, (dev.paid || {}).llm_calls);
      out.paid.tts_chars_used = maxN(out.paid.tts_chars_used, (dev.paid || {}).tts_chars);
      out.paid.month_llm_calls = maxN(out.paid.month_llm_calls, (dev.paid || {}).month_llm_calls);
      out.paid.month_tts_chars = maxN(out.paid.month_tts_chars, (dev.paid || {}).month_tts_chars);
      out.paid.llm_calls_remaining = Math.max(0, (+out.paid.llm_calls_cap || 0) - out.paid.llm_calls_used);
      out.paid.tts_chars_remaining = Math.max(0, (+out.paid.tts_chars_cap || 0) - out.paid.tts_chars_used);
      out.paid.device_merged = true;
    }
    return out;
  }
  function formatQuota(u) {
    if (!u) return "—";
    const lines = [];
    const f = u.free || {};
    const p = u.paid || {};
    lines.push(u.title || "目安（アプリ内集計）");
    lines.push("【無料・" + (f.kind === "actual" ? "実測" : "推定") + (f.caps_unverified ? "・キャップ未検証" : "") + "】");
    lines.push("LLM残 " + (f.llm_calls_remaining != null ? f.llm_calls_remaining : "—")
      + " / " + (f.llm_calls_cap != null ? f.llm_calls_cap : "—")
      + "（使用 " + (f.llm_calls_used || 0) + "）");
    lines.push("TTS残 " + (f.tts_requests_remaining != null ? f.tts_requests_remaining : "—")
      + " / " + (f.tts_requests_cap != null ? f.tts_requests_cap : "—")
      + " req");
    if (f.caps_note) lines.push(f.caps_note);
    lines.push("【有料・" + (p.kind === "actual" ? "実測" : "推定") + (p.unit_prices_unverified ? "・単価未検証" : "") + "】");
    lines.push("LLM残 " + (p.llm_calls_remaining != null ? p.llm_calls_remaining : "—")
      + " / " + (p.llm_calls_cap != null ? p.llm_calls_cap : "—"));
    lines.push("TTS文字残 " + (p.tts_chars_remaining != null ? p.tts_chars_remaining : "—")
      + " / " + (p.tts_chars_cap != null ? p.tts_chars_cap : "—"));
    if (u.chirp_free_monthly_remaining && u.chirp_free_monthly_remaining.remaining != null) {
      const c = u.chirp_free_monthly_remaining;
      lines.push("Chirp無料枠残 " + c.remaining
        + (c.free_monthly != null ? (" / " + c.free_monthly) : "")
        + " 文字（月・目安）");
    }
    lines.push("月の目安 ¥" + (p.month_yen_used_estimated != null ? p.month_yen_used_estimated : "—")
      + " / ¥" + (p.month_budget_jpy != null ? p.month_budget_jpy : "—")
      + "（残 ¥" + (p.month_yen_remaining_estimated != null ? p.month_yen_remaining_estimated : "—") + "）");
    if (u.month_notion) {
      const mn = u.month_notion;
      const yen = mn.yen_total != null ? mn.yen_total : "—";
      lines.push((mn.label || "今月の推定（記録より）") + " ¥" + yen
        + (mn.sessions != null ? ("（" + mn.sessions + "番組）") : "")
        + (mn.ok === false && mn.note ? " — " + mn.note : ""));
    }
    const prov = u.providers || {};
    Object.keys(prov).forEach((name) => {
      const info = prov[name];
      if (!info) return;
      lines.push("実測 " + name + ": req残=" + (info.remaining_requests != null ? info.remaining_requests : "—")
        + " tok残=" + (info.remaining_tokens != null ? info.remaining_tokens : "—"));
    });
    if (u.exhausted_today && u.exhausted_today.length) {
      lines.push("本日枯渇: " + u.exhausted_today.join(", "));
    }
    const op = u.official_prices || {};
    if (op.openai_gpt6_luna && op.openai_gpt6_luna.confirmed) {
      const o = op.openai_gpt6_luna;
      lines.push("【OpenAI GPT-6 Luna・公式確認】入力 $" + o.usd_per_1m_input + " / 出力 $" + o.usd_per_1m_output + " per 1M tok（円換算: " + (o.jpy_conversion || "未確認") + "）");
    }
    lines.push("※サーバーは再起動でリセット。端末集計と大きい方を表示。");
    return lines.join("\n");
  }
  function renderMeasure() {
    const el = $("measureBody");
    const badge = $("latencyBadge");
    if (badge) {
      badge.textContent = S.lastLatencyMs != null ? ("計測 " + S.lastLatencyMs + "ms") : "計測 —";
    }
    if (!el) return;
    if (!S.measureLog.length) { el.textContent = "—"; return; }
    el.textContent = S.measureLog.slice(-12).map((m, i) => {
      const n = S.measureLog.length - 12 + i + 1;
      const idx = n > 0 ? n : i + 1;
      return "#" + idx
        + " 合計" + (m.total_ms != null ? m.total_ms + "ms" : "—")
        + " LLM" + (m.llm_ms != null ? m.llm_ms + "ms" : "—")
        + " TTS" + (m.tts_ms != null ? m.tts_ms + "ms" : "—")
        + " " + (m.llm_model || m.llm_provider || "?")
        + "/" + (m.tts || "?")
        + (m.hum ? (" 鼻歌" + (m.hum.clip_id || "") + (m.hum.played === false ? "(skip)" : "")) : "")
        + (m.question_repeated_previous ? " ⚠再質問" : "");
    }).join("\n");
  }
  function downloadMeasureJson() {
    const payload = {
      label: "計測",
      note: "ゲスト発話確定（最終認識）→最初の音声再生までの遅延など。公式請求ではありません。",
      session_id: S.sid,
      lang: S.lang,
      cost_mode: S.costMode,
      started_at: S.startedAt || null,
      turns: S.measureLog,
      ai_sfx: S.aiSfxLog,
      hum: S.humLog,
    };
    const blob = new Blob([JSON.stringify(payload, null, 2)], { type: "application/json" });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = "teatender-measure-" + (S.sid || "session").slice(0, 8) + ".json";
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 2000);
  }
  function markGuestSpeechFinal() {
    S.latencyGuestEndAt = Date.now();
    S.latencyPending = true;
  }
  function noteFirstAudio() {
    if (!S.latencyPending || !S.latencyGuestEndAt) return null;
    const ms = Math.max(0, Date.now() - S.latencyGuestEndAt);
    S.latencyPending = false;
    S.lastLatencyMs = ms;
    renderMeasure();
    return ms;
  }
  function renderQuotaLinks(u) {
    const html = ((u && u.dashboards) || []).map((d) =>
      '<a href="' + d.url + '" target="_blank" rel="noopener">' + (d.label || d.url) + "</a>"
    ).join(" ");
    ["quotaSettingsLinks", "quotaStageLinks"].forEach((id) => {
      const el = $(id);
      if (el) el.innerHTML = html || "";
    });
  }
  function renderQuota(serverUsage) {
    const merged = mergeUsage(serverUsage);
    const text = formatQuota(merged);
    ["quotaSettingsBody", "quotaStageBody"].forEach((id) => {
      const el = $(id);
      if (el) el.textContent = text;
    });
    updateChirpRemainingHint(merged);
    renderQuotaLinks(merged);
  }
  let _monthNotionCache = null;
  async function refreshMonthNotion() {
    try {
      const m = await fetch("/api/usage/month").then((r) => r.json());
      _monthNotionCache = m;
      return m;
    } catch (_) {
      return _monthNotionCache;
    }
  }
  async function refreshQuota() {
    try {
      const u = await fetch("/api/usage").then((r) => r.json());
      if (!_monthNotionCache) await refreshMonthNotion();
      if (_monthNotionCache) u.month_notion = _monthNotionCache;
      renderQuota(u);
    } catch (_) {}
  }
  function qualityPayload() {
    const q = S.quality || { turns: 0, guest_chars: 0, ai_chars: 0, stt_sec: 0 };
    const showMin = S.startedAt ? Math.max(0, (Date.now() - S.startedAt) / 60000) : 0;
    // Live STT の現セッション秒を加算（累計は quality.stt_sec）
    let sttSec = Number(q.stt_sec || 0) || 0;
    try {
      if (S.liveStt && typeof S.liveStt.ageMs === "number" && S.liveStt.ageMs > 0) {
        sttSec += S.liveStt.ageMs / 1000;
      }
    } catch (_) {}
    return {
      turns: Number(q.turns || 0) || 0,
      guest_chars: Number(q.guest_chars || 0) || 0,
      ai_chars: Number(q.ai_chars || 0) || 0,
      show_min: Math.round(showMin * 100) / 100,
      barge_ins: Number((S.speechMetrics && S.speechMetrics.barge_ins) || 0) || 0,
      redos: Number(S.redoCount || (S.speechMetrics && S.speechMetrics.redo) || 0) || 0,
      stt_sec: Math.round(sttSec * 10) / 10,
    };
  }
  function noteQualityChars(who, text) {
    const t = String(text || "");
    const n = t.length;
    if (!n) return;
    if (!S.quality) S.quality = { turns: 0, guest_chars: 0, ai_chars: 0, stt_sec: 0 };
    if (who === "user" || who === "guest" || who === "me") {
      S.quality.guest_chars += n;
      S.quality.turns += 1;
    } else if (who === "host") {
      S.quality.ai_chars += n;
    }
  }
  function flushUsageLog(kind, memo) {
    if (!S.sid) return;
    const body = {
      session_id: S.sid,
      kind: kind || "番組終了",
      memo: memo || "",
      lang: S.lang,
      scene_preset: (window.__ttScenePresets && window.__ttScenePresets.getCurrent)
        ? window.__ttScenePresets.getCurrent() : (cfg("scene_preset") || "daily"),
      llm: S.paid ? (($("llmPaid") && $("llmPaid").value) || "") : (($("llmFree") && $("llmFree").value) || ""),
      tts: S.tts || "",
      stt_engine: sttEngineChoice(),
      quality: qualityPayload(),
    };
    try {
      if (navigator.sendBeacon) {
        const blob = new Blob([JSON.stringify(body)], { type: "application/json" });
        if (navigator.sendBeacon("/api/usage/beacon", blob)) return;
      }
    } catch (_) {}
    try {
      fetch("/api/usage/log", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
        keepalive: true,
      }).catch(() => {});
    } catch (_) {}
  }
  let usageMidTimer = 0;
  function startUsageMidFlush() {
    stopUsageMidFlush();
    usageMidTimer = setInterval(() => {
      if (!S.running || S.ended || !S.sid) return;
      flushUsageLog("途中経過", "heartbeat");
    }, 5 * 60 * 1000);
  }
  function stopUsageMidFlush() {
    if (usageMidTimer) { clearInterval(usageMidTimer); usageMidTimer = 0; }
  }
  function snapshotSpeechDebugForPhone() {
    try {
      const lines = Voice.getSpeechDebug();
      const events = (S.events || []).filter((e) =>
        e && (e.type === "user_text" || e.type === "user_text_coalesced" || e.type === "utterance_hold_short"
          || e.type === "utterance_drop_short" || e.type === "echo_ignored" || e.type === "barge_in"
          || e.type === "speak" || e.type === "stt_stall" || e.type === "user_text_too_short"
          || e.type === "timeline"
          || e.type === "input_gate_reject" || e.type === "gate_clarify" || e.type === "utterance_hold_gate")
      ).slice(-120);
      const gateTail = (S.sttGateLog || []).slice(-40).map((e) => JSON.stringify(e));
      const blob = [
        "# teatender speech debug " + new Date().toISOString(),
        "sid=" + (S.sid || ""),
        "tempo=" + tempoId() + " rate=" + speakingRate(),
        "stt=" + (S.sttEngineUsed || ""),
        "",
        "# timeline",
        ...(S.timelineLog || []).slice(-80).map((e) => JSON.stringify(e)),
        "",
        "# speechDebugLog",
        ...lines,
        "",
        "# input gate (no audio)",
        ...gateTail,
        "",
        "# key events",
        ...events.map((e) => JSON.stringify(e)),
      ].join("\n");
      localStorage.setItem("ttp_last_speech_debug", blob.slice(0, 120000));
    } catch (_) {}
  }

  function log(type, data) {
    const e = Object.assign({ type, t: Date.now() }, data || {});
    S.events.push(e);
    if (S.events.length > 400) S.events.shift();
  }
  /** 認識〜再生の時系列デバッグ（recognized / discarded / sent / generated / played）。 */
  function timeline(phase, data) {
    const row = Object.assign({ phase, t: Date.now() }, data || {});
    S.timelineLog.push(row);
    if (S.timelineLog.length > 300) S.timelineLog.shift();
    log("timeline", row);
    try { Voice.speechLog("timeline_" + phase, row); } catch (_) {}
  }
  function nextUtteranceId() {
    S.utteranceSeq = (S.utteranceSeq || 0) + 1;
    return "u" + S.utteranceSeq + "_" + Date.now().toString(36);
  }
  function pendingText(item) {
    if (item == null) return "";
    return typeof item === "string" ? item : String(item.text || "");
  }
  function pendingId(item) {
    if (item == null) return null;
    return typeof item === "string" ? null : (item.id || null);
  }
  const replyHooks = {
    invalidateInFlightReply(reason) {
      const id = S.activeReplyId || S.provisionalUntilPlay;
      if (id) {
        S.staleReplyIds[id] = reason || "stale";
        timeline("discarded", { reason: reason || "stale_reply", utterance_id: id, where: "invalidate" });
      }
      if (S.inFlightAbort) {
        try { S.inFlightAbort.abort(); } catch (_) {}
        S.inFlightAbort = null;
      }
    },
  };
  function invalidateInFlightReply(reason) {
    return replyHooks.invalidateInFlightReply(reason);
  }
  function isReplyStale(id) {
    if (!id) return false;
    if (S.staleReplyIds[id]) return true;
    if (S.activeReplyId && S.activeReplyId !== id) return true;
    return false;
  }
  function postTtsGuardMs(opening) {
    try {
      const raw = LS(POST_TTS_GUARD_LS_KEY, "");
      if (raw !== "" && raw != null) {
        const v = +raw;
        if (Number.isFinite(v) && v >= 0 && v <= 2500) return v;
      }
    } catch (_) {}
    return opening ? AI_SPEAK_GATE_END_OPENING_MS : AI_SPEAK_GATE_END_MS;
  }
  function ensureListeningIndicator() {
    let el = document.getElementById("listeningIndicator");
    if (el) return el;
    try {
      if (!document.getElementById("listeningIndicatorStyle")) {
        const st = document.createElement("style");
        st.id = "listeningIndicatorStyle";
        st.textContent = [
          ".listening-indicator{display:inline-flex;align-items:center;gap:8px;margin:0 0 8px;padding:6px 12px;",
          "border-radius:999px;font-size:13px;font-weight:700;letter-spacing:.02em;color:#0b3d5c;",
          "background:linear-gradient(90deg,#cde9ff,#e8f6ff);border:1px solid #7eb6d9}",
          ".listening-indicator.hidden{display:none}",
          ".listening-indicator.on::before{content:'';width:8px;height:8px;border-radius:50%;background:#1a8fd0;",
          "box-shadow:0 0 0 0 rgba(26,143,208,.55);animation:tt-listening-pulse 1.2s ease-out infinite}",
          "@keyframes tt-listening-pulse{0%{box-shadow:0 0 0 0 rgba(26,143,208,.5)}",
          "70%{box-shadow:0 0 0 10px rgba(26,143,208,0)}100%{box-shadow:0 0 0 0 rgba(26,143,208,0)}}",
        ].join("");
        document.head.appendChild(st);
      }
      el = document.createElement("div");
      el.id = "listeningIndicator";
      el.className = "listening-indicator hidden";
      el.setAttribute("role", "status");
      el.setAttribute("aria-live", "polite");
      el.textContent = "聞いています";
      const host = $("now") && $("now").parentElement;
      if (host) host.insertBefore(el, $("now"));
      else document.body.appendChild(el);
    } catch (_) { return null; }
    return el;
  }
  function setListeningIndicator(on) {
    try {
      const el = ensureListeningIndicator();
      if (!el) return;
      if (on) {
        el.classList.remove("hidden");
        el.classList.add("on");
        el.textContent = "聞いています";
      } else {
        el.classList.add("hidden");
        el.classList.remove("on");
      }
    } catch (_) {}
  }
  function setState(st) {
    S.state = st;
    const map = { idle: "待機中", speaking: "ホスト発話中", listening: "うん、聞いてます", talking: "あなたの番", thinking: "考え中", paused: "一時停止", ended: "終了" };
    $("stateBadge").textContent = map[st] || st;
    $("stateBadge").className = "status " + st;
    try {
      if (st !== "listening") $("now").classList.remove("listening-cue");
    } catch (_) {}
    // 受け付け中のみ明確な listening 表示
    setListeningIndicator(st === "listening" || st === "talking");
  }
  function showListeningCue() {
    // ゲスト発話を優先：追加の TTS は出さず、UI だけ「聞いてます」
    setState("listening");
    try {
      $("nowText").textContent = LISTENING_CUE;
      $("now").classList.add("listening-cue");
      $("now").classList.remove("cut");
      setListeningIndicator(true);
    } catch (_) {}
  }
  function speakerLabel(who) {
    const lang = S.lang || "ja";
    const fromStatus = S.status && S.status.freetalk && S.status.freetalk.speaker_labels;
    const pack = (fromStatus && fromStatus[lang]) || SPEAKER_FALLBACK[lang] || SPEAKER_FALLBACK.ja;
    if (who === "host") return pack.host || SPEAKER_FALLBACK.ja.host;
    if (who === "user" || who === "guest" || who === "me") return pack.guest || SPEAKER_FALLBACK.ja.guest;
    return "";
  }
  function add(who, text, opts) {
    const d = document.createElement("div");
    const role = who === "user" ? "me" : who; // host | me | sys
    d.className = "msg " + role;
    d.setAttribute("data-who", role);
    if (text && (role === "host" || role === "me")) noteQualityChars(who, text);
    if (role === "host" || role === "me") {
      const tag = document.createElement("span");
      tag.className = "msg-who";
      tag.textContent = speakerLabel(who);
      d.appendChild(tag);
      const body = document.createElement("div");
      body.className = "msg-body";
      if (text) body.textContent = text;
      d.appendChild(body);
      if (role === "me" && opts && opts.voice) {
        d.setAttribute("data-utter", text);
        const actions = document.createElement("div");
        actions.className = "msg-actions";
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "redo-utter";
        btn.textContent = REDO_LABEL[S.lang] || REDO_LABEL.ja;
        btn.title = "この認識を取り消して聞き直す";
        btn.addEventListener("click", (ev) => {
          ev.preventDefault();
          ev.stopPropagation();
          redoGuestUtterance(d, text);
        });
        actions.appendChild(btn);
        d.appendChild(actions);
      }
      $("log").appendChild(d);
      $("log").scrollTop = $("log").scrollHeight;
      return body; // callers append into speech body
    }
    if (text) d.textContent = text;
    $("log").appendChild(d);
    $("log").scrollTop = $("log").scrollHeight;
    return d;
  }
  function redoGuestUtterance(el, text) {
    const t = (text || "").trim();
    if (!t) return;
    // pending / デバウンス中なら捨てる。送信中ならホスト返答を再生しない。
    S.pending = S.pending.filter((p) => pendingText(p) !== t);
    invalidateInFlightReply("redo");
    if ((S.utteranceBuf || "").includes(t) || S.utteranceBuf === t) {
      S.utteranceBuf = "";
      if (S.utteranceTimer) { clearTimeout(S.utteranceTimer); S.utteranceTimer = 0; }
    }
    if (S.lastSentUtterance === t.replace(/\s+/g, " ")) {
      S.lastSentUtterance = "";
      S.lastSentAt = 0;
    }
    if (S.inFlightUtterance && (S.inFlightGuestText === t || S.inFlightGuestText.replace(/\s+/g, " ") === t.replace(/\s+/g, " "))) {
      S.redoAbortText = S.inFlightGuestText || t;
    }
    try {
      if (el) {
        el.classList.add("discarded");
        const body = el.querySelector(".msg-body");
        if (body && !body.dataset.redone) {
          body.dataset.redone = "1";
          body.textContent = (body.textContent || t) + "（取り消し）";
        }
        const btn = el.querySelector(".redo-utter");
        if (btn) btn.disabled = true;
      }
    } catch (_) {}
    S.redoCount = (S.redoCount || 0) + 1;
    metricBump("redo", { text: t.slice(0, 80), count: S.redoCount });
    log("utterance_redo", { text: t.slice(0, 80), count: S.redoCount, engine: S.sttEngineUsed });
    setState("listening");
    userTurnBgm(true);
    try {
      Mic.pushStart();
    } catch (_) {
      showListeningCue();
    }
  }
  function setAI(ai) {
    if (!ai) return;
    $("aiBadge").textContent = (ai.label || "AI") + "　" + (ai.calls != null ? ai.calls + "/" + (ai.max_calls || "?") : "");
    if (ai.harness) {
      const hint = {excluded: "対象外", unavailable: "同期失敗", loading: "取得中", cached: "前回分"};
      $("aiBadge").textContent += " ｜原則 " + (hint[ai.harness] || "") + (ai.rule_count || 0) + "件";
    }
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
  function tempoId() {
    const t = cfg("tempo") || DEF.tempo || "fast";
    return (t === "slow" || t === "normal" || t === "fast") ? t : "fast";
  }
  function speakingRate() {
    const fromTempo = TEMPO_RATES[tempoId()];
    if (fromTempo) return fromTempo;
    return Math.max(0.7, Math.min(1.4, (+cfg("rate") || 120) / 100));
  }
  const SHORT_ACK_WORDS = new Set([
    // JA（1文字含む）
    "あ", "う", "ん", "え", "は", "はい", "うん", "ええ", "そう", "ある", "あるよ", "あります", "ない", "なし",
    "同じ", "別", "違う",
    // EN
    "y", "n", "yes", "yeah", "yep", "ok", "okay", "sure", "no", "nope", "same", "diff", "different",
    // KO
    "네", "응", "어", "음", "예", "있어요", "없어요", "같아", "같아요", "달라", "달라요",
  ]);
  function extractHostChoiceOptions(hostText) {
    const t = String(hostText || "").trim();
    if (!t) return [];
    const out = [];
    const push = (s) => {
      const c = String(s || "").trim().replace(/[？?！!。．\s　「」『』\"'“”]+/g, "");
      if (c && c.length <= 16 && !out.includes(c)) out.push(c);
    };
    let m;
    m = t.match(/([^？?\n,]{1,24}?)\s*(?:、|，|,)?\s*それとも\s*([^？?\n]{1,24})/);
    if (m) { push(m[1]); push(m[2]); }
    m = t.match(/([^？?\n,]{1,24}?)\s+or\s+([^？?\n]{1,24})/i);
    if (m) { push(m[1]); push(m[2]); }
    m = t.match(/([^？?\n,]{1,24}?)\s*,\s*or\s+([^？?\n]{1,24})/i);
    if (m) { push(m[1]); push(m[2]); }
    m = t.match(/([^？?\n,]{1,24}?)\s*(?:,|，)?\s*아니면\s*([^？?\n]{1,24})/);
    if (m) { push(m[1]); push(m[2]); }
    m = t.match(/([^？?\n]{1,16}?)[か？?]\s*[^？?\n]{0,8}?([^？?\n]{1,16}?)[か？?]/);
    if (m && /[か?]/.test(t)) { push(m[1]); push(m[2]); }
    return out;
  }
  function isChoiceOptionUtterance(text) {
    const compact = String(text || "").trim().replace(/[\s　]/g, "");
    if (!compact) return false;
    const hosts = [];
    if (S.curSpeech) hosts.push(S.curSpeech);
    for (let i = S.recentSpeech.length - 1; i >= 0 && hosts.length < 3; i--) hosts.push(S.recentSpeech[i]);
    for (const h of hosts) {
      for (const opt of extractHostChoiceOptions(h)) {
        if (compact === opt || opt === compact || compact.startsWith(opt) || opt.startsWith(compact)) {
          return true;
        }
        // 助詞落ち
        const bare = opt.replace(/(です|ます|ですか|ますか|だよ|だね|よ|ね)$/u, "");
        if (bare && (compact === bare || bare.startsWith(compact) || compact.startsWith(bare))) return true;
      }
    }
    return false;
  }
  /** Chirp 専用の落ち着いた話速（Gemini/端末テンポとは別）。既定≈0.95 */
  function chirpSpeakingRate() {
    const fromTempo = CHIRP_TEMPO_RATES[tempoId()];
    if (fromTempo) return fromTempo;
    return 0.95;
  }
  function ttsSpeakingRate(voiceName) {
    if (voiceName === "chirp3_hd") return chirpSpeakingRate();
    return speakingRate();
  }
  function updateChirpRemainingHint(usageOrStatus) {
    const el = $("chirpFreeRemainingHint");
    if (!el) return;
    const fromUsage = usageOrStatus && usageOrStatus.chirp_free_monthly_remaining;
    const fromVoices = S.status && S.status.voices && S.status.voices.chirp_free_monthly_remaining;
    const info = fromUsage || fromVoices;
    if (!info || info.remaining == null) {
      el.textContent = "";
      return;
    }
    const rem = info.remaining;
    const free = info.free_monthly != null ? info.free_monthly : 1000000;
    el.textContent = "Chirp無料枠（月）残り 約" + rem.toLocaleString() + " / " + free.toLocaleString() + " 文字（目安）";
  }
  function isTooShortUtterance(text) {
    const t = String(text || "").trim();
    if (!t) return true;
    const compact = t.replace(/[\s　]/g, "");
    if (!compact) return true;
    if (SHORT_ACK_WORDS.has(compact) || SHORT_ACK_WORDS.has(compact.toLowerCase())) return false;
    if (isChoiceOptionUtterance(compact)) return false;
    if (compact.length <= 1) return true;
    if (/^[A-Za-z]$/.test(compact)) return true;
    return false;
  }
  // 入力ゲート定数（speech/input_gate.py と同値）
  const GATE_CONFIDENCE_REJECT = 0.35;
  const GATE_CONFIDENCE_HOLD = 0.55;
  const GATE_RMS_VOICE_FLOOR = 0.02;
  const GATE_FLAT_NOISE_AVG_MIN = 0.08;
  const GATE_FLAT_NOISE_RANGE_MAX = 0.045;
  const GATE_SPEECH_PEAK_RATIO = 1.55;
  const GATE_SPEECH_RANGE_MIN = 0.035;
  const GATE_CLARIFY = {
    ja: "ごめん、ちょっと聞き取れなかった。もう一度話してもらえる？",
    en: "Sorry — I didn't quite catch that. Could you say it again?",
    ko: "미안, 잘 못 들었어. 한 번만 더 말해 줄래?",
  };
  function compactUtterLen(text) {
    return String(text || "").replace(/[\s　]/g, "").length;
  }
  function summarizeRmsSamples(samples) {
    const arr = (samples || []).filter((x) => typeof x === "number" && !Number.isNaN(x));
    if (!arr.length) return null;
    let sum = 0, mn = arr[0], mx = arr[0];
    for (const v of arr) {
      sum += v;
      if (v < mn) mn = v;
      if (v > mx) mx = v;
    }
    return {
      samples: arr.length,
      min: +mn.toFixed(4),
      max: +mx.toFixed(4),
      avg: +(sum / arr.length).toFixed(4),
    };
  }
  function classifyRms(rms) {
    if (!rms || typeof rms !== "object") return "unknown";
    const n = rms.samples | 0;
    if (n < 3) return "unknown";
    const avg = +rms.avg || 0;
    const mn = rms.min != null ? +rms.min : avg;
    const mx = rms.max != null ? +rms.max : avg;
    const rng = Math.max(0, mx - mn);
    if (mx < GATE_RMS_VOICE_FLOOR && avg < GATE_RMS_VOICE_FLOOR) return "none";
    if (avg >= GATE_FLAT_NOISE_AVG_MIN && rng <= GATE_FLAT_NOISE_RANGE_MAX) return "flat_noise";
    const peakRatio = avg > 1e-6 ? (mx / avg) : 0;
    if (peakRatio >= GATE_SPEECH_PEAK_RATIO || rng >= GATE_SPEECH_RANGE_MIN) return "speech_like";
    if (avg >= GATE_RMS_VOICE_FLOOR) return "weak";
    return "none";
  }
  /** 認識結果を LLM に渡す前の判定（accept|hold|reject）。音声は扱わない。 */
  function evaluateInputGate(transcript, opts) {
    const o = opts || {};
    const text = String(transcript || "").trim();
    const rms = o.rms || null;
    const rmsClass = classifyRms(rms);
    const likelySpeech = rmsClass === "speech_like" || rmsClass === "weak";
    const clarifyCount = o.clarifyCount | 0;
    if (!text) {
      return { decision: "reject", reason: "empty", clarify: false, rms_class: rmsClass, likely_speech: likelySpeech };
    }
    if (o.isFinal === false) {
      return { decision: "hold", reason: "interim_only", clarify: false, rms_class: rmsClass, likely_speech: likelySpeech };
    }
    if (isTooShortUtterance(text)) {
      return { decision: "hold", reason: "too_short", clarify: false, rms_class: rmsClass, likely_speech: likelySpeech };
    }
    if (rmsClass === "none") {
      return { decision: "reject", reason: "no_voice_energy", clarify: false, rms_class: rmsClass, likely_speech: false };
    }
    if (rmsClass === "flat_noise") {
      return { decision: "reject", reason: "flat_noise", clarify: false, rms_class: rmsClass, likely_speech: false };
    }
    let conf = o.confidence;
    if (conf != null) {
      conf = Number(conf);
      if (Number.isNaN(conf)) conf = null;
    }
    if (conf != null) {
      if (conf < GATE_CONFIDENCE_REJECT) {
        return {
          decision: "reject",
          reason: "low_confidence",
          clarify: !!(likelySpeech && clarifyCount < 1),
          rms_class: rmsClass,
          likely_speech: likelySpeech,
        };
      }
      if (conf < GATE_CONFIDENCE_HOLD && compactUtterLen(text) < 8) {
        return {
          decision: "hold",
          reason: "uncertain_short",
          clarify: false,
          rms_class: rmsClass,
          likely_speech: likelySpeech,
        };
      }
    }
    if (rmsClass === "unknown" && conf == null && compactUtterLen(text) < 3) {
      return {
        decision: "hold",
        reason: "thin_unknown",
        clarify: false,
        rms_class: rmsClass,
        likely_speech: likelySpeech,
      };
    }
    return {
      decision: "accept",
      reason: "ok",
      clarify: false,
      rms_class: rmsClass,
      likely_speech: likelySpeech,
    };
  }
  function pushGateLog(entry) {
    if (!S.sttGateLog) S.sttGateLog = [];
    S.sttGateLog.push(entry);
    if (S.sttGateLog.length > 300) S.sttGateLog.shift();
    try { renderGateLog(); } catch (_) {}
  }
  function renderGateLog() {
    const el = $("gateLogBody");
    if (!el) return;
    const rows = (S.sttGateLog || []).slice(-14);
    if (!rows.length) { el.textContent = "—"; return; }
    el.textContent = rows.map((e, i) => {
      const n = (S.sttGateLog.length - rows.length) + i + 1;
      return "#" + n
        + " " + (e.decision || "?")
        + (e.reason ? ("/" + e.reason) : "")
        + " conf=" + (e.confidence != null ? e.confidence : "—")
        + " rms=" + (e.rms_class || "—")
        + " llm=" + (e.llm_called ? "Y" : "N")
        + " 「" + String(e.transcript || "").slice(0, 24) + "」";
    }).join("\n");
  }
  function downloadGateJson() {
    const payload = {
      label: "入力ゲートログ",
      note: "聞き取った文・確度・音量推移の要約・判定。マイク音声そのものは含みません。",
      session_id: S.sid,
      lang: S.lang,
      stt_engine: S.sttEngineUsed || sttEngineChoice(),
      started_at: S.startedAt || null,
      exported_at: new Date().toISOString(),
      clarify_count: S.clarifyCount || 0,
      turns: S.sttGateLog || [],
    };
    const blob = new Blob([JSON.stringify(payload, null, 2)], { type: "application/json" });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = "teatender-stt-gate-" + (S.sid || "session").slice(0, 8) + ".json";
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 2000);
  }
  function downloadGateCsv() {
    const rows = S.sttGateLog || [];
    const cols = [
      "turn_id", "ts", "stt_engine", "transcript", "confidence",
      "rms_min", "rms_max", "rms_avg", "rms_samples", "rms_class",
      "decision", "reason", "llm_called", "clarify", "alternatives",
    ];
    const esc = (v) => {
      const s = v == null ? "" : String(v);
      if (/[",\n]/.test(s)) return '"' + s.replace(/"/g, '""') + '"';
      return s;
    };
    const lines = [cols.join(",")];
    for (const e of rows) {
      const rms = e.rms || {};
      lines.push([
        e.turn_id, e.ts, e.stt_engine, e.transcript, e.confidence,
        rms.min, rms.max, rms.avg, rms.samples, e.rms_class,
        e.decision, e.reason, e.llm_called, e.clarify,
        e.alternatives ? JSON.stringify(e.alternatives) : "",
      ].map(esc).join(","));
    }
    const blob = new Blob([lines.join("\n")], { type: "text/csv" });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = "teatender-stt-gate-" + (S.sid || "session").slice(0, 8) + ".csv";
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 2000);
  }
  async function playGateClarifyOnce() {
    if ((S.clarifyCount || 0) >= 1) return;
    S.clarifyCount = (S.clarifyCount || 0) + 1;
    const line = GATE_CLARIFY[S.lang] || GATE_CLARIFY.ja;
    log("gate_clarify", { text: line, count: S.clarifyCount });
    speechLog("gate_clarify", { text: line.slice(0, 40) });
    add("sys", line);
    try {
      noteAiSpeech(line);
      await Voice.speak(line, { onStart: () => setState("speaking") });
      markAiSpeakEnd();
    } catch (_) {}
    setState("listening");
  }
  function utteranceDebounceMs(buf) {
    const t = String(buf || "").trim().replace(/[\s　]/g, "");
    if (t.length < 8) return UTTERANCE_DEBOUNCE_SHORT_MS;
    return UTTERANCE_DEBOUNCE_MS;
  }
  function noteAiSpeech(text) {
    const t = (text || "").trim();
    S.aiSpeakUntil = Date.now() + AI_SPEAK_GATE_START_MS;
    if (!t) return;
    S.curSpeech = t;
    S.recentSpeech.push(t);
    if (S.recentSpeech.length > 6) S.recentSpeech.shift();
  }
  function markAiSpeakEnd() {
    // opening 判定は main（await_name 廃止）。ガード長は PR#26 の設定可能 postTtsGuardMs。
    const opening = S.phase === "opening" || S.chunkIndex <= 1;
    const tail = postTtsGuardMs(opening);
    S.aiSpeakEndedAt = Date.now();
    S.aiSpeakUntil = Date.now() + tail;
    // C3: 文字列エコーはゲート終了直後の3秒だけ
    S.echoWindowUntil = Date.now() + tail + 3000;
    scheduleRecRebuildAfterGate(tail);
  }
  function aiSpeakingGate() {
    return Voice.speaking() || S.state === "speaking" || Date.now() < (S.aiSpeakUntil || 0);
  }
  /** TTS 終了後に開いた新しい発話区間は、ポスト TTS 時間ゲートで落とさない。 */
  function voiceGateBlocksFreshSpeech() {
    // 再生中本体は常にブロック。ただし performChunk 後もしばらく S.state が
    // speaking のまま残るため、それだけで落とすと直後の実発話が消える。
    if (Voice.speaking()) return true;
    const inSpeakWindow = S.state === "speaking" || Date.now() < (S.aiSpeakUntil || 0);
    if (!inSpeakWindow) return false;
    try {
      if (Mic && Mic.freshSpeechAfterTts && Mic.freshSpeechAfterTts()) return false;
    } catch (_) {}
    return true;
  }
  function scheduleRecRebuildAfterGate(delayMs) {
    if (!S.needRecRebuild) return;
    if (S.recRebuildTimer) clearTimeout(S.recRebuildTimer);
    S.recRebuildTimer = setTimeout(() => {
      S.recRebuildTimer = 0;
      if (!S.needRecRebuild) return;
      S.needRecRebuild = false;
      try { Mic.rebuildRecAfterGate && Mic.rebuildRecAfterGate(); } catch (_) {}
    }, Math.max(0, delayMs | 0));
  }
  function noteGateSttDrop() {
    S.needRecRebuild = true;
    if (!Voice.speaking() && S.state !== "speaking") {
      const rem = Math.max(0, (S.aiSpeakUntil || 0) - Date.now());
      scheduleRecRebuildAfterGate(rem);
    }
  }
  function applyChunkMeta(r) {
    if (!r) return;
    if (r.opening_stage != null) S.openingStage = r.opening_stage;
    if (r.phase) S.phase = r.phase;
    if (r.guest_name != null) S.guestName = r.guest_name;
    if (r.awaiting_guest != null) S.awaitingGuest = !!r.awaiting_guest;
    else if (r.awaiting_listener != null) S.awaitingGuest = !!r.awaiting_listener;
  }
  function applyChunkLang(r) {
    applyChunkMeta(r);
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
    const sayText = (t) => {
      const lang = S.lang || "ja";
      const spoken = lang === "en" ? "Tea Tender" : (lang === "ko" ? "티텐더" : "ティーテンダー");
      return String(t || "").replace(/tea\s*tender/gi, spoken).trim();
    };
    function provider() {
      return S.tts
        || (S.paid ? (($("ttsPaid") && $("ttsPaid").value) || cfg("tts_paid") || DEF_TTS_PAID)
                   : (($("setVoice") && $("setVoice").value) || cfg("tts_free") || cfg("voice") || DEF_TTS_FREE))
        || "browser";
    }
    function ttsVoiceParam(voiceName) {
      const lang = S.lang || "ja";
      if (voiceName === "gemini_tts") {
        const styleId = LS("gemini_style_" + lang, "") || (S.status && S.status.voices && S.status.voices.default_speaking_style) || "dandy_algieba";
        if (styleId === "dandy_algieba") return "Algieba";
        return LS("gemini_voice_" + lang, "") || "";
      }
      if (voiceName === "chirp3_hd") {
        return LS("chirp_voice_" + lang, "")
          || (S.status && S.status.voices && S.status.voices.default_chirp_speaker)
          || "Algieba";
      }
      return "";
    }
    function ttsStyleParam(voiceName) {
      if (voiceName !== "gemini_tts") return "";
      const lang = S.lang || "ja";
      const def = (S.status && S.status.voices && S.status.voices.default_speaking_style) || "dandy_algieba";
      return LS("gemini_style_" + lang, "") || def;
    }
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
    let voiceHandle = null;
    function stopAida() {
      if (voiceHandle && voiceHandle.stop) {
        try { voiceHandle.stop(0); } catch (_) {}
        voiceHandle = null;
      }
      try { if (Mixer.stopVoice) Mixer.stopVoice(0); } catch (_) {}
      if (!aidaEl) return;
      try { aidaEl.onended = null; aidaEl.pause(); aidaEl.currentTime = 0; } catch (_) {}
    }
    function speakAida(url, onStart, playbackRate) {
      return new Promise(async (resolve) => {
        if (cancelled) return resolve("cut");
        let done = false;
        const finish = (st) => { if (done) return; done = true; resolveCur = null; voiceHandle = null; resolve(st); };
        resolveCur = () => { stopAida(); finish("cut"); };
        const rate = Math.max(0.7, Math.min(1.4, +(playbackRate != null ? playbackRate : speakingRate()) || 1));
        if (webAudioVoiceOn() && Mixer.playVoiceUrl) {
          try {
            const handle = await Mixer.playVoiceUrl(url, {
              playbackRate: rate,
              onStart: () => { if (onStart) onStart(); speechLog("voice_path", { path: "webaudio", rate }); },
              onEnded: () => finish(cancelled ? "cut" : "done"),
            });
            if (handle && handle.ok) {
              voiceHandle = handle;
              return;
            }
            speechLog("voice_path", { path: "webaudio_fallback_html", rate });
          } catch (_) {
            speechLog("voice_path", { path: "webaudio_error_html" });
          }
        }
        const a = new Audio(url);
        aidaEl = a;
        try { a.playbackRate = rate; } catch (_) {}
        a.onplay = () => { if (onStart) onStart(); speechLog("voice_path", { path: "html_audio", rate }); };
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
        u.rate = Math.max(0.7, Math.min(1.4, speakingRate()));
        u.pitch = Math.max(0.7, Math.min(1.4, (+cfg("pitch") || 100) / 100));
        u.volume = 1;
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
    // speakAida / speakServerTts already call onStart when audio begins
    async function fetchServerTtsBlob(voiceName, text) {
      const q = new URLSearchParams({
        voice: voiceName,
        text: text,
        lang: S.lang || "ja",
        paid: S.paid ? "1" : "0",
        rate: String(ttsSpeakingRate(voiceName)),
      });
      if (S.sid) q.set("session_id", S.sid);
      const tv = ttsVoiceParam(voiceName);
      if (tv) q.set("tts_voice", tv);
      const ts = ttsStyleParam(voiceName);
      if (ts && ts !== "none") q.set("tts_style", ts);
      else if (voiceName === "gemini_tts") q.set("tts_style", "none");
      const res = await fetch("/api/tts?" + q.toString());
      if (!res.ok) {
        let reason = "tts_error";
        try { const j = await res.json(); reason = j.error || reason; } catch (_) {}
        const err = new Error(reason);
        err.ttsReason = reason;
        throw err;
      }
      return await res.blob();
    }
    async function speakServerTts(voiceName, text, onStart) {
      try {
        let blob;
        try {
          blob = await fetchServerTtsBlob(voiceName, text);
        } catch (e) {
          const reason = (e && e.ttsReason) || "tts_error";
          if (S.costMode === "auto" && S.sid && !S.paid) {
            try {
              const info = await api("/api/freetalk/paid", {
                session_id: S.sid, tts_fail: true, reason,
              });
              applyTiming(info);
              if (info.tts && info.tts !== voiceName && info.tts !== "browser") {
                return await speakServerTts(info.tts, text, onStart);
              }
            } catch (_) {}
          }
          return "fallback";
        }
        const url = URL.createObjectURL(blob);
        // Chirp は API speakingRate、Gemini はスタイル＋軽めの再生倍率（二重加速を避ける）
        const playRate = (voiceName === "gemini_tts") ? Math.min(1.15, Math.max(1.0, speakingRate() * 0.96)) : 1.0;
        const r = await speakAida(url, onStart, playRate);
        URL.revokeObjectURL(url);
        if (r !== "fallback") {
          if (voiceName === "chirp3_hd" || (voiceName === "gemini_tts" && S.paid)) {
            bumpDeviceUsage("paid", "tts_chars", (text || "").length);
          } else if (voiceName === "gemini_tts") {
            bumpDeviceUsage("free", "tts_requests", 1);
          }
          refreshQuota();
        }
        return r;
      } catch (_) { return "fallback"; }
    }
    function splitSentences(text) {
      const s = String(text || "").trim();
      if (!s) return [];
      const parts = s.split(/(?<=[。．.!?！？])\s*/).map((p) => p.trim()).filter(Boolean);
      return parts.length ? parts : [s];
    }
    async function speakOne(say, displayText, how, audio, onCap, prefetchBlob) {
      if (how === "aida" && audio && S.lang === "ja") {
        let r = await speakAida(audio, () => onCap("aida", displayText), speakingRate());
        if (r === "fallback") r = await speakBrowser(say, () => onCap("device", displayText));
        return r;
      }
      if (how === "gemini_tts" || how === "chirp3_hd") {
        if (prefetchBlob) {
          const url = URL.createObjectURL(prefetchBlob);
          const playRate = (how === "gemini_tts") ? Math.min(1.15, Math.max(1.0, speakingRate() * 0.96)) : 1.0;
          let r = await speakAida(url, () => onCap(how, displayText), playRate);
          URL.revokeObjectURL(url);
          if (r !== "fallback") {
            if (how === "chirp3_hd" || (how === "gemini_tts" && S.paid)) {
              bumpDeviceUsage("paid", "tts_chars", (say || "").length);
            } else if (how === "gemini_tts") {
              bumpDeviceUsage("free", "tts_requests", 1);
            }
            refreshQuota();
            return r;
          }
        }
        let r = await speakServerTts(how, say, () => onCap(how, displayText));
        if (r === "fallback") r = await speakBrowser(say, () => onCap("device", displayText));
        return r;
      }
      return speakBrowser(say, () => onCap("device", displayText));
    }
    async function speak(text, opts) {
      const say = sayText(text); if (!say) return "done";
      const how = provider();
      const audio = opts && opts.audio;
      cancelled = false;
      Mixer.narration("voice", true);
      let firstFired = false;
      // TTS 開始前に認識を止め世代を進める（再生中キャプチャの final を捨てる）
      try { if (Mic.pauseForTts) Mic.pauseForTts("tts_start"); } catch (_) {}
      const onCap = (src, shown) => {
        if (!firstFired) {
          firstFired = true;
          if (opts && opts.onFirstAudio) opts.onFirstAudio(src);
          const rid = S.provisionalUntilPlay || S.activeReplyId;
          if (rid) timeline("played", { utterance_id: rid, voice_src: src, text: String(shown || text).slice(0, 60) });
        }
        const line = shown || text;
        noteAiSpeech(line);
        $("nowText").textContent = line;
        $("now").classList.remove("cut");
        speechLog("line", { voice_src: src, lang: S.lang, chunk: S.chunkIndex, calls: S.calls, topic: S.topicId, text: String(line).slice(0, 40) });
        log("speak", { text: line, voice_src: src, lang: S.lang, chunk_index: S.chunkIndex, calls: S.calls, topic_id: S.topicId });
        if (opts && opts.onLog) opts.onLog(line);
      };
      let r = "done";
      try {
        // 事前レンダ音声がある場合は分割しない。それ以外は文単位で再生し、次文 TTS を先読み。
        const parts = (audio && how === "aida") ? [say] : splitSentences(say);
        if (parts.length <= 1) {
          r = await speakOne(say, text, how, audio, onCap, null);
        } else {
          let nextBlobP = null;
          if (how === "gemini_tts" || how === "chirp3_hd") {
            nextBlobP = fetchServerTtsBlob(how, parts[0]).catch(() => null);
          }
          for (let i = 0; i < parts.length; i++) {
            if (cancelled) { r = "cut"; break; }
            const part = parts[i];
            let blob = null;
            if (nextBlobP) {
              blob = await nextBlobP;
              nextBlobP = null;
            }
            if ((how === "gemini_tts" || how === "chirp3_hd") && i + 1 < parts.length) {
              nextBlobP = fetchServerTtsBlob(how, parts[i + 1]).catch(() => null);
            }
            r = await speakOne(part, part, how, null, onCap, blob);
            if (r === "cut") break;
          }
        }
      } finally {
        Mixer.narration("voice", false);
        markAiSpeakEnd();
        try { if (Mic.resumeAfterTts) Mic.resumeAfterTts("tts_end"); } catch (_) {}
        if (S.provisionalUntilPlay) S.provisionalUntilPlay = null;
      }
      return r;
    }
    function stop(opts) {
      cancelled = true;
      Mixer.narration("voice", false);
      const fadeMs = Math.max(0, Math.min(500, +(opts && opts.fadeMs != null ? opts.fadeMs : BARGE_FADE_MS) || 0));
      let settled = false;
      const cutNow = () => {
        if (settled) return;
        settled = true;
        stopAida();
        if (window.speechSynthesis) try { speechSynthesis.cancel(); } catch (_) {}
        if (resolveCur) { const r = resolveCur; resolveCur = null; r("cut"); }
      };
      // Web Audio 経路: GainNode で即ミュート（iOS は HTMLAudio.volume 無効）
      if (webAudioVoiceOn() && Mixer.stopVoice && (voiceHandle || (Mixer.voicePlaying && Mixer.voicePlaying()))) {
        try { Mixer.stopVoice(fadeMs / 1000); } catch (_) {}
        voiceHandle = null;
        setTimeout(cutNow, fadeMs + 20);
        return;
      }
      if (fadeMs <= 0) { cutNow(); return; }
      const el = aidaEl;
      if (el && !el.paused) {
        // iOS では volume が効かないので早めに cutNow
        if (isIOSLike()) { cutNow(); return; }
        const startVol = Math.max(0.05, el.volume || 1);
        const t0 = performance.now();
        const tick = () => {
          if (settled) return;
          const p = Math.min(1, (performance.now() - t0) / fadeMs);
          try { el.volume = startVol * (1 - p); } catch (_) {}
          if (p < 1) requestAnimationFrame(tick);
          else { try { el.volume = startVol; } catch (_) {} cutNow(); }
        };
        requestAnimationFrame(tick);
        setTimeout(() => { try { el.volume = startVol; } catch (_) {} cutNow(); }, fadeMs + 60);
        return;
      }
      const u = utterKeep.length ? utterKeep[utterKeep.length - 1] : null;
      if (u && window.speechSynthesis) {
        setTimeout(cutNow, Math.min(fadeMs, 80));
        return;
      }
      cutNow();
    }
    async function tryListen() {
      const samples = {
        ja: "こんばんは。ティーテンダーです。少しだけお付き合いください。",
        en: "Hello. This is Tea Tender. Let's talk for a little while.",
        ko: "안녕하세요. 티텐더입니다. 잠깐 이야기해 볼까요.",
      };
      return speak(samples[S.lang] || samples.ja, {});
    }
    return {
      speak, stop, unlock, refreshTtsVoices, tryListen, speechLog, splitSentences,
      speaking: () => !!resolveCur,
      clearSpeechDebug: () => { speechDbg.length = 0; $("speechDebugLog").textContent = ""; },
      getSpeechDebug: () => speechDbg.slice(),
    };
  })();

  // ---- Mic ----
  function contextHintText() {
    const bits = [];
    if (S.curSpeech) bits.push(S.curSpeech);
    for (let i = S.recentSpeech.length - 1; i >= 0 && bits.length < 4; i--) bits.push(S.recentSpeech[i]);
    try {
      const sel = $("setupTopic");
      if (sel && sel.selectedOptions && sel.selectedOptions[0]) bits.push(sel.selectedOptions[0].textContent || "");
    } catch (_) {}
    try {
      if (S.status && S.status.topic && S.status.topic.title) bits.push(S.status.topic.title);
    } catch (_) {}
    return bits.join(" ");
  }
  function tokenizeHint(s) {
    // 「ー」で割らない。カタカナ連続・漢字連続・ラテン・ひらがなを語にする
    const text = String(s || "");
    const re = /[ァ-ヶー]{2,}|[一-龥]{2,}[ぁ-ん]{0,3}|[一-龥][ぁ-ん]{2,3}|[A-Za-z0-9]{2,}|[ぁ-ん]{3,}/g;
    const out = [];
    const seen = Object.create(null);
    let m;
    while ((m = re.exec(text)) !== null) {
      let w = m[0].replace(/(の|は|が|を|に|と|も|で|へ|や|から|まで)$/, "").toLowerCase();
      if (w.length < 2) continue;
      if (!seen[w]) { seen[w] = 1; out.push(w); }
    }
    return out;
  }
  function vocabFromContext() {
    const hints = tokenizeHint(contextHintText());
    const fixed = ["ティーテンダー", "Tea Tender", "티텐더", "teatender"];
    const out = [];
    for (const w of fixed.concat(hints)) {
      if (w && out.indexOf(w) < 0) out.push(w);
      if (out.length >= 48) break;
    }
    return out;
  }
  /** 候補スコア：confidence のみ（ホスト語との重なりで加点も減点もしない）。 */
  function scoreSttAlt(transcript, confidence, hostText) {
    // 二択の本物答えがホスト語を含む場合に不利にならない。
    // TTS 漏れは recog gen / echo / gate 側で落とす。
    void hostText;
    void transcript;
    return (typeof confidence === "number" && !Number.isNaN(confidence)) ? confidence : 0.5;
  }
  function pickBestSttAlt(alts, hostText) {
    const host = hostText != null ? hostText : (S.curSpeech || "");
    const list = (alts || []).filter((a) => a && (a.transcript || "").trim());
    if (!list.length) return "";
    let best = list[0];
    let bestScore = scoreSttAlt(best.transcript, best.confidence, host);
    for (let i = 1; i < list.length; i++) {
      const sc = scoreSttAlt(list[i].transcript, list[i].confidence, host);
      if (sc > bestScore + 0.02) { best = list[i]; bestScore = sc; }
    }
    return String(best.transcript || "").trim();
  }

  const Mic = (() => {
    // 都度参照（テスト差し替え・遅延 polyfill 対応）。初期キャプチャだと start 失敗試験が届かない。
    function speechRecAPI() {
      return window.SpeechRecognition || window.webkitSpeechRecognition || null;
    }
    let rec = null, stream = null, analyser = null, vadTimer = 0, aboveSince = 0, interim = "", wantRec = false, manual = false;
    let restartTimer = 0;
    let ringChunks = [];
    let ringProc = null, ringSilent = null, micSrcNode = null;
    let lastResultAt = 0, highRmsSince = 0, stallBackoffMs = 300, stallTimer = 0;
    let live = null, liveSpeechOpen = false, liveFailed = false, speechOpenAt = 0;
    let recogGen = 0;
    let pausedForTts = false;
    let ttsCaptureGen = 0;
    let segmentMeta = { gen: 0, duringTts: false };
    let warmUpPromise = null;
    function micLog(m, d) { try { Voice.speechLog("mic_" + m, d); } catch (_) {} }
    function bumpRecogGen(reason) {
      recogGen += 1;
      timeline("recog_gen", { gen: recogGen, reason: reason || "" });
      return recogGen;
    }
    function clearSegmentMeta(why) {
      segmentMeta = { gen: 0, duringTts: false };
      timeline("segment_reset", {
        why: why || "",
        pausedForTts: !!pausedForTts,
        tts_gen: ttsCaptureGen,
        recog_gen: recogGen,
      });
    }
    function pauseForTts(reason) {
      pausedForTts = true;
      ttsCaptureGen = bumpRecogGen(reason || "tts_start");
      if (restartTimer) { clearTimeout(restartTimer); restartTimer = 0; }
      try { if (rec) rec.abort ? rec.abort() : rec.stop(); } catch (_) {}
      rec = null;
      return ttsCaptureGen;
    }
    function resumeAfterTts(reason) {
      pausedForTts = false;
      bumpRecogGen(reason || "tts_end");
      markAiSpeakEnd();
      // TTS 終了後も S.state が speaking のままだと、実発話がゲートで落ちることがある
      try {
        if (S.state === "speaking" && S.running && !S.ended) setState("talking");
      } catch (_) {}
      // TTS 中に開いた区間メタを残すと、speechstart が来ない端末で
      // 以降の発話がすべて captured_during_tts になる。再開時に必ずクリアする。
      // 遅延エコーは abort 後の stale myGen / ポストTTSゲート / isEcho で落とす。
      clearSegmentMeta(reason || "tts_end");
      // 一時停止中に作られた／古い世代の認識が残っていたら捨てて作り直す
      if (rec) {
        try { rec.abort ? rec.abort() : rec.stop(); } catch (_) {}
        rec = null;
      }
      ensureAudioSession();
      if (wantRec && S.running && !S.ended && !wantsLiveEngine()) {
        if (restartTimer) { clearTimeout(restartTimer); restartTimer = 0; }
        restartTimer = setTimeout(() => { restartTimer = 0; startRec(); }, 0);
      }
    }
    function noteSegmentOpen(source) {
      // S.state === "speaking" は使わない。TTS 終了後もしばらく state が speaking のままだと
      // 実発話の speechstart が duringTts 扱いになり、区間が毒化されたまま残る。
      const during = !!(pausedForTts || Voice.speaking());
      segmentMeta = {
        gen: recogGen,
        duringTts: during,
        openedAt: Date.now(),
        source: source || "unknown",
      };
      timeline("segment_open", {
        gen: segmentMeta.gen,
        duringTts: during,
        source: segmentMeta.source,
        pausedForTts: !!pausedForTts,
        voice_speaking: !!(Voice.speaking && Voice.speaking()),
        state: S.state,
      });
    }
    /** TTS 後の新しい結果で、古い／空の区間メタを開き直す（speechstart 欠落対策）。 */
    function ensureSegmentForResult(kind) {
      const live = !pausedForTts && !(Voice.speaking && Voice.speaking());
      const stale = !!(
        segmentMeta.duringTts
        || (segmentMeta.gen && segmentMeta.gen <= ttsCaptureGen && ttsCaptureGen > 0)
        || (segmentMeta.gen && segmentMeta.gen < recogGen)
      );
      if (!segmentMeta.gen || !segmentMeta.openedAt) {
        noteSegmentOpen(kind === "final" ? "final_open" : "interim_open");
        return;
      }
      if (live && stale) {
        noteSegmentOpen(kind === "final" ? "final_refresh" : "interim_refresh");
      }
    }
    function freshSpeechAfterTts() {
      const ended = S.aiSpeakEndedAt || 0;
      if (!ended || !segmentMeta || !segmentMeta.openedAt) return false;
      if (segmentMeta.duringTts || pausedForTts) return false;
      return segmentMeta.openedAt >= ended;
    }
    // hooks 経由で呼び、テストから差し替え可能（本番フラグは置かない）
    const hooks = {
      shouldDiscardResult(kind, heard) {
        if (segmentMeta.duringTts || (segmentMeta.gen && segmentMeta.gen <= ttsCaptureGen && ttsCaptureGen > 0)) {
          timeline("discarded", {
            reason: "captured_during_tts", kind, heard: String(heard || "").slice(0, 80),
            gen: segmentMeta.gen, tts_gen: ttsCaptureGen,
            pausedForTts: !!pausedForTts,
            segment_source: segmentMeta.source || null,
          });
          return true;
        }
        if (segmentMeta.gen && segmentMeta.gen !== recogGen && !pausedForTts) {
          if (segmentMeta.gen < recogGen) {
            timeline("discarded", {
              reason: "stale_recog_gen", kind, heard: String(heard || "").slice(0, 80),
              gen: segmentMeta.gen, current: recogGen,
              pausedForTts: !!pausedForTts,
            });
            return true;
          }
        }
        return false;
      },
    };
    function normEcho(s) { return (s || "").replace(/[、。．.!！？?\s　「」『』（）()・…\-ー〜~,:;']+/g, "").toLowerCase(); }
    function echoCompareTargets() {
      const out = [];
      const seen = new Set();
      if (S.curSpeech) { out.push(S.curSpeech); seen.add(S.curSpeech); }
      for (let i = S.recentSpeech.length - 1; i >= 0; i--) {
        const t = S.recentSpeech[i];
        if (!t || seen.has(t)) continue;
        out.push(t);
        seen.add(t);
        if (out.length >= ECHO_COMPARE_LIMIT) break;
      }
      return out;
    }
    function extractChoiceOptions(host) {
      const raw = String(host || "");
      const opts = [];
      const pats = [
        /(.+?)[、,]?\s*それとも\s*(.+?)(?:[？?]|$)/,
        /(.+?)[、,]?\s*か\s*(.+?)(?:[？?]|$)/,
        /(.+?)\s+or\s+(.+?)(?:[?？]|$)/i,
        /(.+?)\s+아니면\s*(.+?)(?:[?？]|$)/,
      ];
      for (const re of pats) {
        const m = raw.match(re);
        if (!m) continue;
        for (let i = 1; i < m.length; i++) {
          let t = String(m[i] || "").replace(/[。．.！!？?\s　]+$/g, "").trim();
          t = t.replace(/^(いま|今|それとも|or|아니면)\s*/i, "");
          if (normEcho(t).length >= 1 && normEcho(t).length <= 24) opts.push(t);
        }
      }
      return opts;
    }
    function isProtectedChoiceAnswer(heard) {
      const G = normEcho(heard);
      if (!G || G.length > 24) return false;
      for (const host of echoCompareTargets()) {
        for (const opt of extractChoiceOptions(host)) {
          const O = normEcho(opt);
          if (!O) continue;
          if (G === O || O.includes(G) || G.includes(O)) return true;
        }
      }
      return false;
    }
    /** C3: ほぼ全文一致のみ（10文字以上・ホストの80%）。短い答えは捨てない。 */
    function isNearFullContainmentEcho(host, guest) {
      const H = normEcho(host), G = normEcho(guest);
      if (!H || !G || G.length < 10) return false;
      if (!H.includes(G)) return false;
      return (G.length / H.length) >= 0.80;
    }
    function isEcho(heard) {
      // ゲート直後3秒以外は文字列エコー判定しない（ハードゲートが主防衛）
      if (Date.now() > (S.echoWindowUntil || 0) && !aiSpeakingGate()) return false;
      const G = normEcho(heard);
      if (!G || G.length < 10) return false;
      if (isProtectedChoiceAnswer(heard)) return false;
      for (const host of echoCompareTargets()) {
        if (isNearFullContainmentEcho(host, heard)) return true;
      }
      return false;
    }
    function sessionSttLang() {
      return STT[S.lang] || "ja-JP";
    }
    function pushRing(float32, sr) {
      if (!float32 || !float32.length) return;
      ringChunks.push({ data: new Float32Array(float32), sr: sr || 48000, t: Date.now() });
      const cutoff = Date.now() - RING_BUFFER_MS;
      while (ringChunks.length && ringChunks[0].t < cutoff) ringChunks.shift();
    }
    function drainRingToLive() {
      if (!live || !live.active) return;
      for (const c of ringChunks) live.sendPcmFloat32(c.data, c.sr);
    }
    function noteSttResult(kind) {
      lastResultAt = Date.now();
      if (speechOpenAt) {
        const lat = lastResultAt - speechOpenAt;
        try {
          S.speechMetrics.stt_latency_ms.push(lat);
          if (S.speechMetrics.stt_latency_ms.length > 40) S.speechMetrics.stt_latency_ms.shift();
        } catch (_) {}
        micLog("stt_latency", { ms: lat, kind, engine: S.sttEngineUsed });
      }
    }
    function wantsLiveEngine() {
      // iPhone もアプリ取得→Live 転写（Web Speech 入り口禁止）
      return listeningUsesAppCapture();
    }
    function useLiveEngine() {
      // Live 失敗後も wantsLive のまま → 端末認識へ黙って切り替えない
      return wantsLiveEngine() && !liveFailed && !!window.TTLiveStt;
    }
    function failLiveListening(reason, detail) {
      liveFailed = true;
      S.sttEngineUsed = "gemini_live";
      const msg = reason || "聞き取り（アプリ取得→Live転写）を開始できませんでした";
      try {
        if ($("micNote")) $("micNote").textContent = msg;
      } catch (_) {}
      const d = String(detail || "").slice(0, 120);
      micLog("live_fail", { reason: msg, detail: d, ios: isIOSLike() });
      log("stt_live_fail", { reason: msg, detail: d.slice(0, 80), ios: isIOSLike() });
      timeline("live_fail", { reason: msg, detail: d.slice(0, 80), ios: isIOSLike() });
      // 端末 Web Speech へはフォールバックしない（失敗を隠さない）
    }
    function liveCaptureReady() {
      return !!(stream && ringProc);
    }
    function beginLiveSpeechSegment() {
      if (!live || !live.active || liveSpeechOpen) return;
      liveSpeechOpen = true;
      speechOpenAt = Date.now();
      live.activityStart();
      drainRingToLive();
      micLog("live_segment_start", {});
    }
    function endLiveSpeechSegment() {
      if (!liveSpeechOpen) return;
      liveSpeechOpen = false;
      if (live && live.active) live.activityEnd();
      micLog("live_segment_end", {});
    }
    function handleLiveHeard(heard, isFinal) {
      const t = (heard || "").trim();
      if (!t) return;
      if (isFinal) timeline("recognized", { heard: t.slice(0, 80), engine: "gemini_live" });
      if (pausedForTts || (Voice.speaking() && !voiceBargeOn() && !manual)) {
        if (isFinal) timeline("discarded", { reason: "captured_during_tts", heard: t.slice(0, 80), engine: "gemini_live" });
        return;
      }
      // 端末パスと同じ: ポストTTSの fresh 発話は S.state===speaking だけでは落とさない
      if (voiceGateBlocksFreshSpeech() && !voiceBargeOn() && !manual) {
        noteGateSttDrop();
        metricBump("echo_drops", { heard: t.slice(0, 80), engine: "gemini_live", why: "gate" });
        micLog("ignored_during_ai", { heard: t.slice(0, 40), engine: "gemini_live" });
        timeline("discarded", { reason: "during_ai", heard: t.slice(0, 80), engine: "gemini_live" });
        return;
      }
      const gate = aiSpeakingGate();
      if (isEcho(t)) {
        metricBump("echo_drops", { heard: t.slice(0, 80), engine: "gemini_live" });
        micLog("ignored_echo", { heard: t.slice(0, 80), engine: "gemini_live" });
        log("echo_ignored", { heard: t, engine: "gemini_live" });
        timeline("discarded", { reason: "echo", heard: t.slice(0, 80), engine: "gemini_live" });
        return;
      }
      if (gate && voiceBargeOn() && !manual) {
        onSpeechStart("stt");
        if (isFinal) onUserText(t, "voice");
        return;
      }
      if (!isFinal && t.length >= 2) onSpeechStart("stt");
      if (isFinal) onUserText(t, "voice");
    }
    async function ensureLive() {
      if (!wantsLiveEngine()) return false;
      if (liveFailed) return false;
      if (!window.TTLiveStt) {
        failLiveListening("Gemini Live認識モジュールが読み込まれていません");
        return false;
      }
      if (live && live.active) return true;
      if (!liveCaptureReady()) {
        failLiveListening("マイク音声を取得できませんでした（getUserMedia）");
        return false;
      }
      live = window.TTLiveStt.LiveStt({
        sessionId: S.sid,
        log: (m, d) => {
          if (m === "live_rotate") {
            try {
              const ms = (d && d.age_ms) || (live && live.ageMs) || 0;
              if (!S.quality) S.quality = { turns: 0, guest_chars: 0, ai_chars: 0, stt_sec: 0 };
              S.quality.stt_sec = (Number(S.quality.stt_sec) || 0) + (Number(ms) || 0) / 1000;
            } catch (_) {}
          }
          micLog(m, d);
        },
        onInterim: (text) => {
          noteSttResult("interim");
          interim = text || "";
          try {
            if (interim.trim() && $("nowText") && (S.state === "listening" || aiSpeakingGate())) {
              $("nowText").textContent = interim.trim();
            }
          } catch (_) {}
          if (interim.trim().length >= 2) handleLiveHeard(interim, false);
        },
        onFinal: (text) => {
          noteSttResult("final");
          interim = "";
          handleLiveHeard(text, true);
        },
        onError: (err) => {
          micLog("live_error", { err: String(err).slice(0, 120) });
          failLiveListening("Gemini Live認識が切断されました", err);
          // 端末認識へは切り替えない（無音の Web Speech で問題を隠さない）
        },
      });
      const ok = await live.start({ lang: S.lang || "ja", vocabulary: vocabFromContext() });
      if (!ok) {
        failLiveListening("Gemini Live認識を開始できませんでした");
        return false;
      }
      S.sttEngineUsed = "gemini_live";
      S.liveStt = live;
      return true;
    }
    function tearDownMicStream(why) {
      cancelAnimationFrame(vadTimer); vadTimer = 0;
      try { if (ringProc) { ringProc.onaudioprocess = null; ringProc.disconnect(); } } catch (_) {}
      try { if (ringSilent) ringSilent.disconnect(); } catch (_) {}
      try { if (micSrcNode) micSrcNode.disconnect(); } catch (_) {}
      ringProc = null; ringSilent = null; micSrcNode = null; ringChunks = [];
      analyser = null;
      if (stream) {
        try { stream.getTracks().forEach((t) => t.stop()); } catch (_) {}
      }
      stream = null;
      if (why) micLog("mic_stream_release", { why });
    }
    /** 端末 Web Speech がマイクを専有できるように、並行 getUserMedia を手放す。 */
    function releaseMicStreamForDeviceStt() {
      if (!deviceSttOwnsMic()) return false;
      if (!stream) return false;
      tearDownMicStream("device_stt_owns_mic");
      try {
        if ($("meterFill")) $("meterFill").style.width = "0%";
      } catch (_) {}
      return true;
    }
    async function startVad() {
      if (stream) return;
      // 端末認識が既定のときはメーター用ストリームを開かない（二重キャプチャで認識が無音になるのを防ぐ）。
      // Live PCM または声割り込み VAD が必要なときだけ getUserMedia する。
      if (deviceSttOwnsMic()) {
        micLog("vad_skip", { why: "device_stt_owns_mic" });
        return;
      }
      try {
        // getUserMedia より先に play-and-record（対応ブラウザ）
        ensureAudioSession();
        const ctx = Mixer.ensure();
        try { if (ctx.state === "suspended") await ctx.resume(); } catch (_) {}
        // Live / barge 用。端末 Web Speech と同時には握らない。
        stream = await navigator.mediaDevices.getUserMedia({
          audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true },
        });
        micSrcNode = ctx.createMediaStreamSource(stream);
        analyser = ctx.createAnalyser(); analyser.fftSize = 512;
        micSrcNode.connect(analyser);
        try {
          ringProc = ctx.createScriptProcessor(4096, 1, 1);
          ringSilent = ctx.createGain(); ringSilent.gain.value = 0;
          micSrcNode.connect(ringProc);
          ringProc.connect(ringSilent);
          ringSilent.connect(ctx.destination);
          ringProc.onaudioprocess = (ev) => {
            const input = ev.inputBuffer.getChannelData(0);
            pushRing(input, ev.inputBuffer.sampleRate);
            if (live && live.active && liveSpeechOpen) {
              live.sendPcmFloat32(input, ev.inputBuffer.sampleRate);
            }
          };
        } catch (e) {
          micLog("ring_unavailable", { e: String(e).slice(0, 80) });
        }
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
            if (!aboveSince) aboveSince = Date.now();
            if (!highRmsSince) highRmsSince = Date.now();
            // 入力ゲート用：発話候補中の RMS 推移（音声本体は保存しない）
            try {
              if (!S.rmsSpeechSamples) S.rmsSpeechSamples = [];
              if (!S.rmsSpeechSince) S.rmsSpeechSince = Date.now();
              if (S.rmsSpeechSamples.length < 240) S.rmsSpeechSamples.push(+rms.toFixed(4));
            } catch (_) {}
            // ゲスト発話区間を Live に送る（VAD・リングプリロール）
            if (useLiveEngine() && Date.now() - aboveSince >= 120) {
              beginLiveSpeechSegment();
            }
            // C3-6: イヤホンON時のみ。TTS開始1.5秒で測った床×2.5かつ400ms継続
            if (voiceBargeOn() && aiSpeakingGate()) {
              if (!S.bargeFloorUntil) {
                S.bargeFloorUntil = Date.now() + 1500;
                S.bargeFloorRms = rms;
              } else if (Date.now() < S.bargeFloorUntil) {
                S.bargeFloorRms = Math.min(S.bargeFloorRms || rms, rms);
              }
              const floor = Math.max(0.01, (S.bargeFloorRms || 0.02) * 2.5);
              const holdMs = 400;
              if (
                rms > floor
                && Date.now() - aboveSince >= holdMs
                && Date.now() > S.bargeCooldownUntil
              ) {
                aboveSince = Date.now();
                onSpeechStart("vad");
              }
            } else if (!aiSpeakingGate()) {
              S.bargeFloorUntil = 0;
              S.bargeFloorRms = 0;
            }
            // 固まり検知: 音量大なのに結果が来ないときだけ再起動（割り込みでは認識を作り直さない）
            if (
              wantRec && !useLiveEngine() && rec
              && Date.now() - highRmsSince >= STALL_HIGH_RMS_MS
              && Date.now() - lastResultAt >= STALL_NO_RESULT_MS
              && !aiSpeakingGate()
              && !stallTimer
            ) {
              const wait = stallBackoffMs;
              stallBackoffMs = Math.min(3500, stallBackoffMs === 300 ? 1000 : (stallBackoffMs < 2000 ? 2000 : 3500));
              metricBump("stalls", { wait_ms: wait, rms: +rms.toFixed(3) });
              micLog("stall_restart", { wait_ms: wait, rms: +rms.toFixed(3) });
              log("stt_stall", { wait_ms: wait });
              stallTimer = setTimeout(() => {
                stallTimer = 0;
                highRmsSince = 0;
                const stuck = rec;
                try { if (rec) rec.abort ? rec.abort() : rec.stop(); } catch (_) {}
                // onend が来ないと rec が残り、以降 startRec が rec_already で永久停止する
                setTimeout(() => {
                  if (stuck && rec === stuck) {
                    timeline("rec_stall_force_clear", { gen: recogGen });
                    micLog("stall_force_clear", { gen: recogGen });
                    rec = null;
                    if (wantRec && S.running && !S.ended && !pausedForTts && !wantsLiveEngine()) {
                      startRec();
                    }
                  }
                }, 500);
              }, wait);
            }
          } else {
            aboveSince = 0;
            highRmsSince = 0;
            // 無音が続きバッファも空なら、次の発話用に RMS 窓をリセット
            try {
              if (!(S.utteranceBuf || "").trim() && S.rmsSpeechSamples && S.rmsSpeechSamples.length) {
                if (!S.rmsSpeechSince || Date.now() - S.rmsSpeechSince > 900) {
                  S.rmsSpeechSamples = [];
                  S.rmsSpeechSince = 0;
                }
              }
            } catch (_) {}
            if (liveSpeechOpen && Date.now() - (speechOpenAt || 0) > LIVE_SEGMENT_SILENCE_MS) {
              endLiveSpeechSegment();
            }
          }
          vadTimer = requestAnimationFrame(tick);
        };
        vadTimer = requestAnimationFrame(tick);
      } catch (e) {
        try { $("micNote").textContent = "マイク不可"; } catch (_) {}
        log("mic_error", { e: String(e) });
        if (wantsLiveEngine()) failLiveListening("マイクを取得できませんでした（getUserMedia）", e);
      }
    }
    /** 開始タップ（ユーザージェスチャ）内で呼ぶ。
     *  iPhone / Live: getUserMedia をジェスチャ内で取得（聞き取りの入り口）。
     *  デスクトップ端末認識: getUserMedia は開かず SpeechRecognition をジェスチャ内で start。
     *  使い捨ての SpeechRecognition warm はしない（PR#34）。 */
    function primeFromGesture() {
      ensureAudioSession();
      if (listeningUsesAppCapture()) {
        // iPhone 入り口: アプリがマイクを取る。Web Speech は起動しない。
        warmUp();
        micLog("prime_gesture", { engine: "gemini_live", gum: true, ios: isIOSLike() });
        timeline("rec_prime_gesture", { engine: "gemini_live", gum: true, ios: isIOSLike() });
        return;
      }
      if (deviceSttOwnsMic()) {
        // 二重キャプチャ禁止。自動聞き取りオン時のみ、ジェスチャ内で本認識を起動。
        releaseMicStreamForDeviceStt();
        let primed = false;
        try {
          if ($("setAutoMic") && $("setAutoMic").checked && !pushToTalkOn()) {
            wantRec = true;
            startRec();
            primed = !!rec;
          }
        } catch (_) {}
        S.micWarmed = true;
        micLog("prime_gesture", { engine: "device", gum: false, rec: primed });
        timeline("rec_prime_gesture", { engine: "device", sr: !!speechRecAPI(), rec: primed });
        return;
      }
      warmUp();
    }
    async function warmUp() {
      if (S.micWarmed) return warmUpPromise || Promise.resolve();
      if (warmUpPromise) return warmUpPromise;
      warmUpPromise = (async () => {
        try {
          ensureAudioSession();
          if (deviceSttOwnsMic()) {
            micLog("warm", { vad: false, why: "device_stt_owns_mic" });
            timeline("rec_warmup_done", {
              vad: false, device_owns_mic: true, pausedForTts: !!pausedForTts, sr: !!speechRecAPI(),
            });
          } else {
            await startVad();
            micLog("warm", { vad: !!stream });
            timeline("rec_warmup_done", {
              vad: !!stream, pausedForTts: !!pausedForTts, sr: !!speechRecAPI(),
            });
          }
        } catch (e) {
          timeline("rec_warmup_fail", { error: String(e && e.message || e).slice(0, 120) });
        } finally {
          S.micWarmed = true;
        }
      })();
      try {
        await warmUpPromise;
      } finally {
        warmUpPromise = null;
      }
    }
    function collectAlts(result) {
      const alts = [];
      const n = Math.min(result.length || 0, STT_MAX_ALTS);
      for (let i = 0; i < n; i++) {
        const alt = result[i];
        if (!alt) continue;
        alts.push({
          transcript: alt.transcript || "",
          confidence: (typeof alt.confidence === "number") ? alt.confidence : null,
        });
      }
      return alts;
    }
    function startRec() {
      // アプリ取得経路（iPhone 含む）では端末 Web Speech を起動しない。無音フォールバック禁止。
      if (wantsLiveEngine() || listeningUsesAppCapture()) return;
      const SR = speechRecAPI();
      if (!SR) {
        if (wantRec) {
          try { $("micNote").textContent = "このブラウザは音声認識に対応していません"; } catch (_) {}
          timeline("rec_unavailable", {});
          micLog("rec_unavailable", {});
        }
        return;
      }
      if (!wantRec) return;
      // TTS 停止中に起動すると世代がずれ、resume 後も stale のまま聞き取れなくなる
      if (pausedForTts) {
        timeline("rec_start_skip", { why: "pausedForTts", gen: recogGen, tts_gen: ttsCaptureGen });
        return;
      }
      if (rec) {
        timeline("rec_start_skip", { why: "rec_already", gen: recogGen });
        return;
      }
      // 端末認識中は並行 getUserMedia を手放す（メーターは止まるが認識を優先）
      releaseMicStreamForDeviceStt();
      ensureAudioSession();
      const gen = S.recGen || 0;
      rec = new SR();
      const thisRec = rec;
      rec.lang = sessionSttLang();
      rec.continuous = true;
      rec.interimResults = true;
      try { rec.maxAlternatives = STT_MAX_ALTS; } catch (_) {}
      const myGen = recogGen;
      let gotStart = false;
      try {
        rec.onstart = () => {
          if (myGen !== recogGen) return;
          gotStart = true;
          timeline("rec_onstart", { gen: myGen });
          try {
            if ($("micNote") && /音声認識|マイク/.test($("micNote").textContent || "")) {
              $("micNote").textContent = "";
            }
          } catch (_) {}
        };
      } catch (_) {}
      try {
        rec.onspeechstart = () => {
          if (myGen !== recogGen) return;
          speechOpenAt = Date.now();
          noteSegmentOpen("speechstart");
          noteSttResult("speechstart");
          timeline("speechstart", {
            gen: myGen,
            pausedForTts: !!pausedForTts,
            duringTts: !!segmentMeta.duringTts,
            state: S.state,
          });
        };
      } catch (_) {}
      rec.onresult = (ev) => {
        if (myGen !== recogGen) {
          timeline("discarded", {
            reason: "stale_recog_gen", kind: "result", gen: myGen, current: recogGen,
            pausedForTts: !!pausedForTts,
          });
          return;
        }
        noteSttResult("result");
        stallBackoffMs = 300;
        let fin = ""; interim = "";
        const hostHint = S.curSpeech || "";
        for (let i = ev.resultIndex; i < ev.results.length; i++) {
          const result = ev.results[i];
          if (result.isFinal) {
            const alts = collectAlts(result);
            // confidence-only scoring（PR#26）。hostHint は API 互換のため渡すだけ。
            const picked = pickBestSttAlt(alts, hostHint) || (result[0] && result[0].transcript) || "";
            const altView = alts.map((a) => ({
              t: (a.transcript || "").slice(0, 60),
              c: a.confidence,
              sc: +scoreSttAlt(a.transcript, a.confidence, hostHint).toFixed(3),
            }));
            micLog("alts", {
              lang: (thisRec && thisRec.lang) || "",
              engine: "device",
              picked: picked.slice(0, 80),
              alts: altView,
            });
            // ゲート用：選んだ候補の確度を保持
            try {
              const bestAlt = alts.find((a) => (a.transcript || "").trim() === picked.trim()) || alts[0];
              S.lastSttConfidence = (bestAlt && typeof bestAlt.confidence === "number")
                ? bestAlt.confidence : null;
              S.lastSttAlts = altView;
            } catch (_) {}
            fin += picked;
          } else {
            interim += (result[0] && result[0].transcript) || "";
          }
        }
        const heard = (fin || interim).trim();
        const kind = fin.trim() ? "final" : "interim";
        // 結果がアプリに届いていることを画面でも分かるようにする（破棄前）
        try {
          if (heard && $("nowText") && (S.state === "listening" || S.state === "talking" || !S.running)) {
            $("nowText").textContent = heard;
          }
        } catch (_) {}
        // speechstart が来ない端末でも、生きている認識世代の結果で区間を開く
        ensureSegmentForResult(kind);
        if (fin.trim()) {
          timeline("recognized", {
            heard: fin.trim().slice(0, 80), gen: myGen, engine: "device",
            pausedForTts: !!pausedForTts,
            segment_gen: segmentMeta.gen,
            speechstart_seen: segmentMeta.source === "speechstart",
          });
        }
        if (hooks.shouldDiscardResult(kind, heard)) {
          interim = "";
          return;
        }
        if (voiceGateBlocksFreshSpeech() && !voiceBargeOn() && !manual) {
          noteGateSttDrop();
          metricBump("echo_drops", { heard: (heard || "").slice(0, 80), engine: "device", why: "gate" });
          micLog("ignored_during_ai", { heard: (heard || "").slice(0, 40) });
          timeline("discarded", { reason: "during_ai", heard: String(heard || "").slice(0, 80) });
          return;
        }
        const gate = aiSpeakingGate();
        if (heard && isEcho(heard)) {
          metricBump("echo_drops", { heard: heard.slice(0, 80), engine: "device" });
          micLog("ignored_echo", { heard: heard.slice(0, 80), engine: "device", full: heard });
          log("echo_ignored", { heard, engine: "device" });
          timeline("discarded", { reason: "echo", heard: heard.slice(0, 80) });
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
        if (myGen !== recogGen) return;
        const err = (e && e.error) || "unknown";
        micLog("error", { error: err });
        timeline("rec_error", { error: err, gen: myGen, got_start: gotStart });
        if (err === "not-allowed") {
          wantRec = false;
          try { $("micNote").textContent = "マイクが許可されていません"; } catch (_) {}
          return;
        }
        if (err === "audio-capture" || err === "service-not-allowed") {
          // 並行 getUserMedia や権限でキャプチャできないとき。握りつぶさず表示し、ストリームを手放して再試行。
          try {
            $("micNote").textContent = "音声認識がマイクを取得できません（" + err + "）";
          } catch (_) {}
          releaseMicStreamForDeviceStt();
          return;
        }
        if (err === "network") {
          try { $("micNote").textContent = "音声認識の通信エラー"; } catch (_) {}
          return;
        }
        // no-speech / aborted は onend で即再起動
      };
      rec.onend = () => {
        const endedGen = myGen;
        // 古い世代・TTS 停止中・すでに別インスタンスへ交代済みなら共有状態を触らない
        if (endedGen !== recogGen || pausedForTts) return;
        if (rec !== thisRec) return;
        rec = null;
        if (restartTimer) { clearTimeout(restartTimer); restartTimer = 0; }
        if (wantRec && S.running && !S.ended && !useLiveEngine()) {
          restartTimer = setTimeout(() => {
            restartTimer = 0;
            if (endedGen !== recogGen || pausedForTts) return;
            startRec();
          }, 0);
        }
      };
      try {
        rec.start();
        S.sttEngineUsed = "device";
        micLog("rec_start", { lang: rec.lang, maxAlternatives: STT_MAX_ALTS, engine: "device" });
        timeline("rec_start", {
          lang: rec.lang, gen: myGen, engine: "device",
          pausedForTts: !!pausedForTts, tts_gen: ttsCaptureGen,
        });
      } catch (e) {
        // start 失敗なのに rec が残ると以降 startRec が早期 return し、永久に聞こえない
        const err = String(e && e.message || e).slice(0, 160);
        timeline("rec_start_fail", {
          error: err, gen: myGen, pausedForTts: !!pausedForTts, tts_gen: ttsCaptureGen,
        });
        micLog("rec_start_fail", { error: err });
        try { if (rec === thisRec) rec = null; } catch (_) { rec = null; }
        // warmUp 使い捨て認識との競合など、短い再試行で回復できる場合がある
        if (wantRec && S.running && !S.ended && !pausedForTts && !useLiveEngine()) {
          if (restartTimer) { clearTimeout(restartTimer); restartTimer = 0; }
          restartTimer = setTimeout(() => {
            restartTimer = 0;
            if (myGen !== recogGen || pausedForTts) return;
            startRec();
          }, 80);
        }
      }
    }
    async function startListeningEngine() {
      if (wantsLiveEngine()) {
        if (!stream) {
          failLiveListening("マイクを取得できませんでした");
          return false;
        }
        if (!ringProc) {
          failLiveListening("音声キャプチャ（PCM）を開始できませんでした");
          return false;
        }
        return await ensureLive();
      }
      releaseMicStreamForDeviceStt();
      startRec();
      return true;
    }
    async function start() {
      liveFailed = false;
      S.sttEngine = sttEngineChoice();
      S.sttEngineUsed = listeningUsesAppCapture() ? "gemini_live" : "device";
      ensureAudioSession();
      if (listeningUsesAppCapture()) {
        // iPhone / Live: getUserMedia → PCM → Gemini Live。Web Speech は使わない。
        await warmUp();
        await startVad();
        if ($("setAutoMic").checked && !pushToTalkOn()) {
          wantRec = true;
          await startListeningEngine();
        }
      } else if (deviceSttOwnsMic()) {
        // デスクトップ端末認識: getUserMedia は開かない。ジェスチャで既に startRec 済みなら維持。
        if ($("setAutoMic").checked && !pushToTalkOn()) {
          wantRec = true;
          if (!rec && !pausedForTts) startRec();
        }
      } else {
        await warmUp();
        await startVad();
        if ($("setAutoMic").checked && !pushToTalkOn()) {
          wantRec = true;
          await startListeningEngine();
        }
      }
      try {
        const devices = await navigator.mediaDevices.enumerateDevices();
        const labels = devices.filter((d) => d.kind === "audioinput" || d.kind === "audiooutput").map((d) => (d.label || d.kind).slice(0, 40));
        micLog("devices", {
          ua: (navigator.userAgent || "").slice(0, 120),
          labels,
          stt: S.sttEngine,
          app_capture: listeningUsesAppCapture(),
          device_owns_mic: deviceSttOwnsMic(),
          gum: !!stream,
          rec: !!rec,
        });
      } catch (_) {}
    }
    function setLang(lang) {
      const code = STT[lang] || "ja-JP";
      if (rec) {
        try { rec.lang = code; } catch (_) {}
      }
    }
    /** C3: ゲート中に捨てたら世代を上げて認識を作り直す（遅延確定の漏れ防止）。 */
    function rebuildRecAfterGate() {
      if (useLiveEngine() || !wantRec || !S.running || S.ended) return;
      S.recGen = (S.recGen || 0) + 1;
      interim = "";
      metricBump("stalls", { why: "gate_rebuild", gen: S.recGen });
      micLog("rec_rebuild_after_gate", { gen: S.recGen });
      log("stt_rebuild", { gen: S.recGen });
      try { if (rec) rec.abort ? rec.abort() : rec.stop(); } catch (_) {}
      rec = null;
      // 作り直し直後〜300ms は聞こえない前提（ゲート終了=600ms後に呼ぶ）
      setTimeout(() => { if (wantRec && !useLiveEngine() && !rec) startRec(); }, 0);
    }
    function shutdown() {
      wantRec = false; manual = false;
      endLiveSpeechSegment();
      if (live) { try { live.stop(); } catch (_) {} live = null; }
      liveFailed = false;
      if (restartTimer) { clearTimeout(restartTimer); restartTimer = 0; }
      if (stallTimer) { clearTimeout(stallTimer); stallTimer = 0; }
      if (S.recRebuildTimer) { clearTimeout(S.recRebuildTimer); S.recRebuildTimer = 0; }
      S.needRecRebuild = false;
      try { if (rec) rec.stop(); } catch (_) {}
      rec = null;
      tearDownMicStream("shutdown");
      S.micWarmed = false;
    }
    function pushStart() {
      manual = true;
      setState("listening"); userTurnBgm(true);
      wantRec = true;
      ensureAudioSession();
      if (listeningUsesAppCapture()) {
        warmUp().then(() => startVad()).then(async () => {
          const ok = await startListeningEngine();
          if (ok && useLiveEngine()) beginLiveSpeechSegment();
        });
      } else if (deviceSttOwnsMic()) {
        releaseMicStreamForDeviceStt();
        startRec();
      } else {
        warmUp().then(() => startVad()).then(async () => {
          const ok = await startListeningEngine();
          if (ok && useLiveEngine()) beginLiveSpeechSegment();
        });
      }
      onSpeechStart("button");
    }
    function pushEnd() {
      manual = false;
      endLiveSpeechSegment();
      if (interim.trim()) { const t = interim.trim(); interim = ""; onUserText(t, "voice"); }
      if (S.utteranceTimer) { clearTimeout(S.utteranceTimer); flushVoiceUtterance(); }
      else if (!interim.trim() && !S.utteranceBuf) setState("talking");
      if (!$("setAutoMic").checked || pushToTalkOn()) wantRec = false;
    }
    return {
      start, shutdown, pushStart, pushEnd, setLang, isEcho, warmUp,
      pickBestSttAlt, scoreSttAlt, contextHintText, tokenizeHint, echoCompareTargets,
      beginLiveSpeechSegment, ensureLive, startListeningEngine, rebuildRecAfterGate, pauseForTts, resumeAfterTts, bumpRecogGen,
      freshSpeechAfterTts, noteSegmentOpen, ensureSegmentForResult, clearSegmentMeta,
      failLiveListening, wantsLiveEngine, useLiveEngine, liveCaptureReady,
      primeFromGesture, releaseMicStreamForDeviceStt,
      get shouldDiscardResult() { return hooks.shouldDiscardResult; },
      set shouldDiscardResult(fn) {
        if (typeof fn === "function") hooks.shouldDiscardResult = fn;
      },
      get interim() { return interim; },
      get ringLen() { return ringChunks.length; },
      get recogGen() { return recogGen; },
      get pausedForTts() { return pausedForTts; },
      get ttsCaptureGen() { return ttsCaptureGen; },
      get segmentMeta() { return segmentMeta; },
      get liveFailed() { return liveFailed; },
      get hasMicStream() { return !!stream; },
      get hasPcmTap() { return !!ringProc; },
    };
  })();
  function pushToTalkOn() {
    try { return !!( $("setPushToTalk") && $("setPushToTalk").checked ); } catch (_) { return false; }
  }

  function onSpeechStart(how) {
    stopHum("guest_speech");
    try { if (Mixer.stopSfx) Mixer.stopSfx(); } catch (_) {}
    if (!S.running || S.ended || S.paused) return;
    if (!voiceBargeOn() && how === "vad") return;
    if (how !== "button" && how !== "caption" && how !== "typing" && how !== "stt" && !voiceBargeOn()) return;
    if (how === "stt" && !voiceBargeOn() && !(S.state === "talking" || S.state === "listening")) return;
    if (aiSpeakingGate() || S.state === "speaking") {
      S.cutPending = true;
      // 切られたホスト行はフル再生しない。~80ms で止める（認識は作り直さない）
      Voice.stop({ fadeMs: BARGE_FADE_MS });
      metricBump("barge_ins", { how });
      log("barge_in", { how, chunk: S.chunkIndex, fade_ms: BARGE_FADE_MS, vad_ms: BARGE_VAD_MS });
      try { Mic.beginLiveSpeechSegment && Mic.beginLiveSpeechSegment(); } catch (_) {}
      showListeningCue();
      userTurnBgm(true);
      S.bargeCooldownUntil = Date.now() + 1200;
    }
  }
  function updateLastGuestBubble(fullText) {
    try {
      const nodes = $("log").querySelectorAll(".msg.me:not(.discarded)");
      const last = nodes.length ? nodes[nodes.length - 1] : null;
      const body = last && last.querySelector(".msg-body");
      if (body && !body.dataset.redone) {
        body.textContent = fullText;
        if (last) last.setAttribute("data-utter", fullText);
        return true;
      }
    } catch (_) {}
    return false;
  }
  function enqueueUtterance(text, how) {
    const t = (text || "").trim();
    if (!t) return;
    if (how === "voice" && isTooShortUtterance(t)) {
      log("user_text_too_short", { text: t, how });
      speechLog("too_short", { text: t.slice(0, 40) });
      timeline("discarded", { reason: "too_short", heard: t.slice(0, 40), how });
      setState("listening");
      return;
    }
    const voiceOpts = (how === "voice") ? { voice: true } : null;
    // 生成中／キュー待ちのホスト返答は仮扱い → 追加発話で無効化し、元発話+追加を結合して再送
    if (S.pending.length || S.inFlightUtterance || S.state === "thinking" || S.provisionalUntilPlay) {
      const superseded = S.activeReplyId || S.provisionalUntilPlay || null;
      replyHooks.invalidateInFlightReply("guest_spoke_during_generation");
      let merged = t;
      let mergeId = nextUtteranceId();
      if (S.pending.length) {
        const lastItem = S.pending[S.pending.length - 1];
        const last = pendingText(lastItem);
        mergeId = pendingId(lastItem) || mergeId;
        if (t !== last && !last.endsWith(t)) {
          merged = (last + " " + t).trim();
        } else {
          merged = last || t;
        }
        S.pending[S.pending.length - 1] = {
          text: merged, id: mergeId, supersedes: superseded || lastItem.supersedes || null,
        };
      } else {
        // 既に送信済みの元発話があっても、元+追加を結合して再送する
        const orig = String(S.inFlightGuestText || "").trim();
        if (orig && t !== orig && !orig.endsWith(t)) {
          merged = (orig + " " + t).trim();
        } else if (orig) {
          merged = orig;
        }
        S.pending.push({ text: merged, id: mergeId, supersedes: superseded || null });
      }
      if (!updateLastGuestBubble(merged)) add("user", merged, voiceOpts);
      log("user_text_coalesced", {
        text: t, merged, how, utterance_id: mergeId, supersedes: superseded || null,
      });
      timeline("recognized", {
        heard: t.slice(0, 80), coalesced: merged.slice(0, 80), how, supersedes: superseded || null,
      });
      setState("thinking");
      wake();
      return;
    }
    const key = t.replace(/\s+/g, " ");
    if (key === S.lastSentUtterance && (Date.now() - S.lastSentAt) < 2500) {
      log("user_text_deduped", { text: t, how });
      timeline("discarded", { reason: "deduped", heard: t.slice(0, 80), how });
      return;
    }
    S.lastSentUtterance = key;
    S.lastSentAt = Date.now();
    markGuestSpeechFinal();
    const uid = nextUtteranceId();
    add("user", t, voiceOpts);
    S.pending.push({ text: t, id: uid });
    S.cutPending = false;
    log("user_text", { text: t, how, engine: how === "voice" ? (S.sttEngineUsed || "device") : "text", utterance_id: uid });
    timeline("recognized", { heard: t.slice(0, 80), utterance_id: uid, how });
    setState("thinking");
    wake();
  }
  function flushVoiceUtterance() {
    S.utteranceTimer = 0;
    const t = (S.utteranceBuf || "").trim();
    if (!t) { S.utteranceBuf = ""; return; }
    const rms = summarizeRmsSamples(S.rmsSpeechSamples);
    const conf = S.lastSttConfidence;
    const gate = evaluateInputGate(t, {
      confidence: conf,
      rms,
      clarifyCount: S.clarifyCount || 0,
      isFinal: true,
    });
    // まだ短すぎる断片なら聞き続ける（名前の "D" / 「か」対策）— 既存 hold
    if (gate.decision === "hold" && (gate.reason === "too_short" || isTooShortUtterance(t))) {
      S.shortHoldCount = (S.shortHoldCount || 0) + 1;
      log("utterance_hold_short", { text: t, hold: S.shortHoldCount, gate });
      if (S.shortHoldCount >= 3) {
        S.turnId = (S.turnId || 0) + 1;
        pushGateLog({
          turn_id: S.turnId,
          ts: new Date().toISOString(),
          stt_engine: S.sttEngineUsed || "device",
          transcript: t,
          confidence: conf,
          rms,
          rms_class: gate.rms_class,
          decision: "reject",
          reason: "drop_short",
          llm_called: false,
          clarify: false,
          alternatives: S.lastSttAlts || null,
        });
        log("utterance_drop_short", { text: t });
        speechLog("drop_short", { text: t.slice(0, 40) });
        S.utteranceBuf = "";
        S.shortHoldCount = 0;
        S.rmsSpeechSamples = [];
        S.rmsSpeechSince = 0;
        setState("talking");
        return;
      }
      S.utteranceTimer = setTimeout(flushVoiceUtterance, UTTERANCE_DEBOUNCE_SHORT_MS);
      setState("listening");
      return;
    }
    if (gate.decision === "hold") {
      S.shortHoldCount = (S.shortHoldCount || 0) + 1;
      log("utterance_hold_gate", { text: t, hold: S.shortHoldCount, gate });
      if (S.shortHoldCount >= 2) {
        // 保留のまま続かない → 破棄（黙って聞き続ける）
        S.turnId = (S.turnId || 0) + 1;
        pushGateLog({
          turn_id: S.turnId,
          ts: new Date().toISOString(),
          stt_engine: S.sttEngineUsed || "device",
          transcript: t,
          confidence: conf,
          rms,
          rms_class: gate.rms_class,
          decision: "reject",
          reason: gate.reason + "_timeout",
          llm_called: false,
          clarify: false,
          alternatives: S.lastSttAlts || null,
        });
        S.utteranceBuf = "";
        S.shortHoldCount = 0;
        S.rmsSpeechSamples = [];
        S.rmsSpeechSince = 0;
        setState("listening");
        return;
      }
      S.utteranceTimer = setTimeout(flushVoiceUtterance, UTTERANCE_DEBOUNCE_SHORT_MS);
      setState("listening");
      return;
    }
    S.shortHoldCount = 0;
    S.utteranceBuf = "";
    if (Mic.isEcho(t)) {
      metricBump("echo_drops", { heard: t.slice(0, 80), engine: "flush" });
      log("echo_ignored", { heard: t, how: "voice", where: "flush" });
      S.rmsSpeechSamples = [];
      S.rmsSpeechSince = 0;
      setState("talking");
      return;
    }
    if (voiceGateBlocksFreshSpeech() && !voiceBargeOn()) {
      log("ignored_during_ai", { heard: t.slice(0, 40), how: "voice", where: "flush" });
      setState("talking");
      return;
    }
    if (gate.decision === "reject") {
      S.turnId = (S.turnId || 0) + 1;
      const doClarify = !!gate.clarify && (S.clarifyCount || 0) < 1;
      pushGateLog({
        turn_id: S.turnId,
        ts: new Date().toISOString(),
        stt_engine: S.sttEngineUsed || "device",
        transcript: t,
        confidence: conf,
        rms,
        rms_class: gate.rms_class,
        decision: "reject",
        reason: gate.reason,
        llm_called: false,
        clarify: doClarify,
        alternatives: S.lastSttAlts || null,
      });
      log("input_gate_reject", { text: t, gate, clarify: doClarify });
      speechLog("gate_reject", { text: t.slice(0, 40), reason: gate.reason });
      S.rmsSpeechSamples = [];
      S.rmsSpeechSince = 0;
      S.lastSttConfidence = null;
      S.lastSttAlts = null;
      if (doClarify) {
        playGateClarifyOnce();
      } else {
        setState("listening");
      }
      return;
    }
    // accept
    S.turnId = (S.turnId || 0) + 1;
    pushGateLog({
      turn_id: S.turnId,
      ts: new Date().toISOString(),
      stt_engine: S.sttEngineUsed || "device",
      transcript: t,
      confidence: conf,
      rms,
      rms_class: gate.rms_class,
      decision: "accept",
      reason: gate.reason,
      llm_called: true,
      clarify: false,
      alternatives: S.lastSttAlts || null,
    });
    S.rmsSpeechSamples = [];
    S.rmsSpeechSince = 0;
    S.lastSttConfidence = null;
    S.lastSttAlts = null;
    enqueueUtterance(t, "voice");
  }
  function onUserText(text, how) {
    if (!text || !S.running) return;
    if (how === "voice" && Mic.isEcho(text)) {
      metricBump("echo_drops", { heard: String(text).slice(0, 80), engine: "onUserText" });
      log("echo_ignored", { heard: text, how });
      return;
    }
    if (how === "voice" && voiceGateBlocksFreshSpeech() && !voiceBargeOn()) {
      log("ignored_during_ai", { heard: String(text).slice(0, 40), how });
      return;
    }
    // 音声の最終結果はデバウンスして1発話にまとめる（断片の最後だけ送らない）
    if (how === "voice") {
      const next = String(text || "").trim();
      if (!next) return;
      // 直前断片の続きなら空白なしでつなぐ（日本語）
      if (S.utteranceBuf) {
        const prev = S.utteranceBuf;
        if (next.startsWith(prev) || prev.endsWith(next)) {
          S.utteranceBuf = next.length >= prev.length ? next : prev;
        } else if (prev.includes(next)) {
          // すでに含む
        } else {
          S.utteranceBuf = (prev + ( /[A-Za-z0-9]$/.test(prev) && /^[A-Za-z0-9]/.test(next) ? " " : "") + next).trim();
        }
      } else {
        S.utteranceBuf = next;
      }
      if (S.utteranceTimer) clearTimeout(S.utteranceTimer);
      S.utteranceTimer = setTimeout(flushVoiceUtterance, utteranceDebounceMs(S.utteranceBuf));
      setState("listening");
      return;
    }
    if (S.utteranceTimer) { clearTimeout(S.utteranceTimer); flushVoiceUtterance(); }
    enqueueUtterance(text, how || "text");
  }

  let wakeFn = null;
  function wake() { if (wakeFn) wakeFn(); }
  function waitFor(ms) {
    return new Promise((r) => {
      const t = setTimeout(() => { wakeFn = null; r("timeout"); }, ms);
      wakeFn = () => { clearTimeout(t); r("wake"); };
    });
  }

  async function api(path, body, opts) {
    const res = await fetch(path, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body || {}),
      signal: opts && opts.signal,
    });
    const j = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(j.error || res.status);
    return j;
  }

  function guestMicBusy() {
    return S.state === "listening" || !!Mic.interim || !!S.utteranceBuf;
  }
  /** 質問後の意見待ち。発話中・途中認識でタイマーをリセット。 */
  async function waitInviteWindow(sec) {
    const base = Math.max(6, Math.min(30, +sec || 10)) * 1000;
    let deadline = Date.now() + base;
    while (Date.now() < deadline && !S.pending.length && S.running && !S.ended) {
      await waitFor(Math.max(50, Math.min(250, deadline - Date.now())));
      if (guestMicBusy() || S.state === "listening") {
        deadline = Date.now() + base;
        stopHum("guest_speech");
      }
      await maybeFlushHumQueue();
    }
  }
  async function awaitListenerAfterInvite(r) {
    if (!r || !(r.awaiting_guest || r.awaiting_listener)) return { done: !!r && r.done };
    setState("talking");
    userTurnBgm(true);
    add("sys", "（あなたの意見を待っています）");
    // 既定 6 秒（⚙ 6–30）。barge-in 利用時も同じ短め既定でデッドタイムを抑える。
    const win = Math.max(6, Math.min(30, +$("setWindow").value || 6));
    let silenceRounds = 0;
    // ゲストの可視バブルが来るまで待つ。沈黙では促し最大1＋待ち継続のみ。
    // ホスト単独の続き（prefetch / develop）へは絶対に落ちない。
    while (S.running && !S.ended) {
      await waitInviteWindow(win);
      if (S.pending.length || !S.running) return { done: false };
      stopHum("guest_or_timeout");
      S.cutPending = false;
      userTurnBgm(false);
      if (silenceRounds >= 3) {
        add("sys", "（話しかけるか『締める』を押してください）");
        // C1/T5: 目標超過や wrap 予定なら wrap_up 付きで呼ぶ
        try {
          const wrapBody = { session_id: S.sid, silence: true, lang: S.lang };
          if (S.wrapPending) wrapBody.wrap_up = true;
          const cont = await api("/api/freetalk/chunk", wrapBody);
          silenceRounds += 1;
          await performChunk(cont);
          if (cont.done) {
            S.ended = true; setState("ended"); add("sys", "きょうはここまで。"); Mixer.stopBgm(2);
            return { done: true };
          }
        } catch (_) {}
        setState("talking");
        userTurnBgm(true);
        continue;
      }
      try {
        const cont = await api("/api/freetalk/chunk", { session_id: S.sid, silence: true, lang: S.lang });
        silenceRounds += 1;
        log("chunk", {
          chunk_index: cont.chunk_index, phase: cont.phase, silence: true,
          calls: cont.calls, nudge: !!cont.invite_nudge, hum: !!(cont.hum && cont.hum.played),
          keep_waiting: !!cont.keep_waiting,
        });
        await performChunk(cont);
        if (cont.done) {
          S.ended = true; setState("ended"); add("sys", "きょうはここまで。"); Mixer.stopBgm(2);
          stopUsageMidFlush(); snapshotSpeechDebugForPhone(); flushUsageLog("番組終了", "done");
          refreshMonthNotion().then(() => refreshQuota());
          return { done: true };
        }
        setState("talking");
        userTurnBgm(true);
      } catch (e) {
        add("sys", "エラー：" + (e && e.message ? e.message : e));
        setState("talking");
        userTurnBgm(true);
      }
    }
    return { done: !!S.ended };
  }
  function noteHum(decision, clientCause) {
    const row = Object.assign({}, decision || {}, { client_skip: clientCause || null, at: Date.now() });
    S.humLog.push(row);
    if (S.humLog.length > 100) S.humLog.shift();
    S.measureLog.push({
      total_ms: null, llm_ms: null, tts_ms: null,
      llm_model: "hum", tts: "hum",
      hum: row,
      at: Date.now(),
    });
    if (S.measureLog.length > 200) S.measureLog.shift();
    renderMeasure();
    log("hum", row);
  }
  function stopHum(reason) {
    if (S.humStop) {
      try { S.humStop(); } catch (_) {}
      S.humStop = null;
      log("hum_stop", { reason: reason || "stop" });
    }
    try { if (Mixer.stopSfx) Mixer.stopSfx("hum"); } catch (_) {}
  }
  function resolveHumClip() {
    // 番組中は開始時に決めた1本。設定の固定番号があればそれを優先（番組外／手動）。
    let id = S.humClipId;
    const pick = ($("setHumPick") && $("setHumPick").value) || cfg("hum_pick") || "random";
    if (!S.running || !id) {
      if (pick !== "random" && +pick >= 1 && +pick <= 6) id = +pick;
      else id = 1 + Math.floor(Math.random() * 6);
    }
    id = Math.max(1, Math.min(6, +id || 1));
    return { id, url: "/static/hum/hum" + id + ".mp3" };
  }
  function syncHumButtons() {
    if ($("humBtn")) {
      $("humBtn").textContent = (S.humManualPlaying || S.humStop) ? "■ 鼻歌止" : "♪ 鼻歌";
      $("humBtn").classList.toggle("active", !!(S.humManualPlaying || S.humStop));
    }
    if ($("humPlayAllBtn")) {
      $("humPlayAllBtn").textContent = S.humPlaylistRunning ? "■ 再生を止める" : "全部続けて聞く";
    }
  }
  async function playHum(ev, decision) {
    const manual = !!(decision && (decision.manual || decision.source === "manual" || decision.source === "playlist" || decision.source === "preview"));
    if (aiSpeakingGate() || Voice.speaking() || guestMicBusy()) {
      noteHum(Object.assign({}, decision || {}, { played: false, clip_id: ev && ev.clip_id, manual }), "busy");
      return false;
    }
    if (Mixer.sfxBusy && Mixer.sfxBusy()) {
      noteHum(Object.assign({}, decision || {}, { played: false, clip_id: ev && ev.clip_id, manual }), "sfx_busy");
      return false;
    }
    // BGMは声の下で小さく
    if (S.running) userTurnBgm(true);
    let handle;
    try {
      handle = await Mixer.playSfx(ev.url || "/static/hum/hum1.mp3", 0.55, "hum");
    } catch (_) {
      noteHum(Object.assign({}, decision || {}, { played: false, manual }), "play_failed");
      return false;
    }
    if (!handle || !handle.ok) {
      noteHum(Object.assign({}, decision || {}, { played: false, manual }), "play_failed");
      return false;
    }
    S.humStop = handle.stop;
    if (manual) S.humManualPlaying = true;
    syncHumButtons();
    const durMs = Math.max(400, Math.round((handle.duration || 2) * 1000));
    const until = Date.now() + durMs;
    let cancelled = false;
    while (Date.now() < until) {
      if (!S.running && !manual && !S.humPlaylistRunning) break;
      if (guestMicBusy() || S.pending.length || S.cutPending) {
        stopHum("guest_speech");
        cancelled = true;
        break;
      }
      if (S.humPlaylistStop && decision && decision.source === "playlist") {
        stopHum("playlist_stop");
        cancelled = true;
        break;
      }
      await sleep(80);
    }
    S.humStop = null;
    S.humManualPlaying = false;
    syncHumButtons();
    noteHum(Object.assign({}, decision || {
      clip_id: ev.clip_id, url: ev.url, played: !cancelled, manual,
    }, { played: !cancelled, cancelled, manual }), cancelled ? "cancelled" : null);
    return !cancelled;
  }
  async function playManualHum() {
    if (S.humManualPlaying || S.humStop) {
      stopHum("manual_toggle");
      S.humManualPlaying = false;
      S.humQueued = false;
      syncHumButtons();
      return false;
    }
    if (aiSpeakingGate() || Voice.speaking() || guestMicBusy()) {
      S.humQueued = true;
      add("sys", "発話が終わってから鼻歌を鳴らします");
      log("hum_queued", {});
      return false;
    }
    const clip = resolveHumClip();
    return playHum(
      { url: clip.url, clip_id: clip.id },
      { clip_id: clip.id, url: clip.url, source: "manual", manual: true, counts_toward_limit: false },
    );
  }
  async function maybeFlushHumQueue() {
    if (!S.humQueued) return;
    if (aiSpeakingGate() || Voice.speaking() || guestMicBusy() || (Mixer.sfxBusy && Mixer.sfxBusy())) return;
    S.humQueued = false;
    await playManualHum();
  }
  async function playAllHums() {
    if (S.humPlaylistRunning) {
      S.humPlaylistStop = true;
      stopHum("playlist_stop");
      return;
    }
    S.humPlaylistRunning = true;
    S.humPlaylistStop = false;
    syncHumButtons();
    for (let i = 1; i <= 6; i++) {
      if (S.humPlaylistStop) break;
      while ((aiSpeakingGate() || Voice.speaking() || guestMicBusy()) && !S.humPlaylistStop) {
        await sleep(200);
      }
      if (S.humPlaylistStop) break;
      await playHum(
        { url: "/static/hum/hum" + i + ".mp3", clip_id: i },
        { clip_id: i, source: "playlist", manual: true, counts_toward_limit: false },
      );
      if (S.humPlaylistStop) break;
      await sleep(450);
    }
    S.humPlaylistRunning = false;
    S.humPlaylistStop = false;
    syncHumButtons();
  }
  function renderHumPreview(st) {
    const host = $("humPreviewRow");
    if (!host) return;
    host.innerHTML = "";
    const clips = (st && st.freetalk && st.freetalk.hum && st.freetalk.hum.clips)
      || [1, 2, 3, 4, 5, 6].map((i) => ({ id: i, url: "/static/hum/hum" + i + ".mp3", label: "鼻歌 " + i }));
    clips.forEach((c) => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.textContent = "▶ " + (c.id || "");
      btn.title = (c.label || ("鼻歌 " + c.id)) + " を試聴";
      btn.onclick = async () => {
        Voice.unlock();
        if (S.humStop) { stopHum("preview_switch"); await sleep(50); }
        await playHum(
          { url: c.url || ("/static/hum/hum" + c.id + ".mp3"), clip_id: c.id },
          { clip_id: c.id, source: "preview", manual: true, counts_toward_limit: false },
        );
      };
      host.appendChild(btn);
    });
  }
  async function playAppSfx(ev) {
    // AI発話中・ゲスト発話中は鳴らさずスキップ（開幕ジングル以外はキューしない）
    if (aiSpeakingGate() || Voice.speaking() || guestMicBusy()) {
      log("sfx_skipped", { role: ev.role || ev.kind, reason: "busy", tag: ev.tag });
      return false;
    }
    try {
      await Mixer.playSfx(ev.url || "/static/sfx/self/chime_close.wav", 0.75, ev.sfx_id || ev.role || ev.tag || "sfx");
      log("sfx", { role: ev.role || ev.kind, url: ev.url, tag: ev.tag });
      return true;
    } catch (_) {
      return false;
    }
  }
  function showLotteryTitle(title) {
    const box = $("lotteryReveal");
    const t = $("lotteryTitle");
    if (t) t.textContent = title || "";
    if (box) {
      box.classList.remove("hidden");
      box.classList.remove("lottery-pop");
      void box.offsetWidth;
      box.classList.add("lottery-pop");
    }
    syncTopicHeader(title);
  }
  function syncTopicHeader(title) {
    const el = $("topicHeader");
    if (!el) return;
    const t = (title || "").trim();
    // 雑談／warmup はヘッダに出さない
    if (!t || t === "雑談" || t.toLowerCase() === "warmup") {
      el.textContent = "";
      el.classList.add("hidden");
      return;
    }
    el.textContent = "話題：" + t;
    el.classList.remove("hidden");
  }
  function noteAiSfx(decision, clientCause) {
    const row = Object.assign({}, decision || {}, { client_skip: clientCause || null, at: Date.now() });
    S.aiSfxLog.push(row);
    if (S.aiSfxLog.length > 100) S.aiSfxLog.shift();
    log("ai_sfx", row);
  }
  async function performChunk(r, measureCtx) {
    if (r && r.deduped) {
      applyTiming(r);
      log("deduped_chunk", { chunk_index: r.chunk_index });
      return { cut: false, deduped: true };
    }
    applyChunkLang(r);
    applyTiming(r);
    if (r.topic && r.topic.title) syncTopicHeader(r.topic.title);
    const d = add("host");
    const body = document.createElement("span");
    d.appendChild(body);
    S.chunkIndex = r.chunk_index || S.chunkIndex;
    S.calls = r.calls || S.calls;
    setAI(r.ai);
    if (r.ai && r.ai.state === "ok") bumpDeviceUsage(r.ai.paid ? "paid" : "free", "llm_calls", 1);
    log("ai", { provider: r.ai && r.ai.provider, state: r.ai && r.ai.state, reason: r.ai && r.ai.reason, calls: r.calls, wrap: r.wrap_mode, paid: r.paid });
    let firstAudioMs = null;
    let ttsStartedAt = 0;
    let ttsMs = null;
    const markAudio = () => {
      if (firstAudioMs != null) return;
      const total = noteFirstAudio();
      firstAudioMs = total;
      if (ttsStartedAt) ttsMs = Math.max(0, Date.now() - ttsStartedAt);
      if (measureCtx) {
        measureCtx.total_ms = total;
        measureCtx.tts_ms = ttsMs;
        measureCtx.first_audio_at = Date.now();
      }
    };
    const replyId = measureCtx && measureCtx.utterance_id;
    for (const ev of r.events || []) {
      if (S.cutPending) return { cut: true };
      if (replyId && isReplyStale(replyId)) {
        timeline("discarded", { reason: "stale_mid_perform", utterance_id: replyId });
        return { cut: true, stale: true };
      }
      if (ev.kind === "jingle") {
        setState("speaking");
        $("nowText").textContent = "…";
        try {
          if (ev.bgm_url) await Mixer.startBgm(ev.bgm_url, 0.65, "intro_bgm");
        } catch (_) {}
        const waitSec = +ev.wait_sec || 4.8;
        const waitMs = Math.max(1800, Math.round(waitSec * 1000));
        let played = 0;
        try {
          const sfx = await Mixer.playSfx(ev.url || "/static/sfx/self/jingle_dandy_a.wav", 0.9, "jingle_intro",
            { fadeAfterSec: Math.min(5.2, waitSec + 0.2) });
          played = (sfx && sfx.duration) ? sfx.duration * 1000 : 0;
        } catch (_) {}
        // 自作 4.8s ジングルを切らない（旧 2.8s キャップを撤廃）
        await sleep(Math.max(waitMs, Math.min(5200, played || waitMs)));
        log("jingle", { wait_ms: waitMs, played_ms: Math.round(played) });
        continue;
      }
      if (ev.kind === "ai_sfx") {
        // ゲスト最終発話〜TTS開始の隙間のみ。過ぎたら捨てる。
        const gapOk = S.latencyGuestEndAt && (Date.now() - S.latencyGuestEndAt) <= AI_SFX_GAP_MS;
        if (!gapOk) {
          noteAiSfx(r.ai_sfx || { tag: ev.tag, reason: ev.reason }, "gap_passed");
          continue;
        }
        if (aiSpeakingGate() || Voice.speaking() || guestMicBusy()) {
          noteAiSfx(r.ai_sfx || { tag: ev.tag, reason: ev.reason }, "busy");
          continue;
        }
        const ok = await playAppSfx(ev);
        noteAiSfx(Object.assign({}, r.ai_sfx || { tag: ev.tag, reason: ev.reason, played: true }, { played: !!ok }), ok ? null : "play_failed");
        continue;
      }
      if (ev.kind === "sfx") {
        await playAppSfx(ev);
        continue;
      }
      if (ev.kind === "hum") {
        await playHum(ev, Object.assign({}, r.hum || {}, {
          clip_id: ev.clip_id, url: ev.url, source: "auto", manual: false,
        }));
        continue;
      }
      if (ev.kind === "lottery_reveal") {
        showLotteryTitle(ev.title);
        add("sys", "話題：「" + (ev.title || "") + "」");
        continue;
      }
      if (ev.kind === "speech") {
        setState("speaking");
        const how = S.tts || $("setVoice").value || "browser";
        const wantAida = (how === "aida" || !!ev.audio) && S.lang === "ja";
        ttsStartedAt = Date.now();
        const res = await Voice.speak(ev.text, {
          audio: wantAida ? ev.audio : null,
          onFirstAudio: markAudio,
          // 文単位再生時は各文だけ追記（全文を毎回足すと二重表示になる）
          onLog: (line) => {
            const bit = (line != null && line !== "") ? line : ev.text;
            body.textContent = (body.textContent || "") + bit + " ";
          },
        });
        if (res === "cut") return { cut: true };
      }
    }
    // サーバがスキップした AI 効果音もログへ
    if (r.ai_sfx && !r.ai_sfx.played && !(r.events || []).some((e) => e.kind === "ai_sfx")) {
      noteAiSfx(r.ai_sfx, null);
    }
    if (measureCtx) {
      const m = r.measurement || {};
      const entry = {
        label: "計測",
        at: new Date().toISOString(),
        chunk_index: r.chunk_index,
        phase: r.phase,
        llm_model: m.llm_model || (r.ai && r.ai.model) || null,
        llm_provider: m.llm_provider || (r.ai && r.ai.provider) || null,
        tts: S.tts || $("setVoice").value || "browser",
        total_ms: measureCtx.total_ms != null ? measureCtx.total_ms : firstAudioMs,
        llm_ms: m.llm_ms != null ? m.llm_ms : (r.ai && r.ai.latency_ms),
        tts_ms: measureCtx.tts_ms != null ? measureCtx.tts_ms : ttsMs,
        reply_text: r.text || m.reply_text || "",
        question_repeated_previous: !!(m.question_repeated_previous),
        guest_text: measureCtx.guest_text || "",
        hum: m.hum || (r.hum && r.hum.played ? r.hum : null),
      };
      S.measureLog.push(entry);
      if (S.measureLog.length > 200) S.measureLog.shift();
      if (entry.total_ms != null) S.lastLatencyMs = entry.total_ms;
      renderMeasure();
      log("measure", entry);
    }
    await maybeFlushHumQueue();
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
        // デバウンス残りがあれば先にフラッシュ
        if (S.utteranceTimer) { clearTimeout(S.utteranceTimer); flushVoiceUtterance(); }
        const item = S.pending.shift();
        const text = pendingText(item);
        const utteranceId = pendingId(item) || nextUtteranceId();
        const supersedes = (item && item.supersedes) || null;
        setState("thinking"); userTurnBgm(true);
        S.cutPending = false;
        S.inFlightUtterance = true;
        S.inFlightGuestText = text;
        S.activeReplyId = utteranceId;
        S.provisionalUntilPlay = utteranceId;
        delete S.staleReplyIds[utteranceId];
        const ctrl = (typeof AbortController !== "undefined") ? new AbortController() : null;
        S.inFlightAbort = ctrl;
        timeline("sent", { utterance_id: utteranceId, text: text.slice(0, 80), supersedes: supersedes || null });
        let r;
        try {
          r = await api("/api/freetalk/chunk", {
            session_id: S.sid, text, lang: S.lang, wrap_up: S.wrapPending || undefined,
            utterance_id: utteranceId,
            client_utterance_id: utteranceId,
            supersedes: supersedes || undefined,
            cancel_utterance_id: supersedes || undefined,
          }, ctrl ? { signal: ctrl.signal } : undefined);
          S.wrapPending = false;
        }
        catch (e) {
          const aborted = !!(e && (e.name === "AbortError" || /abort/i.test(String(e.message || e))));
          S.inFlightUtterance = false; S.inFlightGuestText = "";
          S.inFlightAbort = null;
          if (aborted || isReplyStale(utteranceId)) {
            timeline("discarded", { reason: "aborted_or_stale", utterance_id: utteranceId });
            S.activeReplyId = null;
            if (S.provisionalUntilPlay === utteranceId) S.provisionalUntilPlay = null;
            continue;
          }
          S.activeReplyId = null;
          if (S.provisionalUntilPlay === utteranceId) S.provisionalUntilPlay = null;
          add("sys", "通信エラー：" + e.message); await sleep(1500); continue;
        }
        S.inFlightAbort = null;
        // 生成中に追加発話が来た／無効化された返答は再生しない
        if (isReplyStale(utteranceId) || S.pending.length) {
          timeline("discarded", { reason: "stale_before_play", utterance_id: utteranceId });
          S.inFlightUtterance = false;
          S.inFlightGuestText = "";
          S.activeReplyId = null;
          if (S.provisionalUntilPlay === utteranceId) S.provisionalUntilPlay = null;
          continue;
        }
        // 言い直す：誤認識へのホスト返答は再生せず、訂正発話を待つ
        if (S.redoAbortText && S.redoAbortText === text) {
          S.redoAbortText = null;
          S.inFlightUtterance = false;
          S.inFlightGuestText = "";
          S.activeReplyId = null;
          if (S.provisionalUntilPlay === utteranceId) S.provisionalUntilPlay = null;
          log("utterance_redo_skip_host", { text: text.slice(0, 80) });
          timeline("discarded", { reason: "redo", utterance_id: utteranceId });
          userTurnBgm(true);
          setState("listening");
          continue;
        }
        log("chunk", { chunk_index: r.chunk_index, phase: r.phase, calls: r.calls, lang: r.lang, wrap: r.wrap_mode, elapsed: r.elapsed_sec, utterance_id: utteranceId });
        timeline("generated", { utterance_id: utteranceId, chunk_index: r.chunk_index, phase: r.phase, text: String(r.text || "").slice(0, 80) });
        // サーバがホストエコーと判定 → ゲストターン無し。表示バブルも取り消す
        if (r.echo_ignored) {
          try {
            const nodes = $("log").querySelectorAll(".msg.me:not(.discarded)");
            const last = nodes.length ? nodes[nodes.length - 1] : null;
            if (last && (last.getAttribute("data-utter") || "").trim() === String(text || "").trim()) {
              last.classList.add("discarded");
              last.style.opacity = "0.35";
              const tag = last.querySelector(".msg-who");
              if (tag) tag.textContent = (tag.textContent || "") + "（エコー無視）";
            }
          } catch (_) {}
          log("echo_ignored_server", { heard: String(text).slice(0, 80) });
          S.inFlightUtterance = false;
          S.inFlightGuestText = "";
          S.activeReplyId = null;
          if (S.provisionalUntilPlay === utteranceId) S.provisionalUntilPlay = null;
          userTurnBgm(true);
          setState("talking");
          continue;
        }
        userTurnBgm(false);
        if (isReplyStale(utteranceId)) {
          timeline("discarded", { reason: "stale_before_perform", utterance_id: utteranceId });
          S.inFlightUtterance = false;
          S.inFlightGuestText = "";
          S.activeReplyId = null;
          if (S.provisionalUntilPlay === utteranceId) S.provisionalUntilPlay = null;
          continue;
        }
        const p = await performChunk(r, { guest_text: text, utterance_id: utteranceId });
        S.inFlightUtterance = false;
        S.inFlightGuestText = "";
        S.activeReplyId = null;
        if (p.cut) { if (!S.pending.length) await clearCutIfSilent(4000); continue; }
        if (r.done) {
          S.ended = true; setState("ended"); add("sys", "きょうはここまで。"); Mixer.stopBgm(2);
          stopUsageMidFlush(); snapshotSpeechDebugForPhone(); flushUsageLog("番組終了", "done");
          refreshMonthNotion().then(() => refreshQuota());
          break;
        }
        if (r.awaiting_guest || r.awaiting_listener) {
          const w = await awaitListenerAfterInvite(r);
          if (w.done) break;
        }
        // 招待中はゲストバブル無しで先に進まない（prefetch 単独再生を禁止）
        continue;
      }
      // C1: awaiting_guest 中はホスト単独チャンクを取りに行かない
      if (S.awaitingGuest) {
        const w = await awaitListenerAfterInvite({
          awaiting_guest: true,
          awaiting_listener: true,
          wait_sec: Math.max(6, Math.min(30, +$("setWindow").value || 6)),
        });
        if (w.done) break;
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
      const p = await performChunk(r);
      if (p.cut) { if (!S.pending.length) await clearCutIfSilent(4000); continue; }
      if (r.done) {
        S.ended = true; setState("ended"); add("sys", "きょうはここまで。"); Mixer.stopBgm(2);
        stopUsageMidFlush(); snapshotSpeechDebugForPhone(); flushUsageLog("番組終了", "done");
        refreshMonthNotion().then(() => refreshQuota());
        break;
      }
      if (r.awaiting_guest || r.awaiting_listener) {
        const w = await awaitListenerAfterInvite(r);
        if (w.done) break;
      } else await sleep(LOOP_IDLE_MS);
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
      let costMode = ($("setupCostMode") && $("setupCostMode").value)
        || ($("setCostMode") && $("setCostMode").value)
        || cfg("cost_mode") || "auto";
      // 有料キー無しの auto/gachi は黙って free に落とさない。開始を止めて明示選択を促す。
      try {
        const paidOpt = (S.status && S.status.llm && S.status.llm.options || [])
          .find((o) => o && o.value === "gemini_paid");
        const paidKeyOk = !!(paidOpt && paidOpt.available);
        if (!paidKeyOk && costMode !== "free") {
          $("setupErr").textContent =
            "有料キーが未設定なので本番ゲストでは始められない。開発・テストは⚙で明示的に選ぶ";
          $("startBtn").disabled = false;
          try { Mic.shutdown(); } catch (_) {}
          return;
        }
      } catch (_) {}
      setLS("cost_mode", costMode);
      const llmFree = ($("llmFree") && $("llmFree").value) || cfg("llm_free") || DEF_LLM_FREE;
      const llmPaid = ($("llmPaid") && $("llmPaid").value) || cfg("llm_paid") || DEF_LLM_PAID;
      const ttsFree = ($("setVoice") && $("setVoice").value) || ($("ttsFree") && $("ttsFree").value) || cfg("tts_free") || cfg("voice") || DEF_TTS_FREE;
      const ttsPaid = ($("ttsPaid") && $("ttsPaid").value) || cfg("tts_paid") || DEF_TTS_PAID;
      const startPaid = costMode === "gachi";
      const lotteryOn = $("setLottery") ? !!$("setLottery").checked : cfg("lottery") !== "0";
      const lotteryChat = +(($("setLotteryChat") && $("setLotteryChat").value) || cfg("lottery_chat") || 60);
      const aiSfx = ($("setAiSfx") && $("setAiSfx").value) || cfg("ai_sfx") || "soft";
      const humOn = $("setHum") ? !!$("setHum").checked : cfg("hum") !== "0";
      const humPick = ($("setHumPick") && $("setHumPick").value) || cfg("hum_pick") || "random";
      S.lotteryEnabled = lotteryOn;
      S.humEnabled = humOn;
      const scenePreset = (window.__ttScenePresets && window.__ttScenePresets.getCurrent)
        ? window.__ttScenePresets.getCurrent() : (cfg("scene_preset") || "daily");
      const r = await api("/api/start", {
        engine: "freetalk", lang: S.lang, topic_id: topicId,
        use_harness: $("useHarness")?.checked ?? true,
        llm: startPaid ? llmPaid : llmFree,
        llm_free: llmFree, llm_paid: llmPaid,
        tts_free: ttsFree, tts_paid: ttsPaid,
        cost_mode: costMode,
        target_min: Number.isFinite(targetMin) ? targetMin : 10,
        lottery: lotteryOn,
        lottery_chat_sec: [30, 60, 120].includes(lotteryChat) ? lotteryChat : 60,
        ai_sfx_mode: aiSfx,
        hum: humOn,
        hum_pick: humPick,
        scene_preset: scenePreset,
        stt_engine: sttEngineChoice(),
      });
      S.sid = r.session_id; S.running = true; S.ended = false; S.paused = false; S.pending = []; S.cutPending = false;
      S.recentSpeech = []; S.curSpeech = ""; S.aiSpeakUntil = 0; S.bargeCooldownUntil = 0;
      S.openingStage = r.opening_stage || "done"; S.phase = r.phase || "opening"; S.guestName = r.guest_name || null;
      applyChunkMeta(r);
      S.wrapPending = false; S.startedAt = Date.now();
      S.quality = { turns: 0, guest_chars: 0, ai_chars: 0, stt_sec: 0 };
      S.redoCount = 0;
      S.speechMetrics = { echo_drops: 0, barge_ins: 0, stalls: 0, stt_latency_ms: [], redo: 0 };
      S.measureLog = []; S.latencyGuestEndAt = 0; S.latencyPending = false; S.lastLatencyMs = null;
      S.sttGateLog = []; S.clarifyCount = 0; S.turnId = 0;
      S.lastSttConfidence = null; S.lastSttAlts = null;
      S.rmsSpeechSamples = []; S.rmsSpeechSince = 0;
      S.aiSfxLog = []; S.humLog = [];
      S.humClipId = (r.hum && r.hum.clip_id) || null;
      S.humQueued = false; S.humManualPlaying = false; stopHum("session_start");
      syncHumButtons();
      S.utteranceBuf = ""; if (S.utteranceTimer) { clearTimeout(S.utteranceTimer); S.utteranceTimer = 0; }
      S.lastSentUtterance = ""; S.inFlightUtterance = false;
      S.lastSentUtterance = ""; S.inFlightUtterance = false;
      S.costMode = r.cost_mode || costMode;
      S.keyLane = r.key_lane || (costMode === "free" ? "dev" : "live");
      S.paid = !!r.paid; S.tts = r.tts || (startPaid ? ttsPaid : ttsFree);
      S.chunkIndex = r.chunk_index || 1; S.calls = r.calls || 1;
      if ($("lotteryReveal")) $("lotteryReveal").classList.add("hidden");
      // セッション開始が成功したら、直後にトーク画面へ（設定パネルも閉じる）
      showTalkView();
      renderMeasure();
      applyChunkLang(r); applyTiming(r); startClock();
      if (r.topic && r.topic.title) syncTopicHeader(r.topic.title);
      setAI(r.ai); log("start", { settings: r.settings, topic: r.topic, target_sec: r.target_sec, cost_mode: S.costMode, paid: S.paid });
      if (r.ai && r.ai.state === "ok") bumpDeviceUsage(r.ai.paid ? "paid" : "free", "llm_calls", 1);
      $("wrapBtn").textContent = WRAP_LABEL[S.lang] || WRAP_LABEL.ja;
      const modeLabel = S.costMode === "gachi" ? "本番ゲスト（有料キー）"
        : (S.costMode === "free" ? "開発・テスト（無料キー）" : "両キー併用（手動切替）");
      add("sys", "フリートーク開始：" + ((r.topic && r.topic.title) || "") + " / " + S.lang + " / " + modeLabel);
      S.queued = [r];
      await Mic.start();
      startUsageMidFlush();
      loop();
      $("setupErr").textContent = "";
    } catch (e) {
      $("setupErr").textContent = "エラー：" + e.message;
      try { if (!S.running) Mic.shutdown(); } catch (_) {}
    }
    $("startBtn").disabled = false;
  }

  function reset() {
    if (S.sid && S.running) { snapshotSpeechDebugForPhone(); flushUsageLog("番組終了", "reset"); }
    stopUsageMidFlush();
    S.running = false; S.loopId++; Voice.stop(); Mic.shutdown(); userTurnBgm(false); Mixer.stopBgm(0.5); wake();
    stopClock(); S.wrapPending = false;
    S.sid = null; S.pending = []; $("log").innerHTML = ""; $("nowText").textContent = "…";
    syncTopicHeader("");
    S.latencyPending = false; S.inFlightUtterance = false;
    if (S.utteranceTimer) { clearTimeout(S.utteranceTimer); S.utteranceTimer = 0; }
    S.utteranceBuf = "";
    showSetupView();
    refreshMonthNotion().then(() => refreshQuota());
  }

  function optAvailable(list, value) {
    const o = (list || []).find((x) => x.value === value);
    return !!(o && o.available !== false);
  }

  const ScenePresets = (() => {
    let applying = false;
    let current = cfg("scene_preset") || DEF.scene_preset || "daily";

    function defById(id) {
      return SCENE_PRESET_DEFS.find((p) => p.id === id) || SCENE_PRESET_DEFS.find((p) => p.id === "daily");
    }
    function setSelectValue(sel, value) {
      if (!sel || value == null) return false;
      if (![...sel.options].some((o) => o.value === value && !o.disabled)) return false;
      sel.value = value;
      return true;
    }
    function resolveVoice(st, want, fallback, notes, label) {
      const opts = (st.voices && st.voices.options) || [];
      if (want && optAvailable(opts, want)) return want;
      if (fallback && optAvailable(opts, fallback)) {
        if (want && want !== fallback) notes.push(label);
        return fallback;
      }
      if (optAvailable(opts, "browser")) {
        if (want && want !== "browser") notes.push(label);
        return "browser";
      }
      return want || "browser";
    }
    function resolveLlm(st, want, fallback, notes, label) {
      const opts = (st.llm && st.llm.options) || [];
      if (want && optAvailable(opts, want)) return want;
      if (fallback && optAvailable(opts, fallback)) {
        if (want) notes.push(label);
        return fallback;
      }
      const first = opts.find((o) => o.available !== false && o.value !== "xai");
      if (first) {
        if (want && want !== first.value) notes.push(label);
        return first.value;
      }
      return want || "mock";
    }
    function syncFineTuneOpen() {
      const ft = $("fineTune");
      if (!ft) return;
      if (current === "custom") ft.open = true;
      else ft.open = false;
    }
    function renderCards() {
      const host = $("scenePresetCards");
      if (!host) return;
      host.innerHTML = "";
      SCENE_PRESET_DEFS.forEach((p) => {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "scene-preset-card" + (p.id === current ? " selected" : "");
        btn.setAttribute("role", "radio");
        btn.setAttribute("aria-checked", p.id === current ? "true" : "false");
        btn.dataset.preset = p.id;
        btn.innerHTML = '<span class="preset-label"></span>'
          + (p.badge ? '<span class="preset-badge"></span>' : "")
          + '<span class="preset-desc"></span>';
        btn.querySelector(".preset-label").textContent = p.label;
        if (p.badge) btn.querySelector(".preset-badge").textContent = p.badge;
        btn.querySelector(".preset-desc").textContent = p.note || "";
        btn.onclick = () => apply(p.id, S.status, { user: true });
        host.appendChild(btn);
      });
      const note = $("presetNote");
      const d = defById(current);
      if (note) note.textContent = (d && d.note) || "";
    }
    function apply(id, st, opts) {
      const user = !!(opts && opts.user);
      const d = defById(id);
      current = d.id;
      setLS("scene_preset", current);
      renderCards();
      syncFineTuneOpen();
      if (d.id === "custom") {
        if ($("presetFallbackNote")) $("presetFallbackNote").textContent = "";
        return;
      }
      if (!st) return;
      applying = true;
      const notes = [];
      const llmFree = resolveLlm(st, d.llm_free, "mock", notes, "無料の会話モデルを別の候補にしました");
      const llmPaid = resolveLlm(st, d.llm_paid, "gemini_paid", notes, "有料の会話モデルを別の候補にしました");
      const ttsFree = resolveVoice(
        st, d.tts_free, d.tts_free_fallback || "browser", notes,
        d.tts_free === "gemini_tts" ? "Gemini TTSが無効なので端末の声にしました" : "無料の声を別の候補にしました",
      );
      const ttsPaid = resolveVoice(
        st, d.tts_paid, d.tts_paid_fallback || "chirp3_hd", notes,
        d.tts_paid === "gemini_tts" ? "Gemini TTSが無効なので Chirp 3 HD（または端末の声）にしました"
          : (d.tts_paid === "chirp3_hd" ? "Chirp 3 HDが使えないので別の声にしました" : "有料の声を別の候補にしました"),
      );
      setSelectValue($("setCostMode"), d.cost_mode);
      if ($("setupCostMode")) $("setupCostMode").value = d.cost_mode;
      setLS("cost_mode", d.cost_mode);
      setSelectValue($("llmFree"), llmFree);
      setSelectValue($("llmPaid"), llmPaid);
      setSelectValue($("setVoice"), ttsFree);
      if ($("ttsFree")) $("ttsFree").value = ttsFree;
      setSelectValue($("ttsPaid"), ttsPaid);
      setLS("tts_free", ttsFree);
      setLS("tts_paid", ttsPaid);
      setLS("voice", ttsFree);
      setLS("llm_free", llmFree);
      setLS("llm_paid", llmPaid);
      const lang = ($("setLang") && $("setLang").value) || S.lang || "ja";
      if (d.style) {
        setLS("gemini_style_" + lang, d.style);
        if ($("setSpeakingStyle") && [...$("setSpeakingStyle").options].some((o) => o.value === d.style)) {
          $("setSpeakingStyle").value = d.style;
        }
        if (d.gemini_voice) setLS("gemini_voice_" + lang, d.gemini_voice);
      }
      if (d.chirp_voice) setLS("chirp_voice_" + lang, d.chirp_voice);
      else if (d.tts_paid === "chirp3_hd") setLS("chirp_voice_" + lang, "Algieba");
      if ($("presetFallbackNote")) {
        $("presetFallbackNote").textContent = notes.filter((x, i, a) => a.indexOf(x) === i).join(" ");
      }
      syncCostModeFields();
      syncVoiceEngineOpts();
      voiceBadge();
      updateSpeakingStyleHint(st);
      VoicePick.render(st);
      applying = false;
      if (user && typeof window.__ttSaveSettings === "function") window.__ttSaveSettings();
    }
    function markCustomFromFieldChange() {
      if (applying) return;
      if (current === "custom") return;
      current = "custom";
      setLS("scene_preset", "custom");
      renderCards();
      syncFineTuneOpen();
      if ($("presetFallbackNote")) $("presetFallbackNote").textContent = "";
      const note = $("presetNote");
      if (note) note.textContent = defById("custom").note;
    }
    function init(st) {
      let id = cfg("scene_preset") || DEF.scene_preset;
      if (!SCENE_PRESET_DEFS.some((p) => p.id === id)) id = "daily";
      current = id;
      renderCards();
      if (current !== "custom") apply(current, st, { user: false });
      else syncFineTuneOpen();
    }
    function getCurrent() { return current; }
    function isApplying() { return applying; }
    return { init, apply, markCustomFromFieldChange, getCurrent, isApplying, defs: SCENE_PRESET_DEFS, resolveVoice, resolveLlm };
  })();
  window.__ttScenePresets = ScenePresets;

  function initSettings(st) {
    S.status = st;
    fillSelect($("setProfile"), st.settings.scene_profiles, cfg("profile"));
    const freeVoiceCur = cfg("tts_free") || cfg("voice") || st.voices.default || "browser";
    fillSelect($("setVoice"), st.voices.options, freeVoiceCur);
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
    if ($("setPushToTalk")) $("setPushToTalk").checked = cfg("pushtotalk") === "1";
    $("setTalkBgm").value = cfg("talkbgm") === "mute" ? "mute" : "duck";
    $("setSpeechDebug").checked = cfg("speechdbg") === "1";
    if ($("setPostTtsGuardMs")) {
      const g = cfg(POST_TTS_GUARD_LS_KEY);
      $("setPostTtsGuardMs").value = (g !== "" && g != null) ? String(g) : "";
    }
    if ($("setSttEngine")) {
      const eng = isIOSLike() ? "gemini_live" : (cfg("stt_engine") || "device");
      $("setSttEngine").value = (eng === "gemini_live") ? "gemini_live" : "device";
      // iPhone では端末 Web Speech を入り口にしない（選択不可）
      try {
        for (const o of $("setSttEngine").options) {
          if (o.value === "device") {
            o.disabled = isIOSLike();
            o.textContent = isIOSLike()
              ? "端末の認識（iPhoneでは未使用・アプリがマイク取得）"
              : "端末の認識（無料）";
          }
        }
      } catch (_) {}
    }
    if ($("setWebAudioVoice")) {
      const wav = cfg("webaudio_voice");
      $("setWebAudioVoice").checked = wav === "0" ? false : (wav === "1" ? true : isIOSLike());
    }
    $("setSens").value = cfg("sens"); $("sensVal").textContent = cfg("sens");
    $("setWindow").value = cfg("window");
    syncTalkBtnMode();
    {
      // 旧既定 92 → はやい 120。tempo 未設定なら fast に寄せる
      let tempo = cfg("tempo");
      if (tempo !== "slow" && tempo !== "normal" && tempo !== "fast") {
        const oldRate = +cfg("rate");
        tempo = (!oldRate || oldRate <= 100) ? "fast" : (oldRate >= 115 ? "fast" : "normal");
        setLS("tempo", tempo);
      }
      if ($("setTempo")) $("setTempo").value = tempo;
      const ratePct = Math.round((TEMPO_RATES[tempo] || 1.2) * 100);
      setLS("rate", String(ratePct));
      $("setRate").value = String(ratePct);
      $("rateVal").textContent = (ratePct / 100).toFixed(2);
    }
    $("setPitch").value = cfg("pitch"); $("pitchVal").textContent = (+cfg("pitch") / 100).toFixed(2);
    // /play では Aivis クレジット行を出さない（Render では使えない）
    if ($("voiceCredit")) {
      $("voiceCredit").textContent = "";
      $("voiceCredit").classList.add("hidden");
    }
    const cm = cfg("cost_mode") || "auto";
    const cmOk = ["free", "auto", "gachi"].includes(cm) ? cm : "auto";
    if ($("setupCostMode")) $("setupCostMode").value = cmOk;
    if ($("setCostMode")) $("setCostMode").value = cmOk;
    if ($("setLottery")) $("setLottery").checked = cfg("lottery") !== "0";
    if ($("setLotteryChat")) {
      const lc = cfg("lottery_chat") || "60";
      $("setLotteryChat").value = ["30", "60", "120"].includes(lc) ? lc : "60";
    }
    if ($("setLotterySource")) $("setLotterySource").value = "builtin";
    if ($("setAiSfx")) {
      const am = cfg("ai_sfx") || "soft";
      $("setAiSfx").value = ["off", "soft", "normal"].includes(am) ? am : "soft";
    }
    if ($("setHum")) $("setHum").checked = cfg("hum") !== "0";
    if ($("setHumPick")) {
      const hp = cfg("hum_pick") || "random";
      $("setHumPick").value = ["random", "1", "2", "3", "4", "5", "6"].includes(hp) ? hp : "random";
    }
    renderHumPreview(st);
    syncHumButtons();
    applySpeechDebug();
    S.lang = $("setLang").value || "ja";
    Voice.refreshTtsVoices();
    syncVoiceEngineOpts();
    voiceBadge();
    renderQuota(st.usage);

    const topics = (st.topics && st.topics.items) || [];
    const tsel = $("setupTopic");
    if (tsel) {
      tsel.innerHTML = "";
      const rnd = document.createElement("option"); rnd.value = "random"; rnd.textContent = "おまかせ（ランダム）"; tsel.appendChild(rnd);
      for (const t of topics) {
        const o = document.createElement("option");
        o.value = t.id; o.textContent = t.title;
        tsel.appendChild(o);
      }
    }
    if ($("topicSourceNote")) {
      $("topicSourceNote").textContent = "話題ソース: " + ((st.topics && st.topics.source) || "—")
        + (st.topics && st.topics.error ? "（Notionエラー→スナップショット）" : "");
    }

    function fillProviderSelect(sel, options, cur, { paidOnly, freeOnly } = {}) {
      if (!sel) return;
      sel.innerHTML = "";
      for (const o of options || []) {
        if (paidOnly && !(o.paid || o.tier === "paid" || o.tier === "both" || o.value === "gemini_tts")) continue;
        if (freeOnly && (o.paid && o.tier === "paid" && o.value !== "gemini_tts")) continue;
        const e = document.createElement("option");
        e.value = o.value;
        // 有料欄の Gemini TTS は available_paid（有料キー）を見る。無いときは選べない。
        const avail = (paidOnly && o.available_paid !== undefined) ? o.available_paid : o.available;
        e.textContent = o.label + (avail === false ? "（無効）" : "");
        e.disabled = avail === false;
        if (o.hint) e.title = o.hint;
        sel.appendChild(e);
      }
      if (cur && [...sel.options].some((x) => x.value === cur && !x.disabled)) sel.value = cur;
      else if (sel.options.length) {
        const first = [...sel.options].find((x) => !x.disabled);
        if (first) sel.value = first.value;
      }
    }
    const llmOpts = (st.llm && st.llm.options) || [];
    const voiceOpts = (st.voices && st.voices.options) || [];
    fillProviderSelect($("llmFree"), llmOpts.filter((o) => o.value !== "xai" && !o.paid), cfg("llm_free") || st.llm.default_free || DEF_LLM_FREE, { freeOnly: true });
    fillProviderSelect($("llmPaid"), llmOpts.filter((o) => o.value !== "xai" && (o.paid || o.value === "gemini_paid" || o.value === "groq" || o.value === "openai")), cfg("llm_paid") || st.llm.default_paid || DEF_LLM_PAID, { paidOnly: true });
    if ($("llmFree") && !$("llmFree").options.length) {
      fillProviderSelect($("llmFree"), llmOpts.filter((o) => !o.paid), cfg("llm_free") || "mock");
    }
    // setVoice = 無料時の声（唯一の無料セレクト）。ttsFree は互換用ミラー。
    fillProviderSelect($("setVoice"), voiceOpts.filter((o) => !o.paid || o.tier === "both" || o.tier === "free"), freeVoiceCur);
    fillProviderSelect($("ttsFree"), voiceOpts.filter((o) => !o.paid || o.tier === "both" || o.tier === "free"), freeVoiceCur);
    fillProviderSelect($("ttsPaid"), voiceOpts.filter((o) => o.paid || o.tier === "paid" || o.tier === "both" || o.value === "chirp3_hd" || o.value === "gemini_tts" || o.value === "browser"), cfg("tts_paid") || DEF_TTS_PAID);
    VoicePick.render(st);
    const save = () => {
      setLS("profile", $("setProfile").value);
      setLS("voice", $("setVoice").value);
      setLS("tts_free", $("setVoice").value);
      if ($("ttsFree")) $("ttsFree").value = $("setVoice").value;
      setLS("lang", $("setLang").value);
      setLS("automic", $("setAutoMic").checked ? 1 : 0);
      setLS("voicebarge", $("setVoiceBarge").checked ? 1 : 0);
      if ($("setPushToTalk")) setLS("pushtotalk", $("setPushToTalk").checked ? 1 : 0);
      setLS("talkbgm", $("setTalkBgm").value === "mute" ? "mute" : "duck");
      syncTalkBtnMode();
      setLS("sens", $("setSens").value); setLS("window", $("setWindow").value);
      setLS("duration", $("setDuration").value);
      setLS("speechdbg", $("setSpeechDebug").checked ? 1 : 0);
      if ($("setPostTtsGuardMs")) {
        const raw = String($("setPostTtsGuardMs").value || "").trim();
        if (raw === "") setLS(POST_TTS_GUARD_LS_KEY, "");
        else {
          const v = +raw;
          setLS(POST_TTS_GUARD_LS_KEY, (Number.isFinite(v) && v >= 0 && v <= 2500) ? String(v) : "");
        }
      }
      if ($("setSttEngine")) setLS("stt_engine", $("setSttEngine").value || "device");
      if ($("setWebAudioVoice")) setLS("webaudio_voice", $("setWebAudioVoice").checked ? 1 : 0);
      if ($("setTempo")) {
        const tempo = $("setTempo").value || "fast";
        setLS("tempo", tempo);
        const ratePct = Math.round((TEMPO_RATES[tempo] || 1.2) * 100);
        if ($("setRate")) $("setRate").value = String(ratePct);
        setLS("rate", String(ratePct));
      } else {
        setLS("rate", $("setRate").value);
      }
      setLS("pitch", $("setPitch").value);
      setLS("ttsv_" + ($("setLang").value || "ja"), $("setTtsVoice").value);
      if ($("llmFree")) setLS("llm_free", $("llmFree").value);
      if ($("llmPaid")) setLS("llm_paid", $("llmPaid").value);
      if ($("ttsPaid")) setLS("tts_paid", $("ttsPaid").value);
      const costEl = $("setCostMode") || $("setupCostMode");
      if (costEl) {
        setLS("cost_mode", costEl.value || "auto");
        if ($("setupCostMode") && $("setCostMode")) {
          if (costEl === $("setCostMode")) $("setupCostMode").value = costEl.value;
          else $("setCostMode").value = costEl.value;
        }
      }
      if ($("setLottery")) setLS("lottery", $("setLottery").checked ? 1 : 0);
      if ($("setLotteryChat")) setLS("lottery_chat", $("setLotteryChat").value || "60");
      if ($("setLotterySource")) setLS("lottery_source", "builtin");
      if ($("setAiSfx")) setLS("ai_sfx", $("setAiSfx").value || "soft");
      if ($("setHum")) setLS("hum", $("setHum").checked ? 1 : 0);
      if ($("setHumPick")) setLS("hum_pick", $("setHumPick").value || "random");
      if ($("setSpeakingStyle")) {
        const lang = $("setLang").value || "ja";
        setLS("gemini_style_" + lang, $("setSpeakingStyle").value || "none");
        if ($("setSpeakingStyle").value === "dandy_algieba") setLS("gemini_voice_" + lang, "Algieba");
      }
      setLS("scene_preset", ScenePresets.getCurrent());
      $("sensVal").textContent = $("setSens").value;
      $("rateVal").textContent = (+$("setRate").value / 100).toFixed(2);
      $("pitchVal").textContent = (+$("setPitch").value / 100).toFixed(2);
      S.lang = $("setLang").value || S.lang;
      $("setupLang").value = S.lang;
      $("wrapBtn").textContent = WRAP_LABEL[S.lang] || WRAP_LABEL.ja;
      Voice.refreshTtsVoices();
      syncCostModeFields();
      syncVoiceEngineOpts(); voiceBadge(); applySpeechDebug();
      VoicePick.render(S.status || st);
      const oFree = llmOpts.find((x) => x.value === ($("llmFree") && $("llmFree").value));
      const oPaid = llmOpts.find((x) => x.value === ($("llmPaid") && $("llmPaid").value));
      if ($("llmNote")) {
        $("llmNote").textContent = [
          oFree ? ("無料: " + (oFree.cost || "") + (oFree.note ? " " + oFree.note : "")) : "",
          oPaid ? ("ガチ: " + (oPaid.cost || "") + (oPaid.note ? " " + oPaid.note : "")) : "",
        ].filter(Boolean).join(" ／ ");
      }
    };
    window.__ttSaveSettings = save;
    fillSpeakingStyleSelect(st);
    const PRESET_FIELD_IDS = ["setVoice", "ttsPaid", "ttsFree", "llmFree", "llmPaid", "setCostMode", "setupCostMode", "setSpeakingStyle"];
    ["setProfile", "setVoice", "setLang", "setAutoMic", "setVoiceBarge", "setPushToTalk", "setTalkBgm", "setSens", "setWindow", "setDuration", "setSpeechDebug", "setSttEngine", "setWebAudioVoice", "setTtsVoice", "setRate", "setPitch", "setTempo", "llmFree", "llmPaid", "ttsFree", "ttsPaid", "setupCostMode", "setCostMode", "setLottery", "setLotteryChat", "setLotterySource", "setAiSfx", "setHum", "setHumPick", "setupTopic", "setSpeakingStyle"]
      .forEach((id) => {
        const el = $(id);
        if (!el) return;
        el.addEventListener("change", () => {
          if (PRESET_FIELD_IDS.includes(id)) ScenePresets.markCustomFromFieldChange();
          save();
        });
      });
    if ($("humPlayAllBtn") && !$("humPlayAllBtn").dataset.bound) {
      $("humPlayAllBtn").dataset.bound = "1";
      $("humPlayAllBtn").onclick = () => { Voice.unlock(); playAllHums(); };
    }
    if ($("setSpeakingStyle") && !$("setSpeakingStyle").dataset.styleBound) {
      $("setSpeakingStyle").dataset.styleBound = "1";
      $("setSpeakingStyle").addEventListener("change", () => {
        const lang = $("setLang").value || "ja";
        const sid = $("setSpeakingStyle").value || "none";
        setLS("gemini_style_" + lang, sid);
        if (sid === "dandy_algieba") setLS("gemini_voice_" + lang, "Algieba");
        updateSpeakingStyleHint(st);
        VoicePick.render(S.status || st);
      });
    }
    if ($("speakingStyleTry") && !$("speakingStyleTry").dataset.bound) {
      $("speakingStyleTry").dataset.bound = "1";
      $("speakingStyleTry").onclick = () => {
        Voice.unlock();
        VoicePick.previewStyle(S.status || st);
      };
    }
    $("setupLang").addEventListener("change", () => {
      $("setLang").value = $("setupLang").value; setLS("lang", $("setupLang").value); S.lang = $("setupLang").value;
      $("wrapBtn").textContent = WRAP_LABEL[S.lang] || WRAP_LABEL.ja;
      Voice.refreshTtsVoices();
      syncVoiceEngineOpts();
      VoicePick.render(S.status || st);
    });
    if ($("setupCostMode") && $("setCostMode")) {
      $("setupCostMode").addEventListener("change", () => {
        $("setCostMode").value = $("setupCostMode").value;
        setLS("cost_mode", $("setupCostMode").value);
        ScenePresets.markCustomFromFieldChange();
        syncCostModeFields();
        syncVoiceEngineOpts();
      });
    }
    $("ttsTry").onclick = () => { Voice.unlock(); Voice.tryListen(); };
    async function copySpeechText(text, note) {
      const noteEl = $("speechDebugCopyNote");
      const payload = String(text || "");
      if (!payload) {
        if (noteEl) noteEl.textContent = "コピーするログがありません";
        return;
      }
      try {
        if (navigator.clipboard && navigator.clipboard.writeText) {
          await navigator.clipboard.writeText(payload);
        } else {
          throw new Error("no_clipboard");
        }
        if (noteEl) noteEl.textContent = note || "コピーしました";
      } catch (_) {
        try {
          const ta = document.createElement("textarea");
          ta.value = payload;
          ta.setAttribute("readonly", "");
          ta.style.position = "fixed";
          ta.style.left = "-9999px";
          document.body.appendChild(ta);
          ta.select();
          document.execCommand("copy");
          document.body.removeChild(ta);
          if (noteEl) noteEl.textContent = note || "コピーしました";
        } catch (e2) {
          if (noteEl) noteEl.textContent = "コピーに失敗しました。ログを長押しで選択してください";
        }
      }
    }
    if ($("speechDebugCopy")) {
      $("speechDebugCopy").onclick = () => {
        const lines = Voice.getSpeechDebug();
        const events = (S.events || []).slice(-80).map((e) => JSON.stringify(e));
        copySpeechText(
          ["# speechDebug", ...lines, "", "# recent events", ...events].join("\n"),
          "この番組のログをコピーしました",
        );
      };
    }
    if ($("speechDebugCopyLast")) {
      $("speechDebugCopyLast").onclick = () => {
        let last = "";
        try { last = localStorage.getItem("ttp_last_speech_debug") || ""; } catch (_) {}
        copySpeechText(last, last ? "前回のログをコピーしました" : "前回のログがありません");
      };
    }
    $("speechDebugClear").onclick = () => Voice.clearSpeechDebug();
    if ($("measureDownload")) $("measureDownload").onclick = downloadMeasureJson;
    if ($("gateDownloadJson")) $("gateDownloadJson").onclick = downloadGateJson;
    if ($("gateDownloadCsv")) $("gateDownloadCsv").onclick = downloadGateCsv;
    renderGateLog();
    TryLab.render(st);
    $("vol").value = Math.round(Mixer.vol * 100);
    $("volVal").textContent = $("vol").value;
    $("vol").oninput = () => { Mixer.setVolume(+$("vol").value / 100); $("volVal").textContent = $("vol").value; };
    ScenePresets.init(st);
    save();
    refreshQuota();
    renderMeasure();
  }
  function activeVoiceEngines() {
    const mode = currentCostMode();
    const preset = (window.__ttScenePresets && window.__ttScenePresets.getCurrent)
      ? window.__ttScenePresets.getCurrent() : (cfg("scene_preset") || "daily");
    const deviceOnly = preset === "device";
    const freeV = ($("setVoice") && $("setVoice").value) || cfg("tts_free") || "browser";
    const paidV = ($("ttsPaid") && $("ttsPaid").value) || cfg("tts_paid") || "chirp3_hd";
    const useFree = !deviceOnly && (mode === "free" || mode === "auto");
    const usePaid = !deviceOnly && (mode === "gachi" || mode === "auto");
    // 端末の声ピッカーは「声（無料時）」が端末の声のときだけ（ガチでは無料欄を見ない）
    return {
      freeV, paidV,
      anyGemini: (useFree && freeV === "gemini_tts") || (usePaid && paidV === "gemini_tts"),
      anyChirp: (useFree && freeV === "chirp3_hd") || (usePaid && paidV === "chirp3_hd"),
      anyBrowser: deviceOnly || (useFree && freeV === "browser") || (usePaid && paidV === "browser"),
    };
  }
  function syncVoiceEngineOpts() {
    const eng = activeVoiceEngines();
    if ($("browserVoiceOpts")) $("browserVoiceOpts").classList.toggle("hidden", !eng.anyBrowser);
    if ($("geminiVoiceOpts")) $("geminiVoiceOpts").classList.toggle("hidden", !eng.anyGemini);
    if ($("chirpVoiceOpts")) $("chirpVoiceOpts").classList.toggle("hidden", !eng.anyChirp);
  }
  function syncBrowserVoiceOpts() { syncVoiceEngineOpts(); }
  function fillSpeakingStyleSelect(st) {
    const sel = $("setSpeakingStyle");
    if (!sel) return;
    const styles = (st.voices && st.voices.speaking_styles) || [];
    const lang = ($("setLang") && $("setLang").value) || S.lang || "ja";
    const def = (st.voices && st.voices.default_speaking_style) || "dandy_algieba";
    let cur = LS("gemini_style_" + lang, "");
    if (!cur) cur = def;
    // おすすめを先頭に（サーバー順が既にそうでも念のため）
    const ordered = styles.slice().sort((a, b) => (b.recommended ? 1 : 0) - (a.recommended ? 1 : 0));
    sel.innerHTML = "";
    ordered.forEach((p) => {
      const o = document.createElement("option");
      o.value = p.id;
      o.textContent = p.label || p.id;
      sel.appendChild(o);
    });
    if ([...sel.options].some((x) => x.value === cur)) sel.value = cur;
    else if ([...sel.options].some((x) => x.value === def)) sel.value = def;
    else if (sel.options.length) sel.selectedIndex = 0;
    setLS("gemini_style_" + lang, sel.value || "none");
    if (sel.value === "dandy_algieba") setLS("gemini_voice_" + lang, "Algieba");
    updateSpeakingStyleHint(st);
  }
  function updateSpeakingStyleHint(st) {
    const el = $("speakingStyleHint");
    if (!el) return;
    const styles = (st && st.voices && st.voices.speaking_styles) || [];
    const sid = ($("setSpeakingStyle") && $("setSpeakingStyle").value) || "";
    const p = styles.find((x) => x.id === sid);
    el.textContent = (p && p.hint) || "スタイルは Gemini TTS のみ適用されます";
  }
  function voiceBadge() {
    const eng = activeVoiceEngines();
    const name = S.paid ? eng.paidV : eng.freeV;
    const sel = S.paid ? $("ttsPaid") : $("setVoice");
    const o = sel && sel.selectedOptions && sel.selectedOptions[0];
    $("voiceBadge").textContent = "声: " + (o ? o.textContent.replace(/（.*$/, "") : name) + " / " + (S.lang || "");
  }

  function closeSettings() {
    const el = $("settings");
    if (!el) return;
    el.classList.add("hidden");
    if ($("gear")) $("gear").setAttribute("aria-expanded", "false");
  }
  function showTalkView() {
    // 番組開始時は必ずトーク画面へ。⚙が開いたままだと設定パネルに見え続ける（iPhone で特に）。
    closeSettings();
    if (typeof TryLab !== "undefined" && TryLab.stopAll) TryLab.stopAll({ silent: true });
    else if (typeof VoicePick !== "undefined" && VoicePick.stopAll) VoicePick.stopAll();
    if ($("setup")) $("setup").classList.add("hidden");
    if ($("stage")) $("stage").classList.remove("hidden");
    if ($("bar")) $("bar").classList.remove("hidden");
    requestAnimationFrame(syncBarPad);
  }
  function showSetupView() {
    closeSettings();
    if (typeof TryLab !== "undefined" && TryLab.stopAll) TryLab.stopAll({ silent: true });
    else if (typeof VoicePick !== "undefined" && VoicePick.stopAll) VoicePick.stopAll();
    if ($("setup")) $("setup").classList.remove("hidden");
    if ($("stage")) $("stage").classList.add("hidden");
    if ($("bar")) $("bar").classList.add("hidden");
    setState("idle");
    syncBarPad();
  }

  // ---- Gemini / Chirp 個別声ピッカー（声セクション） ----
  const VoicePick = (() => {
    const BTN_PLAY = "▶ 試す";
    const BTN_STOP = "■ 停止";
    let gen = 0, ctrl = null, audioEl = null, activeId = null;

    function hardStop() {
      if (audioEl) {
        try { audioEl.pause(); audioEl.currentTime = 0; } catch (_) {}
        audioEl = null;
      }
      if (window.speechSynthesis) try { speechSynthesis.cancel(); } catch (_) {}
    }
    function stopAll() {
      gen += 1;
      if (ctrl) { try { ctrl.abort(); } catch (_) {} ctrl = null; }
      hardStop();
      document.querySelectorAll("[data-vpick-btn]").forEach((b) => {
        if (!b.disabled) b.textContent = BTN_PLAY;
      });
      if ($("speakingStyleTry")) $("speakingStyleTry").textContent = BTN_PLAY;
      activeId = null;
    }
    function sampleLine(st, lang) {
      const lines = (st && st.voices && st.voices.compare_lines) || {};
      return lines[lang] || lines.ja || "きょうはティーテンダーの時間です。";
    }
    function selected(kind, lang) {
      return LS(kind + "_voice_" + lang, "") || "";
    }
    function choose(kind, lang, name) {
      setLS(kind + "_voice_" + lang, name || "");
      render(S.status);
    }
    async function playTtsPreview(opts) {
      const { id, voiceName, text, lang, ttsVoice, ttsStyle, btn } = opts;
      if (S.running && !S.ended) {
        add("sys", "番組中は試せません");
        return;
      }
      if (activeId === id) { stopAll(); return; }
      stopAll();
      if (typeof TryLab !== "undefined" && TryLab.stopAll) {
        TryLab.stopAll({ silent: true, skipVoicePick: true });
      }
      const myGen = gen;
      ctrl = new AbortController();
      activeId = id;
      if (btn) btn.textContent = BTN_STOP;
      const styleBtn = $("speakingStyleTry");
      if (styleBtn && id.indexOf("style:") === 0) styleBtn.textContent = BTN_STOP;
      try {
        const q = new URLSearchParams({
          voice: voiceName, text, lang,
          paid: voiceName === "chirp3_hd" ? "1" : "0",
          rate: String(ttsSpeakingRate(voiceName)),
        });
        if (ttsVoice) q.set("tts_voice", ttsVoice);
        if (voiceName === "gemini_tts") q.set("tts_style", ttsStyle || "none");
        const res = await fetch("/api/tts?" + q.toString(), { signal: ctrl.signal });
        if (!res.ok) throw new Error("TTS " + res.status);
        if (myGen !== gen) return;
        const blob = await res.blob();
        const url = URL.createObjectURL(blob);
        await new Promise((resolve) => {
          const a = new Audio(url);
          audioEl = a;
          let done = false;
          const finish = () => {
            if (done) return; done = true;
            try { URL.revokeObjectURL(url); } catch (_) {}
            if (audioEl === a) audioEl = null;
            resolve();
          };
          a.onended = finish;
          a.onerror = finish;
          a.play().catch(finish);
        });
      } catch (e) {
        if (e && e.name === "AbortError") return;
        add("sys", "声の試聴エラー：" + (e.message || e));
      } finally {
        if (myGen === gen) {
          if (btn) btn.textContent = BTN_PLAY;
          if (styleBtn) styleBtn.textContent = BTN_PLAY;
          activeId = null;
          ctrl = null;
        }
      }
    }
    async function preview(kind, name, st) {
      const lang = S.lang || ($("setLang") && $("setLang").value) || "ja";
      const text = sampleLine(st, lang);
      const voiceName = kind === "gemini" ? "gemini_tts" : "chirp3_hd";
      const styleId = kind === "gemini"
        ? (($("setSpeakingStyle") && $("setSpeakingStyle").value) || LS("gemini_style_" + lang, "") || "dandy_algieba")
        : "none";
      const btn = document.querySelector('[data-vpick-id="' + kind + ":" + name + '"] [data-vpick-btn]');
      await playTtsPreview({
        id: kind + ":" + name, voiceName, text, lang, ttsVoice: name,
        ttsStyle: styleId, btn,
      });
    }
    async function previewStyle(st) {
      const lang = S.lang || ($("setLang") && $("setLang").value) || "ja";
      const text = sampleLine(st, lang);
      const sid = ($("setSpeakingStyle") && $("setSpeakingStyle").value) || LS("gemini_style_" + lang, "") || "dandy_algieba";
      const styles = (st && st.voices && st.voices.speaking_styles) || [];
      const p = styles.find((x) => x.id === sid);
      const voice = (p && p.voice) || LS("gemini_voice_" + lang, "") || "Algieba";
      await playTtsPreview({
        id: "style:" + sid, voiceName: "gemini_tts", text, lang,
        ttsVoice: voice, ttsStyle: sid, btn: $("speakingStyleTry"),
      });
    }
    function fillList(host, kind, items, st) {
      if (!host) return;
      const lang = S.lang || ($("setLang") && $("setLang").value) || "ja";
      const cur = selected(kind, lang);
      const defName = kind === "gemini"
        ? ((st.voices && st.voices.gemini_tts_voice) || "Algieba")
        : ((st.voices && st.voices.default_chirp_speaker)
          || (((st.voices && st.voices.chirp_voices) || {})[lang] || "").split("-").pop()
          || "Algieba");
      host.innerHTML = "";
      (items || []).forEach((v) => {
        const name = v.name;
        const id = kind + ":" + name;
        const row = document.createElement("div");
        row.className = "voice-pick-row" + ((cur ? cur === name : name === defName) ? " selected" : "");
        row.dataset.vpickId = id;
        row.setAttribute("role", "listitem");
        const note = v.note_ja || v.note || "";
        row.innerHTML =
          '<button type="button" class="voice-pick-name" data-vpick-choose></button>'
          + '<span class="voice-pick-note"></span>'
          + '<button type="button" data-vpick-btn>' + BTN_PLAY + "</button>";
        row.querySelector("[data-vpick-choose]").textContent = name;
        row.querySelector(".voice-pick-note").textContent = note;
        row.querySelector("[data-vpick-choose]").onclick = () => choose(kind, lang, name);
        const opt = ((st.voices && st.voices.options) || []).find((o) => o.value === (kind === "gemini" ? "gemini_tts" : "chirp3_hd"));
        const btn = row.querySelector("[data-vpick-btn]");
        // Gemini 試聴は無料キー経路。有料キーだけ／未設定なら試せない表示にする。
        const canTry = kind === "gemini"
          ? !!(opt && opt.available !== false)
          : !!(opt && opt.available !== false);
        if (!canTry) {
          btn.disabled = true;
          btn.textContent = "試せません";
        } else {
          btn.onclick = () => {
            Voice.unlock();
            if (cur !== name) choose(kind, lang, name);
            preview(kind, name, st);
          };
        }
        host.appendChild(row);
      });
    }
    function render(st) {
      if (!st || !st.voices) return;
      fillList($("geminiVoiceList"), "gemini", st.voices.gemini_tts_voices, st);
      fillList($("chirpVoiceList"), "chirp", st.voices.chirp_speakers, st);
      updateChirpRemainingHint(st.voices);
      syncVoiceEngineOpts();
    }
    return { render, stopAll, previewStyle };
  })();

  // ---- 設定の「その場で試す」カード ----
  const TryLab = (() => {
    let ctrl = null;
    let audioEl = null;
    let activeId = null;
    let gen = 0;
    const BTN_PLAY = "▶ 試す";
    const BTN_STOP = "■ 停止";

    function sampleGuest(st) {
      const lang = ($("tryLabLang") && $("tryLabLang").value) || "ja";
      const map = (st && st.freetalk && st.freetalk.try_sample_guest)
        || (st && st.voices && st.voices.compare_lines)
        || {
          ja: "ちがうよ。努力してないわけじゃなくて、全力じゃないだけ。",
          en: "Not that I don't try — I just don't go all-out every time.",
          ko: "노력 안 하는 게 아니라, 전력은 아닐 뿐이에요.",
        };
      return { lang, text: map[lang] || map.ja };
    }
    function voiceSample(st) {
      const lang = ($("tryLabLang") && $("tryLabLang").value) || "ja";
      const lines = (st && st.voices && st.voices.compare_lines) || {
        ja: "きょうはティーテンダーの時間です。短い意見を、ひとつ聞かせてください。",
        en: "This is Tea Tender. Tell me one short thought of yours.",
        ko: "오늘은 티텐더 시간이에요. 짧은 생각 하나만 들려주세요.",
      };
      return { lang, text: lines[lang] || lines.ja };
    }
    function resetButtons() {
      document.querySelectorAll(".try-card[data-try-id]").forEach((card) => {
        const btn = card.querySelector("[data-try-btn]");
        if (btn && !btn.disabled) btn.textContent = BTN_PLAY;
      });
      activeId = null;
    }
    function hardStopAudio() {
      Voice.stop();
      if (audioEl) {
        try { audioEl.onended = null; audioEl.onerror = null; audioEl.pause(); audioEl.currentTime = 0; } catch (_) {}
        try { if (audioEl.src && audioEl.src.startsWith("blob:")) URL.revokeObjectURL(audioEl.src); } catch (_) {}
        audioEl = null;
      }
      if (window.speechSynthesis) try { speechSynthesis.cancel(); } catch (_) {}
    }
    function stopAll(opts) {
      gen += 1;
      if (ctrl) { try { ctrl.abort(); } catch (_) {} ctrl = null; }
      hardStopAudio();
      resetButtons();
      if (!(opts && opts.skipVoicePick) && typeof VoicePick !== "undefined" && VoicePick.stopAll) {
        VoicePick.stopAll();
      }
      if (!(opts && opts.silent)) log("try_stop_all", {});
    }
    function sessionBlocks() {
      return !!(S.running && !S.ended);
    }
    function setCardBusy(id, busy) {
      const card = document.querySelector('.try-card[data-try-id="' + id + '"]');
      if (!card) return null;
      const btn = card.querySelector("[data-try-btn]");
      if (btn && !card.classList.contains("disabled")) btn.textContent = busy ? BTN_STOP : BTN_PLAY;
      return card;
    }
    async function playBrowser(text, lang, myGen, onFirst) {
      return new Promise((resolve) => {
        if (!window.speechSynthesis) {
          if (onFirst) onFirst();
          return resolve("done");
        }
        const u = new SpeechSynthesisUtterance(text);
        u.lang = STT[lang] || "ja-JP";
        const pref = LANG_VOICE_PREFIX[lang] || "ja";
        const vs = (speechSynthesis.getVoices() || []).filter((v) => (v.lang || "").toLowerCase().startsWith(pref));
        if (vs.length) u.voice = vs[0];
        u.rate = Math.max(0.7, Math.min(1.4, speakingRate()));
        u.pitch = Math.max(0.7, Math.min(1.4, (+cfg("pitch") || 100) / 100));
        let done = false;
        const finish = (st) => { if (done) return; done = true; resolve(st); };
        u.onstart = () => { if (myGen === gen && onFirst) onFirst(); };
        u.onend = () => finish("done");
        u.onerror = () => finish("done");
        try { speechSynthesis.speak(u); } catch (_) { finish("done"); }
      });
    }
    async function playServerVoice(voiceName, text, lang, signal, myGen, onFirst) {
      // Gemini TTS の試聴は有料キーがあるときだけ paid=1。無いときは無料キー（開発・テスト）のみ。
      let usePaid = voiceName === "chirp3_hd" ? "1" : "0";
      if (voiceName === "gemini_tts") {
        const gemOpt = ((S.status && S.status.voices && S.status.voices.options) || [])
          .find((o) => o && o.value === "gemini_tts");
        usePaid = (gemOpt && gemOpt.available_paid) ? "1" : "0";
        if (usePaid === "0" && !(gemOpt && gemOpt.available)) {
          throw new Error("Gemini TTS のキーが未設定です（開発・テストは無料キー、本番は有料キー）");
        }
      }
      const q = new URLSearchParams({
        voice: voiceName, text, lang,
        paid: usePaid,
        rate: String(ttsSpeakingRate(voiceName)),
      });
      let tv = "";
      if (voiceName === "gemini_tts") {
        const sid = LS("gemini_style_" + lang, "") || (S.status && S.status.voices && S.status.voices.default_speaking_style) || "dandy_algieba";
        tv = (sid === "dandy_algieba") ? "Algieba" : (LS("gemini_voice_" + lang, "") || "");
        q.set("tts_style", sid || "none");
      } else if (voiceName === "chirp3_hd") {
        tv = LS("chirp_voice_" + lang, "") || "Algieba";
      }
      if (tv) q.set("tts_voice", tv);
      const res = await fetch("/api/tts?" + q.toString(), { signal });
      if (!res.ok) throw new Error("TTS " + res.status);
      const blob = await res.blob();
      if (myGen !== gen) return "cut";
      const url = URL.createObjectURL(blob);
      return await new Promise((resolve) => {
        const a = new Audio(url);
        audioEl = a;
        let done = false;
        const finish = (st) => {
          if (done) return; done = true;
          try { URL.revokeObjectURL(url); } catch (_) {}
          if (audioEl === a) audioEl = null;
          resolve(st);
        };
        a.onplay = () => { if (myGen === gen && onFirst) onFirst(); };
        a.onended = () => finish("done");
        a.onerror = () => finish("err");
        a.play().catch(() => finish("err"));
      });
    }
    async function speakLine(voiceName, text, lang, myGen, onFirst) {
      if (voiceName === "browser" || voiceName === "aida") {
        return playBrowser(text, lang, myGen, onFirst);
      }
      return playServerVoice(voiceName, text, lang, ctrl && ctrl.signal, myGen, onFirst);
    }
    function selectedSpeakVoice() {
      return ($("setVoice") && $("setVoice").value)
        || ($("ttsFree") && $("ttsFree").value)
        || cfg("tts_free") || cfg("voice") || DEF_TTS_FREE || "browser";
    }
    async function runLlmCard(id, llm, st) {
      if (sessionBlocks()) {
        add("sys", "番組中は試せません");
        return;
      }
      if (activeId === id) { stopAll(); return; }
      stopAll({ silent: true });
      const myGen = gen;
      ctrl = new AbortController();
      activeId = id;
      const card = setCardBusy(id, true);
      if (!card) return;
      const replyEl = card.querySelector("[data-try-reply]");
      const timeEl = card.querySelector("[data-try-timing]");
      if (replyEl) replyEl.textContent = "生成中…";
      if (timeEl) timeEl.textContent = "";
      const { lang, text: guest } = sampleGuest(st);
      const t0 = Date.now();
      let firstMs = null;
      try {
        const j = await api("/api/freetalk/llm_try", { llm, lang, guest }, { signal: ctrl && ctrl.signal });
        if (myGen !== gen) return;
        if (j.usage) renderQuota(j.usage);
        const r = j.result || {};
        if (!r.ok) {
          if (replyEl) replyEl.textContent = "失敗：" + (r.error || "unknown");
          return;
        }
        if (replyEl) replyEl.textContent = r.text || "";
        const voiceName = selectedSpeakVoice();
        await speakLine(voiceName, r.text || "", lang, myGen, () => {
          firstMs = Date.now() - t0;
          if (timeEl) timeEl.textContent = "最初の音まで " + firstMs + "ms（声: " + voiceName + "）"
            + (r.latency_ms != null ? " ／ LLM " + r.latency_ms + "ms" : "");
        });
        if (myGen === gen && firstMs == null && timeEl) {
          timeEl.textContent = "LLM " + (r.latency_ms != null ? r.latency_ms + "ms" : "—") + "（音声なし）";
        }
      } catch (e) {
        if (myGen !== gen) return;
        if (e && e.name === "AbortError") return;
        if (replyEl) replyEl.textContent = "エラー：" + (e.message || e);
      } finally {
        if (myGen === gen) {
          setCardBusy(id, false);
          activeId = null;
          ctrl = null;
        }
      }
    }
    async function runVoiceCard(id, voiceName, st) {
      if (sessionBlocks()) {
        add("sys", "番組中は試せません");
        return;
      }
      if (activeId === id) { stopAll(); return; }
      stopAll({ silent: true });
      const myGen = gen;
      ctrl = new AbortController();
      activeId = id;
      const card = setCardBusy(id, true);
      if (!card) return;
      const timeEl = card.querySelector("[data-try-timing]");
      const replyEl = card.querySelector("[data-try-reply]");
      const { lang, text } = voiceSample(st);
      if (replyEl) replyEl.textContent = text;
      if (timeEl) timeEl.textContent = "再生中…";
      const t0 = Date.now();
      try {
        await speakLine(voiceName, text, lang, myGen, () => {
          if (timeEl) timeEl.textContent = "最初の音まで " + (Date.now() - t0) + "ms";
        });
      } catch (e) {
        if (myGen !== gen) return;
        if (e && e.name === "AbortError") return;
        if (timeEl) timeEl.textContent = "エラー：" + (e.message || e);
      } finally {
        if (myGen === gen) {
          setCardBusy(id, false);
          activeId = null;
          ctrl = null;
        }
      }
    }
    function render(st) {
      const llmHost = $("llmTryCards");
      const voiceHost = $("voiceTryCards");
      if (!llmHost || !voiceHost) return;
      const guest = sampleGuest(st);
      if ($("tryLabGuestHint")) {
        $("tryLabGuestHint").textContent = "ゲストの固定文（" + guest.lang + "）：" + guest.text;
      }
      if ($("tryLabLang") && !$("tryLabLang").dataset.bound) {
        $("tryLabLang").dataset.bound = "1";
        $("tryLabLang").value = cfg("lang") || "ja";
        $("tryLabLang").addEventListener("change", () => render(S.status || st));
      }
      if ($("tryStopAll") && !$("tryStopAll").dataset.bound) {
        $("tryStopAll").dataset.bound = "1";
        $("tryStopAll").onclick = () => { Voice.unlock(); stopAll(); };
      }

      const llmOpts = ((st.llm && st.llm.options) || []).filter((o) => o.value !== "xai");
      llmHost.innerHTML = "";
      llmOpts.forEach((o) => {
        const id = "llm:" + o.value;
        const card = document.createElement("article");
        card.className = "try-card" + (o.available === false ? " disabled" : "");
        card.dataset.tryId = id;
        const badge = o.paid ? "有料" : "無料";
        const avail = o.available === false
          ? ("利用不可：" + (o.note || o.cost || "キー未設定"))
          : (o.note || o.cost || "利用可");
        const costLine = o.paid
          ? ("試し1回の目安：" + (o.value === "openai" ? "公式トークン単価あり・円換算は未確認" : "未確認"))
          : "試し1回の目安：0円";
        card.innerHTML =
          '<div class="try-card-head"><span class="try-card-name"></span><span class="try-badge ' + (o.paid ? "paid" : "free") + '">' + badge + "</span></div>"
          + '<p class="try-card-meta"></p>'
          + '<p class="try-card-meta cost"></p>'
          + '<p class="try-card-reply" data-try-reply></p>'
          + '<p class="try-card-timing" data-try-timing></p>'
          + '<div class="try-card-actions"><button type="button" data-try-btn>' + BTN_PLAY + "</button></div>";
        card.querySelector(".try-card-name").textContent = o.label || o.value;
        card.querySelector(".try-card-meta").textContent = avail;
        card.querySelector(".try-card-meta.cost").textContent = costLine;
        const btn = card.querySelector("[data-try-btn]");
        if (o.available === false) {
          btn.disabled = true;
          btn.textContent = "試せません";
        } else {
          btn.onclick = () => { Voice.unlock(); runLlmCard(id, o.value, st); };
        }
        llmHost.appendChild(card);
      });

      const voiceOrder = ["browser", "aida", "gemini_tts", "chirp3_hd"];
      const voiceOpts = (st.voices && st.voices.options) || [];
      voiceHost.innerHTML = "";
      voiceOrder.forEach((val) => {
        const o = voiceOpts.find((x) => x.value === val);
        if (!o) return;
        const id = "voice:" + val;
        const card = document.createElement("article");
        card.className = "try-card" + (o.available === false ? " disabled" : "");
        card.dataset.tryId = id;
        const paid = !!o.paid || val === "chirp3_hd";
        const badge = paid ? "有料" : "無料";
        const avail = o.available === false
          ? ("利用不可：" + (o.hint || "キー未設定"))
          : (o.hint || "利用可");
        const costLine = paid
          ? ("試し1回の目安：" + (val === "chirp3_hd" ? "未確認" : "未確認"))
          : "試し1回の目安：0円";
        card.innerHTML =
          '<div class="try-card-head"><span class="try-card-name"></span><span class="try-badge ' + (paid ? "paid" : "free") + '">' + badge + "</span></div>"
          + '<p class="try-card-meta"></p>'
          + '<p class="try-card-meta cost"></p>'
          + '<p class="try-card-reply" data-try-reply></p>'
          + '<p class="try-card-timing" data-try-timing></p>'
          + '<div class="try-card-actions"><button type="button" data-try-btn>' + BTN_PLAY + "</button></div>";
        card.querySelector(".try-card-name").textContent = o.label || val;
        card.querySelector(".try-card-meta").textContent = avail;
        card.querySelector(".try-card-meta.cost").textContent = costLine;
        const btn = card.querySelector("[data-try-btn]");
        if (o.available === false) {
          btn.disabled = true;
          btn.textContent = "試せません";
        } else {
          btn.onclick = () => { Voice.unlock(); runVoiceCard(id, val, st); };
        }
        voiceHost.appendChild(card);
      });
    }
    return { render, stopAll, sessionBlocks };
  })();

  // gear
  $("gear").onclick = () => {
    const open = $("settings").classList.toggle("hidden");
    $("gear").setAttribute("aria-expanded", open ? "false" : "true");
  };

  function syncTalkBtnMode() {
    const btn = $("talkBtn");
    if (!btn) return;
    const ptt = pushToTalkOn();
    btn.classList.toggle("ptt", ptt);
    btn.title = ptt
      ? "押している間だけ話す（離すと確定）"
      : "AIの発話中は割り込み、待ち中は話しかけ";
    btn.textContent = ptt ? "🎙 押して話す" : "🎙 話す";
  }
  function wireTalkButton() {
    const btn = $("talkBtn");
    if (!btn || btn.dataset.wired) return;
    btn.dataset.wired = "1";
    let holding = false;
    const begin = (ev) => {
      if (pushToTalkOn()) {
        if (ev && ev.cancelable) ev.preventDefault();
        if (holding) return;
        holding = true;
        Voice.unlock();
        Mic.warmUp();
        if (Voice.speaking()) onSpeechStart("button");
        Mic.pushStart();
        return;
      }
      if (S.state === "listening") Mic.pushEnd();
      else {
        Voice.unlock();
        Mic.warmUp();
        if (Voice.speaking()) onSpeechStart("button");
        Mic.pushStart();
      }
    };
    const end = (ev) => {
      if (!pushToTalkOn()) return;
      if (ev && ev.cancelable) ev.preventDefault();
      if (!holding) return;
      holding = false;
      Mic.pushEnd();
    };
    btn.addEventListener("click", (ev) => {
      if (pushToTalkOn()) { ev.preventDefault(); return; }
      begin(ev);
    });
    btn.addEventListener("pointerdown", (ev) => {
      if (!pushToTalkOn()) return;
      if (ev.button != null && ev.button !== 0) return;
      begin(ev);
    });
    btn.addEventListener("pointerup", end);
    btn.addEventListener("pointercancel", end);
    btn.addEventListener("pointerleave", (ev) => { if (holding && pushToTalkOn()) end(ev); });
  }
  $("startBtn").onclick = () => { Voice.unlock(); Mic.primeFromGesture(); start(); };
  $("newBtn").onclick = reset;
  wireTalkButton();
  syncTalkBtnMode();
  if ($("humBtn")) {
    $("humBtn").onclick = () => { Voice.unlock(); playManualHum(); };
  }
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
  if ($("lotteryRedrawBtn")) {
    $("lotteryRedrawBtn").onclick = async () => {
      if (!S.running || S.ended || !S.sid || !S.lotteryEnabled) return;
      if (aiSpeakingGate() || Voice.speaking() || guestMicBusy()) {
        add("sys", "発話中はくじを引けません");
        log("lottery_redraw_skipped", { reason: "busy" });
        return;
      }
      try {
        const r = await api("/api/freetalk/lottery_redraw", { session_id: S.sid });
        S.queued = S.queued || [];
        S.queued.push(r);
        S.cutPending = false;
        userTurnBgm(false);
        setState("speaking");
        wake();
        add("sys", "もう一回引きます…");
      } catch (e) {
        add("sys", "くじエラー：" + e.message);
      }
    };
  }
  if ($("sessionPaid")) {
    $("sessionPaid").onchange = async () => {
      if (!S.running || S.ended || !S.sid) return;
      const paid = !!$("sessionPaid").checked;
      // 本番（live）セッション中の「ガチ」解除は拒否（履歴を無料キーへ渡さない）
      const liveNow = S.keyLane === "live" || S.costMode === "gachi" || (S.costMode === "auto" && S.paid);
      if (!paid && liveNow) {
        $("sessionPaid").checked = true;
        add("sys", "本番で始めた番組は無料に切り替えられません。終了してから開発・テストで新規開始してください。");
        return;
      }
      const costMode = paid ? "gachi" : "free";
      try {
        const info = await api("/api/freetalk/paid", {
          session_id: S.sid,
          cost_mode: costMode,
          llm_free: ($("llmFree") && $("llmFree").value) || cfg("llm_free"),
          llm_paid: ($("llmPaid") && $("llmPaid").value) || cfg("llm_paid"),
          tts_free: ($("setVoice") && $("setVoice").value) || ($("ttsFree") && $("ttsFree").value) || cfg("tts_free"),
          tts_paid: ($("ttsPaid") && $("ttsPaid").value) || cfg("tts_paid"),
        });
        S.costMode = info.cost_mode || costMode;
        if (info.key_lane) S.keyLane = info.key_lane;
        S.paid = !!info.paid;
        S.tts = info.tts || S.tts;
        S.paidNotice = info.paid_notice || "";
        setLS("cost_mode", S.costMode);
        if ($("setupCostMode")) $("setupCostMode").value = S.costMode;
        if ($("setCostMode")) $("setCostMode").value = S.costMode;
        syncPaidUi();
        if (info.usage) renderQuota(info.usage);
        (info.switch_notices || []).forEach((m) => add("sys", m));
        add("sys", paid ? "ガチ（有料）に切替" : "無料のみに切替");
      } catch (e) {
        $("sessionPaid").checked = S.costMode === "gachi" || S.paid;
        add("sys", "切替エラー：" + e.message);
      }
    };
  }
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
    refreshMonthNotion().then(() => refreshQuota());
  }).catch((e) => { $("setupErr").textContent = "サーバーに接続できません：" + e.message; });

  window.addEventListener("pagehide", () => {
    if (S.sid && S.running && !S.ended) {
      snapshotSpeechDebugForPhone();
      flushUsageLog("番組終了", "pagehide");
    }
  });
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "hidden" && S.sid && S.running && !S.ended) {
      flushUsageLog("途中経過", "visibility");
    }
  });

  window.__tt = {
    S, Voice, Mic, Mixer, onUserText, onSpeechStart, redoGuestUtterance,
    pickBestSttAlt, scoreSttAlt, contextHintText, tokenizeHint,
    speakingRate, tempoId, isTooShortUtterance, utteranceDebounceMs,
    extractHostChoiceOptions, isChoiceOptionUtterance, timeline, postTtsGuardMs,
    get invalidateInFlightReply() { return replyHooks.invalidateInFlightReply; },
    set invalidateInFlightReply(fn) {
      if (typeof fn === "function") replyHooks.invalidateInFlightReply = fn;
    },
    nextUtteranceId, enqueueUtterance, flushVoiceUtterance,
    showListeningCue, setListeningIndicator, aiSpeakingGate, voiceGateBlocksFreshSpeech,
    isIOSLike, defaultSttEngine, sttEngineChoice, listeningUsesAppCapture, deviceSttOwnsMic,
    TEMPO_RATES, UTTERANCE_DEBOUNCE_MS, UTTERANCE_DEBOUNCE_SHORT_MS,
    LIVE_SEGMENT_SILENCE_MS, AI_SPEAK_GATE_START_MS, AI_SPEAK_GATE_END_MS,
    AI_SPEAK_GATE_END_OPENING_MS, ECHO_COMPARE_LIMIT, PARTIAL_ECHO_MAX_LEN,
    PARTIAL_ECHO_MIN_LEN, LOOP_IDLE_MS, SHORT_ACK_WORDS,
    events: () => S.events, timelineLog: () => (S.timelineLog || []).slice(),
    state: () => S.state, unlock: () => Voice.unlock(),
  };
})();
