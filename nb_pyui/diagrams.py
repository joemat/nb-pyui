"""Diagram rendering through locally installed tools (mermaid-cli, PlantUML).

Generated images are cached in `<notebook>/.diagrams/`, named after the page
they belong to: `<page path with / as __ and no extension>.<kind>-<n>-<hash>.png`.
Stale files of the same page/kind/number are removed when the source changes.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

DIAGRAM_DIR = ".diagrams"
KINDS = ("mermaid", "plantuml")
TIMEOUT = 90


def _search_path() -> str:
    # GUI launches often lack the shell PATH (Homebrew, npm, sdkman)
    extra = ["/opt/homebrew/bin", "/usr/local/bin", "/home/linuxbrew/.linuxbrew/bin",
             str(Path.home() / ".local/bin"), str(Path.home() / ".npm-global/bin"),
             str(Path.home() / "node_modules/.bin")]
    return os.pathsep.join([os.environ.get("PATH", ""), *extra])


def tool_names(kind: str) -> tuple:
    return {"mermaid": ("mmdc", "mermaid-cli", "textmaid"), "plantuml": ("plantuml",)}[kind]


def find_tool(kind: str) -> str | None:
    for n in tool_names(kind):
        p = shutil.which(n, path=_search_path())
        if p:
            return p
    return None


def _stem(page: str) -> str:
    for ext in (".enc", ".md", ".markdown", ".txt"):
        if page.endswith(ext):
            page = page[: -len(ext)]
    return page.replace("/", "__")


def target_path(nb_dir: Path, page: str, kind: str, index: int, source: str, dark: bool) -> Path:
    h = hashlib.sha1(f"{kind}\n{dark}\n{source}".encode()).hexdigest()[:8]
    return nb_dir / DIAGRAM_DIR / f"{_stem(page)}.{kind}-{index}-{h}.png"


def _env() -> dict:
    return {**os.environ, "PATH": _search_path()}


def render(kind: str, source: str, out: Path, dark: bool = False) -> None:
    """Render `source` to the PNG `out`. Raises RuntimeError with a short message."""
    tool = find_tool(kind)
    if not tool:
        raise RuntimeError(f"{' / '.join(tool_names(kind))} not found in PATH")
    out.parent.mkdir(exist_ok=True)
    prefix = out.name.rsplit("-", 1)[0] + "-"
    tmp = out.with_name(f".tmp-{out.name}")
    try:
        if kind == "mermaid":
            with tempfile.TemporaryDirectory() as d:
                src = Path(d) / "in.mmd"
                src.write_text(source, encoding="utf-8")
                cmd = [tool, "-i", str(src), "-o", str(tmp), "-b", "transparent",
                       "-t", "dark" if dark else "default", "-s", "2", "-q"]
                if hasattr(os, "geteuid") and os.geteuid() == 0:  # Chromium refuses its sandbox as root
                    cfg = Path(d) / "puppeteer.json"
                    cfg.write_text(json.dumps({"args": ["--no-sandbox"]}))
                    cmd += ["-p", str(cfg)]
                r = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True,
                                   text=True, timeout=TIMEOUT, env=_env())
        else:
            cmd = [tool, "-tpng", "-pipe"] + (["-darkmode"] if dark else [])
            src_text = source if "@start" in source else f"@startuml\n{source}\n@enduml"
            r = subprocess.run(cmd, input=src_text.encode(), capture_output=True, timeout=TIMEOUT, env=_env())
            if r.returncode == 0 and r.stdout:
                tmp.write_bytes(r.stdout)
        if r.returncode != 0 or not tmp.exists() or tmp.stat().st_size == 0:
            err = r.stderr if isinstance(r.stderr, str) else r.stderr.decode("utf-8", "replace")
            lines = [ln for ln in err.strip().splitlines() if ln.strip()]
            raise RuntimeError(" ".join(lines[:2])[:240] if lines else f"rendering failed (exit {r.returncode})")
        tmp.replace(out)
        for old in out.parent.glob(prefix + "*.png"):
            if old != out:
                old.unlink(missing_ok=True)
    except subprocess.TimeoutExpired:
        raise RuntimeError("rendering timed out")
    except OSError as e:
        raise RuntimeError(str(e))
    finally:
        tmp.unlink(missing_ok=True)
