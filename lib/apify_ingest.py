"""Apify ingest: everything except the judgment calls.

The apify-ingest agent used to hold the Apify token and a general shell: it
built actor inputs, ran actors, mapped fields, deduplicated and wrote files.
All of that has a right answer, so it runs here. The agent is handed the
mapped candidates and decides only what needs judgment: is this title a buyer,
is this company a fit, which ICP segment, and one sentence of rationale.

  python3 lib/apify_ingest.py fetch    # run actors, map + dedup -> .agent-in/apify/<source-id>.json
  python3 lib/apify_ingest.py apply    # apply .agent-out/apify-decisions.json -> leads/raw/, leads/companies/,
                                       # event-candidates.md; stamp searched companies; resolve LinkedIn company URLs

Env (fetch): APIFY_API_KEY, SOURCE_IDS, MAX_ITEMS, DRY_RUN.
Env (apply): EXA_API_KEY and/or APOLLO_API_KEY, both optional, for LinkedIn company URLs.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import apify  # noqa: E402
import config  # noqa: E402
import enrichment as en  # noqa: E402
from enrichment_redispatch import _lead_key, _load  # noqa: E402

IN_DIR = Path(".agent-in/apify")
DECISIONS = Path(".agent-out/apify-decisions.json")
RAW = Path("leads/raw")
COMPANIES = Path("leads/companies")
EVENTS_DOC = Path("docs/01-market-intelligence/event-candidates.md")
CONTACT_DIRS = ("leads/raw", "leads/deduped", "leads/pre-filtered", "leads/enriched")
CRM_LOCAL = Path("leads/crm-local/contacts.jsonl")
CAP_KEYS = ("maxItems", "maxResults", "maxItemsPerSearch")
MAX_COMPANIES_PER_RUN = 25
MAX_URL_LOOKUPS = 30
SOURCE_LABEL = {"linkedin_people_search": "apify:linkedin", "linkedin_company_employees": "apify:linkedin",
                "google_maps": "apify:google_maps", "job_postings": "apify:job_postings", "meetup": "apify:meetup"}
US_STATES = set("AL AK AZ AR CA CO CT DE FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ NM NY NC "
                "ND OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY DC".split())
AMBIGUOUS_EU = {"DE", "MT"}  # Delaware or Germany, Montana or Malta


def _s(v) -> str:
    return "" if v is None else str(v).strip()


def _first(item: dict, *keys: str) -> str:
    """First non-empty value among dotted keys ("currentPositions.0.title")."""
    for key in keys:
        node = item
        for part in key.split("."):
            if isinstance(node, list) and part.isdigit():
                node = node[int(part)] if int(part) < len(node) else None
            elif isinstance(node, dict):
                node = node.get(part)
            else:
                node = None
        if isinstance(node, (str, int, float)) and _s(node):
            return _s(node)
    return ""


# --- config -> actor input -------------------------------------------------


def selected_sources(profile: dict, source_ids: str) -> list[dict]:
    wanted = {s.strip() for s in source_ids.split(",") if s.strip()}
    out = []
    for src in (profile.get("apify_sources") or {}).get("sources") or []:
        if isinstance(src, dict) and src.get("enabled") and (not wanted or src.get("id") in wanted):
            out.append(src)
    return out


def metro_strings(profile: dict) -> tuple[list[str], list[str]]:
    """(LinkedIn location strings, bare cities) from icp.locations. Never built from `metro`, a display label."""
    linkedin, cities = [], []
    for loc in (profile.get("icp") or {}).get("locations") or []:
        city, region = _s(loc.get("city")), _s(loc.get("region"))
        if city:
            if region:
                linkedin.append(f"{city}, {region} Metropolitan Area")
            linkedin.append(city)
            cities.append(city)
    return linkedin, cities


def companies_awaiting_people(companies_dir: Path) -> list[dict]:
    out = []
    for f in sorted(companies_dir.glob("*.json")):
        for rec in _load(f):
            if rec.get("linkedin_company_url") and not rec.get("people_searched_date"):
                out.append(rec)
    return out[:MAX_COMPANIES_PER_RUN]


def build_input(src: dict, profile: dict, companies_dir: Path = COMPANIES) -> tuple[dict, list[dict]]:
    """(actor input, companies this run searches). Empty lists are filled from the ICP; set values are kept."""
    run_input = json.loads(json.dumps(src.get("input") or {}))
    titles = list((profile.get("icp") or {}).get("buyer_titles") or [])
    linkedin_locs, cities = metro_strings(profile)
    searched: list[dict] = []

    def fill(key: str, value: list) -> None:
        if key in run_input and not run_input[key]:
            run_input[key] = value

    if src.get("kind") == "linkedin_people_search":
        fill("currentJobTitles", titles)
        fill("locations", linkedin_locs)
    elif src.get("kind") == "linkedin_company_employees":
        if not run_input.get("companies"):
            searched = companies_awaiting_people(companies_dir)
            run_input["companies"] = [c["linkedin_company_url"] for c in searched]
        fill("jobTitles", titles)
        fill("locations", cities)
    return run_input, searched


def effective_cap(src: dict, run_input: dict, profile: dict, override: str) -> int:
    if override.strip().isdigit():
        return int(override)
    if src.get("max_total_items"):
        return int(src["max_total_items"])
    for key in CAP_KEYS:
        if run_input.get(key):
            return int(run_input[key])
    return int((profile.get("apify_sources") or {}).get("max_items_per_source") or 150)


# --- mapping ---------------------------------------------------------------


def normalize_linkedin(url: str) -> str:
    m = re.search(r"linkedin\.com/in/([^/?#\s]+)", url or "", re.I)
    return f"https://www.linkedin.com/in/{m.group(1).lower()}" if m else ""


def _location(item: dict) -> str:
    loc = item.get("location")
    if isinstance(loc, str) and loc.strip():
        return loc.strip()
    if isinstance(loc, dict):
        text = _first(loc, "linkedinText", "parsed.text")
        if text:
            return text
    return _s(item.get("locationName")) or ", ".join(x for x in (_s(item.get("city")), _s(item.get("state"))) if x)


def country_code(location: str) -> str:
    low = location.lower()
    if not low:
        return "UNKNOWN"
    last = low.split(",")[-1].strip()
    if "united states" in low:
        return "US"
    if ambiguous_eu(location):
        return "UNKNOWN"
    if last.upper() in US_STATES:
        return "US"
    return en.COUNTRY_CODES.get(last, "UNKNOWN")


def ambiguous_eu(location: str) -> bool:
    """"Munich, DE" or "Dover, DE": a trailing code that is both a US state and an EU country."""
    low = location.lower()
    return "united states" not in low and low.split(",")[-1].strip().upper() in AMBIGUOUS_EU


def metro_match(text: str, profile: dict) -> bool:
    low = (text or "").lower()
    for loc in (profile.get("icp") or {}).get("locations") or []:
        for name in [loc.get("city"), *(loc.get("aliases") or [])]:
            if _s(name) and _s(name).lower() in low:
                return True
    return False


def _headline_split(headline: str) -> tuple[str, str]:
    for sep in (" at ", " @ ", " | "):
        if sep in headline:
            title, _, rest = headline.partition(sep)
            return title.strip(), rest.strip() if sep != " | " else ""
    return headline.strip(), ""


def _size_midpoint(text: str) -> int:
    nums = [int(n.replace(",", "")) for n in re.findall(r"\d[\d,]*", text or "")]
    return sum(nums[:2]) // len(nums[:2]) if nums else 0


def map_contact(item: dict, src: dict, run_id: str, profile: dict) -> dict | None:
    """One actor item -> raw lead, or None when it has no name or no LinkedIn URL (never invented)."""
    pos = "currentPositions.0", "currentPosition.0"
    headline_title, headline_company = _headline_split(_first(item, "headline", "summary"))
    name = " ".join(x for x in (_s(item.get("firstName")), _s(item.get("lastName"))) if x) or _first(
        item, "fullName", "name")
    url = normalize_linkedin(_first(item, "linkedinUrl", "url", "profileUrl"))
    if not name or not url:
        return None
    location = _location(item)
    rec = {
        "company_name": _first(item, *(f"{p}.companyName" for p in pos), "company") or headline_company,
        "website": en.domain_of(_first(item, *(f"{p}.companyWebsite" for p in pos))),
        "employee_count": _size_midpoint(_first(item, *(f"{p}.companySize" for p in pos))),
        "industry": _first(item, "industry", *(f"{p}.companyIndustry" for p in pos)),
        "contact_name": name,
        "contact_title": _first(item, *(f"{p}.title" for p in pos), "position") or headline_title,
        "linkedin_url": url,
        "icp_segment": "",
        "icp_rationale": "",
        "country_code": country_code(location),
        "source": SOURCE_LABEL.get(src.get("kind"), "apify"),
        "source_actor": _s(src.get("actor")),
        "source_run_id": run_id,
        "source_id": url.rsplit("/", 1)[-1],
    }
    if location:
        rec["contact_location"] = location
    if ambiguous_eu(location):  # could be an EU contact: route to LinkedIn only rather than guess
        rec["eu_flagged"] = True
    if (profile.get("icp") or {}).get("locations"):
        rec["metro_match"] = "contact" if metro_match(location, profile) else "unknown"
        rec["metro_evidence"] = "apify:location"
    return rec


def _iso_date(text: str) -> str:
    m = re.match(r"\d{4}-\d{2}-\d{2}", _s(text))
    return m.group(0) if m else ""


def map_company(item: dict, src: dict, run_id: str, profile: dict, today: str) -> dict | None:
    maps = src.get("kind") == "google_maps"
    name = _first(item, "title") if maps else _first(item, "company")
    if not name:
        return None
    if maps:
        city, region, address = _s(item.get("city")), _s(item.get("state")), _s(item.get("address"))
        cc = _s(item.get("countryCode")).upper()
        source_id = _first(item, "placeId", "url")
        website = en.domain_of(_s(item.get("website")))
    else:
        parts = [p.strip() for p in _s(item.get("location")).split(",")]
        city, region, address = parts[0] if parts else "", parts[1] if len(parts) > 1 else "", ""
        cc = _s((src.get("input") or {}).get("country")).upper()
        source_id = _first(item, "id", "url")
        website = en.domain_of(_first(item, "companyInfo.companyUrl"))
    rec = {
        "company_name": name,
        "website": website,
        "address": address,
        "city": city,
        "region": region,
        "country_code": cc if re.fullmatch(r"[A-Z]{2}", cc) else "UNKNOWN",
        "category": _s(item.get("categoryName")) if maps else "",
        "employee_count_hint": 0,
        "signal": _s(src.get("signal")),
        "evidence_url": _s(item.get("url")),
        "source": SOURCE_LABEL.get(src.get("kind"), "apify"),
        "source_actor": _s(src.get("actor")),
        "source_run_id": run_id,
        "source_id": source_id or name.lower(),
        "discovered_date": today,
    }
    if not maps:
        if _iso_date(item.get("postedAt")):
            rec["signal_date"] = _iso_date(item.get("postedAt"))
        if _s(item.get("positionName")):
            rec["posting_title"] = _s(item.get("positionName"))
    if (profile.get("icp") or {}).get("locations"):
        rec["metro_match"] = "company_hq" if metro_match(f"{city} {address}", profile) else "unknown"
    return {k: v for k, v in rec.items() if v != "" or k in ("website", "signal")}


def map_event(item: dict, src: dict, run_id: str, today: str) -> tuple[dict | None, dict | None]:
    """(event row, organizer lead candidate). Past and undated events are dropped."""
    when = _iso_date(_first(item, "date", "dateTime", "startDate", "eventDate"))
    if not when or when < today:
        return None, None
    url = _first(item, "eventUrl", "url")
    row = {
        "event": _first(item, "eventName", "title", "name"),
        "date": when,
        "organizer": _first(item, "organizerName", "groupName"),
        "url": url,
        "venue": _first(item, "venue", "venueName", "city", "location"),
        "source": _s(src.get("id")),
    }
    organizer = None
    profile_url = normalize_linkedin(_s(item.get("organizerProfileUrl")))
    if _s(item.get("organizerName")) and profile_url:
        organizer = {
            "company_name": _first(item, "groupName"), "website": "", "employee_count": 0, "industry": "",
            "contact_name": _s(item.get("organizerName")), "contact_title": "Organizer", "linkedin_url": profile_url,
            "icp_segment": "", "icp_rationale": "", "country_code": "UNKNOWN", "source": "apify:meetup",
            "source_actor": _s(src.get("actor")), "source_run_id": run_id, "source_id": profile_url.rsplit("/", 1)[-1],
            "signal": "hr_event_organizer", "evidence_url": url,
        }
    return (row if row["event"] else None), organizer


# --- dedup -----------------------------------------------------------------


def known_contacts(root: Path = Path(".")) -> tuple[set[str], set[tuple[str, str]]]:
    urls: set[str] = set()
    keys: set[tuple[str, str]] = set()
    records = [r for d in CONTACT_DIRS for f in sorted((root / d).glob("*.json")) for r in _load(f)]
    crm_local = root / CRM_LOCAL
    if crm_local.exists():
        for line in crm_local.read_text().splitlines():
            try:
                rec = json.loads(line)
            except ValueError:
                continue
            if isinstance(rec, dict):
                records.append(rec)
    for rec in records:
        if not isinstance(rec, dict):
            continue
        url = normalize_linkedin(_s(rec.get("linkedin_url")))
        if url:
            urls.add(url)
        if _s(rec.get("contact_name")):
            keys.add(_lead_key(rec))
    return urls, keys


def company_id(rec: dict) -> str:
    return en.domain_of(_s(rec.get("website"))) or _s(rec.get("company_name")).lower() or _s(rec.get("source_id"))


def known_companies(companies_dir: Path) -> set[str]:
    return {company_id(r) for f in sorted(companies_dir.glob("*.json")) for r in _load(f) if isinstance(r, dict)}


# --- fetch -----------------------------------------------------------------


def _admit_contact(rec: dict | None, seen: dict, dropped: dict, contacts: list) -> None:
    if rec is None:
        dropped["unmapped"] += 1
    elif en.is_competitor(rec, seen["gate"]):
        dropped["competitor"] += 1
    elif rec["linkedin_url"] in seen["urls"] or (rec["company_name"] and _lead_key(rec) in seen["keys"]):
        dropped["duplicate"] += 1
    else:
        seen["urls"].add(rec["linkedin_url"])
        seen["keys"].add(_lead_key(rec))
        contacts.append(rec)


def _admit_company(rec: dict | None, seen: dict, dropped: dict, companies: list) -> None:
    if rec is None:
        dropped["unmapped"] += 1
    elif en.is_competitor(rec, seen["gate"]):
        dropped["competitor"] += 1
    elif company_id(rec) in seen["companies"]:
        dropped["duplicate"] += 1
    else:
        seen["companies"].add(company_id(rec))
        companies.append(rec)


def candidates_for(src: dict, items: list, run_id: str, profile: dict, today: str, seen: dict) -> dict:
    """Map, drop competitors and duplicates, and number what is left for the agent."""
    dropped = {"unmapped": 0, "duplicate": 0, "competitor": 0}
    contacts: list[dict] = []
    companies: list[dict] = []
    events: list[dict] = []
    emit = src.get("emit")
    for item in items:
        if not isinstance(item, dict):
            dropped["unmapped"] += 1
        elif emit == "contact":
            _admit_contact(map_contact(item, src, run_id, profile), seen, dropped, contacts)
        elif emit == "company":
            _admit_company(map_company(item, src, run_id, profile, today), seen, dropped, companies)
        elif emit == "event":
            row, organizer = map_event(item, src, run_id, today)
            if row:
                events.append(row)
            if organizer:
                _admit_contact(organizer, seen, dropped, contacts)
    typed = [("contact", c) for c in contacts] + [("company", c) for c in companies]
    numbered = [{"ref": n, "type": kind, "record": rec} for n, (kind, rec) in enumerate(typed)]
    return {"dropped": dropped, "candidates": numbered, "events": events}


def _carry_company_signal(out: dict, searched: list[dict]) -> None:
    """A person found through a company search inherits that company's signal and evidence."""
    by_name = {_s(c.get("company_name")).lower(): c for c in searched}
    for cand in out["candidates"]:
        company = by_name.get(_s(cand["record"].get("company_name")).lower())
        if cand["type"] == "contact" and company:
            for k in ("signal", "evidence_url"):
                if company.get(k):
                    cand["record"][k] = company[k]


def cmd_fetch(profile: dict, today: str, runner=apify.run_and_fetch) -> int:
    dry = os.environ.get("DRY_RUN") == "true"
    sources = selected_sources(profile, os.environ.get("SOURCE_IDS", ""))
    print(f"sources: {[s.get('id') for s in sources]}")
    urls, keys = known_contacts()
    seen = {"urls": urls, "keys": keys, "companies": known_companies(COMPANIES), "gate": en.competitor_gate(profile)}
    IN_DIR.mkdir(parents=True, exist_ok=True)
    summary = []
    for src in sources:
        sid = _s(src.get("id"))
        if not re.fullmatch(r"[a-z0-9][a-z0-9-]*", sid):
            summary.append({"source_id": sid, "status": "refused: id must be lowercase letters, digits and dashes"})
            continue
        run_input, searched = build_input(src, profile)
        bad = apify.forbidden_input_keys(run_input)
        row = {"source_id": sid, "kind": src.get("kind"), "emit": src.get("emit"), "actor": src.get("actor")}
        if bad:
            row["status"] = "refused: input carries a session credential"
        elif src.get("kind") == "linkedin_company_employees" and not run_input.get("companies"):
            row["status"] = "skipped: no company with a linkedin_company_url is awaiting a people search"
        else:
            cap = effective_cap(src, run_input, profile, os.environ.get("MAX_ITEMS", ""))
            row["cap"] = cap
            if dry:
                print(json.dumps({"dry_run": sid, "actor": src.get("actor"), "cap": cap, "input": run_input}, indent=1))
                row["status"] = "dry run"
            else:
                try:
                    result = runner(_s(src.get("actor")), run_input, max_items=cap)
                except apify.ApifyError as exc:
                    row["status"] = f"error: {exc}"
                else:
                    out = candidates_for(src, result["items"], result["run_id"], profile, today, seen)
                    _carry_company_signal(out, searched)
                    row.update(status="ok", run_id=result["run_id"], items=len(result["items"]),
                               dropped=out["dropped"], candidates=len(out["candidates"]), events=len(out["events"]))
                    searched_ids = [company_id(c) for c in searched]
                    (IN_DIR / f"{sid}.json").write_text(json.dumps({**row, "searched_companies": searched_ids,
                                                                    **out}, indent=1, ensure_ascii=False) + "\n")
        summary.append(row)
        print(json.dumps(row))
    (IN_DIR / "summary.json").write_text(json.dumps(summary, indent=1) + "\n")
    total = sum(r.get("candidates", 0) for r in summary)
    gh_out = os.environ.get("GITHUB_OUTPUT")
    if gh_out:
        with open(gh_out, "a") as fh:
            fh.write(f"candidates={total}\n")
    print(f"fetch: {len(sources)} source(s), {total} candidate(s) for the agent")
    return 0


# --- apply -----------------------------------------------------------------


def read_decisions(path: Path) -> dict[tuple[str, int], dict] | None:
    """Kept candidates by (source id, ref), or None when the agent left no usable file."""
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError) as exc:
        print(f"::warning::no usable decisions file ({type(exc).__name__}); no lead or company is written")
        return None
    if not isinstance(data, list):
        return None
    out = {}
    for d in data:
        if isinstance(d, dict) and isinstance(d.get("ref"), int) and d.get("keep") is True:
            out[(_s(d.get("source_id")), d["ref"])] = d
    return out


def kept_records(source: dict, decisions: dict, verticals: list[str]) -> tuple[list[dict], list[dict]]:
    """(contacts, companies) the agent kept. One contact per company: the best-ranked title wins."""
    sid = source["source_id"]
    best: dict[str, tuple[int, dict]] = {}
    companies = []
    for cand in source.get("candidates") or []:
        decision = decisions.get((sid, cand.get("ref")))
        if not decision:
            continue
        rec = dict(cand["record"])
        if cand["type"] == "company":
            companies.append(rec)
            continue
        segment = _s(decision.get("icp_segment"))
        rec["icp_segment"] = segment if segment in verticals else ""
        rec["icp_rationale"] = _s(decision.get("icp_rationale"))[:300]
        rank = decision.get("title_rank") if isinstance(decision.get("title_rank"), int) else 10_000
        key = _s(rec.get("company_name")).lower() or rec["linkedin_url"]
        if key not in best or rank < best[key][0]:
            best[key] = (rank, rec)
    return [rec for _, rec in best.values()], companies


def _append(path: Path, records: list[dict]) -> None:
    if not records:  # no file when a source yields nothing: absence is the signal
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps((_load(path) if path.exists() else []) + records, indent=2, ensure_ascii=False) + "\n")


def stamp_searched(companies_dir: Path, ids: set[str], today: str) -> int:
    n = 0
    for f in sorted(companies_dir.glob("*.json")):
        records, changed = _load(f), False
        for rec in records:
            if company_id(rec) in ids and not rec.get("people_searched_date"):
                rec["people_searched_date"] = today
                changed, n = True, n + 1
        if changed:
            f.write_text(json.dumps(records, indent=2, ensure_ascii=False) + "\n")
    return n


def write_events(rows: list[dict], path: Path, today: str) -> None:
    def cell(text: str) -> str:
        return _s(text).replace("|", "/").replace("\n", " ")[:160]

    lines = [
        "---", 'title: "Event candidates"',
        'description: "Upcoming events found by the Apify ingest; the conference tracker reads this table."',
        'owner: ""', 'status: "draft"', f'last_reviewed: "{today}"', "---", "", "# Event candidates", "",
        "| Event | Date | Organizer | URL | Venue/City | Source |", "|---|---|---|---|---|---|",
    ]
    for r in sorted(rows, key=lambda r: r["date"]):
        cells = (cell(r[k]) for k in ("event", "date", "organizer", "url", "venue", "source"))
        lines.append("| " + " | ".join(cells) + " |")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n")


def _exa_company_url(name: str, city: str, api_key: str) -> str:
    from exa_py import Exa  # optional dependency

    results = Exa(api_key=api_key).search(f"{name} {city}".strip(), num_results=3, include_domains=["linkedin.com"])
    for r in results.results:
        if "linkedin.com/company/" in (r.url or "") and name.lower() in (r.title or "").lower():
            return r.url.split("?")[0].rstrip("/")
    return ""


def _apollo_company_url(name: str, api_key: str) -> str:
    import requests

    resp = requests.post("https://api.apollo.io/api/v1/mixed_companies/search", timeout=30,
                         headers={"X-Api-Key": api_key}, json={"q_organization_name": name})
    orgs = (resp.json() if resp.ok else {}).get("organizations") or []
    hit = orgs[0] if orgs else {}
    return _s(hit.get("linkedin_url")) if name.lower() in _s(hit.get("name")).lower() else ""


def resolve_company_urls(companies_dir: Path, lookup, limit: int = MAX_URL_LOOKUPS) -> int:
    """Fill linkedin_company_url on companies still waiting for a people search. `lookup(record) -> url`."""
    tried = found = 0
    for f in sorted(companies_dir.glob("*.json"), reverse=True):
        records, changed = _load(f), False
        for rec in records:
            if tried >= limit or rec.get("linkedin_company_url") or rec.get("people_searched_date"):
                continue
            tried += 1
            try:
                url = lookup(rec)
            except Exception as exc:  # a lookup is optional; one failing must not lose the run's records
                print(f"::warning::LinkedIn company lookup failed ({type(exc).__name__}); left unresolved")
                url = ""
            if url:
                rec["linkedin_company_url"] = url
                changed, found = True, found + 1
        if changed:
            f.write_text(json.dumps(records, indent=2, ensure_ascii=False) + "\n")
    print(f"linkedin company urls: {found} resolved of {tried} tried")
    return found


def _url_lookup():
    exa_key, apollo_key = os.environ.get("EXA_API_KEY", ""), os.environ.get("APOLLO_API_KEY", "")
    if exa_key:
        return lambda rec: _exa_company_url(_s(rec.get("company_name")), _s(rec.get("city")), exa_key)
    if apollo_key:
        return lambda rec: _apollo_company_url(_s(rec.get("company_name")), apollo_key)
    return None


def cmd_apply(profile: dict, today: str) -> int:
    decided = read_decisions(DECISIONS)
    decisions = decided or {}
    verticals = [_s(v) for v in (profile.get("icp") or {}).get("verticals") or []]
    events: list[dict] = []
    searched: set[str] = set()
    had_events_source = False
    for f in sorted(IN_DIR.glob("*.json")):
        if f.name == "summary.json":
            continue
        source = json.loads(f.read_text())
        contacts, companies = kept_records(source, decisions, verticals)
        sid = source["source_id"]
        _append(RAW / f"{today}-apify-{sid}.json", contacts)
        _append(COMPANIES / f"{today}-apify-{sid}.json", companies)
        events += source.get("events") or []
        had_events_source = had_events_source or source.get("emit") == "event"
        # Stamp when the people found were decided on, or when there was nobody to decide on.
        # Candidates without decisions were not kept, so those companies are searched again.
        if decided is not None or not source.get("candidates"):
            searched.update(source.get("searched_companies") or [])
        print(f"{sid}: {len(source.get('candidates') or [])} candidate(s) -> {len(contacts)} lead(s), "
              f"{len(companies)} compan(ies), {len(source.get('events') or [])} event(s)")
    if had_events_source:
        write_events(events, EVENTS_DOC, today)
    if searched:
        print(f"stamped {stamp_searched(COMPANIES, searched, today)} searched compan(ies)")
    lookup = _url_lookup()
    if lookup:
        resolve_company_urls(COMPANIES, lookup)
    else:
        print("::notice::no EXA_API_KEY or APOLLO_API_KEY: LinkedIn company URLs are left unresolved")
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("command", choices=["fetch", "apply"])
    args = p.parse_args(argv)
    profile = config.load()
    today = date.today().isoformat()
    return cmd_fetch(profile, today) if args.command == "fetch" else cmd_apply(profile, today)


if __name__ == "__main__":
    sys.exit(main())
