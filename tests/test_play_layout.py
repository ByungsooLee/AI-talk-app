"""狭幅（iPhone）で /play が横にはみ出さないことの自動チェック。ネットワーク・有料APIは使わない。"""
import os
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


VIEWPORTS = (
    {"name": "iphone_se", "width": 375, "height": 667},
    {"name": "iphone", "width": 390, "height": 844},
)

CHECK_JS = """() => {
  const issues = [];
  const winW = window.innerWidth;
  const winH = window.innerHeight;
  if (document.documentElement.scrollWidth > winW + 1) {
    issues.push({type: 'scrollWidth', doc: document.documentElement.scrollWidth, win: winW});
  }
  for (const el of document.querySelectorAll('button')) {
    const cs = getComputedStyle(el);
    if (cs.display === 'none' || cs.visibility === 'hidden' || el.offsetParent === null && cs.position !== 'fixed') continue;
    const r = el.getBoundingClientRect();
    if (r.width <= 0 || r.height <= 0) continue;
    if (r.left < -0.5 || r.right > winW + 0.5 || r.top < -0.5) {
      issues.push({type: 'button_oob', id: el.id || el.className, left: r.left, right: r.right, top: r.top, winW});
    }
  }
  return issues;
}"""


@unittest.skipUnless(sync_playwright is not None, "playwright がありません")
class PlayLayoutNarrow(unittest.TestCase):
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

    def _prep(self, page):
        page.goto(self.base + "/play")
        page.wait_for_selector("#startBtn")
        page.evaluate(
            """() => {
          localStorage.setItem('ttp_automic','0');
          localStorage.setItem('ttp_llm','mock');
          localStorage.setItem('ttp_llm_free','mock');
          localStorage.setItem('ttp_voice','browser');
          localStorage.setItem('ttp_lang','ja');
          localStorage.setItem('ttp_cost_mode','free');
          localStorage.setItem('ttp_scene_preset','custom');
        }"""
        )
        page.reload()
        page.wait_for_selector("#setupTopic option", state="attached")

    def _assert_fit(self, page, label):
        issues = page.evaluate(CHECK_JS)
        self.assertEqual(issues, [], f"{label}: {issues}")

    def test_no_horizontal_overflow_at_narrow_widths(self):
        with sync_playwright() as p:
            browser = p.chromium.launch(args=["--autoplay-policy=no-user-gesture-required"])
            try:
                for vp in VIEWPORTS:
                    ctx = browser.new_context(viewport={"width": vp["width"], "height": vp["height"]})
                    page = ctx.new_page()
                    self._prep(page)
                    self._assert_fit(page, f"{vp['name']}/start")
                    page.click("#gear")
                    page.wait_for_timeout(200)
                    self._assert_fit(page, f"{vp['name']}/settings")
                    page.click("#gear")
                    page.click("#startBtn")
                    # C1: 開口後は awaiting_guest で talking に落ちる。speaking 一過性でもレイアウト確認できる。
                    page.wait_for_function(
                        "() => window.__tt && ['speaking','talking','listening'].includes(window.__tt.state())",
                        timeout=30000,
                    )
                    page.wait_for_timeout(400)
                    self._assert_fit(page, f"{vp['name']}/speaking")
                    ctx.close()
            finally:
                browser.close()


if __name__ == "__main__":
    unittest.main()
