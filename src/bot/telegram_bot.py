"""
Telegram front door. Responsibilities kept deliberately thin:
  - one ConversationSession per chat_id, held in memory (cleared by /new —
    this is what "start a /new chat" means for this bot)
  - pass telegram's own update.update_id into the agent loop so it can be
    used as the idempotency_key for finalize_bill; Telegram's at-least-once
    delivery means the SAME update can arrive twice, and the DB-level
    idempotency guard (not this file) is what actually prevents double-billing
  - everything else (what the message means, which tools to call) is the
    model's job via src/agent/loop.py
"""
import logging
import os

from telegram import Update
from telegram.ext import Application, CommandHandler, ContextTypes, MessageHandler, filters

from src.agent.loop import ConversationSession, run_turn
from src.db.session import init_db

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("kirana_bot")

# chat_id -> ConversationSession. In-memory only, by design (see docstring).
_sessions: dict[int, ConversationSession] = {}


def _get_session(chat_id: int) -> ConversationSession:
    if chat_id not in _sessions:
        _sessions[chat_id] = ConversationSession(chat_id)
    return _sessions[chat_id]


async def handle_new(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    chat_id = update.effective_chat.id
    _sessions[chat_id] = ConversationSession(chat_id)
    await update.message.reply_text(
        "Started a fresh chat. Standing preferences (payment mode, brands, shop details) still apply."
    )


async def handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    chat_id = update.effective_chat.id
    text = update.message.text or ""
    session = _get_session(chat_id)

    try:
        reply = run_turn(session, text, telegram_update_id=str(update.update_id))
    except Exception:
        logger.exception("agent turn failed for chat %s", chat_id)
        reply = "Something went wrong on my end — please try that again."

    # generate_invoice_pdf / generate_analysis_deck return an absolute file
    # path as their tool result; the model tends to quote it back in its
    # reply, so we scan for it and send the actual file as an attachment
    # rather than leaving the owner with a bare filesystem path.
    for line in reply.splitlines():
        candidate = line.strip().strip(".,;:")
        if candidate.endswith((".pdf", ".pptx")) and os.path.exists(candidate):
            with open(candidate, "rb") as fh:
                await update.message.reply_document(document=fh)

    await update.message.reply_text(reply)


def main() -> None:
    init_db()
    token = os.environ["TELEGRAM_BOT_TOKEN"]
    app = Application.builder().token(token).build()
    app.add_handler(CommandHandler("new", handle_new))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_message))
    logger.info("Kirana ops bot starting (polling)...")
    app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
