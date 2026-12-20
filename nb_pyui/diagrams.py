"""Diagram rendering through locally installed tools (mermaid-cli, PlantUML).

Generated images are cached in `<notebook>/.diagrams/`, named after the page
they belong to: `<page path with / as __ and no extension>.<kind>-<n>-<hash>.svg`.
Stale files of the same page/kind/number are removed when the source changes.
SVG keeps diagrams sharp when the preview scales them to the window width.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from . import config

DIAGRAM_DIR = ".diagrams"
KINDS = ("mermaid", "plantuml")
TIMEOUT = config.get("diagrams", "timeout")


def _search_path() -> str:
    # GUI launches often lack the shell PATH (Homebrew, npm, sdkman)
    extra = ["/opt/homebrew/bin", "/usr/local/bin", "/home/linuxbrew/.linuxbrew/bin",
             str(Path.home() / ".local/bin"), str(Path.home() / ".npm-global/bin"),
             str(Path.home() / "node_modules/.bin")]
    return os.pathsep.join([os.environ.get("PATH", ""), *extra])


def tool_names(kind: str) -> tuple:
    return tuple(config.get("diagrams", kind))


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


def is_text_tool(tool: str) -> bool:
    return Path(tool).name.startswith("termaid")


def image_format() -> str:
    """`svg` (default, sharp at any preview width) or `png`, from `diagrams.format`."""
    return config.get("diagrams", "format")


def image_width() -> int:
    """Pixel width of PNG mermaid diagrams, from `diagrams.width`."""
    return int(config.get("diagrams", "width"))


def target_path(nb_dir: Path, page: str, kind: str, index: int, source: str, dark: bool,
                fmt: str | None = None, width: int | None = None) -> Path:
    """`fmt` and `width` override `diagrams.format` / `diagrams.width` for one diagram."""
    tool = find_tool(kind)
    ext = "txt" if tool and is_text_tool(tool) else fmt or image_format()
    width = f"\n{width or image_width()}" if ext == "png" else ""
    h = hashlib.sha1(f"{kind}\n{dark}\n{source}\n{tool}{width}".encode()).hexdigest()[:8]
    return nb_dir / DIAGRAM_DIR / f"{_stem(page)}.{kind}-{index}-{h}.{ext}"


def _env() -> dict:
    return {**os.environ, "PATH": _search_path()}


def find_browser() -> str | None:
    """A Chrome/Chromium binary for mermaid-cli (puppeteer's own download is often missing)."""
    if os.environ.get("PUPPETEER_EXECUTABLE_PATH"):
        return os.environ["PUPPETEER_EXECUTABLE_PATH"]
    for n in ("chromium", "chromium-browser", "google-chrome", "google-chrome-stable", "chrome",
              "brave-browser", "microsoft-edge"):
        p = shutil.which(n, path=_search_path())
        if p and not os.path.realpath(p).startswith("/snap/") and Path(p).name != "snap":
            return p
    for p in ("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
              "/Applications/Chromium.app/Contents/MacOS/Chromium",
              "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser",
              "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"):
        if os.path.exists(p):
            return p
    return None


def _scale_png(path: Path, width: int) -> None:
    """Scale a PNG to exactly `width` px, keeping its aspect ratio. mmdc's `-w` only sets the
    page viewport, so the rendered image keeps the diagram's own size."""
    try:
        from PySide6.QtCore import Qt
        from PySide6.QtGui import QImage
    except ImportError as e:
        raise RuntimeError(f"PySide6 is needed to size PNG diagrams: {e}")
    img = QImage(str(path))
    if img.isNull() or img.width() == width:
        return
    img.scaledToWidth(width, Qt.TransformationMode.SmoothTransformation).save(str(path), "PNG")


def render(kind: str, source: str, out: Path, dark: bool = False,
           fmt: str | None = None, width: int | None = None) -> None:
    """Render `source` to `out` (SVG or PNG per `fmt` / `diagrams.format`, text for termaid;
    `width` overrides `diagrams.width` for PNG). Raises RuntimeError with a short message."""
    tool = find_tool(kind)
    if not tool:
        raise RuntimeError(f"{' / '.join(tool_names(kind))} not found in PATH")
    fmt = fmt or image_format()
    width = width or image_width()
    out.parent.mkdir(exist_ok=True)
    prefix = out.name.rsplit("-", 1)[0] + "-"
    if is_text_tool(tool):  # termaid renders mermaid as unicode text
        try:
            r = subprocess.run([tool], input=source.encode(), capture_output=True, timeout=TIMEOUT,
                               env=_env())
        except (OSError, subprocess.TimeoutExpired) as e:
            raise RuntimeError(str(e))
        txt = re.sub(r"\x1b\[[0-9;]*[A-Za-z]", "", r.stdout.decode("utf-8", "replace"))
        if r.returncode != 0 or not txt.strip():
            err = r.stderr.decode("utf-8", "replace").strip().splitlines()
            raise RuntimeError(err[0][:200] if err else "termaid failed")
        out.write_text(txt, encoding="utf-8")
        for old in out.parent.glob(prefix + "*"):
            if old != out:
                old.unlink(missing_ok=True)
        return
    tmp = out.with_name(f".tmp-{out.name}")
    try:
        if kind == "mermaid":
            with tempfile.TemporaryDirectory() as d:
                src = Path(d) / "in.mmd"
                src.write_text(source, encoding="utf-8")
                cfg_mermaid = Path(d) / "mermaid.json"
                cmd = [tool, "-i", str(src), "-o", str(tmp), "-b", "transparent",
                       "-t", "dark" if dark else "default", "-q"]
                if fmt == "svg":
                    # Qt's SVG renderer ignores <foreignObject>, which mermaid uses for HTML labels
                    cfg_mermaid.write_text(json.dumps({"htmlLabels": False, "flowchart": {"htmlLabels": False}}))
                    cmd += ["-c", str(cfg_mermaid)]
                else:
                    cmd += ["-s", "2", "-w", str(width)]
                conf: dict = {}
                if hasattr(os, "geteuid") and os.geteuid() == 0:  # Chromium refuses its sandbox as root
                    conf["args"] = ["--no-sandbox"]
                browser = find_browser()
                if browser:
                    conf["executablePath"] = browser
                if conf:
                    cfg = Path(d) / "puppeteer.json"
                    cfg.write_text(json.dumps(conf))
                    cmd += ["-p", str(cfg)]
                r = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True,
                                   text=True, timeout=TIMEOUT, env=_env())
                if r.returncode != 0 and "-w" in cmd and "unknown option" in r.stderr.lower():
                    # some mmdc builds lack --width; render at their default width instead
                    i = cmd.index("-w")
                    del cmd[i:i + 2]
                    r = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True,
                                       text=True, timeout=TIMEOUT, env=_env())
        else:
            cmd = [tool, f"-t{fmt}", "-pipe"] + (["-darkmode"] if dark else [])
            src_text = source if "@start" in source else f"@startuml\n{source}\n@enduml"
            r = subprocess.run(cmd, input=src_text.encode(), capture_output=True, timeout=TIMEOUT, env=_env())
            if r.returncode == 0 and r.stdout:
                tmp.write_bytes(r.stdout)
        if r.returncode != 0 or not tmp.exists() or tmp.stat().st_size == 0:
            err = r.stderr if isinstance(r.stderr, str) else r.stderr.decode("utf-8", "replace")
            lines = [ln for ln in err.strip().splitlines() if ln.strip()]
            msg = " ".join(lines[:2])[:240] if lines else f"rendering failed (exit {r.returncode})"
            if "ERR_ACCESS_DENIED" in err:
                msg = "browser sandbox cannot read mmdc files (snap/flatpak Chromium?); install termaid (pip install termaid) or a non-snap Chrome"
            if "Could not find" in err and "chrome" in err.lower():
                msg = "mmdc needs a browser: install Chrome/Chromium or run `npx puppeteer browsers install chrome-headless-shell`"
            raise RuntimeError(msg)
        if kind == "mermaid" and fmt == "png":
            _scale_png(tmp, width)
        tmp.replace(out)
        for old in out.parent.glob(prefix + "*"):
            if old != out:
                old.unlink(missing_ok=True)
    except subprocess.TimeoutExpired:
        raise RuntimeError("rendering timed out")
    except OSError as e:
        raise RuntimeError(str(e))
    finally:
        tmp.unlink(missing_ok=True)
