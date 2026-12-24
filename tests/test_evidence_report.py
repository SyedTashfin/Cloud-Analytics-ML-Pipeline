"""Offline stakeholder report boundary and arithmetic presentation."""
from copy import deepcopy
import json
from pathlib import Path
import stat
import subprocess
import sys

import pytest

from clickstream.investigation import packs
from clickstream.investigation.fixtures_v2 import EXPECTED_STATUS
from clickstream.investigation.registry import canonical_sha256

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "render_evidence_report.py"
sys.path.insert(0, str(ROOT / "scripts"))
from render_evidence_report import render_report  # noqa: E402
from investigation_pack import PackCliError  # noqa: E402


def make_pack(fixture):
    return packs.build_pack(
        {"id": "test-evidence", "source": "synthetic", "fixture_id": fixture,
         "metric": "session_conversion_daypart_v1", "title": "UNTRUSTED TITLE"},
        project_root=ROOT,
    )


@pytest.mark.parametrize("fixture,status", EXPECTED_STATUS.items())
def test_report_all_frozen_cases(fixture, status):
    pack = make_pack(fixture)
    report = render_report(pack)
    assert report == render_report(pack, expected_sha256=pack["pack_sha256"])
    assert len(report) <= 16 * 1024
    body = report.decode()
    assert pack["pack_sha256"] in body
    assert "Offline integrity checked, not source authentication" in body
    assert "UNTRUSTED TITLE" not in body
    assert str(ROOT) not in body and "session_id" not in body.replace("invalid_session_id", "")
    assert "https://" not in body
    assert "Privacy:" in body
    result = pack["result"]
    for claim in result["claims"]:
        assert f"`{claim['field']}` | `{claim['evidence_id']}`" in body
    if status == "abstained":
        assert "Findings withheld" in body
        assert result["reason"] in body
        assert "%" not in body and "converted/total" not in body
        assert "quality" in body and "Action:" in body
    else:
        comparison = result["evidence"][1]
        assert "not a causal explanation" in body
        assert "AM (00–11)" in body and "PM (12–23)" in body
        for period in ("before", "after"):
            summary = comparison[period]
            assert f"{summary['numerator']}/{summary['denominator']} ({100 * summary['rate']:.2f}%)" in body
            assert summary["evidence_id"] in body


def invoke(*args):
    return subprocess.run([sys.executable, str(SCRIPT), *map(str, args)],
                          capture_output=True, check=False)


def test_tampering_and_expected_digest():
    pack = make_pack("v2-02")
    with pytest.raises(PackCliError, match="^verification_refused$"):
        render_report(pack, expected_sha256="a" * 64)
    with pytest.raises(PackCliError, match="^invalid_expected_digest$"):
        render_report(pack, expected_sha256="PRIVATE")
    changed = deepcopy(pack)
    changed["result"]["evidence"][1]["delta_pp"] = 123
    changed["pack_sha256"] = canonical_sha256({k: v for k, v in changed.items() if k != "pack_sha256"})
    with pytest.raises(PackCliError, match="^verification_refused$"):
        render_report(changed)


def test_cli_export_no_overwrite_and_private_errors(tmp_path):
    pack = make_pack("v2-02")
    source = tmp_path / "PRIVATE_SOURCE.json"
    source.write_text(json.dumps(pack))
    expected = render_report(pack)
    result = invoke(source)
    assert result.returncode == 0 and result.stdout == expected and not result.stderr
    output = tmp_path / "report.md"
    result = invoke(source, "--output", output)
    assert result.returncode == 0 and not result.stdout and not result.stderr
    assert output.read_bytes() == expected
    assert stat.S_IMODE(output.stat().st_mode) == 0o600
    for target in [output, tmp_path / "symlink"]:
        if target != output:
            target.symlink_to(output)
        refused = invoke(source, "--output", target)
        assert refused.returncode == 2 and not refused.stdout
        assert json.loads(refused.stderr)["error"] == "export_exists"
        assert output.read_bytes() == expected
    for target in [tmp_path, tmp_path / "PRIVATE_MISSING"]:
        refused = invoke(target)
        assert refused.returncode == 2 and not refused.stdout
        assert b"PRIVATE" not in refused.stderr
    source.write_text('{"PRIVATE":"first","PRIVATE":"second"}')
    refused = invoke(source)
    assert refused.returncode == 2 and not refused.stdout
    assert json.loads(refused.stderr)["error"] == "duplicate_json_key"


def test_rehashed_unknown_fields_refused():
    pack = make_pack("v2-02")
    pack["result"]["PRIVATE"] = "SECRET"
    pack["pack_sha256"] = canonical_sha256({k: v for k, v in pack.items() if k != "pack_sha256"})
    with pytest.raises(PackCliError, match="^verification_refused$"):
        render_report(pack)


def test_local_parquet_pack_report(tmp_path, monkeypatch):
    from datetime import date

    sql = pytest.importorskip("pyspark.sql")
    T = pytest.importorskip("pyspark.sql.types")
    monkeypatch.setenv("PYSPARK_PYTHON", sys.executable)
    spark = (sql.SparkSession.builder.master("local[2]").appName("report-test")
             .config("spark.ui.enabled", "false")
             .config("spark.driver.host", "127.0.0.1")
             .config("spark.driver.bindAddress", "127.0.0.1")
             .config("spark.sql.session.timeZone", "UTC")
             .config("spark.sql.warehouse.dir", str(tmp_path / "warehouse"))
             .getOrCreate())
    spark.sparkContext.setLogLevel("ERROR")
    schema = T.StructType([
        T.StructField("user_session", T.StringType()),
        T.StructField("session_date", T.DateType()),
        T.StructField("hour_of_day", T.IntegerType()),
        T.StructField("purchase_in_session", T.IntegerType()),
        T.StructField("num_purchases", T.LongType()),
    ])
    rows = []
    for day, n in [(date(2027, 1, 1), 6), (date(2027, 1, 8), 3)]:
        for hour in (8, 16):
            for index in range(12):
                converted = int(index < n)
                rows.append((f"PRIVATE-ID-{day}-{hour}-{index}", day, hour, converted, converted))
    try:
        spark.createDataFrame(rows, schema=schema).write.parquet(
            str(tmp_path / "data" / "processed" / "session_features")
        )
        pack = packs.build_pack(
            {"id": "local-report", "source": "local_session_features",
             "metric": "session_conversion_daypart_v1",
             "periods": {"before": ["2027-01-01", "2027-01-01"],
                         "after": ["2027-01-08", "2027-01-08"]}},
            project_root=tmp_path, spark=spark,
        )
        # Independent arithmetic: 12 of 24 -> 6 of 24, change -25pp.
        report = render_report(pack).decode()
        assert "Local session features (Parquet)" in report
        assert "12/24 (50.00%)" in report and "6/24 (25.00%)" in report
        assert "-25.00 percentage points" in report
        assert "PRIVATE-ID" not in report and str(tmp_path) not in report
    finally:
        spark.stop()
