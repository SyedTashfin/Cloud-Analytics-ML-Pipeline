"""Registry acceptance corpus: deterministic bytes and actual Spark ingestion."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import runpy

import pytest

from clickstream.investigation.metrics import APPROVED_QUESTION, compare_rates
from clickstream.investigation.registry import load_registry

ROOT = Path(__file__).resolve().parents[1]
# The generator is also a stand-alone operator script (stdlib only).
generator = runpy.run_path(str(ROOT / "scripts" / "generate_registry_fixture.py"))

EXPECTED = generator["EXPECTED"]
PERIODS = generator["PERIODS"]


def _check_numeric(actual, expected):
    if isinstance(expected, dict):
        for key, value in expected.items():
            _check_numeric(actual[key], value)
    elif isinstance(expected, list):
        assert len(actual) == len(expected)
        for actual_item, expected_item in zip(actual, expected):
            _check_numeric(actual_item, expected_item)
    elif isinstance(expected, float):
        assert actual == pytest.approx(expected, abs=1e-10)
    else:
        assert actual == expected


def test_canonical_bytes_and_exclusive_output(tmp_path):
    path = tmp_path / "source.csv"
    manifest = generator["write_fixture"](path)
    data = path.read_bytes()
    assert data == generator["fixture_bytes"]()
    assert hashlib.sha256(data).hexdigest() == generator["FIXTURE_SHA256"]
    assert manifest == {
        "sha256": generator["FIXTURE_SHA256"], "bytes": 100052, "events": 959,
        "sessions": 400, "synthetic": True,
    }
    assert data.splitlines()[0].decode().split(",") == list(generator["COLUMNS"])
    with pytest.raises(FileExistsError):
        generator["write_fixture"](path)
    assert path.read_bytes() == data
    fresh = tmp_path / "fresh.csv"
    generator["write_fixture"](fresh)
    assert fresh.read_bytes() == data
    linked = tmp_path / "linked.csv"
    linked.symlink_to(path)
    with pytest.raises(FileExistsError):
        generator["write_fixture"](linked)
    assert path.read_bytes() == data


def test_exact_independent_oracle_and_registry(tmp_path):
    path = tmp_path / "2027-Jan.csv"
    generator["write_fixture"](path)
    registry = load_registry(ROOT / "examples" / "registry.synthetic-pipeline.json")
    assert set(registry) == set(EXPECTED) == set(PERIODS)
    for name, entry in registry.items():
        assert entry["source"] == "local_session_features"
        assert entry["metric"] == "session_conversion_daypart_v1"
        assert entry["periods"] == PERIODS[name]
        result = generator["raw_event_oracle"](path, entry["periods"])
        # Exact equality: the raw oracle uses fractions before conversion to
        # floating point. The predeclared expected numbers never read Spark.
        assert result == EXPECTED[name]


def test_original_csv_ingestion_to_session_features_matches_oracle(tmp_path, monkeypatch):
    sql = pytest.importorskip("pyspark.sql")
    from clickstream.investigation.spark_input import load_session_features_case
    from clickstream.pipelines import build_features, to_parquet

    raw = tmp_path / "data" / "raw"
    raw.mkdir(parents=True)
    file = raw / "2027-Jan.csv"
    generator["write_fixture"](file)
    config = tmp_path / "config.yaml"
    config.write_text(
        "paths:\n  data_raw: data/raw\n  data_processed: data/processed\n"
        "  reports: reports\n  models: models\n"
        "dataset:\n  months: ['2027-Jan']\n  file_pattern: '{month}.csv'\n"
        "  events_dir: events_parquet\n  session_features_dir: session_features\n"
        "processing:\n  max_days_per_run: 0\n"
        "spark:\n  master: 'local[2]'\n  timezone: UTC\n",
        encoding="utf-8",
    )
    spark = (
        sql.SparkSession.builder.master("local[2]")
        .appName("synthetic-registry-acceptance")
        .config("spark.ui.enabled", "false")
        .config("spark.driver.host", "127.0.0.1")
        .config("spark.driver.bindAddress", "127.0.0.1")
        .config("spark.driver.memory", "1g")
        .config("spark.sql.shuffle.partitions", "2")
        .config("spark.default.parallelism", "2")
        .config("spark.sql.session.timeZone", "UTC")
        .config("spark.sql.warehouse.dir", str(tmp_path / "warehouse"))
        .getOrCreate()
    )
    spark.sparkContext.setLogLevel("ERROR")
    try:
        # Same actual pipeline mains, storage paths, CSV schema and feature
        # aggregation; substitute only session creation/lifecycle to bound CI.
        with monkeypatch.context() as patch:
            patch.setattr(to_parquet, "get_spark_session", lambda _: spark)
            patch.setattr(build_features, "get_spark_session", lambda _: spark)
            patch.setattr(spark, "stop", lambda: None)
            patch.setattr("sys.argv", ["to_parquet", "--config", str(config)])
            to_parquet.main()
            patch.setattr("sys.argv", ["build_features", "--config", str(config)])
            build_features.main()

        ingestion = json.loads((tmp_path / "reports" / "ingestion_summary.json").read_text())
        assert ingestion["input_rows"] == ingestion["output_rows"] == 959
        assert ingestion["distinct_sessions"] == 400
        features = json.loads((tmp_path / "reports" / "features_summary.json").read_text())
        assert features["row_count"] == 400
        assert features["positive_rate"] == pytest.approx(28/400)
        for identifier, periods in PERIODS.items():
            case = load_session_features_case(
                spark, project_root=tmp_path, case_id=identifier, periods=periods,
                question=APPROVED_QUESTION,
            )
            result = compare_rates(case)
            assert result["status"] == "verified"
            expected = generator["raw_event_oracle"](file, periods)
            _check_numeric(result, expected)
    finally:
        spark.stop()
