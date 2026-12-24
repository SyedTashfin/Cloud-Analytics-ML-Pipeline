# Contributing to Metric Evidence

Start with a narrow, reproducible change. The supported investigation runtime is local; contributions do not need a dataset download, cloud account or model API key.

## Run the checks

Use Python 3.11 in an isolated environment. The frozen example is dependency-free, but the test suite uses hash-pinned dependencies.

```sh
python3.11 -m venv .venv-investigation
. .venv-investigation/bin/activate
python -m pip install --require-hashes -r requirements.investigation.txt
python -m ruff check src/clickstream/investigation tests
python -m pytest -q tests
```

For actual Spark and MCP contract tests, use Java 17 and a separate environment with the pinned requirements described in [local evidence packs](docs/local-evidence-packs.md). With Node 24, build and test the recorded workbench:

```sh
cd web
npm ci
npm run build
npx playwright install chromium
npm test
```

The GitHub workflow includes actual local Spark, stdio MCP and loopback HTTP/browser acceptance on generated events. Model execution is optional and is never required in CI. The historical ML pipeline has its own [reproduction guide](docs/legacy-pipeline.md).

## Before opening a pull request

- Explain the user-visible problem and the smallest change that addresses it. Include a focused regression test, expected and actual output, and any limits.
- Keep arithmetic, evidence references, abstention rules and published benchmark provenance exact; don't silently modify frozen results to make tests pass. Changes to the calculation contract need a versioning decision and regenerated artifacts with provenance.
- New external data needs an authoritative license and a compatible complete-session contract. Don't commit private data, registry configuration, customer packs, credentials, or raw user identifiers.
- Never add an agent path for arbitrary SQL, files, shell commands or remote model calls to the default local evidence workflow without an explicit design review.

Use a normal issue for a reproducible non-sensitive bug. For a suspected security issue, follow the [private reporting guidance](SECURITY.md).
