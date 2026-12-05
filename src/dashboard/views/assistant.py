"""AgentWatch Assistant page: the Agora89 assistant chat UI, restyled natively in Streamlit.

Same look and flow as Agora89's `_assistant_chat.html`:
- user bubbles on the right (black), assistant replies on the left (grey, markdown)
- a "Thinking…" status line while tools run, with the reply streamed token by token
- source chips after each reply
- slash commands handled locally (/help, /new, /data)
"""
from __future__ import annotations

import html
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import streamlit as st  # noqa: E402

from src.dashboard import assistant, backend, sample_data  # noqa: E402

SUGGESTIONS = [
    "Why is the budget check unavailable?",
    "Summarise the forecast",
    "What did the supervisor recommend?",
]
HELP_HTML = """<div><strong>Slash commands</strong></div>
<div>/new: start a fresh conversation</div>
<div>/data: which data blocks are LIVE or SAMPLE, and why</div>
<div>/help: this list</div>"""

# Ported from Agora89 (_assistant_chat.html): bubble shapes, .assistant-md and .citation-link.
st.markdown("""
<style>
  .block-container { max-width: 48rem; padding-top: 1.5rem; }
  [class*="st-key-aw-u-"] { width: fit-content !important; max-width: 85%; margin-left: auto;
      background: #000; color: #fff; border-radius: 0.75rem 0.25rem 0.75rem 0.75rem;
      padding: 0.5rem 0.875rem; }
  [class*="st-key-aw-u-"] p { color: #fff; margin: 0; white-space: pre-wrap; font-size: 0.875rem; }
  [class*="st-key-aw-a-"], [class*="st-key-aw-s-"] { width: fit-content !important; max-width: 85%;
      background: #f9fafb; color: #1f2937; border-radius: 0.25rem 0.75rem 0.75rem 0.75rem;
      padding: 0.5rem 0.875rem; font-size: 0.875rem; line-height: 1.6; }
  [class*="st-key-aw-s-"] { border: 1px solid #f3f4f6; color: #4b5563; font-size: 0.75rem; }
  [class*="st-key-aw-a-"] p { margin: 0.3em 0; font-size: 0.875rem; }
  [class*="st-key-aw-a-"] ul, [class*="st-key-aw-a-"] ol { margin: 0.3em 0; padding-left: 1.2em; }
  [class*="st-key-aw-a-"] pre { background: #1a1a2e; color: #e0e0e0; border-radius: 0.5rem;
      font-size: 0.78rem; }
  [class*="st-key-aw-a-"] code { font-size: 0.78rem; }
  [class*="st-key-aw-a-"] blockquote { border-left: 2px solid #d1d5db; padding-left: 0.6em;
      color: #6b7280; }
  [class*="st-key-aw-a-"] table { font-size: 0.78rem; }
  [class*="st-key-aw-a-"] a { color: #2563eb; text-decoration: underline; }
  [class*="st-key-aw-err-"] { width: fit-content !important; max-width: 85%; font-size: 0.8rem;
      color: #b91c1c; background: #fef2f2; border: 1px solid #fecaca; border-radius: 0.5rem;
      padding: 0.4rem 0.75rem; }
  .citation-link { color: #6b7280; font-size: 0.7rem; border: 1px solid #e5e7eb;
      border-radius: 0.25rem; padding: 0.1em 0.4em; display: inline-block; margin: 0.1em 0.15em; }
  .citation-link.sample { color: #92400e; border-color: #fde68a; background: #fffbeb; }
  .aw-status { display: flex; align-items: center; gap: 0.5rem; font-size: 0.65rem;
      color: #9ca3af; padding: 0.25rem; }
  .aw-dot { width: 0.375rem; height: 0.375rem; border-radius: 999px; background: #d1d5db;
      animation: aw-pulse 1.2s ease-in-out infinite; }
  @keyframes aw-pulse { 50% { opacity: 0.3; } }
  .aw-empty { display: flex; flex-direction: column; align-items: center; gap: 0.5rem;
      color: #d1d5db; font-size: 0.75rem; padding: 3rem 0 1rem; }
  .aw-hint { font-size: 0.65rem; color: #d1d5db; }
  .badge { display:inline-block; padding:2px 10px; border-radius:999px; font-weight:600;
      font-size:0.75rem; margin-right:6px }
  .live { background:#dcfce7; color:#166534 } .sample { background:#fef3c7; color:#92400e }
  .muted { background:#f3f4f6; color:#4b5563 }
</style>
""", unsafe_allow_html=True)

EMPTY_ICON = ('<svg xmlns="http://www.w3.org/2000/svg" width="28" height="28" viewBox="0 0 24 24" '
              'fill="none" stroke="#e5e7eb" stroke-width="1" stroke-linecap="round" '
              'stroke-linejoin="round"><path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 '
              '2 0 0 1 2 2z"/></svg>')

chat: list[dict] = st.session_state.setdefault("aw_chat", [])
budget = float(st.session_state.get("aw_budget", 0.15))
reason = assistant.unavailable_reason()
live = backend.is_live()


def chips_html(items: list[dict]) -> str:
    return "".join(
        f'<span class="citation-link{" sample" if it["source"] != backend.LIVE else ""}">'
        f'{html.escape(it["label"])} · {html.escape(it["source"])}</span>' for it in items)


def render_message(i: int, m: dict) -> None:
    if m["role"] == "user":
        with st.container(key=f"aw-u-{i}"):
            st.markdown(m["content"])
    elif m["role"] == "note":
        with st.container(key=f"aw-s-{i}"):
            st.markdown(m["content"], unsafe_allow_html=True)
    elif m.get("error"):
        with st.container(key=f"aw-err-{i}"):
            st.markdown(m["content"])
    else:
        with st.container(key=f"aw-a-{i}"):
            st.markdown(m["content"])
        if m.get("sources"):
            st.markdown(chips_html(m["sources"]), unsafe_allow_html=True)


def data_status_html() -> str:
    rows = []
    for label, fn in [("worker metrics", backend.get_worker_metrics),
                      ("history", backend.get_cost_history),
                      ("forecast", backend.get_latest_forecast),
                      ("supervision", backend.get_supervision),
                      ("before/after", backend.get_prompt_evals)]:
        try:
            r = fn()
            extra = f": {html.escape(r.note)}" if r.note else ""
            rows.append(f"<div><strong>{label}</strong> · {r.source}{extra}</div>")
        except Exception as e:  # noqa: BLE001
            rows.append(f"<div><strong>{label}</strong> · error: {html.escape(type(e).__name__)}</div>")
    return "".join(rows)


def handle_slash(text: str) -> bool:
    cmd = text.split()[0].lower()
    if cmd in ("/help", "/?"):
        chat.append({"role": "note", "content": HELP_HTML})
    elif cmd == "/new":
        chat.clear()
    elif cmd == "/data":
        chat.append({"role": "note", "content": data_status_html()})
    else:
        chat.append({"role": "note", "content": f"Unknown command <code>{html.escape(cmd)}</code>. "
                                                "Type /help."})
    return True


def run_turn(question: str) -> None:
    chat.append({"role": "user", "content": question})
    render_message(len(chat) - 1, chat[-1])
    history = [{"role": m["role"], "content": m["content"]} for m in chat
               if m["role"] in ("user", "assistant") and not m.get("error")]
    status = st.empty()
    status.markdown('<div class="aw-status"><span class="aw-dot"></span>Thinking…</div>',
                    unsafe_allow_html=True)
    state = {"sources": [], "error": None}
    events = assistant.stream_turn(history, budget=budget, lf=assistant.make_langfuse())

    def tokens():
        for ev in events:
            if ev["type"] == "token":
                status.empty()
                yield ev["text"]
            elif ev["type"] == "status":
                status.markdown(f'<div class="aw-status"><span class="aw-dot"></span>'
                                f'{html.escape(ev["text"])}</div>', unsafe_allow_html=True)
            elif ev["type"] == "sources":
                state["sources"] = ev["items"]
            elif ev["type"] == "error":
                state["error"] = ev["text"]

    with st.container(key=f"aw-a-{len(chat)}"):
        reply = st.write_stream(tokens())
    status.empty()
    if state["error"]:
        chat.append({"role": "assistant", "content": state["error"], "error": True})
    else:
        chat.append({"role": "assistant", "content": reply or "", "sources": state["sources"]})
    st.rerun()


# --------------------------------------------------------------------------- page
head_l, head_r = st.columns([3, 2])
head_l.markdown("#### 💬 AgentWatch Assistant")
data_badge = ('<span class="badge live">LIVE DATA</span>' if live else
              f'<span class="badge sample">SAMPLE DATA · {sample_data.scenario()}</span>')
trace_badge = ('<span class="badge muted">traced in Langfuse</span>' if assistant.tracing_enabled()
               else '<span class="badge muted">not traced (Langfuse not configured)</span>')
head_r.markdown(f'<div style="text-align:right;padding-top:.4rem">{data_badge}{trace_badge}</div>',
                unsafe_allow_html=True)
st.caption(f"Read-only Q&A over the dashboard data with `{assistant.MODEL}`. "
           f"Approvals happen on the Dashboard. Budget for the next 10 min: ${budget:.2f}.")

if reason:
    st.warning(f"Assistant unavailable: {reason}.", icon="🔌")

if not chat:
    st.markdown(f'<div class="aw-empty">{EMPTY_ICON}<p>Ask anything to start.</p></div>',
                unsafe_allow_html=True)
    cols = st.columns(len(SUGGESTIONS))
    for col, q in zip(cols, SUGGESTIONS):
        if col.button(q, width="stretch", disabled=bool(reason), key=f"sugg-{q}"):
            st.session_state["aw_pending"] = q
            st.rerun()

for i, m in enumerate(chat):
    render_message(i, m)

prompt = st.chat_input("Ask about spend, the forecast or the supervisor's recommendation…",
                       disabled=bool(reason))
st.markdown('<div class="aw-hint">Enter to send · /help for commands</div>', unsafe_allow_html=True)

question = prompt or st.session_state.pop("aw_pending", None)
if question:
    question = question.strip()
    if question.startswith("/"):
        handle_slash(question)
        st.rerun()
    elif not reason:
        run_turn(question)
