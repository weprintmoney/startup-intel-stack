"""Pick who the enrollment agent drafts for, so the agent only drafts.

The agent used to read every lead, call the CRM and check suppression itself,
which needed a general shell and the CRM key. Those are lookups with a right
answer, so they run here; the agent gets a short list and writes copy.

  python3 lib/enrollment_todo.py enroll     # -> .agent-in/enroll-todo.json

Output: {"today", "profile_agent", "leads": [{lead_id, contact_id, outreach_channel, lead, profile?}]}.

Env: MAX_LEADS (default 15), SKIP_CRM_GATE (true = gate on the critic's PASS verdict
instead of the CRM's `sequence_status: pending`), plus whatever lib/crm.py needs.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import config  # noqa: E402
import crm  # noqa: E402
import enrichment as en  # noqa: E402
import eu_router  # noqa: E402
import suppression  # noqa: E402
from enrichment_redispatch import _load  # noqa: E402

ENRICHED = Path("leads/enriched")
CRITIC = Path("leads/critic")
PROFILE_DIRS = {"stack": Path("leads/stack-profiles"), "org-context": Path("leads/org-profiles")}
QUEUE = Path("sends/queue")
LINKEDIN = Path("sends/linkedin")
OUT_DIR = Path(".agent-in")


def drafted(dirs: list[Path]) -> tuple[set[str], set[str]]:
    """(recipient emails, lead ids) across the draft folders."""
    emails: set[str] = set()
    ids: set[str] = set()
    for d in dirs:
        for f in sorted(d.glob("*.json")) if d.exists() else []:
            try:
                rec = json.loads(f.read_text())
            except (OSError, ValueError):
                continue
            if not isinstance(rec, dict):
                continue
            to = (rec.get("original_to") or rec.get("to") or "").lower()
            if to:
                emails.add(to)
            if rec.get("lead_id"):
                ids.add(rec["lead_id"])
    return emails, ids


def latest_verdicts(critic_dir: Path) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for f in sorted(critic_dir.glob("*.json")):
        for v in _load(f):
            email = (v.get("lead_email") or "").lower()
            if email:
                out[email] = v
    return out


def profile_by_email(profiles_dir: Path) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for f in sorted(profiles_dir.glob("*.json")):
        for p in _load(f):
            if p.get("email"):
                out[p["email"].lower()] = p
    return out


def _safe_contact(email: str, lookup) -> dict | None:
    try:
        return lookup(email)
    except Exception as exc:  # one lookup failing must not end the batch
        print(f"::warning::CRM lookup failed for one lead ({type(exc).__name__}); treated as not in the CRM")
        return None


def _local_skip(lead: dict, *, done: tuple[set[str], set[str]], verdicts: dict | None) -> str | None:
    """Why this lead is not drafted for, judged from files alone; None if it is still eligible."""
    email = (lead.get("email") or "").lower()
    if not email:
        return "no email"
    if lead.get("suppressed") or suppression.check(email):
        return "suppressed"
    if email in done[0] or en.lead_id_for(lead) in done[1]:
        return "already drafted"
    if verdicts is not None and (verdicts.get(email) or {}).get("decision") != "PASS":
        return "no PASS verdict"
    return None


def select_enroll(*, cap: int, skip_gate: bool, profiles_dir: Path, lookup=None) -> tuple[list[dict], dict[str, int]]:
    lookup = lookup or crm.get_contact
    done = drafted([QUEUE, LINKEDIN])
    verdicts = latest_verdicts(CRITIC) if skip_gate else None
    profiles = profile_by_email(profiles_dir)
    todo: list[dict] = []
    skipped: dict[str, int] = {}
    seen: set[str] = set()
    for lead in (lead for path in sorted(ENRICHED.glob("*.json")) for lead in _load(path)):
        if len(todo) >= cap:
            break
        email = (lead.get("email") or "").lower()
        if email and email in seen:
            continue
        reason = _local_skip(lead, done=done, verdicts=verdicts)
        contact = None
        if reason is None:
            seen.add(email)
            contact = _safe_contact(email, lookup)
            if not skip_gate and (contact or {}).get("sequence_status") != "pending":
                reason = "not pending in CRM"
        if reason:
            skipped[reason] = skipped.get(reason, 0) + 1
            continue
        eu = lead.get("eu_flagged") or eu_router.is_eu(str(lead.get("country_code") or ""))
        item = {
            "lead_id": en.lead_id_for(lead),
            "contact_id": str((contact or {}).get("id") or ""),
            # Either EU signal wins over the CRM's value, which is set from country_code alone.
            "outreach_channel": "linkedin_only" if eu else (contact or {}).get("outreach_channel") or "email",
            "lead": lead,
        }
        if email in profiles:
            item["profile"] = profiles[email]
        todo.append(item)
    return todo, skipped


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("command", choices=["enroll"])
    p.add_argument("--out", default=str(OUT_DIR / "enroll-todo.json"))
    args = p.parse_args(argv)
    cap = int(os.environ.get("MAX_LEADS") or 15)
    try:
        kind = str(config.get("icp.profile_agent", "stack") or "stack")
    except FileNotFoundError:
        kind = "stack"
    todo, skipped = select_enroll(
        cap=cap,
        skip_gate=os.environ.get("SKIP_CRM_GATE") == "true",
        profiles_dir=PROFILE_DIRS.get(kind, PROFILE_DIRS["stack"]),
    )
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    today = datetime.now(timezone.utc).date().isoformat()
    out.write_text(json.dumps({"today": today, "profile_agent": kind, "leads": todo}, indent=2) + "\n")
    print(f"enroll: {len(todo)} lead(s) to draft for; skipped {skipped or 'none'}")
    gh_out = os.environ.get("GITHUB_OUTPUT")
    if gh_out:
        with open(gh_out, "a") as fh:
            fh.write(f"count={len(todo)}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
