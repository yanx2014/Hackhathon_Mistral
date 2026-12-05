"""Data-access layer between app.py and the teammates' modules.

Each getter looks for the real implementation in a teammate's module. If that
module or function does not exist yet, it falls back to sample_data and marks
the result as SAMPLE. If the real function exists but raises, the error is
passed on so the UI shows an error. It never silently swaps in fake numbers.

Expected functions (return types come from contracts.py):

  A  ingest.py       get_minute_summaries() -> list[MinuteSummary]
                     get_recent_traces(limit:int) -> list[dict]   # time, role, prompt, tokens, cost_usd, url
  A  forecast.py     get_latest_forecast() -> Forecast
                     get_backtest() -> Backtest
  B  supervisor.py   get_recommendation() -> Recommendation | None
  B  controls.py     decide(rec: Recommendation, approved: bool) -> Approval   (idempotent)
                     get_action_history() -> list[Approval]
                     get_active_prompt_version() -> str
  D  evaluate.py     get_prompt_evals() -> list[PromptEval]
"""
from __future__ import annotations

import importlib
from dataclasses import dataclass
from typing import Any, Callable, Generic, TypeVar

import sample_data

T = TypeVar("T")

LIVE, SAMPLE = "LIVE", "SAMPLE"


@dataclass
class Result(Generic[T]):
    value: T
    source: str  # LIVE | SAMPLE


def _resolve(module: str, func: str) -> Callable[..., Any] | None:
    try:
        mod = importlib.import_module(module)
    except ModuleNotFoundError as e:
        if e.name == module:  # the module itself is missing, not one of its deps
            return None
        raise
    return getattr(mod, func, None)


def _call(module: str, func: str, fallback: Callable[..., T], *args: Any) -> Result[T]:
    real = _resolve(module, func)
    if real is None:
        return Result(fallback(*args), SAMPLE)
    return Result(real(*args), LIVE)


def get_minute_summaries():
    return _call("ingest", "get_minute_summaries", sample_data.minute_summaries)


def get_recent_traces(limit: int = 8):
    return _call("ingest", "get_recent_traces", lambda _l: sample_data.recent_traces(), limit)


def get_latest_forecast():
    return _call("forecast", "get_latest_forecast", sample_data.latest_forecast)


def get_backtest():
    return _call("forecast", "get_backtest", sample_data.backtest)


def get_recommendation():
    return _call("supervisor", "get_recommendation", sample_data.recommendation)


def get_prompt_evals():
    return _call("evaluate", "get_prompt_evals", sample_data.prompt_evals)


def get_action_history():
    return _call("controls", "get_action_history", sample_data.action_history)


def get_active_prompt_version():
    return _call("controls", "get_active_prompt_version", sample_data.active_prompt_version)


def decide(rec, approved: bool):
    return _call("controls", "decide", sample_data.decide, rec, approved)
