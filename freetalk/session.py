"""フリートーク・セッション。LLM が次のホスト chunk を返す。台本は追わない。"""
from __future__ import annotations

import json
import os
import re
import time
from typing import Any

import llm_provider
import reply_guard
import topics
from speech import echo as speech_echo
from .harness import Rule, compose
from .prompts import (
    SYSTEM_PROMPT, PHASES, FIXED_CLOSING, FIXED_OPENING_HINT,
    AIDA_GREETING_JA, JINGLE_URL, JINGLE_WAIT_SEC, CLOSING_SFX_URL,
    LOTTERY_RATTLE_URL, LOTTERY_TADA_URL, LLM_COMPARE_SCENARIOS,
    DEFAULT_INVITE_WAIT_SEC,
)
from . import ai_sfx as ai_sfx_mod
from . import hum as hum_mod
from . import lottery_topics

LANGS = ("ja", "en", "ko")
LANG_LABELS = {"ja": "日本語", "en": "English", "ko": "한국어"}
STT_LANG = {"ja": "ja-JP", "en": "en-US", "ko": "ko-KR"}
FALLBACK_NOTE_USAGE = {
    "quota": "残枠なし", "daily_cap": "日次上限", "monthly_budget": "月予算",
}

# 安全網の呼び出し上限。10分番組 ≈ 15–20 ホスト発話＋prefetch／反応を見込む。
# 旧30は near_cap で定型締めが早すぎた。Gemini Flash-Lite 無料枠でも1番組あたり数十回は現実的。
DEFAULT_MAX_CALLS = 48
# ソフト目標分数（0=オフ）。経過時間でやさしく締めを促す。
DEFAULT_TARGET_MIN = 10
TARGET_MIN_CHOICES = (0, 5, 10, 15, 20)
FIRM_GRACE_SEC = 3 * 60  # 目標超過後、さらにこの秒で締めヒントを強める

# 課金モード: free=無料のみ / auto=開始時にキーレーン選択（途中昇格なし） / gachi=最初から有料
COST_MODES = ("free", "auto", "gachi")
# サーバ省略時の安全既定は free（無料キーのみ）。UI のおすすめは auto のまま。
DEFAULT_COST_MODE = "free"
ESCALATE_FAIL_THRESHOLD = 2  # 互換のため残す（自動昇格は無効）
# key_lane: dev=GEMINI_API_KEY（テスト専用） / live=GEMINI_PAID_API_KEY（ゲスト本番）
KEY_LANES = ("dev", "live")
# 5xx の同一ターン再試行上限（有料キーへの切替はしない）
SERVER_RETRY_LIMIT = 1
# en/ko 番組での日本語かな漏れ検出（ひらがな・カタカナ）
_JA_KANA_RE = re.compile(r"[\u3040-\u309F\u30A0-\u30FF]")
# 混雑待ち一言（連続同一を避けるためローテ）
_WAIT_PLEASE_LINES = {
    "ja": (
        "ちょっと待ってね。",
        "いま混んでる。少しだけ待って。",
        "通信が遅れてる。もう少しだけ。",
    ),
    "en": (
        "One moment — hang on a sec.",
        "Hang on a second — still catching up.",
        "Just a moment more.",
    ),
    "ko": (
        "잠깐만.",
        "잠깐, 조금만 기다려.",
        "통신이 늦어. 조금만 더.",
    ),
}

ESCALATE_NOTICE = {
    "llm_cap": {
        "ja": "無料枠の目安に達したため、有料のAIに切り替えました",
        "en": "Free LLM estimate reached — switched to the paid AI",
        "ko": "무료 LLM 한도에 가까워 유료 AI로 바꿨어요",
    },
    "llm_quota": {
        "ja": "無料AIが上限のため、有料のAIに切り替えました",
        "en": "Free AI hit a quota — switched to the paid AI",
        "ko": "무료 AI 한도 때문에 유료 AI로 바꿨어요",
    },
    "llm_fail": {
        "ja": "無料AIがつづかないため、有料のAIに切り替えました",
        "en": "Free AI kept failing — switched to the paid AI",
        "ko": "무료 AI가 이어지지 않아 유료 AI로 바꿨어요",
    },
    "tts_cap": {
        "ja": "無料枠に達したため有料の声に切り替えました",
        "en": "Free voice limit reached — switched to the paid voice",
        "ko": "무료 한도에 닿아 유료 목소리로 바꿨어요",
    },
    "tts_quota": {
        "ja": "無料の声が上限のため、有料の声に切り替えました",
        "en": "Free voice hit a quota — switched to the paid voice",
        "ko": "무료 목소리 한도 때문에 유료 목소리로 바꿨어요",
    },
    "tts_fail": {
        "ja": "無料の声がつづかないため、有料の声に切り替えました",
        "en": "Free voice kept failing — switched to the paid voice",
        "ko": "무료 목소리가 이어지지 않아 유료 목소리로 바꿨어요",
    },
    "paid_exhausted": {
        "ja": "有料枠が使えないため、ここで締めます",
        "en": "Paid quota unavailable — wrapping up.",
        "ko": "유료 한도를 쓸 수 없어 여기서 마무리할게요.",
    },
}


def normalize_cost_mode(raw) -> str:
    m = str(raw or "").strip().lower()
    if m in ("gachi", "paid", "premium"):
        return "gachi"
    if m in ("free", "free_only", "無料"):
        return "free"
    if m in ("auto", "automatic", "自動"):
        return "auto"
    # 旧 API: paid=true → gachi
    return DEFAULT_COST_MODE


def resolve_key_lane(cost_mode: str, env=None) -> str:
    """cost_mode → key_lane。途中切替なし。

    free → dev（GEMINI_API_KEY のみ。明示的な開発・テスト）
    gachi → live（GEMINI_PAID_API_KEY のみ。無料キーへは落とさない）
    auto → 有料キー必須で live。無ければ start が拒否（dev に黙って落とさない）
    """
    mode = normalize_cost_mode(cost_mode)
    if mode == "free":
        return "dev"
    # gachi / auto は本番レーン。無料キーへの暗黙フォールバックはしない。
    return "live"


def live_mode_key_gate(cost_mode: str, env=None) -> tuple[bool, str]:
    """本番／両キー開始前のゲート。(ok, error_message)。

    無料キーは cost_mode=free（開発・テスト）でのみ許可。
    """
    mode = normalize_cost_mode(cost_mode)
    if mode == "free":
        return True, ""
    if not llm_provider.llm_key_present("gemini_paid", env=env):
        if mode == "gachi":
            return False, (
                "有料キーが未設定なので本番ゲストでは始められない。"
                "開発・テストは設定で明示的に選んでください。"
            )
        return False, (
            "有料キーが未設定なので本番ゲストでは始められない。"
            "開発・テストは設定で明示的に選んでください。"
        )
    return True, ""


def detect_lang(text: str) -> str | None:
    """ざっくり言語推定。対応外は None。"""
    t = text or ""
    if re.search(r"[\uac00-\ud7af]", t):
        return "ko"
    if re.search(r"[ぁ-んァ-ン一-龥]", t):
        return "ja"
    if re.search(r"[A-Za-z]{3,}", t):
        return "en"
    return None


def normalize_target_min(raw) -> int:
    try:
        m = int(raw)
    except (TypeError, ValueError):
        m = DEFAULT_TARGET_MIN
    if m not in TARGET_MIN_CHOICES:
        m = DEFAULT_TARGET_MIN
    return m


class FreeTalkSession:
    def __init__(self, topic: dict, lang: str = "ja", llm: str = "mock",
                 http=None, model=None, max_calls=None, clock=time.monotonic,
                 target_min=None, paid=False, llm_free=None, llm_paid=None,
                 tts_free=None, tts_paid=None, cost_mode=None,
                 lottery=None, lottery_chat_sec=None, ai_sfx_mode=None,
                 hum=None, hum_pick=None, hum_rng=None):
        self.rules: tuple[Rule, ...] = ()
        self.allowed_providers: frozenset[str] = frozenset()
        self.rule_status = "off"
        self.topic = topic
        self.lang = lang if lang in LANGS else "ja"
        self.clock = clock
        self.max_calls = int(max_calls if max_calls is not None
                             else os.environ.get("TEATENDER_LLM_MAX_CALLS") or DEFAULT_MAX_CALLS)
        self.target_min = normalize_target_min(
            target_min if target_min is not None
            else os.environ.get("TEATENDER_SHOW_TARGET_MIN", DEFAULT_TARGET_MIN)
        )
        self.target_sec = self.target_min * 60  # 0 → オフ
        self.started_at = None
        self.wrap_requested = False
        self.calls = 0
        self.phase = "opening"
        self.turns: list[dict] = []          # {role: host|listener, text, phase?}
        self.host_questions: list[str] = []  # このセッションでホストが既に聞いた質問
        self.summary = ""
        self.chunk_index = 0
        self.done = False
        self.session_id = None
        self.prefetched = None               # cached next chunk pack
        self._http = http
        self._model = model
        self._cooldown_until = 0.0
        self.paid_notice = ""
        self._pending_notices: list[str] = []
        self._last_listener_fingerprint = ""  # 同一発話の二重 LLM 防止（utterance_id 優先）
        self._last_utterance_id: str | None = None
        self._utterance_ids: set[str] = set()
        self._last_listener_at = 0.0  # 再送判定用
        # 誤認識→訂正の対応（順序保持 dict。複数回訂正で取り違えない）
        self._stt_corrections: dict[str, str] = {}  # bad -> good
        # 互換: リスト参照用プロパティは @property で公開
        self._stt_pending_confirm: str | None = None  # 確認待ちの表面形（一字一句）
        self._stt_confirmed_terms: list[str] = []  # 確認済み語
        self._unclear_flagged_utterances: list[str] = []  # 誤認識確認中のゲスト発話
        self._pending_template_override: str | None = None
        self._closing_regen_used = False
        # ゲスト事実（未確認を断定しない）
        self.guest_facts: list[dict] = []  # {surface, status: confirmed|unconfirmed|denied}
        # 冒頭おみくじ
        self.lottery_enabled = True if lottery is None else bool(lottery)
        try:
            self.lottery_chat_sec = int(lottery_chat_sec if lottery_chat_sec is not None else 60)
        except (TypeError, ValueError):
            self.lottery_chat_sec = 60
        if self.lottery_chat_sec not in (30, 60, 120):
            self.lottery_chat_sec = 60
        self.lottery_stage = "off" if not self.lottery_enabled else "warmup"  # warmup|warn|drawn|off
        self.lottery_drawn_ids: set[str] = set()
        # 開口：あいさつ＋第一質問までアプリが出し、名乗り待ちはしない
        self.opening_stage = "done" if self.lottery_enabled else "off"  # done|off（旧 await_name は廃止）
        self.guest_name: str | None = None
        self.name_state = "unasked"  # unasked|candidate|confirmed|rejected（自発名乗りのみ）
        self._name_candidate: str | None = None
        self.name_nudged = False  # 互換フィールド（名乗り聞き直しはしない）
        self.invite_nudge_count = 0
        self._nudge_lines_used: list[str] = []
        self._pending_llm_retry = False
        self._llm_wait_streak = 0
        self.awaiting_guest = True  # C1: 質問後はゲストが話すまで待つ
        self._topic_title_spoken: str | None = None  # C6: en/ko 翻訳キャッシュ
        # AI 効果音ゲート
        self.ai_sfx = ai_sfx_mod.AiSfxGate(mode=ai_sfx_mode or "soft", clock=clock)
        self._last_ai_sfx_decision: dict | None = None
        # シグネチャー鼻歌（番組内は同じ1本）
        hum_on = True if hum is None else bool(hum)
        self.hum = hum_mod.HumGate(
            enabled=hum_on, pick=hum_pick or "random", clock=clock, rng=hum_rng,
        )
        self._last_hum_decision: dict | None = None
        # 無料／有料プリセット（会話を保ったまま切替可）
        self.llm_free = self._norm_llm(llm_free or llm or "gemini", free=True)
        self.llm_paid = self._norm_llm(llm_paid or "gemini_paid", free=False)
        self.tts_free = tts_free or "browser"
        self.tts_paid = tts_paid or "chirp3_hd"
        # 旧 paid=True は gachi 相当
        if cost_mode is None and paid:
            cost_mode = "gachi"
        self.cost_mode = normalize_cost_mode(cost_mode)
        self.key_lane = resolve_key_lane(self.cost_mode)
        # key_lane=live なら開始から有料意図（auto でも途中昇格はしない）
        self.llm_escalated = self.key_lane == "live"
        self.tts_escalated = self.key_lane == "live"
        self._llm_fail_streak = 0
        self._tts_fail_streak = 0
        self._server_retry_used = 0
        self.llm_regen = 0
        prefer = None
        if self.key_lane == "dev":
            prefer = llm if llm else None
        self._apply_llm_mode(prefer=prefer)
        self.last_ai = {"provider": self._llm_name, "state": "idle", "calls": 0,
                        "max_calls": self.max_calls, "paid": self._llm_is_paid,
                        "key_lane": self.key_lane}

    @property
    def paid(self) -> bool:
        """バッジ用：どちらかの部品が有料なら True。"""
        return bool(self.llm_escalated or self.tts_escalated or self.cost_mode == "gachi")

    @staticmethod
    def _norm_llm(name: str, *, free: bool) -> str:
        name = (name or "").strip().lower()
        if name not in llm_provider.PROVIDERS:
            return "gemini" if free else "gemini_paid"
        if free and name in llm_provider.PAID_LLM_PROVIDERS:
            return "gemini"
        if (not free) and name in llm_provider.FREE_LLM_PROVIDERS and name != "mock":
            return name
        return name

    def _notice(self, key: str) -> str:
        pack = ESCALATE_NOTICE.get(key) or {}
        msg = pack.get(self.lang) or pack.get("ja") or key
        if msg and msg not in self._pending_notices:
            self._pending_notices.append(msg)
        self.paid_notice = msg
        return msg

    def take_notices(self) -> list[str]:
        out = list(self._pending_notices)
        self._pending_notices.clear()
        return out

    def _want_llm_paid(self) -> bool:
        return self.key_lane == "live"

    def _want_tts_paid(self) -> bool:
        return self.key_lane == "live"

    def _can_escalate(self) -> bool:
        """自動昇格は無効（キーレーンは開始時に固定）。"""
        return False

    def escalate_llm(self, reason_key: str = "llm_quota") -> bool:
        """自動昇格は無効。常に False。"""
        return False

    def escalate_tts(self, reason_key: str = "tts_quota") -> bool:
        """自動昇格は無効。常に False。"""
        return False

    def note_llm_failure(self, reason: str = "") -> bool:
        """失敗を記録するだけ（自動昇格しない）。"""
        r = (reason or "").lower()
        if r in ("rate_limit", "quota", "resource_exhausted", "daily_cap", "server", "network", "timeout"):
            self._llm_fail_streak += 1
        return False

    def note_tts_failure(self, reason: str = "") -> bool:
        """失敗を記録するだけ（自動昇格しない）。"""
        r = (reason or "").lower()
        if r in ("rate_limit", "quota", "resource_exhausted", "daily_cap", "tts_disabled", "server"):
            self._tts_fail_streak += 1
        return False

    def _maybe_escalate_llm_for_cap(self) -> None:
        return

    def _maybe_escalate_tts_for_cap(self) -> None:
        return

    def _soft_close_show(self, reason: str = "resource_exhausted") -> None:
        """402 等で番組をやさしく締めへ（有料リトライなし）。"""
        self.wrap_requested = True
        self.phase = "closing"
        self.prefetched = None
        self.paid_notice = (
            "本日の枠に達したため、ここで締めます"
            if self.lang == "ja"
            else ("We've hit today's limit — wrapping up." if self.lang == "en"
                  else "오늘 한도에 닿아 여기서 마무리할게요.")
        )

    def _apply_llm_mode(self, prefer=None):
        """キーレーン／コストモードに合わせてクライアントを差し替え。会話履歴は消さない。途中昇格なし。

        live レーンでは無料 Gemini に絶対に落とさない。キー無し・429・予算切れは mock＋穏やかな締め。
        """
        import usage as usage_mod
        want = prefer if prefer in llm_provider.PROVIDERS else None
        use_paid = self._want_llm_paid()
        live = self.key_lane == "live"
        if want is None:
            want = self.llm_paid if use_paid else self.llm_free
        notice_extra = ""
        soft_close = False
        if live:
            # 本番ゲスト: 有料プロバイダのみ。失敗時は無料キーへ送らない。
            if want not in llm_provider.PAID_LLM_PROVIDERS and want != "mock":
                want = self.llm_paid if self.llm_paid in llm_provider.PAID_LLM_PROVIDERS else "gemini_paid"
            if want != "mock":
                if not llm_provider.llm_key_present(want):
                    notice_extra = self._notice("paid_exhausted")
                    want = "mock"
                    soft_close = True
                else:
                    ok, reason = usage_mod.can_use_llm(True, want)
                    if not ok:
                        notice_extra = self._notice("paid_exhausted")
                        want = "mock"
                        soft_close = True
        elif want != "mock":
            if not llm_provider.llm_key_present(want):
                want = self.llm_free if llm_provider.llm_key_present(self.llm_free) else "mock"
            else:
                paid_flag = want in llm_provider.PAID_LLM_PROVIDERS
                ok, reason = usage_mod.can_use_llm(paid_flag, want)
                if not ok:
                    want = self.llm_free if llm_provider.llm_key_present(self.llm_free) else "mock"
            if want == "gemini" and not llm_provider.llm_key_present("gemini"):
                want = "mock"
        prev = getattr(self, "_llm_name", None)
        self._llm_name = want
        self._llm_is_paid = want in llm_provider.PAID_LLM_PROVIDERS
        self._client = llm_provider.make_llm_client(want, http=self._http, model=self._model)
        if notice_extra and not self.paid_notice:
            self.paid_notice = notice_extra
        # 開始前（__init__）は mock に落とすだけ。締めは start 後／生成時に行う。
        if soft_close and not self.wrap_requested and self.started_at is not None:
            self._soft_close_show(reason="paid_exhausted")
        if prev is not None and prev != want:
            self.prefetched = None

    @property
    def _rejected_stt_terms(self) -> list[str]:
        return list(self._stt_corrections.keys())

    @_rejected_stt_terms.setter
    def _rejected_stt_terms(self, values) -> None:
        """テスト互換: リスト代入時は既存 good を可能な範囲で保持。"""
        goods = list(self._stt_corrections.values())
        self._stt_corrections = {}
        for i, bad in enumerate(values or []):
            b = str(bad or "").strip()
            if not b:
                continue
            self._stt_corrections[b] = goods[i] if i < len(goods) else self._stt_corrections.get(b, "")

    @property
    def _preferred_guest_terms(self) -> list[str]:
        return list(self._stt_corrections.values())

    @_preferred_guest_terms.setter
    def _preferred_guest_terms(self, values) -> None:
        """テスト互換: リスト代入時は既存 bad キー順に good を載せる。"""
        bads = list(self._stt_corrections.keys())
        vals = [str(v or "").strip() for v in (values or [])]
        if not bads and vals:
            # bad 未登録のときはプレースホルダキーを作らない（空 dict のまま values だけは不可）
            return
        for i, bad in enumerate(bads):
            self._stt_corrections[bad] = vals[i] if i < len(vals) else self._stt_corrections.get(bad, "")

    def _note_stt_correction(self, bad: str, good: str) -> None:
        """誤認識語→訂正語のペアを登録（同一 bad は上書き）。"""
        b = (bad or "").strip()[:40]
        g = (good or "").strip()[:40]
        if not b:
            return
        if g:
            self._stt_corrections[b] = g
        elif b not in self._stt_corrections:
            self._stt_corrections[b] = ""

    def set_cost_mode(self, cost_mode: str) -> dict:
        """途中切替（会話維持）。gachi / free / auto。キーレーンを明示再選択（ミッドエラー昇格ではない）。

        live（本番）で開始済み／発話済みのセッションから free（dev）への切替は拒否。
        """
        new_mode = normalize_cost_mode(cost_mode)
        new_lane = resolve_key_lane(new_mode)
        if self.key_lane == "live" and new_lane == "dev":
            live_used = (
                self.started_at is not None
                or int(getattr(self, "calls", 0) or 0) > 0
                or any((t.get("role") == "listener") for t in (self.turns or []))
            )
            if live_used:
                raise ValueError(
                    "本番（有料キー）で開始した番組を無料に切り替えられません。"
                    "番組を終了してから、開発・テストとして新規開始してください。"
                )
        self.cost_mode = new_mode
        self.key_lane = new_lane
        self.llm_escalated = self.key_lane == "live"
        self.tts_escalated = self.key_lane == "live"
        if self.cost_mode == "free":
            self._llm_fail_streak = 0
            self._tts_fail_streak = 0
        self._apply_llm_mode()
        return self.mode_fields()

    def set_paid(self, paid: bool) -> dict:
        """互換：True=ガチ、False=無料のみ。"""
        return self.set_cost_mode("gachi" if paid else "free")

    def active_tts(self) -> tuple[str, bool]:
        """(voice名, 有料使用中)。"""
        import voice as voice_mod
        self._maybe_escalate_tts_for_cap()
        use_paid = self._want_tts_paid()
        name = self.tts_paid if use_paid else self.tts_free
        tts, reason = voice_mod.resolve_tts(name, paid_mode=use_paid)
        if use_paid and reason and tts == "browser":
            self._notice("paid_exhausted")
        return tts, (use_paid and tts not in ("browser", "aida", "algieba"))

    def mode_fields(self) -> dict:
        tts, tts_paid_active = self.active_tts()
        llm_paid_active = bool(self._llm_is_paid)
        any_paid = llm_paid_active or tts_paid_active or self.cost_mode == "gachi"
        notices = self.take_notices()
        notice = self.paid_notice
        if notices:
            notice = notices[-1]
            self.paid_notice = notice
        return {
            "cost_mode": self.cost_mode,
            "key_lane": self.key_lane,
            "paid": any_paid and (llm_paid_active or tts_paid_active or self.cost_mode == "gachi"),
            "paid_badge": "有料" if (llm_paid_active or tts_paid_active) else "無料",
            "llm": self._llm_name,
            "llm_free": self.llm_free,
            "llm_paid": self.llm_paid,
            "llm_escalated": self.llm_escalated,
            "tts": tts,
            "tts_free": self.tts_free,
            "tts_paid": self.tts_paid,
            "tts_escalated": self.tts_escalated,
            "paid_notice": notice,
            "switch_notices": notices,
            "llm_regen": int(getattr(self, "llm_regen", 0) or 0),
        }


    # ---- timing / wrap ----
    def elapsed_sec(self) -> float:
        if self.started_at is None:
            return 0.0
        return max(0.0, self.clock() - self.started_at)

    def wrap_mode(self, *, just_heard_listener: bool = False) -> str:
        """none | soft | firm。リスナー発言直後は soft でも即締めにしない（呼び出し側で react 優先）。"""
        if self.wrap_requested:
            return "soft"
        if not self.target_sec:
            return "none"
        el = self.elapsed_sec()
        if el >= self.target_sec + FIRM_GRACE_SEC:
            return "firm"
        if el >= self.target_sec:
            return "soft"
        return "none"

    def request_wrap(self) -> dict:
        """UI「締める」：次ターンからやさしく締めへ。"""
        self.wrap_requested = True
        self.prefetched = None
        return {
            "ok": True, "wrap_requested": True,
            "elapsed_sec": round(self.elapsed_sec(), 1),
            "target_sec": self.target_sec,
            "wrap_mode": self.wrap_mode(),
        }

    def _timing_fields(self) -> dict:
        wm = self.wrap_mode()
        out = {
            "elapsed_sec": round(self.elapsed_sec(), 1),
            "target_sec": self.target_sec,
            "target_min": self.target_min,
            "wrap_mode": wm,
            "wrap_requested": self.wrap_requested,
        }
        out.update(self.mode_fields())
        return out

    def _guest_crumb(self) -> str:
        """締め・コールバック用。ゲストが実際に言った短い句だけ（捏造しない）。"""
        words = self._guest_words()
        if words:
            # より具体的な句を優先（長めのものを後ろから）
            for w in reversed(words):
                if 2 <= len(w) <= 28:
                    return w[:48]
            return words[-1][:48]
        for t in reversed(self.turns):
            if t.get("role") == "listener":
                s = str(t.get("text") or "").strip()
                if s:
                    return s[:48]
        return ""

    def _last_listener(self) -> str:
        for t in reversed(self.turns):
            if t.get("role") == "listener":
                return str(t.get("text") or "").strip()
        return ""

    def _guest_words(self) -> list[str]:
        """コールバック用に、ゲスト発話から短いフレーズを最大6個。"""
        out: list[str] = []
        for t in self.turns:
            if t.get("role") != "listener":
                continue
            s = str(t.get("text") or "").strip()
            if not s:
                continue
            # 句読点で切って短い欠片を拾う
            parts = re.split(r"[。．！？!?\n、,]+", s)
            for p in parts:
                w = p.strip()[:28]
                if len(w) < 2:
                    continue
                if w not in out:
                    out.append(w)
                if len(out) >= 6:
                    return out
        return out

    def _is_short_reply(self, text: str | None = None) -> bool:
        """C4: 文字数≤6ではなく、3文字以下 or 承認語リストのみ。"""
        s = (text if text is not None else self._last_listener()).strip()
        if not s:
            return False
        compact = re.sub(r"[\s。．！？!?、,「」\"']+", "", s)
        shorts = {
            # ja 承認・二択
            "ある", "あるよ", "ない", "うん", "ええ", "はい", "そう", "そうだね", "そうですね",
            "同じ", "別", "なるほど", "わかった", "了解", "こっち", "あっち", "前者", "後者",
            "左", "右", "どっちも", "どちらも", "最初", "二つ目",
            # en
            "yes", "yeah", "yep", "ok", "okay", "sure", "same", "different", "no", "nope",
            "first", "second", "former", "latter", "this", "that", "thisone", "thatone",
            "either", "neither", "both",
            # ko
            "있어요", "없어요", "네", "응", "어", "그래", "그래요", "비슷해요", "달라요",
            "이쪽", "저쪽", "첫번째", "두번째", "둘다", "둘 다", "아니요", "아니",
        }
        low = compact.lower()
        if low in shorts or s.strip().lower() in shorts:
            return True
        return len(compact) <= 3

    def last_host_question(self) -> str:
        """直近のホスト質問（host_questions[-1]）。無ければ空。"""
        if not self.host_questions:
            return ""
        return str(self.host_questions[-1] or "")

    def short_reply_to_last_question(self, text: str | None = None) -> bool:
        """短い承認／選択答えを、直前のホスト質問への返答として扱うか。"""
        return bool(self.last_host_question()) and self._is_short_reply(text)

    def _conversation_state_fields(self) -> dict:
        """パック／計測用の会話状態スナップショット。"""
        return {
            "name_state": self.name_state,
            "name_candidate": self._name_candidate,
            "guest_facts": list(self.guest_facts),
            "last_host_question": self.last_host_question(),
            "short_reply_to_last_question": self.short_reply_to_last_question(),
        }

    def _set_name_candidate(self, name: str) -> None:
        self._name_candidate = (name or "").strip() or None
        self.name_state = "candidate"

    def confirm_guest_name(self, name: str | None = None) -> str | None:
        """候補を確定名にする。candidate → confirmed。"""
        n = (name if name is not None else self._name_candidate) or ""
        n = n.strip()
        if not n:
            return None
        self.guest_name = n
        self._name_candidate = n
        self.name_state = "confirmed"
        return n

    def reject_name_offer(self, raw: str | None = None) -> None:
        """はい／分かった等は名前ではない → rejected。"""
        self._name_candidate = None
        self.name_state = "rejected"
        if raw:
            # 計測・デバッグ用に表面を残さない（名前扱いにしない）
            pass

    def _upsert_guest_fact(self, surface: str, status: str) -> None:
        """guest_facts を surface 単位で更新。status: confirmed|unconfirmed|denied。"""
        s = (surface or "").strip()
        if not s or status not in ("confirmed", "unconfirmed", "denied"):
            return
        for row in self.guest_facts:
            if row.get("surface") == s:
                row["status"] = status
                return
        self.guest_facts.append({"surface": s, "status": status})
        if len(self.guest_facts) > 40:
            self.guest_facts = self.guest_facts[-40:]

    def _receive_phrase(self, text: str | None = None) -> str:
        """受け取り用にゲストの一言から短いフレーズを1つ（全文オウム返ししない）。"""
        s = (text if text is not None else self._last_listener()).strip()
        if not s:
            return ""
        # 曲名・作品名の鉤括弧を優先
        m = re.search(r"[「『\"']([^」』\"']{1,40})[」』\"']", s)
        if m:
            return m.group(1).strip()[:24]
        parts = re.split(r"[。．！？!?\n]+", s)
        first = (parts[0] or s).strip()
        # 「A。今はB」型 → 対比の核を短く
        if "全力" in s and "努力" in s:
            if "全力じゃない" in s or "全力では" in s:
                return "全力じゃない努力"
            return "全力"
        # 英語: 印象的な名詞句を優先、なければ先頭数語
        if re.search(r"[A-Za-z]", first):
            for pat in (
                r"\b(steady days|big goals|all-?out|high school|right now)\b",
                r"\b([A-Za-z]+(?:\s+[A-Za-z]+){0,2})\b",
            ):
                m = re.search(pat, first, re.I)
                if m and len(m.group(0)) >= 4:
                    return m.group(0)[:28]
            words = [w for w in re.findall(r"[A-Za-z']+", first) if w.lower() not in {
                "i", "i'm", "im", "a", "the", "to", "and", "or", "of", "in", "on", "for", "more", "about", "than", "that", "this", "it", "was", "were", "is", "are", "be", "my", "me", "we", "you",
            }]
            if words:
                return " ".join(words[:3])[:28]
            return " ".join(first.split()[:3]).strip(".,!?")[:28]
        if len(first) <= 12:
            return first
        m = re.search(r"^(.{2,14}?)(?:は|が|を|に|で|と|の|って|、)", first)
        if m:
            return m.group(1).strip()[:16]
        return first[:12]

    @staticmethod
    def _extract_questions(text: str) -> list[str]:
        """ホスト発話から質問文を拾う（？/? 終わり）。長い文は末尾の質問句を優先。"""
        out: list[str] = []
        raw = (text or "").strip()
        if not raw:
            return out
        # 「〜か？」単位で拾う（句点区切りの直前文も対象）
        for m in re.finditer(r"[^。．!！？?\n]{1,100}[？?]", raw):
            q = re.sub(r"\s+", " ", m.group(0)).strip()
            if len(q) < 2:
                continue
            if q not in out:
                out.append(q[:120])
        if ("？" in raw or "?" in raw) and not out:
            # フォールバック：末尾120字
            q = re.sub(r"\s+", " ", raw).strip()[-120:]
            if q:
                out.append(q)
        return out

    def _remember_host_questions(self, text: str) -> None:
        for q in self._extract_questions(text):
            if q not in self.host_questions:
                self.host_questions.append(q)
        if len(self.host_questions) > 40:
            self.host_questions = self.host_questions[-40:]

    def _question_repeated(self, text: str) -> bool:
        """新しいホスト文が、既出質問の言い換えっぽいか（計測用）。"""
        qs = self._extract_questions(text)
        if not qs or not self.host_questions:
            return False
        prev = [re.sub(r"[\s　？?\.。．!！]+", "", x).lower() for x in self.host_questions]

        def _norm(s: str) -> str:
            return re.sub(r"[\s　？?\.。．!！]+", "", s).lower()

        for q in qs:
            nq = _norm(q)
            if len(nq) < 4:
                continue
            for p in prev:
                if not p or len(p) < 4:
                    continue
                if nq == p or (len(nq) >= 8 and (nq in p or p in nq)):
                    return True
        return False

    def _has_listener_turn(self) -> bool:
        return any(t.get("role") == "listener" for t in self.turns)

    def _lottery_warn_ready(self) -> bool:
        if not self.lottery_enabled or self.lottery_stage != "warmup":
            return False
        if self.opening_stage == "await_name":
            return False
        warn_at = max(5, self.lottery_chat_sec - 10)
        if self.elapsed_sec() < warn_at:
            return False
        return self._has_listener_turn()

    def _lottery_draw_ready(self) -> bool:
        if not self.lottery_enabled:
            return False
        if self.lottery_stage == "warn":
            return self.elapsed_sec() >= self.lottery_chat_sec
        # 予告を逃した場合のフォールバック（経過済みなら即抽選）
        if self.lottery_stage == "warmup":
            if self.elapsed_sec() < self.lottery_chat_sec:
                return False
            return self._has_listener_turn() and self.opening_stage != "await_name"
        return False

    def _lottery_warn_pack(self) -> dict:
        self.lottery_stage = "warn"
        self.prefetched = None
        text = lottery_topics.warn_lottery_line(self.lang)
        ai = dict(self.last_ai or {}, state="lottery_warn", provider=self._llm_name)
        events = [self._attach_aida({"kind": "speech", "text": text, "lang": self.lang})]
        pack = {
            "kind": "chunk",
            "text": text,
            "events": events,
            "phase": "invite",
            "invite": True,
            "awaiting_listener": True,
            "wait_sec": DEFAULT_INVITE_WAIT_SEC,
            "lang": self.lang,
            "stt_lang": STT_LANG[self.lang],
            "chunk_index": self.chunk_index + 1,
            "calls": self.calls,
            "max_calls": self.max_calls,
            "topic": {"id": self.topic.get("id"), "title": self.topic.get("title")},
            "ai": ai,
            "done": False,
            "summary": "lottery_warn",
            "mode": "freetalk",
            "guest_name": self.guest_name,
            "lottery": {
                "drawn": False, "stage": self.lottery_stage,
                "chat_sec": self.lottery_chat_sec, "enabled": True, "warn": True,
            },
            "host_questions_asked": list(self.host_questions),
            "ai_sfx": None,
            **self._timing_fields(),
        }
        return self._commit_pack(pack)

    def _lottery_draw_pack(self, *, redraw: bool = False) -> dict:
        topic = lottery_topics.draw(self.lang, exclude_ids=self.lottery_drawn_ids)
        self.lottery_drawn_ids.add(topic["id"])
        already_warned = self.lottery_stage == "warn" and not redraw
        self.lottery_stage = "drawn"
        self.topic = topic
        self.prefetched = None
        announce = lottery_topics.announce_draw_line(self.lang)
        if redraw:
            if self.lang == "en":
                announce = "Let's draw again from the Want-to-Talk box."
            elif self.lang == "ko":
                announce = "다시 한 번, 말하고 싶은 것 상자에서 뽑아볼게요."
            else:
                announce = "もう一度、話したいことボックスから引いてみますね。"
        read = lottery_topics.read_topic_line(self.lang, topic["title"])
        text = (read if already_warned else (announce + " " + read))
        ai = dict(self.last_ai or {}, state="lottery", provider=self._llm_name)
        events = []
        if not already_warned:
            events.append(self._attach_aida({"kind": "speech", "text": announce, "lang": self.lang}))
        events.extend([
            {"kind": "sfx", "url": LOTTERY_RATTLE_URL, "role": "lottery_rattle",
             "sfx_id": "lottery_rattle", "wait_after_speech": True},
            {"kind": "sfx", "url": LOTTERY_TADA_URL, "role": "lottery_tada",
             "sfx_id": "lottery_tada"},
            {"kind": "lottery_reveal", "title": topic["title"], "topic_id": topic["id"],
             "lang": self.lang},
            self._attach_aida({"kind": "speech", "text": read, "lang": self.lang}),
        ])
        pack = {
            "kind": "chunk",
            "text": text,
            "events": events,
            "phase": "develop",
            "invite": True,
            "awaiting_listener": True,
            "wait_sec": DEFAULT_INVITE_WAIT_SEC,
            "lang": self.lang,
            "stt_lang": STT_LANG[self.lang],
            "chunk_index": self.chunk_index + 1,
            "calls": self.calls,
            "max_calls": self.max_calls,
            "topic": {"id": topic.get("id"), "title": topic.get("title")},
            "ai": ai,
            "done": False,
            "summary": f"lottery:{topic.get('title')}"[:200],
            "mode": "freetalk",
            "guest_name": self.guest_name,
            "lottery": {
                "drawn": True, "redraw": redraw, "title": topic["title"],
                "topic_id": topic["id"], "stage": self.lottery_stage,
            },
            "host_questions_asked": list(self.host_questions),
            "ai_sfx": None,
            **self._timing_fields(),
        }
        return self._commit_pack(pack)

    def redraw_lottery(self) -> dict:
        """もう一回引く（発話中でないことはクライアント側で保証）。"""
        if self.done:
            return self._pack_done()
        if not self.lottery_enabled:
            raise ValueError("おみくじはオフです")
        return self._lottery_draw_pack(redraw=True)

    def _opening_radio_pack(self) -> dict:
        """ジングル → 短いあいさつ → 第一質問（タイトルコール・名乗りは出さない）。"""
        greeting = lottery_topics.intro_greeting(self.lang)
        # en/ko は題を一度翻訳してから第一質問を組み立てる
        topic = dict(self.topic or {})
        spoken = self._spoken_topic_title()
        topic_for_open = topic
        first_q: str
        if self.lang != "ja":
            if spoken:
                topic_for_open = dict(topic, title=spoken)
                first_q = lottery_topics.name_ack(self.lang, "", topic_for_open)
            elif lottery_topics.topic_is_real(topic):
                first_q = lottery_topics.topic_open_lines_no_title(self.lang, "")
            else:
                first_q = lottery_topics.name_ack(self.lang, "", topic_for_open)
        else:
            first_q = lottery_topics.name_ack(self.lang, "", topic_for_open)
        self.opening_stage = "done"
        text = greeting + first_q
        ai = {"provider": self._llm_name, "state": "lottery_intro", "calls": 0,
              "max_calls": self.max_calls, "paid": self._llm_is_paid}
        self.last_ai = ai
        # 第一質問が長いとき文単位に分割（最初の音を早く）
        q_parts = [s.strip() for s in re.split(r"(?<=[。．.!?！？])\s*", first_q) if s and s.strip()]
        if not q_parts:
            q_parts = [first_q]
        events = [
            {"kind": "jingle", "url": JINGLE_URL, "wait_sec": JINGLE_WAIT_SEC,
             "bgm_url": "/static/sfx/self/bgm_lazy_theme.wav", "role": "opening"},
            self._attach_aida({"kind": "speech", "text": greeting, "lang": self.lang}),
        ]
        for part in q_parts:
            events.append(self._attach_aida({"kind": "speech", "text": part, "lang": self.lang}))
        pack = {
            "kind": "chunk",
            "text": text,
            "events": events,
            "phase": "opening",
            "invite": True,
            "awaiting_listener": True,
            "awaiting_guest": True,
            "wait_sec": DEFAULT_INVITE_WAIT_SEC,
            "lang": self.lang,
            "stt_lang": STT_LANG[self.lang],
            "chunk_index": self.chunk_index + 1,
            "calls": self.calls,
            "max_calls": self.max_calls,
            "topic": {"id": self.topic.get("id"), "title": self.topic.get("title")},
            "ai": ai,
            "done": False,
            "summary": "opening_topic",
            "mode": "freetalk",
            "guest_name": self.guest_name,
            "opening_stage": self.opening_stage,
            "lottery": {
                "stage": "warmup" if self.lottery_enabled else "off",
                "chat_sec": self.lottery_chat_sec,
                "enabled": self.lottery_enabled,
            },
            "hum": {
                "enabled": self.hum.enabled,
                "pick": self.hum.pick,
                "clip_id": self.hum.clip_id,
                "url": hum_mod.clip_url(self.hum.clip_id),
            },
            "host_questions_asked": list(self.host_questions),
            "ai_sfx": None,
            **self._timing_fields(),
        }
        return self._commit_pack(pack)

    def _name_nudge_pack(self) -> dict:
        """互換：名乗り聞き直しは出さない。沈黙待ちパックへ落とす。"""
        return self._keep_waiting_pack()

    def _resolve_guest_name(self, raw: str) -> str | None:
        """名乗り抽出。構造ルール →（曖昧時のみ）無料 LLM → ダメなら None。

        ルールで拒否できる承認・丁寧形は LLM に回さない。有料キーは使わない。
        """
        text = (raw or "").strip()
        if not text:
            return None
        name = lottery_topics.extract_guest_name(text, self.lang)
        if name:
            return name
        if lottery_topics.is_not_a_name(text, self.lang):
            return None
        return self._llm_extract_guest_name(text)

    def _lane_llm_name(self) -> str:
        """key_lane に従うプロバイダ名（live→gemini_paid、dev→gemini）。"""
        if getattr(self, "key_lane", "dev") == "live":
            return "gemini_paid"
        return "gemini"

    def _metered_llm_generate(
        self,
        system: str,
        user: str,
        *,
        max_tokens: int = 256,
        json_mode: bool = False,
        provider: str | None = None,
        est_tokens: int = 800,
        client=None,
    ) -> dict | None:
        """reserve → generate → settle → usage_log.note_llm。失敗時は予約解放して None または再送出。

        戻り値は client.generate の dict（失敗で握り潰す用途では None）。
        LLMUnavailable は呼び出し側で扱いたいときのため再送出する。
        """
        import usage as usage_mod
        name = provider or self._lane_llm_name()
        paid = name in llm_provider.PAID_LLM_PROVIDERS
        if client is None:
            if not llm_provider.llm_key_present(name):
                return None
            try:
                client = llm_provider.make_llm_client(name, http=self._http, model=self._model)
            except Exception:
                return None
        if client is None or not getattr(client, "key_present", False):
            return None
        reserved_yen = 0.0
        try:
            ok_r, reason_r, reserved_yen = usage_mod.reserve_llm(paid, name, est_tokens=est_tokens)
            if not ok_r:
                raise llm_provider.LLMUnavailable(reason_r or "monthly_budget")
            res = client.generate(system, user, max_tokens=max_tokens, json_mode=json_mode)
            tin = int((res or {}).get("tin") or 0)
            thoughts = int((res or {}).get("thoughts_tokens") or 0)
            cand = (res or {}).get("candidates_tokens")
            if (res or {}).get("tout") is not None:
                tout = int((res or {}).get("tout") or 0)
            elif cand is not None or thoughts:
                tout = int(cand or 0) + thoughts
            else:
                tout = 0
            cached_tin = int((res or {}).get("cached_tin") or 0)
            tokens = tin + tout
            try:
                usage_mod.settle_llm(
                    paid, name, reserved_yen=reserved_yen, tin=tin, tout=tout,
                    tokens=tokens, cached_tin=cached_tin, failed=False,
                )
                reserved_yen = 0.0
            except Exception:
                try:
                    usage_mod.record_llm(paid, name, tokens, tin=tin, tout=tout, cached_tin=cached_tin)
                except Exception:
                    pass
            try:
                import usage_log as _ulog
                if self.session_id:
                    _ulog.note_llm(
                        self.session_id,
                        paid=paid,
                        provider=name,
                        tokens=tokens,
                        model=str((res or {}).get("model") or ""),
                        tin=(res or {}).get("tin"),
                        tout=tout,
                        thoughts=(res or {}).get("thoughts_tokens"),
                        candidates=(res or {}).get("candidates_tokens"),
                        fallback=False,
                        usage_kind=str((res or {}).get("usage_kind") or "measured"),
                    )
            except Exception:
                pass
            return res or {}
        except llm_provider.LLMUnavailable:
            if reserved_yen:
                try:
                    usage_mod.settle_llm(paid, name, reserved_yen=reserved_yen, failed=True)
                except Exception:
                    pass
            raise
        except Exception:
            if reserved_yen:
                try:
                    usage_mod.settle_llm(paid, name, reserved_yen=reserved_yen, failed=True)
                except Exception:
                    pass
            return None

    def _llm_extract_guest_name(self, text: str) -> str | None:
        """名前 or NONE を厳密に聞く。失敗時は None。

        live レーンでは有料キーのみ（無料キーへは絶対に送らない）。
        予約・精算・Notion ログを共通ヘルパ経由。
        """
        name = self._lane_llm_name()
        if not llm_provider.llm_key_present(name):
            return None
        try:
            res = self._metered_llm_generate(
                lottery_topics.NAME_LLM_SYSTEM,
                f"lang={self.lang}\nutterance: {(text or '')[:80]}",
                max_tokens=24,
                json_mode=False,
                provider=name,
                est_tokens=200,
            )
            if not res:
                return None
            return lottery_topics.parse_llm_name_reply((res or {}).get("text") or "")
        except llm_provider.LLMUnavailable:
            return None
        except Exception:
            return None

    def _use_default_guest_name(self) -> None:
        """C5: 既定名は状態に残さない（『あなた、ですね』を言わない）。"""
        self.guest_name = None

    def _name_is_unset(self) -> bool:
        g = (self.guest_name or "").strip()
        if not g:
            return True
        return g == lottery_topics.default_guest_name(self.lang)

    def _try_late_name(self, raw: str) -> str | None:
        """開口後でも短い名乗りパターンなら名前を採用（C5）。

        is_not_a_name を先に呼ぶと「さとしです」が丁寧形で落ちるので、
        名乗り段階と同じく extract_guest_name を先に使う。
        末尾フィラー（ちなみに / by the way）は許容。話題文は除外。
        承認語（はい/yeah/네）は extract 側で落とす。
        """
        t = (raw or "").strip()
        if not t or len(t) > 48:
            return None
        if lottery_topics.is_not_a_name(t, self.lang) and not lottery_topics.extract_guest_name(t, self.lang):
            return None
        name = lottery_topics.extract_guest_name(t, self.lang)
        if not name:
            return None
        compact = re.sub(r"[\s　]+", "", t)
        # JA: 「さとしです」「みどりって呼んで」「けんとと申します」「名前はみどり」
        if re.search(r"[ぁ-んァ-ン一-龥]", compact):
            if re.fullmatch(
                r"(?:私は|わたしは|俺は|僕は|ぼくは|名前は|なまえは)?"
                + re.escape(name)
                + r"(?:ですよ|です|だよ|だね|だ|でお願いします|"
                r"って呼んで(?:ください|下さい)?|と呼んで(?:ください|下さい)?|"
                r"って呼ばれて(?:ます|います)?|"
                r"といいます|と言います|と申します)?"
                + r"(?:、?(?:ちなみに|ところで|あと|よろしく(?:お願いします)?))?"
                + r"[。．.!！…]*",
                compact,
            ):
                return name
            return None
        # EN: I'm X / Call me X / you can call me / my name's / I go by（大文字小文字無視）
        if re.search(
            r"(i(?:'m| am)|call me|you can call me|i go by|my name)",
            t, re.I,
        ):
            return name
        # EN: It's NAME / NAME here（後続節付き可。固有名は extract 側で判定済み）
        if re.search(
            r"(it'?s\s+[A-Za-z][a-zA-Z0-9_\-]+(?:\s+here)?|"
            r"\b[A-Z][a-zA-Z0-9_\-]{1,20}\s+here\b)",
            t,
            re.I,
        ):
            return name
        # KO: X예요 / X요（민수요）/ 제 이름은 X / …라고 불러 주세요
        # 집이요 等の場所短答は extract 側で拒否済み
        if re.search(r"(입니다|이에요|예요|이라고|라고\s*해|불러|제\s*이름은)", t):
            return name
        if lottery_topics._ko_yo_stem(t) and not lottery_topics._is_ko_short_yo_answer(t):
            return name
        if len(compact) <= len(name) + 2:
            return name
        return None

    def _spoken_topic_title(self) -> str:
        """C6: en/ko では日本語題を一度だけ無料LLMで翻訳。失敗時は空（テンプレへ）。"""
        title = (self.topic or {}).get("title") or ""
        if self._topic_title_spoken is not None:
            return self._topic_title_spoken
        if self.lang == "ja" or not title:
            self._topic_title_spoken = title
            return title
        if not re.search(r"[ぁ-んァ-ン一-龥]", title):
            self._topic_title_spoken = title
            return title
        spoken = self._translate_topic_title(title, self.lang)
        self._topic_title_spoken = spoken or ""
        return self._topic_title_spoken

    def _translate_topic_title(self, title: str, lang: str) -> str:
        """en/ko 題材翻訳。key_lane に従い（live→gemini_paid）予約・精算・Notion ログを通す。"""
        name = self._lane_llm_name()
        if not llm_provider.llm_key_present(name):
            return ""
        try:
            dest = "English" if lang == "en" else "Korean"
            res = self._metered_llm_generate(
                "Translate the radio topic title into " + dest + ". Reply with ONLY the translation. No quotes.",
                title[:120],
                max_tokens=48,
                json_mode=False,
                provider=name,
                est_tokens=120,
            )
            if not res:
                return ""
            out = ((res or {}).get("text") or "").strip()
            # かぎ括弧・引用符は両側とも除去（「…」의… のように閉じ側が文中に残る問題）
            out = re.sub(r"[「」『』\"'“”]+", "", out)
            out = out.strip()
            if re.search(r"[ぁ-んァ-ン一-龥]", out):
                return ""
            return out[:80]
        except llm_provider.LLMUnavailable:
            return ""
        except Exception:
            return ""

    def _first_question_pack(self) -> dict:
        self.opening_stage = "done"
        topic = dict(self.topic or {})
        spoken = self._spoken_topic_title()
        if self.lang != "ja":
            if spoken:
                topic = dict(topic, title=spoken)
            elif lottery_topics.topic_is_real(topic):
                text = lottery_topics.topic_open_lines_no_title(self.lang, self.guest_name or "")
                ai = dict(self.last_ai or {}, state="first_question", provider=self._llm_name)
                pack = self._build_pack(
                    text, phase="invite", invite=True, ai=ai,
                    summary_update=("guest:" + (self.guest_name or "anon"))[:200], commit=True,
                )
                pack["opening_stage"] = self.opening_stage
                pack["guest_name"] = self.guest_name
                return pack
        text = lottery_topics.name_ack(self.lang, self.guest_name or "", topic)
        ai = dict(self.last_ai or {}, state="first_question", provider=self._llm_name)
        pack = self._build_pack(
            text, phase="invite", invite=True, ai=ai,
            summary_update=("guest:" + (self.guest_name or "anon"))[:200], commit=True,
        )
        pack["opening_stage"] = self.opening_stage
        pack["guest_name"] = self.guest_name
        # 文単位で読めるよう speech イベントを分割（最初の音を早く）
        speeches = [s.strip() for s in re.split(r"(?<=[。．.!?！？])\s*", text) if s and s.strip()]
        if len(speeches) > 1:
            pack["events"] = [
                e for e in (pack.get("events") or []) if e.get("kind") != "speech"
            ] + [self._attach_aida({"kind": "speech", "text": s, "lang": self.lang}) for s in speeches]
        return pack

    def _invite_nudge_pack(self) -> dict:
        self.invite_nudge_count = max(self.invite_nudge_count, 1)
        text = lottery_topics.invite_nudge(self.lang, used=self._nudge_lines_used)
        if text not in self._nudge_lines_used:
            self._nudge_lines_used.append(text)
        ai = dict(self.last_ai or {}, state="invite_nudge", provider=self._llm_name)
        pack = self._build_pack(
            text, phase="invite", invite=True, ai=ai,
            summary_update=self.summary or "invite_nudge", commit=True,
        )
        pack["invite_nudge"] = True
        pack["keep_waiting"] = True
        pack["guest_name"] = self.guest_name
        return pack

    def _keep_waiting_pack(self) -> dict:
        """沈黙継続：ゲストの代わりに答えず、待ち続けるだけ。"""
        ai = dict(self.last_ai or {}, state="keep_waiting", provider=self._llm_name)
        pack = {
            "kind": "chunk",
            "text": "",
            "events": [],
            "phase": self.phase if self.phase in ("invite", "react", "opening") else "invite",
            "invite": True,
            "awaiting_guest": True,
            "awaiting_listener": True,
            "keep_waiting": True,
            "wait_sec": DEFAULT_INVITE_WAIT_SEC,
            "lang": self.lang,
            "stt_lang": STT_LANG[self.lang],
            "chunk_index": self.chunk_index,
            "calls": self.calls,
            "max_calls": self.max_calls,
            "topic": {"id": self.topic.get("id"), "title": self.topic.get("title")},
            "ai": ai,
            "done": False,
            "summary": self.summary or "keep_waiting",
            "mode": "freetalk",
            "guest_name": self.guest_name,
            "opening_stage": self.opening_stage,
            "invite_nudge": False,
            "host_questions_asked": list(self.host_questions),
            "ai_sfx": None,
            **self._timing_fields(),
        }
        self.awaiting_guest = True
        return pack

    def _recent_host_speeches(self) -> list[str]:
        return speech_echo.recent_host_texts(self.turns, limit=speech_echo.ECHO_COMPARE_LIMIT)

    def _listener_is_host_echo(self, text: str) -> bool:
        """認識文が直近ホスト発話の部分／語幹と重なればエコー（ゲストターンにしない）。"""
        raw = (text or "").strip()
        if not raw:
            return False
        hosts = self._recent_host_speeches()
        if not hosts:
            return False
        return speech_echo.is_echo(raw, hosts[0], hosts[1:])

    def _pack_echo_ignored(self, heard: str) -> dict:
        """エコー拒否：履歴に listener を残さず、招待待ちのまま。"""
        ai = dict(self.last_ai or {}, state="echo_ignored", provider=self._llm_name)
        return {
            "kind": "chunk",
            "text": "",
            "events": [],
            "phase": self.phase or "invite",
            "invite": True,
            "awaiting_guest": True,
            "awaiting_listener": True,
            "keep_waiting": True,
            "wait_sec": DEFAULT_INVITE_WAIT_SEC,
            "lang": self.lang,
            "stt_lang": STT_LANG[self.lang],
            "chunk_index": self.chunk_index,
            "calls": self.calls,
            "max_calls": self.max_calls,
            "topic": {"id": self.topic.get("id"), "title": self.topic.get("title")},
            "ai": ai,
            "done": False,
            "summary": self.summary,
            "mode": "freetalk",
            "guest_name": self.guest_name,
            "opening_stage": self.opening_stage,
            "echo_ignored": True,
            "echo_heard": (heard or "")[:80],
            "host_questions_asked": list(self.host_questions),
            **self._timing_fields(),
        }

    def _try_hum_pack(self) -> dict | None:
        """促しのあとも沈黙 → 鼻歌1本。話題は変えず待ち続ける。"""
        decision = self.hum.decide(
            show_elapsed_sec=self.elapsed_sec(),
            opening_stage=self.opening_stage,
            phase=self.phase,
            guest_text=self._last_listener(),
            host_text="",
            sfx_busy=False,
        )
        self._last_hum_decision = decision
        if not decision.get("played"):
            return None
        ai = dict(self.last_ai or {}, state="hum", provider=self._llm_name)
        events = [{
            "kind": "hum",
            "url": decision["url"],
            "clip_id": decision["clip_id"],
            "role": "host_hum",
            "sfx_id": f"hum{decision['clip_id']}",
        }]
        pack = {
            "kind": "chunk",
            "text": "",
            "events": events,
            "phase": "invite",
            "invite": True,
            "awaiting_listener": True,
            "wait_sec": DEFAULT_INVITE_WAIT_SEC,
            "lang": self.lang,
            "stt_lang": STT_LANG[self.lang],
            "chunk_index": self.chunk_index + 1,
            "calls": self.calls,
            "max_calls": self.max_calls,
            "topic": {"id": self.topic.get("id"), "title": self.topic.get("title")},
            "ai": ai,
            "done": False,
            "summary": self.summary or "hum",
            "mode": "freetalk",
            "guest_name": self.guest_name,
            "opening_stage": self.opening_stage,
            "invite_nudge": False,
            "hum": decision,
            "keep_waiting": True,
            "host_questions_asked": list(self.host_questions),
            "ai_sfx": None,
            "measurement": {
                "label": "計測",
                "hum": decision,
                "reply_text": "",
            },
            **self._timing_fields(),
        }
        return self._commit_pack(pack)

    # ---- public ----
    def start(self) -> dict:
        """全モード共通：ジングル＋あいさつ＋第一質問のラジオ開口（タイトルコールなし）。

        呼び方・名乗りは聞かない。冒頭くじは話題ボックス抽選のON/OFFのみ。
        """
        self.started_at = self.clock()
        if self.lottery_enabled:
            # くじ前は話題を深掘りしない（プレースホルダ）。選ばれた話題は抽選後に差し替え。
            if not (self.topic and self.topic.get("source") == "builtin_lottery"):
                self.topic = {
                    "id": "warmup",
                    "title": {"ja": "雑談", "en": "Small talk", "ko": "잡담"}.get(self.lang, "雑談"),
                    "summary": "",
                    "viewpoints": [], "questions": [], "tags": ["warmup"], "neta": [],
                    "source": "warmup",
                }
        self.opening_stage = "done"
        self.name_state = "unasked"
        self._name_candidate = None
        # live で有料不可なら開始時点で穏やかに締める（無料キーへは落とさない）
        if self.key_lane == "live":
            import usage as usage_mod
            self._apply_llm_mode()
            paid_ok = (
                self._llm_is_paid
                and llm_provider.llm_key_present(self._llm_name)
                and usage_mod.can_use_llm(True, self._llm_name)[0]
            )
            if not paid_ok and not self.wrap_requested:
                self._soft_close_show("paid_exhausted")
        return self._opening_radio_pack()

    def _state_snapshot(self) -> dict:
        """キャンセル時に戻す非ターン状態。"""
        return {
            "guest_name": self.guest_name,
            "opening_stage": self.opening_stage,
            "phase": self.phase,
            "host_questions": list(self.host_questions or []),
        }

    def _restore_state_snapshot(self, snap: dict | None) -> None:
        if not isinstance(snap, dict):
            return
        if "guest_name" in snap:
            self.guest_name = snap.get("guest_name")
        if snap.get("opening_stage") is not None:
            self.opening_stage = snap["opening_stage"]
        if snap.get("phase") is not None:
            self.phase = snap["phase"]
        hq = snap.get("host_questions")
        if isinstance(hq, list):
            self.host_questions = list(hq)

    def _drop_turns_for_utterance(self, utterance_id: str | None) -> None:
        """キャンセルされた guest+host ターンを履歴から外し、名前・phase・質問記録も戻す。"""
        uid = (utterance_id or "").strip()
        if not uid:
            return
        restore_snap = None
        # 末尾から utterance_id 一致の listener と、その直後の host を除去
        i = len(self.turns) - 1
        while i >= 0:
            t = self.turns[i]
            if t.get("role") == "host" and t.get("utterance_id") == uid:
                self.turns.pop(i)
                i -= 1
                continue
            if t.get("role") == "listener" and t.get("utterance_id") == uid:
                restore_snap = t.get("_state_before")
                self.turns.pop(i)
                break
            # 末尾が別ホストなら1つ戻って listener を探す
            if t.get("role") == "host" and not t.get("utterance_id"):
                i -= 1
                continue
            break
        self._utterance_ids.discard(uid)
        if self._last_utterance_id == uid:
            self._last_utterance_id = None
        if restore_snap is not None:
            self._restore_state_snapshot(restore_snap)

    def next_chunk(
        self,
        listener: str | None = None,
        *,
        silence: bool = False,
        force_phase: str | None = None,
        lang: str | None = None,
        utterance_id: str | None = None,
        supersedes: str | None = None,
    ) -> dict:
        if self.done:
            return self._pack_done()
        if self.started_at is None:
            self.started_at = self.clock()

        if lang in LANGS and lang != self.lang:
            self.prefetched = None
            note = self._lang_switch_note(lang)
            self.lang = lang
            if note:
                self.turns.append({"role": "host", "text": note, "phase": "react"})
                self._remember_host_questions(note)

        # クライアントが仮返答をキャンセルして結合再送する場合
        if supersedes:
            self._drop_turns_for_utterance(str(supersedes))

        listener = (listener or "").strip()[:500]
        uid = (utterance_id or "").strip() or None
        just_heard = False
        if listener:
            # ホスト自身の TTS／部分フレーズはゲストターンにしない（バブル無しの捏造も防ぐ）
            if self._listener_is_host_echo(listener):
                return self._pack_echo_ignored(listener)
            # 促し回数はゲスト発話でリセット（文面は _nudge_lines_used で重複回避）
            self.invite_nudge_count = 0
            self._pending_llm_retry = False
            self._llm_wait_streak = 0
            fp = re.sub(r"\s+", " ", listener)
            now = float(self.clock())
            # utterance_id があればそれで重複判定（同じ短い答えを別質問へは通す）
            if uid and uid == self._last_utterance_id and uid in self._utterance_ids:
                just_heard = True
                force_phase = "react"
            elif (
                not uid
                and self.turns
                and self.turns[-1].get("role") == "listener"
                and re.sub(r"\s+", " ", str(self.turns[-1].get("text") or "")) == fp
                and (now - float(getattr(self, "_last_listener_at", 0) or 0)) <= 2.5
            ):
                # 後方互換: id 無しの真の再送だけ落とす
                just_heard = True
                force_phase = "react"
            else:
                # 先読みはリスナー入力より前の文脈で作られているので必ず破棄
                self.prefetched = None
                detected = detect_lang(listener)
                if detected and detected != self.lang and detected in LANGS:
                    note = self._lang_switch_note(detected)
                    self.lang = detected
                    if note:
                        self.turns.append({"role": "host", "text": note, "phase": "react"})
                        self._remember_host_questions(note)
                self._note_guest_corrections(listener)
                turn = {
                    "role": "listener",
                    "text": listener,
                    "_state_before": self._state_snapshot(),
                }
                if uid:
                    turn["utterance_id"] = uid
                    self._utterance_ids.add(uid)
                    self._last_utterance_id = uid
                self.turns.append(turn)
                self._last_listener_fingerprint = fp
                self._last_listener_at = now
                force_phase = force_phase or "react"
                just_heard = True

        # 名乗り待ちは廃止。開口は start 時点で done。
        if self.opening_stage == "await_name":
            self.opening_stage = "done"

        # ゲストが自発的に名乗ったときだけ採用（聞き直し・依頼はしない）
        if just_heard and self.opening_stage == "done" and self._name_is_unset():
            late = self._try_late_name(self._last_listener())
            if late:
                self.confirm_guest_name(late)

        wm_early = self.wrap_mode(just_heard_listener=just_heard)

        # LLM 失敗後: クールダウンが明けたら保留中のゲスト返答で1回だけ再試行
        if (
            self._pending_llm_retry
            and not just_heard
            and not self.wrap_requested
            and self.clock() >= getattr(self, "_cooldown_until", 0)
        ):
            retry_phase = getattr(self, "_pending_retry_phase", None) or "react"
            chunk, ai = self._generate(phase=retry_phase, wrap_mode=wm_early)
            if ai.get("state") == "ok":
                self._pending_llm_retry = False
                self._llm_wait_streak = 0
                return self._emit_host(
                    chunk["text"], phase=chunk.get("phase") or retry_phase,
                    invite=bool(chunk.get("invite")), from_llm=True,
                    reason="", summary_update=chunk.get("summary_update") or "",
                    sfx=chunk.get("sfx"), sfx_reason=chunk.get("sfx_reason"),
                    from_guest=False,
                )
            # 再試行も失敗 → 定型再開（state は ok 以外）
            self._pending_llm_retry = False
            self._llm_wait_streak = 0
            resume = {
                "text": self._resume_after_llm_fail_line(),
                "phase": "invite",
                "invite": True,
                "summary_update": self.summary or "resume_after_wait",
                "sfx": "none",
                "sfx_reason": ai.get("reason") or "retry_failed",
            }
            self.last_ai = {
                **(self.last_ai or {}),
                "state": "llm_retry_template",
                "reason": ai.get("reason") or "retry_failed",
                "provider": self._llm_name,
                "calls": self.calls,
                "max_calls": self.max_calls,
                "label": "AI: 定型再開",
                "paid": self._llm_is_paid,
            }
            return self._emit_host(
                resume["text"], phase="invite", invite=True, from_llm=False,
                reason=resume["sfx_reason"], summary_update=resume["summary_update"],
            )

        # C1: テキストなし・沈黙なしで awaiting 中なら no-op（ホスト単独進行を禁止）
        if not listener and not silence and not just_heard and not self.wrap_requested:
            if self.awaiting_guest and wm_early == "none" and force_phase is None:
                return self._keep_waiting_pack()

        # C1: 沈黙は awaiting_guest に基づく（phase 名に依存しない）
        if silence and not just_heard and self.awaiting_guest and wm_early == "none" and not self.wrap_requested:
            if self.invite_nudge_count == 0:
                return self._invite_nudge_pack()
            hum_pack = self._try_hum_pack()
            if hum_pack:
                return hum_pack
            return self._keep_waiting_pack()

        # 呼び出し上限は安全網のみ（通常の10分枠では到達しにくい）
        if self.calls >= self.max_calls:
            text = self._safety_closing()
            self.phase = "closing"
            return self._emit_host(text, phase="closing", invite=False, from_llm=False, reason="cap")

        wm = self.wrap_mode(just_heard_listener=just_heard)
        if just_heard:
            force_phase = "react"

        # C7: wrap 要求中はドリフトを挟まず closing（直後のゲスト返事だけ react 1回）
        if self.wrap_requested and not just_heard:
            force_phase = "closing"
        elif wm == "soft" and not just_heard and force_phase != "react":
            force_phase = "closing"
        elif wm == "firm" and not just_heard:
            force_phase = "closing"

        # C2: プリフェッチは使わない

        # おみくじ：約10秒前に予告 → 時間到来で抽選（締め誘導中は後回し）
        if wm != "firm" and force_phase != "closing" and not self.wrap_requested:
            if self._lottery_warn_ready():
                return self._lottery_warn_pack()
            if self._lottery_draw_ready():
                return self._lottery_draw_pack()

        phase = force_phase or self._suggest_phase(wm)
        if phase == "closing" or (wm == "firm" and phase != "react" and not just_heard):
            phase = "closing"
        # 締め: 発話なし／否定・短答のみ → 定型（LLM なし・R10 許容）
        if phase == "closing" and (
            not self._full_guest_utterances() or self._guest_only_short_or_negation()
        ):
            return self._emit_host(
                self._soft_closing(), phase="closing", invite=False, from_llm=False,
                reason="closing_short_only", summary_update=self.summary or "closing",
            )
        if phase == "closing":
            # ちょうど1回だけ LLM 生成。不合格／日本語かな漏れなら定型（再生成しない）
            chunk, ai = self._generate(phase="closing", wrap_mode=wm)
            text = chunk.get("text") or ""
            if self.lang in ("en", "ko") and self.contains_japanese_kana(text):
                return self._emit_host(
                    self._lang_safe_fallback_line(phase="closing"),
                    phase="closing", invite=False, from_llm=False,
                    reason="closing_lang_lock", summary_update=self.summary or "closing",
                )
            verified, ok = self._verify_or_replace_closing(text, allow_template=False)
            if ok and verified:
                if self.lang in ("en", "ko") and self.contains_japanese_kana(verified):
                    return self._emit_host(
                        self._lang_safe_fallback_line(phase="closing"),
                        phase="closing", invite=False, from_llm=False,
                        reason="closing_lang_lock", summary_update=self.summary or "closing",
                    )
                return self._emit_host(
                    verified, phase="closing", invite=False,
                    from_llm=ai.get("state") == "ok",
                    reason=ai.get("reason") or "", summary_update=chunk.get("summary_update") or "",
                    sfx=chunk.get("sfx"), sfx_reason=chunk.get("sfx_reason"),
                    from_guest=False,
                )
            return self._emit_host(
                self._soft_closing(), phase="closing", invite=False, from_llm=False,
                reason="closing_template", summary_update=self.summary or "closing",
            )
        chunk, ai = self._generate(phase=phase, wrap_mode=wm)
        return self._emit_host(
            chunk["text"], phase=chunk.get("phase") or phase,
            invite=bool(chunk.get("invite")), from_llm=ai.get("state") == "ok",
            reason=ai.get("reason") or "", summary_update=chunk.get("summary_update") or "",
            sfx=chunk.get("sfx"), sfx_reason=chunk.get("sfx_reason"),
            from_guest=just_heard,
        )

    def prepare_prefetch(self) -> dict | None:
        """C2: 同期プリフェッチ廃止。互換のため no-op。"""
        self.prefetched = None
        return {"ok": False, "disabled": True}

    def take_prefetch(self) -> dict | None:
        """C2: プリフェッチは使わない。"""
        self.prefetched = None
        return None

    # ---- generation ----
    def _request_chunk(self, user: str, phase: str) -> tuple[dict, dict]:
        # Resolve again after any provider switch, including retries.
        provider, client = self._llm_name, self._client
        allowed = provider in self.allowed_providers and client.name == provider
        rules = self.rules if allowed else ()
        system, count = compose(SYSTEM_PROMPT, rules, self.lang, phase)
        if count and phase == "opening" and any(
                r.lang == self.lang and r.scope == "導入" for r in rules):
            payload = json.loads(user)
            payload.pop("opening_hint", None)
            payload.pop("reply_pattern", None)
            user = json.dumps(payload, ensure_ascii=False)
        info = {} if self.rule_status == "off" else {
            "harness": self.rule_status if allowed else "excluded", "rule_count": count}
        return client.generate(system, user, max_tokens=420, json_mode=True), info

    def _generate(self, phase: str, wrap_mode: str = "none", commit: bool = True) -> tuple[dict, dict]:
        # 呼び出し枠は生成のたびに消費（prefetch も含む）。commit は turns への反映だけ。
        import usage as usage_mod
        # 生成直前にもう一度モード解決（キャップ／枯渇）
        self._apply_llm_mode()
        label_base = llm_provider.BADGE_NAMES.get(self._llm_name, self._llm_name)

        if self._llm_name == "mock" or self._client is None or not getattr(self._client, "key_present", False):
            chunk = self._mock_chunk(phase, wrap_mode=wrap_mode)
            self.calls += 1
            ai = {"provider": "mock", "state": "idle", "calls": self.calls, "max_calls": self.max_calls,
                  "label": "AI: モック", "reason": self.paid_notice or "", "paid": self.paid}
            self.last_ai = ai
            return chunk, ai

        if self.clock() < self._cooldown_until:
            # 混雑時: awaiting を維持した待ち一言（クールダウン明けに保留答えで再試行）
            chunk = self._wait_or_resume_chunk(reason="cooldown", phase=phase)
            state = "llm_retry"
            ai = {"provider": self._llm_name, "state": state, "reason": "cooldown",
                  "calls": self.calls, "max_calls": self.max_calls,
                  "label": "AI: 待ち（混雑）" if state == "llm_retry" else "AI: 再開",
                  "paid": self.paid}
            self.last_ai = ai
            return chunk, ai

        last_listener = self._last_listener()
        asked = list(self.host_questions)
        user = json.dumps({
            "lang": self.lang,
            "phase_hint": phase,
            "wrap_hint": wrap_mode,  # none | soft | firm
            "wrap_requested": self.wrap_requested,
            "elapsed_sec": round(self.elapsed_sec(), 1),
            "target_sec": self.target_sec,
            "opening_hint": FIXED_OPENING_HINT[self.lang],
            "reply_pattern": "receive one guest word -> one concrete point -> one question; short guest reply => choice or one view + hand back; never meta-narrate their answer; never re-ask; stop after a question (invite=true)",
            "host_questions_asked": asked,
            "host_questions_rule": "Do NOT repeat or rephrase any item in host_questions_asked. Ask a new angle only.",
            "topic": topics.llm_reference(self.topic),
            "summary": self.summary,
            "recent_turns": self.turns[-8:],
            "guest_crumb": self._guest_crumb(),
            "guest_words": self._guest_words(),
            "guest_name": self.guest_name or "",
            "guest_name_rule": (
                "If guest_name is set, address the guest by that name naturally sometimes "
                "(not every turn). Never invent a real name. Host never introduces real names first. "
                "Never say phrases like 本名はいりません / no real names needed."
            ),
            "last_listener": last_listener,
            "short_reply": self._is_short_reply(last_listener),
            "last_host_question": self.last_host_question(),
            "short_reply_to_last_question": self.short_reply_to_last_question(last_listener),
            "short_reply_bind_rule": (
                "If short_reply_to_last_question is true, treat the guest answer as binding to "
                "last_host_question (ack/choice). Do not re-ask that question; advance from it."
            ),
            "receive_phrase": self._receive_phrase(last_listener),
            "name_state": self.name_state,
            "guest_facts": list(self.guest_facts),
            "guest_facts_rule": (
                "Never assert guest_facts with status unconfirmed as fact. "
                "Only confirmed may be treated as known. denied must not be reused as premise."
            ),
            "confirmed_guest_words": list(self._stt_confirmed_terms),
            "rejected_stt_words": list(self._rejected_stt_terms),
            "preferred_guest_words": list(self._preferred_guest_terms),
            "unclear_word_rule": (
                "If a guest content word is odd for the topic or likely misheard, set unclear_word "
                "to the EXACT guest surface and make text a short confirming question quoting it. "
                "Never re-ask about confirmed_guest_words. Never premise rejected_stt_words."
            ),
            "calls_used": self.calls,
            "calls_max": self.max_calls,
            "lottery_stage": self.lottery_stage,
            "sfx_allowlist": list(ai_sfx_mod.ALLOWLIST),
            "sfx_hint": "Return sfx=none unless a clear match. App may still skip playback.",
        }, ensure_ascii=False)
        reserved_yen = 0.0
        try:
            if self.calls >= self.max_calls:
                raise llm_provider.LLMUnavailable("cap")
            # 呼び出し前に推定円を予約（有料のみ）。失敗したら呼び出し中止。
            # 見積: 入力〜600 + 出力〜400 + 思考〜500（Flash-Lite 短返事想定）
            try:
                ok_r, reason_r, reserved_yen = usage_mod.reserve_llm(
                    self._llm_is_paid, self._llm_name, est_tokens=1500,
                )
                if not ok_r:
                    raise llm_provider.LLMUnavailable(reason_r or "monthly_budget")
            except llm_provider.LLMUnavailable:
                raise
            except Exception as ex:
                raise llm_provider.LLMUnavailable("server", f"reserve_failed:{type(ex).__name__}")
            res, style_info = self._request_chunk(user, phase)
            self.calls += 1
            tin = int(res.get("tin") or 0)
            # tout は candidates + thoughts（GeminiClient が合算済み）。無ければ足す。
            thoughts = int(res.get("thoughts_tokens") or 0)
            cand = res.get("candidates_tokens")
            if res.get("tout") is not None:
                tout = int(res.get("tout") or 0)
            elif cand is not None or thoughts:
                tout = int(cand or 0) + thoughts
            else:
                tout = 0
            cached_tin = int(res.get("cached_tin") or 0)
            tokens = tin + tout
            try:
                usage_mod.settle_llm(
                    self._llm_is_paid, self._llm_name,
                    reserved_yen=reserved_yen, tin=tin, tout=tout, tokens=tokens,
                    cached_tin=cached_tin, failed=False,
                )
                reserved_yen = 0.0
            except Exception:
                try:
                    usage_mod.record_llm(
                        self._llm_is_paid, self._llm_name, tokens,
                        tin=tin, tout=tout, cached_tin=cached_tin,
                    )
                except Exception:
                    pass
            try:
                import usage_log as _ulog
                if self.session_id:
                    _ulog.note_llm(
                        self.session_id,
                        paid=self._llm_is_paid,
                        provider=self._llm_name,
                        tokens=tokens,
                        model=str(res.get("model") or ""),
                        tin=res.get("tin"),
                        tout=tout,
                        thoughts=res.get("thoughts_tokens"),
                        candidates=res.get("candidates_tokens"),
                        fallback=False,
                        usage_kind=str(res.get("usage_kind") or "measured"),
                    )
            except Exception:
                pass
            self._llm_fail_streak = 0
            self._server_retry_used = 0
            self._pending_llm_retry = False
            self._llm_wait_streak = 0
            raw = res.get("text") or ""
            chunk = self._parse_chunk(raw, fallback_phase=phase)
            chunk["text"] = self._clean_speech(chunk["text"])
            if not chunk["text"]:
                raise llm_provider.LLMUnavailable("bad_response", "empty")
            chunk, ai_extra = self._apply_unclear_word_gate(
                chunk, user=user, phase=phase, style_info=style_info, label_base=label_base,
                res=res, paid=self._llm_is_paid,
            )
            # en/ko: 日本語かな漏れ → 予算内なら1回だけ再生成、だめなら純 en/ko 定型
            chunk, lang_extra = self._guard_japanese_leak_in_chunk(
                chunk, user=user, phase=phase, style_info=style_info, label_base=label_base,
            )
            _ = reply_guard  # imported for safety stack / future hooks
            ai = {**style_info, "provider": self._llm_name, "state": "ok", "calls": self.calls, "max_calls": self.max_calls,
                  "label": "AI: " + label_base, "model": res.get("model"),
                  "latency_ms": res.get("latency_ms"), "paid": self._llm_is_paid,
                  "key_lane": self.key_lane, "escalated": False,
                  "llm_regen": int(getattr(self, "llm_regen", 0) or 0)}
            if ai_extra:
                ai.update(ai_extra)
            if lang_extra:
                ai.update(lang_extra)
            self.last_ai = ai
            return chunk, ai
        except llm_provider.LLMUnavailable as e:
            # 予約解放
            if reserved_yen:
                try:
                    usage_mod.settle_llm(
                        self._llm_is_paid, self._llm_name,
                        reserved_yen=reserved_yen, failed=True,
                    )
                except Exception:
                    pass
                reserved_yen = 0.0
            self.calls += 1
            self.note_llm_failure(e.reason)

            # 402 resource_exhausted → 有料リトライせずソフトクローズ
            if e.reason == "resource_exhausted":
                self._soft_close_show("resource_exhausted")
                chunk = {
                    "text": self._soft_closing(),
                    "phase": "closing",
                    "invite": False,
                    "lang": self.lang,
                    "summary_update": self.summary or "closing",
                }
                ai = {"provider": self._llm_name, "state": "fallback", "reason": "resource_exhausted",
                      "calls": self.calls, "max_calls": self.max_calls,
                      "label": "AI: 枠なし（締め）", "paid": self._llm_is_paid,
                      "key_lane": self.key_lane, "wrap_requested": True}
                self.last_ai = ai
                return chunk, ai

            # 429 → 一時待ち（live/dev とも mark_exhausted しない。402/残高枯渇のみ締め）
            if e.reason == "rate_limit":
                self._cooldown_until = self.clock() + llm_provider.COOLDOWN_SEC
                chunk = self._wait_or_resume_chunk(reason="rate_limit", phase=phase)
                ai = {"provider": self._llm_name, "state": "llm_retry", "reason": "rate_limit",
                      "calls": self.calls, "max_calls": self.max_calls,
                      "label": "AI: 待ち（混雑）", "paid": self._llm_is_paid,
                      "key_lane": self.key_lane}
                self.last_ai = ai
                return chunk, ai

            # 5xx → 限定再試行（同じキーレーン・別プロバイダへは行かない）
            if e.reason == "server" and self._server_retry_used < SERVER_RETRY_LIMIT:
                self._server_retry_used += 1
                self.llm_regen += 1
                try:
                    if self._llm_is_paid:
                        usage_mod.record_llm(True, self._llm_name, tokens=0, regen=True)
                except Exception:
                    pass
                try:
                    ok_r, _, reserved_yen = usage_mod.reserve_llm(
                        self._llm_is_paid, self._llm_name, est_tokens=1500,
                    )
                    if not ok_r:
                        raise llm_provider.LLMUnavailable("monthly_budget")
                    res2, style2 = self._request_chunk(user, phase)
                    tin2 = int(res2.get("tin") or 0)
                    thoughts2 = int(res2.get("thoughts_tokens") or 0)
                    cand2 = res2.get("candidates_tokens")
                    if res2.get("tout") is not None:
                        tout2 = int(res2.get("tout") or 0)
                    elif cand2 is not None or thoughts2:
                        tout2 = int(cand2 or 0) + thoughts2
                    else:
                        tout2 = 0
                    cached2 = int(res2.get("cached_tin") or 0)
                    tokens2 = tin2 + tout2
                    usage_mod.settle_llm(
                        self._llm_is_paid, self._llm_name,
                        reserved_yen=reserved_yen, tin=tin2, tout=tout2,
                        tokens=tokens2, cached_tin=cached2, failed=False, regen=False,
                    )
                    reserved_yen = 0.0
                    try:
                        import usage_log as _ulog
                        if self.session_id:
                            _ulog.note_llm(
                                self.session_id,
                                paid=self._llm_is_paid,
                                provider=self._llm_name,
                                tokens=tokens2,
                                model=str(res2.get("model") or ""),
                                tin=res2.get("tin"),
                                tout=tout2,
                                thoughts=res2.get("thoughts_tokens"),
                                candidates=res2.get("candidates_tokens"),
                                fallback=False,
                                usage_kind=str(res2.get("usage_kind") or "measured"),
                            )
                    except Exception:
                        pass
                    raw2 = res2.get("text") or ""
                    chunk2 = self._parse_chunk(raw2, fallback_phase=phase)
                    chunk2["text"] = self._clean_speech(chunk2["text"])
                    if chunk2["text"]:
                        self._pending_llm_retry = False
                        self._llm_wait_streak = 0
                        ai = {**style2, "provider": self._llm_name, "state": "ok", "calls": self.calls,
                              "max_calls": self.max_calls,
                              "label": "AI: " + label_base, "model": res2.get("model"),
                              "latency_ms": res2.get("latency_ms"), "paid": self._llm_is_paid,
                              "retried": True, "key_lane": self.key_lane,
                              "llm_regen": self.llm_regen}
                        self.last_ai = ai
                        return chunk2, ai
                except llm_provider.LLMUnavailable as e2:
                    if reserved_yen:
                        try:
                            usage_mod.settle_llm(
                                self._llm_is_paid, self._llm_name,
                                reserved_yen=reserved_yen, failed=True,
                            )
                        except Exception:
                            pass
                        reserved_yen = 0.0
                    # 5xx 再試行中の 402 / 残高枯渇 → 穏やかな締め
                    if e2.reason == "resource_exhausted":
                        self._soft_close_show("resource_exhausted")
                        chunk = {
                            "text": self._soft_closing(),
                            "phase": "closing",
                            "invite": False,
                            "lang": self.lang,
                            "summary_update": self.summary or "closing",
                        }
                        ai = {"provider": self._llm_name, "state": "fallback",
                              "reason": "resource_exhausted",
                              "calls": self.calls, "max_calls": self.max_calls,
                              "label": "AI: 枠なし（締め）", "paid": self._llm_is_paid,
                              "key_lane": self.key_lane, "wrap_requested": True,
                              "retried": True}
                        self.last_ai = ai
                        return chunk, ai
                # 再試行失敗 → ソフトメッセージ
                chunk = self._wait_or_resume_chunk(reason="server", phase=phase)
                ai = {"provider": self._llm_name, "state": "llm_retry", "reason": "server",
                      "calls": self.calls, "max_calls": self.max_calls,
                      "label": "AI: 待ち（通信エラー）", "paid": self._llm_is_paid,
                      "key_lane": self.key_lane}
                self.last_ai = ai
                return chunk, ai

            # 有料枯渇時は通知のみ（キーレーンは維持・ミッド昇格なし）
            if self._llm_is_paid and e.reason in ("daily_cap", "monthly_budget", "quota", "auth"):
                self._notice("paid_exhausted")

            # 無料キーのみ: クールダウン外ならその場で1回バックオフ再試行（昇格なし）
            if (
                not self._llm_is_paid
                and self._llm_name == "gemini"
                and self.clock() >= self._cooldown_until
                and e.reason not in ("cap", "resource_exhausted", "rate_limit")
            ):
                try:
                    res2, style2 = self._request_chunk(user, phase)
                    raw2 = res2.get("text") or ""
                    chunk2 = self._parse_chunk(raw2, fallback_phase=phase)
                    chunk2["text"] = self._clean_speech(chunk2["text"])
                    if chunk2["text"]:
                        self._pending_llm_retry = False
                        self._llm_wait_streak = 0
                        self.llm_regen += 1
                        ai = {**style2, "provider": self._llm_name, "state": "ok", "calls": self.calls,
                              "max_calls": self.max_calls,
                              "label": "AI: " + label_base, "model": res2.get("model"),
                              "latency_ms": res2.get("latency_ms"), "paid": False,
                              "retried": True, "key_lane": self.key_lane,
                              "llm_regen": self.llm_regen}
                        self.last_ai = ai
                        return chunk2, ai
                except llm_provider.LLMUnavailable:
                    pass
            # 失敗時は awaiting 維持の待ち／定型再開（止まらない）
            if self._llm_name == "mock":
                chunk = self._mock_chunk(phase, wrap_mode=wrap_mode)
                state = "fallback"
                label = "AI: モック"
            else:
                chunk = self._wait_or_resume_chunk(reason=e.reason, phase=phase)
                state = "llm_retry"
                label = "AI: 待ち（%s）" % llm_provider.FALLBACK_NOTE.get(e.reason, e.reason)
            ai = {"provider": self._llm_name, "state": state, "reason": e.reason,
                  "calls": self.calls, "max_calls": self.max_calls,
                  "label": label, "paid": self._llm_is_paid, "key_lane": self.key_lane}
            self.last_ai = ai
            return chunk, ai

    def _parse_chunk(self, raw: str, fallback_phase: str) -> dict:
        try:
            j = json.loads((raw or "").strip())
        except ValueError:
            # try extract JSON object
            m = re.search(r"\{.*\}", raw or "", re.S)
            if not m:
                # C4/R13: 生テキスト・JSON断片を読み上げない
                return self._wait_or_resume_chunk(reason="bad_json", phase=fallback_phase)
            try:
                j = json.loads(m.group(0))
            except ValueError:
                return self._wait_or_resume_chunk(reason="bad_json", phase=fallback_phase)
        text = self._clean_speech(str(j.get("text") or ""))
        phase = j.get("phase") if j.get("phase") in PHASES else fallback_phase
        invite = bool(j.get("invite")) if "invite" in j else phase in ("invite", "opening")
        if phase == "opening":
            invite = True
        summary = str(j.get("summary_update") or self.summary)[:240]
        lang = j.get("lang") if j.get("lang") in LANGS else self.lang
        if lang != self.lang:
            # model asked to switch
            self.lang = lang
        # 題名のネスト引用を避ける（フォールバック整形）
        title = str(self.topic.get("title") or "").strip()
        if title and title in text and self.lottery_stage != "drawn":
            plain = self._theme_plain()
            text = text.replace(f"「「{title}」", plain).replace(f"「{title}」", plain).replace(title, plain)
            text = self._clean_speech(text)
        sfx = ai_sfx_mod.normalize_tag(j.get("sfx"))
        sfx_reason = str(j.get("sfx_reason") or "").strip()[:120]
        unclear = j.get("unclear_word")
        if unclear is None or unclear is False:
            unclear_word = None
        else:
            unclear_word = str(unclear).strip() or None
            if unclear_word and unclear_word.lower() in ("null", "none", ""):
                unclear_word = None
        return {
            "text": text, "phase": phase, "invite": invite, "summary_update": summary,
            "sfx": sfx, "sfx_reason": sfx_reason, "unclear_word": unclear_word,
        }

    def _clean_speech(self, text: str) -> str:
        t = re.sub(r"[\r\n]+", " ", text or "")
        t = t.replace("**", "").replace("（間）", "、").strip()
        t = re.sub(r"^\s*[-*•]\s*", "", t)
        t = re.sub(r"\s+", " ", t).strip().strip("\"'")
        # drop emoji
        t = re.sub(r"[\U0001F300-\U0001FAFF]", "", t)
        # 読み上げ用：teatender → 言語ごとの読み（TTS 側でも再正規化する）
        try:
            import voice as voice_mod
            t = voice_mod.normalize_spoken_show_name(t, self.lang)
        except Exception:
            if self.lang == "en":
                t = re.sub(r"tea\s*tender", "Tea Tender", t, flags=re.I)
            elif self.lang == "ko":
                t = re.sub(r"tea\s*tender", "티텐더", t, flags=re.I)
            else:
                t = re.sub(r"tea\s*tender", "ティーテンダー", t, flags=re.I)
        return t[:800]

    def _theme_plain(self) -> str:
        """題名をそのまま読まず、summary / viewpoints から平易な一文を取る。"""
        summary = str(self.topic.get("summary") or "").strip()
        if summary:
            for sep in ("。", "．", ".", "！", "？", "!", "?"):
                if sep in summary:
                    summary = summary.split(sep, 1)[0].strip()
                    break
            summary = summary.replace("「", "").replace("」", "").replace('"', "").strip()
            if summary:
                base = summary[:120]
            else:
                base = ""
        else:
            base = ""
        if not base:
            views = self.topic.get("viewpoints") or []
            if views:
                v = str(views[0]).replace("「", "").replace("」", "").strip()
                if v:
                    base = v[:120]
        if not base:
            title = str(self.topic.get("title") or "").replace("「", "").replace("」", "").strip()
            base = title[:80] or "きょうの小さな話題"
        # モック／非JAでは日本語の題文を読み上げない（実LLMはプロンプトで翻訳）
        if self.lang == "en":
            return "that everyday moment tied to today's theme"
        if self.lang == "ko":
            return "오늘 주제와 맞닿은 작은 일상"
        return base

    def _full_guest_utterances(self) -> list[str]:
        """エコー拒否されず履歴に残ったゲスト発話（全文）。"""
        out: list[str] = []
        for t in self.turns:
            if t.get("role") != "listener":
                continue
            s = str(t.get("text") or "").strip()
            if s:
                out.append(s)
        return out

    def _is_backchannel_utterance(self, u: str) -> bool:
        compact = re.sub(r"[\s。．！？!?、,「」\"'“”]+", "", (u or "").strip()).lower()
        if not compact:
            return True
        if speech_echo.is_short_keep_answer(u):
            return True
        extras = {
            "あります", "ありますよ", "そうです", "そうだね", "そうですね", "なるほど",
            "わかりました", "分かりました", "わかった", "分かった",
            "same", "different", "right", "true", "maybe",
            "있어요", "없어요", "그래요", "그래", "알겠어요", "알겠습니다",
        }
        return compact in extras

    def _looks_like_host_leak_quote(self, q: str) -> bool:
        """ゲスト発話より前のホスト文にだけ照合（後続のオウム返しで落とさない）。"""
        qn = (q or "").strip()
        if not qn:
            return False
        prior_hosts: list[str] = []
        for t in self.turns:
            role = t.get("role")
            text = str(t.get("text") or "").strip()
            if role == "host" and text:
                prior_hosts.append(text)
            elif role == "listener" and text == qn:
                break
        if not prior_hosts:
            return False
        return speech_echo.is_echo(qn, prior_hosts[-1], prior_hosts[-4:])

    def _is_quoteable_guest_utterance(self, u: str) -> bool:
        s = (u or "").strip()
        if not s or len(s) > 80:
            return False
        if self._is_backchannel_utterance(s):
            return False
        if self._is_negation_utterance(s):
            return False
        if s in self._unclear_flagged_utterances:
            return False
        # 未確認の誤認識語を含む発話は締めに使わない（対応する訂正語があれば OK）
        for bad, good in self._stt_corrections.items():
            if bad and bad in s and not (good and good in s):
                return False
        if self._stt_pending_confirm and self._stt_pending_confirm in s:
            if self._stt_pending_confirm not in self._stt_confirmed_terms:
                return False
        if self._quote_looks_truncated(s):
            return False
        if self._looks_like_host_leak_quote(s):
            return False
        # 名乗りだけの短い名は締め引用に使わない
        gname = (self.guest_name or "").strip()
        if gname and re.sub(r"[\s　。．.!！?？]+", "", s) == gname:
            return False
        if len(re.sub(r"[\s　]", "", s)) < 3:
            return False
        return True

    def _best_guest_crumb(self) -> str:
        """引用に足る、いちばん内容のあるゲスト全文。無ければ空。"""
        scored: list[tuple[int, int, str]] = []
        for i, u in enumerate(self._full_guest_utterances()):
            if not self._is_quoteable_guest_utterance(u):
                continue
            compact = re.sub(r"[\s　。．！？!?、,]+", "", u)
            # 長いほど・内容語が多いほど優先（同点なら新しい方）
            score = len(compact) + (2 if re.search(r"[一-龥A-Za-z가-힣]{2,}", u) else 0)
            scored.append((score, i, u))
        if not scored:
            return ""
        scored.sort(key=lambda x: (x[0], x[1]))
        return scored[-1][2]

    def _quote_looks_truncated(self, q: str) -> bool:
        s = (q or "").strip()
        if len(s) < 2:
            return True
        if re.search(r"\b(from|to|the|a|an|and|or|of|in|on|at|with|for)\.?$", s, re.I):
            return True
        if re.search(r"[のはがをにでとへや]$", s) and len(re.sub(r"[\s　]", "", s)) <= 10:
            return True
        if s.endswith(("っ", "ょ", "ゅ", "ャ", "ュ", "ョ")):
            return True
        return False

    def _is_negation_utterance(self, u: str) -> bool:
        return bool(lottery_topics.NAME_NEGATION_RE.search(u or ""))

    def _guest_only_short_or_negation(self) -> bool:
        """内容のあるゲスト発話がなく、否定・短答・名乗りだけなら True。"""
        gname = (self.guest_name or "").strip()
        for u in self._full_guest_utterances():
            s = (u or "").strip()
            if not s:
                continue
            if self._is_backchannel_utterance(s) or self._is_short_reply(s) or self._is_negation_utterance(s):
                continue
            compact = re.sub(r"[\s　。．.!！?？]+", "", s)
            if gname and compact == gname:
                continue
            if gname and compact in (gname + "です", gname + "です", gname + "이에요", gname + "예요"):
                continue
            if re.match(
                rf"^(call\s+me\s+{re.escape(gname)}|i'?m\s+{re.escape(gname)}|my\s+name\s+is\s+{re.escape(gname)})$",
                s, re.I,
            ) if gname else False:
                continue
            if self._is_quoteable_guest_utterance(s):
                return False
            # 名乗りパターンなど引用不可でも内容なら False にしない（短答扱い継続）
        return True

    def _neutral_closing(self) -> str:
        """時間への中立なお礼のみ（中身の創作なし）。"""
        if self.lang == "en":
            return "Thanks for your time today. That's all for now. Take care."
        if self.lang == "ko":
            return "오늘 시간 내 줘서 고마워. 여기서 마칠게."
        return "きょうはお時間くれてありがとう。ここまでにするね。"

    def _norm_closing_token(self, s: str) -> str:
        """大小・かな正規化（簡易）。"""
        t = (s or "").strip().lower()
        t = re.sub(r"[\s　「」『』\"'“”]+", "", t)
        # カタカナ→ひらがな
        out = []
        for ch in t:
            o = ord(ch)
            if 0x30A1 <= o <= 0x30F6:
                out.append(chr(o - 0x60))
            else:
                out.append(ch)
        return "".join(out)

    def _show_name_tokens(self) -> set[str]:
        """番組名（全言語）を正規化して許可。"""
        names = {
            "teatender", "tea tender", "ティーテンダー", "てぃーてんだー",
            "티텐더", "티텐다",
        }
        return {self._norm_closing_token(n) for n in names if n}

    def _closing_ordinary_ok(self, token: str) -> bool:
        """挨拶・感謝・time/talk/today・番組名／話題題／ゲスト名・ありふれた締め語は許可。"""
        t = self._norm_closing_token(token)
        if not t:
            return True
        # 番組名（Tea Tender / ティーテンダー / 티텐더）
        for sn in self._show_name_tokens():
            if sn and (t == sn or sn in t or t in sn):
                return True
        # ゲスト自身の呼び名
        gname = self._norm_closing_token(self.guest_name or "")
        if gname and (t == gname or gname in t or t in gname):
            return True
        allow = {
            # JA
            "きょう", "今日", "ここ", "まで", "ありがとう", "ありがと", "聞いて", "聞い", "時間", "お時間",
            "話", "話題", "番組", "ラジオ", "今日は", "きょうは", "それでは", "じゃあ", "また",
            "うれしい", "嬉しい", "印象", "残り", "残っ", "おしま", "しまし", "いただき", "頂け",
            "過ごせ", "過ご", "楽しい", "よかっ", "よか", "ティーテンダー", "てぃーてんだー",
            # EN（短い機能語の部分一致はしない）
            "today", "thanks", "thank", "thankyou", "listening", "care", "time", "talk", "talking",
            "show", "all", "for", "now", "here", "session", "goodbye", "bye", "take", "thats",
            "that", "this", "with", "from", "have", "been", "really", "glad", "nice", "great",
            "appreciate", "joining", "join", "again", "soon", "leave", "there", "sharing", "share",
            "wrap", "ill", "its", "well", "just", "your", "you", "me", "my", "our", "we",
            "will", "would", "about", "and", "the", "are", "was", "were", "good", "day",
            "evening", "morning", "night", "see", "later", "until", "next", "come",
            "coming", "back", "heard", "hearing", "said", "saying", "words", "story", "stories",
            "teatender", "tea", "tender",
            # KO
            "오늘", "여기", "고마", "감사", "들어", "줘서", "시간", "마칠", "마무리", "이야기",
            "화제", "방송", "그럼", "이만", "들을", "함께", "나눈", "대화", "티텐더",
        }
        if t in allow:
            return True
        # 英語の超短機能語
        if re.fullmatch(r"[a-z']{1,3}", t):
            return True
        has_cjk = bool(re.search(r"[ぁ-んァ-ン一-龥가-힣]", t))
        if has_cjk:
            # JA/KO: 語幹の包含（ありがとう／고마워요）
            if any(a in t or t in a for a in allow if len(a) >= 2):
                return True
        else:
            # EN: 完全一致か、3文字以上の allow が接頭（thank→thanks）
            if any(t == a or (len(a) >= 4 and (t.startswith(a) or a.startswith(t))) for a in allow):
                return True
        for w in self._topic_lexicon():
            wn = self._norm_closing_token(w)
            if wn and (t == wn or (len(wn) >= 3 and (t in wn or wn in t))):
                return True
        title = self._norm_closing_token(str((self.topic or {}).get("title") or ""))
        if t and title and len(t) >= 2 and (t in title or title in t):
            return True
        return False

    def _closing_concrete_tokens(self, text: str) -> list[str]:
        """固有名詞・具体物っぽいトークンのみ。

        漢字・ハングルの総ざらいや英単語一般は見ない（普通の締めを落とさない）。
        カタカナ語と、普通語でないラテン固有っぽい語だけ。
        """
        raw = text or ""
        out: list[str] = []
        seen: set[str] = set()

        def add(s: str) -> None:
            if not s or self._closing_ordinary_ok(s):
                return
            n = self._norm_closing_token(s)
            if not n or n in seen:
                return
            seen.add(n)
            out.append(s)

        for m in re.finditer(r"[ァ-ヶー]{3,16}", raw):
            add(m.group(0))
        # 文中の Capitalized 固有っぽい語（文頭の Thanks/That 等は ordinary で除外）
        for m in re.finditer(r"\b([A-Z][a-zA-Z]{2,24}(?:\s+[A-Z][a-zA-Z]{2,24}){0,3})\b", raw):
            add(m.group(1))
        # CamelCase / 製品名っぽいラテン
        for m in re.finditer(r"\b[A-Za-z]*[a-z][A-Z][A-Za-z0-9]{2,24}\b", raw):
            add(m.group(0))
        return out

    def _token_in_guest_utterances(self, token: str) -> bool:
        n = self._norm_closing_token(token)
        if not n:
            return True
        gname = self._norm_closing_token(self.guest_name or "")
        if gname and (n == gname or n in gname or gname in n):
            return True
        for u in self._full_guest_utterances():
            un = self._norm_closing_token(u)
            if n in un:
                return True
        return False

    def _closing_invents_ungrounded_facts(self, text: str) -> bool:
        """ゲスト発話に無い固有名詞・具体物／出来事を断定しているか（狭い判定）。

        挨拶・感謝・time/talk/today・話題語・ありふれた締めでは不合格にしない。
        """
        raw = (text or "").strip()
        if not raw:
            return False
        # 引用句がゲスト全文と一致しないときだけ不合格（普通の締め括弧は稀）
        quotes = re.findall(r"[「\"]([^」\"]{2,40})[」\"]", raw)
        quotes += re.findall(r"[“]([^”]{2,40})[”]", raw)
        quoteable = {
            self._norm_closing_token(re.sub(r"[。．.!！?？]+$", "", u.strip()))
            for u in self._full_guest_utterances()
            if self._is_quoteable_guest_utterance(u)
        }
        title_n = self._norm_closing_token(str((self.topic or {}).get("title") or ""))
        for q in quotes:
            qn = self._norm_closing_token(re.sub(r"[。．.!！?？]+$", "", q.strip()))
            if not qn:
                continue
            # 話題タイトル全文／番組名／ゲスト名の引用は許可
            if self._closing_ordinary_ok(q):
                continue
            if title_n and (qn == title_n or title_n in qn or qn in title_n):
                continue
            if self._is_backchannel_utterance(q) or self._is_negation_utterance(q):
                return True
            if qn not in quoteable and not self._token_in_guest_utterances(q):
                return True
        # 固有・具体トークンがゲストに一度も出ない
        for tok in self._closing_concrete_tokens(raw):
            if self._closing_ordinary_ok(tok):
                continue
            if self._token_in_guest_utterances(tok):
                continue
            return True
        return False

    def _verify_or_replace_closing(self, text: str, *, allow_template: bool = True) -> tuple[str, bool]:
        """LLM締めを基本採用。固有・具体の創作断定・en/ko の日本語かな漏れは不合格。

        Returns (text, ok). ok=False なら呼び出し側で定型へ（再生成しない）。
        """
        if self._guest_only_short_or_negation():
            if allow_template:
                self._mark_template_override("closing_short_only")
                return self._neutral_closing(), True
            return self._neutral_closing(), False
        raw = self._strip_closing_questions((text or "").strip())
        if not raw:
            return "", False
        if self.lang in ("en", "ko") and self.contains_japanese_kana(raw):
            return raw, False
        if self._closing_invents_ungrounded_facts(raw):
            return raw, False
        return raw, True

    def _soft_closing(self) -> str:
        """定型締め。引用するなら内容のあるゲスト全文のみ（否定・未確認誤認識は不可）。

        en/ko では引用に日本語かなが混ざる場合は中立締めへ（R15）。
        """
        if self._guest_only_short_or_negation():
            return self._neutral_closing()
        crumb = self._best_guest_crumb()
        if crumb and (self._is_negation_utterance(crumb) or crumb in self._unclear_flagged_utterances):
            crumb = ""
        lang = self.lang
        if lang in ("en", "ko") and crumb and self.contains_japanese_kana(crumb):
            crumb = ""
        if lang == "en":
            if crumb:
                return f"You said “{crumb}” — I'll hold onto that. That's all for today. Thanks for talking."
            return self._neutral_closing()
        if lang == "ko":
            if crumb:
                return f"「{crumb}」라고 해 줬지. 기억할게. 오늘은 여기까지. 이야기해 줘서 고마워."
            return self._neutral_closing()
        if crumb:
            return f"「{crumb}」って言葉、出てきたね。きょうはここまで。話してくれてありがとう。"
        return self._neutral_closing()

    def _safety_closing(self) -> str:
        return self._soft_closing() or FIXED_CLOSING[self.lang]

    def _mock_react(self) -> str:
        phrase = self._receive_phrase() or self._guest_crumb()
        short = self._is_short_reply()
        lang = self.lang
        # ゲストが曲名を出したら掘る（不確かな事実は言わない）
        raw = self._last_listener()
        titled = re.search(r"[「『\"']([^」』\"']{1,40})[」』\"']", raw or "")
        if lang == "en":
            if titled:
                return f"'{titled.group(1)}' — which bit stuck with you back then?"
            if short:
                bit = phrase or "that"
                # 内容語を二択の中に残す（先頭エコーを strip されても欠けない）
                return f"Does {bit} feel the same as before, or different now?"
            if phrase:
                return f"Oh, {phrase}. What made that change for you?"
            return "What was different for you there?"
        if lang == "ko":
            if titled:
                return f"'{titled.group(1)}' — 그때 남았던 부분은 어디야?"
            if short:
                bit = phrase or "그거"
                return f"{bit}, 예전과 같아, 아니면 지금 다른 느낌이야?"
            if phrase:
                return f"{phrase}? 그게 달라진 이유, 너한테는 뭐야?"
            return "너한테는 뭐가 달랐어?"
        # ja — 『X、ですか』口ぐせを避け、フランクに
        if titled:
            return f"当時の『{titled.group(1)}』で、いちばん残ったの、どのあたり？"
        if short:
            return "じゃあ、いま聴き直すと何が残る？"
        if phrase:
            return f"{phrase}について、あなたにとっては何がメイン？"
        return "あなたにとっては、何が違ったの？"

    def _mock_chunk(self, phase: str, wrap_mode: str = "none") -> dict:
        theme = self._theme_plain()
        views = self.topic.get("viewpoints") or []
        v0 = (str(views[0]).replace("「", "").replace("」", "")[:80] if views else theme)
        words = self._guest_words()
        callback = words[0] if words else ""
        lang = self.lang
        # firm、または soft で react 以外 → 短い締め
        if wrap_mode == "firm" or (wrap_mode == "soft" and phase != "react"):
            phase = "closing"
        if lang == "en":
            lines = {
                "opening": (
                    f"Hi. I'm an AI, and this is for exchanging views with you. "
                    f"Is there a moment when something like this comes up for you — {theme}? "
                    f"What crosses your mind in that moment?"
                ),
                "develop": (
                    f"One angle people sometimes bring up: {v0[:70]}. "
                    + (f"From what you said about {callback}, what feels different for you?"
                       if callback else "What feels different for you?")
                ),
                "invite": "What was different for you there?",
                "react": self._mock_react(),
                "drift": (
                    f"From what you said about {callback}, what's one small part you'd keep?"
                    if callback else "What's one small part of this you'd keep?"
                ),
                "closing": self._soft_closing(),
            }
        elif lang == "ko":
            lines = {
                "opening": (
                    f"안녕. AI인 내가 말하고, 너랑 의견을 나누는 자리야. "
                    f"{theme} 같은 순간, 너한테도 있어? 그때 어떤 생각이 들어?"
                ),
                "develop": (
                    f"이런 말도 있어. {v0[:70]}. "
                    + (f"아까 말한 {callback}에서는, 너한테 뭐가 달랐어?"
                       if callback else "너한테는 뭐가 달랐어?")
                ),
                "invite": "너한테는 뭐가 달랐어?",
                "react": self._mock_react(),
                "drift": (
                    f"아까 말한 {callback} 중에서, 남기고 싶은 건 뭐야?"
                    if callback else "이 이야기에서 남기고 싶은 건 뭐야?"
                ),
                "closing": self._soft_closing(),
            }
        else:
            lines = {
                "opening": (
                    "どうも。"
                    "AIの私が話して、あなたと意見を交換する場だよ。"
                    f"{theme}、みたいな瞬間、ある？"
                    "そのとき、いまの自分は何を思う？"
                ),
                "develop": (
                    f"参考までに、こんな見方もあるよ。{v0[:70]}。"
                    + (f"さっきの「{callback}」では、あなたにとっては何が違ったの？"
                       if callback else "あなたにとっては、何が違ったの？")
                ),
                "invite": "あなたにとっては、何が違ったの？",
                "react": self._mock_react(),
                "drift": (
                    f"さっきの「{callback}」から一つだけ残すなら、何？"
                    if callback else "この話から一つだけ残すなら、何？"
                ),
                "closing": self._soft_closing(),
            }
        text = lines.get(phase) or lines["develop"]
        invite = phase in ("invite", "opening", "react", "drift", "develop")
        if phase == "closing":
            invite = False
        return {"text": text, "phase": phase, "invite": invite,
                "summary_update": f"{phase}: {theme}"[:200],
                "sfx": "none", "sfx_reason": "mock"}

    def _suggest_phase(self, wrap_mode: str = "none") -> str:
        if wrap_mode == "firm":
            return "closing"
        n = self.chunk_index
        if n == 0:
            return "opening"
        if self.turns and self.turns[-1].get("role") == "listener":
            return "react"
        if wrap_mode == "soft":
            # 自然な切れ目向け：invite サイクルで締めを促す（強制はしない）
            return "drift"
        cycle = ["develop", "invite", "develop", "drift", "invite", "develop"]
        return cycle[(n - 1) % len(cycle)]

    def _lang_switch_note(self, new_lang: str) -> str:
        if new_lang == "en":
            return "I'll switch to English for a bit."
        if new_lang == "ko":
            return "잠시 한국어로 이야기할게요."
        return "しばらく日本語で話しますね。"

    # ---- pack / emit ----
    def _head_echoes_guest_or_topic(self, head: str) -> bool:
        """先頭句がゲスト語・話題語の繰り返しなら口ぐせ候補。"""
        h = re.sub(r"[\s「」\"'‘’]+", "", (head or "").strip().lower())
        if len(h) < 2:
            return False
        pool = [self._last_listener(), *(self._guest_words() or [])]
        title = str((self.topic or {}).get("title") or "")
        if self._topic_title_spoken:
            pool.append(self._topic_title_spoken)
        pool.append(title)
        for src in pool:
            s = re.sub(r"[\s「」\"'‘’]+", "", (src or "").strip().lower())
            if not s:
                continue
            if h in s or s in h:
                return True
            # 英単語列の重なり
            hw = re.findall(r"[a-z0-9']+", head.lower())
            sw = re.findall(r"[a-z0-9']+", (src or "").lower())
            if len(hw) >= 1 and hw and all(any(w == x or w in x or x in w for x in sw) for w in hw[:3]):
                return True
        return False

    def _strip_parrot_opener(self, text: str) -> str:
        """C4: 先頭の口ぐせ／ゲスト語の繰り返しを決定的に除去（追加LLMなし）。"""
        raw = (text or "").strip()
        if not raw:
            return raw
        # JA: 「X、ですね/ですか」
        m = re.match(r"^([^。？?]{1,14})、(ですね|ですか|なんですね|なんですか)。\s*", raw)
        if m:
            rest = raw[m.end():].strip()
            if rest and re.search(r"[？?]", rest):
                return rest
        # EN: "X, I see." / "X. What…"（短い名詞句の繰り返し）
        m = re.match(r"^([A-Z][^.?]{0,25})[,.]\s*(I see|Right|Okay)\.\s*", raw)
        if m:
            rest = raw[m.end():].strip()
            if rest and "?" in rest:
                return rest
        m = re.match(r"^([\"'“]?[A-Za-z][^.?!]{0,40}?)[.]\s+(.+\?.*)$", raw)
        if m and self._head_echoes_guest_or_topic(m.group(1)):
            head = m.group(1).strip().strip("\"'“”")
            rest = m.group(2).strip()
            if rest:
                # 二択から内容語が消えるなら先頭のゲスト語を残す
                if self._either_or_drops_content(head, rest):
                    return raw
                return rest
        # KO: 짧은 반복 + 질문（좋아요. 같은 일반 상투는 ゲスト語と重なるときだけ）
        m = re.match(r"^([^.?？]{1,24})(요|군요|네요)\.\s*(.+)$", raw)
        if m and re.search(r"[？?]", m.group(3) or ""):
            head = m.group(1) + m.group(2)
            rest = m.group(3).strip()
            if self._head_echoes_guest_or_topic(m.group(1)) or self._head_echoes_guest_or_topic(head):
                if self._either_or_drops_content(m.group(1), rest):
                    return raw
                return rest
        return raw

    def _either_or_drops_content(self, head: str, rest: str) -> bool:
        """二択質問からゲスト内容語が落ちるかを見る。"""
        h = (head or "").strip().strip("\"'“”")
        r = (rest or "").strip()
        if not h or not r:
            return False
        if not re.search(
            r"(\bor\b|それとも|아니면|同じ|違う|same|different|같아요|다른)",
            r, re.I,
        ):
            return False
        # 内容語が rest に残っていれば OK
        nouns = self._guest_content_noun_surfaces(h) or [h]
        for n in nouns:
            if n and n.lower() in r.lower():
                return False
        # that/it/これ だけで二択 → 内容欠落
        return True

    def _strip_extra_questions(self, text: str) -> str:
        """1ターン1質問。2つ目以降の疑問文を落とす。括弧の途中切れは出さない。"""
        parts = [p.strip() for p in re.split(r"(?<=[。．.!?！？])\s*", text or "") if p and p.strip()]
        if not parts:
            return self._sanitize_speech_brackets(text or "")
        out: list[str] = []
        saw_q = False
        for p in parts:
            is_q = ("？" in p) or ("?" in p)
            if is_q and saw_q:
                continue
            if is_q:
                saw_q = True
            out.append(p)
        if not out:
            return self._sanitize_speech_brackets(parts[0])
        joined = "".join(out) if self.lang == "ja" else " ".join(out)
        return self._sanitize_speech_brackets(joined)

    def _sanitize_speech_brackets(self, text: str) -> str:
        """不平衡な括弧・引用の途中切れを落とす。文末で切る。"""
        raw = (text or "").strip()
        if not raw:
            return ""
        # 末尾の開き括弧＋読点だけ残る破片を除去
        raw = re.sub(r"[「『\"“]\s*[、,]*\s*$", "", raw).strip()
        raw = re.sub(r"^[、,]\s*", "", raw).strip()

        def _balance(s: str, opener: str, closer: str) -> str:
            opens = s.count(opener)
            closes = s.count(closer)
            if opens == closes:
                return s
            if opens > closes:
                # 最後の未閉じ opener から末尾までを落とす（途中切れ引用を捨てる）
                idx = s.rfind(opener)
                if idx >= 0:
                    head = s[:idx].rstrip("、, ")
                    return head if head else re.sub(re.escape(opener) + r".*$", "", s).strip()
            # 閉じ過多：先頭の余分な閉じを除去
            while s.count(closer) > s.count(opener) and closer in s:
                s = s.replace(closer, "", 1)
            return s.strip()

        for op, cl in (("「", "」"), ("『", "』"), ("“", "”"), ('"', '"')):
            raw = _balance(raw, op, cl)
        # 文として不完全なら、最後の句点まで
        if raw and raw[-1] not in "。．.!！？?" and ("「" in raw or "『" in raw or raw.count('"') % 2):
            m = list(re.finditer(r"[。．.!！？?]", raw))
            if m:
                raw = raw[: m[-1].end()].strip()
        return raw.strip()

    def _strip_closing_questions(self, text: str) -> str:
        """C7: 締め文から疑問文を落とす。"""
        parts = [p.strip() for p in re.split(r"(?<=[。．.!?！？])\s*", text or "") if p and p.strip()]
        keep = [p for p in parts if "？" not in p and "?" not in p]
        if keep:
            return "".join(keep) if self.lang == "ja" else " ".join(keep)
        # 全部質問なら礼だけ
        return self._soft_closing()

    @staticmethod
    def contains_japanese_kana(text: str) -> bool:
        """ひらがな・カタカナの有無（en/ko 番組の言語漏れ検出用）。"""
        return bool(_JA_KANA_RE.search(text or ""))

    def _lang_safe_fallback_line(self, *, phase: str = "react") -> str:
        """en/ko で日本語ゼロの定型。締めは中立お礼、それ以外は短い質問。"""
        if phase == "closing":
            return self._neutral_closing()
        if self.lang == "en":
            return "What else comes to mind for you right now?"
        if self.lang == "ko":
            return "지금 떠오르는 건 뭐예요?"
        return "いま、思い浮かぶことはありますか？"

    def _guard_japanese_leak_in_chunk(
        self, chunk: dict, *, user: str, phase: str, style_info: dict, label_base: str,
    ) -> tuple[dict, dict]:
        """en/ko 生成文にかな漏れがあれば、予算内1回再生成 → だめなら純 en/ko。

        closing は呼び出し側で定型フォールバックするため、ここでは検出のみ（再生成しない）。
        """
        text = (chunk or {}).get("text") or ""
        if self.lang not in ("en", "ko") or not self.contains_japanese_kana(text):
            return chunk, {}
        if phase == "closing":
            # closing 経路で定型置換。ここではフラグだけ残す。
            return chunk, {"lang_leak": True, "lang_leak_action": "closing_fallback"}
        # 通常ターン: まだ再生成していなければ1回だけ（reserve→settle→note_llm）
        if int(getattr(self, "llm_regen", 0) or 0) < 1:
            try:
                import usage as usage_mod
                self.llm_regen += 1
                if self._llm_is_paid:
                    try:
                        usage_mod.record_llm(True, self._llm_name, tokens=0, regen=True)
                    except Exception:
                        pass
                # ユーザー JSON に言語ロック再指示を足す
                try:
                    payload = json.loads(user)
                except Exception:
                    payload = {}
                payload["lang_lock_retry"] = (
                    "Previous host line leaked Japanese. Rewrite entirely in "
                    f"{self.lang} with ZERO Japanese kana/kanji. Show name: "
                    + ("Tea Tender" if self.lang == "en" else "티텐더")
                )
                user2 = json.dumps(payload, ensure_ascii=False)
                reserved2 = 0.0
                try:
                    ok_r, _, reserved2 = usage_mod.reserve_llm(
                        self._llm_is_paid, self._llm_name, est_tokens=1500,
                    )
                    if not ok_r:
                        raise llm_provider.LLMUnavailable("monthly_budget")
                    res2, style2 = self._request_chunk(user2, phase)
                    self.calls += 1
                    tin2 = int(res2.get("tin") or 0)
                    thoughts2 = int(res2.get("thoughts_tokens") or 0)
                    cand2 = res2.get("candidates_tokens")
                    if res2.get("tout") is not None:
                        tout2 = int(res2.get("tout") or 0)
                    elif cand2 is not None or thoughts2:
                        tout2 = int(cand2 or 0) + thoughts2
                    else:
                        tout2 = 0
                    cached2 = int(res2.get("cached_tin") or 0)
                    tokens2 = tin2 + tout2
                    usage_mod.settle_llm(
                        self._llm_is_paid, self._llm_name,
                        reserved_yen=reserved2, tin=tin2, tout=tout2,
                        tokens=tokens2, cached_tin=cached2, failed=False,
                    )
                    reserved2 = 0.0
                    try:
                        import usage_log as _ulog
                        if self.session_id:
                            _ulog.note_llm(
                                self.session_id,
                                paid=self._llm_is_paid,
                                provider=self._llm_name,
                                tokens=tokens2,
                                model=str(res2.get("model") or ""),
                                tin=res2.get("tin"),
                                tout=tout2,
                                thoughts=res2.get("thoughts_tokens"),
                                candidates=res2.get("candidates_tokens"),
                                fallback=False,
                                usage_kind=str(res2.get("usage_kind") or "measured"),
                            )
                    except Exception:
                        pass
                    raw2 = res2.get("text") or ""
                    chunk2 = self._parse_chunk(raw2, fallback_phase=phase)
                    chunk2["text"] = self._clean_speech(chunk2["text"])
                    if chunk2.get("text") and not self.contains_japanese_kana(chunk2["text"]):
                        return chunk2, {
                            "lang_leak": True, "lang_leak_action": "regenerated",
                            "retried": True, "llm_regen": self.llm_regen,
                            **(style2 or {}),
                        }
                except Exception:
                    if reserved2:
                        try:
                            usage_mod.settle_llm(
                                self._llm_is_paid, self._llm_name,
                                reserved_yen=reserved2, failed=True,
                            )
                        except Exception:
                            pass
            except Exception:
                pass
        # 再生成済み／失敗 → 純 en/ko
        out = dict(chunk)
        out["text"] = self._lang_safe_fallback_line(phase=phase or "react")
        out["invite"] = True
        return out, {
            "lang_leak": True, "lang_leak_action": "fallback",
            "llm_regen": int(getattr(self, "llm_regen", 0) or 0),
            "state": "template_override",
            "reason": "lang_lock",
        }

    def _wait_please_line(self) -> str:
        """混雑待ち一言。連続同一を避けるため streak でローテ。"""
        lines = _WAIT_PLEASE_LINES.get(self.lang) or _WAIT_PLEASE_LINES["ja"]
        streak = max(0, int(getattr(self, "_llm_wait_streak", 0) or 0))
        # streak は呼び出し前に増える想定なので、直前の index とずらす
        idx = (streak - 1) % len(lines) if streak > 0 else 0
        return lines[idx]

    def _resume_after_llm_fail_line(self) -> str:
        """再試行も失敗したときだけの短い定型質問。"""
        if self.lang == "en":
            return "Sorry about that pause. What comes to mind for you right now?"
        if self.lang == "ko":
            return "잠깐 멈췄어요. 지금 떠오르는 건 뭐예요?"
        return "少し待ちました。いま、思い浮かぶことはありますか？"

    def _wait_or_resume_chunk(self, *, reason: str, phase: str = "react") -> dict:
        """一時的 429/5xx: awaiting を維持したまま待ち一言。文言はローテ。"""
        self._llm_wait_streak = (self._llm_wait_streak or 0) + 1
        self._pending_llm_retry = True
        self._pending_retry_phase = phase or "react"
        return {
            "text": self._wait_please_line(),
            "phase": "develop",
            "invite": True,  # awaiting_guest を落とさない（R4）
            "summary_update": self.summary or "wait",
            "sfx": "none",
            "sfx_reason": reason,
        }

    def _guest_negated_recently(self) -> bool:
        last = self._last_listener() or ""
        return bool(re.search(
            r"(特にない|ないかな|思い浮かばない|ないです|別にない|"
            r"nothing|not really|no idea|none come to mind|"
            r"없어요|딱히|별로\s*없)",
            last, re.I,
        ))

    def _note_guest_corrections(self, listener: str) -> None:
        """『XじゃなくてY』等の訂正を記録。以後 X を前提にしない。"""
        raw = (listener or "").strip()
        if not raw:
            return
        # 確認の肯定（合ってる／そうです）→ pending を確定語へ
        if self._stt_pending_confirm and re.search(
            r"^(はい|そうです|そう|合って|あって|うん|ええ|yes|yeah|right|correct|"
            r"네|맞아요|맞아)([\s。．.!！?？]*)$",
            raw, re.I,
        ):
            term = self._stt_pending_confirm
            if term and term not in self._stt_confirmed_terms:
                self._stt_confirmed_terms.append(term)
            if term:
                self._upsert_guest_fact(term, "confirmed")
            self._stt_pending_confirm = None
            return
        patterns = (
            r"(.+?)\s*(?:じゃなくて|ではなくて|ではなく|じゃない[、,]?)\s*(.+?)(?:[。．.!！?？]|$)",
            r"(?:ちがう|違う)[、,]?\s*(.+?)(?:[。．.!！?？]|$)",
            r"\bnot\s+([^,，]+?)\s*[\,，]\s*(.+?)(?:[.!?]|$)",
            r"\bnot\s+(.+?)\s+but\s+(.+?)(?:[.!?]|$)",
            r"(?:it'?s|its)\s+(.+?)\s+not\s+(.+?)(?:[.!?]|$)",
            r"(.+?)\s*(?:가|이)?\s*아니라\s*(.+?)(?:[.!?。]|$)",
            r"(.+?)\s*말고\s*(.+?)(?:[.!?。]|$)",
        )
        # 「ストーブの音だよ」型：pending があり、同じ感覚フレームで別語が出たときだけ訂正
        if self._stt_pending_confirm and re.search(
            r"(音|声|におい|味|sound|noise|smell|taste|소리|맛|냄새)", raw, re.I,
        ):
            nouns = self._guest_content_noun_surfaces(raw)
            pending = self._stt_pending_confirm
            for n in nouns:
                if n != pending and n not in (self.guest_name or "") and not re.fullmatch(
                    r"(音|声|sound|noise|소리)", n, re.I,
                ):
                    self._note_stt_correction(pending, n)
                    self._stt_pending_confirm = None
                    if n not in self._stt_confirmed_terms:
                        self._stt_confirmed_terms.append(n)
                    return
        for pat in patterns:
            m = re.search(pat, raw, re.I)
            if not m:
                continue
            if m.lastindex == 1:
                # 「ちがう、Y」
                bad = self._stt_pending_confirm or ""
                good = re.sub(r"^[\s「『\"']+|[\s」』\"']+$", "", (m.group(1) or "").strip())
            else:
                g1 = re.sub(r"^[\s「『\"']+|[\s」』\"']+$", "", (m.group(1) or "").strip())
                g2 = re.sub(r"^[\s「『\"']+|[\s」』\"']+$", "", (m.group(2) or "").strip())
                if re.search(r"it'?s\s+.+\s+not\s+", raw, re.I):
                    bad, good = g2, g1
                else:
                    bad, good = g1, g2
            bad = (bad or "")[:40]
            good = (good or "")[:40]
            if bad:
                self._upsert_guest_fact(bad, "denied")
            if good:
                self._upsert_guest_fact(good, "confirmed")
            if bad:
                self._note_stt_correction(bad, good)
            if good and good not in self._stt_confirmed_terms:
                self._stt_confirmed_terms.append(good)
            self._stt_pending_confirm = None
            break

    def _topic_lexicon(self) -> set[str]:
        bag: set[str] = set()
        t = self.topic or {}
        blobs = [str(t.get("title") or ""), str(t.get("summary") or "")]
        for key in ("viewpoints", "questions", "neta", "tags"):
            for item in (t.get(key) or []):
                blobs.append(str(item))
        for blob in blobs:
            for m in re.finditer(r"[一-龥]{2,8}|[ァ-ヶー]{3,16}|[A-Za-z]{3,20}|[가-힣]{2,12}", blob):
                bag.add(m.group(0))
            for tok in speech_echo.tokenize_hint(blob):
                if len(tok) >= 2:
                    bag.add(tok)
        return bag

    def _guest_content_noun_surfaces(self, text: str) -> list[str]:
        """ゲスト発話から内容語の表面形を抽出（確認・エコー用に一字一句保持）。"""
        raw = text or ""
        out: list[str] = []
        seen: set[str] = set()
        patterns = (
            r"[一-龥]{2,8}",
            r"[ァ-ヶー]{3,16}",
            r"\b[A-Za-z][A-Za-z'\-]{2,24}\b",
            r"[가-힣]{2,12}",
        )
        skip = speech_echo.SHORT_KEEP | {
            "こと", "もの", "とき", "とき", "それ", "これ", "ここ", "そこ", "なん", "なに",
            "the", "and", "for", "that", "this", "with", "from", "your", "you",
            "그것", "이건", "그냥", "오늘",
        }
        for pat in patterns:
            for m in re.finditer(pat, raw):
                s = m.group(0)
                if s.lower() in skip or s in skip:
                    continue
                if s in seen:
                    continue
                seen.add(s)
                out.append(s)
        return out

    def _looks_low_plausibility_frame(self, surface: str, guest: str) -> bool:
        """感覚・断定フレームに載った、話題外の核か（一般ヒューリスティック）。"""
        s = re.escape(surface)
        if re.search(s + r"の(音|声|におい|味|光|色|感じ)", guest):
            return True
        if re.search(s + r"が(して|聞こえ|鳴|しる|する)", guest):
            return True
        if re.search(r"(heard|sound|smell|taste|noise)\s+(of\s+)?" + s, guest, re.I):
            return True
        if re.search(s + r"(의\s*)?(소리|맛|냄새|빛)", guest):
            return True
        # 短い断定で漢字2字が「Xの/が」の核（曲名カタカナは除外）
        nouns = self._guest_content_noun_surfaces(guest)
        if (
            re.fullmatch(r"[一-龥]{2}", surface)
            and re.search(s + r"[のがを]", guest)
            and len(re.sub(r"[\s　]", "", guest)) <= 20
            and len(nouns) <= 2
        ):
            return True
        return False

    def _unusual_guest_nouns(self, guest: str) -> list[str]:
        """話題と重ならず、低妥当フレームに載った内容語（STT疑い）。"""
        if self._is_short_reply(guest):
            return []
        if self.opening_stage == "await_name":
            return []
        lex = self._topic_lexicon()
        for w in self._stt_confirmed_terms + self._preferred_guest_terms:
            lex.add(w)
            lex.update(speech_echo.tokenize_hint(w))
        gname = (self.guest_name or "").strip()
        unusual: list[str] = []
        for surface in self._guest_content_noun_surfaces(guest):
            if gname and surface == gname:
                continue
            if surface in self._rejected_stt_terms:
                continue
            if any(surface == x or surface in x or x in surface for x in lex if len(x) >= 2):
                continue
            # 話題語彙と重ならない
            topic_blob = "".join(lex)
            overlaps = bool(topic_blob) and any(ch in topic_blob for ch in surface if not ch.isspace())
            if overlaps and not self._looks_low_plausibility_frame(surface, guest):
                continue
            if not self._looks_low_plausibility_frame(surface, guest):
                continue
            unusual.append(surface)
        return unusual

    def _stt_confirm_question(self, heard: str) -> str:
        """確認問い。話題語の候補読みは出さず、聞こえた表面形だけを引用する。"""
        if self.lang == "en":
            return f"I heard '{heard}' — is that right?"
        if self.lang == "ko":
            return f"지금 '{heard}'라고 들렸는데, 맞아?"
        return f"いま『{heard}』って聞こえたんだけど、合ってる？"

    def _is_confirming_question_about(self, text: str, term: str) -> bool:
        """誤認識語が『確認の問い』の中だけに出ているか。"""
        raw = text or ""
        t = re.escape(term)
        if not term or term not in raw:
            return False
        if not re.search(r"[？?]", raw):
            return False
        return bool(re.search(
            rf"(聞こえた|合ってます|合ってる|I heard|is that right|Did you mean|"
            rf"들렸|맞아요|말씀이세요).{{0,48}}{t}"
            rf"|{t}.{{0,48}}(聞こえた|合ってます|合ってる|is that right|맞아요|말씀이세요)"
            rf"|[『「\"']{t}[』」\"']",
            raw, re.I,
        ))

    def _line_quotes_exact_unclear(self, text: str, unclear: str) -> bool:
        """確認問いが unclear を引用し、聞き返し形になっているか。"""
        raw = (text or "").strip()
        u = (unclear or "").strip()
        if not raw or not u:
            return False
        if u not in raw:
            return False
        if not re.search(r"[？?]", raw):
            return False
        # 前提断定＋別の質問は不合格。聞き返しマーカーか引用符付きが必要。
        if re.search(
            rf"[『「\"']{re.escape(u)}[』」\"']|"
            rf"(聞こえた|合ってます|合ってる|I heard|is that right|Did you mean|"
            rf"들렸|맞아요|말씀이세요)",
            raw, re.I,
        ):
            return True
        return False

    def _mark_template_override(self, reason: str) -> None:
        """LLM出力を定型で差し替えたとき state!=ok にする（集計対象）。"""
        ai = dict(self.last_ai or {})
        ai["state"] = reason if reason in (
            "llm_retry_template", "closing_template", "closing_short_only",
            "template_override", "unclear_word_template",
        ) else "template_override"
        ai["reason"] = reason
        self.last_ai = ai
        self._pending_template_override = reason

    def _unclear_quote_surface(self, unclear: str, guest: str) -> str:
        """確認引用は単語／短い句だけ。ゲスト全文は使わない。"""
        u = (unclear or "").strip().strip("「」『』\"'")
        g = (guest or "").strip()
        if not u:
            return ""
        # 全文や長すぎる句は内容語1つへ縮約
        if g and (u == g or len(u) >= max(12, len(re.sub(r"[\s　]", "", g)) - 1)):
            nouns = self._guest_content_noun_surfaces(g)
            if nouns:
                return nouns[0][:16]
            m = re.search(r"[ァ-ヶー]{3,12}|[一-龥]{2,8}|[A-Za-z]{3,20}|[가-힣]{2,8}", g)
            return (m.group(0) if m else u[:8])[:16]
        if len(u) > 16:
            nouns = self._guest_content_noun_surfaces(u)
            if nouns:
                return nouns[0][:16]
            return u[:16]
        return u

    def _apply_unclear_word_gate(
        self, chunk: dict, *, user: str, phase: str, style_info: dict,
        label_base: str, res: dict, paid: bool,
    ) -> tuple[dict, dict]:
        """同一ターンの unclear_word を検証。不備ならコード定型の確認問い（追加 LLM なし）。"""
        unclear = chunk.get("unclear_word")
        text = chunk.get("text") or ""
        extra: dict = {}
        guest = self._last_listener() or ""
        if unclear and unclear in self._stt_confirmed_terms:
            return {**chunk, "unclear_word": None}, extra
        if not unclear:
            return chunk, extra
        surface = self._unclear_quote_surface(unclear, guest)
        if not surface:
            return {**chunk, "unclear_word": None}, extra
        # 有効: 短い surface を引用した確認問い（全文引用は不可）
        quotes_ok = self._line_quotes_exact_unclear(text, surface)
        whole = bool(guest) and (surface == guest or unclear.strip() == guest)
        if quotes_ok and not whole:
            self._stt_pending_confirm = surface
            self._upsert_guest_fact(surface, "unconfirmed")
            if guest and guest not in self._unclear_flagged_utterances:
                self._unclear_flagged_utterances.append(guest)
            return {**chunk, "unclear_word": surface}, extra
        # LLM が既に有効な問いを出しているなら定型で置き換えない（ソフト修正のみ）
        llm_text = (text or "").strip()
        if llm_text and re.search(r"[？?]", llm_text):
            soft = self._fix_quoted_surfaces_to_guest(llm_text, guest)
            self._stt_pending_confirm = surface
            self._upsert_guest_fact(surface, "unconfirmed")
            if guest and guest not in self._unclear_flagged_utterances:
                self._unclear_flagged_utterances.append(guest)
            return {
                **chunk,
                "text": soft,
                "invite": True if chunk.get("invite") is None else chunk.get("invite"),
                "unclear_word": surface,
            }, extra
        # 空／無効なときだけ単語引用の確認問い（定型）
        fixed = self._stt_confirm_question(surface)
        self._stt_pending_confirm = surface
        self._upsert_guest_fact(surface, "unconfirmed")
        if guest and guest not in self._unclear_flagged_utterances:
            self._unclear_flagged_utterances.append(guest)
        self._mark_template_override("unclear_word_template")
        return {**chunk, "text": fixed, "invite": True, "unclear_word": surface}, {
            "state": "unclear_word_template", "reason": "unclear_word_template",
        }

    def _near_surface_variant(self, a: str, b: str) -> bool:
        """同長・1字差など、別語へのすり替わりを検出。"""
        if not a or not b or a == b:
            return False
        if abs(len(a) - len(b)) > 1:
            return False
        if len(a) == len(b):
            diff = sum(1 for x, y in zip(a, b) if x != y)
            return 1 <= diff <= 2
        # 1字挿入/削除
        longer, shorter = (a, b) if len(a) > len(b) else (b, a)
        for i in range(len(longer)):
            if longer[:i] + longer[i + 1:] == shorter:
                return True
        return False

    def _fix_quoted_surfaces_to_guest(self, text: str, guest: str) -> str:
        """確認エコーの引用語を、ゲスト表面形へ強制（頭部→東部のすり替わり禁止）。"""
        raw = text or ""
        nouns = self._guest_content_noun_surfaces(guest)
        if not nouns:
            return raw

        def repl_quote(m: re.Match) -> str:
            op, body, cl = m.group(1), m.group(2), m.group(3)
            for n in nouns:
                if body == n:
                    return m.group(0)
                if self._near_surface_variant(body, n):
                    return f"{op}{n}{cl}"
            return m.group(0)

        raw = re.sub(r"([「『\"“])([^」』\"”]{1,24})([」』\"”])", repl_quote, raw)
        # 裸のすり替わり: ゲスト語に近い別漢字が前提になっている
        for n in nouns:
            for m in re.finditer(r"[一-龥]{2,8}", raw):
                w = m.group(0)
                if w != n and self._near_surface_variant(w, n):
                    # 確認問い以外で別語が出ていたらゲスト形へ
                    raw = raw[: m.start()] + n + raw[m.end():]
                    break
        return raw

    def _constrain_stt_premise(self, text: str) -> tuple[str, bool]:
        """否定済み語の前提禁止。確認問いの強制や『X、ですね』定型はしない。

        Returns (text, overridden). overridden=True のとき呼び出し側で state!=ok。
        """
        raw = (text or "").strip()
        guest = self._last_listener() or ""
        overridden = False

        # 確認済み語を unclear として問い直す文は落とす（LLMが再確認してきた場合）
        for conf in list(self._stt_confirmed_terms):
            if conf and conf in raw and self._is_confirming_question_about(raw, conf):
                # 確認済みなら問いを続けさせない → 表面だけ直し、定型にはしない
                pass

        for bad, good in list(self._stt_corrections.items()):
            if bad and bad in raw and not self._is_confirming_question_about(raw, bad):
                if good and good in guest:
                    # 定型『X、ですね』は使わず、拒否語を訂正語に置換して LLM 文を活かす
                    raw2 = raw.replace(bad, good)
                    if raw2 != raw:
                        raw = raw2
                        overridden = True
                    else:
                        overridden = True
                        raw = self._stt_confirm_question(bad)
                else:
                    overridden = True
                    raw = self._stt_confirm_question(bad)

        if self._stt_pending_confirm and self._stt_pending_confirm in self._stt_confirmed_terms:
            self._stt_pending_confirm = None

        raw = self._fix_quoted_surfaces_to_guest(raw, guest)
        return raw, overridden

    def _guest_asked_about_host(self) -> bool:
        last = self._last_listener() or ""
        return bool(re.search(
            r"(あなたは|君は|きみは|ホストは|ティーテンダーは|"
            r"what about you|how about you|and you\b|your turn|"
            r"당신은요|너는요|호스트는|티텐더는)",
            last, re.I,
        ))

    def _host_claims_personal_experience(self, text: str) -> bool:
        raw = (text or "").strip()
        if not raw:
            return False
        return bool(re.search(
            r"(私は|僕は|俺は|わたしは).{0,20}(好き|嫌い|よく|いつも|食べ|飲み|飲ん|聴い|聞い|行っ|過ご|"
            r"派です|派かな|ことが多い)|"
            r"\bI\s+(?:(?:really|usually|often|always|sometimes)\s+)?"
            r"(?:love|like|hate|prefer|drink|eat|listen|go|went|enjoy|have)\b|"
            r"(저는|나는|제가).{0,16}(좋아|싫어|자주|늘|먹|마시|듣|가[요선]|보내)",
            raw, re.I,
        ))

    def _deflect_host_self_ask(self) -> str:
        if self.lang == "en":
            return "I don't have that kind of experience myself. What does it feel like on your side?"
        if self.lang == "ko":
            return "저는 그런 경험이 없어요. 당신은 어떤가요?"
        return "私は飲食も体験談もないので、そこはお預かりします。あなたにとっては、どう感じますか？"

    def _constrain_after_guest_negation(self, text: str) -> tuple[str, bool]:
        """否定のあとに、ゲストが言っていない場面を前提にした質問を開いた二択へ。"""
        if not self._guest_negated_recently():
            return text or "", False
        raw = (text or "").strip()
        if not re.search(r"[？?]", raw):
            return raw, False
        # 決めつけ型: 「〜のほうが〜ですか」「〜感じですか」等
        if not re.search(
            r"(のほうが|の方が).{0,24}(ですか|ますか)|"
            r"(感じ|残りやす|多かった|流れて).{0,12}(ですか|ますか)|"
            r"\b(more like|rather than|sounds like)\b.{0,40}\?",
            raw, re.I,
        ):
            return raw, False
        if self.lang == "en":
            return "Is there anything close, or still nothing in particular?", True
        if self.lang == "ko":
            return "가까운 게 있나요, 아니면 아직 특별히 없나요?", True
        # 疑問符は1つだけ（R3）
        return "近いものか、特にないままか、どちらですか？", True

    def _avoid_repeat_host_line(self, text: str) -> str:
        """直前のホスト文と同一なら、別角度の短い一文に差し替え。"""
        raw = (text or "").strip()
        if not raw:
            return raw
        last_host = ""
        for t in reversed(self.turns):
            if t.get("role") == "host":
                last_host = (t.get("text") or "").strip()
                break
        if not last_host:
            return raw
        norm = lambda s: re.sub(r"[\s　。．.!！?？、,]+", "", s)
        if norm(raw) != norm(last_host):
            return raw
        if self.lang == "en":
            return "What else comes to mind from another angle?"
        if self.lang == "ko":
            return "다른 각도에서 떠오르는 건 있어요?"
        return "別の角度からだと、何が浮かびますか？"

    def _compute_awaiting_guest(self, text: str, *, invite: bool, phase: str) -> bool:
        if phase == "closing" or self.done:
            return False
        if self.opening_stage == "await_name":
            return True
        if invite:
            return True
        if re.search(r"[？?]", text or ""):
            return True
        return False

    def _emit_host(self, text, *, phase, invite, from_llm, reason="", summary_update="",
                   sfx=None, sfx_reason="", from_guest: bool = False) -> dict:
        self._pending_template_override = None
        text = self._strip_parrot_opener(text or "")
        text = self._strip_extra_questions(text)
        text = self._sanitize_speech_brackets(text)
        llm_ok = from_llm and (self.last_ai or {}).get("state") in ("ok", None)
        if phase != "closing":
            # 否定制約・繰り返し回避は LLM ok でも維持。定型マークは state!=ok のときだけ。
            text, neg_over = self._constrain_after_guest_negation(text)
            if neg_over and from_llm and not llm_ok:
                self._mark_template_override("template_override")
            text, stt_over = self._constrain_stt_premise(text)
            if stt_over and from_llm and not llm_ok:
                self._mark_template_override("template_override")
            text = self._sanitize_speech_brackets(text)
            # ゲストがホストに聞いたとき: 正常 LLM 出力でも個人的好み・架空体験をかわす
            if (
                self._guest_asked_about_host()
                and self._host_claims_personal_experience(text)
            ):
                text = self._deflect_host_self_ask()
                if from_llm:
                    self._mark_template_override("template_override")
            text = self._avoid_repeat_host_line(text)
        if phase == "closing":
            if not from_llm:
                if not (text or "").strip():
                    text = self._soft_closing()
                # closing_short_only は LLM なし定型（R10 許容）。それ以外の定型は置換失敗。
                self._mark_template_override(reason or "closing_template")
            else:
                verified, ok = self._verify_or_replace_closing(text, allow_template=False)
                if ok and verified:
                    text = verified
                else:
                    text = self._soft_closing()
                    self._mark_template_override("closing_template")
            invite = False
        ai = dict(self.last_ai)
        # en/ko 最終ガード（emit 直前）
        if self.lang in ("en", "ko") and self.contains_japanese_kana(text):
            text = self._lang_safe_fallback_line(phase=phase)
            if from_llm:
                self._mark_template_override("lang_lock")
            invite = bool(invite) if phase != "closing" else False
            if phase != "closing":
                invite = True
        _tmpl_states = (
            "llm_retry_template", "closing_template", "closing_short_only",
            "closing_lang_lock", "template_override", "unclear_word_template", "lang_lock",
        )
        if reason and not from_llm:
            ai["state"] = reason if reason in _tmpl_states else (
                ai.get("state") if ai.get("state") not in (None, "ok") else "template_override"
            )
            ai["reason"] = reason
        if self._pending_template_override:
            ai["state"] = self.last_ai.get("state") or "template_override"
            ai["reason"] = self._pending_template_override
        pack = self._build_pack(
            text, phase=phase, invite=invite, ai=ai,
            summary_update=summary_update or self.summary, commit=True,
            sfx=sfx, sfx_reason=sfx_reason, from_guest=from_guest,
        )
        return pack

    def _attach_aida(self, ev: dict) -> dict:
        try:
            from narrator.aida_voice import get_bank
            bank = get_bank()
            if self.lang == "ja" and bank.available:
                url, dur, key = bank.lookup(ev.get("text") or "")
                if url:
                    ev["audio"] = url
                    ev["audio_key"] = key
                    if dur is not None:
                        ev["audio_dur"] = dur
        except Exception:
            pass
        return ev

    def _speech_events(self, text: str, *, phase: str, ai_sfx_ev: dict | None = None) -> list:
        """冒頭はジングル＋（JA）定型挨拶クリップ＋本文。締めはチャイム（アプリ制御）。
        AI効果音はゲスト発話後〜TTS前の隙間用に speech の前へ。"""
        events = []
        show_intro = phase == "opening" and self.chunk_index == 0
        if show_intro:
            events.append({"kind": "jingle", "url": JINGLE_URL, "wait_sec": JINGLE_WAIT_SEC,
                           "bgm_url": "/static/sfx/self/bgm_lazy_theme.wav", "role": "opening"})
        if ai_sfx_ev and ai_sfx_ev.get("played") and ai_sfx_ev.get("url"):
            events.append({
                "kind": "ai_sfx",
                "tag": ai_sfx_ev.get("tag"),
                "url": ai_sfx_ev.get("url"),
                "reason": ai_sfx_ev.get("reason"),
                "play_window": "pre_tts",
                "sfx_id": "sfx_" + str(ai_sfx_ev.get("tag") or ""),
            })
        body = (text or "").strip()
        if show_intro and self.lang == "ja" and body.startswith(AIDA_GREETING_JA):
            greet = AIDA_GREETING_JA
            rest = body[len(greet):].strip()
            events.append(self._attach_aida({"kind": "speech", "text": greet, "lang": self.lang}))
            if rest:
                events.append(self._attach_aida({"kind": "speech", "text": rest, "lang": self.lang}))
        else:
            events.append(self._attach_aida({"kind": "speech", "text": body, "lang": self.lang}))
        if phase == "closing":
            events.append({"kind": "sfx", "url": CLOSING_SFX_URL, "role": "closing",
                           "sfx_id": "chime_close", "wait_after_speech": True})
        return events

    def _build_pack(self, text, *, phase, invite, ai, summary_update, commit: bool,
                    sfx=None, sfx_reason="", from_guest: bool = False) -> dict:
        if phase == "opening":
            invite = True
        repeated = self._question_repeated(text or "")
        # AI 効果音：ゲスト発話への反応時のみ候補。再生はクライアントが隙間で判定。
        decision = None
        if from_guest and phase != "opening" and phase != "closing":
            decision = self.ai_sfx.decide(
                sfx, sfx_reason,
                guest_text=self._last_listener(),
                host_text=text or "",
                show_elapsed_sec=self.elapsed_sec(),
            )
            self._last_ai_sfx_decision = decision
        elif sfx and sfx != "none":
            decision = self.ai_sfx.decide(
                sfx, sfx_reason,
                guest_text=self._last_listener(),
                host_text=text or "",
                show_elapsed_sec=self.elapsed_sec(),
                force_skip="not_after_guest",
            )
            self._last_ai_sfx_decision = decision
        events = self._speech_events(text, phase=phase, ai_sfx_ev=decision if (decision and decision.get("played")) else None)
        pack = {
            "kind": "chunk",
            "text": text,
            "events": events,
            "phase": phase,
            "invite": invite,
            "awaiting_guest": self._compute_awaiting_guest(text, invite=invite, phase=phase),
            "awaiting_listener": self._compute_awaiting_guest(text, invite=invite, phase=phase),
            "wait_sec": DEFAULT_INVITE_WAIT_SEC if self._compute_awaiting_guest(text, invite=invite, phase=phase) else 0,
            "lang": self.lang,
            "stt_lang": STT_LANG[self.lang],
            "chunk_index": self.chunk_index + (1 if commit else 0),
            "calls": self.calls,
            "max_calls": self.max_calls,
            "topic": {"id": self.topic.get("id"), "title": self.topic.get("title")},
            "ai": ai,
            "done": phase == "closing" and commit,
            "summary": summary_update,
            "mode": "freetalk",
            "guest_name": self.guest_name,
            "opening_stage": self.opening_stage,
            "host_questions_asked": list(self.host_questions),
            "ai_sfx": decision,
            "ai_sfx_log": list(self.ai_sfx.log[-20:]),
            "hum": {
                "enabled": self.hum.enabled,
                "pick": self.hum.pick,
                "clip_id": self.hum.clip_id,
                "url": hum_mod.clip_url(self.hum.clip_id),
                "count": self.hum.played_count,
            },
            "hum_log": list(self.hum.log[-20:]),
            "lottery": {
                "enabled": self.lottery_enabled,
                "stage": self.lottery_stage,
                "chat_sec": self.lottery_chat_sec,
            },
            "measurement": {
                "label": "計測",
                "llm_ms": (ai or {}).get("latency_ms"),
                "llm_model": (ai or {}).get("model") or (ai or {}).get("provider"),
                "llm_provider": (ai or {}).get("provider"),
                "question_repeated_previous": repeated,
                "reply_text": text,
                "ai_sfx": decision,
                "hum": self._last_hum_decision,
            },
            **self._conversation_state_fields(),
            **self._timing_fields(),
        }
        if commit:
            return self._commit_pack(pack)
        pack["chunk_index"] = self.chunk_index + 1  # preview index
        return pack

    def _commit_pack(self, pack: dict) -> dict:
        self.chunk_index += 1
        pack["chunk_index"] = self.chunk_index
        self.phase = pack.get("phase") or self.phase
        self.summary = pack.get("summary") or self.summary
        if "awaiting_guest" in pack:
            self.awaiting_guest = bool(pack.get("awaiting_guest"))
        elif "awaiting_listener" in pack:
            self.awaiting_guest = bool(pack.get("awaiting_listener"))
        host_text = pack.get("text") or ""
        # 鼻歌だけのパックは空テキスト — ターン履歴には載せない
        hum_only = bool((pack.get("hum") or {}).get("played")) and not host_text
        if not hum_only:
            host_turn = {"role": "host", "text": host_text, "phase": self.phase}
            # 直近ゲスト utterance_id があれば紐付け（キャンセル時にまとめて除去）
            if self._last_utterance_id:
                host_turn["utterance_id"] = self._last_utterance_id
            self.turns.append(host_turn)
            self._remember_host_questions(host_text)
        pack["host_questions_asked"] = list(self.host_questions)
        pack.update(self._conversation_state_fields())
        if pack.get("phase") == "closing":
            self.done = True
            pack["done"] = True
        pack["calls"] = self.calls
        pack["lang"] = self.lang
        pack["stt_lang"] = STT_LANG[self.lang]
        # 締め応答には、クリア前の wrap_mode を残す
        prev_wrap = pack.get("wrap_mode")
        pack.update(self._timing_fields())
        if pack.get("phase") == "closing" and prev_wrap:
            pack["wrap_mode"] = prev_wrap
        if pack.get("phase") == "closing":
            self.wrap_requested = False
        return pack

    def _pack_noop_after_dup(self) -> dict:
        """同一ゲスト発話の再送：新しい LLM 呼び出しはしない。"""
        last_host = ""
        for t in reversed(self.turns):
            if t.get("role") == "host":
                last_host = t.get("text") or ""
                break
        return {
            "kind": "chunk", "text": last_host, "events": [], "phase": self.phase,
            "invite": self.phase in ("invite", "opening", "react"),
            "awaiting_listener": True, "wait_sec": DEFAULT_INVITE_WAIT_SEC, "lang": self.lang,
            "stt_lang": STT_LANG[self.lang], "chunk_index": self.chunk_index,
            "calls": self.calls, "max_calls": self.max_calls,
            "topic": {"id": self.topic.get("id"), "title": self.topic.get("title")},
            "ai": dict(self.last_ai or {}, state="deduped", reason="duplicate_utterance"),
            "done": False, "summary": self.summary, "mode": "freetalk",
            "guest_name": self.guest_name,
            "opening_stage": self.opening_stage,
            "host_questions_asked": list(self.host_questions),
            "deduped": True,
            **self._timing_fields(),
        }

    def _pack_done(self) -> dict:
        return {
            "kind": "done", "done": True, "text": "", "events": [], "phase": "closing",
            "lang": self.lang, "chunk_index": self.chunk_index, "calls": self.calls,
            "max_calls": self.max_calls, "topic": {"id": self.topic.get("id"), "title": self.topic.get("title")},
            "ai": self.last_ai, "mode": "freetalk",
            "host_questions_asked": list(self.host_questions),
            **self._timing_fields(),
        }
