# MarkdownSticky

Standalone chromeless **Sticky Note** mini-windows and Markdown Todo workflow for **Sublime Text 4** (Build 4205+ / Python 3.14 `plugin_host`).

## Features

### 1. Standalone Sticky Note Mini-Windows
* **Distraction-Free Chromeless Window**:
  * Opens an independent Sublime Text mini-window (`380 × 460` DIPs by default, HiDPI-aware) with menu bar, tab bar, sidebar, minimap, status bar, and gutter hidden, word-wrap enabled, an independent compact font size (`12pt` by default, isolated from your main editor's `font_size`), and `MarkdownGlanceBar` suppressed inside the narrow sticky frame.
  * Because every Sticky Note is a real Sublime Markdown buffer, [`MarkdownFlow`](../MarkdownFlow) (`Enter` task continuation, `Tab` / `Shift+Tab` indent, inline formatting, smart URL paste) and [`MarkdownFold`](../MarkdownFold) (heading section folding) work out of the box.
* **Zero-Dependency Win32 Window Control (Windows)**:
  * Uses `window.hwnd()` + Python's standard-library `ctypes.windll.user32`:
    * **Pin Always-on-Top (`置顶`)**: One-click `HWND_TOPMOST` toggle (starts unpinned by default).
    * **Multi-Window Cascading & Position Memory**: Multiple open Sticky Notes cascade cleanly without overlapping; saved notes remember their screen coordinates, dimensions, and pin state (clamped safely to the monitor work area if external displays change).
    * **Optional Window Opacity**: Configurable `window_opacity` (`0.25`–`1.0`).
* **Top-Right Line-1 Mini Toolbar**:
  * Anchors a lightweight annotation bar (`置顶 · 新建 · 列表`) on line 1; clicking `列表` opens Sublime's Quick Panel to jump to any open Sticky Note or reopen recent saved notes.

### 2. In-Memory Drafts + Debounced Auto-Save
* **In-Memory First (`Ctrl+Alt+N`)**:
  * New Sticky Notes start purely in memory without polluting folders with untitled files.
  * Empty notes close silently on `×`; non-empty unsaved notes prompt to save or discard on close, and survive Sublime restarts automatically via `hot_exit`.
* **Quiet Debounced Auto-Save After First `Ctrl+S`**:
  * Once saved to a chosen `.md` path (or popped out from an existing `.md` file via right-click **`弹出为便签小窗`**), edits auto-save after `500ms` of idle time and flush immediately on window blur/close — closing a path-backed Sticky Note never prompts.

### 3. Markdown-Wide Todo Workflow
* **`Alt+D` Smart Toggle (`markdown_sticky_toggle_todo`)**:
  * Toggles `- [ ]` ↔ `- [x]` on task lines, converts plain list items (`- item`, `1. item`) or plain prose lines into `- [ ] ` tasks, and batches multi-line selections within a single Undo step.
* **Muted Grey + Wavy Underline on Completed Tasks**:
  * Completed `- [x]` task text is styled with muted `comment` foreground color (via a hidden derived `MarkdownSticky.sublime-syntax` preserving `text.html.markdown`) plus a subtle `DRAW_SQUIGGLY_UNDERLINE` region — keeping the underlying Markdown text clean (`- [x] Task`, no `~~` noise).

## Default Key Bindings

| Shortcut | Action | Scope |
| --- | --- | --- |
| `Ctrl+Alt+N` (`Cmd+Alt+N` on macOS) | New Sticky Note window | Global |
| `Alt+D` | Toggle Todo `- [ ]` ↔ `- [x]` / convert line to Todo | Markdown prose |
| `Ctrl+=` / `Ctrl+-` / `Ctrl+Wheel` (`Cmd+=` / `Cmd+-` on macOS) | Zoom Sticky Note font size only (isolated from main editor) | Sticky Note window |
| `Ctrl+0` (`Cmd+0` on macOS) | Reset Sticky Note font size to `12pt` | Sticky Note window |

## Settings

Accessible via `Preferences -> Package Settings -> MarkdownSticky -> Settings`:

```json
{
    "enabled": true,
    "default_width": 380,
    "default_height": 460,
    "default_always_on_top": false,
    "window_opacity": 1.0,
    "autosave_enabled": true,
    "autosave_delay_ms": 500,
    "show_toolbar": true,
    "todo_in_all_markdown": true,
    "style_completed_todo": true,
    "close_source_tab_on_pop_out": true,
    "sticky_font_size": 12,
    "sticky_color_scheme": null,
    "max_recent_notes": 50
}
```
