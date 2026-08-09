from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

from aiogram import Bot, F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from app.database import Database
from app.handlers.utils import notify_user
from app.keyboards import dates_keyboard, history_keyboard, masters_keyboard
from app.services.appointments import repeat_booking_draft
from app.services.booking import format_appointment
from app.states import BookingStates

router = Router(name="history")


async def send_client_history(message: Message, db: Database) -> None:
    appointments = await db.get_client_history(message.from_user.id)
    if not appointments:
        await message.answer("В истории пока нет завершённых посещений.")
        return
    shown = appointments[:20]
    await message.answer(
        "Завершённые посещения:\n\n"
        + "\n\n".join(format_appointment(item) for item in shown),
        reply_markup=history_keyboard(shown),
    )


@router.callback_query(F.data.startswith("repeat:"))
async def repeat_appointment(
    callback: CallbackQuery,
    state: FSMContext,
    db: Database,
    shop_timezone: ZoneInfo,
) -> None:
    await callback.answer()
    try:
        appointment_id = int(callback.data.rsplit(":", maxsplit=1)[1])
    except (AttributeError, ValueError):
        await callback.message.answer("Некорректная кнопка повтора.")
        return
    previous = await db.get_appointment(appointment_id)
    if (
        previous is None
        or previous.telegram_id != callback.from_user.id
        or previous.status != "completed"
    ):
        await callback.message.answer("Эту запись нельзя повторить.")
        return
    service = await db.get_service(previous.service_id)
    if service is None:
        await callback.message.answer("Эта услуга больше недоступна.")
        return
    await state.clear()
    await state.update_data(**repeat_booking_draft(previous, service))
    master = await db.get_master(previous.master_id)
    if master is None:
        masters = await db.get_masters()
        await state.set_state(BookingStates.choosing_master)
        await callback.message.answer(
            "Прошлый мастер недоступен. Выберите другого:",
            reply_markup=masters_keyboard(masters),
        )
        return
    now = datetime.now(shop_timezone)
    dates = await db.get_available_dates(master.id, service.id, now.date(), now)
    if not dates:
        await callback.message.answer("У прошлого мастера пока нет свободных дат.")
        return
    await state.update_data(master_id=master.id, master_name=master.name)
    await state.set_state(BookingStates.choosing_date)
    await callback.message.answer(
        "Услуга и мастер выбраны как в прошлый раз. Выберите дату:\n"
        f"{service.name} — {service.price} ₽, мастер {master.name}",
        reply_markup=dates_keyboard(dates),
    )


@router.callback_query(F.data.startswith("attend:"))
async def confirm_attendance(
    callback: CallbackQuery,
    db: Database,
    bot: Bot,
    admin_id: int,
) -> None:
    await callback.answer()
    try:
        appointment_id = int(callback.data.rsplit(":", maxsplit=1)[1])
    except (AttributeError, ValueError):
        await callback.message.answer("Некорректная кнопка подтверждения.")
        return
    appointment = await db.confirm_attendance(appointment_id, callback.from_user.id)
    if appointment is None:
        await callback.message.answer(
            "Подтверждение уже принято или запись больше не активна."
        )
        return
    await callback.message.edit_text(
        "✅ Спасибо, визит подтверждён. Ждём вас!\n\n" + format_appointment(appointment)
    )
    await notify_user(
        bot,
        admin_id,
        "✅ Клиент подтвердил визит\n\n"
        + format_appointment(appointment, include_client=True),
    )
