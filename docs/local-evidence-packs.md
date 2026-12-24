# Reusable evidence packs

Metric Evidence provides a narrow capability for product analysts or their AI agents: check how a conversion rate changed between two specified periods and separate the within-cohort effect from the traffic-mix effect. The result is a structured, independently checkable artifact instead of an unsupported narrative. It is not generic root-cause analysis and it is not a substitute for a semantic layer.

A registry is an operator-authored allowlist. It lets an analyst save several commonly used comparisons, run them locally, and share only the intended aggregate evidence with another approved tool. A general agent never needs a shell, SQL access, the source path, or another inference call.

## Try three frozen investigations

Python 3.11 on macOS/Linux (or a POSIX-compatible environment) and a local checkout are sufficient for the deterministic synthetic CLI; no token, endpoint or Spark is used.

```sh
python3.11 scripts/investigation_pack.py list --registry examples/registry.frozen.json
mkdir -p .investigation-runs
python3.11 scripts/investigation_pack.py run --registry examples/registry.frozen.json \
  --investigation conversion-decline --export .investigation-runs/decline.evidence-pack.json
python3.11 scripts/investigation_pack.py verify .investigation-runs/decline.evidence-pack.json
python3.11 scripts/investigation_pack.py verify .investigation-runs/decline.evidence-pack.json \
  --check-source --registry examples/registry.frozen.json
```

The example is intentionally synthetic: 41/100 before, 22/100 after, a 19 percentage-point decline; within-cohort decline −10 points and traffic mix −9 points. Try `duplicate-session` to see why the comparison is withheld. No model is invoked. Export refuses to overwrite an existing file.

## Use your approved local data

For teams without the original retail schema, the [minimal operator CSV importer](normalized-event-import.md) prepares compatible Parquet from only opaque session IDs, UTC event timestamps and a purchase/other event classification.

The input adapter consumes the existing pipeline's local `data/processed/session_features` Parquet export, with one session row containing `user_session`, `session_date` (Spark DateType), integer `hour_of_day`, `purchase_in_session`, and `num_purchases`. Duplicate session identifiers, incompatible schema, invalid labels or dates, and an unreadable/changed export fail closed. Insufficient valid sample sizes produce an explicit abstention rather than a rate.

Install the optional, hash-pinned Spark dependencies in an isolated Python environment, plus Java 17:

```sh
python3.11 -m venv .venv-investigation-mcp
. .venv-investigation-mcp/bin/activate
python -m pip install --require-hashes -r requirements.investigation-mcp.txt -r requirements.investigation-spark.txt
```

Author a local `analysis.registry.local.json` (not committed) with the actual periods that you have permission to inspect:

```json
{
  "registry_version": 1,
  "investigations": [
    {
      "id": "week-over-week",
      "title": "Week over week",
      "metric": "session_conversion_daypart_v1",
      "source": "local_session_features",
      "periods": {
        "before": ["2027-01-04", "2027-01-10"],
        "after": ["2027-01-11", "2027-01-17"]
      }
    }
  ]
}
```

Each period is inclusive, at most 31 days, chronological, disjoint and UTC. The registry permits at most 16 approved investigations; the adapter limits selected rows to 10,000. That is a collection bound, not a byte or scan-time bound. The operator must keep the export immutable during the read; metadata checks are best-effort change detection, not a file transaction. Use an appropriately sized local dataset. Do not select wider or overlapping windows without considering privacy.

Replace the registry file in the three commands above with your local file and choose `week-over-week`. A source-aware recheck reads the currently approved source again and detects a changed selected projection or definition. Unselected rows and physical Parquet layout are outside this fingerprint's scope.

## Integrate a local MCP client

[Versioned JSON Schemas](../schemas/) allow external clients to check pack and registry structure without a running model or service. Schema validation does not replace the arithmetic and source verifier.

Examples for clients using `mcpServers` JSON configuration (use absolute paths on your machine):

```json
{
  "mcpServers": {
    "metric-evidence": {
      "command": "/absolute/clone/.venv-investigation-mcp/bin/python",
      "args": [
        "/absolute/clone/scripts/serve_investigation_mcp.py",
        "--registry",
        "/absolute/clone/examples/registry.frozen.json"
      ]
    }
  }
}
```

Ask the client to call `list_investigations({})`, then `compare_conversion({"investigation_id":"conversion-decline"})`. The ID must be in the startup allowlist; changing the registry file requires restarting the server. No title is treated as an instruction. Tools return a structured pack in memory; they cannot export a file or choose an arbitrary date, model, source path or query. The original [single-comparison MCP mode](local-investigation-mcp.md) still works.

### Hermes Agent

Native stdio interoperability was checked with Hermes Agent v1.0.8 in an isolated profile. Its MCP client discovered both tools and directly called the approved frozen investigation; the returned pack matched the CLI result (41% → 22%, −19 percentage points, SHA-256 `c8e4105157bb0868d0621c9b5e289e226fa96f9e67ec002abe6a39fad96a638a`). No model conversation or provider calls were tested, and no existing Hermes profile was changed.

Add the following to the chosen profile's `config.yaml`, using your own absolute checkout paths:

```yaml
mcp_servers:
  metric_evidence:
    command: "/absolute/clone/.venv-investigation-mcp/bin/python"
    args: ["/absolute/clone/scripts/serve_investigation_mcp.py", "--registry", "/absolute/clone/examples/registry.frozen.json"]
    tools:
      include: [list_investigations, compare_conversion]
      prompts: false
      resources: false
```

Run `hermes mcp test metric_evidence` to discover the two tools. A suitable **example prompt, not an LLM-tested evaluation**, is: “Call list_investigations, then compare_conversion with investigation_id conversion-decline. Cite only returned evidence IDs; do not infer causality or run other tools.” See the [official Hermes MCP guide](https://github.com/NousResearch/hermes-agent/blob/main/apps/docs/content/en/guides/use-mcp-with-hermes.md). Your agent's configured model provider may receive the aggregate tool result; the local MCP server itself does not call a model. Do not enable a real-data registry with a cloud-backed agent unless the owner has authorized that disclosure.

## One-command disposable local demo

After installing the optional MCP/Spark runtime and building the web app, run `python scripts/run_local_registry_demo.py` to generate known synthetic data in a new disposable project, import it, and start the local saved-investigation workspace. `--check-only` verifies three investigations against the independent oracle without starting the browser server. The normal server displays a loopback URL and cleans its disposable data on Ctrl-C. It never uses your existing session-feature export. The actual mobile browser demo was exercised for all three local imported comparisons; downloaded packs matched the original Spark pipeline acceptance hashes and passed CLI offline verification.

## Local review server

The registry HTTP runtime requires the MCP dependency lock even for frozen synthetic cases. The pure-Python CLI preview does not. Install the optional environment before enabling the saved workspace; for actual Parquet data, also install the Spark lock with Java 17.

```sh
python3.11 -m venv .venv-investigation-mcp
. .venv-investigation-mcp/bin/activate
python -m pip install --require-hashes -r requirements.investigation-mcp.txt -r requirements.investigation-spark.txt
```

Build the web app, then explicitly enable the registry on the existing loopback-only server:

```sh
python scripts/export_investigation_replay.py
(cd web && npm ci && npm run build)
python scripts/serve_investigation.py --registry examples/registry.frozen.json
```

Open the printed local URL, select **Saved investigations**, choose an approved definition and explicitly click **Run investigation**. Review the counts and evidence fingerprints; **Download JSON** is a deliberate local browser action that preserves the exact validated server bytes. The browser does not independently authenticate the source.

The server is bound to 127.0.0.1 and never needs a paid model for registry comparisons. The public website serves the recorded synthetic benchmark only. No local registry, source, or real-data pack is uploaded by these commands.

## Create a readable stakeholder handoff

The deterministic renderer checks an existing pack offline before producing a bounded Markdown report. It never recalculates from Parquet or invokes a model. It includes counts, rates, percentage-point components, evidence references, and the pack digest; a withheld result discloses a fixed reason and no conversion or small-cell figures.

```sh
python scripts/render_evidence_report.py .investigation-runs/decline.evidence-pack.json \
  --output .investigation-runs/decline.md
```

See the [verified synthetic report](../reports/evidence-packs/synthetic/conversion-decline.md) and [withheld report](../reports/evidence-packs/synthetic/duplicate-session.md). The report is still sensitive aggregate information and not proof of source authenticity. Export is private and no-overwrite, and nothing is sent automatically.

## Run an operator-owned batch

For a recurring review, process the entire approved registry in definition order with one local Spark runtime (no model). Existing individual packs are preserved exactly inside a versioned bundle. A valid abstention is a complete result; an execution failure or detected source change prevents a partial bundle from being published.

```sh
mkdir -p .investigation-runs
python scripts/investigation_batch.py run --registry examples/registry.frozen.json \
  --output .investigation-runs/weekly.evidence-bundle.json
python scripts/investigation_batch.py verify .investigation-runs/weekly.evidence-bundle.json \
  --check-source --registry examples/registry.frozen.json
```

Limits: at most 16 approved definitions, 10,000 selected rows each, 160,000 rows summed across comparisons, 256 KiB output and a 180-second child-process deadline. Repeated overlapping windows count toward the total. The local operator must provide an immutable source throughout the batch; metadata checks are best-effort, not a filesystem transaction. The batch is a CLI-only operation, not a new MCP or HTTP endpoint. Ctrl-C/SIGTERM clean up the child process group; an interrupted or failed prepublication run does not publish an artifact. If a link was already committed but directory durability fails, the complete file is retained and `publication_uncertain` is returned; inspect it rather than blindly retrying. Store real-data bundles in a private ignored directory, never in the public build or git.

Two [bounded timing repetitions](../reports/evidence-packs/batch-2026-12-24/) showed exact parity with sequential execution and lower total elapsed time from shared runtime startup. They were small synthetic tests, not production throughput or SLA claims.

## What verification establishes

An evidence pack includes its normalized definition, a versioned calculation fingerprint, the selected analytical input's SHA-256, typed result claims with evidence IDs, and a canonical content digest. An independent Fraction-based check derives rates and decomposition from the aggregate counts; the verifier rejects inconsistent fields and a changed digest.

- **Offline verification:** internal arithmetic, references, definition and versioned code, expected hash (if supplied). A self-contained digest is not a digital signature or proof of true source data; a self-consistent forgery is possible.
- **Expected digest:** compare to a trusted pack SHA-256 obtained independently.
- **Source-aware verification:** recompute against the currently approved source; matching fingerprints mean the analytical projection and output agree. This still does not establish source authorship or authorization.

Packs never contain raw session IDs, arbitrary model text, file paths or credentials. Aggregates (including counts on abstentions) and hashes can still disclose sensitive business information; overlapping windows may allow differencing. There is no differential privacy or OS sandbox. Keep real-data evidence packs private, and authorize any onward transfer separately before using a cloud-backed agent. Local execution is not permission to publish sensitive data. Use `.investigation-runs/` or the ignored `.evidence-pack.json` suffix for local artifacts.

See the [acceptance report](../reports/evidence-packs/acceptance-2026-12-24/README.md) for the actual raw-event → Spark → CLI/MCP/HTTP test and reproducible fixture.

See the [architecture decision](adr/0002-reusable-local-evidence-packs.md) and [original measured model evaluation](../reports/investigation/v2/README.md).
