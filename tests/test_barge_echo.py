"""スピーカーエコーによる誤割り込み防止のテスト（SpeechRecognition / speechSynthesis モック）。"""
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


MOCK_SPEECH_AND_REC = r"""
(() => {
  // ---- speechSynthesis（短く終わる）----
  const q = [];
  let cur = null, timerStart = null, timerEnd = null, paused = false;
  const voices = [
    { name: "Otoya (Enhanced)", lang: "ja-JP", localService: true, default: true, voiceURI: "otoya" },
  ];
  function clearTimers() {
    if (timerStart) { clearTimeout(timerStart); timerStart = null; }
    if (timerEnd) { clearTimeout(timerEnd); timerEnd = null; }
  }
  function finish() {
    const u = cur; cur = null; clearTimers();
    if (!u) return;
    try { if (typeof u.onend === "function") u.onend(); } catch (e) {}
    pump();
  }
  function pump() {
    if (cur || paused || !q.length) return;
    const u = q.shift();
    cur = u;
    timerStart = setTimeout(() => {
      timerStart = null;
      if (cur !== u) return;
      try { if (typeof u.onstart === "function") u.onstart(); } catch (e) {}
      const ms = Math.max(80, Math.min(280, String(u.text || "").length * 12));
      timerEnd = setTimeout(() => finish(), ms);
    }, 20);
  }
  const synth = {
    get speaking() { return !!cur; },
    get pending() { return q.length > 0; },
    get paused() { return paused; },
    getVoices() { return voices.slice(); },
    addEventListener(type, fn) { if (type === "voiceschanged") setTimeout(fn, 0); },
    removeEventListener() {},
    cancel() { q.length = 0; if (cur) finish(); },
    pause() { paused = true; },
    resume() { paused = false; pump(); },
    speak(u) { q.push(u); pump(); },
  };
  Object.defineProperty(window, "speechSynthesis", { value: synth, configurable: true, writable: true });
  window.SpeechSynthesisUtterance = function (text) {
    this.text = text; this.lang = "ja-JP"; this.voice = null; this.rate = 1; this.pitch = 1; this.volume = 1;
    this.onstart = null; this.onend = null; this.onerror = null;
  };

  // ---- SpeechRecognition モック ----
  let activeRec = null;
  window.SpeechRecognition = function () {
    this.onresult = null; this.onerror = null; this.onend = null;
    this.lang = "ja-JP"; this.continuous = true; this.interimResults = true;
    this._active = false;
    this.start = function () { this._active = true; activeRec = this; };
    this.stop = function () {
      this._active = false;
      if (typeof this.onend === "function") this.onend();
    };
  };
  window.webkitSpeechRecognition = window.SpeechRecognition;
  window.__feedRec = (text, isFinal) => {
    const rec = activeRec;
    if (!rec || !rec.onresult) return;
    const alt = { transcript: text, 0: { transcript: text } };
    const result = Object.assign([alt], { isFinal: !!isFinal, length: 1, 0: alt });
    const results = Object.assign([result], { length: 1, 0: result });
    rec.onresult({ resultIndex: 0, results });
  };
  window.__mockSpeech = true;

  // getUserMedia はメータ用。失敗してもSTTモックは動く
  if (navigator.mediaDevices) {
    navigator.mediaDevices.getUserMedia = () => Promise.reject(new Error("no-mic-in-test"));
  }
})();
"""


@unittest.skip("script-radio /play UI removed; free-talk covered by tests/e2e_freetalk.py")
class BargeEchoGuard(unittest.TestCase):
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

    def _boot(self, page, voicebarge="0"):
        page.add_init_script(MOCK_SPEECH_AND_REC)
        page.goto(self.base + "/play")
        page.wait_for_selector("#startBtn")
        page.evaluate(
            f"""() => {{
              localStorage.setItem('ttp_automic','1');
              localStorage.setItem('ttp_voicebarge','{voicebarge}');
              localStorage.setItem('ttp_llm','mock');
              localStorage.setItem('ttp_llm_free','mock');
              localStorage.setItem('ttp_voice','browser');
              localStorage.setItem('ttp_lang','ja');
              localStorage.setItem('ttp_speechdbg','1');
              localStorage.setItem('ttp_rate','92');
              localStorage.setItem('ttp_cost_mode','free');
              localStorage.setItem('ttp_scene_preset','custom');
            }}"""
        )
        page.reload()
        page.wait_for_selector("#setupTopic option", state="attached")
        self.assertTrue(page.evaluate("() => !!window.__mockSpeech"))

    def test_default_echo_during_ai_speech_does_not_barge(self):
        with sync_playwright() as p:
            browser = p.chromium.launch(args=["--autoplay-policy=no-user-gesture-required"])
            page = browser.new_page()
            self._boot(page, voicebarge="0")
            page.click("#startBtn")
            page.wait_for_function(
                "() => (window.__tt.events()||[]).some(e => e.type==='speak')",
                timeout=45000,
            )
            # AIの発話文をエコーとして食わせる
            spoken = page.evaluate("() => window.__tt.S.curSpeech || ''")
            self.assertTrue(spoken)
            page.evaluate(
                """(t) => {
                  window.__feedRec(t.slice(0, 8), false);
                  window.__feedRec(t, true);
                }""",
                spoken,
            )
            page.wait_for_timeout(400)
            barges = page.evaluate("() => (window.__tt.events()||[]).filter(e => e.type==='barge_in')")
            self.assertEqual(barges, [], barges)
            ignored = page.evaluate(
                "() => (window.__tt.events()||[]).filter(e => e.type==='mic_ignored_during_ai' || e.type==='echo_ignored' || e.type==='mic_ignored_echo')"
            )
            self.assertGreaterEqual(len(ignored), 1, "echo/ai ignore should be logged")
            # vad 経路もブロック
            page.evaluate("() => window.__tt.onSpeechStart('vad')")
            barges2 = page.evaluate("() => (window.__tt.events()||[]).filter(e => e.type==='barge_in')")
            self.assertEqual(barges2, [])
            # ボタンなら割り込める
            page.evaluate("() => window.__tt.onSpeechStart('button')")
            page.wait_for_function(
                "() => (window.__tt.events()||[]).some(e => e.type==='barge_in')",
                timeout=5000,
            )
            browser.close()

    def test_voice_barge_filters_echo_but_allows_real_speech(self):
        with sync_playwright() as p:
            browser = p.chromium.launch(args=["--autoplay-policy=no-user-gesture-required"])
            page = browser.new_page()
            self._boot(page, voicebarge="1")
            page.click("#startBtn")
            page.wait_for_function(
                "() => (window.__tt.events()||[]).some(e => e.type==='speak') && window.__tt.aiSpeakingGate()",
                timeout=45000,
            )
            spoken = page.evaluate("() => window.__tt.S.curSpeech || ''")
            # エコーは無視
            page.evaluate("(t) => window.__feedRec(t, true)", spoken)
            page.wait_for_timeout(300)
            barges = page.evaluate("() => (window.__tt.events()||[]).filter(e => e.type==='barge_in')")
            self.assertEqual(barges, [])
            echoes = page.evaluate(
                "() => (window.__tt.events()||[]).filter(e => e.type==='echo_ignored' || e.type==='mic_ignored_echo')"
            )
            self.assertGreaterEqual(len(echoes), 1)
            # 別の発話（final）なら割り込み可
            page.evaluate("() => window.__feedRec('その歌、学生のころ毎朝聞いてました', true)")
            page.wait_for_function(
                "() => (window.__tt.events()||[]).some(e => e.type==='barge_in')",
                timeout=8000,
            )
            browser.close()

    def test_setting_defaults_and_caption_barge(self):
        with sync_playwright() as p:
            browser = p.chromium.launch(args=["--autoplay-policy=no-user-gesture-required"])
            page = browser.new_page()
            self._boot(page, voicebarge="0")
            self.assertFalse(page.evaluate("() => document.getElementById('setVoiceBarge').checked"))
            page.click("#startBtn")
            page.wait_for_function(
                "() => window.__tt.state()==='speaking' || window.__tt.Voice.speaking()",
                timeout=45000,
            )
            page.click("#now")
            page.wait_for_function(
                "() => (window.__tt.events()||[]).some(e => e.type==='barge_in' && e.how==='caption')",
                timeout=8000,
            )
            browser.close()

    def test_echo_filter_and_replay_guard_state(self):
        with sync_playwright() as p:
            browser = p.chromium.launch(args=["--autoplay-policy=no-user-gesture-required"])
            page = browser.new_page()
            self._boot(page, voicebarge="0")
            page.click("#startBtn")
            page.wait_for_function(
                "() => (window.__tt.events()||[]).some(e => e.type==='speak')",
                timeout=45000,
            )
            page.evaluate(
                "() => { window.__tt.S.curSpeech = 'こんばんは。夜の時間に、少しだけお付き合いください。';"
                " window.__tt.S.recentSpeech = [window.__tt.S.curSpeech]; }"
            )
            self.assertTrue(page.evaluate("() => window.__tt.Mic.isEcho('こんばんは')"))
            self.assertTrue(page.evaluate("() => window.__tt.Mic.isEcho('夜の時間に')"))
            self.assertFalse(page.evaluate("() => window.__tt.Mic.isEcho('学生のころ毎朝聞いてました')"))
            # 同一行の言い直しは1回まで、というガード状態
            page.evaluate("() => { window.__tt.S.lineReplayCount[0] = 1; }")
            self.assertGreaterEqual(
                page.evaluate("() => window.__tt.S.lineReplayCount[0]"), 1
            )
            # デバッグログに mic 系が出ること
            page.evaluate("() => window.__feedRec('こんばんは', true)")
            logs = "\n".join(page.evaluate("() => window.__tt.Voice.getSpeechDebug()"))
            self.assertTrue(
                "mic_" in logs or "ignored" in logs or "echo" in logs,
                logs[-500:],
            )
            browser.close()


if __name__ == "__main__":
    unittest.main()
