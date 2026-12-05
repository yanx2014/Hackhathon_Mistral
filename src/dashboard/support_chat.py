"""Support mode for the Assistant page, backed by the worker's durable sessions."""
import os
from uuid import uuid4

import streamlit as st

from src.dashboard import backend
from src.worker.agentwatch_support.session_service import SessionService
from src.worker.agentwatch_support.supervisor_state import WorkerControlUnavailable, WorkerPaused


def render():
    mode = os.getenv("AGENTWATCH_SUPPORT_MODE") or ("live" if os.getenv("MISTRAL_API_KEY") else "mock")
    st.header("Customer support")
    if mode not in {"live", "mock"}:
        st.error("Set AGENTWATCH_SUPPORT_MODE to live or mock.")
        return
    st.caption("Live worker" if mode == "live" else "Offline policy worker")

    # Use the dashboard's active control store in connected mode, even when it
    # uses its default path. Standalone workers still honor AGENTWATCH_STATE_DB.
    control = backend.controls() if backend.is_live() else None
    with SessionService(supervisor_path=control.path if control else None) as service:
        if st.button("New support conversation") or "support_sid" not in st.session_state:
            st.session_state.support_sid = service.create_session()
            st.session_state.pop("support_submission", None)
        sid = st.session_state.support_sid
        opening = service.get_session(sid)["opening_message"]
        if opening:
            st.chat_message("assistant").write(opening["content"])
        for turn in service.get_history(sid):
            st.chat_message("user").text(turn["ticket_text"])
            reply = turn["final_response"]
            with st.chat_message("assistant"):
                st.write(reply["answer"])
                if reply["citations"]:
                    st.caption(f"{reply['intent']} · {reply['routing_destination']} · {', '.join(reply['citations'])}")

        if error := st.session_state.pop("support_error", None):
            st.warning(error)
        pending = st.session_state.get("support_submission")
        question = st.chat_input("Ask the support agent", disabled=bool(pending))
        if question:
            pending = {"message": question, "run_id": str(uuid4())}
            st.session_state.support_submission = pending
        elif not (pending and st.button("Retry support message")):
            return

        # A retry reuses its run ID, including after a Streamlit interruption.
        try:
            with st.spinner("Checking support policy…"):
                service.send_message(sid, mode=mode, **pending)
        except (ValueError, WorkerPaused, WorkerControlUnavailable) as exc:
            st.session_state.pop("support_submission", None)
            st.session_state.support_error = str(exc)
            st.rerun()
        except RuntimeError:
            st.session_state.support_error = "The worker could not finish this message. Retry to resume the same turn."
            st.rerun()
        st.session_state.pop("support_submission", None)
        st.rerun()
