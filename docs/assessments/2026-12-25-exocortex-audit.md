# Exocortex Full Assessment & Next-Gen Upgrade Audit

- **Date:** 2026-12-25
- **Repository:** `restrok/exocortex` (baseline commit `652e833`)
- **Mode:** Read-only assessment prior to incremental execution loops (Loops 1–6)
- **Baseline Verification:** `make check` → Ruff check passed, Ruff format passed (47 files), Mypy passed (23 source files), Bandit passed (0 issues), Pytest **180 passed in 3.51s** (**85% statement coverage**, 5,914 statements / 893 missed).
- **External Services Status:** Offline audit environment — live Neo4j 5.x and Ollama (`192.168.89.32:11434`) integration checks are separated from offline unit/contract tests.

---

## 1. Non-Negotiable Hard Constraints Check

| Guardrail | Baseline Status | Notes / Drift Found |
| --- | --- | --- |
| Do **NOT** add `fastembed` or new rerankers | **PASS** | Zero occurrences in `pyproject.toml`, `src/`, `docs/`, or `docker-compose*.yml`. |
| Do **NOT** rename `type` → `kind` | **PASS** | `NoteMetadata.type`, Neo4j `note_type`, `SearchResult.note_type`, dashboard `"type"` preserved. |
| Do **NOT** rename `space_id` → `space` | **PARTIAL** | Canonical models/graph use `space_id`. Minor drift: `spaces.create_space()` returns `"space"` without `"space_id"`; CLI uses `--space`; RFC 001 proposes replacing spaces with labels. |
| `nomic-embed-text` & configurable Ollama (`192.168.89.32:11434`) | **PARTIAL** | `BRAIN_EMBEDDING_BASE_URL` and `BRAIN_EMBEDDING_MODEL` are supported and routed cleanly in `gateway.py`. Defaults stay `text-embedding-3-large` / `None` to avoid breaking single-gateway cloud deployments; `.env.example` lacks an explicit `BRAIN_EMBEDDING_BASE_URL` example. |
| Branch-only workflow & `AGENTS.md` | **PASS** | Work executed on `feat/exocortex-nextgen-hardening-and-console` with atomic Conventional Commits. |

---

## 2. Executive Scorecard (0–10, Baseline Before Loops 1–6)

| Dimension | Score | Rationale |
| --- | :---: | --- |
| **Seguridad** | **4.5 / 10** | `/mcp` unauthenticated even when `BRAIN_MCP_AUTH_TOKEN` is set; token omitted from `docker-compose.yml`; dashboard `.innerHTML` DOM XSS; unvalidated `space_id` path traversal; `brain_create_space` overwrite takeover; `brain_get` skips ACL when `user_id=None`; raw transcripts sent to embeddings before `Sanitizer`; tracked PII/PHI script (`scripts/migrate_hybrid_spaces.py`). |
| **Integridad de Datos / Contratos** | **6.5 / 10** | Schema-v2 envelope and canonical `type`/`space_id` are solid, but Neo4j `upsert_notes` runs 9 non-transactional queries; 6 MCP tools omit `data_dir=settings.data_dir`; `cli.py` `assets get` emits invalid `ResponseStatus="error"`; `if __name__ == "__main__"` sits before 7 CLI commands; `create_space()` lacks `"space_id"` key. |
| **Calidad de Retrieval** | **6.5 / 10** | Strong hybrid RRF + trust v2 design, but `_fuse_results` cross-contaminates lexical BM25 scores into `semantic_score`; `refreshed` is not re-sorted after scope weighting before top-1 `0.45` cutoff; `quarantined` notes leak at rank ≥ 2; `_embedding_document` is unbounded for `nomic-embed-text`; Antigravity semantic drift skips across tool turns. |
| **Confiabilidad / Observabilidad** | **5.5 / 10** | No circuit breakers for Ollama or Neo4j; zero retries on `embed_batch`; `SIGALRM` wall timeout is a no-op in MCP worker threads; `doctor()` never probes `embedding_base_url`; Grafana queries `codex_brain_*` instead of `exocortex_*`; no `request_id` or JSON logging; scheduler lacks `SIGTERM` handling and stale-lock recovery. |
| **Ergonomía MCP / CLI** | **6.5 / 10** | 17 async MCP tools and 36 CLI commands, but raw `str` params omit `Literal` enums; unbounded `limit`/payload sizes; `brain_list_by_label` lacks pagination; `brain_recommend_workflow` mislabeled read-only; drifted `integrations/antigravity/exocortex/SKILL.md`. |
| **Mantenibilidad** | **6.0 / 10** | 180 passing tests (85% coverage) and clean `make check`, but 7 modules exceed `AGENTS.md` §3.2 600-LOC limit (`service.py` 4,231 LOC, `gateway.py` 1,207 LOC, `dashboard.py` 1,148 LOC, `maintenance.py` 1,120 LOC, `ingest.py` 1,024 LOC, `cli.py` 996 LOC, `mcp_server.py` 813 LOC); `uv.lock` gitignored. |

---

## 3. Consolidated Findings Matrix (Post-Critic Review)

| ID | Severidad | Componente | Evidencia | Impacto | Fix Propuesto | Loop |
| --- | --- | --- | --- | --- | --- | --- |
| F-01 | CRITICAL | `mcp_server.py`, `docker-compose.yml` | `_check_request_auth` only wraps dashboard routes; `FastMCP` has no auth middleware on `/mcp`; `BRAIN_MCP_AUTH_TOKEN` absent in Compose | Unauthenticated LAN/local access to all 17 MCP tools; missing CSP/security headers on `/mcp` | Pure ASGI middleware wrapping `FastMCP.streamable_http_app()` (auth, security headers, CSRF Origin check, `X-Request-ID`) + `/healthz` + forward env var in Compose | Loop 2 |
| F-02 | CRITICAL | `models.py`, `vault.py`, `ingest.py` | Unvalidated `space_id` joined in `Vault._new_path` before `mkdir()`; `_absolute_path` checks `data_dir` instead of `Vault` | Arbitrary directory/file creation outside `Vault` via `space_id` traversal | Regex validator on `NoteMetadata.space_id`; `is_relative_to(self._root.resolve())` in `_new_path`, `_write`, `_absolute_path`, and `iter_notes` symlink skip | Loop 2 |
| F-03 | CRITICAL | `dashboard.py`, `dashboard_ui.py` | `renderNotes()`, `renderBreakdown()`, `render()` interpolate untrusted strings into `.innerHTML` | Stored/DOM XSS via note title, preview, or labels | Strict `escapeHtml()` + `textContent`; remove hardcoded `192.168.89.32` & `deepseek-v4-flash`; strict CSP header | Loop 6 |
| F-04 | CRITICAL | `mcp_server.py`, `spaces.py`, `vault.py` | `brain_get` skips ACL when `user_id=None`; `create_space` overwrites existing spaces; 6 MCP tools omit `data_dir`; cross-space `find_by_source_hash`; mutable global `DEFAULT_SPACES_CONFIG` | Privacy breach across `personal-*`/`work`/`shared`; space takeover; invisible newly created spaces | Always check ACL in `brain_get`; pass `data_dir=settings.data_dir`; reject overwriting spaces; `deepcopy(DEFAULT_SPACES_CONFIG)`; scope dedup by `space_id` | Loop 2 |
| F-05 | CRITICAL | `antigravity_sessions.py` | `_segment_turns()` sends raw `turn.text[:400]` to `gateway.embed_batch()` before `Sanitizer` runs | Unredacted secrets transmitted to embedding backend | Sanitize turn text via `Sanitizer.sanitize()` before embedding | Loop 2 |
| F-06 | HIGH | `scripts/migrate_hybrid_spaces.py` | Tracked script contains personal medical filenames, vehicle plate `KEE-116`, employment details, host paths | PII/PHI exposure in git repository | Delete script (`git rm`); document history rewrite as residual risk if repo is public | Loop 2 |
| F-07 | HIGH | `sanitize.py`, `gateway.py`, `service.py` | `password_assignment` misses quoted secrets; misses URL creds/GCP/JWT/Cookie; `register_intent`/`update_intent_status` skip sanitization; `</untrusted_source>` not detected | Secret leakage & delimiter breakout | Expand regex rules, add `</untrusted_source>` detection/escaping, sanitize intent fields | Loop 2 |
| F-08 | HIGH | `assets.py`, `scripts/purge_assets.py` | `.meta` allowed as category; `purge_expired` unlinks DB paths without `is_relative_to` / symlink checks | Arbitrary file deletion or `.meta` tampering | Reject `.meta` writes, validate category containment, check `is_relative_to` & `not is_symlink()` before `unlink()` | Loop 2 |
| F-09 | HIGH | `scripts/bootstrap_assets.sh` | Unquoted heredoc interpolates `${INDEX_DB_PATH}`/`${SCHEMA_SQL}`; `chown -R` follows symlinks | Code injection / symlink ownership escalation | Single-quoted heredoc reading `sys.argv[1:]`; `chown -Rh` | Loop 2 |
| F-10 | HIGH | `dashboard.py`, `dashboard_ui.py` | Unauthenticated exposure of `/data/brain/Vault`, `neo4j_uri`, `base_url`, and hardcoded `192.168.89.32` | Internal topology disclosure | Redact internal paths/URIs behind `include_internal=True` (admin toggle + auth); keep `total_notes` contract intact for `test_dashboard.py` | Loop 6 |
| F-11 | MEDIUM | `gateway.py` | `_embedding_headers` falls back to `BRAIN_LLM_API_KEY` even when `embedding_base_url` is a separate host | Cloud API key sent to local/plaintext Ollama endpoint | Only reuse LLM headers when `embedding_base_url` is unset or matches `(scheme, netloc)` of `llm_base_url` | Loop 2 |
| F-12 | MEDIUM | `graph.py` | `_escape_lucene_query` misses `AND`/`OR`/`NOT`/`TO` and length cap; `ensure_schema` unvalidated `embedding_dimensions`; `:ProactiveIntent` omitted from `REMOVE` | Lucene `ParseException` degradation; stale label on type change | Escape standalone Lucene boolean operators + 1,000-char cap; validate `0 < dim <= 8192`; add `:ProactiveIntent` to `REMOVE` | Loop 2 |
| F-13 | MEDIUM | `service.py`, `graph.py` | `_fuse_results` cross-contaminates lexical/semantic scores; `refreshed` not re-sorted after scope weighting; `quarantined` notes leak at rank ≥ 2 | Broken hybrid ranking; false abstentions; prompt-injection notes returned | Split fusion loops; re-sort before `0.45` check; exclude `quarantined` in `_is_queryable_note`, `_lexical_search`, and `graph.py` (keep `_quality_factor("quarantined") == 0.35`) | Loop 3 |
| F-14 | MEDIUM | `resilience.py`, `gateway.py`, `graph.py`, `vault.py` | No circuit breakers; no retries on `embed_batch`; unbounded `_embedding_document`; non-transactional `upsert_notes`; non-unique `.tmp` files; `doctor()` skips `embedding_base_url` | Cascading hangs when Ollama/Neo4j fail; partial graph corruption; race conditions | Add `CircuitBreaker` + `atomic_write_text`; `embed_batch` retries + 6,000-char cap + bisection; `session.execute_write`; `Vault.delete` + `Neo4jStore.delete_note`; `embedding_health()` | Loop 3 |
| F-15 | MEDIUM | `ingest.py` | `_safe_error_detail` logs raw `httpx` error strings containing internal URLs | Internal URL/query leakage in logs | Log class name + HTTP status code only for `httpx` errors | Loop 2 |
| F-16 | MEDIUM | `cli.py`, `mcp_server.py`, `SKILL.md` | `assets get` emits `"error"` (`ValidationError`); `__main__` misplaced above 7 commands; missing bounds & `brain_list_by_label` pagination; no `request_id`; drifted `SKILL.md`; `.env` perms `0644` | Runtime crashes, context overflow, poor traceability | Fix exit codes/status/`__main__`, enforce bounds & pagination, add `logging_config.py` with `request_id`, update `SKILL.md`, `chmod 600 .env` | Loop 4 |
| F-17 | MEDIUM | `pyproject.toml`, `observability/`, `scheduler.py`, `Dockerfile`, `ci.yml` | Broken Grafana `codex_brain_*` queries; no `SIGTERM` handler / stale-lock recovery; `_INSTRUMENTS` stale binding; unstrict Mypy/Ruff; broad CI `packages: write`; missing container healthchecks | Blind observability, orphaned locks on `docker compose down`, weaker static checks | Fix PromQL/OTel collector, add graceful shutdown + PID/TTL lock recovery, enable `disallow_untyped_defs` & `warn_return_any`, cherry-pick Ruff rules, add `/healthz` healthchecks | Loop 5 |

---

## 4. Critic / Adversarial Judge Adjustments (Applied to Avoid Regressions)

- **DEFERRED (DO NOT CHANGE):** Changing `config.py` defaults (`embedding_model`, `embedding_base_url`) would silently break OpenAI/Gemini/single-gateway setups and Neo4j vector dimensions.
- **DEFERRED (DO NOT CHANGE):** Removing `fsirio`/`mercedes` from `spaces.py` `DEFAULT_SPACES_CONFIG` and `graph.py` cross-space clause would break 6 existing tests; only dead `if normalized_user == "mercedes"/"fsirio"` branches in `spaces.py` are removed now.
- **DEFERRED (DO NOT CHANGE):** Changing `dashboard.py` aggregate `total_notes` semantics would break `tests/test_dashboard.py:128`.
- **ADJUSTED:** Do **NOT** set `_quality_factor("quarantined") = 0.0` (`tests/test_service.py:1004` asserts `> 0`); exclude `quarantined` notes in query/search filters instead.
- **ADJUSTED:** Do **NOT** use `FastMCP(auth=AuthSettings)` or Starlette `BaseHTTPMiddleware` for `/mcp` auth; use a pure ASGI wrapper (`async def __call__(scope, receive, send)`).
- **ADJUSTED:** Do **NOT** enable Ruff `S` (782 test failures) or `TC` (Pydantic v2 runtime issues); enable `ASYNC`, `C4`, `RET`, `PTH`, `RUF`.

---

## 5. Legacy LLM Debt Inventory

- **Oversized Modules (>600 LOC):** `service.py` (4,231), `gateway.py` (1,207), `dashboard.py` (1,148), `maintenance.py` (1,120), `ingest.py` (1,024), `cli.py` (996), `mcp_server.py` (813).
- **Legacy Naming/Models:** `"codex-brain"` / `"Codex Work Brain"` across `mcp_server.py`, `cli.py`, `config.py`, `vault.py`, `maintenance.py`, `observability/`; `"gpt-5.6-luna"` and `"deepseek-v4-flash"` fallbacks; `codex_brain_*` Grafana metrics.
- **Duplicated / Dead Code:** `_effective_labels` and `_note_actions` duplicated in `checkpoint.py` and `service.py`; unused `AntigravityMessage` alias and `event_index` property in `antigravity_sessions.py`; dead `if normalized_user == "mercedes"/"fsirio"` branches in `spaces.py`.
- **Architecture Drift:** `docs/rfcs/001-multiuser-label-based-architecture.md` proposes replacing `space_id` silos with labels — contradicted by the active `spaces.py` contract and the `space_id` hard constraint (addressed in ADR 0001).
- **Doc Drift:** `integrations/antigravity/exocortex/SKILL.md` lists wrong parameter names for 4 tools and omits 9 of 17 registered MCP tools.
- **Tracked PII:** `scripts/migrate_hybrid_spaces.py` (removed in Loop 2).

---

## 6. Prioritized Execution Loops & Acceptance Criteria

| Loop | Scope | Measurable Acceptance Criteria |
| --- | --- | --- |
| **Loop 1** | Guardrails & Schema Lock | `tests/test_contract_guardrails.py` passes offline, locking `type`, `space_id`, `nomic-embed-text`, configurable `192.168.89.32:11434`, and zero `fastembed`/rerankers. `create_space()` exposes `space_id`. |
| **Loop 2** | Hardening & Security | `/mcp` enforces Bearer auth + CSP/headers + CSRF; `space_id` traversal blocked; `brain_get` ACL enforced when `user_id=None`; `create_space` blocks overwrite; `antigravity_sessions` pre-sanitizes; `Sanitizer` redacts quoted/URL/GCP/JWT secrets; PII script deleted; `tests/test_security_hardening.py` passes. |
| **Loop 3** | Memory Engine & Resilience | Thread-safe `CircuitBreaker` + `atomic_write_text`; `embed_batch` retries + 6k cap + bisection; `embedding_health()` in `doctor()`; transactional Neo4j `upsert_notes`; `Vault.delete` + `Neo4jStore.delete_note`; `_fuse_results` + re-sort + `quarantined` exclusion fixed; `tests/test_resilience.py` passes. |
| **Loop 4** | MCP & CLI Professionalism | `logging_config.py` with `request_id` JSON logs; strict MCP bounds & `brain_list_by_label` pagination; truthful `brain_recommend_workflow` annotations; `cli.py` `assets get` + `__main__` + `doctor` exit codes fixed; `.env` `0600`; `SKILL.md` synced; `tests/test_cli_contracts.py` passes. |
| **Loop 5** | Quality Gates & Observability | `disallow_untyped_defs` & `warn_return_any` + Ruff `ASYNC/C4/RET/PTH/RUF` pass; Grafana uses `exocortex_*`; `_INSTRUMENTS` rebinds on configure; scheduler handles `SIGTERM` & recovers stale locks; Docker `HEALTHCHECK` & least-privilege Compose; `tests/test_telemetry.py` & `tests/test_checkpoint.py` pass. |
| **Loop 6** | Dashboard Operational Console | Modular `dashboard_ops.py` & `dashboard_ui.py` (≤600 LOC each); Triage Queue (`quarantined`/`penalized`/`superseded`/obsolete `task` + `promote`/`archive`/`delete`/`edit tags`); Hybrid Search Debugger with inclusion/exclusion reasons; real Project/Repo Graph (Neo4j + Vault fallback); zero CDNs, XSS-safe, internal paths/IPs redacted behind admin toggle; `tests/test_dashboard_console.py` passes. |
| **Final** | ADRs, Verification & Sign-Off | ADRs 0001–0003 written; `make check` green with 0 errors/warnings; coverage reported; `BITACORA.md` closed with residual risks & Loop 7 recommendation. |
