# Release evaluation

Run the following from the project root. Use a distinct release ID for every
model, prompt, tool or threshold change. Archive the Git SHA and model version
with each release. Keep traces in the ignored .eval-lab directory. Traces
can contain excerpts and reviewer files are private. Never commit these files.

## Replay a release and test a proposed change

```sh
python -m eval.lab run control .eval-lab/a.json --threshold 85
python -m eval.lab run strict .eval-lab/b.json --threshold 95
python -m eval.lab compare .eval-lab/a.json .eval-lab/b.json
```

The last command should exit 1 on the bundled 40 tickets. The stricter cutoff
loses two links. Trace 6 points to ticket 5 at about 94.34, below 95.
Trace 8 scores about 85.71 against 7. Both were correct links at 85.
Recall falls from 5/15 to 3/15 while precision stays at 100%. Keep 85 as
the default. This small curated replay demonstrates a failure mode, not
production performance. The original evaluation isolates the matcher using
expected issues. The release lab instead feeds actual extraction outputs to
RapidFuzz, without the optional embedding stage. Linking to an incorrect group
costs one false positive and, when a correct link was expected, one false negative.

To debug, find each regression case in traces and inspect method, extraction
duration, candidate vs. reference, nearest index, similarity and linked index.
Add sanitized, independently reviewed failures to a new version of the gold set
and replay both versions of the software against it. Revisit the fixture-specific
counts in tests/test_release_eval.py when intentionally changing the fixture.
A changed dataset, judge or rubric invalidates a paired comparison. A metric drop
or a new case failure blocks the comparison, even if other cases improved.

## Use Gemini and calibrate the judge

Only use approved tickets. Explicit hosted flags send ticket content to Gemini.
Set GEMINI_API_KEY privately, plus the model ID variables used below. Use pinned
versions and preferably a separate judge. The default local command sends nothing.

```sh
python -m eval.lab run trial1 .eval-lab/trial1.json --model "$MODEL_A" --judge "$JUDGE_MODEL"
python -m eval.lab run trial2 .eval-lab/trial2.json --model "$MODEL_B" --judge "$JUDGE_MODEL"
python -m eval.lab compare .eval-lab/trial1.json .eval-lab/trial2.json
python -m eval.lab queue .eval-lab/trial1.json .eval-lab/ballot.csv
```

Have two reviewers independently copy the blinded ballot and enter a stable
reviewer alias and 1 for acceptable or 0 for needs revision in each row.
Check feature, symptom, factual support and category against the source and
reference. Do not edit IDs. Reject unsupported details. Have a third reviewer
adjudicate ties in a separate copy, leaving unrelated rows blank. Keep votes
independent of model scores. A case ID binds the ticket and candidate output.
Repeat labeling for changed outputs.

```sh
python -m eval.lab calibrate .eval-lab/trial1.json .eval-lab/one.csv .eval-lab/two.csv
```

The rubric gives one point per criterion. Calibration selects the most accurate
cutoff from 1–4, favoring stricter cutoffs on ties. Duplicate groups stay together
in a fixed hash split. Held-out agreement and disagreement IDs are reported
separately. Incomplete labels exit nonzero. Both splits need both classes.
A tiny or imbalanced sample cannot establish reliability. A passing regression
comparison does not imply calibrated agreement. Inspect errors before deployment.

## Connect offline results with observed PM reviews

Set EVAL_RELEASE to the tested release ID **before ingesting new items**, using
the same extraction model and settings. Leave it blank to disable capture.
Use letters, digits, dots, underscores and hyphens, starting with a letter or digit.
The ID is operator-assigned. Verify that the deployed configuration matches.
Existing items and later duplicate merges retain their original attribution.

In Backlog review, expand Record extraction quality. Record whether the issue
and category were usable as written and enter actual editing seconds (zero
if none). This is independent of RICE approval and Jira sync. One decision per
tracked item is stored in SQLite. Use a private deployment with trusted reviewers.
Export the CSV from Quality & guardrails to .eval-lab/reviews.csv. Include the
matching run for every release in that export.

```sh
python -m eval.lab outcomes .eval-lab/reviews.csv .eval-lab/trial1.json .eval-lab/trial2.json
```

The join uses release, review_id, accepted and edit_seconds. Review IDs must
be unique. Compare offline scores with acceptance and median self-reported edit
time. No reviews yields null. Review counts exclude unreviewed items. Compare
similar cohorts and observation windows. This descriptive join does not prove
causality, time savings or predictive validity.

