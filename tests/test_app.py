import unittest
from unittest.mock import patch

from PySide6.QtWidgets import QApplication, QComboBox, QDialog, QWidget

from nb_pyui.app import MainWindow, _CenteredInputDialog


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
