"""
The control loop: observe -> reason -> act (tool call) -> feed result back
-> continue, chaining multiple tool calls within one turn as needed.

Runs on the Gemini Developer API via the Google GenAI SDK, using Gemini's
native chats + function-calling. See README for why we moved off the
Anthropic API (free-tier API access wasn't usable) and picked this shape.
"""
import logging
import os

from google import genai
from google.genai import types

from src.agent.system_prompt import SYSTEM_PROMPT
from src.tools.registry import TOOLS, call_tool

logger = logging.getLogger("kirana_bot.agent")

MODEL = "gemini-3.1-flash-lite"
MAX_TOOL_ITERATIONS = 12  # circuit breaker against runaway tool-call loops

_client_instance: genai.Client | None = None


def _get_client() -> genai.Client:
    """Lazy singleton. genai.Client() validates GEMINI_API_KEY/GOOGLE_API_KEY
    immediately and raises if neither is set — creating it eagerly at
    import time would crash this module on import (e.g. under pytest, or
    if something imports src.agent.loop before python-dotenv has loaded
    .env). Deferring to first real use avoids that, while still caching
    one client for the process lifetime so we're not reopening the HTTP
    connection pool on every turn."""
    global _client_instance
    if _client_instance is None:
        _client_instance = genai.Client()
    return _client_instance


class ConversationSession:
    """Holds message history for one Telegram chat. One instance per
    chat_id, kept in memory for the process lifetime — this is
    CONVERSATION state (cleared by /new chat), distinct from the durable
    store state in the DB (stock, khata, bills, preferences), which
    survives regardless of what happens to this object."""

    def __init__(self, chat_id: int):
        self.chat_id = chat_id
        self.chat = _create_gemini_chat()

    def reset(self):
        self.chat = _create_gemini_chat()


def _create_gemini_chat():
    """Spin up a new Gemini chat pre-configured with our tools and system
    instructions. Gemini's Chat object manages message history internally
    (unlike the Anthropic version, which tracked session.messages by hand)."""
    gemini_tools = [types.Tool(function_declarations=TOOLS)]
    config = types.GenerateContentConfig(
        system_instruction=SYSTEM_PROMPT,
        tools=gemini_tools,
        temperature=0.0,  # deterministic for a bookkeeping agent
    )
    return _get_client().chats.create(model=MODEL, config=config)


def run_turn(session: ConversationSession, owner_message: str, telegram_update_id: str) -> str:
    """Run one full agent turn for an incoming owner message, chaining as
    many tool calls as the model needs, and return the final text reply."""
    current_message = f"[telegram_update_id={telegram_update_id}] {owner_message}"
    final_text_parts: list[str] = []

    for _ in range(MAX_TOOL_ITERATIONS):
        response = session.chat.send_message(current_message)

        if response.text:
            final_text_parts.append(response.text)

        function_calls = response.function_calls
        if not function_calls:
            break

        tool_responses = []
        for call in function_calls:
            try:
                args = dict(call.args) if call.args else {}
                logger.info("calling tool %s with args %s", call.name, args)
                result = call_tool(call.name, args)
                tool_responses.append(
                    types.Part.from_function_response(name=call.name, response={"result": str(result)})
                )
            except Exception as exc:  # noqa: BLE001 — any tool failure (BillingError,
                # KhataError, ...) must be relayed to the model as a function
                # error response, never crash the turn.
                logger.exception("tool %s failed", call.name)
                tool_responses.append(
                    types.Part.from_function_response(name=call.name, response={"error": f"ERROR: {exc}"})
                )

        current_message = tool_responses

    return "\n".join(final_text_parts) if final_text_parts else "(no reply generated)"
