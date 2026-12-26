# ADR 0001: Guardrails, Canonical Schema Contract, and Ollama Embeddings

- **Status:** Accepted
- **Date:** 2026-12-25
- **Supersedes / Clarifies:** `docs/rfcs/001-multiuser-label-based-architecture.md` (with respect to removing `space_id`)

## Context

Exocortex evolved across multiple LLM-assisted iterations, producing drift risk around canonical field names (`type` vs `kind`, `space_id` vs `space`), embedding backends (`nomic-embed-text` on configurable Ollama endpoint `192.168.89.32:11434`), and potential introduction of heavy third-party dependencies (`fastembed`, external rerankers). In addition, RFC 001 proposed replacing rigid spaces with label-only filtering, which conflicts with the active multi-user space isolation contract implemented in `src/exocortex/spaces.py`.

## Decision

1. **Canonical Field Names Locked:**
   - `NoteMetadata.type` (projected as `note_type` in Neo4j) MUST NOT be renamed to `kind`.
   - `NoteMetadata.space_id`, `SearchResult.space_id`, `SearchFeedback.space_id`, and Neo4j `node.space_id` MUST NOT be renamed to `space`.
   - `spaces.create_space()` now returns `"space_id"` alongside legacy `"space"` for backward compatibility.
2. **Embedding Contract Preserved:**
   - `BRAIN_EMBEDDING_BASE_URL` and `BRAIN_EMBEDDING_MODEL` remain configurable (explicitly documented in `.env.example` for `http://192.168.89.32:11434/v1` and `nomic-embed-text`) without changing `config.py` defaults so single-gateway cloud deployments remain unaffected.
   - NO `fastembed` or external reranker libraries may be added. Retrieval remains hybrid Neo4j full-text + vector + deterministic Python RRF/trust/scope fusion.
3. **RFC 001 Reconciliation:**
   - Label-based taxonomy enriches retrieval *within* `space_id` boundaries; it does **not** replace `space_id` isolation.
4. **Enforcement:**
   - Locked by offline contract tests in [tests/test_contract_guardrails.py](../../tests/test_contract_guardrails.py).

## Consequences

- Breaking schema renames and unapproved ML dependencies fail CI immediately.
- Cloud/OpenAI and hybrid local Ollama setups coexist cleanly via environment configuration.
