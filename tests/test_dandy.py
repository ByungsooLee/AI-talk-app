"""低くて深い男性ラジオ声（Algieba）向けの調整（ダンディー版テーマ D1/D2・選曲プロファイル dandy・アプリのダッキングのハイパス）のテスト。
音は聴けないので、測れるもの（帯域のエネルギー・ファイルの整合・設定の検証・選曲の決まり方・app.js の配線）を確かめる。"""
import copy
import importlib.util
import json
import os
import sys
import unittest
import wave
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from narrator import SfxCatalog  # noqa: E402
from narrator.json_script import load_json_script, parse_json_script  # noqa: E402
from narrator.sfx_catalog import validate_catalog  # noqa: E402
from tests.test_sfx import SCRIPT  # noqa: E402
from tests.test_scenes import REAL_SCRIPTS, music_events, run  # noqa: E402

SFX = ROOT / "static" / "sfx"
SELF = SFX / "self"
RAW = json.loads((SFX / "catalog.json").read_text(encoding="utf-8"))
DANDY_BEDS = ("dandy_a_bed", "dandy_b_bed")


def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    m = importlib.util.module_from_spec(spec)
    sys.path.insert(0, str(Path(path).parent))
    try:
        spec.loader.exec_module(m)
    finally:
        sys.path.pop(0)
    return m


def read(p):
    with wave.open(str(p)) as w:
        sr, n = w.getframerate(), w.getnframes()
        x = np.frombuffer(w.readframes(n), dtype="<i2") / 32768.0
    return x, sr


def band_db(x, sr, lo, hi):
    f = np.fft.rfftfreq(len(x), 1 / sr)
    y = np.fft.irfft(np.fft.rfft(x) * ((f >= lo) & (f < hi)), len(x))
    return 20 * np.log10(np.sqrt(np.mean(y ** 2)) + 1e-12)


class Profiles(unittest.TestCase):
    def test_dandy_is_the_default_profile_and_classic_is_the_fallback(self):
        cat = SfxCatalog.load()
        self.assertEqual((cat.scene_profile, cat.scene_mode), ("dandy", True))
        self.assertEqual(SfxCatalog.load(scene_profile="classic").scenes, RAW["scenes"])              # classic ＝ 従来の scenes そのまま
        self.assertEqual(SfxCatalog.load(scene_profile="classic").scene_profile, "classic")
        bad = SfxCatalog.load(scene_profile="nope")
        self.assertEqual(bad.scene_profile, "classic")
        self.assertIn("nope", bad.scene_profile_error)

    def test_env_var_chooses_the_profile_and_theme_env_still_wins(self):
        old = {k: os.environ.get(k) for k in ("TEATENDER_SCENE_PROFILE", "TEATENDER_THEME")}
        try:
            os.environ.pop("TEATENDER_THEME", None)
            os.environ["TEATENDER_SCENE_PROFILE"] = "classic"
            self.assertEqual(SfxCatalog.load().scene_profile, "classic")
            os.environ.pop("TEATENDER_SCENE_PROFILE")
            os.environ["TEATENDER_THEME"] = "dandy_a"                                              # 1テーマ固定（従来のしくみ）はプロファイルより優先
            c = SfxCatalog.load()
            self.assertFalse(c.scene_mode)
            self.assertEqual((c.active_theme, c.themes["dandy_a"]["bed"], c.themes["dandy_a"]["jingle"]), ("dandy_a", "dandy_a_bed", "jingle_dandy_a"))
        finally:
            for k, v in old.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v

    def test_validator_checks_every_profile(self):
        def bad(fn, word):
            d = copy.deepcopy(RAW); fn(d)
            errs = validate_catalog(d, SFX)
            self.assertTrue(any(word in x for x in errs), (word, errs))
        self.assertEqual(validate_catalog(RAW, SFX), [])
        bad(lambda d: d["scene_profiles"]["dandy"]["moods"][0]["bed"].append("bgm_lazy_theme_v1"), "gap_only")   # しゃべりの下に gap_only は置けない
        bad(lambda d: d["scene_profiles"]["dandy"]["open"].__setitem__("bed", "theme_c_bed"), "scene_profiles.dandy")
        bad(lambda d: d["scene_profiles"]["dandy"]["moods"][0]["jingles"].append("nope"), "nope")
        bad(lambda d: d.__setitem__("active_scene_profile", "zzz"), "active_scene_profile")
        bad(lambda d: d["scene_profiles"].__setitem__("classic", {}), "classic")

    def test_dandy_beds_under_speech_are_only_the_bass_free_beds(self):
        cat = SfxCatalog.load()
        sc = cat.scenes
        beds = {sc["open"]["bed"]} | {b for m in sc["moods"] + [sc["default"]] for b in m["bed"]}
        self.assertEqual(beds, set(DANDY_BEDS))
        for b in beds:
            e = cat.by_id[b]
            self.assertEqual((e.speech, e.stem, e.reserved), ("safe", b.replace("_bed", "_melody"), True))
        # 古い A/B/C・v1〜v5 は、声のないすき間（ジングル・すき間BGM）で引き続き使い分ける
        seen = {j for m in sc["moods"] + [sc["default"]] for j in m["jingles"]} | {m["gap"] for m in sc["moods"] if m.get("gap")} | {sc["closing"]["gap"]}
        for old in ("jingle_a", "jingle_b", "jingle_c", "jingle_theme", "theme_c_bed", "bgm_lazy_theme_v1", "bgm_lazy_theme_v2", "bgm_lazy_theme_v3", "bgm_lazy_theme_v5"):
            self.assertIn(old, seen)

    def test_show_open_and_closing_with_the_dandy_profile(self):
        for sc in [parse_json_script(SCRIPT)] + [load_json_script(p) for p in REAL_SCRIPTS]:
            s, steps = run(sc)
            evs = music_events(steps)
            seq = [(e["kind"], e.get("action"), e["sfx_id"], e.get("role")) for e in evs]
            self.assertEqual(seq[0], ("sfx", None, "jingle_dandy_a", "show_start"))
            self.assertEqual(seq[1], ("bgm", "start", "dandy_a_bed", "scene_bed"))
            self.assertTrue(evs[1]["stem_url"].endswith("dandy_a_melody.wav"))
            self.assertEqual(seq[-1], ("sfx", None, "jingle_dandy_a", "closing"))
            self.assertEqual([x for x in seq if x[3] == "pre_closing"], [("bgm", "gap", "bgm_lazy_theme_v1", "pre_closing")])
            for e in evs:                                                                   # 下敷きは safe だけ・gap は gap_only でもよいが声の下には出ない（action=gap のみ）
                if e["kind"] == "bgm" and e.get("action") == "start":
                    self.assertIn(e["sfx_id"], DANDY_BEDS)
            for e in evs:
                if e["kind"] == "bgm" and e.get("speech") == "gap_only":
                    self.assertEqual(e.get("action"), "gap")

    def test_classic_profile_still_plays_the_old_beds(self):
        cat = SfxCatalog.load(scene_profile="classic")
        for sc in REAL_SCRIPTS[:2]:
            s, steps = run(load_json_script(sc), cat)
            beds = {e["sfx_id"] for e in music_events(steps) if e["kind"] == "bgm" and e.get("action") == "start"}
            self.assertTrue(beds and not (beds & set(DANDY_BEDS)))


class Files(unittest.TestCase):
    def test_beds_stems_and_jingles_are_in_sync_and_loop_cleanly(self):
        for k in "ab":
            bed, sr = read(SELF / f"dandy_{k}_bed.wav"); stem, sr2 = read(SELF / f"dandy_{k}_melody.wav"); jin, sr3 = read(SELF / f"jingle_dandy_{k}.wav")
            self.assertEqual((len(bed), sr), (len(stem), sr2))
            self.assertLess(abs(bed[0] - bed[-1]), 0.02); self.assertLess(abs(stem[0] - stem[-1]), 0.02)       # ループの継ぎ目
            self.assertTrue(4.0 <= len(jin) / sr3 <= 6.0)
            for x in (bed, stem, jin):
                self.assertLess(np.abs(x).max(), 0.7)                                                          # ピークは -3dBFS 以下
            self.assertLess(abs(float(bed.mean())), 0.001)

    def test_bed_has_no_low_end_and_the_voice_band_is_not_louder_than_v6(self):
        v6, sr = read(SELF / "bgm_lazy_theme.wav")
        ref = {"low": band_db(v6, sr, 80, 300), "mid": band_db(v6, sr, 300, 1000), "hi": band_db(v6, sr, 1000, 4000)}
        for b in DANDY_BEDS:
            x, sr = read(SELF / f"{b}.wav")
            self.assertLess(band_db(x, sr, 80, 300), ref["low"] - 30, b)             # 80〜300Hz は v6 より 30dB 以上小さい
            self.assertLess(band_db(x, sr, 20, 150), -70, b)                          # ベース・キックなし
            self.assertLessEqual(band_db(x, sr, 300, 1000), ref["mid"] + 0.5, b)      # 聞き取りの帯域は v6 より大きくしない
            self.assertLessEqual(band_db(x, sr, 1000, 4000), ref["hi"] - 0.5, b)

    def test_stem_keeps_the_bass_and_punch_that_the_bed_gave_up(self):
        for k in "ab":
            stem, sr = read(SELF / f"dandy_{k}_melody.wav")
            bed, _ = read(SELF / f"dandy_{k}_bed.wav")
            self.assertGreater(band_db(stem, sr, 60, 250), band_db(bed, sr, 60, 250) + 25)     # 低音はステム側（しゃべり中は消える）

    def test_levels_json_records_the_new_themes(self):
        lv = json.loads((SELF / "levels.json").read_text(encoding="utf-8"))
        self.assertEqual(lv["dandy_a"]["bpm"], 88); self.assertEqual(lv["dandy_b"]["bpm"], 104)
        self.assertEqual(lv["dandy_a"]["melody_non_chord_tones_on_strong_beats"], [])
        for r in lv["dandy_b"]["melody_non_chord_tones_on_strong_beats"]:                        # 外れた音は9度（テンション）だけ
            bar, beat, m, name = r
            nine = {"C7": 2, "Bb7": 0}[name]
            self.assertEqual(m % 12, nine)

    def test_generator_is_deterministic(self):
        gen = load_module("gen_theme_dandy_t", SELF / "gen_theme_dandy.py")
        a = gen.build_bed(gen.VARIANTS["a"]); b = gen.build_bed(gen.VARIANTS["a"])
        self.assertTrue(np.array_equal(a, b))
        self.assertEqual(len(a), len(read(SELF / "dandy_a_bed.wav")[0]))


@unittest.skipUnless((ROOT / "demo").is_dir(), "demo/ は試す版（teatender-play）に持ち込まない")
class Masking(unittest.TestCase):
    """Algieba（Gemini TTS）のサンプルと重ねたときの 声÷音楽 (dB)。大きいほど声が勝つ。"""
    @classmethod
    def setUpClass(cls):
        cls.dm = load_module("dandy_metrics_t", ROOT / "demo" / "dandy_metrics.py")

    def test_voice_samples_exist(self):
        for l in ("ja", "en"):
            x, sr = read(ROOT / "demo" / "voice_samples" / f"algieba_{l}.wav")
            self.assertTrue(14 < len(x) / sr < 20)

    def test_new_beds_beat_every_old_bed_in_the_chest_band_and_keep_the_speech_band(self):
        cat = {e["id"]: e for e in RAW["entries"]}
        olds = ("bgm_lazy_theme", "theme_a_bed", "theme_b_bed", "bgm_nostalgic")
        for lang in ("ja", "en"):
            old = {o: self.dm.measure(SFX / cat[o]["file"], lang) for o in olds}
            for b in DANDY_BEDS:
                new = self.dm.measure(SFX / cat[b]["file"], lang)
                for cond in new:
                    for o in olds:
                        self.assertGreater(new[cond]["80-300Hz"], old[o][cond]["80-300Hz"] + 20, (lang, b, cond, o))      # 胸の響き帯域は 20dB 以上あく
                self.assertGreater(new["ダッキングなし"]["1-4kHz"], 15.0, (lang, b))                                       # 聞き取りの帯域：ダッキングなしでも声が 15dB 以上勝つ
                self.assertGreater(new["ダッキング新(+HP240)"]["1-4kHz"], 30.0, (lang, b))
                self.assertGreater(new["ダッキング新(+HP240)"]["80-300Hz"], new["ダッキング従来(0.25倍+LP900)"]["80-300Hz"], (lang, b))   # ハイパスで悪化しない

    def test_with_the_melody_stem_leak_included_the_chest_band_is_still_much_clearer(self):
        """声が始まる瞬間のステムの漏れ（ゲートが閉じるまでの 0.3 秒）を含め、曲の12か所から声を始めた平均と最悪で比べる。"""
        v6 = self.dm.measure_with_stem(SELF / "bgm_lazy_theme.wav", SELF / "bgm_lazy_theme_melody.wav", "ja", "old", n_offsets=12)
        abs_ = self.dm.measure_with_stem(SELF / "theme_b_bed.wav", SELF / "theme_b_melody.wav", "ja", "old", n_offsets=12)
        for k in "ab":
            new = self.dm.measure_with_stem(SELF / f"dandy_{k}_bed.wav", SELF / f"dandy_{k}_melody.wav", "ja", "new", n_offsets=12)
            self.assertGreater(new["80-300Hz"]["最悪"], v6["80-300Hz"]["平均"] + 8, k)          # 胸の響き帯域：最悪でも旧の平均より 8dB 以上あく
            self.assertGreater(new["1-4kHz"]["平均"], 22.0, k)                                  # 聞き取りの帯域：平均で声が 22dB 以上勝つ
            self.assertGreater(new["1-4kHz"]["最悪"], 17.0, k)
            self.assertGreater(new["1-4kHz"]["平均"], v6["1-4kHz"]["平均"] - 6, k)              # 旧（v6：ステムが軽い）より 6dB 以上は悪くならない
            self.assertGreater(new["1-4kHz"]["平均"], abs_["1-4kHz"]["平均"], k)                # 従来のテーマ A/B（ステムが -22dB）よりは漏れが小さい

    def test_app_duck_highpass_helps_old_beds_too(self):
        cat = {e["id"]: e for e in RAW["entries"]}
        for o in ("bgm_lazy_theme", "theme_a_bed", "bgm_lazy_theme_v4" if "bgm_lazy_theme_v4" in cat else "bgm_calm"):
            m = self.dm.measure(SFX / cat[o]["file"], "ja")
            self.assertGreater(m["ダッキング新(+HP240)"]["80-300Hz"], m["ダッキング従来(0.25倍+LP900)"]["80-300Hz"] + 3, o)
            self.assertEqual(m["ダッキング新(+HP240)"]["1-4kHz"], m["ダッキング従来(0.25倍+LP900)"]["1-4kHz"])      # 1〜4kHz は変えない


class AppWiring(unittest.TestCase):
    def test_app_js_adds_a_highpass_only_while_narrating(self):
        js = (ROOT / "static" / "app.js").read_text(encoding="utf-8")
        for needle in ("DUCK_HP_HZ = 240", "OPEN_HP_HZ = 20", 'bgmHP.type = "highpass"', "bgmTone.connect(bgmHP); bgmHP.connect(bgmDuck)",
                       "bgmHP.frequency.setTargetAtTime(on ? DUCK_HP_HZ : OPEN_HP_HZ", "bgmHP.frequency.value = on ? DUCK_HP_HZ : OPEN_HP_HZ"):
            self.assertIn(needle, js)
        self.assertIn("DUCK_LP_HZ = 900", js)                          # 従来のローパスはそのまま


if __name__ == "__main__":
    unittest.main()
