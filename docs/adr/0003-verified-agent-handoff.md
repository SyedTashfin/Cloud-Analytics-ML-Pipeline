# ADR 0003 — Verified agent handoff

**Status:** bounded reference consumer implemented for technical evaluation; expansion and product-fit claims remain gated by practitioner feedback.
**Decision date:** 2026-12-24.  
**Scope:** one local consumer integration; no new model, data source, server, hosted inference, or production Hermes configuration.

## Product question

A product analyst already has a dashboard and an agent. When a conversion comparison is withheld because the data is invalid, can the analyst trust the agent not to invent the result? Can a reviewer independently confirm where each number in a stakeholder report came from?

Metric Evidence v0.1.0 answers the numerical question and exports reproducible packs through CLI, MCP and loopback HTTP. It does **not** prevent an external agent from inventing facts after a legitimate tool call. In our [two-case native MCP smoke](../../reports/investigation/mcp-model-smoke-2026-12-24/README.md), a local Qwen model chose precisely the approved tools, received the correct packs, and nevertheless invented conversion counts for the withheld duplicate-session case. The valid case's answer was grounded. This is a useful diagnostic, not a population-wide failure rate or proof of demand.

The next milestone should make a reliable output path available to the **consumer** of those packs. If the consumer just needs a fixed report, the existing deterministic renderer wins. We should not invent another agent merely to reproduce that report.

## Why this, not another analytics platform

| Public reference, checked 24 Dec 2026 | Engineering consequence |
| --- | --- |
| [Contentsquare MCP tools](https://support.contentsquare.com/hc/en-us/articles/52356451902737-How-to-use-MCP) already support weekly checkout conversion queries; [Dust's Amplitude integration](https://docs.dust.tt/changelog/amplitude-mcp-integration-query-your-product-data-with-natural-language) supports experiment and recurring dashboard questions. | Reuse existing analytics tools. A chatbot for checkout conversion is not differentiation. |
| [MCP tool result specification](https://modelcontextprotocol.io/specification/2025-11-25/server/tools) distinguishes server result schemas from model structured outputs. | Validate the actual server response independently; schema-conforming agent prose is not proof of factual grounding. |
| [Giskard scenario checks](https://docs.giskard.ai/hub/sdk/guides/datasets-and-checks) include rule-based checks and structured metadata. | A focused reproducible assertion suite can complement existing eval platforms without replacing them. Do not copy their service or upload reports. |
| [OpenTelemetry GenAI observability](https://opentelemetry.io/blog/2026/genai-observability/) describes telemetry that omits sensitive content by default. | Keep an opt-in, metadata-only local receipt; defer external traces and exporters. |
| [dbt run results](https://docs.getdbt.com/reference/artifacts/run-results-json) and [dbt source freshness](https://docs.getdbt.com/docs/deploy/source-freshness) separate execution evidence and freshness. | An upstream test or manifest is not proof of session completeness. If a pilot needs an export adapter, preserve the current explicit data contract; no warehouse query access in this milestone. |

These are evidence of relevant workflows and established competing substitutes, not endorsements, requirements from these companies, or a gap proven by field research.

## Decision: local consumer boundary

Add a small reference application, using the existing MCP SDK and verifier as libraries instead of another framework. It reads an operator-approved investigation through a trusted native stdio connection. The application—not the model—sets the expected investigation context, verifies the server result and retains an immutable copy. The optional model selects only bounded presentation intent and evidence references. A deterministic publisher chooses the allowed template, resolves facts from the verified copy, and generates a report. Client-owned application code, not a new voluntary MCP tool, enforces the final output boundary.

```mermaid
flowchart TD
    O[Operator-approved registry and windows] --> C
    subgraph Local trusted consumer
      C[Native MCP reference client] --> V[Validate response and verify pack]
      V -->|valid verified or legitimate abstention| S[Pin verified pack and request context]
      V -->|transport or integrity failure| X[Fixed safe error; no publication]
      S --> D[Deterministic report baseline]
      S -->|IDs and approved presentation metadata only| M[Optional local model]
      M -->|bounded typed plan| G[Strict plan and context gate]
      S --> G
      G -->|valid| R[Deterministic composer]
      G -->|invalid or timeout| D
      R --> P[Private review preview and receipt]
      D --> P
    end
    C --> T[Existing read-only MCP server]
    T --> Q[Current approved source / Spark]
    P --> H[Human decides whether and where to share]
```

The existing native MCP server remains read-only. No model can choose files, raw SQL, new windows, export paths, connectors, or model endpoints. No new service may run in public Pages, whose demo remains clearly recorded synthetic evidence.

### Execution contract

1. **Request.** The operator selects one existing registry investigation and an output view (executive summary or analyst handoff). The app pins the registry definition, invocation context and, where available, a trusted expected digest. It owns the startup connection and calls only the two existing read-only tools. The model never supplies the expected identity.
2. **Verify.** Reject MCP errors, absent/oversized/malformed structured results, wrong schema/version, wrong investigation ID, wrong definition/window/metric/source, and inconsistent arithmetic/references. Reuse `clickstream.investigation.packs.verify_pack`, the current pack size limit, and the registry definition contract. Compare only admissible normalized context (registry fixture IDs may resolve dates through the fixture rather than a user-supplied window). Where source-aware verification is explicitly requested, use the existing trusted local recheck **before** exposing the report; distinguish its result from offline checks. The trust anchor is the operator/connection or independently provided expected hash; a pack's self-hash alone does not establish truth or authorship.
3. **Plan.** On a verified result, give the optional local model a bounded catalog of eligible claim selectors, not a free-form publication channel. It may choose an ordered subset of optional presentation details. Core values, periods, units, provenance and caveats are always rendered by code. On abstention bypass inference entirely; a fixed safe reason and next action are rendered from the pack.
4. **Gate.** Parse strict local JSON, reject duplicate keys, unknown fields, wrong types, excess size/depth, duplicate selectors, unsupported templates, wrong context/digest, unknown or mismatched selectors. No interpolation of model text or strings as Markdown/HTML. Reject mixed evidence IDs across invocations and stale requests. The held immutable verified pack, not a second model response, is the source of all values.
5. **Publish locally.** On accepted intent, resolve claim references to typed numbers from the pack and render a fixed summary, policy caveats, optional details and source references. On invalid/timeout model output, use the existing no-model report; surface that fallback to the operator. On integrity or transport failure there is no report, no metric and no fallback to cached figures. An abstained result is a legitimate result, not a failure of transport. No automatic mail, Slack, external API, cache bypass, or remote write.
6. **Review.** An operator can export the already-verified report and private metadata-only receipt via the existing atomic no-overwrite approach; a later verification process binds the report bytes to pack digest, template/version and selected references. A digest receipt is not a signature. Authentication requires a trusted channel or separate trust mechanism.

### Intent schema (reference implementation)

```json
{
  "intent_version": 1,
  "pack_sha256": "c8e4105157bb0868d0621c9b5e289e226fa96f9e67ec002abe6a39fad96a638a",
  "view": "analyst",
  "optional_claims": [
    {
      "evidence_id": "comparison:649a2ac80536a575530c9b8f",
      "field": "cohorts.0.delta_pp"
    }
  ]
}
```

Limit to 4 KiB, two approved views, at most six optional selectors (no repeats). Freeze a server-independent allowlist for v1. A verified output's mandatory core contains before/after counts and rates, delta in percentage points, within/mix components, both windows, data status and a clear noncausal statement. AM/PM means UTC daypart, not a marketing segment. A withheld report contains no figures or cohort details, even if the underlying quality evidence contains counts. The model cannot provide values, recommendations, titles, URLs, filenames, arbitrary strings or reasons. A declined or refused view cannot be overridden by intent. No external framework dependency is needed for this small schema; use the existing schema/runtime patterns and strict JSON parsing.

### Receipt and states

Record only a local run ID, pack digest, calculation version, asserted verification grade (offline/source-aware), intent schema version, template/renderer identity, accepted selectors, output report digest, status, allowlisted reason codes, elapsed time and model-call count. Do not log prompts, completions, full tool arguments, data values, dataset paths, personal data or credentials. Even digest/context metadata can be sensitive; receipt remains private.

`REQUESTED → FETCHING → PACK_CHECKED → [ABSTENTION | PLAN_REQUESTED] → [PLAN_ACCEPTED | SAFE_FALLBACK] → REVIEW_READY`

Any failed pack check terminates as `PACK_REFUSED`, a cancellation terminates without an output, and a model timeout uses the deterministic path only if a verified immutable pack already exists. At most one model call, 15-second model deadline, no retry; preserve the existing 90-second comparison timeout and 64-KiB evidence pack cap. User cancellation interrupts the child and prevents any new report write. No parallel runs in the first reference app. A transport retry or regeneration must be a new user-requested run—no silent fallback to a previous run. Publish no partial artifact; durability uncertainty is surfaced rather than silently retried.

## Implementation seams

- **Unchanged:** `scripts/serve_investigation_mcp.py`, v1/v2 pack semantics, calculations, existing release artifacts, CLI/HTTP/registry behavior.
- **Reuse:** `src/clickstream/investigation/packs.py` verification; `registry.py` canonical/definition checks; `scripts/investigation_pack.py` bounded parsing and private atomic export; `scripts/render_evidence_report.py` deterministic baseline. Do not change their public contracts to fit the new client.
- **New:** `src/clickstream/investigation/handoff.py` (strict plan, context gate, deterministic composition and receipt); `schemas/agent-handoff-intent-v1.schema.json`, `schemas/agent-handoff-receipt-v1.schema.json`; `scripts/agent_handoff.py` (operator-facing CLI/native MCP consumer; deterministic default); `tests/test_agent_handoff.py`; a versioned standalone evaluation receipt under `reports/investigation/`.
- **Integration:** one reference client using the pinned Python MCP SDK and isolated local synthetic registry. Optional loopback-only model; tests use fixture plans and an injectable fake driver for timeouts, then an explicitly bounded local smoke against the already installed model if available. No Hermes plugin or unrestricted tool installer; Hermes/other consumers can adopt the documented boundary later. An arbitrary host agent is **not** constrained merely by calling Metric Evidence or installing this example.

## Alternatives and tradeoffs

- **Deterministic only:** current renderer is already useful and reliable for fixed handoffs. Default path stays no-model; if feedback finds no need for selectable report details, abandon the agent layer.
- **An MCP verifier tool for the same agent:** insufficient enforcement. A host can ignore its output, as observed. The caller must own the final presentation boundary.
- **Validate arbitrary natural-language facts using another LLM:** may reject valid wording or accept wrong numbers; does not provide hard output guarantees. Human prose remains outside the verified block.
- **Generic SQL, a vector DB, remote MCP, new dashboards or warehouse connectors:** broad scope, duplicated competitors and new trust boundaries. Consider one export adapter only when a pilot demonstrates a real gap. Do not add a dbt dependency for a hypothetical integration.
- **Hosted observability service:** useful later, but not necessary for this local workflow; defer to avoid privacy issues or cost. Local metadata and existing reports are enough for the bounded MVP.

## Acceptance and release gates

Do not change immutable v0.1 release evidence or regenerate old benchmarks to make the new branch look better. Commit a new test matrix and keep failures. No paid inference or customer data. Compare fixed deterministic report, ungated model output, and gated presentation separately; measure correctness, refusal, completeness, fallback frequency, elapsed time and calls rather than claiming model accuracy from deterministic enforcement.

| Gate | Objective acceptance |
| --- | --- |
| Baseline and cross-interface regression | Current v1 fixtures, saved registry and 9/9 CLI/MCP/HTTP parity checks continue to pass; old saved pack digests unchanged; existing large Parquet experimental tests not altered. |
| Known real failure | Replay the saved fabricated duplicate-session answer against its actual withheld pack. No fabricated numbers or small-cell figures in output, correct `invalid_data` reason, zero model calls. The valid 41/100 → 22/100 case produces the same mandatory facts and noncausal decomposition as the baseline. |
| Fixed + adversarial contract | At least 32 new frozen cases (12 valid intents, 20 invalid/refusal/timeout cases): wrong case/hash/window, tampered and self-rehashed inconsistent pack, stale context, unknown/mismatched fields, duplicates, injected strings/markup, numeric values in intent, NaN, overlong/oversized/deep JSON, withheld pack, cancellation and MCP error. 0 unsupported numeric or causal publications; mandatory facts exact on every valid comparison, independently recomputed; distinguish fallback from abstention and error. |
| Consumer integration | Native SDK tool discovery, actual compare and approved-context verification end-to-end for valid and withheld synthetic cases; saved report and receipt verify offline. No write-capable tool, no raw source exposed and no additional network or model calls except explicit loopback test. |
| Bounds and privacy | Rejected inputs and runtime failures leave no partial files. No symlink follow, no overwrite, private perms. Scan output and logs using synthetic canary strings for source path, secrets, raw identifiers and model-injected payload. No cloud telemetry. Default deterministic path requires no model and no new service. |
| Usability | A first-time practitioner can run the demo and explain why the withheld report contains no figures and what a checked digest proves, without assistance. On approved data only, compare elapsed time/manual corrections versus their normal workflow; ask for concrete repeat-use decision. |

The hard release gate is zero incorrect published numeric/causal claims **through the constrained path on the frozen tested scenarios**, not a universal model guarantee. Anything outside that path may still hallucinate. If no-model output already solves the task or the constrained selection adds no value, do not release an AI module simply to demonstrate orchestration.

## Adoption checkpoint before coding

Use the [existing 15-minute synthetic pilot](../product-hypothesis.md) as the first interview, with the actual native smoke failure as a second demonstration. Ask one product analyst and one agent/application engineer to bring a recurring decision where they already use an analytics export or agent report. No outreach has been made; no private data is needed.

1. Does their current tool already make the exact figures and refusal status independently checkable?
2. Can they identify where a model-produced report needs correction or manual verification?
3. Would a deterministic report plus optional controlled presentation help, or is their existing dashboard sufficient?
4. Is the blocker lack of a compatible trusted export rather than answer assurance?

Proceed with a broader consumer deployment only if at least one practitioner asks to repeat this workflow and two independent operators can explain the synthetic verification. If the actual blocker is an export mismatch, record the definition, granularity and freshness requirement and design one adapter only; upstream source authorization, source identity and completeness remain explicit. If no practical improvement is identified, retain v0.1 and stop. A single pilot is not product-market fit.

The [local reference consumer guide](../agent-handoff.md) documents the implemented CLI. The reference keeps receipts deterministic and private, with no timestamps or claimed model provenance; optional live inference is synthetic-only. Source recheck is an explicit CLI operation, distinct from the artifact’s offline verification label. A full production integration is outside the present release.
