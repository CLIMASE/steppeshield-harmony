"""PDF header names the chosen data product: archive NASA, NRT, or both."""
import os
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

try:
    from PySide6.QtWidgets import QApplication
except ImportError:
    QApplication = None


@unittest.skipIf(QApplication is None, "PySide6 not installed")
class ReportProducts(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from harmony import app, report
        from harmony.filters import FilterState
        cls.qapp = QApplication.instance() or QApplication([])
        cls.report, cls.FilterState = report, FilterState
        cls.conn = app.open_db(":memory:")

    def fs(self, products):
        return self.FilterState(date(2023, 6, 8), date(2023, 6, 15), products=frozenset(products))

    def test_data_line(self):
        c = self.report.content
        self.assertEqual(c(self.conn, self.fs({"standard", "nrt"}))["data"], "архив NASA + NRT")
        self.assertEqual(c(self.conn, self.fs({"standard"}))["data"], "архив NASA")
        self.assertEqual(c(self.conn, self.fs({"nrt"}))["data"], "оперативные данные NRT")
        self.assertEqual(c(self.conn, self.fs({"standard", "x"}))["data"], "архив NASA, x")      # unknown code kept

    def test_pdf_header_has_it(self):
        # the header string is drawn from content(); check the exact text the painter receives
        from unittest import mock
        drawn = []
        orig = self.report._text
        with mock.patch.object(self.report, "_text", side_effect=lambda p, r, t, *a, **k: drawn.append(t) or orig(p, r, t, *a, **k)):
            with tempfile.TemporaryDirectory() as d:
                self.report.write_pdf(Path(d) / "r.pdf", self.conn, self.fs({"standard"}), None, False)
        self.assertTrue(any("данные архив NASA ·" in t for t in drawn))

    def test_words_not_codes(self):
        """Header, table and conclusions say «день», «Восток», never D/N, east or a raw calendar row id."""
        from dataclasses import replace
        from unittest import mock
        drawn = []
        orig = self.report._text
        fs = replace(self.fs({"standard", "nrt"}), region_ids=frozenset({"east"}))
        with mock.patch.object(self.report, "_text", side_effect=lambda p, r, t, *a, **k: drawn.append(t) or orig(p, r, t, *a, **k)):
            with tempfile.TemporaryDirectory() as d:
                c = self.report.write_pdf(Path(d) / "r.pdf", self.conn, fs, None, False)
        head = next(t for t in drawn if t.startswith("Даты UTC"))
        self.assertIn("· день, ночь · области Восток ·", head)
        rows = [t for t in drawn if t.startswith("2023-06-")]
        self.assertEqual(len(rows), min(len(c["rows"]), self.report.TABLE_ROWS))
        self.assertTrue(all("Восток" in t and ("день" in t or "ночь" in t) for t in rows))
        self.assertTrue(any("нет записей" in t for t in rows))                # an empty row stays "нет записей"
        text = " ".join(drawn)
        self.assertIsNone(self.report.ROW_ID.search(text))                   # row ids turned into words
        self.assertNotRegex(text, r"\beast\b|\bD/N\b")
        self.assertIn("|east|", c["conclusion"])                             # the stored text keeps the ids
        self.assertEqual(self.report.humanize("x s|north|2023-06-10|N|snpp"), "x 2023-06-10 ночь, Север, S-NPP")
        h = self.report.humanize                                             # a bare code in an AI answer
        self.assertEqual(h("2023-06-08 днём для east у S-NPP 42; north пуст."),
                         "2023-06-08 днём для Восток у S-NPP 42; Север пуст.")
        self.assertEqual(h("eastern northern east_x x|east|y"), "eastern northern east_x x|east|y")   # words, ids
        drawn.clear()                                                        # no area filter: "все области"
        with mock.patch.object(self.report, "_text", side_effect=lambda p, r, t, *a, **k: drawn.append(t) or orig(p, r, t, *a, **k)):
            with tempfile.TemporaryDirectory() as d:
                self.report.write_pdf(Path(d) / "r.pdf", self.conn, self.fs({"standard"}), None, False)
        self.assertIn("· день, ночь · все области · данные", next(t for t in drawn if t.startswith("Даты UTC")))


if __name__ == "__main__":
    unittest.main()
