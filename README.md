# nb-pyui

A Qt (PySide6) desktop UI for [nb](https://xwmx.github.io/nb/), started with `nb ui`.
It works directly on notebook files without an HTTP server, then runs
`nb <notebook>:index reconcile` and a git commit like nb does.

Runs on Linux and macOS.

Note: This plugin is vibe-coded

## Install with Homebrew

The Homebrew formula installs `nb-pyui`, its Python dependencies, and the optional
diagram tools `plantuml` and `termaid`. It also installs the `nb ui` plugin:

```sh
brew tap joemat/nb-pyui https://github.com/joemat/nb-pyui
brew install --HEAD nb-pyui
mkdir -p ~/.nb/.plugins
ln -sf "$(brew --prefix)/share/nb-pyui/ui.nb-plugin" ~/.nb/.plugins/ui.nb-plugin
```

Run the app with:

```sh
nb ui
```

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

Install the plugin from this checkout so that `nb ui` can find the source-installed
`nb-pyui` command:

```sh
mkdir -p ~/.nb/.plugins
ln -sf "$PWD/plugin/ui.nb-plugin" ~/.nb/.plugins/ui.nb-plugin
nb ui
```

Keep the virtual environment activated when running `nb ui`, so its `nb-pyui`
executable is on `PATH`. If you prefer a copy instead of a symlink, copy
`plugin/ui.nb-plugin` to `~/.nb/.plugins/ui.nb-plugin`; update that copy when the
plugin changes.

If `nb ui` reports `No module named 'PySide6'`, verify that the command and
dependency come from the same environment:

```sh
python -m pip install -e .
python -c 'import PySide6; print(PySide6.__file__)'
command -v nb-pyui
```

Run these commands with the project virtual environment activated. The import
should succeed and `nb-pyui` should resolve to `.venv/bin/nb-pyui`; then retry
`nb ui`.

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
- Create / rename / delete pages, tasks, folders; mark tasks done
- Markdown editor with highlighting, line numbers, list continuation, Tab indent, Ctrl/Cmd+S,
  auto-save (1.5 s), conflict detection, find bar (case, regex), history (Alt+←/→), text size (Ctrl +/-)
- Live preview (wiki links incl. missing ones, relative images, bare URLs as links, coloured `#tags`,
  syntax-highlighted code blocks via Pygments) following the editor scroll
- Optional diagram rendering: PlantUML uses `plantuml`; Mermaid uses `termaid` for text output
  or `mmdc` for image output. Generated files are cached under `<notebook>/.diagrams/`;
  encrypted pages are never rendered to disk. The Homebrew formula installs `plantuml` and `termaid`.
- ```` ```calc ```` blocks: one expression per line, variables, `ans`, `#` comments, `sqrt sin log …`, `pi`
  (built-in safe evaluator; `qalc`, `bc` and `pint` were evaluated but need extra installs or lose state)
- Attachments: paste, drop or 📎 → `assets/`, relative markdown link inserted
- Encrypted `*.enc` pages (openssl / gpg), password kept in memory only
- Favorites stored as `favorite`, `favorite_group`, `favorite_order` front matter
- Export (whole page or selection): PDF, rich text, Jira wiki markup, Typst, Markdown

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
