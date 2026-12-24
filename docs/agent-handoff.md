# Local verified agent handoff (v0.2 reference consumer)

The downstream publication boundary addresses the actual [MCP model smoke failure](../reports/investigation/mcp-model-smoke-2026-12-24/README.md): a correct tool returned a withheld pack, but the model invented counts. The consumer, not a model or optional verifier tool, owns final report rendering. Only the constrained output path is covered. Arbitrary host-agents remain unrestricted.

## Run with no model or new service

Install the existing pinned MCP environment as in the main README. From the repository root:

```sh
mkdir -p .investigation-runs
python scripts/agent_handoff.py run --registry examples/registry.frozen.json \
  --investigation conversion-decline --view analyst \
  --output .investigation-runs/hand-off-decline
python scripts/agent_handoff.py verify --registry examples/registry.frozen.json \
  --investigation conversion-decline --directory .investigation-runs/hand-off-decline
```

The native SDK discovers exactly the two approved tools, selects a registry investigation and fetches its evidence pack. The consumer checks the actual result against operator-owned context and renders a private directory containing `pack.json`, `report.md`, `receipt.json`. Linux and macOS use atomic directory no-replace operations; unsupported filesystems/platforms fail rather than overwrite. Ancestor symlinks and parent traversal are rejected. The output tree must be operator-controlled and not concurrently modified by an untrusted same-user process; this is not an OS sandbox. Open the report locally. Try `duplicate-session` with a different output directory to see the explicit withheld reason and absence of rates. The underlying private pack may still contain aggregate quality counts; it is not permission to distribute them. If a parent-directory fsync fails following the atomic publication, the directory may exist complete despite the explicit `publication_uncertain` CLI status: inspect and verify rather than retrying blindly. Abrupt process termination could leave a private hidden staging directory; never interpret that as a published handoff.

## Optional presentation intent

An external agent may supply only an [intent JSON file](../schemas/agent-handoff-intent-v1.json), using `--intent-file`. The pinned investigation, view and pack digest must match; only two existing optional daypart claim fields are supported. All numbers, mandatory facts, references and prose come from deterministic code. Malformed eligible JSON plans fall back to the same core facts, and abstention bypasses them entirely. A nonregular, symlink or oversized input file is rejected before computation. There is no arbitrary natural language publication or automatic email. `--local-model` optionally attempts a single local Qwen2.5 3B Ollama call (fixed endpoint, 15-second deadline, synthetic only); no download, paid call, cloud provider or model selection. Failure produces the deterministic fallback; no need to run a model for a useful handoff. A local subprocess cannot ensure the model server stops compute after its connection closes. Real data uses deterministic/replay mode only.

## Verify what matters

The [receipt schema](../schemas/agent-handoff-receipt-v1.json) describes the format, not a trust guarantee. The verifier independently checks the pack and re-renders from admissible selectors, compares exact report bytes and recomputes the receipt. An attacker rehashing invented report text cannot pass. A self-consistent forged source/pack or rewritten receipt metadata is not authenticated by a digest; obtain an expected pack digest through a trusted channel (`--expected-sha256`), or opt into `--check-source` to recompute against the currently approved local snapshot. The receipt always identifies **offline** verification, even when the CLI performs the additional source recheck and records `source_rechecked` in its status output. It does not prove access authorization, original data authenticity or model execution provenance. No credentials, source paths, raw identifiers, prompts or completions are included in the receipt. No model calls are needed to verify it. Local files and aggregate reports are sensitive.

The runtime restricts output inside its reference app; it does not constrain an arbitrary external agent after it receives data. No product-market fit, production reliability or customer adoption is established. The [ADR](adr/0003-verified-agent-handoff.md) retains the rationale and practitioner validation requirements. This code implements a bounded portion of the design; richer traces, external adoption, and live interoperability beyond the reference consumer remain deliberately unproven.
