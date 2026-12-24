# Spark-side aggregation and experimental v2 pack — 24 December 2026

The existing v1 product collects up to 10,000 bounded analytical rows after opaque identifier validation. We tested a separate Spark aggregation path that validates exact selected-session uniqueness in the JVM, computes four cohort counts, and streams a canonical analytical projection digest from grouped tuple multiplicities. It avoids per-session Python collection. The raw group histogram and session IDs are never published in an evidence pack.

## What the actual studies establish

The first study used four volumes (400, 10,000, 25,000, 100,000) with eight distinct grouped tuples. At 400 and 10,000, the experimental implementation matched v1 numerical results and exact selected analytical projection SHA; the larger cases matched independent rational counts and attribution. This favorable fixture is insufficient for a general scale claim, so a separate committed diversity fixture generated 31-day before/after windows with date/hour variation, different daypart weights and purchase-count skew.

| Selected synthetic sessions | Distinct groups (diverse fixture) | Date × hour combinations |
| ---: | ---: | ---: |
| 10,000 | 1,927 | 1,299 |
| 25,000 | 2,598 | 1,425 |
| 100,000 | 3,740 | 1,488 |

Every diverse case matched its independent Fraction oracle and projection encoding; the 10,000-session case also matched v1. The experimental driver collected only one validation record, up to four cohort records and bounded grouped tuples. In a separate deliberately hostile cardinality case, 20,000 groups were accepted and 20,001 refused before grouped collection. At that boundary a group may represent one session, so grouping is **not** privacy protection and does not guarantee compression. A 100,001-session input was refused in the contract tests.

**Negative timing result:** the experimental grouped path was slower than v1 at the smaller measured volumes (e.g. diverse 10,000 sessions: ~0.779 vs ~0.283s). Larger timings are exploratory warm local Spark measurements, not controlled latency distributions, throughput or production capacity guarantees. The initial diversity attempt exited before measurement because the default system Python worker was 3.9 while the pinned driver was 3.11; explicit `PYSPARK_PYTHON` and `PYSPARK_DRIVER_PYTHON` fixed this with identical source/fixture, no resampling. No customer data or model calls were used.

## Actual v2 CLI acceptance

A separate real operator CLI run on 25,000 diverse synthetic sessions produced a 4,424-byte version-2 pack with 2,598 groups, 13 claims and a −0.787192792 percentage-point change, verified with independent arithmetic. Offline verification and a source-aware rerun succeeded. Changing one selected session from nonpurchase to purchase changed the digest; source verification of the original correctly refused, while the original pack remained internally valid offline. Only the aggregate artifact and receipt are published. The experimental profile is opt-in and does not change v1, the normalized importer, MCP or HTTP interfaces.

## Release-candidate verification after independent review

An independent source review found that a rehashed offline pack could assert fewer projection groups than its four populated period/cohort cells permit. Before release, the verifier was tightened to check the minimum group count implied by all nonempty cells and both conversion labels in verified cells; cache cleanup now attempts both frames even if the first unpersist fails. A combined Spark test invocation also correctly refused a pre-existing worker gateway; the integration suites now use fresh interpreters rather than weaken that guard.

The corrected operator profile was rerun on native macOS with the patched Spark **3.5.10** lock. Actual tests: 11 aggregation, 11 pack and 12 CLI tests passed in separate interpreters. The [current 25,000-session pack](large-pack-v2-current.json) and [current receipt](acceptance-current.json) reproduce the same numerical comparison and both projection fingerprints as the predecessor. Because the verified calculation source changed, the pack digest and evidence IDs deliberately differ. Offline/source verification and mutation refusal again passed. The original 3.5.1 synthetic artifacts are kept unchanged as historical evidence, not the current sample. Use `study/large-profile-verified-2026-12-24` for the corrected measurement source, `bab7a5fd54f15365c9bbfe6dcd801781a9a77a37`.

## Reproduction

Fetch the exact source tag `study/spark-large-profile-2026-12-24` for the acceptance runner. Its ancestors `946ea7a3bac9f13b45d732b78e2e248a1835fc20` and `237416418538709c70f60a90cb95108ae6fc883d` are the original study and diversity sources. Use the archived pinned Python3.11/Java17/Spark lock from those exact source versions for reproduction, not arbitrary package upgrades; current product runtime compatibility is tested separately. Never use the archived runtime for untrusted source data.

```sh
# In separate fresh output paths, using the documented pinned runtime:
export PYSPARK_PYTHON="$(command -v python)"
export PYSPARK_DRIVER_PYTHON="$PYSPARK_PYTHON"
export SPARK_LOCAL_IP=127.0.0.1
python scripts/run_spark_aggregation_study.py --output /tmp/aggregation-study-new.json
python scripts/run_spark_aggregation_diversity_study.py --output /tmp/aggregation-diversity-new.json
python scripts/run_large_pack_acceptance.py --output-dir /tmp/large-pack-acceptance-new
```

The first two commands run their respective committed studies; the final command creates a disposable synthetic export and invokes the actual v2 operator CLI. For the current corrected pack, switch to `study/large-profile-verified-2026-12-24` and use its patched lock, then run only the final command with a new output directory. Keep historical raw results unchanged.

| Recorded artifact | SHA-256 |
| --- | --- |
| [Aggregation study](aggregation-study.json) | `e6bfa8004dc47741fd5a910026fb3e47fa9d4c6274edefe8a219f87b63080297` |
| [Diversity study](diversity-study.json) | `ab9b95a60075b4959a6751b558374024f6a13fd858fd45f4c90150d7d773e13f` |
| [Actual CLI pack](large-pack-v2.json) | `aaee551cd70712da0229199450ab7dfeff0d308c9db638689c05077db5281544` |
| [Historical acceptance receipt](acceptance-receipt.json) | `b3dc7515b9dbab5c5034b8010e94c02e7ce540db20fae70db6271077fa009f50` |
| [Current verified CLI pack](large-pack-v2-current.json) | `11a910019188deed883cb9c43070757dc58f83fc3528fbfe357bcf2a28e72997` |
| [Current acceptance receipt](acceptance-current.json) | `3286b8e194d2618cc441831093a57ecef279333eedb76a7da79f7309217c77b2` |

[Experimental operator guide](../../../docs/large-parquet-profile.md).
