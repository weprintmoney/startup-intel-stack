"""Unit tests for lib/apollo_proxy.py and lib/apollo_search.py.

Run: python -m unittest discover -s lib/tests -p "test_*.py"
"""

import io
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import apollo_proxy as ap  # noqa: E402
import apollo_search as asr  # noqa: E402


class FakeResp(io.BytesIO):
    status = 200

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class Relay(unittest.TestCase):
    def setUp(self):
        self.sent = []

        def opener(req, timeout=0):
            self.sent.append(req)
            return FakeResp(b'{"people": []}')

        self.relay = ap.Relay("SECRET", max_calls=2, opener=opener)

    def test_forwards_allowed_endpoints_with_the_key_and_strips_a_caller_key(self):
        status, _ = self.relay.handle("/mixed_people/search", b'{"page": 1, "api_key": "x"}')
        self.assertEqual(status, 200)
        req = self.sent[0]
        self.assertEqual(req.full_url, "https://api.apollo.io/api/v1/mixed_people/search")
        self.assertEqual(req.get_header("X-api-key"), "SECRET")
        self.assertEqual(json.loads(req.data), {"page": 1})

    def test_refuses_other_endpoints_bad_bodies_and_calls_past_the_budget(self):
        for path, body, want in [("/people/match", b"{}", 403), ("/../v1/users", b"{}", 403),
                                 ("/mixed_people/search", b"nope", 400), ("/mixed_people/search", b"[]", 400)]:
            self.assertEqual(self.relay.handle(path, body)[0], want, path)
        self.assertEqual(self.sent, [])
        self.assertEqual([self.relay.handle("/mixed_people/search", b"{}")[0] for _ in range(3)], [200, 200, 429])
        self.assertEqual(len(self.sent), 2)


    def test_bulk_match_is_budgeted_per_person_and_never_reveals_contact_details(self):
        relay = ap.Relay("S", max_calls=50, opener=self.relay.opener, max_matches=3)
        body = json.dumps({"details": [{"id": "a"}, {"id": "b"}], "reveal_personal_emails": True}).encode()
        self.assertEqual(relay.handle("/people/bulk_match", body)[0], 200)
        sent = json.loads(self.sent[-1].data)
        self.assertEqual((sent["reveal_personal_emails"], sent["reveal_phone_number"]), (False, False))
        self.assertEqual(relay.handle("/people/bulk_match", body)[0], 429)
        self.assertEqual(relay.handle("/people/bulk_match", b"{}")[0], 429)
        self.assertEqual(len(self.sent), 1)


class Trim(unittest.TestCase):
    def test_keeps_lead_fields_and_drops_the_rest(self):
        resp = {"pagination": {"page": 1}, "people": [{
            "id": "p1", "name": "Ada L", "title": "CTO", "email": "x@y.z", "photo_url": "u", "linkedin_url": "",
            "organization": {"name": "Acme", "estimated_num_employees": 80, "logo_url": "u",
                             "keywords": [str(i) for i in range(30)], "short_description": "d" * 500},
        }]}
        got = asr.trim(resp)
        person = got["people"][0]
        self.assertEqual({k: v for k, v in person.items() if k != "organization"},
                         {"id": "p1", "name": "Ada L", "title": "CTO"})
        self.assertEqual(person["organization"]["name"], "Acme")
        self.assertEqual(len(person["organization"]["keywords"]), 12)
        self.assertEqual(len(person["organization"]["short_description"]), 300)
        self.assertNotIn("logo_url", person["organization"])
        self.assertEqual(got["pagination"], {"page": 1})


if __name__ == "__main__":
    unittest.main()
