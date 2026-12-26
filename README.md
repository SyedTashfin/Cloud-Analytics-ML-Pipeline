# Metric Evidence

[Présentation et démarrage en français](README.fr.md)

[![Analytics investigation](https://github.com/SyedTashfin/Cloud-Analytics-ML-Pipeline/actions/workflows/investigation.yml/badge.svg?branch=main)](https://github.com/SyedTashfin/Cloud-Analytics-ML-Pipeline/actions/workflows/investigation.yml) [![MCP integration](https://github.com/SyedTashfin/Cloud-Analytics-ML-Pipeline/actions/workflows/investigation-mcp.yml/badge.svg?branch=main)](https://github.com/SyedTashfin/Cloud-Analytics-ML-Pipeline/actions/workflows/investigation-mcp.yml) [![Recorded workbench](https://github.com/SyedTashfin/Cloud-Analytics-ML-Pipeline/actions/workflows/workbench.yml/badge.svg?branch=main)](https://github.com/SyedTashfin/Cloud-Analytics-ML-Pipeline/actions/workflows/workbench.yml)

**A conversion rate changed. Can you verify the number before deciding what to do?**

Metric Evidence investigates session conversion between approved periods. It separates changes within dayparts from changes in traffic composition, shows underlying counts, and withholds findings when the comparison is invalid. The output is a portable evidence pack that an analyst or another AI agent can check without asking a language model to calculate the numbers.

[Product overview](https://syedtashfin.github.io/Cloud-Analytics-ML-Pipeline/) · [Open the recorded workbench](https://syedtashfin.github.io/Cloud-Analytics-ML-Pipeline/workbench.html) · [Verified example](reports/evidence-packs/synthetic/conversion-decline.json) · [Withheld example](reports/evidence-packs/synthetic/duplicate-session.json) · [Operator guide](docs/local-evidence-packs.md)

The public site replays recorded synthetic results. It does not accept uploads or execute models. The working investigation runtime is local; it complements your existing BI by verifying selected exports, rather than replacing your dashboards.

## Quickstart: no model or Spark

Clone the repository and run from its root using Python 3.11. The frozen example needs no credentials, dependencies, cloud service or model.

```bash
git clone https://github.com/SyedTashfin/Cloud-Analytics-ML-Pipeline.git
cd Cloud-Analytics-ML-Pipeline
python3.11 scripts/investigation_pack.py list --registry examples/registry.frozen.json
mkdir -p .investigation-runs
python3.11 scripts/investigation_pack.py run --registry examples/registry.frozen.json \
  --investigation conversion-decline --export .investigation-runs/decline.evidence-pack.json
python3.11 scripts/investigation_pack.py verify .investigation-runs/decline.evidence-pack.json \
  --check-source --registry examples/registry.frozen.json
```

The example shows 41/100 converted sessions before and 22/100 after: a 19-percentage-point decline, comprising −10 points within dayparts and −9 from traffic mix. This is arithmetic decomposition, not causal inference. Choose `duplicate-session` to see a withheld comparison. Exports never overwrite existing files; choose a fresh filename when repeating the command. Create a readable, verified local handoff with `python3.11 scripts/render_evidence_report.py .investigation-runs/decline.evidence-pack.json` ([example report](reports/evidence-packs/synthetic/conversion-decline.md)).

## Run the complete local demo

The current integration lock uses Python 3.11, Java 17, PySpark 3.5.10, MCP Python SDK 1.30.0 and Node 24. Compatibility is gated by CI; the archived benchmarks measured PySpark 3.5.1. See [runtime compatibility and source tags](docs/runtime-compatibility.md). Check `python3.11 --version`, `java -version` and `node --version` first. Use an installed Java 17 runtime for Spark, not a different default JDK; the frozen CLI above needs neither Java nor Node. Install the pinned requirements in an isolated environment:

```bash
python3.11 -m venv .venv-investigation-mcp
. .venv-investigation-mcp/bin/activate
python -m pip install --require-hashes \
  -r requirements.investigation-mcp.txt -r requirements.investigation-spark.txt
python scripts/run_local_registry_demo.py --check-only
(cd web && npm ci && npm run build)
python scripts/run_local_registry_demo.py
```

Check-only runs three synthetic comparisons against an independent oracle without starting the browser server. Normal mode imports disposable synthetic data and starts a loopback-only workspace. Open the printed URL, choose a saved investigation, review its evidence and download the JSON pack. Ctrl-C cleans the disposable data. Neither mode reads an existing local export.

For Linux amd64 users who already have Docker, the [optional no-network CLI image](docs/local-cli-container.md) offers the same deterministic v1 workflow without installing Java or Python separately. No image is pushed, and no server or model is exposed.

## Use your own approved data

Prepare a UTF-8 CSV with complete sessions and three exact columns:

```csv
session_id,event_timestamp_utc,event_name
opaque-001,2027-01-04T08:30:00Z,other
opaque-001,2027-01-04T08:40:00Z,purchase
```

Use opaque session keys, UTC timestamps, and a deliberate mapping to `purchase` or `other`. Use the isolated environment from the complete local demo above. In a controlled checkout with **no existing** canonical session-feature export:

```bash
. .venv-investigation-mcp/bin/activate
python scripts/import_normalized_events.py \
  --input /absolute/approved-normalized.csv --complete-sessions
```

Create an operator-owned [local registry](docs/local-evidence-packs.md#use-your-approved-local-data) with an approved investigation ID, metric `session_conversion_daypart_v1`, source `local_session_features` and two disjoint inclusive date windows. Replace the frozen registry and investigation ID in the quickstart commands. Read the [import contract](docs/normalized-event-import.md) before using real data: incomplete sessions can misstate conversion; the importer rejects unsafe input and never replaces an existing export.

For existing compatible local Parquet exports, the [experimental larger-data profile](docs/large-parquet-profile.md) supports up to 100,000 selected sessions with bounded Spark-side grouping and a separate schema-v2 evidence pack. The default v1, normalized CSV importer and agent integrations remain unchanged. Actual 25k CLI acceptance and independent 100k synthetic studies are linked in the guide; this is not a production-scale or speed claim.

## Recurring review

Run the entire approved registry in one bounded local operation and export a single independently verifiable evidence bundle. All individual packs remain unchanged; failures prevent partial publication. [Operator batch guide](docs/local-evidence-packs.md#run-an-operator-owned-batch) · [Two timing repetitions](reports/evidence-packs/batch-2026-12-24/).

## Connect an agent

The local stdio MCP server exposes `list_investigations` and `compare_conversion` for explicitly approved IDs. Clients cannot select arbitrary files, dates, SQL or invoke nested models. [Client configuration and Hermes setup](docs/local-evidence-packs.md#integrate-a-local-mcp-client) · [Versioned JSON Schemas](schemas/).

Hermes Agent v1.0.8 discovered and directly invoked both tools in an isolated profile, returning the same synthetic pack as the CLI. This verifies MCP interoperability, not an end-to-end LLM conversation. A cloud-backed client may send aggregate tool results to its model provider.

## Verified agent handoff

[Compare the actual recorded model answer and verified handoff](https://syedtashfin.github.io/Cloud-Analytics-ML-Pipeline/handoff.html).

The [local reference consumer](docs/agent-handoff.md) turns structured evidence into a private, independently recomposable report. Invalid model intent falls back to deterministic facts; withheld comparisons disclose no conversion numbers in the report. The optional fixed loopback model is synthetic-only. This is a technical reference integration, not an unrestricted agent guarantee or proof of customer adoption.

## How it works

```text
Approved CSV → typed Spark session features
                  ↓
Registry → bounded aggregate comparison → deterministic evidence pack
                  ↓                              ↓
        optional local model report          CLI / MCP / local browser
```

An independent verifier checks arithmetic, evidence references, versioned calculation fingerprint and canonical pack digest. A source-aware recheck detects changes to the selected source projection. A separate experimental analyst/reviewer workflow uses local Ollama and role-scoped smolagents tools to select evidence without generating numerical claims.

[Evidence pack architecture and threat model](docs/adr/0002-reusable-local-evidence-packs.md) · [Agent architecture](docs/adr/0001-evidence-bound-investigation.md)

## What has been verified

- [Integration acceptance](reports/evidence-packs/acceptance-2026-12-24/): 959 generated events became 400 distinct Spark sessions; three comparisons produced identical packs for each comparison across CLI, stdio MCP and loopback HTTP (nine packs total). Changing one selected session invalidated source-aware verification of the original pack; its offline consistency remained intact.
- [Recorded V2 evaluation](reports/investigation/v2/README.md): both agent modes verified 8/8 valid cases and blocked 4/4 invalid cases, with zero false verification. In this run, the specialist pair selected exact references in 12/12 decisions versus 8/12 for the single agent, requiring 48 versus 24 model calls. Reference completeness improved; numerical accuracy did not.
- [Fresh 32-case local holdout](reports/investigation/holdout-2026-12-24/): both modes correctly verified 20 valid cases and withheld 12 invalid cases; the pair selected exact references in 32/32 vs 20/32 for a single analyst (128 vs 64 calls). Zero false publications in either mode, because trusted deterministic gates control publication. No numeric superiority.
- [Import and bounded scale](reports/evidence-packs/scale-2026-12-24/): actual local synthetic inputs at 400, 2,000 and 10,000 sessions matched the independent oracle; 10,001 sessions were refused before publication. No warehouse-scale claim.
- [Seeded contract stress](reports/evidence-packs/contract-stress-2026-12-24/): 320 generated valid cases, independent rational arithmetic, period reversal and shuffled-row invariance, malformed input, row cap and rehashed tampering; 347 tests passed.

The pinned historical artifacts and their key metrics can be checked without Spark or a model: `python scripts/audit_release_evidence.py`. This verifies stored content and arithmetic, not fresh execution or source authenticity.

## Boundaries

This is a local engineering prototype, not a production analytics platform or evidence of adoption. The importer is bounded to 16 MiB, 100,000 events and 10,000 sessions. A digest and verifier establish checked internal consistency, not source authenticity; aggregates can still disclose sensitive business data. Keep real-data evidence private. Use only trusted operator-produced exports, not untrusted Parquet files or a distributed/public Spark deployment. No differential privacy or OS sandbox is provided. See [security and dependency limits](SECURITY.md).

[Product hypothesis and feedback plan](docs/product-hypothesis.md)

## Pipeline at a glance

The original PySpark/MLlib project ingests clickstream CSV, builds session features, trains and evaluates a baseline conversion model, and exports dashboard aggregates. Its historical local/GCP Dataproc and Streamlit workflow is documented in [the legacy pipeline guide](docs/legacy-pipeline.md#pipeline-at-a-glance), including architecture, commands, dataset strategy and limitations.

<a id="architecture--data-flow"></a><a id="implementation-map"></a><a id="reproducibility-contract"></a><a id="dataset-strategy"></a><a id="local-vs-gcp-parity"></a><a id="limitations--next-improvements"></a>

[Legacy architecture and data flow](docs/legacy-pipeline.md#architecture--data-flow) · [Implementation map](docs/legacy-pipeline.md#implementation-map) · [Reproducibility](docs/legacy-pipeline.md#reproducibility-contract) · [Dataset strategy](docs/legacy-pipeline.md#dataset-strategy) · [Local/GCP parity](docs/legacy-pipeline.md#local-vs-gcp-parity) · [Limitations](docs/legacy-pipeline.md#limitations--next-improvements)

[Engineering case study](https://syedtashfin.com/case-studies/cloud-analytics-ml-pipeline) · [Legacy technical guide](docs/legacy-pipeline.md) · [MIT license](LICENSE)
