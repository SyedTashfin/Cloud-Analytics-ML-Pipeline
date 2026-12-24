"""Local Spark integration: the existing export, not a second toy pipeline."""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest

from clickstream.investigation.metrics import (
    APPROVED_QUESTION,
    compare_rates,
    read_quality,
    read_summary,
)
from clickstream.investigation.spark_input import (
    SparkInputError,
    load_session_features_case,
)

sql = pytest.importorskip("pyspark.sql")
T = pytest.importorskip("pyspark.sql.types")

_PERIODS = {
    "before": ["2026-01-01", "2026-01-01"],
    "after": ["2026-01-08", "2026-01-08"],
}
_SCHEMA = T.StructType(
    [
        T.StructField("user_session", T.StringType()),
        T.StructField("session_date", T.DateType()),
        T.StructField("hour_of_day", T.IntegerType()),
        T.StructField("purchase_in_session", T.IntegerType()),
        T.StructField("num_purchases", T.LongType()),
    ]
)


@pytest.fixture(scope="module")
def spark(tmp_path_factory):
    warehouse = tmp_path_factory.mktemp("spark-warehouse")
    session = (
        sql.SparkSession.builder.master("local[2]")
        .appName("investigation-spark-test")
        .config("spark.ui.enabled", "false")
        .config("spark.driver.host", "127.0.0.1")
        .config("spark.driver.bindAddress", "127.0.0.1")
        .config("spark.driver.memory", "1g")
        .config("spark.sql.shuffle.partitions", "2")
        .config("spark.default.parallelism", "2")
        .config("spark.sql.session.timeZone", "UTC")
        .config("spark.sql.warehouse.dir", str(warehouse))
        .getOrCreate()
    )
    session.sparkContext.setLogLevel("ERROR")
    try:
        yield session
    finally:
        session.stop()


def _write_features(spark, root: Path, rows, schema=_SCHEMA):
    target = root / "data" / "processed" / "session_features"
    spark.createDataFrame(rows, schema=schema).write.mode("overwrite").parquet(
        str(target)
    )
    return target


def _load(spark, root: Path, *, periods=None, max_rows=10_000):
    return load_session_features_case(
        spark,
        project_root=root,
        case_id="synthetic-spark",
        periods=periods or _PERIODS,
        question=APPROVED_QUESTION,
        max_rows=max_rows,
    )


def test_original_build_features_pipeline_to_investigation(
    spark, tmp_path, monkeypatch
):
    """The actual original pipeline sessionizes events and computes labels."""
    from clickstream.pipelines import build_features

    processed = tmp_path / "data" / "processed"
    target = processed / "events_parquet"
    events = []
    for period, day, converted in (("before", 1, 6), ("after", 8, 3)):
        for cohort, hour in (("am", 6), ("pm", 14)):
            for i in range(12):
                identifier = f"private-{period}-{cohort}-{i}"
                ts = datetime(2026, 1, day, hour)
                events.append((identifier, i, "view", i, i, ts, 20.0))
                if i < converted:
                    # Two purchases in one session still count as ONE conversion.
                    events.extend(
                        [
                            (
                                identifier,
                                i,
                                "purchase",
                                i,
                                i,
                                ts + timedelta(seconds=1),
                                20.0,
                            ),
                            (
                                identifier,
                                i,
                                "purchase",
                                i,
                                i,
                                ts + timedelta(seconds=2),
                                20.0,
                            ),
                        ]
                    )
    frame = spark.createDataFrame(
        events,
        [
            "user_session",
            "user_id",
            "event_type",
            "product_id",
            "category_id",
            "event_time",
            "price",
        ],
    )
    frame.write.parquet(str(target))
    config = tmp_path / "config.yaml"
    config.write_text(
        "paths:\n  data_raw: data/raw\n  data_processed: data/processed\n"
        "  reports: reports\n  models: models\n"
        "dataset:\n  events_dir: events_parquet\n  session_features_dir: session_features\n",
        encoding="utf-8",
    )
    # Reuse the bounded local fixture; only substitute Spark session creation
    # and lifecycle, not feature calculations, storage, or entrypoint logic.
    monkeypatch.setattr(build_features, "get_spark_session", lambda _: spark)
    monkeypatch.setattr(spark, "stop", lambda: None)
    monkeypatch.setattr(
        "sys.argv", ["build_features", "--config", str(config), "--force"]
    )
    build_features.main()
    case = _load(spark, tmp_path)
    assert case == _load(spark, tmp_path), (
        "case ordinals must be deterministic across reads"
    )
    assert len(case["rows"]) == 48
    assert "private-" not in json.dumps(case)
    assert all(
        set(row)
        == {
            "session_id",
            "session_date",
            "hour_of_day",
            "purchase_in_session",
            "num_purchases",
        }
        for row in case["rows"]
    )
    assert len({row["session_id"] for row in case["rows"]}) == 48
    assert read_quality(case)["valid"] is True
    summary = json.loads((tmp_path / "reports" / "features_summary.json").read_text())
    assert summary == {"row_count": 48, "positive_rate": 0.375}
    before = read_summary(case, "before", "all")
    after = read_summary(case, "after", "all")
    assert (before["numerator"], before["denominator"], before["rate"]) == (12, 24, 0.5)
    assert (after["numerator"], after["denominator"], after["rate"]) == (6, 24, 0.25)
    assert compare_rates(case)["delta_pp"] == pytest.approx(-25.0)


def test_filters_date_windows_and_refuses_oversized_snapshot(spark, tmp_path):
    before = date(2026, 1, 1)
    after = date(2026, 1, 8)
    _write_features(
        spark,
        tmp_path,
        [
            ("s1", before, 9, 0, 0),
            ("s2", after, 18, 1, 2),
            ("outside", date(2026, 1, 4), 9, 1, 1),
        ],
    )
    case = _load(spark, tmp_path, max_rows=2)
    assert len(case["rows"]) == 2
    assert {row["session_date"] for row in case["rows"]} == {"2026-01-01", "2026-01-08"}
    with pytest.raises(SparkInputError, match="row_limit_exceeded"):
        _load(spark, tmp_path, max_rows=1)
    with pytest.raises(SparkInputError, match="invalid_periods"):
        _load(
            spark,
            tmp_path,
            periods={
                "before": ["2026-01-01", "2026-01-08"],
                "after": ["2026-01-08", "2026-01-09"],
            },
        )


@pytest.mark.parametrize(
    "bad_row, expected",
    [
        (("s1", date(2026, 1, 8), 18, 1, 1), "duplicate_session"),
        (("s2", date(2026, 1, 8), 18, 1, 0), "purchase_label_mismatch"),
        (("s2", None, 18, 1, 1), "invalid_session_date"),
        (("s2", date(2026, 1, 8), 24, 1, 1), "invalid_hour"),
        (("s2", date(2026, 1, 8), 18, None, 1), "invalid_purchase_label"),
    ],
)
def test_invalid_selected_rows_fail_closed(spark, tmp_path, bad_row, expected):
    _write_features(spark, tmp_path, [("s1", date(2026, 1, 1), 9, 0, 0), bad_row])
    with pytest.raises(SparkInputError, match=expected):
        _load(spark, tmp_path)


def test_refuses_wrong_schema(spark, tmp_path):
    # Looking numeric is not enough: original export uses integral counts.
    wrong_schema = T.StructType(
        [
            *list(_SCHEMA.fields[:-1]),
            T.StructField("num_purchases", T.DoubleType()),
        ]
    )
    _write_features(
        spark, tmp_path, [("s1", date(2026, 1, 1), 6, 1, 1.0)], wrong_schema
    )
    with pytest.raises(SparkInputError, match="session_features_schema_invalid"):
        _load(spark, tmp_path)


def test_refuses_external_symlink(spark, tmp_path):
    external = tmp_path / "outside"
    external.mkdir()
    project = tmp_path / "project"
    processed = project / "data" / "processed"
    processed.mkdir(parents=True)
    (processed / "session_features").symlink_to(external, target_is_directory=True)
    with pytest.raises(SparkInputError, match="session_features_missing_or_unsafe"):
        _load(spark, project)


def test_refuses_unapproved_metadata_before_reading_any_rows(spark, tmp_path):
    with pytest.raises(SparkInputError, match="invalid_case_id"):
        load_session_features_case(
            spark, project_root=tmp_path, case_id="private/customer", periods=_PERIODS
        )
    with pytest.raises(SparkInputError, match="invalid_question"):
        load_session_features_case(
            spark,
            project_root=tmp_path,
            case_id="case-01",
            periods=_PERIODS,
            question="unapproved request",
        )
