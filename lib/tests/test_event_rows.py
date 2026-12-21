"""Unit tests for lib/event_rows.py.

Run: python -m unittest discover -s lib/tests -p "test_*.py"
"""

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import event_rows as er  # noqa: E402


class Load(unittest.TestCase):
    def test_csv_keeps_headers_strips_bom_and_drops_blank_rows(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "a.csv"
            f.write_text("\ufeffCompany, Job Title ,Full Name\nAcme, CTO ,Ada L\n,,\n", encoding="utf-8")
            self.assertEqual(er.load(f), [{"Company": "Acme", "Job Title": "CTO", "Full Name": "Ada L"}])

    def test_banner_line_blank_header_and_windows_encoding_lose_nothing(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "a.csv"
            text = "Summit attendees\n\nCompany,,Title\nCaf\u00e9 AI,linkedin.com/in/x,CTO,extra\n"
            f.write_bytes(text.encode("cp1252"))
            self.assertEqual(er.load(f), [{"Company": "Caf\u00e9 AI", "column_2": "linkedin.com/in/x", "Title": "CTO",
                                           "column_4": "extra"}])

    def test_xlsx_reads_every_sheet(self):
        try:
            import openpyxl
        except ImportError:
            self.skipTest("openpyxl not installed")
        with tempfile.TemporaryDirectory() as d:
            wb = openpyxl.Workbook()
            wb.active.title = "One"
            wb.active.append(["Company", "Title"])
            wb.active.append(["Acme", "CTO"])
            two = wb.create_sheet("Two")
            two.append(["Banner"])
            two.append(["Organization", "Role"])
            two.append(["Beta", None])
            f = Path(d) / "a.xlsx"
            wb.save(f)
            self.assertEqual(er.load(f), [{"Company": "Acme", "Title": "CTO", "_sheet": "One"},
                                          {"Organization": "Beta", "Role": "", "_sheet": "Two"}])

    def test_json_list_and_unsupported_type(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "a.json"
            f.write_text(json.dumps([{"Company": "Acme"}, {}]))
            self.assertEqual(er.load(f), [{"Company": "Acme"}])
            with self.assertRaises(ValueError):
                er.load(Path(d) / "a.pdf")

    def test_main_writes_rows_and_fails_on_missing_file(self):
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "a.csv"
            f.write_text("Company\nAcme\n")
            out = Path(d) / "out/rows.json"
            self.assertEqual(er.main([str(f), "--out", str(out)]), 0)
            self.assertEqual(json.loads(out.read_text()), [{"Company": "Acme"}])
            self.assertEqual(er.main([str(Path(d) / "nope.csv")]), 1)


if __name__ == "__main__":
    unittest.main()
