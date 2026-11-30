---
title: "Cold-start exercise"
description: "A 45-minute test of whether someone new can run this repo without asking you anything."
owner: ""
status: approved
last_reviewed: "2026-11-30"
---

# Cold-start exercise

Before you hand this repo to a colleague, try this 45-minute exercise with them. They work through three short tasks on their own while the person who set the system up stays quiet and answers questions only at the end. Nobody passes or fails. What you're after is a list of "things I couldn't find," and that list becomes your next round of docs fixes.

Do the three tasks in order. Keep notes as you go: anything you had to guess, anything the docs didn't answer, anything that took longer than it should have.

## 1. Trace (15 min)

Yesterday a lead was added to the CRM (your customer database) with the status `enrolled`. Name every file that led to that: the workflow that scored the lead, the workflow that wrote it to the CRM, the rubric or schema each one checked against, and the exact condition that moves a lead from "scored" to "added to the CRM."

Write down the files in the order you found them, and how you found each one (a search, a README, a workflow's own comments).

## 2. Run (15 min)

Start the data-validate check against all of the repo's data files. It only reports; it never blocks anything.

```bash
gh workflow run data-validate.yml
```

Read the run summary. Write down, in your own words, what it checked and why someone would want to know the answer.

## 3. Fix (15 min)

The night before, the person who set the system up plants one bug on a branch, picked from this list:

- a wrong workflow filename in the "reads/writes" section of an agent's instruction file (`agents/<name>/CLAUDE.md`)
- a `MONITORED` window in `lib/heartbeat.py` changed from its real value to something implausible
- a misspelled secret or repo-variable name in a workflow's `env:` block

Find it and fix it with a pull request (branch, commit, pull request), following whatever merge habit your team uses. Don't ask what the bug is. Find it the way real drift shows up: something a doc says that the workflow file doesn't back up.

## Afterwards

Go through your notes together. Write down everything you couldn't find, could only find by asking, or had to dig hard for. That list matters more than how fast anyone finished. Give it to whoever looks after the docs, and turn each item into one small fix.
