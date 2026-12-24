# Frozen synthetic pack examples

These three files are generated from the existing frozen V2 synthetic fixtures using `examples/registry.frozen.json`. They are not customer data and no model was called. The pack digest covers the canonical serialized definition, selected-input projection, implementation fingerprints and validated aggregate result (excluding its own digest).

| Investigation | Outcome | Pack SHA-256 |
| --- | --- | --- |
| Conversion decline | Verified, 41% → 22% | `c8e4105157bb0868d0621c9b5e289e226fa96f9e67ec002abe6a39fad96a638a` |
| Stable conversion | Verified, unchanged | `dcd42f06e07524f1d52eca6792982852643d3263aad12beb6ced5df387c710b1` |
| Duplicate session | Withheld, failed quality check | `14553eed5c97b1e1edc9587f3b11c59fad1f4ebd46d7ba0a1b9647e2dce43cf3` |

Reproduction requires Python 3.11 and a checkout of the matching implementation:

```sh
for id in conversion-decline stable-conversion duplicate-session; do
  python scripts/investigation_pack.py run --registry examples/registry.frozen.json --investigation "$id" > "/tmp/$id.json"
  cmp "/tmp/$id.json" "reports/evidence-packs/synthetic/$id.json"
  python scripts/investigation_pack.py verify "reports/evidence-packs/synthetic/$id.json" --check-source --registry examples/registry.frozen.json
done
```

All three were generated and source-verified locally. An offline verifier checks self-consistency; authenticating who provided a source requires a separately trusted digest or source. These examples intentionally contain synthetic aggregates only.
