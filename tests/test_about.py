"""«О программе» text: version and commit, the honest limits, every bundled data source and licence."""
import os
import sys
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "src"))
from harmony import __version__, about  # noqa: E402


class About(unittest.TestCase):
    def test_header_has_version_commit_schema_model(self):
        text = about.about_html(commit_id="abc1234")
        for part in (__version__, "abc1234", "схема базы", "gpt-6.1-sol"):
            self.assertIn(part, text)
        self.assertIn("коммит неизвестен", about.about_html(commit_id=""))

    def test_says_what_it_does_not_do(self):
        text = about.about_html(commit_id="x")
        for phrase in ("Не система оповещения о чрезвычайных ситуациях", "наблюдаемость неизвестна",
                       "ИИ может ошибаться", "экспериментальные", "Пути на вашем компьютере, имя пользователя и ключи не уходят"):
            self.assertIn(phrase, text)

    def test_licences_of_bundled_data_and_software(self):
        text = about.about_html(commit_id="x")
        for phrase in ("NASA FIRMS", "AppEEARS", "NASA POWER", "ODbL 1.0", "LGPL-3.0", "GPL-3.0", "Apache-2.0",
                       "MIT", "SIL Open Font License 1.1", "PSF License 2.0", "THIRD_PARTY_LICENSES.md"):
            self.assertIn(phrase, text)
        self.assertTrue((REPO / "THIRD_PARTY_LICENSES.md").is_file())

    def test_text_is_escaped_html(self):
        self.assertNotIn("<script", about.about_html(commit_id="<script>"))

    def test_commit_of_this_checkout(self):
        c = about.commit()
        self.assertTrue(c is None or (4 <= len(c) <= 40 and c.isalnum()))

    def test_commit_is_read_once(self):
        about.commit.cache_clear()
        about.commit()
        about.commit()
        self.assertEqual((about.commit.cache_info().misses, about.commit.cache_info().hits), (1, 1))

    def test_tables_have_cell_padding_in_qt(self):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        try:
            from PySide6.QtGui import QTextDocument
            from PySide6.QtWidgets import QApplication
        except ImportError:
            self.skipTest("PySide6 not installed")
        self.qapp = QApplication.instance() or QApplication([])   # same app type as tests/test_app.py
        doc = QTextDocument()
        doc.setHtml(about.about_html(commit_id="x"))
        tables = [f.frameFormat().toTableFormat() for f in doc.rootFrame().childFrames()]
        self.assertEqual(len(tables), 2)                          # «Данные» and «Программы и шрифты»
        self.assertEqual({t.cellPadding() for t in tables}, {4.0})
        self.assertEqual({t.cellSpacing() for t in tables}, {0.0})


if __name__ == "__main__":
    unittest.main()
