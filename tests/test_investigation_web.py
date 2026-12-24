"""Loopback HTTP boundary and immutable replay; never invoke a live model."""

from __future__ import annotations

from contextlib import contextmanager
import hashlib
import http.client
import json
from pathlib import Path
import sys
from threading import Event, Thread

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts import export_investigation_replay as exporter  # noqa: E402
from scripts import serve_investigation as web  # noqa: E402


@contextmanager
def running_server(tmp_path):
    static = tmp_path / "dist"
    static.mkdir()
    (static / "index.html").write_text("hello", encoding="utf-8")
    (static / "assets").mkdir()
    (static / "assets" / "bundle.js").write_text(
        "console.log('test')", encoding="utf-8"
    )
    outside = tmp_path / "secret.js"
    outside.write_text("private-test-file", encoding="utf-8")
    (static / "escape.js").symlink_to(outside)
    with web.InvestigationServer(0, static_root=static) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield server.server_port
        finally:
            server.shutdown()
            thread.join(timeout=3)


def request(port, method, path, body=None, headers=None):
    client = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        client.request(method, path, body=body, headers=headers or {})
        response = client.getresponse()
        return response.status, response.read(), dict(response.getheaders())
    finally:
        client.close()


def post(port, case_id="v2-05", mode="baseline", headers=None):
    return request(
        port,
        "POST",
        "/api/run",
        json.dumps({"case_id": case_id, "mode": mode}),
        headers={"Content-Type": "application/json", **(headers or {})},
    )


def test_loopback_static_scenarios_and_baseline(tmp_path):
    with running_server(tmp_path) as port:
        code, content, headers = request(port, "GET", "/")
        assert (code, content) == (200, b"hello")
        assert (
            headers["X-Content-Type-Options"] == "nosniff"
            and "frame-ancestors 'none'" in headers["Content-Security-Policy"]
        )
        assert "Access-Control-Allow-Origin" not in headers
        assert request(port, "GET", "/assets/bundle.js")[0] == 200
        code, content, _ = request(port, "GET", "/api/scenarios")
        assert code == 200
        scenarios = json.loads(content)
        assert (
            scenarios["default_mode"] == "baseline"
            and scenarios["local_available"] is True
        )
        assert len(scenarios["scenarios"]) == 12
        code, content, _ = post(port)
        assert code == 200
        report = json.loads(content)
        assert report["case_id"] == "v2-05" and report["mode"] == "baseline"
        assert report["status"] == "verified" and report["execution"] == "local_live"
        assert (
            report["published_claim_origin"] == "deterministic_reference"
            and report["workers"] == []
        )
        assert report["telemetry"]["model_calls"] == 0
        comparison = report["evidence"][1]
        assert comparison["before"]["rate"] == pytest.approx(0.41)
        assert comparison["after"]["rate"] == pytest.approx(0.22)
        assert comparison["delta_pp"] == pytest.approx(-19.0)
        assert report["periods"] is not None and b'"rows"' not in content


@pytest.mark.parametrize("case_id", ["v2-09", "v2-10", "v2-11", "v2-12"])
def test_live_agent_mode_quality_gate_short_circuits_without_model(
    case_id, tmp_path, monkeypatch
):
    from clickstream.investigation import orchestration

    def no_dispatch(*args, **kwargs):
        pytest.fail("model worker dispatched despite invalid quality")

    monkeypatch.setattr(orchestration, "_run_process", no_dispatch)
    with running_server(tmp_path) as port:
        code, content, _ = post(port, case_id, "multi")
        assert code == 200
        report = json.loads(content)
        assert report["status"] == "abstained" and report["periods"] is None
        assert report["workers"] == [] and report["telemetry"]["model_calls"] == 0
        assert report["deterministic_gate_abstention"] is True
        assert set(report["evidence"][0]) == {"kind", "evidence_id", "valid", "issues"}
        assert set(report["evidence"][1]) == {"kind", "evidence_id", "status", "reason"}
        assert {claim["field"] for claim in report["claims"]} == {"valid", "status"}


def test_host_origin_and_static_path_boundaries(tmp_path):
    with running_server(tmp_path) as port:
        assert (
            request(port, "GET", "/api/scenarios", headers={"Host": "evil.example"})[0]
            == 403
        )
        assert post(port, headers={"Origin": "https://evil.example"})[0] == 403
        assert (
            post(
                port,
                headers={
                    "Origin": f"http://127.0.0.1:{port}",
                    "Sec-Fetch-Site": "same-origin",
                },
            )[0]
            == 200
        )
        assert post(port, headers={"Sec-Fetch-Site": "cross-site"})[0] == 403
        for path in (
            "/../secret.js",
            "/%2e%2e/secret.js",
            "/escape.js",
            "/api/scenarios?key=private",
            "/reports/investigation/v2/live-qwen2.5-3b.json",
        ):
            code, content, _ = request(port, "GET", path)
            assert code == 404 and b"private-test-file" not in content
        assert request(port, "OPTIONS", "/api/run")[0] == 405
        assert request(port, "DELETE", "/api/run")[0] == 405


def test_bad_oversized_and_duplicate_json_payloads_are_refused(tmp_path):
    with running_server(tmp_path) as port:
        for body in (
            b'{"case_id":"v2-05","mode":"baseline","prompt":"SECRET"}',
            b'{"case_id":"v2-05","case_id":"v2-06","mode":"baseline"}',
            b'{"case_id":"v2-05"}',
            b'{"case_id":"case-01","mode":"baseline"}',
            b'{"case_id":"v2-05","mode":[]}',
            b'{"case_id":NaN,"mode":"baseline"}',
            b"\xff",
        ):
            code, content, _ = request(
                port, "POST", "/api/run", body, {"Content-Type": "application/json"}
            )
            assert code == 400 and b"SECRET" not in content
        assert (
            request(
                port,
                "POST",
                "/api/run",
                b"x" * 2049,
                {"Content-Type": "application/json"},
            )[0]
            == 413
        )
        assert (
            request(port, "POST", "/api/run", b"{}", {"Content-Type": "text/plain"})[0]
            == 415
        )
        assert (
            request(
                port,
                "POST",
                "/api/run",
                b"{}",
                {"Content-Type": "application/json", "Transfer-Encoding": "chunked"},
            )[0]
            == 400
        )
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        try:
            conn.putrequest("POST", "/api/run")
            conn.putheader("Content-Type", "application/json")
            conn.putheader("Content-Length", "2")
            conn.putheader("Content-Length", "2")
            conn.endheaders(b"{}")
            response = conn.getresponse()
            assert response.status == 400
            response.read()
        finally:
            conn.close()


def test_only_one_run_and_server_error_is_sanitized(tmp_path, monkeypatch):
    entered, release = Event(), Event()
    original = web.run_live

    def delayed(case_id, mode):
        entered.set()
        assert release.wait(5)
        return original(case_id, mode)

    monkeypatch.setattr(web, "run_live", delayed)
    with running_server(tmp_path) as port:
        replies = []
        thread = Thread(target=lambda: replies.append(post(port)), daemon=True)
        thread.start()
        try:
            assert entered.wait(3)
            assert post(port)[0] == 409
        finally:
            release.set()
            thread.join(timeout=5)
        assert replies[0][0] == 200

        def fail(*args):
            raise RuntimeError("SECRET_WORKER_TRACE")

        monkeypatch.setattr(web, "run_live", fail)
        code, content, _ = post(port)
        assert code == 500 and json.loads(content) == {"error": "investigation_failed"}
        assert b"SECRET" not in content


def test_worker_error_report_does_not_expose_raw_prose_or_incomplete_metrics():
    case = web.frozen_cases()[4]
    result = {
        "status": "abstained",
        "reason": "worker_error",
        "claims": [],
        "workers": [
            {
                "role": "single",
                "status": "error",
                "reason_code": "SECRET_WORKER_TRACE",
                "raw_output": "SECRET_OUTPUT",
                "evidence_ids": [],
                "selected_evidence_ids": [],
                "tool_trace": [],
                "model_calls": 1,
            }
        ],
    }
    report = web.build_public_report(
        case, "single", result, execution="local_live", telemetry={"model_calls": 1}
    )
    assert report["status"] == "abstained" and report["periods"] is None
    assert report["workers"][0]["reason_code"] == "worker_error"
    assert "SECRET" not in json.dumps(report)
    assert "delta_pp" not in json.dumps(report)


def test_replay_exact_summary_and_all_published_outcomes_and_traces():
    raw = exporter.TRACKED_REPORT.read_bytes()
    replay = exporter.build_replay(raw)
    recorded = json.loads(raw)
    assert replay["report_sha256"] == hashlib.sha256(raw).hexdigest()
    assert replay["fixture_sha256"] == recorded["fixture_sha256"]
    assert replay["summary"] == recorded["summary"]
    assert (
        replay["execution"] == "recorded_replay"
        and replay["evaluate_invalid_cases_for_raw_model_scoring"] is True
    )
    assert len(replay["scenarios"]) == 12
    for mode in web.MODES:
        assert len(replay["runs"][mode]) == 12
        for entry in recorded["runs"][mode]:
            report = replay["runs"][mode][entry["case_id"]]
            assert report["execution"] == "recorded_replay"
            assert report["status"] == entry["result"]["status"]
            assert report["reason"] == entry["result"]["reason"]
            assert report["claims"] == entry["result"]["claims"]
            assert report["telemetry"] == {
                k: entry["telemetry"][k]
                for k in (
                    "wall_seconds",
                    "model_calls",
                    "prompt_tokens",
                    "completion_tokens",
                )
            }
            assert [worker["tool_trace"] for worker in report["workers"]] == [
                worker["tool_trace"] for worker in entry["result"].get("workers", [])
            ]
            if report["status"] == "abstained":
                assert report["periods"] is None and "delta_pp" not in json.dumps(
                    report
                )
    encoded = exporter.export_bytes()
    assert encoded == exporter.export_bytes() == exporter.OUTPUT.read_bytes()
    for key in (
        b'"rows"',
        b'"session_id"',
        b'"raw_output"',
        b'"raw_decision"',
        b'"raw_claims"',
    ):
        assert key not in encoded


def test_replay_tampering_is_refused(monkeypatch):
    raw = exporter.TRACKED_REPORT.read_bytes()
    with pytest.raises(ValueError, match="report hash mismatch"):
        exporter.build_replay(
            raw.replace(b'"schema_version": 2', b'"schema_version": 3', 1)
        )
    monkeypatch.setattr(exporter, "FROZEN_SHA256", "0" * 64)
    with pytest.raises(ValueError, match="fixture identity mismatch"):
        exporter.build_replay(raw)


def _recorded_single_entry(case_id="v2-05"):
    report = json.loads(exporter.TRACKED_REPORT.read_bytes())
    return next(
        entry for entry in report["runs"]["single"] if entry["case_id"] == case_id
    )


def test_forged_verified_claims_with_empty_tool_trace_are_rejected():
    entry = _recorded_single_entry()
    case = next(case for case in web.frozen_cases() if case["case_id"] == "v2-05")
    # This leaves all correct numeric claims, references and ready decision in
    # place, but removes the actual executed read trace. Evidence is not enough
    # to masquerade as an independently verified agent execution.
    entry["result"]["workers"][0]["tool_trace"] = []
    with pytest.raises(web.ReportError, match="worker verification failed"):
        web.build_public_report(
            case,
            "single",
            entry["result"],
            execution="local_live",
            telemetry=entry["telemetry"],
        )


@pytest.mark.parametrize(
    "reason",
    [
        "worker_role_mismatch",
        "unsupported_decision",
        "unsupported_decision_selection",
        "worker_trace_mismatch",
        "selection_projection_mismatch",
        "SECRET_UNTRUSTED_REASON",
    ],
)
def test_rejected_worker_decisions_remain_safe_renderable_abstentions(
    reason, tmp_path, monkeypatch
):
    def run_rejected(case_id, mode):
        entry = _recorded_single_entry(case_id)
        case = next(case for case in web.frozen_cases() if case["case_id"] == case_id)
        result = entry["result"]
        result.update(
            status="abstained", reason=reason, claims=[], published_claim_origin=None
        )
        if reason == "worker_role_mismatch":
            result["workers"][0]["role"] = "analyst"
        elif reason == "worker_trace_mismatch":
            result["workers"][0]["tool_trace"] = [
                {"tool": "SECRET_TOOL", "alias": "SECRET_ALIAS"}
            ]
        elif reason == "selection_projection_mismatch":
            result["workers"][0]["selected_evidence_ids"] = ["SECRET_UNOBSERVED"]
        return web.build_public_report(
            case, mode, result, execution="local_live", telemetry=entry["telemetry"]
        )

    monkeypatch.setattr(web, "run_live", run_rejected)
    with running_server(tmp_path) as port:
        code, content, _ = post(port, "v2-05", "single")
        assert code == 200 and b"SECRET" not in content
        report = json.loads(content)
        assert (
            report["status"] == "abstained"
            and report["claims"] == []
            and report["periods"] is None
        )
        assert report["reason"] == (
            "investigation_abstained" if reason.startswith("SECRET") else reason
        )
        if reason in {
            "worker_role_mismatch",
            "worker_trace_mismatch",
            "selection_projection_mismatch",
        }:
            assert report["trace_redacted"] is True
        assert "delta_pp" not in json.dumps(report)


def test_local_root_preserves_workbench_after_public_landing_added(tmp_path):
    with running_server(tmp_path) as port:
        (tmp_path / "dist" / "workbench.html").write_text("workbench", encoding="utf-8")
        assert request(port, "GET", "/")[:2] == (200, b"workbench")
        assert request(port, "GET", "/index.html")[:2] == (200, b"workbench")
        assert request(port, "GET", "/workbench.html")[:2] == (200, b"workbench")
