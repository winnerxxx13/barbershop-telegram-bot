from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery

from app.database import Database
from app.keyboards import cancel_flow_menu, waitlist_ranges_keyboard
from app.states import BookingStates, WaitlistStates

router = Router(name="waitlist")


@router.callback_query(F.data.startswith("waitlist:date:"))
async def choose_waitlist_date(callback: CallbackQuery, state: FSMContext) -> None:
    await callback.answer()
    selected_date = callback.data.rsplit(":", maxsplit=1)[1]
    data = await state.get_data()
    if not isinstance(data.get("service_id"), int) or not isinstance(
        data.get("master_id"), int
    ):
        await state.clear()
        await callback.message.answer("Сценарий записи устарел. Начните заново.")
        return
    await state.update_data(waitlist_date=selected_date)
    await state.set_state(WaitlistStates.choosing_range)
    await callback.message.edit_text(
        "В какое время вам удобно прийти?",
        reply_markup=waitlist_ranges_keyboard(),
    )


@router.callback_query(
    WaitlistStates.choosing_range, F.data.startswith("waitlist:range:")
)
async def add_to_waitlist(
    callback: CallbackQuery, state: FSMContext, db: Database
) -> None:
    await callback.answer()
    parts = callback.data.split(":")
    if len(parts) != 6:
        await callback.message.answer("Некорректный диапазон времени.")
        return
    time_from = f"{parts[2]}:{parts[3]}"
    time_to = f"{parts[4]}:{parts[5]}"
    data = await state.get_data()
    try:
        entry = await db.add_waitlist_entry(
            telegram_id=callback.from_user.id,
            service_id=int(data["service_id"]),
            master_id=int(data["master_id"]),
            requested_date=data["waitlist_date"],
            time_from=time_from,
            time_to=time_to,
        )
    except (KeyError, TypeError, ValueError):
        await state.clear()
        await callback.message.answer("Сценарий записи устарел. Начните заново.")
        return
    await state.clear()
    await callback.message.edit_text(
        "✅ Заявка добавлена в лист ожидания.\n\n"
        f"Дата: {entry.requested_date}\n"
        f"Время: {entry.time_from}–{entry.time_to}\n"
        "Мы сообщим, если подходящее время освободится."
    )


@router.callback_query(F.data.startswith("waitlist:book:"))
async def book_waitlist_offer(
    callback: CallbackQuery,
    state: FSMContext,
    db: Database,
    shop_timezone: ZoneInfo,
) -> None:
    await callback.answer()
    try:
        entry_id = int(callback.data.rsplit(":", maxsplit=1)[1])
    except (AttributeError, ValueError):
        await callback.message.answer("Некорректное предложение.")
        return
    entry = await db.get_waitlist_entry(entry_id)
    now = datetime.now(shop_timezone)
    if (
        entry is None
        or entry.telegram_id != callback.from_user.id
        or entry.status != "offered"
        or entry.offer_expires_at is None
        or datetime.fromisoformat(entry.offer_expires_at) <= now
    ):
        if entry is not None and entry.status == "offered":
            await db.reset_waitlist_offer(entry.id)
        await callback.message.answer("Срок предложения истёк или слот уже недоступен.")
        return
    slots = await db.get_available_slots(
        entry.master_id,
        entry.service_id,
        datetime.fromisoformat(entry.requested_date).date(),
        now,
    )
    if entry.offered_start_time not in slots:
        await db.reset_waitlist_offer(entry.id)
        await callback.message.answer(
            "Это время уже заняли. Заявка остаётся в ожидании."
        )
        return
    service = await db.get_service(entry.service_id)
    master = await db.get_master(entry.master_id)
    if service is None or master is None:
        await callback.message.answer("Услуга или мастер больше недоступны.")
        return
    await state.clear()
    await state.update_data(
        service_id=service.id,
        service_name=service.name,
        price=service.price,
        duration_minutes=service.duration_minutes,
        master_id=master.id,
        master_name=master.name,
        appointment_date=entry.requested_date,
        appointment_time=entry.offered_start_time,
        waitlist_entry_id=entry.id,
    )
    await state.set_state(BookingStates.entering_name)
    await callback.message.answer(
        "Время пока свободно. Введите ваше имя (от 2 до 50 символов):",
        reply_markup=cancel_flow_menu(),
    )
