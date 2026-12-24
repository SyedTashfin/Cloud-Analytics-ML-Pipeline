# Metric Evidence — conversion investigations

[![Python](https://img.shields.io/badge/Python-3.11-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![PySpark](https://img.shields.io/badge/PySpark-3.x-E25A1C?logo=apache-spark&logoColor=white)](https://spark.apache.org/)
[![GCP Dataproc](https://img.shields.io/badge/GCP-Dataproc-4285F4?logo=googlecloud&logoColor=white)](https://cloud.google.com/dataproc)
[![Streamlit](https://img.shields.io/badge/Streamlit-Dashboard-FF4B4B?logo=streamlit&logoColor=white)](https://streamlit.io/)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)

**A conversion rate changed. Can you verify the number before deciding what to do?**

Metric Evidence turns session-level data into a bounded conversion investigation. It separates changes within dayparts from changes in traffic composition, reports the underlying counts, and withholds unsupported findings. A reusable named investigation can return a portable, verifiable evidence pack through a local CLI or MCP client without making a model call.

- [**Try the recorded workbench**](https://syedtashfin.github.io/Cloud-Analytics-ML-Pipeline/) — inspect 12 frozen synthetic cases and the measured local agent experiment.
- [**Run and verify an evidence pack**](docs/local-evidence-packs.md) — a practical, repeatable CLI/MCP workflow with approved local PySpark session features.
- [**Prepare your local data**](docs/normalized-event-import.md) — a minimal three-column operator CSV import, not a hosted upload.
- [**Product hypothesis and feedback plan**](docs/product-hypothesis.md) — grounded in existing analytics products and published Paris practitioner needs.
- [**Inspect three sample packs**](reports/evidence-packs/synthetic/) — reproducible examples of verified and withheld results.
- [**Architecture and threat model**](docs/adr/0002-reusable-local-evidence-packs.md) — trust boundaries, deterministic arithmetic, provenance and explicit limitations.

The [end-to-end acceptance report](reports/evidence-packs/acceptance-2026-12-24/) records 959 synthetic raw events processed into 400 Spark sessions, three saved comparisons, nine matching packs across CLI/MCP/HTTP, and a source-change check.

An agent can discover approved named investigations and request verified aggregate evidence. No arbitrary SQL, caller-supplied paths, nested model calls or public inference service. The public website uses recorded synthetic results; this is a local engineering prototype, not proof of customer adoption or production-scale reliability.

```bash
python3.11 scripts/investigation_pack.py list --registry examples/registry.frozen.json
mkdir -p .investigation-runs
python3.11 scripts/investigation_pack.py run --registry examples/registry.frozen.json \
  --investigation conversion-decline --export .investigation-runs/decline.evidence-pack.json
python3.11 scripts/investigation_pack.py verify .investigation-runs/decline.evidence-pack.json
```

The example verifies a synthetic conversion drop from 41% to 22%, with −10 percentage points within dayparts and −9 from traffic mix. This is arithmetic decomposition, not causal inference. A pack hash establishes consistency, not source authenticity; source-aware verification is available locally.

## Original Cloud Analytics ML Pipeline

Case study docs: [EN](docs/case-study.md) • [FR](docs/case-study.fr.md)  
Quick one‑pager: [EN](docs/one-pager.md) • [FR](docs/one-pager.fr.md)

**Full case study:** [Cloud Analytics ML Pipeline](https://syedtashfin.com/case-studies/cloud-analytics-ml-pipeline).

## Why this exists / What problem it solves

- Local analytics pipelines often drift from cloud outputs, breaking trust in dashboards.
- Config and path changes create “same code, different results” problems.
- Feature leakage inflates metrics and masks real‑world model performance.
- Heavy recomputation makes iteration slow and costly.
- Teams need a repeatable, audit‑friendly run contract across environments.

Reproducible, end-to-end clickstream analytics pipeline built on PySpark. It
ingests raw e-commerce event logs, produces session-level features, trains and
evaluates a baseline conversion model, and exports lightweight aggregates for a
Streamlit dashboard. The project supports local execution and Google Cloud
Dataproc Serverless with a consistent configuration model.

## Evidence-bound agent investigation (experimental)

The existing Spark pipeline now has an investigation extension for session conversion. It separates evidence generation from model reporting, so a failed specialist cannot turn an unsupported number into a verified finding.

- **Data:** reuse the original session-feature contract, with distinct sessions and explicit period/cohort denominators.
- **Agents:** [Hugging Face smolagents](https://github.com/huggingface/smolagents) ToolCallingAgent, using a local Ollama model and separate worker processes with role-scoped, read-only aggregate tools.
- **Verification:** deterministic claim validation, required evidence coverage, and explicit abstention on invalid data or failed/incomplete workers.
- **Evaluation:** frozen synthetic cases; deterministic baseline, single agent, and specialist agents share the same evidence and a bounded model-call budget for the agent branches.

This is an experimental engineering extension, not a hosted analytics product. The workers have isolated execution state, not an OS-level security sandbox. Model tools report precomputed evidence; they do not prove causal explanations or independently calculate metrics. The legacy Spark and Streamlit paths are unchanged.

[Architecture decision](docs/adr/0001-evidence-bound-investigation.md) · [Evaluation protocol](docs/investigation-evaluation.md) · [Measured V2 results](reports/investigation/v2/README.md)

### Metric Evidence workbench

[Open the recorded investigation workbench](https://syedtashfin.github.io/Cloud-Analytics-ML-Pipeline/). Select a synthetic case and compare the deterministic baseline, single analyst, and specialist pair. The report shows observed counts and the within-cohort/traffic-mix decomposition, plus the actual bounded worker trace. Invalid data never produces published conversion estimates. Public Pages serves a static, verified export of the recorded benchmark; it does not run a model or accept uploads.

The local operator UI runs the same report interface with an explicit run button. It serves only loopback, uses fixed synthetic fixtures, and can call the existing local Ollama model in the agent modes.

```bash
python scripts/export_investigation_replay.py
cd web && npm ci && npm run build && cd ..
python scripts/serve_investigation.py
```

Open the printed local URL. The deterministic baseline remains the reliable default; the two agent modes are an engineering experiment, not a guarantee of higher numerical accuracy. The report records real models' selections, not model-generated numbers. The V2 suite confirmed 8 verifiable cases and blocked all 4 invalid cases in both agent modes; specialist reference selection was complete in 12/12 cases versus 8/12 for single-agent, using 48 versus 24 model calls. Long-term user value and production scale have not been established.


```bash
python3.11 -m venv .venv-investigation
source .venv-investigation/bin/activate
python -m pip install --require-hashes -r requirements.investigation.txt
PYTHONPATH=src python -m pytest -q tests
python scripts/investigate_conversion.py --case-id case-02
python scripts/run_investigation_benchmark.py --modes baseline --output /tmp/conversion-baseline.json
python scripts/run_investigation_benchmark.py --scripted --output /tmp/conversion-scripted.json
```

The operator CLI defaults to verified deterministic findings and accepts synthetic case IDs or explicitly selected project-local features. The `--mode single` and `--mode multi` options invoke local agent workers; use only for experiments. Install `requirements.investigation-spark.txt` in the same environment for the optional local Parquet adapter (Java 17 required). See `python scripts/investigate_conversion.py --help`.

An external local agent can also call the deterministic baseline through the optional read-only stdio MCP tool, without invoking nested LLMs. See [local MCP setup](docs/local-investigation-mcp.md) for a client configuration, synthetic default, and explicit local session-feature opt-in. The public workbench remains a static replay; no public MCP endpoint is deployed.

Scripted evaluation tests the actual agent runtime plumbing without model calls. The live comparison is opt-in and uses an existing local `qwen2.5:3b-instruct` model. See the protocol for reproduction and interpretation.

## Highlights

- Spark-based ingestion with schema enforcement and parquet partitioning
- Session-level feature engineering and label creation
- Baseline logistic regression model with leakage-aware feature filtering
- Time-based split when dates are available; random fallback otherwise
- Metrics, figures, and dashboard-ready aggregates in `reports/`
- Local and GCP execution paths wired through the Makefile

## Table of contents

- [Case study (EN)](docs/case-study.md)
- [Case study (FR)](docs/case-study.fr.md)
- [Demo script](docs/demo-script.md)
- [Architecture & data flow](#architecture--data-flow)
- [Implementation map](#implementation-map)
- [Reproducibility contract](#reproducibility-contract)
- [Dataset strategy](#dataset-strategy)
- [Local vs GCP parity](#local-vs-gcp-parity)
- [Limitations & next improvements](#limitations--next-improvements)

## 3-minute Quickstart

```bash
make setup
./scripts/download_data.sh
make rerun_all_force
make dashboard
```

## Implementation map

- [`src/clickstream/pipelines/to_parquet.py`](src/clickstream/pipelines/to_parquet.py) — schema enforcement + parquet partitioning
- [`src/clickstream/pipelines/build_features.py`](src/clickstream/pipelines/build_features.py) — sessionization + features + labels
- [`src/clickstream/pipelines/train.py`](src/clickstream/pipelines/train.py) — MLlib pipeline + leakage filtering + splits
- [`src/clickstream/pipelines/export_dashboard_data.py`](src/clickstream/pipelines/export_dashboard_data.py) — dashboard aggregates
- [`config.yaml`](config.yaml) + [`config.gcp.yaml`](config.gcp.yaml) — config‑only portability

## Architecture & data flow

ASCII (quick scan):

```
raw CSVs
  -> to_parquet (clean + partition)
    -> session_features (aggregate + label)
      -> train/test split + model
        -> evaluation metrics + plot
          -> dashboard aggregates (JSON + parquet)
            -> Streamlit app
```

Mermaid (docs/architecture.mmd):

```mermaid
flowchart LR
  A[Raw clickstream CSVs] --> B[to_parquet]
  B --> C[build_features]
  C --> D[train]
  D --> E[evaluate]
  E --> F[export_dashboard_data]
  F --> G[Streamlit dashboard]
```

## Pipeline at a glance

```
raw CSVs
  -> to_parquet (clean + partition)
    -> session_features (aggregate + label)
      -> train/test split + model
        -> evaluation metrics + plot
          -> dashboard aggregates (JSON + parquet)
            -> Streamlit app
```

## Architecture

### Components

- Orchestration: `Makefile` targets call pipeline entry points in
  `src/clickstream/pipelines/`.
- Config layer: `config.yaml` (local) and `config.gcp.yaml` (GCP) define paths,
  features, splits, and Spark settings.
- Compute: Spark sessions configured in `src/clickstream/spark.py`.
- Storage: local filesystem or GCS via `src/clickstream/utils/storage.py`.
- Modeling: Spark ML logistic regression (`train.py`) with leakage filtering.
- Reporting: metrics/figures plus dashboard-ready aggregates in `reports/`.
- Visualization: Streamlit app in `dashboard/app.py`.

### System view (local or GCP)

```
          +----------------------+
          |   Makefile / CLI     |
          +----------+-----------+
                     |
                     v
        +--------------------------+
        | Spark pipelines (PySpark)|
        |  - to_parquet            |
        |  - build_features        |
        |  - train / evaluate      |
        |  - export_dashboard_data |
        +------------+-------------+
                     |
                     v
   +-----------------------+   +-------------------+
   | data/processed (GCS)  |   | reports/ (GCS)    |
   | events, features, etc |   | metrics, figures  |
   +-----------+-----------+   +---------+---------+
               |                         |
               v                         v
         +-----------+            +----------------+
         | models/   |            | dashboard/     |
         | logreg/   |            | aggregates     |
         +-----------+            +--------+-------+
                                          |
                                          v
                                   +-------------+
                                   | Streamlit   |
                                   | dashboard   |
                                   +-------------+
```

### Storage mapping (default)

- Local:
  - Raw: `data/raw/`
  - Processed: `data/processed/`
  - Reports: `reports/`
  - Models: `models/`
- GCP (defaults in `config.gcp.yaml`):
  - Raw: `gs://clickstream-bigdata-raw`
  - Processed: `gs://clickstream-bigdata-processed`
  - Reports + Models: `gs://clickstream-bigdata-reports`

## Repository layout

- `config.yaml`: local paths, dataset, features, and Spark settings
- `config.gcp.yaml`: GCS paths and Dataproc settings
- `Makefile`: pipeline orchestration and GCP helpers
- `src/clickstream/`: Spark pipelines, config, and utilities
- `src/01_download_data.py`: Kaggle dataset downloader (optional)
- `dashboard/`: Streamlit app + Dockerfile
- `data/`: raw, interim, processed datasets
- `models/`: saved Spark ML models (default: `models/logreg/`)
- `reports/`: metrics, figures, and dashboard aggregates
- `scripts/`: GCP scripts for Dataproc Serverless
- `notebooks/`: exploratory notebooks (kept lightweight)

## Prerequisites

- Python 3.9+ (tested on 3.9.6)
- Java 8 or 11 for Spark
- `pyspark` (installed via requirements or conda)
- Optional: Google Cloud SDK (`gcloud`, `gsutil`) for GCP runs

## Quickstart (local)

1) Create the environment and install dependencies:

```bash
make setup
```

Or with conda:

```bash
conda env create -f environment.yml
conda activate clickstream
```

2) Validate your environment (Java, Spark, filesystem):

```bash
make env_check
```

3) Prepare raw data (choose one):

- Kaggle or external CSVs: place raw files in `data/raw/` matching
  `dataset.file_pattern` in `config.yaml` (default: `{month}.csv`).
- Kaggle API downloader (optional):

```bash
python src/01_download_data.py \
  --dataset retailrocket/ecommerce-dataset \
  --months 2019-Oct 2019-Nov \
  --outdir data/raw
```

- Synthetic data generator:
  `make download_data` will generate synthetic CSVs when
  `dataset.url_template` is empty. If you use synthetic data, update the
  ingestion schema in `src/clickstream/pipelines/to_parquet.py` or provide raw
  CSVs that match its required columns (see "Data schema" below).

4) Run the pipeline:

```bash
make to_parquet
make build_features
make train
make evaluate
make plots
```

5) Build dashboard aggregates and launch the app:

```bash
make dashboard_data
make dashboard
```

### One-command rerun

```bash
make rerun_all_force
```

### Smoke run (small sample)

```bash
make smoke
```

The smoke target writes to `data/processed_smoke/` and uses
`reports/*_smoke.json` summaries.

## Data schema and expectations

### Ingestion schema (required by `to_parquet`)

The ingestion step expects Kaggle-style clickstream CSVs with these columns:

```
event_time, event_type, product_id, category_id, category_code, brand,
price, user_id, user_session
```

If your raw data uses different field names (for example synthetic data with
`session_id`), update the schema in
`src/clickstream/pipelines/to_parquet.py` or transform your CSVs before running
`make to_parquet`.

### Raw file size check

`make verify_raw` enforces a minimum raw file size (default 100 MB). For smaller
datasets or synthetic data, set `dataset.min_raw_size_mb` in `config.yaml` or run:

```bash
python src/utils/verify_raw.py --config config.yaml --min-size-mb 1
```

## Configuration

Primary controls live in `config.yaml`:

- `paths`: local locations for data, models, and reports
- `dataset`: months, file patterns, synthetic data options
- `features`: numeric features, label column, feature vector column
- `leakage_columns`: denylist for feature leakage protection
- `split`: time-based split configuration
- `training`: logistic regression hyperparameters
- `evaluation`: classification threshold
- `processing`: overwrite and chunking options
- `spark`: Spark app name, master, shuffle partitions, timezone

For GCP runs, update `config.gcp.yaml` to point at your buckets and adjust the
Dataproc settings if needed.

## Outputs and artifacts

After a full local run, you should see:

- `data/processed/events_parquet/`: cleaned, partitioned events
- `data/processed/session_features/`: session-level features + labels
- `data/processed/train/` and `data/processed/test/`
- `models/logreg/`: trained Spark ML model
- `reports/ingestion_summary.json`: ingestion stats and time range
- `reports/features_summary.json`: feature row counts and positive rate
- `reports/metrics.json` and `reports/metrics.csv`: evaluation metrics
- `reports/figures/metrics.png`: metrics visualization
- `reports/dashboard/`: JSON + parquet aggregates for Streamlit

Note: `reports/` and `models/` are committed to provide example outputs; regenerate
from scratch with `make rerun_all_force` (or `make run_all` after data download).

### Visuals (low effort, high impact)

- Metrics plot: `reports/figures/metrics.png`
- Dashboard screenshot: capture after `make dashboard` and place in `docs/screenshots/`

## Dashboard

The Streamlit app reads only precomputed aggregates (fast and laptop-friendly).

Run locally:

```bash
make dashboard
```

Point to a custom location:

```bash
export DASHBOARD_DATA_DIR=reports/dashboard
export REPORTS_ROOT=reports
streamlit run dashboard/app.py
```

The dashboard also supports GCS paths (requires `gcsfs`).

## GCP migration approach

This project is structured to run the same Spark jobs locally or on Dataproc
Serverless. The migration to GCP is accomplished by configuration and packaging
changes rather than code rewrites:

1) **Path externalization**: all data, report, and model paths are defined in
   `config.yaml`. Switching to cloud storage is done by using `config.gcp.yaml`
   with `gs://` paths.
2) **GCS-aware IO**: helpers in `src/clickstream/utils/storage.py` detect GCS
   paths and route reads/writes through Spark's Hadoop filesystem.
3) **Source packaging**: `scripts/gcp_package.sh` zips `src/clickstream` into
   `clickstream_pkg.zip` and uploads it to the reports bucket.
4) **Serverless execution**: `scripts/gcp_submit.sh` submits each pipeline step
   as a Dataproc Serverless batch using the package zip and `config.gcp.yaml`.
5) **Dependencies**: Dataproc installs Python deps listed in
   `requirements.gcp.txt` per batch.
6) **Dashboard on GCS**: the Streamlit app can read `reports/dashboard` from GCS
   by setting `DASHBOARD_DATA_DIR` to a `gs://` path.

If you rename buckets or change regions, update `config.gcp.yaml` and the
bucket values referenced in the scripts under `scripts/`.

## Run on Google Cloud (Dataproc Serverless)

Prerequisites:

- Install and authenticate the Google Cloud SDK (`gcloud auth login`).
- Set project and region (example):

```bash
gcloud config set project clickstream-bigdata
gcloud config set dataproc/region europe-west1
```

Run the pipeline on GCP:

```bash
make gcp_auth_check
make gcp_setup
make gcp_upload_raw
make gcp_package
make gcp_run_all
```

What this does:

- Uploads raw CSVs to GCS
- Packages `src/clickstream` and uploads to the reports bucket
- Runs Spark jobs in Dataproc Serverless using `config.gcp.yaml`
- Installs dependencies from `requirements.gcp.txt` per batch

## Troubleshooting

- Spark hangs on macOS: set `SPARK_LOCAL_IP=127.0.0.1`.
- Java not found: install Java 8 or 11 and ensure `JAVA_HOME` is set.
- Raw data mismatch: confirm columns match the ingestion schema.
- Small datasets failing `verify_raw`: lower `dataset.min_raw_size_mb`.
- Time split not used: ensure `session_date` is present and has multiple dates.

## Manual module execution

If you prefer running modules directly:

```bash
PYTHONPATH=src python -m clickstream.pipelines.to_parquet --config config.yaml
```

The Makefile exports `PYTHONPATH=src` automatically.

## Reproducibility contract

**Deterministic / controlled**
- All paths and processing settings are pinned in `config.yaml` / `config.gcp.yaml`.
- Feature columns and leakage denylist are explicit in config.
- Outputs land in stable artifact locations (`reports/`, `models/`).

**Potentially non‑deterministic**
- Random split when no time column is available.
- Minor Spark execution variance between local and serverless environments.

**Rerun contract**
```bash
make rerun_all_force
```

## Dataset strategy

Why externalize the dataset:
- Keeps the repo light and compliant (no large or private data committed).
- Enables deterministic, public reproduction for reviewers.
- Supports BYO data with config-only changes.

## Local vs GCP parity

The pipeline is portable by configuration:
- `config.yaml` → local paths and Spark settings
- `config.gcp.yaml` → `gs://` paths and Dataproc settings
- No code changes are required to switch environments

## Limitations & next improvements

- Baseline model only (logistic regression).
- No experiment tracking server or model registry.
- Dashboard uses precomputed aggregates (not real‑time).

Next improvements:
- Add MLflow tracking + registry.
- Add CI checks that validate output artifacts.
- Scheduled Dataproc runs + monitoring alerts.

## Dataset

Option A: Public GCS dataset (no login required)

- Bucket: `gs://clickstream-bigdata-raw`
- Objects:
  - `gs://clickstream-bigdata-raw/2019-Oct.csv`
  - `gs://clickstream-bigdata-raw/2019-Nov.csv`
- HTTPS downloads:
  - `https://storage.googleapis.com/clickstream-bigdata-raw/2019-Oct.csv`
  - `https://storage.googleapis.com/clickstream-bigdata-raw/2019-Nov.csv`

Download with the helper script (defaults to the public bucket and downloads into `data/raw`, which is git-ignored):

```bash
./scripts/download_data.sh
```

Download from a different public GCS prefix or bucket:

```bash
GCS_DATASET_URI=gs://your-bucket/your-prefix ./scripts/download_data.sh
```

Option B: Bring your own dataset

1) Place raw CSV files in `data/raw/`.
2) Ensure filenames match `dataset.file_pattern` in `config.yaml` (default: `{month}.csv`).
3) Run the pipeline as usual.

Note for private/custom buckets: authenticate first with `gcloud auth login` (and
`gcloud auth application-default login` if using ADC-based tools).

## Related work and links

Part of a documented engineering portfolio; every claim here is checkable against the code.

- **Case study:** [Cloud Analytics ML Pipeline — engineering case study](https://syedtashfin.com/case-studies/cloud-analytics-ml-pipeline)
- **Other projects:** [OpsPilot](https://github.com/SyedTashfin/OpsPilot) · [LLM Council](https://github.com/SyedTashfin/Local-Multi-LLM-Orchestrator) · [Multi-Tenant GitOps Lab](https://github.com/SyedTashfin/Outsight-MultiTenant-GitOps-Lab) · [Thales Video Indexing](https://github.com/SyedTashfin/Thales-optronic-video-indexing)
- **Profile:** [github.com/SyedTashfin](https://github.com/SyedTashfin) · [syedtashfin.com](https://syedtashfin.com)
- **Upstream open source:** [contribution record](https://syedtashfin.com/open-source)
