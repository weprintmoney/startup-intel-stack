#!/usr/bin/env python3
"""Golden-set evals for the judge agents (qualifier-critic, copy-evaluator).

Fixture leads and drafts run through the unmodified agent prompts and rubrics in a
sandbox directory, and the verdicts are compared with the expected ones. A mismatch
means the judge drifted: a prompt edit, a rubric edit or a model change.

  run_eval.py lint
  run_eval.py setup   --judge JUDGE --sandbox DIR
  run_eval.py compare --judge JUDGE --sandbox DIR

Between setup and compare the workflow runs the agent with DIR as its repository.

The sandbox holds this repo's rubrics, sequence templates and schemas (the things under
test) and the fictional company in evals/fixture-company/ (so expected verdicts do not
move when you edit your own profile and docs).

Fixtures may contain {{TODAY}} and {{DAYS_AGO_N}}, which setup turns into dates relative
to the run date (EVAL_TODAY overrides it), so freshness criteria never go stale.

Grading order: infrastructure (MISSING / MALFORMED / SCHEMA, never counted as drift),
then decision, then codes, then score. Each report prints the majority-class baseline,
so a judge that returns the commonest verdict for everything cannot look good.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
EVALS = REPO / "evals"
SCHEMAS = REPO / "schemas"
JUDGES = ("qualifier-critic", "copy-evaluator")
INFRA = ("MISSING", "MALFORMED", "SCHEMA")
VERDICT_SCHEMA = {"qualifier-critic": "critic-verdict.schema.json", "copy-evaluator": "copy-verdict.schema.json"}
# Copied from the repo into the sandbox: what the judges are graded on.
UNDER_TEST = ("docs/03-commercial-revenue/rubrics", "docs/03-commercial-revenue/sequences", "schemas")

BANNED_OPENERS = [
    r"hope this (email )?finds you well", r"circling back", r"just checking in", r"in today'?s [\w\s-]+ landscape",
    r"it'?s no secret that", r"whether you'?re", r"the world of", r"have you ever wondered",
]


def today() -> date:
    env = os.environ.get("EVAL_TODAY")
    return date.fromisoformat(env) if env else datetime.now(timezone.utc).date()


def materialize_dates(text: str) -> str:
    text = text.replace("{{TODAY}}", today().isoformat())
    return re.sub(r"\{\{DAYS_AGO_(\d+)\}\}", lambda m: (today() - timedelta(days=int(m.group(1)))).isoformat(), text)


def fixture(judge: str, name: str) -> str:
    return materialize_dates((EVALS / judge / name).read_text())


def write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def validator(schema_name: str):
    try:
        import jsonschema
    except ImportError:
        return None
    schema = json.loads((SCHEMAS / schema_name).read_text())
    return jsonschema.Draft202012Validator(schema, format_checker=jsonschema.FormatChecker())


def schema_errors(v, obj) -> list[str]:
    return [] if v is None else [e.message for e in v.iter_errors(obj)][:3]


# ---------------------------------------------------------------- setup ----

def base_sandbox(sandbox: Path) -> None:
    for rel in UNDER_TEST:
        shutil.copytree(REPO / rel, sandbox / rel)
    shutil.copytree(EVALS / "fixture-company", sandbox, dirs_exist_ok=True)


def setup_qualifier_critic(sandbox: Path) -> None:
    base_sandbox(sandbox)
    leads = fixture("qualifier-critic", "golden-leads.json")
    write(sandbox / "leads/enriched/golden.json", leads)
    (sandbox / "leads/critic").mkdir(parents=True)
    print(f"qualifier-critic sandbox ready: {sandbox} ({len(json.loads(leads))} golden leads)")


def setup_copy_evaluator(sandbox: Path) -> None:
    base_sandbox(sandbox)
    write(sandbox / "leads/enriched/golden.json", fixture("copy-evaluator", "golden-leads.json"))
    (sandbox / "sends/verdicts").mkdir(parents=True)
    batch = []
    for path in sorted((EVALS / "copy-evaluator/golden-drafts").glob("*.json")):
        draft = json.loads(materialize_dates(path.read_text()))
        rel = f"sends/queue/{today().isoformat()}-{draft['lead_id']}-touch{draft['touch_number']}.json"
        write(sandbox / rel, json.dumps(draft, indent=2) + "\n")
        batch.append(rel)
    # The workflow step that lists "this batch" for the evaluator in production writes the same file.
    write(sandbox / ".agent-in/copy-batch.txt", "\n".join(batch) + "\n")
    print(f"copy-evaluator sandbox ready: {sandbox} ({len(batch)} golden drafts)")


SETUP = {"qualifier-critic": setup_qualifier_critic, "copy-evaluator": setup_copy_evaluator}


# -------------------------------------------------------------- grading ----

def output_paths(judge: str, sandbox: Path) -> list[Path]:
    folder = sandbox / ("leads/critic" if judge == "qualifier-critic" else "sends/verdicts")
    return sorted(folder.glob("*.json")) or [folder / f"{today().isoformat()}.json"]


def load_verdicts(paths: list[Path], sandbox: Path) -> tuple[dict, list[str]]:
    """Verdicts keyed by lead email, and the infrastructure problems found on the way."""
    out, infra = {}, []
    for path in paths:
        if not path.exists():
            infra.append(f"MISSING {path.relative_to(sandbox)}")
            continue
        try:
            rows = json.loads(path.read_text())
        except ValueError as exc:
            infra.append(f"MALFORMED {path.name}: {exc}")
            continue
        if not isinstance(rows, list):
            infra.append(f"MALFORMED {path.name}: top level is not an array")
            continue
        for r in rows:
            if isinstance(r, dict):
                out[str(r.get("lead_email", "")).lower()] = r
    return out, infra


def codes_match(expected_codes: list, verdict: dict) -> bool:
    keys = ("failing_criteria", "disqualifier_hits", "hard_block_hits")
    actual = [str(c) for key in keys for c in verdict.get(key, [])]
    return any(a.upper().startswith(code.upper()) for code in expected_codes for a in actual)


def grade_verdict(exp: dict, v: dict, schema) -> tuple[str, str]:
    errs = schema_errors(schema, v)
    if errs:
        return "SCHEMA", "; ".join(errs)
    if v.get("decision") != exp["expected_decision"]:
        return "FLIP", f"decision {v.get('decision')}"
    if exp.get("expected_codes_any") and not codes_match(exp["expected_codes_any"], v):
        return "CODE MISMATCH", f"wanted any of {exp['expected_codes_any']}"
    score = v.get("normalized_score")
    if "expected_score_max" in exp and (not isinstance(score, (int, float)) or score > exp["expected_score_max"]):
        return "FIELD MISMATCH", f"score {score} > {exp['expected_score_max']}"
    return "MATCH", ""


def grade_case(exp: dict, actual: dict, infra: list[str], schema) -> tuple:
    email = exp["lead_email"].lower()
    v = actual.get(email)
    if v is None:
        # An infrastructure MISSING only if a whole file is missing; otherwise the judge skipped the lead.
        return (exp["id"], email, exp["expected_decision"], "-", "-", "MISSING" if infra else "FLIP", "no verdict")
    status, detail = grade_verdict(exp, v, schema)
    score = v.get("normalized_score", "-")
    return (exp["id"], email, exp["expected_decision"], v.get("decision", "?"), score, status, detail)


def majority_baseline(expected: list) -> str:
    labels = [e["expected_decision"] for e in expected]
    top = max(set(labels), key=labels.count)
    return f"{round(100 * labels.count(top) / len(labels))}% ({top})"


def render_report(judge: str, rows: list[tuple], expected: list, infra: list[str],
                  validator_on: bool) -> tuple[str, bool]:
    statuses = [r[5] for r in rows]
    n_match = statuses.count("MATCH")
    n_infra = sum(statuses.count(s) for s in INFRA)
    passed = n_match == len(rows)
    header = (
        f"## {judge} golden-set eval — {'PASS' if passed else 'FAIL'} "
        f"({n_match}/{len(rows)} match · {len(rows) - n_match - n_infra} drift · {n_infra} infra) "
        f"· majority-class baseline {majority_baseline(expected)} "
        f"· validator {'on' if validator_on else 'off (jsonschema not installed)'}"
    )
    table = ["| case | lead | expected | actual | score | status | detail |", "|---|---|---|---|---|---|---|"]
    table += ["| " + " | ".join(str(c) for c in r) + " |" for r in rows]
    report = header + "\n\n" + "\n".join(table) + "\n"
    if infra:
        report += "\nInfrastructure: " + "; ".join(infra) + "\n"
    return report, passed


def compare(judge: str, sandbox: Path) -> int:
    expected = json.loads((EVALS / judge / "expected.json").read_text())
    actual, infra = load_verdicts(output_paths(judge, sandbox), sandbox)
    schema = validator(VERDICT_SCHEMA[judge])
    rows = [grade_case(exp, actual, infra, schema) for exp in expected]
    report, passed = render_report(judge, rows, expected, infra, schema is not None)
    print(report)
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a") as fh:
            fh.write(report + "\n")
    if not passed:
        print(
            f"{sum(1 for r in rows if r[5] != 'MATCH')} case(s) diverged from the golden set. "
            f"If a fixture is out of date, update evals/{judge}/ in the same pull request as the rubric "
            "or prompt change, with a note on why. "
            "MISSING, MALFORMED and SCHEMA mean the run or the output shape broke, not that the judge drifted."
        )
    return 0 if passed else 1


# ----------------------------------------------------------------- lint ----

class Lint:
    """Checks that the fixtures say what their labels claim, wherever a machine can see it."""

    def __init__(self) -> None:
        self.problems: list[str] = []

    def check(self, cond: bool, msg: str) -> None:
        if not cond:
            self.problems.append(msg)

    def leads(self, judge: str) -> set[str]:
        leads = json.loads(fixture(judge, "golden-leads.json"))
        schema = validator("lead-enriched.schema.json")
        for lead in leads:
            errs = schema_errors(schema, lead)
            self.check(not errs, f"{judge} lead {lead.get('email')}: {errs}")
        emails = [lead["email"].lower() for lead in leads]
        self.check(len(emails) == len(set(emails)), f"{judge}: duplicate lead emails")
        return set(emails)

    def expected(self, judge: str) -> list[dict]:
        expected = json.loads((EVALS / judge / "expected.json").read_text())
        ids = [e.get("id") for e in expected]
        self.check(all(ids) and len(ids) == len(set(ids)), f"{judge}: every expected entry needs a unique id")
        known = self.leads(judge)
        for e in expected:
            self.check(bool(e.get("note")), f"{judge}/{e.get('id')}: missing note")
            self.check(e["lead_email"].lower() in known,
                       f"{judge}/{e.get('id')}: no fixture lead for {e['lead_email']}")
        decisions = {e["expected_decision"] for e in expected}
        self.check({"PASS", "FAIL"} <= decisions, f"{judge}: the golden set needs at least one PASS and one FAIL")
        self.check(any("PLANTED" in e.get("note", "") for e in expected),
                   f"{judge}: no planted case (a FAIL that looks like a PASS, marked PLANTED in its note)")
        return expected

    def drafts(self, expected: list[dict]) -> None:
        schema = validator("send-touch.schema.json")
        seen = set()
        for e in expected:
            path = EVALS / "copy-evaluator/golden-drafts" / e.get("draft", "")
            self.check(path.is_file(), f"{e['id']}: draft {e.get('draft')!r} not found")
            if not path.is_file():
                continue
            d = json.loads(materialize_dates(path.read_text()))
            errs = schema_errors(schema, d)
            self.check(not errs, f"{e['id']}: draft {errs}")
            self.check(d["to"].lower() == e["lead_email"].lower(), f"{e['id']}: draft is addressed to {d['to']}")
            self.check(d["to"].lower() not in seen,
                       f"{e['id']}: second draft for {d['to']} (verdicts are keyed by email)")
            seen.add(d["to"].lower())
            opener = " ".join(d["body"].split("\n\n")[1:3]).lower()
            banned = any(re.search(p, opener) for p in BANNED_OPENERS)
            if e["expected_decision"] == "PASS":
                self.check(not banned, f"{e['id']}: a PASS draft opens with a banned phrase")
                self.check(d["body"].count("—") <= 2, f"{e['id']}: a PASS draft has more than 2 em-dashes")
            if "E1" in e.get("expected_codes_any", []):
                self.check(banned, f"{e['id']}: expects E1 but no banned opener is in the text")

    def run(self) -> int:
        self.expected("qualifier-critic")
        self.drafts(self.expected("copy-evaluator"))
        for p in self.problems:
            print(f"::error::{p}")
        print(f"lint: {len(self.problems)} problem(s)")
        return 1 if self.problems else 0


# ----------------------------------------------------------------- main ----

def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("command", choices=["setup", "compare", "lint"])
    p.add_argument("--judge", choices=JUDGES)
    p.add_argument("--sandbox", type=Path)
    args = p.parse_args(argv)
    if args.command == "lint":
        return Lint().run()
    if not args.judge or not args.sandbox:
        p.error("--judge and --sandbox are required for setup and compare")
    if args.command == "setup":
        if args.sandbox.exists():
            shutil.rmtree(args.sandbox)
        args.sandbox.mkdir(parents=True)
        SETUP[args.judge](args.sandbox)
        return 0
    return compare(args.judge, args.sandbox)


if __name__ == "__main__":
    sys.exit(main())
