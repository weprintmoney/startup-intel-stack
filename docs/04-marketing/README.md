---
title: "Marketing"
description: "Content and visibility: the vetted-claims list, content drafting, answer-engine monitoring, launch playbook and site messaging."
owner: ""
status: template
last_reviewed: "2026-11-30"
---

# Marketing

This folder holds your content work and how you show up when people search.

## Answer-engine optimization, in plain words

More buyers now ask an AI tool like ChatGPT or Perplexity a question instead of searching. Answer-engine optimization (AEO) means making sure that when someone asks a question your product answers, those tools mention you and get it right. This repo checks a list of questions you choose against answer engines on a schedule (ChatGPT and Perplexity if you add their keys, or a search-based stand-in if you don't), records whether you were mentioned, and flags the gaps worth writing about.

## What lives here

| File or folder | What it holds |
|---|---|
| [`content-ops/claims-vetted.md`](content-ops/claims-vetted.md) | The product claims you've agreed to stand behind. Agents use only these. `/gtm-init` creates it empty, and agents won't draft content until you fill it in. |
| `content-ops/` | The content drafting runbook, reference docs (topics, format rules, frontmatter fields) and drafts in progress |
| `aeo/queries.yaml` | The questions to check against answer engines. Start by copying [`aeo/queries.example.yaml`](aeo/queries.example.yaml). |
| `aeo/` (dated files) | Results from each answer-engine check: which questions mentioned you, on which engines, and what changed |
| [`launch-playbook.md`](launch-playbook.md) | A launch checklist with roles, go/no-go points and message templates. Copy it into a dated plan for each launch. |
| [`site-messaging-map.md`](site-messaging-map.md) | A checklist for each page of your website: who it's for and what it needs to say |

Content and answer-engine checks run in every mode, including `docs-only`. They never touch contact data.

## Your first step

Fill in [`content-ops/claims-vetted.md`](content-ops/claims-vetted.md) with claims you can back up, and delete its setup note. Then copy `aeo/queries.example.yaml` to `aeo/queries.yaml` and replace the example questions with ones your buyers ask.
