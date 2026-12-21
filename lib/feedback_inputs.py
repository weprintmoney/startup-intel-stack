"""Collect the human corrections on merged approval PRs for the feedback-loop agent.

The agent used to call `gh` itself, which needed a shell and a token. The
lookups are mechanical, so they happen here and the agent reads one file.

  GH_TOKEN=... REPO=owner/name LOOKBACK_DAYS=35 python3 lib/feedback_inputs.py collect
  python3 lib/feedback_inputs.py check-names <file>...   # exit 3 if a lead's name appears

Output: {"window_days", "since", "prs": [{number, title, merged_at, corrections: [{sha, author, message,
files: [{path, status, patch}]}]}]}. A correction is any commit on an `enroll/` PR not made by the bot,
limited to the draft folders under sends/. Merge commits are skipped.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

DRAFT_DIRS = ("sends/queue/", "sends/linkedin/", "sends/rejected/")
BOT_NAMES = {"gtm-agent", "github-actions[bot]"}
MAX_PATCH = 6000


def gh_json(args: list[str], runner=subprocess.run):
    out = runner(["gh", *args], capture_output=True, text=True, check=True).stdout
    return json.loads(out or "null")


def is_bot(commit: dict) -> bool:
    inner = commit.get("commit", {}).get("author", {}) or {}
    login = (commit.get("author") or {}).get("login", "")
    return inner.get("name") in BOT_NAMES or login in BOT_NAMES


def corrections_for(repo: str, number: int, fetch=gh_json) -> list[dict]:
    out = []
    for commit in fetch(["api", f"repos/{repo}/pulls/{number}/commits", "--paginate"]) or []:
        if is_bot(commit) or len(commit.get("parents") or []) > 1:  # a merge commit's diff is main's history
            continue
        detail = fetch(["api", f"repos/{repo}/commits/{commit['sha']}"]) or {}
        files = [
            {"path": f["filename"], "status": f.get("status", ""), "patch": (f.get("patch") or "")[:MAX_PATCH]}
            for f in detail.get("files") or []
            if f.get("filename", "").startswith(DRAFT_DIRS)
        ]
        if files:
            out.append({
                "sha": commit["sha"][:10],
                "author": (commit.get("commit", {}).get("author") or {}).get("name", ""),
                "message": commit.get("commit", {}).get("message", "").splitlines()[0][:200],
                "files": files,
            })
    return out


def collect(repo: str, days: int, now: datetime, fetch=gh_json) -> dict:
    since = now - timedelta(days=days)
    prs = fetch(["pr", "list", "--repo", repo, "--state", "merged", "--search", "Approve outreach batch",
                 "--json", "number,title,mergedAt,headRefName", "--limit", "50"]) or []
    out = []
    for pr in prs:
        merged = datetime.fromisoformat(pr["mergedAt"].replace("Z", "+00:00"))
        if not pr.get("headRefName", "").startswith("enroll/") or merged < since:
            continue
        out.append({"number": pr["number"], "title": pr["title"], "merged_at": pr["mergedAt"],
                    "corrections": corrections_for(repo, pr["number"], fetch)})
    return {"window_days": days, "since": since.date().isoformat(), "today": now.date().isoformat(), "prs": out}


_SUFFIX = re.compile(r"[,.]?\s+(inc|llc|ltd|corp|corporation|co|gmbh|plc)\.?$", re.I)


def _variants(name: str, floor: int) -> set[str]:
    """The name and its form without a legal suffix ("Example Labs, Inc." -> "Example Labs"). Descriptive
    words stay: stripping "Labs" or "Group" would turn ordinary words into blocked names."""
    out, cur = set(), name.strip()
    while cur:
        if len(cur) >= floor:
            out.add(cur)
        shorter = _SUFFIX.sub("", cur).strip()
        if shorter == cur:
            break
        cur = shorter
    return out


def lead_names(leads_dir: Path) -> set[str]:
    """Names that must never reach docs/: every lead's company (4+ characters, with and without its
    legal suffix) and contact (full name)."""
    names: set[str] = set()
    for f in leads_dir.rglob("*.json"):
        try:
            data = json.loads(f.read_text())
        except (OSError, ValueError):
            continue
        for rec in data if isinstance(data, list) else [data]:
            if isinstance(rec, dict):
                names |= _variants(str(rec.get("company_name") or ""), 4)
                contact = str(rec.get("contact_name") or "").strip()
                if len(contact) >= 5 and " " in contact:
                    names.add(contact)
    return names


def names_in(text: str, names: set[str]) -> list[str]:
    low = text.lower()
    return sorted(n for n in names if re.search(rf"(?<![a-z0-9]){re.escape(n.lower())}(?![a-z0-9])", low))


def added_text(patch: str) -> str:
    """What a patch adds: added lines and file paths. Context and removed lines are text the docs already hold."""
    out: list[str] = []
    in_hunk = False
    for line in patch.splitlines():
        if line.startswith("diff --git "):
            in_hunk = False
            out.append(line)
        elif line.startswith("@@"):
            in_hunk = True
        elif in_hunk and line.startswith("+"):
            out.append(line[1:])
        elif not in_hunk:  # file headers: new paths, renames
            out.append(line)
    return "\n".join(out)


def check_names(files: list[Path], leads_dir: Path = Path("leads")) -> int:
    """Files ending .patch are read as patches; anything else (the PR description) is read whole."""
    names = lead_names(leads_dir)
    hits = 0
    for f in files:
        text = f.read_text(errors="replace") if f.is_file() else ""
        if f.suffix == ".patch":
            if re.search(r"^GIT binary patch$", text, re.M):
                print(f"::error::{f.name}: binary change in a docs proposal; it cannot be checked for names")
                hits += 1
            text = added_text(text)
        found = names_in(text, names)
        hits += len(found)
        if found:  # which file and how many, never the names: this log is read more widely than the leads
            print(f"::error::{f.name}: {len(found)} lead name(s) found; named prospects do not belong in docs/")
    return 3 if hits else 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("command", choices=["collect", "check-names"])
    p.add_argument("files", nargs="*")
    p.add_argument("--out", default=".agent-in/feedback-corrections.json")
    args = p.parse_args(argv)
    if args.command == "check-names":
        return check_names([Path(f) for f in args.files])
    repo = os.environ.get("REPO") or os.environ.get("GITHUB_REPOSITORY", "")
    if not repo:
        print("::error::REPO is not set")
        return 1
    data = collect(repo, int(os.environ.get("LOOKBACK_DAYS") or 35), datetime.now(timezone.utc))
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(data, indent=1) + "\n")
    n = sum(len(pr["corrections"]) for pr in data["prs"])
    print(f"feedback-inputs: {len(data['prs'])} merged approval PR(s) since {data['since']}, {n} correction commit(s)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
