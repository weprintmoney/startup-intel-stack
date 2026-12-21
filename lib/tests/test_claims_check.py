"""Tests for lib/claims_check.py. No network: the model client is a stub."""
from __future__ import annotations

import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import claims_check as C  # noqa: E402

CLAIMS = """# Vetted Claims

## Vetted claims

| Claim | Source | Added | Conditions |
|-------|--------|-------|------------|
| Queries return in under 50 ms | docs/perf.md | 2026-01-05 | State the benchmark hardware |

## Retired claims

| Retired phrase | Why | Say instead |
|----------------|-----|-------------|
| military-grade security | vague | name the cipher |
"""


class StubClient:
    """Returns the queued verdicts in order; records what it was sent."""

    def __init__(self, replies):
        self.replies, self.sent = list(replies), []
        self.messages = SimpleNamespace(create=self.create)

    def create(self, **kw):
        self.sent.append(kw)
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return SimpleNamespace(stop_reason="end_turn", content=[SimpleNamespace(type="text", text=json.dumps(reply))])


def fail(line):
    return {"verdict": "fail", "conflicts": [{"sentence": "s", "category": "retired-claim", "section": "Retired claims",
                                              "line": line, "reason": "r"}]}


PASS = {"verdict": "pass", "conflicts": []}


class Check(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        d = Path(self.tmp.name)
        (d / "claims.md").write_text(CLAIMS)
        (d / "inst.md").write_text("instructions")
        self.paths = {"instructions": d / "inst.md", "claims": d / "claims.md"}

    def checker(self, replies, votes=3):
        self.client = StubClient(replies)
        return C.Checker(self.client, "model-x", votes, **self.paths)

    def test_majority_decides_and_the_draft_goes_in_the_user_turn(self):
        bad = fail("military-grade security")
        r = self.checker([bad, PASS, fail("military-grade security")]).check("copy", "2026-01-05")
        self.assertEqual((r["verdict"], r["votes"]), ("fail", ["fail", "pass", "fail"]))
        self.assertIn("<draft>\ncopy\n</draft>", self.client.sent[0]["messages"][0]["content"])
        self.assertIn("military-grade security", self.client.sent[0]["system"][1]["text"])
        self.assertEqual(self.checker([PASS, fail("military-grade security"), PASS]).check("copy")["verdict"], "pass")

    def test_a_conflict_must_quote_a_line_that_is_in_the_file(self):
        r = self.checker([fail("Military-grade security.")], votes=1).check("copy")
        self.assertEqual((r["verdict"], r["conflicts"][0]["cited"]), ("fail", True))
        r = self.checker([fail("a line the file does not contain")], votes=1).check("copy")
        self.assertEqual((r["verdict"], r["conflicts"], len(r["uncited"])), ("pass", [], 1))
        self.assertIn("not counted", C.format_result("d.md", r))
        self.assertTrue(C.is_cited("Queries return in under 50 ms | docs/perf.md", CLAIMS))

    def test_a_tie_fails_and_too_few_answers_is_an_error(self):
        bad = fail("military-grade security")
        r = self.checker([RuntimeError("boom"), bad, PASS]).check("copy")
        self.assertEqual((r["verdict"], r["votes"]), ("fail", ["fail", "pass"]))
        r = self.checker([RuntimeError("boom"), RuntimeError("boom"), PASS]).check("copy")
        self.assertIn("only 1 of 3 votes", r["error"])
        self.assertIn("boom", self.checker([RuntimeError("boom")], votes=1).check("copy")["error"])

    def test_votes_are_odd_and_at_least_one(self):
        for raw, want in (("0", 1), ("2", 3), ("5", 5), ("x", 3)):
            self.assertEqual(C.votes_from_env({"CLAIMS_CHECK_VOTES": raw}), want)
        self.assertEqual(C.votes_from_env({}), 3)

    def test_printed_text_cannot_issue_workflow_commands_or_close_a_fence(self):
        fence = "`" * 3
        r = {"verdict": "fail", "votes": ["fail"], "conflicts": [{
            "sentence": "x\n::error::forged\n" + fence, "category": "uncleared", "section": "s", "line": "l",
            "reason": "r"}]}
        out = C.format_result("d.md", r)
        self.assertNotIn("\n::", out)
        self.assertNotIn("::error::", out)
        self.assertNotIn(fence, out)

    def test_setup_note_means_not_ready(self):
        self.assertTrue(C.not_ready("> **SETUP NOTE:** fill this in"))
        self.assertFalse(C.not_ready(CLAIMS))

    def test_advisory_mode_reports_in_plain_text_and_never_fails(self):
        buf = io.StringIO()
        root = self.paths["claims"].parent
        with mock.patch.object(C, "CLAIMS", self.paths["claims"]), mock.patch.object(C, "REPO_ROOT", root), \
                mock.patch.dict("os.environ", {"ANTHROPIC_API_KEY": ""}), contextlib.redirect_stdout(buf):
            self.assertEqual(C.main(["--advisory", "draft.md"]), 0)
        self.assertEqual(buf.getvalue().strip(), "Claims check did not run: ANTHROPIC_API_KEY is not set.")


if __name__ == "__main__":
    unittest.main()
