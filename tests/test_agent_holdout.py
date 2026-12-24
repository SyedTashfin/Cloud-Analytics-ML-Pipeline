"""Offline-only checks for fresh holdout design, gate and checkpoint accounting."""
from copy import deepcopy
from fractions import Fraction
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "src"))

from clickstream.investigation import fixtures_holdout as fixture  # noqa: E402
from clickstream.investigation.fixtures_v2 import frozen_cases as v2_cases  # noqa: E402
from clickstream.investigation.metrics import deterministic_baseline  # noqa: E402
from run_agent_holdout import (  # noqa: E402
    Checkpoint, HoldoutError, check_reference, execute, frozen_input, measure, order,
)


class HoldoutTests(unittest.TestCase):
    def test_all_frozen_cases_oracle_and_projection_uniqueness(self):
        cases, expected = frozen_input()
        self.assertEqual(len(cases), 32)
        self.assertEqual(fixture.fingerprint(cases),
                         "1e8c9d7898f9ef4ecda43fb50775e955d0e02f73eb497c8224cef3b80af8c4cf")
        projections = {fixture.projection_sha256(c) for c in cases}
        self.assertEqual(len(projections), 32)
        self.assertFalse(projections & {fixture.projection_sha256(c) for c in v2_cases()})
        self.assertEqual(sum(v["status"] == "verified" for v in expected.values()), 20)
        for case in cases:
            check_reference(case, expected[case["case_id"]])
            scrambled = deepcopy(case)
            scrambled["rows"].reverse()
            scrambled["case_id"] = "new-identifier"
            for row in scrambled["rows"]:
                row["session_id"] = "different-" + row["session_id"]
            self.assertEqual(fixture.projection_sha256(case), fixture.projection_sha256(scrambled))

    def test_categories_actually_match_rational_oracle(self):
        for info in fixture.expected().values():
            gold = info["gold"]
            if gold is None:
                continue
            delta, within, mix = (Fraction(gold[key]) for key in ("delta_pp", "within_pp", "mix_pp"))
            self.assertEqual(delta, within + mix)
            cat = info["category"]
            if cat == "stable":
                self.assertEqual((delta, within, mix), (0, 0, 0))
            elif cat == "within":
                self.assertNotEqual(within, 0)
                self.assertEqual(mix, 0)
            elif cat == "mix":
                self.assertEqual(within, 0)
                self.assertNotEqual(mix, 0)
            elif cat == "combined":
                self.assertNotEqual(mix, 0)
                self.assertNotEqual(within, 0)
        gold = fixture.expected()
        # Simpson reversals have opposite signs for aggregate and within effect.
        for key in ("h3-14", "h3-15"):
            self.assertLess(Fraction(gold[key]["gold"]["delta_pp"])
                            * Fraction(gold[key]["gold"]["within_pp"]), 0)

    def test_alternating_order_and_false_publication_stop(self):
        self.assertEqual(order(0), ("single", "multi"))
        self.assertEqual(order(1), ("multi", "single"))
        cases, expected = frozen_input()
        def bad_runner(case, **_):
            return {**deterministic_baseline(case), "status": "verified",
                    "model_calls": 0, "workers": [], "projected_claims": [],
                    "claim_origin": "tool_projected"}
        row = measure(cases[-1], expected[cases[-1]["case_id"]], "single", bad_runner, scripted=True)
        self.assertTrue(row["score"]["false_verification"])
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "report.json"
            report = execute(output, {}, scripted=True, runner=bad_runner)
            self.assertEqual(report["stop_reason"], "false_verification")
            self.assertEqual(report["completed_runs"], 1)
            self.assertEqual(report["missing_runs"], 63)
            self.assertEqual(json.loads(output.read_text()), report)

    def test_three_infrastructure_failures_and_no_retry(self):
        attempts = []
        def broken(case, **kwargs):
            attempts.append((case["case_id"], kwargs["mode"]))
            raise RuntimeError("private diagnostic")
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "report.json"
            report = execute(output, {}, scripted=True, runner=broken)
            self.assertEqual(report["stop_reason"], "consecutive_infrastructure_failures")
            self.assertEqual(attempts, [("h3-01", "single"), ("h3-01", "multi"), ("h3-02", "multi")])
            self.assertNotIn("private diagnostic", output.read_text())

    def test_resource_gate_does_not_dispatch(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "report.json"
            report = execute(output, {"model_digest": "unused"}, scripted=False,
                             runner=lambda *_args, **_kwargs: self.fail("unexpected model call"),
                             guard=lambda: "battery_pressure")
            self.assertEqual(report["stop_reason"], "battery_pressure")
            self.assertEqual(report["completed_runs"], 0)

    def test_checkpoint_atomic_replacement_and_no_overwrite(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "test.json"
            checkpoint = Checkpoint(path, {"phase": "before"})
            checkpoint.write({"phase": "after"})
            self.assertEqual(json.loads(path.read_text()), {"phase": "after"})
            with self.assertRaises(FileExistsError):
                Checkpoint(path, {"phase": "second_run"})
            original = path.read_bytes()
            with patch("run_agent_holdout.os.replace", side_effect=OSError("test")):
                with self.assertRaises(OSError):
                    checkpoint.write({"phase": "failed"})
            self.assertEqual(path.read_bytes(), original)
            replacement = path.with_suffix(".other")
            replacement.write_text("{}")
            replacement.replace(path)
            with self.assertRaisesRegex(HoldoutError, "checkpoint_changed"):
                checkpoint.write({"phase": "refused"})


if __name__ == "__main__":
    unittest.main()
