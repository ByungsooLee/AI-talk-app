"""Import selected v1 modules from the repository root (read-only reuse).

Does not patch or rebind v1 globals. Safe to import in tests offline.
"""

from __future__ import annotations

import importlib
import sys
from pathlib import Path
from types import ModuleType
from typing import Any, Optional

_REPO_ROOT = Path(__file__).resolve().parents[3]


def _ensure_root_on_path() -> None:
    root = str(_REPO_ROOT)
    if root not in sys.path:
        sys.path.insert(0, root)


def import_v1(module_name: str) -> ModuleType:
    _ensure_root_on_path()
    return importlib.import_module(module_name)


def load_reply_guard() -> Optional[ModuleType]:
    try:
        return import_v1("reply_guard")
    except Exception:
        return None


def load_usage_cost() -> Optional[ModuleType]:
    try:
        return import_v1("usage_cost")
    except Exception:
        return None


def load_usage() -> Optional[ModuleType]:
    """v1 usage.py — in-memory billing. Reuse algorithms by reference only.

    Do not call paid_budget_ready / reserve against production process state from v2
    sessions; v2 has its own SQLite BillingController. Useful for reading helpers
    and documenting parity.
    """
    try:
        return import_v1("usage")
    except Exception:
        return None


def novel_words_from_v1(reply: str, listener: str) -> list[str]:
    """Reuse reply_guard.novel_words when available."""
    rg = load_reply_guard()
    if rg is None:
        return []
    return list(rg.novel_words(reply, {"listener": listener, "segment_label": "", "ask": ""}))


def passcode_cookie_sha_prefix(passcode: str) -> str:
    """Same cookie materialization idea as v1 app.py (SHA-256 hex[:32])."""
    import hashlib

    return hashlib.sha256(passcode.encode("utf-8")).hexdigest()[:32]


REUSE_CATALOG: dict[str, dict[str, Any]] = {
    "usage.py": {
        "reused": True,
        "how": "Concepts: reserve/settle, monthly budget stop, fail-closed. "
        "v2 BillingController ports the pattern to SQLite + Budget C scopes; "
        "does not share process memory with v1.",
        "not_reused_directly": "In-memory singleton would reset on Render and couple to v1.",
    },
    "usage_cost.py": {
        "reused": True,
        "how": "Optional import for estimate helpers when present; v2 also keeps local rate stubs.",
    },
    "reply_guard.py": {
        "reused": True,
        "how": "novel_words / content discipline via v1_bridge; prompt_injection adds command denylist.",
    },
    "freetalk/prompts.py": {
        "reused": True,
        "how": "Referenced for conversation-quality rules; not rewritten. Import when building live prompts.",
    },
    "freetalk/conversation_harness.py": {
        "reused": True,
        "how": "Pattern reference for offline quality harness; v2 adds providers/compare_harness.py.",
    },
    "app.py passcode auth": {
        "reused": True,
        "how": "passcode_cookie_sha_prefix mirrors SHA-256[:32] cookie material; admin uses same idea.",
    },
    "static/play.js client patterns": {
        "reused": "partial",
        "how": "Admin UI is minimal HTML; WebRTC client deferred. SFX/BGM assets stay in v1 static/.",
    },
    "tests/test_p0_p1_billing_guards.py": {
        "reused": True,
        "how": "Scenario inspiration for v2 billing tests (stop, reserve, concurrency).",
    },
    "freetalk/session.py / llm_provider.py": {
        "reused": False,
        "why": "Turn-based Web Speech + HTTP LLM path cannot satisfy realtime WebRTC v2 requirements; "
        "kept intact for production teatender-play.",
    },
    "voice.py / radio.py": {
        "reused": False,
        "why": "Tied to v1 TTS/radio pipeline; v2 uses RealtimeVoiceProvider adapters instead.",
    },
}
