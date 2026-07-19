"""
The control loop: observe -> reason -> act (tool call) -> feed result back
-> continue, chaining multiple tool calls within one turn as needed.

Runs on the Gemini Developer API via the Google GenAI SDK, using Gemini's
native chats + function-calling. See README for why we moved off the
Anthropic API (free-tier API access wasn't usable) and picked this shape.
"""
import logging
from dataclasses import dataclass, field
from datetime import datetime
from zoneinfo import ZoneInfo

from google import genai
from google.genai import types

from src.agent.system_prompt import SYSTEM_PROMPT
from src.tools.billing import get_recoverable_draft
from src.tools.preferences import get_preference
from src.tools.registry import TOOLS, call_tool

logger = logging.getLogger("kirana_bot.agent")

MODEL = "gemini-3.1-flash-lite"
MAX_TOOL_ITERATIONS = 12  # circuit breaker against runaway tool-call loops
IST = ZoneInfo("Asia/Kolkata")

# Tools whose successful result IS a generated file's path. Tracked directly
# from the tool's own return value (see run_turn) rather than by scanning
# the model's free-text reply for something that looks like a path — the
# model may paraphrase or reformat a path when quoting it back, which would
# make a text-scan silently miss the file (see TurnResult.generated_files).
_FILE_GENERATING_TOOLS = {"generate_invoice_pdf", "generate_analysis_deck"}

# Tools that create/mutate/view a bill's contents. Whenever one of these
# runs during a turn, we re-fetch the bill fresh at the very end (see
# _render_bill_snapshot) and append a code-rendered summary — the model's
# own free-text recollection of "what's on the bill now" has repeatedly
# proven unreliable in real transcripts (items silently vanishing from what
# it displays, duplicated lines, inconsistent spacing) even with pre-
# formatted display_lines available to relay verbatim. This makes the
# owner-visible bill state deterministic and correct regardless of what
# text the model chooses to write.
_BILL_TOUCHING_TOOLS = {
    "start_bill", "add_item_to_bill", "remove_item_from_bill",
    "edit_item_qty", "preview_bill", "finalize_bill",
}


@dataclass
class TurnResult:
    text: str
    generated_files: list[str] = field(default_factory=list)
    bill_snapshot: str | None = None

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
    survives regardless of what happens to this object.

    In-memory state is lost on a container restart/scale-down too, not
    just on /new — a fresh ConversationSession then gets constructed for
    a chat that may have had a bill mid-build. __init__ checks the DB for
    a recoverable draft in that case; reset() (an explicit, deliberate
    /new from the owner) does not, since that's a purposeful fresh start."""

    def __init__(self, chat_id: int):
        self.chat_id = chat_id
        self.chat = _create_gemini_chat(chat_id, recover=True)

    def reset(self):
        self.chat = _create_gemini_chat(self.chat_id, recover=False)


def _create_gemini_chat(chat_id: int | None, recover: bool):
    """Spin up a new Gemini chat pre-configured with our tools and system
    instructions. Gemini's Chat object manages message history internally
    (unlike the Anthropic version, which tracked session.messages by hand).

    If `recover` is set and this chat has a recent unfinished draft bill
    (see get_recoverable_draft), its contents are folded into the system
    instruction as a note — restoring context an in-memory-only session
    would otherwise have lost on restart, without ever trusting the model
    to supply a chat_id/bill_id itself."""
    system_instruction = SYSTEM_PROMPT
    if recover:
        draft = get_recoverable_draft(chat_id)
        if draft is not None:
            system_instruction += (
                f"\n\nNOTE: This chat has an unfinished draft bill (bill_id={draft['bill_id']}) "
                f"from earlier: {draft['items']}. If the owner continues building or asks to "
                f"finalize/preview it, use bill_id={draft['bill_id']} rather than starting a new "
                f"bill — unless they clearly want to start fresh, in which case call start_bill again."
            )

    gemini_tools = [types.Tool(function_declarations=TOOLS)]
    config = types.GenerateContentConfig(
        system_instruction=system_instruction,
        tools=gemini_tools,
        temperature=0.0,  # deterministic for a bookkeeping agent
    )
    return _get_client().chats.create(model=MODEL, config=config)


def _render_bill_snapshot(preview: dict) -> str:
    """Deterministic, code-generated bill view — never composed by the
    model. Built purely from a tool's own return value (display_lines,
    already correctly formatted in src/tools/billing.py)."""
    header = "Bill finalized:" if preview["status"] == "finalized" else "Current bill:"
    lines = [header, *preview["display_lines"], preview["display_total"]]
    if preview["status"] == "finalized" and preview.get("payment_mode"):
        lines.append(f"Payment mode: {preview['payment_mode'].upper()}")
    return "\n".join(lines)


def run_turn(session: ConversationSession, owner_message: str, telegram_update_id: str) -> TurnResult:
    """Run one full agent turn for an incoming owner message, chaining as
    many tool calls as the model needs, and return the final text reply
    plus any files it generated along the way."""
    # The model has no innate clock — a real test session showed it guessing
    # "this week" was January 2025, over a year and a half off the actual
    # date, and only got corrected once the owner explicitly told it what
    # today's date was. Grounding this every turn (not just once at session
    # start, which would go stale across a long-running conversation or one
    # that crosses midnight) removes the guessing entirely for any
    # date-relative request ("today's sales", "this week's deck", etc.).
    now_ist = datetime.now(IST)
    current_message = (
        f"[telegram_update_id={telegram_update_id}] "
        f"[current_date={now_ist.strftime('%Y-%m-%d')} ({now_ist.strftime('%A')}), IST] "
        f"{owner_message}"
    )
    final_text_parts: list[str] = []
    generated_files: list[str] = []
    last_bill_id: int | None = None
    just_finalized_bill_id: int | None = None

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
                if call.name == "start_bill":
                    # chat_id is NOT part of start_bill's tool schema (see
                    # registry.py) — the model can't set or spoof it. It's
                    # injected here from the session's own Telegram
                    # chat_id, purely so get_recoverable_draft() can later
                    # scope recovery correctly.
                    args["chat_id"] = session.chat_id
                logger.info("calling tool %s with args %s", call.name, args)
                result = call_tool(call.name, args)
                if call.name in _FILE_GENERATING_TOOLS:
                    # result IS the file path (str) for these two tools —
                    # captured directly from the source of truth, not
                    # re-derived later by scanning the model's reply text.
                    generated_files.append(str(result))
                if call.name in _BILL_TOUCHING_TOOLS and isinstance(result, dict) and "bill_id" in result:
                    last_bill_id = result["bill_id"]
                    if call.name == "finalize_bill":
                        just_finalized_bill_id = result["bill_id"]

                result_str = str(result)
                if call.name == "get_stock" and isinstance(result, list) and len(result) > 1:
                    # A system-prompt rule alone has not been reliable
                    # enough here in real testing — the model has still
                    # intermittently picked one match and added it without
                    # asking. Appending the warning directly onto THIS
                    # tool's result, at the exact moment the model is
                    # deciding what to do next, is a stronger signal than
                    # one more general rule buried in a much longer system
                    # prompt.
                    result_str += (
                        f"\n\n[SYSTEM: {len(result)} different products matched this query. "
                        f"This is ambiguous — you MUST ask the owner which one they mean before "
                        f"calling add_item_to_bill. Do not pick one yourself.]"
                    )
                tool_responses.append(
                    types.Part.from_function_response(name=call.name, response={"result": result_str})
                )
            except Exception as exc:  # noqa: BLE001 — any tool failure (BillingError,
                # KhataError, ...) must be relayed to the model as a function
                # error response, never crash the turn.
                logger.exception("tool %s failed", call.name)
                tool_responses.append(
                    types.Part.from_function_response(name=call.name, response={"error": f"ERROR: {exc}"})
                )

        current_message = tool_responses

    text = "\n".join(final_text_parts) if final_text_parts else "(no reply generated)"

    if just_finalized_bill_id is not None:
        # Opt-in only — auto-generating (and writing to disk) an invoice
        # for every single cash sale isn't clearly wanted by default (the
        # assignment treats "invoice as PDF" as its own on-demand request),
        # so this stays off unless the owner has explicitly turned it on
        # via set_preference. Implemented here in code rather than as a
        # prompt instruction — prompt-only reliability for "always do X
        # after Y" has repeatedly proven insufficient in real testing.
        auto_invoice = (get_preference("auto_invoice_on_finalize") or "").strip().lower() in ("true", "1", "yes", "on")
        already_generated = any(f"invoice_{just_finalized_bill_id}.pdf" in f for f in generated_files)
        if auto_invoice and not already_generated:
            try:
                path = call_tool("generate_invoice_pdf", {"bill_id": just_finalized_bill_id})
                generated_files.append(str(path))
            except Exception:
                logger.exception("auto-invoice generation failed for bill_id=%s", just_finalized_bill_id)

    bill_snapshot = None
    if last_bill_id is not None:
        try:
            # Deliberately re-fetched here, fresh, bypassing the model
            # entirely — this is DB truth at the moment the turn ends, not
            # whatever the model last said or remembered mid-conversation.
            fresh = call_tool("preview_bill", {"bill_id": last_bill_id})
            bill_snapshot = _render_bill_snapshot(fresh)
        except Exception:
            logger.exception("failed to build final bill snapshot for bill_id=%s", last_bill_id)

    return TurnResult(text=text, generated_files=generated_files, bill_snapshot=bill_snapshot)
