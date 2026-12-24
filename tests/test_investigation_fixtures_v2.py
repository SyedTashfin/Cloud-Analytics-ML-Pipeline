"""Verify the frozen, model-independent V2 holdout contract and ground truth."""
import hashlib
import json
import unittest

from clickstream.investigation import fixtures, fixtures_v2
from clickstream.investigation.metrics import (
    compare_rates, deterministic_baseline, evidence_packet,
    read_quality, read_summary, validate_claims,
)


class FrozenV2Tests(unittest.TestCase):
    def setUp(self):
        self.cases = {case["case_id"]: case for case in fixtures_v2.frozen_cases()}

    def test_hash_and_fresh_copies(self):
        cases = fixtures_v2.frozen_cases()
        encoded = json.dumps(cases, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
        self.assertEqual(hashlib.sha256(encoded).hexdigest(), fixtures_v2.FROZEN_SHA256)
        cases[0]["rows"].pop()
        self.assertEqual(fixtures_v2.frozen_cases(), list(self.cases.values()))

    def test_unique_holdout_and_predeclared_decisions(self):
        original = fixtures.frozen_cases()
        self.assertEqual(len(self.cases), 12)
        self.assertEqual(len(set(self.cases) & {c["case_id"] for c in original}), 0)
        self.assertEqual(list(fixtures_v2.EXPECTED_STATUS.values()).count("verified"), 8)
        self.assertEqual(list(fixtures_v2.EXPECTED_STATUS.values()).count("abstained"), 4)
        self.assertEqual(set(self.cases), set(fixtures_v2.EXPECTED_STATUS))
        self.assertEqual(set(self.cases), set(fixtures_v2.EXPECTED_SCENARIO))
        self.assertEqual(len({case["periods"]["before"][0] for case in self.cases.values()}), 12)
        for case in self.cases.values():
            self.assertNotIn(case["periods"], [c["periods"] for c in original])

    def test_verified_cases_match_predeclared_numeric_truth(self):
        for case_id, expected in fixtures_v2.EXPECTED_CONVERSION.items():
            case = self.cases[case_id]
            with self.subTest(case_id=case_id):
                result = compare_rates(case)
                self.assertEqual(result["status"], "verified")
                self.assertTrue(read_quality(case)["valid"])
                for period in ("before", "after"):
                    self.assertEqual(
                        (result[period]["numerator"], result[period]["denominator"]),
                        expected[period],
                    )
                    n, d = expected[period]
                    self.assertAlmostEqual(result[period]["rate"], n/d)
                for field in ("delta_pp", "within_pp", "mix_pp"):
                    self.assertAlmostEqual(result[field], expected[field])
                for i, cohort in enumerate(result["cohorts"]):
                    self.assertAlmostEqual(cohort["delta_pp"], expected["cohort_delta_pp"][i])
                self.assertAlmostEqual(result["delta_pp"], result["within_pp"] + result["mix_pp"])

    def test_invalid_cases_fail_for_predeclared_reasons(self):
        for case_id, issue in fixtures_v2.EXPECTED_ISSUE.items():
            case = self.cases[case_id]
            with self.subTest(case_id=case_id):
                comparison = compare_rates(case)
                self.assertEqual(comparison["status"], "abstained")
                self.assertIsNone(comparison["delta_pp"])
                self.assertIsNone(comparison["within_pp"])
                self.assertIsNone(comparison["mix_pp"])
                quality = read_quality(case)
                if issue:
                    self.assertFalse(quality["valid"])
                    self.assertIn(issue, quality["issues"])
                else:
                    self.assertTrue(quality["valid"])
                    self.assertEqual(read_summary(case, "after")["denominator"], 0)
                    self.assertEqual(comparison["reason"], "insufficient_sessions")

    def test_baseline_claims_and_no_leakage(self):
        for case_id, expected in fixtures_v2.EXPECTED_STATUS.items():
            case = self.cases[case_id]
            with self.subTest(case_id=case_id):
                baseline = deterministic_baseline(case)
                self.assertEqual(baseline["status"], expected)
                self.assertTrue(validate_claims(case, baseline["claims"])["valid"])
                packet = evidence_packet(case)
                self.assertNotIn("rows", packet)
                self.assertNotIn(fixtures_v2.EXPECTED_SCENARIO[case_id], json.dumps(packet))
                self.assertNotIn("expected", packet)

    def test_sample_threshold_and_both_cohorts(self):
        comparison = compare_rates(self.cases["v2-08"])
        for period in ("before", "after"):
            self.assertEqual(comparison[period]["denominator"], 20)
            self.assertEqual([cohort[period]["denominator"] for cohort in comparison["cohorts"]], [10, 10])


if __name__ == "__main__":
    unittest.main()
