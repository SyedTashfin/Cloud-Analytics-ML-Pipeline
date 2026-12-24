# Native consumer handoff acceptance

2026-12-24; frozen synthetic input only; zero new model calls. The reference consumer discovered the actual read-only native stdio MCP tools, selected the approved registry case, verified its result and atomically published private local artifacts. These copies are deliberately public because they contain only the existing synthetic example.

- **Verified**: `conversion-decline`, analyst view. The report reproduces 41/100 → 22/100, −19 pp total (−10 within-daypart and −9 mix), with exact underlying pack identity.
- **Withheld**: `duplicate-session`, executive view. The exact previously recorded fabricated final answer was supplied as the intent file. It was never used to publish numbers; the consumer rendered the fixed abstention reason instead, without model invocation. This reproduces the specific observed failure path, not a population-wide correctness estimate.
- Both saved directories passed the CLI verifier with `--check-source`, recomputing the current approved synthetic source. Receipts deliberately retain the offline grade; the extra recheck is a separate operation. No live model or private source was tested in this receipt.

Recheck from the repository root using the existing MCP environment:

```sh
python scripts/agent_handoff.py verify --registry examples/registry.frozen.json --investigation conversion-decline --directory reports/investigation/handoff-2026-12-24/verified --check-source
python scripts/agent_handoff.py verify --registry examples/registry.frozen.json --investigation duplicate-session --directory reports/investigation/handoff-2026-12-24/withheld --check-source
```

[Previous native model diagnostic](../mcp-model-smoke-2026-12-24/README.md) · [Local reference guide](../../../docs/agent-handoff.md)
