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


## Selected reference: Axiom product analytics (24 December 2026)

The user selected [Axiom's product analytics page](https://axiom.co/use-cases/product-analytics). We inspected the actual rendered page and dashboard rather than inferring a dark palette. At desktop width 1348px, measured values were: header height 65px; main headline starts x70/y193, 60px font, 60px line height, medium weight 500; supporting text is 15px/22.5px within 576px; the primary action is 36px tall, with orange fill, and the secondary action is outlined. The dashboard begins around y484 in an outlined near-black frame, with compact chrome, filters and accurate monospace values/table rows. Metric Evidence references this information hierarchy, spacing and visual grouping without reproducing Axiom's brand, copy, proprietary assets, product sample or customer claims.

Changes from the earlier light design:
- Left-aligned two-line product promise and stacked intro/actions lead into a full-width, instrument-like dashboard rather than putting the CTA beside the heading. The preview has a real investigation toolbar, before/after/change strip and actual waterfall and cohort table from the same frozen evidence pack; controls navigate to real workbench functionality.
- Centered desktop navigation, near-black surfaces with quiet borders, muted text, a reserved orange action color and blue/red semantic data colors. The product keeps its own M mark and name; values in the metric strip and tables use monospace/tabular figures.
- The actual workbench reuses the same compact console idiom (sidebar cases, filters, underlined report tabs, data table cells and thin rules). The handoff puts the actual two-case switch and recorded result in a dense comparison shell. No mocked dashboard screenshot, invented customers, marketing numbers or non-functional buttons.
- At narrow widths navigation becomes a two-row header, the intro shrinks, the metric strip stays legible, and chart/table stack. Keyboard focus, reduced motion, data download, handoff SHA integrity, and local execution remain intact.
