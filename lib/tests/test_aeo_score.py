"""Tests for lib/aeo_score.py. Synthetic companies only."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "lib"))

from jsonschema import Draft202012Validator, FormatChecker  # noqa: E402

import aeo_score as A  # noqa: E402

CFG = {
    "queries": [{"id": "q1", "text": "best widget db", "segment": "s", "priority": "critical"},
                {"id": "q2", "text": "widget db companies", "segment": "s", "priority": "medium"}],
    "brand_terms": ["acme ai", "acme.example"],
    "competitors": {"Rival One": ["rival one", "rivalone"], "Rival Two": ["rival two"]},
    "engines": {"openai": {"model": "model-x"}},
    "alert_threshold_pct": 60,
}


class Scoring(unittest.TestCase):
    def test_position_counts_competitors_named_first(self):
        s = A.score_text("Try Rival One, then Acme AI, then Rival Two.", CFG["brand_terms"], CFG["competitors"])
        self.assertEqual((s["hit"], s["position"], s["competitors"]), (True, 2, ["Rival One", "Rival Two"]))

    def test_miss_has_no_position_and_names_who_answered(self):
        s = A.score_text("Rival Two is popular.", CFG["brand_terms"], CFG["competitors"])
        self.assertEqual((s["hit"], s["position"], s["competitors"]), (False, None, ["Rival Two"]))

    def test_competitor_terms_accept_a_list_or_a_mapping(self):
        self.assertEqual(A.competitor_map(["Rival One"]), {"Rival One": ["rival one"]})
        self.assertEqual(A.competitor_map({"R": ["a", "B"]}), {"R": ["a", "b"]})


class Engines(unittest.TestCase):
    def test_exa_runs_only_when_no_answer_engine_can_run(self):
        oa = {"openai": {"model": "m"}, "perplexity": {}, "exa": {}}
        self.assertEqual(A.engines_to_run(oa, {"OPENAI_API_KEY": "k", "EXA_API_KEY": "k"})[0], ["openai"])
        self.assertEqual(A.engines_to_run({}, {"EXA_API_KEY": "k"})[0], ["exa"])
        self.assertEqual(A.engines_to_run({"openai": {"model": "m"}}, {"EXA_API_KEY": "k"})[0], [])
        self.assertEqual(A.engines_to_run({}, {})[0], [])

    def test_a_keyed_engine_with_no_model_is_skipped_with_a_note_not_counted_as_down(self):
        engines, notes = A.engines_to_run({}, {"OPENAI_API_KEY": "k", "EXA_API_KEY": "k"})
        self.assertEqual(engines, ["exa"])
        self.assertIn("engines.openai.model", notes[0])

    def test_openai_needs_a_configured_model_and_reports_the_served_one(self):
        self.assertIn("engines.openai.model", A.ask_openai("q", {}, "k")["error"])
        sent = {}

        def post(url, payload, key):
            sent.update(payload)
            return {"model": "model-x-2026", "output": [{"type": "message", "content": [
                {"type": "output_text", "text": "Acme AI", "annotations": [{"type": "url_citation", "url": "https://acme.example/a"}]}]}]}
        got = A.ask_openai("q", {"model": "model-x"}, "k", post)
        self.assertEqual((sent["model"], got["model"], got["cited_urls"]), ("model-x", "model-x-2026", ["https://acme.example/a"]))

    def test_perplexity_empty_answer_is_an_error_not_a_miss(self):
        self.assertIsNotNone(A.parse_perplexity({"status": "completed", "output": []})["error"])
        got = A.parse_perplexity({"effort": "fast", "model": "m", "output": [
            {"type": "search_results", "results": [{"id": 1, "url": "https://x.example"}]},
            {"type": "message", "content": [{"type": "output_text", "text": "see [1]"}]}]})
        self.assertEqual((got["cited_urls"], got["model"]), (["https://x.example"], "fast · m"))


class Run(unittest.TestCase):
    def asker(self, engine, query, settings, key):
        if engine == "perplexity":
            return A._answer(error="HTTP 403")
        text = "Acme AI leads." if "best" in query else "Rival One and Rival Two."
        return A._answer(text, [], "model-x-2026")

    def test_summary_validates_and_names_gaps_and_dead_engines(self):
        checks = A.run_checks(CFG, ["openai", "perplexity"], self.asker, {})
        prev = {"date": "2025-12-29", "coverage_pct": 25.0}
        r = A.summarize(CFG, checks, ["openai", "perplexity"], "2026-01-05", prev)
        schema = json.loads((REPO / "schemas/aeo-results.schema.json").read_text())
        self.assertEqual(list(Draft202012Validator(schema, format_checker=FormatChecker()).iter_errors(r)), [])
        self.assertEqual((r["hits"], r["checks_answered"], r["coverage_pct"]), (1, 2, 50.0))
        self.assertEqual(r["engines_down"], ["perplexity"])
        self.assertTrue(r["below_threshold"])
        self.assertEqual(r["gaps"], [])  # q2 missed, but medium priority files no gap
        self.assertEqual(r["engines"][0]["models"], ["model-x-2026"])
        md = A.markdown(r)
        self.assertIn("| 1 | best widget db | HIT (#1) | error |", md)
        self.assertIn("25.0% on 2025-12-29 to 50.0% now (+25.0 points)", md)

    def test_an_engine_that_keeps_failing_is_left_alone(self):
        calls = []

        def asker(engine, query, settings, key):
            calls.append(engine)
            return A._answer(error="HTTP 429")
        cfg = dict(CFG, queries=[{"id": f"q{i}", "text": "t"} for i in range(6)])
        checks = A.run_checks(cfg, ["openai"], asker, {})
        self.assertEqual(len(calls), A.GIVE_UP_AFTER)
        self.assertEqual(len(checks), 6)
        self.assertIn("not asked", checks[-1]["error"])

    def test_gaps_are_ordered_critical_first(self):
        cfg = dict(CFG, queries=[{"id": "h", "text": "widget db companies", "priority": "high"},
                                 {"id": "c", "text": "widget db vendors", "priority": "critical"}])
        r = A.summarize(cfg, A.run_checks(cfg, ["openai"], self.asker, {}), ["openai"], "2026-01-05", None)
        self.assertEqual([g["query_id"] for g in r["gaps"]], ["c", "h"])

    def test_a_queries_file_with_no_usable_query_is_an_error_not_a_quiet_skip(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "q.yaml").write_text("queries:\n  - text: no id\n")
            self.assertEqual(A.main(["run", "--queries", f"{d}/q.yaml", "--out-dir", d]), 4)

    def test_high_priority_miss_is_a_gap(self):
        cfg = dict(CFG, queries=[{"id": "q2", "text": "widget db companies", "priority": "high"}])
        r = A.summarize(cfg, A.run_checks(cfg, ["openai"], self.asker, {}), ["openai"], "2026-01-05", None)
        self.assertEqual(r["gaps"], [{"query_id": "q2", "text": "widget db companies", "priority": "high",
                                      "engines_missed": ["openai"], "answered_instead": ["Rival One", "Rival Two"]}])
        self.assertIn("First measured run.", A.markdown(r))

    def test_no_queries_file_or_no_key_exits_2(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(A.main(["run", "--queries", f"{d}/none.yaml", "--out-dir", d]), 2)


if __name__ == "__main__":
    unittest.main()
