# Patched Spark runtime compatibility — 24 December 2026

The archived measured baseline used PySpark 3.5.1. The current patch-level lock uses [PySpark 3.5.10](https://pypi.org/project/pyspark/3.5.10/) with Py4J 0.10.9.7 and the supported Python 3.11 / Java 17 local runtime. This is a compatibility check, not a new performance benchmark or a claim that the dependency graph is vulnerability-free.

- Linux CI at [PR #11, exact verified run](https://github.com/SyedTashfin/Cloud-Analytics-ML-Pipeline/actions/runs/51497186607) installed the hash-pinned patched runtime and passed all CLI/MCP/HTTP transport checks. It compared all nine packs and the changed-source pack to the historical measured artifacts and asserted the actual Spark version.
- An independent new native macOS arm64 environment (Python 3.11.14, Java 17.0.17, Spark 3.5.10, MCP 1.30.0) installed the exact locks and passed `pip check`. The actual synthetic acceptance took 49.664 seconds: 959 events → 400 Spark sessions, three comparisons, nine exact packs, and the changed-source pack all identical to the earlier 3.5.1 study. Source-aware verification of the original correctly rejected the mutation.

[Raw native compatibility report](run.json), SHA-256 `381147c35d39eeeaa600c06997a70b5eae2a18f2964f87168162f7cf31e3f0fb`. All 37 recorded source-file hashes match `study/patched-native-2026-12-24` / `e8a8a2ca4a11f5efc8ed858b530c10fcedcb2afd`. The earlier empirical reports and original source tags remain unchanged. No model calls, customer data or paid service were used.

The [runtime review](../../../docs/runtime-compatibility.md) records remaining dependency advisories and the trusted-input local-only requirement.
