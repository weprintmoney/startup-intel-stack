"""Pick the leads the profile agent researches, so the agent only researches.

Selection used to be prose in the stack-profile and org-context-profile
prompts (read every enriched lead, skip undeliverable, already-profiled,
suppressed and competitor ones). It is a filter with a right answer, so it
runs here, and the agent starts from a short list.

  python3 lib/profile_todo.py select --kind stack         # -> .agent-in/profile-todo.json
  python3 lib/profile_todo.py select --kind org-context

Output: {"kind", "prior_dimensions": [...], "leads": [{lead_id, email, ..., company_key, evidence, reuse_fields?}]}.
`prior_dimensions` are the field keys earlier profiles used, so a run keeps the same dimension set.

Env: MAX_LEADS (default 15).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import enrichment as en  # noqa: E402
import suppression  # noqa: E402
from enrichment_redispatch import _load  # noqa: E402

ENRICHED = Path("leads/enriched")
PROFILE_DIRS = {"stack": Path("leads/stack-profiles"), "org-context": Path("leads/org-profiles")}
EVIDENCE = ("hiring_signal", "pain_points", "company_description", "product_launch_link", "announcement_link",
            "contact_location", "company_hq_location", "metro_match", "metro_evidence")
CARRY = ("email", "contact_name", "contact_title", "company_name", "website", "icp_segment")


def company_key(rec: dict) -> str:
    return en.domain_of(rec.get("website", "")) or (rec.get("company_name") or "").strip().lower()


def existing_profiles(profiles_dir: Path) -> tuple[set[str], dict[str, dict], list[str]]:
    """(emails already profiled, company name -> fields of its latest profile, field keys seen)."""
    emails: set[str] = set()
    by_company: dict[str, dict] = {}
    dims: dict[str, None] = {}
    for path in sorted(profiles_dir.glob("*.json")):
        for prof in _load(path):
            if prof.get("email"):
                emails.add(prof["email"].lower())
            fields = prof.get("fields") if isinstance(prof.get("fields"), dict) else {}
            name = (prof.get("company_name") or "").strip().lower()
            if name and fields:
                by_company[name] = fields
            dims.update(dict.fromkeys(fields))
    return emails, by_company, list(dims)


def select(enriched_dir: Path, profiles_dir: Path, cap: int, gate=None) -> tuple[list[dict], list[str]]:
    done, by_company, dims = existing_profiles(profiles_dir)
    sup_emails, sup_domains = suppression.suppressed_sets()
    gate = gate if gate is not None else en.competitor_gate()
    out: list[dict] = []
    seen: set[str] = set()
    for path in sorted(enriched_dir.glob("*.json"), reverse=True):  # newest first
        for lead in _load(path):
            email = (lead.get("email") or "").lower()
            if (
                not email
                or email in seen
                or email in done
                or lead.get("email_status") != "deliverable"
                or lead.get("suppressed")
                or email in sup_emails
                or email.split("@")[-1] in sup_domains
                or en.is_competitor(lead, gate)
            ):
                continue
            seen.add(email)
            item = {"lead_id": en.lead_id_for(lead), **{k: lead.get(k, "") for k in CARRY}}
            item["company_key"] = company_key(lead)
            item["evidence"] = {k: lead[k] for k in EVIDENCE if lead.get(k)}
            prior = by_company.get((lead.get("company_name") or "").strip().lower())
            if prior:
                item["reuse_fields"] = prior
            out.append(item)
            if len(out) >= cap:
                return out, dims
    return out, dims


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("command", choices=["select"])
    p.add_argument("--kind", choices=sorted(PROFILE_DIRS), required=True)
    p.add_argument("--out", default=".agent-in/profile-todo.json")
    args = p.parse_args(argv)
    cap = int(os.environ.get("MAX_LEADS") or 15)
    leads, dims = select(ENRICHED, PROFILE_DIRS[args.kind], cap)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps({"kind": args.kind, "prior_dimensions": dims, "leads": leads}, indent=2) + "\n")
    reused = sum(1 for t in leads if "reuse_fields" in t)
    print(f"{args.kind}-profile: {len(leads)} lead(s) to profile, {reused} reusing a profile")
    gh_out = os.environ.get("GITHUB_OUTPUT")
    if gh_out:
        with open(gh_out, "a") as fh:
            fh.write(f"count={len(leads)}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
