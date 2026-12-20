# nb-pyui

A Qt (PySide6) desktop UI for [nb](https://xwmx.github.io/nb/), started with `nb ui`.
It works directly on notebook files without an HTTP server, then runs
`nb <notebook>:index reconcile` and a git commit like nb does.

Runs on Linux and macOS.

Note: This plugin is vibe-coded

## Install with Homebrew

The Homebrew formula installs `nb-pyui` and its Python dependencies (PySide6, Pygments).
It also installs the `nb ui` plugin:

```sh
brew tap joemat/nb-pyui https://github.com/joemat/nb-pyui
brew install nb-pyui
mkdir -p ~/.nb/.plugins
ln -sf "$(brew --prefix)/share/nb-pyui/ui.nb-plugin" ~/.nb/.plugins/ui.nb-plugin
```

Use `brew install --HEAD nb-pyui` to build from the latest `main` instead of the last release.

Run the app with:

```sh
nb ui
```

## Releasing

1. Bump `version` in `pyproject.toml` and merge to `main`.
2. Tag the release and push the tag:

   ```sh
   git tag v0.1.0 && git push origin v0.1.0
   ```

The `Release` workflow (`.github/workflows/release.yml`) checks that the tag matches
the `pyproject.toml` version, creates the GitHub release, and opens a PR that points
`Formula/nb-pyui.rb` at the tag's source archive with its sha256. Merge that PR and
`brew install nb-pyui` installs the release. The workflow can also be run manually
with an existing tag. It needs the repository setting "Allow GitHub Actions to create
and approve pull requests" enabled.

## Install locally from source

Install `nb` first (see the [nb installation instructions](https://xwmx.github.io/nb/)).
Clone this repository, create a virtual environment, and install the app in editable
mode:

```sh
git clone https://github.com/joemat/nb-pyui.git
cd nb-pyui
python3 -m venv .venv
. .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -e .
```

Install the plugin from this checkout:

```sh
mkdir -p ~/.nb/.plugins
ln -sf "$PWD/plugin/ui.nb-plugin" ~/.nb/.plugins/ui.nb-plugin
nb ui
```

`nb ui` starts the UI detached from the shell, so it keeps running after the
shell returns or closes. Its output goes to `${XDG_STATE_HOME:-~/.local/state}/nb-pyui/nb-pyui.log`
(override with `NB_PYUI_LOG`).

`nb ui` runs the `nb-pyui` command if it works. Otherwise it uses its own
virtual environment, `${XDG_DATA_HOME:-~/.local/share}/nb-pyui/venv`. On first
use it creates that environment and installs PySide6, Pygments and this checkout
(editable), so no activation is needed. Override the location with `NB_PYUI_VENV`
and the source checkout with `NB_PYUI_SRC`. Delete the venv directory to rebuild it.

If a `nb-pyui` command on `PATH` is broken (for example `No module named 'PySide6'`),
`nb ui` skips it and uses the plugin's own virtual environment instead.

## Run from source for testing

With the virtual environment activated and dependencies installed as above, run
the module directly. This launches the checked-out source without going through the
`nb` plugin:

```sh
python -m nb_pyui --root "$HOME/.nb" --nb "$(command -v nb)"
```

Use `--root DIR` to test against another notebook directory. `--nb PATH` selects
the `nb` executable used for indexing and notebook operations. To test the plugin
entry point itself instead, run `nb ui` from the activated environment.

## Features

- Sidebar tabs Recent (20 + "Show more"), Files (tree), Favorites (groups, order, sort), Title / File name switch
- Full-text search (AND, "phrases", ranking, snippets with line jump, `assets/` skipped)
- Drag & drop in the Files tab moves pages and folders into a folder (same notebook)
- Drag & drop in the Favorites tab reorders favorites within their group (Manual sort, no active search)
- Create / rename / delete pages, tasks, folders; mark tasks done
- Markdown editor with highlighting, line numbers, list continuation, Tab indent, Ctrl/Cmd+S,
  auto-save (1.5 s), conflict detection, find bar (case, regex), history (Alt+←/→), text size (Ctrl +/-)
- Live preview (wiki links incl. missing ones, relative images, bare URLs as links, coloured `#tags`,
  syntax-highlighted code blocks via Pygments) following the editor scroll; diagrams fill the preview width
  and right-click → Copy diagram puts them on the clipboard
- Collapsible sections: click the ▸/▾ in the editor's gutter or the preview next to a heading 1 to 4
  to fold its content (up to the next heading of the same or higher level); folds are shared by editor and preview
- Optional diagram rendering: PlantUML uses `plantuml`; Mermaid uses `termaid` for text output
  or `mmdc` for image output. Diagrams are rendered as SVG by default (`diagrams.format`: `svg` or `png`).
  Generated files are cached under `<notebook>/.diagrams/`;
  encrypted pages are never rendered to disk. By default a diagram fills the preview width; set its size in the
  fence, e.g. ```` ```mermaid {width=600} ```` (pixels) or ```` ```plantuml {width=60%} ```` (share of the preview width),
  never wider than the preview. `format=svg` or `format=png` picks the image type per diagram
  (e.g. ```` ```mermaid {format=png width=640} ````; a pixel width also sets the PNG render width). Homebrew users install `plantuml` and `termaid` separately if needed.
- ```` ```calc ```` blocks: one expression per line, variables, `ans`, `#` comments, `sqrt sin log …`, `pi`
  (built-in safe evaluator; `qalc`, `bc` and `pint` were evaluated but need extra installs or lose state)
- Attachments: paste, drop or 📎 → `assets/`, relative markdown link inserted
- Encrypted `*.enc` pages (openssl / gpg), password kept in memory only
- Favorites stored as `favorite`, `favorite_group`, `favorite_order` front matter
- Export (whole page or selection): PDF, rich text, Jira wiki markup, Typst, Markdown

## Configuration

Optional settings live in `${XDG_CONFIG_HOME:-~/.config}/nb-pyui/config.json` (override the
path with `NB_PYUI_CONFIG`). Missing keys keep their defaults; invalid values are reported
on stderr and ignored. Example:

```json
{
  "diagrams": {
    "mermaid": ["mmdc"],
    "plantuml": ["plantuml"],
    "timeout": 120,
    "format": "svg",
    "width": 800
  },
  "editor": { "autosave_ms": 3000 },
  "git": { "commit_delay_seconds": 20 },
  "view": { "start_tab": "favorites", "name_mode": "file", "recent_count": 10, "favorites_sort": "title" }
}
```

- `diagrams.mermaid` / `diagrams.plantuml`: tool names or absolute paths, tried in order
  (default `["termaid", "mmdc", "mermaid-cli"]` and `["plantuml"]`)
- `diagrams.timeout`: seconds allowed per diagram render (default 90)
- `diagrams.format`: `svg` (default, vector, sharp at any width) or `png`
- `diagrams.width`: pixel width of PNG Mermaid diagrams rendered by `mmdc` (default 800; PlantUML PNGs keep their own size)
- `editor.autosave_ms`: delay after the last keystroke before auto-save (default 1500)
- `view.start_tab`: tab active on start, `recent`, `files`, `favorites` or `tasks` (default `recent`)
- `view.name_mode`: `title` or `file`, shown until you switch the Title / File name option (default `title`)
- `view.recent_count`: pages listed in Recent before "Show more" (default 20)
- `view.favorites_sort`: `manual`, `title` or `modified`, used until you change the Favorites sort (default `manual`)
- `git.commit_delay_seconds`: delay before the git commit of a save (default 20)

## Keyboard shortcuts

Press F1 or click the `?` button in the toolbar to show them in the app.

| Shortcut | Action |
|---|---|
| `Ctrl+S` | Save now |
| `Ctrl+E` | Edit the page with the system editor ($VISUAL / $EDITOR), reload on close |
| `Ctrl+R / F5` | Reload the page from disk |
| `Ctrl+N` | New page |
| `Ctrl+Shift+N` | New task |
| `Ctrl+Shift+S` | Git sync (commit, pull --rebase, push) |
| `Ctrl+Shift+P` | Toggle preview (Editor / Split) |
| `F2` | Rename the current file |
| `Ctrl+F` | Find in page |
| `F3 / Ctrl+G` | Find next |
| `Shift+F3 / Ctrl+Shift+G` | Find previous |
| `Esc` | Close the find bar |
| `Ctrl+Shift+X` | Toggle the checkbox on the current line |
| `Ctrl+= / Ctrl+-` | Increase / decrease text size |
| `Alt+Left / Alt+Right` | History back / forward |
| `Ctrl+Shift+T` | Cycle theme |
| `Tab / Shift+Tab` | Indent / outdent (editor) |
| `F1` | Show this list |

## Development

```sh
python3 -m unittest discover -s tests   # data layer and exporters, no Qt needed
```
