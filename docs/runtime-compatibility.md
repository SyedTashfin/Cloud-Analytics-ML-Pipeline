# Runtime compatibility and historical measurements

The patch-level dependency
pins target the same Spark 3.5 release line, rather than a Spark 4 migration.
Historical reports retain their original source, environment, timings, locks and
raw bytes. A successful CI run is a compatibility result, not a replication of
the original performance measurements.

## Current patch-level pins

- [PySpark 3.5.10](https://pypi.org/project/pyspark/3.5.10/) is the newest stable
  3.5.x release in the official PyPI release listing checked for this proposal.
  [Apache release page](https://spark.apache.org/releases/spark-release-3-5-10.html).
  PyPI lists one non-yanked source archive, SHA-256
  `a1c89c22bd4ed5954441aa4bfc83227ba6a483a4b216785ee90d02e2a2b57017`.
  It supports Python >=3.8 and declares `py4j>=0.10.9.7,<0.10.9.10`.
- Retain [Py4J 0.10.9.7](https://pypi.org/project/py4j/0.10.9.7/), matching
  Apache's [bundled Python library](https://github.com/apache/spark/tree/v3.5.10/python/lib)
  for this release. Both existing artifact hashes are unchanged; now the
  compatible version is also explicit in the input lock specification.
- [pytest 9.0.3](https://pypi.org/project/pytest/9.0.3/) is a narrow patch upgrade
  fixing [CVE-2025-71176](https://github.com/advisories/GHSA-6w46-j5rx-g56g);
  the complete PyPI `requires_dist` list matches 9.0.2. The same test-only
  version is specified in both investigation and MCP locks, retaining every
  other resolution.

The review queried the official exact-release PyPI JSON endpoints and the OSV
exact-version API. No advisories were returned for these three proposed PyPI
versions at query time; that alone does **not** establish vulnerability-free
runtime behavior, particularly for embedded JVM libraries. The lock update does
not change [Pillow 13.0.0](https://github.com/python-pillow/Pillow/security/advisories/GHSA-rr9w-vmjp-9cg9):
the advisory has no fixed release listed and concerns ImageMath applied to
untrusted integer image data; image upload/math is not part of this product.

## Lock provenance and regeneration

The original lockfiles were generated with uv's hash-pinning command. The
compatibility-only diff replaces version/hash pairs with exact non-yanked
distribution hashes from official PyPI, preserving other pinned dependencies.
No source archive was downloaded to do the metadata review. No new resolver execution was performed for this narrow pin update; full hash-checked installation and actual integration tests in CI are required before merging.

To regenerate from the checked-in inputs (with the existing lock present to
retain unrelated resolutions):

```sh
uv pip compile --python-version 3.11 --universal --generate-hashes \
  --upgrade-package pytest requirements.investigation.in -o requirements.investigation.txt
uv pip compile --python-version 3.11 --universal --generate-hashes \
  --upgrade-package pytest requirements.investigation-mcp.in -o requirements.investigation-mcp.txt
uv pip compile --python-version 3.11 --generate-hashes \
  --upgrade-package pyspark requirements.investigation-spark.in -o requirements.investigation-spark.txt
```

Inspect the full diff rather than accepting unrelated version changes. Exact
release metadata can be retrieved from
`https://pypi.org/pypi/<package>/<version>/json`; compare `urls[].digests.sha256`
and `info.requires_dist`. Artifact hashes pin bytes, not a signing identity.

## Historical study separation

The following immutable Git source references retain the original measured
dependency locks. Do not copy the candidate locks onto these studies or modify
their archived JSON outputs.

| Study | Historical ref / commit |
|---|---|
| Cross-interface acceptance | `study/acceptance-2026-12-24` / `0bb5f15` |
| Normalized-event scale | `study/normalized-scale-2026-12-24` / `32a9ace` |
| V2 model selection | `study/v2-agent-selection-2026-12-24` / `a56a310` |
| Preregistered holdout source | `study/agent-selection-2026-12-24` / `aa15269` |
| Sequential vs batch source | `study/batch-2026-12-24` / `a4f4099` |
| Larger Parquet and historical v2 CLI acceptance | `study/spark-large-profile-2026-12-24` / `54659d5` (original study and diversity ancestors) |
| Patched native runtime acceptance | `study/patched-native-2026-12-24` / `e8a8a2c` |
| Corrected v2 acceptance on patched runtime | `study/large-profile-verified-2026-12-24` / `bab7a5f` |

The exact report-recorded source hashes for acceptance, normalized scale and V2
were checked against their historical source commits (30, 18 and 9 hashes
respectively). The historical Spark lock SHA-256 is
`0716bef378e55259082ad97d723cbb8802da9a2c30f7347be4e1bafe74a2825a`;
acceptance, scale and both batch reports pin it. The holdout pins the old
investigation lock SHA-256
`360b383855e8441946fea0e00c34c818b1153605643b6fd8147aab5031939c19`.
Acceptance additionally pins the old MCP lock SHA-256
`751ad34338d34adca76bde211d1bbaca65004e452085eba910209de2199c93ee`.
These values must not be reinterpreted as candidate runtime hashes.

## Actual candidate distribution security check

The exact 317,942,231-byte PySpark 3.5.10 public source distribution was retrieved in a disposable cloud environment, verified against the official SHA-256 above, and inspected for bundled Maven metadata without executing it or installing it on the operator's machine. The scan identified 196 of 252 JARs, matching the historical scan coverage. Exact-version OSV checks returned advisories for 18 identified packages (versus 23 in the measured 3.5.1 distribution). Spark core/network 3.5.10 had no direct hits, and Avro 1.11.5 removed the old 1.11.2 findings. This is narrower than a full distribution security assessment: 56 JARs were not matched, shaded code and reachability were not proven, and packages with advisories remain.

For example, Aircompressor 0.27 retains [CVE-2025-67721](https://github.com/advisories/GHSA-vx9q-rhv9-3jvg) concerning malformed compressed data; Jackson and commons-compress have residual published advisories ([Jackson core](https://github.com/advisories/GHSA-72hv-8253-57qq), [Jackson databind](https://github.com/advisories/GHSA-3pjw-73gf-8qr5), [commons-compress](https://github.com/advisories/GHSA-4265-ccf5-phj5)). Keep the trusted-input local-only boundary; the dependency change reduces known exposure, but does not make untrusted Parquet safe or establish production readiness. No package or user data was sent to an inference provider.

## Compatibility results

[Actual Linux CI](https://github.com/SyedTashfin/Cloud-Analytics-ML-Pipeline/actions/runs/51497186607) passed the hash-checked candidate runtime and exact equality with historical packs. [Native macOS acceptance](../reports/evidence-packs/runtime-compatibility-2026-12-24/) installed Spark 3.5.10 in a fresh isolated environment, independently reproduced all three CLI/MCP/HTTP comparisons (nine packs total) and the mutated-source refusal. These are compatibility checks, not rerun historical timing studies.

## Compatibility validation gate

Run the existing investigation/MCP CI workflows with hash-checked candidate
locks on isolated Ubuntu workers using Java 17 and Python 3.11. Verify:

1. All offline deterministic/property/agent-scripted contracts and source hashes.
2. Actual local Spark ownership guard, no remote launcher, normalized import,
   source verification, 10,000-row cap and over-cap refusal.
3. Actual CLI/stdio MCP/HTTP cross-interface acceptance: canonical pack parity,
   unchanged-source match and changed-source refusal; published synthetic packs
   remain byte-identical.
4. Actual mixed synthetic/local batch parity, private atomic output, timeout and
   source-change fail-closed paths.
5. Recheck the exact distribution identity against the candidate archive scanned above. Record residual advisories and limits; the PyPI-level result does not cover shaded or unrecognized JARs.

A compatibility failure blocks changing the current runtime recommendation.
Performance timings, token counts, and old study lock hashes are not retested
by this gate; any fresh measured comparison gets a separate report and source
revision. No paid inference or large local downloads are needed for this stage.

## Security scope

The historical Spark 3.5.1 distribution had known RPC encryption and History
Server issues ([CVE-2025-55039](https://github.com/advisories/GHSA-6p6v-m64v-jx8q),
[CVE-2025-54920](https://github.com/advisories/GHSA-jwp6-cvj8-fw65),
[CVE-2026-32773](https://github.com/advisories/GHSA-9437-39hj-3c93)). The patch-level
version is newer than their stated fixes. Historical embedded Maven packages
also carried compression/parser advisories; the actual candidate archive scan above found residual advisories. The product is a local, trusted-operator-data workflow:
use only operator-generated and trusted CSV/Parquet, do not accept public
uploads or untrusted schemas, do not expose Spark/History UI, do not deploy
as a distributed or public multitenant service. Loopback and bounded row counts
are not a sandbox and do not make a malicious binary input safe.

### Dependency monitoring

GitHub dependency alerts were enabled on December 24. At that check, ten
alerts referred to the historical pipeline/dashboard manifests, including
two high-severity PyArrow alerts ([GHSA-rgxp-2hwp-jwgg](https://github.com/advisories/GHSA-rgxp-2hwp-jwgg)).
One medium alert referred to Pillow in the investigation dependency list
([GHSA-rr9w-vmjp-9cg9](https://github.com/advisories/GHSA-rr9w-vmjp-9cg9)),
with no patched version listed at the time. The investigation workflow
does not ingest images; this is not a claim that the dependency is safe.
The original dashboard is archival and is not included in the supported
local CLI container. Alerts remain open for triage; none were dismissed.
