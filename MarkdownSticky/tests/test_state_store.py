"""Unit tests for `MarkdownSticky.core.state_store`."""

from __future__ import annotations

import os
import tempfile
import unittest

from core.state_store import StickyStateStore, extract_note_title
from core.window_layout import Rect


class TestStateStore(unittest.TestCase):
    def test_extract_note_title(self) -> None:
        self.assertEqual(
            extract_note_title("---\ntitle: meta\n---\n\n# 周五发版清单 ##\n- [ ] A"),
            "周五发版清单",
        )
        self.assertEqual(
            extract_note_title("- [x] 买咖啡和牛奶\n第二行"),
            "买咖啡和牛奶",
        )
        self.assertEqual(
            extract_note_title("", fallback_path="/tmp/sprint-notes.md"),
            "sprint-notes",
        )
        self.assertEqual(extract_note_title("   \n---\n"), "未命名便签")
        long_title = extract_note_title("# " + "甲" * 80, max_chars=20)
        self.assertEqual(len(long_title), 20)
        self.assertTrue(long_title.endswith("…"))

    def test_persistence_roundtrip_and_lru_pruning(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store_file = os.path.join(tmp, "state_v1.json")
            n1 = os.path.join(tmp, "a.md")
            n2 = os.path.join(tmp, "b.md")
            n3 = os.path.join(tmp, "c.md")
            for p in (n1, n2):
                with open(p, "w", encoding="utf-8") as fh:
                    fh.write("# Note\n")

            store = StickyStateStore(store_file, max_notes=2)
            rc = Rect(x=300, y=100, width=380, height=460)
            store.upsert_note(n1, title="Note A", rect=rc, pinned=True, now=100)
            store.upsert_note(n2, title="Note B", pinned=False, now=200)
            # Partial update preserves rect & pinned when omitted
            store.upsert_note(n1, title="Note A Updated", now=300)

            reloaded = StickyStateStore(store_file, max_notes=2)
            rec_a = reloaded.get_note(n1)
            assert rec_a is not None
            self.assertEqual(rec_a.title, "Note A Updated")
            self.assertEqual(rec_a.rect, rc)
            self.assertTrue(rec_a.pinned)

            # Adding 3rd note evicts oldest (`n2` at ts=200 < `n1` at ts=300)
            reloaded.upsert_note(n3, title="Missing File Note", now=400)
            self.assertIsNone(reloaded.get_note(n2))

            # `existing_only=True` hides `n3` because `c.md` does not exist on disk
            existing = reloaded.list_recent(existing_only=True)
            self.assertEqual([r.title for r in existing], ["Note A Updated"])
            all_notes = reloaded.list_recent(existing_only=False)
            self.assertEqual(len(all_notes), 2)

    def test_corrupt_json_graceful_recovery(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store_file = os.path.join(tmp, "broken.json")
            with open(store_file, "w", encoding="utf-8") as fh:
                fh.write("{not valid json")
            store = StickyStateStore(store_file)
            self.assertEqual(store.list_recent(existing_only=False), [])


if __name__ == "__main__":
    unittest.main()
