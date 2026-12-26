"""Tests for Loop 4 MCP/CLI contracts, bounds, pagination, and request_id tracing."""

from __future__ import annotations

import asyncio
import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from typer.testing import CliRunner

from exocortex.cli import app
from exocortex.gateway import GatewayClient
from exocortex.logging_config import reset_request_id, set_request_id
from exocortex.mcp_server import create_server
from exocortex.models import NoteMetadata
from exocortex.service import BrainService
from exocortex.vault import Vault
from tests.conftest import make_settings

runner = CliRunner()


def test_assets_get_missing_emits_not_found_and_exits_one(tmp_path: Path) -> None:
    """assets get for a missing ID must emit valid ResponseEnvelope JSON and exit 1."""
    result = runner.invoke(
        app,
        ["assets", "get", "missing-id", "--root", str(tmp_path / "assets")],
    )
    assert result.exit_code == 1
    payload = json.loads(result.stdout)
    assert payload["status"] == "not_found"
    assert payload["method"] == "assets-get"


def test_python_module_cli_exposes_all_subcommands() -> None:
    """python -m exocortex.cli must expose assets and install-antigravity commands."""
    for args in (
        ["assets", "--help"],
        ["config", "install-antigravity", "--help"],
    ):
        proc = subprocess.run(
            [sys.executable, "-m", "exocortex.cli", *args],
            capture_output=True,
            text=True,
            check=False,
        )
        assert proc.returncode == 0, proc.stderr


def test_mcp_list_by_label_pagination_and_request_id(tmp_path: Path) -> None:
    """brain_list_by_label paginates cleanly and includes request_id in meta."""
    settings = make_settings(tmp_path / "brain")
    vault = Vault(settings.vault_dir)
    for i in range(3):
        vault.upsert_managed(
            NoteMetadata(
                type="pattern",
                title=f"Pattern {i}",
                space_id="work",
                labels=["technology:python"],
                recommendation_state="active",
            ),
            f"Summary {i}",
        )
    server = create_server(settings)
    tool = server._tool_manager.get_tool("brain_list_by_label")  # pylint: disable=protected-access

    token = set_request_id("req-page-1")
    try:
        page1 = asyncio.run(tool.fn(labels=["technology:python"], limit=2, offset=0))
        page2 = asyncio.run(tool.fn(labels=["technology:python"], limit=2, offset=2))
    finally:
        reset_request_id(token)

    assert page1["status"] == "ok"
    assert len(page1["data"]) == 2
    assert page1["meta"]["total_count"] == 3
    assert page1["meta"]["has_more"] is True
    assert page1["meta"]["next_offset"] == 2
    assert page1["meta"]["request_id"] == "req-page-1"

    assert len(page2["data"]) == 1
    assert page2["meta"]["has_more"] is False
    assert page2["meta"]["next_offset"] is None


def test_mcp_bounds_and_payload_caps(tmp_path: Path) -> None:
    """MCP tools reject out-of-range limits and oversized ingestion payloads."""
    server = create_server(make_settings(tmp_path / "brain"))
    search_tool = server._tool_manager.get_tool("brain_search")  # pylint: disable=protected-access
    ingest_tool = server._tool_manager.get_tool("brain_ingest_session")  # pylint: disable=protected-access
    remember_tool = server._tool_manager.get_tool("brain_remember")  # pylint: disable=protected-access

    with pytest.raises(ValueError, match="1 and 50"):
        asyncio.run(search_tool.fn(query="test", limit=999))

    with pytest.raises(ValueError, match="bytes limit"):
        asyncio.run(
            ingest_tool.fn(
                transcript_jsonl="x" * 2_000_001,
                conversation_id="conv-1",
            )
        )

    with pytest.raises(ValueError, match="characters limit"):
        asyncio.run(remember_tool.fn(content="y" * 200_001, title="Huge"))


def test_gateway_propagates_request_id_header(tmp_path: Path) -> None:
    """GatewayClient must forward active X-Request-ID header outbound."""
    seen: list[str | None] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.headers.get("x-request-id"))
        return httpx.Response(200, json={"data": []})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    try:
        gw = GatewayClient(make_settings(tmp_path / "brain"), client=client)
        token = set_request_id("trace-req-42")
        try:
            gw.health()
        finally:
            reset_request_id(token)
    finally:
        client.close()

    assert seen == ["trace-req-42"]


def test_neo4j_breaker_fast_fails_into_degraded_lexical_search(
    tmp_path: Path,
    monkeypatch,
) -> None:
    """Once the Neo4j breaker opens, _hybrid_search skips Neo4j calls cleanly."""
    service = BrainService(make_settings(tmp_path / "brain"))
    service.vault.upsert_managed(
        NoteMetadata(
            type="pattern",
            title="Resilient Pattern",
            space_id="work",
            recommendation_state="active",
            confidence=0.9,
        ),
        "Fallback lexical search works offline.",
    )
    calls = {"store": 0}

    class FailingStore:
        def search_fulltext(self, *args, **kwargs):
            calls["store"] += 1
            raise RuntimeError("neo4j down")

        def search_vector(self, *args, **kwargs):
            calls["store"] += 1
            raise RuntimeError("neo4j down")

        def close(self) -> None:
            return None

    monkeypatch.setattr(service, "_graph_store", lambda: FailingStore())
    for _ in range(3):
        service._hybrid_search("Resilient", "work", 5)  # pylint: disable=protected-access
    assert calls["store"] == 3
    assert service._neo4j_breaker.snapshot()["state"] == "open"  # pylint: disable=protected-access

    # Subsequent call must NOT hit Neo4j again while open
    results, degraded = service._hybrid_search("Resilient", "work", 5)  # pylint: disable=protected-access
    assert calls["store"] == 3
    assert degraded is True
    assert results


def test_cli_doctor_fails_when_embedding_gateway_unavailable(monkeypatch) -> None:
    """cli doctor exits 1 when embedding_gateway is unavailable."""

    class FakeService:
        def doctor(self):
            return SimpleNamespace(
                vault="ok",
                gateway="ok",
                embedding_gateway="unavailable",
                neo4j="ok",
                detail={"embedding_gateway": "ConnectError"},
            )

    monkeypatch.setattr("exocortex.cli._service", lambda: FakeService())
    result = runner.invoke(app, ["doctor"])
    assert result.exit_code == 1
    assert json.loads(result.stdout)["status"] == "degraded"
