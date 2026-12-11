import unittest
from unittest.mock import patch

from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import QApplication, QComboBox, QDialog, QTreeWidgetItem, QWidget

from nb_pyui.app import ROLE, ROLE_KIND, FileTree, MainWindow, _CenteredInputDialog


class InputDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.owner = QWidget()

    def test_editable_group_dialog_preserves_initial_value(self):
        for initial in ("", "Existing", "New group"):
            with self.subTest(initial=initial):
                def accept(dialog):
                    combo = dialog.findChild(QComboBox)
                    self.assertTrue(combo.isEditable())
                    self.assertEqual(combo.currentText(), initial)
                    return QDialog.DialogCode.Accepted

                with patch.object(_CenteredInputDialog, "exec", accept):
                    result = MainWindow.input_dialog(
                        self.owner, "Group", "Name", initial,
                        items=["Existing", "Other"], editable=True)
                self.assertEqual(result, (initial, True))

    def test_editable_group_dialog_with_no_existing_groups(self):
        def accept(dialog):
            dialog.setTextValue("New group")
            return QDialog.DialogCode.Accepted

        with patch.object(_CenteredInputDialog, "exec", accept):
            result = MainWindow.input_dialog(self.owner, "Group", "Name", items=[], editable=True)
        self.assertEqual(result, ("New group", True))

    def test_fixed_choice_dialog_selects_and_cancels(self):
        def choose(dialog):
            combo = dialog.findChild(QComboBox)
            self.assertFalse(combo.isEditable())
            self.assertEqual(combo.currentText(), "First")
            combo.setCurrentIndex(1)
            return QDialog.DialogCode.Accepted

        with patch.object(_CenteredInputDialog, "exec", choose):
            result = MainWindow.input_dialog(self.owner, "Move", "Folder", items=["First", "Second"])
        self.assertEqual(result, ("Second", True))

        with patch.object(_CenteredInputDialog, "exec", return_value=QDialog.DialogCode.Rejected):
            result = MainWindow.input_dialog(self.owner, "Move", "Folder", items=["First", "Second"])
        self.assertEqual(result, ("First", False))


class FileTreeNavigationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_arrow_keys_emit_navigated_with_current_item(self):
        tree = FileTree()
        tree.addTopLevelItem(QTreeWidgetItem(["a"]))
        tree.addTopLevelItem(QTreeWidgetItem(["b"]))
        tree.setCurrentItem(tree.topLevelItem(0))
        seen = []
        tree.navigated.connect(seen.append)
        tree.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Down, Qt.KeyboardModifier.NoModifier))
        self.assertEqual(seen, [tree.topLevelItem(1)])
        tree.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_A, Qt.KeyboardModifier.NoModifier))
        self.assertEqual(len(seen), 1)

    def test_navigation_opens_only_file_items(self):
        class Owner:
            on_file_navigated = MainWindow.on_file_navigated
            def __init__(self):
                self.opened = []
                self.cur = None
            def on_item_clicked(self, w):
                self.opened.append(w)
                self.cur = {"nb": w.data(0, ROLE)["nb"], "path": w.data(0, ROLE)["path"]}
            def select_current_file(self):
                pass

        owner = Owner()
        folder = QTreeWidgetItem(["folder"])
        folder.setData(0, ROLE_KIND, "folder")
        page = QTreeWidgetItem(["page"])
        page.setData(0, ROLE_KIND, "item")
        page.setData(0, ROLE, {"nb": "home", "path": "page.md"})
        owner.on_file_navigated(None)
        owner.on_file_navigated(page)
        self.assertEqual(owner.opened, [page])

    def test_failed_open_restores_selection_to_open_page(self):
        class Owner:
            on_file_navigated = MainWindow.on_file_navigated
            def __init__(self):
                self.cur = {"nb": "home", "path": "open.md"}
                self.restored = 0
            def on_item_clicked(self, w):
                pass  # open_page refused, so the current page is unchanged
            def select_current_file(self):
                self.restored += 1

        owner = Owner()
        page = QTreeWidgetItem(["other"])
        page.setData(0, ROLE_KIND, "item")
        page.setData(0, ROLE, {"nb": "home", "path": "other.md"})
        owner.on_file_navigated(page)
        self.assertEqual(owner.restored, 1)

    def test_delete_key_emits_delete_requested_with_current_item(self):
        tree = FileTree()
        tree.addTopLevelItem(QTreeWidgetItem(["a"]))
        tree.setCurrentItem(tree.topLevelItem(0))
        seen = []
        tree.delete_requested.connect(seen.append)
        tree.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Delete, Qt.KeyboardModifier.NoModifier))
        self.assertEqual(seen, [tree.topLevelItem(0)])

    def test_delete_key_deletes_and_opens_next_file(self):
        class Owner:
            on_file_delete_requested = MainWindow.on_file_delete_requested
            next_file_after_delete = MainWindow.next_file_after_delete
            def __init__(self, files):
                self.files = files
                self.deleted, self.opened = [], []
            def find_item(self, nb, path):
                return None
            def delete_item(self, it):
                self.deleted.append(it["path"])
                return True
            def open_page(self, nb, path):
                self.opened.append(path)
                return True

        def entry(kind, path):
            w = QTreeWidgetItem([path])
            w.setData(0, ROLE_KIND, kind)
            w.setData(0, ROLE, {"nb": "home", "path": path, "type": "folder" if kind == "folder" else "page"})
            return w

        def build():
            tree = FileTree()
            folder = entry("folder", "F")
            tree.addTopLevelItem(folder)
            folder.addChild(entry("item", "F/x.md"))
            folder.setExpanded(True)
            tree.addTopLevelItem(entry("item", "y.md"))
            tree.addTopLevelItem(entry("item", "z.md"))
            return tree

        tree = build()
        owner = Owner(tree)
        owner.on_file_delete_requested(tree.topLevelItem(1))  # y.md: file below is z.md
        self.assertEqual(owner.opened, ["z.md"])

        tree = build()
        owner = Owner(tree)
        owner.on_file_delete_requested(tree.topLevelItem(0))  # folder F: skip F/x.md, open y.md
        self.assertEqual(owner.deleted, ["F"])
        self.assertEqual(owner.opened, ["y.md"])

        tree = build()
        owner = Owner(tree)
        owner.on_file_delete_requested(tree.topLevelItem(2))  # last file: fall back to the file above
        self.assertEqual(owner.opened, ["y.md"])

        owner = Owner(build())
        owner.on_file_delete_requested(None)
        notebook = QTreeWidgetItem(["home"])
        notebook.setData(0, ROLE_KIND, "notebook")
        notebook.setData(0, ROLE, {"nb": "home", "path": "", "type": "notebook"})
        owner.on_file_delete_requested(notebook)
        self.assertEqual(owner.deleted, [])
