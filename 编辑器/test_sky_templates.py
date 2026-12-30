"""字母模板的轨迹、布局和对话框回归测试。"""

import os
import string
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication, QInputDialog, QWidget

from main import ChartCanvas
from sky_templates import TemplateDialog, layout, letter_pattern


class LetterTests(unittest.TestCase):
    def test_alphabet(self):
        for ch in string.ascii_uppercase:
            with self.subTest(ch=ch):
                pattern = letter_pattern(ch)
                self.assertEqual(pattern, letter_pattern(ch.lower()))
                notes = pattern["notes"]
                self.assertEqual(len({(n["x_norm"], n["height"]) for n in notes}), len(notes))
                self.assertEqual(notes[0]["beat"], 0)
                self.assertEqual(notes[-1]["beat"], 1)
                edges = pattern["links"]
                self.assertEqual(len({frozenset(edge) for edge in edges}), len(edges))
                reached = {0}
                for _ in notes:
                    for a, b in edges:
                        self.assertNotEqual(a, b)
                        if a in reached or b in reached:
                            reached.update((a, b))
                self.assertEqual(reached, set(range(len(notes))))

    def test_word_layout(self):
        for text in ("SKY", "MIZUKI", "WWWWWW", "AA"):
            pattern = letter_pattern(text)
            offset = 0
            expected = []
            for ch in text:
                single = letter_pattern(ch)
                expected.extend((a + offset, b + offset) for a, b in single["links"])
                offset += len(single["notes"])
            self.assertEqual(pattern["links"], expected)
            notes = layout(pattern, 0, 1, 2, 120, .125)
            self.assertTrue(all(-1e-9 <= n["x_norm"] <= 1 and 0 <= n["height"] <= 8
                                for n in notes))
            self.assertEqual(notes[-1]["start"], 1)

    def test_invalid_text(self):
        for text in ("", "A2", "A B", "中文", "ß", "ABCDEFG"):
            with self.assertRaises(ValueError):
                letter_pattern(text)


class DialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.window = QWidget()
        self.window.canvas = ChartCanvas()
        self.window.settings = QSettings(str(Path(folder.name) / "templates.ini"),
                                         QSettings.Format.IniFormat)
        self.dialog = TemplateDialog(self.window)

    def tearDown(self):
        self.window.canvas.close()
        self.window.close()
        self.window.settings = None

    def test_live_input_and_undo(self):
        d = self.dialog
        c = self.window.canvas
        d.letters.setText("sky")
        self.assertEqual(d.letters.text(), "SKY")
        self.assertFalse(d.preview.pixmap().isNull())
        d.letters.setText("SKY!")
        self.assertFalse(d.at_line.isEnabled())
        self.assertFalse(d.on_track.isEnabled())
        self.assertFalse(d.save.isEnabled())
        d.back.click()
        self.assertEqual(d.pages.currentWidget(), d.list)
        d.letters.setText("X")
        d.timing.setCurrentIndex(1)
        d.at_line.click()
        self.assertEqual(len(c.sky_notes), 9)
        self.assertEqual(len(c.sky_links), 8)
        self.assertTrue(all(n["start"] == 0 for n in c.sky_notes))
        self.assertTrue(c.undo())
        self.assertFalse(c.sky_notes or c.sky_links)
        self.assertTrue(c.redo())
        self.assertEqual(len(c.sky_notes), 9)

    def test_quarter_beat(self):
        d = self.dialog
        c = self.window.canvas
        c.bpm = 150
        d.timing.setCurrentText("四分之一拍")
        self.assertEqual(d.timing.currentData(), .25)
        self.assertIn("0.25 拍", d.info.text())
        d.at_line.click()
        starts = [n["start"] for n in c.sky_notes]
        self.assertAlmostEqual(max(starts) - min(starts), .1)

    def test_save_reopen_and_place(self):
        d = self.dialog
        d.letters.setText("SKY")
        with patch.object(QInputDialog, "getText", return_value=("SKY", True)):
            d.save.click()
        reopened = TemplateDialog(self.window)
        reopened.list.setCurrentRow(reopened.fixed)
        self.assertEqual(reopened.current_pattern()["name"], "SKY")
        reopened.on_track.click()
        c = self.window.canvas
        notes, links = c.pending_template
        self.assertAlmostEqual(notes[-1]["start"], .45)
        self.assertTrue(c.place_template(notes, links, 2, .95))
        self.assertTrue(all(0 <= n["x_norm"] <= 1 for n in c.sky_notes))
        self.assertEqual(len(c.sky_links), len(letter_pattern("SKY")["links"]))
