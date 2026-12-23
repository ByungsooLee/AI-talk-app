/* Gemini Transcribe Live 1 クライアント（一時トークン＋WebSocket・16kHz PCM）。
   公式: live-api/live-transcribe / ephemeral-tokens
   未検証: 一部メッセージフィールド名はドキュメントに依拠。
   接続失敗時は Web Speech へ黙ってフォールバックしない（呼び出し側が表示付きで失敗させる）。 */
(() => {
  const TARGET_SR = 16000;
  const SESSION_ROTATE_MS = 8 * 60 * 1000;
  const SESSION_HARD_MS = 10 * 60 * 1000;

  function floatTo16BitPCM(float32) {
    const out = new Int16Array(float32.length);
    for (let i = 0; i < float32.length; i++) {
      let s = Math.max(-1, Math.min(1, float32[i]));
      out[i] = s < 0 ? s * 0x8000 : s * 0x7fff;
    }
    return out;
  }

  function downsample(float32, fromSr, toSr) {
    if (fromSr === toSr) return float32;
    const ratio = fromSr / toSr;
    const n = Math.floor(float32.length / ratio);
    const out = new Float32Array(n);
    for (let i = 0; i < n; i++) {
      const idx = Math.floor(i * ratio);
      out[i] = float32[idx] || 0;
    }
    return out;
  }

  function b64FromInt16(int16) {
    const bytes = new Uint8Array(int16.buffer, int16.byteOffset, int16.byteLength);
    let bin = "";
    const chunk = 0x8000;
    for (let i = 0; i < bytes.length; i += chunk) {
      bin += String.fromCharCode.apply(null, bytes.subarray(i, i + chunk));
    }
    return btoa(bin);
  }

  function LiveStt(opts) {
    const api = opts && opts.api;
    const log = (opts && opts.log) || (() => {});
    const onInterim = (opts && opts.onInterim) || (() => {});
    const onFinal = (opts && opts.onFinal) || (() => {});
    const onError = (opts && opts.onError) || (() => {});
    let ws = null;
    let want = false;
    let sessionStartedAt = 0;
    let sending = false;
    let lastFinal = "";
    let lastFinalAt = 0;
    let vocab = [];
    let lang = "ja";
    let rotateTimer = 0;

    async function mint() {
      const body = { lang, vocabulary: vocab };
      if (opts && opts.sessionId) body.session_id = opts.sessionId;
      const res = await fetch("/api/stt/token", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      const j = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(j.error || ("http_" + res.status));
      if (!j.token || !j.ws_url) throw new Error("bad_token");
      return j;
    }

    function clearRotate() {
      if (rotateTimer) { clearTimeout(rotateTimer); rotateTimer = 0; }
    }

    function scheduleRotate() {
      clearRotate();
      rotateTimer = setTimeout(() => {
        if (!want) return;
        log("live_rotate", { age_ms: Date.now() - sessionStartedAt });
        closeWs();
        open().catch((e) => onError(String(e && e.message || e)));
      }, SESSION_ROTATE_MS);
    }

    function closeWs() {
      clearRotate();
      sending = false;
      if (ws) {
        try { ws.close(); } catch (_) {}
        ws = null;
      }
    }

    async function open() {
      closeWs();
      const tok = await mint();
      sessionStartedAt = Date.now();
      return new Promise((resolve, reject) => {
        let settled = false;
        try {
          ws = new WebSocket(tok.ws_url);
        } catch (e) {
          reject(e);
          return;
        }
        ws.binaryType = "arraybuffer";
        const fail = (err) => {
          if (settled) return;
          settled = true;
          closeWs();
          reject(err instanceof Error ? err : new Error(String(err)));
        };
        ws.onopen = () => {
          // Constrained 接続ではトークン側に config がある想定。空の setup を送る（未検証）。
          try {
            ws.send(JSON.stringify({ setup: {} }));
          } catch (_) {}
          scheduleRotate();
          if (!settled) { settled = true; resolve(tok); }
          log("live_open", { model: tok.model, lang: tok.lang });
        };
        ws.onerror = () => fail(new Error("ws_error"));
        ws.onclose = (ev) => {
          log("live_close", { code: ev.code, reason: (ev.reason || "").slice(0, 80) });
          ws = null;
          if (want && Date.now() - sessionStartedAt < SESSION_HARD_MS) {
            // 予期せぬ切断 → 呼び出し側がフォールバック判断
            onError("ws_closed");
          }
        };
        ws.onmessage = (ev) => {
          let msg = null;
          try {
            msg = typeof ev.data === "string" ? JSON.parse(ev.data) : JSON.parse(new TextDecoder().decode(ev.data));
          } catch (_) { return; }
          handleMsg(msg);
        };
      });
    }

    function handleMsg(msg) {
      if (!msg || typeof msg !== "object") return;
      // 想定パス（ドキュメント準拠・一部未検証）
      const sc = msg.serverContent || msg.server_content || {};
      const inputTx = sc.inputTranscription || sc.input_transcription || msg.inputTranscription || {};
      const text = (inputTx.text || inputTx.transcript || "").trim();
      if (!text) return;
      const finished = !!(inputTx.finished || inputTx.isFinal || inputTx.is_final || sc.turnComplete || sc.turn_complete);
      if (finished) {
        // 二重送信防止
        if (text === lastFinal && (Date.now() - lastFinalAt) < 2500) return;
        lastFinal = text;
        lastFinalAt = Date.now();
        onFinal(text, { engine: "gemini_live" });
      } else {
        onInterim(text, { engine: "gemini_live" });
      }
    }

    function sendPcmFloat32(float32, sampleRate) {
      if (!ws || ws.readyState !== 1 || !float32 || !float32.length) return;
      const ds = downsample(float32, sampleRate || TARGET_SR, TARGET_SR);
      const pcm = floatTo16BitPCM(ds);
      const b64 = b64FromInt16(pcm);
      try {
        ws.send(JSON.stringify({
          realtimeInput: {
            audio: {
              data: b64,
              mimeType: "audio/pcm;rate=16000",
            },
          },
        }));
      } catch (e) {
        onError(String(e && e.message || e));
      }
    }

    function activityStart() {
      sending = true;
      if (!ws || ws.readyState !== 1) return;
      try {
        ws.send(JSON.stringify({ realtimeInput: { activityStart: {} } }));
      } catch (_) {}
    }

    function activityEnd() {
      sending = false;
      if (!ws || ws.readyState !== 1) return;
      try {
        ws.send(JSON.stringify({ realtimeInput: { activityEnd: {} } }));
      } catch (_) {}
    }

    async function start(cfg) {
      want = true;
      lang = (cfg && cfg.lang) || "ja";
      vocab = (cfg && cfg.vocabulary) || [];
      try {
        await open();
        return true;
      } catch (e) {
        want = false;
        onError(String(e && e.message || e));
        return false;
      }
    }

    function stop() {
      want = false;
      activityEnd();
      closeWs();
    }

    function setVocabulary(list) {
      vocab = list || [];
    }

    return {
      start, stop, sendPcmFloat32, activityStart, activityEnd, setVocabulary,
      get active() { return !!(ws && ws.readyState === 1); },
      get sending() { return sending; },
      get ageMs() { return sessionStartedAt ? Date.now() - sessionStartedAt : 0; },
    };
  }

  window.TTLiveStt = { LiveStt, TARGET_SR, SESSION_ROTATE_MS };
})();
