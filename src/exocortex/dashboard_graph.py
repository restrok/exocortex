"""Real project/repository knowledge graph builder (Neo4j with Vault fallback)."""

from __future__ import annotations

import logging
from typing import Any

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
    focus_id: str | None = None,
    space_id: str | None = None,
    include_personal: bool = False,
    limit: int = 120,
) -> dict[str, Any]:
    """Build a real project/repository graph from Neo4j with Vault fallback."""
    bounded_limit = max(1, min(limit, 250))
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
                    "focus_id": focus_id,
                    "available_focuses": focuses,
                    "nodes": payload["nodes"],
                    "edges": payload["edges"],
                }
    except Exception as error:  # pylint: disable=broad-except
        _LOGGER.debug(
            "Neo4j project graph unavailable (%s); falling back to Vault",
            error.__class__.__name__,
        )
    finally:
        if store is not None and hasattr(store, "close"):
            store.close()

    eligible = [
        n
        for n in notes
        if n.metadata.type in _GRAPH_TYPES
        and not n.metadata.superseded_by
        and n.metadata.recommendation_state != "quarantined"
    ]
    by_id = {str(n.metadata.id): n for n in eligible}
    by_title = {n.metadata.title.lower(): n for n in eligible}
    centers = (
        [by_id[focus_id]]
        if focus_id and focus_id in by_id
        else [n for n in eligible if n.metadata.type in {"project", "repository"}][:15]
    )
    nodes_map: dict[str, dict[str, Any]] = {}
    edges_map: dict[tuple[str, str, str], dict[str, Any]] = {}

    def _add_node(note: VaultNote) -> None:
        nid = str(note.metadata.id)
        nodes_map.setdefault(
            nid,
            {
                "id": nid,
                "title": note.metadata.title,
                "type": note.metadata.type,
                "space_id": note.metadata.space_id,
                "state": note.metadata.recommendation_state,
                "confidence": round(note.metadata.confidence, 2),
            },
        )

    for center in centers:
        _add_node(center)
        cid = str(center.metadata.id)
        center_links = {link.lower() for link in extract_links(center)}
        center_key = center.metadata.title.lower()
        for other in eligible:
            oid = str(other.metadata.id)
            if oid == cid:
                continue
            other_links = {link.lower() for link in extract_links(other)}
            relation: str | None = None
            if (
                oid.lower() in center_links
                or other.metadata.title.lower() in center_links
                or cid.lower() in other_links
                or center_key in other_links
                or by_title.get(other.metadata.title.lower()) is center
            ):
                relation = "LINKS_TO"
            elif (
                center.metadata.type == "project"
                and other.metadata.scope.project
                and other.metadata.scope.project.lower() == center_key
            ) or (
                center.metadata.type == "repository"
                and other.metadata.scope.repository
                and other.metadata.scope.repository.lower() == center_key
            ):
                relation = "SCOPED_TO"
            if relation and len(edges_map) < bounded_limit:
                _add_node(other)
                edges_map[(cid, oid, relation)] = {
                    "source": cid,
                    "target": oid,
                    "relation": relation,
                }

    return {
        "source": "vault",
        "focus_id": focus_id,
        "available_focuses": focuses,
        "nodes": list(nodes_map.values()),
        "edges": list(edges_map.values()),
    }
