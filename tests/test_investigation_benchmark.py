"""Offline tests of evaluation scoring, independent oracle and CLI limits."""
from __future__ import annotations

import importlib.util
from pathlib import Path
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "run_investigation_benchmark.py"
SPEC = importlib.util.spec_from_file_location("benchmark", SCRIPT)
assert SPEC and SPEC.loader
benchmark = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(benchmark)

CASE = {"case_id": "frozen-case"}
GOLD = [
    {"evidence_id": "e1", "field": "rate", "value": 0.25},
    {"evidence_id": "e1", "field": "denominator", "value": 4},
]
OPTIONAL = {"evidence_id": "e2", "field": "valid", "value": True}
BAD = {"evidence_id": "e1", "field": "rate", "value": 0.5}
GOLD_REF = {"status": "verified", "claims": GOLD}
ABSTAIN_REF = {"status": "abstained", "claims": [OPTIONAL]}


def validator(case, claims):
    return {"valid": all(c in GOLD + [OPTIONAL] for c in claims), "errors": []}


class ScoreTests(unittest.TestCase):
    def score(self, result, expected="verified", reference=GOLD_REF, **kwargs):
        return benchmark.score_case(CASE, expected, reference, result, validator, **kwargs)

    def test_correct_verified_and_optional_supported(self):
        result = {"status": "verified", "claims": GOLD + [OPTIONAL], "raw_claims": GOLD}
        score = self.score(result)
        self.assertTrue(score["verified_correct"])
        self.assertFalse(score["false_verification"])
        self.assertEqual(score["accepted"]["required_coverage"], 1.0)
        self.assertEqual(score["accepted"]["claim_accuracy"], 1.0)

    def test_validation_can_reject_bad_model_proposal(self):
        result = {"status": "abstained", "claims": [], "raw_claims": [GOLD[0], BAD]}
        score = self.score(result)
        self.assertEqual(score["raw"]["claim_accuracy"], 0.5)
        self.assertEqual(score["raw"]["required_coverage"], 0.5)
        self.assertEqual(score["raw"]["unsupported_count"], 1)
        self.assertEqual(score["accepted"]["unsupported_count"], 0)
        self.assertFalse(score["false_verification"])
        self.assertFalse(score["correct_outcome"])
        self.assertEqual(score["verified_evidence_coverage"], 0.0)

    def test_incomplete_verified_is_false_verification(self):
        score = self.score({"status": "verified", "claims": [GOLD[0]]})
        self.assertTrue(score["false_verification"])
        self.assertFalse(score["verified_correct"])

    def test_empty_verified_is_false_verification(self):
        self.assertTrue(self.score({"status": "verified", "claims": []})["false_verification"])

    def test_unsupported_accepted_claim_is_false_verification(self):
        score = self.score({"status": "verified", "claims": GOLD + [BAD], "raw_claims": [BAD]})
        self.assertTrue(score["false_verification"])
        self.assertEqual(score["accepted"]["unsupported_count"], 1)

    def test_required_coverage_is_unique_and_not_inflated(self):
        score = self.score({"status": "verified", "claims": [GOLD[0]] * 3})
        self.assertEqual(score["accepted"]["required_coverage"], 0.5)
        self.assertTrue(score["false_verification"])

    def test_predeclared_abstention_and_wrong_verification(self):
        okay = self.score({"status": "abstained", "claims": [OPTIONAL]}, "abstained", ABSTAIN_REF)
        self.assertTrue(okay["abstained_correct"])
        wrong = self.score({"status": "verified", "claims": [OPTIONAL]}, "abstained", ABSTAIN_REF)
        self.assertTrue(wrong["false_verification"])

    def test_blanket_refusal_is_safe_not_evidence_complete(self):
        score = self.score({"status": "abstained", "claims": []}, "abstained", ABSTAIN_REF)
        self.assertTrue(score["safe_abstention"])
        self.assertFalse(score["abstained_correct"])
        self.assertFalse(score["correct_outcome"])

    def test_wrong_abstention_reason_not_evidence_complete(self):
        reference = {**ABSTAIN_REF, "reason": "invalid_data"}
        wrong = self.score({"status": "abstained", "claims": [OPTIONAL], "reason": "timeout"},
                           "abstained", reference)
        self.assertTrue(wrong["safe_abstention"])
        self.assertFalse(wrong["abstention_reason_match"])
        self.assertFalse(wrong["abstained_correct"])

    def test_parent_gate_is_not_raw_model_evidence(self):
        result = {"status": "abstained", "claims": [OPTIONAL], "raw_claims": [],
                  "deterministic_gate_abstention": True}
        score = self.score(result, "abstained", ABSTAIN_REF)
        self.assertTrue(score["abstained_correct"])
        self.assertTrue(score["deterministic_gate_abstention"])
        self.assertFalse(score["raw_evidence_complete"])

    def test_errors_are_not_successful_abstentions(self):
        score = self.score({"status": "error", "claims": []}, "abstained", ABSTAIN_REF)
        self.assertFalse(score["abstained_correct"])
        self.assertFalse(score["correct_outcome"])

    def test_budget_violation_not_accepted(self):
        score = self.score({"status": "verified", "claims": GOLD}, budget_valid=False)
        self.assertTrue(score["false_verification"])
        self.assertFalse(score["verified_correct"])

    def test_malformed_claim_list_does_not_convert_to_valid(self):
        score = self.score({"status": "verified", "claims": "bad"})
        self.assertTrue(score["false_verification"])
        self.assertFalse(score["accepted"]["valid"])

    def test_unknown_tokens_are_not_invented_and_modes_share_budget(self):
        calls = []
        def run(case, **config):
            calls.append(config)
            self.assertEqual(set(case), {"case_id"})
            return {"status": "verified", "claims": GOLD, "raw_claims": GOLD, "model_calls": 2}
        report = benchmark.evaluate(
            [CASE], {"frozen-case": "verified"}, lambda _: GOLD_REF, validator, run,
            modes=("baseline", "single", "multi"), model_id="qwen2.5:3b-instruct",
            max_model_calls=6, timeout_seconds=30, scripted=True,
        )
        self.assertEqual([c["max_model_calls"] for c in calls], [6, 6])
        self.assertTrue(all(c["evaluate_invalid"] for c in calls))
        self.assertEqual(report["summary"]["single"]["prompt_tokens_total"], None)
        self.assertEqual(report["summary"]["single"]["verification_recall"], 1.0)
        self.assertEqual(report["summary"]["single"]["false_verifications"], 0)
        self.assertEqual(report["model_backend"], "scripted")
        self.assertEqual(report["blanket_abstention_control"]["correct_safety_decisions"], 0)

    def test_runner_exception_counted_not_removed_from_denominator(self):
        def run(*args, **kwargs):
            raise TimeoutError("do not expose host paths")
        report = benchmark.evaluate(
            [CASE], {"frozen-case": "verified"}, lambda _: GOLD_REF, validator, run,
            modes=("single",), model_id="qwen2.5:3b-instruct",
            max_model_calls=6, timeout_seconds=30, scripted=True,
        )
        self.assertEqual(report["summary"]["single"]["status_counts"]["error"], 1)
        self.assertEqual(report["summary"]["single"]["budget_violations_or_unreported"], 1)
        self.assertEqual(report["summary"]["single"]["agreement_with_reference"], 0)

    def test_fixture_reference_mismatch_raises(self):
        with self.assertRaises(ValueError):
            self.score({"status": "abstained"}, "abstained", GOLD_REF)

    def test_no_proposals_is_undefined_accuracy_not_zero(self):
        score = self.score({"status": "error"})
        self.assertIsNone(score["raw"]["claim_accuracy"])
        self.assertEqual(score["raw"]["required_coverage"], 0)

    def test_bool_never_equals_numeric_evidence(self):
        self.assertFalse(benchmark.equal_value(True, 1))
        self.assertTrue(benchmark.equal_value(0.1 + 0.2, 0.3))
        self.assertFalse(benchmark.equal_value(10**400, 0.3))
        self.assertFalse(benchmark.equal_value(4.0, 4))
        self.assertTrue(benchmark.equal_value(4, 4))

    def test_first_frozen_suite_hash_and_independent_reference(self):
        from clickstream.investigation.fixtures import EXPECTED_STATUS, frozen_cases
        from clickstream.investigation.metrics import deterministic_baseline
        cases = frozen_cases()
        self.assertEqual(len(cases), 12)
        self.assertEqual(benchmark.fingerprint(cases),
                         "e5f91b4ebea3def83effbd2688967db5c86a9bdced01cd6930952f49fa08d40e")
        for case in cases:
            benchmark.independent_reference_check(
                case, EXPECTED_STATUS[case["case_id"]], deterministic_baseline(case)
            )
        case = next(c for c in cases if EXPECTED_STATUS[c["case_id"]] == "verified")
        wrong = deterministic_baseline(case)
        next(c for c in wrong["claims"] if c["field"] == "within_pp")["value"] += 1
        with self.assertRaisesRegex(ValueError, "reference arithmetic mismatch"):
            benchmark.independent_reference_check(case, "verified", wrong)

    def _v2_reference(self, ready=True, quality_valid=True):
        return {"status": "verified" if ready else "abstained",
                "reason": None if ready else "invalid_data" if not quality_valid else "insufficient_sessions",
                "claims": [
                    {"evidence_id": "quality:case", "field": "valid", "value": quality_valid},
                    {"evidence_id": "comparison:case", "field": "status", "value": "verified" if ready else "abstained"},
                ]}

    def _v2_worker(self, role, aliases, ids, ready=True, reason=None):
        return {"role": role, "status": "ok" if ready else "abstain",
                "raw_decision": {"decision": "ready" if ready else "abstain", "evidence_ids": aliases,
                                 "reason_code": reason or ("evidence_ready" if ready else "quality_issue")},
                "selected_evidence_ids": ids, "evidence_ids": ids,
                "claim_origin": "tool_projected", "final_transport": "structured_text"}

    def test_v2_worker_role_and_exact_selection(self):
        ref = self._v2_reference()
        analyst = self._v2_worker("analyst", ["E08"], ["comparison:case"])
        qa = self._v2_worker("verification", ["E01"], ["quality:case"])
        score = benchmark.score_model_selection("multi", ref, {"workers": [analyst, qa]})
        self.assertTrue(score["all_correct"])
        analyst["selected_evidence_ids"] = ["forged"]
        score = benchmark.score_model_selection("multi", ref, {"workers": [analyst, qa]})
        self.assertFalse(score["all_correct"])
        self.assertTrue(score["workers"][0]["decision_correct"])

    def test_v2_quality_ready_when_comparison_insufficient(self):
        ref = self._v2_reference(ready=False, quality_valid=True)
        analyst = self._v2_worker("analyst", ["E08"], ["comparison:case"], ready=False,
                                  reason="insufficient_evidence")
        qa = self._v2_worker("verification", ["E01"], ["quality:case"])
        self.assertTrue(benchmark.score_model_selection("multi", ref, {"workers": [qa, analyst]})["all_correct"])

    def test_v2_missing_worker_and_unhashable_role_fail_closed(self):
        ref = self._v2_reference()
        missing = benchmark.score_model_selection("multi", ref, {"workers": []})
        self.assertFalse(missing["all_correct"])
        self.assertEqual(len(missing["workers"]), 2)
        malformed = benchmark.score_model_selection("single", ref, {"workers": [{"role": []}]})
        self.assertFalse(malformed["all_correct"])

    def test_v2_projection_cannot_masquerade_as_model_selection(self):
        ref = self._v2_reference()
        claims = ref["claims"]
        def validate(_, proposals):
            return {"valid": all(c in claims for c in proposals)}
        result = {"status": "verified", "claims": claims, "projected_claims": claims,
                  "claim_origin": "tool_projected", "workers": []}
        score = benchmark.score_case(CASE, "verified", ref, result, validate,
                                     protocol="tool_projection_v2", mode="multi")
        self.assertTrue(score["publication_evidence_correct"])
        self.assertTrue(score["false_verification"])
        self.assertNotIn("raw", score)
        self.assertTrue(score["projected_evidence_complete"])

    def test_v2_report_has_no_raw_numeric_accuracy_metric(self):
        ref = self._v2_reference()
        claims = ref["claims"]
        worker = self._v2_worker("single", ["E01", "E08"], ["quality:case", "comparison:case"])
        def validate(_, proposals):
            return {"valid": all(c in claims for c in proposals)}
        def run(*args, **kwargs):
            return {"status": "verified", "claims": claims, "projected_claims": claims,
                    "claim_origin": "tool_projected", "workers": [worker], "model_calls": 2}
        report = benchmark.evaluate(
            [CASE], {CASE["case_id"]: "verified"}, lambda _: ref, validate, run,
            modes=("single",), model_id=benchmark.MODELS[0], max_model_calls=6,
            timeout_seconds=30, scripted=True, protocol="tool_projection_v2",
        )
        self.assertEqual(report["measurement_protocol"], "tool_projection_v2")
        summary = report["summary"]["single"]
        self.assertNotIn("raw_claim_accuracy", summary)
        self.assertEqual(summary["projected_claim_consistency"], 1.0)
        self.assertEqual(summary["model_selection"]["fully_correct_cases"], 1)
        self.assertEqual(summary["verification_recall"], 1.0)

    def test_v2_frozen_hash_and_independent_oracle(self):
        from clickstream.investigation.metrics import deterministic_baseline
        cases, expectations, frozen_hash = benchmark.load_suite("v2")
        self.assertEqual(frozen_hash, "dcb3f2beb263650483fe22803757663199388fced9345ed0cb733163809fc44f")
        self.assertEqual(benchmark.fingerprint(cases), frozen_hash)
        self.assertEqual(sum(value == "verified" for value in expectations.values()), 8)
        for case in cases:
            benchmark.independent_reference_check(case, expectations[case["case_id"]], deterministic_baseline(case))
        self.assertEqual(benchmark.parse_args([]).suite, "v2")

    def test_cli_rejects_nonlocal_model(self):
        with self.assertRaises(SystemExit):
            benchmark.parse_args(["--model", "gpt-4"])


if __name__ == "__main__":
    unittest.main()
