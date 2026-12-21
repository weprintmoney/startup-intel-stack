"""Unit tests for scripts/check_workflow_policy.py.

Run: python -m unittest discover -s lib/tests -p "test_*.py"
"""

import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))

import check_workflow_policy as pol  # noqa: E402

GOOD = """
jobs:
  a:
    runs-on: ubuntu-latest
    timeout-minutes: 30
    steps:
      - name: agent
        uses: ./.github/actions/sandboxed-agent
        env:
          ANTHROPIC_API_KEY: ${{ secrets.ANTHROPIC_API_KEY }}
          EXA_API_KEY: ${{ secrets.EXA_API_KEY }}
        with:
          allowed-tools: "Read,Write,Bash(python3 lib/exa_search.py:*),Bash(date:*)"
          role: worker
"""


def problems(text: str) -> list[str]:
    with tempfile.TemporaryDirectory() as d:
        f = Path(d) / "w.yml"
        f.write_text(text)
        return pol.check_file(f)


class CheckFile(unittest.TestCase):
    def test_a_sandboxed_step_with_named_commands_passes(self):
        self.assertEqual(problems(GOOD), [])

    def test_a_step_names_a_role_that_exists_or_a_model(self):
        self.assertIn("names no `role`", problems(GOOD.replace("          role: worker\n", ""))[0])
        self.assertEqual(problems(GOOD.replace("role: worker", "model: some-model")), [])
        with mock.patch.object(pol, "ROLES", {"judge"}):
            self.assertIn("role `worker` is not under `models`", problems(GOOD)[0])
        with mock.patch.object(pol, "ROLES", {"worker"}):
            self.assertEqual(problems(GOOD), [])

    def test_pass_env_must_be_set_on_the_step_itself(self):
        text = GOOD.replace("        with:\n", "        with:\n          pass-env: EXA_API_KEY FROM_JOB_ENV\n")
        got = problems(text)
        self.assertEqual(len(got), 1)
        self.assertIn("FROM_JOB_ENV", got[0])
        self.assertNotIn("EXA_API_KEY", got[0])

    def test_direct_claude_calls_are_flagged_whatever_the_flag_order(self):
        for cmd in ('claude -p "$(cat x.md)" --max-turns 5', 'claude --model x -p "hi" --allowedTools Bash',
                    'cat x.md | claude --print', 'echo hi && claude -p hi'):
            with self.subTest(cmd=cmd):
                text = f"jobs:\n  a:\n    steps:\n      - run: |\n          {cmd}\n"
                self.assertIn("calls `claude` directly", problems(text)[0])

    def test_installing_or_versioning_claude_is_not_a_call(self):
        for cmd in ("claude --version", "npm install -g @anthropic-ai/claude-code@latest"):
            self.assertEqual(problems(f"jobs:\n  a:\n    steps:\n      - run: {cmd}\n"), [], cmd)

    def test_bash_patterns_come_from_an_allowlist(self):
        ok = ["Bash(jq:*)", "Bash(python3 lib/exa_search.py:*)", "Bash(python3 scripts/capture_page.py:*)",
              "Bash(date)"]
        bad = ["Bash", "Bash(python3 -c:*)", "Bash(python3:*)", "Bash(curl:*)", "Bash(/usr/bin/python3 -c:*)",
               "Bash(python3.12 -c:*)", "Bash(perl:*)", "Bash(/bin/bash:*)", "Bash(python3 lib/../x.py:*)",
               "Bash(python3 /tmp/x.py:*)", "Bash(git:*)", "Bash(env)"]
        for pattern in ok:
            self.assertEqual(problems(GOOD.replace("Bash(date:*)", pattern)), [], pattern)
        for pattern in bad:
            with self.subTest(pattern=pattern):
                got = problems(GOOD.replace("Bash(date:*)", pattern))
                self.assertEqual(len(got), 1, got)

    def test_web_or_keyed_agents_get_no_file_printing_commands(self):
        readable = "        with:\n          readable: |\n            a/\n"
        web = GOOD.replace("Read,Write,", "Read,WebSearch,").replace("        with:\n", readable)
        self.assertEqual(problems(web), [])
        self.assertIn("print files: jq", problems(web.replace("Bash(date:*)", "Bash(jq:*)"))[0])
        self.assertIn("no `readable` list", problems(GOOD.replace("Read,Write,", "Read,WebFetch,"))[0])
        keyed = GOOD.replace("Bash(date:*)", "Bash(cat:*)").replace(
            "        with:\n", "        with:\n          pass-env: EXA_API_KEY\n")
        self.assertIn("print files: cat", problems(keyed)[0])
        offline = GOOD.replace("Bash(date:*)", "Bash(cat:*)")
        self.assertEqual(problems(offline), [])

    def test_extra_secrets_and_missing_timeout(self):
        for change, expect in [
            (("EXA_API_KEY: ${{ secrets.EXA_API_KEY }}", "X: ${{ secrets.CRM_API_KEY }}"), "CRM_API_KEY"),
            (("    timeout-minutes: 30\n", ""), "timeout"),
        ]:
            with self.subTest(expect=expect):
                got = problems(GOOD.replace(*change))
                self.assertEqual(len(got), 1, got)
                self.assertIn(expect, got[0])


DIRECT = "jobs:\n  a:\n    steps:\n      - run: claude -p hi\n"


class Main(unittest.TestCase):
    def run_main(self, files: dict[str, str], pending: set[str], extra: dict[str, str] | None = None) -> int:
        with tempfile.TemporaryDirectory() as d:
            wf = Path(d) / ".github/workflows"
            wf.mkdir(parents=True)
            for name, text in files.items():
                (wf / name).write_text(text)
            for rel, text in (extra or {}).items():
                (Path(d) / rel).parent.mkdir(parents=True, exist_ok=True)
                (Path(d) / rel).write_text(text)
            with mock.patch.object(pol, "PENDING", pending):
                return pol.main(["x", d])

    def test_pending_excuses_only_the_direct_call(self):
        self.assertEqual(self.run_main({"ok.yml": GOOD, "old.yml": DIRECT}, {"old.yml"}), 0)
        self.assertEqual(self.run_main({"ok.yml": GOOD, "old.yml": DIRECT}, set()), 1)
        mixed = DIRECT + GOOD.split("jobs:\n", 1)[1].replace("Read,Write,", "Bash,")
        self.assertEqual(self.run_main({"old.yml": mixed}, {"old.yml"}), 1)

    def test_pending_entry_that_is_converted_or_missing_fails(self):
        self.assertEqual(self.run_main({"ok.yml": GOOD}, {"ok.yml"}), 1)
        self.assertEqual(self.run_main({"ok.yml": GOOD}, {"gone.yml"}), 1)

    def test_scripts_and_other_actions_are_scanned(self):
        self.assertEqual(self.run_main({"ok.yml": GOOD}, set(), {"scripts/run-agent.sh": "claude -p hi\n"}), 1)
        call = "run: claude -p hi\n"
        self.assertEqual(self.run_main({"ok.yml": GOOD}, set(), {".github/actions/x/action.yml": call}), 1)
        self.assertEqual(self.run_main({"ok.yml": GOOD}, set(), {
            ".github/actions/sandboxed-agent/action.yml": call, "scripts/setup.sh": "claude --version\n"}), 0)


if __name__ == "__main__":
    unittest.main()
