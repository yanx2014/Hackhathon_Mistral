"""Shared look and sidebar for both pages (Dashboard, Assistant).

The router (app.py) calls `sidebar()` on every page, so the budget, operator and data-mode
controls are the same everywhere and survive page switches. Pages read them via `settings()`.
"""
from __future__ import annotations

import os
from dataclasses import dataclass

import streamlit as st

from src.dashboard import backend, sample_data

LANGFUSE_URL = os.getenv("LANGFUSE_BASE_URL", "https://cloud.langfuse.com")

BASE_CSS = """
<style>
  /* layout */
  .block-container { padding-top: 2.2rem; padding-bottom: 3rem; }
  h1, h2, h3, h4 { letter-spacing: -0.01em; }
  /* metrics: unavailable values must fit */
  [data-testid="stMetricValue"] { font-size: 1.45rem; font-weight: 600; }
  [data-testid="stMetricLabel"] p { font-size: 0.78rem; color: #6b7280; }
  /* badges */
  .badge { display:inline-block; padding:2px 9px; border-radius:999px; font-weight:600;
           font-size:0.72rem; letter-spacing:.02em; margin-right:6px; vertical-align: middle; }
  .live    { background:#dcfce7; color:#166534 }
  .sample  { background:#fef3c7; color:#92400e }
  .fixture { background:#e0f2fe; color:#075985 }
  .muted   { background:#f3f4f6; color:#4b5563 }
  .act-ROLLBACK_PROMPT {background:#ffedd5;color:#9a3412}
  .act-PAUSE {background:#fee2e2;color:#991b1b}
  .act-KEEP  {background:#e0e7ff;color:#3730a3}
  .st-PENDING {background:#fef9c3;color:#854d0e}
  .st-EXECUTED {background:#dcfce7;color:#166534}
  .st-REJECTED {background:#f3f4f6;color:#374151}
  /* sidebar */
  [data-testid="stSidebar"] .aw-brand { display:flex; align-items:center; gap:.6rem; margin:.2rem 0 .1rem; }
  [data-testid="stSidebar"] .aw-logo { width:2rem; height:2rem; border-radius:.5rem; background:#111827;
      color:#fff; display:flex; align-items:center; justify-content:center; font-weight:700; font-size:.8rem; }
  [data-testid="stSidebar"] .aw-name { font-weight:700; font-size:1.05rem; line-height:1.1; }
  [data-testid="stSidebar"] .aw-sub { font-size:.72rem; color:#6b7280; }
  .aw-mode { font-size:.75rem; color:#6b7280; margin:.4rem 0 .2rem; }
  .aw-section { font-size:.68rem; font-weight:700; letter-spacing:.08em; text-transform:uppercase;
      color:#9ca3af; margin:.9rem 0 .3rem; }
</style>
"""


@dataclass(frozen=True)
class Settings:
    live: bool
    budget: float
    actor: str
    auto_refresh: bool
    scenario_key: str        # "live" or the sample scenario name (cache key)


def inject_css() -> None:
    st.markdown(BASE_CSS, unsafe_allow_html=True)


def badge(text: str, cls: str) -> str:
    return f'<span class="badge {cls}">{text}</span>'


def sidebar() -> Settings:
    live = backend.is_live()
    with st.sidebar:
        st.markdown('<div class="aw-brand"><div class="aw-logo">AW</div><div>'
                    '<div class="aw-name">AgentWatch</div>'
                    '<div class="aw-sub">Track 5 · Agents watching agents</div></div></div>',
                    unsafe_allow_html=True)
        st.markdown('<div class="aw-section">Data</div>', unsafe_allow_html=True)
        if live:
            st.markdown(badge("LIVE", "live") + '<span class="aw-mode">ClickHouse connected</span>',
                        unsafe_allow_html=True)
        else:
            st.markdown(badge("SAMPLE DATA", "sample"), unsafe_allow_html=True,
                        help=backend._CH_REASON)
            scen = st.segmented_control(
                "Sample scenario", sample_data.SCENARIOS, key="aw_scenario",
                default=sample_data.scenario(),
                format_func={"current": "Current state", "demo": "Demo story"}.get,
                help="Current state: traces are unattributed and unpriced, as today. "
                     "Demo story: the full flow with costs, forecast and a supervisor decision.")
            if scen and scen != sample_data.scenario():
                sample_data.set_scenario(scen)
                st.cache_data.clear()

        st.markdown('<div class="aw-section">Controls</div>', unsafe_allow_html=True)
        budget = st.number_input(
            "Budget, next 10 min (USD)", min_value=0.0, step=0.05, format="%.2f", key="aw_budget_input",
            value=float(st.session_state.get("aw_budget", 0.0 if live else 0.10)),
            help="Part B compares only the next ten minutes' P50 total against this budget.")
        st.session_state["aw_budget"] = budget
        actor = st.text_input("Operator", value=st.session_state.get("aw_actor", "operator"),
                              key="aw_actor_input", help="Recorded with every approval or rejection.")
        st.session_state["aw_actor"] = actor
        auto = st.toggle("Auto-refresh (30 s)", key="aw_auto", value=False)
        c1, c2 = st.columns(2)
        if c1.button("Refresh", icon=":material/refresh:", width="stretch"):
            st.cache_data.clear()
            st.rerun()
        if not live and c2.button("Reset", icon=":material/restart_alt:", width="stretch",
                                  help="Clear sample approvals"):
            backend.reset_sample_state()
            st.rerun()

        st.markdown('<div class="aw-section">Stack</div>', unsafe_allow_html=True)
        st.link_button("Langfuse traces", LANGFUSE_URL, icon=":material/open_in_new:", width="stretch")
        st.caption("Timestral forecasts · Mistral Large 4 decides · ClickHouse stores · "
                   "Langfuse traces")
    s = Settings(live=live, budget=budget, actor=actor or "operator", auto_refresh=auto,
                 scenario_key="live" if live else sample_data.scenario())
    st.session_state["aw_settings"] = s
    return s


def settings() -> Settings:
    """Settings from the shared sidebar; sensible defaults when a page runs on its own (tests)."""
    s = st.session_state.get("aw_settings")
    if s is not None:
        return s
    live = backend.is_live()
    return Settings(live=live, budget=float(st.session_state.get("aw_budget", 0.0 if live else 0.10)),
                    actor="operator", auto_refresh=False,
                    scenario_key="live" if live else sample_data.scenario())
