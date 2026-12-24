# Prepare a local session-feature export from minimal event data

An operator does not need to supply product IDs, prices, brands, or customer data to investigate session conversion. The normalized importer accepts an intentionally small local CSV contract and materializes the existing typed Parquet input. It never grants an AI agent permission to import data.

## Input contract

The file must be UTF-8 with this exact header and three fields per row:

```csv
session_id,event_timestamp_utc,event_name
opaque-001,2027-01-04T08:30:00Z,other
opaque-001,2027-01-04T08:40:00Z,purchase
opaque-002,2027-01-04T23:59:00Z,other
opaque-002,2027-01-05T00:02:00Z,purchase
```

- `session_id` is an opaque source session key, globally unique across original sessions (repeated on events in the same session), not an email, address or customer identifier. The issuer is responsible for collision-free mapping.
- `event_timestamp_utc` must be a canonical UTC `Z` timestamp, with optional fractional seconds up to six digits.
- `event_name` is exactly `purchase` or `other`; map the original event taxonomy deliberately before import.
- Include **complete sessions**, including events after midnight and after the end of a reporting window. The session belongs to the UTC date and hour of its earliest event. If the export truncates sessions, purchase attribution can be wrong. The importer requires an explicit attestation but cannot prove completeness.
- Repeated timestamps/rows are preserved. `num_purchases` counts purchase event occurrences, not deduplicated orders or revenue. The binary converted-session flag is any purchase event in that session.

Limits are 16 MiB, 100,000 events and 10,000 distinct sessions; malformed, excessive or unsafe input fails closed instead of being truncated. Original source session keys are used only in bounded local memory to aggregate events and never written to the resulting Parquet. The importer replaces them with fresh local ordinals, sorts the typed aggregates and validates the Parquet by reading it back. The output is the existing five-column session feature contract, not a reconstruction of user identities.

## Import an approved file

Use a controlled checkout with **no existing** `data/processed/session_features`. The importer never overwrites that canonical output. Do not run imports and investigations concurrently on the same checkout.

Python 3.11 and Java 17, using existing hash-pinned local Spark dependencies:

```sh
python3.11 -m venv .venv-investigation-mcp
. .venv-investigation-mcp/bin/activate
python -m pip install --require-hashes -r requirements.investigation-mcp.txt -r requirements.investigation-spark.txt
python scripts/import_normalized_events.py --input /absolute/approved-normalized.csv --complete-sessions
```

The operator chooses the input file; no MCP, HTTP or browser upload endpoint calls this tool. The CLI fails if it detects remote Spark or injected launcher configuration. Run in a clean local environment. It creates private directories and stages a complete validated Parquet file before publishing a new target via no-replace semantics. If publication is reported as uncertain after the file is linked, inspect the operator-controlled output before acting; do not retry blindly or remove an existing dataset. The path checks assume a trusted operator-controlled tree, not protection from malicious same-user filesystem changes.

The CLI prints a receipt containing counts and input/selected projection hashes. The raw CSV SHA-256 binds the bytes read and may itself be sensitive. Neither the digest nor the attestation proves that the export describes complete sessions or authentic source events.

Next, configure approved date comparisons using [the local investigation registry](local-evidence-packs.md#use-your-approved-local-data). MCP and the local web workspace can read the resulting aggregate evidence; they cannot import CSV files or select arbitrary source paths.

## Mapping guidance for GA4-style data

Metric Evidence does not connect to Google Analytics or BigQuery. The operator may prepare a normalized CSV from an authorized export:

- Use a locally generated opaque composite of the source namespace (property or stream, if combining sources), unique user pseudonym and session identifier, rather than assuming a GA4 `ga_session_id` alone is globally unique.
- Convert the source event timestamp (microseconds since Unix epoch in GA4 export) to UTC `Z`, not the reporting-timezone `event_date`.
- Map the documented purchase event to `purchase` and all other events to `other`; retain complete sessions and all relevant purchase events.
- Avoid including raw user IDs, customer information, product details or monetary amounts. This simple session conversion contract is not an exact reconstruction of GA4 reporting, modeled events or deduplicated orders. Session attribution and time-zone definitions can differ.

See Google's [BigQuery export schema](https://support.google.com/analytics/answer/7029846?hl=en) and [export versus UI guidance](https://developers.google.com/analytics/blog/2023/bigquery-vs-ui). No Google account, query, dataset, or BigQuery charges are required to run this product.

## Verification

The importer tests exercise strict parsing, byte/event/session limits, cross-midnight and repeated purchases, symlink rejection, output safety, and actual local Spark readback. A disposable synthetic import of 84 events produced 48 sessions, 18 converted sessions and 36 purchase event occurrences. A named registry investigation measured 12/24 → 6/24 converted sessions (−25 percentage points), matching independent counts. The importer and pack projection fingerprints agreed. No customer data or actual GA4 export was used.

The [bounded scale report](../reports/evidence-packs/scale-2026-12-24/) records actual imports and investigations at 400, 2,000 and the 10,000-session cap, source verification at the cap, and refusal of 10,001 sessions before publication. Those are synthetic local measurements, not production throughput guarantees.
