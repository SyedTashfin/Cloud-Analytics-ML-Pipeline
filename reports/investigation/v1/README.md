# V1 evidence-reporting benchmark (24 December 2026)

**Decision: the tested live agent path is not ready for deployment.** The deterministic calculation is reliable on this suite; the small local model did not deliver the required final-answer protocol. Preserve the negative result rather than treat safe refusals as successful agent investigations.

| Method | Verified successes (5 possible) | Safe gate/refusals on invalid cases (7) | False verified results | Total model calls | Wall time (s) |
|---|---:|---:|---:|---:|---:|
| Deterministic | 5 | 7 | 0 | 0 | 0.011 |
| Single agent | 0 | 7 | 0 | 72 | 32.23 |
| Specialist pair | 0 | 7 | 0 | 72 | 39.68 |

All 36 live worker invocations obtained aggregate evidence, but reported `no_final_tool_answer`. The model returned no accepted raw claims; claim accuracy and false-verification rate per published result are therefore undefined for the live agent branches, not perfect accuracy. The 7 invalid cases were blocked by the deterministic gate, not evidence that the models independently detected errors. The scripted fixture passed all 12 cases in each mode; it is an integration control, not a model measurement.

The 12 fixed synthetic cases and independent arithmetic oracle are defined in the repository. This measures a narrow evidence-reporting protocol, not general agent intelligence or business impact. Both methods use the same local `qwen2.5:3b-instruct` model with `smolagents==1.26.0`, six maximum model calls per case, and a 45-second per-worker timeout. Model calls were local and incurred no API bill. Concurrent workers shared one Ollama server.

Reproduce using the original code snapshot (commit `41c773a922d931e898f5d035ec84fcac13c24b3d`); later protocol changes are not the same experiment:

```bash
git worktree add --detach /tmp/investigation-v1 41c773a922d931e898f5d035ec84fcac13c24b3d
cd /tmp/investigation-v1
# Install the pinned requirements.investigation.txt in an isolated Python 3.11 env.
python scripts/run_investigation_benchmark.py --model qwen2.5:3b-instruct \
  --max-model-calls 6 --timeout-seconds 45 --output /tmp/investigation-live-new.json
```

- [Live raw report](live-qwen2.5-3b.json) — SHA256 `8e841ff2c347ecb6ff9637ea80597437d0cf9feaa0fe73fef5cb25ff46c5d41a`
- [Scripted control](scripted.json) — SHA256 `77fc514eed0455bd672581c990db4a0820c1abe10b4ddb1fcd04eb79a70c710c`

The source hashes inside each report bind the measurements to the implementation before any later protocol changes. Do not compare tests after editing the original cases; use a new version and held-out suite.
