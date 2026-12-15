#!/usr/bin/env python3
"""bgm_lazy_theme：番組テーマ用の「ダラダラした」ゆるいBGM（完全オリジナル。既存曲の引用・模倣なし）。

numpy + wave のみ。乱数の種は固定。44.1kHz モノラル、80BPM・4/4・8小節 = 24.0 秒のシームレスループ。
  * グルーヴ：3連のスウィング（裏拍は拍の 2/3）。リードとエレピは少しだけ後ろにずらして「もたれた」感じ
  * 編成：エレピ（FM合成のティン系・トレモロ）／主役のウォーキングベース（指弾き風・スライド付き）／口笛っぽいリード（ビブラート・ポルタメント・ずり下げ）／
          ミュートしたワウ系の「ぼわ〜」（ノコギリ波を閉じていくローパスで、音程を落とす）／やわらかいキック・リム・ウッドブロック（ノイズ系の音は使わない）
  * コード（Fメジャー、自作）：Fmaj7 | D7 | Gm7 | C7 | Fmaj7 | B♭7 | Am7 D7 | Gm7 C7（→ 頭の Fmaj7 に戻ってループ）
  * はみ出した音の尾は先頭へ回り込ませ、残響も巡回畳み込みにしているので、つなぎ目でプチッと鳴らない
実行: python3 gen_lazy_theme.py  → bgm_lazy_theme.wav（同じフォルダ）
"""
import json
import wave
from pathlib import Path

import numpy as np

SR = 44100
OUT = Path(__file__).resolve().parent
BPM = 80
BEAT = 60.0 / BPM            # 0.75 秒
BARS = 8
LOOP = BARS * 4 * BEAT       # 24.0 秒
N = int(round(LOOP * SR))
RNG = np.random.default_rng(20261214 + 7)
SWING = 2.0 / 3.0            # 裏拍の位置（3連スウィング）
LAZY = 0.018                 # 後ノリのずれ（秒）
RMS_DB, PEAK_MAX = -27.0, 10 ** (-3 / 20)


def midi(n):
    return 440.0 * 2 ** ((n - 69) / 12)


def lowpass(x, fc, order=2):
    f = np.fft.rfftfreq(len(x), 1 / SR)
    return np.fft.irfft(np.fft.rfft(x) / (1 + (f / fc) ** (2 * order)), len(x))


def highpass(x, fc):
    f = np.fft.rfftfreq(len(x), 1 / SR)
    h = (f / fc) ** 2 / (1 + (f / fc) ** 2)
    return np.fft.irfft(np.fft.rfft(x) * h, len(x))


def adsr(n, a, d, s, r, hold):
    """n サンプル分。hold 秒まで A→D→S、そのあと R で 0 へ。"""
    t = np.arange(n) / SR
    env = np.where(t < a, t / max(a, 1e-4), s + (1 - s) * np.exp(-(t - a) / max(d, 1e-4)))
    rel = t > hold
    env[rel] = env[rel] * np.exp(-(t[rel] - hold) / max(r, 1e-4))
    return env


def wrap_add(buf, sig, at):
    i = int(round(at * SR)) % N
    m = len(sig)
    first = min(m, N - i)
    buf[i:i + first] += sig[:first]
    rest = sig[first:]
    while len(rest):
        k = min(len(rest), N)
        buf[:k] += rest[:k]
        rest = rest[k:]


def pos(bar, beat, sub=0):
    """小節・拍（0始まり）・裏拍(sub=1) → 秒。裏拍はスウィング。"""
    return (bar * 4 + beat + (SWING if sub else 0)) * BEAT


# ------------------------------------------------------------ 楽器
def epiano(freq, dur, vel=1.0):
    """FM のティン系エレピ。叩いた瞬間だけ倍音、すぐ丸くなる。軽いトレモロ。"""
    n = int((dur + 0.8) * SR)
    t = np.arange(n) / SR
    idx = 1.6 * np.exp(-t / 0.18) + 0.25
    mod = np.sin(2 * np.pi * freq * t)
    tone = np.sin(2 * np.pi * freq * t + idx * mod)
    tine = 0.12 * np.sin(2 * np.pi * freq * 7.0 * t) * np.exp(-t / 0.03)
    env = adsr(n, 0.004, 0.9, 0.35, 0.25, dur)
    trem = 1 + 0.12 * np.sin(2 * np.pi * 4.4 * t)
    return vel * (tone + tine) * env * trem


def bass(freq, dur, vel=1.0, slide_from=None):
    """主役のベース：丸いけど芯のある指弾きベース。基音＋低中域の倍音（スマホでも聞こえる）、はじく瞬間のアタック（音程のある成分だけ、ノイズなし）、
    slide_from があれば下（上）からずるっとスライドして入る。軽いサチュレーションで太く。"""
    n = int((dur + 0.3) * SR)
    t = np.arange(n) / SR
    f = np.full(n, freq)
    if slide_from is not None:
        k = np.clip(t / 0.09, 0, 1) ** 0.7
        f = midi(slide_from) * (freq / midi(slide_from)) ** k
    f = f * (1 + 0.012 * np.exp(-t / 0.015))
    ph = 2 * np.pi * np.cumsum(f) / SR
    y = (np.sin(ph) + 0.55 * np.sin(2 * ph) * np.exp(-t / 0.35) + 0.32 * np.sin(3 * ph) * np.exp(-t / 0.16)
         + 0.16 * np.sin(4 * ph) * np.exp(-t / 0.08) + 0.08 * np.sin(5 * ph) * np.exp(-t / 0.05))
    y += 0.18 * np.sin(6 * ph) * np.exp(-t / 0.01)            # 指ではじいた瞬間の「ボン」の芯
    y = np.tanh(1.4 * y) / np.tanh(1.4)
    return vel * y * adsr(n, 0.005, 0.45, 0.6, 0.07, dur * 0.9)


def whistle(notes, vib=5.2):
    """口笛っぽいリード：(start, dur, midi, slide_to) の並びを、1本の連続した音としてつなぐ（ポルタメント・最後のずり下げ）。"""
    out = np.zeros(N)
    for st, du, m, slide in notes:
        n = int((du + 0.15) * SR)
        t = np.arange(n) / SR
        f0 = midi(m)
        if slide is not None:            # 音の後半で、ゆっくりずり下げる（脱力）
            f1 = midi(slide)
            k = np.clip((t - du * 0.45) / (du * 0.55), 0, 1) ** 1.6
            f = f0 * (f1 / f0) ** k
        else:
            f = np.full(n, f0)
        # 入りはほんの少し下からすくい上げる
        f = f * (1 - 0.015 * np.exp(-t / 0.05))
        depth = 0.006 * np.clip((t - 0.18) / 0.3, 0, 1)
        f = f * (1 + depth * np.sin(2 * np.pi * vib * t))
        ph = 2 * np.pi * np.cumsum(f) / SR
        breath = 0.0                     # 息のノイズは入れない（シャーという音を出さない）
        y = (np.sin(ph) + 0.06 * np.sin(2 * ph) + breath) * adsr(n, 0.06, 0.4, 0.8, 0.12, du)
        wrap_add(out, y, st + LAZY * 1.5)
    return out


def wah(freq_from, freq_to, dur, vel=1.0):
    """ミュート管っぽい「ぼわ〜ん」：ノコギリ波を、音程を落としながらローパスを閉じていく。"""
    n = int((dur + 0.2) * SR)
    t = np.arange(n) / SR
    k = np.clip(t / dur, 0, 1)
    f = freq_from * (freq_to / freq_from) ** (k ** 1.3)
    ph = 2 * np.pi * np.cumsum(f) / SR
    saw = np.zeros(n)
    for h in range(1, 14):
        saw += np.sin(h * ph) / h * (1 if h * freq_from < 5000 else 0)
    # 時間で変わるローパス：短いブロックごとに倍音を減衰
    cut = 1800 * (1 - 0.75 * k) + 250 * np.sin(np.pi * np.clip(t / 0.25, 0, 1))
    y = np.zeros(n)
    for h in range(1, 14):
        y += np.sin(h * ph) / h / (1 + (h * f / cut) ** 4)
    return vel * y * adsr(n, 0.05, 0.5, 0.85, 0.15, dur)


def kick(vel=1.0):
    n = int(0.35 * SR)
    t = np.arange(n) / SR
    f = 52 + 70 * np.exp(-t / 0.03)
    return vel * np.sin(2 * np.pi * np.cumsum(f) / SR) * np.exp(-t / 0.11)


def rim(vel=1.0):
    """リム：音程のある短いクリックだけ（ノイズ成分なし）。"""
    n = int(0.12 * SR)
    t = np.arange(n) / SR
    y = np.sin(2 * np.pi * 1650 * t) * np.exp(-t / 0.012) + 0.5 * np.sin(2 * np.pi * 2730 * t) * np.exp(-t / 0.006)
    return vel * y


def block(freq, vel=1.0):
    """ウッドブロック風のコッ（純音の短い減衰。ノイズなし）。"""
    n = int(0.15 * SR)
    t = np.arange(n) / SR
    return vel * (np.sin(2 * np.pi * freq * t) + 0.3 * np.sin(2 * np.pi * freq * 2.76 * t) * np.exp(-t / 0.01)) * np.exp(-t / 0.035)


# ------------------------------------------------------------ 曲（自作）
F, D, G, C, A, Bb = 41, 38, 43, 36, 45, 46           # ベースのルート（低いオクターブ）
CHORDS = [  # (小節, 拍, 長さ拍, ボイシング（MIDI）, ベースのルート)
    (0, 0, 4, [57, 60, 64, 67], F),      # Fmaj7 (A C E G)
    (1, 0, 4, [54, 57, 60, 62], D),      # D7 (F# A C D)
    (2, 0, 4, [53, 58, 62, 65], G),      # Gm7 (F Bb D F)
    (3, 0, 4, [52, 55, 58, 62], C),      # C7 (E G Bb D)
    (4, 0, 4, [57, 60, 64, 67], F),      # Fmaj7
    (5, 0, 4, [56, 58, 62, 65], Bb),     # Bb7 (Ab Bb D F)
    (6, 0, 2, [55, 60, 64, 67], A),      # Am7 (G C E G)
    (6, 2, 2, [54, 57, 60, 62], D),      # D7
    (7, 0, 2, [53, 58, 62, 65], G),      # Gm7
    (7, 2, 2, [52, 55, 58, 62], C),      # C7
]
# ベースライン（自作）：(小節, 拍, 裏拍?, 長さ拍, MIDI, スライド元 or None)。4分のウォーキングに、スウィングの8分の引っかけとずるっとしたスライドを混ぜる
BASSLINE = [
    (0, 0, 0, 1.0, 41, 36), (0, 1, 0, 1.0, 45, None), (0, 2, 0, 0.6, 48, None), (0, 2, 1, 0.4, 50, None), (0, 3, 0, 1.0, 49, None),   # Fmaj7
    (1, 0, 0, 1.4, 50, 48), (1, 1, 1, 0.5, 54, None), (1, 2, 0, 1.0, 57, None), (1, 3, 0, 0.6, 55, None), (1, 3, 1, 0.4, 44, None),   # D7
    (2, 0, 0, 1.0, 43, None), (2, 1, 0, 1.0, 46, None), (2, 2, 0, 1.0, 50, None), (2, 3, 0, 1.0, 47, None),                          # Gm7
    (3, 0, 0, 1.0, 48, None), (3, 1, 0, 0.6, 52, None), (3, 1, 1, 0.4, 55, None), (3, 2, 0, 1.0, 58, 56), (3, 3, 0, 1.0, 40, 45),     # C7（最後はだら〜っと下へ）
    (4, 0, 0, 1.0, 41, None), (4, 1, 0, 1.0, 48, None), (4, 2, 0, 1.0, 45, None), (4, 3, 0, 0.6, 47, None), (4, 3, 1, 0.4, 45, None), # Fmaj7
    (5, 0, 0, 1.5, 46, 44), (5, 1, 1, 0.5, 50, None), (5, 2, 0, 1.0, 53, None), (5, 3, 0, 1.0, 44, None),                            # Bb7
    (6, 0, 0, 1.0, 45, None), (6, 1, 0, 1.0, 52, None), (6, 2, 0, 1.0, 50, 48), (6, 3, 0, 1.0, 54, None),                            # Am7 D7
    (7, 0, 0, 1.0, 43, None), (7, 1, 0, 1.0, 46, None), (7, 2, 0, 1.0, 48, None), (7, 3, 0, 0.6, 52, None), (7, 3, 1, 0.4, 40, None), # Gm7 C7 → 頭へ
]
# リード（自作の旋律）：(小節, 拍, 裏拍?, 長さ拍, MIDI, ずり下げ先 or None)。休符多め＝やる気のなさ
MELODY = [
    (0, 1, 1, 0.8, 72, None), (0, 2, 1, 0.7, 69, None), (0, 3, 1, 1.6, 67, 65),
    (1, 2, 0, 0.6, 66, None), (1, 2, 1, 0.6, 69, None), (1, 3, 1, 1.0, 72, 71),
    (2, 1, 0, 0.6, 70, None), (2, 1, 1, 0.6, 69, None), (2, 2, 1, 1.7, 65, None),
    (3, 2, 0, 0.5, 64, None), (3, 2, 1, 0.5, 67, None), (3, 3, 0, 0.9, 70, 69),
    (4, 1, 1, 0.8, 69, None), (4, 2, 1, 0.7, 72, None), (4, 3, 1, 1.4, 76, 74),
    (5, 2, 0, 0.6, 74, None), (5, 2, 1, 0.6, 72, None), (5, 3, 0, 1.0, 68, 67),
    (6, 0, 1, 0.6, 67, None), (6, 1, 1, 0.6, 64, None), (6, 2, 1, 0.9, 66, None),
    (7, 0, 1, 0.9, 67, None), (7, 1, 1, 2.2, 65, 60),        # 最後はだら〜っと落ちる
]


def render():
    ep = np.zeros(N)
    for bar, beat, length, voicing, root in CHORDS:
        # 「2拍目の頭」と「4拍目の裏（スウィング）」にゆるく置く。2拍のコードは裏に1回だけ
        hits = [(beat + 1, 0, 0.9), (beat + 3, 1, 0.55)] if length == 4 else [(beat + 1, 0, 0.7)]
        for b, sub, dur in hits:
            at = pos(bar, b, sub) + LAZY
            for k, m in enumerate(voicing):
                vel = (0.55 if b % 2 else 0.45) * (0.9 + 0.2 * RNG.random())
                wrap_add(ep, epiano(midi(m), dur * BEAT, vel), at + 0.006 * k)      # 少しだけばらして弾く
    bs = np.zeros(N)
    for bar, beat, sub, d, m, sl in BASSLINE:
        vel = (1.0 if beat in (0, 2) else 0.85) * (0.8 if sub else 1.0)
        wrap_add(bs, bass(midi(m), d * BEAT * 0.92, vel, sl), pos(bar, beat, sub) + 0.008)
    ld = whistle([(pos(b, bt, sb), d * BEAT, m, sl) for b, bt, sb, d, m, sl in MELODY])
    wh = np.zeros(N)
    wrap_add(wh, wah(midi(58), midi(53), 1.4, 0.8), pos(3, 3, 0) + LAZY)     # 4小節目の終わり「ぼわ〜」
    wrap_add(wh, wah(midi(60), midi(52), 1.7, 0.9), pos(7, 2, 1) + LAZY)     # 8小節目の終わり、さらにだらっと
    dr = np.zeros(N)                     # ブラシ（ノイズ）はなし。やわらかいキック＋リム＋たまにウッドブロックだけ
    for bar in range(BARS):
        wrap_add(dr, kick(0.9), pos(bar, 0))
        wrap_add(dr, kick(0.5), pos(bar, 2, 1) if bar % 2 else pos(bar, 2))
        wrap_add(dr, rim(0.4 if bar % 4 != 3 else 0.55), pos(bar, 3) + LAZY)
        if bar % 2 == 1:
            wrap_add(dr, block(880, 0.22), pos(bar, 1, 1) + LAZY)
    mix = (0.6 * lowpass(ep, 3000) + 1.0 * lowpass(bs, 2400) + 0.5 * lowpass(ld, 4500)
           + 0.38 * lowpass(wh, 2600) + 0.5 * dr)
    mix = circ_reverb(mix, 1.1, 0.16)
    return mix


def circ_reverb(x, rt, wet):
    m = int(rt * 1.3 * SR)
    t = np.arange(m) / SR
    ir = RNG.standard_normal(m) * np.exp(-t * (6.9 / rt))
    ir = lowpass(ir, 3200)
    ir[: int(0.018 * SR)] = 0
    ir /= np.sqrt(np.sum(ir ** 2)) + 1e-9
    full = np.zeros(len(x)); full[:m] = ir
    y = np.fft.irfft(np.fft.rfft(x) * np.fft.rfft(full), len(x))
    return x * (1 - wet) + y * wet * 2.0


def rms_db(x):
    return 20 * np.log10(np.sqrt(np.mean(x ** 2)) + 1e-12)


def main():
    x = render()
    x = x - x.mean()
    x *= 10 ** ((RMS_DB - rms_db(x)) / 20)
    if np.abs(x).max() > PEAK_MAX:
        x *= PEAK_MAX / np.abs(x).max()
    pcm = (np.clip(x, -1, 1) * 32767).astype("<i2")
    with wave.open(str(OUT / "bgm_lazy_theme.wav"), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(SR); w.writeframes(pcm.tobytes())
    rep = {"sec": round(N / SR, 2), "bpm": BPM, "bars": BARS, "peak_db": float(round(20 * np.log10(np.abs(x).max()), 1)),
           "rms_db": float(round(rms_db(x), 1)), "loop_seam_jump": float(round(abs(x[0] - x[-1]), 5))}
    lv = OUT / "levels.json"
    data = json.loads(lv.read_text(encoding="utf-8")) if lv.exists() else {}
    data["bgm_lazy_theme"] = rep
    lv.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    print("bgm_lazy_theme", rep)


if __name__ == "__main__":
    main()
