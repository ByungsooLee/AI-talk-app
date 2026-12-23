"""Browser STT/TTS guards: Fake SpeechRecognition + timers (Playwright).

Exercises the real recognition → acceptance path (not hand-written timeline logs).
Does NOT shorten or disable the post-TTS guard.
"""
from __future__ import annotations

import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

try:
    from playwright.sync_api import sync_playwright
except ImportError:  # pragma: no cover
    sync_playwright = None

import app  # noqa: E402


FAKE_SR = r"""
(() => {
  const voices = [{ name: "Otoya", lang: "ja-JP", localService: true, default: true, voiceURI: "otoya" }];
  let cur = null, q = [], endTimer = null;
  function finish() {
    const u = cur; cur = null;
    if (endTimer) { clearTimeout(endTimer); endTimer = null; }
    if (u && typeof u.onend === "function") try { u.onend(); } catch (e) {}
    pump();
  }
  function pump() {
    if (cur || !q.length) return;
    const u = q.shift();
    cur = u;
    if (typeof u.onstart === "function") try { u.onstart(); } catch (e) {}
    const ms = Math.max(40, Math.min(180, String(u.text || "").length * 8));
    endTimer = setTimeout(finish, ms);
  }
  Object.defineProperty(window, "speechSynthesis", {
    value: {
      get speaking() { return !!cur; },
      getVoices() { return voices.slice(); },
      addEventListener(type, fn) { if (type === "voiceschanged") setTimeout(fn, 0); },
      removeEventListener() {},
      cancel() { q.length = 0; if (cur) finish(); },
      speak(u) { q.push(u); pump(); },
    },
    configurable: true, writable: true,
  });
  window.SpeechSynthesisUtterance = function (text) {
    this.text = text; this.lang = "ja-JP"; this.voice = null; this.rate = 1;
    this.onstart = null; this.onend = null; this.onerror = null;
  };

  let active = null;
  window.__FakeSR = function FakeSR() {
    this.onresult = null; this.onerror = null; this.onend = null; this.onspeechstart = null;
    this.lang = "ja-JP"; this.continuous = true; this.interimResults = true; this.maxAlternatives = 3;
    this.start = function () { active = this; window.__fakeSRActive = this; };
    this.stop = function () {
      if (active === this) { active = null; window.__fakeSRActive = null; }
      if (typeof this.onend === "function") this.onend();
    };
    // 実ブラウザ同様、abort 後の onend は非同期で届くことがある
    this.abort = function () {
      const self = this;
      if (active === self) { active = null; window.__fakeSRActive = null; }
      setTimeout(() => {
        if (typeof self.onend === "function") self.onend();
      }, 0);
    };
  };
  window.SpeechRecognition = window.__FakeSR;
  window.webkitSpeechRecognition = window.__FakeSR;

  window.__emitSR = (text, opts) => {
    opts = opts || {};
    const rec = window.__fakeSRActive || active;
    if (!rec || !rec.onresult) return { ok: false, why: "no_rec" };
    if (opts.speechstart !== false && typeof rec.onspeechstart === "function") {
      try { rec.onspeechstart(); } catch (e) {}
    }
    const alt = { transcript: text, confidence: opts.confidence != null ? opts.confidence : 0.9 };
    const result = [alt];
    result.isFinal = opts.final !== false;
    result.length = 1;
    const results = [result];
    results.length = 1;
    rec.onresult({ resultIndex: 0, results });
    return { ok: true };
  };

  window.__waitRec = async (ms) => {
    const until = Date.now() + (ms || 500);
    while (Date.now() < until) {
      if (window.__fakeSRActive && window.__fakeSRActive.onresult) return true;
      await new Promise(r => setTimeout(r, 10));
    }
    return !!(window.__fakeSRActive && window.__fakeSRActive.onresult);
  };

  window.__pendingTexts = () => (window.__tt.S.pending || []).map(p =>
    typeof p === "string" ? p : (p && p.text) || ""
  );
})();
"""


@unittest.skipUnless(sync_playwright is not None, "playwright がありません")
class BrowserSttHarnessTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.state = app.AppState(llm="mock")
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), app.make_handler(cls.state, passcode=""))
        cls.port = cls.httpd.server_address[1]
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = f"http://127.0.0.1:{cls.port}"

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()

    def _boot(self, page):
        page.add_init_script(FAKE_SR)
        page.goto(f"{self.base}/play", wait_until="domcontentloaded")
        page.wait_for_function("() => window.__tt && window.__tt.Mic && window.__tt.Voice")
        page.evaluate(
            """async () => {
              window.__tt.S.running = true;
              window.__tt.S.ended = false;
              window.__tt.S.paused = false;
              window.__tt.S.lang = 'ja';
              window.__tt.S.state = 'talking';
              window.__tt.S.sid = 'harness';
              window.__tt.S.curSpeech = '';
              window.__tt.S.recentSpeech = [];
              window.__tt.S.aiSpeakUntil = 0;
              window.__tt.S.aiSpeakEndedAt = 0;
              window.__tt.S.pending = [];
              window.__tt.S.timelineLog = [];
              window.__tt.S.utteranceBuf = '';
              window.__tt.S.utteranceTimer = 0;
              window.__tt.S.lastSentUtterance = '';
              // ポスト TTS ガードは既定のまま（短縮・無効化しない）
              try { localStorage.removeItem('ttp_post_tts_guard_ms'); } catch (e) {}
              // warmUp / startRec 完了前に waitRec すると未初期化の認識に乗る
              await window.__tt.Mic.start();
              await window.__waitRec(800);
            }"""
        )

    def test_contract_markers_in_play_js(self):
        js = (ROOT / "static" / "play.js").read_text(encoding="utf-8")
        for needle in (
            "pauseForTts", "resumeAfterTts", "captured_during_tts", "postTtsGuardMs",
            "utterance_id", "listeningIndicator", "timeline(", "SHORT_ACK_WORDS",
            "AI_SPEAK_GATE_END_MS = 900", "AI_SPEAK_GATE_END_OPENING_MS = 1200",
            "加点も減点もしない", "freshSpeechAfterTts", "voiceGateBlocksFreshSpeech",
            "ensureSegmentForResult", "clearSegmentMeta", "rec_start_fail",
            "segment_reset", "speechstart",
            'timeline("rec_start_skip"',
            "if (rec !== thisRec) return;",
            # 使い捨て SpeechRecognition の start/abort は本認識と競合するため使わない
            "使い捨ての SpeechRecognition は起動しない",
        ):
            self.assertIn(needle, js)
        # TTS 中は startRec を止める（pausedForTts 分岐は early-return + timeline）
        self.assertIn("pausedForTts", js)
        self.assertIn('why: "pausedForTts"', js)
        self.assertNotIn("w.interimResults = false", js)
        self.assertNotIn("conf - Math.min(0.36, penalty)", js)
        self.assertNotIn("__testDisableDiscard", js)
        self.assertNotIn("__testDisableCancel", js)
        self.assertNotIn("__testDisableRestartAfterTts", js)
        # S.state === "speaking" を duringTts 判定に使わない（終了後の張り付き毒化を防ぐ）
        self.assertNotRegex(
            js,
            r"duringTts:\s*!!\(\s*pausedForTts\s*\|\|\s*Voice\.speaking\(\)\s*\|\|\s*S\.state\s*===\s*[\"']speaking[\"']",
        )
        html = (ROOT / "static" / "play.html").read_text(encoding="utf-8")
        self.assertIn('id="setPostTtsGuardMs"', html)

    def test_guard_constant_is_900(self):
        js = (ROOT / "static" / "play.js").read_text(encoding="utf-8")
        self.assertRegex(js, r"AI_SPEAK_GATE_END_MS\s*=\s*900\b")
        self.assertNotRegex(js, r"AI_SPEAK_GATE_END_MS\s*=\s*(?!900\b)\d+")

    def test_host_overlap_scoring_no_boost_no_penalty(self):
        """ホスト語ブースト／減点が戻ったら fail。"""
        js = (ROOT / "static" / "play.js").read_text(encoding="utf-8")
        self.assertIn("加点も減点もしない", js)
        self.assertNotIn("conf - Math.min(0.36, penalty)", js)
        self.assertNotIn("hostBoost", js)
        with sync_playwright() as p:
            page = p.chromium.launch(headless=True).new_page()
            try:
                self._boot(page)
                picked = page.evaluate(
                    """() => window.__tt.pickBestSttAlt([
                      {transcript:'ストーブの音', confidence:0.80},
                      {transcript:'カフェラテ', confidence:0.78},
                    ], 'ストーブの音、聞こえますか？')"""
                )
                self.assertEqual(picked, "ストーブの音")
                # 同点近傍でもホスト語減点がないこと（confidence のみ）
                scores = page.evaluate(
                    """() => [
                      window.__tt.scoreSttAlt('ストーブの音', 0.80, 'ストーブの音、聞こえますか？'),
                      window.__tt.scoreSttAlt('カフェラテ', 0.80, 'ストーブの音、聞こえますか？'),
                    ]"""
                )
                self.assertEqual(scores[0], scores[1])
            finally:
                page.context.close()

    def test_short_ack_and_choice_not_too_short(self):
        with sync_playwright() as p:
            page = p.chromium.launch(headless=True).new_page()
            try:
                self._boot(page)
                page.evaluate("() => { window.__tt.S.curSpeech = '同じ、それとも違う感じですか？'; }")
                self.assertFalse(page.evaluate("() => window.__tt.isTooShortUtterance('네')"))
                self.assertFalse(page.evaluate("() => window.__tt.isTooShortUtterance('同じ')"))
                self.assertTrue(page.evaluate("() => window.__tt.isTooShortUtterance('ｚ')"))
            finally:
                page.context.close()

    def test_answer_delays_after_tts_accepted(self):
        """0/200/600/1000ms — ガードを無効化せず、TTS 後の新発話は通る。"""
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            page = browser.new_page()
            try:
                self._boot(page)
                page.evaluate(
                    """async () => {
                      const delays = [0, 200, 600, 1000];
                      window.__delayAccepted = [];
                      for (const ms of delays) {
                        window.__tt.S.pending = [];
                        window.__tt.S.utteranceBuf = '';
                        window.__tt.S.lastSentUtterance = '';
                        window.__tt.S.state = 'talking';
                        window.__tt.Mic.pauseForTts('delay_tts');
                        await new Promise(r => setTimeout(r, 20));
                        window.__tt.Mic.resumeAfterTts('delay_end');
                        await window.__waitRec(800);
                        if (!window.__fakeSRActive) window.__tt.Mic.start();
                        await window.__waitRec(800);
                        window.__tt.S.state = 'talking';
                        // ガードは残したまま。新しい speechstart で通す。
                        await new Promise(r => setTimeout(r, Math.max(0, ms)));
                        const label = 'あるよ_' + ms;
                        const em = window.__emitSR(label, { final: true, speechstart: true });
                        if (window.__tt.S.utteranceTimer) {
                          clearTimeout(window.__tt.S.utteranceTimer);
                        }
                        window.__tt.flushVoiceUtterance();
                        window.__delayAccepted.push({
                          ms, em,
                          pending: window.__pendingTexts(),
                          gate: window.__tt.aiSpeakingGate(),
                          fresh: window.__tt.Mic.freshSpeechAfterTts(),
                          buf: window.__tt.S.utteranceBuf,
                        });
                      }
                    }"""
                )
                page.wait_for_timeout(12000)
                rows = page.evaluate("() => window.__delayAccepted")
                self.assertEqual(len(rows), 4, rows)
                for row in rows:
                    self.assertTrue(row.get("em", {}).get("ok"), row)
                    blob = " ".join(row.get("pending") or [])
                    self.assertIn("あるよ_" + str(row["ms"]), blob, row)
            finally:
                browser.close()

    def test_during_tts_final_discarded_even_if_late(self):
        """TTS 中に開いた区間の結果は捨てる。再開後の新認識へ遅延 final を流す旧モデルは廃止。

        遅延エコー防衛は (1) pause 時 abort + stale myGen (2) ポストTTSゲート
        (3) isEcho。resume 後に speechstart なしで届く実発話は通す（別テスト）。
        """
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            page = browser.new_page()
            try:
                self._boot(page)
                page.evaluate(
                    """async () => {
                      window.__tt.S.pending = [];
                      window.__tt.S.utteranceBuf = '';
                      window.__tt.S.timelineLog = [];
                      await window.__waitRec(800);
                      window.__tt.S.state = 'speaking';
                      window.__tt.S.aiSpeakUntil = Date.now() + 5000;
                      // Voice.speaking 相当: pause 前に区間を duringTts で開く
                      window.__tt.Mic.pauseForTts('cap');
                      // pause 中は startRec しないので、手動で duringTts 区間を模す
                      window.__tt.Mic.noteSegmentOpen('speechstart');
                      const discardedDuring = window.__tt.Mic.shouldDiscardResult(
                        'final', 'ホストの質問のエコー漏れ'
                      );
                      window.__tt.Mic.resumeAfterTts('cap_end');
                      window.__tt.S.state = 'talking';
                      await window.__waitRec(800);
                      if (!window.__fakeSRActive) window.__tt.Mic.start();
                      await window.__waitRec(800);
                      window.__lateOut = {
                        discardedDuring,
                        metaAfterResume: JSON.parse(JSON.stringify(window.__tt.Mic.segmentMeta)),
                        resets: (window.__tt.timelineLog() || []).filter(
                          e => e.phase === 'segment_reset'
                        ),
                      };
                    }"""
                )
                page.wait_for_timeout(2000)
                out = page.evaluate("() => window.__lateOut")
                self.assertTrue(out["discardedDuring"], out)
                self.assertEqual(out["metaAfterResume"].get("gen"), 0, out)
                self.assertFalse(out["metaAfterResume"].get("duringTts"), out)
                self.assertTrue(out["resets"], out)
            finally:
                browser.close()

    def test_post_tts_final_without_speechstart_accepted(self):
        """TTS 後、speechstart が欠落しても新認識の final は通る（張り付き毒化の回帰）。"""
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            page = browser.new_page()
            try:
                self._boot(page)
                page.evaluate(
                    """async () => {
                      window.__tt.S.pending = [];
                      window.__tt.S.utteranceBuf = '';
                      window.__tt.S.lastSentUtterance = '';
                      window.__tt.S.timelineLog = [];
                      window.__tt.S.curSpeech = '今日の調子はどう？';
                      // 以前の発話区間が TTS 世代以下で残っている状況を再現
                      window.__tt.Mic.pauseForTts('poison');
                      window.__tt.Mic.noteSegmentOpen('speechstart');
                      window.__tt.Mic.resumeAfterTts('poison_end');
                      window.__tt.S.state = 'talking';
                      window.__tt.S.aiSpeakUntil = 0;
                      await window.__waitRec(800);
                      if (!window.__fakeSRActive) window.__tt.Mic.start();
                      await window.__waitRec(800);
                      const em = window.__emitSR('わりと元気です', {
                        final: true, speechstart: false, confidence: 0.93,
                      });
                      if (window.__tt.S.utteranceTimer) clearTimeout(window.__tt.S.utteranceTimer);
                      window.__tt.flushVoiceUtterance();
                      window.__noSsOut = {
                        em,
                        pending: window.__pendingTexts(),
                        meta: JSON.parse(JSON.stringify(window.__tt.Mic.segmentMeta)),
                        discardedTts: (window.__tt.timelineLog() || []).filter(
                          e => e.phase === 'discarded' && e.reason === 'captured_during_tts'
                        ),
                        segmentOpen: (window.__tt.timelineLog() || []).filter(
                          e => e.phase === 'segment_open'
                        ),
                      };
                    }"""
                )
                page.wait_for_timeout(2000)
                out = page.evaluate("() => window.__noSsOut")
                self.assertTrue(out["em"].get("ok"), out)
                self.assertTrue(any("わりと元気です" in t for t in (out["pending"] or [])), out)
                self.assertFalse(out["discardedTts"], out)
                self.assertFalse(out["meta"].get("duringTts"), out)
                self.assertTrue(out["segmentOpen"], out)
            finally:
                browser.close()

    def test_stale_rec_start_failure_clears_rec(self):
        """rec.start 失敗時に rec を残さない（以降の startRec 早期 return 防止）。"""
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            page = browser.new_page()
            try:
                self._boot(page)
                out = page.evaluate(
                    """async () => {
                      window.__tt.S.timelineLog = [];
                      const Orig = window.__FakeSR;
                      let blows = 0;
                      window.SpeechRecognition = window.webkitSpeechRecognition = function () {
                        const inst = new Orig();
                        const realStart = inst.start.bind(inst);
                        inst.start = function () {
                          if (blows < 1) {
                            blows += 1;
                            throw new Error('InvalidStateError: already started');
                          }
                          return realStart();
                        };
                        return inst;
                      };
                      window.__tt.Mic.pauseForTts('fail');
                      // 失敗→クリア→80ms 再試行で復帰
                      window.__tt.Mic.resumeAfterTts('fail_end');
                      const recovered = await window.__waitRec(1200);
                      const fails = (window.__tt.timelineLog() || []).filter(
                        e => e.phase === 'rec_start_fail'
                      );
                      return { recovered, fails: fails.length, blows };
                    }"""
                )
                self.assertGreaterEqual(out.get("blows") or 0, 1, out)
                self.assertGreaterEqual(out.get("fails") or 0, 1, out)
                self.assertTrue(out.get("recovered"), out)
            finally:
                browser.close()

    def test_speechstart_while_state_speaking_not_poison(self):
        """S.state が speaking のままでも Voice が止まっていれば duringTts にしない。"""
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            page = browser.new_page()
            try:
                self._boot(page)
                out = page.evaluate(
                    """async () => {
                      window.__tt.Mic.pauseForTts('x');
                      window.__tt.Mic.resumeAfterTts('y');
                      window.__tt.S.state = 'speaking'; // performChunk 後の残り
                      window.__tt.S.aiSpeakUntil = 0;
                      await window.__waitRec(800);
                      window.__emitSR('聞こえる？', { final: true, speechstart: true, confidence: 0.9 });
                      if (window.__tt.S.utteranceTimer) clearTimeout(window.__tt.S.utteranceTimer);
                      window.__tt.flushVoiceUtterance();
                      return {
                        meta: JSON.parse(JSON.stringify(window.__tt.Mic.segmentMeta)),
                        pending: window.__pendingTexts(),
                        discarded: (window.__tt.timelineLog() || []).filter(
                          e => e.reason === 'captured_during_tts'
                        ),
                      };
                    }"""
                )
                self.assertFalse(out["meta"].get("duringTts"), out)
                self.assertTrue(any("聞こえる？" in t for t in (out["pending"] or [])), out)
                self.assertFalse(out["discarded"], out)
            finally:
                browser.close()

    def test_mutation_disable_discard_accepts_during_tts(self):
        """テスト側で shouldDiscardResult を潰すと during-TTS が通る（本番フラグなし）。"""
        with sync_playwright() as p:
            page = p.chromium.launch(headless=True).new_page()
            try:
                self._boot(page)
                page.evaluate(
                    """async () => {
                      window.__tt.Mic.shouldDiscardResult = () => false;
                      window.__tt.S.pending = [];
                      window.__tt.S.utteranceBuf = '';
                      await window.__waitRec(800);
                      window.__tt.S.state = 'speaking';
                      window.__tt.S.aiSpeakUntil = Date.now() + 5000;
                      window.__emitSR('漏れが通る', { final: false, speechstart: true });
                      window.__tt.S.state = 'talking';
                      window.__tt.S.aiSpeakUntil = 0;
                      const em = window.__emitSR('漏れが通る', {
                        final: true, speechstart: false,
                      });
                      if (window.__tt.S.utteranceTimer) clearTimeout(window.__tt.S.utteranceTimer);
                      window.__tt.flushVoiceUtterance();
                      window.__mutOut = { em, pending: window.__pendingTexts() };
                    }"""
                )
                page.wait_for_timeout(800)
                out = page.evaluate("() => window.__mutOut")
                self.assertTrue(out["em"].get("ok"), out)
                self.assertTrue(any("漏れが通る" in t for t in (out["pending"] or [])), out)
            finally:
                page.context.close()

    def test_same_short_answer_two_questions_both_accepted(self):
        with sync_playwright() as p:
            page = p.chromium.launch(headless=True).new_page()
            try:
                self._boot(page)
                out = page.evaluate(
                    """() => {
                      window.__tt.S.pending = [];
                      window.__tt.S.curSpeech = '近いもの、ありますか？ それとも、特にないままですか？';
                      window.__tt.enqueueUtterance('同じ', 'voice');
                      const first = window.__pendingTexts().slice();
                      window.__tt.S.pending = [];
                      window.__tt.S.inFlightUtterance = false;
                      window.__tt.S.provisionalUntilPlay = null;
                      window.__tt.S.activeReplyId = null;
                      window.__tt.S.lastSentUtterance = '';
                      window.__tt.S.curSpeech = '温かいものと冷たいもの、どちらですか？';
                      window.__tt.enqueueUtterance('同じ', 'voice');
                      return { first, second: window.__pendingTexts().slice() };
                    }"""
                )
                self.assertTrue(out["first"] and out["second"], out)
                self.assertIn("同じ", out["first"][0])
                self.assertIn("同じ", out["second"][0])
            finally:
                page.context.close()

    def test_extra_during_generation_combines_original_and_resends(self):
        with sync_playwright() as p:
            page = p.chromium.launch(headless=True).new_page()
            try:
                self._boot(page)
                out = page.evaluate(
                    """() => {
                      window.__tt.S.pending = [];
                      window.__tt.S.inFlightUtterance = true;
                      window.__tt.S.inFlightGuestText = '最初の答え';
                      window.__tt.S.activeReplyId = 'u_old';
                      window.__tt.S.provisionalUntilPlay = 'u_old';
                      window.__tt.S.staleReplyIds = {};
                      window.__tt.enqueueUtterance('追加の一言', 'voice');
                      return {
                        pending: JSON.parse(JSON.stringify(window.__tt.S.pending)),
                        stale: !!window.__tt.S.staleReplyIds['u_old'],
                        discarded: (window.__tt.timelineLog() || []).filter(
                          e => e.reason === 'guest_spoke_during_generation'
                        ),
                      };
                    }"""
                )
                self.assertTrue(out["stale"], out)
                self.assertTrue(out["discarded"], out)
                merged = out["pending"][-1]["text"]
                self.assertIn("最初の答え", merged)
                self.assertIn("追加の一言", merged)
                self.assertEqual(out["pending"][-1].get("supersedes"), "u_old")
            finally:
                page.context.close()

    def test_mutation_disable_cancel_keeps_old_not_stale(self):
        with sync_playwright() as p:
            page = p.chromium.launch(headless=True).new_page()
            try:
                self._boot(page)
                out = page.evaluate(
                    """() => {
                      window.__tt.invalidateInFlightReply = () => {};
                      window.__tt.S.pending = [];
                      window.__tt.S.inFlightUtterance = true;
                      window.__tt.S.inFlightGuestText = '最初の答え';
                      window.__tt.S.activeReplyId = 'u_old';
                      window.__tt.S.provisionalUntilPlay = 'u_old';
                      window.__tt.S.staleReplyIds = {};
                      window.__tt.enqueueUtterance('追加の一言', 'voice');
                      return {
                        stale: !!window.__tt.S.staleReplyIds['u_old'],
                        pending: JSON.parse(JSON.stringify(window.__tt.S.pending)),
                      };
                    }"""
                )
                self.assertFalse(out["stale"], out)
            finally:
                page.context.close()

    def test_mutation_disable_restart_after_tts(self):
        with sync_playwright() as p:
            page = p.chromium.launch(headless=True).new_page()
            try:
                self._boot(page)
                ok = page.evaluate(
                    """async () => {
                      window.__tt.Mic.resumeAfterTts = () => {};
                      window.__tt.Mic.pauseForTts('x');
                      window.__fakeSRActive = null;
                      window.__tt.Mic.resumeAfterTts('x');
                      await new Promise(r => setTimeout(r, 80));
                      return { after: !!window.__fakeSRActive };
                    }"""
                )
                self.assertFalse(ok.get("after"), ok)
            finally:
                page.context.close()

    def test_listening_indicator_visible(self):
        with sync_playwright() as p:
            page = p.chromium.launch(headless=True).new_page()
            try:
                self._boot(page)
                page.evaluate("() => window.__tt.showListeningCue()")
                visible = page.evaluate(
                    """() => {
                      const el = document.getElementById('listeningIndicator');
                      return !!(el && !el.classList.contains('hidden') && el.classList.contains('on'));
                    }"""
                )
                self.assertTrue(visible)
            finally:
                page.context.close()

    def test_start_during_tts_pause_does_not_block_resume(self):
        """P1: TTS 中の Mic.start / pushStart が stale recognizer を残して resume を潰さない。"""
        with sync_playwright() as p:
            page = p.chromium.launch(headless=True).new_page()
            try:
                self._boot(page)
                out = page.evaluate(
                    """async () => {
                      window.__tt.S.pending = [];
                      window.__tt.S.utteranceBuf = '';
                      window.__tt.S.lastSentUtterance = '';
                      window.__tt.S.state = 'speaking';
                      window.__tt.Mic.pauseForTts('opening');
                      const genPaused = window.__tt.Mic.recogGen;
                      // 開口再生中にマイク初期化が終わる／押し話し開始されるレース
                      await window.__tt.Mic.start();
                      window.__tt.Mic.pushStart();
                      await new Promise(r => setTimeout(r, 80));
                      const during = {
                        paused: window.__tt.Mic.pausedForTts,
                        active: !!window.__fakeSRActive,
                        gen: window.__tt.Mic.recogGen,
                      };
                      window.__tt.S.state = 'talking';
                      window.__tt.Mic.resumeAfterTts('opening_end');
                      const afterResume = await window.__waitRec(800);
                      const genAfter = window.__tt.Mic.recogGen;
                      const activeAfter = !!window.__fakeSRActive;
                      await new Promise(r => setTimeout(r, 30));
                      window.__tt.S.state = 'talking';
                      window.__tt.S.aiSpeakUntil = 0;
                      const em = window.__emitSR('聞こえてるよ', {
                        final: true, speechstart: true, confidence: 0.92,
                      });
                      if (window.__tt.S.utteranceTimer) clearTimeout(window.__tt.S.utteranceTimer);
                      window.__tt.flushVoiceUtterance();
                      return {
                        genPaused, during, afterResume, genAfter, activeAfter, em,
                        pending: window.__pendingTexts(),
                        staleDiscard: (window.__tt.timelineLog() || []).filter(
                          e => e.reason === 'stale_recog_gen'
                        ).length,
                      };
                    }"""
                )
                self.assertTrue(out["during"]["paused"], out)
                self.assertFalse(out["during"]["active"], out)
                self.assertTrue(out["afterResume"], out)
                self.assertTrue(out["activeAfter"], out)
                self.assertGreater(out["genAfter"], out["genPaused"], out)
                self.assertTrue(out["em"].get("ok"), out)
                self.assertTrue(any("聞こえてるよ" in t for t in (out["pending"] or [])), out)
            finally:
                page.context.close()

    def test_stale_abort_onend_does_not_clear_resumed_rec(self):
        """P2: abort の遅延 onend が resume 後の recognizer / restartTimer を消さない。"""
        with sync_playwright() as p:
            page = p.chromium.launch(headless=True).new_page()
            try:
                self._boot(page)
                out = page.evaluate(
                    """async () => {
                      window.__tt.S.pending = [];
                      window.__tt.S.utteranceBuf = '';
                      window.__tt.S.lastSentUtterance = '';
                      window.__tt.S.state = 'speaking';
                      const before = window.__fakeSRActive;
                      window.__tt.Mic.pauseForTts('tts');
                      // abort は FakeSR で onend を setTimeout(0) 遅延
                      window.__tt.S.state = 'talking';
                      window.__tt.Mic.resumeAfterTts('tts_end');
                      const got = await window.__waitRec(800);
                      const resumed = window.__fakeSRActive;
                      // 遅延 onend が届くのを待つ
                      await new Promise(r => setTimeout(r, 50));
                      const stillSame = window.__fakeSRActive === resumed;
                      const stillActive = !!window.__fakeSRActive;
                      window.__tt.S.state = 'talking';
                      window.__tt.S.aiSpeakUntil = 0;
                      let threw = null;
                      let em = { ok: false };
                      try {
                        em = window.__emitSR('遅延onendのあと', {
                          final: true, speechstart: true, confidence: 0.91,
                        });
                        if (window.__tt.S.utteranceTimer) clearTimeout(window.__tt.S.utteranceTimer);
                        window.__tt.flushVoiceUtterance();
                      } catch (e) {
                        threw = String(e && e.message || e);
                      }
                      return {
                        got, stillSame, stillActive, threw, em,
                        hadBefore: !!before,
                        pending: window.__pendingTexts(),
                        paused: window.__tt.Mic.pausedForTts,
                      };
                    }"""
                )
                self.assertTrue(out["got"], out)
                self.assertTrue(out["stillActive"], out)
                self.assertTrue(out["stillSame"], out)
                self.assertIsNone(out.get("threw"), out)
                self.assertTrue(out["em"].get("ok"), out)
                self.assertTrue(any("遅延onendのあと" in t for t in (out["pending"] or [])), out)
                self.assertFalse(out["paused"], out)
            finally:
                page.context.close()


if __name__ == "__main__":
    unittest.main()
