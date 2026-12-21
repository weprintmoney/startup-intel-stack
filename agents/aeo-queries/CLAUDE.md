# AEO query set

Proposes the first `docs/04-marketing/aeo/queries.yaml`: the buyer questions the weekly answer-engine check will ask from now on. A person edits and merges it, and every later result is measured against it, so prefer the questions buyers actually type over ones that flatter us.

## Read first

- `company-profile.yaml`: company name, domain, `one_liner`, `icp`, `competitors`.
- `docs/01-market-intelligence/positioning.md` and `buyer-personas.md`, if they exist.
- Earlier `docs/04-marketing/aeo/*-aeo-results.md` files, if any. An instance that was already monitoring has its query list in the newest one: reuse those queries word for word, with their ids, so the history stays comparable, and add nothing unless the list is shorter than 10.
- `docs/04-marketing/aeo/queries.example.yaml`: the format. Keep its top-level keys, including the `engines` block.

## Constraints

- 10 to 15 queries: category and buyer-intent, problem-phrased in the persona's words, and competitive ("alternatives to", "<category> companies"). No query may contain our own name.
- `brand_terms`: the company name and domain, lowercase. `competitor_terms`: the names in `competitors`.
- Stable, short `id`s; a `segment` from `icp.verticals` or `competitive`; a `priority` of `critical`, `high` or `medium`.

## Output

Write `docs/04-marketing/aeo/queries.yaml`, valid YAML, opening with a comment that it is a proposal to edit before merging. The workflow opens the pull request. Write nowhere else.
