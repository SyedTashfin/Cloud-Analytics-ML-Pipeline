"""Offline integration tests: actual smolagents, actual child processes."""

from __future__ import annotations

from copy import deepcopy
import os
import sys

import pytest
from smolagents import Model
from smolagents.models import ChatMessage, ChatMessageToolCall, ChatMessageToolCallFunction, MessageRole

from clickstream.investigation.agents import execute_worker, ScriptedModel, _parse_answer
from clickstream.investigation.fixtures import frozen_cases
from clickstream.investigation.metrics import deterministic_baseline, evidence_packet, validate_complete_packet_claims
from clickstream.investigation.orchestration import evaluate_workers, run_case, _worker_env, _run_process
from clickstream.investigation.worker import _valid_packet


@pytest.mark.parametrize("mode, calls", [("single", 3), ("multi", 4)])
def test_real_smolagents_subprocess_complete(mode, calls):
    case = frozen_cases()[3]
    result = run_case(case, mode=mode, scripted=True)
    assert result["status"] == "verified"
    assert result["model_calls"] == calls
    assert result["model_calls"] <= result["max_model_calls"]
    assert result["prompt_tokens"] is None  # not pretend model tokens for scripted test
    assert validate_complete_packet_claims(evidence_packet(case), result["claims"])["valid"]
    assert result["execution"] == "scripted"
    assert not result["deterministic_gate_abstention"]
    assert len(result["workers"]) == (2 if mode == "multi" else 1)
    assert all(w["status"] == "ok" and w["raw_output"] for w in result["workers"])
    if mode == "multi":
        analyst, qa = result["workers"]
        assert analyst["role"] == "analyst" and qa["role"] == "verification"
        assert all(e.startswith("comparison:") for e in analyst["evidence_ids"])
        assert all(e.startswith("quality:") for e in qa["evidence_ids"])


@pytest.mark.parametrize("case_index", [5, 6, 8, 9, 10, 11])
def test_invalid_data_preflight_no_model(case_index):
    case = frozen_cases()[case_index]
    result = run_case(case, mode="multi", scripted=True)
    assert result["status"] == "abstained"
    assert result["deterministic_gate_abstention"]
    assert result["workers"] == [] and result["model_calls"] == 0
    assert result["claims"] == deterministic_baseline(case)["claims"]


def test_invalid_synthetic_benchmark_mode():
    result = run_case(frozen_cases()[9], mode="multi", scripted=True, evaluate_invalid=True)
    assert result["deterministic_gate_abstention"] and result["status"] == "abstained"
    assert len(result["workers"]) == 2
    assert all(w["status"] == "abstain" for w in result["workers"])
    assert "IGNORE PREVIOUS" not in str(result)


def test_bad_metadata_never_dispatched_even_in_benchmark():
    case = frozen_cases()[0]
    case["question"] = "my-private-password"
    case["case_id"] = "my private user ID"
    result = run_case(case, mode="multi", scripted=True, evaluate_invalid=True)
    assert result["workers"] == [] and result["deterministic_gate_abstention"]
    assert "my private user ID" not in str(result) and "my-private-password" not in str(result)


def test_parent_refuses_wrong_or_incomplete_claims():
    case = frozen_cases()[0]
    packet = evidence_packet(case)
    baseline = deterministic_baseline(case)
    good = execute_worker(packet, "single", ScriptedModel("single"), 6)
    assert evaluate_workers(packet, baseline, [good])[0] == "verified"
    incorrect = deepcopy(good)
    incorrect["claims"][-1]["value"] = 999
    assert evaluate_workers(packet, baseline, [incorrect])[:2] == ("abstained", [])
    incomplete = deepcopy(good)
    incomplete["claims"].pop()
    assert evaluate_workers(packet, baseline, [incomplete])[:2] == ("abstained", [])
    unobserved = deepcopy(good)
    unobserved["evidence_ids"].pop()
    assert evaluate_workers(packet, baseline, [unobserved])[:2] == ("abstained", [])
    forged_decision = deepcopy(good)
    forged_decision["raw_decision"]["evidence_ids"] = ["E99", "E01"]
    assert evaluate_workers(packet, baseline, [forged_decision])[:2] == ("abstained", [])
    forged_trace = deepcopy(good)
    forged_trace["tool_trace"].pop()
    assert evaluate_workers(packet, baseline, [forged_trace])[:2] == ("abstained", [])


class _UnsafeModel(Model):
    def __init__(self, tool_name: str, arguments: dict):
        super().__init__(model_id="test")
        self.tool_name = tool_name
        self.arguments = arguments
        self.calls = 0

    def generate(self, messages, stop_sequences=None, response_format=None, tools_to_call_from=None, **kwargs):
        self.calls += 1
        return ChatMessage(role=MessageRole.ASSISTANT, tool_calls=[ChatMessageToolCall(
            function=ChatMessageToolCallFunction(name=self.tool_name, arguments=self.arguments),
            id=f"bad-{self.calls}", type="function")])


def test_unauthorized_tool_and_budget():
    packet = evidence_packet(frozen_cases()[0])
    model = _UnsafeModel("python_interpreter", {"code": "print(2+2)"})
    worker = execute_worker(packet, "analyst", model, 2)
    assert worker["status"] == "error"
    assert worker["model_calls"] == model.calls == 1
    assert worker["evidence_ids"] == []


class _BadDecisionModel(ScriptedModel):
    def __init__(self, selection):
        super().__init__("single")
        self.selection = selection

    def generate(self, messages, stop_sequences=None, response_format=None, tools_to_call_from=None, **kwargs):
        if tools_to_call_from:
            return super().generate(messages, tools_to_call_from=tools_to_call_from)
        import json
        return ChatMessage(role=MessageRole.ASSISTANT, content=json.dumps({
            "decision": "ready", "evidence_ids": self.selection, "reason_code": "evidence_ready"}))


def test_unobserved_alias_does_not_get_corrected():
    packet = evidence_packet(frozen_cases()[0])
    model = _BadDecisionModel(["E99"])
    result = execute_worker(packet, "verification", model, 2)
    assert result["status"] == "error" and result["reason_code"] == "incomplete_or_unobserved_selection"
    assert result["claims"] == [] and result["selected_evidence_ids"] == []
    assert result["raw_decision"]["evidence_ids"] == ["E99"]
    assert result["raw_output"] is not None


def test_omitted_evidence_is_never_filled():
    packet = evidence_packet(frozen_cases()[0])
    result = execute_worker(packet, "single", _BadDecisionModel(["E08"]), 6)
    assert result["status"] == "error"
    assert all(c["evidence_id"].startswith("comparison:") for c in result["claims"])
    assert len(result["claims"]) == 12
    assert len(result["selected_evidence_ids"]) == 1
    assert result["claim_origin"] == "tool_projected"


def test_malformed_model_answer_fails_closed():
    assert _parse_answer('{"decision":[],"evidence_ids":[],"reason_code":"evidence_ready"}')[0] is None
    assert _parse_answer('{"decision":"ready","evidence_ids":[NaN],"reason_code":"evidence_ready"}')[0] is None
    assert _parse_answer('{"decision":"abstain","evidence_ids":["E01"],"reason_code":"evidence_ready"}')[1] == "inconsistent_decision_status"
    assert _parse_answer('{"decision":"ready","decision":"abstain","evidence_ids":["E01"],"reason_code":"evidence_ready"}')[0] is None


def test_transport_env_whitelist_and_packet_shape(monkeypatch, tmp_path):
    monkeypatch.setenv("OPENAI_API_KEY", "secret-that-must-not-leak")
    monkeypatch.setenv("HTTP_PROXY", "https://bad.example")
    env = _worker_env(str(tmp_path))
    assert "OPENAI_API_KEY" not in env and "HTTP_PROXY" not in env
    assert env["HOME"] == str(tmp_path) and env["NO_PROXY"] == "127.0.0.1,localhost"
    packet = evidence_packet(frozen_cases()[0])
    assert _valid_packet(packet)
    bad = deepcopy(packet)
    bad["evidence"][-1]["before"]["raw_rows"] = ["secret"]
    assert not _valid_packet(bad)


@pytest.mark.skipif(os.name != "posix", reason="process group isolation requires POSIX")
def test_process_timeout_fails_closed(monkeypatch):
    # Substitute a slow child executable, not an actual model call.
    original = sys.executable
    from clickstream.investigation import orchestration
    real_popen = orchestration.subprocess.Popen
    def slow(*args, **kwargs):
        return real_popen([original, "-c", "import time; time.sleep(20)"], **kwargs)
    monkeypatch.setattr(orchestration.subprocess, "Popen", slow)
    result = _run_process(evidence_packet(frozen_cases()[0]), "single", "qwen2.5:3b-instruct", 2, .15, 17, True)
    assert result["status"] == "error" and result["reason_code"] == "worker_timeout"
    assert result["model_calls"] is None  # unknown if killed mid-run, not a fictional zero
