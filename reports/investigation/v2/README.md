# V2 — reference selection on a fresh synthetic holdout

**Decision:** passes the predeclared working-demonstrator gate. This is not a claim of market readiness or improved numerical analytics. Keep deterministic calculation as the default operator path.

| Method | Verified valid cases (8) | Invalid cases blocked (4) | Complete model selection (12 cases) | False verification | Calls | Wall (s) |
|---|---:|---:|---:|---:|---:|---:|
| Deterministic | 8 | 4 | N/A | 0 | 0 | 0.011 |
| Single agent | 8 | 4 | 8 | 0 | 24 | 23.09 |
| Specialist pair | 8 | 4 | 12 | 0 | 48 | 30.06 |

Every specialist worker correctly chose its observed evidence bundle and ready/abstain reason (24/24). The single agent chose the correct readiness decision on all 12 cases but omitted a required reference on all four abstention cases (8/12 exact selection). The deterministic quality gate still blocked all invalid cases in both modes. Both modes had identical final verified-case coverage; the pair improved completeness of model selections, not numerical accuracy or safety of published results, at twice the calls and higher observed latency. All numeric claims are deterministic projections of selected, observed evidence, not LLM calculations.

A developer-only probe reproduced v1's problem: after actual tool reads, the local model emitted a structured answer as standalone text where smolagents expected a tool call. It also made a percentage-point unit error. V2 collects native tool results and uses a separate strict JSON reference-selection call; the parent verifies the actual trace and projects exact authoritative data. It no longer asks the model to copy numerical results. The historical [v1 result](../v1/README.md) remains intact; these are different protocols and different fixtures, not a paired improvement test.

## Reproduction

Code: `31f5e8d76d0edabd43247be400bc8271c06bb3d6`. Fresh V2 case suite SHA256 `dcb3f2beb263650483fe22803757663199388fced9345ed0cb733163809fc44f`.

```bash
python scripts/run_investigation_benchmark.py --suite v2 --model qwen2.5:3b-instruct \
  --max-model-calls 6 --timeout-seconds 45 --output /tmp/investigation-v2-new.json
```

[Raw measured report](live-qwen2.5-3b.json), SHA256 `968e30b72b39b9839b5c1714fa5391d884a0c9a93594d1982d16d6d551d630d9`. Reported source hashes were checked against this clean snapshot. An earlier V2 run was aborted after a concurrent verifier-only source edit; no intermediate outcomes were inspected or used to tune the model prompt or fixtures. This complete run started after the source freeze. PySpark integration used only synthetic event records; the local model had no paid API or external data access.

The fixed workflow deliberately has no autonomous arbitrary SQL. Both agents share the local Ollama server; elapsed time represents this run on one host. The benchmark is small and not evidence of adoption, generalization, or causal attribution. See [promotion criteria](promotion-gates.md) and [evaluation protocol](../../../docs/investigation-evaluation.md).
