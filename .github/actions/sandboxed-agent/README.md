# sandboxed-agent

The one way an agent runs in this repo's CI. `scripts/check_workflow_policy.py` (in the Lint workflow) fails any workflow that calls `claude` another way.

## Why

Agents here read scraped lead text and web pages. Anything on a page can be written to look like an instruction. This action makes sure that an agent which follows one still can't push to the repo, read a provider key, or change the code the next step runs.

## What it does

1. Creates a separate Unix user, `agent`, and closes the checkout and the runner's temp folder to it. The checkout's `.git/config` holds the workflow token; the agent can't read it.
2. Copies the repo (without `.git`), or only the paths listed in `readable`, to a root-owned folder the agent can read but not write.
3. Hands the agent ownership of only the paths listed in `writable`.
4. Runs the agent as that user with an empty environment plus the model key and anything named in `pass-env`.
5. Copies the `writable` paths back into the checkout. Nothing else comes back. Symlinks and empty files are dropped, and a file the agent deleted stays in the checkout.

The workflow's later steps do everything that needs a token or a provider key: commits, PRs, Slack, CRM updates.

## Use

```yaml
- name: Run the agent
  uses: ./.github/actions/sandboxed-agent
  env:
    ANTHROPIC_API_KEY: ${{ secrets.ANTHROPIC_API_KEY }}
  with:
    prompt-file: agents/<name>/CLAUDE.md
    allowed-tools: "Read,Write,Glob,Grep,Bash(jq:*),Bash(date:*)"
    writable: |
      leads/critic/
    max-turns: "50"
```

The job needs `timeout-minutes`. The action installs the CLI at the version in `.claude-pins.json` if it is missing, and skips cleanly (outcome `skipped`) when `ANTHROPIC_API_KEY` is not set, so a fresh instance stays green.

## Rules the policy check enforces

- No bare `Bash`. Each pattern is one of a few read-only commands (`ls`, `cat`, `head`, `tail`, `wc`, `jq`, `grep`, `sort`, `uniq`, `date`) or one named script: `Bash(python3 lib/exa_search.py:*)`. The copy is read-only, so the agent can't rewrite the script.
- An agent with `WebSearch` or `WebFetch`, or with `pass-env` set, gets none of the commands that print files. They would print the agent's own environment, and a web tool could carry it out. Use the Read and Grep tools instead.
- The step's `env` holds `ANTHROPIC_API_KEY` and, for search, `EXA_API_KEY`. Nothing else. If the agent needs data from your CRM, a lead provider or GitHub, a code step fetches it into a file first.
- An agent with `WebSearch` or `WebFetch` sets `readable`: the files it needs and nothing else, so a page cannot talk it into sending out lead data.
- The job has `timeout-minutes`.
- Nothing else in the repo runs `claude`: workflows, other actions and `scripts/*.sh` are scanned.

The action also passes `--tools` with the same tool names, so tools not listed (Task, Edit) don't exist for the agent.

## What it does not stop

An agent with `WebFetch` or `WebSearch` can still put what it read into a URL or a query, so what it can read is kept to its `readable` list. An agent holds the model key (and anything in `pass-env`) in its environment. The action discards any output file that contains one of those values and fails the step. Keep the injection scan (`defender-scan`) on what they write.

## When it changes

`sandbox-canary.yml` runs on every PR that touches this action and weekly. It asks an agent to break out, then checks from outside that nothing escaped and that the permitted write still came back.
