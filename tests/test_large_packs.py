"""Experimental schema-v2 operator pack verification and local Spark parity."""
from __future__ import annotations

from copy import deepcopy
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from clickstream.investigation import large_packs as lp
from clickstream.investigation.packs import build_pack
from clickstream.investigation.registry import canonical_bytes, canonical_sha256
from clickstream.investigation.spark_aggregation_v2 import calculate, projection_fingerprints

PERIODS = {"before": ["2027-01-04", "2027-01-04"], "after": ["2027-01-11", "2027-01-11"]}
DEFINITION = {"id": "test-large", "metric": "session_conversion_daypart_v1",
              "source": "local_session_features", "periods": PERIODS}


def computed(*, insufficient=False):
    counts = {"before": {"am": (10, 30), "pm": (8, 30)},
              "after": {"am": (5, 20), "pm": (6, 40)}}
    if insufficient:
        counts["after"]["am"] = (2, 5)
    groups = []
    for period, cohorts in counts.items():
        day = PERIODS[period][0]
        for cohort, (n, d) in cohorts.items():
            hour = 8 if cohort == "am" else 16
            for label, amount in ((0, d - n), (1, n)):
                if amount:
                    groups.append((day, hour, label, label, amount))
    return {"profile": lp.PROFILE, "metric": DEFINITION["metric"], "periods": PERIODS,
            "snapshot": projection_fingerprints(groups),
            "quality": {"valid": True, "cohort_counts": {p: {c: v[1] for c, v in cells.items()}
                                                        for p, cells in counts.items()}},
            "comparison": calculate(counts)}


def bind_and_rehash(pack, *, claims=True):
    """Simulate a malicious but self-consistently rehashed artifact."""
    for index, kind in enumerate(("quality", "comparison")):
        old = pack["result"]["evidence"][index]
        body = {key: value for key, value in old.items() if key != "evidence_id"}
        pack["result"]["evidence"][index] = lp._bind(kind, pack["definition_sha256"], pack["snapshot"], body)
    if claims:
        pack["result"]["claims"] = lp._claims(*pack["result"]["evidence"])
    pack["pack_sha256"] = canonical_sha256({k: v for k, v in pack.items() if k != "pack_sha256"})
    return pack


class LargePackTests(unittest.TestCase):
    def setUp(self):
        self.pack = lp._assemble(DEFINITION, computed())

    def test_strict_valid_pack_and_own_profile(self):
        pack = self.pack
        self.assertEqual(pack["schema_version"], 2)
        self.assertEqual(pack["profile"], lp.PROFILE)
        self.assertEqual(len(pack["result"]["claims"]), 13)
        self.assertLess(len(canonical_bytes(pack)), lp.MAX_PACK_BYTES)
        with patch.object(lp, "aggregate", side_effect=AssertionError("not offline")), patch(
            "clickstream.investigation.spark_aggregation_v2.calculate", side_effect=AssertionError("not offline")
        ):
            self.assertTrue(lp.verify_large_pack(pack)["valid"])
            self.assertTrue(lp.verify_large_pack(pack, expected_pack_sha256=pack["pack_sha256"])["valid"])
        with self.assertRaisesRegex(lp.LargePackError, "expected_digest_mismatch"):
            lp.verify_large_pack(pack, expected_pack_sha256="0" * 64)

    def test_valid_abstention_no_numbers(self):
        pack = lp._assemble(DEFINITION, computed(insufficient=True))
        self.assertEqual(pack["result"]["status"], "abstained")
        self.assertEqual(pack["result"]["reason"], "insufficient_sessions")
        self.assertEqual(set(pack["result"]["evidence"][1]), {"evidence_id", "kind", "status", "reason"})
        self.assertEqual(len(pack["result"]["claims"]), 2)
        self.assertTrue(lp.verify_large_pack(pack)["valid"])
        # A rehashed blanket refusal must still have insufficient cohort counts.
        false = deepcopy(self.pack)
        false["result"]["status"], false["result"]["reason"] = "abstained", "insufficient_sessions"
        false["result"]["evidence"][1] = {
            "kind": "comparison", "status": "abstained", "reason": "insufficient_sessions",
        }
        bind_and_rehash(false)
        with self.assertRaises(lp.LargePackError):
            lp.verify_large_pack(false)

    def test_rehashed_arithmetic_tampering_refused(self):
        mutations = (
            lambda p: p["result"]["evidence"][1]["before"].__setitem__("numerator", 2),
            lambda p: p["result"]["evidence"][1]["after"].__setitem__("denominator", 999),
            lambda p: p["result"]["evidence"][1]["after"].__setitem__("rate", 0.0001),
            lambda p: p["result"]["evidence"][1]["cohorts"][0]["before"].__setitem__("numerator", 11),
            lambda p: p["result"]["evidence"][1]["cohorts"][0].__setitem__("delta_pp", 0.0),
            lambda p: p["result"]["evidence"][1].__setitem__("within_pp", 0.0),
            lambda p: p["result"]["evidence"][1].__setitem__("mix_pp", 0.0),
        )
        for mutate in mutations:
            with self.subTest(mutate=mutate):
                attack = deepcopy(self.pack)
                mutate(attack)
                bind_and_rehash(attack)
                with self.assertRaisesRegex(lp.LargePackError, "arithmetic_mismatch"):
                    lp.verify_large_pack(attack)
        attack = deepcopy(self.pack)
        comparison = attack["result"]["evidence"][1]
        comparison["within_pp"] += 1
        comparison["mix_pp"] -= 1
        bind_and_rehash(attack)
        with self.assertRaisesRegex(lp.LargePackError, "arithmetic_mismatch"):
            lp.verify_large_pack(attack)

    def test_claim_cohort_and_code_contract_tampering(self):
        for mutate in (
            lambda p: p["result"]["evidence"][1]["cohorts"].reverse(),
            lambda p: p["result"]["evidence"][1].__setitem__("status", "error"),
            lambda p: p["calculation"]["source_hashes"].__setitem__("metrics.py", "0" * 64),
            lambda p: p["calculation"].__setitem__("version", 1),
            lambda p: p.__setitem__("schema_version", 1),
        ):
            attack = deepcopy(self.pack)
            mutate(attack)
            bind_and_rehash(attack)
            with self.assertRaises(lp.LargePackError):
                lp.verify_large_pack(attack)
        attack = deepcopy(self.pack)
        attack["result"]["claims"].reverse()
        attack["pack_sha256"] = canonical_sha256({k: v for k, v in attack.items() if k != "pack_sha256"})
        with self.assertRaisesRegex(lp.LargePackError, "claim_mismatch"):
            lp.verify_large_pack(attack)

    def test_bounds_and_types(self):
        for field, value in (("row_count", 100_001), ("group_count", 20_001),
                             ("group_count", 0), ("group_count", 200), ("row_count", True)):
            attack = deepcopy(self.pack)
            attack["snapshot"][field] = value
            bind_and_rehash(attack)
            with self.subTest(field=field, value=value), self.assertRaises(lp.LargePackError):
                lp.verify_large_pack(attack)
        attack = deepcopy(self.pack)
        attack["snapshot"]["bounds"]["max_selected_rows"] = 100_001
        bind_and_rehash(attack)
        with self.assertRaisesRegex(lp.LargePackError, "unsupported_bounds"):
            lp.verify_large_pack(attack)
        attack = deepcopy(self.pack)
        attack["result"]["evidence"][0]["cohort_counts"]["before"]["am"] += 1
        bind_and_rehash(attack)
        with self.assertRaisesRegex(lp.LargePackError, "row_count_mismatch"):
            lp.verify_large_pack(attack)

    def test_rehashed_impossible_group_count_refused(self):
        # Four populated mixed-label cells require at least eight groups.
        for impossible in (1, 7):
            attack = deepcopy(self.pack)
            attack["snapshot"]["group_count"] = impossible
            bind_and_rehash(attack)
            with self.subTest(impossible=impossible), self.assertRaisesRegex(lp.LargePackError, "group_count_mismatch"):
                lp.verify_large_pack(attack)
        # Withheld packs reveal no converted counts, but each nonempty cell
        # necessarily has at least one group.
        withheld = lp._assemble(DEFINITION, computed(insufficient=True))
        withheld["snapshot"]["group_count"] = 3
        bind_and_rehash(withheld)
        with self.assertRaisesRegex(lp.LargePackError, "group_count_mismatch"):
            lp.verify_large_pack(withheld)

    def test_definition_privacy_and_wrong_profile_rejected(self):
        private = {**DEFINITION, "title": "Private operator name"}
        with patch.object(lp, "aggregate", return_value=computed()) as runner:
            pack = lp.build_large_pack(private, project_root=Path("/private/company/secret"), spark=object())
            self.assertEqual(pack["definition"], DEFINITION)
            self.assertNotIn(b"Private operator name", canonical_bytes(pack))
            self.assertNotIn(b"/private/company/secret", canonical_bytes(pack))
            runner.assert_called_once()
        with patch.object(lp, "aggregate", side_effect=AssertionError("not allowed")):
            with self.assertRaisesRegex(lp.LargePackError, "local_definition_required"):
                lp.build_large_pack({"id": "fixture", "metric": DEFINITION["metric"],
                                     "source": "synthetic", "fixture_id": "v2-01"},
                                    project_root=Path("/private/secret"), spark=object())
            with self.assertRaisesRegex(lp.LargePackError, "definition_mismatch"):
                lp.verify_large_source(self.pack, {**DEFINITION, "id": "different"}, Path("."), None)
        for key in ("raw_rows", "user_session", "path"):
            attack = deepcopy(self.pack)
            attack["result"]["evidence"][1][key] = "/private/secret"
            bind_and_rehash(attack)
            with self.assertRaises(lp.LargePackError) as error:
                lp.verify_large_pack(attack)
            self.assertNotIn("secret", str(error.exception))

    def test_pack_size_and_nonfinite(self):
        attack = deepcopy(self.pack)
        attack["result"]["question"] = "x" * lp.MAX_PACK_BYTES
        attack["pack_sha256"] = canonical_sha256({k: v for k, v in attack.items() if k != "pack_sha256"})
        with self.assertRaisesRegex(lp.LargePackError, "pack_too_large"):
            lp.verify_large_pack(attack)
        attack = deepcopy(self.pack)
        attack["result"]["evidence"][1]["delta_pp"] = float("nan")
        with self.assertRaises(lp.LargePackError):
            lp.verify_large_pack(attack)


class LargePackSparkTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import os
        if os.environ.get("METRIC_EVIDENCE_RUN_LARGE_PACK_SPARK") != "1":
            raise unittest.SkipTest("explicit local Spark integration opt-in")
        from clickstream.investigation.local_runtime import require_fresh_local_runtime
        require_fresh_local_runtime()
        from pyspark.sql import SparkSession
        cls.temp = tempfile.TemporaryDirectory()
        cls.spark = (SparkSession.builder.master("local[2]").appName("large-pack-test")
                     .config("spark.ui.enabled", "false").config("spark.ui.showConsoleProgress", "false")
                     .config("spark.driver.host", "127.0.0.1").config("spark.driver.bindAddress", "127.0.0.1")
                     .config("spark.sql.session.timeZone", "UTC").config("spark.sql.shuffle.partitions", "2")
                     .config("spark.default.parallelism", "2").config("spark.hadoop.fs.defaultFS", "file:///")
                     .config("spark.sql.warehouse.dir", str(Path(cls.temp.name) / "warehouse")).getOrCreate())
        cls.spark.sparkContext.setLogLevel("ERROR")

    @classmethod
    def tearDownClass(cls):
        cls.spark.stop()
        cls.temp.cleanup()

    def setUp(self):
        self.project = tempfile.TemporaryDirectory(dir=self.temp.name)
        self.addCleanup(self.project.cleanup)
        self.root = Path(self.project.name)
        self.target = self.root / "data/processed/session_features"

    def write(self, n, *, mutate=False):
        # Use fixed JVM-only synthetic fixture from the measured study.
        import sys
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
        from run_spark_aggregation_study import fixture_frame
        frame = fixture_frame(self.spark, n)
        if mutate:
            from pyspark.sql import functions as F
            last = F.col("user_session") == f"synthetic-study-{n - 1}"
            frame = (frame.withColumn("purchase_in_session", F.when(last, 1).otherwise(F.col("purchase_in_session")))
                     .withColumn("num_purchases", F.when(last, F.lit(1).cast("long")).otherwise(F.col("num_purchases"))))
        frame.repartition(2).write.mode("overwrite").parquet(str(self.target))

    def test_v1_10k_parity_and_schema_separation(self):
        self.write(10_000)
        v1 = build_pack(DEFINITION, project_root=self.root, spark=self.spark)
        large = lp.build_large_pack(DEFINITION, project_root=self.root, spark=self.spark)
        self.assertEqual(v1["snapshot"]["selected_input_sha256"], large["snapshot"]["selected_input_sha256"])
        self.assertNotEqual(v1["pack_sha256"], large["pack_sha256"])
        old = {c["field"]: c["value"] for c in v1["result"]["claims"]}
        new = {c["field"]: c["value"] for c in large["result"]["claims"]}
        self.assertEqual(set(old), set(new))
        for field in old:
            if type(old[field]) is float:
                self.assertAlmostEqual(old[field], new[field])
            else:
                self.assertEqual(old[field], new[field])
        self.assertTrue(lp.verify_large_pack(large)["valid"])
        with self.assertRaises(lp.LargePackError):
            lp.verify_large_pack(v1)

    def test_25k_source_recheck_and_mutation(self):
        self.write(25_000)
        pack = lp.build_large_pack(DEFINITION, project_root=self.root, spark=self.spark)
        self.assertEqual(pack["snapshot"]["row_count"], 25_000)
        self.assertTrue(lp.verify_large_source(pack, DEFINITION, self.root, self.spark)["valid"])
        self.assertNotIn(b"synthetic-study-", canonical_bytes(pack))
        self.assertNotIn(str(self.root).encode(), canonical_bytes(pack))
        self.write(25_000, mutate=True)
        changed = lp.build_large_pack(DEFINITION, project_root=self.root, spark=self.spark)
        self.assertNotEqual(pack["snapshot"]["selected_input_sha256"], changed["snapshot"]["selected_input_sha256"])
        self.assertTrue(lp.verify_large_pack(pack)["valid"])
        with self.assertRaisesRegex(lp.LargePackError, "source_mismatch"):
            lp.verify_large_source(pack, DEFINITION, self.root, self.spark)

    def test_abstention_real_source(self):
        self.write(10_000)
        definition = {**DEFINITION, "periods": {"before": PERIODS["before"],
                                               "after": ["2027-02-01", "2027-02-01"]}}
        pack = lp.build_large_pack(definition, project_root=self.root, spark=self.spark)
        self.assertEqual(pack["result"]["status"], "abstained")
        self.assertEqual(len(pack["result"]["claims"]), 2)
        self.assertTrue(lp.verify_large_source(pack, definition, self.root, self.spark)["valid"])


if __name__ == "__main__":
    unittest.main()
