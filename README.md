# nb-pyui

A Qt (PySide6) desktop UI for [nb](https://xwmx.github.io/nb/), started with `nb ui`.
It is a native counterpart of the nb webui plugin and works directly on the notebook
files (no HTTP server), then runs `nb <notebook>:index reconcile` and a git commit like nb does.

Runs on Linux and macOS.

## Install

macOS / Linux (Homebrew):

```sh
brew tap joemat/nb-pyui https://github.com/joemat/nb-pyui
brew install --HEAD nb-pyui
mkdir -p ~/.nb/.plugins && ln -sf "$(brew --prefix)/share/nb-pyui/ui.nb-plugin" ~/.nb/.plugins/ui.nb-plugin
```

Or with pip: `pip install .` and copy `plugin/ui.nb-plugin` to `~/.nb/.plugins/`.

Then run `nb ui` (or `nb-pyui [--root DIR] [--nb PATH_TO_NB]`).

## Features

- Sidebar tabs Recent (20 + "Show more"), Files (tree), Favorites (groups, order, sort), Title / File name switch
- Full-text search (AND, "phrases", ranking, snippets with line jump, `assets/` skipped)
- Drag & drop in the Files tab moves pages and folders into a folder (same notebook)
- Create / rename / delete pages, tasks, folders; mark tasks done
- Markdown editor with highlighting, line numbers, list continuation, Tab indent, Ctrl/Cmd+S,
  auto-save (1.5 s), conflict detection, find bar (case, regex), history (Alt+←/→), text size (Ctrl +/-)
- Live preview (wiki links incl. missing ones, relative images, bare URLs as links, coloured `#tags`,
  syntax-highlighted code blocks via Pygments) following the editor scroll
- Diagrams in the preview when the tool is installed (`npm i -g @mermaid-js/mermaid-cli` → `mmdc`,
  `brew install plantuml`): fenced ```` ```mermaid ```` / ```` ```plantuml ```` blocks are rendered in the
  background to `<notebook>/.diagrams/<page>.<kind>-<n>-<hash>.png`; without the tool, or while rendering,
  the source is shown. Encrypted pages are never rendered to disk.
- ```` ```calc ```` blocks: one expression per line, variables, `ans`, `#` comments, `sqrt sin log …`, `pi`
  (built-in safe evaluator; `qalc`, `bc` and `pint` were evaluated but need extra installs or lose state)
- Attachments: paste, drop or 📎 → `assets/`, relative markdown link inserted
- Encrypted `*.enc` pages (openssl / gpg), password kept in memory only
- Favorites stored as `favorite`, `favorite_group`, `favorite_order` front matter
- Export (whole page or selection): PDF, rich text, Jira wiki markup, Typst, Markdown

## Differences from the web UI

Not implemented: clickable checkboxes in the preview
(use Ctrl+Shift+X on a line, or the task context menu), drag & drop of favorites
(use the context menu: Move up/down, Set group), the mobile layout.

## Development

```sh
python3 -m unittest discover -s tests   # data layer and exporters, no Qt needed
```
