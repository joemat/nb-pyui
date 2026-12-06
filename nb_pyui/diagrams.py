"""Diagram rendering through locally installed tools (mermaid-cli, PlantUML).

Generated images are cached in `<notebook>/.diagrams/`, named after the page
they belong to: `<page path with / as __ and no extension>.<kind>-<n>-<hash>.png`.
Stale files of the same page/kind/number are removed when the source changes.
"""
from __future__ import annotations

import hashlib
import shutil
import subprocess
import tempfile
from pathlib import Path

DIAGRAM_DIR = ".diagrams"
KINDS = ("mermaid", "plantuml")
TIMEOUT = 90


def find_tool(kind: str) -> str | None:
    names = {"mermaid": ("mmdc",), "plantuml": ("plantuml",)}[kind]
    for n in names:
        p = shutil.which(n)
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


def render(kind: str, source: str, out: Path, dark: bool = False) -> None:
    """Render `source` to the PNG `out`. Raises RuntimeError with a short message."""
    tool = find_tool(kind)
    if not tool:
        raise RuntimeError(f"{'mmdc' if kind == 'mermaid' else 'plantuml'} is not installed")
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
                r = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True,
                                   text=True, timeout=TIMEOUT)
        else:
            cmd = [tool, "-tpng", "-pipe"] + (["-darkmode"] if dark else [])
            src_text = source if "@start" in source else f"@startuml\n{source}\n@enduml"
            r = subprocess.run(cmd, input=src_text.encode(), capture_output=True, timeout=TIMEOUT)
            if r.returncode == 0 and r.stdout:
                tmp.write_bytes(r.stdout)
        if r.returncode != 0 or not tmp.exists() or tmp.stat().st_size == 0:
            err = r.stderr if isinstance(r.stderr, str) else r.stderr.decode("utf-8", "replace")
            lines = [ln for ln in err.strip().splitlines() if ln.strip()]
            raise RuntimeError(lines[0][:200] if lines else "rendering failed")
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
