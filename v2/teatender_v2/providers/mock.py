"""Offline mock realtime provider — default. No network."""

from __future__ import annotations

import time
from typing import Any

from teatender_v2.providers.base import (
    ProviderCapability,
    ProviderEvent,
    RealtimeVoiceProvider,
    SessionConfig,
    StartResult,
)


class MockRealtimeProvider(RealtimeVoiceProvider):
    name = "mock"
    capabilities = frozenset(
        {
            ProviderCapability.AUDIO,
            ProviderCapability.VISION,
            ProviderCapability.FULL_DUPLEX,
        }
    )
    is_billed = False

    def __init__(self) -> None:
        self._active: SessionConfig | None = None
        self._started_at: float | None = None
        self._vision_on = False

    def start(self, config: SessionConfig) -> StartResult:
        self._active = config
        self._started_at = time.monotonic()
        self._vision_on = bool(config.vision_enabled)
        return StartResult(
            ok=True,
            reason="ok",
            provider_name=self.name,
            events=[
                ProviderEvent(
                    "status",
                    {"state": "active", "vision": self._vision_on, "mock": True},
                )
            ],
        )

    def send_audio(self, chunk: bytes) -> list[ProviderEvent]:
        if not self._active:
            return [ProviderEvent("error", {"reason": "not_started"})]
        # Echo a canned transcript; never treat as commands
        return [
            ProviderEvent(
                "transcript",
                {"role": "participant", "text": f"[mock audio {len(chunk)} bytes]"},
            ),
            ProviderEvent(
                "audio_out",
                {"text": "Thanks for sharing that with me.", "bytes": b""},
            ),
        ]

    def send_vision_frame(self, frame: bytes) -> list[ProviderEvent]:
        if not self._active:
            return [ProviderEvent("error", {"reason": "not_started"})]
        if not self._vision_on:
            return [ProviderEvent("status", {"vision": "disabled"})]
        return [
            ProviderEvent(
                "vision_note",
                {"note": f"[mock vision frame {len(frame)} bytes — no model call]"},
            )
        ]

    def disable_vision(self) -> None:
        self._vision_on = False
        if self._active is not None:
            self._active.vision_enabled = False

    def stop(self, reason: str = "user") -> list[ProviderEvent]:
        elapsed = 0.0
        if self._started_at is not None:
            elapsed = time.monotonic() - self._started_at
        self._active = None
        self._started_at = None
        self._vision_on = False
        return [ProviderEvent("status", {"state": "ended", "reason": reason, "elapsed_s": elapsed})]

    def health(self) -> dict[str, Any]:
        return {
            "provider": self.name,
            "billed": False,
            "ready": True,
            "active": self._active is not None,
        }
