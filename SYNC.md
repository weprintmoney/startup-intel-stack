# Sync marker

This template is kept in step with a running system by hand: compare what changed there since the last sync, translate it into this template's placeholders and `company-profile.yaml` settings, and leave out anything specific to one company's product, people, customers or history. Code and prompts are carried over. Data, fixtures and logs never are.

| | |
|---|---|
| Last synced | 2026-12-21 |
| Previous sync | none recorded for the template root |

The level 3 skeleton keeps its own marker in [`examples/agent-ops-skeleton/SYNC.md`](examples/agent-ops-skeleton/SYNC.md).

## What the last sync covered

- **The agent sandbox.** Every agent step runs through `.github/actions/sandboxed-agent`: a separate Unix user, a read-only copy of the repo, named tools only, and no key beyond the model key and a search key. `scripts/check_workflow_policy.py` enforces it in lint and `sandbox-canary.yml` tests it.
- **Agents write files; workflow steps publish.** `lib/agent_outbox.py` opens pull requests, commits, files issues and comments from what an agent left in `.agent-out/`. Inputs that need a token or a provider key are fetched by a workflow step into `.agent-in/`.
- **Prompts as files.** Each agent's prompt is `agents/<name>/CLAUDE.md`, stating its reader, grounding, constraints and output. Procedure that moved into code is gone from the prompts.
- **Model roles.** `.claude-pins.json` pins the CLI and names a model per role. Every agent step names a role.
- **Answer-engine scoring in code.** `lib/aeo_score.py` scores hits, position and competitors and records the model each engine reported. Engine settings live in `queries.yaml`.
- **The claims check.** `lib/claims_check.py` checks drafts against `claims-vetted.md` on pull requests and inside the drafting workflows.
- **The lead pipeline.** Discovery, enrichment, profiling, the judges, enrollment and the feedback loop run in the sandbox. The provider lookups for an email address moved from the enrichment prompt into `lib/enrichment.py`.
- **Judge evals.** `evals/` and `judge-evals.yml`, with a planted failing case in each golden set. The fixtures are fictional and were written for this template.
- **The heartbeat watches the canary and the judge evals.**
- **`examples/sales-ops-skeleton` is gone.** The root pipeline replaced it. Its inbox agent, Slack webhook worker and warm-up sender were reference-only and went with it; they are in the git history.

## What it deliberately left out

- Company-specific discovery loops, their prompts and their data.
- Real golden sets for the judges, and the pre-filter eval.
- Owner agents (a charter, a memory branch, a scoreboard and a monthly reflection). They are still being proven in the running system and will arrive in a later sync.
- Provider-specific code beyond the CRM adapter and the optional lead-source keys this template already supported.

## Not verified here

This repository holds no model key and no provider keys, so no agent, engine call or canary has run from it. The judge evals were run once by hand against the pinned judge model and matched on every case. Lint, unit tests, `actionlint` and the workflow policy check run on every pull request. The sandbox, the outbox pattern and the lead pipeline run daily in the system this was synced from.
