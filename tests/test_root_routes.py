"""/ → /play リダイレクトと /legacy（旧台本画面）。合言葉の挙動は変えない。"""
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


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


def _serve(passcode=""):
    srv = ThreadingHTTPServer(("127.0.0.1", 0), app.make_handler(app.AppState(llm="mock"), passcode=passcode))
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    return srv, base


class RootRedirectTests(unittest.TestCase):
    def tearDown(self):
        if getattr(self, "srv", None):
            self.srv.shutdown()
            self.srv.server_close()

    def test_root_redirects_to_play(self):
        self.srv, base = _serve()
        op = urllib.request.build_opener(NoRedirect)
        with self.assertRaises(urllib.error.HTTPError) as c:
            op.open(base + "/")
        self.assertEqual(c.exception.code, 302)
        self.assertEqual(c.exception.headers.get("Location"), "/play")

    def test_play_serves_freetalk_html(self):
        self.srv, base = _serve()
        with urllib.request.urlopen(base + "/play") as r:
            html = r.read().decode("utf-8")
        self.assertEqual(r.status, 200)
        self.assertIn("フリートーク", html)
        self.assertIn("/static/play.js", html)
        self.assertNotIn('id="engine"', html)
        self.assertNotIn("/static/app.js", html)

    def test_legacy_serves_old_script_screen(self):
        self.srv, base = _serve()
        with urllib.request.urlopen(base + "/legacy") as r:
            html = r.read().decode("utf-8")
        self.assertEqual(r.status, 200)
        self.assertIn('value="narrator"', html)
        self.assertIn('value="pipeline"', html)
        self.assertIn("/static/app.js", html)
        # トレイリングスラッシュも同じ
        with urllib.request.urlopen(base + "/legacy/") as r2:
            self.assertIn('id="engine"', r2.read().decode("utf-8"))

    def test_legacy_apis_still_work(self):
        self.srv, base = _serve()
        with urllib.request.urlopen(base + "/api/status") as r:
            st = json.loads(r.read().decode())
        self.assertIn("play_mode", st)
        with urllib.request.urlopen(base + "/api/scripts") as r:
            scripts = json.loads(r.read().decode())
        self.assertIn("scripts", scripts)
        with urllib.request.urlopen(base + "/static/app.js") as r:
            self.assertEqual(r.status, 200)
            self.assertIn("api/interrupt", r.read().decode("utf-8"))

    def test_play_assets_independent_of_index(self):
        """play 画面の HTML/JS/CSS は index.html に依存しない。"""
        play_html = (ROOT / "static" / "play.html").read_text(encoding="utf-8")
        play_js = (ROOT / "static" / "play.js").read_text(encoding="utf-8")
        play_css = (ROOT / "static" / "play.css").read_text(encoding="utf-8")
        for blob in (play_html, play_js, play_css):
            self.assertNotIn("index.html", blob)
            self.assertNotIn('href="/"', blob)
            self.assertNotIn('href="/legacy"', blob)
        self.assertIn("/static/play.css", play_html)
        self.assertIn("/static/play.js", play_html)
        self.assertIn("/static/mixer.js", play_html)
        cat = (ROOT / "static" / "sfx" / "catalog.html").read_text(encoding="utf-8")
        self.assertIn('href="/play"', cat)
        self.assertNotIn('href="/"', cat)

    def test_passcode_on_root_then_redirect_chain(self):
        """合言葉は従来どおり。/?pass=… で Cookie を付けたあと / は /play へ。"""
        self.srv, base = _serve(passcode="secret")
        op = urllib.request.build_opener(NoRedirect)
        with self.assertRaises(urllib.error.HTTPError) as c:
            op.open(base + "/?pass=secret")
        self.assertEqual(c.exception.code, 302)
        self.assertEqual(c.exception.headers.get("Location"), "/")
        cookie = c.exception.headers["Set-Cookie"].split(";")[0]
        req = urllib.request.Request(base + "/", headers={"Cookie": cookie})
        with self.assertRaises(urllib.error.HTTPError) as c2:
            op.open(req)
        self.assertEqual(c2.exception.code, 302)
        self.assertEqual(c2.exception.headers.get("Location"), "/play")
        req2 = urllib.request.Request(base + "/play", headers={"Cookie": cookie})
        html = op.open(req2).read().decode("utf-8")
        self.assertIn("フリートーク", html)
        req3 = urllib.request.Request(base + "/legacy", headers={"Cookie": cookie})
        legacy = op.open(req3).read().decode("utf-8")
        self.assertIn('value="narrator"', legacy)


if __name__ == "__main__":
    unittest.main()
