# Examples

A reference skeleton for level 3 of what the papers in
[`../docs/00-foundations/`](../docs/00-foundations/) describe. Every
company-specific value is a placeholder, such as `<YOUR_ORG>`,
`<YOUR_COMPANY>`, `<FOUNDER_NAME>`, `<PM_NAME>`, `<primary-competitor>`,
`<paying-customer>`, `<segment-a/b/c>` or `${{ secrets.SLACK_*_ID }}`.

**The skeleton is for reading, not for running from here.** Levels 1
and 2 are live in the template's root (`../docs/`, `../agents/`,
`../lib/`, `../.github/workflows/`). The skeleton lets you open real
workflow files, agent prompts, schemas and shared code next to the
papers, then have your own coding assistant adapt them to your setup.

| Path | Level | What it shows |
|---|---|---|
| [`agent-ops-skeleton/`](agent-ops-skeleton/) | L3 · Coding harness | Full Phase 0-6 build: ticket intake, parallel spec drafting, claim-verify gate, plan + implement, two fresh-context reviewers, code-judge with a bounded revise loop, a claim state machine and per-ticket status card, autonomy ledger, dream loop, release intelligence, an enforcing cost ceiling, and Dependabot triage. |

Level 2 used to have a skeleton here too. The template's own pipeline
has since caught up with it and runs every agent in a sandbox, so the
root is now the level 2 reference.

## A suggested reading order

1. Read the framework paper: [`../docs/00-foundations/context-loops-graphs.md`](../docs/00-foundations/context-loops-graphs.md)
2. Read the implementation companion: [`../docs/00-foundations/the-coding-harness.md`](../docs/00-foundations/the-coding-harness.md)
3. See L1 in the parent template's `../docs/` structure (numbered topic folders, the fields at the top of each doc, and `.claude/rules/`)
4. See L2 in the parent's `../agents/`, `../lib/` and `../.github/workflows/`
5. See L3 in [`agent-ops-skeleton/`](agent-ops-skeleton/)

## Phase-to-file lookup

Each phase in the implementation paper maps to specific files. Level 2
paths are from the template root; level 3 paths are inside the skeleton.

### Level 2 (from *The Coding Harness*, in the template root)

| Phase | Paper says | Files to open |
|---|---|---|
| **L2-0** · Pipeline as commit chain | Agents hand work to each other as files, suppression is a file, the git log is the audit trail | `agents/` (one `CLAUDE.md` per agent), `.github/workflows/weekly-crawl.yml` → `dedup-review.yml` → `enrichment.yml` → `stack-profile.yml`, `lib/suppression.py`, `.github/actions/sandboxed-agent/` |
| **L2-1** · Judges + rubrics + golden sets | Qualifier-critic and copy-evaluator (24 criteria each), hard-blocks, date placeholders in fixtures, planted failing cases, monthly feedback loop | `agents/qualifier-critic/CLAUDE.md`, `agents/copy-evaluator/CLAUDE.md`, `docs/03-commercial-revenue/rubrics/`, `evals/`, `.github/workflows/judge-evals.yml`, `.github/workflows/feedback-loop.yml`, `agents/feedback-loop/CLAUDE.md` |
| **L2-2** · Send-side + deliverability + kill switch | `SEQUENCES_PAUSED`, EU router, heartbeat as absence-detector | `.github/workflows/smtp-send.yml`, `.github/workflows/reply-monitor.yml`, `.github/workflows/deliverability-monitor.yml`, `.github/workflows/pipeline-heartbeat.yml`, `lib/eu_router.py`, `lib/suppression.py`, `lib/smtp_send.py`, `agents/sequence-enrollment/CLAUDE.md` |

### Level 3 (from *The Coding Harness*, in [`agent-ops-skeleton/`](agent-ops-skeleton/))

| Phase | Paper says | Files to open |
|---|---|---|
| **L3-0** · Plumbing and safety floor | Repo skeleton, attribution strip, footprint scan, heartbeat, cost ceiling, input scanner, narrow credentials (GitHub App or PAT matrix), pinned CLI | `.github/actions/strip-attribution/action.yml`, `.github/actions/setup-claude/action.yml`, `.github/workflows/footprint-scan.yml`, `.github/workflows/pipeline-heartbeat.yml`, `.github/workflows/cost-digest.yml`, `.github/workflows/budget-guard.yml`, `.github/workflows/lint.yml`, `.env.example`, `SETUP.md`, `docs/github-app-setup.md` |
| **L3-1** · Knowledge graph bootstrap | Frontmatter schema extension, mining agents, `graph.json` compilation, staleness propagation, staleness digest | `agents/dream-orchestrator/CLAUDE.md` (miner sub-prompts), `schemas/miner-findings.schema.json` |
| **L3-2** · Coding loop v1 (humans review everything) | Six-stage pipeline: intake → spec → implement → self-review (×2 fresh context) → open PR → guards | `.github/workflows/ticket-intake.yml`, `.github/workflows/spec-draft-orchestrator.yml`, `.github/workflows/spec-draft.yml`, `.github/workflows/implement.yml` (largest — carries both reviewers as separate jobs), `.github/workflows/expertise-path-guard.yml`, `state/transitions.json` + `state/README.md` (the claim state machine), `scripts/status-card.py`, `agents/plan-drafter/CLAUDE.md`, `agents/spec-drafter/CLAUDE.md`, `agents/implementer/CLAUDE.md`, `agents/pr-reviewer/CLAUDE.md`, `agents/founder-voice-pr-reviewer/CLAUDE.md`, `agents/ticket-drafter/CLAUDE.md`, `guards/example-app-core.paths`, `guards/example-app-service.paths` |
| **L3-3** · Quality gates and judges | Code-judge (Opus) scoring 0-2 across 8 categories, golden set of 20-30 historical PRs, judge-evals regression | `.github/workflows/code-judge.yml`, `.github/workflows/revise.yml` + `agents/reviser/CLAUDE.md` (the bounded loop), `.github/workflows/claim-verify.yml` + `scripts/verify-claims.py` + `agents/claim-verifier/CLAUDE.md`, `.github/workflows/judge-evals.yml`, `agents/code-judge/CLAUDE.md`, `schemas/judge-verdict.schema.json`, `evals/pr-cases/toy-fixture/`, `evals/claim-verify-cases/`, `evals/run_eval.py` |
| **L3-4** · Release intelligence | Score every released PR against ICP + messaging house, propose marketing/docs tickets, 5-dimension rubric | `.github/workflows/release-intelligence.yml`, `agents/release-intelligence-miner/CLAUDE.md`, `agents/ticket-drafter/CLAUDE.md`, `schemas/release-findings.schema.json` |
| **L3-5** · The dreaming loop | Orchestrator + three miners (transcript-failure, review-delta, doc-drift), 3× evidence bar, memory-poisoning firewall | `.github/workflows/dream.yml`, `agents/dream-orchestrator/CLAUDE.md` + miner sub-prompts, `schemas/miner-findings.schema.json` |
| **L3-6** · Earned autonomy | Autonomy ledger (L0 → L4), promotion/demotion criteria, self-improvement channel | `.github/workflows/ledger-update.yml`, `.github/workflows/metrics-digest.yml`, `schemas/autonomy-ledger.schema.json`, `state/autonomy-ledger.json` (empty seed), `.github/workflows/dependabot-triage.yml` (observe-mode maintenance loop) |

## What the skeleton ships empty

The skeleton ships with empty state directories so a downstream user
can't accidentally commit real data:

- `agent-ops-skeleton/state/*.json` — empty seeds (plus small example registries: `impl-repos.json`, `dependabot-repos.json`, `failure-modes.json`)
- `agent-ops-skeleton/sessions/` — empty
- `agent-ops-skeleton/evals/pr-cases/toy-fixture/` — one hand-written toy PR; the real build wants 20-30

## Confidentiality of the port

The skeleton is grep-verified free of the source implementation's
company name, product name, named people, named customers, real
competitor lists, and real Slack channel IDs. See its own `README.md`
for its "Making this real" checklist.
