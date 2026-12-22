"""Environment configuration — variable NAMES only; never log secret values.

Owner decisions (2026-12-22):
- Spec v2.0 is canonical (replaces 2026-12-20 Vision/Mission).
- Budget C: production ops capped (default ¥5,000/month, configurable);
  development/verification spend tracked separately and approved separately.
- Quality comparison may use ONLY free tier: GEMINI_FREE_API_KEY.
  Do NOT call GEMINI_API_KEY or OPENAI_API_KEY (both billed).

v1 naming note (existing app, unchanged):
  v1 uses GEMINI_API_KEY as the free/dev lane and GEMINI_PAID_API_KEY as paid.
  v2 follows the owner naming above for new work.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Optional


def _truthy(name: str, default: str = "0") -> bool:
    return (os.environ.get(name) or default).strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
    }


def _env_name_present(name: str) -> bool:
    """True if the variable is set to a non-empty value. Never returns the value."""
    v = os.environ.get(name)
    return bool(v and v.strip())


def _float_env(*names: str, default: float) -> float:
    for name in names:
        raw = os.environ.get(name)
        if raw is None or raw.strip() == "":
            continue
        try:
            return float(raw)
        except ValueError:
            continue
    return default


def _int_env(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        return int(raw)
    except ValueError:
        return default


@dataclass(frozen=True)
class Settings:
    """Runtime settings. Production cap configurable; Budget C separates prod vs dev."""

    # Provider selection: mock | gemini_free (network disabled unless explicit flags)
    default_provider: str = "mock"
    allow_network: bool = False
    # Hard ban on billed providers in this foundation
    allow_billed_providers: bool = False
    require_budget_reservation: bool = True

    # Budget C — production monthly cap (JPY). Default 5000; owner-configurable.
    production_monthly_budget_jpy: float = 5000.0
    # Development/verification is tracked separately (not counted against production cap).
    # Soft tracking ceiling for visibility only; policy approvals happen out-of-band.
    development_monthly_budget_jpy: float = 2000.0
    warn_ratio: float = 0.85
    auto_stop_ratio: float = 0.95

    # Session hard caps
    max_session_seconds: int = 900
    max_retries: int = 2

    database_path: str = "v2/data/teatender_v2.sqlite3"

    # Key presence flags only (never store secret values)
    has_gemini_free_key: bool = False
    has_gemini_billed_key: bool = False  # present but MUST NOT be used
    has_openai_key: bool = False  # present but MUST NOT be used
    # v1 paid key presence (also must not be used by v2 foundation)
    has_gemini_paid_v1_key: bool = False

    gemini_free_env: str = "GEMINI_FREE_API_KEY"
    gemini_billed_env: str = "GEMINI_API_KEY"
    openai_env: str = "OPENAI_API_KEY"


def load_settings() -> Settings:
    # Free: GEMINI_FREE_API_KEY. Optional fallback for local smoke: v1 free lane name
    # only when explicitly opted in via TEATENDER_V2_ACCEPT_V1_FREE_ALIAS=1
    free_env = "GEMINI_FREE_API_KEY"
    if not _env_name_present(free_env) and _truthy("TEATENDER_V2_ACCEPT_V1_FREE_ALIAS", "0"):
        if _env_name_present("GEMINI_API_KEY"):
            # Documented escape hatch only — owner default is GEMINI_FREE_API_KEY.
            free_env = "GEMINI_API_KEY"

    return Settings(
        default_provider=(os.environ.get("TEATENDER_V2_PROVIDER") or "mock").strip().lower(),
        allow_network=_truthy("TEATENDER_V2_ALLOW_NETWORK", "0"),
        allow_billed_providers=False,  # hard-coded off for foundation / owner decision
        require_budget_reservation=not _truthy("TEATENDER_V2_SKIP_BUDGET", "0"),
        production_monthly_budget_jpy=_float_env(
            "TEATENDER_V2_PRODUCTION_MONTHLY_BUDGET_JPY",
            "TEATENDER_V2_MONTHLY_BUDGET_JPY",
            default=5000.0,
        ),
        development_monthly_budget_jpy=_float_env(
            "TEATENDER_V2_DEVELOPMENT_MONTHLY_BUDGET_JPY",
            default=2000.0,
        ),
        max_session_seconds=max(30, _int_env("TEATENDER_V2_MAX_SESSION_SECONDS", 900)),
        database_path=os.environ.get("TEATENDER_V2_DATABASE_PATH")
        or "v2/data/teatender_v2.sqlite3",
        has_gemini_free_key=_env_name_present(free_env),
        has_gemini_billed_key=_env_name_present("GEMINI_API_KEY")
        and free_env != "GEMINI_API_KEY",
        has_openai_key=_env_name_present("OPENAI_API_KEY"),
        has_gemini_paid_v1_key=_env_name_present("GEMINI_PAID_API_KEY"),
        gemini_free_env=free_env,
        gemini_billed_env="GEMINI_API_KEY",
        openai_env="OPENAI_API_KEY",
    )


def read_free_api_key() -> Optional[str]:
    """Return free-tier key only. Never use billed env names. Do not log the value."""
    settings = load_settings()
    return os.environ.get(settings.gemini_free_env) or None


def billed_keys_forbidden() -> tuple[str, ...]:
    """Env names that must never be read for network calls in v2 foundation."""
    return ("GEMINI_API_KEY", "OPENAI_API_KEY", "GEMINI_PAID_API_KEY")
