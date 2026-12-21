"""Local relay that lets the crawler agent search Apollo without holding the key.

The workflow starts this as the runner user, with APOLLO_API_KEY in its
environment. The agent (a different Unix user, no key) calls it through
lib/apollo_search.py. The relay adds the key, forwards only search endpoints
and a capped number of person matches, and stops after a fixed number of calls so a confused or steered
agent cannot burn the credit balance.

  APOLLO_API_KEY=... python3 lib/apollo_proxy.py [--port 8765] [--max-calls 80]
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer

APOLLO_BASE = "https://api.apollo.io/api/v1/"
# Searches are counted per call. bulk_match spends a credit per person, so it has its own budget,
# counted per person, and can never reveal personal emails or phone numbers.
MATCH = "people/bulk_match"
ALLOWED = ("mixed_people/search", "mixed_people/api_search", "mixed_companies/search", MATCH)
MAX_BODY = 64 * 1024


def forward(endpoint: str, payload: dict, api_key: str, opener=urllib.request.urlopen) -> tuple[int, bytes]:
    req = urllib.request.Request(
        APOLLO_BASE + endpoint,
        data=json.dumps(payload).encode(),
        headers={"X-Api-Key": api_key, "Content-Type": "application/json", "Cache-Control": "no-cache"},
        method="POST",
    )
    try:
        with opener(req, timeout=30) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()
    except OSError as exc:
        return 502, json.dumps({"error": f"relay could not reach Apollo: {type(exc).__name__}"}).encode()


class Relay:
    def __init__(self, api_key: str, max_calls: int, opener=urllib.request.urlopen, max_matches: int = 200):
        self.api_key, self.max_calls, self.calls, self.opener = api_key, max_calls, 0, opener
        self.max_matches, self.matches = max_matches, 0

    def handle(self, path: str, body: bytes) -> tuple[int, bytes]:
        endpoint = path.strip("/")
        if endpoint not in ALLOWED:
            return 403, json.dumps({"error": f"endpoint not allowed; use one of {list(ALLOWED)}"}).encode()
        if self.calls >= self.max_calls:
            return 429, json.dumps({"error": f"call budget for this run is spent ({self.max_calls})"}).encode()
        try:
            payload = json.loads(body or b"{}")
        except ValueError:
            return 400, b'{"error": "body is not JSON"}'
        if not isinstance(payload, dict):
            return 400, b'{"error": "body must be a JSON object"}'
        payload.pop("api_key", None)
        if endpoint == MATCH:
            details = payload.get("details")
            n = len(details) if isinstance(details, list) else 0
            if not n or self.matches + n > self.max_matches:
                left = self.max_matches - self.matches
                return 429, json.dumps({"error": f"bulk_match needs a `details` list; {left} match(es) left"}).encode()
            self.matches += n
            payload["reveal_personal_emails"] = False
            payload["reveal_phone_number"] = False
        self.calls += 1
        return forward(endpoint, payload, self.api_key, self.opener)


def make_handler(relay: Relay):
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):  # noqa: N802 (http.server API)
            try:
                length = max(0, min(int(self.headers.get("Content-Length") or 0), MAX_BODY))
            except ValueError:
                length = 0
            status, out = relay.handle(self.path, self.rfile.read(length))
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(out)))
            self.end_headers()
            self.wfile.write(out)

        def log_message(self, fmt, *args):  # one line per call, no payloads
            print(f"apollo-relay: {self.path} -> {args[1] if len(args) > 1 else ''} (call {relay.calls})", flush=True)

    return Handler


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--port", type=int, default=8765)
    p.add_argument("--max-calls", type=int, default=80)
    p.add_argument("--max-matches", type=int, default=200)
    args = p.parse_args(argv)
    key = os.environ.get("APOLLO_API_KEY", "")
    if not key:
        print("::error::APOLLO_API_KEY is not set")
        return 1
    relay = Relay(key, args.max_calls, max_matches=args.max_matches)
    HTTPServer(("127.0.0.1", args.port), make_handler(relay)).serve_forever()
    return 0


if __name__ == "__main__":
    sys.exit(main())
