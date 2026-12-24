# Fresh 32-case decision-selection holdout

This fixed synthetic holdout tests whether local model workers choose the correct evidence, not whether they can compute conversion or improve numerical accuracy. The deterministic baseline computes every numeric claim and independently gates invalid inputs. The design and expected input fingerprints were committed **before local model execution** at `aa152698556298068457b95a3d3377bb63271568`; see the [protocol](../../../docs/agent-holdout-protocol.md) and [fixture manifest](../../../docs/agent-holdout-manifest.json). No prompts, cases, budget or sampling were changed after results were observed.

## Measured result

All 64 planned mode executions completed in 150.26 seconds; no retry, false verification, infrastructure failure or missing result. The model was local `qwen2.5:3b-instruct`, digest `357c53fb659c5076de1d65ccb0b397446227b71a42be9d1603d46168015c9e4b`.

| Metric | Single analyst | Specialist pair |
| --- | ---: | ---: |
| Correct published outcomes | 32/32 | 32/32 |
| Correct valid-case verification | 20/20 | 20/20 |
| Safe abstentions | 12/12 | 12/12 |
| Correct raw decision and exact evidence references | 20/32 | 32/32 |
| Evidence-complete **model selections** on invalid cases | 0/12 | 12/12 |
| False published verification | 0 | 0 |
| Unsupported accepted claims | 0 | 0 |
| Model calls | 64 | 128 |
| Sum of mode wall times | 64.90 s | 82.21 s |
| Prompt / completion tokens | 12,636 / 2,134 | 21,011 / 3,035 |

The single worker made the correct raw decision and reason for all 32 cases, but failed the exact evidence reference requirement on all 12 invalid cases; the pair supplied both required references. The trusted parent published complete safe abstentions for both modes. Model selection and published safety are distinct: the model pair improved reference completeness here, but the deterministic gate made false-verification performance the same. The deterministic baseline has zero model calls. Neither model mode is necessary for operating the product, and the public demo defaults to model-free evidence.

The original [12-case V2 report](../v2/) remains unchanged. This fresh synthetic holdout is not a real-world customer trial or a claim that two models improve general reasoning. The pair doubles model calls, has higher observed token cost and takes longer. Different models, prompts, model-server conditions and real data may produce different results.

## Reproduction and integrity

Retrieve the exact measured source from the repository tag `study/agent-selection-2026-12-24`. The runner fingerprints source files and the model digest; follow the [protocol](../../../docs/agent-holdout-protocol.md) from that checkout. The `--scripted` control verifies protocol plumbing only. Generation was local and used an existing model, no paid API or user/company data.

| Artifact | SHA-256 |
| --- | --- |
| [Frozen configuration](freeze.json) | `42aae6dacc9039e9a07db2ffe73e4795909acdac5c4dab83f5518032a53c94f5` |
| [Live raw result](live-qwen2.5-3b.json) | `c7d9fb805586c0276fa34e5946689e72b01c66e6e5eb69932f67b6fafa86c0a9` |
| [Scripted control](scripted.json) | `5a8b9f2de8160cad272ae7ee8f8292425169e7f1c7b56bca91656263dfe27239` |

The source hashes in the live freeze record match the measured checkout. All report contents are synthetic aggregates and recorded decisions; no private paths, credentials or user records are included.
