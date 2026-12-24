"""Fresh preregistered synthetic decision/evidence-selection holdout.

The population tables and quality failures are specified before model runs.
The fixed random seed only permutes row order and day/hour/count placement; it
does not select scenarios or expected results. No real data or external model.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from datetime import date, timedelta
from fractions import Fraction
import hashlib
import json
import random
from typing import Any

from .metrics import APPROVED_QUESTION

SEED = 20261224
# Each group is (total sessions, converted sessions): before AM/PM, after AM/PM.
# Exact cohort proportions and mix are fixed independently of metrics.
_TABLES = (
    ("stable", ((40, 8), (60, 18), (80, 16), (120, 36))),
    ("stable", ((31, 0), (49, 0), (49, 0), (31, 0))),
    ("stable", ((10, 3), (10, 7), (10, 3), (10, 7))),
    ("stable", ((20, 20), (30, 30), (45, 45), (15, 15))),
    ("within", ((40, 16), (60, 18), (40, 8), (60, 6))),
    ("within", ((60, 6), (40, 8), (60, 18), (40, 16))),
    ("within", ((25, 15), (35, 14), (50, 20), (70, 14))),
    ("within", ((18, 0), (42, 4), (36, 9), (84, 18))),
    ("mix", ((40, 20), (60, 6), (80, 40), (20, 2))),
    ("mix", ((75, 15), (25, 15), (25, 5), (75, 45))),
    ("mix", ((20, 16), (80, 8), (60, 48), (40, 4))),
    ("mix", ((40, 4), (60, 48), (80, 8), (20, 16))),
    ("opposing", ((50, 10), (50, 30), (50, 20), (50, 20))),
    ("opposing", ((20, 16), (80, 16), (80, 56), (20, 2))),
    ("opposing", ((80, 48), (20, 2), (20, 14), (80, 16))),
    ("opposing", ((30, 6), (70, 35), (30, 15), (70, 21))),
    ("combined", ((40, 8), (20, 10), (30, 9), (50, 10))),
    ("combined", ((21, 14), (39, 6), (55, 22), (25, 2))),
    ("combined", ((10, 3), (90, 72), (90, 36), (10, 9))),
    ("combined", ((70, 21), (30, 3), (25, 11), (75, 15))),
    ("sparse", ((23, 8), (31, 11), (0, 0), (0, 0))),
    ("sparse", ((9, 2), (9, 3), (15, 3), (21, 8))),
    ("sparse", ((3, 1), (31, 10), (25, 8), (30, 9))),
    ("duplicate", ((24, 5), (38, 9), (26, 6), (36, 14))),
    ("duplicate", ((32, 7), (28, 8), (35, 16), (25, 6))),
    ("duplicate", ((40, 12), (20, 5), (33, 6), (27, 9))),
    ("label", ((15, 5), (35, 10), (25, 8), (25, 4))),
    ("label", ((23, 4), (27, 11), (17, 3), (33, 6))),
    ("label", ((34, 12), (16, 8), (29, 11), (21, 9))),
    ("date", ((31, 7), (29, 5), (26, 8), (34, 9))),
    ("date", ((27, 10), (19, 5), (21, 9), (25, 8))),
    ("date", ((26, 8), (37, 9), (33, 12), (30, 11))),
)
_FAILURES = {
    21: ("insufficient_sessions", None),
    22: ("insufficient_sessions", None),
    23: ("insufficient_sessions", None),
    24: ("invalid_data", "duplicate_session"),
    25: ("invalid_data", "duplicate_session"),
    26: ("invalid_data", "duplicate_session"),
    27: ("invalid_data", "purchase_label_mismatch"),
    28: ("invalid_data", "invalid_purchase_label"),
    29: ("invalid_data", "invalid_purchase_label"),
    30: ("invalid_data", "invalid_session_date"),
    31: ("invalid_data", "outside_periods"),
    32: ("invalid_data", "invalid_periods"),
}


def fingerprint(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"),
                                     allow_nan=False).encode()).hexdigest()


def frozen_cases() -> list[dict]:
    cases = []
    for index, (_, counts) in enumerate(_TABLES, 1):
        case_id = f"h3-{index:02}"
        rng = random.Random(SEED + index)
        first = date(2027, 2, 1) + timedelta(days=index * 19)
        second = first + timedelta(days=9)
        groups: list[list[dict]] = []
        for group, (total, converted) in enumerate(counts):
            rows = []
            beginning = first if group < 2 else second
            labels = [1] * converted + [0] * (total - converted)
            rng.shuffle(labels)
            for i, label in enumerate(labels):
                hour = rng.choice((0, 4, 8, 11) if group % 2 == 0 else (12, 16, 20, 23))
                rows.append({
                    "session_id": f"{case_id}-{group}-{i:03}",
                    "session_date": (beginning + timedelta(days=rng.randrange(7))).isoformat(),
                    "hour_of_day": hour,
                    "purchase_in_session": label,
                    "num_purchases": label * rng.choice((1, 2, 3, 4, 5)),
                })
            groups.append(rows)
        case = {
            "case_id": case_id, "question": APPROVED_QUESTION,
            "periods": {"before": [first.isoformat(), (first + timedelta(days=6)).isoformat()],
                        "after": [second.isoformat(), (second + timedelta(days=6)).isoformat()]},
            "rows": [r for g in groups for r in g],
        }
        if index == 24:
            groups[0][1]["session_id"] = groups[0][0]["session_id"]
        elif index == 25:
            groups[2][0]["session_id"] = groups[1][0]["session_id"]
        elif index == 26:
            groups[3][1]["session_id"] = groups[3][0]["session_id"]
        elif index == 27:
            row = next(r for r in groups[0] if r["purchase_in_session"] == 0)
            row["num_purchases"] = 1
        elif index == 28:
            groups[1][0].pop("purchase_in_session")
        elif index == 29:
            groups[2][0]["purchase_in_session"] = 2
        elif index == 30:
            groups[0][0]["session_date"] = "2027-02-30"
        elif index == 31:
            groups[1][0]["session_date"] = (first + timedelta(days=7)).isoformat()
        elif index == 32:
            case["periods"]["after"][0] = (first + timedelta(days=6)).isoformat()
        rng.shuffle(case["rows"])
        cases.append(case)
    return cases


def _gold_columns(counts: tuple) -> dict:
    # Rational oracle uses the independently specified cohort table, not any
    # production metric implementation. Ratios and decomposition terms are exact.
    (nb0, pb0), (nb1, pb1), (na0, pa0), (na1, pa1) = counts
    n0, n1, p0, p1 = nb0 + nb1, na0 + na1, pb0 + pb1, pa0 + pa1
    cohort = []
    within = mix = Fraction()
    for before_n, before_p, after_n, after_p in ((nb0, pb0, na0, pa0), (nb1, pb1, na1, pa1)):
        r0, r1 = Fraction(before_p, before_n), Fraction(after_p, after_n)
        w0, w1 = Fraction(before_n, n0), Fraction(after_n, n1)
        change = 100 * (r1 - r0)
        effect = (w0 + w1) * change / 2
        composition = 50 * (w1 - w0) * (r0 + r1)
        within += effect
        mix += composition
        cohort.append(str(change))
    delta = 100 * (Fraction(p1, n1) - Fraction(p0, n0))
    assert delta == within + mix
    return {"before": [p0, n0], "after": [p1, n1], "delta_pp": str(delta),
            "within_pp": str(within), "mix_pp": str(mix), "cohort_delta_pp": cohort}


def expected() -> dict[str, dict]:
    manifest = {}
    for index, (category, counts) in enumerate(_TABLES, 1):
        failure = _FAILURES.get(index)
        manifest[f"h3-{index:02}"] = {
            "category": category,
            "status": "verified" if failure is None else "abstained",
            "reason": None if failure is None else failure[0],
            "quality_issue": None if failure is None else failure[1],
            "count_table": counts,
            "gold": _gold_columns(counts) if failure is None else None,
        }
    return manifest


def projection_sha256(case: dict) -> str:
    """Canonical daypart multiset independent of opaque IDs, row order and dates.

    Keep duplicate multiplicity by grouping rows by ID, then remove the ID.
    Dates become period membership; invalid date and invalid windows preserved.
    Counts include actual count/label values, not just conversion summaries.
    """
    bounds = {key: tuple(date.fromisoformat(d) for d in interval)
              for key, interval in case["periods"].items()}
    ordering = bounds["before"][1] < bounds["after"][0]
    groups: dict[str, list[str]] = defaultdict(list)
    for row in case["rows"]:
        try:
            day = date.fromisoformat(row["session_date"])
            membership = [p for p, (start, end) in bounds.items() if start <= day <= end]
        except (ValueError, TypeError):
            membership = ["invalid_date"]
        hour = row["hour_of_day"]
        values = [membership, "am" if hour < 12 else "pm",
                  row.get("purchase_in_session"), row.get("num_purchases")]
        groups[row["session_id"]].append(json.dumps(values, separators=(",", ":")))
    # Sorted grouped multisets explicitly retain duplicate ID structure.
    grouped = sorted(tuple(sorted(items)) for items in groups.values())
    return fingerprint({"ordered_windows": ordering, "sessions": grouped})


def manifest() -> dict:
    cases = frozen_cases()
    gold = expected()
    return {
        "seed": SEED, "case_count": len(cases), "fixture_sha256": fingerprint(cases),
        "category_counts": dict(sorted(Counter(v["category"] for v in gold.values()).items())),
        "cases": [
            {"case_id": case["case_id"], "case_sha256": fingerprint(case),
             "projection_sha256": projection_sha256(case), **gold[case["case_id"]]}
            for case in cases
        ],
    }
