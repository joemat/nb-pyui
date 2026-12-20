"""Markdown -> Jira wiki markup / Typst converters and preview preprocessing."""
from __future__ import annotations

import re
from pathlib import Path
from urllib.parse import quote

from .core import strip_front_matter

_FENCE = re.compile(r"^\s*(`{3,}|~{3,})\s*([\w+#.-]*)")
_WIDTH = re.compile(r"\bwidth\s*=\s*(\d+(?:\.\d+)?)\s*(px|%)?", re.I)
_FORMAT = re.compile(r"\bformat\s*=\s*(png|svg)\b", re.I)
_LIST = re.compile(r"^(\s*)([-*+]|\d+[.)])\s+(.*)$")
_TASK = re.compile(r"^\[([ xX])\]\s+(.*)$")
_HEAD = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")
_HR = re.compile(r"^\s*([-*_])(\s*\1){2,}\s*$")
_TABLE_SEP = re.compile(r"^\s*\|?\s*:?-+:?\s*(\|\s*:?-+:?\s*)*\|?\s*$")


def parse_blocks(text: str) -> list[dict]:
    """Very small markdown block parser (enough for the exporters)."""
    body, _ = strip_front_matter(text)
    lines = body.splitlines()
    out: list[dict] = []
    i = 0
    while i < len(lines):
        ln = lines[i]
        if not ln.strip():
            i += 1
            continue
        m = _FENCE.match(ln)
        if m:
            fence, lang = m.group(1), m.group(2)
            buf = []
            i += 1
            while i < len(lines) and not lines[i].strip().startswith(fence[0] * len(fence)):
                buf.append(lines[i])
                i += 1
            i += 1
            out.append({"t": "code", "lang": lang, "text": "\n".join(buf)})
        elif (m := _HEAD.match(ln)):
            out.append({"t": "h", "level": len(m.group(1)), "text": m.group(2)})
            i += 1
        elif _HR.match(ln):
            out.append({"t": "hr"})
            i += 1
        elif ln.lstrip().startswith(">"):
            buf = []
            while i < len(lines) and lines[i].lstrip().startswith(">"):
                buf.append(re.sub(r"^\s*>\s?", "", lines[i]))
                i += 1
            out.append({"t": "quote", "blocks": parse_blocks("\n".join(buf))})
        elif "|" in ln and i + 1 < len(lines) and _TABLE_SEP.match(lines[i + 1]) and "-" in lines[i + 1]:
            def cells(s):
                s = s.strip().strip("|")
                return [c.strip() for c in s.split("|")]
            aligns = []
            for c in cells(lines[i + 1]):
                aligns.append("center" if c.startswith(":") and c.endswith(":") else
                              "right" if c.endswith(":") else "left")
            head = cells(ln)
            rows = []
            i += 2
            while i < len(lines) and "|" in lines[i] and lines[i].strip():
                rows.append(cells(lines[i]))
                i += 1
            out.append({"t": "table", "head": head, "rows": rows, "aligns": aligns})
        elif _LIST.match(ln):
            items = []
            while i < len(lines) and (_LIST.match(lines[i]) or (lines[i].startswith("  ") and lines[i].strip() and items)):
                m = _LIST.match(lines[i])
                if m:
                    indent = len(m.group(1).replace("\t", "  "))
                    txt = m.group(3)
                    task = _TASK.match(txt)
                    state = None
                    if task:
                        state, txt = task.group(1) in "xX", task.group(2)
                    items.append({"indent": indent, "ordered": m.group(2)[0].isdigit(),
                                  "num": int(m.group(2)[:-1]) if m.group(2)[0].isdigit() else 0,
                                  "text": txt, "task": state})
                else:
                    items[-1]["text"] += " " + lines[i].strip()
                i += 1
            out.append({"t": "list", "items": items})
        else:
            buf = []
            while i < len(lines) and lines[i].strip() and not (
                    _FENCE.match(lines[i]) or _HEAD.match(lines[i]) or lines[i].lstrip().startswith(">")
                    or _LIST.match(lines[i]) or _HR.match(lines[i])):
                buf.append(lines[i].rstrip())
                i += 1
            out.append({"t": "p", "text": "\n".join(buf)})
    return out


def _list_levels(items):
    """Map indentation to nesting levels (1-based)."""
    stack, res = [], []
    for it in items:
        while stack and it["indent"] < stack[-1]:
            stack.pop()
        if not stack or it["indent"] > stack[-1]:
            stack.append(it["indent"])
        res.append(len(stack))
    return res


def _task_heading(text):
    m = re.match(r"^\[([ xX])\]\s+(.*)$", text)
    if m:
        return ("☑ " if m.group(1) in "xX" else "☐ ") + m.group(2)
    return text


_TOKEN = re.compile(
    r"!\[([^\]]*)\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)"      # image
    r"|\[\[([^\[\]\n]+)\]\]"                               # wikilink
    r"|\[([^\]]+)\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)"       # link
    r"|(`+)(.+?)\6"                                        # code
    r"|\*\*(.+?)\*\*|__(.+?)__"                            # strong
    r"|~~(.+?)~~"                                          # strike
    r"|\*(.+?)\*|(?<![\w])_(.+?)_(?![\w])"                 # em
)


def _is_abs(u: str) -> bool:
    return bool(re.match(r"^([a-z][a-z0-9+.-]*:|//)", u, re.I))


def inline(text: str, fmt: str, attachments: list[str] | None = None) -> str:
    attachments = attachments if attachments is not None else []
    jira = fmt == "jira"

    def esc(s):
        if jira:
            return re.sub(r"([{}\[\]*_|^~])", r"\\\1", s)
        s = re.sub(r"([\\#$*_`<>@\[\]~])", r"\\\1", s)
        return s.replace("//", "\\/\\/")

    def conv(s):
        pos, out = 0, []
        for m in _TOKEN.finditer(s):
            out.append(esc(s[pos:m.start()]))
            pos = m.end()
            if m.group(2) is not None:
                alt, url = m.group(1), m.group(2)
                name = url.rstrip("/").split("/")[-1]
                if jira:
                    if _is_abs(url):
                        out.append(f"!{url}!")
                    else:
                        attachments.append(name)
                        out.append(f"!{name}!")
                else:
                    if _is_abs(url):
                        out.append(f'#link("{_q(url)}")[{esc(alt or url)}]')
                    else:
                        out.append(f'#image("{_q(url)}", width: 100%)')
            elif m.group(3) is not None:
                out.append(esc(m.group(3).split("|", 1)[-1].strip()))
            elif m.group(4) is not None:
                label, url = m.group(4), m.group(5)
                inner = conv(label)
                if _is_abs(url):
                    if jira:
                        out.append(f"[{url}]" if label == url else f"[{inner}|{url}]")
                    else:
                        out.append(f'#link("{_q(url)}")' if label == url else f'#link("{_q(url)}")[{inner}]')
                elif jira and "assets/" in url:
                    name = url.split("assets/")[-1]
                    attachments.append(name)
                    out.append(f"[^{name}]")
                else:
                    out.append(inner)
            elif m.group(7) is not None:
                code = m.group(7)
                if jira:
                    out.append("{{" + re.sub(r"([{}])", r"\\\1", code) + "}}")
                elif "`" in code:
                    out.append("``` " + code + " ```")
                else:
                    out.append("`" + code + "`")
            elif (g := m.group(8) or m.group(9)) is not None:
                out.append(f"*{conv(g)}*")
            elif m.group(10) is not None:
                out.append(f"-{conv(m.group(10))}-" if jira else f"#strike[{conv(m.group(10))}]")
            else:
                out.append(f"_{conv(m.group(11) or m.group(12))}_")
        out.append(esc(s[pos:]))
        return "".join(out)

    lines = [conv(re.sub(r"(  |\\)$", "", ln)) + (("\\\\" if jira else "\\") if re.search(r"(  |\\)$", ln) else "")
             for ln in text.split("\n")]
    return "\n".join(lines)


def _q(s: str) -> str:
    return s.replace("\\", "\\\\").replace('"', '\\"')


JIRA_LANGS = {"js": "javascript", "javascript": "javascript", "jsx": "javascript", "json": "json",
              "py": "python", "python": "python", "sh": "bash", "bash": "bash", "shell": "bash",
              "zsh": "bash", "html": "html", "xml": "xml", "css": "css", "yaml": "yaml",
              "yml": "yaml", "sql": "sql", "java": "java", "c": "c", "cpp": "cpp", "c++": "cpp",
              "cs": "c#", "csharp": "c#", "go": "go", "php": "php", "ruby": "ruby", "rb": "ruby",
              "swift": "swift", "scala": "scala", "perl": "perl", "lua": "lua", "r": "r",
              "haskell": "haskell", "erlang": "erlang", "groovy": "groovy", "objc": "objc"}


def to_jira(text: str) -> tuple[str, list[str]]:
    att: list[str] = []

    def render(blocks):
        parts = []
        for b in blocks:
            t = b["t"]
            if t == "h":
                parts.append(f"h{b['level']}. " + inline(_task_heading(b["text"]), "jira", att))
            elif t == "p":
                s = inline(b["text"], "jira", att)
                if re.match(r"^[#-]", b["text"]):
                    s = "\\" + s
                parts.append(s)
            elif t == "code":
                lang = b["lang"].lower()
                if lang in ("mermaid", "calc"):
                    head = f"{{code:title={lang}}}"
                elif lang in JIRA_LANGS:
                    head = f"{{code:{JIRA_LANGS[lang]}}}"
                else:
                    head = "{code}"
                parts.append(f"{head}\n{b['text']}\n{{code}}")
            elif t == "quote":
                parts.append("{quote}\n" + render(b["blocks"]) + "\n{quote}")
            elif t == "hr":
                parts.append("----")
            elif t == "list":
                stack, lines = [], []
                for it, lvl in zip(b["items"], _list_levels(b["items"])):
                    stack = stack[:lvl - 1]
                    while len(stack) < lvl:
                        stack.append("#" if it["ordered"] else "*")
                    stack[lvl - 1] = "#" if it["ordered"] else "*"
                    box = "" if it["task"] is None else ("☑ " if it["task"] else "☐ ")
                    txt = inline(it["text"], "jira", att)
                    lines.append("".join(stack) + " " + box + txt)
                parts.append("\n".join(lines))
            elif t == "table":
                hdr = "||" + "||".join(inline(c, "jira", att) or " " for c in b["head"]) + "||"
                rows = ["|" + "|".join(inline(c, "jira", att) or " " for c in r) + "|" for r in b["rows"]]
                parts.append("\n".join([hdr] + rows))
        return "\n\n".join(parts)

    return render(parse_blocks(text)) + "\n", att


def to_typst(text: str) -> tuple[str, bool]:
    rel_images = [False]

    def inl(s):
        r = inline(s, "typst")
        if "#image(" in r:
            rel_images[0] = True
        # prevent accidental headings/lists at line starts
        r = re.sub(r"(?m)^([=+\-/])", r"\\\1", r)
        r = re.sub(r"(?m)^(\d+)\.(\s)", r"\1\\.\2", r)
        return r

    def render(blocks):
        parts = []
        for b in blocks:
            t = b["t"]
            if t == "h":
                parts.append("=" * min(b["level"], 6) + " " + inl(_task_heading(b["text"])))
            elif t == "p":
                parts.append(inl(b["text"]))
            elif t == "code":
                longest = max([len(m) for m in re.findall(r"`+", b["text"])] + [2])
                fence = "`" * (longest + 1)
                lang = b["lang"] if re.fullmatch(r"[\w+#-]+", b["lang"] or "") else ""
                parts.append(f"{fence}{lang}\n{b['text']}\n{fence}")
            elif t == "quote":
                parts.append("#quote(block: true)[\n" + render(b["blocks"]) + "\n]")
            elif t == "hr":
                parts.append("#line(length: 100%)")
            elif t == "list":
                lines, counters = [], {}
                for it, lvl in zip(b["items"], _list_levels(b["items"])):
                    for k in [k for k in counters if k > lvl]:
                        del counters[k]
                    box = "" if it["task"] is None else ("☑ " if it["task"] else "☐ ")
                    if it["ordered"]:
                        n = counters.get(lvl, it["num"] or 1)
                        counters[lvl] = n + 1
                        mark = f"{n}."
                    else:
                        mark = "-"
                    lines.append("  " * (lvl - 1) + f"{mark} " + box + inl(it["text"]))
                parts.append("\n".join(lines))
            elif t == "table":
                n = len(b["head"])
                args = [f"columns: {n}"]
                if any(a != "left" for a in b["aligns"]):
                    al = ", ".join(b["aligns"][:n])
                    args.append(f"align: ({al}{',' if n == 1 else ''})")
                cells = [f"[*{inl(c)}*]" for c in b["head"]]
                for r in b["rows"]:
                    cells += [f"[{inl(c)}]" for c in (r + [""] * n)[:n]]
                parts.append("#table(\n  " + ", ".join(args) + ",\n  " + ", ".join(cells) + "\n)")
        return "\n\n".join(parts)

    return render(parse_blocks(text)) + "\n", rel_images[0]


# ------------------------------------------------------------------- preview

INDENT_MARK = "\u2063"
_LISTMARK = re.compile(r"([-*+]|\d+[.)])(\s|$)")
_URL = re.compile(r"(?<![\w(<\[\]\"'=/])(https?://[^\s<>\]\")]+)")
_CODESPAN = re.compile(r"(`+)(?:(?!\1).)+?\1|\[[^\]\n]*\]\([^)\n]*\)|<[^>\n]+>")


def autolink(line: str) -> str:
    """Wrap bare http(s) URLs in <...>, leaving code spans and existing links alone."""
    def fix(chunk: str) -> str:
        def sub(m):
            url = m.group(1)
            tail = ""
            while url and url[-1] in ".,;:!?*_":
                tail, url = url[-1] + tail, url[:-1]
            return f"<{url}>{tail}" if url else m.group(0)
        return _URL.sub(sub, chunk)
    out, pos = [], 0
    for m in _CODESPAN.finditer(line):
        out.append(fix(line[pos:m.start()]))
        out.append(m.group(0))
        pos = m.end()
    out.append(fix(line[pos:]))
    return "".join(out)


_QUOTE_PREFIX = re.compile(r"^\s*(?:>[ \t]?)+")


def _quote_lines(lines: list[str]) -> list[str]:
    """Keep line breaks inside blockquotes: Qt joins consecutive quote lines into one
    paragraph, so end each such line with a hard break. Empty quote lines get a
    non-breaking space so they keep a line's height instead of collapsing."""
    out, fence = [], None
    for i, ln in enumerate(lines):
        m = _FENCE.match(ln)
        if m:
            if fence is None:
                fence = m.group(1)[0]
            elif m.group(1)[0] == fence:
                fence = None
            out.append(ln)
            continue
        pm = _QUOTE_PREFIX.match(ln) if fence is None else None
        if pm is None:
            if fence is None and not ln.strip() and i > 0 and lines[i - 1].strip() and _QUOTE_PREFIX.match(lines[i - 1]):
                nxt = next((x for x in lines[i + 1:] if x.strip()), "")
                if _QUOTE_PREFIX.match(nxt):
                    # a plain paragraph between two quotes keeps Qt from merging them
                    out.extend(["", "\u00a0", ""])
                    continue
            out.append(ln)
            continue
        if not ln[pm.end():].strip():
            out.append(ln.rstrip() + " \u00a0")
            continue
        nxt = lines[i + 1] if i + 1 < len(lines) else ""
        nm = _QUOTE_PREFIX.match(nxt)
        if nm and nxt[nm.end():].strip():
            ln = ln.rstrip() + "\\"
        out.append(ln)
    return out


def diagram_width(info: str) -> tuple[float, str] | None:
    """Parse `width=720`, `width=720px` or `width=60%` from a fence info string
    (also inside braces, e.g. ```mermaid {width=60%}). Returns (value, "px" | "%")."""
    m = _WIDTH.search(info)
    if not m or float(m.group(1)) <= 0:
        return None
    unit = (m.group(2) or "px").lower()
    value = float(m.group(1))
    return (min(value, 100.0) if unit == "%" else value, unit)


def diagram_format(info: str) -> str | None:
    """`png` or `svg` from `format=` in a fence info string, else None (use the configured format)."""
    m = _FORMAT.search(info)
    return m.group(1).lower() if m else None


def preview_markdown(text: str, resolver, diagram=None, sizes: dict | None = None) -> str:
    """Prepare markdown for Qt's renderer: strip front matter, handle wiki links,
    bare URLs, ```calc blocks and (via `diagram`) ```mermaid/```plantuml blocks.

    resolver(target) -> item dict or None.  Links become wiki:<target> URLs.
    diagram(kind, index, source[, opts]) -> image path or None (None keeps the source block);
    `opts` ({"fmt": "png"|"svg", "width": px}) is only passed when the fence sets them.
    sizes, if given, receives {image path: (value, unit)} for diagrams with a `width=` fence option.
    """
    from . import calc
    body, _ = strip_front_matter(text)
    body = "\n".join(_quote_lines(body.split("\n")))
    fence = None
    buf: list[str] = []
    opener = ""
    lang = ""
    counts: dict[str, int] = {}
    in_list = False
    flat = False
    stack: list[int] = []  # indents of the open list items; blocks are indented to this depth
    blank_run = 0
    in_table = False
    out = []

    def block(lines):
        # the marker paragraph tells the preview how far to indent the next block
        return ["", INDENT_MARK * len(stack), "", *lines] if stack else lines
    for ln in body.split("\n"):
        m = _FENCE.match(ln)
        if m:
            f = m.group(1)
            if fence is None:
                fence = f[0]
                opener, buf = ln, []
                info = ln.strip()[len(f):].strip().lstrip("{")
                lang = info.split(" ")[0].rstrip("}").lower()
                width = diagram_width(info)
                opts = {k: v for k, v in (("fmt", diagram_format(info)),
                                          ("width", round(width[0]) if width and width[1] == "px" else None))
                        if v}
                continue
            if f[0] == fence:
                fence = None
                src = "\n".join(buf)
                if lang == "calc":
                    out.extend(block(["", calc.to_markdown(src), ""]))
                    blank_run = 0
                    continue
                if lang in ("mermaid", "plantuml") and diagram:
                    counts[lang] = counts.get(lang, 0) + 1
                    res = diagram(lang, counts[lang], src, opts) if opts else diagram(lang, counts[lang], src)
                    if isinstance(res, tuple):
                        out.extend(block(["", f"> {res[1]}", ""]))
                    elif res and str(res).endswith(".txt"):
                        try:
                            out.extend(block(["```text", Path(res).read_text(encoding="utf-8").rstrip(), "```"]))
                            blank_run = 0
                            continue
                        except OSError:
                            pass
                    elif res:
                        if sizes is not None and width:
                            sizes[str(res)] = width
                        out.extend(block(["", f"![{lang}](file://{quote(str(res))})", ""]))
                        blank_run = 0
                        continue
                out.extend(block([opener, *buf, ln]))
                blank_run = 0
                continue
        if fence is not None:
            buf.append(ln)
            continue
        def sub(mm):
            inner = mm.group(1)
            target, _, label = inner.partition("|")
            target, label = target.strip(), (label.strip() or target.strip())
            tag = "wiki" if resolver(target) else "missing"
            return f"[{label}]({tag}:{quote(target)})"
        ln = re.sub(r"\[\[([^\[\]\n]+)\]\]", sub, ln)
        # "    - item" outside a list would become an indented code block; treat it as a list item
        if _LISTMARK.match(ln.lstrip()) and re.match(r"^( {4,}|\t)", ln) and (not in_list or flat):
            ln = ln.lstrip()
            flat = True
        elif ln.strip() and not ln[:1] in " \t":
            flat = False
        if ln.strip():
            in_list = bool(_LISTMARK.match(ln.lstrip())) or (in_list and ln[:1] in " \t")
        # track list depth; two empty lines (or a heading / plain paragraph) end the list context
        if not ln.strip():
            blank_run += 1
            if blank_run >= 2:
                stack.clear()
            in_table = False
        else:
            blank_run = 0
            s = ln.expandtabs(4)
            ind = len(s) - len(s.lstrip())
            if _LISTMARK.match(s.lstrip()):
                while stack and stack[-1] >= ind:
                    stack.pop()
                stack.append(ind)
            elif ln.lstrip().startswith("|"):
                if not in_table:
                    out.extend(block([])[:3] if stack else [])
                in_table = True
            elif ind == 0:
                stack.clear()
            if not ln.lstrip().startswith("|"):
                in_table = False
        out.append(autolink(ln))
    if fence is not None:
        out.extend([opener, *buf])
    return "\n".join(out)
