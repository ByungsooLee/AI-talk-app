"""Billed provider stubs — always refuse. Never read billed env keys for calls."""

from __future__ import annotations

from typing import Any

from teatender_v2.providers.base import (
    ProviderCapability,
    ProviderEvent,
    RealtimeVoiceProvider,
    SessionConfig,
    StartResult,
)


class BilledProviderStub(RealtimeVoiceProvider):
    """Placeholder adapters for future wiring. Hard-blocked per owner decision."""

    is_billed = True

    def __init__(self, name: str):
        self.name = name
        self.capabilities = frozenset(
            {ProviderCapability.AUDIO, ProviderCapability.VISION}
        )

    def start(self, config: SessionConfig) -> StartResult:
        return StartResult(
            ok=False,
            reason="billed_api_forbidden",
            provider_name=self.name,
            events=[
                ProviderEvent(
                    "error",
                    {
                        "reason": "billed_api_forbidden",
                        "message": "Owner decision: do not call GEMINI_API_KEY or OPENAI_API_KEY",
                    },
                )
            ],
        )

    def send_audio(self, chunk: bytes) -> list[ProviderEvent]:
        return [ProviderEvent("error", {"reason": "billed_api_forbidden"})]

    def send_vision_frame(self, frame: bytes) -> list[ProviderEvent]:
        return [ProviderEvent("error", {"reason": "billed_api_forbidden"})]

    def stop(self, reason: str = "user") -> list[ProviderEvent]:
        return [ProviderEvent("status", {"state": "rejected", "reason": reason})]

    def disable_vision(self) -> None:
        return None

    def health(self) -> dict[str, Any]:
        return {
            "provider": self.name,
            "billed": True,
            "ready": False,
            "blocked": True,
        }


def openai_stub() -> BilledProviderStub:
    return BilledProviderStub("openai_live")


def gemini_billed_stub() -> BilledProviderStub:
    return BilledProviderStub("gemini_billed")
