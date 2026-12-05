"""AgentWatch dashboard, organised in the team's 4 data blocks:
  1 Worker metrics · 2 History · 3 Forecast · 4 Supervision & impact

Page of the multipage app; run from the repo root:  streamlit run src/dashboard/app.py
"""
from __future__ import annotations

import math
import os
import sys
from datetime import timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import pandas as pd  # noqa: E402
import plotly.graph_objects as go  # noqa: E402
import streamlit as st  # noqa: E402

from src.common.contracts import Action, budget_check  # noqa: E402
from src.dashboard import backend, sample_data  # noqa: E402

NA = "unavailable"
WINDOW_MIN = 60
LANGFUSE_URL = os.getenv("LANGFUSE_BASE_URL", "https://cloud.langfuse.com")
COLORS = {
    "actual": "#2563eb", "forecast": "#f97316", "band": "rgba(249,115,22,0.18)",
    "baseline": "#6b7280", "budget": "#dc2626", "v1": "rgba(34,197,94,0.08)",
    "v2": "rgba(239,68,68,0.08)", "in": "#64748b", "out": "#a78bfa",
}

st.markdown(
    """
    <style>
      .badge {display:inline-block;padding:2px 10px;border-radius:999px;font-weight:600;
              font-size:0.8rem;letter-spacing:.03em;margin-right:6px}
      .live    {background:#dcfce7;color:#166534}
      .sample  {background:#fef3c7;color:#92400e}
      .fixture {background:#e0f2fe;color:#075985}
      .act-ROLLBACK_PROMPT {background:#ffedd5;color:#9a3412}
      .act-PAUSE {background:#fee2e2;color:#991b1b}
      .act-KEEP  {background:#e0e7ff;color:#3730a3}
      .st-PENDING {background:#fef9c3;color:#854d0e}
      .st-EXECUTED {background:#dcfce7;color:#166534}
      .st-REJECTED {background:#f3f4f6;color:#374151}
      .block-container {padding-top: 1.5rem}
    </style>
    """,
    unsafe_allow_html=True,
)


# --------------------------------------------------------------------------- helpers
def badge(text: str, cls: str) -> str:
    return f'<span class="badge {cls}">{text}</span>'


def source_badge(r) -> str:
    if getattr(r, "source", r) == backend.LIVE:
        return badge("LIVE", "live")
    return f'<span title="{getattr(r, "note", "")}">{badge("SAMPLE DATA", "sample")}</span>'


def load(label: str, fn, *args):
    """Call a backend getter. On failure show the error and return None, never fake data."""
    try:
        return fn(*args)
    except Exception as e:  # noqa: BLE001
        st.error(f"**{label}** failed: `{type(e).__name__}: {e}`")
        return None


def usd(x, digits: int = 4) -> str:
    return NA if x is None or x != x else f"${x:,.{digits}f}"


def num(x, fmt: str = "{:,.0f}") -> str:
    return NA if x is None or x != x else fmt.format(x)


def secs(ms) -> str:
    return NA if ms is None or ms != ms else f"{ms / 1000:.2f}s"


def base_layout(fig: go.Figure, height: int = 320, ytitle: str = ""):
    fig.update_layout(height=height, margin=dict(l=10, r=10, t=30, b=10),
                      legend=dict(orientation="h", y=-0.2), yaxis_title=ytitle,
                      hovermode="x unified")
    return fig


def shade_versions(fig: go.Figure, df: pd.DataFrame):
    if df.empty or df["prompt_version"].isna().all():
        return
    versions = df["prompt_version"].ffill()
    start, cur = None, None
    for t, v in zip(df["minute_utc"], versions):
        if v is None or v != v or v == cur:
            continue
        if cur is not None:
            _vrect(fig, start, t, cur)
        start, cur = t, v
    if cur is not None:
        _vrect(fig, start, df["minute_utc"].iloc[-1] + timedelta(minutes=1), cur)


def _vrect(fig, s, e, v):
    fig.add_vrect(x0=s, x1=e, fillcolor=COLORS.get(str(v).lower(), "rgba(0,0,0,0.04)"), line_width=0,
                  layer="below", annotation_text=f"prompt {v}", annotation_position="top left",
                  annotation_font_size=11)


def mark_decisions(fig: go.Figure, decisions):
    for a in decisions or []:
        if a.execution_result == "EXECUTED":
            fig.add_vline(x=a.timestamp, line_dash="dot", line_color="#16a34a")
            fig.add_annotation(x=a.timestamp, y=1, yref="paper", text=f"approved {a.action or ''}",
                               showarrow=False, font=dict(color="#16a34a", size=11),
                               yanchor="bottom")


def add_band(fig: go.Figure, x, lo, hi, name="P10–P90"):
    fig.add_trace(go.Scatter(x=x, y=hi, line=dict(width=0), showlegend=False, hoverinfo="skip"))
    fig.add_trace(go.Scatter(x=x, y=lo, fill="tonexty", fillcolor=COLORS["band"],
                             line=dict(width=0), name=name))


def provenance(fc) -> str:
    w = fc.input_window
    src = badge("FIXTURE", "fixture") if fc.source == "fixture" else badge("LANGFUSE", "live")
    return (f"Forecast `{fc.forecast_id[:12]}` · `{fc.model_name}`@`{fc.model_revision[:8]}` · "
            f"{src} · cutoff {fc.cutoff_utc:%H:%M} UTC · input {w.observed_minutes}/{w.minutes} "
            f"min known ({w.missing_minutes} missing) · baseline n={w.baseline.n}")


@st.cache_data(ttl=30, show_spinner=False)
def cached(name: str, scenario: str):
    """Cache read-only blocks per scenario. Supervision state is never cached."""
    return getattr(backend, name)()


# --------------------------------------------------------------------------- sidebar
live = backend.is_live()
with st.sidebar:
    st.title("🛰️ AgentWatch")
    st.caption("Track 5 · Agents watching agents")
    if live:
        st.markdown(badge("LIVE", "live") + " ClickHouse connected", unsafe_allow_html=True)
    else:
        st.markdown(badge("SAMPLE DATA", "sample"), unsafe_allow_html=True)
        st.caption(backend._CH_REASON)
        scen = st.radio("Sample scenario", sample_data.SCENARIOS,
                        index=sample_data.SCENARIOS.index(sample_data.scenario()),
                        format_func={"current": "current: unattributed, no costs",
                                     "demo": "demo: full story"}.get, horizontal=False)
        if scen != sample_data.scenario():
            sample_data.set_scenario(scen)
        if st.button("Reset sample approvals", width="stretch"):
            backend.reset_sample_state()
            st.rerun()
    st.divider()
    budget = st.number_input(
        "Next 10 minutes budget (USD)", min_value=0.0, step=0.05, format="%.2f",
        value=float(st.session_state.get("aw_budget", 0.0 if live else 0.10)),
        help="Part B compares only the next ten minutes' P50 total against this budget.")
    st.session_state["aw_budget"] = budget   # plain key: survives page switches
    actor = st.text_input("Operator name (recorded with approvals)", value="operator")
    auto = st.toggle("Auto-refresh every 30 s", value=False)
    if st.button("↻ Refresh data", width="stretch"):
        st.cache_data.clear()
        st.rerun()
    st.divider()
    st.link_button("Open Langfuse project", LANGFUSE_URL, width="stretch")
    st.caption("Forecasts: Timestral · Decisions: Mistral Large 4 · Data: ClickHouse · "
               "Traces: Langfuse")

scenario_key = "live" if live else sample_data.scenario()


# --------------------------------------------------------------------------- dashboard
@st.fragment(run_every=30 if auto else None)
def dashboard():
    wm_r = load("Worker metrics", cached, "get_worker_metrics", scenario_key)
    hist_r = load("History", cached, "get_cost_history", scenario_key)
    fc_r = load("Forecast", cached, "get_latest_forecast", scenario_key)
    sup_r = load("Supervision", backend.get_supervision)

    wm = wm_r.value if wm_r else None
    df = (pd.DataFrame([p.model_dump() for p in hist_r.value])
          if hist_r and hist_r.value else pd.DataFrame())
    fc = fc_r.value if fc_r else None
    sup = sup_r.value if sup_r else None
    decisions = sup.decisions if sup else []

    head_l, head_r = st.columns([3, 2])
    head_l.markdown("## Support agent: spend monitor")
    head_r.markdown(
        "<div style='text-align:right;padding-top:1.2rem'>"
        + source_badge(backend.LIVE if live else backend.SAMPLE)
        + ("<span style='color:#6b7280;font-size:.85rem'>controlled workload using real API calls</span>"
           if live else "<span style='color:#6b7280;font-size:.85rem'>synthetic rehearsal</span>")
        + "</div>", unsafe_allow_html=True)
    if not live:
        st.warning(f"**SAMPLE DATA**, scenario *{sample_data.scenario()}*. Don't present these "
                   f"numbers as results. Reason: {backend._CH_REASON}", icon="⚠️")

    # ================================================================ 1. worker metrics
    st.markdown(f"### 1 · Worker metrics (last {WINDOW_MIN} min)")
    if wm:
        if wm.cost_usd is None:
            cost_help = ("No worker calls in the window." if wm.request_count == 0 else
                         f"{wm.request_count - wm.cost_known_requests} of {wm.request_count} "
                         "worker calls have no provider cost.")
        else:
            cost_help = f"All {wm.request_count} worker calls priced."
        k = st.columns(6)
        k[0].metric("Worker requests", num(wm.request_count))
        k[1].metric("Worker cost", usd(wm.cost_usd, 4), help=cost_help)
        k[2].metric("Input tokens", num(wm.input_tokens))
        k[3].metric("Output tokens", num(wm.output_tokens))
        k[4].metric("Latency p50", secs(wm.latency_p50_ms))
        k[5].metric("Latency p95", secs(wm.latency_p95_ms))
        notes = []
        if wm.unattributed_count:
            notes.append(f"**{wm.unattributed_count} calls with `agent_role=unknown`** are excluded "
                         "from worker spend (unattributed).")
        if wm.cost_usd is None:
            notes.append(f"Worker cost is **{NA}**: {cost_help} Missing costs are never counted as $0.")
        if notes:
            st.info(" ".join(notes), icon="ℹ️")
        st.caption(f"{wm.window_start_utc:%H:%M}–{wm.window_end_utc:%H:%M} UTC · "
                   + source_badge(wm_r), unsafe_allow_html=True)

    # ================================================================ 2. history
    st.markdown("### 2 · History: worker cost per minute")
    if not df.empty:
        fig = go.Figure()
        shade_versions(fig, df)
        fig.add_trace(go.Scatter(x=df["minute_utc"], y=df["cost_usd"], name="worker cost",
                                 mode="lines+markers", marker=dict(size=4),
                                 line=dict(color=COLORS["actual"], width=2.5)))
        mark_decisions(fig, decisions)
        if df["cost_usd"].isna().all():
            fig.add_annotation(text=f"Worker cost {NA} for every minute in this window",
                               x=0.5, y=0.5, xref="paper", yref="paper", showarrow=False,
                               font=dict(size=14, color="#6b7280"))
        st.plotly_chart(base_layout(fig, 300, "USD / min"), width="stretch")

        c1, c2 = st.columns(2)
        with c1:
            st.markdown("##### Tokens / min (input + output)")
            f = go.Figure([
                go.Bar(x=df["minute_utc"], y=df["input_tokens"], name="input",
                       marker_color=COLORS["in"]),
                go.Bar(x=df["minute_utc"], y=df["output_tokens"], name="output",
                       marker_color=COLORS["out"]),
            ])
            f.update_layout(barmode="stack")
            shade_versions(f, df)
            st.plotly_chart(base_layout(f, 240, "tokens"), width="stretch")
        with c2:
            st.markdown("##### Avg worker latency / min")
            f = go.Figure(go.Scatter(x=df["minute_utc"], y=df["avg_latency_ms"] / 1000,
                                     line=dict(color="#0f766e")))
            shade_versions(f, df)
            st.plotly_chart(base_layout(f, 240, "seconds"), width="stretch")

        n_na = int(df["cost_usd"].isna().sum())
        n_un = int((df["unattributed"] > 0).sum())
        st.caption(f"{n_na}/{len(df)} minutes with worker cost {NA} (gaps, not $0) · "
                   f"{n_un} minutes contain unattributed calls · " + source_badge(hist_r),
                   unsafe_allow_html=True)

    # ================================================================ 3. forecast
    st.markdown("### 3 · Forecast: next 10 minutes (Timestral)")
    left, right = st.columns([3, 2], gap="large")
    with left:
        if fc is None:
            st.info(f"Forecast {NA}: {fc_r.note if fc_r else 'error'}", icon="⏳")
        else:
            f = go.Figure()
            if not df.empty:
                tail = df.tail(30)
                f.add_trace(go.Scatter(x=tail["minute_utc"], y=tail["cost_usd"], name="actual",
                                       line=dict(color=COLORS["actual"], width=2.5)))
            ts = fc.future_timestamps_utc
            add_band(f, ts, fc.p10, fc.p90)
            f.add_trace(go.Scatter(x=ts, y=fc.p50, name="P50",
                                   line=dict(color=COLORS["forecast"], dash="dash", width=2.5)))
            f.add_vline(x=fc.cutoff_utc, line_color="#111827", line_width=1)
            f.add_annotation(x=fc.cutoff_utc, y=1, yref="paper", text="cutoff", showarrow=False,
                             xanchor="right", yanchor="bottom", font=dict(size=11))
            st.plotly_chart(base_layout(f, 320, "USD / min"), width="stretch")
            m = st.columns(3)
            m[0].metric("Next 10 min P10", usd(sum(fc.p10), 3))
            m[1].metric("Next 10 min P50", usd(fc.total_p50, 3))
            m[2].metric("Next 10 min P90", usd(fc.total_p90, 3),
                        help="Sums of per-minute quantiles, not a quantile of the total.")
            st.caption(provenance(fc) + " " + source_badge(fc_r), unsafe_allow_html=True)
    with right:
        st.markdown("##### Backtest: frozen 10-minute holdout")
        bt_r = load("Backtest", cached, "get_backtest", scenario_key)
        if bt_r and bt_r.value is None:
            st.info(f"Backtest {NA}: {bt_r.note}", icon="⏳")
        if bt_r and bt_r.value:
            bt = bt_r.value
            m = st.columns(2)
            m[0].metric("MAE Timestral", f"{usd(bt.mae_usd_per_min, 5)}/min")
            m[1].metric("MAE baseline", f"{usd(bt.baseline_mae_usd_per_min, 5)}/min",
                        help="Average of the 5 preceding known minutes, repeated forward")
            f = go.Figure()
            if bt.history:
                f.add_trace(go.Scatter(x=bt.history_timestamps, y=bt.history, name="input",
                                       line=dict(color="#94a3b8")))
            if bt.predicted_p10 and bt.predicted_p90:
                add_band(f, bt.timestamps, bt.predicted_p10, bt.predicted_p90)
            f.add_trace(go.Scatter(x=bt.timestamps, y=bt.actual, name="actual (hidden)",
                                   line=dict(color=COLORS["actual"], width=2.5)))
            f.add_trace(go.Scatter(x=bt.timestamps, y=bt.predicted, name="P50",
                                   line=dict(color=COLORS["forecast"], dash="dash")))
            f.add_trace(go.Scatter(x=bt.timestamps, y=bt.baseline, name="baseline",
                                   line=dict(color=COLORS["baseline"], dash="dot")))
            if bt.cutoff_utc:
                f.add_vline(x=bt.cutoff_utc, line_color="#111827", line_width=1)
            st.plotly_chart(base_layout(f, 240, "USD / min"), width="stretch")
            verdict = ("Timestral beat the baseline." if bt.model_beats_baseline
                       else "**The baseline beat Timestral on this holdout.** Reported as measured.")
            st.caption(f"{verdict} Protocol **{bt.protocol}** · {bt.n_observed}/{bt.n_targets} "
                       f"known minutes · P10–P90 coverage {bt.p10_p90_coverage:.0%} · "
                       f"pred {usd(bt.predicted_total_usd_observed_minutes, 3)} vs actual "
                       f"{usd(bt.actual_total_usd_observed_minutes, 3)} · "
                       + source_badge(bt_r), unsafe_allow_html=True)

    # ================================================================ 4. supervision & impact
    st.markdown("### 4 · Supervision & impact")
    spend = wm.cost_usd if wm else None
    bc = budget_check(budget, fc, spend)
    if bc.at_risk is None or budget <= 0:
        st.warning(f"**Budget check {NA}**: needs a forecast and a positive budget.", icon="⏳")
    elif bc.at_risk:
        st.error(f"**Budget alert:** forecast P50 for the next 10 min **{usd(bc.forecast_p50_usd, 3)}** "
                 f"> budget {usd(budget, 2)} (P90 {usd(bc.forecast_p90_usd, 3)}). *{bc.reason}.*",
                 icon="🚨")
    elif bc.p90_at_risk:
        st.warning(f"Within budget on P50 ({usd(bc.forecast_p50_usd, 3)} vs {usd(budget, 2)}), but "
                   f"the P90 total {usd(bc.forecast_p90_usd, 3)} exceeds it. *{bc.reason}.*", icon="⚠️")
    else:
        st.success(f"Within budget: next-10-min forecast P50 {usd(bc.forecast_p50_usd, 3)}, P90 "
                   f"{usd(bc.forecast_p90_usd, 3)} vs {usd(budget, 2)} ({bc.reason}).", icon="✅")
    st.caption(f"Recorded worker spend, last {WINDOW_MIN} min: {usd(spend, 3)} (context only).")

    left, right = st.columns([3, 2], gap="large")
    with left:
        if sup is None:
            st.info(f"Supervision {NA}: {sup_r.note if sup_r else 'error'}")
        else:
            s = st.columns(3)
            s[0].metric("Active prompt", sup.active_prompt or NA)
            s[1].metric("Worker", "paused" if sup.paused else "running")
            s[2].metric("Decisions", len(sup.decisions))

            evals_r = load("Prompt evaluation", cached, "get_prompt_evals", scenario_key)
            evals = evals_r.value if evals_r else []
            blockers = backend.recommendation_blockers(spend, fc, budget)
            if sup.pending:
                blockers.append("a recommendation is already pending")
            if sup.paused:
                blockers.append("the worker is paused")
            ask = st.button("🧠 Ask supervisor (Mistral Large 4)" if live
                            else "🧠 Ask supervisor (SAMPLE decision, no Mistral call)",
                            disabled=bool(blockers), width="stretch")
            if blockers:
                st.caption("Can't ask yet: " + "; ".join(blockers) + ".")
            if ask:
                try:
                    with st.spinner("Supervisor is deciding…"):
                        backend.request_recommendation(
                            spend, fc, budget, evals,
                            recent_cost_usd_per_min=backend.recent_worker_cost(
                                hist_r.value if hist_r else []),
                        )
                    st.rerun()
                except Exception as e:  # noqa: BLE001
                    st.error(f"Supervisor request failed: `{type(e).__name__}: {e}`")

            rec = sup.pending or sup.latest
            if rec:
                _recommendation_card(rec, sup_r)

            st.markdown("##### Decision history")
            if sup.decisions:
                st.dataframe(pd.DataFrame([{
                    "time (UTC)": a.timestamp.strftime("%H:%M:%S"), "action": a.action,
                    "result": a.execution_result, "by": a.decided_by,
                    "recommendation": a.recommendation_id[:8],
                } for a in reversed(sup.decisions)]), hide_index=True, width="stretch")
            else:
                st.caption("No decisions yet.")
            st.markdown(source_badge(sup_r), unsafe_allow_html=True)

    with right:
        st.markdown("##### Before / after: v1 vs v2 on identical tickets")
        ev_r = load("Prompt evaluation", cached, "get_prompt_evals", scenario_key)
        if ev_r and not ev_r.value:
            st.info(f"Before/after metrics {NA}: {ev_r.note or 'no evaluation results yet'}.")
        if ev_r and ev_r.value:
            evs = ev_r.value
            st.dataframe(pd.DataFrame([{
                "prompt": e.prompt_version, "correct": f"{e.correct}/{e.tickets}",
                "avg tokens": num(e.avg_tokens), "avg cost": usd(e.avg_cost_usd, 5),
                "median latency": secs(e.median_latency_ms),
            } for e in evs]), hide_index=True, width="stretch")
            metric = st.segmented_control(
                "Compare", ["avg cost", "avg tokens", "median latency", "accuracy"],
                default="avg cost", key="ba_metric", label_visibility="collapsed")
            get = {"avg tokens": lambda e: e.avg_tokens, "avg cost": lambda e: e.avg_cost_usd,
                   "median latency": lambda e: None if e.median_latency_ms is None
                   else e.median_latency_ms / 1000,
                   "accuracy": lambda e: e.accuracy * 100}[metric or "avg cost"]
            vals = [get(e) for e in evs]
            f = go.Figure(go.Bar(
                x=[e.prompt_version for e in evs], y=vals,
                marker_color=["#22c55e" if e.prompt_version == "v1" else "#ef4444" for e in evs],
                text=[NA if v is None else f"{v:,.4g}" for v in vals], textposition="outside"))
            st.plotly_chart(base_layout(f, 240), width="stretch")
            st.caption("Measured on real calls, not inferred from the forecast. Latency is "
                       "reported as observed and isn't promised. " + source_badge(ev_r),
                       unsafe_allow_html=True)

    # ================================================================ evidence
    with st.expander("Evidence: recent traces & SQL"):
        tr_r = load("Recent traces (Langfuse)", backend.get_recent_traces, 8)
        if tr_r and tr_r.value:
            st.dataframe(pd.DataFrame(tr_r.value), hide_index=True, width="stretch",
                         column_config={
                             "url": st.column_config.LinkColumn("Langfuse", display_text="open ↗"),
                             "time": st.column_config.DatetimeColumn("time (UTC)", format="HH:mm"),
                             "cost_usd": st.column_config.NumberColumn("cost", format="$%.5f"),
                         })
            st.markdown(source_badge(tr_r), unsafe_allow_html=True)
        if fc:
            st.markdown(provenance(fc), unsafe_allow_html=True)
        st.markdown("**Worker metrics**")
        st.code(backend.WORKER_METRICS_SQL.strip(), language="sql")
        st.markdown("**History**")
        st.code(backend.HISTORY_SQL.strip(), language="sql")


def _recommendation_card(rec, sup_r):
    ttl = backend.ttl_seconds()
    remaining = backend.approval_seconds_left(rec.created_at, rec.cutoff_timestamp, ttl=ttl)
    left_s = max(0, math.ceil(remaining))
    with st.container(border=True):
        head = (badge(rec.action.value, f"act-{rec.action.value}")
                + badge(rec.status, f"st-{rec.status}"))
        if rec.action == Action.ROLLBACK_PROMPT:
            head += f"&nbsp; prompt <b>{rec.current_prompt}</b> → <b>{rec.target_prompt}</b>"
        st.markdown(head + "&nbsp;" + source_badge(sup_r), unsafe_allow_html=True)
        st.markdown(f"> {rec.reason}")
        meta = (f"`{rec.recommendation_id[:8]}` · forecast `{rec.forecast_id[:12]}` · "
                f"forecast P50 total {usd(rec.predicted_total, 3)} vs budget {usd(rec.budget_usd_next_10_min, 2)} · "
                f"{rec.created_at:%H:%M:%S} UTC")
        if rec.trace_url:
            meta += f" · [supervisor trace ↗]({rec.trace_url})"
        st.caption(meta)
        if rec.status != "PENDING":
            return
        if left_s > 0:
            st.markdown(f"**Human approval required.** Expires in ~{left_s}s.")
        else:
            st.warning("This recommendation has expired (forecast too old). Ask the supervisor again.")
        b1, b2, _ = st.columns([1, 1, 2])
        if b1.button(f"✅ Approve {rec.action.value}", type="primary", width="stretch",
                     key=f"ap-{rec.recommendation_id}", disabled=remaining <= 0):
            _decide(rec.recommendation_id, True)
        if b2.button("✖ Reject", width="stretch", key=f"rj-{rec.recommendation_id}"):
            _decide(rec.recommendation_id, False)


def _decide(rec_id: str, approved: bool):
    try:
        status = backend.decide(rec_id, approved, actor or "operator")
    except Exception as e:  # noqa: BLE001
        st.error(f"Decision failed: `{type(e).__name__}: {e}`. Nothing was applied.")
        return
    st.toast(f"{status}", icon="✅" if status == "EXECUTED" else "✖")
    st.cache_data.clear()
    st.rerun()


dashboard()
