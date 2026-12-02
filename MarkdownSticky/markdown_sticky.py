"""Sublime Text 4 entrypoint for MarkdownSticky.

Provides:
1. Chromeless standalone Sticky Note mini-windows backed by Sublime Text's native
   Markdown editor (`MarkdownFlow` & `MarkdownFold` compatible) plus zero-dep
   Win32 `ctypes` window control (`HWND_TOPMOST`, compact sizing, DPI-aware
   monitor clamping, multi-window cascading, and opacity).
2. Frictionless in-memory scratch lifecycle (`Ctrl+Alt+N`): empty notes close
   silently; non-empty unsaved notes prompt on close and survive restarts via
   `hot_exit`; once saved to a user-chosen path (`Ctrl+S`), debounced auto-save
   persists edits quietly.
3. Top-right line-1 Sticky Note mini-toolbar (`置顶 · 新建 · 列表`) and Quick Panel
   note switcher / history recall.
4. Markdown-wide Todo workflow: `Alt+D` smart toggle and muted grey + wavy
   underline styling on `- [x]` items without mutating underlying Markdown text.
"""

from __future__ import annotations

import os
from typing import Any

import sublime
import sublime_plugin

from .core.state_store import (
    DEFAULT_MAX_RECENT_NOTES,
    StickyStateStore,
    extract_note_title,
    normalize_file_key,
)
from .core.todo_engine import (
    compute_toggle_edits,
    parse_todo_items,
)
from .core.toolbar_engine import (
    DEFAULT_ANNOTATION_COLOR,
    DEFAULT_SEPARATOR,
    StickyButtonSpec,
    build_toolbar_html,
    compute_toolbar_signature,
    normalize_buttons,
    parse_action_href,
)
from .core.win32_bridge import Win32WindowController, clamp_opacity
from .core.window_layout import (
    DEFAULT_HEIGHT_DIP,
    DEFAULT_STICKY_FONT_SIZE,
    DEFAULT_WIDTH_DIP,
    MIN_WINDOW_HEIGHT,
    MIN_WINDOW_WIDTH,
    USER_DEFAULT_SCREEN_DPI,
    Rect,
    clamp_rect_to_work_area,
    compute_initial_rect,
    normalize_sticky_font_size,
    scale_dip_to_px,
    step_sticky_font_size,
)

SETTINGS_FILE = "MarkdownSticky.sublime-settings"
SETTINGS_CHANGE_KEY = "markdown_sticky.settings"

BUILTIN_MARKDOWN_SYNTAX = "Packages/Markdown/Markdown.sublime-syntax"
STICKY_MARKDOWN_SYNTAX = "Packages/MarkdownSticky/MarkdownSticky.sublime-syntax"
MARKDOWN_SELECTOR = "text.html.markdown"
GLANCE_ROLE_KEY = "mdglance.role"

VIEW_FLAG_STICKY = "markdown_sticky_note"
VIEW_FLAG_PINNED = "markdown_sticky_pinned"
VIEW_FLAG_SYNTAX_MANAGED = "markdown_sticky_syntax_managed"
VIEW_FLAG_FONT_MANAGED = "markdown_sticky_font_managed"
VIEW_FLAG_SCHEME_MANAGED = "markdown_sticky_scheme_managed"

REGION_KEY_TOOLBAR = "markdown_sticky.toolbar"
REGION_KEY_TODO_DONE = "markdown_sticky.todo_done"
LEGACY_PHANTOM_KEY_TODO = "markdown_sticky.todo_checkboxes"

TODO_REFRESH_DEBOUNCE_MS = 35
DEFAULT_AUTOSAVE_DELAY_MS = 500
DEFAULT_MAX_TODO_FILE_SIZE = 500_000
FALLBACK_WORK_AREA = Rect(x=0, y=0, width=1920, height=1040)

_win32 = Win32WindowController()
_store: StickyStateStore | None = None

_last_todo_sig: dict[int, tuple[Any, ...]] = {}
_last_toolbar_sig: dict[int, tuple[Any, ...]] = {}
_pending_todo_seq: dict[int, int] = {}
_pending_autosave_seq: dict[int, int] = {}
_window_pinned: dict[int, bool] = {}
_window_opacity_applied: dict[int, float] = {}


# ── Settings & Persistence Helpers ──────────────────────────────────────────


def _settings() -> sublime.Settings:
    return sublime.load_settings(SETTINGS_FILE)


def _is_plugin_enabled(view: sublime.View | None = None) -> bool:
    if view is not None and view.is_valid():
        override = view.settings().get("markdown_sticky_enabled")
        if override is not None:
            return bool(override)
    return bool(_settings().get("enabled", True))


def _default_width_dip() -> int:
    val = _settings().get("default_width", DEFAULT_WIDTH_DIP)
    return val if isinstance(val, int) and val >= MIN_WINDOW_WIDTH else DEFAULT_WIDTH_DIP


def _default_height_dip() -> int:
    val = _settings().get("default_height", DEFAULT_HEIGHT_DIP)
    return val if isinstance(val, int) and val >= MIN_WINDOW_HEIGHT else DEFAULT_HEIGHT_DIP


def _default_always_on_top() -> bool:
    return bool(_settings().get("default_always_on_top", False))


def _window_opacity() -> float:
    return clamp_opacity(_settings().get("window_opacity", 1.0))


def _autosave_enabled() -> bool:
    return bool(_settings().get("autosave_enabled", True))


def _autosave_delay_ms() -> int:
    val = _settings().get("autosave_delay_ms", DEFAULT_AUTOSAVE_DELAY_MS)
    return val if isinstance(val, int) and val >= 100 else DEFAULT_AUTOSAVE_DELAY_MS


def _show_toolbar(view: sublime.View) -> bool:
    override = view.settings().get("markdown_sticky_show_toolbar")
    if override is not None:
        return bool(override)
    return bool(_settings().get("show_toolbar", True))


def _toolbar_separator() -> str:
    raw = _settings().get("toolbar_separator", DEFAULT_SEPARATOR)
    return raw if isinstance(raw, str) else DEFAULT_SEPARATOR


def _annotation_color() -> str:
    raw = _settings().get("annotation_color", DEFAULT_ANNOTATION_COLOR)
    return raw if isinstance(raw, str) and raw.strip() else DEFAULT_ANNOTATION_COLOR


def _configured_buttons() -> tuple[StickyButtonSpec, ...]:
    return normalize_buttons(_settings().get("buttons"))


def _todo_in_all_markdown() -> bool:
    return bool(_settings().get("todo_in_all_markdown", True))


def _style_completed_todo() -> bool:
    return bool(_settings().get("style_completed_todo", True))


def _max_todo_file_size() -> int:
    val = _settings().get("max_todo_file_size", DEFAULT_MAX_TODO_FILE_SIZE)
    return val if isinstance(val, int) and val > 0 else DEFAULT_MAX_TODO_FILE_SIZE


def _close_source_tab_on_pop_out() -> bool:
    return bool(_settings().get("close_source_tab_on_pop_out", True))


def _sticky_font_size() -> int | float | None:
    s = _settings()
    raw = (
        s.get("sticky_font_size")
        if s.has("sticky_font_size")
        else DEFAULT_STICKY_FONT_SIZE
    )
    return normalize_sticky_font_size(raw)


def _get_store() -> StickyStateStore:
    global _store
    max_notes = _settings().get("max_recent_notes", DEFAULT_MAX_RECENT_NOTES)
    if not isinstance(max_notes, int) or max_notes < 1:
        max_notes = DEFAULT_MAX_RECENT_NOTES
    if _store is None:
        cache_dir = os.path.join(sublime.cache_path(), "MarkdownSticky")
        _store = StickyStateStore(
            os.path.join(cache_dir, "state_v1.json"),
            max_notes=max_notes,
        )
    else:
        _store.max_notes = max_notes
    return _store


# ── View & Window Classification ────────────────────────────────────────────


def _is_sticky_view(view: sublime.View | None) -> bool:
    if not view or not view.is_valid():
        return False
    return bool(view.settings().get(VIEW_FLAG_STICKY, False))


def _is_sticky_window(window: sublime.Window | None) -> bool:
    if window is None or not window.is_valid():
        return False
    for view in window.views():
        if _is_sticky_view(view):
            return True
    return False


def _is_markdown_source_view(view: sublime.View | None) -> bool:
    if not view or not view.is_valid():
        return False
    if view.element() is not None:
        return False
    vs = view.settings()
    if vs.get("is_widget") or vs.get(GLANCE_ROLE_KEY):
        return False
    if view.size() == 0:
        syn = view.syntax()
        return bool(syn and syn.scope.startswith(MARKDOWN_SELECTOR))
    return bool(view.match_selector(0, MARKDOWN_SELECTOR))


def _is_todo_active_for_view(view: sublime.View | None) -> bool:
    if not _is_markdown_source_view(view):
        return False
    assert view is not None
    if not _is_plugin_enabled(view):
        return False
    if _is_sticky_view(view):
        return True
    return _todo_in_all_markdown()


def _get_hwnd(window: sublime.Window | None) -> int:
    if window is None or not window.is_valid():
        return 0
    hwnd_fn = getattr(window, "hwnd", None)
    if callable(hwnd_fn):
        try:
            val = hwnd_fn()
            return int(val) if isinstance(val, int) else 0
        except Exception:
            return 0
    return 0


def _is_window_pinned(window: sublime.Window | None) -> bool:
    if window is None or not window.is_valid():
        return False
    wid = window.id()
    if wid in _window_pinned:
        return _window_pinned[wid]
    hwnd = _get_hwnd(window)
    if hwnd and _win32.is_supported:
        live = _win32.is_pinned(hwnd)
        _window_pinned[wid] = live
        return live
    active = window.active_view()
    if active and active.is_valid():
        return bool(active.settings().get(VIEW_FLAG_PINNED, False))
    return False


# ── Syntax Management & View Styling ────────────────────────────────────────


def _sync_view_syntax(view: sublime.View) -> None:
    if not view.is_valid():
        return
    vs = view.settings()
    syn = view.syntax()
    current_path = syn.path if syn else ""

    want_derived = _is_todo_active_for_view(view) and _style_completed_todo()
    if want_derived:
        if current_path == BUILTIN_MARKDOWN_SYNTAX or (
            _is_sticky_view(view) and not current_path
        ):
            vs.set(VIEW_FLAG_SYNTAX_MANAGED, True)
            view.assign_syntax(STICKY_MARKDOWN_SYNTAX)
    else:
        if current_path == STICKY_MARKDOWN_SYNTAX and vs.get(VIEW_FLAG_SYNTAX_MANAGED):
            vs.erase(VIEW_FLAG_SYNTAX_MANAGED)
            view.assign_syntax(BUILTIN_MARKDOWN_SYNTAX)
        elif _is_sticky_view(view) and not current_path:
            view.assign_syntax(BUILTIN_MARKDOWN_SYNTAX)


def _apply_sticky_chrome(window: sublime.Window) -> None:
    if not window.is_valid():
        return
    window.set_menu_visible(False)
    window.set_tabs_visible(False)
    window.set_sidebar_visible(False)
    window.set_minimap_visible(False)
    window.set_status_bar_visible(False)


def _apply_sticky_view_settings(view: sublime.View, *, pinned: bool | None = None) -> None:
    if not view.is_valid():
        return
    vs = view.settings()
    vs.set(VIEW_FLAG_STICKY, True)
    if pinned is not None:
        vs.set(VIEW_FLAG_PINNED, bool(pinned))
    vs.set("markdown_glance_bar_enabled", False)
    vs.set("line_numbers", False)
    vs.set("gutter", False)
    vs.set("fold_buttons", False)
    vs.set("rulers", [])
    vs.set("word_wrap", True)
    vs.set("margin", 12)
    vs.set("scroll_past_end", False)

    font_size = _sticky_font_size() if _is_plugin_enabled(view) else None
    if font_size is not None:
        if vs.get("font_size") != font_size or not vs.get(VIEW_FLAG_FONT_MANAGED):
            vs.set("font_size", font_size)
            vs.set(VIEW_FLAG_FONT_MANAGED, True)
    elif vs.get(VIEW_FLAG_FONT_MANAGED):
        vs.erase("font_size")
        vs.erase(VIEW_FLAG_FONT_MANAGED)

    scheme = _settings().get("sticky_color_scheme") if _is_plugin_enabled(view) else None
    if isinstance(scheme, str) and scheme.strip():
        clean_scheme = scheme.strip()
        if vs.get("color_scheme") != clean_scheme or not vs.get(VIEW_FLAG_SCHEME_MANAGED):
            vs.set("color_scheme", clean_scheme)
            vs.set(VIEW_FLAG_SCHEME_MANAGED, True)
    elif vs.get(VIEW_FLAG_SCHEME_MANAGED):
        vs.erase("color_scheme")
        vs.erase(VIEW_FLAG_SCHEME_MANAGED)

    _sync_view_syntax(view)


def _sync_all_sticky_font_sizes() -> None:
    for win in sublime.windows():
        for view in win.views():
            if _is_sticky_view(view):
                _apply_sticky_view_settings(view)


def _adjust_sticky_font_size(
    delta: int | float,
    *,
    ref_view: sublime.View | None = None,
) -> None:
    s = _settings()
    current_raw = (
        s.get("sticky_font_size")
        if s.has("sticky_font_size")
        else DEFAULT_STICKY_FONT_SIZE
    )
    if ref_view is not None and ref_view.is_valid():
        fallback: Any = ref_view.settings().get("font_size", DEFAULT_STICKY_FONT_SIZE)
    else:
        fallback = sublime.load_settings("Preferences.sublime-settings").get(
            "font_size",
            DEFAULT_STICKY_FONT_SIZE,
        )

    new_size = step_sticky_font_size(current_raw, delta, fallback_size=fallback)
    s.set("sticky_font_size", new_size)
    sublime.save_settings(SETTINGS_FILE)
    _sync_all_sticky_font_sizes()
    sublime.status_message(f"MarkdownSticky: 便签字号 {new_size}")


def _reset_sticky_font_size() -> None:
    s = _settings()
    if s.has("default_sticky_font_size"):
        target = normalize_sticky_font_size(s.get("default_sticky_font_size"))
        if target is not None and target != DEFAULT_STICKY_FONT_SIZE:
            s.set("sticky_font_size", target)
            sublime.save_settings(SETTINGS_FILE)
            _sync_all_sticky_font_sizes()
            sublime.status_message(f"MarkdownSticky: 便签字号已重置为 {target}")
            return

    s.erase("sticky_font_size")
    sublime.save_settings(SETTINGS_FILE)
    _sync_all_sticky_font_sizes()
    sublime.status_message(
        f"MarkdownSticky: 便签字号已重置为 {DEFAULT_STICKY_FONT_SIZE}"
    )


def _sync_scratch_flag(view: sublime.View) -> None:
    """Keep empty unsaved Sticky Notes `scratch=True` so accidental opens close silently."""
    if not _is_sticky_view(view) or view.is_loading():
        return
    if view.file_name():
        if view.is_scratch():
            view.set_scratch(False)
        return
    want_scratch = view.size() == 0
    if view.is_scratch() != want_scratch:
        view.set_scratch(want_scratch)


# ── Toolbar & Todo Decorations ──────────────────────────────────────────────


def _clear_toolbar(view: sublime.View) -> None:
    _last_toolbar_sig.pop(view.id(), None)
    if view.is_valid():
        view.erase_regions(REGION_KEY_TOOLBAR)


def _is_toolbar_anchored_at_start(view: sublime.View) -> bool:
    regs = view.get_regions(REGION_KEY_TOOLBAR)
    if len(regs) != 1:
        return False
    row, _ = view.rowcol(regs[0].a)
    return row == 0


def _refresh_toolbar(view: sublime.View, *, force: bool = False) -> None:
    if not view or not view.is_valid():
        return
    if not _is_sticky_view(view) or not _is_plugin_enabled(view) or not _show_toolbar(view):
        _clear_toolbar(view)
        return

    buttons = _configured_buttons()
    if not buttons:
        _clear_toolbar(view)
        return

    pinned = _is_window_pinned(view.window())
    active_actions = ("pin",) if pinned else ()
    separator = _toolbar_separator()
    color = _annotation_color()

    sig = compute_toolbar_signature(
        enabled=True,
        show_toolbar=True,
        buttons=buttons,
        active_actions=active_actions,
        separator=separator,
        annotation_color=color,
    )
    vid = view.id()
    if not force and _last_toolbar_sig.get(vid) == sig and _is_toolbar_anchored_at_start(view):
        return

    html_body = build_toolbar_html(
        buttons,
        active_actions=active_actions,
        separator=separator,
    )
    if not html_body:
        _clear_toolbar(view)
        return

    view.add_regions(
        REGION_KEY_TOOLBAR,
        [sublime.Region(0, 0)],
        scope="",
        flags=sublime.RegionFlags.HIDE_ON_MINIMAP | sublime.RegionFlags.NO_UNDO,
        annotations=[html_body],
        annotation_color=color,
        on_navigate=lambda href, target=view: _on_toolbar_navigate(target, href),
    )
    _last_toolbar_sig[vid] = sig


def _clear_todo_decorations(view: sublime.View) -> None:
    vid = view.id()
    _last_todo_sig.pop(vid, None)
    if view.is_valid():
        view.erase_regions(REGION_KEY_TODO_DONE)
        view.erase_phantoms(LEGACY_PHANTOM_KEY_TODO)


def _point_strictly_inside_folds(pt: int, folds: list[tuple[int, int]]) -> bool:
    for a, b in folds:
        if a < pt < b:
            return True
    return False


def _refresh_todo_decorations_now(view: sublime.View, *, force: bool = False) -> None:
    if not view or not view.is_valid():
        return
    _sync_view_syntax(view)

    if (
        not _is_todo_active_for_view(view)
        or not _style_completed_todo()
        or view.size() > _max_todo_file_size()
    ):
        _clear_todo_decorations(view)
        return

    text = view.substr(sublime.Region(0, view.size()))
    items = parse_todo_items(text)
    done_spans = tuple(
        item.completed_text_span
        for item in items
        if item.completed_text_span is not None
    )

    vid = view.id()
    if not force and _last_todo_sig.get(vid) == done_spans:
        return
    _last_todo_sig[vid] = done_spans

    if done_spans:
        view.add_regions(
            REGION_KEY_TODO_DONE,
            [sublime.Region(a, b) for a, b in done_spans],
            scope="comment",
            flags=(
                sublime.RegionFlags.DRAW_SQUIGGLY_UNDERLINE
                | sublime.RegionFlags.DRAW_NO_FILL
                | sublime.RegionFlags.DRAW_NO_OUTLINE
                | sublime.RegionFlags.HIDE_ON_MINIMAP
                | sublime.RegionFlags.NO_UNDO
            ),
        )
    else:
        view.erase_regions(REGION_KEY_TODO_DONE)


def _schedule_todo_refresh(
    view: sublime.View | None,
    *,
    delay_ms: int = TODO_REFRESH_DEBOUNCE_MS,
    force: bool = False,
) -> None:
    if not view or not view.is_valid():
        return
    vid = view.id()
    seq = _pending_todo_seq.get(vid, 0) + 1
    _pending_todo_seq[vid] = seq

    def _run() -> None:
        if _pending_todo_seq.get(vid) != seq:
            return
        _pending_todo_seq.pop(vid, None)
        if view.is_valid():
            _refresh_todo_decorations_now(view, force=force)

    sublime.set_timeout(_run, delay_ms)


def _refresh_view_all(view: sublime.View | None, *, force: bool = False) -> None:
    if not view or not view.is_valid():
        return
    if _is_sticky_view(view):
        _apply_sticky_view_settings(view)
        _sync_scratch_flag(view)
    _refresh_toolbar(view, force=force)
    _refresh_todo_decorations_now(view, force=force)


def _refresh_all_windows(*, force: bool = False) -> None:
    opacity = _window_opacity()
    sticky_hwnds: list[int] = []
    for win in sublime.windows():
        if _is_sticky_window(win):
            _apply_sticky_chrome(win)
            hwnd = _get_hwnd(win)
            if hwnd and _win32.is_supported:
                if force or _window_opacity_applied.get(hwnd) != opacity:
                    _window_opacity_applied[hwnd] = opacity
                    sticky_hwnds.append(hwnd)
        for view in win.views():
            _refresh_view_all(view, force=force)

    if sticky_hwnds:
        def _apply_opacity_async() -> None:
            for h in sticky_hwnds:
                _win32.set_opacity(h, opacity)

        sublime.set_timeout_async(_apply_opacity_async, 0)


# ── Auto-Save & State Recording ─────────────────────────────────────────────


def _persist_sticky_state(view: sublime.View, window: sublime.Window | None = None) -> None:
    if not _is_sticky_view(view):
        return
    file_path = view.file_name()
    if not file_path:
        return
    win = window if window is not None else view.window()
    rect: Rect | None = None
    pinned = bool(view.settings().get(VIEW_FLAG_PINNED, False))
    if win is not None and win.is_valid():
        pinned = _is_window_pinned(win)
        hwnd = _get_hwnd(win)
        if hwnd:
            rect = _win32.get_window_rect(hwnd)

    sample = view.substr(sublime.Region(0, min(view.size(), 4096)))
    title = extract_note_title(sample, fallback_path=file_path)
    _get_store().upsert_note(file_path, title=title, rect=rect, pinned=pinned)


def _schedule_autosave(view: sublime.View) -> None:
    if not _is_sticky_view(view) or not _autosave_enabled():
        return
    if not view.file_name():
        return
    vid = view.id()
    seq = _pending_autosave_seq.get(vid, 0) + 1
    _pending_autosave_seq[vid] = seq

    def _run() -> None:
        if _pending_autosave_seq.get(vid) != seq:
            return
        _pending_autosave_seq.pop(vid, None)
        if (
            view.is_valid()
            and view.file_name()
            and view.is_dirty()
            and not view.is_loading()
        ):
            view.run_command("save", {"quiet": True})

    sublime.set_timeout(_run, _autosave_delay_ms())


def _flush_sticky_autosave(view: sublime.View) -> None:
    if not _is_sticky_view(view):
        return
    _pending_autosave_seq.pop(view.id(), None)
    if (
        _autosave_enabled()
        and view.file_name()
        and view.is_dirty()
        and not view.is_loading()
    ):
        view.run_command("save", {"quiet": True})
    _persist_sticky_state(view)


# ── Sticky Window Creation & Lifecycle ──────────────────────────────────────


def _open_sticky_rects() -> list[Rect]:
    rects: list[Rect] = []
    if not _win32.is_supported:
        return rects
    for win in sublime.windows():
        if _is_sticky_window(win):
            hwnd = _get_hwnd(win)
            if hwnd:
                rc = _win32.get_window_rect(hwnd)
                if rc is not None:
                    rects.append(rc)
    return rects


def _bring_sublime_window_to_front(window: sublime.Window) -> None:
    if not window.is_valid():
        return
    bring_fn = getattr(window, "bring_to_front", None)
    if callable(bring_fn):
        bring_fn()
    hwnd = _get_hwnd(window)
    if hwnd and _win32.is_supported:
        sublime.set_timeout_async(lambda h=hwnd: _win32.bring_to_front(h), 0)


def _apply_win32_sticky_placement(
    window: sublime.Window,
    rect: Rect,
    *,
    pinned: bool,
) -> None:
    if not window.is_valid():
        return
    _window_pinned[window.id()] = pinned
    if not _win32.is_supported:
        return
    opacity = _window_opacity()

    # Run all Win32 window mutations on `plugin_host`'s async worker thread so
    # `sublime_text.exe`'s UI thread is never blocked in synchronous IPC while
    # processing Win32 style/position messages.
    def _apply_async(activate: bool) -> None:
        if not window.is_valid():
            return
        h = _get_hwnd(window)
        if not h:
            return
        _win32.apply_geometry(h, rect, pinned=pinned, activate=activate)
        _win32.set_opacity(h, opacity)
        _window_opacity_applied[h] = opacity

    sublime.set_timeout_async(lambda: _apply_async(True), 5)

    def _reassert_async() -> None:
        if not window.is_valid():
            return
        _apply_sticky_chrome(window)
        _apply_async(False)
        active = window.active_view()
        if active and active.is_valid():
            _refresh_toolbar(active, force=True)

    sublime.set_timeout_async(_reassert_async, 60)


def _spawn_new_sublime_window() -> sublime.Window | None:
    before_ids = {w.id() for w in sublime.windows()}
    sublime.run_command("new_window")
    for w in sublime.windows():
        if w.id() not in before_ids:
            return w
    return sublime.active_window()


def _resolve_target_rect(
    ref_hwnd: int,
    saved_rect: Rect | None,
    existing_rects: list[Rect],
) -> Rect:
    dpi = _win32.get_dpi(ref_hwnd) if ref_hwnd else USER_DEFAULT_SCREEN_DPI
    work_area = (
        _win32.get_work_area(ref_hwnd) if ref_hwnd else None
    ) or FALLBACK_WORK_AREA
    if saved_rect is not None:
        return clamp_rect_to_work_area(
            saved_rect,
            work_area,
            min_width=scale_dip_to_px(MIN_WINDOW_WIDTH, dpi),
            min_height=scale_dip_to_px(MIN_WINDOW_HEIGHT, dpi),
        )
    return compute_initial_rect(
        work_area=work_area,
        default_width_dip=_default_width_dip(),
        default_height_dip=_default_height_dip(),
        dpi=dpi,
        existing_rects=existing_rects,
    )


def _create_blank_sticky_window(
    source_window: sublime.Window | None = None,
    *,
    initial_text: str = "",
    initial_caret: int = 0,
) -> sublime.Window | None:
    existing_rects = _open_sticky_rects()
    ref_hwnd = _get_hwnd(source_window or sublime.active_window())

    new_win = _spawn_new_sublime_window()
    if new_win is None or not new_win.is_valid():
        return None

    _apply_sticky_chrome(new_win)
    pinned = _default_always_on_top()

    view = new_win.new_file()
    _apply_sticky_view_settings(view, pinned=pinned)
    if initial_text:
        view.run_command(
            "markdown_sticky_seed_buffer",
            {"text": initial_text, "caret": initial_caret},
        )
    _sync_scratch_flag(view)

    target_hwnd = _get_hwnd(new_win) or ref_hwnd
    rect = _resolve_target_rect(target_hwnd, None, existing_rects)
    _apply_win32_sticky_placement(new_win, rect, pinned=pinned)
    _refresh_view_all(view, force=True)
    new_win.focus_view(view)
    return new_win


def _focus_existing_sticky_window_for_path(file_path: str) -> bool:
    target_key = normalize_file_key(file_path)
    for win in sublime.windows():
        if not _is_sticky_window(win):
            continue
        for view in win.views():
            fn = view.file_name()
            if fn and normalize_file_key(fn) == target_key:
                _bring_sublime_window_to_front(win)
                win.focus_view(view)
                return True
    return False


def _open_file_in_sticky_window(
    file_path: str,
    *,
    source_window: sublime.Window | None = None,
) -> sublime.Window | None:
    if _focus_existing_sticky_window_for_path(file_path):
        return sublime.active_window()

    existing_rects = _open_sticky_rects()
    ref_hwnd = _get_hwnd(source_window or sublime.active_window())
    rec = _get_store().get_note(file_path)
    pinned = rec.pinned if rec is not None else _default_always_on_top()

    new_win = _spawn_new_sublime_window()
    if new_win is None or not new_win.is_valid():
        return None

    _apply_sticky_chrome(new_win)
    view = new_win.open_file(file_path)
    _apply_sticky_view_settings(view, pinned=pinned)

    target_hwnd = _get_hwnd(new_win) or ref_hwnd
    rect = _resolve_target_rect(
        target_hwnd,
        rec.rect if rec is not None else None,
        existing_rects,
    )
    _apply_win32_sticky_placement(new_win, rect, pinned=pinned)
    if not view.is_loading():
        _refresh_view_all(view, force=True)
        _persist_sticky_state(view, new_win)
    new_win.focus_view(view)
    return new_win


def _toggle_window_pin(window: sublime.Window | None) -> None:
    if window is None or not window.is_valid():
        return
    new_pinned = not _is_window_pinned(window)
    _window_pinned[window.id()] = new_pinned

    for view in window.views():
        if _is_sticky_view(view):
            view.settings().set(VIEW_FLAG_PINNED, new_pinned)
            _refresh_toolbar(view, force=True)

    hwnd = _get_hwnd(window)

    def _apply_pin_async() -> None:
        if hwnd and _win32.is_supported:
            _win32.set_pinned(hwnd, new_pinned)
        if window.is_valid():
            for view in window.views():
                if view.is_valid() and _is_sticky_view(view):
                    _persist_sticky_state(view, window)

    sublime.set_timeout_async(_apply_pin_async, 0)

    state_label = "已置顶" if new_pinned else "已取消置顶"
    sublime.status_message(f"MarkdownSticky: 窗口{state_label}")


# ── Navigation Callbacks ────────────────────────────────────────────────────


def _on_toolbar_navigate(view: sublime.View, href: str) -> None:
    action = parse_action_href(href)
    if action is None or not view.is_valid():
        return
    win = view.window()
    if win is None or not win.is_valid():
        return

    if action == "pin":
        _toggle_window_pin(win)
    elif action == "new":
        _create_blank_sticky_window(win)
    elif action == "list":
        win.run_command("markdown_sticky_list")
    elif action == "save":
        view.run_command("save")


# ── Sublime Commands ────────────────────────────────────────────────────────


def _resolve_target_view(
    window: sublime.Window,
    group: int = -1,
    index: int = -1,
) -> sublime.View | None:
    if group >= 0 and index >= 0:
        sheets = window.sheets_in_group(group)
        if 0 <= index < len(sheets):
            return sheets[index].view()
        return None
    return window.active_view()


class MarkdownStickySeedBufferCommand(sublime_plugin.TextCommand):
    """Internal helper to populate initial text into a newly popped-out Sticky Note."""

    def run(self, edit: sublime.Edit, text: str = "", caret: int = 0) -> None:
        if text:
            self.view.insert(edit, 0, text)
            clamped = min(max(0, caret), self.view.size())
            self.view.sel().clear()
            self.view.sel().add(sublime.Region(clamped, clamped))


class MarkdownStickyNewCommand(sublime_plugin.WindowCommand):
    """Create a new standalone in-memory Sticky Note mini-window."""

    def run(self) -> None:
        if not _is_plugin_enabled():
            return
        _create_blank_sticky_window(self.window)

    def is_enabled(self) -> bool:
        return _is_plugin_enabled()


class MarkdownStickyTogglePinCommand(sublime_plugin.WindowCommand):
    """Toggle Always-on-Top (`HWND_TOPMOST`) on the current window."""

    def run(self) -> None:
        _toggle_window_pin(self.window)

    def is_enabled(self) -> bool:
        return _is_plugin_enabled()


class MarkdownStickyAdjustFontSizeCommand(sublime_plugin.WindowCommand):
    """Increase or decrease Sticky Note font size independently of global Preferences."""

    def run(self, delta: int | float = 1) -> None:
        if not _is_plugin_enabled():
            return
        _adjust_sticky_font_size(delta, ref_view=self.window.active_view())

    def is_enabled(self) -> bool:
        return _is_plugin_enabled()


class MarkdownStickyResetFontSizeCommand(sublime_plugin.WindowCommand):
    """Reset Sticky Note font size back to default (`12pt`) without touching global Preferences."""

    def run(self) -> None:
        if not _is_plugin_enabled():
            return
        _reset_sticky_font_size()

    def is_enabled(self) -> bool:
        return _is_plugin_enabled()


class MarkdownStickyWheelZoomCommand(sublime_plugin.TextCommand):
    """Route `Ctrl+Wheel` zoom to Sticky Note font size in sticky views, or global zoom otherwise."""

    def run(self, edit: sublime.Edit, delta: int | float = 1) -> None:
        del edit
        win = self.view.window()
        if (_is_sticky_view(self.view) or _is_sticky_window(win)) and _is_plugin_enabled(
            self.view
        ):
            _adjust_sticky_font_size(delta, ref_view=self.view)
            return

        builtin_cmd = "increase_font_size" if delta > 0 else "decrease_font_size"
        sublime.run_command(builtin_cmd)


class MarkdownStickyPopOutCommand(sublime_plugin.WindowCommand):
    """Pop the current Markdown tab out into a standalone Sticky Note mini-window."""

    def run(self, group: int = -1, index: int = -1) -> None:
        target_view = _resolve_target_view(self.window, group=group, index=index)
        if not _is_markdown_source_view(target_view):
            return
        assert target_view is not None

        if _is_sticky_window(self.window):
            sublime.status_message("MarkdownSticky: 当前已是独立便签小窗")
            return

        source_win = self.window

        def _execute_pop_out() -> None:
            if not source_win.is_valid() or not target_view.is_valid():
                return
            file_path = target_view.file_name()
            can_close_source = (
                _close_source_tab_on_pop_out() and len(source_win.views()) > 1
            )

            if file_path:
                if target_view.is_dirty() and not target_view.is_loading():
                    target_view.run_command("save", {"quiet": True})
                if can_close_source:
                    target_view.close()
                _open_file_in_sticky_window(file_path, source_window=source_win)
                return

            # Unsaved in-memory Markdown tab: migrate buffer content into Sticky Note window
            content = target_view.substr(sublime.Region(0, target_view.size()))
            sels = list(target_view.sel())
            caret = sels[0].b if sels else 0
            if can_close_source:
                target_view.set_scratch(True)
                target_view.close()
            _create_blank_sticky_window(
                source_win,
                initial_text=content,
                initial_caret=caret,
            )

        # Defer by one tick so any open right-click context menu finishes closing
        # cleanly before closing the source tab or spawning the new window.
        sublime.set_timeout(_execute_pop_out, 0)

    def is_visible(self, group: int = -1, index: int = -1) -> bool:
        if _is_sticky_window(self.window):
            return False
        view = _resolve_target_view(self.window, group=group, index=index)
        if not _is_markdown_source_view(view):
            return False
        return _is_plugin_enabled(view)

    def is_enabled(self, group: int = -1, index: int = -1) -> bool:
        return self.is_visible(group=group, index=index)


class MarkdownStickyListCommand(sublime_plugin.WindowCommand):
    """Open Quick Panel to switch among open Sticky Notes or recall saved notes."""

    def run(self) -> None:
        if not _is_plugin_enabled():
            return

        panel_items: list[list[str]] = [
            ["+ 新建空白便签", "创建独立内存小窗（按 Ctrl+S 选择路径落盘）"]
        ]
        actions: list[tuple[str, Any]] = [("new", None)]
        open_keys: set[str] = set()

        for win in sublime.windows():
            if not _is_sticky_window(win):
                continue
            pinned = _is_window_pinned(win)
            for view in win.views():
                if not _is_sticky_view(view):
                    continue
                fn = view.file_name()
                if fn:
                    open_keys.add(normalize_file_key(fn))
                sample = view.substr(sublime.Region(0, min(view.size(), 4096)))
                title = extract_note_title(sample, fallback_path=fn)
                status_parts = ["打开中"]
                if pinned:
                    status_parts.append("已置顶")
                status_parts.append(fn if fn else "未保存内存草稿")
                panel_items.append([f"● {title}", " · ".join(status_parts)])
                actions.append(("focus", (win, view)))

        for rec in _get_store().list_recent(existing_only=True):
            if rec.key in open_keys:
                continue
            panel_items.append([f"○ {rec.title}", rec.path])
            actions.append(("reopen", rec.path))

        def _on_select(idx: int) -> None:
            if idx < 0 or idx >= len(actions):
                return
            kind, payload = actions[idx]
            if kind == "new":
                _create_blank_sticky_window(self.window)
            elif kind == "focus":
                target_win, target_view = payload
                if target_win.is_valid() and target_view.is_valid():
                    _bring_sublime_window_to_front(target_win)
                    target_win.focus_view(target_view)
            elif kind == "reopen":
                _open_file_in_sticky_window(payload, source_window=self.window)

        self.window.show_quick_panel(panel_items, _on_select)


class MarkdownStickyToggleTodoCommand(sublime_plugin.TextCommand):
    """Toggle `- [ ]` <-> `- [x]` (or convert plain lines to `- [ ] `) on `Alt+D`."""

    def run(self, edit: sublime.Edit) -> None:
        if not _is_todo_active_for_view(self.view):
            return

        text = self.view.substr(sublime.Region(0, self.view.size()))
        folds = [(r.begin(), r.end()) for r in self.view.folded_regions()]
        sels = [
            (r.a, r.b)
            for r in self.view.sel()
            if not (
                _point_strictly_inside_folds(r.begin(), folds)
                or _point_strictly_inside_folds(r.end(), folds)
            )
        ]
        if not sels:
            return

        plan = compute_toggle_edits(text, sels)
        if not plan.edits:
            return

        safe_edits = [
            ed
            for ed in plan.edits
            if not _point_strictly_inside_folds(ed.start, folds)
        ]
        if not safe_edits:
            return

        for ed in reversed(safe_edits):
            self.view.replace(edit, sublime.Region(ed.start, ed.end), ed.replacement)

        if plan.new_selections is not None and len(safe_edits) == len(plan.edits):
            self.view.sel().clear()
            max_sz = self.view.size()
            for a, b in plan.new_selections:
                self.view.sel().add(
                    sublime.Region(min(max(0, a), max_sz), min(max(0, b), max_sz))
                )

        _refresh_todo_decorations_now(self.view, force=True)

    def is_visible(self) -> bool:
        return _is_todo_active_for_view(self.view)

    def is_enabled(self) -> bool:
        return _is_todo_active_for_view(self.view)


# ── Event Listener ──────────────────────────────────────────────────────────


class MarkdownStickyListener(sublime_plugin.EventListener):
    def on_query_context(
        self,
        view: sublime.View,
        key: str,
        operator: int,
        operand: Any,
        match_all: bool,
    ) -> bool | None:
        del match_all
        if not key.startswith("md_sticky."):
            return None

        if key == "md_sticky.in_sticky_window":
            result = bool(
                (_is_sticky_view(view) or _is_sticky_window(view.window()))
                and _is_plugin_enabled(view)
            )
        elif key == "md_sticky.can_toggle_todo":
            result = _is_todo_active_for_view(view)
        else:
            return None

        if operator == sublime.OP_EQUAL:
            return result == operand
        if operator == sublime.OP_NOT_EQUAL:
            return result != operand
        return None

    def on_new_async(self, view: sublime.View) -> None:
        win = view.window()
        if not _is_sticky_view(view) and _is_sticky_window(win):
            _apply_sticky_view_settings(view, pinned=_is_window_pinned(win))
        _refresh_view_all(view)

    def on_load_async(self, view: sublime.View) -> None:
        _refresh_view_all(view, force=True)
        if _is_sticky_view(view):
            _persist_sticky_state(view)

    def on_activated_async(self, view: sublime.View) -> None:
        if not view.is_valid():
            return
        win = view.window()
        if _is_sticky_view(view) and win is not None and win.is_valid():
            _apply_sticky_chrome(win)
        _refresh_view_all(view)

    def on_modified_async(self, view: sublime.View) -> None:
        if not view.is_valid():
            return
        if _is_sticky_view(view):
            _sync_scratch_flag(view)
            if not _is_toolbar_anchored_at_start(view):
                _refresh_toolbar(view, force=True)
            _schedule_autosave(view)
        if _is_todo_active_for_view(view):
            _schedule_todo_refresh(view)

    def on_deactivated_async(self, view: sublime.View) -> None:
        if view.is_valid() and _is_sticky_view(view):
            _flush_sticky_autosave(view)

    def on_post_save_async(self, view: sublime.View) -> None:
        if not view.is_valid():
            return
        if _is_sticky_view(view):
            _sync_scratch_flag(view)
            _persist_sticky_state(view)
            _refresh_toolbar(view, force=True)
        if _is_todo_active_for_view(view):
            _refresh_todo_decorations_now(view)

    def on_pre_close(self, view: sublime.View) -> None:
        if view.is_valid() and _is_sticky_view(view):
            _flush_sticky_autosave(view)

    def on_close(self, view: sublime.View) -> None:
        vid = view.id()
        _pending_todo_seq.pop(vid, None)
        _pending_autosave_seq.pop(vid, None)
        _last_todo_sig.pop(vid, None)
        _last_toolbar_sig.pop(vid, None)

    def on_post_text_command(
        self,
        view: sublime.View,
        command_name: str,
        args: Any,
    ) -> None:
        if command_name == "set_file_type":
            _refresh_view_all(view, force=True)


# ── Plugin Lifecycle & Hot-Exit Restoration ─────────────────────────────────


def _restore_hot_exit_sticky_windows() -> None:
    for win in sublime.windows():
        for view in win.views():
            if view.is_valid():
                view.erase_phantoms(LEGACY_PHANTOM_KEY_TODO)
        if not _is_sticky_window(win):
            for view in win.views():
                _refresh_view_all(view, force=True)
            continue

        _apply_sticky_chrome(win)
        active = win.active_view()
        pinned = _default_always_on_top()
        if active and active.is_valid():
            saved_pin = active.settings().get(VIEW_FLAG_PINNED)
            if isinstance(saved_pin, bool):
                pinned = saved_pin
            elif active.file_name():
                rec = _get_store().get_note(active.file_name() or "")
                if rec is not None:
                    pinned = rec.pinned

        _window_pinned[win.id()] = pinned
        hwnd = _get_hwnd(win)
        if hwnd and _win32.is_supported:
            _win32.set_pinned(hwnd, pinned)
            _win32.set_opacity(hwnd, _window_opacity())

        for view in win.views():
            _refresh_view_all(view, force=True)


def _on_settings_changed() -> None:
    _refresh_all_windows(force=False)


def plugin_loaded() -> None:
    _settings().add_on_change(SETTINGS_CHANGE_KEY, _on_settings_changed)
    sublime.set_timeout_async(_restore_hot_exit_sticky_windows, 80)


def plugin_unloaded() -> None:
    _settings().clear_on_change(SETTINGS_CHANGE_KEY)
    _pending_todo_seq.clear()
    _pending_autosave_seq.clear()

    for win in sublime.windows():
        for view in win.views():
            _clear_toolbar(view)
            _clear_todo_decorations(view)
            if view.is_valid():
                vs = view.settings()
                if vs.get(VIEW_FLAG_FONT_MANAGED):
                    vs.erase("font_size")
                    vs.erase(VIEW_FLAG_FONT_MANAGED)
                if vs.get(VIEW_FLAG_SCHEME_MANAGED):
                    vs.erase("color_scheme")
                    vs.erase(VIEW_FLAG_SCHEME_MANAGED)
                syn = view.syntax()
                if (
                    syn
                    and syn.path == STICKY_MARKDOWN_SYNTAX
                    and vs.get(VIEW_FLAG_SYNTAX_MANAGED)
                ):
                    vs.erase(VIEW_FLAG_SYNTAX_MANAGED)
                    view.assign_syntax(BUILTIN_MARKDOWN_SYNTAX)

    _last_todo_sig.clear()
    _last_toolbar_sig.clear()
    _window_pinned.clear()
    _window_opacity_applied.clear()
