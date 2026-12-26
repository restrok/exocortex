"""Operational console backend: triage queue, note inspector, and mutations."""

from __future__ import annotations

import collections
from datetime import UTC, datetime, timedelta
from difflib import SequenceMatcher
from typing import Any

from exocortex.curator import clean_note_body, curate_vault
from exocortex.dashboard_debug import debug_hybrid_search
from exocortex.dashboard_graph import get_knowledge_graph
from exocortex.models import VaultNote
from exocortex.service import BrainService

__all__ = [
    "archive_note",
    "curate_vault",
    "debug_hybrid_search",
    "delete_note",
    "edit_note_tags",
    "get_knowledge_graph",
    "get_note_detail",
    "get_triage_queue",
    "promote_note",
    "reconcile_neo4j_orphans",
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
            norm_len = len(norm)
            for prev_norm, prev_note in seen_titles:
                if prev_note.metadata.space_id != note.metadata.space_id:
                    continue
                prev_len = len(prev_norm)
                max_len = max(norm_len, prev_len)
                if max_len and (min(norm_len, prev_len) / max_len) < 0.85:
                    continue
                matcher = SequenceMatcher(None, norm, prev_norm)
                if matcher.quick_ratio() >= 0.88 and matcher.ratio() >= 0.88:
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
    q: str | None = None,
    include_personal: bool = False,
    include_obsolete_tasks: bool = True,
    limit: int = 100,
    offset: int = 0,
) -> dict[str, Any]:
    """Return filterable triage queue with clean previews and search."""
    bounded_limit = max(1, min(limit, 250))
    bounded_offset = max(0, offset)
    query_lower = (q or "").strip().lower()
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
        preview = clean_note_body(note.content)
        if query_lower:
            haystack = " ".join(
                [
                    note.metadata.title,
                    preview[:300],
                    reason,
                    " ".join(note.metadata.labels),
                ]
            ).lower()
            if query_lower not in haystack:
                continue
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
                "preview": (preview[:220] + "...") if len(preview) > 220 else preview,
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


def get_note_detail(
    service: BrainService,
    note_id: str,
    *,
    include_personal: bool = False,
) -> dict[str, Any] | None:
    """Return full readable note details for the console inspector."""
    note = service.vault.get(note_id)
    if note is None:
        return None
    if not include_personal and note.metadata.space_id.startswith("personal"):
        return None
    body = note.content.replace("<!-- codex-brain:managed:start -->", "").replace(
        "<!-- codex-brain:managed:end -->", ""
    )
    return {
        "id": str(note.metadata.id),
        "title": note.metadata.title,
        "type": note.metadata.type,
        "space_id": note.metadata.space_id,
        "state": note.metadata.recommendation_state,
        "confidence": round(note.metadata.confidence, 2),
        "evidence_status": note.metadata.evidence_status,
        "extraction_status": note.metadata.extraction_status,
        "superseded_by": note.metadata.superseded_by,
        "labels": note.metadata.labels,
        "manual_labels": note.metadata.manual_labels,
        "claim_count": len(note.metadata.claims),
        "updated_at": note.metadata.updated_at.isoformat(),
        "content": body.strip(),
    }


def reconcile_neo4j_orphans(
    service: BrainService,
    *,
    dry_run: bool = True,
) -> dict[str, Any]:
    """Find or prune Neo4j Note nodes absent from the canonical Vault."""
    valid_ids = {str(n.metadata.id) for n in service.vault.iter_notes()}
    store = service._graph_store()  # pylint: disable=protected-access
    try:
        if hasattr(store, "find_and_prune_orphans"):
            return store.find_and_prune_orphans(valid_ids, dry_run=dry_run)
        return {
            "dry_run": dry_run,
            "orphan_count": 0,
            "deleted_count": 0,
            "samples": [],
        }
    finally:
        if hasattr(store, "close"):
            store.close()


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
