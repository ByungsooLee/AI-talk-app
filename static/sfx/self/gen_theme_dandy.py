#!/usr/bin/env python3
"""ダンディー版テーマ D1 / D2（低くて深い男性ラジオ声 "Algieba" に合わせて調整した下敷き＋メロディのステム＋ジングル）。完全オリジナル（既存曲の引用・模倣・分析なし）。numpy + wave のみ、乱数の種は固定。
過去版（v1〜v6・A/B/C）は変えず、新しいファイルを足すだけ。

声の特徴（Algieba・日本語/英語サンプルの測定）：基音 約100Hz、胸の響き 100〜300Hz、聞き取りの帯域 1〜4kHz。
下敷き（しゃべりの下で鳴る）の作り方：
  * 低音を持たない：ベース・キックは下敷きに入れない（ステム側＝しゃべっていない間だけ）。下敷き全体を 280Hz の2次ハイパスで削る（80〜300Hz を声にあける）
  * ウクレレの高いボイシング（294Hz〜）のやわらかいコンピング＋エレピ風のコード（ジャジーな7th／maj7）。ノイズ系の音（ブラシ・シェイカー）なし
  * 1〜4kHz は従来より深い -6.5dB、上は 4.5kHz で丸める
  * アプリ側でもしゃべり中は下敷きに 240Hz のハイパスを足す（static/app.js の DUCK_HP_HZ）
D1「スモーキー・シャッフル」 88BPM・Aメジャー・シャッフル（スウィング強め）：Amaj7 → F#m7 → Bm7 → E7 の夜のラジオ。メロディは3音の上り「ド#・ミ・ファ#」を3回
D2「サンセット・ストロール」 104BPM・E♭メジャー・軽いボサ風：Ebmaj7 → Cm7 → Fm7 → Bb7。シンコペの出だしから6度の跳躍で、明るく散歩するように
実行: python3 gen_theme_dandy.py  （gen_theme_variants.py・gen_lazy_theme.py の楽器・テープ・部屋鳴きを使う）"""
import json
import numpy as np

import gen_lazy_theme as g
import gen_theme_variants as gv

SR, OUT = g.SR, g.OUT
SEED0 = 20261216
HP_HZ = 280.0
STEM_RMS_DB = -24.0     # ステムは鳴っているときのRMS。v6 のステム（-24）と同じ。A/B/C は -22 で、しゃべり始めの 0.3 秒の漏れが大きかったので少し下げた（下敷きは -32 なので、ステムは下敷きより約8dB大きい）

# ウクレレ風のボイシング（gv.uke は +12 して鳴らす）。ジャジーな7th／maj7
gv.V.update({
    "Amaj7": [57, 61, 64, 68], "F#m7": [54, 57, 61, 64], "Bm7": [50, 54, 57, 59], "E7": [52, 56, 59, 62], "C#m7": [52, 56, 59, 61], "A6": [57, 61, 64, 66],
    "Ebmaj7": [55, 58, 62, 63], "Cm7": [51, 55, 58, 60], "Fm7": [53, 56, 60, 63], "Bb7": [50, 53, 56, 58], "Gm7": [55, 58, 62, 65], "C7": [52, 55, 58, 60],
})
gv.ROOT.update({"Amaj7": 45, "F#m7": 42, "Bm7": 47, "E7": 40, "C#m7": 49, "A6": 45, "Ebmaj7": 39, "Cm7": 36, "Fm7": 41, "Bb7": 46, "Gm7": 43, "C7": 36})
PCS = {"Amaj7": (9, 1, 4, 8), "F#m7": (6, 9, 1, 4), "Bm7": (11, 2, 6, 9), "E7": (4, 8, 11, 2), "C#m7": (1, 4, 8, 11), "A6": (9, 1, 4, 6),
       "Ebmaj7": (3, 7, 10, 2), "Cm7": (0, 3, 7, 10), "Fm7": (5, 8, 0, 3), "Bb7": (10, 2, 5, 8), "Gm7": (7, 10, 2, 5), "C7": (0, 4, 7, 10)}

# lead: (小節, 拍, 長さ拍, MIDI, しゃくり元, ずり下げ先, 強さ)
D1_LEAD = [
    (0, .5, .5, 73, None, None, 1), (0, 1.0, .5, 76, None, None, 1), (0, 1.5, .5, 78, None, None, 1), (0, 2.0, 1.5, 76, None, None, 1),
    (1, .5, .5, 73, None, None, .9), (1, 1.0, .5, 71, None, None, .9), (1, 1.5, .5, 69, None, None, .9), (1, 2.0, 1.5, 66, None, None, .9),
    (2, .5, .5, 74, None, None, 1), (2, 1.0, .5, 78, None, None, 1), (2, 1.5, .5, 81, None, None, 1.1), (2, 2.0, 1.5, 78, None, None, 1),
    (3, .5, .5, 76, None, None, .9), (3, 1.0, .5, 74, None, None, .9), (3, 1.5, .5, 71, None, None, .9), (3, 2.0, 1.5, 68, None, None, .9),
    (4, .5, .5, 73, None, None, 1), (4, 1.0, .5, 76, None, None, 1), (4, 1.5, .5, 78, None, None, 1), (4, 2.0, 1.0, 81, 78, None, 1.2), (4, 3.0, .5, 78, None, None, 1),
    (5, .5, .5, 76, None, None, 1), (5, 1.0, .5, 73, None, None, 1), (5, 1.5, .5, 76, None, None, 1), (5, 2.0, 1.5, 80, None, None, 1.1),
    (6, .5, .5, 78, None, None, 1), (6, 1.0, .5, 76, None, None, 1), (6, 1.5, .5, 74, None, None, 1), (6, 2.0, .5, 71, None, None, 1), (6, 3.0, .5, 68, None, None, 1),
    (7, .5, .5, 76, None, None, .9), (7, 1.0, .5, 73, None, None, .9), (7, 2.0, 2.0, 69, None, None, .9),
]
D2_LEAD = [
    (0, .5, .5, 75, None, None, 1), (0, 1.5, .5, 79, None, None, 1.05), (0, 2.5, .5, 77, None, None, 1), (0, 3.0, .5, 74, None, None, 1), (0, 3.5, 1.0, 75, None, None, 1),
    (1, 1.5, .5, 72, None, None, .95), (1, 2.5, .5, 75, None, None, .95), (1, 3.0, .5, 72, None, None, .95), (1, 3.5, 1.0, 70, None, None, .95),
    (2, 1.5, .5, 72, None, None, 1), (2, 2.5, .5, 75, None, None, 1), (2, 3.0, .5, 77, None, None, 1), (2, 3.5, .5, 80, None, None, 1.1),
    (3, .5, .5, 79, None, None, 1), (3, 1.5, .5, 77, None, None, 1), (3, 2.5, .5, 74, None, None, 1), (3, 3.5, 1.0, 70, None, None, 1),
    (4, .5, .5, 75, None, None, 1), (4, 1.5, .5, 79, None, None, 1.05), (4, 2.5, .5, 77, None, None, 1), (4, 3.0, .5, 74, None, None, 1), (4, 3.5, 1.0, 79, 75, None, 1.2),
    (5, 1.5, .5, 77, None, None, 1), (5, 2.0, .5, 74, None, None, 1), (5, 2.5, .5, 76, None, None, 1.05), (5, 3.5, 1.0, 72, None, None, 1),
    (6, 1.5, .5, 75, None, None, 1), (6, 2.0, .5, 72, None, None, 1), (6, 2.5, .5, 70, None, None, 1), (6, 3.5, .5, 74, None, None, 1),
    (7, .5, .5, 75, None, None, .95), (7, 1.5, .5, 72, None, None, .95), (7, 2.0, 2.0, 70, None, None, .95),
]
VARIANTS = {
    "a": dict(title="スモーキー・シャッフル", bpm=88, swing=.67, key="Aメジャー", lead=D1_LEAD, seed=SEED0 + 1, stab="Amaj7", jingle_hi=81,
              chords=[(0, 0, 4, "Amaj7"), (1, 0, 4, "F#m7"), (2, 0, 4, "Bm7"), (3, 0, 4, "E7"), (4, 0, 4, "Amaj7"), (5, 0, 4, "C#m7"), (6, 0, 2, "Bm7"), (6, 2, 2, "E7"), (7, 0, 4, "A6")]),
    "b": dict(title="サンセット・ストロール", bpm=104, swing=.58, key="E♭メジャー", lead=D2_LEAD, seed=SEED0 + 2, stab="Ebmaj7", jingle_hi=79,
              chords=[(0, 0, 4, "Ebmaj7"), (1, 0, 4, "Cm7"), (2, 0, 4, "Fm7"), (3, 0, 4, "Bb7"), (4, 0, 4, "Ebmaj7"), (5, 0, 2, "Gm7"), (5, 2, 2, "C7"), (6, 0, 2, "Fm7"), (6, 2, 2, "Bb7"), (7, 0, 4, "Ebmaj7")]),
}


def check_melody(sp):
    """強拍・長い音がコードの構成音（またはテンション）か。外れた音は表にして返す（耳の代わりの機械チェック）。"""
    out = []; ch = {}
    for bar, beat, L, name in sp["chords"]:
        for b in range(int(beat), int(beat + L)):
            ch[(bar, b)] = name
    for bar, beat, d, m, sc, fa, v in sp["lead"]:
        name = ch[(bar, int(beat))]
        strong = d >= 1.0 or beat in (0, 2.0)
        if strong and (m % 12) not in PCS[name]:
            out.append((bar, beat, m, name))
    return out


# ---------------------------------------------------------------- 楽器（下敷き用）
def ep(freq, dur, vel=1.0):
    """エレピ風（FM：やわらかいベル成分が最初だけ。ノイズなし）。"""
    n = int((dur + 0.5) * SR); t = np.arange(n) / SR
    ph = 2 * np.pi * freq * t
    idx = 0.25 + 1.1 * np.exp(-t / 0.09)
    y = np.sin(ph + idx * np.sin(ph)) + 0.18 * np.sin(2 * ph) * np.exp(-t / 0.5)
    return vel * y * g.adsr(n, 0.012, 1.4, 0.45, 0.25, dur)


MID_TARGET_DB, HI_TARGET_DB = -32.0, -52.0   # 300〜1kHz と 1〜4kHz の帯域RMSの上限。従来の下敷き（300〜1k: v6=-32.1 / A=-34.0 / B=-32.0 / v4=-35.0、1〜4k: -50.8〜-52.5）と同じ水準にそろえる
                                              # ＝低音を削った分だけ全体のRMSは -32dB 前後（従来は -27dB）になる。聞き取りの帯域（300Hz〜4kHz）は従来より大きくしない


def normalize_mid(x):
    x = x - x.mean()
    f = np.fft.rfftfreq(len(x), 1 / SR); X = np.fft.rfft(x)
    rms = lambda lo, hi: g.rms_db(np.fft.irfft(X * ((f >= lo) & (f < hi)), len(x)))
    gain_db = min(MID_TARGET_DB - rms(300, 1000), HI_TARGET_DB - rms(1000, 4000))
    x = x * 10 ** (gain_db / 20)
    if np.abs(x).max() > g.PEAK_MAX:
        x = x * (g.PEAK_MAX / np.abs(x).max())
    return x


def build_bed(sp):
    gv.set_tempo(sp["bpm"], sp["swing"], sp["seed"])
    uk, pad = np.zeros(g.N), np.zeros(g.N)
    for bar, beat, length, name in sp["chords"]:
        V = [n + 12 for n in gv.V[name]]
        # ウクレレのやわらかいコンピング（コードの頭だけ長く、残りは短い裏打ち）
        pat = ((0, .62, False, False, .9), (1.5, .4, True, True, .2), (2.5, .46, False, False, .35)) if length == 4 else ((0, .6, False, False, .9), (1.5, .38, True, True, .2))
        for off, v, up, mu, d in pat:
            gv.add(uk, g.strum(V, d * g.BEAT, g.vjit(v, .1), up, mu, attack=0.012), gv.T(bar, beat + off) + g.LAZY + g.jit(.005, .012))
        # エレピのコード（上の3音。コードの頭と、4拍の小節は3拍めの裏でもう一度）
        notes = V[1:] if length == 4 else V[1:]
        for off, v, d in (((0, .8, 2.2), (2.5, .5, 1.2)) if length == 4 else ((0, .75, 1.7),)):
            for k, m in enumerate(notes):
                gv.add(pad, ep(g.midi(m) * g.cents(3, 6), d * g.BEAT, g.vjit(v * (1 - .08 * k), .08)), gv.T(bar, beat + off) + g.LAZY + .004 * k)
    x = 3.3 * g.lowpass(uk, 3600, 3) + 1.5 * g.lowpass(pad, 2400, 2)
    x = g.room(x, 0.45, 0.16)
    x = x * 10 ** ((-16 - g.rms_db(x)) / 20)
    x = np.tanh(1.1 * x) / 1.1
    x = g.lowpass(x, 4500, 2)
    x = g.leveler(x)
    x = g.tape(x)
    x = g.speech_dip(x, -6.5)
    x = g.highpass(x, HP_HZ, 2)                              # 80〜300Hz を声にあける（低音は下敷きに入れない）
    return normalize_mid(x)


# ---------------------------------------------------------------- ステム（メロディ＋低音・パンチ。しゃべっている間は鳴らない）
def build_stem(key, sp):
    gv.set_tempo(sp["bpm"], sp["swing"], sp["seed"] + 100)
    ld = gv.lead_layer(sp)
    gd = gv.gtr_double(sp, .85)
    bs, dr, uk = np.zeros(g.N), np.zeros(g.N), np.zeros(g.N)
    ch = sp["chords"]
    for i, (bar, beat, length, name) in enumerate(ch):
        nxt = gv.ROOT[ch[(i + 1) % len(ch)][3]] + 12
        r = gv.ROOT[name] + 12
        add_b = lambda b, d, m, v: gv.add(bs, g.bass(g.midi(m) * g.cents(4, 8), d * g.BEAT, g.vjit(v, .1)), gv.T(bar, beat + b) + .008)
        if length == 4:                                      # ゆったり2つ振り＋次のコードへの半音のアプローチ
            add_b(0, 1.5, r, .95); add_b(2, 1.0, r + 7, .75); add_b(3.5, .4, nxt - 1, .6)
        else:
            add_b(0, 1.6, r, .9); add_b(1.5, .4, r + 7, .6)
        gv.add(dr, g.kick(g.vjit(.7, .08)), gv.T(bar, beat) + g.jit(.004, .01))
        if length == 4:
            for b in (1, 3):                                 # バックビート（指パッチン・やわらかく）
                gv.add(dr, g.snap(g.vjit(.7, .08)), gv.T(bar, b) + g.LAZY + g.jit(.004, .01))
            for b, v, up, mu, d in ((0, .7, False, False, .8), (1.5, .45, True, True, .2), (2.5, .55, False, False, .35), (3.5, .45, True, True, .2)):
                gv.uke(uk, name, bar, b, g.vjit(v, .1), up, mu, d)
    x = 1.0 * ld + gv.W["gd"] * g.lowpass(gd, 4500) + 2.6 * g.lowpass(uk, 6000) + 0.55 * g.lowpass(bs, 2500) + 0.5 * dr
    x = g.room(x, 0.35, 0.12); x = g.tape(x); x = g.lowpass(x, 6000, 2); x = g.highpass(x, 60)
    return gv.normalize(x, STEM_RMS_DB, active=True)


def build_jingle(key, sp):
    gv.set_tempo(sp["bpm"], sp["swing"], sp["seed"] + 200)
    L = int(6.0 * SR); buf = np.zeros(L); B = g.BEAT

    def put(sig, at):
        i = int(round(at * SR)); k = min(len(sig), L - i)
        if k > 0:
            buf[i:i + k] += sig[:k]
    first = [n for n in sp["lead"] if n[0] == 0]
    for bar, beat, d, m, sc, fa, v in first:
        put(gv.horn(d * B, m, sc, fa, v), gv.T(0, beat) + g.LAZY * 1.6)
        put(3.2 * gv.gtr(m - 12, min(d * B, 1.3), .85), gv.T(0, beat) + g.LAZY * 1.6)
    c0 = sp["chords"][0][3]
    for b, v, up, mu in ((0, .7, False, False), (1.5, .45, True, True), (2.5, .5, False, False)):
        put(3.0 * g.strum([n + 12 for n in gv.V[c0]], .3 * B, v, up, mu, attack=0.004), gv.T(0, b) + g.LAZY)
    put(0.55 * g.lowpass(g.bass(g.midi(gv.ROOT[c0] + 12), 1.4 * B, .9), 2500), gv.T(0, 0) + .008)
    hi = sp["jingle_hi"]; st = sp["stab"]                    # 決めの一発（ストップのあと）
    put(gv.horn(1.6 * B, hi, hi - 3, None, 1.3), gv.T(0, 4.0) + g.LAZY)
    put(3.2 * gv.gtr(hi - 12, 1.2, .95), gv.T(0, 4.0) + g.LAZY * 1.6)
    put(g.strum(gv.V[st], .8 * B, 1.3 * .5, False, False, attack=0.004), gv.T(0, 4.0))
    put(2.0 * gv.body(g.strum([gv.V[st][0] - 12] + gv.V[st], .8 * B, 1.1, False, False, attack=0.004)), gv.T(0, 4.0) + g.LAZY)
    put(0.55 * g.lowpass(g.bass(g.midi(gv.ROOT[st] + 12), 1.2 * B, 1.1), 2500), gv.T(0, 4.0) + .008)
    put(g.kick(1.0), gv.T(0, 4.0))
    x = g.room(buf, 0.3, 0.10); x = g.lowpass(x, 6000, 2); x = g.highpass(x, 60)
    end = 4.8
    x = x[: int(end * SR)].copy()
    f = int(0.3 * SR); x[-f:] *= 0.5 * (1 + np.cos(np.linspace(0, np.pi, f)))
    x[: int(.005 * SR)] *= np.linspace(0, 1, int(.005 * SR))
    x *= 10 ** ((-20.0 - g.rms_db(x)) / 20)
    if np.abs(x).max() > g.PEAK_MAX:
        x *= g.PEAK_MAX / np.abs(x).max()
    return x


def main():
    lv = OUT / "levels.json"
    data = json.loads(lv.read_text(encoding="utf-8")) if lv.exists() else {}
    for key, sp in VARIANTS.items():
        bad = check_melody(sp)
        bed, stem, jin = build_bed(sp), build_stem(key, sp), build_jingle(key, sp)
        gv.write(f"dandy_{key}_bed.wav", bed); gv.write(f"dandy_{key}_melody.wav", stem); gv.write(f"jingle_dandy_{key}.wav", jin)
        act = np.abs(stem) > 0.02 * np.abs(stem).max()
        data[f"dandy_{key}"] = {"title": sp["title"], "bpm": sp["bpm"], "bars": 8, "sec": round(len(bed) / SR, 3), "bed_highpass_hz": HP_HZ,
                                "bed_peak_db": round(float(20 * np.log10(np.abs(bed).max())), 1), "bed_rms_db": round(float(g.rms_db(bed)), 1),
                                "stem_peak_db": round(float(20 * np.log10(np.abs(stem).max())), 1), "stem_rms_db_when_playing": round(float(g.rms_db(stem[act])), 1),
                                "jingle_sec": round(len(jin) / SR, 2), "jingle_peak_db": round(float(20 * np.log10(np.abs(jin).max())), 1), "jingle_rms_db": round(float(g.rms_db(jin)), 1),
                                "loop_seam_jump": [float(round(abs(bed[0] - bed[-1]), 5)), float(round(abs(stem[0] - stem[-1]), 5))],
                                "melody_non_chord_tones_on_strong_beats": [list(b) for b in bad]}
        print(key, json.dumps(data[f"dandy_{key}"], ensure_ascii=False))
    lv.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
