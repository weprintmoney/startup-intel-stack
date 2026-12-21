"""Search Apollo through the local relay (lib/apollo_proxy.py). The crawler agent's only network tool.

  python3 lib/apollo_search.py mixed_people/search '{"person_titles": ["Head of AI"], "page": 1, "per_page": 50}'

Prints a trimmed JSON result: the people or organizations with the fields a raw
lead needs, plus pagination. Add --raw for the full response. Exits 2 with the
error body when the relay or Apollo refuses the call.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request

RELAY = os.environ.get("APOLLO_RELAY_URL", "http://127.0.0.1:8765")
PERSON_KEYS = ("id", "name", "first_name", "last_name", "last_name_obfuscated", "title", "linkedin_url", "country",
               "state", "city", "seniority")
ORG_KEYS = ("id", "name", "website_url", "primary_domain", "estimated_num_employees", "industry", "city", "state",
            "country", "short_description", "keywords")


def trim_org(org: dict | None) -> dict:
    out = {k: org[k] for k in ORG_KEYS if (org or {}).get(k) not in (None, "", [])}
    if isinstance(out.get("keywords"), list):
        out["keywords"] = out["keywords"][:12]
    if isinstance(out.get("short_description"), str):
        out["short_description"] = out["short_description"][:300]
    return out


def trim(resp: dict) -> dict:
    out: dict = {}
    if isinstance(resp.get("pagination"), dict):
        out["pagination"] = resp["pagination"]
    for key in ("total_entries", "error", "errors", "message"):
        if key in resp:
            out[key] = resp[key]
    people = [p for k in ("people", "contacts", "matches") for p in resp.get(k) or [] if isinstance(p, dict)]
    if people:
        out["people"] = [
            {**{k: p[k] for k in PERSON_KEYS if p.get(k) not in (None, "")},
             "organization": trim_org(p.get("organization"))}
            for p in people
        ]
    orgs = [o for k in ("organizations", "accounts") for o in resp.get(k) or [] if isinstance(o, dict)]
    if orgs:
        out["organizations"] = [trim_org(o) for o in orgs]
    return out


def call(endpoint: str, payload: dict, opener=urllib.request.urlopen) -> tuple[int, dict]:
    req = urllib.request.Request(f"{RELAY}/{endpoint.strip('/')}", data=json.dumps(payload).encode(),
                                 headers={"Content-Type": "application/json"}, method="POST")
    try:
        with opener(req, timeout=45) as resp:
            status, body = resp.status, resp.read()
    except urllib.error.HTTPError as exc:
        status, body = exc.code, exc.read()
    except OSError as exc:
        return 502, {"error": f"the relay is not reachable: {type(exc).__name__}"}
    try:
        data = json.loads(body or b"{}")
    except ValueError:
        data = {"error": body[:300].decode("utf-8", "replace")}
    return status, data if isinstance(data, dict) else {"data": data}


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("endpoint")
    p.add_argument("payload", help="JSON object")
    p.add_argument("--raw", action="store_true")
    args = p.parse_args(argv)
    try:
        payload = json.loads(args.payload)
    except ValueError:
        print('{"error": "payload is not JSON"}')
        return 2
    status, data = call(args.endpoint, payload)
    print(json.dumps(data if args.raw or status >= 400 else trim(data), ensure_ascii=False))
    return 0 if status < 400 else 2


if __name__ == "__main__":
    sys.exit(main())
