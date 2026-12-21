# Pipeline Agents

These are the agents that find leads, score them and draft outreach. Each one does a single job, passes its results to the next as files in the repo, and nothing is emailed until a person approves it.

Lead pipeline, in order. Each agent has its own folder with a `CLAUDE.md` defining its contract; workflows in `.github/workflows/` invoke them. All read `company-profile.yaml` for ICP criteria, thresholds, and cadences.

| # | Agent | In → Out | Mode |
|---|-------|----------|------|
| 1 | crawler | ICP criteria → `leads/raw/` via Apollo people search through a local relay that holds the key (without `APOLLO_API_KEY` it reads a CSV export or writes nothing); also searches people at companies waiting in `leads/companies/` | find-leads |
| 1b | apify-ingest | code runs the Apify actors and maps and deduplicates their output (`lib/apify_ingest.py`); the agent decides which candidates fit the ICP. Sources (public-page LinkedIn people search + company-employees, Google Maps company discovery, job-posting signals, Meetup events) → `leads/raw/`, `leads/companies/`, `docs/01-market-intelligence/event-candidates.md` (requires `APIFY_API_KEY`; off until `apify_sources.enabled`) | find-leads |
| 2 | event-ingest | event CSV/XLSX → `leads/raw/` | find-leads |
| 3 | dedup | `leads/raw/` → `leads/deduped/` (checks CRM via adapter) | find-leads |
| 4 | pre-filter | hard ICP gates (incl. metro when `icp.locations` is set) + competitor suppression → `leads/pre-filtered/` | find-leads |
| 5 | enrichment | code finds emails (`lib/enrichment.py`: Prospeo → Apollo → Hunter, whichever keys exist); the agent researches signals and code validates them → `leads/enriched/` | find-leads |
| 6 | stack-profile **or** org-context-profile | per-company research selected by `icp.profile_agent`: tech stack from public code (`leads/stack-profiles/`) or organization context — metro presence, People leader, people-side signals, culture language (`leads/org-profiles/`) | find-leads |
| 7 | qualifier-critic | rubric verdict (ICP fit, metro presence when configured, pain evidence, reachability, timing, disqualifiers) → `leads/critic/` | find-leads |
| 8 | sequence-enrollment | drafts personalized touches → **approval PR** | find-and-draft |
| 9 | copy-evaluator | blind rubric on every draft; hard-blocks bad copy | find-and-draft |
| 10 | send + reply-monitor + deliverability | provider send within caps, pause on reply, kill switch on complaints — **or, when `sending.provider: manual`,** `manual-send-packet.yml` turns each approved batch into a copy-paste packet plus one GitHub issue per lead, and `lead-issue-sync.yml` writes the human's checkbox/label actions back into the local CRM | find-and-draft |
| 11 | evergreen-nurture | re-engage completed/no-reply after 21+ days | find-and-draft |
| 12 | feedback-loop | monthly: mine approval-PR edits (and, in manual mode, `sends/outcomes.jsonl`) → propose rubric/template fixes | find-leads |

Mode column uses the `company.mode` names; an agent needs that mode or higher to run.

Confidentiality: rule 6 in the repo's agent instructions (`CLAUDE.md`) bans named prospects in issues. Instances running `sending.provider: manual` keep contact names in issues labelled `lead` — those issues are the CRM. Everywhere else the rule stands.

All agents above run in this template. See [Modes in the main README](../README.md#modes-how-much-is-switched-on) for what runs in each mode.

## Intelligence and content agents

These run in every mode. Each writes a file; its workflow opens the pull request or commits.

| Agent | Workflow | Writes |
|-------|----------|--------|
| competitive-signals | `weekly-competitive-signals.yml` | weekly competitor moves, committed to `docs/01-market-intelligence/signals/` |
| engineering-signals | `weekly-engineering-signals.yml` | competitor and research engineering moves (PR) |
| analyst-signals | `analyst-signals.yml` | market-narrative sweep (PR) |
| regulatory-monitor | `regulatory-monitor.yml` | regulator and framework changes for the ICP's verticals (PR) |
| cve-monitor | `cve-monitor.yml` | new vulnerabilities buyers will ask about (PR) |
| product-market-updates | `product-market-updates.yml` | own releases plus ecosystem news, with content angles (PR) |
| competitor-refresh | `competitor-refresh.yml` | verified edits to `competitive-landscape.md` (PR) |
| conference-tracker | `conference-tracker.yml` | `conference-tracker.md` with CFP deadlines (PR) |
| weekly-digest | `weekly-digest.yml` | the week's signals as at most three decisions (PR, chat summary) |
| blog-draft | `blog-auto-draft.yml` | one draft per run, following the content runbook (PR) |
| aeo-gaps | `aeo-monitoring.yml` | one `aeo-gap` issue per missed critical or high query, from results scored by `lib/aeo_score.py` |
| aeo-queries | `aeo-monitoring.yml` | a proposed `queries.yaml` on the first run (PR) |
| aeo-gap-remediation | `aeo-gap-remediation.yml` | one FAQ draft per `aeo-gap` issue (PR) |
| health-map | `health-map.yml` | `docs/04-marketing/health-map.md`, committed |
| pr-comment-resolver | `pr-comment-resolver.yml` | the change a reviewer asked for on an agent's PR, plus a reply |

## Checks on content

`claims-check` (`claims-check.yml`, `lib/claims_check.py`) reads every draft a pull request adds or changes against `docs/04-marketing/content-ops/claims-vetted.md` and fails when a draft says something the file does not clear. It is a model with no tools: it sees its instructions, the claims file and the draft, and each line it quotes is confirmed against the file.

## How agents run in CI

Every agent step goes through one action, [`.github/actions/sandboxed-agent`](../.github/actions/sandboxed-agent/README.md). The agent works as a separate Unix user on a read-only copy of the repo, can write only the paths its step names, has only the tools its step lists, and holds the model key and at most a search key. Provider keys, the CRM key and the GitHub token stay with ordinary workflow steps, which fetch inputs into `.agent-in/` before the agent runs and commit, open PRs and call the CRM after it. `lib/agent_outbox.py` is the step that turns what an agent left in `.agent-out/` into a pull request, issues or a comment.

`scripts/check_workflow_policy.py` runs in lint and fails any workflow that runs an agent another way. `sandbox-canary.yml` runs an agent that tries to break out and fails if anything gets through.

`judge-evals.yml` runs the two judges (`qualifier-critic`, `copy-evaluator`) on the fixtures in [`evals/`](../evals/README.md) and fails when a verdict changes. Each set carries a planted case, a FAIL that looks like a PASS. The heartbeat reports either workflow as stale if it stops running.
