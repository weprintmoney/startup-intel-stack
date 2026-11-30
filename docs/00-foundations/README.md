---
title: Foundations
description: Where to start. The cookbook for building one piece at a time, and the two papers behind this template.
owner: charlcye
status: approved
last_reviewed: 2026-11-30
---

# Foundations

**Prefer to build than read? Start with the [cookbook](./cookbook/README.md).** Each recipe adds one capability to a repo you already have: a prompt to paste, what you should have afterwards, and a check to run.

If you'd rather understand the thinking first, the two papers in this folder describe the framework this template follows. They explain why the repo is shaped the way it is: why the folders are numbered by topic, why every doc starts with the same few fields (owner, status, last reviewed), why agents' work is scored against a written checklist before a person sees it, and why agents get more freedom only after they've shown they can be trusted with it.

| Paper | What it is |
|---|---|
| [Context, Loops, Graphs](./context-loops-graphs.md) | The framework paper. It describes three levels: one checked place for what your company knows (level 1), at least one repeating job built on it, such as finding and contacting leads (level 2), and a coding setup that improves itself (level 3). Each level is worth having by itself. Skip one and the agents sound sure of things that aren't true. |
| [The Coding Harness](./the-coding-harness.md) | The companion paper. It walks through building all three levels step by step, naming the workflows, safety checks and readiness tests for each step. This template ships levels 1 and 2; the paper covers all three. |

## How this template maps to the papers

- **Level 1 (one checked source of truth)** is the `docs/` tree in this repo, plus `company-profile.yaml` and `CLAUDE.md`. These match the first steps of level 1 in *The Coding Harness*.
- **Level 2 (repeating jobs)** is the `agents/` pipeline plus the content workflows in `.github/workflows/`. These match the first three steps of level 2.
- **Level 3 (the coding setup)** isn't switched on in this template. It's a reference design to read under [`../../examples/agent-ops-skeleton/`](../../examples/agent-ops-skeleton/). Build your own from it once your level 2 jobs are running steadily.

The papers explain why. This template is one working example. Adapt it freely.

## Then open a skeleton

Once you've read the papers, look at one of the reference skeletons under [`../../examples/`](../../examples/):

- **A fuller level 2** in [`../../examples/sales-ops-skeleton/`](../../examples/sales-ops-skeleton/): the complete outbound sales pipeline with 23 workflows, a pause switch, routing for contacts in the EU, a sender-reputation monitor and tests for the scoring agents. It goes further than this template's own [`../../agents/`](../../agents/) pipeline.
- **Level 3** in [`../../examples/agent-ops-skeleton/`](../../examples/agent-ops-skeleton/): the coding setup end to end, from a ticket coming in through a written spec, the code change, two independent reviews and a final score, to a record of how much each agent is trusted and a regular look back at what went wrong.

[`../../examples/README.md`](../../examples/README.md) has a table that maps each step in *The Coding Harness* to the workflow, agent prompt or code file that does it. It's useful when you want to jump straight to the file behind one step.
