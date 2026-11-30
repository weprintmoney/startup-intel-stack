---
title: "Market intelligence"
description: "Who you sell to and why you win: positioning, ideal customer profile, buyer personas, competitors and weekly signals."
owner: ""
status: template
last_reviewed: "2026-11-30"
---

# Market intelligence

This folder holds who you sell to and why they'd pick you. Every agent that writes about your company or scores a lead reads from here, so it's the most important folder to get right.

## What lives here

| File | What it holds | Where it comes from |
|---|---|---|
| `positioning.md` | How you describe what you do and for whom: your main value points, your customer segments and a one-line summary | Created by `/gtm-init` for you to correct |
| `icp.md` | Your ideal customer profile (ICP): the kind of company and buyer you're best for, and the reasoning behind it. The hard numbers (company size, regions and so on) live in `company-profile.yaml`; this file explains them. | Created by `/gtm-init` |
| `buyer-personas.md` | For each buyer title: the job they're trying to get done, their pains, their likely objections and what gets their attention | Created by `/gtm-init` |
| `competitive-landscape.md` | Who else your buyers consider, drawn from the `competitors:` list in `company-profile.yaml` and their public pages | Created by `/gtm-init` |
| `signals/` | Dated notes from the weekly market, competitor and engineering scans | Written by the scheduled signal workflows |

If you haven't run setup yet, these files don't exist and other docs that mention them will point at nothing. That's expected until you run `/gtm-init`.

## Your first step

Run `/gtm-init`, then read `positioning.md` closely and correct it. The ICP and personas build on it, so it's worth getting right first.

When you change positioning later, add a dated entry to the [decision log](../06-operational/decision-log/README.md) so everyone (people and agents) can see what changed and why.
