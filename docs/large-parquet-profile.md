# Experimental larger Parquet profile (operator only)

The default evidence pack v1 remains the recommended path for approved normalized CSVs and agent integration. A separate experimental v2 profile allows a local operator with an existing compatible Parquet export to investigate up to 100,000 selected sessions while avoiding collection of individual session records in Python. It does not expand the normalized CSV importer, MCP server, web workspace or v1 wire contract.

## Run and verify a saved investigation

Install the current supported hash-pinned local Spark runtime (Python 3.11, Java 17), use an operator-controlled immutable export at `data/processed/session_features`, and author a local registry as in the [operator guide](local-evidence-packs.md#use-your-approved-local-data). The required Parquet columns are `user_session` (string), `session_date` (date), `hour_of_day`, `purchase_in_session` and `num_purchases` (integral). This profile accepts only an explicitly named `local_session_features` definition; no arbitrary source path, SQL, date range, model, or remote Spark cluster can be selected by an agent.

```sh
mkdir -p .investigation-runs
python scripts/investigation_large.py run --registry analysis.registry.local.json \
  --investigation week-over-week --output .investigation-runs/large-week.evidence-pack.json
python scripts/investigation_large.py verify .investigation-runs/large-week.evidence-pack.json \
  --check-source --registry analysis.registry.local.json
```

A [synthetic 25,000-session v2 pack](../reports/evidence-packs/large-profile-2026-12-24/large-pack-v2-current.json) can be checked without Java or Spark:

```sh
python scripts/investigation_large.py verify reports/evidence-packs/large-profile-2026-12-24/large-pack-v2-current.json \
  --expected-sha256 c6847f5d09f220fd8dc3f89b4fbe6dd950d32715edfe23abb1b1c96fb4c737ec
```

The v2 result has a strict separate profile and versioned calculation fingerprint, quality and comparison evidence, ordered claims, and two projection fingerprints. The streamed selected-input encoding agrees with v1 on equivalent data, but the **pack format, evidence IDs and pack digest are different**. Use the version-matched verifier, and retain the original JSON bytes. A trusted independent digest checks the expected artifact; source-aware verification reruns the approved investigation and compares the complete digest. Neither proves source authorship or authorization. Invalid data fails closed; insufficient data yields a valid withheld pack without rates or converted counts.

## Architecture and bounds

The JVM validates typed rows and exact selected-session uniqueness, then aggregates the four before/after × AM/PM cells. The driver receives only a validation record, at most four cohort-count records and at most 20,000 distinct typed projection groups with multiplicities (not raw session IDs). The grouped counts independently reconstruct the JVM counts, and the canonical repeated-row fingerprint is streamed without building an expanded list. A separate Fraction-based offline verifier checks ratios, counts, attribution equality and every projected claim reference.

Limits: 100,000 selected sessions, 20,000 distinct groups, 256 files, 128 MiB physical file bytes, 64 KiB artifact and a 180-second local worker deadline; Spark uses `local[2]` with two shuffle partitions. Physical byte limits do not bound decompressed data, CPU or every scan cost. At high cardinality a group can represent just one session; the bound is on grouped collection rather than a privacy guarantee. The source must be a trusted, immutable operator-produced export, not an arbitrary uploaded Parquet file. Metadata checks are not a transaction. The tool never starts a distributed cluster or remote/hosted analytics service.

This CLI writes only to an explicit new private file (0600, no replacement), or returns the artifact to stdout. Interrupted jobs terminate their worker process group before returning; publication uncertainty after the final link retains the complete file, so inspect it rather than retry automatically. Keep real aggregates private, including on abstentions, and do not send them to a cloud-backed agent without authorization.

[Actual bounded studies and CLI acceptance evidence](../reports/evidence-packs/large-profile-2026-12-24/). The larger profile is experimental; it was slower than v1 at 10,000 sessions on the measured host. The purpose is bounded driver collection and larger approved Parquet input, not a latency or production capacity claim.
