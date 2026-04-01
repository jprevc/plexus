"""Telegram bot gateway.

Receives user messages, resolves the active agent from the session, and
forwards them to the agent's /chat endpoint via the router.

Slash commands:
  /news        – switch to News agent
  /calendar    – switch to Calendar agent
  /todo        – switch to TODO agent
  /briefing    – switch to Briefing agent
  /tutor       – switch to Tutor agent
  /config      – switch to Config agent
  /home        – show agent menu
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

from router import AGENT_URLS, route
from session import AGENT_COMMANDS, SessionManager
from shared.observability import configure_logfire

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
        return True  # no restriction configured — open to all (not recommended)
    return update.effective_user is not None and update.effective_user.id in ALLOWED_USER_IDS


async def _switch_agent(update: Update, context: ContextTypes.DEFAULT_TYPE, agent_key: str) -> None:
    if not _is_allowed(update):
        return
    user_id = update.effective_user.id
    previous_agent = await session.get_active_agent(user_id)
    agent_name = AGENT_COMMANDS[agent_key]
    await session.clear_history(user_id, previous_agent)
    await session.set_active_agent(user_id, agent_name)
    await update.message.reply_text(f"Switched to *{agent_key}* agent.", parse_mode="Markdown")


async def cmd_news(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await _switch_agent(update, context, "news")


async def cmd_calendar(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await _switch_agent(update, context, "calendar")


async def cmd_todo(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await _switch_agent(update, context, "todo")


async def cmd_briefing(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await _switch_agent(update, context, "briefing")


async def cmd_tutor(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await _switch_agent(update, context, "tutor")


async def cmd_config(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await _switch_agent(update, context, "config")


async def cmd_home(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not _is_allowed(update):
        return
    keyboard = [
        [
            InlineKeyboardButton("📰 News", callback_data="news"),
            InlineKeyboardButton("📅 Calendar", callback_data="calendar"),
        ],
        [
            InlineKeyboardButton("✅ TODO", callback_data="todo"),
            InlineKeyboardButton("☀️ Briefing", callback_data="briefing"),
        ],
        [
            InlineKeyboardButton("🎓 Tutor", callback_data="tutor"),
            InlineKeyboardButton("⚙️ Config", callback_data="config"),
        ],
    ]
    markup = InlineKeyboardMarkup(keyboard)
    await update.message.reply_text("Choose an agent:", reply_markup=markup)


async def callback_query_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    query = update.callback_query
    await query.answer()
    agent_key = query.data
    if agent_key in AGENT_COMMANDS:
        user_id = query.from_user.id
        previous_agent = await session.get_active_agent(user_id)
        agent_name = AGENT_COMMANDS[agent_key]
        await session.clear_history(user_id, previous_agent)
        await session.set_active_agent(user_id, agent_name)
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

    result = await route(agent_name, user_id=user_id, message=text, history=history)
    if result.message_history:
        await session.set_history(user_id, agent_name, result.message_history)
    await update.message.reply_text(result.reply, parse_mode="Markdown")


def main() -> None:
    token = os.environ["TELEGRAM_BOT_TOKEN"]
    app = Application.builder().token(token).build()

    app.add_handler(CommandHandler("news", cmd_news))
    app.add_handler(CommandHandler("calendar", cmd_calendar))
    app.add_handler(CommandHandler("todo", cmd_todo))
    app.add_handler(CommandHandler("briefing", cmd_briefing))
    app.add_handler(CommandHandler("tutor", cmd_tutor))
    app.add_handler(CommandHandler("config", cmd_config))
    app.add_handler(CommandHandler("home", cmd_home))
    app.add_handler(CallbackQueryHandler(callback_query_handler))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_message))
    app.add_error_handler(error_handler)

    logger.info("Gateway bot started.")
    app.run_polling()


if __name__ == "__main__":
    main()
