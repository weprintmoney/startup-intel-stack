"""Unit tests for lib/apify_ingest.py. All fixtures are synthetic.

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

import jsonschema

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import apify_ingest as ai  # noqa: E402

SCHEMAS = Path(__file__).resolve().parents[2] / "schemas"
PROFILE = {
    "icp": {"buyer_titles": ["Head of People", "HR Business Partner"], "verticals": ["software", "legal"],
            "locations": [{"metro": "Capital Area", "city": "Springfield", "region": "Illinois",
                           "aliases": ["Chatham"]}]},
    "competitors": [{"name": "Rival", "domain": "rival.test"}],
    "apify_sources": {"enabled": True, "max_items_per_source": 150, "sources": [
        {"id": "li-people", "kind": "linkedin_people_search", "actor": "u/people", "enabled": True, "emit": "contact",
         "input": {"currentJobTitles": [], "locations": ["Set By Hand"], "maxItems": 50}},
        {"id": "li-employees", "kind": "linkedin_company_employees", "actor": "u/emp", "enabled": True,
         "emit": "contact", "input": {"companies": [], "jobTitles": [], "locations": [], "maxItems": 5}},
        {"id": "off", "kind": "google_maps", "actor": "u/maps", "enabled": False, "emit": "company", "input": {}},
    ]},
}
PEOPLE_SRC, EMP_SRC = PROFILE["apify_sources"]["sources"][:2]
MAPS_SRC = {"id": "maps", "kind": "google_maps", "actor": "u/maps", "emit": "company", "signal": "local_employer",
            "input": {}}
JOBS_SRC = {"id": "jobs", "kind": "job_postings", "actor": "u/jobs", "emit": "company",
            "signal": "hiring_people_function", "input": {"country": "US"}}
PERSON = {"firstName": "Pat", "lastName": "Sample", "linkedinUrl": "https://LinkedIn.com/in/Pat-Sample/?x=1",
          "location": {"linkedinText": "Springfield, Illinois, United States"},
          "currentPositions": [{"title": "Head of People", "companyName": "Example Co",
                                "companyWebsite": "https://www.example.test", "companySize": "51-200"}]}


def valid(schema: str, record: dict) -> None:
    jsonschema.validate(record, json.loads((SCHEMAS / schema).read_text()))


@contextlib.contextmanager
def repo():
    old = os.getcwd()
    with tempfile.TemporaryDirectory() as tmp:
        os.chdir(tmp)
        try:
            with mock.patch.dict(os.environ, {"SUPPRESSION_LIST_PATH": str(Path(tmp) / "sup.jsonl")}, clear=False), \
                    contextlib.redirect_stdout(io.StringIO()):
                yield Path(tmp)
        finally:
            os.chdir(old)


def write(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data))


def fresh_seen():
    return {"urls": set(), "keys": set(), "companies": set(), "gate": ({"rival.test"}, {"rival"})}


class Inputs(unittest.TestCase):
    def test_empty_lists_fill_from_icp_and_set_values_stay(self):
        with repo() as tmp:
            run_input, searched = ai.build_input(PEOPLE_SRC, PROFILE, tmp / "companies")
        self.assertEqual(run_input["currentJobTitles"], ["Head of People", "HR Business Partner"])
        self.assertEqual(run_input["locations"], ["Set By Hand"])
        self.assertEqual(searched, [])
        self.assertEqual(PEOPLE_SRC["input"]["currentJobTitles"], [])  # the config is not mutated

    def test_company_employees_takes_waiting_companies(self):
        with repo() as tmp:
            write(tmp / "companies/a.json", [
                {"company_name": "Waiting", "linkedin_company_url": "https://www.linkedin.com/company/waiting"},
                {"company_name": "Done", "linkedin_company_url": "https://x", "people_searched_date": "2026-01-01"},
                {"company_name": "No Url"}])
            run_input, searched = ai.build_input(EMP_SRC, PROFILE, tmp / "companies")
        self.assertEqual(run_input["companies"], ["https://www.linkedin.com/company/waiting"])
        self.assertEqual(run_input["locations"], ["Springfield"])
        self.assertEqual([c["company_name"] for c in searched], ["Waiting"])

    def test_cap_precedence_and_source_selection(self):
        self.assertEqual(ai.effective_cap(PEOPLE_SRC, PEOPLE_SRC["input"], PROFILE, "20"), 20)
        self.assertEqual(ai.effective_cap({"max_total_items": 7}, {"maxItems": 50}, PROFILE, ""), 7)
        self.assertEqual(ai.effective_cap({}, {"maxItems": 50}, PROFILE, ""), 50)
        self.assertEqual(ai.effective_cap({}, {}, PROFILE, ""), 150)
        self.assertEqual([s["id"] for s in ai.selected_sources(PROFILE, "")], ["li-people", "li-employees"])
        self.assertEqual([s["id"] for s in ai.selected_sources(PROFILE, "li-employees, off")], ["li-employees"])


class Mapping(unittest.TestCase):
    def test_contact_maps_to_a_schema_valid_raw_lead(self):
        rec = ai.map_contact(PERSON, PEOPLE_SRC, "run1", PROFILE)
        valid("lead-raw.schema.json", rec)
        self.assertEqual((rec["contact_name"], rec["contact_title"], rec["company_name"], rec["website"]),
                         ("Pat Sample", "Head of People", "Example Co", "example.test"))
        self.assertEqual(rec["linkedin_url"], "https://www.linkedin.com/in/pat-sample")
        self.assertEqual((rec["employee_count"], rec["country_code"], rec["metro_match"]), (125, "US", "contact"))

    def test_alternate_field_shapes_and_missing_identity(self):
        alt = {"fullName": "Lee Sample", "url": "https://www.linkedin.com/in/lee", "headline": "HR Lead at Other Co",
               "location": "Elsewhere, TX"}
        rec = ai.map_contact(alt, PEOPLE_SRC, "run1", PROFILE)
        self.assertEqual((rec["contact_title"], rec["company_name"], rec["country_code"], rec["metro_match"]),
                         ("HR Lead", "Other Co", "US", "unknown"))
        self.assertIsNone(ai.map_contact({"fullName": "No Url"}, PEOPLE_SRC, "run1", PROFILE))
        self.assertIsNone(ai.map_contact({"url": "https://www.linkedin.com/in/x"}, PEOPLE_SRC, "run1", PROFILE))

    def test_companies_from_maps_and_job_postings(self):
        place = {"title": "Example Legal", "website": "https://www.examplelegal.test/", "address": "1 Main St",
                 "city": "Chatham", "state": "IL", "countryCode": "us", "categoryName": "Law firm",
                 "url": "https://maps.test/p1", "placeId": "p1"}
        rec = ai.map_company(place, MAPS_SRC, "run1", PROFILE, "2026-01-02")
        valid("company-lead.schema.json", rec)
        self.assertEqual((rec["website"], rec["country_code"], rec["metro_match"], rec["source_id"]),
                         ("examplelegal.test", "US", "company_hq", "p1"))
        post = {"company": "Example Soft", "location": "Springfield, IL", "url": "https://jobs.test/1", "id": "j1",
                "postedAt": "2026-01-01T10:00:00Z", "positionName": "HR Business Partner"}
        rec = ai.map_company(post, JOBS_SRC, "run1", PROFILE, "2026-01-02")
        valid("company-lead.schema.json", rec)
        self.assertEqual((rec["signal_date"], rec["posting_title"], rec["country_code"], rec["city"]),
                         ("2026-01-01", "HR Business Partner", "US", "Springfield"))
        self.assertIsNone(ai.map_company({}, MAPS_SRC, "run1", PROFILE, "2026-01-02"))

    def test_events_keep_future_dated_rows_and_person_organizers(self):
        src = {"id": "meetups", "kind": "meetup", "actor": "u/meetup", "emit": "event"}
        item = {"eventName": "People Ops Night", "date": "2026-02-01T18:00", "eventUrl": "https://e.test/1",
                "organizerName": "Pat Sample", "organizerProfileUrl": "https://www.linkedin.com/in/pat-sample"}
        row, organizer = ai.map_event(item, src, "run1", "2026-01-02")
        self.assertEqual((row["event"], row["date"]), ("People Ops Night", "2026-02-01"))
        valid("lead-raw.schema.json", organizer)
        self.assertEqual(ai.map_event({**item, "date": "2025-12-01"}, src, "run1", "2026-01-02"), (None, None))


class Candidates(unittest.TestCase):
    def test_drops_duplicates_competitors_and_unmapped(self):
        seen = fresh_seen()
        seen["urls"].add("https://www.linkedin.com/in/known")
        items = [PERSON, PERSON, {"fullName": "Known One", "url": "https://www.linkedin.com/in/known"},
                 {"fullName": "At Rival", "url": "https://www.linkedin.com/in/r", "company": "Rival"}, {"x": 1}, "junk"]
        out = ai.candidates_for(PEOPLE_SRC, items, "run1", PROFILE, "2026-01-02", seen)
        self.assertEqual(out["dropped"], {"unmapped": 2, "duplicate": 2, "competitor": 1})
        self.assertEqual([(c["ref"], c["type"]) for c in out["candidates"]], [(0, "contact")])

    def test_company_search_results_inherit_the_company_signal(self):
        out = ai.candidates_for(EMP_SRC, [PERSON], "run1", PROFILE, "2026-01-02", fresh_seen())
        ai._carry_company_signal(out, [{"company_name": "example co", "signal": "local_employer",
                                        "evidence_url": "https://maps.test/p1"}])
        self.assertEqual(out["candidates"][0]["record"]["signal"], "local_employer")


class Fetch(unittest.TestCase):
    def test_fetch_writes_candidates_and_reports_refusals_and_errors(self):
        profile = json.loads(json.dumps(PROFILE))
        profile["apify_sources"]["sources"] += [
            {"id": "cookie", "kind": "linkedin_people_search", "actor": "u/x", "enabled": True, "emit": "contact",
             "input": {"li_at": "secret"}},
            {"id": "boom", "kind": "google_maps", "actor": "u/maps", "enabled": True, "emit": "company", "input": {}}]

        def runner(actor, run_input, max_items):
            if actor == "u/maps":
                raise ai.apify.ApifyError("HTTP 500")
            return {"run_id": "run1", "items": [PERSON]}

        with repo() as tmp, mock.patch.dict(os.environ, {"SOURCE_IDS": "", "DRY_RUN": "", "MAX_ITEMS": ""}):
            self.assertEqual(ai.cmd_fetch(profile, "2026-01-02", runner), 0)
            summary = {r["source_id"]: r["status"] for r in json.loads((tmp / ai.IN_DIR / "summary.json").read_text())}
            people = json.loads((tmp / ai.IN_DIR / "li-people.json").read_text())
            self.assertFalse((tmp / ai.IN_DIR / "cookie.json").exists())
        self.assertEqual(summary["li-people"], "ok")
        self.assertTrue(summary["li-employees"].startswith("skipped"))
        self.assertTrue(summary["cookie"].startswith("refused"))
        self.assertTrue(summary["boom"].startswith("error"))
        self.assertEqual(len(people["candidates"]), 1)


class Apply(unittest.TestCase):
    def source(self):
        other = {**ai.map_contact(PERSON, PEOPLE_SRC, "r", PROFILE), "contact_name": "Lee Sample",
                 "linkedin_url": "https://www.linkedin.com/in/lee"}
        return {"source_id": "li-people", "emit": "contact", "searched_companies": ["example.test"], "events": [],
                "candidates": [
                    {"ref": 0, "type": "contact", "record": ai.map_contact(PERSON, PEOPLE_SRC, "r", PROFILE)},
                    {"ref": 1, "type": "contact", "record": other},
                    {"ref": 2, "type": "contact", "record": {**other, "company_name": "Third Co",
                                                             "linkedin_url": "https://www.linkedin.com/in/t"}}]}

    def test_one_contact_per_company_best_title_wins_and_segments_are_checked(self):
        decisions = {("li-people", 0): {"keep": True, "title_rank": 1, "icp_segment": "software"},
                     ("li-people", 1): {"keep": True, "title_rank": 0, "icp_segment": "made up",
                                        "icp_rationale": "x" * 500}}
        contacts, companies = ai.kept_records(self.source(), decisions, ["software", "legal"])
        self.assertEqual([c["contact_name"] for c in contacts], ["Lee Sample"])
        self.assertEqual(contacts[0]["icp_segment"], "")
        self.assertEqual(len(contacts[0]["icp_rationale"]), 300)
        self.assertEqual(companies, [])

    def test_apply_writes_kept_leads_and_stamps_searched_companies(self):
        with repo() as tmp, mock.patch.dict(os.environ, {"EXA_API_KEY": "", "APOLLO_API_KEY": ""}):
            write(tmp / ai.IN_DIR / "li-people.json", self.source())
            write(tmp / ai.IN_DIR / "summary.json", [])
            write(tmp / ai.DECISIONS, [{"source_id": "li-people", "ref": 0, "keep": True, "icp_segment": "software"},
                                       {"source_id": "li-people", "ref": 1, "keep": False, "reason": "title"},
                                       {"source_id": "other", "ref": 2, "keep": True}, "junk"])
            write(tmp / ai.COMPANIES / "a.json", [{"company_name": "Example Co", "website": "example.test"}])
            self.assertEqual(ai.cmd_apply(PROFILE, "2026-01-02"), 0)
            leads = json.loads((tmp / ai.RAW / "2026-01-02-apify-li-people.json").read_text())
            company = json.loads((tmp / ai.COMPANIES / "a.json").read_text())[0]
        self.assertEqual([r["contact_name"] for r in leads], ["Pat Sample"])
        valid("lead-raw.schema.json", leads[0])
        self.assertEqual(company["people_searched_date"], "2026-01-02")

    def test_without_decisions_nothing_is_written_or_stamped(self):
        with repo() as tmp, mock.patch.dict(os.environ, {"EXA_API_KEY": "", "APOLLO_API_KEY": ""}):
            write(tmp / ai.IN_DIR / "li-people.json", self.source())
            write(tmp / ai.COMPANIES / "a.json", [{"company_name": "Example Co", "website": "example.test"}])
            self.assertEqual(ai.cmd_apply(PROFILE, "2026-01-02"), 0)
            self.assertFalse((tmp / ai.RAW).exists())
            self.assertNotIn("people_searched_date", json.loads((tmp / ai.COMPANIES / "a.json").read_text())[0])

    def test_a_search_that_found_nobody_new_is_still_stamped(self):
        with repo() as tmp, mock.patch.dict(os.environ, {"EXA_API_KEY": "", "APOLLO_API_KEY": ""}):
            write(tmp / ai.IN_DIR / "li-people.json", {**self.source(), "candidates": []})
            write(tmp / ai.COMPANIES / "a.json", [{"company_name": "Example Co", "website": "example.test"}])
            self.assertEqual(ai.cmd_apply(PROFILE, "2026-01-02"), 0)
            company = json.loads((tmp / ai.COMPANIES / "a.json").read_text())[0]
        self.assertEqual(company["people_searched_date"], "2026-01-02")

    def test_a_code_shared_by_a_state_and_an_eu_country_is_not_guessed(self):
        self.assertEqual([ai.country_code(x) for x in ("Austin, TX", "Munich, DE", "Dover, DE, United States",
                                                       "Berlin, Germany", "")],
                         ["US", "UNKNOWN", "US", "DE", "UNKNOWN"])
        self.assertTrue(ai.ambiguous_eu("Valletta, MT"))
        self.assertFalse(ai.ambiguous_eu("Austin, TX"))

    def test_event_table_and_url_resolution(self):
        with repo() as tmp:
            ai.write_events([{"event": "B | Night", "date": "2026-03-01", "organizer": "", "url": "https://e.test/2",
                              "venue": "", "source": "meetups"},
                             {"event": "A", "date": "2026-02-01", "organizer": "", "url": "", "venue": "",
                              "source": "meetups"}], tmp / "events.md", "2026-01-02")
            text = (tmp / "events.md").read_text()
            self.assertTrue(text.startswith("---\ntitle:"))
            self.assertLess(text.index("| A |"), text.index("| B / Night |"))
            write(tmp / "c/a.json", [{"company_name": "One"}, {"company_name": "Two"},
                                     {"company_name": "Has", "linkedin_company_url": "https://x"}])

            def lookup(rec):
                if rec["company_name"] == "Two":
                    raise RuntimeError("search down")
                return "https://www.linkedin.com/company/one"

            self.assertEqual(ai.resolve_company_urls(tmp / "c", lookup), 1)
            self.assertEqual(json.loads((tmp / "c/a.json").read_text())[0]["linkedin_company_url"],
                             "https://www.linkedin.com/company/one")


if __name__ == "__main__":
    unittest.main()
