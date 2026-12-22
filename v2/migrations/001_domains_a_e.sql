-- TeaTender v2.0 Domains A–E (SQLite). No biometric / face features.
-- Domain C never stores participant_id or raw PII.
-- PRAGMA foreign_keys = ON; must be set per connection.

-- ========== Domain A: participants / consents ==========
CREATE TABLE IF NOT EXISTS participants (
  id TEXT PRIMARY KEY,
  display_label TEXT NOT NULL,  -- non-identifying label for ops (e.g. "guest-042")
  created_at TEXT NOT NULL,
  deleted_at TEXT
);

CREATE TABLE IF NOT EXISTS consent_versions (
  id TEXT PRIMARY KEY,
  version_label TEXT NOT NULL,
  locale TEXT NOT NULL DEFAULT 'en',
  body_markdown TEXT NOT NULL,  -- DRAFT until legal review
  is_draft INTEGER NOT NULL DEFAULT 1,
  created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS consents (
  id TEXT PRIMARY KEY,
  participant_id TEXT NOT NULL REFERENCES participants(id),
  consent_version_id TEXT NOT NULL REFERENCES consent_versions(id),
  status TEXT NOT NULL,  -- pending | granted | withdrawn
  granted_at TEXT,
  metadata_json TEXT NOT NULL DEFAULT '{}',
  created_at TEXT NOT NULL,
  UNIQUE(participant_id, consent_version_id)
);

CREATE TABLE IF NOT EXISTS consent_withdrawals (
  id TEXT PRIMARY KEY,
  consent_id TEXT NOT NULL REFERENCES consents(id),
  participant_id TEXT NOT NULL REFERENCES participants(id),
  reason_code TEXT,
  received_at TEXT NOT NULL,
  status TEXT NOT NULL  -- withdrawal_received | processing | completed | partial_manual
);

CREATE TABLE IF NOT EXISTS conversation_sessions (
  id TEXT PRIMARY KEY,
  participant_id TEXT REFERENCES participants(id),
  consent_id TEXT REFERENCES consents(id),
  persona_version_id TEXT,
  provider_name TEXT NOT NULL DEFAULT 'mock',
  status TEXT NOT NULL DEFAULT 'created',
  -- created | active | degraded_audio | ended | aborted
  started_at TEXT,
  ended_at TEXT,
  end_reason TEXT,
  max_seconds INTEGER NOT NULL DEFAULT 900,
  vision_enabled INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL
);

-- ========== Domain B: private media ==========
CREATE TABLE IF NOT EXISTS media_assets (
  id TEXT PRIMARY KEY,
  session_id TEXT NOT NULL REFERENCES conversation_sessions(id),
  kind TEXT NOT NULL,  -- audio | video | frame | other
  storage_uri TEXT NOT NULL,  -- local path or future R2 key
  content_hash TEXT,
  created_at TEXT NOT NULL,
  deleted_at TEXT
);

CREATE TABLE IF NOT EXISTS transcripts (
  id TEXT PRIMARY KEY,
  session_id TEXT NOT NULL REFERENCES conversation_sessions(id),
  role TEXT NOT NULL,  -- participant | ai | system
  text_body TEXT NOT NULL,
  is_command INTEGER NOT NULL DEFAULT 0,  -- always 0 for participant/comment text
  created_at TEXT NOT NULL,
  deleted_at TEXT
);

CREATE TABLE IF NOT EXISTS episodes (
  id TEXT PRIMARY KEY,
  session_id TEXT NOT NULL REFERENCES conversation_sessions(id),
  title TEXT,
  status TEXT NOT NULL DEFAULT 'draft',
  created_at TEXT NOT NULL,
  deleted_at TEXT
);

-- ========== Domain C: persona / memory / language (no participant_id) ==========
CREATE TABLE IF NOT EXISTS persona_versions (
  id TEXT PRIMARY KEY,
  version_number INTEGER NOT NULL,
  label TEXT NOT NULL,
  traits_json TEXT NOT NULL DEFAULT '{}',
  is_active INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL,
  restored_from TEXT,
  UNIQUE(version_number)
);

CREATE TABLE IF NOT EXISTS persona_change_events (
  id TEXT PRIMARY KEY,
  from_version_id TEXT,
  to_version_id TEXT,
  proposal_id TEXT,
  before_json TEXT NOT NULL,
  after_json TEXT NOT NULL,
  reason TEXT NOT NULL,
  created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS memory_proposals (
  id TEXT PRIMARY KEY,
  status TEXT NOT NULL,
  -- extracted | privacy_check | pending_approval | approved | rejected | applied | quarantined | deleted
  summary TEXT NOT NULL,
  payload_json TEXT NOT NULL DEFAULT '{}',
  source_session_id TEXT,  -- lineage only; may be nullified after withdrawal
  created_at TEXT NOT NULL,
  decided_at TEXT,
  decision_note TEXT
);

CREATE TABLE IF NOT EXISTS memory_entries (
  id TEXT PRIMARY KEY,
  persona_version_id TEXT NOT NULL REFERENCES persona_versions(id),
  proposal_id TEXT REFERENCES memory_proposals(id),
  content TEXT NOT NULL,  -- anonymized only
  created_at TEXT NOT NULL,
  quarantined_at TEXT,
  deleted_at TEXT
);

CREATE TABLE IF NOT EXISTS language_expressions (
  id TEXT PRIMARY KEY,
  expression TEXT NOT NULL,
  locale TEXT NOT NULL DEFAULT 'en',
  status TEXT NOT NULL,
  -- candidate | approved | active | suspended | rejected  (学習候補/承認済み/使用中/使用停止/却下)
  source_session_id TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  decision_note TEXT
);

CREATE TABLE IF NOT EXISTS expression_usage_events (
  id TEXT PRIMARY KEY,
  expression_id TEXT NOT NULL REFERENCES language_expressions(id),
  session_id TEXT REFERENCES conversation_sessions(id),
  created_at TEXT NOT NULL
);

-- ========== Domain D: public content ==========
CREATE TABLE IF NOT EXISTS content_drafts (
  id TEXT PRIMARY KEY,
  episode_id TEXT REFERENCES episodes(id),
  kind TEXT NOT NULL,  -- longform | short | article
  body_ref TEXT,
  status TEXT NOT NULL DEFAULT 'draft',
  created_at TEXT NOT NULL,
  deleted_at TEXT
);

CREATE TABLE IF NOT EXISTS publication_jobs (
  id TEXT PRIMARY KEY,
  draft_id TEXT NOT NULL REFERENCES content_drafts(id),
  channel TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'pending',
  -- pending | approved | published | failed | deleted
  published_at TEXT,
  deleted_at TEXT,
  created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS social_interactions (
  id TEXT PRIMARY KEY,
  publication_job_id TEXT NOT NULL REFERENCES publication_jobs(id),
  kind TEXT NOT NULL,  -- comment | like | reply_draft
  text_body TEXT,
  is_command INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL,
  deleted_at TEXT
);

-- ========== Domain E: ops / billing / lineage / deletion / audit ==========
CREATE TABLE IF NOT EXISTS approval_requests (
  id TEXT PRIMARY KEY,
  kind TEXT NOT NULL,  -- persona | memory | publish | delete | expression
  target_id TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'pending',  -- pending | approved | rejected
  requires_explicit_confirm INTEGER NOT NULL DEFAULT 1,
  created_at TEXT NOT NULL,
  decided_at TEXT,
  decided_by TEXT,
  decision_token TEXT  -- must match explicit confirm; chat text never counts
);

CREATE TABLE IF NOT EXISTS data_lineage (
  id TEXT PRIMARY KEY,
  session_id TEXT,
  entity_type TEXT NOT NULL,
  entity_id TEXT NOT NULL,
  created_at TEXT NOT NULL,
  unlinked_at TEXT,  -- set after consent withdrawal unlink
  UNIQUE(entity_type, entity_id)
);

CREATE TABLE IF NOT EXISTS deletion_requests (
  id TEXT PRIMARY KEY,
  withdrawal_id TEXT REFERENCES consent_withdrawals(id),
  participant_id TEXT,
  status TEXT NOT NULL,
  -- received | frozen | public_deleting | private_evaluating | memory_auditing | completed | partial_manual
  created_at TEXT NOT NULL,
  completed_at TEXT,
  result_summary TEXT  -- no deleted PII content
);

CREATE TABLE IF NOT EXISTS deletion_jobs (
  id TEXT PRIMARY KEY,
  request_id TEXT NOT NULL REFERENCES deletion_requests(id),
  entity_type TEXT NOT NULL,
  entity_id TEXT NOT NULL,
  action TEXT NOT NULL,  -- delete | quarantine | unlink
  status TEXT NOT NULL DEFAULT 'pending',
  idempotency_key TEXT NOT NULL UNIQUE,
  created_at TEXT NOT NULL,
  completed_at TEXT
);

-- Budget C: production vs development tracked separately.
-- UNIQUE(month_key, scope) — production cap default ¥5000; development separate.
CREATE TABLE IF NOT EXISTS budget_limits (
  id TEXT PRIMARY KEY,
  month_key TEXT NOT NULL,  -- YYYY-MM (Tokyo)
  scope TEXT NOT NULL,  -- production | development
  limit_jpy REAL NOT NULL,
  warn_ratio REAL NOT NULL DEFAULT 0.85,
  auto_stop_ratio REAL NOT NULL DEFAULT 0.95,
  created_at TEXT NOT NULL,
  UNIQUE(month_key, scope)
);

CREATE TABLE IF NOT EXISTS budget_reservations (
  id TEXT PRIMARY KEY,
  month_key TEXT NOT NULL,
  scope TEXT NOT NULL,  -- production | development
  session_id TEXT,
  api_name TEXT NOT NULL,
  estimated_jpy REAL NOT NULL,
  status TEXT NOT NULL,  -- reserved | settled | released | failed
  created_at TEXT NOT NULL,
  settled_at TEXT,
  actual_jpy REAL
);

CREATE TABLE IF NOT EXISTS api_usage_events (
  id TEXT PRIMARY KEY,
  reservation_id TEXT REFERENCES budget_reservations(id),
  session_id TEXT,
  api_name TEXT NOT NULL,
  lane TEXT NOT NULL,  -- free | paid (paid reserved for future; foundation blocks billed calls)
  scope TEXT NOT NULL DEFAULT 'production',  -- production | development
  estimated_jpy REAL,
  actual_jpy REAL,
  metering_ok INTEGER NOT NULL DEFAULT 1,
  created_at TEXT NOT NULL,
  detail_json TEXT NOT NULL DEFAULT '{}'  -- no secrets
);

CREATE TABLE IF NOT EXISTS audit_logs (
  id TEXT PRIMARY KEY,
  action TEXT NOT NULL,
  actor TEXT NOT NULL,
  target_type TEXT,
  target_id TEXT,
  detail_json TEXT NOT NULL DEFAULT '{}',  -- must not contain deleted personal data
  created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_consents_participant ON consents(participant_id);
CREATE INDEX IF NOT EXISTS idx_sessions_participant ON conversation_sessions(participant_id);
CREATE INDEX IF NOT EXISTS idx_lineage_session ON data_lineage(session_id);
CREATE INDEX IF NOT EXISTS idx_reservations_month ON budget_reservations(month_key, scope, status);
CREATE INDEX IF NOT EXISTS idx_usage_session ON api_usage_events(session_id);
CREATE INDEX IF NOT EXISTS idx_approvals_status ON approval_requests(status);
CREATE INDEX IF NOT EXISTS idx_expressions_status ON language_expressions(status);
