from __future__ import annotations

import asyncio
import logging
from datetime import datetime
from zoneinfo import ZoneInfo

from aiogram import Bot

from app.database import Database
from app.keyboards import reminder_keyboard

logger = logging.getLogger(__name__)


class ReminderWorker:
    def __init__(
        self,
        bot: Bot,
        database: Database,
        shop_timezone: ZoneInfo,
        hours_before: int,
        check_interval_seconds: int,
    ) -> None:
        self.bot = bot
        self.database = database
        self.shop_timezone = shop_timezone
        self.hours_before = hours_before
        self.check_interval_seconds = check_interval_seconds

    async def run(self) -> None:
        while True:
            try:
                await self.run_once()
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("Unexpected reminder worker error")
            await asyncio.sleep(self.check_interval_seconds)

    async def run_once(self, now: datetime | None = None) -> None:
        current = now or datetime.now(self.shop_timezone)
        appointments = await self.database.get_due_reminders(current, self.hours_before)
        for appointment in appointments:
            try:
                await self.bot.send_message(
                    appointment.telegram_id,
                    (
                        "Напоминаем о предстоящей записи.\n\n"
                        f"Дата: {appointment.appointment_date}\n"
                        f"Время: {appointment.appointment_time}\n"
                        f"Услуга: {appointment.service_name}\n"
                        f"Мастер: {appointment.master_name}"
                    ),
                    reply_markup=reminder_keyboard(appointment.id),
                )
            except Exception:
                logger.exception(
                    "Reminder delivery failed for appointment %s", appointment.id
                )
                continue
            await self.database.mark_reminder_sent(appointment.id)
