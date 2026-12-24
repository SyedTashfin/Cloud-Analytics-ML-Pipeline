"""Operator batch parity, fail-closed boundaries and actual local Spark execution."""
from datetime import date
import json
import errno
import os
from pathlib import Path
import stat
import shutil
import signal
import subprocess
import sys
import time

import pytest

from clickstream.investigation import packs
from clickstream.investigation.batch import (
    BatchError, run_batch, verify_bundle, verify_bundle_source,
)
from clickstream.investigation.registry import canonical_sha256

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import investigation_batch as cli  # noqa: E402


def registry(count):
    return {f"case-{i:02}": {
        "id": f"case-{i:02}", "source": "synthetic",
        "metric": "session_conversion_daypart_v1", "fixture_id": f"v2-{i % 12 + 1:02}",
    } for i in reversed(range(count))}


def rehash(bundle):
    bundle["bundle_sha256"] = canonical_sha256({k: v for k, v in bundle.items() if k != "bundle_sha256"})


@pytest.mark.parametrize("count", [3, 16])
def test_synthetic_batch_parity_and_repeatability(count):
    definitions = registry(count)
    # Include explicit abstained fixture and non-sorted operator order.
    definitions[next(iter(definitions))]["fixture_id"] = "v2-12"
    result = run_batch(definitions, project_root=ROOT)
    assert [p["definition"]["id"] for p in result["packs"]] == list(definitions)
    assert result["packs"] == [
        packs.build_pack(d, project_root=ROOT) for d in definitions.values()
    ]
    assert any(p["result"]["status"] == "abstained" for p in result["packs"])
    assert verify_bundle(result, registry=definitions)["valid"]
    assert run_batch(definitions, project_root=ROOT) == result
    assert verify_bundle_source(result, definitions, project_root=ROOT)["verification"] == "source"


@pytest.mark.parametrize("mutation", [
    lambda b: b.update(extra=True),
    lambda b: b.update(schema_version=True),
    lambda b: b["registry_definition_hashes"].reverse(),
    lambda b: b["packs"].reverse(),
    lambda b: b["packs"].pop(),
    lambda b: b["registry_definition_hashes"].pop(),
    lambda b: b["packs"].__setitem__(1, b["packs"][0]),
    lambda b: b["packs"][0]["snapshot"].update(row_count=1),
])
def test_bundle_tampering(mutation):
    bundle = run_batch(registry(3), project_root=ROOT)
    mutation(bundle)
    rehash(bundle)
    with pytest.raises(BatchError):
        verify_bundle(bundle)


def test_registry_contract_mismatch():
    definitions = registry(3)
    bundle = run_batch(definitions, project_root=ROOT)
    with pytest.raises(BatchError):
        verify_bundle(bundle, registry=dict(reversed(list(definitions.items()))))
    with pytest.raises(BatchError):
        verify_bundle(bundle, expected_bundle_sha256="b" * 64)


@pytest.mark.parametrize("definitions", [
    {}, registry(17), {"other": registry(1)["case-00"]},
    {"case-00": {**registry(1)["case-00"], "path": "/private"}},
])
def test_invalid_registry(definitions):
    with pytest.raises(BatchError, match="registry_refused"):
        run_batch(definitions, project_root=ROOT)


def test_cli_roundtrip_private_no_overwrite(tmp_path):
    definitions = registry(3)
    regfile = tmp_path / "registry.json"
    regfile.write_text(json.dumps({"registry_version": 1, "investigations": list(definitions.values())}))
    outfile = tmp_path / "bundle.json"
    command = [sys.executable, str(ROOT / "scripts" / "investigation_batch.py")]
    process = subprocess.run(command + ["run", "--registry", str(regfile), "--output", str(outfile)],
                             capture_output=True, check=True)
    assert outfile.read_bytes() == process.stdout
    assert stat.S_IMODE(outfile.stat().st_mode) == 0o600
    first = outfile.read_bytes()
    check = subprocess.run(command + ["verify", str(outfile), "--check-source", "--registry", str(regfile)],
                           capture_output=True, check=True)
    assert json.loads(check.stdout)["verification"] == "source"
    second = subprocess.run(command + ["run", "--registry", str(regfile), "--output", str(outfile)],
                            capture_output=True)
    assert second.returncode == 2 and second.stdout == b""
    assert json.loads(second.stderr)["error"] == "export_exists"
    assert outfile.read_bytes() == first
    link = tmp_path / "link"
    link.symlink_to(outfile)
    with pytest.raises(BatchError):
        cli.read_bundle_file(link)


def test_timeout_and_output_limit(tmp_path, monkeypatch):
    worker = tmp_path / "fake_worker.py"
    worker.write_text("import time; time.sleep(10)\n")
    monkeypatch.setattr(cli, "WORKER", worker)
    with pytest.raises(BatchError, match="batch_timeout"):
        cli.run_bounded(registry(1), timeout=0.1)
    worker.write_text("print('x' * 262145)\n")
    with pytest.raises(BatchError, match="bundle_too_large"):
        cli.run_bounded(registry(1), timeout=2)


@pytest.mark.parametrize("sig", [signal.SIGINT, signal.SIGTERM])
def test_interrupted_cli_kills_process_group_and_reaps_worker(tmp_path, sig):
    marker = tmp_path / "pids.json"
    worker = tmp_path / "fake_worker.py"
    worker.write_text(
        "import json, os, subprocess, sys, time\n"
        "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(120)'])\n"
        f"open({str(marker)!r}, 'w').write(json.dumps([os.getpid(), child.pid]))\n"
        "time.sleep(120)\n"
    )
    regfile = tmp_path / "registry.json"
    regfile.write_text(json.dumps({"registry_version": 1, "investigations": list(registry(1).values())}))
    outfile = tmp_path / "must-not-exist.json"
    wrapper = tmp_path / "wrapper.py"
    wrapper.write_text(
        f"import sys; sys.path.insert(0, {str(ROOT / 'scripts')!r})\n"
        "from pathlib import Path\n"
        "import investigation_batch as batch\n"
        f"batch.WORKER = Path({str(worker)!r})\n"
        "raise SystemExit(batch.main())\n"
    )
    parent = subprocess.Popen(
        [sys.executable, str(wrapper), "run", "--registry", str(regfile), "--output", str(outfile)],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    )
    pids = []
    try:
        until = time.monotonic() + 8
        while not pids and time.monotonic() < until:
            try:
                pids = json.loads(marker.read_text())
            except (OSError, ValueError):
                time.sleep(0.03)
        assert len(pids) == 2, "fake worker did not launch"
        parent.send_signal(sig)
        stdout, stderr = parent.communicate(timeout=6)
        assert parent.returncode == 2 and stdout == b""
        assert json.loads(stderr)["error"] == "batch_interrupted"
        assert not outfile.exists()

        def running(pid):
            result = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)],
                                    capture_output=True, text=True)
            return result.returncode == 0 and not result.stdout.strip().startswith("Z")

        until = time.monotonic() + 3
        while any(running(pid) for pid in pids) and time.monotonic() < until:
            time.sleep(0.03)
        assert not any(running(pid) for pid in pids)
        # Direct worker is our child via CLI and must be fully reaped.
        with pytest.raises(ProcessLookupError):
            os.kill(pids[0], 0)
    finally:
        if parent.poll() is None:
            parent.kill()
            parent.communicate()
        # Emergency test cleanup only; normal path has already killed group.
        if pids:
            try:
                os.killpg(pids[0], signal.SIGKILL)
            except ProcessLookupError:
                pass


def test_directory_fsync_failure_retains_complete_no_replace_export(tmp_path, monkeypatch):
    destination = tmp_path / "bundle.json"
    encoded = b'{"a":1}\n'
    def fail(_fd):
        raise OSError(errno.EIO, "PRIVATE ERROR")
    monkeypatch.setattr(cli, "_sync_directory", fail)
    with pytest.raises(BatchError, match="^publication_uncertain$"):
        cli.export_bundle(destination, encoded)
    assert destination.read_bytes() == encoded
    assert stat.S_IMODE(destination.stat().st_mode) == 0o600
    assert list(tmp_path.iterdir()) == [destination]
    with pytest.raises(BatchError, match="^export_exists$"):
        cli.export_bundle(destination, b"other")
    assert destination.read_bytes() == encoded


def test_termination_handler_restored_on_interrupt(monkeypatch, capsys):
    old = signal.getsignal(signal.SIGTERM)
    def interrupted(_args):
        raise KeyboardInterrupt
    monkeypatch.setattr(cli, "_dispatch", interrupted)
    assert cli.main(["run", "--registry", "unused"]) == 2
    assert signal.getsignal(signal.SIGTERM) == old
    assert json.loads(capsys.readouterr().err)["error"] == "batch_interrupted"


def test_remote_environment_is_scrubbed(tmp_path, monkeypatch):
    for name in ("SPARK_REMOTE", "SPARK_CONNECT_MODE_ENABLED", "PYSPARK_SUBMIT_ARGS",
                 "SPARK_CONF_DIR", "PYSPARK_GATEWAY_PORT", "PYSPARK_GATEWAY_SECRET", "OPENAI_API_KEY"):
        monkeypatch.setenv(name, "untrusted")
    env = cli._environment(str(tmp_path))
    assert not set(env) & {"SPARK_REMOTE", "SPARK_CONNECT_MODE_ENABLED", "PYSPARK_SUBMIT_ARGS",
                           "SPARK_CONF_DIR", "PYSPARK_GATEWAY_PORT", "PYSPARK_GATEWAY_SECRET", "OPENAI_API_KEY"}
    assert env["HOME"] == str(tmp_path)
    assert env["SPARK_LOCAL_IP"] == "127.0.0.1"
    assert cli.run_bounded(registry(1))["packs"]


def test_reject_malformed_bundle_files(tmp_path):
    file = tmp_path / "bundle.json"
    for content in ('{"x":1,"x":2}', '{"x":NaN}', '{"x":1e9999}', " " * 262145):
        file.write_text(content)
        with pytest.raises(BatchError):
            cli.read_bundle_file(file)


def test_real_local_batch_and_change_guard(tmp_path, monkeypatch):
    sql = pytest.importorskip("pyspark.sql")
    T = pytest.importorskip("pyspark.sql.types")
    monkeypatch.setenv("PYSPARK_PYTHON", sys.executable)
    spark = (sql.SparkSession.builder.master("local[2]").appName("batch-test")
             .config("spark.ui.enabled", "false")
             .config("spark.driver.host", "127.0.0.1")
             .config("spark.driver.bindAddress", "127.0.0.1")
             .config("spark.sql.warehouse.dir", str(tmp_path / "warehouse"))
             .getOrCreate())
    spark.sparkContext.setLogLevel("ERROR")
    schema = T.StructType([
        T.StructField("user_session", T.StringType()), T.StructField("session_date", T.DateType()),
        T.StructField("hour_of_day", T.IntegerType()), T.StructField("purchase_in_session", T.IntegerType()),
        T.StructField("num_purchases", T.LongType()),
    ])
    rows = []
    for day, n in [(date(2026, 1, 1), 6), (date(2026, 1, 8), 3), (date(2026, 1, 15), 9)]:
        for hour in (8, 16):
            for i in range(12):
                converted = int(i < n)
                rows.append((f"PRIVATE-{day}-{hour}-{i}", day, hour, converted, converted))
    target = tmp_path / "data" / "processed" / "session_features"
    definitions = registry(1)
    for key, before, after in (("local-a", "2026-01-01", "2026-01-08"),
                               ("local-b", "2026-01-08", "2026-01-15")):
        definitions[key] = {"id": key, "metric": "session_conversion_daypart_v1",
                            "source": "local_session_features",
                            "periods": {"before": [before, before], "after": [after, after]}}
    try:
        spark.createDataFrame(rows, schema=schema).write.parquet(str(target))
        bundle = run_batch(definitions, project_root=tmp_path, spark=spark)
        assert bundle["packs"] == [packs.build_pack(d, project_root=tmp_path, spark=spark)
                                   for d in definitions.values()]
        assert "PRIVATE-" not in json.dumps(bundle)
        assert str(tmp_path) not in json.dumps(bundle)
        assert verify_bundle_source(bundle, definitions, project_root=tmp_path, spark=spark)["valid"]
        # Exercise the actual fixed worker with its own local Spark owner, not
        # only the core API attached to this test's existing session.
        shutil.copytree(ROOT / "src", tmp_path / "src")
        shutil.copytree(ROOT / "scripts", tmp_path / "scripts")
        regfile = tmp_path / "operator.json"
        regfile.write_text(json.dumps({"registry_version": 1,
                                       "investigations": list(definitions.values())}))
        command = [sys.executable, str(tmp_path / "scripts" / "investigation_batch.py"),
                   "run", "--registry", str(regfile)]
        result = subprocess.run(command, capture_output=True, check=True, timeout=90)
        assert json.loads(result.stdout) == bundle
        original = packs.build_pack
        seen = []

        def changed(definition, **kwargs):
            result = original(definition, **kwargs)
            seen.append(definition["id"])
            if definition["id"] == "local-a":
                (target / "_source_change").write_text("changed")
            return result

        monkeypatch.setattr(packs, "build_pack", changed)
        with pytest.raises(BatchError, match="batch_source_changed"):
            run_batch(definitions, project_root=tmp_path, spark=spark)
        assert "local-b" not in seen
    finally:
        spark.stop()
