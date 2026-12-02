"""Unit tests for `MarkdownSticky.core.toolbar_engine`."""

from __future__ import annotations

import unittest

from core.toolbar_engine import (
    DEFAULT_BUTTONS,
    StickyButtonSpec,
    build_toolbar_html,
    compute_toolbar_signature,
    normalize_buttons,
    parse_action_href,
)


class TestToolbarEngine(unittest.TestCase):
    def test_normalize_buttons_defaults_and_custom(self) -> None:
        self.assertEqual(normalize_buttons(None), DEFAULT_BUTTONS)
        self.assertEqual(normalize_buttons("invalid"), DEFAULT_BUTTONS)
        self.assertEqual(normalize_buttons([]), ())

        custom = normalize_buttons(
            [
                "pin",
                {"action": "list", "label": "便签箱"},
                {"action": "pin", "label": "重复忽略"},
                {"action": "unknown", "label": "无效"},
            ]
        )
        self.assertEqual(
            custom,
            (
                StickyButtonSpec("pin", "置顶"),
                StickyButtonSpec("list", "便签箱"),
            ),
        )

    def test_href_parsers(self) -> None:
        self.assertEqual(parse_action_href("sticky:pin"), "pin")
        self.assertEqual(parse_action_href("sticky:list"), "list")
        self.assertIsNone(parse_action_href("sticky:bogus"))
        self.assertIsNone(parse_action_href("other:pin"))
        self.assertIsNone(parse_action_href(None))

    def test_build_toolbar_html(self) -> None:
        html_out = build_toolbar_html(DEFAULT_BUTTONS, active_actions={"pin"})
        self.assertIn('class="btn-active" href="sticky:pin">置顶</a>', html_out)
        self.assertIn('class="btn" href="sticky:new">新建</a>', html_out)
        self.assertIn("&nbsp;·&nbsp;", html_out)
        self.assertEqual(build_toolbar_html(()), "")

    def test_toolbar_signature_distinguishes_pin_state(self) -> None:
        sig_unpinned = compute_toolbar_signature(
            enabled=True,
            show_toolbar=True,
            buttons=DEFAULT_BUTTONS,
            active_actions=(),
            separator=" · ",
            annotation_color="transparent",
        )
        sig_pinned = compute_toolbar_signature(
            enabled=True,
            show_toolbar=True,
            buttons=DEFAULT_BUTTONS,
            active_actions=("pin",),
            separator=" · ",
            annotation_color="transparent",
        )
        self.assertNotEqual(sig_unpinned, sig_pinned)


if __name__ == "__main__":
    unittest.main()
