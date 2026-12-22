"""Language-expression learning states: 学習候補/承認済み/使用中/使用停止/却下."""

from __future__ import annotations

import uuid
from typing import Optional

from teatender_v2.billing.controller import utc_now_iso
from teatender_v2.db.repository import Repository

# Internal status codes ↔ Japanese labels
STATUS_LABELS = {
    "candidate": "学習候補",
    "approved": "承認済み",
    "active": "使用中",
    "suspended": "使用停止",
    "rejected": "却下",
}

ALLOWED_TRANSITIONS = {
    "candidate": {"approved", "rejected"},
    "approved": {"active", "rejected"},
    "active": {"suspended"},
    "suspended": {"active"},
    "rejected": set(),
}


class ExpressionStore:
    def __init__(self, repo: Repository):
        self.repo = repo

    def add_candidate(
        self,
        expression: str,
        *,
        locale: str = "en",
        source_session_id: Optional[str] = None,
    ) -> str:
        eid = str(uuid.uuid4())
        now = utc_now_iso()
        self.repo.execute(
            "INSERT INTO language_expressions "
            "(id, expression, locale, status, source_session_id, created_at, updated_at) "
            "VALUES (?, ?, ?, 'candidate', ?, ?, ?)",
            (eid, expression.strip(), locale, source_session_id, now, now),
        )
        aid = str(uuid.uuid4())
        token = str(uuid.uuid4())
        self.repo.execute(
            "INSERT INTO approval_requests "
            "(id, kind, target_id, status, requires_explicit_confirm, created_at, decision_token) "
            "VALUES (?, 'expression', ?, 'pending', 1, ?, ?)",
            (aid, eid, now, token),
        )
        return eid

    def transition(
        self,
        expression_id: str,
        new_status: str,
        *,
        decision_token: Optional[str] = None,
        note: str = "",
        actor: str = "owner",
    ) -> tuple[bool, str]:
        if new_status not in STATUS_LABELS:
            return False, "invalid_status"

        def _do(r: Repository) -> tuple[bool, str]:
            row = r.fetchone(
                "SELECT * FROM language_expressions WHERE id = ?", (expression_id,)
            )
            if not row:
                return False, "not_found"
            cur = row["status"]
            if new_status not in ALLOWED_TRANSITIONS.get(cur, set()):
                return False, f"illegal_transition:{cur}->{new_status}"

            # Approvals require explicit token via approval_requests
            if new_status in ("approved", "active") and cur in ("candidate", "approved"):
                appr = r.fetchone(
                    "SELECT * FROM approval_requests WHERE kind = 'expression' "
                    "AND target_id = ? AND status = 'pending'",
                    (expression_id,),
                )
                if appr:
                    if not decision_token or decision_token != appr["decision_token"]:
                        return False, "invalid_decision_token"
                    r.execute(
                        "UPDATE approval_requests SET status = 'approved', decided_at = ?, decided_by = ? "
                        "WHERE id = ?",
                        (utc_now_iso(), actor, appr["id"]),
                    )

            r.execute(
                "UPDATE language_expressions SET status = ?, updated_at = ?, decision_note = ? "
                "WHERE id = ?",
                (new_status, utc_now_iso(), note or None, expression_id),
            )
            r.execute(
                "INSERT INTO audit_logs "
                "(id, action, actor, target_type, target_id, detail_json, created_at) "
                "VALUES (?, 'expression_status', ?, 'language_expression', ?, ?, ?)",
                (
                    str(uuid.uuid4()),
                    actor,
                    expression_id,
                    f'{{"from":"{cur}","to":"{new_status}","label":"{STATUS_LABELS[new_status]}"}}',
                    utc_now_iso(),
                ),
            )
            return True, new_status

        return self.repo.with_transaction(_do)

    def list_by_status(self, status: Optional[str] = None) -> list[dict]:
        if status:
            rows = self.repo.fetchall(
                "SELECT * FROM language_expressions WHERE status = ? ORDER BY created_at",
                (status,),
            )
        else:
            rows = self.repo.fetchall(
                "SELECT * FROM language_expressions ORDER BY created_at"
            )
        for r in rows:
            r["status_label"] = STATUS_LABELS.get(r["status"], r["status"])
        return rows

    def active_for_prompt(self) -> list[str]:
        rows = self.repo.fetchall(
            "SELECT expression FROM language_expressions WHERE status = 'active'"
        )
        return [r["expression"] for r in rows]
