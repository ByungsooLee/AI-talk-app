"""Billing control (Budget C): production vs development scopes.

Reuses concepts from repo-root ``usage.py`` (reserve → settle/release,
fail-closed on unknown pricing / metering failure, concurrency lock).
Does not mutate the in-process v1 ``usage`` singleton so production stays safe.

Production monthly cap: configurable, default ¥5,000.
Development/verification: tracked separately; not charged against production cap.
"""

from __future__ import annotations

import threading
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Literal, Optional

from teatender_v2.config.settings import Settings, load_settings
from teatender_v2.db.repository import Repository

TOKYO = timezone(timedelta(hours=9))
Scope = Literal["production", "development"]

# Known estimate rates (JPY/min) — stubs for offline planning. Unknown → refuse paid work.
# Free-tier / mock always 0.
KNOWN_RATES_JPY_PER_MIN: dict[str, float] = {
    "mock": 0.0,
    "gemini_free": 0.0,
    "gemini_free_live": 0.0,
    # Billed rates kept for estimate UI only — foundation never calls these APIs.
    "gemini_billed_audio": 5.5,
    "gemini_billed_av": 8.7,
    "openai_live_audio": 9.1,
    "openai_live_av": 12.7,
}

BILLED_API_NAMES = frozenset(
    {
        "gemini_billed_audio",
        "gemini_billed_av",
        "openai_live_audio",
        "openai_live_av",
        "gemini_paid_audio",
        "gemini_paid_av",
    }
)


def month_key(now: Optional[datetime] = None) -> str:
    d = now or datetime.now(TOKYO)
    if d.tzinfo is None:
        d = d.replace(tzinfo=timezone.utc).astimezone(TOKYO)
    else:
        d = d.astimezone(TOKYO)
    return d.strftime("%Y-%m")


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass
class Estimate:
    api_name: str
    seconds: int
    jpy: float
    known: bool
    reason: str = ""


@dataclass
class ReservationResult:
    ok: bool
    reservation_id: Optional[str]
    reason: str
    estimated_jpy: float = 0.0
    scope: str = "production"


class BillingController:
    """Pre-run estimate, budget reservation, concurrency-safe double-spend prevention."""

    def __init__(self, repo: Repository, settings: Optional[Settings] = None):
        self.repo = repo
        self.settings = settings or load_settings()
        self._anomaly_lock = threading.Lock()
        self._ensure_month_limits()

    def _ensure_month_limits(self) -> None:
        mk = month_key()
        for scope, limit in (
            ("production", self.settings.production_monthly_budget_jpy),
            ("development", self.settings.development_monthly_budget_jpy),
        ):
            row = self.repo.fetchone(
                "SELECT id FROM budget_limits WHERE month_key = ? AND scope = ?",
                (mk, scope),
            )
            if not row:
                self.repo.execute(
                    "INSERT INTO budget_limits "
                    "(id, month_key, scope, limit_jpy, warn_ratio, auto_stop_ratio, created_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (
                        str(uuid.uuid4()),
                        mk,
                        scope,
                        limit,
                        self.settings.warn_ratio,
                        self.settings.auto_stop_ratio,
                        utc_now_iso(),
                    ),
                )

    def estimate_max_cost(self, api_name: str, seconds: int) -> Estimate:
        if api_name not in KNOWN_RATES_JPY_PER_MIN:
            return Estimate(api_name, seconds, 0.0, known=False, reason="pricing_unknown")
        rate = KNOWN_RATES_JPY_PER_MIN[api_name]
        mins = max(seconds, 1) / 60.0
        return Estimate(api_name, seconds, round(rate * mins, 4), known=True)

    def limit_row(self, scope: Scope = "production", mk: Optional[str] = None) -> dict:
        mk = mk or month_key()
        row = self.repo.fetchone(
            "SELECT * FROM budget_limits WHERE month_key = ? AND scope = ?",
            (mk, scope),
        )
        if not row:
            self._ensure_month_limits()
            row = self.repo.fetchone(
                "SELECT * FROM budget_limits WHERE month_key = ? AND scope = ?",
                (mk, scope),
            )
        return row or {
            "limit_jpy": (
                self.settings.production_monthly_budget_jpy
                if scope == "production"
                else self.settings.development_monthly_budget_jpy
            ),
            "warn_ratio": self.settings.warn_ratio,
            "auto_stop_ratio": self.settings.auto_stop_ratio,
            "scope": scope,
        }

    def spent_and_reserved(
        self, scope: Scope = "production", mk: Optional[str] = None
    ) -> tuple[float, float]:
        mk = mk or month_key()

        def _q(r: Repository) -> tuple[float, float]:
            settled = r.fetchone(
                "SELECT COALESCE(SUM(COALESCE(actual_jpy, estimated_jpy)), 0) AS s "
                "FROM budget_reservations WHERE month_key = ? AND scope = ? AND status = 'settled'",
                (mk, scope),
            )
            reserved = r.fetchone(
                "SELECT COALESCE(SUM(estimated_jpy), 0) AS s "
                "FROM budget_reservations WHERE month_key = ? AND scope = ? AND status = 'reserved'",
                (mk, scope),
            )
            return float(settled["s"]), float(reserved["s"])

        return self.repo.with_transaction(lambda r: _q(r))

    def should_auto_stop(self, scope: Scope = "production") -> tuple[bool, str]:
        limit = self.limit_row(scope)
        spent, reserved = self.spent_and_reserved(scope)
        total = spent + reserved
        cap = float(limit["limit_jpy"])
        stop_at = cap * float(limit["auto_stop_ratio"])
        if total >= stop_at:
            return True, f"budget_auto_stop:{scope}"
        return False, ""

    def reserve(
        self,
        api_name: str,
        seconds: int,
        session_id: Optional[str] = None,
        *,
        scope: Scope = "production",
        lane: str = "free",
    ) -> ReservationResult:
        """Atomic reserve. Billed APIs are refused in this foundation."""
        if api_name in BILLED_API_NAMES or lane == "paid":
            return ReservationResult(
                False, None, "billed_api_forbidden", 0.0, scope=scope
            )

        est = self.estimate_max_cost(api_name, seconds)
        if not est.known:
            return ReservationResult(False, None, "pricing_unknown", 0.0, scope=scope)

        # Use known estimate (mock/gemini_free rates are 0). Non-zero free-lane
        # estimates still count against the chosen Budget C scope for metering tests.
        need = float(est.jpy)

        def _do(r: Repository) -> ReservationResult:
            mk = month_key()
            lim = r.fetchone(
                "SELECT * FROM budget_limits WHERE month_key = ? AND scope = ?",
                (mk, scope),
            )
            if not lim:
                default_limit = (
                    self.settings.production_monthly_budget_jpy
                    if scope == "production"
                    else self.settings.development_monthly_budget_jpy
                )
                r.execute(
                    "INSERT INTO budget_limits "
                    "(id, month_key, scope, limit_jpy, warn_ratio, auto_stop_ratio, created_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (
                        str(uuid.uuid4()),
                        mk,
                        scope,
                        default_limit,
                        self.settings.warn_ratio,
                        self.settings.auto_stop_ratio,
                        utc_now_iso(),
                    ),
                )
                lim = r.fetchone(
                    "SELECT * FROM budget_limits WHERE month_key = ? AND scope = ?",
                    (mk, scope),
                )

            spent_row = r.fetchone(
                "SELECT COALESCE(SUM(COALESCE(actual_jpy, estimated_jpy)), 0) AS s "
                "FROM budget_reservations WHERE month_key = ? AND scope = ? AND status = 'settled'",
                (mk, scope),
            )
            reserved_row = r.fetchone(
                "SELECT COALESCE(SUM(estimated_jpy), 0) AS s "
                "FROM budget_reservations WHERE month_key = ? AND scope = ? AND status = 'reserved'",
                (mk, scope),
            )
            spent = float(spent_row["s"])
            reserved = float(reserved_row["s"])
            cap = float(lim["limit_jpy"])
            stop_at = cap * float(lim["auto_stop_ratio"])

            if need > 0 and (spent + reserved + need) > stop_at:
                return ReservationResult(
                    False, None, f"budget_exceeded:{scope}", need, scope=scope
                )

            rid = str(uuid.uuid4())
            r.execute(
                "INSERT INTO budget_reservations "
                "(id, month_key, scope, session_id, api_name, estimated_jpy, status, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, 'reserved', ?)",
                (rid, mk, scope, session_id, api_name, need, utc_now_iso()),
            )
            r.execute(
                "INSERT INTO api_usage_events "
                "(id, reservation_id, session_id, api_name, lane, scope, estimated_jpy, "
                "actual_jpy, metering_ok, created_at, detail_json) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, NULL, 1, ?, '{}')",
                (
                    str(uuid.uuid4()),
                    rid,
                    session_id,
                    api_name,
                    lane,
                    scope,
                    need,
                    utc_now_iso(),
                ),
            )
            return ReservationResult(True, rid, "ok", need, scope=scope)

        return self.repo.with_transaction(_do)

    def settle(
        self,
        reservation_id: str,
        actual_jpy: Optional[float] = None,
        metering_ok: bool = True,
        failed: bool = False,
    ) -> tuple[bool, str]:
        def _do(r: Repository) -> tuple[bool, str]:
            row = r.fetchone(
                "SELECT * FROM budget_reservations WHERE id = ?", (reservation_id,)
            )
            if not row:
                return False, "not_found"
            if row["status"] != "reserved":
                return False, "already_finalized"

            if not metering_ok:
                r.execute(
                    "UPDATE budget_reservations SET status = 'settled', settled_at = ?, actual_jpy = ? "
                    "WHERE id = ?",
                    (utc_now_iso(), float(row["estimated_jpy"]), reservation_id),
                )
                r.execute(
                    "UPDATE api_usage_events SET metering_ok = 0, actual_jpy = ? WHERE reservation_id = ?",
                    (float(row["estimated_jpy"]), reservation_id),
                )
                return True, "metering_failed_fail_closed"

            if failed:
                r.execute(
                    "UPDATE budget_reservations SET status = 'released', settled_at = ?, actual_jpy = 0 "
                    "WHERE id = ?",
                    (utc_now_iso(), reservation_id),
                )
                return True, "released"

            actual = (
                float(actual_jpy) if actual_jpy is not None else float(row["estimated_jpy"])
            )
            if float(row["estimated_jpy"]) > 0 and actual > float(row["estimated_jpy"]) * 3:
                with self._anomaly_lock:
                    r.execute(
                        "INSERT INTO audit_logs "
                        "(id, action, actor, target_type, target_id, detail_json, created_at) "
                        "VALUES (?, 'billing_anomaly', 'system', 'reservation', ?, ?, ?)",
                        (
                            str(uuid.uuid4()),
                            reservation_id,
                            f'{{"actual":{actual},"estimated":{row["estimated_jpy"]}}}',
                            utc_now_iso(),
                        ),
                    )
                r.execute(
                    "UPDATE budget_reservations SET status = 'settled', settled_at = ?, actual_jpy = ? "
                    "WHERE id = ?",
                    (utc_now_iso(), actual, reservation_id),
                )
                return True, "anomaly_detected"

            r.execute(
                "UPDATE budget_reservations SET status = 'settled', settled_at = ?, actual_jpy = ? "
                "WHERE id = ?",
                (utc_now_iso(), actual, reservation_id),
            )
            r.execute(
                "UPDATE api_usage_events SET actual_jpy = ? WHERE reservation_id = ?",
                (actual, reservation_id),
            )
            return True, "settled"

        return self.repo.with_transaction(_do)

    def release(self, reservation_id: str) -> tuple[bool, str]:
        return self.settle(reservation_id, failed=True)

    def stop_new_paid_work(self, scope: Scope = "production") -> tuple[bool, str]:
        # Always stop billed work in foundation
        stop, reason = self.should_auto_stop(scope)
        if stop:
            return True, reason
        row = self.repo.fetchone(
            "SELECT id FROM api_usage_events WHERE metering_ok = 0 "
            "ORDER BY created_at DESC LIMIT 1"
        )
        if row:
            return True, "metering_failed"
        return False, ""

    def snapshot(self) -> dict:
        out = {}
        for scope in ("production", "development"):
            spent, reserved = self.spent_and_reserved(scope)  # type: ignore[arg-type]
            lim = self.limit_row(scope)  # type: ignore[arg-type]
            out[scope] = {
                "limit_jpy": float(lim["limit_jpy"]),
                "spent_jpy": spent,
                "reserved_jpy": reserved,
                "remaining_jpy": float(lim["limit_jpy"]) - spent - reserved,
            }
        return out
