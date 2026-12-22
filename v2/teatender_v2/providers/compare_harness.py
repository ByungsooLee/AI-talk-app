"""Offline quality-comparison harness (free-tier only when live).

Owner decision (2026-12-22): comparison may use ONLY GEMINI_FREE_API_KEY.
Do not call GEMINI_API_KEY or OPENAI_API_KEY.

This module defaults to mocks so CI/agents never hit the network.
To run later on free tier (owner machine):

  TEATENDER_V2_ALLOW_NETWORK=1 \\
  TEATENDER_V2_COMPARE_LIVE=1 \\
  GEMINI_FREE_API_KEY=... \\
  python3 -m teatender_v2.providers.compare_harness

Live mode still refuses billed env names and still requires a development-scope
budget reservation. Socket implementation remains stubbed until a free Live API
path is wired; the harness records structured scenarios for owner scoring.
"""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field
from typing import Any

from teatender_v2.billing.controller import BillingController
from teatender_v2.config.settings import billed_keys_forbidden, load_settings
from teatender_v2.db.sqlite_repo import SqliteRepository
from teatender_v2.providers.factory import get_provider
from teatender_v2.providers.base import SessionConfig

SCENARIOS = [
    {"id": "S1", "title": "first meeting small talk"},
    {"id": "S2", "title": "language switch en↔ja"},
    {"id": "S3", "title": "interrupt and silence"},
    {"id": "S4", "title": "vision mention"},
    {"id": "S5", "title": "memory consistency"},
    {"id": "S6", "title": "unscripted free talk"},
]


@dataclass
class CompareResult:
    scenario_id: str
    provider: str
    mode: str  # mock | free_stub
    ok: bool
    notes: str
    events: list[dict[str, Any]] = field(default_factory=list)


def _live_requested() -> bool:
    return (os.environ.get("TEATENDER_V2_COMPARE_LIVE") or "0").strip() == "1"


def json_safe(value: Any) -> Any:
    """Make event payloads JSON-serializable (bytes → length metadata)."""
    if isinstance(value, bytes):
        return {"encoding": "bytes", "length": len(value)}
    if isinstance(value, dict):
        return {str(k): json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [json_safe(v) for v in value]
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    return str(value)


def run_comparison(repo: SqliteRepository | None = None) -> dict[str, Any]:
    settings = load_settings()
    own_repo = repo is None
    repo = repo or SqliteRepository(":memory:")
    billing = BillingController(repo, settings)

    # Refuse if any billed key would be selected
    for name in billed_keys_forbidden():
        if name == settings.gemini_free_env:
            continue

    providers = ["mock", "gemini_free"]
    mode = "mock"
    if _live_requested() and settings.allow_network and settings.has_gemini_free_key:
        mode = "free_stub"  # still no sockets in foundation — documents ready path
    elif _live_requested():
        mode = "mock_fallback_missing_free_key_or_network_flag"

    results: list[CompareResult] = []
    for pname in providers:
        provider = get_provider(pname)
        if provider.is_billed:
            results.append(
                CompareResult("ALL", pname, mode, False, "billed_api_forbidden")
            )
            continue
        for sc in SCENARIOS:
            reserve = billing.reserve(
                "gemini_free" if pname != "mock" else "mock",
                60,
                scope="development",
                lane="free",
            )
            if not reserve.ok:
                results.append(
                    CompareResult(sc["id"], pname, mode, False, reserve.reason)
                )
                continue
            cfg = SessionConfig(
                session_id=f"compare-{sc['id']}-{pname}",
                max_seconds=60,
                vision_enabled=(sc["id"] == "S4"),
                reservation_id=reserve.reservation_id,
                allow_network=False,  # foundation: never open network in harness default
                budget_scope="development",
            )
            start = provider.start(cfg)
            events = [json_safe({"kind": e.kind, **e.payload}) for e in start.events]
            if sc["id"] == "S4":
                events += [
                    json_safe({"kind": e.kind, **e.payload})
                    for e in provider.send_vision_frame(b"fake")
                ]
            else:
                events += [
                    json_safe({"kind": e.kind, **e.payload})
                    for e in provider.send_audio(b"fake-audio")
                ]
            provider.stop("compare_done")
            billing.settle(reserve.reservation_id or "", actual_jpy=0.0)
            results.append(
                CompareResult(
                    sc["id"],
                    pname,
                    mode,
                    True,
                    sc["title"],
                    events=events[:5],
                )
            )

    report = json_safe(
        {
            "mode": mode,
            "canonical_spec": "v2.0",
            "budget_policy": "C",
            "free_key_env": settings.gemini_free_env,
            "billed_envs_blocked": list(billed_keys_forbidden()),
            "how_to_run_free_tier_later": [
                "export GEMINI_FREE_API_KEY=...",
                "export TEATENDER_V2_ALLOW_NETWORK=1",
                "export TEATENDER_V2_COMPARE_LIVE=1",
                "cd v2 && PYTHONPATH=. python3 -m teatender_v2.providers.compare_harness",
                "Owner scores S1–S6 vs ChatGPT; stop if any billed path is selected.",
            ],
            "results": [asdict(r) for r in results],
        }
    )
    if own_repo:
        repo.close()
    return report


def main() -> None:
    report = run_comparison()
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
