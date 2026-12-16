"""User settings from `${XDG_CONFIG_HOME:-~/.config}/nb-pyui/config.json`.

`NB_PYUI_CONFIG` overrides the path. A missing file means defaults; an invalid
file or value is reported on stderr and the default is used instead.

Example:
    {"diagrams": {"mermaid": ["mmdc"], "timeout": 120}, "editor": {"autosave_ms": 3000}}

Pure standard library (no Qt), like core.py.
"""
from __future__ import annotations

import copy
import json
import os
import sys
from pathlib import Path

DEFAULTS = {
    "diagrams": {
        "mermaid": ["termaid", "mmdc", "mermaid-cli"],  # first installed wins
        "plantuml": ["plantuml"],
        "timeout": 90,  # seconds per render
        "format": "svg",  # svg | png
        "width": 800,  # px for PNG mermaid diagrams (svg is scaled by the preview)
    },
    "editor": {"autosave_ms": 1500},
    "git": {"commit_delay_seconds": 20},
    "view": {
        "start_tab": "recent",  # recent | files | favorites | tasks
        "name_mode": "title",  # title | file (default until the user switches)
        "recent_count": 20,  # pages listed in Recent before "Show more"
        "favorites_sort": "manual",  # manual | title | modified (default until the user switches)
    },
}

CHOICES = {
    "diagrams": {
        "format": ("svg", "png"),
    },
    "view": {
        "start_tab": ("recent", "files", "favorites", "tasks"),
        "name_mode": ("title", "file"),
        "favorites_sort": ("manual", "title", "modified"),
    },
}

_cache: dict | None = None


def path() -> Path:
    if os.environ.get("NB_PYUI_CONFIG"):
        return Path(os.environ["NB_PYUI_CONFIG"]).expanduser()
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "nb-pyui" / "config.json"


def _valid(default, value, choices=None):
    """Return the value in its expected form, or None if unusable."""
    if isinstance(default, list):
        if isinstance(value, str):
            value = [value]
        if isinstance(value, list) and value and all(isinstance(v, str) and v for v in value):
            return value
        return None
    if isinstance(default, str):
        return value if isinstance(value, str) and value in (choices or ()) else None
    if isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0:
        return value
    return None


def _load() -> dict:
    cfg = copy.deepcopy(DEFAULTS)
    p = path()
    try:
        user = json.loads(p.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return cfg
    except (OSError, ValueError) as e:
        print(f"nb-pyui: ignoring {p}: {e}", file=sys.stderr)
        return cfg
    if not isinstance(user, dict):
        print(f"nb-pyui: ignoring {p}: top level must be a JSON object", file=sys.stderr)
        return cfg
    for section, defaults in DEFAULTS.items():
        values = user.get(section)
        if not isinstance(values, dict):
            continue
        for key, default in defaults.items():
            if key not in values:
                continue
            v = _valid(default, values[key], CHOICES.get(section, {}).get(key))
            if v is None:
                print(f"nb-pyui: ignoring {section}.{key} in {p}: invalid value", file=sys.stderr)
            else:
                cfg[section][key] = v
    return cfg


def get(section: str, key: str):
    global _cache
    if _cache is None:
        _cache = _load()
    return _cache[section][key]


def reload() -> None:
    global _cache
    _cache = None
