"""Operational console backend: triage queue, search debugger, and real graph."""

from __future__ import annotations

import collections
from datetime import UTC, datetime, timedelta
from difflib import SequenceMatcher
from typing import Any

from exocortex.dashboard_graph import get_knowledge_graph
from exocortex.models import AnswerMode, SearchResult, VaultNote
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

__all__ = [
    "archive_note",
    "debug_hybrid_search",
    "delete_note",
    "edit_note_tags",
    "get_knowledge_graph",
    "get_triage_queue",
    "promote_note",
]

_STALE_TASK_DAYS = 30


def _visible_notes(
    service: BrainService,
    *,
    include_personal: bool = False,
    space_id: str | None = None,
) -> list[VaultNote]:
    notes = list(service.vault.iter_notes(space_id=space_id))
    if include_personal:
        return notes
    return [n for n in notes if not n.metadata.space_id.startswith("personal")]


def _detect_duplicate_tasks(notes: list[VaultNote]) -> dict[str, dict[str, Any]]:
    """Detect exact and near-duplicate task notes for triage cleanup."""
    tasks = [
        n for n in notes if n.metadata.type == "task" and not n.metadata.superseded_by
    ]
    tasks.sort(
        key=lambda n: (
            n.metadata.confidence,
            n.metadata.usage_count,
            str(n.metadata.id),
        ),
        reverse=True,
    )
    by_norm_title: dict[str, VaultNote] = {}
    duplicates: dict[str, dict[str, Any]] = {}
    seen_titles: list[tuple[str, VaultNote]] = []
    for note in tasks:
        norm = " ".join(note.metadata.title.lower().split())
        if not norm:
            continue
        if norm in by_norm_title:
            canon = by_norm_title[norm]
            duplicates[str(note.metadata.id)] = {
                "duplicate_of": str(canon.metadata.id),
                "duplicate_title": canon.metadata.title,
                "reason": "duplicate_task_exact",
            }
            continue
        matched_canon: VaultNote | None = None
        if len(seen_titles) <= 400:
            for prev_norm, prev_note in seen_titles:
                if (
                    prev_note.metadata.space_id == note.metadata.space_id
                    and SequenceMatcher(None, norm, prev_norm).ratio() >= 0.88
                ):
                    matched_canon = prev_note
                    break
        if matched_canon is not None:
            duplicates[str(note.metadata.id)] = {
                "duplicate_of": str(matched_canon.metadata.id),
                "duplicate_title": matched_canon.metadata.title,
                "reason": "duplicate_task_similar",
            }
            continue
        by_norm_title[norm] = note
        seen_titles.append((norm, note))
    return duplicates


def _triage_reason(
    note: VaultNote,
    *,
    duplicate_map: dict[str, dict[str, Any]],
    stale_cutoff: datetime,
) -> tuple[str | None, str | None]:
    """Classify why a note is in the triage queue."""
    note_id = str(note.metadata.id)
    state = note.metadata.recommendation_state
    if state == "quarantined":
        if note.metadata.extraction_status == "fallback":
            return "quarantined_fallback_or_injection", None
        if note.metadata.confidence < 0.3:
            return "quarantined_low_confidence", None
        return "quarantined_review_required", None
    if state == "superseded" or note.metadata.superseded_by:
        return f"superseded:{note.metadata.superseded_by or 'replaced'}", None
    if state == "penalized":
        if note.metadata.extraction_status == "fallback":
            return "penalized_fallback_extraction", None
        if note.metadata.schema_version < 2:
            return "penalized_legacy_schema", None
        if note.metadata.evidence_status in {"unknown", "proposal", "investigation"}:
            return f"penalized_evidence_{note.metadata.evidence_status}", None
        return "penalized_low_confidence", None
    if note.metadata.type == "task":
        dup = duplicate_map.get(note_id)
        if dup is not None:
            return str(dup["reason"]), str(dup["duplicate_of"])
        updated = note.metadata.updated_at or note.metadata.created_at
        if (
            updated.tzinfo is not None
            and updated < stale_cutoff
            and note.metadata.usage_count == 0
            and note.metadata.confidence < 0.7
        ):
            return "obsolete_stale_task", None
    return None, None


def get_triage_queue(
    service: BrainService,
    *,
    state: str | None = None,
    include_personal: bool = False,
    include_obsolete_tasks: bool = True,
    limit: int = 100,
    offset: int = 0,
) -> dict[str, Any]:
    """Return filterable triage queue for quarantined, penalized, superseded, tasks."""
    bounded_limit = max(1, min(limit, 250))
    bounded_offset = max(0, offset)
    notes = _visible_notes(service, include_personal=include_personal)
    duplicate_map = _detect_duplicate_tasks(notes)
    stale_cutoff = datetime.now(UTC) - timedelta(days=_STALE_TASK_DAYS)

    counts = collections.Counter[str]()
    total_tasks = sum(1 for n in notes if n.metadata.type == "task")
    items: list[dict[str, Any]] = []

    for note in notes:
        reason, duplicate_of = _triage_reason(
            note,
            duplicate_map=duplicate_map,
            stale_cutoff=stale_cutoff,
        )
        if reason is None:
            continue
        is_obsolete_task = reason in {
            "duplicate_task_exact",
            "duplicate_task_similar",
            "obsolete_stale_task",
        }
        if is_obsolete_task and not include_obsolete_tasks:
            continue
        bucket = (
            "obsolete_task" if is_obsolete_task else note.metadata.recommendation_state
        )
        counts[bucket] += 1
        if state and state != "all":
            if state == "obsolete_task" and not is_obsolete_task:
                continue
            if state != "obsolete_task" and note.metadata.recommendation_state != state:
                continue
        preview = note.content.strip().replace("\n", " ")
        items.append(
            {
                "id": str(note.metadata.id),
                "title": note.metadata.title,
                "type": note.metadata.type,
                "space_id": note.metadata.space_id,
                "state": note.metadata.recommendation_state,
                "bucket": bucket,
                "confidence": round(note.metadata.confidence, 2),
                "evidence_status": note.metadata.evidence_status,
                "extraction_status": note.metadata.extraction_status,
                "labels": note.metadata.labels,
                "manual_labels": note.metadata.manual_labels,
                "updated_at": note.metadata.updated_at.isoformat(),
                "reason": reason,
                "duplicate_of": duplicate_of,
                "preview": (preview[:160] + "...") if len(preview) > 160 else preview,
            }
        )

    items.sort(key=lambda item: (item["state"] != "quarantined", item["updated_at"]))
    total_count = len(items)
    page = items[bounded_offset : bounded_offset + bounded_limit]
    return {
        "counts": {
            "quarantined": counts["quarantined"],
            "penalized": counts["penalized"],
            "superseded": counts["superseded"],
            "obsolete_task": counts["obsolete_task"],
            "total_tasks": total_tasks,
        },
        "total_count": total_count,
        "offset": bounded_offset,
        "limit": bounded_limit,
        "has_more": bounded_offset + len(page) < total_count,
        "items": page,
    }


def _sync_note_projection(service: BrainService, note: VaultNote) -> bool:
    """Sync one updated Vault note to Neo4j best-effort."""
    return service._sync_projection(note)  # pylint: disable=protected-access


def promote_note(service: BrainService, note_id: str) -> dict[str, Any] | None:
    """Promote a note to active recommendation state and sync projection."""
    note = service.vault.get(note_id)
    if note is None:
        return None
    note.metadata.recommendation_state = "active"
    note.metadata.superseded_by = None
    if note.metadata.confidence < 0.5:
        note.metadata.confidence = 0.7
    service.vault.update_metadata(note)
    synced = _sync_note_projection(service, note)
    return {
        "id": str(note.metadata.id),
        "state": note.metadata.recommendation_state,
        "confidence": note.metadata.confidence,
        "synced": synced,
    }


def archive_note(
    service: BrainService,
    note_id: str,
    reason: str = "archived-via-console",
) -> dict[str, Any] | None:
    """Archive a note by marking it superseded and syncing projection."""
    note = service.vault.get(note_id)
    if note is None:
        return None
    clean_reason = service.sanitizer.sanitize(reason).text.strip()[:120] or "archived"
    note.metadata.recommendation_state = "superseded"
    note.metadata.superseded_by = clean_reason
    service.vault.update_metadata(note)
    synced = _sync_note_projection(service, note)
    return {
        "id": str(note.metadata.id),
        "state": note.metadata.recommendation_state,
        "superseded_by": note.metadata.superseded_by,
        "synced": synced,
    }


def delete_note(service: BrainService, note_id: str) -> dict[str, Any] | None:
    """Delete a note from Vault and best-effort from Neo4j and index state."""
    deleted = service.vault.delete(note_id)
    if not deleted:
        return None
    graph_deleted = False
    store = service._graph_store()  # pylint: disable=protected-access
    try:
        if hasattr(store, "delete_note"):
            store.delete_note(note_id)
            graph_deleted = True
    except Exception:  # pylint: disable=broad-except
        graph_deleted = False
    finally:
        if hasattr(store, "close"):
            store.close()
    state = service._load_index_state()  # pylint: disable=protected-access
    if note_id in state:
        state.pop(note_id, None)
        service._save_index_state(state)  # pylint: disable=protected-access
    return {"id": note_id, "deleted": True, "graph_deleted": graph_deleted}


def edit_note_tags(
    service: BrainService,
    note_id: str,
    tags: list[str],
) -> dict[str, Any] | None:
    """Update canonical manual labels on a note and sync projection."""
    note = service.vault.get(note_id)
    if note is None:
        return None
    cleaned = [
        service.sanitizer.sanitize(tag).text.strip()
        for tag in tags
        if isinstance(tag, str) and tag.strip()
    ][:32]
    canonical = service.labels.canonicalize(cleaned)
    note.metadata.manual_labels = canonical
    note.metadata.labels = sorted(set(note.metadata.labels) | set(canonical))
    service.vault.update_metadata(note)
    synced = _sync_note_projection(service, note)
    return {
        "id": str(note.metadata.id),
        "manual_labels": note.metadata.manual_labels,
        "labels": note.metadata.labels,
        "synced": synced,
    }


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

    store = None
    try:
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

        literal_query = _literal_anchor_query(analysis)
        if not lexical_results or literal_query:
            vault_lex = service._lexical_search(  # pylint: disable=protected-access
                literal_query or sanitized_query,
                space_id=space_id,
                limit=50,
                allowed_spaces=eff_spaces,
            )
            known = {r.note_id for r in lexical_results}
            lexical_results.extend(r for r in vault_lex if r.note_id not in known)

        try:
            emb = service.gateway.embed(
                sanitized_query,
                timeout_seconds=service.settings.search_embedding_timeout_seconds,
            )
            if store is None:
                store = service._graph_store()  # pylint: disable=protected-access
            semantic_results = store.search_vector(
                emb,
                space_id=space_id,
                limit=50,
                allowed_spaces=eff_spaces,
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
    notes_by_id = service.vault.get_many([r.note_id for r in ranked])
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

    candidates.sort(key=lambda item: item["final_score"], reverse=True)
    return {
        "query": sanitized_query,
        "status": "degraded" if degraded else "ok",
        "embedding_model": service.settings.embedding_model,
        "embedding_degraded": degraded,
        "answer_mode": answer_mode,
        "query_mode": analysis.mode,
        "candidates": candidates[:bounded_limit],
    }
