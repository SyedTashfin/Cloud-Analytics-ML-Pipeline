# Session conversion investigation

- Investigation: `duplicate-session`
- Source: Synthetic fixture
- Metric: `session_conversion_daypart_v1`
- Before (inclusive, UTC): 2026-08-01 to 2026-08-07
- After (inclusive, UTC): 2026-08-11 to 2026-08-17
- Status: **Abstained**

Offline integrity checked, not source authentication. The pack digest and
arithmetic were verified against the current calculation contract; the
underlying source was not re-read.

## Findings withheld

Reason: `invalid_data`.

Quality codes: `duplicate_session`.

Action: investigate source integrity and re-run with corrected, complete sessions.

No conversion rates or small-cell figures are disclosed.

## Evidence references

- Pack SHA-256: `14553eed5c97b1e1edc9587f3b11c59fad1f4ebd46d7ba0a1b9647e2dce43cf3`
- Quality evidence: `quality:81ce5d8fd046d29e35c69a2b`
- Comparison evidence: `comparison:ecb3c2d77728119fda68b37f`

| Verified claim field | Evidence ID |
| --- | --- |
| `status` | `comparison:ecb3c2d77728119fda68b37f` |
| `valid` | `quality:81ce5d8fd046d29e35c69a2b` |

Privacy: even aggregate figures can be sensitive, including when compared
across reports. Review access and suitability before sharing. This tool
does not send reports automatically.
