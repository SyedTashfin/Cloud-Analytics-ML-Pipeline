# Local workbench smoke check

24 December 2026, real loopback operator server, existing `qwen2.5:3b-instruct`. This is a separate smoke check after the frozen V2 benchmark, not additional held-out measurements.

- Baseline on `v2-05`: 13 verified claims; zero model calls.
- Specialist mode on `v2-05`: **abstained** after four calls because the quality specialist chose `quality_issue`, despite valid source data. The parent withheld all numerical claims. This is evidence that the earlier 8/8 single-run benchmark is not a guarantee of repeatability.
- Specialist mode on `v2-04`: 13 verified claims after four actual local calls. The sanitized [operator response](local-api-smoke-v2-04.json) is preserved.
- Specialist mode on `v2-10` (duplicate session): deterministic quality gate blocked publication before inference, with zero model calls and no numeric result.
- A cross-origin model-run request was rejected (HTTP 403).
- Actual headless Chromium operator UI: baseline v2-05 showed 41%→22%; local specialist v2-07 verified 50%→30% with four real calls in 2.45 s. The browser displayed `Local run` and the real returned result. The public replay and all 36 recorded case/mode combinations are separately covered by browser tests.

The public workbench is a replay of the immutable measured benchmark; it never invokes Ollama. The local-to-operator route defaults to deterministic calculation and offers model modes as explicit experiments. It never replaces an abstained model output with a fabricated successful answer.
