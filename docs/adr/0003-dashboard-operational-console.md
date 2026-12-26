# ADR 0003: Modular Dashboard Operational Console

- **Status:** Accepted
- **Date:** 2026-12-25

## Context

The legacy dashboard (`src/exocortex/dashboard.py`, 1,148 LOC) was a static monitor with a synthetic radial `CORE` bubble graph, unescaped `.innerHTML` DOM XSS sinks, hardcoded private LAN IP (`192.168.89.32`) and legacy model fallback (`deepseek-v4-flash`), unredacted internal paths/URIs, and no lifecycle triage or retrieval debugging tools.

## Decision

Decompose the dashboard into four focused modules, each strictly `<= 600` LOC (`AGENTS.md` §3.2):
1. **`src/exocortex/dashboard.py` (145 LOC):** Backward-compatible metrics aggregation (`get_dashboard_data` preserving `total_notes` contract for `tests/test_dashboard.py`), doctor TTL cache, truthful `embedding_gateway` health, and redaction of internal paths/URIs unless `include_internal=True` (`?admin=1` + auth/loopback).
2. **`src/exocortex/dashboard_ops.py` (542 LOC):**
   - **Triage & Lifecycle Queue** (`quarantined`, `penalized`, `superseded`, duplicate/stale >30d `task` notes) with explicit reasons and quick actions (`promote`, `archive`, `delete`, `edit tags`) updating Vault + Neo4j projection + index state.
   - **Hybrid Search & Retrieval Debugger** executing the exact Exocortex pipeline (lexical, `nomic-embed-text` vector, graph hops, RRF, scope/trust filters) without dropping candidates and explaining why each entered or was excluded from agent context.
3. **`src/exocortex/dashboard_graph.py` (157 LOC):** Real project/repository graph querying `Neo4jStore.get_project_graph()` (parameterized Cypher over `LINKS_TO`) with automatic deterministic Vault fallback (`extract_links()` + `scope.project`/`scope.repository`) connecting `project`/`repository` centers to `decision`, `incident`, `pattern`, and `workflow` notes while excluding `personal-*` spaces by default.
4. **`src/exocortex/dashboard_ui.py` (490 LOC):** Zero-CDN dark-mode console (`Overview`, `Triage Queue`, `Search Debugger`, `Knowledge Graph`) using strict `escapeHtml()` + `textContent` rendering, inline JSON script-breakout escaping, cancelled `requestAnimationFrame` when inactive, and an explicit Admin Details toggle.

All new console API endpoints (`/api/triage`, `/api/notes/{id}/*`, `/api/debug/search`, `/api/graph`) sit behind `_ExocortexASGIMiddleware` (Bearer auth, CSRF Origin checks, CSP/security headers, `X-Request-ID`).

## Consequences

- Daily memory curation, obsolete-task cleanup, retrieval debugging, and project graph inspection happen inside one zero-CDN console with zero extra containers.
- Stored/DOM XSS vectors and unauthenticated internal topology disclosures are eliminated.
- Verified offline by `tests/test_dashboard.py` and `tests/test_dashboard_console.py`.
