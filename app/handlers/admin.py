from __future__ import annotations

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from aiogram import Bot, F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import BufferedInputFile, CallbackQuery, Message

from app.database import Database, InvalidStatusTransitionError
from app.handlers.utils import notify_user
from app.keyboards import (
    admin_appointment_keyboard,
    admin_clients_keyboard,
    admin_menu_keyboard,
    export_period_keyboard,
)
from app.services.booking import format_appointment
from app.services.reporting import build_appointments_csv, format_statistics
from app.services.reviews import request_review
from app.services.waitlist import notify_waitlist_for_release
from app.states import AdminStates

router = Router(name="admin")


def _is_admin(user_id: int, admin_id: int) -> bool:
    return user_id == admin_id


async def _deny(message: Message) -> None:
    await message.answer("Команда доступна только администратору.")


@router.message(Command("admin"))
@router.message(Command("appointments"))
async def admin_menu(message: Message, admin_id: int) -> None:
    if not _is_admin(message.from_user.id, admin_id):
        await _deny(message)
        return
    await message.answer(
        "Панель администратора. Выберите раздел:",
        reply_markup=admin_menu_keyboard(),
    )


@router.callback_query(F.data.in_({"admin:list:today", "admin:list:upcoming"}))
async def list_appointments(
    callback: CallbackQuery,
    db: Database,
    admin_id: int,
    shop_timezone: ZoneInfo,
) -> None:
    await callback.answer()
    if not _is_admin(callback.from_user.id, admin_id):
        await _deny(callback.message)
        return
    now = datetime.now(shop_timezone)
    if callback.data == "admin:list:today":
        appointments = await db.get_appointments_by_date(now.date().isoformat())
        title = "Записи на сегодня"
    else:
        appointments = await db.get_upcoming_appointments(
            now.date().isoformat(), now.strftime("%H:%M"), limit=50
        )
        title = "Ближайшие записи"
    await _send_appointments(callback.message, appointments, title)


@router.callback_query(F.data == "admin:find")
async def begin_find_appointment(
    callback: CallbackQuery, state: FSMContext, admin_id: int
) -> None:
    await callback.answer()
    if not _is_admin(callback.from_user.id, admin_id):
        await _deny(callback.message)
        return
    await state.set_state(AdminStates.finding_appointment)
    await callback.message.answer("Введите номер записи, например: 15")


@router.message(AdminStates.finding_appointment)
async def find_appointment(
    message: Message, state: FSMContext, db: Database, admin_id: int
) -> None:
    if not _is_admin(message.from_user.id, admin_id):
        await state.clear()
        await _deny(message)
        return
    try:
        appointment_id = int(message.text.strip())
    except (AttributeError, ValueError):
        await message.answer("Введите целый номер записи.")
        return
    appointment = await db.get_appointment(appointment_id)
    if appointment is None:
        await message.answer("Запись с таким номером не найдена.")
        return
    await state.clear()
    await message.answer(
        format_appointment(appointment, include_client=True),
        reply_markup=(
            admin_appointment_keyboard(appointment)
            if appointment.status == "confirmed"
            else None
        ),
    )


@router.callback_query(F.data.startswith("admin:status:"))
async def change_appointment_status(
    callback: CallbackQuery,
    db: Database,
    bot: Bot,
    admin_id: int,
    shop_timezone: ZoneInfo,
    waitlist_offer_minutes: int,
) -> None:
    await callback.answer()
    if not _is_admin(callback.from_user.id, admin_id):
        await _deny(callback.message)
        return
    parts = callback.data.split(":")
    if len(parts) != 4:
        await callback.message.answer("Некорректное действие.")
        return
    status, raw_id = parts[2], parts[3]
    try:
        appointment = await db.transition_appointment_status(int(raw_id), status)
    except (InvalidStatusTransitionError, ValueError):
        await callback.message.edit_text(
            "Статус записи уже изменён; эта кнопка устарела."
        )
        return
    if appointment is None:
        await callback.message.edit_text("Запись не найдена.")
        return
    labels = {
        "completed": "Клиент пришёл, запись завершена",
        "no_show": "Отмечена неявка клиента",
        "cancelled": "Запись отменена администратором",
    }
    await callback.message.edit_text(
        f"✅ {labels[status]}.\n\n"
        + format_appointment(appointment, include_client=True)
    )
    await notify_user(
        bot,
        appointment.telegram_id,
        f"Статус вашей записи изменён: {labels[status].lower()}.\n\n"
        + format_appointment(appointment),
    )
    if status == "cancelled":
        await notify_waitlist_for_release(
            bot,
            db,
            appointment,
            datetime.now(shop_timezone),
            waitlist_offer_minutes,
        )
    elif status == "completed":
        await request_review(bot, db, appointment)


@router.callback_query(F.data == "admin:clients")
async def list_clients(callback: CallbackQuery, db: Database, admin_id: int) -> None:
    await callback.answer()
    if not _is_admin(callback.from_user.id, admin_id):
        await _deny(callback.message)
        return
    clients = await db.get_clients(limit=50)
    if not clients:
        await callback.message.answer("Клиентов пока нет.")
        return
    await callback.message.answer(
        f"Клиенты ({len(clients)}, не более 50):",
        reply_markup=admin_clients_keyboard(clients),
    )


@router.callback_query(F.data.startswith("admin:client:"))
async def show_client(callback: CallbackQuery, db: Database, admin_id: int) -> None:
    await callback.answer()
    if not _is_admin(callback.from_user.id, admin_id):
        await _deny(callback.message)
        return
    try:
        telegram_id = int(callback.data.rsplit(":", maxsplit=1)[1])
    except (AttributeError, ValueError):
        await callback.message.answer("Некорректный идентификатор клиента.")
        return
    clients = await db.get_clients(limit=50)
    client = next((item for item in clients if item.telegram_id == telegram_id), None)
    if client is None:
        await callback.message.answer("Клиент не найден.")
        return
    appointments = await db.get_all_client_appointments(telegram_id, limit=10)
    details = [
        f"Клиент: {client.name}",
        f"Телефон: {client.phone}",
        f"Telegram ID: {client.telegram_id}",
        f"Первое обращение: {client.first_seen_at}",
        f"Последнее обращение: {client.last_seen_at}",
        f"Завершено: {client.completed_count}",
        f"Отменено: {client.cancelled_count}",
        f"Неявок: {client.no_show_count}",
    ]
    if appointments:
        details.append("\nПоследние записи:")
        for appointment in appointments:
            details.append(
                "\n"
                + format_appointment(appointment)
                + f"\nСтатус: {appointment.status}"
            )
    await callback.message.answer("\n".join(details))


@router.callback_query(F.data == "admin:stats")
async def show_statistics(
    callback: CallbackQuery,
    db: Database,
    admin_id: int,
    shop_timezone: ZoneInfo,
) -> None:
    await callback.answer()
    if not _is_admin(callback.from_user.id, admin_id):
        await _deny(callback.message)
        return
    data = await db.get_statistics_data(datetime.now(shop_timezone).date())
    await callback.message.answer(format_statistics(data))


@router.callback_query(F.data == "admin:waitlist")
async def show_waitlist(callback: CallbackQuery, db: Database, admin_id: int) -> None:
    await callback.answer()
    if not _is_admin(callback.from_user.id, admin_id):
        await _deny(callback.message)
        return
    entries = await db.get_waitlist_entries(limit=50)
    if not entries:
        await callback.message.answer("Лист ожидания пуст.")
        return
    await callback.message.answer(
        "Лист ожидания (не более 50):\n\n"
        + "\n\n".join(
            f"#{item.id} · {item.requested_date} · {item.time_from}–{item.time_to}\n"
            f"{item.service_name}, мастер {item.master_name}\n"
            f"Telegram ID: {item.telegram_id} · статус: {item.status}"
            for item in entries
        )
    )


@router.callback_query(F.data == "admin:reviews")
async def show_reviews(callback: CallbackQuery, db: Database, admin_id: int) -> None:
    await callback.answer()
    if not _is_admin(callback.from_user.id, admin_id):
        await _deny(callback.message)
        return
    reviews = await db.get_reviews(limit=50)
    if not reviews:
        await callback.message.answer("Отзывов пока нет.")
        return
    await callback.message.answer(
        "Последние отзывы (не более 50):\n\n"
        + "\n\n".join(
            f"Запись #{item.appointment_id} · мастер {item.master_name}\n"
            f"Оценка: {item.rating}/5\nКомментарий: {item.comment or '—'}"
            for item in reviews
        )
    )


@router.callback_query(F.data == "admin:export")
async def choose_export_period(callback: CallbackQuery, admin_id: int) -> None:
    await callback.answer()
    if not _is_admin(callback.from_user.id, admin_id):
        await _deny(callback.message)
        return
    await callback.message.answer(
        "Выберите период экспорта:", reply_markup=export_period_keyboard()
    )


@router.callback_query(F.data.startswith("admin:export:"))
async def export_appointments(
    callback: CallbackQuery,
    db: Database,
    admin_id: int,
    shop_timezone: ZoneInfo,
) -> None:
    await callback.answer()
    if not _is_admin(callback.from_user.id, admin_id):
        await _deny(callback.message)
        return
    period = callback.data.rsplit(":", maxsplit=1)[1]
    today = datetime.now(shop_timezone).date()
    if period == "all":
        start_date = end_date = None
        suffix = "all"
    elif period in {"7", "30"}:
        days = int(period)
        start_date = (today - timedelta(days=days - 1)).isoformat()
        end_date = today.isoformat()
        suffix = f"{days}d"
    else:
        await callback.message.answer("Некорректный период экспорта.")
        return
    appointments = await db.get_appointments_for_period(start_date, end_date)
    document = BufferedInputFile(
        build_appointments_csv(appointments),
        filename=f"appointments-{today.isoformat()}-{suffix}.csv",
    )
    await callback.message.answer_document(
        document, caption=f"Экспортировано записей: {len(appointments)}"
    )


async def _send_appointments(message: Message, appointments: list, title: str) -> None:
    if not appointments:
        await message.answer(f"{title}: записей нет.")
        return
    await message.answer(f"{title} ({len(appointments)}):")
    for appointment in appointments:
        await message.answer(
            format_appointment(appointment, include_client=True),
            reply_markup=admin_appointment_keyboard(appointment),
        )
