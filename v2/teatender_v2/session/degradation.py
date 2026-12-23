"""Failure degradation order: stop vision → keep audio → end safely.

Preserve captured data; record cause and cost. No silent switch to another paid model.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Any, Optional

from teatender_v2.billing.controller import BillingController, utc_now_iso
from teatender_v2.db.repository import Repository
from teatender_v2.providers.base import RealtimeVoiceProvider, SessionConfig
from teatender_v2.providers.factory import get_provider


@dataclass
class SessionRuntime:
    session_id: str
    provider: RealtimeVoiceProvider
    reservation_id: Optional[str] = None
    vision_enabled: bool = False
    status: str = "created"
    events: list[dict[str, Any]] = field(default_factory=list)
    end_reason: Optional[str] = None
    cost_jpy: float = 0.0


class SessionOrchestrator:
    def __init__(self, repo: Repository, billing: BillingController):
        self.repo = repo
        self.billing = billing

    def create_session(
        self,
        *,
        participant_id: Optional[str] = None,
        consent_id: Optional[str] = None,
        provider_name: str = "mock",
        vision_enabled: bool = False,
        max_seconds: int = 900,
        budget_scope: str = "production",
    ) -> SessionRuntime:
        # Consent is a processing condition when participant is set:
        # require consent_id, belonging to this participant, status=granted.
        # Checked before budget reservation or provider start.
        if participant_id:
            if not consent_id:
                raise PermissionError("consent_required")
            consent = self.repo.fetchone(
                "SELECT status, participant_id FROM consents WHERE id = ?",
                (consent_id,),
            )
            if (
                not consent
                or consent["participant_id"] != participant_id
                or consent["status"] != "granted"
            ):
                raise PermissionError("consent_required")

        # Never silently pick a billed provider
        provider = get_provider(provider_name)
        if provider.is_billed:
            raise PermissionError("billed_api_forbidden")

        stop, reason = self.billing.stop_new_paid_work(budget_scope)  # type: ignore[arg-type]
        # free/mock still allowed when production stop is about paid; foundation uses free only
        if stop and reason.startswith("budget_auto_stop") and budget_scope == "production":
            # Still allow zero-cost mock
            if provider_name not in ("mock", "gemini_free", "gemini", "free"):
                raise RuntimeError(reason)

        api_name = "mock" if provider.name == "mock" else "gemini_free"
        reserve = self.billing.reserve(
            api_name,
            max_seconds,
            session_id=None,
            scope=budget_scope,  # type: ignore[arg-type]
            lane="free",
        )
        if not reserve.ok:
            raise RuntimeError(reserve.reason)

        sid = str(uuid.uuid4())
        # patch reservation with session id
        self.repo.execute(
            "UPDATE budget_reservations SET session_id = ? WHERE id = ?",
            (sid, reserve.reservation_id),
        )

        persona = self.repo.fetchone(
            "SELECT id FROM persona_versions WHERE is_active = 1 LIMIT 1"
        )
        self.repo.execute(
            "INSERT INTO conversation_sessions "
            "(id, participant_id, consent_id, persona_version_id, provider_name, status, "
            "max_seconds, vision_enabled, created_at) "
            "VALUES (?, ?, ?, ?, ?, 'created', ?, ?, ?)",
            (
                sid,
                participant_id,
                consent_id,
                persona["id"] if persona else None,
                provider.name,
                max_seconds,
                1 if vision_enabled else 0,
                utc_now_iso(),
            ),
        )

        cfg = SessionConfig(
            session_id=sid,
            max_seconds=max_seconds,
            vision_enabled=vision_enabled,
            reservation_id=reserve.reservation_id,
            allow_network=False,
            budget_scope=budget_scope,
        )
        start = provider.start(cfg)
        status = "active" if start.ok else "aborted"
        self.repo.execute(
            "UPDATE conversation_sessions SET status = ?, started_at = ? WHERE id = ?",
            (status, utc_now_iso(), sid),
        )
        rt = SessionRuntime(
            session_id=sid,
            provider=provider,
            reservation_id=reserve.reservation_id,
            vision_enabled=vision_enabled,
            status=status,
            events=[{"kind": e.kind, **e.payload} for e in start.events],
        )
        if not start.ok:
            rt.end_reason = start.reason
        return rt

    def degrade(self, rt: SessionRuntime, cause: str) -> SessionRuntime:
        """Ordered degradation: vision off → audio only → safe end."""
        if rt.vision_enabled and rt.status == "active":
            rt.vision_enabled = False
            # Disable at provider level so send_vision_frame rejects frames.
            disable = getattr(rt.provider, "disable_vision", None)
            if callable(disable):
                disable()
            rt.status = "degraded_audio"
            self.repo.execute(
                "UPDATE conversation_sessions SET status = 'degraded_audio', vision_enabled = 0 WHERE id = ?",
                (rt.session_id,),
            )
            rt.events.append(
                {"kind": "degrade", "step": "stop_vision", "cause": cause}
            )
            self._audit(rt.session_id, "degrade_stop_vision", cause)
            return rt

        # Second step: end safely, preserve data
        return self.end(rt, reason=f"degraded_end:{cause}", preserve=True)

    def end(
        self, rt: SessionRuntime, *, reason: str, preserve: bool = True
    ) -> SessionRuntime:
        rt.provider.stop(reason)
        rt.status = "ended"
        rt.end_reason = reason
        self.repo.execute(
            "UPDATE conversation_sessions SET status = 'ended', ended_at = ?, end_reason = ? WHERE id = ?",
            (utc_now_iso(), reason, rt.session_id),
        )
        if rt.reservation_id:
            ok, settle_reason = self.billing.settle(rt.reservation_id, actual_jpy=0.0)
            rt.events.append(
                {
                    "kind": "billing_settle",
                    "ok": ok,
                    "reason": settle_reason,
                    "preserved": preserve,
                }
            )
            rt.cost_jpy = 0.0
        self._audit(
            rt.session_id,
            "session_ended",
            reason,
            extra={"preserved": preserve, "cost_jpy": rt.cost_jpy},
        )
        # Never switch provider here
        return rt

    def _audit(
        self, session_id: str, action: str, cause: str, extra: Optional[dict] = None
    ) -> None:
        import json

        detail = {"cause": cause, **(extra or {})}
        self.repo.execute(
            "INSERT INTO audit_logs "
            "(id, action, actor, target_type, target_id, detail_json, created_at) "
            "VALUES (?, ?, 'system', 'session', ?, ?, ?)",
            (str(uuid.uuid4()), action, session_id, json.dumps(detail), utc_now_iso()),
        )
