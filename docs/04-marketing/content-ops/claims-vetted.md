---
title: "Vetted claims"
description: "The product claims you've agreed to stand behind. Agents use only these."
owner: ""
status: template
last_reviewed: "2026-11-30"
---

# Vetted Claims

These are the product claims you've agreed to stand behind. Agents use only these; anything else gets flagged for a person to check. In practice, a draft wraps any other claim in a `> CLAIM TO VERIFY:` block and lists it at the top of the pull request.

> **SETUP NOTE:** Until you fill this in and delete this note, agents won't draft content. That's on purpose. A wrong claim here turns into a wrong claim in published content, so add only claims you're willing to defend in public, and have someone technical check each line before you delete this note.

## How to add a claim

- One claim per row. Short, declarative, unambiguous.
- Every claim should be defensible from a published source (your docs, README, press release) or an internal doc in `docs/`. If it lives only in someone's head, it doesn't go here.
- Compliance claims cite the certification actually held, or are phrased as "designed for X" + "not yet certified."
- Customer/partner names require a linkable public reference (press release, joint announcement) AND per-piece approval — note that in the Conditions column.

## Vetted claims

| Claim | Source | Added | Conditions |
|-------|--------|-------|------------|
|       |        |       |            |

## What agents check with a person first (defaults, edit to fit)

- Specific performance numbers (latency, throughput, accuracy) — these change; require technical-owner sign-off per piece
- Specific compliance certifications — only certifications actively held
- Customer or partner names — only publicly referenceable ones, with per-piece approval
- Pricing or commercial terms
- Roadmap items — never write about unreleased features

## Retired claims

When your positioning changes (a pivot, a product line you've wound down, a corrected error), put the retired phrases here so agents stop using them, even when they're still technically true. Don't publish anything on this list. Keep this list in sync with any CI checks on your public site.

| Retired phrase | Why | Say instead |
|----------------|-----|-------------|
|                |     |             |

## Claims about competitors

Any claim about a competitor requires:

1. A citation to the competitor's own source (docs, changelog, pricing page, official blog, public benchmark)
2. The access date, written inline
3. Phrasing as "as of [date], [Competitor] [does/doesn't] [thing] per [their docs]"

If you can't cite it, don't write it. A claim about someone else's product that turns out wrong is hard to walk back.

## When an agent wants to make a claim that's not on this list

Wrap the sentence(s) in the draft:

```
> **CLAIM TO VERIFY:** [exact claim] — [why you believe it's true / source if any]
```

The PR description must list every CLAIM TO VERIFY block at the top so the human reviewer can resolve them.
