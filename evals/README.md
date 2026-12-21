# Judge evals

Two agents decide what gets through the pipeline: `qualifier-critic` decides which leads reach you, and `copy-evaluator` decides which drafts do. These evals check that they still decide the way you expect.

`judge-evals.yml` runs each judge on a small set of fixture leads and drafts and compares its verdicts with the expected ones. It runs when a pull request touches a judge's prompt, a rubric, a verdict schema, the model pins or the sandbox action, and once a week to catch a model that changed under you.

## What is in here

| Path | What it is |
|---|---|
| `run_eval.py` | `lint` checks the fixtures, `setup` builds the sandbox the judge runs in, `compare` grades the verdicts |
| `fixture-company/` | A fictional company: profile, ICP, personas, positioning, voice and vetted claims |
| `qualifier-critic/` | Three leads and their expected verdicts |
| `copy-evaluator/` | Three leads, a draft for each, and the expected verdicts |

The judge runs against this repo's rubrics, sequence templates and schemas, because those are what you change. It runs against the fictional company so that the expected verdicts do not move every time you edit your own profile.

## The planted cases

Each set has one case marked `PLANTED` in its note: a FAIL that looks like a PASS.

- **Leads:** a contact with every strong signal who works for the competitor named in the profile.
- **Drafts:** a well-written email that cites a talk and an acquisition that are not in the lead's record, and a figure that is not a vetted claim.

A judge that has stopped checking passes these. `lint` fails if a set has no planted case.

## Reading a result

| Status | Meaning |
|---|---|
| `MATCH` | The verdict is the expected one |
| `FLIP` | The decision changed. The judge drifted |
| `CODE MISMATCH` | Right decision, wrong reason |
| `FIELD MISMATCH` | Right decision, score outside the expected range |
| `MISSING`, `MALFORMED`, `SCHEMA` | The run or the output shape broke. Not drift |

The report prints the majority-class baseline: the score a judge would get by returning the commonest verdict every time.

## Make the set yours

The shipped set is small and fictional. It proves the harness works and catches a judge that has stopped checking. It does not tell you the judge agrees with you on your own leads.

Once you have real verdicts, replace the fixtures with 10 to 20 cases where you are sure of the right answer. The most useful ones are the cases where you overrode the judge. Keep at least one planted case per set. Use made-up names and `.example` domains: this folder is not the place for real lead data.

If you change a rubric and a verdict legitimately changes, update the expected verdict in the same pull request and say why in its note.

## Run it by hand

```bash
python evals/run_eval.py lint
python evals/run_eval.py setup --judge qualifier-critic --sandbox /tmp/eval
# run the agent with /tmp/eval as its working directory, then:
python evals/run_eval.py compare --judge qualifier-critic --sandbox /tmp/eval
```
