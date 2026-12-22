"""Provider-neutral realtime conversation adapter interface."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Optional


class ProviderCapability(str, Enum):
    AUDIO = "audio"
    VISION = "vision"
    FULL_DUPLEX = "full_duplex"


@dataclass
class SessionConfig:
    session_id: str
    max_seconds: int = 900
    vision_enabled: bool = False
    locale: str = "en"
    system_prompt: str = ""
    reservation_id: Optional[str] = None
    # Explicit opt-in required for any real network call
    allow_network: bool = False
    budget_scope: str = "production"


@dataclass
class ProviderEvent:
    kind: str  # audio_out | transcript | vision_note | error | status
    payload: dict[str, Any] = field(default_factory=dict)


@dataclass
class StartResult:
    ok: bool
    reason: str
    provider_name: str
    events: list[ProviderEvent] = field(default_factory=list)


class RealtimeVoiceProvider(ABC):
    """Abstract realtime voice(+optional vision) provider.

    Network calls are disabled by default. Real calls require:
      1) allow_network=True on SessionConfig AND settings.allow_network
      2) a budget reservation id
      3) free-tier only in this foundation (no billed keys)
    """

    name: str = "base"
    capabilities: frozenset[ProviderCapability] = frozenset()
    is_billed: bool = False

    @abstractmethod
    def start(self, config: SessionConfig) -> StartResult:
        ...

    @abstractmethod
    def send_audio(self, chunk: bytes) -> list[ProviderEvent]:
        ...

    @abstractmethod
    def send_vision_frame(self, frame: bytes) -> list[ProviderEvent]:
        ...

    @abstractmethod
    def stop(self, reason: str = "user") -> list[ProviderEvent]:
        ...

    def disable_vision(self) -> None:
        """Turn off vision mid-session (degradation). Default no-op for audio-only providers."""
        return None

    def health(self) -> dict[str, Any]:
        return {"provider": self.name, "billed": self.is_billed, "ready": True}
