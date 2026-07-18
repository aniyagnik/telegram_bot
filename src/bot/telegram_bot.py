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
from dotenv import load_dotenv

load_dotenv()  # must run before the project imports below — src.db.session
# and others read os.environ at IMPORT time (e.g. DATABASE_URL), so .env has
# to be loaded into the process environment first or those reads see nothing.

import html
import logging
import os
import re

from telegram import Update
from telegram.ext import Application, CommandHandler, ContextTypes, MessageHandler, filters

from src.agent.loop import ConversationSession, TurnResult, run_turn
from src.db.session import init_db

_TABLE_SEPARATOR_ROW = re.compile(r"^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$")
_BOLD_ITALIC_MARKERS = re.compile(r"\*{1,2}(\S.*?\S|\S)\*{1,2}")


def _telegram_safe_text(text: str) -> str:
    """Defensive fallback for when the model uses Markdown formatting
    anyway despite the system prompt instructing against it (this is a
    'lite' model — not every instruction is followed perfectly every
    time). Telegram's default send mode (no parse_mode set, which is what
    this bot uses) renders nothing special: a GFM table shows up as raw
    '| a | b |' pipe characters, and '**bold**' shows up as literal
    asterisks. Rather than adopting Telegram's MarkdownV2 (which requires
    escaping most punctuation and fails the whole message if anything is
    missed — a bad fit for arbitrary model-generated text), this strips
    the two artifacts that actually showed up in a real transcript:
    pipe-table rows and bold/italic asterisks."""
    lines = []
    for line in text.splitlines():
        if _TABLE_SEPARATOR_ROW.match(line):
            continue  # drop "|---|---|" style separator rows entirely
        if "|" in line:
            cells = [c.strip() for c in line.strip().strip("|").split("|")]
            cells = [c for c in cells if c]
            if not cells:
                continue  # drop fully-empty rows like "|  |  |  |"
            line = " — ".join(cells)
        lines.append(line)
    cleaned = "\n".join(lines)
    cleaned = _BOLD_ITALIC_MARKERS.sub(r"\1", cleaned)
    # Defensive: a real transcript showed literal "&#39;"/"&quot;" as visible
    # text in a reply. This bot never sets an HTML parse_mode, so there's no
    # legitimate reason for HTML entities to reach the owner as-is — whatever
    # produced them (a model quirk, an intermediate rendering step), this
    # unescapes them back to plain characters before sending.
    return html.unescape(cleaned)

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


_ALLOWED_OUTPUT_DIRS = [
    os.path.realpath(os.environ.get("INVOICE_OUTPUT_DIR", "./generated/invoices")),
    os.path.realpath(os.environ.get("DECK_OUTPUT_DIR", "./generated/decks")),
]


def _is_within_allowed_output_dir(candidate: str) -> bool:
    """Only ever attach files that live inside this app's own generated-
    output directories. Without this, a prompt-injected reply that happens
    to end in .pdf/.pptx and match some real path on disk (e.g. via a
    crafted owner message) could get read off the container filesystem and
    sent back as a Telegram attachment. Resolves symlinks and '..' segments
    first (realpath) so a path like 'generated/invoices/../../etc/passwd'
    can't slip past a naive string-prefix check."""
    real = os.path.realpath(candidate)
    return any(
        real == allowed or real.startswith(allowed + os.sep)
        for allowed in _ALLOWED_OUTPUT_DIRS
    )


async def handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    chat_id = update.effective_chat.id
    text = update.message.text or ""
    session = _get_session(chat_id)

    try:
        turn_result = run_turn(session, text, telegram_update_id=str(update.update_id))
    except Exception:
        logger.exception("agent turn failed for chat %s", chat_id)
        turn_result = TurnResult(text="Something went wrong on my end — please try that again.")

    # generated_files comes straight from what generate_invoice_pdf /
    # generate_analysis_deck actually returned during this turn (see
    # agent/loop.py) — not re-derived by scanning the model's reply text
    # for something that looks like a path. Scanning text was fragile: if
    # the model paraphrased or reformatted the path at all when quoting it
    # back, the file would silently fail to attach with no indication why.
    # _is_within_allowed_output_dir stays as defense in depth regardless.
    for path in turn_result.generated_files:
        if _is_within_allowed_output_dir(path) and os.path.exists(path):
            with open(path, "rb") as fh:
                await update.message.reply_document(document=fh)
        else:
            logger.warning("generated file path failed the allowed-dir check, not sending: %s", path)

    reply_text = turn_result.text
    if turn_result.bill_snapshot:
        # Always appended when a bill was touched this turn — built fresh
        # from the DB in agent/loop.py, independent of what the model's own
        # text said. This is what guarantees the owner sees correct bill
        # contents even if the model's own recollection was wrong (a real,
        # repeated failure mode: items appearing to vanish, duplicated lines).
        reply_text = f"{reply_text}\n\n{turn_result.bill_snapshot}"

    await update.message.reply_text(_telegram_safe_text(reply_text))


def main() -> None:
    init_db()
    token = os.environ["TELEGRAM_BOT_TOKEN"]
    app = Application.builder().token(token).build()
    app.add_handler(CommandHandler("new", handle_new))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_message))

    webhook_url = os.environ.get("WEBHOOK_URL")
    if webhook_url:
        # Production path. Requires a public HTTPS URL Telegram can POST
        # updates to — most PaaS platforms (Railway, Fly.io, etc.) assign
        # one automatically and inject PORT, so this is normally
        # zero-config beyond setting WEBHOOK_URL.
        #
        # url_path embeds the bot token so the webhook endpoint isn't
        # guessable — anyone hitting the base URL without the token in the
        # path gets a 404 rather than being able to POST fake Telegram
        # updates. WEBHOOK_SECRET_TOKEN adds a second, independent check
        # (Telegram echoes it back on the X-Telegram-Bot-Api-Secret-Token
        # header on every request) for defense in depth.
        port = int(os.environ.get("PORT", 8443))
        secret_token = os.environ.get("WEBHOOK_SECRET_TOKEN") or None
        url_path = token
        logger.info("Kirana ops bot starting (webhook mode) at %s", webhook_url)
        app.run_webhook(
            listen="0.0.0.0",
            port=port,
            url_path=url_path,
            webhook_url=f"{webhook_url.rstrip('/')}/{url_path}",
            secret_token=secret_token,
            allowed_updates=Update.ALL_TYPES,
        )
    else:
        # Local-dev fallback. Long polling needs no public URL or TLS cert,
        # so this is what runs when WEBHOOK_URL is unset — e.g. developing
        # on a laptop with no port forwarding. Set WEBHOOK_URL to switch to
        # the production path above.
        logger.info("WEBHOOK_URL not set — starting in polling mode (local dev)")
        app.run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()
