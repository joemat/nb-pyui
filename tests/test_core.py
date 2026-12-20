import os
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

from nb_pyui import config, core, diagrams, export, folding, symbols


class FrontMatterTests(unittest.TestCase):
    def test_set_and_remove(self):
        t = "# Hi\n"
        t2 = core.set_front_matter(t, {"favorite": True, "favorite_group": 'A "b"', "favorite_order": 3})
        self.assertTrue(t2.startswith("---\nfavorite: true\n"))
        fm = core.front_matter(t2)
        self.assertEqual(fm["favorite_group"], 'A "b"')
        self.assertEqual(fm["favorite_order"], "3")
        t3 = core.set_front_matter(t2, {"favorite": None, "favorite_group": None, "favorite_order": None})
        self.assertEqual(t3, t)

    def test_keeps_other_lines_and_crlf(self):
        t = "---\r\ntags:\r\n  - a\r\n---\r\nbody\r\n"
        t2 = core.set_front_matter(t, {"favorite": True})
        self.assertEqual(t2, "---\r\ntags:\r\n  - a\r\nfavorite: true\r\n---\r\nbody\r\n")
        self.assertEqual(core.set_front_matter(t2, {"favorite": None}), t)


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        (root / "home" / ".git").mkdir(parents=True)
        (root / "home" / "a.md").write_text("# Alpha\nhello wiki world\n")
        (root / "home" / "sub").mkdir()
        (root / "home" / "sub" / "b.todo.md").write_text("# [x] Beta\n")
        (root / "home" / "assets").mkdir()
        (root / "home" / "assets" / "hidden.md").write_text("# no\n")
        self.s = core.Store(root, nb_bin="/nonexistent/nb")

    def tearDown(self):
        self.s.flush()
        self.tmp.cleanup()

    def test_tree(self):
        items = self.s.tree("home")
        self.assertEqual([i["path"] for i in items], ["a.md", "sub", "sub/b.todo.md"])
        self.assertTrue(items[2]["done"])
        self.assertEqual(items[0]["title"], "Alpha")

    def test_move(self):
        self.assertEqual(self.s.move("home", "a.md", "sub"), "sub/a.md")
        self.assertTrue((self.s.root / "home/sub/a.md").exists())
        self.assertEqual(self.s.move("home", "sub/a.md", ""), "a.md")
        with self.assertRaises(core.NbError):
            self.s.move("home", "sub", "sub")
        with self.assertRaises(core.NbError):
            self.s.move("home", "a.md", "")

    def test_rename_keeps_folder_and_mtime(self):
        p = self.s.create("home", "sub", "page", "Keep")
        _, m = self.s.read("home", p)
        new = self.s.rename("home", p, "kept")
        self.assertEqual(new, "sub/kept.md")
        self.assertFalse(self.s.resolve("home", "kept.md").exists())
        self.s.write("home", new, "x\n", m)

    def test_create_rename_delete(self):
        p = self.s.create("home", "sub", "page", "My Note!")
        self.assertEqual(p, "sub/My-Note.md")
        self.assertEqual(self.s.create("home", "sub", "page", "My Note!"), "sub/My-Note-2.md")
        self.assertEqual(self.s.rename("home", p, "other"), "sub/other.md")
        with self.assertRaises(core.NbError):
            self.s.rename("home", "sub/other.md", "../x")
        self.s.delete("home", "sub/other.md")
        self.assertFalse((self.s.root / "home/sub/other.md").exists())

    def test_conflict_and_todo(self):
        text, m = self.s.read("home", "a.md")
        self.s.write("home", "a.md", text + "x", m)
        with self.assertRaises(core.Conflict):
            self.s.write("home", "a.md", "y", "1")
        t, _ = self.s.set_todo("home", "sub/b.todo.md", False)
        self.assertEqual(t, "# [ ] Beta\n")

    def test_paths(self):
        with self.assertRaises(core.NbError):
            self.s.resolve("home", "../x")
        with self.assertRaises(core.NbError):
            self.s.resolve("home", ".git/config")

    def test_search_skips_assets(self):
        r = self.s.search("wiki world")
        self.assertEqual(r["paths"], ["home:a.md"])
        self.assertEqual(r["results"][0]["snippets"][0]["line"], 1)
        self.assertEqual(self.s.search("no")["total"], 0)

    def test_asset_names(self):
        n = self.s.add_asset("home", b"x", "my pic.png", "image/png")
        self.assertEqual(n, "my-pic.png")
        self.assertEqual(self.s.asset_name("home", "my pic.png"), "my-pic-2.png")

    def test_wikilink(self):
        items = self.s.tree("home")
        self.assertEqual(core.resolve_wikilink("Alpha", items, ["home"], "home")["path"], "a.md")
        self.assertEqual(core.resolve_wikilink("home:sub/b.todo", items, ["home"], "home")["path"], "sub/b.todo.md")
        self.assertIsNone(core.resolve_wikilink("nope", items, ["home"], "home"))

    def test_favorites_meta(self):
        self.s.set_meta([("home", "a.md", {"favorite": True, "favorite_order": 1})])
        it = self.s.tree("home")[0]
        self.assertTrue(it["fav"])
        self.assertEqual(it["order"], 1)


class ExportTests(unittest.TestCase):
    MD = "# [ ] Task\n\nSome **bold** and `code` [x](https://e.com)\n\n- a\n  - b\n1. one\n\n| A | B |\n|---|--:|\n| 1 | 2 |\n"

    def test_jira(self):
        out, _ = export.to_jira(self.MD)
        self.assertIn("h1. ☐ Task", out)
        self.assertIn("*bold*", out)
        self.assertIn("{{code}}", out)
        self.assertIn("[x|https://e.com]", out)
        self.assertIn("* a\n** b", out)
        self.assertIn("||A||B||", out)

    def test_typst(self):
        out, _ = export.to_typst(self.MD)
        self.assertIn("= ☐ Task", out)
        self.assertIn('#link("https://e.com")[x]', out)
        self.assertIn("align: (left, right)", out)

    def test_preview_wikilinks(self):
        r = export.preview_markdown("---\na: b\n---\n[[Foo|bar]] [[x]]\n```\n[[y]]\n```",
                                    lambda t: t == "Foo")
        self.assertIn("[bar](wiki:Foo)", r)
        self.assertIn("[x](missing:x)", r)
        self.assertIn("[[y]]", r)

    def test_autolink(self):
        r = export.preview_markdown("- URL: http://a:8/x?b=1.\n`http://c` [d](http://e) <http://f>", lambda t: None)
        self.assertIn("<http://a:8/x?b=1>.", r)
        self.assertIn("`http://c` [d](http://e) <http://f>", r)

    def test_calc_and_diagram_blocks(self):
        src = "```calc\nx = 2^3\nx * 2\n1/0\n```\n```mermaid\ngraph TD;A-->B\n```"
        r = export.preview_markdown(src, lambda t: None, lambda k, i, s: Path("/t/a b.png"))
        self.assertIn("**16**", r)
        self.assertIn("division by zero", r)
        self.assertIn("![mermaid](file:///t/a%20b.png)", r)
        self.assertIn("```mermaid", export.preview_markdown(src, lambda t: None))

    def test_diagram_width_option(self):
        self.assertEqual(export.diagram_width("mermaid {width=60%}"), (60.0, "%"))
        self.assertEqual(export.diagram_width("plantuml width=720px"), (720.0, "px"))
        self.assertIsNone(export.diagram_width("mermaid"))
        sizes = {}
        src = "```mermaid {width=50%}\ngraph TD;A-->B\n```\n```plantuml\na->b\n```"
        r = export.preview_markdown(src, lambda t: None, lambda k, i, s: Path(f"/t/{k}.svg"), sizes)
        self.assertEqual(sizes, {"/t/mermaid.svg": (50.0, "%")})
        self.assertIn("![mermaid](file:///t/mermaid.svg)", r)
        self.assertIn("![plantuml](file:///t/plantuml.svg)", r)

    def test_diagram_format_option(self):
        self.assertEqual(export.diagram_format("mermaid {format=PNG width=640}"), "png")
        self.assertIsNone(export.diagram_format("mermaid width=640"))
        got = []
        src = "```mermaid {format=png width=640}\nx\n```\n```mermaid\ny\n```"
        export.preview_markdown(src, lambda t: None, lambda *a: got.append(a) or Path("/t/a.png"))
        self.assertEqual(got[0][3], {"fmt": "png", "width": 640})
        self.assertEqual(len(got[1]), 3)
        a = diagrams.target_path(Path("/nb"), "p.md", "mermaid", 1, "x", False, fmt="svg")
        b = diagrams.target_path(Path("/nb"), "p.md", "mermaid", 1, "x", False, fmt="png", width=640)
        self.assertTrue(a.name.endswith(".svg") and b.name.endswith(".png"))

    def test_diagram_path(self):
        from nb_pyui import diagrams
        p = diagrams.target_path(Path("/nb"), "dir/Page.md", "plantuml", 2, "x", False)
        self.assertEqual(p.parent, Path("/nb/.diagrams"))
        self.assertTrue(p.name.startswith("dir__Page.plantuml-2-"))

    def test_block_indent_markers(self):
        m = export.INDENT_MARK
        r = export.preview_markdown("- a\n```x\n1\n```\n\n| c |\n|--|\n| 1 |\n\n\n```y\n2\n```", lambda t: None)
        self.assertEqual(r.count(m), 2)  # fence and table keep the bullet's indent
        self.assertEqual(r.split("```y")[0].count(m), 2)  # none after two empty lines

    def test_quote_line_breaks(self):
        r = export.preview_markdown("> one\n> two\n>\n> three\n```\n> code\n> here\n```", lambda t: None)
        self.assertEqual(r.split("\n")[:5], ["> one\\", "> two", "> \u00a0", "> three", "```"])
        self.assertIn("> code\n> here", r)  # fenced code is left alone

    def test_separate_quotes_stay_apart(self):
        r = export.preview_markdown("> a\n\n> b", lambda t: None)
        self.assertEqual(r.split("\n"), ["> a", "", "\u00a0", "", "> b"])


class SymbolTests(unittest.TestCase):
    def test_emoji_and_special_chars_are_utf8_text(self):
        hits = symbols.filter_symbols("grinning face")
        self.assertIn("\U0001F600", [c for c, _, _ in hits])
        self.assertEqual("€".encode("utf-8"), b"\xe2\x82\xac")
        self.assertTrue(any(c == "€" for c, _, _ in symbols.filter_symbols("euro")))

    def test_category_and_query_combine(self):
        arrows = symbols.filter_symbols("", "Arrows")
        self.assertTrue(arrows and all(cat == "Arrows" for _, _, cat in arrows))
        self.assertEqual(symbols.filter_symbols("", "Greek")[0][0], "Α")
        self.assertEqual(symbols.filter_symbols("zzz-no-match"), [])

    def test_unassigned_code_points_are_skipped(self):
        self.assertTrue(all(name for _, name, _ in symbols.all_symbols()))


class FoldingTests(unittest.TestCase):
    TEXT = "# A\nbody a\n## A1\nbody a1\n```\n# not heading\n```\n## A2\nbody a2\n# B\nbody b\n"

    def test_headings_skip_code_fences(self):
        lines = self.TEXT.split("\n")
        self.assertEqual(folding.headings(lines), {0: 1, 2: 2, 7: 2, 9: 1})

    def test_h1_section_spans_h2_children_h2_ends_at_next_heading(self):
        lines = self.TEXT.split("\n")
        heads = folding.headings(lines)
        self.assertEqual(folding.hidden_lines(lines, heads, {0}), set(range(1, 9)))
        self.assertEqual(folding.hidden_lines(lines, heads, {2}), {3, 4, 5, 6})

    def test_h3_h4_sections_nest_and_end_at_same_or_higher_level(self):
        text = "# A\n### A1\nx\n#### A1a\ny\n### A2\nz\n##### not heading\n## B\nq\n"
        lines = text.split("\n")
        heads = folding.headings(lines)
        self.assertEqual(heads, {0: 1, 1: 3, 3: 4, 5: 3, 8: 2})
        self.assertEqual(folding.hidden_lines(lines, heads, {1}), {2, 3, 4})
        self.assertEqual(folding.hidden_lines(lines, heads, {3}), {4})
        self.assertEqual(folding.hidden_lines(lines, heads, {5}), {6, 7})

    def test_preview_source_drops_collapsed_body_and_adds_toggles(self):
        md = export.preview_markdown(folding.preview_source(self.TEXT, {0}), lambda t: None)
        self.assertIn("[\u25b8](fold:0) A", md)
        self.assertIn("[\u25be](fold:9) B", md)
        self.assertNotIn("body a", md)
        self.assertIn("body b", md)

    def test_toc_lists_visible_headings_with_relative_indent(self):
        text = "## A\nx\n### A1\ny\n# B\n```\n# not heading\n```\n"
        self.assertEqual(folding.toc_markdown(text, set()),
                         "- [A](toc:0)\n    - [A1](toc:1)\n- [B](toc:2)")
        self.assertEqual(folding.toc_markdown(text, {0}), "- [A](toc:0)\n- [B](toc:1)")
        self.assertEqual(folding.toc_markdown("no headings", set()), "")


class ConfigTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env = patch.dict(os.environ, {"NB_PYUI_CONFIG": str(Path(self.tmp.name) / "c.json")})
        self.env.start()

    def tearDown(self):
        self.env.stop()
        config.reload()
        self.tmp.cleanup()

    def write(self, text):
        Path(os.environ["NB_PYUI_CONFIG"]).write_text(text, encoding="utf-8")
        config.reload()

    def test_overrides_and_falls_back_on_invalid_values(self):
        self.write('{"diagrams": {"mermaid": "mmdc", "timeout": -5, "plantuml": ["pu"]},'
                   ' "editor": {"autosave_ms": 3000}}')
        self.assertEqual(config.get("diagrams", "mermaid"), ["mmdc"])
        self.assertEqual(config.get("diagrams", "timeout"), 90)
        self.assertEqual(config.get("diagrams", "plantuml"), ["pu"])
        self.assertEqual(config.get("editor", "autosave_ms"), 3000)
        self.assertEqual(config.get("git", "commit_delay_seconds"), 20)

    def test_invalid_file_uses_defaults(self):
        self.write("{not json")
        self.assertEqual(config.get("editor", "autosave_ms"), 1500)
        self.assertEqual(diagrams.tool_names("mermaid"), ("termaid", "mmdc", "mermaid-cli"))

    def test_view_settings_accept_only_known_choices(self):
        self.write('{"view": {"start_tab": "tasks", "name_mode": "file", "recent_count": 5,'
                   ' "favorites_sort": "bogus"}}')
        self.assertEqual(config.get("view", "start_tab"), "tasks")
        self.assertEqual(config.get("view", "name_mode"), "file")
        self.assertEqual(config.get("view", "recent_count"), 5)
        self.assertEqual(config.get("view", "favorites_sort"), "manual")
        self.write('{"view": {"start_tab": "Files"}}')
        self.assertEqual(config.get("view", "start_tab"), "recent")

    def test_mermaid_tool_is_configurable(self):
        self.write('{"diagrams": {"mermaid": ["/opt/bin/mmdc"]}}')
        self.assertEqual(diagrams.tool_names("mermaid"), ("/opt/bin/mmdc",))

    def test_diagram_format_accepts_svg_and_png_only(self):
        self.assertEqual(diagrams.image_format(), "svg")
        self.write('{"diagrams": {"format": "png"}}')
        self.assertEqual(diagrams.image_format(), "png")
        self.write('{"diagrams": {"format": "jpg"}}')
        self.assertEqual(diagrams.image_format(), "svg")

    def test_png_width_is_configurable_and_part_of_the_cache_name(self):
        self.assertEqual(diagrams.image_width(), 800)
        self.write('{"diagrams": {"format": "png"}}')
        before = diagrams.target_path(Path("/nb"), "p.md", "mermaid", 0, "x", False)
        self.write('{"diagrams": {"format": "png", "width": 1200}}')
        self.assertEqual(diagrams.image_width(), 1200)
        after = diagrams.target_path(Path("/nb"), "p.md", "mermaid", 0, "x", False)
        self.assertNotEqual(before, after)
        self.write('{"diagrams": {"width": -1}}')
        self.assertEqual(diagrams.image_width(), 800)

    def test_mermaid_png_is_scaled_to_configured_width(self):
        self.write('{"diagrams": {"format": "png", "width": 1200}}')
        out = Path(self.tmp.name) / "p.mermaid-0-abc.png"

        def fake_run(cmd, **kw):
            Path(cmd[cmd.index("-o") + 1]).write_bytes(b"png")
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")

        with patch.object(diagrams, "find_tool", return_value="/fake/mmdc"), \
                patch.object(diagrams.subprocess, "run", side_effect=fake_run), \
                patch.object(diagrams, "_scale_png") as scale:
            diagrams.render("mermaid", "graph TD; A-->B", out)
        scale.assert_called_once()
        self.assertEqual(scale.call_args[0][1], 1200)
        self.assertTrue(out.exists())

    def test_scale_png_resizes_with_qt(self):
        calls = []

        class FakeImage:
            def __init__(self, p):
                self.w = 400
            def isNull(self):
                return False
            def width(self):
                return self.w
            def scaledToWidth(self, w, mode):
                calls.append(("scale", w, mode))
                return self
            def save(self, p, fmt):
                calls.append(("save", fmt))
                return True

        qt_core = types.ModuleType("PySide6.QtCore")
        qt_core.Qt = types.SimpleNamespace(TransformationMode=types.SimpleNamespace(SmoothTransformation="smooth"))
        qt_gui = types.ModuleType("PySide6.QtGui")
        qt_gui.QImage = FakeImage
        with patch.dict(sys.modules, {"PySide6": types.ModuleType("PySide6"),
                                      "PySide6.QtCore": qt_core, "PySide6.QtGui": qt_gui}):
            diagrams._scale_png(Path("/tmp/x.png"), 800)
        self.assertEqual(calls, [("scale", 800, "smooth"), ("save", "PNG")])


if __name__ == "__main__":
    unittest.main()
