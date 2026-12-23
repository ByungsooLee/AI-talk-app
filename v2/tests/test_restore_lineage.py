"""Restored memory_entries must inherit data_lineage for deletion propagation."""

from __future__ import annotations

import unittest
import uuid

from teatender_v2.billing.controller import utc_now_iso
from teatender_v2.consent.withdrawal import ConsentService
from teatender_v2.db.sqlite_repo import SqliteRepository
from teatender_v2.persona.engine import PersonaEngine


class RestoreLineageTests(unittest.TestCase):
    def setUp(self) -> None:
        self.repo = SqliteRepository(":memory:")
        self.persona = PersonaEngine(self.repo)
        self.consent = ConsentService(self.repo)

    def tearDown(self) -> None:
        self.repo.close()

    def test_restore_copies_lineage_and_deletion_reaches_copy(self) -> None:
        ids = self.persona.seed_initial_candidates()
        appr = self.repo.fetchone(
            "SELECT * FROM approval_requests WHERE target_id = ?", (ids[0],)
        )
        ok, vid = self.persona.approve(appr["id"], decision_token=appr["decision_token"])
        self.assertTrue(ok)

        self.consent.ensure_draft_versions()
        ver = self.repo.fetchone("SELECT id FROM consent_versions LIMIT 1")
        pid = self.consent.register_participant("guest-lineage")
        cid = self.consent.grant_consent(pid, ver["id"])
        sid = str(uuid.uuid4())
        self.repo.execute(
            "INSERT INTO conversation_sessions "
            "(id, participant_id, consent_id, persona_version_id, provider_name, status, "
            "max_seconds, vision_enabled, created_at) "
            "VALUES (?, ?, ?, ?, 'mock', 'ended', 900, 0, ?)",
            (sid, pid, cid, vid, utc_now_iso()),
        )

        mid = str(uuid.uuid4())
        self.repo.execute(
            "INSERT INTO memory_entries "
            "(id, persona_version_id, proposal_id, content, created_at, quarantined_at, deleted_at) "
            "VALUES (?, ?, NULL, 'anon insight from session', ?, NULL, NULL)",
            (mid, vid, utc_now_iso()),
        )
        self.consent.link_lineage(sid, "memory_entries", mid)

        ok2, new_vid = self.persona.restore(1, reason="lineage test")
        self.assertTrue(ok2)
        copies = self.repo.fetchall(
            "SELECT id, content FROM memory_entries WHERE persona_version_id = ?",
            (new_vid,),
        )
        self.assertEqual(len(copies), 1)
        new_mid = copies[0]["id"]
        self.assertNotEqual(new_mid, mid)

        lineage = self.repo.fetchone(
            "SELECT session_id, unlinked_at FROM data_lineage "
            "WHERE entity_type = 'memory_entries' AND entity_id = ?",
            (new_mid,),
        )
        self.assertIsNotNone(lineage)
        self.assertEqual(lineage["session_id"], sid)
        self.assertIsNone(lineage["unlinked_at"])

        wid = self.consent.request_withdrawal(cid)
        req = self.repo.fetchone(
            "SELECT id FROM deletion_requests WHERE withdrawal_id = ?", (wid,)
        )
        result = self.consent.run_deletion_skeleton(req["id"])
        self.assertTrue(result["ok"])

        restored = self.repo.fetchone(
            "SELECT deleted_at, content FROM memory_entries WHERE id = ?", (new_mid,)
        )
        self.assertIsNotNone(restored["deleted_at"])
        self.assertEqual(restored["content"], "[deleted]")
        link_after = self.repo.fetchone(
            "SELECT unlinked_at FROM data_lineage "
            "WHERE entity_type = 'memory_entries' AND entity_id = ?",
            (new_mid,),
        )
        self.assertIsNotNone(link_after["unlinked_at"])


if __name__ == "__main__":
    unittest.main()
