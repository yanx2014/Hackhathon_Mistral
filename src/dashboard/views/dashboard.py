"""AgentWatch dashboard. Operator questions first, details below.

  Top:   status tiles (budget · supervisor · worker · data), the action panel
         (approve / reject / ask the supervisor) and the Watch → Measure flow strip.
  Tabs:  Spend (block 1 + 2) · Forecast (block 3) · Before / after and Decisions (block 4).

Page of the multipage app; run from the repo root:  streamlit run src/dashboard/app.py
"""
from __future__ import annotations

import math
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
from src.dashboard import backend, sample_data, ui  # noqa: E402
from src.dashboard.ui import PLOT as COLORS, badge, esc, source_badge  # noqa: E402

NA = "unavailable"
ACTION_TEXT = {
    Action.KEEP: "Keep running as is",
    Action.ROLLBACK_PROMPT: "Roll back the prompt",
    Action.PAUSE: "Pause the worker",
}
STEPS = ["Watch", "Forecast", "Decide", "Approve", "Measure"]


# --------------------------------------------------------------------------- helpers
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
                      hovermode="x unified", template="plotly_white",
                      plot_bgcolor="#FFFFFF", paper_bgcolor="rgba(0,0,0,0)",
                      font=dict(family="system-ui, sans-serif", size=12, color=ui.NAVY))
    fig.update_yaxes(rangemode="tozero", gridcolor="#EAF6FF", zerolinecolor="#CBD5E1")
    fig.update_xaxes(gridcolor="#F4FAFF")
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
            fig.add_vline(x=a.timestamp, line_dash="dot", line_color=ui.OK)
            fig.add_annotation(x=a.timestamp, y=1, yref="paper", text=f"approved {a.action or ''}",
                               showarrow=False, font=dict(color=ui.OK, size=11),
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
def cached(name: str, scenario: str, *args):
    """Cache read-only blocks per scenario. Supervision state is never cached."""
    return getattr(backend, name)(*args)


# --------------------------------------------------------------------------- settings
cfg = ui.settings()   # shared sidebar (src/dashboard/ui.py), rendered by the router
live, budget, actor, auto = cfg.live, cfg.budget, cfg.actor, cfg.auto_refresh
scenario_key = cfg.scenario_key
worker_minutes = st.sidebar.selectbox("Worker metrics window (minutes)", (10, 30, 60)) if live else 60


# --------------------------------------------------------------------------- status
def budget_tile(bc) -> str:
    if budget <= 0:
        return ui.pixel_tile("Budget · next 10 min", "set a budget",
                             "Enter it in the sidebar.", "unknown", meter=ui.pixel_meter(None))
    if bc.at_risk is None:
        return ui.pixel_tile("Budget · next 10 min", NA, "No forecast yet, so it can't be checked.",
                             "unknown", meter=ui.pixel_meter(None))
    frac = bc.forecast_p50_usd / budget
    value = f"{usd(bc.forecast_p50_usd, 3)} / {usd(budget, 2)}"
    if bc.at_risk:
        tone, sub = "risk", f"<b>OVER budget</b> ({frac:.0%}). P90 {usd(bc.forecast_p90_usd, 3)}."
    elif bc.p90_at_risk:
        tone, sub = "warn", f"Within on P50 ({frac:.0%}), but P90 {usd(bc.forecast_p90_usd, 3)} is over."
    else:
        tone, sub = "ok", f"Within budget ({frac:.0%}). P90 {usd(bc.forecast_p90_usd, 3)}."
    return ui.pixel_tile("Budget · next 10 min", value, sub, tone, meter=ui.pixel_meter(frac),
                         title="Forecast P50 total for the next 10 minutes vs your budget")


def supervisor_tile(sup) -> str:
    if sup is None:
        return ui.pixel_tile("Supervisor", NA, "", "unknown")
    if sup.pending:
        r = sup.pending
        return ui.pixel_tile("Supervisor", "Decision waiting",
                             f"<b>{esc(ACTION_TEXT[r.action])}</b>. Approve or reject below.",
                             "action", pulse=True)
    if sup.latest:
        r = sup.latest
        return ui.pixel_tile("Supervisor", r.action.value.replace("_", " ").title(),
                             f"Last recommendation · {esc(r.status.lower())}", "info")
    return ui.pixel_tile("Supervisor", "No decision yet", "Ask it below when the data is ready.",
                         "unknown")


def worker_tile(sup) -> str:
    if sup is None:
        return ui.pixel_tile("Worker", NA, "", "unknown")
    state = "paused" if sup.paused else "running"
    return ui.pixel_tile("Worker", f"Prompt {sup.active_prompt}", f"Support agent is <b>{state}</b>.",
                         "warn" if sup.paused else "ok")


def data_tile() -> str:
    if live:
        return ui.pixel_tile("Data", "LIVE", "ClickHouse + Langfuse, real API calls.", "ok")
    return ui.pixel_tile("Data", "SAMPLE", f"Scenario <b>{esc(sample_data.scenario())}</b>. "
                         "Not real results.", "warn", title=backend._CH_REASON)


def flow_state(wm, fc, sup, evals) -> tuple[set[int], int | None]:
    done = set()
    if wm and wm.cost_usd is not None:
        done.add(0)
    if fc is not None:
        done.add(1)
    if sup and (sup.pending or sup.latest):
        done.add(2)
    if sup and sup.decisions and not sup.pending:
        done.add(3)
    if any(e.tickets for e in evals or []):
        done.add(4)
    now = next((i for i in range(len(STEPS)) if i not in done), None)
    return done, now


# --------------------------------------------------------------------------- dashboard
@st.fragment(run_every=30 if auto else None)
def dashboard():
    wm_r = load("Worker metrics", cached, "get_worker_metrics", scenario_key, worker_minutes)
    hist_r = load("History", cached, "get_cost_history", scenario_key)
    fc_r = load("Forecast", cached, "get_latest_forecast", scenario_key)
    ev_r = load("Prompt evaluation", cached, "get_prompt_evals", scenario_key)
    sup_r = load("Supervision", backend.get_supervision)

    wm = wm_r.value if wm_r else None
    df = (pd.DataFrame([p.model_dump() for p in hist_r.value])
          if hist_r and hist_r.value else pd.DataFrame())
    fc = fc_r.value if fc_r else None
    evals = ev_r.value if ev_r else []
    sup = sup_r.value if sup_r else None
    decisions = sup.decisions if sup else []
    spend = wm.cost_usd if wm else None
    bc = budget_check(budget, fc, spend)

    # ================================================================ top: what matters now
    ui.page_title("Support agent · spend monitor",
                  "Is the agent about to overspend, and is there a decision waiting for you?",
                  ui.data_badge(live))
    ui.tiles([budget_tile(bc), supervisor_tile(sup), worker_tile(sup), data_tile()])
    done, now = flow_state(wm, fc, sup, evals)
    st.markdown(ui.flow_strip(STEPS, done, now), unsafe_allow_html=True)
    action_panel(sup, sup_r, spend, fc, evals, hist_r)

    # ================================================================ details
    t_spend, t_fc, t_ba, t_dec = st.tabs(["Spend", "Forecast", "Before / after", "Decisions & evidence"])
    with t_spend:
        spend_tab(wm, wm_r, df, hist_r, decisions)
    with t_fc:
        forecast_tab(fc, fc_r, df)
    with t_ba:
        before_after_tab(ev_r)
    with t_dec:
        decisions_tab(sup, sup_r, fc)


# --------------------------------------------------------------------------- action panel
def action_panel(sup, sup_r, spend, fc, evals, hist_r):
    if sup is None:
        st.info(f"Supervision {NA}: {sup_r.note if sup_r else 'error'}")
        return
    if sup.pending:
        _pending_panel(sup.pending, sup_r)
        return
    blockers = backend.recommendation_blockers(spend, fc, budget)
    if sup.paused:
        blockers.append("the worker is paused")
    with st.container(key="aw-panel-ask"):
        left, right = st.columns([3, 2], vertical_alignment="center")
        with left:
            st.markdown('<div class="aw-panel-h">Next step: ask the supervisor</div>',
                        unsafe_allow_html=True)
            if blockers:
                st.markdown("".join(f'<div class="aw-check"><b>✗</b> {esc(b)}</div>' for b in blockers),
                            unsafe_allow_html=True)
                st.caption("The supervisor can be asked once these are resolved.")
            else:
                st.markdown('<div class="aw-check"><b>✓</b> Forecast, spend and budget are ready. '
                            "Mistral Large 4 will recommend KEEP, ROLLBACK or PAUSE. "
                            "Nothing happens until you approve.</div>", unsafe_allow_html=True)
        with right:
            ask = st.button("Ask supervisor" if live else "Ask supervisor (sample)",
                            icon=":material/psychology:", type="primary", key="big-ask",
                            disabled=bool(blockers), width="stretch")
    if ask:
        try:
            with st.spinner("Supervisor is deciding…"):
                backend.request_recommendation(
                    spend, fc, budget, evals,
                    recent_cost_usd_per_min=backend.recent_worker_cost(hist_r.value if hist_r else []))
            st.rerun()
        except Exception as e:  # noqa: BLE001
            st.error(f"Supervisor request failed: `{type(e).__name__}: {e}`")


def _pending_panel(rec, sup_r):
    ttl = backend.ttl_seconds()
    remaining = backend.approval_seconds_left(rec.created_at, rec.cutoff_timestamp, ttl=ttl)
    left_s = max(0, math.ceil(remaining))
    with st.container(key="aw-panel-action"):
        left, right = st.columns([3, 2], vertical_alignment="center")
        with left:
            what = ACTION_TEXT[rec.action]
            if rec.action == Action.ROLLBACK_PROMPT:
                what += f": {rec.current_prompt} → {rec.target_prompt}"
            st.markdown(f'<div class="aw-panel-h">Decision waiting · {esc(what)}</div>'
                        + badge(rec.action.value, f"act-{rec.action.value}")
                        + badge("NEEDS YOUR APPROVAL", "st-PENDING") + source_badge(sup_r)
                        + f'<div class="aw-reason">{esc(rec.reason)}</div>',
                        unsafe_allow_html=True)
            meta = (f"Forecast P50 {usd(rec.predicted_total, 3)} vs budget "
                    f"{usd(rec.budget_usd_next_10_min, 2)} · `{rec.recommendation_id[:8]}` · "
                    f"{rec.created_at:%H:%M:%S} UTC")
            if rec.trace_url:
                meta += f" · [supervisor trace ↗]({rec.trace_url})"
            st.caption(meta)
        with right:
            if left_s > 0:
                st.markdown(f'<div class="tone-warn"><div class="aw-check">Expires in '
                            f'<b>{left_s}s</b></div>{ui.pixel_meter(remaining / ttl)}</div>',
                            unsafe_allow_html=True)
            else:
                st.warning("Expired: the forecast is too old. Reject it and ask again.")
            b1, b2 = st.columns(2)
            if b1.button("Approve", icon=":material/check:", type="primary", width="stretch",
                         key=f"big-approve-{rec.recommendation_id}", disabled=remaining <= 0):
                _decide(rec.recommendation_id, True)
            if b2.button("Reject", icon=":material/close:", width="stretch",
                         key=f"big-reject-{rec.recommendation_id}"):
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


# --------------------------------------------------------------------------- tabs
def spend_tab(wm, wm_r, df, hist_r, decisions):
    if wm:
        if wm.cost_usd is None:
            cost_help = ("No worker calls in the window." if wm.request_count == 0 else
                         f"{wm.request_count - wm.cost_known_requests} of {wm.request_count} "
                         "worker calls have no provider cost.")
        else:
            cost_help = f"All {wm.request_count} worker calls priced."
        st.markdown(f"##### Worker, last {worker_minutes} min")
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
            st.caption(":material/info: " + " ".join(notes))

    st.markdown("##### Cost per minute")
    if not df.empty and df["cost_usd"].isna().all():
        st.caption(f"Worker cost is {NA} for every minute in this window. "
                   "Captured calls per minute are shown instead.")
        fig = go.Figure([
            go.Bar(x=df["minute_utc"], y=df["requests"], name="worker calls",
                   marker_color=COLORS["actual"]),
            go.Bar(x=df["minute_utc"], y=df["unattributed"], name="unattributed (agent_role=unknown)",
                   marker_color=COLORS["muted"]),
        ])
        fig.update_layout(barmode="stack")
        mark_decisions(fig, decisions)
        st.plotly_chart(base_layout(fig, 260, "calls / min"), width="stretch")
    elif not df.empty:
        fig = go.Figure()
        shade_versions(fig, df)
        fig.add_trace(go.Scatter(x=df["minute_utc"], y=df["cost_usd"], name="worker cost",
                                 mode="lines+markers", marker=dict(size=5, symbol="square"),
                                 line=dict(color=COLORS["actual"], width=2.5, shape="hv")))
        mark_decisions(fig, decisions)
        st.plotly_chart(base_layout(fig, 300, "USD / min"), width="stretch")
        c1, c2 = st.columns(2)
        with c1:
            st.markdown("##### Tokens per minute")
            f = go.Figure([
                go.Bar(x=df["minute_utc"], y=df["input_tokens"], name="input", marker_color=COLORS["in"]),
                go.Bar(x=df["minute_utc"], y=df["output_tokens"], name="output", marker_color=COLORS["out"]),
            ])
            f.update_layout(barmode="stack")
            shade_versions(f, df)
            st.plotly_chart(base_layout(f, 240, "tokens"), width="stretch")
        with c2:
            st.markdown("##### Average latency")
            f = go.Figure(go.Scatter(x=df["minute_utc"], y=df["avg_latency_ms"] / 1000,
                                     line=dict(color=COLORS["actual"], shape="hv")))
            shade_versions(f, df)
            st.plotly_chart(base_layout(f, 240, "seconds"), width="stretch")
    if not df.empty:
        n_na = int(df["cost_usd"].isna().sum())
        n_un = int((df["unattributed"] > 0).sum())
        st.caption(f"{n_na}/{len(df)} minutes with worker cost {NA} (gaps, not $0) · "
                   f"{n_un} minutes contain unattributed calls · " + source_badge(hist_r),
                   unsafe_allow_html=True)


def forecast_tab(fc, fc_r, df):
    left, right = st.columns([3, 2], gap="large")
    with left:
        st.markdown("##### Next 10 minutes (Timestral)")
        if fc is None:
            st.info(f"Forecast {NA}: {fc_r.note if fc_r else 'error'}", icon=":material/hourglass_empty:")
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
            if budget > 0:
                f.add_trace(go.Scatter(x=[ts[0], ts[-1]], y=[budget / 10] * 2, mode="lines",
                                       name="budget ÷ 10 per min",
                                       line=dict(color=COLORS["budget"], dash="dot", width=2)))
            f.add_vline(x=fc.cutoff_utc, line_color=ui.NAVY, line_width=1)
            f.add_annotation(x=fc.cutoff_utc, y=1, yref="paper", text="now", showarrow=False,
                             xanchor="right", yanchor="bottom", font=dict(size=11))
            st.plotly_chart(base_layout(f, 320, "USD / min"), width="stretch")
            m = st.columns(3)
            m[0].metric("Next 10 min P10", usd(sum(fc.p10), 3))
            m[1].metric("Next 10 min P50", usd(fc.total_p50, 3))
            m[2].metric("Next 10 min P90", usd(fc.total_p90, 3),
                        help="Sums of per-minute quantiles, not a quantile of the total.")
            st.caption(provenance(fc) + " " + source_badge(fc_r), unsafe_allow_html=True)
    with right:
        st.markdown("##### Is the forecast any good?")
        bt_r = load("Backtest", cached, "get_backtest", scenario_key)
        if bt_r and bt_r.value is None:
            st.info(f"Backtest {NA}: {bt_r.note}", icon=":material/hourglass_empty:")
        if bt_r and bt_r.value:
            bt = bt_r.value
            m = st.columns(2)
            m[0].metric("Error · Timestral", f"{usd(bt.mae_usd_per_min, 5)}/min",
                        help="Mean absolute error on a frozen 10-minute holdout")
            m[1].metric("Error · baseline", f"{usd(bt.baseline_mae_usd_per_min, 5)}/min",
                        help="Average of the 5 preceding known minutes, repeated forward")
            f = go.Figure()
            if bt.history:
                f.add_trace(go.Scatter(x=bt.history_timestamps, y=bt.history, name="input",
                                       line=dict(color="#94A3B8")))
            if bt.predicted_p10 and bt.predicted_p90:
                add_band(f, bt.timestamps, bt.predicted_p10, bt.predicted_p90)
            f.add_trace(go.Scatter(x=bt.timestamps, y=bt.actual, name="actual (hidden)",
                                   line=dict(color=COLORS["actual"], width=2.5)))
            f.add_trace(go.Scatter(x=bt.timestamps, y=bt.predicted, name="P50",
                                   line=dict(color=COLORS["forecast"], dash="dash")))
            f.add_trace(go.Scatter(x=bt.timestamps, y=bt.baseline, name="baseline",
                                   line=dict(color=COLORS["baseline"], dash="dot")))
            if bt.cutoff_utc:
                f.add_vline(x=bt.cutoff_utc, line_color=ui.NAVY, line_width=1)
            st.plotly_chart(base_layout(f, 240, "USD / min"), width="stretch")
            verdict = ("Timestral beat the baseline." if bt.model_beats_baseline
                       else "**The baseline beat Timestral on this holdout.** Reported as measured.")
            st.caption(f"{verdict} Protocol **{bt.protocol}** · {bt.n_observed}/{bt.n_targets} "
                       f"known minutes · P10–P90 coverage {bt.p10_p90_coverage:.0%} · "
                       f"pred {usd(bt.predicted_total_usd_observed_minutes, 3)} vs actual "
                       f"{usd(bt.actual_total_usd_observed_minutes, 3)} · "
                       + source_badge(bt_r), unsafe_allow_html=True)


def before_after_tab(ev_r):
    st.markdown("##### V1 vs V2 on the same tickets")
    if ev_r and not ev_r.value:
        st.info(f"Before/after metrics {NA}: {ev_r.note or 'no evaluation results yet'}.")
    if not (ev_r and ev_r.value):
        return
    evs = ev_r.value
    left, right = st.columns([2, 3], gap="large")
    with left:
        st.dataframe(pd.DataFrame([{
            "prompt": e.prompt_version, "correct": f"{e.correct}/{e.tickets}",
            "avg tokens": num(e.avg_tokens), "avg cost": usd(e.avg_cost_usd, 5),
            "median latency": secs(e.median_latency_ms),
        } for e in evs]), hide_index=True, width="stretch")
        metric = st.segmented_control(
            "Compare", ["avg cost", "avg tokens", "median latency", "accuracy"],
            default="avg cost", key="ba_metric")
    get = {"avg tokens": lambda e: e.avg_tokens, "avg cost": lambda e: e.avg_cost_usd,
           "median latency": lambda e: None if e.median_latency_ms is None
           else e.median_latency_ms / 1000,
           "accuracy": lambda e: e.accuracy * 100}[metric or "avg cost"]
    vals = [get(e) for e in evs]
    with right:
        f = go.Figure(go.Bar(
            x=[e.prompt_version for e in evs], y=vals,
            marker_color=[COLORS["bar_v1"] if e.prompt_version.lower() == "v1" else COLORS["bar_v2"]
                          for e in evs],
            marker_line=dict(color=ui.NAVY, width=2),
            text=[NA if v is None else f"{v:,.4g}" for v in vals], textposition="outside"))
        st.plotly_chart(base_layout(f, 260), width="stretch")
    st.caption("Measured on real calls, not inferred from the forecast. Latency is "
               "reported as observed and isn't promised. " + source_badge(ev_r),
               unsafe_allow_html=True)


def decisions_tab(sup, sup_r, fc):
    if sup is not None:
        s = st.columns(3)
        s[0].metric("Active prompt", sup.active_prompt or NA)
        s[1].metric("Worker", "paused" if sup.paused else "running")
        s[2].metric("Decisions", len(sup.decisions))
        if sup.latest and not sup.pending:
            r = sup.latest
            st.markdown(f"##### Latest recommendation "
                        + badge(r.action.value, f"act-{r.action.value}") + badge(r.status, f"st-{r.status}"),
                        unsafe_allow_html=True)
            st.markdown(f'<div class="aw-reason">{esc(r.reason)}</div>', unsafe_allow_html=True)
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


dashboard()
