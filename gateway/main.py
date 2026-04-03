"""Telegram bot gateway.

Receives user messages, resolves the active agent from the session, and
forwards them to the agent's /chat endpoint via the router.

Agent commands are discovered dynamically from the Redis-backed registry
instead of being hardcoded.

Slash commands:
  /<agent_name>  – switch to that agent (if registered)
  /home          – show agent menu
"""

from __future__ import annotations

import logging
import os

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.error import NetworkError
from telegram.ext import (
    Application,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

from router import route
from session import SessionManager
from plexus_core.observability import configure_logfire

configure_logfire(
    "gateway",
    httpx_excluded_urls=[r"https://api\.telegram\.org/bot[^/]+/getUpdates"],
)
logger = logging.getLogger(__name__)

session = SessionManager()

ALLOWED_USER_IDS: set[int] = {
    int(uid.strip())
    for uid in os.environ.get("TELEGRAM_ALLOWED_USER_IDS", "").split(",")
    if uid.strip()
}


def _is_allowed(update: Update) -> bool:
    if not ALLOWED_USER_IDS:
        return True
    return update.effective_user is not None and update.effective_user.id in ALLOWED_USER_IDS


async def cmd_switch_agent(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Catch-all command handler: switch to the agent whose name matches the command."""
    if not _is_allowed(update):
        return
    agent_key = update.message.text.lstrip("/").split()[0].split("@")[0]
    agent_info = await session.registry.get_agent(agent_key)
    if not agent_info:
        await update.message.reply_text(f"Unknown agent: *{agent_key}*", parse_mode="Markdown")
        return

    user_id = update.effective_user.id
    previous_agent = await session.get_active_agent(user_id)
    await session.clear_history(user_id, previous_agent)
    await session.set_active_agent(user_id, agent_key)
    await update.message.reply_text(f"Switched to *{agent_key}* agent.", parse_mode="Markdown")


async def cmd_home(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not _is_allowed(update):
        return
    agents = await session.registry.list_agents()
    if not agents:
        await update.message.reply_text("No agents are currently registered.")
        return

    agents.sort(key=lambda a: a["name"])
    buttons = [
        InlineKeyboardButton(a["name"], callback_data=a["name"])
        for a in agents
    ]
    # Arrange buttons in rows of two
    keyboard = [buttons[i : i + 2] for i in range(0, len(buttons), 2)]
    markup = InlineKeyboardMarkup(keyboard)
    await update.message.reply_text("Choose an agent:", reply_markup=markup)


async def callback_query_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    await query.answer()
    agent_key = query.data
    agent_info = await session.registry.get_agent(agent_key)
    if agent_info:
        user_id = query.from_user.id
        previous_agent = await session.get_active_agent(user_id)
        await session.clear_history(user_id, previous_agent)
        await session.set_active_agent(user_id, agent_key)
        await query.edit_message_text(f"Switched to *{agent_key}* agent.", parse_mode="Markdown")


async def error_handler(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    if isinstance(context.error, NetworkError):
        logger.warning("Transient network error (will retry): %s", context.error)
    else:
        logger.exception("Unhandled exception", exc_info=context.error)


async def handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not _is_allowed(update):
        return
    user_id = update.effective_user.id
    text = update.message.text or ""
    agent_name = await session.get_active_agent(user_id)
    history = await session.get_history(user_id, agent_name)

    result = await route(agent_name, registry=session.registry, user_id=user_id, message=text, history=history)
    if result.message_history:
        await session.set_history(user_id, agent_name, result.message_history)
    try:
        await update.message.reply_text(result.reply, parse_mode="Markdown")
    except Exception:
        logger.debug("Markdown reply failed, retrying as plain text.")
        await update.message.reply_text(result.reply)


def main() -> None:
    token = os.environ["TELEGRAM_BOT_TOKEN"]
    app = Application.builder().token(token).build()

    app.add_handler(CommandHandler("home", cmd_home))
    app.add_handler(CallbackQueryHandler(callback_query_handler))
    # Catch-all for any slash command → dynamic agent switch
    app.add_handler(MessageHandler(filters.COMMAND, cmd_switch_agent))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_message))
    app.add_error_handler(error_handler)

    logger.info("Gateway bot started.")
    app.run_polling()


if __name__ == "__main__":
    main()
