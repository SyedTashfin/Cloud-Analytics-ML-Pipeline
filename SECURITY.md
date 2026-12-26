# Security and data handling

Metric Evidence is a local engineering prototype. The public GitHub Pages demo only replays synthetic results and provides a synthetic sample download; it does not accept uploads or invoke a model.

## Trust boundaries

- The operator approves the source and registry. The read-only MCP interface cannot choose arbitrary files, dates, SQL or invoke a nested model. Import and export are separate explicit operator actions.
- Use a dedicated checkout with a trusted, immutable local dataset during each investigation. Local Spark is bounded and configured for loopback; the code is not an OS sandbox, a multi-tenant service or protection against malicious same-user filesystem changes.
- A portable pack may contain sensitive aggregate counts and hashes. A verified digest is an integrity check, not a signature, proof of data authenticity or privacy guarantee. Overlapping investigations may reveal small groups through differencing. Authorize onward disclosure separately, especially when an agent uses a remote model provider.
- Keep real CSVs, Parquet, local registries, reports, evidence bundles and keys outside version control. The historical GCP/ML pipeline is a separate workflow with its own data and credential requirements. Never download or redistribute a source without verifying its license.

See the [design decision and threat model](docs/adr/0002-reusable-local-evidence-packs.md) and [input contract](docs/normalized-event-import.md).

## Dependency and source limitations

The archived benchmark runtime used PySpark 3.5.1. Published advisories include [Spark RPC encryption defaults (CVE-2025-55039)](https://github.com/advisories/GHSA-6p6v-m64v-jx8q) and [Spark History Server cross-site scripting (CVE-2026-32773)](https://github.com/advisories/GHSA-9437-39hj-3c93). Bundled codecs and serialization dependencies also have reported vulnerabilities; a dependency hash is not a vulnerability assessment. The product binds its Spark driver to loopback and does not start a History Server or expose a distributed Spark cluster, but these narrow deployment choices do not establish that the dependency graph is vulnerability-free. Use only a trusted, operator-produced local Parquet/CSV export. Do not feed untrusted files, accept remote uploads, or use the archived runtime as a production service. Historical measurements are preserved at their measured source versions; the current patch-level dependency lock and required compatibility checks are described in [runtime compatibility](docs/runtime-compatibility.md).

## Repository checks

Pull requests run the pinned GitHub dependency review action against newly added or changed dependencies and fail on reported high or critical vulnerabilities. The workbench also runs `npm audit --audit-level=high`. These checks complement the repository's dependency alerts; they neither clear existing advisories nor inspect every JAR embedded in Spark. The [runtime compatibility notes](docs/runtime-compatibility.md#dependency-monitoring) retain the existing dependency risk and historical-runtime distinction.

CI checkout steps do not persist repository credentials to Git configuration. Test jobs have read-only repository permissions; only the main-branch static Pages publication job receives Pages and identity-token write permissions. No model key or dataset is needed.

## Reporting a vulnerability

Use GitHub's [private vulnerability reporting](https://github.com/SyedTashfin/Cloud-Analytics-ML-Pipeline/security/advisories/new) for suspected security issues. Include the affected commit or release and a minimal synthetic reproduction. Do not post private datasets, real access tokens, personal identifiers, or sensitive exploit details in public issues. Ordinary non-sensitive bugs can be reported through the issue tracker.
