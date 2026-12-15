#!/usr/bin/env python3
"""bgm_lazy_theme（v3）：番組テーマ用の「ダラダラした日常」BGM。完全オリジナル（既存曲の引用・模倣・分析なし）。

numpy + wave のみ。乱数の種は固定。44.1kHz モノラル、84BPM・4/4・8小節 ≒ 22.86 秒のシームレスループ。
狙い：クリーンで透明な「ファンタジーっぽさ」を避け、手作り感・ちょっとルーズ・あったかい日常／脱力コメディの空気。
  * 人間っぽさ：音ごとのタイミングずれ（±25ms以内）、強弱のばらつき、音ごとの微妙な音程ずれ（±12セント以内）、
    テープのゆらぎ（ワウ／フラッター、ループ長の整数周期）、軽い歪み、6.5kHz より上を落とす、小さな部屋の残響
  * 編成：ウクレレ／アコギ風のかき鳴らし（Karplus-Strong の撥弦）、主役のファンキーな指弾きベース（ずるっとスライド・オクターブ跳び）、
          カズー／ミュート管っぽいリード（ノコギリ波の倍音を母音っぽいフォルマントで削る。しゃくり・ずり下げ付き）、
          少し音程の甘いホンキーなピアノのちょい足し、やわらかいキック・リム・ウッドブロック・指パッチン（どれも音程のある音。シャーというノイズ系はなし）
  * コード（B♭のブルース寄り、自作）：B♭7 | E♭7 | B♭7 | G7 | Cm7 | F7 | Dm7 G7 | Cm7 F7（→ 頭へ）
  * ベル系のFMのキラキラや、純音の口笛リードは使わない
実行: python3 gen_lazy_theme.py  → bgm_lazy_theme.wav（同じフォルダ）
"""
import json
import wave
from pathlib import Path

import numpy as np

SR = 44100
OUT = Path(__file__).resolve().parent
BPM = 84
BEAT = 60.0 / BPM
BARS = 8
LOOP = BARS * 4 * BEAT
N = int(round(LOOP * SR))
RNG = np.random.default_rng(20261214 + 33)
SWING = 0.64                  # 裏拍の位置（ゆるいスウィング）
LAZY = 0.014                  # 全体の後ノリ
RMS_DB, PEAK_MAX = -27.0, 10 ** (-3 / 20)


def midi(n):
    return 440.0 * 2 ** ((n - 69) / 12)


def jit(sd=0.011, lim=0.025):
    return float(np.clip(RNG.normal(0, sd), -lim, lim))


def vjit(v, amt=0.15):
    return v * float(np.clip(1 + RNG.normal(0, amt / 2), 1 - amt, 1 + amt))


def cents(sd=6.0, lim=12.0):
    return 2 ** (float(np.clip(RNG.normal(0, sd), -lim, lim)) / 1200)


def lowpass(x, fc, order=2):
    f = np.fft.rfftfreq(len(x), 1 / SR)
    return np.fft.irfft(np.fft.rfft(x) / (1 + (f / fc) ** (2 * order)), len(x))


def highpass(x, fc, order=1):
    f = np.fft.rfftfreq(len(x), 1 / SR)
    r = (f / fc) ** (2 * order)
    return np.fft.irfft(np.fft.rfft(x) * r / (1 + r), len(x))


def adsr(n, a, d, s, r, hold):
    t = np.arange(n) / SR
    env = np.where(t < a, t / max(a, 1e-4), s + (1 - s) * np.exp(-(t - a) / max(d, 1e-4)))
    rel = t > hold
    env[rel] = env[rel] * np.exp(-(t[rel] - hold) / max(r, 1e-4))
    return env


def wrap_add(buf, sig, at):
    i = int(round(at * SR)) % N
    first = min(len(sig), N - i)
    buf[i:i + first] += sig[:first]
    rest = sig[first:]
    while len(rest):
        k = min(len(rest), N)
        buf[:k] += rest[:k]
        rest = rest[k:]


def pos(bar, beat, sub=0):
    return (bar * 4 + beat + (SWING if sub else 0)) * BEAT


# ------------------------------------------------------------ 楽器
def ks_pluck(freq, dur, vel=1.0, bright=0.5, damp=0.996, muted=False):
    """Karplus-Strong の撥弦（ウクレレ／ナイロン弦っぽい）。励振は一瞬だけで、すぐ音程のある音になる。"""
    L = max(2, int(round(SR / freq)))
    n = int((dur + 0.25) * SR)
    y = np.zeros(n + L + 2)
    exc = RNG.uniform(-1, 1, L + 1)
    exc = np.convolve(exc, np.ones(int(2 + (1 - bright) * 8)) / (2 + (1 - bright) * 8), mode="same")
    y[: L + 1] = exc
    dk = 0.985 if muted else damp
    i = L + 1
    while i < len(y):
        j = min(i + L, len(y))
        y[i:j] = dk * 0.5 * (y[i - L:j - L] + y[i - L - 1:j - L - 1])
        i = j
    y = y[:n]
    env = adsr(n, 0.002, 10.0, 1.0, 0.03 if muted else 0.12, dur)
    return vel * y * env


def strum(notes, dur, vel, up=False, muted=False):
    """かき鳴らし：弦ごとに少しずつ遅れて鳴る。アップは高い弦から、少し弱く明るめ。"""
    seq = list(reversed(notes)) if up else list(notes)
    gap = 0.012 + abs(jit(0.004, 0.008))
    out = np.zeros(int((dur + 0.4 + gap * len(seq)) * SR))
    for k, m in enumerate(seq):
        s = ks_pluck(midi(m) * cents(), dur, vjit(vel * (0.85 if up else 1.0) * (1 - 0.06 * k)),
                     bright=0.65 if up else 0.45, muted=muted)
        i = int(k * gap * SR)
        out[i:i + len(s)] += s
    return out


def bass(freq, dur, vel=1.0, slide_from=None):
    """主役のファンキーな指弾きベース。太い基音＋低中域の倍音（スマホでも聞こえる）＋はじく芯、軽い歪み、ずるっとスライド。"""
    n = int((dur + 0.3) * SR)
    t = np.arange(n) / SR
    f = np.full(n, freq)
    if slide_from is not None:
        k = np.clip(t / 0.11, 0, 1) ** 0.6
        f = midi(slide_from) * (freq / midi(slide_from)) ** k
    f = f * (1 + 0.014 * np.exp(-t / 0.015))
    ph = 2 * np.pi * np.cumsum(f) / SR
    y = (np.sin(ph) + 0.6 * np.sin(2 * ph) * np.exp(-t / 0.4) + 0.38 * np.sin(3 * ph) * np.exp(-t / 0.2)
         + 0.2 * np.sin(4 * ph) * np.exp(-t / 0.09) + 0.1 * np.sin(5 * ph) * np.exp(-t / 0.05))
    y += 0.22 * np.sin(7 * ph) * np.exp(-t / 0.008)
    y = np.tanh(1.8 * y) / np.tanh(1.8)
    return vel * y * adsr(n, 0.004, 0.5, 0.62, 0.06, dur * 0.88)


FORMANTS = [(620, 160, 1.0), (1150, 260, 0.7), (2550, 420, 0.32)]     # 「お」と「あ」の間くらいの母音


def kazoo(f, dur, vel=1.0):
    """カズー／ミュート管っぽいリード。f は1音分の周波数カーブ。ノコギリ波の倍音をフォルマントで削り、ブザーっぽい揺れをつける。"""
    n = len(f)
    t = np.arange(n) / SR
    ph = 2 * np.pi * np.cumsum(f) / SR
    y = np.zeros(n)
    H = int(6500 / max(f.min(), 80))
    for h in range(1, H + 1):
        hf = h * f
        g = 0.12 + sum(a * np.exp(-0.5 * ((hf - c) / bw) ** 2) for c, bw, a in FORMANTS)
        g = g * (hf < 7000)
        y += np.sin(h * ph + 0.3 * h) * g / h ** 0.8
    buzz = 1 + 0.07 * np.sin(2 * np.pi * 23 * t + RNG.uniform(0, 6)) + 0.05 * np.sin(2 * np.pi * 37 * t)
    env = adsr(n, 0.035, 0.3, 0.82, 0.08, dur)
    return vel * y * buzz * env


def honky(freq, dur, vel=1.0):
    """少し音程の甘いアップライトピアノ：2本の弦を ±7 セントずらして、うなりを出す。倍音は早めに丸くなる。"""
    n = int((dur + 0.6) * SR)
    t = np.arange(n) / SR
    y = np.zeros(n)
    for det in (2 ** (7 / 1200), 2 ** (-7 / 1200)):
        for k in range(1, 9):
            y += np.sin(2 * np.pi * freq * det * k * t * (1 + 0.0004 * k * k)) / k ** 1.3 * np.exp(-t * (1.5 + 0.9 * k))
    return vel * y * adsr(n, 0.003, 10.0, 1.0, 0.1, dur)


def kick(vel=1.0):
    n = int(0.35 * SR)
    t = np.arange(n) / SR
    f = 50 + 65 * np.exp(-t / 0.028)
    return vel * np.tanh(1.5 * np.sin(2 * np.pi * np.cumsum(f) / SR)) * np.exp(-t / 0.12)


def rim(vel=1.0):
    n = int(0.12 * SR)
    t = np.arange(n) / SR
    return vel * (np.sin(2 * np.pi * 1580 * t) * np.exp(-t / 0.011) + 0.45 * np.sin(2 * np.pi * 2620 * t) * np.exp(-t / 0.005))


def block(freq, vel=1.0):
    n = int(0.15 * SR)
    t = np.arange(n) / SR
    return vel * (np.sin(2 * np.pi * freq * t) + 0.3 * np.sin(2 * np.pi * freq * 2.76 * t) * np.exp(-t / 0.01)) * np.exp(-t / 0.03)


def snap(vel=1.0):
    """指パッチン（音程のある短いチャープ＋胴鳴り。ノイズなし）。"""
    n = int(0.1 * SR)
    t = np.arange(n) / SR
    f = 1900 + 900 * np.exp(-t / 0.004)
    y = np.sin(2 * np.pi * np.cumsum(f) / SR) * np.exp(-t / 0.012) + 0.5 * np.sin(2 * np.pi * 820 * t) * np.exp(-t / 0.007)
    return vel * y


# ------------------------------------------------------------ 曲（自作）
V = {  # ウクレレ／ギターのボイシング（中音域）
    "Bb7": [53, 56, 58, 62], "Eb7": [55, 58, 61, 63], "G7": [53, 55, 59, 62],
    "Cm7": [55, 58, 60, 63], "F7": [53, 57, 60, 63], "Dm7": [53, 57, 60, 62],
}
CHORDS = [(0, 0, 4, "Bb7"), (1, 0, 4, "Eb7"), (2, 0, 4, "Bb7"), (3, 0, 4, "G7"), (4, 0, 4, "Cm7"), (5, 0, 4, "F7"),
          (6, 0, 2, "Dm7"), (6, 2, 2, "G7"), (7, 0, 2, "Cm7"), (7, 2, 2, "F7")]
# (拍オフセット, 裏拍?, アップ?, ミュート?, 長さ拍, 強さ)：だらっとしたかき鳴らし
STRUM4 = [(0, 0, False, False, 1.2, 1.0), (1, 1, True, True, 0.3, 0.55), (2, 1, False, True, 0.3, 0.7),
          (3, 0, False, False, 0.7, 0.6), (3, 1, True, True, 0.3, 0.45)]
STRUM2 = [(0, 0, False, False, 0.9, 0.9), (1, 1, True, True, 0.3, 0.5)]
# ベース（自作）：(小節, 拍, 裏拍?, 長さ拍, MIDI, スライド元)
BASSLINE = [
    (0, 0, 0, 1.0, 34, 29), (0, 1, 0, 0.55, 46, None), (0, 1, 1, 0.4, 44, None), (0, 2, 0, 1.0, 41, None), (0, 3, 0, 1.0, 40, None),
    (1, 0, 0, 1.0, 39, None), (1, 1, 0, 1.0, 43, None), (1, 2, 0, 0.55, 46, None), (1, 2, 1, 0.4, 49, None), (1, 3, 0, 1.0, 45, None),
    (2, 0, 0, 1.4, 46, 44), (2, 1, 1, 0.5, 41, None), (2, 2, 0, 1.0, 38, None), (2, 3, 0, 1.0, 42, None),
    (3, 0, 0, 1.0, 43, None), (3, 1, 0, 1.0, 47, None), (3, 2, 0, 0.55, 50, None), (3, 2, 1, 0.4, 48, None), (3, 3, 0, 1.0, 37, 42),
    (4, 0, 0, 1.0, 36, None), (4, 1, 0, 0.55, 48, None), (4, 1, 1, 0.4, 46, None), (4, 2, 0, 1.0, 43, None), (4, 3, 0, 1.0, 40, None),
    (5, 0, 0, 1.4, 41, 39), (5, 1, 1, 0.5, 45, None), (5, 2, 0, 1.0, 48, None), (5, 3, 0, 1.0, 39, None),
    (6, 0, 0, 1.0, 38, None), (6, 1, 0, 1.0, 41, None), (6, 2, 0, 1.0, 43, 41), (6, 3, 0, 1.0, 47, None),
    (7, 0, 0, 1.0, 36, None), (7, 1, 0, 1.0, 39, None), (7, 2, 0, 1.0, 41, None), (7, 3, 0, 0.55, 45, None), (7, 3, 1, 0.4, 33, None),
]
# リード（自作の旋律）：(小節, 拍, 裏拍?, 長さ拍, MIDI, しゃくり元, ずり下げ先)
MELODY = [
    (0, 1, 1, 0.4, 70, None, None), (0, 2, 0, 0.4, 72, None, None), (0, 2, 1, 1.3, 74, 72, None),
    (1, 1, 0, 0.4, 73, None, None), (1, 1, 1, 0.4, 72, None, None), (1, 2, 0, 1.6, 70, None, 67),
    (2, 0, 1, 0.4, 65, None, None), (2, 1, 0, 0.4, 67, None, None), (2, 1, 1, 0.4, 68, None, None), (2, 2, 0, 1.2, 70, 69, None),
    (3, 2, 1, 0.4, 71, None, None), (3, 3, 0, 0.9, 74, None, 71),
    (4, 0, 1, 0.5, 75, 73, None), (4, 1, 1, 0.4, 74, None, None), (4, 2, 0, 1.2, 72, None, None),
    (5, 1, 0, 0.4, 69, None, None), (5, 1, 1, 0.4, 72, None, None), (5, 2, 1, 1.0, 75, None, 74),
    (6, 0, 0, 0.6, 74, None, None), (6, 1, 0, 0.4, 71, None, None), (6, 2, 0, 1.0, 77, 76, None),
    (7, 0, 1, 0.5, 75, None, None), (7, 1, 1, 2.0, 70, None, 62),
]


def lead_note(dur, m, scoop, fall):
    n = int((dur + 0.12) * SR)
    t = np.arange(n) / SR
    f0 = midi(m) * cents(5, 10)
    f = np.full(n, f0)
    if scoop is not None:
        f = f * (midi(scoop) / midi(m)) ** (1 - np.clip(t / 0.09, 0, 1))
    else:
        f = f * (1 - 0.03 * np.exp(-t / 0.035))           # どの音も少し下からすくう
    if fall is not None:
        k = np.clip((t - dur * 0.4) / (dur * 0.6), 0, 1) ** 1.5
        f = f * (midi(fall) / midi(m)) ** k
    vib = 0.007 * np.clip((t - 0.22) / 0.25, 0, 1)
    f = f * (1 + vib * np.sin(2 * np.pi * 5.0 * t))
    return kazoo(f, dur, vjit(1.0, 0.2))


def render():
    gt = np.zeros(N)
    for bar, beat, length, name in CHORDS:
        pat = STRUM4 if length == 4 else STRUM2
        for off, sub, up, muted, d, v in pat:
            wrap_add(gt, strum(V[name], d * BEAT, v * 0.5, up, muted), pos(bar, beat + off, sub) + LAZY + jit())
    pn = np.zeros(N)
    for bar, beat, length, name in CHORDS:
        if bar % 2 == 1 and length == 4:                         # ピアノはたまにだけ、裏でポロン
            for k, m in enumerate(V[name]):
                wrap_add(pn, honky(midi(m + 12) * cents(), 0.35 * BEAT, vjit(0.35)), pos(bar, 1, 1) + LAZY + jit() + 0.01 * k)
    wrap_add(pn, sum_chord([67, 70, 74, 77], 1.2), pos(7, 3, 1) + LAZY + 0.02)
    bs = np.zeros(N)
    for bar, beat, sub, d, m, sl in BASSLINE:
        vel = (1.0 if beat in (0, 2) else 0.85) * (0.8 if sub else 1.0)
        wrap_add(bs, bass(midi(m) * cents(4, 8), d * BEAT * 0.9, vjit(vel, 0.12), sl), pos(bar, beat, sub) + 0.01 + jit(0.007, 0.015))
    ld = np.zeros(N)
    for bar, beat, sub, d, m, sc, fa in MELODY:
        wrap_add(ld, lead_note(d * BEAT, m, sc, fa), pos(bar, beat, sub) + LAZY * 1.6 + jit(0.013, 0.025))
    dr = np.zeros(N)
    for bar in range(BARS):
        wrap_add(dr, kick(vjit(0.85)), pos(bar, 0) + jit(0.005, 0.012))
        wrap_add(dr, kick(vjit(0.5)), (pos(bar, 2, 1) if bar % 2 else pos(bar, 2)) + jit(0.006, 0.015))
        for b in (1, 3):
            wrap_add(dr, snap(vjit(0.32)), pos(bar, b) + LAZY + jit())
        if bar % 2 == 1:
            wrap_add(dr, rim(vjit(0.3)), pos(bar, 3, 1) + LAZY + jit())
        if bar % 4 == 2:
            wrap_add(dr, block(760, 0.22), pos(bar, 2, 1) + jit())
            wrap_add(dr, block(1010, 0.16), pos(bar, 3, 1) + jit())
    mix = (3.0 * gt + 0.6 * lowpass(pn, 4000) + 0.7 * lowpass(bs, 2200) + 0.38 * lowpass(ld, 5000) + 0.45 * dr)
    return mix


def sum_chord(notes, dur):
    out = None
    for k, m in enumerate(notes):
        s = honky(midi(m) * cents(), dur * BEAT, vjit(0.28))
        out = s if out is None else out + s
    return out


def tape(x):
    """テープのゆらぎ：ワウ（約0.6Hz）とフラッター（約7Hz）。ループ長の整数周期なので、つなぎ目もずれない。"""
    t = np.arange(N) / SR
    wow = 14 / LOOP
    flut = 160 / LOOP
    d = 0.0011 * np.sin(2 * np.pi * wow * t) + 0.00007 * np.sin(2 * np.pi * flut * t)
    idx = (np.arange(N) - d * SR) % N
    xp = np.concatenate([x, x[:1]])
    return np.interp(idx, np.arange(N + 1), xp)


def room(x, rt=0.45, wet=0.2):
    """小さな部屋の残響（暗め・短め）。巡回畳み込みでループのつなぎ目にもかかる。"""
    m = int(rt * 1.5 * SR)
    t = np.arange(m) / SR
    ir = RNG.standard_normal(m) * np.exp(-t * (6.9 / rt))
    ir = lowpass(ir, 2800)
    for dt, g in ((0.007, 0.5), (0.013, 0.35), (0.021, 0.25)):     # 近い壁の初期反射
        ir[int(dt * SR)] += g * np.sqrt(np.sum(ir ** 2) / m) * 40
    ir[: int(0.004 * SR)] = 0
    ir /= np.sqrt(np.sum(ir ** 2)) + 1e-9
    full = np.zeros(len(x)); full[:m] = ir
    y = np.fft.irfft(np.fft.rfft(x) * np.fft.rfft(full), len(x))
    return x * (1 - wet) + y * wet * 1.6


def rms_db(x):
    return 20 * np.log10(np.sqrt(np.mean(x ** 2)) + 1e-12)


def main():
    x = render()
    x = room(x)
    x = x * 10 ** ((-16 - rms_db(x)) / 20)
    x = np.tanh(1.6 * x) / 1.6                     # 軽い歪み（テープっぽい丸め）
    x = tape(x)
    x = lowpass(x, 6500, 2)                        # 高域を落としてあたたかく
    x = highpass(x, 35)
    x = x - x.mean()
    x *= 10 ** ((RMS_DB - rms_db(x)) / 20)
    if np.abs(x).max() > PEAK_MAX:
        x *= PEAK_MAX / np.abs(x).max()
    pcm = (np.clip(x, -1, 1) * 32767).astype("<i2")
    with wave.open(str(OUT / "bgm_lazy_theme.wav"), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(SR); w.writeframes(pcm.tobytes())
    rep = {"sec": round(N / SR, 3), "bpm": BPM, "bars": BARS, "peak_db": float(round(20 * np.log10(np.abs(x).max()), 1)),
           "rms_db": float(round(rms_db(x), 1)), "loop_seam_jump": float(round(abs(x[0] - x[-1]), 5)), "version": 3}
    lv = OUT / "levels.json"
    data = json.loads(lv.read_text(encoding="utf-8")) if lv.exists() else {}
    data["bgm_lazy_theme"] = rep
    lv.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    print("bgm_lazy_theme", rep)


if __name__ == "__main__":
    main()
