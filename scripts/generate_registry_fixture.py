#!/usr/bin/env python3
"""Write a small deterministic synthetic clickstream accepted by original Spark.

The data represents no real shop or users. It is an event-level contract test,
not empirical customer behaviour. No downloaded data, credentials or network.
"""
from __future__ import annotations

import argparse
import csv
from collections import defaultdict
from datetime import date, datetime, timedelta
from fractions import Fraction
import hashlib
import io
import json
from pathlib import Path
from typing import Any

COLUMNS = (
    "event_time", "event_type", "product_id", "category_id", "category_code",
    "brand", "price", "user_id", "user_session",
)
# Four seven-day populations: (AM sessions/conversions, PM sessions/conversions).
WEEKS = (((60, 6), (40, 2)), ((40, 2), (60, 3)),
         ((80, 4), (20, 1)), ((40, 4), (60, 6)))
START = date(2027, 1, 4)
PERIODS = {
    "week-1-vs-2": {"before": ["2027-01-04", "2027-01-10"], "after": ["2027-01-11", "2027-01-17"]},
    "week-2-vs-3": {"before": ["2027-01-11", "2027-01-17"], "after": ["2027-01-18", "2027-01-24"]},
    "fortnight-compare": {"before": ["2027-01-04", "2027-01-17"], "after": ["2027-01-18", "2027-01-31"]},
}


def _counts(n: int, d: int) -> dict[str, int | float]:
    return {"numerator": n, "denominator": d, "rate": n / d}


def _cohort(name, before, after, delta, within, mix):
    return {"cohort": name, "before": _counts(*before), "after": _counts(*after),
            "delta_pp": delta, "within_pp": within, "mix_pp": mix}


# Independently specified rational arithmetic; not computed with project metrics.
EXPECTED = {
    "week-1-vs-2": {
        "before": _counts(8, 100), "after": _counts(5, 100), "delta_pp": -3.0,
        "within_pp": -2.5, "mix_pp": -0.5,
        "cohorts": [_cohort("am", (6, 60), (2, 40), -5.0, -2.5, -1.5),
                    _cohort("pm", (2, 40), (3, 60), 0.0, 0.0, 1.0)],
    },
    "week-2-vs-3": {
        "before": _counts(5, 100), "after": _counts(5, 100), "delta_pp": 0.0,
        "within_pp": 0.0, "mix_pp": 0.0,
        "cohorts": [_cohort("am", (2, 40), (4, 80), 0.0, 0.0, 2.0),
                    _cohort("pm", (3, 60), (1, 20), 0.0, 0.0, -2.0)],
    },
    "fortnight-compare": {
        "before": _counts(13, 200), "after": _counts(15, 200), "delta_pp": 1.0,
        "within_pp": float(Fraction(229, 240)), "mix_pp": float(Fraction(11, 240)),
        "cohorts": [
            _cohort("am", (8, 100), (8, 120), -4/3, -11/15, 11/15),
            _cohort("pm", (5, 100), (7, 80), 15/4, 27/16, -11/16),
        ],
    },
}


def fixture_bytes() -> bytes:
    """Canonical UTF-8 CSV using LF, fixed order and explicit event times."""
    handle = io.StringIO(newline="")
    writer = csv.writer(handle, lineterminator="\n")
    writer.writerow(COLUMNS)
    for week, cohorts in enumerate(WEEKS):
        for daypart, (sessions, converted) in enumerate(cohorts):
            for i in range(sessions):
                day = START + timedelta(days=week * 7 + i % 7)
                hour = (8 + 2 * (i % 2)) if daypart == 0 else (14 + 3 * (i % 2))
                initial = datetime.combine(day, datetime.min.time()).replace(hour=hour, minute=(i * 13) % 40)
                session = f"synthetic-{week + 1}-{daypart}-{i:03}"
                user = 100_000 + (i + daypart * 40 + week * 17) % 131
                product = 1000 + (i * 3 + daypart + week) % 37
                category = 10 + product % 4
                # Distribute converted sessions throughout the population.
                is_converted = (i * converted) // sessions != ((i + 1) * converted) // sessions
                events = ["view"] * (1 + i % 3)
                if is_converted or i % 5 == 0:
                    events.append("cart")
                if is_converted:
                    events.extend(["purchase"] * (1 + i % 2))
                for j, event in enumerate(events):
                    timestamp = initial + timedelta(seconds=j * (29 + i % 30))
                    price = f"{20 + (product % 13) * 5}.00"
                    writer.writerow((
                        timestamp.strftime("%Y-%m-%d %H:%M:%S"), event,
                        product, category, f"synthetic.category{category}",
                        f"synthetic-brand-{category}", price, user, session,
                    ))
    return handle.getvalue().encode("utf-8")


# Frozen fixture identity; set before acceptance or model invocation.
FIXTURE_SHA256 = "60d0371232ff302acb605c2737930b332df05fdc4aec292e214e9a58d77c594d"


def write_fixture(output: Path) -> dict[str, Any]:
    """Create exactly one new output file. Existing file/symlink is never replaced."""
    data = fixture_bytes()
    actual = hashlib.sha256(data).hexdigest()
    if actual != FIXTURE_SHA256:
        raise ValueError("fixture_identity_changed")
    with output.open("xb") as handle:
        handle.write(data)
    return {
        "sha256": actual, "bytes": len(data), "events": len(data.splitlines()) - 1,
        "sessions": 400, "synthetic": True,
    }


def raw_event_oracle(csv_path: Path, periods: dict[str, list[str]]) -> dict[str, Any]:
    """Independent pure-Python raw-event oracle, separate from Spark and metrics."""
    sessions: dict[str, list[tuple[datetime, bool]]] = defaultdict(list)
    with csv_path.open(encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        if tuple(reader.fieldnames or []) != COLUMNS:
            raise ValueError("unexpected CSV schema")
        for row in reader:
            ts = datetime.strptime(row["event_time"], "%Y-%m-%d %H:%M:%S")
            sessions[row["user_session"]].append((ts, row["event_type"] == "purchase"))

    counts = {(period, cohort): [0, 0] for period in ("before", "after") for cohort in ("am", "pm")}
    for events in sessions.values():
        day = min(ts for ts, _ in events)
        cohort = "am" if day.hour < 12 else "pm"
        for period in ("before", "after"):
            start, end = map(date.fromisoformat, periods[period])
            if start <= day.date() <= end:
                bucket = counts[(period, cohort)]
                bucket[0] += int(any(purchase for _, purchase in events))
                bucket[1] += 1
    totals = {
        period: tuple(sum(counts[(period, c)][i] for c in ("am", "pm")) for i in (0, 1))
        for period in ("before", "after")
    }
    within_terms, mix_terms = [], []
    cohorts = []
    for cohort in ("am", "pm"):
        b, a = counts[("before", cohort)], counts[("after", cohort)]
        r0, r1 = Fraction(*b), Fraction(*a)
        p0, p1 = Fraction(b[1], totals["before"][1]), Fraction(a[1], totals["after"][1])
        within = 50 * (p0 + p1) * (r1 - r0)
        mix = 50 * (r0 + r1) * (p1 - p0)
        within_terms.append(within)
        mix_terms.append(mix)
        cohorts.append(_cohort(cohort, b, a, float(100 * (r1 - r0)), float(within), float(mix)))
    return {
        "before": _counts(*totals["before"]), "after": _counts(*totals["after"]),
        "delta_pp": float(100 * (Fraction(*totals["after"]) - Fraction(*totals["before"]))),
        "within_pp": float(sum(within_terms)), "mix_pp": float(sum(mix_terms)), "cohorts": cohorts,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path, help="New CSV path (parent directory must exist)")
    args = parser.parse_args()
    print(json.dumps(write_fixture(args.output), sort_keys=True))


if __name__ == "__main__":
    main()
