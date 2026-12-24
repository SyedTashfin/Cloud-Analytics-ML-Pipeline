"""Experimental large evidence CLI boundaries and real synthetic Spark integration."""
from __future__ import annotations

import errno
import json
import os
from pathlib import Path
import shutil
import signal
import stat
import subprocess
import sys
import time

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "investigation_large.py"
sys.path.insert(0, str(ROOT / "scripts"))
import investigation_large as cli  # noqa: E402

SECRET = "PRIVATE-MARKER"
DEFINITION = {
    "id": "large-local", "metric": "session_conversion_daypart_v1",
    "source": "local_session_features",
    "periods": {"before": ["2026-01-01", "2026-01-01"],
                "after": ["2026-01-08", "2026-01-08"]},
}


def write_registry(path):
    path.write_text(json.dumps({"registry_version": 1, "investigations": [
        DEFINITION,
        {"id": "synthetic", "source": "synthetic", "metric": DEFINITION["metric"], "fixture_id": "v2-01"},
    ]}))


def test_registry_and_arguments_fail_closed(tmp_path):
    registry = tmp_path / "registry.json"
    write_registry(registry)
    for args, reason in [
        (["run", "--registry", str(registry), "--investigation", SECRET], "unknown_investigation"),
        (["run", "--registry", str(registry), "--investigation", "synthetic"], "local_source_required"),
        (["run", "--registry", str(registry), "--investigation", "large-local", "--path", SECRET],
         "invalid_arguments"),
        (["verify", SECRET, "--expected-sha256", SECRET], "invalid_expected_digest"),
        (["verify", SECRET, "--registry", str(registry)], "invalid_arguments"),
        (["verify", SECRET, "--check-source"], "invalid_arguments"),
    ]:
        result = subprocess.run([sys.executable, str(SCRIPT), *args], capture_output=True, timeout=5)
        assert result.returncode == 2 and result.stdout == b""
        assert json.loads(result.stderr)["error"] == reason
        assert SECRET.encode() not in result.stderr


@pytest.mark.parametrize("body", ['{"x":1,"x":2}', '{"x":NaN}', '{"x":1e9999}', '[]', '"text"'])
def test_child_json_validation(body):
    with pytest.raises(cli.LargeCliError, match="^invalid_pack_json$"):
        cli._parse(body.encode())


def test_fake_worker_failures_and_output_cap(tmp_path, monkeypatch):
    worker = tmp_path / "fake_worker.py"
    monkeypatch.setattr(cli, "WORKER", worker)
    worker.write_text(f"import sys; print({SECRET!r},file=sys.stderr); sys.exit(1)")
    with pytest.raises(cli.LargeCliError, match="^worker_refused$"):
        cli.run_bounded(DEFINITION, timeout=2)
    worker.write_text("import time; time.sleep(120)")
    with pytest.raises(cli.LargeCliError, match="^investigation_timeout$"):
        cli.run_bounded(DEFINITION, timeout=.1)
    worker.write_text("print('x' * 65537)")
    with pytest.raises(cli.LargeCliError, match="^pack_too_large$"):
        cli.run_bounded(DEFINITION, timeout=2)
    worker.write_text(f"print({SECRET!r})")
    with pytest.raises(cli.LargeCliError, match="^invalid_pack_json$"):
        cli.run_bounded(DEFINITION, timeout=2)


def test_child_environment_scrubbed(tmp_path, monkeypatch):
    for name in ("SPARK_REMOTE", "PYSPARK_GATEWAY_SECRET", "OPENAI_API_KEY", "SPARK_CONF_DIR", "PYTHONPATH"):
        monkeypatch.setenv(name, SECRET)
        assert name not in cli._environment(str(tmp_path))
    env = cli._environment(str(tmp_path))
    assert env["SPARK_LOCAL_IP"] == "127.0.0.1" and env["HOME"] == str(tmp_path)


@pytest.mark.parametrize("sig", [signal.SIGINT, signal.SIGTERM])
def test_interrupt_kills_worker_and_descendant(tmp_path, sig):
    marker = tmp_path / "pids.json"
    worker = tmp_path / "fake_worker.py"
    worker.write_text(
        "import json, os, subprocess, sys, time\n"
        "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(120)'])\n"
        f"open({str(marker)!r},'w').write(json.dumps([os.getpid(),child.pid]))\n"
        "time.sleep(120)\n"
    )
    registry = tmp_path / "registry.json"
    write_registry(registry)
    wrapper = tmp_path / "wrapper.py"
    wrapper.write_text(
        f"import sys; sys.path.insert(0,{str(ROOT / 'scripts')!r})\n"
        "from pathlib import Path\nimport investigation_large as cli\n"
        f"cli.WORKER = Path({str(worker)!r})\nraise SystemExit(cli.main())\n"
    )
    output = tmp_path / "out.json"
    parent = subprocess.Popen([sys.executable, str(wrapper), "run", "--registry", str(registry),
                               "--investigation", "large-local", "--output", str(output)],
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    pids = []
    try:
        until = time.monotonic() + 8
        while not pids and time.monotonic() < until:
            try:
                pids = json.loads(marker.read_text())
            except (OSError, ValueError):
                time.sleep(.03)
        assert len(pids) == 2
        parent.send_signal(sig)
        stdout, stderr = parent.communicate(timeout=6)
        assert parent.returncode == 2 and not stdout
        assert json.loads(stderr)["error"] == "investigation_interrupted"
        assert not output.exists()
        def running(pid):
            result = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True)
            return result.returncode == 0 and not result.stdout.strip().startswith("Z")
        until = time.monotonic() + 3
        while any(running(pid) for pid in pids) and time.monotonic() < until:
            time.sleep(.03)
        assert not any(running(pid) for pid in pids)
        with pytest.raises(ProcessLookupError):
            os.kill(pids[0], 0)
    finally:
        if parent.poll() is None:
            parent.kill()
            parent.communicate()
        if pids:
            try:
                os.killpg(pids[0], signal.SIGKILL)
            except ProcessLookupError:
                pass


def test_private_no_replace_and_publication_uncertainty(tmp_path, monkeypatch):
    out = tmp_path / "private.json"
    raw = b'{"value":1}\n'
    cli.export_pack(out, raw)
    assert out.read_bytes() == raw and stat.S_IMODE(out.stat().st_mode) == 0o600
    with pytest.raises(cli.LargeCliError, match="^export_exists$"):
        cli.export_pack(out, b"other")
    assert out.read_bytes() == raw
    link = tmp_path / "link.json"
    link.symlink_to(out)
    with pytest.raises(cli.LargeCliError, match="^export_exists$"):
        cli.export_pack(link, b"other")
    uncertain = tmp_path / "uncertain.json"
    def fail(_fd):
        raise OSError(errno.EIO, SECRET)
    monkeypatch.setattr(cli, "_sync_directory", fail)
    with pytest.raises(cli.LargeCliError, match="^publication_uncertain$"):
        cli.export_pack(uncertain, raw)
    assert uncertain.read_bytes() == raw
    assert not any(path.name.startswith(".large-evidence-") for path in tmp_path.iterdir())


def test_real_25600_rows_cli_source_verification_and_mutation(tmp_path, monkeypatch):
    sql = pytest.importorskip("pyspark.sql")
    F = pytest.importorskip("pyspark.sql.functions")
    pytest.importorskip("clickstream.investigation.large_packs")
    monkeypatch.setenv("PYSPARK_PYTHON", sys.executable)
    clone = tmp_path / "synthetic-project"
    shutil.copytree(ROOT / "src", clone / "src")
    shutil.copytree(ROOT / "scripts", clone / "scripts")
    target = clone / "data" / "processed" / "session_features"
    registry = tmp_path / "registry.json"
    write_registry(registry)
    spark = (sql.SparkSession.builder.master("local[2]").appName("large-cli-test")
             .config("spark.ui.enabled", "false")
             .config("spark.driver.host", "127.0.0.1")
             .config("spark.driver.bindAddress", "127.0.0.1")
             .config("spark.sql.shuffle.partitions", "2")
             .config("spark.sql.warehouse.dir", str(tmp_path / "warehouse"))
             .getOrCreate())
    spark.sparkContext.setLogLevel("ERROR")
    def write(mutated=False):
        frame = spark.range(25_600)
        day = F.when(F.col("id") < 12800, "2026-01-01").otherwise("2026-01-08")
        label = F.when(
            F.when(F.col("id") < 12800, F.col("id") % 8 < 4)
            .otherwise(F.col("id") % 8 < 2), 1
        ).otherwise(0)
        if mutated:
            label = F.when(F.col("id") == 0, 0).otherwise(label)
        result = frame.select(
            F.concat(F.lit(SECRET), F.col("id")).alias("user_session"),
            F.to_date(day).alias("session_date"),
            F.when(F.col("id") % 2 == 0, 8).otherwise(16).cast("int").alias("hour_of_day"),
            label.cast("int").alias("purchase_in_session"),
            label.cast("long").alias("num_purchases"),
        )
        result.write.mode("overwrite").parquet(str(target))
    cmd = [sys.executable, str(clone / "scripts" / SCRIPT.name)]
    out = tmp_path / "large.json"
    try:
        write()
        result = subprocess.run(cmd + ["run", "--registry", str(registry), "--investigation",
                                       DEFINITION["id"], "--output", str(out)],
                                capture_output=True, timeout=190)
        assert result.returncode == 0, result.stderr
        assert result.stderr == b"" and secret_absent(result.stdout, clone)
        assert out.read_bytes() == result.stdout
        pack = json.loads(result.stdout)
        assert pack["schema_version"] == 2
        comp = pack["result"]["evidence"][1]
        assert comp["before"]["numerator"] == 6400 and comp["after"]["numerator"] == 3200
        assert comp["before"]["denominator"] == comp["after"]["denominator"] == 12800
        assert comp["delta_pp"] == pytest.approx(-25)
        verify = subprocess.run(cmd + ["verify", str(out), "--expected-sha256", pack["pack_sha256"]],
                                capture_output=True, timeout=5)
        assert verify.returncode == 0 and json.loads(verify.stdout)["verification"] == "offline"
        verify = subprocess.run(cmd + ["verify", str(out), "--check-source", "--registry", str(registry)],
                                capture_output=True, timeout=190)
        assert verify.returncode == 0, verify.stderr
        assert json.loads(verify.stdout)["verification"] == "source"
        write(mutated=True)
        changed = subprocess.run(cmd + ["verify", str(out), "--check-source", "--registry", str(registry)],
                                 capture_output=True, timeout=190)
        assert changed.returncode == 2 and not changed.stdout
        assert json.loads(changed.stderr)["error"] == "source_mismatch"
    finally:
        spark.stop()


def secret_absent(raw: bytes, clone: Path) -> bool:
    return all(value not in raw for value in (SECRET.encode(), str(clone).encode(), b'"session_id"', b'"rows"'))
