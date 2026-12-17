"""読み上げの声（サーバー側）。

- browser / aida : 画面側（Web Speech / 事前MP3）。サーバーは何もしない。
- aivis_*        : ローカル AivisSpeech（任意）
- algieba        : 事前クリップのみ（Gemini は呼ばない）
- gemini_tts     : TEATENDER_GEMINI_TTS=1 のとき有効。無料キー既定、有料モードでは paid キー可。
- chirp3_hd      : Google Cloud Text-to-Speech Chirp 3 HD（GOOGLE_TTS_API_KEY またはサービスアカウント JSON）。
"""
import array
import base64
import hashlib
import json
import os
import re
import struct
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
CACHE_DIR = Path(os.environ.get("TEATENDER_VOICE_CACHE", str(ROOT / "voice_cache")))
AIVIS_URL = os.environ.get("TEATENDER_AIVIS_URL", "http://127.0.0.1:10101")
MAX_TEXT = 500
GEMINI_TTS_ENV = "TEATENDER_GEMINI_TTS"
GEMINI_TTS_MODEL = os.environ.get("TEATENDER_GEMINI_TTS_MODEL") or "gemini-3.8-flash-tts"
GEMINI_TTS_VOICE = os.environ.get("TEATENDER_GEMINI_TTS_VOICE") or "Algieba"
GEMINI_KEY_ENV = "GEMINI_API_KEY"
GEMINI_PAID_KEY_ENV = "GEMINI_PAID_API_KEY"
GOOGLE_TTS_KEY_ENV = "GOOGLE_TTS_API_KEY"
GOOGLE_TTS_SA_ENV = "GOOGLE_TTS_SERVICE_ACCOUNT_JSON"
CHIRP_TTS_URL = "https://texttospeech.googleapis.com/v1/text:synthesize"

# Chirp 3 HD / Gemini TTS の声一覧は公式ドキュメントから（確認日: 2026-12-15）。
# Chirp: https://docs.cloud.google.com/text-to-speech/docs/chirp3-hd
# Gemini speech-generation: https://ai.google.dev/gemini-api/docs/speech-generation
# 実在の人物名は使わない・模倣しない。note は公式の短い特性のみ（未記載は空）。

# Chirp 3 HD スピーカー名（locale-Chirp3-HD-{Name}）。Gender は公式表のみ。
CHIRP_HD_SPEAKERS = (
    {"name": "Achernar", "gender": "Female", "note_ja": "女性"},
    {"name": "Achird", "gender": "Male", "note_ja": "男性"},
    {"name": "Algenib", "gender": "Male", "note_ja": "男性"},
    {"name": "Algieba", "gender": "Male", "note_ja": "男性"},
    {"name": "Alnilam", "gender": "Male", "note_ja": "男性"},
    {"name": "Aoede", "gender": "Female", "note_ja": "女性"},
    {"name": "Autonoe", "gender": "Female", "note_ja": "女性"},
    {"name": "Callirrhoe", "gender": "Female", "note_ja": "女性"},
    {"name": "Charon", "gender": "Male", "note_ja": "男性"},
    {"name": "Despina", "gender": "Female", "note_ja": "女性"},
    {"name": "Enceladus", "gender": "Male", "note_ja": "男性"},
    {"name": "Erinome", "gender": "Female", "note_ja": "女性"},
    {"name": "Fenrir", "gender": "Male", "note_ja": "男性"},
    {"name": "Gacrux", "gender": "Female", "note_ja": "女性"},
    {"name": "Iapetus", "gender": "Male", "note_ja": "男性"},
    {"name": "Kore", "gender": "Female", "note_ja": "女性"},
    {"name": "Laomedeia", "gender": "Female", "note_ja": "女性"},
    {"name": "Leda", "gender": "Female", "note_ja": "女性"},
    {"name": "Orus", "gender": "Male", "note_ja": "男性"},
    {"name": "Pulcherrima", "gender": "Female", "note_ja": "女性"},
    {"name": "Puck", "gender": "Male", "note_ja": "男性"},
    {"name": "Rasalgethi", "gender": "Male", "note_ja": "男性"},
    {"name": "Sadachbia", "gender": "Male", "note_ja": "男性"},
    {"name": "Sadaltager", "gender": "Male", "note_ja": "男性"},
    {"name": "Schedar", "gender": "Male", "note_ja": "男性"},
    {"name": "Sulafat", "gender": "Female", "note_ja": "女性"},
    {"name": "Umbriel", "gender": "Male", "note_ja": "男性"},
    {"name": "Vindemiatrix", "gender": "Female", "note_ja": "女性"},
    {"name": "Zephyr", "gender": "Female", "note_ja": "女性"},
    {"name": "Zubenelgenubi", "gender": "Male", "note_ja": "男性"},
)
CHIRP_HD_SPEAKER_NAMES = frozenset(s["name"] for s in CHIRP_HD_SPEAKERS)

# Gemini TTS prebuilt voices（公式の英語特性 → 短い和訳。創作しない）。
GEMINI_TTS_VOICES = (
    {"name": "Zephyr", "note": "Bright", "note_ja": "明るい"},
    {"name": "Puck", "note": "Upbeat", "note_ja": "アップビート"},
    {"name": "Charon", "note": "Informative", "note_ja": "説明調"},
    {"name": "Kore", "note": "Firm", "note_ja": "しっかり"},
    {"name": "Fenrir", "note": "Excitable", "note_ja": "活発"},
    {"name": "Leda", "note": "Youthful", "note_ja": "若々しい"},
    {"name": "Orus", "note": "Firm", "note_ja": "しっかり"},
    {"name": "Aoede", "note": "Breezy", "note_ja": "爽やか"},
    {"name": "Callirrhoe", "note": "Easy-going", "note_ja": "穏やか"},
    {"name": "Autonoe", "note": "Bright", "note_ja": "明るい"},
    {"name": "Enceladus", "note": "Breathy", "note_ja": "息づかい"},
    {"name": "Iapetus", "note": "Clear", "note_ja": "明瞭"},
    {"name": "Umbriel", "note": "Easy-going", "note_ja": "穏やか"},
    {"name": "Algieba", "note": "Smooth", "note_ja": "なめらか"},
    {"name": "Despina", "note": "Smooth", "note_ja": "なめらか"},
    {"name": "Erinome", "note": "Clear", "note_ja": "明瞭"},
    {"name": "Algenib", "note": "Gravelly", "note_ja": "しゃがれ"},
    {"name": "Rasalgethi", "note": "Informative", "note_ja": "説明調"},
    {"name": "Laomedeia", "note": "Upbeat", "note_ja": "アップビート"},
    {"name": "Achernar", "note": "Soft", "note_ja": "やわらか"},
    {"name": "Alnilam", "note": "Firm", "note_ja": "しっかり"},
    {"name": "Schedar", "note": "Even", "note_ja": "落ち着いた"},
    {"name": "Gacrux", "note": "Mature", "note_ja": "大人びた"},
    {"name": "Pulcherrima", "note": "Forward", "note_ja": "はっきり"},
    {"name": "Achird", "note": "Friendly", "note_ja": "親しみやすい"},
    {"name": "Zubenelgenubi", "note": "Casual", "note_ja": "くだけた"},
    {"name": "Vindemiatrix", "note": "Gentle", "note_ja": "やさしい"},
    {"name": "Sadachbia", "note": "Lively", "note_ja": "生き生き"},
    {"name": "Sadaltager", "note": "Knowledgeable", "note_ja": "知的"},
    {"name": "Sulafat", "note": "Warm", "note_ja": "あたたかい"},
)
GEMINI_TTS_VOICE_NAMES = frozenset(v["name"] for v in GEMINI_TTS_VOICES)

CHIRP_LANG = {"ja": "ja-JP", "en": "en-US", "ko": "ko-KR"}


def chirp_voice_full_name(lang: str, speaker: str) -> str:
    """ja/en/ko + スピーカー名 → ja-JP-Chirp3-HD-Algieba 形式。"""
    lang = lang if lang in CHIRP_LANG else "ja"
    sp = (speaker or "").strip()
    if sp in CHIRP_HD_SPEAKER_NAMES:
        return f"{CHIRP_LANG[lang]}-Chirp3-HD-{sp}"
    # 既にフル名ならスピーカー部分を検証
    prefix = f"{CHIRP_LANG[lang]}-Chirp3-HD-"
    if sp.startswith(prefix):
        tail = sp[len(prefix):]
        if tail in CHIRP_HD_SPEAKER_NAMES:
            return sp
    for loc in CHIRP_LANG.values():
        p = f"{loc}-Chirp3-HD-"
        if sp.startswith(p) and sp[len(p):] in CHIRP_HD_SPEAKER_NAMES:
            # 言語不一致のフル名 → 要求言語へ付け替え
            return f"{CHIRP_LANG[lang]}-Chirp3-HD-{sp[len(p):]}"
    return ""


def resolve_gemini_voice(requested: str | None = None) -> str:
    """許可リスト外・空は env 既定（それも不正なら Algieba）。"""
    want = (requested or "").strip()
    if want in GEMINI_TTS_VOICE_NAMES:
        return want
    env_v = (GEMINI_TTS_VOICE or "").strip()
    if env_v in GEMINI_TTS_VOICE_NAMES:
        return env_v
    return "Algieba"


DEFAULT_CHIRP_SPEAKER = "Algieba"


def resolve_chirp_voice(lang: str, requested: str | None = None) -> str:
    """許可リスト外・空は TEATENDER_CHIRP_VOICE_* / Algieba（ダンディー感に合わせた既定）。"""
    lang = lang if lang in CHIRP_LANG else "ja"
    full = chirp_voice_full_name(lang, requested or "")
    if full:
        return full
    env_key = {"ja": "TEATENDER_CHIRP_VOICE_JA", "en": "TEATENDER_CHIRP_VOICE_EN", "ko": "TEATENDER_CHIRP_VOICE_KO"}[lang]
    env_v = (os.environ.get(env_key) or "").strip()
    full = chirp_voice_full_name(lang, env_v)
    if full:
        return full
    # env がフル名で別ロケールのときもスピーカーだけ拾う
    if env_v:
        for loc in CHIRP_LANG.values():
            p = f"{loc}-Chirp3-HD-"
            if env_v.startswith(p) and env_v[len(p):] in CHIRP_HD_SPEAKER_NAMES:
                return f"{CHIRP_LANG[lang]}-Chirp3-HD-{env_v[len(p):]}"
    return f"{CHIRP_LANG[lang]}-Chirp3-HD-{DEFAULT_CHIRP_SPEAKER}"


# 後方互換: 言語ごとの既定フル名（status / 旧コード用）
CHIRP_VOICES = {
    "ja": resolve_chirp_voice("ja"),
    "en": resolve_chirp_voice("en"),
    "ko": resolve_chirp_voice("ko"),
}

# Gemini TTS 話し方プリセット（確認日: 2026-12-15）。
# 公式: speech_metadata.style（本文には混ぜない／読み上げない）
# https://ai.google.dev/gemini-api/docs/speech-generation
# 文言は tools/make_algieba_clips.py の STYLE を再利用（2026-12-14 承認）。実在人物の模倣なし。
# ja: 軽い非ネイティブアクセント注記あり / en・ko: 同じ温かい低めの話し方のみ（アクセント注記なし）。
# 既定の話速（Gemini/browser: はやめ。Chirp は落ち着いた遅めを別既定）。
DEFAULT_SPEAKING_RATE = 1.2
DEFAULT_CHIRP_SPEAKING_RATE = 0.95
MIN_SPEAKING_RATE = 0.7
MAX_SPEAKING_RATE = 1.4

_DANDY_CORE = (
    "A dandy, suave gentleman radio host in his late 40s to 50s on a bright, friendly late-night radio show. "
    "Deep, low, warm voice with a slightly husky, smoky texture; brisk, lively radio tempo — confident and warm, with a smile you can hear. "
    "Keep pauses short; never drag or linger. Bright and inviting, never gloomy, menacing or overly dramatic."
)
STYLE_DANDY_JA = (
    _DANDY_CORE + " "
    "He is not a native Japanese speaker: he speaks fluent, natural Japanese "
    "with a light, friendly non-native accent (slightly English-influenced vowels and intonation). "
    "Keep the accent respectful and natural, never exaggerated or comedic. "
    "Speak at a lively, slightly brisk pace suitable for talk radio. "
    "Read the Japanese text exactly as written."
)
STYLE_DANDY_OTHER = (
    _DANDY_CORE + " "
    "Warm, low, smooth delivery at a lively radio clip — short pauses, no unhurried drag. "
    "Read the text exactly as written."
)
# id → メタ。instruction は lang で解決。
SPEAKING_STYLE_PRESETS = (
    {
        "id": "dandy_algieba",
        "label_ja": "ダンディー（Algieba）★おすすめ",
        "voice": "Algieba",
        "recommended": True,
        "hint_ja": "明るく落ち着いたラジオホスト。低め・温かく・なめらか（Gemini TTS のみ）",
    },
    {
        "id": "none",
        "label_ja": "スタイルなし",
        "voice": None,
        "recommended": False,
        "hint_ja": "声のプリセットだけ。話し方の指示は付けません",
    },
)
SPEAKING_STYLE_IDS = frozenset(p["id"] for p in SPEAKING_STYLE_PRESETS)
DEFAULT_GEMINI_STYLE = "dandy_algieba"


def resolve_speaking_style(style_id: str | None, lang: str = "ja") -> tuple[str, str]:
    """(style_id, style_text)。不正・空は none。dandy は言語別テキスト。"""
    sid = (style_id or "").strip() or "none"
    if sid not in SPEAKING_STYLE_IDS:
        sid = "none"
    if sid == "none":
        return "none", ""
    if sid == "dandy_algieba":
        text = STYLE_DANDY_JA if (lang or "ja") == "ja" else STYLE_DANDY_OTHER
        return sid, text
    return "none", ""


def style_forces_voice(style_id: str | None) -> str | None:
    """プリセットが声を固定する場合その名前。"""
    sid = (style_id or "").strip()
    for p in SPEAKING_STYLE_PRESETS:
        if p["id"] == sid and p.get("voice"):
            return p["voice"]
    return None

AIVIS_VOICES = {
    "aivis_fumifumi": {"speaker": 606865152, "label": "AivisSpeech fumifumi（ローカル・無料・落ち着いた声）",
                       "params": {"speedScale": 1.0, "intonationScale": 1.15, "tempoDynamicsScale": 1.1, "pitchScale": 0.0}},
    "aivis_lux": {"speaker": 2031733024, "label": "AivisSpeech Lux（ローカル・無料・若い男性）",
                  "params": {"speedScale": 1.05, "intonationScale": 1.25, "tempoDynamicsScale": 1.15, "pitchScale": 0.0}},
}
VOICES = ("browser", "aida", "aivis_fumifumi", "aivis_lux", "algieba", "gemini_tts", "chirp3_hd")
FREE_TTS = ("browser", "aida", "algieba", "aivis_fumifumi", "aivis_lux", "gemini_tts")
PAID_TTS = ("chirp3_hd", "gemini_tts")  # gemini_tts は有料キーでも可
_lock = threading.Lock()
_probe = {"t": 0.0, "ok": False}


class VoiceUnavailable(Exception):
    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


def gemini_tts_enabled():
    return os.environ.get(GEMINI_TTS_ENV, "").strip() in ("1", "true", "yes", "on")


def google_tts_key_present(env=None) -> bool:
    e = env if env is not None else os.environ
    return bool((e.get(GOOGLE_TTS_KEY_ENV) or "").strip() or (e.get(GOOGLE_TTS_SA_ENV) or "").strip())


def key(text):
    return hashlib.sha1(text.encode("utf-8")).hexdigest()


def clean(text):
    t = " ".join(str(text or "").split()).strip()
    if not t:
        raise ValueError("text が空です")
    if len(t) > MAX_TEXT:
        raise ValueError("text が長すぎます")
    return t


# 読み上げ専用。表示ラベルは Latin のままでもよい。
SHOW_NAME_SPOKEN = {
    "ja": "ティーテンダー",
    "en": "Tea Tender",
    "ko": "티텐더",
}


def normalize_spoken_show_name(text: str, lang: str = "ja") -> str:
    """TTS 直前の番組名正規化。teatender / tea tender → ティーテンダー / Tea Tender / 티텐더。"""
    spoken = SHOW_NAME_SPOKEN.get(lang) or SHOW_NAME_SPOKEN["ja"]
    # tea + 任意空白 + tender（一語 teatender も含む）
    return re.sub(r"tea\s*tender", spoken, text or "", flags=re.I)


def chirp_pronounce(text: str, lang: str = "ja") -> str:
    """番組名の読みを安定させる（全 TTS 共通）。"""
    return normalize_spoken_show_name(text, lang)


def clamp_speaking_rate(rate) -> float:
    try:
        r = float(rate)
    except (TypeError, ValueError):
        r = DEFAULT_SPEAKING_RATE
    if r <= 0:
        r = DEFAULT_SPEAKING_RATE
    return round(max(MIN_SPEAKING_RATE, min(MAX_SPEAKING_RATE, r)), 2)


def wav_duration_sec(data: bytes) -> float | None:
    """LINEAR16 PCM WAV の長さ（秒）。非対応形式は None。"""
    if not data or len(data) < 44 or data[:4] != b"RIFF" or data[8:12] != b"WAVE":
        return None
    i = 12
    fmt = None
    data_off = data_size = None
    while i + 8 <= len(data):
        chunk_id = data[i:i + 4]
        chunk_sz = int.from_bytes(data[i + 4:i + 8], "little")
        chunk_data_off = i + 8
        if chunk_id == b"fmt " and chunk_sz >= 16:
            fmt = data[chunk_data_off:chunk_data_off + chunk_sz]
        elif chunk_id == b"data":
            data_off = chunk_data_off
            data_size = chunk_sz
            break
        i = chunk_data_off + chunk_sz + (chunk_sz & 1)
    if not fmt or data_off is None or data_size is None:
        return None
    channels = int.from_bytes(fmt[2:4], "little")
    sample_rate = int.from_bytes(fmt[4:8], "little")
    bits = int.from_bytes(fmt[14:16], "little")
    if sample_rate <= 0 or bits <= 0 or channels <= 0:
        return None
    frame = channels * (bits // 8)
    if frame <= 0:
        return None
    n_frames = max(0, int(data_size) // frame)
    return n_frames / float(sample_rate)


def trim_wav_silence(data: bytes, *, thresh: int = 480, pad_ms: int = 35) -> bytes:
    """LINEAR16 PCM WAV の先頭・末尾の無音を短く切る。非対応形式はそのまま返す。"""
    if not data or len(data) < 44 or data[:4] != b"RIFF" or data[8:12] != b"WAVE":
        return data
    # fmt / data チャンクを探す
    i = 12
    fmt = None
    data_off = data_size = None
    while i + 8 <= len(data):
        chunk_id = data[i:i + 4]
        chunk_sz = int.from_bytes(data[i + 4:i + 8], "little")
        chunk_data_off = i + 8
        if chunk_id == b"fmt " and chunk_sz >= 16:
            fmt = data[chunk_data_off:chunk_data_off + chunk_sz]
        elif chunk_id == b"data":
            data_off = chunk_data_off
            data_size = chunk_sz
            break
        i = chunk_data_off + chunk_sz + (chunk_sz & 1)
    if not fmt or data_off is None or data_size is None:
        return data
    audio_format = int.from_bytes(fmt[0:2], "little")
    channels = int.from_bytes(fmt[2:4], "little")
    sample_rate = int.from_bytes(fmt[4:8], "little")
    bits = int.from_bytes(fmt[14:16], "little")
    if audio_format != 1 or bits != 16 or channels not in (1, 2) or sample_rate <= 0:
        return data
    pcm = data[data_off:data_off + data_size]
    frame = channels * 2
    if frame <= 0 or len(pcm) < frame * 8:
        return data
    n_frames = len(pcm) // frame
    # フレーム平均振幅
    samples = array.array("h")
    samples.frombytes(pcm[: n_frames * frame])
    if samples.itemsize != 2:
        return data

    def frame_amp(fi: int) -> int:
        base = fi * channels
        if channels == 1:
            return abs(samples[base])
        return (abs(samples[base]) + abs(samples[base + 1])) // 2

    start = 0
    while start < n_frames and frame_amp(start) < thresh:
        start += 1
    end = n_frames - 1
    while end > start and frame_amp(end) < thresh:
        end -= 1
    pad = max(0, int(sample_rate * pad_ms / 1000))
    start = max(0, start - pad)
    end = min(n_frames - 1, end + pad)
    if start <= 0 and end >= n_frames - 1:
        return data
    new_pcm = pcm[start * frame:(end + 1) * frame]
    # ヘッダを組み直し（元の fmt を維持、data サイズ更新）
    out = bytearray()
    out += b"RIFF"
    out += (36 + len(new_pcm)).to_bytes(4, "little")
    out += b"WAVEfmt "
    out += (16).to_bytes(4, "little")
    out += fmt[:16]
    out += b"data"
    out += len(new_pcm).to_bytes(4, "little")
    out += new_pcm
    return bytes(out)


def aivis_ok(timeout=0.6):
    now = time.monotonic()
    if now - _probe["t"] < 30:
        return _probe["ok"]
    try:
        with urllib.request.urlopen(AIVIS_URL + "/version", timeout=timeout) as r:
            ok = r.status == 200
    except (urllib.error.URLError, OSError):
        ok = False
    _probe.update(t=now, ok=ok)
    return ok


def algieba_clips():
    d = CACHE_DIR / "algieba"
    return len(list(d.glob("*.wav"))) if d.is_dir() else 0


def _post(url, data=None, ctype=None, timeout=30, headers=None):
    hdrs = dict(headers or {})
    if ctype:
        hdrs["Content-Type"] = ctype
    req = urllib.request.Request(url, data=data, method="POST", headers=hdrs)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read(), {k.lower(): v for k, v in r.headers.items()}


def synth(voice, text, *, lang="ja", paid=False, tts_voice=None, tts_style=None, session_id=None, speaking_rate=None):
    """(bytes, content-type)。キャッシュがあればそれを返す。

    tts_voice: Gemini は prebuilt 名、Chirp はスピーカー名またはフル名。
    tts_style: Gemini のみ speaking style id（dandy_algieba / none）。Chirp は無視。
    speaking_rate: Chirp は API speakingRate。Gemini はスタイル＋クライアント再生倍率。
    session_id: 任意。Notion 利用ログのセッション累計に載せる。
    未指定・不正時は env 既定へフォールバック（サーバー側 allowlist 検証）。
    """
    if voice not in VOICES or voice in ("browser", "aida"):
        raise ValueError("voice が不正です")
    text = clean(text)
    # 全エンジン共通：teatender を言語ごとの読みに揃えてから合成
    text = normalize_spoken_show_name(text, lang)
    # Chirp は落ち着いた既定（0.95）。Gemini/その他は DEFAULT_SPEAKING_RATE。
    if speaking_rate is not None:
        rate = clamp_speaking_rate(speaking_rate)
    elif voice == "chirp3_hd":
        rate = clamp_speaking_rate(DEFAULT_CHIRP_SPEAKING_RATE)
    else:
        rate = clamp_speaking_rate(DEFAULT_SPEAKING_RATE)
    style_id, style_text = ("none", "")
    if voice == "gemini_tts":
        style_id, style_text = resolve_speaking_style(tts_style, lang)
        forced = style_forces_voice(style_id)
        gemini_v = resolve_gemini_voice(forced or tts_voice)
    else:
        gemini_v = ""
    chirp_v = resolve_chirp_voice(lang, tts_voice) if voice == "chirp3_hd" else ""
    # Chirp / Gemini TTS だけ言語・声名・スタイル・有料・話速をキャッシュキーに含める
    if voice == "gemini_tts":
        cache_name = key(text + "|" + lang + "|" + gemini_v + "|" + style_id + f"|r{rate}" + ("|p" if paid else "")) + ".wav"
    elif voice == "chirp3_hd":
        cache_name = key(text + "|" + lang + "|" + chirp_v + f"|r{rate}|p") + ".wav"
    else:
        cache_name = key(text + f"|r{rate}") + ".wav"
    f = CACHE_DIR / voice / cache_name
    if f.is_file():
        return f.read_bytes(), "audio/wav"
    if voice == "algieba":
        raise VoiceUnavailable("not_cached")
    if voice == "gemini_tts":
        return _synth_gemini_tts(
            text, f, paid=paid, voice_name=gemini_v, style_text=style_text, style_id=style_id,
            session_id=session_id, speaking_rate=rate,
        )
    if voice == "chirp3_hd":
        return _synth_chirp(
            text, f, lang=lang, paid=True, voice_name=chirp_v, session_id=session_id,
            speaking_rate=rate,
        )
    v = AIVIS_VOICES[voice]
    with _lock:
        if f.is_file():
            return f.read_bytes(), "audio/wav"
        try:
            raw, _ = _post(f"{AIVIS_URL}/audio_query?speaker={v['speaker']}&text=" + urllib.parse.quote(text))
            q = json.loads(raw)
            q.update(v["params"])
            # 話速を speedScale に反映（フォールバック経路）
            base_speed = float(q.get("speedScale") or 1.0)
            q["speedScale"] = round(base_speed * rate / 1.0, 3)
            wav, _ = _post(f"{AIVIS_URL}/synthesis?speaker={v['speaker']}", json.dumps(q).encode("utf-8"), "application/json", 60)
            wav = trim_wav_silence(wav)
        except (urllib.error.URLError, OSError, ValueError):
            _probe.update(t=time.monotonic(), ok=False)
            raise VoiceUnavailable("engine_down")
        f.parent.mkdir(parents=True, exist_ok=True)
        tmp = f.with_suffix(".tmp")
        tmp.write_bytes(wav)
        tmp.replace(f)
        return wav, "audio/wav"


def _gemini_tts_key(paid: bool) -> str:
    """paid=True は有料キーのみ（無料キーへフォールバックしない）。"""
    if paid:
        return (os.environ.get(GEMINI_PAID_KEY_ENV) or "").strip()
    return (os.environ.get(GEMINI_KEY_ENV) or "").strip()


def _synth_gemini_tts(text, cache_path: Path, paid=False, voice_name=None, style_text="", style_id="none", session_id=None, speaking_rate=None):
    """Gemini TTS。style は speechMetadata.style に載せ、本文には混ぜない（読み上げ防止）。

    話速はスタイル文言（brisk）＋クライアント playbackRate。API に speakingRate が無いため。
    公式: https://ai.google.dev/gemini-api/docs/speech-generation
    / https://docs.cloud.google.com/gemini/platform/models/text-to-speech （確認日 2026-12-15）
    """
    _ = speaking_rate  # キャッシュキー用に呼び出し側で使用済み
    import usage as usage_mod
    if not gemini_tts_enabled():
        raise VoiceUnavailable("tts_disabled")
    api_key = _gemini_tts_key(paid)
    if not api_key:
        raise VoiceUnavailable("no_key")
    ok, reason = usage_mod.can_use_tts(paid, "gemini_tts", len(text))
    if not ok:
        if session_id and reason in ("daily_cap", "monthly_budget", "quota"):
            try:
                import usage_log as _ulog
                _ulog.flush_cap(session_id, memo=f"gemini_tts_{reason}")
            except Exception:
                pass
        raise VoiceUnavailable(reason or "daily_cap")
    voice_name = resolve_gemini_voice(voice_name)
    style_text = (style_text or "").strip()
    with _lock:
        if cache_path.is_file():
            try:
                usage_mod.record_tts(paid, "gemini_tts", len(text), from_cache=True)
            except Exception:
                pass
            return cache_path.read_bytes(), "audio/wav"
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{GEMINI_TTS_MODEL}:generateContent"
        # 本文は verbatim。スタイルは speechMetadata（読み上げない）
        part = {"text": text}
        if style_text:
            part["speechMetadata"] = {"style": style_text}
        body = {
            "contents": [{"role": "user", "parts": [part]}],
            "generationConfig": {
                "responseModalities": ["AUDIO"],
                "speechConfig": {
                    "voiceConfig": {"prebuiltVoiceConfig": {"voiceName": voice_name}}
                },
            },
        }
        audio_tokens = None
        try:
            raw, hdrs = _post(url, json.dumps(body).encode("utf-8"), "application/json", 60,
                              headers={"x-goog-api-key": api_key})
            try:
                usage_mod.note_ratelimit("gemini_tts", hdrs)
            except Exception:
                pass
            j = json.loads(raw.decode("utf-8"))
            parts = (((j.get("candidates") or [{}])[0].get("content") or {}).get("parts") or [])
            inline = None
            for p in parts:
                if p.get("inlineData") or p.get("inline_data"):
                    inline = p.get("inlineData") or p.get("inline_data")
                    break
            if not inline or not inline.get("data"):
                raise VoiceUnavailable("bad_response")
            wav = base64.b64decode(inline["data"])
            u = j.get("usageMetadata") or j.get("usage_metadata") or {}
            _at = u.get("candidatesTokenCount") or u.get("totalTokenCount")
            try:
                audio_tokens = int(_at) if _at is not None else None
            except (TypeError, ValueError):
                audio_tokens = None
        except VoiceUnavailable:
            raise
        except urllib.error.HTTPError as e:
            if e.code == 429:
                try:
                    usage_mod.mark_exhausted("gemini_tts")
                except Exception:
                    pass
                if session_id:
                    try:
                        import usage_log as _ulog
                        _ulog.flush_cap(session_id, memo="gemini_tts_rate_limit")
                    except Exception:
                        pass
                raise VoiceUnavailable("rate_limit")
            raise VoiceUnavailable("tts_error")
        except (urllib.error.URLError, OSError, ValueError, KeyError):
            raise VoiceUnavailable("tts_error")
        wav = trim_wav_silence(wav)
        # 課金は実音声の長さ（秒×25 トークン）を優先。API の candidates は参考。
        import usage_cost as cost
        audio_sec = wav_duration_sec(wav)
        if audio_sec is not None:
            audio_tokens = cost.gemini_tts_audio_tokens_from_sec(audio_sec)
        elif audio_tokens is None:
            # 長さ不明時は予約と同程度の保守推定
            audio_tokens, _ = cost.gemini_tts_reserve_estimate(len(text))
            audio_sec = None
        usage_mod.record_tts(
            paid, "gemini_tts", len(text),
            audio_tokens=audio_tokens, audio_sec=audio_sec, input_chars=len(text),
        )
        if session_id:
            try:
                import usage_log as _ulog
                _ulog.note_tts(
                    session_id, paid=paid, provider="gemini_tts", chars=len(text),
                    audio_tokens=audio_tokens, audio_sec=audio_sec,
                )
            except Exception:
                pass
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = cache_path.with_suffix(".tmp")
        tmp.write_bytes(wav)
        tmp.replace(cache_path)
        return wav, "audio/wav"


def _google_tts_auth_header_and_url():
    """API キーは x-goog-api-key ヘッダで送る（URL ?key= は使わない）。"""
    api_key = (os.environ.get(GOOGLE_TTS_KEY_ENV) or "").strip()
    if api_key:
        return {"x-goog-api-key": api_key}, CHIRP_TTS_URL
    sa_raw = (os.environ.get(GOOGLE_TTS_SA_ENV) or "").strip()
    if not sa_raw:
        raise VoiceUnavailable("no_key")
    # サービスアカウントは本番では OAuth が必要。ここでは未対応を明示し API キーを推奨。
    # （テストはモック HTTP。実運用は GOOGLE_TTS_API_KEY を推奨）
    raise VoiceUnavailable("sa_not_implemented")


def _synth_chirp(text, cache_path: Path, lang="ja", paid=True, voice_name=None, session_id=None, speaking_rate=None):
    import usage as usage_mod
    if not google_tts_key_present():
        raise VoiceUnavailable("no_key")
    ok, reason = usage_mod.can_use_tts(True, "chirp3_hd", len(text))
    if not ok:
        if session_id and reason in ("daily_cap", "monthly_budget", "quota"):
            try:
                import usage_log as _ulog
                _ulog.flush_cap(session_id, memo=f"chirp_{reason}")
            except Exception:
                pass
        raise VoiceUnavailable(reason or "daily_cap")
    lang = lang if lang in CHIRP_LANG else "ja"
    voice_name = resolve_chirp_voice(lang, voice_name)
    lang_code = CHIRP_LANG[lang]
    # Chirp audioConfig は speakingRate のみ（SSML style 非対応）
    rate = clamp_speaking_rate(
        speaking_rate if speaking_rate is not None else DEFAULT_CHIRP_SPEAKING_RATE
    )
    with _lock:
        if cache_path.is_file():
            try:
                usage_mod.record_tts(True, "chirp3_hd", len(text), from_cache=True)
            except Exception:
                pass
            return cache_path.read_bytes(), "audio/wav"
        headers, url = _google_tts_auth_header_and_url()
        body = {
            "input": {"text": text},
            "voice": {"languageCode": lang_code, "name": voice_name},
            "audioConfig": {
                "audioEncoding": "LINEAR16",
                "sampleRateHertz": 24000,
                "speakingRate": rate,
            },
        }
        try:
            raw, hdrs = _post(url, json.dumps(body).encode("utf-8"), "application/json", 60, headers=headers or None)
            try:
                usage_mod.note_ratelimit("chirp3_hd", hdrs)
            except Exception:
                pass
            j = json.loads(raw.decode("utf-8"))
            b64 = j.get("audioContent")
            if not b64:
                raise VoiceUnavailable("bad_response")
            wav = base64.b64decode(b64)
        except VoiceUnavailable:
            raise
        except urllib.error.HTTPError as e:
            if e.code == 429:
                try:
                    usage_mod.mark_exhausted("chirp3_hd")
                except Exception:
                    pass
                if session_id:
                    try:
                        import usage_log as _ulog
                        _ulog.flush_cap(session_id, memo="chirp_rate_limit")
                    except Exception:
                        pass
                raise VoiceUnavailable("rate_limit")
            raise VoiceUnavailable("tts_error")
        except (urllib.error.URLError, OSError, ValueError, KeyError):
            raise VoiceUnavailable("tts_error")
        usage_mod.record_tts(True, "chirp3_hd", len(text))
        if session_id:
            try:
                import usage_log as _ulog
                _ulog.note_tts(session_id, paid=True, provider="chirp3_hd", chars=len(text))
            except Exception:
                pass
        # LINEAR16 生PCMなら WAV ヘッダを付けてから無音トリム
        if not (wav[:4] == b"RIFF"):
            sr = 24000
            channels = 1
            bits = 16
            byte_rate = sr * channels * bits // 8
            block = channels * bits // 8
            header = struct.pack(
                "<4sI4s4sIHHIIHH4sI",
                b"RIFF", 36 + len(wav), b"WAVE", b"fmt ", 16,
                1, channels, sr, byte_rate, block, bits, b"data", len(wav),
            )
            wav = header + wav
        wav = trim_wav_silence(wav)
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = cache_path.with_suffix(".tmp")
        tmp.write_bytes(wav)
        tmp.replace(cache_path)
        return wav, "audio/wav"


# 固定文での声比較（⚙）。言語ごとに同一テキスト。
VOICE_COMPARE_LINES = {
    "ja": "きょうはティーテンダーの時間です。短い意見を、ひとつ聞かせてください。",
    "en": "This is Tea Tender. Tell me one short thought of yours.",
    "ko": "오늘은 티텐더 시간이에요. 짧은 생각 하나만 들려주세요.",
}


def status():
    ok = aivis_ok()
    n = algieba_clips()
    try:
        from narrator.aida_voice import get_bank
        aida = get_bank()
        aida_ok = aida.available
        aida_credit = aida.credit if aida_ok else ""
    except Exception:
        aida_ok, aida_credit = False, ""
    tts_on = gemini_tts_enabled()
    chirp_ok = google_tts_key_present()
    opts = [
        {"value": "browser", "label": "端末の声（ブラウザ読み上げ・無料）", "available": True,
         "hint": "Web Speech API。言語ごとの端末ボイス（高品質優先）", "paid": False, "tier": "free"},
    ]
    if aida_ok:
        opts.append({"value": "aida", "label": "阿井田 茂（事前読み上げ・日本語の定型のみ・無料）", "available": True,
                     "hint": "日本語の固定フレーズにクリップがあるときだけ。他は端末の声",
                     "paid": False, "tier": "free"})
    opts.append({"value": "aivis_fumifumi", "label": AIVIS_VOICES["aivis_fumifumi"]["label"],
                 "available": ok, "paid": False, "tier": "free"})
    opts.append({"value": "aivis_lux", "label": AIVIS_VOICES["aivis_lux"]["label"],
                 "available": ok, "paid": False, "tier": "free"})
    opts.append({"value": "algieba", "label": f"Algieba（作り置き {n} 本だけ・無い行は予備の声）",
                 "available": True, "paid": False, "tier": "free"})
    free_gemini_key = bool((os.environ.get(GEMINI_KEY_ENV) or "").strip())
    paid_gemini_key = bool((os.environ.get(GEMINI_PAID_KEY_ENV) or "").strip())
    opts.append({
        "value": "gemini_tts",
        "label": "Gemini TTS" + ("（有効）" if tts_on else "（未設定）"),
        # 無料欄は無料キー、有料欄は有料キー。片方だけでは「両方選べる」ように見せない。
        "available": bool(tts_on and free_gemini_key),
        "available_paid": bool(tts_on and paid_gemini_key),
        "hint": (
            f"モデル {GEMINI_TTS_MODEL} / 既定の声 {resolve_gemini_voice()}。TEATENDER_GEMINI_TTS=1 が必要。"
            + (" 有料キー無しでは有料の声としては使えません。" if tts_on and not paid_gemini_key else "")
            if tts_on else "サーバーで TEATENDER_GEMINI_TTS=1 を明示しないと使えません"
        ),
        "paid": False,
        "tier": "both",
        "enabled_by_env": tts_on,
        "key_present": free_gemini_key or paid_gemini_key,
        "paid_key_present": paid_gemini_key,
    })
    opts.append({
        "value": "chirp3_hd",
        "label": f"Chirp 3 HD（有料・既定 {DEFAULT_CHIRP_SPEAKER}）",
        "available": chirp_ok,
        "hint": (
            f"既定スピーカー {DEFAULT_CHIRP_SPEAKER}（ja/en/ko）。speakingRate のみ（既定 {DEFAULT_CHIRP_SPEAKING_RATE}）。"
            "スタイル指示は Gemini TTS（dandy_algieba）で聞き比べ。"
            if chirp_ok else "GOOGLE_TTS_API_KEY 未設定・無効"
        ),
        "paid": True,
        "tier": "paid",
        "key_present": chirp_ok,
        "voices": {k: resolve_chirp_voice(k) for k in CHIRP_LANG},
        "default_speaker": DEFAULT_CHIRP_SPEAKER,
    })
    default = "browser"
    credit = aida_credit or ("音声: AivisSpeech（fumifumi / Lux, ACML 1.0）" if ok else "")
    chirp_remaining = None
    try:
        import usage_log as _ulog
        chirp_remaining = _ulog.chirp_free_monthly_remaining()
    except Exception:
        chirp_remaining = None
    return {
        "options": opts, "default": default, "aivis": ok, "algieba_clips": n, "aida": aida_ok,
        "gemini_tts": tts_on, "gemini_tts_model": GEMINI_TTS_MODEL,
        "gemini_tts_voice": resolve_gemini_voice(),
        "gemini_tts_voices": [
            {"name": v["name"], "note": v["note"], "note_ja": v["note_ja"]} for v in GEMINI_TTS_VOICES
        ],
        "speaking_styles": [
            {
                "id": p["id"],
                "label": p["label_ja"],
                "voice": p.get("voice"),
                "recommended": bool(p.get("recommended")),
                "hint": p.get("hint_ja") or "",
            }
            for p in SPEAKING_STYLE_PRESETS
        ],
        "default_speaking_style": DEFAULT_GEMINI_STYLE,
        "chirp3_hd": chirp_ok,
        "default_chirp_speaker": DEFAULT_CHIRP_SPEAKER,
        "default_chirp_speaking_rate": DEFAULT_CHIRP_SPEAKING_RATE,
        "chirp_voices": {k: resolve_chirp_voice(k) for k in CHIRP_LANG},
        "chirp_speakers": [
            {"name": s["name"], "gender": s["gender"], "note_ja": s["note_ja"]} for s in CHIRP_HD_SPEAKERS
        ],
        "chirp_free_monthly_remaining": chirp_remaining,
        "compare_lines": VOICE_COMPARE_LINES,
        "defaults": {"free": "browser", "paid": "chirp3_hd" if chirp_ok else "browser"},
        "credit": credit,
        # ドキュメント出典（クライアント表示用）
        "voice_docs": {
            "chirp3_hd": "https://docs.cloud.google.com/text-to-speech/docs/chirp3-hd",
            "gemini_tts": "https://ai.google.dev/gemini-api/docs/speech-generation",
            "checked": "2026-12-15",
        },
    }


def resolve_tts(name: str, *, paid_mode: bool) -> tuple[str, str]:
    """実際に使う voice 名とフォールバック理由。"""
    st = status()
    by_val = {o["value"]: o for o in st["options"]}
    want = name or (st["defaults"]["paid"] if paid_mode else st["defaults"]["free"])
    opt = by_val.get(want)
    if opt and opt.get("available"):
        if paid_mode and want == "chirp3_hd" and not google_tts_key_present():
            return "browser", "no_key"
        return want, ""
    # フォールバック
    if paid_mode and by_val.get("chirp3_hd", {}).get("available"):
        return "chirp3_hd", "fallback"
    return "browser", "fallback"
