# ADR 0001 — Evidence-bound conversion investigations

**Status:** accepted for a bounded prototype; promotion to a public demo is conditional on evaluation.

## Context

The existing clickstream pipeline produces one row per session, including `session_date`, `hour_of_day`, `num_purchases`, and `purchase_in_session`. The investigation asks what changed in session conversion between two disjoint periods. It uses daypart cohorts (AM/PM), not marketing channels absent from the source schema. Observational associations are not causal findings.

## Decision

Use the existing PySpark feature contract. Compute conversion and symmetric decomposition deterministically, using explicit counts and stable evidence identifiers. Run the Hugging Face [smolagents](https://github.com/huggingface/smolagents) ToolCallingAgent via a pinned local Ollama model. Separate analyst and data-quality agents have fresh state and deliberately narrow aggregate-only tools. A parent process validates outputs against computed evidence and refuses unverified claims. A single-agent variant has the same overall model-call allowance. The deterministic baseline has no model dependency.

```mermaid
flowchart LR
    A[Existing session features / synthetic fixtures] --> B[Schema + quality gate]
    B --> C[Immutable aggregate evidence]
    C --> D[Analyst process]
    C --> E[Quality-review process]
    D --> F[Deterministic claim verifier]
    E --> F
    C --> F
    F --> G[Verified findings or explicit abstention]
    C --> H[Rules-only baseline]
```

A fresh process isolates agent execution state, not the operating system. The model has no code interpreter, shell, file tools or arbitrary SQL. Scope is limited to fixed read-only data tools, synthetic fixtures and project-local session features; a local-only model endpoint and scrubbed worker environment avoid credential exposure. This prototype is not a tenant isolation mechanism. Untrusted public uploads, internet-facing model execution, arbitrary connector credentials and actual external side effects are outside scope.

For cohort \(k\), define period weight \(w_k=n_k/N\) and conversion \(r_k=c_k/n_k\). Symmetric within-cohort contribution is \((w_{0,k}+w_{1,k})(r_{1,k}-r_{0,k})/2\), and the mix contribution is \((r_{0,k}+r_{1,k})(w_{1,k}-w_{0,k})/2\). Their sum across cohorts equals total conversion change. Missing/invalid denominators and insufficient observations are unresolved, not zero.

## Alternatives

- Retain the old multi-LLM council: agreement is not evidence; it does not establish a verifiable metric.
- Build a generic orchestration or BI system: existing frameworks already provide substantial coverage.
- Remove smolagents' remote managed-agent restriction: unsafe scope and overlaps upstream work. [Parallel state issue #1781](https://github.com/huggingface/smolagents/issues/1781) has an announced fix; [error visibility #2166](https://github.com/huggingface/smolagents/issues/2166) has competing PRs. This project neither patches nor claims to fix those issues.
- Use an LLM as the sole verifier: rejected; the counts are authoritative.

## Promotion criteria

Frozen synthetic evaluation, including clean controls, mixed cohort effects and malformed inputs; compare deterministic, single-agent and specialist-agent branches. Measure factual correctness, invalid claims, appropriate abstention, completeness, model calls and elapsed time. All results, including failures, are retained. The multi-agent branch is not promoted if it adds no demonstrable capability or reliability under the bounded task. A later UI must distinguish live verified results from historical replay and show evidence, uncertainty, costs and limitations. No adoption or product-market-fit claim without independent user evidence.
