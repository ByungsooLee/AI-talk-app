"""Phase 1：JSON 台本アダプター・使用OKフィルタ・設定の簡素化・戻りの一言・区切りログのテスト。APIは使わない。"""
import csv
import io
import json
import os
import sys
import tempfile
import threading
import unittest
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import app  # noqa: E402
from narrator import LocalFileBackend, NarratorSession  # noqa: E402
from narrator.json_script import list_json_scripts, load_json_script, parse_json_script, script_status, validate  # noqa: E402
from narrator.session import NEUTRAL_MID_RETURNS  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent

SAMPLE = {
    "id": "test-01", "title": "テスト台本", "match": {}, "narrator": {}, "length_sec": 60,
    "segments": [
        {"seg_id": "s1", "label": "オープニング", "lines": ["どうも。今日は歌の話です。", "昔の歌を聞きました。", "歌詞が残っていました。"],
         "ask": "最近、昔の歌を聞きましたか？", "return_line": "聞きましたか。それでは、次の話です。",
         "mid_return_line": "では、オープニングの続きです。",
         "cues": [{"at": 1, "type": "bgm", "mood": "懐かしい"}, {"at": 2, "type": "sfx", "mood": "はっと気づく音"}],
         "humor_basis": []},
        {"seg_id": "s2", "label": "ネタ1：歌詞", "lines": ["歌詞が耳に入ってきます。", "当時は聞き流していました。", "今はよく分かります。"],
         "ask": None, "return_line": "というわけで、歌詞の話でした。", "cues": [{"at": 99, "type": "sfx", "mood": "ページをめくる音"}],
         "humor_basis": []},
    ],
    "closing": {"callback_seg": "s1", "lines": ["今日はここまで。", "またどうぞ。"]},
    "avoid": [],
}


def session(data=SAMPLE):
    s = NarratorSession(parse_json_script(data), backend=LocalFileBackend())
    s.opening()
    return s


def until_pickup(s):
    while True:
        r = s.step()
        if r.get("pickup"):
            return r


class AdapterTests(unittest.TestCase):
    def test_structure(self):
        sc = parse_json_script(SAMPLE)
        self.assertEqual(sc.title, "テスト台本")
        self.assertEqual([s.kind for s in sc.segments], ["opening", "riff", "closing"])
        self.assertEqual(sc.segments[0].seg_id, "s1")
        self.assertEqual(sc.segments[0].mid_return_line, "では、オープニングの続きです。")
        self.assertEqual(sc.segments[1].mid_return_line, "")
        self.assertEqual([ln.raw for ln in sc.lines if ln.pickup], ["最近、昔の歌を聞きましたか？"])

    def test_cues(self):
        sc = parse_json_script(SAMPLE)
        l0 = sc.segments[0].lines[0].items
        self.assertEqual((l0[0].type, l0[0].label, l0[0].action), ("bgm", "懐かしい", "start"))
        self.assertEqual(sc.segments[0].lines[1].items[0].type, "sfx")
        last = sc.segments[1].lines[-1].items
        self.assertEqual((last[0].type, last[0].label), ("sfx", "ページをめくる音"))

    def test_invalid(self):
        self.assertTrue(validate({"title": "x"}))
        with self.assertRaises(ValueError):
            parse_json_script({"id": "x", "title": "x", "segments": [{"seg_id": "s1", "lines": []}]})

    def test_real_scripts_if_present(self):
        d = Path(os.environ.get("TEATENDER_SCRIPTS_DIR") or (Path(__file__).resolve().parents[1] / "scripts_json"))
        for p in sorted(d.glob("*.json")) if d.is_dir() else []:
            if p.name == "manifest.json":
                continue
            sc = load_json_script(p)
            self.assertGreaterEqual(len(sc.segments), 2, p.name)
            self.assertTrue(session(json.loads(p.read_text(encoding="utf-8"))).play_all())


class ApprovalFilterTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        d = Path(self.tmp.name)
        for sid, title in (("ok-01", "使える台本"), ("wait-01", "確認待ちの台本"), ("none-01", "状態なし")):
            Path(d, f"{sid}.json").write_text(json.dumps(dict(SAMPLE, id=sid, title=title), ensure_ascii=False), encoding="utf-8")
        Path(d, "broken.json").write_text("{", encoding="utf-8")
        Path(d, "manifest.json").write_text(json.dumps({"scripts": [
            {"file": "ok-01.json", "status": "使用OK"}, {"file": "wait-01.json", "status": "確認待ち"}]}, ensure_ascii=False), encoding="utf-8")
        self.d = d

    def tearDown(self):
        self.tmp.cleanup()

    def test_only_approved_by_default(self):
        self.assertEqual(list_json_scripts(self.d), [("ok-01.json", "使える台本", "使用OK")])

    def test_include_unapproved_and_status(self):
        names = [n for n, _, _ in list_json_scripts(self.d, include_unapproved=True)]
        self.assertEqual(names, ["none-01.json", "ok-01.json", "wait-01.json"])
        self.assertEqual(script_status(self.d, "wait-01.json"), "確認待ち")
        self.assertEqual(script_status(self.d, "none-01.json"), "不明")
        self.assertEqual(script_status(self.d, "x.json", {"status": "使用OK"}), "使用OK")

    def _server(self, show=False):
        patches = [mock.patch.object(app, "JSON_SCRIPTS_DIR", self.d), mock.patch.object(app, "SHOW_UNAPPROVED", show),
                   mock.patch.object(app, "LOG_DIR", self.d / "logs")]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        state = app.AppState()
        srv = ThreadingHTTPServer(("127.0.0.1", 0), app.make_handler(state))
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.shutdown)
        return f"http://127.0.0.1:{srv.server_address[1]}"

    def test_api_lists_approved_and_labels_samples(self):
        base = self._server()
        j = json.load(urllib.request.urlopen(base + "/api/scripts"))
        items = j["items"]
        self.assertEqual(items[0], {"value": "ok-01.json", "title": "使える台本", "status": "使用OK", "sample": False})
        self.assertNotIn("wait-01.json", [i["value"] for i in items])
        samples = [i for i in items if i["sample"]]
        self.assertTrue(samples and all(i["title"].startswith("【サンプル】") for i in samples))
        self.assertEqual(j["approved_count"], 1)

    def test_start_refuses_unapproved(self):
        base = self._server()
        req = urllib.request.Request(base + "/api/start", data=json.dumps({"engine": "narrator", "script": "wait-01.json"}).encode(),
                                     headers={"Content-Type": "application/json"})
        with self.assertRaises(urllib.error.HTTPError) as cm:
            urllib.request.urlopen(req)
        self.assertEqual(cm.exception.code, 400)

    def test_show_unapproved_labels_them(self):
        base = self._server(show=True)
        items = json.load(urllib.request.urlopen(base + "/api/scripts"))["items"]
        t = {i["value"]: i["title"] for i in items}
        self.assertEqual(t["wait-01.json"], "【未承認・確認待ち】確認待ちの台本")


class SettingsUITests(unittest.TestCase):
    def test_legacy_fields_marked_and_hidden_in_narrator(self):
        html = (ROOT / "static" / "index.html").read_text(encoding="utf-8")
        css = (ROOT / "static" / "styles.css").read_text(encoding="utf-8")
        js = (ROOT / "static" / "app.js").read_text(encoding="utf-8")
        for fid in ("topic", "film", "weather", "news", "pattern", "ochars", "usemem"):
            i = html.index(f'id="{fid}"')
            row = html.rfind('<div class="row', 0, i)
            self.assertIn("legacy", html[row:row + 30], fid)
        self.assertIn("body.is-narrator .legacy", css)
        self.assertIn("body.is-narrator #total", css)
        self.assertIn('classList.toggle("is-narrator"', js)
        self.assertIn('id="logCsv"', html)

    def test_pointer_shows_spoken_line_while_waiting(self):
        s = session()
        r = until_pickup(s)
        self.assertEqual(r["spoken"]["segment"], "オープニング")       # 次の区切り名を出さない
        self.assertEqual(r["spoken"]["seg_id"], "s1")
        self.assertEqual(r["spoken"]["pos"], r["line"])
        self.assertNotEqual(r["pointer"]["segment"], "オープニング")    # pointer は従来どおり「次に話す行」
        js = (ROOT / "static" / "app.js").read_text(encoding="utf-8")
        self.assertIn("r.spoken || r.pointer", js)


class ReturnLineTests(unittest.TestCase):
    def test_mid_segment_uses_mid_return_line(self):
        s = session()
        s.step()
        res = s.interrupt("昔の歌って、いいですよね")
        self.assertEqual(res["interrupt"]["bridge"], "では、オープニングの続きです。")
        self.assertEqual(res["interrupt"]["return_source"], "mid_return_line")

    def test_mid_segment_without_mid_line_uses_neutral_not_return_line(self):
        s = session()
        until_pickup(s)
        s.step()                      # s2 の1行目
        res = s.interrupt("今日は寒いですね")
        self.assertIn(res["interrupt"]["bridge"], NEUTRAL_MID_RETURNS)
        self.assertNotEqual(res["interrupt"]["bridge"], "というわけで、歌詞の話でした。")
        self.assertEqual(res["interrupt"]["return_source"], "neutral")

    def test_reply_at_ask_uses_return_line_and_is_not_tangent(self):
        s = session()
        until_pickup(s)
        res = s.interrupt("中学のころの歌を、たまに聞きます")
        i = res["interrupt"]
        self.assertEqual(i["bridge"], "聞きましたか。それでは、次の話です。")
        self.assertEqual(i["return_source"], "return_line")
        self.assertEqual((i["class"], i["parked"]), ("pickup_reply", False))
        self.assertNotIn("脱線", i["reaction"])

    def test_pause_marker_not_spoken_literally(self):
        s = session()
        s.step()
        res = s.interrupt("昔の歌って、いいですよね")
        speech = [e["text"] for e in res["events"] if e["kind"] == "speech"]
        self.assertTrue(speech)
        self.assertFalse(any("（間）" in t for t in speech))
        self.assertIn("pause", [e["kind"] for e in res["events"]])


class TimingLogTests(unittest.TestCase):
    def test_segments_start_end_and_interrupts(self):
        s = session()
        s.session_id = "a" * 32
        s.step()
        s.interrupt("昔の歌って、いいですよね")
        until_pickup(s)
        s.interrupt("中学のころの歌を、たまに聞きます")
        while not s.step().get("done"):
            pass
        log = s.timing_log()
        self.assertEqual([e["seg_id"] for e in log["segments"]], ["s1", "s2", "seg2"])
        s1 = log["segments"][0]
        self.assertEqual((s1["interruptions"], s1["at_ask_replies"]), (2, 1))
        self.assertEqual([r["source"] for r in s1["returns"]], ["mid_return_line", "return_line"])
        for a, b in zip(log["segments"], log["segments"][1:]):
            self.assertLessEqual(a["start_sec"], a["end_sec"])
            self.assertAlmostEqual(a["end_sec"], b["start_sec"], places=2)
        self.assertTrue(log["finished"])
        self.assertEqual(log["segments"][-1]["end_sec"], round(s.engine.t, 2))
        rows = list(csv.DictReader(io.StringIO(s.timing_csv())))
        self.assertEqual(rows[0]["seg_id"], "s1")
        self.assertEqual(rows[0]["interruptions"], "2")

    def test_app_writes_log_files_and_serves_downloads(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            Path(d, "t.json").write_text(json.dumps(SAMPLE, ensure_ascii=False), encoding="utf-8")
            Path(d, "manifest.json").write_text(json.dumps({"scripts": [{"file": "t.json", "status": "使用OK"}]}), encoding="utf-8")
            with mock.patch.object(app, "JSON_SCRIPTS_DIR", d), mock.patch.object(app, "LOG_DIR", d / "logs"):
                state = app.AppState()
                srv = ThreadingHTTPServer(("127.0.0.1", 0), app.make_handler(state))
                threading.Thread(target=srv.serve_forever, daemon=True).start()
                try:
                    base = f"http://127.0.0.1:{srv.server_address[1]}"

                    def post(path, body):
                        req = urllib.request.Request(base + path, data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
                        return json.load(urllib.request.urlopen(req))
                    r = post("/api/start", {"engine": "narrator", "script": "t.json"})
                    sid = r["session_id"]
                    self.assertEqual(r["log_urls"]["csv"], f"/api/sessions/{sid}/log.csv")
                    post("/api/next", {"session_id": sid})
                    post("/api/interrupt", {"session_id": sid, "text": "いいですね"})
                    saved = json.loads((d / "logs" / f"{sid}.json").read_text(encoding="utf-8"))
                    self.assertEqual(saved["segments"][0]["interruptions"], 1)
                    self.assertTrue((d / "logs" / f"{sid}.csv").is_file())
                    j = json.load(urllib.request.urlopen(base + f"/api/sessions/{sid}/log.json"))
                    self.assertEqual(j["script_id"], "test-01")
                    resp = urllib.request.urlopen(base + f"/api/sessions/{sid}/log.csv")
                    self.assertIn("attachment", resp.headers["Content-Disposition"])
                    self.assertTrue(resp.read().decode("utf-8-sig").startswith("session_id,script_id,seg_id"))
                finally:
                    srv.shutdown()


if __name__ == "__main__":
    unittest.main()
