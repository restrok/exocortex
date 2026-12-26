"""Real topic & relation knowledge graph builder (Neo4j with Vault fallback)."""

from __future__ import annotations

import collections
import logging
from typing import Any

from exocortex.curator import is_generic_title
from exocortex.models import VaultNote
from exocortex.service import BrainService
from exocortex.vault import extract_links

_LOGGER = logging.getLogger(__name__)
_GRAPH_TYPES = frozenset(
    {"project", "repository", "decision", "incident", "pattern", "workflow"}
)


def get_knowledge_graph(
    service: BrainService,
    *,
    topic_label: str | None = None,
    focus_id: str | None = None,
    space_id: str | None = None,
    include_personal: bool = False,
    limit: int = 80,
) -> dict[str, Any]:
    """Build a connected graph using real Neo4j relations or Vault fallback."""
    bounded_limit = max(10, min(limit, 160))
    notes = list(service.vault.iter_notes(space_id=space_id))
    if not include_personal:
        notes = [n for n in notes if not n.metadata.space_id.startswith("personal")]
    focuses = sorted(
        (
            {
                "id": str(n.metadata.id),
                "title": n.metadata.title,
                "type": n.metadata.type,
                "space_id": n.metadata.space_id,
            }
            for n in notes
            if n.metadata.type in {"project", "repository"}
            and not n.metadata.superseded_by
            and n.metadata.recommendation_state != "quarantined"
            and not is_generic_title(n.metadata.title)
        ),
        key=lambda item: item["title"].lower(),
    )
    allowed_spaces = (
        [space_id]
        if space_id
        else None
        if include_personal
        else sorted({n.metadata.space_id for n in notes})
    )

    store = None
    try:
        store = service._graph_store()  # pylint: disable=protected-access
        if hasattr(store, "get_topic_graph") and (
            allowed_spaces is None or allowed_spaces
        ):
            payload = store.get_topic_graph(
                topic_label=topic_label,
                focus_id=focus_id,
                allowed_spaces=allowed_spaces,
                limit=bounded_limit,
            )
            if payload.get("nodes"):
                return {
                    "source": "neo4j",
                    "active_label": payload.get("active_label"),
                    "focus_id": focus_id,
                    "available_topics": payload.get("available_topics", []),
                    "available_focuses": focuses,
                    "nodes": payload["nodes"],
                    "edges": payload["edges"],
                }
        if hasattr(store, "get_project_graph") and (
            allowed_spaces is None or allowed_spaces
        ):
            payload = store.get_project_graph(
                focus_id=focus_id,
                allowed_spaces=allowed_spaces,
                limit=bounded_limit,
            )
            if payload.get("nodes"):
                return {
                    "source": "neo4j",
                    "active_label": topic_label,
                    "focus_id": focus_id,
                    "available_topics": [],
                    "available_focuses": focuses,
                    "nodes": payload["nodes"],
                    "edges": payload["edges"],
                }
    except Exception as error:  # pylint: disable=broad-except
        _LOGGER.debug(
            "Neo4j graph unavailable (%s); falling back to Vault",
            error.__class__.__name__,
        )
    finally:
        if store is not None and hasattr(store, "close"):
            store.close()

    return _vault_graph_fallback(
        notes,
        topic_label=topic_label,
        focus_id=focus_id,
        focuses=focuses,
        limit=bounded_limit,
    )


def _vault_graph_fallback(
    notes: list[VaultNote],
    *,
    topic_label: str | None,
    focus_id: str | None,
    focuses: list[dict[str, str]],
    limit: int,
) -> dict[str, Any]:
    """Deterministic Vault graph using LINKS_TO, scope, and shared labels."""
    eligible = [
        n
        for n in notes
        if n.metadata.type in _GRAPH_TYPES
        and not n.metadata.superseded_by
        and n.metadata.recommendation_state != "quarantined"
    ]
    label_counter: collections.Counter[str] = collections.Counter()
    for n in eligible:
        for lbl in set(n.metadata.labels):
            label_counter[lbl] += 1
    available_topics = [
        {"label": lbl, "count": cnt} for lbl, cnt in label_counter.most_common(25)
    ]
    active_label = topic_label
    if not active_label and not focus_id and available_topics:
        active_label = str(available_topics[0]["label"])

    by_id = {str(n.metadata.id): n for n in eligible}
    if focus_id and focus_id in by_id:
        selected = [
            by_id[focus_id],
            *[n for n in eligible if str(n.metadata.id) != focus_id][:29],
        ]
    elif active_label:
        selected = [n for n in eligible if active_label in n.metadata.labels][:32]
    else:
        selected = eligible[:32]

    nodes_map: dict[str, dict[str, Any]] = {}
    for note in selected:
        nid = str(note.metadata.id)
        nodes_map[nid] = {
            "id": nid,
            "title": note.metadata.title,
            "type": note.metadata.type,
            "space_id": note.metadata.space_id,
            "state": note.metadata.recommendation_state,
            "confidence": round(note.metadata.confidence, 2),
            "degree": 0,
        }

    edges: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str]] = set()
    for i, a in enumerate(selected):
        aid = str(a.metadata.id)
        a_links = {lnk.lower() for lnk in extract_links(a)}
        a_labels = set(a.metadata.labels)
        for b in selected[i + 1 :]:
            if len(edges) >= limit:
                break
            bid = str(b.metadata.id)
            b_links = {lnk.lower() for lnk in extract_links(b)}
            if (
                bid.lower() in a_links
                or b.metadata.title.lower() in a_links
                or aid.lower() in b_links
                or a.metadata.title.lower() in b_links
            ):
                key = (aid, bid, "LINKS_TO")
                if key not in seen:
                    seen.add(key)
                    edges.append(
                        {
                            "source": aid,
                            "target": bid,
                            "relation": "LINKS_TO",
                            "label": "links",
                            "weight": 3,
                        }
                    )
                    nodes_map[aid]["degree"] += 1
                    nodes_map[bid]["degree"] += 1
                continue
            shared = sorted((a_labels & set(b.metadata.labels)) - {active_label or ""})
            if shared:
                key = (aid, bid, "SHARED_LABEL")
                if key not in seen:
                    seen.add(key)
                    edges.append(
                        {
                            "source": aid,
                            "target": bid,
                            "relation": "SHARED_LABEL",
                            "label": shared[0],
                            "weight": len(shared),
                        }
                    )
                    nodes_map[aid]["degree"] += 1
                    nodes_map[bid]["degree"] += 1

    return {
        "source": "vault",
        "active_label": active_label,
        "focus_id": focus_id,
        "available_topics": available_topics,
        "available_focuses": focuses,
        "nodes": list(nodes_map.values()),
        "edges": edges,
    }
