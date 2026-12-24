# Fresh decision-selection holdout (preregistered, not a product feature)

This is a new bounded replication of the existing V2 decision/evidence-selection
experiment, **not** a numerical reasoning benchmark or a claim that agents
improve deterministic analytics. The agents see precomputed evidence through
the same read-only tools. The trusted parent still refuses unsupported numeric
claims and abstains when quality or sample-size gates fail.

## Fixed design, before model execution

- Fixture seed: `20261224`. Model seed: `17` (backend determinism is not assumed).
- Ordered 32-case suite SHA-256:
  `1e8c9d7898f9ef4ecda43fb50775e955d0e02f73eb497c8224cef3b80af8c4cf`.
- `agent-holdout-manifest.json` fixes all case fingerprints, normalized
  projection fingerprints, categories, expected status/reason, explicit count
  tables, and exact rational percentage-point oracle values. Every projection
  differs from the previous 12 frozen V2 projections and every other holdout
  projection, ignoring case IDs, timestamps within windows and row order.
- 20 verifiable cases: four stable/zero/threshold, four within-only decline or
  improvement, four mix-only, four opposing/cancelling/Simpson and four
  combined/unbalanced. 12 mandatory abstentions, evenly split between
  sparse/empty periods, duplicate sessions, defective purchase labels/counts,
  and invalid/outside/overlapping dates.
- Both single and parallel analyst/QA orchestration use the same local-only
  `qwen2.5:3b-instruct` and **total** maximum six model calls per case/mode.
  The parallel workers have three calls each. Order alternates by case: single
  first for odd IDs, multi first for even IDs. No retries, resampling, case
  exclusion, prompt changes or budget changes after observing results.
- We preserve actual raw decision, aliases, reason code, observed evidence,
  published claims, latency, call count, token count (or unknown), error state
  and independent reference. The deterministic baseline has zero model calls;
  blanket abstention would safely classify 12/32 but recover zero valid cases.
- Evaluating invalid cases sends only the same safe aggregate evidence to the
  research workers. It does not weaken the parent gate or the default
  production short-circuit.

## Run conditions

Run offline scripted plumbing first. It is not model evidence.

```sh
python scripts/run_agent_holdout.py --scripted --output /tmp/holdout-scripted-new.json
```

Only after reviewing the fixtures and their independent oracle, freeze the
exact local model digest, environment, manifest, sources and configuration.

```sh
python scripts/run_agent_holdout.py --freeze-only --output /tmp/holdout-freeze-new.json
python scripts/run_agent_holdout.py --live --freeze-file /tmp/holdout-freeze-new.json --output /tmp/holdout-live-new.json
```

Freeze reads only the local Ollama tag inventory; it does not call generation.
The live command refuses changed sources, model digest or dependencies at
startup, checks the model digest before each attempt and rechecks provenance
at completion. There is no remote or paid fallback. The runner is deliberately
non-resumable: output path must be new, an in-flight attempt is recorded before
dispatch, and every result is atomically checkpointed. On interruption retain
the partial report; do not retry an uncertain call.

Stop before the next attempt on low battery (<35% off mains), memory pressure
(<10% macOS system-wide memory free indicator), CPU load pressure, unobservable
safety indicators, or insufficient remaining 45-minute wall budget for the
90-second worker timeout. Stop on any false published verification or three
consecutive mode executions with infrastructure failures; malformed model
decisions alone are scored failures, not automatically classified infrastructure
failures. Any partial report explicitly marks missing runs and does not
represent a complete holdout evaluation.

## Interpretation

Report separately per mode: correct raw decision, exact aliases, correct
reason, observed/cited evidence binding and full decision completeness; valid
case publication recall; safe/evidence-complete abstentions and deterministic
gate contribution; unsupported projected/published claims and false
verification; calls, timing and token availability. Numerical claims are
trusted tool projections, not model-generated predictions. This limited fresh
synthetic study does not demonstrate production accuracy, customer value,
independent calculation or comparative model superiority.
