"""Streamable HTTP MCP server for Codex Brain."""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import hmac
import re
import uuid
from collections.abc import AsyncIterator
from datetime import date
from http.cookies import SimpleCookie
from pathlib import Path
from typing import Any, cast
from urllib.parse import urlsplit

from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, RedirectResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from exocortex.config import Settings
from exocortex.dashboard import get_dashboard_data, render_dashboard_html
from exocortex.dashboard_ops import (
    archive_note,
    curate_vault,
    debug_hybrid_search,
    delete_note,
    edit_note_tags,
    get_knowledge_graph,
    get_note_detail,
    get_triage_queue,
    promote_note,
    reconcile_neo4j_orphans,
)
from exocortex.dashboard_ui import render_login_html
from exocortex.logging_config import (
    get_request_id,
    reset_request_id,
    set_request_id,
)
from exocortex.models import (
    AnswerMode,
    Claim,
    EvidenceSpan,
    ResponseEnvelope,
    VaultNote,
)
from exocortex.service import BrainService
from exocortex.spaces import (
    create_space as _create_space,
)
from exocortex.spaces import (
    list_spaces_for_user as _list_spaces_for_user,
)
from exocortex.spaces import (
    resolve_allowed_spaces as _resolve_allowed_spaces,
)
from exocortex.spaces import (
    resolve_remember_space as _resolve_remember_space,
)
from exocortex.telemetry import flush_telemetry

_SECURITY_HEADERS: dict[str, str] = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Content-Security-Policy": (
        "default-src 'self'; script-src 'self' 'unsafe-inline'; "
        "style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
        "object-src 'none'; base-uri 'none'; frame-ancestors 'none'"
    ),
}
_SAFE_REQUEST_ID_RE = re.compile(r"^[a-zA-Z0-9._-]{1,64}$")
_MUTATING_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
_MAX_TRANSCRIPT_BYTES = 2_000_000
_MAX_REMEMBER_CHARS = 200_000
_SESSION_COOKIE = "exocortex_session"
_SESSION_MAX_AGE = 30 * 24 * 3600
_PUBLIC_AUTH_PATHS = frozenset(
    {"/healthz", "/login", "/api/auth/login", "/api/auth/logout"}
)


def _with_request_id(envelope: ResponseEnvelope) -> dict[str, Any]:
    """Attach active request_id to ResponseEnvelope metadata when present."""
    req_id = get_request_id()
    if req_id:
        meta = dict(envelope.meta)
        meta.setdefault("request_id", req_id)
        envelope = envelope.model_copy(update={"meta": meta})
    return envelope.model_dump(mode="json")


def _configured_auth_token(settings: Settings) -> str:
    """Return the trimmed MCP auth token when configured, else empty string."""
    if settings.mcp_auth_token is None:
        return ""
    return settings.mcp_auth_token.get_secret_value().strip()


def _is_token_valid(auth_header: str, expected: str) -> bool:
    """Validate a Bearer authorization header in constant time."""
    if not expected:
        return True
    prefix = "bearer "
    if not auth_header.lower().startswith(prefix):
        return False
    provided = auth_header[len(prefix) :].strip()
    return hmac.compare_digest(provided.encode("utf-8"), expected.encode("utf-8"))


def _derive_session_value(expected: str) -> str:
    """Derive a domain-separated HMAC session cookie value from the auth token."""
    return hmac.new(
        expected.encode("utf-8"),
        b"exocortex-dashboard-session-v1",
        hashlib.sha256,
    ).hexdigest()


def _extract_cookie(cookie_header: str, name: str) -> str:
    """Safely extract one cookie value from a raw Cookie header."""
    if not cookie_header:
        return ""
    jar = SimpleCookie()
    try:
        jar.load(cookie_header)
    except Exception:  # pylint: disable=broad-except
        return ""
    morsel = jar.get(name)
    return morsel.value if morsel is not None else ""


def _is_cookie_valid(cookie_header: str, expected: str) -> bool:
    """Validate the dashboard session cookie in constant time."""
    if not expected:
        return False
    provided = _extract_cookie(cookie_header, _SESSION_COOKIE)
    if not provided:
        return False
    expected_cookie = _derive_session_value(expected)
    return hmac.compare_digest(
        provided.encode("utf-8"),
        expected_cookie.encode("utf-8"),
    )


def _is_dashboard_authorized(headers: dict[str, str], expected: str) -> bool:
    """Allow dashboard/API access via Bearer token or valid session cookie."""
    return _is_token_valid(headers.get("authorization", ""), expected) or (
        _is_cookie_valid(headers.get("cookie", ""), expected)
    )


def _check_request_auth(request: Request, settings: Settings) -> JSONResponse | None:
    """Return a 401 response when Bearer or session cookie authentication fails."""
    expected = _configured_auth_token(settings)
    if not expected:
        return None
    if _is_token_valid(request.headers.get("authorization", ""), expected):
        return None
    if _is_cookie_valid(request.headers.get("cookie", ""), expected):
        return None
    return JSONResponse(
        {"error": "Unauthorized"},
        status_code=401,
        headers=_SECURITY_HEADERS,
    )


def _is_same_origin(origin: str, host: str) -> bool:
    """Return whether a browser Origin header matches the request Host header."""
    if not origin:
        return True
    parsed = urlsplit(origin)
    if not parsed.netloc:
        return False
    return parsed.netloc.lower() == host.lower()


class _ExocortexASGIMiddleware:
    """Pure ASGI middleware enforcing auth, CSRF checks, headers, and request IDs."""

    def __init__(self, app: ASGIApp, settings: Settings) -> None:
        self._app = app
        self._settings = settings

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return

        headers = {
            k.decode("latin-1").lower(): v.decode("latin-1")
            for k, v in scope.get("headers", [])
        }
        incoming_id = headers.get("x-request-id", "").strip()
        req_id = (
            incoming_id if _SAFE_REQUEST_ID_RE.match(incoming_id) else uuid.uuid4().hex
        )
        token = set_request_id(req_id)

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                raw_headers = list(message.get("headers", []))
                existing_keys = {k.lower() for k, _ in raw_headers}
                for key, value in _SECURITY_HEADERS.items():
                    if key.lower().encode("latin-1") not in existing_keys:
                        raw_headers.append(
                            (key.lower().encode("latin-1"), value.encode("latin-1"))
                        )
                if b"x-request-id" not in existing_keys:
                    raw_headers.append((b"x-request-id", req_id.encode("latin-1")))
                message["headers"] = raw_headers
            await send(message)

        try:
            path = scope.get("path", "")
            method = scope.get("method", "GET").upper()
            if path not in _PUBLIC_AUTH_PATHS:
                expected = _configured_auth_token(self._settings)
                if expected:
                    is_mcp_path = path == "/mcp" or path.startswith("/mcp/")
                    if is_mcp_path:
                        if not _is_token_valid(
                            headers.get("authorization", ""), expected
                        ):
                            response = JSONResponse(
                                {"error": "Unauthorized"}, status_code=401
                            )
                            await response(scope, receive, send_with_headers)
                            return
                    elif not _is_dashboard_authorized(headers, expected):
                        if (
                            path in {"/", "/dashboard"}
                            and method == "GET"
                            and "text/html" in headers.get("accept", "").lower()
                        ):
                            redirect = RedirectResponse("/login", status_code=303)
                            await redirect(scope, receive, send_with_headers)
                            return
                        response = JSONResponse(
                            {"error": "Unauthorized"}, status_code=401
                        )
                        await response(scope, receive, send_with_headers)
                        return

            if path.startswith("/api/") and method in _MUTATING_METHODS:
                origin = headers.get("origin", "")
                host = headers.get("host", "")
                if origin and not _is_same_origin(origin, host):
                    response = JSONResponse(
                        {"error": "Cross-origin request rejected"},
                        status_code=403,
                    )
                    await response(scope, receive, send_with_headers)
                    return

            await self._app(scope, receive, send_with_headers)
        finally:
            reset_request_id(token)


class _ExocortexFastMCP(FastMCP):
    """FastMCP subclass wrapping Streamable HTTP with middleware and lifespan."""

    def __init__(
        self,
        *args: Any,
        exocortex_settings: Settings,
        exocortex_service: BrainService,
        **kwargs: Any,
    ) -> None:
        super().__init__(*args, **kwargs)
        self._exocortex_settings = exocortex_settings
        self._exocortex_service = exocortex_service

    def streamable_http_app(self) -> Starlette:
        app = super().streamable_http_app()
        orig_lifespan = app.router.lifespan_context
        service = self._exocortex_service

        @contextlib.asynccontextmanager
        async def _app_lifespan(starlette_app: Starlette) -> AsyncIterator[Any]:
            warmup_task: asyncio.Task[int] | None = None
            if hasattr(service, "vault") and hasattr(service.vault, "warm_index"):
                warmup_task = asyncio.create_task(
                    asyncio.to_thread(service.vault.warm_index)
                )
            try:
                async with orig_lifespan(starlette_app) as state:
                    yield state
            finally:
                if warmup_task is not None:
                    if not warmup_task.done():
                        warmup_task.cancel()
                    with contextlib.suppress(asyncio.CancelledError, Exception):
                        await warmup_task
                if hasattr(service, "close"):
                    service.close()
                flush_telemetry()

        app.router.lifespan_context = _app_lifespan
        return cast(
            Starlette,
            _ExocortexASGIMiddleware(app, self._exocortex_settings),
        )


def _display_note_with_claims(note: VaultNote) -> tuple[VaultNote, str]:
    """Expose source-backed derived claims without overstating extraction."""
    if note.metadata.claims:
        return note, "present"
    if not note.metadata.source_refs:
        return note, "not_extracted"

    statements = [
        line.strip()[2:]
        for line in note.content.splitlines()
        if line.strip().startswith("- ") and line.strip()[2:].strip()
    ][:20]
    if not statements:
        summary = " ".join(
            line.strip()
            for line in note.content.splitlines()
            if line.strip() and not line.strip().startswith("<!--")
        )
        if summary:
            statements = [summary[:500]]
    if not statements:
        return note, "not_extracted"

    source = note.metadata.source_refs[0]
    claims = [
        Claim(
            id=f"derived-{hashlib.sha256(statement.encode()).hexdigest()[:16]}",
            text=statement,
            claim_key=f"source_statement.{index}",
            claim_type="brain_derived",
            confidence=min(note.metadata.confidence, 0.6),
            evidence=[
                EvidenceSpan(
                    source_id=source.id,
                    fragment=statement,
                    fragment_hash=hashlib.sha256(statement.encode()).hexdigest(),
                    precision="source",
                )
            ],
        )
        for index, statement in enumerate(statements, 1)
    ]
    metadata = note.metadata.model_copy(update={"claims": claims})
    return note.model_copy(update={"metadata": metadata}), "derived_from_source"


def resolve_allowed_spaces(
    user_id: str | None,
    space_id: str | None = None,
    data_dir: Path | None = None,
) -> list[str]:
    """Resolve allowed knowledge spaces based on spaces configuration."""
    return _resolve_allowed_spaces(
        user_id=user_id, space_id=space_id, data_dir=data_dir
    )


def resolve_remember_space(
    user_id: str | None,
    space_id: str | None = None,
    default_space: str = "work",
    data_dir: Path | None = None,
) -> str:
    """Resolve the destination space for memory creation deterministically."""
    return _resolve_remember_space(
        user_id=user_id,
        space_id=space_id,
        default_space=default_space,
        data_dir=data_dir,
    )


def create_server(settings: Settings | None = None) -> FastMCP:
    """Build the local work MCP server exposing grounded brain operations."""
    settings = settings or Settings()
    service = BrainService(settings)

    mcp = _ExocortexFastMCP(
        name="Codex Work Brain",
        exocortex_settings=settings,
        exocortex_service=service,
        instructions=(
            "Use brain_recommend_workflow before executing a repeated task, "
            "then use brain_search for historical context. Deprioritized "
            "workflows are weakly relevant to the configured operational "
            "context and should not be selected automatically. Other "
            "workflows below 0.80 require user confirmation; workflows at "
            "or above 0.80 may be applied automatically. After confirmation "
            "or execution, "
            "report the outcome with brain_record_feedback. Cite returned "
            "note paths and evidence references. "
            "Use brain_remember only for durable knowledge and tell the user "
            "that it was stored in the local work Vault."
            " brain_search defaults to conservative answer mode: use direct "
            "evidence for claims and treat context_only results as context. "
            "Use answer_mode=exploration when broader related candidates are "
            "needed. Prefer pattern-level knowledge for generic questions and "
            "adapter/example knowledge only when the provider, runtime, region, "
            "or organization is explicit."
        ),
        host=settings.mcp_host,
        port=settings.mcp_port,
        streamable_http_path="/mcp",
        stateless_http=True,
    )

    @mcp.custom_route("/healthz", methods=["GET"])
    async def healthz(request: Request) -> JSONResponse:
        """Minimal unauthenticated liveness endpoint for container healthchecks."""
        del request
        return JSONResponse({"status": "ok"}, headers=_SECURITY_HEADERS)

    @mcp.custom_route("/login", methods=["GET"])
    async def login_page(request: Request) -> HTMLResponse | RedirectResponse:
        """Serve the dark-mode token login page for the operational console."""
        expected = _configured_auth_token(settings)
        if (
            not expected
            or _is_token_valid(request.headers.get("authorization", ""), expected)
            or _is_cookie_valid(request.headers.get("cookie", ""), expected)
        ):
            return RedirectResponse("/", status_code=303, headers=_SECURITY_HEADERS)
        return HTMLResponse(render_login_html(), headers=_SECURITY_HEADERS)

    @mcp.custom_route("/api/auth/login", methods=["POST"])
    async def api_auth_login(request: Request) -> JSONResponse:
        """Validate the access token and issue an HttpOnly dashboard session cookie."""
        expected = _configured_auth_token(settings)
        if not expected:
            return JSONResponse({"status": "ok"}, headers=_SECURITY_HEADERS)
        provided = ""
        content_type = request.headers.get("content-type", "").lower()
        if "application/json" in content_type:
            try:
                body = await request.json()
                if isinstance(body, dict):
                    provided = str(body.get("token", "")).strip()
            except ValueError:
                provided = ""
        else:
            form = await request.form()
            provided = str(form.get("token", "")).strip()

        if not provided or not hmac.compare_digest(
            provided.encode("utf-8"),
            expected.encode("utf-8"),
        ):
            return JSONResponse(
                {"error": "Invalid token"},
                status_code=401,
                headers=_SECURITY_HEADERS,
            )

        is_https = (
            request.url.scheme == "https"
            or request.headers.get("x-forwarded-proto", "").lower() == "https"
        )
        response = JSONResponse({"status": "ok"}, headers=_SECURITY_HEADERS)
        response.set_cookie(
            key=_SESSION_COOKIE,
            value=_derive_session_value(expected),
            max_age=_SESSION_MAX_AGE,
            path="/",
            httponly=True,
            samesite="lax",
            secure=is_https,
        )
        return response

    @mcp.custom_route("/api/auth/logout", methods=["POST"])
    async def api_auth_logout(request: Request) -> JSONResponse:
        """Clear the dashboard session cookie."""
        del request
        response = JSONResponse({"status": "ok"}, headers=_SECURITY_HEADERS)
        response.delete_cookie(key=_SESSION_COOKIE, path="/")
        return response

    @mcp.custom_route("/", methods=["GET"])
    async def dashboard_root(request: Request) -> HTMLResponse | JSONResponse:
        """Serve the ultra-lightweight dark-mode Exocortex dashboard."""
        auth_error = _check_request_auth(request, settings)
        if auth_error is not None:
            return auth_error
        html = await asyncio.to_thread(render_dashboard_html, service)
        return HTMLResponse(html, headers=_SECURITY_HEADERS)

    @mcp.custom_route("/dashboard", methods=["GET"])
    async def dashboard_view(request: Request) -> HTMLResponse | JSONResponse:
        """Serve the ultra-lightweight dark-mode Exocortex dashboard."""
        auth_error = _check_request_auth(request, settings)
        if auth_error is not None:
            return auth_error
        html = await asyncio.to_thread(render_dashboard_html, service)
        return HTMLResponse(html, headers=_SECURITY_HEADERS)

    def _allow_internal_details(request: Request) -> bool:
        if request.query_params.get("admin") != "1":
            return False
        expected = _configured_auth_token(settings)
        if expected:
            return _is_token_valid(
                request.headers.get("authorization", ""), expected
            ) or _is_cookie_valid(request.headers.get("cookie", ""), expected)
        client_host = request.client.host if request.client else ""
        return client_host in {"127.0.0.1", "::1", "testclient"}

    @mcp.custom_route("/api/dashboard", methods=["GET"])
    async def api_dashboard(request: Request) -> JSONResponse:
        """Return real-time metrics and recent activity for the dashboard."""
        auth_error = _check_request_auth(request, settings)
        if auth_error is not None:
            return auth_error
        include_internal = _allow_internal_details(request)
        if include_internal:
            data = await asyncio.to_thread(
                get_dashboard_data,
                service,
                include_internal=True,
            )
        else:
            data = await asyncio.to_thread(get_dashboard_data, service)
        return JSONResponse(data, headers=_SECURITY_HEADERS)

    @mcp.custom_route("/api/triage", methods=["GET"])
    async def api_triage(request: Request) -> JSONResponse:
        """Return filterable triage queue for lifecycle management."""
        auth_error = _check_request_auth(request, settings)
        if auth_error is not None:
            return auth_error
        state = request.query_params.get("state") or None
        search_q = request.query_params.get("q") or None
        try:
            limit = int(request.query_params.get("limit", "100"))
            offset = int(request.query_params.get("offset", "0"))
        except ValueError:
            return JSONResponse(
                {"error": "limit and offset must be integers"},
                status_code=400,
                headers=_SECURITY_HEADERS,
            )
        data = await asyncio.to_thread(
            get_triage_queue,
            service,
            state=state,
            q=search_q,
            limit=limit,
            offset=offset,
        )
        return JSONResponse(data, headers=_SECURITY_HEADERS)

    @mcp.custom_route("/api/notes/{note_id}", methods=["GET"])
    async def api_note_detail(request: Request) -> JSONResponse:
        """Return full readable note details for the console inspector."""
        auth_error = _check_request_auth(request, settings)
        if auth_error is not None:
            return auth_error
        note_id = request.path_params["note_id"]
        detail = await asyncio.to_thread(get_note_detail, service, note_id)
        if detail is None:
            return JSONResponse(
                {"error": "Not found"},
                status_code=404,
                headers=_SECURITY_HEADERS,
            )
        return JSONResponse(detail, headers=_SECURITY_HEADERS)

    @mcp.custom_route("/api/admin/curate", methods=["POST"])
    async def api_admin_curate(request: Request) -> JSONResponse:
        """Run autonomous Vault quality curation (dry-run by default)."""
        auth_error = _check_request_auth(request, settings)
        if auth_error is not None:
            return auth_error
        apply_changes = False
        with contextlib.suppress(Exception):
            body = await request.json()
            if isinstance(body, dict) and isinstance(body.get("apply"), bool):
                apply_changes = body["apply"]
        result = await asyncio.to_thread(curate_vault, service, apply=apply_changes)
        return JSONResponse(result, headers=_SECURITY_HEADERS)

    @mcp.custom_route("/api/admin/reconcile-orphans", methods=["POST"])
    async def api_admin_reconcile_orphans(request: Request) -> JSONResponse:
        """Find or prune Neo4j Note nodes absent from the canonical Vault."""
        auth_error = _check_request_auth(request, settings)
        if auth_error is not None:
            return auth_error
        dry_run = True
        with contextlib.suppress(Exception):
            body = await request.json()
            if isinstance(body, dict) and isinstance(body.get("dry_run"), bool):
                dry_run = body["dry_run"]
        result = await asyncio.to_thread(
            reconcile_neo4j_orphans, service, dry_run=dry_run
        )
        return JSONResponse(result, headers=_SECURITY_HEADERS)

    @mcp.custom_route("/api/notes/{note_id}/promote", methods=["POST"])
    async def api_note_promote(request: Request) -> JSONResponse:
        """Promote a quarantined/penalized note to active state."""
        auth_error = _check_request_auth(request, settings)
        if auth_error is not None:
            return auth_error
        note_id = request.path_params["note_id"]
        result = await asyncio.to_thread(promote_note, service, note_id)
        if result is None:
            return JSONResponse(
                {"error": "Not found"},
                status_code=404,
                headers=_SECURITY_HEADERS,
            )
        return JSONResponse(result, headers=_SECURITY_HEADERS)

    @mcp.custom_route("/api/notes/{note_id}/archive", methods=["POST"])
    async def api_note_archive(request: Request) -> JSONResponse:
        """Archive a note as superseded."""
        auth_error = _check_request_auth(request, settings)
        if auth_error is not None:
            return auth_error
        note_id = request.path_params["note_id"]
        reason = "archived-via-console"
        with contextlib.suppress(Exception):
            body = await request.json()
            if isinstance(body, dict) and isinstance(body.get("reason"), str):
                reason = body["reason"]
        result = await asyncio.to_thread(archive_note, service, note_id, reason)
        if result is None:
            return JSONResponse(
                {"error": "Not found"},
                status_code=404,
                headers=_SECURITY_HEADERS,
            )
        return JSONResponse(result, headers=_SECURITY_HEADERS)

    @mcp.custom_route("/api/notes/{note_id}", methods=["DELETE"])
    async def api_note_delete(request: Request) -> JSONResponse:
        """Delete a note from Vault and Neo4j projection."""
        auth_error = _check_request_auth(request, settings)
        if auth_error is not None:
            return auth_error
        note_id = request.path_params["note_id"]
        result = await asyncio.to_thread(delete_note, service, note_id)
        if result is None:
            return JSONResponse(
                {"error": "Not found"},
                status_code=404,
                headers=_SECURITY_HEADERS,
            )
        return JSONResponse(result, headers=_SECURITY_HEADERS)

    @mcp.custom_route("/api/notes/{note_id}/tags", methods=["PATCH"])
    async def api_note_tags(request: Request) -> JSONResponse:
        """Update canonical tags on a note."""
        auth_error = _check_request_auth(request, settings)
        if auth_error is not None:
            return auth_error
        note_id = request.path_params["note_id"]
        try:
            body = await request.json()
            tags = body.get("tags") if isinstance(body, dict) else None
        except Exception:
            tags = None
        if not isinstance(tags, list):
            return JSONResponse(
                {"error": "tags must be a list of strings"},
                status_code=400,
                headers=_SECURITY_HEADERS,
            )
        result = await asyncio.to_thread(edit_note_tags, service, note_id, tags)
        if result is None:
            return JSONResponse(
                {"error": "Not found"},
                status_code=404,
                headers=_SECURITY_HEADERS,
            )
        return JSONResponse(result, headers=_SECURITY_HEADERS)

    @mcp.custom_route("/api/debug/search", methods=["POST"])
    async def api_debug_search(request: Request) -> JSONResponse:
        """Run hybrid search debugger with inclusion/exclusion explanations."""
        auth_error = _check_request_auth(request, settings)
        if auth_error is not None:
            return auth_error
        try:
            body = await request.json()
        except Exception:
            return JSONResponse(
                {"error": "Invalid JSON body"},
                status_code=400,
                headers=_SECURITY_HEADERS,
            )
        query = body.get("query", "") if isinstance(body, dict) else ""
        if not isinstance(query, str) or not query.strip():
            return JSONResponse(
                {"error": "query is required"},
                status_code=400,
                headers=_SECURITY_HEADERS,
            )
        raw_mode = body.get("answer_mode", "conservative")
        mode: AnswerMode = (
            "exploration" if raw_mode == "exploration" else "conservative"
        )
        space_id = body.get("space_id") or None
        user_id = body.get("user_id") or None
        allowed = resolve_allowed_spaces(
            user_id,
            space_id=space_id,
            data_dir=settings.data_dir,
        )
        data = await asyncio.to_thread(
            debug_hybrid_search,
            service,
            query,
            space_id=space_id,
            allowed_spaces=allowed,
            answer_mode=mode,
        )
        return JSONResponse(data, headers=_SECURITY_HEADERS)

    @mcp.custom_route("/api/graph", methods=["GET"])
    async def api_graph(request: Request) -> JSONResponse:
        """Return real project/repository graph data."""
        auth_error = _check_request_auth(request, settings)
        if auth_error is not None:
            return auth_error
        focus_id = request.query_params.get("focus_id") or None
        topic_label = request.query_params.get("topic_label") or None
        space_id = request.query_params.get("space_id") or None
        try:
            limit = int(request.query_params.get("limit", "80"))
        except ValueError:
            limit = 80
        data = await asyncio.to_thread(
            get_knowledge_graph,
            service,
            topic_label=topic_label,
            focus_id=focus_id,
            space_id=space_id,
            limit=limit,
        )
        return JSONResponse(data, headers=_SECURITY_HEADERS)

    @mcp.tool(
        annotations=ToolAnnotations(
            readOnlyHint=True,
            idempotentHint=True,
            openWorldHint=False,
        )
    )
    async def brain_search(
        query: str,
        space_id: str | None = None,
        project_id: str | None = None,
        repository_id: str | None = None,
        limit: int = 5,
        answer_mode: str = "conservative",
        include_candidates: bool = False,
        user_id: str | None = None,
    ) -> dict[str, Any]:
        """Search prior knowledge and return source-grounded results."""
        if limit < 1 or limit > 50:
            raise ValueError("limit must be between 1 and 50.")
        allowed_spaces = resolve_allowed_spaces(
            user_id,
            space_id=space_id,
            data_dir=settings.data_dir,
        )
        response = await asyncio.to_thread(
            service.search_response,
            query,
            space_id=None,
            project_id=project_id,
            repository_id=repository_id,
            limit=limit,
            answer_mode=cast(AnswerMode, answer_mode),
            include_candidates=include_candidates,
            allowed_spaces=allowed_spaces,
        )
        return _with_request_id(response)

    @mcp.tool(
        annotations=ToolAnnotations(
            readOnlyHint=True,
            idempotentHint=True,
            openWorldHint=False,
        )
    )
    async def brain_get(
        note_id: str,
        user_id: str | None = None,
    ) -> dict[str, Any]:
        """Return a canonical note by its stable identifier."""

        def _get() -> dict[str, Any]:
            note = service.get_note(note_id)
            if note is not None:
                allowed = resolve_allowed_spaces(user_id, data_dir=settings.data_dir)
                if note.metadata.space_id not in allowed:
                    note = None
            display_note, claim_status = (
                _display_note_with_claims(note) if note else (None, "not_extracted")
            )
            incomplete = note is not None and not note.content.strip()
            response = ResponseEnvelope(
                status="incomplete" if incomplete else "ok" if note else "not_found",
                method="vault-get",
                data=(
                    display_note.model_dump(mode="json")
                    if display_note and not incomplete
                    else None
                ),
                meta=(
                    {
                        "claim_status": claim_status,
                        "claim_count": len(display_note.metadata.claims)
                        if display_note and not incomplete
                        else 0,
                        "source_ref_count": len(note.metadata.source_refs)
                        if note
                        else 0,
                        "integrity_status": "empty_content"
                        if incomplete
                        else "complete",
                        "usable_as_evidence": not incomplete,
                        "note_id": note_id if incomplete else None,
                        "path": note.path if incomplete else None,
                    }
                    if note
                    else {}
                ),
            )
            return response.model_dump(mode="json")

        return await asyncio.to_thread(_get)

    @mcp.tool(
        annotations=ToolAnnotations(
            readOnlyHint=True,
            idempotentHint=True,
            openWorldHint=False,
        )
    )
    async def brain_list_by_date(
        start_on: str,
        end_on: str,
        space_id: str | None = None,
        limit: int = 100,
        offset: int = 0,
        user_id: str | None = None,
    ) -> dict[str, Any]:
        """List notes by source-conversation date using YYYY-MM-DD bounds."""
        try:
            start_date = date.fromisoformat(start_on)
            end_date = date.fromisoformat(end_on)
        except ValueError as error:
            raise ValueError("Dates must use YYYY-MM-DD.") from error
        if limit < 1 or limit > 250:
            raise ValueError("limit must be between 1 and 250.")
        if offset < 0:
            raise ValueError("offset must be non-negative.")

        allowed_spaces = resolve_allowed_spaces(
            user_id,
            space_id=space_id,
            data_dir=settings.data_dir,
        )

        def _list_by_date() -> dict[str, Any]:
            coverage = service.date_coverage(
                start_date,
                end_date,
                space_id=None,
                allowed_spaces=allowed_spaces,
            )
            data = [
                result.model_dump(mode="json")
                for result in service.notes_by_date(
                    start_date,
                    end_date,
                    space_id=None,
                    limit=limit,
                    offset=offset,
                    allowed_spaces=allowed_spaces,
                )
            ]
            total_count = int(coverage["notes_in_range"])
            has_more = offset + len(data) < total_count
            return ResponseEnvelope(
                status="ok" if data else "not_found",
                method="timeline",
                data=data,
                meta={
                    "limit": limit,
                    "offset": offset,
                    "total_count": total_count,
                    "has_more": has_more,
                    "next_offset": offset + len(data) if has_more else None,
                    "start_on": start_on,
                    "end_on": end_on,
                    "result_count": len(data),
                    "date_basis": "source_reference.occurred_on",
                    "coverage": coverage,
                    "coverage_warning": (
                        "notes_exist_by_ingestion_date_but_not_by_source_date"
                        if not data and coverage["notes_created_in_range"]
                        else "some_notes_have_no_source_date"
                        if coverage["notes_without_source_dates"]
                        else None
                    ),
                    "abstention_reason": (
                        None
                        if data
                        else "offset_out_of_range"
                        if total_count and offset >= total_count
                        else "no_notes_in_date_range"
                    ),
                },
            ).model_dump(mode="json")

        return await asyncio.to_thread(_list_by_date)

    @mcp.tool(
        annotations=ToolAnnotations(
            readOnlyHint=True,
            idempotentHint=True,
            openWorldHint=False,
        )
    )
    async def brain_list_by_label(
        labels: list[str],
        space_id: str | None = None,
        match_all: bool = False,
        limit: int = 25,
        offset: int = 0,
        user_id: str | None = None,
    ) -> dict[str, Any]:
        """List notes connected to one or more canonical labels."""
        if limit < 1 or limit > 100:
            raise ValueError("limit must be between 1 and 100.")
        if offset < 0:
            raise ValueError("offset must be non-negative.")
        allowed_spaces = resolve_allowed_spaces(
            user_id,
            space_id=space_id,
            data_dir=settings.data_dir,
        )

        def _list_by_label() -> dict[str, Any]:
            all_results = service.list_by_label(
                labels,
                space_id=None,
                match_all=match_all,
                limit=max(limit + offset, 500),
                allowed_spaces=allowed_spaces,
            )
            total_count = len(all_results)
            page = all_results[offset : offset + limit]
            has_more = offset + len(page) < total_count
            return _with_request_id(
                ResponseEnvelope(
                    status="ok" if page else "not_found",
                    method="labels",
                    data=[result.model_dump(mode="json") for result in page],
                    meta={
                        "limit": limit,
                        "offset": offset,
                        "total_count": total_count,
                        "has_more": has_more,
                        "next_offset": offset + len(page) if has_more else None,
                    },
                )
            )

        return await asyncio.to_thread(_list_by_label)

    @mcp.tool(
        annotations=ToolAnnotations(
            readOnlyHint=False,
            destructiveHint=False,
            idempotentHint=False,
            openWorldHint=False,
        )
    )
    async def brain_recommend_workflow(
        task: str,
        space_id: str | None = None,
        limit: int = 5,
        user_id: str | None = None,
    ) -> dict[str, Any]:
        """Recommend active workflows relevant to a task or problem."""
        if limit < 1 or limit > 25:
            raise ValueError("limit must be between 1 and 25.")
        allowed_spaces = resolve_allowed_spaces(
            user_id,
            space_id=space_id,
            data_dir=settings.data_dir,
        )
        response = await asyncio.to_thread(
            service.recommend_workflow_response,
            task,
            space_id=None,
            limit=limit,
            allowed_spaces=allowed_spaces,
        )
        return _with_request_id(response)

    @mcp.tool(
        annotations=ToolAnnotations(
            readOnlyHint=True,
            idempotentHint=True,
            openWorldHint=False,
        )
    )
    async def brain_get_workflow(
        workflow_id: str,
        user_id: str | None = None,
    ) -> dict[str, Any]:
        """Return one active workflow with its evidence references."""

        def _get_workflow() -> dict[str, Any]:
            note = service.get_workflow(workflow_id)
            if note is not None:
                allowed = resolve_allowed_spaces(user_id, data_dir=settings.data_dir)
                if note.metadata.space_id not in allowed:
                    note = None
            return ResponseEnvelope(
                status="ok" if note else "not_found",
                method="workflow-get",
                data=note.model_dump(mode="json") if note else None,
            ).model_dump(mode="json")

        return await asyncio.to_thread(_get_workflow)

    @mcp.tool(
        annotations=ToolAnnotations(
            readOnlyHint=False,
            destructiveHint=False,
            idempotentHint=False,
            openWorldHint=False,
        )
    )
    async def brain_record_feedback(
        workflow_id: str,
        outcome: str,
        notes: str | None = None,
    ) -> dict[str, Any]:
        """Update a workflow confidence score from a reported outcome."""
        response = await asyncio.to_thread(
            service.record_workflow_feedback,
            workflow_id,
            outcome,
            notes,
        )
        return response.model_dump(mode="json")

    @mcp.tool(
        annotations=ToolAnnotations(
            readOnlyHint=False,
            destructiveHint=False,
            idempotentHint=False,
            openWorldHint=False,
        )
    )
    async def brain_record_search_feedback(
        query: str,
        note_ids: list[str],
        relevance: str,
        reason: str | None = None,
        space_id: str | None = None,
        tags: list[str] | None = None,
    ) -> dict[str, Any]:
        """Persist explicit relevance feedback for search results."""
        response = await asyncio.to_thread(
            service.record_search_feedback,
            query=query,
            note_ids=note_ids,
            relevance=relevance,
            reason=reason,
            space_id=space_id,
            tags=tags,
        )
        return response.model_dump(mode="json")

    @mcp.tool(
        annotations=ToolAnnotations(
            readOnlyHint=True,
            idempotentHint=True,
            openWorldHint=False,
        )
    )
    async def brain_health() -> dict[str, Any]:
        """Return non-sensitive health for Vault, gateway, and Neo4j."""

        def _health() -> dict[str, Any]:
            report = service.doctor()
            emb_status = getattr(report, "embedding_gateway", report.gateway)
            all_ok = (
                report.vault == "ok"
                and report.gateway == "ok"
                and emb_status == "ok"
                and report.neo4j == "ok"
            )
            return _with_request_id(
                ResponseEnvelope(
                    status="ok" if all_ok else "degraded",
                    method="health",
                    data={
                        "vault": report.vault,
                        "gateway": report.gateway,
                        "embedding_gateway": emb_status,
                        "neo4j": report.neo4j,
                        "detail": report.detail,
                    },
                )
            )

        return await asyncio.to_thread(_health)

    @mcp.tool(
        annotations=ToolAnnotations(
            readOnlyHint=True,
            idempotentHint=True,
            openWorldHint=False,
        )
    )
    async def brain_learning_status() -> dict[str, Any]:
        """Return non-sensitive learning progress and active workflow count."""

        def _learning_status() -> dict[str, Any]:
            return ResponseEnvelope(
                status="ok",
                method="learning-status",
                data=service.learning_status(),
            ).model_dump(mode="json")

        return await asyncio.to_thread(_learning_status)

    @mcp.tool(
        annotations=ToolAnnotations(
            readOnlyHint=False,
            destructiveHint=False,
            idempotentHint=False,
            openWorldHint=False,
        )
    )
    async def brain_ingest_session(
        transcript_jsonl: str,
        conversation_id: str,
        space_id: str | None = None,
        user_id: str | None = None,
    ) -> dict[str, Any]:
        """Ingest transcript JSONL over MCP without filesystem mounts."""
        if len(transcript_jsonl.encode("utf-8")) > _MAX_TRANSCRIPT_BYTES:
            raise ValueError(
                f"transcript_jsonl exceeds {_MAX_TRANSCRIPT_BYTES} bytes limit."
            )
        normalized_user = user_id.strip().lower() if user_id else None
        target_space = resolve_remember_space(
            user_id=normalized_user,
            space_id=space_id,
            default_space=settings.default_space,
            data_dir=settings.data_dir,
        )
        response = await asyncio.to_thread(
            service.ingest_antigravity_transcript,
            transcript_jsonl=transcript_jsonl,
            conversation_id=conversation_id,
            space_id=target_space,
        )
        return response.model_dump(mode="json")

    @mcp.tool(
        annotations=ToolAnnotations(
            readOnlyHint=False,
            destructiveHint=False,
            idempotentHint=False,
            openWorldHint=False,
        )
    )
    async def brain_remember(
        content: str,
        title: str,
        space_id: str | None = None,
        user_id: str | None = None,
    ) -> dict[str, Any]:
        """Store a sanitized durable memory in the canonical work Vault."""
        if len(content) > _MAX_REMEMBER_CHARS:
            raise ValueError(f"content exceeds {_MAX_REMEMBER_CHARS} characters limit.")
        normalized_user = user_id.strip().lower() if user_id else None
        target_space = resolve_remember_space(
            user_id=normalized_user,
            space_id=space_id,
            default_space=settings.default_space,
            data_dir=settings.data_dir,
        )
        response = await asyncio.to_thread(
            service.remember_response,
            content=content,
            title=title,
            space_id=target_space,
            owner=normalized_user,
        )
        return response.model_dump(mode="json")

    @mcp.tool(
        annotations=ToolAnnotations(
            readOnlyHint=True,
            idempotentHint=True,
            openWorldHint=False,
        )
    )
    async def brain_list_spaces(
        user_id: str | None = None,
    ) -> dict[str, Any]:
        """List knowledge spaces accessible to the user."""

        def _list_spaces() -> dict[str, Any]:
            spaces = _list_spaces_for_user(user_id=user_id, data_dir=settings.data_dir)
            return ResponseEnvelope(
                status="ok",
                method="list-spaces",
                data={"spaces": spaces},
            ).model_dump(mode="json")

        return await asyncio.to_thread(_list_spaces)

    @mcp.tool(
        annotations=ToolAnnotations(
            readOnlyHint=False,
            destructiveHint=False,
            idempotentHint=False,
            openWorldHint=False,
        )
    )
    async def brain_create_space(
        name: str,
        owner: str,
        space_type: str = "work",
        description: str = "",
    ) -> dict[str, Any]:
        """Create a new knowledge space and initialize its Vault directory."""

        def _create() -> dict[str, Any]:
            res = _create_space(
                data_dir=settings.data_dir,
                name=name,
                owner=owner,
                space_type=space_type,
                description=description,
            )
            if hasattr(service, "sync"):
                with contextlib.suppress(Exception):
                    service.sync(embed=False)
            return ResponseEnvelope(
                status="ok",
                method="create-space",
                data=res,
            ).model_dump(mode="json")

        return await asyncio.to_thread(_create)

    @mcp.tool(
        annotations=ToolAnnotations(
            readOnlyHint=False,
            destructiveHint=False,
            idempotentHint=False,
            openWorldHint=False,
        )
    )
    async def brain_register_intent(
        title: str,
        goal_description: str,
        target_event_timestamp: str,
        decision_horizon_hours: int = 24,
        eval_tool_target: str = "weather_check",
        eval_params: dict[str, Any] | None = None,
        space_id: str = "personal",
        user_id: str | None = None,
    ) -> dict[str, Any]:
        """Register a proactive conditional intent into the canonical Vault."""
        normalized_user = user_id.strip().lower() if user_id else None
        target_space = resolve_remember_space(
            user_id=normalized_user,
            space_id=space_id,
            default_space=settings.default_space,
            data_dir=settings.data_dir,
        )

        def _register() -> dict[str, Any]:
            note = service.register_intent(
                title=title,
                goal_description=goal_description,
                target_event_timestamp=target_event_timestamp,
                decision_horizon_hours=decision_horizon_hours,
                eval_tool_target=eval_tool_target,
                eval_params=eval_params,
                space_id=target_space,
                owner=normalized_user,
            )
            note_id = str(note.metadata.id)
            return ResponseEnvelope(
                status="ok",
                method="register-intent",
                data={
                    "id": note_id,
                    "intent_id": note_id,
                    "path": note.path,
                    "title": title,
                    "space_id": target_space,
                },
            ).model_dump(mode="json")

        return await asyncio.to_thread(_register)

    @mcp.tool(
        annotations=ToolAnnotations(
            readOnlyHint=True,
            idempotentHint=True,
            openWorldHint=False,
        )
    )
    async def brain_get_intent(
        intent_id: str,
        user_id: str | None = None,
    ) -> dict[str, Any]:
        """Get details of a proactive intent, respecting space isolation."""
        allowed_spaces = resolve_allowed_spaces(
            user_id=user_id,
            data_dir=settings.data_dir,
        )

        def _get() -> dict[str, Any]:
            note = service.get_intent(intent_id, allowed_spaces=allowed_spaces)
            if note is None:
                return ResponseEnvelope(
                    status="not_found",
                    method="get-intent",
                    data=None,
                ).model_dump(mode="json")

            return ResponseEnvelope(
                status="ok",
                method="get-intent",
                data={
                    "id": str(note.metadata.id),
                    "intent_id": str(note.metadata.id),
                    "title": note.metadata.title,
                    "space_id": note.metadata.space_id,
                    "content": note.content,
                    "metadata": note.metadata.model_dump(mode="json"),
                },
            ).model_dump(mode="json")

        return await asyncio.to_thread(_get)

    @mcp.tool(
        annotations=ToolAnnotations(
            readOnlyHint=False,
            destructiveHint=False,
            idempotentHint=False,
            openWorldHint=False,
        )
    )
    async def brain_update_intent_status(
        intent_id: str,
        status: str,
        context_data: dict[str, Any] | None = None,
        user_id: str | None = None,
    ) -> dict[str, Any]:
        """Update the status of a proactive intent, respecting space isolation."""
        allowed_spaces = resolve_allowed_spaces(
            user_id=user_id,
            data_dir=settings.data_dir,
        )

        def _update() -> dict[str, Any]:
            note = service.update_intent_status(
                intent_id=intent_id,
                status=status,
                context_data=context_data,
                allowed_spaces=allowed_spaces,
            )
            if note is None:
                return ResponseEnvelope(
                    status="not_found",
                    method="update-intent-status",
                    data=None,
                ).model_dump(mode="json")

            return ResponseEnvelope(
                status="ok",
                method="update-intent-status",
                data={
                    "intent_id": str(note.metadata.id),
                    "status": status,
                    "path": note.path,
                },
            ).model_dump(mode="json")

        return await asyncio.to_thread(_update)

    return mcp


def main() -> None:
    """Run the streamable HTTP MCP server."""
    server = create_server()
    server.run(transport="streamable-http")


if __name__ == "__main__":
    main()
