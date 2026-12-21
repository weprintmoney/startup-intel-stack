"""Unit tests for the code that picks an agent's work: profile_todo, enrollment_todo, agent_inputs,
company_leads. All fixtures are synthetic.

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

import agent_inputs  # noqa: E402
import company_leads  # noqa: E402
import enrollment_todo as et  # noqa: E402
import profile_todo as pt  # noqa: E402


def lead(name, company, email, **kw):
    return {"contact_name": name, "company_name": company, "email": email, "email_status": "deliverable",
            "website": f"https://{company.lower().replace(' ', '')}.test", **kw}


@contextlib.contextmanager
def repo(suppressed=()):
    old = os.getcwd()
    with tempfile.TemporaryDirectory() as tmp:
        os.chdir(tmp)
        sup = Path(tmp) / "sup.jsonl"
        sup.write_text("".join(json.dumps({"email": e, "domain": "", "reason": "unsubscribe"}) + "\n"
                               for e in suppressed))
        try:
            with mock.patch.dict(os.environ, {"SUPPRESSION_LIST_PATH": str(sup)}), \
                    contextlib.redirect_stdout(io.StringIO()):
                yield Path(tmp)
        finally:
            os.chdir(old)


def write(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data))


class ProfileTodo(unittest.TestCase):
    def test_selects_only_reachable_unprofiled_leads_and_reuses_company_profiles(self):
        with repo(suppressed=["sup@d.test"]) as tmp:
            write(tmp / "enr/2026-01-02.json", [
                lead("A One", "Alpha", "a@alpha.test", hiring_signal={"role": "x"}),
                lead("B Two", "Beta", "b@beta.test", email_status="risky"),
                lead("C Three", "Gamma", "done@gamma.test"),
                lead("D Four", "Delta", "sup@d.test"),
                lead("E Five", "Rival", "e@rival.test"),
                lead("F Six", "Gamma", "f@gamma.test"),
                lead("A One", "Alpha", "a@alpha.test"),
            ])
            write(tmp / "prof/2026-01-01.json", [{"email": "done@gamma.test", "company_name": "Gamma",
                                                  "fields": {"cloud": {"value": "x", "confidence": 80}}}])
            leads, dims = pt.select(tmp / "enr", tmp / "prof", 10, gate=(set(), {"rival"}))
        self.assertEqual([t["email"] for t in leads], ["a@alpha.test", "f@gamma.test"])
        self.assertEqual(leads[0]["lead_id"], "alpha-a-one")
        self.assertEqual(leads[0]["company_key"], "alpha.test")
        self.assertEqual(leads[0]["evidence"], {"hiring_signal": {"role": "x"}})
        self.assertIn("reuse_fields", leads[1])
        self.assertEqual(dims, ["cloud"])

    def test_cap(self):
        with repo() as tmp:
            write(tmp / "enr/a.json", [lead(f"N {i}", f"Co{i}", f"n{i}@co{i}.test") for i in range(5)])
            leads, _ = pt.select(tmp / "enr", tmp / "prof", 2, gate=(set(), set()))
        self.assertEqual(len(leads), 2)


class EnrollTodo(unittest.TestCase):
    def setup_repo(self, tmp):
        write(tmp / "leads/enriched/2026-01-02.json", [
            lead("A One", "Alpha", "a@alpha.test", country_code="US"),
            lead("B Two", "Beta", "b@beta.test", country_code="DE"),
            lead("C Three", "Gamma", "c@gamma.test"),
            lead("D Four", "Delta", "sup@d.test"),
            lead("E Five", "Epsilon", ""),
            lead("F Six", "Zeta", "f@zeta.test"),
        ])
        write(tmp / "sends/queue/2026-01-01-gamma-c-three-touch1.json", {"lead_id": "gamma-c-three", "to": "x@y.test"})
        write(tmp / "leads/critic/2026-01-02.json", [{"lead_email": "a@alpha.test", "decision": "PASS"},
                                                     {"lead_email": "b@beta.test", "decision": "FAIL"}])
        write(tmp / "prof/2026-01-02.json", [{"email": "a@alpha.test", "fields": {}}])

    def test_crm_gate_keeps_pending_contacts_only(self):
        crm = {"a@alpha.test": {"id": "rec1", "sequence_status": "pending"},
               "b@beta.test": {"id": "rec2", "sequence_status": "pending", "outreach_channel": "email"},  # EU wins
               "f@zeta.test": {"id": "rec3", "sequence_status": "enrolled"}}
        with repo(suppressed=["sup@d.test"]) as tmp:
            self.setup_repo(tmp)
            todo, skipped = et.select_enroll(cap=10, skip_gate=False, profiles_dir=tmp / "prof", lookup=crm.get)
        self.assertEqual([(t["lead_id"], t["contact_id"], t["outreach_channel"]) for t in todo],
                         [("alpha-a-one", "rec1", "email"), ("beta-b-two", "rec2", "linkedin_only")])
        self.assertIn("profile", todo[0])
        self.assertEqual(skipped, {"already drafted": 1, "suppressed": 1, "no email": 1, "not pending in CRM": 1})

    def test_critic_gate_needs_a_pass_and_survives_a_crm_error(self):
        def broken(email):
            raise RuntimeError("crm down")

        with repo(suppressed=["sup@d.test"]) as tmp:
            self.setup_repo(tmp)
            todo, skipped = et.select_enroll(cap=10, skip_gate=True, profiles_dir=tmp / "prof", lookup=broken)
        self.assertEqual([(t["lead_id"], t["contact_id"]) for t in todo], [("alpha-a-one", "")])
        self.assertEqual(skipped["no PASS verdict"], 2)


class Inputs(unittest.TestCase):
    def test_competitors_extract_holds_names_and_domains_only(self):
        with repo() as tmp:
            (tmp / "sup.jsonl").write_text(
                json.dumps({"email": "", "domain": "rival.test", "reason": "competitor"}) + "\n"
                + json.dumps({"email": "person@optout.test", "domain": "", "reason": "unsubscribe"}) + "\n")
            got = agent_inputs.competitors({"competitors": [{"name": "Rival Two", "domain": "rival2.test"}]})
        self.assertEqual(got, {"company_names": ["rival two"], "domains": ["rival.test", "rival2.test"]})
        self.assertNotIn("optout", json.dumps(got))

    def test_company_stamp_reads_domains_and_names(self):
        with repo() as tmp:
            (tmp / "s.json").write_text(json.dumps(["https://www.alpha.test/about", "Beta Works", 7, ""]))
            self.assertEqual(company_leads.searched_ids(tmp / "s.json"), {"alpha.test", "beta works"})
            self.assertEqual(company_leads.searched_ids(tmp / "missing.json"), set())


if __name__ == "__main__":
    unittest.main()
