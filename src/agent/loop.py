"""
The control loop: observe -> reason -> act (tool call) -> feed result back
-> continue, chaining multiple tool calls within one turn as needed.

Built directly on the Anthropic Messages API's tool-use primitives rather
than the Claude Agent SDK's CLI-subprocess harness — see README for why.
This module IS the harness for this project: it owns the loop, the tool
dispatch, and per-conversation message history. Skills/tools themselves
(src/tools/*) contain zero orchestration logic, only domain behavior.
"""
import os

import anthropic

from src.agent.system_prompt import SYSTEM_PROMPT
from src.tools.registry import TOOLS, call_tool

MODEL = "claude-sonnet-4-6"
MAX_TOOL_ITERATIONS = 12  # circuit breaker against runaway tool-call loops


class ConversationSession:
    """Holds message history for one Telegram chat. One instance per
    chat_id, kept in memory for the process lifetime — this is
    CONVERSATION state (cleared by /new chat), distinct from the durable
    store state in the DB (stock, khata, bills, preferences), which
    survives regardless of what happens to this object."""

    def __init__(self, chat_id: int):
        self.chat_id = chat_id
        self.messages: list[dict] = []

    def reset(self):
        self.messages = []


def _client() -> anthropic.Anthropic:
    return anthropic.Anthropic(api_key=os.environ["ANTHROPIC_API_KEY"])


def run_turn(session: ConversationSession, owner_message: str, telegram_update_id: str) -> str:
    """Run one full agent turn for an incoming owner message, chaining as
    many tool calls as the model needs, and return the final text reply."""
    client = _client()

    session.messages.append({
        "role": "user",
        "content": (
            f"[telegram_update_id={telegram_update_id}] {owner_message}"
        ),
    })

    final_text_parts: list[str] = []

    for _ in range(MAX_TOOL_ITERATIONS):
        response = client.messages.create(
            model=MODEL,
            max_tokens=1024,
            system=SYSTEM_PROMPT,
            tools=TOOLS,
            messages=session.messages,
        )

        session.messages.append({"role": "assistant", "content": response.content})

        tool_uses = [b for b in response.content if b.type == "tool_use"]
        text_blocks = [b.text for b in response.content if b.type == "text"]
        final_text_parts.extend(text_blocks)

        if response.stop_reason != "tool_use":
            break

        tool_results = []
        for block in tool_uses:
            try:
                result = call_tool(block.name, block.input)
                tool_results.append({
                    "type": "tool_result",
                    "tool_use_id": block.id,
                    "content": str(result),
                })
            except Exception as exc:  # noqa: BLE001 — deliberately broad: any
                # tool failure (BillingError, KhataError, ...) must be relayed
                # to the model as a tool error, never crash the turn.
                tool_results.append({
                    "type": "tool_result",
                    "tool_use_id": block.id,
                    "content": f"ERROR: {exc}",
                    "is_error": True,
                })

        session.messages.append({"role": "user", "content": tool_results})

    return "\n".join(final_text_parts) if final_text_parts else "(no reply generated)"
