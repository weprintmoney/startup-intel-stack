"""Small, safe extracts of repo data for agents that read the web.

A web-reading agent sees only the files its workflow lists. This turns "read
the suppression list" into the one fact the agent needs, so unsubscribe
addresses stay out of its reach.

  python3 lib/agent_inputs.py competitors       # -> .agent-in/competitors.json (name + domain)
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import enrichment as en  # noqa: E402

OUT_DIR = Path(".agent-in")


def competitors(profile: dict | None = None) -> dict:
    """Competitor names and domains: the `competitors:` config block plus suppression entries with that reason."""
    domains, names = en.competitor_gate(profile)
    return {"company_names": sorted(names), "domains": sorted(domains)}


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("command", choices=["competitors"])
    p.parse_args(argv)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    comp = competitors()
    (OUT_DIR / "competitors.json").write_text(json.dumps(comp, indent=1) + "\n")
    print(f"competitors: {len(comp['company_names'])} name(s), {len(comp['domains'])} domain(s)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
