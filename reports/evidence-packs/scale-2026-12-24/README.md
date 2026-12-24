# Bounded normalized-input scale check — 24 December 2026

**Passed:** three controlled synthetic volumes through the actual normalized CSV → private Parquet import → registered deterministic investigation pipeline. Independent closed-form counts and all cohort attribution terms matched; no model executed. This is a deliberately bounded exploratory study of the local implementation, not a production-scale performance claim.

| Sessions | Event rows | CSV bytes | Parquet bytes | Import (s) | Investigation/export (s) |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 400 | 826 | 48,444 | 3,811 | 3.35 | 2.93 |
| 2,000 | 4,130 | 242,052 | 11,837 | 3.37 | 2.54 |
| 10,000 | 20,650 | 1,210,092 | 52,146 | 3.49 | 2.96 |

Each volume represents the same planted −3 percentage-point conversion change (−2.5 within-cohort, −0.5 mix); exact counts scale proportionally. At 10,000 sessions, source verification succeeded (2.96s). At 10,001 sessions, the importer refused the input before publishing a dataset (0.074s). Pack digests matched across two exploratory runs.

[Raw measured report](run.json), SHA-256 `b16d469115d90c1e5670dab8b8d2b747e2443ab91b2773f7d36764f10c34b004`. All 16 source files and both dependency lock fingerprints matched the checkout. The final run took 21.76 seconds; environment is Python 3.11.14, Spark 3.5.1, Java 17.0.17, Py4J 0.10.9.7 on arm64 macOS.

The study records one cold execution per volume in the final run. Startup overhead, data distributions and machine configuration affect timing; these observations are neither latency guarantees nor evidence the application supports unbounded concurrent or warehouse-scale analyses. The 10,000 session limit is a deliberate safety boundary, not a claim about Spark's capacity.

Reproduce in an isolated Python 3.11 environment with Java 17 and the project's pinned Spark dependencies:

```sh
python scripts/run_normalized_scale_study.py --output /tmp/metric-evidence-scale-new.json
```

All input is generated inside disposable directories. This script never imports the operator's data or calls external services.
