"""Data layer for nb-pyui: works directly on the nb notebooks on disk.

Pure standard library (no Qt), so it can be tested without a display.
"""
from __future__ import annotations

import mimetypes
import os
import re
import shutil
import subprocess
import threading
import time
from datetime import datetime
from pathlib import Path

from . import config

PAGE_EXTS = (".md", ".markdown", ".txt")
DELAY_SECONDS = config.get("git", "commit_delay_seconds")
MAX_SEARCH_FILE = 2 * 1024 * 1024
MAX_RESULTS = 300
GENERIC_NAMES = {"image", "blob", "file", "unnamed", "untitled"}
OPENSSL_VARIANTS = [
    ["-aes-256-cbc", "-md", "sha512", "-pbkdf2", "-iter", "10000"],
    ["-aes-256-cbc", "-md", "sha256", "-pbkdf2"],
    ["-aes-256-cbc", "-md", "sha256"],
    ["-aes-256-cbc", "-md", "md5"],
]


class NbError(Exception):
    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


class Conflict(NbError):
    def __init__(self, message: str = "File changed on disk"):
        super().__init__(message, 409)


class WrongPassword(NbError):
    def __init__(self):
        super().__init__("Wrong password or unsupported encryption", 403)


# ---------------------------------------------------------------- front matter

_FM_KEY = re.compile(r"^([A-Za-z0-9_-]+)\s*:\s*(.*?)\s*$")


def _split_fm(text: str):
    """Return (lines, start, end) of the front matter block or None."""
    lines = text.splitlines(keepends=True)
    if not lines or lines[0].rstrip("\r\n") != "---":
        return None
    for i in range(1, len(lines)):
        if lines[i].rstrip("\r\n") in ("---", "..."):
            return lines, 0, i
    return None


def _unquote(v: str) -> str:
    if len(v) >= 2 and v[0] == v[-1] == '"':
        return re.sub(r'\\(["\\])', r"\1", v[1:-1])
    if len(v) >= 2 and v[0] == v[-1] == "'":
        return v[1:-1]
    return v


def front_matter(text: str) -> dict:
    blk = _split_fm(text)
    out = {}
    if not blk:
        return out
    lines, a, b = blk
    for ln in lines[a + 1:b]:
        m = _FM_KEY.match(ln.rstrip("\r\n"))
        if m:
            out[m.group(1)] = _unquote(m.group(2))
    return out


def strip_front_matter(text: str) -> tuple[str, int]:
    """Return (body, number_of_removed_lines)."""
    blk = _split_fm(text)
    if not blk:
        return text, 0
    lines, _, b = blk
    return "".join(lines[b + 1:]), b + 1


def _quote(v: str) -> str:
    return '"' + v.replace("\\", "\\\\").replace('"', '\\"') + '"'


def set_front_matter(text: str, changes: dict) -> str:
    """Set/remove keys (value None removes). Other lines stay untouched."""
    nl = "\r\n" if text.split("\n", 1)[0].endswith("\r") else "\n"
    blk = _split_fm(text)
    if blk:
        lines, a, b = blk
        head, body, rest = lines[a + 1:b], lines[a], lines[b:]
    else:
        head, rest = [], None
    head = list(head)

    def fmt(k, v):
        if k == "favorite":
            return "true" if v else "false"
        if k == "favorite_group":
            return _quote(str(v))
        return str(int(v))

    for k, v in changes.items():
        idx = next((i for i, ln in enumerate(head)
                    if (m := _FM_KEY.match(ln.rstrip("\r\n"))) and m.group(1) == k), None)
        if v is None:
            if idx is not None:
                del head[idx]
        else:
            line = f"{k}: {fmt(k, v)}{nl}"
            if idx is None:
                head.append(line)
            else:
                head[idx] = line
    if blk:
        if not head:
            return "".join(rest[1:])
        return "".join([body] + head + rest)
    if not head:
        return text
    return f"---{nl}" + "".join(head) + f"---{nl}" + text


# ----------------------------------------------------------------------- misc

def strip_ext(name: str) -> str:
    if name.endswith(".enc"):
        name = name[:-4]
    for e in PAGE_EXTS:
        if name.endswith(e):
            return name[: -len(e)]
    return name


def slugify(title: str) -> str:
    s = re.sub(r"[^\w\- ]", "", title).strip()
    s = re.sub(r" +", "-", s)[:80].strip("-")
    return s or datetime.now().strftime("%Y%m%d%H%M%S")


def safe_filename(name: str, mime: str = "", exact: bool = False) -> str:
    base = re.split(r"[\\/]", name or "")[-1]
    stem, dot, ext = base.rpartition(".")
    if not dot:
        stem, ext = base, ""
    ext = re.sub(r"[^a-z0-9_.]", "", ext.lower())[:12]
    if not ext and mime:
        known = {"image/png": "png", "image/jpeg": "jpg", "image/gif": "gif",
                 "image/webp": "webp", "image/svg+xml": "svg", "image/avif": "avif",
                 "application/pdf": "pdf", "text/plain": "txt"}
        ext = known.get(mime) or (mimetypes.guess_extension(mime) or "").lstrip(".")
    stem = re.sub(r"[^\w\-]+", "-", stem).strip("-._")[:100]
    if not stem or (not exact and stem.lower() in GENERIC_NAMES):
        stem = datetime.now().strftime("pasted-%Y%m%d-%H%M%S")
    return f"{stem}.{ext}" if ext else stem


def parse_head(path: Path, enc: bool):
    """Return (title, done) from the first 80 lines."""
    if enc:
        return strip_ext(path.name), False
    title, done = "", False
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            head = [next(f, None) for _ in range(80)]
    except OSError:
        return path.name, False
    text = "".join(x for x in head if x is not None)
    fm = front_matter(text)
    body, _ = strip_front_matter(text)
    if fm.get("title"):
        title = fm["title"]
    for ln in body.splitlines():
        m = re.match(r"^#\s+(.*?)\s*$", ln)
        if m:
            t = m.group(1)
            c = re.match(r"^\[([ xX])\]\s+(.*)$", t)
            if c:
                done = c.group(1) in "xX"
                t = c.group(2)
            if not title:
                title = t
            break
    return title or path.name, done


def relative_time(ts: float, now: float | None = None) -> str:
    d = (now or time.time()) - ts
    if d < 60:
        return "just now"
    if d < 3600:
        return f"{int(d // 60)} min ago"
    if d < 86400:
        return f"{int(d // 3600)} h ago"
    if d < 7 * 86400:
        n = int(d // 86400)
        return "yesterday" if n == 1 else f"{n} days ago"
    return datetime.fromtimestamp(ts).strftime("%b %d, %Y")


def read_bytes_head(p: Path, n: int = 8) -> bytes:
    with open(p, "rb") as f:
        return f.read(n)


# ---------------------------------------------------------------------- store

class Store:
    def __init__(self, root: str | os.PathLike | None = None, nb_bin: str | None = None):
        self.root = Path(root or os.environ.get("NB_DIR") or Path.home() / ".nb").expanduser()
        self.nb_bin = nb_bin or shutil.which("nb") or "nb"
        self.lock = threading.RLock()
        self.git_lock = threading.Lock()
        self.timers: dict[tuple, threading.Timer] = {}

    # --- paths
    def resolve(self, nb: str, rel: str = "") -> Path:
        if not nb or "/" in nb or "\\" in nb or nb.startswith("."):
            raise NbError("Invalid path")
        base = self.root / nb
        if not base.is_dir():
            raise NbError("Notebook not found", 404)
        parts = [p for p in rel.split("/") if p]
        if any(p.startswith(".") for p in parts):
            raise NbError("Hidden paths are not available")
        target = os.path.realpath(base.joinpath(*parts))
        rb = os.path.realpath(base)
        if target != rb and not target.startswith(rb + os.sep):
            raise NbError("Invalid path")
        return Path(target) if parts else Path(rb)

    # --- notebooks / tree
    def notebooks(self) -> list[str]:
        out = []
        if self.root.is_dir():
            for d in self.root.iterdir():
                if (d.is_dir() and not d.name.startswith(".") and not (d / ".archived").exists()
                        and ((d / ".git").exists() or (d / ".index").exists())):
                    out.append(d.name)
        return sorted(out, key=str.lower)

    def current(self) -> str:
        try:
            return (self.root / ".current").read_text().strip()
        except OSError:
            return ""

    def tree(self, nb: str) -> list[dict]:
        base = self.root / nb
        items: list[dict] = []

        def walk(d: Path, rel: str):
            try:
                entries = sorted(d.iterdir(), key=lambda p: p.name.lower())
            except OSError:
                return
            for e in entries:
                if e.name.startswith("."):
                    continue
                r = f"{rel}{e.name}"
                if e.is_dir():
                    if not rel and e.name == "assets":
                        continue
                    items.append({"nb": nb, "type": "folder", "path": r, "name": e.name})
                    walk(e, r + "/")
                    continue
                enc = e.name.endswith(".enc")
                if not (enc or e.name.endswith(PAGE_EXTS)):
                    continue
                todo = e.name.endswith(".todo.md")
                title, done = parse_head(e, enc)
                fav, group, order = False, "", None
                if not enc:
                    try:
                        with open(e, encoding="utf-8", errors="replace") as f:
                            fm = front_matter("".join(next(f, "") for _ in range(80)))
                    except OSError:
                        fm = {}
                    if fm.get("favorite", "").lower() == "true":
                        fav = True
                        group = fm.get("favorite_group", "")
                        try:
                            order = int(fm["favorite_order"])
                        except (KeyError, ValueError):
                            order = None
                it = {"nb": nb, "type": "todo" if todo else "page", "path": r, "name": e.name,
                      "title": title, "done": done and todo, "fav": fav, "group": group,
                      "order": order, "mtime": e.stat().st_mtime, "enc": enc}
                items.append(it)

        walk(base, "")
        return items

    def all_items(self) -> list[dict]:
        out = []
        for nb in self.notebooks():
            out += self.tree(nb)
        return out

    # --- files
    @staticmethod
    def mtime(p: Path) -> str:
        return str(p.stat().st_mtime_ns)

    def read(self, nb: str, rel: str) -> tuple[str, str]:
        if rel.endswith(".enc"):
            raise NbError("Encrypted page: unlock it with a password first")
        p = self.resolve(nb, rel)
        if not p.is_file():
            raise NbError("File not found", 404)
        return p.read_bytes().decode("utf-8", errors="replace"), self.mtime(p)

    def write(self, nb: str, rel: str, content: str, mtime: str | None = None,
              force: bool = False, auto: bool = False, password: str | None = None) -> str:
        p = self.resolve(nb, rel)
        with self.lock:
            if not p.is_file():
                raise NbError("File not found", 404)
            if mtime and not force and self.mtime(p) != mtime:
                raise Conflict()
            if rel.endswith(".enc"):
                data = self._encrypt_like(p, content, password)
                tmp = p.with_name(p.name + ".part")
                tmp.write_bytes(data)
                os.replace(tmp, p)
            else:
                with open(p, "w", encoding="utf-8", newline="") as f:
                    f.write(content)
            new = self.mtime(p)
        self.finish(nb, f"Edit: {rel}", delayed=auto)
        return new

    def create(self, nb: str, folder: str, kind: str, title: str) -> str:
        title = title.strip()
        if kind not in ("page", "todo", "folder") or not title:
            raise NbError("Kind and title are required")
        d = self.resolve(nb, folder)
        if not d.is_dir():
            raise NbError("Folder not found", 404)
        prefix = f"{folder}/" if folder else ""
        with self.lock:
            if kind == "folder":
                p = d / title
                if p.exists():
                    raise NbError("A folder with that name already exists", 409)
                p.mkdir()
                rel = prefix + title
            else:
                ext = ".todo.md" if kind == "todo" else ".md"
                slug = slugify(title)
                name, n = slug + ext, 2
                while (d / name).exists():
                    name, n = f"{slug}-{n}{ext}", n + 1
                head = f"# [ ] {title}" if kind == "todo" else f"# {title}"
                (d / name).write_text(head + "\n\n", encoding="utf-8")
                rel = prefix + name
        if kind != "folder":
            self.finish(nb, f"Add: {rel}")
        return rel

    def delete(self, nb: str, rel: str):
        if not rel:
            raise NbError("Refusing to delete a whole notebook")
        p = self.resolve(nb, rel)
        with self.lock:
            if not p.exists():
                raise NbError("Not found", 404)
            shutil.rmtree(p) if p.is_dir() else p.unlink()
        self.finish(nb, f"Delete: {rel}")

    def set_todo(self, nb: str, rel: str, done: bool) -> tuple[str, str]:
        if not rel.endswith(".todo.md"):
            raise NbError("Not a task")
        p = self.resolve(nb, rel)
        with self.lock:
            text = p.read_text(encoding="utf-8", errors="replace")
            mark = "[x]" if done else "[ ]"
            lines = text.splitlines(keepends=True)
            for i, ln in enumerate(lines):
                if re.match(r"^#\s+\[[ xX]\]", ln):
                    lines[i] = re.sub(r"\[[ xX]\]", mark, ln, count=1)
                    break
            else:
                for i, ln in enumerate(lines):
                    if re.match(r"^#\s", ln):
                        lines[i] = re.sub(r"^#\s+", f"# {mark} ", ln, count=1)
                        break
                else:
                    lines.insert(0, f"# {mark} {p.name}\n")
            text = "".join(lines)
            p.write_text(text, encoding="utf-8")
            m = self.mtime(p)
        self.finish(nb, f"{'Do' if done else 'Undo'}: {rel}")
        return text, m

    def set_meta(self, items: list[tuple[str, str, dict]]):
        for nb, rel, changes in items:
            if rel.endswith(".enc"):
                raise NbError("Encrypted pages cannot be favorited")
            for k in changes:
                if k not in ("favorite", "favorite_group", "favorite_order"):
                    raise NbError(f"Unsupported metadata key: {k}")
        for nb, rel, changes in items:
            p = self.resolve(nb, rel)
            with self.lock:
                text = p.read_bytes().decode("utf-8", errors="replace")
                new = set_front_matter(text, changes)
                if new != text:
                    with open(p, "w", encoding="utf-8", newline="") as f:
                        f.write(new)
            self.finish(nb, f"Meta: {rel}" if len(items) == 1 else f"Meta: {len(items)} files",
                        delayed=True)

    def rename(self, nb: str, rel: str, name: str) -> str:
        if not rel:
            raise NbError("Refusing to rename a notebook")
        name = name.strip()
        if "/" in name or "\\" in name:
            raise NbError("Renaming does not move files; use a plain name")
        name = re.sub(r'[:*?"<>|\x00-\x1f]', "-", name)
        name = re.sub(r"\s+", "-", name).lstrip(".")[:200]
        if not name:
            raise NbError("A name is required")
        p = self.resolve(nb, rel)
        if p.is_file() and not name.endswith(PAGE_EXTS + (".enc",)):
            old = p.name
            for e in (".todo.md", ".md.enc", ".markdown", ".md", ".txt", ".enc"):
                if old.endswith(e):
                    name += e
                    break
        if name == p.name:
            raise NbError("That is already the name")
        dst = p.with_name(name)
        if dst.exists():
            raise NbError("A file or folder with that name already exists", 409)
        parent = rel.rsplit("/", 1)[0] + "/" if "/" in rel else ""
        new_rel = parent + name
        with self.lock:
            if not p.exists():
                raise NbError("Not found", 404)
            os.rename(p, dst)  # same folder; the nb index is reconciled in the background commit
        self.finish(nb, f"Rename: {rel} to {new_rel}")
        return new_rel

    def move(self, nb: str, rel: str, dest_folder: str) -> str:
        """Move a file or folder into `dest_folder` ('' = notebook root) of the same notebook."""
        if not rel:
            raise NbError("Refusing to move a notebook")
        p = self.resolve(nb, rel)
        dest = self.resolve(nb, dest_folder) if dest_folder else self.root / nb
        if not p.exists():
            raise NbError("Not found", 404)
        if not dest.is_dir():
            raise NbError("Destination is not a folder")
        if dest_folder == rel or dest_folder.startswith(rel + "/"):
            raise NbError("Cannot move a folder into itself")
        new_rel = (dest_folder + "/" if dest_folder else "") + p.name
        if new_rel == rel:
            raise NbError("Already in that folder")
        target = dest / p.name
        if target.exists():
            raise NbError("A file or folder with that name already exists there", 409)
        with self.lock:
            shutil.move(str(p), str(target))
        self.finish(nb, f"Move: {rel} to {new_rel}")
        return new_rel

    # --- assets
    def asset_name(self, nb: str, name: str, mime: str = "", exact: bool = False) -> str:
        d = self.resolve(nb) / "assets"
        base = safe_filename(name, mime, exact)
        stem, dot, ext = base.rpartition(".")
        if not dot:
            stem, ext = base, ""
        cand, n = base, 2
        while (d / cand).exists():
            cand = f"{stem}-{n}" + (f".{ext}" if ext else "")
            n += 1
        return cand

    def add_asset(self, nb: str, data: bytes, name: str, mime: str = "", exact: bool = True,
                  max_bytes: int = 100 * 1024 * 1024) -> str:
        if not data:
            raise NbError("Empty upload")
        if len(data) > max_bytes:
            raise NbError(f"File is larger than {max_bytes // 1048576} MB", 413)
        d = self.resolve(nb) / "assets"
        with self.lock:
            d.mkdir(exist_ok=True)
            final = self.asset_name(nb, name, mime, exact)
            (d / final).write_bytes(data)
        self.finish(nb, f"Add: assets/{final}")
        return final

    # --- search
    @staticmethod
    def parse_terms(q: str) -> list[str]:
        terms = [a or b for a, b in re.findall(r'"([^"]*)"|(\S+)', q)]
        return [t.lower() for t in terms if t.strip()][:8]

    @staticmethod
    def tag_re(tag: str):
        return re.compile(r"(?<![\w#&/])" + re.escape(tag) + r"(?![\w/-])", re.I)

    def search(self, q: str) -> dict:
        terms = self.parse_terms(q)
        tag_res = {t: self.tag_re(t) for t in terms if re.fullmatch(r"#[A-Za-z][\w/-]*", t)}
        if not terms:
            return {"terms": [], "results": [], "paths": [], "total": 0, "truncated": False}
        hits = []
        for it in self.all_items():
            if it["type"] == "folder":
                continue
            path_l = it["path"].lower()
            if it["enc"]:
                if not tag_res and all(t in path_l for t in terms):
                    hits.append((1000, {**it, "title": strip_ext(it["name"]), "count": 0,
                                        "snippets": []}))
                continue
            p = self.root / it["nb"] / it["path"]
            try:
                text = p.read_text(encoding="utf-8", errors="replace") \
                    if p.stat().st_size <= MAX_SEARCH_FILE else ""
            except OSError:
                continue
            tl = text.lower()

            def has(t):
                return bool(tag_res[t].search(text)) if t in tag_res else (t in path_l or t in tl)

            def occ(s, t):
                return len(tag_res[t].findall(s)) if t in tag_res else s.lower().count(t)

            def at(s, t):
                if t in tag_res:
                    m = tag_res[t].search(s)
                    return m.start() if m else -1
                return s.lower().find(t)

            if not all(has(t) for t in terms):
                continue
            count = sum(occ(text, t) for t in terms)
            snippets = []
            for i, ln in enumerate(text.splitlines()):
                pos = [p for p in (at(ln, t) for t in terms) if p >= 0]
                if not pos:
                    continue
                s = ln.strip()
                if len(s) > 200:
                    st = max(0, min(pos) - 60)
                    s = ("…" if st else "") + ln[st:st + 200] + "…"
                snippets.append({"line": i, "text": s})
                if len(snippets) == 3:
                    break
            title_l = it["title"].lower()
            rank = (1000 if all(t in path_l or t in title_l for t in terms) else 0) + min(count, 500)
            hits.append((rank, {**it, "count": count, "snippets": snippets}))
        hits.sort(key=lambda h: (-h[0], h[1]["nb"], h[1]["path"]))
        return {"terms": terms, "results": [h[1] for h in hits[:MAX_RESULTS]],
                "paths": [f"{h[1]['nb']}:{h[1]['path']}" for h in hits],
                "total": len(hits), "truncated": len(hits) > MAX_RESULTS}

    # --- encryption
    @staticmethod
    def _pipe_run(cmd: list[str], pw: str, stdin: bytes, pw_flag: str):
        r, w = os.pipe()
        try:
            os.write(w, pw.encode())
            os.close(w)
            w = -1
            full = [c.replace("{fd}", str(r)) for c in cmd]
            return subprocess.run(full, input=stdin, capture_output=True, pass_fds=(r,), timeout=60)
        except FileNotFoundError:
            raise NbError(f"{cmd[0]} is not installed", 501)
        finally:
            os.close(r)
            if w != -1:
                os.close(w)

    @staticmethod
    def _valid(b: bytes):
        if b"\x00" in b:
            return None
        try:
            return b.decode("utf-8")
        except UnicodeDecodeError:
            return None

    def _decrypt(self, data: bytes, pw: str):
        """Return (text, method) where method describes how to re-encrypt."""
        if not pw or "\n" in pw or "\r" in pw:
            raise NbError("A password is required")
        if data.startswith(b"Salted__"):
            for v in OPENSSL_VARIANTS:
                r = self._pipe_run(["openssl", "enc", "-d", *v, "-pass", "fd:{fd}"], pw, data, "")
                if r.returncode == 0 and (t := self._valid(r.stdout)) is not None:
                    return t, ("openssl", v)
        else:
            r = self._pipe_run(["gpg", "--batch", "--quiet", "--yes", "--pinentry-mode", "loopback",
                                "--passphrase-fd", "{fd}", "--decrypt"], pw, data, "")
            if r.returncode == 0 and (t := self._valid(r.stdout)) is not None:
                return t, ("gpg", data.startswith(b"-----BEGIN PGP"))
        raise WrongPassword()

    def decrypt(self, nb: str, rel: str, pw: str) -> tuple[str, str]:
        p = self.resolve(nb, rel)
        if not p.is_file():
            raise NbError("Encrypted page not found", 404)
        text, _ = self._decrypt(p.read_bytes(), pw)
        return text, self.mtime(p)

    def _encrypt_like(self, p: Path, content: str, pw: str | None) -> bytes:
        if not pw:
            raise NbError("A password is required")
        _, (tool, how) = self._decrypt(p.read_bytes(), pw)
        data = content.encode("utf-8")
        if tool == "openssl":
            r = self._pipe_run(["openssl", "enc", *how, "-salt", "-pass", "fd:{fd}"], pw, data, "")
        else:
            cmd = ["gpg", "--batch", "--quiet", "--yes", "--pinentry-mode", "loopback",
                   "--passphrase-fd", "{fd}", "--symmetric", "--cipher-algo", "AES256"]
            if how:
                cmd.append("--armor")
            r = self._pipe_run(cmd, pw, data, "")
        if r.returncode != 0:
            raise NbError("Encryption failed", 500)
        return r.stdout

    # --- git / index
    def finish(self, nb: str, message: str, delayed: bool = False):
        if not delayed:
            threading.Thread(target=self._commit, args=(nb, message), daemon=True).start()
            return
        key = (nb, message)
        with self.lock:
            old = self.timers.pop(key, None)
            if old:
                old.cancel()
            t = threading.Timer(DELAY_SECONDS, self._fire, args=(key,))
            t.daemon = True
            self.timers[key] = t
            t.start()

    def _fire(self, key):
        with self.lock:
            self.timers.pop(key, None)
        self._commit(*key)

    def flush(self):
        """Run pending delayed commits now (call on exit)."""
        with self.lock:
            pending = list(self.timers.items())
            self.timers.clear()
        for key, t in pending:
            t.cancel()
            self._commit(*key)

    def _commit(self, nb: str, message: str):
        with self.git_lock:
            base = self.root / nb
            try:
                subprocess.run([self.nb_bin, f"{nb}:index", "reconcile"], stdin=subprocess.DEVNULL,
                               capture_output=True, timeout=60)
            except (OSError, subprocess.SubprocessError):
                pass
            if (base / ".git").exists():
                try:
                    subprocess.run(["git", "-C", str(base), "add", "-A"],
                                   stdin=subprocess.DEVNULL, capture_output=True)
                    subprocess.run(["git", "-C", str(base), "commit", "-q", "-m", f"[nb] {message}"],
                                   stdin=subprocess.DEVNULL, capture_output=True)
                except OSError:
                    pass

    def sync(self, nb: str) -> str:
        """Commit pending changes, then pull --rebase and push the notebook's git remote."""
        self.flush()
        base = self.root / nb
        if not (base / ".git").exists():
            raise NbError("This notebook is not a git repository")
        env = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}

        def git(*args):
            try:
                r = subprocess.run(["git", "-C", str(base), *args], stdin=subprocess.DEVNULL,
                                   capture_output=True, text=True, timeout=120, env=env)
            except (OSError, subprocess.SubprocessError) as e:
                raise NbError(f"git failed: {e}", 500)
            if r.returncode:
                raise NbError((r.stderr or r.stdout).strip().splitlines()[-1] if (r.stderr or r.stdout).strip()
                              else f"git {args[0]} failed", 500)
            return r.stdout

        with self.git_lock:
            if subprocess.run(["git", "-C", str(base), "remote"], capture_output=True, text=True,
                              stdin=subprocess.DEVNULL).stdout.strip() == "":
                raise NbError("This notebook has no git remote")
            git("add", "-A")
            subprocess.run(["git", "-C", str(base), "commit", "-q", "-m", "[nb] Sync"],
                           stdin=subprocess.DEVNULL, capture_output=True)
            has_up = subprocess.run(["git", "-C", str(base), "rev-parse", "--abbrev-ref", "@{u}"],
                                    capture_output=True, stdin=subprocess.DEVNULL).returncode == 0
            if has_up:
                git("pull", "--rebase", "--autostash")
                git("push")
            else:
                git("push", "-u", git("remote").split()[0], "HEAD")
        try:
            subprocess.run([self.nb_bin, f"{nb}:index", "reconcile"], stdin=subprocess.DEVNULL,
                           capture_output=True, timeout=60)
        except (OSError, subprocess.SubprocessError):
            pass
        return "Synced"


# --------------------------------------------------------------------- links

def resolve_wikilink(target: str, items: list[dict], notebooks: list[str], cur_nb: str):
    """Resolve [[target]] to an item following the spec's six rules."""
    t = target.strip()
    only = None
    if ":" in t:
        pre, rest = t.split(":", 1)
        if pre in notebooks:
            only, t = pre, rest
    t = t.lstrip("/")

    def norm(s):
        s = s.lower()
        if s.endswith(".enc"):
            s = s[:-4]
        for e in PAGE_EXTS:
            if s.endswith(e):
                return s[: -len(e)]
        return s

    cands = [i for i in items if i["type"] != "folder" and (only is None or i["nb"] == only)]
    cands.sort(key=lambda i: i["nb"] != cur_nb)
    tl, tn = t.lower(), norm(t)
    rules = [
        lambda i: i["path"].lower() == tl,
        lambda i: norm(i["path"]) == tn,
        lambda i: i["name"].lower() == tl,
        lambda i: norm(i["name"]) == tn,
        lambda i: i["title"].lower() == tl,
        lambda i: norm(i["path"]).endswith("/" + tn),
    ]
    for rule in rules:
        for i in cands:
            if rule(i):
                return i
    return None
