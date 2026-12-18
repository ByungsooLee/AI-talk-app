"""使い方プリセット（シーン一括設定）。"""
import re
import sys
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import app  # noqa: E402

try:
    from playwright.sync_api import sync_playwright
except ImportError:  # pragma: no cover
    sync_playwright = None


class ScenePresetDefsInJs(unittest.TestCase):
    def test_preset_contents_in_play_js(self):
        js = (ROOT / "static" / "play.js").read_text(encoding="utf-8")
        self.assertIn('id: "practice"', js)
        self.assertIn('id: "daily"', js)
        self.assertIn('id: "gachi"', js)
        self.assertIn('id: "device"', js)
        self.assertIn('id: "custom"', js)
        self.assertIn('scene_preset: "daily"', js)
        self.assertIn("料金かかりません（無料枠の回数に上限あり）", js)
        self.assertIn("開発キーと本番キーを両方選べます（自動では有料へ上がりません）", js)
        self.assertIn("本番ゲスト（有料キー）", js)
        self.assertIn("Gemini TTSが無効なので端末の声にしました", js)
        self.assertIn("markCustomFromFieldChange", js)
        self.assertIn("ScenePresets", js)
        # Aivis クレジットを出さない
        self.assertIn("Aivis クレジット行を出さない", js)
        # 端末の声ピッカーは料金モード／端末プリセットを見て決める
        self.assertIn("anyBrowser:", js)
        self.assertIn("syncCostModeFields", js)

    def test_html_ui(self):
        html = (ROOT / "static" / "play.html").read_text(encoding="utf-8")
        self.assertIn("使い方を選ぶ", html)
        self.assertIn('id="scenePresetCards"', html)
        self.assertIn('id="presetFallbackNote"', html)
        self.assertIn("細かく設定する", html)
        self.assertIn('id="fineTune"', html)
        self.assertIn('id="voiceCredit"', html)
        self.assertIn("hidden", html[html.find("voiceCredit") - 40 : html.find("voiceCredit") + 40])


class ScenePresetResolveLogic(unittest.TestCase):
    """play.js の resolveVoice / resolveLlm と同じ判定を Python で再現。"""

    @staticmethod
    def resolve_voice(options, want, fallback):
        by = {o["value"]: o for o in options}

        def ok(v):
            o = by.get(v)
            return bool(o and o.get("available") is not False)

        if want and ok(want):
            return want, False
        if fallback and ok(fallback):
            return fallback, True
        if ok("browser"):
            return "browser", True
        return want or "browser", False

    def test_gemini_fallback_to_browser(self):
        opts = [
            {"value": "browser", "available": True},
            {"value": "gemini_tts", "available": False},
            {"value": "chirp3_hd", "available": True},
        ]
        got, fell = self.resolve_voice(opts, "gemini_tts", "browser")
        self.assertEqual(got, "browser")
        self.assertTrue(fell)

    def test_gachi_gemini_fallback_to_chirp(self):
        opts = [
            {"value": "browser", "available": True},
            {"value": "gemini_tts", "available": False},
            {"value": "chirp3_hd", "available": True},
        ]
        got, fell = self.resolve_voice(opts, "gemini_tts", "chirp3_hd")
        self.assertEqual(got, "chirp3_hd")
        self.assertTrue(fell)

    def test_no_fallback_when_available(self):
        opts = [
            {"value": "browser", "available": True},
            {"value": "gemini_tts", "available": True},
        ]
        got, fell = self.resolve_voice(opts, "gemini_tts", "browser")
        self.assertEqual(got, "gemini_tts")
        self.assertFalse(fell)


@unittest.skipUnless(sync_playwright is not None, "playwright がありません")
class ScenePresetPlaywright(unittest.TestCase):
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

    def test_apply_daily_and_switch_to_custom(self):
        with sync_playwright() as p:
            browser = p.chromium.launch(args=["--autoplay-policy=no-user-gesture-required"])
            page = browser.new_page(viewport={"width": 390, "height": 844})
            try:
                page.goto(self.base + "/play")
                page.wait_for_selector("#startBtn")
                page.evaluate("() => localStorage.clear()")
                page.reload()
                page.wait_for_selector("#startBtn")
                page.click("#gear")
                page.wait_for_selector("#settings:not(.hidden)")
                page.wait_for_selector("#scenePresetCards .scene-preset-card", state="visible")
                # 既定はふだん
                self.assertEqual(
                    page.evaluate("() => window.__ttScenePresets.getCurrent()"),
                    "daily",
                )
                self.assertEqual(page.evaluate("() => document.getElementById('setCostMode').value"), "auto")
                # Gemini TTS 無効環境では端末の声へフォールバック
                free = page.evaluate("() => document.getElementById('setVoice').value")
                self.assertIn(free, ("browser", "gemini_tts", "aida", "algieba"))
                note = page.evaluate("() => document.getElementById('presetFallbackNote').textContent")
                if free == "browser":
                    self.assertIn("Gemini TTS", note)

                page.click('.scene-preset-card[data-preset="practice"]')
                self.assertEqual(page.evaluate("() => window.__ttScenePresets.getCurrent()"), "practice")
                self.assertEqual(page.evaluate("() => document.getElementById('setCostMode').value"), "free")
                self.assertFalse(page.evaluate("() => document.getElementById('fineTune').open"))

                # 個別変更 → カスタム
                page.evaluate("() => { document.getElementById('fineTune').open = true; }")
                page.select_option("#setCostMode", "gachi")
                self.assertEqual(page.evaluate("() => window.__ttScenePresets.getCurrent()"), "custom")
                self.assertTrue(page.evaluate("() => document.getElementById('fineTune').open"))
                self.assertEqual(page.evaluate("() => localStorage.getItem('ttp_scene_preset')"), "custom")

                page.click('.scene-preset-card[data-preset="device"]')
                self.assertEqual(page.evaluate("() => document.getElementById('setVoice').value"), "browser")
                self.assertEqual(page.evaluate("() => document.getElementById('setCostMode').value"), "free")
                # 端末の声ピッカーが見える
                self.assertFalse(
                    page.evaluate("() => document.getElementById('browserVoiceOpts').classList.contains('hidden')")
                )
                # Aivis クレジット行は空
                self.assertEqual(page.evaluate("() => document.getElementById('voiceCredit').textContent"), "")
            finally:
                browser.close()

    def test_gachi_paid_voice_fallback(self):
        with sync_playwright() as p:
            browser = p.chromium.launch(args=["--autoplay-policy=no-user-gesture-required"])
            page = browser.new_page(viewport={"width": 390, "height": 844})
            try:
                page.goto(self.base + "/play")
                page.wait_for_selector("#startBtn")
                page.click("#gear")
                page.wait_for_selector("#settings:not(.hidden)")
                page.wait_for_selector("#scenePresetCards .scene-preset-card", state="visible")
                page.click('.scene-preset-card[data-preset="gachi"]')
                self.assertEqual(page.evaluate("() => document.getElementById('setCostMode').value"), "gachi")
                paid = page.evaluate("() => document.getElementById('ttsPaid').value")
                # Gemini TTS 無効なら Chirp（無効なら browser）
                self.assertIn(paid, ("gemini_tts", "chirp3_hd", "browser"))
                note = page.evaluate("() => document.getElementById('presetFallbackNote').textContent")
                if paid != "gemini_tts":
                    self.assertTrue("Gemini TTS" in note or "Chirp" in note or paid == "chirp3_hd")
                # ガチでは無料欄が隠れ、有料欄が使える
                page.evaluate("() => { document.getElementById('fineTune').open = true; }")
                self.assertTrue(page.evaluate(
                    "() => document.getElementById('llmFreeField').classList.contains('hidden')"
                ))
                self.assertTrue(page.evaluate(
                    "() => document.getElementById('ttsFreeField').classList.contains('hidden')"
                ))
                self.assertFalse(page.evaluate(
                    "() => document.getElementById('llmPaidField').classList.contains('hidden')"
                ))
                self.assertFalse(page.evaluate(
                    "() => document.getElementById('ttsPaid').disabled"
                ))
                hint = page.evaluate("() => document.getElementById('costModeFieldHint').textContent")
                self.assertTrue(
                    ("本番ゲスト" in hint) or ("有料キー" in hint) or ("ガチ" in hint),
                    hint,
                )
            finally:
                browser.close()


if __name__ == "__main__":
    unittest.main()
