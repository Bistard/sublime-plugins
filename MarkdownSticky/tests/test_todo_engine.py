"""Unit tests for `MarkdownSticky.core.todo_engine`."""

from __future__ import annotations

import unittest

from core.todo_engine import (
    TextEdit,
    compute_toggle_edits,
    parse_todo_items,
)


def _apply_edits(text: str, edits: tuple[TextEdit, ...]) -> str:
    buf = text
    for ed in reversed(edits):
        buf = buf[: ed.start] + ed.replacement + buf[ed.end :]
    return buf


class TestTodoEngine(unittest.TestCase):
    def test_parse_todo_items_and_completed_spans(self) -> None:
        doc = (
            "# 今日待办\n"
            "- [ ] 买牛奶\n"
            "- [x] 整理周报  \n"
            "    * [X] 嵌套已完成\n"
            "> + [x] 引用内完成项\n"
            "- [x]   \n"
        )
        items = parse_todo_items(doc)
        self.assertEqual(len(items), 5)

        self.assertFalse(items[0].checked)
        self.assertIsNone(items[0].completed_text_span)

        self.assertTrue(items[1].checked)
        s1 = items[1].completed_text_span
        self.assertIsNotNone(s1)
        assert s1 is not None
        self.assertEqual(doc[s1[0] : s1[1]], "整理周报")

        self.assertTrue(items[2].checked)
        s2 = items[2].completed_text_span
        assert s2 is not None
        self.assertEqual(doc[s2[0] : s2[1]], "嵌套已完成")

        self.assertTrue(items[3].checked)
        s3 = items[3].completed_text_span
        assert s3 is not None
        self.assertEqual(doc[s3[0] : s3[1]], "引用内完成项")

        # Empty completed task has no wavy text span
        self.assertTrue(items[4].checked)
        self.assertIsNone(items[4].completed_text_span)

    def test_ignores_frontmatter_code_fences_and_html_comments(self) -> None:
        doc = (
            "---\n"
            "- [ ] frontmatter fake\n"
            "---\n"
            "- [ ] real task\n"
            "```markdown\n"
            "- [x] code fence fake\n"
            "```\n"
            "<!--\n"
            "- [ ] comment fake\n"
            "-->\n"
            "~~~\n"
            "- [ ] tilde fence fake\n"
            "~~~\n"
        )
        items = parse_todo_items(doc)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].row, 3)

        # Alt+D inside code fence should be a no-op
        fence_offset = doc.index("code fence fake")
        plan = compute_toggle_edits(doc, [(fence_offset, fence_offset)])
        self.assertEqual(plan.edits, ())

    def test_single_line_toggle_states(self) -> None:
        # Unchecked -> Checked -> Unchecked
        t0 = "- [ ] 写单测"
        p1 = compute_toggle_edits(t0, [(2, 2)])
        t1 = _apply_edits(t0, p1.edits)
        self.assertEqual(t1, "- [x] 写单测")

        p2 = compute_toggle_edits(t1, [(2, 2)])
        t2 = _apply_edits(t1, p2.edits)
        self.assertEqual(t2, "- [ ] 写单测")

    def test_single_line_plain_text_and_list_conversion(self) -> None:
        # Plain text preserves indent and shifts cursor onto text
        t0 = "    买牛奶"
        caret = 4  # right before '买'
        plan = compute_toggle_edits(t0, [(caret, caret)])
        t1 = _apply_edits(t0, plan.edits)
        self.assertEqual(t1, "    - [ ] 买牛奶")
        self.assertEqual(plan.new_selections, ((10, 10),))

        # Ordered list converts to `- [ ] `
        lo = "  12. 检查配置"
        p_lo = compute_toggle_edits(lo, [(6, 6)])
        self.assertEqual(_apply_edits(lo, p_lo.edits), "  - [ ] 检查配置")

        # Unordered `*` list keeps `*` bullet
        lu = "* 检查配置"
        p_lu = compute_toggle_edits(lu, [(2, 2)])
        self.assertEqual(_apply_edits(lu, p_lu.edits), "* [ ] 检查配置")

        # Blank line inserts `- [ ] ` and places caret at end
        blank = "  "
        p_blank = compute_toggle_edits(blank, [(0, 0)])
        self.assertEqual(_apply_edits(blank, p_blank.edits), "  - [ ] ")
        self.assertEqual(p_blank.new_selections, ((8, 8),))

    def test_multiline_batch_progression_and_col0_boundary(self) -> None:
        doc = "第一项\n\n第二项\n第三项"
        # Select first two content lines ending right at column 0 of line 3 ("第三项")
        col0_third = doc.index("第三项")
        p1 = compute_toggle_edits(doc, [(0, col0_third)])
        step1 = _apply_edits(doc, p1.edits)
        self.assertEqual(step1, "- [ ] 第一项\n\n- [ ] 第二项\n第三项")

        # Second Alt+D over the same two task lines checks both
        col0_third_2 = step1.index("第三项")
        p2 = compute_toggle_edits(step1, [(0, col0_third_2)])
        step2 = _apply_edits(step1, p2.edits)
        self.assertEqual(step2, "- [x] 第一项\n\n- [x] 第二项\n第三项")

        # Third Alt+D unchecks both
        col0_third_3 = step2.index("第三项")
        p3 = compute_toggle_edits(step2, [(0, col0_third_3)])
        step3 = _apply_edits(step2, p3.edits)
        self.assertEqual(step3, "- [ ] 第一项\n\n- [ ] 第二项\n第三项")

    def test_mixed_checked_and_unchecked_checks_all_first(self) -> None:
        doc = "- [x] A\n- [ ] B"
        plan = compute_toggle_edits(doc, [(0, len(doc))])
        self.assertEqual(_apply_edits(doc, plan.edits), "- [x] A\n- [x] B")


if __name__ == "__main__":
    unittest.main()
