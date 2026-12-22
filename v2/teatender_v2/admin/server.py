"""Minimal admin view — list sessions, proposals, approvals, usage, deletions.

Approve / publish / delete require explicit confirmation tokens.
Ambiguous chat text never counts as approval.
Optional passcode reuses v1 SHA-256[:32] cookie idea (env TEATENDER_PASSCODE).
"""

from __future__ import annotations

import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Optional
from urllib.parse import parse_qs, urlparse

from teatender_v2.billing.controller import BillingController
from teatender_v2.config.settings import load_settings
from teatender_v2.db.sqlite_repo import SqliteRepository
from teatender_v2.language.expressions import STATUS_LABELS
from teatender_v2.persona.engine import PersonaEngine
from teatender_v2.reuse.v1_bridge import passcode_cookie_sha_prefix
from teatender_v2.security.prompt_injection import assert_not_approval


def _html_escape(s: str) -> str:
    return (
        (s or "")
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )


class AdminState:
    def __init__(self, repo: SqliteRepository):
        self.repo = repo
        self.billing = BillingController(repo)
        self.persona = PersonaEngine(repo)


def build_handler(state: AdminState):
    settings = load_settings()
    passcode = os.environ.get("TEATENDER_PASSCODE") or ""
    expected_cookie = passcode_cookie_sha_prefix(passcode) if passcode else ""

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt: str, *args) -> None:  # quieter tests
            return

        def _authorized(self) -> bool:
            if not passcode:
                return True
            cookie = self.headers.get("Cookie") or ""
            return f"tt_auth={expected_cookie}" in cookie

        def _send(self, code: int, body: str, content_type: str = "text/html; charset=utf-8"):
            data = body.encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self) -> None:
            path = urlparse(self.path).path
            if path == "/health":
                self._send(200, json.dumps({"ok": True, "v2": True}), "application/json")
                return
            if not self._authorized():
                self._send(401, "<h1>401</h1><p>Passcode required (TEATENDER_PASSCODE).</p>")
                return
            if path in ("/", "/admin"):
                self._send(200, self._dashboard())
                return
            self._send(404, "not found")

        def do_POST(self) -> None:
            if not self._authorized():
                self._send(401, "unauthorized")
                return
            length = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(length).decode("utf-8") if length else ""
            form = parse_qs(raw)
            path = urlparse(self.path).path

            # Chat-like free text field must never approve
            chat = (form.get("chat_text") or [""])[0]
            if chat and assert_not_approval(chat) is False and path.endswith("/from-chat"):
                self._send(400, "chat text is never approval")
                return

            if path == "/admin/approve":
                approval_id = (form.get("approval_id") or [""])[0]
                token = (form.get("decision_token") or [""])[0]
                confirm = (form.get("confirm") or [""])[0]
                if confirm != "APPROVE":
                    self._send(400, "explicit confirm=APPROVE required")
                    return
                ok, detail = state.persona.approve(approval_id, decision_token=token)
                self._send(200 if ok else 400, json.dumps({"ok": ok, "detail": detail}), "application/json")
                return

            if path == "/admin/delete-confirm":
                req_id = (form.get("deletion_request_id") or [""])[0]
                confirm = (form.get("confirm") or [""])[0]
                if confirm != "DELETE":
                    self._send(400, "explicit confirm=DELETE required")
                    return
                from teatender_v2.consent.withdrawal import ConsentService

                result = ConsentService(state.repo).run_deletion_skeleton(req_id)
                self._send(200, json.dumps(result), "application/json")
                return

            self._send(404, "not found")

        def _dashboard(self) -> str:
            sessions = state.repo.fetchall(
                "SELECT id, provider_name, status, end_reason, created_at FROM conversation_sessions "
                "ORDER BY created_at DESC LIMIT 50"
            )
            proposals = state.repo.fetchall(
                "SELECT id, status, summary, created_at FROM memory_proposals ORDER BY created_at DESC LIMIT 50"
            )
            approvals = state.repo.fetchall(
                "SELECT id, kind, target_id, status, decision_token, created_at FROM approval_requests "
                "ORDER BY created_at DESC LIMIT 50"
            )
            usage = state.billing.snapshot()
            deletions = state.repo.fetchall(
                "SELECT id, status, created_at, completed_at, result_summary FROM deletion_requests "
                "ORDER BY created_at DESC LIMIT 50"
            )
            expressions = state.repo.fetchall(
                "SELECT id, expression, status, locale FROM language_expressions ORDER BY created_at DESC LIMIT 50"
            )

            def rows(items, keys):
                if not items:
                    return "<tr><td colspan='99'>(none)</td></tr>"
                out = []
                for it in items:
                    cells = "".join(f"<td>{_html_escape(str(it.get(k, '')))}</td>" for k in keys)
                    out.append(f"<tr>{cells}</tr>")
                return "\n".join(out)

            return f"""<!DOCTYPE html>
<html lang="ja"><head><meta charset="utf-8"/><title>TeaTender v2 Admin (minimal)</title>
<style>
body{{font-family:ui-sans-serif,system-ui;margin:1.5rem;background:#f6f3ee;color:#1a1a1a}}
h1{{font-size:1.4rem}} h2{{font-size:1.1rem;margin-top:2rem}}
table{{border-collapse:collapse;width:100%;background:#fff}}
th,td{{border:1px solid #ccc;padding:.35rem .5rem;font-size:.85rem;vertical-align:top}}
.banner{{background:#fff3cd;border:1px solid #e6c200;padding:.75rem;margin-bottom:1rem}}
.note{{color:#555;font-size:.85rem}}
code{{background:#eee;padding:0 .25rem}}
</style></head><body>
<div class="banner"><strong>DRAFT admin</strong> — Spec v2.0 canonical. Budget C:
production cap ¥{settings.production_monthly_budget_jpy:.0f} (configurable).
Billed APIs blocked. Face recognition not implemented.
Approvals require explicit token + confirm — chat text never counts.</div>
<h1>TeaTender v2 Admin</h1>
<p class="note">Provider default: <code>{settings.default_provider}</code> ·
Free key present: {settings.has_gemini_free_key} ·
Billed keys must not be called.</p>

<h2>Usage (Budget C)</h2>
<pre>{_html_escape(json.dumps(usage, indent=2))}</pre>

<h2>Sessions</h2>
<table><tr><th>id</th><th>provider</th><th>status</th><th>end_reason</th><th>created</th></tr>
{rows(sessions, ['id','provider_name','status','end_reason','created_at'])}</table>

<h2>Proposals</h2>
<table><tr><th>id</th><th>status</th><th>summary</th><th>created</th></tr>
{rows(proposals, ['id','status','summary','created_at'])}</table>

<h2>Approvals (explicit confirm required)</h2>
<table><tr><th>id</th><th>kind</th><th>target</th><th>status</th><th>token</th><th>created</th></tr>
{rows(approvals, ['id','kind','target_id','status','decision_token','created_at'])}</table>
<form method="post" action="/admin/approve" style="margin-top:0.75rem">
  <label>approval_id <input name="approval_id" required/></label>
  <label>decision_token <input name="decision_token" required/></label>
  <label>confirm <input name="confirm" placeholder="type APPROVE" required/></label>
  <button type="submit">Approve</button>
</form>

<h2>Language expressions ({_html_escape(str(STATUS_LABELS))})</h2>
<table><tr><th>id</th><th>expression</th><th>status</th><th>locale</th></tr>
{rows(expressions, ['id','expression','status','locale'])}</table>

<h2>Deletion requests</h2>
<table><tr><th>id</th><th>status</th><th>created</th><th>completed</th><th>summary</th></tr>
{rows(deletions, ['id','status','created_at','completed_at','result_summary'])}</table>
<form method="post" action="/admin/delete-confirm" style="margin-top:0.75rem">
  <label>deletion_request_id <input name="deletion_request_id" required/></label>
  <label>confirm <input name="confirm" placeholder="type DELETE" required/></label>
  <button type="submit">Run deletion skeleton</button>
</form>
</body></html>"""

    return Handler


def serve(host: str = "127.0.0.1", port: int = 8770, db_path: Optional[str] = None):
    settings = load_settings()
    path = db_path or settings.database_path
    repo = SqliteRepository(path)
    state = AdminState(repo)
    handler = build_handler(state)
    httpd = ThreadingHTTPServer((host, port), handler)
    print(f"TeaTender v2 admin on http://{host}:{port}/admin (no secrets printed)")
    httpd.serve_forever()


if __name__ == "__main__":
    serve()
