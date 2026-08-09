import logging

from aiogram import Router
from aiogram.types import ErrorEvent

logger = logging.getLogger(__name__)
router = Router(name="errors")


@router.error()
async def handle_error(event: ErrorEvent) -> bool:
    logger.exception("Unhandled update error", exc_info=event.exception)
    update = event.update
    message = update.message or (
        update.callback_query and update.callback_query.message
    )
    if message:
        await message.answer(
            "Произошла ошибка. Попробуйте ещё раз или используйте /start."
        )
    return True
