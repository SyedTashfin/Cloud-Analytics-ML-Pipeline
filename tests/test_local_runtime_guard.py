"""Direct operator entry points refuse remote Spark configuration before startup."""
from __future__ import annotations

import json
from pathlib import Path
import shutil
import subprocess
import sys
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import investigate_conversion as legacy  # noqa: E402
import investigation_pack as registered  # noqa: E402
from clickstream.investigation.local_runtime import (  # noqa: E402
    LocalRuntimeError,
    UNSAFE_SPARK_ENV,
    require_fresh_local_runtime,
)

SECRET = "PRIVATE-ENV-MARKER"
PERIODS = {"before": ["2026-01-01", "2026-01-01"], "after": ["2026-01-08", "2026-01-08"]}
DEFINITION = {"id": "local", "source": "local_session_features",
              "metric": "session_conversion_daypart_v1", "periods": PERIODS}


@pytest.mark.parametrize("variable", [*UNSAFE_SPARK_ENV, "SPARK_LOCAL_IP"])
def test_direct_helpers_refuse_before_io_or_startup(monkeypatch, variable):
    monkeypatch.setenv(variable, SECRET)
    def must_not_create(*_args, **_kwargs):
        pytest.fail("unexpected scratch creation")
    monkeypatch.setattr(legacy.tempfile, "TemporaryDirectory", must_not_create)
    with pytest.raises(legacy.CliError, match="^unsafe_spark_environment$"):
        legacy._load_local(PERIODS)
    with pytest.raises(registered.PackCliError, match="^unsafe_spark_environment$"):
        with registered._spark_session(DEFINITION):
            pytest.fail("Spark started")


@pytest.mark.parametrize("attribute", ["_active_spark_context", "_gateway"])
def test_existing_context_or_gateway_refused(monkeypatch, attribute):
    monkeypatch.setitem(sys.modules, "pyspark.context", SimpleNamespace(
        SparkContext=SimpleNamespace(**{attribute: object()})))
    with pytest.raises(LocalRuntimeError, match="^existing_spark_runtime$"):
        require_fresh_local_runtime()


@pytest.mark.parametrize("attribute", ["_activeSession", "_instantiatedSession"])
def test_existing_session_refused(monkeypatch, attribute):
    monkeypatch.setitem(sys.modules, "pyspark.sql.session", SimpleNamespace(
        SparkSession=SimpleNamespace(**{attribute: object()})))
    with pytest.raises(LocalRuntimeError, match="^existing_spark_runtime$"):
        require_fresh_local_runtime()


def test_connect_session_import_refused(monkeypatch):
    monkeypatch.setitem(sys.modules, "pyspark.sql.connect.session", SimpleNamespace())
    with pytest.raises(LocalRuntimeError, match="^existing_spark_runtime$"):
        require_fresh_local_runtime()


def test_cli_refusal_and_synthetic_unaffected(tmp_path, monkeypatch):
    import os
    env = {**os.environ, "SPARK_REMOTE": SECRET}
    registry = tmp_path / "registry.json"
    registry.write_text(json.dumps({"registry_version": 1, "investigations": [
        DEFINITION, {"id": "synthetic", "source": "synthetic",
                     "metric": "session_conversion_daypart_v1", "fixture_id": "v2-05"},
    ]}))
    base = [sys.executable, str(ROOT / "scripts" / "investigation_pack.py"),
            "run", "--registry", str(registry), "--investigation"]
    legacy_base = [sys.executable, str(ROOT / "scripts" / "investigate_conversion.py")]
    local_args = ["--local-features", "--before-start", PERIODS["before"][0],
                  "--before-end", PERIODS["before"][1], "--after-start", PERIODS["after"][0],
                  "--after-end", PERIODS["after"][1]]
    for cmd in ([*base, "local"], [*legacy_base, *local_args]):
        reply = subprocess.run(cmd, env=env, capture_output=True, timeout=5)
        assert reply.returncode == 2 and not reply.stdout
        assert b"unsafe_spark_environment" in reply.stderr and SECRET.encode() not in reply.stderr
    for cmd in ([*base, "synthetic"], legacy_base):
        reply = subprocess.run(cmd, env=env, capture_output=True, timeout=5)
        assert reply.returncode == 0
        assert json.loads(reply.stdout)


def test_supported_local_cli_paths_real_spark(tmp_path, monkeypatch):
    pytest.importorskip("pyspark.sql")
    monkeypatch.setenv("PYSPARK_PYTHON", sys.executable)
    clone = tmp_path / "isolated"
    shutil.copytree(ROOT / "src", clone / "src")
    shutil.copytree(ROOT / "scripts", clone / "scripts")
    source = tmp_path / "events.csv"
    # 24 sessions per period, with 12 in each cohort. No model or real data.
    lines = ["session_id,event_timestamp_utc,event_name"]
    for day, n in [("2026-01-01", 6), ("2026-01-08", 3)]:
        for hour in ("08", "16"):
            for i in range(12):
                lines.append(f"{day}-{hour}-{i},{day}T{hour}:00:00Z,{'purchase' if i < n else 'other'}")
    source.write_text("\n".join(lines) + "\n")
    registry = tmp_path / "registry.json"
    registry.write_text(json.dumps({"registry_version": 1, "investigations": [DEFINITION]}))
    def run(script, *args):
        result = subprocess.run([sys.executable, str(clone / "scripts" / script), *args],
                                capture_output=True, timeout=90)
        assert result.returncode == 0, result.stderr
        return json.loads(result.stdout)
    run("import_normalized_events.py", "--input", str(source), "--complete-sessions")
    a = run("investigation_pack.py", "run", "--registry", str(registry), "--investigation", "local")
    b = run("investigate_conversion.py", "--local-features", "--before-start", PERIODS["before"][0],
            "--before-end", PERIODS["before"][1], "--after-start", PERIODS["after"][0],
            "--after-end", PERIODS["after"][1])
    assert a["result"] == b
    assert b["evidence"][1]["delta_pp"] == pytest.approx(-25)
