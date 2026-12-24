# Native MCP + local model: two-case integration smoke

**December 24, 2026 · synthetic data only · actual calls, no mock or retries.**

This small diagnostic is distinct from the 32-case analyst/reviewer holdout and
the isolated Hermes conversation (which did not reach inference). It checks
whether an existing local Qwen2.5 3B model can discover and choose the native
MCP tools and then repeat only the returned facts. It is not a representative
accuracy estimate or proof of arbitrary agent interoperability.

Source checkout `cdf0c439f18f1b027972f2943244caac279ffa6e`, MCP SDK 1.30.0,
local Ollama OpenAI-compatible chat-completions endpoint on loopback,
`qwen2.5:3b-instruct`, temperature 0. No new model, remote provider,
credentials or private source. Each of the two frozen cases had three
model requests and the full run took 9.754 seconds on the operator laptop.

| Synthetic case | Model-selected tools / arguments | Actual native evidence pack | Final structured answer |
| --- | --- | --- | --- |
| Conversion decline | Exact list then compare ID | Exact match | Grounded: 41/100 → 22/100, −19 pp |
| Duplicate session | Exact list then compare ID | Exact match; withheld | **Not grounded:** model invented conversion counts and omitted the refusal reason |

The local MCP server withheld the invalid comparison correctly. The model
nevertheless fabricated numbers after receiving an abstained pack. A correct
tool call does not establish a correct model answer. The deterministic
baseline and exact evidence checks therefore remain the supported output path;
clients should use the actual structured MCP result instead of treating generated
prose as verified.

## Recheck without inference

From the repository root:

```bash
python3 reports/investigation/mcp-model-smoke-2026-12-24/verify-receipt.py
```

This independently compares the unchanged recorded answers and tool receipt
against the bundled frozen packs. The original harness rounded the expected
change to −19.0 while the model repeated the raw comparison value
−18.999999999999996, marking the valid case as failed. The post-run interpretation
uses the actual raw pack value and corrects that evaluation discrepancy without
rerunning the model or altering either answer. The duplicate-session answer
remains invalid. The original raw receipt is preserved.

- [Raw receipt](raw.json), SHA-256 `2d4c00e05d4b6e108fa8afaaa63156b759a2b99844b81b245ae2a113c1b773ff`
- [Separate interpretation](interpretation.json), SHA-256 `b8e72109a048192de9cce729cb26a29e311f12a98050c68611c0a378ffec110f`
- [Portable reference harness](harness-reference.py): original scratch location replaced by an explicit `METRIC_EVIDENCE_ROOT` environment variable and a pinned source/SDK preflight; original harness SHA-256 `6c64bbf1f547198b0e99c1be1ed4f050079eaadba21493a214efd0b1461acddf`. The original rounding comparison is deliberately retained. The portable adaptation was not rerun.

To independently repeat the smoke, use a checkout at the pinned source commit,
the documented MCP lock, and an already installed local Ollama model named above.
Set `METRIC_EVIDENCE_ROOT` to that checkout and invoke the reference harness
with its pinned Python environment. It uses only the frozen registry and a fixed
loopback address, refuses unexpected tools and arguments, limits each case to
three model calls and does not retry. Model outputs and runtime can differ.
