"""Actual operator import and safe no-overwrite publication; synthetic only."""
from __future__ import annotations

import csv
from datetime import date, timedelta
import hashlib
import json
from pathlib import Path
import shutil
import stat
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "import_normalized_events.py"
sys.path.insert(0, str(ROOT / "scripts"))
import import_normalized_events as importer  # noqa: E402

SECRET = "PRIVATE-RAW-SESSION"


def write_fixture(path):
    events = []
    for day, n in [(date(2026, 1, 1), 6), (date(2026, 1, 8), 3)]:
        for hour in (8, 23):
            for i in range(12):
                sid = f"{SECRET}-{day}-{hour}-{i}"
                events.append((sid, f"{day}T{hour:02}:00:00Z", "other"))
                if i < n:
                    later = day + timedelta(days=1) if hour == 23 else day
                    purchase_hour = 0 if hour == 23 else 9
                    events.append((sid, f"{later}T{purchase_hour:02}:02:00Z", "purchase"))
                    events.append((sid, f"{later}T{purchase_hour:02}:03:00Z", "purchase"))
    with path.open("w", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(["session_id", "event_timestamp_utc", "event_name"])
        writer.writerows(reversed(events))
    return len(events)


@pytest.mark.parametrize("args", [
    ["--input", SECRET], ["--complete-sessions"],
    ["--input", SECRET, "--complete-sessions", "--output", SECRET],
    ["--input", SECRET, "--complete-sessions", "--force"],
])
def test_cli_attestation_and_no_arbitrary_destination(args):
    result = subprocess.run([sys.executable, str(SCRIPT), *args], capture_output=True)
    assert result.returncode != 0 and not result.stdout
    assert SECRET.encode() not in result.stderr


@pytest.mark.parametrize("attested", [False, None, 1, "yes"])
def test_direct_import_requires_true_attestation_no_write(tmp_path, attested):
    with pytest.raises(importer.ImportErrorSafe, match="^attestation_required$"):
        importer.import_events(tmp_path / SECRET, project_root=tmp_path, complete_sessions=attested)
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("variable", [
    "SPARK_REMOTE", "SPARK_CONNECT_MODE_ENABLED", "PYSPARK_SUBMIT_ARGS",
    "SPARK_CONF_DIR", "PYSPARK_GATEWAY_PORT", "SPARK_SUBMIT_OPTS", "SPARK_LOCAL_IP",
])
def test_remote_spark_environment_refused_before_any_write(tmp_path, monkeypatch, variable):
    monkeypatch.setenv(variable, SECRET)
    with pytest.raises(importer.ImportErrorSafe, match="^unsafe_spark_environment$"):
        importer.import_events(tmp_path / SECRET, project_root=tmp_path, complete_sessions=True)
    assert list(tmp_path.iterdir()) == []


def test_existing_destination_untouched(tmp_path):
    target = tmp_path / "data" / "processed" / "session_features"
    target.mkdir(parents=True)
    sentinel = target / "prior.parquet"
    sentinel.write_bytes(b"existing file")
    with pytest.raises(importer.ImportErrorSafe, match="^destination_exists$"):
        importer.import_events(tmp_path / SECRET, project_root=tmp_path, complete_sessions=True)
    assert sentinel.read_bytes() == b"existing file"


@pytest.mark.parametrize("component", ["data", "processed", "session_features"])
def test_symlink_refused(tmp_path, component):
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    target = tmp_path / "data" / "processed" / "session_features"
    if component == "data":
        link = tmp_path / "data"
    elif component == "processed":
        link = tmp_path / "data" / "processed"
    else:
        link = target
    link.parent.mkdir(parents=True, exist_ok=True)
    link.symlink_to(elsewhere, target_is_directory=True)
    with pytest.raises(importer.ImportErrorSafe):
        importer.import_events(tmp_path / SECRET, project_root=tmp_path, complete_sessions=True)
    assert list(elsewhere.iterdir()) == [] and link.is_symlink()


def test_failed_stage_never_publishes(tmp_path, monkeypatch):
    path = tmp_path / "events.csv"
    write_fixture(path)
    def fail(stage, _parsed):
        (stage / "private-part").write_text(SECRET)
        raise RuntimeError(SECRET)
    monkeypatch.setattr(importer, "_write_and_verify", fail)
    with pytest.raises(importer.ImportErrorSafe, match="^import_failed$"):
        importer.import_events(path, project_root=tmp_path, complete_sessions=True)
    processed = tmp_path / "data" / "processed"
    assert list(processed.iterdir()) == []


def test_failed_link_removes_only_owned_empty_directory(tmp_path, monkeypatch):
    path = tmp_path / "events.csv"
    write_fixture(path)
    def staged(stage, _parsed):
        part = stage / "part.parquet"
        part.write_text("test-only")
        return part
    monkeypatch.setattr(importer, "_write_and_verify", staged)
    def fail(*_args, **_kwargs):
        raise OSError("private")
    monkeypatch.setattr(importer.os, "link", fail)
    with pytest.raises(importer.ImportErrorSafe, match="^publication_failed$"):
        importer.import_events(path, project_root=tmp_path, complete_sessions=True)
    assert list((tmp_path / "data" / "processed").iterdir()) == []


def test_actual_cli_import_and_registry_pack(tmp_path, monkeypatch):
    sql = pytest.importorskip("pyspark.sql")
    monkeypatch.setenv("PYSPARK_PYTHON", sys.executable)
    clone = tmp_path / "isolated"
    shutil.copytree(ROOT / "src", clone / "src")
    shutil.copytree(ROOT / "scripts", clone / "scripts")
    source = tmp_path / "events.csv"
    event_count = write_fixture(source)
    command = [sys.executable, str(clone / "scripts" / SCRIPT.name),
               "--input", str(source), "--complete-sessions"]
    result = subprocess.run(command, capture_output=True, timeout=90)
    assert result.returncode == 0, result.stderr
    receipt = json.loads(result.stdout)
    assert result.stderr == b""
    assert receipt["session_count"] == 48 and receipt["converted_sessions"] == 18
    assert receipt["event_count"] == event_count
    assert receipt["input_sha256"] == hashlib.sha256(source.read_bytes()).hexdigest()
    assert SECRET.encode() not in result.stdout and str(source).encode() not in result.stdout
    target = clone / "data" / "processed" / "session_features"
    files = list(target.iterdir())
    assert len(files) == 1 and files[0].suffix == ".parquet"
    assert stat.S_IMODE(target.stat().st_mode) == 0o700
    assert stat.S_IMODE(files[0].stat().st_mode) == 0o600
    before_bytes = files[0].read_bytes()
    failed = subprocess.run(command, capture_output=True, timeout=10)
    assert failed.returncode != 0 and before_bytes == files[0].read_bytes()
    assert SECRET.encode() not in failed.stderr and str(source).encode() not in failed.stderr
    spark = (sql.SparkSession.builder.master("local[2]").appName("import-readback-test")
             .config("spark.ui.enabled", "false")
             .config("spark.driver.host", "127.0.0.1")
             .config("spark.driver.bindAddress", "127.0.0.1").getOrCreate())
    try:
        rows = spark.read.parquet(str(target)).collect()
        assert len(rows) == 48 and all(r.user_session.startswith("import-session-") for r in rows)
        assert not any(SECRET in r.user_session for r in rows)
        assert sum(r.num_purchases for r in rows) == 36
        assert {r.session_date for r in rows} == {date(2026, 1, 1), date(2026, 1, 8)}
    finally:
        spark.stop()
    registry = tmp_path / "registry.json"
    registry.write_text(json.dumps({"registry_version": 1, "investigations": [
        {"id": "local", "metric": "session_conversion_daypart_v1", "source": "local_session_features",
         "periods": {"before": ["2026-01-01", "2026-01-01"], "after": ["2026-01-08", "2026-01-08"]}}
    ]}))
    pack_result = subprocess.run([sys.executable, str(clone / "scripts" / "investigation_pack.py"),
                                  "run", "--registry", str(registry), "--investigation", "local"],
                                 capture_output=True, timeout=90)
    assert pack_result.returncode == 0, pack_result.stderr
    pack = json.loads(pack_result.stdout)
    comparison = pack["result"]["evidence"][1]
    assert comparison["before"]["numerator"] == 12
    assert comparison["after"]["numerator"] == 6
    assert comparison["before"]["denominator"] == comparison["after"]["denominator"] == 24
    assert comparison["delta_pp"] == pytest.approx(-25)
    assert pack["snapshot"]["selected_input_sha256"] == receipt["projection_sha256"]
