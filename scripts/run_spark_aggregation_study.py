#!/usr/bin/env python3
"""Standalone opt-in Spark aggregation equivalence study, not a product feature."""
from __future__ import annotations

import argparse
from datetime import date
import hashlib
from importlib.metadata import version
import json
import math
import os
from pathlib import Path
import platform
import subprocess
import sys
import tempfile
from time import perf_counter

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "scripts"))

from clickstream.investigation.local_runtime import (  # noqa: E402
    require_fresh_local_runtime, require_owned_local_session,
)
from clickstream.investigation.packs import build_pack  # noqa: E402
from clickstream.investigation.registry import canonical_bytes  # noqa: E402
from clickstream.investigation.spark_aggregation_v2 import (  # noqa: E402
    MAX_FILES, MAX_GROUPS, MAX_SCAN_BYTES, MAX_SELECTED_ROWS, aggregate,
)
from investigation_pack import _quiet_cli  # noqa: E402

VOLUMES = (400, 10_000, 25_000, 100_000)
PERIODS = {"before": ["2027-01-04", "2027-01-04"], "after": ["2027-01-11", "2027-01-11"]}
DEFINITION = {"id": "spark-study", "metric": "session_conversion_daypart_v1",
              "source": "local_session_features", "periods": PERIODS}


class StudyError(RuntimeError):
    """Fixed diagnostic only."""


def require(condition, reason):
    if not condition:
        raise StudyError(reason)


def expected_counts(n):
    require(type(n) is int and n in VOLUMES, "invalid_size")
    # Explicit, closed-form cohort count table; no production calculation.
    return {"before": {"am": (3 * n // 100, 3 * n // 10), "pm": (n // 100, n // 5)},
            "after": {"am": (n // 100, n // 5), "pm": (3 * n // 200, 3 * n // 10)}}


def fixture_frame(spark, n):
    """JVM range generator, fixed complete synthetic session feature rows."""
    require(type(n) is int and n in VOLUMES, "invalid_size")
    from pyspark.sql import functions as F
    i = F.col("id")
    group = (F.when(i < n * 3 // 10, 0).when(i < n // 2, 1)
             .when(i < n * 7 // 10, 2).otherwise(3))
    frame = spark.range(n).withColumn("g", group)
    g = F.col("g")
    start = F.when(g == 0, 0).when(g == 1, n * 3 // 10).when(g == 2, n // 2).otherwise(n * 7 // 10)
    threshold = (F.when(g == 0, n * 3 // 100).when(g == 1, n // 100)
                 .when(g == 2, n // 100).otherwise(n * 3 // 200))
    label = (i - start < threshold).cast("int")
    return frame.select(F.concat(F.lit("synthetic-study-"), i.cast("string")).alias("user_session"),
                        F.when(g < 2, F.lit(date(2027, 1, 4))).otherwise(F.lit(date(2027, 1, 11))).alias("session_date"),
                        F.when(g.isin(0, 2), 8).otherwise(16).alias("hour_of_day"),
                        label.alias("purchase_in_session"), label.cast("long").alias("num_purchases"))


def check_oracle(result, n):
    expected = expected_counts(n)
    comparison = result["comparison"]
    require(result["snapshot"]["row_count"] == n and result["quality"]["valid"]
            and comparison["status"] == "verified", "oracle_status_mismatch")
    for p in ("before", "after"):
        numerator, denominator = map(sum, zip(*expected[p].values(), strict=True))
        require(comparison[p]["numerator"] == numerator and comparison[p]["denominator"] == denominator
                and math.isclose(comparison[p]["rate"], numerator / denominator, abs_tol=1e-8, rel_tol=0),
                "oracle_summary_mismatch")
    for i, cohort in enumerate(("am", "pm")):
        row = comparison["cohorts"][i]
        require(row["cohort"] == cohort, "oracle_cohort_mismatch")
        for p in ("before", "after"):
            numerator, denominator = expected[p][cohort]
            require(row[p]["numerator"] == numerator and row[p]["denominator"] == denominator,
                    "oracle_cohort_mismatch")
        values = (-5.0, -2.5, -1.5) if cohort == "am" else (0.0, 0.0, 1.0)
        require(all(math.isclose(row[k], v, abs_tol=1e-8, rel_tol=0)
                    for k, v in zip(("delta_pp", "within_pp", "mix_pp"), values, strict=True)),
                "oracle_cohort_decomposition_mismatch")
    require(all(math.isclose(comparison[k], v, abs_tol=1e-8, rel_tol=0)
                for k, v in zip(("delta_pp", "within_pp", "mix_pp"), (-3.0, -2.5, -0.5), strict=True)),
            "oracle_decomposition_mismatch")


def check_v1(new, old):
    require(old["result"]["status"] == new["comparison"]["status"]
            and old["snapshot"]["row_count"] == new["snapshot"]["row_count"]
            and old["snapshot"]["selected_input_sha256"] == new["snapshot"]["v1_projection_encoding_sha256"],
            "v1_projection_mismatch")
    # Compare every numeric/cohort claim, ignoring v1 case-bound evidence IDs.
    def compare_tree(gold, observed):
        if isinstance(gold, dict):
            for key, value in gold.items():
                compare_tree(value, observed[key])
        elif isinstance(gold, list):
            require(len(gold) == len(observed), "v1_numeric_mismatch")
            for value, actual in zip(gold, observed, strict=True):
                compare_tree(value, actual)
        elif type(gold) is float:
            require(math.isclose(gold, observed, abs_tol=1e-8, rel_tol=0), "v1_numeric_mismatch")
        else:
            require(gold == observed, "v1_numeric_mismatch")
    compare_tree(new["comparison"], old["result"]["evidence"][1])


def experiment():
    require_fresh_local_runtime()
    from pyspark.sql import SparkSession
    started = perf_counter()
    observations = []
    with tempfile.TemporaryDirectory(prefix="metric-aggregation-study-") as directory:
        root = Path(directory)
        spark = None
        try:
            init_started = perf_counter()
            spark = (SparkSession.builder.master("local[2]").appName("metric-aggregation-experiment")
                     .config("spark.ui.enabled", "false").config("spark.ui.showConsoleProgress", "false")
                     .config("spark.driver.host", "127.0.0.1").config("spark.driver.bindAddress", "127.0.0.1")
                     .config("spark.sql.session.timeZone", "UTC").config("spark.sql.shuffle.partitions", "2")
                     .config("spark.default.parallelism", "2").config("spark.hadoop.fs.defaultFS", "file:///")
                     .config("spark.sql.warehouse.dir", str(root / "warehouse")).getOrCreate())
            require_owned_local_session(spark)
            spark.sparkContext.setLogLevel("ERROR")
            startup = perf_counter() - init_started
            for index, n in enumerate(VOLUMES):
                project = root / str(n)
                target = project / "data/processed/session_features"
                now = perf_counter()
                fixture_frame(spark, n).repartition(2).write.mode("error").parquet(str(target))
                generation = perf_counter() - now
                methods = (("v1", "v2") if index == 0 else ("v2", "v1")) if n <= 10_000 else ("v2",)
                measured = {}
                for method in methods:
                    now = perf_counter()
                    value = (build_pack(DEFINITION, project_root=project, spark=spark) if method == "v1"
                             else aggregate(spark, project_root=project, periods=PERIODS))
                    measured[method] = {"elapsed_seconds": perf_counter() - now, "result": value}
                new = measured["v2"]["result"]
                check_oracle(new, n)
                if "v1" in measured:
                    check_v1(new, measured["v1"]["result"])
                observations.append({
                    "sessions": n, "parquet_bytes": sum(p.stat().st_size for p in target.rglob("*")
                                                         if p.is_file()),
                    "generation_seconds": generation, "method_order": list(methods),
                    "independent_oracle": expected_counts(n), "oracle_match": True,
                    "v1_projection_and_numeric_parity": True if "v1" in measured else None,
                    "methods": measured,
                })
        finally:
            if spark is not None:
                spark.stop()
    sources = [Path(__file__), ROOT / "src/clickstream/investigation/spark_aggregation_v2.py",
               ROOT / "src/clickstream/investigation/spark_input.py",
               ROOT / "src/clickstream/investigation/packs.py",
               ROOT / "src/clickstream/investigation/metrics.py",
               ROOT / "src/clickstream/investigation/local_runtime.py",
               ROOT / "src/clickstream/investigation/registry.py",
               ROOT / "tests/test_spark_aggregation_v2.py",
               ROOT / "requirements.investigation-spark.txt"]
    return {
        "schema_version": 1, "profile": "experimental_spark_aggregation_v2", "status": "passed",
        "environment": {"system": platform.system(), "architecture": platform.machine(),
                        "python": platform.python_version(), "spark": version("pyspark"),
                        "py4j": version("py4j")},
        "source_commit": subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=ROOT, timeout=5
        ).decode("ascii").strip(),
        "bounds": {"selected_rows": MAX_SELECTED_ROWS, "groups": MAX_GROUPS,
                   "files": MAX_FILES, "physical_scan_bytes": MAX_SCAN_BYTES},
        "source_sha256": {str(p.relative_to(ROOT)): hashlib.sha256(p.read_bytes()).hexdigest() for p in sources},
        "spark_startup_seconds": startup, "elapsed_seconds": perf_counter() - started,
        "observations": observations,
        "limitations": [
            "One repetition, shared warm local[2] Spark session; order alternates at supported v1 sizes.",
            "Only synthetic low-cardinality grouped projections. On-disk scan bytes do not cap decompression, CPU or unselected rows.",
            "No peak memory, throughput, production capacity, or latency claim.",
            "Same analytical projection encoding verified against v1 at 400 and 10000 rows; no identical pack ID/hash claim.",
            "Experimental only; no production API, MCP tool, or changed v1 limit.",
        ],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--output", required=True, type=Path, help="New private report, no overwrite")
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
    except Exception:
        print('{"status":"failed","error":"aggregation_study_refused"}', file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
