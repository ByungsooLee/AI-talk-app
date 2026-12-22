"""Consent withdrawal + deletion workflow skeleton with lineage propagation.

Audit logs must NOT store deleted personal data content.
"""

from __future__ import annotations

import json
import uuid
from typing import Optional

from teatender_v2.billing.controller import utc_now_iso
from teatender_v2.consent.draft_copy import draft_bodies
from teatender_v2.db.repository import Repository

# Workflow states (skeleton)
STATES = (
    "withdrawal_received",
    "processing_frozen",
    "public_deleting",
    "private_evaluating",
    "memory_auditing",
    "completed",
    "partial_manual",
)


class ConsentService:
    def __init__(self, repo: Repository):
        self.repo = repo

    def ensure_draft_versions(self) -> list[str]:
        bodies = draft_bodies()
        ids = []
        for locale, body in bodies.items():
            existing = self.repo.fetchone(
                "SELECT id FROM consent_versions WHERE version_label = ? AND locale = ?",
                ("consent-draft-v0", locale),
            )
            if existing:
                ids.append(existing["id"])
                continue
            cid = str(uuid.uuid4())
            self.repo.execute(
                "INSERT INTO consent_versions "
                "(id, version_label, locale, body_markdown, is_draft, created_at) "
                "VALUES (?, 'consent-draft-v0', ?, ?, 1, ?)",
                (cid, locale, body, utc_now_iso()),
            )
            ids.append(cid)
        return ids

    def register_participant(self, display_label: str) -> str:
        pid = str(uuid.uuid4())
        self.repo.execute(
            "INSERT INTO participants (id, display_label, created_at) VALUES (?, ?, ?)",
            (pid, display_label, utc_now_iso()),
        )
        return pid

    def grant_consent(self, participant_id: str, consent_version_id: str) -> str:
        cid = str(uuid.uuid4())
        self.repo.execute(
            "INSERT INTO consents "
            "(id, participant_id, consent_version_id, status, granted_at, metadata_json, created_at) "
            "VALUES (?, ?, ?, 'granted', ?, '{}', ?)",
            (cid, participant_id, consent_version_id, utc_now_iso(), utc_now_iso()),
        )
        return cid

    def request_withdrawal(
        self, consent_id: str, *, reason_code: str = "participant_request"
    ) -> str:
        consent = self.repo.fetchone("SELECT * FROM consents WHERE id = ?", (consent_id,))
        if not consent:
            raise ValueError("consent_not_found")
        wid = str(uuid.uuid4())
        self.repo.execute(
            "INSERT INTO consent_withdrawals "
            "(id, consent_id, participant_id, reason_code, received_at, status) "
            "VALUES (?, ?, ?, ?, ?, 'withdrawal_received')",
            (wid, consent_id, consent["participant_id"], reason_code, utc_now_iso()),
        )
        self.repo.execute(
            "UPDATE consents SET status = 'withdrawn' WHERE id = ?", (consent_id,)
        )
        # Freeze + create deletion request
        did = str(uuid.uuid4())
        self.repo.execute(
            "INSERT INTO deletion_requests "
            "(id, withdrawal_id, participant_id, status, created_at, result_summary) "
            "VALUES (?, ?, ?, 'received', ?, NULL)",
            (did, wid, consent["participant_id"], utc_now_iso()),
        )
        self.repo.execute(
            "INSERT INTO audit_logs "
            "(id, action, actor, target_type, target_id, detail_json, created_at) "
            "VALUES (?, 'consent_withdrawal_received', 'system', 'consent', ?, ?, ?)",
            (
                str(uuid.uuid4()),
                consent_id,
                json.dumps({"withdrawal_id": wid, "reason_code": reason_code}),
                utc_now_iso(),
            ),
        )
        return wid

    def run_deletion_skeleton(self, deletion_request_id: str) -> dict:
        """Propagate via data_lineage. Audit records IDs/actions only — no PII bodies."""

        def _do(r: Repository) -> dict:
            req = r.fetchone(
                "SELECT * FROM deletion_requests WHERE id = ?", (deletion_request_id,)
            )
            if not req:
                return {"ok": False, "reason": "not_found"}

            steps = []
            participant_id = req["participant_id"]

            def _set_status(status: str) -> None:
                r.execute(
                    "UPDATE deletion_requests SET status = ? WHERE id = ?",
                    (status, deletion_request_id),
                )
                steps.append(status)

            _set_status("frozen")
            # Stop new processing: mark open sessions
            sessions = r.fetchall(
                "SELECT id FROM conversation_sessions WHERE participant_id = ? "
                "AND status IN ('created', 'active', 'degraded_audio')",
                (participant_id,),
            )
            for s in sessions:
                r.execute(
                    "UPDATE conversation_sessions SET status = 'aborted', end_reason = 'consent_withdrawn', "
                    "ended_at = ? WHERE id = ?",
                    (utc_now_iso(), s["id"]),
                )

            _set_status("public_deleting")
            session_ids = [
                row["id"]
                for row in r.fetchall(
                    "SELECT id FROM conversation_sessions WHERE participant_id = ?",
                    (participant_id,),
                )
            ]
            for sid in session_ids:
                lineage = r.fetchall(
                    "SELECT * FROM data_lineage WHERE session_id = ? AND unlinked_at IS NULL",
                    (sid,),
                )
                for link in lineage:
                    key = f"del:{deletion_request_id}:{link['entity_type']}:{link['entity_id']}"
                    # Idempotent job insert
                    existing = r.fetchone(
                        "SELECT id FROM deletion_jobs WHERE idempotency_key = ?", (key,)
                    )
                    if existing:
                        continue
                    jid = str(uuid.uuid4())
                    r.execute(
                        "INSERT INTO deletion_jobs "
                        "(id, request_id, entity_type, entity_id, action, status, idempotency_key, created_at) "
                        "VALUES (?, ?, ?, ?, 'delete', 'pending', ?, ?)",
                        (
                            jid,
                            deletion_request_id,
                            link["entity_type"],
                            link["entity_id"],
                            key,
                            utc_now_iso(),
                        ),
                    )
                    self._apply_entity_delete(r, link["entity_type"], link["entity_id"])
                    r.execute(
                        "UPDATE deletion_jobs SET status = 'completed', completed_at = ? WHERE id = ?",
                        (utc_now_iso(), jid),
                    )
                    r.execute(
                        "UPDATE data_lineage SET unlinked_at = ? WHERE id = ?",
                        (utc_now_iso(), link["id"]),
                    )

            _set_status("private_evaluating")
            # Soft-delete private media / transcripts for sessions
            for sid in session_ids:
                r.execute(
                    "UPDATE media_assets SET deleted_at = ? WHERE session_id = ? AND deleted_at IS NULL",
                    (utc_now_iso(), sid),
                )
                r.execute(
                    "UPDATE transcripts SET text_body = '[redacted]', deleted_at = ? "
                    "WHERE session_id = ? AND deleted_at IS NULL",
                    (utc_now_iso(), sid),
                )

            _set_status("memory_auditing")
            # Quarantine memory proposals tied to these sessions (Domain C has no participant_id)
            for sid in session_ids:
                r.execute(
                    "UPDATE memory_proposals SET status = 'quarantined' "
                    "WHERE source_session_id = ? AND status NOT IN ('deleted', 'rejected')",
                    (sid,),
                )
                r.execute(
                    "UPDATE language_expressions SET source_session_id = NULL, updated_at = ? "
                    "WHERE source_session_id = ?",
                    (utc_now_iso(), sid),
                )

            summary = {
                "sessions_touched": len(session_ids),
                "steps": steps + ["completed"],
                "note": "PII content not stored in audit; transcripts redacted",
            }
            r.execute(
                "UPDATE deletion_requests SET status = 'completed', completed_at = ?, result_summary = ? "
                "WHERE id = ?",
                (utc_now_iso(), json.dumps(summary), deletion_request_id),
            )
            r.execute(
                "UPDATE consent_withdrawals SET status = 'completed' WHERE id = ?",
                (req["withdrawal_id"],),
            )
            r.execute(
                "INSERT INTO audit_logs "
                "(id, action, actor, target_type, target_id, detail_json, created_at) "
                "VALUES (?, 'deletion_completed', 'system', 'deletion_request', ?, ?, ?)",
                (
                    str(uuid.uuid4()),
                    deletion_request_id,
                    json.dumps(
                        {
                            "sessions_touched": len(session_ids),
                            "pii_in_log": False,
                        }
                    ),
                    utc_now_iso(),
                ),
            )
            # Soft-delete participant label
            r.execute(
                "UPDATE participants SET deleted_at = ?, display_label = '[deleted]' WHERE id = ?",
                (utc_now_iso(), participant_id),
            )
            return {"ok": True, **summary}

        return self.repo.with_transaction(_do)

    @staticmethod
    def _apply_entity_delete(r: Repository, entity_type: str, entity_id: str) -> None:
        now = utc_now_iso()
        if entity_type == "content_drafts":
            r.execute(
                "UPDATE content_drafts SET deleted_at = ?, status = 'deleted' WHERE id = ?",
                (now, entity_id),
            )
        elif entity_type == "publication_jobs":
            r.execute(
                "UPDATE publication_jobs SET deleted_at = ?, status = 'deleted' WHERE id = ?",
                (now, entity_id),
            )
        elif entity_type == "media_assets":
            r.execute(
                "UPDATE media_assets SET deleted_at = ? WHERE id = ?", (now, entity_id)
            )
        elif entity_type == "memory_entries":
            r.execute(
                "UPDATE memory_entries SET deleted_at = ?, content = '[deleted]' WHERE id = ?",
                (now, entity_id),
            )
        # Unknown types: job still marked completed at caller; no PII logged

    def link_lineage(
        self, session_id: Optional[str], entity_type: str, entity_id: str
    ) -> str:
        lid = str(uuid.uuid4())
        self.repo.execute(
            "INSERT OR IGNORE INTO data_lineage "
            "(id, session_id, entity_type, entity_id, created_at) VALUES (?, ?, ?, ?, ?)",
            (lid, session_id, entity_type, entity_id, utc_now_iso()),
        )
        return lid
