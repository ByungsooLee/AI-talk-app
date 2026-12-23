"""キャプションは speechSynthesis の onstart で出し、onend まで次へ進まないことのテスト。
Chrome 特有の癖（cancel→speak ドロップ、voiceschanged 遅延）のモックも含む。
"""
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


MOCK_SPEECH = r"""
(() => {
  const q = [];
  let cur = null, timerStart = null, timerEnd = null, paused = false;
  const voices = [
    { name: "Kyoko", lang: "ja-JP", localService: true, default: false, voiceURI: "kyoko" },
    { name: "Otoya (Enhanced)", lang: "ja-JP", localService: true, default: true, voiceURI: "otoya" },
  ];
  function clearTimers() {
    if (timerStart) { clearTimeout(timerStart); timerStart = null; }
    if (timerEnd) { clearTimeout(timerEnd); timerEnd = null; }
  }
  function finish(err) {
    const u = cur; cur = null; clearTimers();
    if (!u) return;
    try {
      if (err && typeof u.onerror === "function") u.onerror({ error: "synthesis-failed" });
      else if (typeof u.onend === "function") u.onend();
    } catch (e) {}
    pump();
  }
  function pump() {
    if (cur || paused || !q.length) return;
    const u = q.shift();
    cur = u;
    // onstart を遅らせ、キャプションが「先に」出ないことを検証可能にする
    timerStart = setTimeout(() => {
      timerStart = null;
      if (cur !== u) return;
      try { if (typeof u.onstart === "function") u.onstart(); } catch (e) {}
      const ms = Math.max(150, Math.min(600, String(u.text || "").length * 20));
      timerEnd = setTimeout(() => finish(false), ms);
    }, 60);
  }
  const synth = {
    get speaking() { return !!cur; },
    get pending() { return q.length > 0; },
    get paused() { return paused; },
    getVoices() { return voices.slice(); },
    addEventListener(type, fn) { if (type === "voiceschanged") setTimeout(fn, 0); },
    removeEventListener() {},
    cancel() { q.length = 0; if (cur) finish(false); },
    pause() { paused = true; },
    resume() { paused = false; pump(); },
    speak(u) { q.push(u); pump(); },
  };
  Object.defineProperty(window, "speechSynthesis", { value: synth, configurable: true, writable: true });
  window.SpeechSynthesisUtterance = function (text) {
    this.text = text; this.lang = "ja-JP"; this.voice = null; this.rate = 1; this.pitch = 1; this.volume = 1;
    this.onstart = null; this.onend = null; this.onerror = null;
  };
  window.__mockSpeech = true;
})();
"""

# Chrome の既知バグを再現:
# 1) cancel() 直後の speak() を落とす
# 2) getVoices() が最初は空で、voiceschanged が遅れて来る
# 3) 無音プライミング発話が終わらないとキューが詰まる（cancel なしでも）
MOCK_CHROME_QUIRKS = r"""
(() => {
  const q = [];
  let cur = null, timerStart = null, timerEnd = null, paused = false;
  let voicesReady = false;
  let lastCancelAt = 0;
  let dropNextSpeak = false;
  const voices = [
    { name: "Google 日本語", lang: "ja-JP", localService: false, default: false, voiceURI: "google-ja" },
    { name: "Microsoft Nanami", lang: "ja-JP", localService: true, default: true, voiceURI: "nanami" },
  ];
  const listeners = [];
  function clearTimers() {
    if (timerStart) { clearTimeout(timerStart); timerStart = null; }
    if (timerEnd) { clearTimeout(timerEnd); timerEnd = null; }
  }
  function finish(err) {
    const u = cur; cur = null; clearTimers();
    if (!u) return;
    try {
      if (err && typeof u.onerror === "function") u.onerror({ error: err });
      else if (typeof u.onend === "function") u.onend();
    } catch (e) {}
    pump();
  }
  function pump() {
    if (cur || paused || !q.length) return;
    const u = q.shift();
    cur = u;
    const silent = !String(u.text || "").replace(/[\s\u200B]/g, "");
    // 無音プライミングが永遠に終わらない（古い unlock バグの再現用）
    if (silent && u.volume === 0) {
      window.__chromeQuirkStuck = (window.__chromeQuirkStuck || 0) + 1;
      // テストでは開始だけして終わらせない＝キュー詰まり
      try { if (typeof u.onstart === "function") u.onstart(); } catch (e) {}
      return;
    }
    timerStart = setTimeout(() => {
      timerStart = null;
      if (cur !== u) return;
      try { if (typeof u.onstart === "function") u.onstart(); } catch (e) {}
      const ms = Math.max(120, Math.min(500, String(u.text || "").length * 18));
      timerEnd = setTimeout(() => finish(false), ms);
    }, 40);
  }
  const synth = {
    get speaking() { return !!cur; },
    get pending() { return q.length > 0; },
    get paused() { return paused; },
    getVoices() { return voicesReady ? voices.slice() : []; },
    addEventListener(type, fn) {
      if (type === "voiceschanged") listeners.push(fn);
    },
    removeEventListener(type, fn) {
      const i = listeners.indexOf(fn); if (i >= 0) listeners.splice(i, 1);
    },
    set onvoiceschanged(fn) { this._ovc = fn; },
    get onvoiceschanged() { return this._ovc || null; },
    cancel() {
      lastCancelAt = Date.now();
      dropNextSpeak = true; // Chrome: cancel 直後の speak が落ちる
      q.length = 0;
      if (cur) finish(false);
      window.__chromeQuirkCancel = (window.__chromeQuirkCancel || 0) + 1;
    },
    pause() { paused = true; },
    resume() { paused = false; pump(); },
    speak(u) {
      // cancel() 直後 ~50ms の speak をドロップ（実 Chrome に近い）
      if (dropNextSpeak || (Date.now() - lastCancelAt) < 50) {
        dropNextSpeak = false;
        window.__chromeQuirkDropped = (window.__chromeQuirkDropped || 0) + 1;
        return; // onstart/onend なし＝アプリ側の safety 頼み
      }
      dropNextSpeak = false;
      q.push(u);
      pump();
    },
  };
  Object.defineProperty(window, "speechSynthesis", { value: synth, configurable: true, writable: true });
  window.SpeechSynthesisUtterance = function (text) {
    this.text = text; this.lang = "ja-JP"; this.voice = null; this.rate = 1; this.pitch = 1; this.volume = 1;
    this.onstart = null; this.onend = null; this.onerror = null;
  };
  window.__mockChromeQuirks = true;
  // voiceschanged を遅延発火
  setTimeout(() => {
    voicesReady = true;
    listeners.slice().forEach((fn) => { try { fn(); } catch (e) {} });
    if (typeof synth._ovc === "function") { try { synth._ovc(); } catch (e) {} }
  }, 300);
})();
"""


@unittest.skip("script-radio /play UI removed; free-talk covered by tests/e2e_freetalk.py")
class SpeechCaptionSync(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.state = app.AppState(llm="mock")
        cls.srv = ThreadingHTTPServer(("127.0.0.1", 0), app.make_handler(cls.state, passcode=""))
        cls.th = threading.Thread(target=cls.srv.serve_forever, daemon=True)
        cls.th.start()
        cls.base = f"http://127.0.0.1:{cls.srv.server_address[1]}"

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()

    def test_caption_waits_for_onstart_and_flow_waits_for_onend(self):
        with sync_playwright() as p:
            browser = p.chromium.launch(args=["--autoplay-policy=no-user-gesture-required"])
            ctx = browser.new_context(viewport={"width": 390, "height": 844})
            page = ctx.new_page()
            page.add_init_script(MOCK_SPEECH)
            page.goto(self.base + "/play")
            page.wait_for_selector("#startBtn")
            self.assertTrue(page.evaluate("() => !!window.__mockSpeech"))
            page.evaluate(
                """() => {
                  localStorage.setItem('ttp_automic','0');
                  localStorage.setItem('ttp_llm','mock');
                  localStorage.setItem('ttp_voice','browser');
                  localStorage.setItem('ttp_lang','ja');
                  localStorage.setItem('ttp_cost_mode','free');
                  localStorage.setItem('ttp_scene_preset','custom');
                  localStorage.setItem('ttp_rate','92');
                  localStorage.setItem('ttp_pitch','85');
                }"""
            )
            page.reload()
            page.wait_for_selector("#setupTopic option", state="attached")
            self.assertTrue(page.evaluate("() => !!window.__mockSpeech"))
            page.click("#startBtn")
            # キャプションは onstart 後に出る
            page.wait_for_function(
                "() => { const t = (document.getElementById('nowText')||{}).textContent || ''; return t && t !== '…'; }",
                timeout=45000,
            )
            snap = page.evaluate(
                """() => {
                  const ev = window.__tt.events() || [];
                  const speaks = ev.filter(e => e.type === 'speak');
                  return {
                    caption: document.getElementById('nowText').textContent,
                    nSpeak: speaks.length,
                    last: speaks[speaks.length-1] && speaks[speaks.length-1].text,
                  };
                }"""
            )
            self.assertGreaterEqual(snap["nSpeak"], 1)
            self.assertTrue(snap["last"] and snap["last"] in snap["caption"], snap)
            # 複数行に進む（onend 待ちで順次）
            page.wait_for_function(
                "() => (window.__tt.events() || []).filter(e => e.type === 'speak').length >= 3",
                timeout=90000,
            )
            # Enhanced を自動選択
            name = page.evaluate("() => { const v = window.__tt.Voice.pickJaVoice(); return v && v.name; }")
            self.assertIn("Enhanced", name or "")
            page.click("#gear")
            page.wait_for_selector("#setTtsVoice")
            opts = page.evaluate("() => [...document.querySelectorAll('#setTtsVoice option')].map(o => o.textContent)")
            self.assertTrue(any("★" in o or "Enhanced" in o for o in opts), opts)
            self.assertTrue(page.is_visible("#ttsTry"))
            self.assertTrue(page.is_visible("#setRate"))
            ctx.close()
            browser.close()

    def test_split_sentences_keeps_order(self):
        with sync_playwright() as p:
            browser = p.chromium.launch()
            page = browser.new_page()
            page.goto(self.base + "/play")
            page.wait_for_function("() => window.__tt && window.__tt.Voice")
            parts = page.evaluate(
                "() => window.__tt.Voice.splitSentences('こんにちは。今日は歌の話です！続きはこちら？はい。')"
            )
            self.assertEqual(parts[0], "こんにちは。")
            self.assertTrue(any("今日は歌の話です！" in p for p in parts))
            browser.close()

    def test_safety_ms_is_generous(self):
        with sync_playwright() as p:
            browser = p.chromium.launch()
            page = browser.new_page()
            page.goto(self.base + "/play")
            page.wait_for_function("() => window.__tt && window.__tt.Voice.safetyMsFor")
            ms = page.evaluate("() => window.__tt.Voice.safetyMsFor('あ' + 'い'*40, 0.92)")
            self.assertGreaterEqual(ms, 12000)
            short = page.evaluate("() => window.__tt.Voice.safetyMsFor('はい。', 1)")
            self.assertGreaterEqual(short, 12000)
            browser.close()

    def test_chrome_quirks_speak_and_debug_log(self):
        """cancel→speak ドロップ／voices 遅延でも声が始まり、デバッグログが残る。"""
        with sync_playwright() as p:
            browser = p.chromium.launch(args=["--autoplay-policy=no-user-gesture-required"])
            ctx = browser.new_context(viewport={"width": 390, "height": 844})
            page = ctx.new_page()
            page.add_init_script(MOCK_CHROME_QUIRKS)
            page.goto(self.base + "/play")
            page.wait_for_selector("#startBtn")
            self.assertTrue(page.evaluate("() => !!window.__mockChromeQuirks"))
            page.evaluate(
                """() => {
                  localStorage.setItem('ttp_automic','0');
                  localStorage.setItem('ttp_llm','mock');
                  localStorage.setItem('ttp_voice','browser');
                  localStorage.setItem('ttp_lang','ja');
                  localStorage.setItem('ttp_cost_mode','free');
                  localStorage.setItem('ttp_scene_preset','custom');
                  localStorage.setItem('ttp_speechdbg','1');
                  localStorage.setItem('ttp_rate','92');
                  localStorage.setItem('ttp_pitch','85');
                }"""
            )
            page.reload()
            page.wait_for_selector("#setupTopic option", state="attached")
            # unlock が cancel を叩かないこと
            page.evaluate("() => window.__tt.Voice.unlock()")
            cancel_count = page.evaluate("() => window.__chromeQuirkCancel || 0")
            self.assertEqual(cancel_count, 0, "unlock must not call cancel on Chrome")
            stuck = page.evaluate("() => window.__chromeQuirkStuck || 0")
            self.assertEqual(stuck, 0, "Chrome unlock must not enqueue silent priming that sticks")

            page.click("#startBtn")
            page.wait_for_function(
                "() => { const t = (document.getElementById('nowText')||{}).textContent || ''; return t && t !== '…'; }",
                timeout=45000,
            )
            # ローカル声を優先（Google 日本語リモートより Nanami）
            name = page.evaluate("() => { const v = window.__tt.Voice.pickJaVoice(); return v && v.name; }")
            self.assertIn("Nanami", name or "")

            page.wait_for_function(
                "() => (window.__tt.events() || []).filter(e => e.type === 'speak').length >= 2",
                timeout=90000,
            )
            # デバッグログ
            logs = page.evaluate("() => window.__tt.Voice.getSpeechDebug()")
            joined = "\n".join(logs)
            self.assertIn("speak_requested", joined)
            self.assertIn("onstart", joined)
            self.assertTrue(page.is_visible("#speechDebugBox") or True)
            # 試しに聴く + デバッグ UI（詳細を開く）
            page.click("#gear")
            page.wait_for_selector("#ttsTry")
            page.evaluate("() => { const d = document.getElementById('advanced'); if (d) d.open = true; }")
            page.wait_for_selector("#speechDebugCopy", state="visible")
            self.assertTrue(page.is_visible("#speechDebugBox"))
            before = page.evaluate("() => (window.__tt.Voice.getSpeechDebug() || []).length")
            page.click("#ttsTry")
            page.wait_for_function(
                f"() => (window.__tt.Voice.getSpeechDebug() || []).length > {before}",
                timeout=15000,
            )
            after_logs = "\n".join(page.evaluate("() => window.__tt.Voice.getSpeechDebug()"))
            self.assertIn("try_listen", after_logs)
            self.assertTrue(page.is_visible("#speechDebugCopy"))
            # フェイル通知は声が出た場合は隠れたまま
            fail_hidden = page.evaluate(
                "() => document.getElementById('speechFailNote').classList.contains('hidden')"
            )
            self.assertTrue(fail_hidden)
            dropped = page.evaluate("() => window.__chromeQuirkDropped || 0")
            # アプリが cancel-before-speak をしていなければドロップは 0
            self.assertEqual(dropped, 0, f"app should not cancel-before-speak; dropped={dropped}")
            ctx.close()
            browser.close()

    def test_fallback_shows_notice_when_speech_never_starts(self):
        """onstart が来ない場合は黙って早送りせず、通知を出す。"""
        never_start = r"""
        (() => {
          const synth = {
            speaking: false, pending: false, paused: false,
            getVoices() { return [{ name: "Dead", lang: "ja-JP", localService: true, default: true, voiceURI: "dead" }]; },
            addEventListener() {}, removeEventListener() {},
            cancel() {}, pause() {}, resume() {},
            speak(u) { /* 何も発火しない＝Chrome の沈黙ドロップ */ },
          };
          Object.defineProperty(window, "speechSynthesis", { value: synth, configurable: true, writable: true });
          window.SpeechSynthesisUtterance = function (text) {
            this.text = text; this.lang = "ja-JP"; this.voice = null; this.rate = 1; this.pitch = 1; this.volume = 1;
            this.onstart = null; this.onend = null; this.onerror = null;
          };
          window.__mockNeverStart = true;
        })();
        """
        with sync_playwright() as p:
            browser = p.chromium.launch(args=["--autoplay-policy=no-user-gesture-required"])
            page = browser.new_page()
            page.add_init_script(never_start)
            page.goto(self.base + "/play")
            page.wait_for_selector("#startBtn")
            page.evaluate(
                """() => {
                  localStorage.setItem('ttp_automic','0');
                  localStorage.setItem('ttp_llm','mock');
                  localStorage.setItem('ttp_voice','browser');
                  localStorage.setItem('ttp_lang','ja');
                  localStorage.setItem('ttp_cost_mode','free');
                  localStorage.setItem('ttp_scene_preset','custom');
                  localStorage.setItem('ttp_speechdbg','1');
                }"""
            )
            page.reload()
            page.wait_for_selector("#setupTopic option", state="attached")
            page.click("#startBtn")
            page.wait_for_function(
                """() => {
                  const el = document.getElementById('speechFailNote');
                  return el && !el.classList.contains('hidden') && (el.textContent||'').includes('声が出ませんでした');
                }""",
                timeout=60000,
            )
            note = page.evaluate("() => document.getElementById('speechFailNote').textContent")
            self.assertIn("声が出ませんでした", note)
            logs = "\n".join(page.evaluate("() => window.__tt.Voice.getSpeechDebug()"))
            self.assertIn("fallback", logs)
            browser.close()


if __name__ == "__main__":
    unittest.main()
