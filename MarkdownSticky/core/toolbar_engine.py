"""Pure-Python minihtml renderer for the MarkdownSticky top-right toolbar."""

from __future__ import annotations

import html
from dataclasses import dataclass
from typing import Any, Collection, Sequence

VALID_ACTIONS: frozenset[str] = frozenset({"pin", "new", "list", "save"})

DEFAULT_LABELS: dict[str, str] = {
    "pin": "置顶",
    "new": "新建",
    "list": "列表",
    "save": "保存",
}

HREF_ACTION_PREFIX = "sticky:"
DEFAULT_SEPARATOR = " · "
DEFAULT_ANNOTATION_COLOR = "transparent"


@dataclass(frozen=True)
class StickyButtonSpec:
    """Single clickable entry rendered in the Sticky Note top-right toolbar."""

    action: str
    label: str


DEFAULT_BUTTONS: tuple[StickyButtonSpec, ...] = (
    StickyButtonSpec("pin", DEFAULT_LABELS["pin"]),
    StickyButtonSpec("new", DEFAULT_LABELS["new"]),
    StickyButtonSpec("list", DEFAULT_LABELS["list"]),
)


def normalize_buttons(raw: Any) -> tuple[StickyButtonSpec, ...]:
    """Validate and normalize user-configured Sticky Note toolbar buttons."""
    if raw is None or not isinstance(raw, (list, tuple)):
        return DEFAULT_BUTTONS

    result: list[StickyButtonSpec] = []
    seen: set[str] = set()

    for entry in raw:
        action: str | None = None
        label: str | None = None

        if isinstance(entry, str):
            action = entry.strip()
        elif isinstance(entry, dict):
            raw_action = entry.get("action")
            if isinstance(raw_action, str):
                action = raw_action.strip()
            raw_label = entry.get("label")
            if isinstance(raw_label, str):
                label = raw_label.strip()

        if not action or action not in VALID_ACTIONS or action in seen:
            continue

        resolved_label = label or DEFAULT_LABELS[action]
        seen.add(action)
        result.append(StickyButtonSpec(action=action, label=resolved_label))

    return tuple(result)


def parse_action_href(href: str | None) -> str | None:
    """Extract a validated toolbar action key from a minihtml href."""
    if not isinstance(href, str) or not href.startswith(HREF_ACTION_PREFIX):
        return None
    action = href[len(HREF_ACTION_PREFIX) :].strip()
    return action if action in VALID_ACTIONS else None


def _escape_separator(separator: str) -> str:
    escaped = html.escape(separator, quote=True)
    return escaped.replace(" ", "&nbsp;")


def build_toolbar_html(
    buttons: Sequence[StickyButtonSpec],
    *,
    active_actions: Collection[str] = (),
    separator: str = DEFAULT_SEPARATOR,
) -> str:
    """Render a compact, theme-adaptive minihtml string for ST4 annotations."""
    if not buttons:
        return ""

    active_set = set(active_actions)
    sep_text = separator if isinstance(separator, str) else DEFAULT_SEPARATOR
    sep_html = f'<span class="sep">{_escape_separator(sep_text)}</span>'

    parts: list[str] = []
    for btn in buttons:
        css_class = "btn-active" if btn.action in active_set else "btn"
        href = html.escape(f"{HREF_ACTION_PREFIX}{btn.action}", quote=True)
        label = html.escape(btn.label, quote=True)
        parts.append(f'<a class="{css_class}" href="{href}">{label}</a>')

    links_html = sep_html.join(parts)
    return (
        '<body id="markdown-sticky-toolbar">'
        "<style>"
        "body { margin: 0; padding: 0; }"
        "a.btn { color: color(var(--foreground) alpha(0.72)); text-decoration: none; }"
        "a.btn-active { color: var(--bluish); text-decoration: none; font-weight: bold; }"
        "span.sep { color: color(var(--foreground) alpha(0.32)); }"
        "</style>"
        f"{links_html}"
        "</body>"
    )


def compute_toolbar_signature(
    *,
    enabled: bool,
    show_toolbar: bool,
    buttons: tuple[StickyButtonSpec, ...],
    active_actions: Collection[str],
    separator: str,
    annotation_color: str,
) -> tuple[Any, ...]:
    """Return a hashable signature used to skip redundant `add_regions` calls."""
    return (
        bool(enabled),
        bool(show_toolbar),
        buttons,
        frozenset(active_actions),
        separator,
        annotation_color,
    )
