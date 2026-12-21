"""Lead enrichment: the deterministic half of enrichment.yml.

Email lookup used to run inside the enrichment agent's session, so the agent
held the provider keys while it read web pages. The lookups run here instead,
in a step the agent never shares. The agent only does what needs judgment
(company context, signal research, a local-office check) and writes its
findings to one file; `merge` validates them and copies only the research
fields onto the lead records.

Subcommands:

  lookup   select up to CAP pre-filtered leads not yet enriched, apply the
           competitor gate, find an email (Prospeo, then Apollo, then Hunter:
           whichever keys are set), apply the suppression check, and append
           the records to leads/enriched/<today>.json. Writes the research
           to-do list. With no provider key at all, records are written as
           not_found and leads with a LinkedIn URL still go to research.
  retry    Hunter-only lookup for records with email_status not_found
           (never re-spends Prospeo or Apollo credits).
  todo     write the research to-do list without any lookup (signal refresh).
  merge    validate the agent's research file and apply it to the records.

Env: PROSPEO_API_KEY, APOLLO_API_KEY, HUNTER_API_KEY (all optional), ENRICH_CAP (default 40).
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from datetime import date
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent))
import config  # noqa: E402
import suppression  # noqa: E402
from enrichment_redispatch import SIGNALS, _lead_key, _load  # noqa: E402

ENRICHED = Path("leads/enriched")
PRE_FILTERED = Path("leads/pre-filtered")
PROSPEO_ENRICH = "https://api.prospeo.io/enrich-person"
APOLLO_MATCH = "https://api.apollo.io/api/v1/people/match"
HUNTER_FINDER = "https://api.hunter.io/v2/email-finder"
HUNTER_VERIFIER = "https://api.hunter.io/v2/email-verifier"
# Hunter sits behind Cloudflare, which 403s default Python user agents.
BROWSER_UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_0) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/126.0 Safari/537.36"
)
HUNTER_MIN_SCORE = 70
STOP_STATUSES = {401, 402, 403, 429}
PROSPEO_STOP_CODES = {"INSUFFICIENT_CREDITS", "INVALID_API_KEY"}
ORDER = ("prospeo", "apollo", "hunter")
NO_PROVIDER = "no_provider"

# Providers return a country name; downstream routing (eu_router) needs ISO codes.
# EU/EEA/UK are complete so EU contacts are never missed; unknown names stay blank.
COUNTRY_CODES = {
    "austria": "AT", "belgium": "BE", "bulgaria": "BG", "croatia": "HR", "cyprus": "CY",
    "czech republic": "CZ", "czechia": "CZ", "denmark": "DK", "estonia": "EE", "finland": "FI",
    "france": "FR", "germany": "DE", "greece": "GR", "hungary": "HU", "ireland": "IE", "italy": "IT",
    "latvia": "LV", "lithuania": "LT", "luxembourg": "LU", "malta": "MT", "netherlands": "NL",
    "the netherlands": "NL", "poland": "PL", "portugal": "PT", "romania": "RO", "slovakia": "SK",
    "slovenia": "SI", "spain": "ES", "sweden": "SE", "norway": "NO", "iceland": "IS",
    "liechtenstein": "LI", "united kingdom": "GB", "uk": "GB", "england": "GB", "scotland": "GB",
    "wales": "GB", "northern ireland": "GB", "united states": "US", "united states of america": "US",
    "usa": "US", "canada": "CA", "switzerland": "CH", "israel": "IL", "india": "IN", "australia": "AU",
    "singapore": "SG", "japan": "JP", "brazil": "BR", "mexico": "MX",
}

DATE_FIELDS = {"event_date", "funding_date", "product_launch_date"}
LINK_FIELDS = {"announcement_link", "product_launch_link"}
RFP_VALUES = {"active_rfp", "evaluating", "none"}
TODO_FIELDS = ("email", "contact_name", "contact_title", "company_name", "website", "linkedin_url",
               "company_description", "country_code", "contact_location", "company_hq_location", "metro_match")
_DATE_SHAPE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def _is_date(text: str) -> bool:
    """A real calendar date, as the schema's `format: date` demands ("2026-10-00" is not one)."""
    if not _DATE_SHAPE.match(text):
        return False
    try:
        date.fromisoformat(text)
    except ValueError:
        return False
    return True
_URL = re.compile(r"^https?://\S+$")


class ProviderStop(RuntimeError):
    """A provider error that is not about one lead (quota, auth, block page, network)."""


# --- selection -----------------------------------------------------------


def domain_of(website: str) -> str:
    d = re.sub(r"^[a-z]+://", "", (website or "").strip().lower())
    d = d.split("/")[0].split("?")[0]
    return d[4:] if d.startswith("www.") else d


def lead_key(rec: dict) -> str:
    return "|".join(_lead_key(rec))


def lead_id_for(rec: dict) -> str:
    """Stable id used in profile records and queue filenames: a slug of company + contact."""
    text = f"{rec.get('company_name', '')} {rec.get('contact_name', '')}".lower()
    return re.sub(r"[^a-z0-9]+", "-", text).strip("-")


def _profile() -> dict:
    try:
        return config.load()
    except (FileNotFoundError, OSError, ValueError):
        return {}


def competitor_gate(profile: dict | None = None) -> tuple[set[str], set[str]]:
    """(domains, company names): the `competitors:` config block plus suppression entries with reason competitor."""
    domains, names = set(), set()
    for comp in (profile if profile is not None else _profile()).get("competitors") or []:
        if isinstance(comp, dict):
            if comp.get("domain"):
                domains.add(domain_of(str(comp["domain"])))
            if comp.get("name"):
                names.add(str(comp["name"]).strip().lower())
        elif isinstance(comp, str) and comp.strip():
            names.add(comp.strip().lower())
    for rec in suppression._load_records():
        if rec.get("reason") == "competitor" and rec.get("domain"):
            domains.add(str(rec["domain"]).strip().lower())
    return domains, names


def is_competitor(lead: dict, gate: tuple[set[str], set[str]]) -> bool:
    domains, names = gate
    dom = domain_of(lead.get("website", ""))
    return bool(dom and dom in domains) or (lead.get("company_name") or "").strip().lower() in names


def select_batch(pre_dir: Path, enriched_dir: Path, cap: int, gate) -> tuple[list[dict], int]:
    """Oldest pre-filtered file first; leads (contact_name + company_name) not yet enriched.

    Competitors are skipped before any API call and don't count toward the cap,
    so a run of competitor leads at the head of the queue can't stall the batch.
    Returns (batch, competitors skipped).
    """
    done = {_lead_key(r) for f in enriched_dir.glob("*.json") for r in _load(f)}
    batch: list[dict] = []
    skipped = 0
    for path in sorted(pre_dir.glob("*.json")):
        if path.stem.endswith("-rejects"):
            continue
        for lead in _load(path):
            key = _lead_key(lead)
            if key in done:
                continue
            done.add(key)
            if is_competitor(lead, gate):
                print("Skipped one lead: competitor (config or suppression match)")
                skipped += 1
                continue
            batch.append(lead)
            if len(batch) >= cap:
                return batch, skipped
    return batch, skipped


# --- providers -----------------------------------------------------------


def _provider_call(name: str, method, url: str, **kw) -> tuple[int, dict]:
    """One provider request -> (status, JSON body). Network errors, account-wide statuses and
    non-JSON bodies raise ProviderStop; any other 4xx is returned for the caller to read."""
    try:
        resp = method(url, timeout=30, **kw)
    except OSError as exc:  # requests' exceptions (timeouts, connection errors) all subclass OSError
        raise ProviderStop(f"{name} request failed: {exc.__class__.__name__}") from exc
    if resp.status_code in STOP_STATUSES or resp.status_code >= 500:
        raise ProviderStop(f"{name} HTTP {resp.status_code}")
    try:
        body = resp.json()
    except ValueError as exc:
        # A block page must never read as "not found".
        raise ProviderStop(f"{name} returned non-JSON (HTTP {resp.status_code})") from exc
    return resp.status_code, body if isinstance(body, dict) else {}


def _ok(name: str, status: int, body: dict) -> dict:
    if status >= 400:
        print(f"{name} HTTP {status} for one lead; recorded as a miss")
        return {}
    return body


def _place(obj: dict | None) -> str:
    return ", ".join(str(obj[k]) for k in ("city", "state", "country") if (obj or {}).get(k))


def name_matches(wanted: str, got: str) -> bool:
    """Same person, loosely: same last name and the same first initial. Guards against a
    provider answering a name+company query with someone else at that company."""
    a, b = (re.findall(r"[a-z]+", s.lower()) for s in (wanted or "", got or ""))
    return bool(a and b) and a[-1] == b[-1] and a[0][0] == b[0][0]


def prospeo_email(lead: dict, api_key: str) -> dict:
    parts = (lead.get("contact_name") or "").split()
    if lead.get("linkedin_url"):
        data = {"linkedin_url": lead["linkedin_url"]}
    elif len(parts) >= 2 and lead.get("website"):
        data = {"first_name": parts[0], "last_name": parts[-1], "company_website": lead["website"]}
    else:
        return {}
    status, body = _provider_call("Prospeo", requests.post, PROSPEO_ENRICH,
                                  headers={"X-KEY": api_key, "Content-Type": "application/json"},
                                  json={"data": data, "only_verified_email": True})
    if body.get("error"):
        if body.get("error_code") in PROSPEO_STOP_CODES:
            raise ProviderStop(f"Prospeo {body['error_code']}")
        return {}  # NO_MATCH and per-lead input errors: a miss, no credit charged
    person = _ok("Prospeo", status, body).get("person") or {}
    email = person.get("email") or {}
    if not email.get("email") or email.get("status") != "VERIFIED":
        return {}
    out = {"email": email["email"], "email_verified": True, "email_status": "deliverable", "email_source": "prospeo"}
    if email.get("email_mx_provider"):
        out["email_provider"] = email["email_mx_provider"]
    company = body.get("company") or {}
    if company.get("website"):
        out["_website"] = company["website"]
    return out


def apollo_email(lead: dict, api_key: str) -> dict:
    """Apollo person match. Returns fields to set, possibly without an email."""
    body = {
        "name": lead.get("contact_name", ""),
        "organization_name": lead.get("company_name", ""),
        "domain": lead.get("website", ""),
        "reveal_personal_emails": False,
    }
    if lead.get("linkedin_url"):
        body["linkedin_url"] = lead["linkedin_url"]
    status, resp = _provider_call("Apollo", requests.post, APOLLO_MATCH, headers={"X-Api-Key": api_key}, json=body)
    person = _ok("Apollo", status, resp).get("person")
    if not person or not name_matches(lead.get("contact_name", ""), person.get("name", "")):
        return {}
    out = {
        "apollo_id": person.get("id") or "",
        "_linkedin": person.get("linkedin_url") or "",
        "_country": COUNTRY_CODES.get((person.get("country") or "").strip().lower(), ""),
        "_contact_location": _place(person),
        "_company_hq_location": _place(person.get("organization")),
    }
    if person.get("email"):
        verified = person.get("email_status") == "verified"
        out.update(
            email=person["email"],
            email_verified=verified,
            email_status="deliverable" if verified else "risky",
            email_source="apollo",
        )
    return {k: v for k, v in out.items() if v != ""}


def _hunter_get(url: str, params: dict) -> dict:
    status, body = _provider_call("Hunter", requests.get, url, params=params, headers={"User-Agent": BROWSER_UA})
    return _ok("Hunter", status, body).get("data") or {}


def hunter_email(lead: dict, api_key: str) -> dict:
    dom = domain_of(lead.get("website", ""))
    parts = (lead.get("contact_name") or "").split()
    if not dom or len(parts) < 2:
        return {}
    found = _hunter_get(
        HUNTER_FINDER, {"domain": dom, "first_name": parts[0], "last_name": parts[-1], "api_key": api_key}
    )
    # The finder reports `score`, not `confidence`.
    if not found.get("email") or (found.get("score") or 0) < HUNTER_MIN_SCORE:
        return {}
    result = _hunter_get(HUNTER_VERIFIER, {"email": found["email"], "api_key": api_key}).get("result")
    status = result if result in ("deliverable", "undeliverable", "risky") else "risky"
    return {
        "email": found["email"],
        "email_verified": status == "deliverable",
        "email_status": status,
        "email_source": "hunter",
        "email_confidence_score": found.get("score"),
    }


FINDERS = {"prospeo": prospeo_email, "apollo": apollo_email, "hunter": hunter_email}


class Providers:
    """The configured email finders, in order. One that fails account-wide (quota, auth, block)
    is switched off for the rest of the run; the others carry on."""

    def __init__(self, keys: dict[str, str], pause: float = 0.4):
        self.keys = {k: v for k, v in keys.items() if v}
        self.off: dict[str, str] = {}
        self.pause = pause

    def active(self) -> list[str]:
        return [n for n in ORDER if n in self.keys and n not in self.off]

    def find(self, lead: dict) -> dict:
        """Fields for this lead. Raises ProviderStop when no configured provider is left to ask."""
        out: dict = {}
        for name in self.active():
            try:
                found = FINDERS[name](lead, self.keys[name])
            except ProviderStop as exc:
                self.off[name] = str(exc)
                print(f"::warning::{exc}; {name} is off for the rest of this run")
                continue
            for k, v in found.items():
                out.setdefault(k, v)
            if self.pause:
                time.sleep(self.pause)
            if out.get("email"):
                break
        if not out.get("email") and self.keys and not self.active():
            raise ProviderStop("; ".join(self.off.values()))
        return out


# --- record building -----------------------------------------------------


def build_record(lead: dict, found: dict, today: str, *, looked_up: bool = True) -> dict:
    rec = dict(lead)
    side = {k: found.pop(k) for k in list(found) if k.startswith("_")}
    rec.update(found)
    for field, key in (("country_code", "_country"), ("linkedin_url", "_linkedin"), ("website", "_website"),
                       ("contact_location", "_contact_location"), ("company_hq_location", "_company_hq_location")):
        if not rec.get(field) and side.get(key):  # never overwrite what the raw lead already had
            rec[field] = side[key]
    rec.setdefault("email", "")
    rec.setdefault("email_verified", False)
    rec.setdefault("email_status", "not_found")
    if not looked_up:
        rec["email_lookup"] = NO_PROVIDER
    rec["enrichment_date"] = today
    if rec["email"] and suppression.check(rec["email"]):
        rec["suppressed"] = True
    return rec


def needs_research(rec: dict) -> bool:
    reachable = rec.get("email_status") == "deliverable" or (
        rec.get("email_lookup") == NO_PROVIDER and bool(rec.get("linkedin_url"))
    )
    return (
        reachable
        and not rec.get("suppressed")
        and "signals_checked" not in rec
        and not any(k in rec for k in SIGNALS)
    )


def append_records(path: Path, records: list[dict]) -> None:
    existing = _load(path) if path.exists() else []
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(existing + records, indent=2) + "\n")


def write_todo(todo_path: Path, records: list[dict], cap: int) -> int:
    """One entry per lead (contact + company), so duplicates are researched once."""
    seen: dict[str, dict] = {}
    for r in records:
        key = lead_key(r)
        if key not in seen and len(seen) < cap:
            seen[key] = {"lead_key": key, **{k: r[k] for k in TODO_FIELDS if r.get(k) not in (None, "")}}
    todo_path.parent.mkdir(parents=True, exist_ok=True)
    todo_path.write_text(json.dumps(list(seen.values()), indent=2) + "\n")
    return len(seen)


# --- subcommands ---------------------------------------------------------


def research_pool() -> list[dict]:
    """Reachable, unsuppressed, unresearched records, newest file first."""
    emails, domains = suppression.suppressed_sets()
    pool = []
    for path in sorted(ENRICHED.glob("*.json"), reverse=True):
        for rec in _load(path):
            email = (rec.get("email") or "").lower()
            if needs_research(rec) and email not in emails and email.split("@")[-1] not in domains:
                pool.append(rec)
    return pool


def cmd_lookup(args, providers: Providers, today: str) -> int:
    batch, skipped = select_batch(PRE_FILTERED, ENRICHED, args.cap, competitor_gate())
    path = ENRICHED / f"{today}.json"
    written, stop = 0, ""
    status: dict[str, int] = {}
    if not providers.keys:
        print("::warning::no email-finder key is set (PROSPEO_API_KEY, APOLLO_API_KEY, HUNTER_API_KEY): "
              "leads are written as not_found; those with a LinkedIn URL still go to research")
    for lead in batch:
        try:
            found = providers.find(lead) if providers.keys else {}
        except ProviderStop as exc:
            stop = str(exc)
            break
        rec = build_record(lead, found, today, looked_up=bool(providers.keys))
        append_records(path, [rec])  # saved per lead, so a later failure keeps paid lookups
        written += 1
        status[rec["email_status"]] = status.get(rec["email_status"], 0) + 1
    # Today's new leads come first (newest file first), then any earlier lead a past run left unresearched.
    n = write_todo(Path(args.todo), research_pool(), args.cap)
    print(f"lookup: {written} written {status}, {skipped} competitor-skipped, {n} to research")
    if stop:
        print(f"STOPPED EARLY: {stop}. Records looked up so far are kept; the next run continues.")
    return 0


def needs_retry(rec: dict) -> bool:
    return rec.get("email_status") == "not_found" and "email_retry_date" not in rec


def _retry_one(rec: dict, api_key: str, today: str) -> bool:
    """Hunter retry for one not_found record. Returns True when recovered as deliverable."""
    found = hunter_email(rec, api_key)
    rec["email_retry_date"] = today  # tried once; the next retry run moves on to other records
    if not found:
        return False
    rec.update(found)
    rec.pop("email_lookup", None)
    if suppression.check(rec["email"]):
        rec["suppressed"] = True
    return found["email_status"] == "deliverable"


def cmd_retry(args, keys: dict, today: str) -> int:
    if not keys.get("hunter"):
        print("::notice::HUNTER_API_KEY not set; nothing can be retried")
        return 0
    retried = recovered = 0
    stop = ""
    for path in sorted(ENRICHED.glob("*.json")):
        records, changed = _load(path), False
        for rec in records:
            if stop or retried >= args.cap or not needs_retry(rec):
                continue
            try:
                recovered += _retry_one(rec, keys["hunter"], today)
            except ProviderStop as exc:
                stop = str(exc)
                continue
            retried, changed = retried + 1, True
        if changed:
            path.write_text(json.dumps(records, indent=2) + "\n")
    print(f"retry: {retried} retried, {recovered} recovered as deliverable")
    if stop:
        print(f"STOPPED EARLY: {stop}")
    return 0


def cmd_todo(args) -> int:
    n = write_todo(Path(args.todo), research_pool(), args.cap)
    print(f"todo: {n} lead(s) to research")
    return 0


# --- merge ---------------------------------------------------------------


def _clean_item(item, need: tuple[str, ...]) -> dict | None:
    if not isinstance(item, dict) or any(not isinstance(item.get(k), str) or not item[k] for k in need):
        return None
    if "date" in need and not _is_date(item["date"]):
        return None
    for k in ("source", "link"):
        if k in need and not _URL.match(item[k]):
            return None
    return {k: item[k] for k in need}


def _clean_scalars(entry: dict) -> dict:
    out: dict = {}
    for k in DATE_FIELDS:
        if isinstance(entry.get(k), str) and _is_date(entry[k]):
            out[k] = entry[k]
    for k in LINK_FIELDS:
        if isinstance(entry.get(k), str) and _URL.match(entry[k]):
            out[k] = entry[k]
    if isinstance(entry.get("funding_round"), str) and entry["funding_round"].strip():
        out["funding_round"] = entry["funding_round"].strip()
    if entry.get("rfp_status") in RFP_VALUES:
        out["rfp_status"] = entry["rfp_status"]
    return out


def _clean_metro(entry: dict, rec: dict) -> dict:
    """The one-search local-office check. A match the lead already has is never downgraded."""
    if rec.get("metro_match") in ("contact", "company_hq", "local_office"):
        return {}
    evidence = entry.get("metro_evidence")
    if entry.get("metro_match") == "local_office" and isinstance(evidence, str) and _URL.match(evidence):
        return {"metro_match": "local_office", "metro_evidence": evidence}
    if entry.get("metro_match") == "none":
        return {"metro_match": "none"}
    return {}


def clean_research(entry: dict, rec: dict, metros: bool = False) -> dict:
    """Keep only research fields that carry the evidence the critic requires."""
    out = _clean_scalars(entry)
    raw_pains = entry.get("pain_points")
    raw_pains = raw_pains if isinstance(raw_pains, list) else []
    pains = [p for p in (_clean_item(i, ("quote", "source", "date")) for i in raw_pains) if p]
    if pains:
        out["pain_points"] = pains
    hiring = _clean_item(entry.get("hiring_signal"), ("role", "link", "date"))
    if hiring:
        out["hiring_signal"] = hiring
    desc = entry.get("company_description")
    if isinstance(desc, str) and desc.strip() and len((rec.get("company_description") or "").split()) < 20:
        out["company_description"] = desc.strip()
    cc = entry.get("country_code")
    if isinstance(cc, str) and re.fullmatch(r"[A-Z]{2}", cc) and not rec.get("country_code"):
        out["country_code"] = cc
    hq = entry.get("company_hq_location")
    if isinstance(hq, str) and hq.strip() and not rec.get("company_hq_location"):
        out["company_hq_location"] = hq.strip()[:120]
    if metros:
        out.update(_clean_metro(entry, rec))
    return out


def _read_research(path: Path) -> list:
    """The agent's file, or [] when it is missing or malformed: lookups already paid for must still publish."""
    if not path.exists():
        print("merge: no research file; nothing applied")
        return []
    try:
        data = json.loads(path.read_text())
    except ValueError as exc:
        print(f"::warning::merge: research file is not valid JSON ({exc}); nothing applied")
        return []
    return data if isinstance(data, list) else []


def cmd_merge(args, today: str) -> int:
    todo_path = Path(args.todo)
    todo = {t["lead_key"] for t in json.loads(todo_path.read_text())} if todo_path.exists() else set()
    research = _read_research(Path(args.research))
    by_key = {str(e.get("lead_key", "")).lower(): e for e in research if isinstance(e, dict)}
    unknown = set(by_key) - todo
    if unknown:
        print(f"ignored {len(unknown)} research entr(ies) for leads not on the to-do list")
    metros = bool((_profile().get("icp") or {}).get("locations"))
    applied = 0
    for path in sorted(ENRICHED.glob("*.json")):
        records, changed = _load(path), False
        for rec in records:
            key = lead_key(rec)
            if key in todo and key in by_key and needs_research(rec):
                rec.update(clean_research(by_key[key], rec, metros))
                rec["signals_checked"] = today
                changed, applied = True, applied + 1
        if changed:
            path.write_text(json.dumps(records, indent=2) + "\n")
    missing = len(todo - set(by_key))
    print(f"merge: research applied to {applied} record(s); {missing} to-do lead(s) had no research entry")
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("command", choices=["lookup", "retry", "todo", "merge"])
    p.add_argument("--todo", default=".agent-in/research-todo.json")
    p.add_argument("--research", default=".agent-out/research.json")
    p.add_argument("--cap", type=int, default=int(os.environ.get("ENRICH_CAP", "40")))
    args = p.parse_args(argv)
    today = date.today().isoformat()
    keys = {name: os.environ.get(f"{name.upper()}_API_KEY", "") for name in ORDER}
    if args.command == "lookup":
        return cmd_lookup(args, Providers(keys), today)
    if args.command == "retry":
        return cmd_retry(args, keys, today)
    if args.command == "todo":
        return cmd_todo(args)
    return cmd_merge(args, today)


if __name__ == "__main__":
    sys.exit(main())
