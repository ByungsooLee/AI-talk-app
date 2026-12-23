"""Consent must bind to the same participant before session start."""

from __future__ import annotations

import unittest

from teatender_v2.billing.controller import BillingController
from teatender_v2.config.settings import Settings
from teatender_v2.consent.withdrawal import ConsentService
from teatender_v2.db.sqlite_repo import SqliteRepository
from teatender_v2.session.degradation import SessionOrchestrator


class ConsentSessionGateTests(unittest.TestCase):
    def setUp(self) -> None:
        self.repo = SqliteRepository(":memory:")
        self.billing = BillingController(
            self.repo, Settings(production_monthly_budget_jpy=5000.0)
        )
        self.orch = SessionOrchestrator(self.repo, self.billing)
        self.consent = ConsentService(self.repo)
        self.consent.ensure_draft_versions()
        ver = self.repo.fetchone("SELECT id FROM consent_versions LIMIT 1")
        self.ver_id = ver["id"]
        self.p1 = self.consent.register_participant("guest-a")
        self.p2 = self.consent.register_participant("guest-b")
        self.c1 = self.consent.grant_consent(self.p1, self.ver_id)
        self.c2 = self.consent.grant_consent(self.p2, self.ver_id)

    def tearDown(self) -> None:
        self.repo.close()

    def test_missing_consent_rejected(self) -> None:
        with self.assertRaises(PermissionError) as ctx:
            self.orch.create_session(participant_id=self.p1, consent_id=None)
        self.assertEqual(str(ctx.exception), "consent_required")
        # No session row / no reservation leaked for the failed attempt
        sessions = self.repo.fetchall("SELECT id FROM conversation_sessions")
        self.assertEqual(sessions, [])

    def test_other_participants_consent_rejected(self) -> None:
        with self.assertRaises(PermissionError) as ctx:
            self.orch.create_session(participant_id=self.p1, consent_id=self.c2)
        self.assertEqual(str(ctx.exception), "consent_required")

    def test_own_granted_consent_ok(self) -> None:
        rt = self.orch.create_session(participant_id=self.p1, consent_id=self.c1)
        self.assertEqual(rt.status, "active")
        row = self.repo.fetchone(
            "SELECT participant_id, consent_id FROM conversation_sessions WHERE id = ?",
            (rt.session_id,),
        )
        self.assertEqual(row["participant_id"], self.p1)
        self.assertEqual(row["consent_id"], self.c1)


if __name__ == "__main__":
    unittest.main()
