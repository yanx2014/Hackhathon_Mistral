"""Rehearsal guardrails without network or model downloads."""
import json
from unittest.mock import Mock, patch

import pytest

from rehearsal_synthetic import LARGE4, MAX_TOKENS, Large4Once, decision_inputs, forecast_evidence
from src.forecasting.forecast_adapter import load_part_b_forecast
from src.supervisor.supervisor import build_context


def test_recording_is_strictly_synthetic_and_not_exportable_live():
    p = forecast_evidence(use_recording=True)
    assert p["label"] == "SYNTHETIC"
    assert p["forecast"]["source"] == "fixture"
    assert len(p["history"]) == 60
    assert sum(row["cost_usd_per_min"] is None for row in p["history"]) == 2
    assert all(row["label"] == "SYNTHETIC" for row in p["history"])
    assert sum(row["cost_usd_per_min"] or 0 for row in p["history"][30:]) > 4 * sum(
        row["cost_usd_per_min"] or 0 for row in p["history"][:30]
    )
    b = p["part_b_projection_synthetic"]
    assert len(b) == 9
    assert b["predicted_values"] == p["forecast"]["quantiles"]["p50"]
    db = Mock()
    f = p["forecast"]
    db.query.return_value.result_rows = [(f["source"], f["model_name"], f["model_revision"], json.dumps(f))]
    with pytest.raises(ValueError, match="persisted Langfuse"):
        load_part_b_forecast(db, f["forecast_id"])
    db.insert.assert_not_called()


def _client():
    remote = Large4Once.__new__(Large4Once)
    remote.key = "unit-test-placeholder"
    remote.lf = Mock()
    manager = remote.lf.start_as_current_observation.return_value
    manager.__enter__ = Mock(return_value=Mock(trace_id="synthetic-trace-id"))
    manager.__exit__ = Mock(return_value=False)
    remote.attempts = 0
    return remote


def _context():
    p = forecast_evidence(use_recording=True)
    c, e = decision_inputs(p)
    return build_context(p["part_b_projection_synthetic"], c, e, min_quality_samples=10)


def test_one_post_only_and_synthetic_trace():
    remote = _client()
    with patch("rehearsal_synthetic.http.client.HTTPSConnection") as connector:
        response = connector.return_value.getresponse.return_value
        response.status = 200
        response.read.return_value = json.dumps({
            "model": LARGE4, "usage": {"prompt_tokens": 23, "completion_tokens": 10},
            "choices": [{"finish_reason": "stop", "message": {"content": [{"type": "text", "text":
                         '{"action":"ROLLBACK_PROMPT","reason":"toy cost"}'}]}}],
        }).encode()
        assert remote(_context())["action"] == "ROLLBACK_PROMPT"
        assert remote.trace_id == "synthetic-trace-id"
        assert remote.lf.start_as_current_observation.call_args.kwargs["metadata"]["synthetic"] is True
        with pytest.raises(RuntimeError, match="cap reached"):
            remote(_context())
        connector.assert_called_once_with("api.mistral.ai", timeout=45)
        send = connector.return_value.request
        send.assert_called_once()
        data = json.loads(send.call_args.kwargs["body"])
        assert data["max_tokens"] == MAX_TOKENS and data["model"] == LARGE4
        assert data["messages"][-1]["content"].startswith("SYNTHETIC REHEARSAL")


def test_failure_does_not_retry():
    remote = _client()
    with patch("rehearsal_synthetic.http.client.HTTPSConnection") as connector:
        response = connector.return_value.getresponse.return_value
        response.status = 429
        with pytest.raises(ValueError, match="HTTP 429"):
            remote(_context())
        with pytest.raises(RuntimeError, match="cap reached"):
            remote(_context())
        connector.return_value.request.assert_called_once()
        response.read.assert_not_called()


def test_no_langfuse_cli_uses_only_recording_and_one_request(tmp_path, monkeypatch, capsys):
    import os
    import sys
    from rehearsal_synthetic import main

    monkeypatch.setattr(sys, "argv", ["rehearsal_synthetic.py", "--large4-no-langfuse"])
    monkeypatch.setitem(sys.modules, "langfuse", None)
    monkeypatch.setitem(sys.modules, "clickhouse_connect", None)
    monkeypatch.setenv("MISTRAL_API_KEY", "unit-test-placeholder")
    with patch("rehearsal_synthetic.tempfile.mkdtemp", return_value=str(tmp_path)), \
         patch("rehearsal_synthetic.logging.disable"), \
         patch("rehearsal_synthetic.check_dashboard", side_effect=AssertionError("dashboard invoked")), \
         patch("rehearsal_synthetic.run_synthetic_forecast", side_effect=AssertionError("Timestral invoked")), \
         patch("rehearsal_synthetic.http.client.HTTPSConnection") as connector:
        response = connector.return_value.getresponse.return_value
        response.status = 200
        response.read.return_value = json.dumps({
            "model": LARGE4,
            "choices": [{"finish_reason": "stop", "message": {"content": '{"action":"ROLLBACK_PROMPT","reason":"toy cost"}'}}],
        }).encode()
        assert main() == 0
        connector.return_value.request.assert_called_once()
    report = json.loads((tmp_path / "report.synthetic.json").read_text())
    assert report["timestral"] == "recorded_real_inference"
    assert report["large4"]["label"] == "SYNTHETIC INPUT / REAL LARGE 4 INFERENCE"
    assert report["large4"]["attempts"] == 1
    assert report["large4"]["recommendation"]["action"] == "ROLLBACK_PROMPT"
    assert "trace_id" not in report["large4"]
    assert os.environ["MISTRAL_API_KEY"] not in capsys.readouterr().out


@pytest.mark.parametrize(("finish", "tokens", "expected"), [
    ("length", 20, "length"),
    ("model_length", 20, "model_length"),
    ("stop", MAX_TOKENS, "stop"),
])
def test_truncated_generation_reports_status_before_decoding(
    finish, tokens, expected, tmp_path, monkeypatch, capsys,
):
    import sys
    from rehearsal_synthetic import main

    monkeypatch.setattr(sys, "argv", ["rehearsal_synthetic.py", "--large4-no-langfuse"])
    monkeypatch.setenv("MISTRAL_API_KEY", "unit-test-placeholder")
    with (
        patch("rehearsal_synthetic.tempfile.mkdtemp", return_value=str(tmp_path)),
        patch("rehearsal_synthetic.logging.disable"),
        patch("rehearsal_synthetic.http.client.HTTPSConnection") as connector,
    ):
        response = connector.return_value.getresponse.return_value
        response.status = 200
        response.read.return_value = json.dumps({
            "model": LARGE4, "usage": {"completion_tokens": tokens},
            "choices": [{"finish_reason": finish,
                         "message": {"content": "UNSAFE-TO-PRINT TRUNCATED TEXT"}}],
        }).encode()
        assert main() == 2
        connector.return_value.request.assert_called_once()
        data = json.loads(connector.return_value.request.call_args.kwargs["body"])
        assert data["max_tokens"] == 2048
        assert data["response_format"] == {"type": "json_object"}
    report_text = (tmp_path / "report.synthetic.json").read_text()
    report = json.loads(report_text)["large4"]
    assert report["status"] == "incomplete_generation"
    assert report["finish_reason"] == expected
    assert report["usage"]["completion_tokens"] == tokens
    assert report["attempts"] == 1
    assert "recommendation" not in report
    assert "UNSAFE-TO-PRINT" not in report_text + capsys.readouterr().out


def test_unrecognized_finish_reason_is_redacted_and_rejected():
    remote = _client()
    with patch("rehearsal_synthetic.http.client.HTTPSConnection") as connector:
        response = connector.return_value.getresponse.return_value
        response.status = 200
        response.read.return_value = json.dumps({
            "model": LARGE4,
            "choices": [{"finish_reason": "DO NOT LOG FREE TEXT",
                         "message": {"content": '{"action":"ROLLBACK_PROMPT","reason":"toy cost"}'}}],
        }).encode()
        with pytest.raises(ValueError, match="did not report a completed response"):
            remote(_context())
    assert remote.finish_reason == "unrecognized"


def test_recorded_timestral_approves_and_rejects_via_current_dashboard_keys(tmp_path):
    pytest.importorskip("streamlit")
    from rehearsal_synthetic import check_dashboard

    result = check_dashboard(forecast_evidence(use_recording=True), tmp_path)
    assert result["approve"]["status"] == "EXECUTED"
    assert result["approve"]["prompt_after"] == "V1"
    assert result["reject"]["status"] == "REJECTED"
    assert result["reject"]["prompt_after"] == "V2"
