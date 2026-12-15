"""アプリ内の効果音・BGM：カタログの検証、キュー→音の対応、反応の sfx（AIの値の検証）、区切りログへの記録。
HTTP・Gemini はすべてモック。実APIは呼ばない。"""
import copy
import json
import socket
import sys
import tempfile
import threading
import unittest
import urllib.request
import wave
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import app  # noqa: E402
import llm_provider as lp  # noqa: E402
from narrator import CatalogBackend, NarratorSession, SfxCatalog  # noqa: E402
from narrator.json_script import parse_json_script  # noqa: E402
from narrator.sfx_catalog import CatalogError, validate_catalog  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
CAT_PATH = ROOT / "static" / "sfx" / "catalog.json"
RAW = json.loads(CAT_PATH.read_text(encoding="utf-8"))
SELF_DIR = ROOT / "static" / "sfx"

SCRIPT = {
    "id": "sfx-test-01", "title": "歌の話", "match": {}, "narrator": {}, "length_sec": 60,
    "segments": [
        {"seg_id": "s1", "label": "オープニング", "lines": ["どうも。今日は歌の話です。", "昔の歌を聞きました。", "歌詞が残っていました。"],
         "ask": "最近、昔の歌を聞きましたか？", "return_line": "聞きましたか。それでは、次の話です。", "mid_return_line": "では、続きです。",
         "cues": [{"at": 1, "type": "bgm", "mood": "懐かしい・軽め"}, {"at": 3, "type": "sfx", "mood": "はっと気づく音"}], "humor_basis": []},
        {"seg_id": "s2", "label": "ネタ1：歌詞", "lines": ["歌詞が耳に入ってきます。", "当時は聞き流していました。", "今はよく分かります。"],
         "ask": None, "return_line": "というわけで、歌詞の話でした。",
         "cues": [{"at": 2, "type": "sfx", "mood": "気まずい間"}, {"at": 3, "type": "bgm", "mood": "しみじみ"}], "humor_basis": []},
        {"seg_id": "s3", "label": "ネタ2：続き", "lines": ["もうひとつだけ。", "それで終わりです。"],
         "ask": None, "return_line": "ここまで。", "cues": [{"at": 1, "type": "bgm", "mood": "前向き・明るい"}], "humor_basis": []},
    ],
    "closing": {"callback_seg": "s1", "lines": ["今日はここまで。", "またどうぞ。"]}, "avoid": [],
}


def gem(text):
    return 200, {}, json.dumps({"candidates": [{"content": {"parts": [{"text": text}]}, "finishReason": "STOP"}],
                                "usageMetadata": {"promptTokenCount": 100, "candidatesTokenCount": 20}}, ensure_ascii=False).encode()


def dec(**kw):
    return gem(json.dumps({"class": "on_topic", "reply": "昔の歌の話ですね。", **kw}, ensure_ascii=False))


class FakeHTTP:
    def __init__(self, resp):
        self.resp, self.calls = resp, []

    def __call__(self, method, url, headers, body, timeout):
        self.calls.append(json.loads(body))
        return self.resp


def make_session(http=None, catalog=True, theme="default"):   # 既定は1テーマ固定（従来の動き）。シーン選曲のテストは theme=None
    cat = SfxCatalog.load(theme=theme) if catalog else None
    # AI効果音のテストは reply_mode=llm（用意した返事モードでは Gemini を呼ばない）
    s = NarratorSession(parse_json_script(SCRIPT), backend=CatalogBackend(cat) if cat else None, sfx_catalog=cat,
                        reply_mode="llm" if http is not None else "prepared")
    if http is not None:
        s.reactor = lp.Reactor("gemini", lp.GeminiClient(http=http, key_getter=lambda: "AIzaFAKE"), 4)
    s.session_id = "a" * 32
    s.opening()
    return s


def run_until_pickup(s):
    out = []
    while True:
        r = s.step()
        out.append(r)
        if r.get("pickup") or r.get("done"):
            return out


def sfx_events(res):
    return [e for e in res["events"] if e["kind"] == "sfx" and e.get("sfx_id")]


class CatalogValidation(unittest.TestCase):
    def mod(self, fn):
        d = copy.deepcopy(RAW)
        fn(d)
        return validate_catalog(d, SELF_DIR)

    def test_real_catalog_is_valid_and_all_files_exist(self):
        self.assertEqual(validate_catalog(RAW, SELF_DIR), [])
        cat = SfxCatalog.load()
        self.assertGreaterEqual(len([e for e in cat.entries if e.kind == "sfx"]), 10)
        self.assertEqual(len([e for e in cat.entries if e.kind == "bgm" and not e.reserved]), 4)       # 選べる曲は4つ（ほかにメロディのステム）
        for e in cat.entries:
            self.assertTrue((SELF_DIR / e.file).is_file(), e.id)
            self.assertEqual(e.source, "self")
            self.assertFalse(e.credit_required)

    def test_every_use_tag_is_covered(self):
        cat = SfxCatalog.load()
        for use in ("気づき", "場面転換", "反応", "ジングル", "締め", "間"):
            self.assertTrue([e for e in cat.entries if use in e.use], use)

    def test_rejects_duplicate_id(self):
        self.assertTrue(any("重複" in m for m in self.mod(lambda d: d["entries"].append(dict(d["entries"][0])))))

    def test_rejects_missing_file(self):
        self.assertTrue(any("見つかりません" in m for m in self.mod(lambda d: d["entries"][0].update(file="self/nope.wav"))))

    def test_rejects_path_traversal(self):
        self.assertTrue(any("不正なパス" in m for m in self.mod(lambda d: d["entries"][0].update(file="../../app.py"))))

    def test_rejects_unknown_use_tag_and_empty_sfx_use(self):
        self.assertTrue(any("不明なタグ" in m for m in self.mod(lambda d: d["entries"][0].update(use=["おまけ"]))))
        self.assertTrue(any("use タグが必要" in m for m in self.mod(lambda d: d["entries"][0].update(use=[]))))

    def test_third_party_needs_url_app_ok_license_and_credit(self):
        def tp(lic, credit, src="https://example.org/s"):
            def f(d):
                d["entries"][0].update(source=src, license=lic, credit_required=credit)
            return f
        self.assertTrue(any("ライセンス" in m for m in self.mod(tp("CC BY-NC 4.0", True))))
        self.assertTrue(any("ライセンス" in m for m in self.mod(tp("Pixabay Content License", False))))       # アプリ組み込みが不明確なものは受け付けない
        self.assertTrue(any("credit_required=true" in m for m in self.mod(tp("CC BY 4.0", False))))
        self.assertTrue(any("source" in m for m in self.mod(tp("CC0", False, src="http://insecure/x"))))
        self.assertEqual(self.mod(tp("CC0", False)), [])
        self.assertEqual(self.mod(tp("CC BY 4.0", True)), [])

    def test_requires_checked_date_and_bool_credit(self):
        self.assertTrue(any("checked_date" in m for m in self.mod(lambda d: d["entries"][0].pop("checked_date"))))
        self.assertTrue(any("checked_date" in m for m in self.mod(lambda d: d["entries"][0].update(checked_date="12/14"))))
        self.assertTrue(any("credit_required" in m for m in self.mod(lambda d: d["entries"][0].update(credit_required="no"))))

    def test_bgm_must_loop_and_reaction_roles_must_exist(self):
        def f(d):
            next(e for e in d["entries"] if e["kind"] == "bgm").update(loop=False)
        self.assertTrue(any("loop=true" in m for m in self.mod(f)))
        self.assertTrue(any("roles.closing" in m for m in self.mod(lambda d: d["roles"].update(closing="zzz"))))
        self.assertTrue(any("reaction.default" in m for m in self.mod(lambda d: d["reaction"].update(default="chime_close"))))
        with self.assertRaises(CatalogError):
            SfxCatalog({"entries": []}, SELF_DIR)

    def test_wav_files_are_clean(self):
        for e in SfxCatalog.load().entries:
            with wave.open(str(SELF_DIR / e.file)) as w:
                self.assertEqual((w.getnchannels(), w.getsampwidth(), w.getframerate()), (1, 2, 44100), e.id)
                n = w.getnframes()
                raw = w.readframes(n)
            import array
            a = array.array("h", raw)
            peak = max(abs(x) for x in a) / 32768
            self.assertLess(peak, 0.75, e.id)                      # -3dBFS より下：割れない
            self.assertGreater(peak, 0.05, e.id)
            if e.kind == "sfx":
                self.assertLess(n / 44100, 5.0, e.id)
                self.assertLess(abs(a[-1]) / 32768, 0.002, e.id)      # 末尾は静かに終わる（プチッと切れない）
                self.assertLess(abs(a[0]) / 32768, 0.002, e.id)
            else:
                self.assertTrue(16 * 44100 <= n <= 24 * 44100, e.id)   # 16〜24秒ループ（パッドは16秒、テーマは24秒）
                self.assertLess(abs(a[0] - a[-1]) / 32768, 0.02, e.id)  # つなぎ目の段差が小さい


class CueMapping(unittest.TestCase):
    def setUp(self):
        self.cat = SfxCatalog.load()

    def test_bgm_mood_to_pad(self):
        pick = lambda m: self.cat.pick_cue("bgm", m, "x").id
        self.assertEqual(pick("懐かしい・軽め"), "bgm_nostalgic")
        self.assertEqual(pick("しみじみ"), "bgm_nostalgic")
        self.assertEqual(pick("放課後っぽい・懐かしい"), "bgm_nostalgic")
        self.assertEqual(pick("考えごと・静か"), "bgm_calm")
        self.assertEqual(pick("前向き・明るい"), "bgm_bright")
        self.assertEqual(pick("軽め・ゆるい"), "bgm_lazy_theme")

    def test_lazy_moods_select_the_lazy_theme(self):
        pick = lambda m: self.cat.pick_cue("bgm", m, "x").id
        for m in ("ゆるい", "脱力", "ダラダラ", "だらだら", "まったり", "ゆるいジャズベース", "脱力・ぐだぐだ"):
            self.assertEqual(pick(m), "bgm_lazy_theme", m)
        self.assertEqual(pick("のんびり"), "bgm_calm")
        e = self.cat.by_id["bgm_lazy_theme"] if hasattr(self.cat, "by_id") else next(x for x in self.cat.entries if x.id == "bgm_lazy_theme")
        self.assertEqual((e.kind, e.loop, e.source), ("bgm", True, "self"))

    # ---- テーマのメロディ（ステム）とジングル ----
    def _melody_mod(self):
        import importlib.util
        import sys as _sys
        d = str(SELF_DIR / "self")
        if d not in _sys.path:
            _sys.path.insert(0, d)
        spec = importlib.util.spec_from_file_location("gen_lazy_melody_t", SELF_DIR / "self" / "gen_lazy_melody.py")
        m = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(m)
        return m

    def test_reserved_sounds_are_never_picked_by_cues(self):
        for mood in ("ゆるい", "脱力", "ジングル", "締め", "明るい", "", "なにこれ"):
            self.assertNotIn(self.cat.pick_cue("bgm", mood, "k").id, ("bgm_lazy_theme_melody",))
            for k in ("a", "b", "c", "d", "e"):
                self.assertNotEqual(self.cat.pick_cue("sfx", mood, k).id, "jingle_theme")

    def test_theme_stem_is_same_length_as_the_bed_and_registered(self):
        e = self.cat.by_id["bgm_lazy_theme"]
        self.assertEqual(e.stem, "bgm_lazy_theme_melody")
        self.assertEqual(self.cat.stem_url(e), "/static/sfx/self/bgm_lazy_theme_melody.wav")
        n = []
        for x in ("bgm_lazy_theme", "bgm_lazy_theme_melody"):
            with wave.open(str(SELF_DIR / self.cat.by_id[x].file)) as w:
                n.append(w.getnframes())
        self.assertEqual(n[0], n[1])
        self.assertTrue(self.cat.by_id["bgm_lazy_theme_melody"].reserved)

    def test_validator_rejects_bad_stem_and_theme_jingle(self):
        for mut in (lambda d: next(e for e in d["entries"] if e["id"] == "bgm_lazy_theme").update(stem="bgm_calm"),
                    lambda d: next(e for e in d["entries"] if e["id"] == "bgm_lazy_theme").update(stem="nope"),
                    lambda d: d["theme_jingle"].update(closing="bgm_calm"),
                    lambda d: d["theme_jingle"].update(closing="nope")):
            d = copy.deepcopy(RAW)
            mut(d)
            self.assertTrue(validate_catalog(d, SELF_DIR))

    def test_cue_event_carries_stem_url_for_the_theme(self):
        be = CatalogBackend(self.cat)
        ev = be.handle({"kind": "bgm", "action": "start", "label": "ゆるい", "seg": 0, "line": 1, "t": 0.0})
        self.assertEqual((ev["sfx_id"], ev["stem_url"]), ("bgm_lazy_theme", "/static/sfx/self/bgm_lazy_theme_melody.wav"))
        ev = be.handle({"kind": "bgm", "action": "start", "label": "しみじみ", "seg": 0, "line": 1, "t": 0.0})
        self.assertNotIn("stem_url", ev)

    def test_theme_jingle_replaces_show_start_and_closing_only_when_enabled(self):
        for flag, start, close in ((False, "sting_corner", "chime_close"), (True, "jingle_theme", "jingle_theme")):
            s = make_session()
            s.theme_jingle = flag
            evs = []
            while True:
                r = s.step()
                evs += r["events"]
                if r.get("done"):
                    break
            auto = [e["sfx_id"] for e in evs if e.get("source") == "auto" and e["kind"] == "sfx"]
            self.assertEqual((auto[0], auto[-1]), (start, close), flag)
            self.assertIn("page_turn", auto)

    def test_theme_selection_swaps_bed_stem_and_jingle(self):
        import copy
        base = SfxCatalog(copy.deepcopy(RAW), SELF_DIR)
        self.assertEqual(base.active_theme, "default")
        self.assertEqual(base.pick_cue("bgm", "ゆるい", "k").id, "bgm_lazy_theme")
        for k in "abc":
            c = SfxCatalog(copy.deepcopy(RAW), SELF_DIR, theme=k)
            self.assertEqual(c.active_theme, k)
            e = c.pick_cue("bgm", "ゆるい", "k")
            self.assertEqual((e.id, e.stem), (f"theme_{k}_bed", f"theme_{k}_melody"))
            self.assertEqual(c.stem_url(e), f"/static/sfx/self/theme_{k}_melody.wav")
            self.assertEqual(c.role_entry("show_start", theme=True).id, f"jingle_{k}")
            self.assertEqual(c.role_entry("closing", theme=True).id, f"jingle_{k}")
            self.assertEqual(c.role_entry("segment_change", theme=True).id, "page_turn")
            for mood in ("ゆるい", "脱力", "ジングル", "締め", "明るい", ""):          # 予約された音は cue から選ばれない
                self.assertFalse(c.pick_cue("bgm", mood, "k").reserved and c.pick_cue("bgm", mood, "k").id not in (f"theme_{k}_bed",))
                for kk in ("a", "b", "c"):
                    self.assertFalse(c.pick_cue("sfx", mood, kk).reserved)
        bad = SfxCatalog(copy.deepcopy(RAW), SELF_DIR, theme="zzz")           # 知らない名前は default に戻して理由を残す
        self.assertEqual(bad.active_theme, "default")
        self.assertIn("zzz", bad.theme_error)

    def test_theme_env_var_chooses_the_theme(self):
        import copy
        import os
        old = os.environ.get("TEATENDER_THEME")
        os.environ["TEATENDER_THEME"] = "b"
        try:
            self.assertEqual(SfxCatalog(copy.deepcopy(RAW), SELF_DIR).active_theme, "b")
        finally:
            if old is None:
                os.environ.pop("TEATENDER_THEME", None)
            else:
                os.environ["TEATENDER_THEME"] = old

    def test_validator_rejects_bad_themes(self):
        import copy
        d = copy.deepcopy(RAW); d["themes"]["a"]["bed"] = "ping_soft"
        self.assertTrue(any("themes.a" in x for x in validate_catalog(d, SELF_DIR)))
        d = copy.deepcopy(RAW); d["active_theme"] = "nope"
        self.assertTrue(any("active_theme" in x for x in validate_catalog(d, SELF_DIR)))
        d = copy.deepcopy(RAW); del d["themes"]["default"]
        self.assertTrue(any("default" in x for x in validate_catalog(d, SELF_DIR)))

    def test_variant_wavs_are_clean_synced_and_quiet_enough(self):
        import numpy as np
        for k in "abc":
            data = {}
            for nm in (f"theme_{k}_bed", f"theme_{k}_melody", f"jingle_{k}"):
                with wave.open(str(SELF_DIR / "self" / f"{nm}.wav")) as w:
                    self.assertEqual((w.getframerate(), w.getnchannels(), w.getsampwidth()), (44100, 1, 2))
                    data[nm] = np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16) / 32768.0
                self.assertLess(np.abs(data[nm]).max(), 10 ** (-3 / 20), nm)
                self.assertTrue(np.isfinite(data[nm]).all())
            self.assertEqual(len(data[f"theme_{k}_bed"]), len(data[f"theme_{k}_melody"]))
            self.assertLess(abs(data[f"theme_{k}_bed"][0] - data[f"theme_{k}_bed"][-1]), 0.02)       # ループの継ぎ目
            self.assertLess(abs(data[f"theme_{k}_melody"][0] - data[f"theme_{k}_melody"][-1]), 0.02)
            self.assertTrue(4.0 <= len(data[f"jingle_{k}"]) / 44100 <= 6.0)
            self.assertLess(abs(data[f"jingle_{k}"][-1]), 0.005)                                     # 最後は無音で終わる

    def test_variants_put_acoustic_guitar_and_ukulele_up_front(self):
        """アコギ・ウクレレの層を抜くと、メロディ区間の音が大きく変わる（＝はっきり聞こえている）。しゃべり用の下敷きは別ファイルで、変更なし。"""
        import numpy as np
        m = self._variants_mod()
        for k, fn in (("a", m.stem_a), ("b", m.stem_b), ("c", m.stem_c)):
            sp = m.VARIANTS[k]
            def render(gd, uk):
                old = dict(m.W); m.W.update(gd=gd, uk=uk)
                try:
                    m.set_tempo(sp["bpm"], sp["swing"], sp["seed"] + 100)
                    return fn(sp)
                finally:
                    m.W.clear(); m.W.update(old)
            full = render(m.W["gd"], m.W["uk"])
            for label, other in (("guitar", render(0.0, m.W["uk"])), ("uke", render(m.W["gd"], 0.0))):
                diff = full - other
                act = np.abs(full) > 0.02 * np.abs(full).max()
                lvl = 20 * np.log10(np.sqrt((diff[act] ** 2).mean()) / np.sqrt((full[act] ** 2).mean()))
                self.assertGreater(lvl, -16, (k, label, lvl))          # その層だけで全体の -16dB 以上ある

    def _variants_mod(self):
        import importlib.util
        import sys as _sys
        d = str(SELF_DIR / "self")
        if d not in _sys.path:
            _sys.path.insert(0, d)
        spec = importlib.util.spec_from_file_location("gen_theme_variants_t", SELF_DIR / "self" / "gen_theme_variants.py")
        m = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(m)
        return m

    def test_melody_follows_the_hummable_rules(self):
        m = self._melody_mod()
        notes = m.MELODY
        pitches = [x[4] for x in notes]
        self.assertLessEqual(max(pitches) - min(pitches), 11)                        # 1オクターブ未満
        steps = [abs(b - a) for a, b in zip(pitches, pitches[1:])]
        self.assertLessEqual(sum(1 for d in steps if d >= 5), 1)                     # 跳躍（完全4度以上）は1回だけ
        self.assertGreaterEqual(sum(1 for d in steps if d <= 2) / len(steps), 0.7)   # ほとんど順次進行か同音
        per_bar = [sum(1 for x in notes if x[0] == b) for b in range(8)]
        self.assertTrue(all(2 <= n <= 4 for n in per_bar), per_bar)                  # 1小節 2〜4音（音数が少ない）
        self.assertEqual(pitches[:3], [pitches[12], pitches[13], pitches[14]])       # 冒頭の3音が5小節目で再登場
        self.assertEqual(pitches[-1], 69)                                            # ループの継ぎ目は A4（1小節目の頭の音）
        self.assertEqual(pitches[0], 69)
        self.assertEqual(m.JINGLE[-1][3], 65)                                        # ジングルは主音ファで終わる

    def test_melody_and_jingle_wavs_are_clean_and_quiet_enough(self):
        import array
        for name, lo, hi in (("bgm_lazy_theme_melody.wav", 21.0, 21.7), ("jingle_theme.wav", 4.0, 6.0)):
            with wave.open(str(SELF_DIR / "self" / name)) as w:
                self.assertEqual((w.getnchannels(), w.getsampwidth(), w.getframerate()), (1, 2, 44100))
                a = array.array("h", w.readframes(w.getnframes()))
                sec = w.getnframes() / 44100
            self.assertTrue(lo <= sec <= hi, (name, sec))
            self.assertLess(max(abs(x) for x in a) / 32768, 10 ** (-3 / 20))
            self.assertLess(abs(a[0] - a[-1]) / 32768, 0.002)

    def test_app_gates_the_melody_stem_while_the_ai_speaks(self):
        js = (ROOT / "static" / "app.js").read_text(encoding="utf-8")
        for needle in ("MELODY_OUT = 0.3", "MELODY_IN = 0.8", "MELODY_MIN_SILENCE_MS = 1200", "setMelodyGate(", "stemGate",
                       "ev.stem_url"):
            self.assertIn(needle, js)

    @unittest.skipUnless((ROOT / "demo").is_dir(), "demo/ は試す版（teatender-play）に持ち込まない")
    def test_app_ducks_bgm_deeper_with_lowpass(self):
        js = (ROOT / "static" / "app.js").read_text(encoding="utf-8")
        self.assertIn("DUCK_BGM = 0.25", js)
        self.assertIn("DUCK_SFX = 0.7", js)
        self.assertIn("DUCK_LP_HZ = 900", js)
        self.assertIn('bgmTone.type = "lowpass"', js)
        self.assertIn("bgmTone.frequency.setTargetAtTime(on ? DUCK_LP_HZ : OPEN_LP_HZ", js)
        demo = (ROOT / "demo" / "make_demo.py").read_text(encoding="utf-8")
        self.assertIn("0.9, 0.25, 0.7", demo)

    def test_lazy_theme_wav_is_a_seamless_integer_bar_loop(self):
        import wave as _w
        import numpy as _np
        with _w.open(str(SELF_DIR / "self" / "bgm_lazy_theme.wav") if (SELF_DIR / "self").exists() else str(SELF_DIR / "bgm_lazy_theme.wav")) as w:
            self.assertEqual((w.getframerate(), w.getsampwidth()), (44100, 2))
            x = _np.frombuffer(w.readframes(w.getnframes()), dtype="<i2") / 32768.0
        sec = len(x) / 44100
        self.assertTrue(16 <= sec <= 24.01)
        bpm = json.loads((SELF_DIR / "self" / "levels.json").read_text(encoding="utf-8"))["bgm_lazy_theme"]["bpm"]
        self.assertTrue(76 <= bpm <= 100)
        bars = sec / (4 * 60 / bpm)
        self.assertAlmostEqual(bars, round(bars), places=3)                 # 4/4 の整数小節
        self.assertLessEqual(_np.abs(x).max(), 10 ** (-3 / 20))           # ピーク -3 dBFS 以下
        self.assertLess(abs(x[0] - x[-1]), 0.02)                            # つなぎ目で段差がない

    def test_sfx_mood_to_use(self):
        pick = lambda m, k="1|1": self.cat.pick_cue("sfx", m, k).id
        self.assertEqual(pick("はっと気づく音"), "chime_notice")
        self.assertIn(pick("気まずい間"), ("tone_pause", "tan_drum"))
        self.assertIn(pick("軽い笑い声・あるある"), ("jingle_short", "sting_corner"))
        self.assertEqual(self.cat.pick_cue("sfx", "エンディングの締め", "k").id, "chime_close")

    def test_choice_is_stable_and_never_a_reaction_only_sound(self):
        for kind, moods in (("sfx", ["はっと気づく音", "気まずい間", "ティーカップを置く「カチャ」", "", "軽い笑い声・あるある"]),
                            ("bgm", ["しみじみ", "", "なにこれ", "前向き・明るい"])):
            for m in moods:
                for key in ("0|1|a", "1|2|b", "2|5|c"):
                    first = self.cat.pick_cue(kind, m, key)
                    for _ in range(3):
                        self.assertEqual(SfxCatalog.load().pick_cue(kind, m, key).id, first.id)      # 毎回同じ
                    self.assertEqual(first.kind, kind)
                    if kind == "sfx":
                        self.assertNotEqual(first.use, ["反応"])

    def test_bgm_choice_ignores_position_so_a_repeated_mood_keeps_the_same_pad(self):
        self.assertEqual({self.cat.pick_cue("bgm", "なにこれ", k).id for k in ("1|1", "2|9", "3|4")}.__len__(), 1)

    def test_real_scripts_resolve_every_cue(self):
        d = ROOT / "scripts_json"
        files = sorted(d.glob("*-01.json")) if d.is_dir() else []
        if not files:
            self.skipTest("台本JSONがありません")
        for p in files:
            s = NarratorSession(parse_json_script(json.loads(p.read_text(encoding="utf-8"))), backend=CatalogBackend(self.cat), sfx_catalog=self.cat)
            s.opening()
            while not s.step().get("done"):
                pass
            cues = [e for e in s.engine.events if e["kind"] in ("sfx", "bgm") and e.get("action", "start") == "start"]
            self.assertTrue(cues, p.name)
            for e in cues:
                self.assertIn(e["sfx_id"], self.cat.by_id, (p.name, e["label"]))
                self.assertTrue((SELF_DIR / e["file"]).is_file())
                self.assertTrue(e["url"].startswith("/static/sfx/self/"))

    def test_session_plays_cues_auto_sounds_and_bgm_fades(self):
        s = make_session()
        evs = []
        while True:
            r = s.step()
            evs += r["events"]
            if r.get("done"):
                break
        auto = [(e["role"], e["sfx_id"]) for e in evs if e.get("source") == "auto"]
        self.assertEqual(auto, [("show_start", "sting_corner"), ("segment_change", "page_turn"), ("segment_change", "page_turn"), ("closing", "chime_close")])
        bgm = [e["sfx_id"] for e in evs if e["kind"] == "bgm" and e["action"] == "start"]
        self.assertEqual(bgm, ["bgm_nostalgic", "bgm_nostalgic", "bgm_bright"])
        acts = [e["action"] for e in evs if e["kind"] == "bgm" and e["action"] != "start"]
        self.assertEqual(acts, ["segment_dip", "segment_dip", "fade_out"])       # 区切りで下げて戻す ×2、締めでフェードアウト
        # 締めの前にBGMを消し、その順で鳴る
        kinds = [(e["kind"], e.get("action") or e.get("sfx_id")) for e in evs if e["kind"] in ("sfx", "bgm")]
        self.assertLess(kinds.index(("bgm", "fade_out")), kinds.index(("sfx", "chime_close")))
        cue_sfx = [e["sfx_id"] for e in evs if e["kind"] == "sfx" and e.get("source") == "cue"]
        self.assertEqual(len(cue_sfx), 2)
        self.assertEqual(cue_sfx[0], "chime_notice")

    def test_without_catalog_nothing_changes(self):
        s = make_session(catalog=False)
        evs = []
        while True:
            r = s.step()
            evs += r["events"]
            if r.get("done"):
                break
        self.assertFalse([e for e in evs if e.get("sfx_id") or e.get("source") == "auto"])


class ReactionSfx(unittest.TestCase):
    def setUp(self):
        self.cat = SfxCatalog.load()

    def test_validate_reaction_only_accepts_the_shortlist(self):
        ok = self.cat.reaction_ids()
        self.assertEqual(set(ok), {"ping_soft", "ping_up", "ping_bright", "ping_low"})
        for good in ok:
            self.assertEqual(self.cat.validate_reaction(good), good)
        self.assertEqual(self.cat.validate_reaction(" ping_up "), "ping_up")
        for bad in ("chime_close", "bgm_calm", "page_turn", "ping_zzz", "../../app.py", "ping_up; rm -rf", "", None, 7, ["ping_up"], {"id": "ping_up"}, "PING_UP"):
            self.assertIsNone(self.cat.validate_reaction(bad), bad)

    def test_resolve_reaction_paths(self):
        r = self.cat.resolve_reaction
        self.assertEqual(r("ping_up", "on_topic", True), ("ping_up", "ai"))
        self.assertEqual(r("explosion", "on_topic", True), ("ping_soft", "ai_invalid"))        # 無効 → 既定のやわらかいピン
        self.assertEqual(r("bgm_calm", "tangent", True), ("ping_soft", "ai_invalid"))          # 反応リストに無いIDは使わない
        self.assertEqual(r(123, "tangent", True), ("ping_soft", "ai_invalid"))
        self.assertEqual(r("none", "on_topic", True), (None, "ai_none"))
        self.assertEqual(r(None, "tangent", True), ("ping_low", "class"))                       # null・省略 → クラスに応じて
        self.assertEqual(r(None, "pickup_reply", False), ("ping_up", "class"))                  # モック
        self.assertEqual(r(None, "on_topic", False), ("ping_bright", "class"))
        self.assertEqual(r(None, "end", False), (None, "class"))
        self.assertEqual(r(None, "declined", False), (None, "class"))

    def test_parse_decision_keeps_optional_sfx(self):
        self.assertNotIn("sfx", lp.parse_decision('{"class":"tangent","reply":"雨ですね。"}'))
        self.assertEqual(lp.parse_decision('{"class":"tangent","reply":"雨ですね。","sfx":"ping_low"}')["sfx"], "ping_low")
        self.assertIsNone(lp.parse_decision('{"class":"tangent","reply":"雨ですね。","sfx":null}')["sfx"])
        self.assertEqual(lp.parse_decision('{"class":"tangent","reply":"雨ですね。","sfx":["a"]}')["sfx"], "['a']")     # 文字列以外は無効なIDとして残す

    def interrupt(self, http, text="昔の歌の話です", pickup=True):
        s = make_session(http)
        run_until_pickup(s) if pickup else s.step()
        return s, s.interrupt(text)

    def test_valid_ai_sfx_is_played_in_the_same_single_call(self):
        http = FakeHTTP(dec(sfx="ping_bright"))
        s, res = self.interrupt(http)
        self.assertEqual(len(http.calls), 1)                                        # 追加の呼び出しなし
        ctx = json.loads(http.calls[0]["contents"][0]["parts"][0]["text"])
        self.assertEqual([c["id"] for c in ctx["sfx_choices"]], self.cat.reaction_ids())     # 反応ショートリストだけを渡す
        self.assertIn("sfx", http.calls[0]["systemInstruction"]["parts"][0]["text"])
        ev = sfx_events(res)
        self.assertEqual([e["sfx_id"] for e in ev], ["ping_bright"])
        self.assertEqual(ev[0]["url"], "/static/sfx/self/ping_bright.wav")
        self.assertEqual(res["interrupt"]["sfx"]["how"], "ai")

    def test_invalid_ai_sfx_is_rejected_and_default_ping_plays(self):
        for bad in ("chime_close", "boom", "../../etc/passwd", "bgm_calm"):
            http = FakeHTTP(dec(sfx=bad))
            s, res = self.interrupt(http)
            self.assertEqual([e["sfx_id"] for e in sfx_events(res)], ["ping_soft"], bad)
            self.assertEqual(res["interrupt"]["sfx"]["how"], "ai_invalid")
            self.assertEqual(res["interrupt"]["sfx"]["ai_raw"], bad[:40])
            for e in res["events"]:                                                  # 未知のIDは、イベントにも画面にも出ない
                self.assertNotIn(bad, json.dumps(e, ensure_ascii=False))

    def test_missing_or_null_sfx_uses_class_and_none_means_silence(self):
        s, res = self.interrupt(FakeHTTP(dec()), pickup=False)
        self.assertEqual([e["sfx_id"] for e in sfx_events(res)], ["ping_bright"])    # on_topic の既定（問いかけの途中ではない）
        self.assertEqual(res["interrupt"]["sfx"]["how"], "class")
        s, res = self.interrupt(FakeHTTP(dec(sfx=None)))
        self.assertEqual(res["interrupt"]["sfx"]["how"], "class")
        s, res = self.interrupt(FakeHTTP(dec(sfx="none")))
        self.assertEqual(sfx_events(res), [])
        self.assertEqual(res["interrupt"]["sfx"]["how"], "ai_none")

    def test_llm_failure_falls_back_to_class_sound(self):
        s, res = self.interrupt(FakeHTTP((500, {}, b"{}")))
        self.assertEqual(res["ai"]["state"], "fallback")
        self.assertEqual([e["sfx_id"] for e in sfx_events(res)], ["ping_up"])        # 問いかけへの答え → ping_up（台本のみでも音は鳴る）

    def test_mock_picks_by_class(self):
        s = make_session()
        run_until_pickup(s)
        self.assertEqual([e["sfx_id"] for e in sfx_events(s.interrupt("昔の歌の話です"))], ["ping_up"])      # at ask
        s.step()
        got = sfx_events(s.interrupt("歌詞が好きです"))
        self.assertEqual([e["sfx_id"] for e in got], ["ping_bright"])
        t = make_session()
        t.step()
        got = sfx_events(t.interrupt("今日は夕飯が楽しみです"))        # 台本と関係ない
        self.assertEqual(t.interrupts[-1]["class"], "tangent")
        self.assertEqual([e["sfx_id"] for e in got], ["ping_low"])

    def test_reaction_sounds_are_rate_limited(self):
        s = make_session()
        s.step()
        for text in ("昔の歌の話です", "歌詞が好きです", "また歌の話です"):
            res = s.interrupt(text)
        self.assertEqual(sfx_events(res), [])                                   # 1分に2回まで（cue_guard）
        self.assertEqual(res["interrupt"]["sfx"]["blocked"], "filtered")

    def test_heavy_topic_stays_silent(self):
        s = make_session()
        s.step()
        res = s.interrupt("葬儀の話をしてもいいですか")
        self.assertEqual(sfx_events(res), [])


class SoundLogging(unittest.TestCase):
    def run_show(self, s):
        run_until_pickup(s)
        s.interrupt("昔の歌の話です")
        while not s.step().get("done"):
            pass

    def test_per_segment_log_has_seg_id_sfx_id_and_time(self):
        s = make_session(FakeHTTP(dec(sfx="ping_up")))
        self.run_show(s)
        log = s.timing_log()
        by_seg = {e["seg_id"]: e for e in log["segments"]}
        self.assertEqual([x["sfx_id"] for x in by_seg["s1"]["sounds"]], ["sting_corner", "bgm_nostalgic", "chime_notice", "ping_up"])
        self.assertEqual([x["sfx_id"] for x in by_seg["s2"]["sounds"]], ["page_turn", "tone_pause" if by_seg["s2"]["sounds"][1]["sfx_id"] == "tone_pause" else "tan_drum", "bgm_nostalgic"])
        for e in log["segments"]:
            for x in e["sounds"]:
                self.assertEqual(x["seg_id"], e["seg_id"])
                self.assertIsInstance(x["at_sec"], float)
                self.assertGreaterEqual(x["at_sec"], e["start_sec"])
                self.assertIn(x["source"], ("cue", "auto", "reaction"))
        flat = log["sound_events"]
        self.assertEqual(len(flat), sum(len(e["sounds"]) for e in log["segments"]))
        self.assertEqual([x["n"] for x in flat], sorted(x["n"] for x in flat))
        self.assertEqual([x["at_sec"] for x in flat if x["seg_id"] == "s1"], sorted(x["at_sec"] for x in flat if x["seg_id"] == "s1"))
        self.assertIn(flat[-1]["sfx_id"], ("chime_close",))      # 最後は締めの音（closing 区間）
        self.assertTrue(flat[-1]["seg_id"].startswith("seg"))
        # 反応の音は、割り込まれた区間のログに入る
        self.assertEqual([x["source"] for x in by_seg["s1"]["sounds"] if x["sfx_id"] == "ping_up"], ["reaction"])

    def test_csv_has_sounds_column(self):
        s = make_session()
        self.run_show(s)
        import csv, io
        rows = list(csv.DictReader(io.StringIO(s.timing_csv())))
        self.assertIn("sounds", rows[0])
        r1 = next(r for r in rows if r["seg_id"] == "s1")
        self.assertIn("sting_corner@", r1["sounds"])
        self.assertIn("chime_notice@", r1["sounds"])

    def test_ack_marks_played_and_muted(self):
        s = make_session()
        run_until_pickup(s)
        sounds = s.timing_log()["sound_events"]
        self.assertTrue(all(x["played"] is None for x in sounds))
        self.assertTrue(s.ack_sound(sounds[0]["n"], True))
        self.assertTrue(s.ack_sound(sounds[1]["n"], False))
        self.assertFalse(s.ack_sound(9999, True))
        after = {x["n"]: x["played"] for x in s.timing_log()["sound_events"]}
        self.assertEqual((after[sounds[0]["n"]], after[sounds[1]["n"]]), (True, False))
        self.assertIn("(muted)", s.timing_csv())

    def test_no_sound_without_catalog_means_empty_log(self):
        s = make_session(catalog=False)
        self.run_show(s)
        self.assertEqual(s.timing_log()["sound_events"], [])


class AppRoutes(unittest.TestCase):
    def serve(self, state):
        sock = socket.socket(); sock.bind(("127.0.0.1", 0)); port = sock.getsockname()[1]; sock.close()
        srv = ThreadingHTTPServer(("127.0.0.1", port), app.make_handler(state))
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        return f"http://127.0.0.1:{port}"

    def post(self, base, path, body):
        req = urllib.request.Request(base + path, data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req) as r:
            return json.loads(r.read())

    def get(self, base, path):
        with urllib.request.urlopen(base + path) as r:
            return r.status, r.headers.get("Content-Type"), r.read()

    def test_static_audio_catalog_and_ack_endpoint(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "t.json").write_text(json.dumps(SCRIPT, ensure_ascii=False), encoding="utf-8")
            (Path(d) / "manifest.json").write_text(json.dumps({"scripts": [{"file": "t.json", "status": "使用OK"}]}), encoding="utf-8")
            with mock.patch.object(app, "JSON_SCRIPTS_DIR", Path(d)), mock.patch.object(app, "LOG_DIR", Path(d) / "logs"):
                base = self.serve(app.AppState())
                st = json.loads(self.get(base, "/api/status")[2])
                self.assertTrue(st["sfx"]["enabled"])
                self.assertEqual(st["sfx"]["count"], 64)
                self.assertEqual(st["sfx"]["scene_profile"], "dandy")
                self.assertEqual(st["sfx"]["music_mode"], "scenes")
                code, ctype, raw = self.get(base, "/static/sfx/self/ping_soft.wav")
                self.assertEqual((code, raw[:4]), (200, b"RIFF"))
                self.assertIn("audio", ctype)
                self.assertEqual(json.loads(self.get(base, "/static/sfx/catalog.json")[2])["version"], 1)
                self.assertEqual(self.get(base, "/static/sfx/catalog.html")[0], 200)
                r = self.post(base, "/api/start", {"engine": "narrator", "script": "t.json", "llm": "mock"})
                sid = r["session_id"]
                nxt = self.post(base, "/api/next", {"session_id": sid})
                snd = [e for e in nxt["events"] if e.get("sound_n")]
                self.assertTrue(snd)
                self.assertEqual(snd[0]["sfx_id"], "jingle_dandy_a")        # シーン選曲（標準＝dandy）：番組の頭はダンディー版ジングルD1
                ack = self.post(base, "/api/sound_ack", {"session_id": sid, "n": snd[0]["sound_n"], "played": True})
                self.assertTrue(ack["ok"])
                log = json.loads(self.get(base, f"/api/sessions/{sid}/log.json")[2])
                self.assertTrue(log["sound_events"][0]["played"])
                with self.assertRaises(Exception):
                    self.post(base, "/api/sound_ack", {"session_id": sid, "n": "x", "played": True})

    def test_broken_catalog_does_not_stop_the_app(self):
        with mock.patch("narrator.sfx_catalog.DEFAULT_CATALOG", ROOT / "nope" / "catalog.json"):
            st = app.AppState()
            self.assertIsNone(st.sfx_catalog)
            self.assertFalse(st.status()["sfx"]["enabled"])


if __name__ == "__main__":
    unittest.main()
