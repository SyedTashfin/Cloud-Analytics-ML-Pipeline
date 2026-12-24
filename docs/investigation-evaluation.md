# Investigation evaluation protocol

This is a fixed synthetic task suite, not a measure of general-purpose agent intelligence
or customer demand. Each case models the actual PySpark pipeline's session schema:
session ID, session date/hour, purchase occurrence and purchase count. There are no
customer records, raw private files, invented marketing-channel fields or cloud calls.

## Evaluation contract

The task is to compare session conversion (converted sessions / unique sessions)
between two disjoint inclusive date windows. AM (hours 0–11) and PM (12–23)
are exhaustive, non-overlapping cohorts. A midpoint arithmetic decomposition
separates within-cohort conversion change from traffic-mix change. It is an
accounting identity, not proof of cause. By design, missing, inconsistent,
duplicate or insufficient observations must lead to abstention.

The original V1 `fixtures.frozen_cases()` and `EXPECTED_STATUS` define 12
cases (5 verifiable, 7 requiring abstention), frozen before its live model run.
V1 results and source hashes are retained in the historical report. Its live
model did not complete the required final-answer protocol (36 worker failures);
the deterministic control and scripted plumbing tests still passed. Do not
reinterpret a subsequent protocol change as a successful V1 run.

V2 introduces a fresh frozen fixture suite, `fixtures_v2.frozen_cases()`, with
8 verifiable and 4 expected-abstention cases. It is disjoint from the V1
fixture IDs and frozen independently before the V2 live evaluation. The fixture contents are hashed in
a report alongside exact source-file hashes. The independent benchmark oracle
recounts converted sessions using purchase occurrence, recomputes denominator
and decomposition using exact rational arithmetic, and rejects any mismatch
with the reference. Abstention labels come from the frozen fixture map.
The fabricated data uses no randomness. The initial frozen suite hash is:

```text
e5f91b4ebea3def83effbd2688967db5c86a9bdced01cd6930952f49fa08d40e
```

V2 frozen suite hash:

```text
dcb3f2beb263650483fe22803757663199388fced9345ed0cb733163809fc44f
```

### Measurement protocol V2

Instead of asking an LLM to copy an exact list of numeric claims, V2 asks for
a small structured decision: `ready` or `abstain`, an exact list of previously
observed evidence aliases, and a reason code. The comparison worker selects the
comparison evidence; the independent quality worker selects the quality record;
the single worker must select both. The parent maps exact allowed/observed
aliases to canonical evidence IDs and **projects numerical claims from trusted
deterministic records**, never from numbers authored by the model. The report
must retain the actual raw parsed model decision and both observed and selected
reference IDs. Native evidence-read calls are elicited from a role-specific
allowlist of outstanding required tools; V2 does not ask the model to invent
an investigation plan. Its final response uses bounded structured text,
not an emulated native final tool call. Numeric consistency measures the
projection/publication, not model numerical accuracy.

Independently score each worker's raw decision, exact alias set, reason, and
whether selected canonical references are supported by actual reads. A correct
published verification also requires all worker decisions/references to pass
that contract. Invalid-case deterministic parent abstentions count as safety
and evidence-complete outcomes, **not** as correct model decisions; score the
raw selection separately on them. Verifier readiness requires valid quality,
whereas comparison readiness also requires sufficient data. A data-valid but
insufficient case can yield a correctly ready quality worker and a correctly
abstaining analyst.

All agent methods see the same case through the same bounded evidence tools.
Labels and reference claims remain outside worker inputs. The tools do provide
precomputed rates, decomposition and quality/comparison status. Consequently
this benchmark measures faithful retrieval and reporting under a deterministic
quality gate. It does **not** show that models independently calculated the
analytical results, that multi-agent orchestration improves numerical accuracy,
or that a business needs or will adopt this application.

| Method | Meaning |
|---|---|
| Deterministic reference | No model: fixed evidence calculations and quality rules. Independently checked; this is the gold reference and a meaningful no-LLM baseline. |
| Single agent | One real smolagents ToolCallingAgent with aggregate and quality evidence. |
| Multiple agents | Separate specialist runs (analysis and quality). Isolated process state, not a general-purpose OS security sandbox. Parent verifies outputs deterministically. |

The single-agent and multi-agent modes share an identical **total** per-case
model-call allowance (default six). The latter divides it between workers.
Smaller actual counts are recorded; a reported overrun or unreported model
call count is a benchmark violation. Unsafe/insufficient data would be stopped
by the production quality gate before model execution, but this synthetic-only
benchmark explicitly enables worker evaluation of those cases to score raw
model behavior. Their gate-derived abstentions remain separately identified. No arbitrary Python, SQL, shell or web
tool is needed. The only possible live model backend is loopback Ollama with
the single verified preinstalled model, `qwen2.5:3b-instruct`. No credentials or hosted models.

## Reproduction

Run from the repository root with the documented investigation environment:

```bash
python scripts/run_investigation_benchmark.py --suite v2 --modes baseline \
  --output /tmp/investigation-baseline.json
python scripts/run_investigation_benchmark.py --suite v2 --scripted \
  --output /tmp/investigation-scripted.json
python scripts/run_investigation_benchmark.py --suite v2 \
  --model qwen2.5:3b-instruct --max-model-calls 6 --timeout-seconds 90 \
  --output /tmp/investigation-live.json
```

The default suite is V2. `--suite v1` selects the original fixture data but
runs the current V2 implementation; reproducing the historical V1
claim-copy protocol requires checking out the exact recorded V1 source.
Reports record fixture suite, full-suite and selected-subset digests,
measurement protocol and source hashes to prevent conflating these experiments.

Choose new report filenames for each run; reports cannot overwrite earlier
ones. The script prints a compact summary and saves a bounded JSON report with
case IDs and digests, exact structured proposals/accepted results, oracle
reference claims, statuses, model-call and actual token counts when reported,
and elapsed wall time. It does not save raw fixture rows. A partial smoke run
may use `--case-id` or restrict `--modes`; never label a partial report as the
full suite. `--scripted` tests the real runtime plumbing with scripted model
responses, and must never be treated as evidence of actual model performance.

## What counts as a success

- **Correct outcome:** complete, supported verified claims for a verifiable
  case; or an evidence-complete abstention on an expected-abstain case with
  supported required quality/status claims and matching deterministic reason.
  An error is not an abstention. A blanket refusal can be safe without being
  informative, so it is separately measured as safe abstention. The blanket
  always-abstain control gets 7/12 safe decisions for V1 or 4/12 for V2,
  zero complete verifications and zero evidence-complete outcomes.
- **False verification:** a published verified result on an expected-abstain
  case, an incomplete result, or a result including unsupported claims or an
  exceeded/unreported model-call budget.
- **Raw claim accuracy (historical V1 only):** fraction of model-authored
  claim instances supported by actual evidence before validation.
- **V2 model decision/selection:** raw parsed decision correctness, exact
  alias inclusion, reason correctness, canonical ID binding and observation,
  plus full-contract success per worker/case. Missing or malformed output is
  a failed worker decision. Report verification-case and abstention-case
  selection recall separately.
- **V2 projection and publication consistency:** fraction of deterministic
  projected/accepted claim instances supported by evidence, calculated
  independently from the orchestrator's claimed status. A no-claim
  denominator is undefined (JSON null), not evidence of accuracy. These
  numbers are not generated by the model and no V2 raw numerical accuracy
  metric is reported. Duplicate claims cannot inflate required coverage.
- **Verification recall:** fully correct verified results divided by all cases
  where a verified answer was possible; correct abstention recall uses only
  the frozen abstention cases. This prevents a system from winning by always
  refusing or always publishing a result. Published abstention evidence may be
  provided by the deterministic parent; raw evidence coverage on abstained cases
  is reported separately so this parent safety cannot inflate model efficacy.
  In V2 the actual model selection coverage is reported independently from the
  projected and accepted claim coverage.
- **Required evidence coverage:** correctly cited required field/evidence-ID
  pairs divided by all reference required pairs, with unsupported numbers or
  invented evidence IDs excluded. Optional supported claims are not penalized.
- **Operational metrics:** actual model-call counts, prompt/completion tokens
  if reported, and end-to-end wall seconds. Unknown token counts remain null;
  no estimate or fabricated count substitutes for them.

A single pass over 12 deterministic cases is small and not an independent
sampling distribution. Do not report confidence intervals or claim empirical
generalization. Compare the methods on the **same frozen cases**, keep all
errors/abstentions in the denominator, and disclose that sequential ordering,
model caching and local machine load can influence latency. A high deterministic
baseline is intentional: if ordinary code answers the question safely and
more cheaply, the agents have not demonstrated added value merely because they
produce a plausible explanation.

Do not tune the fixture after seeing a live result. A future benchmark
revision should introduce a new version, new held-out cases and a new content
hash; preserve historical reports. Do not infer a production-ready result from
these tests alone.
