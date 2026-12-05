"""Telemetry answers can't invent numbers, hide missing cost, leak personal data or mis-cite."""
from agentwatch_support.guardrails import validate_ops_answer

RESULT = {"tool": "get_run_stats", "window_minutes": 60, "window": "hour", "runs": 4, "avg_latency_seconds": 2.5,
          "input_tokens": 1000, "output_tokens": 200, "estimated_cost_usd": None, "escalation_rate": 0.5}


def test_grounded_answer_passes():
    answer = "In the last hour there were 4 runs, average latency 2.5 s, 1000 input tokens; cost is unavailable."
    assert validate_ops_answer(answer, ["get_run_stats"], RESULT) == []
    assert validate_ops_answer("The escalation rate was 50%.", ["get_run_stats"], RESULT) == []


def test_invented_numbers_are_rejected():
    errors = validate_ops_answer("There were 7 runs with 2.9 s latency.", ["get_run_stats"], RESULT)
    assert errors and "7" in errors[0] and "2.9" in errors[0]


def test_missing_cost_must_be_called_unavailable():
    assert validate_ops_answer("The cost was low.", ["get_run_stats"], RESULT)
    assert validate_ops_answer("The cost was $0.", ["get_run_stats"], RESULT)


def test_citations_must_name_the_tool():
    assert validate_ops_answer("4 runs.", [], RESULT)
    assert validate_ops_answer("4 runs.", ["get_failures"], RESULT)


def test_personal_data_and_claimed_actions_are_rejected():
    assert validate_ops_answer("4 runs, one from jane@example.com.", ["get_run_stats"], RESULT)
    assert validate_ops_answer("4 runs. I have escalated your request to billing.", ["get_run_stats"], RESULT)
