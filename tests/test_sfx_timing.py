"""効果音は AI の発話と重ねない：発話前に鳴らし、終わり（上限1.5s）＋隙間のあとで声。"""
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


MOCK = r"""
(() => {
  // speechSynthesis: onstart/onend を記録し、発話中フラグを立てる
  let cur = null, q = [];
  function pump() {
    if (cur || !q.length) return;
    const u = q.shift();
    cur = u;
    window.__speechActive = true;
    window.__timeline = window.__timeline || [];
    window.__timeline.push({ t: performance.now(), type: "speech_start", text: String(u.text||"").slice(0, 20) });
    setTimeout(() => {
      try { u.onstart && u.onstart(); } catch (e) {}
      setTimeout(() => {
        try { u.onend && u.onend(); } catch (e) {}
        window.__timeline.push({ t: performance.now(), type: "speech_end" });
        window.__speechActive = false;
        cur = null; pump();
      }, Math.max(80, Math.min(200, String(u.text||"").length * 8)));
    }, 15);
  }
  const synth = {
    get speaking() { return !!cur; },
    get pending() { return q.length > 0; },
    get paused() { return false; },
    getVoices() { return [{ name: "Otoya", lang: "ja-JP", localService: true, default: true, voiceURI: "o" }]; },
    addEventListener() {}, removeEventListener() {},
    cancel() { q.length = 0; cur = null; window.__speechActive = false; },
    pause() {}, resume() {},
    speak(u) { q.push(u); pump(); },
  };
  Object.defineProperty(window, "speechSynthesis", { value: synth, configurable: true });
  window.SpeechSynthesisUtterance = function (t) {
    this.text = t; this.lang = "ja-JP"; this.voice = null; this.rate = 1; this.pitch = 1; this.volume = 1;
  };
  window.__speechActive = false;
  window.__timeline = [];
})();
"""


@unittest.skip("script-radio /play UI removed; free-talk covered by tests/e2e_freetalk.py")
class SfxTiming(unittest.TestCase):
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

    def test_order_events_hoists_mid_line_sfx_before_speech(self):
        with sync_playwright() as p:
            browser = p.chromium.launch()
            page = browser.new_page()
            page.goto(self.base + "/play")
            page.wait_for_function("() => window.__tt && window.__tt.orderEventsForPlayback")
            ordered = page.evaluate(
                """() => window.__tt.orderEventsForPlayback([
                  { kind: 'speech', text: '前半', line: 3 },
                  { kind: 'sfx', sfx_id: 'chime_notice', line: 3, url: '/x.wav' },
                  { kind: 'speech', text: '後半', line: 3 },
                  { kind: 'speech', text: '次の行', line: 4 },
                  { kind: 'sfx', sfx_id: 'ping_up', line: 4, url: '/y.wav', source: 'reaction' },
                ])"""
            )
            kinds = [(e["kind"], e.get("sfx_id") or e.get("text")) for e in ordered]
            # 行3: sfx が両方の speech より前
            self.assertEqual(kinds[0][0], "sfx")
            self.assertEqual(kinds[0][1], "chime_notice")
            self.assertEqual(kinds[1][0], "speech")
            self.assertEqual(kinds[2][0], "speech")
            # 行4: reaction sfx も speech より前
            self.assertEqual(kinds[3][0], "sfx")
            self.assertEqual(kinds[3][1], "ping_up")
            self.assertEqual(kinds[4][0], "speech")
            browser.close()

    def test_no_sfx_overlap_during_active_utterance(self):
        with sync_playwright() as p:
            browser = p.chromium.launch(args=["--autoplay-policy=no-user-gesture-required"])
            page = browser.new_page()
            page.add_init_script(MOCK)
            # playSfx をラップして timeline に記録（発話中なら失敗）
            page.add_init_script(
                """() => {
                  document.addEventListener('DOMContentLoaded', () => {}, true);
                }"""
            )
            page.goto(self.base + "/play")
            page.wait_for_function("() => window.__tt && window.TTMixer")
            page.evaluate(
                """() => {
                  localStorage.setItem('ttp_automic','0');
                  localStorage.setItem('ttp_llm','mock');
                  localStorage.setItem('ttp_llm_free','mock');
                  localStorage.setItem('ttp_voice','browser');
                  localStorage.setItem('ttp_lang','ja');
                  localStorage.setItem('ttp_speechdbg','1');
                  localStorage.setItem('ttp_cost_mode','free');
                  localStorage.setItem('ttp_scene_preset','custom');
                }"""
            )
            page.reload()
            page.wait_for_selector("#setupTopic option", state="attached")
            page.wait_for_function("() => window.__tt && window.TTMixer")
            page.evaluate(
                """() => {
                  const M = window.TTMixer;
                  const orig = M.playSfx.bind(M);
                  window.__timeline = [];
                  M.playSfx = async function(url, level, id, opts) {
                    window.__timeline.push({
                      t: performance.now(), type: 'sfx_start', id: id || '',
                      speechActive: !!window.__speechActive || !!(window.__tt.Voice && window.__tt.Voice.speaking()),
                    });
                    const r = await orig(url, level, id, opts);
                    window.__timeline.push({ t: performance.now(), type: 'sfx_armed', id: id || '', duration: r && r.duration });
                    return r;
                  };
                }"""
            )
            page.click("#startBtn")
            page.wait_for_function(
                "() => (window.__tt.events()||[]).filter(e => e.type==='speak').length >= 2",
                timeout=90000,
            )
            # もう少し進めて cue sfx も踏む
            page.wait_for_function(
                "() => (window.__tt.events()||[]).some(e => e.type==='sfx')",
                timeout=90000,
            )
            page.wait_for_timeout(800)
            timeline = page.evaluate("() => window.__timeline || []")
            sfx_starts = [x for x in timeline if x["type"] == "sfx_start"]
            self.assertTrue(sfx_starts, "expected at least one sfx")
            for s in sfx_starts:
                self.assertFalse(s["speechActive"], s)
            # デバッグログに sfx_play
            logs = "\n".join(page.evaluate("() => window.__tt.Voice.getSpeechDebug()"))
            self.assertIn("sfx_play", logs)
            # イベント上でも speak と sfx が同じ瞬間に始まっていない（順序: sfx then speak for a line）
            ev = page.evaluate("() => window.__tt.events()")
            # 最初の cue/auto sfx のあとに speak があること
            types = [e["type"] for e in ev]
            self.assertIn("sfx", types)
            self.assertIn("speak", types)
            browser.close()

    def test_play_sfx_returns_duration_and_respects_cap(self):
        with sync_playwright() as p:
            browser = p.chromium.launch(args=["--autoplay-policy=no-user-gesture-required"])
            page = browser.new_page()
            page.goto(self.base + "/play")
            page.wait_for_function("() => window.TTMixer && window.__tt")
            snap = page.evaluate(
                """async () => {
                  const M = window.TTMixer;
                  M.ensure();
                  if (M.ctx.state === 'suspended') await M.ctx.resume();
                  const r = await M.playSfx('/static/sfx/self/chime_notice.wav', 0.5, 'chime_notice', { fadeAfterSec: 1.5 });
                  return r;
                }"""
            )
            self.assertTrue(snap["ok"])
            self.assertGreater(snap["duration"], 0.05)
            browser.close()


if __name__ == "__main__":
    unittest.main()
