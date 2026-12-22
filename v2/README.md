# TeaTender v2.0 — foundation (isolated under `v2/`)

Decision-independent + owner-decided foundation for TeaTender **Product Requirements v2.0** (2026-12-22).  
Lives beside the existing app; **does not modify** production code under repo root used by Render `teatender-play`.

## Owner decisions applied (2026-12-22)

1. **Canonical spec**: v2.0 replaces the 2026-12-20 Vision/Mission.
2. **Budget C**: production operation capped at **¥5,000/month** (configurable via `TEATENDER_V2_PRODUCTION_MONTHLY_BUDGET_JPY`). Development/verification spend is tracked in a **separate** `development` scope and approved out-of-band.
3. **Partial reuse**: suitable v1 modules are imported/ported by reference (see `REUSE.md`). Full redesign rejected; existing app and tests must stay green.
4. **Quality comparison**: **free tier only** (`GEMINI_FREE_API_KEY`). Do **not** call `GEMINI_API_KEY` or `OPENAI_API_KEY` (billed). This foundation ships an offline mock harness; live free-tier run is documented below.
5. No merge/deploy/external registration/face recognition in this workstream.

## Layout

```
v2/
  migrations/001_domains_a_e.sql   # Domains A–E schema
  teatender_v2/                    # Python package (stdlib + sqlite3)
  tests/                           # Offline unit/integration tests
  .env.example                     # Variable NAMES only
  REUSE.md                         # What was reused from v1 and why
  README.md
```

## Requirements

- Python 3.10+ (3.12 OK). **No third-party packages** for the foundation.
- Offline by default: no network calls in tests or default provider path.

## Run tests (offline)

```bash
cd v2
PYTHONPATH=. python3 -m unittest discover -s tests -v
```

## Admin (local)

```bash
cd v2
PYTHONPATH=. python3 -m teatender_v2.admin.server
# http://127.0.0.1:8770/admin
```

Optional: set `TEATENDER_PASSCODE` (same idea as v1 cookie material).

## Free-tier comparison harness (later, owner machine)

Default is mock-only (safe in CI/agents):

```bash
cd v2
PYTHONPATH=. python3 -m teatender_v2.providers.compare_harness
```

When you are ready to use the free key locally (still never billed keys):

```bash
export GEMINI_FREE_API_KEY=...          # value only in your shell / secrets store
export TEATENDER_V2_ALLOW_NETWORK=1
export TEATENDER_V2_COMPARE_LIVE=1
cd v2 && PYTHONPATH=. python3 -m teatender_v2.providers.compare_harness
```

Note: live sockets remain **stubbed** in this PR; the harness records scenarios S1–S6 and enforces billed-key refusal. Wire the free Live API later under the same gates (reservation + flags).

## Environment variables

See `.env.example`. Important names:

| Name | Role |
|------|------|
| `GEMINI_FREE_API_KEY` | Free tier only (comparison / future free live) |
| `GEMINI_API_KEY` | **Billed — do not call from v2** |
| `OPENAI_API_KEY` | **Billed — do not call from v2** |
| `GEMINI_PAID_API_KEY` | v1 paid lane — **do not call from v2** |
| `TEATENDER_V2_PRODUCTION_MONTHLY_BUDGET_JPY` | Production cap (default `5000`) |
| `TEATENDER_V2_DEVELOPMENT_MONTHLY_BUDGET_JPY` | Dev/verify tracking ceiling (default `2000`) |
| `TEATENDER_V2_PROVIDER` | Default `mock` |
| `TEATENDER_V2_ALLOW_NETWORK` | Must be `1` plus reservation for any real call |
| `TEATENDER_V2_DATABASE_PATH` | SQLite path |
| `TEATENDER_PASSCODE` | Optional admin gate (reused pattern) |

**v1 naming difference**: existing app treats `GEMINI_API_KEY` as free/dev. v2 follows the owner decision that `GEMINI_API_KEY` is billed. Do not point v2 free lane at `GEMINI_API_KEY` unless you explicitly set `TEATENDER_V2_ACCEPT_V1_FREE_ALIAS=1` (escape hatch; not default).

## Rollback

1. Do **not** merge if unwanted — leave PR closed/unmerged.
2. v2 is isolated: deleting the `v2/` directory (or reverting the branch) restores the repo to v1-only with no production impact.
3. Production Render service continues to deploy from `main` / existing entrypoints (`app.py`, `render.yaml`) unchanged.
4. No external accounts were registered by this work; nothing to tear down off-repo.

## Status matrix

| Area | Status |
|------|--------|
| RealtimeVoiceProvider interface + mock | **Implemented** / **Verified** (tests) |
| Gemini free adapter | **Stubbed** (gates + degrade to mock; no sockets) |
| OpenAI / Gemini billed adapters | **Stubbed** (hard refuse) |
| Billing Budget C (prod vs dev, reserve, concurrency, fail-closed) | **Implemented** / **Verified** |
| Domains A–E SQLite schema + repository | **Implemented** / **Verified** |
| Persona proposals / approval / restore | **Implemented** / **Verified** |
| Language expression states | **Implemented** / **Verified** |
| Consent DRAFT copy + withdrawal/deletion skeleton | **Implemented** / **Verified** (copy is DRAFT) |
| Failure degradation order | **Implemented** / **Verified** |
| Minimal admin UI | **Implemented** (manual) |
| Free-tier compare harness | **Implemented** offline; live free path **stubbed** |
| WebRTC PWA client / R2 / Supabase | **Not implemented** (pending infra decisions) |
| Face recognition | **Not implemented** (forbidden) |
| Paid API calls | **Not implemented** / blocked |
| Consent legal final + NSW filming | **Needs owner / legal decision** |
| Architecture TS+Supabase+R2 finalization | **Needs owner decision** (Python/SQLite foundation is swappable) |

## Safety

- Secrets are never printed.
- Tests make **no network calls**.
- Existing app tests are unchanged; run them from repo root as before.
