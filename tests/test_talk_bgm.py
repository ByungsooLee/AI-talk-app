"""話しかけ中の BGM は止めずダックする（既定）／止める設定のテスト。"""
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


@unittest.skipUnless(sync_playwright is not None, "playwright がありません")
class TalkBgmDuck(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.state = app.AppState(llm="mock")
        cls.srv = ThreadingHTTPServer(("127.0.0.1", 0), app.make_handler(cls.state, passcode=""))
        cls.th = threading.Thread(target=cls.srv.serve_forever, daemon=True)
        cls.th.start()
        cls.base = f"http://127.0.0.1:{cls.srv.server_address[1]}"
        cls.bgm = "/static/sfx/self/bgm_lazy_theme.wav"

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()

    def test_begin_user_turn_ducks_without_stopping_bgm(self):
        with sync_playwright() as p:
            browser = p.chromium.launch(args=["--autoplay-policy=no-user-gesture-required"])
            page = browser.new_page()
            page.goto(self.base + "/play")
            page.wait_for_function("() => window.TTMixer && window.__tt")
            snap = page.evaluate(
                """async (url) => {
                  const M = window.TTMixer;
                  M.ensure();
                  if (M.ctx && M.ctx.state === 'suspended') await M.ctx.resume();
                  await M.startBgm(url, 1, 'test_bed', '');
                  const before = M.state();
                  M.beginUserTurn('duck');
                  const ducked = M.state();
                  M.narration('voice', true);
                  const voice = M.state();
                  M.narration('voice', false);
                  const afterVoice = M.state();
                  M.endUserTurn();
                  const open = M.state();
                  return {
                    beforeUrl: before.bgm, beforeMode: before.userTurnMode, beforeWhy: before.duckWhy,
                    duckedUrl: ducked.bgm, duckedMode: ducked.userTurnMode,
                    duckedTarget: ducked.bgmDuckTarget, duckedWhy: ducked.duckWhy, duckedNow: ducked.bgmDuck,
                    listen: M.LISTEN_DUCK_BGM, aiDuck: M.DUCK_BGM,
                    voiceTarget: voice.bgmDuckTarget, voiceWhy: voice.duckWhy, voiceUrl: voice.bgm,
                    afterVoiceTarget: afterVoice.bgmDuckTarget, afterVoiceMode: afterVoice.userTurnMode,
                    openTarget: open.bgmDuckTarget, openMode: open.userTurnMode,
                    logTypes: (ducked.log || []).map(x => x.type),
                  };
                }""",
                self.bgm,
            )
            self.assertTrue(snap["beforeUrl"])
            self.assertEqual(snap["duckedUrl"], snap["beforeUrl"], "BGM source must keep playing")
            self.assertEqual(snap["duckedMode"], "duck")
            self.assertEqual(snap["duckedWhy"], "user_duck")
            self.assertAlmostEqual(snap["duckedTarget"], snap["listen"], places=2)
            self.assertAlmostEqual(snap["duckedNow"], snap["listen"], places=2)
            self.assertLess(snap["listen"], snap["aiDuck"])
            # AI声中は声用ダック（ユーザー番より大きめ＝0.25）
            self.assertEqual(snap["voiceWhy"], "voice")
            self.assertAlmostEqual(snap["voiceTarget"], snap["aiDuck"], places=2)
            self.assertEqual(snap["voiceUrl"], snap["beforeUrl"])
            # 声が終わってもユーザー番中なら小さく流す
            self.assertEqual(snap["afterVoiceMode"], "duck")
            self.assertAlmostEqual(snap["afterVoiceTarget"], snap["listen"], places=2)
            self.assertIsNone(snap["openMode"])
            self.assertAlmostEqual(snap["openTarget"], 1.0, places=2)
            self.assertIn("user_turn", snap["logTypes"])
            browser.close()

    def test_mute_mode_silences_but_keeps_source(self):
        with sync_playwright() as p:
            browser = p.chromium.launch(args=["--autoplay-policy=no-user-gesture-required"])
            page = browser.new_page()
            page.goto(self.base + "/play")
            page.wait_for_function("() => window.TTMixer")
            snap = page.evaluate(
                """async (url) => {
                  const M = window.TTMixer;
                  M.ensure();
                  if (M.ctx && M.ctx.state === 'suspended') await M.ctx.resume();
                  await M.startBgm(url, 1, 'test_bed', '');
                  M.beginUserTurn('mute');
                  const st = M.state();
                  return { url: st.bgm, duck: st.bgmDuck, target: st.bgmDuckTarget, mode: st.userTurnMode, why: st.duckWhy };
                }""",
                self.bgm,
            )
            self.assertTrue(snap["url"])
            self.assertEqual(snap["mode"], "mute")
            self.assertEqual(snap["why"], "user_mute")
            self.assertAlmostEqual(snap["target"], 0.0, places=2)
            self.assertAlmostEqual(snap["duck"], 0.0, places=2)
            browser.close()

    def test_setting_default_and_barge_uses_user_turn(self):
        with sync_playwright() as p:
            browser = p.chromium.launch(args=["--autoplay-policy=no-user-gesture-required"])
            page = browser.new_page()
            page.add_init_script(
                """(() => {
                  const q = []; let cur = null;
                  const synth = {
                    speaking: false, pending: false, paused: false,
                    getVoices() { return [{ name: "Otoya", lang: "ja-JP", localService: true, default: true, voiceURI: "o" }]; },
                    addEventListener() {}, removeEventListener() {},
                    cancel() { cur = null; this.speaking = false; },
                    pause() {}, resume() {},
                    speak(u) {
                      cur = u; this.speaking = true;
                      setTimeout(() => { try { u.onstart && u.onstart(); } catch(e) {} }, 10);
                      setTimeout(() => { try { u.onend && u.onend(); } catch(e) {} cur = null; this.speaking = false; }, 120);
                    },
                  };
                  Object.defineProperty(window, "speechSynthesis", { value: synth, configurable: true });
                  window.SpeechSynthesisUtterance = function (t) { this.text = t; this.lang = "ja-JP"; this.voice = null; this.rate = 1; this.pitch = 1; this.volume = 1; };
                })();"""
            )
            page.goto(self.base + "/play")
            page.wait_for_selector("#startBtn")
            page.evaluate(
                """() => {
                  localStorage.setItem('ttp_automic','0');
                  localStorage.setItem('ttp_llm','mock');
                  localStorage.setItem('ttp_llm_free','mock');
                  localStorage.setItem('ttp_voice','browser');
                  localStorage.setItem('ttp_lang','ja');
                  localStorage.setItem('ttp_talkbgm','duck');
                  localStorage.setItem('ttp_cost_mode','free');
                  localStorage.setItem('ttp_scene_preset','custom');
                }"""
            )
            page.reload()
            page.wait_for_selector("#setupTopic option", state="attached")
            self.assertEqual(page.evaluate("() => document.getElementById('setTalkBgm').value"), "duck")
            page.click("#startBtn")
            page.wait_for_function(
                "() => (window.__tt.events()||[]).some(e => e.type==='bgm' || e.type==='speak')",
                timeout=45000,
            )
            # BGM を確実に乗せる
            page.evaluate(
                """async (url) => {
                  const M = window.TTMixer;
                  M.ensure();
                  if (M.ctx.state === 'suspended') await M.ctx.resume();
                  await M.startBgm(url, 1, 'bed', '');
                }""",
                self.bgm,
            )
            page.evaluate("() => window.__tt.onSpeechStart('button')")
            page.wait_for_function(
                "() => window.TTMixer.state().userTurnMode === 'duck'",
                timeout=5000,
            )
            st = page.evaluate("() => window.TTMixer.state()")
            self.assertEqual(st["userTurnMode"], "duck")
            self.assertTrue(st["bgm"])
            self.assertLess(st["bgmDuck"], 0.2)
            # 一時停止もユーザー番扱い
            page.click("#pauseBtn")
            st2 = page.evaluate("() => window.TTMixer.state()")
            self.assertEqual(st2["userTurnMode"], "duck")
            self.assertTrue(st2["bgm"])
            # 台本に戻るで解除
            page.click("#backBtn")
            page.wait_for_function("() => window.TTMixer.state().userTurnMode == null", timeout=5000)
            browser.close()


if __name__ == "__main__":
    unittest.main()
