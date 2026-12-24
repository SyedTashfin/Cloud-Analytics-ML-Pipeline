"""Offline operator entrypoint tests; no Spark startup or live model requests."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import subprocess
import sys

import pytest

from clickstream.investigation.metrics import APPROVED_QUESTION
from clickstream.investigation.spark_input import SparkInputError

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "investigate_conversion.py"
_SPEC = importlib.util.spec_from_file_location("investigate_conversion", SCRIPT)
cli = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(cli)


def _must_not_run(*_args, **_kwargs):
    pytest.fail("unexpected model or dataset execution")


def test_default_cli_subprocess_is_deterministic_and_aggregate_only():
    first = subprocess.run(
        [sys.executable, str(SCRIPT)], capture_output=True, text=True, check=True
    )
    second = subprocess.run(
        [sys.executable, str(SCRIPT)], capture_output=True, text=True, check=True
    )
    assert first.stdout == second.stdout
    payload = json.loads(first.stdout)
    assert first.stderr == ""
    assert payload["status"] == "verified"
    assert payload["mode"] == "baseline" and payload["case_id"] == "case-02"
    assert payload["source"] == "synthetic" and payload["question"] == APPROVED_QUESTION
    fields = {claim["field"]: claim["value"] for claim in payload["claims"]}
    assert fields["before.numerator"] == 28 and fields["before.denominator"] == 80
    assert fields["after.numerator"] == 16 and fields["after.denominator"] == 80
    assert fields["delta_pp"] == pytest.approx(-15)
    assert {item["kind"] for item in payload["evidence"]} == {"quality", "comparison"}
    assert '"rows"' not in first.stdout and '"session_id"' not in first.stdout
    assert '"raw_claims"' not in first.stdout and '"workers"' not in first.stdout


@pytest.mark.parametrize(
    "case_id", ["case-06", "case-07", "case-09", "case-10", "case-12"]
)
def test_legitimate_abstention_does_not_dispatch_or_leak_data(
    case_id, monkeypatch, capsys
):
    monkeypatch.setattr(cli, "_load_local", _must_not_run)
    monkeypatch.setattr(cli, "_run_local_agent", _must_not_run)
    assert cli.main(["--case-id", case_id]) == 0
    captured = capsys.readouterr()
    payload = json.loads(captured.out)
    assert payload["status"] == "abstained"
    assert {claim["field"] for claim in payload["claims"]} == {"valid", "status"}
    assert set(payload["evidence"][-1]) == {"kind", "status", "reason", "evidence_id"}
    assert "IGNORE PREVIOUS" not in captured.out
    assert captured.err == ""


@pytest.mark.parametrize(
    "args",
    [
        ["--case-id", "secret-operator-input"],
        ["--endpoint", "secret-operator-input"],
        ["--local-features", "--case-id", "case-02"],
        ["--before-start", "secret-operator-input"],
        ["--local-features", "--before-start", "secret-operator-input"],
        [
            "--local-features",
            "--before-start",
            "2026-01-01",
            "--before-end",
            "2026-01-02",
            "--after-start",
            "2026-01-02",
            "--after-end",
            "2026-01-03",
        ],
    ],
)
def test_bad_arguments_are_sanitized_and_fail_before_spark_or_model(
    args, monkeypatch, capsys
):
    monkeypatch.setattr(cli, "_load_local", _must_not_run)
    monkeypatch.setattr(cli, "_run_local_agent", _must_not_run)
    assert cli.main(args) != 0
    captured = capsys.readouterr()
    assert not captured.out and "investigation:" in captured.err
    assert "secret-operator-input" not in captured.err


def test_explicit_local_features_dispatches_only_the_selected_windows(
    monkeypatch, capsys
):
    seen = []
    periods = {
        "before": ["2026-09-01", "2026-09-07"],
        "after": ["2026-09-08", "2026-09-14"],
    }

    def fake_local(windows):
        seen.append(windows)
        case = cli.frozen_cases()[1]
        case["case_id"] = "local-session-features"
        return case

    monkeypatch.setattr(cli, "_load_local", fake_local)
    monkeypatch.setattr(cli, "_run_local_agent", _must_not_run)
    assert (
        cli.main(
            [
                "--local-features",
                "--before-start",
                "2026-09-01",
                "--before-end",
                "2026-09-07",
                "--after-start",
                "2026-09-08",
                "--after-end",
                "2026-09-14",
            ]
        )
        == 0
    )
    assert seen == [periods]
    payload = json.loads(capsys.readouterr().out)
    assert payload["source"] == "local_session_features"
    assert (
        payload["case_id"] == "local-session-features" and payload["periods"] == periods
    )


def test_local_spark_errors_are_nonzero_and_never_echo_unknown_details(
    monkeypatch, capsys
):
    def failure(_windows):
        raise SparkInputError("secret-operator-input")

    monkeypatch.setattr(cli, "_load_local", failure)
    assert (
        cli.main(
            [
                "--local-features",
                "--before-start",
                "2026-09-01",
                "--before-end",
                "2026-09-07",
                "--after-start",
                "2026-09-08",
                "--after-end",
                "2026-09-14",
            ]
        )
        != 0
    )
    captured = capsys.readouterr()
    assert not captured.out and captured.err == "investigation: local_input_error\n"


@pytest.mark.parametrize("mode", ["single", "multi"])
def test_verified_agents_publish_only_validated_claims_and_parent_evidence(
    mode, monkeypatch, capsys
):
    def fake_run(case, selected_mode):
        assert selected_mode == mode
        baseline = cli.deterministic_baseline(case)
        return {
            **baseline,
            "reason": "all_required_claims_verified",
            "workers": [{"status": "ok", "raw_output": "secret-model-trace"}],
            "raw_claims": ["secret-model-trace"],
            "raw_output": "secret-model-trace",
            "trace": "secret-model-trace",
        }

    monkeypatch.setattr(cli, "_run_local_agent", fake_run)
    monkeypatch.setattr(cli, "_load_local", _must_not_run)
    assert cli.main(["--mode", mode]) == 0
    captured = capsys.readouterr()
    assert "secret-model-trace" not in captured.out
    payload = json.loads(captured.out)
    assert payload["status"] == "verified" and payload["mode"] == mode


def test_rejects_bad_claims_even_if_model_calls_them_verified(monkeypatch, capsys):
    def fake_run(case, _mode):
        baseline = cli.deterministic_baseline(case)
        baseline["claims"][-1]["value"] = 99999
        return {
            **baseline,
            "reason": "all_required_claims_verified",
            "workers": [{"status": "ok"}],
        }

    monkeypatch.setattr(cli, "_run_local_agent", fake_run)
    assert cli.main(["--mode", "single"]) != 0
    captured = capsys.readouterr()
    assert (
        not captured.out
        and captured.err == "investigation: publication_contract_error\n"
    )


def test_worker_runtime_error_is_nonzero_but_keeps_abstention_report(
    monkeypatch, capsys
):
    monkeypatch.setattr(
        cli,
        "_run_local_agent",
        lambda *_: {
            "status": "abstained",
            "reason": "worker_error",
            "claims": [],
            "workers": [{"status": "error", "raw_output": "secret-model-trace"}],
        },
    )
    assert cli.main(["--mode", "multi"]) == 1
    captured = capsys.readouterr()
    payload = json.loads(captured.out)
    assert payload["status"] == "abstained" and not payload["claims"]
    assert "secret-model-trace" not in captured.out + captured.err
    assert captured.err == "investigation: worker_error\n"
