# sublime-plugins

Personal collection of lightweight, fast Sublime Text 4 plugins (targeting Sublime Text Build 4205+ / Python `3.14` plugin host), organized as independent per-plugin directories.

## Plugins

| Plugin | Description |
| --- | --- |
| [`MarkdownFlow`](./MarkdownFlow) | Smooth Markdown list/blockquote authoring (auto-continue, step-by-step outdent, `Tab`/`Shift+Tab` indent + sibling renumbering, single-key marker Backspace), CJK-friendly streaming inline formatting (`**`, `*`, `` ` ``, `~~`), ergonomic links, and smart URL paste. |
| [`MarkdownFold`](./MarkdownFold) | Clickable hierarchical Markdown heading folding (`▾` / `▸`, includes subheadings), strict boundary guardrails preventing accidental edits/auto-unfolding between folded sections, nested fold memory, and cross-reopen fold persistence. |
| [`MarkdownGlanceBar`](./MarkdownGlanceBar) | Lightweight companion launcher for `MarkdownGlance`: compact top-right line-1 annotation toolbar (`分屏预览 · 全屏 · 目录`), Markdown-only editor & tab right-click menus, smart side-by-side toggle with source focus retention, and automatic Package Control dependency sync via `install.ps1`. |
| [`MarkdownSticky`](./MarkdownSticky) | Standalone chromeless Sticky Note mini-windows (`Ctrl+Alt+N`) with Win32 Always-on-Top pinning, DPI-aware position memory, in-memory scratch + debounced auto-save after first `Ctrl+S`, Quick Panel recall list, and Markdown-wide Todo toggle (`Alt+D`) with muted grey + wavy completed styling. |

## Local Installation (Windows)

Link all plugins (or a specific plugin) into `%APPDATA%\Sublime Text\Packages` via directory junctions (`mklink /J` — no Administrator privileges required, hot-reloads on save):

```powershell
# Link all plugins in this repo
.\scripts\install.ps1

# Or link a single plugin
.\scripts\install.ps1 -Plugin MarkdownFlow

# Unlink without deleting source files
.\scripts\uninstall.ps1 -Plugin MarkdownFlow
```

## Running Tests

Core editing engines are decoupled from `sublime` / `sublime_plugin` so unit tests run directly with standard Python:

```powershell
python -m unittest discover -s MarkdownFlow/tests -t MarkdownFlow -v
python -m unittest discover -s MarkdownFold/tests -t MarkdownFold -v
python -m unittest discover -s MarkdownGlanceBar/tests -t MarkdownGlanceBar -v
python -m unittest discover -s MarkdownSticky/tests -t MarkdownSticky -v
```

## License

[MIT](./LICENSE)
