"""Offline release evidence audit and fail-closed regression checks."""
from copy import deepcopy
from pathlib import Path
import shutil
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import audit_release_evidence as audit  # noqa: E402
from clickstream.investigation import fixtures_holdout  # noqa: E402


def test_release_audit():
    result = audit.audit_release()
    assert result["valid"]
    assert result["pinned_files"] == 18
    assert result["acceptance_packs"] == 10
    assert result["native_runtime_packs"] == 10
    assert result["scale_packs"] == 3
    assert result["batch_pack_instances"] == 76
    assert result["large_profile"]["diverse_group_counts"] == [1927, 2598, 3740]
    assert result["large_profile"]["above_group_cap_refused"]
    assert result["large_profile"]["verified_sample_sessions"] == 25000
    holdout = result["holdout"]["live-qwen2.5-3b.json"]
    assert holdout["single"]["correct_decision_and_selection_cases"] == 20
    assert holdout["multi"]["correct_decision_and_selection_cases"] == 32
    assert all(s["false_verifications"] == 0 for s in holdout.values())


@pytest.fixture
def pinned(tmp_path):
    for name in (*audit.FILES, audit.PINS):
        target = tmp_path / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / name, target)
    return tmp_path


def test_pinned_byte_mutation_refused(pinned):
    target = pinned / audit.ACCEPTANCE
    target.write_bytes(target.read_bytes() + b"\n")
    with pytest.raises(audit.AuditError, match="artifact_hash_mismatch"):
        audit.load_pinned(pinned)


def test_missing_artifact_refused(pinned):
    (pinned / audit.V2).unlink()
    with pytest.raises(audit.AuditError, match="artifact_missing"):
        audit.load_pinned(pinned)


def test_omitted_manifest_pin_refused(pinned):
    import json
    manifest = pinned / audit.PINS
    data = json.loads(manifest.read_text())
    del data["sha256"][audit.V2]
    manifest.write_text(json.dumps(data))
    with pytest.raises(audit.AuditError, match="pin_manifest_invalid"):
        audit.load_pinned(pinned)


@pytest.mark.parametrize("mutate", [
    lambda d: d["runs"].pop(),
    lambda d: d["runs"].__setitem__(1, deepcopy(d["runs"][0])),
    lambda d: d["summary"]["single"].update(model_calls_total=99),
    lambda d: d["summary"]["multi"]["model_selection"].update(correct_decisions=0),
    lambda d: d["runs"][0]["result"]["workers"][0]["raw_decision"].update(evidence_ids=[]),
    lambda d: d["runs"][0]["result"].update(status="abstained"),
    lambda d: d["runs"][0]["result"].update(claims=[]),
])
def test_holdout_summary_drift_and_missing_runs_refused(mutate):
    report = audit.load_pinned(ROOT)[audit.HOLDOUT + "live-qwen2.5-3b.json"]
    mutate(report)
    with pytest.raises(audit.AuditError):
        audit.audit_runs(report["runs"], report["summary"], fixtures_holdout.frozen_cases(),
                         ("single", "multi"))


def test_acceptance_parity_drift_refused():
    data = audit.load_pinned(ROOT)[audit.ACCEPTANCE]
    data["investigations"]["fortnight-compare"]["http"]["pack"]["snapshot"]["row_count"] = 1
    with pytest.raises(audit.AuditError, match="acceptance_parity"):
        audit.audit_acceptance(data)


def test_batch_ratio_drift_refused():
    data = audit.load_pinned(ROOT)
    rows = [data[audit.BATCH + name] for name in
            ("first-measured-report.json", "second-measured-report.json")]
    rows[0]["comparisons"][0]["elapsed_ratio_sequential_over_batch"] = 100
    with pytest.raises(audit.AuditError, match="batch_ratio"):
        audit.audit_batches(rows)


def test_large_driver_collection_and_receipt_drift_refused():
    data = audit.load_pinned(ROOT)
    data[audit.LARGE + "diversity-study.json"]["observations"][0]["v2"]["driver_collections"][-1]["columns"].append("user_session")
    with pytest.raises(audit.AuditError, match="large_driver_drift"):
        audit.audit_large(data)
    data = audit.load_pinned(ROOT)
    data[audit.LARGE + "acceptance-current.json"]["mutation"]["old_offline_valid"] = False
    with pytest.raises(audit.AuditError, match="large_mutation_drift"):
        audit.audit_large(data)
