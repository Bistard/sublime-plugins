"""Structure-aware Markdown task-list parser and toggle engine (pure Python).

Handles:
1. Discovering `- [ ]` / `- [x]` task items while skipping YAML/TOML
   frontmatter, fenced code blocks (```` ``` ```` / ```` ~~~ ````), and HTML
   block comments (`<!-- ... -->`).
2. Computing single-cursor and multi-selection `Alt+D` toggle edits:
   - Unchecked `- [ ]` <-> Checked `- [x]`
   - Plain list item (`- foo`, `1. foo`) -> `- [ ] foo`
   - Plain text line (`买牛奶`) -> `- [ ] 买牛奶` (preserving indent & `> `)
   - Blank line -> `- [ ] ` with caret placed at end
   - Multi-line smart batching: converts non-task lines to `- [ ]` first; if all
     non-blank lines are already tasks, checks all if any are unchecked, else
     unchecks all.
3. Computing completed-task wavy underline spans.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Sequence

_FENCE_OPEN_RE = re.compile(r"^\s*(?:>\s*)*(`{3,}|~{3,})")
_TASK_LINE_RE = re.compile(
    r"^(?P<prefix>[ \t]*(?:>[ \t]*)*)"
    r"(?P<bullet>[-*+])"
    r"(?P<sp1>[ \t]+)"
    r"\[(?P<state>[ xX])\]"
    r"(?:(?P<sp2>[ \t]+)(?P<body>.*)|(?P<trailing>[ \t]*))$"
)
_PLAIN_LIST_RE = re.compile(
    r"^(?P<prefix>[ \t]*(?:>[ \t]*)*)"
    r"(?P<marker>(?:[-*+]|\d+[.)]))"
    r"(?P<sp>[ \t]+)"
    r"(?P<body>.*)$"
)
_LEADING_PREFIX_RE = re.compile(r"^(?P<prefix>[ \t]*(?:>[ \t]*)*)(?P<rest>.*)$")


@dataclass(frozen=True)
class TodoItem:
    """Parsed Markdown task list item on a single line."""

    row: int
    line_start: int
    line_end: int
    checked: bool
    bracket_start: int
    bracket_end: int
    state_offset: int
    completed_text_span: tuple[int, int] | None


@dataclass(frozen=True)
class TextEdit:
    """Half-open character range replacement `[start, end) -> replacement`."""

    start: int
    end: int
    replacement: str


@dataclass(frozen=True)
class TogglePlan:
    """Result of computing a single-line or multi-line Todo toggle."""

    edits: tuple[TextEdit, ...]
    new_selections: tuple[tuple[int, int], ...] | None = None


def compute_line_starts(lines: Sequence[str]) -> list[int]:
    """Return buffer character start offsets for each line in ``lines``."""
    starts: list[int] = []
    pos = 0
    last = len(lines) - 1
    for idx, line in enumerate(lines):
        starts.append(pos)
        pos += len(line) + (1 if idx < last else 0)
    return starts


def line_index_at(line_starts: Sequence[int], offset: int) -> int:
    """Binary-search the 0-based line index containing ``offset``."""
    if not line_starts:
        return 0
    lo, hi = 0, len(line_starts) - 1
    while lo <= hi:
        mid = (lo + hi) // 2
        if line_starts[mid] <= offset:
            lo = mid + 1
        else:
            hi = mid - 1
    return max(0, hi)


def find_prose_rows(lines: Sequence[str]) -> list[bool]:
    """Return a boolean mask marking lines outside frontmatter, fences, and HTML comments."""
    n = len(lines)
    is_prose = [True] * n
    if n == 0:
        return is_prose

    idx = 0
    # Detect optional YAML (`---`) or TOML (`+++`) frontmatter starting on line 0
    first_stripped = lines[0].strip()
    if first_stripped in ("---", "+++"):
        delim = first_stripped
        close_idx: int | None = None
        for scan in range(1, n):
            candidate = lines[scan].strip()
            if candidate == delim or (delim == "---" and candidate == "..."):
                close_idx = scan
                break
        if close_idx is not None:
            for k in range(0, close_idx + 1):
                is_prose[k] = False
            idx = close_idx + 1

    fence_char: str | None = None
    fence_len = 0
    in_html_comment = False

    while idx < n:
        line = lines[idx]

        if fence_char is not None:
            is_prose[idx] = False
            stripped = re.sub(r"^\s*(?:>\s*)*", "", line).strip()
            if (
                len(stripped) >= fence_len
                and all(ch == fence_char for ch in stripped)
            ):
                fence_char = None
                fence_len = 0
            idx += 1
            continue

        if in_html_comment:
            is_prose[idx] = False
            if "-->" in line:
                in_html_comment = False
            idx += 1
            continue

        m_fence = _FENCE_OPEN_RE.match(line)
        if m_fence:
            marker = m_fence.group(1)
            # Backtick info strings cannot contain backticks in CommonMark
            rest = line[m_fence.end() :]
            if marker[0] == "~" or "`" not in rest:
                is_prose[idx] = False
                fence_char = marker[0]
                fence_len = len(marker)
                idx += 1
                continue

        stripped_leading = re.sub(r"^\s*(?:>\s*)*", "", line)
        if stripped_leading.startswith("<!--"):
            is_prose[idx] = False
            if "-->" not in stripped_leading[4:]:
                in_html_comment = True
            idx += 1
            continue

        idx += 1

    return is_prose


def _parse_task_on_line(row: int, line_start: int, line: str) -> TodoItem | None:
    m = _TASK_LINE_RE.match(line)
    if not m:
        return None

    prefix = m.group("prefix")
    bullet = m.group("bullet")
    sp1 = m.group("sp1")
    state_ch = m.group("state")
    checked = state_ch in ("x", "X")

    bracket_rel = len(prefix) + len(bullet) + len(sp1)
    bracket_start = line_start + bracket_rel
    state_offset = bracket_start + 1
    bracket_end = bracket_start + 3

    completed_span: tuple[int, int] | None = None
    body = m.group("body")
    if checked and body is not None:
        lstripped = body.lstrip(" \t")
        if lstripped:
            lead_trim = len(body) - len(lstripped)
            rstripped = lstripped.rstrip(" \t\r")
            body_rel_start = m.start("body") + lead_trim
            body_rel_end = body_rel_start + len(rstripped)
            if body_rel_end > body_rel_start:
                completed_span = (line_start + body_rel_start, line_start + body_rel_end)

    return TodoItem(
        row=row,
        line_start=line_start,
        line_end=line_start + len(line),
        checked=checked,
        bracket_start=bracket_start,
        bracket_end=bracket_end,
        state_offset=state_offset,
        completed_text_span=completed_span,
    )


def parse_todo_items(text: str) -> list[TodoItem]:
    """Parse all Markdown task items outside code blocks, frontmatter, and HTML comments."""
    if not text:
        return []
    lines = text.split("\n")
    starts = compute_line_starts(lines)
    prose_mask = find_prose_rows(lines)

    items: list[TodoItem] = []
    for row, (line, is_prose) in enumerate(zip(lines, prose_mask)):
        if not is_prose:
            continue
        item = _parse_task_on_line(row, starts[row], line)
        if item is not None:
            items.append(item)
    return items


def _selected_rows(
    lines: Sequence[str],
    starts: Sequence[int],
    selections: Sequence[tuple[int, int]],
) -> list[int]:
    rows_seen: set[int] = set()
    ordered: list[int] = []

    for raw_a, raw_b in selections:
        a, b = min(raw_a, raw_b), max(raw_a, raw_b)
        start_row = line_index_at(starts, a)
        if a == b:
            end_row = start_row
        else:
            end_row = line_index_at(starts, b)
            # Exclude trailing line if non-empty selection ends exactly at column 0
            if end_row > start_row and starts[end_row] == b:
                end_row -= 1

        for r in range(start_row, min(end_row + 1, len(lines))):
            if r not in rows_seen:
                rows_seen.add(r)
                ordered.append(r)

    ordered.sort()
    return ordered


def _classify_line(line: str) -> str:
    if _TASK_LINE_RE.match(line):
        state = _TASK_LINE_RE.match(line).group("state")  # type: ignore[union-attr]
        return "checked" if state in ("x", "X") else "unchecked"

    m_lead = _LEADING_PREFIX_RE.match(line)
    rest = m_lead.group("rest") if m_lead else line
    if not rest.strip():
        return "blank"

    if _PLAIN_LIST_RE.match(line):
        return "list_item"

    return "plain_text"


def _convert_line_to_unchecked(line_start: int, line: str) -> TextEdit:
    """Convert a plain-text, list-item, or blank line into an unchecked task line."""
    m_list = _PLAIN_LIST_RE.match(line)
    if m_list:
        prefix = m_list.group("prefix")
        marker = m_list.group("marker")
        sp = m_list.group("sp")
        bullet = marker if marker in ("-", "*", "+") else "-"
        edit_start = line_start + len(prefix)
        edit_end = edit_start + len(marker) + len(sp)
        return TextEdit(edit_start, edit_end, f"{bullet} [ ] ")

    m_lead = _LEADING_PREFIX_RE.match(line)
    prefix = m_lead.group("prefix") if m_lead else ""
    rest = m_lead.group("rest") if m_lead else line
    if not rest.strip():
        # Blank or quote-only line: replace trailing spaces after quote/indent cleanly
        if ">" in prefix:
            norm_prefix = re.sub(r">\s*$", "> ", prefix)
            return TextEdit(line_start, line_start + len(line), f"{norm_prefix}- [ ] ")
        return TextEdit(line_start, line_start + len(line), f"{prefix}- [ ] ")

    insert_at = line_start + len(prefix)
    return TextEdit(insert_at, insert_at, "- [ ] ")


def _adjust_offset_after_edits(pt: int, edits: Sequence[TextEdit]) -> int:
    delta = 0
    for ed in edits:
        if ed.end <= pt:
            delta += len(ed.replacement) - (ed.end - ed.start)
        elif ed.start < pt < ed.end:
            return ed.start + delta + len(ed.replacement)
    return pt + delta


def compute_toggle_edits(
    text: str,
    selections: Sequence[tuple[int, int]],
) -> TogglePlan:
    """Compute atomic edits for `Alt+D` (`markdown_sticky_toggle_todo`)."""
    if not selections:
        return TogglePlan(edits=())

    lines = text.split("\n")
    starts = compute_line_starts(lines)
    prose_mask = find_prose_rows(lines)

    candidate_rows = [
        r for r in _selected_rows(lines, starts, selections) if prose_mask[r]
    ]
    if not candidate_rows:
        return TogglePlan(edits=())

    kinds = {r: _classify_line(lines[r]) for r in candidate_rows}

    # Single-line behavior
    if len(candidate_rows) == 1:
        row = candidate_rows[0]
        kind = kinds[row]
        line = lines[row]
        lstart = starts[row]

        if kind in ("unchecked", "checked"):
            item = _parse_task_on_line(row, lstart, line)
            assert item is not None
            new_ch = "x" if kind == "unchecked" else " "
            edit = TextEdit(item.state_offset, item.state_offset + 1, new_ch)
            return TogglePlan(edits=(edit,))

        edit = _convert_line_to_unchecked(lstart, line)
        if kind == "blank":
            caret = edit.start + len(edit.replacement)
            return TogglePlan(edits=(edit,), new_selections=((caret, caret),))

        raw_a, raw_b = selections[0]
        # If empty cursor sat at or after insertion point (e.g. column 0 of plain text),
        # advance it past `- [ ] ` so the user stays on the text rather than before `-`.
        if raw_a == raw_b and raw_a == edit.start and edit.start == edit.end:
            moved = raw_a + len(edit.replacement)
            return TogglePlan(edits=(edit,), new_selections=((moved, moved),))
        new_a = _adjust_offset_after_edits(raw_a, (edit,))
        new_b = _adjust_offset_after_edits(raw_b, (edit,))
        return TogglePlan(edits=(edit,), new_selections=((new_a, new_b),))

    # Multi-line behavior
    non_blank_rows = [r for r in candidate_rows if kinds[r] != "blank"]
    active_rows = non_blank_rows if non_blank_rows else candidate_rows

    has_non_task = any(
        kinds[r] in ("plain_text", "list_item", "blank") for r in active_rows
    )
    edits: list[TextEdit] = []

    if has_non_task:
        for r in active_rows:
            if kinds[r] in ("plain_text", "list_item", "blank"):
                edits.append(_convert_line_to_unchecked(starts[r], lines[r]))
        return TogglePlan(edits=tuple(edits))

    # Every active row is already a task item: check all if any unchecked, else uncheck all
    target_char = "x" if any(kinds[r] == "unchecked" for r in active_rows) else " "
    for r in active_rows:
        item = _parse_task_on_line(r, starts[r], lines[r])
        if item is not None:
            current_char = "x" if item.checked else " "
            if current_char != target_char:
                edits.append(
                    TextEdit(item.state_offset, item.state_offset + 1, target_char)
                )

    return TogglePlan(edits=tuple(edits))
