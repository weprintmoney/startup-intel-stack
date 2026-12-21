#!/usr/bin/env python3
"""Claims check: does a content draft stay inside claims-vetted.md? Fact-level, not wording-level.

  python3 lib/claims_check.py <draft.md> [...]
  python3 lib/claims_check.py --changed-since origin/main      # drafts added or changed on this branch

A model reads the draft against docs/04-marketing/content-ops/claims-vetted.md under the
instructions in agents/claims-check/CLAUDE.md. It has no tools and sees only those two
files and the draft. A rejection names the claims-vetted line it conflicts with, and this
script confirms the quoted line really is in the file (`cited`), so a made-up citation shows.

Model: `judge` in .claude-pins.json, or CLAIMS_CHECK_MODEL. Votes: CLAIMS_CHECK_VOTES
(default 3); the verdict is the majority. Needs ANTHROPIC_API_KEY; skips without it.
Exit codes: 0 all drafts pass (or nothing to check), 1 a draft failed or could not be checked.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
INSTRUCTIONS = REPO_ROOT / "agents/claims-check/CLAUDE.md"
CLAIMS = REPO_ROOT / "docs/04-marketing/content-ops/claims-vetted.md"
DRAFTS = "docs/04-marketing/content-ops/drafts/"
CATEGORIES = ["retired-claim", "dropped-condition", "needs-sign-off", "competitor-uncited", "uncleared"]

SCHEMA = {
    "type": "object",
    "properties": {
        "verdict": {"type": "string", "enum": ["pass", "fail"]},
        "conflicts": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "sentence": {"type": "string"},
                    "category": {"type": "string", "enum": CATEGORIES},
                    "section": {"type": "string"},
                    "line": {"type": "string"},
                    "reason": {"type": "string"},
                },
                "required": ["sentence", "category", "section", "line", "reason"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["verdict", "conflicts"],
    "additionalProperties": False,
}


def pinned_model() -> str:
    if os.environ.get("CLAIMS_CHECK_MODEL"):
        return os.environ["CLAIMS_CHECK_MODEL"]
    return json.loads((REPO_ROOT / ".claude-pins.json").read_text())["models"]["judge"]


def clean(text: str) -> str:
    """One line, safe to print in a job log and inside a fenced block: draft text can come from the web."""
    text = re.sub(r"\s+", " ", str(text)).strip()
    return text.replace("::", ": :").replace("`" * 3, "'" * 3)


def votes_from_env(env=os.environ) -> int:
    """An odd number of votes, at least 1, so there is always a majority."""
    try:
        n = max(1, int(env.get("CLAIMS_CHECK_VOTES", "3")))
    except ValueError:
        n = 3
    return n if n % 2 else n + 1


def norm(text: str) -> str:
    """Lowercase, straight quotes, no markdown emphasis, table pipes or code ticks, single spaces."""
    text = text.replace("‘", "'").replace("’", "'").replace("“", '"').replace("”", '"')
    text = re.sub(r"[*`_|]", " ", text).replace("\\", "")
    return re.sub(r"\s+", " ", text).strip().lower()


def is_cited(line: str, claims_text: str) -> bool:
    """The quoted line appears in claims-vetted (ignoring markdown, quotes and a trailing period)."""
    q = norm(line).strip(" .;:\"'")
    return len(q) >= 8 and q in norm(claims_text)


def not_ready(claims_text: str) -> bool:
    """The file still carries its setup note: nothing has been vetted, so there is nothing to check against."""
    return "SETUP NOTE" in claims_text


def call_model(client, model: str, system: tuple[str, str], user: str) -> dict:
    try:
        resp = client.messages.create(
            # Thinking counts against max_tokens; a cut-off reply is not valid JSON.
            model=model, max_tokens=16000,
            system=[{"type": "text", "text": system[0]},
                    {"type": "text", "text": system[1], "cache_control": {"type": "ephemeral"}}],
            # "high": at lower effort the verdict, the schema's first field, can be decided before any reasoning.
            output_config={"effort": "high", "format": {"type": "json_schema", "schema": SCHEMA}},
            messages=[{"role": "user", "content": user}],
        )
    except Exception as e:  # an API failure is reported per draft, not raised
        return {"error": str(e)[:200]}
    if resp.stop_reason in ("refusal", "max_tokens"):
        return {"error": resp.stop_reason}
    try:
        return json.loads(next(b.text for b in resp.content if b.type == "text"))
    except (StopIteration, json.JSONDecodeError) as e:
        return {"error": f"unparseable: {e}"[:200]}


class Checker:
    def __init__(self, client, model: str, votes: int = 3, instructions: Path = INSTRUCTIONS, claims: Path = CLAIMS):
        self.client, self.model, self.votes = client, model, votes
        self.claims_text = claims.read_text()
        self.system = (instructions.read_text(), f"<claims_vetted>\n{self.claims_text}\n</claims_vetted>")

    def once(self, text: str, today: str) -> dict:
        out = call_model(self.client, self.model, self.system, f"<today>{today}</today>\n<draft>\n{text}\n</draft>")
        if "error" in out:
            return out
        for c in out.get("conflicts", []):
            c["cited"] = is_cited(c.get("line", ""), self.claims_text)
        # A conflict must quote a line that is really in the file. One that does not is set aside
        # and shown, but does not count: a run left with no cited conflict is a pass.
        out["uncited"] = [c for c in out.get("conflicts", []) if not c["cited"]]
        out["conflicts"] = [c for c in out.get("conflicts", []) if c["cited"]]
        out["verdict"] = "fail" if out["conflicts"] else "pass"
        return out

    def check(self, text: str, today: str | None = None) -> dict:
        """Majority of `votes` runs. The first failing run's conflicts are kept for the report."""
        today = today or dt.date.today().isoformat()
        runs = [self.once(text, today) for _ in range(self.votes)]
        ok = [r for r in runs if "error" not in r]
        # A verdict needs a majority of the votes asked for, not of the ones that happened to answer.
        if len(ok) * 2 <= self.votes:
            failed = next(r["error"] for r in runs if "error" in r)
            return {"error": f"only {len(ok)} of {self.votes} votes answered ({failed})"}
        fails = [r for r in ok if r["verdict"] == "fail"]
        verdict = "fail" if len(fails) * 2 >= len(ok) else "pass"  # a tie is a fail
        uncited = [c for r in ok for c in r.get("uncited", [])][:5]
        return {"verdict": verdict, "conflicts": fails[0]["conflicts"] if verdict == "fail" else [],
                "uncited": uncited, "votes": [r["verdict"] for r in ok]}


def format_result(name: str, r: dict) -> str:
    if "error" in r:
        return f"ERROR {name}: {clean(r['error'])}"
    lines = [f"{'FAIL' if r['verdict'] == 'fail' else 'ok'}  {name}  (votes {'/'.join(r['votes'])})"]
    for c in r["conflicts"]:
        lines.append(f"  {c['category']}: \"{clean(c['sentence'])}\"")
        lines.append(f"     conflicts with claims-vetted § {clean(c['section'])}: \"{clean(c['line'])}\"")
        lines.append(f"     fix: {clean(c['reason'])}")
    for c in r.get("uncited", []):
        lines.append(f"  not counted (the quoted line is not in claims-vetted.md): \"{clean(c['sentence'])}\"")
    return "\n".join(lines)


def changed_drafts(since: str, root: Path = REPO_ROOT) -> list[str]:
    # --no-renames: a moved-and-edited draft shows as an add. -z with quotePath off: names arrive as written.
    out = subprocess.run(["git", "-c", "core.quotePath=false", "diff", "--name-only", "-z", "--no-renames",
                          "--diff-filter=AM", f"{since}...HEAD", "--", DRAFTS],
                         capture_output=True, text=True, cwd=root, check=True).stdout
    return [p for p in out.split("\0") if p.endswith((".md", ".mdx")) and not Path(p).name.startswith("_")]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("files", nargs="*")
    ap.add_argument("--changed-since")
    ap.add_argument("--advisory", action="store_true",
                    help="report only: plain text for a pull request body, exit 0 whatever the result")
    a = ap.parse_args(argv)
    files = list(a.files) + (changed_drafts(a.changed_since) if a.changed_since else [])
    if not files:
        print("claims-check: nothing to check.")
        return 0

    def stop(reason: str, code: int) -> int:
        print(f"Claims check did not run: {reason}" if a.advisory else f"::error::claims check did not run: {reason}")
        return 0 if a.advisory else code

    if not_ready(CLAIMS.read_text()):
        return stop(f"{CLAIMS.relative_to(REPO_ROOT)} still carries its SETUP NOTE, so no claim has been vetted. "
                    "Add vetted claims and delete the note.", 1)
    if not os.environ.get("ANTHROPIC_API_KEY"):
        if a.advisory:
            return stop("ANTHROPIC_API_KEY is not set.", 0)
        print("::warning::ANTHROPIC_API_KEY not set — the claims check did NOT run on these drafts.")
        return 0
    import anthropic

    checker = Checker(anthropic.Anthropic(max_retries=2, timeout=120), pinned_model(), votes_from_env())
    failed = 0
    for f in files:
        path = Path(f) if Path(f).is_absolute() else REPO_ROOT / f
        # The whole file goes to the model, frontmatter included: title and description are published too.
        r = checker.check(path.read_text())
        print(format_result(f, r))
        failed += "error" in r or r["verdict"] == "fail"
    return 0 if a.advisory else (1 if failed else 0)


if __name__ == "__main__":
    sys.exit(main())
