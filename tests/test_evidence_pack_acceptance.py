"""Small checks for acceptance assertions; real pipeline run is explicit CLI."""
from copy import deepcopy
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "src"))

from run_evidence_pack_acceptance import AcceptanceError, check_oracle, check_parity  # noqa: E402
from clickstream.investigation.packs import build_pack  # noqa: E402


class AcceptanceAssertions(unittest.TestCase):
    def setUp(self):
        self.pack = build_pack({
            "id": "test-pack", "metric": "session_conversion_daypart_v1",
            "source": "synthetic", "fixture_id": "v2-01",
        }, project_root=ROOT)
        # Here the known-good pack is used to test assertion behavior only.
        # The real acceptance harness uses the independent frozen raw oracle.
        self.gold = {
            "status": self.pack["result"]["status"],
            "claims": {claim["field"]: claim["value"] for claim in self.pack["result"]["claims"]},
            "comparison": self.pack["result"]["evidence"][1],
        }

    def test_correct_match(self):
        check_parity(self.pack, deepcopy(self.pack))
        check_oracle(self.pack, self.gold)

    def test_different_approved_pack_not_parity(self):
        other = build_pack({
            "id": "another-pack", "metric": "session_conversion_daypart_v1",
            "source": "synthetic", "fixture_id": "v2-01",
        }, project_root=ROOT)
        with self.assertRaisesRegex(AcceptanceError, "transport_content_mismatch"):
            check_parity(self.pack, other)

    def test_independent_aggregate_oracle_detects_mismatch(self):
        wrong = deepcopy(self.gold)
        wrong["claims"]["before.denominator"] += 1
        with self.assertRaisesRegex(AcceptanceError, "oracle_claim_mismatch"):
            check_oracle(self.pack, wrong)

    def test_independent_cohort_oracle_detects_mismatch(self):
        wrong = deepcopy(self.gold)
        wrong["comparison"]["cohorts"][0]["before"]["numerator"] += 1
        with self.assertRaisesRegex(AcceptanceError, "oracle_evidence_mismatch"):
            check_oracle(self.pack, wrong)


if __name__ == "__main__":
    unittest.main()
