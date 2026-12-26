"""Canonical Markdown vault persistence."""

from __future__ import annotations

import re
from collections.abc import Iterable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import frontmatter

from exocortex.models import NoteMetadata, VaultNote
from exocortex.resilience import atomic_write_text

_MANAGED_START = "<!-- codex-brain:managed:start -->"
_MANAGED_END = "<!-- codex-brain:managed:end -->"
_WIKILINK = re.compile(r"\[\[([^\]]+)\]\]")


class Vault:
    """Read and write canonical notes while preserving user-authored content."""

    def __init__(self, root: Path) -> None:
        """Initialize a vault rooted at the canonical Vault directory."""
        self._root = root
        self._path_cache: dict[Path, tuple[int, int, VaultNote]] = {}
        self._id_to_path: dict[str, Path] = {}
        self._verified_paths: set[Path] = set()

    def ensure_exists(self) -> None:
        """Create the Vault directory."""
        self._root.mkdir(parents=True, exist_ok=True)

    def iter_notes(
        self,
        space_id: str | list[str] | set[str] | tuple[str, ...] | None = None,
        space_ids: list[str] | set[str] | tuple[str, ...] | str | None = None,
    ) -> Iterable[VaultNote]:
        """Yield validated notes, optionally limited to one or more knowledge spaces."""
        if not self._root.exists():
            return
        target_spaces: set[str] | None = None
        raw_spaces = space_ids if space_ids is not None else space_id
        if raw_spaces is not None:
            if isinstance(raw_spaces, str):
                target_spaces = {raw_spaces}
            elif isinstance(raw_spaces, (list, set, tuple)):
                target_spaces = set(raw_spaces)

        vault_root = self._root.resolve()
        for path in sorted(self._root.rglob("*.md")):
            if path.is_symlink():
                self._verified_paths.discard(path)
                continue
            if path not in self._verified_paths:
                try:
                    if not path.resolve().is_relative_to(vault_root):
                        continue
                except OSError:
                    continue
                self._verified_paths.add(path)
            note = self._read_path(path)
            if note and (
                target_spaces is None or note.metadata.space_id in target_spaces
            ):
                yield note

    def get(self, note_id: str) -> VaultNote | None:
        """Find one note by its stable identifier."""
        target_id = str(note_id)
        cached_path = self._id_to_path.get(target_id)
        if cached_path is not None:
            if cached_path.exists():
                note = self._read_path(cached_path)
                if note is not None and str(note.metadata.id) == target_id:
                    return note
            self._id_to_path.pop(target_id, None)

        for note in self.iter_notes():
            if str(note.metadata.id) == target_id:
                return note
        return None

    def get_many(
        self,
        note_ids: Iterable[str],
        space_id: str | None = None,
        space_ids: list[str] | set[str] | tuple[str, ...] | str | None = None,
    ) -> dict[str, VaultNote]:
        """Resolve notes in O(k) via _id_to_path, scanning only on cache misses."""
        requested = {str(note_id) for note_id in note_ids}
        if not requested:
            return {}
        target_spaces: set[str] | None = None
        raw_spaces = space_ids if space_ids is not None else space_id
        if raw_spaces is not None:
            if isinstance(raw_spaces, str):
                target_spaces = {raw_spaces}
            elif isinstance(raw_spaces, (list, set, tuple)):
                target_spaces = set(raw_spaces)

        found: dict[str, VaultNote] = {}
        missing: set[str] = set()
        for target_id in requested:
            cached_path = self._id_to_path.get(target_id)
            if cached_path is not None and cached_path.exists():
                note = self._read_path(cached_path)
                if note is not None and str(note.metadata.id) == target_id:
                    if target_spaces is None or note.metadata.space_id in target_spaces:
                        found[target_id] = note
                    continue
                self._id_to_path.pop(target_id, None)
            missing.add(target_id)

        if not missing:
            return found

        for note in self.iter_notes(space_ids=space_ids, space_id=space_id):
            nid = str(note.metadata.id)
            if nid in missing:
                found[nid] = note
                missing.discard(nid)
                if not missing:
                    break
        return found

    def warm_index(self) -> int:
        """Populate _id_to_path and _path_cache by scanning all Vault notes once."""
        count = 0
        for _ in self.iter_notes():
            count += 1
        return count

    def find_by_source_hash(
        self,
        source_hash: str,
        space_id: str | None = None,
    ) -> VaultNote | None:
        """Find a note created from a sanitized source hash."""
        for note in self.iter_notes(space_id=space_id):
            if any(
                reference.content_hash == source_hash
                for reference in note.metadata.source_refs
            ):
                return note
        return None

    def find_by_source_id(
        self,
        source_id: str,
        space_id: str | None = None,
    ) -> VaultNote | None:
        """Find a note created from a stable external source identifier."""
        for note in self.iter_notes(space_id=space_id):
            if any(
                reference.id == source_id for reference in note.metadata.source_refs
            ):
                return note
        return None

    def upsert_managed(self, metadata: NoteMetadata, managed_content: str) -> VaultNote:
        """Create or update a managed block without overwriting human edits."""
        existing = self.get(str(metadata.id))
        if existing is None:
            existing = (
                self.find_by_source_hash(
                    metadata.source_refs[0].content_hash,
                    space_id=metadata.space_id,
                )
                if metadata.source_refs
                else None
            )

        if existing:
            metadata.id = existing.metadata.id
            metadata.created_at = existing.metadata.created_at
            content = _replace_managed_block(existing.content, managed_content)
            path = self._absolute_path(existing.path)
            desired_path = self._new_path(metadata)
            if desired_path != path:
                if desired_path.exists():
                    metadata.recommendation_state = "quarantined"
                else:
                    desired_path.parent.mkdir(parents=True, exist_ok=True)
                    path.replace(desired_path)
                    self._path_cache.pop(path, None)
                    path = desired_path
        else:
            content = _managed_block(managed_content)
            path = self._new_path(metadata)

        metadata.updated_at = datetime.now(UTC)
        self._write(path, metadata, content)
        return VaultNote(
            metadata=metadata,
            content=content,
            path=self._relative_path(path),
        )

    def update_metadata(self, note: VaultNote) -> VaultNote:
        """Persist frontmatter changes without changing human or managed content."""
        note.metadata.updated_at = datetime.now(UTC)
        self._write(self._absolute_path(note.path), note.metadata, note.content)
        return note

    def write_review(
        self,
        source_id: str,
        content: str,
        metadata: dict[str, Any],
    ) -> Path:
        """Persist a review candidate outside the canonical vault."""
        review_root = self._root.parent / "Sources" / "Review"
        review_root.mkdir(parents=True, exist_ok=True)
        path = review_root / f"{_slugify(source_id)}.md"
        post = frontmatter.Post(content, **metadata)
        path.write_text(frontmatter.dumps(post), encoding="utf-8")
        return path

    def read_review(self, source_id: str) -> frontmatter.Post | None:
        """Read a review candidate by source identifier."""
        path = self._root.parent / "Sources" / "Review" / f"{_slugify(source_id)}.md"
        if not path.exists():
            return None
        return frontmatter.load(path)

    def remove_review(self, source_id: str) -> None:
        """Remove a review candidate after explicit rejection or promotion."""
        path = self._root.parent / "Sources" / "Review" / f"{_slugify(source_id)}.md"
        if path.exists():
            path.unlink()

    def _read_path(self, path: Path) -> VaultNote | None:
        """Parse one Markdown file, skipping non-managed notes with invalid metadata."""
        try:
            stat = path.stat()
        except OSError:
            self._path_cache.pop(path, None)
            return None

        cached = self._path_cache.get(path)
        if (
            cached is not None
            and cached[0] == stat.st_mtime_ns
            and cached[1] == stat.st_size
        ):
            note = cached[2]
            self._id_to_path[str(note.metadata.id)] = path
            return note.model_copy(deep=True)

        try:
            post = frontmatter.load(path)
            metadata = NoteMetadata.model_validate(post.metadata)
        except (OSError, ValueError):
            self._path_cache.pop(path, None)
            return None

        note = VaultNote(
            metadata=metadata,
            content=post.content,
            path=self._relative_path(path),
        )
        self._path_cache[path] = (stat.st_mtime_ns, stat.st_size, note)
        self._id_to_path[str(metadata.id)] = path
        return note.model_copy(deep=True)

    def delete(self, note_id: str) -> bool:
        """Delete one canonical note inside Vault and evict cache entries."""
        note = self.get(note_id)
        if note is None:
            return False
        resolved_path = self._absolute_path(note.path)
        if resolved_path.exists():
            resolved_path.unlink()
        self._path_cache.pop(resolved_path, None)
        self._verified_paths.discard(resolved_path)
        self._id_to_path.pop(str(note.metadata.id), None)
        return True

    def _write(self, path: Path, metadata: NoteMetadata, content: str) -> None:
        """Serialize note metadata and content atomically using a unique temp file."""
        vault_root = self._root.resolve()
        resolved_path = path.resolve()
        if not resolved_path.is_relative_to(vault_root):
            raise ValueError(f"Path traversal detected: {path}")
        post = frontmatter.Post(content, **metadata.model_dump(mode="json"))
        atomic_write_text(resolved_path, frontmatter.dumps(post), encoding="utf-8")
        try:
            stat = resolved_path.stat()
            cached_note = VaultNote(
                metadata=metadata.model_copy(deep=True),
                content=content,
                path=self._relative_path(resolved_path),
            )
            self._path_cache[resolved_path] = (
                stat.st_mtime_ns,
                stat.st_size,
                cached_note,
            )
            self._id_to_path[str(metadata.id)] = resolved_path
        except OSError:
            self._path_cache.pop(resolved_path, None)

    def _new_path(self, metadata: NoteMetadata) -> Path:
        """Return the deterministic location for a new note inside Vault."""
        vault_root = self._root.resolve()
        category = f"{metadata.type.title()}s"
        filename = f"{_slugify(metadata.title)}-{str(metadata.id)[:8]}.md"
        candidate = (vault_root / metadata.space_id / category / filename).resolve()
        if not candidate.is_relative_to(vault_root):
            raise ValueError(
                f"Path traversal detected in space_id: {metadata.space_id}"
            )
        return candidate

    def _relative_path(self, path: Path) -> str:
        """Return a path relative to the Brain data directory."""
        return str(path.resolve().relative_to(self._root.parent.resolve()))

    def _absolute_path(self, relative_path: str) -> Path:
        """Resolve a stored data-relative note path safely inside the Vault root."""
        vault_root = self._root.resolve()
        candidate = (self._root.parent / relative_path).resolve()
        if not candidate.is_relative_to(vault_root):
            raise ValueError(f"Path traversal detected: {relative_path}")
        return candidate


def extract_links(note: VaultNote) -> list[str]:
    """Return explicit and Markdown wikilinks from a note."""
    links = set(note.metadata.links)
    links.update(match.group(1).strip() for match in _WIKILINK.finditer(note.content))
    return sorted(link for link in links if link)


def _managed_block(content: str) -> str:
    """Wrap generated content in a block safe to replace later."""
    return f"{_MANAGED_START}\n{content.strip()}\n{_MANAGED_END}\n"


def _replace_managed_block(existing: str, replacement: str) -> str:
    """Replace the managed block or append one while retaining manual text."""
    block = _managed_block(replacement)
    start = existing.find(_MANAGED_START)
    end = existing.find(_MANAGED_END)
    if start >= 0 and end >= start:
        end += len(_MANAGED_END)
        return f"{existing[:start]}{block}{existing[end:]}".strip() + "\n"
    separator = "" if not existing.strip() else "\n\n"
    return f"{existing.rstrip()}{separator}{block}"


def _slugify(value: str) -> str:
    """Create a stable filesystem-safe slug."""
    normalized = re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")
    return normalized or "untitled"
