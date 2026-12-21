"""Unit tests for lib/feedback_inputs.py. All fixtures are synthetic.

Run: python -m unittest discover -s lib/tests -p "test_*.py"
"""

import contextlib
import io
import json
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import feedback_inputs as fi  # noqa: E402


def commit(sha, name, login=""):
    return {"sha": sha * 12, "author": {"login": login}, "commit": {"author": {"name": name, "email": ""},
                                                                    "message": f"edit {sha}\n\nbody"}}


class Collect(unittest.TestCase):
    def fetch(self, args):
        if args[0] == "pr":
            return [
                {"number": 1, "title": "Approve outreach batch A", "mergedAt": "2026-12-10T00:00:00Z",
                 "headRefName": "enroll/2026-12-09"},
                {"number": 2, "title": "Approve outreach batch old", "mergedAt": "2026-10-01T00:00:00Z",
                 "headRefName": "enroll/2026-09-30"},
                {"number": 3, "title": "Approve outreach batch notes", "mergedAt": "2026-12-11T00:00:00Z",
                 "headRefName": "docs/x"},
            ]
        if args[1].endswith("/pulls/1/commits"):
            merge = {**commit("d", "A Human"), "parents": [{}, {}]}
            return [commit("a", "gtm-agent"), commit("b", "A Human"), commit("c", "A Human"), merge]
        if args[1].endswith("/commits/" + "b" * 12):
            return {"files": [{"filename": "sends/queue/x.json", "status": "modified", "patch": "-old\n+new"},
                              {"filename": "sends/log/x.jsonl", "patch": "x"}, {"filename": "README.md", "patch": "x"}]}
        if args[1].endswith("/commits/" + "c" * 12):
            return {"files": [{"filename": "lib/x.py", "patch": "x"}]}
        raise AssertionError(args)

    def test_keeps_human_edits_to_sends_on_recent_enroll_prs(self):
        got = fi.collect("o/r", 35, datetime(2026, 12, 21, tzinfo=timezone.utc), self.fetch)
        self.assertEqual([p["number"] for p in got["prs"]], [1])
        self.assertEqual(got["prs"][0]["corrections"], [{
            "sha": "b" * 10, "author": "A Human", "message": "edit b",
            "files": [{"path": "sends/queue/x.json", "status": "modified", "patch": "-old\n+new"}]}])
        self.assertEqual(got["since"], "2026-11-16")


class Names(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.d = Path(self._tmp.name)
        leads = self.d / "leads/enriched"
        leads.mkdir(parents=True)
        (leads / "a.json").write_text(json.dumps([
            {"company_name": "Example Robotics, Inc.", "contact_name": "Pat Sample"},
            {"company_name": "Qxy"}, {"company_name": "Zorb", "contact_name": "Mononym"},
            {"company_name": "Scale Example"}]))
        (leads / "bad.json").write_text("{not json")
        self.names = fi.lead_names(self.d / "leads")

    def tearDown(self):
        self._tmp.cleanup()

    def test_names_match_whole_words_with_and_without_suffixes(self):
        text = "We saw example robotics twice, then Zorb. Preexample Roboticsx. Qxy. Mononym. It does not scale."
        self.assertEqual(fi.names_in(text, self.names), ["Example Robotics", "Zorb"])

    def test_a_diff_is_checked_on_added_lines_only(self):
        diff = self.d / "docs.patch"
        head = "diff --git a/r.md b/r.md\n--- a/r.md\n+++ b/r.md\n@@ -1,2 +1,2 @@\n"
        diff.write_text(head + " context mentions Zorb\n-removed Zorb\n+added line\n")
        body = self.d / "body.md"
        body.write_text("Three drafts overstated latency claims.")
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(fi.check_names([diff, body, self.d / "missing.md"], self.d / "leads"), 0)
            diff.write_text(diff.read_text() + "+now names Pat Sample\n")
            self.assertEqual(fi.check_names([diff, body], self.d / "leads"), 3)
            body.write_text("Zorb replied twice.")
            diff.write_text(head + "+fine\n")
            self.assertEqual(fi.check_names([diff, body], self.d / "leads"), 3)
        self.assertNotIn("Zorb", out.getvalue())  # the log says how many, never which

    def test_the_check_cannot_be_sidestepped(self):
        head = "diff --git a/r.md b/r.md\n--- a/r.md\n+++ b/r.md\n@@ -1 +1,2 @@\n"
        patch, body = self.d / "p.patch", self.d / "body.md"
        body.write_text("fine")
        cases = {
            "an added line that starts with ++": head + "+++ Zorb said so\n",
            "a new file named after a lead":
                "diff --git a/docs/x.md b/docs/x.md\nrename to docs/Zorb.md\n@@ -0,0 +1 @@\n+x\n",
            "a binary change": "diff --git a/x.png b/x.png\nGIT binary patch\nliteral 3\n",
        }
        with contextlib.redirect_stdout(io.StringIO()):
            for name, text in cases.items():
                patch.write_text(text)
                self.assertEqual(fi.check_names([patch, body], self.d / "leads"), 3, name)
            patch.write_text(head + "+fine\n")
            body.write_text("diff --git a b\nZorb replied twice.\n")  # a description is never read as a diff
            self.assertEqual(fi.check_names([patch, body], self.d / "leads"), 3)


if __name__ == "__main__":
    unittest.main()
