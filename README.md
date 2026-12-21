# Startup Intel Stack

A free starter kit your engineers can copy. It keeps your company's story in one checked place and runs the repetitive sales and marketing work on top of it, with a person approving everything before it goes out.

It's built for early-stage companies with a small team: a founder or executive who wants sales and marketing (often called go-to-market, or GTM) to run more steadily, and an engineer who can set it up in a GitHub repo with Claude Code and GitHub Actions.

## Start here

**Leading the team?** Read [What this is](#what-this-is) below, then hand this repo to an engineer. You'll be asked a few questions about your company during setup, and you approve everything the system drafts.

**Want one piece at a time?** Start with the [cookbook](docs/00-foundations/cookbook/README.md). Each recipe adds one capability to a repo you already have: a prompt to paste, what you'll have afterwards, and a short check that it works. You don't need the rest of this repo.

**Setting up the whole thing?** Go to [Getting started](#getting-started).

## What this is

**One shared source of truth.** Your positioning (how you describe what you do and for whom), your ideal customer profile (ICP: the kind of company and buyer you're best for), buyer personas, roadmap, brand voice, sales playbook, pricing and email templates all live in `docs/`. Every agent reads from there, so they all tell the same story.

**Repeating jobs built on top of it:**

- **Outbound sales** that finds leads, drafts emails written for each person, watches whether your email is reaching inboxes, and keeps a light stay-in-touch email going to people who didn't reply.
- **Search and answer-engine visibility.** It watches how you show up in search results and in AI answer tools like ChatGPT and Perplexity (answer-engine optimization, or AEO), finds the gaps and drafts content to fill them.
- **Launch playbooks** for planning a product launch.
- **Intelligence that lands in Slack:** your market, competitors, engineering news and analysts, plus monitors for new regulations and for newly published security flaws (CVEs: publicly listed software vulnerabilities) that touch your product.
- **Conference tracking,** including calls for speakers (CFPs), with draft submissions already written.

**A coding setup to study.** The [`examples/agent-ops-skeleton/`](examples/agent-ops-skeleton/) folder shows how agents can take a ticket through a written spec, a code change and review, then look back at what went wrong. It's a reference design to read, not something switched on in this template.

## How it's built

This repo is a template: you make one copy per company. Everything specific to your company lives in `company-profile.yaml`. The docs in `docs/` are the single source of truth that every agent reads. Agents run on a schedule in GitHub Actions and save their work back to the repo as dated files or as pull requests for you to review.

The system comes in three levels, and each one is worth having by itself:

| Level | What it is | In this template |
|-------|------------|------------------|
| **Level 1: the source of truth** | Your company's story in one checked set of docs | Runs |
| **Level 2: repeating jobs** | Sales, marketing and research jobs that read those docs | Runs |
| **Level 3: the coding setup** | Agents that help build and maintain the product itself | A reference design to read |

## What you get

| Piece | What it does | Where it lives |
|-------|--------------|----------------|
| **Level 1: docs** | Positioning, messaging, ICP, personas, brand voice, sales playbook, email templates, a pricing skeleton and a decision log | `docs/01-` through `docs/06-` |
| **Level 1: content** | Drafts blog and help articles, watches for answer-engine gaps and competitor moves, and checks the health of your topic groups | `docs/04-marketing/` and workflows |
| **Level 2: sales pipeline** | Finds leads (from Apollo, public pages through Apify, or your own spreadsheet), removes duplicates, filters (optionally by city or region), finds email addresses (Prospeo, Apollo or Hunter), builds a profile of each company, scores each lead against a written checklist, drafts emails and checks the copy. A person approves by merging a pull request before any email goes out. With `sending.provider: manual`, you get a copy-paste packet and one GitHub issue per lead instead, and a person sends. | `agents/`, `lib/`, `.github/workflows/` |
| **Level 2: feedback loop** | Once a month, an agent looks at the edits you made before approving emails and suggests changes to the checklists and templates | `.github/workflows/feedback-loop.yml` |
| **Level 2: judge evals** | Tests for the two scoring agents: fixture leads and drafts with known right answers, including cases built to fool a judge that has stopped checking | [`evals/`](evals/) and `judge-evals.yml` |
| **Level 3: coding setup (reference)** | Ticket to spec to code change to review to score to pull request, plus a regular look back at what broke. Not switched on in this template. | [`examples/agent-ops-skeleton/`](examples/agent-ops-skeleton/) |
| **Background reading** | The cookbook and the two papers behind this template | [`docs/00-foundations/`](docs/00-foundations/) |
| **Setup** | A guided interview that reads your existing docs, or your website and public posts, and drafts the docs for you to correct | `/gtm-init` |
| **Product feedback** | Turns a demo or advisory conversation into a memo for the founder: who uses the product and how, a staged plan with an honest read on what's defensible, the market around it, and options to consider | `/call-to-product-feedback` |

## Modes: how much is switched on

Set `mode:` in `company-profile.yaml`. Agents check the mode and skip anything above it. Each mode includes everything in the one before it.

| Mode | What runs | What you need |
|------|-----------|---------------|
| `docs-only` | Positioning, ICP, personas, brand voice, decision log, weekly market and competitor signals, content, answer-engine monitoring | `ANTHROPIC_API_KEY` |
| `find-leads` | Adds the lead pipeline: find, remove duplicates, filter, find emails, profile each company, score against your checklist. You get a list of qualified leads; it writes no outreach. | Also a contact source: `APIFY_API_KEY` (public LinkedIn pages, Google Maps, job postings; see `apify_sources`), `APOLLO_API_KEY`, **or** a contact list you export yourself. For email addresses: `PROSPEO_API_KEY` (LinkedIn profile to verified email), Apollo, or `HUNTER_API_KEY` |
| `find-and-draft` | Adds drafted outreach for qualified leads in an approval pull request, and sends what you approve there | Also an email provider key (`RESEND_API_KEY`, `SENDGRID_API_KEY` or `MAILGUN_API_KEY`) and a `send_domain`, **or** `sending.provider: manual`: no key and no send domain. Merging the approval pull request then produces a copy-paste packet and one GitHub issue per lead, and a person sends. |

**Nothing is emailed without your approval, in any mode.** Drafts go to a branch and open as a pull request, and the sending job only reads what you've merged.

Older copies may still use `stage:` with `pre-seed`, `seed` or `series-a`. Those still work and map onto the three modes above, in order.

## What it costs to run

It's built to keep working when optional keys are missing:

- **Minimum:** an Anthropic API key only (about $30 to $100 a month). Signals, content drafts and doc upkeep all work.
- **Recommended once you're sending:** add Resend (free tier, capped at 100 sends a day) and Exa (adds detail to signals).
- **Optional:** Apify (finding leads on public pages; you pay per run), Prospeo (LinkedIn profile to verified email; free tier, then per email), Apollo (leads and emails), Hunter (email finding), and a CRM (your customer database: Attio or Airtable, connected through `lib/`). With no email provider, `sending.provider: manual` costs nothing to send.

## Getting started

1. Create your repo from this template, and keep it **private**: it will hold lead data.
2. Open the repo in Claude Code and run `/gtm-init`.
3. Answer the interview, or point it at your website and public posts so it can draft answers for you.
4. Add the secrets it lists, merge the setup pull request, and the scheduled jobs take it from there.

## Secrets

See [SECRETS.md](SECRETS.md). Only `ANTHROPIC_API_KEY` is required. Everything else is optional, and workflows skip cleanly without it.

## Before you hand this off

When someone new is about to take over the repo, run the [cold-start exercise](docs/cold-start-exercise.md) with them first. It's 45 minutes, and the list of things they couldn't find tells you which docs to fix.

## Staying in sync with this template

Fixes and new features land in this template first, and your copy pulls them down. If you improve an agent in your copy, send the general part of the change back here so every copy benefits. Your company's own content (`company-profile.yaml`, your drafted docs, `leads/`) stays in your copy.

### Upgrading an existing instance

If your copy predates the agent sandbox (see [`SYNC.md`](SYNC.md) for what each sync brought), pull the template and then do these once:

1. **Keep your own edits to prompts.** Prompts that lived inside workflow files moved to `agents/<name>/CLAUDE.md`. If you had edited one in a workflow, carry the edit into its file.
2. **Move your own agent workflows onto the action.** Lint now fails any workflow that runs the agent CLI directly. Follow [`.github/actions/sandboxed-agent/README.md`](.github/actions/sandboxed-agent/README.md): the agent writes files, and a step with the token publishes them.
3. **Add an `engines:` block to `docs/04-marketing/aeo/queries.yaml`** and set `engines.openai.model`. See `queries.example.yaml`. Without it the OpenAI engine is skipped with a warning.
4. **Check `.claude-pins.json`.** It names the model each role runs on. Change a role there, not in a workflow.
5. **Run `sandbox-canary.yml` by hand** and read its result before trusting the rest. It is the only proof that the sandbox holds in your copy.
6. **Expect the first run of each workflow to be its first real run.** Watch one of each before relying on the schedule.

`NVD_API_KEY` is no longer used. Agents hold no provider keys, so any secret you had added for an agent to call a service directly now belongs to a workflow step.

## Rules the workflows enforce

These protect the people you contact and your sender reputation, so every workflow applies them:

1. A person approves (by merging a pull request) before anyone gets a first email.
2. Every send is checked against the unsubscribe and do-not-contact list.
3. A contact's emails stop the moment they reply.
4. Sending stops when the `SEQUENCES_PAUSED` switch is on, and never goes over the daily cap.
5. Email never goes out from your main domain. Use a separate sending subdomain or domain, so a problem there can't hurt your everyday email.
6. No prospect names go in any public or shared repo. Lead data stays in your private copy.

## License

MIT. See [LICENSE](LICENSE). Copy it, adapt it, and use it in your own company.
