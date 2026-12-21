"""Unit tests for lib/enrichment.py. All fixtures are synthetic.

Run: python -m unittest discover -s lib/tests -p "test_*.py"
"""

import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import enrichment as en  # noqa: E402

LEAD = {"contact_name": "Ada Example", "company_name": "Example Co", "website": "https://www.example.com/x",
        "linkedin_url": "https://www.linkedin.com/in/ada-example"}


class Resp:
    def __init__(self, status=200, body=None, text=None):
        self.status_code, self._body, self._text = status, body, text

    def json(self):
        if self._text is not None:
            raise ValueError("not json")
        return self._body


@contextlib.contextmanager
def workdir():
    old = os.getcwd()
    with tempfile.TemporaryDirectory() as tmp:
        os.chdir(tmp)
        try:
            with mock.patch.dict(os.environ, {"SUPPRESSION_LIST_PATH": str(Path(tmp) / "sup.jsonl")}):
                yield Path(tmp)
        finally:
            os.chdir(old)


def write(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data))


class Gate(unittest.TestCase):
    def test_config_block_and_suppression_both_count(self):
        with workdir() as tmp:
            (tmp / "sup.jsonl").write_text(
                json.dumps({"email": "", "domain": "rival.test", "reason": "competitor"}) + "\n"
                + json.dumps({"email": "", "domain": "optout.test", "reason": "unsubscribe"}) + "\n")
            gate = en.competitor_gate({"competitors": [{"name": "Rival Two", "domain": "https://www.rival2.test"}]})
        self.assertEqual(gate, ({"rival.test", "rival2.test"}, {"rival two"}))
        self.assertTrue(en.is_competitor({"website": "rival2.test"}, gate))
        self.assertTrue(en.is_competitor({"company_name": "RIVAL TWO"}, gate))
        self.assertFalse(en.is_competitor({"website": "optout.test", "company_name": "Other"}, gate))

    def test_empty_template_entry_blocks_nothing(self):
        with workdir():
            gate = en.competitor_gate({"competitors": [{"name": "", "domain": ""}]})
        self.assertFalse(en.is_competitor({"company_name": "", "website": ""}, gate))


class Select(unittest.TestCase):
    def test_skips_enriched_rejects_and_competitors_without_spending_the_cap(self):
        with workdir() as tmp:
            write(tmp / "pre/2026-01-01.json", [
                {"contact_name": "A", "company_name": "Rival"}, {"contact_name": "B", "company_name": "Done"},
                {"contact_name": "C", "company_name": "New"}, {"contact_name": "D", "company_name": "New2"}])
            write(tmp / "pre/2026-01-01-rejects.json", [{"contact_name": "R", "company_name": "Rejected"}])
            write(tmp / "enr/2026-01-01.json", [{"contact_name": "b", "company_name": "done"}])
            with contextlib.redirect_stdout(io.StringIO()):
                batch, skipped = en.select_batch(tmp / "pre", tmp / "enr", 1, (set(), {"rival"}))
        self.assertEqual([b["contact_name"] for b in batch], ["C"])
        self.assertEqual(skipped, 1)


class ProviderOrder(unittest.TestCase):
    def test_first_provider_with_an_email_wins(self):
        calls = []
        finders = {"prospeo": lambda lead, key: calls.append("prospeo") or {},
                   "apollo": lambda lead, key: calls.append("apollo") or {"email": "a@example.com", "apollo_id": "1"},
                   "hunter": lambda lead, key: calls.append("hunter") or {"email": "h@example.com"}}
        with mock.patch.dict(en.FINDERS, finders):
            out = en.Providers({"prospeo": "k", "apollo": "k", "hunter": "k"}, pause=0).find(LEAD)
        self.assertEqual(calls, ["prospeo", "apollo"])
        self.assertEqual(out["email"], "a@example.com")

    def test_a_failing_provider_is_switched_off_and_the_rest_carry_on(self):
        def boom(lead, key):
            raise en.ProviderStop("Prospeo HTTP 429")

        with mock.patch.dict(en.FINDERS, {"prospeo": boom, "hunter": lambda lead, key: {"email": "h@example.com"}}), \
                contextlib.redirect_stdout(io.StringIO()):
            providers = en.Providers({"prospeo": "k", "hunter": "k"}, pause=0)
            self.assertEqual(providers.find(LEAD)["email"], "h@example.com")
            self.assertEqual(providers.active(), ["hunter"])

    def test_stops_when_every_configured_provider_is_off(self):
        def boom(lead, key):
            raise en.ProviderStop("Hunter HTTP 402")

        with mock.patch.dict(en.FINDERS, {"hunter": boom}), contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaises(en.ProviderStop):
                en.Providers({"hunter": "k"}, pause=0).find(LEAD)


class ProviderCalls(unittest.TestCase):
    def test_prospeo_verified_hit_and_no_match(self):
        hit = Resp(200, {"error": False, "person": {"email": {"status": "VERIFIED", "email": "ada@example.com"}}})
        with mock.patch.object(en.requests, "post", return_value=hit) as post:
            out = en.prospeo_email(LEAD, "k")
        self.assertEqual((out["email"], out["email_status"], out["email_source"]),
                         ("ada@example.com", "deliverable", "prospeo"))
        self.assertEqual(post.call_args.kwargs["json"]["data"], {"linkedin_url": LEAD["linkedin_url"]})
        miss = Resp(400, {"error": True, "error_code": "NO_MATCH"})
        with mock.patch.object(en.requests, "post", return_value=miss):
            self.assertEqual(en.prospeo_email(LEAD, "k"), {})

    def test_prospeo_out_of_credits_is_account_wide(self):
        with mock.patch.object(en.requests, "post",
                               return_value=Resp(400, {"error": True, "error_code": "INSUFFICIENT_CREDITS"})):
            with self.assertRaises(en.ProviderStop):
                en.prospeo_email(LEAD, "k")

    def test_apollo_rejects_a_different_person(self):
        other = Resp(200, {"person": {"name": "Bob Other", "email": "bob@example.com", "email_status": "verified"}})
        with mock.patch.object(en.requests, "post", return_value=other):
            self.assertEqual(en.apollo_email(LEAD, "k"), {})

    def test_apollo_carries_location_and_never_asks_for_personal_email(self):
        person = {"name": "Ada Example", "email": "ada@example.com", "email_status": "verified", "id": "p1",
                  "city": "Springfield", "state": "Illinois", "country": "United States",
                  "organization": {"city": "Chicago", "state": "Illinois", "country": "United States"}}
        with mock.patch.object(en.requests, "post", return_value=Resp(200, {"person": person})) as post:
            out = en.apollo_email(LEAD, "k")
        self.assertIs(post.call_args.kwargs["json"]["reveal_personal_emails"], False)
        self.assertEqual(out["_contact_location"], "Springfield, Illinois, United States")
        self.assertEqual(out["_country"], "US")

    def test_block_page_never_reads_as_not_found(self):
        with mock.patch.object(en.requests, "get", return_value=Resp(200, text="<html>")):
            with self.assertRaises(en.ProviderStop):
                en.hunter_email(LEAD, "k")

    def test_hunter_reads_score_and_verifies(self):
        finder = Resp(200, {"data": {"email": "ada@example.com", "score": 91}})
        verifier = Resp(200, {"data": {"result": "deliverable"}})
        with mock.patch.object(en.requests, "get", side_effect=[finder, verifier]):
            out = en.hunter_email(LEAD, "k")
        self.assertEqual((out["email_status"], out["email_confidence_score"]), ("deliverable", 91))
        with mock.patch.object(en.requests, "get", return_value=Resp(200, {"data": {"email": "x@example.com",
                                                                                   "score": 40}})):
            self.assertEqual(en.hunter_email(LEAD, "k"), {})


class Records(unittest.TestCase):
    def test_build_record_keeps_raw_values_and_fills_blanks(self):
        with workdir():
            rec = en.build_record({**LEAD, "country_code": "CA"},
                                  {"email": "ada@example.com", "email_status": "deliverable", "email_verified": True,
                                   "_country": "US", "_company_hq_location": "Chicago, Illinois"}, "2026-01-02")
        self.assertEqual(rec["country_code"], "CA")
        self.assertEqual(rec["company_hq_location"], "Chicago, Illinois")
        self.assertFalse(any(k.startswith("_") for k in rec))

    def test_suppressed_email_is_flagged(self):
        with workdir() as tmp:
            (tmp / "sup.jsonl").write_text(json.dumps({"email": "ada@example.com", "domain": "",
                                                       "reason": "unsubscribe"}) + "\n")
            rec = en.build_record(LEAD, {"email": "ada@example.com", "email_status": "deliverable"}, "2026-01-02")
        self.assertTrue(rec["suppressed"])

    def test_who_goes_to_research(self):
        base = {"email_status": "deliverable"}
        self.assertTrue(en.needs_research(base))
        self.assertFalse(en.needs_research({**base, "signals_checked": "2026-01-01"}))
        self.assertFalse(en.needs_research({**base, "suppressed": True}))
        self.assertFalse(en.needs_research({"email_status": "not_found"}))
        no_provider = {"email_status": "not_found", "email_lookup": en.NO_PROVIDER}
        self.assertFalse(en.needs_research(no_provider))
        self.assertTrue(en.needs_research({**no_provider, "linkedin_url": "https://www.linkedin.com/in/x"}))


class Lookup(unittest.TestCase):
    def run_lookup(self, keys, finders=None):
        args = mock.Mock(cap=10, todo=".agent-in/research-todo.json")
        with mock.patch.dict(en.FINDERS, finders or {}), contextlib.redirect_stdout(io.StringIO()), \
                mock.patch.object(en, "_profile", return_value={}):
            rc = en.cmd_lookup(args, en.Providers(keys, pause=0), "2026-01-02")
        return rc

    def test_no_provider_writes_not_found_and_still_researches_linkedin_leads(self):
        with workdir() as tmp:
            write(tmp / "leads/pre-filtered/2026-01-01.json", [LEAD, {"contact_name": "No Link", "company_name": "Z"}])
            self.assertEqual(self.run_lookup({}), 0)
            records = json.loads((tmp / "leads/enriched/2026-01-02.json").read_text())
            todo = json.loads((tmp / ".agent-in/research-todo.json").read_text())
        self.assertEqual({r["email_status"] for r in records}, {"not_found"})
        self.assertEqual({r["email_lookup"] for r in records}, {"no_provider"})
        self.assertEqual([t["lead_key"] for t in todo], ["ada example|example co"])

    def test_provider_failure_keeps_what_was_looked_up(self):
        seen = []

        def flaky(lead, key):
            seen.append(lead["contact_name"])
            if len(seen) > 1:
                raise en.ProviderStop("Hunter HTTP 429")
            return {"email": "ada@example.com", "email_status": "deliverable", "email_verified": True}

        with workdir() as tmp:
            write(tmp / "leads/pre-filtered/2026-01-01.json", [LEAD, {"contact_name": "Bo Two", "company_name": "Z"}])
            self.assertEqual(self.run_lookup({"hunter": "k"}, {"hunter": flaky}), 0)
            records = json.loads((tmp / "leads/enriched/2026-01-02.json").read_text())
        self.assertEqual([r["contact_name"] for r in records], ["Ada Example"])


class Merge(unittest.TestCase):
    REC = {"contact_name": "Ada Example", "company_name": "Example Co", "email": "ada@example.com",
           "email_status": "deliverable", "metro_match": "unknown"}

    def test_only_evidenced_fields_survive(self):
        entry = {"funding_date": "last month", "product_launch_date": "2026-10-00",
                 "funding_round": " Series A ", "announcement_link": "https://x.test/a",
                 "pain_points": [{"quote": "q", "source": "https://x.test/p", "date": "2026-01-01"},
                                 {"quote": "q2", "source": "https://x.test/p", "date": "2026-02-30"},
                                 {"quote": "no source", "date": "2026-01-01"}],
                 "hiring_signal": {"role": "Head of X", "link": "not a url", "date": "2026-01-01"},
                 "rfp_status": "maybe", "email": "evil@example.com", "suppressed": False, "country_code": "us"}
        out = en.clean_research(entry, self.REC)
        self.assertEqual(out, {"funding_round": "Series A", "announcement_link": "https://x.test/a",
                               "pain_points": [{"quote": "q", "source": "https://x.test/p", "date": "2026-01-01"}]})

    def test_local_office_needs_a_url_and_never_downgrades(self):
        claim = {"metro_match": "local_office", "metro_evidence": "https://x.test/careers"}
        self.assertEqual(en.clean_research(claim, self.REC, metros=True)["metro_match"], "local_office")
        self.assertNotIn("metro_match", en.clean_research(claim, self.REC, metros=False))
        self.assertNotIn("metro_match", en.clean_research({"metro_match": "local_office"}, self.REC, metros=True))
        self.assertNotIn("metro_match",
                         en.clean_research({"metro_match": "none"}, {**self.REC, "metro_match": "contact"}, True))

    def test_merge_applies_only_to_listed_leads_and_stamps_them(self):
        with workdir() as tmp:
            other = {**self.REC, "contact_name": "Bo Two", "email": "bo@example.com"}
            write(tmp / "leads/enriched/2026-01-02.json", [self.REC, other])
            write(tmp / "todo.json", [{"lead_key": "ada example|example co"}])
            write(tmp / "research.json", [{"lead_key": "ada example|example co", "rfp_status": "evaluating"},
                                          {"lead_key": "bo two|example co", "rfp_status": "active_rfp"}])
            args = mock.Mock(todo=str(tmp / "todo.json"), research=str(tmp / "research.json"))
            with contextlib.redirect_stdout(io.StringIO()), mock.patch.object(en, "_profile", return_value={}):
                en.cmd_merge(args, "2026-01-03")
            ada, bo = json.loads((tmp / "leads/enriched/2026-01-02.json").read_text())
        self.assertEqual((ada["rfp_status"], ada["signals_checked"]), ("evaluating", "2026-01-03"))
        self.assertNotIn("rfp_status", bo)
        self.assertNotIn("signals_checked", bo)

    def test_malformed_research_file_applies_nothing(self):
        with workdir() as tmp:
            (tmp / "r.json").write_text("{not json")
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(en._read_research(tmp / "r.json"), [])


class Helpers(unittest.TestCase):
    def test_name_match_is_last_name_plus_first_initial(self):
        self.assertTrue(en.name_matches("Ada Example", "A. Example"))
        self.assertFalse(en.name_matches("Ada Example", "Bob Example"))
        self.assertFalse(en.name_matches("Ada Example", ""))

    def test_lead_id_is_a_slug(self):
        self.assertEqual(en.lead_id_for({"company_name": "Example Co.", "contact_name": "Ada O'Example"}),
                         "example-co-ada-o-example")


if __name__ == "__main__":
    unittest.main()
