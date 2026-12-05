---
name: agentwatch-chat
description: Run or integrate AgentWatch customer conversations through its chat MCP server, including session creation, replay, history and recovery.
---

Start a new customer conversation with `create_session`. Render its `opening_message.content` immediately. Keep the returned session UUID with that conversation.

For each user submission generate a fresh run UUID and call `send_message`. If delivery is uncertain, repeat the same text and run UUID in the same session. Display `final_response.answer` and its citations. An `escalated` response is ready to display and recommends specialist assistance. It does not record a completed account operation.

Use `get_messages` to restore the transcript when reopening. The first entry already contains the welcome for new sessions. Use `retry_turn` for a checkpointed execution interrupted by process failure. Close a conversation with `close_session` when requested.
