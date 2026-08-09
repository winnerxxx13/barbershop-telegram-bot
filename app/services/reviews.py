import logging

from aiogram import Bot

from app.database import Database
from app.keyboards import review_rating_keyboard
from app.models import Appointment

logger = logging.getLogger(__name__)


async def request_review(
    bot: Bot, database: Database, appointment: Appointment
) -> bool:
    if appointment.status != "completed" or appointment.review_requested_at:
        return False
    try:
        await bot.send_message(
            appointment.telegram_id,
            "Как прошло посещение? Поставьте оценку от 1 до 5:",
            reply_markup=review_rating_keyboard(appointment.id),
        )
    except Exception:
        logger.exception(
            "Review request delivery failed for appointment %s", appointment.id
        )
        return False
    return await database.mark_review_requested(appointment.id)
