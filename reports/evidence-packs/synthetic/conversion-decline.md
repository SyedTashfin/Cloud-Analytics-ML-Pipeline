# Session conversion investigation

- Investigation: `conversion-decline`
- Source: Synthetic fixture
- Metric: `session_conversion_daypart_v1`
- Before (inclusive, UTC): 2026-04-18 to 2026-04-24
- After (inclusive, UTC): 2026-04-28 to 2026-05-04
- Status: **Verified**

Offline integrity checked, not source authentication. The pack digest and
arithmetic were verified against the current calculation contract; the
underlying source was not re-read.

## Conversion outcome

- Before: 41/100 (41.00%)
- After: 22/100 (22.00%)
- Change: -19.00 percentage points
- Within-daypart component: -10.00 pp
- Daypart-mix component: -9.00 pp

| UTC daypart | Before converted/total (rate) | After converted/total (rate) | Change (pp) | Within (pp) | Mix (pp) |
| --- | ---: | ---: | ---: | ---: | ---: |
| AM (00–11) | 35/70 (50.00%) | 16/40 (40.00%) | -10.00 | -5.50 | -13.50 |
| PM (12–23) | 6/30 (20.00%) | 6/60 (10.00%) | -10.00 | -4.50 | +4.50 |

Conversion means a session with at least one purchase event. The
midpoint decomposition separates changes in within-daypart rates from
changes in daypart session weights. It is an arithmetic attribution,
not a causal explanation. Displayed figures are rounded to two decimals.

## Evidence references

- Pack SHA-256: `c8e4105157bb0868d0621c9b5e289e226fa96f9e67ec002abe6a39fad96a638a`
- Quality evidence: `quality:7ce90e4e0993550c3907b031`
- Comparison evidence: `comparison:649a2ac80536a575530c9b8f`
- Before summary: `summary:dd1d1b8c13551dfffb1b8eb4`
- After summary: `summary:0796000982453d53468caa28`
- AM before summary: `summary:47594cadac2761b582e7fa89`
- AM after summary: `summary:c68507a50cbe471ed208b0c8`
- PM before summary: `summary:bd0f033d42cfa3d4dfe91561`
- PM after summary: `summary:e70dcfa75453163d76e9dbe6`

| Verified claim field | Evidence ID |
| --- | --- |
| `after.denominator` | `comparison:649a2ac80536a575530c9b8f` |
| `after.numerator` | `comparison:649a2ac80536a575530c9b8f` |
| `after.rate` | `comparison:649a2ac80536a575530c9b8f` |
| `before.denominator` | `comparison:649a2ac80536a575530c9b8f` |
| `before.numerator` | `comparison:649a2ac80536a575530c9b8f` |
| `before.rate` | `comparison:649a2ac80536a575530c9b8f` |
| `cohorts.0.delta_pp` | `comparison:649a2ac80536a575530c9b8f` |
| `cohorts.1.delta_pp` | `comparison:649a2ac80536a575530c9b8f` |
| `delta_pp` | `comparison:649a2ac80536a575530c9b8f` |
| `mix_pp` | `comparison:649a2ac80536a575530c9b8f` |
| `status` | `comparison:649a2ac80536a575530c9b8f` |
| `within_pp` | `comparison:649a2ac80536a575530c9b8f` |
| `valid` | `quality:7ce90e4e0993550c3907b031` |

Privacy: even aggregate figures can be sensitive, including when compared
across reports. Review access and suitability before sharing. This tool
does not send reports automatically.
