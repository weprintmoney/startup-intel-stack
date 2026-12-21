#!/usr/bin/env python3
"""Publish what a sandboxed agent left in its outbox: a pull request, issues or a comment.

Agents run without a shell, git or a token (.github/actions/sandboxed-agent). They write
files; the workflow step that holds the token runs this script. Nothing an agent writes
is executed: titles and labels are treated as text, labels are checked against the list
the workflow allows, and only the paths the workflow names are committed.

  agent_outbox.py pr --branch B --add PATH [--add PATH ...]
        [--title-file .agent-out/pr-title.txt] [--body-file .agent-out/pr-body.md]
        [--labels-file .agent-out/pr-labels.txt] [--allowed-labels a,b] [--label fixed]
        [--default-title T] [--title-prefix P] [--body-suffix TEXT] [--commit-message M]
  agent_outbox.py push --add PATH [--add PATH ...] --commit-message M      # onto the current branch, no PR
  agent_outbox.py issues --dir .agent-out/issues --label L [--max N]
  agent_outbox.py comment --issue N [--body-file .agent-out/issue-comment.md]

`pr` and `push` do nothing, and exit 0, when none of the named paths changed. Each
command writes `opened=true|false` (and `url=`) to $GITHUB_OUTPUT when it is set.

Commits carry the provenance trailers from docs/06-operational/agent-provenance.md,
built from the run's own environment (workflow, run URL, checkout SHA) plus
--instructions and --model when the workflow passes them.

An issue file is plain text: the title on the first line, a blank line, then the body.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

TITLE_MAX = 200
BODY_MAX = 60000


def run(cmd: list[str], cwd: str | None = None, check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, cwd=cwd, check=check, capture_output=True, text=True)


def one_line(text: str, fallback: str = "") -> str:
    """First non-empty line, control characters dropped, capped. Never empty unless the fallback is."""
    for line in text.splitlines():
        line = re.sub(r"[\x00-\x1f\x7f]", " ", line).strip().lstrip("#").strip()
        if line:
            return line[:TITLE_MAX]
    return fallback[:TITLE_MAX]


def read(path: str | None) -> str:
    p = Path(path) if path else None
    return p.read_text(errors="replace") if p and p.is_file() else ""


def pick_labels(text: str, allowed: set[str]) -> list[str]:
    """Labels the agent asked for that the workflow allows, in the order asked, once each."""
    out: list[str] = []
    for line in text.splitlines():
        label = line.strip().lstrip("-* ").strip()
        if label in allowed and label not in out:
            out.append(label)
    return out


def parse_issue(text: str) -> tuple[str, str]:
    title = one_line(text)
    lines = text.splitlines()
    first = next((i for i, raw in enumerate(lines) if raw.strip()), len(lines))
    body = "\n".join(lines[first + 1:]).strip()
    return title, body[:BODY_MAX]


def emit(**kv: str) -> None:
    out = os.environ.get("GITHUB_OUTPUT")
    for k, v in kv.items():
        print(f"{k}={v}")
        if out:
            with open(out, "a") as fh:
                fh.write(f"{k}={v}\n")


def named_files(paths: list[str], root: Path) -> list[str]:
    """Every file under the named paths (each may be a glob or a directory), relative to root."""
    out: set[str] = set()
    for p in paths:
        for m in root.glob(p):
            out.update(str(f.relative_to(root)) for f in ([m] if m.is_file() else m.rglob("*")) if f.is_file())
    return sorted(out)


def stage(paths: list[str], cwd: str | None, runner=run) -> bool:
    """Stage the named paths (each may be a glob). True when something is staged."""
    root = Path(cwd or ".")
    existing = sorted({str(m.relative_to(root)) for p in paths for m in root.glob(p)})
    if existing:
        runner(["git", "add", "-A", "--", *existing], cwd=cwd)
    return runner(["git", "diff", "--staged", "--quiet"], cwd=cwd, check=False).returncode != 0


def identity(cwd: str | None, runner=run) -> None:
    if runner(["git", "config", "user.name"], cwd=cwd, check=False).stdout.strip():
        return  # agent-provenance (or the job) already set it
    runner(["git", "config", "user.name", "gtm-agent"], cwd=cwd)
    runner(["git", "config", "user.email", "agent@users.noreply.github.com"], cwd=cwd)


def pinned_cli(path: str = ".claude-pins.json") -> str:
    try:
        return str(json.loads(Path(path).read_text()).get("cli") or "")
    except (OSError, ValueError):
        return ""


def trailers(a: argparse.Namespace, env=os.environ) -> str:
    """Provenance trailer block for a commit made by this run."""
    stem = Path(env.get("GITHUB_WORKFLOW_REF", "").split("@")[0]).stem or "ci"
    lines = [f"Agent: {stem}"]
    if getattr(a, "model", None):
        lines.append(f"Agent-Model: {a.model}")
    cli = pinned_cli()
    if cli:
        lines.append(f"Agent-Harness: claude-code@{cli} (github-actions)")
    if getattr(a, "instructions", None):
        sha = env.get("GITHUB_SHA", "")[:7]
        lines.append(f"Agent-Instructions: {a.instructions}" + (f"@{sha}" if sha else ""))
    if env.get("GITHUB_RUN_ID") and env.get("GITHUB_REPOSITORY"):
        server = env.get("GITHUB_SERVER_URL", "https://github.com")
        lines.append(f"Agent-Run: {server}/{env['GITHUB_REPOSITORY']}/actions/runs/{env['GITHUB_RUN_ID']}")
    event = env.get("GITHUB_EVENT_NAME", "")
    actor = env.get("GITHUB_ACTOR", "")
    lines.append("Triggered-By: " + ("cron" if event == "schedule" or not actor else f"@{actor} ({event})"))
    return "\n".join(lines)


def message(a: argparse.Namespace, subject: str) -> str:
    return f"{subject}\n\n{trailers(a)}"


def switch_to_branch(a: argparse.Namespace, cwd: str | None, runner=run) -> str:
    """Check out the PR branch with this run's files in place. Returns the open PR's URL, or ''."""
    existing = runner(["gh", "pr", "list", "--head", a.branch, "--state", "open", "--json", "url", "--jq", ".[0].url"],
                      cwd=cwd, check=False).stdout.strip()
    if existing:
        # The open PR may hold a reviewer's commits. Add this run's files to its branch; never replace it.
        with tempfile.TemporaryDirectory() as keep:
            root = Path(cwd or ".")
            files = named_files(a.add, root)
            for f in files:
                (Path(keep) / f).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(root / f, Path(keep) / f)
            runner(["git", "fetch", "-q", "origin", a.branch], cwd=cwd)
            runner(["git", "checkout", "-q", "-f", "-B", a.branch, "FETCH_HEAD"], cwd=cwd)
            for f in files:
                (root / f).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(Path(keep) / f, root / f)
    else:
        runner(["git", "checkout", "-q", "-B", a.branch], cwd=cwd)
    return existing


def cmd_pr(a: argparse.Namespace, runner=run) -> int:
    cwd = a.repo_dir
    title = one_line(read(a.title_file), a.default_title or "")
    if title and a.title_prefix and not title.lower().startswith(a.title_prefix.lower()):
        title = f"{a.title_prefix} {title}"[:TITLE_MAX]
    if not title:
        print("::error::no PR title: the agent wrote none and the workflow gave no default")
        return 1
    identity(cwd, runner)
    existing = switch_to_branch(a, cwd, runner)
    if not stage(a.add, cwd, runner):
        print("outbox: none of the named paths changed; no PR")
        emit(opened="false")
        return 0
    runner(["git", "commit", "-q", "-m", message(a, a.commit_message or title)], cwd=cwd)
    # With no open PR, a leftover branch of the same name (a closed PR, an earlier failed run) is replaced.
    runner(["git", "push", "-q", "-u", "origin", a.branch] + ([] if existing else ["-f"]), cwd=cwd)
    if existing:
        print(f"outbox: updated the open PR {existing}")
        emit(opened="true", url=existing, title=title, labels="")
        return 0
    body = read(a.body_file)[:BODY_MAX] or "Opened by a scheduled agent. No description was written."
    if a.body_suffix:
        body = f"{body}\n\n{a.body_suffix}"
    allowed = set(filter(None, (a.allowed_labels or "").split(",")))
    labels = list(a.label or []) + pick_labels(read(a.labels_file), allowed)
    cmd = ["gh", "pr", "create", "--head", a.branch, "--base", a.base, "--title", title, "--body", body]
    if a.repo:
        cmd += ["--repo", a.repo]
    url = runner(cmd, cwd=cwd).stdout.strip().splitlines()[-1]
    applied = []
    for label in labels:  # a label that does not exist yet must not cost the PR
        if runner(["gh", "pr", "edit", url, "--add-label", label], cwd=cwd, check=False).returncode == 0:
            applied.append(label)
        else:
            print(f"::warning::could not add label {label!r} to {url}")
    labels = applied
    emit(opened="true", url=url, title=title, labels=",".join(labels))
    return 0


def cmd_push(a: argparse.Namespace, runner=run) -> int:
    identity(a.repo_dir, runner)
    if not stage(a.add, a.repo_dir, runner):
        print("outbox: none of the named paths changed; nothing to push")
        emit(pushed="false")
        return 0
    runner(["git", "commit", "-q", "-m", message(a, a.commit_message)], cwd=a.repo_dir)
    # Other workflows push to the same branch; rebase and retry rather than lose the run's output.
    ref = os.environ.get("GITHUB_REF_NAME") or "HEAD"
    for attempt in range(1, 6):
        if runner(["git", "push", "-q", "origin", f"HEAD:{ref}"], cwd=a.repo_dir, check=False).returncode == 0:
            emit(pushed="true")
            return 0
        print(f"outbox: push rejected (attempt {attempt}/5); rebasing")
        if runner(["git", "pull", "-q", "--rebase", "origin", ref], cwd=a.repo_dir, check=False).returncode != 0:
            # A conflicted rebase leaves HEAD on the upstream tip; pushing that would "succeed" with nothing.
            runner(["git", "rebase", "--abort"], cwd=a.repo_dir, check=False)
            print("::error::the run's commit conflicts with a newer commit on the branch; nothing was pushed")
            return 1
        time.sleep(attempt * 2)
    print("::error::could not push after 5 attempts")
    return 1


def cmd_issues(a: argparse.Namespace, runner=run) -> int:
    files = sorted(Path(a.dir).glob("*.md")) if Path(a.dir).is_dir() else []
    open_titles = set()
    if files:
        listed = runner(["gh", "issue", "list", "--label", a.label[0], "--state", "open", "--limit", "200",
                         "--json", "title", "--jq", ".[].title"]).stdout
        open_titles = {t.strip().lower() for t in listed.splitlines()}
    filed = 0
    for f in files:
        if filed >= a.max:
            print(f"outbox: cap of {a.max} issues reached; {f.name} and later files are left")
            break
        title, body = parse_issue(f.read_text(errors="replace"))
        if not title or not body:
            print(f"outbox: {f.name} has no title or no body; skipped")
            continue
        if title.lower() in open_titles:
            print(f"outbox: an open issue already has this title; skipped {f.name}")
            continue
        cmd = ["gh", "issue", "create", "--title", title, "--body", body]
        for label in a.label:
            cmd += ["--label", label]
        print(runner(cmd).stdout.strip())
        open_titles.add(title.lower())
        filed += 1
    emit(filed=str(filed))
    return 0


def cmd_comment(a: argparse.Namespace, runner=run) -> int:
    body = read(a.body_file).strip()[:BODY_MAX]
    if not body:
        emit(commented="false")
        return 0
    runner(["gh", "issue", "comment", str(a.issue), "--body", body])
    emit(commented="true")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="command", required=True)
    for name in ("pr", "push"):
        p = sub.add_parser(name)
        p.add_argument("--add", action="append", required=True)
        p.add_argument("--commit-message", required=name == "push")
        p.add_argument("--repo-dir")
        p.add_argument("--model")
        p.add_argument("--instructions")
        if name == "pr":
            p.add_argument("--branch", required=True)
            p.add_argument("--base", default="main")
            p.add_argument("--repo")
            p.add_argument("--title-file", default=".agent-out/pr-title.txt")
            p.add_argument("--body-file", default=".agent-out/pr-body.md")
            p.add_argument("--labels-file", default=".agent-out/pr-labels.txt")
            p.add_argument("--allowed-labels", default="")
            p.add_argument("--label", action="append")
            p.add_argument("--default-title")
            p.add_argument("--title-prefix")
            p.add_argument("--body-suffix")
    p = sub.add_parser("issues")
    p.add_argument("--dir", default=".agent-out/issues")
    p.add_argument("--label", action="append", required=True)
    p.add_argument("--max", type=int, default=10)
    p = sub.add_parser("comment")
    p.add_argument("--issue", required=True, type=int)
    p.add_argument("--body-file", default=".agent-out/issue-comment.md")
    a = ap.parse_args(argv)
    try:
        return {"pr": cmd_pr, "push": cmd_push, "issues": cmd_issues, "comment": cmd_comment}[a.command](a)
    except subprocess.CalledProcessError as exc:
        print(f"::error::{' '.join(exc.cmd[:3])} failed: {(exc.stderr or '').strip()[:500]}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
