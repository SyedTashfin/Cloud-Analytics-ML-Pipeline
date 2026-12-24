# Machine-readable v1 contracts

Both files use JSON Schema Draft 2020-12 and can be consumed without the
Python SDK, Spark, an MCP connection, or an AI model.

- `evidence-pack.v1.json`: the exact structure advertised by the registry
  MCP tool's output schema (plus descriptive metadata).
- `investigation-registry.v1.json`: the operator registry's structural
  preflight, derived from the same authorized definition variants.

Regenerate after a compatible change to the actual adapter contract:
```sh
PYTHONPATH=src python scripts/generate_investigation_schemas.py
PYTHONPATH=src python scripts/generate_investigation_schemas.py --check
```
The generator uses the existing optional MCP dependencies. Generated files
should not be edited by hand.

Schema validation is **not** evidence verification. It cannot establish
correct arithmetic, complete and matching claims, a correct canonical digest,
source authenticity, or the absence of duplicate JSON keys before parsing.
Use `verify_pack` or `scripts/investigation_pack.py verify FILE` for the
runtime verifier, and `--check-source --registry FILE` to recompute the
approved source. A self-consistent rehashed pack is not proof of authorship.

Registry schema validation similarly cannot replace the operator's bounded
`load_registry` parser: calendar validity, exact date lexical checks,
chronological disjoint windows of at most 31 days, unique investigation IDs,
printable nonblank titles, exact integer version typing, duplicate keys and
regular-file/size checks remain runtime requirements.
