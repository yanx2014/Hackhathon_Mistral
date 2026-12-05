"""AgentWatch: multipage Streamlit app (Dashboard + Assistant).

Run from the repo root:  streamlit run src/dashboard/app.py
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import streamlit as st  # noqa: E402

try:  # load .env locally if present (never committed)
    from dotenv import load_dotenv  # noqa: E402
    load_dotenv(ROOT / ".env")
except ImportError:
    pass

from src.dashboard import ui  # noqa: E402

st.set_page_config(page_title="AgentWatch", page_icon=":material/monitoring:", layout="wide")

HERE = Path(__file__).resolve().parent
dashboard_page = st.Page(HERE / "views/dashboard.py", title="Dashboard",
                         icon=":material/monitoring:", default=True)
page = st.navigation([
    dashboard_page,
    st.Page(HERE / "views/assistant.py", title="Assistant", icon=":material/forum:"),
], position="top")   # big tabs in the header (styled in ui.BASE_CSS)
st.session_state["aw_dashboard_page"] = dashboard_page   # for links from other pages
ui.inject_css()
ui.sidebar(compact=page.title == "Assistant")
page.run()
