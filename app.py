#!/usr/bin/env python3
"""teatender v1 — ブラウザで動く AI ラジオ（モック既定・標準ライブラリ）。

起動: python3 app.py
 → http://127.0.0.1:8765
"""
import argparse
import json
import mimetypes
import re
import sys
import threading
import uuid
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import radio
from narrator import LocalFileBackend, NarratorSession
from narrator.sfx_catalog import CatalogBackend, CatalogError, SfxCatalog
from narrator.script import load_script
from notion_import import Syncer
from freetalk.harness import Cache
import llm_provider
import topics
import usage
import usage_log
import voice
from freetalk import FreeTalkSession, LANGS, DEFAULT_MAX_CALLS as FT_MAX_CALLS
from freetalk import DEFAULT_TARGET_MIN, TARGET_MIN_CHOICES, normalize_target_min, SPEAKER_LABELS
from freetalk import hum as hum_mod
from freetalk.prompts import TRY_SAMPLE_GUEST
from freetalk.session import LANG_LABELS, STT_LANG
from urllib.parse import parse_qs
from narrator.json_script import APPROVED, list_json_scripts, load_json_script, script_status
import os
from pipeline import LiveLLM, MockLLM, PipelineSession
from speech import BrowserSTTHint, BrowserTTSHint

MAX_SESSIONS = 50
MAX_BODY = 16 * 1024
MAX_FIELD = 200
ROOT = Path(__file__).resolve().parent
SCRIPTS_DIR = ROOT / "scripts"
# Notion 台本DB から書き出した JSON 台本の置き場。既定は同梱の scripts_json/（環境変数 TEATENDER_SCRIPTS_DIR で変更可）
JSON_SCRIPTS_DIR = Path(os.environ.get("TEATENDER_SCRIPTS_DIR") or (ROOT / "scripts_json"))
# 確認用：1 にすると 使用OK 以外の台本も「未承認」と明記して出す（既定は使用OKだけ）
SHOW_UNAPPROVED = os.environ.get("TEATENDER_SHOW_UNAPPROVED") == "1"
# 区切りごとの時間ログ（セッションごとに JSON と CSV）
LOG_DIR = Path(os.environ.get("TEATENDER_LOG_DIR", str(ROOT / "logs" / "sessions")))
LOG_RE = re.compile(r"^/api/sessions/([0-9a-f]{32})/log\.(json|csv)$")
ASSETS_DIR = ROOT / "assets"
STATIC_DIR = ROOT / "static"
# ---- 試す用の切り替え（画面の「設定」から選ぶ。未決定のものは全部ここ） ----
SCENE_PROFILES = ("dandy", "classic", "motif_m1", "motif_m2", "motif_m3")
DEFAULT_SCENE_PROFILE = "dandy"
OPENING_STYLES = ("A", "B", "C")          # A 夜 / B 朝 / C 話から入る
DEFAULT_OPENING_STYLE = "A"
FRAMING_LINE = "基本は私が話します。気が向いたら、いつでも話しかけてください。"
SHOW_NAME = "teatender"
SCENE_PROFILE_LABELS = {
    "dandy": "dandy",
    "classic": "classic",
    "motif_m1": "M1",
    "motif_m2": "M2",
    "motif_m3": "M3",
}
SCENE_PROFILE_HINTS = {
    "dandy": "標準・低い声向け",
    "classic": "従来の選曲",
    "motif_m1": "「ティー・テン・ダー」カズー＋ギター",
    "motif_m2": "「ポ・ポ・ポーン」口笛",
    "motif_m3": "「しみじみ・ひとやすみ」エレピ",
}


def intro_for(style, say_name):
    """オープニングの型と名乗りから、台本の最初の行の前（before）と後（after）に言う決まった一言を返す。台本は変えない。"""
    name = [f"{SHOW_NAME} です。"] if say_name else []
    if style == "B":
        return ["おはようございます。"] + name + ["朝の支度をしながら、気軽に聞いてください。", FRAMING_LINE], []
    if style == "C":
        return [], name + [FRAMING_LINE]
    return ["こんばんは。"] + name + ["夜の時間に、少しだけお付き合いください。", FRAMING_LINE], []


def truthy(v, default=False):
    if v is None:
        return default
    if isinstance(v, bool):
        return v
    return str(v).strip().lower() in ("1", "true", "on", "yes")


ASSET_RE = re.compile(r"^/assets/(sfx|bgm)/([\w.-]+\.wav)$")
STATIC_RE = re.compile(r"^/static/([\w./-]+)$")

# 10分番組のライブ費用の目安（推定）。pipeline 想定で多めの呼び出し。
# 入力〜出力トークンの粗い仮定 × USD単価 × 円換算（150円/USD）。ラベルは必ず「推定」。
USD_JPY = 150
# pipeline 想定の粗いトークン量（履歴肥大・複数ロール）。実際は呼び出し上限とモデルで大きく変わる。
EST_TOK_IN_10MIN = 250_000
EST_TOK_OUT_10MIN = 50_000


def estimate_jpy_per_10min():
    usd = (EST_TOK_IN_10MIN * radio.PRICE_INPUT_PER_M + EST_TOK_OUT_10MIN * radio.PRICE_OUTPUT_PER_M) / 1e6
    return int(round(usd * USD_JPY))


class AppState:
    def __init__(self, live=None, llm=None, gemini_model=None):
        self.live = live
        # 返事を作る AI の既定。mock が既定（xAI は既定にしない）。セッションごとに画面から選べる
        # None → 環境の既定。不正名は常に mock（キー有無で gemini に落ちない）
        if llm is None:
            self.llm = llm_provider.resolve_default_llm()
        elif llm in llm_provider.PROVIDERS:
            self.llm = llm
        else:
            self.llm = "mock"
        self.gemini_model = gemini_model
        self.llm_http = None            # テスト用：Gemini の HTTP を差し替える
        self.harness = Cache()
        self._syncer = None
        try:        # アプリ内で鳴らす音のカタログ（static/sfx/catalog.json）。不正なら音なしで続ける（起動は止めない）
            self.sfx_catalog = SfxCatalog.load()
            self.sfx_error = None
        except (CatalogError, OSError, ValueError) as e:
            self.sfx_catalog, self.sfx_error = None, str(e)[:200]
        self._catalogs = {}
        self.sessions = {}
        self.lock = threading.Lock()
        # Notion 月次シードは初回 usage.snapshot() で best-effort（AppState 起動時は urlopen モックと衝突しうる）

    def catalog_for(self, profile):
        """選曲プロファイルごとのカタログ（起動時に一度読み込んで使い回す）。読めなければ既定のカタログ。"""
        if profile not in SCENE_PROFILES:
            raise ValueError("BGMの選曲プロファイルが不正です")
        if profile not in self._catalogs:
            try:
                self._catalogs[profile] = SfxCatalog.load(scene_profile=profile)
            except (CatalogError, OSError, ValueError):
                self._catalogs[profile] = self.sfx_catalog
        return self._catalogs[profile]

    def status(self):
        lv = self.live
        top = topics.list_topics()
        return {
            "mode": "live" if lv else "mock",
            "play_mode": "freetalk",
            "model": radio.MODEL,
            "live_remaining": lv.remaining if lv else None,
            "live_max_calls": lv.max_calls if lv else None,
            "patterns": list(radio.PATTERNS),
            "autoplay_music": False,
            "cost_estimate_jpy_per_10min": estimate_jpy_per_10min(),
            "cost_estimate_note": "推定。モデル・呼び出し回数・為替で変動します。",
            "speech": {"stt": BrowserSTTHint().to_dict(), "tts": BrowserTTSHint().to_dict()},
            "llm": self.llm_status(),
            "settings": self.settings_info(),
            "voices": voice.status(),
            "langs": [{"value": k, "label": LANG_LABELS[k], "stt": STT_LANG[k]} for k in LANGS],
            "default_lang": "ja",
            "freetalk": {
                "default_target_min": DEFAULT_TARGET_MIN,
                "max_calls_default": FT_MAX_CALLS,
                "speaker_labels": SPEAKER_LABELS,
                "try_sample_guest": TRY_SAMPLE_GUEST,
                "default_llm_free": "gemini",
                "default_llm_paid": "gemini_paid",
                "default_tts_free": "browser",
                "default_tts_paid": "chirp3_hd",
                "default_cost_mode": "auto",
                "cost_modes": [
                    {"value": "free", "label": {"ja": "開発・テスト（無料キー）", "en": "Dev/test (free key)", "ko": "개발·테스트(무료 키)"}},
                    {"value": "auto", "label": {"ja": "両キー併用（手動切替・自動昇格なし）", "en": "Both keys (manual; no auto escalate)", "ko": "양쪽 키(수동·자동 승격 없음)"}},
                    {"value": "gachi", "label": {"ja": "本番ゲスト（有料キー）", "en": "Live guest (paid key)", "ko": "실제 게스트(유료 키)"}},
                ],
                "ai_sfx_modes": [
                    {"value": "off", "label": "オフ"},
                    {"value": "soft", "label": "控えめ"},
                    {"value": "normal", "label": "普通"},
                ],
                "default_ai_sfx_mode": "soft",
                "hum": {
                    "default_on": True,
                    "default_pick": "random",
                    "clips": hum_mod.list_clips(),
                    "max_per_show": hum_mod.MAX_PER_SHOW,
                    "cooldown_sec": hum_mod.COOLDOWN_SEC,
                    "first_sec": hum_mod.FIRST_SEC,
                },
                "lottery": {
                    "default_on": True,
                    "chat_options": [
                        {"value": 30, "label": "30秒"},
                        {"value": 60, "label": "1分"},
                        {"value": 120, "label": "2分"},
                    ],
                    "default_chat_sec": 60,
                    "sources": [
                        {"value": "builtin", "label": "内蔵（話したいことボックス）", "available": True},
                        {"value": "notion", "label": "Notion話題DB（後日）", "available": False},
                    ],
                },
                "target_options": [
                    {"value": 0, "label": {"ja": "なし", "en": "Off", "ko": "없음"}},
                    {"value": 5, "label": {"ja": "5分", "en": "5 min", "ko": "5분"}},
                    {"value": 10, "label": {"ja": "10分", "en": "10 min", "ko": "10분"}},
                    {"value": 15, "label": {"ja": "15分", "en": "15 min", "ko": "15분"}},
                    {"value": 20, "label": {"ja": "20分", "en": "20 min", "ko": "20분"}},
                ],
            },
            "usage": usage.snapshot(),
            "topics": {
                "source": top.get("source"),
                "error": top.get("error"),
                "count": len(top.get("topics") or []),
                "items": [{"id": t["id"], "title": t["title"], "summary": (t.get("summary") or "")[:160]}
                          for t in (top.get("topics") or [])],
            },
            "sfx": {"enabled": self.sfx_catalog is not None, "count": len(self.sfx_catalog.entries) if self.sfx_catalog else 0,
                    "error": self.sfx_error, "scene_profile": (self.sfx_catalog.scene_profile if self.sfx_catalog and self.sfx_catalog.scene_mode else None), "music_mode": ("scenes" if self.sfx_catalog and self.sfx_catalog.scene_mode else f"theme:{self.sfx_catalog.active_theme}" if self.sfx_catalog else None), "catalog_url": "/static/sfx/catalog.json", "viewer_url": "/static/sfx/catalog.html"},
        }

    def topics_list(self, body=None):
        force = truthy((body or {}).get("refresh"))
        top = topics.list_topics(force_refresh=force)
        return {
            "source": top.get("source"), "error": top.get("error"),
            "items": [{"id": t["id"], "title": t["title"], "summary": (t.get("summary") or "")[:240],
                       "tags": t.get("tags") or []} for t in (top.get("topics") or [])],
        }

    def _start_freetalk(self, body):
        lang = str(body.get("lang") or "ja")
        if lang not in LANGS:
            raise ValueError("言語が不正です")
        topic_id = body.get("topic_id") or body.get("topic") or "random"
        topic, src = topics.get_topic(str(topic_id), randomize=(str(topic_id) in ("random", "おまかせ", "")))
        choice = str(body.get("llm") or body.get("llm_free") or self.llm)
        if choice not in llm_provider.PROVIDERS:
            choice = "mock"
        # xAI はフリートークの既定経路にしない（有料）
        if choice == "xai" and not self.live:
            choice = "mock"
        from freetalk.session import normalize_cost_mode, DEFAULT_COST_MODE
        cost_mode = body.get("cost_mode") or body.get("mode_cost")
        if cost_mode is None and truthy(body.get("paid") or body.get("gachi")):
            cost_mode = "gachi"
        cost_mode = normalize_cost_mode(cost_mode or DEFAULT_COST_MODE)
        from freetalk.session import live_mode_key_gate
        ok_lane, lane_err = live_mode_key_gate(cost_mode)
        if not ok_lane:
            raise ValueError(lane_err)
        # 有料レーンは Notion 月次 hydrate 成功まで fail-closed
        if cost_mode != "free":
            usage.ensure_hydrated_for_paid()
            if not usage.paid_budget_ready():
                raise ValueError(
                    "利用ログ（Notion）から今月の使用量を読めないため、有料モードを開始できません。"
                    "TEATENDER_USAGE_DB_ID と NOTION_TEATENDER_TOKEN を確認するか、開発・テストモードを選んでください。"
                )
        llm_free = str(body.get("llm_free") or choice or "gemini")
        llm_paid = str(body.get("llm_paid") or "gemini_paid")
        tts_free = str(body.get("tts_free") or body.get("voice") or "browser")
        tts_paid = str(body.get("tts_paid") or "chirp3_hd")
        target_min = normalize_target_min(body.get("target_min", body.get("duration_min", DEFAULT_TARGET_MIN)))
        lottery_raw = body.get("lottery")
        if lottery_raw is None:
            lottery_on = True
        else:
            lottery_on = truthy(lottery_raw)
        lottery_chat = body.get("lottery_chat_sec", body.get("lottery_chat"))
        ai_sfx_mode = str(body.get("ai_sfx_mode") or body.get("ai_sfx") or "soft")
        hum_raw = body.get("hum")
        if hum_raw is None:
            hum_raw = body.get("hum_enabled")
        if hum_raw is None:
            hum_on = True
        else:
            hum_on = truthy(hum_raw)
        hum_pick = str(body.get("hum_pick") or body.get("hum_clip") or "random")
        # おみくじONのときは開始時の話題選択は使わず、抽選まで雑談
        if lottery_on:
            topic = {
                "id": "warmup", "title": {"ja": "雑談", "en": "Small talk", "ko": "잡담"}.get(lang, "雑談"),
                "summary": "", "viewpoints": [], "questions": [], "tags": ["warmup"], "neta": [],
                "source": "warmup",
            }
            src = "warmup"
        sess = FreeTalkSession(
            topic, lang=lang, llm=choice, http=self.llm_http, model=self.gemini_model,
            target_min=target_min, cost_mode=cost_mode, llm_free=llm_free, llm_paid=llm_paid,
            tts_free=tts_free, tts_paid=tts_paid,
            lottery=lottery_on, lottery_chat_sec=lottery_chat, ai_sfx_mode=ai_sfx_mode,
            hum=hum_on, hum_pick=hum_pick,
        )
        if body.get("use_harness", True) is not False:
            sess.rules, sess.rule_status = self.harness.snapshot()
            sess.allowed_providers = self.harness.providers
        sid = uuid.uuid4().hex
        sess.session_id = sid
        scene_preset = str(body.get("scene_preset") or body.get("scene") or "daily")
        stt_engine = str(body.get("stt_engine") or "device")
        try:
            usage_log.bind_session(
                sid,
                scene=scene_preset,
                lang=lang,
                llm=sess._llm_name,
                tts=sess.tts_free if not sess.paid else sess.tts_paid,
                stt=stt_engine,
            )
        except Exception:
            pass
        with self.lock:
            if len(self.sessions) >= MAX_SESSIONS:
                self.sessions.pop(next(iter(self.sessions)))
            self.sessions[sid] = sess
            res = sess.start()
        res.update(session_id=sid, mode="freetalk", engine="freetalk", topic_source=src,
                   settings={"lang": lang, "llm": sess._llm_name, "topic_id": topic.get("id"),
                             "topic_title": topic.get("title"), "target_min": target_min,
                             "paid": sess.paid, "cost_mode": sess.cost_mode,
                             "scene_preset": scene_preset},
                   autoplay_music=False, usage=usage.snapshot())
        return res

    def freetalk_chunk(self, body):
        sess = self._get(body)
        if not isinstance(sess, FreeTalkSession):
            raise ValueError("フリートークのセッションではありません")
        listener = str(body.get("text") or body.get("listener") or "")[:MAX_FIELD]
        silence = truthy(body.get("silence"))
        lang = body.get("lang")
        utterance_id = str(
            body.get("utterance_id") or body.get("client_utterance_id") or ""
        ).strip() or None
        supersedes = str(
            body.get("supersedes") or body.get("cancel_utterance_id") or ""
        ).strip() or None
        if truthy(body.get("wrap_up") or body.get("wrap")):
            sess.request_wrap()
        with self.lock:
            # C2: 同期プリフェッチ廃止 — ゲストターンで LLM は最大1回
            res = sess.next_chunk(
                listener or None,
                silence=silence,
                lang=lang,
                utterance_id=utterance_id,
                supersedes=supersedes,
            )
        if utterance_id:
            res["utterance_id"] = utterance_id
        res.update(mode="freetalk", autoplay_music=False, prefetch_ready=False)
        try:
            sid = getattr(sess, "session_id", None) or body.get("session_id")
            if sid:
                usage_log.bind_session(
                    sid,
                    lang=getattr(sess, "lang", None),
                    llm=getattr(sess, "_llm_name", None),
                    tts=getattr(sess, "tts_paid", None) if getattr(sess, "paid", False) else getattr(sess, "tts_free", None),
                )
                if res.get("done") or res.get("phase") == "closing":
                    usage_log.flush_end(sid, memo="closing")
                else:
                    usage_log.maybe_mid_flush(sid)
        except Exception:
            pass
        return res

    def freetalk_wrap(self, body):
        sess = self._get(body)
        if not isinstance(sess, FreeTalkSession):
            raise ValueError("フリートークのセッションではありません")
        with self.lock:
            return sess.request_wrap()

    def freetalk_paid(self, body):
        """コストモード切替／手動ガチ（会話維持）。"""
        from freetalk.session import normalize_cost_mode
        sess = self._get(body)
        if not isinstance(sess, FreeTalkSession):
            raise ValueError("フリートークのセッションではありません")
        if "llm_free" in body:
            sess.llm_free = sess._norm_llm(str(body.get("llm_free")), free=True)
        if "llm_paid" in body:
            sess.llm_paid = sess._norm_llm(str(body.get("llm_paid")), free=False)
        if "tts_free" in body:
            sess.tts_free = str(body.get("tts_free") or "browser")
        if "tts_paid" in body:
            sess.tts_paid = str(body.get("tts_paid") or "chirp3_hd")
        if "cost_mode" in body or "mode_cost" in body:
            mode = normalize_cost_mode(body.get("cost_mode") or body.get("mode_cost"))
        elif "paid" in body or "gachi" in body:
            mode = "gachi" if truthy(body.get("paid") or body.get("gachi")) else "free"
        else:
            mode = sess.cost_mode
        # 部品ごとの明示昇格（自動モード用）
        if truthy(body.get("escalate_llm")):
            with self.lock:
                sess.escalate_llm(str(body.get("escalate_reason") or "llm_quota"))
                info = sess.mode_fields()
            try:
                usage_log.flush_cap(sess.session_id or "", memo=str(body.get("escalate_reason") or "llm_quota"))
            except Exception:
                pass
            info.update(ok=True, usage=usage.snapshot())
            return info
        if truthy(body.get("escalate_tts")):
            with self.lock:
                sess.escalate_tts(str(body.get("escalate_reason") or "tts_quota"))
                info = sess.mode_fields()
            try:
                usage_log.flush_cap(sess.session_id or "", memo=str(body.get("escalate_reason") or "tts_quota"))
            except Exception:
                pass
            info.update(ok=True, usage=usage.snapshot())
            return info
        if truthy(body.get("tts_fail")):
            with self.lock:
                sess.note_tts_failure(str(body.get("reason") or "tts_error"))
                info = sess.mode_fields()
            info.update(ok=True, usage=usage.snapshot())
            return info
        from freetalk.session import live_mode_key_gate
        ok_lane, lane_err = live_mode_key_gate(mode)
        if not ok_lane:
            raise ValueError(lane_err)
        if mode != "free":
            usage.ensure_hydrated_for_paid()
            if not usage.paid_budget_ready():
                raise ValueError(
                    "利用ログ（Notion）から今月の使用量を読めないため、有料モードに切り替えできません。"
                )
        with self.lock:
            # live→dev 拒否は set_cost_mode が ValueError（→ HTTP 400）
            info = sess.set_cost_mode(mode)
        info.update(ok=True, usage=usage.snapshot())
        return info

    def freetalk_prefetch(self, body):
        """C2: 互換のため残すが常に no-op。"""
        sess = self._get(body)
        if not isinstance(sess, FreeTalkSession):
            raise ValueError("フリートークのセッションではありません")
        return {"ok": False, "disabled": True}

    def freetalk_lottery_redraw(self, body):
        """もう一回引く（おみくじ）。発話中でないことはクライアント側で保証。"""
        sess = self._get(body)
        if not isinstance(sess, FreeTalkSession):
            raise ValueError("フリートークのセッションではありません")
        with self.lock:
            res = sess.redraw_lottery()
        res.update(mode="freetalk", autoplay_music=False)
        return res

    def _llm_try_once(self, want: str, lang: str, guest: str):
        """設定の試す用：1ゲスト発話→ホスト1チャンク（セッションに入れない）。"""
        from freetalk.prompts import SYSTEM_PROMPT, FIXED_OPENING_HINT
        topic, _src = topics.get_topic("random", randomize=True)
        client = llm_provider.make_llm_client(want, http=self.llm_http, model=self.gemini_model, live=self.live)
        entry = {
            "llm": want, "guest": guest, "text": "", "ok": False, "error": "",
            "latency_ms": None, "model": None,
            "paid": want in llm_provider.PAID_LLM_PROVIDERS,
            "try_cost_note": "未確認",
        }
        if want == "openai":
            entry["try_cost_note"] = "公式 $0.10/$0.50 per 1M tokens（入力/出力）・円換算は未確認"
        elif want == "mock" or want == "gemini":
            entry["try_cost_note"] = "0円"
        elif want not in llm_provider.PAID_LLM_PROVIDERS:
            entry["try_cost_note"] = "0円（目安）"
        user = json.dumps({
            "lang": lang,
            "phase_hint": "react",
            "wrap_hint": "none",
            "opening_hint": FIXED_OPENING_HINT[lang],
            "reply_pattern": "receive one guest word -> one concrete point -> one question",
            "host_questions_asked": [],
            "host_questions_rule": "Do not repeat prior questions.",
            "topic": topics.llm_reference(topic),
            "summary": "try card",
            "recent_turns": [{"role": "listener", "text": guest}],
            "last_listener": guest,
            "short_reply": len(guest) <= 6,
            "calls_used": 0,
            "calls_max": 3,
        }, ensure_ascii=False)
        if want == "mock" or client is None or not getattr(client, "key_present", False):
            crumb = guest[:12]
            mocks = {
                "ja": "%s、ですか。あなたにとっては、何が一番ちがいですか？" % crumb,
                "en": "%s. What feels most different for you?" % crumb,
                "ko": "%s요. 당신에게는 뭐가 제일 다른가요?" % crumb,
            }
            entry["text"] = mocks.get(lang, guest)
            entry["ok"] = True
            entry["model"] = "mock"
            entry["latency_ms"] = 0
            entry["llm"] = "mock" if want != "mock" else want
            if want != "mock" and (client is None or not getattr(client, "key_present", False)):
                entry["error"] = "no_key"
            return entry
        try:
            res = client.generate(SYSTEM_PROMPT, user, max_tokens=280, json_mode=True)
            raw = res.get("text") or ""
            try:
                j = json.loads(raw.strip())
                text = str(j.get("text") or raw)
            except ValueError:
                text = raw
            entry["text"] = text[:500]
            entry["ok"] = True
            entry["latency_ms"] = res.get("latency_ms")
            entry["model"] = res.get("model")
            tokens = int(res.get("tin") or 0) + int(res.get("tout") or 0)
            try:
                usage.record_llm(want in llm_provider.PAID_LLM_PROVIDERS, want, tokens)
            except Exception:
                pass
        except llm_provider.LLMUnavailable as e:
            entry["error"] = e.reason
            entry["text"] = ""
        return entry

    def freetalk_llm_try(self, body):
        """設定カード用：固定ゲスト1本を指定 LLM で試す（会話に入らない）。"""
        from freetalk.prompts import TRY_SAMPLE_GUEST
        lang = str(body.get("lang") or "ja")
        if lang not in LANGS:
            lang = "ja"
        want = str(body.get("llm") or body.get("provider") or "mock")
        if want not in llm_provider.PROVIDERS:
            want = "mock"
        if want == "xai" and not self.live:
            raise ValueError("xAI はこの環境では使えません")
        if want != "mock" and not llm_provider.llm_key_present(want):
            raise ValueError("キーが未設定です（%s）" % llm_provider.PROVIDER_LABELS.get(want, want))
        guest = str(body.get("guest") or TRY_SAMPLE_GUEST.get(lang) or TRY_SAMPLE_GUEST["ja"])[:240]
        entry = self._llm_try_once(want, lang, guest)
        return {
            "ok": bool(entry.get("ok")),
            "lang": lang,
            "guest": guest,
            "note": "試す用。実セッションの会話には入りません。",
            "result": entry,
            "usage": usage.snapshot(),
        }

    def freetalk_llm_scenarios(self, body):
        """LLM 比較用：固定ゲスト発話3本を選択 LLM でテキスト生成（TTS なし・課金計測は usage に載る）。"""
        from freetalk.prompts import LLM_COMPARE_SCENARIOS, TRY_SAMPLE_GUEST
        lang = str(body.get("lang") or "ja")
        if lang not in LANGS:
            lang = "ja"
        want = str(body.get("llm") or body.get("provider") or "mock")
        if want not in llm_provider.PROVIDERS:
            want = "mock"
        if want == "xai" and not self.live:
            want = "mock"
        if want != "mock" and not llm_provider.llm_key_present(want):
            want = "gemini" if llm_provider.llm_key_present("gemini") else "mock"
        scenarios = LLM_COMPARE_SCENARIOS.get(lang) or LLM_COMPARE_SCENARIOS["ja"]
        results = []
        for sc in scenarios:
            guest = sc.get("guest") or TRY_SAMPLE_GUEST.get(lang) or ""
            entry = self._llm_try_once(want, lang, guest)
            entry.update({
                "id": sc.get("id"), "label": sc.get("label"), "guest": guest, "llm": want,
            })
            results.append(entry)
        return {
            "ok": True, "lang": lang, "llm": want,
            "note": "計測・比較用（TTSなし）。実セッションの会話には入りません。",
            "scenarios": results,
            "sample_guest": TRY_SAMPLE_GUEST,
            "usage": usage.snapshot(),
        }

    def usage_status(self, body=None):
        return usage.snapshot()

    def usage_month(self, body=None):
        """Notion 記録からの今月推定合計（セッション最新行のみ合算）。"""
        return usage_log.month_total()

    def usage_analysis(self, body=None):
        """個人用の利用分析（AI別実測・予測・相関）。ゲスト本文なし。"""
        return usage_log.analysis_report()

    def usage_log_flush(self, body=None):
        """番組終了／途中経過／上限到達／beacon 用のフラッシュ。"""
        body = body or {}
        sid = str(body.get("session_id") or "").strip()
        if not sid:
            raise ValueError("session_id が必要です")
        kind = str(body.get("kind") or usage_log.KIND_END).strip()
        if kind not in usage_log.KINDS:
            kind = usage_log.KIND_END
        memo = str(body.get("memo") or "")[:200]
        # クライアントからメタを補完（beacon 時）
        try:
            usage_log.bind_session(
                sid,
                scene=body.get("scene_preset") or body.get("scene"),
                lang=body.get("lang"),
                llm=body.get("llm"),
                tts=body.get("tts"),
                stt=body.get("stt_engine") or body.get("stt"),
            )
        except Exception:
            pass
        quality = body.get("quality") if isinstance(body.get("quality"), dict) else None
        # フラットな品質キーも受け付ける（beacon 簡略化）
        if quality is None and any(k in body for k in ("turns", "guest_chars", "ai_chars", "show_min", "barge_ins", "redos", "stt_sec")):
            quality = body
        ok = usage_log.flush_async(sid, kind, memo=memo, force=True, quality=quality)
        return {"ok": bool(ok), "kind": kind, "session_id": sid}

    def stt_token(self, body=None):
        """Gemini Transcribe Live 用の単回一時トークン（無料 GEMINI_API_KEY のみ）。"""
        from speech.stt_live import SttTokenError, free_gemini_key, mint_ephemeral_token

        body = body or {}
        lang = str(body.get("lang") or "ja").strip().lower()
        if lang not in ("ja", "en", "ko"):
            lang = "ja"
        vocab = body.get("vocabulary") or body.get("vocab") or []
        if not isinstance(vocab, list):
            vocab = []
        vocab = [str(w)[:64] for w in vocab if str(w or "").strip()][:64]
        sid = str(body.get("session_id") or "").strip()
        if not free_gemini_key():
            raise RuntimeError("no_key")
        ok, reason = usage.can_use_stt_session("gemini_live")
        if not ok:
            if sid:
                try:
                    usage_log.flush_cap(sid, memo=f"stt_{reason}")
                except Exception:
                    pass
            raise RuntimeError(reason)
        try:
            token = mint_ephemeral_token(lang=lang, vocabulary=vocab)
        except SttTokenError as e:
            if e.reason == "rate_limit":
                usage.mark_exhausted("gemini_live")
                if sid:
                    try:
                        usage_log.flush_cap(sid, memo="stt_rate_limit")
                    except Exception:
                        pass
            raise RuntimeError(e.reason) from e
        usage.record_stt_session("gemini_live")
        if sid:
            try:
                usage_log.note_stt(sid, engine="gemini_live", sessions=1)
                usage_log.bind_session(sid, stt="gemini_live", lang=lang)
            except Exception:
                pass
        # キーは絶対に含めない
        return {
            "ok": True,
            "engine": "gemini_live",
            "model": token["model"],
            "token": token["token"],
            "ws_url": token["ws_url"],
            "lang": token["lang"],
            "expire_time": token["expire_time"],
            "uses": token["uses"],
            "note": token.get("note") or "",
            "usage": usage.snapshot(),
        }

    def llm_status(self):
        gm = llm_provider.GeminiClient(model=self.gemini_model)
        opts = llm_provider.llm_options_for_status(live_ok=self.live is not None)
        return {
            "default": self.llm if self.llm in ("mock", "gemini") else "gemini",
            "default_free": "gemini" if gm.key_present else "mock",
            "default_paid": "gemini_paid",
            "options": opts,
            "max_calls": llm_provider.Reactor("mock").max_calls,
            "timeout_sec": gm.timeout,
        }

    def _start_narrator(self, body):
        name = Path(str(body.get("script") or "sample_narrator.md")).name
        show_unapproved = truthy(body.get("show_unapproved"), SHOW_UNAPPROVED)
        profile = str(body.get("scene_profile") or DEFAULT_SCENE_PROFILE)
        style = str(body.get("opening_style") or DEFAULT_OPENING_STYLE).upper()
        if style not in OPENING_STYLES:
            raise ValueError("オープニングの型が不正です")
        say_name = truthy(body.get("say_name"), True)
        reply_style = str(body.get("reply_style") or "conversation")
        if reply_style not in llm_provider.REPLY_STYLES:
            raise ValueError("返事の型が不正です")
        reply_mode = str(body.get("reply_mode") or "prepared")
        if reply_mode not in ("prepared", "llm"):
            raise ValueError("返事の方式が不正です")
        if re.fullmatch(r"[\w.-]+\.json", name) and (JSON_SCRIPTS_DIR / name).is_file():
            if not show_unapproved and script_status(JSON_SCRIPTS_DIR, name) != APPROVED:
                raise ValueError("この台本はまだ「使用OK」になっていません")
            script = load_json_script(JSON_SCRIPTS_DIR / name)
        else:
            path = SCRIPTS_DIR / name
            if not re.fullmatch(r"[\w.-]+\.md", name) or not path.is_file():
                raise ValueError("台本が見つかりません")
            script = load_script(path)
        cat = self.catalog_for(profile) if self.sfx_catalog else None
        before, after = intro_for(style, say_name)
        sess = NarratorSession(script, backend=CatalogBackend(cat) if cat else LocalFileBackend(), sfx_catalog=cat,
                               theme_jingle=bool(cat and cat.theme_jingle), intro_lines=before, intro_after_first=after,
                               reply_mode=reply_mode)
        choice = str(body.get("llm") or self.llm)
        if choice not in llm_provider.PROVIDERS:
            raise ValueError("llm が不正です")
        # 用意した返事モードでは LLM を使わない（モック reactor で十分）
        react_provider = "mock" if reply_mode == "prepared" else choice
        sess.reactor = llm_provider.make_reactor(react_provider, live=self.live, http=self.llm_http, model=self.gemini_model, style=reply_style)
        sess.settings = {"scene_profile": profile if cat is None or cat.scene_profile == profile else cat.scene_profile,
                         "opening_style": style, "say_name": say_name, "reply_style": reply_style,
                         "reply_mode": reply_mode, "show_unapproved": show_unapproved, "llm": choice}
        sid = uuid.uuid4().hex
        sess.session_id = sid
        with self.lock:
            if len(self.sessions) >= MAX_SESSIONS:
                self.sessions.pop(next(iter(self.sessions)))
            self.sessions[sid] = sess
            res = sess.opening()
        self.write_log(sess)
        res.update(session_id=sid, mode="mock", topic=sess.script.title, pattern="narrator", engine="narrator",
                   log_urls=self.log_urls(sid), ai=sess.reactor.status("idle" if choice == "mock" else "ok"),
                   llm=choice, settings=sess.settings,
                   inputs={"weather": None, "news": None, "film": None}, autoplay_music=False)
        return res

    # ---- Notion 台本DB から「使用OK」を取り込む（読み取り専用。トークンは環境変数だけ） ----
    @property
    def syncer(self):
        if self._syncer is None or str(self._syncer.directory) != str(JSON_SCRIPTS_DIR):
            self._syncer = Syncer(JSON_SCRIPTS_DIR)
        return self._syncer

    def notion_sync(self, body):
        res = self.syncer.run()
        return {"notion": res}

    def notion_status(self):
        return {"notion": self.syncer.status()}

    @staticmethod
    def log_urls(sid):
        return {"json": f"/api/sessions/{sid}/log.json", "csv": f"/api/sessions/{sid}/log.csv"}

    def write_log(self, sess):
        """区切りごとの時間ログを logs/sessions/<id>.json と .csv に書く（毎回上書き）。"""
        if not sess.session_id:
            return
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        (LOG_DIR / f"{sess.session_id}.json").write_text(
            json.dumps(sess.timing_log(), ensure_ascii=False, indent=2), encoding="utf-8")
        (LOG_DIR / f"{sess.session_id}.csv").write_text(sess.timing_csv(), encoding="utf-8")

    def session_log(self, sid, fmt):
        sess = self.sessions.get(sid)
        if isinstance(sess, NarratorSession):
            return sess.timing_log() if fmt == "json" else sess.timing_csv()
        p = LOG_DIR / f"{sid}.{fmt}"
        if p.is_file():
            txt = p.read_text(encoding="utf-8")
            return json.loads(txt) if fmt == "json" else txt
        raise LookupError("ログが見つかりません")

    def next(self, body):
        sess = self._get(body)
        if not isinstance(sess, NarratorSession):
            raise ValueError("語りモードのセッションではありません")
        with self.lock:
            res = sess.step()
            self.write_log(sess)
            res["prefetch"] = sess.next_speech_prefetch()
        res.update(mode="mock", autoplay_music=False, reply_mode=sess.reply_mode)
        return res

    def silence(self, body):
        """問いかけ待ちで沈黙したとき（用意した返事モードなら silence_pool の一文）。"""
        sess = self._get(body)
        if not isinstance(sess, NarratorSession):
            raise ValueError("語りモードのセッションではありません")
        with self.lock:
            res = sess.silence_line()
            self.write_log(sess)
        res.update(mode="mock", autoplay_music=False, reply_mode=sess.reply_mode)
        return res

    def interrupt(self, body):
        sess = self._get(body)
        if not isinstance(sess, NarratorSession):
            raise ValueError("語りモードのセッションではありません")
        text = str(body.get("text") or "")[:MAX_FIELD]
        cut = body.get("cut_line")
        cut = cut if isinstance(cut, int) and not isinstance(cut, bool) else None
        with self.lock:
            res = sess.interrupt(text, hold=truthy(body.get("hold")), cut_line=cut)
            if hasattr(sess, "next_speech_prefetch"):
                res["prefetch"] = sess.next_speech_prefetch()
            self.write_log(sess)
        res.update(mode="mock", sent=text, autoplay_music=False, reply_mode=sess.reply_mode)
        return res

    def resume(self, body):
        """会話（hold）を終えて台本へ戻る：戻りの一言（mid_return_line / return_line）だけを返す。"""
        sess = self._get(body)
        if not isinstance(sess, NarratorSession):
            raise ValueError("語りモードのセッションではありません")
        with self.lock:
            res = sess.resume()
            if hasattr(sess, "next_speech_prefetch"):
                res["prefetch"] = sess.next_speech_prefetch()
            self.write_log(sess)
        res.update(mode="mock", autoplay_music=False, reply_mode=sess.reply_mode)
        return res

    def settings_info(self):
        return {
            "play_mode": "freetalk",
            "play_mode_label": "フリートーク",
            "langs": [{"value": k, "label": LANG_LABELS[k]} for k in LANGS],
            "default_lang": "ja",
            "scene_profiles": [
                {"value": p, "label": SCENE_PROFILE_LABELS.get(p, p), "hint": SCENE_PROFILE_HINTS.get(p, "")}
                for p in SCENE_PROFILES
            ],
            "default_scene_profile": DEFAULT_SCENE_PROFILE,
            # 旧台本モード用（API互換のため残す。/play UI では出さない）
            "opening_styles": [
                {"value": "A", "label": "A 夜", "hint": "「こんばんは」であいさつ"},
                {"value": "B", "label": "B 朝", "hint": "「おはようございます」であいさつ"},
                {"value": "C", "label": "C 話から", "hint": "あいさつなしで台本に入る"},
            ],
            "default_opening_style": DEFAULT_OPENING_STYLE, "default_say_name": True,
            "reply_styles": [
                {"value": "conversation", "label": "会話", "hint": "短い質問も可。台本の内容で答える"},
                {"value": "strict", "label": "厳しめ", "hint": "言い換えだけ・質問なし"},
            ],
            "default_reply_style": "conversation", "default_show_unapproved": True,
            "reply_modes": [
                {"value": "prepared", "label": "用意した返事", "hint": "定型のあいづち（事前音声）。AIは呼ばない・課金なし"},
                {"value": "llm", "label": "AIが考える", "hint": "Gemini 無料枠などで返事を生成（端末の声）"},
            ],
            "default_reply_mode": "prepared",
        }

    def sound_ack(self, body):
        """ブラウザが、音を実際に鳴らしたか（ミュート・オフなら False）を知らせる。区切りログの played に反映する。"""
        sess = self._get(body)
        if not isinstance(sess, NarratorSession):
            raise ValueError("語りモードのセッションではありません")
        try:
            n = int(body.get("n"))
        except (TypeError, ValueError):
            raise ValueError("n が不正です")
        with self.lock:
            ok = sess.ack_sound(n, bool(body.get("played")))
            if ok:
                self.write_log(sess)
        return {"ok": ok}

    def start(self, body):
        engine = body.get("engine")
        if engine in ("freetalk", "free", "talk"):
            return self._start_freetalk(body)
        if engine == "narrator":
            return self._start_narrator(body)

        def field(k):
            v = (body.get(k) or "").strip()
            return v[:MAX_FIELD] or None
        topic, film = field("topic"), field("film")
        # 旧 / 画面・API（topic/film）はラジオエンジン。engine 省略の /play はフリートーク。
        if engine not in ("pipeline", "single", "radio") and not topic and not film:
            return self._start_freetalk(body)
        topic = topic or film
        if not topic:
            raise ValueError("トピックか作品名を入力してください")
        pattern = body.get("pattern") or "share"
        if pattern not in radio.PATTERNS:
            raise ValueError("pattern が不正です")
        try:
            chars = int(body.get("opening_chars") or 900)
        except (TypeError, ValueError):
            chars = 900
        chars = max(200, min(chars, radio.TARGET_OPENING_CHARS))
        live = self.live if (self.live and self.live.remaining > 0) else None
        if engine == "pipeline":
            llm = LiveLLM(live, enabled=True) if live else MockLLM()
            sess = PipelineSession(topic, film, field("weather"), field("news"), pattern, llm,
                                   use_memory=bool(body.get("use_memory", True)), opening_chars=min(chars, 1200))
        else:
            sess = radio.Session(topic, film, field("weather"), field("news"), pattern, live, chars)
        sid = uuid.uuid4().hex
        with self.lock:
            if len(self.sessions) >= MAX_SESSIONS:
                self.sessions.pop(next(iter(self.sessions)))
            self.sessions[sid] = sess
            res = sess.opening()
        res.update(session_id=sid, mode=sess.mode, topic=topic, pattern=pattern,
                   engine="pipeline" if isinstance(sess, PipelineSession) else "single",
                   inputs={"weather": sess.weather, "news": sess.news, "film": sess.film},
                   autoplay_music=False)
        return res

    def _get(self, body):
        sess = self.sessions.get(body.get("session_id") or "")
        if not sess:
            raise LookupError("セッションが見つかりません。新しいセッションを始めてください")
        return sess

    def reply(self, body):
        sess = self._get(body)
        text = str(body.get("text") or "")[:MAX_FIELD]
        speaker = str(body.get("speaker") or "").strip()[:20]
        raw = f"{speaker}: {text}" if speaker and text.strip() else text
        with self.lock:
            res = sess.reply(raw)
        res.update(mode=sess.mode, sent=raw, autoplay_music=False)
        return res

    def end(self, body):
        sess = self._get(body)
        with self.lock:
            res = sess.end()
            if isinstance(sess, NarratorSession):
                self.write_log(sess)
        res.update(mode=sess.mode, autoplay_music=False)
        return res


PASS_PAGE = """<!doctype html><html lang="ja"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>teatender</title><body style="font-family:sans-serif;max-width:420px;margin:15vh auto;padding:0 16px">
<h2>teatender（テスト用）</h2><p>合言葉を入れてください。</p>
<form method="post" action="/login"><input type="password" name="pass" autofocus style="font-size:18px;padding:6px;width:70%%"> <button style="font-size:18px">入る</button></form>
<p style="color:#a33">%s</p></body></html>"""

LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


def resolve_bind_host(environ=None):
    """待ち受けホスト。環境変数 HOST（未設定時は 127.0.0.1）。"""
    env = os.environ if environ is None else environ
    return (env.get("HOST") or "127.0.0.1").strip() or "127.0.0.1"


def resolve_port(environ=None, default=8765):
    """待ち受けポート。環境変数 PORT（未設定時は default）。"""
    env = os.environ if environ is None else environ
    return int(env.get("PORT", default))


def is_loopback_host(host):
    return (host or "").strip().lower() in LOOPBACK_HOSTS


def ensure_passcode_for_bind(host, passcode=None):
    """ループバック以外で待ち受けるときは TEATENDER_PASSCODE 必須。"""
    code = passcode if passcode is not None else (os.environ.get("TEATENDER_PASSCODE") or "")
    if not is_loopback_host(host) and not str(code).strip():
        raise SystemExit(
            "エラー: HOST=%s で待ち受けるには TEATENDER_PASSCODE（合言葉）が必要です。"
            "ローカル（127.0.0.1）では合言葉なしで起動できます。" % (host,)
        )


def passcode_token(code):
    import hashlib
    return hashlib.sha256(("teatender|" + code).encode("utf-8")).hexdigest()[:32]


def make_handler(state, passcode=None):
    passcode = passcode if passcode is not None else (os.environ.get("TEATENDER_PASSCODE") or "")
    token = passcode_token(passcode) if passcode else ""

    state.harness.configure(bool(passcode.strip()))
    private = bool(state.harness.providers)

    class Handler(BaseHTTPRequestHandler):
        server_version = "teatender/1.0"

        def _authed(self):
            """合言葉（TEATENDER_PASSCODE）が設定されているときだけ確認する。公開URL（トンネル）で使う。"""
            if not passcode:
                return True
            for part in (self.headers.get("Cookie") or "").split(";"):
                k, _, v = part.strip().partition("=")
                if k == "tt_pass" and v == token:
                    return True
            q = parse_qs(self.path.split("?", 1)[1]) if "?" in self.path else {}
            if self.command == "POST" and self.path == "/login":
                try:
                    size = int(self.headers.get("Content-Length", "0"))
                except ValueError:
                    size = 0
                q = parse_qs(self.rfile.read(size).decode("utf-8", "replace")) if 0 < size <= 2048 else {}
            elif private:
                q = {}
            if (q.get("pass") or [""])[0].strip() == passcode:
                self.send_response(302)
                self.send_header("Set-Cookie", f"tt_pass={token}; Path=/; Max-Age=1209600; HttpOnly; SameSite=Lax" + ("; Secure" if os.getenv("RENDER") else ""))
                self.send_header("Location", "/play" if self.path == "/login" else self.path.split("?", 1)[0] or "/")
                self.send_header("Content-Length", "0")
                self.end_headers()
                return None
            if self.path.startswith("/api/") and self.command == "POST":
                self._send(401, {"error": "合言葉が必要です"})
            else:
                bad = "合言葉が違います。" if q.get("pass") else ""
                self._send(401, (PASS_PAGE % bad).encode("utf-8"), "text/html; charset=utf-8")
            return False

        def log_message(self, fmt, *args):
            sys.stderr.write("[http] " + self.command + " " + self.path.split("?", 1)[0] + "\n")

        def _send(self, code, payload, ctype="application/json; charset=utf-8"):
            data = payload if isinstance(payload, bytes) else json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

        def _send_file(self, path: Path):
            if not path.is_file():
                return self._send(404, {"error": "not found"})
            ctype = mimetypes.guess_type(str(path))[0] or "application/octet-stream"
            if path.suffix == ".js":
                ctype = "application/javascript; charset=utf-8"
            elif path.suffix == ".css":
                ctype = "text/css; charset=utf-8"
            elif path.suffix == ".html":
                ctype = "text/html; charset=utf-8"
            self._send(200, path.read_bytes(), ctype)

        def _redirect(self, location: str, code: int = 302):
            self.send_response(code)
            self.send_header("Location", location)
            self.send_header("Content-Length", "0")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()

        def do_GET(self):
            if not self._authed():
                return
            path = self.path.split("?", 1)[0]
            # 本番の入り口は /play。旧台本画面は /legacy に残す（削除しない）。
            if path == "/":
                return self._redirect("/play")
            if path in ("/legacy", "/legacy/"):
                return self._send_file(STATIC_DIR / "index.html")
            if path in ("/play", "/play/"):
                return self._send_file(STATIC_DIR / "play.html")
            if path == "/api/tts":
                q = parse_qs(self.path.split("?", 1)[1]) if "?" in self.path else {}
                try:
                    vox = (q.get("voice") or [""])[0]
                    txt = (q.get("text") or [""])[0]
                    lang = (q.get("lang") or ["ja"])[0]
                    paid = str((q.get("paid") or ["0"])[0]).lower() in ("1", "true", "yes", "on")
                    tts_voice = (q.get("tts_voice") or q.get("voice_name") or [""])[0] or None
                    tts_style = (q.get("tts_style") or q.get("style") or [""])[0] or None
                    session_id = (q.get("session_id") or [""])[0] or None
                    rate_raw = (q.get("rate") or q.get("speaking_rate") or [""])[0]
                    speaking_rate = None
                    if rate_raw not in ("", None):
                        try:
                            speaking_rate = float(rate_raw)
                        except (TypeError, ValueError):
                            speaking_rate = None
                    data, ctype = voice.synth(
                        vox, txt, lang=lang, paid=paid, tts_voice=tts_voice, tts_style=tts_style,
                        session_id=session_id, speaking_rate=speaking_rate,
                    )
                except voice.VoiceUnavailable as e:
                    return self._send(404 if e.reason == "not_cached" else 503, {"error": e.reason})
                except ValueError as e:
                    return self._send(400, {"error": str(e)})
                self.send_response(200)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "private, max-age=86400")
                self.end_headers()
                self.wfile.write(data)
                return
            if path == "/api/usage":
                return self._send(200, state.usage_status())
            if path == "/api/usage/month":
                return self._send(200, state.usage_month())
            if path == "/api/usage/analysis":
                return self._send(200, state.usage_analysis())
            if path == "/usage" or path == "/usage/":
                return self._send_file(STATIC_DIR / "usage.html")
            if path == "/api/status":
                return self._send(200, state.status())
            if path == "/api/notion/status":
                return self._send(200, state.notion_status())
            if path == "/api/topics":
                return self._send(200, state.topics_list())
            if path == "/api/scripts":
                q = parse_qs(self.path.split("?", 1)[1]) if "?" in self.path else {}
                show_all = truthy((q.get("all") or [None])[0], SHOW_UNAPPROVED)
                json_items = [{"value": n, "title": t if st == APPROVED else f"【未承認・{'確認待ち' if st == '使用OK以外' else st}】{t}",
                               "status": st, "sample": False}
                              for n, t, st in list_json_scripts(JSON_SCRIPTS_DIR, include_unapproved=show_all)]
                md = sorted(p.name for p in SCRIPTS_DIR.glob("*.md"))
                return self._send(200, {"scripts": md + [i["value"] for i in json_items],
                                        "items": json_items + [{"value": n, "title": f"【サンプル】{n}", "status": "サンプル",
                                                                "sample": True} for n in md],
                                        "approved_count": sum(1 for i in json_items if i["status"] == APPROVED)})
            m = LOG_RE.match(path)
            if m:
                try:
                    out = state.session_log(m.group(1), m.group(2))
                except LookupError as e:
                    return self._send(404, {"error": str(e)})
                if m.group(2) == "json":
                    return self._send(200, out)
                data = ("\ufeff" + out).encode("utf-8")      # Excel でも文字化けしないよう BOM 付き
                self.send_response(200)
                self.send_header("Content-Type", "text/csv; charset=utf-8")
                self.send_header("Content-Disposition", f'attachment; filename="teatender-{m.group(1)[:8]}.csv"')
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
                return
            m = ASSET_RE.match(path)
            if m:
                kind, name = m.groups()
                f = ASSETS_DIR / kind / name
                if f.is_file():
                    return self._send(200, f.read_bytes(), "audio/wav")
                return self._send(404, {"error": "not found"})
            m = STATIC_RE.match(path)
            if m:
                rel = Path(m.group(1))
                if ".." in rel.parts:
                    return self._send(404, {"error": "not found"})
                return self._send_file(STATIC_DIR / rel)
            return self._send(404, {"error": "not found"})

        def do_POST(self):
            if not self._authed():
                return
            routes = {"/api/start": state.start, "/api/reply": state.reply, "/api/end": state.end,
                      "/api/next": state.next, "/api/interrupt": state.interrupt, "/api/notion/sync": state.notion_sync,
                      "/api/sound_ack": state.sound_ack, "/api/resume": state.resume, "/api/silence": state.silence,
                      "/api/topics": state.topics_list, "/api/freetalk/chunk": state.freetalk_chunk,
                      "/api/freetalk/prefetch": state.freetalk_prefetch,
                      "/api/freetalk/wrap": state.freetalk_wrap,
                      "/api/freetalk/paid": state.freetalk_paid,
                      "/api/freetalk/llm_scenarios": state.freetalk_llm_scenarios,
                      "/api/freetalk/llm_try": state.freetalk_llm_try,
                      "/api/freetalk/lottery_redraw": state.freetalk_lottery_redraw,
                      "/api/usage": state.usage_status,
                      "/api/usage/month": state.usage_month,
                      "/api/usage/analysis": state.usage_analysis,
                      "/api/usage/log": state.usage_log_flush,
                      "/api/usage/beacon": state.usage_log_flush,
                      "/api/stt/token": state.stt_token}
            fn = routes.get(self.path)
            if not fn:
                return self._send(404, {"error": "not found"})
            try:
                n = int(self.headers.get("Content-Length") or 0)
                if n > MAX_BODY:
                    return self._send(413, {"error": "too large"})
                body = json.loads(self.rfile.read(n).decode("utf-8") or "{}")
                if not isinstance(body, dict):
                    raise ValueError("JSONオブジェクトを送ってください")
                res = fn(body)
                res["status"] = state.status()
                self._send(200, res)
            except LookupError as e:
                self._send(404, {"error": str(e)})
            except (ValueError, RuntimeError) as e:
                self._send(400, {"error": str(e)})
    return Handler


def main(argv=None):
    ap = argparse.ArgumentParser(description="teatender ラジオ（デフォルトはモック）")
    ap.add_argument("--port", type=int, default=resolve_port(),
                    help="待ち受けポート（既定: 環境変数 PORT または 8765）")
    ap.add_argument("--open", action="store_true", help="起動後にブラウザを開く")
    radio.add_live_args(ap)
    ap.add_argument("--llm", choices=llm_provider.PROVIDERS, default=llm_provider.resolve_default_llm(),
                    help="返事／フリートークのAI（既定: GEMINI_API_KEY があれば gemini、なければ mock。xai は --live も必要）")
    ap.add_argument("--gemini-model", default=None,
                    help=f"Gemini のモデルID（既定 TEATENDER_GEMINI_MODEL または {llm_provider.DEFAULT_GEMINI_MODEL}）")
    args = ap.parse_args(argv)
    host = resolve_bind_host()
    ensure_passcode_for_bind(host)
    state = AppState(radio.make_live_client(args), llm=args.llm if args.llm in llm_provider.PROVIDERS else "mock",
                     gemini_model=args.gemini_model)
    # 起動時に Notion から読み込む（別スレッド。トークンが無ければローカルのファイルのまま）。
    # 定期読み込みは TEATENDER_NOTION_POLL_MIN（分）。既定は 0 = 起動時とボタンだけ。
    try:
        poll_min = max(0, int(os.environ.get("TEATENDER_NOTION_POLL_MIN", "0") or 0))
    except ValueError:
        poll_min = 0
    state.syncer.start_background(poll_min)
    srv = ThreadingHTTPServer((host, args.port), make_handler(state))
    # 表示用URLはループバック時だけ 127.0.0.1 を使い、それ以外は実際の bind host を出す
    display_host = "127.0.0.1" if is_loopback_host(host) else host
    url = f"http://{display_host}:{args.port}"
    mode = f"LIVE（最大{state.live.max_calls}回）" if state.live else ("MOCK（xAI不使用・返事のAI=Gemini無料枠）" if state.llm == "gemini" else "MOCK（ネットワーク接続なし）")
    print(f"teatender [{mode}] → {url}  （Ctrl+Cで終了）", flush=True)
    gm = llm_provider.GeminiClient(model=args.gemini_model)
    print(f"  返事のAI: {state.llm}" + (f"（モデル {gm.model}・キー{'あり' if gm.key_present else '未設定→台本のみ'}・無料枠）" if state.llm == "gemini" else ""), flush=True)
    print(f"  Notion同期: 起動時＋ボタン" + (f"＋{poll_min}分ごと" if poll_min else "（定期読み込みは無効）"), flush=True)
    print(f"  10分あたり費用の目安（推定）: 約{estimate_jpy_per_10min()}円（ライブ時・モデル依存）", flush=True)
    if args.open:
        webbrowser.open(url)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()


if __name__ == "__main__":
    main()
