"""Hybrid search & retrieval debugger with per-stage millisecond timings."""

from __future__ import annotations

import time
from typing import Any

from exocortex.models import AnswerMode, SearchResult
from exocortex.service import (
    BrainService,
    _analyze_query,
    _annotate_scope,
    _annotate_search_result,
    _context_result_matches_query,
    _effective_labels,
    _entity_scope_mismatch,
    _excerpt,
    _fallback_result_matches_query,
    _fuse_results,
    _generic_result_matches_query,
    _literal_anchor_query,
    _non_empty_scope,
    _note_actions,
    _pattern_matches_query,
    _scope_matches,
    _tokens,
)


def debug_hybrid_search(
    service: BrainService,
    query: str,
    *,
    space_id: str | None = None,
    allowed_spaces: list[str] | None = None,
    answer_mode: AnswerMode = "conservative",
    limit: int = 20,
) -> dict[str, Any]:
    """Run Exocortex hybrid retrieval and explain why every candidate entered or not."""
    bounded_limit = max(1, min(limit, 50))
    sanitized = service.sanitizer.sanitize(query)
    if service.sanitizer.contains_prompt_injection(query) or sanitized.findings:
        return {
            "query": query,
            "status": "abstained",
            "abstention_reason": "query_rejected_by_sanitizer",
            "embedding_model": service.settings.embedding_model,
            "embedding_degraded": False,
            "answer_mode": answer_mode,
            "timings_ms": {
                "neo4j_fulltext_ms": 0.0,
                "embed_ms": 0.0,
                "neo4j_vector_ms": 0.0,
                "vault_hydrate_ms": 0.0,
                "total_ms": 0.0,
            },
            "candidates": [],
        }
    sanitized_query = sanitized.text
    analysis = _analyze_query(sanitized_query)
    tokens = set(_tokens(sanitized_query))
    query_labels = set(service.labels.canonicalize(list(tokens)))
    generic_query = (
        analysis.mode in {"general", "exploratory"}
        and not analysis.actions
        and not _non_empty_scope(analysis.scope)
    )
    eff_spaces = (
        allowed_spaces
        if allowed_spaces is not None
        else ([space_id] if space_id else None)
    )

    lexical_results: list[SearchResult] = []
    semantic_results: list[SearchResult] = []
    raw_graph_hops: dict[str, int] = {}
    degraded = False

    t_total_0 = time.perf_counter()
    timings_ms: dict[str, float] = {
        "neo4j_fulltext_ms": 0.0,
        "embed_ms": 0.0,
        "neo4j_vector_ms": 0.0,
        "vault_hydrate_ms": 0.0,
        "total_ms": 0.0,
    }
    store = None
    try:
        t0 = time.perf_counter()
        try:
            store = service._graph_store()  # pylint: disable=protected-access
            lexical_results = store.search_fulltext(
                sanitized_query,
                space_id=space_id,
                limit=50,
                allowed_spaces=eff_spaces,
            )
            for item in lexical_results:
                raw_graph_hops[item.note_id] = round(item.graph_score)
        except Exception:  # pylint: disable=broad-except
            degraded = True
            lexical_results = service._lexical_search(  # pylint: disable=protected-access
                sanitized_query,
                space_id=space_id,
                limit=50,
                allowed_spaces=eff_spaces,
            )
        timings_ms["neo4j_fulltext_ms"] = round((time.perf_counter() - t0) * 1000, 1)

        if not lexical_results:
            literal_query = _literal_anchor_query(analysis)
            vault_lex = service._lexical_search(  # pylint: disable=protected-access
                literal_query or sanitized_query,
                space_id=space_id,
                limit=50,
                allowed_spaces=eff_spaces,
            )
            known = {r.note_id for r in lexical_results}
            lexical_results.extend(r for r in vault_lex if r.note_id not in known)

        try:
            t_emb = time.perf_counter()
            emb = service.gateway.embed(
                sanitized_query,
                timeout_seconds=service.settings.search_embedding_timeout_seconds,
            )
            timings_ms["embed_ms"] = round((time.perf_counter() - t_emb) * 1000, 1)
            if store is None:
                store = service._graph_store()  # pylint: disable=protected-access
            t_vec = time.perf_counter()
            semantic_results = store.search_vector(
                emb,
                space_id=space_id,
                limit=50,
                allowed_spaces=eff_spaces,
            )
            timings_ms["neo4j_vector_ms"] = round(
                (time.perf_counter() - t_vec) * 1000, 1
            )
            for item in semantic_results:
                raw_graph_hops[item.note_id] = max(
                    raw_graph_hops.get(item.note_id, 0),
                    round(item.graph_score),
                )
        except Exception:  # pylint: disable=broad-except
            degraded = True
    finally:
        if store is not None and hasattr(store, "close"):
            store.close()

    ranked = _fuse_results(lexical_results, semantic_results, tokens, query_labels)
    t_hyd = time.perf_counter()
    notes_by_id = service.vault.get_many([r.note_id for r in ranked])
    timings_ms["vault_hydrate_ms"] = round((time.perf_counter() - t_hyd) * 1000, 1)
    candidates: list[dict[str, Any]] = []
    for result in ranked:
        note = notes_by_id.get(result.note_id)
        reasons: list[str] = []
        bucket = "excluded"
        included = False
        if note is None:
            reasons.append("missing_in_vault")
        else:
            result.title = note.metadata.title
            result.note_type = note.metadata.type
            result.space_id = note.metadata.space_id
            result.labels = _effective_labels(note)
            result.evidence_status = note.metadata.evidence_status
            result.recommendation_state = note.metadata.recommendation_state
            result.confidence = note.metadata.confidence
            result.excerpt = _excerpt(note.content, tokens)
            result.claims = note.metadata.claims
            result.actions = _note_actions(note)
            _annotate_search_result(result, note, analysis)
            _annotate_scope(result, note, analysis)
            if _entity_scope_mismatch(note, analysis):
                result.scope_match = "mismatch"
                result.scope_fit_score = 0.25
            result.score = round(
                result.score
                * (
                    0.75
                    + 0.15 * result.scope_fit_score
                    + 0.10 * result.abstraction_fit_score
                ),
                6,
            )
            if note.metadata.superseded_by:
                reasons.append("superseded")
            elif note.metadata.recommendation_state == "quarantined":
                reasons.append("quarantined_excluded")
            elif not note.content.strip():
                reasons.append("empty_content")
            elif not _scope_matches(
                note,
                analysis,
                project_id=None,
                repository_id=None,
                query_labels=query_labels,
            ):
                reasons.append("scope_filter_mismatch")
            elif result.scope_match == "mismatch":
                reasons.append("entity_scope_mismatch")
            elif result.score < 0.45:
                reasons.append("below_threshold_0.45")
            elif result.verification_status == "candidate":
                if answer_mode == "exploration":
                    bucket = "candidate"
                    included = True
                    reasons.append("semantic_only_candidate_in_exploration")
                else:
                    reasons.append("semantic_only_excluded_in_conservative_mode")
            elif result.claim_support == "contradictory":
                bucket = "contradictory"
                reasons.append("contradictory_evidence")
            elif result.claim_support == "direct" or (
                generic_query
                and (
                    (
                        result.knowledge_level == "pattern"
                        and _pattern_matches_query(result, analysis, query_labels)
                    )
                    or (
                        _generic_result_matches_query(result, analysis, query_labels)
                        and _fallback_result_matches_query(
                            result, analysis, query_labels
                        )
                    )
                )
            ):
                bucket = "data"
                included = True
                reasons.append("direct_verified_match")
            elif _context_result_matches_query(result, analysis, query_labels):
                bucket = "context_related"
                included = True
                reasons.append("context_only_related")
            else:
                reasons.append("insufficient_direct_claim_support")

        candidates.append(
            {
                "note_id": result.note_id,
                "title": result.title,
                "type": result.note_type,
                "space_id": result.space_id,
                "state": result.recommendation_state,
                "semantic_score": round(result.semantic_score, 4),
                "lexical_score": round(result.lexical_score, 4),
                "rrf_score": round(result.rrf_score, 4),
                "graph_score": round(result.graph_score, 4),
                "graph_hops": raw_graph_hops.get(result.note_id, 0),
                "final_score": round(result.score, 4),
                "claim_support": result.claim_support,
                "verification_status": result.verification_status,
                "included": included,
                "bucket": bucket,
                "reasons": reasons,
            }
        )

    timings_ms["total_ms"] = round((time.perf_counter() - t_total_0) * 1000, 1)
    candidates.sort(key=lambda item: item["final_score"], reverse=True)
    return {
        "query": sanitized_query,
        "status": "degraded" if degraded else "ok",
        "embedding_model": service.settings.embedding_model,
        "embedding_degraded": degraded,
        "answer_mode": answer_mode,
        "query_mode": analysis.mode,
        "timings_ms": timings_ms,
        "candidates": candidates[:bounded_limit],
    }
