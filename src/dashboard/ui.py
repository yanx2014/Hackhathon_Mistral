"""Shared design system and sidebar for both pages (Dashboard, Assistant).

Look: sky blue + white + a Mistral-inspired orange pixel gradient, square corners, hard
"pixel" shadows and a pixel font for headings, big numbers, badges and buttons. Body text
stays a normal sans so it remains readable. Our own pixel "AW" mark (not Mistral's logo).

The router (app.py) calls `inject_css()` and `sidebar()` on every page, so the budget,
operator and data-mode controls are shared and survive page switches. Pages read them via
`settings()`.
"""
from __future__ import annotations

import html
import os
from dataclasses import dataclass
from typing import Iterable, Optional

import streamlit as st

from src.dashboard import backend, sample_data

LANGFUSE_URL = os.getenv("LANGFUSE_BASE_URL", "https://cloud.langfuse.com")

# --------------------------------------------------------------------------- palette
NAVY = "#0B1B2B"
SKY = "#38BDF8"
SKY_DEEP = "#0369A1"
SKY_TINT = "#EAF6FF"
ORANGE = "#FF7000"
ORANGE_2 = "#FF9A00"
ORANGE_3 = "#FFC300"
ORANGE_4 = "#FFE066"
OK = "#0EA5A4"
WARN = "#FF9A00"
RISK = "#E8440B"
UNKNOWN = "#94A3B8"

# Plotly colours shared by every chart
PLOT = {
    "actual": SKY_DEEP, "forecast": ORANGE, "band": "rgba(255,154,0,0.22)",
    "baseline": "#64748B", "budget": RISK, "in": SKY, "out": ORANGE_2,
    "v1": "rgba(14,165,164,0.08)", "v2": "rgba(255,112,0,0.08)",
    "bar_v1": OK, "bar_v2": ORANGE, "muted": "#CBD5E1",
}

PIXEL_FONT = "'Pixelify Sans', 'Courier New', monospace"
STRIP = (f"linear-gradient(90deg, {ORANGE} 0 25%, {ORANGE_2} 25% 50%, "
         f"{ORANGE_3} 50% 75%, {ORANGE_4} 75% 100%)")

BASE_CSS = f"""
<style>
  @import url('https://fonts.googleapis.com/css2?family=Pixelify+Sans:wght@400;600;700&display=swap');
  :root {{ --aw-navy:{NAVY}; --aw-sky:{SKY}; --aw-sky-deep:{SKY_DEEP}; --aw-sky-tint:{SKY_TINT};
          --aw-orange:{ORANGE}; --aw-ok:{OK}; --aw-warn:{WARN}; --aw-risk:{RISK};
          --aw-unknown:{UNKNOWN}; --aw-pixel:{PIXEL_FONT}; }}

  /* ---------- top tabs: Dashboard | Assistant (st.navigation position="top") */
  [data-testid="stHeader"] {{ height: 4.6rem; background: #fff; border-bottom: 3px solid var(--aw-navy); }}
  [data-testid="stHeader"]::after {{ content:""; position:absolute; left:0; right:0; bottom:-9px; height:6px;
      background: {STRIP}; }}
  [data-testid="stTopNav"] {{ gap: .9rem; align-items: center; height: 100%; }}
  [data-testid="stTopNavLinkContainer"] {{ margin: 0 !important; }}
  [data-testid="stTopNavLink"] {{ height: 3rem; padding: 0 1.5rem !important; gap: .55rem;
      border: 2px solid var(--aw-navy) !important; border-radius: 0 !important; background: #fff !important;
      box-shadow: 4px 4px 0 var(--aw-navy); transition: transform .05s, box-shadow .05s; }}
  [data-testid="stTopNavLink"] span:not([data-testid="stIconMaterial"]) {{ font-family: var(--aw-pixel) !important;
      font-size: 1.25rem !important; font-weight: 700 !important; }}
  [data-testid="stTopNavLink"] span {{ color: var(--aw-navy) !important; }}
  [data-testid="stTopNavLink"] [data-testid="stIconMaterial"] {{ font-size: 1.5rem !important; }}
  [data-testid="stTopNavLink"]:hover {{ background: var(--aw-sky-tint) !important;
      box-shadow: 4px 4px 0 var(--aw-sky-deep); }}
  [data-testid="stTopNavLink"]:active {{ transform: translate(4px,4px); box-shadow: none; }}
  [data-testid="stTopNavLink"][aria-current="page"] {{ background: var(--aw-orange) !important;
      box-shadow: 4px 4px 0 var(--aw-navy); }}
  [data-testid="stTopNavLink"][aria-current="page"] span {{ color: #fff !important; }}
  [data-testid="stMain"] {{ padding-top: 2.4rem; }}

  /* ---------- layout */
  .block-container {{ padding-top: 2rem; padding-bottom: 3rem; }}
  h1, h2, h3, h4, h5 {{ font-family: var(--aw-pixel) !important; letter-spacing: .01em; }}
  .aw-title {{ font-family: var(--aw-pixel); font-size: 2rem; font-weight: 700; line-height: 1.1;
      color: var(--aw-navy); margin: 0; }}
  .aw-strip {{ height: 8px; width: 160px; background: {STRIP}; margin: .45rem 0 .2rem; }}
  .aw-subtitle {{ color: #475569; font-size: .85rem; }}

  /* ---------- badges */
  .badge {{ display:inline-block; padding:2px 8px; font-family: var(--aw-pixel); font-weight:600;
      font-size:.75rem; letter-spacing:.04em; margin-right:6px; vertical-align: middle;
      border: 2px solid currentColor; }}
  .live    {{ background:#E6FFFB; color:#0F766E }}
  .sample  {{ background:#FFF4E5; color:#B45309 }}
  .fixture {{ background:{SKY_TINT}; color:{SKY_DEEP} }}
  .muted   {{ background:#F8FAFC; color:#475569 }}
  .act-ROLLBACK_PROMPT {{ background:#FFF4E5; color:#C2410C }}
  .act-PAUSE {{ background:#FFF1EC; color:{RISK} }}
  .act-KEEP  {{ background:{SKY_TINT}; color:{SKY_DEEP} }}
  .st-PENDING  {{ background:#FFF8D6; color:#92400E }}
  .st-EXECUTED {{ background:#E6FFFB; color:#0F766E }}
  .st-REJECTED {{ background:#F1F5F9; color:#475569 }}

  /* ---------- pixel tiles */
  .aw-tiles {{ display:grid; grid-template-columns: repeat(4, minmax(0,1fr)); gap: 1rem;
      margin: .6rem 0 1.1rem; }}
  @media (max-width: 900px) {{ .aw-tiles {{ grid-template-columns: repeat(2, minmax(0,1fr)); }} }}
  .aw-tile {{ background:#fff; border:2px solid var(--aw-navy); box-shadow: 4px 4px 0 var(--aw-navy);
      padding:.75rem .9rem .8rem; position: relative; min-height: 7.4rem; }}
  .aw-tile::before {{ content:""; position:absolute; left:0; top:0; right:0; height:6px;
      background: var(--tone); }}
  .aw-tile .lbl {{ font-family: var(--aw-pixel); font-size:.78rem; text-transform: uppercase;
      letter-spacing:.06em; color:#475569; margin-top:.25rem; }}
  .aw-tile .val {{ font-family: var(--aw-pixel); font-size:1.45rem; font-weight:700; line-height:1.15;
      color: var(--tone-text, var(--aw-navy)); margin:.2rem 0 .15rem; word-break: break-word; }}
  .aw-tile .sub {{ font-size:.76rem; color:#475569; line-height:1.35; }}
  .aw-tile.pulse {{ animation: aw-pulse-border 1.1s steps(2, end) infinite; }}
  @keyframes aw-pulse-border {{ 50% {{ box-shadow: 4px 4px 0 var(--aw-orange); }} }}
  .tone-ok      {{ --tone: var(--aw-ok);      --tone-text:#0F766E; }}
  .tone-warn    {{ --tone: var(--aw-warn);    --tone-text:#B45309; }}
  .tone-risk    {{ --tone: var(--aw-risk);    --tone-text:var(--aw-risk); }}
  .tone-unknown {{ --tone: var(--aw-unknown); --tone-text:#64748B; }}
  .tone-info    {{ --tone: var(--aw-sky);     --tone-text:var(--aw-sky-deep); }}
  .tone-action  {{ --tone: {STRIP};           --tone-text:#C2410C; }}

  /* ---------- pixel meter (blocks) */
  .aw-meter {{ display:flex; gap:2px; margin:.35rem 0 .2rem; }}
  .aw-meter i {{ flex:1; height:10px; background:#E2E8F0; }}
  .aw-meter i.on {{ background: var(--tone); }}
  .aw-meter i.over {{ background: var(--aw-risk); }}

  /* ---------- flow strip */
  .aw-flow {{ display:flex; gap:.35rem; flex-wrap: wrap; margin:.2rem 0 1rem; }}
  .aw-step {{ font-family: var(--aw-pixel); font-size:.8rem; padding:.3rem .65rem;
      border:2px solid #CBD5E1; color:#94A3B8; background:#fff; }}
  .aw-step.done {{ border-color: var(--aw-sky-deep); color: var(--aw-sky-deep); background: var(--aw-sky-tint); }}
  .aw-step.now  {{ border-color: var(--aw-navy); color:#fff; background: var(--aw-orange);
      box-shadow: 3px 3px 0 var(--aw-navy); }}
  .aw-arrow {{ font-family: var(--aw-pixel); color:#CBD5E1; align-self:center; }}

  /* ---------- panels (keyed containers) */
  [class*="st-key-aw-panel"] {{ border:2px solid var(--aw-navy); box-shadow: 4px 4px 0 var(--aw-navy);
      padding: 1rem 1.1rem; background:#fff; }}
  [class*="st-key-aw-panel-action"] {{ box-shadow: 4px 4px 0 var(--aw-orange); }}
  .aw-panel-h {{ font-family: var(--aw-pixel); font-size:1.25rem; font-weight:700; margin:0 0 .3rem; }}
  .aw-reason {{ border-left: 4px solid var(--aw-sky); background: var(--aw-sky-tint);
      padding:.55rem .8rem; margin:.4rem 0 .5rem; font-size:.92rem; }}
  .aw-check {{ font-size:.85rem; margin:.15rem 0; }}
  .aw-check b {{ font-family: var(--aw-pixel); }}

  /* ---------- buttons: pixel press */
  [data-testid^="stBaseButton"] {{ border:2px solid var(--aw-navy) !important;
      box-shadow: 3px 3px 0 var(--aw-navy); font-family: var(--aw-pixel) !important;
      transition: transform .05s, box-shadow .05s; }}
  [data-testid^="stBaseButton"] p {{ font-family: var(--aw-pixel) !important; }}
  [data-testid^="stBaseButton"]:active:not(:disabled) {{ transform: translate(3px,3px); box-shadow:none; }}
  [data-testid^="stBaseButton"]:disabled {{ box-shadow:none; border-color:#CBD5E1 !important; }}
  [data-testid="stBaseButton-primary"] {{ color:#fff !important; background:{RISK} !important; }}
  [data-testid="stBaseButton-primary"]:hover {{ background:{ORANGE} !important; }}
  [data-testid="stBaseButton-primary"]:disabled {{ background:#E2E8F0 !important; color:#94A3B8 !important; }}
  [data-testid="stBaseButton-primary"]:disabled p {{ color:#94A3B8 !important; }}
  [class*="st-key-big-"] button {{ min-height: 3.1rem; }}
  [class*="st-key-big-"] button p {{ font-size: 1.05rem !important; }}

  /* ---------- tabs, metrics */
  [data-baseweb="tab"] p {{ font-family: var(--aw-pixel); font-size: 1rem !important; }}
  [data-baseweb="tab-highlight"] {{ background: var(--aw-orange) !important; height: 4px !important; }}
  [data-testid="stMetricValue"] {{ font-family: var(--aw-pixel); font-size: 1.5rem; }}
  [data-testid="stMetricLabel"] p {{ font-size: .78rem; color:#475569; }}

  /* ---------- conversations (Assistant sidebar, Claude-app style) */
  .aw-conv-group {{ margin: .9rem 0 .2rem !important; }}
  .aw-conv-empty {{ font-size: .8rem; color: #64748B; padding: .5rem 0; }}
  [class*="st-key-conv-"], [class*="st-key-convactive-"] {{ margin-bottom: -.55rem; align-items: center;
      flex-wrap: nowrap !important; }}
  [class*="st-key-open-"] {{ min-width: 0; flex: 1 1 auto !important; }}
  [class*="st-key-conv-"] > div:has([data-testid="stPopover"]),
  [class*="st-key-convactive-"] > div:has([data-testid="stPopover"]) {{ flex: 0 0 auto !important;
      width: auto !important; }}
  .aw-conv-title {{ font-family: var(--aw-pixel); font-size: 1.05rem; color: var(--aw-sky-deep);
      margin: .1rem 0 .3rem; }}
  [class*="st-key-open-"] button {{ justify-content: flex-start; text-align: left; min-height: 2.2rem;
      padding: .15rem .55rem; background: transparent; box-shadow: none !important;
      border: 2px solid transparent !important; }}
  [class*="st-key-open-"] button > div {{ min-width: 0; overflow: hidden; }}
  [class*="st-key-open-"] button p {{ font-family: system-ui, sans-serif !important; font-size: .85rem;
      white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }}
  [class*="st-key-conv-"] [class*="st-key-open-"] button:hover {{ background: #fff;
      border-color: var(--aw-navy) !important; }}
  [class*="st-key-convactive-"] [class*="st-key-open-"] button {{ background: var(--aw-orange) !important;
      border-color: var(--aw-navy) !important; box-shadow: 3px 3px 0 var(--aw-navy) !important; }}
  [class*="st-key-convactive-"] [class*="st-key-open-"] button p {{ color: #fff; font-weight: 600; }}
  [class*="st-key-conv-"] [data-testid="stPopover"] button,
  [class*="st-key-convactive-"] [data-testid="stPopover"] button {{ box-shadow: none !important;
      border-color: transparent !important; background: transparent; min-height: 2.2rem; padding: 0 .35rem; }}
  [class*="st-key-conv-"] [data-testid="stPopover"] button:hover,
  [class*="st-key-convactive-"] [data-testid="stPopover"] button:hover {{ border-color: var(--aw-navy) !important;
      background: #fff; }}
  .st-key-big-newchat {{ margin: .6rem 0 .3rem; }}

  /* ---------- sidebar */
  [data-testid="stSidebar"] {{ border-right: 2px solid var(--aw-navy); }}
  .aw-brand {{ display:flex; align-items:center; gap:.65rem; margin:.1rem 0 .1rem; }}
  .aw-name {{ font-family: var(--aw-pixel); font-weight:700; font-size:1.3rem; line-height:1; }}
  .aw-sub {{ font-size:.72rem; color:#475569; margin-top:.15rem; }}
  .aw-section {{ font-family: var(--aw-pixel); font-size:.78rem; letter-spacing:.08em;
      text-transform:uppercase; color: var(--aw-sky-deep); margin:1rem 0 .3rem;
      border-bottom: 2px dotted #94A3B8; padding-bottom:.15rem; }}
  .aw-mode {{ font-size:.75rem; color:#475569; }}
</style>
"""

# Our pixel "AW" mark: a 9x7 grid in the orange gradient (not Mistral's logo).
_MARK_ROWS = [
    "0110010001",
    "1001010001",
    "1111010101",
    "1001010101",
    "1001001010",
]


def aw_mark(px: int = 4) -> str:
    colors = [ORANGE, ORANGE, ORANGE_2, ORANGE_3, ORANGE_4]
    rects = "".join(
        f'<rect x="{x * px}" y="{y * px}" width="{px}" height="{px}" fill="{colors[y]}"/>'
        for y, row in enumerate(_MARK_ROWS) for x, c in enumerate(row) if c == "1")
    w, h = len(_MARK_ROWS[0]) * px, len(_MARK_ROWS) * px
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{w + 2 * px}" height="{h + 2 * px}" '
            f'shape-rendering="crispEdges" role="img" aria-label="AgentWatch">'
            f'<rect width="100%" height="100%" fill="{NAVY}"/>'
            f'<g transform="translate({px},{px})">{rects}</g></svg>')


# --------------------------------------------------------------------------- html helpers
def esc(x) -> str:
    return html.escape(str(x))


def badge(text: str, cls: str) -> str:
    return f'<span class="badge {cls}">{esc(text)}</span>'


def source_badge(r) -> str:
    if getattr(r, "source", r) == backend.LIVE:
        return badge("LIVE", "live")
    return f'<span title="{esc(getattr(r, "note", ""))}">{badge("SAMPLE", "sample")}</span>'


def pixel_meter(fraction: Optional[float], cells: int = 20) -> str:
    """Row of pixel blocks. fraction None = all grey; > 1 marks the overflow block red."""
    if fraction is None or fraction != fraction:
        return '<div class="aw-meter">' + "<i></i>" * cells + "</div>"
    on = max(0, min(cells, round(fraction * cells)))
    blocks = ['<i class="on"></i>'] * on + ["<i></i>"] * (cells - on)
    if fraction > 1:
        blocks[-1] = '<i class="over"></i>'
    return '<div class="aw-meter">' + "".join(blocks) + "</div>"


def pixel_tile(label: str, value: str, sub: str = "", tone: str = "info", *,
               meter: Optional[str] = None, pulse: bool = False, title: str = "") -> str:
    return (f'<div class="aw-tile tone-{tone}{" pulse" if pulse else ""}" title="{esc(title)}">'
            f'<div class="lbl">{esc(label)}</div><div class="val">{esc(value)}</div>'
            f'{meter or ""}<div class="sub">{sub}</div></div>')


def tiles(items: Iterable[str]) -> None:
    st.markdown('<div class="aw-tiles">' + "".join(items) + "</div>", unsafe_allow_html=True)


def flow_strip(steps: list[str], done: set[int], now: Optional[int]) -> str:
    parts = []
    for i, s in enumerate(steps):
        cls = "now" if i == now else ("done" if i in done else "")
        mark = "▶ " if i == now else ("✓ " if i in done else "")
        parts.append(f'<span class="aw-step {cls}">{mark}{esc(s)}</span>')
    return '<div class="aw-flow">' + '<span class="aw-arrow">›</span>'.join(parts) + "</div>"


def page_title(title: str, subtitle_html: str = "", right_html: str = "") -> None:
    st.markdown(
        f'<div style="display:flex;justify-content:space-between;align-items:flex-end;gap:1rem">'
        f'<div><div class="aw-title">{esc(title)}</div><div class="aw-strip"></div>'
        f'<div class="aw-subtitle">{subtitle_html}</div></div>'
        f'<div style="text-align:right">{right_html}</div></div>', unsafe_allow_html=True)


# --------------------------------------------------------------------------- settings + sidebar
@dataclass(frozen=True)
class Settings:
    live: bool
    budget: float
    actor: str
    auto_refresh: bool
    scenario_key: str        # "live" or the sample scenario name (cache key)


def inject_css() -> None:
    st.markdown(BASE_CSS, unsafe_allow_html=True)


def data_badge(live: bool) -> str:
    return badge("LIVE DATA", "live") if live else badge(f"SAMPLE · {sample_data.scenario()}", "sample")


def sidebar(compact: bool = False) -> Settings:
    """Shared sidebar. compact=True (Assistant page) folds the settings into one expander
    so the page's own sidebar content (conversations) comes first, as in the Claude app."""
    live = backend.is_live()
    with st.sidebar:
        st.markdown(f'<div class="aw-brand">{aw_mark(4)}<div><div class="aw-name">AgentWatch</div>'
                    '<div class="aw-sub">Agents watching agents</div></div></div>'
                    '<div class="aw-strip" style="width:100%"></div>', unsafe_allow_html=True)

        # Page-owned slot right under the brand (the Assistant puts its conversations here).
        st.session_state["aw_sidebar_top"] = st.container()
        box = (st.expander("Settings", icon=":material/tune:", expanded=False) if compact
               else st.container())
        with box:
            st.markdown('<div class="aw-section">Budget</div>', unsafe_allow_html=True)
            budget = st.number_input(
                "Budget for the next 10 minutes (USD)", min_value=0.0, step=0.05, format="%.2f",
                key="aw_budget_input",
                value=float(st.session_state.get("aw_budget", os.getenv("AGENTWATCH_BUDGET_USD", "0") if live else 0.10)),
                help="Alert, and Part B's budget risk, when the forecast P50 total for the next "
                     "10 minutes is above this.")
            st.session_state["aw_budget"] = budget

            st.markdown('<div class="aw-section">Data</div>', unsafe_allow_html=True)
            if live:
                st.markdown(badge("LIVE", "live") + '<span class="aw-mode">ClickHouse connected</span>',
                            unsafe_allow_html=True)
            else:
                st.markdown(badge("SAMPLE DATA", "sample") + '<span class="aw-mode">not real results</span>',
                            unsafe_allow_html=True, help=backend._CH_REASON)
                scen = st.segmented_control(
                    "Sample scenario", sample_data.SCENARIOS, key="aw_scenario",
                    default=sample_data.scenario(),
                    format_func={"current": "Today", "demo": "Demo story"}.get,
                    help="Today: traces are unattributed and unpriced, as they are now. "
                         "Demo story: the full flow with costs, forecast and a supervisor decision.")
                if scen and scen != sample_data.scenario():
                    sample_data.set_scenario(scen)
                    st.cache_data.clear()

            st.markdown('<div class="aw-section">Operator</div>', unsafe_allow_html=True)
            actor = st.text_input("Your name", value=st.session_state.get("aw_actor", "operator"),
                                  key="aw_actor_input", help="Recorded with every approval or rejection.")
            st.session_state["aw_actor"] = actor
            auto = st.toggle("Auto-refresh every 30 s", key="aw_auto", value=False)
            c1, c2 = st.columns(2)
            if c1.button("Refresh", icon=":material/refresh:", width="stretch"):
                st.cache_data.clear()
                st.rerun()
            if not live and c2.button("Reset", icon=":material/restart_alt:", width="stretch", key="sb-reset",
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


def sidebar_top():
    """The sidebar slot under the brand (falls back to the sidebar when run standalone)."""
    return st.session_state.get("aw_sidebar_top") or st.sidebar


def settings() -> Settings:
    """Settings from the shared sidebar; sensible defaults when a page runs on its own (tests)."""
    s = st.session_state.get("aw_settings")
    if s is not None:
        return s
    live = backend.is_live()
    return Settings(live=live, budget=float(st.session_state.get("aw_budget", os.getenv("AGENTWATCH_BUDGET_USD", "0") if live else 0.10)),
                    actor="operator", auto_refresh=False,
                    scenario_key="live" if live else sample_data.scenario())
