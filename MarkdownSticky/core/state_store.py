"""Atomic JSON persistence for saved Sticky Note metadata and window placement."""

from __future__ import annotations

import json
import os
import re
import tempfile
import time
from dataclasses import dataclass
from typing import Any

from .todo_engine import find_prose_rows
from .window_layout import Rect

SCHEMA_VERSION = 1
DEFAULT_MAX_RECENT_NOTES = 50
UNTITLED_FALLBACK = "未命名便签"

_TITLE_CLEAN_RE = re.compile(
    r"^\s*(?:>\s*)*(?:#{1,6}\s+|[-*+]\s+\[[ xX]\]\s+|[-*+]\s+|\d+[.)]\s+)?"
)


@dataclass(frozen=True)
class NoteRecord:
    """Persisted metadata for a path-backed Sticky Note."""

    key: str
    path: str
    title: str
    rect: Rect | None
    pinned: bool
    updated_at: int


def normalize_file_key(path: str) -> str:
    """Canonicalize a file path into a case-normalized dictionary key."""
    return os.path.normcase(os.path.abspath(path))


def extract_note_title(
    text: str,
    fallback_path: str | None = None,
    *,
    max_chars: int = 48,
) -> str:
    """Extract a concise display title from the first meaningful Markdown line."""
    if text:
        lines = text.split("\n")
        prose_mask = find_prose_rows(lines)
        for line, is_prose in zip(lines, prose_mask):
            if not is_prose:
                continue
            cleaned = _TITLE_CLEAN_RE.sub("", line).strip()
            # Strip trailing ATX `#` markers if present
            cleaned = re.sub(r"\s+#+\s*$", "", cleaned).strip()
            if not cleaned or set(cleaned) <= {"-", "=", "_", "*"}:
                continue
            collapsed = re.sub(r"\s+", " ", cleaned)
            if len(collapsed) > max_chars:
                return collapsed[: max(1, max_chars - 1)].rstrip() + "…"
            return collapsed

    if fallback_path:
        stem = os.path.splitext(os.path.basename(fallback_path))[0].strip()
        if stem:
            return stem

    return UNTITLED_FALLBACK


class StickyStateStore:
    """Crash-safe JSON store for Sticky Note window rects, pin states, and history."""

    def __init__(
        self,
        storage_path: str,
        *,
        max_notes: int = DEFAULT_MAX_RECENT_NOTES,
    ) -> None:
        self.storage_path = storage_path
        self.max_notes = max(1, int(max_notes))
        self._loaded = False
        self._notes: dict[str, NoteRecord] = {}

    def _ensure_loaded(self) -> None:
        if self._loaded:
            return
        self._loaded = True
        self._notes.clear()

        if not os.path.isfile(self.storage_path):
            return

        try:
            with open(self.storage_path, "r", encoding="utf-8") as fh:
                raw = json.load(fh)
        except (OSError, ValueError, TypeError):
            return

        if not isinstance(raw, dict):
            return
        raw_notes = raw.get("notes")
        if not isinstance(raw_notes, dict):
            return

        for key, item in raw_notes.items():
            if not isinstance(key, str) or not isinstance(item, dict):
                continue
            path = item.get("path")
            if not isinstance(path, str) or not path.strip():
                continue
            title = item.get("title")
            if not isinstance(title, str) or not title.strip():
                title = extract_note_title("", fallback_path=path)
            rect = Rect.from_dict(item.get("rect"))
            pinned = bool(item.get("pinned", False))
            updated_at = item.get("updated_at", 0)
            if not isinstance(updated_at, int) or isinstance(updated_at, bool):
                updated_at = 0

            canon_key = normalize_file_key(path)
            self._notes[canon_key] = NoteRecord(
                key=canon_key,
                path=path,
                title=title,
                rect=rect,
                pinned=pinned,
                updated_at=updated_at,
            )

    def _prune_and_save(self) -> None:
        if len(self._notes) > self.max_notes:
            ordered = sorted(
                self._notes.values(),
                key=lambda rec: rec.updated_at,
                reverse=True,
            )
            self._notes = {rec.key: rec for rec in ordered[: self.max_notes]}

        payload = {
            "version": SCHEMA_VERSION,
            "notes": {
                rec.key: {
                    "path": rec.path,
                    "title": rec.title,
                    "rect": rec.rect.to_dict() if rec.rect is not None else None,
                    "pinned": rec.pinned,
                    "updated_at": rec.updated_at,
                }
                for rec in self._notes.values()
            },
        }

        parent_dir = os.path.dirname(self.storage_path)
        try:
            if parent_dir:
                os.makedirs(parent_dir, exist_ok=True)
            fd, tmp_path = tempfile.mkstemp(
                prefix=".sticky_state_",
                suffix=".tmp",
                dir=parent_dir or None,
            )
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as fh:
                    json.dump(payload, fh, ensure_ascii=False, indent=2)
                    fh.write("\n")
                os.replace(tmp_path, self.storage_path)
            except Exception:
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass
        except OSError:
            pass

    def get_note(self, path: str) -> NoteRecord | None:
        if not path:
            return None
        self._ensure_loaded()
        return self._notes.get(normalize_file_key(path))

    def upsert_note(
        self,
        path: str,
        *,
        title: str | None = None,
        rect: Rect | None = None,
        pinned: bool | None = None,
        now: int | None = None,
    ) -> NoteRecord:
        self._ensure_loaded()
        key = normalize_file_key(path)
        prev = self._notes.get(key)

        resolved_title = (
            title.strip()
            if isinstance(title, str) and title.strip()
            else (
                prev.title
                if prev is not None
                else extract_note_title("", fallback_path=path)
            )
        )
        resolved_rect = rect if rect is not None else (prev.rect if prev else None)
        resolved_pinned = (
            bool(pinned)
            if pinned is not None
            else (prev.pinned if prev is not None else False)
        )
        ts = int(time.time()) if now is None else int(now)

        rec = NoteRecord(
            key=key,
            path=path,
            title=resolved_title,
            rect=resolved_rect,
            pinned=resolved_pinned,
            updated_at=ts,
        )
        self._notes[key] = rec
        self._prune_and_save()
        return rec

    def remove_note(self, path: str) -> None:
        if not path:
            return
        self._ensure_loaded()
        if self._notes.pop(normalize_file_key(path), None) is not None:
            self._prune_and_save()

    def list_recent(self, *, existing_only: bool = True) -> list[NoteRecord]:
        self._ensure_loaded()
        records = sorted(
            self._notes.values(),
            key=lambda rec: rec.updated_at,
            reverse=True,
        )
        if not existing_only:
            return records
        return [rec for rec in records if os.path.isfile(rec.path)]
