# Product design review (24 December 2026)

This is the visual design direction for the product overview, conversion workbench and verified agent handoff. It was based on direct browser screenshots of the following public, official pages, not an imagined style or copied layout:

- [Plausible's actual live analytics dashboard](https://plausible.io/plausible.io): observed a compact light workspace, neutral surfaces, a readable data-first chart, visible filters, restrained metric rows and plain tables. The content, not a marketing illustration, owns the screen.
- [Plausible's product page](https://plausible.io/): observed a concise promise and the actual product preview rather than decorative feature cards. We use its information priority, not its trade dress, assets or claims.
- [Syed's AI coaching site](https://ai.syedtashfin.com/): observed the previously approved monochrome hierarchy, sharp separators, straightforward text and a clear primary action. Metric Evidence keeps those decisions where appropriate without copying the coaching site's service-page typography or layout.

## Decisions specific to Metric Evidence

- Replace the beige, oversized billboard with a compact product header and a full-width, source-derived conversion report in the first viewport. The chart, counts, daypart table and downloaded JSON use the same frozen input pack. No fake product controls are shown.
- Use one shared header across the three public surfaces. Current-page indication, visible links to investigations and agent handoff, and mobile two-row navigation avoid presenting the project as disconnected pages.
- A restrained palette (white, neutral gray, muted action blue; red/green only for evidence meaning), thin borders, readable system type and tabular numbers give the analytical output priority. Remove repeating ornamental overlines, large dark marketing panel, duplicated conversion CTAs and large spaces.
- Make the agent handoff a compact actual comparison with a real report and verification panel; keep the invalid/valid controls, exact downloads and verification meaning. Public content remains recorded synthetic evidence only.
- Keep browser interaction semantics, local-only runtime entry point, keyboard navigation, refusal behavior and documented limitations unchanged. No marketing claims about customers or production adoption.

The exact preview branch must pass the existing functional tests and the added desktop/mobile navigation and screenshot checks. Review the rendered screenshots before deployment.
