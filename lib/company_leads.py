"""Mark company leads as searched for people, from the list the crawler agent leaves.

The crawler can write lead files but not edit leads/companies/, so it lists the
companies it searched (website domain, or company name when there is none) in
one file, and this stamps `people_searched_date` on the matching records. A
name that matches no waiting company is ignored.

  python3 lib/company_leads.py stamp [--from .agent-out/companies-searched.json]
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import apify_ingest as ai  # noqa: E402
import enrichment as en  # noqa: E402


def searched_ids(path: Path) -> set[str]:
    try:
        data = json.loads(path.read_text())
    except (OSError, ValueError):
        return set()
    out = set()
    for item in data if isinstance(data, list) else []:
        if isinstance(item, str) and item.strip():
            out.add(en.domain_of(item) if "." in item and " " not in item.strip() else item.strip().lower())
    return out


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("command", choices=["stamp"])
    p.add_argument("--from", dest="src", default=".agent-out/companies-searched.json")
    args = p.parse_args(argv)
    ids = searched_ids(Path(args.src))
    n = ai.stamp_searched(ai.COMPANIES, ids, date.today().isoformat()) if ids else 0
    print(f"company-leads: {n} compan(ies) stamped as searched ({len(ids)} listed)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
