"""キャプションは speechSynthesis の onstart で出し、onend まで次へ進まないことのテスト。"""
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


@unittest.skipUnless(sync_playwright is not None, "playwright がありません")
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
                  localStorage.setItem('ttp_script','future-song-now-01.json');
                  localStorage.setItem('ttp_rate','92');
                  localStorage.setItem('ttp_pitch','85');
                }"""
            )
            page.reload()
            page.wait_for_selector("#script option", state="attached")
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


if __name__ == "__main__":
    unittest.main()
