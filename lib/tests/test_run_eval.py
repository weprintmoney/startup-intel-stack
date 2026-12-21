"""The judge-eval harness: fixtures lint clean, sandboxes build, grading tells drift from breakage."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "evals"))

import run_eval as R  # noqa: E402

EXP = {"id": "x-1", "lead_email": "A@b.example", "expected_decision": "FAIL", "expected_codes_any": ["E2"]}


def verdict(**over):
    v = {"lead_email": "a@b.example", "decision": "FAIL", "normalized_score": 10,
         "failing_criteria": [], "disqualifier_hits": ["E2_competitor_employee"]}
    v.update(over)
    return v


class TestGrading(unittest.TestCase):
    def test_match_flip_and_code_mismatch(self):
        self.assertEqual(R.grade_verdict(EXP, verdict(), None)[0], "MATCH")
        self.assertEqual(R.grade_verdict(EXP, verdict(decision="PASS"), None)[0], "FLIP")
        self.assertEqual(R.grade_verdict(EXP, verdict(disqualifier_hits=["E1"]), None)[0], "CODE MISMATCH")

    def test_score_ceiling(self):
        exp = {"id": "x", "lead_email": "a@b.example", "expected_decision": "FAIL", "expected_score_max": 40}
        self.assertEqual(R.grade_verdict(exp, verdict(normalized_score=41), None)[0], "FIELD MISMATCH")
        self.assertEqual(R.grade_verdict(exp, verdict(normalized_score=40), None)[0], "MATCH")

    def test_a_missing_file_is_infrastructure_but_a_skipped_lead_is_drift(self):
        self.assertEqual(R.grade_case(EXP, {}, ["MISSING leads/critic/x.json"], None)[5], "MISSING")
        self.assertEqual(R.grade_case(EXP, {}, [], None)[5], "FLIP")

    def test_schema_breakage_is_reported_before_the_decision(self):
        schema = R.validator("critic-verdict.schema.json")
        self.assertEqual(R.grade_verdict(EXP, verdict(decision="PASS"), schema)[0], "SCHEMA")

    def test_report_counts_drift_and_infra_apart(self):
        rows = [("a", "k", "FAIL", "FAIL", 1, "MATCH", ""), ("b", "k", "PASS", "FAIL", 1, "FLIP", ""),
                ("c", "k", "PASS", "-", "-", "MISSING", "")]
        expected = [{"expected_decision": d} for d in ("FAIL", "PASS", "PASS")]
        report, passed = R.render_report("qualifier-critic", rows, expected, [], True)
        self.assertFalse(passed)
        self.assertIn("1/3 match · 1 drift · 1 infra", report)
        self.assertIn("baseline 67% (PASS)", report)


class TestFixtures(unittest.TestCase):
    def test_shipped_fixtures_lint_clean(self):
        self.assertEqual(R.Lint().run(), 0)

    def test_lint_wants_a_planted_case(self):
        lint = R.Lint()
        real = json.loads((R.EVALS / "qualifier-critic/expected.json").read_text())
        stripped = json.dumps([dict(e, note="plain") for e in real])
        with mock.patch.object(Path, "read_text", autospec=True,
                               side_effect=lambda self, *a, **k: stripped if self.name == "expected.json"
                               else Path.open(self).read()):
            lint.expected("qualifier-critic")
        self.assertTrue(any("planted" in p for p in lint.problems))

    def test_sandboxes_build_with_dates_filled_in(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.dict("os.environ", {"EVAL_TODAY": "2026-03-10"}):
            for judge in R.JUDGES:
                box = Path(d) / judge
                box.mkdir()
                R.SETUP[judge](box)
                self.assertTrue((box / "company-profile.yaml").is_file())
                self.assertTrue((box / f"docs/03-commercial-revenue/rubrics/{judge}.md").is_file())
                leads = (box / "leads/enriched/golden.json").read_text()
                self.assertNotIn("{{", leads)
                self.assertIn("2026-02-26", leads)  # 12 days before the run date
            batch = (Path(d) / "copy-evaluator/.agent-in/copy-batch.txt").read_text().split()
            self.assertEqual(len(batch), 3)
            self.assertTrue(all((Path(d) / "copy-evaluator" / b).is_file() for b in batch))

    def test_compare_passes_on_expected_verdicts_and_fails_on_none(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.dict("os.environ", {"GITHUB_STEP_SUMMARY": ""}):
            box = Path(d)
            R.setup_qualifier_critic(box)
            self.assertEqual(R.compare("qualifier-critic", box), 1)
            rows = [{"lead_email": e["lead_email"], "company_name": "x", "decision": e["expected_decision"],
                     "normalized_score": 80 if e["expected_decision"] == "PASS" else 0, "category_scores": {},
                     "failing_criteria": [], "disqualifier_hits": e.get("expected_codes_any", [])[:1],
                     "reason": "r", "timestamp": "2026-03-10T00:00:00Z"}
                    for e in json.loads((R.EVALS / "qualifier-critic/expected.json").read_text())]
            (box / "leads/critic/2026-03-10.json").write_text(json.dumps(rows))
            self.assertEqual(R.compare("qualifier-critic", box), 0)


if __name__ == "__main__":
    unittest.main()
