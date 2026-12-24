# Local evidence pack acceptance — 24 December 2026

**Passed:** controlled, synthetic raw-event ingestion → original PySpark feature pipeline → named evidence-pack investigation via CLI, local MCP (official Python SDK), and loopback HTTP. This is a reproducibility and integration test, not a customer dataset or production load test.

The [raw report](run.json) contains the nine actual aggregate packs, independent oracle values, timings, dependency versions and 30 source/lock fingerprints. Report SHA-256: `98797b893875d7698f84632331bdb98eb7fbbf7b1f2aee978b0a68a4b00c8cb5`. All 30 fingerprints matched the checkout before publication.

| Metric / investigation | Predeclared independent calculation | CLI / MCP / HTTP |
| --- | --- | --- |
| Original pipeline | 959 events → 400 distinct sessions; 28 converted (7%) | Matched |
| Week 1 vs 2 | 8% → 5%, −3 pp | Exact pack parity |
| Week 2 vs 3 | 5% → 5%, 0 pp | Exact pack parity |
| Fortnight comparison | 6.5% → 7.5%, +1 pp | Exact pack parity |
| Repeat unchanged source | Same canonical pack SHA-256 | Matched |
| Change one selected W2 AM session | Same row count, different input and pack SHA; after numerator +1 | Matched |
| Verify original artifact after source change | Offline consistency still valid; source-aware recheck fails | Matched |

All three investigations also matched independently specified AM/PM counts and both decomposition contributions. A cold Spark invocation per transport took roughly 2.98–3.13 seconds on this Mac; the complete run took 51.51 seconds, including pipeline construction, nine transport calls, source mutation and verification. These times are local observations, not latency or scale guarantees.

Environment: Python 3.11.14, PySpark 3.5.1, Java 17.0.17, MCP Python SDK 1.30.0, PyYAML 6.0.5, arm64 macOS. No model calls, remote endpoints, customer data or paid APIs.

Reproduce from repository root in an isolated Python 3.11 environment with Java 17:

```sh
python -m pip install --require-hashes -r requirements.investigation-mcp.txt -r requirements.investigation-spark.txt -r requirements.investigation-acceptance.txt
python scripts/run_evidence_pack_acceptance.py --output /tmp/metric-evidence-acceptance-new.json
```

The harness creates fresh disposable copies, generates 100,052 bytes of coherent synthetic events, and invokes the existing ingestion and feature stages. It does not read the user's local datasets. Re-run timings will vary; the deterministic pack content and independent oracle agreement are the relevant gates. The loopback HTTP API is exercised directly in this report; browser functionality is covered separately by Playwright and live local testing.

Separate actual browser test: the opt-in loopback workspace ran both a verified and a withheld fixture on 1440, 390 and 320 px viewports. Initial JSON reserialization silently normalized integral floating-point values, invalidating the Python canonical hash even though the parsed JavaScript objects agreed. The corrected download preserves the validated original HTTP bytes. The downloaded file was byte-identical to the frozen pack and passed both offline and source-aware CLI verification. The real HTTP browser roundtrip is now a CI gate.
