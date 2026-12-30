"""天键连线和键盘删除的回归测试。"""

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from main import ChartCanvas, MainWindow


WHITE = "sky_white"
BLUE = "sky_blue"


class SkyEditingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_auto_direction_independent_of_insertion_order(self):
        for earlier, later, allowed in ((WHITE, BLUE, False), (BLUE, WHITE, True),
                                        (WHITE, WHITE, True), (BLUE, BLUE, False)):
            for order in ((0, 1), (1, 0)):
                with self.subTest(earlier=earlier, later=later, order=order):
                    c = ChartCanvas()
                    for i in order:
                        c._append_sky_note(.5, i + 1, (earlier, later)[i], 4, True, True)
                    self.assertEqual(c.sky_auto_links(), {(1, 2)} if allowed else set())
                    # 批量补线也应服从相同规则。
                    c.load_sky_data(c.sky_notes)
                    self.assertEqual(c.sky_auto_links(), {(1, 2)} if allowed else set())
                    c.close()

    def setUp(self):
        self.window = w = MainWindow()
        w.resize(1400, 850)
        w.show()
        w.activateWindow()
        self.canvas = c = w.canvas
        c.set_collapsed("sky", False)
        c._raise_track("sky")
        c.setFocus()
        self.app.processEvents()
        c._append_sky_note(.25, .5, WHITE, 4, True, True)
        c._append_sky_note(.6, 1, BLUE, 4, True, True)

    def tearDown(self):
        self.app.removeEventFilter(self.window)
        self.window.hide()
        self.window.deleteLater()

    def test_manual_drag_both_directions_and_reopen(self):
        c = self.canvas
        pts = [c._sky_centre(n).toPoint() for n in c.sky_notes]
        for start, end in ((0, 1), (1, 0)):
            self.assertFalse(c.sky_connection_ids())
            QTest.mousePress(c, Qt.MouseButton.RightButton, pos=pts[start])
            QTest.mouseRelease(c, Qt.MouseButton.RightButton, pos=pts[end])
            self.assertEqual(c.sky_links, {(1, 2)})
            c.load_sky_data(c.sky_notes, list(c.sky_links), auto_links=[])
            self.assertEqual(c.sky_connection_ids(), {(1, 2)})
            self.assertTrue(c.remove_sky_connection(1, 2))
        c.load_sky_data(c.sky_notes, auto_links=[[1, 2]])
        self.assertEqual(c.sky_auto_edges, {(1, 2)})

    def test_delete_mixed_selection_and_undo(self):
        c = self.canvas
        c.add_manual_sky_link(1, 2)
        c._append_short_note(.5, 2, "short", True)
        c._append_short_note(.6, 3, "yellow", True)
        for key, modifier in ((Qt.Key.Key_Delete, Qt.KeyboardModifier.NoModifier),
                              (Qt.Key.Key_Delete, Qt.KeyboardModifier.KeypadModifier),
                              (Qt.Key.Key_Backspace, Qt.KeyboardModifier.NoModifier)):
            c.selected_notes = {0}
            c.selected_sky_notes = {1}
            QTest.keyClick(c, key, modifier)
            self.assertEqual([n["kind"] for n in c.notes], ["yellow"])
            self.assertEqual([n["kind"] for n in c.sky_notes], [WHITE])
            self.assertFalse(c.sky_connection_ids())
            self.assertTrue(c.undo())
            self.assertEqual(len(c.notes), 2)
            self.assertEqual(c.sky_links, {(1, 2)})

    def test_text_field_keeps_delete_keys(self):
        field = self.window.song_fields["name"]
        field.setFocus()
        field.setText("ABC")
        field.setCursorPosition(1)
        QTest.keyClick(field, Qt.Key.Key_Delete)
        QTest.keyClick(field, Qt.Key.Key_Backspace)
        self.assertEqual(field.text(), "C")
        self.assertEqual(len(self.canvas.sky_notes), 2)
