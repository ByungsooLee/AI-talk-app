#!/usr/bin/env python3
"""teatender 自作効果音・BGMジェネレーター（numpy + wave のみ。外部素材・ネットワークなし）。

実行: python3 generate_sfx.py   → 同じフォルダに *.wav を書き出す
  * 全部、この関数で合成した音。第三者の素材・サンプルは使っていない（権利は本プロジェクトのもの）。
  * 耳に刺さらないよう、倍音は控えめ・2.4kHz 以上は落とし、アタックは数msの立ち上がり、減衰は指数、軽い残響を付ける。
  * 効果音は ピーク -3dBFS 以下・RMS を揃える（約 -21dBFS）。BGM は約 -27dBFS（ナレーションの下に敷く音量）。
  * BGM は 16 秒のループ。周波数をすべて 1/16 Hz の整数倍にしてあるので、つなぎ目でプチッと鳴らない。
決定的：乱数の種を固定しているので、何度実行しても同じファイルになる。
"""
import json
import wave
from pathlib import Path

import numpy as np

SR = 44100
OUT = Path(__file__).resolve().parent
RNG = np.random.default_rng(20261214)
SFX_RMS_DB = -21.0
BGM_RMS_DB = -27.0
PEAK_MAX = 10 ** (-3 / 20)      # -3 dBFS


def t_axis(sec):
    return np.arange(int(round(sec * SR))) / SR


def midi(n):
    return 440.0 * 2 ** ((n - 69) / 12)


def lowpass(x, fc, order=4):
    """なめらかなローパス（FFT）。高域のキンキンを削る。"""
    n = len(x)
    f = np.fft.rfftfreq(n, 1 / SR)
    h = 1.0 / (1.0 + (f / fc) ** (2 * order))
    return np.fft.irfft(np.fft.rfft(x) * h, n)


def highpass(x, fc):
    n = len(x)
    f = np.fft.rfftfreq(n, 1 / SR)
    h = (f / fc) ** 2 / (1.0 + (f / fc) ** 2)
    return np.fft.irfft(np.fft.rfft(x) * h, n)


def reverb(x, rt=0.5, wet=0.18, pre=0.012):
    """合成インパルス応答（指数減衰ノイズ、高域は早く減衰）による軽い残響。"""
    n = int(rt * 1.4 * SR)
    t = np.arange(n) / SR
    ir = RNG.standard_normal(n) * np.exp(-t * (6.9 / rt))
    ir = lowpass(ir, 3500, 2)
    ir[: int(pre * SR)] = 0
    ir /= np.sqrt(np.sum(ir ** 2)) + 1e-9
    L = len(x) + n
    y = np.fft.irfft(np.fft.rfft(x, L) * np.fft.rfft(ir, L), L)
    out = np.zeros(L)
    out[: len(x)] += x * (1 - wet)
    out += y * wet * 2.2
    return out


def bell(freq, dur, amp=1.0, tau=0.35, partials=None, attack=0.004):
    """やわらかいベル。倍音は 1 / 2.0 / 3.01 / 4.2 を弱めに。高い倍音ほど速く減衰。"""
    partials = partials or [(1.0, 1.0, 1.0), (2.0, 0.28, 0.6), (3.01, 0.10, 0.4), (4.2, 0.04, 0.3)]
    t = t_axis(dur)
    y = np.zeros_like(t)
    for ratio, a, tau_k in partials:
        f = freq * ratio
        if f > 2600 * 1.6:
            continue
        y += a * np.sin(2 * np.pi * f * t) * np.exp(-t / (tau * tau_k))
    y *= np.minimum(1.0, t / attack)
    return amp * y


def pluck(freq, dur, amp=1.0, tau=0.22):
    """マリンバ風：基音 + 4倍 + 10倍（かなり弱く）。短い減衰。"""
    t = t_axis(dur)
    y = (np.sin(2 * np.pi * freq * t) * np.exp(-t / tau)
         + 0.32 * np.sin(2 * np.pi * freq * 4.0 * t) * np.exp(-t / (tau * 0.28))
         + 0.06 * np.sin(2 * np.pi * freq * 10.0 * t) * np.exp(-t / (tau * 0.1)))
    y *= np.minimum(1.0, t / 0.003)
    return amp * y


def place(buf, sig, at):
    i = int(round(at * SR))
    j = min(len(buf), i + len(sig))
    if i < len(buf):
        buf[i:j] += sig[: j - i]
    return buf


def pink_noise(n):
    w = RNG.standard_normal(n)
    f = np.fft.rfftfreq(n, 1 / SR)
    f[0] = 1
    return np.fft.irfft(np.fft.rfft(w) / np.sqrt(f), n)


def rms_db(x):
    return 20 * np.log10(np.sqrt(np.mean(x ** 2)) + 1e-12)


def finish(x, kind="sfx", fade_in=0.003, fade_out=0.03):
    x = np.asarray(x, dtype=np.float64)
    x = x - np.mean(x)
    # 末尾の無音を切る（-60dB 未満）
    env = np.abs(x)
    idx = np.where(env > env.max() * 1e-3)[0]
    if len(idx):
        x = x[: min(len(x), idx[-1] + int(0.05 * SR))]
    n_in, n_out = int(fade_in * SR), int(fade_out * SR)
    if n_in:
        x[:n_in] *= np.linspace(0, 1, n_in) ** 2
    if n_out:
        x[-n_out:] *= np.linspace(1, 0, n_out) ** 2
    target = SFX_RMS_DB if kind == "sfx" else BGM_RMS_DB
    # RMS は「音が鳴っている区間」で測る（短い音ほど無音が混ざらないように）
    active = x[np.abs(x) > np.abs(x).max() * 0.02]
    g = 10 ** ((target - rms_db(active if len(active) > 100 else x)) / 20)
    x = x * g
    peak = np.abs(x).max()
    if peak > PEAK_MAX:
        x = x * (PEAK_MAX / peak)
    return x


def save(name, x):
    pcm = np.clip(x, -1, 1)
    data = (pcm * 32767).astype("<i2").tobytes()
    with wave.open(str(OUT / f"{name}.wav"), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(data)
    return len(x) / SR


# ------------------------------------------------------------------ 効果音
def chime_notice():
    """気づき：A5 → E6 の短い2音。やわらかいベルと残響。"""
    buf = np.zeros(int(1.6 * SR))
    place(buf, bell(880.0, 1.2, 0.8, tau=0.30), 0.0)
    place(buf, bell(1318.5, 1.3, 1.0, tau=0.42), 0.11)
    return reverb(lowpass(buf, 4200), rt=0.7, wet=0.22)


def ping_soft():
    """反応（既定）：C6 の小さなピン。"""
    t = t_axis(0.7)
    y = (np.sin(2 * np.pi * 1046.5 * t) + 0.12 * np.sin(2 * np.pi * 2093 * t)) * np.exp(-t / 0.13)
    y *= np.minimum(1.0, t / 0.004)
    return reverb(lowpass(y, 4000), rt=0.4, wet=0.14)


def ping_up():
    """反応：問いかけに答えてくれたとき。C6 → G6 と軽く上がる2音。"""
    buf = np.zeros(int(0.9 * SR))
    place(buf, bell(1046.5, 0.5, 0.8, tau=0.14, partials=[(1, 1, 1), (2, 0.15, 0.5)]), 0.0)
    place(buf, bell(1568.0, 0.6, 1.0, tau=0.2, partials=[(1, 1, 1), (2, 0.12, 0.5)]), 0.085)
    return reverb(lowpass(buf, 4200), rt=0.5, wet=0.16)


def ping_bright():
    """反応：話題に沿った一言への、明るい3連の小さなきらめき（G5 C6 E6）。"""
    buf = np.zeros(int(1.0 * SR))
    for k, n in enumerate((79, 84, 88)):
        place(buf, bell(midi(n) , 0.5, 0.7 + 0.15 * k, tau=0.13, partials=[(1, 1, 1), (2, 0.1, 0.5)]), 0.06 * k)
    return reverb(lowpass(buf, 4200), rt=0.5, wet=0.16)


def ping_low():
    """反応：話がそれたとき。やさしい低めの「ポ」（C5）。ほぼ丸い音で、目立たせない。"""
    t = t_axis(0.8)
    y = (np.sin(2 * np.pi * 523.25 * t) + 0.18 * np.sin(2 * np.pi * 1046.5 * t) * np.exp(-t / 0.05)) * np.exp(-t / 0.2)
    y *= np.minimum(1.0, t / 0.006)
    return reverb(lowpass(y, 2500), rt=0.45, wet=0.16)


def page_turn():
    """場面転換：ページをめくるような、短いやわらかい風切り音。"""
    n = int(0.6 * SR)
    t = np.arange(n) / SR
    x = pink_noise(n)
    x = highpass(lowpass(x, 3200, 2), 350)
    env = np.sin(np.pi * np.clip((t - 0.02) / 0.46, 0, 1)) ** 2.2
    # 立ち上がりを少し遅く、後ろに紙が落ち着く小さな山
    env += 0.35 * np.exp(-((t - 0.40) / 0.05) ** 2)
    y = x * env
    # ふわっと動く帯域（0.2〜0.45秒の間に少し明るく）
    y = 0.65 * y + 0.35 * lowpass(y, 1400, 2)
    return reverb(y, rt=0.35, wet=0.1)


def jingle_short():
    """ジングル：C5 E5 G5 C6 の4音（マリンバ風）＋最後に小さなベル。"""
    notes = (72 - 12, 76 - 12, 79 - 12, 84 - 12)
    buf = np.zeros(int(2.0 * SR))
    for k, n in enumerate(notes):
        last = k == len(notes) - 1
        place(buf, pluck(midi(n), 0.9 if last else 0.4, 0.9, tau=0.4 if last else 0.18), 0.15 * k)
    place(buf, bell(midi(84), 1.2, 0.25, tau=0.5), 0.15 * 3)
    return reverb(lowpass(buf, 4200), rt=0.7, wet=0.2)


def sting_corner():
    """コーナー開始の合図：C4-E4-G4 が順にのぼり、和音がふわっと広がって消える。"""
    dur = 2.4
    t = t_axis(dur)
    buf = np.zeros_like(t)
    for k, n in enumerate((60, 64, 67, 72)):
        f = midi(n)
        at = 0.09 * k
        sub = t - at
        env = np.where(sub > 0, np.minimum(1.0, sub / 0.03) * np.exp(-np.maximum(sub, 0) / 0.9), 0)
        buf += env * (np.sin(2 * np.pi * f * t) + 0.25 * np.sin(2 * np.pi * 2 * f * t) * np.exp(-np.maximum(sub, 0) / 0.4))
    # ふわっと広がる和音
    swell = np.sin(np.pi * np.clip(t / 1.8, 0, 1)) ** 2
    for n in (72, 76, 79):
        buf += 0.22 * swell * np.sin(2 * np.pi * midi(n) * t)
    return reverb(lowpass(buf, 3600), rt=1.0, wet=0.26)


def tan_drum():
    """やわらかい「タン」：低めの太鼓。ピッチが少し落ちる。"""
    t = t_axis(0.6)
    f = 70 + 100 * np.exp(-t / 0.035)
    phase = 2 * np.pi * np.cumsum(f) / SR
    y = np.sin(phase) * np.exp(-t / 0.14)
    click = lowpass(RNG.standard_normal(len(t)), 1800, 2) * np.exp(-t / 0.008) * 0.22
    y = (y + click) * np.minimum(1.0, t / 0.002)
    return reverb(lowpass(y, 2200), rt=0.4, wet=0.12)


def tone_pause():
    """間：ふわっと現れて消える、低めの2音（A3 + E4）。会話の「間」を示す。"""
    t = t_axis(1.5)
    env = np.sin(np.pi * np.clip(t / 1.4, 0, 1)) ** 2
    y = (np.sin(2 * np.pi * 220.0 * t) + 0.7 * np.sin(2 * np.pi * 329.63 * t)) * env
    y *= 1 + 0.06 * np.sin(2 * np.pi * 4.0 * t)
    return reverb(lowpass(y, 1500, 2), rt=0.6, wet=0.14)


def chime_close():
    """締め：C6 G5 E5 C5 と下りるベル。長めの余韻でおしまい。"""
    buf = np.zeros(int(4.2 * SR))
    for k, n in enumerate((84, 79, 76, 72)):
        place(buf, bell(midi(n), 3.0, 1.0 - 0.1 * k, tau=0.6 + 0.2 * k), 0.30 * k)
    return reverb(lowpass(buf, 3800), rt=1.4, wet=0.28)


def sfx_yay():
    """やわらかいCheerfulチャイム（声の「やった」は使わず、温かい上昇ベル）。Animal Crossing 風・声を覆わない。"""
    buf = np.zeros(int(1.1 * SR))
    for k, n in enumerate((72, 76, 79, 84)):
        place(buf, bell(midi(n), 0.85, 0.55 - 0.05 * k, tau=0.35), 0.09 * k)
    return reverb(lowpass(buf, 3400), rt=0.55, wet=0.18)


def sfx_topic_change():
    """話題転換：ページをめくるような短い2音（やわらかい）"""
    buf = np.zeros(int(0.7 * SR))
    place(buf, pluck(midi(67), 0.35, 0.55, tau=0.18), 0.0)
    place(buf, pluck(midi(74), 0.4, 0.45, tau=0.22), 0.12)
    return reverb(lowpass(buf, 2800), rt=0.35, wet=0.12)


def sfx_wow():
    """おどろき：短く上がる2音ベル（ガラス質にしない）"""
    buf = np.zeros(int(0.85 * SR))
    place(buf, bell(midi(69), 0.7, 0.5, tau=0.28), 0.0)
    place(buf, bell(midi(81), 0.75, 0.42, tau=0.32), 0.14)
    return reverb(lowpass(buf, 3200), rt=0.45, wet=0.15)


def sfx_applause():
    """やわらかい拍手風：短い木琴タップの連打（ブザーや失敗音は入れない）"""
    buf = np.zeros(int(1.0 * SR))
    notes = (64, 67, 71, 67, 72, 76)
    for k, n in enumerate(notes):
        place(buf, pluck(midi(n), 0.18, 0.4, tau=0.08), 0.07 * k)
    return reverb(lowpass(buf, 2600), rt=0.3, wet=0.1)


def lottery_rattle():
    """おみくじのガラガラ：短いシェイカー風（ピンクノイズの粒）"""
    dur = 1.15
    t = t_axis(dur)
    n = pink_noise(len(t))
    # 粒状のオンオフ
    grain = (np.sin(2 * np.pi * 18 * t) > 0.35).astype(float)
    env = np.minimum(1.0, t / 0.05) * np.exp(-np.maximum(t - 0.7, 0) / 0.18)
    y = highpass(lowpass(n * grain * env, 4200), 600) * 0.55
    return reverb(y, rt=0.25, wet=0.08)


def lottery_tada():
    """おみくじのジャーン：明るく短いファンファーレ風和音（やわらかめ）"""
    buf = np.zeros(int(1.4 * SR))
    for k, n in enumerate((60, 64, 67, 72)):
        place(buf, bell(midi(n), 1.1, 0.7 - 0.08 * k, tau=0.45), 0.04 * k)
    place(buf, pluck(midi(84), 0.5, 0.35, tau=0.25), 0.22)
    return reverb(lowpass(buf, 3600), rt=0.7, wet=0.2)


# ------------------------------------------------------------------ BGM（16秒ループ）
LOOP = 16.0
LF = 1.0 / LOOP          # 周波数をこの整数倍にそろえる


def q(f):
    """ループの長さにちょうど収まる周波数へ丸める。"""
    return max(1, round(f / LF)) * LF


def circ_window(t, center, width):
    """周期 LOOP のハン窓（和が1になるよう、間隔の2倍の幅で使う）。"""
    d = ((t - center + LOOP / 2) % LOOP) - LOOP / 2
    return np.where(np.abs(d) < width / 2, 0.5 * (1 + np.cos(2 * np.pi * d / width)), 0.0)


def pad_chord(t, notes, detune=0.2, tri=0.25):
    y = np.zeros_like(t)
    for n in notes:
        f = midi(n)
        for d, w in ((-detune, 0.35), (detune, 0.35), (0.0, 1.0)):     # 中央を主、左右は控えめ（うなりの深さを抑える）
            fq = q(f + d)
            y += w * np.sin(2 * np.pi * fq * t) / 1.7
            y += w * tri * np.sin(2 * np.pi * q(fq * 2) * t) / 1.7 * 0.5
    return y / max(1, len(notes))


def wrap_pluck(buf, sig, at):
    """ループの終わりをはみ出した音の尾を、先頭へ回り込ませる。"""
    n = len(buf)
    i = int(round(at * SR)) % n
    m = len(sig)
    first = min(m, n - i)
    buf[i:i + first] += sig[:first]
    if first < m:
        rest = sig[first:]
        buf[: min(len(rest), n)] += rest[:n]


def make_loop(chords, arp=None, pad_amp=1.0, tremolo=0.05, lp=1800):
    n = int(LOOP * SR)
    t = np.arange(n) / SR
    y = np.zeros(n)
    spacing = LOOP / len(chords)
    for k, notes in enumerate(chords):
        w = circ_window(t, spacing * (k + 0.5), spacing * 2)
        y += w * pad_chord(t, notes)
    y *= pad_amp
    y *= 1 + tremolo * np.sin(2 * np.pi * 2 * t / LOOP * 1.0)      # 16秒に2周期（周期ちょうど）
    y = lowpass(y, lp, 2)
    if arp:
        arp_buf = np.zeros(n)
        for at, note, amp, tau in arp:
            wrap_pluck(arp_buf, pluck(midi(note), 1.6, amp, tau), at)
        y += lowpass(arp_buf, 3200, 2)
    # 周期的な信号なので reverb は使わず、FFT の巡回畳み込みで同じ長さのまま残響を付ける
    y = circ_reverb(y, 1.2, 0.2)
    return y


def circ_reverb(x, rt, wet):
    n = len(x)
    m = int(rt * 1.2 * SR)
    t = np.arange(m) / SR
    ir = RNG.standard_normal(m) * np.exp(-t * (6.9 / rt))
    ir = lowpass(ir, 3000, 2)
    ir[: int(0.02 * SR)] = 0
    ir /= np.sqrt(np.sum(ir ** 2)) + 1e-9
    ir_full = np.zeros(n)
    ir_full[: min(m, n)] = ir[:n]
    y = np.fft.irfft(np.fft.rfft(x) * np.fft.rfft(ir_full), n)
    return x * (1 - wet) + y * wet * 2.0


def bgm_calm():
    """calm：Cmaj7 → Am7 → Fmaj7 → G6 のゆっくりしたパッド。静かな考えごと向き。"""
    chords = [(48, 55, 59, 64), (45, 52, 55, 64), (41, 48, 52, 60), (43, 50, 55, 64)]
    return make_loop(chords, arp=None, pad_amp=1.0, tremolo=0.06, lp=1500)


def bgm_nostalgic():
    """nostalgic：F → Dm7 → B♭maj7 → C のパッドに、ゆっくりしたエレピ風の単音。放課後・思い出向き。"""
    chords = [(41, 48, 57, 60), (50, 57, 60, 65), (46, 53, 57, 62), (48, 55, 60, 64)]
    step = LOOP / 24
    mel = [72, 69, 67, 69, 72, 76, 74, 72]
    arp = []
    k = 0
    for bar in range(4):
        base = (60, 62, 58, 60)[bar]
        for j, off in enumerate((12, 9, 7, 9, 12, 16)[:6]):
            at = (bar * 6 + j) * step
            if j in (0, 2, 4):
                arp.append((at, base + off, 0.26, 0.55))
        k += 1
    return make_loop(chords, arp=arp, pad_amp=1.0, tremolo=0.05, lp=1700)


def bgm_bright():
    """bright：C → G → Am → F のパッド＋軽いマリンバの8分音符。前向きで明るい場面向き（120bpm）。"""
    chords = [(48, 55, 60, 64), (43, 50, 55, 62), (45, 52, 57, 64), (41, 48, 57, 60)]
    base = [60, 55, 57, 53]
    arp = []
    step = 0.25
    pattern = (0, 7, 12, 7, 16, 7, 12, 7)
    for i in range(int(LOOP / step)):
        chord_idx = int(i * step // (LOOP / 4))
        off = pattern[i % 8]
        if i % 2 == 0 or off >= 12:
            arp.append((i * step, base[chord_idx] + off, 0.20 if i % 4 else 0.28, 0.16))
    return make_loop(chords, arp=arp, pad_amp=0.9, tremolo=0.04, lp=1900)


SFX = {
    "chime_notice": chime_notice, "ping_soft": ping_soft, "ping_up": ping_up, "ping_bright": ping_bright,
    "ping_low": ping_low, "page_turn": page_turn, "jingle_short": jingle_short, "sting_corner": sting_corner,
    "tan_drum": tan_drum, "tone_pause": tone_pause, "chime_close": chime_close,
    "sfx_yay": sfx_yay, "sfx_topic_change": sfx_topic_change, "sfx_wow": sfx_wow, "sfx_applause": sfx_applause,
    "lottery_rattle": lottery_rattle, "lottery_tada": lottery_tada,
}
BGM = {"bgm_calm": bgm_calm, "bgm_nostalgic": bgm_nostalgic, "bgm_bright": bgm_bright}


def main():
    report = {}
    for name, fn in SFX.items():
        x = finish(fn(), "sfx")
        report[name] = {"sec": round(save(name, x), 2), "peak_db": float(round(20 * np.log10(np.abs(x).max()), 1)),
                        "rms_db": float(round(rms_db(x), 1))}
    for name, fn in BGM.items():
        x = fn()
        x = x - np.mean(x)
        g = 10 ** ((BGM_RMS_DB - rms_db(x)) / 20)
        x = x * g
        peak = np.abs(x).max()
        if peak > PEAK_MAX:
            x *= PEAK_MAX / peak
        seam = abs(float(x[0] - x[-1]))
        report[name] = {"sec": round(save(name, x), 2), "peak_db": float(round(20 * np.log10(np.abs(x).max()), 1)),
                        "rms_db": float(round(rms_db(x), 1)), "loop_seam_jump": float(round(seam, 5))}
    (OUT / "levels.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    for k, v in report.items():
        print(f"{k:15s} {v}")


if __name__ == "__main__":
    main()
