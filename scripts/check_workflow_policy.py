#!/usr/bin/env python3
"""Every agent in CI runs through .github/actions/sandboxed-agent, with no way out.

An agent reads scraped lead text and web pages. If it also holds a write token,
a provider key or an unrestricted shell, one injected sentence can push to main
or leak a key. This check fails a PR that reopens any of those doors:

  1. `claude` is run only by the sandboxed-agent action. Workflows, other
     composite actions and scripts/*.sh are all scanned (PROBES are exempt: no
     tools, no repo data).
  2. A sandboxed-agent step's Bash patterns come from an allowlist: a few
     read-only commands, or one named script under lib/ or scripts/.
  3. An agent that can reach the web, or is handed an extra key, gets no shell
     command that prints a file (they would print its own environment too).
  4. An agent that can reach the web names the files it may read (`readable`),
     so a page cannot talk it into sending out lead data it never needed.
  5. Its env carries no secret beyond the model key and the search key.
  6. Its job has a timeout.
  7. It names a `role` from .claude-pins.json (or a `model`), so the model an
     agent runs on is a reviewed choice and not whatever the CLI defaults to.

PENDING lists workflows that still call `claude` directly. Only that finding is
excused for them; a sandboxed step in a pending file is held to every rule. An
entry that no longer needs to be there fails, so the list only shrinks.

Run: python scripts/check_workflow_policy.py [repo-root]
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import yaml

ACTION = "./.github/actions/sandboxed-agent"
ACTION_DIR = "sandboxed-agent"
PROBES: set[str] = set()
# The search key has two accepted secret names (see SECRETS.md).
ALLOWED_SECRETS = {"ANTHROPIC_API_KEY", "EXA_API_KEY", "EXA_AI_API"}
# Read-only commands an agent may be given. Each prints file contents, so see FILE_PRINTERS.
SAFE_COMMANDS = {"ls", "cat", "head", "tail", "wc", "jq", "grep", "sort", "uniq", "date"}
FILE_PRINTERS = SAFE_COMMANDS - {"ls", "date"}
WEB_TOOLS = {"WebSearch", "WebFetch"}
_SCRIPT = re.compile(r"^python3 (lib|scripts)/[A-Za-z0-9_]+\.py$")
DIRECT_CALL = "calls `claude` directly; use the sandboxed-agent action"
PENDING: set[str] = {
    "aeo-monitoring.yml",
    "apify-ingest.yml",
    "dedup-review.yml",
    "enrichment.yml",
    "event-ingest.yml",
    "feedback-loop.yml",
    "org-context-profile.yml",
    "sequence-enrollment.yml",
    "stack-profile.yml",
    "weekly-crawl.yml",
}
ROLES: set[str] | None = None  # set by main() from .claude-pins.json

# `claude` as a command word, whatever flags follow. `claude --version` is not an agent run.
_CLAUDE_CALL = re.compile(r"(?:^|[\s;&|(`])claude(?=\s)(?!\s+--version\b)", re.M)
_SECRET = re.compile(r"secrets\.([A-Z0-9_]+)")
_TOOL = re.compile(r"\s*([A-Za-z_]+)(?:\((.*?)\))?\s*(?:,|$)")


def parse_tools(value: str) -> list[tuple[str, str | None]]:
    """[(tool name, pattern or None)] from an --allowedTools string."""
    return [(m.group(1), m.group(2)) for m in _TOOL.finditer(value) if m.group(1)]


def bash_problem(pattern: str | None) -> str | None:
    if pattern is None:
        return "allows bare Bash"
    command = pattern.rsplit(":", 1)[0].strip() if pattern.endswith(":*") else pattern.strip()
    if command in SAFE_COMMANDS or _SCRIPT.match(command):
        return None
    return f"allows a command outside the allowlist: Bash({pattern})"


def sandbox_problems(step: dict, job: dict) -> list[str]:
    out = []
    with_ = step.get("with") or {}
    tools = parse_tools(str(with_.get("allowed-tools", "")))
    names = {name for name, _ in tools}
    bash = [pattern for name, pattern in tools if name == "Bash"]
    out += [p for p in map(bash_problem, bash) if p]
    exposed = bool(names & WEB_TOOLS) or bool(str(with_.get("pass-env", "")).strip())
    printers = sorted({(b or "").rsplit(":", 1)[0].strip() for b in bash} & FILE_PRINTERS)
    if exposed and printers:
        out.append(f"has web tools or an extra key together with commands that print files: {', '.join(printers)}")
    if names & WEB_TOOLS and not str(with_.get("readable", "")).strip():
        out.append("has web tools but no `readable` list; name the files it needs")
    extra = sorted({s for v in (step.get("env") or {}).values() for s in _SECRET.findall(str(v))} - ALLOWED_SECRETS)
    if extra:
        out.append(f"passes secrets the agent must not hold: {', '.join(extra)}")
    if "timeout-minutes" not in job:
        out.append("job has no timeout-minutes")
    role, model = str(with_.get("role", "")).strip(), str(with_.get("model", "")).strip()
    if not role and not model:
        out.append("names no `role` (or `model`); the CLI default changes without notice")
    elif role and not model and ROLES is not None and role not in ROLES:
        out.append(f"role `{role}` is not under `models` in .claude-pins.json")
    unset = sorted(set(str(with_.get("pass-env", "")).split()) - set(step.get("env") or {}))
    if unset:
        out.append(f"pass-env names variables the step's own env does not set: {', '.join(unset)}")
    return out


def step_problems(step: dict, job: dict) -> list[str]:
    out = []
    if _CLAUDE_CALL.search(step.get("run") or ""):
        out.append(DIRECT_CALL)
    if str(step.get("uses", "")).rstrip("/") == ACTION:
        out += sandbox_problems(step, job)
    return out


def check_file(path: Path) -> list[str]:
    try:
        doc = yaml.safe_load(path.read_text()) or {}
    except yaml.YAMLError as exc:
        return [f"unparseable YAML: {exc}"]
    problems = []
    for job_name, job in (doc.get("jobs") or {}).items():
        for i, step in enumerate((job or {}).get("steps") or []):
            name = step.get("name") or step.get("uses") or f"step {i + 1}"
            problems += [f"{job_name} / {name}: {p}" for p in step_problems(step, job)]
    return problems


def other_callers(repo: Path) -> list[str]:
    """Places outside workflows that could run an agent: other composite actions and shell scripts."""
    out = []
    for path in sorted((repo / ".github/actions").glob("*/action.y*ml")):
        if path.parent.name != ACTION_DIR and _CLAUDE_CALL.search(path.read_text()):
            out.append(f"::error file={path}::{DIRECT_CALL}")
    for path in sorted((repo / "scripts").glob("**/*.sh")):
        if _CLAUDE_CALL.search(path.read_text()):
            out.append(f"::error file={path}::{DIRECT_CALL}")
    return out


def load_roles(repo: Path) -> set[str] | None:
    """Role names in .claude-pins.json, or None when the file can't be read (then only presence is checked)."""
    try:
        return set((json.loads((repo / ".claude-pins.json").read_text()).get("models") or {}))
    except (OSError, ValueError):
        return None


def main(argv: list[str]) -> int:
    global ROLES
    repo = Path(argv[1]) if len(argv) > 1 else Path(".")
    ROLES = load_roles(repo)
    errors = other_callers(repo)
    seen_pending = set()
    for path in sorted((repo / ".github/workflows").glob("*.y*ml")):
        if path.name in PROBES:
            continue
        problems = check_file(path)
        if path.name in PENDING:
            seen_pending.add(path.name)
            direct = [p for p in problems if p.endswith(DIRECT_CALL)]
            problems = [p for p in problems if not p.endswith(DIRECT_CALL)]
            if direct:
                print(f"pending  {path.name}: {len(direct)} direct call(s), not converted yet")
            else:
                errors.append(f"::error file={path}::{path.name} has no direct call left; remove it from PENDING")
        errors += [f"::error file={path}::{p}" for p in problems]
    errors += [f"::error::PENDING names a workflow that does not exist: {n}" for n in sorted(PENDING - seen_pending)]
    print("\n".join(errors) if errors else f"workflow policy: ok ({len(PENDING)} pending)")
    if errors:
        print("workflow policy: FAILED")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
