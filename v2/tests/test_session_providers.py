"""Session degradation + provider factory (offline, no network)."""

from __future__ import annotations

import unittest

from teatender_v2.billing.controller import BillingController
from teatender_v2.config.settings import Settings
from teatender_v2.db.sqlite_repo import SqliteRepository
from teatender_v2.providers.factory import get_provider
from teatender_v2.providers.compare_harness import run_comparison
from teatender_v2.session.degradation import SessionOrchestrator


class SessionProviderTests(unittest.TestCase):
    def setUp(self) -> None:
        self.repo = SqliteRepository(":memory:")
        self.settings = Settings(production_monthly_budget_jpy=5000.0)
        self.billing = BillingController(self.repo, self.settings)
        self.orch = SessionOrchestrator(self.repo, self.billing)

    def tearDown(self) -> None:
        self.repo.close()

    def test_default_mock_provider(self) -> None:
        p = get_provider("mock")
        self.assertEqual(p.name, "mock")
        self.assertFalse(p.is_billed)

    def test_billed_provider_blocked(self) -> None:
        p = get_provider("openai")
        self.assertTrue(p.is_billed)
        from teatender_v2.providers.base import SessionConfig

        start = p.start(SessionConfig(session_id="x"))
        self.assertFalse(start.ok)
        self.assertEqual(start.reason, "billed_api_forbidden")

    def test_orchestrator_rejects_billed(self) -> None:
        with self.assertRaises(PermissionError):
            self.orch.create_session(provider_name="openai_live")

    def test_degradation_order(self) -> None:
        rt = self.orch.create_session(provider_name="mock", vision_enabled=True)
        self.assertEqual(rt.status, "active")
        self.assertTrue(rt.vision_enabled)
        rt = self.orch.degrade(rt, cause="vision_api_5xx")
        self.assertEqual(rt.status, "degraded_audio")
        self.assertFalse(rt.vision_enabled)
        rt = self.orch.degrade(rt, cause="audio_unstable")
        self.assertEqual(rt.status, "ended")
        self.assertIn("degraded_end", rt.end_reason or "")
        # No silent provider switch
        self.assertEqual(rt.provider.name, "mock")
        row = self.repo.fetchone(
            "SELECT status, end_reason FROM conversation_sessions WHERE id = ?",
            (rt.session_id,),
        )
        self.assertEqual(row["status"], "ended")

    def test_compare_harness_offline(self) -> None:
        report = run_comparison(self.repo)
        self.assertEqual(report["canonical_spec"], "v2.0")
        self.assertEqual(report["budget_policy"], "C")
        self.assertIn("GEMINI_API_KEY", report["billed_envs_blocked"])
        self.assertIn("OPENAI_API_KEY", report["billed_envs_blocked"])
        self.assertTrue(any(r["ok"] for r in report["results"]))


if __name__ == "__main__":
    unittest.main()
