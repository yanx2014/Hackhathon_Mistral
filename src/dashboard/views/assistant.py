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

from src.dashboard import assistant, backend, sample_data, ui  # noqa: E402

SUGGESTIONS = [
    (":material/savings:", "Why is the budget check unavailable?"),
    (":material/insights:", "Summarise the forecast for the next 10 minutes"),
    (":material/gavel:", "What did the supervisor recommend, and why?"),
    (":material/compare_arrows:", "How do V1 and V2 compare on the test tickets?"),
]
HELP_HTML = """<div><strong>Slash commands</strong></div>
<div>/new: start a fresh conversation</div>
<div>/data: which data blocks are LIVE or SAMPLE, and why</div>
<div>/help: this list</div>"""

# Ported from Agora89 (_assistant_chat.html): bubble shapes, .assistant-md and .citation-link.
st.markdown("""
<style>
  /* one column for messages and input */
  .block-container, [data-testid="stBottomBlockContainer"] { max-width: 48rem !important;
      margin: 0 auto; padding-left: 1.5rem !important; padding-right: 1.5rem !important; }
  /* Streamlit pulls markdown up by 1rem; inside bubbles that collapses them */
  [class*="st-key-aw-"] [data-testid="stMarkdownContainer"] { margin-bottom: 0 !important; }
  [class*="st-key-aw-"] li, [class*="st-key-aw-"] td, [class*="st-key-aw-"] th { font-size: inherit; }
  [class*="st-key-aw-"] li { margin: .15em 0; }
  [class*="st-key-aw-u-"] { margin-top: .6rem; }
  /* header */
  .aw-head h3 { margin: 0; font-size: 1.35rem; }
  .aw-head .aw-meta { margin-top: .35rem; display: flex; flex-wrap: wrap; gap: .35rem;
      align-items: center; font-size: .75rem; color: #6b7280; }
  .aw-head .aw-meta code { font-size: .72rem; }
  .aw-notice { display: flex; gap: .6rem; align-items: flex-start; border: 1px solid #fde68a;
      background: #fffbeb; color: #92400e; border-radius: .6rem; padding: .6rem .8rem;
      font-size: .8rem; margin: .8rem 0 0; }
  .aw-notice code { background: #fef3c7; color: #92400e; }
  /* empty state */
  .aw-empty { text-align: center; padding: 3.2rem 0 1.4rem; }
  .aw-empty .aw-icon { width: 3rem; height: 3rem; border-radius: 999px; background: #f3f4f6;
      display: inline-flex; align-items: center; justify-content: center; margin-bottom: .8rem; }
  .aw-empty h4 { margin: 0 0 .35rem; font-size: 1.1rem; color: #111827; }
  .aw-empty p { margin: 0 auto; max-width: 32rem; font-size: .82rem; color: #6b7280; line-height: 1.5; }
  [class*="st-key-sugg-"] button { justify-content: flex-start; text-align: left; min-height: 3rem;
      border-color: #e5e7eb; color: #374151; font-size: .82rem; }
  [class*="st-key-sugg-"] button:hover { border-color: #111827; color: #111827; }
  [class*="st-key-sugg-"] button p { white-space: normal; text-align: left; }
  /* bubbles: Agora89 (_assistant_chat.html) */
  [class*="st-key-aw-u-"] { width: fit-content !important; max-width: 85%; margin-left: auto;
      background: #111827; color: #fff; border-radius: 0.9rem 0.25rem 0.9rem 0.9rem;
      padding: 0.55rem 0.9rem; }
  [class*="st-key-aw-u-"] p { color: #fff; margin: 0; white-space: pre-wrap; font-size: 0.875rem; }
  [class*="st-key-aw-a-"], [class*="st-key-aw-s-"] { width: fit-content !important; max-width: 90%;
      background: #f7f7f8; color: #1f2937; border-radius: 0.25rem 0.9rem 0.9rem 0.9rem;
      padding: 0.6rem 0.95rem; font-size: 0.875rem; line-height: 1.6; }
  [class*="st-key-aw-s-"] { border: 1px dashed #e5e7eb; background: #fff; color: #4b5563;
      font-size: 0.78rem; }
  [class*="st-key-aw-s-"] * { font-size: 0.8rem !important; }
  [class*="st-key-aw-s-"] p, [class*="st-key-aw-s-"] li { margin: .1em 0; }
  [class*="st-key-aw-a-"] p, [class*="st-key-aw-a-"] li { margin: 0.3em 0; font-size: 0.875rem; }
  [class*="st-key-aw-a-"] h1, [class*="st-key-aw-a-"] h2, [class*="st-key-aw-a-"] h3 {
      font-size: 0.95rem; font-weight: 600; margin: 0.6em 0 0.2em; padding: 0; }
  [class*="st-key-aw-a-"] ul, [class*="st-key-aw-a-"] ol { margin: 0.3em 0; padding-left: 1.2em; }
  [class*="st-key-aw-a-"] pre { background: #1a1a2e; color: #e0e0e0; border-radius: 0.5rem;
      font-size: 0.78rem; }
  [class*="st-key-aw-a-"] code { font-size: 0.78rem; }
  [class*="st-key-aw-a-"] blockquote { border-left: 2px solid #d1d5db; padding-left: 0.6em;
      color: #6b7280; }
  [class*="st-key-aw-a-"] table { font-size: 0.78rem; }
  [class*="st-key-aw-a-"] a { color: #2563eb; text-decoration: underline; }
  .aw-who { font-size: .68rem; color: #9ca3af; margin: .2rem 0 -.4rem .2rem; font-weight: 600;
      letter-spacing: .03em; }
  [class*="st-key-aw-err-"] { width: fit-content !important; max-width: 85%; font-size: 0.8rem;
      color: #b91c1c; background: #fef2f2; border: 1px solid #fecaca; border-radius: 0.5rem;
      padding: 0.4rem 0.75rem; }
  .citation-link { color: #6b7280; font-size: 0.7rem; border: 1px solid #e5e7eb;
      border-radius: 0.25rem; padding: 0.1em 0.45em; display: inline-block; margin: 0.1em 0.15em; }
  .citation-link.sample { color: #92400e; border-color: #fde68a; background: #fffbeb; }
  .aw-status { display: flex; align-items: center; gap: 0.5rem; font-size: 0.72rem;
      color: #9ca3af; padding: 0.25rem; }
  .aw-dot { width: 0.4rem; height: 0.4rem; border-radius: 999px; background: #9ca3af;
      animation: aw-pulse 1.2s ease-in-out infinite; }
  @keyframes aw-pulse { 50% { opacity: 0.25; } }
</style>
""", unsafe_allow_html=True)

EMPTY_ICON = ('<svg xmlns="http://www.w3.org/2000/svg" width="22" height="22" viewBox="0 0 24 24" '
              'fill="none" stroke="#6b7280" stroke-width="1.6" stroke-linecap="round" '
              'stroke-linejoin="round"><path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 '
              '2 0 0 1 2 2z"/></svg>')

chat: list[dict] = st.session_state.setdefault("aw_chat", [])
budget = ui.settings().budget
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
        st.markdown('<div class="aw-who">AGENTWATCH</div>', unsafe_allow_html=True)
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

    st.markdown('<div class="aw-who">AGENTWATCH</div>', unsafe_allow_html=True)
    with st.container(key=f"aw-a-{len(chat)}"):
        reply = st.write_stream(tokens())
    status.empty()
    if state["error"]:
        chat.append({"role": "assistant", "content": state["error"], "error": True})
    else:
        chat.append({"role": "assistant", "content": reply or "", "sources": state["sources"]})
    st.rerun()


# --------------------------------------------------------------------------- page
data_pill = (ui.badge("LIVE DATA", "live") if live
             else ui.badge(f"SAMPLE · {sample_data.scenario()}", "sample"))
trace_pill = (ui.badge("traced", "muted") if assistant.tracing_enabled()
              else '<span class="badge muted" title="Set LANGFUSE_PUBLIC_KEY / LANGFUSE_SECRET_KEY">'
                   'not traced</span>')
st.markdown(f'''<div class="aw-head"><h3>Assistant</h3>
<div class="aw-meta">{data_pill}{trace_pill}<span>model <code>{html.escape(assistant.MODEL)}</code></span>
<span>· read-only · approvals happen on the Dashboard</span></div></div>''', unsafe_allow_html=True)

if reason:
    st.markdown(f'<div class="aw-notice"><span>⚠</span><div><b>Assistant offline.</b> '
                f'{html.escape(reason)}. Add it to <code>.env</code> and restart the app.</div></div>',
                unsafe_allow_html=True)

if not chat:
    st.markdown(f'''<div class="aw-empty"><div class="aw-icon">{EMPTY_ICON}</div>
<h4>Ask about your agent's spend</h4>
<p>I read the same data as the Dashboard: worker metrics, cost history, the Timestral forecast,
the backtest and the supervisor's state. I can explain it, but I can't change anything.</p></div>''',
                unsafe_allow_html=True)
    cols = st.columns(2)
    for n, (icon, q) in enumerate(SUGGESTIONS):
        if cols[n % 2].button(q, icon=icon, width="stretch", disabled=bool(reason), key=f"sugg-{n}"):
            st.session_state["aw_pending"] = q
            st.rerun()

for i, m in enumerate(chat):
    render_message(i, m)

prompt = st.chat_input("Ask about spend, the forecast or the supervisor…  (/help for commands)",
                       disabled=bool(reason))

question = prompt or st.session_state.pop("aw_pending", None)
if question:
    question = question.strip()
    if question.startswith("/"):
        handle_slash(question)
        st.rerun()
    elif not reason:
        run_turn(question)
