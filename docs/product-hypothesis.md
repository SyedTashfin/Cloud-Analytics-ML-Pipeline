# Product hypothesis: local, verifiable metric investigations

**Research checkpoint: 24 December 2026.** This is a market-informed hypothesis, not adoption, testimonials, product-market fit, or evidence that these companies use Metric Evidence.

## Practical user and job-to-be-done

A product analyst notices that a weekly conversion metric has fallen. Before explaining the change to a product manager, they need to reproduce the denominator, compare comparable cohorts, distinguish shifts in cohort conversion from shifts in composition, and check data quality. If their AI assistant summarizes a finding, the supporting counts and evidence must remain inspectable. A team may already have a semantic layer or BI system; forcing them to replace it is unnecessary.

Metric Evidence targets the narrow handoff: a bounded, local conversion comparison that produces a portable, independently checkable evidence pack. A local analyst can prepare an approved export, save investigations, run reports, inspect counts and download the exact JSON used by an existing agent. The model need not calculate the numbers. An inconsistent or inadequate source should yield an explicit error or abstention, not a plausible invented explanation.

## Paris ecosystem signals

| Public evidence | What it tells us | Implication |
| --- | --- | --- |
| [Doctolib engineering: monitoring 100+ features](https://medium.com/doctolib/analytics-at-scale-the-frameworks-behind-monitoring-100-features-2-2-212119e60a9c) and [analytics platform role](https://jobs.ashbyhq.com/doctolib/1843d845-2ad5-4dec-b455-3eebf105eccb) | Governed definitions and sourced AI analytics are actual engineering concerns; Doctolib's stated objective concerns certified/sourced answers. | Evidence-grounded calculation is relevant. This does not imply a job offer or demand for this standalone product. |
| [Dataiku semantic models](https://doc.dataiku.com/agent-management/latest/semantic-models/index.html) and [Dataiku Headless](https://www.dataiku.com/company/news/dataiku-introduces-headless) | Semantic relationships and governed data workflows are integrated into agent tooling. | Do not duplicate the semantic layer or attempt to replace Dataiku. Interoperate with approved exports. |
| [Pigment Analyst Agent](https://www.pigment.com/ai/analyst-agent) and [vendor-reported ClickUp use case](https://www.pigment.com/customer-stories/clickup) | The first-draft variance/contribution analysis is a practical workflow, already served in a major planning product. | Narrow to a local conversion metric and independent artifact verification, rather than inventing a broad FP&A system. |
| [Paris dbt community, Dec 8 meetup](https://www.meetup.com/fr-fr/paris-dbt-meetup/events/317467667/) | Oodrive's company-scale agent-served analytics presentation indicates practitioner interest. | A practitioner feedback route, not a user count. |
| [dbt Semantic Layer](https://docs.getdbt.com/docs/use-dbt-semantic-layer/dbt-sl), [dbt MCP](https://docs.getdbt.com/docs/dbt-ai/about-mcp), [MetricFlow](https://github.com/dbt-labs/metricflow) | Existing standards and tools centralize governed metric definitions and agent access. | Evidence packs are a verification/handoff format; this project is not a new query engine or semantic catalog. |

### Additional Paris-market evidence, 24 December 2026

- [Contentsquare’s MCP integration](https://support.contentsquare.com/hc/en-us/articles/52356451902737-How-to-use-MCP) explicitly supports checkout conversion and week-over-week metrics, with permissions scoped to the connected analytics platform. Its [product capabilities](https://contentsquare.com/platform/capabilities/mcp-server/) also include additional analysis tools beyond the MCP interface. This is strong evidence that the question is useful, not that users need another analytics platform.
- [Dust’s Amplitude integration](https://docs.dust.tt/changelog/amplitude-mcp-integration-query-your-product-data-with-natural-language) describes a product-manager checkout experiment and recurring stakeholder reporting. It already obtains metrics from a connected service; a local, independently verifiable handoff is a narrower hypothesis for a team that cannot or does not want to connect its source.
- [Amo’s Paris Data Engineer role](https://jobs.ashbyhq.com/amo/4c520b40-5710-4326-a8c0-9c6134a02b4d/) requests PySpark, Spark SQL, Parquet, reliable data processing, attribution and offline evaluation. This supports the relevance of the engineering techniques, not an assertion that the prototype satisfies production or geospatial requirements.
- [Doctolib’s ingestion and data-mesh engineering article](https://medium.com/doctolib/from-middleman-to-copilot-doctolibs-data-mesh-shift-seen-from-ingestion-c050b17fcd4f) describes product-team self-service and governed input contracts. [Giskard’s evaluation documentation](https://docs.giskard.ai/hub/ui/evaluations) describes datasets, custom agent checks and reporting. Both reinforce the importance of explicit contracts and evaluation, while showing how much broader existing enterprise tooling already is.

These are public examples of work being done, not evidence of unmet market demand for this standalone product. Two narrow validation candidates are (1) a small product analytics team or consultant comparing an approved local export weekly and handing a checkable report to a product manager, and (2) an agent engineer using a local deterministic tool and independent evidence checks to test incorrect or unsupported references. Start with the public synthetic fixture in either case. Avoid broad BI, arbitrary warehouse queries or external sharing until an actual practitioner reports a concrete need.

## Differentiation to test

The hypothesis is value for small or mid-size software teams and independent engineers who want a repeatable, offline check against a narrow approved extract, without standing up an analytics platform, configuring warehouse credentials or paying for inference. Mature enterprise teams may already have this capability and would not benefit from a separate product. The protocol is a means of integration, not the innovation: deterministic counts, transparent definitions and reproducible evidence are the useful properties. The MVP cannot interpret arbitrary natural language questions, infer causality, or certify an upstream warehouse definition.

## Validation plan before claiming demand

The [Paris dbt meetup](https://www.meetup.com/paris-dbt-meetup/) and [dbt community](https://community.getdbt.com/) are possible channels for post-holiday feedback. No contact has been made. Ask practitioners who already own conversion analytics to try the synthetic fixture or an independently approved normalized extract, never customer data without authorization.

1. Can a first-time operator reproduce a verified report with the local demo and explain its numerator, denominator and time windows?
2. Can they map an actual metric definition into the limited input contract without altering its meaning? If not, record the mismatch and do not claim parity.
3. Can another agent retrieve a saved comparison and cite the same evidence without another calculation or model call?
4. Does the artifact save manual work in a recurring review? Time the existing workflow and the prototype; measure mistakes and rejected valid inputs, not merely clicks.
5. Would the participant use the tool for the next similar review, and why? A concrete reuse decision is stronger evidence than a compliment.

### A practical first pilot (not an adoption claim)

Use the public synthetic fixture only for the first 15-minute walkthrough. Do not request customer data or access to a participant's warehouse.

| Task | Observable evidence |
| --- | --- |
| Open the recorded workbench and explain the 41%→22% change | Can the participant distinguish the two contributions from causation without coaching? |
| Download the evidence pack; run the offline verification command | Did it pass, and could they identify what was and was not verified? |
| Select the invalid duplicate-session example | Did they recognize the withholding as a data-quality safeguard, rather than a missing report? |
| Describe a real recurring conversion review | Is the session/purchase definition compatible? What existing tools, time and manual work does the current process require? |

For public synthetic-workflow feedback, use the [local workflow feedback form](https://github.com/SyedTashfin/Cloud-Analytics-ML-Pipeline/issues/new?template=local-feedback.yml). For an independent second session, only if the participant has permission to use a suitable local export, compare elapsed time, rejected inputs and confidence in source evidence with their existing process. Record anonymized pass/fail, time and qualitative feedback with consent; no automatic telemetry is required. A useful next-step signal is at least one concrete request to use the tool for a recurring review and two independent operators completing the synthetic check without assistance. Even that is not product-market fit. If their workflow is already well served or the data contract does not match, do not broaden inputs or claim demand; record the reason.

If users need arbitrary metrics, relational modeling, privacy-preserving multi-tenancy, or instant high-scale queries, the current narrow local prototype may not solve their problem. Stop rather than add uncontrolled features. Real adoption and production reliability must be established by independent use.

## Proposed next milestone

The [verified agent handoff architecture (ADR 0003)](adr/0003-verified-agent-handoff.md) addresses an observed downstream failure: even after correctly retrieving a withheld evidence pack, a model invented conversion counts. The proposed local consumer boundary would publish only deterministically composed, verified facts or a fixed refusal. A bounded [local reference implementation](agent-handoff.md) is available for technical evaluation. The independent pilot is still required before broadening it or claiming repeat-use value beyond the existing no-model report; if the user's actual problem is a missing compatible export, revise the decision rather than building both.
