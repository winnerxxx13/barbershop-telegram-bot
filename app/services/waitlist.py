import logging
from datetime import datetime

from aiogram import Bot

from app.database import Database
from app.keyboards import waitlist_booking_keyboard
from app.models import Appointment, WaitlistEntry

logger = logging.getLogger(__name__)


async def notify_waitlist_for_release(
    bot: Bot,
    database: Database,
    appointment: Appointment,
    now: datetime,
    offer_minutes: int,
) -> WaitlistEntry | None:
    entry = await database.offer_waitlist_for_released_slot(
        appointment, now, offer_minutes
    )
    if entry is None:
        return None
    try:
        await bot.send_message(
            entry.telegram_id,
            (
                "Освободилось подходящее время!\n\n"
                f"Дата: {entry.requested_date}\n"
                f"Время: {entry.offered_start_time}–{entry.offered_end_time}\n"
                f"Услуга: {entry.service_name}\n"
                f"Мастер: {entry.master_name}\n\n"
                f"Предложение действует {offer_minutes} минут. "
                "Запись получит тот, кто первым успешно завершит бронирование."
            ),
            reply_markup=waitlist_booking_keyboard(entry.id),
        )
    except Exception:
        await database.reset_waitlist_offer(entry.id)
        logger.exception("Waitlist notification failed for entry %s", entry.id)
        return None
    return entry
