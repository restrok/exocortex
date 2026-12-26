# ADR 0002: Pure ASGI Security Middleware and Resilience Architecture

- **Status:** Accepted
- **Date:** 2026-12-25

## Context

The Phase 0 audit identified critical security and reliability gaps:
- `/mcp` was unauthenticated even when `BRAIN_MCP_AUTH_TOKEN` was configured, and `docker-compose.yml` did not forward the token.
- `space_id` lacked validation before `Vault` path construction; `brain_get` skipped space ACLs when `user_id=None`; `create_space()` could overwrite existing spaces.
- Antigravity transcript turns were sent to `gateway.embed_batch()` prior to `Sanitizer`.
- External dependencies (Ollama, Neo4j) lacked circuit breakers, embedding retries, batch bisection, and atomic Neo4j writes; `quarantined` notes could leak at rank ≥ 2; `_fuse_results` cross-contaminated lexical and semantic scores.

## Decision

1. **Pure ASGI Security Middleware (`_ExocortexASGIMiddleware`):**
   - Wraps `FastMCP.streamable_http_app()` without `BaseHTTPMiddleware` (which breaks SSE/StreamableHTTP) and without `FastMCP(auth=AuthSettings)` (which forces OAuth discovery).
   - Enforces constant-time Bearer auth (`hmac.compare_digest`) on `/mcp`, `/`, `/dashboard`, and `/api/*` when `BRAIN_MCP_AUTH_TOKEN` is set; leaves `/healthz` unauthenticated for container liveness probes.
   - Injects CSP/security headers and `X-Request-ID` correlation across HTTP responses and outbound `GatewayClient` requests, plus same-origin CSRF checks on mutating `/api/*` routes.
2. **Containment, Isolation & Pre-Sanitization:**
   - Pydantic validator enforces `^[a-zA-Z0-9][a-zA-Z0-9._-]{0,63}$` on `NoteMetadata.space_id`; `Vault` validates `is_relative_to(self._root.resolve())` on `_new_path`, `_write`, `_absolute_path` and skips symlinks in `iter_notes`.
   - `brain_get` always enforces `resolve_allowed_spaces(user_id, data_dir=settings.data_dir)`; `create_space()` rejects overwrites; `load_spaces_config()` deep-copies defaults and fails closed on corrupt YAML.
   - `antigravity_sessions.py` sanitizes turn text before calling `embed_batch()`.
   - `GatewayClient._embedding_headers` only forwards `BRAIN_LLM_API_KEY` when `embedding_base_url` matches the LLM origin.
3. **Resilience & Atomicity (`src/exocortex/resilience.py`):**
   - Thread-safe `CircuitBreaker` (`closed` / `open` / `half_open`) guards LLM gateway, embedding gateway, and Neo4j search calls.
   - `atomic_write_text()` uses unique temp files + `fsync` + `Path.replace()` across Vault, spaces, scheduler, and checkpoint state writes.
   - `Neo4jStore.upsert_notes()` and `delete_note()` execute inside `session.execute_write()` transactions (with fallback for legacy fake test doubles).
   - `_embedding_document()` is capped at 6,000 chars and `sync()` bisects failing embedding batches to isolate bad notes.
4. **Retrieval Trust & Ranking Fixes:**
   - `_fuse_results()` normalizes lexical and semantic channels in separate loops; `refreshed` is re-sorted descending after scope weighting before the `0.45` cutoff.
   - `quarantined` notes are excluded from `_is_queryable_note()`, `_lexical_search()`, and Neo4j queries while preserving `_quality_factor("quarantined") == 0.35`.

## Consequences

- Streamable HTTP remains fully compatible with Codex, Claude Code, and Antigravity clients (both open-loopback and token-authenticated modes).
- Outages in Ollama or Neo4j fail fast and degrade cleanly to lexical Vault search.
- Verified offline by `test_security_hardening.py`, `test_resilience.py`, and `test_cli_contracts.py`.
