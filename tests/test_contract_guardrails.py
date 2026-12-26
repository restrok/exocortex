"""Offline contract tests locking Exocortex non-negotiable guardrails."""

from __future__ import annotations

import json
import tomllib
from pathlib import Path

import httpx

from exocortex.config import Settings
from exocortex.gateway import GatewayClient
from exocortex.graph import _note_row
from exocortex.models import (
    NoteMetadata,
    SearchFeedback,
    SearchResult,
    VaultNote,
)
from exocortex.spaces import create_space

REPO_ROOT = Path(__file__).resolve().parent.parent


def test_note_metadata_locks_type_and_space_id() -> None:
    """NoteMetadata must keep 'type' and 'space_id' and never rename them."""
    fields = set(NoteMetadata.model_fields.keys())
    assert "type" in fields
    assert "space_id" in fields
    assert "kind" not in fields
    assert "space" not in fields


def test_search_contracts_lock_space_id() -> None:
    """SearchResult and SearchFeedback must preserve 'space_id' (not 'space')."""
    for model in (SearchResult, SearchFeedback):
        fields = set(model.model_fields.keys())
        assert "space_id" in fields
        assert "space" not in fields


def test_neo4j_note_row_serializes_space_id_and_note_type() -> None:
    """Neo4j projection rows must keep 'space_id' and 'note_type' without 'kind'."""
    note = VaultNote(
        metadata=NoteMetadata(
            type="pattern",
            title="Contract Pattern",
            space_id="work",
        ),
        content="Canonical content",
        path="Vault/work/Patterns/contract-pattern.md",
    )
    row = _note_row(note, embedding=None)
    assert row["space_id"] == "work"
    assert row["note_type"] == "pattern"
    assert row["properties"]["space_id"] == "work"
    assert row["properties"]["note_type"] == "pattern"
    assert "kind" not in row["properties"]
    assert "space" not in row["properties"]


def test_no_fastembed_or_external_rerankers() -> None:
    """Repository dependencies and source must not introduce fastembed or rerankers."""
    pyproject_data = tomllib.loads(
        (REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8")
    )
    deps = list(pyproject_data["project"]["dependencies"])
    for extra_deps in (
        pyproject_data["project"].get("optional-dependencies", {}).values()
    ):
        deps.extend(extra_deps)
    forbidden = (
        "fastembed",
        "sentence-transformers",
        "sentence_transformers",
        "flagembedding",
    )
    for dep in deps:
        dep_lower = dep.lower()
        assert not any(token in dep_lower for token in forbidden), (
            f"Forbidden dep: {dep}"
        )

    for py_file in (REPO_ROOT / "src" / "exocortex").glob("*.py"):
        text = py_file.read_text(encoding="utf-8").lower()
        for token in (
            "import fastembed",
            "from fastembed",
            "sentence_transformers",
            "flagembedding",
        ):
            assert token not in text, f"Forbidden import '{token}' in {py_file.name}"


def test_ollama_nomic_embed_text_endpoint_contract() -> None:
    """Gateway routes nomic-embed-text embeddings to configurable Ollama endpoint."""
    ollama_url = "http://192.168.89.32:11434/v1"
    settings = Settings(
        BRAIN_LLM_BASE_URL="http://llm.test/v1",
        BRAIN_EMBEDDING_BASE_URL=ollama_url,
        BRAIN_EMBEDDING_MODEL="nomic-embed-text",
        NEO4J_PASSWORD="test-password",
    )
    captured: list[tuple[str, dict[str, object]]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        captured.append((str(request.url), body))
        return httpx.Response(
            200,
            json={"data": [{"index": 0, "embedding": [0.1, 0.2, 0.3]}]},
        )

    client = httpx.Client(transport=httpx.MockTransport(handler))
    try:
        gateway = GatewayClient(settings, client=client)
        assert gateway._embedding_base_url == ollama_url  # pylint: disable=protected-access
        vectors = gateway.embed_batch(["hello exocortex"])
    finally:
        client.close()

    assert vectors == [[0.1, 0.2, 0.3]]
    assert len(captured) == 1
    assert captured[0][0] == f"{ollama_url}/embeddings"
    assert captured[0][1]["model"] == "nomic-embed-text"
    assert captured[0][1]["input"] == ["hello exocortex"]


def test_create_space_returns_canonical_space_id(tmp_path: Path) -> None:
    """create_space must expose canonical 'space_id' alongside legacy 'space'."""
    result = create_space(
        data_dir=tmp_path / "brain",
        name="work-platform",
        owner="alice",
        space_type="work",
    )
    assert result["space_id"] == "work-platform"
    assert result["space"] == "work-platform"
