"""Opt-in local registry routes; no actual model, upload, export or public service."""
from __future__ import annotations

from contextlib import contextmanager
from datetime import date
import http.client
import json
import shutil
from pathlib import Path
import sys
from threading import Event, Thread

import pytest

pytest.importorskip("mcp")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

from scripts import serve_investigation as web  # noqa: E402
from scripts import serve_investigation_mcp as adapter  # noqa: E402
from clickstream.investigation.packs import build_pack  # noqa: E402

SECRET = "PRIVATE-REGISTRY-TITLE"
DEFINITIONS = [
    {"id": "sample", "metric": "session_conversion_daypart_v1", "source": "synthetic",
     "fixture_id": "v2-05", "title": SECRET},
    {"id": "unsafe", "metric": "session_conversion_daypart_v1", "source": "synthetic",
     "fixture_id": "v2-10"},
]


@contextmanager
def serve(tmp_path, enabled=True):
    static = tmp_path / "dist"
    static.mkdir()
    (static / "index.html").write_text("hello", encoding="utf-8")
    registry = tmp_path / "private-registry.json"
    registry.write_text(json.dumps({"registry_version": 1, "investigations": DEFINITIONS}))
    with web.InvestigationServer(
        0, static_root=static, registry_path=registry if enabled else None
    ) as server:
        assert server.server_address[0] == "127.0.0.1"
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield server, registry
        finally:
            server.shutdown()
            thread.join(timeout=3)


def request(server, method, path, body=None, headers=None):
    connection = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=100)
    try:
        connection.request(method, path, body=body, headers=headers or {})
        response = connection.getresponse()
        return response.status, response.read(), dict(response.getheaders())
    finally:
        connection.close()


def post(server, payload, headers=None):
    return request(server, "POST", "/api/registered-investigation", json.dumps(payload),
                   {"Content-Type": "application/json", **(headers or {})})


def test_default_registry_routes_disabled(tmp_path):
    with serve(tmp_path, enabled=False) as (server, _):
        assert request(server, "GET", "/api/registry")[0] == 404
        assert post(server, {"investigation_id": "sample"})[0] == 404


def test_actual_registry_http_frozen_and_cli_equivalent(tmp_path):
    with serve(tmp_path) as (server, registry):
        code, raw, headers = request(server, "GET", "/api/registry")
        assert code == 200 and "Access-Control-Allow-Origin" not in headers
        assert json.loads(raw)["local_available"] is True
        assert SECRET.encode() not in raw and str(registry).encode() not in raw
        assert [d["id"] for d in json.loads(raw)["investigations"]] == ["sample", "unsafe"]
        registry.write_text("{}")
        for entry in DEFINITIONS:
            code, raw, headers = post(server, {"investigation_id": entry["id"]})
            assert code == 200, raw
            assert json.loads(raw) == build_pack(entry, project_root=ROOT)
            assert SECRET.encode() not in raw and str(registry).encode() not in raw
            assert b'"rows"' not in raw and b'"session_id"' not in raw
            assert headers["Cache-Control"] == "no-store"
        assert sorted(path.name for path in tmp_path.iterdir()) == ["dist", "private-registry.json"]
        assert list((tmp_path / "dist").iterdir()) == [tmp_path / "dist" / "index.html"]


@pytest.mark.parametrize("payload", [
    {"investigation_id": SECRET}, {"investigation_id": "sample", "path": SECRET},
    {"investigation_id": ["sample"]}, {"investigation_id": "sample", "mode": "multi"},
    {"case_id": "v2-05", "mode": "baseline"}, {}, ["sample"], None,
])
def test_bad_registry_requests(tmp_path, payload):
    with serve(tmp_path) as (server, _):
        code, raw, _ = post(server, payload)
        assert code == 400
        assert SECRET.encode() not in raw


def test_request_boundary_and_shared_lock(tmp_path):
    with serve(tmp_path) as (server, _):
        assert request(server, "GET", "/api/registry", headers={"Host": "evil.invalid"})[0] == 403
        assert request(server, "GET", "/api/registry", headers={"Origin": "https://evil.invalid"})[0] == 403
        assert post(server, {"investigation_id": "sample"}, {"Sec-Fetch-Site": "cross-site"})[0] == 403
        assert post(server, {"investigation_id": "sample"}, {"Content-Type": "text/plain"})[0] == 415
        assert request(server, "POST", "/api/registered-investigation",
                       '{"investigation_id":"sample","investigation_id":"unsafe"}',
                       {"Content-Type": "application/json"})[0] == 400
        assert request(server, "POST", "/api/registered-investigation", "x" * 2049,
                       {"Content-Type": "application/json"})[0] == 413
        assert request(server, "POST", "/api/registered-investigation", "{}",
                       {"Content-Type": "application/json", "Transfer-Encoding": "chunked"})[0] == 400
        assert post(server, {"investigation_id": "sample"},
                    {"Origin": f"http://127.0.0.1:{server.server_port}",
                     "Sec-Fetch-Site": "same-origin"})[0] == 200
        server.run_lock.acquire()
        try:
            assert post(server, {"investigation_id": "sample"})[0] == 409
        finally:
            server.run_lock.release()


def test_actual_concurrency_and_runtime_error_are_sanitized(tmp_path, monkeypatch):
    begun, release = Event(), Event()
    def blocked(_definition):
        begun.set()
        release.wait(5)
        raise adapter.AdapterError(SECRET)
    monkeypatch.setattr(adapter, "run_registered", blocked)
    with serve(tmp_path) as (server, _):
        results = []
        thread = Thread(target=lambda: results.append(post(server, {"investigation_id": "sample"})))
        thread.start()
        try:
            assert begun.wait(2)
            assert post(server, {"investigation_id": "unsafe"})[0] == 409
            assert request(server, "POST", "/api/run", json.dumps({"case_id": "v2-05", "mode": "baseline"}),
                           {"Content-Type": "application/json"})[0] == 409
        finally:
            release.set()
            thread.join(5)
        assert results[0][0] == 500 and SECRET.encode() not in results[0][1]
        monkeypatch.setattr(adapter, "run_registered",
                            lambda _: (_ for _ in ()).throw(adapter.AdapterError("comparison_timeout")))
        code, raw, _ = post(server, {"investigation_id": "sample"})
        assert code == 504 and json.loads(raw) == {"error": "investigation_timeout"}


def test_registered_local_source_actual_spark(tmp_path, monkeypatch):
    sql = pytest.importorskip("pyspark.sql")
    T = pytest.importorskip("pyspark.sql.types")
    monkeypatch.setenv("PYSPARK_PYTHON", sys.executable)
    clone = tmp_path / "synthetic-project"
    shutil.copytree(ROOT / "src", clone / "src")
    shutil.copytree(ROOT / "scripts", clone / "scripts")
    monkeypatch.setattr(adapter, "PACK_WORKER", clone / "scripts" / adapter.PACK_WORKER.name)
    definition = {
        "id": "local", "metric": "session_conversion_daypart_v1",
        "source": "local_session_features",
        "periods": {"before": ["2026-01-01", "2026-01-01"],
                    "after": ["2026-01-08", "2026-01-08"]},
    }
    monkeypatch.setattr(sys.modules[__name__], "DEFINITIONS", [definition])
    spark = (sql.SparkSession.builder.master("local[2]").appName("registry-http-test")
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
                rows.append((f"{SECRET}-{day}-{hour}-{i}", day, hour, converted, converted))
    try:
        target = clone / "data" / "processed" / "session_features"
        spark.createDataFrame(rows, schema=schema).write.parquet(str(target))
    finally:
        spark.stop()
    with serve(tmp_path) as (server, _):
        code, raw, _ = post(server, {"investigation_id": "local"})
        assert code == 200, raw
        pack = json.loads(raw)
        assert pack["result"]["source"] == "local_session_features"
        assert pack["result"]["evidence"][1]["delta_pp"] == pytest.approx(-25)
        assert pack["snapshot"]["row_count"] == 48
        assert SECRET.encode() not in raw and str(clone).encode() not in raw
        assert b'"rows"' not in raw and b'"session_id"' not in raw
