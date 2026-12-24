#!/usr/bin/env python3
"""Independent diversity/cardinality extension to the experimental Spark study.

Synthetic distributions only, not a workload forecast. No new product API.
"""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import date, timedelta
from fractions import Fraction
import hashlib
from importlib.metadata import version
import json
import math
import os
from pathlib import Path
import platform
import random
import subprocess
import sys
import tempfile
from time import perf_counter
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

from clickstream.investigation.local_runtime import (  # noqa: E402
    require_fresh_local_runtime, require_owned_local_session,
)
from clickstream.investigation.packs import build_pack  # noqa: E402
from clickstream.investigation.registry import canonical_bytes, canonical_sha256  # noqa: E402
from clickstream.investigation.spark_aggregation_v2 import (  # noqa: E402
    MAX_GROUPS, MAX_SELECTED_ROWS, AggregationError, aggregate,
)
from investigation_pack import _quiet_cli  # noqa: E402
from run_spark_aggregation_study import check_v1  # noqa: E402

SEED = 20261224
VOLUMES = (10_000, 25_000, 100_000)
PERIODS = {"before": ["2027-01-01", "2027-01-31"], "after": ["2027-03-01", "2027-03-31"]}
DEFINITION = {"id": "diversity-study", "metric": "session_conversion_daypart_v1",
              "source": "local_session_features", "periods": PERIODS}
COHORTS = ("am", "pm")
PERIOD_NAMES = ("before", "after")
AM_HOURS = tuple(range(12))
PM_HOURS = tuple(range(12, 24))
AM_WEIGHTS = (1, 1, 1, 1, 1, 2, 4, 8, 15, 20, 25, 21)
PM_WEIGHTS = (10, 12, 13, 14, 14, 15, 20, 23, 28, 22, 14, 8)
PURCHASE_COUNTS = (1, 2, 3, 4, 5, 8)
PURCHASE_WEIGHTS = (82, 12, 4, 1.5, 0.4, 0.1)
BASE_CONVERSION = {
    "before": {"am": 0.06, "pm": 0.10},
    "after": {"am": 0.05, "pm": 0.08},
}


class StudyError(RuntimeError):
    """Fixed diagnostic only."""


def require(condition, reason):
    if not condition:
        raise StudyError(reason)


def fixture(n):
    """Seeded generated complete sessions with pronounced daypart/hour skew.

    Absolute counts are not tuned to a target result. The independent Python
    oracle observes only the fixed generated population, not Spark results.
    """
    require(type(n) is int and n in VOLUMES, "invalid_size")
    rng = random.Random(SEED)
    days = {p: tuple(date.fromisoformat(PERIODS[p][0]) + timedelta(days=i) for i in range(31))
            for p in PERIOD_NAMES}
    weights = {p: tuple(1.0 if d.weekday() < 5 else 0.65 for d in interval)
               for p, interval in days.items()}
    rows = []
    for i in range(n):
        period = "before" if rng.random() < 0.52 else "after"
        am_share = 0.43 if period == "before" else 0.36
        cohort = "am" if rng.random() < am_share else "pm"
        day = rng.choices(days[period], weights=weights[period])[0]
        hour = rng.choices(AM_HOURS if cohort == "am" else PM_HOURS,
                           weights=AM_WEIGHTS if cohort == "am" else PM_WEIGHTS)[0]
        probability = BASE_CONVERSION[period][cohort] * (1.2 if day.weekday() >= 5 else 1.0)
        probability *= 1.1 if hour in (10, 11, 18, 19, 20) else 1.0
        purchased = int(rng.random() < probability)
        count = rng.choices(PURCHASE_COUNTS, weights=PURCHASE_WEIGHTS)[0] if purchased else 0
        rows.append((f"synthetic-diversity-{i:06}", day, hour, purchased, count))
    return rows


def independent_oracle(rows):
    """Python-only independent count/repeated JSON fingerprint over generated data."""
    counts = {p: {c: [0, 0] for c in COHORTS} for p in PERIOD_NAMES}
    projection = []
    raw_ids = set()
    for identifier, day, hour, label, occurrences in rows:
        require(identifier not in raw_ids and label == int(occurrences > 0), "invalid_oracle_row")
        raw_ids.add(identifier)
        period = "before" if date.fromisoformat(PERIODS["before"][0]) <= day <= date.fromisoformat(PERIODS["before"][1]) else "after"
        require(date.fromisoformat(PERIODS[period][0]) <= day <= date.fromisoformat(PERIODS[period][1]),
                "invalid_oracle_date")
        cohort = "am" if hour < 12 else "pm"
        counts[period][cohort][0] += label
        counts[period][cohort][1] += 1
        projection.append((day.isoformat(), hour, label, occurrences))
    totals = {p: [sum(counts[p][c][i] for c in COHORTS) for i in (0, 1)] for p in PERIOD_NAMES}

    def summary(pair):
        n, d = pair
        return {"numerator": n, "denominator": d, "rate": float(Fraction(n, d))}

    cohorts = []
    within = mix = Fraction()
    for c in COHORTS:
        b, a = counts["before"][c], counts["after"][c]
        r0, r1 = Fraction(*b), Fraction(*a)
        w0, w1 = Fraction(b[1], totals["before"][1]), Fraction(a[1], totals["after"][1])
        delta = 100 * (r1 - r0)
        effect, composition = 50 * (w0 + w1) * (r1 - r0), 50 * (w1 - w0) * (r0 + r1)
        within += effect
        mix += composition
        cohorts.append({"cohort": c, "before": summary(b), "after": summary(a),
                        "delta_pp": float(delta), "within_pp": float(effect), "mix_pp": float(composition)})
    delta = 100 * (Fraction(*totals["after"]) - Fraction(*totals["before"]))
    require(delta == within + mix, "oracle_arithmetic_mismatch")
    grouped = sorted((*group, n) for group, n in Counter(projection).items())
    return {
        "counts": counts, "group_count": len(grouped),
        # Direct repeated projection is feasible here only because the
        # independent *synthetic generator* made the Python rows. Production
        # experimental aggregate never collects these rows from Spark.
        "v1_projection_encoding_sha256": canonical_sha256(sorted(projection)),
        "grouped_projection_v2_sha256": canonical_sha256({"profile": "grouped_projection_v2", "groups": grouped}),
        "comparison": {"status": "verified", "reason": None,
                       "before": summary(totals["before"]), "after": summary(totals["after"]),
                       "delta_pp": float(delta), "within_pp": float(within), "mix_pp": float(mix),
                       "cohorts": cohorts},
        "conversion_occurrences": dict(sorted(Counter(row[4] for row in rows).items())),
        "date_hour_coverage": len({(row[1], row[2]) for row in rows}),
    }


def compare_tree(expected, actual):
    if isinstance(expected, dict):
        for key, value in expected.items():
            compare_tree(value, actual[key])
    elif isinstance(expected, list):
        require(len(expected) == len(actual), "oracle_comparison_mismatch")
        for value, observed in zip(expected, actual, strict=True):
            compare_tree(value, observed)
    elif type(expected) is float:
        require(math.isclose(expected, actual, abs_tol=1e-8, rel_tol=0), "oracle_comparison_mismatch")
    else:
        require(expected == actual, "oracle_comparison_mismatch")


def check_oracle(oracle, actual, n):
    require(actual["snapshot"]["row_count"] == n and actual["quality"]["valid"],
            "oracle_snapshot_mismatch")
    for key in ("group_count", "grouped_projection_v2_sha256", "v1_projection_encoding_sha256"):
        require(oracle[key] == actual["snapshot"][key], "oracle_projection_mismatch")
    compare_tree(oracle["comparison"], actual["comparison"])


def observed_aggregate(spark, project):
    """Instrument every PySpark DataFrame.collect invoked by the v2 boundary."""
    from pyspark.sql import DataFrame
    original = DataFrame.collect
    observations = []
    allowed = [
        {"n", "distinct_ids", "invalid_session_id", "invalid_session_date", "invalid_hour",
         "invalid_purchase_label", "invalid_purchase_count", "purchase_label_mismatch"},
        {"period", "cohort", "converted", "sessions"},
        {"session_date", "hour_of_day", "purchase_in_session", "num_purchases", "count"},
    ]
    def checked(frame):
        columns = set(frame.columns)
        require(columns in allowed and "user_session" not in columns, "unexpected_driver_collection")
        result = original(frame)
        require(len(result) <= MAX_GROUPS, "driver_collection_limit")
        observations.append({"columns": sorted(columns), "rows": len(result)})
        return result
    started = perf_counter()
    with patch.object(DataFrame, "collect", checked):
        try:
            result = aggregate(spark, project_root=project, periods=PERIODS)
            return {"status": "returned", "result": result, "driver_collections": observations,
                    "elapsed_seconds": perf_counter() - started}
        except AggregationError as exc:
            return {"status": "refused", "reason": str(exc), "driver_collections": observations,
                    "elapsed_seconds": perf_counter() - started}


def schema():
    from pyspark.sql import types as T
    return T.StructType([
        T.StructField("user_session", T.StringType(), False),
        T.StructField("session_date", T.DateType(), False),
        T.StructField("hour_of_day", T.IntegerType(), False),
        T.StructField("purchase_in_session", T.IntegerType(), False),
        T.StructField("num_purchases", T.LongType(), False),
    ])


def hostile_fixture(spark, n):
    """Deliberately unrealistic: every valid session has a distinct purchase count."""
    from pyspark.sql import functions as F
    i = F.col("id")
    return spark.range(n).select(
        F.concat(F.lit("synthetic-cap-"), i.cast("string")).alias("user_session"),
        F.when(i % 4 < 2, F.lit(date(2027, 1, 1))).otherwise(F.lit(date(2027, 3, 1))).alias("session_date"),
        F.when(i % 2 == 0, 8).otherwise(16).alias("hour_of_day"),
        F.lit(1).alias("purchase_in_session"), (i + 1).alias("num_purchases"),
    )


def experiment():
    require_fresh_local_runtime()
    from pyspark.sql import SparkSession
    started = perf_counter()
    observations = []
    boundaries = []
    with tempfile.TemporaryDirectory(prefix="metric-aggregation-diversity-") as directory:
        root = Path(directory)
        spark = None
        try:
            init_started = perf_counter()
            spark = (SparkSession.builder.master("local[2]").appName("metric-aggregation-diversity")
                     .config("spark.ui.enabled", "false").config("spark.ui.showConsoleProgress", "false")
                     .config("spark.driver.host", "127.0.0.1").config("spark.driver.bindAddress", "127.0.0.1")
                     .config("spark.sql.session.timeZone", "UTC").config("spark.sql.shuffle.partitions", "2")
                     .config("spark.default.parallelism", "2").config("spark.hadoop.fs.defaultFS", "file:///")
                     .config("spark.sql.warehouse.dir", str(root / "warehouse")).getOrCreate())
            require_owned_local_session(spark)
            spark.sparkContext.setLogLevel("ERROR")
            startup = perf_counter() - init_started
            for n in VOLUMES:
                now = perf_counter()
                rows = fixture(n)
                oracle = independent_oracle(rows)
                fixture_seconds = perf_counter() - now
                project = root / str(n)
                target = project / "data/processed/session_features"
                now = perf_counter()
                spark.createDataFrame(rows, schema()).repartition(2).write.mode("error").parquet(str(target))
                writing_seconds = perf_counter() - now
                del rows
                actual = observed_aggregate(spark, project)
                require(actual["status"] == "returned", "unexpected_experiment_refusal")
                check_oracle(oracle, actual["result"], n)
                old_result = None
                if n <= 10_000:
                    now = perf_counter()
                    pack = build_pack(DEFINITION, project_root=project, spark=spark)
                    old_result = {"elapsed_seconds": perf_counter() - now, "pack": pack}
                    check_v1(actual["result"], pack)
                observations.append({
                    "sessions": n, "physical_parquet_bytes": sum(p.stat().st_size for p in target.rglob("*")
                                                                  if p.is_file()),
                    "generator_and_oracle_seconds": fixture_seconds, "parquet_write_seconds": writing_seconds,
                    "oracle": oracle, "oracle_match": True, "v2": actual, "v1": old_result,
                    "v1_numeric_and_digest_parity": True if old_result else None,
                })

            # Calibrate the actual runtime group bound with valid but hostile
            # high-cardinality inputs; no claim that these are real purchases.
            for n in (MAX_GROUPS, MAX_GROUPS + 1):
                project = root / f"cap-{n}"
                target = project / "data/processed/session_features"
                hostile_fixture(spark, n).repartition(2).write.mode("error").parquet(str(target))
                actual = observed_aggregate(spark, project)
                if n == MAX_GROUPS:
                    require(actual["status"] == "returned"
                            and actual["result"]["snapshot"]["group_count"] == MAX_GROUPS
                            and actual["result"]["snapshot"]["row_count"] == n
                            and actual["result"]["comparison"]["delta_pp"] == 0.0,
                            "at_group_cap_failed")
                else:
                    require(actual["status"] == "refused" and actual["reason"] == "group_limit_exceeded"
                            and all("count" not in c["columns"] for c in actual["driver_collections"]),
                            "group_cap_refusal_failed")
                boundaries.append({"synthetic_unique_groups": n, "sessions": n, "observed": actual})
        finally:
            if spark is not None:
                spark.stop()
    sources = [Path(__file__), ROOT / "scripts/run_spark_aggregation_study.py",
               ROOT / "src/clickstream/investigation/spark_aggregation_v2.py",
               ROOT / "src/clickstream/investigation/spark_input.py", ROOT / "src/clickstream/investigation/packs.py",
               ROOT / "src/clickstream/investigation/metrics.py", ROOT / "src/clickstream/investigation/local_runtime.py",
               ROOT / "src/clickstream/investigation/registry.py", ROOT / "requirements.investigation-spark.txt"]
    return {
        "schema_version": 1, "profile": "experimental_spark_aggregation_v2_diversity_extension",
        "status": "passed", "seed": SEED, "periods": PERIODS,
        "source_commit": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, timeout=5).decode().strip(),
        "source_sha256": {str(p.relative_to(ROOT)): hashlib.sha256(p.read_bytes()).hexdigest() for p in sources},
        "environment": {"system": platform.system(), "architecture": platform.machine(),
                        "python": platform.python_version(), "spark": version("pyspark"), "py4j": version("py4j")},
        "bounds": {"max_selected_rows": MAX_SELECTED_ROWS, "max_groups": MAX_GROUPS},
        "spark_startup_seconds": startup, "elapsed_seconds": perf_counter() - started,
        "observations": observations, "group_cap_boundary": boundaries,
        "limitations": [
            "Seeded synthetic day/hour and purchase occurrence skew, not observed customer behavior.",
            "One repetition, shared warm local[2] runtime; no latency guarantee, production capacity, or speedup claim.",
            "Instrumentation covers Python DataFrame.collect inside v2 only; grouped multiplicities (bounded 20k) are collected; existing v1 intentionally collects per-session projection.",
            "Python constructs synthetic fixture rows and independent oracle; never collects raw sessions from Spark in v2.",
            "Hostile group-bound fixture deliberately unrealistically high purchase occurrence counts; validates refusal, not market workload.",
            "Physical scan size is not a decompression/CPU/unselected-row guarantee. No product API or v1 cap changes.",
        ],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--output", required=True, type=Path, help="New private report; no overwrite")
    args = parser.parse_args()
    try:
        require(not args.output.exists() and not args.output.is_symlink(), "output_exists")
        with _quiet_cli():
            report = experiment()
        raw = canonical_bytes(report) + b"\n"
        require(len(raw) <= 1024 * 1024, "report_limit")
        fd = os.open(args.output, os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_WRONLY, 0o600)
        with os.fdopen(fd, "wb") as handle:
            handle.write(raw)
        print(json.dumps({"status": report["status"], "cases": len(report["observations"])}))
        return 0
    except StudyError as exc:
        print(json.dumps({"status": "failed", "error": str(exc)}), file=sys.stderr)
        return 1
    except Exception:
        print('{"status":"failed","error":"diversity_study_refused"}', file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
