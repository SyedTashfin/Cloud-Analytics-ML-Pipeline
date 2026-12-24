# ADR 0002 — Reusable local conversion evidence packs

**Status:** accepted for implementation, subject to integrity and privacy gates.

## Context and non-goals

The first investigation asks a fixed, bounded question about session conversion. The experiment showed why numeric facts should come from deterministic evidence; model specialization improved evidence reference selection at twice the model-call count, not numerical accuracy. The public workbench is a replay of frozen synthetic tests. The local MCP adapter deliberately exposes a single operator-selected conversion comparison. That is safe but cumbersome for a recurring analytics workflow.

The goal is to support reusable named investigations against an approved, local session-feature export, producing portable evidence that can be inspected without another model call or a running analytics service. The choice is grounded in existing products:

- [Mixpanel Insights](https://docs.mixpanel.com/docs/reports/insights) already supports rich breakdowns and period comparisons; generic dashboards are not the gap.
- [Lightdash Agents](https://docs.lightdash.com/agents) provides governed metric exploration; [MetricFlow](https://github.com/dbt-labs/metricflow) already implements a semantic query engine. We will not build another metric compiler or copy commercially licensed Lightdash agent code.
- [Dataiku Headless](https://github.com/dataiku/dataiku-headless) connects agents with governed Dataiku data workflows; it requires a connected platform. Our narrower choice is a standalone local package, not a rival platform.
- [OpenMetadata](https://github.com/open-metadata/OpenMetadata) supports data contract, lineage, and quality capabilities. The pack is not a catalog.
- [KPI RCA Agent](https://github.com/nivi9944/kpi-rca-agent) explores deterministic and agent-assisted metric investigations with an evaluation suite. This project will not claim generic RCA or model superiority.

The potential market fit is a hypothesis: Paris-based teams such as Doctolib describe certified, sourced analytics-agent answers in their [Analytics Platform Manager role](https://jobs.ashbyhq.com/doctolib/1843d845-2ad5-4dec-b455-3eebf105eccb). This establishes a relevant engineering problem, not demand for this project or evidence of adoption.

## Decision

An operator supplies a strict versioned registry of at most 16 named investigations, each using either a predefined synthetic fixture or the existing fixed local PySpark session feature export with explicit, UTC, disjoint date windows. Registry configuration is an operator boundary, not a model instruction. There are no caller-controlled file paths, SQL, arbitrary questions, remote endpoints, or model choices. The existing zero-argument MCP mode remains compatible; registry mode may list approved IDs and compare one selected ID. An MCP call returns an in-memory pack and does not export a file.

```mermaid
flowchart LR
  A[Operator registry] --> B[Strict registry validation]
  B --> C[Named investigation]
  D[Local PySpark feature export] --> E[Bounded projection and quality checks]
  F[Frozen synthetic fixture] --> E
  C --> E
  E --> G[Deterministic baseline]
  E --> H[Selected-input fingerprint]
  G --> I[Portable evidence pack]
  H --> I
  B --> I
  I --> J[Offline verifier]
  D --> K[Source-aware recomputation]
  I --> K
  L[CLI or local MCP] --> C
  I --> L
```

All calculations use the same validated, bounded analytical projection. The selected-input digest covers a canonical, sorted multiset of typed date/hour/label/purchase tuples (not raw identifiers or physical Parquet bytes), preserving multiplicity. It is not a hash of the whole data warehouse, excluded rows, or source identity, and a digest is not a privacy guarantee. The loader requires an operator-controlled immutable export during the read; it is not an OS-level transaction or a cryptographic proof of a source file. Duplicate/session identity validation occurs before the local projection; an invalid source fails closed. Source fingerprints describe calculation code as well as definitions, but do not establish authorship.

The deterministic evidence pack uses a schema version, normalized definition and its digest, selected-input digest and row count, calculation/version/source code hashes, a typed result and canonical pack digest. Offline verification checks shape, version, digest, exact claim references, ratios and independent arithmetic consistency. Verification against an explicitly supplied trusted external digest or recomputed approved source is a stronger check; an attacker can change a self-contained artifact and recalculate its self-hash, so offline consistency is not authentication. Real packs may include sensitive aggregates. Keep them private, do not embed them in public replay, and never transmit to cloud-backed agents without authorization.

The CLI permits explicit local export only, using an atomic, no-overwrite 0600 file. No model executes export or selects a path. Local MCP preserves process and argument boundaries. Public Pages serves recorded synthetic benchmarks only.

## Acceptance and stop conditions

1. Fail closed on malformed/oversize/duplicate registry fields and IDs, unknown source/metric/ID, arbitrary dates or invalid windows, symlink or unsafe input.
2. Actual SDK stdio discovery and selection; old zero-argument behavior still works unchanged. No writes or nested inference; at most one computation in flight.
3. Repeated deterministic packs have identical canonical fingerprints; exact local Spark CLI/MCP parity, independent counts and arithmetic, snapshot changes detected, out-of-window changes explicitly out of scope.
4. Offline tampering tests, including rehashed inconsistent claims or ratios; source-aware verification catches changed source. No raw session IDs, paths, credentials, or user content.
5. Atomic export, no replacement of prior file, clear safe errors. Bounded collection is not a scan-byte limit; operator chooses an appropriate local export.
6. CI uses controlled synthetic data through real Spark. No model or external dataset fetch required. An optional published external corpus is considered only with a verified source license, data contract, and bounded size.

If integrity, privacy, reproducibility or actual integration gates fail, retain the previous working build; do not make unsupported claims. A broader hosted service, arbitrary agent SQL, automated publishing, or customer/market-fit claims are outside the sprint.
