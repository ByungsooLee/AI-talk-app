"""番組開始の画面切替と、設定の「その場で試す」カード。"""
import json
import sys
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import app  # noqa: E402
from freetalk.prompts import TRY_SAMPLE_GUEST  # noqa: E402


class StartViewFixTests(unittest.TestCase):
    def test_play_js_closes_settings_on_start(self):
        js = (ROOT / "static" / "play.js").read_text(encoding="utf-8")
        self.assertIn("function showTalkView", js)
        self.assertIn("function closeSettings", js)
        self.assertIn("showTalkView()", js)
        # ⚙ を閉じる
        self.assertIn('el.classList.add("hidden")', js)
        self.assertIn('aria-expanded", "false"', js)
        # setup を隠し stage/bar を出す
        self.assertIn('setup").classList.add("hidden")', js)
        self.assertIn('stage").classList.remove("hidden")', js)
        self.assertIn('bar").classList.remove("hidden")', js)

    def test_try_lab_ui_present(self):
        html = (ROOT / "static" / "play.html").read_text(encoding="utf-8")
        for k in (
            'id="tryLab"', 'id="tryLabLang"', 'id="llmTryCards"', 'id="voiceTryCards"',
            'id="tryStopAll"', "全部止める", "その場で試す", "会話モデル",
        ):
            self.assertIn(k, html)
        self.assertNotIn('id="voiceCompareBtn"', html)
        self.assertNotIn('id="llmCompareBtn"', html)
        js = (ROOT / "static" / "play.js").read_text(encoding="utf-8")
        self.assertIn("/api/freetalk/llm_try", js)
        self.assertIn("AbortController", js)
        self.assertIn("■ 停止", js)
        self.assertIn("tryStopAll", js)
        self.assertIn("番組中は試せません", js)


class LlmTryApiTests(unittest.TestCase):
    def setUp(self):
        self.state = app.AppState(llm="mock")
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), app.make_handler(self.state, passcode=""))
        self.port = self.httpd.server_address[1]
        self.th = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.th.start()

    def tearDown(self):
        self.httpd.shutdown()

    def _post(self, path, body):
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}{path}",
            data=json.dumps(body).encode(), headers={"Content-Type": "application/json"}, method="POST",
        )
        with urllib.request.urlopen(req) as res:
            return json.loads(res.read().decode())

    def _get(self, path):
        with urllib.request.urlopen(f"http://127.0.0.1:{self.port}{path}") as res:
            return json.loads(res.read().decode())

    def test_status_exposes_try_sample(self):
        st = self._get("/api/status")
        self.assertEqual(st["freetalk"]["try_sample_guest"]["ja"], TRY_SAMPLE_GUEST["ja"])

    def test_llm_try_mock(self):
        j = self._post("/api/freetalk/llm_try", {"llm": "mock", "lang": "ja"})
        self.assertTrue(j["ok"])
        self.assertTrue(j["result"]["ok"])
        self.assertTrue(j["result"]["text"])
        self.assertEqual(j["guest"], TRY_SAMPLE_GUEST["ja"])
        self.assertEqual(j["result"]["try_cost_note"], "0円")

    def test_llm_try_missing_key_errors(self):
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}/api/freetalk/llm_try",
            data=json.dumps({"llm": "openai", "lang": "ja"}).encode(),
            headers={"Content-Type": "application/json"}, method="POST",
        )
        with self.assertRaises(urllib.error.HTTPError) as cm:
            urllib.request.urlopen(req)
        self.assertEqual(cm.exception.code, 400)

    def test_start_then_stage_still_served(self):
        """開始 API は成功し、/play HTML はトーク用のまま（設定カード含む）。"""
        r = self._post("/api/start", {
            "engine": "freetalk", "lang": "ja", "llm": "mock",
            "lottery": True, "cost_mode": "free",
        })
        self.assertTrue(r.get("session_id"))
        self.assertTrue(r.get("events"))
        with urllib.request.urlopen(f"http://127.0.0.1:{self.port}/play") as res:
            html = res.read().decode()
        self.assertIn('id="stage"', html)
        self.assertIn('id="setup"', html)
        self.assertIn('id="settings"', html)
        self.assertIn("showTalkView", (ROOT / "static" / "play.js").read_text(encoding="utf-8"))


try:
    from playwright.sync_api import sync_playwright
except ImportError:  # pragma: no cover
    sync_playwright = None


@unittest.skipUnless(sync_playwright is not None, "playwright がありません")
class StartViewPlaywright(unittest.TestCase):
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

    def test_start_hides_setup_and_settings(self):
        with sync_playwright() as p:
            browser = p.chromium.launch(args=["--autoplay-policy=no-user-gesture-required"])
            page = browser.new_page(viewport={"width": 390, "height": 844})
            try:
                page.goto(self.base + "/play")
                page.wait_for_selector("#startBtn")
                page.evaluate("""() => {
                  localStorage.setItem('ttp_llm_free','mock');
                  localStorage.setItem('ttp_automic','0');
                  localStorage.setItem('ttp_cost_mode','free');
                  localStorage.setItem('ttp_scene_preset','custom');
                }""")
                page.reload()
                page.wait_for_selector("#startBtn")
                # ⚙ を開いたまま開始
                page.click("#gear")
                page.wait_for_selector("#settings:not(.hidden)")
                page.click("#startBtn")
                page.wait_for_function(
                    """() => document.getElementById('setup').classList.contains('hidden')
                      && !document.getElementById('stage').classList.contains('hidden')
                      && document.getElementById('settings').classList.contains('hidden')""",
                    timeout=8000,
                )
            finally:
                browser.close()


if __name__ == "__main__":
    unittest.main()
