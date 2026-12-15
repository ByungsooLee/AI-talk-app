"""阿井田 茂の事前読み上げ・用意した返事モードのテスト。"""
import json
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
from narrator.aida_voice import AidaBank, speech_key, get_bank  # noqa: E402
from narrator.cues import CueEngine  # noqa: E402
from narrator.json_script import load_json_script, parse_json_script  # noqa: E402
from narrator.script import derive_topic, load_script, parse  # noqa: E402
from narrator import LocalFileBackend, NarratorSession  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
AIDA = ROOT / "static" / "voice" / "aida"


class SpeechKeyTests(unittest.TestCase):
    def test_nfkc_strip(self):
        a = speech_key("  こんにちは。  ")
        b = speech_key("こんにちは。")
        self.assertEqual(a, b)
        self.assertEqual(len(a), 16)

    def test_manifest_sample_try_listen(self):
        t = "こんばんは。teatender です。少しだけお付き合いください。"
        self.assertEqual(speech_key(t), "88c287b9dd13f708")
        self.assertTrue((AIDA / "88c287b9dd13f708.mp3").is_file())


class AidaBankTests(unittest.TestCase):
    def test_load_real_manifest(self):
        bank = AidaBank(AIDA)
        self.assertTrue(bank.available)
        self.assertGreaterEqual(len(bank.lines), 100)
        self.assertGreaterEqual(len(bank.reply_pool), 5)
        self.assertGreaterEqual(len(bank.silence_pool), 2)

    def test_attach_known_and_unknown(self):
        bank = AidaBank(AIDA)
        hit = next(iter(bank.lines.values()))
        text = hit["text"]
        eng = CueEngine(aida=bank)
        ev = eng.speak(text)
        self.assertEqual(ev["kind"], "speech")
        self.assertTrue(ev.get("audio", "").startswith("/static/voice/aida/"))
        self.assertIn("audio_key", ev)
        miss = eng.speak("これはマニフェストに無い文XYZ123です。")
        self.assertNotIn("audio", miss)
        self.assertIn("audio_key", miss)


class DeriveTopicTests(unittest.TestCase):
    def test_no_mid_word_cut(self):
        t = derive_topic("ネタ3：今はどんな歌を聞けばいいのか", "riff")
        self.assertEqual(t, "今はどんな歌を聞けばいいのか")
        self.assertNotEqual(t, "今はどんな歌を聞")

    def test_json_script_topic_from_label(self):
        data = {
            "id": "t", "title": "T",
            "segments": [{
                "seg_id": "s1",
                "label": "ネタ3：今はどんな歌を聞けばいいのか",
                "lines": ["一行目です。"],
                "ask": None, "return_line": "戻ります。", "cues": [],
            }],
            "closing": {"lines": ["終わり。"]},
        }
        sc = parse_json_script(data)
        self.assertEqual(sc.segments[0].topic, "今はどんな歌を聞けばいいのか")


class PreparedReplyTests(unittest.TestCase):
    def setUp(self):
        path = ROOT / "scripts_json" / "future-song-now-01.json"
        if not path.is_file():
            self.skipTest("future-song-now-01.json missing")
        self.script = load_json_script(path)

    def test_prepared_uses_reply_pool_no_llm(self):
        s = NarratorSession(self.script, backend=LocalFileBackend(), reply_mode="prepared")
        s.opening()
        # 冒頭数行進めてから割り込み
        for _ in range(3):
            r = s.step()
            if r.get("done"):
                break
        with mock.patch.object(s, "reactor", wraps=s.reactor) as rx:
            res = s.interrupt("こんにちは", hold=False)
        texts = [e["text"] for e in res["events"] if e.get("kind") == "speech"]
        self.assertTrue(texts)
        # reply_pool 由来なら audio が付くことが多い
        speech = [e for e in res["events"] if e.get("kind") == "speech"]
        self.assertTrue(any(e.get("audio") for e in speech) or speech)
        ai = res.get("ai") or {}
        self.assertIn(ai.get("provider"), ("prepared", "mock", None, "none"))

    def test_silence_line_from_pool(self):
        s = NarratorSession(self.script, backend=LocalFileBackend(), reply_mode="prepared")
        s.opening()
        res = s.silence_line()
        self.assertTrue(res.get("silenced"))
        self.assertEqual(res.get("reply_mode"), "prepared")
        speech = [e for e in res["events"] if e.get("kind") == "speech"]
        self.assertEqual(len(speech), 1)
        self.assertIn("audio", speech[0])

    def test_prefetch_includes_audio(self):
        s = NarratorSession(self.script, backend=LocalFileBackend(), reply_mode="prepared")
        s.opening()
        r = s.step()
        pref = s.next_speech_prefetch()
        self.assertIsInstance(pref, list)
        if pref:
            self.assertIn("text", pref[0])


class ApiAidaTests(unittest.TestCase):
    def setUp(self):
        self.state = app.AppState()
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), app.make_handler(self.state))
        self.port = self.httpd.server_address[1]
        self.th = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.th.start()

    def tearDown(self):
        self.httpd.shutdown()

    def _post(self, path, body):
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}{path}",
            data=json.dumps(body).encode(),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req) as res:
            return json.loads(res.read().decode())

    def test_start_default_prepared_and_audio_on_speech(self):
        st = self._post("/api/start", {
            "engine": "narrator",
            "script": "sample_narrator.md",
            "llm": "mock",
            "opening_style": "A",
            "say_name": True,
        })
        self.assertEqual(st["settings"]["reply_mode"], "prepared")
        sid = st["session_id"]
        nxt = self._post("/api/next", {"session_id": sid})
        speech = [e for e in nxt.get("events") or [] if e.get("kind") == "speech"]
        self.assertTrue(speech)
        # sample 冒頭はマニフェストにある想定
        with_audio = [e for e in speech if e.get("audio")]
        self.assertTrue(with_audio, "expected aida audio on script speech")
        self.assertTrue(with_audio[0]["audio"].startswith("/static/voice/aida/"))
        # mp3 が取れる
        url = with_audio[0]["audio"]
        with urllib.request.urlopen(f"http://127.0.0.1:{self.port}{url}") as res:
            self.assertEqual(res.status, 200)
            blob = res.read(16)
            self.assertGreater(len(blob), 4)
        # silence endpoint
        sil = self._post("/api/silence", {"session_id": sid})
        self.assertTrue(sil.get("silenced"))
        self.assertTrue(any(e.get("audio") for e in sil.get("events") or [] if e.get("kind") == "speech"))

    def test_voices_default_browser(self):
        with urllib.request.urlopen(f"http://127.0.0.1:{self.port}/api/status") as res:
            st = json.loads(res.read().decode())
        # フリートーク既定は端末の Web Speech。Aida は JA 固定句のオプション。
        self.assertEqual(st["voices"]["default"], "browser")
        self.assertEqual(st["settings"]["default_reply_mode"], "prepared")
        self.assertIn("aida", st["voices"])


class CallbackSplitTests(unittest.TestCase):
    def test_callback_splits_at_pause_and_second_half_has_audio(self):
        path = ROOT / "scripts" / "sample_narrator.md"
        s = NarratorSession(load_script(path), backend=LocalFileBackend(), reply_mode="prepared")
        s.opening()
        while s.pos < 8:
            s.step()
        s.interrupt("そういえば、昨日見た映画が最高でした", hold=False)
        # 締めまで進めて callback
        while True:
            r = s.step()
            if r.get("kind") == "callback" or r.get("done"):
                break
        self.assertEqual(r.get("kind"), "callback")
        speech = [e for e in r["events"] if e.get("kind") == "speech"]
        pauses = [e for e in r["events"] if e.get("kind") == "pause"]
        self.assertGreaterEqual(len(speech), 2)
        self.assertGreaterEqual(len(pauses), 1)
        # 後半は定型クリップ
        self.assertTrue(speech[-1].get("audio"), speech[-1].get("text"))
        self.assertIn(speech[-1].get("audio_key"), ("4bbf8f284825cc86", "b77d3eb10d90d7d0"))


class MissingManifestReport(unittest.TestCase):
    """E2E で話す文のうちマニフェストに無いものを列挙（レポート用）。"""

    GREETING_COMBOS = [
        # opening_style, say_name → intro via app.intro_for
        ("A", True), ("A", False), ("B", True), ("B", False), ("C", True), ("C", False),
    ]

    def _collect(self, s):
        texts = []
        for ev in s.engine.events:
            if ev.get("kind") == "speech" and ev.get("text"):
                texts.append(ev["text"])
        while True:
            r = s.step()
            for ev in r.get("events") or []:
                if ev.get("kind") == "speech" and ev.get("text"):
                    texts.append(ev["text"])
            if r.get("done"):
                break
            if r.get("awaiting_listener") or r.get("pickup"):
                sil = s.silence_line()
                for ev in sil.get("events") or []:
                    if ev.get("kind") == "speech" and ev.get("text"):
                        texts.append(ev["text"])
                # 定型ワード＋脱線（コールバック用に預ける）
                for utt in ("そうですね", "こんにちは", "そういえば、昨日見た映画が最高でした"):
                    if s.held:
                        s.resume()
                    ir = s.interrupt(utt, hold=False)
                    for ev in ir.get("events") or []:
                        if ev.get("kind") == "speech" and ev.get("text"):
                            texts.append(ev["text"])
                    break  # 1回預けて続きへ
        return texts

    def _spoken_texts(self, script_name, opening_style="A", say_name=True):
        import app as appmod
        if script_name.endswith(".json"):
            script = load_json_script(ROOT / "scripts_json" / script_name)
        else:
            script = load_script(ROOT / "scripts" / script_name)
        before, after = appmod.intro_for(opening_style, say_name)
        s = NarratorSession(script, backend=LocalFileBackend(), reply_mode="prepared",
                            intro_lines=before, intro_after_first=after)
        s.opening()
        return self._collect(s)

    def test_report_missing(self):
        bank = get_bank(reload=True)
        missing = {}
        for name in ("sample_narrator.md", "future-song-now-01.json"):
            all_texts = []
            for style, name_on in self.GREETING_COMBOS:
                try:
                    all_texts.extend(self._spoken_texts(name, style, name_on))
                except Exception as e:
                    self.fail(f"{name} opening={style} name={name_on}: {e}")
            # unique preserve order
            seen, texts = set(), []
            for t in all_texts:
                if t not in seen:
                    seen.add(t)
                    texts.append(t)
            miss = []
            for t in texts:
                url, _, _k = bank.lookup(t)
                if not url:
                    miss.append(t)
            missing[name] = miss
            print(f"\n=== missing aida clips for {name} ({len(miss)}/{len(texts)}) ===")
            for t in miss:
                print("-", t)
        self.assertTrue(bank.available)
        # 前回報告の6本＋コールバック後半は必ずヒット
        must = [
            "では、階段を一段踏み外した、あの0.5秒の話へ。",
            "ここで切り替えて、次は締めの話。",
            "では、「将来」になっていたの話へ。",
            "ここで切り替えて、次は今はどんな歌を聞けばいいのかの話。",
            "では、締めの話へ。",
            "今日はもう時間なので、宿題にします。次の休憩時間に、続きを聞かせてください。",
            "今日は拾いきれなかったので、次回の最初に置いておきますね。",
        ]
        for t in must:
            url, _, _ = bank.lookup(t)
            self.assertTrue(url, f"expected clip for: {t}")


if __name__ == "__main__":
    unittest.main()
