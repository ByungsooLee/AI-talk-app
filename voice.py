"""読み上げの声（サーバー側）。

- browser / aida : 画面側（Web Speech / 事前MP3）。サーバーは何もしない。
- aivis_*        : ローカル AivisSpeech（任意）
- algieba        : 事前クリップのみ（Gemini は呼ばない）
- gemini_tts     : TEATENDER_GEMINI_TTS=1 のときだけ有効な有料TTS。未設定なら絶対に呼ばない。
"""
import hashlib
import json
import os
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

AIVIS_VOICES = {
    "aivis_fumifumi": {"speaker": 606865152, "label": "AivisSpeech fumifumi（ローカル・無料・落ち着いた声）",
                       "params": {"speedScale": 1.0, "intonationScale": 1.15, "tempoDynamicsScale": 1.1, "pitchScale": 0.0}},
    "aivis_lux": {"speaker": 2031733024, "label": "AivisSpeech Lux（ローカル・無料・若い男性）",
                  "params": {"speedScale": 1.05, "intonationScale": 1.25, "tempoDynamicsScale": 1.15, "pitchScale": 0.0}},
}
VOICES = ("browser", "aida", "aivis_fumifumi", "aivis_lux", "algieba", "gemini_tts")
_lock = threading.Lock()
_probe = {"t": 0.0, "ok": False}


class VoiceUnavailable(Exception):
    def __init__(self, reason):
        super().__init__(reason)
        self.reason = reason


def gemini_tts_enabled():
    return os.environ.get(GEMINI_TTS_ENV, "").strip() in ("1", "true", "yes", "on")


def key(text):
    return hashlib.sha1(text.encode("utf-8")).hexdigest()


def clean(text):
    t = " ".join(str(text or "").split()).strip()
    if not t:
        raise ValueError("text が空です")
    if len(t) > MAX_TEXT:
        raise ValueError("text が長すぎます")
    return t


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
        return r.read()


def synth(voice, text):
    """(bytes, content-type)。キャッシュがあればそれを返す。"""
    if voice not in VOICES or voice in ("browser", "aida"):
        raise ValueError("voice が不正です")
    text = clean(text)
    f = CACHE_DIR / voice / (key(text) + ".wav")
    if f.is_file():
        return f.read_bytes(), "audio/wav"
    if voice == "algieba":
        raise VoiceUnavailable("not_cached")
    if voice == "gemini_tts":
        return _synth_gemini_tts(text, f)
    v = AIVIS_VOICES[voice]
    with _lock:
        if f.is_file():
            return f.read_bytes(), "audio/wav"
        try:
            q = json.loads(_post(f"{AIVIS_URL}/audio_query?speaker={v['speaker']}&text=" + urllib.parse.quote(text)))
            q.update(v["params"])
            wav = _post(f"{AIVIS_URL}/synthesis?speaker={v['speaker']}", json.dumps(q).encode("utf-8"), "application/json", 60)
        except (urllib.error.URLError, OSError, ValueError):
            _probe.update(t=time.monotonic(), ok=False)
            raise VoiceUnavailable("engine_down")
        f.parent.mkdir(parents=True, exist_ok=True)
        tmp = f.with_suffix(".tmp")
        tmp.write_bytes(wav)
        tmp.replace(f)
        return wav, "audio/wav"


def _synth_gemini_tts(text, cache_path: Path):
    if not gemini_tts_enabled():
        raise VoiceUnavailable("tts_disabled")
    api_key = os.environ.get(GEMINI_KEY_ENV, "")
    if not api_key:
        raise VoiceUnavailable("no_key")
    with _lock:
        if cache_path.is_file():
            return cache_path.read_bytes(), "audio/wav"
        # Gemini TTS generateContent style (audio). If API shape differs, fail soft.
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{GEMINI_TTS_MODEL}:generateContent"
        body = {
            "contents": [{"role": "user", "parts": [{"text": text}]}],
            "generationConfig": {
                "responseModalities": ["AUDIO"],
                "speechConfig": {
                    "voiceConfig": {"prebuiltVoiceConfig": {"voiceName": GEMINI_TTS_VOICE}}
                },
            },
        }
        try:
            raw = _post(url, json.dumps(body).encode("utf-8"), "application/json", 60,
                        headers={"x-goog-api-key": api_key})
            j = json.loads(raw.decode("utf-8"))
            parts = (((j.get("candidates") or [{}])[0].get("content") or {}).get("parts") or [])
            inline = None
            for p in parts:
                if p.get("inlineData") or p.get("inline_data"):
                    inline = p.get("inlineData") or p.get("inline_data")
                    break
            if not inline or not inline.get("data"):
                raise VoiceUnavailable("bad_response")
            import base64
            wav = base64.b64decode(inline["data"])
        except VoiceUnavailable:
            raise
        except (urllib.error.URLError, OSError, ValueError, KeyError):
            raise VoiceUnavailable("tts_error")
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = cache_path.with_suffix(".tmp")
        tmp.write_bytes(wav)
        tmp.replace(cache_path)
        return wav, "audio/wav"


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
    opts = [
        {"value": "browser", "label": "端末の声（ブラウザ読み上げ・無料）", "available": True,
         "hint": "Web Speech API。言語ごとの端末ボイス（高品質優先）"},
    ]
    if aida_ok:
        opts.append({"value": "aida", "label": "阿井田 茂（事前読み上げ・日本語の定型のみ・無料）", "available": True,
                     "hint": "日本語の固定フレーズにクリップがあるときだけ。他は端末の声"})
    opts.append({"value": "aivis_fumifumi", "label": AIVIS_VOICES["aivis_fumifumi"]["label"], "available": ok})
    opts.append({"value": "aivis_lux", "label": AIVIS_VOICES["aivis_lux"]["label"], "available": ok})
    opts.append({"value": "algieba", "label": f"Algieba（作り置き {n} 本だけ・無い行は予備の声）", "available": True})
    opts.append({
        "value": "gemini_tts",
        "label": "Gemini TTS（有料）" if tts_on else "Gemini TTS（未設定・有料・要設定）",
        "available": bool(tts_on),
        "hint": f"モデル {GEMINI_TTS_MODEL} / 声 {GEMINI_TTS_VOICE}。TEATENDER_GEMINI_TTS=1 が必要" if tts_on
                else "サーバーで TEATENDER_GEMINI_TTS=1 を明示しないと使えません（課金）",
        "paid": True,
        "enabled_by_env": tts_on,
    })
    # フリートーク既定は端末の声
    default = "browser"
    credit = aida_credit or ("音声: AivisSpeech（fumifumi / Lux, ACML 1.0）" if ok else "")
    return {
        "options": opts, "default": default, "aivis": ok, "algieba_clips": n, "aida": aida_ok,
        "gemini_tts": tts_on, "gemini_tts_model": GEMINI_TTS_MODEL, "gemini_tts_voice": GEMINI_TTS_VOICE,
        "credit": credit,
    }
