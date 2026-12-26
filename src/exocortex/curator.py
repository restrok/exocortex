"""Autonomous deterministic memory curator for continuous Vault hygiene."""

from __future__ import annotations

import collections
import re
from typing import TYPE_CHECKING, Any

from exocortex.models import RecommendationState, VaultNote
from exocortex.sanitize import Sanitizer

if TYPE_CHECKING:
    from exocortex.service import BrainService

_MANAGED_MARKER_RE = re.compile(r"<!--\s*codex-brain:managed:(?:start|end)\s*-->")
_GENERIC_SESSION_RE = re.compile(
    r"^antigravity\s+session\s+[a-f0-9]+\s+segment\s+\d+",
    re.IGNORECASE,
)
_NOISY_TITLE_PREFIXES = (
    "es que ",
    "y pero ",
    "explicame ",
    "hola ",
    "ok ",
    "dale ",
    "che ",
    "si, ",
    "sí, ",
    "si ",
    "no, ",
    "bueno, ",
    "bueno ",
    "mira ",
    "fijate ",
    "ayudame ",
    "necesito ",
    "quiero ",
)
_SUMMARY_BOILERPLATE_RE = re.compile(
    r"^(?:the\s+)?(?:assistant\s+(?:reports|executed|assessed|identified|reviewed|"
    r"acknowledged|agreed|confirmed|created|updated|fixed|resolved|ran|checked)|"
    r"segment\s+covers|summary[:\s]+)\s*",
    re.IGNORECASE,
)
_LOW_SIGNAL_CHATTER_RE = re.compile(
    r"(?i)(?:"
    r"user\s+told\s+the\s+assistant\s+not\s+to\s+touch|"
    r"user\s+invoked\s+/|"
    r"segment\s+covers\s+continued\s+codebase\s+exploration|"
    r"segment\s+covers\s+reading\s+(?:the\s+)?[a-z0-9_./-]+\.py|"
    r"pattern\s+of\s+checking\s+background\s+task\s+status|"
    r"extended\s+polling\s+of\s+background|"
    r"polling\s+(?:of\s+a\s+)?background\s+(?:sync\s+)?task|"
    r"repeatedly\s+calls?\s+the\s+manage_task\s+tool|"
    r"background\s+task\s+polling\s+during"
    r")"
)
_DURABLE_TYPES = frozenset(
    {"decision", "pattern", "incident", "workflow", "system", "repository"}
)
_STRONG_EVIDENCE = frozenset({"confirmed_success", "decision"})
_MODERATE_EVIDENCE = frozenset({"confirmed_failure", "investigation"})
_MAX_TITLE_CHARS = 78


def clean_note_body(content: str) -> str:
    """Strip managed block markers and collapse excessive whitespace."""
    without_markers = _MANAGED_MARKER_RE.sub(" ", content)
    return " ".join(without_markers.split())


def is_generic_title(title: str) -> bool:
    """Return whether a note title is generic session boilerplate or chat noise."""
    stripped = title.strip()
    if not stripped:
        return True
    if _GENERIC_SESSION_RE.match(stripped):
        return True
    lower = stripped.lower()
    return any(lower.startswith(prefix) for prefix in _NOISY_TITLE_PREFIXES)


def suggest_clean_title(note: VaultNote) -> str | None:
    """Derive a concise readable title from ## Summary for generic titles."""
    if not is_generic_title(note.metadata.title):
        return None
    raw = _MANAGED_MARKER_RE.sub("", note.content)
    summary_section = raw
    summary_match = re.search(
        r"##\s*Summary\s*\n(.*?)(?:\n##\s|\Z)",
        raw,
        flags=re.IGNORECASE | re.DOTALL,
    )
    if summary_match:
        summary_section = summary_match.group(1)
    cleaned = " ".join(summary_section.split()).strip()
    cleaned = re.sub(r"^#+\s*", "", cleaned)
    if not cleaned:
        return None
    first_sentence = re.split(r"(?<=[.!?])\s+", cleaned, maxsplit=1)[0].strip()
    candidate = _SUMMARY_BOILERPLATE_RE.sub("", first_sentence).strip(" .,:;-")
    if len(candidate) < 12:
        candidate = first_sentence.strip(" .,:;-")
    if len(candidate) < 12:
        return None
    if len(candidate) > _MAX_TITLE_CHARS:
        trimmed = candidate[:_MAX_TITLE_CHARS].rsplit(" ", 1)[0].strip(" .,:;-")
        candidate = trimmed if len(trimmed) >= 16 else candidate[:_MAX_TITLE_CHARS]
    return candidate[0].upper() + candidate[1:]


def score_note_quality(
    note: VaultNote,
    *,
    sanitizer: Sanitizer,
) -> dict[str, Any]:
    """Compute a deterministic quality score and recommended lifecycle state."""
    if note.metadata.superseded_by:
        return {
            "score": 0.0,
            "recommended_state": "superseded",
            "reason": "already_superseded",
            "security_locked": False,
        }

    # Security gate: never auto-promote notes containing injections or secrets.
    if sanitizer.contains_prompt_injection(note.content) or sanitizer.audit(
        note.content
    ):
        return {
            "score": 0.0,
            "recommended_state": "quarantined",
            "reason": "security_injection_or_secret",
            "security_locked": True,
        }

    cleaned = clean_note_body(note.content)
    is_chatter = bool(_LOW_SIGNAL_CHATTER_RE.search(f"{note.metadata.title} {cleaned}"))
    if (
        len(cleaned) < 160
        and note.metadata.evidence_status == "unknown"
        and not note.metadata.claims
    ):
        is_chatter = True

    score = 0.0
    if note.metadata.extraction_status in {"extracted", "manual"}:
        score += 0.20
    elif note.metadata.extraction_status == "fallback":
        score -= 0.25

    if note.metadata.evidence_status in _STRONG_EVIDENCE:
        score += 0.30
    elif note.metadata.evidence_status in _MODERATE_EVIDENCE:
        score += 0.15

    claim_count = len(note.metadata.claims)
    if claim_count >= 2:
        score += 0.15
    elif claim_count == 1:
        score += 0.08

    label_count = len(note.metadata.labels)
    if label_count >= 2:
        score += 0.10
    elif label_count == 1:
        score += 0.05

    if len(cleaned) >= 400:
        score += 0.15
    elif len(cleaned) >= 180:
        score += 0.08

    if note.metadata.type in _DURABLE_TYPES:
        score += 0.10

    if is_chatter:
        score -= 0.50

    score = round(max(0.0, min(1.0, score)), 3)

    if is_chatter or score < 0.35:
        recommended: RecommendationState = "superseded"
        reason = "curated_low_signal"
    elif score >= 0.70:
        recommended = "active"
        reason = "curated_verified_quality"
    else:
        recommended = "penalized"
        reason = "curated_borderline_quality"

    return {
        "score": score,
        "recommended_state": recommended,
        "reason": reason,
        "security_locked": False,
    }


def _find_exact_duplicate_tasks(notes: list[VaultNote]) -> dict[str, str]:
    """Map duplicate task IDs to their highest-confidence canonical task ID."""
    tasks = [
        n for n in notes if n.metadata.type == "task" and not n.metadata.superseded_by
    ]
    tasks.sort(
        key=lambda n: (
            n.metadata.confidence,
            len(n.metadata.claims),
            str(n.metadata.id),
        ),
        reverse=True,
    )
    canonical_by_key: dict[tuple[str, str], str] = {}
    duplicates: dict[str, str] = {}
    for note in tasks:
        norm_title = " ".join(note.metadata.title.lower().split())
        if not norm_title:
            continue
        key = (note.metadata.space_id, norm_title)
        if key in canonical_by_key:
            duplicates[str(note.metadata.id)] = canonical_by_key[key]
        else:
            canonical_by_key[key] = str(note.metadata.id)
    return duplicates


def curate_vault(
    service: BrainService,
    *,
    apply: bool = False,
    include_personal: bool = True,
    max_updates: int | None = None,
) -> dict[str, Any]:
    """Evaluate and optionally update Vault note states and generic titles."""
    all_notes = list(service.vault.iter_notes())
    notes = (
        all_notes
        if include_personal
        else [n for n in all_notes if not n.metadata.space_id.startswith("personal")]
    )
    before_states = collections.Counter(n.metadata.recommendation_state for n in notes)
    after_states = collections.Counter(before_states)
    dup_tasks = _find_exact_duplicate_tasks(notes)

    counts: dict[str, int] = {
        "total_scanned": len(notes),
        "promoted": 0,
        "retitled": 0,
        "archived_low_signal": 0,
        "archived_duplicate": 0,
        "kept_quarantined_security": 0,
        "unchanged": 0,
        "updated_notes": 0,
    }
    samples: list[dict[str, Any]] = []
    updates_done = 0

    for note in notes:
        if max_updates is not None and updates_done >= max_updates:
            break
        nid = str(note.metadata.id)
        old_state = note.metadata.recommendation_state
        old_title = note.metadata.title
        changed = False
        action_tags: list[str] = []

        if nid in dup_tasks and not note.metadata.superseded_by:
            new_state: RecommendationState = "superseded"
            reason = "curated_duplicate_task"
            counts["archived_duplicate"] += 1
            note.metadata.recommendation_state = new_state
            note.metadata.superseded_by = dup_tasks[nid]
            note.metadata.last_feedback_notes = f"auto-curator:{reason}"
            after_states[old_state] -= 1
            after_states[new_state] += 1
            action_tags.append("archive_duplicate")
            changed = True
        else:
            verdict = score_note_quality(note, sanitizer=service.sanitizer)
            recommended = verdict["recommended_state"]
            reason = str(verdict["reason"])
            score = float(verdict["score"])

            if verdict["security_locked"]:
                if old_state != "quarantined":
                    note.metadata.recommendation_state = "quarantined"
                    note.metadata.last_feedback_notes = f"auto-curator:{reason}"
                    after_states[old_state] -= 1
                    after_states["quarantined"] += 1
                    changed = True
                counts["kept_quarantined_security"] += 1
                action_tags.append("security_quarantine")
            elif reason != "already_superseded":
                if recommended == "active" and old_state != "active":
                    note.metadata.recommendation_state = "active"
                    note.metadata.confidence = max(
                        note.metadata.confidence, round(score, 2)
                    )
                    note.metadata.last_feedback_notes = f"auto-curator:{reason}"
                    after_states[old_state] -= 1
                    after_states["active"] += 1
                    counts["promoted"] += 1
                    action_tags.append(f"promote:{old_state}->active")
                    changed = True
                elif (
                    recommended == "superseded"
                    and old_state != "superseded"
                    and not note.metadata.superseded_by
                ):
                    note.metadata.recommendation_state = "superseded"
                    note.metadata.superseded_by = "auto-curated-low-signal"
                    note.metadata.last_feedback_notes = f"auto-curator:{reason}"
                    after_states[old_state] -= 1
                    after_states["superseded"] += 1
                    counts["archived_low_signal"] += 1
                    action_tags.append("archive_low_signal")
                    changed = True

                if note.metadata.recommendation_state != "superseded":
                    new_title = suggest_clean_title(note)
                    if new_title and new_title != old_title:
                        note.metadata.title = new_title
                        counts["retitled"] += 1
                        action_tags.append("retitle")
                        changed = True

        if changed:
            counts["updated_notes"] += 1
            updates_done += 1
            if apply:
                service.vault.update_metadata(note)
            if len(samples) < 15:
                samples.append(
                    {
                        "id": nid,
                        "old_title": old_title[:65],
                        "new_title": note.metadata.title[:65],
                        "old_state": old_state,
                        "new_state": note.metadata.recommendation_state,
                        "actions": action_tags,
                    }
                )
        else:
            counts["unchanged"] += 1

    return {
        "apply": apply,
        "counts": counts,
        "before_states": dict(before_states),
        "after_states": {k: v for k, v in after_states.items() if v > 0},
        "samples": samples,
    }
