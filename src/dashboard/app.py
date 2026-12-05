"""AgentWatch dashboard: one screen that tells the whole story.

Run from the repo root:  streamlit run src/dashboard/app.py
Flow: real traces -> forecast spend -> recommendation -> human approval -> measured result.
"""
from __future__ import annotations

import os
import sys
from datetime import timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import pandas as pd  # noqa: E402
import plotly.graph_objects as go  # noqa: E402
import streamlit as st  # noqa: E402

try:  # load .env locally if present (never committed)
    from dotenv import load_dotenv  # noqa: E402
    load_dotenv(ROOT / ".env")
except ImportError:
    pass

from src.common.contracts import Action  # noqa: E402
from src.dashboard import backend  # noqa: E402

st.set_page_config(page_title="AgentWatch", page_icon="🛰️", layout="wide")

LANGFUSE_URL = os.getenv("LANGFUSE_BASE_URL", "https://cloud.langfuse.com")
COLORS = {
    "actual": "#2563eb", "forecast": "#f97316", "band": "rgba(249,115,22,0.18)",
    "baseline": "#6b7280", "budget": "#dc2626", "v1": "rgba(34,197,94,0.08)",
    "v2": "rgba(239,68,68,0.08)",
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
      .block-container {padding-top: 1.5rem}
    </style>
    """,
    unsafe_allow_html=True,
)


# --------------------------------------------------------------------------- helpers
def badge(text: str, cls: str) -> str:
    return f'<span class="badge {cls}">{text}</span>'


def source_badge(r) -> str:
    """Badge for a backend.Result (or a bare source string)."""
    source = getattr(r, "source", r)
    if source == backend.LIVE:
        return badge("LIVE", "live")
    note = getattr(r, "note", "")
    return f'<span title="{note}">{badge("SAMPLE DATA", "sample")}</span>'


def load(label: str, fn, *args):
    """Call a backend getter. On failure show the error and return None, never fake data."""
    try:
        return fn(*args)
    except Exception as e:  # noqa: BLE001  (show any backend failure to the operator)
        st.error(f"**{label}** failed: `{type(e).__name__}: {e}`")
        return None


@st.cache_data(ttl=30, show_spinner=False)
def cached_minutes():
    return backend.get_minute_summaries()


@st.cache_data(ttl=30, show_spinner=False)
def cached_forecast():
    return backend.get_latest_forecast()


@st.cache_data(ttl=60, show_spinner=False)
def cached_backtest():
    return backend.get_backtest()


@st.cache_data(ttl=60, show_spinner=False)
def cached_evals():
    return backend.get_prompt_evals()


def fmt_usd(x: float | None, digits: int = 4) -> str:
    return "unknown" if x is None or x != x else f"${x:,.{digits}f}"


def version_segments(df: pd.DataFrame):
    """Contiguous runs of the same prompt version -> (start, end, version)."""
    versions = df["prompt_version"].ffill()
    segs, start, cur = [], None, None
    for t, v in zip(df["minute"], versions):
        if v is None or v != v:
            continue
        if v != cur:
            if cur is not None:
                segs.append((start, t, cur))
            start, cur = t, v
    if cur is not None:
        segs.append((start, df["minute"].iloc[-1] + timedelta(minutes=1), cur))
    return segs


def shade_versions(fig: go.Figure, df: pd.DataFrame):
    for s, e, v in version_segments(df):
        fig.add_vrect(x0=s, x1=e, fillcolor=COLORS.get(v, "rgba(0,0,0,0.04)"), line_width=0,
                      layer="below", annotation_text=f"prompt {v}",
                      annotation_position="top left", annotation_font_size=11)


def mark_approvals(fig: go.Figure, history):
    for a in history or []:
        if a.approved and a.execution_result.startswith("applied"):
            fig.add_vline(x=a.timestamp, line_dash="dot", line_color="#16a34a")
            fig.add_annotation(x=a.timestamp, y=1, yref="paper", text="approved",
                               showarrow=False, font=dict(color="#16a34a", size=11),
                               yanchor="bottom")


def add_band(fig: go.Figure, x, lo, hi, name="p10–p90"):
    fig.add_trace(go.Scatter(x=x, y=hi, line=dict(width=0), showlegend=False, hoverinfo="skip"))
    fig.add_trace(go.Scatter(x=x, y=lo, fill="tonexty", fillcolor=COLORS["band"],
                             line=dict(width=0), name=name))


def base_layout(fig: go.Figure, height: int = 340, ytitle: str = ""):
    fig.update_layout(height=height, margin=dict(l=10, r=10, t=30, b=10),
                      legend=dict(orientation="h", y=-0.18), yaxis_title=ytitle,
                      hovermode="x unified")
    return fig


def provenance(fc) -> str:
    w = fc.input_window
    src = badge("FIXTURE", "fixture") if fc.source == "fixture" else badge("LANGFUSE", "live")
    return (f"Forecast `{fc.forecast_id[:12]}` · `{fc.model_name}`@`{fc.model_revision[:8]}` · "
            f"{src} · input {w.observed_minutes}/{w.minutes} min known "
            f"({w.missing_minutes} missing) · baseline n={w.baseline.n} · "
            f"made {fc.created_at_utc:%H:%M} UTC")


# --------------------------------------------------------------------------- sidebar
with st.sidebar:
    st.title("🛰️ AgentWatch")
    st.caption("Track 5 · Agents watching agents")
    budget = st.number_input(
        "Demo budget (USD)", min_value=0.0, value=0.70, step=0.05, format="%.2f",
        help="Entered by the operator. The warning fires when recorded spend + the "
             "next-10-minute forecast exceeds it.",
    )
    use_p90 = st.toggle("Warn on p90 (conservative)", value=True,
                        help="Off = compare using the median (p50) forecast.")
    auto = st.toggle("Auto-refresh every 30 s", value=False)
    if st.button("↻ Refresh data", width="stretch"):
        st.cache_data.clear()
        st.rerun()
    st.divider()
    st.link_button("Open Langfuse project", LANGFUSE_URL, width="stretch")
    st.caption("Forecasts: Timestral · Decisions: Mistral Large 4 · Data: ClickHouse · "
               "Traces: Langfuse")


# --------------------------------------------------------------------------- dashboard
@st.fragment(run_every=30 if auto else None)
def dashboard():
    minutes_r = load("Minute summaries (ClickHouse)", cached_minutes)
    forecast_r = load("Forecast (Timestral)", cached_forecast)
    active_r = load("Active prompt version", backend.get_active_prompt_version)
    history_r = load("Action history", backend.get_action_history)

    results = [r for r in (minutes_r, forecast_r, active_r, history_r) if r]
    any_sample = any(r.source == backend.SAMPLE for r in results)

    head_l, head_r = st.columns([3, 2])
    head_l.markdown("## Support agent: spend monitor")
    head_r.markdown(
        "<div style='text-align:right;padding-top:1.2rem'>"
        + source_badge(backend.SAMPLE if any_sample else backend.LIVE)
        + "<span style='color:#6b7280;font-size:.85rem'>controlled workload using real API calls</span>"
        + "</div>",
        unsafe_allow_html=True,
    )
    if any_sample:
        reasons = sorted({r.note for r in results if r.source == backend.SAMPLE and r.note})
        st.warning("Some panels show **SAMPLE DATA** because the real modules aren't connected yet. "
                   "Don't present these numbers as results."
                   + ("\n\n" + "\n".join(f"- {x}" for x in reasons) if reasons else ""),
                   icon="⚠️")

    df = (pd.DataFrame([m.model_dump() for m in minutes_r.value])
          if minutes_r and minutes_r.value else pd.DataFrame())
    fc = forecast_r.value if forecast_r else None
    if forecast_r and fc is None:
        st.info(f"Forecast: {forecast_r.note}")
    history = history_r.value if history_r else []

    # ---- 1. KPIs + budget warning
    if not df.empty:
        known = df["cost_usd"].dropna()
        unknown_n = int(df["cost_usd"].isna().sum())
        spent = float(known.sum())
        rate = float(known.tail(5).mean()) if len(known) else None
        start_rate = float(known.head(5).mean()) if len(known) else None
        proj = (fc.total_p90 if use_p90 else fc.total_p50) if fc else None
        k = st.columns(5)
        k[0].metric("Recorded spend", fmt_usd(spent, 3),
                    help=f"{unknown_n} minute(s) with unknown cost are not counted as $0.")
        k[1].metric("Spend rate (last 5 known min)",
                    f"{fmt_usd(rate)}/min" if rate is not None else "unknown",
                    delta=(f"{(rate / start_rate - 1) * 100:+.0f}% vs start"
                           if rate and start_rate else None),
                    delta_color="inverse")
        k[2].metric("Budget remaining", fmt_usd(budget - spent, 3))
        k[3].metric(f"Next 10 min ({'p90' if use_p90 else 'p50'})",
                    fmt_usd(proj, 3) if proj is not None else "n/a",
                    help=(f"p50 {fmt_usd(fc.total_p50, 3)} · p90 {fmt_usd(fc.total_p90, 3)} "
                          "(sum of per-minute quantiles)") if fc else None)
        k[4].metric("Active prompt", active_r.value if active_r else "?")
        if unknown_n:
            st.caption(f"⚠️ {unknown_n} of {len(df)} minutes have **unknown cost** (missing "
                       "price or no captured calls). They show as gaps, not $0.")

        if proj is not None:
            total = spent + proj
            if total > budget:
                st.error(f"**Budget warning:** recorded {fmt_usd(spent, 3)} + forecast "
                         f"{fmt_usd(proj, 3)} = **{fmt_usd(total, 3)}** exceeds the "
                         f"{fmt_usd(budget, 2)} budget. *Assumes the workload keeps running "
                         f"as it is now.*", icon="🚨")
            else:
                st.success(f"Within budget: {fmt_usd(total, 3)} projected against {fmt_usd(budget, 2)} "
                           f"(assumes the workload keeps running as it is now).", icon="✅")

    # ---- 2. Cost: actual vs forecast
    st.markdown("### Cost: actual vs Timestral forecast")
    if not df.empty:
        cumulative = st.segmented_control("View", ["Per minute", "Cumulative"],
                                          default="Per minute", key="cost_view",
                                          label_visibility="collapsed") == "Cumulative"
        fig = go.Figure()
        shade_versions(fig, df)
        y_act = df["cost_usd"].fillna(0).cumsum() if cumulative else df["cost_usd"]
        fig.add_trace(go.Scatter(x=df["minute"], y=y_act,
                                 name="recorded (cumulative)" if cumulative else "actual",
                                 line=dict(color=COLORS["actual"], width=2.5)))
        if fc:
            ts = fc.future_timestamps_utc
            offset = float(df["cost_usd"].fillna(0).sum()) if cumulative else 0.0

            def acc(xs):
                if not cumulative:
                    return xs
                out, s = [], offset
                for x in xs:
                    s += x
                    out.append(s)
                return out

            add_band(fig, ts, acc(fc.p10), acc(fc.p90))
            fig.add_trace(go.Scatter(x=ts, y=acc(fc.p50), name="forecast p50",
                                     line=dict(color=COLORS["forecast"], dash="dash", width=2.5)))
            fig.add_vline(x=fc.cutoff_utc, line_color="#111827", line_width=1)
            fig.add_annotation(x=fc.cutoff_utc, y=1, yref="paper", text="forecast cutoff",
                               showarrow=False, xanchor="right", yanchor="bottom",
                               font=dict(size=11))
        if cumulative:
            fig.add_hline(y=budget, line_color=COLORS["budget"], line_dash="dot",
                          annotation_text=f"budget {fmt_usd(budget, 2)}")
        mark_approvals(fig, history)
        st.plotly_chart(base_layout(fig, 380, "USD" if cumulative else "USD / min"), width="stretch")
        if fc:
            st.caption(provenance(fc) + " " + source_badge(forecast_r), unsafe_allow_html=True)

        # ---- 3. Supporting charts
        c1, c2 = st.columns(2)
        with c1:
            st.markdown("##### Tokens / min")
            f = go.Figure(go.Bar(x=df["minute"], y=df["tokens"], marker_color="#64748b"))
            shade_versions(f, df)
            mark_approvals(f, history)
            st.plotly_chart(base_layout(f, 240, "tokens"), width="stretch")
        with c2:
            st.markdown("##### Avg worker call duration")
            f = go.Figure(go.Scatter(x=df["minute"], y=df["avg_duration_ms"] / 1000,
                                     line=dict(color="#0f766e")))
            shade_versions(f, df)
            mark_approvals(f, history)
            st.plotly_chart(base_layout(f, 240, "seconds"), width="stretch")

    st.divider()

    # ---- 4. Recommendation + approval   |   5. Action history
    left, right = st.columns([3, 2], gap="large")
    with left:
        st.markdown("### Supervisor recommendation")
        rec_r = load("Recommendation (Mistral Large 4)", backend.get_recommendation)
        rec = rec_r.value if rec_r else None
        if rec_r and rec is None:
            st.info("No recommendation pending.")
        if rec:
            decided = next((a for a in history if a.recommendation_id == rec.id), None)
            with st.container(border=True):
                st.markdown(
                    badge(rec.action.value, f"act-{rec.action.value}")
                    + (f"&nbsp; prompt <b>{rec.current_prompt_version}</b> → "
                       f"<b>{rec.proposed_prompt_version}</b>"
                       if rec.action == Action.ROLLBACK_PROMPT else "")
                    + f"&nbsp;&nbsp;{source_badge(rec_r)}",
                    unsafe_allow_html=True,
                )
                st.markdown(f"> {rec.explanation}")
                meta = (f"`{rec.id}` · based on forecast `{rec.forecast_id[:12]}` · "
                        f"{rec.created_at:%H:%M} UTC")
                if rec.trace_url:
                    meta += f" · [supervisor trace ↗]({rec.trace_url})"
                st.caption(meta)

                if rec.evidence:
                    st.markdown("**Prompt-test evidence (same tickets)**")
                    st.dataframe(pd.DataFrame([{
                        "prompt": e.prompt_version,
                        "accuracy": f"{e.correct}/{e.tickets}",
                        "avg tokens": round(e.avg_tokens),
                        "avg cost": fmt_usd(e.avg_cost_usd, 5),
                        "median latency": f"{e.median_latency_ms / 1000:.2f}s",
                    } for e in rec.evidence]), hide_index=True, width="stretch")

                if decided:
                    (st.success if decided.approved else st.info)(
                        f"{'Approved' if decided.approved else 'Rejected'} at "
                        f"{decided.timestamp:%H:%M:%S} UTC: {decided.execution_result}")
                else:
                    st.markdown("**Human approval required before anything changes.**")
                b1, b2, _ = st.columns([1, 1, 2])
                pending = st.session_state.get("pending_decision") == rec.id
                disabled = decided is not None or pending
                if b1.button(f"✅ Approve {rec.action.value}", type="primary",
                             disabled=disabled, width="stretch", key=f"ap-{rec.id}"):
                    _decide(rec, True)
                if b2.button("✖ Reject", disabled=disabled, width="stretch",
                             key=f"rj-{rec.id}"):
                    _decide(rec, False)

    with right:
        st.markdown("### Action history")
        if history:
            st.dataframe(pd.DataFrame([{
                "time (UTC)": a.timestamp.strftime("%H:%M:%S"),
                "recommendation": a.recommendation_id,
                "decision": "approved" if a.approved else "rejected",
                "result": a.execution_result,
            } for a in reversed(history)]), hide_index=True, width="stretch")
        elif history_r:
            st.caption("No decisions yet.")
        if history_r:
            st.markdown(source_badge(history_r), unsafe_allow_html=True)

    st.divider()

    # ---- 6. Before / after   |   7. Backtest
    left, right = st.columns(2, gap="large")
    with left:
        st.markdown("### Measured result: v1 vs v2 on identical tickets")
        ev_r = load("Prompt evaluation", cached_evals)
        if ev_r and ev_r.value:
            evs = ev_r.value
            st.dataframe(pd.DataFrame([{
                "prompt": e.prompt_version, "correct": f"{e.correct}/{e.tickets}",
                "accuracy": f"{e.accuracy:.0%}", "avg tokens": round(e.avg_tokens),
                "avg cost / ticket": fmt_usd(e.avg_cost_usd, 5),
                "median latency": f"{e.median_latency_ms / 1000:.2f}s",
            } for e in evs]), hide_index=True, width="stretch")
            metric = st.segmented_control(
                "Compare", ["avg tokens", "avg cost", "median latency", "accuracy"],
                default="avg cost", key="ba_metric", label_visibility="collapsed")
            getter = {
                "avg tokens": lambda e: e.avg_tokens, "avg cost": lambda e: e.avg_cost_usd,
                "median latency": lambda e: e.median_latency_ms / 1000,
                "accuracy": lambda e: e.accuracy * 100,
            }[metric or "avg cost"]
            vals = [getter(e) for e in evs]
            f = go.Figure(go.Bar(x=[e.prompt_version for e in evs], y=vals,
                                 marker_color=["#22c55e" if e.prompt_version == "v1" else "#ef4444"
                                               for e in evs],
                                 text=["unknown" if v is None else f"{v:,.4g}" for v in vals],
                                 textposition="outside"))
            st.plotly_chart(base_layout(f, 260), width="stretch")
            st.caption("Measured on real calls, not inferred from the forecast. "
                       "Latency is reported as observed and isn't promised. "
                       + source_badge(ev_r), unsafe_allow_html=True)

    with right:
        st.markdown("### Backtest: frozen 10-minute holdout")
        bt_r = load("Backtest", cached_backtest)
        if bt_r and bt_r.value is None:
            st.info(bt_r.note or "No backtest yet.")
        if bt_r and bt_r.value:
            bt = bt_r.value
            m = st.columns(3)
            m[0].metric("MAE Timestral", f"{fmt_usd(bt.mae_usd_per_min, 5)}/min")
            m[1].metric("MAE baseline", f"{fmt_usd(bt.baseline_mae_usd_per_min, 5)}/min",
                        help="Average of the 5 preceding known minutes, repeated forward")
            m[2].metric("Total: pred / actual",
                        f"{fmt_usd(bt.predicted_total_usd_observed_minutes, 3)} / "
                        f"{fmt_usd(bt.actual_total_usd_observed_minutes, 3)}",
                        help="Summed over the observed holdout minutes only")
            f = go.Figure()
            if bt.history:
                f.add_trace(go.Scatter(x=bt.history_timestamps, y=bt.history,
                                       name="input (seen)", line=dict(color="#94a3b8")))
            if bt.predicted_p10 and bt.predicted_p90:
                add_band(f, bt.timestamps, bt.predicted_p10, bt.predicted_p90)
            f.add_trace(go.Scatter(x=bt.timestamps, y=bt.actual, name="actual (hidden)",
                                   line=dict(color=COLORS["actual"], width=2.5)))
            f.add_trace(go.Scatter(x=bt.timestamps, y=bt.predicted, name="Timestral p50",
                                   line=dict(color=COLORS["forecast"], dash="dash", width=2.5)))
            f.add_trace(go.Scatter(x=bt.timestamps, y=bt.baseline, name="baseline",
                                   line=dict(color=COLORS["baseline"], dash="dot")))
            if bt.cutoff_utc:
                f.add_vline(x=bt.cutoff_utc, line_color="#111827", line_width=1)
            st.plotly_chart(base_layout(f, 300, "USD / min"), width="stretch")
            verdict = ("Timestral beat the baseline." if bt.model_beats_baseline
                       else "**The baseline beat Timestral on this holdout.** We report it as measured.")
            st.caption(
                f"{verdict} Protocol **{bt.protocol}** · scored on {bt.n_observed}/{bt.n_targets} "
                f"known minutes · p10–p90 coverage {bt.p10_p90_coverage:.0%} · forecast "
                f"`{bt.forecast_id[:12]}`. The holdout minutes were never in the input. "
                f"This is a small prototype sample. {source_badge(bt_r)}",
                unsafe_allow_html=True)

    st.divider()

    # ---- 8. Evidence / traces
    st.markdown("### Evidence")
    tr_r = load("Recent traces (Langfuse)", backend.get_recent_traces, 8)
    if tr_r and tr_r.value:
        tdf = pd.DataFrame(tr_r.value)
        st.dataframe(
            tdf, hide_index=True, width="stretch",
            column_config={
                "url": st.column_config.LinkColumn("Langfuse", display_text="open trace ↗"),
                "time": st.column_config.DatetimeColumn("time (UTC)", format="HH:mm"),
                "cost_usd": st.column_config.NumberColumn("cost", format="$%.5f"),
            },
        )
        st.markdown(source_badge(tr_r), unsafe_allow_html=True)
    with st.expander("Forecast inputs & SQL"):
        if fc:
            st.markdown(provenance(fc), unsafe_allow_html=True)
        st.code(backend.MINUTE_SUMMARY_SQL, language="sql")


def _decide(rec, approved: bool):
    # Block double-submits inside this session. The backend enforces idempotency too.
    st.session_state["pending_decision"] = rec.id
    try:
        res = backend.decide(rec, approved)
        st.toast(res.value.execution_result, icon="✅" if approved else "✖")
    except Exception as e:  # noqa: BLE001
        st.session_state.pop("pending_decision", None)
        st.error(f"Decision failed: `{type(e).__name__}: {e}`. Nothing was applied.")
        return
    st.cache_data.clear()
    st.rerun()


dashboard()
