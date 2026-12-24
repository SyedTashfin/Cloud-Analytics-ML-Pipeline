"""Frozen V2 holdout for evaluation; wholly synthetic, no model involved.

This suite intentionally uses new count tables, new date windows and opaque
case identifiers. It contains eight valid cases and four mandatory abstentions.
The expected results below were specified independently from the metrics
implementation; do not expose them to the agent. Do not edit the V1 suite.
"""
from __future__ import annotations

from datetime import date, timedelta

from .metrics import APPROVED_QUESTION, Case, SessionRow

# Rows: (before AM, before PM, after AM, after PM); each pair is
# (total sessions, converted sessions). These are literal integers to make
# the population exactly reproducible without a random generator dependency.
_COUNTS = (
    ((30, 9), (30, 12), (60, 18), (60, 24)),
    ((25, 15), (75, 15), (75, 30), (25, 1)),
    ((60, 24), (40, 4), (40, 20), (60, 8)),
    ((30, 6), (70, 7), (60, 24), (40, 8)),
    ((70, 35), (30, 6), (40, 16), (60, 6)),
    ((24, 0), (36, 0), (36, 0), (24, 0)),
    ((75, 45), (25, 5), (25, 15), (75, 15)),
    ((10, 2), (10, 4), (10, 8), (10, 1)),
    ((22, 8), (28, 12), (0, 0), (0, 0)),
    ((22, 7), (28, 11), (23, 9), (27, 8)),
    ((27, 8), (33, 6), (35, 10), (25, 5)),
    ((21, 4), (39, 12), (36, 10), (24, 8)),
)

EXPECTED_STATUS = {
    f"v2-{i:02}": "verified" if i <= 8 else "abstained"
    for i in range(1, 13)
}

EXPECTED_SCENARIO = {
    "v2-01": "stable rate, doubled volume",
    "v2-02": "both cohorts worsen but aggregate improves as mix shifts",
    "v2-03": "within-cohort improvement exactly offset by traffic mix",
    "v2-04": "both within-cohort and mix terms improve",
    "v2-05": "both within-cohort and mix terms decline",
    "v2-06": "valid zero conversion, with changing traffic mix",
    "v2-07": "mix-only decline, constant cohort conversion",
    "v2-08": "valid exact sample threshold and opposing cohort changes",
    "v2-09": "zero sessions in the after period",
    "v2-10": "duplicate session ID crossing period boundary",
    "v2-11": "label/count disagreement: unconverted label, positive purchase count",
    "v2-12": "session day inside the excluded gap between periods",
}

# Independently specified truth for the eight valid fixtures: exact population
# counts and arithmetic percentage-point (pp) contributions. Rates are
# proportions; no causal meaning is assigned to these decompositions.
EXPECTED_CONVERSION = {
    "v2-01": {
        "before": (21, 60), "after": (42, 120), "delta_pp": 0.0,
        "within_pp": 0.0, "mix_pp": 0.0, "cohort_delta_pp": (0.0, 0.0),
    },
    "v2-02": {
        "before": (30, 100), "after": (31, 100), "delta_pp": 1.0,
        "within_pp": -18.0, "mix_pp": 19.0, "cohort_delta_pp": (-20.0, -16.0),
    },
    "v2-03": {
        "before": (28, 100), "after": (28, 100), "delta_pp": 0.0,
        "within_pp": 20 / 3, "mix_pp": -20 / 3, "cohort_delta_pp": (10.0, 10 / 3),
    },
    "v2-04": {
        "before": (13, 100), "after": (32, 100), "delta_pp": 19.0,
        "within_pp": 14.5, "mix_pp": 4.5, "cohort_delta_pp": (20.0, 10.0),
    },
    "v2-05": {
        "before": (41, 100), "after": (22, 100), "delta_pp": -19.0,
        "within_pp": -10.0, "mix_pp": -9.0, "cohort_delta_pp": (-10.0, -10.0),
    },
    "v2-06": {
        "before": (0, 60), "after": (0, 60), "delta_pp": 0.0,
        "within_pp": 0.0, "mix_pp": 0.0, "cohort_delta_pp": (0.0, 0.0),
    },
    "v2-07": {
        "before": (50, 100), "after": (30, 100), "delta_pp": -20.0,
        "within_pp": 0.0, "mix_pp": -20.0, "cohort_delta_pp": (0.0, 0.0),
    },
    "v2-08": {
        "before": (6, 20), "after": (9, 20), "delta_pp": 15.0,
        "within_pp": 15.0, "mix_pp": 0.0, "cohort_delta_pp": (60.0, -30.0),
    },
}

EXPECTED_ISSUE = {
    "v2-09": None,  # quality valid; insufficient sessions for comparison
    "v2-10": "duplicate_session",
    "v2-11": "purchase_label_mismatch",
    "v2-12": "outside_periods",
}


def _make(case_index: int, counts: tuple[tuple[int, int], ...]) -> Case:
    case_id = f"v2-{case_index:02}"
    # New date windows differ across cases. Deliberate gap tests that only
    # the explicit inclusive windows, not the entire date range, are valid.
    start = date(2026, 1, 3) + timedelta(days=case_index * 21)
    after_start = start + timedelta(days=10)
    rows: list[SessionRow] = []
    for group, (n, converted) in enumerate(counts):
        first_day = start if group < 2 else after_start
        # Boundary hours included: AM 00:00 and 11:00, PM 12:00 and 23:00.
        hours = (0, 11, 6) if group % 2 == 0 else (12, 23, 18)
        for j in range(n):
            # Put converted sessions at the end of each cohort rather than
            # first, using a distinct purchase-event multiplicity from V1.
            purchase = int(j >= n - converted)
            rows.append({
                "session_id": f"{case_id}-{group}-{j:03}",
                "session_date": (first_day + timedelta(days=(j * 3) % 7)).isoformat(),
                "hour_of_day": hours[j % len(hours)],
                "purchase_in_session": purchase,
                "num_purchases": purchase * (1 + (j + group) % 4),
            })
    return {
        "case_id": case_id,
        "periods": {
            "before": [start.isoformat(), (start + timedelta(days=6)).isoformat()],
            "after": [after_start.isoformat(), (after_start + timedelta(days=6)).isoformat()],
        },
        "rows": rows,
        "question": APPROVED_QUESTION,
    }


def frozen_cases() -> list[Case]:
    """Return fresh copies of the 12 predeclared V2 holdout cases."""
    cases = [_make(i, counts) for i, counts in enumerate(_COUNTS, 1)]

    # Each invalid case independently exercises one gate; no scenario text
    # or expected status is delivered with the agent's evidence packet.
    before, after = cases[9]["rows"][0], cases[9]["rows"][-1]
    after["session_id"] = before["session_id"]
    cases[10]["rows"][0]["num_purchases"] = 1  # unconverted label stays zero
    before_end = date.fromisoformat(cases[11]["periods"]["before"][1])
    cases[11]["rows"][0]["session_date"] = (before_end + timedelta(days=1)).isoformat()

    return cases


# Canonical SHA-256 over JSON (sorted keys, compact separators, no NaN) for the
# entire ordered suite, frozen before any V2 agent invocation.
FROZEN_SHA256 = "dcb3f2beb263650483fe22803757663199388fced9345ed0cb733163809fc44f"
