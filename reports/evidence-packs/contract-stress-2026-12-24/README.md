# Seeded deterministic contract stress — 24 December 2026

**347 tests passed** in 2.21 seconds on local Python 3.11 in the initial independent run. This is a deterministic calculation and software-contract test, not a population study or a model-accuracy claim.

The [test source](../../../tests/test_investigation_property_contract.py) uses seed **723109** and 320 generated valid cases (304 unique count matrices). Each case is compared against an independently implemented rational arithmetic oracle, including swapped periods, shuffled rows and the exact attribution identity. Cases include zero/all conversions, stable rates, skewed or changing composition and Simpson-style reversals. These are not the 12 frozen model-selection cases.

Other gates: fourteen malformed inputs and three insufficient-sample cases; exact 10,000 rows allowed and 10,001 rejected; nine rehashed inconsistent pack mutations, including coordinated claim changes with a false within/mix split that preserves the total change. A fully self-consistent forgery is not authenticated by the offline verifier; externally trusted digests or source-aware recomputation are necessary.

Reproduce:

```sh
PYTHONPATH=src python -m pytest -q tests/test_investigation_property_contract.py
```

No model calls, remote endpoints, customer data or paid APIs. Numeric tests run against the existing calculation implementation without modifying the frozen V2 model-evaluation code.
