"""Part C: Assistant chat (tools, streaming loop, tracing tags, page) — offline."""
import contextlib
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.dashboard import assistant, backend, sample_data  # noqa: E402
from src.dashboard.chat_store import ChatStore  # noqa: E402


def _event(content=None, tool_calls=None, usage=None):
    return NS(data=NS(choices=[NS(delta=NS(content=content, tool_calls=tool_calls))], usage=usage))


def _tool_call(name, args, call_id="call_1", index=0):
    return NS(id=call_id, index=index, function=NS(name=name, arguments=json.dumps(args)))


class FakeMistral:
    """Round 1: asks for a tool. Round 2: streams a text answer."""
    def __init__(self, tool="get_worker_metrics", args=None, answer=("Worker cost is ", "**unavailable**.")):
        self.calls = []
        self.tool, self.args, self.answer = tool, args or {}, answer
        self.chat = NS(stream=self._stream)

    def _stream(self, *, model, messages, tools, tool_choice):
        self.calls.append([dict(m) for m in messages])
        if len(self.calls) == 1:
            return iter([_event(tool_calls=[_tool_call(self.tool, self.args)],
                                usage=NS(prompt_tokens=100, completion_tokens=5, total_tokens=105))])
        return iter([_event(content=t) for t in self.answer]
                    + [_event(usage=NS(prompt_tokens=200, completion_tokens=8, total_tokens=208))])


class FakeLangfuse:
    def __init__(self):
        self.observations = []

    @contextlib.contextmanager
    def start_as_current_observation(self, **kw):
        rec = dict(kw, updates=[])
        self.observations.append(rec)
        yield NS(update=lambda **u: rec["updates"].append(u))

    def flush(self):
        pass


class Offline(unittest.TestCase):
    def setUp(self):
        self.p = mock.patch.object(backend, "clickhouse", return_value=None)
        self.p.start()
        sample_data.set_scenario("current")
        backend.reset_sample_state()

    def tearDown(self):
        backend.reset_sample_state()
        sample_data.set_scenario("current")
        self.p.stop()


class ToolTests(Offline):
    def test_every_tool_returns_source_and_json(self):
        sample_data.set_scenario("demo")
        for name in assistant.TOOL_SPECS:
            payload, src = assistant.run_tool(name, {}, budget=0.10)
            self.assertEqual(src, backend.SAMPLE, name)
            self.assertIn("data", payload, name)
            json.dumps(payload, default=str)

    def test_unavailable_stays_null(self):
        payload, _ = assistant.run_tool("get_worker_metrics", {"minutes": 30}, budget=0.1)
        self.assertIsNone(payload["data"]["cost_usd"])
        self.assertGreater(payload["data"]["unattributed_count"], 0)
        payload, _ = assistant.run_tool("get_forecast", {}, budget=0.1)
        self.assertIsNone(payload["data"])
        self.assertIn("not ready", payload["note"])

    def test_supervision_includes_budget_check(self):
        sample_data.set_scenario("demo")
        payload, _ = assistant.run_tool("get_supervision_state", {}, budget=0.10)
        self.assertEqual(payload["data"]["state"]["active_prompt"], "V2")
        self.assertTrue(payload["data"]["budget_check"]["at_risk"])

    def test_tools_are_read_only(self):
        names = set(assistant.TOOL_SPECS)
        self.assertTrue(all(n.startswith("get_") for n in names))


class StreamTurnTests(Offline):
    def test_tool_round_then_streamed_answer(self):
        fake, lf = FakeMistral(), FakeLangfuse()
        events = list(assistant.stream_turn([{"role": "user", "content": "What's the spend?"}],
                                            budget=0.1, client=fake, lf=lf))
        kinds = [e["type"] for e in events]
        self.assertEqual(kinds, ["status", "token", "token", "sources", "done"])
        self.assertEqual("".join(e["text"] for e in events if e["type"] == "token"),
                         "Worker cost is **unavailable**.")
        self.assertEqual(events[3]["items"], [{"label": "worker metrics", "source": "SAMPLE"}])
        # round 2 saw the assistant tool call and the tool result with its id
        msgs = fake.calls[1]
        self.assertEqual(msgs[-2]["tool_calls"][0]["function"]["name"], "get_worker_metrics")
        self.assertEqual(msgs[-1]["role"], "tool")
        self.assertEqual(msgs[-1]["tool_call_id"], "call_1")
        self.assertEqual(json.loads(msgs[-1]["content"])["source"], "SAMPLE")

    def test_trace_tags_keep_chat_out_of_worker_spend(self):
        lf = FakeLangfuse()
        list(assistant.stream_turn([{"role": "user", "content": "hi"}], budget=0.1,
                                   client=FakeMistral(), lf=lf))
        types = [o["as_type"] for o in lf.observations]
        self.assertEqual(types, ["agent", "generation", "tool", "generation"])
        for o in lf.observations:
            self.assertEqual(o["metadata"]["agent_role"], "supervisor")
        gen_usage = [u for o in lf.observations if o["as_type"] == "generation"
                     for u in o["updates"] if u.get("usage_details")]
        self.assertEqual(gen_usage[0]["usage_details"], {"input": 100, "output": 5, "total": 105})

    def test_client_error_becomes_error_event(self):
        bad = NS(chat=NS(stream=mock.Mock(side_effect=RuntimeError("401 Unauthorized"))))
        events = list(assistant.stream_turn([{"role": "user", "content": "hi"}], budget=0.1,
                                            client=bad))
        self.assertEqual([e["type"] for e in events], ["error"])
        self.assertIn("RuntimeError", events[0]["text"])

    def test_unavailable_without_key(self):
        with mock.patch.dict("os.environ", {"MISTRAL_API_KEY": ""}):
            self.assertIn("MISTRAL_API_KEY", assistant.unavailable_reason())


class AssistantPageTest(Offline):
    PAGE = str(ROOT / "src/dashboard/views/assistant.py")

    def setUp(self):
        super().setUp()
        try:
            from streamlit.testing.v1 import AppTest
        except ImportError:
            self.skipTest("streamlit not installed")
        self.AppTest = AppTest
        self.tmp = tempfile.TemporaryDirectory()
        self.db = os.path.join(self.tmp.name, "chats.db")
        self.env = mock.patch.dict("os.environ", {
            "AGENTWATCH_CHAT_DB": self.db,
            "AGENTWATCH_CHECKPOINT_DB": os.path.join(self.tmp.name, "support.db"),
        })
        self.env.start()

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()
        super().tearDown()

    def _live_chat(self, fake=None):
        """Context: assistant available, fake Mistral, no tracing."""
        stack = contextlib.ExitStack()
        stack.enter_context(mock.patch.object(assistant, "unavailable_reason", return_value=None))
        stack.enter_context(mock.patch.object(assistant, "make_client",
                                              side_effect=lambda: fake or FakeMistral()))
        stack.enter_context(mock.patch.object(assistant, "make_langfuse", return_value=None))
        return stack

    def _monitoring_page(self):
        at = self.AppTest.from_file(self.PAGE, default_timeout=30).run()
        return at.radio[0].set_value("Monitoring").run()

    def _open_buttons(self, at):
        return [b for b in at.button if (b.key or "").startswith("open-")]

    def test_question_is_stored_and_listed(self):
        with self._live_chat():
            at = self._monitoring_page()
            self.assertIn("No conversations yet", "".join(m.value for m in at.markdown))
            at.chat_input[0].set_value("What's the worker spend?").run()
            self.assertFalse(at.exception, [e.value for e in at.exception])
        convs = ChatStore(self.db).list()
        self.assertEqual([c["title"] for c in convs], ["What's the worker spend?"])
        self.assertEqual([m["role"] for m in ChatStore(self.db).messages(convs[0]["id"])],
                         ["user", "assistant"])
        self.assertEqual([b.label for b in self._open_buttons(at)], ["What's the worker spend?"])

    def test_new_conversation_then_reopen_old_one(self):
        with self._live_chat():
            at = self._monitoring_page()
            at.chat_input[0].set_value("first question").run()
            at.button(key="big-newchat").click().run()
            self.assertEqual(at.session_state["aw_chat"], [])
            at.chat_input[0].set_value("second question").run()
            self.assertEqual([b.label for b in self._open_buttons(at)],
                             ["second question", "first question"])
            next(b for b in self._open_buttons(at) if b.label == "first question").click().run()
            self.assertFalse(at.exception, [e.value for e in at.exception])
            self.assertEqual(at.session_state["aw_chat"][0]["content"], "first question")
            # a follow-up goes into the reopened conversation, not a new one
            at.chat_input[0].set_value("follow-up").run()
        convs = {c["title"]: c["id"] for c in ChatStore(self.db).list()}
        self.assertEqual(len(convs), 2)
        self.assertEqual(len(ChatStore(self.db).messages(convs["first question"])), 4)

    def test_slash_commands_are_not_stored(self):
        with self._live_chat():
            at = self._monitoring_page()
            at.chat_input[0].set_value("/help").run()
        self.assertEqual(ChatStore(self.db).list(), [])

    def test_delete_removes_conversation(self):
        store = ChatStore(self.db)
        cid = store.create("delete me")
        store.append(cid, {"role": "user", "content": "delete me"})
        with self._live_chat():
            at = self._monitoring_page()
            at.button(key=f"open-{cid}").click().run()
            at.button(key=f"delete-{cid}").click().run()
            at.button(key=f"delete-confirm-{cid}").click().run()
            self.assertFalse(at.exception, [e.value for e in at.exception])
            self.assertEqual(at.session_state["aw_chat"], [], "deleting the open chat starts a new one")
        self.assertEqual(ChatStore(self.db).list(), [])

    def test_disabled_without_key(self):
        with mock.patch.object(assistant, "unavailable_reason", return_value="MISTRAL_API_KEY is not set"):
            at = self._monitoring_page()
        self.assertFalse(at.exception, [e.value for e in at.exception])
        self.assertTrue(at.chat_input[0].disabled)
        self.assertTrue(any("MISTRAL_API_KEY" in m.value and "aw-notice" in m.value for m in at.markdown))

    def test_question_streams_reply_with_sources_and_new_clears(self):
        fake = FakeMistral()
        with mock.patch.object(assistant, "unavailable_reason", return_value=None), \
             mock.patch.object(assistant, "make_client", return_value=fake), \
             mock.patch.object(assistant, "make_langfuse", return_value=None):
            at = self._monitoring_page()
            at.chat_input[0].set_value("What's the worker spend?").run()
            self.assertFalse(at.exception, [e.value for e in at.exception])
            chat = at.session_state["aw_chat"]
            self.assertEqual([m["role"] for m in chat], ["user", "assistant"])
            self.assertEqual(chat[1]["content"], "Worker cost is **unavailable**.")
            self.assertEqual(chat[1]["sources"][0]["label"], "worker metrics")
            self.assertTrue(any("citation-link" in m.value for m in at.markdown))
            at.chat_input[0].set_value("/new").run()
            self.assertEqual(at.session_state["aw_chat"], [])

    def test_help_is_local(self):
        fake = FakeMistral()
        with mock.patch.object(assistant, "unavailable_reason", return_value=None), \
             mock.patch.object(assistant, "make_client", return_value=fake):
            at = self._monitoring_page()
            at.chat_input[0].set_value("/help").run()
        self.assertEqual(fake.calls, [], "slash commands never reach the model")
        self.assertEqual(at.session_state["aw_chat"][0]["role"], "note")


if __name__ == "__main__":
    unittest.main()
