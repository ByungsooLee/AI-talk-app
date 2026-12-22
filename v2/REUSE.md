# Partial reuse map (owner decision: not a full redesign)

v2 lives under `v2/` so production (`app.py` / Render) stays untouched, while reusable
v1 ideas and modules are shared by import or intentional port.

| Existing module | Reused? | How / why |
|-----------------|---------|-----------|
| `usage.py` | Yes (pattern) | reserve → settle/release, monthly stop, fail-closed. Ported to SQLite `BillingController` with Budget C scopes. Not sharing process memory (Render reset + isolation). |
| `usage_cost.py` | Yes (optional import) | Available via `reuse.v1_bridge`; v2 keeps local rate stubs for offline estimates. |
| `reply_guard.py` | Yes | `novel_words` / content discipline via bridge; complements prompt-injection denylist. |
| `freetalk/prompts.py` | Yes (reference) | Conversation-quality rules kept as source of truth for future prompt assembly. |
| `freetalk/conversation_harness.py` / `harness.py` | Yes (pattern) | Inspired offline compare harness scenarios. |
| `app.py` passcode | Yes (pattern) | SHA-256 hex[:32] cookie material in admin. |
| `tests/test_p0_p1_billing_guards.py` etc. | Yes (scenarios) | Billing stop / reserve cases mirrored in `v2/tests`. |
| `static/` SFX/BGM | Deferred | Assets remain in v1; v2 admin is minimal HTML. |
| `freetalk/session.py` | No | Turn-based session monolith; incompatible with realtime provider model. Left intact for prod. |
| `llm_provider.py` | No | HTTP text LLM lanes; v2 uses `RealtimeVoiceProvider` adapters. Left intact. |
| `voice.py` / `radio.py` | No | v1 TTS/radio pipeline. |
| Face / biometrics | No | Forbidden by owner decision. |

Machine-readable catalog: `teatender_v2.reuse.v1_bridge.REUSE_CATALOG`.
