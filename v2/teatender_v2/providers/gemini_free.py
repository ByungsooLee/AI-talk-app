"""Gemini free-tier adapter — network disabled by default.

Uses env name GEMINI_FREE_API_KEY only. Never reads GEMINI_API_KEY / OPENAI_API_KEY.
Even with a key present, network stays off unless TEATENDER_V2_ALLOW_NETWORK=1
AND SessionConfig.allow_network AND a budget reservation id.
"""

from __future__ import annotations

from typing import Any

from teatender_v2.config.settings import load_settings, read_free_api_key
from teatender_v2.providers.base import (
    ProviderCapability,
    ProviderEvent,
    RealtimeVoiceProvider,
    SessionConfig,
    StartResult,
)
from teatender_v2.providers.mock import MockRealtimeProvider


class GeminiFreeRealtimeProvider(RealtimeVoiceProvider):
    name = "gemini_free"
    capabilities = frozenset(
        {
            ProviderCapability.AUDIO,
            ProviderCapability.VISION,
        }
    )
    is_billed = False

    def __init__(self) -> None:
        self._fallback = MockRealtimeProvider()
        self._network_armed = False

    def _gate(self, config: SessionConfig) -> tuple[bool, str]:
        settings = load_settings()
        if self.is_billed:
            return False, "billed_provider_forbidden"
        if not config.reservation_id and settings.require_budget_reservation:
            return False, "budget_reservation_required"
        key_present = read_free_api_key() is not None
        if not key_present:
            return False, "gemini_free_key_missing"
        if not (settings.allow_network and config.allow_network):
            return False, "network_disabled"
        # Foundation still does not open sockets — prepare path only.
        return False, "network_stubbed_prepare_harness_only"

    def start(self, config: SessionConfig) -> StartResult:
        ok, reason = self._gate(config)
        if not ok:
            # Degrade to local mock behaviour without claiming a live API session.
            mock = self._fallback.start(config)
            return StartResult(
                ok=True,
                reason=f"degraded_to_mock:{reason}",
                provider_name=self.name,
                events=mock.events
                + [ProviderEvent("status", {"network": False, "gate": reason})],
            )
        # Unreachable until a future free-tier live adapter is explicitly enabled.
        return StartResult(False, "unreachable", self.name)

    def send_audio(self, chunk: bytes) -> list[ProviderEvent]:
        return self._fallback.send_audio(chunk)

    def send_vision_frame(self, frame: bytes) -> list[ProviderEvent]:
        return self._fallback.send_vision_frame(frame)

    def disable_vision(self) -> None:
        self._fallback.disable_vision()

    def stop(self, reason: str = "user") -> list[ProviderEvent]:
        return self._fallback.stop(reason)

    def health(self) -> dict[str, Any]:
        settings = load_settings()
        return {
            "provider": self.name,
            "billed": False,
            "ready": True,
            "key_present": settings.has_gemini_free_key,
            "network_allowed": settings.allow_network,
            "live_calls": False,
        }
