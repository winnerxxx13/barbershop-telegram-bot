from __future__ import annotations

import asyncio
import logging
from contextlib import suppress

from aiogram import Bot, Dispatcher
from aiogram.types import BotCommand

from app.background.reminders import ReminderWorker
from app.config import load_config
from app.database import Database
from app.handlers import build_root_router

logger = logging.getLogger(__name__)


async def main() -> None:
    config = load_config()
    database = Database(config.database_path)
    await database.initialize()

    bot = Bot(token=config.bot_token)
    dispatcher = Dispatcher()
    dispatcher.include_router(build_root_router())
    dispatcher["db"] = database
    dispatcher["admin_id"] = config.admin_id
    dispatcher["shop_timezone"] = config.shop_timezone
    dispatcher["cancellation_deadline_hours"] = config.cancellation_deadline_hours
    dispatcher["waitlist_offer_minutes"] = config.waitlist_offer_minutes

    await bot.set_my_commands(
        [
            BotCommand(command="start", description="Главное меню"),
            BotCommand(command="book", description="Записаться"),
            BotCommand(command="my_booking", description="Мои записи"),
            BotCommand(command="history", description="История посещений"),
            BotCommand(command="cancel", description="Отменить оформление"),
            BotCommand(command="admin", description="Ближайшие записи (администратор)"),
        ]
    )

    reminder_worker = ReminderWorker(
        bot,
        database,
        config.shop_timezone,
        config.reminder_hours_before,
        config.reminder_check_interval_seconds,
    )
    reminder_task = asyncio.create_task(reminder_worker.run())

    try:
        await dispatcher.start_polling(
            bot, allowed_updates=dispatcher.resolve_used_update_types()
        )
    finally:
        reminder_task.cancel()
        with suppress(asyncio.CancelledError):
            await reminder_task
        await bot.session.close()


if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    )
    try:
        asyncio.run(main())
    except (KeyboardInterrupt, SystemExit):
        logger.info("Bot stopped")
