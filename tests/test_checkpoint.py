"""Tests for checkpoint signatures, note fingerprints, and index fingerprints."""

from __future__ import annotations

from exocortex.checkpoint import (
    _checkpoint_matches,
    _checkpoint_record_matches,
    _index_fingerprint,
    _note_fingerprint,
)
from exocortex.ingest import TRIVIAL_FILTER_VERSION
from exocortex.models import NoteMetadata, VaultNote


def test_checkpoint_matches_validates_signature_and_fallback_records() -> None:
    """_checkpoint_matches checks status, mtime_ns, size, and rejects fallbacks."""
    signature = {"mtime_ns": 1000, "size": 250}
    valid_entry = {
        "status": "completed",
        "mtime_ns": 1000,
        "size": 250,
        "records": {"seg-1": {"status": "extracted"}},
    }
    assert _checkpoint_matches(valid_entry, signature) is True
    assert _checkpoint_matches(valid_entry, {"mtime_ns": 999, "size": 250}) is False
    assert _checkpoint_matches(valid_entry, None) is False
    assert (
        _checkpoint_matches(
            {**valid_entry, "records": {"seg-1": {"status": "fallback"}}},
            signature,
        )
        is False
    )

    record_entry = {
        "content_hash": "hash-abc",
        "filter_version": TRIVIAL_FILTER_VERSION,
        "status": "extracted",
    }
    assert _checkpoint_record_matches(record_entry, "hash-abc") is True
    assert _checkpoint_record_matches(record_entry, "hash-other") is False


def test_note_and_index_fingerprints_react_to_embedding_model_and_content() -> None:
    """Fingerprints change when content, embed flag, or embedding model changes."""
    note = VaultNote(
        metadata=NoteMetadata(
            type="pattern",
            title="FP Test",
            space_id="work",
            labels=["topic:ci"],
        ),
        content="Initial content",
        path="Vault/work/Patterns/fp-test.md",
    )
    fp_a = _note_fingerprint(note)
    note_changed = note.model_copy(update={"content": "Updated content"})
    fp_b = _note_fingerprint(note_changed)
    assert fp_a != fp_b

    idx_no_emb = _index_fingerprint(note, False, "nomic-embed-text")
    idx_emb_nomic = _index_fingerprint(note, True, "nomic-embed-text")
    idx_emb_other = _index_fingerprint(note, True, "text-embedding-3-large")
    assert idx_no_emb != idx_emb_nomic
    assert idx_emb_nomic != idx_emb_other
