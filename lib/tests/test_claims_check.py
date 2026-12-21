"""Tests for lib/claims_check.py. No network: the model client is a stub."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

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
        self.assertEqual(self.checker([PASS, fail("x" * 9), PASS]).check("copy")["verdict"], "pass")

    def test_a_quoted_line_is_confirmed_against_the_file(self):
        r = self.checker([fail("Military-grade security.")], votes=1).check("copy")
        self.assertTrue(r["conflicts"][0]["cited"])
        r = self.checker([fail("a line the file does not contain")], votes=1).check("copy")
        self.assertFalse(r["conflicts"][0]["cited"])
        self.assertIn("[line not found verbatim", C.format_result("d.md", r))
        self.assertTrue(C.is_cited("Queries return in under 50 ms | docs/perf.md", CLAIMS))

    def test_errors_do_not_count_as_votes_and_all_errors_is_an_error(self):
        r = self.checker([RuntimeError("boom"), PASS, PASS]).check("copy")
        self.assertEqual(r["votes"], ["pass", "pass"])
        self.assertIn("boom", self.checker([RuntimeError("boom")], votes=1).check("copy")["error"])

    def test_setup_note_means_not_ready(self):
        self.assertTrue(C.not_ready("> **SETUP NOTE:** fill this in"))
        self.assertFalse(C.not_ready(CLAIMS))

    def test_frontmatter_is_not_checked(self):
        self.assertEqual(C.strip_frontmatter("---\ntitle: x\n---\nbody\n"), "body\n")


if __name__ == "__main__":
    unittest.main()
