"""読み上げの声（サーバー側）。

- browser / aida : 画面側（Web Speech / 事前MP3）。サーバーは何もしない。
- aivis_*        : ローカル AivisSpeech（任意）
- algieba        : 事前クリップのみ（Gemini は呼ばない）
- gemini_tts     : TEATENDER_GEMINI_TTS=1 のとき有効。無料キー既定、有料モードでは paid キー可。
- chirp3_hd      : Google Cloud Text-to-Speech Chirp 3 HD（GOOGLE_TTS_API_KEY またはサービスアカウント JSON）。
"""
import base64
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
GEMINI_PAID_KEY_ENV = "GEMINI_PAID_API_KEY"
GOOGLE_TTS_KEY_ENV = "GOOGLE_TTS_API_KEY"
GOOGLE_TTS_SA_ENV = "GOOGLE_TTS_SERVICE_ACCOUNT_JSON"
CHIRP_TTS_URL = "https://texttospeech.googleapis.com/v1/text:synthesize"

# Chirp 3 HD 既定ボイス（言語ごと）。公式 REST の voice.name。
CHIRP_VOICES = {
    "ja": os.environ.get("TEATENDER_CHIRP_VOICE_JA") or "ja-JP-Chirp3-HD-Aoede",
    "en": os.environ.get("TEATENDER_CHIRP_VOICE_EN") or "en-US-Chirp3-HD-Aoede",
    "ko": os.environ.get("TEATENDER_CHIRP_VOICE_KO") or "ko-KR-Chirp3-HD-Aoede",
}
CHIRP_LANG = {"ja": "ja-JP", "en": "en-US", "ko": "ko-KR"}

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


def chirp_pronounce(text: str, lang: str = "ja") -> str:
    """番組名の読みを安定させる（Chirp 向けエイリアス）。"""
    t = text or ""
    # 英語綴りを日本語読みへ（JA）。他言語は teatender のまま自然に。
    if lang == "ja":
        t = t.replace("teatender", "ティーテンダー")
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
        return r.read(), {k.lower(): v for k, v in r.headers.items()}


def synth(voice, text, *, lang="ja", paid=False):
    """(bytes, content-type)。キャッシュがあればそれを返す。"""
    if voice not in VOICES or voice in ("browser", "aida"):
        raise ValueError("voice が不正です")
    text = clean(text)
    if voice == "chirp3_hd":
        text = chirp_pronounce(text, lang)
    # Chirp / Gemini TTS だけ言語・有料をキャッシュキーに含める（既存 Aivis キャッシュ互換）
    if voice in ("chirp3_hd", "gemini_tts"):
        cache_name = key(text + "|" + lang + ("|p" if paid else "")) + ".wav"
    else:
        cache_name = key(text) + ".wav"
    f = CACHE_DIR / voice / cache_name
    if f.is_file():
        return f.read_bytes(), "audio/wav"
    if voice == "algieba":
        raise VoiceUnavailable("not_cached")
    if voice == "gemini_tts":
        return _synth_gemini_tts(text, f, paid=paid)
    if voice == "chirp3_hd":
        return _synth_chirp(text, f, lang=lang, paid=True)
    v = AIVIS_VOICES[voice]
    with _lock:
        if f.is_file():
            return f.read_bytes(), "audio/wav"
        try:
            raw, _ = _post(f"{AIVIS_URL}/audio_query?speaker={v['speaker']}&text=" + urllib.parse.quote(text))
            q = json.loads(raw)
            q.update(v["params"])
            wav, _ = _post(f"{AIVIS_URL}/synthesis?speaker={v['speaker']}", json.dumps(q).encode("utf-8"), "application/json", 60)
        except (urllib.error.URLError, OSError, ValueError):
            _probe.update(t=time.monotonic(), ok=False)
            raise VoiceUnavailable("engine_down")
        f.parent.mkdir(parents=True, exist_ok=True)
        tmp = f.with_suffix(".tmp")
        tmp.write_bytes(wav)
        tmp.replace(f)
        return wav, "audio/wav"


def _gemini_tts_key(paid: bool) -> str:
    if paid:
        k = os.environ.get(GEMINI_PAID_KEY_ENV, "") or os.environ.get(GEMINI_KEY_ENV, "")
    else:
        k = os.environ.get(GEMINI_KEY_ENV, "")
    return k


def _synth_gemini_tts(text, cache_path: Path, paid=False):
    import usage as usage_mod
    if not gemini_tts_enabled():
        raise VoiceUnavailable("tts_disabled")
    api_key = _gemini_tts_key(paid)
    if not api_key:
        raise VoiceUnavailable("no_key")
    ok, reason = usage_mod.can_use_tts(paid, "gemini_tts", len(text))
    if not ok:
        raise VoiceUnavailable(reason or "daily_cap")
    with _lock:
        if cache_path.is_file():
            return cache_path.read_bytes(), "audio/wav"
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
        except VoiceUnavailable:
            raise
        except urllib.error.HTTPError as e:
            if e.code == 429:
                try:
                    usage_mod.mark_exhausted("gemini_tts")
                except Exception:
                    pass
                raise VoiceUnavailable("rate_limit")
            raise VoiceUnavailable("tts_error")
        except (urllib.error.URLError, OSError, ValueError, KeyError):
            raise VoiceUnavailable("tts_error")
        usage_mod.record_tts(paid, "gemini_tts", len(text))
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = cache_path.with_suffix(".tmp")
        tmp.write_bytes(wav)
        tmp.replace(cache_path)
        return wav, "audio/wav"


def _google_tts_auth_header_and_url():
    """API キーまたはサービスアカウント JSON（簡易：APIキー優先）。"""
    api_key = (os.environ.get(GOOGLE_TTS_KEY_ENV) or "").strip()
    if api_key:
        return {}, CHIRP_TTS_URL + "?key=" + urllib.parse.quote(api_key)
    sa_raw = (os.environ.get(GOOGLE_TTS_SA_ENV) or "").strip()
    if not sa_raw:
        raise VoiceUnavailable("no_key")
    # サービスアカウントは本番では OAuth が必要。ここでは未対応を明示し API キーを推奨。
    # （テストはモック HTTP。実運用は GOOGLE_TTS_API_KEY を推奨）
    raise VoiceUnavailable("sa_not_implemented")


def _synth_chirp(text, cache_path: Path, lang="ja", paid=True):
    import usage as usage_mod
    if not google_tts_key_present():
        raise VoiceUnavailable("no_key")
    ok, reason = usage_mod.can_use_tts(True, "chirp3_hd", len(text))
    if not ok:
        raise VoiceUnavailable(reason or "daily_cap")
    lang = lang if lang in CHIRP_LANG else "ja"
    voice_name = CHIRP_VOICES.get(lang) or CHIRP_VOICES["ja"]
    lang_code = CHIRP_LANG[lang]
    with _lock:
        if cache_path.is_file():
            return cache_path.read_bytes(), "audio/wav"
        headers, url = _google_tts_auth_header_and_url()
        body = {
            "input": {"text": text},
            "voice": {"languageCode": lang_code, "name": voice_name},
            "audioConfig": {"audioEncoding": "LINEAR16", "sampleRateHertz": 24000},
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
                raise VoiceUnavailable("rate_limit")
            raise VoiceUnavailable("tts_error")
        except (urllib.error.URLError, OSError, ValueError, KeyError):
            raise VoiceUnavailable("tts_error")
        usage_mod.record_tts(True, "chirp3_hd", len(text))
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = cache_path.with_suffix(".tmp")
        tmp.write_bytes(wav)
        tmp.replace(cache_path)
        return wav, "audio/wav"


# 固定文での声比較（⚙）。言語ごとに同一テキスト。
VOICE_COMPARE_LINES = {
    "ja": "きょうはティーテンダーの時間です。短い意見を、ひとつ聞かせてください。",
    "en": "This is teatender. Tell me one short thought of yours.",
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
    opts.append({
        "value": "gemini_tts",
        "label": "Gemini TTS" + ("（有効）" if tts_on else "（未設定）"),
        "available": bool(tts_on and (os.environ.get(GEMINI_KEY_ENV) or os.environ.get(GEMINI_PAID_KEY_ENV))),
        "hint": (
            f"モデル {GEMINI_TTS_MODEL} / 声 {GEMINI_TTS_VOICE}。TEATENDER_GEMINI_TTS=1 が必要。"
            if tts_on else "サーバーで TEATENDER_GEMINI_TTS=1 を明示しないと使えません"
        ),
        "paid": False,
        "tier": "both",
        "enabled_by_env": tts_on,
        "key_present": bool(os.environ.get(GEMINI_KEY_ENV) or os.environ.get(GEMINI_PAID_KEY_ENV)),
    })
    opts.append({
        "value": "chirp3_hd",
        "label": "Chirp 3 HD（Google Cloud TTS・有料）",
        "available": chirp_ok,
        "hint": (
            "ja-JP / en-US / ko-KR。GOOGLE_TTS_API_KEY（推奨）またはサービスアカウント。"
            if chirp_ok else "GOOGLE_TTS_API_KEY 未設定・無効"
        ),
        "paid": True,
        "tier": "paid",
        "key_present": chirp_ok,
        "voices": CHIRP_VOICES,
    })
    default = "browser"
    credit = aida_credit or ("音声: AivisSpeech（fumifumi / Lux, ACML 1.0）" if ok else "")
    return {
        "options": opts, "default": default, "aivis": ok, "algieba_clips": n, "aida": aida_ok,
        "gemini_tts": tts_on, "gemini_tts_model": GEMINI_TTS_MODEL, "gemini_tts_voice": GEMINI_TTS_VOICE,
        "chirp3_hd": chirp_ok, "chirp_voices": CHIRP_VOICES,
        "compare_lines": VOICE_COMPARE_LINES,
        "defaults": {"free": "browser", "paid": "chirp3_hd" if chirp_ok else "browser"},
        "credit": credit,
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
