# BITACORA — Exocortex Assessment & Next-Gen Upgrade

Registro incremental de checkpoints, resultados de verificación y bloqueos externos para recuperación ante cuotas/interrupciones.

---

## Checkpoint 0 — Phase 0 Read-Only Audit & Baseline

- **Date:** 2026-12-25
- **Branch:** `feat/exocortex-nextgen-hardening-and-console` (branched from `main` @ `652e833`)
- **Audit Report:** [docs/assessments/2026-12-25-exocortex-audit.md](docs/assessments/2026-12-25-exocortex-audit.md)
- **Agents Completed (5/5):** Archaeology & Contract, Security & Privacy, Retrieval & Memory Quality, Reliability/DX/Packaging, Critic/Adversarial Judge.
- **Baseline Verification (`make check`):**
  - `ruff check src tests`: All checks passed
  - `ruff format --check src tests`: 47 files already formatted
  - `mypy src`: Success: no issues found in 23 source files
  - `bandit -r src -c pyproject.toml`: No issues identified (13,765 LOC scanned)
  - `pytest`: **180 passed in 3.51s**
  - Coverage (`pytest --cov=exocortex`): **85%** (5,914 statements, 893 missed)
- **External Dependencies Status:**
  - Neo4j 5.x live instance: **not reached / offline audit mode** (all contract/unit tests use offline fakes).
  - Ollama (`192.168.89.32:11434`, `nomic-embed-text`): **not reached / offline audit mode**.

---

## Loop Progress Tracker

- [x] **Phase 0** — Read-only assessment, scorecard, matrix, legacy debt inventory, and plan
- [x] **Loop 1** — Guardrails & Schema Lock (`186 passed in 3.04s`, 0 lint/mypy/bandit issues)
- [x] **Loop 2** — Hardening & Security (`197 passed in 3.39s`, 0 lint/mypy/bandit issues; removed PII migration script, pure ASGI `/mcp` auth/CSP/CSRF/request_id, `space_id` traversal lock, ACL enforcement, pre-sanitization, expanded sanitizer, asset store containment)
- [x] **Loop 3** — Memory Engine & Resilience (`204 passed in 3.51s`, 0 lint/mypy/bandit issues; `CircuitBreaker` + `atomic_write_text`, `embed_batch` retries + 6k cap + bisection, `embedding_health()` in `doctor()`, `execute_write` Neo4j upsert + `delete_note`, `Vault.delete`, `_fuse_results` split loops, `refreshed` re-sort, `quarantined` exclusion)
- [x] **Loop 4** — MCP & CLI Professionalism (`211 passed in 4.83s`, 0 lint/mypy/bandit issues; Neo4j breaker fast-fail, strict MCP bounds & `brain_list_by_label` pagination, truthful annotations, lifespan cleanup, `request_id` propagation, CLI `assets get`/`__main__`/`doctor`/`ingest_file`/`.env` 0600, `SKILL.md` synced)
- [x] **Loop 5** — Quality Gates & Observability (`217 passed in 4.82s`, strict Mypy `disallow_untyped_defs`+`warn_return_any`, Ruff `ASYNC/C4/RET/PTH/RUF`, dynamic `__version__`, Grafana `exocortex_*` queries, OTel collector labels, `shutdown_telemetry`, scheduler `SIGTERM` + PID/age stale-lock recovery, Dockerfile `HEALTHCHECK` & read-only `/app`, Compose `cap_drop: ALL`, scoped CI permissions)
- [x] **Loop 6** — Dashboard Operational Console (`222 passed in 4.98s`, 0 lint/mypy/bandit issues; modular `dashboard.py` 145 LOC + `dashboard_ops.py` 542 LOC + `dashboard_graph.py` 157 LOC + `dashboard_ui.py` 490 LOC; Triage Queue, Search Debugger, real Project/Repo Graph w/ Neo4j + Vault fallback, zero CDNs, XSS-safe, internal topology redacted)
- [x] **Final** — ADRs, full verification & sign-off

---

## Final Sign-Off — 2026-12-25

### Commit History (`main..HEAD` on `feat/exocortex-nextgen-hardening-and-console`)

- `346597d` — `docs(rules): add phase 0 audit assessment and bitacora baseline`
- `0973e0a` — `test(rules): lock type, space_id, nomic-embed-text, and no-fastembed guardrails`
- `598c8a4` — `security(mcp): enforce auth on /mcp, path containment, space isolation, and sanitization`
- `21dfdc6` — `fix(service): add circuit breakers, atomic writes, embedding bisection, and ranking fixes`
- `54a05af` — `feat(mcp): enforce strict tool bounds, pagination, request_id tracing, and cli contracts`
- `4eb31ad` — `chore(ci): harden mypy/ruff gates, observability metrics, scheduler lifecycle, and docker healthchecks`
- `bc76266` — `feat(dashboard): upgrade to operational console with triage, search debugger, and real graph`
- *(this commit)* — `docs(rules): add architecture decision records and final bitacora sign-off`

### Architecture Decision Records (ADRs)

- [docs/adr/0001-guardrails-schema-and-ollama-contract.md](docs/adr/0001-guardrails-schema-and-ollama-contract.md)
- [docs/adr/0002-asgi-security-and-resilience.md](docs/adr/0002-asgi-security-and-resilience.md)
- [docs/adr/0003-dashboard-operational-console.md](docs/adr/0003-dashboard-operational-console.md)

### Final Verification Commands & Observed Results

- `make check`:
  - `ruff check src tests` (`E,F,I,UP,B,ASYNC,C4,RET,PTH,RUF`): **All checks passed**
  - `ruff format --check src tests`: **59 files already formatted**
  - `mypy src` (`disallow_untyped_defs = true`, `warn_return_any = true`): **Success: no issues found in 28 source files**
  - `bandit -r src -c pyproject.toml`: **No issues identified** (14,966 LOC scanned)
  - `pytest` (strict `DeprecationWarning` & `ResourceWarning` as errors): **222 passed in 4.98s** (+42 new offline tests from baseline 180)
- `.venv/bin/python -m pytest --cov=exocortex --cov-report=term --no-header -q`: **84% total statement coverage** (6,814 statements / 1,112 missed)
- `BRAIN_LLM_BASE_URL=http://localhost:11434/v1 NEO4J_PASSWORD=dummy docker compose config -q`: **docker compose config: OK**
- New module LOC audit (`AGENTS.md` §3.2 limit `<= 600` LOC):
  - `logging_config.py`: 69 LOC
  - `resilience.py`: 107 LOC
  - `dashboard.py`: 145 LOC (down from 1,148 LOC)
  - `dashboard_graph.py`: 157 LOC
  - `dashboard_ui.py`: 490 LOC
  - `dashboard_ops.py`: 542 LOC

### Before vs. After Scorecard Delta

| Dimension | Baseline | After Loops 1–6 | Key Drivers |
| --- | :---: | :---: | --- |
| Seguridad | 4.5 | **8.5** | Pure-ASGI auth/CSP/CSRF on `/mcp` & `/api/*`, `space_id` traversal lock, ACL enforcement, pre-sanitization, expanded sanitizer, XSS-safe console, PII script deleted |
| Integridad de Datos / Contratos | 6.5 | **8.5** | Guardrail tests locking `type`/`space_id`/`nomic-embed-text`, atomic `execute_write` Neo4j upserts, `atomic_write_text`, CLI `assets get`/`__main__` fixed, `data_dir` propagated |
| Calidad de Retrieval | 6.5 | **8.5** | `_fuse_results` split loops, `refreshed` re-sort, `quarantined` exclusion, 6k embedding cap + bisection, Antigravity `last_embedded_idx` + `event=` markers |
| Confiabilidad / Observabilidad | 5.5 | **8.5** | `CircuitBreaker` (LLM, embedding, Neo4j), `embed_batch` retries, separate `embedding_health()`, `request_id` JSON logs, Grafana `exocortex_*` fixed, scheduler `SIGTERM` + stale-lock recovery, `/healthz` |
| Ergonomía MCP / CLI | 6.5 | **8.5** | Strict bounds, `brain_list_by_label` pagination, truthful annotations, lifespan cleanup, `.env` `0600`, `SKILL.md` synced, Operational Console |
| Mantenibilidad | 6.0 | **8.0** | Strict Mypy + expanded Ruff, modular console (`<=542` LOC each), ADRs 0001–0003, +42 tests |

### External Checks Deferred (Not Executed in Offline Environment)

- Live **Neo4j 5.x** integration test (`execute_write`, vector index query, `get_project_graph`).
- Live **Ollama** (`192.168.89.32:11434`, `nomic-embed-text`) embedding latency, `embedding_health()` probe, and batch bisection smoke test.
- Live **Docker image build** & container `/healthz` probe.

### Residual Risks

1. **Git history of deleted PII script:** `scripts/migrate_hybrid_spaces.py` was removed from `HEAD`, but prior commits in git history still contain the old file. If the repository is shared or public, run `git filter-repo` / BFG to purge it from history.
2. **Legacy monolith size:** `src/exocortex/service.py` (~4,300 LOC) remains large (intentionally not split during bugfix/security loops to keep diffs atomic and reversible).
3. **`uv.lock` untracked:** `.gitignore` still ignores `*.lock`; consider adding `!uv.lock` and switching CI to `--frozen` in a follow-up.
4. **Personal defaults in `DEFAULT_SPACES_CONFIG`:** Deferred to avoid breaking 6 existing tests; dead hardcoded user branches in `resolve_remember_space()` were already removed.

### Recommended Next Loop (Loop 7)

- Add a CI integration job with ephemeral `neo4j:5.26.0-community` + mocked/live Ollama `nomic-embed-text` smoke tests (including vector dimension migration detection).
- Un-ignore `uv.lock` and use `uv run --frozen` in CI + multi-stage `Dockerfile`.
- Incrementally extract cohesive submodules from `src/exocortex/service.py` (`search.py`, `reflection.py`, `intents.py`) preserving backward-compatible re-exports.

---

## Loop 6.5 — Autonomous Memory Curator, O(k) Search & Real Connected Graph

- **Branch:** `feat/auto-curator-fast-search-real-graph`
- **Problem diagnosed on live homelab stack (1,395 Vault notes / 1,461 Neo4j nodes):**
  - Only **3 `LINKS_TO` edges** existed in Neo4j vs **6,583 `TAGGED_WITH`**, **4,922 `ASSERTS`**, **107 `JUSTIFIES_STEP`**, **5 `CONTRADICTS`** — making the old `LINKS_TO`-only graph disconnected bubbles.
  - `Vault.get_many()` scanned all 1,395 Markdown files on every search (~745–1,141 ms latency vs 14–17 ms Ollama embedding).
  - **1,085/1,395 notes (78%)** were `penalized` (including 535 `confirmed_success` + 90 `decision` notes) and 55 had generic `"Antigravity session ... segment ..."` titles.
  - **66 orphan nodes** in Neo4j absent from the Vault.
- **Changes implemented:**
  - `Vault.get_many()` O(k) lookup via `_id_to_path` + `_verified_paths` cache (`scan_count == 0` on warm cache).
  - New `src/exocortex/curator.py` (338 LOC): deterministic, zero-LLM-cost autonomous curation (quality score, security quarantine lock for injections/secrets, auto-retitling of generic session/chat titles, duplicate task & low-signal chatter archival), wired into `scheduler.py` nightly cycle, `brainctl curate`, and `POST /api/admin/curate`.
  - Real topic/relation Neo4j graph (`Neo4jStore.get_topic_graph` over `LINKS_TO`, `JUSTIFIES_WORKFLOW`, `CONTRADICTS`, and `SHARED_LABEL`) + `find_and_prune_orphans` (`brainctl reconcile-orphans`, `POST /api/admin/reconcile-orphans`).
  - Split `dashboard_debug.py` (273 LOC) with `timings_ms` and skipping redundant Vault scans when Neo4j fulltext returns hits.
  - Upgraded console UI (`dashboard_ui.py` 266 LOC + `dashboard_js.py` 479 LOC): pan/zoom/drag real topic graph with auto-cooling & dark-pill labels, Note Inspector modal (`GET /api/notes/{id}`), latency breakdown pills, Triage text search + clean previews, and Auto-Curate / Prune Orphans buttons.
- **Offline verification (`make check`):** **226 passed in 4.91s**, 0 ruff/format/mypy/bandit issues.

---

## Loop 7 — Slim Neo4j Projections, Warm Vault Index, Heartbeat & Curator Polish

- **Branch:** `perf/neo4j-slim-projection-and-ops-polish`
- **Live profiling root cause after PR #17 (`curate --apply` + `reconcile-orphans --apply` + `sync --no-embed`):**
  - `Vault.get_many()` warm latency dropped from `745–1,141 ms` to **`10.9 ms`**, but cold first search after bulk curation hit `1,965.8 ms`.
  - Neo4j fulltext (`132–172 ms`) and vector (`123–157 ms`) dominated warm search (`369–386 ms`) because `RETURN node` shipped 50 × 768-dim embeddings over Bolt twice per search, ran two `OPTIONAL MATCH` clauses (Cartesian product), and emitted `AggregationSkippedNull`.
  - Live profiling confirmed slim map projection + pattern comprehension + `COUNT {}` cut Neo4j query latency to **`18.3 ms` (fulltext)** and **`16.2 ms` (vector)**.
  - `exocortex-scheduler-1` reported `unhealthy` because Dockerfile `HEALTHCHECK` probes `/healthz`, which `scheduler` does not serve.
- **Changes implemented:**
  - `src/exocortex/graph.py`: slim `_SEARCH_NODE_PROJECTION` and `_GRAPH_NODE_FIELDS` (never returning `.embedding` or missing `.last_feedback_at`), pattern comprehension for `sources`, `COUNT {}` for `graph_score` (no Cartesian product or `AggregationSkippedNull`).
  - `src/exocortex/vault.py` & `src/exocortex/mcp_server.py`: added `Vault.warm_index()` executed in a cancellable background thread during ASGI lifespan startup.
  - `src/exocortex/dashboard_ops.py`: length prefilter + `SequenceMatcher.quick_ratio()` in `_detect_duplicate_tasks`.
  - `src/exocortex/curator.py`: expanded conversational Spanish prefixes (`"si, "`, `"no, "`, `"bueno "`, etc.) and background-polling chatter rules (matching title + body).
  - `src/exocortex/scheduler.py` & `docker-compose.yml`: atomic `.state/scheduler-heartbeat` + Compose `healthcheck` override for `scheduler`.
