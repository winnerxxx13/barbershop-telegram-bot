import logging

from aiogram import Bot

logger = logging.getLogger(__name__)


async def notify_user(bot: Bot, telegram_id: int, text: str) -> None:
    try:
        await bot.send_message(telegram_id, text)
    except Exception:
        logger.exception("Could not send Telegram notification to %s", telegram_id)
