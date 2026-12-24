"""Experimental aggregation parity and refusal tests; live Spark explicitly opt-in."""
from __future__ import annotations

from collections import Counter
from datetime import date
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from clickstream.investigation.packs import _projection_digest
from clickstream.investigation.spark_aggregation_v2 import (
    AggregationError, aggregate, bounded_metadata, calculate, projection_fingerprints,
)

PERIODS = {"before": ["2027-01-04", "2027-01-04"], "after": ["2027-01-11", "2027-01-11"]}
DAY0, DAY1 = date(2027, 1, 4), date(2027, 1, 11)


def population(n):
    assert n in (400, 10_000, 25_000, 100_000)
    return {
        "before": {"am": (3 * n // 100, 3 * n // 10), "pm": (n // 100, n // 5)},
        "after": {"am": (n // 100, n // 5), "pm": (3 * n // 200, 3 * n // 10)},
    }


class PureAggregationTests(unittest.TestCase):
    def test_exact_v1_projection_bytes_and_order(self):
        groups = [("2027-01-04", 8, 1, 2, 1024), ("2027-01-04", 8, 0, 0, 20),
                  ("2027-01-11", 16, 1, 1, 1)]
        rows = [{"session_date": d, "hour_of_day": h, "purchase_in_session": label,
                 "num_purchases": purchases} for d, h, label, purchases, n in groups for _ in range(n)]
        actual = projection_fingerprints(groups)
        self.assertEqual(actual["v1_projection_encoding_sha256"], _projection_digest(rows))
        self.assertEqual(actual, projection_fingerprints(list(reversed(groups))))
        self.assertNotEqual(actual["grouped_projection_v2_sha256"], actual["v1_projection_encoding_sha256"])

    def test_group_refusals(self):
        good = ("2027-01-04", 8, 0, 0, 20)
        for groups in ([good, good], [(good[:4] + (100_001,))],
                       [("2027-02-30", 8, 0, 0, 1)], [("2027-01-04", 8, 0, 1, 1)]):
            with self.subTest(groups=groups), self.assertRaises(AggregationError):
                projection_fingerprints(groups)

    def test_closed_form_oracle_and_insufficient(self):
        for size in (400, 10_000, 25_000, 100_000):
            comparison = calculate(population(size))
            self.assertEqual(comparison["before"]["numerator"], size * 4 // 100)
            self.assertEqual(comparison["after"]["numerator"], size * 5 // 200)
            self.assertEqual((comparison["delta_pp"], comparison["within_pp"], comparison["mix_pp"]),
                             (-3.0, -2.5, -0.5))
        counts = population(400)
        counts["after"]["am"] = (0, 0)
        self.assertEqual(calculate(counts), {"status": "abstained", "reason": "insufficient_sessions"})

    def test_metadata_size_file_and_symlink_caps(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            data = root / "data/processed/session_features"
            data.mkdir(parents=True)
            (data / "one.parquet").write_bytes(b"012345")
            (data / "two.parquet").write_bytes(b"012345")
            self.assertTrue(bounded_metadata(root, max_files=2, max_scan_bytes=12))
            with self.assertRaisesRegex(AggregationError, "scan_file_limit"):
                bounded_metadata(root, max_files=1, max_scan_bytes=12)
            with self.assertRaisesRegex(AggregationError, "scan_byte_limit"):
                bounded_metadata(root, max_files=2, max_scan_bytes=11)
            (data / "link").symlink_to(data / "one.parquet")
            with self.assertRaisesRegex(AggregationError, "source_snapshot_refused"):
                bounded_metadata(root, max_files=10, max_scan_bytes=100)


@unittest.skipUnless(os.environ.get("METRIC_EVIDENCE_RUN_AGGREGATION_SPARK") == "1",
                     "explicit standalone Spark study opt-in")
class SparkAggregationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from clickstream.investigation.local_runtime import require_fresh_local_runtime
        require_fresh_local_runtime()
        from pyspark.sql import SparkSession
        cls.scratch = tempfile.TemporaryDirectory()
        cls.spark = (SparkSession.builder.master("local[2]").appName("spark-aggregation-study-test")
                     .config("spark.ui.enabled", "false").config("spark.ui.showConsoleProgress", "false")
                     .config("spark.driver.host", "127.0.0.1").config("spark.driver.bindAddress", "127.0.0.1")
                     .config("spark.sql.session.timeZone", "UTC").config("spark.sql.shuffle.partitions", "2")
                     .config("spark.default.parallelism", "2").config("spark.hadoop.fs.defaultFS", "file:///")
                     .config("spark.sql.warehouse.dir", str(Path(cls.scratch.name) / "warehouse"))
                     .getOrCreate())
        cls.spark.sparkContext.setLogLevel("ERROR")

    @classmethod
    def tearDownClass(cls):
        cls.spark.stop()
        cls.scratch.cleanup()

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=self.scratch.name)
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.target = self.root / "data/processed/session_features"

    def write(self, size, *, edit=None, partitions=1, reverse=False):
        from pyspark.sql import functions as F
        # JVM range-based generator; no Python array of 100k sessions.
        frame = self.spark.range(size).withColumnRenamed("id", "i")
        group = (F.when(F.col("i") < size * 3 // 10, 0)
                 .when(F.col("i") < size // 2, 1)
                 .when(F.col("i") < size * 7 // 10, 2).otherwise(3))
        frame = frame.withColumn("g", group)
        group_start = (F.when(F.col("g") == 0, 0).when(F.col("g") == 1, size * 3 // 10)
                       .when(F.col("g") == 2, size // 2).otherwise(size * 7 // 10))
        label = (F.when(F.col("g") == 0, F.col("i") - group_start < size * 3 // 100)
                 .when(F.col("g") == 1, F.col("i") - group_start < size // 100)
                 .when(F.col("g") == 2, F.col("i") - group_start < size // 100)
                 .otherwise(F.col("i") - group_start < size * 3 // 200)).cast("int")
        result = frame.select(
            F.concat(F.lit("test-session-"), F.col("i").cast("string")).alias("user_session"),
            F.when(F.col("g") < 2, F.lit(DAY0)).otherwise(F.lit(DAY1)).alias("session_date"),
            F.when(F.col("g").isin(0, 2), 8).otherwise(16).alias("hour_of_day"),
            label.alias("purchase_in_session"), label.cast("long").alias("num_purchases"),
        )
        if edit is not None:
            result = edit(result)
        if reverse:
            result = result.orderBy(F.desc("user_session"))
        result.repartition(partitions).write.mode("overwrite").parquet(str(self.target))

    def test_parity_v1_and_large_independent_counts(self):
        from clickstream.investigation.packs import build_pack
        definition = {"id": "test", "metric": "session_conversion_daypart_v1",
                      "source": "local_session_features", "periods": PERIODS}
        for size in (400, 10_000, 25_000, 100_000):
            self.write(size, partitions=2)
            result = aggregate(self.spark, project_root=self.root, periods=PERIODS)
            self.assertEqual(result["snapshot"]["row_count"], size)
            self.assertEqual(result["comparison"], calculate(population(size)))
            if size <= 10_000:
                old = build_pack(definition, project_root=self.root, spark=self.spark)
                self.assertEqual(result["snapshot"]["v1_projection_encoding_sha256"],
                                 old["snapshot"]["selected_input_sha256"])
                expected = old["result"]["evidence"][1]
                for field in ("delta_pp", "within_pp", "mix_pp"):
                    self.assertAlmostEqual(result["comparison"][field], expected[field])

    def test_reorder_repartition_and_mutation(self):
        self.write(400)
        initial = aggregate(self.spark, project_root=self.root, periods=PERIODS)
        self.write(400, partitions=3, reverse=True)
        repeated = aggregate(self.spark, project_root=self.root, periods=PERIODS)
        self.assertEqual(initial, repeated)
        from pyspark.sql import functions as F
        def change(frame):
            target = F.col("user_session") == "test-session-399"
            return (frame.withColumn("purchase_in_session", F.when(target, 1).otherwise(F.col("purchase_in_session")))
                    .withColumn("num_purchases", F.when(target, F.lit(1).cast("long")).otherwise(F.col("num_purchases"))))
        self.write(400, edit=change)
        mutated = aggregate(self.spark, project_root=self.root, periods=PERIODS)
        self.assertNotEqual(initial["snapshot"]["grouped_projection_v2_sha256"],
                            mutated["snapshot"]["grouped_projection_v2_sha256"])
        self.assertNotEqual(initial["snapshot"]["v1_projection_encoding_sha256"],
                            mutated["snapshot"]["v1_projection_encoding_sha256"])
        self.assertEqual(mutated["comparison"]["after"]["numerator"],
                         initial["comparison"]["after"]["numerator"] + 1)

    def test_malformed_and_caps(self):
        from pyspark.sql import functions as F
        def edit_column(name, expression):
            return lambda frame: frame.withColumn(name, F.when(F.col("user_session") == "test-session-399",
                                                               expression).otherwise(F.col(name)))
        defects = {
            "duplicate_session": edit_column("user_session", F.lit("test-session-0")),
            "invalid_session_id": edit_column("user_session", F.lit(" ")),
            "invalid_session_date": edit_column("session_date", F.lit(None).cast("date")),
            "invalid_hour": edit_column("hour_of_day", F.lit(24)),
            "invalid_purchase_label": edit_column("purchase_in_session", F.lit(2)),
            "invalid_purchase_count": edit_column("num_purchases", F.lit(-1)),
            "purchase_label_mismatch": edit_column("purchase_in_session", F.lit(1)),
        }
        for reason, edit in defects.items():
            with self.subTest(reason=reason):
                self.write(400, edit=edit)
                with self.assertRaisesRegex(AggregationError, "^" + reason + "$"):
                    aggregate(self.spark, project_root=self.root, periods=PERIODS)
        # Type-invalid and missing fields refuse at schema boundary.
        for edit in (lambda frame: frame.drop("num_purchases"),
                     lambda frame: frame.withColumn("hour_of_day", F.col("hour_of_day").cast("string"))):
            self.write(400, edit=edit)
            with self.assertRaisesRegex(AggregationError, "session_features_schema_invalid"):
                aggregate(self.spark, project_root=self.root, periods=PERIODS)
        self.write(400)
        for code, kwargs in (("row_limit_exceeded", {"max_rows": 399}),
                             ("group_limit_exceeded", {"max_groups": 1}),
                             ("scan_byte_limit", {"max_scan_bytes": 1})):
            with self.subTest(code=code), self.assertRaisesRegex(AggregationError, code):
                aggregate(self.spark, project_root=self.root, periods=PERIODS, **kwargs)
        # One over the actual fixed 100k bound, not only a lowered test limit.
        def one_extra(frame):
            extra = frame.limit(1).withColumn("user_session", F.lit("test-extra-session"))
            return frame.unionByName(extra)
        self.write(100_000, edit=one_extra, partitions=2)
        with self.assertRaisesRegex(AggregationError, "row_limit_exceeded"):
            aggregate(self.spark, project_root=self.root, periods=PERIODS)

    def test_driver_collection_never_contains_session_id(self):
        from pyspark.sql import DataFrame
        original = DataFrame.collect
        collections = []
        def observed(frame):
            columns = set(frame.columns)
            self.assertNotIn("user_session", columns)
            records = original(frame)
            self.assertTrue("count" in columns or "sessions" in columns or "distinct_ids" in columns)
            self.assertLessEqual(len(records), 20_000)
            collections.append((columns, len(records)))
            return records
        self.write(400)
        with patch.object(DataFrame, "collect", observed):
            result = aggregate(self.spark, project_root=self.root, periods=PERIODS)
        self.assertEqual(result["snapshot"]["row_count"], 400)
        self.assertTrue(collections)

    def test_unselected_valid_date_ignored_but_null_date_refused(self):
        from pyspark.sql import functions as F
        def append_outside(frame, null_date=False):
            extra = (frame.limit(1).withColumn("user_session", F.lit("test-outside"))
                     .withColumn("session_date", F.lit(None if null_date else date(2027, 3, 1)).cast("date")))
            return frame.unionByName(extra)
        self.write(400, edit=append_outside)
        result = aggregate(self.spark, project_root=self.root, periods=PERIODS)
        self.assertEqual(result["snapshot"]["row_count"], 400)
        self.write(400, edit=lambda frame: append_outside(frame, True))
        with self.assertRaisesRegex(AggregationError, "invalid_session_date"):
            aggregate(self.spark, project_root=self.root, periods=PERIODS)

    def test_abstention_no_selected_and_metadata_mutation(self):
        self.write(400)
        missing_after = {"before": PERIODS["before"], "after": ["2027-02-01", "2027-02-01"]}
        result = aggregate(self.spark, project_root=self.root, periods=missing_after)
        self.assertEqual(result["comparison"], {"status": "abstained", "reason": "insufficient_sessions"})
        with self.assertRaisesRegex(AggregationError, "no_selected_sessions"):
            aggregate(self.spark, project_root=self.root,
                      periods={"before": ["2027-02-01", "2027-02-01"], "after": ["2027-02-02", "2027-02-02"]})
        from clickstream.investigation import spark_aggregation_v2 as experiment
        actual = experiment.bounded_metadata
        calls = Counter()
        def mutation(*args, **kwargs):
            calls["count"] += 1
            if calls["count"] == 2:
                (self.target / "_mutation").write_text("changed")
            return actual(*args, **kwargs)
        with patch.object(experiment, "bounded_metadata", side_effect=mutation):
            with self.assertRaisesRegex(AggregationError, "source_snapshot_changed"):
                aggregate(self.spark, project_root=self.root, periods=PERIODS)


if __name__ == "__main__":
    unittest.main()


def test_release_frames_attempts_both_even_when_first_fails():
    from unittest.mock import Mock
    from clickstream.investigation.spark_aggregation_v2 import _release_frames, AggregationError
    first, second = Mock(), Mock()
    first.unpersist.side_effect = RuntimeError("synthetic failure")
    try:
        _release_frames(first, second)
    except AggregationError as exc:
        assert str(exc) == "session_features_cleanup_failed"
    else:
        raise AssertionError("cleanup failure must refuse result")
    first.unpersist.assert_called_once_with(blocking=True)
    second.unpersist.assert_called_once_with(blocking=True)
