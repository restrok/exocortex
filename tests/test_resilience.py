"""Tests for circuit breakers, retries, atomic writes, bisection, and ranking fixes."""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

import httpx
import pytest

from exocortex.config import Settings
from exocortex.gateway import GatewayClient
from exocortex.graph import Neo4jStore
from exocortex.models import NoteMetadata, SearchResult, VaultNote
from exocortex.resilience import CircuitBreaker, CircuitOpenError, atomic_write_text
from exocortex.service import (
    BrainService,
    _embedding_document,
    _fuse_results,
    _is_queryable_note,
    _quality_factor,
)
from exocortex.vault import Vault
from tests.conftest import make_settings


def test_circuit_breaker_lifecycle() -> None:
    """Breaker opens after threshold failures, blocks calls, and recovers."""
    breaker = CircuitBreaker("test", failure_threshold=2, recovery_timeout_seconds=0.05)
    assert breaker.allow_request() is True
    breaker.record_failure()
    assert breaker.snapshot()["state"] == "closed"
    breaker.record_failure()
    assert breaker.snapshot()["state"] == "open"
    assert breaker.allow_request() is False

    time.sleep(0.06)
    assert breaker.allow_request() is True
    assert breaker.snapshot()["state"] == "half_open"
    breaker.record_success()
    assert breaker.snapshot()["state"] == "closed"


def test_atomic_write_text_and_vault_delete(tmp_path: Path) -> None:
    """atomic_write_text writes cleanly and Vault.delete removes cache & file."""
    target = tmp_path / "nested" / "state.json"
    atomic_write_text(target, '{"ok": true}\n')
    assert target.read_text(encoding="utf-8") == '{"ok": true}\n'

    vault = Vault(tmp_path / "brain" / "Vault")
    note = vault.upsert_managed(
        NoteMetadata(type="task", title="To Delete", space_id="work"),
        "body",
    )
    note_id = str(note.metadata.id)
    assert vault.get(note_id) is not None
    assert vault.delete(note_id) is True
    assert vault.get(note_id) is None
    assert vault.delete(note_id) is False


def test_gateway_embed_retries_and_circuit_breaker_and_embedding_health() -> None:
    """embed_batch retries 503/ConnectError, opens breaker, and probes separately."""
    settings = Settings(
        BRAIN_LLM_BASE_URL="http://llm.test/v1",
        BRAIN_EMBEDDING_BASE_URL="http://192.168.89.32:11434/v1",
        BRAIN_EMBEDDING_MODEL="nomic-embed-text",
        BRAIN_GATEWAY_RETRY_ATTEMPTS=1,
        BRAIN_GATEWAY_RETRY_BACKOFF_SECONDS=0.0,
        NEO4J_PASSWORD="test-password",
    )
    attempts = {"embed": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/embeddings":
            attempts["embed"] += 1
            if attempts["embed"] == 1:
                raise httpx.ConnectError("temp down", request=request)
            return httpx.Response(
                200, json={"data": [{"index": 0, "embedding": [0.5, 0.5]}]}
            )
        if request.url.path == "/v1/models" and request.url.host == "llm.test":
            return httpx.Response(200, json={"data": []})
        if request.url.host == "192.168.89.32":
            return httpx.Response(503)
        return httpx.Response(404)

    client = httpx.Client(transport=httpx.MockTransport(handler))
    try:
        gw = GatewayClient(settings, client=client)
        assert gw.embed_batch(["retry me"]) == [[0.5, 0.5]]
        assert attempts["embed"] == 2

        # Separate embedding health detects failure even when LLM gateway is up
        assert gw.health() == {"data": []}
        with pytest.raises(httpx.HTTPStatusError):
            gw.embedding_health()
        # Drive embedding breaker open (3 consecutive failures)
        for _ in range(2):
            with pytest.raises(httpx.HTTPStatusError):
                gw.embedding_health()
        with pytest.raises(CircuitOpenError):
            gw.embedding_health()
    finally:
        client.close()


def test_neo4j_upsert_notes_uses_execute_write_and_delete(
    tmp_path: Path, monkeypatch
) -> None:
    """Neo4jStore must wrap upsert_notes and delete_note in execute_write."""
    events: list[str] = []

    class FakeResult:
        def consume(self) -> None:
            return None

    class FakeTx:
        def run(self, query: str, **params: Any) -> FakeResult:
            events.append(query.split()[0])
            return FakeResult()

    class FakeSession:
        def __enter__(self) -> FakeSession:
            return self

        def __exit__(self, *args: object) -> None:
            return None

        def execute_write(self, fn: Any) -> Any:
            events.append("execute_write")
            return fn(FakeTx())

    class FakeDriver:
        def session(self) -> FakeSession:
            return FakeSession()

        def close(self) -> None:
            return None

    monkeypatch.setattr(
        "exocortex.graph.GraphDatabase.driver",
        lambda *args, **kwargs: FakeDriver(),
    )
    store = Neo4jStore(make_settings(tmp_path / "brain"))
    note = VaultNote(
        metadata=NoteMetadata(type="pattern", title="Atomic", space_id="work"),
        content="body",
        path="Vault/work/Patterns/atomic.md",
    )
    with store:
        store.upsert_notes([(note, [0.1, 0.2])])
        store.delete_note(str(note.metadata.id))

    assert events.count("execute_write") == 2


def test_fuse_results_keeps_channel_scores_normalized() -> None:
    """BM25 lexical scores must never divide by semantic_max or exceed 1.0."""
    lex = [
        SearchResult(
            note_id="n1",
            title="Hit",
            note_type="pattern",
            space_id="work",
            path="Vault/work/Patterns/hit.md",
            score=12.5,
            excerpt="hit",
        )
    ]
    sem = [
        SearchResult(
            note_id="n1",
            title="Hit",
            note_type="pattern",
            space_id="work",
            path="Vault/work/Patterns/hit.md",
            score=0.82,
            excerpt="hit",
        )
    ]
    fused = _fuse_results(lex, sem, tokens={"hit"}, labels=set())
    assert len(fused) == 1
    assert 0.0 <= fused[0].lexical_score <= 1.0
    assert 0.0 <= fused[0].semantic_score <= 1.0
    assert fused[0].lexical_score == 1.0
    assert fused[0].semantic_score == 1.0


def test_quarantined_excluded_from_queryable_notes_while_factor_kept() -> None:
    """Quarantined notes are excluded from retrieval while keeping factor > 0."""
    note = VaultNote(
        metadata=NoteMetadata(
            type="task",
            title="Injected",
            space_id="work",
            recommendation_state="quarantined",
        ),
        content="evil",
        path="Vault/work/Tasks/injected.md",
    )
    assert _is_queryable_note(note) is False
    assert _quality_factor("quarantined") > 0


def test_embedding_document_capped_and_sync_bisects_failures(tmp_path: Path) -> None:
    """_embedding_document caps length at 6000 and sync isolates failing notes."""
    service = BrainService(make_settings(tmp_path / "brain"))
    notes = [
        VaultNote(
            metadata=NoteMetadata(type="task", title=f"Note {i}", space_id="work"),
            content="x" * 9000,
            path=f"Vault/work/Tasks/n{i}.md",
        )
        for i in range(3)
    ]
    assert len(_embedding_document(notes[0])) <= 6000

    class PartialFailGateway:
        def embed_batch(self, docs: list[str]) -> list[list[float]]:
            if any("Note 1" in doc for doc in docs):
                raise RuntimeError("bad input")
            return [[0.1, 0.2] for _ in docs]

        def close(self) -> None:
            return None

    service.gateway = PartialFailGateway()  # type: ignore[assignment]
    embeddings, failed_ids = service._embed_notes_with_bisection(notes)  # pylint: disable=protected-access
    assert len(embeddings) == 3
    assert embeddings[0] == [0.1, 0.2]
    assert embeddings[1] is None
    assert embeddings[2] == [0.1, 0.2]
    assert failed_ids == {str(notes[1].metadata.id)}
