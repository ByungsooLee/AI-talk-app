"""Persona engine: candidates, owner approval gate, version history, safe restore."""

from __future__ import annotations

import json
import uuid
from typing import Any, Optional

from teatender_v2.billing.controller import utc_now_iso
from teatender_v2.db.repository import Repository

# Initial persona candidates (anonymized traits only — no PII)
INITIAL_CANDIDATES: list[dict[str, Any]] = [
    {
        "label": "curious-listener-v0",
        "traits": {
            "stance": "curious listener",
            "tone": "warm, concise",
            "avoids": ["lecturing", "forced humor"],
        },
    },
    {
        "label": "reflective-friend-v0",
        "traits": {
            "stance": "reflective friend",
            "tone": "calm, open questions",
            "avoids": ["interrogation", "oversharing claims"],
        },
    },
]


class PersonaEngine:
    def __init__(self, repo: Repository):
        self.repo = repo

    def seed_initial_candidates(self) -> list[str]:
        """Create pending proposals for initial persona candidates. Does not activate."""
        ids = []
        for cand in INITIAL_CANDIDATES:
            pid = str(uuid.uuid4())
            self.repo.execute(
                "INSERT INTO memory_proposals "
                "(id, status, summary, payload_json, source_session_id, created_at) "
                "VALUES (?, 'pending_approval', ?, ?, NULL, ?)",
                (
                    pid,
                    f"Initial persona candidate: {cand['label']}",
                    json.dumps({"kind": "persona_init", **cand}, ensure_ascii=False),
                    utc_now_iso(),
                ),
            )
            aid = str(uuid.uuid4())
            token = str(uuid.uuid4())
            self.repo.execute(
                "INSERT INTO approval_requests "
                "(id, kind, target_id, status, requires_explicit_confirm, created_at, decision_token) "
                "VALUES (?, 'persona', ?, 'pending', 1, ?, ?)",
                (aid, pid, utc_now_iso(), token),
            )
            ids.append(pid)
        return ids

    def propose_change(
        self,
        summary: str,
        after_traits: dict,
        *,
        source_session_id: Optional[str] = None,
        reason: str = "",
    ) -> tuple[str, str]:
        """Create a change proposal + approval request. Returns (proposal_id, approval_id)."""
        active = self.active_version()
        before = json.loads(active["traits_json"]) if active else {}
        pid = str(uuid.uuid4())
        self.repo.execute(
            "INSERT INTO memory_proposals "
            "(id, status, summary, payload_json, source_session_id, created_at) "
            "VALUES (?, 'pending_approval', ?, ?, ?, ?)",
            (
                pid,
                summary,
                json.dumps(
                    {
                        "kind": "persona_change",
                        "before": before,
                        "after": after_traits,
                        "reason": reason,
                    },
                    ensure_ascii=False,
                ),
                source_session_id,
                utc_now_iso(),
            ),
        )
        aid = str(uuid.uuid4())
        token = str(uuid.uuid4())
        self.repo.execute(
            "INSERT INTO approval_requests "
            "(id, kind, target_id, status, requires_explicit_confirm, created_at, decision_token) "
            "VALUES (?, 'persona', ?, 'pending', 1, ?, ?)",
            (aid, pid, utc_now_iso(), token),
        )
        return pid, aid

    def active_version(self) -> Optional[dict]:
        return self.repo.fetchone(
            "SELECT * FROM persona_versions WHERE is_active = 1 ORDER BY version_number DESC LIMIT 1"
        )

    def approve(
        self,
        approval_id: str,
        *,
        decision_token: str,
        actor: str = "owner",
    ) -> tuple[bool, str]:
        """Apply only with explicit decision_token. Ambiguous chat text must not call this."""

        def _do(r: Repository) -> tuple[bool, str]:
            appr = r.fetchone(
                "SELECT * FROM approval_requests WHERE id = ?", (approval_id,)
            )
            if not appr:
                return False, "approval_not_found"
            if appr["status"] != "pending":
                return False, "already_decided"
            if not appr["requires_explicit_confirm"]:
                return False, "explicit_confirm_required"
            if not decision_token or decision_token != appr["decision_token"]:
                return False, "invalid_decision_token"

            prop = r.fetchone(
                "SELECT * FROM memory_proposals WHERE id = ?", (appr["target_id"],)
            )
            if not prop or prop["status"] != "pending_approval":
                return False, "proposal_not_pending"

            payload = json.loads(prop["payload_json"])
            after = payload.get("after") or payload.get("traits") or {}
            before = payload.get("before") or {}

            row = r.fetchone(
                "SELECT COALESCE(MAX(version_number), 0) AS m FROM persona_versions"
            )
            next_n = int(row["m"]) + 1
            vid = str(uuid.uuid4())
            r.execute("UPDATE persona_versions SET is_active = 0 WHERE is_active = 1")
            r.execute(
                "INSERT INTO persona_versions "
                "(id, version_number, label, traits_json, is_active, created_at, restored_from) "
                "VALUES (?, ?, ?, ?, 1, ?, NULL)",
                (
                    vid,
                    next_n,
                    payload.get("label") or f"persona-v{next_n}",
                    json.dumps(after, ensure_ascii=False),
                    utc_now_iso(),
                ),
            )
            from_id = None
            active_before = before
            prev = r.fetchone(
                "SELECT id FROM persona_versions WHERE version_number = ?",
                (next_n - 1,),
            )
            if prev:
                from_id = prev["id"]
            r.execute(
                "INSERT INTO persona_change_events "
                "(id, from_version_id, to_version_id, proposal_id, before_json, after_json, reason, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    str(uuid.uuid4()),
                    from_id,
                    vid,
                    prop["id"],
                    json.dumps(active_before, ensure_ascii=False),
                    json.dumps(after, ensure_ascii=False),
                    payload.get("reason") or prop["summary"],
                    utc_now_iso(),
                ),
            )
            r.execute(
                "UPDATE memory_proposals SET status = 'applied', decided_at = ?, decision_note = ? "
                "WHERE id = ?",
                (utc_now_iso(), "approved", prop["id"]),
            )
            r.execute(
                "UPDATE approval_requests SET status = 'approved', decided_at = ?, decided_by = ? "
                "WHERE id = ?",
                (utc_now_iso(), actor, approval_id),
            )
            r.execute(
                "INSERT INTO audit_logs "
                "(id, action, actor, target_type, target_id, detail_json, created_at) "
                "VALUES (?, 'persona_approved', ?, 'persona_version', ?, ?, ?)",
                (
                    str(uuid.uuid4()),
                    actor,
                    vid,
                    json.dumps({"approval_id": approval_id, "version": next_n}),
                    utc_now_iso(),
                ),
            )
            return True, vid

        return self.repo.with_transaction(_do)

    def reject(
        self, approval_id: str, *, decision_token: str, actor: str = "owner"
    ) -> tuple[bool, str]:
        def _do(r: Repository) -> tuple[bool, str]:
            appr = r.fetchone(
                "SELECT * FROM approval_requests WHERE id = ?", (approval_id,)
            )
            if not appr or appr["status"] != "pending":
                return False, "not_pending"
            if decision_token != appr["decision_token"]:
                return False, "invalid_decision_token"
            r.execute(
                "UPDATE approval_requests SET status = 'rejected', decided_at = ?, decided_by = ? "
                "WHERE id = ?",
                (utc_now_iso(), actor, approval_id),
            )
            r.execute(
                "UPDATE memory_proposals SET status = 'rejected', decided_at = ? WHERE id = ?",
                (utc_now_iso(), appr["target_id"]),
            )
            return True, "rejected"

        return self.repo.with_transaction(_do)

    def restore(
        self, version_number: int, *, actor: str = "owner", reason: str = "restore"
    ) -> tuple[bool, str]:
        """Restore a prior version. Never resurrects deleted personal data / quarantined memories."""

        def _do(r: Repository) -> tuple[bool, str]:
            src = r.fetchone(
                "SELECT * FROM persona_versions WHERE version_number = ?",
                (version_number,),
            )
            if not src:
                return False, "version_not_found"
            traits = json.loads(src["traits_json"])
            # Strip any accidental PII-like keys if present
            for banned in ("participant_id", "name", "face", "biometric", "email", "phone"):
                traits.pop(banned, None)

            row = r.fetchone(
                "SELECT COALESCE(MAX(version_number), 0) AS m FROM persona_versions"
            )
            next_n = int(row["m"]) + 1
            vid = str(uuid.uuid4())
            before = r.fetchone(
                "SELECT * FROM persona_versions WHERE is_active = 1 LIMIT 1"
            )
            before_json = before["traits_json"] if before else "{}"
            r.execute("UPDATE persona_versions SET is_active = 0 WHERE is_active = 1")
            r.execute(
                "INSERT INTO persona_versions "
                "(id, version_number, label, traits_json, is_active, created_at, restored_from) "
                "VALUES (?, ?, ?, ?, 1, ?, ?)",
                (
                    vid,
                    next_n,
                    f"restore-of-v{version_number}",
                    json.dumps(traits, ensure_ascii=False),
                    utc_now_iso(),
                    src["id"],
                ),
            )
            # Re-link only non-deleted, non-quarantined memories from source version.
            # Copy data_lineage so consent-withdrawal deletion reaches restored copies.
            mems = r.fetchall(
                "SELECT * FROM memory_entries WHERE persona_version_id = ? "
                "AND deleted_at IS NULL AND quarantined_at IS NULL",
                (src["id"],),
            )
            for m in mems:
                new_mid = str(uuid.uuid4())
                r.execute(
                    "INSERT INTO memory_entries "
                    "(id, persona_version_id, proposal_id, content, created_at, quarantined_at, deleted_at) "
                    "VALUES (?, ?, ?, ?, ?, NULL, NULL)",
                    (
                        new_mid,
                        vid,
                        m["proposal_id"],
                        m["content"],
                        utc_now_iso(),
                    ),
                )
                lineage_rows = r.fetchall(
                    "SELECT session_id FROM data_lineage "
                    "WHERE entity_type = 'memory_entries' AND entity_id = ? "
                    "AND unlinked_at IS NULL",
                    (m["id"],),
                )
                for link in lineage_rows:
                    r.execute(
                        "INSERT OR IGNORE INTO data_lineage "
                        "(id, session_id, entity_type, entity_id, created_at, unlinked_at) "
                        "VALUES (?, ?, 'memory_entries', ?, ?, NULL)",
                        (
                            str(uuid.uuid4()),
                            link["session_id"],
                            new_mid,
                            utc_now_iso(),
                        ),
                    )
            r.execute(
                "INSERT INTO persona_change_events "
                "(id, from_version_id, to_version_id, proposal_id, before_json, after_json, reason, created_at) "
                "VALUES (?, ?, ?, NULL, ?, ?, ?, ?)",
                (
                    str(uuid.uuid4()),
                    before["id"] if before else None,
                    vid,
                    before_json,
                    json.dumps(traits, ensure_ascii=False),
                    reason,
                    utc_now_iso(),
                ),
            )
            r.execute(
                "INSERT INTO audit_logs "
                "(id, action, actor, target_type, target_id, detail_json, created_at) "
                "VALUES (?, 'persona_restored', ?, 'persona_version', ?, ?, ?)",
                (
                    str(uuid.uuid4()),
                    actor,
                    vid,
                    json.dumps(
                        {
                            "restored_from_version": version_number,
                            "skipped_deleted_memories": True,
                        }
                    ),
                    utc_now_iso(),
                ),
            )
            return True, vid

        return self.repo.with_transaction(_do)

    def list_versions(self) -> list[dict]:
        return self.repo.fetchall(
            "SELECT id, version_number, label, is_active, created_at, restored_from "
            "FROM persona_versions ORDER BY version_number"
        )
