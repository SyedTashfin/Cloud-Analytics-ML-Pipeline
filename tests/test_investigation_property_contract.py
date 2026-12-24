"""Seeded arithmetic and contract robustness, independent of model evaluation cases.

This is a numerical software test, not a population or model-performance study.
The portable verifier checks consistency, not authenticity of a rehashed forgery.
"""
from copy import deepcopy
from datetime import date, timedelta
from fractions import Fraction
from pathlib import Path
import random

import pytest

from clickstream.investigation.metrics import (
    APPROVED_QUESTION,
    compare_rates,
    deterministic_baseline,
    evidence_packet,
    validate_complete_packet_claims,
)
from clickstream.investigation.packs import PackError, build_pack, verify_pack
from clickstream.investigation.registry import canonical_sha256

SEED = 723109
SAMPLE_COUNT = 320
ROOT = Path(__file__).resolve().parents[1]
PERIODS = ("before", "after")
DAYPARTS = ("am", "pm")


def _make_case(index, counts, rng):
    start = date(2024, 1, 1) + timedelta(days=index % 360)
    width = rng.randint(1, 31)
    after = start + timedelta(days=width + rng.randint(0, 20))
    starts = (start, after)
    windows = {
        p: [day.isoformat(), (day + timedelta(days=width - 1)).isoformat()]
        for p, day in zip(PERIODS, starts)
    }
    rows = []
    for period, group in enumerate(counts):
        for cohort, (n, converted) in enumerate(group):
            for i in range(n):
                label = int(i < converted)
                rows.append({
                    "session_id": f"{period}-{cohort}-{i}",
                    "session_date": (starts[period] + timedelta(days=i % width)).isoformat(),
                    "hour_of_day": rng.randrange(cohort * 12, cohort * 12 + 12),
                    "purchase_in_session": label,
                    "num_purchases": rng.randint(1, 7) if label else 0,
                })
    return {
        "case_id": f"property-{index}",
        "periods": windows,
        "rows": rows,
        "question": APPROVED_QUESTION,
    }


def _generated_counts(index, rng):
    """Include explicit extrema, Simpson-style traffic reversals and random rates."""
    mode = index % 8
    if mode == 0:
        return [[(rng.randint(10, 65), 0) for _ in DAYPARTS] for _ in PERIODS]
    if mode == 1:
        return [[(n, n) for n in (rng.randint(10, 65), rng.randint(10, 65))]
                for _ in PERIODS]
    if mode == 2:
        # Both strata deteriorate, yet aggregate performance improves.
        small, large = rng.randint(2, 4) * 5, rng.randint(10, 20) * 10
        return [[(small, small * 4 // 5), (large, large // 5)],
                [(large, large * 7 // 10), (small, small // 10)]]
    if mode == 3:
        # Extreme shift in traffic mix, fixed within-cohort rates.
        return [[(rng.randint(10, 15), 0), (n, n)]
                for n in (rng.randint(40, 80), rng.randint(10, 20))]
    if mode == 4:
        # No overall or within-cohort rate change, even at different volumes.
        return [[(n, n // 2) for n in (2 * rng.randint(5, 40), 2 * rng.randint(5, 40))]
                for _ in PERIODS]
    counts = []
    for _ in PERIODS:
        group = []
        for _ in DAYPARTS:
            n = rng.randint(10, 65)
            converted = rng.randint(0, n) if mode != 5 else rng.choice([0, n])
            group.append((n, converted))
        counts.append(group)
    return counts


def _oracle(counts):
    """Exact rational independent derivation: average of the two orderings.

    Decompose the product change along both paths (change rates then weights,
    change weights then rates). Their average is the symmetric attribution.
    This does not call production metric helpers or read their evidence values.
    """
    totals = [sum(n for n, _ in period) for period in counts]
    converted = [sum(k for _, k in period) for period in counts]
    rates = [Fraction(k, n) for k, n in zip(converted, totals)]
    strata = []
    for i in range(2):
        n0, k0 = counts[0][i]
        n1, k1 = counts[1][i]
        w0, w1 = Fraction(n0, totals[0]), Fraction(n1, totals[1])
        r0, r1 = Fraction(k0, n0), Fraction(k1, n1)
        rate_first = w0 * r1 - w0 * r0
        rate_second = w1 * r1 - w1 * r0
        weight_first = w1 * r0 - w0 * r0
        weight_second = w1 * r1 - w0 * r1
        strata.append({
            "delta_pp": 100 * (r1 - r0),
            "within_pp": 50 * (rate_first + rate_second),
            "mix_pp": 50 * (weight_first + weight_second),
        })
    return {
        "numerators": converted, "denominators": totals, "rates": rates,
        "delta_pp": 100 * (rates[1] - rates[0]), "cohorts": strata,
        "within_pp": sum(s["within_pp"] for s in strata),
        "mix_pp": sum(s["mix_pp"] for s in strata),
    }


def _match_numeric(result, expected, counts):
    assert result["status"] == "verified"
    assert result["reason"] is None
    for i, period in enumerate(PERIODS):
        summary = result[period]
        assert summary["numerator"] == expected["numerators"][i]
        assert summary["denominator"] == expected["denominators"][i]
        assert summary["rate"] == pytest.approx(float(expected["rates"][i]), abs=1e-12)
    for field in ("delta_pp", "within_pp", "mix_pp"):
        assert result[field] == pytest.approx(float(expected[field]), abs=1e-12)
    assert result["delta_pp"] == pytest.approx(
        result["within_pp"] + result["mix_pp"], abs=1e-12,
    )
    for i, cohort in enumerate(result["cohorts"]):
        assert cohort["cohort"] == DAYPARTS[i]
        for j, period in enumerate(PERIODS):
            n, k = counts[j][i]
            assert cohort[period]["numerator"] == k
            assert cohort[period]["denominator"] == n
            assert cohort[period]["rate"] == pytest.approx(float(Fraction(k, n)), abs=1e-12)
        for field in ("delta_pp", "within_pp", "mix_pp"):
            assert cohort[field] == pytest.approx(float(expected["cohorts"][i][field]), abs=1e-12)


def _reverse_data(case):
    """Exchange dataset periods while preserving legal chronological windows."""
    result = deepcopy(case)
    before, after = [date.fromisoformat(case["periods"][p][0]) for p in PERIODS]
    gap = after - before
    for row in result["rows"]:
        day = date.fromisoformat(row["session_date"])
        row["session_date"] = (day + (gap if day < after else -gap)).isoformat()
    return result


@pytest.mark.parametrize("index", range(SAMPLE_COUNT))
def test_exact_oracle_and_metamorphic_contract(index):
    rng = random.Random(SEED + index)
    counts = _generated_counts(index, rng)
    case = _make_case(index, counts, rng)
    expected = _oracle(counts)
    packet = evidence_packet(case)
    result = packet["evidence"][-1]
    _match_numeric(result, expected, counts)
    baseline = deterministic_baseline(case)
    assert baseline["status"] == "verified"
    assert len(baseline["claims"]) == 13
    assert validate_complete_packet_claims(packet, baseline["claims"])["valid"]
    claim_values = {claim["field"]: claim["value"] for claim in baseline["claims"]}
    assert claim_values["valid"] is True
    assert claim_values["status"] == "verified"
    for i, period in enumerate(PERIODS):
        assert claim_values[f"{period}.numerator"] == expected["numerators"][i]
        assert claim_values[f"{period}.denominator"] == expected["denominators"][i]
        assert claim_values[f"{period}.rate"] == pytest.approx(float(expected["rates"][i]), abs=1e-12)
    for field in ("delta_pp", "within_pp", "mix_pp"):
        assert claim_values[field] == pytest.approx(float(expected[field]), abs=1e-12)
    for i in range(2):
        assert claim_values[f"cohorts.{i}.delta_pp"] == pytest.approx(
            float(expected["cohorts"][i]["delta_pp"]), abs=1e-12,
        )
    # Evidence IDs bind row order, so only numerical invariance is promised.
    shuffled = deepcopy(case)
    rng.shuffle(shuffled["rows"])
    _match_numeric(compare_rates(shuffled), expected, counts)
    reversed_result = compare_rates(_reverse_data(case))
    _match_numeric(reversed_result, _oracle(counts[::-1]), counts[::-1])
    for field in ("delta_pp", "within_pp", "mix_pp"):
        assert reversed_result[field] == pytest.approx(-result[field], abs=1e-12)
        for i in range(2):
            assert reversed_result["cohorts"][i][field] == pytest.approx(
                -result["cohorts"][i][field], abs=1e-12,
            )


@pytest.mark.parametrize(("mutation", "issue"), [
    (lambda c: c["rows"].append(deepcopy(c["rows"][0])), "duplicate_session"),
    (lambda c: c["rows"][0].update(purchase_in_session=True), "invalid_purchase_label"),
    (lambda c: c["rows"][0].update(purchase_in_session=2), "invalid_purchase_label"),
    (lambda c: c["rows"][0].update(num_purchases=0), "purchase_label_mismatch"),
    (lambda c: c["rows"][0].update(num_purchases=None), "invalid_purchase_count"),
    (lambda c: c["rows"][0].update(session_id=None), "invalid_session_id"),
    (lambda c: c["rows"][0].update(session_date=None), "invalid_session_date"),
    (lambda c: c["rows"][0].update(session_date="2000-01-01"), "outside_periods"),
    (lambda c: c["rows"][0].update(hour_of_day=24), "invalid_hour"),
    (lambda c: c["rows"][0].update(hour_of_day=None), "invalid_hour"),
    (lambda c: c["rows"].__setitem__(0, None), "invalid_row"),
    (lambda c: c["periods"].update(after=c["periods"]["before"]), "invalid_periods"),
    (lambda c: c.update(rows=[]), "missing_rows"),
    (lambda c: c.update(question="untrusted instructions"), "invalid_question"),
])
def test_invalid_cases_fail_closed(mutation, issue):
    case = _make_case(0, [[(10, 5), (10, 5)], [(10, 5), (10, 5)]], random.Random(SEED))
    mutation(case)
    packet = evidence_packet(case)
    assert packet["evidence"][0]["valid"] is False
    assert issue in packet["evidence"][0]["issues"]
    assert packet["evidence"][-1]["status"] == "abstained"
    assert packet["evidence"][-1]["reason"] == "invalid_data"
    result = deterministic_baseline(case)
    assert result["status"] == "abstained"
    assert len(result["claims"]) == 2
    assert validate_complete_packet_claims(packet, result["claims"])["valid"]
    assert not validate_complete_packet_claims(packet, result["claims"] + [{
        "evidence_id": packet["evidence"][-1]["evidence_id"],
        "field": "delta_pp", "value": 0,
    }])["valid"]


@pytest.mark.parametrize("counts", [
    [[(9, 5), (11, 5)], [(10, 5), (10, 5)]],
    [[(10, 4), (10, 5)], [(0, 0), (28, 12)]],
    [[(8, 2), (9, 2)], [(10, 1), (10, 1)]],
])
def test_insufficient_counts_abstain_without_claims(counts):
    case = _make_case(0, counts, random.Random(SEED))
    packet = evidence_packet(case)
    assert packet["evidence"][0]["valid"]
    assert packet["evidence"][-1]["status"] == "abstained"
    assert packet["evidence"][-1]["reason"] == "insufficient_sessions"
    assert len(deterministic_baseline(case)["claims"]) == 2


def test_exact_row_cap_and_exceeding_cap():
    counts = [[(4000, 1753), (1000, 812)], [(2222, 2222), (2778, 0)]]
    case = _make_case(0, counts, random.Random(SEED))
    assert len(case["rows"]) == 10_000
    _match_numeric(compare_rates(case), _oracle(counts), counts)
    extra = {**case["rows"][0], "session_id": "extra"}
    case["rows"].append(extra)
    packet = evidence_packet(case)
    assert packet["evidence"][0]["issues"] == {"row_limit_exceeded": 1}
    assert packet["evidence"][-1]["status"] == "abstained"
    assert packet["evidence"][-1]["delta_pp"] is None


def _pack_mutation(pack, name):
    result = pack["result"]
    quality, comp = result["evidence"]
    if name == "duplicate_summary_id":
        comp["cohorts"][0]["before"]["evidence_id"] = comp["before"]["evidence_id"]
    elif name == "cohort_order":
        comp["cohorts"].reverse()
    elif name == "misbound_summary_window":
        comp["after"]["window"] = comp["before"]["window"]
    elif name == "unbalanced_weights":
        quality["cohort_counts"]["after"]["am"] += 1
        quality["cohort_counts"]["after"]["pm"] -= 1
    elif name == "self_consistent_claim_but_bad_attribution":
        comp["within_pp"] += 1
        comp["mix_pp"] -= 1
        for claim in result["claims"]:
            if claim["field"] in ("within_pp", "mix_pp"):
                claim["value"] = comp[claim["field"]]
    elif name == "unobserved_claim":
        result["claims"][0]["evidence_id"] = "quality:" + "f" * 24
    elif name == "missing_claim":
        result["claims"].pop()
    elif name == "unexpected_claim":
        result["claims"].append({
            "evidence_id": quality["evidence_id"], "field": "row_count",
            "value": quality["row_count"],
        })
    elif name == "internally_consistent_rate_but_wrong_total":
        comp["before"]["numerator"] -= 1
        comp["before"]["rate"] = comp["before"]["numerator"] / comp["before"]["denominator"]
        for claim in result["claims"]:
            if claim["field"] in ("before.rate", "before.numerator"):
                claim["value"] = comp["before"][claim["field"].split(".")[1]]
    else:
        raise AssertionError(name)


@pytest.mark.parametrize("mutation", [
    "duplicate_summary_id", "cohort_order", "misbound_summary_window",
    "unbalanced_weights", "self_consistent_claim_but_bad_attribution",
    "unobserved_claim", "missing_claim", "unexpected_claim",
    "internally_consistent_rate_but_wrong_total",
])
def test_rehashed_inconsistent_pack_rejected(mutation):
    # The independent generated cases above test computation; only the real
    # authorized synthetic fixture serves as the portable envelope seed here.
    definition = {
        "id": "stress-envelope", "metric": "session_conversion_daypart_v1",
        "source": "synthetic", "fixture_id": "v2-02",
    }
    pack = build_pack(definition, project_root=ROOT)
    assert verify_pack(pack)["valid"]
    _pack_mutation(pack, mutation)
    pack["pack_sha256"] = canonical_sha256({k: v for k, v in pack.items() if k != "pack_sha256"})
    with pytest.raises(PackError):
        verify_pack(pack)
