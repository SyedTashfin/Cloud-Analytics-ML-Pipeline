# Local agent integration (MCP stdio)

An MCP-capable desktop agent can read the same deterministic aggregate evidence as
the operator CLI. This is a local tool endpoint, not a hosted API, a new model,
or a nested agent. It has one read-only tool: `compare_conversion`.
**No arguments are accepted**; the operator sets the input when configuring the server.
The response contains the same typed facts, evidence identifiers and quality status
as `investigate_conversion.py --mode baseline`. An abstention is a legitimate
result rather than a made-up answer.

## Install

From the repository root, on macOS/Linux with Python 3.11:

```bash
python3.11 -m venv .venv-investigation-mcp
source .venv-investigation-mcp/bin/activate
python -m pip install --require-hashes -r requirements.investigation-mcp.txt
```

The optional lock uses the official [MCP Python SDK](https://github.com/modelcontextprotocol/python-sdk)
v1.30.0 and includes pinned, hashed transitive dependencies and test tools.
It has no smolagents, inference provider or Spark dependency.

## Connect a local MCP client

For clients using an `mcpServers` JSON configuration, replace both absolute paths
with your local clone's paths. Refer to your particular client's MCP setup if its
configuration format differs.

```json
{
  "mcpServers": {
    "metric-evidence": {
      "command": "/absolute/clone/.venv-investigation-mcp/bin/python",
      "args": ["/absolute/clone/scripts/serve_investigation_mcp.py", "--case-id", "case-02"]
    }
  }
}
```

The default case is `case-02`; omit both case arguments to use it.
Ask your agent to call `compare_conversion` with `{}` and summarize the verified
change, citing the evidence IDs. It should report uncertainty if the tool abstains.
For an invalid synthetic case, configure `case-09` instead.

## Optional local session features

The setup above never reads local datasets. To explicitly permit aggregates from
the existing pipeline's `data/processed/session_features` Parquet export,
install the optional Spark lock in this environment (Java 17 required):

```bash
python -m pip install --require-hashes -r requirements.investigation-spark.txt
```

Replace the configuration's `args` with these operator-selected, disjoint,
inclusive dates (substitute the dates in your own existing export):

```json
[
  "/absolute/clone/scripts/serve_investigation_mcp.py",
  "--local-features",
  "--before-start", "2026-01-01",
  "--before-end", "2026-01-01",
  "--after-start", "2026-01-08",
  "--after-end", "2026-01-08"
]
```

If required by your client, set `JAVA_HOME` to your installed Java 17 path.
The agent cannot select a path, date, case, model, query or mode. Each call recomputes
the selected baseline with the existing CLI and its local-only Spark quality
contract (at most 10,000 selected session rows; not a scan-byte bound).
Local session IDs are never exposed. The tool has no shell, HTTP transport,
credential arguments or model execution. Calls have a 90-second deadline,
one in-flight computation, and fixed error messages; the child stdout and
stderr are isolated from the MCP transport. The child receives only runtime basics
and local Spark environment settings, not inherited API keys or cloud credentials.

**Data boundary:** aggregate output may still be sensitive business information.
A cloud-backed MCP client's model may receive the result, so use a trusted
client and authorize export of these aggregates before enabling local features.
Minimum cohort sizes constrain conversion estimates; this is not differential
privacy or an OS-level security sandbox. There is no public MCP deployment.
The public workbench is a static replay only.

## Tests

```bash
PYTHONPATH=src python -m pytest -q tests/test_investigation_mcp.py
```

The SDK performs real stdio initialization, tool discovery and calls; tests compare
the responses with the CLI, including valid and abstained cases, unknown inputs,
timeouts and optional synthetic Parquet input. Spark tests require the optional
lock and Java 17. No model calls are needed.

## Native Hermes interoperability

A disposable Hermes 1.0.8 profile on native macOS used its own stdio MCP
client against the patched Spark 3.5.10 runtime. On the local 400-session
synthetic Parquet demo, it discovered all three approved investigations and
returned the exact CLI evidence pack for `week-1-vs-2` (8/100 to 5/100;
−3 percentage points), including the historical reference hash. The measured
single tool call took 2.474 seconds on the operator's laptop. This is a
client interoperability check, not an LLM benchmark: no model calls or
production Hermes configuration changes were made.

[Sanitized verification receipt](../reports/evidence-packs/runtime-compatibility-2026-12-24/hermes-local-receipt.json)
(SHA-256 `09309af34f4ca3c7fafe2a3e08b5dd0745d1266c46824f0b9ed7cc3b560ea151`).

A subsequent isolated attempt to run an actual Hermes agent conversation
against the frozen synthetic registry discovered both tools but stopped
before inference: Hermes 1.0.8 required a 64,000-token context window, while
the configured local Qwen2.5 3B model had 8,192. No model was downloaded or
resized, and no provider completion was invoked. This is a client/model
compatibility limitation, not a failed MCP result or evidence of a grounded
LLM answer. A suitably configured client and model would need a separate
end-to-end agent test.

[Sanitized not-run receipt](../reports/evidence-packs/runtime-compatibility-2026-12-24/hermes-agent-turn-receipt.json)
(SHA-256 `86fc953af52378402a5d1639cdcd63a9802aa0fc804bc59e7d6a54b3f8cd0f38`).

A separate two-case native MCP SDK + local Qwen smoke did reach inference:
both model-selected tool sequences and returned packs matched exactly, but the
model invented conversion counts after the duplicate-session tool correctly
withheld the result. See the [actual diagnostic and offline receipt verifier](../reports/investigation/mcp-model-smoke-2026-12-24/).
This is why the deterministic evidence boundary, not the model's narrative,
is the supported source of numerical facts.
