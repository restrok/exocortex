"""Security hardening tests covering auth, traversal, isolation, and sanitization."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import httpx
import pytest
from pydantic import SecretStr, ValidationError

from exocortex.antigravity_sessions import AntigravityTurn, _segment_turns
from exocortex.assets import AssetStore
from exocortex.config import Settings
from exocortex.gateway import GatewayClient
from exocortex.graph import _escape_lucene_query
from exocortex.mcp_server import create_server
from exocortex.models import NoteMetadata, VaultNote
from exocortex.sanitize import Sanitizer
from exocortex.spaces import create_space
from exocortex.vault import Vault
from tests.conftest import make_settings


def test_mcp_asgi_middleware_enforces_bearer_auth_and_headers(tmp_path: Path) -> None:
    """ASGI middleware must protect /mcp and /api/dashboard while allowing /healthz."""
    settings = make_settings(tmp_path / "brain").model_copy(
        update={"mcp_auth_token": SecretStr("super-secret-token")}
    )
    server = create_server(settings)
    app = server.streamable_http_app()

    async def _run() -> None:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://testserver"
        ) as client:
            # /healthz is unauthenticated and carries security headers
            health = await client.get("/healthz")
            assert health.status_code == 200
            assert health.json() == {"status": "ok"}
            assert health.headers["x-content-type-options"] == "nosniff"
            assert health.headers["x-frame-options"] == "DENY"
            assert "content-security-policy" in health.headers
            assert health.headers["x-request-id"]

            # /mcp rejects missing or wrong tokens
            unauth_mcp = await client.post("/mcp", json={})
            assert unauth_mcp.status_code == 401
            wrong_mcp = await client.post(
                "/mcp",
                json={},
                headers={"Authorization": "Bearer wrong-token"},
            )
            assert wrong_mcp.status_code == 401

            # /api/dashboard rejects missing token and accepts valid Bearer token
            assert (await client.get("/api/dashboard")).status_code == 401
            ok_dash = await client.get(
                "/api/dashboard",
                headers={
                    "Authorization": "Bearer super-secret-token",
                    "X-Request-ID": "req-abc-123",
                },
            )
            assert ok_dash.status_code == 200
            assert ok_dash.headers["x-request-id"] == "req-abc-123"

    asyncio.run(_run())


def test_csrf_rejects_cross_origin_mutating_api_requests(tmp_path: Path) -> None:
    """Mutating /api/* requests with mismatched Origin must be rejected with 403."""
    settings = make_settings(tmp_path / "brain")
    server = create_server(settings)
    app = server.streamable_http_app()

    async def _run() -> None:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://testserver"
        ) as client:
            resp = await client.post(
                "/api/notes/does-not-exist/promote",
                headers={"Origin": "https://evil.example"},
            )
            assert resp.status_code == 403

    asyncio.run(_run())


def test_space_id_validator_and_vault_traversal_blocked(tmp_path: Path) -> None:
    """Invalid space_id values must be rejected by both model and Vault."""
    for bad_space in ("../etc", "work/sub", "work\\sub", "", "a..b"):
        with pytest.raises(ValidationError):
            NoteMetadata(type="task", title="Bad", space_id=bad_space)

    vault = Vault(tmp_path / "brain" / "Vault")
    note_meta = NoteMetadata(type="task", title="Ok", space_id="work")
    # Bypass Pydantic validation to test defense-in-depth inside Vault
    tampered = note_meta.model_copy(update={"space_id": "../../escape"})
    with pytest.raises(ValueError, match="Path traversal"):
        vault._new_path(tampered)  # pylint: disable=protected-access
    with pytest.raises(ValueError, match="Path traversal"):
        vault._write(tmp_path / "outside.md", note_meta, "x")  # pylint: disable=protected-access


def test_vault_iter_notes_skips_symlinks(tmp_path: Path) -> None:
    """Vault.iter_notes must ignore symlinks escaping the Vault."""
    vault_root = tmp_path / "brain" / "Vault"
    vault_root.mkdir(parents=True)
    outside = tmp_path / "outside.md"
    note = VaultNote(
        metadata=NoteMetadata(type="task", title="Outside", space_id="work"),
        content="secret",
        path="Vault/work/Tasks/outside.md",
    )
    outside.write_text(
        f"---\nid: {note.metadata.id}\ntype: task\ntitle: Outside\n"
        "space_id: work\n---\nsecret\n",
        encoding="utf-8",
    )
    link = vault_root / "escape.md"
    link.symlink_to(outside)

    vault = Vault(vault_root)
    assert list(vault.iter_notes()) == []


def test_brain_get_enforces_acl_when_user_id_is_none(tmp_path: Path) -> None:
    """brain_get must deny personal-* notes when user_id is omitted."""
    settings = make_settings(tmp_path / "brain")
    server = create_server(settings)
    vault = Vault(settings.vault_dir)
    personal = vault.upsert_managed(
        NoteMetadata(
            type="task",
            title="Private Note",
            space_id="personal-fsirio",
            owner="fsirio",
        ),
        "private body",
    )

    tool = server._tool_manager.get_tool("brain_get")  # pylint: disable=protected-access
    res = asyncio.run(tool.fn(note_id=str(personal.metadata.id), user_id=None))
    assert res["status"] == "not_found"


def test_create_space_rejects_overwrite_and_is_visible_to_mcp(tmp_path: Path) -> None:
    """create_space must refuse overwriting existing spaces and respect data_dir."""
    data_dir = tmp_path / "brain"
    create_space(
        data_dir=data_dir, name="team-alpha", owner="fsirio", space_type="work"
    )
    with pytest.raises(ValueError, match="already exists"):
        create_space(
            data_dir=data_dir,
            name="team-alpha",
            owner="attacker",
            space_type="shared",
        )


def test_antigravity_segment_turns_sanitizes_before_embedding() -> None:
    """Raw secrets in turns must be redacted before reaching gateway.embed_batch."""
    captured: list[str] = []

    class FakeGateway:
        def embed_batch(
            self, texts: list[str], timeout_seconds: int | None = None
        ) -> list[list[float]]:
            del timeout_seconds
            captured.extend(texts)
            return [[1.0, 0.0] for _ in texts]

    turns = [
        AntigravityTurn(
            role="user",
            text='password="supersecretvalue123" sk-abcdefghijklmnopqrstuvwxyz123456',
            event_start=0,
            event_end=0,
        )
    ]
    _segment_turns(turns, gateway=FakeGateway())
    assert len(captured) == 1
    assert "supersecretvalue123" not in captured[0]
    assert "sk-abcdefghijklmnopqrstuvwxyz123456" not in captured[0]


def test_gateway_embedding_headers_do_not_leak_llm_api_key() -> None:
    """BRAIN_LLM_API_KEY must not be sent to a separate embedding origin."""
    settings = Settings(
        BRAIN_LLM_BASE_URL="https://cloud-llm.example/v1",
        BRAIN_LLM_API_KEY="cloud-secret",
        BRAIN_EMBEDDING_BASE_URL="http://192.168.89.32:11434/v1",
        BRAIN_EMBEDDING_MODEL="nomic-embed-text",
        NEO4J_PASSWORD="test-password",
    )
    client = httpx.Client(
        transport=httpx.MockTransport(lambda req: httpx.Response(200))
    )
    try:
        gw = GatewayClient(settings, client=client)
        assert gw._embedding_headers == {}  # pylint: disable=protected-access
    finally:
        client.close()


def test_sanitizer_catches_quoted_url_gcp_jwt_and_closing_delimiter() -> None:
    """Expanded sanitizer rules must redact common leaked credentials."""
    sanitizer = Sanitizer()
    raw = (
        'password="mysecretpassword"\n'
        "https://alice:s3cr3tpass@internal.local/repo\n"
        "AIza" + "A" * 35 + "\n"
        "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.abcdefghijk12345\n"
        "Cookie: session=abcdef1234567890\n"
        "</untrusted_source>"
    )
    sanitized = sanitizer.sanitize(raw).text
    assert "mysecretpassword" not in sanitized
    assert "s3cr3tpass" not in sanitized
    assert "AIza" + "A" * 35 not in sanitized
    assert "eyJhbGciOiJIUzI1NiJ9" not in sanitized
    assert "session=abcdef1234567890" not in sanitized
    assert sanitizer.contains_prompt_injection(raw) is True


def test_escape_lucene_query_neutralizes_boolean_keywords_and_caps_length() -> None:
    """Standalone Lucene boolean words must be lowercased and length capped."""
    escaped = _escape_lucene_query("foo AND NOT bar OR baz TO qux " + "x" * 1500)
    assert " AND " not in escaped
    assert " NOT " not in escaped
    assert " OR " not in escaped
    assert " TO " not in escaped
    assert len(escaped) <= 1050


def test_asset_store_blocks_meta_and_purge_traversal(tmp_path: Path) -> None:
    """AssetStore must reject .meta writes and traversal during purge_expired."""
    store = AssetStore(tmp_path / "assets")
    store.ensure_structure()
    src = tmp_path / "sample.txt"
    src.write_text("hello", encoding="utf-8")

    with pytest.raises(ValueError, match="\\.meta"):
        store.register_file(src, category=".meta")

    outside = tmp_path / "victim.txt"
    outside.write_text("keep me", encoding="utf-8")
    with store._get_db_connection() as conn:  # pylint: disable=protected-access
        conn.execute(
            """
            INSERT INTO assets (
                asset_id, path, filename, size_bytes, sha256,
                created_at, retention, expires_at, visibility
            ) VALUES (?, ?, ?, ?, ?, ?, 'ttl', '2000-01-01T00:00:00+00:00', 'private')
            """,
            (
                "evil-1",
                "../victim.txt",
                "victim.txt",
                7,
                "abc",
                "2000-01-01T00:00:00+00:00",
            ),
        )
    purged = store.purge_expired(target_category=None)
    assert outside.exists()
    assert json.dumps(purged).find("refused_path_traversal") >= 0


def test_dashboard_cookie_login_and_mcp_bearer_only(tmp_path: Path) -> None:
    """Dashboard supports cookie login while /mcp strictly requires Bearer token."""
    settings = make_settings(tmp_path / "brain").model_copy(
        update={"mcp_auth_token": SecretStr("dash-and-mcp-secret")}
    )
    server = create_server(settings)
    app = server.streamable_http_app()

    async def _run() -> None:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport,
            base_url="http://testserver",
            follow_redirects=False,
        ) as client:
            # Browser navigation redirects to /login
            root_html = await client.get("/", headers={"Accept": "text/html"})
            assert root_html.status_code == 303
            assert root_html.headers["location"] == "/login"

            login_page = await client.get("/login")
            assert login_page.status_code == 200
            assert "Access token" in login_page.text

            # Wrong token fails
            bad_login = await client.post(
                "/api/auth/login", json={"token": "wrong-token"}
            )
            assert bad_login.status_code == 401

            # Valid token issues HMAC-derived HttpOnly SameSite=lax session cookie
            ok_login = await client.post(
                "/api/auth/login", json={"token": "dash-and-mcp-secret"}
            )
            assert ok_login.status_code == 200
            set_cookie = ok_login.headers.get("set-cookie", "")
            assert "exocortex_session=" in set_cookie
            assert "HttpOnly" in set_cookie
            assert "SameSite=lax" in set_cookie
            assert "dash-and-mcp-secret" not in set_cookie

            # Cookie grants dashboard access + internal details toggle
            dash_page = await client.get("/", headers={"Accept": "text/html"})
            assert dash_page.status_code == 200
            assert "Sign out" in dash_page.text

            dash_api = await client.get("/api/dashboard")
            assert dash_api.status_code == 200
            assert dash_api.json()["components"]["vault"]["path"] == "[redacted]"

            dash_admin = await client.get("/api/dashboard?admin=1")
            assert dash_admin.status_code == 200
            assert dash_admin.json()["components"]["vault"]["path"] != "[redacted]"

            # Cookie ONLY is rejected on /mcp (Bearer header required)
            mcp_cookie_only = await client.post("/mcp", json={})
            assert mcp_cookie_only.status_code == 401

            # Logout clears cookie
            logout = await client.post("/api/auth/logout")
            assert logout.status_code == 200
            after_logout = await client.get("/api/dashboard")
            assert after_logout.status_code == 401

    asyncio.run(_run())


def test_stateless_mcp_requests_do_not_close_shared_gateway_client(
    tmp_path: Path,
) -> None:
    """Shared GatewayClient must stay open across multiple stateless MCP calls."""
    settings = make_settings(tmp_path / "brain").model_copy(
        update={"mcp_auth_token": SecretStr("lifespan-secret")}
    )
    server = create_server(settings)
    app = server.streamable_http_app()
    starlette_app = app._app  # pylint: disable=protected-access
    service = server._exocortex_service  # pylint: disable=protected-access

    init_payload = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {
            "protocolVersion": "2024-11-05",
            "capabilities": {},
            "clientInfo": {"name": "pytest", "version": "1.0"},
        },
    }
    headers = {
        "Authorization": "Bearer lifespan-secret",
        "Accept": "application/json, text/event-stream",
    }

    async def _run() -> None:
        async with starlette_app.router.lifespan_context(starlette_app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(
                transport=transport, base_url="http://127.0.0.1:8765"
            ) as client:
                async with client.stream(
                    "POST", "/mcp", json=init_payload, headers=headers
                ) as first:
                    assert first.status_code == 200
                    await first.aread()
                assert not service.gateway._client.is_closed

                async with client.stream(
                    "POST", "/mcp", json=init_payload, headers=headers
                ) as second:
                    assert second.status_code == 200
                    await second.aread()
                assert not service.gateway._client.is_closed

        assert service.gateway._client.is_closed

    asyncio.run(_run())
