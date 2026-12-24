"""Portable pack boundaries: no agent dispatch or raw data exports."""
from copy import deepcopy
from datetime import date
import json
from pathlib import Path
import random
import sys

import pytest

from clickstream.investigation import packs
from clickstream.investigation.fixtures_v2 import frozen_cases, EXPECTED_STATUS
from clickstream.investigation.metrics import deterministic_baseline
from clickstream.investigation.registry import canonical_sha256

ROOT = Path(__file__).resolve().parents[1]


def definition(fixture="v2-02"):
    return {"id": "test", "source": "synthetic", "fixture_id": fixture,
            "metric": "session_conversion_daypart_v1"}


def rehash(pack):
    pack["pack_sha256"] = canonical_sha256({k: v for k, v in pack.items() if k != "pack_sha256"})


@pytest.mark.parametrize("fixture_id", EXPECTED_STATUS)
def test_frozen_sources(fixture_id):
    d = definition(fixture_id)
    pack = packs.build_pack(d, project_root=ROOT)
    result = pack["result"]
    assert set(pack["calculation"]["source_hashes"]) == {
        "metrics.py", "spark_input.py", "fixtures_v2.py", "registry.py", "packs.py",
    }
    case = next(c for c in frozen_cases() if c["case_id"] == fixture_id)
    assert result["status"] == EXPECTED_STATUS[fixture_id]
    assert result["claims"] == deterministic_baseline(case)["claims"]
    assert packs.build_pack({**d, "title": "not hashed"}, project_root=ROOT) == pack
    assert packs.verify_pack(pack, expected_pack_sha256=pack["pack_sha256"])["valid"]
    assert packs.verify_source(pack, d, ROOT)["verification"] == "source"
    assert '"session_id"' not in json.dumps(pack)
    assert '"rows"' not in json.dumps(pack)
    assert str(ROOT) not in json.dumps(pack)
    if result["status"] == "abstained":
        assert set(result["evidence"][1]) == {"evidence_id", "kind", "status", "reason"}


def test_projection_order_multiplicity_and_identifier_exclusion():
    rows = frozen_cases()[1]["rows"]
    original = packs._projection_digest(rows)
    alternate = deepcopy(rows)
    random.Random(12).shuffle(alternate)
    for row in alternate:
        row["session_id"] = "SECRET"
    assert packs._projection_digest(alternate) == original
    alternate.append(alternate[0])
    assert packs._projection_digest(alternate) != original
    alternate[0]["num_purchases"] = -1
    with pytest.raises(packs.PackError, match="^invalid_projection$"):
        packs._projection_digest(alternate)


@pytest.mark.parametrize("mutate", [
    lambda p: p["result"]["evidence"][1].update(delta_pp=27),
    lambda p: p["result"]["evidence"][1]["before"].update(rate=.02),
    lambda p: p["result"]["evidence"][1]["cohorts"][0].update(mix_pp=44),
    lambda p: p["result"]["evidence"][1]["cohorts"][0]["before"].update(numerator=1, rate=.04),
    lambda p: p["result"]["evidence"][0].update(valid=False),
    lambda p: p["result"]["claims"][2].update(value=45),
    lambda p: p["result"]["claims"].append(p["result"]["claims"][0]),
    lambda p: p["result"]["evidence"][0].update(extra="SECRET"),
    lambda p: p["calculation"]["source_hashes"].update({"metrics.py": "a" * 64}),
    lambda p: p["definition"].update(title="SECRET"),
    lambda p: p["snapshot"].update(row_count=1),
])
def test_rehashed_tampering_rejected(mutate):
    pack = packs.build_pack(definition(), project_root=ROOT)
    mutate(pack)
    rehash(pack)
    with pytest.raises(packs.PackError):
        packs.verify_pack(pack)


def test_self_hash_not_source_authentication():
    d = definition()
    pack = packs.build_pack(d, project_root=ROOT)
    original = pack["pack_sha256"]
    pack["snapshot"]["selected_input_sha256"] = "a" * 64
    rehash(pack)
    assert packs.verify_pack(pack)["valid"]
    with pytest.raises(packs.PackError, match="expected_digest_mismatch"):
        packs.verify_pack(pack, expected_pack_sha256=original)
    with pytest.raises(packs.PackError, match="source_mismatch"):
        packs.verify_source(pack, d, ROOT)


def local_definition():
    return {"id": "local", "metric": "session_conversion_daypart_v1",
            "source": "local_session_features",
            "periods": {"before": ["2026-01-01", "2026-01-01"],
                        "after": ["2026-01-08", "2026-01-08"]}}


def test_local_explicit_opt_in():
    with pytest.raises(packs.PackError, match="^local_spark_required$"):
        packs.build_pack(local_definition(), project_root=ROOT)


def test_bounded_metadata_walk_includes_root_and_refuses_errors(tmp_path, monkeypatch):
    target = tmp_path / "data" / "processed" / "session_features"
    target.mkdir(parents=True)
    (target / "part").write_text("synthetic")
    snapshot = packs._metadata_snapshot(tmp_path)
    assert len(snapshot) == 2 and snapshot[0][0] == "."
    assert snapshot[0][1] == target.lstat().st_dev
    monkeypatch.setattr(packs, "_project_features", lambda _: target)

    def failing_walk(_path, *, followlinks, onerror):
        onerror(OSError("PRIVATE MARKER"))
        yield

    monkeypatch.setattr(packs.os, "walk", failing_walk)
    with pytest.raises(packs.PackError, match="^local_snapshot_unsafe$"):
        packs._metadata_snapshot(tmp_path)


def test_real_spark_snapshot_and_refusal(tmp_path, monkeypatch):
    sql = pytest.importorskip("pyspark.sql")
    T = pytest.importorskip("pyspark.sql.types")
    monkeypatch.setenv("PYSPARK_PYTHON", sys.executable)
    spark = (sql.SparkSession.builder.master("local[2]").appName("pack-test")
             .config("spark.ui.enabled", "false")
             .config("spark.driver.host", "127.0.0.1")
             .config("spark.driver.bindAddress", "127.0.0.1")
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
    for day, n in [(date(2026, 1, 1), 6), (date(2026, 1, 8), 3)]:
        for hour in (8, 16):
            for i in range(12):
                converted = int(i < n)
                rows.append((f"PRIVATE-SID-{day}-{hour}-{i}", day, hour, converted, converted))
    target = tmp_path / "data" / "processed" / "session_features"
    def write(items):
        spark.createDataFrame(items, schema=schema).write.mode("overwrite").parquet(str(target))
    d = local_definition()
    try:
        write(rows)
        first = packs.build_pack(d, project_root=tmp_path, spark=spark)
        assert first["result"]["evidence"][1]["delta_pp"] == pytest.approx(-25)
        assert "PRIVATE-SID" not in json.dumps(first) and str(tmp_path) not in json.dumps(first)
        write(list(reversed(rows)))
        assert packs.verify_source(first, d, tmp_path, spark)["valid"]
        changed = list(rows)
        sid, day, h, _, _ = changed[0]
        changed[0] = (sid, day, h, 0, 0)
        write(changed)
        with pytest.raises(packs.PackError, match="^source_mismatch$"):
            packs.verify_source(first, d, tmp_path, spark)
        write(rows + [rows[0]])
        with pytest.raises(packs.PackError, match="^pack_build_failed$"):
            packs.build_pack(d, project_root=tmp_path, spark=spark)
    finally:
        spark.stop()
