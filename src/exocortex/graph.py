"""Neo4j projection and retrieval for canonical Vault notes."""

from __future__ import annotations

import json
import re
from collections.abc import Iterable
from typing import Any, cast

from neo4j import GraphDatabase

from exocortex.config import Settings
from exocortex.models import (
    ActionSignature,
    Claim,
    EvidenceStatus,
    KnowledgeLevel,
    KnowledgeScope,
    RecommendationState,
    SearchResult,
    SourceReference,
    VaultNote,
)
from exocortex.vault import extract_links

_LABELS = {
    "project": "Project",
    "task": "Task",
    "decision": "Decision",
    "pattern": "Pattern",
    "incident": "Incident",
    "command": "Command",
    "repository": "Repository",
    "system": "System",
    "workflow": "Workflow",
    "proactive_intent": "ProactiveIntent",
}

_LUCENE_SPECIAL_RE = re.compile(r'([+\-!(){}\[\]^"~*?:\\/]|&&|\|\|)')
_LUCENE_BOOL_RE = re.compile(r"\b(AND|OR|NOT|TO)\b")
_MAX_LUCENE_QUERY_CHARS = 1000
_SEARCH_NODE_PROJECTION = (
    "node {.id, .title, .note_type, .space_id, .path, .content, .confidence, "
    ".labels, .evidence_status, .recommendation_state, .knowledge_level, "
    ".pattern_key, .scope_json, .claims_json, .actions_json}"
)
_GRAPH_NODE_FIELDS = (
    "{.id, .title, .note_type, .space_id, .recommendation_state, .confidence}"
)


def _escape_lucene_query(query: str) -> str:
    """Escape Lucene special syntax and boolean operators to prevent crashes."""
    trimmed = query.strip()[:_MAX_LUCENE_QUERY_CHARS]
    escaped = _LUCENE_SPECIAL_RE.sub(r"\\\1", trimmed)
    escaped = _LUCENE_BOOL_RE.sub(lambda match: match.group(1).lower(), escaped)
    return escaped.strip()


class Neo4jStore:
    """Project canonical notes into Neo4j and run graph-aware retrieval."""

    def __init__(self, settings: Settings) -> None:
        """Create a Neo4j driver with explicit connection timeouts."""
        self._driver = GraphDatabase.driver(
            settings.neo4j_uri,
            auth=(
                settings.neo4j_username,
                settings.neo4j_password.get_secret_value(),
            ),
            connection_timeout=5.0,
            connection_acquisition_timeout=10.0,
        )

    def __enter__(self) -> Neo4jStore:
        """Enter context manager and return the store instance."""
        return self

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        """Close the underlying Neo4j driver on context exit."""
        self.close()

    def close(self) -> None:
        """Close the underlying Neo4j driver."""
        self._driver.close()

    def verify_connectivity(self) -> None:
        """Raise when Neo4j cannot be reached."""
        self._driver.verify_connectivity()

    def ensure_schema(self, embedding_dimensions: int | None = None) -> None:
        """Create idempotent constraints and indexes."""
        statements = [
            (
                "CREATE CONSTRAINT note_id IF NOT EXISTS "
                "FOR (note:Note) REQUIRE note.id IS UNIQUE"
            ),
            (
                "CREATE CONSTRAINT source_id IF NOT EXISTS "
                "FOR (source:Source) REQUIRE source.id IS UNIQUE"
            ),
            (
                "CREATE FULLTEXT INDEX note_search_v2 IF NOT EXISTS "
                "FOR (note:Note) ON EACH [note.title, note.content, note.label_text]"
            ),
            (
                "CREATE CONSTRAINT label_id IF NOT EXISTS "
                "FOR (label:Label) REQUIRE label.id IS UNIQUE"
            ),
            (
                "CREATE CONSTRAINT claim_id IF NOT EXISTS "
                "FOR (claim:Claim) REQUIRE claim.id IS UNIQUE"
            ),
        ]
        if embedding_dimensions is not None:
            if (
                not isinstance(embedding_dimensions, int)
                or isinstance(embedding_dimensions, bool)
                or not (0 < embedding_dimensions <= 8192)
            ):
                raise ValueError(
                    f"Invalid embedding_dimensions: {embedding_dimensions}"
                )
            statements.append(
                "CREATE VECTOR INDEX note_embedding IF NOT EXISTS "
                "FOR (note:Note) ON (note.embedding) OPTIONS {indexConfig: {"
                f"`vector.dimensions`: {embedding_dimensions}, "
                "`vector.similarity_function`: 'cosine'}}"
            )
        with self._driver.session() as session:
            for statement in statements:
                session.run(statement).consume()
            session.run(
                "MATCH (note:Note)-[legacy]->(linked:Note) "
                "WHERE type(legacy) = 'MENTIONS' "
                "MERGE (note)-[:LINKS_TO]->(linked) "
                "DELETE legacy"
            ).consume()

    def upsert_note(
        self,
        note: VaultNote,
        embedding: list[float] | None = None,
    ) -> None:
        """Upsert a note, source provenance, and explicit note links."""
        self.upsert_notes([(note, embedding)])

    def upsert_notes(
        self,
        notes: list[tuple[VaultNote, list[float] | None]],
    ) -> None:
        """Upsert notes and relationships atomically using UNWIND operations."""
        if not notes:
            return
        rows = [_note_row(note, embedding) for note, embedding in notes]
        claim_keys = sorted(
            {
                claim_data["properties"]["claim_key"]
                for row in rows
                for claim_data in row["claims"]
            }
        )

        def _work(tx: Any) -> None:
            for note_type, label in _LABELS.items():
                typed_rows = [row for row in rows if row["note_type"] == note_type]
                if not typed_rows:
                    continue
                tx.run(
                    "UNWIND $notes AS row "
                    "MERGE (note:Note {id: row.id}) "
                    "REMOVE note:Project:Task:Decision:Pattern:Incident:Command:"
                    "Repository:System:Workflow:ProactiveIntent "
                    f"SET note:{label} "
                    "SET note += row.properties",
                    notes=typed_rows,
                ).consume()
            tx.run(
                "UNWIND $notes AS row "
                "MATCH (note:Note {id: row.id}) "
                "OPTIONAL MATCH (note)-[relationship]->() "
                "WHERE type(relationship) IN $managed_relationships "
                "DELETE relationship",
                notes=rows,
                managed_relationships=[
                    "ASSERTS",
                    "DERIVED_FROM",
                    "LINKS_TO",
                    "MENTIONS",
                    "TAGGED_WITH",
                ],
            ).consume()
            tx.run(
                "UNWIND $notes AS row "
                "MATCH (note:Note {id: row.id}) "
                "UNWIND row.labels AS label_id "
                "MERGE (label:Label {id: label_id}) "
                "MERGE (note)-[:TAGGED_WITH]->(label)",
                notes=rows,
            ).consume()
            tx.run(
                "UNWIND $notes AS row "
                "MATCH (note:Note {id: row.id}) "
                "UNWIND row.sources AS source "
                "MERGE (source_node:Source {id: source.id}) "
                "SET source_node.locator = source.locator, "
                "source_node.content_hash = source.content_hash, "
                "source_node.occurred_on = source.occurred_on, "
                "source_node.session_id = source.session_id, "
                "source_node.segment_id = source.segment_id, "
                "source_node.event_start = source.event_start, "
                "source_node.event_end = source.event_end "
                "MERGE (note)-[:DERIVED_FROM]->(source_node)",
                notes=rows,
            ).consume()
            tx.run(
                "UNWIND $notes AS row "
                "MATCH (note:Note {id: row.id}) "
                "UNWIND row.links AS link_reference "
                "MATCH (linked:Note) "
                "WHERE (linked.space_id = row.space_id "
                "OR linked.space_id = 'shared' "
                "OR row.space_id = 'shared' "
                "OR (row.space_id = 'personal-fsirio' AND linked.space_id = 'work') "
                "OR (row.space_id = 'work' AND linked.space_id = 'personal-fsirio')) "
                "AND (linked.id = link_reference "
                "OR linked.title = link_reference "
                "OR linked.path = link_reference "
                "OR linked.pattern_key = link_reference) "
                "MERGE (note)-[:LINKS_TO]->(linked)",
                notes=rows,
            ).consume()
            tx.run(
                "UNWIND $notes AS row "
                "MATCH (note:Note {id: row.id}) "
                "UNWIND row.claims AS claim_data "
                "MERGE (claim:Claim {id: claim_data.id}) "
                "SET claim += claim_data.properties "
                "MERGE (note)-[:ASSERTS]->(claim)",
                notes=rows,
            ).consume()
            tx.run(
                "UNWIND $notes AS row "
                "UNWIND row.claims AS claim_data "
                "MATCH (claim:Claim {id: claim_data.id}) "
                "UNWIND claim_data.evidence AS evidence "
                "MERGE (source:Source {id: evidence.source_id}) "
                "ON CREATE SET source.locator = evidence.locator, "
                "source.content_hash = evidence.content_hash, "
                "source.session_id = evidence.session_id, "
                "source.segment_id = evidence.segment_id, "
                "source.event_start = evidence.event_start, "
                "source.event_end = evidence.event_end "
                "MERGE (claim)-[:SUPPORTED_BY]->(source)",
                notes=rows,
            ).consume()
            tx.run(
                "MATCH (claim:Claim)-[relationship]-() "
                "WHERE claim.claim_key IN $claim_keys "
                "AND type(relationship) = 'CONTRADICTS' "
                "WITH DISTINCT relationship "
                "DELETE relationship",
                claim_keys=claim_keys,
            ).consume()
            tx.run(
                "MATCH (claim:Claim) "
                "WHERE claim.claim_key IN $claim_keys "
                "WITH claim.claim_key AS claim_key, collect(claim) AS claims "
                "UNWIND claims AS claim "
                "UNWIND claims AS other "
                "WITH claim, other "
                "WHERE claim.id < other.id AND claim.polarity <> other.polarity "
                "MERGE (claim)-[:CONTRADICTS]->(other)",
                claim_keys=claim_keys,
            ).consume()
            tx.run(
                "UNWIND $notes AS row "
                "MATCH (workflow:Note {id: row.id}) "
                "UNWIND row.workflow_step_claim_ids AS claim_id "
                "MATCH (claim:Claim {id: claim_id}) "
                "MERGE (claim)-[:JUSTIFIES_STEP]->(workflow)",
                notes=rows,
            ).consume()

        with self._driver.session() as session:
            if hasattr(session, "execute_write"):
                session.execute_write(_work)
            else:
                _work(session)

    def delete_note(self, note_id: str) -> None:
        """Delete one projected note and its incident relationships."""

        def _work(tx: Any) -> None:
            tx.run(
                "MATCH (note:Note {id: $note_id}) DETACH DELETE note",
                note_id=note_id,
            ).consume()

        with self._driver.session() as session:
            if hasattr(session, "execute_write"):
                session.execute_write(_work)
            else:
                _work(session)

    def rebuild(self, notes: Iterable[VaultNote]) -> None:
        """Replace the graph projection from canonical notes."""
        with self._driver.session() as session:
            session.run("MATCH (node) DETACH DELETE node").consume()
        self.ensure_schema()
        note_list = list(notes)
        for offset in range(0, len(note_list), 100):
            self.upsert_notes(
                [(note, None) for note in note_list[offset : offset + 100]]
            )

    def search_fulltext(
        self,
        query: str,
        space_id: str | None = None,
        limit: int = 10,
        allowed_spaces: list[str] | None = None,
    ) -> list[SearchResult]:
        """Search canonical note text through Neo4j full-text indexing."""
        safe_query = _escape_lucene_query(query)
        if not safe_query:
            return []
        if allowed_spaces is None and space_id is not None:
            allowed_spaces = [space_id]
        records = self._run_search(
            (
                "CALL db.index.fulltext.queryNodes('note_search_v2', $search_query) "
                "YIELD node, score "
                "WHERE node.superseded_by IS NULL "
                "AND coalesce(node.recommendation_state, 'active') <> 'quarantined' "
                "AND ($allowed_spaces IS NULL OR node.space_id IN $allowed_spaces) "
                "WITH node, score "
                "ORDER BY score DESC "
                "LIMIT $limit "
                f"RETURN {_SEARCH_NODE_PROJECTION} AS node, score, "
                "[(node)-[:DERIVED_FROM]->(source:Source) | source] AS sources, "
                "COUNT { (node)-[:LINKS_TO|TAGGED_WITH]->() } AS graph_score"
            ),
            search_query=safe_query,
            allowed_spaces=allowed_spaces,
            limit=limit,
        )
        return [_result_from_record(record, lexical=True) for record in records]

    def search_vector(
        self,
        embedding: list[float],
        space_id: str | None = None,
        limit: int = 10,
        allowed_spaces: list[str] | None = None,
    ) -> list[SearchResult]:
        """Search canonical note embeddings through Neo4j vector indexing."""
        if allowed_spaces is None and space_id is not None:
            allowed_spaces = [space_id]
        records = self._run_search(
            (
                "CALL db.index.vector.queryNodes('note_embedding', $limit, $embedding) "
                "YIELD node, score "
                "WHERE node.superseded_by IS NULL "
                "AND coalesce(node.recommendation_state, 'active') <> 'quarantined' "
                "AND ($allowed_spaces IS NULL OR node.space_id IN $allowed_spaces) "
                f"RETURN {_SEARCH_NODE_PROJECTION} AS node, score, "
                "[(node)-[:DERIVED_FROM]->(source:Source) | source] AS sources, "
                "COUNT { (node)-[:LINKS_TO|TAGGED_WITH]->() } AS graph_score "
                "ORDER BY score DESC"
            ),
            embedding=embedding,
            allowed_spaces=allowed_spaces,
            limit=limit,
        )
        return [_result_from_record(record, semantic=True) for record in records]

    def get(self, note_id: str) -> SearchResult | None:
        """Return one projected note by its canonical identifier."""
        records = self._run_search(
            "MATCH (node:Note {id: $note_id}) "
            f"RETURN {_SEARCH_NODE_PROJECTION} AS node, 1.0 AS score, "
            "[(node)-[:DERIVED_FROM]->(source:Source) | source] AS sources",
            note_id=note_id,
        )
        return _result_from_record(records[0]) if records else None

    def get_project_graph(
        self,
        focus_id: str | None = None,
        allowed_spaces: list[str] | None = None,
        limit: int = 120,
    ) -> dict[str, Any]:
        """Return real project/repository relationships from Neo4j."""
        bounded_limit = max(1, min(limit, 250))
        target_types = [
            "project",
            "repository",
            "decision",
            "incident",
            "pattern",
            "workflow",
        ]
        statement = (
            "MATCH (center:Note) "
            "WHERE center.superseded_by IS NULL "
            "AND coalesce(center.recommendation_state, 'active') <> 'quarantined' "
            "AND ($allowed_spaces IS NULL OR center.space_id IN $allowed_spaces) "
            "AND (($focus_id IS NOT NULL AND center.id = $focus_id) "
            "OR ($focus_id IS NULL AND center.note_type IN ['project', 'repository'])) "
            "WITH center LIMIT 25 "
            "OPTIONAL MATCH (center)-[rel:LINKS_TO]-(neighbor:Note) "
            "WHERE neighbor.superseded_by IS NULL "
            "AND coalesce(neighbor.recommendation_state, 'active') <> 'quarantined' "
            "AND neighbor.note_type IN $target_types "
            "AND ($allowed_spaces IS NULL OR neighbor.space_id IN $allowed_spaces) "
            f"RETURN center {_GRAPH_NODE_FIELDS} AS center, type(rel) AS rel_type, "
            f"neighbor {_GRAPH_NODE_FIELDS} AS neighbor "
            "LIMIT $limit"
        )
        rows = self._run_search(
            statement,
            focus_id=focus_id,
            allowed_spaces=allowed_spaces,
            target_types=target_types,
            limit=bounded_limit,
        )
        nodes: dict[str, dict[str, Any]] = {}
        edges: dict[tuple[str, str, str], dict[str, Any]] = {}
        for row in rows:
            center = dict(row["center"]) if row.get("center") else None
            if center is not None:
                cid = str(center["id"])
                nodes.setdefault(
                    cid,
                    {
                        "id": cid,
                        "title": str(center.get("title", cid)),
                        "type": str(center.get("note_type", "project")),
                        "space_id": str(center.get("space_id", "")),
                        "state": str(center.get("recommendation_state", "active")),
                        "confidence": float(center.get("confidence", 0.0)),
                    },
                )
            neighbor = dict(row["neighbor"]) if row.get("neighbor") else None
            rel_type = str(row.get("rel_type") or "LINKS_TO")
            if center is not None and neighbor is not None:
                nid = str(neighbor["id"])
                nodes.setdefault(
                    nid,
                    {
                        "id": nid,
                        "title": str(neighbor.get("title", nid)),
                        "type": str(neighbor.get("note_type", "task")),
                        "space_id": str(neighbor.get("space_id", "")),
                        "state": str(neighbor.get("recommendation_state", "active")),
                        "confidence": float(neighbor.get("confidence", 0.0)),
                    },
                )
                edge_key = (str(center["id"]), nid, rel_type)
                edges[edge_key] = {
                    "source": str(center["id"]),
                    "target": nid,
                    "relation": rel_type,
                }
        return {"nodes": list(nodes.values()), "edges": list(edges.values())}

    def get_topic_graph(
        self,
        topic_label: str | None = None,
        focus_id: str | None = None,
        allowed_spaces: list[str] | None = None,
        limit: int = 80,
    ) -> dict[str, Any]:
        """Return a dense connected graph using real Neo4j relations and labels."""
        edge_limit = max(10, min(limit, 160))
        topic_rows = self._run_search(
            "MATCH (n:Note)-[:TAGGED_WITH]->(l:Label) "
            "WHERE n.superseded_by IS NULL "
            "AND coalesce(n.recommendation_state, 'active') <> 'quarantined' "
            "AND ($allowed_spaces IS NULL OR n.space_id IN $allowed_spaces) "
            "RETURN l.id AS label, count(DISTINCT n) AS count "
            "ORDER BY count DESC LIMIT 25",
            allowed_spaces=allowed_spaces,
        )
        available_topics = [
            {"label": str(row["label"]), "count": int(row["count"])}
            for row in topic_rows
        ]
        active_label = topic_label or (
            available_topics[0]["label"] if available_topics and not focus_id else None
        )

        if focus_id:
            node_rows = self._run_search(
                "MATCH (center:Note {id: $focus_id}) "
                "WHERE center.superseded_by IS NULL "
                "AND ($allowed_spaces IS NULL OR center.space_id IN $allowed_spaces) "
                "OPTIONAL MATCH (center)-[:TAGGED_WITH]->(l:Label)"
                "<-[:TAGGED_WITH]-(peer:Note) "
                "WHERE peer.id <> center.id "
                "AND peer.superseded_by IS NULL "
                "AND coalesce(peer.recommendation_state, 'active') <> 'quarantined' "
                "AND ($allowed_spaces IS NULL OR peer.space_id IN $allowed_spaces) "
                "AND NOT toLower(peer.title) STARTS WITH 'antigravity session ' "
                "WITH center, peer, count(DISTINCT l) AS shared "
                "ORDER BY shared DESC, coalesce(peer.confidence, 0.0) DESC "
                "WITH center, collect(peer)[0..30] AS peers "
                "UNWIND ([center] + peers) AS n "
                f"RETURN DISTINCT n {_GRAPH_NODE_FIELDS} AS n",
                focus_id=focus_id,
                allowed_spaces=allowed_spaces,
            )
        elif active_label:
            node_rows = self._run_search(
                "MATCH (n:Note)-[:TAGGED_WITH]->(:Label {id: $active_label}) "
                "WHERE n.superseded_by IS NULL "
                "AND coalesce(n.recommendation_state, 'active') <> 'quarantined' "
                "AND ($allowed_spaces IS NULL OR n.space_id IN $allowed_spaces) "
                "AND NOT toLower(n.title) STARTS WITH 'antigravity session ' "
                f"RETURN n {_GRAPH_NODE_FIELDS} AS n "
                "ORDER BY CASE WHEN n.recommendation_state = 'active' "
                "THEN 0 ELSE 1 END, "
                "CASE WHEN n.note_type IN "
                "['decision','incident','pattern','workflow','project','repository'] "
                "THEN 0 ELSE 1 END, "
                "coalesce(n.confidence, 0.0) DESC "
                "LIMIT 32",
                active_label=active_label,
                allowed_spaces=allowed_spaces,
            )
        else:
            node_rows = []

        nodes: dict[str, dict[str, Any]] = {}
        for row in node_rows:
            raw = row.get("n")
            if not raw:
                continue
            node = dict(raw)
            nid = str(node["id"])
            nodes[nid] = {
                "id": nid,
                "title": str(node.get("title", nid)),
                "type": str(node.get("note_type", "task")),
                "space_id": str(node.get("space_id", "")),
                "state": str(node.get("recommendation_state", "active")),
                "confidence": round(float(node.get("confidence", 0.0)), 2),
                "degree": 0,
            }

        node_ids = list(nodes)
        edges: list[dict[str, Any]] = []
        seen_edges: set[tuple[str, str, str]] = set()

        def _add_edge(
            src: str, dst: str, rel: str, label: str = "", weight: int = 1
        ) -> None:
            if src == dst or src not in nodes or dst not in nodes:
                return
            key = (min(src, dst), max(src, dst), rel)
            if key in seen_edges:
                return
            seen_edges.add(key)
            edges.append(
                {
                    "source": src,
                    "target": dst,
                    "relation": rel,
                    "label": label,
                    "weight": weight,
                }
            )
            nodes[src]["degree"] += 1
            nodes[dst]["degree"] += 1

        if node_ids:
            for row in self._run_search(
                "MATCH (a:Note)-[:LINKS_TO]-(b:Note) "
                "WHERE a.id IN $ids AND b.id IN $ids AND a.id < b.id "
                "RETURN a.id AS src, b.id AS dst",
                ids=node_ids,
            ):
                _add_edge(str(row["src"]), str(row["dst"]), "LINKS_TO", "links", 3)

            for row in self._run_search(
                "MATCH (a:Note)-[:ASSERTS]->(:Claim)-[:JUSTIFIES_STEP]->(b:Note) "
                "WHERE a.id IN $ids AND b.id IN $ids AND a.id <> b.id "
                "RETURN DISTINCT a.id AS src, b.id AS dst",
                ids=node_ids,
            ):
                _add_edge(
                    str(row["src"]),
                    str(row["dst"]),
                    "JUSTIFIES_WORKFLOW",
                    "justifies",
                    3,
                )

            for row in self._run_search(
                "MATCH (a:Note)-[:ASSERTS]->(:Claim)-[:CONTRADICTS]-"
                "(:Claim)<-[:ASSERTS]-(b:Note) "
                "WHERE a.id IN $ids AND b.id IN $ids AND a.id < b.id "
                "RETURN DISTINCT a.id AS src, b.id AS dst",
                ids=node_ids,
            ):
                _add_edge(
                    str(row["src"]), str(row["dst"]), "CONTRADICTS", "contradicts", 3
                )

            for row in self._run_search(
                "MATCH (a:Note)-[:TAGGED_WITH]->(l:Label)<-[:TAGGED_WITH]-(b:Note) "
                "WHERE a.id IN $ids AND b.id IN $ids AND a.id < b.id "
                "AND ($active_label IS NULL OR l.id <> $active_label) "
                "WITH a.id AS src, b.id AS dst, collect(DISTINCT l.id) AS shared "
                "WHERE size(shared) >= 1 "
                "RETURN src, dst, shared[0] AS top_label, size(shared) AS weight "
                "ORDER BY weight DESC LIMIT $edge_limit",
                ids=node_ids,
                active_label=active_label,
                edge_limit=edge_limit,
            ):
                _add_edge(
                    str(row["src"]),
                    str(row["dst"]),
                    "SHARED_LABEL",
                    str(row["top_label"]),
                    int(row["weight"]),
                )

        return {
            "active_label": active_label,
            "available_topics": available_topics,
            "nodes": list(nodes.values()),
            "edges": edges,
        }

    def find_and_prune_orphans(
        self,
        valid_note_ids: set[str],
        *,
        dry_run: bool = True,
    ) -> dict[str, Any]:
        """Find or delete Neo4j Note nodes no longer present in the Vault."""
        valid_list = sorted(valid_note_ids)
        rows = self._run_search(
            "MATCH (n:Note) WHERE NOT n.id IN $valid_ids "
            "RETURN n.id AS id, n.title AS title, n.space_id AS space_id",
            valid_ids=valid_list,
        )
        orphan_ids = [str(row["id"]) for row in rows if row.get("id")]
        deleted = 0
        if not dry_run and orphan_ids:

            def _work(tx: Any) -> None:
                tx.run(
                    "MATCH (n:Note) WHERE n.id IN $orphan_ids DETACH DELETE n",
                    orphan_ids=orphan_ids,
                ).consume()

            with self._driver.session() as session:
                if hasattr(session, "execute_write"):
                    session.execute_write(_work)
                else:
                    _work(session)
            deleted = len(orphan_ids)
        return {
            "dry_run": dry_run,
            "orphan_count": len(orphan_ids),
            "deleted_count": deleted,
            "samples": [
                {
                    "id": str(row["id"]),
                    "title": str(row.get("title", ""))[:65],
                    "space_id": str(row.get("space_id", "")),
                }
                for row in rows[:15]
            ],
        }

    def _run_search(self, statement: str, **parameters: Any) -> list[dict[str, Any]]:
        """Run a read transaction and return serializable record dictionaries."""
        with self._driver.session() as session:
            result = session.run(statement, **parameters)
            return [record.data() for record in result]


def _note_row(
    note: VaultNote,
    embedding: list[float] | None,
) -> dict[str, Any]:
    """Serialize one note for a parameterized Neo4j batch upsert."""
    labels = sorted(set(note.metadata.labels + note.metadata.manual_labels))
    properties: dict[str, Any] = {
        "schema_version": note.metadata.schema_version,
        "id": str(note.metadata.id),
        "title": note.metadata.title,
        "note_type": note.metadata.type,
        "space_id": note.metadata.space_id,
        "owner": note.metadata.owner,
        "path": note.path,
        "content": note.content,
        "confidence": note.metadata.confidence,
        "usage_count": note.metadata.usage_count,
        "success_count": note.metadata.success_count,
        "last_feedback_at": (
            note.metadata.last_feedback_at.isoformat()
            if note.metadata.last_feedback_at
            else None
        ),
        "last_feedback_notes": note.metadata.last_feedback_notes,
        "updated_at": note.metadata.updated_at.isoformat(),
        "labels": labels,
        "label_text": " ".join(labels),
        "evidence_status": note.metadata.evidence_status,
        "superseded_by": note.metadata.superseded_by,
        "recommendation_state": note.metadata.recommendation_state,
        "prompt_version": note.metadata.prompt_version,
        "model_version": note.metadata.model_version,
        "extraction_status": note.metadata.extraction_status,
        "embedding_model": note.metadata.embedding_model,
        "knowledge_level": note.metadata.knowledge_level,
        "pattern_key": note.metadata.pattern_key,
        "scope_json": note.metadata.scope.model_dump_json(),
        "claims_json": json.dumps(
            [claim.model_dump(mode="json") for claim in note.metadata.claims],
            sort_keys=True,
        ),
        "actions_json": json.dumps(
            [action.model_dump(mode="json") for action in note.metadata.actions],
            sort_keys=True,
        ),
    }
    if embedding is not None:
        properties["embedding"] = embedding
    claims = [
        {
            "id": claim.id,
            "properties": {
                "text": claim.text,
                "claim_key": claim.claim_key,
                "polarity": claim.polarity,
                "claim_type": claim.claim_type,
                "confidence": claim.confidence,
            },
            "evidence": [
                {
                    "source_id": evidence.source_id,
                    "locator": evidence.source_id,
                    "content_hash": evidence.fragment_hash,
                    "session_id": evidence.session_id,
                    "segment_id": evidence.segment_id,
                    "event_start": evidence.event_start,
                    "event_end": evidence.event_end,
                }
                for evidence in claim.evidence
            ],
        }
        for claim in note.metadata.claims
    ]
    return {
        "id": str(note.metadata.id),
        "note_type": note.metadata.type,
        "properties": properties,
        "labels": labels,
        "sources": [
            reference.model_dump(mode="json") for reference in note.metadata.source_refs
        ],
        "links": extract_links(note),
        "space_id": note.metadata.space_id,
        "claims": claims,
        "workflow_step_claim_ids": [
            claim_id
            for step in note.metadata.workflow_steps
            for claim_id in step.get("evidence_claim_ids", [])
        ],
    }


def _result_from_record(
    record: dict[str, Any],
    lexical: bool = False,
    semantic: bool = False,
) -> SearchResult:
    """Convert a Neo4j result into the common grounded search model."""
    node = dict(record["node"])
    content = str(node.get("content", ""))
    try:
        claims = [
            Claim.model_validate(item)
            for item in json.loads(str(node.get("claims_json", "[]")))
        ]
    except (TypeError, ValueError, json.JSONDecodeError):
        claims = []
    try:
        actions = [
            ActionSignature.model_validate(item)
            for item in json.loads(str(node.get("actions_json", "[]")))
        ]
    except (TypeError, ValueError, json.JSONDecodeError):
        actions = []
    try:
        scope = KnowledgeScope.model_validate(
            json.loads(str(node.get("scope_json", "{}")))
        )
    except (TypeError, ValueError, json.JSONDecodeError):
        scope = KnowledgeScope()
    score = float(record["score"])
    return SearchResult(
        note_id=str(node["id"]),
        title=str(node.get("title", "")),
        note_type=str(node.get("note_type", "task")),
        space_id=str(node.get("space_id", "")),
        path=str(node.get("path", "")),
        score=score,
        excerpt=content[:500],
        source_refs=[
            SourceReference.model_validate(dict(source))
            for source in record.get("sources", [])
            if source is not None
        ],
        labels=[str(value) for value in node.get("labels", [])],
        evidence_status=cast(
            EvidenceStatus, str(node.get("evidence_status", "unknown"))
        ),
        recommendation_state=cast(
            RecommendationState, str(node.get("recommendation_state", "active"))
        ),
        confidence=float(node.get("confidence", 0.0)),
        recommendation_level=(
            "auto_apply"
            if str(node.get("note_type", "task")) == "workflow"
            and float(node.get("confidence", 0.0)) >= 0.80
            else (
                "confirm" if str(node.get("note_type", "task")) == "workflow" else None
            )
        ),
        lexical_score=score if lexical else 0.0,
        semantic_score=score if semantic else 0.0,
        graph_score=float(record.get("graph_score", 0.0)),
        claims=claims,
        actions=actions,
        knowledge_level=cast(
            KnowledgeLevel, str(node.get("knowledge_level", "example"))
        ),
        pattern_key=str(node.get("pattern_key", "")),
        scope=scope,
    )
