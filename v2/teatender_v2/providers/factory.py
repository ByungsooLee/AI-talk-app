"""Provider factory — default mock; billed always blocked."""

from __future__ import annotations

from teatender_v2.config.settings import load_settings
from teatender_v2.providers.base import RealtimeVoiceProvider
from teatender_v2.providers.billed_stub import gemini_billed_stub, openai_stub
from teatender_v2.providers.gemini_free import GeminiFreeRealtimeProvider
from teatender_v2.providers.mock import MockRealtimeProvider

_BILLED = frozenset(
    {
        "openai",
        "openai_live",
        "gemini_billed",
        "gemini_paid",
        "gpt-live",
        "gpt_live",
    }
)


def get_provider(name: str | None = None) -> RealtimeVoiceProvider:
    settings = load_settings()
    chosen = (name or settings.default_provider or "mock").strip().lower()
    if chosen in _BILLED:
        if "openai" in chosen or "gpt" in chosen:
            return openai_stub()
        return gemini_billed_stub()
    if chosen in ("gemini_free", "gemini", "free"):
        return GeminiFreeRealtimeProvider()
    return MockRealtimeProvider()
