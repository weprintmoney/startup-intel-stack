"""Tests for lib/agent_outbox.py."""
from __future__ import annotations

import argparse
import importlib.util
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

REPO = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("outbox", REPO / "lib/agent_outbox.py")
M = importlib.util.module_from_spec(spec)
spec.loader.exec_module(M)


class Text(unittest.TestCase):
    def test_title_is_one_clean_capped_line(self):
        self.assertEqual(M.one_line("\n\n# Weekly signals: 2026-12-21\nmore"), "Weekly signals: 2026-12-21")
        self.assertEqual(M.one_line("a\tb\x00c"), "a b c")
        self.assertEqual(len(M.one_line("x" * 500)), M.TITLE_MAX)
        self.assertEqual(M.one_line("  \n", "fallback"), "fallback")

    def test_labels_must_be_on_the_allowed_list(self):
        allowed = {"critical-signal", "regulatory"}
        got = M.pick_labels("- critical-signal\nadmin\ncritical-signal\n* regulatory\n", allowed)
        self.assertEqual(got, ["critical-signal", "regulatory"])

    def test_issue_file_is_title_blank_body(self):
        self.assertEqual(M.parse_issue("\nAEO gap: q (ChatGPT)\n\n## AEO Gap\n\ntext\n"),
                         ("AEO gap: q (ChatGPT)", "## AEO Gap\n\ntext"))
        self.assertEqual(M.parse_issue("only a title"), ("only a title", ""))


class Recorder:
    def __init__(self, staged=True, open_titles="", open_pr="", push_failures=0):
        self.calls, self.staged, self.open_titles = [], staged, open_titles
        self.open_pr, self.pushes, self.push_failures = open_pr, 0, push_failures

    def __call__(self, cmd, cwd=None, check=True):
        self.calls.append(cmd)
        out, rc = "", 0
        if cmd[:3] == ["git", "diff", "--staged"]:
            rc = 1 if self.staged else 0
        elif cmd[:3] == ["gh", "pr", "list"]:
            out = self.open_pr
        elif cmd[:2] == ["git", "push"]:
            self.pushes += 1
            rc = 1 if self.pushes <= self.push_failures else 0
        elif cmd[:3] == ["gh", "pr", "create"]:
            out = "https://example.test/pr/1\n"
        elif cmd[:3] == ["gh", "issue", "list"]:
            out = self.open_titles
        elif cmd[:3] == ["gh", "issue", "create"]:
            out = "https://example.test/issues/2\n"
        return subprocess.CompletedProcess(cmd, rc, out, "")


class Commands(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = Path(self.tmp.name)
        (self.d / ".agent-out/issues").mkdir(parents=True)
        (self.d / "docs").mkdir()
        (self.d / "docs/a.md").write_text("x")
        patcher = mock.patch.dict("os.environ", {"GITHUB_OUTPUT": str(self.d / "out.txt")})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(self.tmp.cleanup)

    def args(self, *argv):
        ap_main = M.main
        captured = {}

        def fake(cmd_name):
            def inner(a, runner=None):
                captured["a"] = a
                return 0
            return inner
        with mock.patch.object(M, "cmd_pr", fake("pr")), mock.patch.object(M, "cmd_issues", fake("issues")), \
                mock.patch.object(M, "cmd_push", fake("push")):
            ap_main(list(argv))
        return captured["a"]

    def test_pr_commits_only_named_paths_and_passes_agent_text_as_arguments(self):
        (self.d / ".agent-out/pr-title.txt").write_text("regulatory signals: 2026-12-21 $(rm -rf /)\n")
        (self.d / ".agent-out/pr-body.md").write_text("body")
        (self.d / ".agent-out/pr-labels.txt").write_text("critical-signal\nnot-allowed\n")
        a = self.args("pr", "--branch", "regulatory-signals/2026-12-21", "--add", "docs/*.md", "--add", "missing",
                      "--allowed-labels", "critical-signal", "--label", "regulatory", "--repo-dir", str(self.d),
                      "--title-file", str(self.d / ".agent-out/pr-title.txt"),
                      "--body-file", str(self.d / ".agent-out/pr-body.md"),
                      "--labels-file", str(self.d / ".agent-out/pr-labels.txt"))
        rec = Recorder()
        self.assertEqual(M.cmd_pr(a, rec), 0)
        add = next(c for c in rec.calls if c[:2] == ["git", "add"])
        self.assertEqual(add[add.index("--") + 1:], ["docs/a.md"])
        create = next(c for c in rec.calls if c[:3] == ["gh", "pr", "create"])
        self.assertIn("regulatory signals: 2026-12-21 $(rm -rf /)", create)  # one argv item, never a shell string
        self.assertNotIn("--label", create)
        self.assertEqual([c[-1] for c in rec.calls if c[:3] == ["gh", "pr", "edit"]], ["regulatory", "critical-signal"])
        self.assertIn("opened=true", (self.d / "out.txt").read_text())

    def test_pr_with_nothing_changed_opens_nothing(self):
        a = self.args("pr", "--branch", "b", "--add", "docs", "--default-title", "t", "--repo-dir", str(self.d))
        rec = Recorder(staged=False)
        self.assertEqual(M.cmd_pr(a, rec), 0)
        self.assertFalse(any(c[:3] == ["gh", "pr", "create"] or c[:2] == ["git", "push"] for c in rec.calls))
        self.assertIn("opened=false", (self.d / "out.txt").read_text())

    def test_rerun_updates_the_open_pr_instead_of_opening_a_second(self):
        a = self.args("pr", "--branch", "b", "--add", "docs", "--default-title", "t", "--repo-dir", str(self.d))
        rec = Recorder(open_pr="https://example.test/pr/7\n")
        self.assertEqual(M.cmd_pr(a, rec), 0)
        self.assertFalse(any(c[:3] == ["gh", "pr", "create"] for c in rec.calls))
        push = next(c for c in rec.calls if c[:2] == ["git", "push"])
        self.assertNotIn("-f", push)  # a reviewer's commits on the open PR are never replaced
        self.assertIn("url=https://example.test/pr/7", (self.d / "out.txt").read_text())

    def test_title_prefix_and_body_suffix_come_from_the_workflow(self):
        (self.d / ".agent-out/pr-title.txt").write_text("Why latency matters\n")
        a = self.args("pr", "--branch", "b", "--add", "docs", "--repo-dir", str(self.d),
                      "--title-prefix", "blog-draft:", "--body-suffix", "Closes #12",
                      "--title-file", str(self.d / ".agent-out/pr-title.txt"),
                      "--body-file", str(self.d / "none.md"))
        rec = Recorder()
        self.assertEqual(M.cmd_pr(a, rec), 0)
        create = next(c for c in rec.calls if c[:3] == ["gh", "pr", "create"])
        self.assertEqual(create[create.index("--title") + 1], "blog-draft: Why latency matters")
        self.assertTrue(create[create.index("--body") + 1].endswith("Closes #12"))

    def test_commit_carries_provenance_trailers(self):
        a = self.args("push", "--add", "docs", "--commit-message", "refresh", "--repo-dir", str(self.d),
                      "--model", "model-x", "--instructions", "agents/health-map/CLAUDE.md")
        env = {"GITHUB_WORKFLOW_REF": "o/r/.github/workflows/health-map.yml@refs/heads/main", 
               "GITHUB_SHA": "abcdef1234", "GITHUB_RUN_ID": "9", "GITHUB_REPOSITORY": "o/r",
               "GITHUB_EVENT_NAME": "schedule", "GITHUB_ACTOR": "x"}
        with mock.patch.object(M, "pinned_cli", lambda: "9.9.9"):
            self.assertIn("Agent-Harness: claude-code@9.9.9 (github-actions)", M.trailers(a, env).splitlines())
        with mock.patch.object(M, "pinned_cli", lambda: ""):
            got = M.trailers(a, env).splitlines()
        self.assertEqual(got, [
            "Agent: health-map", "Agent-Model: model-x", "Agent-Instructions: agents/health-map/CLAUDE.md@abcdef1",
            "Agent-Run: https://github.com/o/r/actions/runs/9", "Triggered-By: cron"])
        env["GITHUB_EVENT_NAME"] = "workflow_dispatch"
        self.assertEqual(M.trailers(a, env).splitlines()[-1], "Triggered-By: @x (workflow_dispatch)")

    def test_push_retries_after_a_rejected_push(self):
        a = self.args("push", "--add", "docs", "--commit-message", "m", "--repo-dir", str(self.d))
        rec = Recorder(push_failures=2)
        with mock.patch.object(M.time, "sleep"):
            self.assertEqual(M.cmd_push(a, rec), 0)
        self.assertEqual(rec.pushes, 3)
        self.assertEqual(sum(1 for c in rec.calls if c[:2] == ["git", "pull"]), 2)

    def test_issues_skip_duplicates_and_stop_at_the_cap(self):
        for name, text in [("a.md", "Dup title\n\nbody"), ("b.md", "New one\n\nbody"), ("c.md", "no body"),
                           ("d.md", "New two\n\nbody"), ("e.md", "New three\n\nbody")]:
            (self.d / ".agent-out/issues" / name).write_text(text)
        a = self.args("issues", "--dir", str(self.d / ".agent-out/issues"), "--label", "aeo-gap", "--max", "2")
        rec = Recorder(open_titles="dup title\n")
        self.assertEqual(M.cmd_issues(a, rec), 0)
        created = [c[c.index("--title") + 1] for c in rec.calls if c[:3] == ["gh", "issue", "create"]]
        self.assertEqual(created, ["New one", "New two"])


def git(cwd, *args):
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True).stdout


class RealGit(unittest.TestCase):
    """The two paths where a wrong git sequence loses work, against real repositories."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        d = Path(self.tmp.name)
        self.origin, self.work, self.other = d / "origin.git", d / "work", d / "other"
        git(d, "init", "-q", "--bare", "-b", "main", str(self.origin))
        for clone in (self.work, self.other):
            git(d, "clone", "-q", str(self.origin), str(clone))
            git(clone, "config", "user.name", "t")
            git(clone, "config", "user.email", "t@example.test")
        (self.work / "docs").mkdir()
        (self.work / "docs/map.md").write_text("v1\n")
        git(self.work, "add", "-A")
        git(self.work, "commit", "-q", "-m", "init")
        git(self.work, "push", "-q", "origin", "HEAD:main")
        git(self.other, "pull", "-q", "origin", "main")
        patcher = mock.patch.dict("os.environ", {"GITHUB_REF_NAME": "main", "GITHUB_OUTPUT": str(d / "out.txt")})
        patcher.start()
        self.addCleanup(patcher.stop)

    def other_pushes(self, text, branch="main"):
        (self.other / "docs/map.md").write_text(text)
        git(self.other, "commit", "-q", "-am", "someone else")
        git(self.other, "push", "-q", "origin", f"HEAD:{branch}")

    def test_push_that_conflicts_fails_instead_of_reporting_success(self):
        self.other_pushes("theirs\n")
        (self.work / "docs/map.md").write_text("ours\n")
        with mock.patch.object(M.time, "sleep"):
            rc = M.main(["push", "--add", "docs/map.md", "--commit-message", "m", "--repo-dir", str(self.work)])
        self.assertEqual(rc, 1)
        self.assertEqual(git(self.origin, "show", "main:docs/map.md"), "theirs\n")
        out = Path(self.tmp.name) / "out.txt"
        self.assertNotIn("pushed=true", out.read_text() if out.exists() else "")

    def test_push_rebases_over_an_unrelated_commit(self):
        (self.other / "docs/else.md").write_text("x\n")
        git(self.other, "add", "-A")
        git(self.other, "commit", "-q", "-m", "unrelated")
        git(self.other, "push", "-q", "origin", "HEAD:main")
        (self.work / "docs/map.md").write_text("ours\n")
        with mock.patch.object(M.time, "sleep"):
            rc = M.main(["push", "--add", "docs/map.md", "--commit-message", "m", "--repo-dir", str(self.work)])
        self.assertEqual(rc, 0)
        self.assertEqual(git(self.origin, "show", "main:docs/map.md"), "ours\n")
        self.assertEqual(git(self.origin, "show", "main:docs/else.md"), "x\n")

    def test_updating_an_open_pr_keeps_the_commits_already_on_its_branch(self):
        git(self.other, "checkout", "-q", "-b", "refresh/1")
        (self.other / "docs/review.md").write_text("a reviewer's fix\n")
        git(self.other, "add", "-A")
        git(self.other, "commit", "-q", "-m", "reviewer")
        git(self.other, "push", "-q", "origin", "refresh/1")
        (self.work / "docs/map.md").write_text("second run\n")

        real_run = M.run

        def runner(cmd, cwd=None, check=True):
            if cmd[:3] == ["gh", "pr", "list"]:
                return subprocess.CompletedProcess(cmd, 0, "https://example.test/pr/3\n", "")
            if cmd[0] == "gh":
                return subprocess.CompletedProcess(cmd, 0, "", "")
            return real_run(cmd, cwd=cwd, check=check)
        ap = argparse.Namespace(branch="refresh/1", add=["docs/map.md"], default_title="t", repo_dir=str(self.work),
                                title_file=None, body_file=None, labels_file=None, allowed_labels="", label=None,
                                title_prefix=None, body_suffix=None, commit_message=None, base="main", repo=None,
                                model=None, instructions=None)
        self.assertEqual(M.cmd_pr(ap, runner), 0)
        self.assertEqual(git(self.origin, "show", "refresh/1:docs/review.md"), "a reviewer's fix\n")
        self.assertEqual(git(self.origin, "show", "refresh/1:docs/map.md"), "second run\n")


if __name__ == "__main__":
    unittest.main()
