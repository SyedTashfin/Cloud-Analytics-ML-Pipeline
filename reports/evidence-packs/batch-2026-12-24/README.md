# Operator batch timing study — 24 December 2026

A recurring analytics review often repeats several approved comparisons. The operator batch command reuses one local Spark runtime and exports one verified bundle containing unchanged individual evidence packs. It does not expose a batch-write tool to agents.

## Results

| Approved comparisons | Repetition | Sequential CLI | Batch | Sequential / batch |
| --- | --- | ---: | ---: | ---: |
| 3 | Sequential first | 8.451 s | 3.123 s | 2.71× |
| 3 | Batch first | 7.776 s | 3.028 s | 2.57× |
| 16 | Batch first | 46.042 s | 4.493 s | 10.25× |
| 16 | Sequential first | 46.448 s | 4.491 s | 10.34× |

Both repetitions used 959 generated events, 400 complete sessions and the exact implementation commit `a4f4099fb843f51e7a348f14121adc39f11b6a5c`. The 16-investigation registry includes 15 valid comparisons and one legitimate empty-period abstention. Every canonical individual pack and its digest matched its bundled counterpart; bundle digests were identical across repetitions. Offline verification was measured separately. Import time is excluded. No model calls, user data or external services were used.

The second run overlapped a short independent local Spark regression. Neither repetition controls other scheduler or filesystem effects; these two exploratory measurements are **not** a production latency distribution, capacity or throughput guarantee. Startup reuse is a plausible contributor, not isolated experimentally. See [replication notes](replication-notes.md).

## Reproduce

Install the hash-pinned Spark environment with Python 3.11 and Java 17, then use a **new output path**:

```sh
python scripts/run_registry_batch_study.py --source-commit a4f4099fb843f51e7a348f14121adc39f11b6a5c \
  --order original --output /tmp/batch-study-forward.json
python scripts/run_registry_batch_study.py --source-commit a4f4099fb843f51e7a348f14121adc39f11b6a5c \
  --order reverse --output /tmp/batch-study-reverse.json
```

The script archives only committed source, creates a disposable synthetic export, and compares exact pack objects. The source commit can be replaced with current HEAD for a new experiment; prior reports must not be overwritten. Later reliability changes to interruption cleanup and directory sync are independently regression-tested; these timings refer to the measured predecessor, not the later implementation.

## Raw artifacts

- [`first-measured-report.json`](first-measured-report.json), SHA-256 `b42a21652c09f7c87df9f70b1e1f8bcd11869335da6392736073a639efc29d90`
- [`second-measured-report.json`](second-measured-report.json), SHA-256 `2f23c1e3fab0b7334496a145b3d6a36286720d30362a0ad2fc8297fe0f1c453d`
- Exact measured harness files are retained for audit. The first is a historical local script with fixed disposable scratch paths; use the repo-portable second script for reproduction.
