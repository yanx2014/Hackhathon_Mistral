"""AgentWatch Assistant page: the Agora89 assistant chat UI, restyled natively in Streamlit.

Same look and flow as Agora89's `_assistant_chat.html`:
- user bubbles on the right (deep sky), assistant replies on the left (white, markdown)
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

from src.dashboard import assistant, backend, ui  # noqa: E402
from src.dashboard.chat_store import ChatStore, group_label  # noqa: E402

SUGGESTIONS = [
    (":material/savings:", "Why is the budget check unavailable?"),
    (":material/insights:", "Summarise the forecast for the next 10 minutes"),
    (":material/gavel:", "What did the supervisor recommend, and why?"),
    (":material/compare_arrows:", "How do V1 and V2 compare on the test tickets?"),
]
HELP_HTML = """<div><strong>Slash commands</strong></div>
<div>/new: start a new conversation (the current one stays in the list)</div>
<div>/data: which data blocks are LIVE or SAMPLE, and why</div>
<div>/help: this list</div>"""

# Agora89's chat layout (_assistant_chat.html) in the AgentWatch pixel theme (ui.py).
st.markdown("""
<style>
  /* one column for messages and input */
  .block-container, [data-testid="stBottomBlockContainer"] { max-width: 48rem !important;
      margin: 0 auto; padding-left: 1.5rem !important; padding-right: 1.5rem !important; }
  .block-container { padding-top: 6.5rem !important; }   /* clear the top tab bar */
  [data-testid="stChatInput"] { border: 2px solid var(--aw-navy) !important;
      box-shadow: 4px 4px 0 var(--aw-sky); background: #fff; }
  [data-testid="stChatInput"]:focus-within { box-shadow: 4px 4px 0 var(--aw-orange); }
  [data-testid="stChatInputSubmitButton"] { background: var(--aw-orange) !important; color: #fff !important;
      border: 0 !important; box-shadow: none !important; }
  /* Streamlit pulls markdown up by 1rem; inside bubbles that collapses them */
  [class*="st-key-aw-"] [data-testid="stMarkdownContainer"] { margin-bottom: 0 !important; }
  [class*="st-key-aw-"] li, [class*="st-key-aw-"] td, [class*="st-key-aw-"] th { font-size: inherit; }
  [class*="st-key-aw-"] li { margin: .15em 0; }
  .st-key-aw-panel-action-chat { margin-top: .8rem; }
  /* header */
  .aw-meta { margin-top: .1rem; display: flex; flex-wrap: wrap; gap: .35rem; align-items: center;
      font-size: .75rem; color: #475569; }
  .aw-meta code { font-size: .72rem; }
  .aw-notice { display: flex; gap: .7rem; align-items: center; border: 2px solid var(--aw-navy);
      box-shadow: 4px 4px 0 var(--aw-orange); background: #FFF4E5; color: var(--aw-navy);
      padding: .65rem .9rem; font-size: .85rem; margin: 1rem 0 0; }
  .aw-notice .ico { font-family: var(--aw-pixel); font-size: 1.3rem; color: var(--aw-risk); }
  .aw-notice b { font-family: var(--aw-pixel); }
  /* empty state */
  .aw-empty { text-align: center; padding: 2.6rem 0 1.2rem; }
  .aw-empty h4 { margin: .9rem 0 .35rem; font-size: 1.35rem; }
  .aw-empty p { margin: 0 auto; max-width: 30rem; font-size: .88rem; color: #475569; line-height: 1.5; }
  [class*="st-key-sugg-"] button { justify-content: flex-start; text-align: left; min-height: 3.4rem;
      background: #fff; box-shadow: 3px 3px 0 var(--aw-sky) !important; }
  [class*="st-key-sugg-"] button:hover { box-shadow: 3px 3px 0 var(--aw-orange) !important;
      color: var(--aw-navy) !important; }
  [class*="st-key-sugg-"] button p { white-space: normal; text-align: left; font-family: inherit !important;
      font-size: .86rem; }
  /* bubbles */
  [class*="st-key-aw-u-"] { width: fit-content !important; max-width: 85%; margin: .7rem 0 0 auto;
      background: var(--aw-sky-deep); color: #fff; border: 2px solid var(--aw-navy);
      box-shadow: 3px 3px 0 var(--aw-navy); padding: 0.55rem 0.9rem; }
  [class*="st-key-aw-u-"] p { color: #fff; margin: 0; white-space: pre-wrap; font-size: 0.9rem; }
  [class*="st-key-aw-a-"], [class*="st-key-aw-s-"] { width: fit-content !important; max-width: 92%;
      background: #fff; color: var(--aw-navy); border: 2px solid var(--aw-navy);
      box-shadow: 3px 3px 0 var(--aw-sky); padding: 0.65rem 1rem; font-size: 0.9rem; line-height: 1.6; }
  [class*="st-key-aw-s-"] { border-style: dashed; box-shadow: none; background: var(--aw-sky-tint); }
  [class*="st-key-aw-s-"] * { font-size: 0.82rem !important; }
  [class*="st-key-aw-s-"] p, [class*="st-key-aw-s-"] li { margin: .1em 0; }
  [class*="st-key-aw-a-"] p, [class*="st-key-aw-a-"] li { margin: 0.3em 0; font-size: 0.9rem; }
  [class*="st-key-aw-a-"] h1, [class*="st-key-aw-a-"] h2, [class*="st-key-aw-a-"] h3 {
      font-size: 1rem; margin: 0.6em 0 0.2em; padding: 0; }
  [class*="st-key-aw-a-"] ul, [class*="st-key-aw-a-"] ol { margin: 0.3em 0; padding-left: 1.2em; }
  [class*="st-key-aw-a-"] pre { background: var(--aw-navy); color: #E2E8F0; font-size: 0.78rem; }
  [class*="st-key-aw-a-"] code { font-size: 0.8rem; }
  [class*="st-key-aw-a-"] blockquote { border-left: 4px solid var(--aw-orange); padding-left: 0.6em;
      color: #475569; background: #FFF8EF; }
  [class*="st-key-aw-a-"] table { font-size: 0.8rem; }
  [class*="st-key-aw-a-"] th { background: var(--aw-sky-tint); }
  [class*="st-key-aw-a-"] a { color: var(--aw-sky-deep); text-decoration: underline; }
  .aw-who { display: flex; align-items: center; gap: .4rem; font-family: var(--aw-pixel);
      font-size: .78rem; color: var(--aw-sky-deep); margin: 1rem 0 .1rem; }
  [class*="st-key-aw-err-"] { width: fit-content !important; max-width: 85%; font-size: 0.85rem;
      color: var(--aw-risk); background: #FFF1EC; border: 2px solid var(--aw-risk); padding: 0.4rem 0.75rem; }
  .citation-link { font-family: var(--aw-pixel); color: var(--aw-sky-deep); font-size: 0.72rem;
      border: 2px solid var(--aw-sky); background: #fff; padding: 0 .45em; display: inline-block;
      margin: 0.15em 0.2em 0 0; }
  .citation-link.sample { color: #B45309; border-color: var(--aw-orange); background: #FFF8EF; }
  .aw-status { display: flex; align-items: center; gap: 0.5rem; font-family: var(--aw-pixel);
      font-size: 0.85rem; color: var(--aw-sky-deep); padding: 0.4rem 0.1rem; }
  .aw-dot { width: .55rem; height: .9rem; background: var(--aw-orange);
      animation: aw-blink 1s steps(2, start) infinite; }
  @keyframes aw-blink { to { visibility: hidden; } }
</style>
""", unsafe_allow_html=True)

WHO = f'<div class="aw-who">{ui.aw_mark(3)} AgentWatch</div>'

if st.radio("Assistant mode", ("Monitoring", "Customer support"), horizontal=True) == "Customer support":
    from src.dashboard.support_chat import render
    render()
    st.stop()

chat: list[dict] = st.session_state.setdefault("aw_chat", [])
store = ChatStore()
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
        st.markdown(WHO, unsafe_allow_html=True)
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
        new_chat()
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

    st.markdown(WHO, unsafe_allow_html=True)
    with st.container(key=f"aw-a-{len(chat)}"):
        reply = st.write_stream(tokens())
    status.empty()
    if state["error"]:
        chat.append({"role": "assistant", "content": state["error"], "error": True})
    else:
        chat.append({"role": "assistant", "content": reply or "", "sources": state["sources"]})
    persist(chat[-2], chat[-1])
    st.rerun()


# --------------------------------------------------------------------------- conversations
def new_chat() -> None:
    """Start an empty conversation. It is stored only once the first question is sent."""
    chat.clear()
    st.session_state["aw_conv_id"] = None


def open_chat(cid: str) -> None:
    chat[:] = store.messages(cid)
    st.session_state["aw_conv_id"] = cid


def persist(*messages: dict) -> None:
    """Save messages to the open conversation, creating it from the first question."""
    cid = st.session_state.get("aw_conv_id")
    if cid is None or store.get(cid) is None:
        first = next((m["content"] for m in messages if m["role"] == "user"), "New conversation")
        cid = store.create(first)
        st.session_state["aw_conv_id"] = cid
    for m in messages:
        store.append(cid, m)


@st.dialog("Rename conversation")
def rename_dialog(cid: str, title: str) -> None:
    new = st.text_input("Title", value=title, key=f"rename-input-{cid}", max_chars=80)
    c1, c2 = st.columns(2)
    if c1.button("Save", type="primary", width="stretch", key=f"rename-save-{cid}"):
        store.rename(cid, new)
        st.rerun()
    if c2.button("Cancel", width="stretch", key=f"rename-cancel-{cid}"):
        st.rerun()


@st.dialog("Delete conversation?")
def delete_dialog(cid: str, title: str) -> None:
    st.markdown(f"**{html.escape(title)}** and all its messages will be deleted. This can't be undone.")
    c1, c2 = st.columns(2)
    if c1.button("Delete", type="primary", icon=":material/delete:", width="stretch",
                 key=f"delete-confirm-{cid}"):
        store.delete(cid)
        if st.session_state.get("aw_conv_id") == cid:
            new_chat()
        st.rerun()
    if c2.button("Cancel", width="stretch", key=f"delete-cancel-{cid}"):
        st.rerun()


def conversations_sidebar() -> None:
    active = st.session_state.get("aw_conv_id")
    with ui.sidebar_top():
        st.button("New conversation", icon=":material/add:", type="primary", width="stretch",
                  key="big-newchat", on_click=new_chat)
        convs = store.list()
        if not convs:
            st.markdown('<div class="aw-conv-empty">No conversations yet. Ask something to start one.</div>',
                        unsafe_allow_html=True)
        group = None
        for c in convs:
            label = group_label(c["updated_at"])
            if label != group:
                st.markdown(f'<div class="aw-section aw-conv-group">{label}</div>', unsafe_allow_html=True)
                group = label
            kind = "convactive" if c["id"] == active else "conv"
            with st.container(key=f"{kind}-{c['id']}", horizontal=True, gap="small"):
                st.button(c["title"], key=f"open-{c['id']}", width="stretch", help=c["title"],
                          on_click=open_chat, args=(c["id"],))
                with st.popover("", icon=":material/more_horiz:", help="Rename or delete"):
                    if st.button("Rename", icon=":material/edit:", key=f"rename-{c['id']}", width="stretch"):
                        rename_dialog(c["id"], c["title"])
                    if st.button("Delete", icon=":material/delete:", key=f"delete-{c['id']}", width="stretch"):
                        delete_dialog(c["id"], c["title"])


# --------------------------------------------------------------------------- page
conversations_sidebar()
trace = ("traced in Langfuse" if assistant.tracing_enabled() else
         '<span title="Set LANGFUSE_PUBLIC_KEY / LANGFUSE_SECRET_KEY">not traced</span>')
_open = store.get(st.session_state.get("aw_conv_id") or "")
_conv_line = (f'<div class="aw-conv-title">{html.escape(_open["title"])}</div>' if _open
              else '<div class="aw-conv-title">New conversation</div>')
ui.page_title("Assistant", _conv_line + f'<div class="aw-meta">{ui.data_badge(live)}<span>Mistral '
              f'<code>{html.escape(assistant.MODEL)}</code> · read-only · {trace}</span></div>')

if reason:
    st.markdown(f'<div class="aw-notice"><span class="ico">!</span><div><b>Assistant offline.</b> '
                f'{html.escape(reason)}. Add it to <code>.env</code> and restart the app.</div></div>',
                unsafe_allow_html=True)

try:
    _pending = backend.get_supervision().value
    _pending = _pending.pending if _pending else None
except Exception:  # noqa: BLE001
    _pending = None
if _pending:
    with st.container(key="aw-panel-action-chat"):
        c1, c2 = st.columns([3, 2], vertical_alignment="center")
        c1.markdown(f'<div class="aw-panel-h" style="font-size:1rem">Decision waiting · '
                    f'{html.escape(_pending.action.value.replace("_", " ").capitalize())}</div>'
                    '<div class="aw-check">Only you can approve it, on the Dashboard.</div>',
                    unsafe_allow_html=True)
        if "aw_dashboard_page" in st.session_state:
            c2.page_link(st.session_state["aw_dashboard_page"], label="Go to Dashboard",
                         icon=":material/arrow_forward:")

if not chat:
    st.markdown(f'''<div class="aw-empty">{ui.aw_mark(8)}
<h4>Ask about your agent</h4>
<p>I read the same data as the Dashboard (spend, forecast, supervisor and V1 vs V2)
and explain it in plain words. I can't change anything.</p></div>''', unsafe_allow_html=True)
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
