"""Dashboard metrics aggregation delegating rendering to dashboard_ui."""

from __future__ import annotations

import collections
import time
import weakref
from typing import Any

from exocortex.dashboard_ui import render_console_html
from exocortex.service import BrainService

_DOCTOR_CACHE_TTL_SECONDS = 5.0
_DOCTOR_CACHE: dict[int, tuple[weakref.ReferenceType[Any], float, Any]] = {}


def _get_cached_doctor(service: BrainService) -> Any:
    """Return a short-lived cached doctor report keyed by service instance."""
    key = id(service)
    now = time.monotonic()
    cached = _DOCTOR_CACHE.get(key)
    if cached is not None:
        ref, expires_at, report = cached
        if ref() is service and now < expires_at:
            return report
    report = service.doctor()
    try:
        ref = weakref.ref(service)
        _DOCTOR_CACHE[key] = (ref, now + _DOCTOR_CACHE_TTL_SECONDS, report)
    except TypeError:
        pass
    return report


def get_dashboard_data(
    service: BrainService,
    *,
    include_personal: bool = False,
    include_internal: bool = False,
) -> dict[str, Any]:
    """Extract real-time vault metrics, component health, and recent memories."""
    notes = list(service.vault.iter_notes())
    by_type = dict(collections.Counter(n.metadata.type for n in notes))
    by_state = dict(collections.Counter(n.metadata.recommendation_state for n in notes))

    visible_notes = (
        notes
        if include_personal
        else [n for n in notes if not n.metadata.space_id.startswith("personal")]
    )
    sorted_notes = sorted(
        visible_notes,
        key=lambda n: n.metadata.updated_at or n.metadata.created_at,
        reverse=True,
    )

    recent = [
        {
            "id": str(n.metadata.id),
            "title": n.metadata.title,
            "type": n.metadata.type,
            "space_id": n.metadata.space_id,
            "state": n.metadata.recommendation_state,
            "confidence": round(n.metadata.confidence, 2)
            if n.metadata.confidence is not None
            else 0.0,
            "labels": n.metadata.labels[:6],
            "created_at": n.metadata.created_at.isoformat()
            if n.metadata.created_at
            else None,
            "updated_at": n.metadata.updated_at.isoformat()
            if n.metadata.updated_at
            else None,
            "preview": (n.content.strip().split("\n\n")[0][:180] + "...")
            if len(n.content.strip()) > 180
            else n.content.strip(),
        }
        for n in sorted_notes[:40]
    ]

    doctor_report = _get_cached_doctor(service)
    emb_health = getattr(doctor_report, "embedding_gateway", doctor_report.gateway)
    is_healthy = (
        doctor_report.vault == "ok"
        and doctor_report.gateway == "ok"
        and emb_health == "ok"
        and doctor_report.neo4j == "ok"
    )

    return {
        "status": "ok" if is_healthy else "degraded",
        "vault": {
            "total_notes": len(notes),
            "by_type": by_type,
            "by_state": by_state,
        },
        "triage_summary": {
            "quarantined": by_state.get("quarantined", 0),
            "penalized": by_state.get("penalized", 0),
            "superseded": by_state.get("superseded", 0),
        },
        "components": {
            "vault": {
                "status": doctor_report.vault,
                "path": str(service.settings.vault_dir)
                if include_internal
                else "[redacted]",
                "label": "Markdown Vault",
            },
            "neo4j": {
                "status": doctor_report.neo4j,
                "uri": service.settings.neo4j_uri if include_internal else "[redacted]",
                "label": "Neo4j Graph Store",
            },
            "ollama_local": {
                "status": "online" if emb_health == "ok" else emb_health,
                "base_url": (service.settings.embedding_base_url or "default")
                if include_internal
                else "[redacted]",
                "model": service.settings.embedding_model,
                "label": "Local Embeddings (Vector)",
            },
            "ollama_cloud": {
                "status": "online"
                if doctor_report.gateway == "ok"
                else doctor_report.gateway,
                "base_url": service.settings.llm_base_url
                if include_internal
                else "[redacted]",
                "model": service.settings.llm_model,
                "label": "Cognitive LLM (Inference)",
            },
        },
        "recent_notes": recent,
    }


def render_dashboard_html(
    service: BrainService,
    *,
    include_internal: bool = False,
) -> str:
    """Generate dark-mode standalone HTML operational console."""
    initial_data = get_dashboard_data(service, include_internal=include_internal)
    token = getattr(service.settings, "mcp_auth_token", None)
    auth_enabled = bool(token is not None and token.get_secret_value().strip())
    return render_console_html(initial_data, auth_enabled=auth_enabled)
